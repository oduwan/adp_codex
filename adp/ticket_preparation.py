"""Freeze original scope, assess conserved proposals and admit read-only packets.

This independent #22 slice has no worker, Git, CI, issue-edit, PR, merge or
report executor. M1/M2/M5 execution is not replaced by an additional journal.
"""
from __future__ import annotations

import os
import stat
import time
from dataclasses import replace
from itertools import islice
from pathlib import Path

from .config import safe_path
from .discovery import DependencyPlanner
from .discovery_schema import (compact, digest, exact, json_value, key, text, typed,
    validate_identity, validate_issue, validate_repository, validate_snapshot, contract_authors)
from .discovery_types import Identity, Status
from .execution_privacy import credential_shaped
from .guard_types import Attestation, data
from .policy import PolicyProvider
from .policy_schema import product_path
from .runtime_limits import causal_require
from .schema import KEY, encode, integer, require, string
from .storage import atomic, locked, mkdir_private, observing, setup_lock_info
from .ticket_types import (ChangeKind, Clause, CodexPacket, OriginalScope, OriginalTicket,
    PreparationResult, PreparationReview, Proposal, ScopeAdditionApproval)

MAX_ARTIFACT = 1024 * 1024
MAX_ARTIFACTS = 64
MAX_ARCHIVE = 16 * 1024 * 1024
MAX_REVIEW_SECONDS = 3600
ORIGINAL = "ticket-original:"
PACKET = "ticket-packet:"
PREPARATION = "ticket-preparation:"


def _hash(value):
    return digest(value)


def _receipt(evidence, authority, purpose, subject, excluded=()):
    if type(evidence) is not Attestation or authority is None:
        return False
    string(evidence.reviewer, 128)
    string(evidence.reference, 512)
    return (evidence.subject == subject and evidence.reviewer not in excluded
            and authority.verify(evidence, purpose=purpose, subject=subject) is True)


def _fresh(start, end, now):
    integer(start)
    integer(end)
    return start <= now <= end and 0 < end - start <= MAX_REVIEW_SECONDS


def _clauses(values):
    require(type(values) is tuple and 1 <= len(values) <= 64, "Bounded original clauses required")
    compact(tuple(c.id for c in values), 64, 128)
    for clause in values:
        require(type(clause) is Clause and clause.kind in
                {"OBJECTIVE", "ACCEPTANCE", "INTERFACE", "CHECK", "DEPENDENCY"}, "Unknown scope clause")
        string(clause.text, 2048)


def _paths(values):
    compact(values, 32, 240)
    for path in values:
        product_path(path)


def _identities(values):
    require(type(values) is tuple and len(values) <= 64 and len(set(values)) == len(values), "Invalid dependency identities")
    for value in values:
        validate_identity(value)


def original_scope_subject(scope: OriginalScope) -> str:
    require(type(scope) is OriginalScope, "Expected original scope interpretation")
    return _hash({"domain": "ticket/original-scope", "scope": data(replace(scope, evidence=None))})


def change_digest(change) -> str:
    return _hash({"domain": "ticket/change", "change": data(change)})


def addition_subject(approval: ScopeAdditionApproval) -> str:
    require(type(approval) is ScopeAdditionApproval, "Expected specific external scope approval")
    return _hash({"domain": "ticket/scope-addition", "approval": data(replace(approval, evidence=None))})


def preparation_subject(original, scope, proposal, review, track) -> str:
    """Bind original, complete diff/interpretation, policy and actual M4 context."""
    return _hash({"domain": "ticket/preparation", "original": data(original),
        "scope": data(scope), "proposal": data(proposal),
        "review": data(replace(review, evidence=None)), "track": data(track)})


def preparation_fields(scope, proposal, review, additions, track, subject):
    """The wire envelope shared by admission sizing and exact preparation."""
    return {"schema_version": 1, "original_reference": scope["original_reference"],
        "scope": scope, "proposal": proposal, "review": review, "additions": additions,
        "track": track, "subject": subject}


def preparation_value(original, scope, proposal, review, additions, track):
    return preparation_fields(data(scope), data(proposal), data(review), [data(a) for a in additions],
        data(track), preparation_subject(original, scope, proposal, review, track))


def preparation_reference(value):
    return PREPARATION + _hash(value)


def prepared_packet(original, scope, proposal, candidate, source, subject, reference, material):
    clauses, paths, checks, dependencies = material
    return CodexPacket(candidate.identity, scope.original_reference, original.issue.revision,
        candidate.issue.revision, candidate.repository, source.source_ref, source.revision,
        proposal.policy_digest, subject, reference, scope.goal, clauses, paths, checks, dependencies,
        proposal.parts, proposal.instructions, proposal.exit_conditions)


class TicketArchive:
    """Private immutable evidence, never canonical coordination or authority.

    The first observed version for an identity cannot be overwritten. An external
    verifier must still authenticate that this was the originally admitted scope;
    creating another directory is not a way to obtain scope authorization.
    """
    def __init__(self, directory: Path, *, protected_roots: tuple[Path, ...]):
        require(type(protected_roots) is tuple and protected_roots, "Explicit protected product/memory roots required")
        self.directory = safe_path(directory)
        for root in protected_roots:
            root = safe_path(root)
            require(not self.directory.is_relative_to(root) and not root.is_relative_to(self.directory),
                    "Ticket evidence must be outside product and memory roots")
        mkdir_private(self.directory, parents=True, exist_ok=True)
        self._directory()

    def _directory(self):
        info = safe_path(self.directory).stat()
        require(stat.S_ISDIR(info.st_mode) and info.st_uid == os.geteuid()
                and stat.S_IMODE(info.st_mode) == 0o700, "Private owned ticket evidence directory required")

    def _read(self, path):
        self._directory()
        info = safe_path(path).stat()
        require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and info.st_uid == os.geteuid()
                and stat.S_IMODE(info.st_mode) == 0o600 and info.st_size <= MAX_ARTIFACT,
                "Unsafe private ticket artifact")
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        try:
            actual = os.fstat(fd)
            require(stat.S_ISREG(actual.st_mode) and actual.st_nlink == 1 and actual.st_uid == os.geteuid()
                    and stat.S_IMODE(actual.st_mode) == 0o600 and actual.st_size <= MAX_ARTIFACT,
                    "Unsafe opened private ticket artifact")
            raw = os.read(fd, MAX_ARTIFACT + 1)
            require(len(raw) == actual.st_size <= MAX_ARTIFACT, "Truncated or oversized private ticket artifact")
            return raw
        finally:
            os.close(fd)

    @staticmethod
    def _capacity(count, size):
        causal_require(count <= MAX_ARTIFACTS, "Ticket evidence file capacity exhausted",
            reason="TICKET_FILE_CAPACITY_EXHAUSTED", phase="ADMISSION", invariant="RESOURCE_BINDING")
        causal_require(size <= MAX_ARCHIVE, "Ticket evidence byte capacity exhausted",
            reason="TICKET_BYTE_CAPACITY_EXHAUSTED", phase="ADMISSION", invariant="RESOURCE_BINDING")

    def _paths(self):
        with os.scandir(self.directory) as entries:
            files = (self.directory / entry.name for entry in entries if entry.name != "lock")
            return tuple(islice(files, MAX_ARTIFACTS + 1))

    def _preflight(self, additions):
        """Bound the scan even for an overfull archive. Charge only missing records."""
        existing = self._paths()
        missing = {path: raw for path, raw in additions.items() if path not in existing}
        count = len(existing) + len(missing)
        size = sum(map(len, missing.values()))
        self._capacity(count, size)
        for path in existing:
            raw = self._read(path)
            if path in additions:
                require(raw == additions[path], "Immutable ticket evidence differs")
            size += len(raw)
            self._capacity(count, size)
        return missing, count, size

    @staticmethod
    def _put(missing):
        """Only after preflighting all destinations under the same exclusive lock."""
        for path, raw in missing.items():
            atomic(path, raw, replace=False)

    def require_freezable(self, snapshot, identity: Identity, *, first_witness=False):
        """Observe the complete freeze without creating a lock or reserving capacity."""
        with observing(self.directory) as available:
            require(available, "Ticket evidence archive is busy")
            _, additions = self._freeze_inputs(snapshot, identity, first_witness=first_witness)
            self._preflight(additions)

    def _freeze_inputs(self, snapshot, identity: Identity, *, first_witness):
        self._directory()
        setup_lock_info(self.directory)
        validate_snapshot(snapshot)
        validate_identity(identity)
        matches = tuple(i for i in snapshot.issues if i.identity == identity)
        require(len(matches) == 1, "Original ticket must be uniquely observed")
        original = OriginalTicket(snapshot.repository, matches[0], snapshot.observed_at)
        return self.original_reference(original), self._witnesses(original, first_witness=first_witness)

    def _witnesses(self, original, *, first_witness=False):
        identity = original.issue.identity
        value = data(original)
        baseline = self.directory / ("baseline-" + key(identity) + ".json")
        present = baseline.exists()
        if present:
            saved = json_value(self._read(baseline), MAX_ARTIFACT)
            require(saved["issue"]["identity"] == value["issue"]["identity"]
                    and saved["repository"]["id"] == value["repository"]["id"], "Witness identity changed")
            if first_witness and _hash(saved) != _hash(value):
                # Only this exact baseline can still await its content copy.
                # A prior observation must already resolve to the original issue.
                require(digest(saved["issue"]) == digest(value["issue"]) and self.frozen_reference(identity) is not None,
                        "Retain the original admitted ticket witness")
        raw = encode(value, MAX_ARTIFACT)
        content = self.directory / ("original-" + _hash(value) + ".json")
        # A previous baseline is an identity index, never a new version's destination.
        return {content: raw} if present else {baseline: raw, content: raw}

    def freeze(self, snapshot, identity: Identity, *, first_witness=False) -> str:
        with locked(self.directory):
            reference, additions = self._freeze_inputs(snapshot, identity, first_witness=first_witness)
            missing, _, _ = self._preflight(additions)
            self._put(missing)
        return reference

    @staticmethod
    def smallest(options, fields):
        """Compare only the varying wire fields, before taking the archive lock."""
        return min(options, key=lambda option: len(encode(fields(option), MAX_ARCHIVE)))

    def admit_scope(self, originals, outputs, *, write=False):
        """A fresh request's attestation and its dependent packet cannot preexist."""
        minimum = sum(len(encode(fields, MAX_ARTIFACT)) for fields in outputs)

        def check():
            self._directory()
            setup_lock_info(self.directory)
            additions = {}
            for original in originals:
                additions.update(self._witnesses(original))
            missing, count, size = self._preflight(additions)
            self._capacity(count + len(outputs), size + minimum)
            return missing

        with observing(self.directory) as available:
            require(available, "Ticket evidence archive is busy")
            if not write:
                check()
                return
        with locked(self.directory):
            self._put(check())

    def original(self, reference: str) -> OriginalTicket:
        require(type(reference) is str and reference.startswith(ORIGINAL)
                and KEY.fullmatch(reference[len(ORIGINAL):]), "Invalid opaque original reference")
        fingerprint = reference[len(ORIGINAL):]
        value = json_value(self._read(self.directory / ("original-" + fingerprint + ".json")), MAX_ARTIFACT)
        require(_hash(value) == fingerprint, "Original evidence hash mismatch")
        original = typed(OriginalTicket, value)
        require(original.schema_version == 1, "Unsupported original ticket schema")
        validate_repository(original.repository)
        validate_issue(original.issue, original.repository)
        integer(original.observed_at)
        baseline = json_value(self._read(self.directory / ("baseline-" + key(original.issue.identity) + ".json")), MAX_ARTIFACT)
        require(baseline["issue"]["identity"] == value["issue"]["identity"]
                and baseline["repository"]["id"] == value["repository"]["id"], "Original identity baseline differs")
        return original

    @staticmethod
    def original_reference(original):
        return ORIGINAL + _hash(data(original))

    def reference(self, original):
        """An exact immutable version, distinct from the first identity witness."""
        reference = self.original_reference(original)
        require(self.original(reference) == original, "Exact task-version witness is unavailable")
        return reference

    def frozen_reference(self, identity: Identity):
        """Read the first observation without replacing it on refresh."""
        validate_identity(identity)
        baseline = self.directory / ("baseline-" + key(identity) + ".json")
        if not baseline.exists():
            return None
        value = json_value(self._read(baseline), MAX_ARTIFACT)
        reference = ORIGINAL + _hash(value)
        require(self.original(reference).issue.identity == identity, "Frozen identity differs")
        return reference

    def save_packet(self, packet: CodexPacket) -> str:
        return PACKET + self._save("packet-", data(packet))

    def save_prepared(self, value, packet: CodexPacket) -> str:
        self._require_preparation(value)
        return PACKET + self._save("packet-", data(packet), preparation=value)

    def _save(self, prefix, value, *, preparation=None):
        additions = {}
        if preparation is not None:
            identity = _hash(preparation)
            require(value["preparation_reference"] == PREPARATION + identity, "Packet and preparation identities differ")
            additions[self.directory / ("preparation-" + identity + ".json")] = encode(preparation, MAX_ARTIFACT)
        fingerprint = _hash(value)
        additions[self.directory / (prefix + fingerprint + ".json")] = encode(value, MAX_ARTIFACT)
        with locked(self.directory):
            missing, _, _ = self._preflight(additions)
            self._put(missing)
        return fingerprint

    def packet(self, reference):
        """Read an immutable packet; consumers must authenticate its preparation."""
        require(type(reference) is str and reference.startswith(PACKET)
                and KEY.fullmatch(reference[len(PACKET):]), "Invalid private packet reference")
        fingerprint = reference[len(PACKET):]
        value = json_value(self._read(self.directory / ("packet-" + fingerprint + ".json")), MAX_ARTIFACT)
        require(_hash(value) == fingerprint, "Packet evidence hash mismatch")
        packet = typed(CodexPacket, value)
        require(packet.schema_version == 1 and packet.execution_authority == "UNKNOWN", "Unsupported preparation packet")
        return packet

    def save_preparation(self, original, scope, proposal, review, additions, track):
        value = preparation_value(original, scope, proposal, review, additions, track)
        self._require_preparation(value)
        return PREPARATION + self._save("preparation-", value)

    def preparation_for(self, reviewer):
        """Locate an interrupted write by the original request, never by recency."""
        found = None
        with observing(self.directory) as available:
            require(available, "Ticket evidence archive is busy")
            paths = self._paths()
            self._capacity(len(paths), 0)
            for path in paths:
                if path.name.startswith("preparation-") and path.suffix == ".json":
                    reference = PREPARATION + path.stem.removeprefix("preparation-")
                    value = self.preparation(reference)
                    review = typed(PreparationReview, value["review"])
                    if review.evidence is not None and review.evidence.reviewer == reviewer:
                        require(found is None, "Ambiguous interrupted preparation")
                        found = reference, value
        return found

    def preparation(self, reference):
        require(type(reference) is str and reference.startswith(PREPARATION)
                and KEY.fullmatch(reference[len(PREPARATION):]), "Invalid private preparation reference")
        fingerprint = reference[len(PREPARATION):]
        value = json_value(self._read(self.directory / ("preparation-" + fingerprint + ".json")), MAX_ARTIFACT)
        require(_hash(value) == fingerprint, "Preparation evidence hash mismatch")
        self._require_preparation(value)
        return value

    @staticmethod
    def _require_preparation(value):
        require(type(value) is dict and set(value) == {"schema_version", "original_reference", "scope", "proposal",
                "review", "additions", "track", "subject"}
                and type(value["schema_version"]) is int and value["schema_version"] == 1
                and type(value["additions"]) is list and len(value["additions"]) <= 16,
                "Invalid private preparation schema")
        typed(tuple[ScopeAdditionApproval, ...], value["additions"])


def validate_proposal(original, scope, proposal):
    """Structural conservation supplements independent semantic scope review."""
    require(type(scope) is OriginalScope and type(proposal) is Proposal, "Expected typed preparation inputs")
    typed(OriginalScope, data(scope))
    typed(Proposal, data(proposal))
    require(scope.original_reference == proposal.original_reference, "Foreign original scope")
    string(scope.goal, 2048)
    _clauses(scope.clauses)
    require(any(c.kind == "OBJECTIVE" for c in scope.clauses)
            and any(c.kind == "ACCEPTANCE" for c in scope.clauses), "Original goal and acceptance required")
    _paths(scope.allowed_paths)
    require(scope.allowed_paths, "Original allowed paths required")
    compact(scope.checks, 32, 128)
    _identities(scope.dependencies)
    require(original.issue.identity not in scope.dependencies, "Original task cannot depend on itself")
    require(KEY.fullmatch(proposal.expected_issue_revision) and KEY.fullmatch(proposal.policy_digest),
            "Exact issue and policy bindings required")
    compact(proposal.instructions, 16, 512)
    compact(proposal.exit_conditions, 16, 512)
    require(proposal.exit_conditions, "Explicit preparation exit conditions required")
    require(type(proposal.changes) is tuple and len(proposal.changes) <= 16, "Too many proposed changes")
    compact(tuple(c.id for c in proposal.changes), 16, 128)
    clauses, paths, checks, dependencies = list(scope.clauses), list(scope.allowed_paths), list(scope.checks), list(scope.dependencies)
    fields_seen = set()
    for change in proposal.changes:
        require(change.kind in set(ChangeKind) and change.field in {"EXPLANATION", "TITLE", "BODY", "PARTITION", "SCOPE"},
                "Unknown proposal classification or field")
        require(change.field not in fields_seen, "Conflicting proposed field edits")
        fields_seen.add(change.field)
        text(change.before)
        text(change.after)
        if change.field in {"TITLE", "BODY"}:
            require(change.before == getattr(original.issue, change.field.lower()), "Diff does not preserve original text")
        if change.kind != ChangeKind.ADDITION:
            require(not (change.added_clauses or change.added_paths or change.added_checks or change.added_dependencies),
                    "Unapproved functionality cannot hide inside a clarification or split")
        else:
            require(change.field == "SCOPE" and change.added_clauses, "Scope addition must identify exact added functionality")
            _clauses(change.added_clauses)
            _paths(change.added_paths)
            compact(change.added_checks, 32, 128)
            _identities(change.added_dependencies)
            clauses.extend(change.added_clauses)
            paths.extend(change.added_paths)
            checks.extend(change.added_checks)
            dependencies.extend(change.added_dependencies)
    _clauses(tuple(clauses))
    _paths(tuple(paths))
    compact(tuple(checks), 32, 128)
    _identities(tuple(dependencies))
    require(type(proposal.parts) is tuple and 1 <= len(proposal.parts) <= 16, "Bounded prepared parts required")
    compact(tuple(p.id for p in proposal.parts), 16, 128)
    claimed = []
    graph = {part.id: set(part.prerequisites) for part in proposal.parts}
    for part in proposal.parts:
        compact(part.clauses, 64, 128)
        require(part.clauses, "Empty split part")
        compact(part.prerequisites, 16, 128)
        require(graph[part.id] <= graph.keys() and part.id not in graph[part.id], "Invalid split dependency")
        claimed.extend(part.clauses)
    require(len(claimed) == len(set(claimed)) and set(claimed) == {c.id for c in clauses},
            "Split must conserve every original clause exactly once, without extra scope")
    order, remaining = [], dict(graph)
    while remaining:
        ready = sorted(node for node, deps in remaining.items() if deps <= set(order))
        require(ready, "Split dependency cycle")
        order.extend(ready)
        for node in ready:
            del remaining[node]
    if len(proposal.parts) > 1:
        require(any(c.kind == ChangeKind.SPLIT and c.field == "PARTITION" for c in proposal.changes),
                "Split requires independent scope-conservation assessment")
    return tuple(clauses), tuple(paths), tuple(checks), tuple(dependencies)


class TicketPreparer:
    """Read-only, independently assessed admission; never an execution engine."""
    def __init__(self, *, adapters, planner, policy, authority, archive, clock=None):
        require(type(adapters) is tuple and 1 <= len(adapters) <= 16, "Explicit bounded discovery adapters required")
        require(type(planner) is DependencyPlanner and type(policy) is PolicyProvider
                and type(archive) is TicketArchive, "Use accepted M3/M4 and private original archive")
        self.adapters, self.planner, self.policy = adapters, planner, policy
        self.authority, self.archive = authority, archive
        self.clock = clock or (lambda: int(time.time()))

    def observe(self, *, reviews=(), previous=None):
        snapshots = tuple(adapter.discover() for adapter in self.adapters)
        return self.planner.plan(snapshots, reviews=reviews, previous=previous)

    def prepare(self, scope, proposal, review, *, readiness_reviews=(), additions=(), previous=None, _admitted=None):
        require(type(scope) is OriginalScope and type(proposal) is Proposal, "Expected typed preparation inputs")
        original = self.archive.original(scope.original_reference)
        clauses, paths, checks, dependencies = validate_proposal(original, scope, proposal)
        now = self.clock()
        integer(now)
        require(type(review) is PreparationReview, "Independent preparation review required")
        typed(PreparationReview, data(review))
        string(review.preparer, 128)
        excluded = (*contract_authors(original.issue), review.preparer)
        if not _receipt(scope.evidence, self.authority, "ticket/original-scope", original_scope_subject(scope), excluded):
            return PreparationResult(Status.BLOCKED_OPERATOR, ("Original scope interpretation is not independently authenticated",))
        if any(c.kind == ChangeKind.UNKNOWN for c in proposal.changes):
            return PreparationResult(Status.BLOCKED_OPERATOR, ("Unclassified change requires a concrete external scope decision",))
        require(type(additions) is tuple and len(additions) <= 16, "Invalid external additions")
        for approval in additions:
            require(type(approval) is ScopeAdditionApproval, "Expected typed external scope approval")
            typed(ScopeAdditionApproval, data(approval))
        require(len({a.change_id for a in additions}) == len(additions), "Conflicting scope approvals")
        needed = {c.id: c for c in proposal.changes if c.kind == ChangeKind.ADDITION}
        require({a.change_id for a in additions} <= needed.keys(), "Unrelated scope approval")
        for change_id, change in needed.items():
            approval = next((a for a in additions if a.change_id == change_id), None)
            if (type(approval) is not ScopeAdditionApproval or approval.original_reference != scope.original_reference
                    or approval.change_digest != change_digest(change)
                    or not _fresh(approval.observed_at, approval.expires_at, now)
                    or not _receipt(approval.evidence, self.authority, "ticket/scope-addition", addition_subject(approval))):
                return PreparationResult(Status.BLOCKED_OPERATOR, ("Specific external operator approval of added scope is missing",))
        if _admitted is not None:
            from .discovery_schema import validate_track
            validate_track(_admitted)
        track = _admitted if _admitted is not None else self.observe(reviews=readiness_reviews, previous=previous)
        candidates = tuple(c for c in track.candidates if c.identity == original.issue.identity)
        if len(candidates) != 1:
            return PreparationResult(Status.UNKNOWN, ("Original task is absent or ambiguous in refreshed track",))
        candidate = candidates[0]
        if candidate.status != Status.READY:
            return PreparationResult(candidate.status, candidate.reasons)
        if candidate.issue.revision != proposal.expected_issue_revision:
            return PreparationResult(Status.UNKNOWN, ("Prepared issue version is stale",))
        expected_title, expected_body = original.issue.title, original.issue.body
        for change in proposal.changes:
            if change.field == "TITLE":
                expected_title = change.after
            elif change.field == "BODY":
                expected_body = change.after
        if (candidate.issue.title, candidate.issue.body) != (expected_title, expected_body):
            return PreparationResult(Status.UNKNOWN, ("Current issue differs from the frozen original and exact proposed diff",))
        if tuple(candidate.prerequisites) != tuple(sorted(dependencies)):
            return PreparationResult(Status.BLOCKED_OPERATOR, ("Refreshed dependencies differ from approved original scope",))
        inspection = self.policy.inspect_repository()
        source = inspection.snapshot
        if (inspection.conflicts or not inspection.sources or inspection.digest != proposal.policy_digest
                or (source.repository_id, source.source_ref, source.revision) !=
                (candidate.repository.id, candidate.repository.checkout_ref, candidate.repository.checkout_sha)):
            return PreparationResult(Status.BLOCKED_OPERATOR, ("Project policy or exact repository/ref/source binding is unavailable or changed",))
        required_checks = tuple(sorted({name for claim in inspection.sources for name in claim.rules.checks}))
        if set(checks) != set(required_checks):
            return PreparationResult(Status.BLOCKED_OPERATOR, ("Original/project-prescribed check identities differ; do not invent or remove checks",))
        subject = preparation_subject(original, scope, proposal, review, track)
        if (not _fresh(review.observed_at, review.expires_at, now)
                or not _receipt(review.evidence, self.authority, "ticket/preparation", subject, excluded)):
            return PreparationResult(Status.BLOCKED_OPERATOR, ("Independent exact-context preparation review is missing or stale",))
        current_reviews = tuple(r for r in candidate.reviews
            if self.planner._verified(track.snapshots, candidate.issue, r, now))
        # Keep the authenticated disposition evidence for the entire prerequisite
        # closure, not only the selected task's own readiness receipt.
        prerequisite_reviews, visited, pending = [], set(), list(candidate.prerequisites) if _admitted is None else []
        candidates_by_id = {c.identity: c for c in track.candidates}
        while pending:
            identity = pending.pop()
            if identity in visited:
                continue
            visited.add(identity)
            prerequisite = candidates_by_id.get(identity)
            if prerequisite is None or prerequisite.status != Status.DONE:
                return PreparationResult(Status.BLOCKED_DEPENDENCY, ("Prerequisite disposition is unavailable",))
            verified = tuple(r for r in prerequisite.reviews if r.completed
                and self.planner._verified(track.snapshots, prerequisite.issue, r, now))
            prerequisite_reviews.append(verified)
            pending.extend(prerequisite.prerequisites)
        acceptance = tuple(c.text for c in clauses if c.kind == "ACCEPTANCE")
        # Discovery, policy inspection and external receipt verification can take
        # time. All validity intervals must still hold after those observations.
        finished = self.clock()
        integer(finished)
        if finished < now or any(not (s.observed_at <= finished <= s.observed_at + 3600) for s in track.snapshots):
            return PreparationResult(Status.UNKNOWN, ("Clock or discovery freshness changed during preparation",))
        # Reapply accepted M4 semantics to the same frozen observations. This is
        # no new discovery request and cannot silently change the reviewed DAG.
        reassessed = track if _admitted is not None else DependencyPlanner(authority=self.planner.authority, clock=lambda: finished).plan(
            track.snapshots, reviews=readiness_reviews, previous=previous)
        if reassessed != track:
            latest = next(c for c in reassessed.candidates if c.identity == candidate.identity)
            return PreparationResult(latest.status if latest.status != Status.READY else Status.UNKNOWN,
                ("Dependency/readiness evidence changed during preparation; independent reassessment required",))
        finished = self.clock()
        integer(finished)
        if finished < now or any(not (s.observed_at <= finished <= s.observed_at + 3600) for s in track.snapshots):
            return PreparationResult(Status.UNKNOWN, ("Clock or discovery freshness changed during reassessment",))
        if any(not any(_fresh(r.observed_at, r.expires_at, finished) for r in group)
               for group in prerequisite_reviews):
            return PreparationResult(Status.BLOCKED_DEPENDENCY, ("Prerequisite disposition expired during observation",))
        if (not _fresh(review.observed_at, review.expires_at, finished)
                or any(not _fresh(a.observed_at, a.expires_at, finished) for a in additions)
                or any(not _fresh(s.observed_at, s.expires_at, finished) for s in inspection.sources)):
            return PreparationResult(Status.BLOCKED_OPERATOR, ("Preparation, scope approval or project policy expired during observation",))
        if not any(r.scope == scope.goal and r.acceptance == acceptance
                   and _fresh(r.observed_at, r.expires_at, finished) for r in current_reviews):
            return PreparationResult(Status.BLOCKED_OPERATOR, ("READY assessment does not preserve the approved original acceptance",))
        require(candidate.identity in track.order and not track.cycles, "Ready task is not in a complete dependency DAG")
        exact(source.revision, False)
        value = preparation_value(original, scope, proposal, review, additions, track)
        packet = prepared_packet(original, scope, proposal, candidate, source, subject, preparation_reference(value),
            (clauses, paths, checks, dependencies))
        require(not credential_shaped(data(packet)), "Sensitive preparation output refused; retain original privately")
        reference = self.archive.save_prepared(value, packet)
        return PreparationResult(Status.READY, ("Prepared scope only; execution and dependent integration remain blocked",), packet, reference)

    def submit_ticket_changes(self, *args, **kwargs):
        return PreparationResult(Status.BLOCKED_DEPENDENCY,
            ("No accepted owner/generation/Progress-Guard-fenced ticket-effect integration; proposal only",))

    def execute(self, *args, **kwargs):
        return PreparationResult(Status.BLOCKED_DEPENDENCY,
            ("Project evidence #21 and GitHub execution #16 are not accepted integration dependencies",))


def ready_window(track, identities: tuple[Identity, ...], *, consumed: tuple[Identity, ...] = ()):
    """Bounded proposal of current READY work; not a scheduler or progress writer."""
    from .discovery_schema import validate_track
    validate_track(track)
    _identities(identities)
    _identities(consumed)
    require(1 <= len(identities) <= 8, "Bounded admitted track window required")
    selected = {c.identity for c in track.candidates if c.status == Status.READY and c.observed}
    return tuple(identity for identity in track.order
                 if identity in identities and identity in selected and identity not in consumed)
