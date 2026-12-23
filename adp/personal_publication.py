"""One separately approved personal feature publication through accepted M7.

This does not create PRs, accept products, merge, report or admit another issue.
It uses real canonical M5 actions, M1 ownership, M2 and the original GitHub CAS.
"""
from __future__ import annotations

from dataclasses import replace
from contextlib import contextmanager
from pathlib import Path
import re
import secrets

from .personal_read_frame import qualified as historical_operation
from .config import Config
from .discovery_github import GitHubDiscoveryAdapter
from .discovery_schema import digest, typed
from .errors import ADPError
from .enrollment import local_checkout
from .execution_memory import ExecutionJournal, invocation_lock
from .execution_ports import UnconfirmedValidation
from .execution_types import ExternalObservation
from .execution_policy import ReservedSafety
from .guard import ProgressGuard
from .guard_types import Action, ActionKind, Attestation, DecisionKind, Observation, Outcome, Permit, Requirement, data
from .network_git import GitHubCAS, GitHubGitExecutionPort, GitHubPolicyAdapter, GitHubTarget
from .personal_git import administration
from .personal_enrollment import governance
from .personal_github import owned_repository
from .personal_network import PersonalDiscoveryRead, PersonalGitHubTransport
from .personal_storage import LIMIT, PersonalBlocked, create_private, read_private
from .policy import PolicyProvider
from .policy_types import Authorization, Effect, Operation, Permission, Plan, Protection, Qualifications, RepositorySnapshot, Request, Rules, SourceClaim, SourceKind, Task
from .schema import encode, fields, key, require
from .storage import atomic
from .runtime_limits import (authorize_consent_window, check_consent_window, check_observation, BudgetRefusal,
    bind_consent, causal_details, consent_limits, measured, network_operation, reached,
    authorization_require, authorization_phase, retain_transport_hazard)
from .github_rules import PLAN_ASSENT
from .personal_rules import enrollment_rules

WARRANT = "No repository rename, transfer, name reuse or credential-scope changes during this finite publication window."
POLICY_ASSENT = "I reviewed the supplied current project governance: this exact feature publication is permitted and has no unmet or unrepresented prepublication condition."
TOKEN = re.compile(r"publish[12]\.([0-9]{1,12})\.([0-9]{1,12})\.([0-9a-f]{32})\.([0-9a-f]{64})\Z")
DECISION = re.compile(r"publish3\.[0-9a-f]{64}\Z")


def decision_token(view, binding, *, prefix='publish3'):
    """Existing publication operands, independent of machine time/checkpoints."""
    material = {k:v for k,v in view.items() if k not in ('checkpoint','issued_at','expires_at','nonce')}
    return prefix + '.' + digest({'view':material,'private_credential':binding})


def read_originals(read, repository_id, name, bases, *, clock, request_limit, _issues=None, _snapshots=None, contract_policy=None, required_fields=()):
    """Existing stable bounded native original read; never a complete inventory."""
    require(type(bases) is tuple and 1 <= len(bases) <= 8 and len(set(bases)) == len(bases), "Bounded unique task operands required")
    observer = GitHubDiscoveryAdapter(name, read,
        max_requests=request_limit, clock=clock, task=int(bases[0].rsplit("/", 1)[1]))
    observer._halt, observer._requests, observer._coverage_items, observer._now = False, 0, [], clock()
    from .discovery_types import Repository
    repo = Repository(repository_id, observer.name, "https://github.com/" + observer.name, None, None, None)
    contracts, primary_prefix, unneeded_comments = {}, None, set()
    page_causes = {}
    required_metadata = ({"labels"} if (contract_policy or {}).get("governing_labels") else set()) | (
        {"assignees"} if (contract_policy or {}).get("governing_assignees") else set())

    def incomplete_coverage(skipped_comments=None):
        return next((item for item in observer._coverage_items if item.status != "COMPLETE"
            and not (item.status == "NOTRUN" and (item.name == skipped_comments or item.name in unneeded_comments))
            and (":metadata:" not in item.name or item.name.rsplit(":", 1)[1] in required_metadata
                or primary_prefix is not None and item.name.startswith(primary_prefix)
                and item.name.rsplit(":", 1)[1] in required_fields)), None)

    def coverage_refusal(item, later=None):
        cause = page_causes.get(item)
        if later is not None:
            details = retain_transport_hazard(dict(cause or ()), later, fenced=isinstance(later, UnconfirmedValidation))
            cause = tuple(details.items()) if details else None
        return PersonalBlocked("REQUIRED_ISSUE_OBSERVATION_INCOMPLETE", "Required native observation " + item.name +
            " is " + item.status + "; resolve pagination, access or relevant drift before dispatch.", cause=cause)

    @contextmanager
    def required_read(skipped_comments=None):
        # A later read or admission refusal cannot displace the earlier incomplete coverage.
        incomplete = incomplete_coverage(skipped_comments)
        try:
            yield
        except ADPError as error:
            if isinstance(error, (BudgetRefusal, UnconfirmedValidation)) or getattr(error, "required_observation", False) is True:
                if incomplete is not None:
                    raise coverage_refusal(incomplete, error) from None
            raise

    for index, base in enumerate(bases):
        try:
            with required_read():
                row = observer._one(base, "original-before:" + str(index), required_cause=True, require_body=True,
                    issue_check=("ISSUE_OPENING_READ", None))
            issue = observer._issue(row, repo, required_cause=True, page_causes=page_causes, required_read=required_read)
        except ADPError as error:
            if getattr(error, "reason", None) is not None:
                raise  # Keep actual budget, attributed transport or domain refusal.
            raise PersonalBlocked("REQUIRED_ISSUE_OBSERVATION_UNVERIFIED",
                "Resolve the required original Issue observation before dispatch.", cause=error) from None
        require(issue.number == int(base.rsplit("/", 1)[1]), "Original Issue identity differs from its route")
        if index == 0:
            from .discovery_schema import key as issue_key
            primary_prefix = "issue:" + issue_key(issue.identity) + ":"
        if _issues is not None:
            _issues.append(issue)
        from .discovery_schema import contract_digest, referenced_decisions, key as issue_key
        if not any(r[0].startswith(issue.url + "#issuecomment-") for r in referenced_decisions(issue)):
            unneeded_comments.add("issue:" + issue_key(issue.identity) + ":comments")
        contracts[issue.url] = {"identity": data(issue.identity), "contract": contract_digest(issue, **(contract_policy or {})), "state": issue.state}
    incomplete = incomplete_coverage()
    if incomplete is not None:
        raise coverage_refusal(incomplete)
    if _snapshots is not None:
        from .discovery_types import Snapshot
        _snapshots.append(Snapshot(repo, tuple(_issues), (), tuple(observer._coverage_items), observer._now))
    return contracts



class PersonalPublication:
    def qualify_accounting(self, state, task):
        return self.c.authority.qualify_accounting(state, task)

    def fence_accounting(self):
        return self.c.authority.fence_accounting()

    def __init__(self, coordinator, *, transport=None):
        self.c, self.personal = coordinator, coordinator.personal
        self.clock = coordinator.clock
        p = self.personal.plan
        self.target = GitHubTarget(self.personal.repository_id, p["repository"]["node_id"],
            p["repository"]["database_id"], *p["repository"]["name"].split("/"), p["feature"]["branch"])
        self.journal = ExecutionJournal(self.c.memory, clock=self.clock)
        self.path = self.personal.state / "publication.json"
        self.evidence = self.personal.state / "publication-evidence"
        self._dispatching = False
        self._write_basis = None
        self._current = None
        self.transport = transport or PersonalGitHubTransport(self.target,
            protected_roots=(self.personal.feature, Path(p["checkout"]["path"]), self.personal.directory, Path(__file__).resolve().parents[1]),
            authorize_write=self.write_authorized)
        self.service = GitHubCAS(self.target, self.transport, personal=True, clock=self.clock)
        self.service.personal_context = (p["repository"], p["owner"])
        self.service.bind_control(self.c.memory.control)
        self.read = PersonalDiscoveryRead(self.service)
        self.c.transport = self.read
        self.guard = ProgressGuard(self.c.memory, authority=self, clock=self.clock)
        self.specification = Requirement(self.c.task_id, "personal-publication", ("published",))
        self.cfg = Config.discover(self.personal.feature, remote=p["checkout"]["remote"], repository_id=self.personal.repository_id)
        self.port = GitHubGitExecutionPort(self.cfg, self.service, self.journal,
            bound_git_directory=Path(administration(self.personal.feature)["directory"]["path"]))
        self.c.publication = self  # Existing admitted port, never an ALLOW or stored snapshot.

    @staticmethod
    def retained_record(c, *, _observed=None, _path=None):
        path = c.personal.state/'publication.json' if _path is None else _path
        observed = _observed if _observed is not None else c.memory.observation()
        journal = ExecutionJournal(c.memory, clock=c.clock)
        actions = observed['state']['execution']['actions']
        row = read_private(path, optional=True)
        if row is None:
            require(not any(a["task_key"] == key(c.task_id) and a["operation"] == Operation.PUSH
                for a in actions.values()),
                "Missing personal publication history cannot authorize a replacement effect")
            return None
        fields(row, "schema_version view approval credential_binding action_id requirement reservation pending_observation")
        require(type(row["schema_version"]) is int and row["schema_version"] == (2 if c.episode else 1)
                and ExecutionJournal.effect_identity(actions,
                    row['action_id'], digest({'personal-publication':row['view']}))
                and row["view"]["setup_approval"] == c.personal.intent["approval"]
                and row["view"]["generation"] == observed["state"]["generation"],
                "Publication identity, consent or ownership changed")
        view = row["view"]
        require(view.get("plan_policy") is None or view.get("plan_disabled_rules_assent") == PLAN_ASSENT,
                "Exact personal plan-disabled publication warrant is missing")
        require(view["administrative_quiescence_warrant"] == WARRANT and view["project_policy_assent"] == POLICY_ASSENT
                and view["operation"] == "PUSH" and view["force"] is False
                and row["approval"] == (decision_token(view, row['credential_binding'])
                    if c.recoverable() and DECISION.fullmatch(row['approval']) else
                    ".".join(("publish" + str(row["schema_version"]), str(view["issued_at"]), str(view["expires_at"]), view["nonce"],
                    digest({"view": view, "private_credential": row["credential_binding"]})))),
                "Retained publication consent was altered")
        action = actions.get(row['action_id'])
        if action is None:
            require(row['pending_observation'] is None and journal.unclaimed_effect(row['action_id']),
                'Undeclared publication has contradictory native ownership')
            if c.recoverable() and path == c.personal.state/'publication.json' and row['action_id'] == digest({'personal-publication':view}):
                task = observed['tasks'][key(c.task_id)]
                require(view['revision'] == task['source_revision'] and not any(
                    a['task_key'] == task['key'] and a['operation'] == Operation.PUSH for a in actions.values()),
                    'Initial publication contradicts the original task history')
                requirement = c.guard._registered(observed['state'],task,
                    Requirement(c.task_id,'personal-publication',('published',)))
                require(row['requirement'] in (None,requirement), 'Original publication requirement differs')
                if requirement is not None:
                    item = c.guard._get(observed['state'],task,requirement)
                    require(item['active'] is None and item['last'] is None and item['sequence'] == 0
                        and item['mode'] == 'normal', 'Initial publication was already admitted')
                reservation = row['reservation']
                if reservation is not None:
                    fields(reservation,'context sequence action permit')
                    require(requirement is not None and row['requirement'] == requirement
                        and reservation['permit'] is None and reservation['sequence'] == item['sequence']
                        and reservation['context'] == c.guard._context(observed['state'],task),
                        'Original unadmitted publication descriptor differs')
                    typed(Action,reservation['action'])
        elif action.get('effect',{}).get('permit','absent') is None:
            seed = action['effect']['seed']; reservation = row['reservation']
            require(reservation is not None and row['requirement'] == seed['requirement']
                and all(reservation[n] == seed[n] for n in ('context','sequence','action'))
                and reservation['permit'] is None, 'Original unadmitted publication seed differs')
        return row

    def record(self, *, _observed=None, _path=None):
        return self.retained_record(self.c, _observed=_observed, _path=self.path if _path is None else _path)

    @contextmanager
    def current_admission(self):
        require(self._current is None, 'Publication admission is already owned')
        try:
            yield
        finally:
            self._current = None

    def admitted_window(self):
        return self._current

    def window(self, row):
        # A current invocation never rewrites the original human/effect identity.
        return self._current if self._current is not None else row['view']

    def prepare_clock(self):
        return self.c.prepare_task_clock()

    def save(self, row):
        from .personal_read_frame import forbid_writes
        forbid_writes()
        create_private(self.personal.state)
        atomic(self.path, encode(row, LIMIT))

    def admit_task(self, execution, task_key, task):
        existing = execution["tasks"].get(task_key)
        require(existing is None or existing == task, "Canonical publication task differs")
        execution["tasks"][task_key] = task

    def checkout(self):
        self.c.check_administration(self.c.record())
        from .enrollment import local_checkout
        from .personal_enrollment import governance
        p = self.personal.plan
        expected = dict(p["checkout"])
        if not p["feature"]["prepare"]:
            expected["head"] = self.c.revision()
        require(local_checkout(Path(expected["path"]), expected["remote"]) == expected
                and digest(governance(Path(expected["path"]))) == p["governance_digest"],
                "Original checkout, source or committed governance changed")

    @measured("publication.local")
    def local(self, *, _history_capture=None, _qualification=None):
        self.c.live()
        self.checkout()
        self.c.workers.fence()
        require(self.c.record()["phase"] == "LOCAL_DRAFT_CODE_REVIEWED" and self.c.record()["coordination"] is None,
                "Finish the actual reviewed local draft and reconcile its original guard work")
        review_binding = self.review_binding()
        self.c.original_approval()
        self.c.verify_local_review()
        require(self.review_binding() == review_binding, "Canonical review evidence changed during genuine verification")
        observations = self.original(_capture=_qualification)
        self.c.live(_history_capture=_history_capture) if _history_capture is not None else self.c.live()
        return observations, review_binding

    def original(self, *, _capture=None, _qualified=None, _dispatch=False):
        """Recheck the admitted task; legacy dependency entries stay frozen."""
        p, issues = self.personal.plan, []
        observations = self.current_original(_issues=issues, _dispatch=_dispatch)
        selected = [i for i in issues if i.identity.issue_id == p["issue_id"]]
        require(len(selected) == 1 and self.c.original_matches(selected[0], allow_closed=True),
                "Original scope or native dependencies changed")
        if self.c.track is None:
            require(not p["native_prerequisites"], "Native prerequisites need actual accepted completion")
        # H10 included predecessor observations in consent and logical identity.
        # Authenticate those bytes through record(), retain them as provenance,
        # and replace only the selected operand with its fresh observation.
        retained = self.record()
        if retained is not None:
            frozen = retained["view"]["original_observation"]
            require(set(observations) <= set(frozen), "Selected publication operand changed")
            observations = {**frozen, **observations}
        if _qualified is not None:
            require(observations == _qualified["observations"], "Original-ticket scope or native evidence changed")
        identity = None
        if _capture is not None:
            repo = {}
            owner = owned_repository(self.read, p["repository"]["name"], self.personal.repository_id, _repository=repo)
            identity = repo, owner
        require([enrollment_rules(self.read, p["repository"], p["owner"], item["ref"].removeprefix("refs/heads/"), _identity=identity)
                 for item in p["branch_rules"]] == p["branch_rules"], "Original branch requirements changed")
        if _capture is not None:
            _capture.update(identity=identity, observations=observations, issues=issues)
        return observations

    def review_binding(self, *, _observed=None):
        """Current canonical evidence sealed by full genuine batch review.

        Recompare per object; this is not a new approval or a substitute for
        runtime verification at cold entry and immutable handoff.
        """
        observed = _observed if _observed is not None else self.c.memory.observation()
        require(observed["health"] == "SYNCED" and observed["local_owner"], "Current review owner is required")
        state, task = observed["state"], observed["tasks"][key(self.c.task_id)]
        row, reviews, workers = self.c.record(), {}, self.c.workers.records()
        require(task["source_revision"] == row["revision"], "Canonical reviewed source changed")
        for name, purpose in (("original_review", "original"), ("code_review", "code")):
            worker = self.c.worker(row[name], _records=workers)
            assignment = task["assignments"].get(worker["assignment"]["assignment_id"])
            require(worker["purpose"] == purpose and worker["phase"] == "ACCOUNTED" and assignment is not None
                    and assignment["status"] == "accepted" and assignment["worker"] == "worker:" + row[name]
                    and assignment["generation"] == worker["request"]["generation"] == state["generation"]
                    and assignment["source_revision"] == worker["request"]["revision"]
                    and assignment["result"] == self.c.workers.result(worker), "Canonical independent review assignment changed")
            item = state["progress_guard"]["requirements"][worker["requirement"]]
            require(self.c.guard._decision(worker["requirement"], state, task, item).kind == DecisionKind.ALLOW,
                    "Original or code review guard is no longer allowed")
            if purpose == "code":
                require(worker["request"]["revision"] == task["source_revision"], "Independent code review SHA differs")
                require(item["approval"] is not None and item["approval"]["context"] == self.c.guard._context(state, task),
                        "Current canonical code approval is missing")
            reviews[purpose] = {"assignment": assignment, "guard": item}
        binding = {"reviews": reviews, "revision": task["source_revision"], "iteration": task["iteration"],
            "generation": state["generation"], "epoch": state["progress_guard"]["task_epochs"][task["key"]]}
        if self.c.episode:
            # This seals provenance only. Full live original/code approval is
            # checked at the batch boundaries; do not recursively reauthorize
            # it inside every per-object metadata projection.
            binding["source_origin"] = self.c.source_origin(historical=True)
        return digest(binding)

    def original_bases(self):
        return (self.target.api + "/issues/" + str(self.personal.plan["issue"]),)

    @measured("publication.current_original")
    def current_original(self, *, _issues=None, _dispatch=False):
        bases = self.original_bases()
        issues = [] if _issues is None else _issues
        snapshots = []
        result = read_originals(self.read, self.personal.repository_id, self.personal.plan["repository"]["name"], bases,
            clock=self.clock, request_limit=self.service.limits.request_limit, _issues=issues, _snapshots=snapshots,
            contract_policy=self.personal.plan.get("contract_policy"),
            required_fields=(("milestone",) if _dispatch and self.c.track and self.c.track.selection.milestone is not None else ()) +
                (("labels",) if _dispatch and self.c.track and self.c.track.selection.labels else ()))
        self.last_original_issues = tuple(issues)
        self.last_original_snapshot = snapshots[0]
        return result

    def require_current_dispatch(self):
        from .discovery import selected_member
        chosen = next(i for i in self.last_original_issues if i.number == self.personal.plan["issue"])
        self.c.original_matches(chosen)
        self.c.selected_readiness(self.last_original_snapshot, chosen, admitted=True)
        if self.c.track is not None and (selected_member(self.c.track.selection, chosen) is not True
                or chosen.identity in self.c.track.selection.context):
            raise PersonalBlocked("CURRENT_TASK_REMOVED_FROM_SELECTION", "No new dispatch after membership changes; original settlement remains separate.")
        require(self.c.record() is None or "disposition" not in self.c.record(), "The owning attempt was explicitly cancelled/superseded")

    def remote(self, *, _identity=None):
        p = self.personal.plan
        if _identity is None:
            repo = {}
            owner = owned_repository(self.read, p["repository"]["name"], self.personal.repository_id, _repository=repo)
        else:
            repo, owner = _identity
        require(owner == p["owner"] and owner["push_access"] is True
                and repo.get("node_id") == self.target.node_id
                and repo.get("default_branch") == p["repository"]["default_branch"]
                and self.target.branch != repo["default_branch"], "Current owner, permission, identity or default branch differs")
        try:
            retained = self.record()
            self.service.personal_policy_binding = ((retained["view"].get("plan_policy"),) if retained is not None else None)
            return self.service.inspect_ref(writable=True, _identity=(repo, owner))
        except BudgetRefusal:
            raise
        except (ADPError, OSError) as error:
            raise PersonalBlocked("FEATURE_POLICY_UNVERIFIED",
                "Verify current owner/admin access, exact feature ref and protections. A private plan-disabled fallback requires supported unprotected branch evidence, exact classic-plan evidence and separate operation assent. Other unknown or constrained refs remain blocked; never retry an uncertain write.", cause=error) from None

    @network_operation("publication.proposed")
    @historical_operation
    def proposed(self, approved=None, *, _qualification=None, _checkpoint=None):
        now = self.clock()
        durable = self.c.recoverable() and (approved is None or DECISION.fullmatch(approved or '') is not None)
        renewed = durable and self.c.renewable_operation() and now >= self.personal.plan["window"]["expires_at"]
        if approved is None or durable:
            issued, expires, nonce = now, self.c.operation_expiry(now, durable=durable), secrets.token_hex(16)
        else:
            match = TOKEN.fullmatch(approved or "")
            require(match is not None, "Use the separate exact publication approval")
            issued, expires, nonce = int(match[1]), int(match[2]), match[3]
        require(0 <= issued <= now < expires and 0 < expires - issued <= 300
                and (renewed or expires <= self.personal.plan["window"]["expires_at"]), "Original publication window is expired or invalid")
        bind_consent({"runtime_limits": self.service.limits.values(), "expires_at": expires}, now)
        with self.service.bounded(), self.c.operation_validation({"issued_at": issued, "expires_at": expires}, after_expiry=renewed):
            capture = {} if self.c.episode else None
            qualification = {} if _qualification is None else _qualification
            original_observation, review_binding = self.local(_history_capture=capture, _qualification=qualification)
            old = self.remote(_identity=qualification["identity"])
            if old is not None:
                require(self.port._value("--no-replace-objects", "merge-base", old, self.c.revision()) == old,
                        "Unknown or non-fast-forward feature ancestry; no fetch/force fallback")
            state = self.c.memory.observation()
            row = self.c.record()
            review = self.c.worker(row["code_review"])
            view = {"mode": "PERSONAL_PUBLICATION", "repository": self.personal.plan["repository"],
                "account_id": self.personal.plan["owner"]["account_id"], "issue": self.personal.plan["issue"],
                "issue_id": self.personal.plan["issue_id"], "original_digest": self.personal.plan["original_digest"],
                "original_observation": original_observation,
                "canonical_review_binding": review_binding,
                "setup_approval": self.personal.intent["approval"], "checkpoint": _checkpoint or state["checkpoint"],
                "generation": state["state"]["generation"], "source_ref": self.target.ref,
                "revision": self.c.revision(), "tree": self.port._value("rev-parse", "HEAD^{tree}"),
                "expected_old": old, "absence": "VERIFIED" if old is None else "NOT_APPLICABLE",
                "review_request": row["code_review"], "review_receipt_digest": digest(review["observation"]["receipt"]),
                "worker_inventory": digest(self.c.workers.records()), "administration": digest(administration(self.personal.feature)),
                "governance": self.personal.plan["governance"], "governance_digest": self.personal.plan["governance_digest"],
                "project_check_dispositions": row["gates"], "project_policy_assent": POLICY_ASSENT,
                "credential_source": "STORED_GH_GITHUB_COM_NORMAL_OPERATOR", "credential_confinement": "OPERATOR_QUIESCENCE_ASSUMPTION",
                "credential_provenance": self.transport.credential_provenance,
                "administrative_quiescence_warrant": WARRANT, "operation": "PUSH", "force": False,
                "dispatch_seconds": self.service.limits.operation_timeout_seconds,
                "maximum_requests": self.service.limits.request_limit,
                "runtime_limits": self.service.limits.values(), "issued_at": issued, "expires_at": expires,
                "nonce": nonce, "product_acceptance": "NOT_ACCEPTED", "other_external_rights": "NOT_DELEGATED"}
            if self.service.personal_policy is not None:
                view.update(plan_policy=self.service.personal_policy, plan_disabled_rules_assent=PLAN_ASSENT)
            if capture is not None:
                from .personal_episode import same_observation
                from .personal_history import _reader_binding
                same_observation(capture["subject"], state)
                view.update(_reader_binding(capture))
            binding = self.transport.credential_binding
            token = (decision_token(view, binding) if durable else
                ".".join(("publish2" if self.c.episode else "publish1", str(issued), str(expires), nonce, digest({"view": view, "private_credential": binding}))))
            require(self.clock() < expires, "Publication window expired during observations")
            return view, token, binding

    @network_operation("publication.preview")
    @historical_operation
    def preview(self, *, _lease=None):
        if self.c.recoverable():
            with invocation_lock(self.c.memory.control, memory=self.c.memory, lease=_lease) as lease, \
                    self.c.task_clock_boundary(lease, nested=_lease is not None):
                retained = self.record()
                if retained is not None:
                    action = self.journal.inspect()['state']['execution']['actions'].get(retained['action_id'])
                    if action is not None and not (self.journal.retired_effect(retained['action_id'], self.guard)
                            or action.get('effect',{}).get('permit') is None and self.guard.settled_action(action)):
                        return dict(status='PUBLICATION_INTENT_EXISTS', approval=None,
                            result=dict(action=retained['action_id'], next='RECONCILE_ORIGINAL', execution='NOT_AUTHORIZED'))
                self.c.quiescent()
                self.prepare_clock()
                view, token, binding = self.proposed()
                if retained is not None:
                    require(token == decision_token(retained['view'], retained['credential_binding']),
                        'Current publication material differs from the original logical step')
                return dict(status='PUBLICATION_PROPOSED', result=view, approval=token)
        if self.record() is not None:
            return {"status": "PUBLICATION_INTENT_EXISTS", "result": self.status(), "approval": None}
        view, token, _ = self.proposed()
        return {"status": "PUBLICATION_PROPOSED", "result": view, "approval": token}

    @measured("publication.live")
    @historical_operation
    def live(self, *, review=True, _capture=None):
        from .personal_read_frame import forbid_writes, publication_live
        if not review:
            forbid_writes()  # The per-object mutation fence is never framed.
        elif self.c.episode:
            return publication_live(self, _capture=_capture)
        return self._live_current(review=review)

    def _live_current(self, *, review=True):
        # One actual fresh observation per call, never retained across objects
        # or callbacks. c.live performs its full current M1/consent checks;
        # generation and review seals refer to that same observed checkpoint.
        capture = {} if self.c.episode else None
        observed = self.c.live(_history_capture=capture) if capture is not None else self.c.live()
        row = self.record(_observed=observed)
        require(row is not None, "Exact publication consent is missing")
        view = row["view"]
        if capture is not None:
            from .personal_history import _reader_binding
            require(row["schema_version"] == 2 and all(view.get(k) == v for k, v in _reader_binding(capture).items()),
                    "Legacy or changed accounting writer; observe original effect only")
        window = self.window(row)
        bind_consent(window, self.clock())
        require(window["issued_at"] <= self.clock() < window["expires_at"]
                and view["revision"] == self.c.revision()
                and view["source_ref"] == "refs/heads/" + self.personal.plan["feature"]["branch"]
                and self.review_binding(_observed=observed) == view["canonical_review_binding"]
                and self.transport.credential_binding == row["credential_binding"], "Publication source, review, credential or finite consent changed")
        return row

    @measured("publication.write_authorized")
    @check_observation("PUBLICATION_AUTHORIZATION", final=True)
    def write_authorized(self):
        from .personal_read_frame import forbid_writes
        forbid_writes()
        from .personal_read_frame import _CURRENT, _identity
        from .personal_episode import same_observation
        basis = self._write_basis
        authorization_require(self._dispatching and basis is not None
                and basis["service"] is self.service and basis["transport"] is self.transport
                and self.service.target == self.target == basis["target"] and self.port.service is self.service,
                "Exact invocation-local publication subject required", "INVOCATION")
        if self.c.episode:
            authorization_require(_CURRENT.get() is not None and _CURRENT.get() is basis["invocation"]
                    and _identity(self.c) == basis["identity"], "Historical invocation identity changed", "HISTORY_IDENTITY")
        row = basis["consent"]
        with authorization_phase("PRIVATE_INTENT"):
            authorization_require(read_private(self.path) == row, "Current publication intent changed", "PRIVATE_INTENT")
        with authorization_phase("SUBMITTED_CLAIM"):
            claim = read_private(self.port._claim_path(row["action_id"]))
        with authorization_phase("CREDENTIAL_BINDING"):
            binding = self.transport.credential_binding
        if self.c.episode:
            with authorization_phase("CONSENT_VALIDITY", clock="CONSENT_UTC"):
                self.c.episode_fence()
        with authorization_phase("CANONICAL_SUBJECT"):
            observed = self.c.memory.observation()  # One late actual canonical observation.
            same_observation(basis["subject"], observed, authorization=True)
        with authorization_phase("SUBMITTED_CLAIM"):
            task = observed["tasks"][key(self.c.task_id)]
            item = self.guard._get(observed["state"], task, row["requirement"])
            permit = typed(Permit, row["reservation"]["permit"])
            active = self.guard._active(observed["state"], task, item, permit.token)
            action = observed["state"]["execution"]["actions"].get(row["action_id"])
        authorization_require(action is not None and action["status"] == "SUBMITTED" and action["operation"] == Operation.PUSH
                and permit.decision.baseline.requirement_id == row["requirement"]
                and active["context"] == row["reservation"]["context"] and active["action"] == row["reservation"]["action"]
                and item["mode"] in ("normal", "running")
                and claim == self.port._claim(row["action_id"], action),
                "Current submitted intent, claim or original M2 reservation changed", "SUBMITTED_CLAIM", clock="CONSENT_UTC")
        # _request already owns this exact hazard; _check_stop here would
        # reject its own in-flight marker. Never remove or relabel it.
        authorization_require(self.service._live_unknown is True and read_private(self.service._hazard_path()) ==
                self.service.request_marker(), "Current request stop boundary changed", "REQUEST_BOUNDARY")
        budget = self.service._budget.get()
        authorization_require(budget is basis["budget"] and budget.end <= basis["caps"][0]
                and budget.request_seconds <= basis["caps"][1] and budget.maximum_calls <= basis["caps"][2],
                "Original request/operation budget changed", "RESOURCE_BINDING", clock="OPERATION_MONOTONIC")
        authorization_require(binding == row["credential_binding"], "Publication credential changed", "CREDENTIAL_BINDING")
        now = self.guard._now()
        if 'lineage' in active:
            remaining = min(self.guard._attempt_remaining(active['dispatch_clock'] or active['preparation_clock']),
                self.guard._task_remaining(task,require_active=True)) / 1000
            budget.tighten(seconds=remaining)
        window = self.window(row)
        now = authorize_consent_window(window, self.clock, "publication_write")
        budget.tighten(seconds=window["expires_at"] - now)
        authorization_require('lineage' in active or active["started"] <= now < active["deadline"],
                "Publication permit expired", "CONSENT_VALIDITY", clock="CONSENT_UTC")
        budget.check()
        return True

    def validate_dispatch(self, *, _entry=None):
        row = self.record()
        budget = self.service._budget.get()
        require(type(_entry) is tuple and len(_entry) == 7 and _entry[0] is budget
                and _entry[1] is self.c.runtime and _entry[2:6] == (self.c.task_id, row["approval"],
                    row["view"]["revision"], row["view"]["canonical_review_binding"])
                and budget is not None, "Fresh owning-invocation cold qualification required")
        capture = {} if self.c.episode and self._dispatching else None
        row = self.live(_capture=capture) if capture is not None else self.live()
        p = self.personal.plan
        if self._write_basis is None:
            from .personal_read_frame import current_source
            current_source(self, row)  # One immutable source handoff.
        expected_original = row["view"]["original_observation"]
        current = {}
        require(self.original(_qualified=_entry[6], _capture=current, _dispatch=True) == expected_original, "Original-ticket scope or native evidence changed")
        self.require_current_dispatch()
        old = self.remote(_identity=current["identity"])
        require(old == row["view"]["expected_old"], "Remote authority or exact ref changed before CAS")
        if capture is not None:
            from .personal_read_frame import _CURRENT
            from .personal_episode import same_observation
            actual = self.c.memory.observation()
            same_observation(capture["subject"], actual)
            if self._write_basis is not None:
                same_observation(self._write_basis["subject"], actual)
                require(capture["consent"] == self._write_basis["consent"]
                        and capture["identity"] == self._write_basis["identity"],
                        "Post-upload validation cannot adopt changed inputs")
            else:
                budget = self.service._budget.get()
                require(budget is not None, "Original publication budget required")
                self._write_basis = dict(subject=actual, consent=capture["consent"], identity=capture["identity"],
                    invocation=_CURRENT.get(), service=self.service, transport=self.transport, target=self.target,
                    budget=budget, caps=(budget.end, budget.request_seconds, budget.maximum_calls))
        elif self._dispatching:
            from .personal_episode import same_observation
            actual = self.c.memory.observation()
            if self._write_basis is None:
                budget = self.service._budget.get()
                require(budget is not None, "Original publication budget required")
                self._write_basis = dict(subject=actual, consent=self.record(_observed=actual),
                    service=self.service, transport=self.transport, target=self.target,
                    budget=budget, caps=(budget.end, budget.request_seconds, budget.maximum_calls))
            else:
                same_observation(self._write_basis["subject"], actual)
        return self.service, self.target.ref, old

    @measured("publication.count_admission")
    def admit_objects(self, objects, budget, adapter=None):
        """Negative-only count envelope over the already completed closure."""
        basis = self._write_basis
        require(basis is not None and budget is basis["budget"], "Original qualified dispatch budget required")
        budget.check()
        remaining, count = budget.maximum_calls - budget.calls, len(objects)
        if count + 1 > remaining:
            raise PersonalBlocked("PUBLICATION_REQUEST_COUNT_INSUFFICIENT", "Object POSTs plus CAS exceed the original remaining budget; no upload started.")
        return "LOWER_BOUND_FITS"  # Remaining GETs still consume the same Budget.

    def rules(self):
        return Rules(permissions=(Permission(Operation.PUSH, Effect.ALLOW),), reviews=1,
                     branch_template=self.c.rules().branch_template,
                     checks=tuple(self.personal.plan["required_check_names"]))

    def proof(self, purpose, subject, kind, payload, *, _row=None):
        from .personal_read_frame import forbid_writes
        forbid_writes()
        row = self.record() if _row is None else _row
        body = {"purpose": purpose, "subject": subject, "kind": kind, "payload": payload,
            "principal": "personal:operator", "approval": (decision_token(self._current, row['credential_binding'])
                if self._current is not None else row['approval']), "generation": row["view"]["generation"]}
        self.validate_proof(body, _row=row)
        create_private(self.evidence)
        identity = digest(body)
        path = self.evidence / (identity + ".json")
        if path.exists():
            require(read_private(path) == body, "Publication proof conflicts")
        else:
            require(len(list(self.evidence.glob("*.json"))) < 256, "Publication evidence bound exhausted")
            atomic(path, encode(body, LIMIT), replace=False)
        return Attestation("personal:operator", "personal-publication:" + identity, subject)

    def verify(self, evidence, *, purpose, subject):
        try:
            require(type(evidence) is Attestation and evidence.reference.startswith("personal-publication:"), "Unqualified publication proof")
            identity = evidence.reference.removeprefix("personal-publication:")
            require(re.fullmatch("[0-9a-f]{64}", identity) is not None, "Unsafe proof reference")
            body = read_private(self.evidence / (identity + ".json"))
            require(digest(body) == identity and body["purpose"] == purpose and body["subject"] == subject
                    and evidence == Attestation(body["principal"], "personal-publication:" + identity, subject), "Publication proof identity differs")
            self.validate_proof(body)
            return True
        except BudgetRefusal:
            raise
        except (ADPError, OSError, KeyError, ValueError, TypeError):
            return False

    def validate_proof(self, body, *, _row=None):
        from .runtime_limits import causal_require
        fields(body, "purpose subject kind payload principal approval generation")
        row = self.record() if _row is None else _row
        durable = self.c.recoverable() and body['approval'] == decision_token(row['view'], row['credential_binding'])
        causal_require((body['approval'] == row['approval'] or durable)
                and body['generation'] == row['view']['generation'], 'Publication proof belongs to another consent')
        if not (body['kind'] == 'attempt' and body['purpose'] == 'settlement'):
            window = self.window(row)
            causal_require((not durable or self._current is not None)
                and body['approval'] == (decision_token(window, row['credential_binding']) if self._current is not None else row['approval']),
                'Current publication admission is missing or expired', invariant='CONSENT_VALIDITY')
            now = self.clock()
            causal_require(window['issued_at'] <= now < window['expires_at'], 'Current publication admission is missing or expired',
                reason='CONSENT_EXPIRED' if now >= window['expires_at'] else 'AUTHORIZATION_UNVERIFIED',
                clock='CONSENT_UTC', invariant='CONSENT_VALIDITY')
        purpose, subject, payload = body["purpose"], body["subject"], body["payload"]
        kind = body["kind"]
        if kind == 'attempt':
            causal_require(payload['action_id'] == row['action_id'], 'Publication transition names another current attempt')
            self.journal.effect_transition(self.guard, self.service, purpose, subject, payload)
        elif kind == "admission":
            causal_require(purpose == "admission" and payload == data(self.specification)
                    and subject == self.guard.admission_subject(self.c.task_id, self.specification), "Unapproved publication requirement")
        elif kind == "source":
            source = typed(SourceClaim, payload["source"])
            snapshot = typed(RepositorySnapshot, payload["snapshot"])
            causal_require(source.evidence is None and source.rules == self.rules()
                    and purpose == "policy/" + source.kind.lower()
                    and subject == PolicyProvider(None).source_subject(source, snapshot)
                    and (source.kind == SourceKind.OPERATOR and source.reference == "personal:exact-publication-policy"
                         and source.document_digest == digest(row["view"])
                         or source.kind == SourceKind.GOVERNANCE and any(d.reference == source.reference and d.digest == source.document_digest for d in snapshot.documents)),
                    "Publication policy does not match actual governance and exact operator assent")
        elif kind == "protection":
            protection = typed(Protection, payload["protection"])
            snapshot = typed(RepositorySnapshot, payload["snapshot"])
            causal_require(purpose == "policy/protection" and protection.evidence is None
                    and protection.ref == self.target.ref and protection.revision == row["view"]["expected_old"]
                    and protection.known and protection.push_allowed and not protection.merge_allowed
                    and not protection.checks and not protection.unsupported
                    and subject == PolicyProvider(None).protection_subject(protection, snapshot), "Unqualified native feature protection")
        elif kind == "operation":
            plan = typed(Plan, payload)
            causal_require(purpose == "policy/operation" and subject == PolicyProvider.authorization_subject(plan, Qualifications())
                    and plan.policy_effect == Effect.ALLOW and plan.request.operation == Operation.PUSH
                    and plan.task.repository_id == self.personal.repository_id and plan.task.task_id == self.c.task_id
                    and plan.task.revision == row["view"]["revision"] and plan.task.source_ref == self.target.ref
                    and plan.target_ref == self.target.ref and plan.expected_target == row["view"]["expected_old"], "Publication operation differs from exact consent")
        else:
            raise ADPError("Unsupported publication proof")
        causal_require(body["principal"] == "personal:operator", "Unqualified publication principal")

    def initialize(self, *, reserve=True):
        row = self.live()
        task_key = key(self.c.task_id)
        state = self.c.memory.observation()
        task = {"task_id": self.c.task_id, "identity": {"repository_id": self.personal.repository_id,
            "issue_id": self.personal.plan["issue_id"], "forge": "github"}, "workspace_key": digest(row["view"]["administration"]),
            "admission": digest({"original": self.personal.plan["original_digest"], "scope_review": self.c.record()["original_review"]}),
            "issue_digest": self.personal.plan["original_digest"], "revision": row["view"]["revision"], "source_ref": self.target.ref,
            "product_iteration": state["tasks"][task_key]["iteration"], "kind": "PRODUCT", "stage": "PUBLISH", "jobs": {}, "review": None}
        # Genuine personal worker evidence stays in its original ledger/M1
        # assignments. Never synthesize canonical M5 Reviewer/check jobs.
        def admit(execution, state, tasks):
            self.admit_task(execution, task_key, task)
            identifier = self.guard._registered(state, tasks[task_key], self.specification)
            require(identifier is not None or row["requirement"] is None and row["reservation"] is None
                    and not any(a["task_key"] == task_key and a["operation"] == Operation.PUSH
                                for a in execution["actions"].values()), "Original publication requirement is missing")
            return identifier
        requirement = self.journal.change(admit)
        if requirement is None:
            proof = self.proof("admission", self.guard.admission_subject(self.c.task_id, self.specification), "admission", data(self.specification))
            requirement = self.guard.register(self.c.task_id, self.specification, proof)
        row = self.record()
        require(row["requirement"] in (None, requirement), "Publication guard requirement changed")
        row["requirement"] = requirement
        self.save(row)
        state, task, item = self.guard._snapshot(self.c.task_id, requirement)
        if row["reservation"] is None:
            action = Action("personal:coordinator", ActionKind.CHECK, "Publish the exact independently reviewed feature", "Exact authenticated ref observed", seconds=min(consent_limits(row["view"]).operation_timeout_seconds, self.window(row)["expires_at"] - self.clock()))
            row["reservation"] = {"context": self.guard._context(state, task), "sequence": item["sequence"], "action": data(action), "permit": None}
            self.save(row)
        reservation = row["reservation"]
        if not reserve:
            return None
        if reservation["permit"] is None:
            if item["active"] is not None:
                require(item["active"]["context"] == reservation["context"] and item["active"]["action"] == reservation["action"], "Unrelated publication guard reservation")
                permit = Permit(item["active"]["id"], self.guard.inspect(self.c.task_id, requirement))
            else:
                require(item["sequence"] == reservation["sequence"], "Publication guard history advanced")
                permit = self.guard.begin(self.c.task_id, requirement, typed(Action, reservation["action"]))
            row["reservation"]["permit"] = data(permit)
            self.save(row)
        return typed(Permit, self.record()["reservation"]["permit"])

    @measured("publication.provider")
    def provider(self, permit):
        row = self.live()
        old = row["view"]["expected_old"]
        adapter = GitHubPolicyAdapter(self.cfg, self.service, push_ref=self.target.ref,
            governance=tuple(d["path"] for d in self.personal.intent["governance"]))
        provider = PolicyProvider(adapter, authority=self, safety=ReservedSafety(self.guard, permit), clock=self.clock)
        snapshot = adapter.inspect()
        require(next((r.revision for r in snapshot.remote_refs if r.name == self.target.ref), None) == old,
                "Expected feature ref changed")
        window = self.window(row)
        issued, expires = window['issued_at'], window['expires_at']
        claims = [SourceClaim(SourceKind.OPERATOR, "personal:exact-publication-policy", digest(row["view"]), self.rules(), issued, expires)]
        claims += [SourceClaim(d.kind, d.reference, d.digest, self.rules(), issued, expires) for d in snapshot.documents]
        provider.sources = tuple(replace(source, evidence=self.proof("policy/" + source.kind.lower(), provider.source_subject(source, snapshot),
            "source", {"source": data(source), "snapshot": data(snapshot)}, _row=row)) for source in claims)
        reference = "personal:operator-plan-disabled-feature-policy" if row["view"].get("plan_policy") is not None else "personal:native-feature-policy"
        protection = Protection(self.target.ref, old, True, True, False, (), 1, (), (), reference, self.clock(), expires)
        provider.protections = (replace(protection, evidence=self.proof("policy/protection", provider.protection_subject(protection, snapshot),
            "protection", {"protection": data(protection), "snapshot": data(snapshot)}, _row=row)),)
        # These Task fields describe one canonical observation. Later policy
        # and dispatch fences still make their own independent observations.
        observed = self.c.memory.observation()
        state = observed["state"]
        task = Task(self.personal.repository_id, self.c.task_id, self.target.branch.split("/")[-1], row["view"]["revision"], self.target.ref,
            row["requirement"], state["generation"], state["progress_guard"]["task_epochs"][key(self.c.task_id)],
            observed["tasks"][key(self.c.task_id)]["iteration"], self.c.source_authors())
        plan = provider.plan(task, Request(Operation.PUSH), _snapshot=snapshot)
        if self.c.episode:
            require(digest(snapshot) == plan.snapshot_digest, "UNKNOWN: actual publication snapshot changed")
        authorization = Authorization(self.proof("policy/operation", PolicyProvider.authorization_subject(plan), "operation", data(plan), _row=row))
        require(provider._decide(plan, replace(plan, safety=provider._safety(task)), authorization).effect == Effect.ALLOW, "Actual M3 refused publication")
        return provider, plan, authorization

    @measured("publication.reauthorize")
    def reauthorize(self, provider, plan):
        current = provider.plan(plan.task, plan.request)
        require(replace(current, safety=plan.safety) == plan, "Publication policy, repository, source or exact payload changed after reservation")
        authorization = Authorization(self.proof("policy/operation", PolicyProvider.authorization_subject(current), "operation", data(current)))
        require(provider._decide(current, replace(current, safety=provider._safety(current.task)), authorization).effect == Effect.ALLOW, "Current checkpoint-bound M3 refused publication")
        return current, authorization

    def published_next_decision(self, actions):
        task = key(self.c.task_id)
        if any(action["task_key"] == task and action["operation"] == "PR" for action in actions.values()):
            return "OBSERVE_PRODUCT_AND_CHECK_REQUIREMENTS"
        return "REVIEW_PR_PREVIEW"

    def settle(self, observation):
        require(not self._dispatching, "Settlement cannot carry a mutation capability")
        row = self.record()
        require(observation.status == "PRESENT" and observation.revision == row["view"]["revision"] and not self.service.unconfirmed_contexts(),
                "Publication outcome is uncertain; never retry the write")
        actions = self.journal.inspect()["state"]["execution"]["actions"]
        action = actions[row["action_id"]]
        permit = typed(Permit, row["reservation"]["permit"])
        binding = self.effect_binding(row, action)
        if action["status"] != "OBSERVED":
            self.retain_observation(observation)
        if 'effect' in action:
            self.journal.settle_effect(row['action_id'], self.guard, self.service, self.attempt_proof)
        reached("target.present")
        receipt = self.journal.response(row["action_id"], action, binding[1], binding[2], target=self.target, baseline=permit.decision.baseline)
        def pending(value):
            require(read_private(self.path) == row, "Original publication changed before accounting")
            row["pending_observation"] = value
            atomic(self.path, encode(row, LIMIT))
        measured, decision = self.journal.account_effect(row["action_id"], action, observation, self.guard, permit,
            "personal:published:" + row["action_id"], receipt, pending=row["pending_observation"], persist_pending=pending,
            expected_action=row["reservation"]["action"], binding=binding)
        if measured is not None:
            reached("effect.settled")
        return {"status": "PUBLISHED_UNACCEPTED" if decision.kind == DecisionKind.ALLOW else "PUBLISHED_GUARD_STOPPED",
            "next_decision": self.published_next_decision(actions) if decision.kind == DecisionKind.ALLOW else None,
            "progress_guard": decision.kind, "independent_publication_progress": "NOT_CLAIMED", "repository_id": self.personal.repository_id,
            "ref": self.target.ref, "revision": observation.revision, "product_acceptance": "NOT_ACCEPTED", "other_external_rights": "NOT_DELEGATED",
            "accounting": "RECORDED" if measured is not None else "UNRESOLVED_TERMINAL",
            "accounted_outcome": str(measured.outcome) if measured is not None else "UNKNOWN",
            "accounted_risk": measured.risk if measured is not None else None,
            "acknowledgement": "KNOWN" if receipt is not None and receipt["response"]["acknowledged"] else "UNKNOWN"}

    def effect_binding(self, row, action):
        return self.target, self.port._claim_path(row["action_id"]), self.port._claim(row["action_id"], action)

    def attempt_proof(self, purpose, subject, payload):
        return self.proof(purpose, subject, 'attempt', payload)

    def stopped(self, row):
        facts = self.journal.settle_effect(row['action_id'],self.guard,self.service,self.attempt_proof)
        safe = self.guard.retryable(facts)
        return dict(status='NETWORK_ATTEMPT_STOPPED' if safe else 'NETWORK_UNRESOLVED',
            next_decision='REVIEW_ORIGINAL_ATTEMPT_DISPOSITION' if safe else 'RECONCILE_ORIGINAL_EFFECT',
            attempt=facts['attempt'],facts=facts,product_acceptance='NOT_ACCEPTED',
            factual_settlement='RECORDED',
            operation_succeeded=False if facts['effect'] in ('NONE', 'ABSENT', 'REJECTED') else None)

    def refusal_evidence(self, row, facts):
        """Bounded projection of this attempt's existing facts and acknowledgements."""
        acknowledged = None
        try:
            acknowledged = len(self.service._effect_record(row["action_id"])["objects"])
        except (ADPError, OSError, KeyError, TypeError):
            pass
        return {"acknowledged_objects": acknowledged,
            "attempt_stop": facts["stop"] if facts is not None else "UNKNOWN",
            "ref_effect": facts["effect"] if facts is not None else "UNKNOWN",
            "accounting": "FACTS_RECORDED" if facts is not None else "UNKNOWN",
            "elapsed_ms": facts["elapsed_ms"] if facts is not None else None,
            "next_decision": "RECONCILE_ORIGINAL_PUBLICATION"}

    def retain_observation(self, observation):
        row = self.record()
        action = self.journal.inspect()["state"]["execution"]["actions"][row["action_id"]]
        permit = typed(Permit, row["reservation"]["permit"])
        self.journal.observe_effect(row["action_id"], action, observation, permit.decision.baseline,
            binding=self.effect_binding(row, action), service=self.service)

    def reconcile(self, row):
        """Original effect only; no live consent, policy, reservation or dispatch."""
        original=self.journal.inspect()['state']['execution']['actions'].get(row['action_id'])
        if original is not None and 'effect' in original and original['effect']['permit'] is None:
            _,_,item=self.guard._snapshot(self.c.task_id,original['effect']['seed']['requirement'])
            if item['active'] is not None:
                permit=self.journal.reserve_effect(row['action_id'],self.guard,self.attempt_proof,clock=False,admit=False)
                if row['reservation']['permit'] is None:
                    row['reservation']['permit']=data(permit);self.save(row)
                original=self.journal.inspect()['state']['execution']['actions'][row['action_id']]
        if original is not None and 'effect' in original and original['effect']['permit'] is not None:
            self.journal.settle_effect(row['action_id'],self.guard,self.service,self.attempt_proof)
        self.c.check_administration(self.c.record())
        from .personal_read_frame import source_checkout
        source_checkout(self, row["view"], row["view"]["tree"])
        action = self.journal.inspect()["state"]["execution"]["actions"].get(row["action_id"])
        require(action is not None and action["status"] in ("PREPARED", "SUBMITTED", "OBSERVED"), "No original publication to reconcile")
        if 'effect' in action:
            if action['effect']['permit'] is None:
                _,_,item = self.guard._snapshot(self.c.task_id,action['effect']['seed']['requirement'])
                if item['active'] is None:
                    require(item['sequence'] == action['effect']['seed']['sequence'], 'Unadmitted publication history changed')
                    require(self.guard.settled_action(action), 'Unadmitted publication is not quiescent')
                    return dict(status='NETWORK_UNADMITTED')
            self.journal.reserve_effect(row['action_id'], self.guard, self.attempt_proof, clock=False, admit=False)
            action = self.journal.inspect()['state']['execution']['actions'][row['action_id']]
            permit = typed(Permit, action['effect']['permit'])
            if row['reservation']['permit'] is None:
                row['reservation']['permit'] = data(permit);self.save(row)
            if (self.service.effect_path(row['action_id'])/'owner.json').exists():
                self.service.recover_request(row['action_id'])
            if action['status'] == 'OBSERVED':
                # Replay the original independently observed, natively settled
                # presence; settle authenticates its claim and factual account.
                return self.settle(typed(ExternalObservation, action['observation']))
            if self.guard.settled_action(action):return self.stopped(row)
            # Readback has a separate finite operation; it never re-enters the
            # consumed attempt's transfer or renews that operation allowance.
            if action['status'] != 'PREPARED':
                if self.c.recoverable():
                    task = self.c.factual()['tasks'][key(self.c.task_id)]
                    require(task['execution_clock']['open'] is not None,
                        'Unsettled readback needs its original active task interval')
                observation = self.port.observe(action, on_observation=self.retain_observation)
                if observation.status == 'PRESENT':return self.settle(observation)
            return self.stopped(row)
        observation = (typed(ExternalObservation, action["observation"]) if action["status"] == "OBSERVED" else
                       self.port.observe(action, on_observation=self.retain_observation))
        return self.settle(observation)

    @network_operation("publication.publish")
    @historical_operation
    def publish(self, *, reviewed, authorized, assume_quiescence, confirm_project_rules, accept_plan_unavailable=False,
                reconcile_only=False, authorize_memory=False, _lease=None):
        require(reconcile_only is True and authorize_memory is True
                or not reconcile_only and authorized is True and assume_quiescence is True and confirm_project_rules is True,
                "Separately confirm the exact publication, project rules and finite quiescence warrant")
        returned_refusal = {}
        with invocation_lock(self.c.memory.control, lease=_lease, memory=self.c.memory) as lease, \
                self.c.task_clock_boundary(lease, nested=_lease is not None, refusal=returned_refusal), self.current_admission():
            qualification = {}
            existing = self.record()
            durable = self.c.recoverable() and DECISION.fullmatch(reviewed or '') is not None
            predecessor = successor = None
            if existing is not None:
                require(existing['approval'] == reviewed or durable
                    and reviewed == decision_token(existing['view'], existing['credential_binding']),
                    'Use the exact original intent or its current material decision')
                original = self.journal.inspect()["state"]["execution"]["actions"].get(existing["action_id"])
                if original is not None:
                    require(reconcile_only or durable or self.clock() < existing["view"]["expires_at"],
                            "Expired publication needs explicit observation-only local accounting authorization")
                    bind_consent(existing["view"])
                    result = self.reconcile(existing)
                    if reconcile_only or result['status'] not in ('NETWORK_ATTEMPT_STOPPED','NETWORK_UNADMITTED'):return result
                    # The predecessor is immutable and positively settled. A
                    # distinct C successor still needs current exact authority.
                    if result['status'] == 'NETWORK_ATTEMPT_STOPPED':
                        original = self.journal.inspect()['state']['execution']['actions'][existing['action_id']]
                        predecessor = original['effect']['permit']['token']
                        logical = original['effect']['logical_step']
                        successor = digest(dict(logical_step=logical, predecessor=predecessor))
                        require(successor not in self.journal.inspect()['state']['execution']['actions'],
                            'A successor already owns this predecessor')
                    else:
                        predecessor = original['effect']['predecessor']
                else:
                    logical = digest({'personal-publication':existing['view']})
                    predecessor = self.journal.effect_predecessor(existing['action_id'], logical)
            require(not reconcile_only, "Observation-only reconciliation cannot create an intent")
            # Factual original recovery precedes any new machine admission.
            # Known completion cannot dispatch; unknown work keeps its old clock.
            checkpoint = self.prepare_clock()
            if existing is None or durable:
                # The operator token seals this entire fresh view and actual
                # credential. A second pre-lock full proposal added no gate.
                view, token, binding = self.proposed(reviewed, _qualification=qualification, _checkpoint=checkpoint)
                require(token == reviewed, "Publication changed under invocation lock")
                if existing is not None:
                    require(token == decision_token(existing['view'], existing['credential_binding']),
                        'Current publication material differs from the original logical step')
                require("plan_disabled_rules_assent" not in view or accept_plan_unavailable is True,
                        "PLAN_UNAVAILABLE: separately accept this exact publication's plan-disabled rules warrant")
                if durable:
                    if view['issued_at'] >= self.personal.plan['window']['expires_at']:
                        now = self.clock()
                        view = {**view, 'issued_at': now, 'expires_at': self.c.operation_expiry(now, durable=True)}
                    self._current = view
                if existing is None:
                    self.save({"schema_version": 2 if self.c.episode else 1, "view": view, "approval": reviewed, "credential_binding": binding,
                        "action_id": digest({"personal-publication": view}), "requirement": None, "reservation": None, "pending_observation": None})
            else:
                require(reviewed == existing["approval"], "Use the original publication intent; do not renew it")
                bind_consent(existing["view"], self.clock())
                with self.service.bounded():
                    self.local(_qualification=qualification)
                    self.remote()  # Observe current credentials without granting replay.
                self.live()
            if successor is not None:
                existing = self.record()
                existing.update(action_id=successor, pending_observation=None, reservation=None)
                self.save(existing)
            prospective = self.c.recoverable()
            permit = self.initialize(reserve=not prospective)
            row = self.record()
            pending = self.journal.inspect()['state']['execution']['actions'].get(row['action_id'])
            require(pending is None or 'effect' in pending and pending['effect']['permit'] is None
                and (pending['status'] == 'PREPARED' or pending['status'] == 'OBSERVED'
                    and (pending.get('observation') or {}).get('reference') == 'network:unadmitted'),
                    "An original action appeared before preparation; observe only")
            with self.service.bounded():
                if prospective:
                    action = dict(task_key=key(self.c.task_id), generation=row['view']['generation'], operation=Operation.PUSH,
                        revision=row['view']['revision'], source_ref=self.target.ref, target=self.target.ref,
                        expected_target=row['view']['expected_old'], payload={}, status='PREPARED', observation=None,
                        plan_digest=digest(row['view']))
                    if pending is None:
                        action = self.journal.declare_effect(row['action_id'], action, self.guard, self.c.task_id,
                            row['requirement'], digest({'personal-publication':row['view']}),
                            typed(Action,row['reservation']['action']), predecessor=predecessor)
                    def allocation_fence():
                        check_consent_window(self.window(row), self.clock(), boundary="publication_allocation")

                    allocation_fence()
                    permit = self.journal.reserve_effect(row['action_id'], self.guard, self.attempt_proof,
                        _allocation_fence=allocation_fence)
                    row = self.record();row['reservation']['permit'] = data(permit);self.save(row)
                provider, plan, authorization = self.provider(permit)
                if prospective:
                    self.journal.change(lambda e,s,t:e['actions'][row['action_id']].update(
                        payload=data(plan.payload), plan_digest=digest(plan)))
                    action = self.journal.inspect()['state']['execution']['actions'][row['action_id']]
                else:
                    action = {"task_key": key(self.c.task_id), "generation": row["view"]["generation"], "operation": Operation.PUSH,
                        "revision": plan.task.revision, "source_ref": plan.task.source_ref, "target": plan.target_ref,
                        "expected_target": plan.expected_target, "payload": data(plan.payload), "status": "PREPARED", "observation": None,
                        "plan_digest": digest(plan)}
                    self.journal.change(lambda execution, state, tasks: execution["actions"].update({row["action_id"]: action}))
                reached("intent.prepared")
                dispatch = self.port.prepare_dispatch(row["action_id"], action)
                reached("dispatch.claimed")
                self.journal.change(lambda execution, state, tasks: execution["actions"][row["action_id"]].update(status="SUBMITTED"))
                reached("intent.submitted")
                plan, authorization = self.reauthorize(provider, plan)
            # The native port shares this outer operation's remaining budget.
            # Internal phases cannot renew it or the original M2 permit.
            refusal, facts = None, None
            def remember(error):
                nonlocal refusal
                if refusal is not None:
                    return
                cause = causal_details(error)
                if isinstance(error, PersonalBlocked) and error.reason in (
                        "REQUIRED_ISSUE_OBSERVATION_INCOMPLETE", "REQUIRED_ISSUE_OBSERVATION_UNVERIFIED"):
                    # A required read can fail without a typed cause even when the attempt has settled.
                    refusal = cause or {}
                elif cause is not None and cause["reason"] != "UNKNOWN":
                    refusal = cause
            self._dispatching = True
            try:
                try:
                    entry = (self.service._budget.get(), self.c.runtime, self.c.task_id, row["approval"],
                        row["view"]["revision"], row["view"]["canonical_review_binding"], qualification)
                    result = self.port.submit(action, provider, plan, authorization, dispatch=dispatch,
                        validate=lambda: self.validate_dispatch(_entry=entry),
                        admit_objects=self.admit_objects, on_observation=self.retain_observation, on_refusal=remember)
                except OSError as error:
                    remember(error)
                    result = None  # Observe only after clearing mutation authority.
                except ADPError as error:
                    remember(error)
                    raise
                finally:
                    self._dispatching = False
                    self._write_basis = None
                    if prospective:
                        facts = self.journal.settle_effect(row['action_id'],self.guard,self.service,self.attempt_proof)
                with self.service.bounded():
                    if result is None:
                        result = self.port.observe(action)
                    if prospective and result.status != 'PRESENT':
                        stopped = self.stopped(row)
                        if refusal is not None:
                            cause = retain_transport_hazard(refusal, None, fenced=bool(self.service.unconfirmed_contexts()))
                            stopped.update(cause=cause, effect_evidence=self.refusal_evidence(row, stopped["facts"]))
                            returned_refusal.update(stopped)
                        return stopped
                    return self.settle(result)
            except (ADPError, OSError) as error:
                if refusal is not None:
                    cause = retain_transport_hazard(refusal, error, fenced=bool(self.service.unconfirmed_contexts()))
                    if cause:
                        error.causal = tuple(cause.items())
                    error.known_result = {"effect_evidence": self.refusal_evidence(row, facts)}
                raise

    @network_operation("publication.status")
    @historical_operation
    def status(self):
        row = self.record()
        if row is None:
            return {"status": "NOT_DELEGATED", "product_acceptance": "NOT_ACCEPTED"}
        bind_consent(row["view"])
        action = self.journal.inspect()["state"]["execution"]["actions"].get(row["action_id"])
        with self.service.bounded():
            self.c.check_administration(self.c.record())
            observation = self.port.observe(action) if action is not None else None
        guard = self.guard.inspect(self.c.task_id, row["requirement"]).kind if row["requirement"] is not None else None
        present = observation is not None and observation.status == "PRESENT"
        return {"status": ("PUBLICATION_PRESENT" if guard == DecisionKind.ALLOW else "PUBLICATION_PRESENT_GUARD_STOPPED") if present else "UNKNOWN_PUBLICATION",
            "canonical_status": action["status"] if action is not None else "NOT_SUBMITTED", "ref": self.target.ref,
            "revision": row["view"]["revision"], "product_acceptance": "NOT_ACCEPTED", "mutation_retry": "NOT_AUTHORIZED",
            "progress_guard": guard, "unconfirmed_transport": bool(self.service.unconfirmed_contexts()), "expires_at": row["view"]["expires_at"],
            "external_observation": observation.status if observation is not None else "UNKNOWN",
            "accounting": "PENDING" if row["requirement"] is not None and self.guard._snapshot(self.c.task_id, row["requirement"])[2]["active"] is not None else "RECORDED_OR_TERMINAL"}
