"""Finite operator choices for native progression; no handwritten controllers."""
from pathlib import Path

from .discovery_schema import digest, typed
from .discovery_types import Identity
from .personal_enrollment import PersonalChoices
from .personal_product import PersonalProduct
from .personal_product_review import ProductCoordinator
from .personal_report import PersonalReport
from .personal_runner import PersonalCoordinator
from .personal_track import PersonalTrack
from .schema import require

TRACK = ("track-preview", "track-enroll", "track-status", "completion-preview", "complete",
    "report-preview", "report", "report-status", "next-preview", "next")
WRITES = ("track-enroll", "complete", "report", "next")


def commands(stages, *, codex=False):
    for action in TRACK:
        p = stages.add_parser(action, help="One explicit finite personal native-track operation")
        p.add_argument("--repo", type=Path, required=True)
        p.add_argument("--remote", required=True)
        p.add_argument("--directory", type=Path, required=True)
        p.add_argument("--github-id")
        p.add_argument("--issue", type=int)
        if codex:
            p.add_argument("--personal", action="store_true", required=True)
        if action in ("track-preview", "track-enroll"):
            p.add_argument("--track-issue", type=int, action="append", required=True, help="Initial witnessed Issues; future membership comes from the selector")
            p.add_argument("--milestone", type=int)
            p.add_argument("--label", action="append", default=[])
            p.add_argument("--priority-label", action="append", default=[])
            p.add_argument("--context-id", action="append", default=[], help="Stable native Issue node ID retained as context")
            p.add_argument("--maximum-tasks", type=int, default=8)
        if action in WRITES:
            p.add_argument("--reviewed", required=True)
            p.add_argument("--authorize-memory-write", action="store_true")
        if action == "complete":
            p.add_argument("--confirm-project-acceptance", action="store_true")
        if action == "report":
            p.add_argument("--reconcile-only", action="store_true", help="Observe/account only the original report; no POST")
            p.add_argument("--authorize-report", action="store_true")
            p.add_argument("--assume-administrative-quiescence", action="store_true")
            p.add_argument("--confirm-project-rules", action="store_true")
        if action in ("next-preview", "next"):
            p.add_argument("--next-issue", type=int, required=True)
            p.add_argument("--path", action="append", required=True)
            p.add_argument("--feature-branch")
            p.add_argument("--feature-workspace", type=Path)
            p.add_argument("--commit-message")
            p.add_argument("--commit-body", default="")
            from argparse import BooleanOptionalAction
            p.add_argument("--github-ci", action=BooleanOptionalAction, default=None)
            p.add_argument("--check", action="append", default=[])
            p.add_argument("--accept-native-job-records", action="store_true")
            p.add_argument("--seconds", type=int, default=1800)
            if action == "next":
                p.add_argument("--setup-approved", required=True)


def dispatch(args, personal, *, transport=None, ci_transport=None, publication_transport=None, runtime=None, clock=None):
    action = args.enroll_command
    if action in ("track-preview", "track-enroll", "track-status"):
        c = PersonalCoordinator(personal, transport, ci_transport, runtime=runtime, clock=clock)
        selector = None
        if action in ("track-preview", "track-enroll"):
            from .discovery_types import Selection
            selector = Selection(personal.repository_id, milestone=args.milestone, labels=tuple(sorted(args.label)),
                order="PRIORITY_LABELS" if args.priority_label else "NUMBER", priority_labels=tuple(args.priority_label),
                context=tuple(Identity(personal.repository_id, i) for i in args.context_id), maximum_tasks=args.maximum_tasks)
        if action == "track-preview":
            view, approval = PersonalTrack.registration(c, tuple(args.track_issue), selector=selector)
            return {"status": "TRACK_PROPOSED", "approval": approval, "result": {"repository": view["repository"],
                "numbers": view["numbers"], "native_snapshot": digest(view["snapshot"]),
                "effects": "Select a bounded current backlog and retain original witnesses; no worker, new window or GitHub mutation."}}
        if action == "track-enroll":
            track = PersonalTrack.register(c, tuple(args.track_issue), reviewed=args.reviewed, authorized=args.authorize_memory_write, selector=selector)
            return {"status": "TRACK_ENROLLED", "result": {"original_issues": sorted(o.issue.number for o in track.originals.values()),
                "execution": "NOT_STARTED", "next_admission": "NOT_AUTHORIZED"}}
        require(c.track is not None, "Register the bounded current personal track first")
        result, observation, completed = c.track.status(transport=publication_transport)
        result = c.track.present_status(result, observation.snapshot, completed)
        return {"status": result["status"], "result": result}
    reporting = action.startswith('report')
    c = ProductCoordinator(personal, transport, ci_transport, runtime=runtime, clock=clock, _track=not reporting)
    require(reporting or c.track is not None, "Register the bounded current personal track first")
    accepted = c.track.accepted(typed(Identity, c.track.link["identity"])) if not reporting else None
    if accepted is not None and action in ("complete", "completion-preview"):
        if action == "complete":
            require(args.authorize_memory_write and args.confirm_project_acceptance, "Confirm the original completion")
        return {"status": "ACCEPTED_COMPLETION", "next_decision": "REVIEW_ORIGINAL_REPORT",
            "result": {"identity": accepted["identity"],
            "source": accepted["source"], "merge": accepted["merge"], "evidence": digest(accepted)}, "approval": None}
    f = None if action in ("next-preview", "next") else (PersonalReport(c, transport=publication_transport) if action.startswith("report") else PersonalProduct(c, transport=publication_transport))
    if action == "completion-preview":
        return c.track.completion_preview(f)
    if action == "complete":
        return c.track.accept_completion(f, reviewed=args.reviewed, authorized=args.authorize_memory_write,
            confirm_acceptance=args.confirm_project_acceptance)
    if action == "report-preview":
        proposed = f.report_preview(); proposed.pop("binding", None)
        return proposed
    if action == "report":
        result = f.report(reviewed=args.reviewed, authorized=args.authorize_report, authorize_memory=args.authorize_memory_write,
            assume_quiescence=args.assume_administrative_quiescence, confirm_rules=args.confirm_project_rules,
            reconcile_only=getattr(args, "reconcile_only", False))
        return {"status": result["status"], "result": result}
    if action == "report-status":
        return f.report_status()
    require(action in ("next-preview", "next"), "Unsupported track command")
    if c.track.next_record() is None:
        c.track.require_report(None, publication_transport, local_only=True)
    choices = next_choices(args, personal, c.track, seconds=args.seconds)
    c.ci_transport = ci_transport or (f.read if f is not None else c.transport)
    if action == "next-preview":
        proposed = c.track.next_preview(f, choices,_report_transport=publication_transport)
        view = proposed["result"]
        proposed["result"] = {"plan": view["plan"], "original": digest(view["original"]),
            "current_native_snapshot": digest(view["snapshot"]), "accepted_dependencies": view["completions"],
            "effects": ("No new writes or authority; reconnect to the original next directory/window."
                if proposed["status"] == "NEXT_ALREADY_ENROLLED" else
                "Release the settled old owner, set up this distinct new scope/window. No worker or GitHub mutation."),
            "source_sync": "Exact current native base must already be local; ADP does not fetch."}
        return proposed
    result = c.track.next(f, choices, reviewed=args.reviewed, setup_approval=args.setup_approved,
        authorized=args.authorize_memory_write,_report_transport=publication_transport)
    return {"status": result["status"], "result": result}


def next_choices(args, personal, track, *, seconds):
    selected = [i.identity for i in track.current().snapshot.issues if i.number == args.next_issue]
    require(len(selected) == 1, "Next stable Issue identity must be currently observed")
    directory = track.root / "windows" / digest(selected[0])
    return PersonalChoices(args.next_issue, directory, tuple(args.path), branch=args.feature_branch,
        workspace=args.feature_workspace, commit_message=args.commit_message, commit_body=args.commit_body,
        checks=tuple(args.check), accept_native_job_records=args.accept_native_job_records, seconds=seconds,
        github_ci=getattr(args, "github_ci", None),
        use_redundant_copy=personal.plan["backup_repository"] is not None, backup_repository=personal.plan["backup_repository"])
