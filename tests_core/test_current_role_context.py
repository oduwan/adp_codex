"""Prospective compact input and immutable historical renderer controls."""
from copy import deepcopy
from dataclasses import replace
import json
import unittest

from adp.discovery_schema import data, digest, typed, work_contract
from adp.discovery_types import Issue, Text
from adp.personal_workers import model_context, prompt
from test_worker_context import context


class CurrentRoleContextTests(unittest.TestCase):
    def test_each_role_receives_semantic_contract_checks_sources_and_exact_witnesses(self):
        for role in ('original','develop','candidate','code','product'):
            full = context(role)
            original = typed(Issue, full['original'])
            ref = original.url + '#issuecomment-99'
            original = replace(original, body='Implement bounded change. Decision: '+ref,
                comments=(Text('decision','Keep actual checks and exclusions','project','then',ref),
                    Text('noise','Incidental discussion, never requirements','someone','then','context:noise')))
            full.update(original=data(original), prompt_version=9 if role=='product' else 8,
                contract_policy={'governing_labels':[], 'governing_assignees':False})
            if role == 'original':
                full['track_preparation']['originals'][0]['issue'] = deepcopy(full['original'])
                full['track_preparation']['snapshot']['issues'][0] = deepcopy(full['original'])
            if role == 'product': full['acceptance_policy'] = {'github_ci':'NOT_REQUIRED'}
            before = deepcopy(full)
            visible = model_context(role, full)
            self.assertEqual(full,before)
            self.assertEqual(visible['original'],json.loads(json.dumps(work_contract(original))))
            self.assertEqual(visible['prescribed_checks'],['unit'])
            self.assertEqual(visible['original_witness'],'context.original:sha256:'+digest(full['original']))
            self.assertNotIn('Incidental discussion', json.dumps(visible['original']))
            self.assertIn('Keep actual checks and exclusions',json.dumps(visible['original']))
            self.assertEqual(json.loads(prompt(role,full).split('\n',1)[1]),visible)
            self.assertIn('current admitted semantic work contract', prompt(role,full))
            if role != 'original': self.assertIn('context.feedback:sha256:', visible['prior_outcomes']['feedback'])
