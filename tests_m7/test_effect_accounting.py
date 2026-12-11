"""Issue85 original-effect handoffs; disposable Git, synthetic HTTP, no Workers.

Use actual publication/product entry points and canonical M1/M2. Admission and
stopped independent-review prerequisites are explicitly seeded by the retained
focused fixtures; these are not genuine Codex or live GitHub qualification.
"""
import copy
import hashlib
import time
import unittest
from unittest.mock import patch

from adp.discovery_schema import digest, typed
from adp.errors import ADPError
from adp.execution_memory import EffectReceiptError
from adp.execution_types import ExternalObservation
from adp.guard_types import Permit
from adp.runtime_limits import BudgetRefusal, current_budget
from adp.schema import encode
from adp.storage import atomic


class EffectAccountingTests(unittest.TestCase):
    def publication(self):
        from test_publication_work import PublicationWorkTests
        fixture = PublicationWorkTests(methodName="runTest")
        self.addCleanup(fixture.doCleanups)
        f, pub, http = fixture.stage(1)
        proposal = pub.preview()
        return f, pub, http, proposal

    def publish(self, pub, proposal, **kwargs):
        return pub.publish(reviewed=proposal["approval"], authorized=True,
            assume_quiescence=True, confirm_project_rules=True, **kwargs)

    def reconcile(self, pub, proposal):
        return pub.publish(reviewed=proposal["approval"], authorized=False,
            assume_quiescence=False, confirm_project_rules=False,
            reconcile_only=True, authorize_memory=True)

    def action(self, p):
        row = p.record()
        identifier = row.get("action_id", row.get("action"))
        return p.journal.inspect()["state"]["execution"]["actions"][identifier]

    def receipt(self, pub):
        row, action = pub.record(), self.action(pub)
        binding = pub.effect_binding(row, action)
        permit = typed(Permit, row["reservation"]["permit"])
        return pub.journal.response(row["action_id"], action, binding[1], binding[2], target=pub.target, baseline=permit.decision.baseline)

    def test_push_policy_drift_after_cas_preserves_observation_and_accounting(self):
        f, pub, http, proposal = self.publication()
        actual = http.request
        def changed(method, path, body, **kwargs):
            result = actual(method, path, body, **kwargs)
            if body and "updateRefs" in body.get("query", ""):
                http.server.permission = "READ"
            return result
        http.request = changed
        result = self.publish(pub, proposal)
        self.assertEqual(result["status"], "PUBLISHED_UNACCEPTED")
        self.assertEqual(result["product_acceptance"], "NOT_ACCEPTED")
        self.assertEqual(result["accounting"], "RECORDED")
        self.assertEqual(result["accounted_outcome"], "PASS")
        self.assertEqual(self.action(pub)["status"], "OBSERVED")
        self.assertTrue(self.receipt(pub)["response"]["acknowledged"])
        with self.assertRaises(ADPError):pub.remote()  # No future write rights.
        self.assertEqual(sum(k == "ref" for k, _ in http.server.mutations), 1)

    def test_push_expired_operation_retains_ack_then_explicit_late_accounting(self):
        f, pub, http, proposal = self.publication()
        actual = http.request
        def expired(method, path, body, **kwargs):
            result = actual(method, path, body, **kwargs)
            if body and "updateRefs" in body.get("query", ""):
                current_budget().end = time.monotonic() - .001
            return result
        http.request = expired
        with self.assertRaises(BudgetRefusal):self.publish(pub, proposal)
        original = copy.deepcopy(pub.record())
        self.assertEqual(self.action(pub)["status"], "SUBMITTED")
        self.assertTrue(self.receipt(pub)["response"]["acknowledged"])
        deadline = max(original["view"]["expires_at"], self.receipt(pub)["guard"]["deadline"]) + 1
        pub.clock = pub.c.clock = pub.guard.clock = lambda: deadline
        http.server.permission = "READ"
        http.request = actual
        with self.assertRaises(ADPError):self.publish(pub, proposal)
        self.assertEqual(self.action(pub)["status"], "SUBMITTED")
        result = self.reconcile(pub, proposal)
        self.assertEqual(result["status"], "PUBLISHED_GUARD_STOPPED")
        self.assertEqual(result["accounted_outcome"], "UNKNOWN")
        self.assertEqual(result["accounted_risk"], "containment")
        self.assertEqual(self.action(pub)["status"], "OBSERVED")
        row = pub.record()
        self.assertEqual(row["view"], original["view"])
        self.assertEqual(row["reservation"], original["reservation"])
        before = pub.journal.inspect()
        with patch.object(pub.guard, "observe", side_effect=AssertionError("No second accounting")):
            self.assertEqual(self.reconcile(pub, proposal)["status"], "PUBLISHED_GUARD_STOPPED")
        self.assertEqual(pub.journal.inspect(), before)
        self.assertEqual(sum(k == "ref" for k, _ in http.server.mutations), 1)

    def test_push_lost_response_observes_once_without_fabricated_ack(self):
        f, pub, http, proposal = self.publication()
        http.server.lose_ack = True
        result = self.publish(pub, proposal)
        self.assertEqual(result["status"], "PUBLISHED_UNACCEPTED")
        receipt = self.receipt(pub)
        self.assertFalse(receipt["response"]["acknowledged"])
        self.assertTrue(receipt["stop"]["confirmed"])
        self.assertEqual(self.action(pub)["status"], "OBSERVED")
        self.assertEqual(sum(k == "ref" for k, _ in http.server.mutations), 1)

    def test_push_guard_commit_interruption_replays_actual_normalized_result(self):
        f, pub, http, proposal = self.publication()
        original_observe = pub.guard.observe
        def committed(*args, **kwargs):
            # Cross the original Guard deadline only after pending PASS exists.
            row = pub.record()
            self.assertEqual(row["pending_observation"]["outcome"], "PASS")
            receipt = self.receipt(pub)
            pub.guard.clock = lambda: receipt["guard"]["deadline"] + 1
            original_observe(*args, **kwargs)
            raise InterruptedError("Synthetic stop after canonical Guard commit")
        with patch.object(pub.guard, "observe", side_effect=committed):
            with self.assertRaises(InterruptedError):self.publish(pub, proposal)
        actual = pub.guard._snapshot(pub.c.task_id, pub.record()["requirement"])[2]
        self.assertEqual(actual["mode"], "unsafe")
        self.assertIsNone(actual["active"])
        before = pub.journal.inspect()
        with patch.object(pub.guard, "observe", side_effect=AssertionError("No duplicate Guard observation")):
            result = self.reconcile(pub, proposal)
        self.assertEqual(result["status"], "PUBLISHED_GUARD_STOPPED")
        self.assertEqual(result["accounted_outcome"], actual["last"]["observation"]["outcome"])
        self.assertEqual(result["accounted_risk"], "containment")
        self.assertEqual(pub.journal.inspect(), before)

    def test_push_observed_checkpoint_interruption_restart_and_changed_evidence_refuse(self):
        f, pub, http, proposal = self.publication()
        observe = pub.journal.observe_effect
        def interrupted(*args, **kwargs):
            observe(*args, **kwargs)
            raise KeyboardInterrupt("Synthetic interruption after OBSERVED checkpoint")
        with patch.object(pub.journal, "observe_effect", side_effect=interrupted):
            with self.assertRaises(KeyboardInterrupt):self.publish(pub, proposal)
        self.assertEqual(self.action(pub)["status"], "OBSERVED")
        from adp.personal_publication import PersonalPublication
        restarted = PersonalPublication(f.c, transport=http)
        self.assertEqual(self.reconcile(restarted, proposal)["status"], "PUBLISHED_UNACCEPTED")
        row, action = restarted.record(), self.action(restarted)
        claim_path, claim = restarted.effect_binding(row, action)[1:]
        receipt_path = restarted.journal._response_path(row["action_id"])
        original = receipt_path.read_bytes()
        receipt = self.receipt(restarted)
        for name in ("action", "subject", "owner", "claim"):
            changed = copy.deepcopy(receipt); changed[name] = "0" * 64
            atomic(receipt_path, encode(changed))
            with self.subTest(name=name), self.assertRaises(ADPError):self.receipt(restarted)
        for malformed in (b"{}", b'{"schema_version":1,"schema_version":1}', b"private-token-not-json"):
            atomic(receipt_path, malformed)
            with self.subTest(malformed=malformed[:20]), self.assertRaises(ADPError):self.receipt(restarted)
        atomic(receipt_path, original)
        receipt_path.chmod(0o644)
        with self.assertRaises(ADPError):self.receipt(restarted)
        receipt_path.chmod(0o600)
        with self.assertRaises(ADPError):
            restarted.journal.response(row["action_id"], action, claim_path, {**claim, "generation": 99}, target=restarted.target)
        # Observation coherence is checked even with an otherwise valid owner.
        bad = ExternalObservation("PRESENT", "refs/heads/foreign", action["revision"])
        permit = typed(Permit, row["reservation"]["permit"])
        with self.assertRaises(ADPError):
            restarted.journal.observe_effect(row["action_id"], action, bad, permit.decision.baseline,
                binding=restarted.effect_binding(row, action))
        # Another intact same-owner file is not this action's original claim.
        other = "0" * 64
        foreign_path = restarted.c.memory.control / ("network-cas-" + other + ".json")
        foreign_claim = {**claim, "intent": other}
        atomic(foreign_path, encode(foreign_claim), replace=False)
        with self.assertRaises(ADPError):
            restarted.journal.response(row["action_id"], action, foreign_path, foreign_claim, target=restarted.target)
        # Status is observational, including a canonical/private evidence seal.
        before = restarted.journal.inspect()
        sealed = {str(p): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in (receipt_path, claim_path, restarted.path)}
        restarted.status()
        self.assertEqual(restarted.journal.inspect(), before)
        self.assertEqual(sealed, {path: hashlib.sha256(__import__("pathlib").Path(path).read_bytes()).hexdigest() for path in sealed})
        (f.personal.feature / "product").write_text("changed unaccepted source\n")
        with self.assertRaises(ADPError):self.reconcile(restarted, proposal)
        from test_config import run
        run(f.personal.feature, "update-index", "--assume-unchanged", "product")
        with self.assertRaises(ADPError):self.reconcile(restarted, proposal)
        run(f.personal.feature, "update-index", "--no-assume-unchanged", "product")
        (f.personal.feature / "product").write_text("original task implementation\n")
        restarted.c.memory.handoff()
        with self.assertRaises(ADPError):self.reconcile(restarted, proposal)
        self.assertEqual(sum(k == "ref" for k, _ in http.server.mutations), 1)

    def test_response_retention_failure_does_not_turn_ack_into_success_or_retry(self):
        f, pub, http, proposal = self.publication()
        with patch.object(pub.journal, "retain_response", side_effect=EffectReceiptError("Synthetic private disk failure")):
            with self.assertRaises(EffectReceiptError):self.publish(pub, proposal)
        self.assertEqual(self.action(pub)["status"], "SUBMITTED")
        self.assertIsNone(self.receipt(pub))
        result = self.reconcile(pub, proposal)
        self.assertEqual(result["status"], "PUBLISHED_GUARD_STOPPED")
        self.assertEqual(result["acknowledgement"], "UNKNOWN")
        self.assertEqual(result["accounted_outcome"], "UNKNOWN")
        self.assertEqual(sum(k == "ref" for k, _ in http.server.mutations), 1)

    def test_reconcile_requires_local_approval_and_cannot_allocate_a_new_effect(self):
        f, pub, http, proposal = self.publication()
        before = pub.journal.inspect()
        with patch.object(pub, "initialize", side_effect=AssertionError("No reservation from reconciliation")):
            with self.assertRaises(ADPError):self.reconcile(pub, proposal)
            with self.assertRaises(ADPError):
                pub.publish(reviewed=proposal["approval"], authorized=False, assume_quiescence=False,
                    confirm_project_rules=False, reconcile_only=True, authorize_memory=False)
        self.assertEqual(pub.journal.inspect(), before)
        self.assertFalse(http.server.mutations)

    def test_signed_source_iteration_is_not_logical_product_iteration(self):
        from test_network_git import NetworkExecutionQualification
        from adp.schema import key
        f = NetworkExecutionQualification(methodName="runTest"); f.setUp()
        self.addCleanup(f.doCleanups)
        admit = f.conductor._admit
        def source_transition(admission, *args):
            # Canonical source advancement and logical product iteration are
            # different counters in the accepted signed Conductor. Seed that
            # state through real M1 APIs without launching a Developer.
            f.memory.add_task(admission.task_id, f.initial)
            f.memory.set_revision(admission.task_id, admission.expected_revision)
            return admit(admission, *args)
        with patch.object(f.conductor, "_admit", side_effect=source_transition):f.prepare()
        snap = f.conductor.journal.inspect()
        task_key = key(f.admission.task_id)
        self.assertEqual(snap["tasks"][task_key]["iteration"], 2)
        self.assertEqual(snap["state"]["execution"]["tasks"][task_key]["product_iteration"], 1)
        result = f.submit()
        self.assertEqual((result.status, result.revision), ("PRESENT", f.new))
        claim_path, claim = f.port._claim_path(f.action_id), f.port._claim(f.action_id, f.action)
        receipt = f.conductor.journal.response(f.action_id, f.action, claim_path, claim,
            target=f.target, baseline=f.permit.decision.baseline)
        self.assertTrue(receipt["response"]["acknowledged"])
        self.assertEqual(receipt["context"]["iteration"], 2)
        self.assertEqual(sum(kind == "ref" for kind, _ in f.server.mutations), 1)
        # Distinct counters do not permit a changed source/context to adopt R.
        f.memory.set_revision(f.admission.task_id, f.initial)
        with self.assertRaises(ADPError):
            f.conductor.journal.response(f.action_id, f.action, claim_path, claim,
                target=f.target, baseline=f.permit.decision.baseline)

    def product(self):
        from test_product_work import ProductWorkTests
        f = ProductWorkTests(methodName="runTest"); f.setUp()
        self.addCleanup(f.doCleanups)
        p = f.seeded()
        proposal = p.proposed("PR", title="Original task", body="Refs #1")
        return f, p, proposal

    def pr(self, p, proposal, *, reconcile=False):
        return p.intent("PR", reviewed=proposal["approval"], authorized=not reconcile,
            authorize_memory=True, assume_quiescence=not reconcile, confirm_rules=not reconcile,
            title=None if reconcile else "Original task", body=None if reconcile else "Refs #1",
            reconcile_only=reconcile)

    def test_pr_ack_retained_on_deadline_then_expired_permission_observation(self):
        f, p, proposal = self.product()
        actual = f.http.request
        def expired(method, path, body, **kwargs):
            response = actual(method, path, body, **kwargs)
            if method == "POST" and path == p.target.api + "/pulls":
                current_budget().end = time.monotonic() - .001
            return response
        f.http.request = expired
        with self.assertRaises(BudgetRefusal):self.pr(p, proposal)
        intent = p.record()["intents"][-1]
        action = p.journal.inspect()["state"]["execution"]["actions"][intent["action"]]
        self.assertEqual(action["status"], "SUBMITTED")
        binding = p.effect_binding(intent, action)
        receipt = p.journal.response(intent["action"], action, binding[1], binding[2], target=p.target)
        self.assertTrue(receipt["response"]["acknowledged"])
        f.http.request = actual
        f.transport.api.responses[f.prefix].body["permissions"]["push"] = False
        late = max(intent["view"]["expires_at"], receipt["guard"]["deadline"]) + 1
        p.clock = p.c.clock = p.guard.clock = lambda: late
        result = self.pr(p, proposal, reconcile=True)
        self.assertEqual(result["status"], "PR_PRESENT_GUARD_STOPPED")
        self.assertEqual(result["accounted_outcome"], "UNKNOWN")
        self.assertEqual(p.journal.inspect()["state"]["execution"]["actions"][intent["action"]]["status"], "OBSERVED")
        self.assertIsNotNone(p.record()["pull"])
        before = p.journal.inspect()
        with patch.object(p.guard, "observe", side_effect=AssertionError("No duplicate accounting")):
            self.assertEqual(self.pr(p, proposal, reconcile=True)["status"], "PR_PRESENT_GUARD_STOPPED")
        self.assertEqual(p.journal.inspect(), before)
        for changed in ({"title": "different"}, {"body": "different"}, {"method": "merge"}):
            with self.subTest(changed=changed), self.assertRaises(ADPError):
                p.intent("PR", reviewed=proposal["approval"], authorized=False,
                    authorize_memory=True, assume_quiescence=False, confirm_rules=False,
                    reconcile_only=True, **changed)
        self.assertEqual(len(f.http.effects), 1)

    def test_pr_independent_observation_precedes_followup_policy_and_private_handoff_restart(self):
        f, p, proposal = self.product()
        actual = p.journal.observe_effect
        def committed(*args, **kwargs):
            actual(*args, **kwargs)
            raise InterruptedError("Synthetic crash after PR observed/private identity commit")
        with patch.object(p.journal, "observe_effect", side_effect=committed):
            with self.assertRaises(InterruptedError):self.pr(p, proposal)
        intent = p.record()["intents"][-1]
        self.assertIsNotNone(p.record()["pull"])
        self.assertEqual(p.journal.inspect()["state"]["execution"]["actions"][intent["action"]]["status"], "OBSERVED")
        p.facts = lambda **kw: (_ for _ in ()).throw(AssertionError("No write-policy check for old PR fact"))
        self.assertEqual(self.pr(p, proposal, reconcile=True)["status"], "PR_PRESENT")
        self.assertEqual(len(f.http.effects), 1)

    def late_stage(self):
        from residual_stage_fixtures import ResidualStageFixture
        f = ResidualStageFixture(methodName="runTest"); f.setUp()
        self.addCleanup(f.doCleanups)
        f.private_free = True
        p = f.late_prerequisites()
        proposal = p.proposed("MERGE", method="merge", delegate=True)
        return f, p, proposal

    def merge(self, p, proposal, *, reconcile=False):
        return p.intent("MERGE", reviewed=proposal["approval"], authorized=not reconcile,
            authorize_memory=True, assume_quiescence=not reconcile, confirm_rules=not reconcile,
            method=None if reconcile else "merge", delegate=not reconcile,
            accept_envelope=not reconcile, accept_plan_unavailable=not reconcile,
            reconcile_only=reconcile)

    def test_merge_ack_survives_expiry_and_permission_change_without_acceptance(self):
        f, p, proposal = self.late_stage()
        actual = f.http.request
        def expired(method, path, body, **kwargs):
            result = actual(method, path, body, **kwargs)
            if method == "PUT" and path.endswith("/merge"):
                current_budget().end = time.monotonic() - .001
            return result
        f.http.request = expired
        with self.assertRaises(BudgetRefusal):self.merge(p, proposal)
        intent = p.record()["intents"][-1]
        action = p.journal.inspect()["state"]["execution"]["actions"][intent["action"]]
        binding = p.effect_binding(intent, action)
        receipt = p.journal.response(intent["action"], action, binding[1], binding[2], target=p.target)
        self.assertTrue(receipt["response"]["acknowledged"])
        self.assertEqual(action["status"], "SUBMITTED")
        f.http.request = actual
        f.now = max(intent["view"]["expires_at"], receipt["guard"]["deadline"]) + 1
        f.transport.api.responses[f.prefix].body["permissions"]["push"] = False
        result = self.merge(p, proposal, reconcile=True)
        self.assertEqual(result["status"], "MERGE_PRESENT_GUARD_STOPPED")
        self.assertEqual(result["accounted_outcome"], "UNKNOWN")
        self.assertEqual(result["product_acceptance"], "NOT_ASSESSED")
        self.assertIsNone(f.c.record()["coordination"])
        before = p.journal.inspect()
        with patch.object(p.c.guard, "observe", side_effect=AssertionError("No second accounting")):
            self.assertEqual(self.merge(p, proposal, reconcile=True)["status"], "MERGE_PRESENT_GUARD_STOPPED")
        self.assertEqual(before, p.journal.inspect())
        self.assertEqual(len([e for e in f.http.effects if e[0] == "PUT"]), 1)
        with self.assertRaises(ADPError):f.c.track.completion_preview(p)

    def test_report_ack_and_observed_checkpoint_survive_late_accounting_without_duplicate(self):
        f, p, proposal = self.late_stage()
        self.assertEqual(self.merge(p, proposal)["status"], "MERGED_DELEGATED_VERIFIED")
        track = f.c.track
        completion = track.completion_preview(p)
        track.complete(p, reviewed=completion["approval"], authorized=True, confirm_acceptance=True)
        from adp.personal_report import PersonalReport
        report = PersonalReport(f.c, transport=f.http)
        f.http.authorize_write = report.write_authorized
        proposed = report.report_preview()
        actual = f.http.request
        def expired(method, path, body, **kwargs):
            result = actual(method, path, body, **kwargs)
            if method == "POST" and path.endswith("/comments"):
                current_budget().end = time.monotonic() - .001
            return result
        f.http.request = expired
        def apply(reconcile=False):
            return report.report(reviewed=proposed["approval"], authorized=not reconcile,
                authorize_memory=True, assume_quiescence=not reconcile, confirm_rules=not reconcile,
                reconcile_only=reconcile)
        with self.assertRaises(BudgetRefusal):apply()
        row = report.report_record()
        action = report.journal.inspect()["state"]["execution"]["actions"][row["action"]]
        binding = report.effect_binding(row, action)
        receipt = report.journal.response(row["action"], action, binding[1], binding[2], target=report.target)
        self.assertTrue(receipt["response"]["acknowledged"])
        f.http.request = actual
        f.now = max(row["view"]["expires_at"], receipt["guard"]["deadline"]) + 1
        f.transport.api.responses[f.prefix].body["permissions"]["push"] = False
        before = report.journal.inspect()
        observed, _ = report.observed_report(row)  # Read-only means no checkpoint.
        self.assertEqual(observed.status, "PRESENT")
        self.assertEqual(before, report.journal.inspect())
        result = apply(True)
        self.assertEqual(result["status"], "REPORT_PRESENT_GUARD_STOPPED")
        self.assertEqual(result["accounted_outcome"], "UNKNOWN")
        self.assertEqual(report.journal.inspect()["state"]["execution"]["actions"][row["action"]]["status"], "OBSERVED")
        self.assertIsNone(f.c.record()["coordination"])
        self.assertIsNotNone(report.report_record()["after"])
        before = report.journal.inspect()
        with patch.object(report.c.guard, "observe", side_effect=AssertionError("No duplicate REPORT accounting")):
            self.assertEqual(apply(True)["status"], "REPORT_PRESENT_GUARD_STOPPED")
        self.assertEqual(before, report.journal.inspect())
        self.assertEqual(len(f.all_comments), 1)


class EffectAccountingCLITests(unittest.TestCase):
    def test_local_reconciliation_is_separate_from_mutation_authority(self):
        from adp.cli import parser
        for command in ("publish", "pr-create", "merge", "report"):
            for family in ("personal", "codex"):
                args = [family, command, "--repo", "/owned/project", "--remote", "origin",
                    "--directory", "/owned/private", "--reviewed", "original-token", "--reconcile-only",
                    "--authorize-memory-write"]
                if family == "codex":args.append("--personal")
                with self.subTest(command=command, family=family):
                    value = parser().parse_args(args)
                    self.assertTrue(value.reconcile_only)
                    self.assertTrue(value.authorize_memory_write)
                    for name in ("authorize_publication", "authorize_pr", "authorize_merge", "authorize_report", "delegate_merge"):
                        self.assertFalse(getattr(value, name, False))


if __name__ == "__main__":
    unittest.main()
