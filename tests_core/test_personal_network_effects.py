"""E's native personal MERGE/REPORT adapter control; F/G composition is separate."""
from copy import deepcopy
from dataclasses import replace
from unittest.mock import patch

from adp.codex_runtime import CodexExecRuntime
from adp.personal_report import PersonalReport
from personal_track_fixtures import TrackFixture
import test_personal_product_attempts as native_fixtures


class PersonalNetworkEffectTests(TrackFixture):
    enroll = native_fixtures.PersonalProductAttemptTests.enroll

    def test_native_merge_and_report_lost_responses_keep_completed_workers_and_exact_effects(self):
        native_observe=CodexExecRuntime.observe
        self.choices=replace(self.choices,github_ci=False,checks=(),accept_native_job_records=False)
        self.enroll_track(numbers=(1,))
        # The older track fixture substitutes observation for synthetic runtime
        # results. This control uses the real supervisor/inbox receipts instead.
        original=patch.object(CodexExecRuntime,'observe',native_observe)
        original.start();self.addCleanup(original.stop)
        self.local_and_publish();self.create_pr(loss='after')
        self.assertEqual(self.execute_product('CI',confirm_no_checks=True)['status'],'NOT_REQUIRED')
        self.assertEqual(self.execute_product('REVIEW')['status'],'PRODUCT_REVIEWED')
        self.all_pulls[0]['draft']=False  # Separate controlled project actor.
        proposed=self.product.proposed('MERGE',method='merge',delegate=True)
        workers=deepcopy(self.c.workers.records());self.assertEqual(len(workers),5)
        self.http.loss='after'
        self.assertEqual(self.merge_product(proposed)['status'],'MERGED_DELEGATED_VERIFIED')
        self.assertEqual(self.c.workers.records(),workers)
        from adp.personal_storage import read_private
        from adp.discovery_schema import digest
        merge_intent=next(i for i in self.product.record()['intents'] if i['view']['operation']=='MERGE')
        action=self.product.journal.effect_row(merge_intent['action'])
        receipt=read_private(self.product.journal._response_path(merge_intent['action']))
        state=self.c.memory.observation();task=state['tasks'][merge_intent['reservation']['decision']['baseline']['task_key']]
        self.assertEqual(receipt['subject'],self.product.journal.effect_subject(action))
        self.assertEqual(receipt['repository'],self.personal.repository_id)
        self.assertEqual(receipt['owner'],digest(state['state']['owner']))
        self.assertEqual(receipt['context'],self.c.guard._context(state['state'],task))
        self.assertEqual(action['effect']['permit'],merge_intent['reservation'])
        self.assertEqual(self.product.journal.effect_prior(merge_intent['action'],self.c.guard)['effect'],'PRESENT')
        preview=self.c.track.completion_preview(self.product)
        self.c.track.complete(self.product,reviewed=preview['approval'],authorized=True,confirm_acceptance=True)
        report=PersonalReport(self.c,transport=self.http);self.http.authorize_write=report.write_authorized
        proposal=report.report_preview();self.http.report_loss='after'
        args=dict(reviewed=proposal['approval'],authorized=True,authorize_memory=True,assume_quiescence=True,confirm_rules=True)
        failures=[]
        submit,observe=report.forge.submit,report.observed_report
        def capture(method):
            def call(*a,**kw):
                try:return method(*a,**kw)
                except Exception as error:
                    failures.append((type(error).__name__,str(error)));raise
            return call
        with patch.object(report.forge,'submit',side_effect=capture(submit)),patch.object(report,'observed_report',side_effect=capture(observe)):
            first=report.report(**args)
        self.assertEqual(first['status'],'REPORTED',(first,failures))
        before=deepcopy(self.c.memory.observation()['state']['progress_guard'])
        self.assertEqual(report.report(**args)['reference'],first['reference'])
        self.assertEqual(self.c.memory.observation()['state']['progress_guard'],before)
        self.assertEqual(self.c.workers.records(),workers)
        self.assertEqual(len(self.all_pulls),1);self.assertEqual(len(self.all_comments),1)
        self.assertEqual([method for method,_,_ in self.http.effects],['POST','PUT','POST'])
        actions=self.c.memory.observation()['state']['execution']['actions']
        for operation in ('PR','MERGE','REPORT'):
            rows=[row for row in actions.values() if row['operation']==operation]
            self.assertEqual(len(rows),1);self.assertIsNotNone(rows[0]['effect']['facts_checkpoint'])


class PersonalCIReportEffectTests(TrackFixture):
    def enroll(self,ci_transport=None):
        original=self.plan
        def selected(*a,**k):
            self.choices=replace(self.choices,github_ci=True,checks=('unit',),accept_native_job_records=True)
            return original(*a,**k)
        with patch.object(self,'plan',side_effect=selected):
            native_fixtures.PersonalProductAttemptTests.enroll(self,ci_transport)

    def test_ci_enabled_report_uses_exact_preparing_clock_without_refreshing_permit(self):
        native_observe=CodexExecRuntime.observe
        self.enroll_track(numbers=(1,))
        original=patch.object(CodexExecRuntime,'observe',native_observe)
        original.start();self.addCleanup(original.stop)
        self.merged();workers=deepcopy(self.c.workers.records());self.assertEqual(len(workers),5)
        report=PersonalReport(self.c,transport=self.http);self.http.authorize_write=report.write_authorized
        proposal=report.report_preview()
        with patch.object(report,'_preparing_authorized',wraps=report._preparing_authorized) as preparing:
            result=report.report(reviewed=proposal['approval'],authorized=True,authorize_memory=True,
                assume_quiescence=True,confirm_rules=True)
            self.assertEqual(result['status'],'REPORTED');self.assertGreater(preparing.call_count,0)
        row=report.report_record();effect=report.journal.effect_row(row['action'])['effect']
        self.assertEqual(effect['permit'],row['reservation'])
        self.assertEqual(self.c.workers.records(),workers)
        self.assertEqual(len(self.all_pulls),1);self.assertEqual(len(self.all_comments),1)
