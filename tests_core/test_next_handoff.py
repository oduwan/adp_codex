"""Public NEXT must still have proof and an eligible child when it releases M1."""
from copy import deepcopy
from dataclasses import replace
import json
from pathlib import Path
import unittest
from unittest.mock import patch

from adp.cli import parser
from adp.errors import ADPError
from adp.execution_memory import invocation_lock
from adp.personal_cli import run
from adp.personal_product_review import ProductCoordinator
from adp.personal_storage import load_state
import adp.personal_track as track
from test_personal_hotfix_lifecycle import LifecycleCLI
from personal_track_fixtures import TrackFixture
from network_fixtures import gv


class LegacyTrack(TrackFixture):
    def native_track(self):
        self.choices = replace(self.choices, github_ci=False, checks=(),
            accept_native_job_records=False, seconds=3600)
        self.enroll_track(numbers=(1, 2))


class Handoff(LifecycleCLI):
    scope = ('--next-issue', '2', '--path', 'product', '--feature-branch', 'work/issue-2', '--no-github-ci')
    direct = (*scope, '--seconds', '1800')
    outer = ('--allow-operation', 'NEXT', '--stop-after', 'NEXT', '--authorize-memory-write',
        *scope, '--next-seconds', '1800')

    def command(self, verb, *extra):
        f = self.f
        args = parser().parse_args(['personal', verb, '--repo', str(f.a), '--remote', 'forge',
            '--directory', str(f.personal.directory), *extra])
        return run(args, transport=f.transport, runtime=f.runtime, clock=lambda: f.now, publication_transport=f.http)

    def evidence(self):
        f = self.f
        # Include the entire Guard, execution journal, intervals, approvals and physical receipts.
        paths = [self.path, self.intent, f.c.path, *f.c.memory.control.glob('effect*json')]
        for folder in ('links', 'admissions', 'accepted'):
            paths.extend((f.c.track.root / folder).glob('*.json'))
        return (f.c.memory.inspect(), {p: p.read_bytes() for p in paths if p.exists()},
            len(f.requests), deepcopy(f.http.effects), deepcopy(f.all_comments))

    def refused(self, verb, *args, reason=None):
        before = self.evidence()
        result, code = self.command(verb, *args)
        self.assertEqual((code, result['status']), (4, 'BLOCKED'), result)
        if reason:
            self.assertEqual(result['blockers'][0]['code'], reason, result)
        self.assertIsNone(result.get('approval'))
        self.assertIsNone(result.get('setup_approval'))
        self.assertEqual(self.evidence(), before)
        self.assertTrue(before[0]['local_owner'])
        self.assertFalse(self.child.exists())

    def test_settlement_at_preview_cold_apply_and_original_release(self):
        """Neither COMPLETE nor a durable intent replaces the one original REPORT."""
        self.accepted()
        f = self.f
        self.path = f.personal.state / 'report.json'
        self.intent = f.personal.state / 'next-intent.json'
        self.child = f.c.track.next_directory(2)
        f.synchronize(f.all_pulls[0]['merge_commit_sha'])
        self.refused('next-preview', *self.direct, reason='ORIGINAL_REPORT_UNSETTLED')
        self.refused('advance-preview', *self.outer, reason='ORIGINAL_REPORT_UNSETTLED')
        self.assertFalse(self.intent.exists())
        self.assertEqual(f.all_comments, [])

        report = self.ok('report-preview', status='REPORT_PROPOSED')
        write = ('--reviewed', report['approval'], '--authorize-report', *self.effect)
        def pending(path, row):
            track.immutable(path, row)
            if path == self.path:
                raise OSError('Interrupted before REPORT admission')
        with patch('adp.personal_report.immutable', pending):
            self.assertEqual(self.command('report', *write)[1], 4)
        unadmitted, code = self.command('report-status')
        self.assertEqual((code, unadmitted['status']), (4, 'REPORT_INTENT_UNADMITTED'))
        self.refused('next-preview', *self.direct, reason='ORIGINAL_REPORT_UNSETTLED')
        self.assertFalse(f.all_comments)
        self.ok('report', *write, status='REPORTED')
        self.reopen()
        if f.c.recoverable():
            # A different operation owns this live interval. NEXT cannot close it.
            first = self.ok('advance-preview', *self.outer, status='ADVANCE_PROPOSED')
            original = self.ok('next-preview', *self.direct, status='NEXT_PROPOSED')
            f.c.open_task_clock()
            self.refused('advance', *self.outer, '--reviewed', first['approval'], '--authorize-execution')
            self.refused('next-preview', *self.direct)
            f.c.close_task_clock()
            self.refused('next', *self.direct, '--reviewed', original['approval'], '--setup-approved',
                original['setup_approval'], '--authorize-memory-write')  # Stale checkpoint.
        p = self.ok('next-preview', *self.direct, status='NEXT_PROPOSED')
        apply = (*self.direct, '--reviewed', p['approval'], '--setup-approved', p['setup_approval'],
            '--authorize-memory-write')
        approved = (*self.outer, '--next-reviewed', p['approval'], '--setup-approved', p['setup_approval'])
        outer = self.ok('advance-preview', *approved, status='ADVANCE_PROPOSED')
        advance = (*approved, '--reviewed', outer['approval'], '--authorize-execution')
        with patch.object(ProductCoordinator, 'status', side_effect=AssertionError('No old Worker status')):
            self.refused('advance', *approved, '--reviewed', outer['approval'])  # Missing execution authorization.
        before, files, workers, effects, comments = self.evidence()
        held = self.path.with_suffix('.held')
        self.path.rename(held)
        self.reopen()
        for verb, opts in (('next', apply), ('advance', advance)):
            self.refused(verb, *opts, reason='REPORT_RECEIPT_MISSING')
        held.rename(self.path)
        with patch.dict(f.all_comments[0], body=f.all_comments[0]['body'] + ' edited'):
            self.refused('next-preview', *self.direct, reason='REPORT_COMMENT_UNVERIFIED')
            self.refused('next', *apply, reason='REPORT_COMMENT_UNVERIFIED')
        self.assertFalse(self.intent.exists())

        # Final setup and comment reads can each cross a proof change. Neither
        # can authorize a fresh durable intent from mixed observations.
        plan = track.plan_personal
        def lose_proof(*args, **kw):
            result = plan(*args, **kw)
            self.path.rename(held)
            return result
        with patch.object(track, 'plan_personal', lose_proof):
            result, code = self.command('next', *apply)
        self.assertEqual((code, result['blockers'][0]['code']), (4, 'REPORT_RECEIPT_MISSING'))
        held.rename(self.path)
        request = f.http.request
        def change_witness(method, path, body, **kw):
            response = request(method, path, body, **kw)
            if path.endswith('/issues/comments/500'):
                row = json.loads(files[self.path])
                row['comment']['updated_at'] = '2026-11-09T08:00:02Z'
                self.path.write_text(json.dumps(row))
            return response
        with patch.object(f.http, 'request', change_witness):
            result, code = self.command('next', *apply)
        self.assertEqual((code, result['blockers'][0]['code']), (4, 'REPORT_OBSERVATION_INCOHERENT'))
        self.path.write_bytes(files[self.path])
        self.assertEqual(self.evidence(), (before, files, workers, effects, comments))

        # Withhold the receipt at the durable-write boundary. A fresh call must
        # refuse before handoff even if there is no intervening process crash.
        immutable = track.immutable
        def withdraw(path, row):
            immutable(path, row)
            if path == self.intent:
                self.assertEqual(f.c.memory.inspect(), before)
                self.path.rename(held)
        with patch.object(track, 'immutable', withdraw):
            result, code = self.command('next', *apply)
        self.assertEqual((code, result['blockers'][0]['code']), (4, 'REPORT_RECEIPT_MISSING'), result)
        original = self.intent.read_bytes()
        self.assertEqual(f.c.memory.inspect(), before)
        self.reopen()
        with self.assertRaisesRegex(ADPError, 'Restore the exact'):
            identity = next(i for i, o in f.c.track.originals.items() if o.issue.number == 1)
            f.c.track.audit_accepted(identity, transport=f.http, runtime=f.runtime)
        for verb, opts in (('next-preview', self.direct), ('next', apply), ('advance', advance)):
            self.refused(verb, *opts, reason='REPORT_RECEIPT_MISSING')
        held.rename(self.path)
        with patch.dict(f.all_comments[0], body=f.all_comments[0]['body'] + ' edited'):
            self.refused('next', *apply, reason='REPORT_COMMENT_UNVERIFIED')

        # Original consent also binds the current work, setup and exclusive owner.
        # A synchronized second clone of the same upstream has no claim on the
        # enrolled directory, even when both refs have identical commit IDs.
        gv(f.b, 'remote', 'add', 'forge', gv(f.a, 'remote', 'get-url', 'forge'))
        gv(f.b, 'fetch', '--no-tags', str(f.store), 'trunk')
        gv(f.b, 'merge', '--ff-only', 'FETCH_HEAD')
        self.assertEqual(gv(f.b, 'rev-parse', 'HEAD'), gv(f.a, 'rev-parse', 'HEAD'))
        with patch.object(f, 'a', f.b):
            self.refused('next', *apply)
        with invocation_lock(f.c.memory.control, memory=f.c.memory):
            self.refused('next', *apply)
        credential = f.c.memory.control / 'owner.json'
        credential.rename(credential.with_suffix('.held'))
        try:
            foreign = self.evidence()
            self.assertFalse(foreign[0]['local_owner'])
            self.assertEqual(self.command('next', *apply)[1], 4)
            self.assertEqual(self.evidence(), foreign)
        finally:
            credential.with_suffix('.held').rename(credential)
        inbox = f.c.memory.inbox / ('a' * 64 + '.json')
        inbox.write_text('{}')
        try:
            self.refused('next', *apply)
        finally:
            inbox.unlink()
        gv(f.a, 'branch', 'work/issue-2')
        self.refused('next', *apply)
        gv(f.a, 'branch', '-d', 'work/issue-2')
        issue = f.transport.api.responses[f.prefix + '/issues/2'].body
        with patch.dict(issue, body=issue['body'] + ' New obligation.'):
            self.refused('next', *apply)
        with patch.dict(issue, state='closed', state_reason='completed'):
            self.refused('next', *apply)
        blockers = f.transport.api.responses[f.prefix + '/issues/2/dependencies/blocked_by?per_page=100&page=1'].body
        blockers.append(f.transport.api.responses[f.prefix + '/issues/3'].body)
        try:
            self.refused('next', *apply)
        finally:
            blockers.pop()
        workspace = Path(p['result']['plan']['feature']['workspace'])
        def occupy(method, path, body, **kw):
            result = request(method, path, body, **kw)
            if path.endswith('/issues/comments/500'):
                workspace.mkdir()
            return result
        with patch.object(f.http, 'request', occupy):
            self.refused('next', *apply)
        self.assertTrue(workspace.is_dir())
        workspace.rmdir()
        permissions = f.transport.api.responses[f.prefix].body['permissions']
        with patch.dict(permissions, push=False):
            self.refused('next', *apply)
        with patch.object(f.http, 'credential_binding', 'f' * 64):
            self.refused('next', *apply)
        self.reopen()
        with patch.object(f.runtime, 'observe', side_effect=AssertionError('No predecessor requalification')):
            self.refused('advance', *self.outer, '--next-reviewed', p['approval'],
                '--reviewed', outer['approval'], '--authorize-execution')
        retained, code = self.command('advance', *advance)
        self.assertEqual((code, retained['status']), (4, 'NEXT_PROPOSED_RETAINED'), retained)
        self.assertEqual((retained['approval'], retained['setup_approval']), (p['approval'], p['setup_approval']))
        self.assertEqual(retained['controller']['next_step'], 'REVIEW_SUCCESSOR_SCOPE')
        self.assertEqual(self.evidence(), (before, {**files, self.intent: original}, workers, effects, comments))

        # A changed native ref after the single release cannot start a child.
        native = track.PersonalTrack.native_base
        def drift(c, **kw):
            sha = native(c, **kw)
            return sha if c.memory.observation()['local_owner'] else '0' * 40
        with patch.object(track.PersonalTrack, 'native_base', staticmethod(drift)):
            result, code = self.command('next', *apply)
        self.assertEqual((code, result['status']), (4, 'BLOCKED'), result)
        released = f.c.memory.inspect()
        self.assertIsNone(released['state']['owner'])
        self.assertFalse(self.child.exists())
        self.reopen()
        with patch.object(track.PersonalTrack, 'native_base', wraps=native) as bases:
            self.ok('next', *apply, status='NEXT_ENROLLED_SCOPE_REVIEW_REQUIRED')
        self.assertEqual(bases.call_count, 1)  # Already released. One fresh ref check covers attachment.
        child = load_state(self.child).memory().inspect()
        self.assertTrue(child['local_owner'])
        self.assertEqual(child['state']['generation'], 1)
        self.assertFalse(child['tasks'])
        self.assertIsNone(child['state']['execution'].get('personal_grant'))
        self.assertEqual(released['state']['progress_guard'], before['state']['progress_guard'])
        self.assertEqual(released['tasks'], before['tasks'])
        with patch.object(track.PersonalTrack, 'current', side_effect=AssertionError('No attached replanning')):
            self.ok('next-preview', *self.direct, status='NEXT_ALREADY_ENROLLED')
            self.ok('next', *apply, status='NEXT_ALREADY_ENROLLED')
            self.ok('advance', *advance, status='NEXT_ALREADY_ENROLLED')
        self.assertEqual(load_state(self.child).memory().inspect(), child)
        self.assertEqual(f.c.memory.inspect(), released)
        self.assertEqual(self.intent.read_bytes(), original)
        self.assertEqual(self.path.read_bytes(), files[self.path])
        self.assertEqual(len(f.c.track.links()), 2)
        self.assertEqual((len(f.requests), f.http.effects, f.all_comments), (workers, effects, comments))
        self.assertEqual(len(comments), 1)


class RecoverableNextTests(Handoff, unittest.TestCase):
    pass


class LegacyNextTests(Handoff, unittest.TestCase):
    fixture_type = LegacyTrack

    def accepted(self):
        f = self.f
        f.create_pr()
        self.assertEqual(f.execute_product('CI')['status'], 'NOT_REQUIRED')
        self.assertEqual(f.execute_product('REVIEW')['status'], 'PRODUCT_REVIEWED')
        f.all_pulls[0]['draft'] = False
        f.merge_product(f.product.proposed('MERGE', method='merge', delegate=True))
        preview = f.c.track.completion_preview(f.product)
        receipt = f.c.track.complete(f.product, reviewed=preview['approval'], authorized=True, confirm_acceptance=True)
        f.transport.api.responses[f.prefix + '/branches/trunk'].body['commit'] = {'sha': receipt['merge']}
        self.reopen()
