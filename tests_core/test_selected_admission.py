"""Actual preparation/Worker ownership with synthetic native reads and results.

No model process, live repository, pilot data or external effect is used.
"""
from copy import deepcopy
from dataclasses import replace
import hashlib
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.extend((str(Path(__file__).resolve().parents[1] / 'tests'),
                 str(Path(__file__).resolve().parents[1] / 'tests_m7')))
from adp.discovery_types import ReadinessReview
from adp.errors import ADPError
from adp.guard_types import data
from adp.personal_track_preparation import selected_admission, review_material
from adp.personal_track import PersonalTrack
from adp.personal_workers import model_context, prompt
from discovery_fixtures import Authority
from personal_track_fixtures import TrackFixture
from personal_fixtures import NativePersonalReads
from network_fixtures import gv
from test_worker_context import context


class AdmissionFixture(TrackFixture):
    def register_prerequisite(self, *, prospective=False):
        # Native Issue 1 is closed AND independently assessed completed. Closure
        # alone is deliberately insufficient. Issue 2 is the selected original.
        for row in self.transport.api.responses[self.prefix + '/issues?state=all&sort=created&direction=asc&per_page=100&page=1'].body:
            if row['number'] == 1:
                row.update(state='closed', state_reason='completed')
        self.choices = replace(self.choices, issue=2, branch='work/issue-2', github_ci=False, seconds=3600,
            recoverable_execution=prospective)
        authority = Authority()
        fixture = self
        class Prerequisite:
            def reviews(self, snapshots):
                native = snapshots[0]
                if len(native.issues) == 1 and native.issues[0].number == 2:
                    return ()
                dependency = next(i for i in native.issues if i.number == 1)
                review = ReadinessReview(dependency.identity, 'Original prerequisite delivered',
                    ('Native prerequisite acceptance',), ('project:independent-policy',),
                    specification='KNOWN', policy='KNOWN', completed=True,
                    observed_at=native.observed_at, expires_at=fixture.now + 3600)
                return (authority.sign(snapshots, review),)
        self.enroll(NativePersonalReads(self))
        self.c.readiness, self.c.readiness_authority = Prerequisite(), authority
        _, token = PersonalTrack.registration(self.c, (2, 3))
        self.track = PersonalTrack.register(self.c, (2, 3), reviewed=token, authorized=True)
        # Registration owns the independent prerequisite claim. Execution
        # consumes that identity and hydrates only the selected Issue.
        dependencies = tuple(r.identity for r in self.track.admitted_reviews() if r.completed)
        self.assertEqual(dependencies, (next(i.identity for i in self.track.seed().issues if i.number == 1),))
        self.store = self.base / 'track-forge.git'
        self.store.mkdir()
        gv(self.store, 'init', '--bare', '--initial-branch=trunk')
        gv(self.store, 'fetch', '--no-tags', '--no-write-fetch-head', '--no-auto-maintenance', str(self.a), gv(self.a, 'rev-parse', 'HEAD'))
        gv(self.store, 'update-ref', 'refs/heads/trunk', gv(self.a, 'rev-parse', 'HEAD'))
        if prospective:
            from test_development_evidence import prospective_results
            prospective_results(self)
        self.c.initialize_run()
        if prospective: self.c.open_task_clock()
        return dependencies

    def selected_ready(self, *, prospective=False):
        dependencies = self.register_prerequisite(prospective=prospective)
        full = dict(self.c.context('original'), prompt_version=8)
        worker = self.c.workers.execute('original', full, self.a)
        row = self.c.record()
        row.update(original_review=worker['request']['id'], phase='FEATURE')
        self.c.save(row)
        from adp.personal_track_preparation import prepare
        self.packet = prepare(self.track)
        self.assertEqual(self.packet.dependencies, dependencies)
        return self.packet


class SelectedAdmissionTests(AdmissionFixture):
    def test_direct_prerequisite_witnesses_checked_before_scope(self):
        """An unarchived direct Issue needs both its baseline and its exact original."""
        from test_config import snapshot
        from test_ticket_capacity import fill_archive
        dependency, = self.register_prerequisite()
        self.assertNotIn(dependency, self.track.originals)
        from adp.discovery_schema import digest
        from adp.storage import atomic
        fill_archive(self.track, 70)
        folder = self.track.archive.directory
        context = self.c.scope_context()
        direct, = [o for o in context['track_preparation']['originals'] if o['issue']['identity'] == data(dependency)]
        copy = folder / ('original-' + digest(direct) + '.json')
        atomic(copy, b'{}', replace=False)
        before = snapshot(folder)
        with self.assertRaisesRegex(ADPError, 'Immutable ticket evidence differs'):
            self.c.preview_scope()
        with self.assertRaisesRegex(ADPError, 'Immutable ticket evidence differs'):
            self.c.workers.execute('original', context, self.a)
        self.assertEqual(snapshot(folder), before)
        self.assertEqual((self.c.workers.records(), self.requests), ([], []))
        self.assertEqual(self.c.memory.inspect()['state']['assignment_sequence'], 0)
        copy.rename(self.base / 'disputed')
        self.c.preview_scope()
        worker = self.c.workers.execute('original', context, self.a)
        self.assertEqual(worker['phase'], 'ACCOUNTED')
        self.assertEqual(len(list(folder.glob('*.json'))), 72)
        self.assertEqual(self.track.archive.original(self.track.archive.frozen_reference(dependency)).issue.identity, dependency)

    def test_actual_ready_and_scope_judgment_reach_every_downstream_role(self):
        packet = self.selected_ready()
        self.c.prepare_feature()
        scope = self.c.original_approval()
        before = deepcopy(self.c.memory.inspect())
        files = {p.name: p.read_bytes() for p in self.c.workers.directory.glob('*.json')}
        # Projection consumes the genuine archive, not another preparer/reviewer.
        with patch('adp.ticket_preparation.TicketPreparer.prepare', side_effect=AssertionError('No repeated preparation')):
            admission = selected_admission(self.track)
            full = self.c.context('develop')
        self.assertEqual(full['selected_admission'], admission)
        self.assertEqual(admission['original_issue_revision'], packet.original_issue_revision)
        self.assertEqual(admission['work_version'], full['work_version'])
        self.assertEqual(admission['identity'], data(packet.identity))
        self.assertEqual(admission['status'], 'READY')
        self.assertEqual(admission['readiness']['specification'], 'KNOWN')
        self.assertEqual(admission['readiness']['policy'], 'KNOWN')
        self.assertFalse(admission['readiness']['completed'])
        self.assertEqual(admission['scope_review']['judgment'], scope['observation']['result'])
        self.assertEqual(admission['scope_review']['request'], scope['request']['id'])
        self.assertEqual(admission['scope_review']['receipt'], scope['observation']['receipt'])
        self.assertEqual(admission['preparation'], packet.preparation_reference)
        self.assertEqual(full['prerequisites']['issues'][0]['number'], 1)
        material = review_material(scope['context'])['native_prerequisites']
        expected = {k: v for k, v in material.items() if k != 'coverage'}
        expected['unavailable_observations'] = [r for r in material['coverage'] if r['status'] != 'COMPLETE']
        self.assertEqual(full['prerequisites'], expected)
        for role in ('develop', 'candidate', 'code', 'product'):
            material = context(role)
            material.update(prompt_version=11 if role == 'product' else 10,
                contract_policy={'governing_labels': [], 'governing_assignees': False}, selected_admission=admission)
            if role == 'product': material['acceptance_policy'] = {'github_ci': 'NOT_REQUIRED'}
            visible = model_context(role, material)
            self.assertEqual(visible['selected_admission'], admission)
            self.assertIn('instead of obtaining it again', prompt(role, material))
            self.assertIn('governance remains binding', prompt(role, material))
        self.assertEqual(len(self.requests), 1)
        self.assertEqual(self.c.memory.inspect(), before)
        self.assertEqual(files, {p.name: p.read_bytes() for p in self.c.workers.directory.glob('*.json')})
        self.assertEqual(prompt('original', scope['context']), scope['request']['prompt'])

    def test_missing_or_changed_packet_never_becomes_ready(self):
        self.selected_ready()
        path = self.personal.state / 'prepared-track.json'
        retained = path.read_bytes()
        path.unlink()
        with self.assertRaisesRegex(ADPError, 'no retained prepared admission'):
            selected_admission(self.track)
        path.write_bytes(retained)
        path.chmod(0o600)
        changed = json.loads(retained)
        changed['bundle'] = 'f' * 64
        path.write_text(json.dumps(changed))
        with self.assertRaisesRegex(ADPError, 'admission changed'):
            selected_admission(self.track)
        self.assertEqual(len(self.requests), 1)

    def test_nonpass_scope_and_changed_current_work_never_project_ready(self):
        self.selected_ready()
        scope = self.c.original_approval()
        path = self.c.workers.directory / (scope['request']['id'] + '.json')
        retained = path.read_bytes()
        changed = deepcopy(scope)
        changed['observation']['result'].update(outcome='UNKNOWN', approved=False, criteria=[])
        path.write_text(json.dumps(changed))
        with self.assertRaises(ADPError): selected_admission(self.track)
        path.write_bytes(retained)
        issue = self.c.contract_issue()
        with patch.object(self.c, 'contract_issue', return_value=replace(issue, body='Changed selected work')):
            with self.assertRaisesRegex(ADPError, 'approval context differs'): selected_admission(self.track)
        self.assertEqual(len(self.requests), 1)


class HistoricalPromptTests(unittest.TestCase):
    def test_frozen_original_renderers_match_accepted_baseline(self):
        # The same 8809eccc renderer with the current marked, direct Scope
        # fixture. Pin the actual bytes before comparing the older projection.
        marked = {
            'original:5': '187efa4e7abd7ba96ba1fbd735d90bd201611d4235a0fc1aaad2d16a7d361b0b',
            'original:6': 'df7492702e828a8dacd479495cbd44248fa11915ff51b542c328fe661f9dda92',
            'original:8': 'e5493d8397e493142876e5d5003fc9ec100a95d91b2343e682875c9f828d4a5d',
        }
        # SHA256 of synthetic test_worker_context.context prompts at 8809eccc.
        expected = {
            'original:5': '22ec56daa01ccc4fa0304e26eb10975964226cb7fe820751cc462aca25ba209e',
            'original:6': '534366008e96d05cf2b4604f572c1899596e636fdda99ec9d4cc080bc7c726c1',
            'original:8': '539f948b3c0bb36db2b52dadb96ab3c5c2d6e96c2cc8f012df39235708a8a03d',
            'develop:5': '5498eb9070b49f9ef4c84e972831967d54a13d5ab3e393f2985b5218cc8f42d0',
            'develop:6': 'a06b1be4e9d2aa0c689f197d506dc05dbd8da919f4590cfde01411f4855b9d6f',
            'develop:8': '10908acf9453d7a278d23ca4bf62387bf620ac98a2aae85c11a9d0a47263148f',
            'candidate:5': '279f6634939d2e10d2818ed326a82c2d2a4e48d8ae6e23a236eba8526a9cd364',
            'candidate:6': 'd24383d6ea5d875dff975e4d3249020e3dcb7f0d64370d8e46871ea1f39f75d3',
            'candidate:8': '8806fa14b0e73991fd8977b1a57ec3090758c569eed1dd07031d4bdbe11f7713',
            'code:5': '306675f903af7189954dd2d8442030fd2d4893ef740113c2c8da3fed43cc913d',
            'code:6': 'ca7f63be8eee04a8eedb53486f63e6e2c799176fdf0f0a314041a78e47033a90',
            'code:8': '6500a4888665a22e253e8348b3010f12845e72686dd3866efc81871d966bb879',
            'product:5': 'd85940a4772f762d933862e7d18ab71c4574122a2ce2bbb92dee29330443270a',
            'product:6': '975f617e39f182c29c25dab90528df7d5d48d97afefc3463639847c35c4c10ff',
            'product:7': '8176a681faa88d4cfa7b6d5421d86271b21fdd075fed714e6f9e675031712f3c',
            'product:9': '3034d4beee490931f3345bfd50de70ce8806ddab947c83c0ac0cf1c2bba41c48',
        }
        for key, sha in expected.items():
            role, version = key.split(':')
            material = context(role)
            material['prompt_version'] = int(version)
            if int(version) in (8, 9):
                material['contract_policy'] = {'governing_labels': [], 'governing_assignees': False}
                if role == 'original': material['track_preparation']['contract_policy'] = material['contract_policy']
            if role == 'product' and int(version) in (6, 7, 9):
                material['acceptance_policy'] = {'github_ci': 'NOT_REQUIRED'}
            with self.subTest(key=key):
                rendered = prompt(role, material)
                if role == 'original':
                    self.assertEqual(hashlib.sha256(rendered.encode()).hexdigest(), marked[key])
                    retired = deepcopy(material)
                    bundle = retired['track_preparation']
                    for field in ('schema_version', 'readiness_reviews', 'readiness_review_version'):
                        del bundle[field]
                    bundle['originals'] = [{'issue': i} for i in bundle['snapshot']['issues']]
                    if version != '8':
                        del bundle['contract_policy']
                    with self.assertRaisesRegex(ADPError, 'Unsupported Track preparation format'):
                        prompt(role, retired)

                    # Preserve the frozen byte checks for every other field
                    # without allowing the retired bundle back into Scope.
                    instruction, payload = rendered.split('\n', 1)
                    visible = json.loads(payload)
                    scope = visible['track_preparation']
                    self.assertEqual(scope.pop('readiness_reviews'), [])
                    if version != '8':
                        scope['contract_policy'] = {}
                    rendered = instruction + '\n' + json.dumps(visible, sort_keys=True)
                self.assertEqual(hashlib.sha256(rendered.encode()).hexdigest(), sha)
