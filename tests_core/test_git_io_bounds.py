"""Finite ordinary Git input/output and cleanup on actual M1 object callers."""
import hashlib
import subprocess
import sys
import time
import unittest
from unittest.mock import patch

from adp.errors import GitError
import adp.git as native
import test_execution_clocks as fixtures


class GitIOBoundTests(unittest.TestCase):
    def setUp(self):
        self.f = fixtures.ExecutionClockTests('runTest');self.f.setUp();self.addCleanup(self.f.doCleanups)
        self.memory = self.f.memory

    def test_actual_m1_object_input_and_output_complete_without_deadlock(self):
        content = b'bounded input\n' * 100000
        expected = hashlib.sha1(b'blob ' + str(len(content)).encode() + b'\0' + content).hexdigest()
        original = self.memory.observation()
        actual = self.memory._write_git('hash-object', '-w', '--stdin', input=content)
        self.assertEqual(actual.decode().strip(), expected)
        self.assertEqual(self.memory.observation(), original)

    def blocked_input(self, *, cleanup_timeout=False):
        launch, write, now = subprocess.Popen, native.os.write, time.monotonic
        offset, children, writes = [0], [], []
        def process(argv, **kwargs):
            if 'hash-object' not in argv or '--stdin' not in argv:return launch(argv, **kwargs)
            child = launch([sys.executable, '-c', 'import sys,time;sys.stdin.buffer.read(1);time.sleep(30)'], **kwargs)
            children.append(child)
            if cleanup_timeout:
                wait = child.wait
                def unavailable(*args, **kw):
                    if kw.get('timeout') == 8:raise subprocess.TimeoutExpired('controlled cleanup', 8)
                    return wait(*args, **kw)
                child.wait = unavailable
            return child
        def transferred(fd, raw):
            count = write(fd, raw)
            if children and children[0].stdin is not None and not children[0].stdin.closed and fd == children[0].stdin.fileno():
                writes.append(count);offset[0] = 61
            return count
        before = self.memory.observation()
        started = now()
        try:
            with patch('adp.git.subprocess.Popen', side_effect=process), patch('adp.git.os.write', side_effect=transferred), \
                    patch('adp.git.time.monotonic', side_effect=lambda: now() + offset[0]):
                with self.assertRaises(GitError) as refused:
                    self.memory._write_git('hash-object', '-w', '--stdin', input=b'x' * 1048576)
            self.assertLess(now() - started, 5)
            self.assertTrue(writes)
            self.assertLess(sum(writes), 1048576)
            if cleanup_timeout:
                self.assertTrue(refused.exception.stop_unknown)
                self.assertIn('cleanup stop is unconfirmed', str(refused.exception))
            else:self.assertIn('timed out', str(refused.exception))
            subprocess.Popen.wait(children[0], timeout=5)  # Test cleanup, never production whole-tree authority.
            if cleanup_timeout:self.assertTrue(refused.exception.stop_unknown)
            self.assertEqual(self.memory.observation(), before)
        finally:
            for child in children:
                if child.poll() is None:child.kill()
                subprocess.Popen.wait(child, timeout=5)

    def test_m1_blocked_stdin_spends_original_deadline_and_returns_finitely(self):
        self.blocked_input()

    def test_cleanup_timeout_returns_unknown_even_after_eventual_direct_child_exit(self):
        self.blocked_input(cleanup_timeout=True)

    def test_actual_m1_result_output_limit_remains_enforced(self):
        launch, children = subprocess.Popen, []
        def process(argv, **kwargs):
            if 'hash-object' not in argv:return launch(argv, **kwargs)
            child = launch([sys.executable, '-c', 'import sys;sys.stdout.buffer.write(b"x"*4096);sys.stdout.flush()'], **kwargs)
            children.append(child);return child
        with patch('adp.git.subprocess.Popen', side_effect=process):
            with self.assertRaisesRegex(GitError, 'output exceeds the permitted size'):
                self.memory._write_git('hash-object', '--stdin', input=b'', limit=64)
        self.assertTrue(all(c.poll() is not None for c in children))
