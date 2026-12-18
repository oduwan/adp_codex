"""Literal disposable Git, synthetic GitHub responses, actual production kernel.

The oracle uses native ls-tree/fsck rather than the production closure parser.
No live repository, Codex Worker or pilot qualification is claimed.
"""
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch
import zlib

from adp.errors import ADPError
from adp.git import git
from adp.network_git import GitHubCAS, GitHubTarget
from adp.network_objects import closure
from adp.runtime_limits import Budget, BudgetRefusal
from network_fixtures import ObjectServer, git_bytes, gv
from network_reachability_fixtures import graph, snapshot


class ReachabilityTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="adp86-graph-")
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name)
        self.root, self.remote = self.base / "source", self.base / "remote"
        self.parent, self.tip = graph(self.root, self.remote)
        self.target = GitHubTarget("fixture", "R_fixture", 717, "owned-disposable", "fixture", "topic")
        self.server = ObjectServer(self.remote, self.target)
        self.client = GitHubCAS(self.target, self.server)

    def objects(self, **kwargs):
        with self.client.bounded():
            return closure(self.root, self.tip, self.client.known_commit, **kwargs)

    def original(self):
        return snapshot(self.root, self.tip)

    def changed_commit(self, raw):
        self.tip = git_bytes(self.root, "hash-object", "-w", "-t", "commit", "--stdin", raw=raw).decode().strip()

    def test_b_graph_13_6_7_uploads_exact_new_objects_before_atomic_cas(self):
        complete, known = self.original(), snapshot(self.root, self.parent)
        expected = complete.keys() - known.keys()
        self.assertEqual((len(complete), len(expected), len(complete.keys() & known.keys())), (13, 6, 7))
        # Independent literal ancestry oracle agrees about the exact new set.
        new = set(gv(self.root, "--no-replace-objects", "rev-list", "--objects", "--no-object-names", self.tip, "^" + self.parent).splitlines())
        self.assertEqual(new, expected)
        before = self.server.refs()
        with self.client.bounded() as budget:
            self.assertEqual(self.client.inspect_ref(writable=True), self.parent)
            objects = closure(self.root, self.tip, self.client.known_commit, check=budget.check)
            self.assertEqual({o.oid for o in objects}, expected)
            self.assertEqual([o.kind for o in objects].count("blob"), 2)
            self.assertEqual([o.kind for o in objects].count("tree"), 3)
            self.assertEqual(objects[-1].oid, self.tip)
            self.client.upload(objects)
            self.assertEqual(self.server.refs(), before)
            git_bytes(self.remote, "--no-replace-objects", "fsck", "--connectivity-only", "--no-reflogs", "--no-dangling", self.tip)
            for item in objects:
                self.assertEqual(git_bytes(self.root, "cat-file", item.kind, item.oid), git_bytes(self.remote, "cat-file", item.kind, item.oid))
            self.client.cas(self.parent, self.tip, "fixture-exact-cas")
        self.assertEqual(self.server.refs()[self.target.ref], self.tip)
        self.assertEqual([sha for kind, sha in self.server.mutations if kind != "ref"], [o.oid for o in objects])
        gets = [p for m, p, _ in self.server.calls if m == "GET" and "/git/" in p]
        self.assertEqual(gets, [self.target.api + "/git/commits/" + s for s in (self.tip, self.parent)])

    def test_unchanged_nested_and_aliased_subtrees_are_literal_shared_oids(self):
        root, remote = self.base / "shared-source", self.base / "shared-remote"
        parent, tip = graph(root, remote, "shared")
        server = ObjectServer(remote, self.target); client = GitHubCAS(self.target, server)
        self.assertEqual(gv(root, "rev-parse", tip + ":fixed"), gv(root, "rev-parse", tip + ":alias"))
        expected = snapshot(root, tip).keys() - snapshot(root, parent).keys()
        with client.bounded():
            objects = closure(root, tip, client.known_commit)
            self.assertEqual({o.oid for o in objects}, expected)
            self.assertEqual(len(objects), 6)
            client.upload(objects)
        self.assertEqual(len({sha for _, sha in server.mutations}), 6)

    def test_multiple_positive_parents_and_already_known_tip(self):
        tree = gv(self.root, "rev-parse", self.tip + "^{tree}")
        second = git_bytes(self.root, "commit-tree", tree, "-p", self.parent, "-m", "Other known boundary").decode().strip()
        gv(self.remote, "fetch", "--no-tags", "--no-write-fetch-head", "--no-auto-maintenance", str(self.root), second)
        self.tip = git_bytes(self.root, "commit-tree", tree, "-p", self.parent, "-p", second, "-m", "Merge exact known snapshots").decode().strip()
        objects = self.objects()
        self.assertEqual([(o.kind, o.oid) for o in objects], [("commit", self.tip)])
        self.assertEqual(objects[0].payload["parents"], [self.parent, second])
        self.client.upload(objects)
        before = list(self.server.mutations)
        self.assertEqual(self.objects(), ())
        self.assertEqual(self.server.mutations, before)
        gets = [p for m, p, _ in self.server.calls if m == "GET"]
        self.assertIn(self.target.api + "/git/commits/" + second, gets)

    def test_optional_proof_bounds_fall_back_to_complete_preflight(self):
        # Baseline has 13 missing objects plus one known commit boundary.
        # These lower limits allow all mandatory work but not the complete proof.
        full = self.original()
        mandatory_bytes = sum(len(git_bytes(self.root, "cat-file", kind, sha)) for sha, kind in full.items())
        for name, limit in (("MAX_OBJECTS", 14), ("MAX_COMMITS", 1), ("MAX_DEPTH", 4), ("MAX_TOTAL_BYTES", mandatory_bytes)):
            with self.subTest(bound=name), patch("adp.network_objects." + name, limit):
                self.assertEqual({o.oid for o in self.objects()}, set(full))
        self.assertEqual(self.server.mutations, [])

    def test_unsupported_known_snapshot_never_contributes_partial_presence(self):
        old = git_bytes(self.root, "cat-file", "commit", self.parent)
        unsupported = old.replace(b"\n\n", b"\ngpgsig synthetic-unsupported\n\n", 1)
        signed = git_bytes(self.root, "hash-object", "-w", "-t", "commit", "--stdin", raw=unsupported).decode().strip()
        gv(self.remote, "fetch", "--no-tags", "--no-write-fetch-head", "--no-auto-maintenance", str(self.root), signed)
        raw = git_bytes(self.root, "cat-file", "commit", self.tip).replace(self.parent.encode(), signed.encode())
        self.changed_commit(raw)
        self.assertEqual({o.oid for o in self.objects()}, set(self.original()))
        self.assertFalse(self.server.mutations)

    def test_shallow_falls_back_and_promisor_refuses_without_object_reads(self):
        (self.root / ".git/shallow").write_text(self.parent + "\n")
        self.assertEqual({o.oid for o in self.objects()}, set(self.original()))
        (self.root / ".git/shallow").unlink()
        for key in ("remote.fixture.promisor", "extensions.partialClone"):
            with self.subTest(key=key):
                gv(self.root, "config", key, "true")
                calls = []
                def reader(*args, **kwargs):
                    calls.append(args); return git(self.root, *args, **kwargs)
                with self.assertRaisesRegex(ADPError, "promisor object reads"):
                    self.objects(git_reader=reader)
                self.assertFalse(any("cat-file" in args for args in calls))
                gv(self.root, "config", "--unset", key)
        self.assertFalse(self.server.mutations)

    def test_missing_known_object_is_not_positive_local_reachability(self):
        # Remote still has the real parent and complete old tree; local evidence
        # is deliberately missing. No speculative absence/presence is inferred.
        path = self.root / ".git/objects" / self.parent[:2] / self.parent[2:]
        path.unlink()
        with self.assertRaises(ADPError):self.objects()
        self.assertFalse(self.server.mutations)

    def test_missing_old_blob_after_shared_entries_refuses_without_partial_omission(self):
        old = gv(self.root, "rev-parse", self.parent + ":work/deep/change")
        (self.root / ".git/objects" / old[:2] / old[2:]).unlink()
        with self.assertRaises(ADPError):self.objects()
        self.assertFalse(self.server.mutations)

    def test_corrupt_known_oid_and_conflicting_type_edge_refuse(self):
        path = self.root / ".git/objects" / self.parent[:2] / self.parent[2:]
        original = path.read_bytes()
        raw = git_bytes(self.root, "cat-file", "commit", self.tip)
        path.chmod(0o644)  # Git writes loose objects read-only, including this owned fixture.
        path.write_bytes(zlib.compress(b"commit " + str(len(raw)).encode() + b"\0" + raw))
        with self.assertRaisesRegex(ADPError, "object identity changed"):self.objects()
        path.write_bytes(original)
        blob = next(s for s, k in self.original().items() if k == "blob")
        malformed = b"100644 a\0" + bytes.fromhex(blob) + b"40000 z\0" + bytes.fromhex(blob)
        tree = git_bytes(self.root, "hash-object", "--literally", "-w", "-t", "tree", "--stdin", raw=malformed).decode().strip()
        raw = git_bytes(self.root, "cat-file", "commit", self.tip)
        raw = b"tree " + tree.encode() + raw[45:]
        self.changed_commit(raw)
        with self.assertRaisesRegex(ADPError, "conflicting object type"):self.objects()
        self.assertFalse(self.server.mutations)

    def test_replace_refs_and_grafts_cannot_prove_rewritten_reachability(self):
        gv(self.root, "replace", self.parent, self.tip)
        (self.root / ".git/info/grafts").write_text(self.parent + "\n")
        expected = self.original().keys() - snapshot(self.root, self.parent).keys()
        self.assertEqual({o.oid for o in self.objects()}, expected)
        self.assertEqual(len(expected), 6)

    def test_unknown_denied_ambiguous_wrong_sha_never_prove_remote_presence(self):
        for status, body in ((403, {}), (200, {"sha": "f" * 40}), (200, {}), (200, []), (200, {"sha": True})):
            with self.subTest(status=status, body=body):
                self.server.failure = (lambda *a: True, self.server.response(body, status))
                with self.assertRaises((ADPError, OSError)):self.objects()
        self.server.failure = (lambda *a: True, self.server.response({}, 404))
        objects = self.objects()
        self.assertTrue(set(self.original()) <= {o.oid for o in objects})
        self.assertIn(self.parent, {o.oid for o in objects})
        for value in (None, 1, "yes", {"sha": self.parent}):
            with self.subTest(value=value), self.assertRaisesRegex(ADPError, "positive commit observation"):
                closure(self.root, self.tip, lambda _: value)
        self.assertFalse(self.server.mutations)

    def test_optional_reader_budget_and_cancellation_failures_are_not_fallback(self):
        for failure in (OSError("synthetic read failure"), KeyboardInterrupt()):
            def reader(*args, **kwargs):
                if args[-1] == self.parent and "-s" in args:raise failure
                return git(self.root, *args, **kwargs)
            with self.subTest(failure=type(failure).__name__), self.assertRaises(type(failure)):
                self.objects(git_reader=reader)
        budget = Budget(time.monotonic() + 150)
        def reader(*args, **kwargs):
            result = git(self.root, *args, **kwargs)
            if args[-1] == self.parent and "-s" in args:budget.end = time.monotonic() - 1
            return result
        with self.assertRaises(BudgetRefusal) as caught:
            self.objects(git_reader=reader, check=budget.check)
        self.assertEqual(caught.exception.reason, "OPERATION_TIME_EXHAUSTED")
        self.assertFalse(self.server.mutations)

    def test_pruned_upload_still_rejects_wrong_acknowledgement(self):
        objects = self.objects()
        self.assertEqual(len(objects), 6)
        self.server.mismatch = True
        before = self.server.refs()
        with self.assertRaisesRegex(ADPError, "provider changed immutable object identity"):
            self.client.upload(objects)
        self.assertEqual(self.server.refs(), before)
        self.assertEqual(len(self.server.mutations), 1)


class ReachabilityAuthorityTests(unittest.TestCase):
    def prepared(self):
        import test_network_security
        helper = test_network_security.NetworkSecurityQualification(methodName="runTest")
        self.addCleanup(helper.doCleanups)
        return helper.prepared()

    def test_changed_permission_after_graph_presence_refuses_before_cas(self):
        f, ticket, provider, plan, auth = self.prepared()
        actual, reached = f.server.request, []
        before = f.server.refs()
        def request(method, path, body, **kwargs):
            result = actual(method, path, body, **kwargs)
            if method == "GET" and path.endswith("/git/commits/" + f.initial):
                reached.append("POSITIVE_PARENT")
                f.server.permission = "READ"
            return result
        f.server.request = request
        with self.assertRaisesRegex(ADPError, "authenticated write permission unavailable"):
            f.port.submit(f.action, provider, plan, auth, dispatch=ticket)
        self.assertEqual(reached, ["POSITIVE_PARENT"])
        # Existing signed path checks write permission before graph work and
        # again before CAS. Its synthetic server permits immutable object ACKs
        # during the intervening drift; those ACKs are not ref authority.
        self.assertEqual([kind for kind, _ in f.server.mutations], ["blobs", "trees", "commits"])
        self.assertEqual(f.server.refs(), before)
        self.assertNotIn(ticket, f.port._dispatches)
        self.assertFalse(any(path == "/graphql" and "mutation " in body["query"] for _, path, body in f.server.calls))
        with self.assertRaises(ADPError):f.port.prepare_dispatch(f.action_id, f.action)

    def test_changed_source_after_graph_presence_refuses_before_upload(self):
        f, ticket, provider, plan, auth = self.prepared()
        actual, reached = f.server.request, []
        def request(method, path, body, **kwargs):
            result = actual(method, path, body, **kwargs)
            if method == "GET" and path.endswith("/git/commits/" + f.initial):
                reached.append("POSITIVE_PARENT")
                gv(f.root, "update-ref", f.target.ref, f.initial, f.new)
            return result
        f.server.request = request
        with self.assertRaises(ADPError):f.port.submit(f.action, provider, plan, auth, dispatch=ticket)
        self.assertEqual(reached, ["POSITIVE_PARENT"])
        self.assertFalse(f.server.mutations)

    def test_wrong_repository_after_positive_presence_refuses_before_upload(self):
        f, ticket, provider, plan, auth = self.prepared()
        actual, reached = f.server.request, []
        def request(method, path, body, **kwargs):
            result = actual(method, path, body, **kwargs)
            if method == "GET" and path.endswith("/git/commits/" + f.initial):
                reached.append("POSITIVE_PARENT")
                f.server.wrong_identity = True
            return result
        f.server.request = request
        with self.assertRaises(ADPError):f.port.submit(f.action, provider, plan, auth, dispatch=ticket)
        self.assertEqual(reached, ["POSITIVE_PARENT"])
        self.assertFalse(f.server.mutations)

    def test_actual_lower_bound_uses_verified_closure_and_original_remaining_budget(self):
        import test_effect_accounting
        from adp.runtime_limits import current_budget
        helper = test_effect_accounting.EffectAccountingTests(methodName="runTest")
        self.addCleanup(helper.doCleanups)
        f, pub, http, proposal = helper.publication()
        actual, admitted = pub.admit_objects, []
        def consumed(objects, budget):
            self.assertIs(budget, current_budget())
            admitted.append(tuple((o.kind, o.oid) for o in objects))
            # Actual read requests simulate earlier work, never alter/renew the
            # fixed Budget or mock its negative-only admission predicate.
            while budget.maximum_calls - budget.calls > len(objects):
                self.assertTrue(pub.service.known_commit(f.personal.plan["checkout"]["head"]))
            return actual(objects, budget)
        with patch.object(pub, "admit_objects", side_effect=consumed), self.assertRaises(ADPError) as caught:
            helper.publish(pub, proposal)
        self.assertEqual(caught.exception.reason, "PUBLICATION_REQUEST_COUNT_INSUFFICIENT")
        self.assertEqual(len(admitted), 1)
        self.assertEqual([k for k, _ in admitted[0]], ["blob", "tree", "commit"])
        self.assertFalse(http.server.mutations)
        original = pub.record()
        self.assertEqual(helper.action(pub)["status"], "SUBMITTED")
        self.assertEqual(pub.guard._snapshot(f.c.task_id, original["requirement"])[2]["active"]["id"], original["reservation"]["permit"]["token"])
        self.assertEqual(pub.service.runtime_measurements[-1]["request_limit"], 128)
