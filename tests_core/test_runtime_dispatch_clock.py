"""Real supervisor and controlled CLI, never a live Codex/model request."""
from copy import deepcopy
from dataclasses import replace
from contextlib import contextmanager
import json
from pathlib import Path
import subprocess
import sys
import time
import unittest
from unittest.mock import patch

from adp.discovery_schema import digest
from adp.errors import ADPError
from adp.execution_types import RuntimeStatus
from adp.runtime_limits import BudgetRefusal, clock_domain
from adp.codex_runtime import CodexExecRuntime
from adp.guard_types import data
from adp.schema import encode
from adp.storage import atomic
import test_execution_runtime as fixtures


class RuntimeDispatchClockTests(unittest.TestCase):
    def setUp(self):
        self.f = fixtures.RuntimeTests("runTest")
        self.f.setUp(); self.addCleanup(self.f.doCleanups)
        self.f.runtime.capabilities()  # Controlled native probe precedes dispatch.

    @staticmethod
    def bound(milliseconds=5000):
        return {"kind": "WORKER", "domain": clock_domain(), "started_ms": int(time.monotonic() * 1000),
            "limit_ms": milliseconds, "limit_source": "ATTEMPT"}

    def test_actual_dispatch_bound_preserves_original_request_digest_and_expired_metadata(self):
        request = replace(self.f.request(), deadline=int(time.time()) - 3600)
        bound = self.bound()
        original = deepcopy(request)
        self.assertEqual(self.f.runtime.dispatch(request, dispatch_clock=bound).status, RuntimeStatus.RUNNING)
        result = self.f.runtime.wait(request.id)
        self.assertEqual(result.status, RuntimeStatus.COMPLETED)
        record = self.f.runtime._read(request.id)
        self.assertEqual(record["request_digest"], digest(original))
        self.assertEqual(record["dispatch_clock"], bound)
        self.assertGreaterEqual(record["elapsed_ms"], 0)
        self.assertEqual(record["stop_clock"]["domain"], bound["domain"])
        self.assertGreaterEqual(record["stop_clock"]["observed_ms"], bound["started_ms"])
        self.assertEqual(request, original)
        self.assertIs(result.stopped, True)
        self.assertEqual(self.f.runtime.observe(request.id), result)

    def test_changed_bound_cannot_dispatch_same_physical_request_again(self):
        request, bound = self.f.request(), self.bound()
        self.f.runtime.dispatch(request, dispatch_clock=bound)
        result = self.f.runtime.wait(request.id)
        with patch("adp.codex_runtime.subprocess.Popen", side_effect=AssertionError("No second process")):
            self.assertEqual(self.f.runtime.dispatch(request, dispatch_clock=bound), result)
            changed = {**bound, "started_ms": bound["started_ms"] + 1}
            with self.assertRaisesRegex(ADPError, "original dispatch clock"):
                self.f.runtime.dispatch(request, dispatch_clock=changed)
            expired_now = (bound["started_ms"] + bound["limit_ms"] + 1000) / 1000
            with patch("time.monotonic", return_value=expired_now):
                self.assertEqual(self.f.runtime.dispatch(request, dispatch_clock=bound), result)

    def test_prepared_receipt_requires_fresh_one_use_launch_capability(self):
        request, bound = self.f.request(), self.bound()
        capability = self.f.runtime.prepare_dispatch(request, bound)
        observed = self.f.runtime.observe(request.id)
        self.assertEqual(observed.status, RuntimeStatus.NOT_STARTED)
        self.assertEqual(observed.request_digest, digest(request))
        self.assertIs(observed.stopped, True)
        cold = CodexExecRuntime(self.f.runtime.directory, executable=str(self.f.command))
        with patch("adp.codex_runtime.subprocess.Popen", side_effect=AssertionError("No cold dispatch")):
            self.assertEqual(cold.dispatch(request, dispatch_clock=bound), observed)
        self.f.runtime.dispatch(request, dispatch_clock=bound, prepared=capability)
        actual = self.f.runtime.wait(request.id)
        self.assertEqual(actual.status, RuntimeStatus.COMPLETED)
        self.assertEqual(self.f.runtime.dispatch(request, dispatch_clock=bound, prepared=capability), actual)

    def test_parent_exit_does_not_lose_supervised_result_or_launch_again(self):
        request, bound = self.f.request(), self.bound()
        code = ("import os,json;from pathlib import Path;from adp.codex_runtime import CodexExecRuntime;"
            "from adp.discovery_schema import typed;from adp.execution_types import WorkerRequest;"
            "r=CodexExecRuntime(Path(" + repr(str(self.f.runtime.directory)) + "),executable=" + repr(str(self.f.command)) + ");"
            "r.dispatch(typed(WorkerRequest,json.loads(" + repr(json.dumps(data(request))) + ")),dispatch_clock=json.loads(" + repr(json.dumps(bound)) + "));os._exit(0)")
        subprocess.run([sys.executable, "-c", code], check=True)
        stop_path = self.f.runtime.directory / (request.id + ".stop.json")
        end = time.monotonic() + 5
        while not stop_path.exists() and time.monotonic() < end:time.sleep(.02)
        with patch("adp.codex_runtime.subprocess.Popen", side_effect=AssertionError("No repeated Worker")):
            observed = self.f.runtime.observe(request.id)
        self.assertEqual(observed.status, RuntimeStatus.COMPLETED)
        self.assertEqual(observed.request_digest, digest(request))
        self.assertIs(observed.stopped, True)
        capture = json.loads(stop_path.read_text())["capture"]
        self.assertTrue(capture["cli_started"])
        self.assertGreater(capture["bytes"], 0)
        self.assertEqual(self.f.runtime.observe(request.id), observed)

    def test_sealed_output_replacement_is_refused(self):
        request, bound = self.f.request(), self.bound()
        self.f.runtime.dispatch(request, dispatch_clock=bound)
        self.f.runtime.wait(request.id)
        output = self.f.runtime.directory / (request.id + ".output")
        raw = output.read_bytes()
        atomic(output, b"x" + raw[1:])
        with self.assertRaisesRegex(ADPError, "differs from stopped receipt"):
            self.f.runtime.observe(request.id)

    def test_mask_restore_failure_after_actual_launch_is_positively_reaped(self):
        from adp.execution_supervisor import launch_mask
        @contextmanager
        def failed_restore():
            with launch_mask():yield
            raise OSError("controlled postlaunch restoration failure")
        request = self.f.request("timeout", 5)
        with patch("adp.execution_supervisor.launch_mask", failed_restore):
            with self.assertRaises(OSError):self.f.runtime.dispatch(request, dispatch_clock=self.bound())
        record = self.f.runtime._read(request.id)
        self.assertGreater(record["pid"], 0)
        self.assertFalse(fixtures._group_alive(record["pid"]))
        self.assertIs(self.f.runtime.observe(request.id).stopped, True)

    def test_cold_timeout_uses_authentic_supervisor_stop_not_parent_observation_time(self):
        request, bound = self.f.request("timeout", 2), self.bound(1000)
        self.f.runtime.dispatch(request, dispatch_clock=bound)
        process, _, _ = self.f.runtime._live.pop(request.id)
        process.wait(timeout=5); process.stdout.close()
        cold = CodexExecRuntime(self.f.runtime.directory, executable=str(self.f.command))
        observed = cold.observe(request.id)
        self.assertEqual(observed.status, RuntimeStatus.TIMEOUT)
        self.assertIs(observed.stopped, True)
        stop = cold._stop_receipt(request.id, cold._read(request.id))
        capture = stop["capture"]
        self.assertGreaterEqual(capture["stopped_ms"], bound["started_ms"] + bound["limit_ms"])
        self.assertEqual(cold.observe(request.id), observed)

    def test_starting_crash_requires_exact_launch_nonce_and_stop(self):
        request, bound = self.f.request(), self.bound()
        self.f.runtime.dispatch(request, dispatch_clock=bound)
        process, _, _ = self.f.runtime._live.pop(request.id)
        process.wait(timeout=5); process.stdout.close()
        record = self.f.runtime._read(request.id)
        record.update(status="STARTING", pid=None, start_time=None)
        self.f.runtime._save(request.id, record)  # Durable state before RUNNING save.
        observed = self.f.runtime.observe(request.id)
        self.assertEqual(observed.status, RuntimeStatus.COMPLETED)
        stop_path = self.f.runtime.directory / (request.id + ".stop.json")
        stop = json.loads(stop_path.read_text())
        stop["capture"]["launch_nonce"] = "0" * 64
        atomic(stop_path, encode(stop))
        with self.assertRaisesRegex(ADPError, "output capture binding"):self.f.runtime.observe(request.id)

    def test_missing_stop_remains_unknown_despite_retained_output(self):
        request, bound = self.f.request(), self.bound()
        self.f.runtime.dispatch(request, dispatch_clock=bound)
        process, _, _ = self.f.runtime._live.pop(request.id)
        process.wait(timeout=5); process.stdout.close()
        (self.f.runtime.directory / (request.id + ".stop.json")).unlink()
        observed = self.f.runtime.observe(request.id)
        self.assertEqual(observed.status, RuntimeStatus.UNKNOWN)
        self.assertIsNot(observed.stopped, True)
        self.assertIsNone(observed.result)

    def test_receipt_write_failure_after_mask_error_still_reaps_actual_supervisor(self):
        from adp.execution_supervisor import launch_mask
        @contextmanager
        def failed_restore():
            with launch_mask():yield
            raise OSError("controlled postlaunch restoration failure")
        original_save = self.f.runtime._save
        launched = []
        def fail_running(identifier, record):
            if record["status"] == RuntimeStatus.RUNNING:
                launched.append(record["pid"])
                raise OSError("controlled running receipt failure")
            return original_save(identifier, record)
        request = self.f.request("timeout", 5)
        with patch("adp.execution_supervisor.launch_mask", failed_restore), patch.object(self.f.runtime, "_save", fail_running):
            with self.assertRaises(OSError):self.f.runtime.dispatch(request, dispatch_clock=self.bound())
        self.assertEqual(len(launched), 1)
        self.assertFalse(fixtures._group_alive(launched[0]))
        self.assertIs(self.f.runtime.observe(request.id).stopped, True)

    def test_captured_result_witness_includes_sealed_output(self):
        request = self.f.request()
        self.f.runtime.dispatch(request, dispatch_clock=self.bound())
        self.f.runtime.wait(request.id)
        capture = {}
        observed = self.f.runtime.observe(request.id, _capture=capture)
        self.assertEqual(observed.status, RuntimeStatus.COMPLETED)
        self.assertEqual(len(capture["paths"]), 3)
        self.assertIn(self.f.runtime.directory / (request.id + ".output"), capture["paths"])
        self.assertEqual(capture["record"]["stop_clock"]["observed_ms"], capture["stop"]["capture"]["stopped_ms"])

    def test_malformed_nested_event_is_no_judgment(self):
        for raw in (b'{"type":"item.completed","item":null}\n', b'{"type":[]}\n', b'{"type":{}}\n', b'[' * 1200 + b'0' + b']' * 1200):
            _, result, _, _ = self.f.runtime._events(raw)
            self.assertIsNone(result)

    def test_prepared_dispatch_cannot_drop_its_original_bound(self):
        request, bound = self.f.request(), self.bound()
        capability = self.f.runtime.prepare_dispatch(request, bound)
        with patch("adp.codex_runtime.subprocess.Popen", side_effect=AssertionError("No unbound launch")):
            with self.assertRaisesRegex(ADPError, "original actual clock"):
                self.f.runtime.dispatch(request, prepared=capability)
        self.assertEqual(self.f.runtime.observe(request.id).status, RuntimeStatus.NOT_STARTED)

    def test_supervisor_seals_disposable_owned_git_output_after_stop(self):
        from adp.execution_containment import source_seal, admin_seal
        from adp.git import value
        for args in (("init", "-b", "work"), ("add", "product"),
                ("-c", "user.name=Fixture", "-c", "user.email=fixture@example.org", "commit", "-m", "initial")):
            if args[0] == "add":(self.f.root / "product").write_text("original\n")
            subprocess.run(["git", "-C", str(self.f.root), *args], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        (self.f.root / "product").write_text("retained partial output\n")
        request = self.f.request()
        self.f.runtime.dispatch(request, dispatch_clock=self.bound(), owned_paths=("product",))
        observed = self.f.runtime.wait(request.id)
        self.assertEqual(observed.status, RuntimeStatus.COMPLETED)
        stop = self.f.runtime._stop_receipt(request.id, self.f.runtime._read(request.id))
        snapshot = stop["capture"]["workspace"]
        self.assertEqual(snapshot, {"source": source_seal(self.f.root), "administration": admin_seal(self.f.root),
            "revision": value(self.f.root, "rev-parse", "HEAD"), "outside": source_seal(self.f.root, ("product",)), "admitted": ["product"]})
        (self.f.root / "product").write_text("subsequent user edit\n")
        self.assertNotEqual(snapshot["source"], source_seal(self.f.root))
        self.assertEqual(snapshot["outside"], source_seal(self.f.root, ("product",)))

    def test_prepared_dispatch_cannot_drop_owned_scope(self):
        request, bound = self.f.request(), self.bound()
        capability = self.f.runtime.prepare_dispatch(request, bound, owned_paths=("product",))
        with patch("adp.codex_runtime.subprocess.Popen", side_effect=AssertionError("No changed owned scope")):
            with self.assertRaisesRegex(ADPError, "cannot change owned paths"):
                self.f.runtime.dispatch(request, dispatch_clock=bound, prepared=capability)
        self.assertEqual(self.f.runtime.observe(request.id).status, RuntimeStatus.NOT_STARTED)

    def test_settled_nonlaunch_discards_old_capability_without_changing_proof(self):
        request, bound = self.f.request(), self.bound()
        capability = self.f.runtime.prepare_dispatch(request, bound)
        before = self.f.runtime.observe(request.id)
        self.f.runtime.discard_prepared(request.id)
        with patch("adp.codex_runtime.subprocess.Popen", side_effect=AssertionError("No retired native launch")):
            with self.assertRaisesRegex(ADPError, "absent or consumed"):
                self.f.runtime.dispatch(request, dispatch_clock=bound, prepared=capability)
        self.assertEqual(self.f.runtime.observe(request.id), before)

    def test_cancellation_keeps_authentic_legacy_completed_record_and_receipt(self):
        request = self.f.request()
        self.f.runtime.dispatch(request)  # Original, pre-dispatch-clock format.
        observed = self.f.runtime.wait(request.id)
        before = self.f.runtime._path(request.id).read_bytes()
        self.assertEqual(self.f.runtime.cancel(request.id), observed)
        self.assertEqual(self.f.runtime._path(request.id).read_bytes(), before)

    def test_native_output_capture_keeps_original_worker_bound_above_json_record_size(self):
        source = self.f.command.read_text().replace("prompt=sys.stdin.read()", "prompt=sys.stdin.read()\nprint('x'*200000,flush=True)")
        self.f.command.write_text(source)
        request = self.f.request()
        self.f.runtime.dispatch(request, dispatch_clock=self.bound())
        self.f.runtime.wait(request.id)
        capture = {}
        observed = self.f.runtime.observe(request.id, _capture=capture)
        self.assertEqual(observed.status, RuntimeStatus.COMPLETED)
        self.assertGreater(observed.payload_bytes, 131072)
        self.assertLessEqual(observed.payload_bytes, request.payload_bytes)
        self.assertEqual(len(capture["paths"]), 3)

    def test_expired_actual_bound_refuses_before_native_launch(self):
        bound = self.bound(1000)
        bound["started_ms"] -= 2000
        with patch("adp.codex_runtime.subprocess.Popen", side_effect=AssertionError("No expired launch")):
            with self.assertRaises(BudgetRefusal) as refused:
                self.f.runtime.dispatch(self.f.request(), dispatch_clock=bound)
        self.assertEqual(refused.exception.reason, "WORKER_TIME_EXHAUSTED")

    def test_actual_monotonic_bound_reaps_detached_worker_child(self):
        request, bound = self.f.request("detached", 5), self.bound(2000)
        self.f.runtime.dispatch(request, dispatch_clock=bound)
        result = self.f.runtime.wait(request.id)
        self.assertEqual(result.status, RuntimeStatus.TIMEOUT)
        self.assertIs(result.stopped, True)
        self.assertTrue((self.f.root / "child.pid").exists(), "Controlled child must actually launch")
        self.assertFalse(fixtures._group_alive(int((self.f.root / "child.pid").read_text())))
        record = self.f.runtime._read(request.id)
        self.assertEqual(record["dispatch_clock"], bound)
        self.assertIsNotNone(record["stop_clock"])
