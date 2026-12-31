"""Ticket evidence must fit before NEXT offers or releases an original transfer."""
from dataclasses import replace
import fcntl
import json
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
    records = set(archive.directory.iterdir()) - {archive.directory / 'lock'}
    assert len(records) < count
    for index in range(len(records), count):
        prior = replace(seed, observed_at=seed.observed_at - tickets.MAX_ARTIFACTS + index)
        reference = archive.freeze(prior, identity)
        assert archive.original(reference).observed_at == prior.observed_at
        path, = set(archive.directory.iterdir()) - records - {archive.directory / 'lock'}
        records.add(path)
    assert len(records) == count and sum(p.stat().st_size for p in records) < tickets.MAX_ARCHIVE // 2
    return path


class TicketCapacityTests(unittest.TestCase):
    def test_observation_matches_locked_freeze_for_missing_records(self):
        """Reduced bounds isolate one file or byte short, exact fits and full reuse."""
        with tempfile.TemporaryDirectory() as root:
            project = Project(Path(root))
            issue = project.original.issue
            seed = project.snapshot
            for bound in ('MAX_ARTIFACTS', 'MAX_ARCHIVE'):
                folder = Path(root) / bound
                archive = tickets.TicketArchive(folder, protected_roots=(project.product,))
                archive.require_freezable(seed, issue.identity, first_witness=True)
                self.assertEqual(list(folder.iterdir()), [])
                later = replace(seed, observed_at=seed.observed_at + 1)
                for observation, missing in ((seed, 2), (seed, 0), (later, 1), (later, 0)):
                    with self.subTest(bound=bound, missing=missing):
                        ticket = OriginalTicket(seed.repository, issue, observation.observed_at)
                        raw = encode(data(ticket), tickets.MAX_ARTIFACT)
                        present = list(folder.glob('*.json'))
                        fit = (len(present) + missing if bound == 'MAX_ARTIFACTS' else
                               sum(p.stat().st_size for p in present) + missing * len(raw))
                        before = snapshot(folder)
                        if missing:
                            with patch.object(tickets, bound, fit - 1):
                                with self.assertRaisesRegex(ADPError, 'capacity exhausted'):
                                    archive.require_freezable(observation, issue.identity, first_witness=True)
                                self.assertEqual(snapshot(folder), before)
                                with self.assertRaisesRegex(ADPError, 'capacity exhausted'):
                                    archive.freeze(observation, issue.identity, first_witness=True)
                                # The writer may create its lock, never part of a refused pair.
                                after = snapshot(folder)
                                after.pop('lock')
                                self.assertEqual(after, {k: v for k, v in before.items() if k != 'lock'})
                        before = snapshot(folder)
                        with patch.object(tickets, bound, fit):
                            archive.require_freezable(observation, issue.identity, first_witness=True)
                            self.assertEqual(snapshot(folder), before)
                            ref = archive.freeze(observation, issue.identity, first_witness=True)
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
                # The writer checks existing artifacts even when the pair itself fits.
                other = folder / 'unrelated'
                other.mkdir()
                for operation in (archive.require_freezable, archive.freeze):
                    with self.assertRaisesRegex(ADPError, 'Unsafe private ticket artifact'):
                        operation(seed, issue.identity)

    def test_accepted_next_rechecks_capacity_before_release_and_at_write(self):
        """A last REPORT read can consume the final slot. A later change leaves one real release."""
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
        archive = f.c.track.archive.directory
        extra = fill_archive(f.c.track, 64)
        held = f.base / 'extra-observation'
        full = snapshot(archive)
        request = f.http.request
        seen = []

        def consume_last_slot(method, path, body, **kwargs):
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
                self.assertTrue((archive / ('baseline-' + key(selected.identity) + '.json')).is_file())
                ticket = OriginalTicket(seed.repository, selected, seed.observed_at)
                copy = archive / ('original-' + digest(ticket) + '.json')
                self.assertFalse(copy.exists())
                held.rename(extra)
                seen.append((raw, copy, len(f.transport.calls)))
            return response

        release = Memory.handoff

        def change_after_release(memory):
            self.assertEqual(memory.directory, f.personal.directory)
            result = release(memory)
            self.assertIsNone(memory.inspect()['state']['owner'])
            held.rename(extra)
            return result

        with patch.object(Memory, 'handoff', autospec=True, side_effect=change_after_release) as transfer:
            # Fresh preview and fresh apply both stop before creating consent.
            trial.refused('next-preview', *trial.direct)
            trial.refused('next', *apply)
            self.assertFalse(trial.intent.exists() or trial.marker.exists())
            self.assertEqual((transfer.call_count, snapshot(archive)), (0, full))
            extra.rename(held)
            with patch.object(f.http, 'request', consume_last_slot):
                result, code = trial.command(*command)
            self.assertEqual(len(seen), 1, result)
            raw, copy, offset = seen[0]
            detail = f.prefix + '/issues/2'
            self.assertEqual(f.transport.calls[offset:], [detail,
                detail + '/dependencies/blocked_by?per_page=100&page=1', f.prefix + '/branches/trunk'])
            self.assertEqual((code, result['status'], transfer.call_count), (4, 'BLOCKED', 0), result)
            self.assertEqual(trial.evidence(), (before[0], {**before[1], trial.intent: raw}, *before[2:]))
            trial.reopen()
            trial.blocked_locally(apply)
            self.assertEqual((transfer.call_count, snapshot(archive)), (0, full))
            self.assertFalse(trial.child.exists() or trial.marker.exists())

            # Now let the actual handoff finish before the same record returns.
            extra.rename(held)
            result, code = trial.command('next', *apply)
            self.assertEqual((code, result['status'], transfer.call_count), (4, 'BLOCKED', 1), result)
            released = trial.evidence()
            self.assertIsNone(released[0]['state']['owner'])
            self.assertEqual(released[0]['tasks'], before[0]['tasks'])
            self.assertEqual(released[0]['state']['progress_guard'], before[0]['state']['progress_guard'])
            self.assertEqual(released[1:], ({**before[1], trial.intent: raw}, *before[2:]))
            self.assertEqual(trial.shared_counts(), (1, 1))
            self.assertEqual(trial.intent.read_bytes(), raw)
            self.assertFalse(trial.child.exists() or trial.marker.exists() or copy.exists())
            trial.reopen()
            trial.blocked_locally(apply)
            self.assertEqual(trial.evidence(), released)
            self.assertEqual((transfer.call_count, snapshot(archive)), (1, full))
            extra.rename(held)
            trial.finish_attachment(apply, before, raw)
            self.assertEqual(transfer.call_count, 1)
            self.assertTrue(copy.is_file())
            self.assertEqual(len(list(archive.glob('*.json'))), 64)
            # The fully attached child can be read back, but its first RUN cannot fit.
            from adp.personal_storage import load_state
            f.personal = load_state(trial.child)
            initial = f.personal.memory().inspect()
            proposal, code = trial.command('preview', '--for-operation', 'run')
            self.assertEqual((code, proposal['blockers'][0]['code']), (4, 'TICKET_FILE_CAPACITY_EXHAUSTED'), proposal)
            self.assertIsNone(proposal.get('approval'))
            self.assertEqual(f.personal.memory().inspect(), initial)
            self.assertEqual(len(f.requests), before[2])

    def test_exact_preparation_pair_checks_only_missing_members(self):
        """One short, conflicting packet, one missing member and full reuse use the same writer."""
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
            for index in range(60):
                archive.freeze(replace(project.snapshot, observed_at=1 + index), project.original.issue.identity)
            self.assertEqual(len(list(folder.glob('*.json'))), 64)
            for missing in ((first, second), (first,), (second,), ()):
                with self.subTest(missing=len(missing), preparation=first in missing):
                    for path in missing:
                        path.rename(Path(root) / path.name)
                    if missing:
                        extra = archive.freeze(replace(project.snapshot, observed_at=61), project.original.issue.identity)
                        before = snapshot(folder)
                        with self.assertRaisesRegex(ADPError, 'file capacity exhausted'):
                            archive.save_prepared(value, result.packet)
                        self.assertEqual(snapshot(folder), before)
                        (folder / ('original-' + extra.split(':')[1] + '.json')).rename(Path(root) / 'extra')
                    if missing == (first,):
                        second.write_bytes(b'{}')
                        before = snapshot(folder)
                        with self.assertRaisesRegex(ADPError, 'Immutable ticket evidence differs'):
                            archive.save_prepared(value, result.packet)
                        self.assertEqual(snapshot(folder), before)
                        second.write_bytes(expected[second])
                    before = snapshot(folder)
                    with patch.object(archive, '_preflight', wraps=archive._preflight) as scans:
                        self.assertEqual(archive.save_prepared(value, result.packet), result.packet_reference)
                    scans.assert_called_once()
                    self.assertEqual({p: p.read_bytes() for p in expected}, expected)
                    self.assertEqual({k: v for k, v in snapshot(folder).items() if k in before}, before)
                    self.assertEqual(len(list(folder.glob('*.json'))), 64)

    def test_pair_exact_byte_cost(self):
        """One excess byte prevents both writes even with file headroom."""
        with tempfile.TemporaryDirectory() as root:
            project = Project(Path(root))
            result = project.prepare()
            archive = project.archive
            folder = archive.directory
            value = archive.preparation(result.packet.preparation_reference)
            pair = [*folder.glob('packet-*.json'), *folder.glob('preparation-*.json')]
            self.assertEqual(len(pair), 2)
            space = tickets.MAX_ARCHIVE - size(folder)
            for path in pair:
                path.rename(Path(root) / path.name)
            extra, amount = fill_bytes(archive, project.snapshot, project.original.issue, space + 1)
            before = snapshot(folder)
            with self.assertRaisesRegex(ADPError, 'byte capacity exhausted'):
                archive.save_prepared(value, result.packet)
            self.assertEqual(snapshot(folder), before)
            extra.rename(Path(root) / 'extra')
            byte_record(archive, project.snapshot, project.original.issue, 1, amount - 1)
            self.assertEqual(archive.save_prepared(value, result.packet), result.packet_reference)
            self.assertEqual(size(folder), 16 * 1024 * 1024)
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
    return path


def fill_bytes(archive, seed, issue, amount):
    part, remainder = divmod(amount, 20)
    for index in range(2, 21):
        byte_record(archive, seed, issue, index, part)
    return byte_record(archive, seed, issue, 1, part + remainder), part + remainder
