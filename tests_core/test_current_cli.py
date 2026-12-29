"""Ordinary CLI construction over disposable real Git/M1/M2; no live access."""
from dataclasses import replace
import json
from pathlib import Path
from unittest.mock import patch

import adp.personal_track as track
from adp.cli import parser
from adp.discovery_github import Response
from adp.personal_cli import run
from adp.personal_storage import load_state
from personal_fixtures import NativePersonalReads
from personal_track_fixtures import TrackFixture
import test_current_track as current_track


class CurrentNextCLITests(TrackFixture):
    add_native = current_track.CurrentTrackTests.add_native

    def settled(self, required, *, operation='cancel'):
        self.choices = replace(self.choices, github_ci=required)
        self.enroll_track()
        self.future = self.add_native(4)
        _, token = self.c.invocation(operation)
        self.c.run(reviewed=token, authorized=True, operation=operation)
        self.assertFalse((self.personal.state / 'product.json').exists())
        self.assertEqual(self.requests, [])
        self.native = NativePersonalReads(self)
        self.native_calls = []
        get = self.native.get
        def observed(path, *, seconds):
            self.native_calls.append(path)
            return get(path, seconds=seconds)
        self.native.get = observed
        self.read_factory = patch('adp.personal_cli.PersonalGitHubRead', return_value=self.transport).start()
        self.ci_factory = patch('adp.personal_cli.GitHubValidationHTTP', return_value=self.native).start()
        patch('adp.personal_cli.discovery_token', return_value='controlled-token').start()
        self.no_product = patch('adp.personal_track_cli.PersonalProduct',
            side_effect=AssertionError('NEXT must not construct Product')).start()
        self.no_report = patch('adp.personal_track_cli.PersonalReport',
            side_effect=AssertionError('Cancellation needs no REPORT')).start()

    def cli(self, action, *, required=None, reviewed=None, setup=None, authorize=False, family='personal', seconds=None):
        words = [family, action]
        if family == 'codex':
            words += ['--personal']
        words += ['--repo', str(self.a), '--remote', 'forge', '--directory', str(self.personal.directory),
            '--next-issue', '4', '--path', 'product', '--feature-branch', 'work/issue-4']
        if seconds is not None:
            words += ['--seconds', str(seconds)]
        if required is not None:
            words += ['--github-ci' if required else '--no-github-ci']
        if required:
            words += ['--check', 'unit', '--accept-native-job-records']
        if reviewed is not None:
            words += ['--reviewed', reviewed]
        if setup is not None:
            words += ['--setup-approved', setup]
        if authorize:
            words += ['--authorize-memory-write']
        # Deliberately no transport/ci_transport/publication_transport injection.
        return run(parser().parse_args(words), runtime=self.runtime, clock=lambda: self.now)

    def successor(self, required):
        self.settled(required)
        canonical = self.c.memory.inspect()
        witness = self.personal.intent
        proposed, code = self.cli('next-preview', required=required)
        self.assertEqual((code, proposed['status']), (0, 'NEXT_PROPOSED'))
        self.assertEqual((proposed['controller']['proposal'], proposed['controller']['next_step']),
            (True, 'REVIEW_SUCCESSOR_SCOPE'))
        self.assertEqual(proposed['result']['plan']['issue'], 4)
        self.assertEqual(proposed['result']['plan']['check_requirements'], 'PRESENT' if required else 'NOT_REQUIRED')
        setup = proposed['setup_approval']
        self.assertEqual(self.c.memory.inspect(), canonical)
        self.assertEqual(self.requests, [])
        self.assertEqual(self.read_factory.call_count, 1)
        self.assertEqual(self.ci_factory.call_count, 1)
        self.assertEqual(self.read_factory.call_args.kwargs['runtime_settings'].limits.values(),
            {'request_timeout_seconds': 10, 'operation_timeout_seconds': 150, 'request_limit': 128})
        if required:
            self.assertTrue(any('/check-runs?' in p for p in self.native_calls))
        else:
            self.assertEqual(self.native_calls, [])
        body = self.future['body']
        self.future['body'] += ' Additional current acceptance criterion.'
        stale, code = self.cli('next', required=required, reviewed=proposed['approval'], setup=setup, authorize=True)
        self.assertEqual(code, 4)
        self.assertTrue(stale['blockers'])
        self.assertEqual(self.c.memory.inspect(), canonical)
        self.assertEqual(self.requests, [])
        self.future['body'] = body  # Controlled fixture restores its injected edit.
        wrong, code = self.cli('next', required=required, reviewed='wrong-exact-next-consent', setup=setup, authorize=True)
        self.assertEqual(code, 4)
        self.assertTrue(wrong['blockers'])
        self.assertEqual(self.c.memory.inspect(), canonical)
        enrolled, code = self.cli('next', required=required, reviewed=proposed['approval'], setup=setup,
            authorize=True, family='codex')
        self.assertEqual((code, enrolled['status']), (0, 'NEXT_ENROLLED_SCOPE_REVIEW_REQUIRED'))
        self.assertEqual((enrolled['controller']['proposal'], enrolled['controller']['next_step']),
            (False, 'REVIEW_RUN_PREVIEW'))
        child = load_state(Path(enrolled['result']['directory']))
        self.assertEqual(child.plan['check_requirements'], 'PRESENT' if required else 'NOT_REQUIRED')
        self.assertTrue(child.memory().inspect()['local_owner'])
        self.assertFalse(self.c.memory.inspect()['local_owner'])
        self.assertFalse((child.state / 'run.json').exists())
        self.assertFalse(list((child.state / 'workers').glob('*.json')))
        self.assertEqual(self.requests, [])
        self.assertEqual(self.personal.intent, witness)
        self.no_product.assert_not_called()
        self.no_report.assert_not_called()

    def test_default_next_cli_cancelled_predecessor_required_ci(self):
        self.successor(True)

    def test_default_next_cli_cancelled_predecessor_ci_off(self):
        self.successor(False)

    def test_default_next_required_native_read_failure_preserves_cause_and_owner(self):
        self.settled(False)
        self.transport.account = Response(403, None)
        canonical = self.c.memory.inspect()
        report, code = self.cli('next-preview', required=False)
        self.assertEqual(code, 4)
        self.assertEqual(report['blockers'][0]['code'], 'OWNERSHIP_UNAVAILABLE')
        self.assertEqual(self.c.memory.inspect(), canonical)
        self.assertEqual(self.requests, [])
        self.assertEqual(self.native_calls, [])

    def window(self, seconds):
        proposal, code = self.cli('next-preview', required=False, seconds=seconds)
        self.assertEqual((code, proposal['status']), (0, 'NEXT_PROPOSED'))
        plan = proposal['result']['plan']
        self.assertEqual((plan['issue'], plan['window']['expires_at']), (4, self.now + seconds))
        return plan, dict(required=False, reviewed=proposal['approval'], setup=proposal['setup_approval'],
            authorize=True, seconds=seconds)

    def test_refused_duration_or_expiry_cannot_reserve_a_fresh_window(self):
        """A changed choice or UTC at the write boundary leaves Issue 4 free for immediate review."""
        self.settled(False)
        plan, apply = self.window(1800)
        intent = self.personal.state / 'next-intent.json'
        parent = self.c.memory.inspect()
        def refused(**options):
            result, code = self.cli('next', **options)
            self.assertEqual((code, result['status']), (4, 'BLOCKED'))
            self.assertEqual(self.c.memory.inspect(), parent)
            self.assertFalse(intent.exists())
            self.assertFalse(Path(plan['effects']['directory']).exists())
            self.assertFalse(Path(plan['effects']['marker']).exists())
            self.assertEqual(len(self.c.track.links()), 1)
            self.assertEqual(len(list((self.c.track.root / 'admissions').glob('*.json'))), 1)
            self.assertEqual(self.requests, [])
            self.assertEqual(self.all_comments, [])

        for changed in (900, 2400):
            refused(**{**apply, 'seconds': changed})
            self.window(changed)
        short, early = self.window(60)
        self.now = short['window']['expires_at']
        refused(**early)
        plan, apply = self.window(60)
        preview = track.PersonalTrack.next_preview
        def expire(owner, *args, **kwargs):
            proposal = preview(owner, *args, **kwargs)
            self.assertEqual(proposal['approval'], apply['reviewed'])
            self.now = plan['window']['expires_at']
            return proposal
        with patch.object(track.PersonalTrack, 'next_preview', expire):
            refused(**apply)
        self.assertEqual(self.now, plan['window']['expires_at'])
        self.assertLess(self.now, self.personal.plan['window']['expires_at'])
        self.window(60)

    def interrupted_window(self, operation, *, released):
        self.settled(False, operation=operation)
        plan, apply = self.window(60)
        intent = self.personal.state / 'next-intent.json'
        parent = self.c.memory.inspect()
        immutable = track.immutable
        def interrupt(path, row):
            immutable(path, row)
            if path == intent:
                raise OSError('Interrupted after durable NEXT consent')
        stop = (patch.object(track, 'apply_personal', side_effect=OSError('Interrupted after release'))
                if released else patch.object(track, 'immutable', interrupt))
        with stop:
            result, code = self.cli('next', **apply)
        self.assertEqual((code, result['status']), (4, 'BLOCKED'))
        original = intent.read_bytes()
        self.assertEqual(json.loads(original)['view']['parent_checkpoint'], parent['checkpoint'])
        stopped = self.c.memory.inspect()
        if released:
            self.assertIsNone(stopped['state']['owner'])
        else:
            self.assertEqual(stopped, parent)
            self.assertTrue(stopped['local_owner'])
        self.assertFalse(Path(plan['effects']['directory']).exists())
        self.assertEqual(len(self.c.track.links()), 1)
        self.assertEqual(self.requests, [])
        self.now = plan['window']['expires_at'] + 1
        self.assertLess(self.now, self.personal.plan['window']['expires_at'])
        proposal, code = self.cli('next-preview', required=False, seconds=60)
        self.assertEqual((code, proposal['status']), (0, 'NEXT_PROPOSED_RETAINED'))
        self.assertEqual((proposal['approval'], proposal['setup_approval']), (apply['reviewed'], apply['setup']))
        self.assertEqual(self.c.memory.inspect(), stopped)
        result, code = self.cli('next', **apply)
        self.assertEqual((code, result['status']), (0, 'NEXT_ENROLLED_SCOPE_REVIEW_REQUIRED'))
        child = load_state(Path(result['result']['directory']))
        self.assertEqual(child.admission_plan, plan)
        state = child.memory().inspect()
        self.assertTrue(state['local_owner'])
        self.assertEqual(state['state']['generation'], 1)
        self.assertFalse(state['tasks'])
        self.assertIsNone(state['state']['execution'].get('personal_grant'))
        after = self.c.memory.inspect()
        self.assertIsNone(after['state']['owner'])
        if released:
            self.assertEqual(after, stopped)
        self.assertEqual((after['tasks'], after['state']['progress_guard']),
            (parent['tasks'], parent['state']['progress_guard']))
        result, code = self.cli('next', **apply)
        self.assertEqual((code, result['status']), (0, 'NEXT_ALREADY_ENROLLED'))
        self.assertEqual(self.c.memory.inspect(), after)
        self.assertEqual(child.memory().inspect(), state)
        self.assertEqual(intent.read_bytes(), original)
        self.assertEqual(len(self.c.track.links()), 2)
        self.assertEqual((self.requests, self.all_comments), ([], []))

    def test_cancelled_parent_finishes_only_the_admitted_window_after_expiry(self):
        self.interrupted_window('cancel', released=False)

    def test_superseded_parent_stays_released_during_late_original_attachment(self):
        self.interrupted_window('supersede', released=True)

    def test_cancelled_parent_rechecks_successor_at_handoff(self):
        """A child that loses ownership during disposition settlement must keep the parent in place."""
        self.settled(False)
        plan, apply = self.window(1800)
        parent = self.c.memory.inspect()
        close = type(self.c).close_task_clock
        staged = []

        def finish(c):
            close(c)
            record = c.track.next_record()
            view = record['view']
            self.assertEqual((view['plan'], view['parent_checkpoint']), (plan, parent['checkpoint']))
            link = {'schema_version': 1, 'root': str(c.track.root), 'index': view['index'],
                'identity': view['original']['identity'], 'directory': plan['effects']['directory'],
                'setup': record['setup'], 'snapshot': track.digest(view['snapshot']), 'parent': view['parent']}
            child = track.apply_personal(plan, view['original'], view['governance'], approved=record['setup'],
                authorized=True, transport=self.transport, clock=lambda: self.now, _track_link=link)
            self.assertEqual(child.intent['phase'], 'ENROLLED')
            child.memory().handoff()
            staged.append(child)

        with patch.object(type(self.c), 'close_task_clock', finish):
            answer, code = self.cli('next', **apply)
        self.assertEqual(len(staged), 1)
        self.assertEqual((code, answer['status']), (4, 'BLOCKED'), answer)
        self.assertIsNone(staged[0].memory().inspect()['state']['owner'])
        self.assertEqual(self.c.memory.inspect(), parent)
        self.assertEqual((len(self.c.track.links()), self.requests, self.all_comments), (1, [], []))
        self.no_report.assert_not_called()

    def test_release_reader_requires_complete_direct_edges_without_target_reads(self):
        """Page order is incidental. An unavailable second page cannot establish an empty remainder."""
        from adp.errors import ADPError
        from adp.personal_discovery import PersonalGitHubDiscoveryAdapter
        reader = PersonalGitHubDiscoveryAdapter(self.name, self.transport, per_page=2)
        route = self.prefix + '/issues/4/dependencies/blocked_by?per_page=2&page='
        rows = self.transport.api.responses
        first, second = [rows[self.prefix + '/issues/' + str(n)].body for n in (1, 2)]
        rows[route + '1'] = Response(200, [second, first])
        rows[route + '2'] = Response(200, [])
        expected = reader.direct_blockers(4)
        self.assertEqual({t.number for t in expected}, {1, 2})
        rows[route + '1'] = Response(200, [first, second])
        self.assertEqual(reader.direct_blockers(4), expected)
        rows[route + '2'] = Response(403, None)
        with self.assertRaisesRegex(ADPError, 'direct blockers'):
            reader.direct_blockers(4)
        self.assertEqual(self.transport.calls, [route + '1', route + '2'] * 3)
