"""Actual foreground boundaries; synthetic Workers/native results and clock."""
from dataclasses import replace
from datetime import datetime,timezone
import json
from pathlib import Path
import subprocess
import sys
from unittest.mock import patch

from adp.discovery_github import Response
from adp.personal_runner import PersonalCoordinator
from adp.personal_storage import INTENT
from adp.storage import atomic
from adp.schema import encode
from test_personal_advance import AdvanceFixture
from personal_fixtures import NativePersonalReads
from test_config import snapshot


class ForegroundBoundaryTests(AdvanceFixture):
    def test_actual_late_selected_window_and_concurrent_unknown_never_cancel_foreground(self):
        choices=self.start()
        grant=(self.personal.directory/INTENT).read_bytes()
        self.assertEqual(self.personal.plan['window']['issued_at'],1000)
        self.assertEqual(self.personal.plan['window']['expires_at'],4600)
        self.now=2801  # Actual injected product clock, not a wall-duration claim.
        native=NativePersonalReads.get
        def current_native(obj,path,**kwargs):
            result=native(obj,path,**kwargs)
            if path.partition('?')[0].endswith('/check-runs'):
                result.body['check_runs'][0].update(started_at=datetime.fromtimestamp(self.now-10,timezone.utc).isoformat(),
                    completed_at=datetime.fromtimestamp(self.now-5,timezone.utc).isoformat())
            return result
        original=self.dispatch;observations=[]
        diagnostics=self.personal.state/'runtime-diagnostics.json'
        atomic(diagnostics,encode({'fixture':'Preserve original retained diagnostics'}))
        saved=diagnostics.read_bytes()
        def dispatch(request):
            if not observations:
                # The actual foreground writer holds M1 while a different
                # process executes the actual personal status CLI.
                with self.c.memory.transaction():
                    private=snapshot(self.personal.directory)
                    code='from adp.cli import main; import sys; raise SystemExit(main(sys.argv[1:]))'
                    args=[sys.executable,'-B','-c',code,'personal','status','--repo',self.personal.plan['checkout']['path'],
                        '--remote','forge','--directory',str(self.personal.directory)]
                    result=subprocess.run(args,capture_output=True,text=True,timeout=30)
                    report=json.loads(result.stdout)
                    self.assertEqual(report['result']['status'],'OBSERVATION_UNAVAILABLE',report)
                    self.assertEqual(report['result']['foreground'],'UNKNOWN',report)
                    self.assertEqual(diagnostics.read_bytes(),saved)
                    self.assertEqual(snapshot(self.personal.directory),private)
                    self.assertEqual(result.returncode,0,report)
                    observations.append({'returncode':result.returncode,'status':report['status'],'result':report['result']})
            return original(request)
        self.runtime.dispatch.side_effect=dispatch
        with patch.object(NativePersonalReads,'get',current_native),patch.object(self.runtime,'cancel',wraps=self.runtime.cancel) as cancel:
            result=self.advance(replace(choices,operations=('RUN',),stop_after='RUN'))
        cancel.assert_not_called()
        self.assertEqual(result['status'],'LOCAL_DRAFT_CODE_REVIEWED',result)
        self.assertEqual(len(self.requests),4);self.assertEqual(len(observations),1)
        self.assertEqual((self.personal.directory/INTENT).read_bytes(),grant)
        self.assertEqual(self.c.record()['phase'],'LOCAL_DRAFT_CODE_REVIEWED')
        self.assertTrue(all(w['phase']=='ACCOUNTED' for w in self.c.workers.records()))
        print('ACTUAL_LATE_FOREGROUND',json.dumps({'clock':self.now,'original_expiry':4600,
            'elapsed_from_original_issued':1801,'roles':4,'concurrent':observations,'status':result['status']},sort_keys=True),flush=True)
