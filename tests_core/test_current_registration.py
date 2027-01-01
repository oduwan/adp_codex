"""Registration consent binds its decision; raw snapshots remain witnesses."""
from copy import deepcopy
from dataclasses import replace
import json
from unittest.mock import patch

from adp.errors import ADPError
from adp.personal_runner import PersonalCoordinator
from adp.personal_storage import read_private
from adp.personal_track import PersonalTrack
from adp.schema import encode
from personal_track_fixtures import TrackFixture
from test_config import snapshot


class CurrentRegistrationTests(TrackFixture):
    def start_registration(self):
        self.enroll()
        self.numbers = (1, 2, 3)
        return PersonalTrack.registration(self.c, self.numbers)

    def incidental(self):
        future = self.transport.api.responses[self.prefix + '/issues/2'].body
        future['updated_at'] = '2026-12-07T22:22:22Z'
        # Arbitrary future prose is not the current task's required context.
        future['body'] += '\nUnrelated future discussion.'

    def test_preview_incidental_future_refresh_enroll_and_reader_agree(self):
        before, token = self.start_registration()
        canonical = self.c.memory.inspect()
        self.transport.api.responses[self.prefix + '/issues/2'].body['updated_at'] = '2026-12-07T22:22:22Z'
        current, current_token = PersonalTrack.registration(self.c, self.numbers)
        self.assertNotEqual(before['snapshot'], current['snapshot'])
        self.assertEqual(current_token, token)
        self.incidental()
        self.assertEqual(PersonalTrack.registration(self.c, self.numbers)[1], token)
        track = PersonalTrack.register(self.c, self.numbers, reviewed=token, authorized=True)
        cold = PersonalCoordinator(self.personal, self.transport, None, runtime=self.runtime, clock=lambda: self.now)
        self.assertEqual(cold.track.index, track.index)
        self.assertEqual(self.c.memory.inspect(), canonical)
        self.assertEqual(self.requests, [])

    def test_relevant_scope_selector_identity_and_current_work_refuse(self):
        _, token = self.start_registration()
        canonical = self.c.memory.inspect()
        future = self.transport.api.responses[self.prefix + '/issues/2'].body
        old = deepcopy(future)
        from adp.discovery_types import Selection
        selectors = [Selection(self.rid, maximum_tasks=7),
            Selection(self.rid, order='PRIORITY_LABELS', priority_labels=('urgent',))]
        for selector in selectors:
            with self.subTest(selector=selector), self.assertRaises(ADPError):
                PersonalTrack.register(self.c, self.numbers, reviewed=token, authorized=True, selector=selector)
        with self.assertRaises(ADPError):
            PersonalTrack.register(self.c, (1, 2), reviewed=token, authorized=True)
        future['node_id'] = 'I_foreign_same_number'
        with self.assertRaises(ADPError):
            PersonalTrack.register(self.c, self.numbers, reviewed=token, authorized=True)
        future.clear(); future.update(old)
        current = self.transport.api.responses[self.prefix + '/issues/1'].body
        current['body'] += ' New required behavior.'
        with self.assertRaises(ADPError):
            PersonalTrack.register(self.c, self.numbers, reviewed=token, authorized=True)
        self.assertFalse((self.personal.state / 'track-link.json').exists())
        self.assertEqual(self.c.memory.inspect(), canonical)
        self.assertEqual(self.requests, [])

    def test_changed_checkpoint_refuses_old_consent(self):
        _, token = self.start_registration()
        self.c.memory.add_task('separate-controlled-task')
        canonical = self.c.memory.inspect()
        with self.assertRaises(ADPError):
            PersonalTrack.register(self.c, self.numbers, reviewed=token, authorized=True)
        self.assertEqual(self.c.memory.inspect(), canonical)
        self.assertEqual(self.requests, [])

    def test_source_setup_and_missing_current_observation_refuse(self):
        _, token = self.start_registration()
        canonical = self.c.memory.inspect()
        text = (self.a / 'product').read_text()
        (self.a / 'product').write_text(text + 'source changed')
        with self.assertRaises(ADPError):
            PersonalTrack.register(self.c, self.numbers, reviewed=token, authorized=True)
        (self.a / 'product').write_text(text)
        approval = self.personal.intent['approval']
        self.personal.intent['approval'] = 'personal:' + 'f' * 64
        with self.assertRaises(ADPError):
            PersonalTrack.register(self.c, self.numbers, reviewed=token, authorized=True)
        self.personal.intent['approval'] = approval
        from adp.discovery_github import Response
        route = self.prefix + '/issues/1'
        response = self.transport.api.responses[route]
        self.transport.api.responses[route] = Response(403, None)
        with self.assertRaises(ADPError):
            PersonalTrack.register(self.c, self.numbers, reviewed=token, authorized=True)
        self.transport.api.responses[route] = response
        self.assertFalse((self.personal.state / 'track-link.json').exists())
        self.assertEqual(self.c.memory.inspect(), canonical)
        self.assertEqual(self.requests, [])

    def test_actual_owner_change_refuses_old_registration(self):
        _, token = self.start_registration()
        import json
        owner = self.c.memory.control / 'owner.json'
        value = json.loads(owner.read_text())
        value['secret'] = 'f' * 64
        owner.write_text(json.dumps(value))
        before = self.c.memory.inspect()
        with self.assertRaises(ADPError):
            PersonalTrack.register(self.c, self.numbers, reviewed=token, authorized=True)
        self.assertEqual(self.c.memory.inspect(), before)
        self.assertEqual(self.requests, [])

    def interrupted_attach(self, boundary):
        before, token = self.start_registration()
        import adp.personal_track as module
        write = module.immutable
        class Interrupted(Exception):
            pass
        def stop(path, value):
            if boundary == 'local-link' and path == self.personal.state / 'track-link.json':
                raise Interrupted('After shared link, before local attachment')
            result = write(path, value)
            if boundary == 'registration' and path.name == 'registration.json':
                raise Interrupted('After immutable registration observation')
            return result
        with patch.object(module, 'immutable', side_effect=stop), self.assertRaises(Interrupted):
            PersonalTrack.register(self.c, self.numbers, reviewed=token, authorized=True)
        path = self.personal.state / 'track/registration.json'
        retained = path.read_bytes()
        canonical = self.c.memory.inspect()
        if boundary == 'registration':
            # A defaulted field on a future Issue must block before even
            # the first freeze. The exact retained witness may still resume.
            row = json.loads(retained)
            saved = row['view']['snapshot']
            future, = (i for i in saved['issues'] if i['number'] == 2)
            self.assertIsNone(future.pop('milestone'))
            self.assertEqual(module.data(module.typed(module.Snapshot, saved)), before['snapshot'])
            path.write_bytes(encode(row))
            frozen = snapshot(path.parent)
            cold = PersonalCoordinator(self.personal, self.transport, None, runtime=self.runtime, clock=lambda: self.now)
            with self.assertRaisesRegex(ADPError, 'complete original Track snapshot'):
                PersonalTrack.register(cold, self.numbers, reviewed=token, authorized=True)
            self.assertEqual(snapshot(path.parent), frozen)
            self.assertFalse((self.personal.state / module.LINK).exists())
            self.assertEqual(self.c.memory.inspect(), canonical)
            self.assertFalse(self.requests)
            path.write_bytes(retained)
        self.incidental()
        cold = PersonalCoordinator(self.personal, self.transport, None, runtime=self.runtime, clock=lambda: self.now)
        track = PersonalTrack.register(cold, self.numbers, reviewed=token, authorized=True)
        self.assertEqual((track.root / 'registration.json').read_bytes(), retained)
        from adp.discovery_schema import digest
        self.assertEqual(track.link['snapshot'], digest(before['snapshot']))
        self.assertEqual(len(track.links()), 1)
        self.assertEqual(self.c.memory.inspect(), canonical)
        self.assertEqual(self.requests, [])
        PersonalTrack.register(cold, self.numbers, reviewed=token, authorized=True)
        with self.assertRaises(ADPError):
            PersonalTrack.register(cold, self.numbers, reviewed='wrong-registration', authorized=True)
        from adp.discovery_types import Selection
        with self.assertRaises(ADPError):
            PersonalTrack.register(cold, self.numbers, reviewed=token, authorized=True,
                selector=Selection(self.rid, maximum_tasks=7))
        self.assertEqual(len(track.links()), 1)

    def test_interrupted_registration_reconnect_keeps_original_raw_witness(self):
        self.interrupted_attach('registration')

    def test_interrupted_shared_link_reconnect_keeps_original_raw_witness(self):
        self.interrupted_attach('local-link')

    def test_required_governing_source_change_or_unavailability_refuses(self):
        primary = self.transport.api.responses[self.prefix + '/issues/1'].body
        primary['body'] += '\nArchitecture: https://github.com/' + self.name + '/issues/2'
        _, token = self.start_registration()
        canonical = self.c.memory.inspect()
        from adp.discovery_github import Response
        route = self.prefix + '/issues/2'
        response = self.transport.api.responses[route]
        self.transport.api.responses[route] = Response(403, None)
        with self.assertRaises(ADPError):
            PersonalTrack.register(self.c, self.numbers, reviewed=token, authorized=True)
        self.transport.api.responses[route] = response
        response.body['body'] += ' Changed governing requirement.'
        with self.assertRaises(ADPError):
            PersonalTrack.register(self.c, self.numbers, reviewed=token, authorized=True)
        self.assertEqual(self.c.memory.inspect(), canonical)
        self.assertFalse((self.personal.state / 'track-link.json').exists())
        self.assertEqual(self.requests, [])

    def test_prequalified_required_context_metadata_drift_refuses_registration(self):
        """Closing metadata drift on a real, independently completed blocker must stop registration."""
        from types import SimpleNamespace
        from adp.discovery_github import Response
        from adp.discovery_schema import key
        from adp.discovery_types import Identity
        from discovery_fixtures import Authority, assessed
        self.choices = replace(self.choices, governing_labels=('governed',), governing_assignees=True)
        native = self.transport.api.responses
        blocker = native[self.prefix + '/issues/2'].body
        blocker.update(state='closed', state_reason='completed')
        edges = '/dependencies/blocked_by?per_page=100&page=1'
        native[self.prefix + '/issues/2' + edges] = Response(200, [])
        native[self.prefix + '/issues/1' + edges] = Response(200, [blocker])
        self.enroll()
        self.numbers = (1, 3)
        with self.assertRaisesRegex(ADPError, 'Initial task prerequisites'):
            PersonalTrack.registration(self.c, self.numbers)
        authority = Authority()
        def reviews(snapshots):
            return tuple(authority.sign(snapshots, replace(r, evidence=None,
                completed=r.identity.issue_id == blocker['node_id']))
                for r in assessed(snapshots[0], authority, observed_at=self.now, expires_at=self.now + 300))
        self.c.readiness_authority = authority
        self.c.readiness = SimpleNamespace(reviews=reviews)
        _, token = PersonalTrack.registration(self.c, self.numbers)
        metadata = 'issue:' + key(Identity(self.rid, blocker['node_id'])) + ':metadata:'
        canonical = self.c.memory.inspect()
        get = self.transport.get
        inventory = self.prefix + '/issues?state=all&sort=created&direction=asc&per_page=100&page=1'
        for field in ('labels', 'assignees'):
            calls = 0
            def closing(path):
                nonlocal calls
                response = get(path)
                if path == inventory:
                    calls += 1
                    if calls == 2:
                        rows = deepcopy(response.body)
                        row = next(r for r in rows if r['number'] == 2)
                        row[field] = [{'id': 918, 'name': 'governed'}] if field == 'labels' else [{'id': 918, 'login': 'new-owner'}]
                        return Response(200, rows)
                return response
            with self.subTest(field=field), patch.object(self.transport, 'get', side_effect=closing):
                with self.assertRaisesRegex(ADPError, 'Required registration context observation is incomplete'):
                    PersonalTrack.register(self.c, self.numbers, reviewed=token, authorized=True)
                self.assertEqual(calls, 2)
                coverage = self.c.current_observation.snapshot.coverage
                self.assertTrue(any(c.name == metadata + field and c.status == 'CHANGED' for c in coverage))
        self.assertEqual(self.c.memory.inspect(), canonical)
        self.assertFalse((self.personal.state / 'track-link.json').exists())
        self.assertEqual(self.requests, [])

    def test_unrelated_future_graph_unknown_is_retained_without_current_veto(self):
        """Task reads omit future edges. INIT retains unrelated UNKNOWN but stops on denied discovery."""
        from adp.discovery_github import Response
        from adp.discovery_schema import digest, key
        from adp.discovery_types import Identity
        from adp.personal_storage import PersonalBlocked
        _, token = self.start_registration()
        canonical = self.c.memory.inspect()
        calls = len(self.transport.calls)
        route = self.prefix + '/issues/2/dependencies/blocked_by?per_page=100&page=1'
        self.transport.api.responses[route] = Response(403, None)
        future = Identity(self.rid, self.transport.api.responses[self.prefix + '/issues/2'].body['node_id'])
        prefix = 'issue:' + key(future)
        scoped = self.c.fresh()
        self.assertTrue(any(c.name == prefix + ':context' and c.status == 'UNKNOWN' for c in scoped.snapshot.coverage))
        self.assertNotIn(route, self.transport.calls[calls:])
        with self.assertRaises(PersonalBlocked) as refused:
            PersonalTrack.registration(self.c, self.numbers)
        self.assertEqual(refused.exception.reason, 'REQUIRED_TASK_OBSERVATION_INCOMPLETE')
        self.assertIn(route, self.transport.calls[calls:])
        self.transport.api.responses[route] = Response(503, None)
        view, current = PersonalTrack.registration(self.c, self.numbers)
        self.assertEqual(current, token)
        coverage = prefix + ':blocked_by'
        self.assertTrue(any(c['name'] == coverage and c['status'] == 'UNKNOWN' for c in view['snapshot']['coverage']))
        track = PersonalTrack.register(self.c, self.numbers, reviewed=token, authorized=True)
        retained = read_private(track.root / 'registration.json')['view']
        self.assertTrue(any(c['name'] == coverage and c['status'] == 'UNKNOWN' for c in retained['snapshot']['coverage']))
        self.assertEqual(track.link['snapshot'], digest(retained['snapshot']))
        self.assertEqual(self.c.memory.inspect(), canonical)
        self.assertEqual(self.requests, [])


class RegistrationCLIBase(TrackFixture):
    def registration_cli(self, action, *, reviewed=None, authorized=False):
        from adp.cli import parser
        from adp.personal_cli import run
        words = ['personal', action, '--repo', str(self.a), '--remote', 'forge',
            '--directory', str(self.personal.directory)]
        for number in (1, 2, 3):
            words += ['--track-issue', str(number)]
        if reviewed is not None:
            words += ['--reviewed', reviewed]
        if authorized:
            words += ['--authorize-memory-write']
        return run(parser().parse_args(words), runtime=self.runtime, clock=lambda: self.now)

    def current_registration(self):
        from personal_fixtures import NativePersonalReads
        self.enroll()
        patch('adp.personal_cli.PersonalGitHubRead', return_value=self.transport).start()
        patch('adp.personal_cli.GitHubValidationHTTP', return_value=NativePersonalReads(self)).start()
        patch('adp.personal_cli.discovery_token', return_value='controlled-token').start()
        proposed, code = self.registration_cli('track-preview')
        self.assertEqual((code, proposed['status']), (0, 'TRACK_PROPOSED'))
        canonical = self.c.memory.inspect()
        CurrentRegistrationTests.incidental(self)
        enrolled, code = self.registration_cli('track-enroll', reviewed=proposed['approval'], authorized=True)
        self.assertEqual((code, enrolled['status']), (0, 'TRACK_ENROLLED'))
        self.c = PersonalCoordinator(self.personal, self.transport, None, runtime=self.runtime, clock=lambda: self.now)
        self.track = self.c.track
        self.assertEqual(self.c.memory.inspect(), canonical)
        self.assertEqual(self.requests, [])
        return proposed['approval']


class CurrentRegistrationCLITests(RegistrationCLIBase):
    def test_real_cli_registers_after_incidental_future_refresh(self):
        self.current_registration()


import test_current_cli as next_cli


class RegistrationReplayTests(TrackFixture):
    add_native = next_cli.CurrentNextCLITests.add_native
    settled = next_cli.CurrentNextCLITests.settled
    cli = next_cli.CurrentNextCLITests.cli
    successor = next_cli.CurrentNextCLITests.successor

    def test_original_registration_replay_survives_additional_admitted_identity(self):
        self.successor(False)
        track = PersonalTrack(self.c)
        self.assertEqual(len(track.originals), 4)
        registration = read_private(track.root / 'registration.json')
        before = self.c.memory.inspect()
        replay = PersonalTrack.register(self.c, (1, 2, 3), reviewed=registration['approval'], authorized=True)
        self.assertEqual(replay.index, track.index)
        self.assertEqual(len(replay.originals), 4)
        with self.assertRaises(ADPError):
            PersonalTrack.register(self.c, (1, 2, 3, 4), reviewed=registration['approval'], authorized=True)
        self.assertEqual(self.c.memory.inspect(), before)
        self.assertEqual(self.requests, [])
