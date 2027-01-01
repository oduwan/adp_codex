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
from adp.personal_enrollment import apply_personal, require_private_destination
from adp.personal_storage import approval, complete_setup, load_state, persist_intent
from adp.schema import encode
from adp.storage import atomic


class CurrentPersonalEnrollmentTests(PersonalFixture):
    def test_only_a_missing_child_needs_write_access_to_its_parent(self):
        """An existing protected destination remains usable below a read-only parent."""
        plan, original, docs = self.plan()
        token = approval(plan)
        self.directory.mkdir(mode=0o700)
        self.directory.chmod(0o700)
        self.addCleanup(self.base.chmod, self.base.stat().st_mode & 0o7777)
        self.base.chmod(0o500)
        before = snapshot(self.base)
        self.assertEqual(require_private_destination(plan['effects'], token), (None, None))
        self.assertEqual(snapshot(self.base), before)
        enrolled = apply_personal(plan, original, docs, approved=token, authorized=True,
                                  transport=self.transport, clock=lambda: self.now)
        self.assertEqual(enrolled.intent['phase'], 'ENROLLED')
        self.assertEqual(self.base.stat().st_mode & 0o777, 0o500)

    def prepare_before_coordination(self):
        plan, original, docs = self.plan()
        effects, token = plan['effects'], approval(plan)
        def apply():
            return apply_personal(plan, original, docs, approved=token, authorized=True,
                                  transport=self.transport, clock=lambda: self.now)
        with patch('adp.personal_enrollment.complete_setup', side_effect=InterruptedError('before M1')):
            with self.assertRaisesRegex(InterruptedError, 'before M1'):
                apply()
        return effects, token, apply

    def test_prepared_control_lock_needs_a_usable_destination_without_repair(self):
        """Check lock creation and read-write access only while the original setup needs them."""
        effects, token, apply = self.prepare_before_coordination()
        control = Path(effects['control'])
        control.mkdir(mode=0o500)
        lock = control / 'lock'
        with self.assertRaises(PermissionError):
            require_private_destination(effects, token)
        self.assertFalse(lock.exists())
        self.assertEqual(control.stat().st_mode & 0o777, 0o500)
        control.chmod(0o700)
        lock.touch(mode=0o400)
        before = snapshot(self.base)
        with self.assertRaisesRegex(ADPError, 'owner read and write'):
            require_private_destination(effects, token)
        self.assertEqual(snapshot(self.base), before)
        lock.chmod(0o600)
        control.chmod(0o500)
        before = snapshot(self.base)
        with self.assertRaises(PermissionError):
            require_private_destination(effects, token)
        self.assertEqual(snapshot(self.base), before)
        control.chmod(0o700)
        prepared, observed = require_private_destination(effects, token)
        self.assertIsNone(observed)
        enrolled = apply()
        self.assertEqual(enrolled.intent, {**prepared.intent, 'phase': 'ENROLLED'})
        lock.chmod(0o400)
        before = snapshot(self.base)
        current, observed = require_private_destination(effects, token)
        self.assertEqual(current.intent, enrolled.intent)
        self.assertEqual(observed, enrolled.memory().inspect())
        self.assertEqual(apply().intent, enrolled.intent)
        self.assertEqual(snapshot(self.base), before)

    def test_prepared_init_needs_writable_store_and_readable_inbox(self):
        """Native init writes the store. A readable, searchable empty inbox suffices for setup."""
        effects, token, apply = self.prepare_before_coordination()
        store, inbox = Path(effects['store']), Path(effects['inbox'])
        store.mkdir(mode=0o500)
        with self.assertRaises(PermissionError):
            require_private_destination(effects, token)
        self.assertEqual(list(store.iterdir()), [])
        self.assertEqual(store.stat().st_mode & 0o777, 0o500)
        store.chmod(0o700)
        inbox.mkdir(mode=0o300)
        self.addCleanup(inbox.chmod, 0o700)
        with self.assertRaises(PermissionError):
            require_private_destination(effects, token)
        self.assertEqual(inbox.stat().st_mode & 0o777, 0o300)
        inbox.chmod(0o500)
        prepared, observed = require_private_destination(effects, token)
        self.assertIsNone(observed)
        self.assertEqual(apply().intent, {**prepared.intent, 'phase': 'ENROLLED'})
        self.assertEqual(inbox.stat().st_mode & 0o777, 0o500)
        self.assertEqual(list(inbox.iterdir()), [])

    def test_prepared_setup_needs_read_write_locks_until_enrolled(self):
        """Only a writer needs owner read and write bits. Restore the original setup without renewal."""
        effects, token, apply = self.prepare_before_coordination()
        marker = Path(effects['marker'])
        prepared, observed = require_private_destination(effects, token)
        self.assertIsNone(observed)
        self.assertEqual(prepared.intent['phase'], 'PREPARED')
        before = snapshot(self.base)
        locks = [marker.parent / 'lock', self.directory / 'lock']
        for lock in locks:
            for mode in (0o400, 0o200):
                with self.subTest(directory=lock.parent.name, mode=oct(mode)):
                    lock.chmod(mode)
                    for check in (lambda: require_private_destination(effects, token), apply):
                        with self.assertRaisesRegex(ADPError, 'owner read and write'):
                            check()
                        self.assertEqual(lock.stat().st_mode & 0o777, mode)
                    lock.chmod(0o600)
                    self.assertEqual(snapshot(self.base), before)
        enrolled = apply()
        self.assertEqual(enrolled.intent, {**prepared.intent, 'phase': 'ENROLLED'})
        for lock in locks:
            lock.chmod(0o400)
        before = snapshot(self.base)
        current, observed = require_private_destination(effects, token)
        self.assertEqual(current.intent, enrolled.intent)
        self.assertEqual(observed, enrolled.memory().inspect())
        self.assertEqual(apply().intent, enrolled.intent)
        self.assertEqual(snapshot(self.base), before)

    def test_private_destination_requires_the_exact_protected_marker(self):
        """A usable empty directory cannot authorize a malformed, foreign or unprotected marker."""
        plan, original, docs = self.plan()
        token = approval(plan)
        pointer = Path(plan['effects']['marker'])
        pointer.parent.mkdir(mode=0o700)
        self.directory.mkdir(mode=0o700)
        expected = {'schema_version': 1, 'directory': str(self.directory), 'approval': token}
        for change in ({'schema_version': True}, {'schema_version': 1.0}, {'directory': str(self.base / 'other')},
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

    def test_interrupted_setup_requires_the_original_integer_marker(self):
        """A retained PREPARED object must still authenticate its marker before initializing M1."""
        effects, token, apply = self.prepare_before_coordination()
        prepared = load_state(self.directory)
        pointer = Path(effects['marker'])
        original = pointer.read_bytes()
        for version in (True, 1.0):
            with self.subTest(version=repr(version)):
                atomic(pointer, encode({'schema_version': version, 'directory': str(self.directory), 'approval': token}))
                before = snapshot(self.base)
                with self.assertRaises(ADPError):
                    load_state(self.directory)
                with self.assertRaises(ADPError):
                    complete_setup(prepared)
                self.assertEqual(snapshot(self.base), before)
        atomic(pointer, original)
        self.assertEqual(apply().intent, {**prepared.intent, 'phase': 'ENROLLED'})

    def test_saved_inputs_must_match_before_marker_or_prepared_write(self):
        """A semantic approval cannot authorize an internally inconsistent setup, even on first write."""
        from adp.discovery_schema import digest
        plan, original, docs = self.plan()
        token = approval(plan)
        self.assertEqual(approval(dict(plan, discovery_digest=digest('other observation'))), token)
        before = snapshot(self.base), len(self.transport.calls)
        for field in ('original_digest', 'governance_digest'):
            changed = dict(plan, **{field: digest('different')})
            if field == 'original_digest':
                self.assertEqual(approval(changed), token)
            with self.assertRaisesRegex(ADPError, 'Retained original or governance evidence changed'):
                apply_personal(changed, original, docs, approved=approval(changed), authorized=True,
                               transport=self.transport, clock=lambda: self.now)
            with self.assertRaisesRegex(ADPError, 'Retained original or governance evidence changed'):
                persist_intent(self.directory, changed, original, docs)
            self.assertEqual((snapshot(self.base), len(self.transport.calls)), before)
            self.assertFalse(self.directory.exists() or Path(plan['effects']['marker']).exists())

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
        self.assertNotEqual(refreshed['original_digest'], plan['original_digest'])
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
        # Version 2 lacked the independent current work contract.
        prior = dict(plan, schema_version=2, criterion='original-ticket:' + original['revision'])
        prior.pop('contract_digest')
        prior.pop('contract_policy')
        # Construct the retired wire value without a production compatibility writer.
        from adp.discovery_schema import digest
        window = old['window']
        retired = '.'.join(('p1', str(window['issued_at']), str(window['expires_at']), window['nonce'], digest(old)))
        before = snapshot(self.base)
        with patch('adp.personal_enrollment.selection', side_effect=AssertionError('Refuse format before external observation')):
            previous = '.'.join(('p1', str(window['issued_at']), str(window['expires_at']), window['nonce'], digest(prior)))
            with self.assertRaises(ADPError):
                approval(prior)
            with self.assertRaises(ADPError):
                apply_personal(prior, original, docs, approved=previous, authorized=True,
                               transport=self.transport, clock=lambda:self.now)
            with self.assertRaises(ADPError):
                apply_personal(old, original, docs, approved=retired, authorized=True,
                               transport=self.transport, clock=lambda:self.now)
        self.assertEqual(snapshot(self.base), before)
        self.assertFalse(self.directory.exists())
        self.assertFalse(Path(plan['effects']['marker']).exists())
        self.directory.mkdir(mode=0o700)
        atomic(self.directory/'personal.json',encode({'schema_version':1,'kind':'PERSONAL','phase':'PREPARED',
            'plan':old,'original':original,'governance':docs,'approval':retired}))
        before=snapshot(self.base)
        with self.assertRaises(ADPError):
            apply_personal(plan,original,docs,approved=approval(plan),authorized=True,
                transport=self.transport,clock=lambda:self.now)
        self.assertEqual(snapshot(self.base),before)
        self.assertFalse(Path(plan['effects']['marker']).exists())
