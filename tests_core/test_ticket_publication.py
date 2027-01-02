"""Private ticket evidence and actual stopped offline edits through M1, Guard and M3."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import fcntl
import json
import os
from pathlib import Path
import sys
from threading import Event
from unittest.mock import patch

from adp.autonomous_track import AutonomousTrack
from adp.conductor import Conductor
from adp.discovery_schema import digest
from adp.discovery_types import Relation, Status, Target
from adp.errors import ADPError, AuthorityError
from adp.guard import ProgressGuard
from adp.guard_types import DecisionKind, data
from adp.memory import Memory
from adp.network_git import GitHubCAS
from adp.schema import encode, key
from adp.storage import lock_held, temporary_slot
from adp.ticket_preparation import MAX_ARTIFACT, TicketArchive, TicketPreparer, preparation_subject
from adp.ticket_publication import DependencyEdit, TicketPublisher
sys.path.append(str(Path(__file__).resolve().parents[1] / "tests_m7"))
import test_autonomous_lifecycle as fixtures


class TicketEvidenceTests(fixtures.Cases):
    publication = fixtures.TicketPublicationTests.publication

    def setUp(self):
        self.start_publication()

    def start_publication(self):
        self.f = f = self.fixture()
        self.publisher, self.inputs, self.track = self.publication(f)
        self.preparer = f.scope.preparer
        self.folder = self.preparer.archive.directory

    def reopen(self):
        """Keep the original disk state, external authorities and synthetic remote."""
        f = self.f
        memory = Memory(f.memory.directory, f.memory.repository_id, ref=f.memory.ref, author=f.memory.author)
        guard = ProgressGuard(memory, authority=f.authority, clock=lambda: f.now)
        c = Conductor(memory, guard, f.readiness, f.runtime, f.authority, f.projects, clock=lambda: f.now)
        archive = TicketArchive(self.folder, protected_roots=(f.root, memory.directory))
        self.preparer = TicketPreparer(adapters=(f.discovery,), planner=f.readiness.planner,
            policy=f.spec.policy_factory(), authority=f.authority, archive=archive, clock=lambda: f.now)
        self.publisher = TicketPublisher(c, f.admission, GitHubCAS(f.target, f.server))

    def publish(self):
        return self.publisher.publish(self.inputs, track=self.track, preparer=self.preparer,
            dependency_edits=self.inputs.dependency_edits)

    def recover(self):
        return self.publisher.recover(preparer=self.preparer)

    def effects(self):
        return self.f.memory.observation()["state"]["execution"]["ticket_effects"]

    def writes(self):
        return [m for m, _, _ in self.f.server.calls if m != "GET"]

    def proposal(self):
        change, = self.inputs.proposal.changes
        fields = {change.field.lower(): change.after}
        return {"original": self.inputs.scope.original_reference, "inputs": data(self.inputs), "edges": [],
            "operations": [["PATCH", "/repos/demo/project/issues/1", fields, {"fields": fields}]],
            "envelope": "OBSERVED_VERSION", "track": data(self.track)}

    def assert_observed(self, identifier, row):
        f = self.f
        state = f.memory.observation()
        task = state["tasks"][key(f.admission.task_id)]
        assignment = task["assignments"][row["assignment"]]
        self.assertEqual((row["status"], row["generation"]), ("OBSERVED", f.generation))
        self.assertEqual(assignment["worker"], "ticket:" + identifier)
        self.assertEqual(assignment["status"], "accepted")
        self.assertEqual(assignment["result"]["evidence"], [row["receipt"]])
        self.assertEqual(assignment["result"]["outcome"], "PASS")
        effect = row["effect"]
        self.assertEqual(effect["logical_step"], identifier)
        self.assertIsNone(effect["predecessor"])
        facts = self.publisher.c.journal.effect_prior(identifier, self.publisher.c.guard)
        self.assertEqual(facts["attempt"], effect["permit"]["token"])
        self.assertEqual((facts["dispatch"], facts["stop"], facts["effect"], facts["outcome"]),
            ("DISPATCHED", "STOPPED", "PRESENT", "PASS"))
        self.assertEqual(self.publisher.c.guard.inspect(f.admission.task_id, row["requirement"]).kind, DecisionKind.ALLOW)
        self.assertEqual(f.runtime.dispatch_count, 0)

    def test_exact_declaration_reuse_after_conflict_and_failed_link(self):
        """An interrupted physical write or conflicting bytes cannot spend a permit."""
        f = self.f
        before = f.memory.observation()
        bundle = self.proposal()
        path = self.folder / ("effect-" + digest(bundle) + ".json")
        slot = temporary_slot(path)
        slot.mkdir()
        with self.assertRaisesRegex(ADPError, "Unsafe private ticket artifact"):
            self.publish()
        slot.rmdir()
        link = os.link

        def interrupt(source, destination, **kwargs):
            if destination == path:
                self.assertTrue(lock_held(self.folder))
                self.assertEqual(source.read_bytes(), encode(bundle, MAX_ARTIFACT))
                raise OSError("declaration link")
            return link(source, destination, **kwargs)

        with patch("os.link", side_effect=interrupt), self.assertRaisesRegex(OSError, "declaration link"):
            self.publish()
        self.assertFalse(path.exists())
        self.assertFalse(slot.exists())
        path.write_bytes(b"{}")
        path.chmod(0o600)
        with self.assertRaisesRegex(ADPError, "Immutable ticket evidence differs"):
            self.publish()
        self.assertEqual(path.read_bytes(), b"{}")
        self.assertEqual(f.memory.observation(), before)
        self.assertEqual(f.server.calls, [])
        path.write_bytes(encode(bundle, MAX_ARTIFACT))
        retained = path.stat()
        f.server.before_write = lambda: self.assertFalse(lock_held(self.folder))
        self.assertEqual(self.publish(), "PREPARING")
        self.assertEqual(self.writes(), ["PATCH"])
        self.assertEqual((path.stat().st_ino, path.stat().st_mtime_ns), (retained.st_ino, retained.st_mtime_ns))
        self.assertEqual(path.read_bytes(), encode(bundle, MAX_ARTIFACT))

    def test_both_records_obey_exact_byte_bound_and_wait_for_writer(self):
        """Count the newline, reject one more byte, and serialize a competing writer."""
        archive = self.preparer.archive
        self.assertEqual(MAX_ARTIFACT, 1 << 20)
        value = {"body": "x" * (MAX_ARTIFACT - len(encode({"body": ""})))}
        raw = encode(value, MAX_ARTIFACT)
        for save, kind, prefix in ((archive.save_effect, "ticket-effect:", "effect-"),
                                   (archive.save_observation, "ticket-observation:", "effect-observation-")):
            path = self.folder / (prefix + digest(value) + ".json")
            waiting = Event()
            flock = fcntl.flock

            def contend(fd, mode):
                if mode == fcntl.LOCK_EX:
                    waiting.set()
                return flock(fd, mode)

            with ThreadPoolExecutor(1) as pool, (self.folder / "lock").open("rb") as other:
                flock(other, fcntl.LOCK_EX)
                with patch("fcntl.flock", side_effect=contend):
                    future = pool.submit(save, value)
                    try:
                        self.assertTrue(waiting.wait(5))
                        self.assertFalse(future.done())
                        self.assertFalse(path.exists())
                    finally:
                        flock(other, fcntl.LOCK_UN)
                    self.assertEqual(future.result(), kind + digest(value))
            self.assertEqual(path.read_bytes(), raw)
            oversized = {"body": value["body"] + "x"}
            with self.assertRaisesRegex(ADPError, "size limit"):
                save(oversized)
            self.assertFalse((self.folder / (prefix + digest(oversized) + ".json")).exists())
        self.assertEqual(self.effects(), {})
        self.assertEqual(self.writes(), [])

    def test_cold_recovery_after_observation_link_failure(self):
        """Recover the actual PATCH from its intent and fresh readback."""
        self.interrupt_and_recover(saved=False)

    def test_cold_recovery_after_observation_checkpoint_failure(self):
        """Reuse the delivered immutable bytes and settle the original permit."""
        self.interrupt_and_recover(saved=True)

    def interrupt_and_recover(self, saved):
        f = self.f
        link, checkpoint = os.link, f.memory._checkpoint

        def interrupt_link(source, destination, **kwargs):
            if destination.name.startswith("effect-observation-"):
                raise OSError("observation link")
            return link(source, destination, **kwargs)

        def interrupt_checkpoint(head, state, tasks, **kwargs):
            if any(r["status"] == "OBSERVED" for r in state["execution"]["ticket_effects"].values()):
                raise OSError("observation checkpoint")
            return checkpoint(head, state, tasks, **kwargs)

        fault = patch.object(f.memory, "_checkpoint", side_effect=interrupt_checkpoint) if saved else patch(
            "os.link", side_effect=interrupt_link)
        with fault, self.assertRaisesRegex(OSError, "observation checkpoint" if saved else "observation link"):
            self.publish()
        (identifier, pending), = self.effects().items()
        remote = f.discovery.snapshot.issues[0]
        self.assertEqual(remote.title, self.inputs.proposal.changes[0].after)
        self.assertEqual(self.writes(), ["PATCH"])
        self.assertEqual((pending["status"], pending["receipt"], pending["observed_revision"]),
            ("SUBMITTED", "ticket:pending", None))
        bundle = self.proposal()
        self.assertEqual(identifier, digest({"bundle": digest(bundle), "index": 0, "repository": f.config.identity}))
        proposal = self.folder / ("effect-" + digest(bundle) + ".json")
        self.assertEqual(proposal.read_bytes(), encode(bundle, MAX_ARTIFACT))
        self.assertEqual(pending["reference"], "ticket-effect:" + digest(bundle))
        self.assertEqual(pending["request"]["edit_reference"], pending["reference"])
        intent = f.memory.control / ("ticket-intent-" + identifier + ".json")
        claim = intent.read_bytes()
        self.assertEqual(json.loads(claim), {"effect": identifier, "generation": f.generation,
            "request": digest(pending["request"])})
        observed = {"effect": identifier, "track": data(f.readiness.observe()), "transport_stopped": True}
        path = self.folder / ("effect-observation-" + digest(observed) + ".json")
        self.assertEqual(list(self.folder.glob("effect-observation-*")), [path] if saved else [])
        retained = path.stat() if saved else None
        self.reopen()
        f.authority.denied = {"ticket/edit", "ticket/observed-version"}
        self.assertTrue(self.recover())
        row = self.effects()[identifier]
        for field in ("assignment", "reference", "request", "generation"):
            self.assertEqual(row[field], pending[field])
        for field in ("permit", "clock", "logical_step", "predecessor"):
            self.assertEqual(row["effect"][field], pending["effect"][field])
        self.assertEqual(intent.read_bytes(), claim)
        self.assertEqual(row["observed_revision"], remote.revision)
        self.assertEqual(row["receipt"], "ticket-observation:" + digest(observed))
        self.assertEqual(path.read_bytes(), encode(observed, MAX_ARTIFACT))
        if saved:
            self.assertEqual((path.stat().st_ino, path.stat().st_mtime_ns), (retained.st_ino, retained.st_mtime_ns))
        self.assert_observed(identifier, row)
        settled = f.memory.observation()
        item = settled["state"]["progress_guard"]["requirements"][row["requirement"]]
        self.assertEqual(item["last"]["settlement"]["lineage"]["ordinal"], 1)
        self.assertFalse(item["last"]["settlement"]["accepted"])
        self.assertIsNone(item["active"])
        self.assertTrue(self.recover())
        with self.assertRaisesRegex(AuthorityError, "ticket/edit"):
            self.publish()
        self.assertEqual(f.memory.observation(), settled)
        self.assertEqual(self.writes(), ["PATCH"])

    def test_present_without_native_stop_cannot_acquire_a_receipt(self):
        """Withhold only the original owner after PATCH, then restore its exact bytes."""
        for delivered in (True, False):
            with self.subTest(delivered=delivered):
                if not delivered:
                    self.start_publication()
                    self.f.server.loss = "before"
                self.withhold_stop(delivered)

    def withhold_stop(self, delivered):
        f = self.f
        observe = f.readiness.observe
        missing = self.folder.parent / "withheld"

        def without_owner():
            track = observe()
            if self.writes():
                identifier, = self.effects()
                (f.service.effect_path(identifier) / "owner.json").rename(missing)
            return track

        with patch.object(f.readiness, "observe", side_effect=without_owner):
            self.assertEqual(self.publish(), "UNKNOWN")
        change = self.inputs.proposal.changes[0]
        self.assertEqual(f.discovery.snapshot.issues[0].title, change.after if delivered else change.before)
        self.reopen()
        self.assertFalse(self.recover())
        self.assertEqual(self.publish(), "UNKNOWN")
        (identifier, row), = self.effects().items()
        self.assertEqual((row["status"], row["receipt"]), ("SUBMITTED", "ticket:pending"))
        self.assertFalse(list(self.folder.glob("effect-observation-*")))
        self.assertEqual(self.publisher.c.journal.effect_prior(identifier, self.publisher.c.guard)["stop"], "UNKNOWN")
        with self.assertRaisesRegex(ADPError, "Unreconciled ticket effect"):
            self.publisher.c.handoff(authorized=True)
        missing.rename(self.publisher.service.effect_path(identifier) / "owner.json")
        self.assertEqual(self.recover(), delivered)
        if delivered:
            self.assert_observed(identifier, self.effects()[identifier])
        else:
            facts = self.publisher.c.journal.effect_prior(identifier, self.publisher.c.guard)
            self.assertEqual((facts["stop"], facts["effect"]), ("STOPPED", "UNKNOWN"))
            self.assertFalse(self.publisher.c.guard.retryable(facts))
        self.assertEqual(self.writes(), ["PATCH"])

    def test_unconfirmed_transport_keeps_actual_stop_false_and_fences_handoff(self):
        """Even a visible edit cannot establish stop after an unconfirmed response."""
        f = self.f
        request = f.server.request

        def uncertain(method, *args, **kwargs):
            result = request(method, *args, **kwargs)
            if method == "PATCH":
                raise ADPError("transport lost without stop confirmation")
            return result

        with patch.object(f.server, "request", side_effect=uncertain):
            self.assertEqual(self.publish(), "UNKNOWN")
        self.reopen()
        self.assertTrue(self.publisher.service.unconfirmed_contexts())
        self.assertFalse(self.recover())
        self.assertEqual(self.publish(), "UNKNOWN")
        (identifier, row), = self.effects().items()
        self.assertEqual(row["status"], "UNKNOWN")
        self.assertEqual(f.discovery.snapshot.issues[0].title, self.inputs.proposal.changes[0].after)
        observed = {"effect": identifier, "track": data(f.readiness.observe()), "transport_stopped": False}
        self.assertEqual(row["receipt"], "ticket-observation:" + digest(observed))
        path = self.folder / ("effect-observation-" + digest(observed) + ".json")
        self.assertEqual(path.read_bytes(), encode(observed, MAX_ARTIFACT))
        with self.assertRaisesRegex(ADPError, "confirmed stop"):
            self.publisher._retained_observation(self.preparer.archive, identifier, row)
        facts = self.publisher.c.journal.effect_prior(identifier, self.publisher.c.guard)
        self.assertEqual((facts["stop"], facts["effect"]), ("UNKNOWN", "UNKNOWN"))
        with self.assertRaisesRegex(ADPError, "stop"):
            f.memory.handoff()
        self.assertEqual(self.writes(), ["PATCH"])

    def test_retained_proposal_and_observation_must_match_effect_and_revision(self):
        """Cold reads require both intact files and the original semantic binding."""
        self.assertEqual(self.publish(), "PREPARING")
        self.reopen()
        (identifier, row), = self.effects().items()
        before = self.f.memory.observation()
        for field, prefix in (("reference", "effect-"), ("receipt", "effect-observation-")):
            path = self.folder / (prefix + row[field].split(":")[1] + ".json")
            raw = path.read_bytes()
            saved = path.rename(path.with_suffix(".held"))
            with self.assertRaises(FileNotFoundError):
                self.recover()
            saved.rename(path)
            path.write_bytes(b"{}\n")
            with self.assertRaisesRegex(ADPError, "differs"):
                self.recover()
            path.write_bytes(raw)
        with self.assertRaisesRegex(ADPError, "observation/confirmed stop"):
            self.publisher._retained_observation(self.preparer.archive, digest(identifier), row)
        with self.assertRaisesRegex(ADPError, "version evidence"):
            self.publisher._retained_observation(self.preparer.archive, identifier,
                dict(row, observed_revision=row["request"]["issue_revision"]))
        self.assertTrue(self.recover())
        self.assertEqual(self.f.memory.observation(), before)
        self.assertEqual(self.writes(), ["PATCH"])

    def test_unadmitted_declaration_requires_current_approval_before_first_attempt(self):
        """An original unclaimed seed can resume only through exact authorization."""
        f = self.f
        checkpoint = f.memory._checkpoint

        def interrupt(head, state, tasks, **kwargs):
            for row in state["execution"]["ticket_effects"].values():
                if state["progress_guard"]["requirements"][row["requirement"]]["active"]:
                    raise OSError("before initial reservation")
            return checkpoint(head, state, tasks, **kwargs)

        with patch.object(f.memory, "_checkpoint", side_effect=interrupt), self.assertRaisesRegex(OSError, "initial reservation"):
            self.publish()
        (identifier, row), = self.effects().items()
        self.assertIsNone(row["effect"]["permit"])
        self.assertEqual(row["status"], "PREPARED")
        self.assertFalse((f.memory.control / ("ticket-intent-" + identifier + ".json")).exists())
        self.reopen()
        f.authority.denied = {"ticket/observed-version"}
        with self.assertRaisesRegex(AuthorityError, "observed-version"):
            self.recover()
        self.assertEqual(self.effects(), {identifier: row})
        self.assertEqual(self.writes(), [])
        f.authority.denied.clear()
        self.assertTrue(self.recover())
        self.assertEqual(self.effects()[identifier]["assignment"], row["assignment"])
        self.assert_observed(identifier, self.effects()[identifier])
        self.assertEqual(self.writes(), ["PATCH"])

    def test_post_authorization_version_change_fences_the_first_write(self):
        """A valid private proposal cannot waive fresh identity and version checks."""
        f = self.f

        def drift(path):
            original, other = f.discovery.snapshot.issues
            f.discovery.snapshot = replace(f.discovery.snapshot, issues=(replace(original, revision="e" * 64), other))
        f.server.read_hook = drift
        with self.assertRaisesRegex(ADPError, "changed after authorization reads"):
            self.publish()
        row, = self.effects().values()
        self.assertEqual(row["status"], "PREPARED")
        self.assertIsNotNone(row["effect"]["permit"])
        self.assertEqual([m for m, _, _ in f.server.calls], ["GET", "GET"])
        self.assertFalse(list(f.memory.control.glob("ticket-intent-*")))

    def test_expired_review_unapproved_edge_and_changed_native_identity_refuse(self):
        """Check approval freshness, dependency conservation and the final target."""
        f = self.f
        prepared = self.inputs
        original = self.preparer.archive.original(prepared.scope.original_reference)
        expired = replace(prepared.review, observed_at=f.now - 2, expires_at=f.now - 1, evidence=None)
        subject = preparation_subject(original, prepared.scope, prepared.proposal, expired, self.track)
        evidence = f.authority.grant(purpose="ticket/preparation", subject=subject)
        self.inputs = replace(prepared, review=replace(expired, evidence=evidence))
        with self.assertRaisesRegex(ADPError, "exact ticket diff review"):
            self.publish()
        other = f.discovery.snapshot.issues[1]
        self.inputs = replace(prepared, dependency_edits=(DependencyEdit(other.identity, 102, True),))
        with self.assertRaisesRegex(ADPError, "approved dependency meaning"):
            self.publish()
        self.assertEqual(self.effects(), {})
        self.assertEqual(f.server.calls, [])
        self.inputs = prepared
        request = f.server.request

        def changed(method, path, *args, **kwargs):
            response = request(method, path, *args, **kwargs)
            if method == "GET" and path.endswith("/issues/1"):
                return fixtures.Response(200, b'{"node_id":"another","number":1}')
            return response

        with patch.object(f.server, "request", side_effect=changed), self.assertRaisesRegex(ADPError, "identity changed"):
            self.publish()
        self.assertEqual([m for m, _, _ in f.server.calls], ["GET", "GET"])
        self.assertFalse(list(f.memory.control.glob("ticket-intent-*")))

    def test_observed_patch_survives_partial_dependency_removal(self):
        """Both canonical map orders must recover the same partial bundle."""
        for patch_first, direct in ((True, False), (False, False), (True, True)):
            with self.subTest(patch_first=patch_first, direct=direct):
                if not patch_first or direct:
                    self.start_publication()
                self.partial_removal(patch_first, direct)

    def test_reserved_second_unit_recovers_before_permit_projection(self):
        """Rebind the original active reservation with no second grant or delivery."""
        self.partial_removal(True, False, before_binding=True)

    def partial_removal(self, patch_first, direct, *, before_binding=False):
        f = self.f
        original, other = f.discovery.snapshot.issues
        edge = Relation("BLOCKED_BY", Target("demo/project", other.number, other.identity.issue_id),
            "NATIVE", "fixture:external-drift")
        f.discovery.snapshot = replace(f.discovery.snapshot, issues=(replace(original, revision="e" * 64,
            relations=(edge,)), other))
        edge = DependencyEdit(other.identity, 102, False)
        self.publisher, inputs, self.track = self.publication(f)
        original = self.preparer.archive.original(inputs.scope.original_reference)
        # Only vary reviewed inputs. M1 persists a digest-sorted map, not dispatch order.
        for n in range(64):
            change = replace(inputs.proposal.changes[0], after=f"Clarified title {n}")
            proposal = replace(inputs.proposal, changes=(change,))
            subject = preparation_subject(original, inputs.scope, proposal, inputs.review, self.track)
            review = replace(inputs.review, evidence=f.authority.grant(purpose="ticket/preparation", subject=subject))
            self.inputs = replace(inputs, proposal=proposal, review=review, dependency_edits=(edge,))
            bundle = self.proposal()
            bundle["edges"] = [data(edge)]
            bundle["operations"].append(["DELETE", "/repos/demo/project/issues/1/dependencies/blocked_by/102",
                None, {"edge": data(edge)}])
            ids = [digest({"bundle": digest(bundle), "index": i, "repository": f.config.identity}) for i in (0, 1)]
            if (ids[0] < ids[1]) == patch_first:
                break
        else:
            self.fail("Did not construct requested M1 order")
        link = os.link

        def interrupt(source, destination, **kwargs):
            if destination.name.startswith("effect-observation-") and self.writes() == ["PATCH", "DELETE"]:
                raise OSError("second readback")
            return link(source, destination, **kwargs)

        checkpoint = f.memory._checkpoint

        def interrupt_binding(head, state, tasks, **kwargs):
            row = state["execution"]["ticket_effects"].get(ids[1])
            if row and row["effect"]["permit"] is not None:
                raise OSError("second permit")
            return checkpoint(head, state, tasks, **kwargs)

        fault = patch.object(f.memory, "_checkpoint", side_effect=interrupt_binding) if before_binding else patch(
            "os.link", side_effect=interrupt)
        with fault, self.assertRaisesRegex(OSError, "second permit" if before_binding else "second readback"):
            self.publish()
        rows = self.effects()
        self.assertEqual(list(rows), sorted(ids))
        first, = (r for r in rows.values() if r["status"] == "OBSERVED")
        second = rows[ids[1]]
        if before_binding:
            self.assertEqual(second["status"], "PREPARED")
            self.assertIsNone(second["effect"]["permit"])
            item = f.memory.observation()["state"]["progress_guard"]["requirements"][second["requirement"]]
            active = item["active"]["id"]
            self.assertEqual(self.writes(), ["PATCH"])
        else:
            self.assertEqual(second["status"], "SUBMITTED")
            self.assertEqual(f.discovery.snapshot.issues[0].relations, ())
        self.assertEqual(second["request"]["issue_revision"], first["observed_revision"])
        self.assertEqual(second["reference"], first["reference"])
        self.reopen()
        if direct:
            self.assertEqual(self.publish(), "PREPARING")
        else:
            self.assertTrue(self.recover())
        if before_binding:
            self.assertEqual(self.effects()[ids[1]]["effect"]["permit"]["token"], active)
        self.assertEqual(f.discovery.snapshot.issues[0].relations, ())
        self.assertIn(first, self.effects().values())
        self.assertEqual(self.publish(), "PREPARING")
        self.assertEqual(len(self.effects()), 2)
        for identifier, row in self.effects().items():
            self.assert_observed(identifier, row)
        self.assertEqual(self.writes(), ["PATCH", "DELETE"])

    def test_possible_delivery_never_replays_or_crosses_generation(self):
        """A stopped request with no observed change has uncertain delivery."""
        f = self.f
        f.server.loss = "before"
        before = f.discovery.snapshot
        self.assertEqual(self.publish(), "UNKNOWN")
        self.reopen()
        self.assertFalse(self.recover())
        (identifier, row), = self.effects().items()
        facts = self.publisher.c.journal.effect_prior(identifier, self.publisher.c.guard)
        self.assertEqual((facts["stop"], facts["effect"]), ("STOPPED", "UNKNOWN"))
        self.assertEqual(f.discovery.snapshot, before)
        self.assertFalse(f.guard.retryable(facts))
        self.assertEqual(self.publish(), "UNKNOWN")
        self.take_over()
        with self.assertRaisesRegex(ADPError, "unfinished ticket effects"):
            self.recover()
        self.assertEqual(self.effects(), {identifier: row})
        self.assertEqual(self.writes(), ["PATCH"])
        self.assertEqual(f.discovery.snapshot, before)

    def take_over(self):
        f = self.f
        owner = f.memory.observation()["state"]["owner"]["id"]
        (f.memory.control / "owner.json").unlink()
        f.memory.claim("replacement", takeover=True, confirmed_stopped_owner=owner)
        self.reopen()

    def test_track_blocks_without_publisher_and_requires_new_review_after_edit(self):
        """PREPARING needs a complete fresh DAG and independently reviewed packet."""
        f = self.f
        denied = self.fixture()
        _, proposed, _ = self.publication(denied)
        spec = replace(denied.spec, assess=lambda *_: proposed)
        result = AutonomousTrack(denied.conductor, denied.window, (spec,)).run(authorized=True)
        self.assertEqual(result["track"]["slots"][digest(spec.identity)]["status"], "BLOCKED_OPERATOR")
        self.assertEqual(denied.server.calls, [])
        self.assertEqual(denied.runtime.dispatch_count, 0)

        assessments = []

        def assess(original, track, inspection):
            inputs = f.assess(original, track, inspection)
            proposal = replace(inputs.proposal, changes=self.inputs.proposal.changes)
            subject = preparation_subject(original, inputs.scope, proposal, inputs.review, track)
            assessments.append(subject)
            evidence = f.authority.grant(purpose="ticket/preparation", subject=subject)
            return replace(inputs, proposal=proposal, review=replace(inputs.review, evidence=evidence))

        spec = replace(f.spec, assess=assess, ticket_publisher=self.publisher)
        caller = AutonomousTrack(f.conductor, f.window, (spec,))
        result = caller.run(authorized=True)
        slot = result["track"]["slots"][digest(spec.identity)]
        self.assertEqual((slot["status"], slot["packet"], result["tasks"]), ("PREPARING", None, {}))
        self.assertEqual(len(assessments), 1)
        self.assertEqual(self.writes(), ["PATCH"])
        complete = f.discovery.snapshot
        f.discovery.snapshot = replace(complete, coverage=())
        with self.assertRaisesRegex(ADPError, "Incomplete track"):
            caller.run(authorized=True)
        self.assertEqual(len(assessments), 1)
        f.discovery.snapshot = complete
        f.authority.denied = {"ticket/preparation"}
        result = caller.run(authorized=True)
        slot = result["track"]["slots"][digest(spec.identity)]
        self.assertEqual((slot["status"], slot["packet"]), ("BLOCKED_OPERATOR", None))
        self.assertNotEqual(assessments[0], assessments[1])
        f.authority.denied.clear()
        self.assertIsNotNone(caller._prepare(spec, f.readiness.observe()))
        slot = caller.status()["track"]["slots"][digest(spec.identity)]
        self.assertEqual(slot["status"], "ACTIVE")
        packet = self.preparer.archive.packet(slot["packet"])
        self.assertEqual(packet.prepared_issue_revision, complete.issues[0].revision)
        self.assertEqual(packet.execution_authority, "UNKNOWN")
        self.assertEqual(self.writes(), ["PATCH"])
        self.assertEqual(f.runtime.dispatch_count, 0)

    def test_repeat_after_takeover_cannot_record_a_visible_old_submission(self):
        """Refuse before projecting an old owner's pending observation or facts."""
        link = os.link

        def interrupt(source, destination, **kwargs):
            if destination.name.startswith("effect-observation-"):
                raise OSError("observation link")
            return link(source, destination, **kwargs)

        with patch("os.link", side_effect=interrupt), self.assertRaisesRegex(OSError, "observation link"):
            self.publish()
        self.take_over()
        state = self.f.memory.observation()
        with self.assertRaisesRegex(ADPError, "generation"):
            self.publish()
        self.assertEqual(self.f.memory.observation(), state)
        self.assertFalse(list(self.folder.glob("effect-observation-*")))
        self.assertEqual(self.writes(), ["PATCH"])

    def test_unknown_ticket_stop_fences_another_ready_track_task(self):
        """A missing stop cannot report quiescence or let the next lane dispatch."""
        f = self.f
        two, other = f.dependent_track(dependent=False)
        spec = replace(f.spec, assess=lambda *_: self.inputs, ticket_publisher=self.publisher)
        caller = AutonomousTrack(f.conductor, two.window, (spec, two.tasks[1]))
        observe = f.readiness.observe
        missing = f.base / "withheld"

        def withhold():
            track = observe()
            if self.writes() and not missing.exists():
                identifier, = self.effects()
                (f.service.effect_path(identifier) / "owner.json").rename(missing)
            return track

        initial = observe()
        self.assertIn(other.identity, initial.order)
        self.assertEqual(next(c.status for c in initial.candidates if c.identity == other.identity), Status.READY)
        with patch.object(f.readiness, "observe", side_effect=withhold):
            result = caller.run(authorized=True)
        self.assertTrue(missing.exists())
        self.assertEqual((result["status"], result["background_work"]), ("UNKNOWN", "UNKNOWN"))
        self.assertTrue(result["unconfirmed_contexts"])
        self.assertEqual(f.runtime.dispatch_count, 0)
        self.assertEqual(caller.run(authorized=True)["status"], "UNKNOWN")
        self.assertEqual(f.runtime.dispatch_count, 0)
        identifier, = self.effects()
        missing.rename(f.service.effect_path(identifier) / "owner.json")
        self.assertTrue(self.recover())
        self.assertEqual(self.writes(), ["PATCH"])

    def test_adopt_successful_successor_without_promoting_nonlaunch(self):
        """Only the observed successor is accepted. Its predecessor remains spent."""
        from adp.network_http import RequestNotLaunched
        from adp.runtime_limits import authorization_require, AuthorizationPredicate
        f = self.f
        spec = replace(f.spec, ticket_publisher=self.publisher)
        caller = AutonomousTrack(f.conductor, f.window, (spec,))
        caller._window(create=True)
        request = f.server.request

        def refuse(method, *args, **kwargs):
            if method == "PATCH":
                try:
                    authorization_require(False, "Controlled completed refusal", "CALLBACK_DENIED")
                except AuthorizationPredicate as error:
                    raise RequestNotLaunched(error)
            return request(method, *args, **kwargs)

        with patch.object(f.server, "request", side_effect=refuse):
            self.assertEqual(self.publish(), "UNKNOWN")
        (identifier, original), = self.effects().items()
        self.assertTrue(self.recover())
        rows = self.effects()
        successor, = (r for i, r in rows.items() if i != identifier)
        self.assertEqual(rows[identifier], original)
        facts = f.conductor.journal.effect_prior(identifier, f.guard)
        self.assertEqual((facts["stop"], facts["effect"]), ("STOPPED", "ABSENT"))
        self.assertEqual(successor["effect"]["predecessor"], original["effect"]["permit"]["token"])
        self.assertEqual(successor["status"], "OBSERVED")
        f.conductor.handoff(authorized=True)
        f.memory.claim("new-ticket-owner")
        caller.adopt_generation(authorized=True)
        self.assertTrue(self.recover())
        self.assertEqual(self.effects(), rows)
        assignments = f.memory.observation()["tasks"][key(f.admission.task_id)]["assignments"]
        self.assertEqual(assignments[original["assignment"]]["status"], "incomplete")
        self.assertEqual(assignments[successor["assignment"]]["status"], "accepted")
        self.assertEqual(self.writes(), ["PATCH"])

    def test_track_fences_observed_checkpoint_without_original_stop(self):
        """The observed journal row can precede Guard settlement and acceptance."""
        f = self.f
        two, other = f.dependent_track(dependent=False)
        spec = replace(f.spec, ticket_publisher=self.publisher)
        caller = AutonomousTrack(f.conductor, two.window, (spec, two.tasks[1]))
        caller._window(create=True)
        checkpoint = f.memory._checkpoint

        def interrupt(head, state, tasks, **kwargs):
            for row in state["execution"]["ticket_effects"].values():
                item = state["progress_guard"]["requirements"][row["requirement"]]
                if row["status"] == "OBSERVED" and item["active"] is None:
                    raise OSError("before Guard settlement")
            return checkpoint(head, state, tasks, **kwargs)

        with patch.object(f.memory, "_checkpoint", side_effect=interrupt), self.assertRaisesRegex(OSError, "before Guard"):
            self.publish()
        (identifier, row), = self.effects().items()
        self.assertEqual(row["status"], "OBSERVED")
        owner = f.service.effect_path(identifier) / "owner.json"
        missing = owner.rename(f.base / "withheld")
        self.assertFalse(self.recover())
        self.assertEqual(f.conductor.journal.effect_prior(identifier, f.guard)["stop"], "UNKNOWN")
        self.assertEqual(next(c.status for c in f.readiness.observe().candidates if c.identity == other.identity), Status.READY)
        result = caller.run(authorized=True)
        self.assertEqual((result["status"], result["background_work"]), ("UNKNOWN", "UNKNOWN"))
        self.assertTrue(result["unconfirmed_contexts"])
        self.assertEqual(f.runtime.dispatch_count, 0)
        missing.rename(owner)
        self.assertTrue(self.recover())
        self.assert_observed(identifier, self.effects()[identifier])
        self.assertEqual(self.writes(), ["PATCH"])

    def test_adopted_observation_before_interrupted_new_generation(self):
        """An accepted historical row cannot block settlement of today's active permit."""
        f = self.f
        caller = AutonomousTrack(f.conductor, f.window, (replace(f.spec, ticket_publisher=self.publisher),))
        caller._window(create=True)
        original = self.preparer.archive.original(self.inputs.scope.original_reference)

        def ordered(field, before, earlier):
            self.track = f.readiness.observe()
            inputs = f.assess(original, self.track, f.spec.policy_factory().inspect_repository())
            for n in range(64):
                change = replace(self.inputs.proposal.changes[0], field=field, before=before, after=f"{before} clarified {n}")
                proposal = replace(inputs.proposal, changes=(change,))
                subject = preparation_subject(original, inputs.scope, proposal, inputs.review, self.track)
                review = replace(inputs.review, evidence=f.authority.grant(purpose="ticket/preparation", subject=subject))
                self.inputs = replace(inputs, proposal=proposal, review=review)
                identifier = digest({"bundle": digest(self.proposal()), "index": 0, "repository": f.config.identity})
                if (identifier < "8") == earlier:
                    return identifier
            self.fail("Did not construct requested M1 order")

        old = ordered("BODY", original.issue.body, True)
        self.assertEqual(self.publish(), "PREPARING")
        accepted = self.effects()[old]
        f.conductor.handoff(authorized=True)
        f.memory.claim("new-ticket-owner")
        caller.adopt_generation(authorized=True)
        self.assertTrue(self.recover())
        f.generation = f.memory.inspect()["state"]["generation"]
        new = ordered("TITLE", original.issue.title, False)
        link = os.link

        def interrupt(source, destination, **kwargs):
            if destination.name.startswith("effect-observation-"):
                raise OSError("new owner observation")
            return link(source, destination, **kwargs)

        with patch("os.link", side_effect=interrupt), self.assertRaisesRegex(OSError, "new owner observation"):
            self.publish()
        rows = self.effects()
        self.assertEqual(list(rows), [old, new])
        self.assertEqual(rows[new]["status"], "SUBMITTED")
        self.assertNotEqual(rows[new]["generation"], accepted["generation"])
        self.assertEqual(rows[new]["requirement"], accepted["requirement"])
        self.reopen()
        self.assertTrue(self.recover())
        self.assertEqual(self.effects()[old], accepted)
        self.assert_observed(new, self.effects()[new])
        self.assertEqual(self.writes(), ["PATCH", "PATCH"])
