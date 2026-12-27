"""Missing REPORT acknowledgement through the real personal history/NEXT owners."""
from copy import deepcopy
from dataclasses import replace
from unittest.mock import patch

from adp.execution_memory import EffectReceiptError
from adp.personal_product_review import ProductCoordinator
from adp.personal_report import PersonalReport
from adp.personal_storage import PersonalBlocked, load_state
from adp.schema import key
from personal_track_fixtures import TrackFixture
import test_lifecycle_consumers as lifecycle


class ReportHistoryCorrection(TrackFixture):
    enroll = lifecycle.TrackHistoryConsumers.enroll
    native_track = lifecycle.TrackHistoryConsumers.native_track

    def test_native_applied_report_without_response_reconciles_then_history_and_next(self):
        self.native_track()
        self.local_and_publish()
        self.create_pr()
        self.assertEqual(self.execute_product('CI')['status'], 'NOT_REQUIRED')
        self.assertEqual(self.execute_product('REVIEW')['status'], 'PRODUCT_REVIEWED')
        self.all_pulls[0]['draft'] = False
        self.merge_product(self.product.proposed('MERGE', method='merge', delegate=True))
        preview = self.c.track.completion_preview(self.product)
        self.c.track.complete(self.product, reviewed=preview['approval'], authorized=True, confirm_acceptance=True)
        identity = next(i for i,o in self.c.track.originals.items() if o.issue.number == 1)
        accepted = self.c.track.accepted(identity, transport=self.http, runtime=self.runtime)
        accepted_bytes = deepcopy(accepted)
        receipt_path = self.c.track.completion_path(identity)
        receipt_bytes = receipt_path.read_bytes()
        workers = deepcopy(self.c.workers.records())
        launches = len(self.requests)
        report = PersonalReport(self.c, transport=self.http)
        self.http.authorize_write = report.write_authorized
        proposed = report.report_preview()
        with patch.object(report.journal, 'retain_response', side_effect=EffectReceiptError('Controlled parent loss before receipt retention')):
            with self.assertRaises(EffectReceiptError):
                report.report(reviewed=proposed['approval'], authorized=True, authorize_memory=True,
                    assume_quiescence=True, confirm_rules=True)
        original = report.report_record()
        identifier = original['action']
        action = report.journal.effect_row(identifier)
        self.assertEqual(action['status'], 'SUBMITTED')
        self.assertEqual(len(self.all_comments), 1)
        native = report.service._effect_record(identifier)
        self.assertEqual(native['final_request']['status'], 'STOPPED')
        self.assertFalse(report.journal._response_path(identifier).exists())
        self.assertIsNone(original['after'])
        self.assertIsNone(original['comment'])
        before = self.c.memory.observation()['tasks'][key(self.c.task_id)]['execution_clock']
        effects = deepcopy(self.http.effects)

        self.personal = load_state(self.personal.directory)
        self.c = ProductCoordinator(self.personal, self.transport, None, runtime=self.runtime, clock=lambda:self.now)
        report = PersonalReport(self.c, transport=self.http)
        self.http.authorize_write = report.write_authorized
        result = report.report(reviewed=proposed['approval'], authorized=False, authorize_memory=True,
            assume_quiescence=False, confirm_rules=False, reconcile_only=True)
        self.assertEqual(result['status'], 'REPORTED')
        row = report.report_record()
        self.assertEqual((row['action'], row['reservation']), (identifier, original['reservation']))
        self.assertIsNotNone(row['after'])
        self.assertEqual(report.effect_state(row)[0], 'RECORDED')
        facts = report.journal.effect_prior(identifier, report.guard)
        self.assertEqual((facts['stop'], facts['effect'], facts['attempt']),
            ('STOPPED', 'PRESENT', original['reservation']['token']))
        self.assertFalse(report.journal._response_path(identifier).exists())
        self.assertEqual(self.http.effects, effects)
        after = self.c.memory.observation()['tasks'][key(self.c.task_id)]['execution_clock']
        self.assertEqual(after['allowance_ms'], before['allowance_ms'])
        self.assertGreaterEqual(after['charged_ms'], before['charged_ms'])
        self.assertEqual(self.c.track.accepted(identity, transport=self.http, runtime=self.runtime), accepted_bytes)
        settled_action = deepcopy(report.journal.effect_row(identifier))
        self.assertEqual(report.report(reviewed=proposed['approval'], authorized=False, authorize_memory=True,
            assume_quiescence=False, confirm_rules=False, reconcile_only=True)['accounting'], 'ALREADY_RECONCILED')
        self.assertEqual(self.c.memory.observation()['tasks'][key(self.c.task_id)]['execution_clock'], after)
        self.assertEqual(report.journal.effect_row(identifier), settled_action)
        self.assertEqual(report.journal.effect_prior(identifier, report.guard), facts)
        self.assertEqual(self.http.effects, effects)
        # A missing acknowledgement never excuses a missing protected claim.
        claim = report.forge._claim_path(identifier)
        saved = claim.with_suffix('.retained')
        claim.rename(saved)
        try:
            # Acceptance survives. Without the claim neither explicit audit
            # nor the actual handoff guard can qualify the original REPORT.
            self.assertEqual(self.c.track.accepted(identity), accepted_bytes)
            for verify in (lambda: self.c.track.audit_accepted(identity, transport=self.http, runtime=self.runtime),
                           report.require_settled):
                with self.assertRaises(PersonalBlocked) as refused:
                    verify()
                self.assertEqual(refused.exception.reason, 'REPORT_RECEIPT_UNVERIFIED')
            self.assertTrue(self.c.memory.observation()['local_owner'])
            self.assertIsNone(self.c.track.next_record())
            self.assertEqual(self.http.effects, effects)
        finally:
            saved.rename(claim)

        self.synchronize(accepted['merge'])
        choices = replace(self.next_choices(2), github_ci=False, checks=(), accept_native_job_records=False)
        proposed_next = self.c.track.next_preview(report, choices)
        next_result = self.c.track.next(report, choices, reviewed=proposed_next['approval'],
            setup_approval=proposed_next['setup_approval'], authorized=True)
        self.assertEqual(next_result['status'], 'NEXT_ENROLLED_SCOPE_REVIEW_REQUIRED')
        self.assertEqual(self.c.track.next(report, choices, reviewed=proposed_next['approval'],
            setup_approval=proposed_next['setup_approval'], authorized=True)['status'], 'NEXT_ALREADY_ENROLLED')
        self.assertEqual(len(self.c.track.links()), 2)
        child = load_state(choices.directory)
        inspector = ProductCoordinator(child, self.transport, None, runtime=self.runtime, clock=lambda:self.now)
        parent_checkpoint = self.c.memory.observation()['checkpoint']
        child_checkpoint = inspector.memory.observation()['checkpoint']
        self.assertIsNone(self.c.memory.observation()['state']['owner'])
        self.assertEqual(inspector.track.accepted(identity, transport=self.http, runtime=self.runtime), accepted_bytes)
        self.assertEqual(self.c.memory.observation()['checkpoint'], parent_checkpoint)
        self.assertEqual(inspector.memory.observation()['checkpoint'], child_checkpoint)
        self.assertEqual(receipt_path.read_bytes(), receipt_bytes)
        self.assertEqual(self.c.workers.records(), workers)
        self.assertEqual(len(self.requests), launches)
        self.assertEqual((len(self.all_pulls), len(self.all_comments)), (1, 1))
        self.assertEqual(self.http.effects, effects)
        self.assertFalse(report.journal._response_path(identifier).exists())
