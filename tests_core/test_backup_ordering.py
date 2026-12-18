"""Narrow production hook ordering. Upstream effects are explicitly seeded."""
import unittest
from types import SimpleNamespace
from unittest.mock import patch
from adp import backup
from adp.product_flow import GitHubProductFlow
from adp.schema import key


class BackupOrderingTests(unittest.TestCase):
    def test_product_flow_exports_only_after_original_accounting_and_finish(self):
        for early in (False,True):
            with self.subTest(early_acceptance=early):
                events=[];admission=SimpleNamespace(task_id='original',identity={'fixture':'original'})
                job={'request_id':'a'*64};task={'kind':'PRODUCT','review':None if early else {'accepted':True},
                    'jobs':{'1-1':job}}
                flow={'acceptance':None,'pull':None,'phase':'PENDING_VALIDATION'}
                state={'tasks':{key('original'):task},'product_flows':{key('original'):flow}}
                def change(callback):
                    callback(state,{},{});events.append('finished')
                c=SimpleNamespace(_job=lambda *a:('1-1',job),_task=lambda a:task,
                    journal=SimpleNamespace(inspect=lambda:{'state':{'execution':state}},change=change),
                    _deliver=lambda *a:events.append('delivered'),_measured=lambda *a:events.append('accounted'),
                    backup_results=[])
                def export(identity,stage):
                    self.assertIn('accounted',events)
                    if not early:self.assertEqual(task['jobs']['1-1']['status'],'COMPLETE')
                    events.append(stage);return {'status':'BACKUP_FAILED','unconfirmed_transport':True}
                c.backup_export=export
                instance=object.__new__(GitHubProductFlow);instance.conductor=c
                def accepted(*a):events.append('accounted');return True
                with patch.object(instance,'draft',return_value={'id':'new PR'}), \
                     patch.object(instance,'_flow',return_value=flow),patch.object(instance,'checks',return_value=None), \
                     patch.object(instance,'qualify_review',side_effect=accepted), \
                     patch.object(instance,'merge',return_value='WAITING_HUMAN_APPROVAL'),patch.object(instance,'report'):
                    result=instance.advance(admission,1)
                self.assertEqual(result,'VALIDATED' if early else 'PENDING_VALIDATION')
                self.assertEqual(events[-1],'PR_OPEN');self.assertEqual(len(c.backup_results),1)
                self.assertEqual(events.count('accounted'),1)
