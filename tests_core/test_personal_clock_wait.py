"""Ordinary CLI continuation with real M1/Git and controlled provider reads."""
from copy import deepcopy
from dataclasses import replace
import json
import time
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
        self.c = PersonalCoordinator(self.personal, self.f.transport, None, runtime=getattr(self, 'runtime', None), clock=lambda: self.f.now)

    def clock(self):
        return self.c.memory.observation()['tasks'][key(self.c.task_id)]['execution_clock']

    def command(self, verb, *extra):
        args = parser().parse_args(['codex', verb, '--personal', '--repo', str(self.f.a),
            '--remote', 'forge', '--directory', str(self.f.directory), *extra])
        return run(args, transport=self.f.transport, runtime=getattr(self, 'runtime', None), clock=lambda: self.f.now)

    def retained_work(self):
        """Retain authentic production receipts before controlling logical time."""
        import test_personal_attempt_recovery as native
        self.timer.stop()
        fixture = native.PersonalAttemptRecoveryTests('runTest')
        fixture.setUp(); self.addCleanup(fixture.doCleanups)
        result = fixture.run_personal()
        self.assertEqual(result['status'], 'LOCAL_DRAFT_CODE_REVIEWED')
        self.f, self.c, self.runtime, self.personal = fixture.f, fixture.c, fixture.runtime, fixture.personal
        self.at = time.monotonic() + 1
        self.timer = patch('time.monotonic', side_effect=lambda: self.at)
        self.timer.start(); self.addCleanup(self.timer.stop)
        clock = self.clock()
        self.assertIsNone(clock['open'])  # The foreground return commits stopped work.
        self.assertEqual(clock['last'].get('basis', 'MONOTONIC'), 'MONOTONIC')
        return clock['charged_ms']

    def propose(self, seconds=300):
        view, code = self.command('status', '--for-operation', 'resume', '--seconds', str(seconds))
        self.assertEqual((code, view['status']), (0, 'CONTINUATION_PROPOSED'), view)
        self.assertEqual(view['mode'], 'MUTATING')  # The prospective preview persists canonical clock coordination.
        self.assertTrue(view['approval'].startswith('pc2.'))
        return view['approval']

    def answer(self, token, seconds=300):
        return self.command('resume', '--reviewed', token, '--seconds', str(seconds), '--authorize-execution')

    def test_delayed_unchanged_cli_answer_pauses_durably_and_revalidates_current_access(self):
        known = self.retained_work()
        dispatch = self.enterContext(patch.object(self.runtime, 'dispatch', wraps=self.runtime.dispatch))
        original = deepcopy(self.personal.intent)
        workers = deepcopy(self.c.workers.records())
        self.assertEqual(len(workers), 4)
        revision = self.c.revision()
        allowance = self.clock()['allowance_ms']
        token = self.propose()
        # These are the controller's actual ask/answer boundary samples in
        # the same monotonic domain. CLI process time cannot supply either.
        asked_at = time.monotonic()
        paused = self.c.memory.observation()
        self.assertEqual(self.clock()['charged_ms'], known)
        self.assertIsNone(self.clock()['open'])
        requests = len(self.f.transport.calls)
        self.f.now += 10000  # Beyond former proposal AND original Issue windows.
        self.at += 20000
        self.reopen()  # A separate ordinary CLI invocation reads the persisted decision.
        again, code = self.command('status', '--for-operation', 'resume')
        self.assertEqual((code, again['approval']), (0, token), again)
        self.assertEqual(self.c.memory.observation(), paused)
        self.assertEqual(len(self.f.transport.calls), requests)
        dispatch.assert_not_called()
        calls = len(self.f.transport.calls)
        read = self.f.transport.get
        phase = {'seconds': 2, 'advanced': False}
        def active_read(path):
            if not phase['advanced']:
                self.at += phase['seconds']; self.f.now += phase['seconds']; phase['advanced'] = True
            return read(path)
        with patch.object(self.f.transport, 'get', side_effect=active_read):
            answered_at = time.monotonic()
            result, code = self.command('resume', '--reviewed', token, '--authorize-execution')
        self.assertEqual((code, result['status']), (0, 'CONTINUATION_AUTHORIZED'), result)
        self.assertEqual(answered_at - asked_at, 20000)
        self.assertEqual(result['controller']['invocation']['elapsed_monotonic_seconds'], 2)
        self.assertEqual(result['runtime_diagnostics']['timing']['observed_task_charge']['MONOTONIC']['milliseconds'], 2000)
        self.assertTrue(result['controller']['proposal'])
        self.assertEqual(result['controller']['next_step'], 'REVIEW_EXECUTION_PREVIEW')
        self.assertNotIn(token, json.dumps(result['controller']))
        self.assertGreater(len(self.f.transport.calls), calls)
        self.assertIn('/user', self.f.transport.calls[calls:])
        self.reopen(); self.c.live()
        self.assertEqual(self.personal.intent, original)
        self.assertEqual(self.personal.grant['issued_at'], self.f.now)
        self.assertEqual(self.clock()['charged_ms'], known + 2000)
        self.assertEqual(self.clock()['allowance_ms'], allowance)
        self.assertIsNone(self.clock()['open'])
        execution = result['result']['execution_preview']['approval']
        self.assertEqual(self.clock()['waiting']['decision'], execution.removeprefix('personal-run:'))
        before = self.c.memory.observation()
        ordinary, code = self.command('status', '--for-operation', 'resume')
        self.assertEqual((code, ordinary['status']), (0, 'PREVIEW'), ordinary)
        self.assertEqual(ordinary['mode'], 'MUTATING')
        self.assertEqual(ordinary['approval'], execution)
        self.assertEqual(self.c.memory.observation(), before)
        requests = len(self.f.transport.calls)
        self.f.now += 20000; self.at += 20000  # Beyond machine expiry AND remaining task time.
        self.reopen()
        again, code = self.command('status', '--for-operation', 'resume')
        self.assertEqual((code, again['approval']), (0, execution), again)
        self.assertEqual(self.c.memory.observation(), before)
        self.assertEqual(len(self.f.transport.calls), requests)
        dispatch.assert_not_called()
        result, code = self.answer(token)
        self.assertEqual((code, result['status']), (0, 'CONTINUATION_RETAINED'), result)
        self.assertEqual(result['result']['execution_preview']['approval'], execution)
        self.assertTrue(result['controller']['proposal'])
        self.assertEqual(self.c.memory.observation(), before)  # No renewed grant on replay.
        phase.update(seconds=3, advanced=False)
        with patch.object(self.f.transport, 'get', side_effect=active_read):
            result, code = self.command('resume', '--reviewed', execution, '--authorize-execution')
        self.assertEqual((code, result['status']), (0, 'LOCAL_DRAFT_CODE_REVIEWED'), result)
        dispatch.assert_not_called()  # Completed development/reviews are reused.
        self.reopen()
        self.assertEqual(self.c.workers.records(), workers)
        self.assertEqual(self.c.revision(), revision)
        self.assertEqual(self.clock()['allowance_ms'], allowance)
        self.assertIsNone(self.clock()['open'])
        self.assertEqual(self.clock()['charged_ms'], known + 5000)
        self.assertEqual(self.c.guard._task_remaining({'execution_clock': self.clock()}), allowance - known - 5000)
        self.assertEqual(self.personal.grant['approval'], token)
        self.assertEqual(self.personal.grant['issued_at'], self.f.now)
        print('R1_HANDOFF_PROOF', json.dumps({'reviewed_sha': revision, 'retained_workers': len(workers),
            'worker_dispatches': dispatch.call_count, 'allowance_ms': allowance, 'known_usage_ms': known,
            'charged_after_preparation_ms': self.clock()['charged_ms'], 'current_admission_ms': 3000,
            'remaining_ms': allowance - known - 5000, 'first_wait_seconds': 20000,
            'second_wait_seconds': 20000, 'machine_window_seconds': 300}, sort_keys=True), flush=True)

    def test_changed_decision_replaces_pending_question_without_resetting_allowance(self):
        old = self.propose()
        new = self.propose(seconds=600)
        self.assertNotEqual(old, new)
        result, code = self.answer(old)
        self.assertEqual((code, result['status']), (4, 'BLOCKED'))
        self.assertEqual(self.clock()['waiting']['decision'], new[4:])
        self.assertEqual(self.clock()['charged_ms'], 12000)

    def test_explicit_new_consent_question_is_not_bypassed_by_old_grant_or_default_preview(self):
        old = self.propose()
        self.assertEqual(self.answer(old)[0]['status'], 'CONTINUATION_AUTHORIZED')
        self.reopen()
        new = self.propose(seconds=600)
        before = self.c.memory.observation()
        current, code = self.command('status', '--for-operation', 'resume')
        self.assertEqual((code, current['approval']), (0, new), current)
        refused, code = self.answer(old)
        self.assertEqual((code, refused['status']), (4, 'BLOCKED'))
        self.assertEqual(self.c.memory.observation(), before)

    def test_known_quiescent_transient_execution_revalidation_can_retry_same_decision(self):
        known = self.retained_work()
        workers = deepcopy(self.c.workers.records())
        allowance = self.clock()['allowance_ms']
        consent = self.propose()
        result, code = self.answer(consent)
        self.assertEqual((code, result['status']), (0, 'CONTINUATION_AUTHORIZED'), result)
        execution = result['result']['execution_preview']['approval']
        self.reopen()
        account = self.f.transport.account
        self.f.transport.account = fixtures.Response(503, None)  # Completed controlled read, no child/effect.
        read = self.f.transport.get
        phase = {'seconds': 2, 'advanced': False}
        def active_read(path):
            if not phase['advanced']:
                self.at += phase['seconds']; self.f.now += phase['seconds']; phase['advanced'] = True
            return read(path)
        with patch.object(self.f.transport, 'get', side_effect=active_read):
            refused, code = self.command('resume', '--reviewed', execution, '--authorize-execution')
        self.assertEqual((code, refused['status']), (4, 'BLOCKED'), refused)
        failed = deepcopy(self.clock()['last'])
        self.assertEqual(failed['elapsed_ms'], 2000)
        self.assertIsNone(self.clock()['open'])
        self.assertEqual(self.clock()['waiting']['decision'], execution.removeprefix('personal-run:'))
        self.assertEqual(self.clock()['charged_ms'], known + 2000)
        self.f.transport.account = account
        self.at += 20000; self.f.now += 20000
        phase.update(seconds=3, advanced=False)
        with patch.object(self.f.transport, 'get', side_effect=active_read), patch.object(self.runtime, 'dispatch', wraps=self.runtime.dispatch) as dispatch:
            result, code = self.command('resume', '--reviewed', execution, '--authorize-execution')
        self.assertEqual((code, result['status']), (0, 'LOCAL_DRAFT_CODE_REVIEWED'), result)
        dispatch.assert_not_called()
        self.reopen()
        self.assertIsNone(self.clock()['open'])
        self.assertNotEqual(self.clock()['last']['id'], failed['id'])  # Fresh preparation, original charge retained.
        self.assertEqual(self.clock()['charged_ms'], known + 5000)
        self.assertEqual(self.c.workers.records(), workers)
        self.assertEqual(self.c.guard._task_remaining({'execution_clock': self.clock()}), allowance - known - 5000)
        print('R1_RETRY_PROOF', json.dumps({'retained_workers': len(workers), 'worker_dispatches': dispatch.call_count,
            'failed_preparation_ms': failed['elapsed_ms'], 'new_preparation_identity': self.clock()['last']['id'] != failed['id'],
            'allowance_ms': allowance, 'known_usage_ms': known, 'remaining_ms': allowance - known - 5000}, sort_keys=True), flush=True)

    def test_owning_transport_unknown_stop_fences_continuation_without_another_marker(self):
        from unittest.mock import Mock
        from adp.execution_ports import UnconfirmedValidation
        from adp.network_git import GitHubCAS, GitHubTarget
        from adp.personal_continuation import execute
        consent = self.propose()
        proposed, _ = self.answer(consent)
        execution = proposed['result']['execution_preview']['approval']
        self.reopen()
        with patch.object(self.c, 'run', side_effect=RuntimeError('Controlled interrupted owner entry')):
            with self.assertRaises(RuntimeError):
                execute(self.c, reviewed=execution, authorized=True, operation='resume')
        active = deepcopy(self.clock()['open'])
        p = self.personal.plan
        target = GitHubTarget(self.personal.repository_id, p['repository']['node_id'],
            p['repository']['database_id'], *p['repository']['name'].split('/'), p['feature']['branch'])
        transport = Mock(spec=('bind_repository', 'request'))
        transport.request.side_effect = UnconfirmedValidation('validation:controlled', str(self.f.directory))
        service = GitHubCAS(target, transport)
        service.bind_control(self.c.memory.control)
        with self.assertRaises(ADPError):
            service.request('GET', target.api + '/git/commits/' + self.c.revision())
        transport.request.assert_called_once()
        marker = service._hazard_path()
        retained = marker.read_bytes()
        self.assertEqual(list(self.c.memory.control.glob('network-stop-*.json')), [marker])
        restarted_transport = Mock(spec=('bind_repository', 'request'))
        restarted = GitHubCAS(target, restarted_transport)
        restarted.bind_control(self.c.memory.control)
        self.assertEqual(restarted.unconfirmed_contexts(), service.unconfirmed_contexts())
        with self.assertRaises(ADPError):
            restarted.request('GET', target.api + '/git/commits/' + self.c.revision())
        restarted_transport.request.assert_not_called()
        reads = len(self.f.transport.calls)
        for verb, operands in (('status', ('--for-operation', 'resume')),
                ('resume', ('--reviewed', execution, '--authorize-execution'))):
            result, code = self.command(verb, *operands)
            self.assertEqual((code, result['status']), (4, 'BLOCKED'), result)
            self.assertEqual(self.clock()['open'], active)
            self.assertIsNone(self.clock()['waiting'])
            self.assertEqual(marker.read_bytes(), retained)
            self.assertEqual(list(self.c.memory.control.glob('network-stop-*.json')), [marker])
        self.assertEqual(len(self.f.transport.calls), reads)
        self.assertEqual(self.c.workers.records(), [])

    def test_changed_execution_operands_refuse_old_approval_without_overwriting_user_bytes(self):
        consent = self.propose()
        proposed, _ = self.answer(consent)
        execution = proposed['result']['execution_preview']['approval']
        path = self.f.a / 'user-owned'
        path.write_text('Operator edit while waiting\n')
        before = self.c.memory.observation()
        result, code = self.command('resume', '--reviewed', execution, '--authorize-execution')
        self.assertEqual((code, result['status']), (4, 'BLOCKED'))
        self.assertEqual(self.c.memory.observation(), before)
        self.assertEqual(path.read_text(), 'Operator edit while waiting\n')

    def test_grant_and_execution_wait_recover_from_one_interrupted_checkpoint(self):
        consent = self.propose()
        finish = self.c.memory._finish
        def interrupted(pending, *args, **kwargs):
            state, _ = self.c.memory._read_ref(pending['candidate'])
            if state['execution'].get('personal_grant') is not None:
                raise RuntimeError('Interrupted atomic grant and execution wait')
            return finish(pending, *args, **kwargs)
        with patch.object(self.c.memory, '_finish', side_effect=interrupted):
            with self.assertRaisesRegex(RuntimeError, 'atomic grant'):
                apply(self.c, reviewed=consent, authorized=True)
        self.assertEqual(self.c.memory.inspect()['health'], 'RECOVERY_REQUIRED')
        self.c.memory.recover(); self.reopen()
        self.assertIsNotNone(self.personal.grant)
        self.assertIsNone(self.clock()['open'])
        self.assertEqual(self.clock()['waiting']['choice']['operation'], 'resume')
        before = self.c.memory.observation()
        self.assertEqual(apply(self.c, reviewed=consent, authorized=True)['status'], 'CONTINUATION_RETAINED')
        self.assertEqual(self.c.memory.observation(), before)

    def lose_machine_admission_response(self, execution):
        import adp.personal_continuation as continuation
        admit = continuation.machine_admission

        def parent_lost(*args, **kwargs):
            admit(*args, **kwargs)
            # Loss after durable admission and before the executor's foreground
            # return boundary. An exception in run would legitimately settle it.
            raise RuntimeError('Controlled parent loss before executor entry')

        with patch.object(continuation, 'machine_admission', side_effect=parent_lost), \
                patch.object(self.c, 'run') as executor:
            with self.assertRaisesRegex(RuntimeError, 'parent loss'):
                continuation.execute(self.c, reviewed=execution, authorized=True, operation='resume')
        executor.assert_not_called()
        self.assertIsNotNone(self.clock()['open'])

    def test_lost_current_machine_admission_reuses_same_preparation_and_grant(self):
        """Cold replay after loss of an applied grant uses the original preparation ID and expiry."""
        consent = self.propose()
        proposed, _ = self.answer(consent)
        execution = proposed['result']['execution_preview']['approval']
        self.reopen()
        self.lose_machine_admission_response(execution)
        before = self.c.memory.observation()
        grant = deepcopy(self.c.personal.grant)
        self.at += 1
        self.reopen()
        self.lose_machine_admission_response(execution)
        self.assertEqual(self.c.memory.observation(), before)
        self.assertEqual(self.c.personal.grant, grant)

    def test_cached_admission_cannot_enter_executor_after_original_preparation_expires(self):
        """A recovered grant cannot enter the executor after its original preparation watchdog expires."""
        from adp.personal_continuation import execute
        import adp.personal_continuation as continuation
        consent = self.propose()
        proposed, _ = self.answer(consent)
        execution = proposed['result']['execution_preview']['approval']
        self.reopen()
        self.lose_machine_admission_response(execution)
        original = deepcopy(self.clock()['open'])
        self.reopen()
        subject = continuation._subject
        delayed = []
        def late(*args, **kwargs):
            result = subject(*args, **kwargs)
            if not kwargs.get('_clock') and not delayed:
                self.at += original['recovery_ms'] / 1000 + 1
                delayed.append(True)
            return result
        with patch.object(continuation, '_subject', side_effect=late), patch.object(self.c, 'run') as executor:
            with self.assertRaises(ADPError):
                execute(self.c, reviewed=execution, authorized=True, operation='resume')
        executor.assert_not_called()
        self.assertIsNone(self.clock()['open'])
        self.assertEqual(self.clock()['last']['id'], original['id'])
        self.assertGreater(self.clock()['last']['elapsed_ms'], original['recovery_ms'])

    def test_executor_revalidation_refusal_parks_same_decision_for_supported_retry(self):
        """A stopped executor refusal retains its exact RUN choice through cold retry."""
        known = self.retained_work()
        workers = deepcopy(self.c.workers.records())
        consent = self.propose()
        proposed, _ = self.answer(consent)
        execution = proposed['result']['execution_preview']['approval']
        fresh = PersonalCoordinator.fresh
        def refused(c, **kwargs):
            if kwargs.get('_reconcile'):
                self.at += 2; self.f.now += 2
                error = ADPError('Controlled executor-side read refusal')
                error.transport_stopped = True
                raise error
            return fresh(c, **kwargs)
        with patch.object(PersonalCoordinator, 'fresh', refused):
            result, code = self.command('resume', '--reviewed', execution, '--authorize-execution')
        self.assertEqual((code, result['status']), (4, 'BLOCKED'), result)
        failed = deepcopy(self.clock()['last'])
        self.assertIsNone(self.clock()['open'])
        self.assertEqual(failed['elapsed_ms'], 2000)
        self.assertEqual(self.clock()['charged_ms'], known + 2000)
        self.assertIsNone(self.clock()['waiting'])
        self.assertEqual(failed['decision']['decision'], execution.removeprefix('personal-run:'))
        self.assertEqual(failed['decision']['choice'], {'seconds': 300, 'github_ci': False, 'operation': 'resume'})
        self.at += 20000; self.f.now += 20000
        self.reopen()
        self.assertEqual(self.clock()['last'], failed)
        with patch.object(self.runtime, 'dispatch', wraps=self.runtime.dispatch) as dispatch:
            result, code = self.command('resume', '--reviewed', execution, '--authorize-execution')
        self.assertEqual((code, result['status']), (0, 'LOCAL_DRAFT_CODE_REVIEWED'), result)
        dispatch.assert_not_called()
        self.reopen()
        self.assertIsNone(self.clock()['open'])
        self.assertNotEqual(self.clock()['last']['id'], failed['id'])
        self.assertEqual(self.c.workers.records(), workers)
        self.assertEqual(self.clock()['charged_ms'], known + 2000)

    def test_executor_refusal_settles_before_releasing_original_invocation(self):
        from contextlib import contextmanager
        import adp.execution_memory as memory
        from adp.personal_continuation import execute
        consent = self.propose()
        proposed, _ = self.answer(consent)
        execution = proposed['result']['execution_preview']['approval']
        self.reopen()
        original_lock = memory.invocation_lock
        first, released = [True], {}
        @contextmanager
        def foreground_lock(directory, **kwargs):
            outer = first[0] and kwargs.get('lease') is None
            if outer:
                first[0] = False
            try:
                with original_lock(directory, **kwargs) as lease:
                    yield lease
            finally:
                if outer:
                    released['parked'] = self.clock()['waiting']
                    with patch.object(memory, 'invocation_lock', original_lock):
                        next_question = preview(self.c, seconds=600)
                    released['question'] = next_question['approval'][4:]
                    released['checkpoint'] = self.c.memory.observation()['checkpoint']
        error = ADPError('Controlled quiescent executor refusal')
        with patch.object(memory, 'invocation_lock', foreground_lock), patch.object(self.c, 'run', side_effect=error):
            with self.assertRaises(ADPError) as caught:
                execute(self.c, reviewed=execution, authorized=True, operation='resume')
        self.assertIs(caught.exception, error)
        self.assertEqual(released['parked']['decision'], execution.removeprefix('personal-run:'))
        self.assertEqual(self.clock()['waiting']['decision'], released['question'])
        self.assertEqual(self.c.memory.observation()['checkpoint'], released['checkpoint'])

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
        self.assertIsNone(self.clock()['open'])
        self.assertEqual(self.clock()['last']['id'], active['id'])  # Original preparation charged, then parked.
        self.assertEqual(self.clock()['last']['elapsed_ms'], 5000)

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
