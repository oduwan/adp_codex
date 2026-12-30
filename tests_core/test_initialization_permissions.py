"""Disposable native initialization and exact personal setup continuation only."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.extend((str(ROOT / 'tests'), str(ROOT / 'tests_m7')))
from personal_fixtures import PersonalFixture
from current_personal_fixture import approved_apply
from test_config import snapshot
from adp.cli import parser
from adp.errors import ADPError, CanonicalPermissionError
from adp.git import git
from adp.memory import Memory, require_coordination_paths
from adp.personal_cli import run as cli_run
from adp.personal_enrollment import apply_personal, require_private_destination
from adp.personal_storage import approval, complete_setup, load_state


class InitializationPermissionTests(unittest.TestCase):
    def test_native_private_modes_override_umask_sharing_and_templates(self):
        script = '''
import json, os, stat, sys
from pathlib import Path
from adp.memory import Memory
p=Path(sys.argv[1]); mask=int(sys.argv[2],8); os.umask(mask)
m=Memory(p/'namespace','fixture:private-init',ref='refs/heads/adp/current',author=('Fixture','fixture@example.org'))
observed=m.initialize(authorized=True)
assert observed['health']=='SYNCED' and observed['state']['revision']==1
m.claim('fixture-owner'); m.add_task('original','a'*40)
assert m.inspect()['local_owner']
assert not (m.store/'template-marker').exists()
assert m._write_git('config','--get','core.sharedRepository').strip()==b'0600'
assert os.umask(mask)==mask
paths=[m.directory,*[p for p in m.directory.rglob('*') if p.is_dir()]]
assert all(stat.S_IMODE(p.stat().st_mode)==0o700 for p in paths if not p.is_relative_to(m.store)), paths
# Native Git deliberately sets SGID for shared0600. M1 permits it, while the
# exact-mode personal/evidence directories above must actually be0700.
assert all(stat.S_IMODE(p.stat().st_mode) in (0o700,0o2700) for p in paths if p.is_relative_to(m.store)), paths
assert not any(p.stat().st_mode & 0o022 for p in m.store.rglob('*'))
print(json.dumps({'health':'SYNCED','umask':oct(mask),'directories':len(paths),'store_mode':oct(m.store.stat().st_mode&0o777)}))
'''
        for mask in ('0022', '0002'):
            for shared in (False, True):
                with self.subTest(umask=mask, inherited_shared=shared), tempfile.TemporaryDirectory() as name:
                    root = Path(name); home = root / 'home'; home.mkdir(mode=0o700)
                    template = root / 'template'; template.mkdir(mode=0o700)
                    (template / 'template-marker').write_text('Unrelated user template')
                    (home / '.gitconfig').write_text('[init]\n templateDir = ' + str(template) +
                        ('\n[core]\n sharedRepository = group\n' if shared else '\n'))
                    env = {**os.environ, 'HOME': str(home), 'XDG_CONFIG_HOME': str(home), 'PYTHONPATH': str(ROOT)}
                    result = subprocess.run([sys.executable, '-B', '-c', script, str(root), mask],
                        cwd=ROOT, env=env, capture_output=True, text=True, timeout=60)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(json.loads(result.stdout)['store_mode'], '0o700')

    def test_actual_unsafe_canonical_directories_refuse_without_repair(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            for subject, mode in (('directory', 0o775), ('store', 0o775), ('control', 0o750), ('inbox', 0o777)):
                with self.subTest(subject=subject):
                    m = Memory(root / subject, 'fixture:unsafe', ref='refs/heads/adp/current',
                               author=('Fixture', 'fixture@example.org'))
                    m.directory.mkdir(mode=0o700)
                    path = getattr(m, subject)
                    if path != m.directory:
                        path.mkdir(mode=0o700)
                    path.chmod(mode)  # Deliberately unsafe disposable directory, not a mocked predicate.
                    before = snapshot(m.directory)
                    with self.assertRaises(CanonicalPermissionError): m.initialize(authorized=True)
                    with self.assertRaises(CanonicalPermissionError): m.inspect()
                    self.assertEqual(snapshot(m.directory), before)
                    self.assertEqual(path.stat().st_mode & 0o777, mode)


class PersonalInitializationTests(PersonalFixture):
    def apply(self, plan, original, docs):
        return apply_personal(plan, original, docs, approved=approval(plan), authorized=True,
                              transport=self.transport, clock=lambda: self.now)

    def test_actual_cli_apply_succeeds_under_group_umask_with_original_limits(self):
        """A group umask must not change the exact approved plan or spend an assignment."""
        plan, args = approved_apply(self)
        old = os.umask(0o002)
        try:
            report, code = cli_run(args, transport=self.transport, clock=lambda: self.now)
        finally:
            current = os.umask(old)
        self.assertEqual(current, 0o002)
        self.assertEqual((code, report['status']), (0, 'ENROLLED'), report['blockers'])
        personal = load_state(self.directory); observed = personal.memory().inspect()
        self.assertEqual(personal.intent['approval'], approval(plan))
        self.assertEqual(personal.plan, plan)
        self.assertTrue(observed['local_owner'])
        self.assertEqual(observed['state']['generation'], 1)
        self.assertEqual(observed['state']['revision'], 2)  # Initialization and independent claim.
        self.assertEqual(observed['state']['progress_guard'], {'schema_version': 1, 'requirements': {}, 'task_epochs': {}})
        self.assertEqual(observed['state']['assignment_sequence'], 0)
        self.assertEqual(list(personal.state.iterdir()), [])
        self.assertEqual(list(personal.memory().inbox.iterdir()), [])

    def test_native_init_interruption_resumes_original_prepared_setup(self):
        """A nonempty refs-free store passes the read-only destination check and resumes in place."""
        plan, original, docs = self.plan()
        def interrupted(path, *args, **kw):
            result = git(path, *args, **kw)
            if args[0] == 'init': raise InterruptedError('Fixture interruption after actual native init')
            return result
        with patch('adp.memory.git', side_effect=interrupted):
            with self.assertRaises(InterruptedError): self.apply(plan, original, docs)
        personal = load_state(self.directory); m = personal.memory()
        original_intent = (self.directory / 'personal.json').read_bytes()
        marker = Path(plan['effects']['marker']); original_marker = marker.read_bytes()
        self.assertEqual(personal.intent['phase'], 'PREPARED')
        self.assertEqual(m.inspect()['health'], 'UNINITIALIZED')
        self.assertFalse((m.control / 'pending.json').exists())
        self.assertFalse((m.control / 'owner.json').exists())
        self.assertEqual(m.store.stat().st_mode & 0o777, 0o700)
        self.check_prepared_destination(personal)
        enrolled = self.apply(plan, original, docs)
        self.assertEqual(enrolled.intent, {**personal.intent, 'phase': 'ENROLLED'})
        self.assertEqual(marker.read_bytes(), original_marker)
        self.assertEqual(json.loads(original_intent)['approval'], enrolled.intent['approval'])
        observed = enrolled.memory().inspect()
        self.assertEqual((observed['state']['revision'], observed['state']['generation']), (2, 1))
        self.assertEqual(self.apply(plan, original, docs).memory().inspect(), observed)

    def check_prepared_destination(self, personal, *, writable=True):
        """Path checks stay cheap. Release must observe existing M1 history, even on writable paths."""
        before = snapshot(self.directory)
        memory = personal.memory()
        if writable:
            with patch('adp.memory.git', side_effect=AssertionError('No Git for path validation')):
                require_coordination_paths(self.directory, memory.store, memory.control, memory.inbox,
                                           setup_ref=memory.ref)
        with patch('adp.memory.git', side_effect=git) as calls, \
                patch.object(Memory, 'inspect', autospec=True, side_effect=Memory.inspect) as inspect, \
                patch('adp.memory.locked', side_effect=AssertionError('No M1 writer during destination validation')):
            retained, observed = require_private_destination(personal.admission_plan['effects'], personal.intent['approval'])
        self.assertIsNone(observed)
        self.assertEqual([call.args[0].directory for call in inspect.call_args_list], [self.directory])
        self.assertTrue(calls.called)
        self.assertEqual(retained.intent, personal.intent)
        self.assertEqual(snapshot(self.directory), before)

    def test_writable_interrupted_claim_keeps_credential_without_preflight_git(self):
        """A credential before the first claim CAS still needs a write. Writable setup resumes in place."""
        plan, original, docs = self.plan()
        with patch.object(Memory, '_checkpoint', side_effect=InterruptedError('before claim CAS')):
            with self.assertRaisesRegex(InterruptedError, 'before claim CAS'):
                self.apply(plan, original, docs)
        personal = load_state(self.directory)
        memory = personal.memory()
        credential = memory.control / 'owner.json'
        original_bytes = credential.read_bytes()
        self.assertFalse((memory.control / 'pending.json').exists())
        state = memory.inspect()['state']
        self.assertEqual((personal.intent['phase'], state['revision'], state['generation'], state['owner']),
                         ('PREPARED', 1, 0, None))
        # A retained credential must produce an encodable, schema-valid first owner.
        local = json.loads(original_bytes)
        for field, invalid in [('fields', {}), ('id', {**local, 'id': 'x' * 65}),
                               ('secret', {**local, 'secret': chr(0xd800)})]:
            with self.subTest(field=field):
                credential.write_bytes(json.dumps(invalid).encode())
                before = snapshot(self.directory)
                with self.assertRaises(ADPError):
                    require_private_destination(plan['effects'], approval(plan))
                self.assertEqual(snapshot(self.directory), before)
                with self.assertRaises(ADPError):
                    complete_setup(personal, clock=lambda: self.now)
                self.assertEqual(snapshot(self.directory), before)
        credential.write_bytes(original_bytes)
        self.check_prepared_destination(personal)
        enrolled = self.apply(plan, original, docs)
        self.assertEqual(enrolled.intent, {**personal.intent, 'phase': 'ENROLLED'})
        self.assertEqual(credential.read_bytes(), original_bytes)
        claimed = memory.inspect()
        self.assertTrue(claimed['local_owner'])
        self.assertEqual((claimed['state']['revision'], claimed['state']['generation']), (2, 1))

    def test_interruption_after_claim_needs_no_more_coordination_writes(self):
        """PREPARED can finish its local intent after the original claim with read-only M1 paths."""
        import fcntl
        plan, original, docs = self.plan()
        claim = Memory.claim
        def after_claim(memory, *args, **kwargs):
            claim(memory, *args, **kwargs)
            raise InterruptedError('claimed')
        with patch.object(Memory, 'claim', after_claim), self.assertRaisesRegex(InterruptedError, 'claimed'):
            self.apply(plan, original, docs)
        personal = load_state(self.directory)
        self.assertEqual(personal.intent['phase'], 'PREPARED')
        memory = personal.memory()
        self.check_prepared_destination(personal)
        lock = memory.control / 'lock'
        for path, mode in ((memory.control, 0o700), (lock, 0o600)):
            with self.subTest(path=path.name):
                path.chmod(mode & ~0o200)
                try:
                    self.check_prepared_destination(personal, writable=False)
                finally:
                    path.chmod(mode)
        for path in (memory.store, memory.control, memory.inbox):
            self.addCleanup(path.chmod, 0o700)
            path.chmod(0o500)
        lock.chmod(0o400)
        observed = memory.inspect()
        self.assertTrue(observed['local_owner'])
        self.assertEqual((observed['state']['revision'], observed['state']['generation']), (2, 1))
        # A separate holder makes the real nonblocking reader inconclusive.
        before = snapshot(self.directory)
        with lock.open('rb') as holder:
            fcntl.flock(holder, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.assertEqual(memory.inspect()['health'], 'OBSERVATION_UNAVAILABLE')
            with self.assertRaises(ADPError):
                require_private_destination(plan['effects'], approval(plan))
        self.assertEqual(snapshot(self.directory), before)
        self.check_prepared_destination(personal, writable=False)
        enrolled = self.apply(plan, original, docs)
        self.assertEqual(enrolled.intent, {**personal.intent, 'phase': 'ENROLLED'})
        self.assertEqual(enrolled.memory().inspect(), observed)

    def test_pending_initialization_uses_existing_exact_recovery_before_setup(self):
        """Pristine PREPARED setup recovers the original pending checkpoint before its first claim."""
        plan, original, docs = self.plan()
        def interrupted(m, pending, previous, state, **kw):
            raise InterruptedError('Fixture interruption after durable original pending intent')
        with patch.object(Memory, '_finish', interrupted):
            with self.assertRaises(InterruptedError): self.apply(plan, original, docs)
        personal = load_state(self.directory); m = personal.memory()
        pending = m._recovery_document(); original_intent = personal.intent
        self.assertEqual(original_intent['phase'], 'PREPARED')
        self.assertEqual(m.inspect()['health'], 'RECOVERY_REQUIRED')
        self.check_prepared_destination(personal)
        recover = Memory.recover
        checkpoints = []
        def observe(memory, **kwargs):
            recovered = recover(memory, **kwargs)
            checkpoints.append(recovered)
            return recovered
        with patch.object(Memory, 'recover', observe):
            enrolled = complete_setup(personal, clock=lambda: self.now)
        self.assertEqual(len(checkpoints), 1)
        recovered = checkpoints[0]
        self.assertEqual(recovered['checkpoint'], pending['candidate'])
        self.assertEqual(recovered['state']['revision'], 1)
        self.assertIsNone(recovered['state']['owner'])
        self.assertEqual(enrolled.intent, {**original_intent, 'phase': 'ENROLLED'})
        observed = enrolled.memory().inspect()
        self.assertTrue(observed['local_owner'])
        self.assertEqual((observed['state']['revision'], observed['state']['generation']), (2, 1))
        self.assertEqual(self.apply(plan, original, docs).memory().inspect(), observed)

    def test_pending_first_claim_keeps_its_original_candidate(self):
        """Qualification reads the pending first claim. Only setup may complete its exact CAS."""
        self.pending_first_claim(committed=False)

    def test_committed_first_claim_pending_cleanup_needs_no_second_claim(self):
        """The same recovery is valid when the ref already names the exact pending candidate."""
        self.pending_first_claim(committed=True)

    def pending_first_claim(self, *, committed):
        plan, original, docs = self.plan()
        finish = Memory._finish
        def stop(memory, pending, previous, state, **kwargs):
            if previous is not None:
                if committed:
                    with patch.object(memory, '_sync_ref', side_effect=InterruptedError('pending first claim')):
                        return finish(memory, pending, previous, state, **kwargs)
                raise InterruptedError('pending first claim')
            return finish(memory, pending, previous, state, **kwargs)
        with patch.object(Memory, '_finish', stop), self.assertRaisesRegex(InterruptedError, 'pending first claim'):
            self.apply(plan, original, docs)
        personal = load_state(self.directory)
        memory = personal.memory()
        pending = memory._recovery_document()
        self.assertEqual((personal.intent['phase'], memory.inspect()['checkpoint']),
                         ('PREPARED', pending['candidate' if committed else 'base']))
        self.check_prepared_destination(personal)
        enrolled = complete_setup(personal, clock=lambda: self.now)
        observed = memory.inspect()
        self.assertEqual(enrolled.intent, {**personal.intent, 'phase': 'ENROLLED'})
        self.assertEqual((observed['health'], observed['checkpoint'], observed['local_owner']),
                         ('SYNCED', pending['candidate'], True))

    def test_pending_handoff_cannot_be_recovered_as_pristine_initialization(self):
        """A later owner transition is incompatible with initial setup and must remain pending."""
        plan, original, docs = self.plan()
        with patch.object(Memory, 'claim', side_effect=InterruptedError('Before claim')):
            with self.assertRaises(InterruptedError):
                self.apply(plan, original, docs)
        personal = load_state(self.directory)
        self.assertEqual(personal.intent['phase'], 'PREPARED')
        memory = personal.memory()
        memory.claim('personal-operator', initial_only=True)
        with patch.object(Memory, '_finish', side_effect=InterruptedError('Pending handoff')):
            with self.assertRaises(InterruptedError):
                memory.handoff()
        self.assertEqual(memory.inspect()['health'], 'RECOVERY_REQUIRED')
        before = snapshot(self.directory)
        with self.assertRaisesRegex(ADPError, 'Only original pristine setup'):
            require_private_destination(plan['effects'], approval(plan))
        with self.assertRaisesRegex(ADPError, 'Only original pristine setup'):
            complete_setup(personal, clock=lambda: self.now)
        self.assertEqual(snapshot(self.directory), before)

    def test_fresh_expired_approval_refuses_before_setup_writes(self):
        """Expiry without admission must not create a marker, intent or owner."""
        plan, original, docs = self.plan()
        self.now = plan['window']['expires_at']
        before = snapshot(self.base)
        with self.assertRaisesRegex(ADPError, 'expired'):
            self.apply(plan, original, docs)
        self.assertEqual(snapshot(self.base), before)
        self.assertFalse(Path(plan['effects']['marker']).exists() or self.directory.exists())

    def test_expired_prepared_setup_finishes_without_renewal_or_execution(self):
        """Expiry preserves admitted setup only, with the original approval and no execution grant."""
        plan, original, docs = self.plan()
        with patch.object(Memory, 'claim', side_effect=InterruptedError('Fixture interruption before claim')):
            with self.assertRaises(InterruptedError): self.apply(plan, original, docs)
        personal = load_state(self.directory)
        self.assertEqual(personal.intent['phase'], 'PREPARED')
        self.assertIsNone(personal.memory().inspect()['state']['owner'])
        marker = Path(plan['effects']['marker'])
        receipt = marker.read_bytes()
        self.now = plan['window']['expires_at']
        enrolled = complete_setup(personal, clock=lambda: self.now)
        self.assertEqual(enrolled.intent, {**personal.intent, 'phase': 'ENROLLED'})
        self.assertEqual(marker.read_bytes(), receipt)
        state = enrolled.memory().inspect()
        self.assertTrue(state['local_owner'])
        self.assertEqual(state['state']['generation'], 1)
        self.assertFalse(state['tasks'])
        self.assertIsNone(state['state']['execution'].get('personal_grant'))
        before = snapshot(self.base)
        self.assertEqual(self.apply(plan, original, docs).memory().inspect(), state)
        self.assertEqual(snapshot(self.base), before)

    def test_actual_cli_preserves_typed_permission_cause_and_redacts_unknown(self):
        """Unsafe storage and an unknown status constructor failure must remain independently redacted."""
        plan, original, docs = self.plan(); personal = self.apply(plan, original, docs)
        store = personal.memory().store
        mode = store.stat().st_mode & 0o7777
        store.chmod(0o775)
        args = parser().parse_args(['personal', 'status', '--repo', str(self.a), '--remote', 'forge',
            '--github-id', self.rid, '--directory', str(self.directory)])
        before = snapshot(self.base)
        report, code = cli_run(args, transport=self.transport, clock=lambda: self.now)
        self.assertEqual((code, report['status']), (4, 'BLOCKED'))
        self.assertEqual(report['blockers'][0]['code'], 'LOCAL_PATH_PROTECTION_UNVERIFIED')
        self.assertEqual(report['blockers'][0]['subreason'], 'UNSAFE_PERMISSIONS')
        self.assertEqual(report['blockers'][0]['operation'], 'status')
        self.assertNotIn(str(self.directory), json.dumps(report))
        self.assertEqual(snapshot(self.base), before)
        store.chmod(mode)
        before = snapshot(self.base)
        with patch('adp.personal_product_review.ProductCoordinator',
                   side_effect=ADPError('PRIVATE_UNRECOGNIZED_CAUSE')) as constructor:
            report, code = cli_run(args, transport=self.transport, clock=lambda: self.now)
        constructor.assert_called_once()
        self.assertEqual((code, report['status']), (4, 'BLOCKED'))
        self.assertEqual(report['blockers'][0]['subreason'], 'UNKNOWN')
        self.assertNotIn('PRIVATE_UNRECOGNIZED_CAUSE', json.dumps(report))
        self.assertEqual(snapshot(self.base), before)
