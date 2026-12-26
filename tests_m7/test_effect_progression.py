"""Issue85 F1/F2: real owning-stage entries, synthetic stopped prerequisites.

No real Codex or GitHub operation. Existing accepted fixtures supply independent
review prerequisites; native effects, Memory, Guard and stage entry paths run.
"""
import copy
import json
import hashlib
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

from adp.errors import ADPError
from adp.execution_memory import EffectReceiptError
from adp.guard_types import DecisionKind


def setUpModule():
    root = Path(__file__).resolve().parents[1]
    names = list((root / "adp").glob("*.py")) + [Path(__file__), root / "tests_m7/residual_stage_fixtures.py"]
    print("F1_F2_SOURCE " + json.dumps({"head": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip(),
        "tree": subprocess.check_output(["git", "rev-parse", "HEAD^{tree}"], cwd=root, text=True).strip(), "python": sys.version,
        "dirty": bool(subprocess.check_output(["git", "status", "--porcelain"], cwd=root)),
        "sha256": {str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest() for p in names}}, sort_keys=True), flush=True)


class EffectProgressionTests(unittest.TestCase):
    def publication(self, *, unsafe=False, pending=False, prepared=False):
        from test_publication_work import PublicationWorkTests
        fixture = PublicationWorkTests(methodName="runTest")
        self.addCleanup(fixture.doCleanups)
        f, pub, http = fixture.stage(1)
        proposal = pub.preview()
        if prepared:
            with patch.object(pub, "provider", side_effect=KeyboardInterrupt("Original reserved PUSH before preparation")):
                with self.assertRaises(KeyboardInterrupt):
                    pub.publish(reviewed=proposal["approval"], authorized=True, assume_quiescence=True, confirm_project_rules=True)
        elif pending:
            with patch.object(pub.journal, "account_effect", side_effect=KeyboardInterrupt("Before original accounting")):
                with self.assertRaises(KeyboardInterrupt):
                    pub.publish(reviewed=proposal["approval"], authorized=True, assume_quiescence=True, confirm_project_rules=True)
        elif unsafe:
            with patch.object(pub.journal, "retain_response", side_effect=EffectReceiptError("Synthetic evidence-disk failure")):
                with self.assertRaises(EffectReceiptError):
                    pub.publish(reviewed=proposal["approval"], authorized=True, assume_quiescence=True, confirm_project_rules=True)
            result = pub.publish(reviewed=proposal["approval"], authorized=False, assume_quiescence=False,
                confirm_project_rules=False, reconcile_only=True, authorize_memory=True)
            self.assertEqual(result["progress_guard"], DecisionKind.STOP_UNSAFE)
        else:
            result = pub.publish(reviewed=proposal["approval"], authorized=True, assume_quiescence=True, confirm_project_rules=True)
            self.assertEqual(result["status"], "PUBLISHED_UNACCEPTED")
        # Both ports observe ONE disposable remote with the same pinned identity.
        product = f.product
        f.http.server = http.server
        self.assertGreater(f.personal.plan["window"]["expires_at"], f.c.clock())
        self.assertEqual(http.server.permission, "WRITE")
        self.assertEqual(product.local(), "independently-seeded-exact-review")
        return f, pub, product, proposal

    def sealed(self, p):
        return (copy.deepcopy(p.journal.inspect()), {str(path): hashlib.sha256(path.read_bytes()).hexdigest()
            for directory in (p.personal.state, p.c.memory.control) for path in directory.rglob("*.json") if path.is_file()})

    def refuse(self, p, predicate, call):
        before = self.sealed(p)
        effects = (copy.deepcopy(p.transport.effects), copy.deepcopy(p.transport.server.mutations))
        with (patch.object(p.guard, "register", side_effect=AssertionError("No new requirement on refusal")),
              patch.object(p.guard, "begin", side_effect=AssertionError("No new reservation on refusal")),
              patch.object(p.c.workers, "execute", side_effect=AssertionError("No Worker on refusal")),
              self.assertRaises(ADPError) as caught):
            call()
        if predicate.startswith(("PERSONAL_", "PROGRESS_GUARD_")):
            self.assertEqual(caught.exception.reason, predicate)
        else:
            self.assertRegex(str(caught.exception), predicate)
        print("REFUSED_PROGRESSION " + predicate, flush=True)
        self.assertEqual(self.sealed(p), before)
        self.assertEqual((p.transport.effects, p.transport.server.mutations), effects)
        return caught.exception

    def blocked_product_entries(self, p, disposition):
        for operation in ("CI", "REVIEW", "CORRECT"):
            self.refuse(p, "PREDECESSOR_ACCOUNTING_" + disposition,
                lambda operation=operation: p.execution_preview(operation, confirm_no_checks=True))
            self.refuse(p, "PREDECESSOR_ACCOUNTING_" + disposition,
                lambda operation=operation: p.execute(operation, reviewed="unspent-operator-proposal", authorized=True, confirm_no_checks=True))
        self.refuse(p, "PREDECESSOR_ACCOUNTING_" + disposition, lambda: p.proposed("MERGE", method="merge", delegate=True))
        self.refuse(p, "PREDECESSOR_ACCOUNTING_" + disposition, lambda: p.intent("MERGE", reviewed="unspent-merge-proposal",
            authorized=True, authorize_memory=True, assume_quiescence=True, confirm_rules=True, delegate=True, accept_envelope=True, method="merge"))

    def pr(self, p, proposal):
        return p.intent("PR", reviewed=proposal["approval"], authorized=True, authorize_memory=True,
            assume_quiescence=True, confirm_rules=True, title="Original task", body="Refs #1")

    def test_unsafe_observed_push_refuses_pr_proposal_and_dispatch(self):
        f, pub, p, _ = self.publication(unsafe=True)
        before = copy.deepcopy(p.journal.inspect())
        proposal = result = refusal = None
        try:
            proposal = p.proposed("PR", title="Original task", body="Refs #1")
            result = self.pr(p, proposal)
        except ADPError as exc:
            refusal = str(exc)
        print("F1_PUSH_PR " + json.dumps({"window_valid": f.c.clock() < f.personal.plan["window"]["expires_at"],
            "publication_guard": str(pub.guard.inspect(f.c.task_id, pub.record()["requirement"]).kind),
            "proposal": proposal["status"] if proposal else None, "result": result,
            "posts": len(f.http.effects), "refusal": refusal}, sort_keys=True), flush=True)
        self.assertIsNotNone(refusal, "An unsafe predecessor must refuse forward admission")
        self.assertEqual(f.http.effects, [])
        self.assertEqual(p.journal.inspect(), before)
        item = pub.guard._snapshot(f.c.task_id, pub.record()["requirement"])[2]
        self.assertEqual(item["last"]["observation"]["outcome"], "UNKNOWN")
        self.assertEqual(item["last"]["observation"]["risk"], "containment")
        self.refuse(p, "PREDECESSOR_ACCOUNTING_UNRESOLVED_TERMINAL", lambda: p.intent("PR", reviewed="unspent-pr-proposal",
            authorized=True, authorize_memory=True, assume_quiescence=True, confirm_rules=True, title="Original task", body="Refs #1"))
        before = self.sealed(p)
        self.assertIn("PRESENT", pub.status()["status"])
        self.assertEqual(self.sealed(p), before)
        # The original effect remains reconcilable, never a new PR/PUSH.
        original = pub.record()
        result = pub.publish(reviewed=original["approval"], authorized=False, assume_quiescence=False,
            confirm_project_rules=False, reconcile_only=True, authorize_memory=True)
        self.assertEqual(result["status"], "PUBLISHED_GUARD_STOPPED")
        self.assertEqual(f.http.effects, [])

    def test_pending_pr_status_is_not_normal_progression(self):
        f, pub, p, _ = self.publication()
        proposal = p.proposed("PR", title="Original task", body="Refs #1")
        actual = p.journal.observe_effect
        def interrupt(*args, **kwargs):
            actual(*args, **kwargs)
            raise KeyboardInterrupt("Synthetic interruption after native PR observation")
        with patch.object(p.journal, "observe_effect", side_effect=interrupt), self.assertRaises(KeyboardInterrupt):
            self.pr(p, proposal)
        before = copy.deepcopy(p.journal.inspect())
        result = p.status()
        print("F2_PR_PENDING " + json.dumps(result, sort_keys=True), flush=True)
        self.assertEqual(result.get("accounting"), "PENDING")
        self.assertNotIn(result["status"], ("PR_DRAFT", "WAITING_HUMAN_APPROVAL"))
        self.assertEqual(before, p.journal.inspect())
        self.blocked_product_entries(p, "PENDING")
        # Reconcile the SAME original PR; its own active reservation is legal.
        result = p.intent("PR", reviewed=proposal["approval"], authorized=False, authorize_memory=True,
            assume_quiescence=False, confirm_rules=False, reconcile_only=True)
        self.assertEqual(result["status"], "PR_PRESENT")
        before = self.sealed(p)
        self.assertEqual(p.status()["accounting"], "RECORDED")
        self.assertEqual(self.sealed(p), before)
        ci = p.execution_preview("CI", confirm_no_checks=True)
        self.assertEqual(ci["status"], "CI_PROPOSED")
        with patch.object(p, "conclude_ci", side_effect=KeyboardInterrupt("Observed CI before original accounting")):
            with self.assertRaises(KeyboardInterrupt):
                p.execute("CI", reviewed=ci["approval"], authorized=True, confirm_no_checks=True)
        self.refuse(p, "PERSONAL_FORENSIC_RECOVERY_UNSUPPORTED", lambda: p.execution_preview("REVIEW", confirm_no_checks=True))
        with patch.object(p.guard, "begin", side_effect=AssertionError("Only the original CI permit may settle")):
            checked = p.execute("CI", reviewed=ci["approval"], authorized=True, confirm_no_checks=True)
        self.assertEqual(checked["status"], "NOT_REQUIRED")

    def test_legacy_recovered_check_absence_presents_review_only_while_applicable(self):
        """A retained verified absence guides review only at its current source, policy and age."""
        from adp.cli import parser
        from adp.personal_cli import run
        from test_product_work import ProductWorkTests

        f = ProductWorkTests("runTest")
        f.setUp()
        self.addCleanup(f.doCleanups)
        p = f.seeded()
        binding = f.http.credential_binding
        view = {"operation": "CI", "facts": {"policy": {"digest": "1" * 64}},
            "issued_at": p.clock(), "expires_at": p.clock() + 300, "nonce": "0" * 32}
        approved = p.token(view, binding)
        args = parser().parse_args(["personal", "check-ci", "--repo", str(f.a), "--remote", "forge",
            "--directory", str(f.personal.directory), "--reviewed", approved,
            "--authorize-execution", "--confirm-no-required-checks"])
        receipt = {"status": "NOT_REQUIRED", "qualified": False, "verified_absence": True,
            "revision": p.c.revision(), "policy": "1" * 64, "observed_at": p.clock()}
        for change, step in (
            ({}, "REVIEW_PRODUCT_PREVIEW"),
            ({"observed_at": receipt["observed_at"] - 301}, "OBSERVE_CURRENT_ACTION_BOUNDARY"),
            ({"revision": "2" * 40}, "OBSERVE_CURRENT_ACTION_BOUNDARY"),
            ({"policy": "3" * 64}, "OBSERVE_CURRENT_ACTION_BOUNDARY"),
        ):
            with self.subTest(change=change):
                result = {**receipt, **change}
                entry = {"phase": "SUBMITTED", "approval": approved, "view": view, "binding": binding,
                    "reservation": {"requirement": "original-ci"}, "result": result}
                row = {"pull": "original-pr", "execution": [entry]}
                # Inject the already-authenticated old receipt and its Product row.
                # CLI dispatch, canonical source observation and guidance stay real.
                with (patch("adp.personal_product_cli.PersonalProduct", return_value=p),
                      patch.object(p, "record", return_value=row),
                      patch.object(p, "observe_ci", return_value=result) as recover,
                      patch.object(p, "save") as save,
                      patch.object(p.c, "allowed") as allowed,
                      patch.object(p.guard, "begin", side_effect=AssertionError("No replacement permit")),
                      patch.object(f.http, "request", side_effect=AssertionError("No native re-observation"))):
                    checked, code = run(args, transport=f.transport, clock=f.c.clock, publication_transport=f.http)
                recover.assert_called_once_with(entry)
                save.assert_called_once_with(row)
                allowed.assert_called_once_with("original-ci")
                self.assertEqual((entry["phase"], entry["result"]), ("COMPLETE", result))
                self.assertEqual((checked["status"], code), ("NOT_REQUIRED", 0))
                self.assertTrue(checked["result"]["verified_absence"])
                self.assertFalse(checked["controller"]["proposal"])
                self.assertEqual(checked["controller"]["next_step"], step)

    def test_pending_push_blocks_new_requirement_then_timely_reconciliation_allows_pr(self):
        f, pub, p, original = self.publication(pending=True)
        self.refuse(p, "PREDECESSOR_ACCOUNTING_PENDING", lambda: p.proposed("PR", title="Original task", body="Refs #1"))
        self.refuse(p, "PREDECESSOR_ACCOUNTING_PENDING", lambda: self.pr(p, {"approval": "unspent-pr-proposal"}))
        pub.publish(reviewed=original["approval"], authorized=False, assume_quiescence=False,
            confirm_project_rules=False, reconcile_only=True, authorize_memory=True)
        proposal = p.proposed("PR", title="Original task", body="Refs #1")
        self.assertEqual(self.pr(p, proposal)["status"], "PR_PRESENT")
        self.assertEqual(len(f.http.effects), 1)

    def test_terminal_pr_blocks_ci_reviewer_merge_and_stays_observable(self):
        f, pub, p, _ = self.publication()
        proposal = p.proposed("PR", title="Original task", body="Refs #1")
        with patch.object(p.journal, "retain_response", side_effect=EffectReceiptError("Synthetic receipt-disk failure")):
            with self.assertRaises(EffectReceiptError):self.pr(p, proposal)
        result = p.intent("PR", reviewed=proposal["approval"], authorized=False, authorize_memory=True,
            assume_quiescence=False, confirm_rules=False, reconcile_only=True)
        self.assertEqual(result["status"], "PR_PRESENT_GUARD_STOPPED")
        self.assertGreater(f.personal.plan["window"]["expires_at"], f.c.clock())
        self.blocked_product_entries(p, "UNRESOLVED_TERMINAL")
        before = self.sealed(p)
        status = p.status()
        self.assertEqual(status["status"], "PR_PRESENT_GUARD_STOPPED")
        self.assertEqual(status["external_observation"], "PRESENT")
        self.assertEqual(status["accounting"], "UNRESOLVED_TERMINAL")
        self.assertEqual(self.sealed(p), before)
        self.assertEqual(len(f.http.effects), 1)

    def test_corrected_publication_retains_historical_accounting_and_own_reservation(self):
        from adp.discovery_schema import digest
        from adp.schema import key
        from adp.personal_history_product_git import administration
        from test_config import run
        f, pub, p, _ = self.publication()
        proposal = p.proposed("PR", title="Original task", body="Refs #1")
        self.pr(p, proposal)
        old = f.c.revision()
        # Explicitly seed newly independently reviewed same-ticket candidate
        # material; no Developer or Reviewer is launched/claimed by this test.
        row = p.record(); row["correction"] = {"from": old, "feedback": {"status": "FAIL"}, "approval": "seeded-correction"}
        row["publications"] = [{"revision": old, "action": pub.record()["action_id"], "legacy": True}]
        p.save(row)
        (f.personal.feature / "product").write_text("original task corrected\n")
        run(f.personal.feature, "add", "--", "product")
        run(f.personal.feature, "commit", "-m", f.personal.plan["commit_message"], "-m", f.personal.plan["commit_body"])
        revision = run(f.personal.feature, "rev-parse", "HEAD")
        f.c.memory.set_revision(f.c.task_id, revision)
        row = f.c.record(); row.update(revision=revision, feature_administration=administration(f.personal.feature)); f.c.save(row)
        corrected = p.publication_backend(transport=f.http)
        corrected.review_binding = lambda **kwargs: "seeded-new-exact-sha-review"
        f.http.authorize_write = corrected.write_authorized
        preview = corrected.preview()
        with patch.object(corrected.guard, "begin", side_effect=KeyboardInterrupt("Before original corrected reservation")):
            with self.assertRaises(KeyboardInterrupt):
                corrected.publish(reviewed=preview["approval"], authorized=True, assume_quiescence=True, confirm_project_rules=True)
        self.assertIsNone(corrected.record()["reservation"]["permit"])
        self.refuse(p, "PREDECESSOR_ACCOUNTING_PENDING", lambda: p.execution_preview("CI", confirm_no_checks=True))
        save = corrected.save
        def before_permit_save(receipt):
            if receipt["reservation"] is not None and receipt["reservation"]["permit"] is not None:
                raise KeyboardInterrupt("After original corrected begin, before permit save")
            return save(receipt)
        with patch.object(corrected, "save", side_effect=before_permit_save):
            with self.assertRaises(KeyboardInterrupt):
                corrected.publish(reviewed=preview["approval"], authorized=True, assume_quiescence=True, confirm_project_rules=True)
        self.assertIsNone(corrected.record()["reservation"]["permit"])
        self.refuse(p, "PREDECESSOR_ACCOUNTING_PENDING", lambda: p.execution_preview("CI", confirm_no_checks=True))
        with patch.object(corrected.guard, "begin", side_effect=AssertionError("Recover only the original corrected permit")):
            result = corrected.publish(reviewed=preview["approval"], authorized=True,
                assume_quiescence=True, confirm_project_rules=True)
        self.assertEqual(result["status"], "PUBLISHED_UNACCEPTED")
        self.assertEqual(result["revision"], revision)
        self.assertEqual(sum(kind == "ref" for kind, _ in f.http.server.mutations), 2)
        self.assertEqual(len(f.http.effects), 1)  # The SAME PR, no replacement.
        p.predecessors()
        self.assertEqual(f.c.memory.inspect()["tasks"][key(f.c.task_id)]["source_revision"], revision)

    def test_original_prepared_attempt_resumes_without_replacing_permit(self):
        f, pub, p, proposed = self.publication(prepared=True)
        self.refuse(p, "PREDECESSOR_ACCOUNTING_PENDING", lambda: p.proposed("PR", title="Original task", body="Refs #1"))
        retained = pub.path.read_bytes()
        pub.path.unlink()  # Synthetic loss before any canonical PUSH exists.
        self.refuse(p, "PREDECESSOR_EVIDENCE_UNVERIFIED", lambda: p.proposed("PR", title="Original task", body="Refs #1"))
        pub.path.write_bytes(retained)
        pub.path.chmod(0o600)
        original = copy.deepcopy(pub.record()["reservation"])
        with patch.object(pub.guard, "begin", side_effect=AssertionError("No replacement PUSH permit")):
            result = pub.publish(reviewed=proposed["approval"], authorized=True,
                assume_quiescence=True, confirm_project_rules=True)
        self.assertEqual(result["status"], "PUBLISHED_UNACCEPTED")
        self.assertEqual(pub.record()["reservation"], original)
        proposal = p.proposed("PR", title="Original task", body="Refs #1")
        with patch.object(p, "provider", side_effect=KeyboardInterrupt("Reserved original PR before preparation")):
            with self.assertRaises(KeyboardInterrupt):self.pr(p, proposal)
        old = copy.deepcopy(p.record()["intents"][-1])
        self.refuse(p, "PREDECESSOR_ACCOUNTING_PENDING", lambda: p.execution_preview("CI", confirm_no_checks=True))
        retained = p.path.read_bytes()
        p.path.unlink()  # The original PR Guard still proves an owned attempt.
        self.refuse(p, "PREDECESSOR_EVIDENCE_UNVERIFIED", lambda: p.proposed("PR", title="Original task", body="Refs #1"))
        p.path.write_bytes(retained)
        p.path.chmod(0o600)
        clock = p.clock
        p.clock = lambda: p.guard._snapshot(p.c.task_id, old["requirement"])[2]["active"]["deadline"]
        self.assertLess(p.clock(), p.personal.plan["window"]["expires_at"])
        self.refuse(p, "Current effect reservation stopped or expired", lambda: self.pr(p, proposal))
        p.clock = clock
        with patch.object(p.guard, "begin", side_effect=AssertionError("No replacement PR permit")):
            self.assertEqual(self.pr(p, proposal)["status"], "PR_PRESENT")
        self.assertEqual(p.record()["intents"][-1]["reservation"], old["reservation"])
        self.assertEqual(p.record()["intents"][-1]["action"], old["action"])
        self.assertEqual(len(f.http.effects), 1)

    def test_foreign_present_observation_cannot_establish_progression(self):
        f, pub, p, _ = self.publication()
        proposal = p.proposed("PR", title="Original task", body="Refs #1")
        self.pr(p, proposal)
        identifier = p.record()["intents"][0]["action"]
        p.journal.change(lambda e, s, t: e["actions"][identifier]["observation"].update(
            reference="https://github.com/foreign/project/pull/1"))
        self.refuse(p, "PREDECESSOR_ACCOUNTING_UNKNOWN", lambda: p.execution_preview("CI", confirm_no_checks=True))
        before = self.sealed(p)
        self.assertEqual(p.status()["accounting"], "UNKNOWN")
        self.assertEqual(self.sealed(p), before)


class LateEffectProgressionTests(unittest.TestCase):
    sealed = EffectProgressionTests.sealed
    refuse = EffectProgressionTests.refuse

    def late(self):
        from residual_stage_fixtures import ResidualStageFixture
        f = ResidualStageFixture(methodName="runTest"); f.setUp()
        self.addCleanup(f.doCleanups)
        f.private_free = True
        p = f.late_prerequisites()
        return f, p, p.proposed("MERGE", method="merge", delegate=True)

    def merge(self, p, proposal, *, reconcile=False):
        return p.intent("MERGE", reviewed=proposal["approval"], authorized=not reconcile,
            authorize_memory=True, assume_quiescence=not reconcile, confirm_rules=not reconcile,
            method=None if reconcile else "merge", delegate=not reconcile, accept_envelope=not reconcile,
            accept_plan_unavailable=not reconcile, reconcile_only=reconcile)

    def complete(self, f, p):
        proposal = f.c.track.completion_preview(p)
        return f.c.track.complete(p, reviewed=proposal["approval"], authorized=True, confirm_acceptance=True)

    def choices(self, f):
        from dataclasses import replace
        from adp.discovery_schema import digest
        identity = next(i for i, o in f.c.track.originals.items() if o.issue.number == 2)
        return replace(f.choices, issue=2, directory=f.c.track.root / "windows" / digest(identity), branch="work/issue-2")

    def report(self, f):
        from adp.personal_report import PersonalReport
        report = PersonalReport(f.c, transport=f.http)
        f.http.authorize_write = report.write_authorized
        return report, report.report_preview()

    def send(self, report, proposal, *, reconcile=False):
        return report.report(reviewed=proposal["approval"], authorized=not reconcile,
            authorize_memory=True, assume_quiescence=not reconcile, confirm_rules=not reconcile,
            reconcile_only=reconcile)

    def test_pending_merge_cannot_admit_a_distinct_ci_or_worker(self):
        from adp.policy_types import Operation
        f, p, proposal = self.late()
        provider = p.provider
        def after_current_ci(permit, request):
            if request.operation == Operation.MERGE:
                raise KeyboardInterrupt("Original MERGE after current CI, before native preparation")
            return provider(permit, request)
        with patch.object(p, "provider", side_effect=after_current_ci):
            with self.assertRaises(KeyboardInterrupt):self.merge(p, proposal)
        self.assertTrue(all(e["phase"] == "COMPLETE" for e in p.record()["execution"]))
        self.assertGreater(f.personal.plan["window"]["expires_at"], f.c.clock())
        for operation in ("CI", "REVIEW", "CORRECT"):
            self.refuse(p, "PREDECESSOR_ACCOUNTING_PENDING: MERGE", lambda operation=operation: p.execution_preview(operation, confirm_no_checks=True))
            self.refuse(p, "PREDECESSOR_ACCOUNTING_PENDING: MERGE", lambda operation=operation: p.execute(operation,
                reviewed="unspent-distinct-execution", authorized=True, confirm_no_checks=True))
        original = copy.deepcopy(p.record()["intents"][-1]["reservation"])
        with patch.object(p.c, "reserve", side_effect=AssertionError("Resume the SAME original MERGE permit")):
            # The original reservation passes this admission fence. The
            # existing independent fresh-CI gate still forbids reusing its
            # completed pre-canonical observation after interruption.
            with self.assertRaisesRegex(ADPError, "A cached merge CI result cannot authorize a later dispatch"):
                self.merge(p, proposal)
        self.assertEqual(p.record()["intents"][-1]["reservation"], original)
        self.assertEqual(len([e for e in f.http.effects if e[0] == "PUT"]), 0)

    def test_pending_merge_and_report_projection_interruption_refuse_completion_and_next(self):
        f, p, proposal = self.late()
        with patch.object(p.journal, "account_effect", side_effect=KeyboardInterrupt("After MERGE observation, before M2")):
            with self.assertRaises(KeyboardInterrupt):self.merge(p, proposal)
        self.assertGreater(f.personal.plan["window"]["expires_at"], f.c.clock())
        self.refuse(p, "Waiting/manual/unqualified merge cannot complete", lambda: f.c.track.completion_preview(p))
        self.assertEqual(self.merge(p, proposal, reconcile=True)["status"], "MERGED_DELEGATED_VERIFIED")
        self.complete(f, p)
        report, proposed = self.report(f)
        with patch.object(report.journal, "account_effect", side_effect=KeyboardInterrupt("After comment observation, before accounting")):
            with self.assertRaises(KeyboardInterrupt):self.send(report, proposed)
        before = self.sealed(report)
        self.assertEqual(report.report_status()["status"], "REPORT_OBSERVED_UNACCOUNTED")
        self.assertEqual(report.report_status()["result"]["accounting"], "PENDING")
        self.assertEqual(self.sealed(report), before)
        change = report.journal.change
        def interrupt_projection(callback):
            if "publications" in callback.__code__.co_consts:
                raise KeyboardInterrupt("After private report delta, before canonical publication")
            return change(callback)
        with patch.object(report.journal, "change", side_effect=interrupt_projection):
            with self.assertRaises(KeyboardInterrupt):self.send(report, proposed, reconcile=True)
        row = report.report_record()
        self.assertIsNotNone(row["after"])
        self.assertNotIn(row["action"], report.journal.inspect()["state"]["execution"]["publications"])
        self.assertEqual(report.guard.inspect(f.c.task_id, row["requirement"]).kind, DecisionKind.ALLOW)
        before = self.sealed(report)
        status = report.report_status()
        print("F2_REPORT_PROJECTION " + json.dumps({"old_source_predicate": "REPORTED", "corrected": status}, sort_keys=True), flush=True)
        self.assertEqual(status["status"], "REPORT_OBSERVED_UNACCOUNTED")
        self.assertEqual(status["result"]["accounting"], "RECORDED")
        self.assertEqual(status["result"]["publication_recording"], "PENDING")
        self.assertEqual(self.sealed(report), before)
        from test_config import run
        merge = f.all_pulls[0]["merge_commit_sha"]
        run(f.a, "fetch", "--no-tags", "--no-write-fetch-head", str(f.store), merge)
        run(f.a, "merge", "--ff-only", merge)
        self.refuse(report, "settled original REPORT",
            lambda: f.c.track.next_preview(report, self.choices(f)))
        self.assertEqual(self.send(report, proposed, reconcile=True)["status"], "REPORTED")
        before = self.sealed(report)
        self.assertEqual(report.report_status()["status"], "REPORTED")
        self.assertEqual(self.sealed(report), before)
        self.assertEqual(len(f.all_comments), 1)

    def test_terminal_merge_cannot_become_accepted_completion(self):
        f, p, proposal = self.late()
        with patch.object(p.journal, "retain_response", side_effect=EffectReceiptError("Synthetic stopped merge receipt loss")):
            with self.assertRaises(EffectReceiptError):self.merge(p, proposal)
        self.assertEqual(self.merge(p, proposal, reconcile=True)["status"], "MERGE_PRESENT_GUARD_STOPPED")
        self.assertGreater(f.personal.plan["window"]["expires_at"], f.c.clock())
        for call in (lambda: f.c.track.completion_preview(p), lambda: f.c.track.complete(p,
                reviewed="unspent-completion", authorized=True, confirm_acceptance=True)):
            refusal = self.refuse(p, "PROGRESS_GUARD_STOPPED", call)
            self.assertEqual(refusal.subreason, "STOP_UNSAFE")
        self.assertEqual(len([r for r in f.http.effects if r[0] == "PUT"]), 1)

    def test_terminal_report_is_not_an_accepted_predecessor_or_next_authority(self):
        f, p, proposal = self.late()
        self.assertEqual(self.merge(p, proposal)["status"], "MERGED_DELEGATED_VERIFIED")
        self.complete(f, p)
        report, proposed = self.report(f)
        with patch.object(report.journal, "retain_response", side_effect=EffectReceiptError("Synthetic receipt failure")):
            with self.assertRaises(EffectReceiptError):self.send(report, proposed)
        result = self.send(report, proposed, reconcile=True)
        self.assertEqual(result["status"], "REPORT_PRESENT_GUARD_STOPPED")
        self.assertGreater(f.personal.plan["window"]["expires_at"], f.c.clock())
        before = self.sealed(report)
        self.assertEqual(report.report_status()["status"], "REPORT_PRESENT_GUARD_STOPPED")
        self.assertEqual(self.sealed(report), before)
        from adp.discovery_schema import typed
        from adp.discovery_types import Identity
        identity = typed(Identity, f.c.track.link["identity"])
        # Immutable acceptance survives even when the subsequent REPORT stops.
        self.assertEqual(typed(Identity, f.c.track.accepted(identity)["identity"]), identity)
        self.refuse(report, "PERSONAL_HISTORY_GUARD_UNSETTLED", lambda: f.c.track.audit_accepted(identity, transport=f.http, runtime=f.runtime))
        self.refuse(report, "settled original REPORT", lambda: f.c.track.next_preview(report, self.choices(f)))
        self.refuse(report, "settled original REPORT", lambda: f.c.track.next(report, self.choices(f),
            reviewed="unspent-next-proposal", setup_approval="unspent-next-setup", authorized=True))
        self.assertFalse((f.personal.state / "next-intent.json").exists())
        self.assertEqual(len(f.all_comments), 1)



if __name__ == "__main__":
    unittest.main()
