"""Candidate content is independent of incidental repository listing volume."""
import hashlib
import os
import stat
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from adp.errors import ADPError
from adp.git import git
from adp.policy_schema import digest
from adp.project_validation import candidate_content_seal, capture_candidate
from adp.runtime_limits import BudgetRefusal, RuntimeLimits, RuntimeSettings


class CandidateSourceSealTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='adp-candidate-seal-')
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        git(self.root, 'init', '--initial-branch=trunk')
        git(self.root, 'config', 'user.name', 'Fixture')
        git(self.root, 'config', 'user.email', 'fixture@example.org')

    def original_digest(self):
        # Retained v1 byte encoding, without using the new implementation.
        rows = []
        names = sorted(set(filter(None, git(self.root, 'ls-files', '--cached', '--others',
            '--exclude-standard', '-z').split(b'\0'))))
        for name in names:
            relative = os.fsdecode(name);path = self.root / relative
            try:info = path.lstat()
            except FileNotFoundError:continue
            content = os.fsencode(os.readlink(path)) if stat.S_ISLNK(info.st_mode) else path.read_bytes()
            mode = '120000' if stat.S_ISLNK(info.st_mode) else '100755' if info.st_mode & stat.S_IXUSR else '100644'
            rows.append((relative, mode, hashlib.sha256(content).hexdigest()))
        return digest({'domain': 'project-validation/git-visible-candidate-v1', 'files': rows})

    def test_v1_digest_retains_visibility_modes_links_deletions_and_index_independence(self):
        (self.root / '.gitignore').write_text('ignored\nignored-added\n')
        for name in ('tracked', 'removed', 'executable', 'ignored', 'unicode-ä'):(self.root / name).write_text(name + '\n')
        (self.root / 'executable').chmod(0o755)
        (self.root / 'link').symlink_to('tracked')
        git(self.root, 'add', '--all');git(self.root, 'add', '-f', '--', 'ignored')
        git(self.root, 'commit', '-m', 'Original candidate fixture')
        (self.root / 'removed').unlink()
        (self.root / 'a-untracked').write_text('visible before staging\n')
        (self.root / 'ignored-added').write_text('ignored output\n')
        before_index = git(self.root, 'ls-files', '--stage', '-z')
        before = candidate_content_seal(self.root)
        self.assertEqual(before, self.original_digest())
        self.assertEqual(git(self.root, 'ls-files', '--stage', '-z'), before_index)
        (self.root / 'ignored-added').write_text('changed ignored output\n')
        self.assertEqual(candidate_content_seal(self.root), before)
        git(self.root, 'add', '--all')
        self.assertNotEqual(git(self.root, 'ls-files', '--stage', '-z'), before_index)
        self.assertEqual(candidate_content_seal(self.root), before)
        git(self.root, 'add', '-f', '--', 'ignored-added')
        self.assertNotEqual(candidate_content_seal(self.root), before)
        self.assertEqual(candidate_content_seal(self.root), self.original_digest())

    def test_ordinary_4200_files_and_33mib_use_streamed_listing_and_file_reads(self):
        for number in range(4200):(self.root / ('ordinary-%04d' % number)).write_text('ordinary\n')
        with (self.root / 'large-data').open('wb') as stream:stream.truncate(33 * 1024 * 1024)
        self.assertGreater((self.root / 'large-data').stat().st_size, 32 * 1024 * 1024)
        streams = []
        def listing(root, *args, **kwargs):
            self.assertTrue(callable(kwargs.get('_stream')))
            streams.append(True)
            output = git(root, *args, **kwargs)
            self.assertEqual(output, b'')
            return output
        with patch('adp.git.git', side_effect=listing), \
                patch.object(Path, 'read_bytes', side_effect=AssertionError('No whole-file source capture')):
            before = candidate_content_seal(self.root)
        git(self.root, 'add', '--all')
        with patch('adp.git.git', side_effect=listing), \
                patch.object(Path, 'read_bytes', side_effect=AssertionError('No whole-file source capture')):
            self.assertEqual(candidate_content_seal(self.root), before)
        self.assertEqual(len(streams), 2)
        git(self.root,'commit','-m','Ordinary existing repository')
        (self.root/'ordinary-0000').write_text('One small admitted correction\n')
        current=capture_candidate(self.root)
        self.assertEqual(current.content_digest,candidate_content_seal(self.root))
        self.assertEqual(current.index_digest,hashlib.sha256(git(self.root,'ls-files','--stage','-z')).hexdigest())
        self.assertIsInstance(current.worktree_digest,str)

    def test_unsupported_type_and_unsafe_path_remain_refused_without_mutation(self):
        path = self.root / 'candidate';path.write_text('original\n');git(self.root, 'add', '--', 'candidate')
        path.unlink();os.mkfifo(path, 0o600)
        index = git(self.root, 'ls-files', '--stage', '-z')
        with self.assertRaisesRegex(ADPError, 'Unsupported candidate source entry'):
            candidate_content_seal(self.root)
        self.assertTrue(stat.S_ISFIFO(path.lstat().st_mode))
        self.assertEqual(git(self.root, 'ls-files', '--stage', '-z'), index)
        path.unlink();(self.root / '-unsafe').write_text('unchanged\n')
        with self.assertRaisesRegex(ADPError, 'Unsafe product path'):candidate_content_seal(self.root)
        self.assertEqual((self.root / '-unsafe').read_text(), 'unchanged\n')

    def test_existing_local_watchdog_includes_actual_git_listing(self):
        (self.root / 'candidate').write_text('bounded observation\n')
        now = [0.0];settings = RuntimeSettings(RuntimeLimits(10, 150, 128))
        def listing(root, *args, **kwargs):
            output = git(root, *args, **kwargs)
            now[0] = settings.limits.operation_timeout_seconds + 1
            return output
        for empty in (False, True):
            if empty:(self.root / 'candidate').unlink()
            now[0] = 0.0
            with self.subTest(empty=empty), patch('adp.runtime_limits.settings_for', return_value=settings), \
                    patch('time.monotonic', side_effect=lambda: now[0]), patch('adp.git.git', side_effect=listing):
                with self.assertRaises(BudgetRefusal) as expired:candidate_content_seal(self.root)
            self.assertEqual(expired.exception.reason, 'LOCAL_TIME_EXHAUSTED')
            if empty:self.assertFalse((self.root / 'candidate').exists())
            else:self.assertEqual((self.root / 'candidate').read_text(), 'bounded observation\n')
