"""R1/R2 production owners over disposable Git/M1/M2, no real model/effects."""
from copy import deepcopy
from contextlib import nullcontext
from pathlib import Path
import unittest
from unittest.mock import patch

from adp.errors import ADPError
from adp.execution_containment import admin_seal, source_seal
from adp.execution_memory import invocation_lock
from adp.git import git
from adp.personal_continuation import apply, preview
from adp.personal_runner import PersonalCoordinator
from adp.personal_storage import PersonalBlocked, load_state
from adp.schema import encode, key
from adp.storage import atomic, temporary_slot
import test_general_unlaunched as general


class UnlaunchedBoundaryTests(unittest.TestCase):
    ordinary = general.GeneralUnlaunchedTests.ordinary
    refusal = general.GeneralUnlaunchedTests.refusal
    invoke_run = general.GeneralUnlaunchedTests.invoke_run

    @staticmethod
    def envelope(worker):
        # A supported, exact M1 delivery claim, deliberately NOT a Codex verdict.
        return {'schema_version': 1, **worker['assignment'], 'result': {
            'outcome': 'PASS', 'summary': 'Controlled contradictory delivery',
            'evidence': ['runtime:controlled-conflict']}}

    def test_exact_delivery_blocks_retirement_and_cancellation(self):
        f = self.ordinary(); authorize = f.c.authorize_worker; held = {}
        def conflict(worker):
            held.update(worker=deepcopy(worker), state=f.c.memory.inspect())
            held['path'] = f.c.memory.deliver(self.envelope(worker))
            held['bytes'] = held['path'].read_bytes()
            f.transport.api.responses[f.prefix+'/issues/1'].body['body'] += ' Changed acceptance.'
            return authorize(worker)
        with patch.object(f.c, 'authorize_worker', side_effect=conflict), self.assertRaises(PersonalBlocked) as refused:
            self.invoke_run(f)
        self.assertEqual(refused.exception.reason, 'WORKER_DELIVERY_RECONCILIATION_REQUIRED')
        worker = f.c.worker(held['worker']['request']['id'])
        self.assertEqual(worker, held['worker'])
        state = f.c.memory.inspect()
        self.assertEqual(state['checkpoint'], held['state']['checkpoint'])
        self.assertEqual(state['tasks'], held['state']['tasks'])
        self.assertEqual(state['state'], held['state']['state'])
        self.assertEqual(held['path'].read_bytes(), held['bytes'])
        self.assertNotEqual(f.c.status()['workers'][0]['accounting'], 'SETTLED_NONEXECUTION')
        with self.assertRaises(ADPError): self.invoke_run(f, 'cancel')
        self.assertNotIn('disposition', f.c.record())
        self.assertFalse(f.requests)
        self.assertEqual(f.runtime.observe(worker['request']['id']).status, 'NOT_STARTED')
        self.assertEqual(held['path'].read_bytes(), held['bytes'])

    def test_exact_delivery_also_fences_retiring_restart_and_retained_settlement(self):
        f = self.ordinary(); save = f.c.workers.save
        def interrupt(worker):
            save(worker)
            if worker['phase'] == 'RETIRING': raise general.Interrupted('Retained original retirement intent')
        with patch.object(f.c.workers, 'save', side_effect=interrupt), self.assertRaises(general.Interrupted):
            self.refusal(f, 'original', lambda:self.invoke_run(f))
        worker = f.c.workers.records()[0]
        self.assertEqual(worker['phase'], 'RETIRING')
        path = f.c.memory.deliver(self.envelope(worker)); raw = path.read_bytes()
        before = f.c.memory.inspect()
        f.c = PersonalCoordinator(f.personal, f.transport, None, runtime=f.runtime, clock=lambda:f.now)
        with invocation_lock(f.c.memory.control, memory=f.c.memory), self.assertRaisesRegex(ADPError, 'delivery'):
            f.c.workers.fence()
        self.assertEqual(f.c.memory.inspect(), before)
        self.assertEqual(path.read_bytes(), raw)
        # Only the existing explicit discard disposes this controlled claim.
        f.c.memory.discard_inbox(worker['assignment']['assignment_id'], confirmed=True)
        with invocation_lock(f.c.memory.control, memory=f.c.memory): f.c.workers.fence()
        retired = f.c.workers.records()[0]
        self.assertEqual(retired['phase'], 'RETIRED')
        before = f.c.memory.inspect()
        # M1 ingress now correctly rejects terminal assignments. A retained
        # contradictory slot is injected solely to test the read/restart fence.
        with self.assertRaises(ADPError): f.c.memory.deliver(self.envelope(retired))
        atomic(path, raw, replace=False)
        f.c = PersonalCoordinator(f.personal, f.transport, None, runtime=f.runtime, clock=lambda:f.now)
        self.assertNotEqual(f.c.status()['workers'][0]['accounting'], 'SETTLED_NONEXECUTION')
        with self.assertRaisesRegex(ADPError, 'delivery'): f.c.workers.settled(retired)
        with invocation_lock(f.c.memory.control, memory=f.c.memory), self.assertRaisesRegex(ADPError, 'delivery'):
            f.c.workers.fence()
        with self.assertRaises(ADPError): self.invoke_run(f, 'cancel')
        self.assertEqual(f.c.memory.inspect()['checkpoint'], before['checkpoint'])
        self.assertEqual(path.read_bytes(), raw)
        self.assertFalse(f.requests)

    def test_unrelated_delivery_does_not_block_exact_retirement(self):
        f = self.ordinary(); authorize = f.c.authorize_worker; held = {}
        def unrelated(worker):
            f.c.memory.add_task('other', worker['request']['revision'])
            assignment = f.c.memory.assign('other', 'worker:other')
            held['path'] = f.c.memory.deliver({'schema_version':1, **assignment,
                'result':self.envelope(worker)['result']})
            held['bytes'] = held['path'].read_bytes()
            f.transport.api.responses[f.prefix+'/issues/1'].body['body'] += ' Changed acceptance.'
            return authorize(worker)
        with patch.object(f.c, 'authorize_worker', side_effect=unrelated), self.assertRaises(PersonalBlocked) as refused:
            self.invoke_run(f)
        self.assertEqual(refused.exception.reason, 'WORK_CONTRACT_CHANGED')
        worker = f.c.workers.records()[0]
        self.assertTrue(f.c.workers.settled(worker))
        self.assertEqual(worker['phase'], 'RETIRED')
        self.assertEqual(held['path'].read_bytes(), held['bytes'])
        self.assertFalse(f.requests)

    def test_exact_interrupted_slot_is_retained_before_canonical_retirement(self):
        f = self.ordinary(); authorize = f.c.authorize_worker; held = {}
        def interrupted_delivery(worker):
            held.update(worker=deepcopy(worker), state=f.c.memory.inspect())
            path = f.c.memory.inbox / (key(worker['assignment']['assignment_id'])+'.json')
            held['slot'] = temporary_slot(path)
            # Existing storage fixture: the exact bounded pre-hard-link scratch
            # bytes remain after a stopped writer. This is not a delivered result.
            held['slot'].write_bytes(encode(self.envelope(worker)))
            held['slot'].chmod(0o600)
            f.transport.api.responses[f.prefix+'/issues/1'].body['body'] += ' Changed acceptance.'
            return authorize(worker)
        with patch.object(f.c, 'authorize_worker', side_effect=interrupted_delivery), self.assertRaises(ADPError):
            self.invoke_run(f)
        after = f.c.memory.inspect()
        self.assertEqual(after['checkpoint'], held['state']['checkpoint'])
        self.assertEqual(after['tasks'], held['state']['tasks'])
        self.assertEqual(f.c.workers.records(_observation_only=True)[0], held['worker'])
        self.assertEqual(held['slot'].read_bytes(), encode(self.envelope(held['worker'])))
        self.assertEqual(after['health'], 'RECOVERY_REQUIRED')
        with self.assertRaises(PersonalBlocked) as refused:
            f.c.workers._undelivered(held['worker'])
        self.assertEqual(refused.exception.reason, 'WORKER_DELIVERY_RECONCILIATION_REQUIRED')
        self.assertEqual(held['slot'].read_bytes(), encode(self.envelope(held['worker'])))
        self.assertFalse(f.requests)

    def test_settled_candidate_explicit_continuation_then_cancel_preserves_partial_work(self):
        f = self.ordinary()
        candidate, captured = self.refusal(f, 'candidate', lambda:self.invoke_run(f))
        run = f.c.record(); before = f.c.memory.inspect()
        developer = f.c.worker(run['developer'])
        self.assertEqual(developer['result_source'], source_seal(f.personal.feature))
        self.assertNotEqual(developer['result_admin'], admin_seal(f.personal.feature))
        self.assertEqual(candidate['admin'], admin_seal(f.personal.feature))
        retained = {p:p.read_bytes() for p in (f.c.path, *f.c.workers.directory.glob('*.json'))}
        f.now = f.personal.plan['window']['expires_at']+1
        proposal = preview(f.c, seconds=300)
        self.assertEqual(proposal['status'], 'CONTINUATION_PROPOSED')
        self.assertEqual(f.c.memory.inspect(), before)
        self.assertEqual({p:p.read_bytes() for p in retained}, retained)
        with self.assertRaises(ADPError):
            apply(f.c, reviewed=proposal['approval'], authorized=False, seconds=300)
        granted = apply(f.c, reviewed=proposal['approval'], authorized=True, seconds=300)
        self.assertEqual(granted['status'], 'CONTINUATION_AUTHORIZED')
        renewed = f.c.memory.inspect()
        self.assertEqual(renewed['tasks'], before['tasks'])
        self.assertEqual(renewed['state']['progress_guard'], before['state']['progress_guard'])
        self.assertEqual(renewed['state']['assignment_sequence'], before['state']['assignment_sequence'])
        self.assertEqual({p:p.read_bytes() for p in retained}, retained)
        f.personal = load_state(f.personal.directory)
        f.c = PersonalCoordinator(f.personal, f.transport, None, runtime=f.runtime, clock=lambda:f.now)
        count = len(f.requests)
        result = self.invoke_run(f, 'cancel')
        self.assertEqual(result, {'status':'CANCELLED', 'completion':'NOT_ACCEPTED', 'execution':'STOPPED'})
        self.assertEqual(len(f.requests), count)
        self.assertFalse(any(r.id == candidate['request']['id'] for r in f.requests))
        self.assertEqual(f.c.record()['actions'], captured['run']['actions'])
        self.assertEqual(f.c.record()['developer'], run['developer'])
        self.assertEqual(f.c.worker(candidate['request']['id']), candidate)
        self.assertEqual(f.c.memory.inspect()['state']['progress_guard'], before['state']['progress_guard'])
        self.assertEqual(source_seal(f.personal.feature), developer['result_source'])
        self.assertEqual(admin_seal(f.personal.feature), candidate['admin'])

    def test_partial_candidate_continuation_rejects_source_index_and_settlement_drift(self):
        f = self.ordinary(); candidate, _ = self.refusal(f, 'candidate', lambda:self.invoke_run(f))
        f.now = f.personal.plan['window']['expires_at']+1
        run = f.c.record(); raw_run = f.c.path.read_bytes(); before = f.c.memory.inspect()
        path = f.personal.feature/'product'; raw_source = path.read_bytes()
        index = Path(git(f.personal.feature, 'rev-parse', '--git-path', 'index').decode().strip())
        if not index.is_absolute(): index = f.personal.feature/index
        raw_index = index.read_bytes()
        for kind in ('source','index','missing-stage','stage-receipt','settlement'):
            with self.subTest(kind=kind):
                broken = deepcopy(run)
                if kind == 'source': path.write_bytes(raw_source+b'Unexpected change\n')
                elif kind == 'index': git(f.personal.feature, 'reset', 'HEAD', '--', 'product')
                elif kind == 'missing-stage': broken['actions'].pop('stage:'+run['developer'])
                elif kind == 'stage-receipt': broken['actions']['stage:'+run['developer']]['observation']['reference'] = 'index:'+'f'*64
                else:
                    # Preserve the real settled Candidate but show an unrelated
                    # enclosing last observation to the existing current reader.
                    original = f.c.memory.observation
                    def unrelated(*args, **kwargs):
                        current = original(*args, **kwargs)
                        req = next(k for k,v in current['state']['progress_guard']['requirements'].items()
                            if v['last'] and v['last']['action']['hypothesis'] == 'personal:commit:'+run['developer'])
                        current['state']['progress_guard']['requirements'][req]['last']['observation']['evidence'] = ['unrelated']
                        return current
                f.c.path.write_bytes(encode(broken))
                try:
                    with patch.object(f.c.memory, 'observation', side_effect=unrelated) if kind == 'settlement' else nullcontext():
                        with self.assertRaises(ADPError): preview(f.c, seconds=300)
                finally:
                    path.write_bytes(raw_source); index.write_bytes(raw_index); f.c.path.write_bytes(raw_run)
                self.assertEqual(f.c.memory.inspect(), before)
        self.assertEqual(preview(f.c, seconds=300)['status'], 'CONTINUATION_PROPOSED')
        self.assertFalse(any(r.id == candidate['request']['id'] for r in f.requests))
