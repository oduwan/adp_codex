"""Public first RUN with real archive, Guard, clock and physical Worker accounting."""
from dataclasses import replace
import fcntl
import json
from pathlib import Path
import unittest
from unittest.mock import patch

from adp.cli import parser
from adp.codex_runtime import CodexExecRuntime
from adp.discovery_schema import digest
from adp.errors import ADPError
from adp.network_git import GitHubTarget
from adp.personal_cli import run
from adp.personal_runner import PersonalCoordinator
from adp.personal_storage import load_state
from adp.personal_workers import PersonalWorkers
from adp.schema import encode, key
from adp.storage import atomic
from adp import personal_track_preparation as preparation
from adp import ticket_preparation as tickets
from personal_track_fixtures import TrackTransport
from test_config import snapshot
import test_current_cli as current
from test_development_evidence import NATIVE_OBSERVE, prospective_results
from test_ticket_capacity import fill_archive, fill_bytes, size


class FirstRunArchiveTests(unittest.TestCase):
    def enroll(self, count, *, recoverable=False, family='personal', seconds=1800, local_comments=False):
        f = self.f = current.CurrentNextCLITests('runTest')
        f.setUp()
        self.addCleanup(f.doCleanups)
        self.family = family
        f.choices = replace(f.choices, recoverable_execution=recoverable)
        f.settled(False)
        if local_comments:
            from adp.discovery_github import Response
            sources = [f'https://github.com/{f.name}/issues/4#issuecomment-{i}' for i in (77, 78, 79, 78)]
            f.future['body'] += ' ' + ' '.join(sources)
            f.transport.api.responses[f.prefix + '/issues/4/comments?per_page=100&page=1'] = Response(200, [
                dict(id=i, body='See #3', user=dict(id=9), updated_at='then') for i in (77, 78, 79)])
        self.parent = f.personal
        self.archive = f.c.track.archive.directory
        plan, options = f.window(seconds)
        fill_archive(f.c.track, count)
        result, code = f.cli('next', family=family, **options)
        self.assertEqual((code, result['status']), (0, 'NEXT_ENROLLED_SCOPE_REVIEW_REQUIRED'), result)
        self.assertEqual(len(list(self.archive.glob('*.json'))), count + 2)
        f.personal = load_state(Path(result['result']['directory']))
        self.assertEqual(f.personal.admission_plan, plan)
        state = f.personal.memory().inspect()
        self.assertTrue(state['local_owner'])
        self.assertEqual(state['state']['generation'], 1)
        self.assertFalse(self.parent.memory().inspect()['local_owner'])
        self.assertFalse(state['tasks'])
        self.assertIsNone(f.personal.grant)
        f.runtime = CodexExecRuntime(f.personal.state / 'runtime')
        self.enterContext(patch.object(f.runtime, 'capabilities', return_value=f.caps))
        self.enterContext(patch.object(f.runtime, 'dispatch', side_effect=f.dispatch))
        if recoverable:
            self.enterContext(patch.object(CodexExecRuntime, 'observe', NATIVE_OBSERVE))
            prospective_results(f)
        self.assertEqual(self.reopen().recoverable(), recoverable)
        self.pointer = f.personal.state / 'prepared-track.json'
        return f

    def reopen(self):
        f = self.f
        return PersonalCoordinator(load_state(f.personal.directory), f.transport, None,
            runtime=f.runtime, clock=lambda: f.now)

    def command(self, verb, *options):
        f = self.f
        words = [self.family, verb] + (['--personal'] if self.family == 'codex' else [])
        args = parser().parse_args([*words, '--repo', str(f.a), '--remote', 'forge',
            '--directory', str(f.personal.directory), *options])
        return run(args, transport=f.transport, runtime=f.runtime, clock=lambda: f.now,
            publication_transport=getattr(f, 'http', None))

    def preview(self):
        result, code = self.command('preview', '--for-operation', 'run')
        self.assertEqual((code, result['status']), (0, 'PREVIEW'), result)
        return result['approval']

    def apply(self, token):
        return self.command('run', '--reviewed', token, '--authorize-execution')

    def blocked(self, response, reason, *, stage=None):
        result, code = response
        self.assertEqual((code, result['status']), (4, 'BLOCKED'), result)
        self.assertIsNone(result.get('approval'))
        blocker, = result['blockers']
        self.assertEqual(blocker['code'], reason, result)
        if stage is not None:
            controller = result['controller']
            self.assertEqual((controller['stage'], controller['blocker'], controller['exit_code']), (stage, reason, 4))
        self.assertNotIn(str(self.archive), json.dumps(result))

    def unstarted(self, evidence, *, approved=False):
        c = self.reopen()
        state = c.memory.inspect()
        self.assertTrue(state['local_owner'])
        self.assertFalse(self.parent.memory().inspect()['local_owner'])
        self.assertEqual((state['state']['assignment_sequence'], c.workers.records()), (0, []))
        self.assertFalse(any(c.workers.role_usage().values()))
        self.assertTrue(all(g['active'] is None for g in state['state']['progress_guard']['requirements'].values()))
        self.assertFalse(self.f.requests or self.f.all_comments or self.f.all_pulls)
        self.f.runtime.dispatch.assert_not_called()
        self.assertFalse(self.pointer.exists())
        self.assertEqual(snapshot(self.archive), evidence)
        task = state['tasks'].get(key(c.task_id))
        if approved:
            self.assertIsNotNone(task)
        if task is not None:
            self.assertEqual((task['assignments'], c.record()['phase']), ({}, 'SCOPE'))
            if c.recoverable():
                clock = task['execution_clock']
                self.assertIsNone(clock['open'])
                self.assertIsNotNone(clock['waiting'])
                self.assertGreater(clock['charged_ms'], 0)
                self.assertIsNotNone(c.personal.grant)
                self.assertEqual(state['state']['execution']['personal_grant'], c.personal.grant)

    def finish_run(self, token, records):
        with patch.object(tickets.TicketArchive, 'preparation_for', side_effect=AssertionError('No fresh scan')):
            response = self.apply(token)
        self.completed(response, (self.reopen().original_approval(), None, None), records=records)

    def test_legacy_pair_crosses_former_boundary(self):
        """61 records before NEXT leave 63 at the independent RUN decision."""
        self.enroll(61)
        evidence = snapshot(self.archive)
        token = self.preview()
        self.unstarted(evidence)
        self.finish_run(token, 65)

    def test_full_after_recoverable_next(self):
        """Volume cannot veto RUN. Stale consent and contention still stop before allocation."""
        f = self.enroll(62, recoverable=True, family='codex')
        before = f.personal.memory().inspect()
        evidence = snapshot(self.archive)
        token = self.preview()
        other = token[:-1] + ('1' if token[-1] != '1' else '0')
        self.blocked(self.apply(other), 'PERSONAL_INVOCATION_CHANGED')
        self.assertEqual(f.personal.memory().inspect(), before)
        with (self.archive / 'lock').open('rb') as busy:
            fcntl.flock(busy, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.blocked(self.command('preview', '--for-operation', 'run'),
                         'PERSONAL_STATE_OR_AUTHORITY_UNVERIFIED', stage='ENROLLED')
            self.assertEqual(f.personal.memory().inspect(), before)
            self.unstarted(evidence)
            self.blocked(self.apply(token), 'PERSONAL_STATE_OR_AUTHORITY_UNVERIFIED', stage='SCOPE')
        self.unstarted(evidence, approved=True)
        c = self.reopen()
        clock = c.memory.inspect()['tasks'][key(c.task_id)]['execution_clock']
        self.assertEqual(clock['waiting']['decision'], token.removeprefix('personal-run:'))
        self.assertEqual(clock['waiting']['choice'], dict(operation='run', seconds=1800, github_ci=False))
        # A new continuation also proposes execution. Its refusal must keep the
        # prior grant and park only the exact pending continuation decision.
        evidence = snapshot(self.archive)
        grant = self.reopen().personal.grant
        terms = ('--seconds', '1700', '--no-github-ci')
        proposal, code = self.command('status', '--for-operation', 'resume', *terms)
        self.assertEqual((code, proposal['status']), (0, 'CONTINUATION_PROPOSED'), proposal)
        token = proposal['approval']
        with (self.archive / 'lock').open('rb') as busy:
            fcntl.flock(busy, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.blocked(self.command('resume', '--reviewed', token, *terms, '--authorize-execution'),
                         'PERSONAL_STATE_OR_AUTHORITY_UNVERIFIED')
        self.unstarted(evidence, approved=True)
        c = self.reopen()
        self.assertEqual(c.personal.grant, grant)
        clock = c.memory.inspect()['tasks'][key(c.task_id)]['execution_clock']
        self.assertEqual(clock['waiting']['decision'], token.removeprefix('pc2.'))
        self.assertEqual(clock['waiting']['choice'], dict(seconds=1700, github_ci=False))
        self.completed(self.resume(seconds=1700), (self.reopen().original_approval(), None, None), records=66)

    def test_new_observation_after_preview(self):
        """A later selected observation needs its own copy even for unchanged work."""
        f = self.enroll(60)
        evidence = snapshot(self.archive)
        with (self.archive / 'lock').open('rb') as busy:
            fcntl.flock(busy, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.blocked(self.command('preview', '--for-operation', 'run'), 'PERSONAL_STATE_OR_AUTHORITY_UNVERIFIED')
        token = self.preview()
        f.now += 1
        self.unstarted(evidence)
        self.finish_run(token, 65)
        c = self.reopen()
        scope = c.original_approval()['context']['track_preparation']['scope']
        self.assertEqual(c.track.archive.original(scope['original_reference']).observed_at, f.now)
        self.doCleanups()

        # A separate child still needs its first, post-registration witness
        # when this RUN would write only the later observation.
        f = self.enroll(10)
        c = self.reopen()
        selected = c.contract_issue().identity
        first = c.track.archive.frozen_reference(selected)
        self.assertNotIn(first, c.track.index['originals'])
        admitted = self.archive / ('original-' + first.removeprefix(tickets.ORIGINAL) + '.json')
        evidence = snapshot(self.archive)
        token = self.preview()
        f.now += 1
        context = PersonalCoordinator.scope_context
        reached = []

        def dispute(owner):
            material = context(owner)
            newer = material['track_preparation']['scope']['original_reference']
            self.assertNotEqual(first, newer)
            destination = self.archive / ('original-' + newer.removeprefix(tickets.ORIGINAL) + '.json')
            self.assertFalse(destination.exists())
            self.assertEqual(owner.workers.records(), [])
            self.assertEqual(admitted.stat().st_mode & 0o777, 0o600)
            admitted.chmod(0o400)
            reached.append(True)
            return material

        try:
            with patch.object(PersonalCoordinator, 'scope_context', dispute):
                self.blocked(self.apply(token), 'PERSONAL_STATE_OR_AUTHORITY_UNVERIFIED', stage='SCOPE')
            self.assertEqual(reached, [True])
            with self.assertRaisesRegex(ADPError, 'Unsafe private ticket artifact'):
                self.reopen()
        finally:
            admitted.chmod(0o600)
        self.unstarted(evidence, approved=True)
        self.completed(self.resume(), (self.reopen().original_approval(), None, None), records=15)

    def resume(self, seconds=1800):
        terms = ('--seconds', str(seconds), '--no-github-ci') if self.reopen().recoverable() else ()
        result, code = self.command('status', '--for-operation', 'resume', *terms)
        self.assertEqual(code, 0, result)
        if result['status'] == 'CONTINUATION_PROPOSED':
            consent, code = self.command('resume', '--reviewed', result['approval'], *terms, '--authorize-execution')
            self.assertEqual((code, consent['status']), (0, 'CONTINUATION_AUTHORIZED'), consent)
            token = consent['result']['execution_preview']['approval']
        else:
            self.assertEqual(result['status'], 'PREVIEW', result)
            token = result['approval']
        return self.command('resume', '--reviewed', token, *terms, '--authorize-execution')

    def accounted(self):
        c = self.reopen()
        row, = c.workers.records()
        self.assertEqual((row['purpose'], row['phase']), ('original', 'ACCOUNTED'))
        self.assertEqual((c.record()['phase'], c.record()['original_review']), ('FEATURE', row['request']['id']))
        self.assertEqual((len(self.f.requests), c.workers.role_usage()['scope_reviewers']), (1, 1))
        state = c.memory.inspect()
        self.assertTrue(state['local_owner'])
        self.assertEqual(state['state']['assignment_sequence'], 1)
        self.assertFalse(self.pointer.exists())
        assignment = state['tasks'][key(c.task_id)]['assignments'][row['assignment']['assignment_id']]
        self.assertEqual((assignment['status'], assignment['worker'], assignment['result']),
            ('accepted', 'worker:' + row['request']['id'], c.workers.result(row)))
        guard = state['state']['progress_guard']['requirements'][row['requirement']]
        self.assertIsNone(guard['active'])
        self.assertEqual(guard['last']['context'], row['guard_context'])
        self.assertIn(row['observation']['receipt'], guard['last']['observation']['evidence'])
        return row, assignment, guard

    def completed(self, response, settlement, *, records):
        original, _, _ = settlement
        result, code = response
        self.assertEqual((code, result['status']), (0, 'LOCAL_DRAFT_CODE_REVIEWED'), result)
        c = self.reopen()
        self.assertEqual(c.original_approval(), original)
        self.assertEqual(c.memory.inspect()['state']['assignment_sequence'], 4)
        self.assertEqual([json.loads(r.prompt.split('\n', 1)[1])['purpose'] for r in self.f.requests],
            ['original', 'develop', 'candidate', 'code'])
        self.assertTrue(all(n == 1 for n in c.workers.role_usage().values()))
        self.assertEqual(len(list(self.archive.glob('*.json'))), records)
        self.assertEqual(len(list(self.archive.glob('preparation-*.json'))), 1)
        self.assertEqual(len(list(self.archive.glob('packet-*.json'))), 1)
        self.assertFalse(self.f.all_comments or self.f.all_pulls)
        pointer = json.loads(self.pointer.read_bytes())
        self.assertEqual(pointer['worker'], original['request']['id'])
        packet = c.track.archive.packet(pointer['packet'])
        reviewed = c.track.archive.preparation(packet.preparation_reference)
        self.assertEqual(reviewed['review']['evidence']['reviewer'], 'worker:' + pointer['worker'])
        admission = preparation.selected_admission(c.track)
        self.assertEqual((admission['packet'], admission['preparation']), (pointer['packet'], packet.preparation_reference))

    def interruption(self, *, packet):
        f = self.enroll(60, recoverable=packet)
        token = self.preview()
        owner, name = (preparation, 'immutable') if packet else (tickets, 'atomic')
        write = getattr(owner, name)
        stopped = []

        def interrupt(path, *args, **kwargs):
            if path == self.pointer:
                stopped.append(path)
                raise InterruptedError('before pointer')
            if path.name.startswith('packet-'):
                # Real no-replace delivery fails after the first durable write.
                path.mkdir()
                try:
                    return write(path, *args, **kwargs)
                except FileExistsError:
                    stopped.append(path)
                    raise
                finally:
                    path.rmdir()
            return write(path, *args, **kwargs)

        with patch.object(owner, name, interrupt):
            self.blocked(self.apply(token), 'PERSONAL_STATE_OR_AUTHORITY_UNVERIFIED', stage='FEATURE')
        self.assertEqual(len(stopped), 1)
        settlement = self.accounted()
        first, = self.archive.glob('preparation-*.json')
        self.assertEqual(len(list(self.archive.glob('packet-*.json'))), int(packet))
        fill_archive(f.c.track, 145)
        saved = {p: (p.read_bytes(), p.stat().st_ino) for p in self.archive.glob('*.json')}
        f.now += 7
        if not packet:
            archive = self.reopen().track.archive
            reviewer = 'worker:' + settlement[0]['request']['id']
            reference = tickets.PREPARATION + first.stem.removeprefix('preparation-')
            first.write_bytes(b'{}')
            with self.assertRaisesRegex(ADPError, 'hash mismatch'):
                archive.preparation(reference)
            self.blocked(self.resume(), 'PERSONAL_STATE_OR_AUTHORITY_UNVERIFIED')
            self.assertEqual(self.accounted(), settlement)
            self.assertEqual(first.read_bytes(), b'{}')
            self.assertFalse(list(self.archive.glob('packet-*.json')))
            first.write_bytes(saved[first][0])
            # A second matching request is ambiguous even at a valid filename.
            changed = json.loads(first.read_bytes())
            changed['review']['evidence']['reference'] = 'personal-track:' + '0' * 64
            other = self.archive / ('preparation-' + digest(changed) + '.json')
            atomic(other, encode(changed, tickets.MAX_ARTIFACT), replace=False)
            with self.assertRaisesRegex(ADPError, 'Ambiguous interrupted preparation'):
                archive.preparation_for(reviewer)
            self.blocked(self.resume(), 'PERSONAL_STATE_OR_AUTHORITY_UNVERIFIED')
            self.assertEqual(self.accounted(), settlement)
            # With only the altered receipt, the normal reader succeeds but
            # cold recovery must still authenticate the actual judgment.
            held = first.rename(f.base / first.name)
            self.assertEqual(archive.preparation_for(reviewer)[1], changed)
            before = snapshot(self.archive)
            self.blocked(self.resume(), 'PERSONAL_STATE_OR_AUTHORITY_UNVERIFIED')
            self.assertEqual(self.accounted(), settlement)
            self.assertEqual(snapshot(self.archive), before)
            other.rename(f.base / other.name)
            # These records retain the actual receipt and each has its own
            # correct digest. Only the envelope is invalid.
            for field, value in (('schema_version', True), ('schema_version', 1.0),
                                 ('additions', None), ('additions', False), ('additions', {})):
                with self.subTest(field=field, value=value):
                    malformed = json.loads(held.read_bytes())
                    malformed[field] = value
                    fingerprint = digest(malformed)
                    path = self.archive / ('preparation-' + fingerprint + '.json')
                    atomic(path, encode(malformed, tickets.MAX_ARTIFACT), replace=False)
                    try:
                        self.assertEqual(list(self.archive.glob('preparation-*')), [path])
                        before = snapshot(self.archive)
                        with self.assertRaisesRegex(ADPError, 'Invalid private preparation schema'):
                            archive.preparation(tickets.PREPARATION + fingerprint)
                        self.blocked(self.resume(), 'PERSONAL_STATE_OR_AUTHORITY_UNVERIFIED')
                        self.assertEqual(self.accounted(), settlement)
                        self.assertEqual(snapshot(self.archive), before)
                        self.assertFalse(list(self.archive.glob('packet-*')))
                    finally:
                        path.rename(f.base / path.name)
            held.rename(first)
        else:
            search = tickets.TicketArchive.preparation_for
            found = []

            def expire(archive, reviewer):
                match = search(archive, reviewer)
                self.assertIsNotNone(match)
                found.append(reviewer)
                f.now = self.reopen().execution_window()['expires_at']
                return match

            with patch.object(tickets.TicketArchive, 'preparation_for', expire):
                self.blocked(self.resume(), 'CONSENT_EXPIRED')
            self.assertEqual(found, ['worker:' + settlement[0]['request']['id']])
            self.assertEqual(self.accounted(), settlement)
        self.completed(self.resume(), settlement, records=145 if packet else 146)
        self.assertEqual({p: (p.read_bytes(), p.stat().st_ino) for p in saved}, saved)
        if packet:
            # Lose a previously authenticated pointer and reopen from its actual journal.
            expected = self.pointer.read_bytes()
            self.pointer.rename(f.base / 'lost-pointer')
            owner = self.reopen()
            before = snapshot(self.archive)
            preparation.prepare(owner.track)
            self.assertEqual(self.pointer.read_bytes(), expected)
            self.assertEqual(snapshot(self.archive), before)
            self.assertEqual(len(f.requests), 4)

    def test_interruption_before_packet(self):
        """A damaged first member blocks retry. Restored evidence completes the original pair."""
        self.interruption(packet=False)

    def test_interruption_before_pointer(self):
        """A full valid pair survives a new grant and needs only the task pointer."""
        self.interruption(packet=True)

    def test_growth_during_review(self):
        """Grow at the real Scope dispatch. No archive search or lost judgment."""
        f = self.enroll(60, recoverable=True)
        token = self.preview()
        dispatch = f.runtime.dispatch.side_effect

        def grow(request, **kwargs):
            if not f.requests:
                fill_archive(f.c.track, 80)
            return dispatch(request, **kwargs)

        with patch.object(f.runtime, 'dispatch', side_effect=grow):
            self.finish_run(token, 82)

    def test_stopped_judgment_at_full_archive(self):
        """Settle the stopped request once. A real pair conflict preserves accounting."""
        f = self.enroll(60)
        token = self.preview()
        with patch.object(PersonalWorkers, 'finish', side_effect=OSError('interrupted accounting')):
            self.blocked(self.apply(token), 'PERSONAL_STATE_OR_AUTHORITY_UNVERIFIED')
        stopped, = self.reopen().workers.records()
        self.assertEqual(stopped['phase'], 'STOPPED')
        fill_archive(f.c.track, 75)
        save = tickets.TicketArchive.save_prepared
        disputed = []

        def conflict(archive, value, packet):
            path = self.archive / ('packet-' + digest(packet) + '.json')
            atomic(path, b'{}', replace=False)
            disputed.append(path)
            return save(archive, value, packet)

        f.now += 1
        with patch.object(tickets.TicketArchive, 'save_prepared', conflict):
            self.blocked(self.resume(), 'PERSONAL_STATE_OR_AUTHORITY_UNVERIFIED')
        settlement = self.accounted()
        self.assertEqual(settlement[0]['request'], stopped['request'])
        self.assertFalse(list(self.archive.glob('preparation-*.json')))
        before = snapshot(self.archive)
        self.blocked(self.resume(), 'PERSONAL_STATE_OR_AUTHORITY_UNVERIFIED')
        self.assertEqual(self.accounted(), settlement)
        self.assertEqual(snapshot(self.archive), before)
        path, = disputed
        path.rename(f.base / 'disputed')
        self.completed(self.resume(), settlement, records=77)

    def test_composed_run_rechecks_after_scope_construction(self):
        """Advance takes the same fresh Worker gate and never mutates the forge."""
        f = self.enroll(60, family='codex')
        p = f.personal.plan
        target = GitHubTarget(f.rid, p['repository']['node_id'], 17, *f.name.split('/'), p['feature']['branch'])
        f.http = TrackTransport(f, f.store, target)
        terms = ('--allow-operation', 'RUN', '--stop-after', 'RUN')
        proposal, code = self.command('advance-preview', *terms)
        self.assertEqual((code, proposal['status']), (0, 'ADVANCE_PROPOSED'), proposal)
        fill_archive(f.c.track, 75)
        full = snapshot(self.archive)
        self.assertEqual(self.command('advance-preview', *terms)[0]['approval'], proposal['approval'])
        self.unstarted(full)
        context = PersonalCoordinator.scope_context
        reached = []
        with (self.archive / 'lock').open('rb') as busy:
            def contend(c):
                material = context(c)
                fcntl.flock(busy, fcntl.LOCK_EX | fcntl.LOCK_NB)
                reached.append(True)
                return material

            with patch.object(PersonalCoordinator, 'scope_context', contend):
                self.blocked(self.command('advance', *terms, '--reviewed', proposal['approval'], '--authorize-execution'),
                             'PERSONAL_STATE_OR_AUTHORITY_UNVERIFIED')
        self.assertEqual(reached, [True])
        self.unstarted(full, approved=True)
        self.assertFalse(f.http.effects)

    def test_native_decision_sources_and_edges(self):
        """Native discovery keeps each governing source and its inferred edges."""
        from adp.discovery import complete_snapshot
        from adp.discovery_github import Response
        from adp.discovery_schema import referenced_decisions
        from discovery_fixtures import discover, issue
        url = 'https://github.com/alpha/product/issues/'
        rows = [issue(1, body='Architecture: ' + url + '2'),
            issue(2, body=url + '1#issuecomment-77 ' + url + '2#issuecomment-99 ' + url + '2#issuecomment-98')]
        route = '/repos/alpha/product/issues/'
        reads = {route + '1/dependencies/blocked_by?per_page=100&page=1': Response(200, [rows[1]])}
        # Two external decisions with identical text require two sources
        # and two separately sourced relations in the selected Issue.
        for number, identifiers in ((1, [77]), (2, [98, 99])):
            reads[route + str(number) + '/comments?per_page=100&page=1'] = Response(200, [
                dict(id=i, body='See #3' if number == 2 else 'Local decision', user=dict(id=9), updated_at='then')
                for i in identifiers])
        current, _ = discover(rows, task=1, changed=reads)
        selected, _ = current.issues
        self.assertTrue(complete_snapshot(current, (selected.identity,)))
        self.assertEqual(len(selected.comments), 4)
        self.assertEqual(len(selected.relations), 3)
        self.assertCountEqual([row[0] for row in referenced_decisions(selected)],
            [url + '2', url + '1#issuecomment-77', url + '2#issuecomment-98', url + '2#issuecomment-99'])
        self.assertEqual(sum(r.kind == 'BLOCKED_BY' for r in selected.relations), 1)
        self.assertCountEqual([r.source for r in selected.relations if r.kind == 'RELATED'],
                              [url + '2#issuecomment-98:4', url + '2#issuecomment-99:4'])

    def test_local_decision_aliases(self):
        """Identical prose cannot reduce three governing URLs to one Text."""
        from adp.discovery import complete_snapshot
        from adp.discovery_github import Response
        from adp.discovery_schema import referenced_decisions
        from discovery_fixtures import discover, issue

        def observe(number, ids):
            return {f'/repos/alpha/product/issues/{number}/comments?per_page=100&page=1': Response(200, [
                dict(id=i, node_id=node, body='See #3', user=dict(id=9), updated_at='t') for i, node in ids])}

        url = 'https://github.com/alpha/product/issues/'
        for external, opaque, count in ((1, '98', 2), (3, '77', 1)):
            # An earlier external source cannot displace the final local one.
            # A later native source with the same ID really can serve both.
            with self.subTest(external=external):
                refs = [url + '2#issuecomment-77', url + str(external) + '#issuecomment-98']
                material, _ = discover([issue(2, body=' '.join(refs))], task=2,
                    changed=observe(2, [(77, '77')]) | observe(external, [(98, opaque)]))
                selected, = material.issues
                self.assertTrue(complete_snapshot(material, (selected.identity,)))
                self.assertEqual([r[0] for r in referenced_decisions(selected)], sorted(refs))
                self.assertEqual(len(selected.comments), count)
        local = url + '2#issuecomment-'
        for chain in (False, True):
            with self.subTest(chain=chain):
                reads = observe(2, [(77, '77'), (78, '78')])
                body = local + '77 ' + local + '78'
                rows = next(iter(reads.values())).body
                if chain:
                    body = local + '77'
                    rows[0]['body'] = local + '78'
                else:
                    # Both direct native sources contribute inferred edges.
                    for row in rows:
                        row['body'] = 'See #3 #4 #5 #6'
                material, _ = discover([issue(2, body=body)], task=2, changed=reads)
                selected, = material.issues
                self.assertTrue(complete_snapshot(material, (selected.identity,)))
                self.assertEqual(len(referenced_decisions(selected)), 2)
                self.assertEqual(sum(':decision-comment:' in c.name for c in material.coverage), 4)
                self.assertCountEqual([c.source for c in selected.comments], [local + '77', local + '78'])

        f = self.enroll(10, local_comments=True)
        self.finish_run(self.preview(), 14)
        view = json.loads(next(self.archive.glob('preparation-*.json')).read_bytes())
        self.assertLess(len(f.requests[0].prompt.encode()), 32768)
        selected = self.reopen().contract_issue()
        refs = [selected.url + '#issuecomment-' + str(i) for i in (77, 78, 79)]
        self.assertEqual([r[0] for r in referenced_decisions(selected)], refs)
        current = view['track']['candidates'][0]['issue']
        self.assertEqual([c['source'] for c in current['comments']], refs)
        self.assertEqual([c['id'] for c in current['comments']], ['77', '78', '79'])
        edges = [r for r in current['relations'] if '#issuecomment-' in r['source']]
        self.assertCountEqual([e['source'] for e in edges], [r + ':4' for r in refs])
        # Three declared links can survive as two Texts. A displaced
        # native payload can also cite the Issue as a document, suppressing
        # its RELATED links. Neither change alters the resolved decisions.
        row = issue(4, name=f.name, body=selected.body)
        route = f.prefix + '/issues/4/comments?per_page=100&page=1'
        for document in (False, True):
            raw = [dict(id=i, node_id=row['node_id'], body='See #3', user=dict(id=9), updated_at='t')
                for i in (77, 78, 79)]
            raw.append(dict(raw[0], id=80, node_id='77', html_url='#78'))
            if document:
                raw[0]['body'] = 'Architecture: ' + selected.url
                raw.append(dict(raw[1], id=81, node_id='79', html_url='?'))
            material, _ = discover([row], task=4, name=f.name, rid=f.rid, changed={route: Response(200, raw)})
            other, = material.issues
            self.assertTrue(complete_snapshot(material, (other.identity,)))
            self.assertEqual(referenced_decisions(other), referenced_decisions(selected))
            self.assertEqual(len(other.comments), 3 if document else 2)
            self.assertEqual(len(other.relations), 0 if document else 5)
            self.assertEqual(len(referenced_decisions(other)), 3)

    def test_transitive_documents_across_former_byte_limit(self):
        """Use actual native Issue and comment evidence, including a second hop."""
        from adp.discovery import complete_snapshot
        from adp.discovery_github import Response
        from adp.discovery_schema import typed, work_contract
        from adp.discovery_types import Snapshot
        from discovery_fixtures import issue
        native = current.CurrentNextCLITests.window
        for deep, free in ((False, 14025), (True, 14297)):
            with self.subTest(deep=deep):
                def window(f, seconds):
                    url = 'https://github.com/' + f.name + '/issues/4#issuecomment-'
                    f.future['body'] = 'Architecture: https://github.com/alpha/product/issues/5'
                    f.transport.api.responses['/repos/alpha/product/issues/5'] = Response(200,
                        issue(5, name='alpha/product', body=url + '77'))
                    f.transport.api.responses[f.prefix + '/issues/4/comments?per_page=100&page=1'] = Response(200, [
                        dict(id=77, body=url + '78' if deep else 'Text', user=dict(id=9), updated_at='t'),
                        dict(id=78, body='OK', user=dict(id=10), updated_at='t')])
                    return native(f, seconds)

                with patch.object(current.CurrentNextCLITests, 'window', window):
                    f = self.enroll(10, family='codex' if deep else 'personal',
                                    recoverable=deep, seconds=60 if deep else 1800)
                token = self.preview()
                c = self.reopen()
                from adp.ticket_types import OriginalTicket
                bundle = preparation.semantic_bundle(c.track)
                witness, = (typed(OriginalTicket, o) for o in bundle['originals'])
                self.assertEqual(c.track.archive.reference(witness), bundle['scope']['original_reference'])
                self.assertEqual(witness.observed_at, f.now)
                original = c.contract_issue()
                self.assertEqual(witness.issue, original)
                origin = next(o for o in c.track.originals.values() if o.issue.number == 1)
                limit = 16 * 1024 * 1024
                fill_bytes(c.track.archive, c.track.seed(), origin.issue, limit - size(self.archive) - free)
                self.assertEqual(size(self.archive), limit - free)
                self.assertEqual(self.preview(), token)
                self.finish_run(token, 34)
                self.assertGreater(size(self.archive), limit)
                view = json.loads(next(self.archive.glob('preparation-*.json')).read_bytes())
                candidate, = view['track']['candidates']
                raw, = view['track']['snapshots']
                self.assertEqual(raw['issues'], [candidate['issue']])
                observed = typed(Snapshot, raw)
                self.assertTrue(complete_snapshot(observed, (original.identity,)))
                selected, = observed.issues
                self.assertEqual(work_contract(selected), work_contract(original))
                self.assertEqual(len(work_contract(selected)['decisions']), 3 if deep else 2)
                self.assertEqual([c.id for c in selected.comments[1:]], ['77', '78'] if deep else ['77'])
                self.assertEqual([c.author for c in selected.comments[1:]],
                    ['github-user:9', 'github-user:10'] if deep else ['github-user:9'])
                expires = self.reopen().personal.plan['window']['expires_at']
                self.assertEqual(expires, f.now + (60 if deep else 1800))
                for review in (view['review'], candidate['reviews'][0]):
                    self.assertEqual(review['expires_at'], expires)
                    self.assertEqual(review['observed_at'], observed.observed_at)
                self.doCleanups()

    def test_settled_nonlaunch_keeps_linked_successor_across_growth(self):
        """Only an eligible linked successor may use ordinal two after expiry."""
        f = self.enroll(60, recoverable=True)
        token = self.preview()
        save = PersonalWorkers.save

        def expire(workers, row):
            save(workers, row)
            if row['phase'] == 'PREPARED':
                f.now = row['expires_at']

        with patch.object(PersonalWorkers, 'save', expire):
            self.blocked(self.apply(token), 'CONSENT_EXPIRED')
        c = self.reopen()
        failed, = c.workers.records()
        self.assertEqual((failed['phase'], c.workers.settled_attempt(failed)['dispatch']), ('SETTLED', 'NOT_DISPATCHED'))
        self.assertEqual(self.preview(), token)
        fill_archive(f.c.track, 72)
        full = snapshot(self.archive)
        with (self.archive / 'lock').open('rb') as busy:
            fcntl.flock(busy, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.blocked(self.command('preview', '--for-operation', 'run'), 'PERSONAL_STATE_OR_AUTHORITY_UNVERIFIED')
            self.blocked(self.apply(token), 'PERSONAL_STATE_OR_AUTHORITY_UNVERIFIED')
        c = self.reopen()
        self.assertEqual(c.workers.records(), [failed])
        self.assertEqual(c.workers.role_usage()['scope_reviewers'], 0)
        self.assertEqual(c.memory.inspect()['state']['assignment_sequence'], 1)
        self.assertEqual(snapshot(self.archive), full)
        f.runtime.dispatch.assert_not_called()
        result, code = self.apply(token)
        self.assertEqual((code, result['status']), (0, 'LOCAL_DRAFT_CODE_REVIEWED'), result)
        c = self.reopen()
        scope = c.original_approval()
        self.assertEqual(scope['attempt']['predecessor'], failed['request']['id'])
        self.assertEqual(scope['context'], failed['context'])
        _, _, guard = c.guard._snapshot(c.task_id, scope['requirement'])
        self.assertEqual(guard['last']['settlement']['lineage']['ordinal'], 2)
        self.assertEqual(c.workers.role_usage()['scope_reviewers'], 1)
        self.assertEqual(len(f.requests), 4)
