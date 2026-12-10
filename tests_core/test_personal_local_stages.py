"""Actual personal local boundaries with native controlled participants and Git."""
import unittest
from unittest.mock import patch

from adp.execution_ports import GitExecutionPort
from adp.execution_ports import LocalGitExecution
from adp.errors import ADPError
from adp.git import git, value
from adp.policy_types import Operation
from adp.schema import key
from adp.storage import atomic
import test_personal_attempt_recovery as fixtures


class PersonalLocalStageTests(unittest.TestCase):
    def setUp(self):
        self.f = fixtures.PersonalAttemptRecoveryTests('runTest')
        self.f.setUp();self.addCleanup(self.f.doCleanups)
        self.c = self.f.c

    def test_stage_settles_before_candidate_and_commit_has_distinct_current_clock(self):
        effect, execute = self.c.effect, self.c.workers.execute
        stages, clocks = [], {}
        def observed(name, *args, **kwargs):
            result = effect(name, *args, **kwargs)
            if name.startswith(('stage:', 'commit:')):
                coordination = self.c.record()['coordination']
                clocks[name.split(':', 1)[0]] = coordination['dispatch_clock']
                stages.append(coordination['permit']['token'])
                if name.startswith('stage:'):self.f.f.now += 200  # Late audit accounting, no fictitious monotonic delay.
            return result
        def participant(purpose, *args, **kwargs):
            if purpose == 'candidate':
                self.assertIsNone(self.c.record()['coordination'])
                self.assertIsNone(kwargs['deadline'])
                item = self.c.guard._snapshot(self.c.task_id, self.c.requirement('develop'))[2]
                self.assertIsNone(item['active'])
                self.assertTrue(item['last']['settlement']['accounting_after_reservation_utc'])
                self.assertEqual(item['last']['settlement']['facts']['effect'], 'PRESENT')
                self.assertIsNone(item['last']['settlement']['facts']['verdict'])
            return execute(purpose, *args, **kwargs)
        with patch.object(self.c, 'effect', side_effect=observed), patch.object(self.c.workers, 'execute', side_effect=participant):
            result = self.f.run_personal()
        self.assertEqual(result['status'], 'LOCAL_DRAFT_CODE_REVIEWED')
        self.assertEqual(len(set(stages)), 2)
        self.assertGreater(clocks['commit']['started_ms'], clocks['stage']['started_ms'])
        self.assertEqual([r['purpose'] for r in self.c.workers.records()].count('candidate'), 1)
        self.assertEqual(self.c.memory.observation()['tasks'][key(self.c.task_id)]['source_revision'], self.c.revision())

    def recovery_after_observed_git_effect(self, operation, *, late=False):
        effect, submit = self.c.effect, GitExecutionPort.submit
        injected, mutations = [], []
        def native(port, action, *args, **kwargs):
            if action['operation'] in (Operation.STAGE, Operation.COMMIT):mutations.append(action['operation'])
            return submit(port, action, *args, **kwargs)
        def interrupted(name, *args, **kwargs):
            result = effect(name, *args, **kwargs)
            if name.startswith(operation.lower() + ':') and not injected:
                injected.append(name)
                raise OSError('Controlled parent loss after observed native effect')
            return result
        with patch.object(GitExecutionPort, 'submit', native):
            with patch.object(self.c, 'effect', side_effect=interrupted):
                with self.assertRaises(OSError):self.f.run_personal()
            before = {r['request']['id']:r for r in self.c.workers.records()}
            candidate_count = sum(r['purpose'] == 'candidate' for r in before.values())
            if late:self.f.f.now += 200
            result = self.f.run_personal()
        self.assertEqual(result['status'], 'LOCAL_DRAFT_CODE_REVIEWED')
        after = {r['request']['id']:r for r in self.c.workers.records()}
        self.assertTrue(all(after[k] == v for k,v in before.items()))
        self.assertEqual(mutations.count(Operation.STAGE), 1)
        self.assertEqual(mutations.count(Operation.COMMIT), 1)
        self.assertEqual(sum(r['purpose'] == 'candidate' for r in after.values()), 1)
        self.assertEqual(candidate_count, 0 if operation == 'STAGE' else 1)
        self.assertEqual(sum(r['purpose'] == 'develop' for r in after.values()), 1)
        self.assertNotIn('execution_resources', self.c.memory.observation()['tasks'][key(self.c.task_id)])
        self.assertTrue(all(not a.get('readbacks') for a in self.c.record()['actions'].values()))

    def test_crash_after_observed_stage_reuses_exact_developer_and_original_local_effect(self):
        self.recovery_after_observed_git_effect('STAGE')

    def test_crash_after_observed_commit_reuses_exact_candidate_and_original_cas(self):
        self.recovery_after_observed_git_effect('COMMIT')

    def test_late_commit_readback_retains_earlier_judgments_without_old_dispatch_permission(self):
        self.recovery_after_observed_git_effect('COMMIT', late=True)

    def test_user_edit_after_candidate_is_preserved_and_prevents_commit(self):
        execute = self.c.workers.execute
        edited = []
        def participant(purpose, *args, **kwargs):
            result = execute(purpose, *args, **kwargs)
            if purpose == 'candidate':
                (self.personal_feature / 'product').write_text('answer = 99\n')
                edited.append(True)
            return result
        self.personal_feature = self.c.personal.feature
        with patch.object(self.c.workers, 'execute', side_effect=participant):
            with self.assertRaisesRegex(ADPError, 'Current staged source differs'):
                self.f.run_personal()
        self.assertEqual(edited, [True])
        self.assertEqual((self.personal_feature / 'product').read_text(), 'answer = 99\n')
        self.assertFalse(any(a['operation'] == 'COMMIT' for a in self.c.record()['actions'].values()))

    def test_index_race_before_write_tree_never_dispatches_ref_cas(self):
        import json
        import os
        import shutil
        import sys
        from adp.execution_ports import tree_index_digest
        from adp.schema import decode
        native, run, mutations = GitExecutionPort._git, LocalGitExecution.run, []
        base = self.f.f.base
        directory = base / 'controlled-git';directory.mkdir()
        raced, written, dispatched = (base / name for name in ('index-raced', 'written-tree', 'commit-cas'))
        real_git = shutil.which('git')
        wrapper = directory / 'git'
        wrapper.write_text('#!' + sys.executable + '\nimport json,os,subprocess,sys\nfrom pathlib import Path\n'
            + 'args=sys.argv[1:];real=' + repr(real_git) + '\n'
            + 'race=Path(' + repr(str(raced)) + ');written=Path(' + repr(str(written)) + ')\n'
            'root=Path(args[args.index("-C")+1])\n'
            'if args[-1:]==["write-tree"] and not race.exists():\n'
            ' race.write_text("actual child index race")\n (root/"product").write_text("answer = 99\\n")\n'
            ' subprocess.run([real,"-C",str(root),"add","--","product"],check=True)\n'
            ' result=subprocess.run([real,*args],stdout=subprocess.PIPE)\n written.write_bytes(result.stdout)\n'
            ' sys.stdout.buffer.write(result.stdout);sys.exit(result.returncode)\n'
            'if "update-ref" in args:\n'
            + ' with Path(' + repr(str(dispatched)) + ').open("a") as output:output.write(json.dumps(args)+"\\n")\n'
            'os.execv(real,[real,*args])\n')
        wrapper.chmod(0o700)
        def command(port, *args, **kwargs):
            if args[:1] == ('update-ref',):mutations.append(args)
            return native(port, *args, **kwargs)
        def child(execution, argv, environment, packet, limit):
            if '--execute-local' in argv and decode(packet)['action']['operation'] == 'COMMIT':
                environment = dict(environment, PATH=str(directory) + os.pathsep + environment['PATH'])
            return run(execution, argv, environment, packet, limit)
        with patch.object(GitExecutionPort, '_git', command), patch.object(LocalGitExecution, 'run', child):
            with self.assertRaises(ADPError):
                self.f.run_personal()
        self.assertEqual(raced.read_text(), 'actual child index race')
        self.assertTrue(written.exists())
        tree = written.read_text().strip()
        commit = next(a for a in self.c.record()['actions'].values() if a['operation'] == 'COMMIT')
        self.assertNotEqual(tree_index_digest(self.c.personal.feature, tree), commit['payload']['index_digest'])
        self.assertEqual(dispatched.read_text() if dispatched.exists() else '', '')
        self.assertEqual(len(mutations), 1)  # Original feature creation, no COMMIT CAS.
        self.assertEqual(mutations[0][-1], '0' * 40)
        self.assertEqual(value(self.c.personal.feature, 'rev-parse', 'HEAD'), self.c.personal.plan['checkout']['head'])
        self.assertEqual((self.c.personal.feature / 'product').read_text(), 'answer = 99\n')

    def test_positive_local_nonlaunch_admits_one_charged_successor_without_developer_repeat(self):
        import subprocess
        popen, lost = subprocess.Popen, []
        def launch(argv, *args, **kwargs):
            if '--request-digest' in argv and '--execute-local' in argv and not lost:
                lost.append(True)
                raise OSError('Controlled genuine local Popen failure')
            return popen(argv, *args, **kwargs)
        with patch('adp.execution_ports.subprocess.Popen', side_effect=launch):
            with self.assertRaises(ADPError):self.f.run_personal()
        self.assertEqual(lost, [True])
        before = {r['request']['id']:r for r in self.c.workers.records()}
        result = self.f.run_personal()
        self.assertEqual(result['status'], 'LOCAL_DRAFT_CODE_REVIEWED')
        after = {r['request']['id']:r for r in self.c.workers.records()}
        self.assertTrue(all(after[k] == v for k,v in before.items()))
        stages = [a for a in self.c.record()['actions'].values() if a['operation'] == 'STAGE']
        self.assertEqual(len(stages), 2)
        first = next(a for a in stages if a['local_predecessor'] is None)
        second = next(a for a in stages if a['local_predecessor'] is not None)
        self.assertEqual(second['local_predecessor'], first['local_attempt'])
        self.assertEqual(first['settlement']['facts']['effect'], 'ABSENT')
        self.assertEqual(first['settlement']['facts']['outcome'], 'ERROR')
        self.assertEqual(first['settlement']['facts']['dispatch'], 'NOT_DISPATCHED')
        self.assertEqual(first['settlement']['facts']['stop'], 'NOT_STARTED')
        self.assertIsNone(first['settlement']['facts']['verdict'])
        self.assertEqual(first['status'], 'SETTLED')
        self.assertEqual(second['status'], 'OBSERVED')
        self.assertEqual(sum(r['purpose'] == 'develop' for r in after.values()), 1)
        resources = self.c.guard._snapshot(self.c.task_id, self.c.requirement('develop'))[2]['resources']
        self.assertEqual(resources['schema_version'], 2)
        self.assertEqual(second['settlement']['facts']['logical_step'], first['settlement']['facts']['logical_step'])

    def test_missing_original_local_stop_blocks_readback_and_replacement_until_restored(self):
        effect, lost = self.c.effect, []
        def interrupted(name, *args, **kwargs):
            result = effect(name, *args, **kwargs)
            if name.startswith('stage:') and not lost:
                coordination = self.c.record()['coordination']
                original = self.c.original_local_execution(coordination)
                stop = sorted(original.directory.glob('stop-*.json'))[-1]
                lost.append((stop, stop.read_bytes()))
                stop.unlink()
                raise OSError('Controlled parent interruption with unavailable original stop')
            return result
        with patch.object(self.c, 'effect', side_effect=interrupted):
            with self.assertRaisesRegex(OSError, 'Controlled parent interruption with unavailable original stop'):self.f.run_personal()
        before = self.c.workers.records()
        with patch.object(LocalGitExecution, 'run', side_effect=AssertionError('Unknown stop cannot launch cleanup or effect')):
            with self.assertRaisesRegex(ADPError, 'stop receipt is missing or unconfirmed'):
                self.f.run_personal()
        self.assertEqual(self.c.workers.records(), before)
        coordination = self.c.record()['coordination']
        item = self.c.guard._snapshot(self.c.task_id, coordination['requirement'])[2]
        self.assertEqual(item['active']['id'], coordination['permit']['token'])
        self.assertNotIn('readbacks', coordination)
        atomic(lost[0][0], lost[0][1])  # Restore the original protected receipt, independent of umask.
        self.assertEqual(self.f.run_personal()['status'], 'LOCAL_DRAFT_CODE_REVIEWED')
        self.assertEqual(len([a for a in self.c.record()['actions'].values() if a['operation'] == 'STAGE']), 1)

    def test_user_edit_after_applied_commit_cannot_erase_authentic_local_settlement(self):
        effect, lost = self.c.effect, []
        def interrupted(name, *args, **kwargs):
            result = effect(name, *args, **kwargs)
            if name.startswith('commit:') and not lost:
                lost.append((self.c.record()['coordination']['permit']['token'], (self.c.personal.feature / 'product').read_bytes()))
                raise OSError('Controlled parent loss after authentic COMMIT observation')
            return result
        with patch.object(self.c, 'effect', side_effect=interrupted):
            with self.assertRaisesRegex(OSError, 'Controlled parent loss after authentic COMMIT observation'):self.f.run_personal()
        before = self.c.workers.records()
        (self.c.personal.feature / 'product').write_text('user_edit = 99\n')
        with self.assertRaisesRegex(ADPError, 'Original local facts settled; current owned source changed'):
            self.f.run_personal()
        self.assertEqual(self.c.workers.records(), before)
        self.assertEqual((self.c.personal.feature / 'product').read_text(), 'user_edit = 99\n')
        item = self.c.guard._snapshot(self.c.task_id, self.c.requirement('develop'))[2]
        self.assertIsNone(item['active']);self.assertIsNone(self.c.record()['coordination'])
        self.assertEqual(item['last']['settlement']['facts']['attempt'], lost[0][0])
        self.assertEqual(item['last']['settlement']['facts']['effect'], 'PRESENT')
        self.assertIsNone(item['last']['settlement']['facts']['verdict'])
        (self.c.personal.feature / 'product').write_bytes(lost[0][1])
        self.assertEqual(self.f.run_personal()['status'], 'LOCAL_DRAFT_CODE_REVIEWED')

    def test_original_zero_command_owner_settles_before_one_current_stage_successor(self):
        provider, stopped = self.c.provider, []
        def interrupted(root, permit, request, **kwargs):
            coord = (self.c.record() or {}).get('coordination')
            if request.operation == 'STAGE' and coord is not None and 'local_execution' in coord and not stopped:
                self.assertEqual(self.c.original_local_execution(coord).stopped(), [])
                self.assertIsNone(self.c.local_action(coord['label'])[1])
                stopped.append(coord['dispatch_clock'])
                raise OSError('Controlled failure between native owner and first effect intent')
            return provider(root, permit, request, **kwargs)
        with patch.object(self.c, 'provider', side_effect=interrupted):
            with self.assertRaises(OSError):self.f.run_personal()
        before = self.c.workers.records()
        from adp.runtime_limits import attempt_remaining, BudgetRefusal
        def expired_original(bound):
            if bound == stopped[0]:raise BudgetRefusal('LOCAL_TIME_EXHAUSTED', 'Controlled original LOCAL expiry')
            return attempt_remaining(bound)
        with patch('adp.runtime_limits.attempt_remaining', side_effect=expired_original):
            result = self.f.run_personal()
        self.assertEqual(result['status'], 'LOCAL_DRAFT_CODE_REVIEWED')
        after = {r['request']['id']:r for r in self.c.workers.records()}
        self.assertTrue(all(after[r['request']['id']] == r for r in before))
        stages = [a for a in self.c.record()['actions'].values() if a['operation'] == 'STAGE']
        self.assertEqual(len(stages), 2)
        first = next(a for a in stages if a.get('pre_effect'))
        self.assertEqual(first['settlement']['facts']['dispatch'], 'NOT_DISPATCHED')
        self.assertEqual(first['settlement']['facts']['stop'], 'NOT_STARTED')
        self.assertEqual(first['settlement']['facts']['effect'], 'NONE')
        second = next(a for a in stages if not a.get('pre_effect'))
        self.assertEqual(second['local_predecessor'], first['local_attempt'])

    def test_unknown_cleanup_stop_blocks_then_exact_receipt_refines_without_mutation_replay(self):
        submit, run, applied, lost = GitExecutionPort.submit, LocalGitExecution.run, [], []
        def parent_loss(port, action, *args, **kwargs):
            result = submit(port, action, *args, **kwargs)
            if action['operation'] == 'STAGE' and not applied:
                applied.append(action['local_attempt'])
                raise ADPError('Controlled parent interruption before local observation retention')
            return result
        with patch.object(GitExecutionPort, 'submit', parent_loss):
            with self.assertRaisesRegex(ADPError, 'Controlled parent interruption'):self.f.run_personal()
        before = self.c.workers.records()
        def unavailable(execution, *args, **kwargs):
            result = run(execution, *args, **kwargs)
            if execution.bound['kind'] == 'CLEANUP' and not lost:
                path = sorted(execution.directory.glob('stop-*.json'))[-1]
                lost.append((path, path.read_bytes()));path.unlink()
                raise OSError('Controlled original cleanup stop unavailable')
            return result
        with patch.object(LocalGitExecution, 'run', unavailable):
            with self.assertRaisesRegex(OSError, 'Controlled original cleanup stop unavailable'):self.f.run_personal()
        original_readbacks = self.c.record()['coordination']['readbacks']
        self.assertEqual(len(original_readbacks), 1)
        with patch.object(LocalGitExecution, 'run', side_effect=AssertionError('Unknown cleanup cannot overlap another child')):
            with self.assertRaisesRegex(ADPError, 'stop receipt is missing or unconfirmed'):self.f.run_personal()
        self.assertEqual(self.c.workers.records(), before)
        self.assertEqual(self.c.record()['coordination']['readbacks'], original_readbacks)
        atomic(lost[0][0], lost[0][1])  # Restore the original protected receipt, independent of umask.
        with patch.object(GitExecutionPort, 'submit', parent_loss):
            self.assertEqual(self.f.run_personal()['status'], 'LOCAL_DRAFT_CODE_REVIEWED')
        self.assertEqual(len([a for a in self.c.record()['actions'].values() if a['operation'] == 'STAGE']), 1)
        stage = next(a for a in self.c.record()['actions'].values() if a['operation'] == 'STAGE')
        self.assertEqual(len(stage['readbacks']), 1)
        self.assertEqual(len(self.c.local_readback_facts(stage)), 1)
        self.assertNotIn('execution_resources', self.c.memory.observation()['tasks'][key(self.c.task_id)])

    def test_readback_capacity_refuses_before_charge_or_launch_and_preserves_original_facts(self):
        from adp.schema import encode
        submit, applied = GitExecutionPort.submit, []
        def parent_loss(port, action, *args, **kwargs):
            result = submit(port, action, *args, **kwargs)
            if action['operation'] == 'STAGE' and not applied:
                applied.append(action['local_attempt'])
                raise ADPError('Controlled parent interruption before local observation retention')
            return result
        with patch.object(GitExecutionPort, 'submit', parent_loss):
            with self.assertRaisesRegex(ADPError, 'Controlled parent interruption'):self.f.run_personal()
        original, canonical = self.c.record(), self.c.memory.observation()
        readback = self.c.local_readback
        def smaller_storage(permit):
            # A lower disposable storage quota reaches the real admission
            # boundary without fabricating historical attempts or judgments.
            capacity = len(encode(self.c.record(), 131072)) + 32768 + 2047
            self.assertLess(capacity, 131072)
            with patch('adp.personal_runner.LIMIT', capacity):return readback(permit)
        with patch.object(self.c, 'local_readback', side_effect=smaller_storage), patch.object(
                LocalGitExecution, 'run', side_effect=AssertionError('Capacity refusal cannot launch a child')):
            with self.assertRaisesRegex(ADPError, 'capacity exhausted before local readback admission'):self.f.run_personal()
        self.assertEqual(self.c.record(), original)
        self.assertEqual(self.c.memory.observation(), canonical)
        self.assertFalse((self.c.personal.state / 'local-actions' / applied[0] / 'readbacks').exists())
        self.assertEqual(self.f.run_personal()['status'], 'LOCAL_DRAFT_CODE_REVIEWED')
        self.assertEqual(len([a for a in self.c.record()['actions'].values() if a['operation'] == 'STAGE']), 1)
