"""Frozen historical meters and ordinary bounded reads without a new task cap."""
from copy import deepcopy
import time
import unittest
from unittest.mock import patch

from adp.discovery_schema import digest
from adp.errors import ADPError
from adp.guard_schema import task_resources
from adp.memory import Memory
from adp.network_git import GitHubCAS, GitHubTarget
from adp.network_http import Response
from adp.runtime_limits import RuntimeLimits, RuntimeSettings, clock_domain, clock_identity
from adp.schema import key
import test_execution_clocks as fixtures


class TaskResourceTests(unittest.TestCase):
    def setUp(self):
        self.f = fixtures.ExecutionClockTests('runTest');self.f.setUp();self.addCleanup(self.f.doCleanups)
        self.memory, self.guard = self.f.memory, self.f.guard
        self.original = dict(schema_version=1, limits=dict(network_requests=1, reconciliations=1),
            used=dict(network_requests=1, reconciliations=1), charges=[[digest('authentic-old-charge'), 3]])
        # Literal old canonical data, not a conversion/refill or new admission.
        with self.memory.transaction():
            head, state, tasks = self.memory._start()
            tasks[key('task')]['execution_resources'] = deepcopy(self.original)
            self.memory._checkpoint(head, state, tasks)

    def test_historical_charge_record_stays_literal_across_clock_accounting_and_cold_read(self):
        self.f.step('admit', allowance_ms=100000)
        clock = self.f.value();domain, at = clock_domain(), int(time.monotonic() * 1000)
        self.f.step('start', identity=clock_identity(clock, domain, at), domain=domain, at_ms=at, limit_ms=100000)
        current = self.memory.observation()
        self.assertEqual(current['tasks'][key('task')]['execution_resources'], self.original)
        cold = Memory(self.memory.directory, self.memory.repository_id, ref=self.memory.ref, author=self.memory.author)
        self.assertEqual(cold.observation(), current)

    def test_historical_reader_rejects_forged_counts_duplicates_and_boolean_units(self):
        task_resources(self.original)
        cases = []
        wrong = deepcopy(self.original);wrong['charges'].append(wrong['charges'][0]);cases.append(wrong)
        wrong = deepcopy(self.original);wrong['used']['network_requests'] = 0;cases.append(wrong)
        wrong = deepcopy(self.original);wrong['charges'][0][1] = True;cases.append(wrong)
        wrong = deepcopy(self.original);wrong['limits']['network_requests'] = True;cases.append(wrong)
        for wrong in cases:
            with self.assertRaises(ADPError):task_resources(wrong)
        self.assertEqual(self.memory.observation()['tasks'][key('task')]['execution_resources'], self.original)

    def test_four_hundred_bounded_gets_have_no_task_cap_proof_or_canonical_checkpoint(self):
        self.f.step('admit', allowance_ms=1000000)
        clock = self.f.value();domain, at = clock_domain(), int(time.monotonic() * 1000)
        self.f.step('start', identity=clock_identity(clock, domain, at), domain=domain, at_ms=at, limit_ms=1000000)
        now_ms = [int(time.monotonic() * 1000)]
        class Reads:
            runtime_settings = RuntimeSettings(RuntimeLimits(10, 150, 128))
            calls = 0
            def bind_repository(self, *args):pass
            def request(self, method, path, payload, *, seconds):
                self.calls += 1
                now_ms[0] += 10
                return Response(200, b'{"observed":true}')
        reads = Reads()
        service = GitHubCAS(GitHubTarget(self.memory.repository_id, 'R_fixture', 17, 'owned', 'fixture', 'work/task'), reads)
        service.bind_control(self.memory.control)
        before = self.memory.observation()
        with patch('time.monotonic', side_effect=lambda: now_ms[0] / 1000):
            remaining = self.guard._task_remaining({'execution_clock': self.f.value()}, require_active=True)
            with patch.object(self.memory, '_checkpoint', side_effect=AssertionError('GET cannot commit M1')), \
                    patch.object(self.guard, '_verify', side_effect=AssertionError('GET cannot request task authority')):
                for _ in range(4):
                    seconds = self.guard._task_remaining({'execution_clock': self.f.value()}, require_active=True) / 1000
                    with service.bounded(name='ordinary-read-operation', seconds=seconds) as budget:
                        for _ in range(100):
                            self.assertEqual(service.request('GET', '/repos/owned/fixture'), {'observed': True})
                        self.assertEqual(budget.calls, 100)
                final = self.guard._task_remaining({'execution_clock': self.f.value()}, require_active=True)
            self.assertEqual(remaining - final, 4000)  # Active request time counts once.
        self.assertEqual(reads.calls, 400)
        self.assertFalse(service.unconfirmed_contexts())
        self.assertEqual(self.memory.observation(), before)
        self.assertEqual(before['tasks'][key('task')]['execution_resources'], self.original)
