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
from .discovery_types import Issue, Snapshot, Selection, Identity, Status, ReadinessReview
from .execution_memory import invocation_lock
from .execution_types import RuntimeObservation, RuntimeStatus, WorkerRequest
from .git import git, value
from .guard_types import Outcome, Permit, data
from .personal_enrollment import (PersonalChoices, apply_personal, plan_personal,
    require_prepared_coordination, selection)
from .personal_storage import (LIMIT, PersonalBlocked, _setup_identity, approval, create_private,
    load_state, load_with_observation, private_directory, read_private, require_track_setup, token_parts)
from .policy_schema import fingerprint, sha
from .schema import encode, fields, key, require
from .storage import atomic, locked
from .ticket_preparation import TicketArchive
from .personal_history_track import with_reads
from .runtime_limits import causal_require, current_budget, network_operation, read_operation

LINK = "track-link.json"
PULL_IDENTITY_FIELDS = ("id", "number", "repository_id", "url")


def immutable(path, body):
    create_private(path.parent)
    if path.exists():
        require(encode(read_private(path), LIMIT) == encode(body, LIMIT), "Immutable track evidence conflicts")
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


def _selection_subject(snapshot, selector, selected, work_policy):
    """Existing current selector/work operands shared by both consents."""
    from .discovery import selected_member, selection_key, relevant_context
    membership = [(data(i.identity), i.state, selection_key(selector, i)[:2]) for i in snapshot.issues
        if selected_member(selector, i) is True and i.identity not in selector.context]
    return {"selection": data(selector), "membership": sorted(membership, key=str),
        "work": relevant_context((snapshot,), selected, work_policy=work_policy)}


def _registration_binding(view, plan):
    snapshot = typed(Snapshot, view["snapshot"])
    if view["schema_version"] in (1, 2):
        # Authenticate retained historical bytes under their original contract.
        return {**view, "snapshot": data(replace(snapshot, observed_at=0))}
    require(view["schema_version"] == 3, "Unsupported registration consent")
    selected = next(i.identity for i in snapshot.issues if i.number == plan["issue"])
    subject = _selection_subject(snapshot, typed(Selection, view["selection"]), selected, plan["contract_policy"])
    witnesses = [(i.number, data(i.identity), i.state) for i in snapshot.issues if i.number in view["numbers"]]
    binding = {**view, "snapshot": {**subject, "witnesses": sorted(witnesses, key=lambda row: row[0])}}
    if "readiness_reviews" in view:
        binding["readiness_reviews"] = PersonalTrack.review_claims(tuple(typed(ReadinessReview, r) for r in view["readiness_reviews"]))
    return binding


def _next_subject(snapshot, issue_number, selection, policy, completions):
    snapshot = replace(snapshot, issues=tuple(i for i in snapshot.issues if digest(i.identity) not in completions))
    selected = next((i.identity for i in snapshot.issues if i.number == issue_number), None)
    require(selected is not None, "Original NEXT selection is unavailable")
    return _selection_subject(snapshot, selection, selected, policy)


def _next_consent(view, selection, policy, *, legacy=False):
    from .discovery_schema import contract_digest
    snapshot = _next_subject(typed(Snapshot, view["snapshot"]), view["plan"]["issue"], selection, policy,
                             {} if legacy else view["completions"])
    return {**view, "snapshot": snapshot, "plan": approval(view["plan"]),
        "original": contract_digest(typed(Issue, view["original"]), **view["plan"]["contract_policy"]),
        "readiness_reviews": PersonalTrack.review_claims(tuple(typed(ReadinessReview, r) for r in view["readiness_reviews"]))}


def _require_next_record(row, link, selection, policy, *, episode):
    fields(row, "view approval setup")
    view = row["view"]
    fields(view, "schema_version index parent parent_checkpoint parent_generation completions plan snapshot original governance"
           + (" readiness_reviews" if "readiness_reviews" in view else "") + (" historical_basis" if episode else ""))
    snapshot = typed(Snapshot, view["snapshot"])
    prefix = "personal-next2:" if episode else "personal-next:"
    if "readiness_reviews" in view:
        approved = any(row["approval"] == prefix + digest(_next_consent(view, selection, policy, legacy=legacy))
                       for legacy in (False, True))
    else:
        approved = row["approval"] == prefix + digest({**view, "snapshot": data(replace(snapshot, observed_at=0))})
    require(type(view["schema_version"]) is int and view["schema_version"] == (2 if episode else 1)
            and approved and row["setup"] == approval(view["plan"])
            and view["index"] == link["index"] and view["parent"] == link["identity"]
            and complete_snapshot(snapshot, (typed(Identity, view["original"]["identity"]),)),
            "Original next-intent schema/consent/observation changed")
    sha(view["parent_checkpoint"])


def successor_view(link, plan, original, *, retained=None):
    """Locate only this setup's original NEXT decision, including for v1 enrollments."""
    parent = read_private(Path(link["root"]) / "links" / (digest(link["parent"]) + ".json"))
    directory = Path(parent["directory"])
    record = read_private(directory / "private" / "next-intent.json")
    if retained is not None:
        require(digest(record) == digest(retained), "Approved NEXT changed before original setup")
    else:
        # A v1 child retains no digest. Use only its named consent operands,
        # without opening the predecessor coordinator or checking out its source.
        setup = read_private(directory / "personal.json")
        index = read_private(Path(link["root"]) / "index.json")
        require(approval(setup["plan"]) == parent["setup"] and digest(index) == link["index"],
                "Restore the original NEXT consent operands")
        _require_next_record(record, parent, typed(Selection, index["selection"]),
                             setup["plan"]["contract_policy"], episode=parent["schema_version"] == 2)
    view = record["view"]
    require("readiness_reviews" in view and parent["identity"] == view["parent"] == link["parent"]
            and parent["index"] == view["index"] == link["index"]
            and record["setup"] == link["setup"] == approval(plan) and digest(view["plan"]) == digest(plan)
            and digest(view["governance"]) == plan["governance_digest"]
            and digest(view["original"]) == digest(original) and digest(view["snapshot"]) == link["snapshot"],
            "Original admitted NEXT setup differs")
    return view


def successor_admission(root, view, source, claims):
    from .personal_track_preparation import require_admitted_source
    require_admitted_source(view, source)
    # links() supplied the original receipt order by identity digest.
    # Authenticate those immutable facts without reopening their workspaces.
    summaries = []
    for name, reference in sorted(view["completions"].items()):
        fingerprint(name)
        r = read_private(root / "accepted" / (name + ".json"))
        require(digest(r) == reference and digest(r["identity"]) == name,
                "Accepted completion differs from the original NEXT handoff")
        summaries.append({"identity": r["identity"], "original": digest(r["original"]), "packet": r["packet"],
            "source": r["source"], "merge": r["merge"], "actor": r["actor"], "pull": r["pull"],
            "project_evidence": r["ci"], "accepted_at": r["accepted_at"]})
    return {"policy_snapshot": data(source), "policy_sources": [data(claim) for claim in claims],
        "completions": summaries, "readiness_reviews": view["readiness_reviews"], "readiness_review_version": 1}


def successor_binding(link, view):
    """Seal the handoff while its original evidence is still available to NEXT."""
    from .personal_track_preparation import setup_policy
    _, source, claims = setup_policy(view["plan"], view["governance"])
    return digest([link, successor_admission(Path(link["root"]), view, source, claims)])


class PersonalTrack:
    @classmethod
    def for_enrollment(cls, coordinator):
        personal = coordinator.personal
        if (personal.state / LINK).exists():
            return cls(coordinator)
        # v1 children predate the seal. Their reserved location can signal
        # ambiguity, never authorize execution or supply a replacement link.
        windows = personal.directory.parent
        if (coordinator.episode or "track_binding" in personal.intent
                or (windows.name == "windows" and personal.directory.name == digest(personal.intent["original"]["identity"])
                    and ((windows.parent / "registration.json").exists()
                         or (windows.parent / "links" / (personal.directory.name + ".json")).exists()))):
            if not coordinator.episode and personal.intent["phase"] == "PREPARED":
                raise PersonalBlocked("SETUP_INCOMPLETE", "Resume the original NEXT setup through its parent.")
            raise PersonalBlocked("TRACK_LINK_MISSING", "Restore the original local Track link and reconnect.")
        return None

    @staticmethod
    def require_standalone(personal):
        # The original registration may be interrupted before its local link.
        # Its reviewed register path stays available to complete that write.
        if ("track_binding" in personal.intent or (personal.state / LINK).exists()
                or (personal.state / "track" / "registration.json").exists()):
            raise PersonalBlocked("TRACK_LINK_MISSING", "Reconnect through the original reviewed Track enrollment.")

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
        fields(self.index, "schema_version repository first originals" + (" selection" if self.index["schema_version"] == 2 else ""))
        self.selection = typed(Selection, self.index["selection"]) if self.index["schema_version"] == 2 else None
        require(self.index["schema_version"] in (1, 2) and type(self.index["schema_version"]) is int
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
, "Ambiguous track originals")
        self.originals = {o.issue.identity: o for o in originals}
        registration = read_private(self.root / "registration.json")
        fields(registration, "view approval")
        view = registration["view"]
        fields(view, "schema_version repository setup numbers snapshot checkpoint" + (" selection" if view["schema_version"] in (2, 3) else "") +
               (" readiness_reviews" if "readiness_reviews" in view else ""))
        binding = _registration_binding(view, first.admission_plan)
        require(type(view["schema_version"]) is int and view["schema_version"] in (1, 2, 3)
                and registration["approval"] == "personal-track:" + digest(binding)
                and view["repository"] == self.index["repository"]
                and view["setup"] == first.intent["approval"]
                and sorted(view["numbers"]) == sorted(o.issue.number for o in originals)
                and read_private(first.state / LINK)["snapshot"] == digest(view["snapshot"]),
                "Retain the exact original track selection/approval evidence")
        if view["schema_version"] == 3:
            require(view["selection"] == self.index["selection"]
                    and sorted((i.number, i.identity) for i in typed(Snapshot, view["snapshot"]).issues if i.number in view["numbers"])
                        == sorted((o.issue.number, o.issue.identity) for o in originals),
                    "Registration selector/native witnesses differ")
        # Additional admitted identities are authenticated by the existing
        # setup links and archive, never by current membership or a new ledger.
        pointers = [(path, read_private(path)) for path in sorted((self.root / "links").glob("*.json"))]
        if not any(pointer["identity"] == self.link["identity"] for _, pointer in pointers):
            pointers.append((self.root / "links" / (digest(self.link["identity"]) + ".json"), self.link))
        for path, pointer in pointers:
            personal = load_state(Path(pointer["directory"]))
            identity = typed(Identity, pointer["identity"])
            require(pointer["index"] == self.link["index"] and pointer["setup"] == personal.intent["approval"]
                    and pointer["identity"] == personal.intent["original"]["identity"] and path.stem == digest(identity),
                    "Admitted setup link differs")
            if identity not in self.originals:
                reference = self.archive.frozen_reference(identity)
                require(reference is not None, "Retain the actual admitted original witness")
                original = self.archive.original(reference)
                require(data(original.issue) == personal.intent["original"], "Setup witness differs from admitted original")
                self.originals[identity] = original
        require(any(data(i) == self.link["identity"] for i in self.originals), "Missing owning admitted identity")
        # The registration index remains the first identity witness. A later
        # admitted version is already named by the existing prepared packet.
        # Bind that pointer to its original independent Worker material; owning
        # consumers still verify actual stop, M1/M2, source and current policy.
        for identity in (typed(Identity, self.link["identity"]),):
            if self.completion_path(identity).exists():
                continue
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
                    and worker["phase"] == "ACCOUNTED" and worker["observation"]["result"]["approved"] is True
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
    @read_operation("track.registration", transport=lambda c, numbers, **k: c.transport)
    def registration(c, numbers, *, selector=None):
        require(type(numbers) is tuple and 1 <= len(numbers) <= 8 and len(set(numbers)) == len(numbers)
                and all(type(n) is int and n > 0 for n in numbers), "Select a finite original Issue inventory")
        selector = selector or Selection(c.personal.repository_id)
        from .discovery_schema import validate_selection
        validate_selection(selector)
        require(selector.repository_id == c.personal.repository_id, "Wrong backlog repository identity")
        c.live()
        require(c.record() is None, "Select the track before the first scope context; never adopt/reset executed work")
        require(c.personal.plan["checkout"]["ref"] == "refs/heads/" + c.personal.plan["repository"]["default_branch"]
                and c.personal.plan["feature"]["prepare"], "Track mode requires a clean default-branch source and isolated features")
        observation = c.fresh(_planning=True)
        PersonalTrack.native_base(c)
        snapshot = observation.snapshot
        from .discovery import selection_complete, selected_member
        require(selection_complete(selector, (snapshot,)), "Required selector membership/order observations are incomplete")
        originals = [i for i in snapshot.issues if i.number in numbers]
        require(len(originals) == len(numbers) and c.personal.plan["issue"] in numbers
                and all(i.state == "open" for i in originals)
                and all(selected_member(selector, i) is True and i.identity not in selector.context for i in originals if i.number == c.personal.plan["issue"]), "Observed open original Issues required")
        view = {"schema_version": 3, "selection": data(selector), "repository": c.personal.plan["repository"], "setup": c.personal.intent["approval"],
            "numbers": sorted(numbers), "snapshot": data(snapshot), "checkpoint": c.memory.observation()["checkpoint"],
            "readiness_reviews": [data(r) for r in c.readiness.reviews((snapshot,))] if c.readiness is not None else []}
        from .discovery import DependencyPlanner
        planned = DependencyPlanner(authority=c.readiness_authority, clock=c.clock).plan((snapshot,),
            reviews=tuple(typed(ReadinessReview, r) for r in view["readiness_reviews"]))
        candidate = next(item for item in planned.candidates if item.identity.issue_id == c.personal.plan["issue_id"])
        c.selected_readiness(snapshot, candidate.issue,
            reviews=tuple(typed(ReadinessReview, r) for r in view["readiness_reviews"]), authority=c.readiness_authority)
        verifier = DependencyPlanner(authority=c.readiness_authority, clock=c.clock)
        issues = {i.identity: i for i in snapshot.issues}
        view["readiness_reviews"] = [data(r) for r in (typed(ReadinessReview, row) for row in view["readiness_reviews"])
            if r.identity in {candidate.identity, *candidate.prerequisites} and r.identity in issues
            and verifier._verified((snapshot,), issues[r.identity], r, c.clock())]
        require(candidate.status in (Status.READY, Status.NEEDS_SPEC)
                and all(next(item for item in planned.candidates if item.identity == dependency).status == Status.DONE
                    for dependency in candidate.prerequisites), "Initial task prerequisites need accepted facts or independent external readiness")
        binding = _registration_binding(view, c.personal.admission_plan)
        # Qualify the observed context bodies this decision actually uses. An
        # unresolved external target remains an explicit operand, not acceptance.
        known = {i.identity for i in snapshot.issues}
        operands = tuple(typed(Identity, r["contract"]["identity"] if "contract" in r else r["identity"])
            for r in binding["snapshot"]["work"])
        require(complete_snapshot(snapshot, tuple(i for i in operands if i in known), fields=(
                    *(("labels",) if c.personal.plan["contract_policy"]["governing_labels"] else ()),
                    *(("assignees",) if c.personal.plan["contract_policy"]["governing_assignees"] else ()))),
                "Required registration context observation is incomplete")
        return view, "personal-track:" + digest(binding)

    @staticmethod
    def native_base(c, *, current=False):
        """Observe the actual default ref before a new original admission."""
        from .discovery_github import GitHubDiscoveryAdapter
        from .policy_schema import sha
        p = c.personal.plan
        parser = GitHubDiscoveryAdapter(p["repository"]["name"], c.transport, max_requests=1)
        parser._halt, parser._requests = False, 0
        response = parser._get("/repos/" + p["repository"]["name"] + "/branches/" + quote(p["repository"]["default_branch"], safe=""))
        row = response.body
        if response.status != 200:
            response.raise_cause()
        require(response.status == 200 and not parser._halt and type(row) is dict
                and row.get("name") == p["repository"]["default_branch"] and type(row.get("commit")) is dict,
                "UNKNOWN: native default source identity unavailable")
        sha(row["commit"].get("sha"))
        require(current or row["commit"]["sha"] == p["checkout"]["head"], "Current native base differs from original admission source")
        return row["commit"]["sha"]

    @classmethod
    @read_operation("track.register", transport=lambda cls, c, numbers, **k: c.transport)
    def register(cls, c, numbers, *, reviewed, authorized, selector=None):
        require(authorized is True, "Separately approve original-track evidence writes")
        with invocation_lock(c.memory.control, memory=c.memory):
            path = c.personal.state / LINK
            if path.exists():
                track = cls(c)
                retained = read_private(track.root / "registration.json")
                view = retained["view"]
                require(view["schema_version"] == 3 and retained["approval"] == reviewed
                        and sorted(view["numbers"]) == sorted(numbers)
                        and view["selection"] == data(selector or Selection(c.personal.repository_id)),
                        "Existing attachment requires its exact original registration consent/selector")
                return track
            require(not c.episode, "Accounting episode must retain its original track attachment")
            view, token = cls.registration(c, numbers, selector=selector)
            require(token == reviewed, "Track original observation changed; review again")
            root = c.personal.state / "track"
            create_private(root)
            retained = read_private(root / "registration.json", optional=True)
            if retained is not None:
                expected = _registration_binding(retained["view"], c.personal.admission_plan)
                current = _registration_binding(view, c.personal.admission_plan)
                require(retained["approval"] == reviewed and expected == current, "Original track registration changed")
                view = retained["view"]
            else:
                immutable(root / "registration.json", {"view": view, "approval": reviewed})
            archive = TicketArchive(root / "archive", protected_roots=(c.personal.feature,
                Path(c.personal.plan["checkout"]["path"]), c.memory.store, c.memory.control, c.memory.inbox, Path(__file__).resolve().parents[1]))
            snapshot = typed(Snapshot, view["snapshot"])
            references = [archive.frozen_reference(i.identity) or archive.freeze(snapshot, i.identity)
                for i in sorted(snapshot.issues, key=lambda i: i.number) if i.number in numbers]
            index = {"schema_version": 2, "selection": view["selection"], "repository": view["repository"], "first": str(c.personal.directory), "originals": references}
            immutable(root / "index.json", index)
            from .personal_track_preparation import unsigned_policy
            _, source, claims = unsigned_policy(c)
            immutable(root / "admissions" / (digest(c.personal.intent["original"]["identity"]) + ".json"),
                {"policy_snapshot": data(source), "policy_sources": [data(claim) for claim in claims], "completions": [],
                 "readiness_reviews": view.get("readiness_reviews", []), "readiness_review_version": 1})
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
        require(1 <= len(paths) <= (self.selection.maximum_tasks if self.selection else len(self.originals)), "Finite admitted task count exhausted")
        rows = [read_private(p) for p in paths]
        effective_rows = []
        for p, row in zip(paths, rows):
            personal = load_state(Path(row["directory"]))
            require(p.stem == digest(row["identity"]) and row["index"] == self.link["index"]
                    and read_private(personal.state / LINK) == row and row["setup"] == personal.intent["approval"]
                    and row["identity"] == personal.intent["original"]["identity"], "Retain exact original enrollment links")
            from .personal_episode import effective
            current = effective(personal, _accepted_report=True)
            effective_rows.append(read_private(current.state / LINK))
        require(len({digest(r["identity"]) for r in rows}) == len(rows), "Duplicate original task link")
        return effective_rows

    def admission_path(self):
        return (self.personal.state / "episode-admission.json" if self.c.episode else
                self.root / "admissions" / (digest(self.link["identity"]) + ".json"))

    def admission(self):
        row = read_private(self.admission_path())
        if not self.c.episode and ("track_binding" in self.personal.intent or self.link["parent"] is not None):
            require_track_setup(self.personal, self.link)
            if "track_binding" in self.personal.intent:
                if digest([self.link, row]) != self.personal.intent["track_binding"]:
                    raise PersonalBlocked("TRACK_ADMISSION_CHANGED", "Restore the original NEXT link and admission before continuing.")
            else:
                # Earlier children have no independent digest. Check their named
                # handoff and receipts without rebuilding policy from today's checkout.
                view = successor_view(self.link, self.personal.admission_plan, self.personal.intent["original"])
                self._require_successor_admission(view, row)
        return row

    def completion_path(self, identity):
        require(identity in self.originals, "Completion outside original track")
        return self.root / "accepted" / (digest(identity) + ".json")

    def seed(self):
        snapshot = typed(Snapshot, read_private(self.root / "observations" / (self.link["snapshot"] + ".json")))
        require(digest(snapshot) == self.link["snapshot"] and complete_snapshot(snapshot, (typed(Identity, self.link["identity"]),)), "Original admission snapshot unavailable")
        return snapshot

    def witnessed_issue(self, identity):
        if identity in self.originals:
            return self.originals[identity].issue
        observation = getattr(self.c, "current_observation", None)
        require(observation is not None, "Required current dependency witness unavailable")
        matches = [i for i in observation.snapshot.issues if i.identity == identity]
        require(len(matches) == 1, "Required current dependency witness unavailable")
        return matches[0]

    def contract_policy(self, identity, reviews=(), *, admission=None):
        policy = dict(self.personal.plan["contract_policy"])
        if admission is None:
            pointer = read_private(self.root / "links" / (digest(identity) + ".json"), optional=True)
            if pointer is not None and pointer["directory"] != str(self.personal.directory):
                admission = load_state(Path(pointer["directory"])).admission_plan
        if admission is not None:
            prior = admission.get("contract_policy", {})
            policy = {"governing_labels": sorted(set(policy["governing_labels"]) | set(prior.get("governing_labels", ()))),
                "governing_assignees": policy["governing_assignees"] or prior.get("governing_assignees", False)}
        declarations = [r for r in reviews if r.identity == identity]
        return {"governing_labels": sorted(set(policy["governing_labels"]) | {label for r in declarations for label in r.governing_labels}),
            "governing_assignees": policy["governing_assignees"] or any(r.governing_assignees for r in declarations)}

    def original_issue(self, identity, observed, *, allow_external=False):
        from .discovery_schema import contract_changes
        require(observed.identity == identity, "Wrong witnessed Issue identity")
        expected = self.c.contract_issue() if data(identity) == self.link["identity"] else self.witnessed_issue(identity)
        policy = self.contract_policy(identity)
        changes = contract_changes(expected, observed, **policy)
        if changes and allow_external and data(identity) != self.link["identity"]:
            observation = getattr(self.c, "current_observation", None)
            if observation is not None:
                from .discovery import DependencyPlanner
                reviews, authority = self.external_reviews(observation.snapshot)
                assessed = DependencyPlanner(authority=authority, clock=self.c.clock).plan((observation.snapshot,), reviews=reviews)
                candidate = next((c for c in assessed.candidates if c.identity == identity), None)
                review = next((r for r in reviews if r.identity == identity), None)
                governed = review is not None and set(policy["governing_labels"]) <= set(review.governing_labels) and (not policy["governing_assignees"] or review.governing_assignees)
                if governed and candidate is not None and candidate.status == Status.DONE and not contract_changes(candidate.issue, observed, **policy):
                    return True  # Current independent acceptance; old verdict remains inapplicable.
        if changes:
            raise PersonalBlocked("WORK_CONTRACT_CHANGED", "Changed fields: " + ", ".join(changes) + ". Retain historical results; reassess this current task version before dependent work.")
        return True

    def require_attachment(self, *, _next_view=None):
        shared = read_private(self.root / "links" / (digest(self.link["identity"]) + ".json"), optional=True)
        admission = self.admission()
        require((digest(shared) == digest(self.link) if not self.c.episode else digest(shared) == self.link["original_link"]
                 and self.link["episode"] == self.personal.descriptor["episode"]
                 and admission == self.personal.descriptor["base"]["admission"])
                and admission is not None,
                "Complete the original next intent/track attachment before any execution")
        fields(admission, "policy_snapshot policy_sources completions" + (" readiness_reviews" if "readiness_reviews" in admission else "")
            + (" readiness_review_version" if "readiness_review_version" in admission else ""))
        require("readiness_review_version" not in admission or type(admission["readiness_review_version"]) is int and admission["readiness_review_version"] == 1, "Unsupported admitted readiness provenance")
        self.seed()  # Existence alone is not a qualified immutable snapshot.
        if _next_view is not None:
            # Parent readback still qualifies the actual handoff. Sealed
            # children need only their own admission and direct context.
            self._require_successor_admission(_next_view, admission)

    @with_reads
    def current(self, *, task=None, _accepted=None):
        p = self.personal.plan
        observation, owner = selection(Path(p["checkout"]["path"]), p["checkout"]["remote"], self.personal.repository_id, self.c.transport, backlog=self.selection, task=task,
            accepted=() if task is not None else (tuple(i for i in self.originals if self.accepted(i) is not None)
                if _accepted is None else _accepted))
        require(owner == p["owner"] and observation.repository == self.index["repository"]
                and complete_snapshot(observation.snapshot, ()), "Current repository, ownership or native inventory is unknown")
        if self.selection is None:
            raise PersonalBlocked("FRESH_ENROLLMENT_REQUIRED", "The retained frozen track is historical evidence. Use a new isolated enrollment with an explicit current selector.")
        from .discovery import selection_complete
        if task is None and not selection_complete(self.selection, (observation.snapshot,)):
            raise PersonalBlocked("SELECTOR_OBSERVATION_INCOMPLETE", "Resolve required native inventory, milestone, label or ordering observations.")
        return observation

    def accepted(self, identity, *, _links=None, **_audit_options):
        """Consume the immutable COMPLETE fact, without reopening its execution.

        Source/Workers/CI/merge were qualified by COMPLETE. The existing links
        identify the acceptance owner; later handoffs bind the receipt digest.
        Explicit investigation can still use audit_accepted().
        """
        receipt = read_private(self.completion_path(identity), optional=True)
        if receipt is None:
            return None
        links = self.links() if _links is None else _links
        pointer = next((r for r in links if r["identity"] == data(identity)), None)
        require(pointer is not None, "Accepted completion identity or owner conflicts")
        current = (pointer["directory"] == str(self.personal.directory)
                   and pointer["setup"] == self.personal.intent["approval"]
                   and pointer["identity"] == self.personal.intent["original"]["identity"])
        self.validate_acceptance(receipt, identity, pointer["directory"], pointer["setup"],
                                 self.personal.plan["repository"], grant=self.personal.grant if current else None)
        next_intent = read_private(Path(receipt["directory"]) / "private" / "next-intent.json", optional=True)
        if next_intent is not None:
            require(next_intent["view"]["completions"].get(digest(identity)) == digest(receipt),
                    "Accepted completion conflicts with the original NEXT handoff")
        return receipt

    @staticmethod
    def validate_acceptance(receipt, identity, directory, setup, repository, *, grant=None):
        """Check immutable receipt bindings without reopening historical execution."""
        fields(receipt, "schema_version identity directory setup checkpoint accepted_at original packet source tree merge actor pull merge_payload workers run product ci files acceptance" +
               (" lineage origin" if receipt["schema_version"] == 2 else ""))
        causal_require(receipt["schema_version"] in (1, 2) and receipt["identity"] == data(identity)
                and receipt["directory"] == directory and receipt["setup"] == setup
                and receipt["original"]["issue"]["identity"] == data(identity)
                and receipt["acceptance"] == "OPERATOR_CONFIRMED_CURRENT_PROJECT_ACCEPTANCE"
                and type(receipt["accepted_at"]) is int,
                "Accepted completion identity or owner conflicts", invariant="HISTORY_IDENTITY")
        for field in ("checkpoint", "source", "tree", "merge"):
            sha(receipt[field])
        for field in ("run", "product"):
            fingerprint(receipt[field])
        pull, payload = receipt["pull"], receipt["merge_payload"]
        merge_pull = payload.get("pull") if type(payload) is dict else None
        if not (type(merge_pull) is dict and merge_pull.keys() == set(PULL_IDENTITY_FIELDS)
                and type(pull) is dict and type(pull.get("id")) is str and pull["id"]
                and type(pull.get("number")) is int and pull["number"] > 0
                and all(field in pull and type(pull[field]) is type(value) and pull[field] == value
                        for field, value in merge_pull.items())
                and pull["repository_id"] == repository["repository_id"] == identity.repository_id
                and pull["url"] == f'https://github.com/{repository["name"]}/pull/{pull["number"]}'):
            raise PersonalBlocked("ACCEPTED_COMPLETION_UNVERIFIED",
                "Restore the original COMPLETE pull identity recorded in the accepted merge evidence.")
        require(payload.get("revision") == receipt["source"] and payload.get("source_tree") == receipt["tree"]
                and type(receipt["actor"]) is int and receipt["actor"] > 0, "Accepted merge source, tree or actor differs")
        bound = (grant or {}).get("subject", {}).get("completion")
        if bound is not None and bound != digest(receipt):
            raise PersonalBlocked("ACCEPTED_COMPLETION_UNVERIFIED",
                "Restore the exact accepted completion receipt bound to this task's continuation.")

    @with_reads
    def audit_accepted(self, identity, *, transport=None, runtime=None, _history_capture=None, _capture=None):
        """Read historical facts without reviving an expired execution grant."""
        if transport is None:
            from .personal_history_track import READ_TRANSPORT, NativeReadOnly
            selected = READ_TRANSPORT.get()
            if selected is not None:
                transport = NativeReadOnly(selected)
        path = self.completion_path(identity)
        if not path.exists():
            return None
        receipt = read_private(path)
        require(type(receipt.get("directory")) is str, "Accepted completion owner directory is missing or malformed")
        personal = load_state(Path(receipt["directory"]))
        self.validate_acceptance(receipt, identity, str(personal.directory), personal.intent["approval"],
                                 personal.plan["repository"], grant=personal.grant)
        original = self.archive.original(self.archive.packet(receipt["packet"]).original_reference)
        if personal.intent["kind"] == "PERSONAL" and personal.grant is not None:
            from dataclasses import replace
            state_at_acceptance, _ = personal.memory()._read_ref(receipt["checkpoint"])
            personal = replace(personal, grant=state_at_acceptance["execution"].get("personal_grant"))
        window = personal.plan["window"]
        from .schema import MAX_ASSIGNMENTS
        prospective = personal.plan.get('execution_semantics', {}).get('version') == 3 and personal.intent['kind'] != 'ACCOUNTING_EPISODE'
        maximum = MAX_ASSIGNMENTS if prospective else min(7 if personal.intent['kind'] == 'ACCOUNTING_EPISODE' else MAX_ASSIGNMENTS,
            sum(window[n] for n in ('scope_reviewers','developers','candidate_reviewers','code_reviewers')))
        require(type(receipt["workers"]) is dict and 1 <= len(receipt["workers"]) <= maximum,
                "Complete original worker inventory required")
        for identifier, hashed in receipt["workers"].items():
            fingerprint(identifier); fingerprint(hashed)
        episode = personal.intent["kind"] == "ACCOUNTING_EPISODE"
        require(receipt["schema_version"] == (2 if episode else 1) and receipt["original"] == data(original)
                and personal.plan["window"]["issued_at"] <= receipt["accepted_at"] < personal.plan["window"]["expires_at"],
                "Accepted original/window/project acceptance evidence differs")
        memory = personal.memory()
        now = memory.inspect()
        require(now["health"] == "SYNCED", "Historical M1 state is not synchronized")
        task_id = personal.task_id if episode else "personal:" + digest({"repository": personal.repository_id, "issue": personal.plan["issue_id"]})
        git(memory.store, "merge-base", "--is-ancestor", receipt["checkpoint"], now["checkpoint"])
        state, tasks = memory._read_ref(receipt["checkpoint"])
        task = tasks[key(task_id)]
        from .personal_report import PersonalReport, canonical_report_actions
        _, report_actions = canonical_report_actions(now, personal.repository_id, task_id, task=task)
        report = report_intent = None
        if report_actions or (personal.state / "report.json").exists():
            from .personal_product_review import ProductCoordinator
            report = PersonalReport(ProductCoordinator(personal, None, None, runtime=runtime, clock=self.c.clock),
                transport=transport)
            report_intent = report.report_record(_observed=now)
        require(state["generation"] == now["state"]["generation"] and task["source_revision"] == receipt["source"]
                and now["state"]["owner"] in (None, state["owner"])
                and now["state"]["progress_guard"]["task_epochs"][key(task_id)] == state["progress_guard"]["task_epochs"][key(task_id)]
                and all(a["status"] in ("accepted", "incomplete") for a in task["assignments"].values()),
                "Historical source, generation or assignments changed/incomplete")
        from .personal_episode import settled_guards
        if not settled_guards(personal, state):
            raise PersonalBlocked("PERSONAL_HISTORY_GUARD_UNSETTLED", "Historical M2 is not settled.", subreason="UNSETTLED_GUARD")
        for relative, hashed in receipt["files"].items():
            require(relative.startswith(("evidence/", "product-checks/")) and ".." not in Path(relative).parts
                    and digest(read_private(personal.state / relative)) == hashed, "Historical private check/policy proof missing")
        run = read_private(personal.state / "run.json")
        product_record = read_private(personal.state / "product.json")
        require(digest(run) == receipt['run'], 'Accepted execution journal changed; settle the original REPORT first')
        current_task=now['tasks'][key(task_id)]
        if task != current_task:
            completed_report = False
            if (not episode and report_intent is not None
                    and (report_intent['after'] is not None or report_intent['comment'] is not None)):
                # REPORT follows acceptance. Authenticate its original completed
                # effect even when this reader belongs to the NEXT child.
                intent = report_intent
                view = intent['view'];action = now['state']['execution']['actions'].get(intent['action'])
                require(view['completion'] == digest(receipt) and view['setup'] == personal.intent['approval']
                    and view['revision'] == receipt['source'] and view['source_tree'] == receipt['tree']
                    and view['generation'] == state['generation'], 'Completed REPORT acceptance binding differs')
                git(memory.store, 'merge-base', '--is-ancestor', receipt['checkpoint'], view['checkpoint'])
                git(memory.store, 'merge-base', '--is-ancestor', view['checkpoint'], now['checkpoint'])
                require(action is not None and action['status'] == 'OBSERVED' and action['operation'] == 'REPORT'
                    and action['effect']['permit'] == intent['reservation']
                    and action['payload']['body'] == view['body'] and action['payload']['target'] == view['target']
                    and intent['after'] is not None and intent['comment'] is not None
                    and intent['observation'] == action['observation']
                    and now['state']['execution']['publications'].get(intent['action']) == {
                        'action':intent['action'], 'body_digest':digest(view['body']),
                        'reference':action['observation']['reference']},
                    'Completed REPORT projection or accounting differs')
                require(report._verified_accounting(intent, action, now)[0] == 'RECORDED',
                    'Completed REPORT original Guard accounting differs')
                facts = report.journal.effect_prior(intent['action'], report.guard)
                require(facts is not None and facts['stop'] == 'STOPPED' and facts['effect'] == 'PRESENT'
                    and facts['risk'] is None, 'Completed REPORT original response/stop differs')
                # E permits a lost acknowledgement after authentic stopped
                # presence. The protected claim and canonical settlement above
                # remain mandatory; an existing response must still be exact.
                response = report.retained_response(intent, action, {"state": state, "tasks": tasks})
                require(response is None or response['stop']['confirmed'],
                    'Completed REPORT original response/stop differs')
                completed_report = True
            # The exact authorized REPORT overlay may advance B's task usage;
            # source/assignments and the accepted product evidence stay exact.
            before,after=task.get('execution_clock'),current_task.get('execution_clock')
            reset = after.get('reset') if after is not None else None
            reset_after_acceptance = False
            if reset is not None and reset != (before or {}).get('reset'):
                git(memory.store,'merge-base','--is-ancestor',receipt['checkpoint'],reset['checkpoint'])
                git(memory.store,'merge-base','--is-ancestor',reset['checkpoint'],now['checkpoint'])
                reset_state,reset_tasks = memory._read_ref(reset['checkpoint'])
                reset_task = reset_tasks[key(task_id)]
                require(reset_state['generation'] == state['generation'] and reset_state['owner'] == state['owner']
                    and {k:v for k,v in reset_task.items() if k != 'execution_clock'} ==
                        {k:v for k,v in task.items() if k != 'execution_clock'}
                    and reset_task['execution_clock']['allowance_ms'] == before['allowance_ms'],
                    'Explicit post-acceptance task reset changed its original subject')
                reset_after_acceptance = True
            require(not episode and before is not None and after is not None
                and {k:v for k,v in task.items() if k != 'execution_clock'} ==
                    {k:v for k,v in current_task.items() if k != 'execution_clock'}
                and after['allowance_ms'] == before['allowance_ms']
                and (after['charged_ms'] >= before['charged_ms'] or reset_after_acceptance)
                and after['sequence'] >= before['sequence'], 'Accepted task changed outside exact REPORT clock accounting')
        if not settled_guards(personal, now["state"]):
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
        from .personal_product_review import ProductCoordinator
        coordinator = ProductCoordinator(personal, None, None, runtime=actual_runtime, clock=self.c.clock)
        historical = {"health": "SYNCED", "state": state, "tasks": tasks, "checkpoint": receipt["checkpoint"]}
        require(coordinator.workers.mapped(workers, task), 'Historical assignment inventory differs')
        usage = coordinator.workers.role_usage(workers, _observed=historical, _historical=True)
        require(all(used <= window[name] for name,used in usage.items()), 'Historical genuine-launch allowance exceeded')
        require(coordinator.actions_settled(state["execution"]["actions"])
                and all(coordinator.local_settled(a) for a in run["actions"].values()),
                "Historical original local/external effects are unsettled")
        for worker in workers:
            request = typed(WorkerRequest, worker["request"])
            require(digest(worker) == receipt["workers"][request.id] and request.role == ROLES[worker["purpose"]][0],
                    "Historical role/request record differs")
            if worker["phase"] in ("SETTLED", "RETIRED"):
                require(coordinator.workers.settled(worker, _observed=historical, _historical=True),
                        "Historical unsuccessful attempt is unsettled")
                continue  # Authentic absence/failure is history, never a successful judgment.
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
                    and worker["phase"] == "ACCOUNTED" and worker["observation"]["result"]["approved"] is True
                    and worker["observation"]["result"]["outcome"] == "PASS"
                    and worker["observation"]["result"]["criteria"] == [purpose]
                    and (purpose == "original" or worker["request"]["revision"] == receipt["source"]),
                    "Actual independent exact-source acceptance is missing")
        packet = self.archive.packet(receipt["packet"])
        require(packet.identity == identity and packet.original_issue_revision == original.issue.revision
                and packet.original_reference == self.archive.reference(original)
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
                    and item["merged"] and item.get("merge_commit_sha") == receipt["merge"]
                    and item.get("merged_by", {}).get("id") == receipt["actor"], "Current exact merged result/actor changed")
        if _capture is not None:
            require(memory.inspect() == now, "Accepted prerequisite changed during qualification")
            _capture[identity] = (memory, now, product, receipt, item)
        return receipt

    def admitted_reviews(self, *, snapshot=None, reviews=None):
        """Authenticate presentation of old admission claims at their own time.

        Old admissions could retain raw provider rows. This local proof check
        never refreshes an admitted completion or acquires new authority.
        """
        from .discovery import DependencyPlanner
        if snapshot is None:
            admission, snapshot = self.admission(), self.seed()
            reviews = admission.get("readiness_reviews", ())
            if type(admission.get("readiness_review_version")) is int and admission["readiness_review_version"] == 1:
                return tuple(typed(ReadinessReview, row) for row in reviews)
            completed = {typed(Identity, row["identity"]) for row in admission["completions"]}
            snapshot = replace(snapshot, issues=tuple(i for i in snapshot.issues if i.identity not in completed))
        issues = {i.identity: i for i in snapshot.issues}
        verifier = DependencyPlanner(authority=self.c.readiness_authority, clock=self.c.clock)
        return tuple(r for r in (typed(ReadinessReview, row) for row in reviews)
            if r.identity in issues and verifier._verified((snapshot,), issues[r.identity], r, snapshot.observed_at))

    @with_reads
    def external_reviews(self, snapshot):
        """Existing independent M4 provider; no receipt or authority cache."""
        provider, authority = self.c.readiness, self.c.readiness_authority
        reviews = tuple(provider.reviews((snapshot,))) if provider is not None else ()
        self.current_external_reviews = reviews  # Invocation-local observation only.
        self.current_external_snapshot = snapshot
        return reviews, authority

    @network_operation("track.completion_preview", service=lambda self, product, **k: product.service)
    @historical_operation
    def completion_preview(self, product, *, _lease=None):
        accepted = self.accepted(typed(Identity, self.link["identity"]))
        if accepted is not None:
            return {"status": "ACCEPTED_COMPLETION", "result": accepted, "approval": None,
                "next_decision": "REVIEW_ORIGINAL_REPORT"}
        c = product.c
        with invocation_lock(c.memory.control, lease=_lease, memory=c.memory) as lease, \
                c.task_clock_boundary(lease,nested=_lease is not None):
            proposal, _ = self._completion_preview(product)
            return proposal

    def _completion_preview(self, product):
        from .personal_episode import settled_guards
        from .personal_track_preparation import retained_preparation
        c = product.c
        require(c is self.c, "Completion requires the selected Product and Track owner")
        if c.recoverable():c.quiescent()
        c.prepare_task_clock()
        capture = {} if c.episode else None
        # Completion has no publication consent to revive. Qualify the owned
        # checkout and selected native closure, not all future work again.
        product.publication.checkout()
        product.local(_history_capture=capture)
        product.original()
        # Product.local authenticated this run's original Reviewer. Resolve
        # the selected packet against that judgment in this invocation.
        worker = c.worker(c.record()["original_review"])
        _, prepared, _ = retained_preparation(self, worker, self.originals)
        proof = {}
        result = product.status(_completion=proof)
        require(result["status"] in ("MERGED_DELEGATED_VERIFIED", "MERGED_EXTERNALLY_VERIFIED"),
                "Waiting/manual/unqualified merge cannot complete a dependency")
        require(proof, "Exact verified merge evidence is required for completion")
        payload = proof["payload"]
        latest, review = product.completion_ci()
        row = product.record()
        require(row["pull"] == result["pull"] and all(row["pull"][k] == v for k, v in payload["pull"].items()),
                "Completion Product pull changed after merge verification")
        current = c.memory.observation()
        require(c.quiescent(_observed=current)
                and settled_guards(self.personal, current["state"])
                and not product.service.unconfirmed_contexts(), "Reconcile all original M1/M2/process/effect evidence")
        item = product.pull(allow_merged=True)
        require(product.merged_pull_binding(item) == proof["pull"], "Current PR differs from the verified merge")
        view = {"repository": self.index["repository"], "identity": self.link["identity"],
            "setup": self.personal.intent["approval"], "task": c.task_id,
            "generation": current["state"]["generation"], "owner": digest(current["state"]["owner"]),
            "source": payload["revision"], "tree": payload["source_tree"],
            "merge": result["revision"], "actor": proof["pull"]["actor"], "pull": result["pull"],
            "source_ref": payload["head_ref"], "base_ref": payload["base_ref"], "expected_base": payload["expected_base"],
            "method": payload["method"], "parents": proof["parents"],
            "current_base": proof["current_base"], "policy": digest(proof["policy"]), "merge_pull": digest(proof["pull"]),
            "original": digest(self.originals[typed(Issue, self.personal.intent["original"]).identity]),
            "packet": prepared["packet"],
            "checkpoint": current["checkpoint"], "ci": product.validation_binding(_latest=latest), "review": row["review"],
            "ci_receipt": digest(latest), "review_receipt": digest(review),
            "expires_at": self.personal.plan["window"]["expires_at"]}
        if capture is not None:
            from .personal_history import _reader_binding
            from .personal_episode import same_observation as same_subject
            same_subject(capture["subject"], current)
            view.update(_reader_binding(capture))
        binding = product.transport.credential_binding
        if c.recoverable():
            from .personal_publication import decision_token
            view["runtime_limits"] = product.service.limits.values()
            token = decision_token(view, binding, prefix='personal-completion3')
        else:
            token = ("personal-completion2:" if c.episode else "personal-completion:") + digest({"view": view, "credential": binding})
        return ({"status": "COMPLETION_PROPOSED", "result": view, "approval": token},
                {"payload": payload, "ci": latest, "product": row, "credential": binding})

    def accept_completion(self, product, **choices):
        """Actual separate acceptance; optional export follows mandatory success."""
        written = []
        result = self.complete(product, _written=written, **choices)
        report = {"status": "ACCEPTED_COMPLETION", "next_decision": "REVIEW_ORIGINAL_REPORT",
            "result": {"identity": result["identity"], "source": result["source"],
                "merge": result["merge"], "actor": "github-user:" + str(result["actor"]), "evidence": digest(result)}}
        if written:
            from .backup import personal as export
            backup = export(self.c, "TICKET_COMPLETE")
            if backup is not None:
                report["result"]["backup"] = backup
        return report

    @network_operation("track.complete", service=lambda self, product, **k: product.service)
    @historical_operation
    def complete(self, product, *, reviewed, authorized, confirm_acceptance, _lease=None, _written=None):
        require(authorized is True and confirm_acceptance is True, "Separately confirm this original's actual project acceptance")
        identity = typed(Issue, self.personal.intent["original"]).identity
        with invocation_lock(self.c.memory.control, lease=_lease, memory=self.c.memory) as lease, \
                self.c.task_clock_boundary(lease,nested=_lease is not None):
            path = self.completion_path(identity)
            if path.exists():
                return self.accepted(identity)
            proposal, evidence = self._completion_preview(product)
            require(proposal["approval"] == reviewed, "Exact completion evidence changed")
            view, row = proposal["result"], evidence["product"]
            subject = self.c.memory.observation()
            require(subject["checkpoint"] == view["checkpoint"], "Completion checkpoint advanced")
            from .personal_read_frame import current_source
            # Compare the freshly approved completion source, including after
            # correction/manual merge; retained PR consent is not reauthorized.
            source_operand = {"view": {"revision": view["source"], "source_tree": view["tree"],
                "source_ref": "refs/heads/" + self.personal.plan["feature"]["branch"],
                "administration": digest(self.c.record()["feature_administration"])},
                "binding": evidence["credential"]}
            files = {}
            for directory in ("evidence", "product-checks"):
                for file in (self.personal.state / directory).glob("*.json"):
                    files[directory + "/" + file.name] = digest(read_private(file))
            receipt = {"schema_version": 1, "identity": data(identity), "directory": str(self.personal.directory),
                "setup": self.personal.intent["approval"], "checkpoint": view["checkpoint"], "accepted_at": None,
                "original": data(self.originals[identity]), "packet": view["packet"],
                "source": view["source"], "tree": view["tree"], "merge": view["merge"], "actor": view["actor"], "pull": row["pull"],
                "merge_payload": evidence["payload"], "workers": {w["request"]["id"]: digest(w) for w in self.c.workers.records()},
                "run": digest(self.c.record()), "product": digest(row), "ci": evidence["ci"],
                "files": files, "acceptance": "OPERATOR_CONFIRMED_CURRENT_PROJECT_ACCEPTANCE"}
            if self.c.episode:
                from .accounting_policy import entry
                receipt.update(schema_version=2, lineage={k: v for k, v in entry(subject["state"]).items() if k != "usage"},
                               origin=self.c.source_origin())
            from .personal_episode import same_observation as same_subject
            with locked(self.c.memory.control):
                current_source(product, source_operand, product=True)  # One acceptance handoff, inside the canonical lock.
                product.service._check_stop()
                require(digest(product.record()) == receipt["product"], "Completion Product evidence changed before recording")
                current_ci, current_review = product.completion_ci()
                require(current_ci == receipt["ci"] and digest(current_review) == view["review_receipt"],
                        "Completion CI or review changed before recording")
                if self.c.episode:
                    self.c.episode_fence()
                else:
                    self.c.live()
                require(self.c.quiescent(_observed=subject) and not product.service.unconfirmed_contexts(),
                        "Completion has unresolved process or transport evidence")
                same_subject(subject, self.c.memory.observation())
                accepted_at = self.c.clock()
                require(self.personal.plan["window"]["issued_at"] <= accepted_at < view["expires_at"],
                        "Completion consent expired before recording acceptance")
                if (budget := current_budget()) is not None:
                    budget.check()
                receipt["accepted_at"] = accepted_at
                immutable(path, receipt)
                if _written is not None:
                    _written.append(True)
            return self.accepted(identity)

    @read_operation("track.status", transport=lambda self, **k: k.get("transport") or self.c.transport)
    @with_reads
    @historical_operation
    def status(self, *, transport=None, runtimes=None, _history_capture=None):
        from .personal_episode import settled_guards
        from .discovery import DependencyPlanner, review_subject
        from .discovery_types import Identity, ReadinessReview, Status
        from .guard_types import Attestation
        # A recorded admission/report already requires these COMPLETE facts.
        # Refuse missing evidence before discovery can reopen its old subjects.
        required = [typed(Identity, row["identity"]) for row in self.admission()["completions"]]
        if read_private(self.personal.state / "report.json", optional=True) is not None:
            required.append(typed(Identity, self.link["identity"]))
        links = self.links()
        accepted_ids = tuple(i for i in self.originals if self.accepted(i, _links=links) is not None)
        require(all(i in accepted_ids for i in required), "Required accepted completion fact is unavailable")
        observation = self.current(_accepted=accepted_ids)
        snapshot, completed, receipts = observation.snapshot, {}, {}
        current_issues = {i.identity: i for i in snapshot.issues}
        dispositions = {}
        links = self.links()
        active = []
        for link in links:
            identity = typed(Identity, link["identity"])
            accepted = self.accepted(identity, _links=links)
            require((accepted is not None) == (identity in accepted_ids), "Accepted completion changed during selection")
            personal = load_state(Path(link["directory"]))
            state = personal.memory().inspect()
            require(state["health"] == "SYNCED", "Track M1 history is not synchronized")
            if list(personal.memory().control.glob("network-stop-*.json")):
                raise PersonalBlocked("TRACK_NETWORK_BOUNDARY_UNRESOLVED", "", status="UNKNOWN", subreason="NETWORK_BOUNDARY_UNRESOLVED")
            from .guard import ProgressGuard
            if not all(ProgressGuard(personal.memory()).settled_action(a) for a in state["state"]["execution"]["actions"].values()):
                raise PersonalBlocked("TRACK_EFFECT_UNSETTLED", "", status="PENDING", subreason="UNSETTLED_EFFECT")
            retained_run = read_private(personal.state / "run.json", optional=True)
            cancelled = accepted is None and retained_run is not None and retained_run.get("disposition") is not None
            if cancelled:
                from .personal_runner import PersonalCoordinator
                PersonalCoordinator(personal, transport, None, runtime=(runtimes or {}).get(identity),
                    clock=self.c.clock).quiescent(_observed=state, _historical=True)
            if not cancelled and not (all(g["active"] is None and (g["mode"] == "normal" or accepted is not None
                    and digest(g) == (state["state"]["progress_guard"].get("accounting_continuation") or {}).get("parent_guard"))
                    for g in state["state"]["progress_guard"]["requirements"].values()) if accepted is not None
                    else settled_guards(personal, state["state"])):
                from .personal_storage import guard_observation
                task_id = personal.task_id if personal.intent["kind"] == "ACCOUNTING_EPISODE" else "personal:" + digest({"repository": personal.repository_id, "issue": personal.plan["issue_id"]})
                dispositions = {guard_observation(g, self.c.clock())["disposition"] for g in state["state"]["progress_guard"]["requirements"].values() if key(task_id) in g["tasks"]}
                detail = next((d for d in ("STOP_UNSAFE", "OPERATOR_DECISION_REQUIRED", "EXPIRED_RESERVATION", "FORENSIC_REQUIRED",
                    "ACTIVE_CAMPAIGN", "ACTIVE_RESERVATION") if d in dispositions), "UNSETTLED_GUARD")
                raise PersonalBlocked("TRACK_GUARD_UNSETTLED", "", status="PENDING" if detail in ("ACTIVE_RESERVATION", "ACTIVE_CAMPAIGN") else "BLOCKED", subreason=detail)
            if accepted is not None:
                completed[identity] = accepted
            else:
                journal = read_private(personal.state / "run.json", optional=True)
                disposition = journal.get("disposition") if journal else None
                if disposition is None:
                    active.append(identity)
                else:
                    dispositions[identity] = disposition["kind"]
                    from .personal_runner import PersonalCoordinator
                    fields(disposition, "kind approval contract checkpoint")
                    require(disposition["kind"] in ("CANCELLED", "SUPERSEDED")
                        and disposition["contract"] == digest(typed(Issue, journal["contract"]))
                        and all(read_private(p)["phase"] == "ACCOUNTED" or
                            PersonalCoordinator(personal, transport, None, runtime=(runtimes or {}).get(identity),
                            clock=self.c.clock).workers.settled(read_private(p), _observed=state, _historical=True)
                            for p in (personal.state / "workers").glob("*.json")),
                        "Original cancellation is not settled")
        require(len(active) <= 1, "Only one uncompleted original/window may be active")
        planning_snapshot = replace(snapshot, issues=tuple(i for i in snapshot.issues if i.identity not in completed))
        reviews = []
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
            worker = current.original_approval()
            witnessed = typed(Snapshot, worker["context"]["track_preparation"]["snapshot"])
            if identity in current_issues and current.original_matches(current_issues[identity], allow_closed=True):
                packet = self.archive.packet(prepared["packet"])
                require(prepared["worker"] == worker["request"]["id"] and packet.identity == identity,
                        "Actual current prepared scope provenance differs")
                review = ReadinessReview(identity, packet.goal,
                    tuple(clause.text for clause in packet.clauses if clause.kind == "ACCEPTANCE"),
                    ("personal:prepared-policy:" + packet.policy_digest,), specification="KNOWN", policy="KNOWN",
                    observed_at=snapshot.observed_at, expires_at=personal.plan["window"]["expires_at"])
                subject = review_subject((planning_snapshot,), review)
                evidence = Attestation("worker:" + worker["request"]["id"], "personal-prepared:" + digest(prepared), subject)
                receipts[subject] = evidence
                reviews.append(replace(review, evidence=evidence))

        external, external_authority = self.external_reviews(planning_snapshot)

        class HistoricalAuthority:
            def verify(self, evidence, *, purpose, subject):
                return purpose == "discovery/readiness" and (receipts.get(subject) == evidence or
                    external_authority is not None and external_authority.verify(evidence, purpose=purpose, subject=subject))

        planner = DependencyPlanner(authority=HistoricalAuthority(), clock=self.c.clock)
        merged = {r.identity: r for r in reviews}
        for review in external:
            if review.identity not in completed and (review.identity not in merged or review.identity in current_issues and planner._verified((planning_snapshot,), current_issues[review.identity], review, self.c.clock())):
                # Current authenticated adverse disposition must not disappear
                # behind a historical/prepared positive. Its old fact remains.
                merged[review.identity] = review
        decision_facts = {}
        planned = planner.plan((planning_snapshot,), reviews=tuple(merged.values()), selection=self.selection,
            _decision_facts=decision_facts, _accepted=tuple(typed(Issue, r["original"]["issue"]) for r in completed.values()))
        by_identity = {candidate.identity: candidate for candidate in planned.candidates}
        from .discovery import eligible as current_eligible
        ordered = current_eligible(planned, scope=True)
        eligible, rows = [], []
        display = {i: o.issue for i, o in self.originals.items()}
        display.update(current_issues)
        for identity, issue in sorted(display.items(), key=lambda row: row[1].number):
            candidate = by_identity.get(identity)
            if candidate is None:
                rows.append({"issue": issue.number, "identity": data(identity), "status": "UNKNOWN",
                    "m4_status": "UNKNOWN", "native_blockers": [], "completion": "HISTORICAL" if identity in completed else "NOT_ACCEPTED",
                    "applicability": "REQUIRED_CURRENT_TASK_OBSERVATION_UNAVAILABLE"})
                continue
            blockers = [self.originals[dependency].issue.number if dependency in self.originals else "UNKNOWN"
                for dependency in candidate.prerequisites if by_identity[dependency].status != Status.DONE]
            status = str(candidate.status)
            if identity not in completed and blockers:
                # Display native blocking alongside, not instead of, actual M4
                # semantic readiness. No unreviewed task is called READY.
                status = "BLOCKED_DEPENDENCY"
            if (not active and identity not in completed and identity not in {typed(Identity, r["identity"]) for r in links} and not blockers
                    and candidate in ordered and candidate.issue.state == "open"):
                eligible.append(identity)
            rows.append({"issue": issue.number, "identity": data(identity), "status": dispositions.get(identity, status),
                "m4_status": str(candidate.status), "native_blockers": blockers,
                "completion": "ACCEPTED_COMPLETION_FACT" if identity in completed else "NOT_ACCEPTED",
                "applicability": "CURRENT" if identity in completed else "NOT_ASSESSED"})
        eligible.sort(key=lambda i: next(n for n, c in enumerate(ordered) if c.identity == i))
        next_identity = eligible[0] if eligible else None
        next_blocker = None
        if next_identity in decision_facts["pending"]:
            next_blocker = {"issue": current_issues[next_identity].number,
                "reason": "REQUIRED_CURRENT_SUBJECT_UNAVAILABLE"}
            next_identity = None  # Restoring its own subject can change this winner/disposition.
        if next_identity is not None:
            from .discovery import selection_key
            from .discovery_schema import key as issue_key
            coverage = {c.name: c.status for c in snapshot.coverage}
            known_graph = {c.identity for c in planned.candidates
                if coverage.get("issue:" + issue_key(c.identity) + ":blocked_by") == "COMPLETE"}
            cyclic = decision_facts["cyclic"]
            proof_edges = decision_facts["edges"]
            blocked = set(cyclic) | decision_facts["noncompletion"]
            for identity in by_identity:
                local = decision_facts["local"][identity]
                pending = decision_facts["pending"].get(identity)
                if (identity in decision_facts["excluded"] or local in (Status.READY, Status.NEEDS_SPEC)) and not (
                        pending is not None and pending.completed):
                    blocked.add(identity)
            # Reuse the planner's bounded fixed-point pattern: positive proof
            # reaches each ancestor once; shared unresolved DAGs cannot recurse
            # exponentially and an unsupported cycle supplies no proof base.
            for _ in range(len(by_identity)):
                expanded = blocked | {identity for identity, candidate in by_identity.items()
                    if candidate.observed and any(d in blocked for d in proof_edges[identity])}
                if expanded == blocked:
                    break
                blocked = expanded
            admitted = {typed(Identity, r["identity"]) for r in links} | set(completed)
            selected_key = selection_key(self.selection, current_issues[next_identity])
            for competitor in planned.candidates:
                if (competitor.identity in admitted or not competitor.selected
                        or competitor.identity in self.selection.context
                        or selection_key(self.selection, competitor.issue) >= selected_key):
                    continue
                prefix = "issue:" + issue_key(competitor.identity) + ":"
                known_closed = competitor.issue.state != "open" and all(coverage.get(prefix + name) == "COMPLETE"
                    for name in ("current", "stable"))
                if (known_closed or competitor.status == Status.DONE or competitor.identity in cyclic
                        or competitor.identity in decision_facts["excluded"]
                        or any(d in blocked for d in proof_edges[competitor.identity])):
                    continue  # A concrete exclusion holds despite an independent unknown branch.
                if (not competitor.executable and competitor.status != Status.UNKNOWN
                        and competitor.identity not in decision_facts["pending"]):
                    continue  # Observed unassessed hierarchy is outside executable scope.
                if (not competitor.observed or competitor.identity not in known_graph
                        or competitor.status in (Status.UNKNOWN, Status.BLOCKED_DEPENDENCY)
                        or competitor.identity in decision_facts["pending"]
                        or any(by_identity[d].status != Status.DONE for d in competitor.prerequisites)):
                    # Missing earlier operands can change which task comes first;
                    # later unrelated uncertainty cannot change this decision.
                    next_blocker = {"issue": competitor.issue.number,
                        "reason": "COMPETING_CURRENT_FACTS_UNAVAILABLE", "details": list(competitor.reasons)}
                    next_identity = None
                    break
        if next_identity is not None:
            self.c.selected_readiness(planning_snapshot, current_issues[next_identity], reviews=external, authority=external_authority)
        terminal_complete = all(c.status == Status.DONE for c in planned.candidates if c.selected and c.executable) and any(
            c.selected and c.executable for c in planned.candidates)
        if not active and next_identity is None and next_blocker is None:
            for candidate in planned.candidates:
                if (candidate.selected and not candidate.executable and candidate.identity not in self.selection.context
                        and candidate.identity not in decision_facts["excluded"]
                        and (candidate.status == Status.UNKNOWN or candidate.identity in decision_facts["pending"])):
                    terminal_complete = False
                    next_blocker = {"issue": candidate.issue.number, "reason": "UNRESOLVED_EXECUTABLE_SCOPE",
                        "details": list(candidate.reasons)}
                    break
        return {"status": "ACTIVE_ORIGINAL" if active else "COMPLETE" if terminal_complete
                else "NEXT_SCOPE_REQUIRED" if next_identity else "BLOCKED", "issues": rows,
            "next_issue": current_issues[next_identity].number if next_identity else None,
            "next_blocker": next_blocker,
            "next_admission": "NOT_AUTHORIZED", "native_observed_at": snapshot.observed_at,
            "genuine_runtime_qualification": "NOTRUN"}, observation, completed

    @staticmethod
    def present_status(result, snapshot, completed):
        """Attach display-only native state from the already observed snapshot."""
        from .discovery_schema import key as issue_key
        issues = {i.identity: i for i in snapshot.issues}
        coverage = {c.name: c.status for c in snapshot.coverage}
        rows = []
        for row in result["issues"]:
            identity = typed(Identity, row["identity"])
            issue = issues.get(identity)
            prefix = "issue:" + issue_key(identity) + ":"
            source = None
            if issue is not None and coverage.get(prefix + "stable") == "COMPLETE":
                source = "GITHUB_ISSUE_DETAIL"
            elif issue is not None and prefix + "context" in coverage:
                # Accepted Issues may have only the opening inventory witness.
                source = "GITHUB_ISSUE_INVENTORY"
            native = {"state": issue.state if source else "UNKNOWN", "source": source,
                "observed_at_utc": snapshot.observed_at if source else None}
            if identity in completed and native["state"] == "open":
                native["next_decision"] = "MANUAL_ISSUE_CLOSURE"
            rows.append({**row, "native_issue": native})
        presented = {**result, "issues": rows}
        if result["status"] == "NEXT_SCOPE_REQUIRED":
            presented["next_decision"] = "REVIEW_SUCCESSOR_SCOPE"
        elif result["status"] == "COMPLETE" and any(r["native_issue"].get("next_decision") for r in rows):
            presented["next_decision"] = "MANUAL_ISSUE_CLOSURE"
        return presented

    @staticmethod
    def review_claims(reviews):
        return sorted(({k: v for k, v in data(r).items() if k not in ("evidence", "observed_at", "expires_at")} for r in reviews),
            key=lambda row: digest(row["identity"]))

    def next_reviews(self, snapshot, issue_number):
        from .discovery import relevant_context
        selected = next(i.identity for i in snapshot.issues if i.number == issue_number)
        context = relevant_context((snapshot,), selected, work_policy=self.personal.plan["contract_policy"])
        identities = {typed(Identity, row["contract"]["identity"] if "contract" in row else row["identity"]) for row in context}
        from .discovery import DependencyPlanner
        verifier = DependencyPlanner(authority=self.c.readiness_authority, clock=self.c.clock)
        witnessed = self.current_external_snapshot
        issues = {i.identity: i for i in witnessed.issues}
        return tuple(r for r in getattr(self, "current_external_reviews", ()) if r.identity in identities and r.identity in issues
            and verifier._verified((witnessed,), issues[r.identity], r, self.c.clock()))

    def next_subject(self, snapshot, issue_number, *, completions=None):
        if completions is None:
            completions = {digest(i): digest(r) for i in self.originals if (r := self.accepted(i)) is not None}
        return _next_subject(snapshot, issue_number, self.selection, self.personal.plan["contract_policy"], completions)

    def next_binding(self, capture, view=None):
        if not self.c.episode:
            return {}
        from .personal_history import _reader_binding
        from .accounting_policy import entry
        receipt = self.accepted(typed(Identity, self.link["identity"]))
        require(receipt is not None and receipt["schema_version"] == 2, "Accepted accounting completion required")
        current = self.c.memory.observation()
        relation = entry(current["state"])
        require(relation is not None and receipt["lineage"] == {k:v for k,v in relation.items() if k != "usage"}
                and relation["child_id"] == self.c.task_id
                and relation["generation"] == current["state"]["generation"], "Accepted accounting lineage changed")
        activation = read_private(self.personal.directory / "activation.json")
        require(activation == {"schema_version": 1, "descriptor": digest(self.personal.descriptor),
            "checkpoint": activation["checkpoint"], "relation": digest(receipt["lineage"])},
            "Accepted accounting activation differs")
        git(self.c.memory.store, "merge-base", "--is-ancestor", activation["checkpoint"], receipt["checkpoint"])
        git(self.c.memory.store, "merge-base", "--is-ancestor", receipt["checkpoint"], current["checkpoint"])
        binding = _reader_binding({"historical_basis": {"schema_version": 1,
            "checkpoint": activation["checkpoint"], "relation_digest": digest(receipt["lineage"])}})
        if view is not None:
            require(view["schema_version"] == 2 and all(view.get(k) == v for k, v in binding.items()),
                    "Legacy or changed NEXT reader; observe only")
        return binding

    def next_record(self):
        row = read_private(self.personal.state / "next-intent.json", optional=True)
        if row is not None:
            _require_next_record(row, self.link, self.selection, self.personal.plan["contract_policy"],
                                 episode=self.c.episode)
        return row

    @staticmethod
    def _require_successor_owner(child, observed, *, attached):
        require(observed is not None and observed["health"] == "SYNCED" and observed["local_owner"]
                and observed["state"]["generation"] == 1,
                "Reconcile the original successor M1 owner/state; do not reenroll")
        if not attached:
            require(observed["state"]["revision"] == 2 and not observed["tasks"]
                    and observed["state"]["execution"].get("personal_grant") is None
                    and not observed["inbox_count"] and not (child.state / "run.json").exists(),
                    "Reconcile work before attachment; NEXT requires the unstarted first claim")

    def _successor_link(self, view):
        plan = view["plan"]
        return {"schema_version": 1, "root": str(self.root), "index": view["index"],
            "identity": view["original"]["identity"], "directory": plan["effects"]["directory"],
            "setup": approval(plan), "snapshot": digest(view["snapshot"]), "parent": view["parent"]}

    def _require_successor_admission(self, view, admission, *, pending=None):
        from .personal_track_preparation import admitted_policy
        source, claims = admitted_policy(view, admission.get("policy_snapshot"), pending=pending)
        require(digest(admission) == digest(successor_admission(self.root, view, source, claims)),
                "Successor admission differs from the original NEXT handoff")

    def _successor_attached(self, view, expected, child, observed):
        """Check shared destinations even when setup has not created a directory yet."""
        name = digest(expected["identity"]) + ".json"
        shared = read_private(self.root / "links" / name, optional=True)
        enrolled = child is not None and child.intent["phase"] == "ENROLLED"
        if child is not None:
            admitted = child.admission_plan if child.intent["kind"] == "PERSONAL" else child.plan
            require(digest(admitted) == digest(view["plan"]) and child.intent["approval"] == expected["setup"],
                    "Next enrollment differs from durable intent")
            if enrolled:
                require_track_setup(child, expected)
                self._require_successor_owner(child, observed, attached=shared is not None)
            else:
                require(not (child.state / "run.json").exists(), "Execution before full attachment requires explicit reconciliation")
        if shared is None:
            for folder in ("observations", "admissions", "links"):
                private_directory(self.root / folder, missing=True)
            identity = typed(Identity, expected["identity"])
            self.archive.require_freezable(typed(Snapshot, view["snapshot"]), identity,
                                           first_witness=identity not in self.originals)
            seed = read_private(self.root / "observations" / (expected["snapshot"] + ".json"), optional=True)
            require(seed is None or digest(seed) == expected["snapshot"], "Conflicting successor observation")
            admission = read_private(self.root / "admissions" / name, optional=True)
            if admission is not None:
                require(enrolled and seed is not None, "Successor admission lacks its original setup or observation")
                self._require_successor_admission(view, admission, pending=child)
            if child is not None and "track_binding" in child.intent:
                binding = digest([expected, admission]) if admission is not None else successor_binding(expected, view)
                require(binding == child.intent["track_binding"], "Retained NEXT binding differs before transfer")
        else:
            require(enrolled and digest(shared) == digest(expected), "Conflicting successor attachment; no adoption")
        return shared is not None

    def successor(self, view):
        """Inspect setup AND attachment, not merely personal.json presence."""
        expected = self._successor_link(view)
        directory = Path(expected["directory"])
        child = observed = None
        if (directory / "personal.json").exists():
            child, observed = load_with_observation(directory)
            if child.intent["phase"] == "PREPARED":
                require_prepared_coordination(child, expected)
        if self._successor_attached(view, expected, child, observed):
            from .personal_runner import PersonalCoordinator
            inspector = PersonalCoordinator(child, None, None, clock=self.c.clock)
            require(inspector.track is not None, "Restore the original local Track link")
            inspector.track.require_attachment(_next_view=view)
            return child, True
        return child, False

    def next_directory(self, number):
        """Locate a window only. Current membership and identity are checked by NEXT."""
        retained = self.next_record()
        if retained is not None:
            plan = retained["view"]["plan"]
            require(number == plan["issue"], "Resume only the original next Issue")
            return Path(plan["effects"]["directory"])
        selected = [i for i, original in self.originals.items() if original.issue.number == number]
        if not selected:  # A new member need not have a registration witness.
            selected = [i.identity for i in self.current().snapshot.issues if i.number == number]
        require(len(selected) == 1, "Next stable Issue identity must be currently observed")
        return self.root / "windows" / digest(selected[0])

    def require_report(self, product, transport=None, *, local_only=False):
        from .personal_report import PersonalReport
        report = PersonalReport.for_next(self.c, transport=transport or getattr(product, "transport", None))
        if local_only:
            report.report_record()  # Detect local damage, never certify settlement.
        else:
            return report, report.require_settled()

    def _next_choices(self, choices, retained):
        require(type(choices) is PersonalChoices, "Typed explicit next choices required")
        from .personal_ci import github_ci_required
        require(choices.github_ci is None or type(choices.github_ci) is bool, "Select a boolean successor CI policy")
        if choices.github_ci is None:
            choices = replace(choices, github_ci=github_ci_required(self.personal.plan))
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
        return choices

    def check_next_source(self, checkout, base):
        """Both proposal routes require the exact native default commit locally."""
        from .errors import GitError
        root = Path(self.personal.plan["checkout"]["path"])
        try:
            resolved = value(root, "rev-parse", "--verify", base + "^{commit}")
        except GitError as error:
            raise PersonalBlocked("NEXT_BASE_UNAVAILABLE", "Synchronize the project's owned source to its actual native default/base commit, then obtain a fresh next proposal; ADP does not fetch objects.", cause=error) from error
        require(resolved == checkout["head"] == base
                and checkout["ref"] == "refs/heads/" + self.personal.plan["repository"]["default_branch"],
                "Select the clean current native default/base source; tree equivalence is insufficient")

    def _check_release_source(self, view):
        """The REPORT read can straddle a selected Issue, direct edge or default ref change."""
        from .discovery import selected_member, selection_key
        from .discovery_schema import contract_changes
        from .discovery_types import Repository, Target
        from .personal_discovery import PersonalGitHubDiscoveryAdapter
        plan = view["plan"]
        reader = PersonalGitHubDiscoveryAdapter(plan["repository"]["name"], self.c.transport)
        approved = typed(Issue, view["original"])
        current = reader.refresh_issue(approved, typed(Repository, view["snapshot"]["repository"]))
        if current is None or current.state != "open":
            raise PersonalBlocked("WORK_CONTRACT_CHANGED", "Selected Issue changed before NEXT release.")
        reviews = (typed(ReadinessReview, r) for r in view["readiness_reviews"])
        policy = self.contract_policy(approved.identity, reviews, admission=plan)
        member = selected_member(self.selection, current)
        if (member is None or policy["governing_assignees"] and not current.assignees_observed
                or (policy["governing_labels"] or self.selection.order == "PRIORITY_LABELS") and not current.labels_observed):
            raise PersonalBlocked("SELECTOR_OBSERVATION_INCOMPLETE", "Required selected Issue fields are unavailable.")
        if (not member or selection_key(self.selection, current) != selection_key(self.selection, approved)
                or current != approved and contract_changes(approved, current, **policy)):
            raise PersonalBlocked("WORK_CONTRACT_CHANGED", "Selected Issue membership, priority or governing fields changed.")
        expected = {typed(Target, edge["target"]) for edge in plan["native_prerequisites"]}
        if reader.direct_blockers(plan["issue"]) != expected:
            raise PersonalBlocked("WORK_CONTRACT_CHANGED", "Current direct blockers changed before NEXT release.")
        if self.native_base(self.c, current=True) != plan["checkout"]["head"]:
            raise PersonalBlocked("NEXT_BASE_UNAVAILABLE", "Restore the approved native base before NEXT release.")

    def _check_setup_window(self, setup, *, admitted):
        # Execution expiry does not revoke safe attachment. An accounting
        # episode has explicit limits on both its own authority and NEXT.
        if self.c.episode:
            self.c.episode_fence()
        token_parts(setup, self.c.clock(), admitted=self.c.recoverable() or (admitted and not self.c.episode))

    def _next_plan(self, observation, choices, approved, *, admitted=False):
        p = self.personal.plan
        self.check_next_source(observation.checkout, self.native_base(self.c, current=True))
        from .discovery import classify_pulls
        selected = next(i for i in observation.snapshot.issues if i.number == choices.issue)
        if any(kind in ("ACTIVE_WORK", "UNVERIFIED") for _, kind in classify_pulls(selected, observation.snapshot)):
            raise PersonalBlocked("ACTIVE_PR_RECONCILIATION_REQUIRED", "Resolve the current linked PR before NEXT.")
        expected_directory = self.root / "windows" / digest(selected.identity)
        require(choices.directory == expected_directory, "Next window has one immutable deterministic evidence destination")
        contract = None
        if self.c.recoverable():
            choices = replace(choices,recoverable_execution=True)
            contract = {**p['execution_semantics'], 'task_ms':choices.seconds * 1000}
        return plan_personal(observation, p["owner"], choices, approved=approved,
            ci_transport=self.c.ci_transport, clock=self.c.clock,_execution_contract=contract,
            _admitted=admitted or (self.c.recoverable() and approved is not None))

    @staticmethod
    def _require_next_owner(parent):
        require(parent["health"] == "SYNCED" and parent["local_owner"] and parent["inbox_count"] == 0
                and all(t.get("execution_clock", {}).get("open") is None for t in parent["tasks"].values()),
                "Handoff requires the current synchronized owner without active work")

    def _next_status(self, product, transport, capture):
        try:
            return self.status(transport=transport or getattr(product, "transport", None), _history_capture=capture)
        except PersonalBlocked as error:
            # Preserve the specific REPORT recovery evidence when an unfinished
            # effect would otherwise be reported only as a generic Track stop.
            if (error.reason in ("TRACK_EFFECT_UNSETTLED", "TRACK_GUARD_UNSETTLED")
                    and self.c.memory.observation()["local_owner"]
                    and self.accepted(typed(Identity, self.link["identity"])) is not None):
                self.require_report(product, transport)
            raise

    def _check_retained(self, product, choices, retained, transport):
        """Reobserve mutable selection after persistence, including on a cold replay."""
        view = retained["view"]
        require(not self.c.episode or view["schema_version"] == 2, "Legacy NEXT is observation-only")
        self._check_setup_window(retained["setup"], admitted=True)
        capture = {} if self.c.episode else None
        current, observation, completed = self._next_status(product, transport, capture)
        self.next_binding(capture, view)
        completions = {digest(i): digest(r) for i, r in completed.items()}
        require(current["status"] == "NEXT_SCOPE_REQUIRED" and current["next_issue"] == choices.issue
                and completions == view["completions"]
                and self.next_subject(observation.snapshot, choices.issue, completions=completions)
                == self.next_subject(typed(Snapshot, view["snapshot"]), choices.issue, completions=completions),
                "Original next-intent observations changed")
        require(self.review_claims(self.next_reviews(observation.snapshot, choices.issue)) ==
                self.review_claims(tuple(typed(ReadinessReview, r) for r in view["readiness_reviews"])),
                "Current independently assessed prerequisite claims changed")
        parent = self.c.memory.observation()
        require(parent["state"]["generation"] == view["parent_generation"], "Previous generation changed")
        if parent["local_owner"]:
            self._require_next_owner(parent)
            require(parent["checkpoint"] == view["parent_checkpoint"], "Previous window changed before release")
            # Durable NEXT consent admits this exact setup before a child marker exists.
            self._next_plan(observation, choices, retained["setup"], admitted=not self.c.episode)
        else:
            require(parent["state"]["owner"] is None, "Previous owner is uncertain")
            require(self.native_base(self.c, current=True) == view["plan"]["checkout"]["head"],
                    "Current native base changed before next admission")
        return parent, completed

    @read_operation("track.next_preview", transport=lambda self, product, choices, **k: self.c.transport)
    @with_reads
    @historical_operation
    def next_preview(self, product, choices, *, approved=None, _report_transport=None):
        retained = self.next_record()
        choices = self._next_choices(choices, retained)
        if retained is not None:
            plan = retained["view"]["plan"]
            child, complete = self.successor(retained["view"])
            if complete:
                return {"status": "NEXT_ALREADY_ENROLLED", "next_decision": "RECONNECT_ORIGINAL_SUCCESSOR",
                    "result": {"plan": plan, "original": retained["view"]["original"],
                    "snapshot": retained["view"]["snapshot"], "completions": retained["view"]["completions"],
                    "recovery": "Reconnect to the original next directory/window; no new authority or budget."},
                    "approval": None, "setup_approval": None}
            parent, completed = self._check_retained(product, choices, retained, _report_transport)
            if parent["local_owner"] and typed(Identity, self.link["identity"]) in completed:
                self.require_report(product, _report_transport)
            return {"status": "NEXT_PROPOSED_RETAINED", "next_decision": "REVIEW_SUCCESSOR_SCOPE",
                "result": retained["view"],
                "approval": retained["approval"], "setup_approval": retained["setup"]}
        require(self.selection is not None and len(self.links()) < self.selection.maximum_tasks,
                "Finite admitted task count exhausted; no new successor authority")
        capture = {} if self.c.episode else None
        state, observation, completed = self._next_status(product, _report_transport, capture)
        require(state["status"] == "NEXT_SCOPE_REQUIRED" and state["next_issue"] == choices.issue,
                "The current first eligible Issue needs its exact scope/window")
        plan, original, docs = self._next_plan(observation, choices, approved)
        if typed(Identity, self.link["identity"]) in completed:
            self.require_report(product, _report_transport)
        checkpoint = self.c.memory.observation()
        self._require_next_owner(checkpoint)
        view = {"schema_version": 2 if self.c.episode else 1, "index": self.link["index"], "parent": self.link["identity"],
            "parent_checkpoint": checkpoint["checkpoint"], "parent_generation": checkpoint["state"]["generation"],
            "completions": {digest(i): digest(r) for i, r in completed.items()}, "plan": plan,
            "snapshot": data(observation.snapshot), "original": original, "governance": docs,
            "readiness_reviews": [data(r) for r in self.next_reviews(observation.snapshot, choices.issue)]}
        # Actual observation time is retained, but it grants no scope/authority;
        # repeating the same complete GET contents cannot change the consent.
        view.update(self.next_binding(capture))
        _, attached = self.successor(view)
        require(not attached, "A new successor cannot adopt an existing attachment")
        binding = _next_consent(view, self.selection, self.personal.plan["contract_policy"])
        return {"status": "NEXT_PROPOSED", "next_decision": "REVIEW_SUCCESSOR_SCOPE", "result": view,
            "approval": ("personal-next2:" if self.c.episode else "personal-next:") + digest(binding), "setup_approval": approval(plan)}

    def require_release_destination(self, retained):
        """Check the approved destination inside the releasing parent's invocation."""
        from .personal_enrollment import require_private_destination
        require(digest(self.next_record()) == digest(retained), "Original NEXT consent changed before release")
        view = retained["view"]
        expected = self._successor_link(view)
        existing, observed = require_private_destination(view["plan"]["effects"], retained["setup"], track_link=expected)
        require(not self._successor_attached(view, expected, existing, observed),
                "Reconnect the already attached successor without another handoff")
        self._check_setup_window(retained["setup"], admitted=True)
        current_budget().check()

    @read_operation("track.next", transport=lambda self, product, choices, **k: self.c.transport)
    @with_reads
    @historical_operation
    def next(self, product, choices, *, reviewed, setup_approval, authorized, _report_transport=None):
        require(authorized is True and type(choices) is PersonalChoices,
                "Separately approve exactly this new original task, local setup and finite scope/window")
        path = self.personal.state / "next-intent.json"
        with locked(self.root):
            retained = self.next_record()
            fresh = retained is None
            if fresh:
                proposal = self.next_preview(product, choices, approved=setup_approval, _report_transport=_report_transport)
                retained = {"view": proposal["result"], "approval": proposal["approval"], "setup": proposal["setup_approval"]}
            choices = self._next_choices(choices, retained)
            require(retained["approval"] == reviewed and retained["setup"] == setup_approval,
                    "Approve the exact next intent, source, scope and window")
            view = retained["view"]
            if fresh:
                # The last REPORT read can outlive a fresh legacy setup window.
                current_budget().check()
                self._check_setup_window(setup_approval, admitted=False)
                immutable(path, retained)
            child, complete = self.successor(view)
            if complete:
                return {"status": "NEXT_ALREADY_ENROLLED", "next_decision": "RECONNECT_ORIGINAL_SUCCESSOR",
                    "issue": child.plan["issue"],
                    "directory": str(child.directory), "source": child.plan["checkout"]["head"],
                    "scope": child.plan["paths"], "window": child.plan["window"],
                    "execution": "NOT_REPEATED", "runtime_qualification": "NOTRUN"}
            parent, completed = self._check_retained(product, choices, retained, _report_transport)
            if parent["local_owner"]:
                if typed(Identity, self.link["identity"]) in completed:
                    with invocation_lock(self.c.memory.control, memory=self.c.memory):
                        report, witness = self.require_report(product, _report_transport)
                        self._check_release_source(view)
                        from .enrollment import local_checkout
                        from .personal_enrollment import require_feature_destination
                        checkout = view["plan"]["checkout"]
                        root = Path(checkout["path"])
                        require(local_checkout(root, checkout["remote"]) == checkout
                                and not value(root, "status", "--porcelain", "--untracked-files=all"),
                                "Current NEXT checkout changed before release")
                        feature = view["plan"]["feature"]
                        require_feature_destination(root, Path(feature["workspace"]), feature["branch"])
                        current_parent = report.c.live() if self.c.episode else report.c.factual()
                        report.require_unchanged(witness, current_parent)
                        self._require_next_owner(current_parent)
                        require(current_parent["checkpoint"] == parent["checkpoint"], "Handoff changed")
                        self.require_release_destination(retained)
                        self.c.memory.handoff()
                else:
                    _, token = self.c.invocation("handoff")
                    self.c.run(reviewed=token, authorized=True, operation="handoff", _next=retained)
                # A cold, already-released replay checked this ref in _check_retained.
                require(self.native_base(self.c, current=True) == view["plan"]["checkout"]["head"],
                        "Current native base changed after previous owner release")
            plan = view["plan"]
            if self.c.episode:
                # Handoff is a permitted canonical transition, not permission
                # to reinterpret the historical reader or next intent.
                self.next_binding(None, view)
                self._check_setup_window(setup_approval, admitted=True)
            require(len(self.links()) < self.selection.maximum_tasks, "Finite admitted task count exhausted")
            identity = typed(Identity, view["original"]["identity"])
            self.archive.freeze(typed(Snapshot, view["snapshot"]), identity, first_witness=identity not in self.originals)
            link = self._successor_link(view)
            content(self.root / "observations", view["snapshot"])
            personal = apply_personal(plan, view["original"], view["governance"], approved=setup_approval,
                authorized=True, transport=self.c.transport, ci_transport=self.c.ci_transport, clock=self.c.clock,
                _track_link=link, _next_record=retained)
            from .personal_runner import PersonalCoordinator
            from .personal_track_preparation import unsigned_policy
            c = PersonalCoordinator(personal, None, None, clock=self.c.clock)
            _, source, claims = unsigned_policy(c)
            expected = successor_admission(self.root, view, source, claims)
            if "track_binding" in personal.intent:
                require(personal.intent["track_binding"] == digest([link, expected]), "Original NEXT binding changed")

            def require_unstarted_child():
                _setup_identity(personal)
                require_track_setup(personal, link)
                self._require_successor_owner(personal, c.memory.inspect(), attached=False)
                require(digest(read_private(self.root / "observations" / (link["snapshot"] + ".json"))) == link["snapshot"],
                        "Conflicting successor observation")

            # Setup and policy can outlive a pre-release observation. A new
            # admission is itself a durable interruption point before the link.
            admission = self.root / "admissions" / (digest(link["identity"]) + ".json")
            if not admission.exists():
                require_unstarted_child()
            immutable(admission, expected)
            require_unstarted_child()
            require(digest(read_private(admission)) == digest(expected),
                    "Successor admission changed before sharing the link")
            immutable(self.root / "links" / (digest(link["identity"]) + ".json"), link)
            return {"status": "NEXT_ENROLLED_SCOPE_REVIEW_REQUIRED", "next_decision": "REVIEW_RUN_PREVIEW",
                "issue": plan["issue"],
                "directory": str(personal.directory), "source": plan["checkout"]["head"],
                "scope": plan["paths"], "window": plan["window"], "execution": "NOT_STARTED",
                "runtime_qualification": "NOTRUN"}
