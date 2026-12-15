"""Prospective stage contract; controlled runtime results are mechanics only."""
from copy import deepcopy
from dataclasses import replace
import hashlib
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.extend((str(Path(__file__).resolve().parents[1] / 'tests'),
                 str(Path(__file__).resolve().parents[1] / 'tests_m7')))
from adp.errors import ADPError
from adp.personal_ci import github_ci_required
from adp.personal_continuation import preview, apply
from adp.personal_product import PersonalProduct
from adp.personal_product_policy import observe_policy
from adp.personal_product_review import ProductCoordinator
from adp.personal_storage import load_state
from adp.personal_workers import model_context, prompt
from personal_fixtures import NativePersonalReads
from personal_ci_diagnostic import stage1_operations
from test_personal_advance import AdvanceFixture
from test_personal_rules import Native, BASE, HEAD
from test_worker_context import context


class StagePromptTests(unittest.TestCase):
    def test_v6_frozen_bytes_and_v7_stage_contract_with_actual_qualified_profile(self):
        full = context('product')
        full.update(prompt_version=6, acceptance_policy={'github_ci': 'NOT_REQUIRED',
            'native_restrictions': 'PLAN_UNAVAILABLE is not absence'})
        self.assertEqual(hashlib.sha256(prompt('product', full).encode()).hexdigest(),
            '702a7f3e095524861559e451bebd87d136a27e17888d1858e4da6cd15140b54d')
        native = Native()
        policy = observe_policy(native, native.target, 'refs/heads/trunk',
            personal=(native.repository, native.owner), expected_sha=BASE,
            service=native.service, expected_head=HEAD)
        self.assertEqual(policy['availability']['protection_absence'], 'NOT_INDEPENDENTLY_OBSERVED')
        full.update(prompt_version=7, acceptance_policy={'stage': 'EXACT_SHA_PRE_MERGE_PRODUCT_REVIEW',
            'github_ci': 'NOT_REQUIRED', 'native_policy': policy, 'native_profile': 'SUPPORTED_PERSONAL_PLAN_DISABLED'})
        full['governance'][0]['content'] = 'Before Product approval, require the missing independent security audit.'
        full['project_gates'] = [{'status': 'UNKNOWN', 'policy': 'earlier REQUIRED', 'missing': ['unit']}]
        full['feedback'] = [{'outcome': 'FAIL', 'summary': 'Unresolved actual local failure'}]
        message = prompt('product', full); visible = model_context('product', full)
        self.assertEqual(visible['governance'], full['governance'])
        self.assertEqual(visible['feedback'], full['feedback'])
        self.assertEqual(visible['historical_project_gates'], full['project_gates'])
        self.assertEqual(visible['acceptance_policy']['native_policy'], policy)
        for wording in ('BEFORE Product approval', 'Mandatory local validation', 'earlier REQUIRED-CI UNKNOWN',
                'does not prove absence', 'Generic 403', "next operation's own plan-disabled assent",
                'does not accept actual post-merge completion', 'Known merge-only requirements remain binding'):
            self.assertIn(wording, message)
        self.assertNotIn('Reject missing, inconsistent, failed or unknown required evidence.', message)


class CurrentStageTests(AdvanceFixture):
    @stage1_operations
    def test_required_unknown_then_explicit_optional_current_review_and_bound_facts(self):
        selected = self.start(); self.http.conclusion = 'stale'
        self.assertTrue(github_ci_required(self.personal.plan))
        result = self.advance(replace(selected, operations=('RUN', 'PUSH', 'PR', 'CI'), stop_after='CI'))
        self.assertEqual(result['status'], 'UNKNOWN')
        old_ci = deepcopy(self.c.product.record()['gates'])
        self.assertEqual(old_ci[-1]['status'], 'UNKNOWN')
        self.assertFalse(old_ci[-1]['qualified'])
        self.assertEqual(len(self.requests), 4)
        self.now = self.personal.plan['window']['expires_at'] + 1
        grant = preview(self.c, seconds=3600, github_ci=False)
        apply(self.c, reviewed=grant['approval'], authorized=True, seconds=3600, github_ci=False)
        self.personal = load_state(self.personal.directory)
        self.c = ProductCoordinator(self.personal, self.transport, NativePersonalReads(self), runtime=self.runtime, clock=lambda: self.now)
        self.track = self.c.track
        flow = PersonalProduct(self.c, transport=self.http)
        # A generic denial cannot become plan-disabled policy or admit a Reviewer.
        self.http.denial = lambda method, path: '/rules/branches/trunk?' in path
        before = self.c.memory.inspect(); effects = deepcopy(self.http.effects)
        with self.assertRaises(ADPError): flow.execution_preview('REVIEW')
        self.assertEqual(self.c.memory.inspect(), before)
        self.assertEqual((len(self.requests), self.http.effects), (4, effects))
        self.http.denial = None
        proposal = flow.execution_preview('REVIEW')
        result = flow.execute('REVIEW', reviewed=proposal['approval'], authorized=True)
        self.assertEqual((result['status'], result['verdict']['outcome'], result['accounting']),
            ('PRODUCT_REVIEWED', 'PASS', 'ACCOUNTED'))
        self.assertEqual(result['permission_to_continue'], 'NOT_GRANTED_BY_RESULT')
        worker = self.c.worker(flow.record()['review'])
        self.assertEqual(worker['context']['prompt_version'], 11)
        visible = json.loads(worker['request']['prompt'].split('\n', 1)[1])
        self.assertEqual(visible, model_context('product', worker['context']))
        self.assertEqual(visible['acceptance_policy']['github_ci'], 'NOT_REQUIRED')
        for gate in [*self.c.record()['gates'], *old_ci]:
            self.assertIn(gate, visible['historical_project_gates'])
        self.assertEqual(flow.record()['gates'], old_ci)
        self.assertIn('earlier REQUIRED-CI UNKNOWN', visible['evidence_limit'])
        self.assertEqual(worker['context']['acceptance_policy']['native_policy'],
            flow.record()['execution'][-1]['view']['facts']['policy'])
        # Reconstruction is local: no renderer scan and no template-only request.
        with patch.object(flow, 'facts', side_effect=AssertionError('Renderer must not scan policy')):
            self.assertEqual(flow.review_context(_worker=worker), worker['context'])
            flow.verify_review()
            # Later same-source observation history must not be copied into an
            # earlier judgment. This renderer control grants no CI authority.
            row = deepcopy(flow.record()); row['gates'].append({**old_ci[-1], 'controlled_later_observation': True})
            with patch.object(flow, 'record', return_value=row):
                self.assertEqual(flow.review_context(_worker=worker), worker['context'])
        for field in ('base_sha', 'policy'):
            changed = deepcopy(flow.record()['execution'][-1]['view']['facts'])
            if field == 'base_sha': changed[field] = 'f' * 40
            else: changed[field]['digest'] = 'f' * 64
            with self.subTest(drift=field), self.assertRaisesRegex(ADPError, 'stage facts changed'):
                flow.review_context(_worker=worker, _facts=changed)
            row = deepcopy(flow.record()); entry = deepcopy(row['execution'][-1])
            entry.update(phase='PREPARED', approval='controlled-unadmitted-drift', result=None, reservation=None)
            entry['view']['facts'] = changed; row['execution'].append(entry)
            with patch.object(flow, 'record', return_value=row), patch.object(flow, 'save') as saved:
                with self.assertRaisesRegex(ADPError, 'stage policy/base changed'):
                    flow.bind_review_execution(entry['approval'], worker)
                saved.assert_not_called()
        before = self.c.memory.inspect(); count = len(self.requests)
        repeated = flow.execute('REVIEW', reviewed=proposal['approval'], authorized=True)
        self.assertEqual(repeated['execution'], 'NOT_REPEATED')
        self.assertEqual((len(self.requests), self.c.memory.inspect()), (count, before))
        self.assertTrue(self.http.pulls[0]['draft'])
        waiting = flow.proposed('MERGE', method='merge', delegate=True)
        self.assertEqual(waiting['status'], 'WAITING_HUMAN_APPROVAL')
        self.assertIsNone(waiting['approval'])
        self.assertEqual(self.c.memory.inspect(), before)
        self.assertEqual((len(self.requests), self.http.effects), (count, effects))
        print('EXACT_MODEL_VISIBLE_PRODUCT_V7', json.dumps({'request': worker['request'],
            'context': worker['context'], 'actual': result}, sort_keys=True), flush=True)


if __name__ == '__main__': unittest.main()
