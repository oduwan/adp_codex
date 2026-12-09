"""One original task resource allowance across physical owners and cold replay."""
from copy import deepcopy
import unittest
import time
from unittest.mock import patch

from adp.discovery_schema import digest
from adp.errors import ADPError
from adp.guard import ProgressGuard
from adp.guard_schema import task_resources
from adp.runtime_limits import BudgetRefusal, clock_domain, clock_identity
from adp.schema import key
import test_execution_clocks as fixtures


class TaskResourceTests(unittest.TestCase):
    def setUp(self):
        self.f = fixtures.ExecutionClockTests('runTest');self.f.setUp();self.addCleanup(self.f.doCleanups)
        self.memory, self.guard, self.authority = self.f.memory, self.f.guard, self.f.authority
        self.limits = dict(network_requests=2, reconciliations=2)

    def step(self, operation, operands, *, task='task'):
        subject = self.guard.task_resource_subject(task, operation, operands)
        proof = self.authority.attest(subject, 'task-resources/' + operation)
        return self.guard.task_resource(task, operation, operands, proof)

    def charge(self, name, network=1, reconciliation=0):
        return self.step('charge', dict(id=digest(name), network_requests=network, reconciliations=reconciliation))

    def test_explicit_original_admission_and_closed_task_schema_without_legacy_mutation(self):
        before = self.memory.observation()
        self.assertNotIn('execution_resources', before['tasks'][key('task')])
        admitted = self.step('admit', self.limits)
        self.assertEqual(admitted['used'], dict(network_requests=0, reconciliations=0))
        self.assertEqual(admitted['limits'], self.limits)
        self.assertEqual(admitted['charges'], [])
        self.assertEqual(self.memory.observation()['state']['progress_guard'], before['state']['progress_guard'])

    def test_original_charge_identity_is_exact_once_after_nested_charges_and_restart(self):
        self.step('admit', self.limits)
        self.charge('outer');self.charge('inner', reconciliation=1)
        before = self.memory.observation()
        self.guard = ProgressGuard(self.memory, authority=self.authority, clock=lambda:self.f.now)
        replay = self.charge('outer')
        self.assertEqual(replay['used'], dict(network_requests=2, reconciliations=1))
        self.assertEqual(len(replay['charges']), 2)
        self.assertEqual(self.memory.observation(), before)
        last = self.charge('local-readback', network=0, reconciliation=1)
        self.assertEqual(last['used'], self.limits)
        self.assertEqual(len(last['charges']), 3)

    def test_exhaustion_and_same_admission_never_refill_or_create_semantic_failure(self):
        self.step('admit', self.limits);self.charge('first');self.charge('second')
        before = self.memory.observation()
        with self.assertRaises(BudgetRefusal) as exhausted:self.charge('third')
        self.assertEqual(exhausted.exception.reason, 'RESOURCE_LIMIT_EXHAUSTED')
        same = self.step('admit', self.limits)
        self.assertEqual(same['used']['network_requests'], 2)
        with self.assertRaisesRegex(ADPError, 'cannot be replaced or refilled'):
            self.step('admit', dict(self.limits, network_requests=3))
        self.assertEqual(self.memory.observation(), before)

    def test_conflicting_charge_identity_is_immutable(self):
        self.step('admit', self.limits);self.charge('original')
        before = self.memory.observation()
        with self.assertRaisesRegex(ADPError, 'charge conflicts'):
            self.charge('original', network=0, reconciliation=1)
        self.assertEqual(self.memory.observation(), before)

    def test_another_task_or_changed_current_context_cannot_replay_original_authority(self):
        self.step('admit', self.limits)
        operands = dict(id=digest('original'), network_requests=1, reconciliations=0)
        proof = self.authority.attest(self.guard.task_resource_subject('task', 'charge', operands), 'task-resources/charge')
        self.memory.add_task('separately-approved-child', 'a' * 40)
        self.step('admit', self.limits, task='separately-approved-child')
        before = self.memory.observation()
        with self.assertRaises(ADPError):self.guard.task_resource('separately-approved-child', 'charge', operands, proof)
        self.assertEqual(self.memory.observation(), before)
        self.memory.set_revision('task', 'b' * 40)
        with self.assertRaises(ADPError):self.guard.task_resource('task', 'charge', operands, proof)
        current = self.charge('original')
        self.assertEqual(current['used']['network_requests'], 1)
        child = self.memory.observation()['tasks'][key('separately-approved-child')]['execution_resources']
        self.assertEqual(child['used']['network_requests'], 0)

    def test_closed_accounting_rejects_duplicate_or_forged_usage_and_boolean_units(self):
        valid = self.step('admit', self.limits);valid = self.charge('first')
        cases = []
        wrong = deepcopy(valid);wrong['charges'].append(wrong['charges'][0]);cases.append(wrong)
        wrong = deepcopy(valid);wrong['used']['network_requests'] = 0;cases.append(wrong)
        wrong = deepcopy(valid);wrong['charges'][0][1] = True;cases.append(wrong)
        wrong = deepcopy(valid);wrong['limits']['network_requests'] = True;cases.append(wrong)
        for wrong in cases:
            with self.assertRaises(ADPError):task_resources(wrong)
        before = self.memory.observation()
        with self.assertRaisesRegex(ADPError, 'Invalid physical task resource charge'):
            self.step('charge', dict(id=digest('boolean'), network_requests=True, reconciliations=0))
        self.assertEqual(self.memory.observation(), before)

    def test_bounded_factual_charge_after_task_expiry_never_renews_execution_clock(self):
        self.step('admit', self.limits)
        self.f.step('admit', allowance_ms=1000)
        clock = self.memory.observation()['tasks'][key('task')]['execution_clock']
        domain, at = clock_domain(), int(time.monotonic() * 1000)
        self.f.step('start', identity=clock_identity(clock, domain, at), domain=domain, at_ms=at, limit_ms=1000)
        original = self.memory.observation()['tasks'][key('task')]['execution_clock']
        with patch('time.monotonic', return_value=at / 1000 + 2):
            with self.assertRaises(BudgetRefusal):self.guard._task_remaining(self.memory.observation()['tasks'][key('task')])
            charged = self.charge('separately-authenticated-factual-readback', network=0, reconciliation=1)
            self.assertEqual(charged['used'], dict(network_requests=0, reconciliations=1))
            self.assertEqual(self.memory.observation()['tasks'][key('task')]['execution_clock'], original)
            with self.assertRaises(BudgetRefusal):self.guard._task_remaining(self.memory.observation()['tasks'][key('task')])
