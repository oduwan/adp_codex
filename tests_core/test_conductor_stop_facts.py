"""General owner's terminal labels and consumed dispatch gaps stay fenced."""
from dataclasses import replace
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from adp.errors import ADPError
from adp.execution_types import Role, RuntimeObservation, RuntimeStatus
from adp.schema import key
import execution_fixtures as fixtures


class ConductorStopFactTests(unittest.TestCase):
    def setUp(self):
        self.f = fixtures.ExecutionFixture("runTest")
        self.f.setUp();self.addCleanup(self.f.doCleanups)
        self.c, self.runtime = self.f.conductor, self.f.runtime

    def test_terminal_status_without_stop_proof_is_unknown_for_each_runtime_label(self):
        request = "b" * 64
        self.c._launched.add(request)
        for status in (RuntimeStatus.COMPLETED, RuntimeStatus.CANCELLED, RuntimeStatus.TIMEOUT,
                RuntimeStatus.NOT_STARTED, RuntimeStatus.UNSUPPORTED_RUNTIME):
            self.runtime.observations[request] = RuntimeObservation(request, self.runtime.host, status, None, None,
                "fixture:unproven-terminal-label", 0, stopped=None)
            self.assertEqual(self.c._quiesce(self.f.admissions), [request], status)

    def test_positive_stopped_operational_status_is_quiescent_without_inventing_result(self):
        request = "b" * 64
        self.c._launched.add(request)
        for status in (RuntimeStatus.CANCELLED, RuntimeStatus.TIMEOUT):
            self.runtime.observations[request] = RuntimeObservation(request, self.runtime.host, status, None, None,
                "fixture:positive-stop", 0, stopped=True)
            self.assertEqual(self.c._quiesce(self.f.admissions), [])
            self.assertIsNone(self.runtime.observations[request].result)

    def test_completed_worker_without_positive_stop_never_delivers_or_dispatches_again(self):
        native_dispatch = self.runtime.dispatch
        def missing_stop(request, **kwargs):
            observed = replace(native_dispatch(request), stopped=None)
            self.runtime.observations[request.id] = observed
            return observed
        self.runtime.dispatch = missing_stop
        result = self.c.run(self.f.admissions[:1], maximum_parallel=1, authorized=True)
        self.assertEqual(result["status"], "UNKNOWN")
        self.assertEqual(self.runtime.dispatch_count, 1)
        admission = self.f.admissions[0]
        self.assertEqual(self.c._task(admission)["stage"], "DEVELOP")
        self.assertTrue(all(j["result"] is None for j in self.c._task(admission)["jobs"].values()))
        again = self.c.resume(self.f.admissions[:1], maximum_parallel=1, authorized=True)
        self.assertEqual(again["status"], "UNKNOWN")
        self.assertEqual(self.runtime.dispatch_count, 1)

    def test_submitted_missing_telemetry_never_becomes_prepared_nonlaunch(self):
        native_dispatch = self.runtime.dispatch
        def lost_receipt(request, **kwargs):
            native_dispatch(request)
            del self.runtime.observations[request.id]
            raise OSError("Controlled loss of submitted runtime telemetry")
        self.runtime.dispatch = lost_receipt
        first = self.c.run(self.f.admissions[:1], maximum_parallel=1, authorized=True)
        self.assertEqual(first["status"], "UNKNOWN")
        jobs = self.c._task(self.f.admissions[0])["jobs"]
        self.assertEqual(len(jobs), 1)
        self.assertEqual(next(iter(jobs.values()))["dispatch_state"], "SUBMITTED")
        again = self.c.resume(self.f.admissions[:1], maximum_parallel=1, authorized=True)
        self.assertEqual(again["status"], "UNKNOWN")
        self.assertEqual(self.runtime.dispatch_count, 1)

    def test_new_original_pre_submission_phase_is_distinct_from_missing_submitted_telemetry(self):
        admission = self.f.admissions[0]
        generation = self.f.memory.observation()["state"]["generation"]
        self.c._admit(admission, self.f.readiness.observe(), generation)
        _, job = self.c._job(admission, Role.DEVELOPER, generation)
        self.assertEqual(job["dispatch_state"], "PREPARED")
        self.assertEqual(self.c._quiesce(self.f.admissions[:1]), [])
        self.assertEqual(self.runtime.dispatch_count, 0)

    def test_malformed_stop_observation_never_skips_another_tracked_cancellation(self):
        bad, running = "b" * 64, "c" * 64
        self.c._launched.update((bad, running))
        self.runtime.observations[bad] = SimpleNamespace(status=RuntimeStatus.TIMEOUT, stopped=False)
        self.runtime.observations[running] = RuntimeObservation(running, self.runtime.host, RuntimeStatus.RUNNING, None, None,
            "fixture:running", 0, stopped=False)
        cancelled = []
        def stop(identifier):
            cancelled.append(identifier)
            return RuntimeObservation(identifier, self.runtime.host, RuntimeStatus.CANCELLED, None, None,
                "fixture:positive-cancel", 0, stopped=True)
        self.runtime.cancel = stop
        self.assertEqual(self.c._quiesce(self.f.admissions), [bad])
        self.assertEqual(cancelled, [running])

    def test_cold_unreadable_task_is_unknown_even_without_in_memory_launch_handles(self):
        admission = self.f.admissions[0]
        generation = self.f.memory.observation()["state"]["generation"]
        self.c._admit(admission, self.f.readiness.observe(), generation)
        _, job = self.c._job(admission, Role.DEVELOPER, generation)
        self.c._launched.clear()
        with patch.object(self.c, "_task", side_effect=ADPError("Unreadable owning task")):
            self.assertEqual(self.c._quiesce((admission,)), ["execution:unreadable-worker-state:" + key(admission.task_id)])
        self.assertEqual(self.runtime.dispatch_count, 0)

    def test_handoff_cannot_release_owner_on_unconfirmed_or_foreign_cancel_reply(self):
        admission = self.f.admissions[0]
        generation = self.f.memory.observation()["state"]["generation"]
        self.c._admit(admission, self.f.readiness.observe(), generation)
        aid, job = self.c._job(admission, Role.DEVELOPER, generation)
        self.c.journal.change(lambda execution, state, tasks: execution['tasks'][key(admission.task_id)]['jobs'][aid].update(
            status='RUNNING', dispatch_state='SUBMITTED'))
        running = RuntimeObservation(job['request_id'], self.runtime.host, RuntimeStatus.RUNNING, None, None,
            'fixture:running', 0, job['request_digest'], stopped=False)
        self.runtime.observations[job['request_id']] = running
        for update in (dict(stopped=None), dict(request_id='d' * 64), dict(host='foreign-host'), dict(request_digest='e' * 64)):
            reply = replace(running, status=RuntimeStatus.CANCELLED, stopped=True, **{k:v for k,v in update.items() if k != 'stopped'})
            if 'stopped' in update:reply = replace(reply, stopped=update['stopped'])
            with patch.object(self.runtime, 'cancel', return_value=reply):
                with self.assertRaisesRegex(ADPError, 'stop/binding is unconfirmed'):
                    self.c.handoff(authorized=True)
            self.assertTrue(self.c.memory.observation()['local_owner'])
            self.assertEqual(self.c._task(admission)['jobs'][aid]['status'], 'RUNNING')
