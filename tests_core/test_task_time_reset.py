"""Explicit H2 reset through local production CLI, never a live pilot reset."""
from copy import deepcopy
from unittest.mock import Mock, patch
import unittest

from adp.cli import parser
from adp.codex_runtime import CodexExecRuntime
from adp.errors import ADPError
from adp.execution_memory import invocation_lock
from adp.execution_ports import UnconfirmedValidation
from adp.memory import Memory
from adp.network_git import GitHubCAS, GitHubTarget
from adp.personal_cli import run
from adp.personal_publication import PersonalPublication
from adp.schema import key
import test_personal_clock_wait as clocks
import test_publication_clock as publication


def command(f, verb, *extra, family='codex'):
    root = f.f if isinstance(f, clocks.PersonalClockWaitTests) else f
    args = parser().parse_args([family, verb, *(['--personal'] if family == 'codex' else []),
        '--repo', str(root.a), '--remote', 'forge', '--directory', str(root.directory), *extra])
    return run(args, runtime=getattr(f, 'runtime', None), clock=lambda: root.now)


class TaskTimeResetTests(unittest.TestCase):
    def setUp(self):
        self.f = clocks.PersonalClockWaitTests('runTest')
        self.f.setUp(); self.addCleanup(self.f.doCleanups)
        self.enterContext(patch('adp.personal_cli.discovery_token', side_effect=AssertionError('Local reset needs no GitHub credential')))
        self.dispatch = self.enterContext(patch.object(CodexExecRuntime, 'dispatch', side_effect=AssertionError('Reset grants no Worker')))

    def preview(self):
        result, code = command(self.f, 'task-time-preview')
        self.assertEqual((code, result['status'], result['mode']), (0, 'TASK_TIME_RESET_PROPOSED', 'READ_ONLY'), result)
        return result['approval']

    def reset(self, token, *extra):
        return command(self.f, 'reset-task-time', '--reviewed', token, '--authorize-memory-write', *extra)

    def test_partial_reset_preserves_history_and_waits_until_actual_admission(self):
        f = self.f; original = deepcopy(f.c.memory.observation()); intent = deepcopy(f.personal.intent)
        token = self.preview()
        self.assertEqual(f.c.memory.observation(), original)  # Preview is observational.
        denied, code = command(f, 'reset-task-time', '--reviewed', token)
        self.assertEqual((code, denied['status']), (4, 'BLOCKED'), denied)
        self.assertEqual(f.c.memory.observation(), original)
        result, code = self.reset(token)
        self.assertEqual((code, result['status'], result['mode']), (0, 'TASK_TIME_RESET', 'MUTATING'), result)
        f.reopen(); after = f.c.memory.observation(); clock = f.clock(); receipt = result['result']
        self.assertEqual(clock['allowance_ms'], f.personal.admission_plan['execution_semantics']['task_ms'])
        self.assertEqual(clock['charged_ms'], 0); self.assertIsNone(clock['open'])
        self.assertIsNone(clock['waiting']); self.assertIsNone(clock['last'])
        self.assertEqual(receipt['timer'], 'STOPPED'); self.assertEqual(receipt['execution'], 'NOT_AUTHORIZED')
        self.assertEqual(receipt['remaining_ms'], clock['allowance_ms'])
        self.assertEqual(clock['reset'], dict(decision=token.split(':', 1)[1], checkpoint=receipt['before_checkpoint']))
        old_state, old_tasks = f.c.memory._read_ref(receipt['before_checkpoint'])
        self.assertEqual(old_tasks[key(f.c.task_id)]['execution_clock'], receipt['before'])
        self.assertEqual(receipt['before']['charged_ms'], 12000)
        self.assertEqual(f.c.memory._read_ref(original['checkpoint'])[1], original['tasks'])
        self.assertEqual({k:v for k,v in original['tasks'][key(f.c.task_id)].items() if k != 'execution_clock'},
            {k:v for k,v in after['tasks'][key(f.c.task_id)].items() if k != 'execution_clock'})
        self.assertEqual({k:v for k,v in old_state.items() if k != 'revision'},
            {k:v for k,v in after['state'].items() if k != 'revision'})
        self.assertEqual(f.personal.intent, intent)
        stale, code = self.reset(token)
        self.assertEqual((code, stale['status']), (4, 'BLOCKED'), stale)
        self.assertEqual(f.clock(), clock)
        f.at += 100000; f.f.now += 100000; f.reopen()
        self.assertEqual(f.clock(), clock)  # Stopped timer does not spend operator waiting.
        with invocation_lock(f.c.memory.control, memory=f.c.memory):
            f.c.open_task_clock(); active = deepcopy(f.clock())
            f.at += 2.5; f.c.close_task_clock()
        f.reopen(); spent = deepcopy(f.clock())
        self.assertEqual(spent['charged_ms'], 2500)
        self.assertNotEqual(active['open']['id'], receipt['before']['last']['id'])
        stale, code = self.reset(token)
        self.assertEqual((code, stale['status']), (4, 'BLOCKED'), stale)
        self.assertEqual(f.clock(), spent)
        self.dispatch.assert_not_called()

    def test_exhausted_stopped_clock_resets_after_consent_expiry(self):
        f = self.f; f.at += 601
        with invocation_lock(f.c.memory.control, memory=f.c.memory):f.c.close_task_clock()
        f.reopen(); before = deepcopy(f.c.memory.observation()); old = deepcopy(f.clock())
        self.assertIsNone(old['open']); self.assertGreater(old['charged_ms'], old['allowance_ms'])
        consent = deepcopy(f.personal.grant); intent = deepcopy(f.personal.intent)
        f.f.now += 100000
        token = self.preview()
        self.assertEqual(f.c.memory.observation(), before)
        result, code = self.reset(token)
        self.assertEqual((code, result['status']), (0, 'TASK_TIME_RESET'), result)
        f.reopen(); after = f.c.memory.observation(); reset = deepcopy(f.clock())
        self.assertEqual(result['result']['before'], old)
        self.assertEqual(result['result']['before_checkpoint'], before['checkpoint'])
        self.assertEqual(f.c.memory._read_ref(before['checkpoint'])[1], before['tasks'])
        self.assertEqual(reset['allowance_ms'], f.personal.admission_plan['execution_semantics']['task_ms'])
        self.assertEqual(reset['charged_ms'], 0); self.assertIsNone(reset['open'])
        self.assertEqual({k:v for k,v in before['tasks'][key(f.c.task_id)].items() if k != 'execution_clock'},
            {k:v for k,v in after['tasks'][key(f.c.task_id)].items() if k != 'execution_clock'})
        self.assertEqual({k:v for k,v in before['state'].items() if k != 'revision'},
            {k:v for k,v in after['state'].items() if k != 'revision'})
        self.assertEqual(f.personal.grant, consent); self.assertEqual(f.personal.intent, intent)
        f.at += 100000; f.f.now += 100000; f.reopen()
        self.assertEqual(f.clock(), reset)
        self.dispatch.assert_not_called()

    def test_stale_checkpoint_and_wrong_issue_refuse_without_refill(self):
        f = self.f; token = self.preview()
        bad, code = self.reset(token, '--issue', '2')
        self.assertEqual((code, bad['status']), (4, 'BLOCKED'), bad)
        with invocation_lock(f.c.memory.control, memory=f.c.memory):f.c.close_task_clock()
        before = deepcopy(f.clock())
        bad, code = self.reset(token)
        self.assertEqual((code, bad['status']), (4, 'BLOCKED'), bad)
        self.assertEqual(f.clock(), before)

    def test_wrong_owner_refuses_without_refill(self):
        f = self.f; token = self.preview(); clock = deepcopy(f.clock())
        f.c.memory.handoff()
        result, code = self.reset(token)
        self.assertEqual((code, result['status']), (4, 'BLOCKED'), result)
        self.assertEqual(f.clock(), clock)

    def test_pending_decision_is_invalidated_and_expired_consent_is_not_renewed(self):
        f = self.f; old = f.propose(); consent = deepcopy(f.personal.grant)
        f.f.now += 100000
        result, code = self.reset(self.preview())
        self.assertEqual((code, result['status']), (0, 'TASK_TIME_RESET'), result)
        f.reopen(); clock = deepcopy(f.clock())
        self.assertIsNone(clock['waiting']); self.assertEqual(f.personal.grant, consent)
        denied, code = f.answer(old)
        self.assertEqual((code, denied['status']), (4, 'BLOCKED'), denied)
        self.assertEqual(f.clock(), clock)
        self.dispatch.assert_not_called()

    def test_unknown_assignment_refuses_reset(self):
        f = self.f; token = self.preview(); before = deepcopy(f.clock())
        f.c.memory.assign(f.c.task_id, 'worker:' + 'f' * 64)
        result, code = self.reset(token)
        self.assertEqual((code, result['status']), (4, 'BLOCKED'), result)
        self.assertEqual(f.clock(), before)

    def test_unknown_transport_stop_refuses_even_an_unchanged_checkpoint(self):
        f = self.f; token = self.preview(); before = deepcopy(f.clock())
        p = f.personal.plan
        target = GitHubTarget(f.personal.repository_id, p['repository']['node_id'],
            p['repository']['database_id'], *p['repository']['name'].split('/'), p['feature']['branch'])
        transport = Mock(spec=('bind_repository', 'request'))
        transport.request.side_effect = UnconfirmedValidation('fixture:unknown', str(f.f.directory))
        service = GitHubCAS(target, transport); service.bind_control(f.c.memory.control)
        with self.assertRaises(ADPError):service.request('GET', target.api + '/git/commits/' + 'a' * 40)
        marker = service._hazard_path(); retained = marker.read_bytes()
        result, code = self.reset(token)
        self.assertEqual((code, result['status']), (4, 'BLOCKED'), result)
        self.assertEqual(f.clock(), before); self.assertEqual(marker.read_bytes(), retained)
        transport.request.assert_called_once()

    def test_interrupted_reset_uses_only_original_pending_checkpoint_recovery(self):
        f = self.f; token = self.preview(); finish = Memory._finish
        def interrupted(memory, pending, *args, **kwargs):
            _, tasks = memory._read_ref(pending['candidate'])
            if tasks[key(f.c.task_id)]['execution_clock'].get('reset'):
                raise OSError('Controlled original reset before CAS')
            return finish(memory, pending, *args, **kwargs)
        with patch.object(Memory, '_finish', interrupted):result, code = self.reset(token)
        self.assertEqual((code, result['status']), (4, 'BLOCKED'), result)
        observed = f.c.memory.inspect()
        self.assertEqual(observed['health'], 'RECOVERY_REQUIRED')
        f.c.memory.recover(expected_checkpoint=observed['checkpoint'])
        f.reopen(); self.assertEqual(f.clock()['charged_ms'], 0)
        after = deepcopy(f.clock())
        result, code = self.reset(token)
        self.assertEqual((code, result['status']), (4, 'BLOCKED'), result)
        self.assertEqual(f.clock(), after)

    def test_applied_reset_lost_reply_cannot_replay_after_actual_work(self):
        f = self.f; token = self.preview(); finish = Memory._finish; lost = []
        def reply_loss(memory, pending, *args, **kwargs):
            result = finish(memory, pending, *args, **kwargs)
            _, tasks = memory._read_ref(pending['candidate'])
            if tasks[key(f.c.task_id)]['execution_clock'].get('reset') and not lost:
                lost.append(pending['candidate']); raise OSError('Controlled reset response loss')
            return result
        with patch.object(Memory, '_finish', reply_loss):result, code = self.reset(token)
        self.assertEqual((code, result['status']), (4, 'BLOCKED'), result)
        self.assertEqual(len(lost), 1); f.reopen()
        self.assertEqual(f.clock()['charged_ms'], 0)
        with invocation_lock(f.c.memory.control, memory=f.c.memory):
            f.c.open_task_clock(); f.at += 3; f.c.close_task_clock()
        spent = deepcopy(f.clock())
        result, code = self.reset(token)
        self.assertEqual((code, result['status']), (4, 'BLOCKED'), result)
        self.assertEqual(f.clock(), spent)

    def test_both_cli_families_require_the_same_reset_request(self):
        f = self.f
        preview, code = command(f, 'task-time-preview', family='personal')
        self.assertEqual((code, preview['status']), (0, 'TASK_TIME_RESET_PROPOSED'), preview)
        reset, code = command(f, 'reset-task-time', '--reviewed', preview['approval'],
            '--authorize-memory-write', family='personal')
        self.assertEqual((code, reset['status']), (0, 'TASK_TIME_RESET'), reset)
        self.assertTrue(preview['controller']['proposal'])
        self.assertNotIn(preview['approval'], str(preview['controller']))
        self.assertEqual(reset['result']['after']['reset']['checkpoint'], reset['result']['before_checkpoint'])
        self.assertEqual(reset['result']['after']['charged_ms'], 0)
        self.assertEqual(reset['result']['timer'], 'STOPPED')
        self.assertEqual(reset['controller']['invocation']['status'], 'RETURNED')
        self.assertGreaterEqual(reset['controller']['invocation']['elapsed_monotonic_seconds'], 0)


class RetainedPilotResetTests(unittest.TestCase):
    def test_prepared_settled_attempt_reviewed_workers_and_exhausted_open_clock(self):
        f = publication.PublicationClockTests('runTest'); f.setUp(); self.addCleanup(f.doCleanups)
        pub = f.ready(); approval = pub.preview()['approval']; proof = PersonalPublication.attempt_proof
        def predispatch(p, purpose, subject, payload):
            if purpose == 'dispatch-clock':raise ADPError('Controlled original pre-dispatch failure')
            return proof(p, purpose, subject, payload)
        with patch.object(PersonalPublication, 'attempt_proof', predispatch):result, code = f.invoke(approval)
        self.assertEqual((code, result['status']), (4, 'BLOCKED'), result)
        # A genuinely active reservation must refuse, rather than reset around it.
        denied, code = command(f, 'task-time-preview')
        self.assertEqual((code, denied['status']), (4, 'BLOCKED'), denied)
        settled, code = f.invoke(approval, reconcile=True)
        self.assertEqual((code, settled['status']), (4, 'NETWORK_ATTEMPT_STOPPED'), settled)
        self.assertEqual(tuple(settled['result']['facts'][n] for n in ('dispatch','stop','effect','outcome')),
            ('NOT_DISPATCHED','NOT_STARTED','NONE','NOTRUN'))
        f.reopen(); workers = deepcopy(f.c.workers.records()); journal = deepcopy(f.c.record())
        self.assertEqual(len(workers), 4); self.assertTrue(all(w['phase'] == 'ACCOUNTED' for w in workers))
        source = f.c.revision(); from adp.git import value
        tree = value(f.personal.feature, 'rev-parse', 'HEAD^{tree}')
        import time
        at = [time.monotonic() + 1]
        with patch('time.monotonic', side_effect=lambda: at[0]):
            with invocation_lock(f.c.memory.control, memory=f.c.memory):f.c.open_task_clock()
            clock = f.clock()
            at[0] = (clock['open']['started_ms'] + clock['allowance_ms'] - clock['charged_ms'] + 1000) / 1000
            f.now += 100000  # Both execution and original publication consent expire.
            before = f.c.memory.observation(); task = before['tasks'][key(f.c.task_id)]
            action = before['state']['execution']['actions'][pub.record()['action_id']]
            self.assertEqual(action['status'], 'PREPARED')
            rid = pub.record()['requirement']; guard = before['state']['progress_guard']['requirements'][rid]
            self.assertIsNone(guard['active']); self.assertEqual(guard['mode'], 'normal')
            self.assertEqual(guard['last']['settlement']['lineage']['ordinal'], 1)
            with patch.object(f.http, 'request', side_effect=AssertionError('Reset must not use HTTP')) as http, \
                    patch.object(CodexExecRuntime, 'dispatch', side_effect=AssertionError('Retain completed Workers')) as dispatch:
                preview, code = command(f, 'task-time-preview')
                self.assertEqual((code, preview['status']), (0, 'TASK_TIME_RESET_PROPOSED'), preview)
                result, code = command(f, 'reset-task-time', '--reviewed', preview['approval'], '--authorize-memory-write')
                self.assertEqual((code, result['status']), (0, 'TASK_TIME_RESET'), result)
            http.assert_not_called(); dispatch.assert_not_called(); f.reopen()
            after = f.c.memory.observation(); reset = f.clock()
            self.assertEqual(reset['allowance_ms'], f.personal.admission_plan['execution_semantics']['task_ms'])
            self.assertEqual(reset['charged_ms'], 0); self.assertIsNone(reset['open'])
            self.assertGreater(result['result']['before']['charged_ms'], reset['allowance_ms'])
            self.assertEqual({k:v for k,v in task.items() if k != 'execution_clock'},
                {k:v for k,v in after['tasks'][key(f.c.task_id)].items() if k != 'execution_clock'})
            self.assertEqual({k:v for k,v in before['state'].items() if k != 'revision'},
                {k:v for k,v in after['state'].items() if k != 'revision'})
            self.assertEqual(f.c.workers.records(), workers); self.assertEqual(f.c.record(), journal)
            self.assertEqual(f.c.revision(), source)
            self.assertEqual(value(f.personal.feature, 'rev-parse', 'HEAD^{tree}'), tree)
            old_state, old_tasks = f.c.memory._read_ref(reset['reset']['checkpoint'])
            self.assertEqual(old_tasks[key(f.c.task_id)]['execution_clock'], result['result']['before'])
            self.assertEqual(old_state['progress_guard'], after['state']['progress_guard'])
            at[0] += 100000; f.now += 100000; f.reopen()
            self.assertEqual(f.clock(), reset)
            self.assertFalse(f.http.server.mutations)
