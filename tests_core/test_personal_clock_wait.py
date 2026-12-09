"""Ordinary CLI continuation with real M1/Git and controlled provider reads."""
from copy import deepcopy
from dataclasses import replace
import unittest
from unittest.mock import patch

from adp.cli import parser
from adp.errors import ADPError
from adp.personal_cli import run
from adp.personal_continuation import preview, apply
from adp.personal_enrollment import apply_personal
from adp.personal_runner import PersonalCoordinator
from adp.personal_storage import approval, load_state
from adp.schema import key
import personal_fixtures as fixtures


class PersonalClockWaitTests(unittest.TestCase):
    def setUp(self):
        self.f = fixtures.PersonalFixture('runTest')
        self.f.setUp(); self.addCleanup(self.f.doCleanups)
        choices = replace(self.f.choices, github_ci=False, seconds=600, recoverable_execution=True)
        plan, original, docs = self.f.plan(choices=choices)
        self.personal = apply_personal(plan, original, docs, approved=approval(plan), authorized=True,
            transport=self.f.transport, clock=lambda: self.f.now)
        self.reopen()
        self.c.initialize_run()
        self.at = 100.0
        self.timer = patch('time.monotonic', side_effect=lambda: self.at)
        self.timer.start(); self.addCleanup(self.timer.stop)
        self.c.open_task_clock()
        self.at += 12

    def reopen(self):
        self.personal = load_state(self.f.directory)
        self.c = PersonalCoordinator(self.personal, self.f.transport, None, clock=lambda: self.f.now)

    def clock(self):
        return self.c.memory.observation()['tasks'][key(self.c.task_id)]['execution_clock']

    def command(self, verb, *extra):
        args = parser().parse_args(['codex', verb, '--personal', '--repo', str(self.f.a),
            '--remote', 'forge', '--directory', str(self.f.directory), *extra])
        return run(args, transport=self.f.transport, clock=lambda: self.f.now)

    def propose(self, seconds=300):
        view, code = self.command('status', '--for-operation', 'resume', '--seconds', str(seconds))
        self.assertEqual((code, view['status']), (0, 'CONTINUATION_PROPOSED'), view)
        self.assertEqual(view['mode'], 'MUTATING')  # The prospective preview persists canonical clock coordination.
        self.assertTrue(view['approval'].startswith('pc2.'))
        return view['approval']

    def answer(self, token, seconds=300):
        return self.command('resume', '--reviewed', token, '--seconds', str(seconds), '--authorize-execution')

    def test_delayed_unchanged_cli_answer_pauses_durably_and_revalidates_current_access(self):
        original = deepcopy(self.personal.intent)
        token = self.propose()
        paused = self.c.memory.observation()
        self.assertEqual(self.clock()['charged_ms'], 12000)
        self.assertIsNone(self.clock()['open'])
        self.f.now += 10000  # Beyond former proposal AND original Issue windows.
        self.at += 20000
        self.reopen()  # A separate ordinary CLI invocation reads the persisted decision.
        again, code = self.command('status', '--for-operation', 'resume')
        self.assertEqual((code, again['approval']), (0, token), again)
        self.assertEqual(self.c.memory.observation(), paused)
        calls = len(self.f.transport.calls)
        result, code = self.command('resume', '--reviewed', token, '--authorize-execution')
        self.assertEqual((code, result['status']), (0, 'CONTINUATION_AUTHORIZED'), result)
        self.assertGreater(len(self.f.transport.calls), calls)
        self.assertIn('/user', self.f.transport.calls[calls:])
        self.reopen(); self.c.live()
        self.assertEqual(self.personal.intent, original)
        self.assertEqual(self.personal.grant['issued_at'], self.f.now)
        self.assertEqual(self.clock()['charged_ms'], 12000)
        self.assertEqual(self.clock()['allowance_ms'], 600000)
        self.assertIsNone(self.clock()['waiting'])
        before = self.c.memory.observation()
        ordinary, code = self.command('status', '--for-operation', 'resume')
        self.assertEqual((code, ordinary['status']), (0, 'PREVIEW'), ordinary)
        self.assertEqual(ordinary['mode'], 'READ_ONLY')
        self.assertTrue(ordinary['approval'].startswith('personal-run:'))
        self.assertEqual(self.c.memory.observation(), before)
        self.f.now += 1000
        result, code = self.answer(token)
        self.assertEqual((code, result['status']), (0, 'CONTINUATION_RETAINED'), result)
        self.assertEqual(self.c.memory.observation(), before)  # No renewed grant on replay.

    def test_changed_decision_replaces_pending_question_without_resetting_allowance(self):
        old = self.propose()
        new = self.propose(seconds=600)
        self.assertNotEqual(old, new)
        result, code = self.answer(old)
        self.assertEqual((code, result['status']), (4, 'BLOCKED'))
        self.assertEqual(self.clock()['waiting']['decision'], new[4:])
        self.assertEqual(self.clock()['charged_ms'], 12000)

    def test_utc_boundary_does_not_change_resolved_duration_or_decision(self):
        ticks = iter(range(1000, 1100))
        with patch.object(self.c, 'clock', side_effect=lambda: next(ticks)):
            first = preview(self.c, seconds=3600, github_ci=True)
            again = preview(self.c, seconds=3600, github_ci=True)
        grant = first['result']['grant']
        self.assertEqual(grant['expires_at'] - grant['issued_at'], 3600)
        self.assertEqual(first['approval'], again['approval'])

    def test_current_requirement_policy_or_credentials_cannot_be_frozen_by_wait(self):
        token = self.propose()
        self.f.now += 10000
        original = self.f.transport.api.responses[self.f.prefix + '/issues/1'].body
        before = deepcopy(original)
        original['body'] = 'Changed material requirement'
        result, code = self.answer(token)
        self.assertEqual((code, result['status']), (4, 'BLOCKED'))
        self.assertIsNone(self.c.memory.observation()['state']['execution'].get('personal_grant'))
        original.clear(); original.update(before)
        rules = self.f.transport.api.responses[self.f.prefix + '/rules/branches/trunk'].body
        rules.append({'type': 'deletion'})
        result, code = self.answer(token)
        self.assertEqual((code, result['status']), (4, 'BLOCKED'))
        self.assertIsNone(self.c.memory.observation()['state']['execution'].get('personal_grant'))
        rules.clear()
        self.f.transport.account = fixtures.Response(401, {})
        result, code = self.answer(token)
        self.assertEqual((code, result['status']), (4, 'BLOCKED'))
        self.assertIsNone(self.c.memory.observation()['state']['execution'].get('personal_grant'))

    def test_crash_before_wait_commit_recovers_atomic_charge_and_pending_identity(self):
        with patch.object(self.c.memory, '_finish', side_effect=RuntimeError('before wait CAS')):
            with self.assertRaisesRegex(RuntimeError, 'before wait CAS'):
                preview(self.c, seconds=300)
        self.assertEqual(self.c.memory.inspect()['health'], 'RECOVERY_REQUIRED')
        self.c.memory.recover(); self.reopen()
        self.assertEqual(self.clock()['charged_ms'], 12000)
        self.assertIsNone(self.clock()['open'])
        pending = self.clock()['waiting']['decision']
        self.assertEqual(self.propose()[4:], pending)

    def test_response_admission_crash_keeps_exact_active_decision_and_watchdog(self):
        token = self.propose()
        self.f.now += 10000
        with patch.object(self.c, 'fresh', side_effect=RuntimeError('during current admission')):
            with self.assertRaisesRegex(RuntimeError, 'during current admission'):
                apply(self.c, reviewed=token, authorized=True)
        active = deepcopy(self.clock()['open'])
        self.assertEqual(active['decision']['decision'], token[4:])
        self.at += 5
        self.reopen()
        result = apply(self.c, reviewed=token, authorized=True)
        self.assertEqual(result['status'], 'CONTINUATION_AUTHORIZED')
        self.assertEqual(self.clock()['open'], active)  # Same physical preparation, no renewal.

    def test_lost_applied_grant_response_adopts_original_without_another_checkpoint(self):
        token = self.propose()
        real = self.c.memory._checkpoint
        def lost(*args, **kwargs):
            result = real(*args, **kwargs)
            if args[1]['execution'].get('personal_grant') is not None:
                raise RuntimeError('lost applied grant response')
            return result
        with patch.object(self.c.memory, '_checkpoint', side_effect=lost):
            with self.assertRaisesRegex(RuntimeError, 'lost applied grant'):
                apply(self.c, reviewed=token, authorized=True, seconds=300)
        self.reopen(); before = self.c.memory.observation()
        self.assertEqual(apply(self.c, reviewed=token, authorized=True, seconds=300)['status'], 'CONTINUATION_RETAINED')
        self.assertEqual(self.c.memory.observation(), before)

    def test_domain_change_charges_recorded_preparation_bound_and_preserves_known_total(self):
        # A known 12 seconds was established before this logical boundary.
        domain = self.clock()['open']['domain']
        operands = dict(domain=domain, at_ms=int(self.at * 1000), recovery_ms=30000)
        # Use the Guard's canonical boundary implementation, as Worker/local
        # dispatch does, under the actual Memory transaction.
        with self.c.memory.transaction():
            head, state, tasks = self.c.memory._start()
            self.c.guard._sample_task_clock(tasks[key(self.c.task_id)], dict(domain=domain,
                started_ms=operands['at_ms'], limit_ms=operands['recovery_ms']))
            self.c.memory._checkpoint(head, state, tasks)
        with patch('adp.runtime_limits.clock_domain', return_value='e' * 64):
            token = self.propose()
        self.assertTrue(token)
        self.assertEqual(self.clock()['charged_ms'], 42000)
        self.assertEqual(self.clock()['last']['basis'], 'INTERRUPTED_BOUND')
        self.assertEqual(self.clock()['allowance_ms'], 600000)

    def test_unknown_assignment_cannot_become_wait(self):
        self.c.memory.assign(self.c.task_id, 'worker:' + 'f' * 64)
        before = self.c.memory.observation()
        with self.assertRaisesRegex(ADPError, 'Unmapped M1 assignment'):
            preview(self.c, seconds=300)
        self.assertEqual(self.c.memory.observation(), before)

    def test_user_head_and_ref_change_can_pause_but_cannot_admit_execution(self):
        from adp.git import git, value
        git(self.f.a, 'checkout', '-b', 'operator-disposition')
        git(self.f.a, 'commit', '--allow-empty', '-m', 'Operator owned change')
        revision = value(self.f.a, 'rev-parse', 'HEAD')
        token = self.propose()
        self.assertIsNone(self.clock()['open'])
        self.assertEqual(self.clock()['charged_ms'], 12000)
        result, code = self.answer(token)
        self.assertEqual((code, result['status']), (4, 'BLOCKED'))
        self.assertIsNone(self.c.memory.observation()['state']['execution'].get('personal_grant'))
        self.assertEqual(value(self.f.a, 'rev-parse', 'HEAD'), revision)
        self.assertEqual(value(self.f.a, 'symbolic-ref', 'HEAD'), 'refs/heads/operator-disposition')

    def test_detached_source_can_pause_but_cannot_admit_execution(self):
        from adp.git import git, value
        from adp.execution_containment import admin_seal
        self.assertEqual(admin_seal(self.f.a), admin_seal(self.f.a, allow_detached=True))
        revision = value(self.f.a, 'rev-parse', 'HEAD')
        git(self.f.a, 'checkout', '--detach')
        from adp.enrollment import local_checkout
        with self.assertRaises(ADPError): local_checkout(self.f.a, 'forge')
        with self.assertRaises(ADPError): admin_seal(self.f.a)
        proposed, code = self.command('status', '--for-operation', 'resume', '--seconds', '300')
        self.assertEqual((code, proposed['status']), (0, 'CONTINUATION_PROPOSED'), proposed)
        self.assertIsNone(proposed['result']['grant']['subject']['ref'])
        self.assertIsNone(self.clock()['open'])
        self.assertEqual(self.clock()['charged_ms'], 12000)
        result, code = self.answer(proposed['approval'])
        self.assertEqual((code, result['status']), (4, 'BLOCKED'))
        self.assertIsNone(self.c.memory.observation()['state']['execution'].get('personal_grant'))
        self.assertEqual(value(self.f.a, 'rev-parse', 'HEAD'), revision)
        self.assertEqual(value(self.f.a, 'rev-parse', '--symbolic-full-name', 'HEAD'), 'HEAD')

    def test_task_exhaustion_cannot_become_fresh_allowance(self):
        self.at += 601
        result, code = self.command('status', '--for-operation', 'resume', '--seconds', '3600')
        self.assertEqual((code, result['status'], result['mode']), (4, 'BLOCKED', 'MUTATING'))
        self.assertEqual(result['blockers'][0]['code'], 'TASK_TIME_EXHAUSTED')
        self.assertGreaterEqual(self.clock()['charged_ms'], self.clock()['allowance_ms'])
        self.assertEqual(self.clock()['allowance_ms'], 600000)


class NativeQuiescenceTests(unittest.TestCase):
    def setUp(self):
        import test_personal_attempt_recovery as native
        self.f = native.PersonalAttemptRecoveryTests('runTest')
        self.f.setUp(); self.addCleanup(self.f.doCleanups)
        self.c = self.f.c

    def waiting(self):
        proposed = preview(self.c, seconds=300)
        clock = self.c.memory.observation()['tasks'][key(self.c.task_id)]['execution_clock']
        self.assertEqual(clock['waiting']['decision'], proposed['approval'][4:])
        self.assertIsNone(clock['open'])
        return proposed['approval']

    def test_native_stopped_failed_developer_with_owned_partial_output_can_pause(self):
        from adp.personal_storage import PersonalBlocked
        self.f.participant(fail_developer=True)
        with self.assertRaises(PersonalBlocked): self.f.run_personal()
        rows = self.c.workers.records()
        failed = next(w for w in rows if w['purpose'] == 'develop')
        self.assertEqual(failed['phase'], 'SETTLED')
        self.assertEqual(failed['attempt']['facts']['stop'], 'STOPPED')
        task = self.c.memory.observation()['tasks'][key(self.c.task_id)]
        self.assertEqual(task['assignments'][failed['assignment']['assignment_id']]['status'], 'incomplete')
        before = deepcopy(rows)
        token = self.waiting()
        self.assertEqual(self.c.workers.records(), before)
        self.assertEqual((self.c.personal.feature / 'product').read_text(), 'retained partial output\n')
        path = self.c.personal.feature / 'product'
        path.write_text('Operator edit after waiting\n')
        with self.assertRaises(ADPError): apply(self.c, reviewed=token, authorized=True)
        self.assertEqual(path.read_text(), 'Operator edit after waiting\n')
        path.write_text('retained partial output\n')  # Disposable fixture operator restores its exact bytes.
        self.f.f.now = self.c.personal.plan['window']['expires_at'] + 1000
        self.assertEqual(apply(self.c, reviewed=token, authorized=True)['status'], 'CONTINUATION_AUTHORIZED')
        self.assertEqual(self.c.workers.records(), before)

    def scope_nonexecution(self):
        from adp.personal_storage import PersonalBlocked
        prepare = self.f.runtime.prepare_dispatch
        def interrupted(request, bound, **kwargs):
            prepare(request, bound, **kwargs)
            raise OSError('parent stopped after native preparation')
        with patch.object(self.f.runtime, 'prepare_dispatch', side_effect=interrupted), self.assertRaises(OSError):
            self.f.run_personal()
        with self.assertRaises(PersonalBlocked): self.f.run_personal()
        row = self.c.workers.records()[0]
        self.assertEqual(row['phase'], 'SETTLED')
        self.assertEqual(row['attempt']['facts']['stop'], 'NOT_STARTED')
        return row

    def test_native_confirmed_scope_nonexecution_can_pause_without_accepting_assignment(self):
        row = self.scope_nonexecution()
        self.waiting()
        self.assertEqual(self.c.workers.records(), [row])

    def test_extra_incomplete_assignment_cannot_borrow_a_settled_worker_identity(self):
        row = self.scope_nonexecution()
        alias = self.c.memory.assign(self.c.task_id, 'worker:' + row['request']['id'])
        with self.c.memory.transaction():
            head, state, tasks = self.c.memory._start()
            tasks[key(self.c.task_id)]['assignments'][alias['assignment_id']]['status'] = 'incomplete'
            self.c.memory._checkpoint(head, state, tasks)  # Negative canonical input, with no native assignment proof.
        before = self.c.memory.observation()
        with self.assertRaisesRegex(ADPError, 'Unmapped M1 assignment'):
            preview(self.c, seconds=300)
        self.assertEqual(self.c.memory.observation(), before)

    def test_missing_native_stop_cannot_pause_even_after_domain_change(self):
        from adp.personal_storage import PersonalBlocked
        wait = self.f.runtime.wait
        def withheld(identifier):
            result = wait(identifier)
            if self.c.worker(identifier)['purpose'] == 'original':
                path = self.f.runtime.directory / (identifier + '.stop.json')
                path.rename(path.with_suffix('.withheld'))
                return self.f.runtime.observe(identifier)
            return result
        with patch.object(self.f.runtime, 'wait', side_effect=withheld), self.assertRaises(PersonalBlocked):
            self.f.run_personal()
        before = self.c.memory.observation()
        with patch('adp.runtime_limits.clock_domain', return_value='e' * 64), self.assertRaises(ADPError):
            preview(self.c, seconds=300)
        self.assertEqual(self.c.memory.observation(), before)

    def test_network_admission_does_not_inherit_not_yet_started_worker_utc_deadline(self):
        authorize = self.c.authorize_worker
        seen = []
        def delayed(row):
            if row['purpose'] == 'original':
                self.f.f.now = row['request']['deadline'] + 1
                self.assertLess(self.f.f.now, self.c.personal.plan['window']['expires_at'])
                authorize(row)  # Actual current remote admission, M1/M2 and native dispatch follow.
                seen.append(row['request']['id'])
                return
            return authorize(row)
        with patch.object(self.c, 'authorize_worker', side_effect=delayed):
            result = self.f.run_personal()
        self.assertEqual(result['status'], 'LOCAL_DRAFT_CODE_REVIEWED')
        self.assertEqual(len(seen), 1)
        original = self.c.worker(seen[0])
        self.assertEqual(original['phase'], 'ACCOUNTED')
        self.assertEqual(original['attempt']['facts']['stop'], 'STOPPED')
        self.assertEqual(len(self.c.workers.records()), 4)
