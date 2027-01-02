"""A NEXT child needs its admitted Track evidence through its own first RUN."""
from copy import deepcopy
from dataclasses import replace
import json
from pathlib import Path
import unittest
from unittest.mock import patch

from adp import personal_track as track
from adp.codex_runtime import CodexExecRuntime
from adp.discovery_schema import digest
from adp.errors import ADPError
from adp.personal_storage import PersonalBlocked, load_state
from adp.personal_workers import PersonalWorkers
from adp.schema import encode, key
from adp.storage import atomic
from test_config import snapshot
import test_current_cli as current
import test_current_registration as registration
import test_first_run_archive as first
import test_next_handoff as handoff


class ChildAdmissionTests(unittest.TestCase):
    def setUp(self):
        self.cli = first.FirstRunArchiveTests('runTest')
        self.addCleanup(self.cli.doCleanups)

    def evidence(self):
        """Read durable state independently, including while ordinary reconnect is denied."""
        c, f = self.owner, self.cli.f
        files = [self.parent.state / 'next-intent.json', self.parent.state / 'report.json',
            f.personal.directory / 'personal.json', f.personal.state / track.LINK, c.path,
            self.cli.pointer, Path(f.personal.admission_plan['effects']['marker'])]
        for folder in ('admissions', 'links', 'accepted'):
            files.extend((c.track.root / folder).glob('*.json'))
        return (self.parent.memory().inspect(), c.memory.inspect(), c.workers.records(),
            c.workers.role_usage(), {p: p.read_bytes() for p in files if p.exists()},
            snapshot(c.track.archive.directory), len(f.requests), deepcopy(f.all_pulls),
            deepcopy(f.all_comments), deepcopy(getattr(getattr(f, 'http', None), 'effects', None)))

    def unstarted(self):
        self.owner = c = self.cli.reopen()
        self.assertEqual(c.personal.intent['phase'], 'ENROLLED')
        self.assertIs(c.personal.intent['successor'], True)
        self.assertIsNone(self.parent.memory().inspect()['state']['owner'])
        state = c.memory.inspect()
        self.assertTrue(state['local_owner'])
        self.assertEqual(state['tasks'], {})
        self.assertEqual((state['state']['generation'], state['state']['assignment_sequence']), (1, 0))
        self.assertIsNone(c.personal.grant)
        self.assertFalse(c.workers.records() or any(c.workers.role_usage().values()))
        self.assertFalse(c.path.exists() or self.cli.pointer.exists())

    def refuse(self, token, reason):
        """Each spelling must block cold consent and use of any previously valid approval."""
        before = self.evidence()
        with patch.object(self.cli.f.runtime, 'dispatch', wraps=self.cli.f.runtime.dispatch) as launches:
            for family in ('personal', 'codex'):
                self.cli.family = family
                self.cli.blocked(self.cli.command('preview', '--for-operation', 'run'), reason)
                self.assertEqual(self.evidence(), before)
                if token:
                    self.cli.blocked(self.cli.apply(token), reason)
                    self.assertEqual(self.evidence(), before)
            launches.assert_not_called()

    def missing_link(self, token=None):
        link = self.cli.f.personal.state / track.LINK
        original = link.read_bytes()
        held = self.cli.f.base / 'withheld-child-link'
        link.rename(held)
        self.refuse(token, 'TRACK_LINK_MISSING')
        self.assertFalse(link.exists())
        self.assertEqual(held.read_bytes(), original)
        held.rename(link)

    def finish(self, token, family):
        """The same approval reaches one real preparation with the exact dispatched context."""
        x = self.cli
        x.family = family
        self.assertEqual(x.preview(), token)
        parent = self.parent.memory().inspect()
        with patch.object(x.f.runtime, 'dispatch', wraps=x.f.runtime.dispatch) as dispatch:
            result, code = x.apply(token)
        self.assertEqual((code, result['status']), (0, 'LOCAL_DRAFT_CODE_REVIEWED'), result)
        self.assertEqual(dispatch.call_count, 4)
        c = x.reopen()
        observed = c.memory.inspect()
        self.assertTrue(observed['local_owner'])
        self.assertEqual(observed['state']['assignment_sequence'], 4)
        self.assertEqual(sum(c.workers.role_usage().values()), 4)
        if c.recoverable():
            clock = observed['tasks'][key(c.task_id)]['execution_clock']
            self.assertIsNone(clock['open'])
            self.assertGreater(clock['charged_ms'], 0)
        worker = c.original_approval()
        self.assertEqual(worker['phase'], 'ACCOUNTED')
        request = dispatch.call_args_list[0].args[0]
        self.assertEqual(worker['request']['prompt'], request.prompt)
        bundle = worker['context']['track_preparation']
        self.assertEqual(bundle['schema_version'], 2)
        self.assertCountEqual([o['issue']['identity'] for o in bundle['originals']],
                              [bundle['selected'], *bundle['scope']['dependencies']])
        pointer = json.loads(x.pointer.read_bytes())
        self.assertEqual(pointer['worker'], request.id)
        packet = c.track.archive.packet(pointer['packet'])
        self.assertEqual(self.parent.memory().inspect(), parent)
        before = self.evidence()
        result, code = x.command('reconnect')
        self.assertEqual(code, 0, result)
        self.assertEqual(self.evidence(), before)
        return packet, json.loads(request.prompt.split('\n', 1)[1])['track_preparation']['native_prerequisites']

    def independent(self, recoverable, family):
        """With ample capacity, losing a link must never turn Issue 4 into standalone work."""
        self.cli.enroll(8, recoverable=recoverable, family=family)
        self.parent = self.cli.parent
        self.unstarted()
        self.missing_link()
        token = self.cli.preview()
        self.missing_link(token)
        # Discovery can supply this default, but an attached child cannot
        # use an incomplete observation for fresh or already approved RUN.
        path = self.owner.track.root / 'observations' / (self.owner.track.link['snapshot'] + '.json')
        saved = path.read_bytes()
        raw = json.loads(saved)
        selected, = (i for i in raw['issues'] if i['number'] == 4)
        self.assertIs(selected.pop('labels_observed'), True)
        self.assertEqual(digest(track.typed(track.Snapshot, raw)), self.owner.track.link['snapshot'])
        self.assertNotEqual(digest(raw), self.owner.track.link['snapshot'])
        atomic(path, encode(raw))
        self.refuse(token, 'PERSONAL_STATE_OR_AUTHORITY_UNVERIFIED')
        self.assertEqual(path.read_bytes(), encode(raw))
        atomic(path, saved)
        packet, visible = self.finish(token, family)
        self.assertEqual(packet.dependencies, ())
        self.assertEqual((visible['issues'], visible['completion_observations']), ([], []))

    def test_independent_legacy_child_keeps_track(self):
        self.independent(False, 'personal')

    def test_independent_recoverable_child_keeps_track(self):
        self.independent(True, 'codex')

    def registered(self):
        x = self.cli
        f = x.f = registration.RegistrationCLIBase('runTest')
        f.setUp()
        self.addCleanup(f.doCleanups)
        reviewed = f.current_registration()
        x.family, x.archive = 'personal', f.track.archive.directory
        self.assertIs(f.personal.intent['successor'], False)
        self.assertEqual(f.personal.intent['track_binding'], 'ROOT')
        return f, reviewed

    def test_only_marked_admission_supplies_one_scope_observation(self):
        """Refuse the two prior writer shapes even without a NEXT digest to catch drift."""
        from adp.personal_track_preparation import admit_scope, semantic_bundle
        f, reviewed = self.registered()
        x = self.cli
        token = x.preview()
        path = f.track.admission_path()
        saved = path.read_bytes()
        row = json.loads(saved)
        # 491cbc5d wrote the list without provenance. 22775095 wrote neither.
        unmarked = dict(row)
        unmarked.pop('readiness_review_version')
        earliest = dict(unmarked)
        earliest.pop('readiness_reviews')
        missing = dict(row)
        missing.pop('readiness_reviews')
        self.assertEqual(row['readiness_reviews'], [])
        for bad in (unmarked, earliest, missing, dict(row, readiness_reviews=None),
                    dict(row, readiness_review_version=True), dict(row, readiness_review_version=1.0)):
            atomic(path, encode(bad))
            before = f.c.memory.inspect(), snapshot(f.track.root)
            with self.assertRaises(ADPError):
                f.track.admission()
            for x.family in ('personal', 'codex'):
                x.blocked(x.command('preview', '--for-operation', 'run'), 'PERSONAL_STATE_OR_AUTHORITY_UNVERIFIED')
                x.blocked(x.apply(token), 'PERSONAL_STATE_OR_AUTHORITY_UNVERIFIED')
            x.blocked(f.registration_cli('track-enroll', reviewed=reviewed, authorized=True),
                      'PERSONAL_STATE_OR_AUTHORITY_UNVERIFIED')
            self.assertEqual((f.c.memory.inspect(), snapshot(f.track.root)), before)
            self.assertFalse(f.requests or f.c.workers.records() or f.c.path.exists())
        atomic(path, saved)
        with patch.object(f.track, 'admission', wraps=f.track.admission) as read:
            bundle = semantic_bundle(f.track)
            read.assert_called_once_with()
        self.assertEqual(bundle['readiness_reviews'], [])
        self.assertEqual(bundle['readiness_review_version'], 1)
        self.assertEqual(x.preview(), token)

        # A ROOT registration has no NEXT seal. Both preview and Worker
        # admission still need the complete policy inputs to the judgment.
        archive = snapshot(x.archive)
        incomplete = deepcopy(bundle)
        del incomplete['scope']['goal']
        with self.assertRaisesRegex(ADPError, 'Invalid closed discovery fields'):
            admit_scope(f.track, incomplete, write=True)
        for field in ('index_digest', 'reference'):
            with self.subTest(field=field):
                token = x.preview()
                before = f.c.memory.inspect()
                bad = json.loads(saved)
                source = bad['policy_snapshot'] if field == 'index_digest' else bad['policy_sources'][0]
                del source[field]
                atomic(path, encode(bad))
                try:
                    reason = 'PERSONAL_STATE_OR_AUTHORITY_UNVERIFIED'
                    x.blocked(x.command('preview', '--for-operation', 'run'), reason)
                    self.assertEqual(f.c.memory.inspect(), before)
                    x.blocked(x.apply(token), reason, stage='SCOPE')
                    current = f.c.memory.inspect()
                    self.assertEqual(current['state']['assignment_sequence'], 0)
                    self.assertEqual(current['tasks'][key(f.c.task_id)]['assignments'], {})
                    self.assertFalse(f.requests or f.c.workers.records() or any(f.c.workers.role_usage().values()))
                    self.assertEqual(snapshot(x.archive), archive)
                finally:
                    atomic(path, saved)
        result, code = x.apply(x.preview())
        self.assertEqual((code, result['status']), (0, 'LOCAL_DRAFT_CODE_REVIEWED'), result)
        self.assertEqual(f.c.workers.role_usage()['scope_reviewers'], 1)

    def test_retired_selector_and_registration_refuse_original_approval(self):
        """Keep valid raw witnesses. Obsolete consent or a frozen index cannot resume."""
        f, _ = self.registered()
        token = self.cli.preview()
        root = f.track.root
        path = root / 'registration.json'
        saved = path.read_bytes()
        for version in (1, 2):
            view = json.loads(saved)['view']
            view['schema_version'] = version
            view.pop('readiness_reviews')
            if version == 1:
                view.pop('selection')
            raw = {**view, 'snapshot': {**view['snapshot'], 'observed_at': 0}}
            atomic(path, encode(dict(view=view, approval='personal-track:' + digest(raw))))
            before = snapshot(root)
            with self.assertRaisesRegex(ADPError, 'registration consent|fields'):
                self.cli.reopen()
            self.cli.blocked(self.cli.apply(token), 'PERSONAL_STATE_OR_AUTHORITY_UNVERIFIED')
            self.assertEqual(snapshot(root), before)
        atomic(path, saved)
        index, link = root / 'index.json', f.personal.state / track.LINK
        current, local = index.read_bytes(), link.read_bytes()
        frozen = dict(json.loads(current), schema_version=1)
        frozen.pop('selection')
        atomic(index, encode(frozen))
        atomic(link, encode(dict(json.loads(local), index=digest(frozen))))
        before = snapshot(root), f.c.memory.inspect()
        with self.assertRaises(ADPError):
            self.cli.reopen()
        self.cli.blocked(self.cli.apply(token), 'PERSONAL_STATE_OR_AUTHORITY_UNVERIFIED')
        self.assertEqual((snapshot(root), f.c.memory.inspect()), before)
        self.assertFalse(f.requests)
        atomic(index, current)
        atomic(link, local)
        self.assertEqual(self.cli.preview(), token)

    def test_first_registration_cannot_become_standalone(self):
        """Only registration can finish a missing first link. RUN cannot bypass registration."""
        x = self.cli
        f, _ = self.registered()
        token = x.preview()
        link = f.personal.state / track.LINK
        before = f.personal.memory().inspect(), snapshot(f.track.root)
        held = link.rename(f.base / 'first-link')
        for x.family in ('personal', 'codex'):
            x.blocked(x.command('preview', '--for-operation', 'run'), 'TRACK_LINK_MISSING')
            x.blocked(x.apply(token), 'TRACK_LINK_MISSING')
            x.blocked(x.command('status', '--for-operation', 'resume', '--seconds', '1800'), 'TRACK_LINK_MISSING')
            self.assertEqual((f.personal.memory().inspect(), snapshot(f.track.root)), before)
            self.assertFalse(f.requests or link.exists())
        held.rename(link)
        self.assertEqual(x.preview(), token)

    def test_standalone_lookalike_path_confers_no_track_identity(self):
        """A directory layout alone cannot change an approved standalone enrollment."""
        f = self.cli.f = current.CurrentNextCLITests('runTest')
        f.setUp()
        self.addCleanup(f.doCleanups)
        _, original, _ = f.plan()
        location = f.base / 'private' / 'track' / 'windows' / digest(original['identity'])
        f.choices = replace(f.choices, directory=location)
        f.enroll()
        self.assertEqual(f.personal.directory, location)
        self.assertIsNone(self.cli.reopen().track)
        before = f.personal.memory().inspect()
        self.cli.family = 'codex'
        self.assertTrue(self.cli.preview())
        self.assertFalse((f.personal.state / track.LINK).exists() or f.requests)
        self.assertEqual(f.personal.memory().inspect(), before)

    def test_retired_child_never_runs_or_becomes_standalone(self):
        """An original approval cannot make a retired setup executable."""
        f = self.cli.enroll(8)
        self.parent = self.cli.parent
        self.unstarted()
        token = self.cli.preview()
        path = f.personal.directory / 'personal.json'
        current = path.read_bytes()
        old = json.loads(current)
        old.pop('track_binding')
        old.pop('successor')
        old['schema_version'] = 1
        atomic(path, encode(old))
        self.refuse(token, 'FRESH_ENROLLMENT_REQUIRED')
        link = f.personal.state / track.LINK
        held = link.rename(f.base / 'saved-child-link')
        self.refuse(token, 'FRESH_ENROLLMENT_REQUIRED')
        self.assertEqual(path.read_bytes(), encode(old))
        # A ROOT substitution used to lose the only successor discriminator.
        for bad in (None, '', False, 'ROOT'):
            atomic(path, encode({**json.loads(current), 'track_binding': bad}))
            self.refuse(token, 'PERSONAL_STATE_OR_AUTHORITY_UNVERIFIED')
        atomic(path, encode({k: v for k, v in json.loads(current).items() if k != 'track_binding'}))
        self.refuse(token, 'PERSONAL_STATE_OR_AUTHORITY_UNVERIFIED')
        for bad in (None, 1, False):
            atomic(path, encode({**json.loads(current), 'successor': bad}))
            self.refuse(token, 'PERSONAL_STATE_OR_AUTHORITY_UNVERIFIED')
        held.rename(link)
        atomic(path, current)
        self.assertEqual(self.cli.preview(), token)
        # A well-formed but unrelated digest is no authority either.
        atomic(path, encode({**json.loads(current), 'track_binding': '0' * 64}))
        self.refuse(token, 'TRACK_ADMISSION_CHANGED')
        atomic(path, current)

        # The parent validates its own NEXT record. The sealed child does
        # not consult that record to reconstruct an admission.
        decision = self.parent.state / 'next-intent.json'
        retained = decision.read_bytes()
        record = json.loads(retained)
        unmarked = deepcopy(record)
        unmarked['view'].pop('readiness_reviews')
        for changed in ({**record, 'approval': 'disputed'},
                        {k: v for k, v in record.items() if k != 'approval'}, unmarked):
            atomic(decision, encode(changed))
            with self.assertRaises(ADPError):
                f.c.track.next_record()
            self.assertEqual(self.cli.preview(), token)
        atomic(decision, retained)
        self.assertEqual(f.c.track.next_record(), record)
        self.assertEqual(self.cli.preview(), token)

    def test_stopped_scope_preserves_its_request_until_restoration(self):
        """A missing link cannot replace a stopped legacy Reviewer on resume."""
        x = self.cli
        x.enroll(8)
        self.parent = x.parent
        self.unstarted()
        token = x.preview()
        with patch.object(PersonalWorkers, 'finish', side_effect=OSError('before accounting')):
            x.blocked(x.apply(token), 'PERSONAL_STATE_OR_AUTHORITY_UNVERIFIED')
        stopped, = x.reopen().workers.records()
        self.assertEqual(stopped['phase'], 'STOPPED')
        self.recover_scope(stopped)

    def test_accounted_scope_preserves_its_request_and_grant_until_restoration(self):
        """With a parked clock the same accounted Scope result must complete its original packet."""
        from adp import personal_track_preparation
        x = self.cli
        x.enroll(8, recoverable=True, family='codex')
        self.parent = x.parent
        self.unstarted()
        token = x.preview()
        write = personal_track_preparation.immutable

        def stop(path, row):
            if path == x.pointer:
                raise InterruptedError('before original prepared pointer')
            write(path, row)

        with patch.object(personal_track_preparation, 'immutable', stop):
            x.blocked(x.apply(token), 'PERSONAL_STATE_OR_AUTHORITY_UNVERIFIED')
        settlement = x.accounted()
        self.owner = c = x.reopen()
        self.assertIsNotNone(c.personal.grant)
        self.assertEqual(c.personal.intent['track_binding'],
                         digest([c.track.link, c.track.admission()]))
        clock = c.memory.inspect()['tasks'][key(c.task_id)]['execution_clock']
        self.assertIsNone(clock['open'])
        self.assertGreater(clock['charged_ms'], 0)
        self.recover_scope(settlement[0])
        final = c.memory.inspect()['tasks'][key(c.task_id)]['execution_clock']
        self.assertIsNone(final['open'])
        self.assertGreater(final['charged_ms'], clock['charged_ms'])
        self.assertLessEqual(final['charged_ms'], final['allowance_ms'])

    def recover_scope(self, worker):
        x = self.cli
        link = x.f.personal.state / track.LINK
        held = link.rename(x.f.base / 'stopped-link')
        before = self.evidence()
        x.blocked(x.command('status', '--for-operation', 'resume'), 'TRACK_LINK_MISSING')
        self.assertEqual(self.evidence(), before)
        held.rename(link)
        result, code = x.resume()
        self.assertEqual((code, result['status']), (0, 'LOCAL_DRAFT_CODE_REVIEWED'), result)
        self.assertEqual(x.reopen().original_approval()['request'], worker['request'])
        self.assertEqual(len(x.f.requests), 4)
        self.assertEqual(json.loads(x.pointer.read_bytes())['worker'], worker['request']['id'])

    def interrupted(self, stage, recoverable, family):
        """An original parent can finish a missing shared write. The child cannot bypass it."""
        f = self.cli.f = current.CurrentNextCLITests('runTest')
        f.setUp()
        self.addCleanup(f.doCleanups)
        f.choices = replace(f.choices, recoverable_execution=recoverable)
        f.settled(False)
        plan, options = f.window(1800)
        self.parent = f.personal
        root = f.c.track.root
        before = f.c.memory.inspect()
        immutable = track.immutable
        stopped = []

        def interrupt(path, row):
            if path.parent == root / stage:
                stopped.append(path)
                raise InterruptedError('before shared child write')
            immutable(path, row)

        with patch.object(track, 'immutable', interrupt):
            result, code = f.cli('next', family=family, **options)
        self.assertEqual((code, result['status']), (4, 'BLOCKED'), result)
        directory = Path(plan['effects']['directory'])
        f.personal = load_state(directory)
        self.cli.pointer = f.personal.state / 'prepared-track.json'
        self.cli.archive = root / 'archive'
        self.unstarted()
        released = f.c.memory.inspect()
        self.assertEqual(released['state'], {**before['state'], 'owner': None,
            'revision': before['state']['revision'] + 1})
        expected = root / stage / (digest(f.personal.intent['original']['identity']) + '.json')
        self.assertEqual(stopped, [expected])
        self.assertFalse(expected.exists())
        original = f.personal.memory().inspect()
        self.refuse(None, 'PERSONAL_STATE_OR_AUTHORITY_UNVERIFIED')
        self.missing_link()
        f.personal = self.parent
        for status in ('NEXT_ENROLLED_SCOPE_REVIEW_REQUIRED', 'NEXT_ALREADY_ENROLLED'):
            result, code = f.cli('next', family=family, **options)
            self.assertEqual((code, result['status']), (0, status), result)
            self.assertTrue(expected.exists())
            self.assertEqual(f.c.memory.inspect(), released)
            self.assertEqual(load_state(directory).memory().inspect(), original)
        f.personal = load_state(directory)
        self.assertTrue(self.cli.preview())
        self.assertEqual(len(f.requests), 0)

    def test_legacy_before_shared_admission(self):
        self.interrupted('admissions', False, 'personal')

    def test_recoverable_before_shared_admission(self):
        self.interrupted('admissions', True, 'codex')

    def test_legacy_before_shared_link(self):
        self.interrupted('links', False, 'codex')

    def test_recoverable_before_shared_link(self):
        self.interrupted('links', True, 'personal')

    def dependent(self, recoverable, family):
        """Start the child first. A summary must match the admitted original and acceptance."""
        t = (handoff.RecoverableNextTests if recoverable else handoff.LegacyNextTests)('runTest')
        t.setUp()
        self.addCleanup(t.doCleanups)
        t.settled_parent()
        f = self.cli.f = t.f
        self.parent = f.personal
        _, command = t.approved_transfer(composed=family == 'codex')
        t.reopen()
        t.ok(*command, status='NEXT_ENROLLED_SCOPE_REVIEW_REQUIRED')
        f.personal = load_state(t.child)
        if recoverable:
            script = f.command.read_text()
            self.assertEqual(script.count('original ticket implemented'), 1)
            f.command.write_text(script.replace('original ticket implemented', 'controlled Issue 2 change'))
            f.runtime = CodexExecRuntime(f.personal.state / 'runtime', executable=str(f.command))
        else:
            f.runtime = CodexExecRuntime(f.personal.state / 'runtime')
            self.enterContext(patch.object(f.runtime, 'capabilities', return_value=f.caps))
            self.enterContext(patch.object(f.runtime, 'dispatch', side_effect=f.dispatch))
        self.cli.family = family
        self.cli.pointer = f.personal.state / 'prepared-track.json'
        self.unstarted()
        self.cli.archive = self.owner.track.archive.directory
        # Reintroducing completed Issues into the consent subject was a
        # different approval, even with an otherwise identical current view.
        decision = self.parent.state / 'next-intent.json'
        saved = decision.read_bytes()
        record = json.loads(saved)
        view = record['view']
        policy = self.parent.plan['contract_policy']
        saved_snapshot = track.typed(track.Snapshot, view['snapshot'])
        alternate = track._next_consent(view, t.f.c.track.selection, policy, saved_snapshot)
        alternate['snapshot'] = track._next_subject(saved_snapshot, view['plan']['issue'], t.f.c.track.selection, policy, {})
        old = 'personal-next:' + digest(alternate)
        self.assertNotEqual(old, record['approval'])
        atomic(decision, encode(dict(record, approval=old)))
        with self.assertRaisesRegex(ADPError, 'next-intent'):
            t.f.c.track.next_record()
        atomic(decision, saved)
        admission = self.owner.track.admission_path()
        original = admission.read_bytes()
        row = json.loads(original)
        completion, = row['completions']
        receipt = json.loads(next((self.owner.track.root / 'accepted').glob('*.json')).read_bytes())
        self.assertEqual((completion['identity'], completion['source'], completion['merge']),
            (receipt['identity'], receipt['source'], receipt['merge']))
        # Losing either binding must stop consent and use of an earlier
        # healthy preview, independently of unrelated ticket history.
        from test_ticket_capacity import fill_archive
        for large in (False, True):
            if large:
                fill_archive(t.f.c.track, 75)
            self.missing_link()
            atomic(admission, encode({**row, 'completions': []}))
            self.refuse(None, 'TRACK_ADMISSION_CHANGED')
            atomic(admission, original)
            token = self.cli.preview()
            self.missing_link(token)
            atomic(admission, encode({**row, 'completions': []}))
            self.refuse(token, 'TRACK_ADMISSION_CHANGED')
            atomic(admission, original)
            self.assertEqual(self.cli.preview(), token)
        for removed in (('readiness_review_version',), ('readiness_review_version', 'readiness_reviews')):
            atomic(admission, encode({k: v for k, v in row.items() if k not in removed}))
            self.refuse(token, 'TRACK_ADMISSION_CHANGED')
            atomic(admission, original)
        for dispute in ({'completions': []}, {'completions': [{**completion, 'source': '0' * 40}]},
                        {'policy_sources': []}, {'readiness_review_version': True}):
            changed = encode({**row, **dispute})
            self.assertNotEqual(changed, original)
            atomic(admission, changed)
            self.refuse(token, 'TRACK_ADMISSION_CHANGED')
            # The live consumer of Reviewer material must also reject a
            # change made after it opened the original Track.
            with self.assertRaises(PersonalBlocked) as blocked:
                self.owner.track.admission()
            self.assertEqual(blocked.exception.reason, 'TRACK_ADMISSION_CHANGED')
            self.assertEqual(admission.read_bytes(), changed)
            atomic(admission, original)
        # Even with a complete context already built, neither preview nor
        # delivery may skip the indexed copy or the direct completion inputs.
        from adp.personal_track_preparation import admit_scope, semantic_bundle
        child = self.owner.track
        bundle = semantic_bundle(child, _scope_observed_at=f.now + 1)
        selected = child.archive.frozen_reference(self.owner.contract_issue().identity)
        self.assertIn(selected, child.index['originals'])
        self.assertNotEqual(bundle['scope']['original_reference'], selected)
        packet = child.archive.packet(completion['packet'])
        before = self.evidence()
        for reference in (selected, completion['packet'], packet.original_reference):
            path = self.cli.archive / (reference.removeprefix('ticket-').replace(':', '-') + '.json')
            path.chmod(0o400)
            try:
                for write in (False, True):
                    with self.assertRaisesRegex(ADPError, 'Unsafe private ticket artifact'):
                        admit_scope(child, bundle, write=write)
            finally:
                path.chmod(0o600)
            self.assertEqual(self.evidence(), before)
        packet, visible = self.finish(token, family)
        self.assertEqual([vars(i) for i in packet.dependencies], [receipt['identity']])
        self.assertEqual(visible['issues'], [receipt['original']['issue']])
        self.assertEqual(visible['completion_observations'], [completion])
        self.assertEqual((len(f.all_comments), len(f.all_pulls)), (1, 1))

    def test_legacy_child_checks_direct_completion_before_run(self):
        self.dependent(False, 'personal')

    def test_recoverable_child_checks_direct_completion_before_run(self):
        self.dependent(True, 'codex')
