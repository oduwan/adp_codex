"""Ordinary CLI construction over disposable real Git/M1/M2; no live access."""
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from adp.cli import parser
from adp.discovery_github import Response
from adp.personal_cli import run
from adp.personal_storage import load_state
from personal_fixtures import NativePersonalReads
from personal_track_fixtures import TrackFixture
import test_current_track as current_track


class CurrentNextCLITests(TrackFixture):
    add_native = current_track.CurrentTrackTests.add_native

    def settled(self, required):
        self.choices = replace(self.choices, github_ci=required)
        self.enroll_track()
        self.future = self.add_native(4)
        _, token = self.c.invocation('cancel')
        self.c.run(reviewed=token, authorized=True, operation='cancel')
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

    def cli(self, action, *, required=None, reviewed=None, setup=None, authorize=False, family='personal'):
        words = [family, action]
        if family == 'codex':
            words += ['--personal']
        words += ['--repo', str(self.a), '--remote', 'forge', '--directory', str(self.personal.directory),
            '--next-issue', '4', '--path', 'product', '--feature-branch', 'work/issue-4']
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
