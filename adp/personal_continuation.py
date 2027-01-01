"""Explicit same-Issue execution consent in the existing canonical checkpoint.

Admission and receipts are immutable. Only this current value is superseded;
earlier values remain in M1's ordinary parent history, not a second ledger.
"""
from copy import deepcopy
import re
import secrets

from .discovery_schema import digest
from .errors import ADPError
from .schema import fields, integer, key, require, string

TOKEN = re.compile(r"pc1\.(\d+)\.(\d+)\.([0-9a-f]{32})\.([0-9a-f]{64})\Z")

def validate(grant):
    fields(grant, "task setup previous checkpoint generation issued_at expires_at nonce ci selection subject" + (" approval" if "approval" in grant else ""))
    string(grant["task"]); string(grant["setup"], 512)
    for name in ("previous",):
        require(re.fullmatch(r"[0-9a-f]{64}", grant[name]) is not None, "Invalid prior execution consent")
    require(re.fullmatch(r"[0-9a-f]{40}", grant["checkpoint"]) is not None, "Invalid continuation checkpoint")
    integer(grant["generation"], 1); integer(grant["issued_at"]); integer(grant["expires_at"])
    require(60 <= grant["expires_at"] - grant["issued_at"] <= 3600, "Invalid continuation window")
    require(re.fullmatch(r"[0-9a-f]{32}", grant["nonce"]) is not None, "Invalid continuation nonce")
    require(type(grant["ci"]) is bool, "CI policy must be boolean")
    fields(grant["selection"], "policy selected_at")
    require(re.fullmatch(r"[0-9a-f]{64}", grant["selection"]["policy"]) is not None, "Invalid CI selection")
    integer(grant["selection"]["selected_at"])
    fields(grant["subject"], "checkpoint generation owner run workers source ref files administration"
        + (" completion" if "completion" in grant["subject"] else ""))
    require(grant["subject"]["checkpoint"] == grant["checkpoint"]
            and grant["subject"]["generation"] == grant["generation"], "Continuation subject differs")
    if "approval" in grant:
        body = {k: v for k, v in grant.items() if k != "approval"}
        view = {"grant": body, "accounting": "CUMULATIVE_UNCHANGED", "effects": "NOT_AUTHORIZED"}
        require(grant["approval"] == (decision_token(grant) if grant["approval"].startswith("pc2.") else
                f"pc1.{grant['issued_at']}.{grant['expires_at']}.{grant['nonce']}." + digest(view)),
                "Continuation approval differs from retained exact operands")


def decision_token(grant):
    """Human operands exclude machine time and clock-only M1 checkpoints."""
    subject = {k: v for k, v in grant["subject"].items() if k != "checkpoint"}
    return "pc2." + digest({"task": grant["task"], "setup": grant["setup"], "previous": grant["previous"],
        "generation": grant["generation"], "seconds": grant["expires_at"] - grant["issued_at"],
        "ci": grant["ci"], "selection_policy": grant["selection"]["policy"], "subject": subject})


def identity(personal):
    return digest(personal.grant) if personal.grant is not None else digest(personal.intent["approval"])


def effective(personal, grant):
    plan = deepcopy(personal.admission_plan)
    if grant is None:
        return plan
    validate(grant)
    require(grant["setup"] == personal.intent["approval"], "Foreign continuation admission")
    plan["window"].update(issued_at=grant["issued_at"], expires_at=grant["expires_at"], nonce=grant["nonce"])
    if not grant["ci"]:
        plan.update(check_requirements="NOT_REQUIRED", check_identity_status="NOT_REQUESTED", checks=[],
                    required_check_names=[], unresolved_check_names=[], accept_native_job_records=False)
    elif plan["check_requirements"] == "NOT_REQUIRED":
        # A true selection requires the existing native discovery/qualification
        # path. It must not reuse the former NOT_REQUIRED disposition as PASS.
        plan.update(check_requirements="PRESENT", check_identity_status="UNKNOWN")
    return plan


def historical(personal, checkpoint):
    """Resolve an actual historical grant; an absent field is original admission."""
    if checkpoint is None:
        return personal.admission_plan
    memory = personal.memory()
    from .git import git
    current = memory.observation()
    require(current["health"] == "SYNCED", "Synchronized continuation history required")
    git(memory.store, "merge-base", "--is-ancestor", checkpoint, current["checkpoint"])
    state, _ = memory._read_ref(checkpoint)
    return effective(personal, state["execution"].get("personal_grant"))


def selection(personal):
    return (personal.grant["selection"] if personal.grant is not None else
            {"policy": digest(personal.admission_plan), "selected_at": personal.admission_plan["window"]["issued_at"]})


def _staged_candidate(c, row, workers, subject, observed):
    """Authenticate existing partial work, without renewing its old request."""
    if row["phase"] != "INTERRUPTED" or row["developer"] is None or row["candidate"] is not None:
        return False
    from .config import Config
    from .execution_ports import GitExecutionPort, index_digest
    from .guard_types import Observation, Outcome, data
    from .policy_types import Operation
    from pathlib import Path
    candidates = [w for w in workers if w["purpose"] == "candidate" and w["phase"] == "RETIRED"
        and w["context"]["developer"] == row["developer"]]
    if not candidates:
        return False
    require(len(candidates) == 1, "Ambiguous retained Candidate partial work")
    worker = candidates[0]
    origin = c.source_origin(historical=True)  # Authentic Developer and accepted M1 result.
    root = c.personal.feature
    stage = row["actions"].get("stage:" + origin["label"])
    require(c.workers.settled(worker, _observed=observed)
            and worker["request"]["workspace"] == str(root)
            and worker["request"]["revision"] == subject["source"]
            and worker["context"]["developer_local_result"] == c.worker(row["developer"])["observation"]["result"]
            and origin["source"] == worker["source"] == subject["files"]
            and worker["admin"] == subject["administration"]
            and worker["context"]["index_digest"] == index_digest(root)
            and stage is not None and stage["operation"] == Operation.STAGE and stage["status"] == "OBSERVED"
            and stage["revision"] == subject["source"] and stage["source_ref"] == subject["ref"]
            and row["feature_administration"] is not None
            and "commit:" + origin["label"] not in row["actions"],
            "Retained staged Candidate source/index/effect differs")
    port = GitExecutionPort(Config.discover(root, remote=c.personal.plan["checkout"]["remote"],
        repository_id=c.personal.repository_id),
        bound_git_directory=Path(row["feature_administration"]["directory"]["path"]))
    actual = port.observe(stage)
    require(actual.status == "PRESENT" and data(actual) == stage["observation"],
            "Original STAGE observation differs")
    # The retirement checkpoint still contains the original enclosing commit
    # reservation. Match its actual subsequent abandonment, not just a private
    # phase or request seal. No transition is replayed at today's expired clock.
    settled, _ = c.workers._retired_checkpoint(worker, worker["retirement"]["settlement"])
    requirement = c.requirement("develop")
    original = settled["progress_guard"]["requirements"][requirement]
    active = original["active"]
    current = observed["state"]["progress_guard"]["requirements"][requirement]
    require(active is not None and active["action"]["hypothesis"] == "personal:commit:" + origin["label"]
            and active["context"] == c.guard._context(observed["state"], observed["tasks"][key(c.task_id)])
            and current["active"] is None and current["sequence"] == original["sequence"] + 1
            and current["last"] is not None and current["last"]["action"] == active["action"]
            and current["last"]["context"] == active["context"]
            and current["last"]["observation"] == data(Observation(Outcome.UNKNOWN,
                (c.workers._retirement_reference(worker),), tuple(original["unresolved"]))),
            "Original Candidate commit coordination settlement differs")
    return True


def _subject(c, *, _fence=True, _clock=False):
    """Read-only admission of a quiescent original subject, including after expiry."""
    from .personal_storage import INTENT, original_marker, read_private
    from pathlib import Path
    p = c.personal.admission_plan
    require(not c.episode, "Accounting episodes retain their existing continuation contract")
    require(read_private(c.personal.directory / INTENT) == c.personal.intent
            and original_marker(c.personal), "Original consent changed")
    observed = c.memory.observation()
    require(observed["health"] == "SYNCED" and observed["local_owner"]
            and c.personal.intent["phase"] == "ENROLLED", "Original synchronized enrolled owner required")
    require(observed["state"]["execution"].get("personal_grant") == c.personal.grant,
            "Execution grant superseded; reconnect")
    if c.track is not None:
        c.track.require_attachment()
        require(c.track.next_record() is None, "Retained successor transition must reconcile before continuation")
    require(not observed["inbox_count"] and not list(c.memory.control.glob("network-stop-*.json")),
            "Reconcile deliveries and confirmed transport stops first")
    guards = observed["state"]["progress_guard"]["requirements"]
    require(all(g["active"] is None and (g["campaign"] is None or g["campaign"]["stopped"] is not None
                or None not in g["campaign"]["results"]) for g in guards.values()), "Reconcile active reservations first")
    report = c.resume_report(_observed=observed)
    if report is not None:
        require(not (c.personal.state / "next-intent.json").exists(),
                "Retained successor transition must reconcile before continuation")
        accepted = report.resume_acceptance(observed)
        report.report_record(_observed=observed)
        c.quiescent(_observed=observed)
        # Terminal scope is the immutable COMPLETE receipt. There is no
        # current draft or worktree seal in the separate REPORT decision.
        return observed, {"checkpoint": observed["checkpoint"], "generation": observed["state"]["generation"],
            "owner": digest(observed["state"]["owner"]), "completion": digest(accepted),
            "run": accepted["run"], "workers": digest(accepted["workers"]), "source": accepted["source"],
            "ref": report.target.ref, "files": None, "administration": None}
    if c.track is None:
        from .personal_track import PersonalTrack
        PersonalTrack.require_standalone(c.personal)
    if not _clock:
        c.check_administration(c.record())
    for identifier, item in guards.items():
        if not _clock and key(c.task_id) in item["tasks"]:
            c.allowed(identifier, _observed=observed)
    row = c.record()
    require(row is not None or key(c.task_id) not in observed["tasks"], "Lost run journal cannot reset existing work")
    row = row or {"phase": "SCOPE", "revision": p["checkout"]["head"], "coordination": None,
                  "generation": observed["state"]["generation"], "actions": {}}
    require(row["coordination"] is None and row["generation"] == observed["state"]["generation"],
            "Reconcile original coordination first")
    if _fence:
        c.workers.fence()
    workers = c.workers.records()
    task = observed["tasks"].get(key(c.task_id))
    require(task is None or all(any(w["assignment"] == {"assignment_id": identifier, "task_key": task["key"],
        **{n: a[n] for n in ("generation", "worker", "source_revision")}} for w in workers)
        for identifier, a in task["assignments"].items()), "Unmapped M1 assignment cannot be paused")
    require(all(c.workers.settled(w, _observed=observed) for w in workers), "Reconcile original Workers first")
    for worker in workers:
        if worker["phase"] == "ACCOUNTED":
            c.workers.actual(worker, accounted=True)
    actions = observed["state"]["execution"]["actions"]
    require(c.actions_settled(actions)
            and all(c.local_settled(a) for a in row["actions"].values()), "Reconcile original effects first")
    for name in ("product.json", "publication.json", "report.json"):
        private = read_private(c.personal.state / name, optional=True)
        if private is None:
            continue
        if name == "product.json":
            from .personal_product import PersonalProduct
            private = PersonalProduct.retained_record(c, _observed=observed)
            PersonalProduct.require_resume_review_pointer(c, private, observed, workers=workers)
            if any(e['phase'] not in ('COMPLETE', 'INTERRUPTED') for e in private['execution']):
                require(PersonalProduct.settled_review(c, private, observed, workers=workers) is not None,
                        'Reconcile retained execution first')
        else:
            require(all(e['phase'] in ('COMPLETE', 'INTERRUPTED') for e in private.get('execution', [])),
                    'Reconcile retained execution first')
        intents = private.get("intents", [])
        if name == "publication.json":
            from .personal_publication import PersonalPublication
            private = PersonalPublication.retained_record(c, _observed=observed)
            identifier = private['action_id']
            logical = digest({'personal-publication':private['view']})
            if identifier not in actions and (not c.recoverable() or identifier != logical):
                # The existing selector may have committed before its distinct
                # successor declaration. Only a positively settled predecessor
                # authenticates that gap; absence alone supplies no authority.
                from .execution_memory import ExecutionJournal
                journal = ExecutionJournal(c.memory, clock=c.clock)
                predecessor = journal.effect_predecessor(identifier, logical)
                parent = next((aid for aid,a in actions.items() if a.get('effect',{}).get('permit') is not None
                    and a['task_key'] == key(c.task_id) and a['generation'] == observed['state']['generation']
                    and a['operation'] == 'PUSH'
                    and a['effect']['permit']['token'] == predecessor and a['effect']['logical_step'] == logical), None)
                require(predecessor is not None and parent is not None and journal.retired_effect(parent,c.guard),
                    'Reconcile the original publication predecessor first')
                identifier = parent
            # An authenticated original private intent has no admission to settle.
            intents = [] if identifier not in actions else [{"action": identifier}]
        if name == "report.json":
            intents = [private]
        if c.recoverable() and name in ('product.json','report.json'):
            from .personal_product import PersonalProduct
            selected = []
            for intent in intents:
                logical = (digest({'repository':c.personal.repository_id,'task':c.task_id,
                    'iteration':observed['tasks'][key(c.task_id)]['iteration']}) if name == 'report.json' else None)
                identifier = PersonalProduct.retained_action(c,intent,observed,logical=logical)
                if identifier is not None:selected.append({'action':identifier})
            intents = selected
        require(all(e["action"] in actions and c.guard.settled_action(actions[e["action"]]) for e in intents),
                "Reconcile retained effect intent first")
    # Existing source/containment checks do not authorize a new effect.
    root = c.personal.feature if c.personal.feature.exists() else Path(p["checkout"]["path"])
    from .git import value
    from .execution_containment import source_seal, admin_seal
    source_ref = value(root, "rev-parse", "--symbolic-full-name", "HEAD") if _clock else value(root, "symbolic-ref", "HEAD")
    subject = {"checkpoint": observed["checkpoint"], "generation": observed["state"]["generation"],
        "owner": digest(observed["state"]["owner"]), "run": digest(row), "workers": digest(workers),
        "source": value(root, "rev-parse", "HEAD"),
        "ref": None if _clock and source_ref == "HEAD" else source_ref,
        "files": source_seal(root), "administration": admin_seal(root, allow_detached=True) if _clock else admin_seal(root)}
    expected_ref = "refs/heads/" + p["feature"]["branch"] if root == c.personal.feature else p["checkout"]["ref"]
    if not _clock:
        require(subject["source"] == row["revision"] and subject["ref"] == expected_ref,
                "Current retained source/ref changed")
    dirty = value(root, "status", "--porcelain", "--untracked-files=all")
    if dirty and not _clock:
        matches = [w for w in workers if w["request"]["workspace"] == str(root)
            and w["result_source"] == subject["files"] and w["result_admin"] == subject["administration"]]
        require((row["phase"] in ("STAGE", "CANDIDATE", "COMMIT") and matches)
                or (c.recoverable() and row["phase"] == "DEVELOP" and any(w["purpose"] == "develop"
                    and w["phase"] == "SETTLED" and c.guard.retryable(w["attempt"]["facts"]) for w in matches))
                or _staged_candidate(c, row, workers, subject, observed),
                "Uncommitted source/index must match an actual accounted retained Worker")
    return observed, subject


def preview(c, *, seconds=None, github_ci=None, approved=None):
    from .personal_ci import github_ci_required
    task = c.memory.observation()["tasks"].get(key(c.task_id))
    if c.recoverable() and task is not None and "execution_clock" in task:
        current = c.personal.plan
        pending = task["execution_clock"]["waiting"]
        if (c.personal.grant is not None and seconds is None
                and (github_ci is None or github_ci is github_ci_required(current))
                and (pending is None or "operation" in pending.get("choice", {}))
                and (c.personal.grant["approval"].startswith("pc2.") or
                     current["window"]["issued_at"] <= c.clock() < current["window"]["expires_at"])):
            return None  # The separate execution decision owns its durable wait, even after machine expiry.
        from .execution_memory import invocation_lock
        with invocation_lock(c.memory.control, memory=c.memory):
            _reconcile_next_scope(c)
            return _clock_preview(c, seconds=seconds, github_ci=github_ci, approved=approved)
    current = c.personal.plan
    unchanged = github_ci is None or github_ci is github_ci_required(current)
    if seconds is None and unchanged and current["window"]["issued_at"] <= c.clock() < current["window"]["expires_at"]:
        return None  # The ordinary current-grant preview/resume remains authoritative.
    observed, subject = _subject(c)
    duration = 3600 if seconds is None else seconds
    require(type(duration) is int and 60 <= duration <= 3600, "Choose 60..3600 execution seconds")
    require(github_ci is None or type(github_ci) is bool, "CI policy must be boolean")
    now = c.clock()
    if approved:
        match = TOKEN.fullmatch(approved)
        require(match is not None, "Exact continuation approval required")
        issued, expires, nonce = int(match[1]), int(match[2]), match[3]
        require(expires - issued == duration and issued <= now < expires, "Continuation approval expired or changed")
    else:
        issued, expires, nonce = now, now + duration, secrets.token_hex(16)
    ci = github_ci_required(current) if github_ci is None else github_ci
    chosen = selection(c.personal) if ci is github_ci_required(current) else {
        "policy": digest({"setup": c.personal.intent["approval"], "github_ci": ci, "issued_at": issued, "nonce": nonce}),
        "selected_at": issued}
    grant = {"task": c.task_id, "setup": c.personal.intent["approval"], "previous": identity(c.personal),
        "checkpoint": observed["checkpoint"], "generation": observed["state"]["generation"],
        "issued_at": issued, "expires_at": expires, "nonce": nonce, "ci": ci, "selection": chosen, "subject": subject}
    validate(grant)
    view = {"grant": grant, "accounting": "CUMULATIVE_UNCHANGED", "effects": "NOT_AUTHORIZED"}
    token = f"pc1.{issued}.{expires}.{nonce}." + digest(view)
    if approved:
        require(token == approved, "Continuation subject or policy changed; preview again")
    return {"status": "CONTINUATION_PROPOSED", "result": view, "approval": token}


def apply(c, *, reviewed, authorized, seconds=None, github_ci=None):
    from .execution_memory import invocation_lock
    require(authorized is True, "Explicit continuation approval required")
    with invocation_lock(c.memory.control, memory=c.memory) as lease:
        if (reviewed or "").startswith("pc2."):
            return _clock_apply(c, reviewed=reviewed, seconds=seconds, github_ci=github_ci, _lease=lease)
        current = c.memory.observation()["state"]["execution"].get("personal_grant")
        if current is not None:
            # Retry/reconnect recognizes the exact grant, never a fresh clock.
            match = TOKEN.fullmatch(reviewed or "")
            if match and (int(match[1]), int(match[2]), match[3]) == (current["issued_at"], current["expires_at"], current["nonce"]):
                state, _ = c.memory._read_ref(current["checkpoint"])
                # Full original token is retained canonically, not just its nonce.
                require(state["execution"].get("personal_grant") != current, "Invalid continuation parent")
                require((github_ci is None or github_ci is current["ci"])
                        and (seconds is None or seconds == current["expires_at"] - current["issued_at"])
                        and current["approval"] == reviewed,
                        "Continuation approval differs")
                return {"status": "CONTINUATION_RETAINED", "expires_at": current["expires_at"], "execution": "NOT_STARTED",
                    "next_decision": "REVIEW_EXECUTION_PREVIEW"}
        proposal = preview(c, seconds=seconds, github_ci=github_ci, approved=reviewed)
        require(proposal is not None, "Current authority needs only ordinary continuation")
        with c.memory.transaction():
            head, state, tasks = c.memory._start()
            _, subject = _subject(c)
            require(subject == proposal["result"]["grant"]["subject"] and head == proposal["result"]["grant"]["checkpoint"],
                    "Continuation canonical subject changed")
            state["execution"]["personal_grant"] = {**proposal["result"]["grant"], "approval": reviewed}
            def fence():
                require(proposal["result"]["grant"]["issued_at"] <= c.clock() < proposal["result"]["grant"]["expires_at"],
                        "Continuation consent expired before checkpoint")
                c.memory._owner(state)
            c.memory._checkpoint(head, state, tasks, _fence=fence)
        return {"status": "CONTINUATION_AUTHORIZED", "expires_at": proposal["result"]["grant"]["expires_at"],
                "execution": "NOT_STARTED", "next_decision": "REVIEW_EXECUTION_PREVIEW",
                "next": "Reconnect and use the existing advance preview/approval"}


def _clock_proposal(c, *, seconds, github_ci, for_clock=False):
    """The existing continuation operands, with a durable human decision."""
    from .personal_ci import github_ci_required
    observed, subject = _subject(c, _fence=False, _clock=for_clock)
    clock = observed["tasks"][key(c.task_id)]["execution_clock"]
    pending = clock["waiting"] or (clock["open"] or clock["last"] or {}).get("decision", {})
    require(not pending or "choice" in pending or seconds is not None and github_ci is not None,
            "Retained decision choices missing; supply the original seconds and CI selection")
    chosen_before = pending.get("choice", {})
    if seconds is None:
        seconds = chosen_before.get("seconds")
    if github_ci is None:
        github_ci = chosen_before.get("github_ci")
    duration = 3600 if seconds is None else seconds
    require(type(duration) is int and 60 <= duration <= 3600, "Choose 60..3600 execution seconds")
    require(github_ci is None or type(github_ci) is bool, "CI policy must be boolean")
    ci = github_ci_required(c.personal.plan) if github_ci is None else github_ci
    now = c.clock()
    chosen = selection(c.personal) if ci is github_ci_required(c.personal.plan) else {
        "policy": digest({"setup": c.personal.intent["approval"], "github_ci": ci}), "selected_at": now}
    grant = {"task": c.task_id, "setup": c.personal.intent["approval"], "previous": identity(c.personal),
        "checkpoint": observed["checkpoint"], "generation": observed["state"]["generation"],
        "issued_at": now, "expires_at": now + duration, "nonce": secrets.token_hex(16),
        "ci": ci, "selection": chosen, "subject": subject}
    return observed, grant


def _clock_preview(c, *, seconds=None, github_ci=None, approved=None):
    observed, grant = _clock_proposal(c, seconds=seconds, github_ci=github_ci, for_clock=True)
    token = decision_token(grant)
    require(approved is None or approved == token, "Continuation material changed; preview the new decision")
    clock = observed["tasks"][key(c.task_id)]["execution_clock"]
    c.preparation_ms(clock)  # --seconds cannot extend an exhausted task allowance.
    _park(c, token[4:], {"seconds": grant["expires_at"] - grant["issued_at"], "github_ci": grant["ci"]})
    c.preparation_ms(c.memory.observation()["tasks"][key(c.task_id)]["execution_clock"])
    return {"status": "CONTINUATION_PROPOSED", "approval": token,
        "result": {"grant": grant, "accounting": "CUMULATIVE_UNCHANGED", "effects": "NOT_AUTHORIZED",
                   "decision": "DURABLE_UNTIL_MATERIAL_CHANGE", "machine_window": "STARTS_AFTER_CURRENT_REVALIDATION"}}


def _clock_apply(c, *, reviewed, seconds=None, github_ci=None, _lease=None):
    from .runtime_limits import attempt_remaining
    current = c.memory.observation()["state"]["execution"].get("personal_grant")
    if current is not None and current["approval"] == reviewed:
        require((seconds is None or seconds == current["expires_at"] - current["issued_at"])
                and (github_ci is None or github_ci is current["ci"]), "Continuation approval differs")
        c.factual()
        clock = c.memory.observation()["tasks"][key(c.task_id)]["execution_clock"]
        pending = clock["waiting"] or (clock["open"] or {}).get("decision", {})
        require(not pending or "operation" in pending.get("choice", {}) or pending["decision"] == reviewed[4:],
                "A different continuation decision is pending")
        if pending.get('choice', {}).get('operation') == 'advance':
            return {'status':'CONTINUATION_RETAINED', 'expires_at':current['expires_at'], 'execution':'NOT_STARTED',
                'next_decision':'REVIEW_EXECUTION_PREVIEW',
                'execution_preview':{'approval':'personal-advance:' + pending['decision']},
                'next':'Resume the retained finite advance decision with its original choices'}
        view, token = execution_preview(c, pending.get("choice", {}).get("operation", "resume"), _lease=_lease)
        return {"status": "CONTINUATION_RETAINED", "expires_at": current["expires_at"], "execution": "NOT_STARTED",
                "next_decision": "REVIEW_EXECUTION_PREVIEW", "execution_preview": {"result": view, "approval": token}}
    observed, grant = _clock_proposal(c, seconds=seconds, github_ci=github_ci)
    require(decision_token(grant) == reviewed, "Continuation material changed; preview the new decision")
    choice = {"seconds": grant["expires_at"] - grant["issued_at"], "github_ci": grant["ci"]}
    bound = _revalidate(c, reviewed[4:], choice)
    try:
        # A new grant also proposes an ordinary resume. Check its fresh Scope
        # before entering the joint grant and waiting-decision transaction.
        c.preview_scope(seconds=choice["seconds"])
        attempt_remaining(bound)
        with c.memory.transaction():
            head, state, tasks = c.memory._start()
            _, current_grant = _clock_proposal(c, seconds=seconds, github_ci=github_ci)
            require(decision_token(current_grant) == reviewed, "Continuation material changed during admission")
            c.guard._task_remaining(tasks[key(c.task_id)], require_active=True)
            validate({**current_grant, "approval": reviewed})
            view, token = c.invocation("resume", _decision=reviewed)
            operands = _wait_operands(c, token.removeprefix("personal-run:"), {**choice, "operation": "resume"})
            proof = c.authority.task_clock("wait", operands)
            task = tasks[key(c.task_id)]
            previous = task["execution_clock"]
            task["execution_clock"] = c.guard._clock_update(head, state, task, "wait", operands, proof)
            state["execution"]["personal_grant"] = {**current_grant, "approval": reviewed}
            c.memory._checkpoint(head, state, tasks, _fence=lambda: attempt_remaining(bound))
            from .runtime_limits import observe_task_charge
            observe_task_charge(previous, task["execution_clock"])
    except (ADPError, OSError):
        _park_refusal(c, reviewed[4:], choice)
        raise
    return {"status": "CONTINUATION_AUTHORIZED", "expires_at": current_grant["expires_at"],
            "execution": "NOT_STARTED", "next_decision": "REVIEW_EXECUTION_PREVIEW",
            "execution_preview": {"result": view, "approval": token},
            "next": "Approve the retained ordinary execution proposal; no execution is authorized by continuation consent alone"}


def _resume_decision(c, decision):
    """Resume the retained answer once; a crash cannot restart its watchdog."""
    from .runtime_limits import clock_domain
    clock = c.memory.observation()["tasks"][key(c.task_id)]["execution_clock"]
    pending = clock["waiting"]
    if pending is None:
        # A crashed response admission retains the exact decision on its clock;
        # absence of that witness cannot create a fresh response or grant.
        interval = clock["open"] or clock["last"] or {}
        pending = interval.get("decision")
        require(pending is not None and pending["decision"] == decision, "Original pending response is missing")
        if clock["open"] is None or clock["open"]["domain"] != clock_domain():
            operands = {"decision": decision, "checkpoint": c.memory.observation()["checkpoint"], "settle": True,
                **({"choice": pending["choice"]} if "choice" in pending else {})}
            c.guard.task_clock(c.task_id, "wait", operands, c.authority.task_clock("wait", operands))
            clock = c.memory.observation()["tasks"][key(c.task_id)]["execution_clock"]
            pending = clock["waiting"]
    require(pending["decision"] == decision, "Different pending decision")
    if clock["waiting"] is not None:
        operands = {**pending, "recovery_ms": c.preparation_ms(clock)}
        clock = c.guard.task_clock(c.task_id, "resume", operands, c.authority.task_clock("resume", operands))
    return clock


def _wait_operands(c, decision, choice):
    observed = c.memory.observation()
    pending = observed["tasks"][key(c.task_id)]["execution_clock"]["waiting"]
    if pending is not None and pending["decision"] == decision and pending.get("choice") == choice:
        return {**pending, "settle": True}
    operands = dict(decision=decision, choice=choice, checkpoint=observed["checkpoint"], settle=True)
    if pending is not None:
        operands["previous"] = pending
    return operands


def _park(c, decision, choice):
    operands = _wait_operands(c, decision, choice)
    return c.guard.task_clock(c.task_id, "wait", operands, c.authority.task_clock("wait", operands))


def _park_refusal(c, decision, choice, *, _lease=None, _preparation=None):
    # Native/effect/transport owners retain their own stop evidence. Authenticate
    # actual quiescence; never create a second hazard from an exception flag.
    try:
        _park(c, decision, choice)
        return True
    except (ADPError, OSError, ValueError, TypeError, KeyError):
        pass
    if _lease is None:return False
    # A refused nested transaction may revoke its M1 view. Reopen the same
    # existing coordinator under the original held invocation, as in execute.
    from .personal_storage import load_state
    from .personal_runner import PersonalCoordinator
    from .execution_memory import invocation_lock
    try:
        current = PersonalCoordinator(load_state(c.personal.directory), c.transport, c.ci_transport,
            runtime=c.runtime, clock=c.clock)
        with invocation_lock(current.memory.control, memory=current.memory, lease=_lease):
            clock = current.memory.observation()['tasks'][key(current.task_id)]['execution_clock']
            require(_preparation is None or clock['open'] is not None and clock['open']['id'] == _preparation,
                    'Original response preparation changed')
            return _park_refusal(current, decision, choice)
    except (ADPError, OSError, ValueError, TypeError, KeyError):
        return False  # Unknown facts grant no permission to pause.


def _revalidate(c, decision, choice):
    from .runtime_limits import attempt_remaining, operation_scope, settings_for
    current = c.memory.observation()["tasks"][key(c.task_id)]["execution_clock"]
    if current["open"] is not None:
        _subject(c, _fence=False, _clock=True)  # Cold active reentry cannot overlook an original unknown actor.
    clock = _resume_decision(c, decision)
    interval = clock["open"]
    bound = {"kind": "PREPARATION", "domain": interval["domain"], "started_ms": interval["started_ms"],
        "limit_ms": interval["recovery_ms"], "limit_source": "PREPARATION"}
    try:
        remaining = min(attempt_remaining(bound), c.guard._task_remaining({"execution_clock": clock}, require_active=True))
        with operation_scope(settings_for(c.transport), name="personal.continuation_admission", seconds=remaining / 1000):
            if c.resume_report() is None:
                c.fresh(_continuation=True)
            else:
                c.factual()
        attempt_remaining(bound)
    except (ADPError, OSError):
        _park_refusal(c, decision, choice)
        raise
    return bound


def _execution_choice(operation, duration, ci, *, seconds, github_ci, first_run=False):
    from .personal_storage import PersonalBlocked
    if (seconds is not None and seconds != duration) or (github_ci is not None and github_ci is not ci):
        if first_run:
            raise PersonalBlocked('FIRST_RUN_TERMS_CHANGED',
                'Use the reviewed first RUN duration and CI choice, or review the changed terms through ordinary continuation.')
        raise PersonalBlocked('EXECUTION_TERMS_CHANGED',
            'Use the reviewed execution duration and CI choice, or review the changed terms through ordinary continuation.')
    return {'operation': operation, 'seconds': duration, 'github_ci': ci}


def execution_preview(c, operation, *, seconds=None, github_ci=None, _lease=None):
    """Retain the existing personal-run decision while genuinely quiescent."""
    from .execution_memory import invocation_lock
    with invocation_lock(c.memory.control, memory=c.memory, lease=_lease):
        grant = c.personal.grant
        require(grant is not None and grant["approval"].startswith("pc2."), "Original prospective consent required")
        choice = _execution_choice(operation, grant['expires_at'] - grant['issued_at'], grant['ci'],
            seconds=seconds, github_ci=github_ci)
        _reconcile_next_scope(c)
        c.preparation_ms(c.memory.observation()["tasks"][key(c.task_id)]["execution_clock"])
        view, token = c.invocation(operation, _decision=grant["approval"])
        c.preview_scope()
        _park(c, token.removeprefix("personal-run:"), choice)
        c.preparation_ms(c.memory.observation()["tasks"][key(c.task_id)]["execution_clock"])
        return view, token


def _next_scope_track(c):
    p = c.personal.admission_plan
    return (c.recoverable() and p['execution_semantics']['version'] == 3 and c.track is not None
            and c.track.link['parent'] is not None)


def _next_scope_row(c):
    row = c.record()
    return (row is not None and row['phase'] == 'SCOPE' and 'disposition' not in row and row['original_review'] is None
            and not row['actions'] and row['coordination'] is None
            and row['revision'] == c.personal.admission_plan['checkout']['head']
            and row.get('contract') == c.personal.intent['original'])


def _reconcile_next_scope(c, *, first_terms=None, _before_recovery=None):
    """Finish the original prelaunch accounting under the entry point's lease."""
    grant = c.personal.grant
    if grant is None or not grant['approval'].startswith('pc2.') or not _next_scope_track(c) or not _next_scope_row(c):
        return
    p = c.personal.admission_plan
    observed = c.factual()
    task = observed['tasks'][key(c.task_id)]
    clock = task.get('execution_clock', {})
    interval = clock.get('open')
    workers = c.workers.records()
    if not workers or any(w['purpose'] != 'original' or w['request']['workspace'] != p['checkout']['path'] for w in workers):
        return
    pending = [w for w in workers if w['phase'] != 'SETTLED']
    if not pending:
        if interval is None:
            return
        # A loss after factual settlement may leave its original interval open.
        tail = c.workers.physical_tail(workers)
        _, tasks = c.memory._read_ref(tail['attempt']['checkpoint'])
        old_interval = tasks[task['key']]['execution_clock']['open']
        if (c.workers.settled_attempt(tail)['dispatch'] != 'NOT_DISPATCHED'
                or old_interval is None or old_interval['id'] != interval['id']):
            return
    elif len(pending) != 1 or pending[0]['phase'] not in ('SEED', 'PREPARED', 'SUBMITTED'):
        return
    elif interval is None and (pending[0]['phase'] != 'SEED' or clock.get('last') is None):
        return

    if first_terms is not None:
        seconds, github_ci = first_terms
        _next_run_choice(c, p['window']['expires_at'] - p['window']['issued_at'], seconds, github_ci)
    c.track.require_attachment()
    from .network_http import native_read_contexts
    state = observed['state']
    require(c.track.next_record() is None and not observed['inbox_count']
            and not state['execution']['actions'] and not list(c.memory.control.glob('network-stop-*.json'))
            and not native_read_contexts(c.memory.control), 'Original SCOPE effects or deliveries require reconciliation')
    if pending:
        selected = pending[0]
        require(all(item['active'] is None or identifier == selected['requirement']
                    for identifier, item in state['progress_guard']['requirements'].items()),
                'Unrelated Guard work requires reconciliation')
    if _before_recovery is not None:
        _before_recovery()
    with c.memory.transaction():
        # M1 ingress uses the same lock as the assignment and clock writes.
        current = c.memory.observation()
        require(current['checkpoint'] == observed['checkpoint'] and not current['inbox_count'],
                'Original SCOPE checkpoint or deliveries changed during reconciliation')
        if pending:
            c.workers.reconcile_prelaunch(selected, current, task)
        c.close_task_clock()


def _ordinary_admission_subject(c, observed, subject, grant):
    """Keep the original grant subject after exact SCOPE nonlaunch accounting."""
    original = grant['subject']
    if subject['workers'] == original['workers']:
        return subject
    if not _next_scope_track(c) or not _next_scope_row(c):
        return subject
    workers = c.workers.records()
    if not workers or any(w['purpose'] != 'original' or w['phase'] != 'SETTLED'
            or w['request']['workspace'] != c.personal.admission_plan['checkout']['path']
            or c.workers.settled_attempt(w)['dispatch'] != 'NOT_DISPATCHED'
            or not c.workers.settled(w, _observed=observed) for w in workers):
        return subject
    # A new ordinary answer already binds the full observed roster. The old
    # grant may name any exact prefix of the same authenticated physical chain.
    while workers:
        tail = c.workers.physical_tail(workers)
        workers.remove(tail)
        if digest(workers) == original['workers']:
            return {**subject, 'workers': original['workers']}
    return subject


def next_run_origin(c):
    """Recognize the original NEXT setup and its own prospective grant."""
    p = c.personal.admission_plan
    if not _next_scope_track(c):
        return False
    grant = c.personal.grant
    return grant is None or (grant['approval'].startswith('pc2.')
        and grant['previous'] == digest(c.personal.intent['approval'])
        and grant['selection']['policy'] == digest(p)
        and grant['expires_at'] - grant['issued_at'] == p['window']['expires_at'] - p['window']['issued_at'])


def next_run_state(c):
    """Read the exact first-RUN subject under its owning invocation."""
    from .personal_storage import PersonalBlocked
    if not next_run_origin(c):
        return None
    row = c.record()
    if row is not None and 'disposition' in row:
        c.factual()
        raise PersonalBlocked(row['disposition']['kind'], 'The original task was explicitly disposed of.')
    if row is not None and (row['phase'] != 'SCOPE' or row['actions'] or row['coordination'] is not None
            or row['original_review'] is not None):
        return None
    p = c.personal.admission_plan
    observed = c.factual()
    task = observed['tasks'].get(key(c.task_id))
    if c.personal.grant is not None:
        clock = task.get('execution_clock') if task is not None else None
        if clock is None:
            return None
        witness = clock['waiting'] or (clock['open'] or clock['last'] or {}).get('decision')
        if witness is not None and witness.get('choice', {}).get('operation') != 'run':
            return None  # The existing ordinary continuation owns the pending response.
    workers = c.workers.records()
    if workers or task is not None and task['assignments']:
        if c.personal.grant is None:
            return None  # Only the historical timed executor could have admitted this work.
        require(task is not None and c.workers.mapped(workers, task)
                and len(workers) == len(task['assignments']) and all(
                    worker['purpose'] == 'original' and worker['phase'] == 'SETTLED'
                    and c.workers.settled_attempt(worker)['dispatch'] == 'NOT_DISPATCHED'
                    and c.workers.settled(worker, _observed=observed) for worker in workers),
                'Reconcile the original SCOPE Worker before another first RUN')
    require(not observed['state']['execution']['actions'], 'Reconcile the original task effects before another first RUN')
    c.track.require_attachment()
    require(c.personal.intent['phase'] == 'ENROLLED' and c.track.next_record() is None,
            "Original NEXT attachment is incomplete or superseded")
    require(p['window']['issued_at'] <= c.clock(), "Original NEXT setup is not yet valid")
    c.check_administration(row)
    if row is not None:
        require(row['revision'] == p['checkout']['head'] and row['contract'] == c.personal.intent['original'],
                "Initial NEXT RUN material changed")
    return observed, row, workers


def _next_run_projection(c, initial):
    observed, _, _ = initial
    view, timed = c.invocation('run', _initial=initial)
    window = c.personal.admission_plan['window']
    view.pop('checkpoint')
    view.pop('expires_at')
    # The first decision starts with no Worker result. An authenticated SCOPE
    # nonlaunch remains in the physical journal without changing those terms.
    view.update(journal=digest(None), worker_inventory=digest([]), owner=digest(observed['state']['owner']),
        seconds=window['expires_at'] - window['issued_at'], admission='NEXT')
    task = observed['tasks'].get(key(c.task_id), {})
    reset = task.get('execution_clock', {}).get('reset')
    if reset is not None:
        view['task_time_reset'] = reset
    return view, 'personal-run:' + digest(view), timed


def _next_run_choice(c, duration, seconds, github_ci):
    from .personal_ci import github_ci_required
    return _execution_choice('run', duration, github_ci_required(c.personal.admission_plan),
        seconds=seconds, github_ci=github_ci, first_run=True)


def _ordinary_run_is_parked(c, initial, first_token):
    grant = c.personal.grant
    if grant is None:
        return False
    clock = initial[0]['tasks'][key(c.task_id)]['execution_clock']
    witness = clock['waiting'] or (clock['open'] or clock['last'] or {}).get('decision')
    if witness is None or witness['decision'] == first_token.removeprefix('personal-run:'):
        return False
    _, ordinary = c.invocation('run', _decision=grant['approval'])
    return witness['decision'] == ordinary.removeprefix('personal-run:')


def next_run_preview(c, *, seconds=None, github_ci=None, _before_recovery=None):
    from .execution_memory import invocation_lock
    if not next_run_origin(c):
        return None
    with invocation_lock(c.memory.control, memory=c.memory):
        _reconcile_next_scope(c, first_terms=(seconds, github_ci), _before_recovery=_before_recovery)
        initial = next_run_state(c)
        if initial is None:
            return None
        view, token, _ = _next_run_projection(c, initial)
        if _ordinary_run_is_parked(c, initial, token):
            return None
        _next_run_choice(c, view['seconds'], seconds, github_ci)
        task = initial[0]['tasks'].get(key(c.task_id))
        if task is not None and 'execution_clock' in task:
            c.preparation_ms(task['execution_clock'])
        c.preview_scope(seconds=view["seconds"])
        return view, token


def next_run(c, *, reviewed, authorized, seconds=None, github_ci=None):
    """Admit the separate first RUN into the ordinary clock and grant owners."""
    from .execution_memory import invocation_lock
    from .personal_storage import PersonalBlocked
    from .runtime_limits import attempt_remaining
    if not next_run_origin(c):
        return None
    with invocation_lock(c.memory.control, memory=c.memory) as lease:
        if authorized is True:
            _reconcile_next_scope(c, first_terms=(seconds, github_ci))
        initial = next_run_state(c)
        if initial is None:
            return None
        view, token, timed = _next_run_projection(c, initial)
        if _ordinary_run_is_parked(c, initial, token):
            return None
        require(authorized is True, "Explicit ordinary execution approval required")
        choice = _next_run_choice(c, view['seconds'], seconds, github_ci)
        if reviewed == timed and c.personal.grant is None:
            with c.task_clock_boundary(lease):
                return c.run(reviewed=reviewed, authorized=authorized, operation='run', _lease=lease)
        if reviewed != token:
            raise PersonalBlocked('PERSONAL_INVOCATION_CHANGED', 'The reviewed first RUN differs from the current local material.')
        with c.task_clock_boundary(lease):
            decision = token.removeprefix("personal-run:")
            c.initialize_run(_factual=True)
            clock = c.admit_task_clock()
            c.preparation_ms(clock)
            stopped = clock["open"] is clock["last"] is clock["waiting"] is None
            unopened = clock["sequence"] == 0 and c.personal.grant is None
            reset = clock.get("reset")
            if stopped and (unopened or reset is not None and view.get("task_time_reset") == reset):
                clock = _park(c, decision, choice)
            witness = clock["waiting"] or (clock["open"] or clock["last"] or {}).get("decision")
            require(witness is not None and witness.get("choice") == choice,
                    "Original first RUN choice changed")
            bound = _revalidate(c, decision, choice)
            preparation = c.memory.observation()["tasks"][key(c.task_id)]["execution_clock"]["open"]["id"]
            try:
                _, subject = _subject(c, _fence=False)
                current = next_run_state(c)
                if current is None or _next_run_projection(c, current)[1] != reviewed:
                    raise PersonalBlocked('PERSONAL_INVOCATION_CHANGED', 'The reviewed first RUN changed during admission.')
                machine_admission(c, subject, bound, initial=choice)
                c.track.personal = c.personal
                _, machine_token = c.invocation("run")
                attempt_remaining(bound)
                from .discovery_schema import work_contract
                work = work_contract(c.contract_issue(), **c.personal.plan["contract_policy"])
                return c.run(reviewed=machine_token, authorized=True, operation="run", _lease=lease, _work=work)
            except (ADPError, OSError):
                _park_refusal(c, decision, choice, _lease=lease, _preparation=preparation)
                raise


def machine_admission(c, subject, bound, *, current_decision=False, initial=None):
    """Existing grant projection after a verified answer; no allowance renewal."""
    from .personal_storage import load_state
    from .runtime_limits import attempt_remaining
    grant = c.personal.grant
    with c.memory.transaction():
        head, state, tasks = c.memory._start()
        clock = tasks[key(c.task_id)]['execution_clock']
        c.guard._task_remaining(tasks[key(c.task_id)], require_active=True)
        if grant is None:
            require(initial is not None and c.personal.grant is None, "Original prospective consent required")
            now = c.clock()
            refreshed = {"task": c.task_id, "setup": c.personal.intent["approval"], "previous": identity(c.personal),
                "checkpoint": head, "generation": state["generation"], "issued_at": now,
                "expires_at": now + initial["seconds"], "nonce": secrets.token_hex(16),
                "ci": initial["github_ci"], "selection": selection(c.personal), "subject": {**subject, "checkpoint": head}}
            refreshed["approval"] = decision_token(refreshed)
            validate(refreshed)
            state["execution"]["personal_grant"] = refreshed
            c.memory._checkpoint(head, state, tasks, _fence=lambda: attempt_remaining(bound))
        else:
            _, original = c.memory._read_ref(grant['checkpoint'])
            admitted = original[key(c.task_id)].get('execution_clock', {}).get('open')
        if grant is not None and (admitted is None or admitted['id'] != clock['open']['id']):
            now = c.clock()
            refreshed = {**grant, 'checkpoint': head, 'subject': {**subject, 'checkpoint': head},
                'issued_at': now, 'expires_at': now + grant['expires_at'] - grant['issued_at'],
                'nonce': secrets.token_hex(16)}
            if current_decision:
                # The finite operation proposal explicitly includes this exact
                # current subject. Its answer advances consent through pc2.
                refreshed['previous'] = identity(c.personal)
            if current_decision or initial is not None:
                refreshed['approval'] = decision_token(refreshed)
            validate(refreshed)
            state['execution']['personal_grant'] = refreshed
            c.memory._checkpoint(head, state, tasks, _fence=lambda: attempt_remaining(bound))
        elif grant is not None:
            require({k:v for k,v in grant['subject'].items() if k != 'checkpoint'} ==
                    {k:v for k,v in subject.items() if k != 'checkpoint'}, 'Admitted machine subject changed')
    c.personal = load_state(c.personal.directory)


def execute(c, *, reviewed, authorized, operation, seconds=None, github_ci=None):
    """Admit an unchanged existing operation, then immediately enter its owner."""
    from .execution_memory import invocation_lock
    from .personal_storage import load_state
    from .runtime_limits import attempt_remaining
    require(authorized is True, "Explicit ordinary execution approval required")
    with invocation_lock(c.memory.control, memory=c.memory) as lease:
        grant = c.personal.grant
        require(grant is not None and grant["approval"].startswith("pc2."), "Original prospective consent required")
        choice = _execution_choice(operation, grant['expires_at'] - grant['issued_at'], grant['ci'],
            seconds=seconds, github_ci=github_ci)
        _reconcile_next_scope(c)
        _, token = c.invocation(operation, _decision=grant["approval"])
        require(reviewed == token, "Personal invocation material changed; review its current proposal")
        decision = token.removeprefix("personal-run:")
        bound = _revalidate(c, decision, choice)
        preparation = c.memory.observation()["tasks"][key(c.task_id)]["execution_clock"]["open"]["id"]
        try:
            observed, subject = _subject(c, _fence=False)
            subject = _ordinary_admission_subject(c, observed, subject, grant)
            require({k:v for k,v in subject.items() if k != "checkpoint"} ==
                    {k:v for k,v in grant["subject"].items() if k != "checkpoint"},
                    "Continuation material changed; obtain the new decision")
            _, current_token = c.invocation(operation, _decision=grant["approval"])
            require(current_token == reviewed, "Personal invocation material changed during admission")
            machine_admission(c, subject, bound)
            # Keep the existing selected ports bound to the reloaded grant, as
            # the finite advance owner does after the same machine admission.
            if c.track is not None:c.track.personal = c.personal
            product = getattr(c, 'product', None)
            if "completion" in subject:
                from .personal_report import PersonalReport
                PersonalReport(c, transport=product.transport)
            elif product is not None:
                from .personal_product import PersonalProduct
                PersonalProduct(c, transport=product.transport)
            _, machine_token = c.invocation(operation)
            c.guard._task_remaining(c.memory.observation()["tasks"][key(c.task_id)], require_active=True)
            attempt_remaining(bound)  # Required also when adopting a cached grant after parent loss.
        except (ADPError, OSError):
            _park_refusal(c, decision, choice)
            raise
        # Same lease, exact reviewed material and current machine authority.
        # The existing executor retains all M2/M3/Worker/effect gates.
        try:
            with c.task_clock_boundary(lease):
                return c.run(reviewed=machine_token, authorized=True, operation=operation, _lease=lease)
        except (ADPError, OSError):
            # A failed nested invocation revokes its M1 view. A cold existing
            # coordinator qualifies current facts under the SAME held lease;
            # there is no unlocked gap in which another question can advance.
            _park_refusal(c, decision, choice, _lease=lease, _preparation=preparation)
            raise
