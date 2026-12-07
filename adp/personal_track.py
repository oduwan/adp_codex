"""Explicit finite personal track composition, never a second task database.

The index contains immutable original/evidence links. Dispositions are derived
from actual M4 observations and canonical per-Issue M1/M2/effect histories.
"""
from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from urllib.parse import quote

from .personal_read_frame import qualified as historical_operation
from .discovery import complete_snapshot
from .discovery_schema import digest, typed
from .discovery_types import Issue, Snapshot
from .execution_memory import invocation_lock
from .execution_types import RuntimeObservation, RuntimeStatus, WorkerRequest
from .git import git, value
from .guard_types import Outcome, Permit, data
from .personal_enrollment import PersonalChoices, apply_personal, plan_personal, selection
from .personal_storage import (LIMIT, PersonalBlocked, approval, create_private, load_state,
    read_private)
from .policy_schema import fingerprint, sha
from .schema import encode, fields, key, require
from .storage import atomic, locked
from .ticket_preparation import TicketArchive
from .personal_history_track import with_reads
from .runtime_limits import network_operation, read_operation

LINK = "track-link.json"


def immutable(path, body):
    create_private(path.parent)
    if path.exists():
        require(read_private(path) == body, "Immutable track evidence conflicts")
    else:
        atomic(path, encode(body, LIMIT), replace=False)


def content(path, body):
    reference = digest(body)
    immutable(path / (reference + ".json"), body)
    return reference


def same_observation(a, b, selected=None, *, work_policy=None):
    """Compare relevant work/source facts, retaining raw views as provenance."""
    from .discovery import relevant_context
    identities = (selected,) if selected is not None else tuple(sorted({i.identity for i in a.issues} | {i.identity for i in b.issues}))
    return all(relevant_context((a,), identity, work_policy=work_policy) == relevant_context((b,), identity, work_policy=work_policy) for identity in identities)


class PersonalTrack:
    def __init__(self, coordinator):
        self.c, self.personal = coordinator, coordinator.personal
        self.link = read_private(self.personal.state / LINK)
        fields(self.link, "schema_version root index identity directory setup snapshot parent" +
               (" episode original_link" if coordinator.episode else ""))
        fingerprint(self.link["index"]); fingerprint(self.link["snapshot"])
        require(type(self.link["schema_version"]) is int and self.link["schema_version"] == (2 if coordinator.episode else 1)
                and self.link["directory"] == str(self.personal.directory)
                and self.link["setup"] == self.personal.intent["approval"]
                and self.link["identity"] == self.personal.intent["original"]["identity"], "Track link identity differs")
        self.root = Path(self.link["root"])
        self.index = read_private(self.root / "index.json")
        fields(self.index, "schema_version repository first originals")
        require(self.index["schema_version"] == 1 and type(self.index["schema_version"]) is int
                and digest(self.index) == self.link["index"]
                and self.index["repository"] == self.personal.plan["repository"]
                and type(self.index["originals"]) is list and 1 <= len(self.index["originals"]) <= 8,
                "Original finite track identity changed")
        first = load_state(Path(self.index["first"]))
        require(self.root == first.state / "track" and first.plan["repository"] == self.index["repository"],
                "Track evidence root differs from the original enrollment")
        require((self.root / "archive").is_dir(), "Retain the original archive; observation cannot recreate missing evidence")
        self.archive = TicketArchive(self.root / "archive", protected_roots=(self.personal.feature,
            Path(self.personal.plan["checkout"]["path"]), self.c.memory.store, self.c.memory.control, self.c.memory.inbox, Path(__file__).resolve().parents[1]))
        originals = [self.archive.original(r) for r in self.index["originals"]]
        require(len({o.issue.identity for o in originals}) == len(originals)
                and all(o.repository.id == self.personal.repository_id for o in originals)
                and any(data(o.issue.identity) == self.link["identity"] for o in originals), "Ambiguous track originals")
        self.originals = {o.issue.identity: o for o in originals}
        registration = read_private(self.root / "registration.json")
        fields(registration, "view approval")
        view = registration["view"]
        fields(view, "schema_version repository setup numbers snapshot checkpoint")
        binding = {**view, "snapshot": data(replace(typed(Snapshot, view["snapshot"]), observed_at=0))}
        require(type(view["schema_version"]) is int and view["schema_version"] == 1
                and registration["approval"] == "personal-track:" + digest(binding)
                and view["repository"] == self.index["repository"]
                and view["setup"] == first.intent["approval"]
                and sorted(view["numbers"]) == sorted(o.issue.number for o in originals)
                and read_private(first.state / LINK)["snapshot"] == digest(view["snapshot"]),
                "Retain the exact original track selection/approval evidence")
        # The registration index remains the first identity witness. A later
        # admitted version is already named by the existing prepared packet.
        # Bind that pointer to its original independent Worker material; owning
        # consumers still verify actual stop, M1/M2, source and current policy.
        for identity in self.originals:
            pointer = read_private(self.root / "links" / (digest(identity) + ".json"), optional=True)
            if pointer is None:
                continue
            personal = self.personal if pointer["directory"] == str(self.personal.directory) else load_state(Path(pointer["directory"]))
            require(pointer["identity"] == data(identity) == personal.intent["original"]["identity"]
                    and pointer["setup"] == personal.intent["approval"], "Admitted version belongs to another execution")
            prepared = read_private(personal.state / "prepared-track.json", optional=True)
            if prepared is None:
                continue
            fields(prepared, "schema_version packet worker bundle")
            fingerprint(prepared["worker"]); fingerprint(prepared["bundle"])
            packet = self.archive.packet(prepared["packet"])
            witness = self.archive.original(packet.original_reference)
            worker = read_private(personal.state / "workers" / (prepared["worker"] + ".json"))
            context = worker["context"]
            require(prepared["schema_version"] == 1 and worker["purpose"] == "original" and worker["phase"] == "ACCOUNTED"
                    and worker["request"]["id"] == prepared["worker"] and packet.identity == witness.issue.identity == identity
                    and context["original"] == data(witness.issue)
                    and worker["observation"]["stopped"] is True
                    and worker["observation"]["result"]["outcome"] == "PASS"
                    and worker["observation"]["result"]["approved"] is True
                    and worker["observation"]["result"]["criteria"] == ["original"]
                    and worker["observation"]["request_digest"] == digest(worker["request"])
                    and prepared["bundle"] == digest(context["track_preparation"])
                    and context["track_preparation"]["scope"]["original_reference"] == packet.original_reference
                    and [o for o in context["track_preparation"]["originals"] if o["issue"]["identity"] == data(identity)] == [data(witness)]
                    and packet.allowed_paths == tuple(personal.admission_plan["paths"])
                    and packet.checks == tuple(personal.admission_plan["required_check_names"]),
                    "Prepared task version is not its original independent judgment")
            self.originals[identity] = witness

    @staticmethod
    @read_operation("track.registration", transport=lambda c, numbers: c.transport)
    def registration(c, numbers):
        require(type(numbers) is tuple and 1 <= len(numbers) <= 8 and len(set(numbers)) == len(numbers)
                and all(type(n) is int and n > 0 for n in numbers), "Select a finite original Issue inventory")
        c.live()
        require(c.record() is None, "Select the track before the first scope context; never adopt/reset executed work")
        require(c.personal.plan["checkout"]["ref"] == "refs/heads/" + c.personal.plan["repository"]["default_branch"]
                and c.personal.plan["feature"]["prepare"], "Track mode requires a clean default-branch source and isolated features")
        observation = c.fresh()
        PersonalTrack.native_base(c)
        snapshot = observation.snapshot
        require(complete_snapshot(snapshot), "Complete native discovery required")
        originals = [i for i in snapshot.issues if i.number in numbers]
        require(len(originals) == len(numbers) and c.personal.plan["issue"] in numbers
                and all(i.state == "open" for i in originals), "Observed open original Issues required")
        view = {"schema_version": 1, "repository": c.personal.plan["repository"], "setup": c.personal.intent["approval"],
            "numbers": sorted(numbers), "snapshot": data(snapshot), "checkpoint": c.memory.observation()["checkpoint"]}
        binding = {**view, "snapshot": data(replace(snapshot, observed_at=0))}
        return view, "personal-track:" + digest(binding)

    @staticmethod
    def native_base(c):
        """Observe the actual default ref before a new original admission."""
        from .discovery_github import GitHubDiscoveryAdapter
        from .policy_schema import sha
        p = c.personal.plan
        parser = GitHubDiscoveryAdapter(p["repository"]["name"], c.transport, max_requests=1)
        parser._halt, parser._requests = False, 0
        response = parser._get("/repos/" + p["repository"]["name"] + "/branches/" + quote(p["repository"]["default_branch"], safe=""))
        row = response.body
        require(response.status == 200 and not parser._halt and type(row) is dict
                and row.get("name") == p["repository"]["default_branch"] and type(row.get("commit")) is dict,
                "UNKNOWN: native default source identity unavailable")
        sha(row["commit"].get("sha"))
        require(row["commit"]["sha"] == p["checkout"]["head"], "Current native base differs from original admission source")
        return row["commit"]["sha"]

    @classmethod
    @read_operation("track.register", transport=lambda cls, c, numbers, **k: c.transport)
    def register(cls, c, numbers, *, reviewed, authorized):
        require(authorized is True, "Separately approve original-track evidence writes")
        with invocation_lock(c.memory.control, memory=c.memory):
            path = c.personal.state / LINK
            if path.exists():
                track = cls(c)
                require(sorted(o.issue.number for o in track.originals.values()) == sorted(numbers), "Original track cannot be replaced")
                return track
            require(not c.episode, "Accounting episode must retain its original track attachment")
            view, token = cls.registration(c, numbers)
            require(token == reviewed, "Track original observation changed; review again")
            root = c.personal.state / "track"
            create_private(root)
            retained = read_private(root / "registration.json", optional=True)
            if retained is not None:
                expected = {**retained["view"], "snapshot": data(replace(typed(Snapshot, retained["view"]["snapshot"]), observed_at=0))}
                current = {**view, "snapshot": data(replace(typed(Snapshot, view["snapshot"]), observed_at=0))}
                require(retained["approval"] == reviewed and expected == current, "Original track registration changed")
                view = retained["view"]
            else:
                immutable(root / "registration.json", {"view": view, "approval": reviewed})
            archive = TicketArchive(root / "archive", protected_roots=(c.personal.feature,
                Path(c.personal.plan["checkout"]["path"]), c.memory.store, c.memory.control, c.memory.inbox, Path(__file__).resolve().parents[1]))
            snapshot = typed(Snapshot, view["snapshot"])
            references = [archive.frozen_reference(i.identity) or archive.freeze(snapshot, i.identity)
                for i in sorted(snapshot.issues, key=lambda i: i.number) if i.number in numbers]
            index = {"schema_version": 1, "repository": view["repository"], "first": str(c.personal.directory), "originals": references}
            immutable(root / "index.json", index)
            from .personal_track_preparation import unsigned_policy
            _, source, claims = unsigned_policy(c)
            immutable(root / "admissions" / (digest(c.personal.intent["original"]["identity"]) + ".json"),
                {"policy_snapshot": data(source), "policy_sources": [data(claim) for claim in claims], "completions": []})
            snapshot_reference = content(root / "observations", data(snapshot))
            link = {"schema_version": 1, "root": str(root), "index": digest(index),
                "identity": c.personal.intent["original"]["identity"], "directory": str(c.personal.directory),
                "setup": c.personal.intent["approval"], "snapshot": snapshot_reference, "parent": None}
            immutable(root / "links" / (digest(link["identity"]) + ".json"), link)
            immutable(path, link)
            c.track = cls(c)
            return c.track

    def links(self):
        paths = sorted((self.root / "links").glob("*.json"))
        require(1 <= len(paths) <= len(self.originals), "Track links exceed original finite inventory")
        rows = [read_private(p) for p in paths]
        effective_rows = []
        for p, row in zip(paths, rows):
            personal = load_state(Path(row["directory"]))
            require(p.stem == digest(row["identity"]) and row["index"] == self.link["index"]
                    and read_private(personal.state / LINK) == row and row["setup"] == personal.intent["approval"]
                    and row["identity"] == personal.intent["original"]["identity"], "Retain exact original enrollment links")
            from .personal_episode import effective
            current = effective(personal)
            effective_rows.append(read_private(current.state / LINK))
        require(len({digest(r["identity"]) for r in rows}) == len(rows), "Duplicate original task link")
        return effective_rows

    def admission_path(self):
        return (self.personal.state / "episode-admission.json" if self.c.episode else
                self.root / "admissions" / (digest(self.link["identity"]) + ".json"))

    def admission(self):
        return read_private(self.admission_path())

    def completion_path(self, identity):
        require(identity in self.originals, "Completion outside original track")
        return self.root / "accepted" / (digest(identity) + ".json")

    def seed(self):
        snapshot = typed(Snapshot, read_private(self.root / "observations" / (self.link["snapshot"] + ".json")))
        require(digest(snapshot) == self.link["snapshot"] and complete_snapshot(snapshot), "Original admission snapshot unavailable")
        return snapshot

    def original_issue(self, identity, observed):
        from .discovery_schema import contract_changes
        require(identity in self.originals and observed.identity == identity, "Wrong witnessed Issue identity")
        expected = self.c.contract_issue() if data(identity) == self.link["identity"] else self.originals[identity].issue
        policy = dict(self.personal.plan["contract_policy"])
        pointer = read_private(self.root / "links" / (digest(identity) + ".json"), optional=True)
        if pointer is not None and pointer["directory"] != str(self.personal.directory):
            prior = load_state(Path(pointer["directory"])).admission_plan.get("contract_policy", {})
            policy = {"governing_labels": sorted(set(policy["governing_labels"]) | set(prior.get("governing_labels", ()))),
                "governing_assignees": policy["governing_assignees"] or prior.get("governing_assignees", False)}
        changes = contract_changes(expected, observed, **policy)
        if changes:
            raise PersonalBlocked("WORK_CONTRACT_CHANGED", "Changed fields: " + ", ".join(changes) + ". Retain historical results; reassess this current task version before dependent work.")
        return True

    def require_attachment(self):
        shared = read_private(self.root / "links" / (digest(self.link["identity"]) + ".json"), optional=True)
        admission = read_private(self.admission_path(), optional=True)
        require((shared == self.link if not self.c.episode else digest(shared) == self.link["original_link"]
                 and self.link["episode"] == self.personal.descriptor["episode"]
                 and admission == self.personal.descriptor["base"]["admission"])
                and admission is not None,
                "Complete the original next intent/track attachment before any execution")
        fields(admission, "policy_snapshot policy_sources completions")
        self.seed()  # Existence alone is not a qualified immutable snapshot.

    @with_reads
    def current(self):
        p = self.personal.plan
        observation, owner = selection(Path(p["checkout"]["path"]), p["checkout"]["remote"], self.personal.repository_id, self.c.transport)
        require(owner == p["owner"] and observation.repository == self.index["repository"]
                and complete_snapshot(observation.snapshot, ()), "Current repository, ownership or native inventory is unknown")
        return observation

    @with_reads
    def accepted(self, identity, *, transport=None, runtime=None, _history_capture=None, _capture=None, _qualified=None):
        """Read historical facts without reviving an expired execution grant."""
        if transport is None:
            from .personal_history_track import READ_TRANSPORT, NativeReadOnly
            selected = READ_TRANSPORT.get()
            if selected is not None:
                transport = NativeReadOnly(selected)
        if _qualified is not None:
            # Only an owning operation passes its fully authenticated historical
            # operands. Current Memory and the mutable exact PR remain fresh.
            memory, subject, product, receipt, previous = _qualified
            require(receipt["identity"] == data(identity) and receipt["original"] == data(self.originals[identity]),
                    "Qualified prerequisite identity changed")
            item = product.forge.pull({k: receipt["pull"][k] for k in ("id", "number", "repository_id", "url")},
                revision=receipt["source"], source_ref=receipt["merge_payload"]["head_ref"],
                base_ref=receipt["merge_payload"]["base_ref"], expected_base=previous["base"]["sha"])
            require(item is not None and item["merged"] is True and item["state"] == "closed"
                    and item.get("node_id") == receipt["pull"]["node_id"]
                    and item.get("merge_commit_sha") == receipt["merge"]
                    and item.get("merged_by", {}).get("id") == receipt["actor"]
                    and all(item.get(k) == previous.get(k) for k in ("title", "body")),
                    "Current exact accepted prerequisite PR changed")
            require(memory.inspect() == subject, "Accepted prerequisite canonical state changed")
            return receipt
        path = self.completion_path(identity)
        if not path.exists():
            return None
        receipt = read_private(path)
        fields(receipt, "schema_version identity directory setup checkpoint accepted_at original packet source tree merge actor pull merge_payload workers run product ci files acceptance" +
               (" lineage origin" if receipt["schema_version"] == 2 else ""))
        for field in ("checkpoint", "source", "tree", "merge"):
            sha(receipt[field])
        for field in ("run", "product"):
            fingerprint(receipt[field])
        personal = load_state(Path(receipt["directory"]))
        if personal.intent["kind"] == "PERSONAL" and personal.grant is not None:
            from dataclasses import replace
            state_at_acceptance, _ = personal.memory()._read_ref(receipt["checkpoint"])
            personal = replace(personal, grant=state_at_acceptance["execution"].get("personal_grant"))
        window = personal.plan["window"]
        maximum = sum(window[name] for name in ("scope_reviewers", "developers", "candidate_reviewers", "code_reviewers"))
        require(type(receipt["workers"]) is dict and 1 <= len(receipt["workers"]) <= maximum
                and (personal.intent["kind"] != "ACCOUNTING_EPISODE" or len(receipt["workers"]) <= 7),
                "Bounded original worker inventory required")
        for identifier, hashed in receipt["workers"].items():
            fingerprint(identifier); fingerprint(hashed)
        episode = personal.intent["kind"] == "ACCOUNTING_EPISODE"
        require(receipt["schema_version"] == (2 if episode else 1) and receipt["identity"] == data(identity)
                and receipt["setup"] == personal.intent["approval"] and receipt["original"] == data(self.originals[identity])
                and personal.plan["window"]["issued_at"] <= receipt["accepted_at"] < personal.plan["window"]["expires_at"]
                and receipt["acceptance"] == "OPERATOR_CONFIRMED_CURRENT_PROJECT_ACCEPTANCE",
                "Accepted original/window/project acceptance evidence differs")
        memory = personal.memory()
        now = memory.inspect()
        require(now["health"] == "SYNCED", "Historical M1 state is not synchronized")
        if any(action["operation"] == "REPORT" for action in now["state"]["execution"]["actions"].values()):
            require((personal.state / "report.json").exists(), "Retain the private receipt for the known canonical report effect")
        git(memory.store, "merge-base", "--is-ancestor", receipt["checkpoint"], now["checkpoint"])
        state, tasks = memory._read_ref(receipt["checkpoint"])
        task_id = personal.task_id if episode else "personal:" + digest({"repository": personal.repository_id, "issue": personal.plan["issue_id"]})
        task = tasks[key(task_id)]
        require(state["generation"] == now["state"]["generation"] and task["source_revision"] == receipt["source"]
                and task == now["tasks"][key(task_id)]
                and now["state"]["owner"] in (None, state["owner"])
                and now["state"]["progress_guard"]["task_epochs"][key(task_id)] == state["progress_guard"]["task_epochs"][key(task_id)]
                and all(a["status"] == "accepted" for a in task["assignments"].values()),
                "Historical source, generation or assignments changed/incomplete")
        from .personal_episode import settled_guards
        if not settled_guards(personal, state):
            raise PersonalBlocked("PERSONAL_HISTORY_GUARD_UNSETTLED", "Historical M2 is not settled.", subreason="UNSETTLED_GUARD")
        for relative, hashed in receipt["files"].items():
            require(relative.startswith(("evidence/", "product-checks/")) and ".." not in Path(relative).parts
                    and digest(read_private(personal.state / relative)) == hashed, "Historical private check/policy proof missing")
        run = read_private(personal.state / "run.json")
        product_record = read_private(personal.state / "product.json")
        own_report = None
        if digest(run) != receipt["run"]:
            # A REPORT is a new, independently authorized action after accepted
            # completion. Only its actual live submitted reservation may overlay
            # coordination; no source/worker/check/product change is ignored.
            report = getattr(self.c, "product", None)
            coordination = run.get("coordination")
            require(personal.directory == self.personal.directory and report is not None
                    and callable(getattr(report, "report_record", None)) and coordination is not None,
                    "Accepted run changed outside the exact REPORT reservation")
            report.service._check_stop()  # Pre-effect observation has no own POST marker.
            intent = report.report_record(_observed=now)
            require(intent is not None and intent["view"]["operation"] == "REPORT"
                    and coordination["label"] == "personal-report:" + intent["action"]
                    and coordination["permit"] == intent["reservation"]
                    and coordination["requirement"] == intent["requirement"]
                    and (report._preparing_authorized(_observed=now) if not episode and intent["action"] not in now["state"]["execution"]["actions"]
                         else report._submitted_authorized(_observed=now)) is True, "Unqualified REPORT reservation overlay")
            own_report = (intent["requirement"], typed(Permit, intent["reservation"]).token)
            run = {**run, "coordination": None}
        if not settled_guards(personal, now["state"], _active=own_report):
            raise PersonalBlocked("PERSONAL_HISTORY_GUARD_UNSETTLED", "Current predecessor accounting is not settled.", subreason="UNSETTLED_GUARD")
        from .personal_ci import github_ci_required, not_requested
        ci = (product_record["gates"][-1] if github_ci_required(personal.plan) else {
            **not_requested(personal.plan, receipt["source"], selection=personal.ci_selection if not episode else None), "pull": product_record["pull"],
            "native_policy": next(i for i in product_record["intents"] if i["view"]["operation"] == "PR")["view"]["facts"]["policy"]["digest"]})
        require(digest(run) == receipt["run"] and digest(product_record) == receipt["product"]
                and ci == receipt["ci"], "Accepted product/source ledger changed")
        from .codex_runtime import CodexExecRuntime
        actual_runtime = runtime or CodexExecRuntime(personal.state / "runtime")
        require(type(actual_runtime) is CodexExecRuntime, "Historical genuine runtime evidence required")
        contexts = set()
        from .personal_workers import ROLES, PersonalWorkers
        from .execution_schema import worker_result
        workers = [read_private(personal.state / "workers" / (identifier + ".json")) for identifier in receipt["workers"]]
        require({path.stem for path in (personal.state / "workers").glob("*.json")} == set(receipt["workers"]),
                "Historical worker inventory changed")
        for worker in workers:
            request = typed(WorkerRequest, worker["request"])
            require(digest(worker) == receipt["workers"][request.id] and request.role == ROLES[worker["purpose"]][0],
                    "Historical role/request record differs")
            actual = actual_runtime.observe(request.id)
            assignment = task["assignments"].get(worker["assignment"]["assignment_id"])
            require(type(actual) is RuntimeObservation and data(actual) == worker["observation"]
                    and actual.status == RuntimeStatus.COMPLETED and actual.stopped is True
                    and actual.request_digest == digest(request) and actual.context_id is not None
                    and actual.context_id not in contexts and worker["phase"] == "ACCOUNTED"
                    and request.generation == state["generation"] and request.task_id == task_id
                    and assignment is not None and assignment["worker"] == "worker:" + request.id
                    and assignment["generation"] == request.generation and assignment["source_revision"] == request.revision
                    and assignment["result"] == PersonalWorkers.result(worker),
                    "Historical stopped independent worker/M1 evidence differs")
            worker_result(actual.result)
            require(worker["purpose"] != "develop" or actual.result.approved is False, "Developer cannot self-approve")
            contexts.add(actual.context_id)
        for purpose, field in (("original", "original_review"), ("code", "code_review"), ("product", "review")):
            identifier = product_record[field] if purpose == "product" else run[field]
            worker = next((w for w in workers if w["request"]["id"] == identifier), None)
            require(worker is not None and worker["purpose"] == purpose
                    and worker["observation"]["result"]["approved"] is True
                    and worker["observation"]["result"]["outcome"] == "PASS"
                    and worker["observation"]["result"]["criteria"] == [purpose]
                    and (purpose == "original" or worker["request"]["revision"] == receipt["source"]),
                    "Actual independent exact-source acceptance is missing")
        packet = self.archive.packet(receipt["packet"])
        require(packet.identity == identity and packet.original_issue_revision == self.originals[identity].issue.revision
                and packet.original_reference == self.archive.reference(self.originals[identity])
                and packet.allowed_paths == tuple(personal.plan["paths"])
                and packet.checks == tuple(personal.admission_plan["required_check_names"] if not episode else personal.plan["required_check_names"]), "Accepted immutable packet differs")
        gate = receipt["ci"]
        fresh_at_acceptance = ((not github_ci_required(personal.plan) and gate == ci)
            or (gate["status"] in ("PASS", "NOT_REQUIRED") and 0 <= receipt["accepted_at"] - gate["observed_at"] <= 300))
        if gate["status"] == "PASS":
            require(gate["qualified"] is True and gate["gate"]["request"]["revision"] == receipt["source"]
                    and gate["gate"]["request"]["repository_id"] == personal.repository_id,
                    "Accepted CI is not genuine exact-source evidence")
        elif github_ci_required(personal.plan):
            require(gate["verified_absence"] is True and gate["revision"] == receipt["source"], "No-check status is not PASS/absence proof")
        from .personal_product import PersonalProduct
        from .personal_product_review import ProductCoordinator
        coordinator = ProductCoordinator(personal, None, None, runtime=actual_runtime, clock=self.c.clock)
        if episode:
            relation, old_contexts = personal.active(memory=memory, _capture=_history_capture)
            require(receipt["lineage"] == {k: v for k, v in relation.items() if k != "usage"}
                    and receipt["origin"] == coordinator.source_origin(historical=True) and not contexts & old_contexts,
                    "Qualified terminal lineage, retained source or independent successor evidence differs")
        product = PersonalProduct(coordinator, transport=transport)
        if not fresh_at_acceptance:
            require(not episode, "Actual project evidence was missing/stale at acceptance")
            # The checkpoint was already authenticated as the exact accepted
            # ancestor above. Its completed MERGE is evidence, not current time
            # authority, including after REPORT or owner release for NEXT.
            historical = {"health": "SYNCED", "state": state, "tasks": tasks}
            intent, at = product.settled_merge(_observed=historical)
            require(product.merge_ci(intent, at, _observed=historical) == gate,
                    "Actual CI at the completed MERGE differs")
        require(product.port._value("rev-parse", "HEAD") == receipt["source"]
                and product.port._value("rev-parse", "HEAD^{tree}") == receipt["tree"]
                and not product.port._value("status", "--porcelain", "--untracked-files=all"),
                "Historical accepted local source/ref is no longer exact and clean")
        with product.service.bounded():
            observed = product.forge.observe(digest(receipt), "MERGE", receipt["merge_payload"], attempted=True)
            item = product.pull(allow_merged=True)
            require(observed.status == "PRESENT" and observed.revision == receipt["merge"]
                    and item.get("merged_by", {}).get("id") == receipt["actor"], "Current exact merged result/actor changed")
        if _capture is not None:
            require(memory.inspect() == now, "Accepted prerequisite changed during qualification")
            _capture[identity] = (memory, now, product, receipt, item)
        return receipt

    @with_reads
    def prerequisites(self, observation, *, transport=None, runtimes=None):
        require(complete_snapshot(observation.snapshot, (self.c.contract_issue().identity,)), "Required native task/dependency coverage is unknown")
        issues = {i.identity: i for i in observation.snapshot.issues}
        selected = typed(Issue, self.personal.intent["original"])
        self.original_issue(selected.identity, issues[selected.identity])
        from .discovery import DependencyPlanner
        planned = DependencyPlanner(clock=self.c.clock).plan((observation.snapshot,))
        cyclic = {identity for component in planned.cycles for identity in component}
        native = {candidate.identity: candidate.prerequisites for candidate in planned.candidates}
        pending, done = [selected.identity], set()
        while pending:
            identity = pending.pop()
            if identity in done:
                continue
            require(identity in self.originals and identity in issues and identity not in cyclic,
                    "A native prerequisite is missing or cyclic")
            require(complete_snapshot(observation.snapshot, (identity,)), "Required prerequisite observation is incomplete")
            self.original_issue(identity, issues[identity])
            for edge in issues[identity].relations:
                if edge.kind != "BLOCKED_BY" or edge.confidence != "NATIVE":
                    continue
                matches = [i for i in issues if i.repository_id == identity.repository_id
                    and i.issue_id == edge.target.issue_id and issues[i].number == edge.target.number
                    and edge.target.repository == observation.repository["name"]]
                require(len(matches) == 1 and matches[0] != selected.identity and matches[0] in native[identity],
                        "Missing/ambiguous/cyclic native prerequisite")
                dependency = matches[0]
                require(self.accepted(dependency, transport=transport,
                    runtime=(runtimes or {}).get(dependency)) is not None, "Native prerequisite lacks actual accepted completion")
                pending.append(dependency)
            done.add(identity)
        return tuple(sorted(done - {selected.identity}))

    def publication_prerequisites(self, *, _capture=None):
        """Select operands from admitted work; reobserve them before dispatch.

        The retained graph is not current authority. The selected contract and
        actual version witnesses define the required read set. Independent
        native reads and accepted-receipt checks still reject relevant drift.
        """
        from .discovery import DependencyPlanner
        from .discovery_types import Identity
        snapshot = self.seed()
        selected = typed(Identity, self.link["identity"])
        witnesses = {identity: original.issue for identity, original in self.originals.items()}
        witnesses[selected] = self.c.contract_issue()
        snapshot = replace(snapshot, issues=tuple(witnesses.get(issue.identity, issue) for issue in snapshot.issues))
        # Historical graph parsing only: use its actual recorded observation
        # time. No candidate status/READY is consumed here; raw current native
        # originals and accepted prerequisite receipts are qualified below.
        planned = DependencyPlanner(clock=lambda: snapshot.observed_at).plan((snapshot,))
        native = {candidate.identity: candidate.prerequisites for candidate in planned.candidates}
        issues = {issue.identity: issue for issue in snapshot.issues}
        cyclic = {identity for component in planned.cycles for identity in component}
        pending, done = [selected], set()
        while pending:
            identity = pending.pop()
            if identity in done:
                continue
            if identity in cyclic:
                raise PersonalBlocked("NATIVE_DEPENDENCY_CYCLE", "Resolve the actual prerequisite cycle before dispatch; no edge was dropped.")
            if identity not in self.originals or identity not in issues or identity not in native:
                raise PersonalBlocked("REQUIRED_DEPENDENCY_WITNESS_UNAVAILABLE", "Observe and assess the required prerequisite witness before dispatch.")
            explicit = {(r.target.repository.lower(), r.target.number, r.target.issue_id) for r in issues[identity].relations
                        if r.kind == "BLOCKED_BY" and r.confidence == "NATIVE"}
            if len(explicit) != len(native[identity]):
                raise PersonalBlocked("REQUIRED_DEPENDENCY_WITNESS_UNAVAILABLE", "An actual native prerequisite is missing or identity-conflicting; observe it before dispatch.")
            if identity != selected:
                require(self.accepted(identity, **({"_capture": _capture} if _capture is not None else {})) is not None,
                        "Publication requires actual current accepted prerequisite evidence")
            pending.extend(native[identity])
            done.add(identity)
        return tuple(sorted(done - {selected}))

    @network_operation("track.completion_preview", service=lambda self, product, **k: product.service)
    @historical_operation
    def completion_preview(self, product):
        from .personal_episode import settled_guards
        c = product.c
        capture = {} if c.episode else None
        # Completion has no publication consent to revive. Qualify the owned
        # checkout and selected native closure, not all future work again.
        product.publication.checkout()
        product.local(_history_capture=capture)
        product.original()
        require(read_private(self.personal.state / "prepared-track.json", optional=True) is not None,
                "Accepted TicketPreparer packet is required")
        result = product.status()
        require(result["status"] in ("MERGED_DELEGATED_VERIFIED", "MERGED_EXTERNALLY_VERIFIED"),
                "Waiting/manual/unqualified merge cannot complete a dependency")
        latest = product.completion_ci()
        current = c.memory.observation()
        require(c.record()["coordination"] is None and all(w["phase"] == "ACCOUNTED" for w in c.workers.records())
                and all(a["status"] == "OBSERVED" for a in current["state"]["execution"]["actions"].values())
                and settled_guards(self.personal, current["state"])
                and not product.service.unconfirmed_contexts(), "Reconcile all original M1/M2/process/effect evidence")
        item = product.pull(allow_merged=True)
        view = {"repository": self.index["repository"], "identity": self.link["identity"],
            "source": c.revision(), "tree": product.port._value("rev-parse", "HEAD^{tree}"),
            "merge": result["revision"], "actor": item["merged_by"]["id"], "pull": result["pull"],
            "original": digest(self.originals[typed(Issue, self.personal.intent["original"]).identity]),
            "checkpoint": current["checkpoint"], "ci": product.validation_binding(_latest=latest), "review": product.record()["review"],
            "expires_at": self.personal.plan["window"]["expires_at"]}
        if capture is not None:
            from .personal_history import _reader_binding
            from .personal_episode import same_observation as same_subject
            same_subject(capture["subject"], current)
            view.update(_reader_binding(capture))
        return {"status": "COMPLETION_PROPOSED", "result": view,
            "approval": ("personal-completion2:" if c.episode else "personal-completion:") + digest(view)}

    def accept_completion(self, product, **choices):
        """Actual separate acceptance; optional export follows mandatory success."""
        from .discovery_types import Identity
        existed = self.completion_path(typed(Identity, self.link["identity"])).exists()
        result = self.complete(product, **choices)
        report = {"status": "ACCEPTED_COMPLETION", "result": {"identity": result["identity"], "source": result["source"],
            "merge": result["merge"], "actor": "github-user:" + str(result["actor"]), "evidence": digest(result)}}
        if not existed:
            from .backup import personal as export
            backup = export(self.c, "TICKET_COMPLETE")
            if backup is not None:
                report["result"]["backup"] = backup
        return report

    @network_operation("track.complete", service=lambda self, product, **k: product.service)
    @historical_operation
    def complete(self, product, *, reviewed, authorized, confirm_acceptance, _lease=None):
        require(authorized is True and confirm_acceptance is True, "Separately confirm this original's actual project acceptance")
        identity = typed(Issue, self.personal.intent["original"]).identity
        with invocation_lock(self.c.memory.control, lease=_lease, memory=self.c.memory):
            path = self.completion_path(identity)
            if path.exists():
                return self.accepted(identity, transport=product.transport, runtime=product.c.runtime)
            proposal = self.completion_preview(product)
            require(proposal["approval"] == reviewed, "Exact completion evidence changed")
            view, row = proposal["result"], product.record()
            subject = self.c.memory.observation()
            require(subject["checkpoint"] == view["checkpoint"], "Completion checkpoint advanced")
            intent = next((i for i in reversed(row["intents"]) if i["view"]["operation"] == "MERGE"), None)
            source = intent or next(i for i in row["intents"] if i["view"]["operation"] == "PR")
            v = source["view"]
            from .personal_read_frame import current_source
            # Compare the freshly approved completion source, including after
            # correction/manual merge; retained PR consent is not reauthorized.
            source_operand = {"view": {"revision": view["source"], "source_tree": view["tree"],
                "source_ref": "refs/heads/" + self.personal.plan["feature"]["branch"],
                "administration": digest(self.c.record()["feature_administration"])},
                "binding": product.transport.credential_binding}
            payload = {"pull": {k: row["pull"][k] for k in ("id", "number", "repository_id", "url")},
                "revision": view["source"], "head_ref": product.target.ref, "base_ref": v["facts"]["base_ref"],
                "expected_base": v["facts"]["base_sha"], "source_tree": view["tree"],
                "method": v["method"] if intent else "merge", "envelope": "HEAD_ATOMIC_BASE_OBSERVED"}
            files = {}
            for directory in ("evidence", "product-checks"):
                for file in (self.personal.state / directory).glob("*.json"):
                    files[directory + "/" + file.name] = digest(read_private(file))
            receipt = {"schema_version": 1, "identity": data(identity), "directory": str(self.personal.directory),
                "setup": self.personal.intent["approval"], "checkpoint": view["checkpoint"], "accepted_at": None,
                "original": data(self.originals[identity]), "packet": read_private(self.personal.state / "prepared-track.json")["packet"],
                "source": view["source"], "tree": view["tree"], "merge": view["merge"], "actor": view["actor"], "pull": row["pull"],
                "merge_payload": payload, "workers": {w["request"]["id"]: digest(w) for w in self.c.workers.records()},
                "run": digest(self.c.record()), "product": digest(row), "ci": product.completion_ci(),
                "files": files, "acceptance": "OPERATOR_CONFIRMED_CURRENT_PROJECT_ACCEPTANCE"}
            if self.c.episode:
                from .accounting_policy import entry
                receipt.update(schema_version=2, lineage={k: v for k, v in entry(subject["state"]).items() if k != "usage"},
                               origin=self.c.source_origin())
            from .personal_episode import same_observation as same_subject
            with locked(self.c.memory.control):
                current_source(product, source_operand, product=True)  # One acceptance handoff, inside the canonical lock.
                if self.c.episode:
                    self.c.episode_fence()
                same_subject(subject, self.c.memory.observation())
                accepted_at = self.c.clock()
                require(self.personal.plan["window"]["issued_at"] <= accepted_at < view["expires_at"],
                        "Completion consent expired before recording acceptance")
                receipt["accepted_at"] = accepted_at
                immutable(path, receipt)
            return self.accepted(identity, transport=product.transport, runtime=product.c.runtime)

    @read_operation("track.status", transport=lambda self, **k: k.get("transport") or self.c.transport)
    @with_reads
    @historical_operation
    def status(self, *, transport=None, runtimes=None, _history_capture=None):
        from .personal_episode import settled_guards
        from .discovery import DependencyPlanner, review_subject
        from .discovery_types import Identity, ReadinessReview, Status
        from .guard_types import Attestation
        observation = self.current()
        snapshot, completed, receipts = observation.snapshot, {}, {}
        current_issues = {i.identity: i for i in snapshot.issues}
        historical, inapplicable = {}, {}
        links = self.links()
        active = []
        for link in links:
            identity = typed(Identity, link["identity"])
            qualified = {}
            accepted = self.accepted(identity, transport=transport, runtime=(runtimes or {}).get(identity),
                _capture=qualified,
                **({"_history_capture": _history_capture} if _history_capture is not None
                   and link["identity"] == self.link["identity"] else {}))
            personal = load_state(Path(link["directory"]))
            state = qualified[identity][1] if accepted is not None else personal.memory().inspect()
            require(state["health"] == "SYNCED", "Track M1 history is not synchronized")
            if list(personal.memory().control.glob("network-stop-*.json")):
                raise PersonalBlocked("TRACK_NETWORK_BOUNDARY_UNRESOLVED", "", status="UNKNOWN", subreason="NETWORK_BOUNDARY_UNRESOLVED")
            if not all(a["status"] == "OBSERVED" for a in state["state"]["execution"]["actions"].values()):
                raise PersonalBlocked("TRACK_EFFECT_UNSETTLED", "", status="PENDING", subreason="UNSETTLED_EFFECT")
            if not settled_guards(personal, state["state"]):
                from .personal_storage import guard_observation
                task_id = personal.task_id if personal.intent["kind"] == "ACCOUNTING_EPISODE" else "personal:" + digest({"repository": personal.repository_id, "issue": personal.plan["issue_id"]})
                dispositions = {guard_observation(g, self.c.clock())["disposition"] for g in state["state"]["progress_guard"]["requirements"].values() if key(task_id) in g["tasks"]}
                detail = next((d for d in ("STOP_UNSAFE", "OPERATOR_DECISION_REQUIRED", "EXPIRED_RESERVATION", "FORENSIC_REQUIRED",
                    "ACTIVE_CAMPAIGN", "ACTIVE_RESERVATION") if d in dispositions), "UNSETTLED_GUARD")
                raise PersonalBlocked("TRACK_GUARD_UNSETTLED", "", status="PENDING" if detail in ("ACTIVE_RESERVATION", "ACTIVE_CAMPAIGN") else "BLOCKED", subreason=detail)
            if accepted is not None:
                historical[identity] = accepted
                if identity not in current_issues or not complete_snapshot(snapshot, (identity,)):
                    inapplicable[identity] = "REQUIRED_CURRENT_TASK_OBSERVATION_UNAVAILABLE"
                else:
                    try:
                        self.original_issue(identity, current_issues[identity])
                    except PersonalBlocked as error:
                        if error.reason != "WORK_CONTRACT_CHANGED":
                            raise
                        inapplicable[identity] = error.reason
                    else:
                        completed[identity] = accepted
            else:
                active.append(identity)
        require(len(active) <= 1, "Only one uncompleted original/window may be active")
        reviews = []
        for identity, accepted in sorted(completed.items()):
            original = self.originals[identity]
            review = ReadinessReview(identity, "Complete the unchanged original " + original.issue.url,
                ("original-ticket:" + original.issue.revision,), (accepted["packet"],),
                specification="KNOWN", policy="KNOWN", completed=True,
                observed_at=snapshot.observed_at, expires_at=snapshot.observed_at + 300)
            subject = review_subject((snapshot,), review)
            evidence = Attestation("personal:historical-disposition", "personal-completion:" + digest(accepted), subject)
            receipts[subject] = evidence
            reviews.append(replace(review, evidence=evidence))
        # A still-current prepared original may be READY observationally. This
        # rebinds only the time of identical GET content, retains its old expiry
        # and checks the actual live independent receipt; it grants no execution.
        for identity in active:
            link = next(r for r in links if r["identity"] == data(identity))
            personal = load_state(Path(link["directory"]))
            prepared = read_private(personal.state / "prepared-track.json", optional=True)
            if prepared is None:
                continue
            from .personal_runner import PersonalCoordinator
            current = PersonalCoordinator(personal, self.c.transport, self.c.ci_transport,
                runtime=(runtimes or {}).get(identity), clock=self.c.clock)
            if same_observation(current.track.seed(), snapshot):
                worker = current.original_approval()
                packet = self.archive.packet(prepared["packet"])
                require(prepared["worker"] == worker["request"]["id"] and packet.identity == identity,
                        "Actual current prepared scope provenance differs")
                review = ReadinessReview(identity, packet.goal,
                    tuple(clause.text for clause in packet.clauses if clause.kind == "ACCEPTANCE"),
                    ("personal:prepared-policy:" + packet.policy_digest,), specification="KNOWN", policy="KNOWN",
                    observed_at=snapshot.observed_at, expires_at=personal.plan["window"]["expires_at"])
                subject = review_subject((snapshot,), review)
                evidence = Attestation("worker:" + worker["request"]["id"], "personal-prepared:" + digest(prepared), subject)
                receipts[subject] = evidence
                reviews.append(replace(review, evidence=evidence))

        class HistoricalAuthority:
            def verify(self, evidence, *, purpose, subject):
                return purpose == "discovery/readiness" and receipts.get(subject) == evidence

        planned = DependencyPlanner(authority=HistoricalAuthority(), clock=self.c.clock).plan((snapshot,), reviews=tuple(reviews))
        by_identity = {candidate.identity: candidate for candidate in planned.candidates}
        eligible, rows = [], []
        for identity, original in sorted(self.originals.items(), key=lambda row: row[1].issue.number):
            candidate = by_identity.get(identity)
            if candidate is None:
                rows.append({"issue": original.issue.number, "identity": data(identity), "status": "UNKNOWN",
                    "m4_status": "UNKNOWN", "native_blockers": [], "completion": "HISTORICAL" if identity in historical else "NOT_ACCEPTED",
                    "applicability": "REQUIRED_CURRENT_TASK_OBSERVATION_UNAVAILABLE"})
                continue
            blockers = [self.originals[dependency].issue.number if dependency in self.originals else "UNKNOWN"
                for dependency in candidate.prerequisites if by_identity[dependency].status != Status.DONE]
            status = str(candidate.status)
            if identity in inapplicable:
                status = "NEEDS_CONTRACT_REASSESSMENT" if inapplicable[identity] == "WORK_CONTRACT_CHANGED" else "UNKNOWN"
            if identity not in completed and blockers:
                # Display native blocking alongside, not instead of, actual M4
                # semantic readiness. No unreviewed task is called READY.
                status = "BLOCKED_DEPENDENCY"
            if (not active and not planned.cycles and identity not in completed and identity not in {typed(Identity, r["identity"]) for r in links} and not blockers
                    and candidate.status == Status.NEEDS_SPEC and candidate.issue.state == "open"):
                eligible.append(identity)
            rows.append({"issue": original.issue.number, "identity": data(identity), "status": status,
                "m4_status": str(candidate.status), "native_blockers": blockers,
                "completion": "VERIFIED_HISTORICAL_ACCEPTANCE_CURRENT_MERGE" if identity in historical else "NOT_ACCEPTED",
                "applicability": inapplicable.get(identity, "CURRENT" if identity in completed else "NOT_ASSESSED")})
        next_identity = eligible[0] if len(eligible) == 1 else None
        return {"status": "COMPLETE" if len(completed) == len(self.originals) else "ACTIVE_ORIGINAL" if active
                else "NEXT_SCOPE_REQUIRED" if next_identity else "NEEDS_CONTRACT_REASSESSMENT" if inapplicable else "BLOCKED", "issues": rows,
            "next_issue": self.originals[next_identity].issue.number if next_identity else None,
            "next_admission": "NOT_AUTHORIZED", "native_observed_at": snapshot.observed_at,
            "genuine_runtime_qualification": "NOTRUN"}, observation, completed

    def next_binding(self, capture, view=None):
        if not self.c.episode:
            return {}
        from .personal_history import _reader_binding
        require(capture is not None and "historical_basis" in capture, "Accepted accounting predecessor proof required")
        binding = _reader_binding(capture)
        if view is not None:
            require(view["schema_version"] == 2 and all(view.get(k) == v for k, v in binding.items()),
                    "Legacy or changed NEXT reader; observe only")
        return binding

    def next_record(self):
        row = read_private(self.personal.state / "next-intent.json", optional=True)
        if row is not None:
            fields(row, "view approval setup")
            view = row["view"]
            fields(view, "schema_version index parent parent_checkpoint parent_generation completions plan snapshot original governance" +
                   (" historical_basis" if view["schema_version"] == 2 else ""))
            snapshot = typed(Snapshot, view["snapshot"])
            binding = {**view, "snapshot": data(replace(snapshot, observed_at=0))}
            require(type(view["schema_version"]) is int and view["schema_version"] == (2 if self.c.episode else 1)
                    and row["approval"] == ("personal-next2:" if view["schema_version"] == 2 else "personal-next:") + digest(binding) and row["setup"] == approval(view["plan"])
                    and view["index"] == self.link["index"] and view["parent"] == self.link["identity"]
                    and complete_snapshot(snapshot), "Original next-intent schema/consent/observation changed")
            sha(view["parent_checkpoint"])
        return row

    def successor(self, view):
        """Inspect setup AND attachment, not merely personal.json presence."""
        plan = view["plan"]
        directory = Path(plan["effects"]["directory"])
        if not (directory / "personal.json").exists():
            return None, False
        child = load_state(directory)
        require((child.admission_plan if child.intent["kind"] == "PERSONAL" else child.plan) == plan
                and child.intent["approval"] == approval(plan), "Next enrollment differs from durable intent")
        expected = {"schema_version": 1, "root": str(self.root), "index": self.link["index"],
            "identity": view["original"]["identity"], "directory": str(directory), "setup": approval(plan),
            "snapshot": digest(view["snapshot"]), "parent": self.link["identity"]}
        local = read_private(child.state / LINK, optional=True)
        shared = read_private(self.root / "links" / (digest(expected["identity"]) + ".json"), optional=True)
        admission = read_private(self.root / "admissions" / (digest(expected["identity"]) + ".json"), optional=True)
        require(local in (None, expected) and shared in (None, expected), "Conflicting successor attachment; no adoption")
        attached = (local == shared == expected and admission is not None
            and (self.root / "observations" / (expected["snapshot"] + ".json")).exists())
        if not attached:
            require(not (child.state / "run.json").exists(), "Execution before full attachment requires explicit reconciliation")
        if child.intent["phase"] == "ENROLLED" and attached:
            state = child.memory().inspect()
            require(state["health"] == "SYNCED" and state["local_owner"] and state["state"]["generation"] == 1,
                    "Reconcile the original successor M1 owner/state; do not reenroll")
            from .personal_runner import PersonalCoordinator
            inspector = PersonalCoordinator(child, self.c.transport, self.c.ci_transport, clock=self.c.clock)
            inspector.track.require_attachment()
            return child, True
        return child, False

    @network_operation("track.next_preview", service=lambda self, product, choices, **k: product.service)
    @with_reads
    @historical_operation
    def next_preview(self, product, choices, *, approved=None, _observation=None):
        from .git import SHA
        require(type(choices) is PersonalChoices, "Typed explicit next choices required")
        from .personal_ci import github_ci_required
        require(choices.github_ci is None or type(choices.github_ci) is bool, "Select a boolean successor CI policy")
        if choices.github_ci is None:
            choices = replace(choices, github_ci=github_ci_required(self.personal.plan))
        retained = self.next_record()
        if retained is not None:
            plan = retained["view"]["plan"]
            require(retained["setup"] == approval(plan) and retained["view"]["index"] == self.link["index"]
                    and choices.issue == plan["issue"] and choices.directory == Path(plan["effects"]["directory"])
                    and tuple(plan["paths"]) == choices.paths and choices.branch in (None, plan["feature"]["branch"])
                    and choices.workspace in (None, Path(plan["feature"]["workspace"]))
                    and choices.commit_message in (None, plan["commit_message"]) and choices.commit_body == plan["commit_body"]
                    and set(plan["required_check_names"]) == (set(choices.checks) |
                        {name for branch in plan["branch_rules"] for name in branch["required_check_contexts"]}
                        if choices.github_ci else set())
                    and (choices.github_ci or (not choices.checks and not choices.accept_native_job_records))
                    and choices.github_ci == github_ci_required(plan)
                    and choices.accept_native_job_records == plan["accept_native_job_records"]
                    and choices.seconds == plan["window"]["expires_at"] - plan["window"]["issued_at"],
                    "Retain the exact original next scope/choices; no replacement window")
            child, complete = self.successor(retained["view"])
            if complete:
                return {"status": "NEXT_ALREADY_ENROLLED", "result": {"plan": plan, "original": retained["view"]["original"],
                    "snapshot": retained["view"]["snapshot"], "completions": retained["view"]["completions"],
                    "recovery": "Reconnect to the original next directory/window; no new authority or budget."},
                    "approval": None, "setup_approval": None}
            require(not self.c.episode or retained["view"]["schema_version"] == 2, "Legacy NEXT is observation-only")
            require(self.c.clock() < plan["window"]["expires_at"], "The original next window expired; never renew this intent")
            capture = {} if self.c.episode else None
            _, observation, completed = self.status(transport=product.transport, _history_capture=capture)
            self.next_binding(capture, retained["view"])
            require(same_observation(observation.snapshot, typed(Snapshot, retained["view"]["snapshot"]))
                    and {digest(i): digest(r) for i, r in completed.items()} == retained["view"]["completions"],
                    "Retained next intent no longer matches current native/acceptance evidence")
            return {"status": "NEXT_PROPOSED_RETAINED", "result": retained["view"],
                "approval": retained["approval"], "setup_approval": retained["setup"]}
        capture = {} if self.c.episode else None
        state, observation, completed = self.status(transport=product.transport, _history_capture=capture)
        if _observation is not None:
            _observation.append((state, observation, completed, capture))
        require(state["status"] == "NEXT_SCOPE_REQUIRED" and state["next_issue"] == choices.issue,
                "Exactly one independently eligible original needs a new explicit scope/window")
        p = self.personal.plan
        with product.service.bounded():
            facts = product.facts()
        base = facts["base_sha"]
        root = Path(p["checkout"]["path"])
        try:
            require(SHA.fullmatch(value(root, "rev-parse", "--verify", base + "^{commit}")), "Exact base is not a commit")
        except Exception as error:
            raise PersonalBlocked("NEXT_BASE_UNAVAILABLE", "Synchronize the project's owned source to its actual native default/base commit, then obtain a fresh next proposal; ADP does not fetch objects.") from error
        require(observation.checkout["head"] == base
                and observation.checkout["ref"] == facts["base_ref"]
                and not value(root, "status", "--porcelain", "--untracked-files=all"),
                "Select the clean current native default/base source; tree equivalence is insufficient")
        expected_directory = self.root / "windows" / digest(next(i for i, o in self.originals.items() if o.issue.number == choices.issue))
        require(choices.directory == expected_directory, "Next window has one immutable deterministic evidence destination")
        plan, original, docs = plan_personal(observation, p["owner"], choices, approved=approved,
            ci_transport=self.c.ci_transport, clock=self.c.clock)
        require(original == data(next(o.issue for o in self.originals.values() if o.issue.number == choices.issue)),
                "Next original version/scope changed")
        checkpoint = self.c.memory.observation()
        view = {"schema_version": 2 if self.c.episode else 1, "index": self.link["index"], "parent": self.link["identity"],
            "parent_checkpoint": checkpoint["checkpoint"], "parent_generation": checkpoint["state"]["generation"],
            "completions": {digest(i): digest(r) for i, r in completed.items()}, "plan": plan,
            "snapshot": data(observation.snapshot), "original": original, "governance": docs}
        # Actual observation time is retained, but it grants no scope/authority;
        # repeating the same complete GET contents cannot change the consent.
        view.update(self.next_binding(capture))
        binding = {**view, "snapshot": data(replace(observation.snapshot, observed_at=0))}
        return {"status": "NEXT_PROPOSED", "result": view,
            "approval": ("personal-next2:" if self.c.episode else "personal-next:") + digest(binding), "setup_approval": approval(plan)}

    @network_operation("track.next", service=lambda self, product, choices, **k: product.service)
    @with_reads
    @historical_operation
    def next(self, product, choices, *, reviewed, setup_approval, authorized):
        require(authorized is True and type(choices) is PersonalChoices,
                "Separately approve exactly this new original task, local setup and finite scope/window")
        require(choices.github_ci is None or type(choices.github_ci) is bool, "Select a boolean successor CI policy")
        path = self.personal.state / "next-intent.json"
        with locked(self.root):
            admitted = []
            retained = self.next_record()
            if retained is None:
                proposal = self.next_preview(product, choices, approved=setup_approval, _observation=admitted)
                require(proposal["approval"] == reviewed, "Next source, original, policy, completion or window changed")
                retained = {"view": proposal["result"], "approval": reviewed, "setup": setup_approval}
                immutable(path, retained)  # before releasing old ownership or claiming another Issue
            from .personal_ci import github_ci_required
            require(choices.github_ci is None or choices.github_ci == github_ci_required(retained["view"]["plan"]),
                    "Retain the exact approved successor CI policy")
            require(retained["approval"] == reviewed and retained["setup"] == setup_approval
                    and retained["view"]["plan"]["effects"]["directory"] == str(choices.directory),
                    "Resume only the original next intent; no replacement window")
            view = retained["view"]
            child, complete = self.successor(view)
            if complete:
                return {"status": "NEXT_ALREADY_ENROLLED", "issue": child.plan["issue"],
                    "directory": str(child.directory), "source": child.plan["checkout"]["head"],
                    "scope": child.plan["paths"], "window": child.plan["window"],
                    "execution": "NOT_REPEATED", "runtime_qualification": "NOTRUN"}
            require(not self.c.episode or view["schema_version"] == 2, "Legacy NEXT is observation-only")
            if admitted:
                current, observation, completed, capture = admitted[0]
            else:
                capture = {} if self.c.episode else None
                current, observation, completed = self.status(transport=product.transport, _history_capture=capture)
            self.next_binding(capture, view)
            require(current["next_issue"] in (None, choices.issue)
                    and {digest(i): digest(r) for i, r in completed.items()} == view["completions"]
                    and same_observation(observation.snapshot, typed(Snapshot, view["snapshot"])),
                    "Original next-intent observations changed")
            with product.service.bounded():
                require(product.facts()["base_sha"] == view["plan"]["checkout"]["head"], "Current native base changed before next admission")
            parent = self.c.memory.observation()
            require(parent["state"]["generation"] == view["parent_generation"], "Previous generation changed")
            if parent["local_owner"]:
                require(parent["checkpoint"] == view["parent_checkpoint"], "Previous window changed before release")
                _, token = self.c.invocation("handoff")
                self.c.run(reviewed=token, authorized=True, operation="handoff")
            else:
                require(parent["state"]["owner"] is None, "Previous owner is uncertain")
            plan = view["plan"]
            with product.service.bounded():
                require(product.facts()["base_sha"] == plan["checkout"]["head"], "Current native base changed after previous owner release")
            if self.c.episode:
                # Handoff is a permitted canonical transition, not permission
                # to reinterpret the historical reader or next intent.
                fresh = {}
                self.personal.active(memory=self.c.memory, _capture=fresh)
                self.next_binding(fresh, view)
            snapshot_reference = content(self.root / "observations", view["snapshot"])
            link = {"schema_version": 1, "root": str(self.root), "index": self.link["index"],
                "identity": view["original"]["identity"], "directory": plan["effects"]["directory"], "setup": setup_approval,
                "snapshot": snapshot_reference, "parent": self.link["identity"]}
            personal = apply_personal(plan, view["original"], view["governance"], approved=setup_approval,
                authorized=True, transport=self.c.transport, ci_transport=self.c.ci_transport, clock=self.c.clock,
                _track_link=link)
            from .personal_runner import PersonalCoordinator
            from .personal_track_preparation import unsigned_policy
            c = PersonalCoordinator(personal, self.c.transport, self.c.ci_transport, clock=self.c.clock)
            _, source, claims = unsigned_policy(c)
            summaries = [{"identity": r["identity"], "original": digest(r["original"]), "packet": r["packet"],
                "source": r["source"], "merge": r["merge"], "actor": r["actor"], "pull": r["pull"],
                "project_evidence": r["ci"], "accepted_at": r["accepted_at"]} for r in completed.values()]
            immutable(self.root / "admissions" / (digest(link["identity"]) + ".json"),
                {"policy_snapshot": data(source), "policy_sources": [data(claim) for claim in claims], "completions": summaries})
            immutable(personal.state / LINK, link)
            immutable(self.root / "links" / (digest(link["identity"]) + ".json"), link)
            return {"status": "NEXT_ENROLLED_SCOPE_REVIEW_REQUIRED", "issue": plan["issue"],
                "directory": str(personal.directory), "source": plan["checkout"]["head"],
                "scope": plan["paths"], "window": plan["window"], "execution": "NOT_STARTED",
                "runtime_qualification": "NOTRUN"}
