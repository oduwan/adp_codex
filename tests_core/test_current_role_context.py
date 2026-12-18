"""Prospective compact input and immutable historical renderer controls."""
from copy import deepcopy
from dataclasses import replace
import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from adp.discovery_schema import data, digest, typed, work_contract
from adp.discovery_types import Issue, Text
from adp.discovery_types import Relation, Target
from adp.errors import ADPError
from adp.personal_runner import PersonalCoordinator
from adp.personal_track import PersonalTrack
from adp.personal_workers import model_context, prompt
from discovery_fixtures import discover, issue, Authority, assessed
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

    def test_admitted_prerequisite_context_is_not_requalified_at_worker_dispatch(self):
        snapshot, _ = discover([issue(1), issue(2, state='closed')])
        selected, dependency = snapshot.issues
        original = {'current_native': [{'contract': work_contract(dependency)}],
            'accepted_observations': [{'identity': data(dependency.identity), 'receipt': 'retained-fact'}],
            'readiness_reviews': []}
        worker = {'request': {'deadline': 200}, 'context': {'original': data(selected), 'prerequisites': original}}
        changed = replace(snapshot, issues=(selected, replace(dependency, body='Later new work')))
        coordinator = SimpleNamespace(personal=SimpleNamespace(plan={'contract_policy': {}, 'issue_id':selected.identity.issue_id,
            'window':{'expires_at':200}}), clock=lambda:100, transport=None, fresh=lambda:SimpleNamespace(snapshot=changed))
        before = deepcopy(worker)
        with patch('adp.runtime_limits.operation_scope'), patch('adp.runtime_limits.settings_for', return_value=None):
            PersonalCoordinator.observe_work_contract(coordinator, worker)
        self.assertEqual(worker, before)

    def test_current_selected_contract_still_refuses_while_dependency_context_is_frozen(self):
        snapshot, _ = discover([issue(1), issue(2, state='closed')])
        selected, dependency = snapshot.issues
        worker = {'request':{'deadline':200}, 'context':{'original':data(selected),
            'prerequisites':{'completion_observations':[{'identity':data(dependency.identity)}]}}}
        changed = replace(snapshot, issues=(replace(selected, body='Changed selected requirements'), dependency))
        coordinator = SimpleNamespace(personal=SimpleNamespace(plan={'contract_policy': {}, 'issue_id':selected.identity.issue_id,
            'window':{'expires_at':200}}), clock=lambda:100, transport=None, fresh=lambda:SimpleNamespace(snapshot=changed))
        before = deepcopy(worker)
        with patch('adp.runtime_limits.operation_scope'), patch('adp.runtime_limits.settings_for', return_value=None), \
                self.assertRaisesRegex(ADPError, 'Exact Worker contract witness is stale'):
            PersonalCoordinator.observe_work_contract(coordinator, worker)
        self.assertEqual(worker, before)
