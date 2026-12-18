"""Shared Forensic attempts through actual Conductor/M1/M2/M3 consumers.

Runtime participants and provider decisions are controlled; no live model,
remote mutation, accepted product PASS or semantic plan is seeded by the test.
"""
from copy import deepcopy
from dataclasses import replace
import unittest
from unittest.mock import patch

from adp.discovery_schema import digest
from adp.execution_memory import invocation_lock
from adp.execution_types import RuntimeObservation, RuntimeStatus
from adp.guard_types import Action, ActionKind, DecisionKind, Outcome
from adp.runtime_limits import clock_domain, clock_identity
from adp.schema import key
from execution_fixtures import ExecutionFixture, FixtureRuntime


class ForensicRuntime(FixtureRuntime):
    def __init__(self):
        super().__init__()
        self.failures = 0
        self.unknown = False
        self.report_outcome = Outcome.PASS
        self.bounds = {}

    def dispatch(self, request, *, dispatch_clock=None):
        assert dispatch_clock is not None and dispatch_clock['kind'] == 'WORKER'
        self.bounds[request.id] = deepcopy(dispatch_clock)
        if self.failures or self.unknown:
            self.dispatch_count += 1
            self.requests[request.id] = request
            stopped = not self.unknown
            observed = RuntimeObservation(request.id, self.host,
                RuntimeStatus.TIMEOUT if stopped else RuntimeStatus.UNKNOWN,
                'fixture-context:' + request.id if stopped else None, None,
                'fixture:original-forensic:' + request.id, 1, digest(request), stopped=stopped)
            self.observations[request.id] = observed
            self.failures = max(0, self.failures - 1)
            return observed
        observed = super().dispatch(request)
        if self.report_outcome != Outcome.PASS:
            observed = replace(observed, result=replace(observed.result, outcome=self.report_outcome))
            self.observations[request.id] = observed
        return observed


class ForensicJournalTests(ExecutionFixture):
    def setUp(self, *, seconds=300):
        super().setUp()
        self.runtime = ForensicRuntime()
        self.authority.runtime = self.runtime
        self.conductor.runtime = self.runtime
        self.admission = replace(self.admissions[0], seconds=seconds)
        generation = self.memory.observation()['state']['generation']
        with invocation_lock(self.memory.control):
            self.conductor._admit(self.admission, self.readiness.observe(), generation)
        self.identifier = self.conductor._requirement(self.admission)
        self.clock_step('admit', dict(allowance_ms=1800000))
        clock = self.task()['execution_clock']
        import time
        domain, at = clock_domain(), int(time.monotonic() * 1000)
        self.clock_step('start', dict(identity=clock_identity(clock, domain, at), domain=domain,
            at_ms=at, limit_ms=1800000, recovery_ms=1000))
        # Three controlled failed evaluations enter the real semantic gate.
        for index in range(3):
            action = Action('fixture:product-evaluation', ActionKind.CHECK, 'evaluation:' + str(index), seconds=5)
            logical = digest(dict(evaluation=index))
            proof = self.authority.grant(purpose='logical-stage', subject=self.guard.logical_stage_subject(
                self.admission.task_id, self.identifier, logical, action))
            permit = self.guard.begin(self.admission.task_id, self.identifier, action,
                logical_step=logical, stage_evidence=proof)
            facts = dict(attempt=permit.token, logical_step=logical, predecessor=None, dispatch='DISPATCHED',
                stop='STOPPED', result='fixture:failed-evaluation:' + str(index), effect='NONE', verdict='FAIL',
                outcome='FAIL', evidence=['fixture:failed-evaluation:' + str(index)], observed_at=self.now,
                stopped_at=None, stop_clock=None, elapsed_ms=0, risk=None)
            proof = self.authority.grant(purpose='settlement', subject=self.guard.settlement_subject(
                self.admission.task_id, self.identifier, permit, facts))
            self.guard.settle(self.admission.task_id, self.identifier, permit, facts, proof)
        self.before_counters = deepcopy(self.item()['counters'])

    def task(self):
        return self.memory.observation()['tasks'][key(self.admission.task_id)]

    def item(self):
        return self.guard._snapshot(self.admission.task_id, self.identifier)[2]

    def jobs(self):
        return self.conductor._task(self.admission)['jobs']

    def clock_step(self, operation, operands):
        proof = self.authority.grant(purpose='task-clock/' + operation,
            subject=self.guard.clock_subject(self.admission.task_id, operation, operands))
        return self.guard.task_clock(self.admission.task_id, operation, operands, proof)

    def drive(self):
        return self.conductor.run((self.admission,), maximum_parallel=1, authorized=True)

    def test_timeout_successor_keeps_one_semantic_request_and_original_facts(self):
        self.runtime.failures = 1
        first = self.drive()
        self.assertEqual(first['tasks'][self.admission.task_id]['status'], 'FORENSIC_INTERRUPTED', first)
        request = deepcopy(self.item()['request'])
        first_job = next(iter(self.jobs().values()))
        first_facts = deepcopy(self.conductor._worker_facts(self.admission, first_job))
        self.assertEqual((first_facts['outcome'], first_facts['verdict'], first_facts['stop']), ('TIMEOUT', None, 'STOPPED'))
        self.assertEqual(self.item()['last']['settlement']['lineage']['ordinal'], 1)
        self.assertEqual(self.task()['assignments'][next(iter(self.jobs()))]['result']['outcome'], 'UNKNOWN')
        second = self.drive()
        self.assertEqual(second['tasks'][self.admission.task_id]['status'], 'FORENSIC_REVIEWED', second)
        self.assertEqual(self.runtime.dispatch_count, 2)
        jobs = sorted(self.jobs().values(), key=lambda j:j['seed']['predecessor'] is not None)
        self.assertEqual(jobs[1]['seed']['predecessor'], jobs[0]['permit']['token'])
        self.assertEqual(self.item()['forensic_round'], 1)
        self.assertEqual(self.item()['request'], request)
        self.assertEqual(self.item()['counters'], self.before_counters)
        self.assertEqual(self.item()['last']['settlement']['lineage']['ordinal'], 2)
        self.assertEqual(self.conductor._worker_facts(self.admission, jobs[0]), first_facts)
        self.assertEqual(self.task()['execution_clock']['allowance_ms'], 1800000)

    def test_three_operational_attempts_exhaust_without_new_round_or_fourth_assignment(self):
        self.runtime.failures = 3
        for _ in range(3):self.drive()
        self.assertEqual(self.runtime.dispatch_count, 3)
        self.assertEqual(len(self.jobs()), 3)
        self.assertEqual(self.item()['forensic_round'], 1)
        self.assertIsNone(self.item()['plan'])
        self.assertEqual(self.guard.inspect(self.admission.task_id, self.identifier).kind, DecisionKind.OPERATOR_DECISION_REQUIRED)
        before = self.memory.observation()
        last = self.drive()
        self.assertEqual(last['tasks'][self.admission.task_id]['status'], 'BLOCKED', last)
        self.assertEqual(self.memory.observation(), before)
        self.assertEqual(self.runtime.dispatch_count, 3)

    def test_lost_guard_admission_reply_adopts_exact_seed_and_permit(self):
        begin = self.guard.begin_forensic
        def lost(*args, **kwargs):
            begin(*args, **kwargs)
            raise OSError('Controlled Guard admission reply loss')
        with patch.object(self.guard, 'begin_forensic', side_effect=lost):self.drive()
        seed = next(iter(self.jobs().values()))
        active = deepcopy(self.item()['active'])
        self.assertIsNone(seed['permit'])
        self.assertEqual(self.runtime.dispatch_count, 0)
        result = self.drive()
        self.assertEqual(result['tasks'][self.admission.task_id]['status'], 'FORENSIC_REVIEWED', result)
        self.assertEqual(len(self.jobs()), 1)
        self.assertEqual(next(iter(self.jobs().values()))['permit']['token'], active['id'])
        self.assertEqual(self.item()['last']['settlement']['lineage']['ordinal'], 1)
        self.assertEqual(self.runtime.dispatch_count, 1)

    def test_canonical_settlement_reply_gap_adopts_original_facts_after_time_advances(self):
        change = self.conductor.journal.change
        def interrupted(callback):
            if callback.__name__ == 'project_fact':raise OSError('Controlled owner projection interruption')
            return change(callback)
        with patch.object(self.conductor.journal, 'change', side_effect=interrupted):self.drive()
        first = next(iter(self.jobs().values()))
        self.assertIsNone(first['facts_checkpoint'])
        original = deepcopy(self.item()['last']['settlement'])
        self.now += 50
        with patch.object(self.authority, 'grant', wraps=self.authority.grant) as grants:
            result = self.drive()
        self.assertEqual(result['tasks'][self.admission.task_id]['status'], 'FORENSIC_REVIEWED', result)
        self.assertEqual(self.item()['last']['settlement'], original)
        self.assertEqual(self.runtime.dispatch_count, 1)
        self.assertEqual(len(self.jobs()), 1)
        self.assertFalse(any(c.kwargs['purpose'] == 'settlement' for c in grants.call_args_list))

    def test_refused_current_report_grant_keeps_completed_result_for_late_adoption(self):
        self.authority.denied.add('forensic')
        self.drive()
        job = deepcopy(next(iter(self.jobs().values())))
        self.assertEqual(job['status'], 'COMPLETE')
        self.assertIsNone(self.item()['plan'])
        self.now += 1000
        from discovery_fixtures import assessed
        authority = self.readiness.planner.authority
        self.readiness.reviews = lambda snapshots: assessed(snapshots[0], authority,
            scope=self.admission.product_goal, acceptance=self.admission.requirement.acceptance,
            observed_at=self.now, expires_at=self.now + 300)
        self.authority.denied.remove('forensic')
        result = self.drive()
        self.assertEqual(result['tasks'][self.admission.task_id]['status'], 'FORENSIC_REVIEWED', result)
        self.assertEqual(self.runtime.dispatch_count, 1)
        self.assertEqual(next(iter(self.jobs().values())), job)
        self.assertEqual(self.item()['forensic_round'], 1)

    def test_operational_envelope_cannot_supply_a_semantic_report(self):
        self.runtime.report_outcome = Outcome.ERROR
        with patch.object(self.authority, 'grant', wraps=self.authority.grant) as grants:
            first = self.drive()
        self.assertEqual(first['tasks'][self.admission.task_id]['status'], 'FORENSIC_INTERRUPTED', first)
        self.assertFalse(any(c.kwargs['purpose'] == 'forensic' for c in grants.call_args_list))
        self.assertIsNone(self.item()['plan'])
        self.assertEqual(self.item()['forensic_round'], 1)
        self.runtime.report_outcome = Outcome.PASS
        second = self.drive()
        self.assertEqual(second['tasks'][self.admission.task_id]['status'], 'FORENSIC_REVIEWED', second)
        self.assertEqual(self.runtime.dispatch_count, 2)
        self.assertEqual(self.item()['forensic_round'], 1)

    def test_existing_unknown_stop_stays_on_original_attempt_without_churn_or_relaunch(self):
        self.runtime.unknown = True
        first = self.drive()
        self.assertEqual(first['status'], 'UNKNOWN', first)
        active = deepcopy(self.item()['active'])
        before = self.memory.observation()
        self.now += 10
        second = self.drive()
        self.assertEqual(second['status'], 'UNKNOWN', second)
        self.assertEqual(self.item()['active'], active)
        self.assertEqual(self.memory.observation(), before)
        self.assertEqual(self.runtime.dispatch_count, 1)
        self.assertEqual(len(self.jobs()), 1)
        self.assertEqual(self.item()['forensic_round'], 1)

    def test_user_source_change_before_dispatch_is_nonexecution_not_worker_contamination(self):
        request = self.guard.request_forensic(self.admission.task_id, self.identifier)
        generation = self.memory.observation()['state']['generation']
        with invocation_lock(self.memory.control):
            self.conductor._job(self.admission, 'FORENSIC', generation, forensic=request)
        product = self.projects['one'].root / 'product.py'
        product.write_text('operator-owned bytes\n')
        result = self.drive()
        self.assertEqual(result['tasks'][self.admission.task_id]['status'], 'BLOCKED', result)
        facts = self.item()['last']['settlement']['facts']
        self.assertEqual((facts['dispatch'], facts['stop'], facts['risk']), ('NOT_DISPATCHED', 'NOT_STARTED', None))
        self.assertEqual(self.runtime.dispatch_count, 0)
        self.assertEqual(product.read_text(), 'operator-owned bytes\n')
        self.assertNotEqual(self.guard.inspect(self.admission.task_id, self.identifier).kind, DecisionKind.STOP_UNSAFE)

    def test_refused_unadmitted_seed_is_retired_without_spending_a_physical_attempt(self):
        self.authority.denied.add('forensic-attempt')
        first = self.drive()
        self.assertEqual(first['tasks'][self.admission.task_id]['status'], 'BLOCKED', first)
        assignment_id, job = next(iter(self.jobs().items()))
        self.assertEqual((job['status'], job['permit']), ('COMPLETE', None))
        self.assertEqual(self.task()['assignments'][assignment_id]['status'], 'incomplete')
        self.assertEqual(self.runtime.dispatch_count, 0)
        self.authority.denied.remove('forensic-attempt')
        second = self.drive()
        self.assertEqual(second['tasks'][self.admission.task_id]['status'], 'FORENSIC_REVIEWED', second)
        self.assertEqual(self.runtime.dispatch_count, 1)
        self.assertEqual(self.item()['last']['settlement']['lineage']['ordinal'], 1)
        self.assertEqual(self.item()['forensic_round'], 1)
        self.assertEqual(len(self.jobs()), 2)  # Original unadmitted seed remains visible.

    def test_unadmitted_seed_retirement_cannot_cancel_an_admitted_attempt_or_interrupted_delivery(self):
        from adp.errors import ADPError
        from adp.schema import encode
        from adp.storage import atomic, temporary_slot
        request = self.guard.request_forensic(self.admission.task_id, self.identifier)
        generation = self.memory.observation()['state']['generation']
        with patch.object(self.conductor, '_reserve_seed', side_effect=OSError('Controlled before admission')):
            with self.assertRaises(OSError):self.conductor._job(self.admission, 'FORENSIC', generation, forensic=request)
        assignment_id, job = next(iter(self.jobs().items()))
        before = self.memory.observation()
        path = temporary_slot(self.memory.inbox / (key(assignment_id) + '.json'))
        atomic(path, encode(dict(untrusted='interrupted delivery')))
        self.assertEqual(self.memory.observation()['health'], 'RECOVERY_REQUIRED')
        with self.assertRaisesRegex(ADPError, '^Canonical memory requires initialization or exact recovery$'):
            self.conductor.journal.cancel_unadmitted_job(self.admission.task_id, self.identifier, assignment_id, job)
        self.assertEqual(path.read_bytes(), encode(dict(untrusted='interrupted delivery')))
        path.unlink()
        self.assertEqual(self.memory.observation(), before)
        original_seed = deepcopy(job)
        self.conductor._reserve_seed(self.admission, assignment_id, job)
        with self.assertRaisesRegex(ADPError, 'admission is unresolved'):
            self.conductor.journal.cancel_unadmitted_job(self.admission.task_id, self.identifier, assignment_id, original_seed)
        self.assertIsNotNone(self.item()['active'])
        self.assertEqual(self.runtime.dispatch_count, 0)

    def test_missing_runtime_after_canonical_settlement_keeps_stop_but_cannot_accept_a_report(self):
        change = self.conductor.journal.change
        def interrupted(callback):
            if callback.__name__ == 'project_fact':raise OSError('Controlled lost projection')
            return change(callback)
        with patch.object(self.conductor.journal, 'change', side_effect=interrupted):self.drive()
        original = deepcopy(self.item()['last']['settlement'])
        self.runtime.observations.clear()
        second = self.drive()
        self.assertEqual(second['tasks'][self.admission.task_id]['status'], 'BLOCKED', second)
        self.assertEqual(self.item()['last']['settlement'], original)
        self.assertIsNotNone(next(iter(self.jobs().values()))['facts_checkpoint'])
        self.assertIsNone(self.item()['plan'])
        self.assertEqual(self.runtime.dispatch_count, 1)

    def test_native_timeout_retains_authentic_original_domain_timing_after_reboot(self):
        from adp.codex_runtime import CodexExecRuntime
        from adp.config import load_json
        native_fixture = ForensicJournalTests('runTest')
        native_fixture.setUp(seconds=1);self.addCleanup(native_fixture.doCleanups)
        f = native_fixture
        command = f.base / 'controlled-forensic'
        command.write_text("#!/usr/bin/env python3\nimport sys,json,time,os\n"
            "if '--version' in sys.argv:print('controlled-native');sys.exit(0)\n"
            "if '--help' in sys.argv:print('--json --output-schema --ephemeral --ignore-user-config --sandbox');sys.exit(0)\n"
            "sys.stdin.read()\nprint(json.dumps({'type':'thread.started','thread_id':'controlled:'+str(os.getpid())}),flush=True)\n"
            "time.sleep(20)\n")
        command.chmod(0o700)
        f.runtime = CodexExecRuntime(f.base / 'native-runtime', executable=str(command))
        f.authority.runtime = f.conductor.runtime = f.runtime
        settle = f.guard.settle
        def rebooted_parent(*args, **kwargs):
            with patch('adp.runtime_limits.clock_domain', return_value='e' * 64):return settle(*args, **kwargs)
        close = f.conductor._close_clock
        interrupted = {}
        def rebooted_close(admission):
            interrupted.update(f.task()['execution_clock']['open'])
            with patch('adp.runtime_limits.clock_domain', return_value='e' * 64):return close(admission)
        with patch.object(f.guard, 'settle', side_effect=rebooted_parent), patch.object(f.conductor,'_close_clock',side_effect=rebooted_close):
            result = f.drive()
        self.assertEqual(result['tasks'][f.admission.task_id]['status'], 'FORENSIC_INTERRUPTED', result)
        job = next(iter(f.jobs().values()))
        facts = f.conductor._worker_facts(f.admission, job)
        record = load_json(f.runtime.directory / (job['request_id'] + '.json'))
        self.assertEqual((facts['stop'], facts['outcome'], facts['risk']), ('STOPPED', 'TIMEOUT', None))
        self.assertEqual(facts['stop_clock'], record['stop_clock'])
        self.assertEqual(facts['elapsed_ms'], record['elapsed_ms'])
        known = facts['stop_clock']['observed_ms'] - interrupted['started_ms']
        self.assertGreaterEqual(interrupted['observed_ms'], known)
        recovered = f.task()['execution_clock']
        self.assertIsNone(recovered['open'])
        self.assertGreaterEqual(recovered['charged_ms'], known)
        self.assertLess(recovered['charged_ms'], recovered['allowance_ms'])
        self.assertEqual(len(f.jobs()), 1)
        self.assertEqual(f.item()['forensic_round'], 1)

    def test_unavailable_runtime_reader_cannot_strand_canonical_fact_projection(self):
        change = self.conductor.journal.change
        def interrupted(callback):
            if callback.__name__ == 'project_fact':raise OSError('Controlled lost projection')
            return change(callback)
        with patch.object(self.conductor.journal, 'change', side_effect=interrupted):self.drive()
        original = deepcopy(self.item()['last']['settlement'])
        self.assertIsNone(next(iter(self.jobs().values()))['facts_checkpoint'])
        with patch.object(self.runtime, 'observe', side_effect=OSError('Controlled native reader unavailable')):
            second = self.drive()
        self.assertEqual(second['status'], 'UNKNOWN', second)
        job = next(iter(self.jobs().values()))
        self.assertIsNotNone(job['facts_checkpoint'])
        self.assertEqual(self.conductor._worker_facts(self.admission, job), original['facts'])
        self.assertEqual(self.item()['last']['settlement'], original)
        self.assertIsNone(self.item()['plan'])
        self.assertEqual(self.runtime.dispatch_count, 1)
        third = self.drive()  # Original evidence becomes readable; no new execution.
        self.assertEqual(third['tasks'][self.admission.task_id]['status'], 'FORENSIC_REVIEWED', third)
        self.assertEqual(self.item()['last']['settlement'], original)
        self.assertEqual(self.runtime.dispatch_count, 1)
        assignment_id, completed = next(iter(self.jobs().items()))
        before = self.memory.observation()
        with invocation_lock(self.memory.control):self.conductor._settle_worker(self.admission, assignment_id, completed)
        self.assertEqual(self.memory.observation(), before)

    def test_submitted_missing_runtime_binding_stays_unknown_until_original_stop_is_proven(self):
        self.runtime.unknown = True
        dispatch = self.runtime.dispatch
        def missing_after_submission(request, **kwargs):
            job = next(j for j in self.jobs().values() if j['request_id'] == request.id)
            self.assertEqual((job['status'], job['dispatch_state']), ('RUNNING', 'SUBMITTED'))
            dispatch(request, **kwargs)
            del self.runtime.observations[request.id]
            return self.runtime.observe(request.id)  # Actual absent-record shape: no digest or stop proof.
        with patch.object(self.runtime, 'dispatch', side_effect=missing_after_submission):first = self.drive()
        self.assertEqual(first['status'], 'UNKNOWN', first)
        assignment_id, job = next(iter(self.jobs().items()))
        active = deepcopy(self.item()['active'])
        self.assertIsNotNone(active)
        self.assertEqual((active['facts']['dispatch'], active['facts']['stop'], active['facts']['outcome']),
            ('UNKNOWN', 'UNKNOWN', 'UNKNOWN'))
        self.assertEqual(active['id'], job['permit']['token'])
        self.assertEqual(active['lineage']['ordinal'], 1)
        self.assertEqual(job['status'], 'RUNNING')
        self.assertEqual(self.task()['assignments'][assignment_id]['status'], 'pending')
        request = deepcopy(self.item()['request'])
        before = self.memory.observation()
        self.now += 10
        second = self.drive()
        self.assertEqual(second['status'], 'UNKNOWN', second)
        self.assertEqual(self.memory.observation(), before)
        self.assertEqual((self.runtime.dispatch_count, len(self.jobs()), self.item()['forensic_round']), (1, 1, 1))
        self.runtime.observations[job['request_id']] = RuntimeObservation(job['request_id'], self.runtime.host,
            RuntimeStatus.TIMEOUT, 'fixture-context:' + job['request_id'], None,
            'fixture:original-stopped:' + job['request_id'], 1, job['request_digest'], stopped=True)
        third = self.drive()
        self.assertEqual(third['tasks'][self.admission.task_id]['status'], 'FORENSIC_INTERRUPTED', third)
        settled = self.item()['last']['settlement']
        self.assertEqual(settled['facts']['attempt'], active['id'])
        self.assertEqual((settled['facts']['dispatch'], settled['facts']['stop'], settled['facts']['outcome']),
            ('DISPATCHED', 'STOPPED', 'TIMEOUT'))
        self.assertEqual(settled['lineage'], active['lineage'])
        self.assertEqual(self.item()['request'], request)
        self.assertEqual(self.item()['counters'], self.before_counters)
        self.assertEqual(self.jobs()[assignment_id]['receipt'], 'fixture:original-stopped:' + job['request_id'])
        self.assertEqual((self.runtime.dispatch_count, len(self.jobs()), self.item()['forensic_round']), (1, 1, 1))

    def test_recovered_pointer_still_projects_original_stopped_failure_metadata_before_delivery(self):
        self.runtime.failures = 1
        dispatch, change = self.runtime.dispatch, self.conductor.journal.change
        def measured_failure(request, **kwargs):
            observed = replace(dispatch(request, **kwargs), samples=3, payload_bytes=271)
            self.runtime.observations[request.id] = observed
            return observed
        def interrupted(callback):
            if callback.__name__ == 'project_fact':raise OSError('Controlled original failure projection loss')
            return change(callback)
        with patch.object(self.runtime, 'dispatch', side_effect=measured_failure), \
                patch.object(self.conductor.journal, 'change', side_effect=interrupted):self.drive()
        assignment_id, original_job = next(iter(self.jobs().items()))
        self.assertIsNone(original_job['facts_checkpoint'])
        self.assertEqual(original_job['receipt'], 'runtime:pending')
        original_settlement = deepcopy(self.item()['last']['settlement'])
        observation = self.runtime.observe(original_job['request_id'])
        self.assertEqual((observation.status, observation.result, observation.stopped), (RuntimeStatus.TIMEOUT, None, True))
        request = deepcopy(self.item()['request'])
        allowance = self.task()['execution_clock']['allowance_ms']
        with patch.object(self.runtime, 'observe', side_effect=OSError('Controlled native reader unavailable')):
            unavailable = self.drive()
        self.assertEqual(unavailable['status'], 'STOPPED', unavailable)
        self.assertFalse(unavailable['background_work'])
        pointer_job = self.jobs()[assignment_id]
        self.assertIsNotNone(pointer_job['facts_checkpoint'])
        self.assertEqual(pointer_job['receipt'], 'runtime:pending')
        self.assertEqual(self.item()['last']['settlement'], original_settlement)
        missing = RuntimeObservation(original_job['request_id'], self.runtime.host,
            RuntimeStatus.NOT_STARTED, None, None, 'fixture:not-started', 0)
        with patch.object(self.runtime, 'observe', return_value=missing):absent = self.drive()
        self.assertEqual(absent['status'], 'STOPPED', absent)
        self.assertFalse(absent['background_work'])
        self.assertEqual(self.jobs()[assignment_id], pointer_job)
        self.assertEqual(self.task()['assignments'][assignment_id]['status'], 'pending')
        self.assertEqual(self.item()['last']['settlement'], original_settlement)
        self.now += 10
        with patch.object(self.authority, 'grant', wraps=self.authority.grant) as grants:
            restored = self.drive()
            self.assertEqual(restored['tasks'][self.admission.task_id]['status'], 'FORENSIC_INTERRUPTED', restored)
            job = self.jobs()[assignment_id]
            self.assertEqual((job['status'], job['result']), ('COMPLETE', None))
            self.assertEqual((job['receipt'], job['elapsed'], job['used_samples'], job['used_bytes'], job['context']),
                (observation.receipt, observation.elapsed_seconds, observation.samples, observation.payload_bytes, observation.context_id))
            self.assertEqual(job['facts_checkpoint'], pointer_job['facts_checkpoint'])
            assignment = self.task()['assignments'][assignment_id]
            self.assertEqual(assignment['status'], 'accepted')
            self.assertEqual(assignment['result']['evidence'], [observation.receipt])
            self.assertEqual(assignment['result']['outcome'], 'UNKNOWN')
            self.assertEqual(self.item()['last']['settlement'], original_settlement)
            self.assertEqual(self.item()['request'], request)
            self.assertEqual(self.item()['counters'], self.before_counters)
            self.assertEqual((self.runtime.dispatch_count, len(self.jobs()), self.item()['forensic_round']), (1, 1, 1))
            before = self.memory.observation()
            with invocation_lock(self.memory.control):
                self.conductor._settle_worker(self.admission, assignment_id, job)
                self.conductor._finish_forensic_failure(self.admission, assignment_id, job)
            self.assertEqual(self.memory.observation(), before)
        self.assertFalse(any(c.kwargs['purpose'] == 'settlement' for c in grants.call_args_list))
        successor = self.drive()
        self.assertEqual(successor['tasks'][self.admission.task_id]['status'], 'FORENSIC_REVIEWED', successor)
        self.assertEqual((self.runtime.dispatch_count, len(self.jobs()), self.item()['forensic_round']), (2, 2, 1))
        self.assertEqual(self.jobs()[assignment_id], job)
        self.assertEqual(self.conductor._worker_facts(self.admission, job), original_settlement['facts'])
        child = next(j for aid, j in self.jobs().items() if aid != assignment_id)
        self.assertEqual(child['seed']['predecessor'], original_job['permit']['token'])
        self.assertEqual(self.item()['last']['settlement']['lineage']['ordinal'], 2)
        self.assertEqual(self.item()['request'], request)
        self.assertEqual(self.item()['counters'], self.before_counters)
        self.assertEqual(self.task()['execution_clock']['allowance_ms'], allowance)
