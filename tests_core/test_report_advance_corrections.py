"""Isolated actual REPORT/advance methods; native child operands, no Workers.

The accepted receipt and upstream COMPLETE/Product results are fixed boundary
operands, not full lifecycle or native-pilot qualification claims.
"""
import base64
import copy
from contextlib import nullcontext
from dataclasses import replace
import json
from pathlib import Path
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from adp.discovery_schema import digest
from adp.discovery_types import Identity, Issue
from adp.errors import ADPError
from adp.guard_types import DecisionKind, data
from adp.network_git import NetworkUncertain
from adp.personal_network import PersonalGitHubTransport
from adp.personal_product_review import ProductCoordinator
from adp.personal_report import PersonalReport
from adp.personal_result import controller_result
from adp.personal_runner import AdvanceSelection
from adp.personal_storage import LIMIT, PersonalBlocked, read_private
from adp.personal_track import PersonalTrack
from adp.runtime_limits import DEFAULTS, causal_details, current_budget
from adp.schema import encode, key
from adp.storage import atomic


class ReservationReached(Exception):
    """Stop before new accounting/effect dispatch in these boundary controls."""


class ReportAdvanceCorrections(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.now = int(time.time())
        self.actor = {"uid": 1001, "gh": "/trusted/gh", "config": "/owned/gh", "files": {}}
        self.credential = "synthetic-private-gh-credential"
        self.account = 91
        self.http_status = 200
        self.http_failure = None
        self.calls = []
        self.budgets = []
        self.addCleanup(patch.stopall)
        patch("adp.personal_network._supported", return_value=True).start()
        patch.object(PersonalGitHubTransport, "_actor", side_effect=lambda: self.actor).start()
        self.child = patch("adp.personal_network.supervised_output", side_effect=self.reply).start()
        # Only the owning lock/clock boundaries are supplied here; no live memory
        # or runtime is opened. The affected methods and native HTTP port are real.
        patch("adp.personal_report.invocation_lock", side_effect=lambda *a, **k: nullcontext("lease")).start()
        self.issue = Issue(Identity("17", "I1"), 1, "https://github.com/personal/project/issues/1",
            "Original", "Acceptance", "open", None, "2026-12-15T00:00:00Z", "a" * 64, (), (), (), (), ())
        self.c = object.__new__(ProductCoordinator)
        self.c.clock = lambda: self.now
        self.c.task_id = "original"
        self.c.episode = True
        self.c.runtime = None
        self.observed = {"checkpoint": "c" * 40, "inbox_count": 0, "health": "SYNCED", "local_owner": True, "state": {"schema_version": 3, "generation": 1,
            "execution": {"actions": {}}, "progress_guard": {"requirements": {}}},
            "tasks": {key(self.c.task_id): {"key": key(self.c.task_id), "iteration": 1, "execution_clock": {
                "allowance_ms": 3600000, "charged_ms": 123456, "open": None, "waiting": None}}}}
        self.c.memory = SimpleNamespace(control=root / "control", repository_id="17",
            observation=lambda: copy.deepcopy(self.observed), inspect=lambda: copy.deepcopy(self.observed))
        self.c.memory.control.mkdir(mode=0o700)
        self.c.personal = SimpleNamespace(directory=root / "personal", state=root / "personal" / "state",
            feature=root / "feature", repository_id="17", grant=None,
            intent={"approval": "setup", "original": data(self.issue)},
            plan={"repository": {"name": "personal/project", "node_id": "R1", "database_id": 17, "repository_id": "17"},
                "feature": {"branch": "work/issue-1"}, "checkout": {"path": str(root / "checkout")},
                "owner": {"account_id": 91}, "issue": 1,
                "window": {"issued_at": self.now, "expires_at": self.now + 600, "developers": 1}})
        self.c.personal.state.mkdir(parents=True, mode=0o700)
        self.c.live = Mock(side_effect=lambda **kw: copy.deepcopy(self.observed))
        self.c.recoverable = lambda: False  # Actual accounting-episode consent lane.
        self.c.prepare_task_clock = Mock()
        self.c.task_clock_boundary = lambda *a, **k: nullcontext()
        self.c.contract_issue = lambda: self.issue
        self.c.reserve = Mock(side_effect=ReservationReached)
        self.c.revision = lambda: "b" * 40
        self.c.track = None
        self.c.record = lambda: {"phase": "LOCAL_DRAFT_CODE_REVIEWED", "coordination": None}
        self.c.workers = SimpleNamespace(records=lambda: [])
        pull = {"id": "505", "number": 5, "repository_id": "17", "url": "https://github.com/personal/project/pull/5"}
        self.receipt = {"schema_version": 2, "identity": data(self.issue.identity), "setup": "setup",
            "directory": str(self.c.personal.directory), "acceptance": "OPERATOR_CONFIRMED_CURRENT_PROJECT_ACCEPTANCE",
            "source": "b" * 40, "tree": "d" * 40, "pull": {**pull, "node_id": "PR5"},
            "ci": {"status": "PASS"}, "merge": "e" * 40, "actor": 91,
            "checkpoint": self.observed["checkpoint"], "accepted_at": self.now, "original": {"issue": data(self.issue)},
            "packet": "a" * 64, "workers": {}, "run": "b" * 64, "product": "c" * 64, "files": {},
            "lineage": {}, "origin": {}, "merge_payload": {"pull": pull, "revision": "b" * 40, "source_tree": "d" * 40}}
        self.accepted_path = root / "track" / "accepted" / (digest(self.issue.identity) + ".json")
        self.accepted_path.parent.mkdir(parents=True, mode=0o700)
        self.write(self.accepted_path, self.receipt)
        self.write(self.c.personal.state / "track-link.json", {"identity": data(self.issue.identity),
            "setup": "setup", "directory": str(self.c.personal.directory), "root": str(root / "track")})
        self.choices = AdvanceSelection(operations=("REPORT",), stop_after="REPORT", authorize_memory=True,
            assume_quiescence=True, confirm_rules=True)

    def write(self, path, value):
        atomic(path, encode(value, LIMIT))

    def test_episode_history_and_report_require_the_original_integer_marker(self):
        """Isolate the protected root binding before archive, activation and REPORT consumption."""
        from adp.personal_episode import EpisodeState, FILE
        from adp.personal_history import archived
        from adp.personal_storage import PersonalState
        base = Path(self.tmp.name)
        marker = base / 'marker.json'
        root = PersonalState(base, {'approval': 'original', 'plan': {'effects': {'marker': str(marker)}}})
        child = EpisodeState(base / 'episode', {}, root, {'episode': 'first'})
        for directory in (root.state, root.state / 'accounting-recovery', child.directory, child.state):
            directory.mkdir(mode=0o700)
        self.write(base / 'personal.json', root.intent)
        self.write(child.directory / FILE, child.descriptor)
        for name in ('intent.json', 'archive.json'):
            self.write(root.state / 'accounting-recovery' / name, {})
        lineage = {'child_id': self.c.task_id, 'generation': 1}
        self.write(child.directory / 'activation.json', {'schema_version': 1, 'descriptor': digest(child.descriptor),
            'checkpoint': self.observed['checkpoint'], 'relation': digest(lineage)})
        report = object.__new__(PersonalReport)
        report.c, report.personal = self.c, child
        report.accepted_result = lambda: {**self.receipt, 'lineage': lineage}
        self.c.memory._owner = Mock()
        self.c.episode_fence = Mock()
        with patch('adp.accounting_policy.entry', return_value=lineage), \
                patch('adp.personal_episode._archived_view', side_effect=ReservationReached), \
                patch('adp.personal_history._anchor', side_effect=ReservationReached):
            for version in (True, 1.0, 2, 1):
                self.write(marker, {'schema_version': version, 'directory': str(base), 'approval': 'original'})
                self.assertIs(type(read_private(marker)['schema_version']), type(version))
                for observe, cause in ((lambda: child.active(memory=self.c.memory), 'Episode/original enrollment'),
                        (lambda: archived(root, memory=self.c.memory, _child=child), 'Exact protected observation'),
                        (report.accepted_state, 'Accepted REPORT episode/owner')):
                    if type(version) is int and version == 1:
                        if observe == report.accepted_state:
                            self.assertEqual(observe(), self.observed)
                        else:
                            with self.assertRaises(ReservationReached):
                                observe()
                    else:
                        with self.assertRaisesRegex(ADPError, cause):
                            observe()
        self.c.episode_fence.assert_called_once_with()
        self.assertFalse(self.calls)

    def reply(self, raw, seconds, *, child, environment=None, role="http"):
        self.assertGreater(seconds, 0)
        self.assertLessEqual(seconds, DEFAULTS.request_timeout_seconds)
        self.assertIsNotNone(current_budget())
        self.budgets.append(current_budget())
        request = json.loads(raw)
        self.calls.append(request)
        if request["kind"] == "credential":
            self.assertEqual((child, role), ("personal_network_child.py", "credential"))
            return json.dumps({"context": self.actor, "token": self.credential, "version": "2.105.0"}).encode()
        self.assertEqual(child, "personal_report_child.py")
        self.assertEqual((request["method"], request["path"]), ("GET", "/user"))
        if self.http_failure is not None:raise self.http_failure
        return json.dumps({"status": self.http_status, "body_base64": base64.b64encode(json.dumps({"id": self.account}).encode()).decode(),
            "headers": []}).encode()

    def preview(self):
        report = PersonalReport(self.c)
        self.assertIsNone(report.transport._token)
        proposal = report.report_preview()
        self.assertNotIn("facts", proposal["result"])
        return report, proposal

    def row(self, report, proposal):
        return {"view": proposal["result"], "approval": proposal["approval"], "binding": proposal["binding"],
            "action": report.report_key(), "requirement": None, "reservation": None, "observation": None,
            "before": data(self.issue), "after": None, "comment": None}

    def test_next_setup_never_waives_explicit_episode_deadlines_or_revocation(self):
        """Isolate the two UTC limits at the Track fence, without claiming an episode transfer."""
        from adp.personal_storage import approval
        track = object.__new__(PersonalTrack)
        track.c = self.c
        self.c.personal.root = self.c.personal
        issued = self.now
        def setup(seconds):
            return approval({'schema_version': 3, 'window': {
                'issued_at': issued, 'expires_at': issued + seconds, 'nonce': '1' * 32}})
        for admitted in (False, True):
            self.now = issued + 59
            track._check_setup_window(setup(60), admitted=admitted)
            self.now = issued + 60
            with self.assertRaisesRegex(ADPError, 'approval window'):
                track._check_setup_window(setup(60), admitted=admitted)
            self.now = self.c.personal.plan['window']['expires_at']
            with self.assertRaisesRegex(ADPError, 'Episode consent'):
                track._check_setup_window(setup(900), admitted=admitted)
        self.now = issued + 1
        revoked = self.c.personal.state / 'accounting-recovery' / 'revoked'
        revoked.mkdir(parents=True, mode=0o700)
        self.write(revoked / (digest(self.c.personal.intent['approval']) + '.json'), {})
        for admitted in (False, True):
            with self.assertRaisesRegex(ADPError, 'Episode consent'):
                track._check_setup_window(setup(60), admitted=admitted)

    def test_mixed_advance_without_track_still_owns_ordinary_execution_cleanup(self):
        """A NEXT stop point alone cannot exempt an ordinary RUN from cleanup."""
        choices = AdvanceSelection(operations=("RUN",), stop_after="NEXT")
        self.assertIsNone(self.c.track)
        self.c.task_clock_boundary = Mock(return_value=nullcontext())
        self.c.stop_workers = Mock()
        self.c._advance_proposal = Mock(return_value=({}, "reviewed", "binding"))
        self.c._advance_selected = Mock(return_value={"status": "LOCAL_DRAFT_CODE_REVIEWED"})
        with patch("adp.execution_memory.invocation_lock", return_value=nullcontext("lease")):
            result = self.c.advance(choices, reviewed="reviewed", authorized=True)
        self.assertEqual(result["status"], "LOCAL_DRAFT_CODE_REVIEWED")
        self.c.task_clock_boundary.assert_called_once_with("lease")
        self.c.stop_workers.assert_called_once_with()

    def test_accepted_predecessor_with_cancellation_still_requires_original_report(self):
        report, _ = self.preview()
        self.calls.clear()
        self.c.record = lambda: {"disposition": {"kind": "CANCELLED"}}
        track = self.c.track = object.__new__(PersonalTrack)
        track.c = self.c
        track.next_record = Mock(return_value=None)
        track.accepted = Mock(return_value=self.receipt)
        track.status = Mock()
        self.c._advance_native = Mock(return_value=(None, report.transport, report.service))
        choice = AdvanceSelection(operations=("NEXT",), stop_after="NEXT", authorize_memory=True)
        with self.assertRaises(PersonalBlocked) as refused:
            self.c._advance_next_proposal(choice, report.transport)
        self.assertEqual(refused.exception.reason, "ORIGINAL_REPORT_UNSETTLED")
        self.assertEqual(refused.exception.known_result["next_decision"], "REVIEW_ORIGINAL_REPORT")
        track.accepted.assert_called_once_with(self.issue.identity)
        track.require_report(None, report.transport, local_only=True)  # Genuine absence is safe for cancellation.

        action = report.report_key()
        self.observed["state"]["execution"].update(publications={}, actions={action: {
            "task_key": key(self.c.task_id), "operation": "REPORT", "status": "OBSERVED",
            "observation": {"status": "PRESENT", "reference": "comment:original", "body_digest": "d" * 64,
                "revision": self.c.revision()}}})
        with self.assertRaises(PersonalBlocked) as direct:
            track.require_report(None, report.transport, local_only=True)
        self.assertEqual(direct.exception.reason, "REPORT_RECEIPT_MISSING")
        view = {"plan": {"effects": {"directory": "/original-successor"}}}
        track.next_record.return_value = {"view": view, "approval": "next", "setup": "setup"}
        track.successor = Mock(return_value=(None, False))
        with self.assertRaises(PersonalBlocked) as retained:
            self.c._advance_next_proposal(choice, report.transport)
        self.assertEqual(retained.exception.reason, "REPORT_RECEIPT_MISSING")
        self.assertEqual(retained.exception.known_result["action"], action)
        track.successor.assert_called_once_with(view)
        track.status.assert_not_called()
        self.assertEqual(self.calls, [])

    def test_cold_native_fresh_and_retained_preview_use_one_bounded_credential_read_each(self):
        before = copy.deepcopy(self.observed)
        report, proposal = self.preview()
        row = self.row(report, proposal)
        report.save_report(row)
        self.calls.clear()
        cold = PersonalReport(self.c)
        self.assertIsNone(cold.transport._token)
        self.assertEqual(cold.report_preview(), proposal)
        self.assertEqual(cold.report_preview(), proposal)
        self.assertEqual([r["kind"] for r in self.calls], ["credential", "http"])
        self.assertEqual(self.budgets[-1].calls, 1)
        self.assertEqual(read_private(cold.report_path), row)
        self.assertEqual(self.observed, before)

    def test_cold_native_legacy_stopped_absent_successor_reaches_real_live_authorization(self):
        report, proposal = self.preview()
        row = self.row(report, proposal)
        # A legacy retained row remains byte-for-byte material, including facts.
        row["view"]["facts"] = {"historical": "unchanged"}
        row["approval"] = report.token(row["view"], row["binding"])
        report.save_report(row)
        view = row["view"]
        original = {"task_key": key(self.c.task_id), "operation": "REPORT", "generation": view["generation"],
            "revision": view["revision"], "source_ref": view["source_ref"], "target": view["target"],
            "payload": {name: view[name] for name in ("target", "body", "revision")}, "plan_digest": digest(view),
            "status": "SUBMITTED", "observation": None, "effect": {"logical_step": report.report_key(),
            "permit": {"token": "old-permit"}, "settlement": "SETTLED", "outcome": "ABSENT"}}
        actions = self.observed["state"]["execution"]["actions"]
        actions[row["action"]] = {**original, "status": "OBSERVED", "payload": {}, "target": view["source_ref"],
            "effect": {**original["effect"], "permit": None},
            "observation": {"status": "UNKNOWN", "reference": "network:unadmitted",
                "revision": view["revision"], "body_digest": None}}
        self.calls.clear()
        with patch.object(report.guard, "settled_action", return_value=True) as guard:
            unadmitted = report.report_status()
            self.assertEqual(unadmitted["status"], "REPORT_INTENT_UNADMITTED")
            self.assertEqual(unadmitted["result"]["effect_evidence"]["dispatch"], "NOT_DISPATCHED")
            guard.assert_called_with(actions[row["action"]])
        self.assertEqual(self.calls, [])
        actions[row["action"]] = original
        before = copy.deepcopy(self.observed)
        self.calls.clear()
        cold = PersonalReport(self.c)
        self.assertIsNone(cold.transport._token)
        cold.reconcile_report = Mock(return_value={"status": "NETWORK_ATTEMPT_STOPPED"})
        with self.assertRaises(ReservationReached):
            cold.report(reviewed=row["approval"], authorized=True, authorize_memory=True,
                assume_quiescence=True, confirm_rules=True)
        successor = read_private(cold.report_path)
        self.assertEqual(successor["action"], digest({"logical_step": report.report_key(), "predecessor": "old-permit"}))
        self.assertEqual({k:v for k,v in successor.items() if k != "action"}, {k:v for k,v in row.items() if k != "action"})
        self.assertEqual([r["kind"] for r in self.calls], ["credential", "http"])
        self.c.reserve.assert_called_once_with("personal-report:" + successor["action"])
        self.assertEqual(self.observed, before)

    def test_cold_credential_identity_change_and_unconfirmed_stop_refuse(self):
        report, proposal = self.preview()
        report.save_report(self.row(report, proposal))
        for account, credential in ((92, self.credential), (91, "different-private-credential")):
            with self.subTest(account=account, credential_changed=credential != self.credential):
                self.account, self.credential = account, credential
                cold = PersonalReport(self.c)
                for _ in range(2):
                    message = "Actual REPORT account changed" if account != 91 else "Retained REPORT credential changed"
                    with self.assertRaisesRegex(ADPError, message) as caught:
                        cold.report_preview()
                    if account == 91:
                        self.assertEqual(causal_details(caught.exception)["invariant"], "CREDENTIAL_BINDING")
        self.account = 91
        from adp.execution_ports import UnconfirmedValidation
        self.child.side_effect = UnconfirmedValidation("validation:synthetic", str(self.c.memory.control))
        cold = PersonalReport(self.c)
        with self.assertRaises(ADPError):
            cold.report_preview()
        self.assertTrue(cold.service.unconfirmed_contexts())
        count = self.child.call_count
        with self.assertRaises(ADPError):
            cold.report_preview()
        self.assertEqual(self.child.call_count, count)
        self.c.reserve.assert_not_called()

    def test_failed_identity_http_after_credential_success_never_warms_later_admission(self):
        # A stopped rejection may be observed again; the account has never
        # qualified. Credential loading alone must not skip the next HTTP read.
        cold = PersonalReport(self.c)
        self.http_status = 403
        for _ in range(2):
            with self.assertRaisesRegex(NetworkUncertain, "GitHub request refused \\(HTTP 403\\)"):
                cold.report_preview()
            self.assertIsNone(cold.transport._token)
        self.assertEqual([r["kind"] for r in self.calls], ["credential", "http"] * 2)
        self.assertFalse(cold.service.unconfirmed_contexts())
        # Unlike a stopped rejection, an unconfirmed HTTP stop must fence all
        # further native launch, even though its credential child completed.
        from adp.execution_ports import UnconfirmedValidation
        self.http_status = 200
        self.http_failure = UnconfirmedValidation("validation:synthetic", str(self.c.memory.control))
        with self.assertRaises(ADPError):
            cold.report_preview()
        self.assertIsNone(cold.transport._token)
        self.assertTrue(cold.service.unconfirmed_contexts())
        count = self.child.call_count
        with self.assertRaises(ADPError):
            cold.report_preview()
        self.assertEqual(self.child.call_count, count)
        self.c.reserve.assert_not_called()
        self.assertFalse(cold.report_path.exists())

    def test_retained_advance_preserves_existing_outer_approval_and_material(self):
        report, proposal = self.preview()
        row = self.row(report, proposal)
        report.save_report(row)
        proposed = self.c.advance_preview(self.choices)
        expected = "personal-advance:" + digest({"selection": self.choices.values(), "report": row["approval"]})
        self.assertEqual(proposed["approval"], expected)
        self.assertEqual(proposed["result"]["report"], row["view"])
        with self.assertRaises(ReservationReached):
            self.c.advance(self.choices, reviewed=expected, authorized=True)
        self.assertEqual(read_private(report.report_path), row)

    def test_no_complete_refuses_before_native_credential_or_report_dispatch(self):
        report = PersonalReport(self.c)
        self.accepted_path.unlink()
        with self.assertRaisesRegex(ADPError, "Only actual accepted completion"):
            report.report_preview()
        with self.assertRaisesRegex(ADPError, "Only actual accepted completion"):
            report.report(reviewed="not-authority", authorized=True, authorize_memory=True,
                assume_quiescence=True, confirm_rules=True)
        self.child.assert_not_called()
        self.c.reserve.assert_not_called()
        self.assertFalse(report.report_path.exists())

    def test_fresh_episode_advance_reconstructs_approved_inner_material_before_report_exists(self):
        before = copy.deepcopy(self.observed)
        proposed = self.c.advance_preview(self.choices)
        self.assertFalse((self.c.personal.state / "report.json").exists())
        self.now += 1
        with self.assertRaises(ReservationReached):
            self.c.advance(self.choices, reviewed=proposed["approval"], authorized=True)
        retained = read_private(self.c.personal.state / "report.json")
        self.assertEqual(retained["view"], proposed["result"]["report"])
        self.assertEqual(retained["approval"], PersonalReport.token(retained["view"], retained["binding"]))
        self.assertEqual([r["kind"] for r in self.calls], ["credential", "http", "credential", "http"])
        self.assertEqual(self.observed, before)

    def test_fresh_episode_advance_refuses_changed_material_and_expiry_before_reservation(self):
        for change in ("target", "body", "completion", "credential", "selection", "expiry"):
            with self.subTest(change=change):
                original = copy.deepcopy(self.c.personal.intent)
                receipt = copy.deepcopy(self.receipt)
                credential, now = self.credential, self.now
                proposed = self.c.advance_preview(self.choices)
                choices = self.choices
                if change == "target":self.c.personal.intent["original"]["url"] += "0"
                if change == "body":self.c.personal.intent["original"]["title"] += " changed"
                if change == "completion":
                    receipt["merge"] = "f" * 40
                    self.write(self.accepted_path, receipt)
                if change == "credential":self.credential += "-changed"
                if change == "selection":choices = replace(choices, confirm_rules=False)
                if change == "expiry":self.now += 301
                message = ("Presented REPORT approval cannot be verified in its stated window" if change == "expiry"
                    else "Accepted REPORT advance material changed")
                with self.assertRaisesRegex(ADPError, message) as caught:
                    self.c.advance(choices, reviewed=proposed["approval"], authorized=True)
                if change == "expiry":
                    cause = causal_details(caught.exception)
                    self.assertEqual((cause["reason"], cause["phase"], cause["causal_clock"], cause["invariant"]),
                        ("AUTHORIZATION_UNVERIFIED", "ADMISSION", "CONSENT_UTC", "CONSENT_VALIDITY"))
                    self.assertNotIn("expires_at_utc", cause)
                self.c.reserve.assert_not_called()
                self.assertFalse((self.c.personal.state / "report.json").exists())
                self.c.personal.intent, self.credential, self.now = original, credential, now
                self.write(self.accepted_path, self.receipt)

    def test_missing_or_malformed_composed_consent_is_an_explicit_refusal(self):
        for reviewed in (None, "", "wrong-prefix"):
            with self.subTest(reviewed=reviewed), self.assertRaisesRegex(ADPError, "Exact accepted REPORT advance consent"):
                self.c.advance(self.choices, reviewed=reviewed, authorized=True)
        self.child.assert_not_called()
        for reviewed in ("personal-advance:", "personal-advance:hash:invalid-inner-consent"):
            with self.subTest(reviewed=reviewed), self.assertRaises(ADPError):
                self.c.advance(self.choices, reviewed=reviewed, authorized=True)
        self.c.reserve.assert_not_called()
        self.assertFalse((self.c.personal.state / "report.json").exists())

    def test_ordinary_composed_complete_then_report_and_next_use_actual_report_contract(self):
        from adp.personal_product import PersonalProduct
        # Fixed, settled upstream operands. _advance_selected, COMPLETE handling,
        # report_preview, _advance_stage and NEXT gating below execute unchanged.
        product = SimpleNamespace(record=lambda: {"pull": {"number": 5}}, predecessors=lambda: None,
            publication_backend=lambda **kw: SimpleNamespace(record=lambda: {"view": {"revision": "b" * 40}}),
            effect_state=lambda row, publication: ("RECORDED", DecisionKind.ALLOW),
            status=lambda **kw: {"status": "MERGED_EXTERNALLY_VERIFIED"})
        self.write(self.c.personal.state / "product.json", {"intents": [], "execution": []})
        self.c.workers.settled = lambda *a, **kw: True
        self.c.guard = SimpleNamespace(settled_action=lambda a: True)
        choices = replace(self.choices, operations=("COMPLETE", "REPORT"), confirm_acceptance=True,
            completion_reviewed="completion-token")
        view = {"external": {"expected_old": "b" * 40}}
        report, _ = self.preview()
        http = report.transport
        # Track compares the reconstructed decision at the writer boundary.
        def accept(product, *, reviewed, authorized, confirm_acceptance, _lease):
            if reviewed != "completion-token":
                raise ADPError("Exact completion evidence changed")
            return {"status": "ACCEPTED_COMPLETION"}

        # Preserve the real accepted-result Report composition. Stop only the
        # effectful REPORT boundary; no Worker/runtime or target POST is invoked.
        def admitted_report(instance, **kwargs):
            preview = instance.report_preview(approved=kwargs["reviewed"])
            self.assertEqual(preview["approval"], kwargs["reviewed"])
            self.assertNotIn("facts", preview["result"])
            return {"status": "REPORTED"}
        for stop_after, next_status, expected in (("REPORT", "NEXT_SCOPE_REQUIRED", "REPORTED"),
                ("NEXT", "NEXT_SCOPE_REQUIRED", "NEXT_PROPOSED"), ("NEXT", "BLOCKED", "BLOCKED")):
            with self.subTest(stop_after=stop_after, next_status=next_status):
                track = self.c.track = SimpleNamespace(accepted=Mock(return_value=None),
                    completion_preview=Mock(side_effect=AssertionError("Redundant stage preview")),
                    accept_completion=Mock(side_effect=accept),
                    status=Mock(return_value=({"status": next_status, "issues": []},
                        SimpleNamespace(snapshot=SimpleNamespace(issues=(), coverage=())), {})),
                    present_status=PersonalTrack.present_status,
                    next_preview=Mock(return_value={"status": "NEXT_PROPOSED", "approval": "exact-next",
                        "setup_approval": "exact-setup", "next_decision": "REVIEW_SUCCESSOR_SCOPE"}))
                selected = replace(choices, stop_after=stop_after, next_choices=SimpleNamespace())
                with patch("adp.personal_product.PersonalProduct", return_value=product) as upstream, \
                        patch.object(PersonalReport, "report", autospec=True, side_effect=admitted_report):
                    upstream.retained_record.return_value = {"intents": [], "execution": []}
                    result = self.c._advance_selected(selected, view, http.credential_binding, "lease", http)
                self.assertEqual(result["status"], expected)
                if expected == "NEXT_PROPOSED":
                    fresh = {**result, "approval": None}
                    retained = {**result["result"], "status": "NEXT_PROPOSED_RETAINED", "result": {}}
                    for returned, code in ((fresh, 0), (retained, 4)):
                        summary = controller_result({**returned, "blockers": []}, code, 0, 0, 0)
                        self.assertTrue(summary["proposal"])
                        self.assertEqual((summary["exit_code"], summary["next_step"]), (code, "REVIEW_SUCCESSOR_SCOPE"))
                        self.assertNotIn("exact-next", str(summary))
                        self.assertNotIn("exact-setup", str(summary))
                self.assertEqual([r["stage"] for r in result["stages"]], ["COMPLETE", "REPORT"])
                track.accept_completion.assert_called_once_with(product, reviewed="completion-token",
                    authorized=True, confirm_acceptance=True, _lease="lease")
                track.completion_preview.assert_not_called()
                self.assertEqual(track.next_preview.call_count, int(stop_after == "NEXT" and next_status == "NEXT_SCOPE_REQUIRED"))
        # Forward the changed answer to the same owner. No REPORT preparation.
        track.accept_completion.reset_mock()
        with patch("adp.personal_product.PersonalProduct", return_value=product) as upstream, \
                patch.object(PersonalReport, "report_preview") as prepare_report:
            upstream.retained_record.return_value = {"intents": [], "execution": []}
            with self.assertRaisesRegex(ADPError, "Exact completion evidence changed"):
                self.c._advance_selected(replace(choices, completion_reviewed="changed"), view,
                    http.credential_binding, "lease", http)
            track.accept_completion.assert_called_once_with(product, reviewed="changed",
                authorized=True, confirm_acceptance=True, _lease="lease")
            track.completion_preview.assert_not_called()
            prepare_report.assert_not_called()
            self.c.reserve.assert_not_called()


if __name__ == "__main__":
    unittest.main()
