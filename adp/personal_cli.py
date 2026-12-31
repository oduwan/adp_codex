"""One explicit personal protocol shared by the managed CLI and Codex Skill.

Arguments are operator choices; no user-authored JSON or provider is loaded.
The default signed-provider paths remain separate and unchanged.
"""
from __future__ import annotations

from pathlib import Path
import re
import hashlib
import time
import math

from .discovery_schema import digest
from .enrollment import Blocked, local_checkout
from .enrollment_cli import discovery_token
from .errors import ADPError, CanonicalPermissionError
from .personal_enrollment import PersonalChoices, apply_personal, plan_personal, selection
from .git import value
from .personal_github import PersonalGitHubRead
from .personal_runner import PersonalCoordinator
from .personal_storage import PersonalBlocked, approval, assert_public, load_state, read_private
from .personal_storage import REFUSALS
from .project_validation_github import GitHubValidationHTTP
from .schema import require
from .request_accounting import HTTP_METHODS
from .runtime_limits import (ACCOUNTING_STAGES, EFFECT_STAGES, OBSERVATION_STAGES, BUDGET_REFUSALS,
    DIAGNOSTIC_REASONS, REQUEST_STAGES, ROUTE_CATEGORIES,
    BudgetRefusal, causal_details, capture_measurements, load_runtime_limits)

ACTIONS = ("inspect", "plan", "apply", "status", "doctor", "preview", "reconnect", "run", "resume", "handoff", "cancel", "supersede")
ADVANCE = ("advance-preview", "advance")
STATUSES = ("status", "track-status", "publication-status", "product-status", "report-status", "task-time-preview")
TASK_TIME = ("task-time-preview", "reset-task-time")


def _read_transports(token):
    settings = load_runtime_limits()
    return (PersonalGitHubRead(token, runtime_settings=settings),
            GitHubValidationHTTP(token, runtime_settings=settings))
PUBLICATION = ("publication-preview", "publish", "publication-status")
ARCHIVAL = ("archive-preview",)
from .personal_product_cli import PRODUCT
from .personal_track_cli import TRACK, WRITES
from .personal_recovery_cli import ACTIONS as RECOVERY, WRITES as RECOVERY_WRITES


def choices(parser):
    parser.add_argument("--personal", action="store_true", help="Explicit operator-managed local-draft mode; no signed provider")
    parser.add_argument("--path", action="append", default=[], help="Original-ticket source path, repeat for each admitted path")
    parser.add_argument("--feature-branch", help="Exact proposed feature branch, interpreted against existing governance")
    parser.add_argument("--feature-workspace", type=Path, help="Approved isolated local feature worktree")
    parser.add_argument("--commit-message", help="Actual selected commit subject, not a new repository rule")
    parser.add_argument("--commit-body", default="")
    from argparse import BooleanOptionalAction
    parser.add_argument("--github-ci", action=BooleanOptionalAction, default=None,
                        help="Require native GitHub CI; omitted/false skips CI observation")
    parser.add_argument("--check", action="append", default=[], help="Existing project-prescribed native check name")
    parser.add_argument("--accept-native-job-records", action="store_true", help="Explicitly accept native job records as attempts, preserving unknown test counts")
    parser.add_argument("--seconds", type=int, default=None, help="Original or explicitly continued finite personal window, 60..3600 seconds")
    parser.add_argument("--recoverable-execution", action="store_true", help="Select cumulative active task time and durable continuation decisions for a new plan")
    parser.add_argument("--use-redundant-copy", action="store_true", help="Best-effort portable backup after actual PR open/completion only")
    parser.add_argument("--backup-repository", help="Optional GitHub owner/repo; requires backup opt-in")


def add_commands(commands):
    command = commands.add_parser("personal", help="Opt-in owned personal project setup and one finite local draft")
    stages = command.add_subparsers(dest="enroll_command", required=True)
    stages.add_parser("capabilities")
    for action in ACTIONS:
        parser = stages.add_parser(action)
        parser.add_argument("--repo", type=Path, required=True)
        parser.add_argument("--remote", required=True)
        parser.add_argument("--github-id")
        parser.add_argument("--issue", type=int)
        parser.add_argument("--directory", type=Path)
        parser.add_argument("--token-env", default="GH_TOKEN")
        parser.add_argument("--approve")
        parser.add_argument("--authorize-memory-write", action="store_true")
        parser.add_argument("--reviewed")
        parser.add_argument("--authorize-execution", action="store_true")
        parser.add_argument("--for-operation", choices=("run", "resume", "handoff", "cancel", "supersede"))
        parser.add_argument("--check-runtime", action="store_true")
        choices(parser)
    publication_commands(stages)


def publication_commands(stages, *, codex=False):
    advance_commands(stages, codex=codex)
    from .personal_recovery_cli import commands as recovery_commands
    recovery_commands(stages, codex=codex)
    for action in ARCHIVAL:
        parser = stages.add_parser(action, help="Read-only expired NOTRUN archival proposal; no mutation authority")
        parser.add_argument("--repo", type=Path, required=True)
        parser.add_argument("--remote", required=True)
        parser.add_argument("--directory", type=Path, required=True)
        parser.add_argument("--github-id")
        parser.add_argument("--issue", type=int)
        parser.add_argument("--request", required=True)
        parser.add_argument("--checkpoint")
        parser.add_argument("--expected-proposal")
        if codex:
            parser.add_argument("--personal", action="store_true", required=True)
    from .personal_track_cli import commands as track_commands
    track_commands(stages, codex=codex)
    from .personal_product_cli import commands as product_commands
    product_commands(stages, codex=codex)
    for action in PUBLICATION + TASK_TIME:
        parser = stages.add_parser(action, help="Local task-time reset" if action in TASK_TIME else "Separately approved personal GitHub feature publication")
        parser.add_argument("--repo", type=Path, required=True)
        parser.add_argument("--remote", required=True)
        parser.add_argument("--directory", type=Path, required=True)
        parser.add_argument("--github-id")
        parser.add_argument("--issue", type=int)
        if codex:
            parser.add_argument("--personal", action="store_true", required=True)
        if action == "publish":
            parser.add_argument("--reviewed", required=True, help="Exact publication material approval, or original approval for observation-only reconciliation")
            parser.add_argument("--reconcile-only", action="store_true", help="Observe/account only the original effect; close task timing only on authenticated quiescence; never dispatch or refill")
            parser.add_argument("--authorize-memory-write", action="store_true", help="Explicit local accounting approval; no renewed GitHub authority")
            parser.add_argument("--authorize-publication", action="store_true")
            parser.add_argument("--assume-administrative-quiescence", action="store_true")
            parser.add_argument("--confirm-project-publication-rules", action="store_true")
            parser.add_argument("--accept-plan-unavailable", action="store_true", help="Separately accept the exact proposal's private personal plan limitation; waive no project requirement")
        elif action == "reset-task-time":
            parser.add_argument("--reviewed", required=True, help="Exact approval from task-time-preview")
            parser.add_argument("--authorize-memory-write", action="store_true", help="Explicit task-time reset only; no execution or external authority")


def advance_commands(stages, *, codex=False):
    for action in ADVANCE:
        p = stages.add_parser(action, help="One explicitly delegated finite foreground slice of the existing personal executor")
        p.add_argument("--repo", type=Path, required=True)
        p.add_argument("--remote", required=True)
        p.add_argument("--directory", type=Path, required=True)
        p.add_argument("--github-id")
        p.add_argument("--issue", type=int)
        if codex:
            p.add_argument("--personal", action="store_true", required=True)
        p.add_argument("--stop-after", choices="RUN PUSH PR CI REVIEW MERGE COMPLETE REPORT NEXT".split(), default="REVIEW")
        p.add_argument("--allow-operation", choices="RUN PUSH PR CI REVIEW CORRECT MERGE COMPLETE REPORT NEXT".split(), action="append", default=[])
        p.add_argument("--title")
        p.add_argument("--body")
        for flag in ("authorize-memory-write", "assume-administrative-quiescence", "confirm-project-rules",
                     "accept-plan-unavailable", "accept-native-job-records", "confirm-no-required-checks",
                     "delegate-merge", "accept-head-atomic-base-observed", "confirm-project-acceptance"):
            p.add_argument("--" + flag, action="store_true")
        p.add_argument("--merge-method", choices=("merge", "squash"), default="merge")
        p.add_argument("--completion-reviewed", help="Existing actual observed completion proposal; never future acceptance")
        p.add_argument("--reassess-review", help="Separately authorize an independent reassessment of this unsuccessful Product request")
        p.add_argument("--replan-code", help="Explicitly select one settled, never-launched Code request; retain all original charges")
        p.add_argument("--resolve-development-evidence", help="Explicitly select one accounted initial Developer UNKNOWN after supplying its actual admission")
        p.add_argument("--next-issue", type=int)
        p.add_argument("--path", action="append", default=[])
        p.add_argument("--feature-branch")
        p.add_argument("--feature-workspace", type=Path)
        p.add_argument("--commit-message")
        p.add_argument("--commit-body", default="")
        p.add_argument("--check", action="append", default=[])
        from argparse import BooleanOptionalAction
        p.add_argument("--github-ci", action=BooleanOptionalAction, default=None, help="Successor policy; omitted inherits the track")
        p.add_argument("--next-seconds", type=int)
        p.add_argument("--next-reviewed")
        p.add_argument("--setup-approved")
        if action == "advance":
            p.add_argument("--reviewed", required=True)
            p.add_argument("--authorize-execution", action="store_true")


def advance_dispatch(args, personal, *, transport, ci_transport, runtime, clock, publication_transport):
    from .personal_runner import AdvanceSelection
    from .personal_product_review import ProductCoordinator
    from .personal_report import PersonalReport
    reporting = (args.stop_after == 'REPORT' and 'REPORT' in args.allow_operation
        and PersonalReport.has_terminal_evidence(personal))
    c = ProductCoordinator(personal, transport, ci_transport, runtime=runtime, clock=clock, _track=not reporting)
    if (args.stop_after == "NEXT" and "NEXT" in args.allow_operation
            and c.track is not None and c.track.next_record() is None):
        c.track.require_report(None, publication_transport, local_only=True)
    successor = None
    require(args.next_issue is not None or args.github_ci is None, "CI policy changes require a separately approved successor scope")
    if args.next_issue is not None:
        require(c.track is not None and args.next_seconds is not None, "Supply exact current successor scope and its new finite window")
        from .personal_track_cli import next_choices
        successor = next_choices(args, personal, c.track, seconds=args.next_seconds)
    selected = AdvanceSelection(operations=tuple(args.allow_operation), stop_after=args.stop_after, title=args.title, body=args.body,
        authorize_memory=args.authorize_memory_write, assume_quiescence=args.assume_administrative_quiescence,
        confirm_rules=args.confirm_project_rules, accept_plan_unavailable=args.accept_plan_unavailable,
        accept_native=args.accept_native_job_records, confirm_no_checks=args.confirm_no_required_checks,
        delegate_merge=args.delegate_merge, merge_method=args.merge_method, accept_envelope=args.accept_head_atomic_base_observed,
        completion_reviewed=args.completion_reviewed, confirm_acceptance=args.confirm_project_acceptance,
        next_choices=successor, next_reviewed=args.next_reviewed, setup_approved=args.setup_approved,
        reassess_review=args.reassess_review, replan_code=args.replan_code,
        resolve_development=args.resolve_development_evidence)
    if args.enroll_command == "advance-preview":
        return c.advance_preview(selected, transport=publication_transport)
    return c.advance(selected, reviewed=args.reviewed, authorized=args.authorize_execution, transport=publication_transport)


def resuming(args):
    return args.enroll_command == "resume" or getattr(args, "for_operation", None) == "resume"


def retained(args, *, resolve=True):
    reporting = args.enroll_command.startswith('report') or (args.enroll_command in ADVANCE
        and args.stop_after == 'REPORT' and 'REPORT' in args.allow_operation)
    directory = args.directory
    if directory is None:
        require(args.github_id is not None and getattr(args, "issue", None) is not None,
                "Select --directory, or the original --github-id and --issue for reconnect")
        # Opaque issue identity comes only from the retained marker's enrollment,
        # never from a guessed issue-number-to-node-ID conversion.
        common = Path(value(args.repo, "rev-parse", "--path-format=absolute", "--git-common-dir"))
        candidates = []
        if (common / "adp-personal").exists():
            paths = list((common / "adp-personal").glob("*.json"))
            require(len(paths) <= 32, "Personal marker inventory exceeds bounds")
            for path in paths:
                pointer = read_private(path)
                personal = load_state(Path(pointer["directory"]))
                if personal.repository_id == args.github_id and personal.plan["issue"] == args.issue:
                    candidates.append(personal.directory)
        require(len(candidates) == 1, "Select the original private enrollment directory")
        directory = candidates[0]
    personal = load_state(directory)
    if resuming(args) and personal.intent["kind"] == "PERSONAL":
        from .personal_report import PersonalReport
        reporting = PersonalReport.has_terminal_evidence(personal)
    checkout = local_checkout(args.repo, args.remote, _allow_detached=(reporting or
        args.enroll_command in ("status", "preview") and getattr(args, "for_operation", None) == "resume"))
    p = personal.plan
    require(args.github_id in (None, personal.repository_id) and getattr(args, "issue", None) in (None, p["issue"])
            and checkout["repository"] == p["repository"]["name"] and checkout["remote"] == p["checkout"]["remote"]
            and str(args.repo.absolute()) in (p["checkout"]["path"], p["feature"]["workspace"]),
            "Reconnect only to the exact personal repository, issue and selected workspace")
    if resolve and args.enroll_command not in ARCHIVAL + RECOVERY:
        from .personal_episode import effective
        # Only resolve the existing descriptor here. The selected REPORT binds
        # terminal COMPLETE/current episode authority without replaying its archive.
        personal = effective(personal, _accepted_report=reporting)
    return personal


def run(args, *, transport=None, ci_transport=None, runtime=None, clock=None, publication_transport=None):
    started_at = time.time_ns() // 1_000_000
    with capture_measurements() as capture:
        return _measured_run(args, capture, started_at=started_at, transport=transport, ci_transport=ci_transport, runtime=runtime,
            clock=clock, publication_transport=publication_transport)


def _measured_run(args, capture, *, started_at, transport, ci_transport, runtime, clock, publication_transport):
    from .personal_history_track import READ_TRANSPORT, cli_port
    port, personal = None, None
    # Existing ordinary commands already admit native project reads. Resolve
    # their historical read route before effective() can need it. Archival
    # observation must never initialize credentials or a network adapter.
    if args.enroll_command not in ARCHIVAL + RECOVERY + ("inspect", "plan", "apply", "capabilities"):
        try:
            personal = retained(args, resolve=False)
            port = cli_port(personal, publication_transport)
        except (ADPError, OSError, KeyError, TypeError, ValueError, AttributeError):
            pass  # The ordinary closed subject validation below reports it.
    binding = READ_TRANSPORT.set(port) if port is not None else None
    try:
        result = _run(args, transport=transport, ci_transport=ci_transport, runtime=runtime, clock=clock,
            publication_transport=publication_transport)
        return result
    finally:
        if binding is not None:
            READ_TRANSPORT.reset(binding)
        measured = time.monotonic() - capture["started"]
        diagnostic = _retain_measurements(personal, capture, measured, command=args.enroll_command)
        # Diagnostics cannot change the ordinary result/exit code or authorize
        # anything. Unexpected product exceptions still propagate unchanged.
        if "result" in locals():
            from .personal_result import controller_result
            result[0]["runtime_diagnostics"] = diagnostic
            result[0]["controller"] = controller_result(result[0], result[1], started_at,
                time.time_ns() // 1_000_000, time.monotonic() - capture["started"])


DIAGNOSTIC_RECORD_LIMIT = 16  # Same small tail as request/refusal diagnostics, not runtime policy.


def _retain_diagnostic(state, payload):
    """Best-effort serialization of this private sink, never an execution lease."""
    import fcntl
    import os
    import stat
    from .config import safe_path
    from .personal_storage import private_directory

    private_directory(state)
    path = safe_path(state / 'runtime-diagnostics.lock')
    descriptor = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK, 0o600)
    try:
        info = os.fstat(descriptor)
        require(stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid()
            and not info.st_mode & 0o077 and info.st_nlink == 1, 'Unsafe private diagnostic lock')
        # A concurrent finalizer drops only its diagnostic. No canonical queue,
        # execution authority, blocking wait, retry or stale-lock deletion.
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        _retain_diagnostic_locked(state, payload)
    finally:
        os.close(descriptor)


def _retain_diagnostic_locked(state, payload):
    """Existing private diagnostic owner; no reader in execution or recovery.

    Protect the previous latest and new bytes before replacing latest. Evict
    older records first, so even interrupted writes cannot grow the archive.
    Any failure is caught by the observational caller, never by an effect owner.
    """
    import os
    import re
    import stat
    from .config import safe_path
    from .personal_storage import LIMIT, create_private, evidence_identity
    from .storage import atomic, clear_slot, sync_directory, temporary_slot

    def read(path):
        evidence_identity(path)  # Existing owned, protected, bounded regular file.
        with path.open('rb') as stream:
            raw = stream.read(LIMIT + 1)
        require(len(raw) <= LIMIT, 'Oversized private diagnostic')
        return raw

    def scratch_info(path):
        safe_path(path)
        info = path.lstat()
        require(stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid()
            and not info.st_mode & 0o077 and info.st_size <= LIMIT and info.st_nlink in (1, 2),
            'Unsafe private diagnostic scratch')
        return info

    latest = safe_path(state / 'runtime-diagnostics.json')
    slot = temporary_slot(latest)
    if slot.exists():
        require(scratch_info(slot).st_nlink == 1, 'Unexpected latest diagnostic scratch links')
        clear_slot(latest, LIMIT)
    previous = read(latest) if latest.exists() else None
    retained = {hashlib.sha256(raw).hexdigest() + '.json': raw for raw in
        ((previous, payload) if previous is not None else (payload,))}
    archive = safe_path(state / 'runtime-diagnostics')
    create_private(archive)
    entries, slots = [], []
    with os.scandir(archive) as directory:
        for entry in directory:
            path = safe_path(archive / entry.name)
            require(len(entries) + len(slots) < 2 * DIAGNOSTIC_RECORD_LIMIT,
                'Oversized private diagnostic inventory')
            if re.fullmatch(r'[0-9a-f]{64}\.json', entry.name):
                require(len(entries) < DIAGNOSTIC_RECORD_LIMIT, 'Oversized private diagnostic archive')
                entries.append(path)
            else:
                require(len(slots) < DIAGNOSTIC_RECORD_LIMIT and re.fullmatch(r'\.adp-tmp-[0-9a-f]{64}', entry.name),
                    'Unexpected private diagnostic inventory')
                slots.append((path, scratch_info(path)))
    targets = {temporary_slot(path).name: path for path in entries}
    scratch = {slot.name: info for slot, info in slots}
    # Validate all residue before removing any. A linked delivered record is
    # recoverable only through its exact atomic slot, inode and byte digest.
    for slot, info in slots:
        if info.st_nlink == 2:
            target = targets.get(slot.name)
            require(target is not None, 'Foreign linked diagnostic scratch')
            actual = scratch_info(target)
            require((actual.st_dev, actual.st_ino) == (info.st_dev, info.st_ino), 'Different diagnostic scratch target')
            with slot.open('rb') as stream:
                raw = stream.read(LIMIT + 1)
            require(len(raw) <= LIMIT and target.name == hashlib.sha256(raw).hexdigest() + '.json',
                'Altered delivered diagnostic')
    for path in entries:
        info = scratch_info(path)
        if info.st_nlink == 2:
            other = scratch.get(temporary_slot(path).name)
            require(other is not None and (info.st_dev, info.st_ino) == (other.st_dev, other.st_ino),
                'Foreign linked diagnostic record')
        with path.open('rb') as stream:
            raw = stream.read(LIMIT + 1)
        require(len(raw) <= LIMIT and path.name == hashlib.sha256(raw).hexdigest() + '.json', 'Altered diagnostic record')
    for slot, info in slots:
        if slot.name in targets:
            clear_slot(targets[slot.name], LIMIT)
        else:
            # Reserved ADP scratch namespace in this owned private directory.
            # An unlinked partial write proves no target and is discarded only.
            slot.unlink()
            sync_directory(archive)
    for path in entries:
        evidence_identity(path)
    evictable = sorted((p for p in entries if p.name not in retained), key=lambda p: (p.stat().st_mtime_ns, p.name))
    count = len(set(p.name for p in entries) | retained.keys())
    for path in evictable[:max(0, count - DIAGNOSTIC_RECORD_LIMIT)]:
        path.unlink()
    for name, raw in retained.items():
        path = archive / name
        if path.exists():
            require(read(path) == raw, 'Diagnostic digest collision or altered record')
        else:
            atomic(path, raw, replace=False)
    atomic(latest, payload)


def _retain_measurements(personal, capture, elapsed, *, command=None):
    """Retain bounded private digest-addressable projections, never authority.

    Only the already authenticated enrollment is used. No extra project,
    credential, Memory or network observation is made to retain diagnostics.
    """
    if personal is None:
        return {"status": "UNAVAILABLE", "reason": "NO_VALIDATED_PRIVATE_DESTINATION"}
    try:
        from .personal_storage import LIMIT, private_directory
        from .schema import encode
        # Only source-owned labels are retained; arbitrary exception/config
        # strings, endpoints, Worker content and credentials are never copied.
        names = {"network", "network.request", "network.inspect_ref", "network.upload", "http.request", "discovery", "enrollment.selection",
            "forge.inventory", "forge.observe", "forge.submit", "project.validation_observation", "project.native_inventory",
            "personal.validation_admission", "personal.worker_admission", "personal.continuation_admission",
            "product.review_admission", "personal.advance_preview", "backup.export"}
        names.update("publication." + n for n in ("proposed", "preview", "publish", "status"))
        names.update("product." + n for n in ("proposed", "intent", "execution_preview", "execute_ci", "status", "resume_reviewed",
            "report_preview", "report_observation", "report", "report_status"))
        names.update("product_forge." + n for n in ("pull", "reviews", "observe", "submit"))
        names.update("track." + n for n in ("registration", "register", "status", "completion_preview", "complete", "next_preview", "next"))
        work = {"git.native", "memory.inspect", "configuration.load", "project.governance", "network.transport", "network.stop_boundary",
            "network.supervisor_probe", "network.supervised_execution", "git.local", "git.remote", "recovery.engine_digest",
            "recovery.administration_snapshot", "publication.live", "publication.write_authorized",
            "publication.count_admission", "publication.provider", "publication.reauthorize", "product.live",
            "policy.plan", "policy.decide", "product.local", "publication.local", "product.facts",
            "product.review_seal", "publication.current_original", "project.selection"}
        boundaries = REQUEST_STAGES | EFFECT_STAGES | ACCOUNTING_STAGES | OBSERVATION_STAGES
        reasons = DIAGNOSTIC_REASONS
        configuration = {"MISSING_FILE", "CONFIGURATION_FAILURE", "INVALID_VALUE"}
        def number(value):
            require(type(value) in (int, float) and math.isfinite(value), "Invalid diagnostic measurement")
            return value
        def optional(row, key):
            return number(row[key]) if row.get(key) is not None else None
        def label(row, key, allowed):
            value = row.get(key)
            return value if type(value) is str and value in allowed else None
        def opaque(row, key):
            value = row.get(key)
            return value if type(value) is str and re.fullmatch(r"[a-f0-9]{32}", value) else None
        kinds = {"REST_READ", "REST_WRITE", "GRAPHQL_QUERY", "GRAPHQL_MUTATION", "UNKNOWN"}
        authorizations = {"PRODUCT_AUTHORIZATION", "REPORT_AUTHORIZATION", "PUBLICATION_AUTHORIZATION", "REVIEW_AUTHORIZATION"}
        def request(row):
            events = [{"stage": e["stage"] if e["stage"] in REQUEST_STAGES else "UNKNOWN",
                **{k: number(e[k]) if e.get(k) is not None else None for k in
                    ("elapsed_seconds", "operation_remaining_seconds", "request_remaining_seconds", "request_offset_seconds")},
                **({"reason": e["reason"] if e["reason"] in reasons else "UNKNOWN"} if "reason" in e else {})} for e in row["events"][-16:]]
            stages = [v for v in row["stages"] if v in boundaries] if "stages" in row else None
            client_entry = None
            if stages is not None and "http.client_entered" in stages:
                client_entry = "ENTERED"
            elif row.get("http_client") == "NOT_STARTED":
                client_entry = "NOT_ENTERED"
            return {"ordinal": number(row["ordinal"]) if row.get("ordinal") is not None else None,
                "cause_ordinal": number(row["cause_ordinal"]) if row.get("cause_ordinal") is not None else None,
                "method": row["method"] if row["method"] in HTTP_METHODS else "UNKNOWN",
                "route_category": row["route_category"] if row["route_category"] in ROUTE_CATEGORIES else "UNKNOWN",
                "clock": label(row, "clock", {"OPERATION_MONOTONIC", "INVOCATION_MONOTONIC"}), "deadline_seconds": number(row["deadline_seconds"]) if row.get("deadline_seconds") is not None else None,
                "events": events, "events_dropped": optional(row, "events_dropped"),
                **{k: optional(row, k) for k in ("root", "observation", "parent_request", "span", "started_offset_seconds",
                    "parent_offset_seconds", "wall_seconds")},
                **{k: opaque(row, k) for k in ("target", "page", "request_shape", "observed_version")},
                "request_kind": label(row, "request_kind", kinds), "scope": label(row, "scope", names | work),
                "parent_scope": label(row, "parent_scope", names | work),
                "caller": label(row, "caller", {"DECORATED_HTTP", "GITHUB_CAS", "DISCOVERY_ADAPTER"}),
                "purpose": label(row, "purpose", authorizations | {"OBJECT_UPLOAD", "REF_CAS", "DISCOVERY",
                    "EXACT_REF", "REF_INVENTORY", "PRODUCT_SOURCE_BASE", "PRODUCT_POLICY_RECHECK",
                    "ISSUE_OPENING_READ", "ISSUE_STABILITY_CHECK"}),
                **({"authorization_fence": row["authorization_fence"]}
                   if label(row, "authorization_fence", authorizations) is not None else {}),
                **({"observed_base_version": opaque(row, "observed_base_version")}
                   if row.get("observed_base_version") is not None else {}),
                "reuse_or_fresh": label(row, "reuse_or_fresh", {"CURRENT_TRANSPORT_INVOCATION", "ADAPTER_ENTRY"}),
                "fence_role": label(row, "fence_role", {"FINAL_CHECK", "FINAL_EFFECT"}),
                "version_basis": label(row, "version_basis", {"ETAG", "REF_OID", "OBJECT_SHA", "PR_HEAD_SHA", "ISSUE_REVISION"}),
                "stop_disposition": label(row, "stop_disposition", {"CONFIRMED", "UNCONFIRMED"}),
                "registration": label(row, "registration", {"REGISTERED"}),
                "response": label(row, "response", {"RECEIVED", "VALIDATED"}),
                "client_entry": client_entry, "stages_reached": stages,
                "native_http_stop": "UNCONFIRMED" if stages and "http.stop_unconfirmed" in stages else
                                    "CONFIRMED" if stages and "http.stop_confirmed" in stages else None}
        def span(row):
            return {"name": label(row, "name", names | work), "parent_name": label(row, "parent_name", names | work),
                **{k: optional(row, k) for k in ("span", "parent", "started_offset_seconds",
                    "parent_offset_seconds", "wall_seconds")}}
        records, truncated = [], bool(capture["dropped"] or capture["errors"])
        for raw in capture["rows"]:
            row = {k: optional(raw, k) for k in ("wall_seconds", "request_attempts", "transport_calls", "parent_cpu_seconds",
                "operation_allowance_seconds", "operation_remaining_seconds", "request_timeout_seconds", "request_limit",
                "requests_remaining", "configuration_loading_seconds", "profile_initial_loading_seconds",
                "substantive_execution_seconds", "orchestration_seconds", "refusals_dropped", "root",
                "invocation_offset_seconds", "request_records", "request_events", "request_event_tail_omitted",
                "span_records_dropped")}
            row["clock"] = label(raw, "clock", {"INVOCATION_MONOTONIC"})
            row["cpu_clock"] = "CURRENT_PROCESS_CPU" if row["parent_cpu_seconds"] is not None else None
            row["spans"] = [span(v) for v in raw["spans"][-16:]] if "spans" in raw else None
            row.update(name=raw["name"] if raw["name"] in names else "UNAVAILABLE",
                outcome=raw["outcome"] if raw["outcome"] in ("RETURNED", "ERROR") else "UNKNOWN",
                failure_stage=raw["failure_stage"] if raw["failure_stage"] in work else None,
                final_refusal=raw["final_refusal"] if raw["final_refusal"] in reasons else None,
                terminal_cause=causal_details(tuple(raw["terminal_cause"].items())) if raw.get("terminal_cause") else None,
                failure_stage_role="FIRST_OBSERVED_EXCEPTION_SPAN",
                terminal_request_ordinal=number(raw["terminal_request_ordinal"]) if raw.get("terminal_request_ordinal") is not None else None,
                terminal_last_reached_stage=raw.get("terminal_last_reached_stage") if raw.get("terminal_last_reached_stage") in REQUEST_STAGES else None,
                observed_refusals=[v if v in reasons else "UNKNOWN" for v in raw["observed_refusals"][-16:]],
                configuration_events=[v if v in configuration else "UNKNOWN" for v in raw["configuration_events"][:3]])
            row["work"] = {k: {"calls": number(v["calls"]), "seconds": number(v["seconds"])} for k, v in raw["work"].items() if k in work}
            row["boundaries"] = {k: number(v) for k, v in raw["boundaries"].items() if k in boundaries}
            row["request_latencies_seconds"] = [number(v) for v in raw["request_latencies_seconds"][-256:]]
            row["requests"] = [request(r) for r in raw.get("requests", ())[-16:]]
            row["request_records_dropped"] = optional(raw, "request_records_dropped")
            truncated |= bool(row["request_records_dropped"] or any(r["events_dropped"] for r in row["requests"]))
            truncated |= len(raw["request_latencies_seconds"]) > 256 or len(row["work"]) != len(raw["work"])
            truncated |= bool(raw["refusals_dropped"] or row["span_records_dropped"])
            records.append(row)
        summary_fields = ('root', 'name', 'outcome', 'wall_seconds', 'request_attempts', 'transport_calls',
            'request_records', 'request_events',
            'operation_allowance_seconds', 'operation_remaining_seconds', 'terminal_cause')
        summaries = [{k: row[k] for k in summary_fields} for row in records]
        body = {"schema_version": 1, "invocation_wall_excluding_retention_seconds": number(elapsed), "operations": records,
            "operation_summaries": summaries, "operation_summaries_dropped": number(capture['dropped']),
            "command": command if command in ACTIONS + ADVANCE + PUBLICATION + PRODUCT + TRACK else "UNKNOWN",
            "truncated": truncated, "operations_dropped": number(capture["dropped"]), "recording_errors": number(capture["errors"]),
            "qualification": "NOT_CLAIMED",
            "coverage": "EXISTING_OPERATION_SCOPES_AND_DISCOVERY_ADAPTER", "latency_basis": "CAS_SETUP_THROUGH_TRANSPORT_OR_DECORATED_HTTP"}
        permit_checks = capture.get("permit_checks")
        if permit_checks:
            body["permit_checks"] = permit_checks
        accounting = capture.get("accounting")
        # Public terminal evidence belongs to the final operation even if
        # the private encoder drops every detailed row.
        last = records[-1] if records else None
        if accounting is not None and last is not None and last["root"] != capture["roots_started"]:
            last = None  # The most recent root could not be recorded.
        if accounting is not None:
            projection = accounting.projection()
            for key in ("stages", "unscoped_stages"):
                projection[key] = {k: number(v) for k, v in projection[key].items() if k in boundaries}
            def request_counts(counts):
                return {k: number(v) for k, v in counts.items() if k in boundaries or k == "records"}
            for row in projection["by_target"]:
                row["requests_reaching"] = request_counts(row["requests_reaching"])
            for key in ("unknown_target", "target_overflow"):
                projection[key] = request_counts(projection[key])
            projection["adapter_reads"] = [request(row) for row in capture["adapter_reads"]]
            projection["accounting_errors"] = number(capture["accounting_errors"])
            body["request_accounting"] = projection
            body["truncated"] |= bool(projection["accounting_errors"] or projection["target_overflow"]
                or projection["completed"]["adapter_only_records"] > len(projection["adapter_reads"]))
        while True:
            if accounting is not None:
                totals = projection["completed"]
                # Count the actual detail surviving the encoder, independently of
                # what was counted while scopes, requests and events still existed.
                retained_requests = [q for r in records for q in r["requests"]]
                retained = {"roots": len(records), "requests": len(retained_requests),
                    "transport_calls": sum("transport.entered" in (q["stages_reached"] or ()) for q in retained_requests),
                    "events": sum(len(q["events"]) for q in retained_requests)}
                covered = {key: sum(r[key] for r in records) for key in
                    ("transport_calls", "request_records", "request_events")}
                projection["detail"] = {"retained": retained, "outside": {
                    "roots": totals["completed_roots"] - retained["roots"],
                    **{key: totals[key] - count for key, count in covered.items()}},
                    "omitted_inside": {"requests": covered["request_records"] - retained["requests"],
                        "transport_calls": covered["transport_calls"] - retained["transport_calls"],
                        "events": covered["request_events"] - retained["events"]},
                    "adapter_records_omitted": totals["adapter_only_records"] - len(projection["adapter_reads"])}
                projection["summary_omitted"] = {
                    "roots": totals["completed_roots"] - len(summaries),
                    **{key: totals[key] - sum(r[key] for r in summaries)
                       for key in ("transport_calls", "request_attempts", "request_records", "request_events")}}
            try:
                payload = encode(body, LIMIT)
                break
            except ADPError:
                if not records:
                    raise
                records.pop(0); body["truncated"] = True
                body["operations_dropped"] += 1
        private_directory(personal.state)
        if command not in STATUSES:
            _retain_diagnostic(personal.state, payload)
        result = {"status": "OBSERVED_NOT_PERSISTED" if command in STATUSES else "RETAINED", "sha256": hashlib.sha256(payload).hexdigest(),
            "operations": len(records), "truncated": body["truncated"]}
        if permit_checks:
            result["permit_checks"] = permit_checks
        if last is not None:
            result["last_operation"] = {k: last[k] for k in ("name", "outcome", "final_refusal", "terminal_cause", "observed_refusals",
                "terminal_request_ordinal", "terminal_last_reached_stage", "request_attempts", "transport_calls",
                "requests_remaining", "operation_remaining_seconds")}
            result["last_operation"]["stop_observations"] = {k: last["boundaries"].get(k, 0)
                for k in ("transport.stop_confirmed", "transport.stop_unconfirmed")}
        if accounting is not None:
            from .personal_result import invocation_timing
            result["timing"] = invocation_timing(elapsed, records, projection, capture)
        return result
    except Exception:
        # Only this diagnostic projection is best effort; never catch or
        # reinterpret the surrounding product operation's exceptions.
        return {"status": "UNAVAILABLE", "reason": "DIAGNOSTIC_RETENTION_FAILED"}


def _run(args, *, transport=None, ci_transport=None, runtime=None, clock=None, publication_transport=None):
    action = args.enroll_command
    operation = action if action in ACTIONS + ADVANCE + PUBLICATION + PRODUCT + TRACK + ARCHIVAL + RECOVERY + TASK_TIME else "UNKNOWN"
    report = {"schema_version": 1, "backend": "PERSONAL", "command": action,
        "mode": "MUTATING" if action in ("apply", "run", "resume", "handoff", "cancel", "supersede", "publish", "pr-create", "check-ci", "product-resume", "merge", "advance", "reset-task-time") + WRITES + RECOVERY_WRITES else "READ_ONLY",
        "status": "UNKNOWN", "questions": [], "plan": None, "approval": None, "result": None, "blockers": [],
        "runtime_qualification": "NOTRUN"}
    c = None
    def known_result(error):
        result = getattr(error, "known_result", None)
        if isinstance(result, dict):
            return result
        if (c is not None and not c.episode and action not in STATUSES
                and not callable(getattr(getattr(c, "product", None), "accepted_result", None))):
            try:
                return c.status()  # Ordinary local facts only; no historical native requalification.
            except (ADPError, OSError, ValueError, TypeError, KeyError):
                pass
        return None
    try:
        if action == "capabilities":
            report.update(status="AVAILABLE", result={"actions": list(ACTIONS + ADVANCE + PUBLICATION + PRODUCT + TRACK + ARCHIVAL + RECOVERY + TASK_TIME), "scope": "LOCAL_DRAFT",
                "providers": "NOT_REQUIRED", "external_operations": "NOT_DELEGATED",
                "publication": {"status": "AVAILABLE_UNDER_SEPARATE_EXACT_APPROVAL", "credential_envelope": "OPERATOR_ADMINISTRATIVE_QUIESCENCE"}})
            assert_public(report)
            return report, 0
        require(action in ACTIONS + ADVANCE + PUBLICATION + PRODUCT + TRACK + ARCHIVAL + RECOVERY + TASK_TIME, "Unsupported personal command")
        require(not any(getattr(args, name, None) for name in ("operator_trust", "operator_socket", "operator_profile")),
                "Choose personal mode or the unchanged signed-provider mode; never convert an enrollment")
        require(getattr(args, "rounds", 1) == 1 and getattr(args, "maximum_parallel", 1) == 1,
                "Personal mode admits exactly one issue, one task iteration and one concurrent worker")
        if action in TASK_TIME:
            from .personal_task_time import preview, reset
            c = PersonalCoordinator(retained(args), None, None, runtime=runtime, clock=clock)
            result = preview(c) if action == 'task-time-preview' else reset(c,
                reviewed=args.reviewed, authorized=args.authorize_memory_write)
            report.update(result)
            assert_public(report)
            return report, 0
        if action in ARCHIVAL:
            from .personal_archive import proposal
            c = PersonalCoordinator(retained(args), None, None, runtime=runtime, clock=clock)
            view = proposal(c, args.request, checkpoint=args.checkpoint, expected=args.expected_proposal)
            report.update(status=view["status"], result=view)
            assert_public(report)
            return report, 0
        if action in RECOVERY:
            from .personal_recovery_cli import dispatch
            if transport is None and action not in ("archive-observe", "archive-status", "archive-revoke", "continuation-status"):
                token = discovery_token("GH_TOKEN")
                transport, ci_transport = _read_transports(token)
            result = dispatch(args, retained(args), transport=transport, ci_transport=ci_transport, runtime=runtime, clock=clock)
            report.update(result)
            assert_public(report)
            return report, 4 if report["status"].startswith("BLOCKED") else 0
        if action in TRACK:
            from .personal_track_cli import dispatch
            if transport is None and action in ("track-preview", "track-enroll", "track-status", "next-preview", "next"):
                transport, ci_transport = _read_transports(discovery_token(getattr(args, "token_env", "GH_TOKEN")))
            personal = retained(args)
            result = dispatch(args, personal, transport=transport, ci_transport=ci_transport,
                publication_transport=publication_transport, runtime=runtime, clock=clock)
            report.update(result)
            _effect_refusal(report, operation)
            assert_public(report)
            if (action in ('completion-preview','report-preview') and personal.intent['kind'] != 'ACCOUNTING_EPISODE'
                    and 'execution_semantics' in personal.plan):report['mode'] = 'MUTATING'
            return report, 0 if report["status"] in ("TRACK_PROPOSED", "TRACK_ENROLLED", "COMPLETE", "ACTIVE_ORIGINAL", "NEXT_SCOPE_REQUIRED",
                "COMPLETION_PROPOSED", "ACCEPTED_COMPLETION", "REPORT_PROPOSED", "REPORTED", "NOT_DELEGATED",
                "NEXT_PROPOSED", "NEXT_PROPOSED_RETAINED", "NEXT_ALREADY_ENROLLED", "NEXT_ENROLLED_SCOPE_REVIEW_REQUIRED") else 4
        if action in ADVANCE:
            if transport is None:
                transport, ci_transport = _read_transports(discovery_token("GH_TOKEN"))
            result = advance_dispatch(args, retained(args), transport=transport, ci_transport=ci_transport,
                runtime=runtime, clock=clock, publication_transport=publication_transport)
            report.update(result)
            _effect_refusal(report, operation)
            assert_public(report)
            return report, 0 if report["status"] in ("ADVANCE_PROPOSED", "LOCAL_DRAFT_CODE_REVIEWED", "PUBLISHED_UNACCEPTED",
                "PR_PRESENT", "PASS", "NOT_REQUIRED", "PRODUCT_REVIEWED", "MERGED_DELEGATED_VERIFIED", "MERGED_EXTERNALLY_VERIFIED",
                "AWAITING_ACCEPTANCE", "ACCEPTED_COMPLETION", "REPORTED", "NEXT_SCOPE_REQUIRED", "NEXT_PROPOSED",
                "NEXT_ENROLLED_SCOPE_REVIEW_REQUIRED", "NEXT_ALREADY_ENROLLED", "COMPLETE", "WAITING_HUMAN_APPROVAL", "NOT_DELEGATED") else 4
        if action in PRODUCT:
            from .personal_product_cli import dispatch
            personal = retained(args)
            result = dispatch(args, personal, runtime=runtime, clock=clock, transport=publication_transport)
            report.update(result)
            assert_public(report)
            if (action in ('ci-preview','product-preview','pr-preview','merge-preview')
                    and personal.intent['kind'] != 'ACCOUNTING_EPISODE' and 'execution_semantics' in personal.plan):
                report['mode'] = 'MUTATING'
            return report, 0 if report["status"] in ("CONTINUATION_PROPOSED", "ADVANCE_PROPOSED", "PR_PROPOSED", "PR_PRESENT", "CI_PROPOSED", "PASS", "NOT_REQUIRED", "REVIEW_PROPOSED", "CORRECT_PROPOSED", "PRODUCT_REVIEWED", "CORRECTED_REQUIRES_NEW_PUBLICATION", "MERGE_PROPOSED", "MERGED_DELEGATED_VERIFIED", "MERGED_EXTERNALLY_VERIFIED", "PR_DRAFT", "WAITING_HUMAN_APPROVAL") else 4
        if action in PUBLICATION:
            from .personal_publication import PersonalPublication
            personal = retained(args)
            coordinator = PersonalCoordinator(personal, None, None, runtime=runtime, clock=clock)
            publication = PersonalPublication(coordinator, transport=publication_transport)
            if (personal.state / "product.json").exists():
                from .personal_product import PersonalProduct
                from .personal_product_review import ProductCoordinator
                coordinator = ProductCoordinator(personal, None, None, runtime=runtime, clock=clock)
                product = PersonalProduct(coordinator, transport=publication_transport)
                publication = product.publication_backend(transport=publication_transport)
            if action == "publication-preview":
                if coordinator.recoverable():report['mode'] = 'MUTATING'  # Existing H1 clock preparation/return owner.
                proposed = publication.preview()
                report.update(status=proposed["status"], result=proposed["result"], approval=proposed["approval"])
            elif action == "publication-status":
                result = publication.status()
                report.update(status=result["status"], result=result)
            else:
                result = publication.publish(reviewed=args.reviewed, authorized=args.authorize_publication,
                    assume_quiescence=args.assume_administrative_quiescence,
                    confirm_project_rules=args.confirm_project_publication_rules,
                    accept_plan_unavailable=args.accept_plan_unavailable,
                    reconcile_only=getattr(args, "reconcile_only", False), authorize_memory=getattr(args, "authorize_memory_write", False))
                report.update(status=result["status"], result=result)
                _effect_refusal(report, operation)
            assert_public(report)
            return report, 0 if report["status"] in ("PUBLICATION_PROPOSED", "PUBLISHED_UNACCEPTED", "PUBLICATION_PRESENT", "NOT_DELEGATED") else 4
        if transport is None and (action in ("inspect", "plan", "apply", "preview", "run", "resume", "reconnect", "doctor")
                                  or (getattr(args, "for_operation", None) in ("run", "resume"))):
            token = discovery_token(getattr(args, "token_env", "GH_TOKEN"))
            transport, ci_transport = _read_transports(token)
        if action in ("inspect", "plan", "apply"):
            observation, owner = selection(args.repo, args.remote, args.github_id, transport, task=args.issue)
            if action == "inspect":
                report.update(status="OBSERVED", result={"facts": observation.facts, "owner": owner,
                    "execution_authority": "NOT_DELEGATED", "personal_setup": "AVAILABLE_WITH_EXACT_OPERATOR_APPROVAL"})
            else:
                if args.issue is None:
                    report["questions"].append({"id": "issue", "argument": "--issue", "action": "Choose one observed open original issue."})
                if not args.path:
                    report["questions"].append({"id": "paths", "argument": "--path", "action": "Select only the source paths needed for the original issue."})
                if report["questions"]:
                    report["status"] = "INPUT_REQUIRED"
                else:
                    directory = args.directory or Path.home() / ".local/state/adp-personal" / digest({
                        "repository": observation.repository["repository_id"], "issue": args.issue,
                        "common": str(args.repo.absolute())})
                    selected = PersonalChoices(args.issue, directory, tuple(args.path), branch=args.feature_branch,
                        workspace=args.feature_workspace, commit_message=args.commit_message, commit_body=args.commit_body,
                        checks=tuple(args.check), accept_native_job_records=args.accept_native_job_records, seconds=args.seconds if args.seconds is not None else 1800,
                        github_ci=args.github_ci,
                        recoverable_execution=getattr(args, "recoverable_execution", False),
                        use_redundant_copy=getattr(args, "use_redundant_copy", False), backup_repository=getattr(args, "backup_repository", None))
                    p, original, docs = plan_personal(observation, owner, selected,
                        approved=getattr(args, "approve", None), ci_transport=ci_transport, clock=clock)
                    report.update(status="PROPOSED", plan=p, approval=approval(p))
                    if action == "apply":
                        personal = apply_personal(p, original, docs, approved=args.approve,
                            authorized=args.authorize_memory_write, transport=transport, ci_transport=ci_transport, clock=clock)
                        report.update(status="ENROLLED", plan=None, result={"directory": str(personal.directory),
                            "repository_id": personal.repository_id, "issue": p["issue"], "source": p["checkout"]["head"],
                            "feature_preparation": "DEFERRED_UNTIL_SEPARATE_RUN_AND_INDEPENDENT_POLICY_REVIEW",
                            "execution": "NOT_STARTED", "next_decision": "REVIEW_RUN_PREVIEW"})
        else:
            personal = retained(args)
            recovery = resuming(args)
            if (action in ("status", "reconnect", "doctor") or recovery) and personal.intent["kind"] == "PERSONAL":
                from .personal_product_review import ProductCoordinator
                from .personal_product import PersonalProduct
                from .personal_report import PersonalReport
                reporting = recovery and PersonalReport.has_terminal_evidence(personal)
                c = ProductCoordinator(personal, transport, ci_transport, runtime=runtime, clock=clock, _track=not reporting)
                if (not recovery or c.resume_report(transport=publication_transport) is None) and (
                        personal.state / "product.json").exists():
                    PersonalProduct(c, transport=publication_transport)
            else:
                c = PersonalCoordinator(personal, transport, ci_transport, runtime=runtime, clock=clock)
            from .personal_continuation import next_run, next_run_preview
            if action in ("run", "resume", "handoff", "cancel", "supersede"):
                initial = (next_run(c, reviewed=args.reviewed, authorized=args.authorize_execution,
                    seconds=args.seconds, github_ci=args.github_ci) if action == "run" else None)
                if initial is not None:
                    report["result"] = initial
                elif action == "resume" and (args.reviewed or "").startswith(("pc1.", "pc2.")):
                    from .personal_continuation import apply
                    report["result"] = apply(c, reviewed=args.reviewed, authorized=args.authorize_execution,
                        seconds=args.seconds, github_ci=args.github_ci)
                elif action in ("run", "resume") and c.recoverable() and c.personal.grant is not None and c.personal.grant["approval"].startswith("pc2."):
                    from .personal_continuation import execute
                    report["result"] = execute(c, reviewed=args.reviewed, authorized=args.authorize_execution,
                        operation=action, seconds=args.seconds, github_ci=args.github_ci)
                else:
                    report["result"] = c.run(reviewed=args.reviewed, authorized=args.authorize_execution, operation=action)
                report["status"] = report["result"]["status"]
                if action == "resume" and report["status"] in ("REPORT_PROPOSED", "REPORT_INTENT_UNADMITTED",
                        "REPORT_PRESENT_GUARD_STOPPED", "REPORT_OBSERVED_UNACCOUNTED", "REPORTED"):
                    report.update(report["result"])
            elif action == "preview" or getattr(args, "for_operation", None):
                if getattr(args, "for_operation", None) == "resume":
                    from .personal_continuation import preview
                    from .schema import key
                    task = c.memory.observation()["tasks"].get(key(c.task_id))
                    if c.recoverable() and task is not None and "execution_clock" in task:
                        report["mode"] = "MUTATING"  # May persist a clock checkpoint even when the result is BLOCKED.
                    proposed = preview(c, seconds=args.seconds, github_ci=args.github_ci)
                    if proposed is not None:
                        report.update(proposed)
                        assert_public(report)
                        return report, 0
                    report["mode"] = "READ_ONLY"
                operation = getattr(args, "for_operation", None) or "run"
                initial = next_run_preview(c, seconds=args.seconds, github_ci=args.github_ci,
                    _before_recovery=lambda: report.update(mode="MUTATING")) if operation == "run" else None
                if initial is not None:
                    view, token = initial
                elif operation in ("run", "resume") and c.recoverable() and c.personal.grant is not None and c.personal.grant["approval"].startswith("pc2."):
                    from .personal_continuation import execution_preview
                    report["mode"] = "MUTATING"  # Actual operation approval also waits durably.
                    view, token = execution_preview(c, operation, seconds=args.seconds, github_ci=args.github_ci)
                else:
                    view, token = c.invocation(operation)
                    if operation in ("run", "resume"):
                        c.preview_scope()
                report.update(status="PREVIEW", result=view, approval=token)
            else:
                if action in ("reconnect", "doctor") and c.clock() < personal.plan["window"]["expires_at"]:
                    c.fresh()
                report.update(status="RECONNECTED" if action == "reconnect" else "ENROLLED", result=c.status())
                if action == "doctor" and getattr(args, "check_runtime", False):
                    caps = c.runtime.capabilities()
                    version = caps.version if re.fullmatch(r"(?:codex-cli )?[0-9]+(?:\.[0-9]+)+(?:[-+][0-9A-Za-z.-]+)?", caps.version) else "UNKNOWN"
                    report["result"]["runtime"] = {"supported": caps.independent_contexts, "version": version,
                        "qualification": "NOTRUN"}
        assert_public(report)
    except (PersonalBlocked, Blocked) as exc:
        blocker = {"code": getattr(exc, "reason", getattr(exc, "code", "BLOCKED")), "action": str(exc)}
        cause = causal_details(exc)
        if cause is not None and (getattr(exc, "causal", None) is not None or getattr(exc, "__cause__", None) is not None):
            blocker.update(cause=cause, operation=operation)
        if getattr(exc, "subreason", None) is not None:
            blocker.update(subreason=exc.subreason,
                operation=operation)
        report.update(status=exc.status, blockers=[blocker])
        report["result"] = known_result(exc)
    except BudgetRefusal as exc:
        fields = _cause_fields(exc)
        report.update(status="BLOCKED", blockers=[{"code": fields.get("cause", {}).get("reason", exc.reason),
            "action": "Preserve the original limits and intent. Observe uncertain effects only; do not repeat or renew the operation.",
            "operation": operation, **fields}])
        report["result"] = known_result(exc)
    except CanonicalPermissionError as error:
        report.update(status="BLOCKED", blockers=[{"code": "LOCAL_PATH_PROTECTION_UNVERIFIED",
            "subreason": "UNSAFE_PERMISSIONS", "operation": operation, **_cause_fields(error),
            "action": "Canonical directories must be owned and not group- or world-writable; control must remain private. Preserve the original state for operator inspection; ADP does not change existing permissions."}])
        report["result"] = getattr(error, "known_result", None)
    except PermissionError as error:
        report.update(status="BLOCKED", blockers=[{"code": "LOCAL_PERMISSION_REFUSED",
            "operation": operation, **_cause_fields(error),
            "action": "Use the original owning account and protected paths; do not change permissions automatically."}])
        report["result"] = getattr(error, "known_result", None)
    except (ADPError, OSError, ValueError, TypeError, KeyError) as error:
        # Never disclose raw transport, policy, filesystem or worker exceptions.
        report.update(status="BLOCKED", blockers=[{"code": "PERSONAL_STATE_OR_AUTHORITY_UNVERIFIED",
            "subreason": "UNKNOWN", "operation": operation,
            "action": "Reconcile the exact original plan, source, private state, permissions and retained receipts; do not reset or retry unknown effects."}])
        report["result"] = known_result(error)
        cause = causal_details(error)
        reason = (cause or {}).get("reason")
        if type(reason) is str and reason in DIAGNOSTIC_REASONS:
            report["blockers"] = [{"code": reason,
                "action": "Preserve the original intent and limits. Inspect the original stop/delivery evidence; do not repeat an uncertain effect.",
                **_cause_fields(error)}]
            detail = getattr(error, "subreason", None)
            if type(detail) is str and detail in REFUSALS:
                report["blockers"][0].update(subreason=detail, action=REFUSALS[detail])
        elif action in STATUSES:
            report["blockers"][0]["action"] = "Observation is unavailable; its cause and foreground liveness are UNKNOWN. Do not cancel foreground work or dispatch replacements from this status alone."
        cause = causal_details(error)
        if cause is not None:
            report["blockers"][0].update(cause=cause, operation=operation)
    if report["blockers"]:
        cause = report["blockers"][0].get("cause", {})
        if cause.get("reason") == "CONSENT_EXPIRED" and (action in ("report", "report-preview")
                or action in ADVANCE and args.stop_after == "REPORT"):
            if report["blockers"][0]["code"] == "CONSENT_EXPIRED":
                report["blockers"][0]["action"] = ("Keep the original REPORT untouched. Verify current ownership "
                    "and reconcile any unresolved delivery or stop.")
    try:
        assert_public(report)
    except (ADPError, ValueError, TypeError):
        report.update(status="BLOCKED", plan=None, approval=None, result=None,
            blockers=[{"code": "PRIVATE_OR_OVERSIZED_OUTPUT", "action": "Inspect bounded private evidence locally; do not publish raw data."}])
    return report, 0 if report["status"] in ("OBSERVED", "PROPOSED", "ENROLLED", "RECONNECTED", "PREVIEW",
        "LOCAL_DRAFT_CODE_REVIEWED", "HANDED_OFF", "CANCELLED", "SUPERSEDED", "CONTINUATION_AUTHORIZED",
        "CONTINUATION_RETAINED", "PR_DRAFT", "WAITING_HUMAN_APPROVAL", "MERGED_DELEGATED_VERIFIED",
        "MERGED_EXTERNALLY_VERIFIED", "REPORT_PROPOSED", "REPORTED") else 4


def _cause_fields(error):
    details = causal_details(error) or {}
    return {**{n: details.get(n) for n in ("request_ordinal", "last_reached_stage", "http_status")},
        **({"cause": details} if details else {})}


def _effect_refusal(report, operation):
    result = report if "facts" in report else report.get("result")
    if not isinstance(result, dict) or "cause" not in result or not {"effect_evidence", "facts"} & result.keys():
        return
    details = causal_details(tuple(result["cause"].items()))
    if details is not None:
        report["blockers"] = [{"code": details["reason"], "operation": operation, "cause": details,
            "action": "Reconcile the original operation using its stop and effect evidence before any successor."}]
