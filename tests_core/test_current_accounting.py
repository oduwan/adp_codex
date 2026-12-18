"""Current-format purpose-bound single-store archival/episode controls."""
from pathlib import Path
from unittest.mock import patch
from adp.errors import ADPError
from adp.personal_storage import read_private
from test_canonical_memory import files
import sys
sys.path.extend((str(Path(__file__).resolve().parents[1]/'tests'),str(Path(__file__).resolve().parents[1]/'tests_m7')))
from current_accounting_fixture import CurrentAccountingFixture
from adp.personal_history import archived
from adp.personal_episode import load_episode
from adp.schema import key


class CurrentAccountingTests(CurrentAccountingFixture):
    def test_actual_guard_first_archive_and_h3_current_source(self):
        self.incident()
        view,_,_=self.recovery.preview('guard',request=self.row['request']['id'],choices=self.child_choices)
        real=self.c.memory._write_git
        def lost_reply(*args,**kwargs):
            result=real(*args,**kwargs)
            if 'update-ref' in args:raise OSError('Synthetic interruption after actual guard CAS')
            return result
        with patch.object(self.c.memory,'_write_git',side_effect=lost_reply),self.assertRaises(OSError):
            self.recovery.apply('guard',reviewed=view['approval'],authorized=True,acknowledge=True,
                request=self.row['request']['id'],choices=self.child_choices)
        pending=read_private(self.c.memory.control/'pending.json')
        self.assertIsNotNone(pending['purpose'])
        candidate=pending['candidate']
        view,_=self.recovery.reconcile_preview('guard')
        self.recovery.reconcile('guard',reviewed=view['approval'],authorized=True)
        self.assertEqual(self.c.memory.inspect()['checkpoint'],candidate)
        self.assertFalse((self.c.memory.control/'pending.json').exists())
        view,_,_=self.recovery.preview('result',request=self.row['request']['id'],choices=self.child_choices)
        self.recovery.apply('result',reviewed=view['approval'],authorized=True,acknowledge=True,
            request=self.row['request']['id'],choices=self.child_choices)
        master=self.recovery.master()
        memory = self.c.memory
        h2 = memory.inspect()
        self.assertEqual((h2['state'],h2['tasks']),(master['result_state'],master['result_tasks']))
        self.assertEqual(archived(self.personal)[0],master)
        self.continuation = __import__('adp.personal_episode',fromlist=['Continuation']).Continuation(self.c)
        view,_ = self.continuation.preview()
        episode = self.continuation.apply(reviewed=view['approval'],authorized=True)
        observed = memory.inspect()
        self.assertEqual(memory._commit(observed['checkpoint'])[1],[h2['checkpoint']])
        self.assertEqual(episode['status'],'CONTINUATION_SCOPE_REVIEW_REQUIRED')
        self.assertEqual(load_episode(self.continuation.directory).memory().store,memory.store)
        self.assertEqual(observed['tasks'][key(self.c.task_id)],h2['tasks'][key(self.c.task_id)])
        self.assertEqual(len(self.requests),2)
        before=files(self.base)
        self.continuation.status();archived(self.personal)
        self.assertEqual(files(self.base),before)
        # Current local H1 is required by the single canonical reader, even
        # after H3. No replica union or old-engine interpretation can supply it.
        receipt=read_private(self.recovery.root/'archive.json')
        oid=receipt['guard'];path=memory.store/'objects'/oid[:2]/oid[2:]
        original=path.read_bytes();path.unlink()
        with self.assertRaises(ADPError):archived(self.personal)
        self.assertEqual(len(self.requests),2)
        path.write_bytes(original)
