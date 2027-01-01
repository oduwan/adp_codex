"""One explicitly approved local personal draft, no forge or network Git writes.

The existing signed Conductor backend is unchanged. This small coordinator is
the single M1 writer and composes the real guard, policy, Git CAS, runtime and
project-evidence ports directly. Code review never implies product acceptance.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from contextlib import contextmanager
from copy import deepcopy
import hashlib
import re
from pathlib import Path
import time

from .execution_ports import local_observer_result
from .personal_read_frame import qualified as historical_operation
from .codex_runtime import CodexExecRuntime
from .config import Config
from .discovery_schema import digest, typed
from .discovery_types import Identity, Issue
from .enrollment import local_checkout
from .errors import ADPError, Conflict, GitError
from .execution_memory import invocation_lock
from .execution_policy import ReservedSafety
from .execution_ports import GitExecutionPort, index_digest
from .execution_types import ExternalObservation, RuntimeStatus
from .execution_containment import admin_seal, source_seal
from .git import author, git, value
from .guard import ProgressGuard
from .guard_types import Action, ActionKind, DecisionKind, Observation, Outcome, Permit, Requirement, data
from .personal_ci import github_ci_required, not_requested
from .personal_authority import PersonalAuthority
from .personal_enrollment import PersonalChoices, governance, selection
from .personal_history_product_git import administration
from .personal_storage import INTENT, LIMIT, PersonalBlocked, create_private, original_marker, read_private
from .personal_workers import PersonalWorkers
from .policy import PolicyProvider
from .policy_adapters import GitPolicyAdapter
from .policy_types import Authorization, Document, Effect, Operation, Permission, RepositorySnapshot, Request, Rules, SourceClaim, SourceKind, Task
from .project_validation import ProjectValidation
from .project_validation_github import GitHubEvidenceSource
from .project_validation_types import EvidencePolicy, Phase, RequiredCheck
from .schema import encode, fields, key, require
from .storage import atomic


class LocalPolicyAdapter(GitPolicyAdapter):
    """Inspect actual local Git state; remote refs stay honestly UNKNOWN."""
    def __init__(self, config, *, _governance_digest=None, **kwargs):
        super().__init__(config, **kwargs)
        self._governance_digest = _governance_digest

    def _remote_refs(self, config):
        raise GitError("Personal local-draft mode does not contact a Git remote")

    def inspect_entry(self, config, checkout):
        """Consume this call's actual checkout/config, never an ALLOW result."""
        fields(checkout, "path remote repository ref head")
        require(type(config) is Config and config == self.config
                and checkout["path"] == str(config.root) and checkout["remote"] == config.remote,
                "Local policy entry belongs to another checkout/configuration")
        # local_checkout accepts only the canonical HTTPS GitHub spelling.
        # Its parsed name has already removed ONE optional .git suffix.
        return self._inspect(config, _source=(checkout["head"], checkout["ref"], self.endpoint_digest(checkout)))

    @staticmethod
    def endpoint_digest(checkout):
        return hashlib.sha256(("https://github.com/" + checkout["repository"]).encode()).hexdigest()

    def _documents(self, root, head):
        if self._governance_digest is None:
            return super()._documents(root, head)
        require(not self.injected and len(self.paths) <= 15
                and all(kind == SourceKind.GOVERNANCE for _, kind in self.paths),
                "The local governance observation cannot include other policy sources")
        documents = governance(root, _revision=head, _regular_modes=("100644",))
        require({document["path"] for document in documents} == {path for path, _ in self.paths}
                and digest(documents) == self._governance_digest, "Project governance changed")
        return self.governance_documents(documents)

    @staticmethod
    def governance_documents(documents):
        return [Document(document["path"], SourceKind.GOVERNANCE,
                         hashlib.sha256(document["content"].encode("utf-8")).hexdigest())
                for document in documents]


@dataclass(frozen=True)
class AdvanceSelection:
    """Explicit conditional operands for one enrolled foreground slice."""
    operations: tuple[str, ...] = ()
    stop_after: str = "REVIEW"
    title: str | None = None
    body: str | None = None
    authorize_memory: bool = False
    assume_quiescence: bool = False
    confirm_rules: bool = False
    accept_plan_unavailable: bool = False
    accept_native: bool = False
    confirm_no_checks: bool = False
    delegate_merge: bool = False
    merge_method: str = "merge"
    accept_envelope: bool = False
    completion_reviewed: str | None = None
    confirm_acceptance: bool = False
    next_choices: PersonalChoices | None = None
    next_reviewed: str | None = None
    setup_approved: str | None = None
    reassess_review: str | None = None
    replan_code: str | None = None
    resolve_development: str | None = None

    def values(self):
        require(type(self.operations) is tuple and all(type(op) is str for op in self.operations)
                and len(set(self.operations)) == len(self.operations)
                and set(self.operations) <= set("RUN PUSH PR CI REVIEW CORRECT MERGE COMPLETE REPORT NEXT".split())
                and self.stop_after in "RUN PUSH PR CI REVIEW MERGE COMPLETE REPORT NEXT".split(), "Unsupported finite advance selection")
        require(all(type(getattr(self, name)) is bool for name in (
            "authorize_memory", "assume_quiescence", "confirm_rules", "accept_plan_unavailable", "accept_native",
            "confirm_no_checks", "delegate_merge", "accept_envelope", "confirm_acceptance"))
                and self.merge_method in ("merge", "squash"), "Exact advance choices required")
        require(not self.confirm_acceptance or self.completion_reviewed is not None,
                "Actual observed completion approval is required; future acceptance cannot be delegated")
        require((self.next_reviewed is None) == (self.setup_approved is None)
                and (self.next_reviewed is None or self.next_choices is not None), "Separate exact successor scope/setup approvals required")
        require(self.reassess_review is None or (type(self.reassess_review) is str
                and re.fullmatch(r"[0-9a-f]{64}", self.reassess_review) and "REVIEW" in self.operations),
                "Select the exact unsuccessful Product request and explicitly delegate REVIEW")
        require(self.replan_code is None or (type(self.replan_code) is str
                and re.fullmatch(r"[0-9a-f]{64}", self.replan_code) and "RUN" in self.operations),
                "Select the exact retired Code request and explicitly delegate RUN")
        require(self.resolve_development is None or (type(self.resolve_development) is str
                and re.fullmatch(r"[0-9a-f]{64}", self.resolve_development) and "RUN" in self.operations),
                "Select the exact evidence-only Developer UNKNOWN and explicitly delegate RUN")
        choices = self.next_choices
        require(choices is None or type(choices) is PersonalChoices, "Use exact typed successor choices")
        plain = data(replace(self, next_choices=None))
        if self.resolve_development is None:plain.pop("resolve_development")
        if choices is not None:
            plain["next_choices"] = data(replace(choices, directory=str(choices.directory),
                workspace=str(choices.workspace) if choices.workspace is not None else None))
        return plain


class PersonalCoordinator:
    def __init__(self, personal, transport, ci_transport, *, runtime=None, clock=None, readiness=None, readiness_authority=None, _track=True):
        self.readiness, self.readiness_authority = readiness, readiness_authority
        self.personal, self.transport, self.ci_transport = personal, transport, ci_transport
        self.clock = clock or (lambda: int(time.time()))
        self.memory = personal.memory()
        from .discovery_github import GitHubHTTPTransport
        from .project_validation_github import GitHubValidationHTTP
        for reader in (transport,ci_transport):
            if isinstance(reader,(GitHubHTTPTransport,GitHubValidationHTTP)):
                reader.bind_control(self.memory.control/'network-reads'/'personal')
        self.runtime = runtime or CodexExecRuntime(personal.state / "runtime")
        self.task_id = "personal:" + digest({"repository": personal.repository_id, "issue": personal.plan["issue_id"]})
        self.episode = personal.intent["kind"] == "ACCOUNTING_EPISODE"
        if self.episode:
            self.task_id = personal.task_id
        self.authority = PersonalAuthority(self)
        self.guard = ProgressGuard(self.memory, authority=self.authority, clock=self.clock)
        self.workers = PersonalWorkers(self)
        self.path = personal.state / "run.json"
        self.track = None
        self.operation_preparation = None
        if _track:
            from .personal_track import PersonalTrack
            self.track = PersonalTrack.for_enrollment(self)

    def live(self, *, _history_capture=None):
        report = getattr(self, 'product', None)
        if self.episode and callable(getattr(report, 'accepted_state', None)):
            return report.accepted_state()
        return self._live(_history_capture=_history_capture)

    @historical_operation
    def _live(self, *, _history_capture=None):
        # Recheck immutable retained consent and the actual owner. Do not rerun
        # Git configuration discovery for every nested evidence verification.
        p = self.personal.plan
        if self.personal.admission_plan["schema_version"] != 3:
            raise PersonalBlocked("FRESH_ENROLLMENT_REQUIRED", "Preserve the historical enrollment; prepare an isolated current-format enrollment.")
        if self.track is not None:
            self.track.require_attachment()
        if self.episode:
            _, _, subject = self.personal._active_view(memory=self.memory, allow_expired=False, now=self.clock(), _capture=_history_capture)
        else:
            from .runtime_limits import causal_require
            causal_require(read_private(self.personal.directory / INTENT) == self.personal.intent
                    and original_marker(self.personal),
                    "Personal consent changed or expired", phase="ADMISSION", invariant="PRIVATE_INTENT")
            now = self.clock()  # Original late time predicate, after authentic operands.
            window = self.execution_window()
            causal_require(window["issued_at"] <= now < window["expires_at"], "Personal consent changed or expired",
                    reason="CONSENT_EXPIRED" if now >= window["expires_at"] else "AUTHORIZATION_UNVERIFIED",
                    phase="ADMISSION", clock="CONSENT_UTC", invariant="CONSENT_VALIDITY",
                    expires_at_utc=window["expires_at"])
        observed = self.memory.observation()
        if not self.episode:
            require(observed["state"]["execution"].get("personal_grant") == self.personal.grant,
                    "Execution grant superseded; reconnect")
            require(self.personal.grant is None or (self.personal.grant["task"] == self.task_id
                    and self.personal.grant["generation"] == observed["state"]["generation"]
                    and self.personal.grant["subject"]["owner"] == digest(observed["state"]["owner"])),
                    "Foreign continuation task/generation/owner")
        require(observed["health"] == "SYNCED" and observed["local_owner"], "The original synchronized M1 owner is required")
        if self.episode:
            from .personal_episode import same_observation
            same_observation(subject, observed)
        row = self.record()
        require(row is None or row["generation"] == observed["state"]["generation"], "Personal execution generation changed")
        publication = getattr(self, "publication", None)
        report = getattr(self, "product", None)
        if callable(getattr(report, "accepted_result", None)):
            require(report.c is self and report.personal is self.personal
                and report.target.memory_id == self.personal.repository_id, "Selected REPORT identity changed")
        elif publication is None:
            self.check_administration(row)  # Unselected local runner retains its original contract.
        else:
            require(publication.c is self and publication.personal is self.personal
                    and publication.cfg.root == self.personal.feature
                    and publication.target.memory_id == self.personal.repository_id,
                    "Selected personal port differs from the admitted worktree/repository")
        require(self.personal.intent["phase"] == "ENROLLED", "Complete the original personal setup first")
        if self.episode:
            self.episode_fence()
        return observed

    def factual(self):
        """Authenticate the original local owner for accounting, never dispatch."""
        from .runtime_limits import causal_require
        require(not self.episode, "Accounting episodes retain their original explicit owner contract")
        causal_require(read_private(self.personal.directory / INTENT) == self.personal.intent
                and original_marker(self.personal),
                "Original personal consent binding changed", invariant="PRIVATE_INTENT")
        observed = self.memory.observation()
        causal_require(observed["health"] == "SYNCED" and observed["local_owner"],
                "Original synchronized accounting owner required", invariant="CANONICAL_OWNER")
        causal_require(observed["state"]["execution"].get("personal_grant") == self.personal.grant,
                "Original accounting grant required", invariant="CONSENT_VALIDITY")
        row = self.record()
        require(row is not None and row["generation"] == observed["state"]["generation"]
                or row is None and key(self.task_id) not in observed['tasks'] and not self.workers.records(),
                "Original accounting generation differs")
        return observed

    def recoverable(self):
        return not self.episode and "execution_semantics" in self.personal.plan

    def recoverable_local(self):
        return self.recoverable() and self.personal.plan['execution_semantics']['version'] in (2, 3)

    def admit_task_clock(self):
        require(self.recoverable(), "Explicit prospective active-task contract required")
        task = self.memory.observation()["tasks"][key(self.task_id)]
        if "execution_clock" not in task:
            operands = {"allowance_ms": self.personal.plan["execution_semantics"]["task_ms"]}
            self.guard.task_clock(self.task_id, "admit", operands, self.authority.task_clock("admit", operands))
        return self.memory.observation()["tasks"][key(self.task_id)]["execution_clock"]

    def open_task_clock(self):
        """One original cumulative interval, reused across nested owners."""
        clock = self.admit_task_clock()
        require(clock["waiting"] is None, "Resume the exact pending material decision before active work")
        from .runtime_limits import clock_domain
        if clock["open"] is not None and clock["open"]["domain"] != clock_domain():
            operands = {"identity": clock["open"]["id"], "domain": clock_domain()}
            self.guard.task_clock(self.task_id, "recover", operands, self.authority.task_clock("recover", operands))
            clock = self.memory.observation()["tasks"][key(self.task_id)]["execution_clock"]
        if clock["open"] is None:
            from .runtime_limits import clock_domain, clock_identity
            domain, at = clock_domain(), int(time.monotonic() * 1000)
            operands = {"identity": clock_identity(clock, domain, at), "domain": domain, "at_ms": at,
                "limit_ms": clock["allowance_ms"] - clock["charged_ms"], "recovery_ms": self.preparation_ms(clock)}
            self.guard.task_clock(self.task_id, "start", operands, self.authority.task_clock("start", operands))
        self.guard._task_remaining(self.memory.observation()["tasks"][key(self.task_id)], require_active=True)

    def preparation_ms(self, clock):
        """Existing finite preparation profile, capped by the original task fuse."""
        from .runtime_limits import LEGACY, BudgetRefusal
        remaining = clock["allowance_ms"] - clock["charged_ms"]
        if remaining <= 0:
            raise BudgetRefusal("TASK_TIME_EXHAUSTED", "Cumulative active task allowance exhausted")
        profile = self.personal.plan["execution_semantics"]
        seconds = profile.get("runtime_limits", LEGACY.values())["operation_timeout_seconds"]
        return min(remaining, seconds * 1000)

    def prepare_task_clock(self):
        """The existing H1 preparation boundary, shared by Personal consumers."""
        from .runtime_limits import current_budget
        checkpoint = self.memory.observation()['checkpoint']
        if self.recoverable():
            clock = self.memory.observation()['tasks'][key(self.task_id)].get('execution_clock')
            pending = clock['waiting'] if clock is not None else None
            if pending is not None and pending.get('choice',{}).get('operation') == 'advance':
                # Resume preparation for another operation question, never
                # execute the old selection or skip a pending RUN response.
                from .personal_continuation import _resume_decision
                _resume_decision(self,pending['decision'])
            self.open_task_clock()
            task = self.memory.observation()['tasks'][key(self.task_id)]
            remaining = min(self.preparation_ms(task['execution_clock']),
                self.guard._task_remaining(task, require_active=True))
            budget = current_budget()
            if budget is not None:budget.tighten(seconds=remaining / 1000)
        return checkpoint

    def close_task_clock(self):
        if not self.recoverable():return
        observed = self.factual()
        task = observed['tasks'].get(key(self.task_id))
        clock = task.get('execution_clock') if task is not None else None
        if clock is None or clock['open'] is None:return
        report = getattr(self, "product", None)
        stopped_report = (report.clock_stopped_report(observed)
            if callable(getattr(report, "clock_stopped_report", None)) else None)
        self.quiescent(_observed=observed, _stopped_report=stopped_report)
        from .runtime_limits import clock_domain, clock_elapsed
        interval = clock['open'];domain = clock_domain()
        operation = 'charge' if interval['domain'] == domain else 'recover'
        operands = (dict(identity=interval['id'],elapsed_ms=clock_elapsed(interval,domain,int(time.monotonic()*1000)))
            if operation == 'charge' else dict(identity=interval['id'],domain=domain))
        if stopped_report is not None:
            operands["stopped_report"] = stopped_report
        self.guard.task_clock(self.task_id,operation,operands,self.authority.task_clock(operation,operands))

    @contextmanager
    def task_clock_boundary(self, lease, *, nested=False, refusal=None):
        """Settle a foreground owner's interval before releasing its lease.

        A nested consumer leaves the inclusive interval to its caller. Failure
        alone proves nothing: the existing factual/quiescence checks must pass.
        A refused transaction may revoke its M1 view; cold accounting still uses
        the original held lease, without reviving that view or execution rights.
        """
        failed = False
        try:
            yield
        except BaseException:
            failed = True
            raise
        finally:
            if not nested and self.recoverable():
                try:
                    self.close_task_clock()
                except (ADPError, OSError, ValueError, TypeError, KeyError):
                    try:
                        from .personal_storage import load_state
                        current = PersonalCoordinator(load_state(self.personal.directory), self.transport,
                            self.ci_transport, runtime=self.runtime, clock=self.clock,
                            _track=not callable(getattr(getattr(self, 'product', None), 'accepted_result', None)))
                        if callable(getattr(getattr(self, 'product', None), 'accepted_result', None)):
                            from .personal_report import PersonalReport
                            PersonalReport(current, transport=self.product.transport)
                        with invocation_lock(current.memory.control, memory=current.memory, lease=lease):
                            current.close_task_clock()
                    except (ADPError, OSError, ValueError, TypeError, KeyError) as error:
                        # Retain the original failure, but never silently report
                        # a successful return when factual clock closure failed.
                        if not failed:
                            self.retain_effect_refusal(error, refusal)
                            raise

    @staticmethod
    def retain_effect_refusal(error, refusal):
        """A failed clock close still reports the original returned effect evidence."""
        from .runtime_limits import causal_details
        if (isinstance(refusal, dict) and refusal.get("status") in ("NETWORK_UNRESOLVED", "NETWORK_ATTEMPT_STOPPED")
                and "facts" in refusal and isinstance(refusal.get("cause"), dict)):
            cause = causal_details(tuple(refusal["cause"].items()))
            if cause is not None:
                error.causal = tuple(cause.items())
                error.known_result = {**refusal, "task_accounting": "UNCONFIRMED"}

    def episode_fence(self):
        """Final nonblocking consent/owner check after full evidence validation."""
        from .accounting_policy import entry
        window = self.personal.plan["window"]
        require(window["issued_at"] <= self.clock() < window["expires_at"]
                and read_private(self.personal.root.state / "accounting-recovery" / "revoked" /
                         (digest(self.personal.intent["approval"]) + ".json"), optional=True) is None, "Episode consent expired or revoked")

    def seconds_left(self):
        self.live()
        return self.execution_window()["expires_at"] - self.clock()

    def renewable_operation(self):
        grant = self.personal.grant
        return self.recoverable() and grant is not None and grant["approval"].startswith("pc2.")

    def operation_expiry(self, now, *, durable):
        original = self.personal.plan["window"]
        if durable and self.renewable_operation() and now >= original["expires_at"]:
            return now + min(300, original["expires_at"] - original["issued_at"])
        return min(now + 300, original["expires_at"])

    @contextmanager
    def operation_validation(self, window, *, after_expiry):
        if not after_expiry:
            yield
            return
        self.factual()
        require(self.renewable_operation() and self.operation_preparation is None,
                "Current bounded operation preparation requires original prospective authority")
        self.operation_preparation = window
        try:
            yield
        finally:
            self.operation_preparation = None

    def execution_window(self):
        if self.operation_preparation is not None:
            return self.operation_preparation
        enclosing = self.personal.plan["window"]
        if self.renewable_operation():
            for owner in (getattr(self, "product", None), getattr(self, "publication", None)):
                admitted = getattr(owner, "admitted_window", None)
                if (admitted is not None and (window := admitted()) is not None
                        and window["issued_at"] >= enclosing["expires_at"]):
                    return window
        return enclosing

    def record(self):
        row = read_private(self.path, optional=True)
        if row is not None:
            fields(row, "schema_version approval generation phase revision original_review developer candidate code_review actions coordination gates feedback observations feature_administration" + (" contract contract_at" if row.get("schema_version") == 3 else "") + (" disposition" if "disposition" in row else ""))
            require(row["schema_version"] in (2, 3) and type(row["schema_version"]) is int
                    and row["approval"] == self.personal.intent["approval"]
                    and type(row["generation"]) is int and row["generation"] > 0,
                    "Personal execution journal or generation changed")
            require(row["phase"] in ("SCOPE", "FEATURE", "FEATURE_TRANSITION", "DEVELOP", "STAGE", "CANDIDATE", "COMMIT",
                    "SOURCE_TRANSITION", "CODE", "CHECKS", "CHECKS_TRANSITION", "CANDIDATE_REJECTED", "LOCAL_DRAFT_CODE_REVIEWED", "INTERRUPTED")
                    and type(row["observations"]) is int and 0 <= row["observations"] <= self.personal.plan["window"]["maximum_check_observations"]
                    and type(row["feedback"]) is list and len(row["feedback"]) <= 8
                    and type(row["gates"]) is list and len(row["gates"]) <= 3, "Malformed personal phase or finite accounting")
            if self.recoverable_local():
                from .personal_storage import local_execution_record
                local_execution_record(row)
        return row

    def check_administration(self, row=None, *, _reader=None):
        reader = _reader or administration
        root = Path(self.personal.plan["checkout"]["path"])
        observed = reader(root)
        require(observed == self.personal.plan["administration"],
                "Original product Git administration changed")
        if row is not None and row["feature_administration"] is not None:
            feature = observed if self.personal.feature == root else reader(self.personal.feature)
            require(feature == row["feature_administration"], "Feature Git administration changed")

    def save(self, row, *, _factual=False):
        from .personal_read_frame import forbid_writes
        forbid_writes()
        if _factual:
            observed = self.memory.observation()
            unstarted = (row['phase'] == 'SCOPE' and not self.workers.records()
                and not observed['state']['execution']['actions']
                and all(not t['assignments'] for t in observed['tasks'].values())
                and row['coordination'] is None and not row['actions'])
            require((self.workers._scope() is not None or unstarted) and observed["health"] == "SYNCED" and observed["local_owner"]
                    and row["generation"] == observed["state"]["generation"],
                    "Original owning factual projection required")
        else:
            self.live()
        create_private(self.personal.state)
        atomic(self.path, encode(row, LIMIT))

    def revision(self):
        row = self.record()
        return row["revision"] if row else self.personal.plan["checkout"]["head"]

    def source_origin(self, *, historical=False):
        row = self.record()
        if row is not None and row["developer"] is not None:
            worker = self.worker(row["developer"])
            require(worker["purpose"] == "develop" and worker["observation"]["result"]["outcome"] == "PASS",
                    "Source origin must be its actual successful unapproved Developer")
            if historical:
                from .personal_history import retained
                retained(self.runtime, worker)
                current = self.memory.observation()
                job = current["tasks"][key(self.task_id)]["assignments"].get(worker["assignment"]["assignment_id"])
                require(worker["phase"] == "ACCOUNTED" and worker["observation"]["result"]["approved"] is False
                        and worker["observation"]["result"]["criteria"] == [] and job is not None
                        and job["status"] == "accepted" and job["result"] == self.workers.result(worker)
                        and job["worker"] == "worker:" + row["developer"]
                        and job["generation"] == worker["request"]["generation"] == current["state"]["generation"]
                        and job["source_revision"] == worker["request"]["revision"], "Historical source author evidence differs")
            else:
                self.workers.actual(worker, accounted=True)
            return {"kind": "DEVELOPER", "label": row["developer"], "authors": ["worker:" + row["developer"]],
                    "source": worker["result_source"]}
        require(self.episode, "An actual Developer or qualified retained candidate origin is required")
        from .personal_adoption import adopted
        return adopted(self, historical=historical)

    def source_authors(self):
        if not self.episode:
            # Existing M7 proves the exact current code Reviewer separately.
            # Its Developer author was at the precommit SHA, not the active
            # MERGE reservation's committed SHA. Preserve that author contract.
            identifier = self.record()["developer"]
            require(type(identifier) is str, "Actual source author is missing")
            return ("worker:" + identifier,)
        return tuple(self.source_origin(historical=True)["authors"])

    def assign_worker(self, row):
        if not self.episode:
            return self.memory.assign(self.task_id, "worker:" + row["request"]["id"])
        from .accounting_policy import consume_request
        with self.memory.transaction():
            self.live()
            head, state, tasks = self.memory._start()
            consume_request(state, key(self.task_id), row["request"]["id"], row["purpose"])
            result = self.memory._assign(state, tasks, self.task_id, "worker:" + row["request"]["id"])
            self.memory._checkpoint(head, state, tasks, _fence=self.episode_fence)
            return result

    def charge_check(self, identifier):
        if not self.episode:
            return
        from .accounting_policy import entry
        with self.memory.transaction():
            self.live()
            head, state, tasks = self.memory._start()
            usage = entry(state)["usage"]
            hashed = digest(identifier)
            if hashed not in usage["check_ids"]:
                usage["check_ids"].append(hashed)
                usage["checks"] += 1
                self.memory._checkpoint(head, state, tasks, _fence=self.episode_fence)

    def specification(self, purpose):
        if purpose == "feature":
            return Requirement(self.task_id, "local-feature", ("feature-prepared",))
        semantic = purpose in ("original", "candidate")
        return Requirement(self.task_id, "semantic-" + purpose if semantic else "product",
                           (purpose,) if semantic else (self.personal.plan["criterion"],))

    def requirement(self, purpose, *, _admit=False):
        """Read the exact admitted identity; only prospective callers may admit."""
        spec = self.specification(purpose)
        observed = self.memory.observation()
        row = self.record()
        require(observed["health"] == "SYNCED" and observed["local_owner"]
                and observed["state"]["repository_id"] == self.personal.repository_id
                and row is not None and row["generation"] == observed["state"]["generation"],
                "The current original owning requirement subject is required")
        task = self.memory._task(observed["tasks"], self.task_id)
        identifier = self.guard._registered(observed["state"], task, spec)
        if identifier is not None:
            return identifier
        from .guard_schema import requirement_id
        expected = requirement_id(spec.contract, spec.gate)
        workers = self.workers.records() if _admit is True else []
        assignments = {worker["assignment"]["assignment_id"] for worker in workers if worker["assignment"] is not None}
        require(_admit is True and not (row["coordination"] is not None and row["coordination"]["requirement"] == expected)
                and set(task["assignments"]) <= assignments
                and not any(worker["requirement"] == expected for worker in workers)
                and not (purpose == "feature" and ("feature" in row["actions"] or (self.personal.state / "adoption.json").exists()))
                and not (purpose not in ("feature", "original", "candidate") and
                         (row["developer"] is not None or row["candidate"] is not None
                          or row["code_review"] is not None or row["gates"]
                          or any(label != "feature" for label in row["actions"]))),
                "The existing exact requirement is missing; do not repair or reset admission")
        from .personal_read_frame import forbid_writes
        forbid_writes()
        proof = self.authority.operator_evidence("admission", self.guard.admission_subject(self.task_id, spec),
            {"task_id": self.task_id, "requirement": data(spec)})
        return self.guard.register(self.task_id, spec, proof)

    def review_requirement(self, *, _observation_only=False):
        """Verification cannot admit/repair a missing episode baseline."""
        return self.requirement("develop")

    def allowed(self, requirement, *, _observed=None):
        if _observed is None:
            state, task, item = self.guard._snapshot(self.task_id, requirement)
            decision = self.guard._decision(requirement, state, task, item)
        else:
            require(_observed["health"] == "SYNCED" and _observed["local_owner"], "Current owning canonical snapshot required")
            state, task = _observed["state"], _observed["tasks"][key(self.task_id)]
            item = self.guard._get(state, task, requirement)
            decision = self.guard._decision(requirement, state, task, item)
        if decision.kind != DecisionKind.ALLOW:
            code = "PERSONAL_FORENSIC_RECOVERY_UNSUPPORTED" if decision.kind == DecisionKind.FORENSIC_REQUIRED else "PROGRESS_GUARD_STOPPED"
            detail = decision.kind.value
            if item["active"] is not None and decision.kind == DecisionKind.FORENSIC_REQUIRED:
                detail = "EXPIRED_RESERVATION" if self.guard._now() > item["active"]["deadline"] else "ACTIVE_RESERVATION"
            elif item["campaign"] and item["campaign"]["stopped"] is None and None in item["campaign"]["results"] and decision.kind == DecisionKind.FORENSIC_REQUIRED:
                detail = "ACTIVE_CAMPAIGN"
            raise PersonalBlocked(code, "Follow the retained M2 disposition.",
                subreason=detail)

    def _checkout_identity(self, checkout):
        """Current original checkout and exact own commit recovery."""
        plan = self.personal.plan
        expected_checkout = dict(plan["checkout"])
        if not plan["feature"]["prepare"] and self.record() is not None:
            expected_checkout["head"] = self.revision()
            label = 'commit:' + (self.record()['developer'] or '')
            current = self.local_action(label)[1] if self.recoverable() else self.record()['actions'].get(label)
            if current is not None and checkout["head"] != expected_checkout["head"]:
                observed = GitExecutionPort(Config.discover(Path(expected_checkout["path"]), remote=plan["checkout"]["remote"],
                    repository_id=self.personal.repository_id), bound_git_directory=Path(plan["administration"]["directory"]["path"])).observe(current)
                require(observed.status == "PRESENT" and observed.revision == checkout["head"],
                        "Source advanced without the exact current bound commit")
                expected_checkout["head"] = observed.revision
        require(checkout == expected_checkout, "Original checkout or committed governance changed")

    def _clean_checkout(self):
        plan = self.personal.plan
        if self.record() is None or self.record()["phase"] in ("SCOPE", "FEATURE", "FEATURE_TRANSITION"):
            require(not value(Path(plan["checkout"]["path"]), "status", "--porcelain", "--untracked-files=all"),
                    "Original checkout changed before scope admission or feature preparation")

    def _check_checkout(self, checkout):
        """The full original admission order remains identity, governance, clean."""
        self._checkout_identity(checkout)
        plan = self.personal.plan
        require(digest(governance(Path(plan["checkout"]["path"]))) == plan["governance_digest"],
                "Original checkout or committed governance changed")
        self._clean_checkout()

    def _local_entry(self, root):
        """Same-root fresh policy entry; the adapter must establish governance."""
        view = self.memory._owning_view()
        if (not self.episode and root == Path(self.personal.plan["checkout"]["path"])
                and view is not None and view["lease"] is not None
                and all(getattr(getattr(self, name), "__func__", None) is getattr(PersonalCoordinator, name)
                        for name in ("local", "_check_checkout", "_checkout_identity", "_clean_checkout", "provider"))):
            self.live()
            remote = self.personal.plan["checkout"]["remote"]
            config = Config.discover(root, remote=remote)  # Preserve file/default identity validation first.
            checkout = local_checkout(root, remote, _config=config)
            self._checkout_identity(checkout)
            self._clean_checkout()
            self.live()
            return config, checkout
        self.local()  # Recovery, other roots, H3, custom and cold callers stay fresh.
        return None

    @historical_operation
    def local(self):
        """Current local execution subject, never a current GitHub ALLOW."""
        self.live()
        p = self.personal.plan
        self._check_checkout(local_checkout(Path(p["checkout"]["path"]), p["checkout"]["remote"]))
        self.live()

    def selected_readiness(self, snapshot, issue, *, reviews=None, authority=None, admitted=False):
        """Verify only the selected disposition; no planning or target reads."""
        from .discovery import DependencyPlanner, adverse_readiness
        if reviews is None:
            snapshot = replace(snapshot, issues=(issue,), pulls=tuple(p for p in snapshot.pulls
                if any(r.kind == "PULL_REQUEST" and r.target.issue_id == p.identity.issue_id for r in issue.relations)))
            reviews = tuple(self.readiness.reviews((snapshot,))) if self.readiness is not None else ()
            authority = self.readiness_authority
        verifier = DependencyPlanner(authority=authority, clock=self.clock)
        verified = [r for r in reviews if r.identity == issue.identity
            and verifier._verified((snapshot,), issue, r, self.clock())]
        require(len(verified) <= 1, "Conflicting current selected readiness reviews")
        own = verified[0] if verified else None
        effective = own
        if effective is None and admitted and self.track is not None:
            # Missing provider output cannot erase an applicable signed adverse
            # decision retained by a pre-correction admission.
            from .discovery_types import ReadinessReview
            historical = [typed(ReadinessReview, row)
                for row in self.track.admission().get("readiness_reviews", ()) if row["identity"] == data(issue.identity)]
            if any(adverse_readiness(r) and r.observed_at <= self.clock() <= r.expires_at for r in historical):
                from .discovery_schema import contract_digest
                seed = next(i for i in self.track.seed().issues if i.identity == issue.identity)
                if contract_digest(seed, **self.personal.plan["contract_policy"]) == contract_digest(issue, **self.personal.plan["contract_policy"]):
                    effective = next((r for r in self.track.admitted_reviews() if r.identity == issue.identity
                        and r.observed_at <= self.clock() <= r.expires_at), None)
        if effective is not None and adverse_readiness(effective):
            raise PersonalBlocked("CURRENT_READINESS_REASSESSMENT_REQUIRED",
                "The current independent task disposition does not permit new execution; retain historical results.")
        if admitted and own is not None and self.track is not None:
            declared = {Identity(issue.identity.repository_id, r.target.issue_id) for r in issue.relations
                if r.kind == "BLOCKED_BY" and r.confidence == "NATIVE"
                and r.target.repository.lower() == snapshot.repository.name.lower() and r.target.issue_id is not None}
            declared.update(i for r in self.track.admitted_reviews()
                if r.identity == issue.identity for i in r.confirmed_dependencies)
            if any(i not in declared for i in own.confirmed_dependencies):
                raise PersonalBlocked("WORK_CONTRACT_CHANGED", "A newly confirmed relationship requires a track admission decision.")
        if admitted and self.track is not None and (self.personal.state / "prepared-track.json").exists():
            from .personal_track_preparation import require_retained_meaning
            row = self.record()
            if row is not None and row["original_review"] is not None:
                bundle = self.worker(row["original_review"])["context"]["track_preparation"]
                require_retained_meaning(self.track, bundle, current=own)
        return own

    @historical_operation
    def fresh(self, *, _history_capture=None, _reconcile=False, _continuation=False, _planning=False):
        """Complete remote admission; routine local transitions use local()."""
        self.factual() if _continuation else self.live()
        if self.track is not None and self.track.selection is None:
            raise PersonalBlocked("FRESH_ENROLLMENT_REQUIRED", "Retain the frozen track as historical evidence; prepare a new isolated current selector enrollment.")
        plan = self.personal.plan
        observation, owner = selection(Path(plan["checkout"]["path"]), plan["checkout"]["remote"], self.personal.repository_id, self.transport, backlog=self.track.selection if self.track else None, task=None if _planning else plan["issue"])
        self._check_checkout(observation.checkout)
        original = [i for i in observation.snapshot.issues if i.identity.issue_id == plan["issue_id"]]
        if owner != plan["owner"]:
            raise PersonalBlocked("CURRENT_OWNER_OR_ACCESS_CHANGED", "Reobserve the current account and repository access; preserve the owning attempt.")
        if len(original) != 1:
            conflict = any(i.number == plan["issue"] for i in observation.snapshot.issues)
            raise PersonalBlocked("CURRENT_TASK_IDENTITY_CONFLICT" if conflict else "SELECTED_TASK_OBSERVATION_UNAVAILABLE",
                "The selected stable Issue identity is not completely observed. Resolve its required native Issue/decision observations before dispatch.")
        from .discovery import complete_snapshot
        required_fields = set()
        if plan["contract_policy"]["governing_labels"] or self.track and self.track.selection and self.track.selection.labels:
            required_fields.add("labels")
        if plan["contract_policy"]["governing_assignees"]:
            required_fields.add("assignees")
        if self.track and self.track.selection and self.track.selection.milestone is not None:
            required_fields.add("milestone")
        if not complete_snapshot(observation.snapshot, (original[0].identity,), fields=required_fields):
            raise PersonalBlocked("REQUIRED_TASK_OBSERVATION_INCOMPLETE", "Resolve required selected-Issue identity, dependency, reference or membership observations before dispatch.")
        self.current_observation = observation
        if self.track is not None and self.track.selection is not None:
            from .discovery import selected_member
            member = selected_member(self.track.selection, original[0])
            if member is not True or original[0].identity in self.track.selection.context:
                raise PersonalBlocked("CURRENT_TASK_REMOVED_FROM_SELECTION" if member is False else "SELECTOR_OBSERVATION_INCOMPLETE", "Settle the original attempt before cancellation/handoff; no new dispatch.")
        if original[0].state != "open":
            raise PersonalBlocked("CURRENT_TASK_CLOSED", "Settle the original attempt and explicitly cancel/supersede it, or assess actual completion; closure is not acceptance.")
        from .discovery import classify_pulls
        owned = None
        product = getattr(self, "product", None)
        record = product.record() if product is not None else None
        if record is not None and record["pull"] is not None:
            actions = self.memory.observation()["state"]["execution"]["actions"]
            for intent in record["intents"]:
                action = actions.get(intent["action"])
                if intent["view"]["operation"] == "PR" and intent["observation"] is not None and action is not None and action["status"] == "OBSERVED":
                    # Ownership comes from the actual original operation, never
                    # from a text link. Later effect ports still bind HEAD/policy.
                    owned = Identity(self.personal.repository_id, record["pull"]["node_id"])
        if any(kind in ("ACTIVE_WORK", "UNVERIFIED") for _, kind in classify_pulls(original[0], observation.snapshot, owned=owned)):
            raise PersonalBlocked("ACTIVE_PR_RECONCILIATION_REQUIRED", "Resolve the actual conflicting/unverified linked PR before new Worker admission. Historical closed unmerged PRs remain evidence.")
        self.current_observation = observation
        if _reconcile:
            self.reconcile_contract(original[0])
        else:
            self.original_matches(original[0])
        self.current_observation = observation
        if not _planning:
            self.current_task_review = self.selected_readiness(observation.snapshot, original[0], admitted=True)
        if self.track is not None:
            if self.record() is None or self.record()["phase"] in ("SCOPE", "FEATURE", "FEATURE_TRANSITION"):
                self.track.native_base(self)
        elif not _planning:
            require(not plan["native_prerequisites"], "Native prerequisites need independent acceptance before this task can be READY")
        require(observation.facts["branch_rules"] == plan["branch_rules"],
                "Branch requirements changed; preserve this enrollment and obtain an operator disposition")
        if _continuation:
            self.factual()  # Read-only current admission, never an expired dispatch grant.
        else:
            self.live(_history_capture=_history_capture) if _history_capture is not None else self.live()
        return observation

    def original_matches(self, issue, *, allow_closed=False):
        from .discovery_schema import contract_changes
        if issue.state != "open" and not allow_closed:
            raise PersonalBlocked("CURRENT_TASK_CLOSED", "Stop new dispatch and settle/cancel the owning attempt; closure alone is not acceptance.")
        before = self.contract_issue()
        changes = contract_changes(before, issue, **self.personal.plan["contract_policy"])
        if set(changes) & {"identity", "number", "url"}:
            raise PersonalBlocked("CURRENT_TASK_IDENTITY_CONFLICT", "Reconcile the stable repository/Issue identity; do not treat an identity conflict as a requirements edit.")
        if changes:
            from .discovery_schema import contract_digest
            raise PersonalBlocked("WORK_CONTRACT_CHANGED", "Changed fields: " + ", ".join(changes) +
                ". Observed contract: " + contract_digest(issue, **self.personal.plan["contract_policy"]) +
                ". Reassess dependent judgments within the existing paths, roles and limits; amend delegation if insufficient.")
        return True

    def contract_issue(self):
        from .discovery_types import Issue
        row = self.record()
        if row is not None and row.get("contract") is not None:
            return typed(Issue, row["contract"])
        return getattr(self, "admission_issue", typed(Issue, self.personal.intent["original"]))

    def reconcile_contract(self, issue):
        """Change the current plan; never rewrite a Worker or reset accounting."""
        from .discovery_schema import contract_changes
        changes = contract_changes(self.contract_issue(), issue, **self.personal.plan["contract_policy"])
        if not changes:
            return
        require(not set(changes) & {"identity", "number", "url"}, "Current task identity conflicts with the original attempt")
        if "prerequisites" in changes:
            self.original_matches(issue)  # Return the existing contract-change boundary; do not follow a new edge.
        self.workers.fence()
        require(all(self.workers.settled(w) for w in self.workers.records()), "Account original stopped Workers before contract reassessment")
        execution = self.memory.observation()["state"]["execution"]
        require(self.actions_settled(execution["actions"]), "Settle original effects before contract reassessment")
        row = self.record()
        if row is None:
            self.admission_issue = issue
            return
        require(row["coordination"] is None, "Settle the original coordination reservation before reassessment")
        if row["schema_version"] != 3:
            raise PersonalBlocked("FRESH_ENROLLMENT_REQUIRED", "Preserve the historical run; use the current contract format.")
        used = self.workers.role_usage()["scope_reviewers"]
        if used >= self.personal.plan["window"]["scope_reviewers"]:
            raise PersonalBlocked("CONTRACT_JUDGMENT_BUDGET_EXHAUSTED", "Changed fields: " + ", ".join(changes) + ". Scope judgment allowance is consumed (1 used, 0 remaining). A concrete delegation amendment is required; preserve original results and cumulative costs. No replacement Worker was dispatched.")
        row.update(contract=data(issue), contract_at=self.clock(), original_review=None, candidate=None, code_review=None, phase="SCOPE")
        self.save(row)

    def accounting_material(self):
        return read_private(self.personal.root.state / "accounting-recovery" / "intent.json")["blueprint"]["material"]

    def context(self, purpose, *, _plan=None, _worker=None):
        plan, row = self.personal.plan if _plan is None else _plan, self.record()
        context = {"purpose": purpose, "repository_id": self.personal.repository_id,
            "original": data(getattr(self, "admission_issue", self.contract_issue())), "governance": self.personal.intent["governance"],
            "paths": plan["paths"], "feature_branch": plan["feature"]["branch"],
            "commit_message": plan["commit_message"], "commit_body": plan["commit_body"],
            "prescribed_checks": (self.personal.admission_plan["required_check_names"]
                if purpose == "original" and not self.episode else plan["required_check_names"]), "check_knowledge": plan["check_requirements"],
            "branch_rules": plan["branch_rules"], "scope_limit": "Only the complete original ticket; no added features, tests or infrastructure.",
            "supported_operations": "Read-only original review; then local feature preparation, edits, staging and commit. Manual merge; no push, PR, issue edits or reporting.",
            "evidence_limit": "Authenticated project CI uses native GitHub evidence, separately from Developer local validation. Any mandatory precommit evidence unsupported by the actual ports MUST block COMMIT. Never waive governance; missing/pending/403 native evidence is not PASS or absence.",
            "revision": self.revision()}
        if not github_ci_required(plan):
            context["evidence_limit"] = ("GitHub CI was not requested; NOT_REQUIRED is not PASS or absence. "
                "Developer local tests and independent reviews remain mandatory. Never waive binding governance "
                "or native merge restrictions; inspect relevant source and actual local failures.")
        from .personal_workers import PROMPT_VERSION
        from .discovery_schema import contract_digest
        version = _worker["context"]["prompt_version"] if _worker is not None else (8 if self.episode else PROMPT_VERSION)
        if purpose == "code" and _worker is not None and _worker["purpose"] == "product":
            version = 5 if version == 5 else 6 if version in (6, 7) else 8 if version == 9 else PROMPT_VERSION
        context.update(development_protocol=2, prompt_version=version)
        if version in (8, PROMPT_VERSION):
            context.update(contract_policy=plan["contract_policy"],
                work_version=contract_digest(typed(Issue, context["original"]), **plan["contract_policy"]))
        context["scope_limit"] = "Only original-ticket behavior and its scoped tests in admitted paths; no unrelated features, suites or infrastructure."
        context["local_validation"] = "Developer must run newly written tests and affected focused regressions locally; temporary workspace artifacts must be removed. Local PASS is not independent approval or CI."
        if purpose != "original":
            context["feedback"] = row["feedback"]
            context["project_gates"] = row["gates"]
            if self.track is not None:
                from .personal_track_preparation import review_material
                original = self.worker(row["original_review"])
                prerequisites = review_material(original["context"])["native_prerequisites"]
                if any(prerequisites[name] for name in ("issues", "pulls", "unresolved_targets", "completion_observations")):
                    context["prerequisites"] = {k: v for k, v in prerequisites.items() if k != "coverage"}
                    context["prerequisites"]["unavailable_observations"] = [
                        row for row in prerequisites["coverage"] if row["status"] != "COMPLETE"]
                if version in (8, PROMPT_VERSION):
                    if _worker is not None:
                        if "prerequisites" in _worker["context"]:
                            context["prerequisites"] = deepcopy(_worker["context"]["prerequisites"])
                        else:
                            context.pop("prerequisites", None)
                if version == 10:
                    from .personal_track_preparation import selected_admission
                    context["selected_admission"] = (deepcopy(_worker["context"]["selected_admission"])
                        if _worker is not None else selected_admission(self.track))
        if purpose == "develop":
            previous = row["developer"]
            finding = row["feedback"][-1] if row["feedback"] else None
            require(previous is None or finding is not None, "A correction requires a retained finding or failure")
            if previous is None and finding is not None:
                require(self.episode, "A finding without its source origin cannot authorize correction")
                from .personal_adoption import adopted
                previous = adopted(self, historical=True)["label"]
            context["development_attempt"] = {"kind": "INITIAL" if finding is None else "CORRECTION",
                "predecessor": previous, "finding": None if finding is None else digest(finding)}
            if _worker is not None and "evidence_resolution" in _worker["context"]:
                context["development_attempt"] = deepcopy(_worker["context"]["development_attempt"])
                context["evidence_resolution"] = deepcopy(_worker["context"]["evidence_resolution"])
        if purpose in ("candidate", "code"):
            context["developer"] = row["developer"]
            if row["developer"] is not None:
                context["developer_local_result"] = self.worker(row["developer"])["observation"]["result"]
            if self.episode:
                # Immutable authorship evidence only. A new-SHA CODE permit
                # must not ask the old-SHA author for current authorization.
                context["source_origin"] = self.source_origin(historical=True)
            root = self.personal.feature
            context["diff"] = git(root, "diff", "--no-ext-diff", "--no-textconv", "--binary",
                *( ("--cached",) if purpose == "candidate" else (self.personal.plan["checkout"]["head"], "HEAD")), limit=16384).decode("utf-8", "strict")
            context["index_digest"] = index_digest(root)
        if purpose == "original" and self.track is not None:
            from .personal_track_preparation import semantic_bundle
            observed_at = _worker['context']['track_preparation']['snapshot']['observed_at'] if _worker is not None else None
            context["track_preparation"] = semantic_bundle(self.track, _plan=plan, _scope_observed_at=observed_at)
        if purpose == "code" and _worker is not None and _worker["purpose"] == "code" and "code_replan" in _worker["context"]:
            context["code_replan"] = deepcopy(_worker["context"]["code_replan"])
        if self.episode:
            from .personal_recovery import candidate_diff
            context["accounting_episode"] = {"policy": "ACCOUNTING_EXPIRY_CONTINUATION", "episode": self.personal.descriptor["episode"],
                "historical_terminal": "PERMANENT_STOP_UNSAFE_OVERDUE_ACCOUNTING", "worker_timeliness": "UNKNOWN",
                "candidate_material": self.personal.descriptor["base"]["choices"]["paths"],
                "adoption_scope": self.accounting_material(),
                "source_acceptance": "UNACCEPTED; new staged-diff and committed-SHA review and actual project CI required"}
            if purpose == "original":
                context["accounting_episode"]["candidate_source"] = candidate_diff(self.personal.root)
        return context

    def worker_plan(self, worker):
        if self.episode:
            return self.personal.plan
        from .personal_continuation import historical
        return historical(self.personal, worker.get("grant_checkpoint"))

    def worker(self, request_id, *, _records=None):
        if _records is None:
            return self.workers.record(request_id)
        matches = [row for row in _records
                   if row["request"]["id"] == request_id]
        require(len(matches) == 1, "The genuine purpose-bound worker record is missing")
        return matches[0]

    def development_kind(self, worker):
        """The original prospective logical attempt, never inferred from PASS."""
        context = worker["context"]
        require(context.get("development_protocol") == 2 and worker["purpose"] == "develop",
                "Prospective Developer definition required")
        attempt = context["development_attempt"]
        fields(attempt, "kind predecessor finding")
        if attempt["kind"] == "INITIAL":
            require(attempt["predecessor"] is None and attempt["finding"] is None, "Initial implementation is not a correction")
            return ActionKind.CHECK
        if attempt["kind"] == "EVIDENCE_RESOLUTION":
            binding = context["evidence_resolution"]
            fields(binding, "request worker admission")
            prior = self.worker(attempt["predecessor"])
            require(prior["purpose"] == "develop" and prior["phase"] == "ACCOUNTED"
                and prior["request"]["id"] == binding["request"] != worker["request"]["id"]
                and digest(prior) == binding["worker"] and "selected_admission" not in prior["context"]
                and prior["context"]["development_attempt"]["kind"] == "INITIAL"
                and prior["observation"]["result"]["outcome"] == Outcome.UNKNOWN
                and context["feedback"] == [prior["observation"]["result"]]
                and attempt["finding"] == digest(prior["observation"]["result"])
                and digest(context["selected_admission"]) == binding["admission"],
                "Evidence resolution lost its original UNKNOWN/admission binding")
            self.workers.actual(prior, accounted=True)
            return ActionKind.CHECK  # New implementation, never fabricated FAIL/correction progress.
        require(attempt["kind"] == "CORRECTION" and context["feedback"]
                and attempt["finding"] == digest(context["feedback"][-1]), "Correction needs its concrete retained feedback")
        if type(attempt["predecessor"]) is str and attempt["predecessor"].startswith("adoption-"):
            require(self.episode, "Adoption correction requires the original accounting episode")
            from .personal_adoption import adopted
            require(adopted(self, historical=True)["label"] == attempt["predecessor"], "Original retained candidate identity changed")
        else:
            prior = self.worker(attempt["predecessor"])
            require(prior["phase"] == "ACCOUNTED" and prior["purpose"] == "develop"
                    and prior["request"]["id"] != worker["request"]["id"], "Correction predecessor is not accounted")
        finding = context["feedback"][-1]
        recorded = any(r["observation"] is not None and r["phase"] == "ACCOUNTED"
            and r["purpose"] in ("develop", "candidate", "code", "product")
            and r["observation"]["result"] == finding
            and (finding["outcome"] == Outcome.FAIL or finding["outcome"] == Outcome.PASS
                and r["purpose"] != "develop" and finding["approved"] is not True)
            for r in self.workers.records())
        product = getattr(self, "product", None)
        product_record = product.record() if product is not None else None
        recorded = recorded or any(g == finding and g["status"] == "FAIL"
            for g in self.record()["gates"] + (product_record["gates"] if product_record else []))
        require(recorded, "Correction feedback has no actual retained failed evaluation")
        return ActionKind.CORRECTION

    @staticmethod
    def development_stage(worker, stage):
        return "personal-development/2:" + worker["request"]["id"] + ":" + stage

    def worker_action(self, worker, action):
        if worker["context"].get("development_protocol") != 2:
            return action
        if worker["purpose"] == "develop":
            require(worker["context"] == self.context("develop", _plan=self.worker_plan(worker), _worker=worker), "Original prospective development scope changed")
            return replace(action, kind=self.development_kind(worker), exit_criteria=self.development_stage(worker, "DEVELOP"))
        if worker["purpose"] == "code" and worker["context"]["developer"] is not None:
            current = self.record()
            require(current["phase"] == "CODE" and current["developer"] == worker["context"]["developer"]
                    and worker["context"] == self.context("code", _plan=self.worker_plan(worker), _worker=worker) and worker["request"]["revision"] == current["revision"],
                    "Exact current logical Developer and committed review context required")
            developer = self.worker(worker["context"]["developer"])
            return replace(action, kind=self.development_kind(developer), exit_criteria=self.development_stage(developer, "CODE"))
        return action

    def worker_retired(self, worker):
        """Project a settled no-result fact through its existing operation owners."""
        require(self.workers.settled(worker) and worker["phase"] == "RETIRED",
                "Original canonical nonexecution settlement required")
        row = self.record()
        if worker["purpose"] == "candidate" and row["coordination"] is not None:
            coordination = row["coordination"]
            origin = self.source_origin(historical=True)
            stage = row["actions"].get("stage:" + origin["label"])
            require(row["phase"] == "CANDIDATE" and row["developer"] == worker["context"]["developer"]
                    and coordination["label"] == "commit:" + origin["label"]
                    and worker["context"].get("source_origin", origin) == origin
                    and (row["developer"] is None or worker["context"]["developer_local_result"]
                        == self.worker(row["developer"])["observation"]["result"])
                    and origin["source"] == worker["source"] == source_seal(self.personal.feature)
                    and worker["admin"] == admin_seal(self.personal.feature)
                    and worker["request"]["revision"] == row["revision"] == self.revision()
                    and stage is not None and stage["operation"] == Operation.STAGE and stage["status"] == "OBSERVED"
                    and stage["revision"] == worker["request"]["revision"]
                    and "commit:" + origin["label"] not in row["actions"]
                    and row["candidate"] is None
                    and all(self.local_settled(a) for a in row["actions"].values()),
                    "Original Candidate coordination/effects differ")
            self.conclude(typed(Permit, coordination["permit"]), self.workers._retirement_reference(worker),
                Outcome.UNKNOWN, next_phase="INTERRUPTED", _interrupted=True)
        if (self.personal.state / "product.json").exists():
            from .personal_product import PersonalProduct
            PersonalProduct.retire_worker(self, worker)

    def worker_accounted(self, worker):
        """Save the actual result pointer before a terminal M2 decision returns."""
        if worker["context"].get("development_protocol") != 2 or worker["purpose"] not in ("develop", "code"):
            return
        row = self.record()
        if row["phase"] != ("DEVELOP" if worker["purpose"] == "develop" else "CODE"):
            return  # A retained read must never rewind a later phase.
        before = deepcopy(row)
        actual = self.workers.actual(worker)  # Original fact, never future Guard ALLOW.
        observed = self.memory.observation()
        require(observed["health"] == "SYNCED" and observed["local_owner"]
                and worker["request"]["generation"] == row["generation"] == observed["state"]["generation"]
                and worker == self.worker(worker["request"]["id"]), "Original result/owner differs")
        root = Path(worker["request"]["workspace"])
        require(worker["context"]["original"] == data(self.contract_issue())
                and worker["request"]["revision"] == row["revision"] == value(root, "rev-parse", "HEAD")
                and source_seal(root) == worker["result_source"] and admin_seal(root) == worker["result_admin"]
                and worker["observation"]["stopped"] is True
                and worker["observation"]["request_digest"] == digest(worker["request"]),
                "Original accounted contract/source/stop witness differs")
        current_state, task, item = self.guard._snapshot(self.task_id, worker["requirement"])
        require(worker["guard_context"] == self.guard._context(current_state, task), "Original result Guard context differs")
        require(task["source_revision"] == worker["request"]["revision"], "Accounted result belongs to another source")
        assignment = task["assignments"].get(worker["assignment"]["assignment_id"])
        require(worker["phase"] == "ACCOUNTED" and assignment is not None and assignment["status"] == "accepted"
                and assignment["result"] == self.workers.result(worker) and item["last"] is not None
                and item["last"]["context"] == worker["guard_context"]
                and item["active"] is None
                and item["last"]["action"]["hypothesis"] == "worker:" + worker["request"]["id"]
                and (item["last"]["observation"]["evidence"] == [actual.receipt] if "attempt" not in worker else
                    item["last"].get("settlement", {}).get("facts", {}).get("result") == actual.receipt
                    and actual.receipt in item["last"]["observation"]["evidence"])
                and item["last"]["observation"]["elapsed_seconds"] == actual.elapsed_seconds
                and item["last"]["observation"]["samples"] == actual.samples
                and item["last"]["observation"]["payload_bytes"] == actual.payload_bytes,
                "Exact accounted logical result is missing")
        result = worker["observation"]["result"]
        measured_outcome = Outcome.FAIL if "attempt" not in worker and worker["purpose"] == "code" and result["outcome"] == Outcome.PASS and not (result["approved"] is True and result["criteria"] == ["code"]) else result["outcome"]
        require(item["last"]["observation"]["outcome"] == measured_outcome, "Original result accounting outcome differs")
        if worker["purpose"] == "code":
            require(worker["context"]["developer"] == row["developer"], "Another Developer owns this Code result")
            developer = self.worker(row["developer"])
            require(item["last"]["action"]["kind"] == self.development_kind(developer)
                    and item["last"]["action"]["exit_criteria"] == self.development_stage(developer, "CODE"),
                    "Code accounting belongs to another original logical attempt")
        if (worker["purpose"] == "code" and result["outcome"] == Outcome.PASS and result["approved"] is True
                and result["criteria"] != ["code"]):
            raise PersonalBlocked("INDEPENDENT_REVIEW_PURPOSE_MISMATCH", "The stopped Reviewer approved another purpose.",
                subreason="REVIEW_PURPOSE_MISMATCH")
        if worker["purpose"] == "develop":
            require(item["last"]["action"]["kind"] == self.development_kind(worker)
                    and item["last"]["action"]["exit_criteria"] == self.development_stage(worker, "DEVELOP"),
                    "Accounted result belongs to another prospective logical attempt")
            predecessor = worker["context"]["development_attempt"]["predecessor"]
            if self.episode and type(predecessor) is str and predecessor.startswith("adoption-"):
                predecessor = None  # Exact retained adoption was checked above, never a fabricated Developer.
            require(row["developer"] in (predecessor, worker["request"]["id"]),
                    "Another Developer already owns this transition")
            row.update(developer=worker["request"]["id"], phase="STAGE" if result["outcome"] == Outcome.PASS else "DEVELOP")
        elif result["outcome"] == Outcome.PASS and result["approved"] is True:
            row.update(code_review=worker["request"]["id"], phase="CHECKS")
        else:
            row.update(code_review=None, phase="DEVELOP")
        if row["phase"] == "DEVELOP" and (not row["feedback"] or row["feedback"][-1] != result):
            row["feedback"].append(result)
        if row != before:
            # Like Product finalization: this records an already accepted fact,
            # including after grant expiry. It grants no next action and never
            # invokes live()/Guard admission or rewrites canonical accounting.
            from .personal_read_frame import forbid_writes
            forbid_writes()
            require(self.record() == before, "Result projection predecessor changed")
            self.memory._view_boundary(observed)
            atomic(self.path, encode(row, LIMIT))
            self.memory._view_boundary(observed)

    def qualify_development_stage(self, state, task, identifier, permit, measured, *, factual=False):
        """Read-only, lock-held qualification of two fixed intermediate stages.

        No review verdict is fabricated here. CODE and failed stages always
        use ordinary M2 accounting; this only settles observed local progress
        on the way to the independent exact-SHA evaluation.
        """
        row = self.record()
        from .guard_schema import requirement_id
        spec = self.specification("develop")
        item = self.guard._get(state, task, identifier)
        active = self.guard._active(state, task, item, permit.token)
        coordination = row['coordination']
        if (factual and self.recoverable() and coordination is not None
                and coordination['label'].startswith('checks:')):
            observed = self.factual()
            require(observed['state'] == state and observed['tasks'][task['key']] == task
                and row['phase'] == 'CHECKS_TRANSITION' and row['gates']
                and coordination['requirement'] == identifier and coordination['action'] == active['action']
                and active['action']['hypothesis'] == 'personal:' + coordination['label']
                and coordination['permit'] == data(permit) and coordination['context'] == active['context']
                and coordination['observation'] == data(measured)
                and measured.evidence == ('personal:checks:' + digest(row['gates'][-1]),)
                and measured.progress is None and measured.finding is None and measured.risk is None
                and measured.unresolved == tuple(item['unresolved'])
                and row['observations'] == coordination['observation_before'] + 1,
                'Original local check disposition or charge differs')
            from .network_http import native_read_contexts
            require(not native_read_contexts(self.memory.control), 'Original local check native stop remains unknown')
            return True
        require(not factual, 'Only the original local check disposition can settle factually here')
        require(row["schema_version"] == 3 and row["generation"] == state["generation"]
                and task["key"] == key(self.task_id) and identifier == requirement_id(spec.contract, spec.gate)
                and item["mode"] == "normal" and active["bounded"] is False,
                "Only the current normal prospective personal attempt can close an internal stage")
        hypothesis = active["action"]["hypothesis"]
        stage = "DEVELOP" if hypothesis.startswith("worker:") else "COMMIT"
        identifier = hypothesis.removeprefix("worker:") if stage == "DEVELOP" else hypothesis.removeprefix("personal:commit:")
        developer = self.worker(identifier)
        require(active["action"]["exit_criteria"] == self.development_stage(developer, stage)
                and active["action"]["kind"] == self.development_kind(developer)
                and developer["request"]["generation"] == state["generation"]
                and developer["request"]["revision"] == task["source_revision"], "Logical stage/source identity differs")
        actual = self.workers.actual(developer)
        assignment = task["assignments"].get(developer["assignment"]["assignment_id"])
        require(assignment is not None and assignment["status"] == "accepted"
                and assignment["result"] == self.workers.result(developer)
                and actual.result.outcome == Outcome.PASS and actual.result.approved is False,
                "Internal stage requires the actual stopped, accepted, unapproved Developer result")
        if stage == "DEVELOP":
            root = self.personal.feature
            predecessor = developer["context"]["development_attempt"]["predecessor"]
            if self.episode and type(predecessor) is str and predecessor.startswith("adoption-"):
                predecessor = None
            require(row["phase"] == "DEVELOP" and row["developer"] == predecessor
                    and row["revision"] == task["source_revision"]
                    and row["feedback"] == developer["context"]["feedback"] and row["gates"] == developer["context"]["project_gates"]
                    and developer["phase"] == "STOPPED" and developer["permit"]["token"] == permit.token
                    and measured.evidence == (actual.receipt,)
                    and value(root, "rev-parse", "HEAD") == task["source_revision"]
                    and source_seal(root) == developer["result_source"] and admin_seal(root) == developer["result_admin"],
                    "Developer completion/source receipt differs")
        else:
            coordination = row["coordination"]
            commit = self.local_action('commit:' + identifier)[1] if self.recoverable() else row['actions'].get('commit:' + identifier)
            candidate = self.worker(row["candidate"])
            self.workers.actual(candidate, approval=True, accounted=True)
            require(row["phase"] == "SOURCE_TRANSITION" and coordination is not None
                    and coordination["label"] == "commit:" + identifier and coordination["permit"]["token"] == permit.token
                    and coordination["action"] == active["action"] and coordination["context"] == active["context"]
                    and row["developer"] == identifier and developer["phase"] == "ACCOUNTED"
                    and candidate["purpose"] == "candidate" and candidate["context"]["developer"] == identifier
                    and candidate["request"]["revision"] == task["source_revision"]
                    and commit is not None and commit["operation"] == Operation.COMMIT and commit["status"] == "OBSERVED"
                    and commit["payload"]["index_digest"] == candidate["context"]["index_digest"]
                    and commit["source_ref"] == commit["target"] == "refs/heads/" + self.personal.plan["feature"]["branch"]
                    and commit["revision"] == task["source_revision"] and commit["observation"]["status"] == "PRESENT"
                    and commit["observation"]["revision"] == row["revision"] == value(self.personal.feature, "rev-parse", "HEAD")
                    and measured.evidence == ("personal:commit:" + row["revision"],), "Original reviewed Git commit is not observed")
        if self.episode:
            self.episode_fence()
        return True

    def original_approval(self):
        row = self.record()
        require(row is not None and row["original_review"] is not None, "Independent original-scope/policy admission is required")
        review = self.worker(row["original_review"])
        require(review["purpose"] == "original" and review["context"] == {**self.context("original", _plan=self.worker_plan(review), _worker=review), "revision": self.personal.admission_plan["checkout"]["head"]},
                "Original scope/policy approval context differs")
        self.workers.actual(review, approval=True, accounted=True)
        return review

    def rules(self):
        return self.plan_rules(self.personal.plan)

    @staticmethod
    def plan_rules(p):
        # Exact task choices, NOT invented repository-wide conventions.
        return Rules(permissions=tuple(Permission(Operation(op), Effect.ALLOW) for op in p["operations"]),
            branch_template=(p["feature"]["branch"].rpartition("/")[0] + "/" if "/" in p["feature"]["branch"] else "") + "{slug}",
            subject_template="{summary}",
            body_template=p["commit_body"].replace("{", "{{").replace("}", "}}"), subject_limit=256,
            checks=tuple(p["required_check_names"]) if github_ci_required(p) else (), reviews=1)

    @staticmethod
    def plan_claims(plan, snapshot, rules):
        start, end = plan["window"]["issued_at"], plan["window"]["expires_at"]
        return (SourceClaim(SourceKind.OPERATOR, "personal:exact-local-choices", digest(plan), rules, start, end),
            *(SourceClaim(d.kind, d.reference, d.digest, rules, start, end) for d in snapshot.documents))

    def source_subject(self, claim, *, typed_snapshot):
        return PolicyProvider(None).source_subject(claim, typed(RepositorySnapshot, typed_snapshot))

    def provider(self, root, permit, request, *, _entry=None):
        """Build one local plan from its actual, closed entry observation."""
        # A selection seed only: inspect() discovers and validates actual config.
        cfg = Config(root, self.personal.plan["checkout"]["remote"], self.personal.repository_id)
        if _entry is not None:
            actual, checkout = _entry
            require(type(actual) is Config and actual.root == root and actual.remote == cfg.remote,
                    "Policy entry configuration differs from the selected repository")
            cfg = replace(actual, identity=self.personal.repository_id)
        documents = self.personal.intent["governance"]
        require(len(documents) <= 15, "The supported bounded personal policy inventory is exceeded")
        adapter = LocalPolicyAdapter(cfg, governance=tuple(d["path"] for d in documents), fingerprint_worktree=True,
                                     _governance_digest=self.personal.plan["governance_digest"])
        provider = PolicyProvider(adapter, authority=self.authority, safety=ReservedSafety(self.guard, permit), clock=self.clock)
        snapshot = adapter.inspect() if _entry is None else adapter.inspect_entry(cfg, checkout)
        claims = self.plan_claims(self.personal.plan, snapshot, self.rules())
        def build(observed, verify=None):
            if observed["health"] != "SYNCED":
                raise Conflict("Guard needs a synchronized canonical checkpoint; inspect recovery")
            memory_task = self.memory._task(observed["tasks"], self.task_id)
            requirement = permit.decision.baseline.requirement_id
            item = self.guard._get(observed["state"], memory_task, requirement)
            task = Task(self.personal.repository_id, self.task_id, self.personal.plan["feature"]["branch"].split("/")[-1], memory_task["source_revision"],
                snapshot.source_ref, requirement, observed["state"]["generation"],
                observed["state"]["progress_guard"]["task_epochs"][key(self.task_id)], memory_task["iteration"],
                tuple(item["authors"]) or ("personal:coordinator",))
            return provider.plan(task, request, _snapshot=snapshot, _verify=verify)


        if (type(self.authority) is PersonalAuthority
                and (self.memory._owning_view() or {}).get("lease") is not None
                and self.workers._scope() is not None):
            return provider, self.authority._sources(provider, snapshot, build=build, claims=tuple(claims))
        provider.sources = tuple(self.authority.source(provider, claim, snapshot) for claim in claims)
        return provider, build(self.memory.observation())
    def validate_operation(self, plan):
        return self._validate_operation(plan, self.live())

    def _validate_operation(self, plan, observed):
        self.original_approval()
        current = self.memory.observation(_observed=observed)
        p = self.personal.plan
        require(plan.policy_effect == Effect.ALLOW and plan.task.repository_id == self.personal.repository_id
                and plan.task.task_id == self.task_id and plan.task.generation == current["state"]["generation"]
                and plan.request.operation in p["operations"], "Personal operation is not delegated")
        op, payload = plan.request.operation, plan.payload
        root = Path(p["checkout"]["path"]) if op == Operation.BRANCH else self.personal.feature
        require(value(root, "rev-parse", "HEAD") == plan.task.revision and author(root) == tuple(p["author"]),
                "Operation source or Git author differs")
        if op == Operation.BRANCH:
            require(p["feature"]["prepare"] and plan.target_ref == "refs/heads/" + p["feature"]["branch"]
                    and payload.start_revision == p["checkout"]["head"], "Feature operation differs from the exact approval")
        else:
            require(plan.task.source_ref == "refs/heads/" + p["feature"]["branch"], "Personal operation targets another branch")
        if op in (Operation.EDIT, Operation.STAGE, Operation.INSPECT):
            require(all(any(path == allowed or path.startswith(allowed + "/") for allowed in p["paths"]) for path in plan.request.paths),
                    "Operation exceeds the original admitted paths")
        if op == Operation.COMMIT:
            require(payload.subject == p["commit_message"] and payload.body == p["commit_body"], "Commit message differs from the approved local choice")
            candidate = self.worker(self.record()["candidate"])
            require(candidate["purpose"] == "candidate" and candidate["context"] == self.context("candidate", _plan=self.worker_plan(candidate), _worker=candidate), "Staged scope review is stale")
            self.workers.actual(candidate, approval=True, accounted=True)

    def observe_work_contract(self, worker):
        from .runtime_limits import operation_scope, settings_for
        from .discovery_schema import contract_digest
        p = self.personal.plan
        seconds = (self.guard._task_remaining(self.memory.observation()["tasks"][key(self.task_id)], require_active=True) / 1000
            if "attempt" in worker else min(p["window"]["expires_at"], worker["request"]["deadline"]) - self.clock())
        with operation_scope(settings_for(self.transport), name="personal.worker_admission",
                seconds=seconds):
            observation = self.fresh()
        selected = next(i for i in observation.snapshot.issues if i.identity.issue_id == p["issue_id"])
        require(contract_digest(typed(Issue, worker["context"]["original"]), **p["contract_policy"]) == contract_digest(selected, **p["contract_policy"]),
                "Exact Worker contract witness is stale; do not retarget this assignment")

    def authorize_worker(self, row):
        # A new dispatch observes the selected operand once. Stopped-result
        # accounting never calls this current-contract gate.
        self.observe_work_contract(row)
        if "code_replan" in row["context"]:
            context = dict(row["context"])
            replan = context.pop("code_replan")
            require(row["purpose"] == "code" and replan == self.code_replan(replan["request"], context=context),
                    "Exact retired Code predecessor changed before dispatch")
        if "evidence_resolution" in row["context"]:
            binding = row["context"]["evidence_resolution"]
            require(row["purpose"] == "develop" and binding == self.development_resolution(binding["request"]),
                    "Exact UNKNOWN/admission changed before dispatch")
        entry = None
        if (row["purpose"] != "original" and
                getattr(self.runtime.observe, "__func__", None) is CodexExecRuntime.observe):
            # The exact native observer only reads receipts/process identity.
            # fence still authenticates stops; it cannot mutate these operands.
            entry = self._local_entry(self.personal.feature)
        else:
            self.local()
        self.workers.fence()
        request = row["request"]
        if "attempt" in row and row["purpose"] in ("code", "product"):
            require(not value(Path(request["workspace"]), "status", "--porcelain", "--untracked-files=all"),
                    "Exact committed review requires its clean source; preserve current user edits")
        if self.track is not None:
            require(not self.track.completion_path(typed(Identity, self.track.link["identity"])).exists(),
                    "An accepted original cannot restart development")
        require(("attempt" in row or self.clock() < request["deadline"]) and request["revision"] == self.revision(), "Worker source/deadline differs")
        if row["purpose"] == "original":
            require(Path(request["workspace"]) == Path(self.personal.plan["checkout"]["path"]), "Original review workspace differs")
            return  # Explicitly approved read-only inspection, before interpretation.
        if row["purpose"] == "develop":
            prior = self.record()["developer"]
            predecessor = row.get("attempt", {}).get("predecessor")
            if predecessor is not None:
                previous = self.worker(predecessor)
                require(self.workers.settled(previous) and source_seal(self.personal.feature) == previous["result_source"]
                        and admin_seal(self.personal.feature) == previous["result_admin"], "Retained partial Developer output changed")
            elif prior is None:
                if self.episode and (self.personal.state / "adoption.json").exists():
                    require(source_seal(self.personal.feature) == self.source_origin()["source"], "Adopted candidate source changed")
                else:
                    require(not value(self.personal.feature, "status", "--porcelain", "--untracked-files=all"),
                            "First Developer needs the approved pristine feature checkout")
            else:
                require(source_seal(self.personal.feature) == self.worker(prior)["result_source"],
                        "Source changed outside the retained previous Developer result")
        operation = Request(Operation.EDIT if row["purpose"] == "develop" else Operation.INSPECT,
                            summary=request["id"], paths=tuple(self.personal.plan["paths"]))
        provider, plan = (self.provider(self.personal.feature, typed(Permit, row["permit"]), operation) if entry is None else
            self.provider(self.personal.feature, typed(Permit, row["permit"]), operation, _entry=entry))
        require(provider.decide(plan, self.authority.authorize(plan)).effect == Effect.ALLOW, "M3 refused the exact worker operation")

    def effect(self, name, root, permit, request):
        row = self.record()
        prospective = self.recoverable_local() and name.startswith(('stage:', 'commit:'))
        action_key, existing = self.local_action(name) if prospective else (name, row['actions'].get(name))
        if prospective and existing is not None and existing.get('local_attempt') != permit.token:
            require(existing.get('settlement') is not None and self.guard.retryable(existing['settlement']['facts']),
                'Original local predecessor is not positively settled')
            existing = None
            action_key = name + ':' + permit.token
        expected = Path(self.personal.plan["checkout"]["path"]) if request.operation == Operation.BRANCH else self.personal.feature
        require(root == expected, "Local effect must use the exact admitted checkout root")
        if prospective and existing is not None:
            self.reconcile_local()  # Facts only; never resubmit a consumed Git effect.
            original = self.local_action(name, attempt=permit.token)[1]
            if original['observation']['status'] == 'PRESENT':return typed(ExternalObservation, original['observation'])
            return self.effect(name, root, self.reserve(name), request)
        entry = self._local_entry(root) if existing is None else None
        if existing is not None:
            self.local()
        if entry is not None:
            cfg = replace(entry[0], identity=self.personal.repository_id)
        elif (existing is None and not self.episode
                and (self.memory._owning_view() or {}).get("lease") is not None
                and getattr(self.provider, "__func__", None) is PersonalCoordinator.provider):
            # Read-only pinning precedes the first real adapter discovery; no
            # proof or effect is possible before that mandatory observation.
            cfg = Config(root, self.personal.plan["checkout"]["remote"], self.personal.repository_id)
        else:
            cfg = Config.discover(root, remote=self.personal.plan["checkout"]["remote"], repository_id=self.personal.repository_id)
        local_execution = None
        port = None if prospective else GitExecutionPort(cfg, bound_git_directory=Path(administration(root)['directory']['path']))
        if existing is not None:
            observation = port.observe(existing)
            require(observation.status in ("PRESENT", "ABSENT"), "Git effect is uncertain; never blindly retry")
            if observation.status == "PRESENT":
                existing.update(status="OBSERVED", observation=data(observation))
                self.save(row)
                return observation
        provider, plan = (self.provider(root, permit, request) if entry is None else
                          self.provider(root, permit, request, _entry=entry))
        if not prospective:
            authorization = self.authority.authorize(plan)
            require(provider._decide(plan, replace(plan, safety=provider._safety(plan.task)), authorization).effect == Effect.ALLOW,
                    "M3 refused the exact local Git effect")
        else:
            require(plan.policy_effect == Effect.ALLOW, "M3 refused local Git preparation")
            # Pin the original material under PREPARATION. The existing LOCAL
            # watchdog begins only at final effect admission, not discovery.
            port = GitExecutionPort(cfg,bound_git_directory=Path(self.record()['feature_administration']['directory']['path']),
                expected_administration=self.record()['feature_administration'],expected_author=self.personal.plan['author'])
            local_execution = self.local_execution(permit)
            port.execution = local_execution
        action = {"operation": request.operation, "revision": plan.task.revision, "source_ref": plan.task.source_ref,
            "target": plan.target_ref, "expected_target": plan.expected_target, "payload": data(plan.payload),
            "status": "PREPARED", "observation": None}
        require(existing is None or all(existing[k] == action[k] for k in ("operation", "revision", "source_ref", "target", "expected_target", "payload")),
                "Reserved local effect operands changed")
        if local_execution is not None:
            action['local_attempt'] = permit.token
            action['logical_label'] = name
            coordination = self.record()['coordination']
            action['local_predecessor'] = coordination.get('predecessor')
            action['native'] = dict(clock=coordination['dispatch_clock'], samples=coordination['action']['samples'],
                payload_bytes=coordination['action']['payload_bytes'], logical_step=digest({
                    'task': self.task_id, 'label': name, 'context': coordination['context']}))
        row = self.record()
        row["actions"][action_key] = action
        self.save(row)
        if prospective:
            # Clock attachment is a known canonical transition, not a change to
            # the prepared operands. Refresh its safety binding; submit still
            # revalidates the full current M3 plan before any native launch.
            plan = replace(plan,safety=provider._safety(plan.task))
            authorization = self.authority.authorize(plan)
        self.live()
        try:
            observation = port.submit(action, provider, plan, authorization)
        except OSError:
            observation = port.observe(action)
        require(observation.status == "PRESENT", "Local Git effect is not confirmed; retain its intent")
        action.update(status="OBSERVED", observation=data(observation))
        self.save(row)
        return observation

    def local_action(self, label, *, attempt=None):
        rows = [(k,a) for k,a in self.record()['actions'].items()
            if k == label or a.get('logical_label') == label]
        if not rows:return label, None
        if attempt is not None:
            matches = [(k,a) for k,a in rows if a.get('local_attempt') == attempt]
            require(len(matches) == 1, 'Original physical local attempt is missing or ambiguous')
            return matches[0]
        parents = [a.get('local_predecessor') for _,a in rows if a.get('local_predecessor') is not None]
        require(len(parents) == len(set(parents)), 'Local attempts cannot branch')
        leaves = [(k,a) for k,a in rows if a.get('local_attempt') not in parents]
        require(len(leaves) == 1, 'Original local attempt has no unique leaf')
        return leaves[0]

    def local_observer_input(self, action):
        import sys
        packet = dict(root=str(self.personal.feature), remote=self.personal.plan['checkout']['remote'],
            repository=self.personal.repository_id, author=self.personal.plan['author'],
            administrations=[dict(root=self.personal.plan['checkout']['path'], expected=self.personal.plan['administration']),
                dict(root=str(self.personal.feature), expected=self.record()['feature_administration'])],
            action={k:action[k] for k in ('operation', 'revision', 'source_ref', 'target', 'expected_target', 'payload')})
        return ((sys.executable, '-I', '-B', str(Path(__file__).with_name('execution_local_observer.py'))), encode(packet, 65536))

    def observe_local_action(self, action, readback):
        import os
        argv, packet = self.local_observer_input(action)
        environment = {name:os.environ[name] for name in ('PATH', 'LANG', 'LC_ALL', 'TMPDIR', 'HOME', 'TZ') if name in os.environ}
        output = readback.run(argv, environment, packet, 8192)
        return local_observer_result(output)

    def retained_local_observation(self, action):
        from .execution_ports import retained_local_readback
        argv,packet=self.local_observer_input(action)
        return retained_local_readback(self.personal.state/'local-actions'/action['local_attempt']/'readbacks',
            action.get('readbacks',[]),argv,packet)

    def checks(self):
        return tuple(typed(RequiredCheck, row) for row in self.personal.plan["checks"])

    def validation_subject(self, permit):
        """Fresh relevant native scope/policy; no unrelated project inventory."""
        from .enrollment import canonical
        from .personal_github import owned_repository
        from .personal_publication import read_originals
        from .personal_rules import enrollment_rules
        from .runtime_limits import operation_scope, settings_for
        self.local()
        p = self.personal.plan
        state, task, item = self.guard._snapshot(self.task_id, permit.decision.baseline.requirement_id)
        active = self.guard._active(state, task, item, permit.token)
        remaining = (min(self.guard._attempt_remaining(active.get('dispatch_clock') or active['preparation_clock']),
            self.guard._task_remaining(task, require_active=True)) / 1000 if 'lineage' in active else
            min(p["window"]["expires_at"], active["deadline"]) - self.clock())
        require(item["mode"] in ("normal", "running") and active["started"] <= self.clock() and remaining > 0,
                "Original native validation permit expired or stopped")
        with operation_scope(settings_for(self.transport), name="personal.validation_admission", seconds=remaining) as budget:
            owner = owned_repository(self.transport, p["repository"]["name"], self.personal.repository_id)
            require(owner == p["owner"] and canonical(self.transport, p["repository"]["name"], self.personal.repository_id) == p["repository"],
                    "Current validation repository, permissions or default branch changed")
            numbers = [p["issue"]]
            issues, snapshots = [], []
            read_originals(self.transport, self.personal.repository_id, p["repository"]["name"], tuple("/repos/" + p["repository"]["name"] + "/issues/" + str(n) for n in numbers),
                clock=self.clock, request_limit=budget.maximum_calls, _issues=issues, _snapshots=snapshots, contract_policy=p["contract_policy"],
                required_fields=(("milestone",) if self.track and self.track.selection.milestone is not None else ()) +
                    (("labels",) if self.track and self.track.selection.labels else ()))
            selected = [i for i in issues if i.identity.issue_id == p["issue_id"]]
            require(len(selected) == 1 and self.original_matches(selected[0]), "Original scope or native dependencies changed")
            self.selected_readiness(snapshots[0], selected[0], admitted=True)
            if self.track is None:
                require(not p["native_prerequisites"], "Native prerequisites need actual accepted completion")
            require([enrollment_rules(self.transport, p["repository"], owner, item["ref"].removeprefix("refs/heads/"))
                for item in p["branch_rules"]] == p["branch_rules"], "Original branch requirements changed")
        self.live()

    def observe_checks(self, permit):
        p, row = self.personal.plan, self.record()
        if not github_ci_required(p):
            return not_requested(p, self.revision())
        if not p["required_check_names"]:
            return {"status": "VERIFIED_ABSENT" if p["check_requirements"] == "VERIFIED_ABSENT" else "UNKNOWN", "qualified": False}
        if p["unresolved_check_names"] or self.ci_transport is None:
            return {"status": "UNKNOWN", "qualified": False, "missing": p["required_check_names"]}
        self.validation_subject(permit)  # Before charging or querying actual project CI.
        # Episode usage is canonical M1 state. Charge before creating the
        # exact M3 plan: a later checkpoint would invalidate its authorization.
        # Legacy personal mode keeps the same no-op charge behavior.
        self.charge_local_check(permit)
        provider, plan = self.provider(self.personal.feature, permit, Request(Operation.VALIDATE))
        authorization = self.authority.authorize(plan)
        policy = self.authority.check_policy(plan, EvidencePolicy(plan.policy_digest, self.checks(),
            p["window"]["issued_at"], p["window"]["expires_at"]))
        source = GitHubEvidenceSource(p["repository"]["name"], self.personal.repository_id, self.personal.repository_id,
            self.checks(), self.ci_transport, attest=self.authority.native_observation, clock=self.clock)
        validation = ProjectValidation(provider, plan.task, policy, source, directory=self.personal.state / "checks",
            protected_roots=(self.personal.feature,), maximum_observations=p["window"]["maximum_check_observations"], clock=self.clock,
            retain_requests=True)
        _, task, reserved = self.guard._snapshot(self.task_id, permit.decision.baseline.requirement_id)
        active = reserved['active']
        remaining = (min(self.guard._attempt_remaining(active.get('dispatch_clock') or active['preparation_clock']),
            self.guard._task_remaining(task, require_active=True)) / 1000 if 'lineage' in active else
            min(self.seconds_left(), active['deadline'] - self.clock()))
        require(remaining > 0, "Check observation exhausted its M2 deadline")
        gate = validation.observe(Phase.BEFORE_PR, authorization=authorization, budget_ms=min(5000, int(remaining * 1000)))
        return {"status": gate.status, "qualified": gate.qualified, "gate": data(gate)}

    def charge_local_check(self, permit):
        row = self.record()
        reservation = row['coordination']
        require(reservation is not None and reservation['permit']['token'] == permit.token,
                'Original local check admission differs')
        if 'observation_before' not in reservation:
            if reservation['check_state'] == 'SUBMITTED':
                # Old local submissions charged before #21 admitted its read,
                # but did not retain the before witness. Recover it only from
                # that actual receipt and the original permit-bound plan.
                from .policy_types import Plan
                from .project_validation import policy_subject
                from .project_validation_types import EvidenceRequest, Phase
                found = False
                for path in self.authority.directory.glob('*.json'):
                    proof = read_private(path)
                    if proof.get('kind') != 'check-policy':continue
                    require(digest(proof) == path.stem, 'Original check policy proof hash differs')
                    plan = typed(Plan, proof['payload']['plan'])
                    policy = typed(EvidencePolicy, proof['payload']['policy'])
                    before_state, before_tasks = self.memory._read_ref(plan.safety.memory_head)
                    original = before_state['progress_guard']['requirements'].get(reservation['requirement'])
                    active = (original or {}).get('active')
                    if active is None or active['id'] != permit.token:continue
                    require(active['action'] == reservation['action'] and active['context'] == reservation['context']
                        and plan.task.revision == row['revision'] and plan.task.task_id == self.task_id
                        and plan.task.requirement_id == reservation['requirement']
                        and data(plan.safety.guard.baseline) == data(permit.decision.baseline),
                        'Original check plan/permit differs')
                    subject = digest({'m3':plan.policy_digest, 'project':policy_subject(plan,policy)})
                    expected = data(EvidenceRequest(plan.task.repository_id,plan.task.source_ref,plan.task.revision,
                        subject,Phase.BEFORE_PR,plan.task.task_id,plan.task.generation,plan.task.task_epoch,plan.task.iteration))
                    for receipt_path in (self.personal.state / 'checks').glob('*.json'):
                        receipt = read_private(receipt_path);ProjectValidation._validate_state(receipt)
                        request = receipt.get('original_request', {})
                        if request.get('policy_digest') != subject:continue
                        require(receipt_path.stem == receipt['request'] and request == expected
                            and receipt['observations'] == 1 and row['observations'] > 0,
                            'Original consumed check receipt differs')
                        found = True
                require(found, 'Original local check charge is unknown; retain the consumed submission and reconcile its #21 receipt')
                reservation['observation_before'] = row['observations'] - 1
            else:reservation['observation_before'] = row['observations']
            self.save(row, _factual=self.recoverable())
        before = reservation['observation_before']
        require(type(before) is int and 0 <= before < self.personal.plan['window']['maximum_check_observations']
                and row['observations'] in (before, before + 1), 'Original local check charge differs or is exhausted')
        self.charge_check('local:' + permit.token)
        if row['observations'] == before:
            row['observations'] += 1;self.save(row, _factual=self.recoverable())

    def initialize_run(self, *, _factual=False):
        row = self.record()
        if row is None:
            require(key(self.task_id) not in self.memory.observation()["tasks"], "Lost private execution journal cannot reset existing M1 work")
            row = {"schema_version": 3, "approval": self.personal.intent["approval"], "contract": data(getattr(self, "admission_issue", self.contract_issue())), "contract_at": self.clock(),
                "generation": self.memory.observation()["state"]["generation"], "phase": "SCOPE", "revision": self.revision(),
                "original_review": None, "developer": None, "candidate": None, "code_review": None,
                "actions": {}, "coordination": None, "gates": [], "feedback": [], "observations": 0,
                "feature_administration": None if self.personal.plan["feature"]["prepare"] else self.personal.plan["administration"]}
            self.save(row, _factual=_factual)
        if key(self.task_id) not in self.memory.observation()["tasks"]:
            self.memory.add_task(self.task_id, row["revision"])
        return row

    def reserve(self, label, *, allocate=True):
        observed = self.live()  # Forward authority is current; lookup grants none.
        row = self.record()
        purpose = "feature" if label == "feature" or label.startswith("adoption:") else "develop"
        state, task = observed["state"], self.memory._task(observed["tasks"], self.task_id)
        requirement = self.guard._registered(state, task, self.specification(purpose))
        if requirement is None:
            requirement = self.requirement(purpose, _admit=row["coordination"] is None and row["developer"] is None)
            state, task, _ = self.guard._snapshot(self.task_id, requirement)
        item = self.guard._get(state, task, requirement)
        if row["coordination"] is None:
            if self.recoverable_local() and label.startswith(('stage:', 'commit:')):
                require(len(encode(row, LIMIT)) <= LIMIT - 32768,
                    'Original private journal capacity exhausted before local admission; preserve existing facts')
            action = Action("personal:coordinator", ActionKind.CHECK, "personal:" + label,
                "One observed local operation and project-check disposition", seconds=min(300, self.seconds_left()))
            if self.recoverable_local() and label.startswith(("stage:", "commit:")):
                from .runtime_limits import settings_for
                action = replace(action, seconds=min(action.seconds, settings_for().limits.operation_timeout_seconds))
                profile = self.personal.plan['execution_semantics']
                if profile['version'] in (2, 3):
                    action = replace(action, seconds=min(action.seconds, profile['runtime_limits']['operation_timeout_seconds']))
            if row["schema_version"] == 3 and label.startswith(("commit:", "stage:")) and row["developer"] is not None:
                developer = self.worker(row["developer"])
                stage = "STAGE" if label.startswith("stage:") else "COMMIT"
                require(label == stage.lower() + ":" + developer["request"]["id"], "Local stage belongs to another logical attempt")
                action = replace(action, kind=self.development_kind(developer), exit_criteria=self.development_stage(developer, stage))
            row["coordination"] = {"label": label, "requirement": requirement, "permit": None,
                "action": data(action), "context": self.guard._context(state, task), "sequence": item["sequence"],
                "observation": None, "next_phase": None, "check_state": None}
            if self.recoverable_local() and label.startswith(('stage:', 'commit:')):
                _, predecessor = self.local_action(label)
                if predecessor is not None:
                    require(predecessor.get('settlement') is not None
                        and self.guard.retryable(predecessor['settlement']['facts']), 'Local predecessor needs positive failure settlement')
                    row['coordination']['predecessor'] = predecessor['local_attempt']
            self.save(row)  # Intent exists before canonical guard allocation.
        coordination = row["coordination"]
        require(coordination["label"] == label and coordination["requirement"] == requirement,
                "Another finite local operation needs reconciliation")
        if not allocate:
            return coordination
        if coordination["permit"] is not None:
            return typed(Permit, coordination["permit"])
        state, task, item = self.guard._snapshot(self.task_id, requirement)
        require(coordination["context"] == self.guard._context(state, task), "Original coordinator context changed")
        if item["active"] is not None:
            require(item["active"]["action"] == coordination["action"] and item["active"]["context"] == coordination["context"],
                    "An unrelated active reservation cannot be adopted")
            permit = Permit(item["active"]["id"], self.guard.inspect(self.task_id, requirement))
        else:
            require(item["sequence"] == coordination["sequence"], "Coordinator guard history advanced without a recoverable permit")
            if self.recoverable() and "resources" in item:
                if coordination.get('predecessor') is not None:
                    proof = self.authority.local_successor(coordination)
                    permit = self.guard.successor(self.task_id, requirement, coordination['predecessor'], typed(Action, coordination['action']), proof)
                else:
                    logical, proof = self.authority.local_stage(coordination)
                    permit = self.guard.begin(self.task_id, requirement, typed(Action, coordination["action"]), logical_step=logical, stage_evidence=proof)
            else:
                permit = self.guard.begin(self.task_id, requirement, typed(Action, coordination["action"]))
        row["coordination"]["permit"] = data(permit)
        self.save(row)
        return permit

    def local_execution(self, permit):
        from .execution_ports import LocalGitExecution
        row = self.record()
        coordination = row["coordination"]
        require(coordination is not None and coordination["permit"]["token"] == permit.token
            and coordination["label"].startswith(("stage:", "commit:")), "Original local operation owner required")
        state, task, item = self.guard._snapshot(self.task_id, coordination["requirement"])
        active = self.guard._active(state, task, item, permit.token)
        bound = active.get("dispatch_clock")
        if bound is None:
            proof = self.authority.local_clock(coordination)
            bound = self.guard.bind_dispatch_clock(self.task_id, coordination["requirement"], permit, "LOCAL", coordination["action"]["seconds"], proof)
        directory = self.personal.state / "local-actions" / permit.token
        prepared = "local_execution" not in coordination
        execution = LocalGitExecution(directory, permit.token, bound, create=prepared and not directory.exists(),
            samples=coordination["action"]["samples"], payload_bytes=coordination["action"]["payload_bytes"])
        if prepared:
            row = self.record();row["coordination"].update(local_execution=permit.token, dispatch_clock=bound)
            self.save(row)
        return execution

    def original_local_execution(self, coordination):
        from .execution_ports import LocalGitExecution
        require(coordination.get('local_execution') == coordination['permit']['token'], 'Original native local owner is missing')
        return LocalGitExecution(self.personal.state / 'local-actions' / coordination['local_execution'],
            coordination['local_execution'], coordination['dispatch_clock'], samples=coordination['action']['samples'],
            payload_bytes=coordination['action']['payload_bytes'])

    def local_readback(self, permit):
        from .execution_ports import LocalGitExecution
        from .runtime_limits import clock_domain
        require(self.personal.plan['execution_semantics']['version'] in (2, 3),
            'Original version-one local execution has no approved durable readback allowance; preserve it for explicit disposition')
        row = self.record();coordination = row['coordination']
        require(coordination is not None and coordination['permit']['token'] == permit.token,
            'Original local operation needs its own readback admission')
        self.original_local_execution(coordination).stopped()
        rows = coordination.setdefault('readbacks', [])
        require(len(encode(row, LIMIT)) <= LIMIT - 32768 - 2048,
            'Original private journal capacity exhausted before local readback admission; preserve existing facts')
        require(len(rows) < self.personal.plan['execution_semantics']['reconciliations'], 'Original local readback allowance exhausted')
        base = self.personal.state / 'local-actions' / permit.token / 'readbacks'
        for previous in rows[-1:]:
            directory = base / previous['id']
            if previous['phase'] == 'SUBMITTED':
                LocalGitExecution(directory, previous['id'], previous['clock'], samples=128, payload_bytes=65536).stopped()
            elif directory.exists():
                require(previous['clock'] is not None, 'Readback owner exists before its original dispatch clock')
                prepared = LocalGitExecution(directory, previous['id'], previous['clock'], samples=128, payload_bytes=65536)
                require(not prepared.observations(), 'Unsubmitted readback has conflicting native execution')
        entry = dict(id=digest({'local-readback': permit.token, 'ordinal': len(rows)}), phase='PREPARED', clock=None)
        rows.append(entry)
        action_key = self.local_action(coordination['label'], attempt=permit.token)[0]
        row['actions'][action_key]['readbacks'] = deepcopy(rows)
        self.save(row, _factual=True)  # Original readback intent precedes launch.
        # Active preparation spends the cumulative task fuse.
        # The cleanup watchdog starts only when its native stage can dispatch.
        entry['clock'] = dict(kind='CLEANUP', domain=clock_domain(), started_ms=int(time.monotonic() * 1000),
            limit_ms=5000, limit_source='ATTEMPT')
        row = self.record();row['coordination']['readbacks'][-1] = deepcopy(entry)
        row['actions'][action_key]['readbacks'] = deepcopy(row['coordination']['readbacks']);self.save(row, _factual=True)
        execution = LocalGitExecution(base / entry['id'], entry['id'], entry['clock'], create=True, samples=128, payload_bytes=65536)
        row = self.record();row['coordination']['readbacks'][-1]['phase'] = 'SUBMITTED'
        row['actions'][action_key]['readbacks'] = deepcopy(row['coordination']['readbacks']);self.save(row, _factual=True)
        return execution

    def local_readback_facts(self, action):
        from .execution_ports import local_readback_facts
        return local_readback_facts(self.personal.state/'local-actions'/action['local_attempt']/'readbacks',
            action.get('readbacks',[]))

    def actions_settled(self, actions=None):
        actions = self.memory.observation()['state']['execution']['actions'] if actions is None else actions
        return all(self.guard.settled_action(a) for a in actions.values() if a['task_key'] == key(self.task_id))

    def local_settled(self, action):
        if action.get('worktree', {}).get('status', 'OBSERVED') != 'OBSERVED':return False
        settlement = action.get('settlement')
        if settlement is None:return action['status'] == 'OBSERVED'
        facts = settlement['facts']
        require(facts == self.local_effect_facts(action, observed_at=facts['observed_at'], evidence=facts['evidence'][3:]),
                'Original local stop/effect evidence changed')
        if settlement.get('checkpoint') is not None:
            state, _ = self.memory._read_ref(settlement['checkpoint'])
            require(any((item['last'] or {}).get('settlement', {}).get('facts') == facts
                        for item in state['progress_guard']['requirements'].values()),
                    'Original canonical local settlement differs')
        return facts['stop'] in ('STOPPED', 'NOT_STARTED') and facts['effect'] not in ('UNKNOWN', 'CONFLICTING')

    def quiescent(self, *, _observed=None, _historical=False, _stopped_report=None):
        observed = _observed or self.memory.observation()
        task = observed['tasks'].get(key(self.task_id))
        if task is None:
            from .network_http import native_read_contexts
            require(self.record() is None and not self.workers.records() and not observed['tasks']
                and not observed['state']['execution']['actions'] and not observed['inbox_count']
                and not list(self.memory.control.glob('network-stop-*.json')) and not native_read_contexts(self.memory.control),
                'Unstarted setup has unresolved original execution or stop evidence')
            return True
        report = getattr(self, "product", None)
        if _stopped_report is not None:
            require(callable(getattr(report, "clock_stopped_report", None))
                and report.clock_stopped_report(observed) == _stopped_report,
                "Only the original REPORT owner can close this interval")
        self.guard._clock_quiescent(observed['state'], task, stopped_report=_stopped_report)
        if callable(getattr(report, "accepted_result", None)):
            report.accepted_result()
            row = self.record()
            require((row['coordination'] is None or _stopped_report is not None)
                and all(self.local_settled(a) for a in row['actions'].values()),
                'Accepted REPORT has unsettled local work')
            return True  # COMPLETE already authenticated the stopped Workers; M2/native effect fences above remain live.
        records = self.workers.records()
        require(self.workers.mapped(records, task), 'Unmapped original assignment cannot be quiescent')
        for worker in records:
            require(worker['phase'] == 'SEED' and self.workers.quiescent_seed(worker)
                    or self.workers.settled(worker, _observed=observed, _historical=_historical),
                    'Reconcile original Worker first')
            if worker['phase'] == 'ACCOUNTED':self.workers.actual(worker, **({'_historical':True} if _historical else {'accounted':True}))
            if _historical and worker['phase'] == 'ACCOUNTED':
                assignment = task['assignments'][worker['assignment']['assignment_id']]
                require(assignment['status'] == 'accepted' and assignment['result'] == self.workers.result(worker),
                        'Historical stopped Worker delivery differs')
        row = self.record()
        require(row is None or row['coordination'] is None and all(self.local_settled(a) for a in row['actions'].values()),
                'Original local transitions remain unsettled')
        return True

    def local_attempt_facts(self, coordination, *, observed_at):
        require(coordination["label"].startswith(("stage:", "commit:")), "Original local stage is missing")
        permit = typed(Permit, coordination["permit"])
        _, action = self.local_action(coordination['label'], attempt=permit.token)
        require(action is not None and action.get('local_attempt') == permit.token
            and action['status'] in ('OBSERVED', 'SETTLED') and action['observation']['status'] in ('PRESENT', 'ABSENT'),
            'Original local effect observation is missing')
        require(coordination.get('local_execution') == permit.token
            or 'local_execution' not in coordination and action['native']['clock'] is None,
            'Original native local execution is missing')
        return self.local_effect_facts(action, observed_at=observed_at, evidence=coordination['observation']['evidence'])

    def local_effect_facts(self, action, *, observed_at, evidence):
        from .execution_ports import LocalGitExecution
        native = action['native']
        bound = native['clock']
        directory = self.personal.state / 'local-actions' / action['local_attempt']
        if bound is None:
            # Canonical clock attachment precedes native-owner creation and
            # every effect intent. Its absence, rather than missing telemetry,
            # proves this admitted preparation never dispatched.
            coordination = self.record()['coordination']
            checkpoint = action.get('settlement', {}).get('checkpoint')
            if checkpoint is not None:
                state, _ = self.memory._read_ref(checkpoint)
                matches = [item['last'] for item in state['progress_guard']['requirements'].values()
                    if (item['last'] or {}).get('settlement', {}).get('facts') == action['settlement']['facts']]
                require(len(matches) == 1, 'Original canonical local nonexecution is missing')
                last = matches[0]
                coordination = dict(label=action['logical_label'], requirement=next(i for i, item in
                    state['progress_guard']['requirements'].items() if item['last'] == last), context=last['context'])
            require(action.get('pre_effect') is True and not directory.exists()
                and not action.get('readbacks') and coordination is not None
                and coordination['label'] == action['logical_label'], 'Original unbound local preparation differs')
            item = (state['progress_guard']['requirements'][coordination['requirement']] if checkpoint is not None
                else self.guard._snapshot(self.task_id, coordination['requirement'])[2])
            active = item['active']
            if active is not None:
                require(active['id'] == action['local_attempt'] and active['dispatch_clock'] is None
                    and active['context'] == coordination['context'] and active['action'] == coordination['action'],
                    'Original local dispatch is not positively unbound')
            else:
                last = item['last']
                require(last is not None and last['context'] == coordination['context']
                    and last['action']['hypothesis'] == 'personal:' + action['logical_label']
                    and all(last['action'][n] == native[n] for n in ('samples', 'payload_bytes'))
                    and last.get('settlement', {}).get('facts', {}).get('attempt') == action['local_attempt']
                    and last['settlement']['facts']['logical_step'] == native['logical_step']
                    and last['settlement']['facts']['predecessor'] == action['local_predecessor']
                    and last['settlement']['facts']['dispatch'] == 'NOT_DISPATCHED'
                    and last['settlement']['facts']['stop'] == 'NOT_STARTED'
                    and last['settlement']['facts']['effect'] == 'NONE',
                    'Original unbound preparation settlement is missing')
            records = []
        else:
            execution = LocalGitExecution(directory, action['local_attempt'], bound,
                samples=native['samples'], payload_bytes=native['payload_bytes'])
            records = execution.stopped()
        for record in records:
            if record['stop'] is not None:execution.captured(record, within_limits=False)
        readbacks = self.local_readback_facts(action)
        stops = [r["stop"] for r in records if r["stop"] is not None]
        start_ms = bound['started_ms'] if bound is not None else 0
        stop_ms = max([start_ms, *[s['capture']['stopped_ms'] for s in stops],
            *[r['intent'].get('nonlaunch_at_ms', start_ms) for r in records if r['nonlaunch']]])
        present = action['observation']['status'] == 'PRESENT'
        launched = any(r['stop'] is not None and r['stop']['capture']['cli_started'] for r in records)
        return dict(attempt=action['local_attempt'], logical_step=native['logical_step'], predecessor=action.get('local_predecessor'),
            dispatch='DISPATCHED' if launched else 'NOT_DISPATCHED', stop='STOPPED' if launched else 'NOT_STARTED',
            result=None, effect='PRESENT' if present else 'NONE' if action.get('pre_effect') else 'ABSENT', verdict=None, outcome='PASS' if present else 'ERROR', evidence=["local:commands:" + digest(records),
                "local:effect:" + digest({k:v for k,v in action.items() if k != 'settlement'}), 'local:readbacks:' + digest(readbacks), *evidence], observed_at=observed_at,
            stopped_at=None, stop_clock={"domain": bound["domain"], "observed_ms": stop_ms} if launched else None, elapsed_ms=stop_ms - start_ms,
            risk=None, usage={"samples": sum(s["capture"]["samples"] for s in stops), "payload_bytes": sum(s["capture"]["bytes"] for s in stops)})

    def conclude(self, permit, reference, outcome=Outcome.PASS, *, next_phase=None, _interrupted=False):
        requirement = permit.decision.baseline.requirement_id
        _, _, item = self.guard._snapshot(self.task_id, requirement)
        row = self.record()
        coordination = row["coordination"]
        require(coordination is not None and coordination["permit"]["token"] == permit.token,
                "Original coordinator permit is unavailable")
        if coordination["observation"] is None:
            require(item["active"] is not None and item["active"]["id"] == permit.token,
                    "Coordinator result has no live original reservation")
            coordination["observation"] = data(Observation(outcome, (reference,), tuple(item["unresolved"])))
            coordination["next_phase"] = next_phase
            factual_local = self.recoverable_local() and coordination["label"].startswith(("stage:", "commit:"))
            self.save(row, **({"_factual": True} if _interrupted or factual_local or self.recoverable() and coordination["label"].startswith("checks:") else {}))  # Facts grant no dispatch.
        measured = typed(Observation, coordination["observation"])
        require(measured.evidence == (reference,) and measured.outcome == outcome and coordination["next_phase"] == next_phase,
                "Retained coordinator result differs")
        if self.recoverable_local() and coordination["label"].startswith(("stage:", "commit:")):
            facts = coordination.get("facts") or self.local_attempt_facts(coordination, observed_at=self.clock())
            if "facts" not in coordination:
                coordination["facts"] = facts;self.save(row, _factual=True)
            proof = self.authority.local_settlement(coordination, facts)
            self.guard.settle(self.task_id, requirement, permit, facts, proof)
            row = self.record()
            action_key, _ = self.local_action(coordination['label'])
            row['actions'][action_key]['settlement'] = dict(facts=facts, checkpoint=self.memory.observation()['checkpoint'])
            row["coordination"] = None
            if next_phase is not None:row["phase"] = next_phase
            self.save(row, _factual=True)
            self.allowed(requirement)
            return
        if item["active"] is not None:
            internal = (row["schema_version"] == 3 and row["phase"] == "SOURCE_TRANSITION"
                and row["developer"] is not None and coordination["label"] == "commit:" + row["developer"]
                and measured.outcome == Outcome.PASS)
            if _interrupted:
                require(outcome == Outcome.UNKNOWN and next_phase == "INTERRUPTED"
                        and item["active"]["id"] == permit.token
                        and item["active"]["context"] == coordination["context"]
                        and item["active"]["action"] == coordination["action"],
                        "Original interrupted coordinator reservation differs")
                self.guard.abandon(self.task_id, requirement, evidence_reference=reference)
            else:
                neutral_check = self.recoverable() and coordination['label'].startswith('checks:')
                observe = self.guard.observe_stage if internal or neutral_check else self.guard.observe
                observe(self.task_id, requirement, permit, measured, **({'factual':True} if neutral_check else {}))
        else:
            require(item["last"] is not None and item["last"]["observation"] == coordination["observation"]
                    and item["last"]["context"] == coordination["context"] and item["last"]["action"] == coordination["action"],
                    "Local operation guard observation is missing")
        row["coordination"] = None
        if next_phase is not None:
            row["phase"] = next_phase
        self.save(row, **({"_factual": True} if _interrupted or self.recoverable() and coordination['label'].startswith('checks:') else {}))
        if not _interrupted:
            self.allowed(requirement)

    def finish_transition(self):
        row = self.record()
        coordination = row["coordination"]
        if self.recoverable_local() and row["phase"] == "CANDIDATE_REJECTED" and coordination is None:
            candidate = self.worker(row["candidate"])
            actual = self.workers.actual(candidate, accounted=True)
            require(actual.result.approved is False and row["feedback"][-1] == data(actual.result),
                "Original Candidate rejection differs")
            row["phase"] = "DEVELOP";self.save(row)
            return
        require(row["phase"] in ("CANDIDATE_REJECTED", "CHECKS_TRANSITION") and coordination is not None,
                "No retained result transition to reconcile")
        if coordination["observation"] is None:
            gate = row["gates"][-1] if row["phase"] == "CHECKS_TRANSITION" else row["feedback"][-1]
            reference = "personal:checks:" + digest(gate) if row["phase"] == "CHECKS_TRANSITION" else "personal:candidate-rejected:" + row["candidate"]
            failed = row["phase"] == "CANDIDATE_REJECTED" or gate["status"] in ("FAIL", "ERROR", "TIMEOUT", "CANCELLED")
            outcome = Outcome.FAIL if failed else Outcome.UNKNOWN
            phase = "DEVELOP" if failed else "LOCAL_DRAFT_CODE_REVIEWED"
        else:
            reference, outcome, phase = coordination["observation"]["evidence"][0], coordination["observation"]["outcome"], coordination["next_phase"]
        self.conclude(typed(Permit, coordination["permit"]), reference, outcome, next_phase=phase)

    def prepare_feature(self):
        p, row = self.personal.plan, self.record()
        if p["feature"]["prepare"] and row["phase"] == "FEATURE":
            permit = self.reserve("feature")
            self.effect("feature", Path(p["checkout"]["path"]), permit, Request(Operation.BRANCH))
            # A write-ahead exact branch reservation precedes worktree creation.
            root = self.personal.feature
            if root.exists():
                require(self.record()["actions"]["feature"].get("worktree") == {"path": str(root), "status": "SUBMITTED"},
                        "An unreserved feature worktree cannot be adopted")
                actual = local_checkout(root, p["checkout"]["remote"])
                common = lambda path: value(path, "rev-parse", "--path-format=absolute", "--git-common-dir")
                require(actual["head"] == p["checkout"]["head"] and actual["ref"] == "refs/heads/" + p["feature"]["branch"]
                        and common(root) == common(Path(p["checkout"]["path"]))
                        and not value(root, "status", "--porcelain", "--untracked-files=all"), "Feature worktree is uncertain; do not overwrite it")
            else:
                require(self.record()["actions"]["feature"].get("worktree") is None,
                        "A submitted worktree effect has no complete result; do not launch it again")
                entry = self._local_entry(Path(p["checkout"]["path"]))
                # Worktree creation is a distinct local mutation under the
                # original bounded feature reservation, not just an outer lease.
                provider, plan = (self.provider(Path(p["checkout"]["path"]), permit, Request(Operation.BRANCH)) if entry is None else
                    self.provider(Path(p["checkout"]["path"]), permit, Request(Operation.BRANCH), _entry=entry))
                require(provider.decide(plan, self.authority.authorize(plan)).effect == Effect.ALLOW,
                        "Feature preparation lost current M3/M2 authority")
                from .config import safe_path
                require(safe_path(root) == root and not root.exists(), "Feature destination changed")
                row = self.record()
                row["actions"]["feature"]["worktree"] = {"path": str(root), "status": "SUBMITTED"}
                self.save(row)
                port = GitExecutionPort(provider.adapter.config,
                    bound_git_directory=Path(p["administration"]["directory"]["path"]))
                port._git("worktree", "add", "--", str(root), p["feature"]["branch"])
            row = self.record()
            bound = administration(root)
            require(bound["common"] == p["administration"]["common"], "Prepared feature belongs to different Git administration")
            row["feature_administration"] = bound
            row["actions"]["feature"]["worktree"]["status"] = "OBSERVED"
            row["phase"] = "FEATURE_TRANSITION"
            self.save(row)
        row = self.record()
        if row["phase"] == "FEATURE_TRANSITION" and row["coordination"] is not None:
            self.conclude(typed(Permit, row["coordination"]["permit"]), "personal:feature-prepared", next_phase="DEVELOP")
        row = self.record()
        row["phase"] = "DEVELOP"
        self.save(row)

    def preview_scope(self, changed=None, *, seconds=None):
        """Check known material without obtaining a new discovery sample."""
        if self.track is None or self.episode:
            return
        row = self.record()
        if row is not None and (row["phase"] != "SCOPE" or "disposition" in row or row["original_review"] is not None):
            return
        from .personal_track_preparation import admit_scope, semantic_bundle
        tail = self.workers.physical_tail([w for w in self.workers.records() if w["purpose"] == "original"])
        if tail is None:
            bundle = semantic_bundle(self.track, _current=changed)
        elif tail["phase"] == "SETTLED":
            # A physical successor uses the exact original observation.
            bundle = tail["context"]["track_preparation"]
        else:
            return
        # A prospective grant has nonnegative issuance. Its approved duration
        # bounds both expiries even when the previous window was different.
        window = self.personal.plan["window"]
        if seconds is None and self.renewable_operation():
            seconds = window["expires_at"] - window["issued_at"]
        admit_scope(self.track, bundle, expires_at=window["expires_at"] if seconds is None else seconds)

    def scope_context(self):
        """Reconstruct the original logical SCOPE even after the observation clock advances."""
        predecessor = None
        if self.track is not None and not self.episode:
            original = data(getattr(self, 'admission_issue', self.contract_issue()))
            revision = self.revision()
            lineage = [w for w in self.workers.records() if w['purpose'] == 'original'
                and w['request']['revision'] == revision and w['context']['original'] == original]
            predecessor = self.workers.physical_tail(lineage)
        if predecessor is None:
            return self.context('original')
        context = self.context('original', _worker=predecessor)
        require(context == predecessor['context'],
                'Current SCOPE material differs from the original request')
        return context

    def reviewed_source_step(self, actions, revision):
        """A current reviewed draft can seek fresh publication while its source has no original effect."""
        return ("OBSERVE_CURRENT_ACTION_BOUNDARY" if any(
            action["task_key"] == key(self.task_id) and action["revision"] == revision
            and action["operation"] in ("PUSH", "PR") for action in actions.values())
            else "REVIEW_PUBLICATION_PREVIEW")

    def _run(self, *, _work=None, replan_code=None, resolve_development=None):
        require(self.record() is None or "disposition" not in self.record(), "The owning attempt is explicitly cancelled/superseded; no new dispatch")
        self.workers.fence()
        if self.recoverable_local():self.reconcile_local()
        for worker in self.workers.records():
            if worker["phase"] == "SUBMITTED" and "attempt" in worker:
                self.workers.execute(worker["purpose"], worker["context"], Path(worker["request"]["workspace"]))
            elif worker["phase"] == "STOPPED":
                self.workers.finish(worker)  # Original identity/stop/M1/M2 only.
            elif worker["phase"] == "ACCOUNTED" and worker["purpose"] in ("develop", "code"):
                current = self.record()
                if current["phase"] != ("DEVELOP" if worker["purpose"] == "develop" else "CODE") or current["developer"] == worker["request"]["id"]:
                    continue
                _, _, item = self.guard._snapshot(self.task_id, worker["requirement"])
                if item["last"] is not None and item["last"]["context"] == worker["guard_context"]:
                    self.workers.actual(worker)  # Known fact; no future Guard ALLOW.
                    self.worker_accounted(worker)
        self.fresh(_reconcile=True)
        if _work is not None:
            from .discovery_schema import work_contract
            if work_contract(self.contract_issue(), **self.personal.plan["contract_policy"]) != _work:
                raise PersonalBlocked("ADVANCE_WORK_CONTRACT_CHANGED", "The current contract changed after the finite preview. Obtain its current proposal within the original paths, roles and limits; no old token or judgment is retargeted.")
        if (self.record() or {}).get("phase") == "INTERRUPTED":
            raise PersonalBlocked("INTERRUPTED_NONEXECUTION", "The original Candidate did not execute; preserve staged partial work and consumed allowances. Replan within actual authority or explicitly cancel/supersede.")
        caps = self.runtime.capabilities()
        require(type(self.runtime) is CodexExecRuntime, "Personal execution requires the actual Codex runtime")
        if not all((caps.independent_contexts, caps.workspace_write, caps.observe, caps.cancel)):
            raise PersonalBlocked("UNSUPPORTED_RUNTIME", "Use the supported genuine independent Codex CLI.", status="UNSUPPORTED_RUNTIME")
        row = self.initialize_run()
        if self.recoverable():self.open_task_clock()
        scope_admission = row["phase"] == "SCOPE"
        if scope_admission:
            review = self.workers.execute("original", self.scope_context(), Path(self.personal.plan["checkout"]["path"]))
            self.workers.actual(review, approval=True, accounted=True)
            row = self.record()
            row.update(original_review=review["request"]["id"], phase=("CODE" if row["developer"] is not None else "DEVELOP")
                if row["feature_administration"] is not None else "FEATURE")
            self.save(row)
        self.original_approval()
        if self.track is not None:
            from .personal_track_preparation import prepare
            prepare(self.track, new_scope=scope_admission)
        elif scope_admission:
            self.fresh()  # Reobserve after the independent scope judgment.
        if self.record()["phase"] in ("CHECKS_TRANSITION", "CANDIDATE_REJECTED"):
            self.finish_transition()
        if self.record()["phase"] in ("FEATURE", "FEATURE_TRANSITION"):
            self.prepare_feature()
        if self.episode and self.record()["phase"] == "DEVELOP" and self.record()["developer"] is None:
            if not (self.personal.state / "adoption.json").exists():
                return {**self.status(), "status": "CANDIDATE_ADOPTION_REQUIRED", "execution": "STOPPED"}
        # One task iteration; ordinary correction remains in the same M1/M2
        # requirement and original role/time budgets, never a new campaign.
        for _ in range(max(1, self.personal.plan["window"]["developers"])):
            row = self.record()
            if row["phase"] == "DEVELOP":
                if row["feedback"] and (row["feedback"][-1].get("outcome") in (Outcome.UNKNOWN, Outcome.NOTRUN, Outcome.ERROR, Outcome.SKIP)
                        or row["feedback"][-1].get("status") in ("ERROR", "TIMEOUT", "CANCELLED")) and resolve_development is None:
                    return {**self.status(), "status": "DEVELOPMENT_EVIDENCE_REQUIRED", "execution": "STOPPED",
                        "correction": "NOT_JUSTIFIED_BY_UNKNOWN", "next_action": "RESOLVE_ORIGINAL_EVIDENCE_WITHIN_EXISTING_LIMITS"}
                # The Worker owner first reconciles its original preparation;
                # its own dispatch gate decides any current execution.
                self.requirement("develop", _admit=row["developer"] is None)
                context = self.context("develop")
                if resolve_development is not None:
                    context["evidence_resolution"] = self.development_resolution(resolve_development)
                    context["development_attempt"] = {"kind": "EVIDENCE_RESOLUTION", "predecessor": resolve_development,
                        "finding": digest(row["feedback"][-1])}
                self.workers.execute("develop", context, self.personal.feature)
                resolve_development = None  # A second UNKNOWN requires another real decision, never an automatic retry.
                row = self.record()
                if row["phase"] == "DEVELOP":
                    continue
            if self.record()["phase"] in ("STAGE", "CANDIDATE", "COMMIT", "SOURCE_TRANSITION"):
                self.commit_and_checks()
            row = self.record()
            if row["phase"] == "CODE":
                context = self.context("code")
                if replan_code is not None:
                    context["code_replan"] = self.code_replan(replan_code, context=context)
                self.workers.execute("code", context, self.personal.feature)
                replan_code = None  # The exact replan never retargets a corrected SHA.
                row = self.record()
                if row["phase"] == "DEVELOP":
                    continue
            if self.record()["phase"] == "CHECKS":
                self.check_stage()
                if self.record()["phase"] == "DEVELOP":
                    continue
            if self.record()["phase"] == "LOCAL_DRAFT_CODE_REVIEWED":
                self.verify_draft()
                return self.status()
        return self.status()

    def reconcile_local(self):
        """Settle the original stopped local attempt before current adoption.

        This entry has no mutation or successor capability. Current policy and
        source admission follows it in _run; user changes cannot erase facts.
        """
        row = self.record()
        coordination = row['coordination'] if row is not None else None
        if coordination is None or not coordination['label'].startswith(('stage:', 'commit:')):return
        self.factual()
        if coordination['permit'] is None:
            # Recover a lost allocation reply through the original canonical
            # reservation. No admission, clock binding or dispatch occurs here.
            _, _, item = self.guard._snapshot(self.task_id, coordination['requirement'])
            active = item['active']
            if active is None:return
            require(active['action'] == coordination['action'] and active['context'] == coordination['context']
                and item['sequence'] == coordination['sequence'] + 1
                and active['lineage']['logical_step'] == digest(dict(task=self.task_id,
                    label=coordination['label'], context=coordination['context']))
                and active['lineage']['predecessor'] == coordination.get('predecessor'),
                'Original local allocation differs; retain its canonical owner')
            coordination['permit'] = data(Permit(active['id'],self.guard.inspect(self.task_id,coordination['requirement'])))
            self.save(row,_factual=True)
        if 'local_execution' in coordination:
            records = self.original_local_execution(coordination).stopped()
            bound = coordination['dispatch_clock']
        else:
            _, _, item = self.guard._snapshot(self.task_id, coordination['requirement'])
            active = item['active']
            require(active is None or active['id'] == coordination['permit']['token'] and active['dispatch_clock'] is None,
                'Original local dispatch owner is unavailable; stop remains unknown')
            require(not (self.personal.state/'local-actions'/coordination['permit']['token']).exists(),
                'Original local dispatch owner is unavailable; stop remains unknown')
            records, bound = [], None
        permit, label = typed(Permit, coordination['permit']), coordination['label']
        action_key, action = self.local_action(label, attempt=permit.token) if any(
            a.get('local_attempt') == permit.token for a in row['actions'].values()) else (
                label if label not in row['actions'] else label + ':' + permit.token, None)
        if action is None:
            require(not records, 'Local commands exist without their original effect intent; exact reconciliation is required')
            # Either the original native owner records zero commands, or the
            # canonical original preparation is still unbound. Neither case
            # infers nonexecution from absent SUBMITTED runtime telemetry.
            action = dict(operation=label.split(':', 1)[0].upper(), status='SETTLED', pre_effect=True,
                revision=permit.decision.baseline.revision, local_attempt=permit.token,
                logical_label=label, local_predecessor=coordination.get('predecessor'),
                observation=data(ExternalObservation('ABSENT')), native=dict(clock=bound,
                    samples=coordination['action']['samples'], payload_bytes=coordination['action']['payload_bytes'],
                    logical_step=digest(dict(task=self.task_id, label=label, context=coordination['context']))))
            row['actions'][action_key] = action;self.save(row, _factual=True)
        elif action['status'] == 'PREPARED':
            observed = self.retained_local_observation(action)
            if observed is None:
                readback = self.local_readback(permit)
                action = self.record()['actions'][action_key]
                observed = self.observe_local_action(action, readback)
            require(observed.status in ('PRESENT', 'ABSENT'), 'Original local effect remains UNKNOWN; exact effect fact is missing')
            action.update(status='OBSERVED' if observed.status == 'PRESENT' else 'SETTLED', observation=data(observed))
            row = self.record();row['actions'][action_key] = action;self.save(row, _factual=True)
        present = action['observation']['status'] == 'PRESENT'
        phase = None
        if present:
            phase = 'CANDIDATE' if label.startswith('stage:') else 'SOURCE_TRANSITION'
            row = self.record()
            if label.startswith('commit:'):row.update(revision=action['observation']['revision'], code_review=None)
            row['phase'] = phase;self.save(row, _factual=True)
        reference = ('personal:stage:' + label.split(':', 1)[1] if label.startswith('stage:') else
            'personal:commit:' + action['observation']['revision']) if present else 'personal:local-failure:' + permit.token
        next_phase = coordination['next_phase'] if coordination['observation'] is not None else ('CANDIDATE' if present and label.startswith('stage:') else None)
        self.conclude(permit, reference, Outcome.PASS if present else Outcome.ERROR, next_phase=next_phase)
        require(source_seal(self.personal.feature) == self.source_origin()['source'],
            'Original local facts settled; current owned source changed, preserve user edits before adoption')

    def commit_and_checks(self):
        row = self.record()
        origin = self.source_origin()
        attempt = origin["label"]
        if row["phase"] == "SOURCE_TRANSITION":
            return self.source_transition()
        prospective = self.recoverable_local()
        permit = None if prospective else self.reserve("commit:" + attempt)
        row = self.record()
        if row["phase"] == "STAGE":
            if prospective:permit = self.reserve("stage:" + attempt)
            require(source_seal(self.personal.feature) == origin["source"], "Authenticated source origin changed before staging")
            changed = git(self.personal.feature, "diff", "--no-ext-diff", "--no-textconv", "--name-only", "HEAD", "-z")
            changed += git(self.personal.feature, "ls-files", "--others", "--exclude-standard", "-z")
            paths = tuple(sorted({p.decode("utf-8", "strict") for p in changed.split(b"\0") if p}))
            require(paths, "Developer reported success without a committable in-scope change")
            self.effect("stage:" + attempt, self.personal.feature, permit, Request(Operation.STAGE, paths=paths))
            row = self.record()
            row.update(phase="CANDIDATE", candidate=None)
            self.save(row)
        if prospective and self.record()["phase"] == "CANDIDATE" and self.record()["coordination"] is not None:
            coordination = self.record()["coordination"]
            require(coordination["label"] == "stage:" + attempt, "Original staging needs factual settlement")
            self.conclude(typed(Permit, coordination["permit"]), "personal:stage:" + attempt, next_phase="CANDIDATE")
        if self.record()["phase"] == "CANDIDATE":
            if prospective:self.current_staged_source(origin)
            _, _, item = self.guard._snapshot(self.task_id, self.requirement("develop"))
            candidate = self.workers.execute("candidate", self.context("candidate"), self.personal.feature,
                                             deadline=None if prospective else item["active"]["deadline"])
            actual = self.workers.actual(candidate, accounted=True)
            if actual.result.approved is not True or actual.result.outcome != Outcome.PASS:
                row = self.record()
                row.update(phase="CANDIDATE_REJECTED", candidate=candidate["request"]["id"])
                row["feedback"].append(data(actual.result))
                self.save(row)
                self.finish_transition()
                return
            self.workers.actual(candidate, approval=True, accounted=True)
            row = self.record()
            row.update(candidate=candidate["request"]["id"], phase="COMMIT")
            self.save(row)
        if self.record()["phase"] == "COMMIT":
            if prospective:self.current_staged_source(origin)
            if prospective:permit = self.reserve("commit:" + attempt)
            observed = self.effect("commit:" + attempt, self.personal.feature, permit,
                Request(Operation.COMMIT, summary=self.personal.plan["commit_message"]))
            row = self.record()
            row.update(revision=observed.revision, phase="SOURCE_TRANSITION", code_review=None)
            self.save(row)
            self.source_transition()

    def current_staged_source(self, origin):
        """Current applicability of the owned Developer output and staged index."""
        root = self.personal.feature
        _, stage = self.local_action('stage:' + origin['label'])
        require(stage is not None and stage['status'] == 'OBSERVED'
                and stage['observation']['status'] == 'PRESENT'
                and stage['observation']['reference'] == 'index:' + index_digest(root)
                and source_seal(root) == origin['source']
                and not git(root, 'diff', '--no-ext-diff', '--no-textconv', '--name-only')
                and not git(root, 'ls-files', '--others', '--exclude-standard'),
                'Current staged source differs from authenticated Developer output; preserve user edits')

    def source_transition(self):
        row = self.record()
        require(row["phase"] == "SOURCE_TRANSITION", "No original source transition to recover")
        if row["coordination"] is not None:
            self.conclude(typed(Permit, row["coordination"]["permit"]), "personal:commit:" + row["revision"])
        require(any(a["operation"] == Operation.COMMIT and a["status"] == "OBSERVED"
                    and a["observation"]["revision"] == row["revision"] for a in row["actions"].values()),
                "Canonical source transition requires its observed original Git CAS")
        if self.memory.observation()["tasks"][key(self.task_id)]["source_revision"] != row["revision"]:
            self.memory.set_revision(self.task_id, row["revision"])
        row = self.record()
        row["phase"] = "CODE"
        self.save(row)

    def check_stage(self):
        row = self.record()
        # Legacy lost-delivery accounting uses its original durable label,
        # without introducing a new Worker observation or approval requirement.
        attempt = self.source_origin(historical=True)["label"] if self.episode else row["developer"]
        if row["phase"] == "CHECKS" and not github_ci_required(self.personal.plan):
            require(row["coordination"] is None, "Settle the original action before skipping CI")
            row["gates"].append(not_requested(self.personal.plan, self.revision()))
            row["phase"] = "LOCAL_DRAFT_CODE_REVIEWED"
            self.save(row)
            return
        if row["phase"] == "CHECKS":
            # Check observation uses a new guarded action at the actual new SHA.
            # It can remain pending without accepting the original requirement.
            if self.memory.observation()["tasks"][key(self.task_id)]["source_revision"] != row["revision"]:
                self.memory.set_revision(self.task_id, row["revision"])
            retained = row['coordination']
            factual = self.recoverable() and retained is not None and retained['label'] == 'checks:' + attempt and retained['check_state'] == 'SUBMITTED'
            if factual:
                self.factual();permit = typed(Permit,retained['permit'])
            else:permit = self.reserve("checks:" + attempt)
            row = self.record()
            if row["coordination"]["check_state"] is None:
                self.charge_local_check(permit)
                row = self.record()
                row["coordination"]["check_state"] = "SUBMITTED"
                self.save(row)
                gate = self.observe_checks(permit)
            else:
                require(row["coordination"]["check_state"] == "SUBMITTED", "Unexpected retained check delivery")
                self.charge_local_check(permit)
                # The original #21 evidence remains private. A missing caller
                # delivery is UNKNOWN, never a cached PASS or a new observation.
                from .network_http import require_native_read_stop
                if hasattr(self.ci_transport,'control'):
                    self.ci_transport.bind_control(self.memory.control/'network-reads'/digest({'validation':str(self.personal.state/'checks')}))
                    require_native_read_stop(self.ci_transport.control,required=True)
                gate = {"status": "UNKNOWN", "qualified": False, "reason": "LOST_CHECK_DELIVERY",
                        "missing": self.personal.plan["required_check_names"]}
            row = self.record()
            row["coordination"]["check_state"] = "RETURNED"
            row["gates"].append(gate)
            # Preserve observed failures as corrective feedback. UNKNOWN and
            # pending checks permit code-only review, never project acceptance.
            failed = gate["status"] in ("FAIL", "ERROR", "TIMEOUT", "CANCELLED")
            row["phase"] = "CHECKS_TRANSITION"
            if failed:
                row["feedback"].append(gate)
            self.save(row, _factual=factual)
            self.finish_transition()

    def verify_draft(self):
        self.local()
        self.verify_local_review()

    def verify_local_review(self, *, _observation_only=False):
        self.check_administration(self.record())
        row = self.record()
        review = self.worker(row["code_review"])
        valid = (review["purpose"] == "code" and review["request"]["revision"] == row["revision"]
                and value(self.personal.feature, "rev-parse", "HEAD") == row["revision"]
                and value(self.personal.feature, "symbolic-ref", "HEAD") == "refs/heads/" + self.personal.plan["feature"]["branch"]
                and not value(self.personal.feature, "status", "--porcelain", "--untracked-files=all"))
        if not valid:
            raise PersonalBlocked("LOCAL_SOURCE_OR_REVIEW_CHANGED", "", subreason="STALE_SOURCE_OR_REVIEW")
        self.workers.actual(review, approval=True, accounted=True)
        requirement = self.review_requirement(_observation_only=True) if _observation_only else self.review_requirement()
        self.guard.require_approval(self.task_id, requirement)

    @historical_operation
    def pending_local_check(self):
        row = self.record()
        return (self.recoverable() and row is not None and row['phase'] in ('CHECKS','CHECKS_TRANSITION')
            and row['coordination'] is not None and row['coordination']['label'].startswith('checks:')
            and row['coordination']['check_state'] in ('SUBMITTED','RETURNED'))

    def resume_report(self, *, transport=None, _observed=None):
        """Select the REPORT owner from retained terminal evidence."""
        from .personal_report import PersonalReport
        product = getattr(self, "product", None)
        if isinstance(product, PersonalReport):
            if not self.episode:
                product.completion_path(self.personal)
            return product
        if self.episode:
            return None
        observed = self.memory.observation() if _observed is None else _observed
        if PersonalReport.has_terminal_evidence(self.personal, _observed=observed, task_id=self.task_id):
            return PersonalReport(self, transport=transport if transport is not None
                else product.transport if product is not None else None)
        return None

    def invocation(self, operation="run", *, replan_code=None, resolve_development=None, _decision=None, _initial=None):
        require(operation in ("run", "resume", "handoff", "cancel", "supersede"), "Unsupported personal invocation")
        if operation == "resume" and not replan_code and not resolve_development:
            report = self.resume_report()
            if report is not None:
                state = self.factual()
                require(not (self.personal.state / "next-intent.json").exists(),
                        "Retained successor transition must reconcile before continuation")
                acceptance = report.resume_acceptance(state)
                retained = report.report_record(_observed=state)
                view = {"mode": "PERSONAL", "operation": operation, "approval": self.personal.intent["approval"],
                    "generation": state["state"]["generation"], "owner": digest(state["state"]["owner"]),
                    "continuation": _decision, "revision": acceptance["source"], "completion": digest(acceptance),
                    "report": digest(retained), "next_decision": "REVIEW_ORIGINAL_REPORT"}
                return view, "personal-run:" + digest(view)
        if operation in ("run", "resume") and self.track is None:
            from .personal_track import PersonalTrack
            PersonalTrack.require_standalone(self.personal)
        if _initial is not None:
            require(operation == "run" and _decision is None and not replan_code and not resolve_development,
                    "Initial NEXT-backed approval belongs to RUN")
            state, row, workers = _initial
        elif _decision is not None:
            require(self.recoverable() and operation in ("run", "resume") and _decision.startswith("pc2."),
                    "Durable invocation requires the original prospective consent")
            self.factual()  # Material observation, never an expired dispatch grant.
        elif operation in ("handoff", "cancel", "supersede"):
            # Expiry revokes execution, not a safe explicit owner release.
            observed = self.memory.observation()
            require(observed["health"] == "SYNCED" and observed["local_owner"], "Original M1 owner is required for handoff")
        elif operation == 'resume' and self.pending_local_check():
            self.factual()  # Original observation settlement, no new query/dispatch.
        else:
            self.local()  # Descriptive consent; _run admits remotely under the lease.
        if _initial is None:
            row, state, workers = self.record(), self.memory.observation(), self.workers.records()
        root = self.personal.feature if self.personal.feature.exists() else Path(self.personal.plan["checkout"]["path"])
        view = {"mode": "PERSONAL", "operation": operation, "approval": self.personal.intent["approval"],
            "development_protocol": 2,
            "checkpoint": state["checkpoint"], "generation": state["state"]["generation"],
            "journal": digest(row), "worker_inventory": digest(workers),
            "workspace": str(self.personal.feature), "revision": self.revision(),
            "maximum_tasks": 1, "maximum_rounds": 1, "maximum_parallel": 1,
            "actual_checkout": {"ref": value(root, "symbolic-ref", "HEAD"), "sha": value(root, "rev-parse", "HEAD"),
                "source_digest": source_seal(root), "admin_digest": admin_seal(root),
                "clean": not bool(value(root, "status", "--porcelain", "--untracked-files=all"))},
            "expires_at": self.personal.plan["window"]["expires_at"]}
        if _decision is not None:
            view.pop("checkpoint")
            view.pop("expires_at")
            view.update(continuation=_decision, owner=digest(state["state"]["owner"]))
        if operation == "resume" and row is not None and row["phase"] == "LOCAL_DRAFT_CODE_REVIEWED":
            product = getattr(self, "product", None)
            if product is not None:
                subject = product.resume_subject(state)
                if subject is not None:
                    view["retained_product"] = subject
            else:
                if any(a["task_key"] == key(self.task_id) and a["operation"] in ("PR", "MERGE")
                       for a in state["state"]["execution"]["actions"].values()):
                    raise PersonalBlocked("PRODUCT_RECEIPT_MISSING",
                        "Restore the original Product receipt and observation port before resuming.")
        if replan_code is not None:
            require(operation in ("run", "resume"), "Code replan only belongs to a local execution invocation")
            view["replan_code"] = self.code_replan(replan_code)
        if resolve_development is not None:
            require(operation in ("run", "resume"), "Evidence resolution belongs to local execution only")
            view["evidence_resolution"] = self.development_resolution(resolve_development)
        return view, "personal-run:" + digest(view)

    def development_resolution(self, request_id):
        """Select one delivered, unchanged initial UNKNOWN after its missing admission is supplied."""
        require(type(request_id) is str and re.fullmatch(r"[0-9a-f]{64}", request_id)
            and not self.episode and self.track is not None and self.recoverable(),
            "Select one original prospective evidence-only Developer request")
        self.factual() if self.recoverable() else self.local()
        row, prior = self.record(), self.worker(request_id)
        require(row is not None and row["phase"] == "DEVELOP" and row["developer"] == request_id
            and row["candidate"] is None and row["code_review"] is None and row["coordination"] is None
            and "disposition" not in row and not row["gates"]
            and prior["purpose"] == "develop" and prior["phase"] == "ACCOUNTED"
            and "attempt" in prior
            and prior["context"]["development_attempt"] == {"kind": "INITIAL", "predecessor": None, "finding": None}
            and "selected_admission" not in prior["context"] and not prior["context"]["feedback"]
            and prior["observation"]["result"]["outcome"] == Outcome.UNKNOWN
            and row["feedback"] == [prior["observation"]["result"]], "Only the retained initial evidence-only UNKNOWN may be selected")
        actual = self.workers.actual(prior, accounted=True)
        require(actual.status == RuntimeStatus.COMPLETED and actual.stopped is True
            and prior["context"]["original"] == data(self.contract_issue())
            and prior["request"]["workspace"] == str(self.personal.feature)
            and prior["request"]["revision"] == row["revision"] == self.revision() == value(self.personal.feature, "rev-parse", "HEAD")
            and prior["source"] == prior["result_source"] and prior["admin"] == prior["result_admin"]
            and all(self.local_settled(a) for a in row["actions"].values()),
            "Evidence-only Developer contract, source, administration or stop changed")
        from .personal_track_preparation import selected_admission
        binding = {"request": request_id, "worker": digest(prior), "admission": digest(selected_admission(self.track))}
        records = self.workers.records()
        children = [w for w in records if w["purpose"] == "develop"
            and w["context"].get("evidence_resolution", {}).get("request") == request_id]
        context = self.context("develop")
        context.update(evidence_resolution=binding, development_attempt={"kind": "EVIDENCE_RESOLUTION",
            "predecessor": request_id, "finding": digest(prior["observation"]["result"])})
        logical = digest({"task": self.task_id, "purpose": "develop", "context": context, "workspace": str(self.personal.feature)})
        require(all(w["context"] == context and w["request"]["workspace"] == str(self.personal.feature)
            and w["request"]["revision"] == prior["request"]["revision"]
            and w.get("attempt", {}).get("logical_step") == logical for w in children),
            "Retained evidence-resolution context changed; reconcile the original request")
        tail = self.workers.physical_tail(children)
        if tail is None:
            require(prior["source"] == source_seal(self.personal.feature) and prior["admin"] == admin_seal(self.personal.feature)
                and not value(self.personal.feature, "status", "--porcelain", "--untracked-files=all"),
                "Evidence-only Developer source or administration changed")
        elif tail["phase"] == "SETTLED":
            self.workers.successor_ready(tail, self.personal.feature)
        else:
            require(tail["phase"] in ("SEED", "PREPARED"),
                "The selected evidence-resolution request already executed; reconcile its actual result")
            require(tail["source"] == source_seal(self.personal.feature) and tail["admin"] == admin_seal(self.personal.feature),
                "Original unsubmitted resolution source changed")
        recovering = tail if tail is not None and tail["phase"] in ("SEED", "PREPARED") else None
        if recovering is None and self.workers.role_usage(records)["developers"] >= self.personal.plan["window"]["developers"]:
            raise PersonalBlocked("PERSONAL_ROLE_BUDGET_EXHAUSTED", "The original Developer allowance is exhausted.", subreason="ROLE_BUDGET_EXHAUSTED")
        state, task, guard = self.guard._snapshot(self.task_id, prior["requirement"])
        if guard["active"] is None:self.allowed(prior["requirement"])
        else:
            require(recovering is not None and guard["active"]["action"]["hypothesis"] == "worker:" + recovering["request"]["id"]
                and (recovering["permit"] is None or recovering["permit"]["token"] == guard["active"]["id"]),
                "Another active reservation fences evidence resolution")
            self.workers._not_started(recovering)
            self.guard._active(state, task, guard, guard["active"]["id"])
        return binding

    def code_replan(self, request_id, *, context=None):
        """Authenticate one explicitly selected nonexecution predecessor; no write."""
        require(type(request_id) is str and re.fullmatch(r"[0-9a-f]{64}", request_id),
                "Select one exact retired Code request")
        require(not self.episode, "Code replan does not amend an accounting-expiry episode")
        self.local()
        row = self.record()
        require(row is not None and row["phase"] == "CODE" and row["code_review"] is None
                and row["developer"] is not None and row["candidate"] is not None
                and row["coordination"] is None and "disposition" not in row,
                "Code replan requires retained committed work awaiting exact-SHA review")
        worker = self.worker(request_id)
        require(worker["purpose"] == "code" and worker["phase"] == "RETIRED" and self.workers.settled(worker),
                "Only settled, undelivered native Code nonexecution may be replanned")
        current = self.context("code") if context is None else context
        previous = dict(worker["context"])
        previous.pop("code_replan", None)
        require(previous == current and worker["request"]["workspace"] == str(self.personal.feature)
                and worker["request"]["revision"] == row["revision"] == self.revision()
                and worker["source"] == source_seal(self.personal.feature)
                and worker["admin"] == admin_seal(self.personal.feature),
                "Retired Code contract, source, index or administration changed")
        binding = {"request": request_id, "worker": digest(worker), "settlement": worker["retirement"]["settlement"]}
        records = self.workers.records()
        children = [w for w in records if w["purpose"] == "code" and w["context"] == {**current, "code_replan": binding}]
        require(len(children) <= 1, "Ambiguous replanned Code request")
        if children and children[0]["phase"] in ("RETIRING", "RETIRED"):
            raise PersonalBlocked("CODE_REPLAN_REQUIRED", "Select the latest settled retired Code request for a new exact proposal.")
        from .personal_workers import ROLES
        limit = ROLES["code"][1]
        if not children and self.workers.role_usage(records)[limit] >= self.personal.plan["window"][limit]:
            raise PersonalBlocked("PERSONAL_ROLE_BUDGET_EXHAUSTED", "The original shared Code/Product allowance is exhausted.",
                subreason="ROLE_BUDGET_EXHAUSTED")
        state, task, guard = self.guard._snapshot(self.task_id, worker["requirement"])
        if children and children[0]["phase"] in ("SEED", "PREPARED"):
            child = children[0]
            assignments = [identifier for identifier, assignment in task["assignments"].items()
                if assignment["worker"] == "worker:" + child["request"]["id"]]
            require(len(assignments) <= 1 and (child["assignment"] is None
                    or assignments == [child["assignment"]["assignment_id"]]),
                    "Replanned Code assignment differs from its canonical request")
            for identifier in assignments:
                # SEED may precede the private assignment save. Use the actual
                # canonical identity only to reject a contradictory delivery.
                self.workers._undelivered({**child, "assignment": {"assignment_id": identifier}})
        if guard["active"] is None:
            self.allowed(worker["requirement"])
        else:
            require(len(children) == 1
                    and guard["active"]["action"]["hypothesis"] == "worker:" + children[0]["request"]["id"]
                    and ((children[0]["phase"] == "SEED" and children[0]["permit"] is None)
                        or children[0]["permit"] is not None and guard["active"]["id"] == children[0]["permit"]["token"]),
                    "Another active reservation fences Code replan")
            self.guard._active(state, task, guard, guard["active"]["id"])
            require(guard["mode"] in ("normal", "ready") and self.clock() < children[0]["request"]["deadline"]
                    and self.clock() <= guard["active"]["deadline"], "Original Code reservation is expired or terminal")
        return binding

    @historical_operation
    def run(self, *, reviewed, authorized, operation="run", _lease=None, _work=None, _next=None,
            replan_code=None, resolve_development=None):
        try:
            require(authorized, "Separately approve the exact finite personal invocation")
            if _lease is None:
                _, initial_token = self.invocation(operation, replan_code=replan_code, resolve_development=resolve_development)
                require(reviewed == initial_token, "Personal invocation changed; review it again without renewing the enrollment")
            with invocation_lock(self.memory.control, lease=_lease, memory=self.memory) as lease, \
                    self.task_clock_boundary(lease, nested=_lease is not None or operation not in ("run", "resume")):
                view, token = self.invocation(operation, replan_code=replan_code, resolve_development=resolve_development)
                require(reviewed == token, "Personal invocation changed; review it again without renewing the enrollment")
                if "completion" in view:
                    return self.product.resume_preview(_lease=lease)
                if "retained_product" in view and replan_code is None and resolve_development is None:
                    return self.product.resume_reviewed(view["retained_product"])
                try:
                    if operation == 'resume' and self.pending_local_check():
                        if self.record()['phase'] == 'CHECKS':self.check_stage()
                        else:self.finish_transition()
                        self.close_task_clock()
                        return {'status':self.record()['phase'], 'execution':'NOT_STARTED',
                            'next_action':'PROPOSE_CURRENT_CONTINUATION', 'accounting':'RECONCILED_ORIGINAL_CHECK'}
                    if operation in ("cancel", "supersede"):
                        self.factual()
                        self.workers.fence()
                        if (self.personal.state / "product.json").exists():
                            from .personal_product import PersonalProduct
                            require(all(e["phase"] in ("COMPLETE", "INTERRUPTED")
                                for e in PersonalProduct.retained_record(self)["execution"]),
                                "Reconcile the original Product execution before explicit cancellation")
                        state = self.memory.observation()["state"]
                        self.quiescent()
                        self.close_task_clock()
                        row = self.initialize_run(_factual=self.recoverable())
                        if "disposition" not in row:
                            row["disposition"] = {"kind": "CANCELLED" if operation == "cancel" else "SUPERSEDED",
                                "approval": reviewed, "contract": digest(self.contract_issue()), "checkpoint": self.memory.observation()["checkpoint"]}
                            self.save(row, _factual=self.recoverable())
                        return {"status": row["disposition"]["kind"], "completion": "NOT_ACCEPTED", "execution": "STOPPED"}
                    if operation == "handoff":
                        if self.recoverable():self.factual()
                        self.workers.fence()
                        execution = self.memory.observation()["state"]["execution"]
                        external = [a for a in execution["actions"].values() if a["task_key"] == key(self.task_id)]
                        require(all(self.guard.settled_action(a) for a in external)
                                and not list(self.memory.control.glob("network-stop-*.json")),
                                "Reconcile canonical external effects and confirmed transport stops before handoff")
                        if self.track is not None and any(a["operation"] == "REPORT" for a in external):
                            product = getattr(self, "product", None)
                            self.track.require_report(None, product.transport if product else None, local_only=True)
                        present = [a for a in external if a['status'] == 'OBSERVED'
                            and a['observation']['status'] == 'PRESENT']
                        product = getattr(self, 'product', None)
                        if any(a['operation'] in ('PR','MERGE','REPORT') for a in present):
                            from .personal_product import PersonalProduct
                            if callable(getattr(product, 'accepted_result', None)):
                                product = PersonalProduct(self, transport=product.transport)
                            else:
                                product = product or PersonalProduct(self)
                            current = product.status()
                            require(current["status"] in ("PR_DRAFT", "WAITING_HUMAN_APPROVAL", "MERGED_DELEGATED_VERIFIED", "MERGED_EXTERNALLY_VERIFIED")
                                    and not product.service.unconfirmed_contexts(), "Reobserve exact product effects before ownership release")
                        elif any(a['operation'] == 'PUSH' for a in present):
                            from .personal_publication import PersonalPublication
                            current = PersonalPublication(self, transport=product.transport if product is not None else None).status()
                            require(current["status"] in ("PUBLICATION_PRESENT", "PUBLICATION_PRESENT_GUARD_STOPPED") and current["canonical_status"] == "OBSERVED"
                                    and not current["unconfirmed_transport"], "Reobserve exact publication before ownership release")
                        self.quiescent()
                        require(all(self.workers.settled(r) for r in self.workers.records())
                                and (self.record() is None or self.record()["coordination"] is None)
                                and (self.record() is None or all(self.local_settled(a) for a in self.record()["actions"].values()))
                                and all(item["active"] is None for item in self.memory.observation()["state"]["progress_guard"]["requirements"].values()),
                                "Reconcile worker/operation intents before handoff")
                        self.close_task_clock()
                        if _next is not None:
                            self.track.require_release_destination(_next)
                        self.memory.handoff()
                        return {"status": "HANDED_OFF", "execution": "STOPPED", "authority": "REVOKED"}
                    return self._run(_work=_work, replan_code=replan_code, resolve_development=resolve_development)
                finally:
                    self.stop_workers()

        except (ADPError, OSError, ValueError, TypeError, KeyError) as error:
            try:
                if (getattr(error, "known_result", None) is None
                        and not callable(getattr(getattr(self, "product", None), "accepted_result", None))):
                    error.known_result = PersonalCoordinator.status(self)
            except (ADPError, OSError, ValueError, TypeError, KeyError):
                pass  # Unknown evidence cannot become COMPLETE.
            raise

    def stop_workers(self):
        # A foreground exit must not leave an invented background job.
        for row in self.workers.records(_observation_only=True):
            if row["phase"] == "SUBMITTED":
                observation = self.runtime.observe(row["request"]["id"])
                if observation.status == RuntimeStatus.RUNNING:
                    observation = self.runtime.cancel(row["request"]["id"])
                if observation.stopped is not True:
                    raise PersonalBlocked("WORKER_STOP_UNCONFIRMED", "Retain the original runtime evidence and reconcile its stop before any later work.")

    @historical_operation
    def status(self):
        from .personal_storage import guard_observation
        if self.personal.intent["phase"] == "PREPARED":
            raise PersonalBlocked("SETUP_INCOMPLETE", "Resume the original setup. A first claim alone cannot finish enrollment.")
        observed = self.memory.inspect()
        if observed["health"] != "SYNCED":
            return {"mode": "PERSONAL", "status": "OBSERVATION_UNAVAILABLE", "memory_health": observed["health"],
                "foreground": "UNKNOWN", "status_authority": "NO_REPLACEMENT_OR_CANCELLATION_FROM_STATUS"}
        row = self.record()
        phase = row["phase"] if row else "ENROLLED"
        decisions = []
        guards = []
        task = observed["tasks"].get(key(self.task_id))
        if task is not None:
            decisions = [self.guard._decision(identifier, observed["state"], task, item).kind
                for identifier, item in observed["state"]["progress_guard"]["requirements"].items() if key(self.task_id) in item["tasks"]]
            guards = [{"requirement": identifier, **guard_observation(item, self.clock())}
                for identifier, item in observed["state"]["progress_guard"]["requirements"].items() if key(self.task_id) in item["tasks"]]
        dispositions = {g["disposition"] for g in guards}
        status = ("OWNER_NOT_ACTIVE" if not observed["local_owner"] else "BLOCKED_PROGRESS_GUARD"
                  if any(d != DecisionKind.ALLOW for d in decisions) else phase)
        if observed["local_owner"] and dispositions and dispositions <= {"ACTIVE_RESERVATION", "NO_ACTIVE_RESERVATION"}:
            status = "ACTIVE_RESERVATION" if "ACTIVE_RESERVATION" in dispositions else status
        if self.clock() >= self.personal.plan["window"]["expires_at"] and status not in ("OWNER_NOT_ACTIVE", "BLOCKED_PROGRESS_GUARD"):
            status = "WINDOW_EXPIRED"
        from .discovery_schema import contract_changes, contract_digest
        revision = self.revision()
        records = self.workers.records()
        def sequence(worker):
            return tuple(int(n) for n in worker["assignment"]["assignment_id"].split('-')) if worker["assignment"] else (0, 0)
        records = sorted(records, key=sequence)
        by_id = {w["request"]["id"]: w for w in records}
        projected = {row[name] for name in ("original_review", "developer", "candidate", "code_review") if row and row[name] is not None}
        for later in records:
            if later["assignment"] is None:
                continue
            context = later["context"]
            projected.update(i for i in (context.get("developer"), context.get("development_attempt", {}).get("predecessor")) if i in by_id)
        native = getattr(self, "current_observation", None)
        current_issue = next((i for i in native.snapshot.issues if i.identity.issue_id == self.personal.plan["issue_id"]), None) if native else None
        try:
            last_version = contract_digest(current_issue, **self.personal.plan.get("contract_policy", {})) if current_issue else None
        except ADPError:
            last_version = None  # Required current references/governing fields are unavailable.
        try:
            admitted_version = contract_digest(self.contract_issue(), **self.personal.plan.get("contract_policy", {}))
        except ADPError:
            admitted_version = None  # The old witness may lack a newly required reference.
        current_work = {"admitted": admitted_version,
            "last_observed": last_version,
            "observed_at": native.snapshot.observed_at if native else None,
            "last_observed_state": current_issue.state if current_issue else None, "freshness": "NOT_REOBSERVED_BY_STATUS"}
        sources = {}
        workers = []
        worker_active = False
        for worker in records:
            request, retained = worker["request"], worker["observation"]
            try:
                actual = self.runtime.observe(request["id"])
            except (ADPError, OSError, ValueError, TypeError, KeyError):
                actual = None
            bound = (actual is not None and actual.request_id == request["id"] and actual.request_digest == digest(request)
                and actual.host == worker["host"] == self.runtime.host)
            assignment = task["assignments"].get(worker["assignment"]["assignment_id"]) if task and worker["assignment"] else None
            assigned = (assignment is not None and assignment["worker"] == "worker:" + request["id"]
                and assignment["generation"] == request["generation"] and assignment["source_revision"] == request["revision"])
            accounted = (assigned and retained is not None and worker["phase"] == "ACCOUNTED" and assignment["status"] == "accepted"
                and assignment["result"] == self.workers.result(worker))
            verified = False
            if (bound and retained is not None and data(actual) == retained and actual.status == RuntimeStatus.COMPLETED
                    and actual.result is not None and worker["phase"] != "SETTLED"):
                try:
                    self.workers.actual(worker, _historical=True)
                    verified = True
                except (ADPError, OSError, ValueError, TypeError, KeyError):
                    pass
            running = (observed["local_owner"] and worker["phase"] == "SUBMITTED"
                and assigned and bound and actual.status == RuntimeStatus.RUNNING and actual.stopped is False
                and assignment["status"] == "pending" and assignment["generation"] == observed["state"]["generation"]
                and task["source_revision"] == request["revision"])
            worker_active |= running
            policy = worker["context"].get("contract_policy", self.personal.admission_plan.get("contract_policy", {}))
            try:
                contract = "NOT_REOBSERVED" if current_issue is None else "APPLICABLE_TO_LAST_OBSERVATION" if not contract_changes(
                    typed(Issue, worker["context"]["original"]), current_issue, **policy) else "DIFFERENT_LAST_OBSERVED_REQUIREMENTS"
            except ADPError:
                contract = "REQUIRED_OBSERVATION_UNAVAILABLE"
            applicable_source = "HISTORICAL_SOURCE"
            if request["revision"] == revision:
                root = Path(request["workspace"])
                if root not in sources:
                    try:
                        sources[root] = (source_seal(root), admin_seal(root))
                    except (ADPError, OSError, ValueError, TypeError, KeyError):
                        sources[root] = None
                if sources[root] is None:
                    applicable_source = "UNVERIFIED_CURRENT_SOURCE"
                elif sources[root] == (worker["result_source"], worker["result_admin"]):
                    applicable_source = "EXACT_CURRENT_SOURCE"
                else:
                    applicable_source = "SOURCE_OR_ADMIN_CHANGED"
            item = observed["state"]["progress_guard"]["requirements"].get(worker["requirement"])
            if row and row["phase"] == "DEVELOP" and worker["purpose"] == "code" and retained is not None and retained["result"] in row["feedback"] and item and item["last"] and item["last"]["action"]["hypothesis"] == "worker:" + request["id"]:
                projected.add(request["id"])
            projection = "RECORDED" if request["id"] in projected else "PENDING" if accounted and worker["purpose"] in ("develop", "code") else "ROLE_SPECIFIC"
            if projection == "RECORDED" and (request["id"] not in {row[name] for name in ("original_review", "developer", "candidate", "code_review") if row and row[name] is not None}
                    or applicable_source != "EXACT_CURRENT_SOURCE" or contract == "DIFFERENT_LAST_OBSERVED_REQUIREMENTS"):
                projection = "HISTORICAL"
            if worker["purpose"] in ("develop", "code") and worker["phase"] == "ACCOUNTED" and not accounted and request["id"] not in projected:
                projection = "PENDING_RECORD_RECONCILIATION"
            if projection == "PENDING" and item and worker["guard_context"] != self.guard._context(observed["state"], task):
                projection = "PENDING_CONTEXT_RECONCILIATION"
            nonexecution = False
            settled_failure = False
            if worker["phase"] == "SETTLED":
                try:settled_failure = self.workers.settled(worker, _observed=observed, _historical=True)
                except (ADPError, OSError, ValueError, TypeError, KeyError):pass
                if settled_failure:projection = "NO_JUDGMENT_SETTLED"
            if worker["phase"] == "RETIRED":
                try:
                    nonexecution = self.workers.settled(worker, _observed=observed, _historical=True)
                except (ADPError, OSError, ValueError, TypeError, KeyError):
                    pass
            if nonexecution:
                from .execution_types import RuntimeObservation
                actual = typed(RuntimeObservation, worker["retirement"]["observed"])
                bound, projection = True, "NO_RESULT_NONEXECUTION"
            workers.append({"role": worker["purpose"], "phase": worker["phase"], "request_id": request["id"],
                "assignment": worker["assignment"]["assignment_id"] if worker["assignment"] else None,
                "iteration": (worker["guard_context"] or {}).get("iteration"),
                "work_version": worker["context"].get("work_version", "original-witness:" + digest(worker["context"]["original"])),
                "source": request["revision"], "runtime_status": str(actual.status) if bound else "UNKNOWN",
                "stopped": actual.stopped if bound else None,
                "verdict": retained["result"] if verified and not settled_failure else None,
                "retained_outcome": retained["result"]["outcome"] if retained and retained["result"] is not None else
                    worker.get("attempt", {}).get("facts", {}).get("outcome") if worker.get("attempt", {}).get("facts") else None,
                "observed_outcome": str(actual.result.outcome) if bound and actual.result is not None else None,
                "delivery_outcome": assignment["result"]["outcome"] if assigned and assignment["status"] == "accepted" else None,
                "evidence_status": "RUNTIME_VERIFIED" if verified else "RUNTIME_RECORD_CONFLICT" if bound and retained is not None and actual.status == RuntimeStatus.COMPLETED else "RETAINED_UNVERIFIED" if retained else "NOT_RECORDED",
                "accounting": "ACCOUNTED" if accounted else "SETTLED_INFRASTRUCTURE" if settled_failure else "SETTLED_NONEXECUTION" if nonexecution else "UNSETTLED", "projection": projection,
                "applicability": {"contract": contract, "source": applicable_source, "policy": "NOT_REQUALIFIED_BY_STATUS"},
                "witness": "workers/" + request["id"] + ".json", "receipt": retained["receipt"] if retained else None,
                "elapsed_seconds": retained["elapsed_seconds"] if retained else None,
                "samples": retained["samples"] if retained else None, "payload_bytes": retained["payload_bytes"] if retained else None,
                "permission_to_continue": "NOT_GRANTED_BY_RESULT"})
            if settled_failure:
                workers[-1]['settled_attempt'] = self.workers.settled_attempt(worker)
            if running and status == "ACTIVE_RESERVATION":
                status = "RUNNING"
        code_review = "NOT_RECORDED"
        if row and row["code_review"] is not None:
            reviewed = next((w for w in workers if w["request_id"] == row["code_review"]), None)
            code_review = "RETAINED_EXACT_SOURCE" if reviewed and reviewed["role"] == "code" and reviewed["evidence_status"] == "RUNTIME_VERIFIED" and reviewed["accounting"] == "ACCOUNTED" and reviewed["applicability"]["source"] == "EXACT_CURRENT_SOURCE" and reviewed["verdict"]["outcome"] == "PASS" and reviewed["verdict"]["approved"] is True and reviewed["verdict"]["criteria"] == ["code"] else "HISTORICAL_OR_UNVERIFIED"
        if phase == "LOCAL_DRAFT_CODE_REVIEWED" and code_review != "RETAINED_EXACT_SOURCE" and status == phase:
            status = "BLOCKED_CODE_REVIEW"
        if row and row.get("disposition") is not None and status in (phase, 'WINDOW_EXPIRED'):
            status = row["disposition"]["kind"]
        effects = [{"identity": identifier, "operation": action["operation"], "canonical_status": action["status"], "source": action["revision"],
            "observation_status": action["observation"]["status"] if action["observation"] else None,
            "settlement": "SETTLED" if self.guard.settled_action(action) else "UNSETTLED",
            "current_native": "NOT_REOBSERVED_BY_STATUS", "permission_to_continue": "NOT_GRANTED_BY_RESULT"}
            for identifier, action in observed["state"]["execution"]["actions"].items() if action["task_key"] == key(self.task_id)]
        native_blockers = []
        if current_issue is not None:
            if current_issue.state != "open":
                native_blockers.append("CURRENT_TASK_CLOSED")
            if self.track is not None:
                from .discovery import selected_member
                if selected_member(self.track.selection, current_issue) is not True or current_issue.identity in self.track.selection.context:
                    native_blockers.append("CURRENT_TASK_REMOVED_FROM_SELECTION")
            if current_work["last_observed"] is None:
                native_blockers.append("REQUIRED_TASK_OBSERVATION_INCOMPLETE")
            elif current_work["admitted"] is None:
                native_blockers.append("CURRENT_CONTRACT_REASSESSMENT_REQUIRED")
            elif current_work["admitted"] != current_work["last_observed"]:
                native_blockers.append("WORK_CONTRACT_CHANGED")
        if row and row["generation"] != observed["state"]["generation"]:
            native_blockers.append("OWNING_GENERATION_CHANGED")
        if not self.episode and observed["state"]["execution"].get("personal_grant") != self.personal.grant:
            native_blockers.append("EXECUTION_GRANT_SUPERSEDED")
        if self.personal.admission_plan["schema_version"] != 3:
            native_blockers.append("FRESH_ENROLLMENT_REQUIRED")
        if status == phase and native_blockers:
            status = native_blockers[0]
        permission = {"status": "NOT_GRANTED_BY_STATUS", "blocker": None if status == phase else status,
            "native_blockers": native_blockers,
            "next_action": "RECONCILE_ORIGINAL_RESULT" if any(w["projection"].startswith("PENDING") for w in workers)
                else "REASSESS_CURRENT_REQUIREMENTS" if any(w["applicability"]["contract"] == "DIFFERENT_LAST_OBSERVED_REQUIREMENTS" for w in workers)
                else "RECONCILE_ORIGINAL_EFFECT" if any(e["settlement"] == "UNSETTLED" for e in effects)
                else "WAIT_FOR_ORIGINAL_WORKER" if worker_active
                else "OBSERVE_ORIGINAL_REPORT" if any(e["operation"] == "REPORT" for e in effects)
                else "SETTLE_OR_CANCEL_OWNING_ATTEMPT" if any(b in native_blockers for b in ("CURRENT_TASK_CLOSED", "CURRENT_TASK_REMOVED_FROM_SELECTION"))
                else "PROPOSE_CURRENT_NEXT" if status in ('CANCELLED', 'SUPERSEDED') and self.track is not None
                else "RETAIN_STOPPED_WORK; OPERATOR_DECISION_REQUIRED" if status in ('CANCELLED', 'SUPERSEDED')
                else "OBSERVE_CURRENT_ACTION_BOUNDARY" if status == phase else "RESOLVE_CURRENT_BLOCKER"}
        task = observed['tasks'].get(key(self.task_id))
        clock = task.get("execution_clock") if task else None
        last_charge = clock["last"] if clock else None
        charge = ({"committed_ms": clock["charged_ms"], "sequence": clock["sequence"],
            "reset_checkpoint": (clock.get("reset") or {}).get("checkpoint"),
            "interval": "UNSETTLED" if clock["open"] else "NO_OPEN_INTERVAL",
            "last_basis": last_charge.get("basis", "MONOTONIC") if last_charge else None} if clock else None)
        remaining = self.guard.remaining(observed['state'], task) if task is not None else {'task_ms':None, 'task_clock':'NOT_ADMITTED'}
        remaining['checks'] = max(0, self.personal.plan['window']['maximum_check_observations'] - (row['observations'] if row else 0))
        remaining['roles'] = None
        if all(w['accounting'] in ('ACCOUNTED', 'SETTLED_INFRASTRUCTURE', 'SETTLED_NONEXECUTION') for w in workers):
            usage = self.workers.role_usage(_observed=observed, _historical=True)
            remaining['roles'] = {name:max(0,self.personal.plan['window'][name] - used) for name,used in usage.items()}
        next_decision = None
        if worker_active:
            next_decision = "WAIT_FOR_SAME_INVOCATION"
        elif status == "LOCAL_DRAFT_CODE_REVIEWED" and permission["next_action"] == "OBSERVE_CURRENT_ACTION_BOUNDARY":
            next_decision = self.reviewed_source_step(observed["state"]["execution"]["actions"], revision)
        self.memory._view_boundary(observed)  # Close after every original-fact read.
        return {"mode": "PERSONAL", "status": status, "phase": phase, "progress_guard": decisions, "guard_observations": guards,
            "foreground": "WORKER_ACTIVE" if worker_active else "UNKNOWN", "next_decision": next_decision,
            "code_review": code_review, "remote_scope": "NOT_REOBSERVED_BY_STATUS",
            "repository_id": self.personal.repository_id, "issue": self.personal.plan["issue"],
            "local_owner": observed["local_owner"], "generation": observed["state"]["generation"],
            "memory_health": observed["health"], "revision": self.revision(),
            "memory_checkpoint": observed["checkpoint"], "observation_scope": "COHERENT_COMMITTED_M1_NOT_REMOTE_READINESS",
            "workers": workers, "effects": effects, "work_contract": current_work, "permission": permission,
            "remaining": remaining, "task_charge": charge,
            "status_authority": "OBSERVATION_ONLY_NO_REPLACEMENT_OR_CANCELLATION",
            "check_policy": {"admitted_ci": "REQUIRED" if github_ci_required(self.personal.plan) else "NOT_REQUIRED",
                "required_names": self.personal.plan["required_check_names"], "current_native": "NOT_REOBSERVED_BY_STATUS"},
            "check_results": row["gates"] if row else [], "product_acceptance": "NOT_ACCEPTED",
            "external_operations": "NOT_DELEGATED", "merge": "MANUAL",
            "expires_at": self.personal.plan["window"]["expires_at"],
            "disposition": row.get('disposition') if row else None, "runtime_qualification": "NOTRUN"}
