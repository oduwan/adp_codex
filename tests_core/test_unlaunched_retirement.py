"""Final-admission refusal: actual M1/M2, native runtime absence, no process."""
from copy import deepcopy
from unittest.mock import patch

from adp.codex_runtime import CodexExecRuntime
from adp.errors import ADPError
from adp.execution_memory import invocation_lock
from adp.execution_types import RuntimeStatus
from adp.personal_runner import PersonalCoordinator
from adp.personal_storage import PersonalBlocked
from adp.schema import key
from personal_fixtures import PersonalFixture
import test_personal_execution as execution


NATIVE_OBSERVE = CodexExecRuntime.observe


class Interrupted(Exception):
    pass


class UnlaunchedRetirementTests(PersonalFixture):
    enroll = execution.PersonalExecutionTests.enroll
    dispatch = execution.PersonalExecutionTests.dispatch

    setup_race = execution.PersonalExecutionTests.enroll

    def race(self, *, interrupt=None):
        self.setup_race()
        patch.object(CodexExecRuntime, "observe", NATIVE_OBSERVE).start()
        # Restore the actual native reader. There is no STARTING/runtime file,
        # no synthetic stop, result, context, or request digest for absence.
        self.runtime.observe = NATIVE_OBSERVE.__get__(self.runtime)
        authorize = self.c.authorize_worker
        self.before = None
        def changed(row):
            self.before = (deepcopy(row), self.c.memory.observation())
            self.assertEqual(row['phase'], 'PREPARED')
            self.assertEqual(row['observation'], None)
            self.assertEqual(str(self.runtime.observe(row['request']['id']).status), 'NOT_STARTED')
            task = self.before[1]['tasks'][key(self.c.task_id)]
            self.assertEqual(task['assignments'][row['assignment']['assignment_id']]['status'], 'pending')
            self.assertIsNotNone(self.before[1]['state']['progress_guard']['requirements'][row['requirement']]['active'])
            self.transport.api.responses[self.prefix + '/issues/1'].body['body'] += ' New required acceptance.'
            return authorize(row)
        _, reviewed = self.c.invocation()
        with patch.object(self.c, 'authorize_worker', side_effect=changed), patch.object(
                self.runtime, 'dispatch', side_effect=AssertionError('Refused work must never dispatch')) as dispatched:
            with self.assertRaises(Interrupted if interrupt else PersonalBlocked) as refused:
                self.c.run(reviewed=reviewed, authorized=True)
        if not interrupt:
            self.assertEqual(refused.exception.reason, 'WORK_CONTRACT_CHANGED')
        dispatched.assert_not_called()
        self.assertEqual(self.requests, [])
        return self.c.workers.records()[0]

    def test_final_refusal_settles_without_result_and_preserves_scope_charge(self):
        worker = self.race()
        self.assertEqual(worker['phase'], 'RETIRED')
        self.assertIsNone(worker['observation'])
        state = self.c.memory.inspect()
        assignment = state['tasks'][key(self.c.task_id)]['assignments'][worker['assignment']['assignment_id']]
        self.assertEqual((assignment['status'], assignment['result']), ('incomplete', None))
        item = state['state']['progress_guard']['requirements'][worker['requirement']]
        self.assertIsNone(item['active'])
        self.assertEqual(item['last']['observation']['outcome'], 'UNKNOWN')
        self.assertEqual(item['last']['action']['hypothesis'], 'worker:' + worker['request']['id'])
        prior = self.before[1]['state']['progress_guard']['requirements'][worker['requirement']]
        self.assertEqual(item['counters']['stalls'], prior['counters']['stalls'] + 1)
        self.assertTrue(all(item['counters'][k] >= v for k, v in prior['counters'].items()))
        self.assertEqual(item['seen_facts'], prior['seen_facts'])
        self.assertEqual(state['state']['revision'], self.before[1]['state']['revision'] + 1)
        self.assertEqual(len(state['tasks'][key(self.c.task_id)]['assignments']), 1)
        self.assertEqual(worker['request'], self.before[0]['request'])
        self.assertEqual(worker['context'], self.before[0]['context'])
        view = self.c.status()['workers'][0]
        self.assertEqual((view['runtime_status'], view['stopped'], view['verdict']), ('NOT_STARTED', None, None))
        self.assertEqual(view['accounting'], 'SETTLED_NONEXECUTION')
        _, reviewed = self.c.invocation()
        with self.assertRaises(PersonalBlocked) as exhausted:
            self.c.run(reviewed=reviewed, authorized=True)
        self.assertEqual(exhausted.exception.reason, 'CONTRACT_JUDGMENT_BUDGET_EXHAUSTED')
        self.assertEqual(self.c.memory.inspect(), state)
        _, reviewed = self.c.invocation('cancel')
        cancelled = self.c.run(reviewed=reviewed, authorized=True, operation='cancel')
        self.assertEqual((cancelled['status'], cancelled['completion']), ('CANCELLED', 'NOT_ACCEPTED'))
        self.assertEqual(self.requests, [])
        self.assertEqual(len(self.c.workers.records()), 1)

    def interrupted_retirement(self, after):
        # Interrupt at the canonical boundary, preserving the existing intent.
        original = PersonalCoordinator.__init__
        saved = []
        def construct(c, *args, **kwargs):
            original(c, *args, **kwargs)
            checkpoint = c.memory._checkpoint
            saved.append((c.memory, checkpoint))
            def stop(head, state, tasks, **kw):
                retiring = any(a['status'] == 'incomplete' for t in tasks.values() for a in t['assignments'].values())
                if retiring and not after:
                    raise Interrupted('Before original canonical settlement')
                result = checkpoint(head, state, tasks, **kw)
                if retiring:
                    raise Interrupted('After original canonical settlement')
                return result
            c.memory._checkpoint = stop
        with patch.object(PersonalCoordinator, '__init__', construct):
            worker = self.race(interrupt=True)
        for memory, checkpoint in saved:
            memory._checkpoint = checkpoint
        self.assertEqual(worker['phase'], 'RETIRING')
        return worker

    def resume(self):
        cold = PersonalCoordinator(self.personal, self.transport, None, runtime=self.runtime, clock=lambda: self.now)
        with invocation_lock(cold.memory.control, memory=cold.memory):
            cold.workers.fence()
        return cold

    def recovery(self, after):
        worker = self.interrupted_retirement(after)
        self.c = self.resume()
        settled = self.c.workers.records()[0]
        state = self.c.memory.inspect()
        self.assertEqual(settled['phase'], 'RETIRED')
        self.assertEqual(settled['request'], worker['request'])
        self.assertEqual(state['state']['revision'], self.before[1]['state']['revision'] + 1)
        self.c = self.resume()
        self.assertEqual(self.c.workers.records()[0], settled)
        self.assertEqual(self.c.memory.inspect(), state)
        self.assertEqual(len(state['tasks'][key(self.c.task_id)]['assignments']), 1)
        self.assertEqual(self.requests, [])

    def test_restart_before_canonical_settlement_is_once(self):
        self.recovery(False)

    def test_restart_after_canonical_settlement_is_once(self):
        self.recovery(True)

    def test_retired_context_never_reenters_execute(self):
        worker = self.race()
        before = self.c.memory.inspect()
        # Reverting text in this disposable source does not revive the request.
        self.transport.api.responses[self.prefix + '/issues/1'].body['body'] = worker['context']['original']['body']
        with invocation_lock(self.c.memory.control, memory=self.c.memory), self.assertRaises(ADPError):
            self.c.workers.execute('original', worker['context'], self.a)
        self.assertEqual(self.requests, [])
        self.assertEqual(self.c.memory.inspect(), before)

    def test_submitted_and_uncertain_runtime_are_not_retired(self):
        worker = self.interrupted_retirement(False)
        # Start from the authenticated original PREPARED subject, not a forged
        # terminal result. Each adverse variant retains the same M1/M2 base.
        original = deepcopy(self.before[0])
        self.c.workers.save(original)
        state = self.c.memory.inspect()
        observe = self.runtime.observe
        variants = [dict(original, phase='SUBMITTED'), dict(original, host='foreign-runtime')]
        for row in variants:
            with self.subTest(phase=row['phase'], host=row['host']):
                self.c.workers.save(row)
                with invocation_lock(self.c.memory.control, memory=self.c.memory), self.assertRaises(ADPError):
                    self.c.workers.retire(row)
                self.assertEqual(self.c.memory.inspect(), state)
        self.c.workers.save(original)
        from dataclasses import replace
        absent = observe(original['request']['id'])
        for status in (RuntimeStatus.RUNNING, RuntimeStatus.UNKNOWN):
            with self.subTest(runtime=status), patch.object(self.runtime, 'observe', return_value=replace(absent, status=status)):
                with invocation_lock(self.c.memory.control, memory=self.c.memory), self.assertRaises(ADPError):
                    self.c.workers.retire(original)
                self.assertEqual(self.c.memory.inspect(), state)
        self.assertEqual(self.requests, [])

    def test_foreign_permit_source_owner_and_cas_preserve_fence(self):
        worker = self.interrupted_retirement(False)
        original = deepcopy(self.before[0])
        self.c.workers.save(original)
        state = self.c.memory.inspect()
        foreign = deepcopy(original)
        foreign['permit']['token'] = 'f' * 64
        with invocation_lock(self.c.memory.control, memory=self.c.memory), self.assertRaises(ADPError):
            self.c.workers.retire(foreign)
        self.c.workers.save(foreign)
        with invocation_lock(self.c.memory.control, memory=self.c.memory), self.assertRaises(ADPError):
            self.c.workers.retire(foreign)
        self.c.workers.save(original)
        source = (self.a / 'product').read_text()
        (self.a / 'product').write_text(source + 'unadmitted edit')
        with invocation_lock(self.c.memory.control, memory=self.c.memory), self.assertRaises(ADPError):
            self.c.workers.retire(original)
        (self.a / 'product').write_text(source)
        self.assertEqual(self.c.memory.inspect(), state)
        # The real Memory._start rejects changed physical ownership/expected ref;
        # this retained control additionally proves retirement does not swallow it.
        with patch.object(self.c.memory, '_start', side_effect=ADPError('Changed owner/CAS')):
            with invocation_lock(self.c.memory.control, memory=self.c.memory), self.assertRaises(ADPError):
                self.c.workers.retire(original)
        self.assertEqual(self.c.memory.inspect(), state)
        self.assertEqual(self.requests, [])

    def test_expired_reservation_settlement_preserves_terminal_guard(self):
        worker = self.interrupted_retirement(False)
        self.now += 4000
        self.c = self.resume()
        row = self.c.workers.records()[0]
        self.assertEqual(row['phase'], 'RETIRED')
        state = self.c.memory.inspect()
        guard = state['state']['progress_guard']['requirements'][row['requirement']]
        self.assertEqual(guard['mode'], 'unsafe')
        self.assertIsNone(guard['active'])
        self.assertIsNone(row['observation'])
        self.assertEqual(self.requests, [])

    def test_native_starting_receipt_and_orphan_stop_are_not_absence(self):
        self.interrupted_retirement(False)
        worker = deepcopy(self.before[0])
        self.c.workers.save(worker)
        state = self.c.memory.inspect()
        from adp.discovery_schema import digest
        from adp.personal_storage import create_private
        create_private(self.runtime.directory)
        request = worker['request']
        self.runtime._save(request['id'], {'host': self.runtime.host,
            'request_digest': digest(request), 'status': 'STARTING', 'pid': None,
            'context': None, 'result': None, 'elapsed': 0, 'stopped': None})
        self.assertEqual(self.runtime.observe(request['id']).status, RuntimeStatus.UNKNOWN)
        with invocation_lock(self.c.memory.control, memory=self.c.memory), self.assertRaises(ADPError):
            self.c.workers.retire(worker)
        self.assertEqual(self.c.memory.inspect(), state)
        # Disposable injected receipt only; no process was created.
        self.runtime._path(request['id']).unlink()
        (self.runtime.directory / (request['id'] + '.stop.json')).write_text('{}')
        with invocation_lock(self.c.memory.control, memory=self.c.memory), self.assertRaises(ADPError):
            self.c.workers.retire(worker)
        self.assertEqual(self.c.memory.inspect(), state)
        self.assertEqual(self.requests, [])

    def test_actual_local_owner_change_refuses_retirement(self):
        self.interrupted_retirement(False)
        worker = deepcopy(self.before[0])
        self.c.workers.save(worker)
        state = self.c.memory.inspect()
        import json
        owner = self.c.memory.control / 'owner.json'
        changed = json.loads(owner.read_text())
        changed['secret'] = 'f' * 64
        owner.write_text(json.dumps(changed))
        with self.assertRaises(ADPError):
            with invocation_lock(self.c.memory.control, memory=self.c.memory):
                self.c.workers.retire(worker)
        after = self.c.memory.inspect()
        self.assertEqual(after['checkpoint'], state['checkpoint'])
        self.assertEqual(after['tasks'], state['tasks'])
        self.assertFalse(after['local_owner'])
        self.assertEqual(self.requests, [])

    def test_actual_expected_old_change_refuses_original_settlement(self):
        self.interrupted_retirement(False)
        worker = deepcopy(self.before[0])
        self.c.workers.save(worker)
        state = self.c.memory.inspect()
        checkpoint = self.c.memory._checkpoint
        def competing(head, canonical, tasks, **kwargs):
            # A real different checkpoint wins the CAS in this disposable store.
            old_state, old_tasks = self.c.memory._read_ref(head)
            checkpoint(head, old_state, old_tasks)
            return checkpoint(head, canonical, tasks, **kwargs)
        with invocation_lock(self.c.memory.control, memory=self.c.memory), patch.object(
                self.c.memory, '_checkpoint', side_effect=competing), self.assertRaises(ADPError):
            self.c.workers.retire(worker)
        after = self.c.memory.inspect()
        self.assertNotEqual(after['checkpoint'], state['checkpoint'])
        self.assertEqual(after['tasks'], state['tasks'])
        self.assertEqual(after['state']['progress_guard'], state['state']['progress_guard'])
        self.assertEqual(self.c.workers.records(_observation_only=True)[0]['phase'], 'RETIRING')
        self.assertEqual(self.requests, [])

    def test_same_host_foreign_empty_runtime_directory_cannot_prove_absence(self):
        self.interrupted_retirement(False)
        worker = deepcopy(self.before[0])
        self.c.workers.save(worker)
        state = self.c.memory.inspect()
        foreign = CodexExecRuntime(self.personal.state / 'foreign-empty-runtime')
        self.assertEqual(foreign.host, self.runtime.host)
        self.assertEqual(foreign.observe(worker['request']['id']).status, RuntimeStatus.NOT_STARTED)
        self.c.runtime = foreign
        with invocation_lock(self.c.memory.control, memory=self.c.memory), self.assertRaises(ADPError):
            self.c.workers.retire(worker)
        self.assertEqual(self.c.memory.inspect(), state)
        self.assertEqual(self.requests, [])

    def test_status_uses_qualified_absence_after_first_read_failure(self):
        self.race()
        read = self.runtime._read
        calls = 0
        def transient(identity):
            nonlocal calls
            calls += 1
            if calls == 1:
                raise ADPError('Controlled one-read receipt failure')
            return read(identity)
        with patch.object(self.runtime, '_read', side_effect=transient):
            status = self.c.status()
        worker = status['workers'][0]
        self.assertEqual(worker['accounting'], 'SETTLED_NONEXECUTION')
        self.assertEqual(worker['runtime_status'], 'NOT_STARTED')
        self.assertIsNone(worker['verdict'])
        self.assertIsNone(worker['stopped'])

    def test_advance_and_continuation_do_not_request_nonexistent_result(self):
        worker = self.race()
        from adp.discovery_schema import digest
        from adp.personal_continuation import _subject
        from adp.personal_product_review import ProductCoordinator
        from adp.personal_runner import AdvanceSelection
        self.c = ProductCoordinator(self.personal, self.transport, None, runtime=self.runtime, clock=lambda: self.now)
        state = self.c.memory.inspect()
        with invocation_lock(self.c.memory.control, memory=self.c.memory) as lease:
            current, subject = _subject(self.c)
            self.assertEqual(subject['workers'], digest([worker]))
            advanced = self.c._advance_selected(AdvanceSelection((), stop_after='RUN'), {}, None, lease, None)
        self.assertEqual((advanced['status'], advanced['result']), ('NOT_DELEGATED', 'RUN'))
        self.assertEqual(self.c.memory.inspect(), state)
        _, reviewed = self.c.invocation()
        with self.assertRaises(PersonalBlocked) as exhausted:
            self.c.run(reviewed=reviewed, authorized=True)
        self.assertEqual(exhausted.exception.reason, 'CONTRACT_JUDGMENT_BUDGET_EXHAUSTED')
        self.assertEqual(self.c.memory.inspect(), state)
        self.assertEqual(self.requests, [])


from personal_track_fixtures import TrackFixture


class UnlaunchedTrackTests(TrackFixture):
    race = UnlaunchedRetirementTests.race
    setup_race = TrackFixture.enroll_track

    def test_retired_original_cancellation_is_settled_track_history(self):
        worker = self.race()
        _, reviewed = self.c.invocation('cancel')
        self.assertEqual(self.c.run(reviewed=reviewed, authorized=True, operation='cancel')['status'], 'CANCELLED')
        status = self.track.status(transport=self.transport)
        self.assertIn('CANCELLED', str(status))
        self.assertIsNone(status[0]['next_issue'])
        self.assertEqual(self.requests, [])
        self.assertEqual(self.c.workers.records()[0]['request'], worker['request'])
