"""Prospective policy clarity and explicit REVIEW reuse; external results synthetic."""
from copy import deepcopy
from dataclasses import replace
import hashlib
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.extend((str(ROOT/'tests'), str(ROOT/'tests_m7')))
from adp.cli import parser
from adp.errors import ADPError
from adp.guard_types import Outcome
from adp.personal_continuation import preview, apply
from adp.personal_product import PersonalProduct
from adp.personal_product_review import ProductCoordinator
from adp.personal_storage import load_state
from adp.personal_workers import model_context, prompt
from personal_fixtures import NativePersonalReads
from test_personal_advance import AdvanceFixture
from test_worker_context import context
from test_config import run


class PromptTests(unittest.TestCase):
    def test_all_five_v5_renderers_preserve_current_native_fixture_bytes(self):
        # #106 extended the generated Issue fixture. Identical complete inputs
        # also match the actual pre-#103 renderer; old evidence remains in Git.
        expected = {
            'candidate':'279f6634939d2e10d2818ed326a82c2d2a4e48d8ae6e23a236eba8526a9cd364',
            'code':'306675f903af7189954dd2d8442030fd2d4893ef740113c2c8da3fed43cc913d',
            'develop':'5498eb9070b49f9ef4c84e972831967d54a13d5ab3e393f2985b5218cc8f42d0',
            'original':'22ec56daa01ccc4fa0304e26eb10975964226cb7fe820751cc462aca25ba209e',
            'product':'d85940a4772f762d933862e7d18ab71c4574122a2ce2bbb92dee29330443270a'}
        for role, value in expected.items():
            self.assertEqual(hashlib.sha256(prompt(role, context(role)).encode()).hexdigest(), value)

    def test_current_policy_history_adverse_requirements_and_prompt_bound_remain_distinct(self):
        for required in (False, True):
            full = context('product')
            full.update(prompt_version=6, check_knowledge='PRESENT' if required else 'NOT_REQUIRED',
                prescribed_checks=['tests'] if required else [],
                acceptance_policy={'github_ci':'REQUIRED' if required else 'NOT_REQUIRED',
                    'native_restrictions':'PLAN_UNAVAILABLE is not absence'},
                project_gates=[{'status':'UNKNOWN','phase':'BEFORE_PR','missing':['tests']},
                    {'status':'FAIL','finding':'Actual failing local test'}],
                feedback=[{'outcome':'FAIL','summary':'Actual adverse finding'}])
            full['governance'][0]['content'] = 'All original local tests must pass. Explicit project CI requirements remain binding.'
            before=deepcopy(full); visible=model_context('product',full); message=prompt('product',full)
            self.assertEqual(full,before)
            self.assertEqual(visible['historical_project_gates'],full['project_gates'])
            for name in ('feedback','governance','original','developer_local_result','prior_code_review','actual_post_pr_evidence'):
                self.assertEqual(visible[name],full[name])
            self.assertEqual(visible['acceptance_policy']['github_ci'],'REQUIRED' if required else 'NOT_REQUIRED')
            self.assertIn('under an earlier operator policy cannot independently block acceptance',message)
            self.assertIn('explicit binding project requirements',message)
            self.assertIn('unavailable policy is not verified absence',message)
            full['original']['body']='Complete mandatory requirement é '*2000
            self.assertGreater(len(prompt('product',full).encode()),32768)
            self.assertEqual(model_context('product',full)['original']['body'],full['original']['body'])

    def test_reassessment_is_an_explicit_existing_review_operand(self):
        from adp.personal_runner import AdvanceSelection
        for command in ('product-preview','product-resume','advance-preview','advance'):
            args=['personal',command,'--repo','/tmp/source','--remote','origin','--directory','/tmp/state',
                '--reassess-review','a'*64]
            if command.startswith('product-'):args += ['--for-operation','review']
            if command in ('advance','product-resume'):args += ['--reviewed','exact-token']
            self.assertEqual(parser().parse_args(args).reassess_review,'a'*64)
        with self.assertRaises(ADPError):AdvanceSelection(reassess_review='a'*64).values()
        selected=AdvanceSelection(('REVIEW',),reassess_review='a'*64)
        self.assertEqual(selected.values()['reassess_review'],'a'*64)


class ReassessmentTests(AdvanceFixture):
    def tearDown(self):
        # Preserve causal state before the existing disposable fixture cleanup.
        if getattr(self,'c',None) is not None and self.c.record() is not None:
            flow=getattr(self.c,'product',None)
            print('REASSESSMENT_CLOSING_STATE',json.dumps({'canonical':self.c.memory.inspect(),
                'workers':self.c.workers.records(),'product':flow.record() if flow else None},sort_keys=True),flush=True)
        super().tearDown()

    def dispatch(self, request):
        observed=super().dispatch(request)
        if json.loads(request.prompt.split('\n',1)[1])['purpose']=='product' and not getattr(self,'approve_reassessment',False):
            observed=replace(observed,result=replace(observed.result,outcome=Outcome.UNKNOWN,approved=False,criteria=(),
                summary='Synthetic historical policy interpretation error: missing tests CI; source otherwise satisfactory'))
            self.observed[request.id]=observed
        return observed

    def test_actual_historical_unknown_explicit_same_sha_reassessment_and_recovery(self):
        selected=self.start();self.http.conclusion='stale'
        result=self.advance(replace(selected,operations=('RUN','PUSH','PR','CI'),stop_after='CI'))
        self.assertEqual(result['status'],'UNKNOWN');self.assertEqual(len(self.requests),4)
        old_ci=deepcopy(self.c.product.record()['gates'])
        check_charges=self.c.record()['observations']
        self.now=self.personal.plan['window']['expires_at']+1
        grant=preview(self.c,seconds=3600,github_ci=False)
        apply(self.c,reviewed=grant['approval'],authorized=True,seconds=3600,github_ci=False)
        self.personal=load_state(self.personal.directory)
        self.c=ProductCoordinator(self.personal,self.transport,NativePersonalReads(self),runtime=self.runtime,clock=lambda:self.now)
        self.track=self.c.track
        review=replace(selected,operations=('REVIEW',),stop_after='REVIEW')
        actual_context=PersonalProduct.review_context
        def historical(flow,**kw):
            value=actual_context(flow,**kw);value['prompt_version']=5;value.pop('acceptance_policy',None)
            return value  # Explicitly reconstruct the historical template; authority/accounting remain real.
        with patch.object(PersonalProduct,'review_context',historical):
            self.assertEqual(self.advance(review)['status'],'UNKNOWN')
        flow=self.c.product; old=self.c.worker(flow.record()['review']);old_id=old['request']['id']
        self.assertEqual(len(self.requests),5);self.assertEqual(old['phase'],'ACCOUNTED')
        self.assertEqual(old['context']['prompt_version'],5)
        retained={p.name:p.read_bytes() for p in self.c.workers.directory.glob('*.json')}
        before=self.c.memory.inspect();effects=deepcopy(self.http.effects);source=self.c.revision()
        counters=deepcopy(before['state']['progress_guard'])
        self.assertEqual(self.advance(review)['status'],'UNKNOWN')
        self.assertEqual(self.c.memory.inspect(),before);self.assertEqual(len(self.requests),5)
        # A template release alone also cannot create another request through manual REVIEW.
        proposal=flow.execution_preview('REVIEW')
        self.assertEqual(flow.execute('REVIEW',reviewed=proposal['approval'],authorized=True)['status'],'UNKNOWN')
        old_retained=proposal['approval']
        self.assertEqual(len(self.requests),5);self.assertEqual(self.c.memory.inspect(),before)
        for wrong in ('f'*64,self.c.record()['code_review']):
            with self.assertRaises(ADPError):flow.execution_preview('REVIEW',reassess_review=wrong)
        with self.assertRaises(ADPError):flow.execution_preview('CORRECT',reassess_review=old_id)
        proposal=flow.execution_preview('REVIEW',reassess_review=old_id)
        for token,authorized,operand in ((proposal['approval'],False,old_id),(proposal['approval']+'x',True,old_id),
                                        (proposal['approval'],True,None)):
            with self.assertRaises(ADPError):flow.execute('REVIEW',reviewed=token,authorized=authorized,reassess_review=operand)
        self.assertEqual(self.c.memory.inspect(),before);self.assertEqual(len(self.requests),5)
        self.approve_reassessment=True
        reassess=replace(review,reassess_review=old_id)
        # First interrupt after a real stopped response, while its original
        # reservation is active. Recover that request, never dispatch another.
        with patch.object(self.c.workers,'finish',side_effect=OSError('Synthetic stopped-before-accounting interruption')):
            with self.assertRaisesRegex(OSError,'stopped-before-accounting'):
                self.advance(reassess)
        flow=self.c.product; approved=flow.record()['execution'][-1]['approval']
        stopped=[w for w in self.c.workers.records() if w['purpose']=='product' and w['phase']=='STOPPED']
        self.assertEqual(len(stopped),1);self.assertEqual(len(self.requests),6)
        self.assertIsNotNone(self.c.memory.inspect()['state']['progress_guard']['requirements'][old['requirement']]['active'])
        # Read an older COMPLETE fact while this stopped request still owns
        # an active permit. Broad FORENSIC_REQUIRED is not terminal exhaustion.
        before_read=self.c.memory.inspect()
        original_read=flow.execute('REVIEW',reviewed=old_retained,authorized=True)
        self.assertEqual(original_read['execution'],'NOT_REPEATED')
        self.assertEqual(original_read['observation']['verdict']['outcome'],'UNKNOWN')
        self.assertEqual(original_read['observation']['progress_guard'],'FORENSIC_REQUIRED')
        self.assertEqual(original_read['observation']['blockers'][0]['subreason'],'ACTIVE_RESERVATION')
        self.assertEqual(self.c.memory.inspect(),before_read);self.assertEqual(len(self.requests),6)
        # Then interrupt after actual accounting, before the atomic pointer/COMPLETE save.
        save=PersonalProduct.save;interrupted=[]
        def stop_before_projection(obj,row):
            if row['review'] not in (None,old_id) and row['execution'][-1]['phase']=='COMPLETE' and not interrupted:
                interrupted.append(row['review']);raise RuntimeError('Synthetic post-accounting interruption')
            return save(obj,row)
        with patch.object(PersonalProduct,'save',stop_before_projection):
            with self.assertRaisesRegex(RuntimeError,'post-accounting interruption'):
                flow.execute('REVIEW',reviewed=approved,authorized=True,reassess_review=old_id)
        self.assertEqual(len(self.requests),6);self.assertEqual(len(interrupted),1)
        flow=self.c.product; approved=flow.record()['execution'][-1]['approval']
        result=flow.execute('REVIEW',reviewed=approved,authorized=True,reassess_review=old_id)
        self.assertEqual(result['status'],'PRODUCT_REVIEWED');self.assertEqual(len(self.requests),6)
        current=flow.verify_review();self.assertEqual(current['request']['id'],interrupted[0])
        self.assertEqual(current['request']['revision'],source);self.assertEqual(current['context']['prompt_version'],7)
        self.assertEqual(current['context']['reassessment']['request_id'],old_id)
        self.assertEqual(current['context']['reassessment']['result']['outcome'],'UNKNOWN')
        self.assertEqual(current['context']['validation_binding'],old['context']['validation_binding'])
        self.assertNotEqual(current['observation']['context_id'],old['observation']['context_id'])
        for name,value in retained.items():self.assertEqual((self.c.workers.directory/name).read_bytes(),value)
        self.assertEqual(self.http.effects,effects);self.assertEqual(self.c.revision(),source)
        self.assertEqual(flow.record()['gates'],old_ci);self.assertEqual(self.c.record()['observations'],check_charges)
        self.assertEqual(flow.execute('REVIEW',reviewed=approved,authorized=True,reassess_review=old_id)['execution'],'NOT_REPEATED')
        self.assertEqual(self.advance(review)['status'],'PRODUCT_REVIEWED')
        flow=self.c.product  # Use the actual flow selected by advance, as the CLI does.
        canonical=self.c.memory.inspect()
        repeated=flow.execution_preview('REVIEW')
        self.assertEqual(flow.execute('REVIEW',reviewed=repeated['approval'],authorized=True)['status'],'PRODUCT_REVIEWED')
        self.assertEqual(self.c.memory.inspect(),canonical)
        self.assertEqual(len(self.requests),6)
        self.assertTrue(all(e['phase']=='COMPLETE' for e in flow.record()['execution']))
        self.assertEqual(flow.verify_review()['request']['id'],current['request']['id'])
        with self.assertRaises(ADPError):flow.execution_preview('REVIEW',reassess_review=old_id)
        with self.assertRaises(ADPError):flow.execution_preview('REVIEW',reassess_review=current['request']['id'])
        self.assertEqual(len(self.requests),6)
        # A completed default-retain selection has no new reassessment operand.
        # Its exact original token remains historical after a later source/pointer
        # transition, without dispatch, new accounting or approval of that source.
        run(self.personal.feature,'commit','--allow-empty','-m','Controlled later source')
        later=run(self.personal.feature,'rev-parse','HEAD')
        self.c.memory.set_revision(self.c.task_id,later)
        runrow=self.c.record();runrow['revision']=later;self.c.save(runrow)
        productrow=flow.record();productrow['review']=None;flow.save(productrow)
        historical_state=self.c.memory.inspect()
        historical=flow.execute('REVIEW',reviewed=repeated['approval'],authorized=True)
        self.assertEqual(historical['execution'],'NOT_REPEATED')
        self.assertEqual(historical['observation']['verdict']['outcome'],'PASS')
        self.assertIn({'code':'SOURCE_CHANGED'},historical['observation']['blockers'])
        self.assertEqual(flow.review_status()['source_relation'],'HISTORICAL')
        with self.assertRaises(ADPError):flow.verify_review()
        self.assertEqual(self.c.memory.inspect(),historical_state)
        self.assertEqual(len(self.requests),6);self.assertEqual(self.http.effects,effects)
        print('ACTUAL_REASSESSMENT',json.dumps({'old':old_id,'new':current['request']['id'],'sha':source,
            'old_outcome':old['observation']['result']['outcome'],'new_outcome':current['observation']['result']['outcome'],
            'workers':len(self.requests),'shared_reviewers':sum(w['purpose'] in ('code','product') for w in self.c.workers.records()),
            'guard_before':counters,'guard_after':self.c.memory.inspect()['state']['progress_guard'],
            'new_dispatches':1,'replayed_effects':0,'old_ci':old_ci},sort_keys=True),flush=True)
