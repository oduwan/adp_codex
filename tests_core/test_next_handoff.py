"""Public NEXT must still have proof and an eligible child when it releases M1."""
from copy import deepcopy
from dataclasses import replace
import json
from pathlib import Path
import unittest
from unittest.mock import patch

from adp.cli import parser
from adp.discovery_github import Response
from adp.discovery_schema import digest
from adp.memory import Memory
from adp.errors import ADPError
from adp.execution_memory import invocation_lock
from adp.personal_cli import run
from adp.personal_enrollment import apply_personal
from adp.personal_product_review import ProductCoordinator
from adp.personal_storage import load_state
import adp.personal_track as track
from adp.schema import encode
from adp.storage import atomic
from test_config import snapshot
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
        paths.extend((f.personal.state / 'workers').glob('*.json'))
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
        return result

    def settled_parent(self):
        self.accepted()
        f = self.f
        self.path = f.personal.state / 'report.json'
        self.intent = f.personal.state / 'next-intent.json'
        self.child = f.c.track.next_directory(2)
        f.synchronize(f.all_pulls[0]['merge_commit_sha'])
        report = self.ok('report-preview', status='REPORT_PROPOSED')
        request = f.http.request
        def capture(method, path, body, **kwargs):
            if method == 'POST' and path == f.prefix + '/issues/1/comments':
                self.pending = f.c.path.read_bytes()
            return request(method, path, body, **kwargs)
        with patch.object(f.http, 'request', capture):
            self.ok('report', '--reviewed', report['approval'], '--authorize-report', *self.effect, status='REPORTED')
        self.assertIsNotNone(json.loads(self.pending)['coordination'])
        self.reopen()
        self.assertEqual((len(f.requests), len(f.all_comments)), (5, 1))
        self.target = f.prefix + '/issues/comments/' + str(f.all_comments[0]['id'])

    def finish_original(self, apply, before, original):
        parent, files, workers, effects, comments = before
        saved = json.loads(original)
        self.assertEqual(saved['view']['parent_checkpoint'], parent['checkpoint'])
        self.assertEqual(self.evidence(), (parent, {**files, self.intent: original}, workers, effects, comments))
        self.assertFalse(self.child.exists())
        self.finish_attachment(apply, before, original)

    def finish_attachment(self, apply, before, original):
        f = self.f
        parent, files = before[:2]
        saved = json.loads(original)
        self.reopen()
        self.ok('next', *apply, status='NEXT_ENROLLED_SCOPE_REVIEW_REQUIRED')
        child = load_state(self.child)
        self.assertEqual(child.admission_plan, saved['view']['plan'])
        self.assertEqual((child.intent['phase'], child.intent['approval']), ('ENROLLED', saved['setup']))
        self.assertEqual((child.state / track.LINK).read_bytes(), encode(self.expected_link(saved)))
        state = child.memory().inspect()
        self.assertTrue(state['local_owner'])
        self.assertEqual(state['state']['generation'], 1)
        self.assertFalse(state['tasks'])
        self.assertIsNone(state['state']['execution'].get('personal_grant'))
        released = self.evidence()
        self.assertEqual(released[0]['state'], {**parent['state'], 'owner': None,
            'revision': parent['state']['revision'] + 1})
        self.assertEqual(released[0]['tasks'], parent['tasks'])
        self.assertEqual(released[2:], before[2:])
        for path, content in files.items():
            self.assertEqual(released[1][path], content)
        self.assertEqual(self.intent.read_bytes(), original)
        self.assertEqual(len(f.c.track.links()), 2)
        self.assertEqual(len(list((f.c.track.root / 'admissions').glob('*.json'))), 2)
        self.reopen()
        calls = len(f.transport.calls)
        with patch.object(track.PersonalTrack, 'current', side_effect=AssertionError('No attached replanning')):
            readback = self.ok('next', *apply, status='NEXT_ALREADY_ENROLLED')
        self.assertEqual(len(f.transport.calls), calls)
        self.assertEqual(readback['controller']['next_step'], 'RECONNECT_ORIGINAL_SUCCESSOR')
        self.assertEqual(child.memory().inspect(), state)
        self.assertEqual(self.evidence(), released)

    def approved_transfer(self, *, composed):
        p = self.ok('next-preview', *self.direct, status='NEXT_PROPOSED')
        self.plan = p['result']['plan']
        self.assertEqual(Path(self.plan['effects']['directory']), self.child)
        self.marker = Path(self.plan['effects']['marker'])
        apply = (*self.direct, '--reviewed', p['approval'], '--setup-approved', p['setup_approval'],
            '--authorize-memory-write')
        if not composed:
            return apply, ('next', *apply)
        approved = (*self.outer, '--next-reviewed', p['approval'], '--setup-approved', p['setup_approval'])
        outer = self.ok('advance-preview', *approved, status='ADVANCE_PROPOSED')
        return apply, ('advance', *approved, '--reviewed', outer['approval'], '--authorize-execution')

    def test_direct_occupied_private_directory_preserves_parent(self):
        self.private_conflict(composed=False, conflict='directory')

    def test_direct_conflicting_marker_preserves_parent(self):
        self.private_conflict(composed=False, conflict='marker')

    def test_composed_occupied_private_directory_preserves_parent(self):
        self.private_conflict(composed=True, conflict='directory')

    def test_composed_conflicting_marker_preserves_parent(self):
        self.private_conflict(composed=True, conflict='marker')

    def test_direct_prepared_link_parent_file_preserves_parent(self):
        self.private_conflict(composed=False, conflict='file')

    def test_composed_prepared_link_parent_file_preserves_parent(self):
        self.private_conflict(composed=True, conflict='file')

    def test_direct_unprotected_prepared_link_directory_preserves_parent(self):
        self.private_conflict(composed=False, conflict='mode')

    def test_composed_unprotected_prepared_link_directory_preserves_parent(self):
        self.private_conflict(composed=True, conflict='mode')

    def test_direct_unusable_marker_lock_preserves_parent(self):
        self.private_conflict(composed=False, conflict='lock')

    def test_composed_unusable_marker_lock_preserves_parent(self):
        self.private_conflict(composed=True, conflict='lock')

    def test_direct_unwritable_windows_parent_preserves_owner(self):
        self.private_conflict(composed=False, conflict='parent')

    def test_composed_unwritable_windows_parent_preserves_owner(self):
        self.private_conflict(composed=True, conflict='parent')

    def test_direct_prepared_store_file_preserves_parent(self):
        self.private_conflict(composed=False, conflict='store')

    def test_composed_prepared_store_file_preserves_parent(self):
        self.private_conflict(composed=True, conflict='store')

    def test_direct_prepared_control_file_preserves_parent(self):
        self.private_conflict(composed=False, conflict='control')

    def test_composed_prepared_control_file_preserves_parent(self):
        self.private_conflict(composed=True, conflict='control')

    def test_direct_prepared_inbox_file_preserves_parent(self):
        self.private_conflict(composed=False, conflict='inbox')

    def test_composed_prepared_inbox_file_preserves_parent(self):
        self.private_conflict(composed=True, conflict='inbox')

    def test_direct_prepared_control_lock_directory_preserves_parent(self):
        self.private_conflict(composed=False, conflict='control-lock')

    def test_composed_prepared_control_lock_directory_preserves_parent(self):
        self.private_conflict(composed=True, conflict='control-lock')

    def test_direct_uncommitted_claim_needs_writable_control(self):
        self.private_conflict(composed=False, conflict='claim control')

    def test_composed_uncommitted_claim_needs_writable_control(self):
        self.private_conflict(composed=True, conflict='claim control')

    def test_direct_uncommitted_claim_needs_writable_lock(self):
        self.private_conflict(composed=False, conflict='claim lock')

    def test_composed_uncommitted_claim_needs_writable_lock(self):
        self.private_conflict(composed=True, conflict='claim lock')

    def expected_link(self, record):
        view = record['view']
        return {'schema_version': 1, 'root': str(self.f.c.track.root), 'index': view['index'],
            'identity': view['original']['identity'], 'directory': str(self.child), 'setup': record['setup'],
            'snapshot': digest(view['snapshot']), 'parent': view['parent']}

    def interrupt_setup(self, record, private, *, at_claim):
        """Stop the original setup immediately before its local link or first claim checkpoint."""
        f = self.f
        view = record['view']
        expected = self.expected_link(record)
        write = track.immutable
        def interrupt(path, row):
            if path == private / track.LINK:
                self.assertEqual(row, expected)
                raise InterruptedError('before original local link')
            return write(path, row)
        def stop_claim(memory, *args, **kwargs):
            self.assertEqual(memory.directory, self.child)
            self.assertTrue((memory.control / 'owner.json').is_file())
            self.assertFalse((memory.control / 'pending.json').exists())
            raise InterruptedError('before first claim')
        hook = (patch.object(Memory, '_checkpoint', stop_claim) if at_claim
                else patch.object(track, 'immutable', interrupt))
        stage = 'before first claim' if at_claim else 'before original local link'
        with hook, self.assertRaisesRegex(InterruptedError, stage):
            apply_personal(view['plan'], view['original'], view['governance'], approved=record['setup'],
                authorized=True, transport=f.transport, clock=lambda: f.now, _track_link=expected, _next_record=record)
        child = load_state(self.child)
        self.assertEqual((child.intent['phase'], child.intent['approval']), ('PREPARED', record['setup']))
        self.assertEqual(child.admission_plan, self.plan)
        self.assertEqual(self.child.stat().st_mode & 0o777, 0o700)
        self.assertEqual(self.marker.read_bytes(), encode({'schema_version': 1,
            'directory': str(self.child), 'approval': record['setup']}))
        if not at_claim:
            self.assertFalse(private.exists())
            return
        self.assertEqual((private / track.LINK).read_bytes(), encode(expected))
        observed = child.memory().inspect()
        state = observed['state']
        self.assertEqual((observed['health'], observed['local_owner'], state['revision'], state['generation'],
                          state['owner']), ('SYNCED', False, 1, 0, None))
        return observed

    def private_conflict(self, *, composed, conflict):
        """A conflict during REPORT must preserve the owner and consent through cold manual retry."""
        self.settled_parent()
        f = self.f
        apply, command = self.approved_transfer(composed=composed)
        self.reopen()
        before = self.evidence()
        self.assertTrue(before[0]['local_owner'])
        self.assertFalse(self.intent.exists())
        self.assertEqual(len(f.c.track.links()), 1)
        self.assertEqual(len(list((f.c.track.root / 'admissions').glob('*.json'))), 1)
        effects = self.plan['effects']
        private = Path(effects['private'])
        windows = self.child.parent
        canonical = conflict in ('store', 'control', 'inbox', 'control-lock')
        at_claim = conflict in ('claim control', 'claim lock')
        if at_claim:
            control = Path(effects['control'])
            location, mode = (control, 0o700) if conflict == 'claim control' else (control / 'lock', 0o600)
        if canonical:
            location = Path(effects['control' if conflict == 'control-lock' else conflict])
        lock = self.marker.parent / 'lock'
        inactive = lock.with_name('saved-lock')
        sentinel = self.child / 'unrelated'
        request = f.http.request
        seen = []
        def destinations():
            return snapshot(self.child), snapshot(self.marker.parent)

        def occupy(method, path, body, **kwargs):
            response = request(method, path, body, **kwargs)
            if method == 'GET' and path == self.target and self.intent.exists():
                claim_state = None
                self.assertEqual((response.status, json.loads(response.body)), (200, f.all_comments[0]))
                raw = self.intent.read_bytes()
                saved = json.loads(raw)
                self.assertEqual(saved['view']['parent_checkpoint'], before[0]['checkpoint'])
                self.assertEqual(saved['view']['plan'], self.plan)
                self.assertEqual((saved['approval'], saved['setup']),
                    (apply[apply.index('--reviewed') + 1], apply[apply.index('--setup-approved') + 1]))
                self.assertFalse(self.child.exists() or self.marker.exists())
                self.assertFalse(Path(self.plan['feature']['workspace']).exists())
                retained = (before[0], {**before[1], self.intent: raw}, *before[2:])
                self.assertEqual(self.evidence(), retained)
                if conflict == 'parent':
                    windows.mkdir(mode=0o700, exist_ok=True)
                    self.addCleanup(windows.chmod, 0o700)
                    windows.chmod(0o500)
                elif conflict == 'marker':
                    # A real protected marker with another directory and approval.
                    content = Path(f.personal.plan['effects']['marker']).read_bytes()
                    self.assertNotEqual(json.loads(content)['directory'], str(self.child))
                    self.assertNotEqual(json.loads(content)['approval'], saved['setup'])
                    atomic(self.marker, content, replace=False)
                    self.assertEqual(self.marker.read_bytes(), content)
                    self.assertEqual(self.marker.stat().st_mode & 0o777, 0o600)
                elif conflict == 'directory':
                    self.child.mkdir(mode=0o700, parents=True)
                    atomic(sentinel, b'occupied', replace=False)
                    self.assertEqual(sentinel.read_bytes(), b'occupied')
                    self.assertEqual(sentinel.stat().st_mode & 0o777, 0o600)
                elif conflict == 'lock':
                    self.assertTrue(lock.is_file())
                    self.assertEqual(lock.parent.stat().st_mode & 0o777, 0o700)
                    lock.rename(inactive)
                    lock.mkdir(mode=0o700)
                elif conflict == 'read-only lock':
                    self.assertEqual(lock.stat().st_mode & 0o7777, 0o600)
                    lock.chmod(0o400)
                else:
                    claim_state = self.interrupt_setup(saved, private, at_claim=at_claim)
                    if at_claim:
                        self.assertEqual(location.stat().st_mode & 0o777, mode)
                        self.addCleanup(location.chmod, mode)
                        location.chmod(mode & ~0o200)
                    elif canonical:
                        self.assertFalse(location.exists())
                        if conflict == 'control-lock':
                            location.mkdir(mode=0o700)
                            (location / 'lock').mkdir(mode=0o700)
                        else:
                            atomic(location, b'occupied', replace=False)
                            self.assertEqual(location.stat().st_mode & 0o777, 0o600)
                    elif conflict == 'file':
                        atomic(private, b'occupied', replace=False)
                        self.assertEqual(private.read_bytes(), b'occupied')
                    else:
                        self.assertEqual(conflict, 'mode')
                        private.mkdir(mode=0o700)
                        private.chmod(0o755)
                        self.assertEqual(private.stat().st_mode & 0o777, 0o755)
                self.assertEqual(self.evidence(), retained)
                seen.append((raw, retained, len(f.transport.calls), destinations(), claim_state))
            return response

        def check_blocked(result, code):
            self.assertEqual((code, result['status']), (4, 'BLOCKED'), result)
            self.assertEqual(handoff.call_count, 0)
            self.assertEqual(self.evidence(), retained)
            self.assertEqual(destinations(), occupied)
            if at_claim:
                # The durable credential has no corresponding committed owner yet.
                self.assertEqual(result['blockers'][0]['code'], 'LOCAL_PERMISSION_REFUSED')
                self.assertEqual(location.stat().st_mode & 0o777, mode & ~0o200)
                self.assertEqual(load_state(self.child).memory().inspect(), claim_state)
            elif conflict == 'parent':
                self.assertEqual(result['blockers'][0]['code'], 'LOCAL_PERMISSION_REFUSED')
                self.assertEqual(windows.stat().st_mode & 0o777, 0o500)
                self.assertFalse(self.child.exists() or self.marker.exists())
            elif conflict in ('marker', 'lock', 'read-only lock'):
                self.assertFalse(self.child.exists())
            elif conflict == 'directory':
                self.assertEqual(list(self.child.iterdir()), [sentinel])
                self.assertFalse(self.marker.exists())
            else:
                self.assertFalse((private / track.LINK).exists())
                self.assertEqual(self.child.stat().st_mode & 0o777, 0o700)
                if canonical:
                    self.assertFalse(private.exists())
                    if conflict == 'control-lock':
                        self.assertEqual(list((location / 'lock').iterdir()), [])
                    else:
                        self.assertEqual(result['blockers'][0]['subreason'], 'UNSAFE_PERMISSIONS')
                        self.assertEqual(location.read_bytes(), b'occupied')

        with patch.object(Memory, 'handoff', autospec=True, side_effect=Memory.handoff) as handoff:
            with patch.object(f.http, 'request', occupy):
                result, code = self.command(*command)
            self.assertEqual(len(seen), 1)
            original, retained, offset, occupied, claim_state = seen[0]
            detail = f.prefix + '/issues/2'
            self.assertEqual(f.transport.calls[offset:], [detail,
                detail + '/dependencies/blocked_by?per_page=100&page=1', f.prefix + '/branches/trunk'])
            check_blocked(result, code)
            self.reopen()
            check_blocked(*self.command('next', *apply))
            if at_claim:
                credential = (control / 'owner.json').read_bytes()
                location.chmod(mode)
            elif conflict == 'parent':
                windows.chmod(0o700)
            elif conflict == 'control-lock':
                (location / 'lock').rmdir()
                location.rmdir()
            elif canonical:
                location.unlink()
            elif conflict == 'marker':
                self.marker.unlink()
            elif conflict == 'directory':
                sentinel.unlink()
                self.child.rmdir()
            elif conflict == 'lock':
                lock.rmdir()
                inactive.rename(lock)
            elif conflict == 'read-only lock':
                lock.chmod(0o600)
            elif conflict == 'file':
                private.unlink()  # A missing link directory can be created.
            else:
                private.chmod(0o700)  # A protected directory can be reused.
            saved = json.loads(original)
            if composed:
                self.reopen()
                proposal, code = self.command(*command)
                self.assertEqual((code, proposal['status']), (4, 'NEXT_PROPOSED_RETAINED'))
                self.assertEqual((proposal['approval'], proposal['setup_approval']), (saved['approval'], saved['setup']))
                self.assertEqual(handoff.call_count, 0)
                self.assertEqual(self.evidence(), retained)
            if at_claim or canonical or conflict in ('file', 'mode'):
                prepared = load_state(self.child).intent
                marker = self.marker.read_bytes()
                self.finish_attachment(apply, before, original)
                self.assertEqual(load_state(self.child).intent, {**prepared, 'phase': 'ENROLLED'})
                self.assertEqual((private / track.LINK).read_bytes(), encode(self.expected_link(saved)))
                self.assertEqual(self.marker.read_bytes(), marker)
                if at_claim:
                    self.assertEqual((control / 'owner.json').read_bytes(), credential)
            else:
                self.finish_original(apply, before, original)
            self.assertEqual(handoff.call_count, 1)

    def stage_enrolled(self, apply, command, before, change, *, standalone=False, prepared=False):
        """Stage local enrollment during the real REPORT response, before shared attachment."""
        f = self.f
        request = f.http.request
        seen = []

        def enroll(method, path, body, **kwargs):
            response = request(method, path, body, **kwargs)
            if method == 'GET' and path == self.target and self.intent.exists():
                self.assertEqual((response.status, json.loads(response.body)), (200, f.all_comments[0]))
                raw = self.intent.read_bytes()
                record = json.loads(raw)
                view = record['view']
                self.assertEqual((record['approval'], record['setup']),
                    (apply[apply.index('--reviewed') + 1], apply[apply.index('--setup-approved') + 1]))
                self.assertEqual((view['parent_checkpoint'], view['plan']), (before[0]['checkpoint'], self.plan))
                self.assertTrue(before[0]['local_owner'])
                self.assertEqual(f.c.memory.inspect(), before[0])
                self.assertFalse(self.child.exists() or self.marker.exists())
                expected = self.expected_link(record)
                def setup():
                    return apply_personal(view['plan'], view['original'], view['governance'],
                        approved=record['setup'], authorized=True, transport=f.transport, clock=lambda: f.now,
                        _track_link=None if standalone else expected, _next_record=None if standalone else record)

                if prepared:
                    claim = Memory.claim
                    def interrupt(memory, *args, **kwargs):
                        self.assertEqual(memory.directory, self.child)
                        claim(memory, *args, **kwargs)
                        raise InterruptedError('after original child claim')
                    with patch.object(Memory, 'claim', interrupt), self.assertRaisesRegex(
                            InterruptedError, 'after original child claim'):
                        setup()
                    child = load_state(self.child)
                else:
                    child = setup()
                self.assertEqual(child.admission_plan, view['plan'])
                self.assertEqual(child.intent['phase'], 'PREPARED' if prepared else 'ENROLLED')
                link = child.state / track.LINK
                if standalone:
                    self.assertFalse(link.exists())
                else:
                    self.assertEqual(link.read_bytes(), encode(expected))
                initial = self.assert_unstarted(child)
                self.assertEqual(self.shared_counts(), (1, 1))
                change(child)
                self.staged_marker = self.marker.read_bytes()
                self.assertEqual(self.evidence(), (before[0], {**before[1], self.intent: raw}, *before[2:]))
                seen.append((raw, child, initial, child.memory().inspect(), snapshot(self.child), len(f.transport.calls)))
            return response

        with patch.object(f.http, 'request', enroll):
            answer = self.command(*command)
        self.assertEqual(len(seen), 1)
        raw, child, initial, current, files, offset = seen[0]
        detail = f.prefix + '/issues/2'
        self.assertEqual(f.transport.calls[offset:], [detail,
            detail + '/dependencies/blocked_by?per_page=100&page=1', f.prefix + '/branches/trunk'])
        return answer, raw, child, initial, current, files

    def shared_counts(self):
        return tuple(len(list((self.f.c.track.root / folder).glob('*.json'))) for folder in ('admissions', 'links'))

    def assert_unstarted(self, child):
        state = child.memory().inspect()
        self.assertEqual((state['health'], state['local_owner'], state['state']['revision'],
                          state['state']['generation']), ('SYNCED', True, 2, 1))
        self.assertFalse(state['tasks'])
        self.assertIsNone(state['state']['execution'].get('personal_grant'))
        self.assertFalse((child.state / 'run.json').exists())
        return state

    def test_direct_vacant_successor_cannot_release_parent(self):
        self.incomplete_owner('released', composed=False)

    def test_composed_vacant_successor_cannot_release_parent(self):
        self.incomplete_owner('released', composed=True)

    def test_direct_missing_child_proof_preserves_original_transfer(self):
        self.incomplete_owner('withheld', composed=False)

    def test_composed_missing_child_proof_preserves_original_transfer(self):
        self.incomplete_owner('withheld', composed=True)

    def test_direct_prepared_release_cannot_vacate_parent(self):
        self.incomplete_owner('released', composed=False, prepared=True)

    def test_composed_prepared_release_cannot_vacate_parent(self):
        self.incomplete_owner('released', composed=True, prepared=True)

    def test_direct_prepared_task_cannot_vacate_parent(self):
        self.incomplete_owner('started', composed=False, prepared=True)

    def test_composed_prepared_task_cannot_vacate_parent(self):
        self.incomplete_owner('started', composed=True, prepared=True)

    def incomplete_owner(self, fault, *, composed, prepared=False):
        """A child with M1 history must still have its unstarted first claim before parent release."""
        self.settled_parent()
        apply, command = self.approved_transfer(composed=composed)
        self.reopen()
        before = self.evidence()
        held = self.f.base / 'withheld'

        def change(child):
            memory = child.memory()
            if fault == 'released':
                memory.handoff()
            elif fault == 'withheld':
                (memory.control / 'owner.json').rename(held)
            else:
                memory.add_task('early', self.plan['checkout']['head'])

        with patch.object(Memory, 'handoff', autospec=True, side_effect=Memory.handoff) as handoff:
            answer, raw, child, initial, state, files = self.stage_enrolled(
                apply, command, before, change, prepared=prepared)
            self.assertEqual(state['health'], 'SYNCED')
            self.assertEqual(state['local_owner'], fault == 'started')
            self.assertEqual(state['state']['owner'] is None, fault == 'released')
            self.assertEqual(state['state']['revision'], 2 if fault == 'withheld' else 3)
            self.assertEqual(bool(state['tasks']), fault == 'started')
            marker = self.staged_marker
            self.assertFalse((child.state / 'run.json').exists())
            self.assertTrue(child.memory().control.stat().st_mode & 0o200)
            self.assertTrue((child.memory().control / 'lock').stat().st_mode & 0o200)
            # The first refusal follows the final REPORT read. Once the conflict
            # is local, neither manual command nor foreground advance needs discovery.
            retries = [('next-preview', *self.direct), ('next', *apply)]
            if composed:
                retries.append(command)
            for retry in [None, *retries]:
                if retry:
                    self.reopen()
                    calls = len(self.f.transport.calls)
                    with patch.object(self.f.http, 'request', wraps=self.f.http.request) as publication:
                        answer = self.command(*retry)
                    publication.assert_not_called()
                    self.assertEqual(len(self.f.transport.calls), calls)
                result, code = answer
                self.assertEqual((code, result['status']), (4, 'BLOCKED'), result)
                self.assertIsNone(result.get('approval'))
                self.assertIsNone(result.get('setup_approval'))
                self.assertFalse(result['controller']['proposal'])
                self.assertEqual(result['controller']['next_step'], 'RESOLVE_BLOCKER')
                self.assertEqual([call.args[0].directory for call in handoff.call_args_list],
                                 [self.child] if fault == 'released' else [])
                self.assertEqual(self.evidence(), (before[0], {**before[1], self.intent: raw}, *before[2:]))
                self.assertEqual((self.shared_counts(), self.marker.read_bytes()), ((1, 1), marker))
                self.assertEqual((child.memory().inspect(), snapshot(self.child)), (state, files))
            if fault == 'withheld':
                held.rename(child.memory().control / 'owner.json')
                self.assertEqual(child.memory().inspect(), initial)
                self.finish_attachment(apply, before, raw)
                self.assertEqual([call.args[0].directory for call in handoff.call_args_list],
                                 [self.f.c.memory.directory])
                self.assertEqual((child.memory().inspect(), self.marker.read_bytes()), (initial, marker))

    def test_retained_private_proof_at_release_and_attachment(self):
        """Losing the marker during M1 inspection or link protection during policy must stop the next write."""
        import adp.personal_enrollment as enrollment
        import adp.personal_track_preparation as preparation
        self.settled_parent()
        apply, command = self.approved_transfer(composed=False)
        self.reopen()
        before = self.evidence()
        load, policy = enrollment.load_with_observation, preparation.unsigned_policy
        missing = self.f.base / 'withdrawn-marker'
        observed, unprotected = [], []

        def withdraw(directory):
            child, state = load(directory)
            self.assertEqual(directory, self.child)
            self.assertTrue(state['local_owner'])
            self.marker.rename(missing)
            observed.append(state)
            return child, state

        def expose(c):
            result = policy(c)
            if c.personal.directory == self.child:
                self.assertIsNone(self.f.c.memory.inspect()['state']['owner'])
                c.personal.state.chmod(0o755)
                unprotected.append(snapshot(self.child))
            return result

        with patch.object(Memory, 'handoff', autospec=True, side_effect=Memory.handoff) as handoff:
            with patch.object(enrollment, 'load_with_observation', withdraw):
                answer, raw, child, initial, _, files = self.stage_enrolled(apply, command, before, lambda c: None)
            self.assertEqual(observed, [initial])
            self.assertEqual((answer[1], answer[0]['status'], handoff.call_count), (4, 'BLOCKED', 0))
            self.assertFalse(self.marker.exists())
            self.assertEqual((missing.read_bytes(), snapshot(self.child)), (self.staged_marker, files))
            self.assertEqual(self.evidence(), (before[0], {**before[1], self.intent: raw}, *before[2:]))
            missing.rename(self.marker)
            self.reopen()
            with patch.object(preparation, 'unsigned_policy', expose):
                result, code = self.command(*command)
            self.assertEqual(unprotected, [snapshot(self.child)])
            self.assertEqual((code, result['status'], handoff.call_count), (4, 'BLOCKED', 1))
            self.assertEqual((self.shared_counts(), child.state.stat().st_mode & 0o777), ((1, 1), 0o755))
            self.assertEqual(child.memory().inspect(), initial)
            child.state.chmod(0o700)
            self.finish_attachment(apply, before, raw)
            self.assertEqual(handoff.call_count, 1)

    def blocked_locally(self, apply):
        """Cold readers must withhold both approvals without planning or touching either task."""
        f = self.f
        before = self.evidence(), snapshot(self.child), len(f.transport.calls)
        with patch.object(f.http, 'request', side_effect=AssertionError('No publication read')), \
                patch.object(track.PersonalTrack, 'current', side_effect=AssertionError('No replanning')):
            for command in (self.command, super().command):
                for args in (('next-preview', *self.direct), ('next', *apply)):
                    result, code = command(*args)
                    self.assertEqual((code, result['status'], result['controller']['proposal']), (4, 'BLOCKED', False), result)
                    self.assertIsNone(result.get('approval'))
                    self.assertIsNone(result.get('setup_approval'))
                    self.assertEqual((self.evidence(), snapshot(self.child), len(f.transport.calls)), before)

    def test_direct_retained_original_before_and_after_release(self):
        self.retained_original(composed=False)

    def test_composed_retained_original_before_and_after_release(self):
        self.retained_original(composed=True)

    def retained_original(self, *, composed):
        """A disputed saved original cannot release the parent or start a child after a real release."""
        self.settled_parent()
        f = self.f
        apply, command = self.approved_transfer(composed=composed)
        self.reopen()
        before = self.evidence()
        write = track.immutable

        def stop(path, row):
            write(path, row)
            if path == self.intent:
                raise InterruptedError('after original consent')

        with patch.object(Memory, 'handoff', autospec=True, side_effect=Memory.handoff) as release, \
                patch.object(Memory, 'claim', autospec=True, side_effect=Memory.claim) as claim:
            with patch.object(track, 'immutable', stop):
                result, code = self.command(*command)
            self.assertEqual((code, result['status']), (4, 'BLOCKED'))
            raw = self.intent.read_bytes()
            record = json.loads(raw)
            view = record['view']
            self.assertEqual((record['approval'], record['setup']),
                (apply[apply.index('--reviewed') + 1], apply[apply.index('--setup-approved') + 1]))
            self.assertEqual((view['parent_checkpoint'], view['plan']), (before[0]['checkpoint'], self.plan))
            self.assertEqual(self.plan['original_digest'], digest(view['original']))
            # This omission changes the link digest but survives generic decoding.
            incomplete = deepcopy(record)
            saved = incomplete['view']['snapshot']
            selected, = (i for i in saved['issues'] if i['number'] == self.plan['issue'])
            self.assertIs(selected.pop('labels_observed'), True)
            self.assertEqual(track.data(track.typed(track.Snapshot, saved)), view['snapshot'])
            self.assertNotEqual(digest(saved), digest(view['snapshot']))
            view['plan']['original_digest'] = digest('different')
            self.assertEqual(track.approval(view['plan']), record['setup'])
            self.assertEqual(self.evidence(), (before[0], {**before[1], self.intent: raw}, *before[2:]))

            for releases in (0, 1):
                for changed in (encode(record), encode(incomplete)):
                    self.intent.write_bytes(changed)
                    self.reopen()
                    frozen = self.evidence(), snapshot(f.c.track.root)
                    self.assertEqual(frozen[0][0]['local_owner'], not releases)
                    self.blocked_locally(apply)
                    if composed:
                        result, code = self.command(*command)
                        self.assertEqual((code, result['status']), (4, 'BLOCKED'))
                        self.assertFalse(result.get('approval') or result.get('setup_approval'))
                    self.assertEqual((self.evidence(), snapshot(f.c.track.root)), frozen)
                    self.assertEqual(self.intent.read_bytes(), changed)
                    self.assertEqual((self.shared_counts(), release.call_count, claim.call_count), ((1, 1), releases, 0))
                    self.assertFalse(self.child.exists() or self.marker.exists())
                    self.intent.write_bytes(raw)
                if not releases:
                    if composed:
                        result, code = self.command(*command)
                        self.assertEqual((code, result['status']), (4, 'NEXT_PROPOSED_RETAINED'))
                        self.assertEqual((result['approval'], result['setup_approval']), (record['approval'], record['setup']))
                        release.assert_not_called()
                    with patch.object(track, 'apply_personal', side_effect=InterruptedError('before setup')) as setup:
                        result, code = self.command('next', *apply)
                    self.assertEqual((code, result['status']), (4, 'BLOCKED'))
                    setup.assert_called_once()
                    self.assertIsNone(f.c.memory.inspect()['state']['owner'])
                    self.assertFalse(self.child.exists() or self.marker.exists())
            self.finish_attachment(apply, before, raw)
            # Inverse drift of the observation alone must stop cold parent
            # readback, even though its decoded digest still matches the link.
            path = f.c.track.root / 'observations' / (digest(view['snapshot']) + '.json')
            attached = path.read_bytes()
            self.assertEqual(json.loads(attached), view['snapshot'])
            path.write_bytes(encode(saved))
            self.blocked_locally(apply)
            self.assertEqual(path.read_bytes(), encode(saved))
            path.write_bytes(attached)
            restored = self.evidence(), snapshot(f.c.track.root), len(f.transport.calls)
            self.ok('next', *apply, status='NEXT_ALREADY_ENROLLED')
            self.assertEqual((self.evidence(), snapshot(f.c.track.root), len(f.transport.calls)), restored)
            self.assertEqual((release.call_count, claim.call_count), (1, 1))

    def test_direct_release_qualifies_shared_destinations_and_parent_marker(self):
        self.release_evidence(composed=False)

    def test_composed_release_qualifies_shared_destinations_and_parent_marker(self):
        self.release_evidence(composed=True)

    def release_evidence(self, *, composed):
        """A last-read conflict must preserve the exact owner, even with no child directory."""
        from adp.discovery_schema import typed
        from adp.discovery_types import Snapshot
        from adp.ticket_types import OriginalTicket
        self.settled_parent()
        apply, command = self.approved_transfer(composed=composed)
        self.reopen()
        f = self.f
        root = f.c.track.root
        marker = Path(f.personal.plan['effects']['marker'])
        original = marker.read_bytes()
        before = self.evidence()
        request = f.http.request
        intent = None

        def inject(method, path, body, **kwargs):
            nonlocal intent
            response = request(method, path, body, **kwargs)
            if method == 'GET' and path == self.target and self.intent.exists():
                self.assertEqual((response.status, json.loads(response.body)), (200, f.all_comments[0]))
                self.assertEqual(f.c.memory.inspect(), before[0])
                self.assertTrue(before[0]['local_owner'])
                self.assertFalse(self.child.exists() or self.marker.exists())
                raw = self.intent.read_bytes()
                if intent is None:
                    intent = raw
                self.assertEqual(raw, intent)
                record = json.loads(raw)
                view = record['view']
                self.assertEqual((record['approval'], record['setup']),
                    (apply[apply.index('--reviewed') + 1], apply[apply.index('--setup-approved') + 1]))
                self.assertEqual((view['parent_checkpoint'], view['plan']), (before[0]['checkpoint'], self.plan))
                link = self.expected_link(record)
                if conflict in ('admission', 'orphan'):
                    if conflict == 'admission':
                        track.content(root / 'observations', view['snapshot'])
                        child = apply_personal(self.plan, view['original'], view['governance'], approved=record['setup'],
                            authorized=True, transport=f.transport, clock=lambda: f.now, _track_link=link, _next_record=record)
                        self.assertEqual(child.intent['phase'], 'ENROLLED')
                        self.assertEqual((child.state / track.LINK).read_bytes(), encode(link))
                        self.assert_unstarted(child)
                    target = root / 'admissions' / (digest(link['identity']) + '.json')
                    track.immutable(target, f.c.track.admission())
                elif conflict == 'snapshot':
                    target = root / 'observations' / (link['snapshot'] + '.json')
                    track.immutable(target, json.loads((root / 'observations' / (f.c.track.link['snapshot'] + '.json')).read_bytes()))
                    self.assertNotEqual(digest(json.loads(target.read_bytes())), link['snapshot'])
                elif conflict == 'ticket':
                    seed = typed(Snapshot, view['snapshot'])
                    issue, = [i for i in seed.issues if i.number == self.plan['issue']]
                    reference = digest(OriginalTicket(seed.repository, issue, seed.observed_at))
                    target = root / 'archive' / ('original-' + reference + '.json')
                    track.immutable(target, {'conflict': True})
                else:
                    target = marker
                    if conflict is None:
                        target.rename(f.base / 'withheld')
                    else:
                        atomic(target, json.dumps({**json.loads(original), 'schema_version': conflict}).encode())
                        self.assertIs(type(json.loads(target.read_bytes())['schema_version']), type(conflict))
                seen.append((target, target.read_bytes() if target.exists() else None, snapshot(self.child), len(f.transport.calls)))
            return response

        with patch.object(Memory, 'handoff', autospec=True, side_effect=Memory.handoff) as handoff:
            versions = (1.0, True) if composed else (True, 1.0)
            for conflict in (*versions, 2, None, 'orphan', 'snapshot', 'ticket', 'admission'):
                seen = []
                with patch.object(f.http, 'request', inject):
                    result, code = self.command(*command)
                self.assertEqual(len(seen), 1, (conflict, result))
                target, disputed, child_files, offset = seen[0]
                detail = f.prefix + '/issues/2'
                self.assertEqual(f.transport.calls[offset:], [detail,
                    detail + '/dependencies/blocked_by?per_page=100&page=1', f.prefix + '/branches/trunk'])
                self.assertEqual((code, result['status'], handoff.call_count), (4, 'BLOCKED', 0), result)
                files = {**before[1], self.intent: intent}
                if conflict in ('admission', 'orphan'):
                    files[target] = disputed
                self.assertEqual(self.evidence(), (before[0], files, *before[2:]))
                self.assertEqual(snapshot(self.child), child_files)
                self.blocked_locally(apply)
                self.assertEqual(handoff.call_count, 0)
                self.assertEqual(target.read_bytes() if target.exists() else None, disputed)
                if target == marker:
                    if disputed is None:
                        (f.base / 'withheld').rename(marker)
                    else:
                        atomic(marker, original)
                else:
                    target.rename(f.base / conflict)
                # The first command uses the selected route. All retained retries are manual.
                command = ('next', *apply)
                self.reopen()
            self.finish_attachment(apply, before, intent)
            self.assertEqual(handoff.call_count, 1)

    def test_changed_admission_blocks_link_and_reconnect(self):
        """Consume the exact accepted history and original policy at both shared boundaries."""
        self.settled_parent()
        apply, command = self.approved_transfer(composed=True)
        self.reopen()
        f = self.f
        before = self.evidence()
        write = track.immutable
        saved = []

        def substitute(path, row):
            write(path, row)
            if path.parent == f.c.track.root / 'admissions':
                self.assertEqual(self.shared_counts(), (2, 1))
                self.assertEqual(path.read_bytes(), encode(row))
                other = f.c.track.admission()['policy_sources']
                self.assertNotEqual(row['policy_sources'], other)
                atomic(path, encode({**row, 'policy_sources': other}))
                saved.append((path, row, self.evidence(), snapshot(self.child)))

        with patch.object(Memory, 'handoff', autospec=True, side_effect=Memory.handoff) as handoff:
            with patch.object(track, 'immutable', substitute):
                result, code = self.command(*command)
            self.assertEqual(len(saved), 1)
            path, row, disputed, files = saved[0]
            self.assertIsNone(disputed[0]['state']['owner'])
            self.assertEqual((code, result['status'], handoff.call_count), (4, 'BLOCKED', 1), result)
            self.assertEqual((self.evidence(), snapshot(self.child)), (disputed, files))
            self.blocked_locally(apply)
            atomic(path, encode(row))
            self.finish_attachment(apply, before, self.intent.read_bytes())
            self.assertEqual(len(row['completions']), 1)
            stable = self.evidence()
            shared = f.c.track.root / 'links' / path.name
            for field, change in (
                    ('completions', []),
                    ('completions', [{**row['completions'][0], 'actor': 'changed'}]),
                    ('policy_sources', f.c.track.admission()['policy_sources']),
                    ('policy_snapshot', f.c.track.admission()['policy_snapshot']),
                    ('policy_snapshot', {**row['policy_snapshot'], 'diagnostics': []}),
                    ('policy_snapshot', {**row['policy_snapshot'], 'worktree_digest': None}),
                    ('readiness_reviews', [{}]), ('readiness_review_version', True),
                    ('readiness_review_version', 1.0), ('shared', True)):
                with self.subTest(field=field, change=type(change).__name__):
                    target = shared if field == 'shared' else path
                    key = 'schema_version' if target == shared else field
                    exact = stable[1][target]
                    altered = json.dumps({**json.loads(exact), key: change}).encode()
                    atomic(target, altered)
                    self.blocked_locally(apply)
                    self.assertEqual(target.read_bytes(), altered)
                    atomic(target, exact)
            self.reopen()
            calls = len(f.transport.calls)
            self.ok('next-preview', *self.direct, status='NEXT_ALREADY_ENROLLED')
            self.ok('next', *apply, status='NEXT_ALREADY_ENROLLED')
            self.assertEqual((self.evidence(), handoff.call_count, len(f.transport.calls)), (stable, 1, calls))

    def test_claimed_setup_never_recreates_a_link_or_promotes_without_it(self):
        """After a real first claim, losing the Track binding cannot make the child standalone."""
        import adp.personal_enrollment as enrollment
        from adp.codex_runtime import CodexExecRuntime
        self.settled_parent()
        f = self.f
        apply, command = self.approved_transfer(composed=f.c.recoverable())
        self.reopen()
        before = self.evidence()
        claim, complete = Memory.claim, enrollment.complete_setup
        claimed = []

        def interrupt(memory, *args, **kwargs):
            self.assertEqual((memory.directory, handoff.call_count), (self.child, 1))
            claim(memory, *args, **kwargs)
            claimed.append(memory.inspect())
            raise InterruptedError('after original child claim')

        with patch.object(Memory, 'handoff', autospec=True, side_effect=Memory.handoff) as handoff, \
                patch.object(Memory, 'claim', interrupt):
            result, code = self.command(*command)
            self.assertEqual((code, result['status'], self.shared_counts()), (4, 'BLOCKED', (1, 1)))
            child = load_state(self.child)
            self.assertEqual(child.intent['phase'], 'PREPARED')
            self.assertEqual(claimed, [self.assert_unstarted(child)])
            link = child.state / track.LINK
            raw = self.intent.read_bytes()
            exact = encode(self.expected_link(json.loads(raw)))
            self.assertEqual(link.read_bytes(), exact)
            released = self.evidence()
            self.assertIsNone(released[0]['state']['owner'])
            marker = self.marker.read_bytes()
            for version in (None, True, 1.0, 2):
                saved = []
                def change():
                    self.assertEqual(link.read_bytes(), exact)
                    if version is None:
                        link.rename(f.base / 'held')
                    else:
                        atomic(link, json.dumps({**json.loads(exact), 'schema_version': version}).encode())
                        self.assertIs(type(json.loads(link.read_bytes())['schema_version']), type(version))
                    saved.append(snapshot(self.child))

                def withdraw(personal, **kwargs):
                    self.assertEqual(personal.directory, self.child)
                    if version == 2:
                        # The entry check succeeded. Change only after setup has
                        # observed the real local claim, before saving ENROLLED.
                        inspect = Memory.inspect
                        def after_inspect(memory, **options):
                            observed = inspect(memory, **options)
                            if options.get('initial_only'):
                                self.assertEqual((memory.directory, observed), (self.child, claimed[0]))
                                change()
                            return observed
                        with patch.object(Memory, 'inspect', after_inspect):
                            return complete(personal, **kwargs)
                    change()
                    return complete(personal, **kwargs)

                self.reopen()
                with patch.object(enrollment, 'complete_setup', withdraw):
                    result, code = self.command('next', *apply)
                self.assertEqual(len(saved), 1)
                self.assertEqual((code, result['status']), (4, 'BLOCKED'), result)
                self.assertEqual(snapshot(self.child), saved[0])
                self.blocked_locally(apply)
                runtime = CodexExecRuntime(child.state / 'runtime', executable=f.runtime.executable)
                with patch.object(runtime, 'dispatch', side_effect=AssertionError('No RUN')):
                    for args in (('status',), ('preview', '--for-operation', 'run')):
                        options = parser().parse_args(['personal', *args, '--repo', str(f.a), '--remote', 'forge',
                            '--directory', str(self.child)])
                        reply, rc = run(options, transport=f.transport, runtime=runtime, clock=lambda: f.now, publication_transport=f.http)
                        self.assertEqual((rc, reply['status']), (4, 'BLOCKED'), reply)
                        self.assertFalse(reply['controller']['proposal'])
                        self.assertIsNone(reply.get('approval'))
                # The separate child CLI can retain refusal diagnostics. NEXT above
                # must have preserved the full snapshot, including the disputed link.
                current = snapshot(self.child)
                changed = {p for p in set(current) | set(saved[0]) if current.get(p) != saved[0].get(p)}
                self.assertTrue(all(p == 'private' or p.startswith('private/runtime-diagnostics') for p in changed), changed)
                self.assertEqual((self.evidence(), self.marker.read_bytes()), (released, marker))
                self.assertEqual(claimed, [self.assert_unstarted(load_state(self.child))])
                self.assertEqual(handoff.call_count, 1)
                if version is None:
                    (f.base / 'held').rename(link)
                else:
                    atomic(link, exact)
            immutable = track.immutable
            def no_recreation(path, row):
                self.assertNotEqual(path, link, 'A committed claim has no local Track write left')
                return immutable(path, row)
            with patch.object(track, 'immutable', no_recreation):
                self.finish_attachment(apply, before, raw)
            self.assertEqual((len(claimed), handoff.call_count), (1, 1))


    def test_marker_requires_integer_version_before_release_and_on_readback(self):
        """Only the exact original enrollment marker may support NEXT, even after attachment."""
        self.settled_parent()
        apply, command = self.approved_transfer(composed=False)
        self.reopen()
        before = self.evidence()
        originals = []

        def damage(child):
            originals.append(self.marker.read_bytes())
            atomic(self.marker, encode({**json.loads(originals[0]), 'schema_version': True}))

        with patch.object(Memory, 'handoff', autospec=True, side_effect=Memory.handoff) as handoff:
            answer, raw, child, initial, state, files = self.stage_enrolled(apply, command, before, damage)
            self.assertEqual((answer[1], answer[0]['status'], handoff.call_count), (4, 'BLOCKED', 0))
            self.assertEqual(self.marker.read_bytes(), self.staged_marker)
            self.assertEqual(self.evidence(), (before[0], {**before[1], self.intent: raw}, *before[2:]))
            self.assertEqual((initial, snapshot(self.child)), (state, files))
            exact = originals[0]
            atomic(self.marker, exact)
            for attached in (False, True):
                stable = self.evidence()
                files = snapshot(self.child)
                for version in (True, 1.0, 2, None):
                    with self.subTest(attached=attached, version=repr(version)):
                        if version is None:
                            self.marker.rename(self.f.base / 'missing')
                        else:
                            # Preserve the JSON number 1.0 instead of normalizing it to an integer.
                            malformed = json.dumps({**json.loads(exact), 'schema_version': version}).encode()
                            atomic(self.marker, malformed)
                            self.assertIs(type(json.loads(self.marker.read_bytes())['schema_version']), type(version))
                        calls = len(self.f.transport.calls)
                        with patch.object(track.PersonalTrack, 'current', side_effect=AssertionError('No planning')):
                            for verb, options in (('next-preview', self.direct), ('next', apply)):
                                result, code = self.command(verb, *options)
                                self.assertEqual((code, result['status']), (4, 'BLOCKED'), result)
                                self.assertIsNone(result.get('approval'))
                                self.assertIsNone(result.get('setup_approval'))
                                self.assertEqual((self.evidence(), snapshot(self.child)), (stable, files))
                                self.assertEqual((len(self.f.transport.calls), handoff.call_count), (calls, int(attached)))
                        if version is None:
                            self.assertFalse(self.marker.exists())
                            (self.f.base / 'missing').rename(self.marker)
                        else:
                            self.assertEqual(self.marker.read_bytes(), malformed)
                            atomic(self.marker, exact)
                self.reopen()
                if not attached:
                    self.finish_attachment(apply, before, raw)
                else:
                    calls = len(self.f.transport.calls)
                    for verb, options in (('next-preview', self.direct), ('next', apply)):
                        self.ok(verb, *options, status='NEXT_ALREADY_ENROLLED')
                    self.assertEqual((len(self.f.transport.calls), handoff.call_count), (calls, 1))
                    self.assertEqual((self.evidence(), child.memory().inspect()), (stable, initial))

    def test_vacant_child_after_release_cannot_receive_admission(self):
        self.interrupted_attachment('admissions', release_child=True)

    def test_vacant_child_after_admission_cannot_receive_shared_link(self):
        self.interrupted_attachment('links', release_child=True)

    def test_owned_child_resumes_both_shared_writes(self):
        self.interrupted_attachment('admissions', release_child=False)

    def interrupted_attachment(self, folder, *, release_child):
        """A real interruption leaves the parent vacant. Only its still-owned child can finish."""
        self.settled_parent()
        apply, command = self.approved_transfer(composed=False)
        self.reopen()
        before = self.evidence()
        root = self.f.c.track.root
        write = track.immutable
        stopped = []

        def interrupt(path, row):
            if path.parent == root / folder:
                self.assertFalse(path.exists())
                stopped.append(path)
                raise InterruptedError('before shared ' + folder)
            return write(path, row)

        with patch.object(Memory, 'handoff', autospec=True, side_effect=Memory.handoff) as handoff:
            with patch.object(track, 'immutable', interrupt):
                result, code = self.command(*command)
            raw = self.intent.read_bytes()
            expected = self.expected_link(json.loads(raw))
            self.assertEqual(stopped, [root / folder / (digest(expected['identity']) + '.json')])
            self.assertEqual((code, result['status'], handoff.call_count), (4, 'BLOCKED', 1))
            self.assertEqual(self.shared_counts(), (1 if folder == 'admissions' else 2, 1))
            child = load_state(self.child)
            self.assertEqual((child.intent['phase'], child.admission_plan), ('ENROLLED', self.plan))
            self.assertEqual((child.state / track.LINK).read_bytes(), encode(expected))
            self.assert_unstarted(child)
            released = self.evidence()
            self.assertEqual(released[0]['state'], {**before[0]['state'], 'owner': None,
                'revision': before[0]['state']['revision'] + 1})
            self.assertEqual(released[0]['tasks'], before[0]['tasks'])
            self.assertEqual(released[2:], before[2:])
            for path, content in before[1].items():
                self.assertEqual(released[1][path], content)
            if not release_child:
                # The local credential is still present. An unavailable committed
                # observation cannot justify an attachment either.
                import fcntl
                with (child.memory().control / 'lock').open('rb') as holder:
                    fcntl.flock(holder, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    self.assertEqual(child.memory().inspect()['health'], 'OBSERVATION_UNAVAILABLE')
                    self.reopen()
                    result, code = self.command(*command)
                    self.assertEqual((code, result['status']), (4, 'BLOCKED'), result)
                    self.assertEqual(self.evidence(), released)
                self.finish_attachment(apply, before, raw)
                self.assertEqual(handoff.call_count, 1)
                return
            child.memory().handoff()
            vacant = child.memory().inspect()
            self.assertEqual((vacant['state']['revision'], vacant['state']['owner']), (3, None))
            files, marker = snapshot(self.child), self.marker.read_bytes()
            for _ in range(2):
                self.reopen()
                result, code = self.command(*command)
                self.assertEqual((code, result['status']), (4, 'BLOCKED'), result)
                self.assertEqual([call.args[0].directory for call in handoff.call_args_list],
                                 [self.f.c.memory.directory, self.child])
                self.assertEqual(self.evidence(), released)
                self.assertEqual((child.memory().inspect(), snapshot(self.child), self.marker.read_bytes()),
                                 (vacant, files, marker))

    def test_ownership_change_during_policy_and_between_writes_stops_attachment(self):
        """Recheck the child after policy and after a new admission. Preserve durable partial writes."""
        import adp.personal_track_preparation as preparation
        self.settled_parent()
        apply, command = self.approved_transfer(composed=False)
        self.reopen()
        before = self.evidence()
        policy, write = preparation.unsigned_policy, track.immutable
        held = self.f.base / 'withheld'
        saved = []

        def dirty_policy(c):
            self.assertEqual(c.personal.directory, self.child)
            self.assertIsNone(self.f.c.memory.inspect()['state']['owner'])
            self.assertEqual(self.shared_counts(), (1, 1))
            changed.write_text('untracked during policy observation')
            result = policy(c)
            self.assertFalse(result[1].worktree_clean)
            return result

        def withdraw(child):
            self.assertEqual(child.directory, self.child)
            self.assertIsNone(self.f.c.memory.inspect()['state']['owner'])
            self.assert_unstarted(child)
            credential = child.memory().control / 'owner.json'
            credential.rename(held)
            saved.append((credential, self.evidence(), snapshot(self.child)))

        def finish_policy(c):
            result = policy(c)
            if c.personal.directory == self.child:
                withdraw(c.personal)
            return result

        def admit(path, row):
            write(path, row)
            if path.parent == self.f.c.track.root / 'admissions':
                withdraw(load_state(self.child))

        with patch.object(Memory, 'handoff', autospec=True, side_effect=Memory.handoff) as handoff:
            # A real local policy observation can change after setup. Refuse
            # before saving an admission that reconnect would have to reject.
            changed = Path(self.plan['checkout']['path']) / 'extra-local'
            with patch.object(preparation, 'unsigned_policy', dirty_policy):
                result, code = self.command(*command)
            self.assertTrue(changed.exists())
            self.assertEqual((code, result['status'], handoff.call_count), (4, 'BLOCKED', 1), result)
            self.assertEqual(self.shared_counts(), (1, 1))
            self.assert_unstarted(load_state(self.child))
            changed.rename(self.f.base / 'withdrawn-change')
            for count, hook in enumerate((patch.object(preparation, 'unsigned_policy', finish_policy),
                                           patch.object(track, 'immutable', admit)), 1):
                self.reopen()
                with hook:
                    result, code = self.command(*command)
                self.assertEqual(len(saved), count)
                credential, stable, files = saved[-1]
                self.assertEqual((code, result['status'], handoff.call_count), (4, 'BLOCKED', 1), result)
                self.assertEqual(self.shared_counts(), (count, 1))
                self.assertEqual((self.evidence(), snapshot(self.child)), (stable, files))
                held.rename(credential)
            # The second refusal left the admission durable. Only the missing shared link remains.
            self.finish_attachment(apply, before, self.intent.read_bytes())
            self.assertEqual(handoff.call_count, 1)
            for path, content in saved[-1][1][1].items():
                self.assertEqual(path.read_bytes(), content)

    def test_empty_destination_then_post_release_conflict_and_prepared_recovery(self):
        """Only drift after real handoff leaves the parent released. Resume exactly the prepared child."""
        import adp.personal_enrollment as enrollment
        self.settled_parent()
        f = self.f
        apply, command = self.approved_transfer(composed=False)
        self.child.mkdir(mode=0o700, parents=True)
        lock = self.marker.parent / 'lock'
        lock.rename(lock.with_name('saved-lock'))
        before = self.evidence()
        original_marker = Path(f.personal.plan['effects']['marker']).read_bytes()
        release = Memory.handoff
        def late(memory):
            self.assertEqual(list(self.child.iterdir()), [])
            self.assertFalse(self.marker.exists())
            self.assertFalse(lock.exists())  # Validation must leave an absent lock absent.
            self.assertEqual(memory.inspect(), before[0])
            result = release(memory)
            self.assertIsNone(memory.inspect()['state']['owner'])
            atomic(self.marker, original_marker, replace=False)
            return result
        def blocked():
            self.reopen()
            result, code = self.command(*command)
            self.assertEqual((code, result['status']), (4, 'BLOCKED'), result)
            self.assertEqual(handoff.call_count, 1)
            self.assertIsNone(f.c.memory.inspect()['state']['owner'])
        with patch.object(Memory, 'handoff', autospec=True, side_effect=late) as handoff:
            blocked()
            released = self.evidence()
            original = self.intent.read_bytes()
            self.assertEqual(released[1:], ({**before[1], self.intent: original}, *before[2:]))
            self.assertNotEqual(released[0]['checkpoint'], before[0]['checkpoint'])
            self.assertEqual(self.marker.read_bytes(), original_marker)
            self.assertEqual(list(self.child.iterdir()), [])
            blocked()
            self.assertEqual(self.evidence(), released)
            self.assertEqual(self.marker.read_bytes(), original_marker)
            self.assertEqual(list(self.child.iterdir()), [])
            self.marker.unlink()
            # A lock-path conflict first observed after release also needs manual recovery.
            lock.mkdir(mode=0o700)
            blocked()
            self.assertEqual(self.evidence(), released)
            self.assertFalse(self.marker.exists())
            self.assertEqual(list(lock.iterdir()), [])
            self.assertEqual(list(self.child.iterdir()), [])
            lock.rmdir()
            write = track.immutable
            link = self.child / 'private' / track.LINK
            def interrupt(path, record):
                if path == link:
                    raise OSError('Interrupted before local Track link')
                return write(path, record)
            with patch.object(track, 'immutable', interrupt):
                blocked()
            prepared = load_state(self.child)
            self.assertEqual(prepared.intent['phase'], 'PREPARED')
            self.assertEqual(prepared.admission_plan, json.loads(original)['view']['plan'])
            self.assertFalse(link.exists())
            marker = self.marker.read_bytes()
            with patch.object(enrollment, 'complete_setup', side_effect=OSError('Interrupted after personal.json')) as setup:
                blocked()
                setup.assert_called_once()
            self.assertEqual(load_state(self.child).intent, prepared.intent)
            self.assertEqual(json.loads(link.read_bytes())['setup'], prepared.intent['approval'])
            self.assertEqual(self.evidence(), released)
            self.finish_attachment(apply, before, original)
            self.assertEqual(self.marker.read_bytes(), marker)
            self.assertEqual(load_state(self.child).intent, {**prepared.intent, 'phase': 'ENROLLED'})
            self.assertEqual(handoff.call_count, 1)

    def test_direct_release_requires_the_approved_issue_after_report(self):
        """A body-only edit during settlement must keep the original owner through manual recovery."""
        self.changed_successor(composed=False)

    def test_composed_release_requires_the_approved_issue_after_report(self):
        """An authorized advance must also stop before release when the selected Issue changes."""
        self.changed_successor(composed=True)

    def changed_successor(self, *, composed):
        self.settled_parent()
        f = self.f
        apply, command = self.approved_transfer(composed=composed)
        detail = f.prefix + '/issues/2'
        inventory = f.prefix + '/issues?state=all&sort=created&direction=asc&per_page=100&page=1'
        native = f.transport.api.responses
        issue = native[detail].body
        listed = next(row for row in native[inventory].body if row['number'] == 2)
        rows = [issue] if issue is listed else [issue, listed]
        body, timestamp = issue['body'], issue['updated_at']
        before = self.evidence()
        self.assertTrue(before[0]['local_owner'])
        self.assertEqual(len(f.c.track.links()), 1)
        self.assertEqual(len(list((f.c.track.root / 'admissions').glob('*.json'))), 1)

        def refuse_changed(request):
            start = len(f.transport.calls)
            self.refused(*request)
            self.assertIn(detail, f.transport.calls[start:])
            self.assertFalse(self.marker.exists())

        for row in rows:
            row['body'] = body + ' Extra requirement.'
        refuse_changed(command)
        self.assertFalse(self.intent.exists())
        for row in rows:
            row['body'] = body
        self.reopen()

        request = f.http.request
        seen = []
        start = len(f.transport.calls)
        def change(method, path, data, **kwargs):
            result = request(method, path, data, **kwargs)
            if method == 'GET' and path == self.target and self.intent.exists():
                self.assertEqual((result.status, json.loads(result.body)), (200, f.all_comments[0]))
                self.assertIn(detail, f.transport.calls[start:])
                self.assertEqual(issue['body'], body)
                self.assertEqual(f.c.memory.inspect(), before[0])
                seen.append((self.intent.read_bytes(), len(f.transport.calls)))
                for row in rows:
                    row['body'] += ' Extra requirement.'
            return result

        released = []
        handoff = Memory.handoff
        def release(memory):
            released.append(len(f.transport.calls))
            return handoff(memory)
        with patch.object(Memory, 'handoff', release):
            with patch.object(f.http, 'request', change):
                result, code = self.command(*command)
            self.assertEqual(len(seen), 1)
            original, offset = seen[0]
            self.assertEqual(issue['updated_at'], timestamp)
            self.assertEqual((code, result['status'], result['blockers'][0]['code']), (4, 'BLOCKED', 'WORK_CONTRACT_CHANGED'))
            self.assertEqual(f.transport.calls[offset:], [detail])
            self.assertEqual(self.evidence(), (before[0], {**before[1], self.intent: original}, *before[2:]))
            self.assertFalse(self.child.exists())
            self.assertFalse(self.marker.exists())
            for retry in (('next-preview', *self.direct), ('next', *apply)):
                self.reopen()
                refuse_changed(retry)
            self.assertEqual(released, [])
            for row in rows:
                row['body'] = body

            if not composed:
                self.check_issue_detail_refusals(apply, detail)
            self.assertEqual(released, [])
            self.finish_original(apply, before, original)
            self.assertEqual(len(released), 1)
            end = released[0]
            self.assertEqual(f.transport.calls[end-3:end+1], [detail,
                detail + '/dependencies/blocked_by?per_page=100&page=1', f.prefix + '/branches/trunk',
                f.prefix + '/branches/trunk'])

    def check_issue_detail_refusals(self, apply, detail):
        f = self.f
        request = f.http.request
        issue = f.transport.api.responses[detail].body
        for change in ({'title': 'Changed title'}, {'state': 'closed'}, {'node_id': 'another-issue'}, 403, 200):
            with self.subTest(change=change):
                reason = 'WORK_CONTRACT_CHANGED'
                if isinstance(change, int):
                    reason = 'GITHUB_RESPONSE_REFUSED' if change == 403 else 'RESPONSE_UNVERIFIED'
                    response = Response(change, None, causal=(('reason', reason), ('http_status', change),
                        ('last_reached_stage', 'response.received')))
                else:
                    response = Response(200, {**issue, **change})
                offsets = []
                def withdraw(method, path, data, **kwargs):
                    result = request(method, path, data, **kwargs)
                    if method == 'GET' and path == self.target:
                        offsets.append(len(f.transport.calls))
                        f.transport.api.responses[detail] = response
                    return result
                with patch.dict(f.transport.api.responses), patch.object(f.http, 'request', withdraw):
                    blocked = self.refused('next', *apply, reason=reason)
                self.assertEqual(len(offsets), 1)
                self.assertEqual(f.transport.calls[offsets[0]:], [detail])
                self.assertFalse(self.marker.exists())
                if isinstance(change, int):
                    cause = blocked['blockers'][0]['cause']
                    self.assertEqual((cause['http_status'], cause['last_reached_stage']), (change, 'response.received'))

    def test_final_report_read_cannot_release_over_a_new_blocker_or_base(self):
        """Composed apply and manual replay retain the approved parent through final native drift."""
        self.settled_parent()
        f = self.f
        apply, command = self.approved_transfer(composed=True)
        before = self.evidence()
        request = f.http.request
        branch = f.prefix + '/branches/trunk'
        detail = f.prefix + '/issues/2'
        direct = detail + '/dependencies/blocked_by?per_page=100&page=1'
        native = f.transport.api.responses
        base = native[branch].body['commit']['sha']
        self.assertEqual(gv(f.a, 'rev-parse', 'HEAD'), base)
        late = native[f.prefix + '/issues/3'].body
        self.assertEqual(late['state'], 'open')
        seen = []
        def change(method, path, body, **kwargs):
            result = request(method, path, body, **kwargs)
            if method == 'GET' and path == self.target and self.intent.exists():
                self.assertEqual(json.loads(result.body), f.all_comments[0])
                self.assertEqual(f.c.memory.inspect(), before[0])
                self.assertTrue(before[0]['local_owner'])
                seen.append((self.intent.read_bytes(), len(f.transport.calls)))
                if len(seen) == 1:
                    native[direct].body.append(late)
                else:
                    tree = gv(f.store, 'rev-parse', base + '^{tree}')
                    changed = gv(f.store, 'commit-tree', tree, '-p', base, '-m', 'Same tree, new default commit')
                    self.assertNotEqual(changed, base)
                    gv(f.store, 'update-ref', 'refs/heads/trunk', changed, base)
                    native[branch].body['commit']['sha'] = changed
            return result
        with patch.object(f.http, 'request', change):
            result, code = self.command(*command)
        self.assertEqual(len(seen), 1)
        original, offset = seen[0]
        self.assertEqual((code, result['status'], result['blockers'][0]['code']), (4, 'BLOCKED', 'WORK_CONTRACT_CHANGED'))
        self.assertEqual(f.transport.calls[offset:], [detail, direct])
        self.assertEqual(self.evidence(), (before[0], {**before[1], self.intent: original}, *before[2:]))
        self.assertFalse(self.child.exists())
        status, code = self.command('track-status')
        self.assertEqual((code, status['status'], status['result']['next_issue']), (4, 'BLOCKED', None))
        rows = {r['issue']: r for r in status['result']['issues']}
        # Only 1 and 2 have registration witnesses. The new Issue 3 edge has no accepted identity.
        self.assertEqual(rows[3]['completion'], 'NOT_ACCEPTED')
        self.assertEqual((rows[2]['status'], rows[2]['native_blockers']), ('BLOCKED_DEPENDENCY', ['UNKNOWN']))
        native[direct].body.pop()
        self.reopen()
        with patch.object(f.http, 'request', change):
            self.refused('next', *apply, reason='NEXT_BASE_UNAVAILABLE')
        self.assertEqual(len(seen), 2)
        self.assertEqual(seen[1][0], original)
        self.assertEqual(f.transport.calls[seen[1][1]:], [detail, direct, branch])
        self.assertEqual(gv(f.a, 'rev-parse', 'HEAD'), base)
        gv(f.store, 'update-ref', 'refs/heads/trunk', base, native[branch].body['commit']['sha'])
        native[branch].body['commit']['sha'] = base

        # The additional native reads cannot hide local proof or credential loss.
        get = f.transport.get
        for loss in ('receipt', 'credential', 'coordination'):
            refreshed = []
            def final_ref(method, path, body, **kwargs):
                response = request(method, path, body, **kwargs)
                if method == 'GET' and path == self.target:
                    refreshed.append('report')
                return response
            def withdraw(path):
                response = get(path)
                if path == branch and refreshed:
                    refreshed.append('base')
                    if loss == 'receipt':
                        self.path.rename(self.path.with_suffix('.held'))
                    elif loss == 'coordination':
                        f.c.path.write_bytes(self.pending)
                    else:
                        f.http.credential_binding = 'f' * 64
                return response
            with patch.object(f.http, 'request', final_ref), patch.object(f.transport, 'get', withdraw), \
                    patch.object(f.http, 'credential_binding', f.http.credential_binding):
                result, code = self.command('next', *apply)
            self.assertEqual(refreshed, ['report', 'base'])
            self.assertEqual((code, result['status']), (4, 'BLOCKED'))
            if loss == 'receipt':
                self.assertEqual(result['blockers'][0]['code'], 'REPORT_RECEIPT_MISSING')
                self.path.with_suffix('.held').rename(self.path)
            elif loss == 'coordination':
                f.c.path.write_bytes(before[1][f.c.path])
            self.assertEqual(self.evidence(), (before[0], {**before[1], self.intent: original}, *before[2:]))
            self.assertFalse(self.child.exists())
        # Safe manual release cannot revive execution of the expired predecessor.
        f.now = f.personal.plan['window']['expires_at'] + 1
        self.finish_original(apply, before, original)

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

    def test_unattached_task_without_run_journal_requires_reconciliation(self):
        self.incomplete_owner('started', composed=False)

    def test_read_only_marker_lock_preserves_parent(self):
        """A protected regular file must support the setup writer's read-write open."""
        self.private_conflict(composed=False, conflict='read-only lock')

    def test_matching_standalone_enrollment_cannot_take_the_successor_directory(self):
        """A real standalone setup with the same consent has no Track link and must block release."""
        self.occupied_setup(damaged_link=False)

    def test_partial_setup_requires_the_exact_local_link_before_release(self):
        """A Boolean version cannot stand in for version 1. Restore only the link and finish attachment."""
        self.occupied_setup(damaged_link=True)

    def occupied_setup(self, *, damaged_link):
        self.settled_parent()
        f = self.f
        apply, command = self.approved_transfer(composed=False)
        self.reopen()
        before = self.evidence()

        def damage(child):
            if damaged_link:
                link = child.state / track.LINK
                self.original_link = link.read_bytes()
                atomic(link, encode({**json.loads(self.original_link), 'schema_version': True}))

        with patch.object(Memory, 'handoff', autospec=True, side_effect=Memory.handoff) as handoff:
            answer, original, child, initial, state, files = self.stage_enrolled(
                apply, command, before, damage, standalone=not damaged_link)
            result, code = answer
            intent, marker = child.intent, self.marker.read_bytes()
            self.assertEqual((initial, snapshot(self.child)), (state, files))
            for cold in (False, True):
                if cold:
                    self.reopen()
                    result, code = self.command(*command)
                self.assertEqual((code, result['status'], handoff.call_count), (4, 'BLOCKED', 0))
                self.assertEqual(self.evidence(), (before[0], {**before[1], self.intent: original}, *before[2:]))
                child = load_state(self.child)
                self.assertEqual((child.intent, child.memory().inspect(), self.marker.read_bytes()), (intent, state, marker))
                link = child.state / track.LINK
                if damaged_link:
                    self.assertIs(json.loads(link.read_bytes())['schema_version'], True)
                else:
                    self.assertFalse(link.exists())
            if damaged_link:
                atomic(link, self.original_link)
                # This ENROLLED child only needs shared attachment, never a marker setup write.
                lock = self.marker.parent / 'lock'
                lock.rename(lock.with_name('saved-lock'))
                lock.mkdir(mode=0o700)
                self.finish_attachment(apply, before, original)
                self.assertEqual(list(lock.iterdir()), [])
                self.assertEqual((link.read_bytes(), child.memory().inspect()), (self.original_link, state))
            else:
                self.child.rename(self.child.with_name('standalone'))
                self.marker.rename(self.marker.with_suffix('.standalone'))
                self.finish_original(apply, before, original)
            self.assertEqual(handoff.call_count, 1)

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

    def test_only_durable_approved_setup_survives_the_legacy_window(self):
        """Fresh mismatches and late expiry refuse without intent. Admitted setup alone can finish late."""
        self.settled_parent()
        f = self.f
        before = self.evidence()
        proposal = self.ok('next-preview', *self.direct, status='NEXT_PROPOSED')
        for seconds in ('900', '2400'):
            options = (*self.scope, '--seconds', seconds)
            self.refused('next', *options, '--reviewed', proposal['approval'], '--setup-approved',
                proposal['setup_approval'], '--authorize-memory-write')
            self.ok('next-preview', *options, status='NEXT_PROPOSED')
        options = (*self.scope, '--seconds', '60')
        def prepare():
            p = self.ok('next-preview', *options, status='NEXT_PROPOSED')
            return p, (*options, '--reviewed', p['approval'], '--setup-approved', p['setup_approval'],
                '--authorize-memory-write')
        p, apply = prepare()
        request = f.http.request
        expires = p['result']['plan']['window']['expires_at']
        def expire(method, path, body, **kwargs):
            result = request(method, path, body, **kwargs)
            if method == 'GET' and path == self.target:
                self.assertFalse(self.intent.exists())
                self.assertEqual(json.loads(result.body), f.all_comments[0])
                f.now = expires
            return result
        with patch.object(f.http, 'request', expire):
            self.refused('next', *apply)
        self.assertEqual(f.now, expires)
        self.assertEqual(self.evidence(), before)
        p, apply = prepare()
        immutable = track.immutable
        def stop(path, row):
            immutable(path, row)
            if path == self.intent:
                raise OSError('Interrupted after admitted setup')
        with patch.object(track, 'immutable', stop):
            result, code = self.command('next', *apply)
        self.assertEqual((code, result['status']), (4, 'BLOCKED'))
        original = self.intent.read_bytes()
        f.now = p['result']['plan']['window']['expires_at'] + 1
        self.assertLess(f.now, f.personal.plan['window']['expires_at'])
        self.reopen()
        retained = self.ok('next-preview', *options, status='NEXT_PROPOSED_RETAINED')
        for key in ('approval', 'setup_approval'):
            self.assertEqual(retained[key], p[key])
        self.finish_original(apply, before, original)
