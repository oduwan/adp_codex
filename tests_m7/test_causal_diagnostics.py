"""Issue80 causal facts on existing ports; no GitHub or Codex Worker launch."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from adp.network_git import GitHubCAS, GitHubTarget
from adp.runtime_limits import BudgetRefusal


class Clock:
    def __init__(self): self.now = 0.0
    def __call__(self): return self.now


class CausalDiagnosticsTests(unittest.TestCase):
    def test_personal_authorization_expiry_preserves_cause_and_proven_no_http_launch(self):
        from test_personal_network import PersonalNetworkTests
        f = PersonalNetworkTests(); f.setUp(); self.addCleanup(f.doCleanups)
        clock = Clock()
        def authorize():
            clock.now += 11
            return True
        f.http.authorize_write = authorize
        service = GitHubCAS(f.target, f.http)
        with TemporaryDirectory(prefix="adp-causal-") as directory:
            service.bind_control(Path(directory))
            with patch("time.monotonic", clock), self.assertRaises(BudgetRefusal) as caught:
                service.request("POST", f.target.api + "/git/blobs", {"encoding": "base64", "content": "YQ=="})
            self.assertEqual(caught.exception.reason, "REQUEST_DEADLINE_EXHAUSTED")
            self.assertEqual(service.unconfirmed_contexts(), ())
            f.exchange.assert_not_called()

    def test_signed_verification_expiry_preserves_cause_before_http_supervision(self):
        from test_network_http import make_transport, QUERY
        transport = make_transport()
        clock = Clock()
        original = transport._verified_scope
        def verify():
            result = original()
            clock.now += 11
            return result
        # Bind under the original issuance; delay only the actual request's
        # verification. No real issuer, credential lookup or network is used.
        with (patch("time.monotonic", clock), patch("adp.network_http._supported", return_value=True),
              patch.object(transport, "_verified_scope", side_effect=verify),
              patch("adp.network_http.supervised_output") as launch,
              self.assertRaises(BudgetRefusal) as caught):
            transport.request("POST", "/graphql", QUERY, seconds=10)
        self.assertEqual(caught.exception.reason, "REQUEST_DEADLINE_EXHAUSTED")
        launch.assert_not_called()

class CausalPropagationTests(unittest.TestCase):
    def personal(self):
        from test_personal_network import PersonalNetworkTests
        f = PersonalNetworkTests(); f.setUp(); self.addCleanup(f.doCleanups)
        return f, GitHubCAS(f.target, f.http)

    def test_foreign_prelaunch_refusal_keeps_unknown_stop_and_original_cause(self):
        from adp.network_git import NetworkUncertain
        from adp import runtime_limits as limits
        for kind in (BudgetRefusal, NetworkUncertain):
            with self.subTest(kind=kind.__name__):
                f, service = self.personal()
                error = (kind("OPERATION_TIME_EXHAUSTED", "PRIVATE_EXCEPTION") if kind is BudgetRefusal else
                    kind("PRIVATE_EXCEPTION", reason="TRANSPORT_STOP_UNCONFIRMED"))
                error.request_ordinal, error.last_reached_stage = 7, "http.supervisor_launched"
                def callback(): raise error
                f.http.authorize_write = callback
                with self.assertRaises(kind) as caught:
                    service.request("POST", f.target.api + "/git/blobs", {"encoding": "base64", "content": "YQ=="})
                self.assertIs(caught.exception, error)
                self.assertFalse(getattr(error, "transport_stopped", False))
                self.assertTrue(service.unconfirmed_contexts())
                f.exchange.assert_not_called()
                row = service.measurements[-1]
                self.assertEqual((row["terminal_request_ordinal"], row["terminal_last_reached_stage"]), (7, "http.supervisor_launched"))
                self.assertEqual(row["requests"][0]["ordinal"], 1)
                self.assertEqual(row["requests"][0]["cause_ordinal"], 7)
                self.assertEqual(row["boundaries"]["transport.stop_unconfirmed"], 1)

    def test_untyped_authorization_callback_does_not_prove_stop(self):
        from adp.errors import ADPError
        from adp.network_git import NetworkUncertain
        f, service = self.personal()
        def callback(): raise ADPError("PRIVATE_CALLBACK")
        f.http.authorize_write = callback
        with self.assertRaises(NetworkUncertain) as caught:
            service.request("POST", f.target.api + "/git/blobs", {"encoding": "base64", "content": "YQ=="})
        self.assertEqual(caught.exception.reason, "AUTHORIZATION_UNVERIFIED")
        self.assertNotIn("PRIVATE_CALLBACK", str(caught.exception))
        self.assertTrue(service.unconfirmed_contexts())
        f.exchange.assert_not_called()

    def test_explicit_budget_refusal_is_recorded_on_its_own_budget(self):
        from adp import runtime_limits as limits
        first, second = limits.Budget(0), limits.Budget(0)
        with self.assertRaises(BudgetRefusal): first.check()
        self.assertEqual(tuple(first.refusals), ("OPERATION_TIME_EXHAUSTED",))
        with self.assertRaises(BudgetRefusal), limits.operation_scope(limits.RuntimeSettings(), budget=second):
            # Entry fails on second, independently of first's direct check.
            self.fail("Expired budget entered")
        self.assertEqual(tuple(second.refusals), ("OPERATION_TIME_EXHAUSTED",))
        self.assertEqual(first.refusal_count, 1)

    def test_nested_request_keeps_outer_ordinal_and_distinguishes_observed_from_terminal(self):
        from adp import runtime_limits as limits
        clock = Clock()
        with patch("time.monotonic", clock), limits.capture_measurements() as capture:
            with limits.operation_scope(limits.RuntimeSettings(), name="publication.publish") as budget:
                with limits.request_observation("POST", "/repos/owned/project/git/blobs"):
                    budget.request_deadline()
                    with self.assertRaises(BudgetRefusal):
                        with limits.request_observation("GET", "/user"):
                            deadline = budget.request_deadline()
                            clock.now = deadline
                            budget.check_request(deadline)
                    self.assertEqual(limits.current_request()["ordinal"], 1)
                    limits.reached("effect.observed")
            result = capture["rows"][0]
        self.assertIsNone(result["final_refusal"])
        self.assertIsNone(result["terminal_request_ordinal"])
        self.assertEqual(result["observed_refusals"], ("REQUEST_DEADLINE_EXHAUSTED",))
        self.assertEqual([r["ordinal"] for r in result["requests"]], [1, 2])
        self.assertEqual(result["requests"][1]["cause_ordinal"], 2)
        event = result["requests"][1]["events"][-1]
        self.assertEqual(event["elapsed_seconds"] + event["operation_remaining_seconds"], 150)
        self.assertEqual(event["request_remaining_seconds"], 0)
        self.assertEqual(result["boundaries"]["effect.observed"], 1)
        self.assertNotIn("effect.accounted", result["boundaries"])

    def test_successful_supervisor_launch_and_stop_do_not_invent_wire_dispatch(self):
        from adp import runtime_limits as limits
        from test_network_http import make_transport, response_child, QUERY
        transport = make_transport()
        with limits.capture_measurements() as capture, limits.operation_scope(limits.RuntimeSettings()):
            with limits.request_observation("POST", "/graphql"):
                limits.current_budget().request_deadline()
                with patch("adp.network_http._supported", return_value=True), patch("adp.network_http._child_argv", return_value=response_child()):
                    self.assertEqual(transport.request("POST", "/graphql", QUERY, seconds=3).status, 200)
        events = [v["stage"] for v in capture["rows"][0]["requests"][0]["events"]]
        for stage in ("http.supervision_requested", "http.supervisor_launched", "http.child_exit_observed", "http.stop_confirmed", "http.response_validated"):
            self.assertIn(stage, events)
        self.assertLess(events.index("http.supervision_requested"), events.index("http.supervisor_launched"))
        self.assertNotIn("effect.dispatch_requested", events)
        self.assertNotIn("effect.acknowledged", events)

    def test_unconfirmed_stop_and_unknown_delivery_stay_distinct(self):
        from adp.execution_ports import UnconfirmedValidation
        from adp.network_http import NetworkTransportError
        from adp.network_git import NetworkUncertain
        f, service = self.personal()
        f.exchange.side_effect = UnconfirmedValidation("private-context", "/private/receipt")
        from adp.errors import ADPError
        with self.assertRaises(ADPError) as caught:
            service.request("GET", "/user")
        self.assertEqual(caught.exception.reason, "TRANSPORT_STOP_UNCONFIRMED")
        self.assertTrue(service.unconfirmed_contexts())
        f, service = self.personal()
        f.exchange.side_effect = NetworkTransportError("No response", reason="REQUEST_DEADLINE_EXHAUSTED")
        f.http.authorize_write = lambda: True
        receipts = []
        with self.assertRaises(NetworkUncertain) as caught:
            service.request("POST", f.target.api + "/git/blobs", {"encoding": "base64", "content": "YQ=="}, receipt=lambda *r: receipts.append(r))
        self.assertFalse(service.unconfirmed_contexts())
        self.assertEqual(caught.exception.reason, "REQUEST_DEADLINE_EXHAUSTED")
        self.assertIsNone(receipts[0][0])  # Confirmed stop is not proof of absence.
        self.assertTrue(receipts[0][1]["confirmed"])

    def test_legacy_signed_mutation_and_keyword_read_are_classified_correctly(self):
        import io
        from types import SimpleNamespace
        from unittest.mock import Mock
        from adp.discovery_github import GitHubHTTPTransport
        from adp.execution_github import GitHubMutationTransport
        from adp import runtime_limits as limits
        for port, call, method, route in (
            (GitHubHTTPTransport("synthetic"), lambda p: p.get(path="/repos/owned/project/issues/1"), "GET", "ISSUE"),
            (GitHubMutationTransport("synthetic"), lambda p: p.request("POST", "/repos/owned/project/pulls", {}), "POST", "PULL")):
            response = io.BytesIO(b'{}'); response.code = 200; response.headers = {}
            port._opener = SimpleNamespace(open=Mock(return_value=response))
            with limits.capture_measurements() as capture:
                self.assertEqual(call(port).status, 200)
            observed = capture["rows"][0]["requests"][0]
            self.assertEqual((observed["method"], observed["route_category"], observed["ordinal"]), (method, route, 1))
            self.assertNotIn("supervisor_launched", str(observed))  # urllib is not a supervised child.

    def test_bounded_private_projection_keeps_safe_correlation_not_raw_routes(self):
        import json
        from types import SimpleNamespace
        from adp import runtime_limits as limits
        from adp.personal_cli import _retain_measurements
        with TemporaryDirectory() as directory:
            state = Path(directory); state.chmod(0o700)
            with limits.capture_measurements() as capture, limits.operation_scope(limits.RuntimeSettings(), name="enrollment.selection") as budget:
                for _ in range(20):
                    with limits.request_observation("GET", "/repos/PRIVATE_ACCOUNT/SECRET_NAME/issues?private=ghp_SECRET"):
                        budget.request_deadline()
                        for _ in range(20):limits.reached("transport.stop_confirmed")
            result = _retain_measurements(SimpleNamespace(state=state), capture, 1, command="publish")
            raw = (state / "runtime-diagnostics.json").read_bytes()
            body = json.loads(raw)
            self.assertEqual(result["last_operation"]["name"], "enrollment.selection")
            self.assertTrue(body["truncated"])
            operation = body["operations"][0]
            self.assertEqual(operation["request_records_dropped"], 4)
            self.assertEqual(operation["requests"][-1]["events_dropped"], 5)
            self.assertEqual(operation["requests"][-1]["ordinal"], 20)
            self.assertEqual(result["last_operation"]["stop_observations"]["transport.stop_confirmed"], 400)
            for secret in (b"PRIVATE_ACCOUNT", b"SECRET_NAME", b"ghp_SECRET"):
                self.assertNotIn(secret, raw)

    def test_signed_verifier_unknown_stop_preserves_hazard_and_original_cause(self):
        from adp.execution_ports import UnconfirmedValidation
        from adp.network_git import NetworkUncertain
        from adp.errors import ADPError
        from test_network_http import make_transport, QUERY
        for error in (UnconfirmedValidation("private-context", "/private/stop"),
                NetworkUncertain("Nested unknown stop", reason="TRANSPORT_STOP_UNCONFIRMED"), ADPError("private cause")):
            transport = make_transport()
            target = GitHubTarget("17", "opaque-id", 123, "owned", "project", "work/one")
            service = GitHubCAS(target, transport)
            transport._authority.verify = Mock(side_effect=error)
            with patch("adp.network_http._supported", return_value=True), patch("adp.network_http.supervised_output") as launch, self.assertRaises((ADPError, NetworkUncertain)) as caught:
                service.request("POST", "/graphql", QUERY)
            self.assertTrue(service.unconfirmed_contexts())
            launch.assert_not_called()
            self.assertEqual(caught.exception.reason, "CREDENTIAL_UNAVAILABLE" if type(error) is ADPError else "TRANSPORT_STOP_UNCONFIRMED")
            self.assertNotIn("private", str(caught.exception))

    def test_unknown_inner_stage_is_not_reconstructed_from_outer_events(self):
        from adp import runtime_limits as limits
        error = BudgetRefusal("REQUEST_DEADLINE_EXHAUSTED", "Bounded inner refusal")
        error.request_ordinal = 7
        with limits.capture_measurements() as capture, self.assertRaises(BudgetRefusal), limits.operation_scope(limits.RuntimeSettings()) as budget:
            with limits.request_observation("POST", "/graphql"):
                budget.request_deadline()
                limits.reached("transport.entered")
                raise error
        result = capture["rows"][0]
        self.assertEqual(result["terminal_request_ordinal"], 7)
        self.assertIsNone(result["terminal_last_reached_stage"])
        self.assertEqual(result["requests"][0]["ordinal"], 1)
        self.assertIn("transport.entered", [e["stage"] for e in result["requests"][0]["events"]])

    def test_native_http_refusal_keeps_actual_status_through_public_boundary(self):
        from adp.network_git import NetworkUncertain
        from adp.personal_cli import _run
        from types import SimpleNamespace
        f, service = self.personal()
        f.status = 403
        with self.assertRaises(NetworkUncertain) as caught:service.request("GET", "/user")
        self.assertEqual((caught.exception.reason, caught.exception.http_status), ("GITHUB_RESPONSE_REFUSED", 403))
        with patch("adp.personal_cli.require", side_effect=caught.exception):
            report, code = _run(SimpleNamespace(enroll_command="publish"))
        self.assertEqual(code, 4)
        self.assertEqual(report["blockers"][0]["http_status"], 403)
        self.assertEqual(report["blockers"][0]["request_ordinal"], 1)
