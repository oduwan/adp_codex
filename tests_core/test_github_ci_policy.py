"""Approved CI selection with real Git/M1/M2; remote/Worker results synthetic."""
from copy import deepcopy
from dataclasses import replace
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.extend((str(ROOT/'tests'), str(ROOT/'tests_m7')))
from adp.cli import parser
from adp.discovery_schema import digest
from adp.errors import ADPError
from adp.execution_types import WorkerResult
from adp.guard_types import Outcome
from adp.personal_ci import github_ci_required, not_requested
from adp.personal_enrollment import apply_personal
from adp.personal_storage import approval, load_state, validate_plan
from adp.personal_workers import developer_validation
from personal_fixtures import PersonalFixture, NativePersonalReads
from test_personal_advance import AdvanceFixture
import test_personal_product_ci as native_controls


class PolicyChoiceTests(PersonalFixture):
    def test_omitted_and_false_plan_apply_without_native_identity_or_infrastructure(self):
        plans=[]
        for choice in (None, False):
            with self.subTest(github_ci=choice):
                choices = replace(self.choices, github_ci=choice, directory=self.base/str(choice))
                with patch('adp.personal_enrollment.native_inventory', side_effect=AssertionError('No CI identity query')):
                    p, original, docs = self.plan(choices=choices, ci_transport=NativePersonalReads(self))
                self.assertEqual(p['check_requirements'], 'NOT_REQUIRED')
                self.assertEqual(p['check_identity_status'], 'NOT_REQUESTED')
                self.assertEqual(p['checks'], []); self.assertEqual(p['required_check_names'], [])
                self.assertFalse(choices.directory.exists())
                self.assertFalse(not_requested(p, p['checkout']['head'])['qualified'])
                plans.append((p,original,docs))
        p,original,docs=plans[0]
        personal = apply_personal(p, original, docs, approved=approval(p), authorized=True,
            transport=self.transport, clock=lambda:self.now)
        self.assertTrue(personal.memory().inspect()['local_owner'])
        self.assertFalse((personal.state/'run.json').exists())

    def test_true_preserves_discovery_exact_policy_and_approval_binding(self):
        choices = replace(self.choices, github_ci=True, checks=('unit',), accept_native_job_records=True)
        p, original, docs = self.plan(choices=choices, ci_transport=NativePersonalReads(self))
        self.assertTrue(github_ci_required(p)); self.assertEqual(p['check_requirements'], 'PRESENT')
        self.assertEqual(p['checks'][0]['origin'], 'github-app:9')
        changed = deepcopy(p); changed.update(check_requirements='NOT_REQUIRED', checks=[],
            required_check_names=[], unresolved_check_names=[], check_identity_status='NOT_REQUESTED', accept_native_job_records=False)
        self.assertNotEqual(approval(p), approval(changed))
        with self.assertRaisesRegex(ADPError, 'Approve the exact'):
            apply_personal(changed, original, docs, approved=approval(p), authorized=True, transport=self.transport, clock=lambda:self.now)
        for old in ('PRESENT', 'UNKNOWN', 'VERIFIED_ABSENT'):
            self.assertTrue(github_ci_required({'check_requirements':old}))
        empty, _, _ = self.plan(choices=replace(self.choices, github_ci=True))
        self.assertEqual(empty['check_requirements'], 'PRESENT')  # Mandatory is not an absence assertion.

    def test_retained_legacy_prepared_plan_keeps_exact_policy_and_original_consent(self):
        from adp.personal_storage import persist_intent, create_private
        from adp.storage import atomic
        from adp.schema import encode
        # An actually protected pre-option UNKNOWN plan, not a new opt-out.
        p, original, docs=self.plan(choices=replace(self.choices,github_ci=True))
        p['check_requirements']='UNKNOWN'
        validate_plan(p,Path(p['effects']['directory']))
        # Retained legacy fixture includes its real protected marker/intent pairing.
        pointer=Path(p['effects']['marker']);create_private(pointer.parent)
        atomic(pointer,encode({'schema_version':1,'directory':p['effects']['directory'],'approval':approval(p)}),replace=False)
        persist_intent(Path(p['effects']['directory']),p,original,docs)
        current, current_original, current_docs=self.plan(choices=replace(self.choices,github_ci=True),approved=approval(p))
        self.assertEqual((current,current_original,current_docs),(p,original,docs))
        personal=apply_personal(p,original,docs,approved=approval(p),authorized=True,transport=self.transport,clock=lambda:self.now)
        self.assertEqual(personal.plan,p);self.assertEqual(personal.intent['approval'],approval(p))
        with self.assertRaisesRegex(ADPError,'original approved GitHub CI policy'):
            self.plan(choices=replace(self.choices,github_ci=False),approved=approval(p))

    def test_boolean_and_off_inventory_are_closed_and_cli_omission_needs_no_answer(self):
        for value in (0, 1, 'false'):
            with self.subTest(value=value), self.assertRaisesRegex(ADPError, 'boolean'):
                self.plan(choices=replace(self.choices, github_ci=value))
        for value in (None, False):
            with self.assertRaisesRegex(ADPError, 'require --github-ci'):
                self.plan(choices=replace(self.choices, github_ci=value, checks=('unit',)))
        p, _, _ = self.plan(choices=replace(self.choices, github_ci=None))
        p['check_identity_status'] = 'OBSERVED'
        with self.assertRaisesRegex(ADPError, 'Optional GitHub CI'):
            validate_plan(p, Path(p['effects']['directory']))
        for family in ('personal', 'codex'):
            prefix=[family,'plan','--repo','/tmp/source','--remote','origin', '--issue','1','--path','product']
            if family=='codex':prefix+=['--personal']
            for extra, expected in (([],None),(['--github-ci'],True),(['--no-github-ci'],False)):
                self.assertIs(parser().parse_args(prefix+extra).github_ci, expected)

    def test_local_test_failure_still_refuses_developer_pass(self):
        context={'development_protocol':2, 'check_knowledge':'NOT_REQUIRED'}
        report={'change':'admitted change', 'checks':[{'command':'python -m unittest','outcome':'FAIL','result':'one failure'}], 'limitations':''}
        with self.assertRaisesRegex(ADPError, 'Failed or unexecuted local checks'):
            developer_validation(context, WorkerResult(Outcome.PASS,False,(),json.dumps(report)))
        failed=WorkerResult(Outcome.FAIL,False,(),'Actual local test failure')
        developer_validation(context, failed)
        self.assertEqual(failed.outcome, Outcome.FAIL)

    def test_optional_accounting_episode_inherits_policy_without_identity_requests(self):
        from types import SimpleNamespace
        from adp.personal_episode import qualified_checks, make_plan
        p, _, _ = self.plan(choices=replace(self.choices, github_ci=False))
        root=SimpleNamespace(plan=p, directory=Path(p['effects']['directory']))
        choices={'workspace':p['feature']['workspace'],'branch':p['feature']['branch'],
            'paths':p['paths'],'commit_message':p['commit_message'],'commit_body':p['commit_body'],'checks':[]}
        self.assertEqual(qualified_checks(root,choices,None),[])
        current=make_plan(root,{'choices':choices,'checks':[],'window':p['window'],'discovery_digest':p['discovery_digest']})
        self.assertEqual(current['check_requirements'],'NOT_REQUIRED')
        self.assertEqual(current['check_identity_status'],'NOT_REQUESTED');self.assertEqual(current['checks'],[])
        self.assertEqual(p['check_requirements'],'NOT_REQUIRED')


class MandatoryNativeTests(unittest.TestCase):
    def test_native_merge_readiness_matrix_keeps_required_and_unknown_states_closed(self):
        from types import SimpleNamespace
        from adp.personal_product import PersonalProduct
        flow=PersonalProduct.__new__(PersonalProduct)
        for required in (False,True):
            flow.personal=SimpleNamespace(plan={'check_requirements':'PRESENT' if required else 'NOT_REQUIRED'})
            for names in ([],['tests']):
                facts={'policy':{'checks':names}}
                for state in ('clean','unstable','blocked','behind','dirty','unknown','has_hooks',None):
                    for draft,mergeable in ((False,True),(True,True),(False,False),(False,None)):
                        item={'draft':draft,'mergeable':mergeable,'mergeable_state':state}
                        expected=(draft is False and mergeable is True and (state=='clean' or
                            (state=='unstable' and not required and not names)))
                        self.assertEqual(flow.merge_ready(item,facts),expected,(required,names,item))

    def test_required_native_pass_fail_pending_unknown_and_identity_negatives(self):
        case=native_controls.PersonalProductCITests();case.setUp()
        for conclusion, state, expected, qualified in (
                ('success','completed','PASS',True),('failure','completed','FAIL',False),
                (None,'in_progress','PENDING',False),('stale','completed','UNKNOWN',False)):
            case.run.update(conclusion=conclusion,status=state)
            result=case.evaluate()
            self.assertEqual((str(result.status),result.qualified),(expected,qualified))
        # Realistic same-name/app push and PR checks are conservatively ambiguous.
        case.run.update(conclusion='success',status='completed')
        case.rows=[case.run,{**case.run,'id':72,'url':case.run['url'].removesuffix('71')+'72'}]
        self.assertFalse(case.evaluate().qualified)
        case.rows=[case.run];case.run['head_sha']='b'*40
        self.assertFalse(case.evaluate().qualified)
        case.run['head_sha']=case.sha;case.run['app']={'id':999}
        self.assertFalse(case.evaluate().qualified)


class OptionalLifecycleTests(AdvanceFixture):
    def setUp(self):
        super().setUp()
        self.choices=replace(self.choices,github_ci=None)

    def test_actual_no_ci_lifecycle_merge_report_next_and_native_restrictions(self):
        with (patch('adp.personal_enrollment.native_inventory',side_effect=AssertionError('No setup CI identity')),
              patch('adp.personal_product.native_inventory',side_effect=AssertionError('No product CI identity')),
              patch('adp.project_validation.ProjectValidation.observe',side_effect=AssertionError('No CI observation'))):
            selected=self.start()
            selected=replace(selected,operations=tuple(op for op in selected.operations if op!='CI'))
            routes=[]
            self.http.hook=lambda method,path:routes.append((method,path))
            self.http.conclusion='stale'  # Available UNKNOWN is deliberately not requested.
            reviewed=self.advance(selected)
            self.assertEqual(reviewed['status'],'PRODUCT_REVIEWED',reviewed)
            self.assertEqual(len(self.requests),5)
            self.assertEqual(len({o.context_id for o in self.observed.values() if o.context_id}),5)
            self.assertTrue(all(w['phase']=='ACCOUNTED' for w in self.c.workers.records()))
            self.assertEqual(self.c.record()['observations'],0)
            product=self.c.product
            self.assertEqual(product.record()['gates'],[])
            disposition=product.qualified()
            self.assertEqual(disposition['status'],'NOT_REQUIRED')
            self.assertFalse(disposition['qualified']);self.assertFalse(disposition['verified_absence'])
            self.assertNotIn('observed_at',disposition)
            self.assertEqual(disposition['policy'],digest(self.personal.plan))
            self.assertEqual(disposition['pull'],product.record()['pull'])
            self.assertFalse(any(e['view']['operation']=='CI' for e in product.record()['execution']))
            product_worker=self.c.worker(product.record()['review'])
            self.assertEqual(product_worker['context']['actual_post_pr_evidence'],disposition)
            self.assertEqual(product_worker['observation']['result']['criteria'],['product'])
            self.all_pulls[0]['draft']=False  # Separate controlled project readiness action.
            later=replace(selected,operations=('MERGE','COMPLETE','REPORT'),stop_after='REPORT',
                          delegate_merge=True,accept_envelope=True,merge_method='squash')
            before=deepcopy(self.http.effects);workers=len(self.requests)
            # Native restrictions independently remain binding; no observation or PUT can waive them.
            self.http.rules=[{'type':'required_status_checks','parameters':{'required_status_checks':
                [{'context':'unit','integration_id':9}],'strict_required_status_checks_policy':False}}]
            with self.assertRaises(ADPError) as native:self.advance(later)
            self.assertEqual(native.exception.reason,'NATIVE_CI_REQUIRED')
            self.assertEqual(self.http.effects,before);self.assertEqual(len(self.requests),workers)
            self.http.rules=[]
            self.all_pulls[0]['mergeable_state']='blocked'
            waiting=self.advance(later)
            self.assertEqual(waiting['status'],'WAITING_HUMAN_APPROVAL',waiting)
            self.assertEqual(self.http.effects,before)
            self.all_pulls[0]['mergeable_state']='unstable'
            self.http.conclusion=None  # Available PENDING/UNKNOWN still does not become a requested check.
            merged=self.advance(later)
            self.assertEqual(merged['status'],'AWAITING_ACCEPTANCE',merged)
            self.assertEqual(self.c.record()['observations'],0)
            self.assertEqual(self.c.product.record()['gates'],[])
            actual=replace(later,completion_reviewed=merged['result']['approval'],confirm_acceptance=True)
            completed=self.advance(actual)
            self.assertEqual(completed['status'],'REPORTED',completed)
            self.assertEqual([m for m,_,_ in self.http.effects],['POST','PUT','POST'])
            self.assertEqual(len(self.all_comments),1)
            identity=next(i for i,o in self.c.track.originals.items() if o.issue.number==1)
            receipt=self.c.track.accepted(identity,transport=self.http,runtime=self.runtime)
            self.assertEqual(receipt['ci'],disposition)
            self.assertEqual(receipt['merge_payload']['method'],'squash')
            self.assertEqual(merged['result']['result']['parents'],[receipt['merge_payload']['expected_base']])
            with product.service.bounded():
                unsupported = product.forge.observe(digest(receipt), 'MERGE',
                    {**receipt['merge_payload'], 'method': 'rebase'}, attempted=True)
            self.assertEqual(unsupported.status, 'UNKNOWN')
            self.assertIn('NOT_REQUIRED',self.all_comments[0]['body'])
            memory=self.c.memory;original_window=deepcopy(self.personal.plan['window'])
            self.synchronize(receipt['merge'])  # Explicit separate project owner synchronization.
            successor=replace(self.next_choices(2),checks=(),accept_native_job_records=False)
            follow=replace(actual,operations=('NEXT',),stop_after='NEXT',confirm_acceptance=False,
                completion_reviewed=None,next_choices=successor)
            proposed=self.advance(follow)
            self.assertEqual(proposed['status'],'NEXT_PROPOSED',proposed)
            self.assertIsNone(successor.github_ci)  # Actual typed omission inherits the track.
            self.assertEqual(proposed['result']['result']['plan']['check_requirements'],'NOT_REQUIRED')
            approved=replace(follow,next_reviewed=proposed['result']['approval'],setup_approved=proposed['result']['setup_approval'])
            result=self.advance(approved)
            self.assertEqual(result['status'],'NEXT_ENROLLED_SCOPE_REVIEW_REQUIRED',result)
            child=load_state(Path(result['directory']))
            self.assertEqual(child.plan['check_requirements'],'NOT_REQUIRED')
            self.assertEqual(child.plan['checkout']['head'],receipt['merge'])
            self.assertTrue(child.memory().inspect()['local_owner'])
            self.assertIsNone(memory.inspect()['state']['owner'])
            self.assertFalse((child.state/'run.json').exists())
            self.assertEqual(self.personal.plan['window'],original_window)
            self.assertEqual(len(self.requests),5)
            self.assertEqual(self.c.record()['observations'],0)
            self.assertFalse(any('/check-runs' in path or '/check-suites' in path or '/statuses' in path for _,path in routes))
            print('OPTIONAL_CI_LIFECYCLE',json.dumps({'status':result['status'],'workers':len(self.requests),
                'ci_observations':0,'ci_gates':0,'ci_status':'NOT_REQUIRED','effects':[m for m,_,_ in self.http.effects],
                'source':receipt['source'],'merge':receipt['merge'],'successor':child.plan['issue'],
                'old_owner_released':True,'successor_workers':0},sort_keys=True),flush=True)

    def test_explicit_disabled_local_failure_refuses_before_commit_or_publication(self):
        self.choices=replace(self.choices,github_ci=False)
        selected=self.start()
        original=self.runtime.dispatch
        def failed_local(request):
            observed=original(request)
            if json.loads(request.prompt.split('\n',1)[1])['purpose']=='develop':
                report={'change':'admitted change','checks':[{'command':'python -m unittest','outcome':'FAIL','result':'failure'}], 'limitations':''}
                observed=replace(observed,result=WorkerResult(Outcome.PASS,False,(),json.dumps(report)))
                self.observed[request.id]=observed
                return observed
            return observed
        with patch.object(self.runtime,'dispatch',side_effect=failed_local):
            with self.assertRaisesRegex(ADPError,'Failed or unexecuted local checks'):
                self.advance(selected)
        self.assertEqual(self.c.record()['observations'],0)
        self.assertEqual(self.http.effects,[])
        self.assertFalse(any(a['operation']=='COMMIT' for a in self.c.record()['actions'].values()))
