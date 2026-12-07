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

    def test_current_prerequisite_input_uses_authenticated_current_claims_and_refuses_drift(self):
        snapshot, _ = discover([issue(1), issue(2, state='closed'), issue(3)])
        first, dependency, unrelated = snapshot.issues
        first = replace(first, relations=(Relation('BLOCKED_BY', Target(snapshot.repository.name,
            dependency.number, dependency.identity.issue_id), 'NATIVE', 'fixture:dependency'),))
        snapshot = replace(snapshot, issues=(first, dependency, unrelated))
        authority = Authority()
        reviews = list(assessed(snapshot, authority))
        reviews[1] = authority.sign((snapshot,), replace(reviews[1], evidence=None, completed=True, governing_labels=('dep:governed',)))
        coordinator = SimpleNamespace(contract_issue=lambda:first, readiness_authority=authority,
            personal=SimpleNamespace(plan={'contract_policy':{},'issue_id':first.identity.issue_id,
                'window':{'expires_at':200}}), clock=lambda:100)
        track = PersonalTrack.__new__(PersonalTrack)
        track.c, track.personal, track.current_external_reviews = coordinator, coordinator.personal, tuple(reviews)
        coordinator.track = track
        self.assertEqual(track.review_claims((reviews[1],reviews[2])), track.review_claims((reviews[2],reviews[1])))
        track.contract_policy = lambda identity:{'governing_labels':[], 'governing_assignees':False}
        track.current_prerequisite_receipts = [{'identity':data(dependency.identity), 'receipt':'controlled-existing-receipt'}]
        track.prerequisite_snapshot = snapshot
        current = track.role_prerequisites(snapshot)
        self.assertEqual([r['contract']['number'] for r in current['current_native']], [2])
        self.assertEqual(len(current['readiness_reviews']),1)
        self.assertTrue(current['readiness_reviews'][0]['completed'])
        self.assertEqual(len(current['accepted_observations']), 1)
        governed = replace(snapshot, issues=(first,replace(dependency,labels=('dep:governed',)),unrelated))
        signed = authority.sign((governed,),replace(reviews[1],evidence=None))
        track.current_external_reviews = (signed,)
        label_context = track.role_prerequisites(governed)
        self.assertEqual(track.review_claims((signed,)),track.review_claims((reviews[1],)))
        self.assertNotEqual(label_context['current_native'],current['current_native'])
        self.assertFalse(label_context['accepted_observations'])
        track.current_external_reviews = tuple(reviews)
        # A newly edited body does not acquire the old signed DONE claim.
        edited = replace(snapshot, issues=(first, replace(dependency, body='New prerequisite acceptance'), unrelated))
        self.assertFalse(track.role_prerequisites(edited)['readiness_reviews'])
        self.assertNotEqual(track.role_prerequisites(edited)['current_native'],current['current_native'])
        # Actual admission owns fresh acceptance. This focused operand control
        # exercises the production stale-context comparison after that gate.
        worker = {'request':{'deadline':200}, 'context':{'original':data(first),'prerequisites':current}}
        coordinator.fresh = lambda:SimpleNamespace(snapshot=edited)
        personal = coordinator.personal
        with patch('adp.runtime_limits.operation_scope'), patch('adp.runtime_limits.settings_for', return_value=None):
            coordinator.transport = None
            with self.assertRaisesRegex(ADPError, 'prerequisite context changed'):
                PersonalCoordinator.observe_work_contract(coordinator,worker)
        self.assertIs(coordinator.personal,personal)
        # Mere closure or an unverified claim supplies no acceptance assertion.
        track.current_external_reviews = tuple(replace(r,evidence=None) for r in reviews)
        self.assertFalse(track.role_prerequisites(snapshot)['readiness_reviews'])
