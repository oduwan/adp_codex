"""Keep original denominators and every non-PASS outcome visible."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

from adp.errors import ADPError
from adp.execution_ports import SubprocessValidation
from adp.execution_types import CheckCommand
from adp.guard_types import Outcome
from test_config import run


class ValidationTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(prefix='adp-validation-')
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        run(self.root,'init');run(self.root,'config','user.name','Fixture');run(self.root,'config','user.email','fixture@example.org')
        run(self.root,'commit','--allow-empty','-m','Synthetic baseline')
        self.sha=run(self.root,'rev-parse','HEAD')

    def validator(self, payload, **options):
        command=CheckCommand('unit',(sys.executable,'-c','print('+repr(json.dumps(payload))+')'),2,2)
        return SubprocessValidation((command,), **options)

    def receipt(self, outcome, **changes):
        return dict({'denominator':2,'counts':{v:2 if v==outcome else 0 for v in Outcome},'quarantined':0},**changes)

    def test_zero_exit_does_not_convert_nonpass_outcomes(self):
        for outcome in Outcome:
            with self.subTest(outcome=outcome):
                result=self.validator(self.receipt(outcome),trusted_disposable=True).run(self.root,self.sha,('unit',),seconds=3)[0]
                self.assertEqual(result.denominator,2)
                self.assertEqual(sum(c.count for c in result.counts),2)
                self.assertEqual(result.outcome,Outcome.PASS if outcome==Outcome.PASS else Outcome.FAIL)
                self.assertEqual(result.passed,2 if outcome==Outcome.PASS else 0)

    def test_original_denominator_and_quarantine_are_not_waived(self):
        for receipt in (self.receipt(Outcome.PASS,denominator=1),self.receipt(Outcome.PASS,quarantined=1),{'denominator':2,'counts':{'PASS':2},'quarantined':0}):
            with self.subTest(receipt=receipt):
                result=self.validator(receipt,trusted_disposable=True).run(self.root,self.sha,('unit',),seconds=3)[0]
                self.assertNotEqual(result.outcome,Outcome.PASS)
                self.assertEqual(result.denominator,2)

    def test_unqualified_host_execution_is_unsupported(self):
        with self.assertRaisesRegex(ADPError,'UNSUPPORTED_VALIDATION_RUNTIME'):
            self.validator(self.receipt(Outcome.PASS)).run(self.root,self.sha,('unit',),seconds=3)

    def test_genuine_failure_stops_inventory_without_launching_later_check(self):
        later=self.root/'later-ran'
        commands=(CheckCommand('first',(sys.executable,'-c','print('+repr(json.dumps({'denominator':1,'counts':{v:1 if v=='FAIL' else 0 for v in Outcome},'quarantined':0}))+')'),2,1),
                  CheckCommand('second',(sys.executable,'-c','from pathlib import Path;Path('+repr(str(later))+').touch();print('+repr(json.dumps({'denominator':1,'counts':{v:1 if v=='PASS' else 0 for v in Outcome},'quarantined':0}))+')'),2,1))
        result=SubprocessValidation(commands,trusted_disposable=True).run(self.root,self.sha,('first','second'),seconds=5)
        self.assertEqual(len(result),2)
        self.assertEqual(result[0].outcome,Outcome.FAIL)
        self.assertEqual(result[1].outcome,Outcome.NOTRUN)
        self.assertEqual([r.denominator for r in result],[1,1])
        self.assertFalse(later.exists())

    def test_timeout_is_counted_and_next_case_remains_in_inventory(self):
        commands=(CheckCommand('slow',(sys.executable,'-c','import time;time.sleep(10)'),1,2),
                  CheckCommand('later',(sys.executable,'-c','print("not a receipt")'),1,3))
        result=SubprocessValidation(commands,trusted_disposable=True).run(self.root,self.sha,('slow','later'),seconds=2)
        self.assertEqual([v.denominator for v in result],[2,3])
        self.assertEqual(result[0].outcome,Outcome.TIMEOUT)
        self.assertNotEqual(result[1].outcome,Outcome.PASS)

    def test_expired_total_budget_does_not_launch_any_later_command(self):
        from unittest.mock import patch
        command=CheckCommand('unit',(sys.executable,'-c','raise AssertionError("must not run")'),2,2)
        validator=SubprocessValidation((command,),trusted_disposable=True)
        with patch('adp.execution_ports.time.monotonic',side_effect=[0,0,2]),patch('adp.execution_ports.subprocess.Popen') as process:
            result=validator.run(self.root,self.sha,('unit',),seconds=1)
        process.assert_not_called()
        self.assertEqual(result[0].outcome,Outcome.NOTRUN)
        self.assertEqual(result[0].denominator,2)

    def test_detached_validation_child_is_reaped_before_pass(self):
        marker=self.root/'detached.pid'
        source="import subprocess,sys,json;from pathlib import Path;p=subprocess.Popen([sys.executable,'-c','import time;time.sleep(60)'],start_new_session=True);Path("+repr(str(marker))+").write_text(str(p.pid));print("+repr(json.dumps(self.receipt(Outcome.PASS)))+")"
        command=CheckCommand('unit',(sys.executable,'-c',source),3,2)
        result=SubprocessValidation((command,),trusted_disposable=True).run(self.root,self.sha,('unit',),seconds=5)
        self.assertEqual(result[0].outcome,Outcome.PASS)
        self.assertFalse(Path('/proc',marker.read_text()).exists())

    def test_supervisor_loss_preserves_liveness_unknown_and_stops_inventory(self):
        import os,signal
        from adp.execution_ports import UnconfirmedValidation
        marker=self.root/'orphan.pid'
        later=self.root/'later-ran'
        source="import subprocess,sys,os,signal;from pathlib import Path;p=subprocess.Popen([sys.executable,'-c','import time;time.sleep(30)'],start_new_session=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL);Path("+repr(str(marker))+").write_text(str(p.pid));os.kill(os.getppid(),signal.SIGKILL)"
        commands=(CheckCommand('lost',(sys.executable,'-c',source),3,2),
            CheckCommand('later',(sys.executable,'-c','from pathlib import Path;Path('+repr(str(later))+').touch()'),3,1))
        try:
            with self.assertRaises(UnconfirmedValidation) as caught:
                SubprocessValidation(commands,trusted_disposable=True).run(self.root,self.sha,('lost','later'),seconds=5)
            self.assertEqual([r.outcome for r in caught.exception.results],[Outcome.UNKNOWN,Outcome.NOTRUN])
            self.assertEqual([r.denominator for r in caught.exception.results],[2,1])
            self.assertFalse(later.exists())
        finally:
            if marker.exists():
                try:os.kill(int(marker.read_text()),signal.SIGKILL)
                except ProcessLookupError:pass

    def test_duplicate_check_names_refuse_before_native_preparation(self):
        command=CheckCommand('unit',(sys.executable,'-c','pass'),3,1)
        validator=SubprocessValidation((command,command),trusted_disposable=True)
        directory=self.root.parent/'duplicate-validation-intents'
        from adp.runtime_limits import clock_domain
        import time
        bound=dict(kind='LOCAL',domain=clock_domain(),started_ms=int(time.monotonic()*1000),limit_ms=3000,limit_source='ATTEMPT')
        with self.assertRaisesRegex(ADPError,'each unique required project check exactly once'):
            validator.prepare(directory,self.root,self.sha,bound)
        self.assertFalse(directory.exists())
