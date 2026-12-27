"""F1 actual NEXT/handoff entrypoint. Upstream Worker/GitHub are synthetic."""
import sys
from pathlib import Path
from dataclasses import replace
sys.path.extend((str(Path(__file__).resolve().parents[1]/'tests'),str(Path(__file__).resolve().parents[1]/'tests_m7')))
from adp import backup
from adp.network_git import GitHubCAS
from test_backup import ExportTransport
from personal_track_fixtures import TrackFixture


class BackupNextTests(TrackFixture):
    def test_uncertain_optional_export_does_not_block_actual_next_owner_transition(self):
        self.enroll_track()
        completed = self.merged()
        self.settle_report()
        self.synchronize(completed['merge'])
        old=self.c.memory;before=old.inspect()
        service=GitHubCAS(replace(self.product.target,branch=backup.BRANCH),
            ExportTransport(target=replace(self.product.target,branch=backup.BRANCH),failure=OSError('Synthetic optional uncertainty')))
        result=backup.export(old,self.name,self.personal.intent['original']['identity'],'TICKET_COMPLETE',service,lambda:True)
        self.assertEqual(result['status'],'BACKUP_FAILED');self.assertTrue(result['unconfirmed_transport'])
        self.assertEqual(old.inspect(),before);self.assertFalse(list(old.control.glob('network-stop-*.json')))
        http=self.http;effects=list(http.effects);workers=len(self.requests)
        self.advance(2)
        after=old.inspect();self.assertIsNone(after['state']['owner'])
        self.assertEqual(after['state']['progress_guard'],before['state']['progress_guard'])
        self.assertEqual(after['tasks'],before['tasks']);self.assertTrue(self.c.memory.inspect()['local_owner'])
        self.assertEqual(http.effects,effects);self.assertEqual(len(self.requests),workers)
