"""Actual accepted/settled NEXT; only Worker and remote responses are synthetic."""
import subprocess
from copy import deepcopy
from dataclasses import replace
import hashlib
import json
from pathlib import Path
import sys
import traceback
from unittest.mock import patch

sys.path.extend((str(Path(__file__).resolve().parents[1] / 'tests'),
                 str(Path(__file__).resolve().parents[1] / 'tests_m7')))

from adp.errors import ADPError
from adp.discovery_schema import typed
from adp.guard_types import Permit
from adp.network_http import Response
from adp.personal_report import PersonalReport
from adp.personal_storage import INTENT, load_state
from adp.personal_runner import AdvanceSelection
from network_fixtures import gv
from test_personal_advance import AdvanceFixture
from personal_ci_diagnostic import initial_ci_diagnostic, stage1_operations


class NextTests(AdvanceFixture):
    def predecessor(self, *, interrupt_report=False):
        self.start()
        accounting = self.capture_ci()  # Existing actual receipt/counter capture, before initial assertion.
        with initial_ci_diagnostic(accounting):
            receipt = self.merged()  # Actual implementation; no restarted observation or seeded acceptance.
        self.track = self.c.track
        selection = AdvanceSelection(('NEXT',), 'NEXT', authorize_memory=True,
            next_choices=self.next_choices(2))
        if interrupt_report:
            identity = next(i for i, o in self.track.originals.items() if o.issue.number == 1)
            path = self.track.completion_path(identity); withheld = path.with_suffix('.fixture-withheld')
            path.rename(withheld)
            try:
                before = self.c.memory.inspect()
                with self.assertRaisesRegex(ADPError, 'actual accepted original predecessor'):
                    self.c.advance_preview(selection, transport=self.http)
                self.assertEqual(self.c.memory.inspect(), before)
            finally:
                withheld.rename(path)
            with self.assertRaisesRegex(ADPError, 'settled original REPORT'):
                self.c.advance_preview(selection, transport=self.http)
        report = PersonalReport(self.c, transport=self.http)
        self.assertIs(self.c.product, report)
        preview = report.report_preview()
        actual = report.journal.update_effect
        def interrupted(*args, **kwargs):
            actual(*args, **kwargs)
            raise OSError('Controlled interruption with REPORT observed and accounting pending, before Guard.observe')
        if interrupt_report:
            with patch.object(report.journal, 'update_effect', side_effect=interrupted):
                with self.assertRaisesRegex(OSError, 'Controlled interruption'):
                    report.report(reviewed=preview['approval'], authorized=True, authorize_memory=True,
                        assume_quiescence=True, confirm_rules=True)
            status = report.report_status()
            self.assertEqual(status['status'], 'REPORT_OBSERVED_UNACCOUNTED', status)
            before = self.c.memory.inspect()
            row = report.report_record()
            action = before['state']['execution']['actions'][row['action']]
            permit = typed(Permit, row['reservation'])
            guard = before['state']['progress_guard']['requirements'][row['requirement']]
            pending = self.c.record()['coordination']
            binding = report.effect_binding(row, action)
            response = report.journal.response(row['action'], action, binding[1], binding[2],
                target=report.target, baseline=permit.decision.baseline)
            self.assertEqual(action['status'], 'OBSERVED')
            self.assertEqual(row['observation'], action['observation'])
            self.assertEqual(row['observation']['status'], 'PRESENT')
            self.assertEqual([row['comment']], self.all_comments)
            self.assertTrue(response['response']['acknowledged'])
            self.assertTrue(response['stop']['confirmed'])
            self.assertEqual(response['action'], row['action'])
            self.assertEqual(response['guard']['token'], permit.token)
            self.assertEqual(pending['permit'], row['reservation'])
            self.assertEqual(pending['observation']['outcome'], 'PASS')
            self.assertEqual(pending['observation']['evidence'], ['personal:report:' + row['action']])
            self.assertEqual(guard['active']['id'], permit.token)
            self.assertEqual(guard['sequence'], permit.decision.baseline.sequence)
            self.assertIsNone(row['after'])
            self.assertNotIn(row['action'], before['state']['execution']['publications'])
            response_path = self.c.memory.control / ('effect-response-' + row['action'] + '.json')
            retained = {p: p.read_bytes() for p in (report.report_path, self.c.path, response_path)}
            workers, effects = len(self.requests), deepcopy(self.http.effects)
            with self.assertRaises(ADPError) as error:
                try:
                    self.c.advance_preview(selection, transport=self.http)
                except ADPError as caught:
                    # Capture before assertRaises clears the original traceback.
                    print('ACTUAL_F3_UNSETTLED_REPORT_EXCEPTION', json.dumps({
                        'type': type(caught).__name__, 'predicate': str(caught)[:512],
                        'predicate_truncated': len(str(caught)) > 512,
                        'frames': [{'file': Path(f.filename).name, 'function': f.name, 'line': f.lineno}
                            for f in traceback.extract_tb(caught.__traceback__)[-12:]]}, sort_keys=True), flush=True)
                    raise
            after = self.c.memory.inspect()
            self.assertEqual(after, before)
            self.assertEqual(after['checkpoint'], before['checkpoint'])
            self.assertEqual(after['state']['owner'], before['state']['owner'])
            self.assertEqual(after['local_owner'], before['local_owner'])
            for path, content in retained.items():
                self.assertEqual(path.read_bytes(), content)
            self.assertEqual(report.report_record()['reservation'], row['reservation'])
            self.assertEqual(self.c.record()['coordination'], pending)
            self.assertFalse((self.personal.state / 'next-intent.json').exists())
            self.assertEqual(len(self.requests), workers)
            self.assertEqual(self.http.effects, effects)
            self.assertEqual(self.all_comments, [row['comment']])
            print('ACTUAL_F3_UNSETTLED_REPORT', json.dumps({'status': status['status'],
                'predicate': str(error.exception), 'checkpoint_unchanged': True,
                'owner_unchanged': True, 'original_report_permit_response_unchanged': True,
                'no_next_intent_worker_or_effect': True}, sort_keys=True), flush=True)
            self.assertIn(str(error.exception), ('NEXT requires the settled original REPORT',
                'Accepted execution journal changed; settle the original REPORT first',
                'Own comment delta lacks its canonical exact report receipt',
                'Original ticket has unrelated or ambiguous changes'))
            report = PersonalReport(self.c, transport=self.http)
            self.assertIs(self.c.product, report)
            result = report.report(reviewed=preview['approval'], authorized=False, authorize_memory=True,
                assume_quiescence=False, confirm_rules=False, reconcile_only=True)
            reconciled = report.report_record()
            settled = self.c.memory.inspect()
            self.assertEqual(reconciled['approval'], preview['approval'])
            self.assertEqual(reconciled['reservation'], row['reservation'])
            self.assertEqual(response_path.read_bytes(), retained[response_path])
            self.assertEqual(reconciled['comment'], row['comment'])
            self.assertEqual(reconciled['observation'], row['observation'])
            self.assertIsNotNone(reconciled['after'])
            self.assertIsNone(self.c.record()['coordination'])
            self.assertIsNone(settled['state']['progress_guard']['requirements'][row['requirement']]['active'])
            self.assertEqual(settled['state']['execution']['publications'][row['action']]['reference'],
                row['observation']['reference'])
            self.assertEqual(self.http.effects, effects)
            self.assertEqual(len(self.requests), workers)
            print('ACTUAL_F3_REPORT_RECONCILED', json.dumps({'status': result['status'],
                'original_approval_permit_response': True, 'guard_settled': True,
                'comment_count': len(self.all_comments), 'new_workers_or_effects': False}, sort_keys=True), flush=True)
        else:
            result = report.report(reviewed=preview['approval'], authorized=True, authorize_memory=True,
                assume_quiescence=True, confirm_rules=True)
        self.assertEqual(result['status'], 'REPORTED', result)
        self.assertEqual(report.report_status()['status'], 'REPORTED')
        self.assertEqual(len(self.all_comments), 1)
        return receipt, selection

    def unchanged(self, before, workers, effects):
        self.assertEqual(self.c.memory.inspect(), before)
        self.assertEqual(len(self.requests), workers)
        self.assertEqual(self.http.effects, effects)
        self.assertFalse((self.personal.state / 'next-intent.json').exists())

    def test_wrong_repository_is_a_stopped_rejection_without_handoff(self):
        """A modeled 404 must refuse this source without creating an uncertain stop."""
        receipt, selected = self.predecessor()
        self.synchronize(receipt['merge'])
        before, workers, effects = self.c.memory.inspect(), len(self.requests), deepcopy(self.http.effects)
        request = self.http.request
        def wrong_repository(method, path, body, **kwargs):
            if method == 'GET' and path == '/repos/other/wrong':
                return Response(404, b'{}')
            return request(method, path, body, **kwargs)
        gv(self.a, 'remote', 'set-url', 'forge', 'https://github.com/other/wrong.git')
        with patch.object(self.http, 'request', wrong_repository):
            with self.assertRaisesRegex(ADPError, 'Authenticate the owning account'):
                self.c.advance_preview(selected, transport=self.http)
        self.assertFalse(list(self.c.memory.control.glob('network-stop-*.json')))
        self.unchanged(before, workers, effects)

    @stage1_operations
    def test_actual_settled_predecessor_next_proposal_exact_approvals_and_owner_transition(self):
        receipt, selected = self.predecessor(interrupt_report=True)
        old = self.c.memory
        before = old.inspect(); workers = len(self.requests); effects = deepcopy(self.http.effects)
        retained = {str(path): path.read_bytes() for path in (
            self.personal.directory / INTENT, self.c.path, self.personal.state / 'report.json',
            self.track.completion_path(next(i for i, o in self.track.originals.items() if o.issue.number == 1)))}
        original_expiry = self.personal.plan['window']['expires_at']
        with self.assertRaisesRegex(ADPError, 'Synchronize'):
            self.c.advance_preview(selected, transport=self.http)
        self.unchanged(before, workers, effects)
        feature = gv(self.personal.feature, 'rev-parse', 'HEAD')
        self.synchronize(receipt['merge'])  # Explicit project owner fast-forward.
        self.assertEqual(gv(self.a, 'rev-parse', 'HEAD'), receipt['merge'])
        self.assertEqual(gv(self.a, 'symbolic-ref', 'HEAD'), 'refs/heads/trunk')
        self.assertFalse(gv(self.a, 'status', '--porcelain', '--untracked-files=all'))
        self.assertEqual(gv(self.personal.feature, 'rev-parse', 'HEAD'), feature)
        with self.assertRaisesRegex(ADPError, 'Original checkout or committed governance changed'):
            self.c.invocation()
        self.unchanged(before, workers, effects)
        root = Path(self.personal.plan['checkout']['path'])
        # A same-tree sibling is still a divergent commit. Even explicit
        # project synchronization must refuse to replace this checkout.
        base = self.personal.plan['checkout']['head']
        tree = gv(root, 'rev-parse', receipt['merge'] + '^{tree}')
        sibling = gv(root, 'commit-tree', tree, '-p', base, '-m', 'Different native history')
        for kind in ('stale', 'wrong_ref', 'dirty', 'divergent'):
            if kind in ('stale', 'divergent'):
                head = base if kind == 'stale' else sibling
                gv(root, 'read-tree', '--reset', '-u', head)
                gv(root, 'update-ref', 'refs/heads/trunk', head)
                self.assertFalse(gv(root, 'status', '--porcelain', '--untracked-files=all'))
                if kind == 'divergent':
                    with self.assertRaises(subprocess.CalledProcessError):
                        gv(root, 'merge', '--ff-only', receipt['merge'])
                    self.assertEqual(gv(root, 'rev-parse', 'HEAD'), sibling)
            elif kind == 'wrong_ref':
                gv(root, 'checkout', '-b', 'fixture-wrong-next-ref')
            else:
                (root / 'fixture-untracked-next').write_text('must refuse\n')
            try:
                with self.assertRaisesRegex(ADPError, 'clean current native default/base source'):
                    self.c.advance_preview(selected, transport=self.http)
                self.unchanged(before, workers, effects)
            finally:
                if kind in ('stale', 'divergent'):
                    gv(root, 'read-tree', '--reset', '-u', receipt['merge'])
                    gv(root, 'update-ref', 'refs/heads/trunk', receipt['merge'])
                elif kind == 'wrong_ref':
                    gv(root, 'checkout', 'trunk')
                else:
                    (root / 'fixture-untracked-next').unlink()
        ports = self.c.product, self.c.transport, self.c.ci_transport, self.c.authority, self.c.guard
        first = self.c.advance_preview(selected, transport=self.http)
        self.assertEqual((self.c.product, self.c.transport, self.c.ci_transport, self.c.authority, self.c.guard), ports)
        self.assertEqual(first['status'], 'ADVANCE_PROPOSED')
        self.assertEqual(first['result']['subject'], 'NEXT')
        self.assertEqual(first['result']['invocation']['operation'], 'handoff')
        self.now += 1
        second = self.c.advance_preview(selected, transport=self.http)
        self.assertEqual(first['approval'], second['approval'])
        old_issue = self.transport.api.responses[self.prefix + '/issues/1'].body
        old_issue['body'] += ' Later work on this accepted result.'
        self.all_pulls[0]['body'] += ' Historical PR metadata edit.'
        historical_edit = self.c.advance_preview(selected, transport=self.http)
        self.assertEqual(first['approval'], historical_edit['approval'])
        self.unchanged(before, workers, effects)
        altered = replace(selected, next_choices=replace(selected.next_choices, paths=('other',)))
        with self.assertRaisesRegex(ADPError, 'changed under the original invocation lease'):
            self.c.advance(altered, reviewed=first['approval'], authorized=True, transport=self.http)
        self.unchanged(before, workers, effects)
        self.assertEqual((self.c.product, self.c.transport, self.c.ci_transport, self.c.authority, self.c.guard), ports)
        proposal = self.c.advance(selected, reviewed=first['approval'], authorized=True, transport=self.http)
        self.assertEqual(proposal['status'], 'NEXT_PROPOSED', proposal)
        self.unchanged(before, workers, effects)
        wrong = replace(selected, next_reviewed='personal-next:' + '0' * 64,
            setup_approved=proposal['result']['setup_approval'])
        view = self.c.advance_preview(wrong, transport=self.http)
        with self.assertRaisesRegex(ADPError, 'Exact successor approvals changed'):
            self.c.advance(wrong, reviewed=view['approval'], authorized=True, transport=self.http)
        self.unchanged(before, workers, effects)
        wrong_setup = replace(selected, next_reviewed=proposal['result']['approval'],
            setup_approved=proposal['result']['setup_approval'][:-64] + '0' * 64)
        view = self.c.advance_preview(wrong_setup, transport=self.http)
        with self.assertRaisesRegex(ADPError, 'Personal plan changed'):
            self.c.advance(wrong_setup, reviewed=view['approval'], authorized=True, transport=self.http)
        self.unchanged(before, workers, effects)
        actual_preview = self.track.next_preview
        def expire(*args, **kwargs):
            result = actual_preview(*args, **kwargs)
            self.c.clock = lambda: original_expiry
            return result
        old_clock = self.c.clock
        try:
            with patch.object(self.track, 'next_preview', side_effect=expire):
                with self.assertRaisesRegex(ADPError, 'Personal consent changed or expired'):
                    self.c.advance(selected, reviewed=second['approval'], authorized=True, transport=self.http)
        finally:
            self.c.clock = old_clock
        self.unchanged(before, workers, effects)
        approved = replace(selected, next_reviewed=proposal['result']['approval'],
            setup_approved=proposal['result']['setup_approval'])
        outer = self.c.advance_preview(approved, transport=self.http)
        result = self.c.advance(approved, reviewed=outer['approval'], authorized=True, transport=self.http)
        self.assertEqual(result['status'], 'NEXT_ENROLLED_SCOPE_REVIEW_REQUIRED', result)
        child = load_state(Path(result['directory']))
        self.assertEqual(child.plan['checkout']['head'], receipt['merge'])
        self.assertEqual(child.plan['issue'], 2)
        self.assertIsNone(old.inspect()['state']['owner'])
        self.assertTrue(child.memory().inspect()['local_owner'])
        self.assertEqual(child.memory().inspect()['state']['generation'], 1)
        self.assertTrue((child.state / 'track-link.json').is_file())
        self.assertFalse((child.state / 'run.json').exists())
        self.assertEqual(len(self.requests), workers); self.assertEqual(self.http.effects, effects)
        after = old.inspect(); intent = (self.personal.state / 'next-intent.json').read_bytes()
        for operation in (lambda: self.c.advance_preview(approved, transport=self.http),
                          lambda: self.c.advance(approved, reviewed=outer['approval'], authorized=True, transport=self.http)):
            again = operation()
            self.assertEqual(again['status'], 'NEXT_ALREADY_ENROLLED', again)
            self.assertIsNone(again['approval'])
            self.assertEqual(old.inspect(), after)
            self.assertEqual((self.personal.state / 'next-intent.json').read_bytes(), intent)
        for path, content in retained.items(): self.assertEqual(Path(path).read_bytes(), content)
        self.assertEqual(after['state']['progress_guard'], before['state']['progress_guard'])
        self.assertEqual(self.personal.plan['window']['expires_at'], original_expiry)
        print('ACTUAL_F3_NEXT', json.dumps({'status': result['status'], 'source': child.plan['checkout']['head'],
            'parent_source': receipt['source'], 'parent_checkpoint_before': before['checkpoint'],
            'parent_checkpoint_after': after['checkpoint'], 'old_owner': after['state']['owner'],
            'child_generation': child.memory().inspect()['state']['generation'], 'workers': workers,
            'new_workers': len(self.requests) - workers, 'effects': [m for m, _, _ in effects],
            'original_expiry': original_expiry, 'retained_next_sha256': hashlib.sha256(intent).hexdigest()}, sort_keys=True), flush=True)

    @stage1_operations
    def test_actual_interrupted_next_returns_original_subject_without_automatic_retry(self):
        receipt, selected = self.predecessor()
        self.synchronize(receipt['merge'])
        proposal = self.advance(selected)
        approved = replace(selected, next_reviewed=proposal['result']['approval'],
            setup_approved=proposal['result']['setup_approval'])
        outer = self.c.advance_preview(approved, transport=self.http)
        import adp.personal_track as module
        workers = len(self.requests); effects = deepcopy(self.http.effects)
        with patch.object(module, 'apply_personal', side_effect=OSError('Controlled interruption after original owner release')):
            with self.assertRaisesRegex(OSError, 'Controlled interruption'):
                self.c.advance(approved, reviewed=outer['approval'], authorized=True, transport=self.http)
        before = self.c.memory.inspect(); intent = (self.personal.state / 'next-intent.json').read_bytes()
        self.assertIsNone(before['state']['owner'])
        original = self.track.next_record()
        for operation in (lambda: self.c.advance_preview(approved, transport=self.http),
                          lambda: self.c.advance(approved, reviewed=outer['approval'], authorized=True, transport=self.http)):
            result = operation()
            self.assertEqual(result['status'], 'NEXT_PROPOSED_RETAINED', result)
            self.assertEqual((result['approval'], result['setup_approval']), (original['approval'], original['setup']))
            self.assertEqual(self.c.memory.inspect(), before)
            self.assertEqual((self.personal.state / 'next-intent.json').read_bytes(), intent)
            self.assertFalse(approved.next_choices.directory.exists())
        # Recovery is an explicit call to the existing original NEXT operation, never foreground auto-retry.
        from adp.personal_product import PersonalProduct
        recovered = self.track.next(PersonalProduct(self.c, transport=self.http), approved.next_choices,
            reviewed=original['approval'], setup_approval=original['setup'], authorized=True)
        self.assertEqual(recovered['status'], 'NEXT_ENROLLED_SCOPE_REVIEW_REQUIRED', recovered)
        self.assertEqual(len(self.requests), workers); self.assertEqual(self.http.effects, effects)
        self.assertEqual((self.personal.state / 'next-intent.json').read_bytes(), intent)
        print('ACTUAL_F3_RETAINED', json.dumps({'status': result['status'], 'recovery': recovered['status'],
            'workers': workers, 'original_intent_sha256': hashlib.sha256(intent).hexdigest()}, sort_keys=True), flush=True)
