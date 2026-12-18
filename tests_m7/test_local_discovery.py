"""Actual local Git/admission boundaries; synthetic API and stopped workers only."""
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
import json
import unittest
from unittest.mock import patch

from adp.discovery_github import Response
from adp.errors import ADPError
from adp.personal_runner import PersonalCoordinator
from adp.schema import key
from test_config import run


class LocalDiscoveryTests(unittest.TestCase):
    def fixture(self, *, checks=False):
        from test_personal_execution import PersonalExecutionTests
        from personal_fixtures import NativePersonalReads
        f = PersonalExecutionTests(methodName="runTest"); f.setUp()
        self.addCleanup(f.doCleanups)
        if checks:
            run(f.a, "checkout", "-b", "work/issue-1")
            f.choices = replace(f.choices, checks=("unit",), accept_native_job_records=True)
        native = NativePersonalReads(f) if checks else None
        f.enroll(ci_transport=native)
        return f, native

    def change(self, f, kind, *, number=1):
        root = f.prefix + "/issues/" + str(number)
        entries = f.transport.api.responses
        if kind == "body":
            entries[root].body["body"] += " Added unapproved acceptance."
            entries[root].body["updated_at"] = "2026-11-09T08:00:02Z"
        elif kind == "comments":
            entries[root + "/comments?per_page=100&page=1"] = Response(200, [{"id": 91,
                "node_id": "IC_changed", "body": "Changed original acceptance", "user": {"id": 71, "node_id": "U-author"},
                "created_at": "2026-11-09T08:00:01Z", "updated_at": "2026-11-09T08:00:01Z"}])
        elif kind == "dependencies":
            entries[root + "/dependencies/blocked_by?per_page=100&page=1"] = Response(200,
                [deepcopy(entries[f.prefix + "/issues/2"].body)])
        elif kind == "identity":
            entries[f.prefix].body["id"] = 999
        elif kind == "permissions":
            entries[f.prefix].body["permissions"]["push"] = False
        elif kind == "policy":
            entries[f.prefix + "/rules/branches/trunk"] = Response(200, [{"type": "required_status_checks",
                "parameters": {"required_status_checks": [{"context": "new-required"}]}}])
        elif kind == "partial":
            entries[root + "/comments?per_page=100&page=1"] = Response(403, None)
        else:
            raise AssertionError("Unknown controlled case")

    def test_run_entry_rejects_changed_admission_before_worker_or_checkpoint(self):
        for kind in ("body", "comments", "dependencies", "identity", "permissions", "policy", "partial"):
            with self.subTest(kind=kind):
                f, _ = self.fixture()
                _, token = f.c.invocation()
                before = f.c.memory.inspect()
                self.change(f, kind)
                with self.assertRaises(ADPError):
                    f.c.run(reviewed=token, authorized=True)
                self.assertEqual(f.c.memory.inspect(), before)
                self.assertIsNone(f.c.record())
                self.assertEqual(f.requests, [])

    def test_post_scope_reassessment_refuses_before_feature_or_developer(self):
        for kind in ("body", "dependencies", "policy", "partial"):
            with self.subTest(kind=kind):
                f, _ = self.fixture()
                dispatch = f.dispatch
                def changed(request):
                    result = dispatch(request)
                    self.change(f, kind)
                    return result
                f.runtime.dispatch.side_effect = changed
                _, token = f.c.invocation()
                with self.assertRaises(ADPError):
                    f.c.run(reviewed=token, authorized=True)
                self.assertEqual(len(f.requests), 1)
                self.assertEqual(f.c.record()["phase"], "FEATURE")
                self.assertEqual(f.c.record()["actions"], {})
                self.assertFalse(f.personal.feature.exists())
                task = f.c.memory.inspect()["tasks"][key(f.c.task_id)]
                self.assertEqual(len(task["assignments"]), 1)
                self.assertTrue(all(a["status"] == "accepted" for a in task["assignments"].values()))

    def test_retained_accounted_scope_still_requires_post_review_reassessment(self):
        f, _ = self.fixture()
        f.c.fresh(); f.c.initialize_run()
        worker = f.c.workers.execute("original", f.c.context("original"), f.a)
        self.assertEqual(worker["phase"], "ACCOUNTED")
        self.assertEqual(f.c.record()["phase"], "SCOPE")  # Crash before the original pointer save.
        execute = f.c.workers.execute
        def recovered(*args, **kwargs):
            result = execute(*args, **kwargs)
            self.assertEqual(result["request"]["id"], worker["request"]["id"])
            self.change(f, "body")
            return result
        _, token = f.c.invocation("resume")
        with patch.object(f.c.workers, "execute", side_effect=recovered), self.assertRaisesRegex(ADPError, "original issue.*changed"):
            f.c.run(reviewed=token, authorized=True, operation="resume")
        self.assertEqual(len(f.requests), 1)
        self.assertEqual(f.c.record()["actions"], {})
        self.assertEqual(f.c.record()["phase"], "FEATURE")

    def test_local_cycle_uses_no_remote_after_admission_and_stale_scope_cannot_publish(self):
        from personal_publication_fixtures import PublicationFixture
        f = PublicationFixture(methodName="runTest"); f.setUp(); self.addCleanup(f.doCleanups)
        actual, get = PersonalCoordinator.fresh, f.transport.get
        admitted = []
        def fresh(c, **kwargs):
            self.assertLess(len(admitted), 2, "No routine full discovery")
            result = actual(c, **kwargs)
            admitted.append(result)
            return result
        def read(path):
            self.assertLess(len(admitted), 2, "Admitted local work must not query GitHub")
            return get(path)
        with patch.object(PersonalCoordinator, "fresh", fresh), patch.object(f.transport, "get", side_effect=read):
            pub = f.ready()
            self.assertEqual(f.c.status()["status"], "LOCAL_DRAFT_CODE_REVIEWED")
        self.assertEqual(len(admitted), 2)
        self.assertEqual(len(f.requests), 4)
        self.change(f, "body")
        before = f.c.memory.inspect()
        with self.assertRaisesRegex(ADPError, "Original scope or native dependencies changed"):
            pub.preview()  # Real targeted authorization; no forged approval.
        self.assertEqual(f.c.memory.inspect(), before)
        self.assertEqual(f.http.server.mutations, [])

    def validation(self):
        f, native = self.fixture(checks=True)
        f.c.initialize_run()
        worker = f.c.workers.execute("original", f.c.context("original"), f.a)
        row = f.c.record(); row.update(original_review=worker["request"]["id"], phase="DEVELOP"); f.c.save(row)
        f.c.fresh()  # Actual complete post-semantic admission before the check.
        permit = f.c.reserve("focused-native-validation")
        return f, native, permit

    def test_native_validation_rechecks_targeted_scope_policy_and_identity_before_charge(self):
        f, native, permit = self.validation()
        entries = deepcopy(f.transport.api.responses)
        before = f.c.memory.inspect(); run_before = f.c.record()
        for kind in ("body", "comments", "dependencies", "identity", "permissions", "policy", "partial"):
            with self.subTest(kind=kind):
                f.transport.api.responses = deepcopy(entries)
                self.change(f, kind)
                with patch.object(native, "get", wraps=native.get) as query, self.assertRaises(ADPError):
                    f.c.observe_checks(permit)
                query.assert_not_called()
                self.assertEqual(f.c.record(), run_before)
                self.assertEqual(f.c.memory.inspect(), before)
        f.transport.api.responses = entries
        calls = len(f.transport.calls)
        from adp.runtime_limits import capture_measurements, http_request, settings_for
        class Read:
            runtime_settings = settings_for(f.transport)
            @http_request
            def get(self, path, *, seconds=None):
                return f.transport.get(path)
        f.c.transport = Read()  # Actual production request accounting, synthetic server only.
        with capture_measurements() as capture, patch.object(native, "get", wraps=native.get) as query:
            result = f.c.observe_checks(permit)
        row = next(r for r in capture["rows"] if r["name"] == "personal.validation_admission")
        self.assertEqual(row["request_attempts"], 13)
        self.assertEqual(row["transport_calls"], 13)
        self.assertEqual(row["requests_remaining"], 115)
        self.assertLessEqual(row["operation_allowance_seconds"], 150)
        print("TARGETED_VALIDATION", json.dumps({"attempts": row["request_attempts"],
            "transports": row["transport_calls"], "remaining": row["requests_remaining"],
            "synthetic_ci_source_entries": query.call_count}, sort_keys=True), flush=True)
        self.assertEqual(result["status"], "PASS")
        self.assertTrue(result["qualified"])
        self.assertFalse(any("/issues?" in p or "/pulls?" in p for p in f.transport.calls[calls:]))
        self.assertEqual(f.c.record()["observations"], run_before["observations"] + 1)

    def test_targeted_original_failure_retains_known_cause_without_inventing_unknown(self):
        from adp.runtime_limits import causal_details
        f, native, permit = self.validation()
        before, row = f.c.memory.inspect(), f.c.record()
        route = f.prefix + "/issues/1/comments?per_page=100&page=1"
        cause = (("reason", "RESPONSE_UNVERIFIED"), ("request_ordinal", 41),
                 ("last_reached_stage", "http.stop_confirmed"), ("stop_disposition", "CONFIRMED"))
        for known in (True, False):
            f.transport.api.responses[route] = Response(0, None, causal=cause if known else None)
            with self.subTest(known=known), patch.object(native, "get", wraps=native.get) as query, self.assertRaises(ADPError) as caught:
                f.c.observe_checks(permit)
            query.assert_not_called()
            details = causal_details(caught.exception)
            if known:
                self.assertEqual(details["reason"], "RESPONSE_UNVERIFIED")
                self.assertEqual(details["request_ordinal"], 41)
                self.assertEqual(details["last_reached_stage"], "http.stop_confirmed")
                self.assertEqual(details["stop_disposition"], "CONFIRMED")
            else:
                self.assertIsNone(details)
            self.assertEqual(f.c.memory.inspect(), before)
            self.assertEqual(f.c.record(), row)

    def test_native_validation_expired_permit_does_not_read_or_charge(self):
        f, native, permit = self.validation()
        state, task, item = f.c.guard._snapshot(f.c.task_id, permit.decision.baseline.requirement_id)
        f.now = item["active"]["deadline"] + 1
        self.assertLess(f.now, f.personal.plan["window"]["expires_at"])
        before, row, calls = f.c.memory.inspect(), f.c.record(), len(f.transport.calls)
        with patch.object(native, "get", wraps=native.get) as query, self.assertRaisesRegex(ADPError, "validation permit expired or stopped"):
            f.c.observe_checks(permit)
        query.assert_not_called()
        self.assertEqual(f.c.memory.inspect(), before)
        self.assertEqual(f.c.record(), row)
        self.assertEqual(len(f.transport.calls), calls)

    def test_local_preview_is_descriptive_and_expired_handoff_still_releases(self):
        f, _ = self.fixture()
        before = f.c.memory.inspect(); calls = len(f.transport.calls)
        view, _ = f.c.invocation()
        self.assertEqual(view["operation"], "run")
        self.assertEqual(len(f.transport.calls), calls)
        self.assertEqual(f.c.memory.inspect(), before)
        self.assertNotIn("READY", str(view)); self.assertNotIn("ALLOW", str(view))
        f.now = f.personal.plan["window"]["expires_at"] + 1
        with self.assertRaises(ADPError):
            f.c.local()
        _, token = f.c.invocation("handoff")
        self.assertEqual(f.c.run(reviewed=token, authorized=True, operation="handoff")["status"], "HANDED_OFF")
        self.assertEqual(f.requests, [])

    def test_local_index_source_administration_and_owner_refuse_without_remote(self):
        f, _ = self.fixture()
        _, token = f.c.invocation()
        self.assertEqual(f.c.run(reviewed=token, authorized=True)["status"], "LOCAL_DRAFT_CODE_REVIEWED")
        root = f.personal.feature
        before, contexts = f.c.memory.inspect(), len(f.requests)
        content = (root / "product").read_bytes()
        with patch.object(f.transport, "get", side_effect=AssertionError("Local refusal needs no remote inventory")):
            (root / "product").write_text("Changed staged source outside the exact review\n")
            run(root, "add", "--", "product")
            with self.assertRaises(ADPError):
                f.c.verify_draft()
            (root / "product").write_bytes(content); run(root, "add", "--", "product")
            f.c.verify_draft()
            run(root, "checkout", "-b", "foreign-local-subject")
            with self.assertRaises(ADPError):
                f.c.verify_draft()
            run(root, "checkout", f.personal.plan["feature"]["branch"])
            f.c.verify_draft()
            original_url = run(f.a, "remote", "get-url", "forge")
            run(f.a, "remote", "set-url", "forge", "https://github.com/foreign/project.git")
            with self.assertRaises(ADPError):
                f.c.verify_draft()
            run(f.a, "remote", "set-url", "forge", original_url)
            f.c.verify_draft()
            self.assertEqual(f.c.memory.inspect(), before)
            self.assertEqual(len(f.requests), contexts)
            f.c.memory.handoff()
            with self.assertRaises(ADPError):
                f.c.verify_draft()
            self.assertEqual(f.c.status()["status"], "OWNER_NOT_ACTIVE")
            self.assertEqual(len(f.requests), contexts)


class TrackAdmissionDiscoveryTests(unittest.TestCase):
    def fixture(self):
        from personal_track_fixtures import TrackFixture
        f = TrackFixture(methodName="runTest"); f.setUp(); self.addCleanup(f.doCleanups)
        f.enroll_track()
        return f

    def test_post_semantic_track_admission_preserves_complete_original_graph(self):
        f = self.fixture()
        packet = f.scope_only()  # Actual Worker authority and TicketPreparer.
        self.assertEqual(packet.identity.issue_id, f.personal.plan["issue_id"])
        self.assertTrue((f.personal.state / "prepared-track.json").exists())
        self.assertEqual(len(f.requests), 1)
        self.assertEqual(len(f.track.originals), 3)
        self.assertEqual([len(o.issue.relations) for _, o in sorted(f.track.originals.items(), key=lambda pair: pair[1].issue.number)], [0, 1, 1])

    def test_changed_future_original_after_scope_blocks_complete_semantic_admission(self):
        f = self.fixture()
        dispatch = f.dispatch
        def changed(request):
            result = dispatch(request)
            LocalDiscoveryTests.change(self, f, "body", number=3)
            return result
        f.runtime.dispatch.side_effect = changed
        with self.assertRaisesRegex(ADPError, "Native admission context changed"):
            f.scope_only()
        self.assertEqual(len(f.requests), 1)
        self.assertFalse((f.personal.state / "prepared-track.json").exists())
        self.assertEqual(f.c.record()["actions"], {})


class RetainedProductReviewDiscoveryTests(unittest.TestCase):
    def test_retained_review_uses_current_targeted_original_without_new_worker(self):
        from personal_product_fixtures import ProductFixture
        f = ProductFixture(methodName="runTest"); f.setUp(); self.addCleanup(f.doCleanups)
        p = f.product_ready()
        f.create_pr()
        self.assertEqual(f.execute_product("CI", confirm_no_checks=True)["status"], "NOT_REQUIRED")
        proposal = p.execution_preview("REVIEW")
        with patch.object(f.c.workers, "finish", side_effect=KeyboardInterrupt("Retain the actual stopped original Reviewer")), self.assertRaises(KeyboardInterrupt):
            p.execute("REVIEW", reviewed=proposal["approval"], authorized=True)
        pending = [r for r in f.c.workers.records() if r["purpose"] == "product"]
        self.assertEqual(len(pending), 1)
        self.assertEqual(pending[0]["phase"], "STOPPED")
        before, requests, effects = f.c.memory.inspect(), len(f.requests), deepcopy(f.http.effects)
        entries = deepcopy(f.transport.api.responses)
        LocalDiscoveryTests.change(self, f, "body")
        with patch("adp.personal_enrollment._selection", side_effect=AssertionError("No complete inventory for retained review")), \
             self.assertRaisesRegex(ADPError, "Original ticket has unrelated or ambiguous changes"):
            p.execute("REVIEW", reviewed=proposal["approval"], authorized=True)
        self.assertEqual(f.c.memory.inspect(), before)
        self.assertEqual(len(f.requests), requests)
        self.assertEqual(f.http.effects, effects)
        f.transport.api.responses = entries
        with patch("adp.personal_enrollment._selection", side_effect=AssertionError("No complete inventory for retained review")):
            result = p.execute("REVIEW", reviewed=proposal["approval"], authorized=True)
        self.assertEqual(result["status"], "PRODUCT_REVIEWED")
        self.assertEqual(len(f.requests), requests)
        self.assertEqual(f.http.effects, effects)
        _, _, current = f.c.guard._snapshot(f.c.task_id, pending[0]["requirement"])
        old = before["state"]["progress_guard"]["requirements"][pending[0]["requirement"]]
        self.assertEqual(current["sequence"], old["sequence"] + 1)
        self.assertIsNone(current["active"])
