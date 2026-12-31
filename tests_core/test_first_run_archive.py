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
from test_ticket_capacity import fill_archive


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
        existing = set(self.archive.iterdir())
        fill_archive(f.c.track, count)
        self.filler = sorted(set(self.archive.iterdir()) - existing)
        result, code = f.cli('next', family=family, **options)
        self.assertEqual((code, result['status']), (0, 'NEXT_ENROLLED_SCOPE_REVIEW_REQUIRED'), result)
        self.assertEqual(len(list(self.archive.glob('*.json'))), count + 2)
        f.personal = load_state(Path(result['result']['directory']))
        self.assertEqual(f.personal.admission_plan, plan)
        state = f.personal.memory().inspect()
        self.assertTrue(state['local_owner'])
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

    def blocked(self, response, reason='TICKET_FILE_CAPACITY_EXHAUSTED', *, stage=None):
        result, code = response
        self.assertEqual((code, result['status']), (4, 'BLOCKED'), result)
        self.assertIsNone(result.get('approval'))
        blocker, = result['blockers']
        self.assertEqual(blocker['code'], reason, result)
        if stage is not None:
            controller = result['controller']
            self.assertEqual((controller['stage'], controller['blocker'], controller['exit_code']), (stage, reason, 4))
        if reason.startswith('TICKET_'):
            self.assertEqual(blocker['cause']['reason'], reason)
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

    def shortage(self, count, **choices):
        f = self.enroll(count, **choices)
        before = f.personal.memory().inspect()
        evidence = snapshot(self.archive)
        self.blocked(self.command('preview', '--for-operation', 'run'), stage='ENROLLED')
        self.assertEqual(f.personal.memory().inspect(), before)
        self.unstarted(evidence)
        # Withhold only synthetic predecessor copies for a valid earlier approval.
        held = self.filler[:count - 60]
        for path in held:
            path.rename(f.base / path.name)
        token = self.preview()
        for path in held:
            (f.base / path.name).rename(path)
        if self.reopen().recoverable():
            other = token[:-1] + ('1' if token[-1] != '1' else '0')
            self.blocked(self.apply(other), 'PERSONAL_INVOCATION_CHANGED')
            self.assertEqual(f.personal.memory().inspect(), before)
        self.blocked(self.apply(token), stage='SCOPE')
        self.unstarted(evidence, approved=True)
        if self.reopen().recoverable():
            c = self.reopen()
            clock = c.memory.inspect()['tasks'][key(c.task_id)]['execution_clock']
            self.assertEqual(clock['waiting']['decision'], token.removeprefix('personal-run:'))
            self.assertEqual(clock['waiting']['choice'], dict(operation='run', seconds=1800, github_ci=False))

    def test_one_short_after_legacy_next(self):
        """One free record cannot pay for an original judgment and its packet."""
        self.shortage(61)

    def test_full_after_recoverable_next(self):
        """An exact-fit handoff retains the child and stale consent still fails first."""
        self.shortage(62, recoverable=True, family='codex')
        # A new continuation also proposes execution. Its refusal must keep the
        # prior grant and park only the exact pending continuation decision.
        evidence = snapshot(self.archive)
        grant = self.reopen().personal.grant
        terms = ('--seconds', '1700', '--no-github-ci')
        proposal, code = self.command('status', '--for-operation', 'resume', *terms)
        self.assertEqual((code, proposal['status']), (0, 'CONTINUATION_PROPOSED'), proposal)
        token = proposal['approval']
        self.blocked(self.command('resume', '--reviewed', token, *terms, '--authorize-execution'))
        self.unstarted(evidence, approved=True)
        c = self.reopen()
        self.assertEqual(c.personal.grant, grant)
        clock = c.memory.inspect()['tasks'][key(c.task_id)]['execution_clock']
        self.assertEqual(clock['waiting']['decision'], token.removeprefix('pc2.'))
        self.assertEqual(clock['waiting']['choice'], dict(seconds=1700, github_ci=False))

    def test_new_observation_after_preview(self):
        """A later selected observation needs its own copy even for unchanged work."""
        f = self.enroll(60)
        evidence = snapshot(self.archive)
        with (self.archive / 'lock').open('rb') as busy:
            fcntl.flock(busy, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.blocked(self.command('preview', '--for-operation', 'run'), 'PERSONAL_STATE_OR_AUTHORITY_UNVERIFIED')
        token = self.preview()
        f.now += 1
        self.blocked(self.apply(token))
        self.unstarted(evidence)

    def resume(self):
        terms = ('--seconds', '1800', '--no-github-ci') if self.reopen().recoverable() else ()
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

    def completed(self, response, settlement, *, records=64):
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

    def interruption(self, *, packet):
        f = self.enroll(60, recoverable=packet)
        token = self.preview()
        owner, name = (preparation, 'immutable') if packet else (tickets, 'atomic')
        write = getattr(owner, name)
        stopped = []

        def interrupt(path, *args, **kwargs):
            if path == self.pointer or path.name.startswith('packet-'):
                stopped.append(path)
                raise OSError('injected interruption')
            return write(path, *args, **kwargs)

        with patch.object(owner, name, interrupt):
            self.blocked(self.apply(token), 'PERSONAL_STATE_OR_AUTHORITY_UNVERIFIED')
        self.assertEqual(len(stopped), 1)
        settlement = self.accounted()
        first, = self.archive.glob('preparation-*.json')
        self.assertEqual(len(list(self.archive.glob('packet-*.json'))), int(packet))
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
        self.completed(self.resume(), settlement)
        self.assertEqual({p: (p.read_bytes(), p.stat().st_ino) for p in saved}, saved)

    def test_interruption_before_packet(self):
        """A damaged first member blocks retry. Restored evidence completes the original pair."""
        self.interruption(packet=False)

    def test_interruption_before_pointer(self):
        """A full valid pair survives a new grant and needs only the task pointer."""
        self.interruption(packet=True)

    def test_loss_during_review(self):
        """A last-slot loss after dispatch retains the judgment and writes neither member."""
        f = self.enroll(60, recoverable=True)
        token = self.preview()
        extra = fill_archive(f.c.track, 63)
        held = extra.rename(f.base / 'extra')
        dispatch = f.runtime.dispatch.side_effect

        def lose_capacity(request, **kwargs):
            held.rename(extra)
            return dispatch(request, **kwargs)

        with patch.object(f.runtime, 'dispatch', side_effect=lose_capacity):
            self.blocked(self.apply(token), stage='FEATURE')
        settlement = self.accounted()
        self.assertEqual(len(list(self.archive.glob('*.json'))), 63)
        self.assertFalse(list(self.archive.glob('preparation-*.json')) or list(self.archive.glob('packet-*.json')))
        before = snapshot(self.archive)
        f.now += 3
        self.blocked(self.resume())
        self.assertEqual(self.accounted(), settlement)
        self.assertEqual(snapshot(self.archive), before)
        # Reproduce the original fit in this disposable fixture.
        extra.rename(held)
        self.completed(self.resume(), settlement)

    def test_stopped_judgment_at_full_archive(self):
        """Settle an actual stopped request exactly once even without room to prepare."""
        f = self.enroll(60)
        token = self.preview()
        with patch.object(PersonalWorkers, 'finish', side_effect=OSError('interrupted accounting')):
            self.blocked(self.apply(token), 'PERSONAL_STATE_OR_AUTHORITY_UNVERIFIED')
        stopped, = self.reopen().workers.records()
        self.assertEqual(stopped['phase'], 'STOPPED')
        fill_archive(f.c.track, 64)
        before = snapshot(self.archive)
        f.now += 1
        self.blocked(self.resume())
        settlement = self.accounted()
        self.assertEqual(settlement[0]['request'], stopped['request'])
        self.blocked(self.resume())
        self.assertEqual(self.accounted(), settlement)
        self.assertEqual(snapshot(self.archive), before)

    def test_composed_run_rechecks_after_scope_construction(self):
        """Advance takes the same fresh Worker gate and never mutates the forge."""
        f = self.enroll(60, family='codex')
        p = f.personal.plan
        target = GitHubTarget(f.rid, p['repository']['node_id'], 17, *f.name.split('/'), p['feature']['branch'])
        f.http = TrackTransport(f, f.store, target)
        terms = ('--allow-operation', 'RUN', '--stop-after', 'RUN')
        proposal, code = self.command('advance-preview', *terms)
        self.assertEqual((code, proposal['status']), (0, 'ADVANCE_PROPOSED'), proposal)
        extra = fill_archive(f.c.track, 63)
        full = snapshot(self.archive)
        self.blocked(self.command('advance-preview', *terms))
        self.unstarted(full)
        held = extra.rename(f.base / 'extra')
        context = PersonalCoordinator.scope_context

        def consume_slot(c):
            material = context(c)
            held.rename(extra)
            return material

        with patch.object(PersonalCoordinator, 'scope_context', consume_slot):
            self.blocked(self.command('advance', *terms, '--reviewed', proposal['approval'], '--authorize-execution'))
        self.unstarted(full)
        self.assertFalse(f.http.effects)

    def check_decision_sizes(self):
        """A changed contract fixes new governing reads even when the seed had none."""
        from adp.discovery import complete_snapshot
        from adp.discovery_github import Response
        from adp.discovery_schema import key as identity_key
        from adp.guard_types import data
        from adp.ticket_types import OriginalTicket
        from discovery_fixtures import discover, issue
        seed, _ = discover([issue(1), issue(2)], task=1)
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
        selected, other = current.issues
        self.assertTrue(complete_snapshot(current, (selected.identity,)))
        self.assertEqual(len(selected.comments), 4)
        self.assertEqual(len(selected.relations), 3)
        original = OriginalTicket(current.repository, selected, current.observed_at)
        projected = preparation._minimum_snapshot(original, dict(snapshot=data(seed), contract_policy={}), None)
        self.assertCountEqual(projected.issues[0].relations, selected.relations)
        from adp.discovery_schema import referenced_decisions
        self.assertEqual(referenced_decisions(projected.issues[0]), referenced_decisions(selected))
        self.assertEqual({c.source for c in projected.issues[0].comments if c.source != '?'},
            {c.source for c in selected.comments if c.source != url + '1#issuecomment-77'})
        self.assertEqual([c.id for c in projected.issues[0].comments if c.source == '?'], ['77'])
        # Other inventory can disappear. All selected decision and native
        # dependency routes in this fixture have fixed names and sources.
        expected = {c.name: c.source for c in current.coverage if identity_key(other.identity) not in c.name}
        self.assertEqual({c.name: c.source for c in projected.coverage}, expected)
        self.assertLessEqual(len(encode(data(projected))), len(encode(data(replace(current, issues=(selected,))))))

    def check_local_decisions(self):
        """Identical prose cannot reduce three governing URLs to one Text."""
        from adp.discovery import complete_snapshot
        from adp.discovery_github import Response, minimum_decision_texts
        from adp.discovery_schema import referenced_decisions
        from adp.guard_types import data
        from adp.ticket_types import OriginalTicket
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
                # With no extra native links the final direct URL survives.
                texts = tuple(minimum_decision_texts(selected, referenced_decisions(selected), terminal=max(refs)))
                self.assertCountEqual([c.source for c in texts], [c.source for c in selected.comments])
                self.assertEqual(referenced_decisions(replace(selected, comments=texts)), referenced_decisions(selected))

        def width(snapshot):
            return len(encode((data(snapshot), data(snapshot.issues[0])), tickets.MAX_ARTIFACT))

        # Either the final direct comment survives and its link is read,
        # or a further native read displaced it. Even paired aliases need
        # room for the last native source.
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
                    # Enough inferred edges to make the paired alias
                    # cheaper than retaining the canonical direct source.
                    for row in rows:
                        row['body'] = 'See #3 #4 #5 #6'
                material, _ = discover([issue(2, body=body)], task=2, changed=reads)
                selected, = material.issues
                self.assertTrue(complete_snapshot(material, (selected.identity,)))
                self.assertEqual(len(referenced_decisions(selected)), 2)
                original = OriginalTicket(material.repository, selected, material.observed_at)
                projected = preparation._minimum_snapshot(original, dict(snapshot=data(material), contract_policy={}), None)
                # Two receipts per native read. The paired representation
                # needs a third read to displace the final direct source.
                self.assertEqual(sum(':decision-comment:' in c.name for c in projected.coverage), 4 if chain else 6)
                comments = projected.issues[0].comments
                self.assertTrue(any(c.source.startswith('https://github.com/') for c in comments))
                if not chain:
                    paired, = comments
                    self.assertTrue(paired.source.endswith(('#issuecomment-77', '#issuecomment-78')))
                self.assertLessEqual(width(projected), width(material))

        f = self.enroll(10, local_comments=True)
        original, bundle, selection, view, packet, exact = self.healthy_pair()
        self.assertLess(len(f.requests[0].prompt.encode()), 32768)
        selected = original.issue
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
            projected = preparation._minimum_snapshot(replace(original, issue=other), bundle, selection)
            self.assertEqual(projected, preparation._minimum_snapshot(original, bundle, selection))
            self.assertLessEqual(width(projected), width(replace(material, repository=original.repository)))

        # Reconstruct the one-Text R1 mistake from the actual pair with F3
        # already fixed. Leave room for just one extra minimal Text, even
        # though the snapshot and candidate must both pay for the evidence.
        first = dict(current['comments'][0], id='?', updated_at='?')
        current['comments'] = [first]
        current['relations'] = [r for r in current['relations'] if r not in edges or r['source'] == refs[0] + ':4']
        free = len(encode(view, tickets.MAX_ARTIFACT)) + packet + len(encode(dict(first, source='?')))
        estimate, _ = preparation.minimum_outputs(original, bundle, selection,
            expires_at=f.personal.plan['window']['expires_at'])
        minimum = len(encode(estimate, tickets.MAX_ARTIFACT)) + packet
        self.assertLess(free, minimum)
        self.assertLess(minimum, exact)
        projected, = estimate['track']['snapshots'][0]['issues']
        self.assertEqual(projected, estimate['track']['candidates'][0]['issue'])
        self.assertGreaterEqual(len(projected['comments']), 2)
        self.doCleanups()

        self.enroll(10, family='codex', local_comments=True)
        token = self.preview()
        leave = self.byte_room(free)
        evidence = leave(free)
        self.refuse_bytes(evidence)
        self.refuse_bytes(evidence, token=token)
        self.doCleanups()

    def healthy_pair(self):
        """Derive costs from the actual writer, independently of admission."""
        from adp.discovery_schema import key as identity_key, typed
        from adp.ticket_types import OriginalTicket
        track = self.reopen().track
        bundle = preparation.semantic_bundle(track)
        selected, = (typed(OriginalTicket, o) for o in bundle['originals'])
        self.assertEqual(track.archive.reference(selected), bundle['scope']['original_reference'])
        self.assertEqual(selected.observed_at, self.f.now)
        result = self.apply(self.preview())
        self.completed(result, (self.reopen().original_approval(), None, None), records=14)
        prep, packet = (next(self.archive.glob(name + '-*.json')).read_bytes() for name in ('preparation', 'packet'))
        view = json.loads(prep)
        candidate, = view['track']['candidates']
        snap, = view['track']['snapshots']
        from adp.discovery import complete_snapshot
        from adp.discovery_types import Snapshot
        self.assertTrue(complete_snapshot(typed(Snapshot, snap), (selected.issue.identity,)))
        issue, = snap['issues']
        self.assertEqual(issue, candidate['issue'])
        # Keep the actual nested receipts, complete selected coverage and
        # packet. Remove incidental inventory and minimize mutable metadata.
        prefix = 'issue:' + identity_key(selected.issue.identity) + ':'
        snap['coverage'] = [c for c in snap['coverage']
            if not c['name'].startswith('issue:') or c['name'].startswith(prefix)]
        snap['observed_at'] = 0
        issue.update(labels=[], authors=['github-user:?'], updated_at='?', state_reason='?')
        candidate['issue'] = issue
        expiry = self.f.personal.plan['window']['expires_at']
        for review in (view['review'], candidate['reviews'][0]):
            self.assertEqual(review['expires_at'], expiry)
            review['observed_at'] = 0
        return selected, bundle, track.selection, view, len(packet), len(prep) + len(packet)

    def byte_room(self, free):
        """Leave exactly the requested headroom using authentic predecessor copies."""
        from test_ticket_capacity import byte_record, fill_bytes, size
        track = self.reopen().track
        issue = next(o.issue for o in track.originals.values() if o.issue.number == 1)
        seed = track.seed()
        extra, amount = fill_bytes(track.archive, seed, issue, tickets.MAX_ARCHIVE - size(self.archive) - free)
        self.assertLess(len(list(self.archive.glob('*.json'))), 62)

        def leave(remaining):
            nonlocal extra
            if remaining != tickets.MAX_ARCHIVE - size(self.archive):
                extra.rename(self.f.base / extra.name)
                extra = byte_record(track.archive, seed, issue, 1, amount + free - remaining)
            self.assertEqual(size(self.archive), 16 * 1024 * 1024 - remaining)
            return snapshot(self.archive)

        return leave

    def refuse_bytes(self, evidence, *, token=None):
        """No proposed approval, request, ordinal, active Guard or pair on a known shortage."""
        reason = 'TICKET_BYTE_CAPACITY_EXHAUSTED'
        if token is None:
            before = self.f.personal.memory().inspect()
            self.blocked(self.command('preview', '--for-operation', 'run'), reason, stage='ENROLLED')
            self.assertEqual(self.f.personal.memory().inspect(), before)
        else:
            self.blocked(self.apply(token), reason, stage='SCOPE')
        self.unstarted(evidence, approved=token is not None)

    def test_byte_shortage_with_file_headroom(self):
        """Both expiries are mandatory. Only a genuine late loss may spend the Reviewer."""
        from test_ticket_capacity import size
        self.check_decision_sizes()
        self.check_local_decisions()
        self.enroll(10)
        selected, bundle, selection, view, packet, exact = self.healthy_pair()
        scope = bundle['scope']
        fragment = len(encode({'original_reference': scope['original_reference'], 'scope': scope}))
        fragment += len(encode({k: scope[k] for k in ('original_reference', 'goal', 'clauses',
            'allowed_paths', 'checks', 'dependencies')}))
        expiry = self.f.personal.plan['window']['expires_at']
        fixed = len(encode(view, tickets.MAX_ARTIFACT)) + packet
        estimate, proposed = preparation.minimum_outputs(selected, bundle, selection, expires_at=expiry)
        self.assertEqual((len(encode(estimate, tickets.MAX_ARTIFACT)), len(encode(proposed))), (fixed - packet, packet))
        # A future observation can move, but the one-hour freshness
        # rule bounds its width in the snapshot and both review records.
        epoch = 1_700_002_800
        later, _ = preparation.minimum_outputs(selected, bundle, selection, expires_at=epoch)
        self.assertEqual([later['review']['observed_at'], later['track']['snapshots'][0]['observed_at'],
            later['track']['candidates'][0]['reviews'][0]['observed_at']], [epoch - 3600] * 3)
        for review in (view['review'], view['track']['candidates'][0]['reviews'][0]):
            review['expires_at'] = 0  # Reconstruct the defective R1 projection only.
        old = len(encode(view, tickets.MAX_ARTIFACT)) + packet
        self.assertLess(fragment, old)
        self.assertLess(old + 1, fixed)
        self.assertLess(fixed, exact)
        self.doCleanups()

        f = self.enroll(10)
        token = self.preview()
        leave = self.byte_room(1)
        for free in (1, fragment, old + 1, fixed - 1, old):
            with self.subTest(free=free):
                evidence = leave(free)
                self.refuse_bytes(evidence)
        self.refuse_bytes(evidence, token=token)
        # Recheck the fragment regression on the same owned, unstarted child.
        leave(exact)
        token = self.preview()
        self.refuse_bytes(leave(fragment), token=token)

        # The real pair fits when dispatch begins. Lose exactly one byte
        # during review, then restore capacity for the cold retained judgment.
        leave(exact)
        token = self.preview()
        dispatch = f.runtime.dispatch.side_effect
        losses = []

        def lose(request):
            self.assertEqual(size(self.archive), tickets.MAX_ARCHIVE - exact)
            losses.append(leave(exact - 1))
            return dispatch(request)

        with patch.object(f.runtime, 'dispatch', side_effect=lose):
            self.blocked(self.apply(token), 'TICKET_BYTE_CAPACITY_EXHAUSTED', stage='FEATURE')
        settlement = self.accounted()
        self.assertEqual(losses, [snapshot(self.archive)])
        leave(exact)
        self.completed(self.resume(), settlement, records=34)
        self.assertEqual(size(self.archive), tickets.MAX_ARCHIVE)
        self.doCleanups()

        # A prospective 60-second grant can have a two-digit expiry.
        # Apply knows the actual four-digit value even before allocating.
        self.enroll(10, recoverable=True, family='codex', seconds=60)
        token = self.preview()
        leave = self.byte_room(old + 1)
        evidence = leave(old + 1)
        self.refuse_bytes(evidence)
        self.refuse_bytes(evidence, token=token)
        evidence = leave(fixed - 1)
        self.assertEqual(self.preview(), token)
        self.refuse_bytes(evidence, token=token)
        self.assertEqual(self.reopen().personal.grant['expires_at'], self.f.now + 60)
        leave(exact)
        response = self.apply(token)
        self.completed(response, (self.reopen().original_approval(), None, None), records=34)
        self.assertEqual(size(self.archive), tickets.MAX_ARCHIVE)

    def test_settled_nonlaunch_needs_capacity_for_a_successor(self):
        """Expiry after allocation spends one ordinal. A later shortage cannot spend another."""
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
        fill_archive(f.c.track, 63)
        full = snapshot(self.archive)
        self.blocked(self.command('preview', '--for-operation', 'run'))
        self.blocked(self.apply(token))
        c = self.reopen()
        self.assertEqual(c.workers.records(), [failed])
        self.assertEqual(c.workers.role_usage()['scope_reviewers'], 0)
        self.assertEqual(c.memory.inspect()['state']['assignment_sequence'], 1)
        self.assertEqual(snapshot(self.archive), full)
        f.runtime.dispatch.assert_not_called()
