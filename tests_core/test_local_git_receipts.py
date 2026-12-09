"""Real finite local Git commands retain native facts across parent recovery."""
from pathlib import Path
import os
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from adp.discovery_schema import digest
from adp.errors import ADPError
from adp.execution_ports import LocalGitExecution
from adp.git import git
from adp.runtime_limits import BudgetRefusal, clock_domain
from adp.storage import atomic
from adp.schema import encode


class LocalGitReceiptTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='adp-local-git-proof-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / 'source';self.root.mkdir()
        git(self.root, 'init', '--initial-branch=trunk')
        self.bound = dict(kind='LOCAL', domain=clock_domain(), started_ms=int(time.monotonic() * 1000), limit_ms=30000, limit_source='ATTEMPT')
        self.directory = Path(self.temp.name) / 'private' / 'local-action'
        self.owner = digest({'original-action': 1})
        self.execution = LocalGitExecution(self.directory, self.owner, self.bound, create=True)

    def test_real_git_staging_retains_nonce_bound_native_output_and_stop(self):
        (self.root / 'product.py').write_text('answer = 42\n')
        git(self.root, 'add', '--', 'product.py', _execution=self.execution)
        tree = git(self.root, 'write-tree', _execution=self.execution).decode().strip()
        self.assertEqual(len(tree), 40)
        records = self.execution.stopped()
        self.assertEqual(len(records), 2)
        self.assertTrue(all(r['stop']['capture']['cli_started'] is True for r in records))
        self.assertTrue(all(r['stop']['status'] == 'EXITED' and r['stop']['cli_exit'] == 0 for r in records))
        cold = LocalGitExecution(self.directory, self.owner, self.bound)
        with patch('adp.execution_ports.subprocess.Popen', side_effect=AssertionError('Factual readback never launches')):
            self.assertEqual(cold.stopped(), records)

    def test_expired_clock_blocks_new_git_but_keeps_authentic_late_stop(self):
        git(self.root, 'rev-parse', '--git-dir', _execution=self.execution)
        records = self.execution.stopped()
        at = (self.bound['started_ms'] + self.bound['limit_ms']) / 1000 + 1
        with patch('time.monotonic', return_value=at):
            with self.assertRaises(BudgetRefusal) as expired:git(self.root, 'status', '--porcelain', _execution=self.execution)
            self.assertEqual(expired.exception.reason, 'LOCAL_TIME_EXHAUSTED')
            self.assertEqual(self.execution.stopped(), records)
        self.assertEqual(len(self.execution.observations()), 1)

    def test_unknown_starting_receipt_cannot_be_inferred_stopped_or_launch_another_command(self):
        pending = dict(ordinal=0, owner=self.owner, subject='a' * 64, nonce='b' * 32, phase='STARTING', pid=None,
            output_bytes=1048576, output_samples=1000)
        atomic(self.directory / 'command-000.json', encode(pending), replace=False)
        atomic(self.directory / 'owner.json', encode(dict(self.execution._owner(), commands=1)))
        with patch('adp.execution_ports.subprocess.Popen', side_effect=AssertionError('Unknown predecessor cannot overlap')):
            with self.assertRaisesRegex(ADPError, 'missing or unconfirmed'):
                git(self.root, 'status', '--porcelain', _execution=self.execution)
        self.assertIsNone(self.execution.observations()[0]['stop'])

    def test_wrong_native_nonce_or_pid_never_supplies_stop(self):
        git(self.root, 'rev-parse', '--git-dir', _execution=self.execution)
        records = self.execution.stopped()
        for field in ('nonce', 'pid'):
            row = dict(records[0]['intent'])
            if field == 'nonce':row['nonce'] = 'f' * 32
            else:row['pid'] += 1
            atomic(self.directory / 'command-000.json', encode(row))
            self.assertIsNone(self.execution.observations()[0]['stop'])
        atomic(self.directory / 'command-000.json', encode(records[0]['intent']))
        self.assertEqual(self.execution.stopped(), records)

    def test_completed_native_launch_failure_is_positive_nonlaunch_without_fake_supervisor_receipt(self):
        with patch('adp.execution_ports.sys.executable', str(self.directory / 'nonexistent-python')):
            with self.assertRaisesRegex(ADPError, 'original stop/result reconciliation'):
                git(self.root, 'status', '--porcelain', _execution=self.execution)
        records = self.execution.stopped()
        self.assertEqual(len(records), 1)
        self.assertTrue(records[0]['nonlaunch'])
        self.assertIsNone(records[0]['stop'])
        self.assertFalse((self.directory / 'stop-000.json').exists())
        with self.assertRaisesRegex(ADPError, 'settle before a successor'):
            git(self.root, 'status', '--porcelain', _execution=self.execution)
        self.assertEqual(self.execution.stopped(), records)

    def test_native_local_deadline_reaps_git_filter_and_detached_descendant(self):
        script = self.root / 'controlled-filter.py'
        marker = self.root / 'child.pid'
        script.write_text('import subprocess,sys,time\nfrom pathlib import Path\n'
            'child=subprocess.Popen([sys.executable,"-c","import time;time.sleep(30)"],start_new_session=True)\n'
            + 'Path(' + repr(str(marker)) + ').write_text(str(child.pid))\n'
            'sys.stdin.read();time.sleep(30)\n')
        git(self.root, 'config', 'filter.bounded.clean', sys.executable + ' ' + str(script))
        (self.root / '.gitattributes').write_text('product.py filter=bounded\n')
        (self.root / 'product.py').write_text('answer = 42\n')
        bound = dict(self.bound, started_ms=int(time.monotonic() * 1000), limit_ms=800)
        execution = LocalGitExecution(self.directory / 'finite-filter', self.owner, bound, create=True)
        started = time.monotonic()
        with self.assertRaisesRegex(ADPError, 'did not complete successfully'):
            git(self.root, 'add', '--', 'product.py', _execution=execution)
        self.assertLess(time.monotonic() - started, 4)
        records = execution.stopped()
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]['stop']['status'], 'TIMEOUT')
        self.assertTrue(records[0]['stop']['stopped'])
        self.assertTrue(marker.exists())
        with self.assertRaises(ProcessLookupError):os.kill(int(marker.read_text()), 0)
        with self.assertRaisesRegex(ADPError, 'settle before a successor'):
            git(self.root, 'status', '--porcelain', _execution=execution)

    def test_failed_running_save_reaps_actual_launched_supervisor_and_keeps_nonce_proof(self):
        original = atomic
        def fail(path, raw, **kwargs):
            if path.name == 'command-000.json' and b'"RUNNING"' in raw:raise OSError('Controlled metadata write failure')
            return original(path, raw, **kwargs)
        with patch('adp.execution_ports.atomic', side_effect=fail):
            with self.assertRaisesRegex(ADPError, 'original stop/result reconciliation'):
                git(self.root, 'status', '--porcelain', _execution=self.execution)
        records = self.execution.stopped()
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]['intent']['phase'], 'STARTING')
        self.assertTrue(records[0]['stop']['stopped'])
        self.assertEqual(records[0]['stop']['capture']['launch_nonce'], records[0]['intent']['nonce'])

    def test_missing_submitted_intent_or_owner_is_not_empty_nonlaunch_and_cannot_remint(self):
        git(self.root, 'rev-parse', '--git-dir', _execution=self.execution)
        (self.directory / 'command-000.json').unlink()
        with self.assertRaisesRegex(ADPError, 'submitted local command intent is missing'):
            self.execution.stopped()
        with self.assertRaisesRegex(ADPError, 'cannot be reminted'):
            LocalGitExecution(self.directory, self.owner, self.bound, create=True)
        (self.directory / 'owner.json').unlink()
        with self.assertRaisesRegex(ADPError, 'owner is unavailable; stop remains unknown'):
            LocalGitExecution(self.directory, self.owner, self.bound)

    def test_original_pre_submission_command_is_positive_nonlaunch_and_never_blindly_replayed(self):
        pending = dict(ordinal=0, owner=self.owner, subject='a' * 64, nonce='b' * 32, phase='STARTING', pid=None,
            output_bytes=1048576, output_samples=1000)
        atomic(self.directory / 'command-000.json', encode(pending), replace=False)
        rows = self.execution.stopped()
        self.assertTrue(rows[0]['nonlaunch'])
        self.assertIsNone(rows[0]['stop'])
        with self.assertRaisesRegex(ADPError, 'settle before a successor'):
            git(self.root, 'status', '--porcelain', _execution=self.execution)

    def test_existing_policy_and_git_effect_port_use_original_supervised_local_owner(self):
        import execution_fixtures as fixtures
        from adp.execution_types import Role
        from adp.policy_types import Operation, Request
        f = fixtures.ExecutionFixture('runTest');f.setUp();self.addCleanup(f.doCleanups)
        c, admission = f.conductor, f.admissions[0]
        generation = f.memory.observation()['state']['generation']
        c._admit(admission, f.readiness.observe(), generation)
        aid, job = c._job(admission, Role.DEVELOPER, generation)
        result, job = c._worker(admission, aid, job, generation)
        self.assertEqual(result.outcome, 'PASS')
        c._project(admission).git_port.execution = self.execution
        staged = c._action(admission, job, Request(Operation.STAGE, paths=('product.py',)), generation)
        committed = c._action(admission, job, Request(Operation.COMMIT, summary=admission.summary), generation)
        self.assertEqual((staged.status, committed.status), ('PRESENT', 'PRESENT'))
        self.assertNotEqual(committed.revision, admission.expected_revision)
        self.assertEqual(git(c._project(admission).root, 'rev-parse', 'HEAD').decode().strip(), committed.revision)
        records = self.execution.stopped()
        self.assertGreaterEqual(len(records), 8)
        self.assertTrue(all(r['stop']['stopped'] and r['stop']['capture']['cli_started'] for r in records))

    def test_native_supervisor_ignores_python_startup_environment_without_changing_git_environment(self):
        untrusted = Path(self.temp.name) / 'untrusted';untrusted.mkdir()
        marker = untrusted / 'executed'
        (untrusted / 'argparse.py').write_text('from pathlib import Path\nPath(' + repr(str(marker)) + ').touch()\nraise SystemExit(90)\n')
        with patch.dict(os.environ, {'PYTHONPATH': str(untrusted), 'PYTHONHOME': str(untrusted / 'not-a-python-home')}):
            output = git(self.root, 'rev-parse', '--git-dir', _execution=self.execution)
        self.assertEqual(output, b'.git\n')
        self.assertFalse(marker.exists())
        self.assertTrue(self.execution.stopped()[0]['stop']['stopped'])

    def test_cumulative_sample_and_payload_caps_survive_cold_owner_without_new_command(self):
        for case, limits in (('samples', dict(samples=2, payload_bytes=100)), ('bytes', dict(samples=10, payload_bytes=10))):
            execution = LocalGitExecution(self.directory / case, digest(case), self.bound, create=True, **limits)
            for _ in range(2):self.assertEqual(git(self.root, 'rev-parse', '--git-dir', _execution=execution), b'.git\n')
            before = execution.stopped()
            cold = LocalGitExecution(self.directory / case, digest(case), self.bound, **limits)
            with self.assertRaises(BudgetRefusal) as exhausted:git(self.root, 'status', '--porcelain', _execution=cold)
            self.assertEqual(exhausted.exception.reason, 'RESOURCE_LIMIT_EXHAUSTED')
            self.assertEqual(cold.stopped(), before)
            self.assertEqual(cold._owner()['commands'], 2)

    def test_separate_finite_cleanup_reads_original_effect_and_cannot_mutate(self):
        from adp.config import Config
        from adp.execution_ports import GitExecutionPort
        from adp.policy_types import Operation
        git(self.root, 'config', 'user.name', 'Fixture')
        git(self.root, 'config', 'user.email', 'fixture@example.org')
        (self.root / 'product.py').write_text('answer = 0\n')
        git(self.root, 'add', '--', 'product.py');git(self.root, 'commit', '-m', 'Initial source')
        revision = git(self.root, 'rev-parse', 'HEAD').decode().strip()
        (self.root / 'product.py').write_text('answer = 42\n')
        git(self.root, 'add', '--', 'product.py', _execution=self.execution)
        cleanup_bound = dict(self.bound, kind='CLEANUP', started_ms=int(time.monotonic() * 1000), limit_ms=5000)
        cleanup = LocalGitExecution(self.directory / 'readback', self.owner, cleanup_bound, create=True, samples=128, payload_bytes=65536)
        port = GitExecutionPort(Config(self.root, 'unused', 'fixture:local'), execution=cleanup)
        action = dict(operation=Operation.STAGE, source_ref='refs/heads/trunk', revision=revision,
            payload=dict(paths=['product.py']))
        result = port.observe(action)
        self.assertEqual((result.status, result.revision), ('PRESENT', revision))
        before = cleanup.stopped()
        for argv in (('add', '--', 'product.py'), ('symbolic-ref', 'HEAD', 'refs/heads/foreign'),
                ('diff', '--output', str(self.root / 'forbidden-output'))):
            with self.assertRaisesRegex(ADPError, 'only exact local observation'):
                git(self.root, *argv, _execution=cleanup)
        self.assertEqual(cleanup.stopped(), before)
        self.assertFalse((self.root / 'forbidden-output').exists())

    def test_pinned_port_administration_probes_spend_original_cleanup_bound(self):
        from adp.execution_ports import GitExecutionPort
        from adp.config import Config
        bound = dict(self.bound, kind='CLEANUP', limit_ms=5000)
        owner = digest('pinned-local-readback')
        cleanup = LocalGitExecution(self.directory / 'readback', owner, bound, create=True)
        config = Config(self.root, 'origin', '123')
        directory = Path(git(self.root, 'rev-parse', '--absolute-git-dir').decode().strip())
        port = GitExecutionPort(config, bound_git_directory=directory, execution=cleanup)
        original = cleanup.stopped()
        self.assertEqual(len(original), 2)
        self.assertTrue(all(r['stop']['capture']['cli_started'] for r in original))
        with patch('time.monotonic', return_value=(bound['started_ms'] + 5001) / 1000):
            with self.assertRaises(BudgetRefusal):port.observe(dict(operation='BRANCH', payload={}))
            with self.assertRaises(BudgetRefusal):GitExecutionPort(config, bound_git_directory=directory, execution=cleanup)
        self.assertEqual(cleanup.stopped(), original)

    def test_native_pinned_reader_refuses_changed_common_indirection_without_launch(self):
        from adp.execution_ports import GitExecutionPort
        from adp.config import Config
        port = GitExecutionPort(Config(self.root, 'origin', '123'), bound_git_directory=self.root / '.git', execution=self.execution)
        before = self.execution.stopped()
        (self.root / '.git' / 'commondir').write_text('../foreign-common\n')
        with self.assertRaisesRegex(ADPError, 'Pinned product Git administration changed'):
            port._value('rev-parse', 'HEAD')
        self.assertEqual(self.execution.stopped(), before)

    def test_retained_output_requires_exact_original_command_input_and_native_capture(self):
        from adp.git import git as native
        captured = []
        run = self.execution.run
        def command(argv, env, input, limit):
            captured.append((argv, input))
            return run(argv, env, input, limit)
        with patch.object(self.execution, 'run', side_effect=command):
            result = native(self.root, 'rev-parse', '--git-dir', _execution=self.execution)
        argv, input = captured[0]
        before = self.execution.stopped()
        with patch('adp.execution_ports.subprocess.Popen', side_effect=AssertionError('Retained output never dispatches')):
            self.assertEqual(self.execution.output(0, argv, input), result)
            with self.assertRaisesRegex(ADPError, 'input/result binding differs'):self.execution.output(0, [*argv, 'HEAD'], input)
            with self.assertRaisesRegex(ADPError, 'input/result binding differs'):self.execution.output(0, argv, b'changed')
            (self.directory / 'output-000.bin').write_bytes(b'changed\n')
            with self.assertRaisesRegex(ADPError, 'differs from stopped capture'):self.execution.output(0, argv, input)
        self.assertEqual(self.execution.stopped(), before)

    def test_compound_read_io_counts_actual_launches_and_never_refills_nested_or_exhausted_allowance(self):
        from adp.git import read_allowance
        from adp.errors import GitError
        with read_allowance(calls=2, samples=2, payload_bytes=10) as usage:
            self.assertEqual(git(self.root, 'rev-parse', '--git-dir'), b'.git\n')
            self.assertEqual(git(self.root, 'rev-parse', '--git-dir'), b'.git\n')
            self.assertEqual({k:v for k,v in usage.items() if k != 'limits'},
                dict(admitted=2, launched=2, samples=2, payload_bytes=10))
            with self.assertRaisesRegex(ADPError, 'nested Git read cannot refill'):
                with read_allowance(calls=2, samples=2, payload_bytes=10):pass
            with patch('adp.git.subprocess.Popen', side_effect=AssertionError('Exhausted original IO cannot launch')):
                with self.assertRaisesRegex(GitError, 'allowance exhausted'):git(self.root, 'rev-parse', '--git-dir')
            self.assertEqual(usage['admitted'], 3);self.assertEqual(usage['launched'], 2)

    def test_compound_read_io_retains_actual_overrun_and_stderr_without_a_success_claim(self):
        from adp.git import read_allowance
        from adp.errors import GitError
        with read_allowance(calls=2, samples=2, payload_bytes=4) as usage:
            with self.assertRaisesRegex(GitError, 'allowance exhausted'):git(self.root, 'rev-parse', '--git-dir')
        self.assertEqual((usage['payload_bytes'], usage['samples'], usage['admitted'], usage['launched']), (5, 1, 1, 1))
        with read_allowance(calls=2, samples=16, payload_bytes=1024) as failed:
            with self.assertRaises(GitError):git(self.root, 'rev-parse', '--verify', 'nonexistent-disposable-ref')
        self.assertGreater(failed['payload_bytes'], 0);self.assertGreater(failed['samples'], 0)
        self.assertEqual((failed['admitted'], failed['launched']), (1, 1))

    def test_inconsistent_capture_metrics_cannot_supply_output_or_free_cold_quota(self):
        execution = LocalGitExecution(self.directory / 'exact-cap', digest('exact-capture-cap'), self.bound,
            create=True, samples=1, payload_bytes=5)
        captured, run = [], execution.run
        def command(argv, env, input, limit):
            captured.append((argv, input));return run(argv, env, input, limit)
        with patch.object(execution, 'run', side_effect=command):
            self.assertEqual(git(self.root, 'rev-parse', '--git-dir', _execution=execution), b'.git\n')
        original = execution.stopped()[0]['stop']
        from copy import deepcopy
        for metrics in (dict(bytes=0, samples=0), dict(bytes=5, samples=0)):
            wrong = deepcopy(original);wrong['capture'].update(metrics)
            atomic(execution.directory / 'stop-000.json', encode(wrong))
            cold = LocalGitExecution(execution.directory, execution.owner, self.bound, samples=1, payload_bytes=5)
            self.assertTrue(cold.stopped()[0]['stop']['stopped'])  # No invented unknown OS stop.
            with patch('adp.execution_ports.subprocess.Popen', side_effect=AssertionError('Corrupt metrics cannot authorize another command')):
                with self.assertRaisesRegex(ADPError, 'differs from stopped capture'):cold.output(0, *captured[0])
                with self.assertRaisesRegex(ADPError, 'differs from stopped capture'):
                    git(self.root, 'rev-parse', '--git-dir', _execution=cold)
            self.assertEqual(cold._owner()['commands'], 1)

    def test_fifo_capture_is_refused_without_blocking_or_new_dispatch(self):
        import threading
        captured, run = [], self.execution.run
        def command(argv, env, input, limit):captured.append((argv, input));return run(argv, env, input, limit)
        with patch.object(self.execution, 'run', side_effect=command):
            git(self.root, 'rev-parse', '--git-dir', _execution=self.execution)
        path = self.directory / 'output-000.bin'
        path.unlink();os.mkfifo(path, 0o600)
        def rescue_old_blocking_reader():
            time.sleep(.25)
            try:
                descriptor = os.open(path, os.O_WRONLY | os.O_NONBLOCK)
                try:os.write(descriptor, b'.git\n')
                finally:os.close(descriptor)
            except OSError:pass  # The corrected nonblocking reader already refused.
        rescue = threading.Thread(target=rescue_old_blocking_reader);rescue.start()
        try:
            with self.assertRaisesRegex(ADPError, 'Invalid protected captured command output'):
                self.execution.output(0, *captured[0])
            self.assertTrue(self.execution.stopped()[0]['stop']['stopped'])
            with patch('adp.execution_ports.subprocess.Popen', side_effect=AssertionError('Nonregular capture cannot authorize dispatch')):
                with self.assertRaisesRegex(ADPError, 'Invalid protected captured command output'):
                    git(self.root, 'rev-parse', '--git-dir', _execution=self.execution)
        finally:rescue.join(timeout=1)
        self.assertFalse(rescue.is_alive());self.assertEqual(self.execution._owner()['commands'], 1)
