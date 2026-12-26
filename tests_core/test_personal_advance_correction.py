"""Actual finite continuation and original budgets; all remote/Worker results synthetic."""
from copy import deepcopy
from dataclasses import replace
import hashlib
import json
from pathlib import Path
import sys
from unittest.mock import patch

from adp.discovery_schema import digest
from adp.errors import ADPError
from adp.execution_types import WorkerResult
from adp.guard_types import Limits,Outcome,data
from adp.personal_product import PersonalProduct
from adp.personal_storage import INTENT
from adp.guard_schema import requirement_id
from adp.runtime_limits import capture_measurements,causal_details
from adp.schema import key
from test_personal_advance import AdvanceFixture


class CorrectionTests(AdvanceFixture):
    def correction(self, *, reject_product):
        if not reject_product:
            # The terminal-track scenario has one project task. Registering
            # one original alone does not exclude other live Issues in NEXT.
            inventory = self.transport.api.responses[self.prefix + '/issues?state=all&sort=created&direction=asc&per_page=100&page=1'].body
            inventory[:] = [issue for issue in inventory if issue['number'] == 1]
        choices=self.start((1,2,3) if reject_product else (1,))
        choices=replace(choices,operations=choices.operations+('CORRECT',))
        self.assertEqual((self.personal.plan['window']['code_reviewers'],self.personal.plan['window']['maximum_check_observations']),(4,4))
        grant=(self.personal.directory/INTENT).read_bytes()
        actual=self.dispatch;counts={};calls=[]
        ci_receipts=self.capture_ci()
        if not reject_product:self.http.conclusion='failure'
        def dispatch(request):
            observation=actual(request)
            purpose=json.loads(request.prompt.split('\n',1)[1])['purpose']
            counts[purpose]=counts.get(purpose,0)+1
            if purpose=='develop' and counts[purpose]==2:
                (Path(request.workspace)/'product').write_text('Actual synthetic correction of the admitted original\n')
                self.http.conclusion='success'
            if purpose=='product' and counts[purpose]==1 and reject_product:
                observation=replace(observation,result=WorkerResult(Outcome.FAIL,False,(),
                    'Controlled independent Product rejection: original acceptance needs correction'))
                self.observed[request.id]=observation
            return observation
        self.runtime.dispatch.side_effect=dispatch
        def invoke(selected):
            with capture_measurements() as captured:
                try:
                    result=self.advance(selected)
                except BaseException as error:
                    print('CORRECTION_REFUSAL',json.dumps({'type':type(error).__name__,
                        'reason':getattr(error,'reason',None),'predicate':str(error),
                        'causal':causal_details(error)},sort_keys=True),flush=True)
                    raise
                finally:
                    roots=[{name:row[name] for name in ('name','request_attempts','transport_calls',
                        'request_limit','requests_remaining','operation_allowance_seconds','operation_remaining_seconds','boundaries')}
                        for row in captured['rows']]
                    calls.append({'operations':roots,'dropped':captured['dropped'],'errors':captured['errors']})
                    run=self.c.record()
                    state=self.c.memory.inspect()
                    print('CORRECTION_STAGE_EVIDENCE',json.dumps({'rejected_product':reject_product,
                        'roles':counts,'phase':run['phase'] if run else None,'observations':run['observations'] if run else None,
                        'coordination':run['coordination'] if run else None,'roots':roots,
                        **({'product_dispatch':[{'request_id':r.id,'revision':r.revision,
                            'result':data(self.observed[r.id].result) if r.id in self.observed else None}
                            for r in self.requests if json.loads(r.prompt.split('\n',1)[1])['purpose']=='product']}
                            if reject_product else {}),
                        'guards':{identifier:{field:item[field] for field in ('sequence','mode','counters','limits','active')}
                            for identifier,item in state['state']['progress_guard']['requirements'].items()}},sort_keys=True),flush=True)
            return result
        if reject_product:
            execute = PersonalProduct.execute
            def stop_before_republication(owner, operation, **kwargs):
                result = execute(owner, operation, **kwargs)
                if operation == 'CORRECT' and result['status'] == 'CORRECTED_REQUIRES_NEW_PUBLICATION':
                    raise ADPError('Fixture interruption before republication')
                return result
            with patch.object(PersonalProduct, 'execute', stop_before_republication):
                with self.assertRaisesRegex(ADPError, 'Fixture interruption before republication'):
                    invoke(choices)
            from adp.cli import parser
            from adp.personal_cli import run
            self.assertNotEqual(self.c.revision(), self.all_pulls[0]['head']['sha'])
            workers, effects = deepcopy(self.c.workers.records()), deepcopy(self.http.effects)
            def command(verb, *options):
                args = parser().parse_args(['personal', verb, '--repo', str(self.a), '--remote', 'forge',
                    '--directory', str(self.personal.directory), *options])
                return run(args, transport=self.transport, ci_transport=self.c.ci_transport, runtime=self.runtime,
                    clock=lambda: self.now, publication_transport=self.http)
            proposed, code = command('status', '--for-operation', 'resume')
            self.assertEqual((code, proposed['status']), (0, 'PREVIEW'), proposed['blockers'])
            self.assertNotIn('retained_product', proposed['result'])
            resumed, code = command('resume', '--reviewed', proposed['approval'], '--authorize-execution')
            self.assertEqual((code, resumed['status']), (0, 'LOCAL_DRAFT_CODE_REVIEWED'), resumed['blockers'])
            self.assertEqual(resumed['controller']['next_step'], 'RECONCILE_ORIGINAL_RESULT')
            self.assertTrue(any(worker['projection'].startswith('PENDING') for worker in resumed['result']['workers']))
            self.assertEqual((self.c.workers.records(), self.http.effects), (workers, effects))
        reviewed=invoke(choices)
        self.assertEqual(reviewed['status'],'PRODUCT_REVIEWED',reviewed)
        workers=self.c.workers.records()
        self.assertEqual(len(workers),9 if reject_product else 8)
        self.assertTrue(all(w['phase']=='ACCOUNTED' for w in workers))
        self.assertEqual(counts,{'original':1,'develop':2,'candidate':2,'code':2,'product':2 if reject_product else 1})
        self.assertEqual(len({w['observation']['context_id'] for w in workers}),len(workers))
        product=PersonalProduct(self.c,transport=self.http)
        row=product.record();source=self.c.revision();previous=row['correction']['from']
        self.assertNotEqual(source,previous)
        self.assertEqual([p['revision'] for p in row['publications']],[previous,source])
        self.assertEqual(len(self.all_pulls),1);self.assertEqual(self.all_pulls[0]['head']['sha'],source)
        self.assertEqual(self.c.record()['observations'],3)
        self.assertEqual(row['gates'][-1]['status'],'PASS')
        self.assertEqual(row['gates'][-1]['gate']['request']['revision'],source)
        if not reject_product:self.assertEqual(row['gates'][0]['status'],'FAIL')
        else:
            product_requests=[r for r in self.requests
                if json.loads(r.prompt.split('\n',1)[1])['purpose']=='product']
            by_request={w['request']['id']:w for w in workers}
            print('CORRECTION_PRODUCT_BINDING',json.dumps({'dispatch_ids':[r.id for r in product_requests],
                'original_revision':previous,'corrected_revision':source,'final_review':row['review']},sort_keys=True),flush=True)
            self.assertEqual(len(product_requests),2)
            original_request,final_request=product_requests
            self.assertNotEqual(original_request.id,final_request.id)
            first,last=by_request[original_request.id],by_request[final_request.id]
            self.assertEqual((first['purpose'],last['purpose']),('product','product'))
            self.assertEqual((original_request.revision,first['request']['revision']),(previous,previous))
            self.assertEqual((final_request.revision,last['request']['revision']),(source,source))
            self.assertEqual(first['observation']['request_id'],original_request.id)
            self.assertEqual(last['observation']['request_id'],final_request.id)
            self.assertEqual(first['observation']['result']['outcome'],'FAIL')
            self.assertFalse(first['observation']['result']['approved'])
            self.assertEqual(first['observation']['result']['criteria'],[])
            self.assertEqual(last['observation']['result']['outcome'],'PASS')
            self.assertTrue(last['observation']['result']['approved'])
            self.assertEqual(last['observation']['result']['criteria'],['product'])
            self.assertEqual(row['review'],final_request.id)
        self.assertEqual(product.review_context()['prior_code_review']['request_id'],self.c.record()['code_review'])
        actions=self.c.memory.inspect()['state']['execution']['actions'].values()
        pushes=[a for a in actions if a['operation']=='PUSH' and a['task_key']==key(self.c.task_id)]
        self.assertEqual(len(pushes),2);self.assertTrue(all(a['status']=='OBSERVED' for a in pushes))
        self.assertEqual(next(a for a in pushes if a['revision']==source)['expected_target'],previous)
        self.assertTrue(self.all_pulls[0]['draft'])
        self.all_pulls[0]['draft']=False  # Separate controlled project actor, never engine PATCH.
        later=replace(choices,operations=('MERGE','COMPLETE','REPORT','NEXT'),stop_after='COMPLETE',
            delegate_merge=True,accept_envelope=True)
        merged=invoke(later)
        self.assertEqual(merged['status'],'AWAITING_ACCEPTANCE',merged)
        identity=next(iter(self.c.track.originals))
        self.assertFalse(self.c.track.completion_path(identity).exists())
        self.assertEqual(self.c.record()['observations'],4)
        ci_item=self.c.memory.inspect()['state']['progress_guard']['requirements'][requirement_id(product.ci_specification.contract,product.ci_specification.gate)]
        self.assertEqual((ci_item['counters']['failures'],ci_item['counters']['stalls']),(0,0) if reject_product else (1,1))
        self.assertEqual(len(ci_receipts),3)
        self.assertEqual((ci_receipts[-1]['result']['status'],ci_receipts[-1]['result']['qualified']),('PASS',True))
        self.assertEqual(ci_receipts[-1]['result']['gate']['request']['revision'],source)
        self.assertIsNone(ci_item['active'])
        self.assertEqual(len(self.requests),len(workers))
        later=replace(later,completion_reviewed=merged['result']['approval'],confirm_acceptance=True,
            stop_after='COMPLETE' if reject_product else 'NEXT')
        accepted=invoke(later)
        self.assertEqual(accepted['status'],'ACCEPTED_COMPLETION' if reject_product else 'COMPLETE',accepted)
        receipt=self.c.track.accepted(identity,transport=self.http,runtime=self.runtime)
        self.assertEqual(receipt['source'],source);self.assertEqual(len(receipt['workers']),len(workers))
        self.assertEqual(len(self.requests),len(workers))
        self.assertEqual((self.personal.directory/INTENT).read_bytes(),grant)
        self.assertEqual(len(self.all_pulls),1)
        self.assertEqual(sum(m=='PUT' for m,_,_ in self.http.effects),1)
        self.assertEqual(sum(m=='POST' and p.endswith('/pulls') for m,p,_ in self.http.effects),1)
        if not reject_product:self.assertEqual(len(self.all_comments),1)
        self.assertTrue(all(item['limits']==data(Limits()) for item in self.c.memory.inspect()['state']['progress_guard']['requirements'].values()))
        for call in calls:
            self.assertEqual((call['dropped'],call['errors']),(0,0))
            for root in call['operations']:
                self.assertLessEqual(root['request_limit'],128);self.assertLessEqual(root['operation_allowance_seconds'],150)
                self.assertGreaterEqual(root['requests_remaining'],0);self.assertGreater(root['operation_remaining_seconds'],0)
        print('CORRECTION_COMPLETE',json.dumps({'rejected_product':reject_product,'source':source,'previous':previous,
            'worker_count':len(workers),'roles':counts,'observations':self.c.record()['observations'],
            'grant_sha256':hashlib.sha256(grant).hexdigest(),'result':accepted['status'],'calls':calls},sort_keys=True),flush=True)

    def test_actual_post_pr_ci_failure_correction_through_merge_acceptance_report_and_terminal_track(self):
        self.correction(reject_product=False)

    def test_actual_independent_product_rejection_correction_through_final_review_merge_and_acceptance(self):
        self.correction(reject_product=True)
