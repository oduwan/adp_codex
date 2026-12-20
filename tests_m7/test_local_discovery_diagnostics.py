"""Issue77 F1: actual admission scopes and the existing bounded projection."""
from contextlib import nullcontext
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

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
        entries = []

        class Read:
            runtime_settings = limits.settings_for(f.transport)

            @limits.http_request
            def get(self, path, *, seconds=None):
                entries.append(path)
                return f.transport.get(path)
        f.c.transport = Read()  # Real Budget/capture; synthetic API only.
        before, run, workers = f.c.memory.inspect(), f.c.record(), len(f.requests)
        with limits.capture_measurements() as capture:
            f.c.validation_subject(permit)  # Actual named production scope.
        self.assertEqual(len(capture["rows"]), 1)
        _, body = self.retained(f.personal, capture, NAMES[0])
        operation = body["operations"][0]
        self.assertEqual(len(entries), 12)
        self.assertEqual((operation["request_attempts"], operation["transport_calls"]), (len(entries), len(entries)))
        self.assertEqual(operation["requests_remaining"], operation["request_limit"] - len(entries))
        self.assertEqual(body["request_accounting"]["completed"]["transport_calls"], len(entries))
        self.assertEqual(operation["outcome"], "RETURNED")
        self.assertEqual(f.c.memory.inspect(), before)
        self.assertEqual(f.c.record(), run)
        self.assertEqual(len(f.requests), workers)

    def test_review_root_and_nested_scope_keep_original_budget_without_progression(self):
        from adp.network_git import GitHubCAS
        from adp.personal_product_review import ProductCoordinator
        from test_personal_network import PersonalNetworkTests

        class AdmissionObserved(Exception):
            pass

        def stop_after_admission():
            raise AdmissionObserved

        f = PersonalNetworkTests(methodName="runTest"); f.setUp(); self.addCleanup(f.doCleanups)
        service = GitHubCAS(f.target, f.http)
        coordinator = ProductCoordinator.__new__(ProductCoordinator)
        coordinator.recoverable = lambda: False
        coordinator.requirement = lambda _: "original"
        coordinator.task_id = "fixture"
        coordinator.guard = SimpleNamespace(_snapshot=lambda *_: (None, None,
            {"active": {"deadline": 120, "started": 90}, "mode": "running"}))
        coordinator.clock = lambda: 100
        coordinator.live = coordinator.local = lambda: None
        coordinator.workers = SimpleNamespace(fence=lambda: None)
        coordinator.original_approval = stop_after_admission
        for status in (200, 403):
            f.status = status
            for parent_name in (None, "publication.publish"):
                with self.subTest(status=status, parent=parent_name), TemporaryDirectory() as directory:
                    personal = SimpleNamespace(state=Path(directory)); personal.state.chmod(0o700)
                    caught = None
                    with patch("time.monotonic", return_value=100), limits.capture_measurements() as capture:
                        try:
                            scope = limits.operation_scope(limits.RuntimeSettings(), name=parent_name) if parent_name else nullcontext()
                            with scope as parent:
                                def original():
                                    actual = limits.current_budget()
                                    if parent is not None:
                                        self.assertIs(actual, parent)
                                    self.assertEqual(actual.end - limits.time.monotonic(), 20)
                                    return service.request("GET", "/user")
                                coordinator.product = SimpleNamespace(service=service, original=original)
                                try:
                                    coordinator.resume_product_review({"view": {"expires_at": 140}})
                                except AdmissionObserved:
                                    pass  # The actual recovery owner completed its scoped read.
                        except NetworkUncertain as error:
                            caught = error
                    self.assertEqual(len(capture["rows"]), 1)
                    result, body = self.retained(personal, capture, parent_name or NAMES[1])
                    last = result["last_operation"]
                    spans = body["operations"][0]["spans"]
                    admission = next(span for span in spans if span["name"] == NAMES[1])
                    self.assertEqual(admission["parent_offset_seconds"] is not None, parent_name is not None)
                    self.assertEqual(body["request_accounting"]["completed"]["completed_roots"], 1)
                    self.assertEqual((last["request_attempts"], last["transport_calls"], last["requests_remaining"]), (1, 1, 127))
                    self.assertEqual(body["operations"][0]["outcome"], "RETURNED" if status == 200 else "ERROR")
                    if status == 403:
                        self.assertIsNotNone(caught)
                        self.assertEqual((caught.reason, caught.http_status, caught.request_ordinal), ("GITHUB_RESPONSE_REFUSED", 403, 1))
                        self.assertEqual(last["final_refusal"], caught.reason)
                        self.assertEqual(last["terminal_request_ordinal"], caught.request_ordinal)
                        self.assertEqual(last["terminal_last_reached_stage"], caught.last_reached_stage)
                    else:
                        self.assertIsNone(caught)
                        self.assertIsNone(last["final_refusal"])
        self.assertTrue(all(call["method"] == "GET" for call in f.calls if call["kind"] == "http"))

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
