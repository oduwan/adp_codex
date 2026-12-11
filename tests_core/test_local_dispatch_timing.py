"""Local preparation precedes its watchdog; current dispatch authority still gates.

Both cases use the actual owners and disposable Git. Only the participants and
the deliberate final authority refusal are controlled; no stage is seeded done.
"""
from copy import deepcopy
import unittest
from unittest.mock import patch

from adp.errors import ADPError
from adp.execution_memory import invocation_lock
from adp.execution_ports import GitExecutionPort, LocalGitExecution
from adp.personal_runner import PersonalCoordinator
from adp.policy import PolicyProvider
from adp.policy_types import Effect, Operation, Request
from adp.schema import decode
import test_general_local_recovery as general
import test_personal_attempt_recovery as personal


class LocalDispatchTimingTests(unittest.TestCase):
    def test_general_preparation_precedes_clock_and_final_denial_keeps_nonlaunch(self):
        owner = general.GeneralLocalRecoveryTests('runTest')
        f = owner.fixture();self.addCleanup(owner.doCleanups)
        authorize, pin, run = f.c._authorize_policy, GitExecutionPort.__init__, LocalGitExecution.run
        policies, pins, launches, grants = [], [], [], []
        grant = f.authority.grant
        def active():return owner.item(f)['active']
        def policy(*args, **kwargs):
            item = active()
            if item['action']['actor'] == 'conductor:local-stage':
                policies.append((item['id'], deepcopy(item['dispatch_clock'])))
                if sum(token == item['id'] for token,_ in policies) == 1:
                    self.assertIsNone(item['dispatch_clock'])
                    self.assertEqual(item['preparation_clock']['kind'], 'PREPARATION')
                else:self.assertEqual(item['dispatch_clock']['kind'], 'LOCAL')
            return authorize(*args, **kwargs)
        def pinned(port, *args, **kwargs):
            item = active()
            if item is not None and item['action']['actor'] == 'conductor:local-stage':
                pins.append((item['id'], deepcopy(item['dispatch_clock'])))
                self.assertIsNone(item['dispatch_clock'])
            return pin(port, *args, **kwargs)
        def machine(*, purpose, subject, context=None):
            if purpose == 'execution/effect':
                self.assertEqual(active()['dispatch_clock']['kind'], 'LOCAL')
                grants.append(active()['id'])
                if len(grants) == 1:return None
            return grant(purpose=purpose, subject=subject, context=context)
        def native(execution, argv, environment, packet, limit):
            if execution.bound['kind'] == 'LOCAL':
                self.assertEqual(active()['dispatch_clock'], execution.bound)
                operation = decode(packet)['action']['operation']
                result = run(execution, argv, environment, packet, limit)
                records = execution.stopped()
                self.assertEqual(len(records), 1)
                self.assertTrue(records[0]['stop']['capture']['cli_started'])
                launches.append(operation)
                return result
            return run(execution, argv, environment, packet, limit)
        with invocation_lock(f.memory.control), patch.object(f.c, '_authorize_policy', side_effect=policy), \
                patch.object(GitExecutionPort, '__init__', pinned), patch.object(f.authority, 'grant', side_effect=machine), \
                patch.object(LocalGitExecution, 'run', native):
            with self.assertRaisesRegex(ADPError, 'exact-operation authority: execution/effect'):owner.stage(f)
            first = deepcopy(owner.action(f));facts = deepcopy(owner.facts(f, first))
            self.assertEqual((facts['dispatch'],facts['stop'],facts['effect'],facts['verdict']),
                ('NOT_DISPATCHED','NOT_STARTED','NONE',None))
            self.assertEqual(launches, [])
            self.assertEqual(owner.stage(f).status, 'PRESENT')
            self.assertEqual(f.c._action(f.admission, f.job,
                Request(Operation.COMMIT, summary=f.admission.summary), f.generation).status, 'PRESENT')
        self.assertEqual(launches, [Operation.STAGE,Operation.COMMIT])
        self.assertEqual(len(grants), 3)
        self.assertEqual(len(pins), 3)
        self.assertEqual([clock is None for _,clock in policies], [True,False] * 3)
        actions = f.c.journal.inspect()['state']['execution']['actions']
        self.assertIn(first, actions.values())
        successor = next(a for a in actions.values() if a.get('local',{}).get('predecessor') == first['local']['permit']['token'])
        self.assertEqual(successor['operation'], Operation.STAGE)
        self.assertEqual(owner.facts(f, first), facts)
        self.assertEqual(f.runtime.dispatch_count, 1)
        self.assertEqual(owner.item(f)['counters']['failures'], 0)

    def test_personal_preparation_precedes_clock_and_final_m3_refusal_keeps_developer(self):
        f = personal.PersonalAttemptRecoveryTests('runTest');f.setUp();self.addCleanup(f.doCleanups)
        c = f.c
        provider, pin, decide, run = PersonalCoordinator.provider, GitExecutionPort.__init__, PolicyProvider.decide, LocalGitExecution.run
        preparations, pins, denied, final, launches = [], [], [], [], []
        def coordination():
            row = c.record();entry = row['coordination'] if row is not None else None
            return entry if entry is not None and entry['label'].startswith(('stage:','commit:')) else None
        def active(entry):return c.guard._snapshot(c.task_id, entry['requirement'])[2]['active']
        def material(coordinator, root, permit, request, **kwargs):
            if coordinator is c and request.operation in (Operation.STAGE,Operation.COMMIT):
                entry = coordination();item = active(entry)
                self.assertIsNone(item['dispatch_clock'])
                self.assertEqual(item['preparation_clock']['kind'], 'PREPARATION')
                preparations.append(item['id'])
            return provider(coordinator, root, permit, request, **kwargs)
        def pinned(port, *args, **kwargs):
            entry = coordination()
            if entry is not None:
                self.assertIsNone(active(entry)['dispatch_clock'])
                pins.append(entry['permit']['token'])
            return pin(port, *args, **kwargs)
        def current(instance, plan, authorization=None):
            if (getattr(instance.safety, 'guard', None) is c.guard
                    and plan.request.operation in (Operation.STAGE,Operation.COMMIT)):
                entry = coordination();self.assertEqual(active(entry)['dispatch_clock']['kind'], 'LOCAL')
                final.append(entry['permit']['token'])
                if not denied:
                    denied.append(entry['permit']['token'])
                    result = decide(instance, plan, None)  # Actual pure M3 refusal: missing exact current authorization.
                    self.assertNotEqual(result.effect, Effect.ALLOW)
                    return result
            return decide(instance, plan, authorization)
        def native(execution, argv, environment, packet, limit):
            if execution.bound['kind'] == 'LOCAL':
                entry = coordination();self.assertEqual(active(entry)['dispatch_clock'], execution.bound)
                result = run(execution, argv, environment, packet, limit)
                records = execution.stopped()
                self.assertEqual(len(records), 1)
                self.assertTrue(records[0]['stop']['capture']['cli_started'])
                launches.append(decode(packet)['action']['operation'])
                return result
            return run(execution, argv, environment, packet, limit)
        with patch.object(PersonalCoordinator, 'provider', material), patch.object(GitExecutionPort, '__init__', pinned), \
                patch.object(PolicyProvider, 'decide', current), patch.object(LocalGitExecution, 'run', native):
            with self.assertRaisesRegex(ADPError, 'Fresh exact-operation M3 authorization'):f.run_personal()
            before = {r['request']['id']:r for r in c.workers.records()}
            self.assertEqual(launches, [])
            self.assertEqual(f.run_personal()['status'], 'LOCAL_DRAFT_CODE_REVIEWED')
        self.assertEqual(launches, [Operation.STAGE,Operation.COMMIT])
        self.assertEqual(len(preparations), 3)
        self.assertEqual(pins, preparations)
        self.assertEqual(final, preparations)
        after = {r['request']['id']:r for r in c.workers.records()}
        self.assertTrue(all(after[k] == v for k,v in before.items()))
        self.assertEqual(sum(r['purpose'] == 'develop' for r in after.values()), 1)
        stages = [a for a in c.record()['actions'].values() if a['operation'] == Operation.STAGE]
        first = next(a for a in stages if a['local_attempt'] == denied[0])
        facts = first['settlement']['facts']
        self.assertEqual((facts['dispatch'],facts['stop'],facts['effect'],facts['verdict']),
            ('NOT_DISPATCHED','NOT_STARTED','ABSENT',None))
        self.assertEqual(len(stages), 2)
        self.assertEqual(next(a for a in stages if a is not first)['local_predecessor'], first['local_attempt'])


    def test_personal_unbound_preparation_failure_settles_before_one_finite_successor(self):
        from adp.runtime_limits import attempt_remaining, BudgetRefusal
        from adp.schema import key
        for reply_gap in (False,True):
            with self.subTest(allocation_reply_lost=reply_gap):
                f = personal.PersonalAttemptRecoveryTests('runTest');f.setUp();self.addCleanup(f.doCleanups)
                c = f.c;provider, begin = c.provider, c.guard.begin;failed = []
                def remember(permit):
                    coord = deepcopy(c.record()['coordination'])
                    item = c.guard._snapshot(c.task_id,coord['requirement'])[2]
                    self.assertIsNone(item['active']['dispatch_clock'])
                    self.assertNotIn('local_execution',coord)
                    self.assertIsNone(c.local_action(coord['label'])[1])
                    failed.append((coord,deepcopy(item['active']['preparation_clock']),permit.token))
                def unavailable(root,permit,request,**kwargs):
                    if not reply_gap and request.operation == Operation.STAGE and not failed:
                        remember(permit)
                        raise OSError('Controlled original unbound stage interruption')
                    return provider(root,permit,request,**kwargs)
                def allocated(*args,**kwargs):
                    permit = begin(*args,**kwargs)
                    proposal = args[2] if len(args)>2 else kwargs['proposal']
                    if reply_gap and proposal.hypothesis.startswith('personal:stage:') and not failed:
                        remember(permit)
                        self.assertIsNone(failed[0][0]['permit'])
                        raise OSError('Controlled original unbound stage interruption')
                    return permit
                with patch.object(c,'provider',side_effect=unavailable),patch.object(c.guard,'begin',side_effect=allocated):
                    with self.assertRaisesRegex(OSError,'original unbound stage interruption'):f.run_personal()
                original, preparation, original_token = failed[0]
                self.assertEqual(original['permit'] is None,reply_gap)
                retained = {r['request']['id']:r for r in c.workers.records()}
                allowance = c.memory.observation()['tasks'][key(c.task_id)]['execution_clock']['allowance_ms']
                original_directory = c.personal.state/'local-actions'/original_token
                self.assertFalse(original_directory.exists())
                native, launches, ordinals = LocalGitExecution.run, [], []
                seconds_left = c.seconds_left
                narrowed_seconds = original['action']['seconds']-1
                self.assertGreater(narrowed_seconds,0)
                def expired_original(bound):
                    if bound == preparation:
                        raise BudgetRefusal('PREPARATION_TIME_EXHAUSTED','Controlled original PREPARATION expiry')
                    return attempt_remaining(bound)
                def actual(execution,argv,environment,packet,limit):
                    result = native(execution,argv,environment,packet,limit)
                    if execution.bound['kind'] == 'LOCAL':
                        operation = decode(packet)['action']['operation'];launches.append(operation)
                        if operation == Operation.STAGE:
                            coord = c.record()['coordination']
                            active = c.guard._snapshot(c.task_id,coord['requirement'])[2]['active']
                            ordinals.append(active['lineage']['ordinal'])
                            self.assertEqual(coord['action']['seconds'],narrowed_seconds)
                        self.assertTrue(execution.stopped()[0]['stop']['capture']['cli_started'])
                    return result
                # Expire only the original finite preparation and narrow the
                # successor's allowed duration. All new native clocks use the
                # real monotonic domain; no timestamp or charge is rewritten.
                with patch('adp.runtime_limits.attempt_remaining',side_effect=expired_original), \
                        patch.object(c,'seconds_left',side_effect=lambda:min(seconds_left(),narrowed_seconds)), \
                        patch.object(LocalGitExecution,'run',actual):
                    self.assertEqual(f.run_personal()['status'],'LOCAL_DRAFT_CODE_REVIEWED')
                after = {r['request']['id']:r for r in c.workers.records()}
                self.assertTrue(all(after[k] == row for k,row in retained.items()))
                self.assertEqual(sum(row['purpose']=='develop' for row in after.values()),1)
                self.assertEqual(len(after),4)
                self.assertEqual(launches,[Operation.STAGE,Operation.COMMIT]);self.assertEqual(ordinals,[2])
                self.assertFalse(original_directory.exists())
                stages = [a for a in c.record()['actions'].values() if a['operation']==Operation.STAGE]
                self.assertEqual(len(stages),2)
                first = next(a for a in stages if a['local_attempt']==original_token)
                self.assertTrue(first['pre_effect']);self.assertIsNone(first['native']['clock'])
                facts = first['settlement']['facts']
                self.assertEqual((facts['dispatch'],facts['stop'],facts['effect'],facts['verdict']),
                    ('NOT_DISPATCHED','NOT_STARTED','NONE',None))
                self.assertIsNone(facts['result'])
                second = next(a for a in stages if a['local_attempt']!=first['local_attempt'])
                self.assertEqual(second['local_predecessor'],first['local_attempt'])
                task = c.memory.observation()['tasks'][key(c.task_id)]
                self.assertEqual(task['execution_clock']['allowance_ms'],allowance)
                self.assertEqual(task['assignments'][retained[c.record()['developer']]['assignment']['assignment_id']]['status'],'accepted')

    def test_personal_missing_submitted_native_owner_never_becomes_unbound_nonlaunch(self):
        f = personal.PersonalAttemptRecoveryTests('runTest');f.setUp();self.addCleanup(f.doCleanups)
        c = f.c;submit = GitExecutionPort.submit;missing = []
        native, launches = LocalGitExecution.run, []
        def actual(execution,argv,environment,packet,limit):
            result = native(execution,argv,environment,packet,limit)
            if execution.bound['kind']=='LOCAL':
                self.assertTrue(execution.stopped()[0]['stop']['capture']['cli_started'])
                launches.append(decode(packet)['action']['operation'])
            return result
        def reply_lost(port,action,*args,**kwargs):
            result = submit(port,action,*args,**kwargs)
            if action['operation']==Operation.STAGE and port.execution is not None and not missing:
                original = port.execution.directory
                quarantine = original.with_name(original.name+'-retained-original')
                self.assertEqual(len(port.execution.stopped()),1)
                original.rename(quarantine);missing.append((original,quarantine))
                raise OSError('Controlled original submitted native owner unavailable')
            return result
        with patch.object(LocalGitExecution,'run',actual):
            with patch.object(GitExecutionPort,'submit',reply_lost):
                with self.assertRaises(ADPError):f.run_personal()
            original, quarantine = missing[0]
            try:
                row = deepcopy(c.record());coord = row['coordination']
                self.assertIn('local_execution',coord)
                active = c.guard._snapshot(c.task_id,coord['requirement'])[2]['active']
                self.assertEqual(active['dispatch_clock']['kind'],'LOCAL')
                workers = c.workers.records();before_launches = list(launches)
                with self.assertRaisesRegex(ADPError,'Retain the protected original local execution directory'):f.run_personal()
                self.assertEqual(c.record(),row);self.assertEqual(c.workers.records(),workers)
                self.assertEqual(launches,before_launches)
                self.assertFalse(any(a.get('pre_effect') for a in c.record()['actions'].values()))
                self.assertEqual(launches,[Operation.STAGE])
            finally:
                quarantine.rename(original)  # Restore only this disposable authentic owner.
            self.assertEqual(f.run_personal()['status'],'LOCAL_DRAFT_CODE_REVIEWED')
        self.assertEqual(launches,[Operation.STAGE,Operation.COMMIT])
        self.assertEqual(sum(w['purpose']=='develop' for w in c.workers.records()),1)
        self.assertEqual(sum(a['operation']==Operation.STAGE for a in c.record()['actions'].values()),1)


    def test_two_unbound_predecessors_remain_immutable_before_third_stage(self):
        from adp.schema import key
        f = personal.PersonalAttemptRecoveryTests('runTest');f.setUp();self.addCleanup(f.doCleanups)
        c = f.c;provider = c.provider;interrupted, snapshots = [], {}
        def unavailable(root,permit,request,**kwargs):
            if request.operation == Operation.STAGE and len(interrupted)<2:
                coord = c.record()['coordination']
                active = c.guard._snapshot(c.task_id,coord['requirement'])[2]['active']
                self.assertIsNone(active['dispatch_clock']);self.assertNotIn('local_execution',coord)
                interrupted.append(permit.token)
                raise OSError('Controlled sequential original preparation interruption')
            return provider(root,permit,request,**kwargs)
        original_workers = None;clock_before = None;last_usage = 0
        with patch.object(c,'provider',side_effect=unavailable):
            for ordinal in (1,2):
                with self.assertRaisesRegex(OSError,'sequential original preparation interruption'):f.run_personal()
                workers = {w['request']['id']:w for w in c.workers.records()}
                if original_workers is None:
                    original_workers = workers
                    clock_before = deepcopy(c.memory.observation()['tasks'][key(c.task_id)]['execution_clock'])
                else:self.assertEqual(workers,original_workers)
                coordination = deepcopy(c.record()['coordination'])
                with invocation_lock(c.memory.control,memory=c.memory):c.reconcile_local()
                stages = {a['local_attempt']:a for a in c.record()['actions'].values() if a['operation']==Operation.STAGE}
                for token,original in snapshots.items():
                    self.assertIn(token,stages,'A later unbound failure overwrote an immutable predecessor')
                    self.assertEqual(stages[token],original)
                self.assertEqual(len(stages),ordinal)
                token = interrupted[-1];action = stages[token]
                self.assertTrue(action['pre_effect']);self.assertIsNone(action['native']['clock'])
                self.assertFalse((c.personal.state/'local-actions'/token).exists())
                facts = action['settlement']['facts']
                self.assertEqual((facts['dispatch'],facts['stop'],facts['effect'],facts['verdict']),
                    ('NOT_DISPATCHED','NOT_STARTED','NONE',None))
                self.assertEqual(facts['predecessor'],None if ordinal==1 else interrupted[0])
                snapshots[token] = deepcopy(action)
                item = c.guard._snapshot(c.task_id,coordination['requirement'])[2]
                self.assertIsNone(item['active']);self.assertIsNone(c.record()['coordination'])
                self.assertEqual(item['last']['settlement']['lineage']['ordinal'],ordinal)
                self.assertEqual(set(item['counters'].values()),{0})
                clock = c.memory.observation()['tasks'][key(c.task_id)]['execution_clock']
                self.assertEqual(clock['allowance_ms'],clock_before['allowance_ms'])
                self.assertEqual(clock['open']['id'],clock_before['open']['id'])
                self.assertGreaterEqual(clock['charged_ms'],clock_before['charged_ms'])
                self.assertGreaterEqual(clock['open']['observed_ms'],last_usage)
                last_usage = clock['open']['observed_ms']
            native, launches, ordinals = LocalGitExecution.run, [], []
            def actual(execution,argv,environment,packet,limit):
                result = native(execution,argv,environment,packet,limit)
                if execution.bound['kind']=='LOCAL':
                    operation = decode(packet)['action']['operation'];launches.append(operation)
                    self.assertTrue(execution.stopped()[0]['stop']['capture']['cli_started'])
                    if operation==Operation.STAGE:
                        coord = c.record()['coordination']
                        item = c.guard._snapshot(c.task_id,coord['requirement'])[2]
                        ordinals.append(item['active']['lineage']['ordinal'])
                return result
            with patch.object(LocalGitExecution,'run',actual):
                self.assertEqual(f.run_personal()['status'],'LOCAL_DRAFT_CODE_REVIEWED')
        self.assertEqual(launches,[Operation.STAGE,Operation.COMMIT]);self.assertEqual(ordinals,[3])
        after = {w['request']['id']:w for w in c.workers.records()}
        self.assertTrue(all(after[token]==worker for token,worker in original_workers.items()))
        self.assertEqual(len(after),4);self.assertEqual(sum(w['purpose']=='develop' for w in after.values()),1)
        stages = {a['local_attempt']:a for a in c.record()['actions'].values() if a['operation']==Operation.STAGE}
        self.assertEqual(len(stages),3)
        for token,original in snapshots.items():self.assertEqual(stages[token],original)
        third = next(a for token,a in stages.items() if token not in snapshots)
        self.assertEqual(third['local_predecessor'],interrupted[-1])
        clock = c.memory.observation()['tasks'][key(c.task_id)]['execution_clock']
        self.assertEqual(clock['allowance_ms'],clock_before['allowance_ms'])
        self.assertGreaterEqual(clock['charged_ms'],clock_before['charged_ms'])


if __name__ == '__main__':unittest.main()
