"""Actual M1 atomic Worker seeds survive both sides of Guard reservation."""
import unittest
from unittest.mock import patch

from adp.errors import ADPError
from adp.execution_types import Role
from adp.guard_types import Action, ActionKind
from adp.schema import key
import execution_fixtures as fixtures


class ConductorAtomicJobTests(unittest.TestCase):
    def setUp(self):
        self.f = fixtures.ExecutionFixture('runTest');self.f.setUp();self.addCleanup(self.f.doCleanups)
        self.c, self.memory, self.admission = self.f.conductor, self.f.memory, self.f.admissions[0]
        self.generation = self.memory.observation()['state']['generation']
        self.c._admit(self.admission, self.f.readiness.observe(), self.generation)

    def job(self):
        return self.c._job(self.admission, Role.DEVELOPER, self.generation)

    def test_seed_commit_reply_loss_keeps_one_assignment_and_one_complete_undispatched_seed(self):
        seed = self.c.journal.seed_job
        def lost(*args):
            seed(*args)
            raise OSError('Controlled lost seed checkpoint reply')
        with patch.object(self.c.journal, 'seed_job', side_effect=lost):
            with self.assertRaisesRegex(OSError, 'Controlled lost seed'):self.job()
        before = self.memory.observation()
        assignments = before['tasks'][key(self.admission.task_id)]['assignments']
        jobs = self.c._task(self.admission)['jobs']
        self.assertEqual(len(assignments), 1);self.assertEqual(len(jobs), 1)
        original = next(iter(jobs.values()))
        self.assertIsNone(original['permit']);self.assertEqual(original['dispatch_state'], 'PREPARED')
        self.assertIsNone(self.c.guard._snapshot(self.admission.task_id, self.c._requirement(self.admission))[2]['active'])
        identifier, current = self.job()
        self.assertEqual(current['request_id'], original['request_id'])
        self.assertEqual(current['request_digest'], original['request_digest'])
        self.assertEqual(current['seed'], original['seed'])
        self.assertEqual(set(self.c._task(self.admission)['jobs']), {identifier})
        self.assertEqual(self.memory.observation()['tasks'][key(self.admission.task_id)]['assignments'], assignments)
        self.assertEqual(self.f.runtime.dispatch_count, 0)

    def test_guard_reply_loss_adopts_exact_original_token_without_another_attempt(self):
        change = self.c.journal.change
        def lost(callback):
            item = self.c.guard._snapshot(self.admission.task_id, self.c._requirement(self.admission))[2]
            if item['active'] is not None:raise OSError('Controlled interruption before seed permit binding')
            return change(callback)
        with patch.object(self.c.journal, 'change', side_effect=lost):
            with self.assertRaisesRegex(OSError, 'Controlled interruption'):self.job()
        before = self.c.guard._snapshot(self.admission.task_id, self.c._requirement(self.admission))[2]
        self.assertIsNotNone(before['active'])
        identifier, current = self.job()
        after = self.c.guard._snapshot(self.admission.task_id, self.c._requirement(self.admission))[2]
        self.assertEqual(after, before)
        self.assertEqual(current['permit']['token'], before['active']['id'])
        self.assertEqual(len(self.c._task(self.admission)['jobs']), 1)
        self.assertEqual(self.f.runtime.dispatch_count, 0)

    def test_failure_before_atomic_checkpoint_cannot_leave_an_assignment_or_job(self):
        before = self.memory.observation()
        with patch.object(self.memory, '_checkpoint', side_effect=OSError('Controlled checkpoint not committed')):
            with self.assertRaisesRegex(OSError, 'Controlled checkpoint'):self.job()
        self.assertEqual(self.memory.observation(), before)
        self.assertFalse(self.c._task(self.admission)['jobs'])
        self.assertEqual(self.f.runtime.dispatch_count, 0)

    def test_unrelated_guard_action_cannot_supply_a_seed_permit(self):
        seed = self.c.journal.seed_job
        def lost(*args):seed(*args);raise OSError('Controlled lost seed reply')
        with patch.object(self.c.journal, 'seed_job', side_effect=lost):
            with self.assertRaises(OSError):self.job()
        self.c.guard.begin(self.admission.task_id, self.c._requirement(self.admission),
            Action('operator:other', ActionKind.CHECK, 'another exact action', 'different observed fact'))
        before = self.memory.observation()
        with self.assertRaisesRegex(ADPError, 'Another Guard admission'):self.job()
        self.assertEqual(self.memory.observation(), before)
        self.assertEqual(self.f.runtime.dispatch_count, 0)

    def test_missing_historical_seed_does_not_authorize_another_assignment(self):
        self.memory.assign(self.admission.task_id, 'worker:' + 'b' * 64)
        before = self.memory.observation()
        with self.assertRaisesRegex(ADPError, 'unfinished original assignment'):self.job()
        self.assertEqual(self.memory.observation(), before)
        self.assertFalse(self.c._task(self.admission)['jobs'])
        self.assertEqual(self.f.runtime.dispatch_count, 0)
