"""Deterministic dependency proposals and non-destructive refresh reconciliation."""
from __future__ import annotations

import json
import time
from dataclasses import replace

from .guard_types import data
from .errors import ADPError
from .schema import bundle, integer, require
from .discovery_schema import (MAX_ITEMS, digest, json_value, key, validate_identity,
    validate_progress, validate_review, validate_snapshot, validate_track, validate_selection, work_contract, contract_authors,
    pull_operands_complete, typed)
from .discovery_types import (Candidate, Identity, MemoryBinding, ProgressRecord,
    ReadinessAuthority, ReadinessReview, Selection, Snapshot, Status, Track)


class MemoryProgressAdapter:
    """Observe accepted M1 records through explicit provider-to-memory bindings.

    No checkpoint, lock, recovery, reservation or upgrade. M1 accepted results
    stay observations; PASS does not prove accepted external disposition.
    """
    def __init__(self, memory, bindings: tuple[MemoryBinding, ...]):
        require(type(bindings) is tuple and len(bindings) <= 64
                and all(type(b) is MemoryBinding for b in bindings), "Invalid memory bindings")
        require(len({b.task_id for b in bindings}) == len(bindings)
                and len({b.identity for b in bindings}) == len(bindings), "Ambiguous memory/task mapping")
        self.memory, self.bindings = memory, bindings

    def observe(self) -> tuple[ProgressRecord, ...]:
        observation = self.memory.inspect()
        require(observation["health"] == "SYNCED", "Current memory progress unavailable or unsynchronized")
        state, tasks = observation["state"], observation["tasks"]
        bundle(state, tasks, self.memory.repository_id)
        records = []
        for binding in self.bindings:
            validate_identity(binding.identity)
            from .schema import key as memory_key
            task = tasks.get(memory_key(binding.task_id))
            require(task is not None and task["id"] == binding.task_id, "Mapped memory task is absent")
            records.append(ProgressRecord(binding.identity, state["repository_id"], observation["checkpoint"],
                state["generation"], json.dumps(task, sort_keys=True, separators=(",", ":"), ensure_ascii=True)))
        return tuple(sorted(records, key=lambda p: p.identity))


def review_subject(snapshots: tuple[Snapshot, ...], review: ReadinessReview) -> str:
    validate_review(review)
    for snapshot in snapshots:
        validate_snapshot(snapshot)
    payload = data(review)
    payload.pop("evidence")
    return digest({"domain": "discovery/readiness/2", "context": relevant_context(snapshots, review.identity,
        extra=(*review.confirmed_dependencies, *((review.duplicate_of,) if review.duplicate_of else ())),
        work_policy={"governing_labels": review.governing_labels, "governing_assignees": review.governing_assignees}),
        "review": payload})


def relevant_context(snapshots, selected, *, extra=(), work_policy=None):
    """The selected task and necessary native closure, not the whole backlog.

    Missing targets remain explicit operands. Source and linked PR facts are
    purpose bindings; arbitrary timeline payloads are not work versions.
    """
    issues = {i.identity: (s, i) for s in snapshots for i in s.issues}
    numbers = {(s.repository.name.lower(), i.number): i.identity for s in snapshots for i in s.issues}
    pulls = {(s.repository.name.lower(), p.number): p for s in snapshots for p in s.pulls}
    pending, visited, rows = [selected, *extra], set(), []
    while pending:
        identity = pending.pop()
        if identity in visited:
            continue
        visited.add(identity)
        if identity not in issues:
            rows.append({"identity": data(identity), "observation": "MISSING"})
            continue
        snapshot, issue = issues[identity]
        native, linked = [], []
        for relation in issue.relations:
            target = relation.target
            route = (target.repository.lower(), target.number)
            if relation.kind == "BLOCKED_BY" and relation.confidence == "NATIVE":
                found = numbers.get(route)
                valid = found is not None and target.issue_id in (None, found.issue_id)
                native.append((target.repository.lower(), target.number, target.issue_id, "OBSERVED" if valid else "MISSING"))
                if valid:
                    pending.append(found)
            elif relation.kind == "PULL_REQUEST":
                pull = pulls.get(route)
                if pull is not None and pull.state == "closed" and pull.merged is False:
                    continue  # Historical unmerged work is provenance, not current work.
                linked.append({"target": data(target), "pull": None if pull is None else
                    {"identity": data(pull.identity), "identity_matches": target.issue_id in (None, pull.identity.issue_id),
                     **{name: getattr(pull, name) for name in ("state", "head_sha", "head_ref", "head_repository_id", "base_sha", "base_ref", "merged", "draft", "merge_sha", "merged_at", "merged_by")}}})
        rows.append({"repository": data(snapshot.repository), "contract": work_contract(issue, **(work_policy or {})),
            "state": issue.state, "prerequisites": sorted(native, key=str), "pulls": sorted(linked, key=str),
            "hierarchy": sorted((data(r.target) for r in issue.relations if r.kind == "SUB_ISSUE"), key=str)})
    return sorted(rows, key=lambda r: str(r.get("identity", r.get("contract", {}).get("identity"))))


def _cycles(graph):
    """Tarjan over the bounded inventory, retaining every observed edge."""
    counter, stack, on_stack, indexes, low, result = 0, [], set(), {}, {}, []
    def visit(node):
        nonlocal counter
        indexes[node] = low[node] = counter
        counter += 1
        stack.append(node)
        on_stack.add(node)
        for neighbor in sorted(graph[node]):
            if neighbor not in indexes:
                visit(neighbor)
                low[node] = min(low[node], low[neighbor])
            elif neighbor in on_stack:
                low[node] = min(low[node], indexes[neighbor])
        if low[node] == indexes[node]:
            component = []
            while True:
                item = stack.pop()
                on_stack.remove(item)
                component.append(item)
                if item == node:
                    break
            if len(component) > 1 or node in graph[node]:
                result.append(tuple(sorted(component)))
    for node in sorted(graph):
        if node not in indexes:
            visit(node)
    return tuple(sorted(result))


def _retain(old, current, limit):
    records = {digest(v): v for v in old}
    records.update({digest(v): v for v in current})
    require(len(records) <= limit, "Retained evidence capacity exhausted; explicit disposition required")
    return tuple(records[k] for k in sorted(records))


def _complete_pull(snapshot, target):
    matches = [p for p in snapshot.pulls if p.number == target.number
        and p.identity.repository_id == snapshot.repository.id and target.issue_id in (None, p.identity.issue_id)]
    if len(matches) != 1 or not pull_operands_complete(matches[0]):
        return False
    pull = matches[0]
    name = "pull:" + str(pull.number)
    records = [c for c in snapshot.coverage if c.name == name]
    if len(records) != 1:
        return False
    names = {c.name for c in snapshot.coverage}
    stable = "pull-stable:" + str(pull.number)
    required = {"repository", "repository-refresh", "context-stable", "pulls", "pulls-refresh", name,
        stable if stable in names else "pulls-stable" if "pulls-stable" in names else "inventory-stable"}
    historical = pull.state == "closed" and pull.merged is False
    applicable = [c for c in snapshot.coverage if (c.name in required or c.source == records[0].source)
        and not (historical and c.name.startswith("pull-incomplete:"))]
    return required <= {c.name for c in applicable} and all(c.status == "COMPLETE" for c in applicable)


def complete_snapshot(snapshot, identities=None, *, fields=(), snapshots=()):
    required = {"repository", "repository-refresh", "issues", "pulls", "issues-refresh", "pulls-refresh",
                "inventory-stable", "context-stable"}
    selected = None if identities is None else set(identities)
    if type(snapshots) is not tuple or len(snapshots) > 16:
        return False
    explicit = (snapshot, *(s for s in snapshots if s != snapshot))
    if selected is not None and not selected <= {i.identity for i in snapshot.issues}:
        return False
    if selected is not None:
        required.difference_update(("pulls", "pulls-refresh", "inventory-stable"))
        required.add("issues-stable" if any(c.name == "issues-stable" for c in snapshot.coverage) else "inventory-stable")
        for issue in snapshot.issues:
            if issue.identity not in selected:
                continue
            for relation in issue.relations:
                if relation.kind != "PULL_REQUEST":
                    continue
                owners = [s for s in explicit if s.repository.name.lower() == relation.target.repository.lower()]
                if len(owners) != 1 or not _complete_pull(owners[0], relation.target):
                    return False
    ignored_comments = set()
    from .discovery_schema import referenced_decisions
    for issue in snapshot.issues:
        if selected is not None and issue.identity not in selected:
            continue
        prefix = "issue:" + key(issue.identity)
        required.update(prefix + ":" + name for name in ("timeline", "blocked_by", "sub_issues", "current", "stable"))
        try:
            own_decisions = any(r[0].startswith(issue.url + "#issuecomment-") for r in referenced_decisions(issue))
        except ADPError:
            return False
        if selected is None or own_decisions:
            required.add(prefix + ":comments")
        else:
            ignored_comments.add(prefix + ":comments")
        required.update(prefix + ":metadata:" + name for name in fields)
    prefixes = None if selected is None else tuple("issue:" + key(i) + ":" for i in selected)
    applicable = [c for c in snapshot.coverage if c.name not in ignored_comments and (":metadata:" not in c.name or c.name.rsplit(":", 1)[1] in fields)
        and (prefixes is None or c.name in required or c.name.startswith(prefixes))]
    return required <= {c.name for c in applicable} and all(c.status == "COMPLETE" for c in applicable)


def selected_member(selection, issue):
    """None is a missing required field, never an empty/excluded member."""
    if issue.identity.repository_id != selection.repository_id:
        return False
    if selection.milestone is not None:
        if not issue.milestone_observed:
            return None
        if issue.milestone != selection.milestone:
            return False
    if selection.labels:
        if not issue.labels_observed:
            return None
        if not set(selection.labels) <= set(issue.labels):
            return False
    return True


def selection_key(selection, issue):
    rank = 0
    if selection.order == "PRIORITY_LABELS":
        require(issue.labels_observed, "Required priority-label observation is unavailable")
        rank = min((n for n, label in enumerate(selection.priority_labels) if label in issue.labels), default=len(selection.priority_labels))
    return rank, issue.number, issue.identity


def selection_complete(selection, snapshots):
    selected = [s for s in snapshots if s.repository.id == selection.repository_id]
    if len(selected) != 1 or not complete_snapshot(selected[0], ()):
        return False
    snapshot = selected[0]
    coverage = {c.name: c.status for c in snapshot.coverage}
    if any(c.name.startswith("invalid-issue:") for c in snapshot.coverage):
        return False  # An omitted inventory node could change membership/order.
    for issue in snapshot.issues:
        if issue.identity in selection.context:
            continue  # Explicit context is never eligible for dispatch.
        member = selected_member(selection, issue)
        if member is None:
            return False
        fields = ["milestone"] if selection.milestone is not None else []
        if (selection.labels and (selection.milestone is None or issue.milestone == selection.milestone)
                or member and selection.order == "PRIORITY_LABELS"):
            fields.append("labels")
        for field in fields:
            if coverage.get("issue:" + key(issue.identity) + ":metadata:" + field) != "COMPLETE":
                return False
    return True


def eligible(track, *, scope=False):
    """Current eligible set in declared order; DAG waves do not rank READY."""
    require(track.selection_complete, "Required current selector membership/order observations are incomplete")
    statuses = {Status.READY, Status.NEEDS_SPEC} if scope else {Status.READY}
    candidates = [c for c in track.candidates if c.selected and c.executable and c.observed
                  and c.issue.state == "open" and c.status in statuses]
    return tuple(sorted(candidates, key=lambda c: selection_key(track.selection, c.issue)
        if track.selection is not None else (0, c.issue.number, c.identity)))


def classify_pulls(issue, snapshot, *, owned=None):
    """Native classification; neither a link nor a merge proves acceptance."""
    result = []
    for relation in issue.relations:
        if relation.kind != "PULL_REQUEST":
            continue
        target = relation.target
        matches = [p for p in snapshot.pulls if snapshot.repository.name.lower() == target.repository.lower()
            and p.number == target.number and target.issue_id in (None, p.identity.issue_id)]
        if len(matches) != 1:
            result.append((None, "UNVERIFIED"))
            continue
        pull = matches[0]
        classification = ("HISTORICAL_UNMERGED" if pull.state == "closed" and pull.merged is False else
            "CURRENT_OWNED" if pull.state == "open" and pull.identity == owned else
            "ACTIVE_WORK" if pull.state == "open" else "MERGED_CONTEXT" if pull.merged is True else "UNVERIFIED")
        result.append((pull, classification))
    return tuple(result)


def inference_resolved(relation, review, target):
    """Existing explicit disposition of one inferred work relationship."""
    return review is not None and (digest(relation) in review.dismissed_inferences
        or target is not None and (target in review.confirmed_dependencies or target == review.duplicate_of))


def adverse_readiness(review):
    return (review.conflicts or review.specification != "KNOWN" or not review.scope.strip()
        or not review.acceptance or review.policy != "KNOWN" or not review.policy_references
        or not review.executable or review.completed or review.duplicate_of is not None)


class DependencyPlanner:
    """Readiness is a proposal. Even READY never grants operation authority."""
    def __init__(self, *, authority: ReadinessAuthority | None = None, clock=None):
        self.authority = authority
        self.clock = clock or (lambda: int(time.time()))

    def _verified(self, snapshots, issue, review, now, *, _pending=None):
        validate_review(review)
        if review.identity != issue.identity or review.evidence is None or self.authority is None:
            return False
        if not (review.observed_at <= now <= review.expires_at and 0 < review.expires_at - review.observed_at <= 3600):
            return False
        try:
            if review.evidence.reviewer in contract_authors(issue):
                return False
            subject = review_subject(snapshots, review)
        except ADPError:
            subject = None  # Missing governed context is not a current judgment.
        verified = review.evidence.subject == subject and self.authority.verify(
            review.evidence, purpose="discovery/readiness", subject=subject) is True
        if not verified and _pending is not None and self.authority.verify(
                review.evidence, purpose="discovery/readiness", subject=review.evidence.subject) is True:
            # Only unavailable necessary subject operands can restore this
            # still-timely authenticated claim. Complete changed meaning needs
            # a new judgment; expired/foreign/untrusted claims prove nothing.
            try:
                context = relevant_context(snapshots, issue.identity,
                    extra=(*review.confirmed_dependencies, *((review.duplicate_of,) if review.duplicate_of else ())),
                    work_policy={"governing_labels": review.governing_labels, "governing_assignees": review.governing_assignees})
                identities = {typed(Identity, row["contract"]["identity"]) for row in context}
                fields = (*(("labels",) if review.governing_labels else ()), *(("assignees",) if review.governing_assignees else ()))
                unavailable = any(not any(i.identity == identity and complete_snapshot(s, (identity,), fields=fields, snapshots=snapshots)
                    for s in snapshots for i in s.issues) for identity in identities)
            except (ADPError, KeyError):
                unavailable = True
            if unavailable:
                _pending[issue.identity] = review
        return verified

    def plan(self, snapshots: tuple[Snapshot, ...], *, previous: Track | None = None,
             reviews: tuple[ReadinessReview, ...] = (), memory: tuple[MemoryProgressAdapter, ...] = (),
             selection: Selection | None = None, _decision_facts=None, _accepted: tuple[Issue, ...] = ()) -> Track:
        require(type(snapshots) is tuple and 0 < len(snapshots) <= 16, "Select bounded repository snapshots")
        now = self.clock()
        integer(now)
        for snapshot in snapshots:
            validate_snapshot(snapshot)
            require(snapshot.observed_at <= now and now - snapshot.observed_at <= 3600, "Discovery snapshot is stale or from the future")
        require(len({s.repository.id for s in snapshots}) == len(snapshots)
                and len({s.repository.name.lower() for s in snapshots}) == len(snapshots), "Ambiguous repository identity/name mapping")
        require(type(reviews) is tuple and len(reviews) <= MAX_ITEMS, "Too many readiness reviews")
        require(len({r.identity for r in reviews}) == len(reviews), "Conflicting current readiness reviews")
        review_map = {r.identity: r for r in reviews}
        for review in reviews:
            validate_review(review)
        old = {}
        if previous is not None:
            validate_track(previous)
            old = {c.identity: c for c in previous.candidates}
            if selection is None:
                selection = previous.selection
        if selection is not None:
            validate_selection(selection)
            require(any(s.repository.id == selection.repository_id for s in snapshots), "Selected backlog repository identity is unavailable")
        membership_complete = selection is None or selection_complete(selection, snapshots)
        observations, repositories, numbers, prs, snapshot_map = {}, {}, {}, {}, {}
        for snapshot in snapshots:
            repo = snapshot.repository
            repositories[repo.id] = repo
            for issue in snapshot.issues:
                observations[issue.identity] = issue
                numbers[(repo.name.lower(), issue.number)] = issue.identity
                snapshot_map[issue.identity] = snapshot
            for pr in snapshot.pulls:
                prs[(repo.name.lower(), pr.number)] = pr
        require(len(observations.keys() | old.keys()) <= MAX_ITEMS, "Track inventory exceeds bounds")
        for identity, candidate in old.items():
            if identity not in observations:
                observations[identity] = candidate.issue
        live_progress = {}
        require(type(memory) is tuple and len(memory) <= 16, "Invalid memory observation ports")
        for port in memory:
            require(type(port) is MemoryProgressAdapter, "Current progress requires the observational M1 adapter")
            for record in port.observe():
                validate_progress(record)
                require(record.identity in snapshot_map, "Memory binding points outside observed issues")
                repo = repositories[record.identity.repository_id]
                require(repo.memory_id == record.memory_repository_id, "Memory and provider repository mapping differs")
                require(record.identity not in live_progress, "Duplicate memory binding")
                live_progress[record.identity] = record
        # Personal INIT/NEXT supplies existing immutable COMPLETE facts. These
        # terminal identities do not depend on today's historical graph or PRs.
        accepted_facts = {i.identity: i for i in _accepted}
        require(len(accepted_facts) == len(_accepted) and len(accepted_facts) <= MAX_ITEMS,
                "Conflicting accepted completion identities")
        for identity, issue in accepted_facts.items():
            require(identity.repository_id in repositories, "Accepted completion repository differs")
            observations.setdefault(identity, issue)
            route = (repositories[identity.repository_id].name.lower(), issue.number)
            require(route not in numbers or numbers[route] == identity,
                    "Current Issue conflicts with its recorded completion identity")
            numbers[route] = identity
        graph = {identity: set() for identity in observations}
        native_edges = {identity: set() for identity in observations}
        pending_assessments, own_exclusions, known_noncompletion = {}, set(), set()
        missing, tentative, heads, linked, assessments, diagnostics = {}, {}, {}, {}, {}, []
        for identity, issue in observations.items():
            missing[identity], tentative[identity], heads[identity], linked[identity] = [], [], [], []
            if identity in accepted_facts:
                assessments[identity] = None
                continue
            review = review_map.get(identity)
            if review is None and identity in old:
                verified = [r for r in old[identity].reviews if self._verified(snapshots, issue, r, now)]
                if len(verified) == 1:
                    review = verified[0]
            assessments[identity] = review if review is not None and self._verified(snapshots, issue, review, now,
                _pending=pending_assessments if _decision_facts is not None else None) else None
            for relation in issue.relations:
                target = numbers.get((relation.target.repository.lower(), relation.target.number))
                if target is not None and relation.target.issue_id is not None and target.issue_id != relation.target.issue_id:
                    target = None
                if relation.kind == "PULL_REQUEST":
                    pr = prs.get((relation.target.repository.lower(), relation.target.number))
                    if pr is None or relation.target.issue_id is not None and pr.identity.issue_id != relation.target.issue_id:
                        missing[identity].append("Linked PR metadata is absent or identity changed")
                    else:
                        if pr.state != "closed" or pr.merged is not False:
                            heads[identity].append((key(pr.identity), pr.head_sha))
                        linked[identity].append(pr)
                    continue
                if relation.confidence == "NATIVE" and relation.kind == "BLOCKED_BY":
                    if target is None:
                        missing[identity].append("Explicit prerequisite is missing: " + relation.target.repository + "#" + str(relation.target.number))
                    else:
                        graph[identity].add(target)
                        native_edges[identity].add(target)
                elif relation.kind in {"BLOCKED_BY", "DUPLICATE_OF", "SUPERSEDED_BY"}:
                    accepted = assessments[identity]
                    if not inference_resolved(relation, accepted, target):
                        tentative[identity].append("Tentative " + relation.kind + " requires independent confirmation: " + relation.source)
                elif relation.kind == "SUB_ISSUE" and assessments[identity] is None:
                    tentative[identity].append("Native sub-issue hierarchy needs bounded parent/child scope assessment")
            accepted = assessments[identity]
            if accepted is not None:
                for target in (*accepted.confirmed_dependencies, *((accepted.duplicate_of,) if accepted.duplicate_of else ())):
                    if target not in observations or (target not in snapshot_map
                            and not (target in accepted_facts and target != accepted.duplicate_of)):
                        missing[identity].append("Confirmed prerequisite/canonical task is outside the observed inventory")
                    else:
                        graph[identity].add(target)
        cycles = _cycles(graph)
        cyclic = {i for component in cycles for i in component}
        statuses, reasons, own_complete, local_statuses = {}, {}, {}, {}
        for identity, issue in observations.items():
            previous_item, snapshot, review = old.get(identity), snapshot_map.get(identity), assessments[identity]
            if identity in accepted_facts:
                own_complete[identity] = True
                statuses[identity] = local_statuses[identity] = Status.DONE
                reasons[identity] = ["Recorded accepted completion fact"]
                continue
            why = []
            status = Status.READY
            own_complete[identity] = snapshot is not None and complete_snapshot(snapshot, (identity,), fields=(
                *(("labels",) if review is not None and review.governing_labels else ()),
                *(("assignees",) if review is not None and review.governing_assignees else ())), snapshots=snapshots)
            if review is None:
                status, why = Status.NEEDS_SPEC, ["Independent current scope/acceptance assessment is missing or unverified", *issue.notices]
            elif review.conflicts or review.specification != "KNOWN" or not review.scope.strip() or not review.acceptance or tentative[identity]:
                status, why = Status.NEEDS_SPEC, list(review.conflicts) + tentative[identity] + ["Scope/acceptance or inferred relationships require clarification"]
            elif review.policy != "KNOWN" or not review.policy_references:
                status, why = Status.BLOCKED_OPERATOR, ["Required external policy knowledge/decision missing; Git permissions remain UNKNOWN"]
            elif review.completed:
                status, why = Status.DONE, ["Independently verified current product disposition; forge closure alone was insufficient"]
            elif not review.executable:
                status, why = Status.CONTEXT, ["Independently assessed contextual scope; no implementation dispatch"]
            elif review.duplicate_of is not None:
                status, why = Status.BLOCKED_DEPENDENCY, ["Confirmed duplicate/superseded task; canonical work is retained separately"]
                if own_complete[identity]: own_exclusions.add(identity)
            elif issue.state == "closed":
                status, why = Status.UNKNOWN, ["Closed issue has no verified accepted disposition"]
                if own_complete[identity]: known_noncompletion.add(identity)
            elif review.active_prs:
                current = {p.identity for p in linked[identity] if p.state == "open" and p.head_sha is not None}
                if set(review.active_prs) <= current:
                    status, why = Status.IN_PROGRESS, ["Independently confirmed linked open PR at observed HEAD; no new task proposed"]
                else:
                    status, why = Status.UNKNOWN, ["Assessed active PR is absent, closed or lacks its exact HEAD"]
            local_statuses[identity] = status if own_complete[identity] else Status.UNKNOWN
            if own_complete[identity] and status in (Status.BLOCKED_OPERATOR, Status.CONTEXT, Status.IN_PROGRESS):
                own_exclusions.add(identity)
            if snapshot is None:
                status, why = Status.UNKNOWN, ["Issue absent from refresh; prior observation/evidence retained"]
            elif not own_complete[identity]:
                status, why = Status.UNKNOWN, ["Required selected-Issue or inventory observation is incomplete"]
            elif missing[identity]:
                status, why = Status.BLOCKED_DEPENDENCY, missing[identity]
            elif identity in cyclic:
                status, why = Status.BLOCKED_DEPENDENCY, ["Dependency cycle retained; no edge was dropped"]
            elif previous_item and previous_item.pull_heads != tuple(sorted(set(heads[identity]))):
                status, why = Status.UNKNOWN, ["Linked PR HEADs/links changed; prior evidence is historical and requires reassessment"]
            if identity in live_progress:
                record = live_progress[identity]
                task = json_value(record.task_json.encode(), 65536)
                pending = [j for j in task["assignments"].values() if j["status"] == "pending"]
                current_heads = {sha for _, sha in heads[identity]}
                if snapshot is not None:
                    current_heads.add(snapshot.repository.checkout_sha)
                if pending:
                    if status == Status.DONE:
                        status, why = Status.UNKNOWN, ["Disposition conflicts with a retained live assignment"]
                    elif status == Status.READY and all(j["source_revision"] in current_heads for j in pending):
                        status, why = Status.IN_PROGRESS, ["Current M1 assignment retained at exact observed revision; no duplicate task"]
                    elif status != Status.IN_PROGRESS:
                        status, why = Status.UNKNOWN, why + ["Live assignment preserved pending current-context reconciliation"]
            elif previous_item and any(j.get("status") == "pending" for record in previous_item.progress
                    for j in json_value(record.task_json.encode(), 65536).get("assignments", {}).values()):
                status, why = Status.UNKNOWN, ["Previously live assignment retained; current M1 observation is required before proposing new work"]
            if status == Status.READY:
                why = ["Verified bounded scope, known external policies and observed prerequisites; proposal only"]
            member = True if selection is None else selected_member(selection, issue)
            context = selection is not None and identity in selection.context or review is not None and not review.executable
            if member is None and status != Status.IN_PROGRESS:
                status, why = Status.UNKNOWN, ["Required native selector membership field is unavailable"]
            elif (member is False or context) and status in (Status.READY, Status.NEEDS_SPEC):
                status, why = Status.CONTEXT, ["Context outside executable selection; no implementation dispatch"]
            statuses[identity], reasons[identity] = status, why
        if _decision_facts is not None:
            # Call-local facts for the existing NEXT owner, before dependency
            # propagation hides the independent cause. No retained format/store.
            native_status = {i: next((c.status for c in snapshot_map[i].coverage
                if c.name == "issue:" + key(i) + ":blocked_by"), None) if i in snapshot_map else None for i in graph}
            proof_edges = {i: set(graph[i]) if own_complete[i] else set(native_edges[i])
                if native_status[i] in ("COMPLETE", "PARTIAL") else set() for i in graph}
            proof_cycles = _cycles({i: proof_edges[i] if native_status[i] == "COMPLETE" else set() for i in graph})
            _decision_facts.update(local=local_statuses, pending=pending_assessments,
                edges=proof_edges, cyclic={i for cycle in proof_cycles for i in cycle},
                noncompletion=known_noncompletion,
                excluded=own_exclusions)
        # Resolve readiness to a fixed point. DONE is the only accepted
        # prerequisite disposition; no FAIL/SKIP/UNKNOWN or open PR is a PASS.
        for _ in range(len(graph)):
            changed = False
            for identity in sorted(graph):
                if statuses[identity] in {Status.READY, Status.IN_PROGRESS, Status.DONE, Status.NEEDS_SPEC} and any(statuses[d] != Status.DONE for d in graph[identity]):
                    additional = reasons[identity] if statuses[identity] == Status.NEEDS_SPEC else []
                    statuses[identity] = Status.BLOCKED_DEPENDENCY
                    reasons[identity] = ["Explicit prerequisite has no verified DONE disposition", *additional]
                    changed = True
            if not changed:
                break
        # Topological order includes only nodes whose internal prerequisites can
        # be ordered. Cycles and their dependants remain explicitly unordered.
        remaining, order = {i: set(d) for i, d in graph.items()}, []
        def ordering(identity):
            issue = observations[identity]
            if selection is not None and selected_member(selection, issue) is True:
                if selection.order != "PRIORITY_LABELS" or issue.labels_observed:
                    return selection_key(selection, issue)
            return (len(selection.priority_labels) + 1 if selection is not None else 0, issue.number, identity)
        while remaining:
            available = sorted((i for i, deps in remaining.items() if not deps), key=ordering)
            if not available:
                break
            order.extend(available)
            for identity in available:
                del remaining[identity]
            for deps in remaining.values():
                deps.difference_update(available)
        candidates = []
        for identity in sorted(observations):
            prior = old.get(identity)
            progress = _retain(prior.progress if prior else (), (live_progress[identity],) if identity in live_progress else (), 8)
            retained_reviews = _retain(prior.reviews if prior else (), (review_map[identity],) if identity in review_map else (), 8)
            head_history = tuple(sorted(set((prior.head_history + prior.pull_heads if prior else ()) + tuple(heads[identity])), key=lambda p: (p[0], p[1] or "")))
            # One replaceable current view. Immutable approved/executed evidence
            # lives in reviews/progress and original Worker/effect records.
            history = (digest(observations[identity]),)
            require(len(head_history) <= 64, "PR evidence capacity exhausted; explicit disposition required")
            repo = snapshot_map[identity].repository if identity in snapshot_map else prior.repository if prior is not None else repositories[identity.repository_id]
            member = selection is None or selected_member(selection, observations[identity]) is True
            executable = member and not (selection is not None and identity in selection.context
                or assessments[identity] is not None and not assessments[identity].executable)
            if any(r.kind == "SUB_ISSUE" for r in observations[identity].relations):
                assessment = assessments[identity]
                executable = executable and assessment is not None and assessment.specification == "KNOWN" and bool(assessment.scope.strip())
            candidates.append(Candidate(identity, observations[identity], repo, statuses[identity], tuple(reasons[identity]),
                tuple(sorted(graph[identity])), tuple(sorted(set(heads[identity]))), progress, retained_reviews, identity in snapshot_map,
                head_history, history, member, executable))
        if cycles:
            diagnostics.append("Cycles retained; track is not a complete DAG")
        if remaining:
            diagnostics.append("Cyclic tasks and their dependants are not in the proposed order")
        if any(not complete_snapshot(s) for s in snapshots):
            diagnostics.append("Some context observations are incomplete; individual decisions use their required operands")
        if not membership_complete:
            diagnostics.append("Current selector membership/order observation is incomplete; NEXT cannot choose a successor")
        titles = {}
        for identity, issue in observations.items():
            titles.setdefault(issue.title.strip().casefold(), []).append(identity)
        if any(len(ids) > 1 for title, ids in titles.items() if title):
            diagnostics.append("Identical titles observed; independent scope assessments must distinguish duplicates from separate tasks")
        result = Track(tuple(sorted(snapshots, key=lambda s: s.repository.id)), tuple(candidates), tuple(order), cycles,
                       tuple(diagnostics), digest(previous) if previous else None, selection=selection,
                       selection_complete=membership_complete)
        validate_track(result)
        return result
