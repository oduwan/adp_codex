"""Explicit personal consent and automatic local coordination, no providers.

Setup never starts a model, creates a product branch or writes to GitHub.
Approved feature preparation is deferred until independent policy/scope review
in a separately authorized finite invocation.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import secrets
import time

from .config import safe_path
from .discovery import complete_snapshot
from .discovery_schema import digest
from .enrollment import inspect_project, installer_root, local_checkout, product_roots
from .errors import ADPError
from .git import author, git, value
from .guard_types import Limits, data
from .memory import require_coordination_paths
from .personal_ci import github_ci_required, native_inventory, prescribed_checks
from .personal_github import owned_repository
from .personal_git import administration
from .personal_storage import (INTENT, LIMIT, PersonalBlocked, PersonalState, approval, assert_public,
    complete_setup, create_private, disjoint, load_state, load_with_observation, matches_marker,
    persist_intent, private_directory, read_private, require_plan_evidence, require_track_setup,
    token_parts, validate_plan)
from .policy_schema import branch, product_path
from .project_validation_github import GitHubValidationHTTP
from .schema import encode, fields, require, string
from .storage import atomic, locked, setup_lock_info
from .runtime_limits import measured, operation_scope, settings_for


@dataclass(frozen=True)
class PersonalChoices:
    issue: int
    directory: Path
    paths: tuple[str, ...]
    branch: str | None = None
    workspace: Path | None = None
    commit_message: str | None = None
    commit_body: str = ""
    checks: tuple[str, ...] = ()
    accept_native_job_records: bool = False
    seconds: int = 1800
    use_redundant_copy: bool = False
    backup_repository: str | None = None
    github_ci: bool | None = None
    governing_labels: tuple[str, ...] = ()
    governing_assignees: bool = False
    recoverable_execution: bool = False


@measured("project.governance")
def governance(root, *, _revision="HEAD", _regular_modes=("100644", "100755")):
    """Bounded committed data; no config, workflow or prose is executed."""
    rows = git(root, "ls-tree", "-rz", _revision, limit=1048576).split(b"\0")
    require(len(rows) <= 4097, "Source inventory exceeds the supported bound")
    result = []
    for entry in filter(None, rows):
        info, raw_path = entry.split(b"\t", 1)
        path = raw_path.decode("utf-8", "strict")
        if not (Path(path).name == "AGENTS.md" or path in ("CONTRIBUTING.md", ".github/CODEOWNERS", ".adp.json")
                or path.startswith(".github/workflows/")):
            continue
        mode, kind, oid = info.decode("ascii").split()
        require(mode in ("100644", "100755") and mode in _regular_modes and kind == "blob",
                "Governance must be a committed regular file")
        content = git(root, "cat-file", "blob", oid, limit=65536).decode("utf-8", "strict")
        result.append({"path": path, "object": oid, "content": content})
    require(len(result) <= 64, "Governance inventory exceeds the supported bound")
    return result


def selection(repo, remote, expected_id, transport, *, backlog=None, task=None, accepted=()):
    with operation_scope(settings_for(transport), name="enrollment.selection"):
        return _selection(repo, remote, expected_id, transport, backlog=backlog, task=task, accepted=accepted)


def _selection(repo, remote, expected_id, transport, *, backlog=None, task=None, accepted=()):
    checkout = local_checkout(repo, remote)
    owner = owned_repository(transport, checkout["repository"], expected_id)
    observation = inspect_project(checkout, transport, owner["repository_id"], personal_owner=owner, selection=backlog, task=task, accepted=accepted)
    return observation, owner


def marker(checkout, repository_id, issue_id):
    common = safe_path(Path(value(Path(checkout["path"]), "rev-parse", "--path-format=absolute", "--git-common-dir")))
    return common / "adp-personal" / (digest({"repository": repository_id, "issue": issue_id}) + ".json")


def require_feature_destination(root, feature, selected_branch):
    """Check mutable destination occupancy at planning and before release."""
    require(not feature.exists(), "Do not adopt or overwrite an existing feature destination")
    known = value(root, "for-each-ref", "--format=%(refname)", "refs/heads/" + selected_branch)
    require(not known, "The proposed feature branch already exists; select it explicitly or choose another")


def _require_setup_lock(directory: Path, *, will_open: bool = True) -> None:
    info = setup_lock_info(directory, writing=will_open)
    if info is not None:
        require(info.st_nlink == 1 and not info.st_mode & 0o077, "Unsafe personal enrollment lock")


def _private_enrollment(directory: Path, approved: str | None) -> tuple[PersonalState | None, dict | None]:
    private_directory(directory, missing=True)
    retained = observed = None
    if directory.exists():
        intent_path = directory / INTENT
        if intent_path.exists():
            retained, observed = load_with_observation(directory)
            require(approved == retained.intent["approval"], "Use status/reconnect for the existing enrollment")
        else:
            require(not any(directory.iterdir()), "Do not adopt an unrelated private directory")
        _require_setup_lock(directory, will_open=retained is None or retained.intent["phase"] == "PREPARED")
    return retained, observed


def _marker_present(pointer: Path, directory: Path, approved: str | None) -> bool:
    private_directory(pointer.parent, missing=True)
    existing = read_private(pointer, optional=True)
    if existing is None:
        return False
    require(matches_marker(existing, directory, approved),
            "An existing enrollment cannot be replaced with another directory, plan or budget")
    return True


def require_prepared_coordination(personal: PersonalState, track_link=None) -> None:
    """Ask M1 whether this interrupted setup can still finish its original first claim."""
    effects = personal.admission_plan["effects"]
    observed = require_coordination_paths(personal.directory, Path(effects["store"]), Path(effects["control"]),
                                          Path(effects["inbox"]), setup_ref=effects["memory_ref"],
                                          setup_memory=personal.memory)
    if track_link is not None:
        # A committed or pending initialization already consumed the local link.
        require_track_setup(personal, track_link, allow_unwritten=observed is None or observed["health"] == "UNINITIALIZED")


def require_private_destination(effects: dict, approved: str, *, track_link=None) -> tuple[PersonalState | None, dict | None]:
    """Recheck the approved private paths without creating either location or taking a setup lock."""
    directory = Path(effects["directory"])
    retained, observed = _private_enrollment(directory, approved)
    pointer = Path(effects["marker"])
    if retained is not None:
        # A retained local Track link needs a protected parent, including during setup.
        private_directory(retained.state, missing=True)
    if retained is None or retained.intent["phase"] == "PREPARED":
        _require_setup_lock(pointer.parent)
        # A fresh directory is absent or empty. Only interrupted setup can already have M1 paths.
        if retained is not None:
            require_prepared_coordination(retained, track_link)
    require(_marker_present(pointer, directory, approved) or retained is None,
            "The original personal enrollment marker is missing or changed")
    return retained, observed


def plan_personal(observation, owner, choices: PersonalChoices, *, approved=None,
                  ci_transport=None, clock=None, _execution_contract=None, _admitted=False):
    read_clock = clock or (lambda: int(time.time()))
    now = read_clock()
    checkout, repository = observation.checkout, observation.repository
    root, directory = Path(checkout["path"]), choices.directory
    require(type(choices.issue) is int and choices.issue > 0, "Select one original open issue")
    selected = [issue for issue in observation.snapshot.issues if issue.number == choices.issue and issue.state == "open"]
    require(len(selected) == 1, "Select one observed open issue")
    original = selected[0]
    from .discovery_schema import contract_digest
    require(complete_snapshot(observation.snapshot, (original.identity,)), "Required selected-Issue observation is incomplete")
    require(type(choices.paths) is tuple and 0 < len(choices.paths) <= 32
            and len(set(choices.paths)) == len(choices.paths), "Select the bounded paths needed by the original ticket")
    for path in choices.paths:
        product_path(path)
    require(type(choices.accept_native_job_records) is bool, "Explicit native evidence choice is required")
    require(choices.github_ci is None or type(choices.github_ci) is bool, "Select a boolean GitHub CI policy")
    ci_required = choices.github_ci is True
    require(ci_required or (not choices.checks and not choices.accept_native_job_records),
            "GitHub CI check/provenance options require --github-ci; local tests remain required by the original ticket")
    retained, _ = _private_enrollment(directory, approved)
    roots = product_roots(checkout)
    engine = Path(__file__).resolve().parents[1]
    require(all(disjoint(directory, candidate) for candidate in (*roots, engine, installer_root())),
            "Keep personal state outside product checkouts, Git administration and the trusted engine")
    docs = governance(root)
    # The complete original is the acceptance contract. This opaque criterion
    # names it without rewriting, truncating or inventing acceptance prose.
    from .discovery_schema import compact
    compact(choices.governing_labels, 64, 128)
    require(type(choices.governing_assignees) is bool, "Declare whether assignees govern the task contract")
    contract_policy = {"governing_labels": list(choices.governing_labels), "governing_assignees": choices.governing_assignees}
    criterion = "original-ticket:" + contract_digest(original, **contract_policy)
    current_branch = checkout["ref"].removeprefix("refs/heads/")
    default = repository["default_branch"]
    require(default is not None, "Observe the default branch before feature preparation")
    selected_branch = choices.branch or (current_branch if current_branch != default else f"adp/issue-{choices.issue}")
    branch(selected_branch)
    require(len(selected_branch.split("/")[-1]) <= 96,
            "The selected branch needs a task slug supported by the existing M3 port")
    require(selected_branch != default, "Personal mode never develops on the default branch")
    prepare_feature = current_branch != selected_branch
    require(not value(root, "status", "--porcelain", "--untracked-files=all"), "Select a clean source checkout")
    feature = (choices.workspace or root.parent / (root.name + "-adp-" + str(choices.issue))) if prepare_feature else root
    require(feature.is_absolute() and safe_path(feature) == feature, "Select an absolute normalized feature workspace")
    require(disjoint(feature, directory) and disjoint(feature, engine) and disjoint(feature, installer_root()),
            "Keep feature and private/engine roots separate")
    if prepare_feature:
        require(all(disjoint(feature, candidate) for candidate in roots), "Use an isolated feature workspace")
        require_feature_destination(root, feature, selected_branch)
    else:
        require(feature == root, "Existing feature selection cannot redirect the workspace")
    admitted = False
    if approved:
        pointer = marker(checkout, repository["repository_id"], original.identity.issue_id)
        admitted = _marker_present(pointer, directory, approved) or _admitted
        issued, expires, nonce, _ = token_parts(approved, now, admitted=admitted)
    else:
        require(type(choices.seconds) is int and 60 <= choices.seconds <= 3600, "Select a finite personal window")
        issued, expires, nonce = now, now + choices.seconds, secrets.token_hex(16)
    required = tuple(sorted({name for row in observation.facts["branch_rules"] for name in row["required_check_contexts"]}))
    check_names = tuple(sorted(set(required) | set(choices.checks))) if ci_required else ()
    checks = ()
    inventory, identity_status = {}, "NOT_REQUESTED"
    if ci_required and check_names:
        identity_status = "UNKNOWN"
        if ci_transport is not None:
            try:
                inventory = native_inventory(repository["name"], repository["repository_id"], checkout["ref"],
                                             checkout["head"], ci_transport)
                identity_status = "OBSERVED"
            except (ADPError, OSError):
                # An unpublished SHA or unavailable API is not an absent check.
                # Preserve every prescribed name and keep its evidence pending.
                inventory = {}
        checks = prescribed_checks(tuple(name for name in check_names if name in inventory), inventory,
                                   accept_native_job_records=choices.accept_native_job_records)
    check_requirement = "PRESENT" if ci_required else "NOT_REQUIRED"
    if retained is not None:
        require(github_ci_required(retained.plan) == ci_required, "Retain the original approved GitHub CI policy")
        check_requirement = retained.plan["check_requirements"]
    original_data = data(original)
    document_digest = digest(docs)
    commit_message = choices.commit_message or original.title
    string(commit_message, 256)
    require(commit_message.strip(), "Select an actual commit message")
    require(type(choices.commit_body) is str and len(choices.commit_body) <= 2048
            and all(ord(c) >= 32 or c == "\n" for c in choices.commit_body), "Select a bounded commit body")
    require("{" not in choices.commit_body and "}" not in choices.commit_body,
            "Literal commit-body braces are unsupported by the existing M3 template port; do not reinterpret project text")
    public_docs = [{"path": row["path"], "object": row["object"]} for row in docs]
    pointer = marker(checkout, repository["repository_id"], original.identity.issue_id)
    _marker_present(pointer, directory, approved)
    from .backup import selection as backup_selection
    proposed = {
        "schema_version": 3, "mode": "PERSONAL", "repository": repository, "owner": owner,
        "checkout": checkout, "administration": administration(root), "issue": original.number, "issue_id": original.identity.issue_id,
        "original_digest": digest(original_data), "discovery_digest": observation.facts["discovery_digest"],
        "contract_digest": contract_digest(original, **contract_policy), "contract_policy": contract_policy,
        "governance_digest": document_digest, "governance": public_docs,
        "native_prerequisites": [data(edge) for edge in original.relations if edge.confidence == "NATIVE" and edge.kind == "BLOCKED_BY"],
        "admission": "BLOCKED_DEPENDENCY" if any(edge.confidence == "NATIVE" and edge.kind == "BLOCKED_BY"
                                                for edge in original.relations) else "INDEPENDENT_SCOPE_REVIEW_REQUIRED",
        "feature": {"workspace": str(feature), "branch": selected_branch, "prepare": prepare_feature,
                    "preparation": "AFTER_INDEPENDENT_POLICY_REVIEW" if prepare_feature else "EXISTING"},
        "paths": list(choices.paths), "criterion": criterion, "commit_message": commit_message,
        "commit_body": choices.commit_body,
        "checks": [data(check) for check in checks], "check_requirements": check_requirement,
        "required_check_names": list(check_names), "check_identity_status": identity_status,
        "unresolved_check_names": [name for name in check_names if name not in inventory],
        "accept_native_job_records": choices.accept_native_job_records,
        "branch_rules": observation.facts["branch_rules"],
        "operations": ["INSPECT", "EDIT", "STAGE", "COMMIT", "VALIDATE"] + (["BRANCH"] if prepare_feature else []),
        "merge_mode": "MANUAL", "publication": "NOT_DELEGATED", "author": list(author(root)),
        "window": {"issued_at": issued, "expires_at": expires, "nonce": nonce,
                   "maximum_tasks": 1, "maximum_rounds": 1, "maximum_parallel": 1,
                   "scope_reviewers": 1, "developers": 2, "candidate_reviewers": 2, "code_reviewers": 4,
                   "forensic_reviewers": 2,
                   "maximum_check_observations": 4, "worker_seconds": 300},
        "guard": {"limits": data(Limits()), "forensic_backend": "UNSUPPORTED_STOP", "budget_reset": "NOT_PERMITTED"},
        "backup_repository": backup_selection(choices.use_redundant_copy, choices.backup_repository, repository["name"]),
        "effects": {"directory": str(directory), "store": str(directory / "coordination.git"),
                    "control": str(directory / "control"), "inbox": str(directory / "inbox"),
                    "private": str(directory / "private"), "marker": str(pointer), "memory_ref": "refs/heads/adp/personal"},
    }
    require(type(choices.recoverable_execution) is bool, "Explicit clock contract selection is required")
    if choices.recoverable_execution:
        proposed["execution_semantics"] = (_execution_contract if _execution_contract is not None else
            {"version": 3, "task_ms": (expires - issued) * 1000,
                "runtime_limits": settings_for().limits.values(), "reconciliations": 128})
    assert_public(proposed)
    validate_plan(proposed, directory)
    # No worker receives an incomplete original, policy or governance context.
    encode({"original": original_data, "governance": docs, "plan": proposed}, 32768)
    if approved:
        require(approval(proposed) == approved, "Personal plan changed; review the exact current plan")
    require(issued <= read_clock() and (admitted or read_clock() < expires), "Personal plan expired during observation")
    return proposed, original_data, docs


def apply_personal(plan, original, docs, *, approved, authorized, transport, ci_transport=None, clock=None,
                   _track_link=None, _next_record=None):
    from .discovery_schema import contract_digest, typed
    from .discovery_types import Issue
    read_clock = clock or (lambda: int(time.time()))
    now = read_clock()
    # Refuse unsupported representations before marker, intent or track-link writes.
    validate_plan(plan, Path(plan["effects"]["directory"]))
    require(authorized and approved == approval(plan), "Approve the exact personal plan and local memory writes")
    require_plan_evidence(plan, original, docs)
    directory = Path(plan["effects"]["directory"])
    pointer = Path(plan["effects"]["marker"])
    admitted = _marker_present(pointer, directory, approved)
    if _track_link is not None:
        # Internal next-intent composition only: mark the child as track-bound
        # before setup can expose an ENROLLED standalone execution entry point.
        fields(_track_link, "schema_version root index identity directory setup snapshot parent")
        from .policy_schema import fingerprint
        fingerprint(_track_link["index"]); fingerprint(_track_link["snapshot"])
        require(type(_track_link["schema_version"]) is int and _track_link["schema_version"] == 1
                and _track_link["directory"] == plan["effects"]["directory"]
                and _track_link["setup"] == approved and _track_link["identity"] == original["identity"]
                and _track_link["parent"] is not None, "Next setup requires its exact retained track identity")
        from .personal_track import successor_view
        view = successor_view(_track_link, plan, original, retained=_next_record)
        # Historical accounting transfers retain their explicit setup deadline,
        # including across the fresh selection and marker write below.
        admitted = view["schema_version"] == 1
    token_parts(approved, now, admitted=admitted)
    checkout = plan["checkout"]
    observation, owner = selection(Path(checkout["path"]), checkout["remote"],
                                   plan["repository"]["repository_id"], transport, task=plan["issue"])
    if _track_link is not None:
        from .discovery_types import Selection
        from .discovery import selected_member
        index = read_private(Path(_track_link["root"]) / "index.json")
        require(digest(index) == _track_link["index"] and type(index["schema_version"]) is int
                and index["schema_version"] == 2, "Current selector index is required")
        selector = typed(Selection, index["selection"])
        candidates = [i for i in observation.snapshot.issues if i.identity.issue_id == plan["issue_id"]]
        required_fields = (("milestone",) if selector.milestone is not None else ()) + (("labels",) if selector.labels else ())
        require(len(candidates) == 1 and selected_member(selector, candidates[0]) is True
            and candidates[0].identity not in selector.context and complete_snapshot(observation.snapshot, (candidates[0].identity,), fields=required_fields),
            "Current successor left the approved selector or its required fields are incomplete")
    retained = directory / INTENT
    existing = None
    if retained.exists():
        existing = load_state(retained.parent)
        require(approval(existing.admission_plan) == approval(plan) and existing.intent["approval"] == approved,
                "The original enrollment cannot be reapproved or replaced")
        from .personal_storage import _setup_identity
        _setup_identity(existing)
        require((_track_link is not None) == existing.is_successor,
                "Use the original setup route for this enrollment")
        if existing.intent["phase"] == "ENROLLED":
            if _track_link is not None:
                require_track_setup(existing, _track_link)
            candidates = [row for row in observation.snapshot.issues if row.identity.issue_id == plan["issue_id"]]
            require(observation.checkout == checkout and owner == plan["owner"] and len(candidates) == 1
                    and contract_digest(candidates[0], **plan["contract_policy"]) == plan["contract_digest"]
                    and digest(governance(Path(checkout["path"]))) == plan["governance_digest"],
                    "Personal access, original ticket or governance changed")
            return existing
    choices = PersonalChoices(plan["issue"], Path(plan["effects"]["directory"]), tuple(plan["paths"]),
        branch=plan["feature"]["branch"], workspace=Path(plan["feature"]["workspace"]),
        commit_message=plan["commit_message"], commit_body=plan["commit_body"],
        checks=tuple(plan["required_check_names"]),
        accept_native_job_records=plan["accept_native_job_records"],
        seconds=plan["window"]["expires_at"] - plan["window"]["issued_at"],
        use_redundant_copy=plan["backup_repository"] is not None, backup_repository=plan["backup_repository"],
        github_ci=github_ci_required(plan), governing_labels=tuple(plan["contract_policy"]["governing_labels"]),
        governing_assignees=plan["contract_policy"]["governing_assignees"], recoverable_execution="execution_semantics" in plan)
    current, current_original, current_docs = plan_personal(observation, owner, choices,
        approved=approved, ci_transport=ci_transport, clock=read_clock, _execution_contract=plan.get("execution_semantics"),
        _admitted=admitted)
    require(approval(current) == approval(plan) and contract_digest(typed(Issue, current_original), **plan["contract_policy"]) == contract_digest(typed(Issue, original), **plan["contract_policy"])
            and current_docs == docs,
            "Current source, original ticket, policy or personal plan changed")
    setup = {}
    if _track_link is not None:
        from .personal_track import successor_binding
        setup = dict(successor=True, track_binding=successor_binding(_track_link, view))
    token_parts(approved, read_clock(), admitted=admitted)
    create_private(pointer.parent)
    _require_setup_lock(pointer.parent)
    with locked(pointer.parent):
        token_parts(approved, read_clock(), admitted=admitted)
        require(local_checkout(Path(checkout["path"]), checkout["remote"]) == checkout,
                "Checkout changed before personal setup writes")
        if not _marker_present(pointer, directory, approved):
            expected = {"schema_version": 1, "directory": str(directory), "approval": approved}
            atomic(pointer, encode(expected), replace=False)
        resuming = _track_link is not None and retained.exists()
        personal = persist_intent(directory, plan, original, docs, **setup)
        if _track_link is not None:
            from .personal_track import immutable
            local = personal.state / "track-link.json"
            if resuming and local.exists():
                # Never turn a lost link into a first write on a second lookup.
                require_track_setup(personal, _track_link)
            else:
                if resuming:
                    require_prepared_coordination(personal, _track_link)
                immutable(local, _track_link)
        return complete_setup(personal, clock=read_clock, _track_link=_track_link)
