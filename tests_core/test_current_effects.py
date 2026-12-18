"""Current single-store original-effect accounting, synthetic GitHub only.

Retains actual late-accounting assertions from85; stopped review prerequisites
are explicitly seeded by the existing fixture. No genuine runtime qualification.
"""
import sys
from pathlib import Path
import unittest
sys.path.extend((str(Path(__file__).resolve().parents[1]/'tests'),str(Path(__file__).resolve().parents[1]/'tests_m7')))
import test_effect_accounting as previous


class CurrentEffectTests(unittest.TestCase):
    def test_actual_push_acknowledgement_expired_accounting_and_no_replay(self):
        case=previous.EffectAccountingTests('test_push_expired_operation_retains_ack_then_explicit_late_accounting')
        self.addCleanup(case.doCleanups)
        case.test_push_expired_operation_retains_ack_then_explicit_late_accounting()
