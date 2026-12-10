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


if __name__ == '__main__':unittest.main()
