"""Real invocation/clock owners; controlled executor returns, no Worker process.

Actual UNKNOWN execution is covered by test_development_evidence. Here the
executor result is a fixed upstream operand isolating ordinary/durable owners.
"""
from copy import deepcopy
import unittest
from unittest.mock import patch

from adp.errors import ADPError
from adp.execution_memory import invocation_lock
from adp.personal_runner import PersonalCoordinator
from adp.personal_runner import AdvanceSelection
from adp.personal_product_review import ProductCoordinator
from adp.schema import key
import test_personal_clock_wait as fixtures


class RunClockReturnTests(unittest.TestCase):
    def fixture(self):
        f = fixtures.PersonalClockWaitTests('runTest')
        f.setUp(); self.addCleanup(f.doCleanups)
        return f

    def test_normal_and_blocked_ordinary_run_resume_stop_then_charge_once(self):
        for operation, status in (('run', 'DEVELOPMENT_EVIDENCE_REQUIRED'), ('resume', 'LOCAL_DRAFT_CODE_REVIEWED')):
            with self.subTest(operation=operation):
                f = self.fixture()
                original = deepcopy(f.clock())
                token = f.c.invocation(operation)[1]
                stops = []
                stop = f.c.stop_workers
                def stopped():
                    stop(); stops.append(f.clock()['open']['id']); f.at += 3
                def executed(*args, **kwargs):
                    f.at += 2
                    return {'status': status, 'execution': 'STOPPED'}
                with patch.object(f.c, '_run', side_effect=executed), patch.object(f.c, 'stop_workers', side_effect=stopped):
                    result = f.c.run(reviewed=token, authorized=True, operation=operation)
                self.assertEqual(result['status'], status)
                clock = deepcopy(f.clock())
                self.assertEqual(stops, [original['open']['id']])
                self.assertIsNone(clock['open'])
                self.assertEqual(clock['charged_ms'], 17000)
                self.assertEqual(clock['allowance_ms'], original['allowance_ms'])
                self.assertEqual(clock['last']['id'], original['open']['id'])
                with invocation_lock(f.c.memory.control, memory=f.c.memory): f.c.close_task_clock()
                self.assertEqual(f.clock(), clock)
                f.at += 10000; f.f.now += 10000
                observed = f.c.memory.observation()
                self.assertEqual(f.c.guard.remaining(observed['state'], observed['tasks'][key(f.c.task_id)])['task_ms'],
                    clock['allowance_ms'] - clock['charged_ms'])

    def test_normal_blocked_durable_pc2_resume_closes_ordinary_execution_owner(self):
        f = self.fixture()
        token = f.propose()
        result, code = f.answer(token)
        self.assertEqual((code, result['status']), (0, 'CONTINUATION_AUTHORIZED'), result)
        execution = result['result']['execution_preview']['approval']
        f.reopen()
        before = deepcopy(f.clock())
        self.assertIsNone(before['open'])
        def blocked(*args, **kwargs):
            self.assertIsNotNone(f.clock()['open'])
            f.at += 7
            return {'status': 'DEVELOPMENT_EVIDENCE_REQUIRED', 'execution': 'STOPPED'}
        with patch.object(PersonalCoordinator, '_run', side_effect=blocked):
            result, code = f.command('resume', '--reviewed', execution, '--authorize-execution')
        self.assertEqual(result['status'], 'DEVELOPMENT_EVIDENCE_REQUIRED', result)
        f.reopen()
        clock = f.clock()
        self.assertIsNone(clock['open'])
        self.assertEqual(clock['charged_ms'], before['charged_ms'] + 7000)
        self.assertEqual(clock['allowance_ms'], before['allowance_ms'])
        self.assertEqual(clock['sequence'], before['sequence'] + 1)

    def test_nested_run_defers_to_the_inclusive_advance_owner(self):
        f = self.fixture()
        f.c = ProductCoordinator(f.personal, f.f.transport, None, runtime=f.c.runtime, clock=lambda: f.f.now)
        original = deepcopy(f.clock())
        token = f.c.invocation()[1]
        def composed(choices, view, binding, lease, transport):
            with patch.object(f.c, '_run', return_value={'status': 'DEVELOPMENT_EVIDENCE_REQUIRED'}):
                f.c.run(reviewed=token, authorized=True, _lease=lease)
            self.assertEqual(f.clock(), original)
            f.at += 9  # Remaining composed stages belong to the same interval.
            return {'status': 'DEVELOPMENT_EVIDENCE_REQUIRED'}
        # Fixed upstream proposal; exercise the real outer advance owner and
        # real nested RUN, without unrelated publication/native API work.
        with patch.object(f.c, '_advance_proposal', return_value=({}, 'personal-advance:fixture', 'fixture-binding')), \
                patch.object(f.c, '_advance_selected', side_effect=composed):
            f.c.advance(AdvanceSelection(('RUN',), 'RUN'), reviewed='personal-advance:fixture', authorized=True)
        self.assertIsNone(f.clock()['open'])
        self.assertEqual(f.clock()['charged_ms'], 21000)
        self.assertEqual(f.clock()['sequence'], original['sequence'] + 1)

    def test_unsettled_assignment_or_reservation_cannot_be_called_stopped(self):
        for fault in ('assignment', 'reservation'):
            with self.subTest(fault=fault):
                f = self.fixture()
                if fault == 'assignment': f.c.memory.assign(f.c.task_id, 'worker:' + 'f' * 64)
                else: f.c.reserve('controlled-active-reservation')
                token = f.c.invocation()[1]
                with patch.object(f.c, '_run', return_value={'status': 'DEVELOPMENT_EVIDENCE_REQUIRED'}), self.assertRaises(ADPError):
                    f.c.run(reviewed=token, authorized=True)
                f.reopen()
                self.assertIsNotNone(f.clock()['open'])
                self.assertEqual(f.clock()['charged_ms'], 0)
