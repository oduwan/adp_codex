"""H5 measured production CLI controls; disposable native children, no model/GitHub."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from adp.errors import ADPError
from adp.network_git import GitHubTarget
from adp.personal_cli import DIAGNOSTIC_RECORD_LIMIT, _retain_measurements
from adp.personal_publication import PersonalPublication
from adp.discovery_types import Identity
from adp.runtime_limits import (RuntimeSettings, causal_details, causal_require, capture_measurements,
    current_budget, current_request, operation_scope)
from adp.discovery_schema import typed
from personal_track_fixtures import TrackTransport
from test_personal_hotfix_lifecycle import LifecycleCLI
import test_lifecycle_consumers as consumers


def controlled_request_deadline(native, method, route, body, *, seconds, marker, timeout):
    """Run the actual native supervisor with a finite, local credential/HTTP fixture."""
    budget, row = current_budget(), current_request()
    deadline = budget.started + row['deadline_seconds']
    native.bind_repository(native.target.node_id, native.target.database_id)
    actor = {'fixture': 'controlled actor'}
    reply = json.dumps(dict(context=actor, token='PRIVATE_FIXTURE_CREDENTIAL', version='2.0.0')).encode()
    credential_script = 'import sys;sys.stdin.buffer.read();sys.stdout.buffer.write(' + repr(reply) + ')'
    stalled = ('import os,sys,time;from pathlib import Path;sys.stdin.buffer.read();'
               'Path(sys.argv[1]).touch();'
               'os.write(1, bytes([1])) if os.environ.get("ADP_HTTP_OBSERVATION") == "1" else None;'
               'time.sleep(20)')
    credential = native._credential
    actual_clock = time.monotonic
    offset = 0

    def authorize(seconds):
        nonlocal offset
        token = credential(seconds)
        if timeout == 'after_credential':
            offset = deadline - actual_clock() + .001
        return token

    def child(filename):
        if filename == 'personal_network_child.py':
            args = (stalled, str(marker.with_suffix('.credential'))) if timeout == 'credential' else (credential_script,)
        else:
            args = (stalled, str(marker))
        return (sys.executable, '-I', '-B', '-c', *args)

    with (patch.object(native, '_actor', return_value=actor),
          patch.object(native, '_credential', authorize),
          patch('adp.personal_network._supported', return_value=True),
          patch('adp.network_http._child_argv', side_effect=child),
          patch('time.monotonic', side_effect=lambda: actual_clock() + offset)):
        return native.request(method, route, body, seconds=seconds)


class DiagnosticRetentionTests(unittest.TestCase):
    def test_write_expiry_during_credential_preparation_prevents_http_launch(self):
        """The real Personal transport rechecks UTC after credential preparation."""
        from adp.network_git import GitHubCAS, NetworkUncertain
        from adp.personal_report import PersonalReportTransport
        from adp.runtime_limits import authorize_consent_window

        with TemporaryDirectory() as name:
            now = [1000]
            clock = lambda: now[0]
            window = {'issued_at': 1000, 'expires_at': 1300}
            target = GitHubTarget('17', 'R1', 17, 'personal', 'project', 'work/issue-1')

            def authorize():
                authorize_consent_window(window, clock, 'product_write')
                return True

            def credential(seconds):
                self.assertGreater(seconds, 0)
                now[0] = window['expires_at']
                return 'PRIVATE_FIXTURE_CREDENTIAL'

            native = PersonalReportTransport(target, authorize_write=authorize)
            native.bind_repository(target.node_id, target.database_id)
            service = GitHubCAS(target, native, personal=True)
            service.bind_control(Path(name))
            with (patch.object(native, '_credential', side_effect=credential),
                  patch('adp.personal_network._supported', return_value=True),
                  patch('adp.network_http.subprocess.Popen', side_effect=AssertionError('HTTP must not launch')),
                  capture_measurements() as measured, service.bounded(seconds=10),
                  self.assertRaises(NetworkUncertain) as stopped):
                service.request('POST', target.api + '/issues/1/comments', {'body': 'Controlled effect'}, seconds=10)
            cause = causal_details(stopped.exception)
            self.assertEqual((cause['reason'], cause['phase'], cause['expires_at_utc']),
                ('CONSENT_EXPIRED', 'HTTP_LAUNCH', 1300))
            self.assertEqual(measured['permit_checks']['product_write_launch']['remaining_seconds'], 0)
            self.assertFalse(service.unconfirmed_contexts())

    def test_operation_deadline_stops_live_credential_before_http(self):
        from adp.network_git import GitHubCAS, NetworkUncertain
        from adp.network_http import native_request_facts
        from adp.personal_product_http import PersonalProductTransport

        with TemporaryDirectory() as name:
            root = Path(name)
            target = GitHubTarget('17', 'R1', 17, 'personal', 'project', 'work/issue-1')
            service = GitHubCAS(target, PersonalProductTransport(target), personal=True)
            service.bind_control(root)
            observed = []
            marker = root / 'http-started'

            def request(method, route, body, **kwargs):
                native = PersonalProductTransport(target)
                try:
                    return controlled_request_deadline(native, method, route, body, marker=marker, timeout='credential', **kwargs)
                finally:
                    directory = service._request_directory
                    observed.append((current_request(), native_request_facts(directory, 'credential')[1],
                        native_request_facts(directory)))

            with patch.object(service.transport, 'request', request), capture_measurements() as measured:
                with self.assertRaises(NetworkUncertain) as caught, service.bounded(seconds=4):
                    service.request('GET', target.api + '/issues/1', seconds=10)
            cause = causal_details(caught.exception)
            request_row, credential_stop, http = observed[0]
            print('BOUND_CREDENTIAL_OPERATION', json.dumps({'cause': cause, 'request': request_row,
                'terminal': measured['rows'][-1]['terminal_cause'], 'http': http,
                'credential_stopped': credential_stop is not None, 'fenced': bool(service.unconfirmed_contexts())}), flush=True)
            self.assertEqual(len(observed), 1)
            self.assertEqual((cause['reason'], cause['request_ordinal'], cause['method'], cause['route_category']),
                ('OPERATION_TIME_EXHAUSTED', request_row['ordinal'], 'GET', 'ISSUE'))
            self.assertEqual(cause, measured['rows'][-1]['terminal_cause'])
            self.assertLessEqual(cause['operation_remaining_seconds'], 0)
            self.assertTrue(marker.with_suffix('.credential').exists())
            self.assertFalse(marker.exists())
            self.assertIsNotNone(credential_stop)
            self.assertEqual(http, (None, None))
            self.assertFalse(service.unconfirmed_contexts())
            self.assertEqual((cause['credential_stage'], cause['http_stage'], cause['http_client'], cause['stop_disposition']),
                ('credential.supervisor_launched', 'UNKNOWN', 'NOT_STARTED', 'CONFIRMED'))

    def test_required_issue_page_refusal_uses_its_own_coverage(self):
        from discovery_fixtures import issue, responses
        from adp.discovery_github import FixtureTransport, Response
        from adp.personal_publication import read_originals
        from adp.personal_storage import PersonalBlocked
        from adp.runtime_limits import BudgetRefusal
        route = '/repos/alpha/product/issues/1'
        page = route + '/comments?per_page=100&page=1'
        cause = (('reason', 'REQUEST_DEADLINE_EXHAUSTED'), ('request_ordinal', 2),
            ('method', 'GET'), ('route_category', 'COMMENT'), ('http_client', 'STARTED'), ('stop_disposition', 'CONFIRMED'))
        entries = responses([issue(body='Decision: https://github.com/alpha/product/issues/1#issuecomment-99')])
        entries[page] = Response(0, None, causal=cause)
        reader = FixtureTransport(entries)
        with self.assertRaises(PersonalBlocked) as caught:
            read_originals(reader, 'repo-opaque-A', 'alpha/product', (route,), clock=lambda: 100, request_limit=20)
        self.assertEqual(caught.exception.reason, 'REQUIRED_ISSUE_OBSERVATION_UNVERIFIED')
        self.assertEqual(causal_details(caught.exception), causal_details(cause))
        self.assertEqual(reader.calls, [route, page])

        entries = responses()
        entries[route + '/timeline?per_page=100&page=1'] = Response(0, None)
        sub_issues = route + '/sub_issues?per_page=100&page=1'
        entries[sub_issues] = Response(0, None, causal=(
            ('reason', 'REQUEST_DEADLINE_EXHAUSTED'), ('request_ordinal', 4), ('route_category', 'ISSUE')))
        reader = FixtureTransport(entries)
        with self.assertRaises(PersonalBlocked) as caught:
            read_originals(reader, 'repo-opaque-A', 'alpha/product', (route,), clock=lambda: 100, request_limit=20)
        self.assertEqual(caught.exception.reason, 'REQUIRED_ISSUE_OBSERVATION_INCOMPLETE')
        self.assertIn(':timeline is UNKNOWN', str(caught.exception))
        self.assertIsNone(caught.exception.causal)
        self.assertEqual(reader.calls[-2:], [sub_issues, route])

        for later_stop in ('CONFIRMED', 'UNCONFIRMED'):
            with self.subTest(later_stop=later_stop):
                entries = responses()
                timeline = route + '/timeline?per_page=100&page=1'
                entries[timeline] = Response(0, None)
                closing = (('reason', 'REQUEST_DEADLINE_EXHAUSTED'), ('request_ordinal', 5),
                    ('method', 'GET'), ('route_category', 'ISSUE'), ('stop_disposition', later_stop))
                entries[route] = (entries[route], Response(0, None, causal=closing))
                reader = FixtureTransport(entries)
                with self.assertRaises(PersonalBlocked) as caught:
                    read_originals(reader, 'repo-opaque-A', 'alpha/product', (route,), clock=lambda: 100, request_limit=20)
                self.assertEqual(caught.exception.reason, 'REQUIRED_ISSUE_OBSERVATION_INCOMPLETE')
                self.assertIn(':timeline is UNKNOWN', str(caught.exception))
                self.assertEqual(len(reader.calls), 5)
                self.assertEqual((reader.calls[0], reader.calls[1], reader.calls[-1]), (route, timeline, route))
                if later_stop == 'UNCONFIRMED':
                    cause = causal_details(caught.exception)
                    self.assertEqual((cause['reason'], cause['request_ordinal'], cause['additional_stop']),
                        ('UNKNOWN', None, 'UNCONFIRMED'))
                else:
                    self.assertIsNone(caught.exception.causal)

        for typed_page in (True, False):
            with self.subTest(typed_page=typed_page):
                entries = responses()
                timeline = route + '/timeline?per_page=100&page=1'
                dependencies = route + '/dependencies/blocked_by?per_page=100&page=1'
                page_cause = (('reason', 'OPERATION_TIME_EXHAUSTED'), ('request_ordinal', 2),
                    ('method', 'GET'), ('route_category', 'ISSUE'), ('stop_disposition', 'CONFIRMED')) if typed_page else None
                entries[timeline] = Response(0, None, causal=page_cause)
                reader = FixtureTransport(entries)
                get = reader.get
                attempts = []

                def read(path):
                    attempts.append(path)
                    if path == dependencies:
                        later = BudgetRefusal('OPERATION_TIME_EXHAUSTED', 'Fixture pre-transport refusal')
                        later.request_ordinal = 3
                        raise later
                    return get(path)

                with patch.object(reader, 'get', read), self.assertRaises(PersonalBlocked) as caught:
                    read_originals(reader, 'repo-opaque-A', 'alpha/product', (route,), clock=lambda: 100, request_limit=20)
                self.assertEqual(caught.exception.reason, 'REQUIRED_ISSUE_OBSERVATION_INCOMPLETE')
                self.assertIn(':timeline is UNKNOWN', str(caught.exception))
                self.assertEqual(causal_details(caught.exception), causal_details(page_cause))
                self.assertEqual(attempts, [route, timeline, dependencies])
                self.assertEqual(reader.calls, [route, timeline])

    def test_earlier_required_page_remains_visible_when_governing_operand_is_missing(self):
        from discovery_fixtures import issue, responses
        from adp.discovery_github import API, FixtureTransport, Response
        from adp.personal_publication import read_originals
        from adp.personal_storage import PersonalBlocked

        name = 'alpha/product'
        route = f'/repos/{name}/issues/1'
        other = f'/repos/{name}/issues/2'
        comment_page = route + '/comments?per_page=100&page='
        own_comment = f'https://github.com/{name}/issues/1#issuecomment-99'
        governing_issue = f'https://github.com/{name}/issues/2'
        later_comment = governing_issue + '#issuecomment-88'
        first = dict(reason='REQUEST_DEADLINE_EXHAUSTED', request_ordinal=3, method='GET',
            route_category='COMMENT', http_client='STARTED', stop_disposition='CONFIRMED')
        later = {**first, 'request_ordinal': 4, 'stop_disposition': 'UNCONFIRMED'}

        for reference, path, reply in (
                (later_comment, other + '/comments?per_page=100&page=1', Response(0, None, causal=tuple(later.items()))),
                (later_comment, other + '/comments?per_page=100&page=1', Response(200, [])),
                (governing_issue, other, Response(404, None))):
            with self.subTest(reference=reference):
                entries = responses([issue(body=f'Decision: {own_comment}\nDecision: {reference}')])
                entries[comment_page + '1'] = Response(200, [dict(id=99, body='Required governing comment',
                    user=dict(id=71), updated_at='then', html_url=own_comment)],
                    (('link', f'<{API}{comment_page}2>; rel="next"'),))
                entries[comment_page + '2'] = Response(0, None, causal=tuple(first.items()))
                entries[path] = reply
                reader = FixtureTransport(entries)
                with self.assertRaises(PersonalBlocked) as caught:
                    read_originals(reader, 'repo-opaque-A', name, (route,), clock=lambda: 100, request_limit=20)
                self.assertEqual(caught.exception.reason, 'REQUIRED_ISSUE_OBSERVATION_INCOMPLETE')
                self.assertIn(':comments is PARTIAL', str(caught.exception))
                expected = {**first, 'additional_stop': 'UNCONFIRMED'} if reply.causal else first
                self.assertEqual(causal_details(caught.exception), causal_details(tuple(expected.items())))
                self.assertEqual(reader.calls, [route, comment_page + '1', comment_page + '2', path])

        entries = responses()
        timeline = route + '/timeline?per_page=100&page=1'
        first = {**first, 'request_ordinal': 2, 'route_category': 'ISSUE'}
        entries[timeline] = Response(0, None, causal=tuple(first.items()))
        entries[other] = Response(404, None)
        reader = FixtureTransport(entries)
        with self.assertRaises(PersonalBlocked) as caught:
            read_originals(reader, 'repo-opaque-A', name, (route, other), clock=lambda: 100, request_limit=20)
        self.assertEqual(caught.exception.reason, 'REQUIRED_ISSUE_OBSERVATION_INCOMPLETE')
        self.assertIn(':timeline is UNKNOWN', str(caught.exception))
        self.assertEqual(causal_details(caught.exception), causal_details(tuple(first.items())))
        self.assertEqual(reader.calls, [route, timeline, route + '/dependencies/blocked_by?per_page=100&page=1',
            route + '/sub_issues?per_page=100&page=1', route, other])

    def test_product_stop_uncertainty_keeps_the_original_causal_refusal(self):
        from adp.personal_product import PersonalProduct
        from adp.personal_storage import PersonalBlocked
        from adp.runtime_limits import BudgetRefusal
        product = PersonalProduct.__new__(PersonalProduct)
        product.record = lambda: {'correction': {}}
        cause = BudgetRefusal('OPERATION_TIME_EXHAUSTED', 'fixture refusal')
        stop = PersonalBlocked('WORKER_STOP_UNCONFIRMED', 'fixture stop uncertainty')
        with patch.object(product, 'correct', side_effect=cause), \
                patch.object(product, 'c', SimpleNamespace(stop_workers=lambda: self.raise_error(stop)), create=True):
            with self.assertRaises(PersonalBlocked) as caught:
                product._execute_selected('CORRECT', {}, '')
        self.assertEqual(caught.exception.reason, 'WORKER_STOP_UNCONFIRMED')
        self.assertIs(caught.exception.__cause__, cause)
        self.assertEqual(causal_details(caught.exception)['reason'], 'OPERATION_TIME_EXHAUSTED')

        # A later readback can fence the task after the original request stopped.
        from adp.runtime_limits import retain_transport_hazard
        first = {"reason": "REQUEST_DEADLINE_EXHAUSTED", "stop_disposition": "CONFIRMED", "request_ordinal": 2}
        later = (("reason", "TRANSPORT_STOP_UNCONFIRMED"), ("request_ordinal", 3))
        combined = retain_transport_hazard(first, later, fenced=False)
        actual = causal_details(tuple(combined.items()))
        self.assertEqual((actual['reason'], actual['request_ordinal'], actual['stop_disposition'], actual['additional_stop']),
            ('REQUEST_DEADLINE_EXHAUSTED', 2, 'CONFIRMED', 'UNCONFIRMED'))
        self.assertNotIn('additional_stop', first)

    @staticmethod
    def raise_error(error):
        raise error

    def test_compact_totals_survive_encoded_size_truncation(self):
        from adp.runtime_limits import http_request, reached
        entries = []

        class Transport:
            runtime_settings = RuntimeSettings()

            @http_request
            def get(self, path, *, seconds):
                entries.append(path)
                for _ in range(9):
                    reached("http.authorization_checked")

        names = ('personal.advance_preview', 'product.proposed', 'product.intent',
                 'product.execution_preview', 'network', 'personal.worker_admission')
        with TemporaryDirectory() as root, capture_measurements() as capture:
            state = Path(root)
            for name in names:
                with operation_scope(RuntimeSettings(), name=name):
                    for _ in range(16):
                        Transport().get('/repos/fixture/project/issues/1')
            # Exclude request-tail and root-ring loss on this case. Pad the
            # normally populated event tail by using the existing recorder.
            result = _retain_measurements(SimpleNamespace(state=state), capture, 1, command='advance')
            raw = (state/'runtime-diagnostics.json').read_bytes()
            document = json.loads(raw)
            self.assertLessEqual(len(raw), 131072)
            self.assertTrue(result['truncated'])
            self.assertGreater(document['operations_dropped'], 0)
            self.assertEqual(document['operation_summaries_dropped'], 0)
            self.assertEqual([r['name'] for r in document['operation_summaries']], list(names))
            counts = document['request_accounting']
            self.assertEqual(counts['completed']['transport_calls'], len(entries))
            self.assertEqual(counts['completed']['request_tail_omitted'], 0)
            self.assertEqual(counts['completed']['event_tail_omitted'], 0)
            self.assertEqual(counts['detail']['outside']['transport_calls'] +
                counts['detail']['retained']['requests'], len(entries))
            self.assertNotIn('/repos/fixture/project', raw.decode())

    def test_final_refusal_survives_eviction_of_every_detailed_root(self):
        from adp.network_git import GitHubCAS, NetworkUncertain
        from adp.network_http import Response

        class Transport:
            runtime_settings = RuntimeSettings()

            def __init__(self):
                self.entries = []

            def bind_repository(self, *identity):
                pass

            def request(self, method, path, body, *, seconds):
                self.entries.append((method, path))
                return Response(404 if len(self.entries) == 16 else 200, b"{}")

        with TemporaryDirectory() as root:
            state = Path(root)
            personal = SimpleNamespace(state=state)
            target = GitHubTarget("7", "R_fixture", 7, "fixture", "project", "work/task")
            transport = Transport()
            service = GitHubCAS(target, transport)
            with capture_measurements() as capture:
                with operation_scope(RuntimeSettings(), name="product.intent"):
                    pass
                with self.assertRaises(NetworkUncertain) as refused, service.bounded(name="publication.publish"):
                    for _ in range(16):
                        service.request("GET", target.api + "/issues/1")
            # Exercise the actual encoder eviction path with a small limit.
            with patch("adp.personal_storage.LIMIT", 4096):
                receipt = _retain_measurements(personal, capture, 1, command="advance")
                latest = state / "runtime-diagnostics.json"
                before = latest.read_bytes()
                archive = state / "runtime-diagnostics"
                archived = {entry.name: entry.read_bytes() for entry in archive.iterdir()}
                status = _retain_measurements(personal, capture, 1, command="status")

            self.assertEqual(len(transport.entries), 16)
            self.assertEqual((receipt["status"], status["status"]), ("RETAINED", "OBSERVED_NOT_PERSISTED"))
            document = json.loads(before)
            self.assertEqual(document["operations"], [])
            self.assertEqual(document["operations_dropped"], 2)
            self.assertEqual(document["operation_summaries_dropped"], 0)
            self.assertEqual(document["request_accounting"]["detail"]["outside"]["transport_calls"], 16)
            cause = causal_details(refused.exception)
            self.assertEqual(cause["reason"], "GITHUB_RESPONSE_REFUSED")
            self.assertEqual(document["operation_summaries"][-1]["terminal_cause"], cause)
            for view in (receipt, status):
                last = view["last_operation"]
                self.assertEqual(last["name"], "publication.publish")
                self.assertEqual(last["terminal_cause"], cause)
                self.assertEqual(last["terminal_request_ordinal"], 16)
                self.assertEqual((last["request_attempts"], last["transport_calls"]), (16, 16))
                self.assertEqual(last["stop_observations"]["transport.stop_confirmed"], 16)
            self.assertEqual(latest.read_bytes(), before)
            self.assertEqual({entry.name: entry.read_bytes() for entry in archive.iterdir()}, archived)

    def test_failed_final_summary_never_promotes_previous_root(self):
        from adp.runtime_limits import Budget

        with TemporaryDirectory() as root:
            state = Path(root)
            personal = SimpleNamespace(state=state)
            with capture_measurements() as capture:
                with operation_scope(RuntimeSettings(), name="product.intent"):
                    pass
                with patch.object(Budget, "summary", side_effect=ValueError("PRIVATE_SUMMARY_ERROR")):
                    with operation_scope(RuntimeSettings(), name="publication.publish"):
                        pass
            receipt = _retain_measurements(personal, capture, 1, command="advance")
            raw = (state / "runtime-diagnostics.json").read_bytes()
            status = _retain_measurements(personal, capture, 1, command="status")
            document = json.loads(raw)
            self.assertEqual(document["recording_errors"], 1)
            self.assertEqual(document["request_accounting"]["summary_omitted"]["roots"], 1)
            self.assertEqual([row["name"] for row in document["operation_summaries"]], ["product.intent"])
            self.assertEqual((receipt["status"], status["status"]), ("RETAINED", "OBSERVED_NOT_PERSISTED"))
            self.assertNotIn("last_operation", receipt)
            self.assertNotIn("last_operation", status)
            self.assertNotIn(b"PRIVATE_SUMMARY_ERROR", raw)

    def test_product_ref_checks_keep_distinct_purpose_and_bound_base_version(self):
        from adp.network_http import Response
        from adp.personal_network import PersonalDiscoveryRead
        from adp.personal_product import PersonalProduct
        from adp.runtime_limits import check_observation
        import test_personal_rules as fixture

        @check_observation("PRODUCT_AUTHORIZATION", final=True)
        def facts(product):
            return product.facts()

        for evidence in ("stable", "drift", "foreign", "missing", "malformed"):
            with self.subTest(evidence=evidence), TemporaryDirectory() as root:
                native = fixture.Native()
                product = PersonalProduct.__new__(PersonalProduct)
                product.c = SimpleNamespace(revision=lambda: fixture.HEAD, recoverable=lambda: False)
                product.service, product.target = native.service, native.target
                product.read = PersonalDiscoveryRead(native.service)
                product.personal = SimpleNamespace(repository_id="17", plan={
                    "repository": native.repository, "owner": native.owner, "check_requirements": "NOT_REQUIRED",
                    "required_check_names": []})
                original = native.request
                queries = []

                def respond(method, path, body, **kwargs):
                    result = original(method, path, body, **kwargs)
                    if path != "/graphql":
                        return result
                    queries.append((method, body))
                    if len(queries) != 2 or evidence == "stable":
                        return result
                    data = json.loads(result.body)
                    repo = data["data"]["node"]
                    if evidence == "missing":
                        repo.pop("defaultBranchRef")
                    elif evidence == "foreign":
                        repo["defaultBranchRef"]["name"] = "PRIVATE_OTHER_BRANCH"
                    elif evidence == "malformed":
                        repo["defaultBranchRef"]["target"]["__typename"] = "Tag"
                    else:
                        repo["defaultBranchRef"]["target"]["oid"] = "c" * 40
                    return Response(result.status, json.dumps(data).encode())

                with capture_measurements() as capture, patch.object(native, "request", respond):
                    with native.service.bounded(name="product.intent"):
                        if evidence == "stable":
                            self.assertEqual(facts(product)["base_sha"], fixture.BASE)
                        else:
                            with self.assertRaises(ADPError) as refused:
                                facts(product)
                            if evidence == "drift":
                                self.assertIn("independent current GraphQL owner/base/source", str(refused.exception))
                self.assertEqual(len(native.calls), 7 if evidence == "stable" else 6)
                self.assertEqual(len(queries), 2)
                self.assertTrue(queries[0][1]["query"].startswith("query "))
                self.assertEqual(queries[0], queries[1])
                state = Path(root)
                _retain_measurements(SimpleNamespace(state=state), capture, 1, command="advance")
                raw = (state / "runtime-diagnostics.json").read_bytes()
                document = json.loads(raw)
                self.assertFalse(document["truncated"])
                self.assertEqual(document["request_accounting"]["completed"]["transport_calls"], len(native.calls))
                first, second = [row for row in document["operations"][0]["requests"] if row["request_kind"] == "GRAPHQL_QUERY"]
                self.assertEqual((first["purpose"], second["purpose"]), ("PRODUCT_SOURCE_BASE", "PRODUCT_POLICY_RECHECK"))
                for row in (first, second):
                    self.assertEqual((row["authorization_fence"], row["fence_role"]), ("PRODUCT_AUTHORIZATION", "FINAL_CHECK"))
                    self.assertEqual(row["version_basis"], "REF_OID")
                for key in ("target", "request_shape", "observed_version"):
                    self.assertIsNotNone(first[key])
                    self.assertEqual(first[key], second[key])
                self.assertIsNotNone(first["observed_base_version"])
                if evidence == "stable":
                    self.assertEqual(first["observed_base_version"], second["observed_base_version"])
                elif evidence == "drift":
                    self.assertIsNotNone(second["observed_base_version"])
                    self.assertNotEqual(first["observed_base_version"], second["observed_base_version"])
                else:
                    self.assertNotIn("observed_base_version", second)
                for secret in (b"PRIVATE_OTHER_BRANCH", fixture.BASE.encode(), b"c" * 40, b"/repos/"):
                    self.assertNotIn(secret, raw)

    def test_original_issue_closing_check_records_semantic_drift_on_existing_reads(self):
        from adp.discovery_github import FixtureTransport, Response, _issue_revision
        from adp.personal_publication import read_originals
        from adp.personal_storage import PersonalBlocked
        from adp.runtime_limits import check_observation, http_request
        from discovery_fixtures import responses

        class Decorated(FixtureTransport):
            runtime_settings = RuntimeSettings()

            @http_request
            def get(self, path, *, seconds=None):
                return super().get(path)

        @check_observation("PUBLICATION_AUTHORIZATION", final=True)
        def original(read):
            return read_originals(read, "repo-opaque-A", "alpha/product", (route,), clock=lambda: 100, request_limit=20)

        route = "/repos/alpha/product/issues/1"
        for transport in (FixtureTransport, Decorated):
            for change in ("stable", "title", "foreign", "replaced", "missing", "invalid", "overlong_title", "nul_body", "invalid_reason"):
                with self.subTest(transport=transport.__name__, change=change), TemporaryDirectory() as root:
                    entries = responses()
                    opening = entries[route]
                    closing = opening
                    headers = () if change in ("stable", "title") else (("etag", "PRIVATE_ETAG"),)
                    if change == "title":
                        closing = Response(200, {**opening.body, "title": "PRIVATE_NEW_TITLE"})
                    elif change == "foreign":
                        closing = Response(200, {**opening.body, "url": "https://api.github.com/repos/foreign/project/issues/1"}, headers)
                    elif change == "replaced":
                        closing = Response(200, {**opening.body, "node_id": "PRIVATE_NEW_NODE"}, headers)
                    elif change == "missing":
                        closing = Response(404, None, headers)
                    elif change == "invalid":
                        closing = Response(200, {**opening.body, "title": []}, headers)
                    elif change == "overlong_title":
                        closing = Response(200, {**opening.body, "title": "é" * 513}, headers)
                    elif change == "nul_body":
                        closing = Response(200, {**opening.body, "body": "PRIVATE_BODY\0"}, headers)
                    elif change == "invalid_reason":
                        closing = Response(200, {**opening.body, "state_reason": "x" * 129}, headers)
                    entries[route] = (opening, closing)
                    read = transport(entries)
                    with capture_measurements() as capture:
                        if change == "stable":
                            self.assertEqual(len(original(read)), 1)
                        else:
                            with self.assertRaises(PersonalBlocked) as refused:
                                original(read)
                            self.assertEqual(refused.exception.reason, "REQUIRED_ISSUE_OBSERVATION_INCOMPLETE")
                    self.assertEqual(read.calls, [route, route + "/timeline?per_page=100&page=1",
                        route + "/dependencies/blocked_by?per_page=100&page=1", route + "/sub_issues?per_page=100&page=1", route])
                    state = Path(root)
                    _retain_measurements(SimpleNamespace(state=state), capture, 1, command="advance")
                    raw = (state / "runtime-diagnostics.json").read_bytes()
                    document = json.loads(raw)
                    self.assertFalse(document["truncated"])
                    accounting = document["request_accounting"]
                    rows = (accounting["adapter_reads"] if transport is FixtureTransport else
                            [row for operation in document["operations"] for row in operation["requests"]])
                    self.assertEqual(len(rows), len(read.calls))
                    first, last = rows[0], rows[-1]
                    self.assertEqual((first["purpose"], last["purpose"]), ("ISSUE_OPENING_READ", "ISSUE_STABILITY_CHECK"))
                    self.assertEqual(first["target"], last["target"])
                    self.assertEqual(first["version_basis"], "ISSUE_REVISION")
                    self.assertIsNotNone(first["observed_version"])
                    for row in (first, last):
                        self.assertEqual((row["authorization_fence"], row["fence_role"]),
                            ("PUBLICATION_AUTHORIZATION", "FINAL_CHECK"))
                    if change in ("stable", "title"):
                        self.assertEqual(last["version_basis"], "ISSUE_REVISION")
                        self.assertIsNotNone(last["observed_version"])
                        self.assertEqual(first["observed_version"] == last["observed_version"], change == "stable")
                    else:
                        self.assertIsNone(last["observed_version"])
                        self.assertIsNone(last["version_basis"])
                    for secret in (b"PRIVATE_NEW_TITLE", b"PRIVATE_NEW_NODE", b"PRIVATE_ETAG", b"/repos/",
                                   b"repo-opaque-A", _issue_revision(opening.body).encode()):
                        self.assertNotIn(secret, raw)

    def test_root_ring_preserves_independent_totals_for_evicted_nested_requests(self):
        from adp.runtime_limits import http_request

        class Transport:
            runtime_settings = RuntimeSettings()

            def __init__(self):
                self.entries = 0

            @http_request
            def get(self, path, *, seconds):
                self.entries += 1

        for first_root in (1, 3):
            with self.subTest(first_root=first_root), TemporaryDirectory() as root:
                port = Transport()
                with capture_measurements() as capture:
                    for index in range(65):
                        with operation_scope(port.runtime_settings, name='product.review_admission'):
                            with operation_scope(port.runtime_settings, name='product.proposed'):
                                for _ in range(first_root if index == 0 else 1):
                                    port.get('/repos/fixture/project/issues/1')
                public = _retain_measurements(SimpleNamespace(state=Path(root)), capture, 1, command='advance')
                document = json.loads((Path(root)/'runtime-diagnostics.json').read_bytes())
                self.assertEqual(document['operation_summaries_dropped'], 1)
                self.assertEqual(sum(r['transport_calls'] for r in document['operation_summaries']), 64)
                accounting = document['request_accounting']
                self.assertEqual(accounting['completed']['completed_roots'], 65)
                self.assertEqual(accounting['completed']['transport_calls'], port.entries)
                self.assertEqual(accounting['summary_omitted']['transport_calls'], first_root)
                self.assertEqual(accounting['detail']['outside']['transport_calls'] +
                    accounting['detail']['retained']['transport_calls'], port.entries)
                timing = public['timing']
                self.assertEqual(timing['completed_request_counts']['transport_calls'], port.entries)
                self.assertEqual(timing['roots_omitted'], 57)
                self.assertEqual(timing['coverage'], 'PARTIAL')

    def test_controller_reconciles_overlapping_intervals_and_keeps_unassigned_time(self):
        """Nested children and overlapping roots count once, with incomplete evidence left open."""
        from adp.personal_result import invocation_timing
        root = {"root": 1, "name": "network", "invocation_offset_seconds": 1, "wall_seconds": 6,
            "transport_calls": 2, "span_records_dropped": 0, "spans": [
                {"span": 2, "parent": 1, "started_offset_seconds": 2, "parent_offset_seconds": 1, "wall_seconds": 4}]}
        roots = [root, {**root, "root": 2, "invocation_offset_seconds": 5, "wall_seconds": 4, "spans": None},
            {**root, "root": 3, "invocation_offset_seconds": None, "wall_seconds": None, "spans": None}]
        projection = {"completed": {"completed_roots": 4, "request_attempts": 5, "transport_calls": 4, "adapter_only_records": 1},
            "observed_task_charge": {"INTERRUPTED_BOUND": {"milliseconds": 18000, "settlements": 1}}}
        timing = invocation_timing(11, roots, projection, {"dropped": 1, "errors": 0, "accounting_errors": 0})
        self.assertEqual((timing['covered_seconds'], timing['unassigned_seconds']), (8, 3))
        self.assertEqual((timing['coverage'], timing['roots_omitted']), ('PARTIAL', 1))
        self.assertEqual(timing['roots'][0]['children'][0]['parent_offset_seconds'], 1)
        self.assertIsNone(timing['roots'][2]['elapsed_seconds'])
        self.assertEqual(timing['observed_task_charge'], projection['observed_task_charge'])

    def test_request_and_event_tails_keep_stage_counts_and_nested_links(self):
        from adp.runtime_limits import http_request, reached

        class Transport:
            runtime_settings = RuntimeSettings()

            @http_request
            def get(self, path, *, seconds):
                if path.endswith('/1'):
                    for _ in range(18):
                        reached('http.authorization_checked')
                    self.get('/repos/fixture/project/issues/2')
                reached('response.validated')

        with TemporaryDirectory() as root, capture_measurements() as capture:
            state = Path(root)
            with operation_scope(RuntimeSettings(), name='product.review_admission'):
                port = Transport()
                for _ in range(17):
                    port.get('/repos/fixture/project/issues/3')
                port.get('/repos/fixture/project/issues/1')
            _retain_measurements(SimpleNamespace(state=state), capture, 1, command='advance')
            doc = json.loads((state/'runtime-diagnostics.json').read_bytes())
            accounting = doc['request_accounting']
            self.assertEqual(accounting['completed']['request_tail_omitted'], 3)
            self.assertEqual(accounting['completed']['event_tail_omitted'], 5)
            self.assertEqual(accounting['stages']['http.authorization_checked'], 18)
            outer, nested = doc['operations'][0]['requests'][-2:]
            self.assertEqual((outer['ordinal'], nested['ordinal'], nested['parent_request']), (18, 19, outer['observation']))
            self.assertEqual(outer['events_dropped'], 5)
            self.assertIn('request.admitted', outer['stages_reached'])
            self.assertEqual(accounting['detail']['omitted_inside'], {'requests': 3, 'transport_calls': 3, 'events': 14})

    def test_scoped_page_version_and_final_fence_survive_redaction_and_overflow(self):
        from adp.discovery_github import Response
        from adp.runtime_limits import check_observation, http_request, observe_etag, reached

        entries = []
        secret = "PRIVATE_SEEDED_VALUE"

        class Transport:
            runtime_settings = RuntimeSettings()

            @http_request
            def get(self, path, *, seconds):
                entries.append(path)
                if 'error=' in path:
                    raise ADPError(secret)
                items = [{}] * 100 if path.endswith('page=1') else []
                observed = Response(200, items, (('etag', secret + str(len(entries))),))
                observe_etag(observed.headers)
                reached('response.validated')
                return observed

        @check_observation('PRODUCT_AUTHORIZATION', final=True)
        def final_check(port, path):
            return port.get(path)

        with TemporaryDirectory() as root:
            state = Path(root)
            port = Transport()
            pages = '/repos/' + secret + '/project/pulls?head=' + secret + '&per_page=100&page='
            with capture_measurements() as capture:
                with operation_scope(RuntimeSettings(), name='product.intent'):
                    self.assertEqual(len(port.get(pages + '1').body), 100)
                    self.assertEqual(len(port.get(pages + '2').body), 0)
                    self.assertEqual(len(final_check(port, pages + '1').body), 100)
                    port.get(pages.replace('head=', 'base=') + '1')
                with operation_scope(RuntimeSettings(), name='product.intent'):
                    for i in range(40):
                        port.get('/repos/' + secret + '/project/issues/' + str(i + 1))
                    with self.assertRaisesRegex(ADPError, secret):
                        port.get('/repos/fixture/project/issues/1?error=' + secret)
                    port.get('/unclassified')
            receipt = _retain_measurements(SimpleNamespace(state=state), capture, 1, command='advance')
            raw = (state/'runtime-diagnostics.json').read_bytes()
            doc = json.loads(raw)
            self.assertNotIn(secret, raw.decode() + json.dumps(receipt))
            self.assertNotIn('/repos/', raw.decode() + json.dumps(receipt))
            self.assertTrue(receipt['truncated'])
            accounting = doc['request_accounting']
            self.assertEqual(accounting['completed']['transport_calls'], len(entries))
            self.assertEqual(accounting['completed']['unknown_records'], 1)
            self.assertEqual(accounting['target_overflow']['records'], 12)
            self.assertEqual(len(accounting['by_target']), 32)
            first, terminal, final, other = doc['operations'][0]['requests']
            self.assertEqual(first['target'], terminal['target'])
            self.assertNotEqual(first['page'], terminal['page'])
            self.assertEqual((first['target'], first['page']), (final['target'], final['page']))
            self.assertNotEqual(first['observed_version'], final['observed_version'])
            self.assertNotEqual(first['target'], other['target'])
            self.assertEqual((final['fence_role'], final['purpose']), ('FINAL_CHECK', 'PRODUCT_AUTHORIZATION'))
            self.assertIsNone(first['fence_role'])
            with capture_measurements() as independent:
                port.get(pages + '1')
            self.assertNotEqual(independent['rows'][0]['requests'][0]['target'], first['target'])

    def test_discovery_adapter_keeps_final_fence_version_and_independent_coverage(self):
        from adp.discovery_github import GitHubDiscoveryAdapter, Response
        from adp.runtime_limits import check_observation, http_request

        entries = []

        class Plain:
            runtime_settings = RuntimeSettings()

            def get(self, path, *, seconds=None):
                entries.append(path)
                return Response(200, {}, (("etag", "PRIVATE_ADAPTER_VERSION"),))

        class Decorated(Plain):
            @http_request
            def get(self, path, *, seconds=None):
                return super().get(path, seconds=seconds)

        @check_observation("PRODUCT_AUTHORIZATION", final=True)
        def final_check(port):
            adapter = GitHubDiscoveryAdapter("fixture/project", port)
            adapter._halt, adapter._requests = False, 0
            return adapter._get("/repos/fixture/project")

        with TemporaryDirectory() as root:
            with capture_measurements() as capture, operation_scope(RuntimeSettings(), name="product.intent"):
                for port in (Plain(), Decorated()):
                    self.assertEqual(final_check(port).status, 200)
            state = Path(root)
            _retain_measurements(SimpleNamespace(state=state), capture, 1, command="advance")
            raw = (state/"runtime-diagnostics.json").read_bytes()
            doc = json.loads(raw)
            ledger = doc["request_accounting"]
            self.assertEqual(len(entries), 2)
            self.assertEqual(ledger["completed"]["transport_calls"], 1)
            self.assertEqual(ledger["completed"]["adapter_only_records"], 1)
            original, = ledger["adapter_reads"]
            delegated, = doc["operations"][0]["requests"]
            for row in (original, delegated):
                self.assertEqual((row["purpose"], row["fence_role"]), ("PRODUCT_AUTHORIZATION", "FINAL_CHECK"))
                self.assertIn("adapter.validated", row["stages_reached"])
            self.assertEqual(original["target"], delegated["target"])
            self.assertEqual(original["observed_version"], delegated["observed_version"])
            self.assertNotIn(b"PRIVATE_ADAPTER_VERSION", raw)

        from adp.personal_rules import enrollment_rules

        for port, expected in ((Plain(), (0, 2)), (Decorated(), (2, 0))):
            with self.subTest(port=type(port).__name__), capture_measurements() as capture:
                before = len(entries)
                enrollment_rules(port, {"name": "fixture/project"}, {}, "trunk")
                self.assertEqual(len(entries) - before, 2)
                totals = capture["accounting"].projection()["completed"]
                self.assertEqual((totals["transport_calls"], totals["adapter_only_records"]), expected)


    def test_object_acknowledgements_are_linked_to_their_own_transports(self):
        from adp.network_git import GitHubCAS
        from adp.network_http import Response
        from adp.network_objects import ObjectPayload

        class Transport:
            runtime_settings = RuntimeSettings()

            def __init__(self):
                self.entries = []

            def bind_repository(self, *identity):
                pass

            def request(self, method, path, body, *, seconds):
                self.entries.append((method, path, body))
                return Response(200, json.dumps({"sha": "1" * 40 if body["content"] == "YQ==" else "2" * 40}).encode())

        with TemporaryDirectory() as root, capture_measurements() as capture:
            state = Path(root)
            target = GitHubTarget("7", "R_fixture", 7, "fixture", "project", "work/task")
            transport = Transport()
            service = GitHubCAS(target, transport)
            service.upload([ObjectPayload(sha, "blob", {"content": body, "encoding": "base64"})
                for sha, body in (("1" * 40, "YQ=="), ("2" * 40, "Yg=="))])
            _retain_measurements(SimpleNamespace(state=state), capture, 1, command="advance")
            raw = (state/"runtime-diagnostics.json").read_bytes()
            ledger = json.loads(raw)["request_accounting"]
            self.assertEqual(len(transport.entries), 2)
            self.assertTrue(all(method == "POST" and path.endswith("/git/blobs") for method, path, _ in transport.entries))
            self.assertEqual(ledger["stages"]["object.acknowledged"], 2)
            self.assertNotIn("cas.acknowledged", ledger["stages"])
            first, second = ledger["by_target"]
            self.assertNotEqual(first["target"], second["target"])
            for row in (first, second):
                self.assertEqual(row["requests_reaching"]["object.acknowledged"], 1)
                self.assertEqual(row["requests_reaching"]["object.requested"], 1)
            self.assertNotIn(b"YQ==", raw)

    def test_budget_and_guard_labels_identify_their_actual_boundary(self):
        from adp.guard import GuardRefusal
        from adp.guard_types import Decision, DecisionKind
        from adp.runtime_limits import BudgetRefusal, current_budget
        # A genuine operation Budget rejection, not a phase inferred from events.
        with capture_measurements() as capture, self.assertRaises(BudgetRefusal):
            with operation_scope(RuntimeSettings(), name='publication.publish'):
                current_budget().end = 0
                current_budget().check()
        self.assertEqual(capture['rows'][-1]['terminal_cause']['phase'], 'BUDGET')
        self.assertEqual(capture['rows'][-1]['terminal_cause']['causal_clock'], 'OPERATION_MONOTONIC')
        for reason in ('REQUEST_COUNT_EXHAUSTED', 'ATTEMPT_LIMIT_EXHAUSTED', 'RESOURCE_LIMIT_EXHAUSTED', 'UNKNOWN'):
            self.assertEqual(causal_details(BudgetRefusal(reason, 'PRIVATE_SECRET'))['causal_clock'], 'NONE')
        error = GuardRefusal(Decision(DecisionKind.STOP_UNSAFE, 'PRIVATE_SECRET', None))
        self.assertEqual(causal_details(error)['phase'], 'ADMISSION')
        self.assertEqual(causal_details(error)['reason'], 'PROGRESS_GUARD_STOPPED')
        self.assertNotIn('PRIVATE_SECRET', json.dumps(causal_details(error)))

    def test_cas_transport_allowance_respects_caps_at_fractional_origins(self):
        """The actual transport receives the smallest cap and the same fixed deadline."""
        from adp.network_git import GitHubCAS
        from adp.network_http import Response
        from adp.runtime_limits import current_request

        target = GitHubTarget("7", "R_fixture", 7, "fixture", "project", "work/task")
        settings = RuntimeSettings()
        now = 0.0
        transport = SimpleNamespace(runtime_settings=settings, bind_repository=lambda *args: None)
        observed = []

        def request(method, path, body, *, seconds):
            observed.append((seconds, current_request()["deadline_seconds"]))
            return Response(200, b'{}')

        transport.request = request
        for origin, caller, operation, allowance in (
                (2040.8, None, 60, 10), (1988.8 + 20 * 2.6, None, 60, 10), (2050.0, None, 60, 10),
                (2040.8, 0.2, 60, 0.2), (2040.8, 0.2, 0.125, 0.125)):
            with self.subTest(origin=origin, caller=caller, operation=operation), patch('time.monotonic', lambda: now):
                now = origin
                client = GitHubCAS(target, transport)
                with capture_measurements(), client.bounded(seconds=operation) as budget:
                    end = budget.end
                    client.request('GET', target.api, seconds=caller)
                    self.assertEqual(budget.end, end)
                dispatched, deadline_seconds = observed.pop()
                self.assertEqual(dispatched, allowance)
                self.assertEqual(deadline_seconds, min(end, origin + (caller or 10)) - origin)

    def test_shorter_request_deadline_and_stale_refusal_are_bound_to_actual_request(self):
        """A shorter effective bound expires first, and its error cannot report a later request."""
        from adp.runtime_limits import BudgetRefusal, request_observation, request_remaining
        at = 100
        with patch('time.monotonic', side_effect=lambda: at):
            with self.assertRaises(BudgetRefusal) as expired, operation_scope(RuntimeSettings()) as budget:
                with request_observation('GET', '/repos/fixture/project/issues/1'):
                    self.assertEqual(budget.request_deadline(), 110)
                    at = 103
                    request_remaining(102, no_transport=True)
            details = causal_details(expired.exception)
            self.assertEqual((details['reason'], details['deadline_seconds'], details['request_remaining_seconds']),
                ('REQUEST_DEADLINE_EXHAUSTED', 2, -1))
            with self.assertRaises(BudgetRefusal) as refused, operation_scope(RuntimeSettings()) as budget:
                with request_observation('POST', '/graphql'):
                    budget.request_deadline()
                    raise expired.exception
            details = causal_details(refused.exception)
            self.assertEqual((details['reason'], details['route_category'], details['request_remaining_seconds']),
                ('UNKNOWN', 'GRAPHQL', 10))
            self.assertNotIn('stop_disposition', details)

    def test_guard_accounting_refusals_keep_their_own_phase_and_original_decision(self):
        from adp.guard import GuardRefusal, ProgressGuard
        from adp.guard_types import Decision, DecisionKind, Observation, Outcome
        # Unit control of the actual rejecting accounting branches. The closed
        # unsafe item/decision is supplied; no canonical transition is permitted.
        decision = Decision(DecisionKind.STOP_UNSAFE, 'PRIVATE_SECRET', None)
        guard = ProgressGuard.__new__(ProgressGuard)
        guard._decision = lambda *a: decision
        guard._change = lambda task, identifier, transition: transition({}, {}, {'mode': 'unsafe'})
        for call in (lambda: guard._abandon_transition({}, {}, {'mode': 'unsafe'}, 'original', 'receipt'),
                     lambda: guard.observe('task', 'original', None, Observation(Outcome.UNKNOWN, ('receipt',), ('unknown',)))):
            with self.assertRaises(GuardRefusal) as caught: call()
            self.assertIs(caught.exception.decision, decision)
            self.assertEqual(causal_details(caught.exception)['phase'], 'ACCOUNTING')

    def test_product_resume_label_survives_retention_and_unknown_labels_are_redacted(self):
        """Real retention preserves both known Product names and hides unknown input."""
        cases = (
            ("product.review_admission", "product.review_admission"),
            ("product.resume_reviewed", "product.resume_reviewed"),
            ("product.private_unknown_fixture", "UNAVAILABLE"),
            ("unrelated.private_unknown_fixture", "UNAVAILABLE"),
        )
        with TemporaryDirectory() as directory:
            owner = SimpleNamespace(state=Path(directory))
            latest = owner.state / "runtime-diagnostics.json"
            archive = owner.state / "runtime-diagnostics"
            for name, expected in cases:
                with self.subTest(operation=name):
                    with capture_measurements() as capture:
                        with operation_scope(RuntimeSettings(), name=name):
                            pass
                    elapsed = time.monotonic() - capture["started"]
                    self.assertEqual(capture["rows"][-1]["name"], name)
                    result = _retain_measurements(owner, capture, elapsed, command="resume")
                    self.assertEqual(result["status"], "RETAINED")
                    raw = latest.read_bytes()
                    document = json.loads(raw)
                    before = {p.name: p.read_bytes() for p in archive.iterdir()}
                    self.assertEqual(hashlib.sha256(raw).hexdigest(), result["sha256"])
                    self.assertEqual(before[result["sha256"] + ".json"], raw)
                    self.assertEqual([document["operations"][0]["name"], document["operation_summaries"][0]["name"],
                        result["last_operation"]["name"], result["timing"]["roots"][0]["operation"]], [expected] * 4)
                    status = _retain_measurements(owner, capture, elapsed, command="status")
                    self.assertEqual(status["status"], "OBSERVED_NOT_PERSISTED")
                    self.assertEqual(latest.read_bytes(), raw)
                    self.assertEqual({p.name: p.read_bytes() for p in archive.iterdir()}, before)
                    if expected == "UNAVAILABLE":
                        self.assertNotIn(name.encode(), raw)
                        self.assertNotIn(name, json.dumps(result))
                        self.assertNotIn(name, json.dumps(status))

    def test_bounded_digest_tail_protects_previous_latest_and_status_is_nonwriting(self):
        with TemporaryDirectory() as directory:
            personal = SimpleNamespace(state=Path(directory)); personal.state.chmod(0o700)
            archive = personal.state / 'runtime-diagnostics'
            receipts = []
            for i in range(DIAGNOSTIC_RECORD_LIMIT + 3):
                # Actual scope/capture/retention owner; distinct elapsed observations.
                with capture_measurements() as capture, operation_scope(RuntimeSettings(), name='publication.publish'):
                    pass
                receipt = _retain_measurements(personal, capture, i, command='publish')
                self.assertEqual(receipt['status'], 'RETAINED'); receipts.append(receipt['sha256'])
                for sha in receipts[-2:]:
                    raw = (archive / (sha + '.json')).read_bytes()
                    self.assertEqual(hashlib.sha256(raw).hexdigest(), sha)
                self.assertLessEqual(len(list(archive.iterdir())), DIAGNOSTIC_RECORD_LIMIT)
            self.assertEqual(len(list(archive.iterdir())), DIAGNOSTIC_RECORD_LIMIT)
            self.assertFalse((archive / (receipts[0] + '.json')).exists())
            before = {p.name: (p.read_bytes(), p.stat().st_mtime_ns) for p in archive.iterdir()}
            latest = (personal.state / 'runtime-diagnostics.json').read_bytes()
            result = _retain_measurements(personal, capture, 100, command='status')
            self.assertEqual(result['status'], 'OBSERVED_NOT_PERSISTED')
            self.assertEqual({p.name: (p.read_bytes(), p.stat().st_mtime_ns) for p in archive.iterdir()}, before)
            self.assertEqual((personal.state / 'runtime-diagnostics.json').read_bytes(), latest)
            self.assertEqual(archive.stat().st_mode & 0o777, 0o700)
            self.assertTrue(all(p.stat().st_mode & 0o777 == 0o600 for p in archive.iterdir()))

    def test_existing_latest_is_preserved_and_failed_archive_write_does_not_replace_it(self):
        from adp.storage import atomic
        with TemporaryDirectory() as directory:
            personal = SimpleNamespace(state=Path(directory)); personal.state.chmod(0o700)
            latest = personal.state / 'runtime-diagnostics.json'
            original = b'{"schema_version":1,"operations":[]}\n'
            atomic(latest, original)
            sha = hashlib.sha256(original).hexdigest()
            with capture_measurements() as capture:
                pass
            with patch('adp.storage.atomic', side_effect=OSError('PRIVATE_SECRET')):
                refused = _retain_measurements(personal, capture, 1, command='publish')
            self.assertEqual(refused, {'status': 'UNAVAILABLE', 'reason': 'DIAGNOSTIC_RETENTION_FAILED'})
            self.assertEqual(latest.read_bytes(), original)
            result = _retain_measurements(personal, capture, 1, command='publish')
            self.assertEqual(result['status'], 'RETAINED')
            self.assertEqual((personal.state / 'runtime-diagnostics' / (sha + '.json')).read_bytes(), original)
            current = json.loads(latest.read_bytes())
            self.assertNotIn("request_accounting", json.loads(original))
            self.assertEqual(current["request_accounting"]["completed"]["transport_calls"], 0)

    def test_labelled_plain_error_is_not_a_nonlaunch_proof(self):
        from test_personal_network import PersonalNetworkTests
        from adp.network_git import GitHubCAS, NetworkUncertain
        f = PersonalNetworkTests(); f.setUp(); self.addCleanup(f.doCleanups)
        errors = []
        def denied():
            try:
                causal_require(False, 'PRIVATE_SECRET', phase='PROOF')
            except ADPError as error:
                self.assertIs(type(error), ADPError)
                self.assertFalse(hasattr(error, 'transport_stopped'))
                errors.append(error); raise
        f.http.authorize_write = denied
        service = GitHubCAS(f.target, f.http)
        with self.assertRaises(NetworkUncertain):
            service.request('POST', f.target.api + '/git/blobs', {'encoding': 'base64', 'content': 'YQ=='})
        self.assertEqual(len(errors), 1)
        self.assertEqual(causal_details(errors[0])['phase'], 'PROOF')
        self.assertTrue(service.unconfirmed_contexts())
        f.exchange.assert_not_called()


class PersonalHotfixDiagnosticsTests(LifecycleCLI, unittest.TestCase):
    class Fixture(consumers.TrackHistoryConsumers):
        def local_and_publish(self):
            p = self.personal.plan
            target = GitHubTarget(self.rid, p['repository']['node_id'], 17,
                *self.name.split('/'), p['feature']['branch'])
            self.http = TrackTransport(self, self.store, target)
            self.http_by_identity[typed(Identity, self.personal.intent['original']['identity'])] = self.http

    class GoverningIssueFixture(Fixture):
        def native_track(self):
            route = self.prefix + '/issues/1'
            original = self.transport.api.responses[route].body
            original['body'] += '\nDecision: https://github.com/' + self.name + '/issues/2\n'
            super().native_track()

    fixture_type = Fixture

    def setUp(self):
        if self._testMethodName in (
            'test_advance_push_keeps_governing_issue_request_deadline',
            'test_advance_push_missing_governing_issue_preserves_effect_evidence',
        ):
            self.fixture_type = self.GoverningIssueFixture
        super().setUp()

    def prepare(self):
        p = self.ok('preview', '--for-operation', 'run', status='PREVIEW')
        self.ok('run', '--reviewed', p['approval'], '--authorize-execution', status='LOCAL_DRAFT_CODE_REVIEWED')
        self.reopen()
        p = self.ok('publication-preview', status='PUBLICATION_PROPOSED')
        return p['approval']

    def failure(self, approval, *, unknown=False):
        original = PersonalPublication.attempt_proof
        def fail(owner, purpose, subject, payload):
            if purpose == 'dispatch-clock':
                if unknown:
                    raise ADPError('PRIVATE_SECRET_UNKNOWN_EXCEPTION')
                # Exercise the actual consent predicate, not exception-text classification.
                self.f.now = owner.window(owner.record())['expires_at']
            return original(owner, purpose, subject, payload)
        with patch.object(PersonalPublication, 'attempt_proof', fail):
            report, code = self.command('publish', '--reviewed', approval, '--authorize-publication',
                '--assume-administrative-quiescence', '--confirm-project-publication-rules')
        self.assertEqual((code, report['status']), (4, 'BLOCKED'), (report, self.rejections[-3:]))
        self.assertNotIn('PRIVATE_SECRET', json.dumps(report))
        return report

    def push(self, approval, *, composed=False):
        if composed:
            options = ('--allow-operation', 'PUSH', '--stop-after', 'PUSH', *self.effect)
            proposal = self.ok('advance-preview', *options, status='ADVANCE_PROPOSED')
            return self.command('advance', *options, '--reviewed', proposal['approval'], '--authorize-execution')
        return self.command('publish', '--reviewed', approval, '--authorize-publication',
            '--assume-administrative-quiescence', '--confirm-project-publication-rules')

    def issue_deadline(self, *, launched, composed=False, timeline=False, credential_timeout=False,
                       reread_stop=None, operation_timeout=False, untyped_timeline=False, governing_issue=False):
        from adp.execution_ports import UnconfirmedValidation
        from adp.network_git import GitHubCAS
        from adp.network_http import Response, native_request_facts, validation_stopped
        from adp.personal_product_http import PersonalProductTransport
        from adp.personal_product_review import ProductCoordinator
        from adp.runtime_limits import BudgetRefusal
        approval = self.prepare()
        f = self.f
        issue_path = f.prefix + '/issues/1'
        path = issue_path
        if timeline:
            path += '/timeline?per_page=100&page=1'
        if governing_issue:
            path = f.prefix + '/issues/2'
        dependencies = issue_path + '/dependencies/blocked_by?per_page=100&page=1'
        page_operation_timeout = timeline and operation_timeout
        original = f.http.request
        launched_file = f.base / 'offline-http-started'
        hits, dispatch_calls, later_admission = [], [], []
        withheld_directory = None

        def verify_stop(stop_path, subject, pid):
            receipt = validation_stopped(stop_path, subject, pid)
            if stop_path.name == 'http-stop.json' and stop_path.parent == withheld_directory:
                # The fixture contains the child but withholds this exact receipt from ADP.
                raise UnconfirmedValidation('validation:' + subject, str(stop_path.parent))
            return receipt

        original_request = GitHubCAS.request

        def admit(service, method, route, body=None, **kwargs):
            dispatching = any(o.service is service and getattr(o, '_dispatching', False) for o in self.owners)
            if dispatching and operation_timeout and (method, route) == ('GET', path):
                current_budget().tighten(seconds=1)
            try:
                return original_request(service, method, route, body, **kwargs)
            except BudgetRefusal as error:
                if dispatching and page_operation_timeout and (method, route) == ('GET', dependencies):
                    later_admission.append(causal_details(error))
                raise

        def request(method, route, body, **kwargs):
            nonlocal withheld_directory
            owner = next((o for o in self.owners if getattr(o, '_dispatching', False)), None)
            if owner is None:
                return original(method, route, body, **kwargs)
            closing = (reread_stop is not None and (method, route) == ('GET', issue_path)
                and any(call[1] == path for call in dispatch_calls))
            if untyped_timeline and (method, route) == ('GET', path):
                reply = original(method, route, body, **kwargs)
                self.assertEqual(reply.status, 200)
                malformed = Response(200, b'{}')
                f.http.last_response = (malformed.status, malformed.body, f.http.last_response[2])
                dispatch_calls.append((method, route, malformed.status))
                return malformed
            if not closing and (method, route) != ('GET', path):
                reply = original(method, route, body, **kwargs)
                dispatch_calls.append((method, route, reply.status))
                return reply
            budget, row = current_budget(), current_request()
            deadline = budget.started + row['deadline_seconds']
            if operation_timeout:
                self.assertEqual(deadline, budget.end)
                self.assertLess(deadline - time.monotonic(), budget.request_seconds)
            else:
                self.assertLess(deadline, budget.end)
            self.assertEqual(f.http.server.mutations, [])
            if timeline or governing_issue:
                self.assertIn(('GET', issue_path, 200), dispatch_calls)
            dispatch_calls.append((method, route, None))
            directory = owner.service._request_directory
            if closing and reread_stop == 'unconfirmed':
                withheld_directory = directory
            marker = f.base / 'offline-reread-started' if closing else launched_file
            native = PersonalProductTransport(owner.target, runtime_settings=f.http.runtime_settings)
            timeout = 'credential' if credential_timeout else 'http' if launched else 'after_credential'
            try:
                return controlled_request_deadline(native, method, route, body, marker=marker, timeout=timeout, **kwargs)
            finally:
                # The next successful Issue read may replace this nonfinal native slot.
                with patch('adp.network_http.validation_stopped', validation_stopped):
                    hits.append((owner, row, native_request_facts(directory, 'credential')[1], native_request_facts(directory)))

        workers = deepcopy(f.c.workers.records())
        with (patch.object(f.http, 'request', request), patch.object(GitHubCAS, 'request', admit),
              patch.object(ProductCoordinator, 'status', autospec=True, side_effect=ProductCoordinator.status) as status,
              patch('adp.network_http.validation_stopped', verify_stop)):
            result, code = self.push(approval, composed=composed)
        self.assertEqual(len(hits), 2 if reread_stop is not None and not untyped_timeline else 1,
            (result, self.rejections[-3:]))
        owner, request_row, credential_stop, (http, stop) = hits[0]
        diagnostic = result['runtime_diagnostics']['last_operation']
        row = owner.record()
        facts = owner.journal.effect_prior(row['action_id'], owner.guard)
        print('PUSH_DEADLINE', json.dumps({'timeline': timeline, 'credential_timeout': credential_timeout,
            'reread_stop': reread_stop, 'later_request': hits[-1][1] if reread_stop is not None else None,
            'untyped_timeline': untyped_timeline,
            'operation_timeout': operation_timeout, 'governing_issue': governing_issue, 'later_admission': later_admission,
            'calls': dispatch_calls, 'request': None if untyped_timeline else request_row,
            'terminal': diagnostic['terminal_cause'],
            'request_attempts': diagnostic['request_attempts'], 'stops': diagnostic['stop_observations'],
            'blocker': result['blockers'][0], 'evidence': (result['result'] or {}).get('effect_evidence'),
            'attempt_stop': facts['stop'], 'ref_effect': facts['effect'],
            'task_clock_open': self.clock()['open'] is not None}), flush=True)
        self.assertEqual(code, 4)
        reason = 'OPERATION_TIME_EXHAUSTED' if operation_timeout else 'REQUEST_DEADLINE_EXHAUSTED'
        expected = 'REQUIRED_ISSUE_OBSERVATION_INCOMPLETE' if timeline else reason
        self.assertEqual(result['blockers'][0]['code'], expected)
        if timeline:
            self.assertIn(':timeline is UNKNOWN', result['blockers'][0]['action'])
        if page_operation_timeout or governing_issue:
            self.assertEqual(dispatch_calls, [('GET', issue_path, 200), ('GET', path, None)])
            status.assert_not_called()
        if page_operation_timeout:
            later, = later_admission
            self.assertEqual(later['reason'], 'OPERATION_TIME_EXHAUSTED')
            self.assertEqual((later['request_ordinal'], later['registration'], later['http_client']),
                (None, 'UNKNOWN', 'UNKNOWN'))
        public_cause = result['blockers'][0].get('cause')
        self.assertEqual(public_cause, diagnostic['terminal_cause'])
        cause = public_cause or {}
        if untyped_timeline:
            if reread_stop == 'unconfirmed':
                self.assertEqual(public_cause, {'reason': 'UNKNOWN', 'request_ordinal': None,
                    'last_reached_stage': None, 'http_status': None, 'additional_stop': 'UNCONFIRMED'})
            else:
                self.assertIsNone(public_cause)
            status.assert_not_called()
        else:
            self.assertEqual((cause['reason'], cause['request_ordinal'], cause['method'], cause['route_category']),
                (reason, request_row['ordinal'], 'GET', 'ISSUE'))
            credential_stage = 'credential.supervisor_launched' if credential_timeout else 'credential.response_validated'
            self.assertEqual((cause['registration'], cause['credential_stage'], cause['stop_disposition'], cause['response']),
                ('REGISTERED', credential_stage, 'CONFIRMED', 'UNKNOWN'))
            self.assertLessEqual(cause['request_remaining_seconds'], 0)
            if operation_timeout:
                self.assertLessEqual(cause['operation_remaining_seconds'], 0)
                self.assertAlmostEqual(cause['deadline_seconds'], request_row['deadline_seconds'], places=3)
            else:
                self.assertGreater(cause['operation_remaining_seconds'], 0)
            self.assertEqual(cause['http_client'], 'STARTED' if launched else 'NOT_STARTED')
        self.assertNotIn('PRIVATE_FIXTURE_CREDENTIAL', json.dumps(result))
        self.assertIsNotNone(credential_stop)
        self.assertEqual(launched_file.exists(), launched and not untyped_timeline)
        self.assertEqual(launched_file.with_suffix('.credential').exists(), credential_timeout)
        if launched:
            self.assertEqual(request_row['http_stage'], 'http.supervisor_launched')
            if not untyped_timeline:
                self.assertEqual(cause['http_stage'], 'http.supervisor_launched')
            self.assertIs(stop['capture']['cli_started'], True)
            self.assertGreater(http['pid'], 0)
        else:
            self.assertEqual((http, stop), (None, None))
            self.assertEqual(cause['http_stage'], 'UNKNOWN')
        if reread_stop is not None:
            _, last, last_credential_stop, (last_http, last_stop) = hits[-1]
            self.assertTrue((f.base / 'offline-reread-started').exists())
            self.assertIsNotNone(last_credential_stop)
            self.assertGreater(last_http['pid'], 0)
            self.assertIs(last_stop['capture']['cli_started'], True)
            self.assertEqual(last['stop_disposition'], reread_stop.upper())
            self.assertEqual(dispatch_calls, [
                ('GET', issue_path, 200), ('GET', path, 200 if untyped_timeline else None),
                ('GET', issue_path + '/dependencies/blocked_by?per_page=100&page=1', 200),
                ('GET', issue_path + '/sub_issues?per_page=100&page=1', 200), ('GET', issue_path, None)])
            if not untyped_timeline:
                self.assertGreater(last['ordinal'], request_row['ordinal'])
                self.assertAlmostEqual(cause['deadline_seconds'], request_row['deadline_seconds'], places=3)
        fenced = reread_stop == 'unconfirmed'
        self.assertEqual(cause.get('additional_stop'), 'UNCONFIRMED' if fenced else None)
        self.assertEqual(bool(owner.service.unconfirmed_contexts()), fenced)
        if fenced:
            self.assertIsNotNone(self.clock()['open'])
        stop_and_effect = ('UNKNOWN', 'UNKNOWN') if fenced else ('STOPPED', 'ABSENT')
        self.assertEqual((facts['stop'], facts['effect']), stop_and_effect)
        evidence = result['result']['effect_evidence']
        self.assertEqual((evidence['acknowledged_objects'], evidence['attempt_stop'], evidence['ref_effect']),
            (0, *stop_and_effect))
        self.assertEqual((evidence['accounting'], evidence['next_decision']),
            ('FACTS_RECORDED', 'RECONCILE_ORIGINAL_PUBLICATION'))
        native_effect = owner.service._effect_record(row['action_id'])
        self.assertEqual(native_effect['objects'], [])
        if credential_timeout:
            self.assertEqual((native_effect['request']['status'], native_effect['request']['stop_clock']), ('STOPPED', None))
        self.assertNotIn(owner.target.ref, f.http.server.refs())
        self.assertEqual(f.http.server.mutations, [])
        self.assertEqual(f.c.workers.records(), workers)

    def test_push_issue_request_deadline_before_native_http_start(self):
        """The credential stops, the Issue GET never launches, and the original attempt settles."""
        self.issue_deadline(launched=False)

    def test_advance_push_issue_request_deadline_after_native_http_start(self):
        """The same Issue GET launches under composed PUSH, times out, and supplies a stopped receipt."""
        self.issue_deadline(launched=True, composed=True)

    def test_advance_push_required_issue_timeline_deadline_keeps_page_cause(self):
        self.issue_deadline(launched=True, composed=True, timeline=True)

    def test_advance_push_keeps_timeline_deadline_after_final_issue_deadline(self):
        self.issue_deadline(launched=True, composed=True, timeline=True, reread_stop='confirmed')

    def test_advance_push_keeps_timeline_deadline_and_later_unconfirmed_issue_stop(self):
        self.issue_deadline(launched=True, composed=True, timeline=True, reread_stop='unconfirmed')

    def test_advance_push_keeps_untyped_timeline_effect_after_final_issue_deadline(self):
        self.issue_deadline(launched=True, composed=True, timeline=True, reread_stop='confirmed', untyped_timeline=True)

    def test_advance_push_keeps_untyped_timeline_effect_with_later_unconfirmed_stop(self):
        self.issue_deadline(launched=True, composed=True, timeline=True, reread_stop='unconfirmed', untyped_timeline=True)

    def test_push_credential_deadline_before_http_supervision(self):
        self.issue_deadline(launched=False, credential_timeout=True)

    def test_advance_push_operation_deadline_during_credential_before_http(self):
        self.issue_deadline(launched=False, composed=True, credential_timeout=True, operation_timeout=True)

    def test_advance_push_keeps_timeline_operation_deadline_during_credential(self):
        self.issue_deadline(launched=False, composed=True, timeline=True, credential_timeout=True, operation_timeout=True)

    def test_advance_push_keeps_timeline_operation_deadline_during_http(self):
        self.issue_deadline(launched=True, composed=True, timeline=True, operation_timeout=True)

    def test_advance_push_keeps_governing_issue_request_deadline(self):
        self.issue_deadline(launched=True, composed=True, governing_issue=True)

    def test_advance_push_missing_governing_issue_preserves_effect_evidence(self):
        """A dispatch-only Decision Issue 404 blocks PUSH and keeps the original settlement."""
        from adp.discovery_github import Response
        from adp.personal_product_review import ProductCoordinator
        approval = self.prepare()
        f = self.f
        original = f.http.request
        issue, decision = f.prefix + '/issues/1', f.prefix + '/issues/2'
        calls, owners = [], []

        def request(method, route, body, **kwargs):
            owner = next((o for o in self.owners if getattr(o, '_dispatching', False)), None)
            if owner is not None and (method, route) == ('GET', decision):
                owners.append(owner)
                with patch.dict(f.transport.api.responses, {decision: Response(404, None)}):
                    response = original(method, route, body, **kwargs)
            else:
                response = original(method, route, body, **kwargs)
            if owner is not None:
                calls.append((method, route, response.status))
            return response

        with (patch.object(f.http, 'request', request),
              patch.object(ProductCoordinator, 'status', autospec=True, side_effect=ProductCoordinator.status) as status):
            result, code = self.push(approval, composed=True)
        self.assertEqual((code, result['status'], result['blockers'][0]['code']),
            (4, 'BLOCKED', 'REQUIRED_ISSUE_OBSERVATION_UNVERIFIED'))
        self.assertIsNone(result['blockers'][0].get('cause'))
        self.assertEqual(calls, [('GET', issue, 200), ('GET', decision, 404)])
        owner, = owners
        action_id = owner.record()['action_id']
        facts = owner.journal.effect_prior(action_id, owner.guard)
        self.assertEqual((facts['stop'], facts['effect']), ('STOPPED', 'ABSENT'))
        self.assertIsNotNone(owner.journal.effect_row(action_id)['effect']['facts_checkpoint'])
        objects = owner.service._effect_record(action_id)['objects']
        self.assertEqual(objects, [])
        self.assertEqual(f.http.server.mutations, [])
        self.assertNotIn(owner.target.ref, f.http.server.refs())
        evidence = (result.get('result') or {}).get('effect_evidence')
        self.assertIsNotNone(evidence, f'Original PUSH evidence missing after {status.call_count} product status replays')
        self.assertEqual(evidence, {
            'acknowledged_objects': len(objects),
            'attempt_stop': facts['stop'],
            'ref_effect': facts['effect'],
            'accounting': 'FACTS_RECORDED',
            'elapsed_ms': facts['elapsed_ms'],
            'next_decision': 'RECONCILE_ORIGINAL_PUBLICATION',
        })
        status.assert_not_called()

    def test_push_write_deadline_keeps_unconfirmed_stop_and_ref_effect_unknown(self):
        """Lose the exact final CAS response after a real fixture ref mutation."""
        from adp.execution_ports import UnconfirmedValidation
        from adp.network_http import UPDATE_REFS_MUTATION
        from adp.runtime_limits import BudgetRefusal
        approval = self.prepare()
        f = self.f
        original = f.http.request
        writes = []

        def request(method, path, body, **kwargs):
            response = original(method, path, body, **kwargs)
            if (method, path) == ('POST', '/graphql') and body['query'] == UPDATE_REFS_MUTATION:
                budget, row = current_budget(), current_request()
                deadline = budget.started + row['deadline_seconds']
                self.assertLess(deadline, budget.end)
                writes.append(row['ordinal'])
                try:
                    budget.check_request(deadline, now=deadline)
                except BudgetRefusal as error:
                    raise UnconfirmedValidation('private-fixture-context', '/private-fixture-stop') from error
            return response

        workers = deepcopy(f.c.workers.records())
        with patch.object(f.http, 'request', request):
            report, code = self.push(approval, composed=True)
        self.assertEqual(len(writes), 1, (report, self.rejections[-3:]))
        self.assertEqual(code, 4)
        cause = report['blockers'][0]['cause']
        self.assertEqual((cause['reason'], cause['request_ordinal'], cause['stop_disposition']),
            ('REQUEST_DEADLINE_EXHAUSTED', writes[0], 'UNCONFIRMED'))
        self.assertNotIn('private-fixture', json.dumps(report))
        pub = PersonalPublication(f.c, transport=f.http)
        row = pub.record()
        native = pub.service._effect_record(row['action_id'])
        self.assertEqual(native['final_request']['status'], 'STARTING')
        self.assertTrue(pub.service.unconfirmed_contexts())
        self.assertEqual(f.http.server.refs()[pub.target.ref], row['view']['revision'])
        self.assertEqual(sum(kind == 'ref' for kind, _ in f.http.server.mutations), 1)
        self.assertGreater(len(native['objects']), 0)
        evidence = report['result']['effect_evidence']
        self.assertEqual((evidence['acknowledged_objects'], evidence['attempt_stop'], evidence['ref_effect']),
            (len(native['objects']), 'UNKNOWN', 'UNKNOWN'))
        self.assertEqual(f.c.workers.records(), workers)

    def settle(self, approval):
        f = self.f
        with patch.object(f.http, 'request', side_effect=AssertionError('Settled replay must remain zero HTTP')), \
                patch.object(f.runtime, 'dispatch', side_effect=AssertionError('No replacement Worker')):
            report, code = self.command('publish', '--reviewed', approval, '--reconcile-only', '--authorize-memory-write')
        self.assertEqual((code, report['status']), (4, 'NETWORK_ATTEMPT_STOPPED'), (report, self.rejections[-3:]))
        result = report['result']
        self.assertEqual(result['factual_settlement'], 'RECORDED')
        self.assertIs(result['operation_succeeded'], False)
        self.assertEqual(tuple(result['facts'][k] for k in ('dispatch', 'stop', 'effect', 'outcome')),
            ('NOT_DISPATCHED', 'NOT_STARTED', 'NONE', 'NOTRUN'))
        return report

    def test_known_proof_expiry_then_cold_zero_http_settlement_keeps_both_digests_and_status(self):
        approval = self.prepare(); f = self.f
        workers = deepcopy(f.c.workers.records()); source = f.c.revision()
        failed = self.failure(approval)
        cause = failed['blockers'][0]['cause']
        self.assertEqual((cause['reason'], cause['phase'], cause['causal_clock']), ('CONSENT_EXPIRED', 'PROOF', 'CONSENT_UTC'))
        self.assertEqual(failed['blockers'][0]['code'], 'CONSENT_EXPIRED')
        self.assertEqual(failed['runtime_diagnostics']['last_operation']['terminal_cause'], cause)
        self.reopen(); settled = self.settle(approval)
        archive = f.personal.state / 'runtime-diagnostics'
        digests = [r['runtime_diagnostics']['sha256'] for r in (failed, settled)]
        self.assertEqual(len(set(digests)), 2)
        originals = {}
        for sha, outcome in zip(digests, ('ERROR', 'RETURNED')):
            path = archive / (sha + '.json'); raw = path.read_bytes(); originals[path.name] = raw
            self.assertEqual(hashlib.sha256(raw).hexdigest(), sha)
            body = json.loads(raw)
            self.assertEqual(body['command'], 'publish')
            self.assertEqual(body['operations'][-1]['outcome'], outcome)
        self.assertEqual(json.loads(originals[digests[0] + '.json'])['operations'][-1]['terminal_cause'], cause)
        self.assertIsNone(self.clock()['open'])
        before = deepcopy(self.clock()); self.reopen(); self.settle(approval)
        self.assertEqual(self.clock(), before)
        latest = (f.personal.state / 'runtime-diagnostics.json').read_bytes()
        for verb in ('status', 'publication-status'):
            report, _ = self.command(verb)
            self.assertEqual(report['runtime_diagnostics']['status'], 'OBSERVED_NOT_PERSISTED')
            self.assertEqual((f.personal.state / 'runtime-diagnostics.json').read_bytes(), latest)
            for name, raw in originals.items(): self.assertEqual((archive / name).read_bytes(), raw)
        self.assertEqual(f.c.workers.records(), workers); self.assertEqual(f.c.revision(), source)
        pub = PersonalPublication(f.c, transport=f.http); row = pub.record()
        item = pub.guard._snapshot(f.c.task_id, row['requirement'])[2]
        self.assertEqual(item['last']['settlement']['lineage']['ordinal'], 1)
        self.assertEqual(f.http.effects, [])

    def test_unknown_failure_and_diagnostic_write_failure_do_not_change_settlement_or_admit_work(self):
        from adp.storage import atomic
        approval = self.prepare(); f = self.f; workers = deepcopy(f.c.workers.records())
        def sink_failure(path, raw, **kw):
            if path.name == 'runtime-diagnostics.json' or path.parent.name == 'runtime-diagnostics':
                raise OSError('PRIVATE_DIAGNOSTIC_SINK')
            return atomic(path, raw, **kw)
        with patch('adp.storage.atomic', sink_failure):
            failed = self.failure(approval, unknown=True)
            self.assertEqual(failed['blockers'][0]['subreason'], 'UNKNOWN')
            self.assertNotIn('cause', failed['blockers'][0])
            self.assertEqual(failed['runtime_diagnostics']['status'], 'UNAVAILABLE')
            self.reopen(); settled = self.settle(approval)
            self.assertEqual(settled['runtime_diagnostics']['status'], 'UNAVAILABLE')
        self.reopen(); settled = self.settle(approval)
        self.assertEqual(settled['runtime_diagnostics']['status'], 'RETAINED')
        self.assertEqual(f.c.workers.records(), workers)
        pub = PersonalPublication(f.c, transport=f.http); row = pub.record()
        item = pub.guard._snapshot(f.c.task_id, row['requirement'])[2]
        self.assertEqual(item['last']['settlement']['lineage']['ordinal'], 1)
        self.assertIsNone(item['active']); self.assertIsNone(self.clock()['open']); self.assertEqual(f.http.effects, [])
