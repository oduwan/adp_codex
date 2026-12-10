"""General local-stage recovery through real Guard, M1 and native Git owners.

Participants and failures are controlled; no live model, provider or target is
used. Cleanup checks execute the fixed original read-only observer.
"""
from copy import deepcopy
import os
import shutil
import sys
import unittest
from unittest.mock import patch

from adp.errors import ADPError
from adp.execution_memory import invocation_lock
from adp.execution_ports import LocalGitExecution, local_readback_facts
from adp.execution_types import Role
from adp.policy_types import Operation, Request
from adp.storage import atomic
from adp.schema import key
from execution_fixtures import ExecutionFixture


class GeneralLocalRecoveryTests(unittest.TestCase):
    def fixture(self):
        f = ExecutionFixture('runTest'); f.setUp(); self.addCleanup(f.doCleanups)
        f.c, f.admission = f.conductor, f.admissions[0]
        f.generation = f.memory.observation()['state']['generation']
        with invocation_lock(f.memory.control):
            f.c._admit(f.admission, f.readiness.observe(), f.generation)
            # Original explicit task authority, distinct from the ordinary
            # 300-second local attempt. No production allowance is changed.
            operands = {'allowance_ms': 1800000}
            subject = f.guard.clock_subject(f.admission.task_id, 'admit', operands)
            proof = f.authority.grant(purpose='task-clock/admit', subject=subject)
            f.guard.task_clock(f.admission.task_id, 'admit', operands, proof)
            f.assignment, job = f.c._job(f.admission, Role.DEVELOPER, f.generation)
            _, f.job = f.c._worker(f.admission, f.assignment, job, f.generation)
        return f

    def stage(self, f):
        return f.c._action(f.admission, f.job,
            Request(Operation.STAGE, paths=('product.py',)), f.generation)

    def action(self, f):
        return f.c._job_action(f.admission, f.job, Operation.STAGE)

    def item(self, f):
        return f.guard._snapshot(f.admission.task_id, f.c._requirement(f.admission))[2]

    def facts(self, f, row=None):
        row = row or self.action(f)
        return f.c._facts_at(f.admission, row['local']['facts_checkpoint'], row['local']['permit']['token'])

    def native(self, f, row=None):
        row = row or self.action(f); local = row['local']
        return LocalGitExecution(f.memory.control / 'local-actions' / local['permit']['token'],
            local['permit']['token'], local['clock'])

    def stop_before_settlement(self, f):
        with patch.object(f.c, '_settle_local', side_effect=OSError('Controlled parent loss before settlement')):
            with self.assertRaisesRegex(OSError, 'parent loss before settlement'):
                self.stage(f)
        row = self.action(f)
        self.assertEqual(row['status'], 'SUBMITTED')
        self.assertTrue(self.native(f).stopped()[0]['stop']['stopped'])
        return row

    def test_bind_reply_loss_then_expiry_retains_nonlaunch_and_one_successor(self):
        f = self.fixture(); bind = f.guard.bind_dispatch_clock; captured = {}
        def lost(*args, **kwargs):
            bound = bind(*args, **kwargs); captured.setdefault('bound', bound)
            raise OSError('Controlled original dispatch-clock reply loss')
        with invocation_lock(f.memory.control):
            with patch.object(f.guard, 'bind_dispatch_clock', side_effect=lost):
                with self.assertRaisesRegex(OSError, 'dispatch-clock reply loss'): self.stage(f)
            original = deepcopy(self.action(f)); facts = self.facts(f, original)
            self.assertEqual((facts['dispatch'], facts['stop'], facts['outcome']),
                ('NOT_DISPATCHED', 'NOT_STARTED', 'NOTRUN'))
            self.assertIsNone(self.item(f)['active'])
            bound = captured['bound']; now = (bound['started_ms'] + bound['limit_ms'] + 1) / 1000
            # Stop after the successor's own bound is committed; no process is
            # launched under a synthetic clock.
            with patch('time.monotonic', return_value=now), patch.object(f.guard, 'bind_dispatch_clock', side_effect=lost):
                with self.assertRaisesRegex(OSError, 'dispatch-clock reply loss'): self.stage(f)
            rows = [r for r in f.c.journal.inspect()['state']['execution']['actions'].values()
                if r.get('local', {}).get('logical_step') == original['local']['logical_step']]
            self.assertEqual(len(rows), 2)
            child = next(r for r in rows if r['local']['predecessor'] == original['local']['permit']['token'])
            self.assertEqual(self.facts(f, original), facts)
            self.assertEqual(self.facts(f, child)['predecessor'], original['local']['permit']['token'])
            self.assertEqual(self.item(f)['last']['settlement']['lineage']['ordinal'], 2)
            self.assertEqual(f.runtime.dispatch_count, 1)

    def test_canonical_settlement_reply_gap_adopts_original_facts_after_time_advance(self):
        f = self.fixture(); settle = f.guard.settle
        def lost(*args, **kwargs):
            settle(*args, **kwargs); raise OSError('Controlled canonical settlement reply loss')
        with invocation_lock(f.memory.control):
            with patch.object(f.guard, 'settle', side_effect=lost):
                with self.assertRaisesRegex(OSError, 'canonical settlement reply loss'): self.stage(f)
            self.assertIsNone(self.action(f)['local']['facts_checkpoint'])
            original = deepcopy(self.item(f)['last']['settlement']['facts']); f.now += 50
            self.assertEqual(self.stage(f).status, 'PRESENT')
            self.assertEqual(self.facts(f), original)
            self.assertEqual(len(self.native(f).observations()), 1)
            self.assertEqual(f.runtime.dispatch_count, 1)

    def test_user_edit_after_native_stop_preserves_facts_and_refuses_adoption(self):
        f = self.fixture()
        with invocation_lock(f.memory.control):
            row = self.stop_before_settlement(f)
            product = f.c._project(f.admission).root / 'product.py'
            product.write_text('operator bytes after native stop\n')
            with self.assertRaisesRegex(ADPError, 'Local output changed'):
                f.c._settle_local(f.admission, f.c._stage_id(row['local']), row)
            facts = self.facts(f)
            self.assertEqual((facts['stop'], facts['effect'], facts['risk']), ('STOPPED', 'PRESENT', None))
            self.assertIsNone(self.item(f)['active'])
            self.assertEqual(product.read_text(), 'operator bytes after native stop\n')
            self.assertEqual(f.runtime.dispatch_count, 1)

    def test_quiescent_clock_requires_exact_stopped_job_assignment_mapping(self):
        f = self.fixture()
        original = f.memory.observation()
        state, task = deepcopy(original['state']), deepcopy(original['tasks'][key(f.admission.task_id)])
        assignment = task['assignments'][f.assignment]
        job = state['execution']['tasks'][task['key']]['jobs'][f.assignment]
        # Only the parent projection is pending; the real original Worker has
        # already produced its authenticated canonical STOPPED facts.
        assignment.update(status='pending', result=None)
        job['status'] = 'RUNNING'
        f.guard._clock_quiescent(state, task)
        for field in ('repository', 'task', 'worker', 'generation', 'source', 'request', 'logical'):
            with self.subTest(field=field):
                wrong_state, wrong_task = deepcopy(state), deepcopy(task)
                current = wrong_state['execution']['tasks'][wrong_task['key']]['jobs'][f.assignment]
                pending = wrong_task['assignments'][f.assignment]
                baseline = current['permit']['decision']['baseline']
                if field == 'repository': baseline['repository_id'] = 'foreign:repository'
                elif field == 'task': baseline['task_key'] = 'f' * 64
                elif field == 'worker': pending['worker'] = 'worker:' + 'f' * 64
                elif field == 'generation': pending['generation'] += 1
                elif field == 'source': pending['source_revision'] = 'f' * 40
                elif field == 'request': current['request_id'] = 'e' * 64
                else: current['seed']['logical_step'] = 'd' * 64
                with self.assertRaisesRegex(ADPError, 'Active or uncertain assignments cannot be paused'):
                    f.guard._clock_quiescent(wrong_state, wrong_task)
        self.assertEqual(f.memory.observation(), original)
        self.assertEqual(f.runtime.dispatch_count, 1)

    def test_stale_prepared_snapshot_cannot_override_submitted_missing_owner(self):
        f = self.fixture(); recover = f.c._recover_stage_binding; captured = {}
        def remember(*args, **kwargs):
            row = recover(*args, **kwargs)
            if row['status'] == 'PREPARED' and row['local']['permit'] is not None and row['local']['clock'] is not None:
                captured.setdefault('prepared', deepcopy(row))
            return row
        with invocation_lock(f.memory.control):
            with patch.object(f.c, '_recover_stage_binding', side_effect=remember), patch.object(
                    f.c, '_settle_local', side_effect=OSError('Controlled parent loss')), patch.object(
                    LocalGitExecution, 'run', side_effect=OSError('Controlled no native launch')):
                with self.assertRaisesRegex(OSError, 'parent loss'): self.stage(f)
            row, stale = self.action(f), captured['prepared']
            self.assertEqual((row['status'], stale['status']), ('SUBMITTED', 'PREPARED'))
            directory = self.native(f).directory
            quarantine = directory.with_name(directory.name + '-retained-original'); directory.rename(quarantine)
            with self.assertRaises(ADPError):
                f.c._settle_local(f.admission, f.c._stage_id(row['local']), stale)
            self.assertTrue(quarantine.exists())
            self.assertEqual(self.action(f)['status'], 'SUBMITTED')
            self.assertEqual((self.item(f)['active']['facts']['dispatch'], self.item(f)['active']['facts']['stop']),
                ('UNKNOWN', 'UNKNOWN'))
            self.assertFalse(f.guard.retryable(self.item(f)['active']['facts']))

    def test_nonlaunch_settlement_survives_missing_observation_projection(self):
        f = self.fixture(); bind, settle = f.guard.bind_dispatch_clock, f.guard.settle
        def lost_bind(*args, **kwargs):
            bind(*args, **kwargs); raise OSError('Controlled bound reply loss')
        def lost_settle(*args, **kwargs):
            settle(*args, **kwargs); raise OSError('Controlled nonlaunch fact reply loss')
        with invocation_lock(f.memory.control):
            with patch.object(f.guard, 'bind_dispatch_clock', side_effect=lost_bind), patch.object(
                    f.guard, 'settle', side_effect=lost_settle):
                with self.assertRaisesRegex(OSError, 'nonlaunch fact reply loss'): self.stage(f)
            row = self.action(f); original = deepcopy(self.item(f)['last']['settlement']['facts'])
            self.assertIsNone(row['observation']); self.assertIsNone(row['local']['facts_checkpoint'])
            f.now += 30
            observed, facts = f.c._settle_local(f.admission, f.c._stage_id(row['local']), row)
            self.assertEqual(observed.status, 'UNKNOWN'); self.assertEqual(facts, original)
            self.assertIsNotNone(self.action(f)['observation']); self.assertEqual(self.facts(f), original)
            self.assertFalse((f.memory.control / 'local-actions' / row['local']['permit']['token']).exists())

    def test_unavailable_readback_records_original_stop_before_later_effect_recovery(self):
        f = self.fixture()
        with invocation_lock(f.memory.control):
            row = self.stop_before_settlement(f); aid = f.c._stage_id(row['local'])
            with patch.object(LocalGitExecution, 'output', side_effect=ADPError('Controlled original result unavailable')), patch.object(
                    LocalGitExecution, 'run', side_effect=ADPError('Controlled readback unavailable')):
                with self.assertRaisesRegex(ADPError, 'result/readback is unavailable'):
                    f.c._settle_local(f.admission, aid, row)
            facts = self.item(f)['active']['facts']
            self.assertEqual((facts['stop'], facts['effect']), ('STOPPED', 'UNKNOWN'))
            self.assertFalse(f.guard.retryable(facts))
            observed, facts = f.c._settle_local(f.admission, aid, self.action(f))
            self.assertEqual((observed.status, facts['stop']), ('PRESENT', 'STOPPED'))
            self.assertIsNone(self.item(f)['active'])
            self.assertEqual(len(self.native(f).observations()), 1)

    def test_unknown_cleanup_stop_fences_even_cached_effect_until_original_receipt_returns(self):
        f = self.fixture()
        with invocation_lock(f.memory.control):
            self.assertEqual(self.stage(f).status, 'PRESENT')
            row = self.action(f); aid = f.c._stage_id(row['local']); original = deepcopy(self.facts(f))
            argv, packet = f.c._project(f.admission).git_port.local_packet(row,
                row['local']['administration'], expected_author=row['local']['author'])
            readback = f.c._local_readback(f.admission, aid)
            environment = {n: os.environ[n] for n in ('PATH', 'LANG', 'LC_ALL', 'TMPDIR', 'HOME') if n in os.environ}
            readback.run(argv, environment, packet, 8192)
            stop_path = readback.directory / 'stop-000.json'; raw = stop_path.read_bytes(); stop_path.unlink()
            before = deepcopy(self.action(f)['local']['readbacks'])
            actions_before = deepcopy(f.c.journal.inspect()['state']['execution']['actions'])
            with patch.object(LocalGitExecution, 'run', side_effect=AssertionError('Unknown cleanup cannot overlap another child')):
                with self.assertRaisesRegex(ADPError, 'result/readback is unavailable'):
                    f.c._settle_local(f.admission, aid, self.action(f))
                # A cached Stage result must not admit the next mutation while
                # its newer cleanup child has an unconfirmed whole-tree stop.
                with self.assertRaisesRegex(ADPError, 'stop receipt is missing or unconfirmed'):
                    f.c._action(f.admission, f.job,
                        Request(Operation.COMMIT, summary=f.admission.summary), f.generation)
            self.assertEqual(self.action(f)['local']['readbacks'], before)
            self.assertEqual(f.c.journal.inspect()['state']['execution']['actions'], actions_before)
            self.assertEqual(self.facts(f), original)
            atomic(stop_path, raw)
            observed, facts = f.c._settle_local(f.admission, aid, self.action(f))
            self.assertEqual(observed.status, 'PRESENT'); self.assertEqual(facts, original)
            self.assertEqual(self.action(f)['local']['readbacks'], before)
            self.assertEqual(len(self.native(f).observations()), 1)

    def test_stopped_failed_cleanup_allows_one_bounded_reread_without_mutation_replay(self):
        f = self.fixture(); run, output = LocalGitExecution.run, LocalGitExecution.output
        wrapper = f.base / 'git-wrapper'; wrapper.mkdir(); marker = f.base / 'pause-first-git'
        marker.write_text('one controlled blocked read\n')
        real_git = shutil.which('git'); self.assertIsNotNone(real_git)
        executable = wrapper / 'git'
        executable.write_text('#!' + sys.executable + '\nimport os,sys,time\nfrom pathlib import Path\n'
            + 'marker=Path(' + repr(str(marker)) + ')\n'
            + 'if marker.exists():\n marker.unlink()\n time.sleep(30)\n'
            + 'os.execv(' + repr(real_git) + ',[' + repr(real_git) + ',*sys.argv[1:]])\n')
        executable.chmod(0o700)
        def unavailable_original(native, *args, **kwargs):
            if native.bound['kind'] == 'LOCAL': raise ADPError('Controlled original reply unavailable')
            return output(native, *args, **kwargs)
        def bounded_cleanup(native, argv, environment, packet, limit):
            if native.bound['kind'] == 'CLEANUP':
                environment = {**environment, 'PATH': str(wrapper) + os.pathsep + environment.get('PATH', '')}
            return run(native, argv, environment, packet, limit)
        with invocation_lock(f.memory.control):
            row = self.stop_before_settlement(f); aid = f.c._stage_id(row['local'])
            with patch.object(LocalGitExecution, 'output', unavailable_original), patch.object(LocalGitExecution, 'run', bounded_cleanup):
                with self.assertRaisesRegex(ADPError, 'result/readback is unavailable'):
                    f.c._settle_local(f.admission, aid, row)
                original = deepcopy(self.action(f)['local']['readbacks'])
                self.assertEqual(len(original), 1)
                base = self.native(f).directory / 'readbacks'
                first = local_readback_facts(base, original)[0]['commands'][0]['stop']
                self.assertEqual(first['status'], 'TIMEOUT'); self.assertTrue(first['stopped'])
                self.assertEqual(self.item(f)['active']['facts']['effect'], 'UNKNOWN')
                observed, facts = f.c._settle_local(f.admission, aid, self.action(f))
            entries = self.action(f)['local']['readbacks']
            self.assertEqual((observed.status, facts['stop'], facts['effect']), ('PRESENT', 'STOPPED', 'PRESENT'))
            self.assertEqual(len(entries), 2); self.assertEqual(entries[0], original[0])
            self.assertNotEqual(entries[0]['id'], entries[1]['id'])
            self.assertTrue(all(entry['clock']['kind'] == 'CLEANUP' and entry['clock']['limit_ms'] == 5000 for entry in entries))
            self.assertEqual(self.item(f)['last']['settlement']['lineage']['ordinal'], 1)
            self.assertEqual(len(self.native(f).observations()), 1); self.assertEqual(f.runtime.dispatch_count, 1)


if __name__ == '__main__':
    unittest.main()
