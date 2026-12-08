"""All existing purposes/owners; controlled prior receipts, native target absence.

No model process or live GitHub write. Prior results come from the established
dispatch fixture and are parsed from protected files by the real observer.
"""
from copy import deepcopy
from dataclasses import replace
import json
import unittest
from unittest.mock import patch

from adp.codex_runtime import CodexExecRuntime
from adp.discovery_schema import digest
from adp.errors import ADPError
from adp.execution_memory import invocation_lock
from adp.guard_types import data, Outcome
from adp.personal_product import PersonalProduct
from adp.personal_runner import PersonalCoordinator
from adp.personal_storage import PersonalBlocked, create_private
from adp.schema import encode, key
from adp.storage import atomic
from personal_product_fixtures import ProductFixture
import test_worker_observations as owning


class Interrupted(Exception):
    pass


class GeneralUnlaunchedTests(unittest.TestCase):
    def native_results(self, f):
        # Same controlled stopped-file fixture as test_worker_observations.
        dispatch = f.dispatch
        f.runtime.observe = CodexExecRuntime.observe.__get__(f.runtime)
        def stopped(request):
            observed = dispatch(request)
            create_private(f.runtime.directory)
            raw = {'host':f.runtime.host, 'request_digest':digest(request), 'status':'COMPLETED',
                'pid':987654321, 'start_time':None, 'context':observed.context_id,
                'result':data(observed.result), 'elapsed':1, 'samples':1, 'payload_bytes':100, 'stopped':True}
            f.runtime._save(request.id, raw)
            atomic(f.runtime.directory / (request.id + '.stop.json'), encode({'request_digest':digest(request),
                'pid':987654321, 'status':'EXITED', 'stopped':True, 'cli_exit':0}))
            return f.runtime.observe(request.id)
        f.runtime.dispatch.side_effect = stopped

    def ordinary(self):
        return owning.WorkerObservationTests.fixture(self)

    def product(self, outcome=Outcome.PASS):
        f = ProductFixture('runTest'); f.setUp(); self.addCleanup(f.doCleanups)
        f.choices = replace(f.choices, github_ci=False, seconds=3600)
        enroll, dispatch = f.enroll, f.dispatch
        def selected(request):
            observed = dispatch(request)
            if json.loads(request.prompt.split('\n',1)[1])['purpose'] == 'product':
                observed = replace(observed, result=replace(observed.result, outcome=outcome,
                    approved=outcome == Outcome.PASS, criteria=('product',) if outcome == Outcome.PASS else ()))
            return observed
        f.dispatch = selected
        def controlled(*args, **kwargs):
            enroll(*args, **kwargs); self.native_results(f)
        f.enroll = controlled
        f.product_ready(); f.create_pr()
        return f

    def refusal(self, f, purpose, invoke, *, occurrence=1):
        authorize = f.c.authorize_worker
        captured = {}
        seen = 0
        def changed(worker):
            nonlocal seen
            if worker['purpose'] == purpose: seen += 1
            if worker['purpose'] == purpose and seen == occurrence:
                self.assertFalse(captured)
                captured.update(worker=deepcopy(worker), state=f.c.memory.inspect(), run=deepcopy(f.c.record()),
                    prior={p.name:p.read_bytes() for p in f.c.workers.directory.glob('*.json') if p.stem != worker['request']['id']})
                self.assertEqual(worker['phase'], 'PREPARED')
                self.assertEqual(f.runtime.observe(worker['request']['id']).status, 'NOT_STARTED')
                self.assertIsNone(worker['observation'])
                self.assertFalse(f.runtime._path(worker['request']['id']).exists())
                f.transport.api.responses[f.prefix + '/issues/1'].body['body'] += ' New required acceptance.'
            return authorize(worker)
        with patch.object(f.c, 'authorize_worker', side_effect=changed), self.assertRaises(PersonalBlocked) as refused:
            invoke()
        self.assertEqual(refused.exception.reason, 'WORK_CONTRACT_CHANGED')
        worker = f.c.worker(captured['worker']['request']['id'])
        self.assertEqual(worker['phase'], 'RETIRED')
        self.assertEqual(worker['request'], captured['worker']['request'])
        self.assertEqual(worker['context'], captured['worker']['context'])
        self.assertEqual((worker['observation'], worker['result_source'], worker['result_admin']), (None,None,None))
        self.assertFalse(any(r.id == worker['request']['id'] for r in f.requests))
        self.assertFalse(f.runtime._path(worker['request']['id']).exists())
        self.assertFalse((f.runtime.directory / (worker['request']['id'] + '.stop.json')).exists())
        for name, content in captured['prior'].items():
            self.assertEqual((f.c.workers.directory / name).read_bytes(), content)
        state = f.c.memory.inspect()
        assignment = state['tasks'][key(f.c.task_id)]['assignments'][worker['assignment']['assignment_id']]
        self.assertEqual((assignment['status'], assignment['result']), ('incomplete',None))
        item = state['state']['progress_guard']['requirements'][worker['requirement']]
        old = captured['state']['state']['progress_guard']['requirements'][worker['requirement']]
        self.assertIsNone(item['active']); self.assertEqual(item['last']['observation']['outcome'], 'UNKNOWN')
        self.assertEqual(item['counters']['stalls'], old['counters']['stalls'] + 1)
        self.assertTrue(all(item['counters'][k] >= v for k,v in old['counters'].items()))
        self.assertEqual(item['seen_facts'], old['seen_facts'])
        self.assertEqual(state['state']['revision'], captured['state']['state']['revision'] + (2 if purpose == 'candidate' else 1))
        self.assertEqual(f.c.record()['actions'], captured['run']['actions'])
        for name in ('original_review','developer','candidate','code_review','revision','feedback','gates'):
            self.assertEqual(f.c.record()[name], captured['run'][name])
        return worker, captured

    def invoke_run(self, f, operation='run'):
        _, token = f.c.invocation(operation)
        return f.c.run(reviewed=token, authorized=True, operation=operation)

    def replan_cancel(self, f, *, operation='cancel'):
        count = len(f.requests)
        with self.assertRaises(PersonalBlocked) as exhausted:
            self.invoke_run(f)
        self.assertEqual(exhausted.exception.reason, 'CONTRACT_JUDGMENT_BUDGET_EXHAUSTED')
        result = self.invoke_run(f, operation)
        self.assertEqual(result['completion'], 'NOT_ACCEPTED')
        self.assertEqual(result['status'], 'CANCELLED' if operation == 'cancel' else 'SUPERSEDED')
        self.assertEqual(len(f.requests), count)

    def test_finite_direct_purpose_table_and_candidate_partial_owner(self):
        for purpose in ('original','develop','candidate','code'):
            with self.subTest(purpose=purpose):
                f = self.ordinary()
                worker, before = self.refusal(f, purpose, lambda:self.invoke_run(f))
                self.assertEqual(len(f.c.workers.records()), ('original','develop','candidate','code').index(purpose)+1)
                if purpose == 'candidate':
                    self.assertIsNotNone(before['run']['coordination'])
                    self.assertIsNone(f.c.record()['coordination'])
                    self.assertEqual(f.c.record()['phase'], 'INTERRUPTED')
                    self.assertTrue(any(a['operation']=='STAGE' and a['status']=='OBSERVED' for a in f.c.record()['actions'].values()))
                    self.assertFalse(any(a['operation']=='COMMIT' for a in f.c.record()['actions'].values()))
                    coordination = before['run']['coordination']
                    settled = f.c.memory.inspect()['state']['progress_guard']['requirements'][coordination['requirement']]
                    original = before['state']['state']['progress_guard']['requirements'][coordination['requirement']]
                    self.assertIsNone(settled['active'])
                    self.assertEqual(settled['last']['action'],coordination['action'])
                    self.assertEqual(settled['last']['context'],coordination['context'])
                    self.assertEqual(settled['last']['observation']['outcome'],'UNKNOWN')
                    self.assertEqual(settled['counters']['stalls'],original['counters']['stalls']+1)
                    # Reverting text cannot re-reserve the enclosing commit.
                    f.transport.api.responses[f.prefix+'/issues/1'].body['body'] = worker['context']['original']['body']
                    state, run = f.c.memory.inspect(), f.c.record()
                    with self.assertRaises(PersonalBlocked) as repeat: self.invoke_run(f)
                    self.assertEqual(repeat.exception.reason, 'INTERRUPTED_NONEXECUTION')
                    self.assertEqual((f.c.memory.inspect(), f.c.record()), (state, run))
                    f.transport.api.responses[f.prefix+'/issues/1'].body['body'] += ' New required acceptance.'
                self.replan_cancel(f, operation='supersede' if purpose == 'code' else 'cancel')

    def test_product_review_and_reassessment_have_no_review_result(self):
        for reassessment in (False, True):
            with self.subTest(reassessment=reassessment):
                f = self.product(Outcome.UNKNOWN)
                if reassessment:
                    p = f.product.execution_preview('REVIEW')
                    f.product.execute('REVIEW', reviewed=p['approval'], authorized=True)
                prior = f.product.record()['review']
                options = {'reassess_review':prior} if reassessment else {}
                proposal = f.product.execution_preview('REVIEW', **options)
                worker, _ = self.refusal(f, 'product', lambda:f.product.execute('REVIEW',
                    reviewed=proposal['approval'], authorized=True, **options))
                entry = f.product.record()['execution'][-1]
                self.assertEqual((entry['phase'], entry['result']['status']), ('INTERRUPTED','INTERRUPTED_NONEXECUTION'))
                self.assertEqual(entry['reservation'], f.product.review_binding(worker))
                self.assertNotIn('verdict', entry['result']); self.assertNotIn('receipt', entry['result'])
                self.assertEqual(f.product.record()['review'], prior)
                before = f.c.memory.inspect(); count = len(f.requests)
                f.now = f.personal.plan['window']['expires_at'] + 1
                with patch.object(f.c.workers,'fence',side_effect=AssertionError('Historical facts must not gate on other requests')):
                    repeated = f.product.execute('REVIEW', reviewed=proposal['approval'], authorized=True, **options)
                    if reassessment:
                        old = f.product.execute('REVIEW',reviewed=p['approval'],authorized=True)
                        self.assertEqual(old['observation']['verdict']['outcome'],'UNKNOWN')
                self.assertEqual(repeated['execution'], 'NOT_REPEATED')
                self.assertEqual(f.product.review_status()['status'], 'INTERRUPTED_NONEXECUTION')
                self.assertEqual((f.c.memory.inspect(),len(f.requests)), (before,count))
                retained = f.product.path.read_bytes(); broken = f.product.record()
                broken['execution'][-1]['reservation']['request_digest'] = 'f'*64
                f.product.path.write_bytes(encode(broken))
                with self.assertRaises(ADPError): PersonalProduct.retained_record(f.c)
                f.product.path.write_bytes(retained)
                f.now = 1000
                self.replan_cancel(f)

    def test_correct_owner_retains_feedback_and_publication_then_cold_cancel(self):
        f = self.product(Outcome.FAIL)
        p = f.product.execution_preview('REVIEW')
        f.product.execute('REVIEW', reviewed=p['approval'], authorized=True)
        prior = deepcopy(f.product.record()); effects = deepcopy(f.http.effects)
        publication = (f.personal.state/'publication.json').read_bytes()
        proposal = f.product.execution_preview('CORRECT')
        worker, _ = self.refusal(f, 'develop', lambda:f.product.execute('CORRECT',
            reviewed=proposal['approval'], authorized=True))
        row = f.product.record(); entry = row['execution'][-1]
        self.assertEqual((entry['phase'],entry['result']['operation']), ('INTERRUPTED','CORRECT'))
        self.assertEqual(row['correction']['feedback'], prior['execution'][-1]['result']['verdict'])
        self.assertEqual(row['correction']['approval'], proposal['approval'])
        self.assertTrue(row['publications']); self.assertEqual(row['gates'], prior['gates'])
        self.assertEqual((f.personal.state/'publication.json').read_bytes(), publication)
        self.assertEqual(f.http.effects, effects)
        retained = f.product.path.read_bytes()
        broken = deepcopy(row); broken['correction']['feedback'] = {'outcome':'FAIL','summary':'Foreign finding'}
        f.product.path.write_bytes(encode(broken))
        with self.assertRaises(ADPError): PersonalProduct.retained_record(f.c)
        f.product.path.write_bytes(retained)
        f.c = PersonalCoordinator(f.personal, f.transport, None, runtime=f.runtime, clock=lambda:f.now)
        self.replan_cancel(f)
        self.assertEqual(f.c.worker(worker['request']['id'])['phase'], 'RETIRED')

    def test_candidate_owner_restart_after_canonical_abandonment(self):
        f = self.ordinary(); save = f.c.save
        def interrupt(row, **kwargs):
            if row['phase'] == 'INTERRUPTED': raise Interrupted('Before Candidate owner projection')
            return save(row, **kwargs)
        with patch.object(f.c,'save',side_effect=interrupt), self.assertRaises(Interrupted):
            self.refusal(f,'candidate',lambda:self.invoke_run(f))
        before = f.c.memory.inspect()
        run = f.c.record(); path = f.c.path; retained = path.read_bytes()
        stage = 'stage:' + run['developer']
        for kind in ('missing-stage','commit-present','foreign-source'):
            broken = deepcopy(run)
            if kind == 'missing-stage': broken['actions'].pop(stage)
            elif kind == 'commit-present': broken['actions']['commit:'+run['developer']] = deepcopy(broken['actions'][stage])
            else: broken['revision'] = 'f'*40
            path.write_bytes(encode(broken))
            cold = PersonalCoordinator(f.personal,f.transport,None,runtime=f.runtime,clock=lambda:f.now)
            with invocation_lock(cold.memory.control,memory=cold.memory), self.assertRaises(ADPError): cold.workers.fence()
            self.assertEqual(cold.memory.inspect(),before)
            path.write_bytes(retained)
        f.c = PersonalCoordinator(f.personal, f.transport, None, runtime=f.runtime, clock=lambda:f.now)
        f.now = f.personal.plan['window']['expires_at'] + 1
        for _ in range(2):
            with invocation_lock(f.c.memory.control,memory=f.c.memory): f.c.workers.fence()
            self.assertEqual(f.c.memory.inspect(),before)
            self.assertEqual(f.c.record()['phase'],'INTERRUPTED')
            self.assertIsNone(f.c.record()['coordination'])
        f.now = 1000
        self.replan_cancel(f)

    def test_review_owner_restart_before_projection_on_base_coordinator(self):
        f = self.product(); proposal = f.product.execution_preview('REVIEW')
        save = PersonalProduct.save_record
        def interrupt(c,row):
            if row['execution'] and row['execution'][-1]['phase']=='INTERRUPTED':
                raise Interrupted('Before Product owner projection')
            return save(c,row)
        with patch.object(PersonalProduct,'save_record',side_effect=interrupt), self.assertRaises(Interrupted):
            self.refusal(f,'product',lambda:f.product.execute('REVIEW',reviewed=proposal['approval'],authorized=True))
        before = f.c.memory.inspect(); f.now = f.personal.plan['window']['expires_at']+1
        path = f.product.path; retained = path.read_bytes()
        row = f.product.record()
        for kind in ('pointer','history','binding'):
            broken = deepcopy(row)
            if kind == 'pointer': broken['review'] = f.c.record()['code_review']
            elif kind == 'history': broken['publications'].append({'revision':f.c.revision(),'action':'f'*64,'legacy':True})
            else: broken['execution'][-1]['reservation']['context_digest'] = 'f'*64
            path.write_bytes(encode(broken))
            cold = PersonalCoordinator(f.personal,f.transport,None,runtime=f.runtime,clock=lambda:f.now)
            with invocation_lock(cold.memory.control,memory=cold.memory), self.assertRaises(ADPError): cold.workers.fence()
            self.assertEqual(cold.memory.inspect(),before)
            self.assertEqual(path.read_bytes(),encode(broken))
            path.write_bytes(retained)
        f.c = PersonalCoordinator(f.personal,f.transport,None,runtime=f.runtime,clock=lambda:f.now)
        for _ in range(2):
            with invocation_lock(f.c.memory.control,memory=f.c.memory): f.c.workers.fence()
            self.assertEqual(f.c.memory.inspect(),before)
            self.assertEqual(PersonalProduct.retained_record(f.c)['execution'][-1]['phase'],'INTERRUPTED')
        f.now = 1000; self.replan_cancel(f)

    def test_expired_candidate_owner_abandons_once_without_renewal(self):
        f = self.ordinary(); save = f.c.save
        def interrupt(row, **kwargs):
            if row['coordination'] and row['coordination']['label'].startswith('commit:') and row['coordination']['observation'] is not None:
                raise Interrupted('Before original Candidate owner intent')
            return save(row, **kwargs)
        with patch.object(f.c,'save',side_effect=interrupt), self.assertRaises(Interrupted):
            self.refusal(f,'candidate',lambda:self.invoke_run(f))
        before = f.c.memory.inspect(); coordination = f.c.record()['coordination']
        f.now = f.personal.plan['window']['expires_at']+1
        f.c = PersonalCoordinator(f.personal,f.transport,None,runtime=f.runtime,clock=lambda:f.now)
        with invocation_lock(f.c.memory.control,memory=f.c.memory): f.c.workers.fence()
        after = f.c.memory.inspect()
        item = after['state']['progress_guard']['requirements'][coordination['requirement']]
        self.assertEqual((item['mode'],item['active'],item['last']['observation']['outcome']),('unsafe',None,'UNKNOWN'))
        self.assertEqual(after['state']['revision'],before['state']['revision']+1)
        self.assertEqual(f.c.record()['phase'],'INTERRUPTED')
        with invocation_lock(f.c.memory.control,memory=f.c.memory): f.c.workers.fence()
        self.assertEqual(f.c.memory.inspect(),after)

