"""Residual F2 production adapter/policy/CLI paths; no real forge or Worker."""
import contextlib
import io
import json
import unittest
from unittest.mock import patch

from adp.cli import main
from adp.network_http import NetworkTransportError
from adp.runtime_limits import reached


class CausalAdapterTests(unittest.TestCase):
    def fixture(self):
        from test_publication_work import PublicationWorkTests
        f = PublicationWorkTests(methodName="runTest")
        self.addCleanup(f.doCleanups)
        return f.stage(1)

    def invoke(self, f, pub):
        # Supply the existing seeded stopped independent review prerequisite;
        # preview, remote, rules, read adapter, CAS and CLI are real methods.
        output = io.StringIO()
        with (patch("adp.personal_cli.PersonalCoordinator", return_value=f.c),
              patch("adp.personal_publication.PersonalPublication", return_value=pub),
              contextlib.redirect_stdout(output)):
            code = main(["personal", "publication-preview", "--repo", str(f.a), "--remote", "forge", "--directory", str(f.directory)])
        return json.loads(output.getvalue()), code

    def test_feature_native_http_refusal_survives_actual_policy_and_cli_adapters(self):
        f, pub, http = self.fixture()
        original = http.request
        def failed(method, path, body, **kwargs):
            if method == "GET" and path == pub.target.api + "/rules/branches/work%2Fissue-1":
                http.last_response = (403, b'{"message":"PRIVATE_ERROR_BODY"}', ())
                from adp.network_http import Response
                return Response(403, b'{"message":"PRIVATE_ERROR_BODY"}')
            return original(method, path, body, **kwargs)
        http.request = failed
        before = pub.c.memory.inspect()
        report, code = self.invoke(f, pub)
        self.assertEqual(code, 4)
        blocker = report["blockers"][0]
        self.assertEqual(blocker["code"], "FEATURE_POLICY_UNVERIFIED")
        self.assertEqual(blocker["cause"]["reason"], "GITHUB_RESPONSE_REFUSED")
        self.assertEqual(blocker["cause"]["http_status"], 403)
        self.assertIsInstance(blocker["cause"]["request_ordinal"], int)
        self.assertNotIn("PRIVATE_ERROR_BODY", json.dumps(report))
        self.assertEqual(pub.c.memory.inspect(), before)
        self.assertFalse(http.server.mutations)

    def native(self, f, pub, http, *, validator=None, exchange=None):
        """Real personal transport; gh identity is synthetic, never consulted."""
        import base64
        from adp.personal_network import PersonalGitHubTransport
        actor = {"fixture": "synthetic normal-user context"}
        native = PersonalGitHubTransport(pub.target, runtime_settings=http.runtime_settings)
        native.bind_repository(pub.target.node_id, pub.target.database_id)
        native._token, native._context, native._version = "SYNTHETIC_ONLY", actor, "0.0.0"
        native.fixture_http_paths = []
        pub.service.transport = native
        self.addCleanup(patch.stopall)
        patch("adp.personal_network._supported", return_value=True).start()
        patch.object(native, "_actor", return_value=actor).start()
        if validator is not None:native.validator = validator(native.validator)
        def reply(raw, seconds, **kwargs):
            request = json.loads(raw)
            native.fixture_http_paths.append(request["path"])
            result = http.request(request["method"], request["path"], request["body"], seconds=seconds)
            return json.dumps({"status": result.status, "body_base64": base64.b64encode(result.body).decode(),
                "headers": http.last_response[2]}).encode()
        patch("adp.personal_network.supervised_output", side_effect=exchange(reply) if exchange else reply).start()
        return native

    def assert_refusal(self, f, pub, http, report, code, reason, *, hazard=False):
        self.assertEqual(code, 4)
        blocker = report["blockers"][0]
        cause = blocker["cause"]
        self.assertEqual(cause["reason"], reason)
        self.assertIsInstance(cause["request_ordinal"], int)
        self.assertEqual(cause["clock"], "OPERATION_MONOTONIC")
        self.assertIn("deadline_seconds", cause)
        self.assertIn("request_remaining_seconds", cause)
        self.assertEqual(bool(pub.service.unconfirmed_contexts()), hazard)
        self.assertFalse(http.server.mutations)
        self.assertIsNone(pub.record())
        self.assertFalse(pub.c.memory.inspect()["state"]["execution"]["actions"])
        self.assertNotIn("PRIVATE_SECRET", json.dumps(report))
        self.assertNotIn("transport_stopped", json.dumps(cause))
        return cause

    def test_actual_prelaunch_deadline_reaches_cli_without_launch_or_new_authority(self):
        from test_causal_diagnostics import Clock
        clock = Clock()
        f, pub, http = self.fixture()
        target = pub.target.api + "/rules/branches/work%2Fissue-1"
        def validator(real):
            def check(method, path, body, seconds):
                result = real(method, path, body, seconds)
                if path == target:clock.now += 11
                return result
            return check
        native = self.native(f, pub, http, validator=validator)
        before = pub.c.memory.inspect()
        with patch("time.monotonic", clock):report, code = self.invoke(f, pub)
        cause = self.assert_refusal(f, pub, http, report, code, "REQUEST_DEADLINE_EXHAUSTED")
        self.assertEqual((cause["phase"], cause["causal_clock"]), ("BUDGET", "OPERATION_MONOTONIC"))
        self.assertEqual(cause["stop_disposition"], "CONFIRMED")
        self.assertLess(cause["request_remaining_seconds"], 0)
        self.assertNotIn(target, native.fixture_http_paths)
        self.assertEqual(pub.c.memory.inspect(), before)
        self.assertNotEqual(report["status"], "PUBLICATION_PROPOSED")

    def supervised_failure(self, *, unconfirmed=False):
        import sys
        from adp.network_http import supervised_output as actual_output
        from adp.execution_ports import UnconfirmedValidation
        f, pub, http = self.fixture()
        target = pub.target.api + "/rules/branches/work%2Fissue-1"
        children = []
        def exchange(real):
            def reply(raw, seconds, **kwargs):
                if json.loads(raw)["path"] != target:return real(raw, seconds, **kwargs)
                children.append(1)
                argv = (sys.executable, "-I", "-B", "-c", "import sys;sys.stdin.buffer.read();print('invalid-json')")
                with patch("adp.network_http._child_argv", return_value=argv):
                    if unconfirmed:
                        with patch("adp.network_http.validation_stopped", side_effect=UnconfirmedValidation("private-context", "/PRIVATE_SECRET/receipt")):
                            return actual_output(raw, seconds, **kwargs)
                    return actual_output(raw, seconds, **kwargs)
            return reply
        self.native(f, pub, http, exchange=exchange)
        before = pub.c.memory.inspect()
        report, code = self.invoke(f, pub)
        reason = "TRANSPORT_STOP_UNCONFIRMED" if unconfirmed else "RESPONSE_UNVERIFIED"
        cause = self.assert_refusal(f, pub, http, report, code, reason, hazard=unconfirmed)
        self.assertEqual(children, [1])
        self.assertEqual(cause["stop_disposition"], "UNCONFIRMED" if unconfirmed else "CONFIRMED")
        self.assertEqual(pub.c.memory.inspect(), before)
        boundaries = report["runtime_diagnostics"]["last_operation"]["stop_observations"]
        self.assertEqual(boundaries["transport.stop_unconfirmed"], int(unconfirmed))

    def test_actual_stopped_supervised_failure_remains_uncertain_through_cli(self):
        self.supervised_failure()

    def test_actual_unconfirmed_stop_is_identifiable_and_hazard_not_cleared(self):
        self.supervised_failure(unconfirmed=True)

    def test_nested_request_identity_does_not_borrow_outer_stop_or_deadline(self):
        from pathlib import Path
        from types import SimpleNamespace
        from adp.network_git import GitHubCAS
        from adp.runtime_limits import current_request
        f, pub, http = self.fixture()
        inner_identity = {}
        def inner(method, path, body, **kwargs):
            reached("http.supervisor_launched")
            error = NetworkTransportError("PRIVATE_SECRET", reason="RESPONSE_UNVERIFIED")
            error.last_reached_stage = "http.supervisor_launched"
            inner_identity["ordinal"] = current_request()["ordinal"]
            raise error
        inner_service = GitHubCAS(pub.target, SimpleNamespace(bind_repository=lambda *a: None, request=inner), clock=pub.clock)
        control = Path(f.base / "nested-control"); control.mkdir(mode=0o700); inner_service.bind_control(control)
        real = http.request
        def failed(method, path, body, **kwargs):
            if path == pub.target.api + "/rules/branches/work%2Fissue-1":
                from adp.personal_network import PersonalDiscoveryRead
                from adp.github_rules import checked
                checked(PersonalDiscoveryRead(inner_service), "personal/project", "/user").raise_cause()
                raise AssertionError("Required inner response must refuse")
            return real(method, path, body, **kwargs)
        http.request = failed
        report, code = self.invoke(f, pub)
        cause = self.assert_refusal(f, pub, http, report, code, "RESPONSE_UNVERIFIED", hazard=True)
        self.assertEqual(cause["request_ordinal"], inner_identity["ordinal"])
        self.assertEqual(cause["last_reached_stage"], "http.supervisor_launched")
        self.assertEqual(cause["stop_disposition"], "CONFIRMED")  # Inner stop only.
        self.assertFalse(inner_service.unconfirmed_contexts())
        self.assertTrue(pub.service.unconfirmed_contexts())  # Outer callback does not prove stop.

    def test_exact_private_plan_403_is_handled_then_preview_succeeds(self):
        from test_publication_work import PublicationWorkTests
        fixture = PublicationWorkTests(methodName="runTest"); self.addCleanup(fixture.doCleanups)
        f, pub, http = fixture.stage(1, plan_disabled=True)
        before = pub.c.memory.inspect()
        report, code = self.invoke(f, pub)
        self.assertEqual((code, report["status"]), (0, "PUBLICATION_PROPOSED"))
        self.assertEqual(report["result"]["plan_policy"]["availability"], "PLAN_UNAVAILABLE")
        self.assertEqual(report["blockers"], [])
        self.assertEqual(pub.c.memory.inspect(), before)
        self.assertFalse(http.server.mutations)
        self.assertIn("GITHUB_RESPONSE_REFUSED", report["runtime_diagnostics"]["last_operation"]["observed_refusals"])
        self.assertIsNone(report["runtime_diagnostics"]["last_operation"]["final_refusal"])

    def test_handled_plan_refusal_is_not_cause_of_later_unrelated_refusal(self):
        from test_publication_work import PublicationWorkTests
        fixture = PublicationWorkTests(methodName="runTest"); self.addCleanup(fixture.doCleanups)
        f, pub, http = fixture.stage(1, plan_disabled=True)
        real, reached_later = http.request, []
        def changed(method, path, body, **kwargs):
            result = real(method, path, body, **kwargs)
            if path == pub.target.api + "/branches/trunk/protection":
                # The rules/classic403 fallback fully succeeds; the next
                # independent original-window predicate then refuses.
                reached_later.append(path)
                pub.clock = lambda: f.now + 400
            return result
        http.request = changed
        report, code = self.invoke(f, pub)
        self.assertEqual(code, 4)
        self.assertEqual(len(reached_later), 1)
        self.assertNotIn("cause", report["blockers"][0])
        self.assertIn("GITHUB_RESPONSE_REFUSED", report["runtime_diagnostics"]["last_operation"]["observed_refusals"])
        self.assertIsNone(report["runtime_diagnostics"]["last_operation"]["final_refusal"])
        self.assertFalse(http.server.mutations)

    def test_genuinely_unknown_transport_does_not_invent_http_or_reason(self):
        from adp.network_http import Response
        for unknown in ("exception", "non_http_status"):
            f, pub, http = self.fixture()
            real = http.request
            def failed(method, path, body, **kwargs):
                if path == pub.target.api + "/rules/branches/work%2Fissue-1":
                    if unknown == "exception":raise OSError("PRIVATE_SECRET")
                    return Response(0, b"")  # Unavailable, not an actual GitHub HTTP refusal.
                return real(method, path, body, **kwargs)
            http.request = failed
            with self.subTest(unknown=unknown):
                report, code = self.invoke(f, pub)
                cause = self.assert_refusal(f, pub, http, report, code, "UNKNOWN", hazard=unknown == "exception")
                self.assertIsNone(cause["http_status"])
                self.assertEqual(cause["stop_disposition"], "UNCONFIRMED" if unknown == "exception" else "CONFIRMED")

    def product_fixture(self):
        from test_product_work import ProductWorkTests
        from personal_product_fixtures import accepted_native_fixture
        f = ProductWorkTests(methodName="runTest"); f.setUp(); self.addCleanup(f.doCleanups)
        product = f.seeded()
        accepted_native_fixture(f, product, 1)
        return f, product

    def invoke_product(self, f, product, action="pr-preview", extra=()):
        output = io.StringIO()
        # Only assembly of the explicit seeded independent review prerequisite;
        # personal/Codex dispatch, Product, policy, forge and read ports run.
        with (patch("adp.personal_product_cli.ProductCoordinator", return_value=f.c),
              patch("adp.personal_product_cli.PersonalProduct", return_value=product), contextlib.redirect_stdout(output)):
            code = main(["codex", action, "--personal", "--repo", str(f.a), "--remote", "forge", "--directory", str(f.directory),
                "--title", "Original task", "--body", "Refs #1", *extra])
        return json.loads(output.getvalue()), code

    def test_product_native_policy_http_refusal_reaches_actual_codex_cli(self):
        from adp.network_http import Response
        f, product = self.product_fixture()
        real, hits = f.http.request, []
        def failed(method, path, body, **kwargs):
            if path == product.target.api + "/rules/branches/trunk?per_page=100&page=1":
                hits.append(path)
                f.http.last_response = (403, b'{"message":"PRIVATE_SECRET"}', ())
                return Response(403, b'{"message":"PRIVATE_SECRET"}')
            return real(method, path, body, **kwargs)
        f.http.request = failed
        before = f.c.memory.inspect()
        report, code = self.invoke_product(f, product)
        self.assertEqual(code, 4)
        self.assertEqual(report["blockers"][0]["code"], "GITHUB_RESPONSE_REFUSED")
        self.assertEqual(report["blockers"][0]["cause"]["http_status"], 403)
        self.assertEqual(report["blockers"][0]["operation"], "pr-preview")
        self.assertEqual(len(hits), 1)
        self.assertEqual(f.c.memory.inspect(), before)
        self.assertFalse(f.http.effects)
        self.assertNotIn("PRIVATE_SECRET", json.dumps(report))

    def test_forge_inventory_failure_survives_response_translation_and_cli(self):
        f, product = self.product_fixture()
        real, hits = f.http.request, []
        def failed(method, path, body, **kwargs):
            if method == "GET" and path.startswith(product.target.api + "/pulls?"):
                hits.append(path)
                reached("http.supervisor_launched")
                raise NetworkTransportError("PRIVATE_SECRET", reason="RESPONSE_UNVERIFIED")
            return real(method, path, body, **kwargs)
        f.http.request = failed
        before = f.c.memory.inspect()
        report, code = self.invoke_product(f, product)
        self.assertEqual(code, 4)
        cause = report["blockers"][0]["cause"]
        self.assertEqual(cause["reason"], "RESPONSE_UNVERIFIED")
        self.assertEqual(cause["route_category"], "PULL")
        self.assertEqual(cause["stop_disposition"], "CONFIRMED")
        self.assertEqual(len(hits), 1)
        self.assertEqual(f.c.memory.inspect(), before)
        self.assertFalse(f.http.effects)
        self.assertFalse(product.service.unconfirmed_contexts())

    def test_lost_post_response_is_handled_when_actual_forge_observation_succeeds(self):
        f, product = self.product_fixture()
        proposal, code = self.invoke_product(f, product)
        self.assertEqual(code, 0, proposal)
        f.http.loss = "after"
        real = f.http.request
        def failed(*args, **kwargs):
            try:return real(*args, **kwargs)
            except NetworkTransportError as error:
                error.reason = "RESPONSE_UNVERIFIED"
                raise
        f.http.request = failed
        report, code = self.invoke_product(f, product, "pr-create", ("--reviewed", proposal["approval"], "--authorize-pr",
            "--authorize-memory-write", "--assume-administrative-quiescence", "--confirm-project-rules"))
        self.assertEqual((code, report["status"]), (0, "PR_PRESENT"), report)
        self.assertEqual(report["blockers"], [])
        self.assertEqual(len(f.http.effects), 1)
        self.assertIn("RESPONSE_UNVERIFIED", report["runtime_diagnostics"]["last_operation"]["observed_refusals"])
        self.assertIsNone(report["runtime_diagnostics"]["last_operation"]["final_refusal"])
        self.assertFalse(product.service.unconfirmed_contexts())

    def test_closed_response_cause_does_not_become_authority_or_change_legacy_values(self):
        from adp.discovery_github import Response
        from adp.errors import ADPError
        original = Response(0, None)
        response = Response(0, None, causal=(("reason", "RESPONSE_UNVERIFIED"), ("request_ordinal", 2),
            ("stop_disposition", "CONFIRMED"), ("last_reached_stage", "http.stop_confirmed")))
        self.assertEqual(response, original)  # Existing body/header equality unchanged.
        self.assertNotIn("causal", repr(response))
        with self.assertRaises(ADPError) as caught:response.raise_cause()
        self.assertFalse(hasattr(caught.exception, "transport_stopped"))
        self.assertTrue(caught.exception.required_observation)
        self.assertNotIn("required_observation", dict(caught.exception.causal))
        self.assertEqual(dict(caught.exception.causal)["stop_disposition"], "CONFIRMED")
        large = Response(0, None, causal=(("reason", "RESPONSE_UNVERIFIED"), ("clock", "OPERATION_MONOTONIC"), ("deadline_seconds", 10**1000)))
        self.assertNotIn("deadline_seconds", dict(large.causal))
        for raw in ((("reason", "PRIVATE_SECRET"), ("request_ordinal", True), ("last_reached_stage", "/PRIVATE_SECRET")),
                (("reason", "RESPONSE_UNVERIFIED"), ("transport_stopped", True)), (("reason", "RESPONSE_UNVERIFIED"),) * 100):
            value = Response(0, None, causal=raw)
            self.assertIsNone(value.causal)
            self.assertIsNone(value.raise_cause())

    def test_required_original_and_pagination_failures_survive_m4_conversion(self):
        f, pub, http = self.fixture()
        original = http.request
        for suffix in ("/issues/1", "/issues/1/comments?per_page=100&page=1"):
            hits = []
            def failed(method, path, body, **kwargs):
                if path == pub.target.api + suffix:
                    hits.append(path)
                    raise NetworkTransportError("PRIVATE_SECRET", reason="RESPONSE_UNVERIFIED")
                return original(method, path, body, **kwargs)
            http.request = failed
            before = pub.c.memory.inspect()
            with self.subTest(route=suffix):
                report, code = self.invoke(f, pub)
                cause = self.assert_refusal(f, pub, http, report, code, "RESPONSE_UNVERIFIED")
                self.assertEqual(cause["route_category"], "COMMENT" if "/comments" in suffix else "ISSUE")
                self.assertEqual(len(hits), 1)
                self.assertEqual(pub.c.memory.inspect(), before)

    def test_normal_m4_unavailable_response_does_not_become_terminal_by_itself(self):
        from types import SimpleNamespace
        from adp.discovery_github import GitHubDiscoveryAdapter, Response
        cause = (("reason", "GITHUB_RESPONSE_REFUSED"), ("http_status", 403), ("request_ordinal", 1))
        response = Response(403, None, causal=cause)
        observer = GitHubDiscoveryAdapter("personal/project", SimpleNamespace(get=lambda _: response), max_requests=1)
        observer._requests, observer._halt = 0, False
        actual = observer._get("/repos/personal/project")
        self.assertEqual((actual.status, actual.causal), (response.status, response.causal))
        self.assertTrue(observer._halt)
        self.assertEqual(observer._get("/repos/personal/project").status, -1)

    def test_required_current_push_observation_refusal_is_not_a_missing_effect(self):
        f, pub, http = self.fixture()
        proposal = pub.preview()
        result = pub.publish(reviewed=proposal["approval"], authorized=True, assume_quiescence=True, confirm_project_rules=True)
        self.assertEqual(result["status"], "PUBLISHED_UNACCEPTED")
        marker = pub.personal.state / "runtime-diagnostics.json"
        marker.write_bytes(b"prior external operation receipt")
        original = http.request
        def failed(method, path, body, **kwargs):
            if path == "/graphql":raise NetworkTransportError("PRIVATE_SECRET", reason="RESPONSE_UNVERIFIED")
            return original(method, path, body, **kwargs)
        http.request = failed
        before = pub.c.memory.inspect()
        output = io.StringIO()
        with (patch("adp.personal_cli.PersonalCoordinator", return_value=f.c),
              patch("adp.personal_publication.PersonalPublication", return_value=pub), contextlib.redirect_stdout(output)):
            code = main(["personal", "publication-status", "--repo", str(f.a), "--remote", "forge", "--directory", str(f.directory)])
        report = json.loads(output.getvalue())
        self.assertEqual(code, 4)
        self.assertEqual(report["blockers"][0]["cause"]["reason"], "RESPONSE_UNVERIFIED")
        self.assertEqual(marker.read_bytes(), b"prior external operation receipt")
        self.assertEqual(pub.c.memory.inspect(), before)
        self.assertEqual(sum(kind == "ref" for kind, _ in http.server.mutations), 1)

    def test_valid_response_blocked_by_current_rate_control_keeps_known_predicate(self):
        from adp.network_http import Response
        f, pub, http = self.fixture()
        real = http.request
        def failed(method, path, body, **kwargs):
            if path == pub.target.api + "/rules/branches/work%2Fissue-1":
                http.last_response = (200, b'[]', (("x-ratelimit-remaining", "0"),))
                return Response(200, b'[]')
            return real(method, path, body, **kwargs)
        http.request = failed
        report, code = self.invoke(f, pub)
        self.assertEqual(code, 4)
        self.assertEqual(report["blockers"][0]["cause"]["reason"], "GITHUB_CONTROL_UNVERIFIED")
        self.assertEqual(report["blockers"][0]["cause"]["http_status"], 200)
        # This response has no original exception/correlation receipt; do not
        # borrow an ordinal/deadline from a previous successful request.
        self.assertIsNone(report["blockers"][0]["cause"]["request_ordinal"])
        self.assertFalse(http.server.mutations)
