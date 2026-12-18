"""Real isolated subreaper/children; controlled faults, no model or network."""
import errno
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest

from adp import execution_supervisor as supervisor


WRAPPER = '''
import errno, os, signal, sys
from adp import execution_supervisor as s
mode = sys.argv.pop(1)
original_popen, original_reap, original_write = s.subprocess.Popen, s.terminate_and_reap, s.os.write
def popen(*a, **k):
    process = original_popen(*a, **k)
    print(process.pid, flush=True)
    return process
s.subprocess.Popen = popen
if mode in ('after', 'cleanup', 'sink'):
    original_descendants = s.descendants
    def fail():
        s.descendants = original_descendants
        raise OSError(errno.EIO, os.strerror(errno.EIO), '/proc/123/stat')
    s.descendants = fail
if mode == 'cleanup':
    def reap():
        original_reap()
        raise OSError(errno.EPERM, os.strerror(errno.EPERM), '/proc/456/stat')
    s.terminate_and_reap = reap
if mode == 'sink':
    def write(*a):
        raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC))
    s.os.write = write
if mode == 'receipt':
    def receipt(*a):
        raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC))
    s.receipt = receipt
if mode == 'cancel':
    original_sleep = s.time.sleep
    def sleep(seconds):
        os.kill(os.getpid(), signal.SIGTERM)
        s.time.sleep = original_sleep
        original_sleep(seconds)
    s.time.sleep = sleep
if mode == 'proc_race':
    original_stat, original_read = s.Path.stat, s.Path.read_text
    def stat(path, *a, **k):
        if path.name == 'stat' and path.parent.parent == s.Path('/proc'):
            raise ProcessLookupError(errno.ESRCH, os.strerror(errno.ESRCH), str(path))
        return original_stat(path, *a, **k)
    def read(path, *a, **k):
        if path == s.Path('/proc') / str(os.getpid()) / 'stat':
            raise ProcessLookupError(errno.ESRCH, os.strerror(errno.ESRCH), str(path))
        return original_read(path, *a, **k)
    s.Path.stat, s.Path.read_text = stat, read
raise SystemExit(s.main())
'''


class SupervisorDiagnosticsTests(unittest.TestCase):
    def invoke(self, mode, *, code=None):
        with tempfile.TemporaryDirectory(prefix='adp-supervisor-diagnostic-') as root:
            path = Path(root) / 'stop.json'
            command = ['/definitely-absent-adp-executable'] if mode == 'before' else [
                sys.executable, '-c', 'import time; time.sleep(60)' if code is None else f'raise SystemExit({code})']
            completed = subprocess.run([sys.executable, '-c', WRAPPER, mode, '--receipt', str(path),
                '--request-digest', 'a' * 64, '--seconds', '1' if mode == 'timeout' else '5', '--', *command],
                capture_output=True, timeout=15, check=False)
            receipt = json.loads(path.read_text()) if path.exists() else None
            diagnostics = [json.loads(line) for line in completed.stderr.splitlines()]
            children = [int(line) for line in completed.stdout.splitlines()]
            for child in children:
                self.assertFalse(Path('/proc', str(child)).exists(), 'actual child not reaped')
            self.assertLess(len(completed.stderr), 8192)
            return completed.returncode, receipt, diagnostics

    def test_post_start_oserror_retains_actual_cause_and_real_stop(self):
        code, receipt, diagnostics = self.invoke('after')
        self.assertEqual((code, receipt['status'], receipt['stopped'], receipt['cli_exit']),
            (125, 'UNKNOWN', True, None))
        cause, = diagnostics
        self.assertEqual(receipt['diagnostics'], diagnostics)
        self.assertEqual((cause['errno'], cause['message'], cause['filename']),
            (errno.EIO, os.strerror(errno.EIO), '/proc/123/stat'))
        self.assertTrue(cause['child_started'])
        self.assertEqual(cause['operation'], 'descendant_observation')
        self.assertEqual(cause['frames'][0]['function'], 'main')
        self.assertEqual(cause['frames'][-1]['function'], 'fail')
        self.assertTrue(all(frame['line'] > 0 for frame in cause['frames']))
        self.assertIsNone(cause['syscall'])  # Python operation is known; syscall is not.

    def test_pre_start_error_is_distinct_and_has_no_child_exit(self):
        code, receipt, diagnostics = self.invoke('before')
        self.assertEqual((code, receipt['status'], receipt['stopped'], receipt['cli_exit']),
            (78, 'UNSUPPORTED_RUNTIME', True, None))
        self.assertEqual(diagnostics[0]['errno'], errno.ENOENT)
        self.assertFalse(diagnostics[0]['child_started'])
        self.assertEqual(diagnostics[0]['operation'], 'child_start')

    def test_transient_proc_esrch_cannot_escape_before_per_entry_handler(self):
        # Reproduce the actual glob-exists-stat ESRCH and a vanished process
        # read, with real child exit/reap. Root enumeration failures still use
        # the existing post-start OSError/UNKNOWN control above.
        code, receipt, diagnostics = self.invoke('proc_race', code=0)
        self.assertEqual((code, receipt['status'], receipt['stopped'], receipt['cli_exit']),
            (0, 'EXITED', True, 0))
        self.assertEqual(diagnostics, [])

    def test_confirmed_parent_timeout_before_first_context_is_not_unsupported(self):
        from adp.codex_runtime import CodexExecRuntime
        from adp.execution_types import Role, RuntimeStatus, WorkerRequest
        with tempfile.TemporaryDirectory(prefix='adp-early-timeout-') as root:
            base = Path(root); workspace = base / 'product'; workspace.mkdir()
            cli = base / 'synthetic-cli'
            cli.write_text('#!' + sys.executable + '\nimport sys,time,os\nfrom pathlib import Path\n'
                'if "--version" in sys.argv: print("synthetic-cli");sys.exit(0)\n'
                'if "--help" in sys.argv: print("--json --output-schema --ephemeral --ignore-user-config --sandbox");sys.exit(0)\n'
                'root=sys.argv[sys.argv.index("-C")+1]\n'
                'Path(root,"started.pid").write_text(str(os.getpid()))\n'
                'time.sleep(60)\n')  # No context/output before the parent deadline.
            cli.chmod(0o700)
            # Advance only the parent's injected clock after actual CLI start;
            # the native supervisor's real five-second timer is still live.
            # This does not change the original one-second regression or defaults.
            parent_clock = [0]
            runtime = CodexExecRuntime(base / 'runtime', executable=str(cli), clock=lambda: parent_clock[0])
            request = WorkerRequest('b' * 64, 'timeout-fixture', 1, Role.DEVELOPER,
                'a' * 40, str(workspace), 'no-context-timeout', 5)
            self.assertEqual(runtime.dispatch(request).status, RuntimeStatus.RUNNING)
            try:
                end = time.monotonic() + 3
                marker = workspace / 'started.pid'
                while not marker.exists() and time.monotonic() < end:
                    time.sleep(0.01)
                self.assertTrue(marker.exists(), 'Synthetic CLI startup prerequisite unavailable')
                child = int(marker.read_text())
                parent_clock[0] = 6
                result = runtime.wait(request.id)
            finally:
                if request.id in runtime._live:
                    runtime.cancel(request.id)
            record = runtime._read(request.id)
            stop = runtime._stop_receipt(request.id, record)
            print('ACTUAL_EARLY_TIMEOUT', json.dumps({'runtime': record, 'stop': stop}, sort_keys=True), flush=True)
            self.assertTrue(stop['stopped'])
            self.assertEqual(stop['status'], 'CANCELLED')
            self.assertFalse(Path('/proc', str(child)).exists())
            self.assertIsNone(record['context'])
            self.assertEqual(result.status, RuntimeStatus.TIMEOUT)

    def test_normal_exit_including_125_timeout_and_cancel_keep_their_meaning(self):
        for mode, child_code, expected_code, status in (
                ('exit', 0, 0, 'EXITED'), ('exit', 125, 125, 'EXITED'),
                ('timeout', None, 124, 'TIMEOUT'), ('cancel', None, 125, 'CANCELLED')):
            with self.subTest(mode=mode, child_code=child_code):
                code, receipt, diagnostics = self.invoke(mode, code=child_code)
                self.assertEqual((code, receipt['status'], receipt['stopped']), (expected_code, status, True))
                self.assertEqual(receipt['cli_exit'], child_code)
                self.assertEqual(diagnostics, [])

    def test_cleanup_error_preserves_primary_and_reports_stop_unconfirmed(self):
        code, receipt, diagnostics = self.invoke('cleanup')
        self.assertEqual((code, receipt['status'], receipt['stopped']), (125, 'UNKNOWN', False))
        self.assertEqual([row['errno'] for row in diagnostics], [errno.EIO, errno.EPERM])
        self.assertEqual([row['operation'] for row in diagnostics],
            ['descendant_observation', 'terminate_and_reap'])

    def test_failed_diagnostic_sink_does_not_skip_reap_or_lose_primary_receipt(self):
        code, receipt, diagnostics = self.invoke('sink')
        self.assertEqual((code, receipt['status'], receipt['stopped']), (125, 'UNKNOWN', True))
        self.assertEqual(receipt['diagnostics'][0]['errno'], errno.EIO)
        self.assertEqual(diagnostics, [])

    def test_saturated_stderr_cannot_delay_containment_or_receipt(self):
        read_fd, write_fd = os.pipe()
        self.addCleanup(os.close, read_fd)
        self.addCleanup(os.close, write_fd)
        os.set_blocking(write_fd, False)
        try:
            while True:
                os.write(write_fd, b'x' * 4096)
        except BlockingIOError:
            pass
        os.set_blocking(write_fd, True)
        with tempfile.TemporaryDirectory(prefix='adp-supervisor-full-sink-') as root:
            path = Path(root) / 'stop.json'
            result = subprocess.run([sys.executable, '-c', WRAPPER, 'after', '--receipt', str(path),
                '--request-digest', 'a' * 64, '--seconds', '1', '--', sys.executable,
                '-c', 'import time; time.sleep(60)'], stdout=subprocess.PIPE, stderr=write_fd,
                timeout=10, check=False)
            retained = json.loads(path.read_text())
            self.assertEqual((result.returncode, retained['status'], retained['stopped']), (125, 'UNKNOWN', True))
            self.assertEqual(retained['diagnostics'][0]['errno'], errno.EIO)
            for child in result.stdout.splitlines():
                self.assertFalse(Path('/proc', child.decode()).exists())

    def test_existing_runtime_reader_and_validation_directory_retain_failed_cause(self):
        from adp.codex_runtime import CodexExecRuntime
        from adp.execution_ports import supervised_validation, validation_stopped
        _, observed, _ = self.invoke('after')
        with tempfile.TemporaryDirectory(prefix='adp-supervisor-reader-') as root:
            runtime = CodexExecRuntime(Path(root))
            request = 'a' * 64
            path = Path(root) / (request + '.stop.json')
            path.write_text(json.dumps(observed)); path.chmod(0o600)
            actual = runtime._stop_receipt(request, {'request_digest': request, 'pid': observed['pid']})
            self.assertEqual(actual, observed)
        with supervised_validation((sys.executable, '-c', 'pass'), 1) as (_, path, subject):
            retained = {**observed, 'request_digest': subject}
            path.write_text(json.dumps(retained))
            self.assertEqual(validation_stopped(path, subject, observed['pid']), retained)
        try:
            self.assertTrue(path.exists())
            self.assertEqual(json.loads(path.read_text())['diagnostics'], observed['diagnostics'])
        finally:
            path.unlink(); path.parent.rmdir()  # Dispose this known test's private artifact only.

    def test_failed_receipt_write_is_not_a_normal_success(self):
        code, receipt, diagnostics = self.invoke('receipt', code=0)
        self.assertEqual((code, receipt), (125, None))
        self.assertEqual((diagnostics[0]['operation'], diagnostics[0]['errno']), ('receipt_write', errno.ENOSPC))

    def test_diagnostics_bound_and_filter_messages_paths_frames_without_argv_or_locals(self):
        secret = 'github_pat_' + 's' * 50
        try:
            raise OSError(errno.EIO, 'token=' + secret, '/private/' + secret)
        except OSError as error:
            captured = supervisor.diagnostic(error, 'child_start', None)
        raw = json.dumps(captured)
        self.assertNotIn(secret, raw)
        self.assertNotIn('locals', captured['frames'][0])
        self.assertLess(len(raw), 4096)
        self.assertIsNone(captured['child_pid'])


if __name__ == '__main__':
    unittest.main()
