"""Actual config/governance observations; synthetic stopped original Reviewer."""
from contextlib import contextmanager
from dataclasses import replace
import hashlib
import json
import unittest
from unittest.mock import patch

from adp.config import Config
from adp.errors import ADPError, ConfigurationError, GitError
from adp.execution_memory import invocation_lock
from adp.execution_ports import GitExecutionPort, index_digest
from adp.guard_types import data
from adp.personal_runner import LocalPolicyAdapter
from adp.policy import PolicyProvider
from adp.policy_adapters import GitPolicyAdapter
from adp.policy_types import Document, Effect, Operation, Request, Rules, SourceKind
import adp.personal_enrollment as enrollment
import adp.personal_runner as runner
from test_config import run, snapshot


class LocalPolicyDocumentTests(unittest.TestCase):
    @contextmanager
    def subject(self, *, fresh=False, native=False):
        # Keep imported TestCase classes out of module-level discovery.
        from test_personal_execution import PersonalExecutionTests
        fixture = PersonalExecutionTests(methodName="runTest")
        fixture.setUp()
        try:
            for name in ("AGENTS.md", "CONTRIBUTING.md", "nested/AGENTS.md"):
                path = fixture.a / name
                path.parent.mkdir(exist_ok=True)
                path.write_text("Original fixture governance for " + name + "\n", encoding="utf-8")
            run(fixture.a, "add", ".")
            run(fixture.a, "commit", "-m", "Fixture committed governance")
            if not fresh:
                run(fixture.a, "checkout", "-b", "work/issue-1")
            fixture.enroll()
            if native:
                # Synthetic verdict/stop bytes, parsed by the actual observer;
                # no genuine Codex process is launched (same #79 fixture form).
                from adp.codex_runtime import CodexExecRuntime
                from adp.discovery_schema import digest
                from adp.personal_storage import create_private
                from adp.schema import encode
                from adp.storage import atomic
                fixture.runtime.observe = CodexExecRuntime.observe.__get__(fixture.runtime, CodexExecRuntime)
                dispatch = fixture.dispatch
                def stopped(request):
                    observed = dispatch(request)
                    create_private(fixture.runtime.directory)
                    fixture.runtime._save(request.id, {"host": fixture.runtime.host, "request_digest": digest(request),
                        "status": "COMPLETED", "pid": 987654321, "start_time": None, "context": observed.context_id,
                        "result": data(observed.result), "elapsed": 1, "samples": 1, "payload_bytes": 100, "stopped": True})
                    atomic(fixture.runtime.directory / (request.id + ".stop.json"), encode({"request_digest": digest(request),
                        "pid": 987654321, "status": "EXITED", "stopped": True, "cli_exit": 0}, 2048))
                    return fixture.runtime.observe(request.id)
                fixture.runtime.dispatch.side_effect = stopped
            fixture.c.initialize_run()
            with invocation_lock(fixture.c.memory.control, memory=fixture.c.memory):
                worker = fixture.c.workers.execute("original", fixture.c.context("original"), fixture.a)
                row = fixture.c.record()
                row.update(original_review=worker["request"]["id"], phase="FEATURE" if fresh else "DEVELOP")
                fixture.c.save(row)
                fixture.c.fresh()
                yield fixture, None if native else fixture.c.reserve("feature" if fresh else "local-policy-documents")
        finally:
            fixture.doCleanups()

    def operation(self, fixture, permit):
        provider, plan = fixture.c.provider(fixture.a, permit, Request(Operation.STAGE, paths=("product",)))
        self.assertEqual(plan.policy_effect, Effect.ALLOW)
        authorization = fixture.c.authority.authorize(plan)
        action = {"operation": plan.request.operation, "revision": plan.task.revision,
            "source_ref": plan.task.source_ref, "target": plan.target_ref,
            "expected_target": plan.expected_target, "payload": data(plan.payload),
            "status": "PREPARED", "observation": None}
        return GitExecutionPort(provider.adapter.config), action, provider, plan, authorization

    def test_native_worker_entry_reuses_actual_operands_and_keeps_independent_late_decision(self):
        with self.subject(native=True) as (fixture, permit):
            actual, counts = fixture.c.authorize_worker, []
            decide = PolicyProvider.decide
            decisions = []
            def decision(provider, plan, authorization):
                result = decide(provider, plan, authorization)
                decisions.append(result); return result
            def boundary(row):
                with patch.object(Config, "discover", wraps=Config.discover) as config, \
                        patch.object(runner, "governance", wraps=runner.governance) as governance, \
                        patch.object(PolicyProvider, "decide", decision):
                    result = actual(row)
                counts.append((config.call_count, governance.call_count)); return result
            with patch.object(fixture.c, "authorize_worker", boundary):
                developed = fixture.c.workers.execute("develop", fixture.c.context("develop"), fixture.a)
            self.assertEqual(counts, [(2, 2)])  # One entry + one real late decision.
            self.assertEqual([d.effect for d in decisions], [Effect.ALLOW])
            self.assertEqual(developed["phase"], "ACCOUNTED")
            self.assertEqual(len(fixture.requests), 2)
            self.assertNotEqual(developed["observation"]["context_id"],
                fixture.c.worker(fixture.c.record()["original_review"])["observation"]["context_id"])

    def test_native_worker_entry_refuses_intervening_governance_and_changed_stop_without_dispatch(self):
        for kind in ("governance", "stop"):
            with self.subTest(kind=kind), self.subject(native=True) as (fixture, permit):
                from adp.personal_storage import read_private
                from adp.schema import encode
                from adp.storage import atomic
                actual, actual_fence = fixture.c.authorize_worker, fixture.c.workers.fence
                reached, baseline = [], []
                def fence():
                    if kind == "stop":
                        path = fixture.runtime.directory / (fixture.c.record()["original_review"] + ".stop.json")
                        row = read_private(path); row["stopped"] = False; atomic(path, encode(row))
                    result = actual_fence()
                    if kind == "governance":
                        (fixture.a / "AGENTS.md").write_text("Changed during the actual native boundary\n")
                        run(fixture.a, "add", "AGENTS.md"); run(fixture.a, "commit", "-m", "Controlled native boundary change")
                    return result
                def boundary(row):
                    baseline.append(fixture.c.memory.observation())
                    message = "Repository changed during policy inspection" if kind == "governance" else "Stopped runtime evidence changed"
                    with patch.object(fixture.c.workers, "fence", fence), \
                            patch.object(fixture.c.authority, "_proof", wraps=fixture.c.authority._proof) as proof, \
                            patch.object(fixture.c.guard, "begin", wraps=fixture.c.guard.begin) as begin, \
                            self.assertRaisesRegex(ADPError, message):
                        actual(row)
                    proof.assert_not_called(); begin.assert_not_called(); reached.append(True)
                    raise ADPError("Controlled refusal retained")
                with patch.object(fixture.c, "authorize_worker", boundary), self.assertRaisesRegex(ADPError, "Controlled refusal retained"):
                    fixture.c.workers.execute("develop", fixture.c.context("develop"), fixture.a)
                self.assertEqual(reached, [True])
                self.assertEqual(len(fixture.requests), 1)  # Original only; no Developer dispatch.
                self.assertEqual(fixture.c.memory.observation(), baseline[0])

    def test_factory_reads_config_and_all_three_governance_blobs_once(self):
        with self.subject() as (fixture, permit):
            actual_governance, actual_git = runner.governance, enrollment.git
            actual_inspect = LocalPolicyAdapter.inspect
            inventories, reads, observations = [], [], []

            def governance(root, **kwargs):
                result = actual_governance(root, **kwargs)
                inventories.append((kwargs, result))
                return result

            def git(root, *args, **kwargs):
                result = actual_git(root, *args, **kwargs)
                reads.append((args, result))
                return result

            def inspect(adapter):
                result = actual_inspect(adapter)
                observations.append(result)
                return result

            with patch.object(Config, "discover", wraps=Config.discover) as discover, \
                    patch.object(runner, "governance", governance), \
                    patch.object(enrollment, "git", git), \
                    patch.object(LocalPolicyAdapter, "inspect", inspect):
                provider, plan = fixture.c.provider(fixture.a, permit,
                    Request(Operation.STAGE, paths=("product",)))
            self.assertEqual(discover.call_count, 1)
            self.assertEqual(len(observations), 1)
            self.assertEqual(len(inventories), 1)
            observed = observations[0]
            options, documents = inventories[0]
            self.assertEqual(options, {"_revision": observed.revision, "_regular_modes": ("100644",)})
            self.assertEqual(documents, fixture.personal.intent["governance"])
            self.assertEqual(len(documents), 3)
            self.assertEqual(sum(args[0] == "ls-tree" for args, _ in reads), 1)
            blobs = [(args[2], raw) for args, raw in reads if args[:2] == ("cat-file", "blob")]
            self.assertEqual(len(blobs), 3)
            self.assertEqual(dict(blobs), {row["object"]: row["content"].encode("utf-8") for row in documents})
            expected = tuple(sorted((Document(row["path"], SourceKind.GOVERNANCE,
                hashlib.sha256(row["content"].encode("utf-8")).hexdigest()) for row in documents),
                key=lambda document: document.reference))
            self.assertEqual(observed.documents, expected)
            self.assertEqual(len(provider.sources), 4)
            self.assertEqual(plan.policy_effect, Effect.ALLOW)
            authorization = fixture.c.authority.authorize(plan)
            self.assertEqual(provider.decide(plan, authorization).effect, Effect.ALLOW)
            self.assertEqual(len(fixture.requests), 1)

    def late_refusal(self, mutate, exception, message, *, config_failure=False):
        with self.subject() as (fixture, permit):
            port, action, provider, plan, authorization = self.operation(fixture, permit)
            mutate(fixture)
            completed = (run(fixture.a, "rev-parse", "HEAD"), index_digest(fixture.a))
            private = snapshot(fixture.personal.state)
            canonical = run(fixture.c.memory.path, "rev-parse", "HEAD")
            actual_decide, actual_governance = PolicyProvider.decide, runner.governance
            entries = []

            def decide(actual_provider, actual_plan, actual_authorization):
                entries.append("public-decide")
                return actual_decide(actual_provider, actual_plan, actual_authorization)

            def governance(*args, **kwargs):
                entries.append("actual-governance")
                return actual_governance(*args, **kwargs)

            with patch.object(Config, "discover", wraps=Config.discover) as discover, \
                    patch.object(PolicyProvider, "decide", decide), \
                    patch.object(runner, "governance", governance), \
                    patch.object(port, "_git", wraps=port._git) as native, \
                    self.assertRaisesRegex(exception, message):
                port.submit(action, provider, plan, authorization)
            self.assertEqual(discover.call_count, 1)
            self.assertEqual(entries, ["public-decide"] if config_failure else
                ["public-decide", "actual-governance"])
            native.assert_not_called()  # Refusal precedes every native effect call.
            self.assertEqual((run(fixture.a, "rev-parse", "HEAD"), index_digest(fixture.a)), completed)
            self.assertEqual(run(fixture.c.memory.path, "rev-parse", "HEAD"), canonical)
            self.assertEqual(snapshot(fixture.personal.state), private)
            self.assertEqual(len(fixture.requests), 1)

    def test_late_port_revalidates_actual_fetch_and_push_configuration(self):
        def redirect(fixture):
            run(fixture.a, "config", "remote.forge.pushurl", "https://github.com/foreign/redirect.git")
            self.assertNotEqual(run(fixture.a, "remote", "get-url", "forge"),
                run(fixture.a, "remote", "get-url", "--push", "forge"))
        self.late_refusal(redirect, ConfigurationError, "one identical fetch/push endpoint", config_failure=True)

    def test_late_port_checks_complete_governance_inventory_and_exact_content(self):
        for kind in ("new-workflow", "deleted", "changed"):
            with self.subTest(kind=kind):
                def mutate(fixture):
                    if kind == "new-workflow":
                        path = fixture.a / ".github/workflows/new.yml"
                        path.parent.mkdir(parents=True, exist_ok=True)
                        path.write_text("name: Newly introduced policy\n", encoding="utf-8")
                    elif kind == "deleted":
                        (fixture.a / "nested/AGENTS.md").unlink()
                    else:
                        (fixture.a / "AGENTS.md").write_text("Changed committed interpretation\n", encoding="utf-8")
                    run(fixture.a, "add", "--all")
                    run(fixture.a, "commit", "-m", "Changed governance after exact plan")
                # This exact parser refusal occurs before any stale-HEAD plan comparison.
                self.late_refusal(mutate, ADPError, "Project governance changed")

    def test_late_port_refuses_executable_and_symlink_governance_modes(self):
        for kind in ("executable", "symlink"):
            with self.subTest(kind=kind):
                def mutate(fixture):
                    path = fixture.a / "AGENTS.md"
                    if kind == "executable":
                        path.chmod(0o755)
                    else:
                        path.unlink()
                        path.symlink_to("product")
                    run(fixture.a, "add", "AGENTS.md")
                    if kind == "executable":
                        run(fixture.a, "update-index", "--chmod=+x", "AGENTS.md")
                    run(fixture.a, "commit", "-m", "Changed committed governance mode")
                    self.assertTrue(run(fixture.a, "ls-tree", "HEAD", "AGENTS.md").startswith(
                        "100755" if kind == "executable" else "120000"))
                self.late_refusal(mutate, ADPError, "Governance must be a committed regular file")

    def test_late_port_preserves_blob_size_and_utf8_refusals(self):
        for kind, exception, message in (("oversized", GitError, "output exceeds the permitted size"),
                ("malformed", UnicodeDecodeError, "utf-8")):
            with self.subTest(kind=kind):
                def mutate(fixture):
                    (fixture.a / "AGENTS.md").write_bytes(b"x" * 65537 if kind == "oversized" else b"\xff")
                    run(fixture.a, "add", "AGENTS.md")
                    run(fixture.a, "commit", "-m", "Unsupported governance bytes")
                self.late_refusal(mutate, exception, message)

    def test_generic_and_unbound_local_document_parsing_keep_original_sources(self):
        from test_config import GitFixture
        fixture = GitFixture(methodName="runTest")
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        contents = {"AGENTS.md": b"Generic governance\n", "accepted-contract.md": b"Exact accepted contract\n",
            "profile.json": json.dumps({"schema_version": 1, "rules": {"checks": ["unit"]}}).encode(),
            "nested/AGENTS.md": b"Unselected by the generic adapter\n"}
        for name, content in contents.items():
            path = fixture.a / name
            path.parent.mkdir(exist_ok=True)
            path.write_bytes(content)
        run(fixture.a, "add", ".")
        run(fixture.a, "commit", "-m", "Generic selected policy sources")
        config = Config.discover(fixture.a, remote="upstream")
        injected = Document("fixture:external", SourceKind.UNTRUSTED, hashlib.sha256(b"external").hexdigest())
        selected = {"governance": ("AGENTS.md",), "profiles": ("profile.json",),
            "contracts": ("accepted-contract.md",), "injected": (injected,)}
        before = snapshot(fixture.base)
        observed = GitPolicyAdapter(config, **selected).inspect()
        local = LocalPolicyAdapter(config, **selected).inspect()
        self.assertEqual(observed.documents, local.documents)
        self.assertEqual({document.reference for document in observed.documents},
            {"AGENTS.md", "profile.json", "accepted-contract.md", "fixture:external"})
        self.assertEqual(next(document.profile for document in observed.documents
            if document.kind == SourceKind.PROFILE), Rules(checks=("unit",)))
        for document in observed.documents:
            if document.reference in contents:
                self.assertEqual(document.digest, hashlib.sha256(contents[document.reference]).hexdigest())
        self.assertTrue(observed.remote_refs_known)
        self.assertFalse(local.remote_refs_known)
        with self.assertRaisesRegex(ADPError, "Missing explicitly selected profile/contract"):
            GitPolicyAdapter(config, contracts=("missing-contract.md",)).inspect()
        self.assertEqual(snapshot(fixture.base), before)

    def test_entry_operands_preserve_configuration_identity_and_late_source_check(self):
        from adp.enrollment import local_checkout
        with self.subject() as (fixture, permit):
            actual = Config.discover(fixture.a, remote="forge")
            header = local_checkout(fixture.a, "forge", _config=actual)
            selected = replace(actual, identity=fixture.personal.repository_id)
            adapter = LocalPolicyAdapter(selected, governance=tuple(d["path"] for d in fixture.personal.intent["governance"]),
                fingerprint_worktree=True, _governance_digest=fixture.personal.plan["governance_digest"])
            self.assertEqual(adapter.inspect_entry(selected, header), adapter.inspect())
            run(fixture.a, "remote", "set-url", "forge", "https://github.com/owner/repository.git.git")
            actual = Config.discover(fixture.a, remote="forge")
            header = local_checkout(fixture.a, "forge", _config=actual)
            self.assertTrue(header["repository"].endswith(".git"))
            selected = replace(actual, identity=fixture.personal.repository_id)
            adapter.config = selected
            self.assertEqual(adapter.inspect_entry(selected, header), adapter.inspect())
            # Default/file identity must be validated before the personal override.
            (fixture.a / ".adp.json").write_text(json.dumps({"schema_version": 1, "repository_id": "x" * 257}))
            before = snapshot(fixture.personal.state)
            with patch.object(fixture.c.authority, "source", wraps=fixture.c.authority.source) as source, \
                    patch.object(fixture.c.authority, "authorize", wraps=fixture.c.authority.authorize) as auth, \
                    self.assertRaisesRegex(ConfigurationError, "compact opaque identifier"):
                fixture.c._local_entry(fixture.a)
            source.assert_not_called(); auth.assert_not_called()
            self.assertEqual(snapshot(fixture.personal.state), before)

    def test_entry_refuses_dirty_feature_and_changed_governance_before_issuing_authority(self):
        with self.subject(fresh=True) as (fixture, permit):
            (fixture.a / "product").write_text("Unexpected early feature edit\n")
            before = fixture.c.memory.observation(), snapshot(fixture.personal.state)
            with patch.object(fixture.c.authority, "_proof", wraps=fixture.c.authority._proof) as proof, \
                    patch.object(GitExecutionPort, "submit", wraps=GitExecutionPort.submit) as submit, \
                    patch.object(fixture.c.guard, "begin", wraps=fixture.c.guard.begin) as begin, \
                    self.assertRaisesRegex(ADPError, "Original checkout changed before scope admission or feature preparation"):
                fixture.c.prepare_feature()
            proof.assert_not_called(); submit.assert_not_called(); begin.assert_not_called()
            self.assertEqual((fixture.c.memory.observation(), snapshot(fixture.personal.state)), before)
            self.assertFalse(fixture.personal.feature.exists())
            self.assertEqual(len(fixture.requests), 1)
        with self.subject() as (fixture, permit):
            (fixture.a / "product").write_text("Admitted candidate\n")
            original = runner.local_checkout
            changed = []
            def checkout(*args, **kwargs):
                result = original(*args, **kwargs)
                (fixture.a / "AGENTS.md").write_text("Governance committed after the observed header\n")
                run(fixture.a, "add", "AGENTS.md")
                run(fixture.a, "commit", "-m", "Controlled intervening governance change")
                changed.append(True)
                return result
            before = fixture.c.memory.observation(), snapshot(fixture.personal.state)
            with patch.object(runner, "local_checkout", checkout), \
                    patch.object(fixture.c.authority, "_proof", wraps=fixture.c.authority._proof) as proof, \
                    patch.object(GitExecutionPort, "submit", wraps=GitExecutionPort.submit) as submit, \
                    patch.object(fixture.c.guard, "begin", wraps=fixture.c.guard.begin) as begin, \
                    self.assertRaisesRegex(ADPError, "Repository changed during policy inspection"):
                fixture.c.effect("changed-entry", fixture.a, permit, Request(Operation.STAGE, paths=("product",)))
            self.assertEqual(changed, [True])
            proof.assert_not_called(); submit.assert_not_called(); begin.assert_not_called()
            self.assertEqual((fixture.c.memory.observation(), snapshot(fixture.personal.state)), before)
            self.assertEqual(len(fixture.requests), 1)
