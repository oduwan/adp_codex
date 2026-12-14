"""H5 retained bytes and nonblocking finalization; disposable local processes only."""
from concurrent.futures import ThreadPoolExecutor, wait
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from adp.personal_cli import DIAGNOSTIC_RECORD_LIMIT, _retain_measurements
from adp.storage import temporary_slot


# Actual atomic write interrupted without its finally block, so real scratch and
# hard-link state survives. No execution lease, Worker, provider or model exists.
CHILD = r'''
import json,os,stat,sys
from pathlib import Path
from types import SimpleNamespace
sys.path.insert(0,sys.argv[1])
from adp.personal_cli import _retain_measurements
import adp.personal_cli as cli
import adp.storage as storage
state=Path(sys.argv[2]); point=sys.argv[3]
os.umask(0o077)
if point=='partial':
    fdopen=os.fdopen
    class Partial:
        def __init__(self,*a,**kw):self.stream=fdopen(*a,**kw)
        def __enter__(self):return self
        def __exit__(self,*a):self.stream.close()
        def write(self,raw):
            self.stream.write(raw[:len(raw)//2]);self.stream.flush();os._exit(71)
    storage.os.fdopen=Partial
elif point=='complete':
    fsync=os.fsync
    def stopped(fd):
        result=fsync(fd)
        if stat.S_ISREG(os.fstat(fd).st_mode):os._exit(72)
        return result
    storage.os.fsync=stopped
elif point=='linked':
    link=os.link
    def stopped(a,b):
        link(a,b);os._exit(73)
    storage.os.link=stopped
elif point=='latest':
    replace=os.replace
    def stopped(a,b):
        if Path(b).name=='runtime-diagnostics.json':os._exit(74)
        return replace(a,b)
    storage.os.replace=stopped
elif point=='hold':
    retain=cli._retain_diagnostic_locked
    def held(*a):
        print('LOCKED',flush=True)
        if sys.stdin.buffer.read(1)!=b'x':os._exit(75)
        return retain(*a)
    cli._retain_diagnostic_locked=held
receipt=_retain_measurements(SimpleNamespace(state=state),{'rows':[],'dropped':0,'errors':0},900,command='publish')
print(json.dumps(receipt),flush=True)
'''


class InterruptedDiagnosticRetentionTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.state = Path(self.temp.name); self.state.chmod(0o700)
        self.personal = SimpleNamespace(state=self.state)
        self.archive = self.state / 'runtime-diagnostics'
        self.latest = self.state / 'runtime-diagnostics.json'
        self.source = Path(__file__).resolve().parents[1]
        for i in range(DIAGNOSTIC_RECORD_LIMIT): self.retain(i)
        self.original = self.latest.read_bytes()
        self.original_sha = hashlib.sha256(self.original).hexdigest()

    def retain(self, elapsed, expected='RETAINED'):
        receipt = _retain_measurements(self.personal, {'rows': [], 'dropped': 0, 'errors': 0}, elapsed, command='publish')
        self.assertEqual(receipt['status'], expected, receipt)
        return receipt

    def child(self, point):
        return [sys.executable, '-I', '-B', '-c', CHILD, str(self.source), str(self.state), point]

    def check_recovered(self, receipt):
        records = list(self.archive.glob('*.json'))
        self.assertLessEqual(len(records), DIAGNOSTIC_RECORD_LIMIT)
        self.assertFalse(list(self.archive.glob('.adp-tmp-*')))
        self.assertFalse(temporary_slot(self.latest).exists())
        for sha in (self.original_sha, receipt['sha256']):
            path = self.archive / (sha + '.json')
            self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), sha)
            self.assertEqual(path.stat().st_nlink, 1)
        self.assertEqual(hashlib.sha256(self.latest.read_bytes()).hexdigest(), receipt['sha256'])

    def test_partial_and_complete_undelivered_scratch_are_discarded_not_evidence(self):
        for point, code in (('partial', 71), ('complete', 72)):
            with self.subTest(point=point):
                self.assertEqual(subprocess.run(self.child(point), timeout=10, capture_output=True).returncode, code)
                slots = list(self.archive.glob('.adp-tmp-*')); self.assertEqual(len(slots), 1)
                raw = slots[0].read_bytes(); self.assertEqual(slots[0].stat().st_nlink, 1)
                missing = self.archive / (hashlib.sha256(raw).hexdigest() + '.json')
                self.assertFalse(missing.exists())
                if point == 'partial':
                    with self.assertRaises(json.JSONDecodeError): json.loads(raw)
                else: self.assertEqual(json.loads(raw)['command'], 'publish')
                self.assertEqual(self.latest.read_bytes(), self.original)
                self.check_recovered(self.retain(901 if point == 'partial' else 902))
                self.assertFalse(missing.exists())
                self.original = self.latest.read_bytes(); self.original_sha = hashlib.sha256(self.original).hexdigest()

    def test_delivered_hardlink_interruption_preserves_authentic_digest_record(self):
        self.assertEqual(subprocess.run(self.child('linked'), timeout=10, capture_output=True).returncode, 73)
        slots = list(self.archive.glob('.adp-tmp-*')); self.assertEqual(len(slots), 1)
        slot = slots[0]; raw = slot.read_bytes(); sha = hashlib.sha256(raw).hexdigest()
        target = self.archive / (sha + '.json')
        self.assertEqual(slot, temporary_slot(target))
        self.assertEqual((slot.stat().st_dev, slot.stat().st_ino), (target.stat().st_dev, target.stat().st_ino))
        self.assertEqual(target.stat().st_nlink, 2)
        self.check_recovered(self.retain(903))
        self.assertEqual(target.read_bytes(), raw); self.assertEqual(target.stat().st_nlink, 1)

    def test_latest_replacement_interruption_clears_only_the_fixed_scratch(self):
        self.assertEqual(subprocess.run(self.child('latest'), timeout=10, capture_output=True).returncode, 74)
        slot = temporary_slot(self.latest); self.assertTrue(slot.exists())
        self.assertEqual(slot.stat().st_nlink, 1); self.assertEqual(self.latest.read_bytes(), self.original)
        self.check_recovered(self.retain(904))

    def test_foreign_unsafe_and_contradictory_files_remain_untouched(self):
        for kind in ('foreign', 'bad-slot-name', 'permissions', 'symlink', 'extra-links', 'foreign-pair', 'bad-digest'):
            with self.subTest(kind=kind):
                slot = temporary_slot(self.archive / ('a' * 64 + '.json'))
                damaged = None
                other = self.state / 'foreign'; other.write_bytes(b'foreign'); other.chmod(0o600)
                if kind == 'foreign': slot = self.archive / 'foreign.txt'; slot.write_bytes(b'foreign')
                elif kind == 'bad-slot-name': slot = self.archive / '.adp-tmp-foreign'; slot.write_bytes(b'foreign')
                elif kind == 'permissions': slot.write_bytes(b'partial'); slot.chmod(0o644)
                elif kind == 'symlink': slot.symlink_to(other)
                elif kind == 'extra-links':
                    os.link(other, slot); os.link(other, self.state / 'extra')
                elif kind == 'foreign-pair': os.link(other, slot)
                else:
                    # Keep sixteen records: test digest identity, not an earlier
                    # overfull-inventory refusal. Restore this fixture afterward.
                    slot = next(p for p in self.archive.glob('*.json') if p.stem != self.original_sha)
                    damaged = slot.read_bytes(); slot.write_bytes(b'changed')
                    self.assertEqual(len(list(self.archive.glob('*.json'))), DIAGNOSTIC_RECORD_LIMIT)
                before = {p.name: p.lstat() for p in self.archive.iterdir()}
                self.retain(905, 'UNAVAILABLE')
                self.assertEqual(set(before), {p.name for p in self.archive.iterdir()})
                self.assertTrue(slot.exists()); self.assertEqual(other.read_bytes(), b'foreign')
                self.assertEqual(self.latest.read_bytes(), self.original)
                if damaged is None: slot.unlink()
                else: slot.write_bytes(damaged)
                other.unlink(); (self.state / 'extra').unlink(missing_ok=True)
        self.check_recovered(self.retain(906))

    def test_process_contention_is_nonblocking_and_overlapping_threads_keep_bound(self):
        child = subprocess.Popen(self.child('hold'), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            start_new_session=True)
        def cleanup():
            if child.poll() is None: child.kill()
            child.communicate(timeout=10)
        self.addCleanup(cleanup)
        # Bounded readiness wait rather than an indefinitely blocking read.
        import select
        self.assertTrue(select.select([child.stdout], [], [], 5)[0])
        self.assertEqual(child.stdout.readline(), b'LOCKED\n')
        start = time.monotonic()
        with ThreadPoolExecutor(max_workers=8) as pool:
            futures = [pool.submit(self.retain, 1000+i, 'UNAVAILABLE') for i in range(8)]
            _, pending = wait(futures, timeout=2)
            if pending:
                # Release the held lock before pool shutdown even if a future
                # regression accidentally makes diagnostic flock blocking.
                child.kill(); child.communicate(timeout=10)
            self.assertFalse(pending, 'Diagnostic contention waited for its owner')
            receipts = [future.result() for future in futures]
        self.assertLess(time.monotonic() - start, 2)
        self.assertTrue(all(r['reason'] == 'DIAGNOSTIC_RETENTION_FAILED' for r in receipts))
        contender = subprocess.run(self.child('ordinary'), timeout=5, capture_output=True)
        self.assertEqual(contender.returncode, 0)
        self.assertEqual(json.loads(contender.stdout)['status'], 'UNAVAILABLE')
        self.assertEqual(self.latest.read_bytes(), self.original)
        child.stdin.write(b'x'); child.stdin.flush(); stdout, stderr = child.communicate(timeout=10)
        self.assertEqual(child.returncode, 0, stderr)
        winner = json.loads(stdout); self.assertEqual(winner['status'], 'RETAINED'); self.check_recovered(winner)
        from adp.storage import atomic
        counts = []; barrier = threading.Barrier(8)
        def observe(path, raw, **kw):
            result = atomic(path, raw, **kw)
            counts.append(len(list(self.archive.glob('*.json'))))
            current = hashlib.sha256(self.latest.read_bytes()).hexdigest()
            self.assertTrue((self.archive / (current + '.json')).exists())
            return result
        def overlap(i):
            barrier.wait(timeout=5)
            return _retain_measurements(self.personal, {'rows': [], 'dropped': 0, 'errors': 0}, 1100+i, command='publish')
        with patch('adp.storage.atomic', observe), ThreadPoolExecutor(max_workers=8) as pool:
            receipts = list(pool.map(overlap, range(8)))
        self.assertTrue(any(r['status'] == 'RETAINED' for r in receipts))
        self.assertTrue(all(r['status'] in ('RETAINED', 'UNAVAILABLE') for r in receipts))
        self.assertTrue(counts); self.assertLessEqual(max(counts), DIAGNOSTIC_RECORD_LIMIT)
        self.check_recovered(self.retain(1200))


from copy import deepcopy
from test_personal_hotfix_lifecycle import LifecycleCLI
import test_personal_hotfix_diagnostics as accepted


class BusyDiagnosticFinalizationCLI(LifecycleCLI, unittest.TestCase):
    fixture_type = accepted.PersonalHotfixDiagnosticsTests.Fixture
    prepare = accepted.PersonalHotfixDiagnosticsTests.prepare
    failure = accepted.PersonalHotfixDiagnosticsTests.failure
    settle = accepted.PersonalHotfixDiagnosticsTests.settle

    def test_contended_diagnostics_preserve_actual_failure_and_zero_http_settlement(self):
        import fcntl
        approval = self.prepare(); f = self.f
        workers = deepcopy(f.c.workers.records()); source = f.c.revision()
        latest = f.personal.state / 'runtime-diagnostics.json'; original = latest.read_bytes()
        with (f.personal.state / 'runtime-diagnostics.lock').open('r+b') as lock:
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            failed = self.failure(approval, unknown=True)
            self.assertEqual(failed['blockers'][0]['subreason'], 'UNKNOWN')
            self.assertEqual(failed['runtime_diagnostics']['status'], 'UNAVAILABLE')
            self.reopen(); settled = self.settle(approval)
            self.assertEqual(settled['runtime_diagnostics']['status'], 'UNAVAILABLE')
            self.assertEqual(latest.read_bytes(), original)
        self.reopen(); result = self.settle(approval)
        self.assertEqual(result['runtime_diagnostics']['status'], 'RETAINED')
        sha = hashlib.sha256(original).hexdigest()
        self.assertEqual((f.personal.state / 'runtime-diagnostics' / (sha + '.json')).read_bytes(), original)
        self.assertEqual(f.c.workers.records(), workers); self.assertEqual(f.c.revision(), source)
        pub = accepted.PersonalPublication(f.c, transport=f.http); row = pub.record()
        item = pub.guard._snapshot(f.c.task_id, row['requirement'])[2]
        self.assertEqual(item['last']['settlement']['lineage']['ordinal'], 1)
        self.assertIsNone(item['active']); self.assertIsNone(self.clock()['open']); self.assertEqual(f.http.effects, [])
