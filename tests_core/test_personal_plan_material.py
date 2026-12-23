"""Prospective plan-disabled applicability; authenticated fixtures, no live model."""
from copy import deepcopy
import json
import unittest
from unittest.mock import patch

from adp.discovery_schema import digest, typed
from adp.discovery_types import Identity
from adp.errors import ADPError
from adp.network_git import GitHubTarget
from adp.network_http import Response
from adp.personal_product_policy import observe_policy
from test_personal_hotfix_lifecycle import LifecycleCLI
import test_lifecycle_consumers as consumers
import test_personal_rules as rules
from test_pilot_admission import FreePrivateTransport
from github_api_contract_fixtures import child_response


class PlanMaterialTests(unittest.TestCase):
    def observe(self, f, *, material=False):
        return observe_policy(f, f.target, 'refs/heads/trunk', personal=(f.repository, f.owner),
            expected_sha=rules.BASE, service=f.service, expected_head=rules.HEAD, material=material)

    def test_exact_plan_material_excludes_only_commit_and_keeps_raw_digest(self):
        f = rules.Native(); branch = f.entries[f.prefix + '/branches/trunk'].body
        branch['commit'].update(url='original-url', node_id='original-node', commit={'message': 'Original base'})
        original = self.observe(f, material=True)
        expected = lambda p: digest({'branch': branch, 'rules': None, 'availability': p['availability']})
        self.assertEqual(original['digest'], expected(original))
        self.assertEqual(original['material'], digest({'branch': {k: v for k, v in branch.items() if k != 'commit'},
            'rules': None, 'availability': original['availability']}))
        self.assertEqual(original['availability']['protection_absence'], 'NOT_INDEPENDENTLY_OBSERVED')
        self.assertEqual(original['availability']['rules']['status'], 'PLAN_UNAVAILABLE')
        self.assertEqual(original['availability']['classic']['status'], 'PLAN_UNAVAILABLE')
        self.assertEqual(original['checks'], []); self.assertNotIn('PASS', str(original))
        self.assertNotIn('material', self.observe(f))
        moved = 'e' * 40
        branch['commit'] = {'sha': moved, 'url': 'merged-url', 'node_id': 'merged-node',
            'commit': {'message': 'Actual merge metadata'}}
        with patch.object(rules, 'BASE', moved):
            current = self.observe(f, material=True)
            legacy = self.observe(f)
        self.assertNotEqual(original['digest'], current['digest'])
        self.assertEqual(current['digest'], expected(current)); self.assertEqual(legacy['digest'], current['digest'])
        self.assertNotIn('material', legacy)
        self.assertEqual(original['material'], current['material'])
        self.assertEqual(original['availability'], current['availability'])
        # A non-commit branch operand remains material even without new checks.
        branch['new_policy_operand'] = True
        with patch.object(rules, 'BASE', moved):
            changed = self.observe(f, material=True)
        self.assertNotEqual(current['material'], changed['material'])

    def test_material_never_waives_identity_ref_authority_or_plan_evidence(self):
        for mutation in ('permission', 'account', 'rest-base', 'source', 'classic', 'arbitrary403'):
            f = rules.Native()
            if mutation == 'permission': f.permission = 'WRITE'
            elif mutation == 'account': f.account = 92
            elif mutation == 'rest-base': f.entries[f.prefix + '/branches/trunk'].body['commit']['sha'] = rules.HEAD
            elif mutation == 'source': f.current = rules.BASE
            elif mutation == 'classic': f.entries[f.prefix + '/branches/trunk/protection'] = rules.Response(200, {})
            else: f.entries[f.prefix + '/rules/branches/trunk?per_page=100&page=1'] = rules.denied(message='Access Denied')
            with self.subTest(mutation=mutation), self.assertRaises(ADPError):
                self.observe(f, material=True)
        f = rules.Native(); unavailable = self.observe(f, material=True)
        f.entries[f.prefix + '/rules/branches/trunk?per_page=100&page=1'] = rules.Response(200, [])
        observed = self.observe(f, material=True)
        self.assertNotIn('availability', observed)
        self.assertNotEqual(unavailable['material'], observed['material'])


class PlanMaterialCLI(LifecycleCLI, unittest.TestCase):
    class Fixture(consumers.TrackHistoryConsumers):
        def setUp(self):
            super().setUp()
            self.transport.api.responses[self.prefix].body['private'] = True
            self.transport.api.responses[self.prefix + '/rules/branches/trunk'] = rules.denied()

        def local_and_publish(self):
            """Prepare only the existing port; this control uses CLI RUN/PUSH."""
            p = self.personal.plan
            target = GitHubTarget(self.rid, p['repository']['node_id'], 17,
                *self.name.split('/'), p['feature']['branch'])
            self.http = FreePrivateTransport(self, self.store, target)
            self.http_by_identity[typed(Identity, self.personal.intent['original']['identity'])] = self.http
    fixture_type = Fixture

    def test_private_plan_manual_merge_keeps_review_and_refuses_changed_availability_or_authority(self):
        f = self.f
        proposed = self.ok('preview', '--for-operation', 'run', status='PREVIEW')
        self.ok('run', '--reviewed', proposed['approval'], '--authorize-execution', status='LOCAL_DRAFT_CODE_REVIEWED')
        self.reopen(); workers = deepcopy(f.c.workers.records()); source = f.c.revision()
        self.current_authority()
        grant = deepcopy(f.personal.grant)
        p = self.ok('publication-preview', status='PUBLICATION_PROPOSED')
        f.now += 8 * 86400
        self.reopen()
        result, code = self.command('publish', '--reviewed', p['approval'], '--authorize-publication',
            '--assume-administrative-quiescence', '--confirm-project-publication-rules')
        self.assertEqual((code, result['status']), (4, 'BLOCKED'), result)
        self.assertFalse((f.personal.state / 'publication.json').exists())
        self.ok('publish', '--reviewed', p['approval'], '--authorize-publication', '--accept-plan-unavailable',
            '--assume-administrative-quiescence', '--confirm-project-publication-rules', status='PUBLISHED_UNACCEPTED')
        self.reopen(); self.assertEqual(f.c.workers.records(), workers)
        p = self.ok('pr-preview', '--title', self.title, '--body', self.body, status='PR_PROPOSED')
        self.assertIn('plan_disabled_rules_assent', p['result'])
        f.now += 86400
        self.reopen()
        self.ok('pr-create', '--reviewed', p['approval'], '--title', self.title, '--body', self.body,
            '--authorize-pr', '--accept-plan-unavailable', *self.effect, status='PR_PRESENT')
        self.reopen()
        self.assertEqual(f.personal.grant, grant)
        self.assertEqual(sum(m == 'POST' and path.endswith('/pulls') for m, path, _ in f.http.effects), 1)
        self.current_authority()
        p = self.ok('ci-preview', status='ADVANCE_PROPOSED')
        self.ok('check-ci', '--reviewed', p['approval'], '--authorize-execution', status='NOT_REQUIRED')
        p = self.ok('product-preview', '--for-operation', 'review', status='ADVANCE_PROPOSED')
        self.ok('product-resume', '--for-operation', 'review', '--reviewed', p['approval'],
            '--authorize-execution', status='PRODUCT_REVIEWED')
        self.reopen(); workers = deepcopy(f.c.workers.records()); row = deepcopy(f.product.record())
        self.assertEqual(len(workers), 5); self.assertTrue(all(w['phase'] == 'ACCOUNTED' for w in workers))
        policy = row['intents'][0]['view']['facts']['policy']
        self.current_authority(status='PR_DRAFT')  # Bind the fifth Worker before the operator wait.
        # Model the actual child-selected API schema; the previous H6 port
        # always supplied merge_commit_sha regardless of its wire version.
        native = f.http.request
        def versioned(method, path, body, **kw):
            reply = native(method, path, body, **kw)
            headers = f.http.last_response[2]
            wire, headers, _ = child_response(reply, method, path, body, kw['seconds'],
                personal=True, headers=headers)
            f.http.last_response = (wire.status, wire.body, tuple(headers))
            return wire
        self.enterContext(patch.object(f.http, 'request', versioned))
        merged = self.manual_merge(); self.reopen()
        self.ok('product-status', status='MERGED_EXTERNALLY_VERIFIED')
        current = f.product.facts(merge=True)['policy']
        self.assertNotEqual(policy['digest'], current['digest'])
        self.assertEqual(policy['material'], current['material'])
        self.assertEqual(policy['availability'], current['availability'])
        self.assertEqual(current['availability']['protection_absence'], 'NOT_INDEPENDENTLY_OBSERVED')
        parked = self.ok('status', '--for-operation', 'resume', status='PREVIEW')
        clock = deepcopy(self.clock()); calls = len(f.http.routes)
        result, code = self.command('completion-preview')
        self.assertEqual((code,result['status']), (4,'BLOCKED'))
        self.assertIn('Resume the exact pending material decision before active work', self.rejections[-1][2])
        self.assertEqual(self.clock(),clock); self.assertEqual(len(f.http.routes),calls)
        # Completion is the next question after ordinary admission. An
        # intervening status-for-resume would deliberately park that decision.
        with patch.object(f.runtime,'dispatch',side_effect=AssertionError('Retain all five original Workers')):
            resumed = self.ok('resume','--reviewed',parked['approval'],'--authorize-execution',
                status='MERGED_EXTERNALLY_VERIFIED')
        self.assertEqual(resumed['result']['revision'], merged)
        self.assertEqual(resumed['controller']['next_step'], 'REVIEW_PROJECT_ACCEPTANCE')
        p = self.ok('completion-preview', status='COMPLETION_PROPOSED')
        self.assertIsNone(self.clock()['open'])
        request = f.http.request
        for change in ('availability', 'authority'):
            def changed(method, path, body, **kw):
                if change == 'availability' and method == 'GET' and path == f.prefix + '/rules/branches/trunk?per_page=100&page=1':
                    f.http.last_response = (200, b'[]', ())
                    return Response(200, b'[]')
                return request(method, path, body, **kw)
            permission = 'WRITE' if change == 'authority' else 'ADMIN'
            with self.subTest(change=change), patch.object(f.http, 'request', changed), \
                    patch.object(f.http.server, 'permission', permission):
                result, code = self.command('product-status')
                self.assertEqual((code, result['status']), (4, 'EXTERNAL_MERGE_OBSERVED_UNQUALIFIED'), result)
                result, code = self.command('complete', '--reviewed', p['approval'], '--authorize-memory-write',
                    '--confirm-project-acceptance')
                self.assertEqual((code, result['status']), (4, 'BLOCKED'), result)
        self.ok('complete', '--reviewed', p['approval'], '--authorize-memory-write',
            '--confirm-project-acceptance', status='ACCEPTED_COMPLETION')
        self.reopen(); self.assertEqual(f.c.workers.records(), workers); self.assertEqual(f.c.revision(), source)
        self.assertEqual(f.product.record(), row)
        self.assertIsNone(self.clock()['open'])
        self.assertEqual(len(f.all_pulls), 1); self.assertFalse(any(m == 'PUT' for m, _, _ in f.http.effects))
