"""Purpose-bound semantic receipts over one actual original Reviewer context."""
from __future__ import annotations

from copy import deepcopy
from dataclasses import replace
import hashlib
from pathlib import Path

from .config import Config
from .discovery import DependencyPlanner, inference_resolved, review_subject
from .discovery_github import (API, SKIPPED_DISCUSSION, body_relations, decision_route, inferred,
    minimum_decision_texts, native_decisions)
from .discovery_schema import contract_digest, digest, key as identity_key, typed, validate_snapshot, work_contract
from .discovery_types import (Candidate, Coverage, Identity, ReadinessReview, Relation, Snapshot,
    Status, Target, Text, Track)
from .errors import ADPError
from .guard_types import Attestation, data
from .personal_enrollment import governance
from .personal_runner import LocalPolicyAdapter, PersonalCoordinator
from .personal_storage import read_private
from .personal_track import immutable, same_observation
from .policy import PolicyProvider
from .policy_adapters import MockRepositoryAdapter, UNKNOWN_REMOTE_REFS
from .policy_types import RepositorySnapshot, SourceClaim
from .schema import fields, key, require
from .ticket_preparation import (PREPARATION, TicketArchive, TicketPreparer, original_scope_subject, preparation_fields,
    preparation_reference, preparation_subject, preparation_value, prepared_packet)
from .ticket_types import Clause, OriginalScope, OriginalTicket, Part, PreparationReview, Proposal


class FrozenObservation:
    def __init__(self, snapshot):
        self.snapshot = snapshot

    def discover(self):
        return self.snapshot


def scope_for(track, identity, paths, checks, *, originals=None):
    originals = track.originals if originals is None else originals
    original = originals[identity]
    reference = track.archive.original_reference(original)
    dependencies = []
    for edge in original.issue.relations:
        if edge.kind == "BLOCKED_BY" and edge.confidence == "NATIVE":
            matches = [i for i, o in originals.items() if o.repository.name == edge.target.repository
                and o.issue.number == edge.target.number and i.issue_id == edge.target.issue_id]
            require(len(matches) == 1, "Original native prerequisite is outside the finite original inventory")
            dependencies.append(matches[0])
    # The reference denotes the COMPLETE original, not a generated replacement
    # acceptance specification. Its interpretation is judged with the full text.
    return OriginalScope(reference, "Complete the unchanged original " + original.issue.url,
        (Clause("objective", "OBJECTIVE", "Complete original title and body retained at " + reference),
         Clause("acceptance", "ACCEPTANCE", "original-ticket:" + original.issue.revision)),
        tuple(paths), tuple(checks), tuple(sorted(dependencies)))


def local_policy_source(personal):
    p = personal.plan
    root = Path(p["checkout"]["path"])
    require(digest(governance(root)) == p["governance_digest"], "Original governance changed before preparation")
    adapter = LocalPolicyAdapter(Config.discover(root, remote=p["checkout"]["remote"], repository_id=personal.repository_id),
        governance=tuple(d["path"] for d in personal.intent["governance"]), fingerprint_worktree=True)
    return adapter, adapter.inspect()


def unsigned_policy(c):
    adapter, snapshot = local_policy_source(c.personal)
    return adapter, snapshot, PersonalCoordinator.plan_claims(c.personal.plan, snapshot, c.rules())


def require_admitted_source(view, snapshot):
    """Bind the frozen source to the admitted checkout and choices, even after a later RUN grant."""
    from .policy_schema import validate_snapshot
    validate_snapshot(snapshot)
    plan = view["plan"]
    checkout = plan["checkout"]
    documents = LocalPolicyAdapter.governance_documents(view["governance"])
    require(snapshot.repository_id == plan["repository"]["repository_id"]
            and snapshot.remote == checkout["remote"] and snapshot.remote_fingerprint == LocalPolicyAdapter.endpoint_digest(checkout)
            and snapshot.source_ref == checkout["ref"] and snapshot.revision == checkout["head"]
            and snapshot.worktree_clean and snapshot.worktree_digest == hashlib.sha256(b"").hexdigest()
            and not snapshot.remote_refs_known and not snapshot.remote_refs and snapshot.diagnostics == UNKNOWN_REMOTE_REFS
            and snapshot.push_relation == "UNKNOWN"
            and snapshot.local_refs == tuple(sorted(snapshot.local_refs, key=lambda ref: ref.name))
            and any(ref.name == snapshot.source_ref and ref.revision == snapshot.revision for ref in snapshot.local_refs)
            and snapshot.documents == tuple(sorted(documents, key=lambda doc: doc.reference)),
            "Original successor policy observation differs")


def admitted_policy(view, saved, *, pending=None):
    plan = view["plan"]
    snapshot = typed(RepositorySnapshot, saved)
    if pending is not None:
        # A partial admission must still match the immutable writer, including
        # its index digest. A completed attachment never reopens this checkout.
        _, current = local_policy_source(pending)
        require(current == snapshot, "Interrupted successor policy observation changed")
    return snapshot, PersonalCoordinator.plan_claims(plan, snapshot, PersonalCoordinator.plan_rules(plan))


def semantic_bundle(track, *, _plan=None, _scope_observed_at=None, _current=None):
    c, p = track.c, (track.personal.admission_plan if not track.c.episode else track.personal.plan)
    row = c.record()
    if row is not None and row["original_review"] is not None:
        # Exact material already supplied to the independent role is a witness,
        # not today's observational view. Currentness is checked separately.
        return c.worker(row["original_review"])["context"]["track_preparation"]
    selected = typed(Identity, track.link["identity"])
    snapshot = track.seed()  # The handoff already admitted dependency context.
    observed = getattr(c, "current_observation", None)
    if _scope_observed_at is not None:
        snapshot = replace(snapshot, observed_at=_scope_observed_at)
    elif observed is not None:
        snapshot = replace(snapshot, observed_at=observed.snapshot.observed_at)
    originals = dict(track.originals)
    current = c.contract_issue() if _current is None else _current
    snapshot = replace(snapshot, issues=tuple(current if i.identity == selected else i for i in snapshot.issues))
    # Construct the exact inputs without writing. Only the Worker owner knows
    # whether this context needs a new request or a retained result.
    validate_snapshot(snapshot)
    issues = {i.identity: i for i in snapshot.issues}
    originals[selected] = OriginalTicket(snapshot.repository, issues[selected], snapshot.observed_at)
    seen = {selected}
    lineage = track.admission()
    external = track.admitted_reviews()
    # Retain only authenticated admission claims for the selected
    # decision and its admitted direct context; a changed contract cannot reuse
    # an old inference disposition.
    own = getattr(c, "current_task_review", None)
    if own is not None:
        external = tuple(r for r in external if r.identity != selected) + (own,)
    elif contract_digest(current, **p["contract_policy"]) != contract_digest(
            next(i for i in track.seed().issues if i.identity == selected), **p["contract_policy"]):
        external = tuple(r for r in external if r.identity != selected)
    confirmed = tuple(i for r in external if r.identity == selected for i in r.confirmed_dependencies)
    # A handoff can omit accepted Issues from discovery. Recover only direct
    # admitted context, from its existing completion/packet/original records.
    needed = set(confirmed) | {Identity(selected.repository_id, edge.target.issue_id) for edge in current.relations
        if edge.kind == "BLOCKED_BY" and edge.confidence == "NATIVE"
        and edge.target.repository == snapshot.repository.name and edge.target.issue_id is not None}
    for completion in lineage["completions"]:
        identity = typed(Identity, completion["identity"])
        if identity in needed:
            packet = track.archive.packet(completion["packet"])
            original = track.archive.original(packet.original_reference)
            require(original.issue.identity == identity and digest(original) == completion["original"],
                "Admitted completion context differs from its accepted original")
            originals[identity], issues[identity] = original, original.issue
    for edge in current.relations:
        if edge.kind == "BLOCKED_BY" and edge.confidence == "NATIVE":
            matches = [i for i in issues.values() if i.number == edge.target.number
                and i.identity.issue_id == edge.target.issue_id and edge.target.repository == snapshot.repository.name]
            require(len(matches) == 1, "Admitted dependency identity unavailable")
            identity = matches[0].identity
            seen.add(identity)
    for identity in confirmed:
        require(identity in issues, "Confirmed prerequisite requires a new track admission")
        seen.add(identity)
    for identity in seen - originals.keys():
        originals[identity] = OriginalTicket(snapshot.repository, issues[identity], snapshot.observed_at)
    external = tuple(r for r in external if r.identity in seen)
    scope = scope_for(track, selected, p["paths"], p["required_check_names"], originals=originals)
    scope = replace(scope, dependencies=tuple(sorted(set(scope.dependencies) | set(confirmed))))
    # Use the exact witnessed selected Issue in the immutable role context.
    snapshot = replace(snapshot, issues=(originals[selected].issue,),
        pulls=tuple(pull for pull in snapshot.pulls if any(r.kind == "PULL_REQUEST" and r.target.issue_id == pull.identity.issue_id for r in current.relations)))
    require(snapshot.repository.checkout_sha == p["checkout"]["head"]
            and snapshot.repository.checkout_ref == p["checkout"]["ref"], "Preparation source differs from the approved window")
    # Admission's original snapshot is immutable. Mechanical predecessor proof
    # summaries are frozen into that exact semantic bundle before its Reviewer.
    completions = lineage["completions"]
    return {"schema_version": 2, "selected": data(selected), "snapshot": data(snapshot), "contract_policy": p["contract_policy"],
        "originals": [data(o) for i, o in sorted(originals.items()) if i in seen], "scope": data(scope),
        "policy_snapshot": lineage["policy_snapshot"], "policy_sources": lineage["policy_sources"],
        "proposal": {"parts": [data(Part("original", ("objective", "acceptance")))], "changes": [],
            "instructions": [], "exit_conditions": ["Original scope only; missing evidence or authority stops admission."]},
        "completion_observations": completions, "readiness_reviews": [data(r) for r in external], "readiness_review_version": 1,
        "judgment": "Independently assess the selected complete original and every proposed clause/path/check/policy over its admitted baseline. Dependency context and accepted completions are supplied admission facts; do not requalify predecessor work. An opaque criterion refers to ALL selected acceptance, not a reduced replacement. Reject scope additions or unsupported project requirements. This approves preparation only; future Issues need separate operator scope/window and their own original Reviewer."}


def _proposal(scope, revision, policy_digest, bundle):
    return Proposal(scope.original_reference, revision, policy_digest,
        (Part("original", ("objective", "acceptance")),), exit_conditions=tuple(bundle["proposal"]["exit_conditions"]))


def _readiness(identity, scope, references, bundle, observed_at, expires_at):
    return ReadinessReview(identity, scope.goal, tuple(c.text for c in scope.clauses if c.kind == "ACCEPTANCE"),
        references, observed_at=observed_at, expires_at=expires_at,
        governing_labels=tuple(bundle["contract_policy"]["governing_labels"]),
        governing_assignees=bundle["contract_policy"]["governing_assignees"])


def _minimum_coverage(issue, base, decisions, bundle):
    """Fixed Personal discovery routes. Only the selected contract determines decision reads."""
    prefix = "issue:" + identity_key(issue.identity) + ":"
    routes = {"repository", "repository-refresh", "context-stable", "issues", "issues-refresh", "issues-stable",
        "inventory-stable", "pulls", "pulls-refresh", "pulls-stable"}
    routes.update(prefix + name for name in ("timeline", "blocked_by", "sub_issues", "current", "stable",
        "metadata:labels", "metadata:milestone", "metadata:assignees"))
    # A complete read needs at least one digit for pages and a null
    # retry. Shorter failure statuses on these routes carry diagnostics.
    width = "?" * len(issue.revision)
    complete = "?" * len("COMPLETE")
    for row in bundle["snapshot"]["coverage"]:
        if row["name"] in routes:
            yield Coverage(row["name"], complete, row["source"], width, 0)
    local_comments = False
    for reference in decisions:
        _, _, comment, route = decision_route(reference)
        source = API + route
        if comment is None:
            label = prefix + "decision-issue:" + digest(reference)
            yield Coverage(label, complete, source, width, 1)
        else:
            label = prefix + "decision-comment:" + digest(reference)
            source += "/comments"
            if route.lower() == base.lower():
                local_comments = True
            else:
                yield Coverage(prefix + "decision:" + comment, complete, source, width, 1)
            source += "#issuecomment-" + comment
        for suffix in (":contract", ":identity"):
            yield Coverage(label + suffix, complete, source, width, 1)
    if local_comments:
        yield Coverage(prefix + "comments", complete, API + base + "/comments", width, 1)
    else:
        yield Coverage(prefix + "comments", "NOTRUN", API + base + "/comments", width, 0, SKIPPED_DISCUSSION)


def _extra_read(issue):
    """Two minimum comment receipts. Even the shortest document has three rows."""
    width = "?" * len(issue.revision)
    name = "issue:" + identity_key(issue.identity) + ":decision-comment:" + width
    source = API + "/repos/?/?/issues/?/comments#issuecomment-?"
    return tuple(Coverage(name + suffix, "?" * len("COMPLETE"), source, width, 1)
        for suffix in (":contract", ":identity"))


def _minimum_snapshot(original, bundle, selection):
    """Only material that must survive a successful fresh selected-task read."""
    issue = original.issue
    contract = work_contract(issue, **bundle["contract_policy"])
    labels = set(contract["labels"]) | set(selection.labels if selection else ())
    base = f"/repos/{original.repository.name}/issues/{issue.number}"
    decisions = contract["decisions"]
    required, local, direct = native_decisions(issue, decisions)
    coverage = tuple(_minimum_coverage(issue, base, required, bundle))
    blockers = tuple(Relation("BLOCKED_BY", Target(*target), "NATIVE", API + base + "/dependencies/blocked_by")
        for target in contract["prerequisites"])
    body = body_relations(issue.body, original.repository.name, base, required)
    fixed = replace(issue, updated_at="?", state_reason="?", authors=("github-user:?",),
        labels=tuple(sorted(labels)), assignees=tuple(contract["assignees"]),
        milestone=(selection and selection.milestone) or 1, milestone_observed=True,
        labels_observed=True, assignees_observed=True)

    def project(comments, edges, records=coverage):
        related = (edge for c in comments if c.source in required and "#issuecomment-" in c.source
            for edge in inferred(c.body, original.repository.name, c.source))
        selected = replace(fixed, comments=comments, relations=(*blockers, *edges, *related))
        return Snapshot(original.repository, (selected,), (), records, 0)

    terminal = required[-1] if direct and required else None
    comments = tuple(minimum_decision_texts(issue, decisions, terminal=terminal))
    if not local:
        return project(comments, body)

    # A displaced comment can introduce an extra native read before
    # resolution. It can replace the last URL and suppress RELATED edges
    # by citing the target as an authoritative document.
    aliases = tuple(minimum_decision_texts(issue, decisions))
    raw = aliases
    other = tuple(r for r in body if r.kind != "RELATED")
    own = tuple(r for r in body if r.kind == "RELATED" and r.target.repository == original.repository.name
        and r.target.number == issue.number)
    # The final native binding always has a full URL. If none of the
    # contract URLs is fixed, even an ID-only alias needs that much
    # source space somewhere in the list (or an additional native Text).
    if not any(c.source.startswith("https://") for c in aliases):
        for c in aliases:
            if c.source == "?":
                aliases = (*[a for a in aliases if a != c],
                    replace(c, source="https://github.com/?/?/issues/?"))
                break
    extra = _extra_read(issue)
    options = [project(aliases, (*other, *own), coverage + extra)]
    if own:
        # Removing the self-links requires a read of this very Issue.
        documents = tuple(_minimum_coverage(issue, base, (*required, issue.url), bundle))
        contents = issue.title + "\n\n" + issue.body
        if direct and not any(ref == issue.url or text == contents for ref, _, text in decisions):
            # If it was the only extra read it is still the last native
            # Text. Otherwise a further observation must be present.
            document = Text(issue.identity.issue_id, contents, "github-user:?", "?", issue.url)
            options.append(project((*raw, document), other, documents))
            documents += extra
        options.append(project(aliases, other, documents))
    try:
        options.append(project(comments, body))
    except (ADPError, ValueError):
        # Oversized inference excludes this representation, not an alias.
        pass
    return TicketArchive.smallest(options, lambda s: (data(s), data(s.issues[0])))


_SCOPE_REASON = ("Selected scope over admitted task",)


def _task_view(snapshot, issue, scope, reviews, status, reasons):
    candidate = Candidate(issue.identity, issue, snapshot.repository, status, reasons,
        scope.dependencies, (), (), tuple(reviews))
    return Track((snapshot,), (candidate,), (issue.identity,), (), ())


def minimum_outputs(original, bundle, selection, *, expires_at):
    """Wire sizes only. Non-hex markers cannot serve as receipts or decisions."""
    identity = original.issue.identity
    scope = typed(OriginalScope, bundle["scope"])
    width = "?" * len(original.issue.revision)  # 32-byte request IDs and SHA-256 digests in hex
    receipt = dict(reviewer="worker:" + width, reference="personal-track:" + width, subject=width)
    proposal = _proposal(scope, original.issue.revision, width, bundle)
    snapshot = _minimum_snapshot(original, bundle, selection)
    # The fresh observation time is unknown. Both reviews use the same plan expiry.
    readiness = _readiness(identity, scope, tuple(s["reference"] for s in bundle["policy_sources"]), bundle, 0, expires_at)
    track = _task_view(snapshot, snapshot.issues[0], scope, (readiness,), Status.UNKNOWN, _SCOPE_REASON)
    view = data(track)
    selected = view["candidates"][0]
    selected["status"] = "?" * len(Status.READY)
    selected["reviews"][0].update(specification="?" * len("KNOWN"), policy="?" * len("KNOWN"), evidence=receipt)
    review = data(PreparationReview("personal:coordinator", 0, expires_at))
    value = preparation_fields(dict(data(scope), evidence=receipt), data(proposal),
        dict(review, evidence=receipt), [], view, width)
    source = typed(RepositorySnapshot, bundle["policy_snapshot"])
    packet = prepared_packet(original, scope, proposal, track.candidates[0], source, width, PREPARATION + width,
        (scope.clauses, scope.allowed_paths, scope.checks, scope.dependencies))
    return value, data(packet)


def admit_scope(track, bundle, *, expires_at, write=False):
    """Only the selected observation and missing direct originals need freezing."""
    selected = typed(Identity, bundle["selected"])
    originals = [typed(OriginalTicket, row) for row in bundle["originals"]]
    original = next(o for o in originals if o.issue.identity == selected)
    track.archive.admit_scope([o for o in originals if o.issue.identity == selected
        or o.issue.identity not in track.originals],
        minimum_outputs(original, bundle, track.selection, expires_at=expires_at), write=write)


def review_material(context):
    """The selected original appears in context.original, never a second time.

    Retain the full frozen bundle for deterministic derivation. Only the selected
    Issue's actual relation closure is semantic input to this independent role.
    Unknown targets and tentative relations remain unknown, not absent or DONE.
    """
    bundle, original = context["track_preparation"], context["original"]
    snapshot = bundle["snapshot"]
    selected = bundle["selected"]
    require(original["identity"] == selected
            and [i for i in snapshot["issues"] if i["identity"] == selected] == [original]
            and [o["issue"] for o in bundle["originals"] if o["issue"]["identity"] == selected] == [original],
            "Selected original representations differ")
    issues = [] if bundle.get("schema_version", 1) == 1 else [o["issue"] for o in bundle["originals"] if o["issue"]["identity"] != selected]
    pulls, missing = [], []
    pending, seen = ([original], [selected]) if bundle.get("schema_version", 1) == 1 else ([], [selected, *bundle["scope"]["dependencies"]])
    while pending:
        issue = pending.pop(0)
        for relation in issue["relations"]:
            target = relation["target"]
            matches = [i for i in snapshot["pulls"] if i["number"] == target["number"]
                and i["identity"]["issue_id"] == target["issue_id"]] if relation["kind"] == "PULL_REQUEST" else [
                i for i in snapshot["issues"] if i["number"] == target["number"]
                and (target["issue_id"] is None or i["identity"]["issue_id"] == target["issue_id"])]
            if target["repository"] != snapshot["repository"]["name"] or len(matches) != 1:
                missing.append({"relation": relation, "observation": "UNAVAILABLE_OR_AMBIGUOUS"})
                continue
            observed = matches[0]
            if relation["kind"] == "PULL_REQUEST":
                if observed not in pulls:
                    pulls.append(observed)
            elif observed["identity"] not in seen:
                seen.append(observed["identity"])
                issues.append(observed)
                pending.append(observed)
    prefixes = tuple("issue:" + digest(identity) + ":" for identity in seen)
    coverage = [{k: row[k] for k in ("name", "status", "detail", "retry_after")}
                for row in snapshot["coverage"]
                if not row["name"].startswith("issue:") or row["name"].startswith(prefixes)]
    native = {"issues": issues, "pulls": pulls, "unresolved_targets": missing,
        "coverage": coverage, "observed_at": snapshot["observed_at"],
        "completion_observations": [r for r in bundle["completion_observations"] if r["identity"] in seen]}
    interpretations, sources = [], []
    for source in bundle["policy_sources"]:
        rules = source["rules"]
        if rules not in interpretations:
            interpretations.append(rules)
        sources.append({**{k: v for k, v in source.items() if k != "rules"},
                        "interpretation": interpretations.index(rules)})
    scope = {k: v for k, v in bundle["scope"].items() if k not in ("allowed_paths", "checks")}
    require(bundle["scope"]["allowed_paths"] == context["paths"]
            and bundle["scope"]["checks"] == context["prescribed_checks"], "Preparation paths/checks differ")
    return deepcopy({"native_prerequisites": native, "scope": scope, "proposal": bundle["proposal"], "contract_policy": bundle.get("contract_policy", {}),
        "policy": {"interpretations": interpretations, "sources": sources,
            "documents": bundle["policy_snapshot"]["documents"], "diagnostics": bundle["policy_snapshot"]["diagnostics"]},
        **({"readiness_reviews": bundle["readiness_reviews"]} if "readiness_reviews" in bundle else {}), "judgment": bundle["judgment"]})


def reviewed_identities(context):
    # Other related issues can expose ambiguity without receiving a positive
    # readiness judgment. Only the original and its native prerequisite closure
    # are eligible; supplied observations remain independently authenticated.
    material = review_material(context)
    nodes = [context["original"], *material["native_prerequisites"]["issues"]]
    if context["track_preparation"].get("schema_version", 1) == 2:
        return {typed(Identity, context["original"]["identity"]),
            *(typed(Identity, i) for i in context["track_preparation"]["scope"]["dependencies"])}
    pending, identities = [context["original"]], {typed(Identity, context["original"]["identity"])}
    while pending:
        issue = pending.pop(0)
        for relation in issue["relations"]:
            if relation["kind"] != "BLOCKED_BY" or relation["confidence"] != "NATIVE":
                continue
            target = relation["target"]
            if target["repository"] != context["track_preparation"]["snapshot"]["repository"]["name"]:
                continue
            matches = [i for i in nodes if i["number"] == target["number"]
                and i["identity"]["issue_id"] == target["issue_id"]]
            if len(matches) == 1:
                identity = typed(Identity, matches[0]["identity"])
                if identity not in identities:
                    identities.add(identity)
                    pending.append(matches[0])
    return identities


def historical_policy(track, bundle):
    """Authenticate the actual old preparation, not an old operation grant.

    Current operations still use PersonalCoordinator.provider's actual Git
    adapter and M1/M2 safety. The accepted typed snapshot adapter below is only
    the read-only source for re-deriving a historical scope packet.
    """
    c, p = track.c, track.personal.plan
    _, current, claims = unsigned_policy(c)
    frozen = typed(RepositorySnapshot, bundle["policy_snapshot"])
    evidence = {"schema_version": 1, "setup": track.personal.intent["approval"],
        "frozen": data(frozen), "current": data(current), "compared_fields": list(data(frozen))}
    from .personal_track import content
    directory = track.personal.state / "preparation-reobservations"
    require(not directory.exists() or len(list(directory.glob("*.json"))) < 8
            or (directory / (digest(evidence) + ".json")).exists(), "Bounded preparation reobservation archive exhausted")
    content(directory, evidence)  # retain both actual records BEFORE comparison
    expected = tuple(typed(SourceClaim, claim) for claim in bundle["policy_sources"])
    continued = not c.episode and c.personal.grant is not None
    if continued:
        # Reconstruct admission only: original rules/documents, new wrapper
        # lifetime explicitly authorized by the current operator grant.
        claims = tuple(replace(claim, observed_at=p["window"]["issued_at"], expires_at=p["window"]["expires_at"])
                       for claim in expected)
    else:
        require(tuple(claims) == expected, "Reviewed policy interpretation changed")
    if current != frozen:
        require(replace(current, local_refs=frozen.local_refs) == frozen,
                "Original preparation source/governance/index/remote changed")
        old, new = ({r.name: r.revision for r in snapshot.local_refs} for snapshot in (frozen, current))
        target = "refs/heads/" + p["feature"]["branch"]
        changed = {name for name in old.keys() | new.keys() if old.get(name) != new.get(name)}
        require(changed == {target} and target not in old and target in new,
                "Unapproved foreign ref drift cannot be normalized into preparation")
        run = c.record()
        feature = run["actions"].get("feature") if run else None
        require(feature is not None and feature["operation"] == "BRANCH" and feature["target"] == target
                and feature["payload"]["start_revision"] == p["checkout"]["head"]
                and feature["status"] == "OBSERVED" and feature["observation"]["status"] == "PRESENT"
                and feature["observation"]["revision"] == p["checkout"]["head"], "Actual own feature intent/receipt required")
        from .execution_ports import GitExecutionPort
        root = Path(p["checkout"]["path"]) if new[target] == p["checkout"]["head"] else track.personal.feature
        from .personal_git import administration
        port = GitExecutionPort(Config.discover(root, remote=p["checkout"]["remote"], repository_id=track.personal.repository_id),
            bound_git_directory=Path(administration(root)["directory"]["path"]))
        if new[target] == p["checkout"]["head"]:
            observed = port.observe(feature)
            require(observed.status == "PRESENT" and observed.revision == new[target], "Own feature is not currently confirmed")
        else:
            candidates = [action for action in run["actions"].values() if action["operation"] == "COMMIT"
                and action["source_ref"] == target and action["target"] == target]
            matches = [action for action in candidates if (observed := port.observe(action)).status == "PRESENT"
                and observed.revision == new[target] and (action["observation"] is None or action["observation"] == data(observed))]
            require(len(matches) == 1, "Own ref advance needs its actual exact committed intent/observation")
            git_root = Path(p["checkout"]["path"])
            from .git import value
            require(value(git_root, "merge-base", p["checkout"]["head"], new[target]) == p["checkout"]["head"],
                    "Own committed ref does not descend from the admitted original base")
    # This provider has no SafetyAdapter and cannot qualify a Git operation.
    policy = PolicyProvider(MockRepositoryAdapter(frozen), authority=c.authority, clock=c.clock)
    if continued:
        authority = ContextAuthority(track, c.original_approval(), bundle, policy)
        policy.authority = authority
        policy.sources = tuple(replace(claim, evidence=authority.evidence("policy/" + claim.kind.lower(), (claim, frozen)))
                               for claim in claims)
    else:
        policy.sources = tuple(c.authority.source(policy, claim, frozen) for claim in claims)
    return policy


def inferred_reasons(issue, originals, decision):
    unresolved = []
    for relation in issue.relations:
        if relation.kind not in {"BLOCKED_BY", "DUPLICATE_OF", "SUPERSEDED_BY"} or (relation.kind == "BLOCKED_BY" and relation.confidence == "NATIVE"):
            continue
        matches = [o.issue.identity for o in originals if o.repository.name.lower() == relation.target.repository.lower()
            and o.issue.number == relation.target.number and relation.target.issue_id in (None, o.issue.identity.issue_id)]
        target = matches[0] if len(matches) == 1 else None
        if not inference_resolved(relation, decision, target):
            unresolved.append("Tentative " + relation.kind + " requires independent confirmation: " + relation.source)
    return tuple(unresolved)


def require_retained_meaning(track, bundle, *, current=None):
    """A pre-correction READY packet cannot waive unresolved selected meaning."""
    from .personal_storage import PersonalBlocked
    snapshot = typed(Snapshot, bundle["snapshot"])
    selected = typed(Identity, bundle["selected"])
    issue = next(i for i in snapshot.issues if i.identity == selected)
    if not any(r.kind in {"BLOCKED_BY", "DUPLICATE_OF", "SUPERSEDED_BY"}
            and not (r.kind == "BLOCKED_BY" and r.confidence == "NATIVE") for r in issue.relations):
        return
    seed = next(i for i in track.seed().issues if i.identity == selected)
    decisions = track.admitted_reviews() if contract_digest(seed, **bundle["contract_policy"]) == contract_digest(issue, **bundle["contract_policy"]) else ()
    decisions += (tuple(typed(ReadinessReview, row) for row in bundle.get("readiness_reviews", ()))
        if type(bundle.get("readiness_review_version")) is int and bundle["readiness_review_version"] == 1 else
        track.admitted_reviews(snapshot=snapshot, reviews=bundle.get("readiness_reviews", ())))
    decision = current or next((r for r in reversed(decisions) if r.identity == selected), None)
    originals = [typed(OriginalTicket, o) for o in bundle["originals"]]
    if inferred_reasons(issue, originals, decision):
        raise PersonalBlocked("CURRENT_READINESS_REASSESSMENT_REQUIRED",
            "The retained selected packet has unresolved work relationships; retain historical results.")


def admitted_task(snapshot, scope, reviews, bundle):
    """The selected Scope judgment over an existing INIT/NEXT handoff."""
    identity = next(i.identity for i in snapshot.issues if i.identity == reviews[0].identity)
    issue = next(i for i in snapshot.issues if i.identity == identity)
    require(len(reviews) == 1 and not reviews[0].completed, "One selected Scope judgment required")
    decisions = [typed(ReadinessReview, r) for r in bundle.get("readiness_reviews", ()) if r["identity"] == data(identity)]
    require(len(decisions) <= 1, "Conflicting admitted selected decisions")
    decision = decisions[0] if decisions else None
    originals = [typed(OriginalTicket, o) for o in bundle["originals"]]
    unresolved = inferred_reasons(issue, originals, decision)
    return _task_view(snapshot, issue, scope, reviews, Status.NEEDS_SPEC if unresolved else Status.READY,
        tuple(unresolved) or _SCOPE_REASON)


class ContextAuthority:
    """Authenticate wrappers of the exact approved bundle, never arbitrary text."""
    def __init__(self, track, worker, bundle, policy):
        self.track, self.worker, self.bundle = track, worker, bundle
        self.policy = policy
        self.snapshot = typed(Snapshot, bundle["snapshot"])
        self.originals = {o.issue.identity: o for o in (typed(OriginalTicket, row) for row in bundle["originals"])}
        self.receipts = {}

    def subject(self, purpose, payload):
        """Closed typed, lossless projection; never attest a caller's hash."""
        expected = typed(OriginalScope, self.bundle["scope"])
        snapshot = self.snapshot
        if purpose in {"policy/" + source["kind"].lower() for source in self.bundle["policy_sources"]}:
            require(not self.track.c.episode and self.track.personal.grant is not None,
                    "Current continuation grant required for admission wrappers")
            claim, frozen = payload
            require(type(claim) is SourceClaim and claim.evidence is None
                    and data(frozen) == self.bundle["policy_snapshot"], "Unseen admission policy snapshot")
            window = self.track.personal.plan["window"]
            originals = tuple(typed(SourceClaim, row) for row in self.bundle["policy_sources"])
            require(claim in tuple(replace(row, observed_at=window["issued_at"], expires_at=window["expires_at"])
                                   for row in originals)
                    and purpose == "policy/" + claim.kind.lower(), "Unseen admission policy interpretation")
            return self.policy.source_subject(claim, frozen)
        if purpose == "ticket/original-scope":
            require(type(payload) is OriginalScope and replace(payload, evidence=None) == expected,
                    "Unseen original-scope interpretation")
            return original_scope_subject(payload)
        if purpose == "discovery/readiness":
            require(type(payload) is ReadinessReview, "Typed readiness body required")
            external = tuple(typed(ReadinessReview, r) for r in self.bundle.get("readiness_reviews", ()))
            if payload.identity != typed(Identity, self.bundle["selected"]):
                for reviewed in external:
                    reference = replace(reviewed, evidence=None)
                    if replace(payload, evidence=None) == reference:
                        return review_subject((snapshot,), payload)
            completed = {typed(Identity, row["identity"]) for row in self.bundle["completion_observations"]}
            require(payload.identity in reviewed_identities(self.worker["context"])
                    and payload.identity in completed | {typed(Identity, self.bundle["selected"])}, "Unreviewed future original")
            original = self.originals[payload.identity]
            reference = ReadinessReview(payload.identity, "Complete the unchanged original " + original.issue.url,
                ("original-ticket:" + original.issue.revision,), tuple(s["reference"] for s in self.bundle["policy_sources"]),
                specification="KNOWN", policy="KNOWN", completed=payload.identity in completed,
                observed_at=snapshot.observed_at, expires_at=self.track.personal.plan["window"]["expires_at"],
                governing_labels=tuple(self.bundle["contract_policy"]["governing_labels"]),
                governing_assignees=self.bundle["contract_policy"]["governing_assignees"])
            require(replace(payload, evidence=None) == reference, "Readiness adds unreviewed semantic claims/time/authority")
            return review_subject((snapshot,), payload)
        require(purpose == "ticket/preparation" and type(payload) is tuple and len(payload) == 5,
                "Unsupported preparation evidence purpose/body")
        original, scope, proposal, review, observed_track = payload
        selected = typed(Identity, self.bundle["selected"])
        require(original == self.originals[selected]
                and type(scope) is OriginalScope and replace(scope, evidence=None) == expected
                and self.verify(scope.evidence, purpose="ticket/original-scope", subject=original_scope_subject(scope)),
                "Preparation original/scope differs from the independently judged body")
        inspection = self.policy.inspect_repository()
        require(not inspection.conflicts and inspection.sources
                and data(inspection.snapshot) == self.bundle["policy_snapshot"], "Preparation policy/source changed")
        expected_proposal = Proposal(expected.original_reference, original.issue.revision, inspection.digest,
            (Part("original", ("objective", "acceptance")),), exit_conditions=tuple(self.bundle["proposal"]["exit_conditions"]))
        require(proposal == expected_proposal and type(review) is PreparationReview
                and replace(review, evidence=None) == PreparationReview("personal:coordinator", snapshot.observed_at,
                    self.track.personal.plan["window"]["expires_at"]), "Unseen preparation changes/partition/instructions/time")
        require(type(observed_track) is Track and observed_track.snapshots == (snapshot,), "Unreviewed discovery context")
        reviews = tuple(r for candidate in observed_track.candidates for r in candidate.reviews)
        for readiness in reviews:
            require(self.verify(readiness.evidence, purpose="discovery/readiness", subject=review_subject((snapshot,), readiness)),
                    "Unverified readiness in preparation")
        replanned = admitted_task(snapshot, expected, reviews, self.bundle) if self.bundle["schema_version"] == 2 else DependencyPlanner(authority=self, clock=self.track.c.clock).plan((snapshot,), reviews=reviews)
        require(replanned == observed_track, "Preparation is not the actual reviewed M4 derivation")
        return preparation_subject(original, scope, proposal, review, observed_track)

    def evidence(self, purpose, payload):
        c = self.track.c
        c.live()
        require(c.original_approval() == self.worker, "Actual original Reviewer differs")
        require(self.worker["context"].get("track_preparation") == self.bundle
                and semantic_bundle(self.track, _plan=self.track.c.worker_plan(self.worker)) == self.bundle, "Preparation semantic projection changed")
        c.workers.actual(self.worker, approval=True, accounted=True)
        subject = self.subject(purpose, payload)
        principal = "worker:" + self.worker["request"]["id"]
        from .personal_workers import model_context
        proof = Attestation(principal, "personal-track:" + digest({"bundle": self.bundle,
            "visible": model_context("original", self.worker["context"]),
            "worker": self.worker["observation"], "purpose": purpose, "subject": subject}), subject)
        self.receipts[purpose, subject] = (proof, payload)
        return proof

    def verify(self, evidence, *, purpose, subject):
        retained = self.receipts.get((purpose, subject))
        if retained is None or retained[0] != evidence:
            return False
        self.track.c.live()
        self.track.c.workers.actual(self.worker, approval=True, accounted=True)
        require(self.worker["context"].get("track_preparation") == self.bundle
                and semantic_bundle(self.track, _plan=self.track.c.worker_plan(self.worker)) == self.bundle, "Current approved preparation context differs")
        require(self.subject(purpose, retained[1]) == subject, "Exact typed preparation subject differs")
        return True


def retained_preparation(track, worker, originals):
    """Existing immutable packet authentication, without another native/planner pass."""
    c = track.c
    bundle = worker["context"]["track_preparation"]
    retained = read_private(c.personal.state / "prepared-track.json", optional=True)
    require(retained is not None, "Selected task has no retained prepared admission")
    fields(retained, "schema_version packet worker bundle")
    packet = track.archive.packet(retained["packet"])
    require(retained["schema_version"] == 1 and retained["worker"] == worker["request"]["id"]
            and retained["bundle"] == digest(bundle),
            "Original independently prepared admission changed")
    archived = track.archive.preparation(packet.preparation_reference)
    expected, candidate = _reviewed_packet(track, worker, originals, packet.preparation_reference, archived)
    require(packet == expected, "Retained complete packet differs from its original reviewed preparation")
    return packet, retained, candidate


def _reviewed_packet(track, worker, originals, reference, archived):
    """Derive the exact packet from a witnessed preparation, including after a lost write."""
    from .ticket_preparation import validate_proposal
    c = track.c
    selected = typed(Identity, track.link["identity"])
    bundle = worker["context"]["track_preparation"]
    scope = typed(OriginalScope, archived["scope"])
    proposal = typed(Proposal, archived["proposal"])
    review = typed(PreparationReview, archived["review"])
    historical_track = typed(Track, archived["track"])
    original = originals[selected]
    require(scope.original_reference == track.archive.reference(original)
            and scope.allowed_paths == tuple(c.personal.admission_plan["paths"])
            and scope.checks == tuple(c.personal.admission_plan["required_check_names"]),
            "Original independently prepared admission changed")
    # Bind the whole envelope, including the version and the empty Personal
    # additions list. Neither is part of the independent review subject.
    canonical = preparation_value(original, scope, proposal, review, (), historical_track)
    require(preparation_reference(canonical) == reference, "Retained preparation envelope differs")
    subject = canonical["subject"]
    issues = [i for snapshot in historical_track.snapshots for i in snapshot.issues if i.identity == selected]
    candidates = [i for i in historical_track.candidates if i.identity == selected]
    require(data(replace(scope, evidence=None)) == bundle["scope"]
            and [data(part) for part in proposal.parts] == bundle["proposal"]["parts"]
            and not proposal.changes and not proposal.instructions
            and list(proposal.exit_conditions) == bundle["proposal"]["exit_conditions"]
            and proposal.expected_issue_revision == original.issue.revision
            and len(historical_track.snapshots) == 1
            and historical_track.snapshots[0].repository == typed(Snapshot, bundle["snapshot"]).repository
            and len(issues) == len(candidates) == 1
            and contract_digest(issues[0], **bundle.get("contract_policy", {}))
                == contract_digest(original.issue, **bundle.get("contract_policy", {})),
            "Retained preparation adds unreviewed semantic material")
    from .personal_workers import model_context
    evidence = Attestation("worker:" + worker["request"]["id"], "personal-track:" + digest({"bundle": bundle,
        "visible": model_context("original", worker["context"]), "worker": worker["observation"],
        "purpose": "ticket/preparation", "subject": subject}), subject)
    require(review.evidence == evidence, "Retained preparation is not the actual independent judgment")
    candidate = candidates[0]
    snapshot = typed(RepositorySnapshot, bundle["policy_snapshot"])
    expected = prepared_packet(original, scope, proposal, candidate, snapshot, subject, reference,
        validate_proposal(original, scope, proposal))
    require(candidate.status == Status.READY and not historical_track.cycles,
            "Retained complete packet differs from its original reviewed preparation")
    require_retained_meaning(track, bundle, current=getattr(c, "current_task_review", None))
    return expected, candidate


def selected_admission(track):
    """Project the actual Scope/TicketPreparer judgment, never new authority."""
    c = track.c
    worker = c.original_approval()
    require(worker["context"]["original"] == data(c.contract_issue()),
        "Original Reviewer did not inspect the current contract")
    bundle = worker["context"]["track_preparation"]
    originals = {o.issue.identity: o for o in (typed(OriginalTicket, row) for row in bundle["originals"])}
    packet, retained, candidate = retained_preparation(track, worker, originals)
    reviews = [r for r in candidate.reviews if r.identity == packet.identity]
    require(len(reviews) == 1 and reviews[0].specification == reviews[0].policy == "KNOWN"
        and not reviews[0].completed and reviews[0].evidence is not None
        and reviews[0].evidence.reviewer == "worker:" + worker["request"]["id"],
        "Selected READY lacks its actual independent Scope judgment")
    return {"identity": data(packet.identity), "status": candidate.status, "readiness": data(reviews[0]),
        "scope_review": {"request": worker["request"]["id"], "receipt": worker["observation"]["receipt"],
            "judgment": worker["observation"]["result"]},
        "packet": retained["packet"], "preparation": packet.preparation_reference, "bundle": retained["bundle"],
        "original_issue_revision": packet.original_issue_revision,
        "work_version": contract_digest(c.contract_issue(), **c.personal.plan["contract_policy"]),
        "applicability": "UNCHANGED_ADMITTED_WORK; CURRENT_EXECUTION_AND_ACCEPTANCE_HAVE_SEPARATE_GATES",
        "permission": "READINESS_ONLY; NOT_EXECUTION_OR_PRODUCT_ACCEPTANCE"}


def prepare(track, *, new_scope=False):
    c = track.c
    worker = c.original_approval()
    bundle = worker["context"]["track_preparation"]
    require(worker["context"]["original"] == data(c.contract_issue()), "Original Reviewer did not inspect the current contract")
    originals = {o.issue.identity: o for o in (typed(OriginalTicket, row) for row in bundle["originals"])}
    retained = read_private(c.personal.state / "prepared-track.json", optional=True)
    if retained is not None:
        # Completed admission is an immutable fact, not an expired operation
        # ALLOW. Current effects still use current c.live/M3/port fences.
        packet, _, _ = retained_preparation(track, worker, originals)
        c.fresh()
        return packet
    current = c.fresh()
    require(current.repository == track.index["repository"], "Admission repository changed")
    c.original_matches(next(i for i in current.snapshot.issues if i.identity == typed(Identity, bundle["selected"])))
    policy = historical_policy(track, bundle)
    inspection = policy.inspect_repository()
    require(not inspection.conflicts and inspection.sources, "Reviewed current policy is not verified")
    # The run journal names the accounted Reviewer before either archive write.
    # On a cold retry the current snapshot and grant can have different times.
    interrupted = None if new_scope else track.archive.preparation_for("worker:" + worker["request"]["id"])
    if interrupted is not None:
        reference, archived = interrupted
        packet, _ = _reviewed_packet(track, worker, originals, reference, archived)
        packet_reference = track.archive.save_prepared(archived, packet)
    else:
        packet, packet_reference = _prepare_current(track, worker, originals, current, policy, inspection)
    immutable(c.personal.state / "prepared-track.json", {"schema_version": 1, "packet": packet_reference,
        "worker": worker["request"]["id"], "bundle": digest(bundle)})
    track.originals[packet.identity] = originals[packet.identity]
    return packet


def _prepare_current(track, worker, originals, current, policy, inspection):
    c = track.c
    bundle = worker["context"]["track_preparation"]
    authority = policy.authority if isinstance(policy.authority, ContextAuthority) else ContextAuthority(track, worker, bundle, policy)
    if bundle["schema_version"] == 2:
        selected = typed(Identity, bundle["selected"])
        authority.snapshot = replace(current.snapshot,
            issues=tuple(i for i in current.snapshot.issues if i.identity == selected))
    snapshot = authority.snapshot
    scope = typed(OriginalScope, bundle["scope"])
    scope = replace(scope, evidence=authority.evidence("ticket/original-scope", scope))
    identity = typed(Identity, bundle["selected"])
    original = originals[identity]
    review = _readiness(identity, scope, tuple(s.reference for s in inspection.sources), bundle,
        snapshot.observed_at, c.personal.plan["window"]["expires_at"])
    review = replace(review, specification="KNOWN", policy="KNOWN")
    review = replace(review, evidence=authority.evidence("discovery/readiness", review))
    reviews = [review]
    planner = DependencyPlanner(authority=authority, clock=c.clock)
    track_view = admitted_task(snapshot, scope, reviews, bundle)
    candidate = track_view.candidates[0]
    proposal = _proposal(scope, candidate.issue.revision, inspection.digest, bundle)
    # Evidence/true policy hashes are mechanical wrappers. All semantic fields
    # must project losslessly to the actual independently approved context.
    require(data(replace(scope, evidence=None)) == bundle["scope"]
            and [data(part) for part in proposal.parts] == bundle["proposal"]["parts"] and not proposal.changes
            and not proposal.instructions and proposal.exit_conditions == tuple(bundle["proposal"]["exit_conditions"])
            and proposal.expected_issue_revision == originals[candidate.identity].issue.revision,
            "Preparation adds unseen semantic content")
    review = PreparationReview("personal:coordinator", snapshot.observed_at, c.personal.plan["window"]["expires_at"])
    review = replace(review, evidence=authority.evidence("ticket/preparation",
        (originals[candidate.identity], scope, proposal, review, track_view)))
    preparer = TicketPreparer(adapters=(FrozenObservation(snapshot),), planner=planner, policy=policy,
        authority=authority, archive=track.archive, clock=c.clock)
    result = preparer.prepare(scope, proposal, review, readiness_reviews=tuple(reviews), _admitted=track_view)
    require(result.status == Status.READY and result.packet is not None, "Actual TicketPreparer refused the original admission")
    return result.packet, result.packet_reference
