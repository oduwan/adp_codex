"""Residual REPORT/NEXT contracts; seeded stopped prerequisites, real M1/M2/forge."""
from copy import deepcopy
from dataclasses import replace
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.extend((str(Path(__file__).resolve().parents[1] / 'tests'),
                 str(Path(__file__).resolve().parents[1] / 'tests_m7')))
from adp.discovery_schema import digest
from adp.errors import ADPError
from adp.personal_product_review import ProductCoordinator
from adp.personal_report import PersonalReport
from adp.personal_storage import load_state
from adp.guard_types import Permit
from adp.discovery_schema import typed
from adp.network_http import NetworkTransportError, Response
from adp.personal_storage import PersonalBlocked
from residual_stage_fixtures import ResidualStageFixture
from personal_ci_diagnostic import stage1_operations
from test_personal_advance import AdvanceFixture
from network_fixtures import gv


class ResidualProductCoverageTests(ResidualStageFixture):
    def accepted_report(self):
        AdvanceFixture.capture_ci(self)
        p = self.late_prerequisites()
        proposal = p.proposed('MERGE', method='merge', delegate=True)
        merged = p.intent('MERGE', reviewed=proposal['approval'], authorized=True,
            authorize_memory=True, assume_quiescence=True, confirm_rules=True, method='merge',
            delegate=True, accept_envelope=True)
        self.assertEqual(merged['status'], 'MERGED_DELEGATED_VERIFIED')
        complete = self.c.track.completion_preview(p)
        accepted = self.c.track.complete(p, reviewed=complete['approval'], authorized=True, confirm_acceptance=True)
        report = PersonalReport(self.c, transport=self.http)
        self.http.authorize_write = report.write_authorized
        return accepted, report

    @staticmethod
    def apply_report(report, proposal):
        return report.report(reviewed=proposal['approval'], authorized=True, authorize_memory=True,
            assume_quiescence=True, confirm_rules=True)

    def response(self, report):
        row = report.report_record(); action = report.journal.inspect()['state']['execution']['actions'][row['action']]
        binding = report.effect_binding(row, action)
        receipt = report.journal.response(row['action'], action, binding[1], binding[2], target=report.target,
            baseline=typed(Permit, row['reservation']).decision.baseline)
        return row, action, receipt

    @stage1_operations
    def test_lost_after_delivery_cold_reconcile_and_explicit_next_ci_amendment(self):
        accepted, report = self.accepted_report(); proposed = report.report_preview()
        before = self.c.memory.inspect()
        with self.assertRaises(ADPError):
            report.report(reviewed=proposed['approval'], authorized=False, authorize_memory=True,
                assume_quiescence=True, confirm_rules=True)
        self.assertEqual(self.c.memory.inspect(), before); self.assertEqual(self.all_comments, [])
        self.http.report_loss = 'after'
        comments = []
        request = self.http.request
        def delayed_visibility(method, path, body, **kwargs):
            if comments and method == 'GET' and path.startswith(self.http.target.api + '/issues/1/comments?'):
                return Response(200, b'[]')
            try:
                return request(method, path, body, **kwargs)
            except NetworkTransportError:
                self.assertEqual((method, path), ('POST', self.http.target.api + '/issues/1/comments'))
                comments.append(self.all_comments.pop())
                raise
        with patch.object(self.http, 'request', delayed_visibility):
            if self.c.recoverable():
                self.assertEqual(self.apply_report(report, proposed)['status'], 'NETWORK_UNRESOLVED')
            else:
                with self.assertRaisesRegex(ADPError, 'UNKNOWN report'):
                    self.apply_report(report, proposed)
        pending, action, original_response = self.response(report)
        self.assertEqual((action['status'], pending['comment'], self.all_comments), ('SUBMITTED', None, []))
        self.assertTrue(original_response['stop']['confirmed'])
        self.assertEqual(len(comments), 1)
        self.personal = load_state(self.personal.directory)
        self.c = ProductCoordinator(self.personal, self.transport, None, runtime=self.runtime, clock=lambda: self.now)
        report = PersonalReport(self.c, transport=self.http); self.http.authorize_write = report.write_authorized
        self.all_comments.extend(comments)
        result = report.report(reviewed=proposed['approval'], authorized=False, authorize_memory=True,
            assume_quiescence=False, confirm_rules=False, reconcile_only=True)
        self.assertEqual((result['status'], result['accounting'], result['accounted_outcome']), ('REPORTED', 'RECORDED', 'PASS'))
        row, action, receipt = self.response(report)
        self.assertEqual((row['action'], row['reservation'], receipt), (pending['action'], pending['reservation'], original_response))
        self.assertFalse(receipt['response']['acknowledged']); self.assertTrue(receipt['stop']['confirmed'])
        self.assertEqual(action['status'], 'OBSERVED'); self.assertEqual(action['observation'], row['observation'])
        self.assertEqual((len(self.all_comments), len([x for x in self.http.effects if x[1].endswith('/comments')])), (1, 1))
        original_row = report.report_path.read_bytes(); settled = self.c.memory.inspect(); requests = len(self.requests)
        self.personal = load_state(self.personal.directory)
        self.c = ProductCoordinator(self.personal, self.transport, None, runtime=self.runtime, clock=lambda: self.now)
        report = PersonalReport(self.c, transport=self.http); self.http.authorize_write = report.write_authorized
        with patch.object(report.c.guard, 'observe', side_effect=AssertionError('No duplicate REPORT accounting')):
            again = self.apply_report(report, proposed)
        self.assertEqual(again['reference'], result['reference']); self.assertEqual(again['status'], 'REPORTED')
        self.assertEqual(self.c.memory.inspect(), settled); self.assertEqual(report.report_path.read_bytes(), original_row)
        self.assertEqual((len(self.all_comments), len(self.requests)), (1, requests))
        track = self.c.track; successor = next(i for i, o in track.originals.items() if o.issue.number == 2)
        choices = replace(self.choices, issue=2, directory=track.root / 'windows' / digest(successor),
            branch='work/issue-2', github_ci=None)
        with self.assertRaisesRegex(ADPError, 'Synchronize'): track.next_preview(report, choices)
        self.assertEqual(self.c.memory.inspect(), settled)
        # Explicit fixture owner preparation; the engine never fetches.
        gv(self.a, 'fetch', '--no-tags', '--no-write-fetch-head', str(self.store), accepted['merge'])
        gv(self.a, 'merge', '--ff-only', accepted['merge'])
        inherited = track.next_preview(report, choices)
        self.assertEqual(inherited['result']['plan']['check_requirements'], 'PRESENT')
        off = replace(choices, github_ci=False, checks=(), accept_native_job_records=False)
        with patch('adp.personal_enrollment.native_inventory', side_effect=AssertionError('No CI identity for explicit off successor')):
            amended = track.next_preview(report, off)
            self.assertEqual(amended['result']['plan']['check_requirements'], 'NOT_REQUIRED')
            self.assertEqual(amended['result']['plan']['checks'], [])
            self.assertNotEqual(amended['setup_approval'], inherited['setup_approval'])
            with self.assertRaises(ADPError):
                track.next(report, off, reviewed=inherited['approval'], setup_approval=inherited['setup_approval'], authorized=True)
            self.assertEqual(self.c.memory.inspect(), settled); self.assertIsNone(track.next_record())
            enrolled = track.next(report, off, reviewed=amended['approval'], setup_approval=amended['setup_approval'], authorized=True)
        self.assertEqual(enrolled['status'], 'NEXT_ENROLLED_SCOPE_REVIEW_REQUIRED')
        child = load_state(Path(enrolled['directory']))
        self.assertEqual(child.plan['check_requirements'], 'NOT_REQUIRED'); self.assertEqual(child.plan['check_identity_status'], 'NOT_REQUESTED')
        self.assertIsNone(self.personal.memory().inspect()['state']['owner']); self.assertTrue(child.memory().inspect()['local_owner'])
        self.assertFalse((child.state / 'run.json').exists()); self.assertFalse(list((child.state / 'workers').glob('*.json')))
        again = track.next(report, off, reviewed=amended['approval'], setup_approval=amended['setup_approval'], authorized=True)
        self.assertEqual(again['status'], 'NEXT_ALREADY_ENROLLED'); self.assertEqual(load_state(child.directory).plan, child.plan)
        self.assertEqual(len(self.requests), requests); self.runtime.dispatch.assert_not_called()
        print('ACTUAL_REPORT_LOST_AFTER_AND_NEXT_AMENDMENT', json.dumps({'source': accepted['source'], 'merge': accepted['merge'],
            'report_action': row['action'], 'response': receipt, 'report_status': result,
            'inherited_ci': inherited['result']['plan']['check_requirements'], 'amended_ci': child.plan['check_requirements'],
            'child': str(child.directory), 'parent_released': True, 'successor_workers': 0, 'comments': 1}, sort_keys=True), flush=True)

    @stage1_operations
    def test_lost_before_delivery_retains_unknown_and_blocks_replacement_and_next(self):
        accepted, report = self.accepted_report(); proposed = report.report_preview()
        self.http.report_loss = 'before'
        def apply_uncertain():
            if self.c.recoverable():
                result = self.apply_report(report, proposed)
                self.assertEqual((result['status'], result['facts']['stop'], result['facts']['effect']),
                    ('NETWORK_UNRESOLVED', 'STOPPED', 'UNKNOWN'))
            else:
                with self.assertRaisesRegex(ADPError, 'UNKNOWN report'):
                    self.apply_report(report, proposed)
        apply_uncertain()
        row, action, receipt = self.response(report)
        self.assertEqual(action['status'], 'SUBMITTED'); self.assertIsNone(row['observation']); self.assertIsNone(row['comment'])
        self.assertFalse(receipt['response']['acknowledged']); self.assertTrue(receipt['stop']['confirmed'])
        pending = self.c.memory.inspect(); original = report.report_path.read_bytes(); requests = len(self.requests)
        if self.c.recoverable():
            from adp.runtime_limits import causal_details
            with self.assertRaises(ADPError) as denied:
                report.report_preview()
            self.assertEqual(causal_details(denied.exception)['reason'], 'EFFECT_UNRECONCILED')
            # Re-observation owns bounded read work. With a fixed clock it
            # adds no new elapsed charge or physical attempt accounting.
            import time
            with patch('time.monotonic', return_value=time.monotonic()):
                apply_uncertain()
        else:
            self.assertEqual(report.report_preview(), proposed)
            apply_uncertain()
        with self.assertRaises(PersonalBlocked) as status:
            self.c.track.status(transport=self.http)
        self.assertEqual(status.exception.reason, 'TRACK_EFFECT_UNSETTLED')
        successor = next(i for i, o in self.c.track.originals.items() if o.issue.number == 2)
        choices = replace(self.choices, issue=2, directory=self.c.track.root / 'windows' / digest(successor), branch='work/issue-2')
        with self.assertRaises(PersonalBlocked) as next_status:
            self.c.track.next_preview(report, choices)
        self.assertEqual(next_status.exception.reason,
            'REPORT_COMMENT_UNVERIFIED' if self.c.recoverable() else 'TRACK_EFFECT_UNSETTLED')
        current = self.c.memory.inspect()
        self.assertEqual(current['state'], pending['state'])
        self.assertEqual(report.report_path.read_bytes(), original)
        self.assertTrue(self.c.memory.inspect()['local_owner']); self.assertIsNone(self.c.track.next_record())
        self.assertEqual((len(self.all_comments), len([x for x in self.http.effects if x[1].endswith('/comments')])), (0, 1))
        self.assertEqual(len(self.requests), requests); self.runtime.dispatch.assert_not_called()
        print('ACTUAL_REPORT_LOST_BEFORE', json.dumps({'source': accepted['source'], 'report_action': row['action'],
            'canonical_status': action['status'], 'response': receipt, 'post_attempts': 1, 'comments': 0,
            'replacement_and_next': 'REFUSED', 'owner_retained': True}, sort_keys=True), flush=True)


if __name__ == '__main__': unittest.main()
