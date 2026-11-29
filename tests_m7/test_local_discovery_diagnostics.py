"""Issue77 F1: actual admission scopes and the existing bounded projection."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from adp.errors import ADPError
from adp.network_git import NetworkUncertain
from adp.personal_cli import STATUSES, _retain_measurements
from adp import runtime_limits as limits


NAMES = ("personal.validation_admission", "product.review_admission")


class LocalDiscoveryDiagnosticTests(unittest.TestCase):
    def retained(self, personal, capture, name, *, command="publish"):
        result = _retain_measurements(personal, capture, 1, command=command)
        self.assertEqual(result["status"], "RETAINED")
        body = json.loads((personal.state / "runtime-diagnostics.json").read_bytes())
        self.assertEqual(result["last_operation"]["name"], name)
        self.assertEqual(body["operations"][-1]["name"], name)
        raw, projected = capture["rows"][-1], body["operations"][-1]
        for field in ("request_attempts", "transport_calls", "request_limit", "requests_remaining",
                      "operation_allowance_seconds", "final_refusal", "terminal_request_ordinal",
                      "terminal_last_reached_stage", "boundaries"):
            self.assertEqual(projected[field], raw[field], field)
        self.assertEqual(len(projected["requests"]), len(raw["requests"]))
        for original, retained in zip(raw["requests"], projected["requests"]):
            for field in ("ordinal", "cause_ordinal", "method", "route_category", "clock",
                          "deadline_seconds", "events", "events_dropped"):
                self.assertEqual(retained[field], original.get(field), field)
        return result, body

    def test_validation_root_keeps_source_owned_name_and_actual_request_counts(self):
        from test_local_discovery import LocalDiscoveryTests
        helper = LocalDiscoveryTests(methodName="runTest")
        self.addCleanup(helper.doCleanups)
        f, _, permit = helper.validation()
        class Read:
            runtime_settings = limits.settings_for(f.transport)
            @limits.http_request
            def get(self, path, *, seconds=None):
                return f.transport.get(path)
        f.c.transport = Read()  # Real Budget/capture; synthetic API only.
        before, run, workers = f.c.memory.inspect(), f.c.record(), len(f.requests)
        with limits.capture_measurements() as capture:
            f.c.validation_subject(permit)  # Actual named production scope.
        self.assertEqual(len(capture["rows"]), 1)
        _, body = self.retained(f.personal, capture, NAMES[0])
        operation = body["operations"][0]
        self.assertEqual((operation["request_attempts"], operation["transport_calls"], operation["requests_remaining"]), (13, 13, 115))
        self.assertEqual(operation["outcome"], "RETURNED")
        self.assertEqual(f.c.memory.inspect(), before)
        self.assertEqual(f.c.record(), run)
        self.assertEqual(len(f.requests), workers)

    def test_review_root_and_nested_scope_keep_original_budget_without_progression(self):
        from personal_product_fixtures import ProductFixture
        from test_local_discovery import LocalDiscoveryTests
        f = ProductFixture(methodName="runTest"); f.setUp(); self.addCleanup(f.doCleanups)
        product = f.product_ready(); f.create_pr()
        self.assertEqual(f.execute_product("CI", confirm_no_checks=True)["status"], "NOT_REQUIRED")
        proposal = product.execution_preview("REVIEW")
        with patch.object(f.c.workers, "finish", side_effect=KeyboardInterrupt("Retain stopped fixture review")), self.assertRaises(KeyboardInterrupt):
            product.execute("REVIEW", reviewed=proposal["approval"], authorized=True)
        entry = next(row for row in product.record()["execution"] if row["approval"] == proposal["approval"])
        LocalDiscoveryTests.change(self, f, "body")
        before, run, requests, effects = f.c.memory.inspect(), f.c.record(), len(f.requests), deepcopy(f.http.effects)
        for parent_name in (None, "publication.publish"):
            with self.subTest(parent=parent_name), limits.capture_measurements() as capture:
                if parent_name is None:
                    with self.assertRaisesRegex(ADPError, "Original ticket has unrelated or ambiguous changes"):
                        f.c.resume_product_review(entry)
                else:
                    with limits.operation_scope(limits.RuntimeSettings(), name=parent_name) as parent:
                        deadline, request_limit = parent.end, parent.maximum_calls
                        with self.assertRaisesRegex(ADPError, "Original ticket has unrelated or ambiguous changes"):
                            f.c.resume_product_review(entry)
                        self.assertIs(limits.current_budget(), parent)
                        self.assertLessEqual(parent.end, deadline)
                        self.assertEqual(parent.maximum_calls, request_limit)
                self.assertEqual(len(capture["rows"]), 1)
                _, body = self.retained(f.personal, capture, parent_name or NAMES[1])
                self.assertGreater(body["operations"][0]["request_attempts"], 0)
                self.assertEqual(body["operations"][0]["outcome"], "ERROR" if parent_name is None else "RETURNED")
                self.assertEqual(f.c.memory.inspect(), before)
                self.assertEqual(f.c.record(), run)
                self.assertEqual(len(f.requests), requests)
                self.assertEqual(f.http.effects, effects)

    def test_named_scopes_preserve_nested_cause_and_parent_request_identity(self):
        for name in NAMES:
            with self.subTest(name=name), TemporaryDirectory() as directory:
                personal = SimpleNamespace(state=Path(directory)); personal.state.chmod(0o700)
                with limits.capture_measurements() as capture, self.assertRaises(NetworkUncertain):
                    with limits.operation_scope(limits.RuntimeSettings(), name="publication.publish") as parent:
                        deadline = parent.end
                        with limits.operation_scope(limits.RuntimeSettings(), name=name, seconds=20) as nested:
                            self.assertIs(nested, parent)
                            self.assertLessEqual(nested.end, deadline)
                            with limits.request_observation("GET", "/repos/private/name/issues/1"):
                                parent.request_deadline(); parent.transport_calls += 1
                                limits.reached("transport.entered")
                                limits.reached("transport.stop_unconfirmed")
                                raise NetworkUncertain("private payload must not escape", reason="RESPONSE_UNVERIFIED")
                self.assertEqual(len(capture["rows"]), 1)
                result, body = self.retained(personal, capture, "publication.publish")
                last = result["last_operation"]
                self.assertEqual((last["request_attempts"], last["transport_calls"], last["requests_remaining"]), (1, 1, 127))
                self.assertEqual(last["final_refusal"], "RESPONSE_UNVERIFIED")
                self.assertEqual(last["terminal_request_ordinal"], 1)
                self.assertEqual(last["terminal_last_reached_stage"], "transport.stop_unconfirmed")
                self.assertEqual(last["stop_observations"]["transport.stop_unconfirmed"], 1)
                self.assertNotIn("private", json.dumps(body))

    def test_unknown_names_stay_closed_and_status_does_not_overwrite_evidence(self):
        with TemporaryDirectory() as directory:
            personal = SimpleNamespace(state=Path(directory)); personal.state.chmod(0o700)
            for name in ("PRIVATE_TOKEN", NAMES[0] + ".unknown", NAMES[1] + ".unknown"):
                with self.subTest(name=name), limits.capture_measurements() as capture:
                    with limits.operation_scope(limits.RuntimeSettings(), name=name):
                        pass
                self.retained(personal, capture, "UNAVAILABLE")
                self.assertNotIn(name, (personal.state / "runtime-diagnostics.json").read_text())
            diagnostic = personal.state / "runtime-diagnostics.json"
            original = diagnostic.read_bytes(); original_hash = hashlib.sha256(original).hexdigest()
            for name in NAMES:
                for command in STATUSES:
                    with self.subTest(name=name, command=command), limits.capture_measurements() as capture:
                        with limits.operation_scope(limits.RuntimeSettings(), name=name):
                            pass
                    result = _retain_measurements(personal, capture, 1, command=command)
                    self.assertEqual(result["status"], "OBSERVED_NOT_PERSISTED")
                    self.assertEqual(result["last_operation"]["name"], name)
                    self.assertEqual(diagnostic.read_bytes(), original)
                    self.assertEqual(hashlib.sha256(diagnostic.read_bytes()).hexdigest(), original_hash)
