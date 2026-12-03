"""Full current setup on real setgid directories; synthetic native reads only."""
import json
import os
from pathlib import Path
from types import SimpleNamespace
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.extend((str(ROOT / 'tests'), str(ROOT / 'tests_m7')))
from personal_fixtures import PersonalFixture
from current_signed_fixture import CurrentOperatorFixture
from test_config import snapshot
from adp.cli import parser
from adp.errors import ADPError
from adp.operator_evidence import OperatorEvidence
from adp.operator_setup import setup, status
from adp.personal_cli import run as cli_run
from adp.personal_storage import approval, create_private, load_state
from adp.project_validation import ProjectValidation
from adp.storage import locked, mkdir_private
from adp.ticket_preparation import TicketArchive


def mode(path):
    return stat.S_IMODE(path.stat().st_mode)


class DirectoryCreationTests(unittest.TestCase):
    def test_complete_personal_cli_enrollment_umask_and_parent_matrix(self):
        for mask in (0o022, 0o002):
            for setgid in (False, True):
                with self.subTest(umask=oct(mask), setgid=setgid):
                    f = PersonalFixture(); f.setUp()
                    try:
                        if setgid:
                            # Same native Git mechanism as the retained host checkout.
                            subprocess.run(['git', '-C', str(f.a), 'init', '--shared=0600', '--template='],
                                check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                            self.assertEqual(mode(f.a / '.git'), 0o2700)
                        f.base.chmod(0o2700 if setgid else 0o700)
                        parent_modes = (mode(f.base), mode(f.a / '.git'))
                        old = os.umask(mask)
                        try:
                            plan, original, docs = f.plan()
                            args = parser().parse_args(['personal', 'apply', '--repo', str(f.a), '--remote', 'forge',
                                '--github-id', f.rid, '--issue', '1', '--directory', str(f.directory), '--path', 'product',
                                '--feature-branch', plan['feature']['branch'], '--approve', approval(plan), '--authorize-memory-write'])
                            report, code = cli_run(args, transport=f.transport, clock=lambda: f.now)
                        finally:
                            self.assertEqual(os.umask(old), mask)
                        self.assertEqual((code, report['status']), (0, 'ENROLLED'), report['blockers'])
                        p = load_state(f.directory); m = p.memory(); observed = m.inspect()
                        self.assertEqual(p.plan, plan)
                        self.assertEqual(p.intent['approval'], approval(plan))
                        self.assertEqual(p.intent['phase'], 'ENROLLED')
                        self.assertEqual((mode(f.base), mode(f.a / '.git')), parent_modes)
                        for directory in (Path(plan['effects']['marker']).parent, f.directory, p.state, m.control, m.inbox):
                            self.assertEqual(mode(directory), 0o700, str(directory))
                        self.assertFalse(mode(m.store) & 0o077)
                        self.assertEqual(m._write_git('config', '--get', 'core.sharedRepository').strip(), b'0600')
                        self.assertTrue(observed['local_owner'])
                        self.assertEqual((observed['state']['revision'], observed['state']['generation']), (2, 1))
                        self.assertEqual(observed['tasks'], {})
                        self.assertEqual(observed['state']['assignment_sequence'], 0)
                        self.assertEqual(observed['state']['progress_guard'], {'schema_version': 1, 'requirements': {}, 'task_epochs': {}})
                        before = snapshot(f.base)
                        report, code = cli_run(args, transport=f.transport, clock=lambda: f.now)
                        self.assertEqual((code, report['status']), (0, 'ENROLLED'))
                        self.assertEqual(snapshot(f.base), before)
                        self.assertEqual(m.inspect(), observed)
                    finally:
                        f.doCleanups()

    def test_complete_signed_setup_under_setgid_preserves_real_authority(self):
        for mask in (0o022, 0o002):
            with self.subTest(umask=oct(mask)):
                f = CurrentOperatorFixture(); f.setUp()
                try:
                    f.base.chmod(0o2700)
                    old = os.umask(mask)
                    try:
                        result = setup(f.profile, authorized=True)
                    finally:
                        self.assertEqual(os.umask(old), mask)
                    self.assertEqual(result['status'], 'SETUP_COMPLETE')
                    self.assertEqual(mode(f.profile.state), 0o700)
                    self.assertEqual(mode(f.profile.state / 'authority'), 0o700)
                    self.assertEqual(mode(f.base), 0o2700)
                    self.assertTrue(f.profile.memory().inspect()['local_owner'])
                    before = snapshot(f.base)
                    self.assertEqual(status(f.profile)['enrollment'], 'MATCHED')
                    self.assertEqual(snapshot(f.base), before)
                finally:
                    f.doCleanups()

    def test_actual_evidence_and_lock_creators_protect_every_missing_component(self):
        for mask in (0o022, 0o002):
            for setgid in (False, True):
                with self.subTest(umask=oct(mask), setgid=setgid), tempfile.TemporaryDirectory() as name:
                    root = Path(name); root.chmod(0o2700 if setgid else 0o700)
                    old = os.umask(mask)
                    try:
                        create_private(root / 'personal' / 'nested')
                        with locked(root / 'runtime' / 'nested'):
                            self.assertTrue((root / 'runtime/nested/lock').is_file())
                        TicketArchive(root / 'tickets' / 'nested', protected_roots=(root / 'product',))
                        # Directory preparation only: no authority judgment is replaced.
                        OperatorEvidence(SimpleNamespace(state=root / 'operator' / 'nested')).prepare()
                        ProjectValidation(None, None, None, None, directory=root / 'checks' / 'nested',
                                          protected_roots=(root / 'product',))
                    finally:
                        self.assertEqual(os.umask(old), mask)
                    self.assertEqual(mode(root), 0o2700 if setgid else 0o700)
                    for directory in root.rglob('*'):
                        if directory.is_dir(): self.assertEqual(mode(directory), 0o700, str(directory))

    def test_preexisting_unsafe_or_exact_mode_mismatch_is_never_normalized(self):
        for unsafe in (0o2700, 0o775):
            with self.subTest(mode=oct(unsafe)):
                f = PersonalFixture(); f.setUp()
                try:
                    plan, original, docs = f.plan()
                    marker = Path(plan['effects']['marker']).parent
                    marker.mkdir(mode=0o700); marker.chmod(unsafe)
                    before = snapshot(f.base)
                    args = parser().parse_args(['personal', 'apply', '--repo', str(f.a), '--remote', 'forge',
                        '--github-id', f.rid, '--issue', '1', '--directory', str(f.directory), '--path', 'product',
                        '--feature-branch', plan['feature']['branch'], '--approve', approval(plan), '--authorize-memory-write'])
                    report, code = cli_run(args, transport=f.transport, clock=lambda: f.now)
                    self.assertEqual((code, report['status']), (4, 'BLOCKED'))
                    self.assertEqual(report['blockers'][0]['subreason'], 'UNSAFE_PERMISSIONS')
                    self.assertEqual(snapshot(f.base), before)
                    self.assertFalse(f.directory.exists())
                    with patch('adp.storage.os.fchmod', side_effect=AssertionError('Never chmod existing directories')):
                        mkdir_private(marker, parents=True, exist_ok=True)
                        with self.assertRaises(ADPError): create_private(marker)
                        with self.assertRaises(ADPError): TicketArchive(marker, protected_roots=(f.base / 'other',))
                    self.assertEqual(snapshot(f.base), before)
                finally:
                    f.doCleanups()

    def test_interrupted_new_directory_is_not_silently_adopted_on_restart(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name); root.chmod(0o2700); path = root / 'private'
            with patch('adp.storage.os.fchmod', side_effect=InterruptedError('Disposable creation interruption')):
                with self.assertRaises(InterruptedError): mkdir_private(path)
            self.assertEqual(mode(path), 0o2700)
            before = snapshot(root)
            with self.assertRaises(ADPError): create_private(path)
            mkdir_private(path, exist_ok=True)
            self.assertEqual(snapshot(root), before)
