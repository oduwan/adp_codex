"""General owner's terminal labels and consumed dispatch gaps stay fenced."""
from dataclasses import replace
import unittest
from types import SimpleNamespace

from adp.execution_types import Role, RuntimeObservation, RuntimeStatus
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
        def missing_stop(request):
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
        def lost_receipt(request):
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
