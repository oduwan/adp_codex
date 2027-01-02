"""NEXT and immutable writes check actual destinations regardless of archive history."""
from dataclasses import replace
import fcntl
from functools import partial
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from adp.discovery_schema import digest, key, typed
from adp.discovery_types import Identity, Snapshot
from adp.errors import ADPError
from adp.guard_types import data
from adp.memory import Memory
from adp.schema import encode
from adp.storage import atomic, temporary_slot
from adp import ticket_preparation as tickets
from adp.ticket_types import OriginalTicket
from test_config import snapshot
import test_next_handoff as handoff
from ticket_fixtures import Project


def fill_archive(track, count):
    """Add only readable, distinct predecessor observations in the disposable archive."""
    archive = track.archive
    seed = track.seed()
    identity = typed(Identity, track.link['identity'])
    records = set(archive.directory.glob('*.json'))
    assert len(records) < count
    at = seed.observed_at
    while len(records) < count:
        at -= 1
        ref = archive.freeze(replace(seed, observed_at=at), identity)
        assert archive.original(ref).observed_at == at
        records.add(archive.directory / ('original-' + ref.split(':')[1] + '.json'))
    assert len(list(archive.directory.glob('*.json'))) == count


class TicketCapacityTests(unittest.TestCase):
    def test_observation_matches_locked_freeze_for_missing_records(self):
        """Check both, one and no missing records without scanning unrelated history."""
        with tempfile.TemporaryDirectory() as root:
            project = Project(Path(root))
            issue = project.original.issue
            seed = project.snapshot
            folder = Path(root) / 'witnesses'
            archive = tickets.TicketArchive(folder, protected_roots=(project.product,))
            archive.require_freezable(seed, issue.identity, first_witness=True)
            self.assertEqual(list(folder.iterdir()), [])
            later = replace(seed, observed_at=seed.observed_at + 1)
            for observation, missing in ((seed, 2), (seed, 0), (later, 1), (later, 0)):
                with self.subTest(missing=missing):
                    ticket = OriginalTicket(seed.repository, issue, observation.observed_at)
                    before = snapshot(folder)
                    with patch.object(tickets.os, 'scandir', side_effect=AssertionError('No pricing scan')):
                        archive.require_freezable(observation, issue.identity, first_witness=True)
                    self.assertEqual(snapshot(folder), before)
                    with patch.object(tickets.os, 'scandir', side_effect=AssertionError('No pricing scan')), \
                            patch.object(tickets, 'atomic', wraps=atomic) as writes:
                        ref = archive.freeze(observation, issue.identity, first_witness=True)
                    self.assertEqual(writes.call_count, missing)
                    self.assertEqual(archive.original(ref), ticket)
                    self.assertEqual(archive.frozen_reference(issue.identity), project.reference)
                    if not missing:
                        self.assertEqual(snapshot(folder), before)
            before = snapshot(folder)
            with (folder / 'lock').open('rb') as busy:
                fcntl.flock(busy, fcntl.LOCK_EX | fcntl.LOCK_NB)
                with self.assertRaisesRegex(ADPError, 'busy'):
                    archive.require_freezable(seed, issue.identity)
            self.assertEqual(snapshot(folder), before)
            changed = replace(seed, issues=(replace(issue, body='different'),))
            for operation in (archive.require_freezable, archive.freeze):
                with self.assertRaisesRegex(ADPError, 'Retain the original'):
                    operation(changed, issue.identity, first_witness=True)
            self.assertEqual(snapshot(folder), before)

    def test_invalid_second_witness_never_creates_first(self):
        """Distinguish a missing content copy from an invalid directory, link or file."""
        with tempfile.TemporaryDirectory() as root:
            project = Project(Path(root))
            folder = Path(root) / 'witnesses'
            archive = tickets.TicketArchive(folder, protected_roots=(project.product,))
            identity = project.original.issue.identity
            copy = folder / ('original-' + digest(project.original) + '.json')
            slot = temporary_slot(copy)
            slot.mkdir()
            for operation in (archive.require_freezable, archive.freeze):
                with self.assertRaisesRegex(ADPError, 'Unsafe private ticket artifact'):
                    operation(project.snapshot, identity)
                self.assertTrue(slot.is_dir())
                self.assertFalse(list(folder.glob('*.json')))
                self.assertEqual((folder / 'lock').exists(), operation == archive.freeze)
            slot.rmdir()
            for invalid in ('directory', 'dangling', 'mismatch', 'permissions', 'hardlink', 'oversize'):
                with self.subTest(invalid=invalid):
                    if invalid == 'directory':
                        copy.mkdir()
                    elif invalid == 'dangling':
                        copy.symlink_to(Path(root) / 'absent')
                    else:
                        raw = b'{}' if invalid == 'mismatch' else encode(data(project.original))
                        atomic(copy, raw, replace=False)
                        if invalid == 'permissions':
                            copy.chmod(0o644)
                        if invalid == 'hardlink':
                            (Path(root) / 'link').hardlink_to(copy)
                        if invalid == 'oversize':
                            copy.write_bytes(b'a' * (tickets.MAX_ARTIFACT + 1))
                    before = snapshot(folder)
                    reason = {'dangling': 'Symlinked', 'mismatch': 'Immutable ticket evidence differs'}.get(
                        invalid, 'Unsafe private ticket artifact')
                    with self.assertRaisesRegex(ADPError, reason):
                        archive.require_freezable(project.snapshot, identity)
                    self.assertEqual(snapshot(folder), before)
                    with self.assertRaisesRegex(ADPError, reason):
                        archive.freeze(project.snapshot, identity)
                    self.assertEqual(snapshot(folder), before)
                    copy.rename(Path(root) / invalid)

    def test_historical_quota_diagnostics_still_decode(self):
        from adp.runtime_limits import causal_details
        for reason in ('TICKET_FILE_CAPACITY_EXHAUSTED', 'TICKET_BYTE_CAPACITY_EXHAUSTED'):
            old = (('reason', reason), ('phase', 'ADMISSION'), ('invariant', 'RESOURCE_BINDING'))
            self.assertEqual({k: causal_details(old)[k] for k, _ in old}, dict(old))

    def test_accepted_next_rechecks_witness_before_release_and_at_write(self):
        """A conflict during REPORT preserves the owner. After actual release the parent stays vacant."""
        for case in (handoff.LegacyNextTests, handoff.RecoverableNextTests):
            for composed in (False, True):
                with self.subTest(mode=case.__name__, composed=composed):
                    trial = case('runTest')
                    try:
                        trial.setUp()
                        self.accepted_transfer(trial, composed)
                    finally:
                        trial.doCleanups()

    def accepted_transfer(self, trial, composed):
        trial.settled_parent()
        f = trial.f
        f.now += 1  # Issue 2 already has a baseline. Observe a genuinely later version.
        apply, command = trial.approved_transfer(composed=composed)
        trial.reopen()
        before = trial.evidence()
        track = f.c.track
        archive = track.archive.directory
        indexed, = (r for r in track.index['originals'] if track.archive.original(r).issue.number == 2)
        first = archive / ('original-' + indexed.split(':')[1] + '.json')
        original = first.read_bytes()
        inode = first.stat().st_ino
        fill_archive(f.c.track, 70)
        clean = snapshot(archive)
        held = f.base / 'disputed'
        withheld = f.base / 'indexed'
        atomic(held, b'{}', replace=False)
        request = f.http.request
        seen = []

        def dispute_content(method, path, body, *, fault='destination', **kwargs):
            response = request(method, path, body, **kwargs)
            if method == 'GET' and path == trial.target and trial.intent.exists():
                self.assertEqual((response.status, json.loads(response.body)), (200, f.all_comments[0]))
                self.assertEqual(f.c.memory.inspect(), before[0])
                raw = trial.intent.read_bytes()
                record = json.loads(raw)
                view = record['view']
                self.assertEqual((view['parent_checkpoint'], view['plan']), (before[0]['checkpoint'], trial.plan))
                self.assertEqual((record['approval'], record['setup']),
                    (apply[apply.index('--reviewed') + 1], apply[apply.index('--setup-approved') + 1]))
                seed = typed(Snapshot, view['snapshot'])
                selected, = [i for i in seed.issues if i.number == view['plan']['issue']]
                baseline = archive / ('baseline-' + key(selected.identity) + '.json')
                self.assertEqual(baseline.read_bytes(), original)
                ticket = OriginalTicket(seed.repository, selected, seed.observed_at)
                copy = archive / ('original-' + digest(ticket) + '.json')
                self.assertNotEqual(first, copy)
                self.assertEqual((first.stat().st_ino, first.stat().st_mode & 0o777, first.read_bytes()),
                                 (inode, 0o600, original))
                self.assertFalse(copy.exists())
                if fault == 'destination':
                    held.rename(copy)
                elif fault == 'mode':
                    first.chmod(0o400)
                else:
                    first.rename(withheld)
                    if fault == 'bytes':
                        atomic(first, encode(data(ticket)), replace=False)
                seen.append((raw, copy, len(f.transport.calls)))
            return response

        release = Memory.handoff

        def change_after_release(memory):
            self.assertEqual(memory.directory, f.personal.directory)
            result = release(memory)
            self.assertIsNone(memory.inspect()['state']['owner'])
            held.rename(copy)
            return result

        with patch.object(Memory, 'handoff', autospec=True, side_effect=change_after_release) as transfer, \
                patch.object(Memory, 'claim', autospec=True, side_effect=Memory.claim) as claim:
            with (archive / 'lock').open('rb') as busy:
                fcntl.flock(busy, fcntl.LOCK_EX | fcntl.LOCK_NB)
                trial.refused('next-preview', *trial.direct)
                trial.refused('next', *apply)
            self.assertFalse(trial.intent.exists() or trial.marker.exists())
            self.assertEqual((transfer.call_count, snapshot(archive)), (0, clean))
            with patch.object(f.http, 'request', dispute_content):
                result, code = trial.command(*command)
            self.assertEqual(len(seen), 1, result)
            raw, copy, offset = seen[0]
            full = snapshot(archive)
            self.assertEqual(copy.read_bytes(), b'{}')
            detail = f.prefix + '/issues/2'
            self.assertEqual(f.transport.calls[offset:], [detail,
                detail + '/dependencies/blocked_by?per_page=100&page=1', f.prefix + '/branches/trunk'])
            self.assertEqual((code, result['status'], transfer.call_count), (4, 'BLOCKED', 0), result)
            self.assertEqual(trial.evidence(), (before[0], {**before[1], trial.intent: raw}, *before[2:]))
            trial.reopen()
            trial.blocked_locally(apply)
            self.assertEqual((transfer.call_count, snapshot(archive)), (0, full))
            self.assertFalse(trial.child.exists() or trial.marker.exists())

            copy.rename(held)
            # The child needs the indexed original as well as the later
            # destination. Dispute only that input during the final REPORT GET.
            for fault in ('mode', 'missing', 'bytes'):
                with self.subTest(fault=fault):
                    seen.clear()
                    try:
                        with patch.object(f.http, 'request', partial(dispute_content, fault=fault)):
                            result, code = trial.command('next', *apply)
                        self.assertEqual([row[:2] for row in seen], [(raw, copy)])
                        self.assertEqual((code, result['status']), (4, 'BLOCKED'), result)
                        self.assertFalse(result.get('approval') or result.get('setup_approval'))
                        if fault == 'mode':
                            self.assertEqual((first.stat().st_mode & 0o777, first.read_bytes()), (0o400, original))
                        elif fault == 'missing':
                            self.assertFalse(first.exists())
                        else:
                            self.assertEqual(digest(json.loads(first.read_bytes())), copy.stem.removeprefix('original-'))
                        self.assertEqual(trial.evidence(), (before[0], {**before[1], trial.intent: raw}, *before[2:]))
                        disputed = snapshot(archive)
                        trial.blocked_locally(apply)
                        self.assertEqual(snapshot(archive), disputed)
                        self.assertFalse(copy.exists() or trial.marker.exists() or trial.child.exists())
                        self.assertEqual((transfer.call_count, claim.call_count, trial.shared_counts()), (0, 0, (1, 1)))
                    finally:
                        if fault == 'mode':
                            first.chmod(0o600)
                        elif withheld.exists():
                            withheld.replace(first)
                    self.assertEqual(first.stat().st_ino, inode)
                    self.assertEqual(snapshot(archive), clean)

            # Now let the actual handoff finish before the destination conflict returns.
            result, code = trial.command('next', *apply)
            self.assertEqual((code, result['status'], transfer.call_count), (4, 'BLOCKED', 1), result)
            released = trial.evidence()
            self.assertIsNone(released[0]['state']['owner'])
            self.assertEqual(released[0]['tasks'], before[0]['tasks'])
            self.assertEqual(released[0]['state']['progress_guard'], before[0]['state']['progress_guard'])
            self.assertEqual(released[1:], ({**before[1], trial.intent: raw}, *before[2:]))
            self.assertEqual(trial.shared_counts(), (1, 1))
            self.assertEqual(trial.intent.read_bytes(), raw)
            self.assertFalse(trial.child.exists() or trial.marker.exists())
            self.assertEqual(copy.read_bytes(), b'{}')
            trial.reopen()
            trial.blocked_locally(apply)
            self.assertEqual(trial.evidence(), released)
            self.assertEqual((transfer.call_count, snapshot(archive)), (1, full))
            copy.rename(held)
            trial.finish_attachment(apply, before, raw)
            self.assertEqual((transfer.call_count, claim.call_count), (1, 1))
            self.assertTrue(copy.is_file())
            self.assertEqual(len(list(archive.glob('*.json'))), 71)
            # Attached readback still needs a separate child approval.
            from adp.personal_storage import load_state
            f.personal = load_state(trial.child)
            initial = f.personal.memory().inspect()
            proposal, code = trial.command('preview', '--for-operation', 'run')
            self.assertEqual((code, proposal['status']), (0, 'PREVIEW'), proposal)
            self.assertTrue(proposal['approval'])
            self.assertEqual(f.personal.memory().inspect(), initial)
            self.assertEqual(len(f.requests), before[2])

    def test_exact_preparation_pair_checks_only_missing_members(self):
        """Conflicting packet, missing members and exact reuse use the same writer."""
        with tempfile.TemporaryDirectory() as root:
            project = Project(Path(root))
            result = project.prepare()
            archive = project.archive
            folder = archive.directory
            value = archive.preparation(result.packet.preparation_reference)
            first, = folder.glob('preparation-*.json')
            second, = folder.glob('packet-*.json')
            expected = {p: p.read_bytes() for p in (first, second)}
            # A matching packet reference cannot legitimize an untyped approval.
            invalid = dict(value, additions=[{}])
            linked = replace(result.packet, preparation_reference=tickets.PREPARATION + digest(invalid))
            before = snapshot(folder)
            with self.assertRaisesRegex(ADPError, 'Invalid closed discovery fields'):
                archive.save_prepared(invalid, linked)
            self.assertEqual(snapshot(folder), before)
            for index in range(70):
                archive.freeze(replace(project.snapshot, observed_at=1 + index), project.original.issue.identity)
            self.assertEqual(len(list(folder.glob('*.json'))), 74)
            for missing in ((first, second), (first,), (second,), ()):
                with self.subTest(missing=len(missing), preparation=first in missing):
                    for path in missing:
                        path.rename(Path(root) / path.name)
                    if missing == (first, second):
                        slot = temporary_slot(second)
                        slot.symlink_to(Path(root) / 'absent')
                        before = snapshot(folder)
                        with self.assertRaisesRegex(ADPError, 'Symlinked'):
                            archive.save_prepared(value, result.packet)
                        self.assertEqual(snapshot(folder), before)
                        slot.unlink()
                    if not missing:
                        # Reuse needs no scratch file and must leave this path alone.
                        temporary_slot(second).mkdir()
                    if missing == (first,):
                        second.write_bytes(b'{}')
                        before = snapshot(folder)
                        with self.assertRaisesRegex(ADPError, 'Immutable ticket evidence differs'):
                            archive.save_prepared(value, result.packet)
                        self.assertEqual(snapshot(folder), before)
                        second.write_bytes(expected[second])
                    before = snapshot(folder)
                    with patch.object(tickets.os, 'scandir', side_effect=AssertionError('No scan')), \
                            patch.object(archive, '_read', wraps=archive._read) as reads, \
                            patch.object(tickets, 'atomic', wraps=atomic) as writes:
                        self.assertEqual(archive.save_prepared(value, result.packet), result.packet_reference)
                    self.assertCountEqual([c.args[0] for c in reads.call_args_list], set(expected) - set(missing))
                    self.assertEqual([c.args[0] for c in writes.call_args_list], list(missing))
                    self.assertEqual({p: p.read_bytes() for p in expected}, expected)
                    self.assertEqual({k: v for k, v in snapshot(folder).items() if k in before}, before)
                    self.assertEqual(len(list(folder.glob('*.json'))), 74)

    def test_recovery_checks_even_the_last_request(self):
        """Select by actual directory position. Never trust a second matching receipt."""
        with tempfile.TemporaryDirectory() as root:
            project = Project(Path(root))
            archive = project.archive
            result = project.prepare()
            value = archive.preparation(result.packet.preparation_reference)
            # Structurally valid search candidates only. The Personal reader
            # must separately authenticate a recovered judgment.
            for index in range(140):
                evidence = dict(value['review']['evidence'], reviewer=f'worker:{index:064x}')
                candidate = dict(value, review=dict(value['review'], evidence=evidence))
                path = archive.directory / ('preparation-' + digest(candidate) + '.json')
                atomic(path, encode(candidate, tickets.MAX_ARTIFACT), replace=False)
            with os.scandir(archive.directory) as entries:
                names = [e.name for e in entries if e.name != 'lock']
            last = next(name for name in reversed(names) if name.startswith('preparation-'))
            self.assertGreater(names.index(last), 65)
            reference = tickets.PREPARATION + last.removeprefix('preparation-').removesuffix('.json')
            expected = archive.preparation(reference)
            reviewer = expected['review']['evidence']['reviewer']
            self.assertEqual(archive.preparation_for(reviewer), (reference, expected))
            other = dict(expected, subject='f' * 64)
            path = archive.directory / ('preparation-' + digest(other) + '.json')
            atomic(path, encode(other, tickets.MAX_ARTIFACT), replace=False)
            with self.assertRaisesRegex(ADPError, 'Ambiguous interrupted preparation'):
                archive.preparation_for(reviewer)

    def test_pair_above_former_byte_limit(self):
        """An oversized packet still blocks both writes. A valid pair crosses 16 MiB."""
        with tempfile.TemporaryDirectory() as root:
            project = Project(Path(root))
            result = project.prepare()
            archive = project.archive
            folder = archive.directory
            value = archive.preparation(result.packet.preparation_reference)
            pair = [*folder.glob('packet-*.json'), *folder.glob('preparation-*.json')]
            self.assertEqual(len(pair), 2)
            space = 16 * 1024 * 1024 - size(folder)
            for path in pair:
                path.rename(Path(root) / path.name)
            fill_bytes(archive, project.snapshot, project.original.issue, space + 1)
            before = snapshot(folder)
            oversized = replace(result.packet, goal='x' * tickets.MAX_ARTIFACT)
            with self.assertRaises(ADPError):
                archive.save_prepared(value, oversized)
            self.assertEqual(snapshot(folder), before)
            self.assertEqual(archive.save_prepared(value, result.packet), result.packet_reference)
            self.assertEqual(size(folder), 16 * 1024 * 1024 + 1)
            self.assertLess(len(list(folder.glob('*.json'))), 64)
            full = snapshot(folder)
            self.assertEqual(archive.save_prepared(value, result.packet), result.packet_reference)
            self.assertEqual(snapshot(folder), full)


def size(folder):
    return sum(p.stat().st_size for p in folder.glob('*.json'))


def byte_record(archive, seed, issue, at, amount):
    """Fill with a real observation of the requested serialized size."""
    from adp.discovery_types import Text
    comments = tuple(Text(str(i), '', 'user', issue.updated_at, 'observation') for i in range(15))
    ticket = OriginalTicket(seed.repository, replace(issue, comments=comments), at)
    payload = amount - len(encode(data(ticket), tickets.MAX_ARTIFACT))
    assert 0 < payload <= len(comments) * 65000
    comments = tuple(replace(item, body='a' * min(65000, max(0, payload - i * 65000)))
                     for i, item in enumerate(comments))
    observed = replace(issue, comments=comments)
    ref = archive.freeze(replace(seed, issues=(observed,), observed_at=at), issue.identity)
    path = archive.directory / ('original-' + ref.split(':')[1] + '.json')
    assert archive.original(ref).issue == observed and path.stat().st_size == amount


def fill_bytes(archive, seed, issue, amount):
    part, remainder = divmod(amount, 20)
    for index in range(1, 21):
        byte_record(archive, seed, issue, index, part + remainder if index == 1 else part)
