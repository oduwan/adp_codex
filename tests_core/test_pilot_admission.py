"""Issue18: actual personal admission; disposable Git and synthetic external ports."""
from copy import deepcopy
from dataclasses import replace
import json
from urllib.parse import unquote
import unittest

from adp.discovery_github import Response as ReadResponse
from adp.errors import ADPError
from adp.execution_types import WorkerResult
from adp.github_rules import MESSAGE, RULES_DOC, PROTECTION_DOC
from adp.guard_types import Outcome
from adp.network_http import Response
from adp.personal_product_policy import observe_policy
from adp.schema import key
from test_personal_advance import AdvanceFixture
from personal_track_fixtures import TrackTransport
from test_personal_rules import Native, BASE, HEAD, denied


class FreePrivateTransport(TrackTransport):
    """Existing native fixture with exact private-plan responses, not authority mocks."""
    def __init__(self, *args):
        super().__init__(*args)
        self.server.permission = 'ADMIN'
        self.routes = []

    def request(self, method, path, body, *, seconds):
        self.routes.append((method, path))
        if method == 'GET' and ('/rules/branches/' in path or path.endswith('/protection')):
            value = {'message': MESSAGE, 'documentation_url': PROTECTION_DOC if path.endswith('/protection') else RULES_DOC,
                     'status': '403'}
            raw = json.dumps(value).encode()
            self.last_response = (403, raw, (('content-type', 'application/json'),))
            return Response(403, raw)
        prefix = self.target.api + '/branches/'
        if method == 'GET' and path.startswith(prefix) and not path.endswith('/trunk'):
            branch = unquote(path[len(prefix):])
            sha = self.server.refs().get('refs/heads/' + branch)
            value = {'name': branch, 'protected': False, 'commit': {'sha': sha}} if sha else {'message': 'Not Found'}
            status, raw = (200 if sha else 404), json.dumps(value).encode()
            self.last_response = (status, raw, ())
            return Response(status, raw)
        return super().request(method, path, body, seconds=seconds)


class PilotAdvanceTests(AdvanceFixture):
    def free_private(self):
        self.transport.api.responses[self.prefix].body['private'] = True
        self.transport.api.responses[self.prefix + '/rules/branches/trunk'] = denied()
        choices = self.start((1,))
        self.http = FreePrivateTransport(self, self.store, self.http.target)
        return replace(choices, accept_plan_unavailable=True)

    def test_absent_free_private_feature_advance_proposal_is_read_only(self):
        choices = self.free_private()
        before = self.observation_snapshot()
        proposal = self.c.advance_preview(choices, transport=self.http)
        self.assertEqual(proposal['status'], 'ADVANCE_PROPOSED', proposal)
        self.assertIsNone(proposal['result']['external']['expected_old'])
        self.assertEqual(proposal['result']['external']['policy']['availability']['rules']['status'], 'PLAN_UNAVAILABLE')
        self.assertEqual(self.observation_snapshot(), before)
        self.assertEqual(self.requests, [])
        self.assertEqual(self.http.effects, [])
        self.assertEqual(self.http.server.mutations, [])

    def test_absent_free_private_feature_runs_through_review_with_exact_cas(self):
        choices = self.free_private()
        proposal = self.c.advance_preview(choices, transport=self.http)
        result = self.c.advance(choices, reviewed=proposal['approval'], authorized=True, transport=self.http)
        self.assertEqual(result['status'], 'PRODUCT_REVIEWED', result)
        self.assertEqual([x['stage'] for x in result['stages']], ['RUN', 'PUSH', 'PR', 'CI', 'REVIEW'])
        workers = self.c.workers.records()
        self.assertEqual({w['purpose'] for w in workers}, {'original', 'develop', 'candidate', 'code', 'product'})
        self.assertEqual(len(workers), 5)
        self.assertTrue(all(w['phase'] == 'ACCOUNTED' for w in workers))
        refs = [row for kind, row in self.http.server.mutations if kind == 'ref']
        self.assertEqual(len(refs), 1)
        self.assertEqual(refs[0]['beforeOid'], '0' * 40)
        self.assertEqual(refs[0]['name'], self.http.target.ref)
        self.assertEqual(refs[0]['afterOid'], self.c.revision())
        self.assertFalse(refs[0]['force'])
        self.assertEqual(len(self.all_pulls), 1)
        self.assertTrue(self.all_pulls[0]['draft'])
        self.assertEqual(self.all_pulls[0]['head']['sha'], self.c.revision())
        self.assertEqual(self.c.record()['original_review'], next(w['request']['id'] for w in workers if w['purpose'] == 'original'))
        print('PILOT_BLOCKER_CONTROLLED_LIFECYCLE', json.dumps({'stages': [x['stage'] for x in result['stages']],
            'workers': len(workers), 'ref_updates': refs, 'pulls': len(self.all_pulls), 'status': result['status']}))

    def test_actual_scope_refusal_is_accounted_without_feature_or_replacement(self):
        self.start((1,))
        original = self.dispatch
        def refusing(request):
            observed = original(request)
            if json.loads(request.prompt.split('\n', 1)[1])['purpose'] == 'original':
                observed = replace(observed, result=WorkerResult(Outcome.FAIL, False, (), 'Actual synthetic independent scope rejection'))
                self.observed[request.id] = observed
            return observed
        self.runtime.dispatch.side_effect = refusing
        _, token = self.c.invocation()
        with self.assertRaisesRegex(ADPError, 'actual independent context did not approve'):
            self.c.run(reviewed=token, authorized=True)
        row = self.c.record()
        self.assertEqual(row['phase'], 'SCOPE')
        self.assertIsNone(row['original_review'])
        self.assertIsNone(row['feature_administration'])
        self.assertEqual(len(self.requests), 1)
        workers = self.c.workers.records()
        self.assertEqual(len(workers), 1)
        self.assertEqual(workers[0]['phase'], 'ACCOUNTED')
        observed = self.c.memory.inspect()
        task = observed['tasks'][key(self.c.task_id)]
        self.assertEqual(task['assignments'][workers[0]['assignment']['assignment_id']]['result']['outcome'], 'FAIL')
        guard = observed['state']['progress_guard']['requirements'][workers[0]['requirement']]
        self.assertIsNone(guard['active'])
        self.assertEqual({k: guard['counters'][k] for k in ('failures', 'stalls', 'reviews')}, {'failures': 1, 'stalls': 1, 'reviews': 1})
        before = deepcopy(observed)
        with self.assertRaisesRegex(ADPError, 'actual independent context did not approve'):
            self.c.workers.actual(workers[0], approval=True, accounted=True)
        self.assertEqual(self.c.memory.inspect(), before)
        self.assertEqual(len(self.requests), 1)
        self.assertEqual(self.http.effects, [])


class ExactPolicyTests(unittest.TestCase):
    def test_exact_absence_differs_from_omitted_and_present_operands(self):
        f = Native(); f.current = None
        def observe(**kw):
            return observe_policy(f, f.target, 'refs/heads/trunk', personal=(f.repository, f.owner),
                                  expected_sha=BASE, service=f.service, **kw)
        with self.assertRaises(ADPError): observe()
        self.assertEqual(observe(expected_head=None)['availability']['rules']['status'], 'PLAN_UNAVAILABLE')
        with self.assertRaises(ADPError): observe(expected_head=HEAD)
        f.current = HEAD
        with self.assertRaises(ADPError): observe(expected_head=None)
        self.assertEqual(observe(expected_head=HEAD)['availability']['classic']['status'], 'PLAN_UNAVAILABLE')

    def test_absence_does_not_relax_owner_base_entitlement_or_response_identity(self):
        for mutation in ('permission', 'owner', 'base', 'foreign', 'unknown', 'entitlement'):
            f = Native(); f.current = None
            if mutation == 'permission': f.permission = 'WRITE'
            elif mutation == 'owner': f.account = 92
            elif mutation == 'base': f.entries[f.prefix + '/branches/trunk'].body['commit']['sha'] = HEAD
            elif mutation == 'foreign': f.repository['node_id'] = 'another-repository'
            elif mutation == 'unknown': f.graph_error = [{'message': 'Unavailable'}]
            else: f.entries[f.prefix + '/branches/trunk/protection'] = ReadResponse(200, {})
            with self.subTest(mutation=mutation), self.assertRaises(ADPError):
                observe_policy(f, f.target, 'refs/heads/trunk', personal=(f.repository, f.owner),
                               expected_sha=BASE, expected_head=None, service=f.service)

    def test_missing_or_malformed_ref_cannot_prove_absence(self):
        from adp.personal_rules import ref_value
        for value in ({}, {'ref': {}}, {'ref': {'name': 'work/task'}}, {'ref': False}):
            with self.subTest(value=value), self.assertRaises(ADPError): ref_value(value, 'work/task')
        self.assertIsNone(ref_value({'ref': None}, 'work/task'))
