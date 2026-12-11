"""General job owners reuse the accepted physical-attempt contract.

Controlled participants exercise real M1/M2 admission, immutable delivery and
native containment. These are engineering fixtures, never live model reviews.
"""
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
import unittest

from adp.codex_runtime import CodexExecRuntime
from adp.discovery_schema import digest
from adp.errors import ADPError
from adp.execution_types import Role, RuntimeObservation, RuntimeStatus, WorkerResult
from adp.guard_types import DecisionKind, Outcome
from adp.schema import key
from execution_fixtures import ExecutionFixture, FixtureRuntime


class InterruptedRuntime(FixtureRuntime):
    def __init__(self, failures=1, *, unknown=False):
        super().__init__();self.failures=failures;self.unknown=unknown;self.bounds={}

    def dispatch(self, request, *, dispatch_clock=None):
        assert dispatch_clock is not None and dispatch_clock['kind']=='WORKER'
        self.bounds[request.id]=deepcopy(dispatch_clock)
        if self.failures:
            self.failures-=1;self.dispatch_count+=1;self.requests[request.id]=request
            observed=RuntimeObservation(request.id,self.host,RuntimeStatus.UNKNOWN if self.unknown else RuntimeStatus.TIMEOUT,
                None,None,'fixture:ordinary-interruption:'+request.id,0,digest(request),stopped=not self.unknown)
            self.observations[request.id]=observed
            return observed
        return super().dispatch(request,dispatch_clock=dispatch_clock)


class ParentInterrupted(BaseException):
    """Controlled parent loss after stopped evidence, never a live child."""


class GeneralAttemptTests(unittest.TestCase):
    def fixture(self, *, runtime=None, seconds=300, task_ms=None, paths=None):
        f=ExecutionFixture('runTest');f.setUp();self.addCleanup(f.doCleanups)
        f.admission=replace(f.admissions[0],seconds=seconds)
        if paths is not None:f.admission=replace(f.admission,allowed_paths=paths)
        f.generation=f.memory.observation()['state']['generation']
        if runtime is not None:f.runtime=f.authority.runtime=f.conductor.runtime=runtime
        f.conductor._admit(f.admission,f.readiness.observe(),f.generation)
        f.identifier=f.conductor._requirement(f.admission)
        if task_ms is not None:
            operands={'allowance_ms':task_ms}
            proof=f.authority.grant(purpose='task-clock/admit',subject=f.guard.clock_subject(f.admission.task_id,'admit',operands))
            f.guard.task_clock(f.admission.task_id,'admit',operands,proof)
        return f

    def execute(self,f,role):
        aid,job=f.conductor._job(f.admission,role,f.generation)
        return aid, f.conductor._worker(f.admission,aid,job,f.generation)[1]

    def cold_owner(self,f):
        from adp.conductor import Conductor
        from adp.guard import ProgressGuard
        from adp.memory import Memory
        previous=f.memory
        f.memory=Memory(previous.directory,previous.repository_id,ref=previous.ref,author=previous.author)
        f.guard=ProgressGuard(f.memory,authority=f.authority,clock=lambda:f.now)
        f.conductor=Conductor(f.memory,f.guard,f.readiness,f.runtime,f.authority,f.projects,clock=lambda:f.now)

    def late_runtime_fixture(self,outcome):
        runtime=InterruptedRuntime();dispatch=runtime.dispatch
        def late(request,**kwargs):
            observed=dispatch(request,**kwargs)
            if observed.status==RuntimeStatus.TIMEOUT:
                (Path(request.workspace)/'product.py').write_text('def answer():\n    return 42\n')
                observed=replace(observed,context_id='fixture:late-context:'+request.id,
                    result=WorkerResult(outcome,False,(),'Retained late operational payload'))
                runtime.observations[request.id]=observed
            return observed
        runtime.dispatch=late
        return self.fixture(runtime=runtime)

    def test_closed_unadmitted_seed_preserves_ordinal_and_original_predecessor(self):
        for predecessor in (False,True):
            with self.subTest(stopped_predecessor=predecessor):
                f=self.fixture(runtime=InterruptedRuntime(1 if predecessor else 0));original=None
                if predecessor:
                    aid,job=f.conductor._job(f.admission,Role.DEVELOPER,f.generation)
                    with self.assertRaisesRegex(ADPError,'operational interruption'):
                        f.conductor._worker(f.admission,aid,job,f.generation)
                    original=(aid,deepcopy(f.conductor._task(f.admission)['jobs'][aid]))
                before=deepcopy(f.guard._snapshot(f.admission.task_id,f.identifier)[2])
                purpose='successor' if predecessor else 'logical-stage'
                f.authority.denied.add(purpose)
                with self.assertRaisesRegex(ADPError,'exact-operation authority: '+purpose):
                    f.conductor._job(f.admission,Role.DEVELOPER,f.generation)
                jobs=f.conductor._task(f.admission)['jobs']
                cancelled_id,cancelled=next((aid,deepcopy(j)) for aid,j in jobs.items() if j['permit'] is None)
                self.assertEqual(cancelled['status'],'COMPLETE')
                self.assertIsNone(cancelled['result']);self.assertIsNone(cancelled['facts_checkpoint'])
                assigned=deepcopy(f.memory.observation()['tasks'][key(f.admission.task_id)]['assignments'][cancelled_id])
                self.assertEqual(assigned['status'],'incomplete');self.assertIsNone(assigned['result'])
                self.assertEqual(f.guard._snapshot(f.admission.task_id,f.identifier)[2],before)
                self.assertEqual(f.runtime.dispatch_count,int(predecessor))
                clock=deepcopy(f.memory.observation()['tasks'][key(f.admission.task_id)]['execution_clock'])
                f.authority.denied.remove(purpose)
                aid,job=f.conductor._job(f.admission,Role.DEVELOPER,f.generation)
                self.assertNotEqual(aid,cancelled_id)
                self.assertEqual(job['seed']['logical_step'],cancelled['seed']['logical_step'])
                self.assertEqual(job['seed']['predecessor'],original[1]['permit']['token'] if original else None)
                item=f.guard._snapshot(f.admission.task_id,f.identifier)[2]
                self.assertEqual(item['active']['lineage']['ordinal'],2 if predecessor else 1)
                self.assertEqual(len(item['resources']['roots']),1)
                f.conductor._worker(f.admission,aid,job,f.generation)
                current=f.conductor._task(f.admission)['jobs']
                self.assertEqual(current[cancelled_id],cancelled)
                if original:self.assertEqual(current[original[0]],original[1])
                self.assertEqual(f.memory.observation()['tasks'][key(f.admission.task_id)]['assignments'][cancelled_id],assigned)
                self.assertEqual(f.runtime.dispatch_count,2 if predecessor else 1)
                self.assertEqual(f.guard._snapshot(f.admission.task_id,f.identifier)[2]['counters'],before['counters'])
                now=f.memory.observation()['tasks'][key(f.admission.task_id)]['execution_clock']
                self.assertEqual(now['allowance_ms'],clock['allowance_ms'])
                self.assertEqual(now['open']['id'],clock['open']['id'])
                self.assertGreaterEqual(now['charged_ms'],clock['charged_ms'])

    def test_unresolved_worker_admission_reply_recovers_same_seed_and_physical_token(self):
        from unittest.mock import patch
        f=self.fixture();begin=f.guard.begin
        def lost(*args,**kwargs):
            begin(*args,**kwargs)
            raise OSError('Controlled original Guard admission reply loss')
        with patch.object(f.guard,'begin',side_effect=lost):
            with self.assertRaisesRegex(OSError,'original Guard admission reply loss'):
                f.conductor._job(f.admission,Role.DEVELOPER,f.generation)
        aid,unresolved=next(iter(f.conductor._task(f.admission)['jobs'].items()))
        original=deepcopy(f.guard._snapshot(f.admission.task_id,f.identifier)[2]['active'])
        self.assertIsNone(unresolved['permit']);self.assertEqual(unresolved['status'],'PREPARED')
        self.assertEqual(f.memory.observation()['tasks'][key(f.admission.task_id)]['assignments'][aid]['status'],'pending')
        self.assertEqual(f.runtime.dispatch_count,0)
        same,job=f.conductor._job(f.admission,Role.DEVELOPER,f.generation)
        self.assertEqual(same,aid);self.assertEqual(job['permit']['token'],original['id'])
        self.assertEqual(f.guard._snapshot(f.admission.task_id,f.identifier)[2]['active'],original)
        f.conductor._worker(f.admission,aid,job,f.generation)
        self.assertEqual(len(f.conductor._task(f.admission)['jobs']),1)
        self.assertEqual(f.runtime.dispatch_count,1)
        self.assertEqual(f.guard._snapshot(f.admission.task_id,f.identifier)[2]['last']['settlement']['lineage']['ordinal'],1)

    def test_cold_late_payload_bookkeeping_finishes_unknown_before_one_successor(self):
        from unittest.mock import patch
        for outcome in (Outcome.PASS,Outcome.FAIL):
            for gap in ('projection','accept'):
                with self.subTest(payload=outcome,gap=gap):
                    f=self.late_runtime_fixture(outcome)
                    aid,job=f.conductor._job(f.admission,Role.DEVELOPER,f.generation)
                    if gap=='projection':
                        change=f.conductor.journal.change;lost=[]
                        def committed(callback):
                            result=change(callback)
                            current=f.conductor._task(f.admission)['jobs'][aid]
                            if current.get('facts_checkpoint') is not None and current['result'] is not None and not lost:
                                lost.append(True)
                                raise ParentInterrupted('Controlled stopped fact projection reply loss')
                            return result
                        fault=patch.object(f.conductor.journal,'change',side_effect=committed)
                    else:fault=patch.object(f.memory,'accept',side_effect=ParentInterrupted('Controlled original failure acceptance loss'))
                    with fault:
                        with self.assertRaises(ParentInterrupted):f.conductor._worker(f.admission,aid,job,f.generation)
                    original=deepcopy(f.conductor._task(f.admission)['jobs'][aid])
                    facts=deepcopy(f.conductor._worker_facts(f.admission,original))
                    counters=deepcopy(f.guard._snapshot(f.admission.task_id,f.identifier)[2]['counters'])
                    self.assertEqual(original['status'],'OBSERVED')
                    self.assertEqual(original['result']['outcome'],outcome)
                    self.assertEqual((facts['stop'],facts['outcome'],facts['verdict']),('STOPPED','TIMEOUT',None))
                    self.assertEqual(f.runtime.dispatch_count,1)
                    self.cold_owner(f);before=f.memory.observation()
                    with self.assertRaisesRegex(ADPError,'Stale/foreign'):
                        f.conductor._worker(f.admission,aid,original,f.generation+1)
                    self.assertEqual(f.memory.observation(),before)
                    path=f.projects['one'].root/'product.py';owned=path.read_bytes()
                    denied={'settlement','dispatch-clock','logical-stage','successor','execution/dispatch'}
                    f.authority.denied.update(denied)
                    for repeat in range(2):
                        self.cold_owner(f)
                        current=f.conductor._task(f.admission)['jobs'][aid]
                        with self.assertRaisesRegex(ADPError,'operational interruption'):
                            f.conductor._worker(f.admission,aid,current,f.generation)
                        complete=f.conductor._task(f.admission)['jobs'][aid]
                        self.assertEqual(complete['status'],'COMPLETE')
                        for field in ('request_id','revision','host','context','result','receipt','permit','facts_checkpoint','request_digest','seed'):
                            self.assertEqual(complete[field],original[field])
                        self.assertEqual(f.conductor._worker_facts(f.admission,complete),facts)
                        assigned=f.memory.observation()['tasks'][key(f.admission.task_id)]['assignments'][aid]
                        self.assertEqual(assigned['status'],'accepted')
                        self.assertEqual(assigned['result']['outcome'],'UNKNOWN')
                        self.assertEqual(assigned['result']['evidence'],[original['receipt']])
                        self.assertEqual(f.guard._snapshot(f.admission.task_id,f.identifier)[2]['counters'],counters)
                        self.assertEqual(f.runtime.dispatch_count,1)
                        if repeat:self.assertEqual(f.memory.observation(),settled)
                        settled=deepcopy(f.memory.observation())
                    f.authority.denied.difference_update(denied)
                    path.write_text('operator-owned later source\n')
                    with self.assertRaisesRegex(ADPError,'Cached worker evidence differs'):
                        f.conductor._worker(f.admission,aid,complete,f.generation)
                    with self.assertRaisesRegex(ADPError,'output/source/admin changed'):
                        f.conductor._job(f.admission,Role.DEVELOPER,f.generation)
                    self.assertEqual(f.memory.observation(),settled)
                    self.assertEqual(path.read_text(),'operator-owned later source\n');path.write_bytes(owned)
                    second,finished=self.execute(f,Role.DEVELOPER)
                    self.assertNotEqual(second,aid)
                    self.assertEqual(finished['seed']['logical_step'],original['seed']['logical_step'])
                    self.assertEqual(finished['seed']['predecessor'],original['permit']['token'])
                    self.assertEqual(f.guard._snapshot(f.admission.task_id,f.identifier)[2]['last']['settlement']['lineage']['ordinal'],2)
                    self.assertEqual(f.conductor._task(f.admission)['jobs'][aid],complete)
                    self.assertEqual(f.runtime.dispatch_count,2)

    def test_cold_late_payload_delivery_conflicts_keep_original_slot_and_facts(self):
        from unittest.mock import patch
        from adp.schema import encode
        from adp.storage import atomic, temporary_slot
        for interrupted in (False,True):
            with self.subTest(interrupted_slot=interrupted):
                f=self.late_runtime_fixture(Outcome.PASS)
                aid,job=f.conductor._job(f.admission,Role.DEVELOPER,f.generation)
                with patch.object(f.conductor,'_finish_worker_failure',side_effect=ParentInterrupted()):
                    with self.assertRaises(ParentInterrupted):f.conductor._worker(f.admission,aid,job,f.generation)
                original=deepcopy(f.conductor._task(f.admission)['jobs'][aid])
                facts=deepcopy(f.conductor._worker_facts(f.admission,original))
                envelope=dict(schema_version=1,task_key=key(f.admission.task_id),assignment_id=aid,
                    generation=original['generation'],worker='worker:'+original['request_id'],source_revision=original['revision'],
                    result=dict(outcome='UNKNOWN',summary='Controlled conflicting immutable delivery',evidence=['fixture:conflict']))
                path=f.memory.inbox/(key(aid)+'.json')
                if interrupted:path=temporary_slot(path)
                atomic(path,encode(envelope),replace=False);raw=path.read_bytes()
                self.cold_owner(f);before=f.memory.observation()
                with self.assertRaises(ADPError):f.conductor._worker(f.admission,aid,original,f.generation)
                self.assertEqual(path.read_bytes(),raw)
                after=f.memory.observation();self.assertEqual(after,before)
                self.assertEqual(after['health'],'RECOVERY_REQUIRED' if interrupted else 'SYNCED')
                self.assertEqual(after['state']['execution']['tasks'][key(f.admission.task_id)]['jobs'][aid],original)
                self.assertEqual(f.conductor._worker_facts(f.admission,original),facts)
                self.assertEqual(f.runtime.dispatch_count,1)
                path.unlink()  # Remove only this disposable fixture's contradictory delivery.
                self.cold_owner(f)
                with self.assertRaisesRegex(ADPError,'operational interruption'):
                    f.conductor._worker(f.admission,aid,original,f.generation)
                self.assertEqual(f.conductor._task(f.admission)['jobs'][aid]['status'],'COMPLETE')
                self.assertEqual(f.runtime.dispatch_count,1)

    def test_genuine_native_cached_completion_still_requires_original_authentic_stop(self):
        import sys
        from unittest.mock import patch
        f=self.fixture();command=f.base/'controlled-completed-worker'
        payload=dict(outcome='PASS',approved=False,criteria=[],summary='Controlled completed Developer',forensic=None)
        command.write_text('#!'+sys.executable+'\nimport sys,json,os\nfrom pathlib import Path\n'
            "if '--version' in sys.argv:print('controlled-native');sys.exit(0)\n"
            "if '--help' in sys.argv:print('--json --output-schema --ephemeral --ignore-user-config --sandbox');sys.exit(0)\n"
            "sys.stdin.read();root=Path(sys.argv[sys.argv.index('-C')+1]);(root/'product.py').write_text('answer = 42\\n')\n"
            "print(json.dumps({'type':'thread.started','thread_id':'controlled:'+str(os.getpid())}),flush=True)\n"
            +'result='+repr(payload)+'\n'
            "print(json.dumps({'type':'item.completed','item':{'type':'agent_message','text':json.dumps(result)}}),flush=True)\n"
            "print(json.dumps({'type':'turn.completed'}),flush=True)\n")
        command.chmod(0o700)
        f.runtime=CodexExecRuntime(f.base/'native-completed-runtime',executable=str(command))
        f.authority.runtime=f.conductor.runtime=f.runtime
        aid,job=self.execute(f,Role.DEVELOPER)
        original=deepcopy(job);facts=deepcopy(f.conductor._worker_facts(f.admission,job))
        stop=f.runtime.directory/(job['request_id']+'.stop.json');quarantine=stop.with_name('retained-original-stop.json')
        stop.rename(quarantine)
        try:
            self.cold_owner(f);before=f.memory.observation()
            with patch.object(f.conductor,'_deliver',side_effect=AssertionError('A genuine cached judgment cannot become UNKNOWN')):
                with self.assertRaisesRegex(ADPError,'Cached Worker has no matching authentic stopped result'):
                    f.conductor._worker(f.admission,aid,job,f.generation)
            self.assertEqual(f.memory.observation(),before)
            self.assertEqual(f.conductor._task(f.admission)['jobs'][aid],original)
            self.assertEqual(f.conductor._worker_facts(f.admission,original),facts)
        finally:quarantine.rename(stop)
        self.cold_owner(f)
        before=f.memory.observation();f.conductor._worker(f.admission,aid,job,f.generation)
        self.assertEqual(f.memory.observation(),before)
        self.assertEqual(len(list(f.runtime.directory.glob('*.stop.json'))),1)

    def test_each_ordinary_role_has_one_successor_without_semantic_failure_or_refill(self):
        for role in (Role.RESEARCH,Role.DEVELOPER,Role.REVIEWER):
            with self.subTest(role=role):
                f=self.fixture(runtime=InterruptedRuntime())
                aid,job=f.conductor._job(f.admission,role,f.generation)
                before=deepcopy(f.guard._snapshot(f.admission.task_id,f.identifier)[2]['counters'])
                with self.assertRaisesRegex(ADPError,'operational interruption'):
                    f.conductor._worker(f.admission,aid,job,f.generation)
                first=deepcopy(f.conductor._task(f.admission)['jobs'][aid])
                facts=f.conductor._worker_facts(f.admission,first)
                self.assertEqual((facts['stop'],facts['outcome'],facts['verdict']),('STOPPED','TIMEOUT',None))
                self.assertEqual(f.guard._snapshot(f.admission.task_id,f.identifier)[2]['counters'],before)
                self.assertEqual(f.memory.observation()['tasks'][key(f.admission.task_id)]['assignments'][aid]['result']['outcome'],'UNKNOWN')
                second_aid,second=self.execute(f,role)
                self.assertNotEqual(second_aid,aid)
                self.assertEqual(second['seed']['logical_step'],first['seed']['logical_step'])
                self.assertEqual(second['seed']['predecessor'],first['permit']['token'])
                self.assertEqual(f.conductor._task(f.admission)['jobs'][aid],first)
                self.assertEqual(f.runtime.dispatch_count,2)
                self.assertEqual(f.guard._snapshot(f.admission.task_id,f.identifier)[2]['last']['settlement']['lineage']['ordinal'],2)
                self.assertEqual(f.memory.observation()['tasks'][key(f.admission.task_id)]['execution_clock']['allowance_ms'],300000)

    def test_unapproved_reviewer_pass_preserves_judgment_and_admits_real_correction(self):
        from adp.execution_memory import invocation_lock
        from adp.git import value
        class UnapprovedReview(FixtureRuntime):
            def dispatch(self, request, *, dispatch_clock=None):
                path = Path(request.workspace) / 'product.py'
                before = path.read_bytes()
                observed = super().dispatch(request, dispatch_clock=dispatch_clock)
                if request.role == Role.DEVELOPER and self.develop_count == 1:
                    # A real completed no-change Developer at the original SHA;
                    # the Reviewer still has no source approval to contribute.
                    path.write_bytes(before)
                if request.role == Role.REVIEWER:
                    observed = replace(observed, result=replace(observed.result,
                        outcome=Outcome.PASS, approved=False, criteria=(),
                        summary='Inspection completed without source approval'))
                    self.observations[request.id] = observed
                return observed
        f = self.fixture(runtime=UnapprovedReview())
        root = f.projects['one'].root
        with invocation_lock(f.memory.control):
            f.conductor._develop(f.admission, f.generation)
            self.assertEqual(f.conductor._task(f.admission)['revision'], f.initial)
            f.conductor._review(f.admission, f.generation)
            task = f.conductor._task(f.admission)
            self.assertEqual(task['stage'], 'DEVELOP'); self.assertEqual(task['revision'], f.initial)
            old_id, old = next((aid, deepcopy(job)) for aid, job in task['jobs'].items()
                if job['role'] == Role.REVIEWER)
            original_developer = next(job for job in task['jobs'].values() if job['role'] == Role.DEVELOPER)
            self.assertEqual((old['result']['outcome'], old['result']['approved']), (Outcome.PASS, False))
            self.assertEqual(f.conductor._worker_facts(f.admission, old)['outcome'], Outcome.PASS)
            assignment = f.memory.observation()['tasks'][key(f.admission.task_id)]['assignments'][old_id]
            self.assertEqual(assignment['result']['outcome'], Outcome.PASS)
            counters = deepcopy(f.guard._snapshot(f.admission.task_id, f.identifier)[2]['counters'])
            self.assertEqual(counters, dict(failures=0, corrections=0, explorations=0, reviews=0, stalls=1))
            self.assertEqual(f.runtime.dispatch_count, 2)
            product = root / 'product.py'; original_bytes = product.read_bytes()
            product.write_text('operator-owned bytes while correction is pending\n')
            before = f.memory.observation()
            with self.assertRaisesRegex(ADPError, 'Cached worker evidence differs'):
                f.conductor._develop(f.admission, f.generation)
            self.assertEqual(product.read_text(), 'operator-owned bytes while correction is pending\n')
            self.assertEqual(f.memory.observation(), before); self.assertEqual(f.runtime.dispatch_count, 2)
            product.write_bytes(original_bytes)  # Restore only this disposable test's controlled edit.
            f.conductor._develop(f.admission, f.generation)
            current = f.conductor._task(f.admission)
            developers = [job for job in current['jobs'].values() if job['role'] == Role.DEVELOPER]
            self.assertEqual(len(developers), 2)
            newest = next(job for job in developers if job['request_id'] != original_developer['request_id'])
            self.assertNotEqual(newest['seed']['logical_step'], original_developer['seed']['logical_step'])
            self.assertIsNone(newest['seed']['predecessor'])  # A genuine correction, not an infrastructure successor.
            self.assertEqual(current['jobs'][old_id], old)
            self.assertEqual(f.runtime.dispatch_count, 3); self.assertEqual(f.runtime.develop_count, 2)
            self.assertEqual(f.guard._snapshot(f.admission.task_id, f.identifier)[2]['counters'], counters)
            self.assertEqual(product.read_text(), 'def answer():\n    return 42\n')
            self.assertNotEqual(current['revision'], f.initial)
            self.assertEqual(value(root, 'rev-parse', 'HEAD'), current['revision'])

    def test_contradictory_native_claims_retain_authority_risk_without_product_failure(self):
        import json
        import sys
        for role in (Role.DEVELOPER, Role.REVIEWER):
            with self.subTest(role=role):
                f = self.fixture()
                payload = dict(outcome='PASS' if role == Role.DEVELOPER else 'ERROR',
                    approved=role == Role.DEVELOPER, criteria=[] if role == Role.DEVELOPER else ['criterion:answer'],
                    summary='Controlled contradictory claim', forensic=None)
                command = f.base / 'controlled-contradictory-worker'
                edit = "(root/'product.py').write_text(" + repr("def answer():\n    return 42\n") + ")\n" if role == Role.DEVELOPER else ''
                command.write_text('#!' + sys.executable + '\nimport sys,json,os\nfrom pathlib import Path\n'
                    "if '--version' in sys.argv:print('controlled-native');sys.exit(0)\n"
                    "if '--help' in sys.argv:print('--json --output-schema --ephemeral --ignore-user-config --sandbox');sys.exit(0)\n"
                    "sys.stdin.read()\nroot=Path(sys.argv[sys.argv.index('-C')+1])\n"
                    "print(json.dumps({'type':'thread.started','thread_id':'controlled:'+str(os.getpid())}),flush=True)\n"
                    + edit + 'result=' + repr(payload) + '\n'
                    "print(json.dumps({'type':'item.completed','item':{'type':'agent_message','text':json.dumps(result)}}),flush=True)\n"
                    "print(json.dumps({'type':'turn.completed'}),flush=True)\n")
                command.chmod(0o700)
                f.runtime = CodexExecRuntime(f.base / 'native-contradiction', executable=str(command))
                f.authority.runtime = f.conductor.runtime = f.runtime
                aid, job = f.conductor._job(f.admission, role, f.generation)
                with self.assertRaises(ADPError):
                    f.conductor._worker(f.admission, aid, job, f.generation)
                original = deepcopy(f.conductor._task(f.admission)['jobs'][aid])
                facts = f.conductor._worker_facts(f.admission, original)
                self.assertEqual((facts['stop'], facts['risk'], facts['verdict']), ('STOPPED', 'authority', None))
                self.assertEqual(facts['outcome'], payload['outcome'])
                self.assertEqual(f.guard.inspect(f.admission.task_id, f.identifier).kind, DecisionKind.STOP_UNSAFE)
                item = f.guard._snapshot(f.admission.task_id, f.identifier)[2]
                self.assertIsNone(item['approval']); self.assertIsNone(item['active'])
                self.assertEqual(set(item['counters'].values()), {0})
                actual = f.runtime.observe(job['request_id'])
                self.assertTrue(actual.stopped); self.assertEqual(actual.status, RuntimeStatus.COMPLETED)
                self.assertEqual(json.loads(json.dumps(actual.result.__dict__)), payload)
                before = f.memory.observation()
                with self.assertRaises(ADPError):f.conductor._job(f.admission, role, f.generation)
                self.assertEqual(f.memory.observation(), before)
                self.assertEqual(f.conductor._task(f.admission)['jobs'][aid], original)
                self.assertEqual(len(list(f.runtime.directory.glob('*.stop.json'))), 1)

    def test_unknown_ordinary_stop_keeps_original_attempt_and_never_redispatches(self):
        f=self.fixture(runtime=InterruptedRuntime(unknown=True))
        aid,job=f.conductor._job(f.admission,Role.DEVELOPER,f.generation)
        for _ in range(2):
            with self.assertRaises(ADPError):f.conductor._worker(f.admission,aid,job,f.generation)
            same,current=f.conductor._job(f.admission,Role.DEVELOPER,f.generation)
            self.assertEqual(same,aid);job=current
        self.assertEqual(f.runtime.dispatch_count,1)
        facts=f.conductor._worker_facts(f.admission,job)
        self.assertEqual((facts['dispatch'],facts['stop'],facts['outcome']),('UNKNOWN','UNKNOWN','UNKNOWN'))
        self.assertEqual(f.guard._snapshot(f.admission.task_id,f.identifier)[2]['active']['lineage']['ordinal'],1)

    def test_retained_late_pass_payload_is_not_autoaccepted_or_a_cache_dead_end(self):
        for role in (Role.DEVELOPER, Role.REVIEWER):
            for payload_outcome in (Outcome.PASS, Outcome.FAIL):
                with self.subTest(role=role, payload_outcome=payload_outcome):
                    runtime=InterruptedRuntime()
                    dispatch=runtime.dispatch
                    def late_payload(request,**kwargs):
                        actual=dispatch(request,**kwargs)
                        if actual.status==RuntimeStatus.TIMEOUT:
                            if request.role == Role.DEVELOPER:
                                (Path(request.workspace)/'product.py').write_text('def answer():\n    return 42\n')
                            actual=replace(actual,context_id='fixture:late-context:'+request.id,
                                result=WorkerResult(payload_outcome,False,(),'Retained late payload, not a normal completion'))
                            runtime.observations[request.id]=actual
                        return actual
                    runtime.dispatch=late_payload
                    f=self.fixture(runtime=runtime)
                    aid,job=f.conductor._job(f.admission,role,f.generation)
                    counters=deepcopy(f.guard._snapshot(f.admission.task_id,f.identifier)[2]['counters'])
                    with self.assertRaises(ADPError):f.conductor._worker(f.admission,aid,job,f.generation)
                    original=deepcopy(f.conductor._task(f.admission)['jobs'][aid])
                    self.assertEqual(original['result']['outcome'],payload_outcome)
                    facts=f.conductor._worker_facts(f.admission,original)
                    self.assertEqual((facts['outcome'],facts['verdict']),('TIMEOUT',None))
                    self.assertEqual(f.guard._snapshot(f.admission.task_id,f.identifier)[2]['counters'],counters)
                    second,finished=self.execute(f,role)
                    self.assertNotEqual(second,aid)
                    self.assertEqual(finished['seed']['logical_step'],original['seed']['logical_step'])
                    self.assertEqual(finished['seed']['predecessor'],original['permit']['token'])
                    self.assertEqual(f.guard._snapshot(f.admission.task_id,f.identifier)[2]['last']['settlement']['lineage']['ordinal'],2)
                    self.assertEqual(f.conductor._task(f.admission)['jobs'][aid],original)
                    self.assertEqual(runtime.dispatch_count,2)

    def test_three_admitted_attempts_return_operator_decision_without_fourth_execution(self):
        f=self.fixture(runtime=InterruptedRuntime(3))
        for ordinal in range(1,4):
            aid,job=f.conductor._job(f.admission,Role.DEVELOPER,f.generation)
            with self.assertRaises(ADPError):f.conductor._worker(f.admission,aid,job,f.generation)
            self.assertEqual(f.guard._snapshot(f.admission.task_id,f.identifier)[2]['last']['settlement']['lineage']['ordinal'],ordinal)
        self.assertEqual(f.guard.inspect(f.admission.task_id,f.identifier).kind,DecisionKind.OPERATOR_DECISION_REQUIRED)
        before=f.memory.observation()
        report=f.conductor.run((f.admission,),maximum_parallel=1,authorized=True)
        self.assertEqual(report['tasks'][f.admission.task_id]['status'],'BLOCKED')
        self.assertEqual(f.runtime.dispatch_count,3)
        self.assertEqual(len(f.conductor._task(f.admission)['jobs']),3)
        self.assertEqual(f.guard._snapshot(f.admission.task_id,f.identifier)[2]['counters'],
            before['state']['progress_guard']['requirements'][f.identifier]['counters'])

    def native_partial(self):
        f=self.fixture(seconds=1,task_ms=60000)
        command=f.base/'controlled-partial-developer'
        marker=f.base/'participant-first-run'
        command.write_text("#!/usr/bin/env python3\nimport sys,json,time,os\nfrom pathlib import Path\n"
            "if '--version' in sys.argv:print('controlled-native');sys.exit(0)\n"
            "if '--help' in sys.argv:print('--json --output-schema --ephemeral --ignore-user-config --sandbox');sys.exit(0)\n"
            "sys.stdin.read()\nroot=Path(sys.argv[sys.argv.index('-C')+1])\n"
            "print(json.dumps({'type':'thread.started','thread_id':'controlled:'+str(os.getpid())}),flush=True)\n"
            "marker=Path("+repr(str(marker))+")\n"
            "if not marker.exists():\n (root/'product.py').write_text('answer = 7\\n');marker.touch();time.sleep(20)\n"
            "(root/'product.py').write_text('def answer():\\n    return 42\\n')\n"
            "result={'outcome':'PASS','approved':False,'criteria':[],'summary':'Controlled native output','forensic':None}\n"
            "print(json.dumps({'type':'item.completed','item':{'type':'agent_message','text':json.dumps(result)}}),flush=True)\n"
            "print(json.dumps({'type':'turn.completed'}),flush=True)\n")
        command.chmod(0o700)
        f.runtime=CodexExecRuntime(f.base/'native-runtime',executable=str(command))
        f.authority.runtime=f.conductor.runtime=f.runtime
        return f

    def test_native_partial_developer_is_preserved_and_successor_reuses_authentic_stopped_output(self):
        f=self.native_partial()
        aid,job=f.conductor._job(f.admission,Role.DEVELOPER,f.generation)
        with self.assertRaises(ADPError):f.conductor._worker(f.admission,aid,job,f.generation)
        original=deepcopy(f.conductor._task(f.admission)['jobs'][aid])
        self.assertEqual((f.projects['one'].root/'product.py').read_text(),'answer = 7\n')
        self.assertIsNotNone(original['result_digest']);self.assertIsNone(original['result'])
        second,finished=self.execute(f,Role.DEVELOPER)
        self.assertEqual(finished['result']['outcome'],Outcome.PASS)
        self.assertEqual(finished['seed']['predecessor'],original['permit']['token'])
        self.assertEqual(f.conductor._task(f.admission)['jobs'][aid],original)
        self.assertEqual(len(list(f.runtime.directory.glob('*.stop.json'))),2)

    def test_user_change_after_native_partial_output_is_preserved_without_successor(self):
        f=self.native_partial()
        aid,job=f.conductor._job(f.admission,Role.DEVELOPER,f.generation)
        with self.assertRaises(ADPError):f.conductor._worker(f.admission,aid,job,f.generation)
        path=f.projects['one'].root/'product.py';path.write_text('operator_change = 99\n')
        before=f.memory.observation()
        with self.assertRaisesRegex(ADPError,'output/source/admin changed'):
            f.conductor._job(f.admission,Role.DEVELOPER,f.generation)
        self.assertEqual(f.memory.observation(),before)
        self.assertEqual(path.read_text(),'operator_change = 99\n')
        self.assertEqual(len(list(f.runtime.directory.glob('*.stop.json'))),1)

    def test_supported_deep_path_plan_uses_whole_document_bound_without_incidental_action_cap(self):
        from adp.schema import encode
        parents=tuple('module_%02d'%i for i in range(32))
        paths=tuple(p+'/'+('d'+'a'*52+'/')*3+'x'*55+'.py' for p in parents)
        self.assertTrue(all(len(p)==230 for p in paths))
        class DeclaredOutputs(FixtureRuntime):
            def dispatch(self,request,*,dispatch_clock=None):
                self.dispatch_count+=1;self.develop_count+=1;self.requests[request.id]=request
                for name in paths:
                    path=Path(request.workspace)/name;path.parent.mkdir(parents=True,exist_ok=True)
                    path.write_text('answer = 42\n')
                actual=RuntimeObservation(request.id,self.host,RuntimeStatus.COMPLETED,'fixture:context:'+request.id,
                    WorkerResult(Outcome.PASS,False,(),'Generated the declared module outputs'),
                    'fixture:deep-paths:'+request.id,0,digest(request),stopped=True)
                self.observations[request.id]=actual;return actual
        f=self.fixture(runtime=DeclaredOutputs(),paths=parents)
        f.conductor._develop(f.admission,f.generation)
        task=f.conductor._task(f.admission)
        self.assertEqual(task['stage'],'REVIEW')
        self.assertIsNone(task['review'])
        self.assertEqual(f.runtime.dispatch_count,1)
        actions=f.conductor.journal.inspect()['state']['execution']['actions']
        staged=next(a for a in actions.values() if a['operation']=='STAGE')
        self.assertEqual(tuple(staged['payload']['paths']),paths)
        self.assertGreater(len(encode(staged)),8192)
        self.assertEqual(staged['observation']['status'],'PRESENT')
        self.assertEqual(len([a for a in actions.values() if a['operation']=='COMMIT']),1)
