"""Ordinary CLI construction over disposable real Git/M1/M2; no live access."""
from dataclasses import replace
import json
from pathlib import Path
from unittest.mock import patch

import adp.personal_enrollment as enrollment
import adp.personal_track as track
from adp.cli import parser
from adp.discovery_github import Response
from adp.errors import ADPError
from adp.memory import Memory
from adp.personal_cli import run
from adp.personal_storage import load_state
from adp.schema import encode
from personal_fixtures import NativePersonalReads
from personal_track_fixtures import TrackFixture
from test_config import snapshot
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
        self.assertIn('Release the settled old owner', proposed['result']['effects'])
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

    def interrupt_transfer(self, operation, *, released):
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
        return plan, apply, intent, original, parent, stopped

    def test_retained_original_must_match_before_disposition_handoff(self):
        """A conflicting plan or first archive witness must not release a cancelled parent."""
        plan, apply, path, original, parent, _ = self.interrupt_transfer('cancel', released=False)
        directory = Path(plan['effects']['directory'])
        record = json.loads(original)
        self.assertEqual((record['approval'], record['setup']), (apply['reviewed'], apply['setup']))
        self.assertEqual(plan['original_digest'], track.digest(record['view']['original']))
        view = record['view']
        disputed = json.loads(original)['view']
        selected, = (i for i in disputed['snapshot']['issues'] if i['number'] == plan['issue'])
        self.assertEqual(selected, view['original'])
        self.assertNotIn(track.typed(track.Identity, selected['identity']), self.c.track.originals)
        selected['revision'] = track.digest('different revision')
        self.assertNotEqual(selected, view['original'])
        # Dropping an explicit default leaves the decoded Issue unchanged
        # but would give the attachment a different snapshot identity.
        omissions = []
        for number in (4, 2):
            incomplete = json.loads(original)['view']
            saved = incomplete['snapshot']
            issue, = (i for i in saved['issues'] if i['number'] == number)
            if number == 4:
                self.assertTrue(issue['labels'])
                self.assertIs(issue.pop('labels_observed'), True)
            else:
                self.assertIsNone(issue.pop('milestone'))
            expanded = track.typed(track.Snapshot, saved)
            self.assertEqual(track.data(expanded), view['snapshot'])
            self.assertNotEqual(track.digest(saved), track.digest(expanded))
            omissions.append(incomplete)
        before = snapshot(self.c.track.root), len(self.transport.calls)
        with patch.object(Memory, 'handoff', autospec=True, side_effect=Memory.handoff) as release:
            for bad in (dict(view, plan=dict(plan, original_digest=track.digest('different'))),
                        dict(view, plan=dict(plan, discovery_digest='invalid')), disputed, *omissions):
                self.assertEqual(track.approval(bad['plan']), apply['setup'])
                changed = encode(dict(record, view=bad))
                path.write_bytes(changed)
                for action, options in [('next-preview', dict(required=False, seconds=60)),
                                        ('next', apply), ('next', dict(apply, family='codex'))]:
                    result, code = self.cli(action, **options)
                    self.assertEqual((code, result['status'], result['controller']['proposal']), (4, 'BLOCKED', False))
                    self.assertFalse(result.get('approval') or result.get('setup_approval'))
                    self.assertEqual(self.c.memory.inspect(), parent)
                    self.assertEqual(path.read_bytes(), changed)
                    self.assertEqual((snapshot(self.c.track.root), len(self.transport.calls)), before)
                    self.assertFalse(directory.exists() or Path(plan['effects']['marker']).exists() or self.requests)
                    release.assert_not_called()
            path.write_bytes(original)
            for status in ('NEXT_ENROLLED_SCOPE_REVIEW_REQUIRED', 'NEXT_ALREADY_ENROLLED'):
                result, code = self.cli('next', **apply)
                self.assertEqual((code, result['status'], release.call_count), (0, status, 1))
                child = load_state(directory)
                self.assertEqual(child.admission_plan, plan)
                observed = child.memory().inspect()
                self.assertTrue(observed['local_owner'])
                self.assertEqual((observed['state']['generation'], observed['tasks'], child.grant), (1, {}, None))
                self.assertEqual(tuple(map(len, self.shared_evidence())), (2, 2))
                self.assertFalse(self.requests or self.all_comments)

    def test_retired_next_cannot_release_or_offer_consent(self):
        """A valid old digest with no readiness field cannot resume a current transfer."""
        plan, apply, path, original, parent, _ = self.interrupt_transfer('cancel', released=False)
        view = json.loads(original)['view']
        view.pop('readiness_reviews')
        old = 'personal-next:' + track.digest({**view, 'snapshot': {**view['snapshot'], 'observed_at': 0}})
        changed = encode(dict(json.loads(original), view=view, approval=old))
        path.write_bytes(changed)
        before = snapshot(self.c.track.root), len(self.transport.calls)
        for action, options in [('next-preview', {}), ('next', dict(apply, reviewed=old)), ('next', apply)]:
            answer, code = self.cli(action, **options)
            self.assertEqual((code, answer['status']), (4, 'BLOCKED'))
            self.assertFalse(answer.get('approval') or answer.get('setup_approval'))
            self.assertEqual(self.c.memory.inspect(), parent)
            self.assertEqual(path.read_bytes(), changed)
            self.assertEqual((snapshot(self.c.track.root), len(self.transport.calls)), before)
            self.assertFalse(self.requests or Path(plan['effects']['directory']).exists())
        path.write_bytes(original)
        self.assertEqual(self.cli('next', **apply)[0]['status'], 'NEXT_ENROLLED_SCOPE_REVIEW_REQUIRED')

    def test_parent_consent_survives_both_shared_write_boundaries(self):
        """Consent lost after release blocks each pending write. Only exact restoration resumes."""
        self.settled(False, operation='supersede')
        plan, apply = self.window(1800)
        root = self.c.track.root
        path = self.personal.state / 'next-intent.json'
        setup, immutable = track.apply_personal, track.immutable
        saved = []
        def dispute():
            saved.append(path.read_bytes())
            path.write_bytes(encode(dict(json.loads(saved[-1]), approval='disputed')))
        def after_setup(*args, **kwargs):
            result = setup(*args, **kwargs)
            dispute()
            return result
        def after_admission(target, row):
            immutable(target, row)
            if target.parent == root / 'admissions':
                dispute()
        before = self.c.memory.inspect()
        for count, hook in enumerate((patch.object(track, 'apply_personal', after_setup),
                                      patch.object(track, 'immutable', after_admission)), 1):
            with hook:
                result, code = self.cli('next', **apply)
            self.assertEqual((code, result['status']), (4, 'BLOCKED'))
            self.assertEqual(saved, [saved[0]] * count)
            self.assertEqual(json.loads(path.read_bytes())['approval'], 'disputed')
            self.assertEqual(len(list((root / 'admissions').glob('*.json'))), count)
            self.assertEqual(len(list((root / 'links').glob('*.json'))), 1)
            child = load_state(Path(plan['effects']['directory']))
            self.assertEqual(child.intent['phase'], 'ENROLLED')
            released = self.c.memory.inspect()
            self.assertEqual(released['state'], {**before['state'], 'owner': None,
                'revision': before['state']['revision'] + 1})
            observed = child.memory().inspect()
            self.assertTrue(observed['local_owner'])
            self.assertEqual((observed['state']['generation'], observed['tasks'], child.grant), (1, {}, None))
            self.assertEqual(self.cli('next', **apply)[1], 4)
            self.assertEqual((self.c.memory.inspect(), child.memory().inspect()), (released, observed))
            path.write_bytes(saved[0])
        for status in ('NEXT_ENROLLED_SCOPE_REVIEW_REQUIRED', 'NEXT_ALREADY_ENROLLED'):
            result, code = self.cli('next', **apply)
            self.assertEqual((code, result['status']), (0, status))
            self.assertEqual((self.c.memory.inspect(), child.memory().inspect()), (released, observed))
            self.assertEqual(len(self.c.track.links()), 2)
            self.assertFalse(self.requests)

    def interrupted_window(self, operation, *, released):
        plan, apply, intent, original, parent, stopped = self.interrupt_transfer(operation, released=released)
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

    def test_retained_parent_marker_has_one_type_across_owner_readers(self):
        """A warm owner must reject the same changed proof as a cold enrollment."""
        from adp.personal_continuation import _subject
        self.settled(False)
        path = Path(self.personal.admission_plan['effects']['marker'])
        raw = path.read_bytes()
        before = self.c.memory.inspect()
        for version in (True, 1.0, 2):
            path.write_bytes(encode({**json.loads(raw), 'schema_version': version}))
            self.assertIs(type(json.loads(path.read_bytes())['schema_version']), type(version))
            for observe in (self.c.factual, self.c.live, lambda: load_state(self.personal.directory)):
                with self.assertRaises(ADPError):
                    observe()
            with self.assertRaisesRegex(ADPError, 'Original consent changed'):
                _subject(self.c)
            self.assertEqual(self.c.memory.inspect(), before)
        path.write_bytes(raw)
        self.assertEqual(load_state(self.personal.directory), self.personal)
        for observe in (self.c.factual, self.c.live):
            self.assertEqual(observe(), before)
        with patch.object(self.c.memory, 'observation', side_effect=InterruptedError('past binding')), \
                self.assertRaisesRegex(InterruptedError, 'past binding'):
            _subject(self.c)

    def test_cancelled_parent_needs_exact_empty_admission_history(self):
        self.empty_history('cancel')

    def test_conflicting_shared_evidence_cannot_offer_a_fresh_transfer(self):
        self.settled(False)
        plan, apply = self.window(1800)
        before = self.c.memory.inspect()
        directory = Path(plan['effects']['directory'])
        target = self.c.track.root / 'admissions' / (directory.name + '.json')
        track.immutable(target, self.c.track.admission())
        disputed = self.shared_evidence()
        with patch.object(Memory, 'handoff', side_effect=AssertionError('No handoff')):
            self.assert_next_blocked(*self.cli('next-preview', required=False, seconds=1800))
            self.assert_next_blocked(*self.cli('next', **apply))
        self.assertFalse(directory.exists() or (self.personal.state / 'next-intent.json').exists())
        self.assertEqual((self.c.memory.inspect(), self.shared_evidence()), (before, disputed))
        target.rename(self.base / 'disputed')
        self.window(1800)

    def test_superseded_parent_needs_exact_empty_admission_history(self):
        self.empty_history('supersede')

    def test_dynamic_successor_requires_usable_shared_paths_and_first_witness(self):
        """A new member needs the original ticket copy or its exact interrupted baseline."""
        from adp.discovery_schema import digest, key, typed
        from adp.discovery_types import Identity, Snapshot
        from adp.guard_types import data
        from adp.ticket_types import OriginalTicket
        plan, apply, intent, raw, before, _ = self.interrupt_transfer('cancel', released=False)
        view = json.loads(raw)['view']
        identity = typed(Identity, view['original']['identity'])
        self.assertNotIn(identity, self.c.track.originals)
        seed = typed(Snapshot, view['snapshot'])
        issue, = [i for i in seed.issues if i.identity == identity]
        witness = data(OriginalTicket(seed.repository, issue, seed.observed_at))
        root = self.c.track.root
        baseline = root / 'archive' / ('baseline-' + key(identity) + '.json')
        lock = root / 'archive' / 'lock'
        original = self.shared_evidence()

        def refused():
            contents = snapshot(baseline.parent)
            calls = len(self.transport.calls), len(self.native_calls)
            self.assert_next_blocked(*self.cli('next-preview', required=False, seconds=60))
            self.assert_next_blocked(*self.cli('next', family='codex', **apply))
            self.assertEqual((len(self.transport.calls), len(self.native_calls)), calls)
            self.assertEqual((self.c.memory.inspect(), handoff.call_count, intent.read_bytes()), (before, 0, raw))
            self.assertEqual(self.shared_evidence(), original)
            self.assertEqual(snapshot(baseline.parent), contents)
            self.assertFalse(Path(plan['effects']['directory']).exists() or Path(plan['effects']['marker']).exists())

        with patch.object(Memory, 'handoff', autospec=True, side_effect=Memory.handoff) as handoff:
            for name in ('observations', 'admissions', 'links'):
                folder = root / name
                folder.chmod(0o755)
                refused()
                self.assertEqual(folder.stat().st_mode & 0o777, 0o755)
                folder.chmod(0o700)
            lock.rename(self.base / 'saved-lock')
            lock.mkdir(mode=0o700)
            refused()
            lock.rmdir()
            (self.base / 'saved-lock').rename(lock)
            # A disputed second destination must block even without a baseline.
            from test_ticket_capacity import fill_archive
            fill_archive(self.c.track, 68)
            copy = baseline.parent / ('original-' + digest(witness) + '.json')
            self.assertFalse(baseline.exists() or copy.exists())
            from adp.storage import temporary_slot
            temporary_slot(copy).mkdir()
            refused()
            temporary_slot(copy).rmdir()
            track.immutable(copy, {'disputed': True})
            refused()
            self.assertFalse(baseline.exists())
            copy.rename(self.base / 'disputed-copy')
            wrong = {**witness, 'observed_at': seed.observed_at + 1}
            track.immutable(baseline, wrong)
            refused()
            self.assertEqual(baseline.read_bytes(), encode(wrong))
            baseline.write_bytes(encode(witness))
            self.assertFalse(copy.exists())
            result, code = self.cli('next', **apply)
            self.assertEqual((code, result['status'], handoff.call_count), (0, 'NEXT_ENROLLED_SCOPE_REVIEW_REQUIRED', 1))
            self.assertEqual(copy.read_bytes(), baseline.read_bytes())
            self.assertEqual(self.cli('next', **apply)[0]['status'], 'NEXT_ALREADY_ENROLLED')
            self.assertEqual(handoff.call_count, 1)

        # Issue 4 was first frozen by NEXT, outside the registration index.
        # Opening Issue 5 still needs that copy after Issue 4 is superseded.
        from adp.personal_runner import PersonalCoordinator
        child = load_state(Path(plan['effects']['directory']))
        owner = PersonalCoordinator(child, self.transport, None, clock=lambda: self.now)
        _, token = owner.invocation('supersede')
        owner.run(reviewed=token, authorized=True, operation='supersede')
        self.add_native(5)
        choices = enrollment.PersonalChoices(5, owner.track.next_directory(5), ('product',),
            branch='work/issue-5', github_ci=False)
        proposal = owner.track.next_preview(None, choices)
        consent = dict(reviewed=proposal['approval'], setup_approval=proposal['setup_approval'], authorized=True)
        parent = owner.memory.inspect()
        close = owner.close_task_clock

        def dispute_after_settlement():
            close()
            self.assertEqual(owner.track.next_record()['approval'], proposal['approval'])
            copy.chmod(0o400)

        try:
            with patch.object(owner, 'close_task_clock', dispute_after_settlement):
                with self.assertRaisesRegex(ADPError, 'Unsafe private ticket artifact'):
                    owner.track.next(None, choices, **consent)
            self.assertEqual(copy.stat().st_mode & 0o777, 0o400)
            self.assertEqual(owner.memory.inspect(), parent)
            self.assertFalse(choices.directory.exists())
        finally:
            copy.chmod(0o600)
        self.assertEqual(owner.track.next(None, choices, **consent)['execution'], 'NOT_STARTED')
        self.assertEqual((len(owner.track.links()), self.requests), (3, []))

    def test_staged_admission_must_match_the_actual_index_before_handoff(self):
        """With all other witnesses intact, a wrong but well-formed index must preserve the parent."""
        from adp.discovery_schema import typed
        from adp.discovery_types import Identity, Snapshot
        from adp.personal_runner import PersonalCoordinator
        from adp.personal_track_preparation import unsigned_policy
        plan, apply, intent, raw, before, _ = self.interrupt_transfer('supersede', released=False)
        record = json.loads(raw)
        view, owner = record['view'], self.c.track
        identity = typed(Identity, view['original']['identity'])
        owner.archive.freeze(typed(Snapshot, view['snapshot']), identity)
        track.content(owner.root / 'observations', view['snapshot'])
        child = self.stage_successor(record)
        _, source, claims = unsigned_policy(PersonalCoordinator(child, None, None, clock=lambda: self.now))
        approved = track.successor_admission(owner.root, view, source, claims)
        target = owner.root / 'admissions' / (track.digest(identity) + '.json')
        wrong = {**approved, 'policy_snapshot': {**approved['policy_snapshot'], 'index_digest': '0' * 64}}
        self.assertNotEqual(wrong, approved)
        track.immutable(target, wrong)
        unchanged = self.shared_evidence(), snapshot(child.directory)
        with patch.object(Memory, 'handoff', autospec=True, side_effect=Memory.handoff) as handoff:
            self.assert_next_blocked(*self.cli('next-preview', required=False, seconds=60))
            self.assert_next_blocked(*self.cli('next', **apply))
            self.assertEqual((self.c.memory.inspect(), handoff.call_count, intent.read_bytes()), (before, 0, raw))
            self.assertEqual((self.shared_evidence(), snapshot(child.directory)), unchanged)
            target.write_bytes(encode(approved))
            result, code = self.cli('next', **apply)
            self.assertEqual((code, result['status']), (0, 'NEXT_ENROLLED_SCOPE_REVIEW_REQUIRED'), result)
            self.assertEqual(self.cli('next', **apply)[0]['status'], 'NEXT_ALREADY_ENROLLED')
            self.assertEqual((handoff.call_count, target.read_bytes()), (1, encode(approved)))

    def empty_history(self, operation):
        """An original disposition admits no completion. A changed history cannot authorize reconnect."""
        plan, apply, intent, raw, before, _ = self.interrupt_transfer(operation, released=False)
        link = self.successor_link(json.loads(raw))
        target = self.c.track.root / 'admissions' / (track.digest(link['identity']) + '.json')
        seed = self.c.track.root / 'observations' / (link['snapshot'] + '.json')
        track.immutable(seed, json.loads(raw)['view']['snapshot'])
        with patch.object(Memory, 'handoff', autospec=True, side_effect=Memory.handoff) as handoff:
            track.immutable(target, self.c.track.admission())
            conflict = self.shared_evidence()
            self.assertEqual(self.c.memory.inspect(), before)
            for family in ('personal', 'codex'):
                self.assert_next_blocked(*self.cli('next-preview', family=family, required=False, seconds=60))
                self.assert_next_blocked(*self.cli('next', family=family, **apply))
                self.assertFalse(Path(plan['effects']['directory']).exists())
                self.assertEqual((self.c.memory.inspect(), self.shared_evidence(), handoff.call_count), (before, conflict, 0))
            target.rename(self.base / 'disputed')
            result, code = self.cli('next', **apply)
            self.assertEqual((code, result['status']), (0, 'NEXT_ENROLLED_SCOPE_REVIEW_REQUIRED'), result)
            exact = target.read_bytes()
            self.assertEqual(json.loads(exact)['completions'], [])
            vacant = self.c.memory.inspect()
            self.assertIsNone(vacant['state']['owner'])
            target.write_bytes(encode({**json.loads(exact), 'completions': [link['parent']]}))
            counts = len(self.transport.calls), len(self.native_calls)
            self.assert_next_blocked(*self.cli('next-preview', required=False, seconds=60))
            self.assert_next_blocked(*self.cli('next', **apply))
            target.write_bytes(exact)
            result, code = self.cli('next', family='codex', **apply)
            self.assertEqual((code, result['status']), (0, 'NEXT_ALREADY_ENROLLED'))
            self.assertEqual((len(self.transport.calls), len(self.native_calls)), counts)
            self.assertEqual((self.c.memory.inspect(), intent.read_bytes(), handoff.call_count), (vacant, raw, 1))
            self.assertEqual((self.requests, self.all_comments, self.all_pulls), ([], [], []))

    def test_superseded_parent_stays_released_during_late_original_attachment(self):
        self.interrupted_window('supersede', released=True)

    def successor_link(self, record):
        view = record['view']
        return {'schema_version': 1, 'root': str(self.c.track.root), 'index': view['index'],
            'identity': view['original']['identity'], 'directory': view['plan']['effects']['directory'],
            'setup': record['setup'], 'snapshot': track.digest(view['snapshot']), 'parent': view['parent']}

    def stage_successor(self, record):
        view = record['view']
        return track.apply_personal(view['plan'], view['original'], view['governance'], approved=record['setup'],
            authorized=True, transport=self.transport, clock=lambda: self.now, _track_link=self.successor_link(record), _next_record=record)

    def shared_evidence(self):
        root = self.c.track.root
        return snapshot(root / 'admissions'), snapshot(root / 'links')

    def prepared_claim(self, record, plan):
        directory = Path(plan['effects']['directory'])
        child = load_state(directory)
        self.assertEqual((child.intent['phase'], child.admission_plan), ('PREPARED', plan))
        self.assertEqual((child.state / track.LINK).read_bytes(), encode(self.successor_link(record)))
        self.assertEqual(Path(plan['effects']['marker']).read_bytes(), encode({
            'schema_version': 1, 'directory': str(directory), 'approval': record['setup']}))
        memory = child.memory()
        initial = memory.inspect()
        self.assertEqual((initial['health'], initial['local_owner'], initial['state']['revision'],
                          initial['state']['generation']), ('SYNCED', True, 2, 1))
        self.assertFalse(initial['tasks'])
        self.assertIsNone(initial['state']['execution'].get('personal_grant'))
        self.assertFalse((child.state / 'run.json').exists())
        return child, memory, initial

    def assert_next_blocked(self, result, code):
        self.assertEqual((code, result['status']), (4, 'BLOCKED'), result)
        controller = result['controller']
        self.assertTrue(controller['blocker'])
        self.assertEqual((controller['proposal'], controller['next_step']), (False, 'RESOLVE_BLOCKER'))
        self.assertIsNone(result.get('approval'))
        self.assertIsNone(result.get('setup_approval'))

    def prepared_transfer(self, operation, conflict):
        """Only the still-local, unstarted first claim can finish a claimed PREPARED transfer."""
        plan, apply, intent, original, parent, _ = self.interrupt_transfer(operation, released=False)
        record = json.loads(original)
        self.assertEqual((record['approval'], record['setup']), (apply['reviewed'], apply['setup']))
        view = record['view']
        self.assertEqual(view['plan'], plan)
        directory = Path(plan['effects']['directory'])
        marker = Path(plan['effects']['marker'])
        claim = Memory.claim
        def stop(memory, *args, **kwargs):
            self.assertEqual(memory.directory, directory)
            claim(memory, *args, **kwargs)
            raise InterruptedError('claimed before enrollment')
        with patch.object(Memory, 'claim', stop), self.assertRaisesRegex(InterruptedError, 'claimed before enrollment'):
            self.stage_successor(record)
        child, memory, initial = self.prepared_claim(record, plan)
        proof = marker.read_bytes()
        self.assertEqual(self.c.memory.inspect(), parent)
        retained = self.shared_evidence()
        self.assertEqual(tuple(map(len, retained)), (1, 1))
        held = self.base / 'withheld'
        with patch.object(Memory, 'handoff', autospec=True, side_effect=Memory.handoff) as handoff:
            if conflict == 'released':
                memory.handoff()
                self.assertIsNone(memory.inspect()['state']['owner'])
            elif conflict == 'pending':
                with patch.object(Memory, '_finish', side_effect=InterruptedError('pending handoff')), \
                        self.assertRaisesRegex(InterruptedError, 'pending handoff'):
                    memory.handoff()
                self.assertEqual(memory.inspect()['health'], 'RECOVERY_REQUIRED')
            elif conflict == 'started':
                memory.add_task('early', plan['checkout']['head'])
                self.assertTrue(memory.inspect()['tasks'])
            elif conflict == 'withheld':
                (memory.control / 'owner.json').rename(held)
                self.assertFalse(memory.inspect()['local_owner'])
            elif conflict == 'unavailable':
                import fcntl
                holder = (memory.control / 'lock').open('rb')
                self.addCleanup(holder.close)
                fcntl.flock(holder, fcntl.LOCK_EX | fcntl.LOCK_NB)
                self.assertEqual(memory.inspect()['health'], 'OBSERVATION_UNAVAILABLE')
            else:
                self.assertIsNone(conflict)
            self.assertFalse((child.state / 'run.json').exists())
            if conflict:
                frozen = snapshot(directory), memory.inspect()
                calls = len(self.transport.calls), len(self.native_calls)
                for action in ('next-preview', 'next', 'next'):
                    args = apply if action == 'next' else dict(required=False, seconds=60)
                    self.assert_next_blocked(*self.cli(action, **args))
                    self.assertEqual((len(self.transport.calls), len(self.native_calls)), calls)
                    self.assertEqual([call.args[0].directory for call in handoff.call_args_list],
                                     [directory] if conflict in ('released', 'pending') else [])
                    self.assertEqual((self.c.memory.inspect(), self.shared_evidence()), (parent, retained))
                    self.assertEqual((snapshot(directory), memory.inspect()), frozen)
                    self.assertEqual((intent.read_bytes(), marker.read_bytes()), (original, proof))
                    self.assertEqual((self.requests, self.all_comments, self.all_pulls), ([], [], []))
                if conflict == 'withheld':
                    held.rename(memory.control / 'owner.json')
                elif conflict == 'unavailable':
                    holder.close()
                else:
                    return
                self.assertEqual(memory.inspect(), initial)
            for expected in ('NEXT_ENROLLED_SCOPE_REVIEW_REQUIRED', 'NEXT_ALREADY_ENROLLED'):
                result, code = self.cli('next', **apply)
                self.assertEqual((code, result['status']), (0, expected), result)
                self.assertEqual([call.args[0].directory for call in handoff.call_args_list],
                                 [self.personal.directory])
                self.assertIsNone(self.c.memory.inspect()['state']['owner'])
                self.assertEqual(load_state(directory).intent, {**child.intent, 'phase': 'ENROLLED'})
                self.assertEqual(memory.inspect(), initial)
                self.assertEqual(tuple(map(len, self.shared_evidence())), (2, 2))
                self.assertEqual((intent.read_bytes(), marker.read_bytes()), (original, proof))
                self.assertEqual((self.requests, self.all_comments, self.all_pulls), ([], [], []))

    def test_cancelled_parent_keeps_checkpoint_after_prepared_child_release(self):
        self.prepared_transfer('cancel', 'released')

    def test_superseded_parent_keeps_checkpoint_after_prepared_child_release(self):
        self.prepared_transfer('supersede', 'released')

    def test_prepared_work_without_run_journal_blocks_handoff(self):
        self.prepared_transfer('cancel', 'started')

    def test_pending_child_handoff_is_not_initial_claim_recovery(self):
        self.prepared_transfer('cancel', 'pending')

    def test_prepared_first_claim_requires_original_local_credential(self):
        self.prepared_transfer('cancel', 'withheld')

    def test_prepared_claim_needs_a_conclusive_observation_even_when_writable(self):
        self.prepared_transfer('cancel', 'unavailable')

    def test_prepared_first_claim_can_finish_without_another_claim(self):
        self.prepared_transfer('cancel', None)

    def interrupted_child_claim(self, operation, condition):
        """Both CLI families must reject known M1 conflicts locally and resume only the original setup."""
        self.settled(False, operation=operation)
        plan, apply = self.window(1800)
        parent = self.c.memory.inspect()
        self.assertTrue(parent['local_owner'])
        intent = self.personal.state / 'next-intent.json'
        directory = Path(plan['effects']['directory'])
        marker = Path(plan['effects']['marker'])
        self.assertFalse(intent.exists() or directory.exists() or marker.exists())
        original = self.shared_evidence()
        self.assertEqual(tuple(map(len, original)), (1, 1))
        releases, claims, stopped = [], [], []
        handoff, claim = Memory.handoff, Memory.claim

        def release(memory):
            result = handoff(memory)
            releases.append(memory.directory)
            return result

        def interrupt(memory, *args, **kwargs):
            claims.append(memory.directory)
            result = claim(memory, *args, **kwargs)
            if memory.directory == directory and len(claims) == 1:
                stopped.append((releases.copy(), self.c.memory.inspect(), memory.inspect()))
                raise InterruptedError('after real NEXT child claim')
            return result

        with patch.object(Memory, 'handoff', release), patch.object(Memory, 'claim', interrupt):
            result, code = self.cli('next', **apply)
            self.assertEqual((code, result['status']), (4, 'BLOCKED'), result)
            self.assertEqual(len(stopped), 1)
            completed, vacant, first = stopped[0]
            self.assertEqual(completed, [self.personal.directory])
            self.assertIsNone(vacant['state']['owner'])
            self.assertNotEqual(vacant['checkpoint'], parent['checkpoint'])
            self.assertEqual(self.c.memory.inspect(), vacant)
            self.assertEqual(self.shared_evidence(), original)
            raw = intent.read_bytes()
            record = json.loads(raw)
            self.assertEqual((record['approval'], record['setup']), (apply['reviewed'], apply['setup']))
            self.assertEqual((record['view']['parent_checkpoint'], record['view']['plan']), (parent['checkpoint'], plan))
            child, memory, initial = self.prepared_claim(record, plan)
            self.assertEqual(initial, first)
            link = child.state / track.LINK
            expected, proof = link.read_bytes(), marker.read_bytes()

            if condition == 'started':
                memory.add_task('early', plan['checkout']['head'])
            elif condition == 'vacant':
                memory.handoff()
            else:
                self.assertIn(condition, ('healthy', 'late'))
            state = memory.inspect()
            self.assertEqual(state['health'], 'SYNCED')
            self.assertEqual(state['state']['revision'], 2 if condition in ('healthy', 'late') else 3)
            self.assertEqual(state['local_owner'], condition != 'vacant')
            self.assertEqual(bool(state['tasks']), condition == 'started')
            self.assertEqual(state['state']['owner'] is None, condition == 'vacant')
            self.assertFalse((child.state / 'run.json').exists())
            frozen = snapshot(directory)

            def unchanged():
                self.assertEqual(releases, completed + ([directory] if condition == 'vacant' else []))
                self.assertEqual(claims, [directory])
                self.assertEqual((self.c.memory.inspect(), memory.inspect()), (vacant, state))
                self.assertEqual((intent.read_bytes(), marker.read_bytes(), link.read_bytes()), (raw, proof, expected))
                self.assertEqual((self.requests, self.all_comments, self.all_pulls), ([], [], []))
                self.assertFalse((child.state / 'run.json').exists())

            def calls():
                return len(self.transport.calls), len(self.native_calls)

            attached = None
            for family in ('personal', 'codex'):
                offset = calls()
                proposal, code = self.cli('next-preview', family=family, required=False, seconds=1800)
                unchanged()
                self.assertEqual((snapshot(directory), self.shared_evidence()), (frozen, attached or original))
                if attached:
                    self.assertEqual((code, proposal['status']), (0, 'NEXT_ALREADY_ENROLLED'))
                    self.assertFalse(proposal['controller']['proposal'])
                    self.assertIsNone(proposal.get('approval'))
                    self.assertIsNone(proposal.get('setup_approval'))
                    self.assertIn('reconnect', proposal['result']['effects'])
                    self.assertEqual(calls(), offset)
                elif state == first:
                    self.assertEqual((code, proposal['status']), (0, 'NEXT_PROPOSED_RETAINED'))
                    self.assertEqual((proposal['controller']['proposal'], proposal['controller']['next_step']),
                                     (True, 'REVIEW_SUCCESSOR_SCOPE'))
                    self.assertEqual((proposal['approval'], proposal['setup_approval'], proposal['result']['plan']),
                                     (apply['reviewed'], apply['setup'], plan))
                    self.assertIn('Resume the original', proposal['result']['effects'])
                    self.assertNotIn('Release', proposal['result']['effects'])
                else:
                    self.assert_next_blocked(proposal, code)
                    self.assertEqual(calls(), offset)

                offset = calls()
                late = condition == 'late' and family == 'personal'
                if late:
                    finish = enrollment.complete_setup

                    def start_work(personal, **kwargs):
                        nonlocal state, frozen
                        self.assertEqual((personal.intent, memory.inspect()), (child.intent, first))
                        memory.add_task('early', plan['checkout']['head'])
                        state, frozen = memory.inspect(), snapshot(directory)
                        return finish(personal, **kwargs)

                    with patch.object(enrollment, 'complete_setup', start_work):
                        result, code = self.cli('next', family=family, **apply)
                    self.assertTrue(state['tasks'])
                    self.assertGreater(calls()[0], offset[0])
                else:
                    result, code = self.cli('next', family=family, **apply)
                unchanged()
                current = load_state(directory)
                if condition != 'healthy':
                    self.assert_next_blocked(result, code)
                    if not late:
                        self.assertEqual(calls(), offset)
                    self.assertEqual(current.intent, child.intent)
                    self.assertEqual((snapshot(directory), self.shared_evidence()), (frozen, original))
                elif not attached:
                    self.assertEqual((code, result['status']), (0, 'NEXT_ENROLLED_SCOPE_REVIEW_REQUIRED'), result)
                    self.assertEqual(current.intent, {**child.intent, 'phase': 'ENROLLED'})
                    attached = self.shared_evidence()
                    self.assertEqual(tuple(map(len, attached)), (2, 2))
                    for before, after in zip(original, attached):
                        self.assertLess(before.items(), after.items())
                    frozen = snapshot(directory)
                else:
                    self.assertEqual((code, result['status']), (0, 'NEXT_ALREADY_ENROLLED'), result)
                    self.assertEqual(calls(), offset)
                    self.assertEqual((snapshot(directory), self.shared_evidence()), (frozen, attached))

    def test_prepared_work_after_discovery_still_blocks_phase_promotion(self):
        """A clean early check cannot override work observed at the real complete_setup boundary."""
        self.interrupted_child_claim('cancel', 'late')

    def test_cancelled_parent_retry_preserves_prepared_child_with_work(self):
        self.interrupted_child_claim('cancel', 'started')

    def test_superseded_parent_retry_preserves_prepared_child_with_work(self):
        self.interrupted_child_claim('supersede', 'started')

    def test_cancelled_parent_retry_leaves_vacant_child_prepared(self):
        self.interrupted_child_claim('cancel', 'vacant')

    def test_superseded_parent_retry_leaves_vacant_child_prepared(self):
        self.interrupted_child_claim('supersede', 'vacant')

    def test_cancelled_parent_retry_finishes_claim_once_after_release(self):
        self.interrupted_child_claim('cancel', 'healthy')

    def test_superseded_parent_retry_finishes_claim_once_after_release(self):
        self.interrupted_child_claim('supersede', 'healthy')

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
            child = self.stage_successor(record)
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
