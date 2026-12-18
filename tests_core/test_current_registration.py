"""Registration consent binds its decision; raw snapshots remain witnesses."""
from copy import deepcopy
from dataclasses import replace
from unittest.mock import patch

from adp.errors import ADPError
from adp.personal_runner import PersonalCoordinator
from adp.personal_storage import read_private
from adp.personal_track import PersonalTrack
from personal_track_fixtures import TrackFixture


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
        retained = (self.personal.state / 'track/registration.json').read_bytes()
        canonical = self.c.memory.inspect()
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
        # Narrow consumer qualification, not a new supported admission route:
        # ordinary pre-link c.fresh still refuses native prerequisites pending
        # independent acceptance. Supply its already-qualified read operand only.
        from adp.discovery_github import Response
        from adp.personal_enrollment import selection
        self.choices = replace(self.choices, governing_labels=('governed',), governing_assignees=True)
        self.enroll()
        self.numbers = (1, 2, 3)
        route = self.prefix + '/issues/1/dependencies/blocked_by?per_page=100&page=1'
        self.transport.api.responses[route] = Response(200, [self.transport.api.responses[self.prefix + '/issues/2'].body])
        consistent, _ = selection(self.a, 'forge', self.rid, self.transport, task=1)
        with patch.object(self.c, 'fresh', return_value=consistent):
            _, token = PersonalTrack.registration(self.c, self.numbers)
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
                drifted, _ = selection(self.a, 'forge', self.rid, self.transport, task=1)
            self.assertTrue(any(c.name.endswith(':metadata:' + field) and c.status == 'CHANGED' for c in drifted.snapshot.coverage))
            with self.subTest(field=field), patch.object(self.c, 'fresh', return_value=drifted), self.assertRaises(ADPError):
                PersonalTrack.register(self.c, self.numbers, reviewed=token, authorized=True)
        self.assertFalse((self.personal.state / 'track-link.json').exists())
        self.assertEqual(self.requests, [])

    def test_unrelated_future_graph_unknown_is_retained_without_current_veto(self):
        _, token = self.start_registration()
        canonical = self.c.memory.inspect()
        calls = len(self.transport.calls)
        from adp.discovery_github import Response
        route = self.prefix + '/issues/2/dependencies/blocked_by?per_page=100&page=1'
        self.transport.api.responses[route] = Response(403, None)
        view, current = PersonalTrack.registration(self.c, self.numbers)
        self.assertEqual(current, token)
        from adp.discovery_schema import digest, key
        from adp.discovery_types import Identity
        future = Identity(self.rid, self.transport.api.responses[self.prefix + '/issues/2'].body['node_id'])
        coverage = 'issue:' + key(future) + ':context'
        self.assertTrue(any(c['name'] == coverage and c['status'] == 'UNKNOWN' for c in view['snapshot']['coverage']))
        self.assertNotIn(route, self.transport.calls[calls:])  # Initial setup reads are historical.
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
