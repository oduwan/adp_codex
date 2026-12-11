"""Actual post-PR CI/Guard accounting with real Git and synthetic native reads."""
from copy import deepcopy
from dataclasses import replace
import json
from pathlib import Path
import sys
from unittest.mock import patch

sys.path.extend((str(Path(__file__).resolve().parents[1]/'tests'),str(Path(__file__).resolve().parents[1]/'tests_m7')))
from adp.discovery_schema import digest
from adp.errors import ADPError
from adp.guard_schema import requirement_id
from adp.guard_types import DecisionKind, Observation, Outcome, data
from adp.personal_storage import read_private
from adp.network_http import Response
from adp.schema import encode
from adp.storage import atomic
from personal_product_fixtures import ProductFixture


class CIStageTests(ProductFixture):
    def ready_ci(self, checks=('unit',)):
        self.choices=replace(self.choices,seconds=3600,checks=checks,accept_native_job_records=True)
        f=self.product_ready();self.create_pr()
        return f

    def test_actual_qualified_ci_preserves_counters_authenticates_receipt_and_reconciles_once(self):
        f=self.ready_ci();self.http.conclusion='failure'
        self.assertEqual(self.execute_product('CI',accept_native=True)['status'],'FAIL')
        identifier=requirement_id(f.ci_specification.contract,f.ci_specification.gate)
        before=self.c.memory.inspect()['state']['progress_guard']['requirements'][identifier]['counters']
        self.assertEqual((before['failures'],before['stalls']),(1,1))
        self.http.conclusion='success';rejections=[]
        proposal=f.execution_preview('CI',accept_native=True)
        # Preserve the actual retained response before accounting, then leave
        # this owning lease. Every refusal below opens the ORIGINAL operation.
        with patch.object(f,'conclude_ci',side_effect=OSError('Controlled original pre-accounting prefix')):
            with self.assertRaisesRegex(OSError,'pre-accounting'):
                f.execute('CI',reviewed=proposal['approval'],authorized=True,accept_native=True)
        original_row=f.record();entry=deepcopy(original_row['execution'][-1]);result=entry['result']
        receipt=f.personal.state/'product-checks'/(digest(result['gate']['request'])+'.json')
        original_receipt=receipt.read_bytes();base=self.c.memory.inspect();run=self.c.record()
        variants=('charge','context','source','binding','policy','checks','stale','receipt_inflight',
            'receipt_digest','receipt_missing','receipt_empty','receipt_stale')
        for name in variants:
            row=deepcopy(original_row);candidate=row['execution'][-1];value=candidate['result']
            if name=='charge':candidate['reservation']['observation_before']-=1
            elif name=='context':candidate['reservation']['context']['task_epoch']+=1
            elif name=='source':candidate['view']['revision']='f'*40
            elif name=='binding':candidate['binding']='unapproved-credential'
            elif name=='policy':value['policy']='f'*64
            elif name=='checks':candidate['checks'][0]['origin']='github-app:999'
            elif name=='stale':value['observed_at']=self.now-301
            elif name.startswith('receipt_'):
                state=read_private(receipt)
                if name=='receipt_missing':receipt.unlink()
                else:
                    if name=='receipt_inflight':state['inflight']=True
                    elif name=='receipt_empty':state['observations']=0
                    elif name=='receipt_stale':state['last_observed']=self.now-301
                    else:state['last_digest']='f'*64
                    atomic(receipt,encode(state))
            row['gates'][-1]=deepcopy(value)
            f.save(row)
            try:
                with self.assertRaises((ADPError,OSError)) as refused:
                    f.execute('CI',reviewed=proposal['approval'],authorized=True,accept_native=True)
                rejections.append({'case':name,'predicate':str(refused.exception)})
                self.assertEqual(self.c.memory.inspect(),base)
                self.assertEqual(self.c.record(),run)
            finally:
                atomic(receipt,original_receipt);f.save(original_row)
        result=f.execute('CI',reviewed=proposal['approval'],authorized=True,accept_native=True)
        self.assertEqual((result['status'],result['qualified']),('PASS',True))
        state=self.c.memory.inspect();item=state['state']['progress_guard']['requirements'][identifier]
        self.assertEqual(item['counters'],before);self.assertIsNone(item['active'])
        self.assertEqual(item['last']['observation']['outcome'],'PASS')
        self.assertEqual(item['unresolved'],['prescribed-ci-qualified'])
        entry=f.record()['execution'][-1];charge=self.c.record()['observations'];workers=len(self.requests)
        # Actual interrupted caller prefix after accounting, before private COMPLETE.
        entry['phase']='SUBMITTED';f.save_execution(entry)
        replay=f.execute('CI',reviewed=entry['approval'],authorized=True,accept_native=True)
        self.assertEqual(replay,result);self.assertEqual(self.c.memory.inspect(),state)
        self.assertEqual(self.c.record()['observations'],charge);self.assertEqual(len(self.requests),workers)
        self.assertFalse(any(m=='PUT' for m,_,_ in self.http.effects))
        self.assertEqual(self.execute_product('CI',accept_native=True)['status'],'PASS')
        self.assertEqual(self.c.record()['observations'],4)
        fourth=f.record();exhausted=self.c.memory.observation()
        with self.assertRaisesRegex(ADPError,'observation allowance exhausted'):
            f.execution_preview('CI',accept_native=True)
        self.assertEqual(self.c.record()['observations'],4)
        self.assertEqual(f.record(),fourth)
        self.assertEqual(self.c.memory.observation(),exhausted)
        print('CI_STAGE_EVIDENCE',json.dumps({'counters':item['counters'],'charges':charge,'rejections':rejections,
            'gate':result,'reservation':entry['reservation'],'replay':'SAME_ORIGINAL_NO_CHARGE'},sort_keys=True),flush=True)

    def test_actual_pending_unknown_and_unqualified_pass_keep_ordinary_accounting(self):
        # Each independent disposable setup has the original unchanged Guard;
        # no counter reset is used to get around its threshold.
        for mode in ('pending','unknown','unqualified','required_empty'):
            fixture=CIStageTests('runTest');fixture.setUp()
            try:
                f=fixture.ready_ci(checks=() if mode=='required_empty' else ('unit',))
                if mode=='pending':fixture.http.conclusion=None
                if mode=='unknown':fixture.http.ci_sha='f'*40
                actual=f.conclude_ci
                native=fixture.http.request
                def external(method,path,body,**kwargs):
                    response=native(method,path,body,**kwargs)
                    if mode=='pending' and method=='GET' and path.partition('?')[0].endswith('/check-runs'):
                        payload=json.loads(response.body)
                        payload['check_runs'][0]['status']='in_progress'
                        return Response(response.status,json.dumps(payload).encode())
                    return response
                def conclude(entry,result):
                    if mode=='unqualified':
                        result['qualified']=False
                        f.retain_ci(entry,result)
                    actual(entry,result)
                with patch.object(f,'conclude_ci',conclude),patch.object(fixture.http,'request',external):
                    result=fixture.execute_product('CI',accept_native=True,confirm_no_checks=mode=='required_empty')
                item=fixture.c.memory.inspect()['state']['progress_guard']['requirements'][requirement_id(f.ci_specification.contract,f.ci_specification.gate)]
                self.assertEqual(item['counters']['stalls'],1);self.assertEqual(item['counters']['failures'],0)
                self.assertIsNone(item['active'])
                if mode=='pending':self.assertEqual(result['status'],'PENDING')
                if mode=='unknown':self.assertEqual(result['status'],'UNKNOWN')
                if mode=='required_empty':self.assertEqual(result['status'],'UNKNOWN')
                print('CI_NONNEUTRAL',json.dumps({'case':mode,'result':result,'counters':item['counters']},sort_keys=True),flush=True)
            finally:fixture.doCleanups()

    def test_actual_expired_ci_reservation_keeps_unsafe_accounting(self):
        f=self.ready_ci();actual=f.conclude_ci
        def overdue(entry,result):
            self.now=entry['view']['expires_at']+1
            actual(entry,result)
        with patch.object(f,'conclude_ci',overdue),self.assertRaises(ADPError):
            self.execute_product('CI',accept_native=True)
        item=self.c.memory.inspect()['state']['progress_guard']['requirements'][requirement_id(f.ci_specification.contract,f.ci_specification.gate)]
        self.assertEqual(item['mode'],'unsafe');self.assertIsNone(item['active'])
        self.assertEqual(item['last']['observation']['risk'],'containment')
        self.assertEqual(item['counters']['stalls'],1)

    def test_actual_ci_hazard_refuses_neutral_stage_without_clearing_stop(self):
        f=self.ready_ci();actual=f.conclude_ci
        def hazard(entry,result):
            atomic(f.service._hazard_path(),encode({'status':'IN_FLIGHT_OR_UNKNOWN','repository':f.target.node_id}))
            actual(entry,result)
        with patch.object(f,'conclude_ci',hazard),self.assertRaises(ADPError):
            self.execute_product('CI',accept_native=True)
        item=self.c.memory.inspect()['state']['progress_guard']['requirements'][requirement_id(f.ci_specification.contract,f.ci_specification.gate)]
        self.assertIsNotNone(item['active']);self.assertEqual(item['counters']['stalls'],0)
        self.assertTrue(f.service._hazard_path().exists())
        self.assertFalse(any(m=='PUT' for m,_,_ in self.http.effects))
