"""Current single-store enrollment; real local Git, synthetic native reads."""
import sys
from pathlib import Path
from copy import deepcopy
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.extend((str(ROOT / 'tests'), str(ROOT / 'tests_m7')))
from personal_fixtures import PersonalFixture
from test_config import snapshot
from adp.errors import ADPError
from adp.personal_enrollment import apply_personal
from adp.personal_storage import approval
from adp.schema import encode
from adp.storage import atomic


class CurrentPersonalEnrollmentTests(PersonalFixture):
    def test_private_destination_requires_the_exact_protected_marker(self):
        """A usable empty directory cannot authorize a malformed, foreign or unprotected marker."""
        plan, original, docs = self.plan()
        token = approval(plan)
        pointer = Path(plan['effects']['marker'])
        pointer.parent.mkdir(mode=0o700)
        self.directory.mkdir(mode=0o700)
        expected = {'schema_version': 1, 'directory': str(self.directory), 'approval': token}
        for change in ({'schema_version': True}, {'directory': str(self.base / 'other')},
                       {'approval': 'other'}, {'unexpected': True}, {}):
            with self.subTest(change=tuple(change)):
                atomic(pointer, encode({**expected, **change}))
                if not change:
                    pointer.chmod(0o644)
                before = snapshot(self.base)
                with self.assertRaises(ADPError):
                    self.plan(approved=token)
                with self.assertRaises(ADPError):
                    apply_personal(plan, original, docs, approved=token, authorized=True,
                        transport=self.transport, clock=lambda: self.now)
                self.assertEqual(snapshot(self.base), before)
        pointer.unlink()
        before = snapshot(self.base)
        self.now = plan['window']['expires_at']
        with self.assertRaisesRegex(ADPError, 'expired'):
            self.plan(approved=token)
        self.assertEqual(snapshot(self.base), before)

    def test_current_personal_enrollment_one_store_and_repeat_preserves_owner(self):
        before = snapshot(self.base)
        plan, original, docs = self.plan()
        self.assertEqual(plan['schema_version'], 3)
        self.assertIsNone(plan['backup_repository'])
        self.assertEqual(snapshot(self.base), before)
        personal = apply_personal(plan, original, docs, approved=approval(plan), authorized=True,
                                  transport=self.transport, clock=lambda: self.now)
        observed = personal.memory().inspect()
        self.assertEqual(observed['state']['execution']['schema_version'], 3)
        self.assertTrue(observed['local_owner'])
        self.assertFalse((self.directory / 'memory').exists())
        self.assertFalse((self.directory / 'coordination').exists())
        self.assertTrue((self.directory / 'coordination.git').is_dir())
        self.assertFalse((self.directory / 'coordination.git/index').exists())
        again = apply_personal(plan, original, docs, approved=approval(plan), authorized=True,
                              transport=self.transport, clock=lambda: self.now)
        self.assertEqual(again.memory().inspect(), observed)
        self.transport.api.responses[self.prefix + '/issues/1'].body['updated_at'] = '2026-12-07T00:00:00Z'
        refreshed, witness, governance = self.plan(approved=approval(plan))
        self.assertEqual(approval(refreshed), approval(plan))
        same = apply_personal(refreshed, witness, governance, approved=approval(plan), authorized=True,
                              transport=self.transport, clock=lambda: self.now)
        self.assertEqual(same.intent, personal.intent)
        self.assertEqual(same.memory().inspect(), observed)

    def test_old_plan_refuses_before_any_setup_or_marker_write(self):
        plan, original, docs = self.plan()
        old = deepcopy(plan); old['schema_version'] = 1
        old['effects'] = {k:v for k,v in old['effects'].items() if k not in ('store','control','inbox')}
        old['effects'].update(coordination=str(self.directory/'coordination'),
            coordination_remote=str(self.directory/'coordination.git'), memory=str(self.directory/'memory'))
        old.pop('backup_repository')
        before = snapshot(self.base)
        with patch('adp.personal_enrollment.selection', side_effect=AssertionError('Refuse format before external observation')):
            with self.assertRaises(ADPError):
                apply_personal(old, original, docs, approved=approval(old), authorized=True,
                               transport=self.transport, clock=lambda:self.now)
        self.assertEqual(snapshot(self.base), before)
        self.assertFalse(self.directory.exists())
        self.assertFalse(Path(plan['effects']['marker']).exists())
        self.directory.mkdir(mode=0o700)
        atomic(self.directory/'personal.json',encode({'schema_version':1,'kind':'PERSONAL','phase':'PREPARED',
            'plan':old,'original':original,'governance':docs,'approval':approval(old)}))
        before=snapshot(self.base)
        with self.assertRaises(ADPError):
            apply_personal(plan,original,docs,approved=approval(plan),authorized=True,
                transport=self.transport,clock=lambda:self.now)
        self.assertEqual(snapshot(self.base),before)
        self.assertFalse(Path(plan['effects']['marker']).exists())
