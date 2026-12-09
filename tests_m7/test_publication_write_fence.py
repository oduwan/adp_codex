"""Focused D3 callbacks and negative read envelopes, with no live HTTP/workers."""
import base64
from copy import deepcopy
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import time
import unittest
from unittest.mock import Mock, patch

from adp.discovery_github import Response
from adp.discovery_schema import digest
from adp.errors import ADPError
from adp.guard import ProgressGuard
from adp.guard_types import Baseline, Decision, DecisionKind, Permit, data
from adp.network_git import GitHubCAS, GitHubTarget
from adp.network_http import UPDATE_REFS_MUTATION
from adp.network_git import NetworkUncertain
from adp.network_http import NetworkTransportError
from adp.network_objects import ObjectPayload, object_oid
from adp.personal_network import PersonalGitHubTransport
from adp.personal_publication import read_originals, PersonalPublication
from adp.policy_types import Operation, Ref
from adp.runtime_limits import RuntimeSettings
from adp.schema import encode, key, require
from adp.storage import atomic


class PublicationWriteFenceTests(unittest.TestCase):
    def setUp(self):
        self.directory = TemporaryDirectory(prefix="adp-direct-write-fence-")
        self.addCleanup(self.directory.cleanup)
        self.control = Path(self.directory.name)
        self.now, self.revoked = 100, False
        self.actor = {"uid": 1001, "config": "synthetic-only"}
        self.addCleanup(patch.stopall)
        patch("adp.personal_network._supported", return_value=True).start()
        patch.object(PersonalGitHubTransport, "_actor", side_effect=lambda: self.actor).start()
        self.child = patch("adp.personal_network.supervised_output", side_effect=self.reply).start()
        self.target = GitHubTarget("repo:disposable", "R_disposable", 17, "owned", "disposable", "work/original")
        self.transport = PersonalGitHubTransport(self.target, runtime_settings=RuntimeSettings())
        self.transport._token, self.transport._context, self.transport._version = "SYNTHETIC_NOT_CREDENTIAL", self.actor, "0.0.0"
        self.service = GitHubCAS(self.target, self.transport, personal=True, runtime_settings=RuntimeSettings())
        self.service.bind_control(self.control)
        self.identifier, self.requirement, self.token = "a" * 64, "b" * 64, "c" * 64
        task = {"key": key("original"), "source_revision": "d" * 40, "iteration": 1}
        state = {"repository_id": self.target.memory_id, "schema_version": 3, "generation": 1,
            "owner": {"id": "owned"}, "progress_guard": {"schema_version": 2, "task_epochs": {task["key"]: 1}, "requirements": {}}}
        action = {"status": "SUBMITTED", "operation": Operation.PUSH}
        state["execution"] = {"actions": {self.identifier: action}}
        context = ProgressGuard._context(state, task)
        reserved = {"actor": "synthetic-only"}
        state["progress_guard"]["requirements"][self.requirement] = {"tasks": [task["key"]], "mode": "normal",
            "active": {"id": self.token, "context": context, "action": reserved, "started": 95, "deadline": 180}}
        self.snapshot = {"health": "SYNCED", "local_owner": True, "checkpoint": "e" * 40,
            "state": state, "tasks": {task["key"]: task}, "inbox_count": 0}
        baseline = Baseline(self.target.memory_id, self.requirement, "contract", "gate", task["key"], task["source_revision"],
            1, 1, 1, 0, "f" * 64, ())
        permit = Permit(self.token, Decision(DecisionKind.ALLOW, "synthetic reservation", baseline))
        self.row = {"view": {"issued_at": 90, "expires_at": 190}, "requirement": self.requirement, "action_id": self.identifier,
            "reservation": {"permit": data(permit), "context": context, "action": reserved},
            "credential_binding": self.transport.credential_binding}
        self.claim_path = self.control / "original-claim.json"
        self.claim = {"intent": self.identifier, "source": "exact-synthetic"}
        atomic(self.claim_path, encode(self.claim))
        memory = SimpleNamespace(observation=Mock(side_effect=lambda: deepcopy(self.snapshot)))
        self.c = SimpleNamespace(episode=True, task_id="original", memory=memory,
            live=Mock(side_effect=AssertionError("No live/history reconstruction per object")), episode_fence=self.episode_fence)
        self.p = PersonalPublication.__new__(PersonalPublication)
        self.p.c, self.p.service, self.p.transport, self.p.target = self.c, self.service, self.transport, self.target
        self.p.clock, self.p._dispatching, self.p._write_basis = lambda: self.now, True, None
        self.p.path = self.control / "publication.json"
        self.p.guard = ProgressGuard(memory, clock=lambda: self.now)
        self.p.guard._snapshot = Mock(side_effect=AssertionError("No second Memory inspection"))
        self.p.journal = SimpleNamespace(inspect=Mock(side_effect=AssertionError("No journal snapshot")))
        self.p.port = SimpleNamespace(service=self.service, _claim_path=lambda _: self.claim_path,
            _claim=lambda *args: self.claim)
        patch("adp.personal_read_frame._identity", return_value=("same-serialized-invocation",)).start()
        from adp.personal_read_frame import _CURRENT
        self.invocation = {"c": self.c}
        token = _CURRENT.set(self.invocation);self.addCleanup(_CURRENT.reset, token)
        self.p.record = lambda **kw: deepcopy(self.row)
        self.authorization_calls, self.authorization_failures = 0, []
        def authorize():
            self.authorization_calls += 1
            try:
                return self.p.write_authorized()
            except BaseException as error:
                self.authorization_failures.append(error)
                raise
        self.transport.authorize_write = authorize
        self.http_calls = []

    def episode_fence(self):
        require(not self.revoked and self.now < 190, "Original episode expired/revoked")

    def seed(self, budget):
        atomic(self.p.path, encode(self.row))
        self.p._write_basis = {"identity": ("same-serialized-invocation",), "service": self.service, "transport": self.transport,
            "target": self.target, "consent": deepcopy(self.row), "invocation": self.invocation, "subject": deepcopy(self.snapshot),
            "archive": ({"historical": "not-replayed"},), "budget": budget,
            "caps": (budget.end, budget.request_seconds, budget.maximum_calls)}

    def reply(self, raw, seconds, **kwargs):
        request = json.loads(raw)
        self.assertEqual(request["kind"], "http")
        self.assertGreater(seconds, 0)
        self.assertLessEqual(seconds, 10)
        self.http_calls.append(request)
        if request["path"] == "/graphql":
            body = {"data": {"updateRefs": {"clientMutationId": request["body"]["variables"]["input"]["clientMutationId"]}}}
        else:
            body = {"sha": object_oid("blob", base64.b64decode(request["body"]["content"]))}
        return json.dumps({"status": 200, "headers": [], "body_base64": base64.b64encode(json.dumps(body).encode()).decode()}).encode()

    def blob(self, content=b"one"):
        self.service.upload((ObjectPayload(object_oid("blob", content), "blob", {"encoding": "base64", "content": base64.b64encode(content).decode()}),))

    def test_real_transport_callback_admits_finite_objects_and_cas_with_one_late_memory_read(self):
        with self.service.bounded() as budget:
            self.seed(budget)
            for content in (b"one", b"two", b"three"):self.blob(content)
            self.service.cas("d" * 40, "e" * 40, self.identifier)
            self.assertEqual((budget.calls, budget.transport_calls), (4, 4))
        self.assertEqual(len(self.http_calls), 4)
        mutation = self.http_calls[-1]
        self.assertEqual(mutation["body"]["query"], UPDATE_REFS_MUTATION)
        self.assertEqual(mutation["body"]["variables"]["input"], {
            "repositoryId": self.target.node_id, "clientMutationId": self.identifier,
            "refUpdates": [{"name": self.target.ref, "beforeOid": "d" * 40,
                "afterOid": "e" * 40, "force": False}]})
        self.assertEqual(self.c.memory.observation.call_count, 4)
        self.c.live.assert_not_called(); self.p.guard._snapshot.assert_not_called(); self.p.journal.inspect.assert_not_called()
        self.assertFalse(self.service.unconfirmed_contexts())

    def test_credential_callback_canonical_change_precedes_only_late_snapshot(self):
        self.c.episode = False  # The same direct fence now serves ordinary mode.
        def actor():
            self.snapshot["state"]["generation"] = 2
            return self.actor
        with self.service.bounded() as budget:
            self.seed(budget)
            with patch.object(self.transport, "_actor", side_effect=actor):
                with self.assertRaises(NetworkUncertain):self.blob()
        self.assertEqual(self.http_calls, [])
        self.assertEqual(self.c.memory.observation.call_count, 1)
        self.assertEqual(str(self.authorization_failures[0]), "Canonical subject advanced during archival proof; obtain a fresh proof")

    def canonical_change_refuses(self, field):
        # Each variant has a fresh service/control directory. A refused callback
        # deliberately retains uncertainty in this baseline; never erase that
        # marker to run another variant in the same service.
        with self.service.bounded() as budget:
            self.seed(budget)
            self.blob()
            if field == "checkpoint":self.snapshot["checkpoint"] = "f" * 40
            if field == "owner":self.snapshot["local_owner"] = False
            if field == "inbox":self.snapshot["inbox_count"] = 1
            state = self.snapshot["state"]
            if field == "generation":state["generation"] = 2
            if field == "permit":state["progress_guard"]["requirements"][self.requirement]["active"]["id"] = "f" * 64
            if field == "epoch":state["progress_guard"]["task_epochs"][key("original")] += 1
            if field == "counters":state["progress_guard"]["requirements"][self.requirement]["counters"] = {"failures": 1}
            with self.assertRaises(NetworkUncertain):self.blob(b"refused")
            self.assertEqual(len(self.http_calls), 1)
            self.assertEqual(self.authorization_calls, 2)
            self.assertEqual(len(self.authorization_failures), 1)
            self.assertIsInstance(self.authorization_failures[0], ADPError)
            self.assertEqual(str(self.authorization_failures[0]),
                "Canonical proof lost synchronized ownership" if field == "owner" else
                "Canonical subject advanced during archival proof; obtain a fresh proof")

    def test_between_objects_checkpoint_change_refuses(self):self.canonical_change_refuses("checkpoint")
    def test_between_objects_owner_change_refuses(self):self.canonical_change_refuses("owner")
    def test_between_objects_inbox_change_refuses(self):self.canonical_change_refuses("inbox")
    def test_between_objects_generation_change_refuses(self):self.canonical_change_refuses("generation")
    def test_between_objects_permit_change_refuses(self):self.canonical_change_refuses("permit")
    def test_between_objects_epoch_change_refuses(self):self.canonical_change_refuses("epoch")
    def test_between_objects_counter_change_refuses(self):self.canonical_change_refuses("counters")

    def refusal_before_child(self, kind):
        with self.service.bounded() as budget:
            self.seed(budget)
            if kind == "claim":atomic(self.claim_path, encode({"intent": "foreign"}))
            if kind == "intent":
                changed = deepcopy(self.row)
                changed["view"]["expires_at"] = 191
                atomic(self.p.path, encode(changed))
            if kind == "revocation":self.revoked = True
            if kind == "credential":self.actor = {"uid": 1002}
            if kind == "deadline":self.now = 180
            if kind == "clock-rollback":self.now = 94
            with self.assertRaises(NetworkUncertain):self.blob()
            self.assertEqual(self.http_calls, [])
            self.assertEqual((self.authorization_calls, len(self.authorization_failures)), (1, 1))
            failure = self.authorization_failures[0]
            if kind == "credential":
                self.assertIsInstance(failure, NetworkTransportError)
                self.assertEqual(failure.reason, "CREDENTIAL_UNAVAILABLE")
            else:
                self.assertIsInstance(failure, ADPError)
                self.assertEqual(str(failure), {
                    "claim": "Current submitted intent, claim or original M2 reservation changed",
                    "intent": "Current publication intent changed",
                    "revocation": "Original episode expired/revoked",
                    "deadline": "Current submitted intent, claim or original M2 reservation changed",
                    "clock-rollback": "Current submitted intent, claim or original M2 reservation changed"}[kind])

    def test_changed_claim_refuses_before_child(self):self.refusal_before_child("claim")
    def test_changed_retained_intent_refuses_before_child(self):self.refusal_before_child("intent")
    def test_revocation_refuses_before_child(self):self.refusal_before_child("revocation")
    def test_credential_drift_refuses_before_child(self):self.refusal_before_child("credential")
    def test_permit_deadline_refuses_before_child(self):self.refusal_before_child("deadline")
    def test_clock_rollback_refuses_before_child(self):self.refusal_before_child("clock-rollback")

    def budget_refuses(self, kind):
        with self.assertRaises(ADPError) as refusal:
            with self.service.bounded() as budget:
                self.seed(budget)
                if kind == "marker":atomic(self.service._hazard_path(), encode({"status": "UNKNOWN"}))
                if kind == "time":budget.end = time.monotonic() - 1
                if kind == "count":budget.calls = budget.maximum_calls
                self.blob()
        self.assertEqual(self.http_calls, [])
        self.assertEqual(self.authorization_calls, 0)
        self.assertEqual(refusal.exception.reason, {"marker": "TRANSPORT_STOP_UNCONFIRMED",
            "time": "OPERATION_TIME_EXHAUSTED", "count": "REQUEST_COUNT_EXHAUSTED"}[kind])

    def test_old_stop_marker_never_launches(self):self.budget_refuses("marker")
    def test_expired_operation_never_launches(self):self.budget_refuses("time")
    def test_exhausted_request_count_never_launches(self):self.budget_refuses("count")


class NegativeReadEnvelopeTests(unittest.TestCase):
    def test_shared_host_fingerprint_preserves_original_format_and_observes_namespace_changes(self):
        from adp.codex_runtime import CodexExecRuntime, _host_identity
        with TemporaryDirectory() as directory:
            runtime = CodexExecRuntime(Path(directory))
            self.assertEqual(runtime.host, _host_identity())
            with patch("adp.codex_runtime.os.readlink", return_value="pid:[synthetic-other]"):
                self.assertNotEqual(_host_identity(), runtime.host)

    def test_required_native_reader_never_returns_a_stale_subject_on_missing_context(self):
        from adp.discovery_github import FixtureTransport
        from discovery_fixtures import responses, issue
        name = "owned/disposable"
        base = "/repos/" + name + "/issues/1"
        entries = responses([issue(name=name)], name=name, rid="opaque")
        transport = FixtureTransport(entries)
        current = read_originals(transport, "opaque", name, (base,), clock=lambda: 100, request_limit=128)
        self.assertIn("https://github.com/" + name + "/issues/1", current)
        transport.responses[base] = Response(403, None)
        with self.assertRaises(ADPError):
            read_originals(transport, "opaque", name, (base,), clock=lambda: 100, request_limit=128)

    def service(self, pages):
        target = GitHubTarget("opaque", "R_disposable", 17, "owned", "disposable", "work/original")
        transport = SimpleNamespace(bind_repository=lambda *a: None, runtime_settings=RuntimeSettings())
        service = GitHubCAS(target, transport)
        service._repository = Mock(side_effect=lambda *a: {"refs": pages.pop(0)})
        return service

    @staticmethod
    def page(names, *, more=False, cursor=None, prefix="refs/heads/"):
        return {"nodes": [{"prefix": prefix, "name": name, "target": {"oid": "a" * 40}} for name in names],
            "pageInfo": {"hasNextPage": more, "endCursor": cursor}}

    def test_fresh_refs_complete_and_empty_or_unknown_paging_fail_within_bound(self):
        expected = (Ref("refs/heads/one", "a" * 40), Ref("refs/heads/two", "a" * 40))
        service = self.service([self.page(["one"], more=True, cursor="1"), self.page(["two"]), self.page([], prefix="refs/tags/")])
        self.assertEqual(service.refs(), expected)
        self.assertEqual(service._repository.call_count, 3)  # max(1,2)+max(1,0)
        for pages in ([self.page(["one"], more=True, cursor="1"), self.page(["two"], more=True, cursor="1")],
                [self.page(["one", "one"])], [{"nodes": [], "pageInfo": {}}]):
            service = self.service(pages)
            with self.assertRaises(ADPError):service.refs()
            self.assertLessEqual(service._repository.call_count, 3)

    def test_request_count_lower_bound_unknown_and_supported_tail_do_not_charge_or_renew(self):
        from adp.runtime_limits import Budget
        from adp.personal_storage import PersonalBlocked
        p = PersonalPublication.__new__(PersonalPublication)
        budget = Budget(time.monotonic() + 150)
        p._write_basis = {"budget": budget}
        initial = (budget.end, budget.calls, budget.maximum_calls)
        for count in (0, 2, 127):
            self.assertEqual(p.admit_objects((None,) * count, budget, object()), "LOWER_BOUND_FITS")
            self.assertEqual((budget.end, budget.calls, budget.maximum_calls), initial)
        for count, calls in ((128, 0), (512, 0), (2, 126)):
            budget.calls = calls
            before = (budget.end, budget.calls, budget.maximum_calls)
            with self.assertRaises(PersonalBlocked) as error:p.admit_objects((None,) * count, budget, object())
            self.assertTrue(error.exception.reason.endswith("INSUFFICIENT"))
            self.assertEqual((budget.end, budget.calls, budget.maximum_calls), before)

    def test_mode_envelope_is_fresh_scoped_and_never_turns_a_403_into_absence(self):
        from test_personal_rules import Native
        from adp.personal_rules import enrollment_rules
        f = Native()
        f.service.personal_policy_binding = (None,)  # Previously approved normal mode.
        with self.assertRaises(ADPError):f.service.inspect_ref(writable=True)
        self.assertGreater(len(f.calls), 1)  # Ordinary v1 observation path is preserved.
        f = Native()
        observed = enrollment_rules(f, f.repository, f.owner, "trunk")
        self.assertNotEqual(observed["rules"], "UNKNOWN")
        f = Native(); f.service.inspect_ref(writable=True)
        policy = deepcopy(f.service.personal_policy)
        f.service.personal_policy_binding = (policy,); f.calls.clear()
        self.assertIsNotNone(f.service.inspect_ref(writable=True))
        self.assertLessEqual(len(f.calls), 8)
        f = Native(); f.service.personal_policy_binding = (None,)
        path = f.prefix + "/rules/branches/work%2Ftask"
        f.entries[path] = Response(403, {"message": "Access denied"})
        with self.assertRaises(ADPError):f.service.inspect_ref(writable=True)
        self.assertGreaterEqual(len(f.calls), 1)
