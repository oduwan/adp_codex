"""Current late owners reuse stopped prerequisites and REPORT uncertainty cases.

No second full lifecycle or Worker dispatch. The ordinary finite routing has its
separate representative proof; these variants qualify time-only renewal at its
changed completion/REPORT dependencies in current formats and both CI modes.
"""
from copy import deepcopy
from dataclasses import replace
from unittest.mock import patch

from adp.discovery_schema import typed
from adp.discovery_types import Issue
from adp.personal_product import PersonalProduct
from adp.personal_report import PersonalReport
import test_final_product_coverage
import test_late_continuation
from test_personal_advance import AdvanceFixture


class CurrentLateCoverageTests(test_final_product_coverage.ResidualProductCoverageTests):
    usage = test_late_continuation.LateContinuationTests.usage
    renew = test_late_continuation.LateContinuationTests.renew
    reconnect = test_late_continuation.LateContinuationTests.reconnect
    closed_stage_refusals = test_late_continuation.LateContinuationTests.closed_stage_refusals

    def accepted_report(self):
        required = 'lost_after_delivery' in self._testMethodName
        self.choices = replace(self.choices, github_ci=required)
        AdvanceFixture.capture_ci(self)
        p = self.late_prerequisites()
        proposed = p.proposed('MERGE', method='merge', delegate=True)
        merged = p.intent('MERGE', reviewed=proposed['approval'], authorized=True,
            authorize_memory=True, assume_quiescence=True, confirm_rules=True,
            method='merge', delegate=True, accept_envelope=True)
        self.assertEqual(merged['status'], 'MERGED_DELEGATED_VERIFIED')
        self.closed_stage_refusals(required)
        identity = typed(Issue, self.personal.intent['original']).identity
        usage = self.usage()
        workers = {f.name: f.read_bytes() for f in self.c.workers.directory.glob('*.json')}
        effects = deepcopy(self.http.effects)
        gates = deepcopy(p.record()['gates'])
        with patch.object(PersonalProduct, 'observe_ci', side_effect=AssertionError('No repeated settled CI')):
            self.renew()  # Settled MERGE; original effect/CI provenance survives.
            p = self.product
            proposed = self.track.completion_preview(p)
            accepted = self.track.complete(p, reviewed=proposed['approval'], authorized=True, confirm_acceptance=True)
            self.assertEqual(accepted, self.track.accepted(identity, transport=self.http, runtime=self.runtime))
            self.assertEqual(self.track.accepted(identity, transport=self.http, runtime=self.runtime)['ci']['status'],
                'PASS' if required else 'NOT_REQUIRED')
            self.renew()  # Accepted completion; never reopen premerge work.
            self.assertIsNotNone(self.track.accepted(identity, transport=self.http, runtime=self.runtime))
            report = PersonalReport(self.c, transport=self.http)
        self.assertEqual(self.usage(), usage)
        self.assertEqual(self.http.effects, effects)
        self.assertEqual(self.product.record()['gates'], gates)
        self.assertEqual({f.name: f.read_bytes() for f in self.c.workers.directory.glob('*.json')}, workers)
        self.runtime.dispatch.assert_not_called()
        self.http.authorize_write = report.write_authorized
        return accepted, report
