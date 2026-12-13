"""Operator operands for the existing personal single-issue product flow."""
from .personal_product import PersonalProduct
from .personal_product_review import ProductCoordinator
from .schema import require

PRODUCT = ("pr-preview", "pr-create", "ci-preview", "check-ci", "product-preview", "product-resume", "merge-preview", "merge", "product-status")


def commands(stages, *, codex=False):
    from pathlib import Path
    for action in PRODUCT:
        p = stages.add_parser(action, help="One separately approved personal PR/check/review/merge operation")
        p.add_argument("--repo", type=Path, required=True)
        p.add_argument("--remote", required=True)
        p.add_argument("--directory", type=Path, required=True)
        p.add_argument("--github-id")
        p.add_argument("--issue", type=int)
        if codex:
            p.add_argument("--personal", action="store_true", required=True)
        if action in ("pr-preview", "pr-create"):
            p.add_argument("--title", required=action == "pr-preview")
            p.add_argument("--body", required=action == "pr-preview", help="Exact product PR text, without closing directives")
        if action in ("pr-create", "merge"):
            p.add_argument("--reconcile-only", action="store_true", help="Account the original effect only; no dispatch or renewed consent")
            p.add_argument("--authorize-pr" if action == "pr-create" else "--authorize-merge", action="store_true")
            p.add_argument("--authorize-memory-write", action="store_true", help="Explicit accepted product-flow migration/intent writes")
            p.add_argument("--assume-administrative-quiescence", action="store_true")
            p.add_argument("--confirm-project-rules", action="store_true")
            p.add_argument("--accept-plan-unavailable", action="store_true", help="Separately accept the exact private personal plan limitation in this PR/merge proposal")
        if action in ("ci-preview", "check-ci"):
            p.add_argument("--accept-native-job-records", action="store_true")
            p.add_argument("--confirm-no-required-checks", action="store_true", help="Explicit current governance interpretation; never waives a requirement")
        if action in ("product-preview", "product-resume"):
            p.add_argument("--for-operation", choices=("review", "correct"), required=True)
            p.add_argument("--reassess-review", help="Exact unsuccessful Product request; new independent same-SHA REVIEW only")
        if action in ("check-ci", "product-resume"):
            p.add_argument("--authorize-execution", action="store_true")
        if action in ("merge-preview", "merge", "product-status"):
            p.add_argument("--merge-method", choices=("merge", "squash"), default="merge")
        if action in ("merge-preview", "merge"):
            p.add_argument("--delegate-merge", action="store_true", help="Separate proposed delegation; default is manual")
        if action == "merge":
            p.add_argument("--accept-head-atomic-base-observed", action="store_true")
        if action in ("pr-create", "check-ci", "product-resume", "merge"):
            p.add_argument("--reviewed", required=True)


def dispatch(args, personal, *, runtime=None, clock=None, transport=None):
    c = ProductCoordinator(personal, None, None, runtime=runtime, clock=clock)
    f = PersonalProduct(c, transport=transport)
    action = args.enroll_command
    if action in ("pr-preview", "merge-preview"):
        proposed = f.proposed("PR" if action == "pr-preview" else "MERGE", title=getattr(args, "title", None),
            body=getattr(args, "body", None), method=getattr(args, "merge_method", None), delegate=getattr(args, "delegate_merge", False))
        proposed.pop("binding", None)
        return proposed
    if action in ("pr-create", "merge"):
        execute = f.create_pr if action == "pr-create" else lambda **choices: f.intent("MERGE", **choices)
        result = execute(reviewed=args.reviewed,
            authorized=args.authorize_pr if action == "pr-create" else args.authorize_merge,
            authorize_memory=args.authorize_memory_write, assume_quiescence=args.assume_administrative_quiescence,
            confirm_rules=args.confirm_project_rules, title=getattr(args, "title", None), body=getattr(args, "body", None),
            method=getattr(args, "merge_method", None), delegate=getattr(args, "delegate_merge", False),
            accept_envelope=getattr(args, "accept_head_atomic_base_observed", False),
            accept_plan_unavailable=getattr(args, "accept_plan_unavailable", False), reconcile_only=getattr(args, "reconcile_only", False))
        return {"status": result["status"], "result": result}
    if action == "product-status":
        result = f.status(manual_method=args.merge_method)
        result["product_review"] = f.review_status()
        return {"status": result["status"], "result": result}
    operation = "CI" if action in ("ci-preview", "check-ci") else args.for_operation.upper()
    options = {"accept_native": getattr(args, "accept_native_job_records", False),
               "confirm_no_checks": getattr(args, "confirm_no_required_checks", False)}
    if getattr(args, "reassess_review", None) is not None:
        options["reassess_review"] = args.reassess_review
    if (c.recoverable() and action in ('ci-preview','product-preview')
            and (personal.grant is None or not personal.grant['approval'].startswith('pc2.'))):
        # Enter the existing current-authority protocol before offering a
        # durable operation decision. Original product1/2 recovery stays below.
        from .personal_continuation import preview
        require(f.record() is not None and f.record()['pull'] is not None,'Original PR required')
        return preview(c,seconds=personal.plan['window']['expires_at'] - personal.plan['window']['issued_at'])
    if c.recoverable() and personal.grant is not None and personal.grant['approval'].startswith('pc2.'):
        # The existing finite advance decision owns durable human waiting for
        # these same one-operation CLI entries. Product's retained execution
        # still owns interrupted old product1/product2 reservations.
        from .personal_runner import AdvanceSelection
        selected = AdvanceSelection((operation,), 'CI' if operation == 'CI' else 'REVIEW', **options)
        if action in ('ci-preview', 'product-preview'):
            return c.advance_preview(selected, transport=f.transport)
        if args.reviewed.startswith('personal-advance:'):
            return c.advance(selected, reviewed=args.reviewed, authorized=args.authorize_execution, transport=f.transport)
    if action in ("ci-preview", "product-preview"):
        proposed = f.execution_preview(operation, **options)
        proposed.pop("binding", None)
        return proposed
    result = f.execute(operation, reviewed=args.reviewed, authorized=args.authorize_execution, **options)
    return {"status": result["status"], "result": result}
