"""Prospective ordinary4/4; actual original contracts are never normalized."""
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
import sys

sys.path.extend((str(Path(__file__).resolve().parents[1]/'tests'),str(Path(__file__).resolve().parents[1]/'tests_m7')))
from adp.errors import ADPError
from adp.guard_types import Limits,data
from adp.personal_enrollment import apply_personal
from adp.personal_recovery import CAPS
from adp.personal_storage import ROLE_LIMITS,approval,validate_plan
from personal_fixtures import PersonalFixture


class CapacityTests(PersonalFixture):
    def test_new_ordinary_grant_exact_profiles_repeat_and_narrower_limits(self):
        self.choices=replace(self.choices,seconds=3600)
        p,original,docs=self.plan()
        window=p['window']
        self.assertEqual((window['code_reviewers'],window['maximum_check_observations']),(4,4))
        self.assertEqual((ROLE_LIMITS['code_reviewers'],ROLE_LIMITS['maximum_check_observations']),(2,3))
        self.assertEqual(CAPS['code_reviewers'],2)
        self.assertEqual(p['guard']['limits'],data(Limits()))
        self.assertEqual({name:window[name] for name in ('scope_reviewers','developers','candidate_reviewers',
            'maximum_parallel','worker_seconds')},{'scope_reviewers':1,'developers':2,'candidate_reviewers':2,
                'maximum_parallel':1,'worker_seconds':300})
        for pair in ((2,4),(4,3),(3,4),(5,4),(4,5),(True,4),(4,4.0)):
            wrong=deepcopy(p)
            wrong['window'].update(code_reviewers=pair[0],maximum_check_observations=pair[1])
            with self.subTest(pair=pair),self.assertRaises(ADPError):validate_plan(wrong,self.directory)
        for name in ('developers','candidate_reviewers','scope_reviewers','worker_seconds','maximum_parallel'):
            wrong=deepcopy(p);wrong['window'][name]+=1
            with self.subTest(limit=name),self.assertRaises(ADPError):validate_plan(wrong,self.directory)
        old=deepcopy(p);old['window'].update(code_reviewers=2,maximum_check_observations=3)
        exact=deepcopy(old)
        validate_plan(old,self.directory)
        self.assertEqual(old,exact)  # Reading an already admitted contract cannot upgrade it.
        personal=apply_personal(p,original,docs,approved=approval(p),authorized=True,
            transport=self.transport,clock=lambda:self.now)
        before=personal.memory().inspect();intent=deepcopy(personal.intent)
        repeated=apply_personal(p,original,docs,approved=approval(p),authorized=True,
            transport=self.transport,clock=lambda:self.now)
        self.assertEqual(repeated.intent,intent);self.assertEqual(repeated.memory().inspect(),before)
        self.assertEqual(repeated.plan['window'],window)
        self.assertEqual(repeated.plan['window']['expires_at'],4600)
