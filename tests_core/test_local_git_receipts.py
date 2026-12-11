"""One fixed native stage/readback; full M3 admission is covered by owner tests.

Controlled local packets exercise the existing supervisor/capture boundary only.
No high-level result, review, publication or acceptance is seeded here.
"""
from pathlib import Path
from copy import deepcopy
import hashlib
import os
import stat
import subprocess
import sys
import tempfile
import time
import tracemalloc
import unittest
from unittest.mock import patch

from adp.config import Config
from adp.discovery_schema import digest
from adp.errors import ADPError
from adp.execution_containment import source_seal
from adp.execution_ports import LocalGitExecution, GitExecutionPort, index_digest, tree_index_digest
from adp.git import git, value
from adp.personal_git import administration
from adp.policy_adapters import working_tree_digest
from adp.runtime_limits import BudgetRefusal, clock_domain
from adp.storage import atomic
from adp.schema import decode, encode


class LocalGitReceiptTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='adp-local-stage-proof-')
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.root = self.base / 'source';self.root.mkdir()
        git(self.root, 'init', '--initial-branch=trunk')
        git(self.root, 'config', 'user.name', 'Fixture')
        git(self.root, 'config', 'user.email', 'fixture@example.org')
        (self.root / 'product.py').write_text('answer = 0\n')
        git(self.root, 'add', '--', 'product.py');git(self.root, 'commit', '-m', 'Original fixture')
        (self.root / 'product.py').write_text('answer = 42\n')
        self.bound = dict(kind='LOCAL', domain=clock_domain(), started_ms=int(time.monotonic() * 1000),
            limit_ms=30000, limit_source='ATTEMPT')
        self.directory = self.base / 'private' / 'local-stage'
        self.owner = digest({'original-stage': 1})
        self.execution = LocalGitExecution(self.directory, self.owner, self.bound, create=True)
        self.environment = {name:os.environ[name] for name in ('PATH', 'LANG', 'LC_ALL', 'TMPDIR', 'HOME') if name in os.environ}
        self.observer = (sys.executable, '-I', '-B', str(Path(__import__('adp.execution_ports', fromlist=['x']).__file__).with_name('execution_local_observer.py')))

    def packet(self, operation='STAGE', *, worktree=None):
        payload = (dict(paths=['product.py'], index_digest=index_digest(self.root),
            worktree_digest=working_tree_digest(self.root) if worktree is None else worktree)
            if operation == 'STAGE' else dict(subject='One local commit', body='', index_digest=index_digest(self.root)))
        return encode(dict(root=str(self.root), remote='unused', repository='fixture:repository',
            author=['Fixture', 'fixture@example.org'], administrations=[dict(root=str(self.root), expected=administration(self.root))],
            action=dict(operation=operation, revision=value(self.root, 'rev-parse', 'HEAD'), source_ref='refs/heads/trunk',
                target='refs/heads/trunk', expected_target=None, payload=payload)))

    def stage(self, *, execution=None, packet=None, readback=False):
        return (execution or self.execution).run(self.observer + (() if readback else ('--execute-local',)),
            self.environment, self.packet() if packet is None else packet, 8192)

    def cleanup(self, name='readback'):
        bound = dict(self.bound, kind='CLEANUP', started_ms=int(time.monotonic() * 1000), limit_ms=5000)
        return LocalGitExecution(self.directory / name, digest(name), bound, create=True, samples=128, payload_bytes=65536)

    def test_one_stage_retains_one_native_capture_and_never_admits_another_helper(self):
        packet = self.packet()
        reply = decode(self.stage(packet=packet), 8192)
        self.assertEqual(reply['observation']['status'], 'PRESENT')
        rows = self.execution.stopped()
        self.assertEqual(len(rows), 1)
        self.assertTrue(rows[0]['stop']['capture']['cli_started'])
        self.assertEqual(rows[0]['stop']['status'], 'EXITED')
        self.assertEqual(len(list(self.directory.glob('command-*.json'))), 1)
        cold = LocalGitExecution(self.directory, self.owner, self.bound)
        with patch.object(cold, 'captured', side_effect=AssertionError('No historical output scan to admit another helper')):
            with self.assertRaisesRegex(ADPError, 'already has a dispatch'):self.stage(execution=cold, packet=packet)
        self.assertEqual(cold.stopped(), rows)

    def test_unknown_submitted_starting_receipt_cannot_be_inferred_stopped_or_overlap(self):
        pending = dict(ordinal=0, owner=self.owner, subject='a' * 64, nonce='b' * 32, phase='STARTING', pid=None,
            output_bytes=1048576, output_samples=1000)
        atomic(self.directory / 'command-000.json', encode(pending), replace=False)
        atomic(self.directory / 'owner.json', encode(dict(self.execution._owner(), commands=1)))
        packet = self.packet()
        with patch('adp.execution_ports.subprocess.Popen', side_effect=AssertionError('No overlap')):
            with self.assertRaisesRegex(ADPError, 'missing or unconfirmed'):self.stage(packet=packet)
        self.assertFalse(self.execution.observations()[0]['nonlaunch'])

    def test_original_pre_submission_intent_is_positive_nonlaunch_and_not_replayed(self):
        pending = dict(ordinal=0, owner=self.owner, subject='a' * 64, nonce='b' * 32, phase='STARTING', pid=None,
            output_bytes=1048576, output_samples=1000)
        atomic(self.directory / 'command-000.json', encode(pending), replace=False)
        packet = self.packet()
        self.assertTrue(self.execution.stopped()[0]['nonlaunch'])
        with patch('adp.execution_ports.subprocess.Popen', side_effect=AssertionError('Cold prelaunch cannot dispatch')):
            with self.assertRaisesRegex(ADPError, 'already has a dispatch'):self.stage(packet=packet)

    def test_wrong_native_nonce_or_pid_never_supplies_stop(self):
        self.stage();rows = self.execution.stopped()
        for field in ('nonce', 'pid'):
            row = dict(rows[0]['intent'])
            if field == 'nonce':row['nonce'] = 'f' * 32
            else:row['pid'] += 1
            atomic(self.directory / 'command-000.json', encode(row))
            self.assertIsNone(self.execution.observations()[0]['stop'])
        atomic(self.directory / 'command-000.json', encode(rows[0]['intent']))
        self.assertEqual(self.execution.stopped(), rows)

    def test_completed_native_launch_failure_is_positive_nonlaunch_without_fake_stop(self):
        packet = self.packet()
        with patch('adp.execution_ports.subprocess.Popen', side_effect=OSError('Controlled native nonlaunch')):
            with self.assertRaisesRegex(ADPError, 'original stop/result reconciliation'):self.stage(packet=packet)
        rows = self.execution.stopped()
        self.assertTrue(rows[0]['nonlaunch']);self.assertIsNone(rows[0]['stop'])
        self.assertFalse((self.directory / 'stop-000.json').exists())
        with self.assertRaisesRegex(ADPError, 'already has a dispatch'):self.stage(packet=packet)

    def test_expired_clock_blocks_new_stage_but_preserves_original_late_stop(self):
        self.stage();rows = self.execution.stopped()
        other = LocalGitExecution(self.directory / 'expired', digest('expired'), self.bound, create=True)
        packet = self.packet()
        with patch('time.monotonic', return_value=(self.bound['started_ms'] + self.bound['limit_ms']) / 1000 + 1):
            with self.assertRaises(BudgetRefusal) as expired:self.stage(execution=other, packet=packet)
            self.assertEqual(expired.exception.reason, 'LOCAL_TIME_EXHAUSTED')
            self.assertEqual(self.execution.stopped(), rows)
        self.assertEqual(other.stopped(), [])

    def test_retained_output_requires_exact_stage_input_and_native_capture(self):
        packet = self.packet();argv = self.observer + ('--execute-local',)
        raw = self.stage(packet=packet);rows = self.execution.stopped()
        with patch('adp.execution_ports.subprocess.Popen', side_effect=AssertionError('No retained result launch')):
            self.assertEqual(self.execution.output(0, argv, packet), raw)
            for args, body in (([*argv, 'changed'], packet), (argv, b'changed')):
                with self.assertRaisesRegex(ADPError, 'input/result binding differs'):self.execution.output(0, args, body)
            atomic(self.directory / 'output-000.bin', b'changed\n')
            with self.assertRaisesRegex(ADPError, 'differs from stopped capture'):self.execution.output(0, argv, packet)
        self.assertEqual(self.execution.stopped(), rows)

    def test_missing_output_and_fifo_never_supply_result_or_another_dispatch(self):
        packet = self.packet();self.stage(packet=packet)
        path = self.directory / 'output-000.bin';original = path.read_bytes();path.unlink()
        with self.assertRaisesRegex(ADPError, 'captured command output is unavailable'):
            self.execution.captured(self.execution.stopped()[0])
        os.mkfifo(path, 0o600)
        try:
            with self.assertRaisesRegex(ADPError, 'Invalid protected captured'):self.execution.captured(self.execution.stopped()[0])
            with self.assertRaisesRegex(ADPError, 'already has a dispatch'):self.stage(packet=packet)
        finally:path.unlink();atomic(path, original)
        self.assertEqual(len(self.execution.stopped()), 1)

    def test_native_stage_output_overrun_keeps_authentic_measurement_and_stop(self):
        execution = LocalGitExecution(self.directory / 'small-result', digest('small-result'), self.bound,
            create=True, samples=1, payload_bytes=16)
        packet = self.packet()
        with self.assertRaises(ADPError):self.stage(execution=execution, packet=packet)
        rows = execution.stopped();self.assertEqual(len(rows), 1)
        self.assertGreater(rows[0]['stop']['capture']['bytes'], 16)
        self.assertEqual(len(execution.captured(rows[0], within_limits=False)), 17)
        with self.assertRaisesRegex(ADPError, 'exceeded its output allowance'):execution.captured(rows[0])

    def test_cleanup_rejects_mutation_entry_and_arbitrary_git_before_launch(self):
        cleanup = self.cleanup();packet = self.packet()
        for argv in (self.observer + ('--execute-local',), ('git', '-C', str(self.root), 'add', '--', 'product.py')):
            with patch('adp.execution_ports.subprocess.Popen', side_effect=AssertionError('Readback cannot mutate')):
                with self.assertRaisesRegex(ADPError, 'fixed local effect observer'):cleanup.run(argv, self.environment, packet, 8192)
        self.assertEqual(cleanup.stopped(), [])

    def test_pinning_and_observation_helpers_create_no_native_receipt_history(self):
        port = GitExecutionPort(Config(self.root, 'unused', 'fixture:repository'),
            bound_git_directory=self.root / '.git', execution=self.execution)
        for _ in range(5):self.assertEqual(port._value('rev-parse', 'HEAD'), value(self.root, 'rev-parse', 'HEAD'))
        self.assertEqual(self.execution.stopped(), [])
        self.assertEqual(list(self.directory.glob('command-*.json')), [])
        (self.root / '.git' / 'commondir').write_text('../foreign-common\n')
        with self.assertRaisesRegex(ADPError, 'Pinned product Git administration changed'):port._value('rev-parse', 'HEAD')
        self.assertEqual(self.execution.stopped(), [])

    def test_normal_large_repository_readback_has_no_listing_or_source_volume_quota(self):
        for n in range(4200):(self.root / ('ordinary-file-%04d-' % n + 'x' * 45)).write_text('ordinary\n')
        with (self.root / 'large-ordinary-data').open('wb') as stream:stream.truncate(33 * 1024 * 1024)
        git(self.root, 'add', '--all');git(self.root, 'commit', '-m', 'Ordinary repository inventory')
        (self.root / 'product.py').write_text(''.join('line_%d = %d\n' % (n, n) for n in range(200)))
        self.assertGreater(len(git(self.root, 'ls-files', '--stage', '-z')), 57344)
        self.assertGreater(git(self.root, 'diff', '--no-ext-diff', '--no-textconv', '--binary').count(b'\n'), 96)
        seal = source_seal(self.root);self.assertEqual(source_seal(self.root), seal)
        packet = self.packet()
        before = decode(self.stage(execution=self.cleanup('before'), packet=packet, readback=True), 8192)
        self.assertEqual(before['observation']['status'], 'ABSENT')
        self.assertNotIn('usage', before)
        staged = decode(self.stage(packet=packet), 8192)
        self.assertEqual(staged['observation']['status'], 'PRESENT')
        after = decode(self.stage(execution=self.cleanup('after'), packet=packet, readback=True), 8192)
        self.assertEqual(after['observation']['status'], 'PRESENT')
        self.assertEqual(source_seal(self.root), seal)
        commit = LocalGitExecution(self.directory / 'commit', digest('commit'), dict(self.bound,
            started_ms=int(time.monotonic() * 1000)), create=True)
        result = decode(self.stage(execution=commit, packet=self.packet('COMMIT')), 8192)['observation']
        self.assertEqual(tree_index_digest(self.root, result['revision']), index_digest(self.root))
        self.assertEqual(len(self.execution.stopped()), 1)
        self.assertEqual(len(commit.stopped()), 1)

    def test_source_streaming_keeps_original_digest_for_supported_small_inputs(self):
        (self.root / 'nested').mkdir()
        (self.root / 'nested' / 'ordinary').write_text('retained directory content\n')
        (self.root / 'unicode-ä').write_text('Unicode name\n')
        (self.root / 'line\nname').write_text('NUL-independent source inventory\n')
        (self.root / 'file-link').symlink_to('product.py')
        (self.root / 'directory-link').symlink_to('nested', target_is_directory=True)
        for admitted in ((), ('nested',)):
            # The retained v1 digest encoding is the compatibility oracle.
            rows = []
            for directory, names, files in os.walk(self.root, followlinks=False):
                names[:] = sorted(n for n in names if not (Path(directory) == self.root and n == '.git'))
                for name in sorted(files + names):
                    path = Path(directory) / name
                    relative = path.relative_to(self.root).as_posix()
                    if relative == '.git' or any(relative == a or relative.startswith(a + '/') for a in admitted):continue
                    metadata = path.lstat()
                    content = (os.readlink(path).encode() if stat.S_ISLNK(metadata.st_mode)
                        else b'' if stat.S_ISDIR(metadata.st_mode) else path.read_bytes())
                    rows.append((relative, metadata.st_mode, hashlib.sha256(content).hexdigest()))
            self.assertEqual(source_seal(self.root, admitted), digest(rows))

    def test_literal_old_observer_reply_retains_original_unchanged_meaning(self):
        from adp.execution_ports import local_observer_result
        reply = dict(observation=dict(status='ABSENT', reference=None, revision=None, body_digest=None),
            refusal=None, usage=dict(admitted=2, launched=2, samples=1, payload_bytes=10))
        self.assertEqual(local_observer_result(encode(reply)).status, 'ABSENT')
        invalid = dict(reply, usage=dict(admitted=2, launched=2, samples=97, payload_bytes=100))
        with self.assertRaisesRegex(ADPError, 'exceeded its original read allowance'):local_observer_result(encode(invalid))

    def test_linked_marker_replacement_after_original_read_refuses_before_mutation(self):
        from adp.execution_local_observer import observe
        linked = self.base / 'linked'
        git(self.root, 'worktree', 'add', '-b', 'linked-proof', str(linked))
        self.root = linked
        (linked / 'product.py').write_text('answer = 42\n')
        packet = decode(self.packet())
        packet['action']['source_ref'] = packet['action']['target'] = 'refs/heads/linked-proof'
        original, changed = administration(linked), []
        def move(path, **kwargs):
            actual = administration(path, **kwargs)
            if path == linked and not changed:
                marker = linked / '.git';raw, inode = marker.read_bytes(), marker.stat().st_ino
                atomic(marker, raw);changed.append(inode != marker.stat().st_ino)
            return actual
        with patch('adp.personal_git.administration', side_effect=move):
            with self.assertRaisesRegex(ADPError, 'Original pinned product administration changed'):
                observe(packet, execute=True)
        self.assertEqual(changed, [True])
        current = administration(linked)
        self.assertNotEqual(current['marker']['inode'], original['marker']['inode'])
        for key in ('root', 'directory', 'common'):self.assertEqual(current[key], original[key])
        self.assertEqual(git(linked, 'diff', '--cached', '--name-only'), b'')
        self.assertEqual((linked / 'product.py').read_text(), 'answer = 42\n')

    def test_actual_oversized_tree_path_refuses_without_whole_record_allocation(self):
        blob = git(self.root, 'hash-object', '-w', '--stdin', input=b'x').decode().strip()
        length = 12 * 1024 * 1024
        raw = b'100644 ' + b'a' * length + b'\0' + bytes.fromhex(blob)
        tree = git(self.root, 'hash-object', '-w', '-t', 'tree', '--stdin', input=raw).decode().strip()
        del raw
        tracemalloc.start()
        try:
            with self.assertRaisesRegex(ADPError, 'Native tree path cannot be represented'):
                tree_index_digest(self.root, tree)
            _, peak = tracemalloc.get_traced_memory()
        finally:tracemalloc.stop()
        # A regression assertion, not an execution quota: an unsupported native
        # record must not be materialized before its structural refusal.
        self.assertLess(peak, length)

    def test_literal_old_multicommand_receipts_remain_readable_without_new_dispatch(self):
        # Literal v1 parser fixture. These fixed stop fields do not claim a new
        # native launch or a semantic result; the next test covers real stops.
        commands = (('git', '-C', str(self.root), 'rev-parse', '--git-dir'),
            ('git', '-C', str(self.root), 'rev-parse', 'HEAD'))
        outputs = (b'.git\n', (value(self.root, 'rev-parse', 'HEAD') + '\n').encode())
        owner = self.execution._owner();owner['commands'] = 2
        atomic(self.directory / 'owner.json', encode(owner))
        for ordinal, (argv, output) in enumerate(zip(commands, outputs)):
            nonce = ('a' if ordinal == 0 else 'b') * 32
            caps = dict(output_bytes=1048576 - sum(map(len, outputs[:ordinal])), output_samples=1000 - ordinal)
            subject = digest(dict(owner=self.owner, ordinal=ordinal, argv=argv,
                input=hashlib.sha256(b'').hexdigest(), nonce=nonce, **caps))
            intent = dict(ordinal=ordinal, owner=self.owner, subject=subject, nonce=nonce,
                phase='RUNNING', pid=31000 + ordinal, **caps)
            stop = dict(request_digest=subject, pid=intent['pid'], status='EXITED', stopped=True, cli_exit=0,
                capture=dict(sha256=hashlib.sha256(output).hexdigest(), bytes=len(output), samples=output.count(b'\n'),
                    cli_started=True, launch_nonce=nonce, domain=self.bound['domain'],
                    started_ms=self.bound['started_ms'], stopped_ms=self.bound['started_ms'] + ordinal + 1))
            atomic(self.directory / ('command-%03d.json' % ordinal), encode(intent))
            atomic(self.directory / ('stop-%03d.json' % ordinal), encode(stop))
            atomic(self.directory / ('output-%03d.bin' % ordinal), output)
        retained = {path.name:path.read_bytes() for path in self.directory.iterdir()}
        packet = self.packet()
        cold = LocalGitExecution(self.directory, self.owner, self.bound)
        with patch('adp.execution_ports.subprocess.Popen', side_effect=AssertionError('Literal history cannot dispatch')):
            self.assertEqual(len(cold.stopped()), 2)
            for ordinal, (argv, output) in enumerate(zip(commands, outputs)):
                self.assertEqual(cold.output(ordinal, argv), output)
            with self.assertRaisesRegex(ADPError, 'already has a dispatch'):self.stage(execution=cold, packet=packet)
            with self.assertRaisesRegex(ADPError, 'binding changed'):
                LocalGitExecution(self.directory, self.owner, self.bound, payload_bytes=1048575)
        self.assertEqual({path.name:path.read_bytes() for path in self.directory.iterdir()}, retained)

    def test_native_local_deadline_reaps_git_filter_and_detached_descendant(self):
        script, gate, marker = (self.base / name for name in ('controlled-filter.py', 'block-filter', 'detached.pid'))
        script.write_text('import subprocess,sys,time\nfrom pathlib import Path\n'
            + 'if Path(' + repr(str(gate)) + ').exists():\n'
            ' child=subprocess.Popen([sys.executable,"-I","-B","-c","import time;time.sleep(30)"],start_new_session=True)\n'
            + ' Path(' + repr(str(marker)) + ').write_text(str(child.pid))\n'
            ' sys.stdin.buffer.read();time.sleep(30)\n'
            'else:sys.stdout.buffer.write(sys.stdin.buffer.read())\n')
        git(self.root, 'config', 'filter.bounded.clean', sys.executable + ' -I -B ' + str(script))
        (self.root / '.gitattributes').write_text('product.py filter=bounded\n')
        packet = self.packet();gate.touch()
        # A whole stage includes isolated Python/Git preparation. Expire the
        # original normal fixture bound only after a real filter child starts,
        # rather than assuming that preparation completes within 800ms.
        controlled = self.base / 'controlled-supervisor-clock.py'
        supervisor = Path(__import__('adp.execution_ports', fromlist=['x']).__file__).with_name('execution_supervisor.py')
        controlled.write_text('import runpy,sys,time\nfrom pathlib import Path\n'
            'real=time.monotonic;shift=[0]\n'
            'deadline=float(sys.argv[sys.argv.index("--monotonic-deadline")+1])\n'
            'def observed():\n'
            ' now=real()\n'
            + ' if not shift[0] and Path(' + repr(str(marker)) + ').exists():shift[0]=max(0,deadline+1-now)\n'
            ' return now+shift[0]\n'
            'time.monotonic=observed\n'
            + 'runpy.run_path(' + repr(str(supervisor)) + ',run_name="__main__")\n')
        launch = subprocess.Popen
        def spawned(argv, *args, **kwargs):
            if '--request-digest' in argv and '--execute-local' in argv:
                self.assertEqual(Path(argv[3]), supervisor)
                argv = (*argv[:3], str(controlled), *argv[4:])
            return launch(argv, *args, **kwargs)
        bound = dict(self.bound, started_ms=int(time.monotonic() * 1000))
        execution = LocalGitExecution(self.directory / 'finite-filter', self.owner, bound, create=True)
        started = time.monotonic()
        with patch('adp.execution_ports.subprocess.Popen', side_effect=spawned):
            with self.assertRaisesRegex(ADPError, 'did not complete successfully'):
                self.stage(execution=execution, packet=packet)
        self.assertLess(time.monotonic() - started, 4)
        records = execution.stopped();self.assertEqual(len(records), 1)
        self.assertEqual(records[0]['stop']['status'], 'TIMEOUT')
        self.assertTrue(records[0]['stop']['stopped'])
        self.assertTrue(records[0]['stop']['capture']['cli_started'])
        self.assertGreaterEqual(records[0]['stop']['capture']['stopped_ms'], bound['started_ms'] + bound['limit_ms'])
        self.assertTrue(marker.exists())
        with self.assertRaises(ProcessLookupError):os.kill(int(marker.read_text()), 0)
        with self.assertRaisesRegex(ADPError, 'already has a dispatch'):self.stage(execution=execution, packet=packet)

    def test_failed_running_save_reaps_actual_supervisor_and_keeps_nonce_proof(self):
        packet = self.packet();original, launch, children = atomic, subprocess.Popen, []
        def spawned(*args, **kwargs):
            process = launch(*args, **kwargs);children.append(process)
            self.addCleanup(lambda: process.stdin.close() if process.stdin is not None and not process.stdin.closed else None)
            return process
        def fail(path, raw, **kwargs):
            if path.name == 'command-000.json' and b'"RUNNING"' in raw:raise OSError('Controlled metadata write failure')
            return original(path, raw, **kwargs)
        with patch('adp.execution_ports.atomic', side_effect=fail), patch('adp.execution_ports.subprocess.Popen', side_effect=spawned):
            with self.assertRaisesRegex(ADPError, 'original stop/result reconciliation'):self.stage(packet=packet)
        records = self.execution.stopped();self.assertEqual(len(records), 1)
        self.assertEqual(records[0]['intent']['phase'], 'STARTING')
        self.assertTrue(records[0]['stop']['stopped'])
        self.assertEqual(records[0]['stop']['capture']['launch_nonce'], records[0]['intent']['nonce'])
        self.assertEqual(len(children), 1)
        self.assertTrue(children[0].stdin.closed, 'Failed parent bookkeeping must close its original input pipe')
        with self.assertRaisesRegex(ADPError, 'already has a dispatch'):self.stage(packet=packet)

    def test_missing_submitted_intent_or_owner_is_not_nonlaunch_and_cannot_remint(self):
        packet = self.packet();self.stage(packet=packet);(self.directory / 'command-000.json').unlink()
        with patch('adp.execution_ports.subprocess.Popen', side_effect=AssertionError('Missing submitted evidence cannot dispatch')):
            with self.assertRaisesRegex(ADPError, 'submitted local command intent is missing'):self.execution.stopped()
            with self.assertRaisesRegex(ADPError, 'submitted local command intent is missing'):self.stage(packet=packet)
        with self.assertRaisesRegex(ADPError, 'cannot be reminted'):
            LocalGitExecution(self.directory, self.owner, self.bound, create=True)
        (self.directory / 'owner.json').unlink()
        with self.assertRaisesRegex(ADPError, 'owner is unavailable; stop remains unknown'):
            LocalGitExecution(self.directory, self.owner, self.bound)

    def test_isolated_compound_startup_keeps_git_environment_without_untrusted_import(self):
        untrusted = self.base / 'untrusted';untrusted.mkdir();marker = untrusted / 'executed'
        (untrusted / 'argparse.py').write_text('from pathlib import Path\nPath(' + repr(str(marker))
            + ').touch()\nraise SystemExit(90)\n')
        temporary = self.base / 'git-temporary';temporary.mkdir()
        seen, clean = self.base / 'git-environment', self.base / 'environment-filter.py'
        clean.write_text('import os,sys\nfrom pathlib import Path\nPath(' + repr(str(seen))
            + ').write_text(os.environ["TMPDIR"])\nsys.stdout.buffer.write(sys.stdin.buffer.read())\n')
        git(self.root, 'config', 'filter.environment.clean', sys.executable + ' -I -B ' + str(clean))
        (self.root / '.gitattributes').write_text('product.py filter=environment\n')
        packet = self.packet();seen.unlink()
        environment = dict(self.environment, PYTHONPATH=str(untrusted), PYTHONHOME=str(untrusted / 'not-a-python-home'),
            TMPDIR=str(temporary))
        output = self.execution.run(self.observer + ('--execute-local',), environment, packet, 8192)
        self.assertEqual(decode(output, 8192)['observation']['status'], 'PRESENT')
        self.assertFalse(marker.exists())
        self.assertEqual(seen.read_text(), str(temporary))
        self.assertTrue(self.execution.stopped()[0]['stop']['stopped'])
        self.assertEqual(git(self.root, 'diff', '--cached', '--name-only'), b'product.py\n')

    def test_corrupt_capture_metrics_refuse_result_and_cannot_create_another_dispatch(self):
        packet = self.packet();result = self.stage(packet=packet)
        original = self.execution.stopped()[0]['stop']
        for metrics in (dict(bytes=0, samples=0), dict(samples=0)):
            wrong = deepcopy(original);wrong['capture'].update(metrics)
            atomic(self.directory / 'stop-000.json', encode(wrong))
            cold = LocalGitExecution(self.directory, self.owner, self.bound)
            self.assertTrue(cold.stopped()[0]['stop']['stopped'])
            with patch('adp.execution_ports.subprocess.Popen', side_effect=AssertionError('No corrupt-result replay')):
                with self.assertRaisesRegex(ADPError, 'differs from stopped capture'):cold.captured(cold.stopped()[0])
                with self.assertRaisesRegex(ADPError, 'already has a dispatch'):self.stage(execution=cold, packet=packet)
        atomic(self.directory / 'stop-000.json', encode(original))
        self.assertEqual(self.execution.output(0, self.observer + ('--execute-local',), packet), result)

    def test_unprotected_symlink_and_hardlinked_capture_cannot_supply_result(self):
        packet = self.packet();self.stage(packet=packet)
        path = self.directory / 'output-000.bin';original = path.read_bytes()
        foreign = self.base / 'replacement-output';atomic(foreign, original)
        for kind in ('unprotected', 'symlink', 'hardlink'):
            path.unlink()
            if kind == 'unprotected':atomic(path, original);path.chmod(0o644)
            elif kind == 'symlink':path.symlink_to(foreign)
            else:os.link(foreign, path)
            with self.subTest(kind=kind):
                self.assertTrue(self.execution.stopped()[0]['stop']['stopped'])
                with self.assertRaises(ADPError):self.execution.captured(self.execution.stopped()[0])
                with patch('adp.execution_ports.subprocess.Popen', side_effect=AssertionError('No untrusted capture replay')):
                    with self.assertRaisesRegex(ADPError, 'already has a dispatch'):self.stage(packet=packet)
        path.unlink();atomic(path, original)
        self.assertEqual(self.execution.output(0, self.observer + ('--execute-local',), packet), original)
