"""Explicit local operator consent and authentic runtime/native observations.

These content-addressed private receipts are NOT signatures, providers or
portable delegations. Verification rechecks the underlying typed evidence.
"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import replace

from .discovery_schema import digest, typed
from .errors import ADPError
from .execution_types import RuntimeObservation
from .execution_containment import source_seal
from .guard_types import Action, Attestation, Observation, Permit, Requirement, data
from .personal_storage import LIMIT, create_private, read_private
from .policy import PolicyProvider
from .policy_types import Authorization, Effect, Inspection, Operation, Plan, Qualifications, SourceClaim
from .schema import encode, fields, key, require
from .storage import atomic
from .runtime_limits import BudgetRefusal


class PersonalAuthority:
    def __init__(self, coordinator):
        self.c = coordinator
        self.directory = coordinator.personal.state / "evidence"

    def qualify_accounting(self, state, task):
        """Observational capability; no c.live/Guard call or evidence write."""
        if not self.c.episode:
            return False
        from .accounting_policy import entry
        relation, _, subject = self.c.personal._active_view(memory=self.c.memory)
        observed = self.c.memory.observation()
        from .personal_episode import same_observation
        same_observation(subject, observed)
        require(observed["health"] == "SYNCED" and observed["local_owner"]
                and observed["state"] == state and observed["tasks"].get(task["key"]) == task
                and relation == entry(state) and task["key"] == relation["child_task"]
                and all(identifier == relation["parent_requirement"] or item["mode"] == "normal"
                        for identifier, item in state["progress_guard"]["requirements"].items()), "Accounting qualification subject differs")
        self.c.episode_fence()  # Fresh UTC/revocation after the complete proof.
        return True

    def qualify_stage(self, state, task, identifier, permit, measured):
        return self.c.qualify_development_stage(state, task, identifier, permit, measured)

    def fence_accounting(self):
        from .personal_read_frame import forbid_writes
        forbid_writes()
        if not self.c.episode:
            return False
        _, _, subject = self.c.personal._active_view(memory=self.c.memory, allow_expired=False, now=self.c.clock())
        observed = self.c.memory.inspect()
        from .personal_episode import same_observation
        same_observation(subject, observed, recovery=True)
        self.c.memory._owner(observed["state"])
        self.c.episode_fence()
        return True

    def _proof(self, purpose, subject, kind, payload, principal, *, _observed=None,
               _history_capture=None, _source_original=None):
        from .personal_read_frame import forbid_writes
        forbid_writes()
        capture = _history_capture if _history_capture is not None else ({} if self.c.episode else None)
        observed = _observed
        if observed is None:
            observed = self.c.factual() if kind in ("worker-settlement", "local-settlement", "local-readback", "task-clock") else (self.c.live(_history_capture=capture) if capture is not None else self.c.live())
        body = {"schema_version": 1, "purpose": purpose, "subject": subject, "kind": kind,
            "payload": payload, "principal": principal, "approval": self.c.personal.intent["approval"],
            "generation": observed["state"]["generation"],
            "expires_at": self.c.personal.plan["window"]["expires_at"]}
        if not self.c.episode and self.c.personal.grant is not None:
            from .personal_continuation import identity
            body["grant"] = identity(self.c.personal)
        if _source_original is None:
            self._validate(body, _observed=observed, _history_capture=capture)
        else:
            require(type(self) is PersonalAuthority and kind == "source",
                    "Only the exact local source batch may supply its original judgment")
            self._validate(body, _observed=observed, _history_capture=capture,
                           _source_original=_source_original)
        evidence = Attestation(principal, "personal:" + digest(body), subject)
        create_private(self.directory)
        path = self.directory / (digest(body) + ".json")
        if path.exists():
            require(read_private(path) == body, "Immutable personal evidence conflicts")
        else:
            atomic(path, encode(body, LIMIT), replace=False)
        return evidence

    def verify(self, evidence, *, purpose, subject):
        try:
            capture = {} if self.c.episode else None
            observed = self.c.factual() if purpose in ("settlement", "task-resources/charge") or purpose.startswith("task-clock/") else (self.c.live(_history_capture=capture) if capture is not None else self.c.live())
            return self._verify(evidence, purpose=purpose, subject=subject,
                                _observed=observed, _history_capture=capture)
        except BudgetRefusal:
            raise
        except (ADPError, OSError, KeyError, ValueError, TypeError):
            return False

    def _verify(self, evidence, *, purpose, subject, _observed, _history_capture=None, _source_original=None):
        """The same protected-byte and semantic verifier for both entries."""
        try:
            require(type(evidence) is Attestation and evidence.reference.startswith("personal:"), "Expected local personal evidence")
            reference = evidence.reference.removeprefix("personal:")
            require(len(reference) == 64 and all(c in "0123456789abcdef" for c in reference), "Unsafe evidence reference")
            body = read_private(self.directory / (reference + ".json"))
            require(digest(body) == reference and evidence == Attestation(body["principal"], "personal:" + reference, body["subject"])
                    and body["purpose"] == purpose and body["subject"] == subject, "Evidence purpose or subject differs")
            if _source_original is None:
                self._validate(body, _observed=_observed, _history_capture=_history_capture)
            else:
                require(type(self) is PersonalAuthority and body["kind"] == "source",
                        "Only the exact local source batch may supply its original judgment")
                self._validate(body, _observed=_observed, _history_capture=_history_capture,
                               _source_original=_source_original)
            return True
        except BudgetRefusal:
            raise
        except (ADPError, OSError, KeyError, ValueError, TypeError):
            return False
    def _consent(self, body, observed):
        """Current execution authority, or an exact retained independent judgment.

        The latter is not an old ALLOW: it must still be the canonical approval
        of this unchanged task context, with its actual original stopped Worker.
        """
        if body["kind"] in ("worker-settlement", "local-settlement", "local-readback", "task-clock"):
            return self.c.recoverable() and observed == self.c.factual()
        if not self.c.episode:
            from .personal_continuation import identity
            current = identity(self.c.personal) if self.c.personal.grant is not None else None
            if body.get("grant") == current and self.c.clock() < body["expires_at"] == self.c.personal.plan["window"]["expires_at"]:
                return True
            if body["kind"] == "progress":
                row = self.c.worker(body["payload"]["request_id"])
                old = self.c.worker_plan(row)
                item = observed["state"]["progress_guard"]["requirements"][row["requirement"]]
                approval = item["approval"]
                if (approval is not None and approval["reference"] == "personal:" + digest(body)
                        and approval["subject"] == body["subject"] and approval["context"] == row["guard_context"]
                        and body["expires_at"] == old["window"]["expires_at"]):
                    task = observed["tasks"][key(self.c.task_id)]
                    assignment = task["assignments"].get(row["assignment"]["assignment_id"])
                    require(item["mode"] in ("normal", "running")
                            and approval["context"] == self.c.guard._context(observed["state"], task)
                            and row["phase"] == "ACCOUNTED" and assignment is not None
                            and assignment["status"] == "accepted" and assignment["result"] == self.c.workers.result(row),
                            "Historical judgment is not the unchanged canonical accepted result")
                    self.c.workers.actual(row, approval=True)
                    return True
            return False
        return self.c.clock() < body["expires_at"] == self.c.personal.plan["window"]["expires_at"]

    def _validate(self, body, *, _observed=None, _history_capture=None, _source_original=None):
        fields(body, "schema_version purpose subject kind payload principal approval generation expires_at" + (" grant" if "grant" in body else ""))
        require(body["schema_version"] == 1 and body["approval"] == self.c.personal.intent["approval"]
                and body["generation"] == (_observed if _observed is not None else self.c.memory.observation())["state"]["generation"]
                and self._consent(body, _observed if _observed is not None else self.c.memory.observation()),
                "Personal authority expired or ownership changed")
        kind, payload, purpose, subject = (body[name] for name in ("kind", "payload", "purpose", "subject"))
        if kind == "admission":
            spec = typed(Requirement, payload["requirement"])
            require(purpose == "admission" and payload["task_id"] == self.c.task_id
                    and spec in tuple(self.c.specification(p) for p in ("original", "candidate", "develop", "feature"))
                    and subject == self.c.guard.admission_subject(self.c.task_id, spec)
                    and body["principal"] == "personal:operator", "Unapproved personal requirement")
        elif kind == "source":
            claim = typed(SourceClaim, payload["claim"])
            if _source_original is None:
                self.c.original_approval()
            else:
                require(type(self) is PersonalAuthority and type(_source_original) is dict
                        and _source_original["purpose"] == "original" and _source_original["phase"] == "ACCOUNTED",
                        "Actual original source judgment required")
            from .policy_types import RepositorySnapshot, SourceKind
            snapshot = typed(RepositorySnapshot, payload["snapshot"])
            if claim.kind == SourceKind.OPERATOR:
                require(claim.reference == "personal:exact-local-choices" and claim.document_digest == digest(self.c.personal.plan),
                        "Operator source differs from the exact local choices")
            else:
                require(any(d.reference == claim.reference and d.kind == claim.kind and d.digest == claim.document_digest
                            for d in snapshot.documents), "Governance interpretation differs from actual committed bytes")
            require(purpose == "policy/" + claim.kind.lower() and claim.rules == self.c.rules()
                    and claim.evidence is None and claim.expires_at == body["expires_at"]
                    and claim.document_digest == payload["digest"]
                    and subject == self.c.source_subject(claim, typed_snapshot=payload["snapshot"]),
                    "Unverified personal policy interpretation")
        elif kind == "operation":
            plan = typed(Plan, payload["plan"])
            require(purpose == "policy/operation" and subject == PolicyProvider.authorization_subject(plan, Qualifications()),
                    "Operation evidence differs from the exact plan")
            if _observed is None:
                self.c.validate_operation(plan)
            else:
                self.c._validate_operation(plan, _observed)
        elif kind == "progress":
            row = self.c.worker(payload["request_id"])
            self.c.workers.actual(row, approval=True)
            measured = typed(Observation, payload["observation"])
            _, _, item = self.c.guard._snapshot(self.c.task_id, row["requirement"])
            if (item["active"] is not None and item["active"]["id"] == row["permit"]["token"]
                    or item["active"] is None and item["last"] is not None and "settlement" in item["last"]
                    and item["last"]["settlement"]["facts"]["attempt"] == row["permit"]["token"]
                    and not item["last"]["settlement"]["accepted"]):
                require(subject == self.c.guard.progress_subject(self.c.task_id, row["requirement"], typed(Permit, row["permit"]), measured),
                        "Independent progress subject differs from its active baseline")
            else:
                require((item["last"] is not None and item["last"]["context"] == row["guard_context"]
                         and item["last"]["observation"] == payload["observation"])
                        or (row["purpose"] == "code" and item["approval"] is not None
                            and item["approval"]["context"] == row["guard_context"] and item["approval"]["subject"] == subject),
                        "Independent progress is not present in canonical M2 state")
            require(purpose == "progress" and body["principal"] == "worker:" + row["request"]["id"]
                    and measured.evidence == (row["observation"]["receipt"],) and measured.progress is not None,
                    "Independent progress differs from its actual reservation")
            from .guard_types import ProgressKind
            expected = ProgressKind.CORRECTION_APPROVED if row["purpose"] == "code" else ProgressKind.REQUIREMENT_VERIFIED
            require(measured.progress.kind == expected and measured.progress.evidence == measured.evidence
                    and measured.progress.fact == ("exact-code-reviewed" if row["purpose"] == "code" else row["purpose"]),
                    "Worker purpose cannot establish another kind of progress")
        elif kind == "worker-settlement":
            row = self.c.worker(payload["request_id"])
            facts = payload["facts"]
            require(purpose == "settlement" and body["principal"] == "personal:runtime"
                    and facts == self.c.workers.attempt_facts(row, observed_at=facts["observed_at"])
                    and subject == self.c.guard.settlement_subject(self.c.task_id, row["requirement"], typed(Permit, row["permit"]), facts),
                    "Original native Worker settlement facts differ")
        elif kind == "worker-attempt":
            require(self.c.recoverable() and body["principal"] == "personal:operator", "Prospective bounded Worker authority required")
            self.c.workers.validate_attempt_authority(purpose, subject, payload)
        elif kind == "task-clock":
            fields(payload, "operation operands")
            operation, operands = payload["operation"], payload["operands"]
            require(self.c.recoverable() and operation in ("admit", "start", "charge", "recover", "wait", "resume")
                    and purpose == "task-clock/" + operation and body["principal"] == "personal:operator"
                    and subject == self.c.guard.clock_subject(self.c.task_id, operation, operands),
                    "Current prospective clock admission differs")
            if operation == "admit":
                self.c.live()
                require(operands == {"allowance_ms": self.c.personal.plan["execution_semantics"]["task_ms"]},
                        "Task clock differs from approved original cumulative allowance")
            elif operation == "start":
                from .runtime_limits import clock_domain
                import time
                # Starting a timer is not an execution grant. A delayed answer
                # may start bounded read-only preparation under factual ownership.
                require(operands["domain"] == clock_domain() and operands["at_ms"] <= int(time.monotonic() * 1000),
                        "Task interval cannot start in a different or future clock")
                clock = (_observed or self.c.memory.observation())["tasks"][key(self.c.task_id)]["execution_clock"]
                require(operands["recovery_ms"] == self.c.preparation_ms(clock), "Original preparation bound differs")
            else:
                from .personal_continuation import _subject
                _subject(self.c, _fence=False, _clock=True)  # Actual native settled coverage, not status labels.
                from .runtime_limits import clock_domain, clock_elapsed
                import time
                clock = (_observed or self.c.memory.observation())["tasks"][key(self.c.task_id)]["execution_clock"]
                if operation == "recover":
                    require(operands["domain"] == clock_domain(), "Recovery names another current domain")
                elif operation == "charge":
                    require(operands["elapsed_ms"] == clock_elapsed(clock["open"], clock_domain(), int(time.monotonic() * 1000)),
                            "Charge must retain actual monotonic usage")
                elif operation == "resume":
                    require(operands["recovery_ms"] == self.c.preparation_ms(clock), "Original response preparation bound differs")
        elif kind == "local-stage":
            fields(payload, "label")
            coordination = self.c.record()["coordination"]
            require(self.c.recoverable() and coordination is not None and coordination["label"] == payload["label"]
                    and purpose == "logical-stage" and body["principal"] == "personal:operator"
                    and subject == self.c.guard.logical_stage_subject(self.c.task_id, coordination["requirement"],
                        digest({"task": self.c.task_id, "label": payload["label"], "context": coordination["context"]}),
                        typed(Action, coordination["action"])),
                    "Current original local stage differs")
        elif kind == "local-clock":
            fields(payload, "label permit seconds")
            coordination = self.c.record()["coordination"]
            permit = typed(Permit, payload["permit"])
            require(self.c.recoverable() and coordination is not None and coordination["label"] == payload["label"]
                and coordination["label"].startswith(("stage:", "commit:")) and coordination["permit"] == payload["permit"]
                and payload["seconds"] == coordination["action"]["seconds"] and purpose == "dispatch-clock"
                and body["principal"] == "personal:operator" and subject == self.c.guard.dispatch_clock_subject(
                    self.c.task_id, coordination["requirement"], permit, "LOCAL", payload["seconds"]),
                "Original current local dispatch bound differs")
        elif kind == 'local-successor':
            fields(payload, 'label predecessor')
            coordination = self.c.record()['coordination']
            _, previous = self.c.local_action(payload['label'])
            require(self.c.recoverable() and coordination is not None and coordination['permit'] is None
                and coordination['label'] == payload['label'] and coordination.get('predecessor') == payload['predecessor']
                and previous is not None and previous['local_attempt'] == payload['predecessor']
                and previous.get('settlement') is not None and self.c.guard.retryable(previous['settlement']['facts'])
                and previous['settlement']['facts'] == self.c.local_effect_facts(previous,
                    observed_at=previous['settlement']['facts']['observed_at'], evidence=previous['settlement']['facts']['evidence'][3:])
                and purpose == 'successor' and body['principal'] == 'personal:operator'
                and source_seal(self.c.personal.feature) == self.c.source_origin()['source']
                and subject == self.c.guard.successor_subject(self.c.task_id, coordination['requirement'], payload['predecessor'], typed(Action, coordination['action'])),
                'Current local successor lacks its original positive failure or unchanged source')
        elif kind == "task-resources":
            fields(payload, 'operation operands')
            operation, operands = payload['operation'], payload['operands']
            profile = self.c.personal.plan.get('execution_semantics', {})
            require(self.c.recoverable() and profile.get('version') == 2 and operation == 'admit'
                and purpose == 'task-resources/admit' and body['principal'] == 'personal:operator'
                and operands == dict(network_requests=profile['runtime_limits']['request_limit'], reconciliations=profile['reconciliations'])
                and subject == self.c.guard.task_resource_subject(self.c.task_id, operation, operands),
                'Original task resource admission differs from approved prospective contract')
        elif kind == "local-settlement":
            fields(payload, "label facts")
            coordination = self.c.record()["coordination"]
            require(self.c.recoverable() and coordination is not None and coordination["label"] == payload["label"]
                and body["principal"] == "personal:local-runtime" and purpose == "settlement"
                and payload["facts"] == self.c.local_attempt_facts(coordination, observed_at=payload["facts"]["observed_at"])
                and subject == self.c.guard.settlement_subject(self.c.task_id, coordination["requirement"],
                    typed(Permit, coordination["permit"]), payload["facts"]), "Original native local settlement differs")
        elif kind == "local-readback":
            fields(payload, 'label id')
            coordination = self.c.record()['coordination']
            require(self.c.recoverable() and self.c.personal.plan['execution_semantics']['version'] == 2
                and coordination is not None and coordination['label'] == payload['label']
                and body['principal'] == 'personal:local-runtime' and purpose == 'task-resources/charge',
                'Original bounded local readback owner differs')
            self.c.original_local_execution(coordination).stopped()
            rows = coordination.get('readbacks', [])
            require(type(rows) is list and len(rows) <= self.c.personal.plan['execution_semantics']['reconciliations'],
                'Original finite local readback inventory differs')
            for index, row in enumerate(rows):
                fields(row, 'id clock phase')
                require(row['id'] == digest({'local-readback': coordination['permit']['token'], 'ordinal': index})
                    and row['phase'] in ('PREPARED', 'SUBMITTED')
                    and (row['clock'] is None and row['phase'] == 'PREPARED' or row['clock'] is not None
                        and row['clock']['kind'] == 'CLEANUP' and row['clock']['limit_ms'] == 5000 and row['clock']['limit_source'] == 'ATTEMPT'),
                    'Original finite readback intent changed')
                from .guard_schema import attempt_clock
                if row['clock'] is not None:attempt_clock(row['clock'])
            require(sum(r['id'] == payload['id'] for r in rows) == 1 and subject == self.c.guard.task_resource_subject(
                self.c.task_id, 'charge', dict(id=payload['id'], network_requests=0, reconciliations=1)),
                'Original local readback charge differs')
        elif kind == "check-policy":
            from .project_validation import policy_subject
            from .project_validation_types import EvidencePolicy
            policy = typed(EvidencePolicy, payload["policy"])
            plan = typed(Plan, payload["plan"])
            require(purpose == "project-validation/policy" and policy.evidence is None
                    and policy.checks == self.c.checks() and subject == policy_subject(plan, policy)
                    and plan.request.operation == Operation.VALIDATE, "Native check policy differs from approved names/origins")
        elif kind == "native-checks":
            from .project_validation import observation_subject
            from .project_validation_types import ObservationQuery, ProjectObservation
            query, observed = typed(ObservationQuery, payload["query"]), typed(ProjectObservation, payload["observation"])
            require(purpose == "project-validation/observation" and observed.evidence is None
                    and query.request.repository_id == self.c.personal.repository_id
                    and query.request.revision == self.c.revision() and subject == observation_subject(query, observed)
                    and 0 <= self.c.clock() - observed.observed_at <= 300,
                    "Native check observation is stale or for another source")
        else:
            raise ADPError("Unsupported personal evidence kind")

    def operator_evidence(self, purpose, subject, context):
        require(purpose == "admission", "No blanket personal operator attestation")
        return self._proof(purpose, subject, "admission", context, "personal:operator")

    def source(self, provider, claim, snapshot):
        return replace(claim, evidence=self._proof("policy/" + claim.kind.lower(), provider.source_subject(claim, snapshot),
            "source", {"claim": data(claim), "snapshot": data(snapshot), "digest": claim.document_digest}, "personal:operator"))


    def _source_verifier(self, provider, callback):
        """Recognize only our actual closed source-stage implementation."""
        from types import CodeType, FunctionType
        if type(self) is not PersonalAuthority or type(callback) is not FunctionType:
            return False
        codes = tuple(c for c in PersonalAuthority._sources.__code__.co_consts
                      if type(c) is CodeType and c.co_name == "verify")
        if len(codes) != 1 or callback.__code__ is not codes[0]:
            return False
        cells = dict(zip(callback.__code__.co_freevars, (c.cell_contents for c in callback.__closure__)))
        return cells.get("self") is self and cells.get("provider") is provider and cells.get("active") is True

    def _sources(self, provider, snapshot, *, build=None, claims=None):
        """One closed source stage; default and batched reads share _verify."""
        from .storage import lock_identity
        owning = self.c.memory._owning_view()
        require(type(self) is PersonalAuthority and provider.authority is self
                and owning is not None and owning["lease"] is not None
                and ((claims is None and build is None) or
                     (type(claims) is tuple and all(type(c) is SourceClaim for c in claims) and callable(build))),
                "Exact local personal source stage required")
        capture = {} if self.c.episode else None
        qualified, failure, active = None, None, True
        actual_snapshot, identity = digest(snapshot), self.c.memory._view_identity()
        view_lock, actual_lock = owning["lock"], lock_identity(self.c.memory.control)

        def qualify():
            nonlocal qualified, failure
            if failure is not None:
                raise failure
            if qualified is None:
                try:
                    observed = self.c.live(_history_capture=capture) if capture is not None else self.c.live()
                    consent, choices = deepcopy(self.c.personal.intent), deepcopy(self.c.personal.plan)
                    original = deepcopy(self.c.original_approval())
                    self.c.memory.observation(_observed=observed)
                    require(self.c.personal.intent == consent and self.c.personal.plan == choices,
                            "Consent changed while qualifying original source judgment")
                    worker_scope = self.c.workers._scope()
                    require(worker_scope is not None, "Current owning Worker qualification required")
                    qualified = observed, original, consent, choices, worker_scope
                except BudgetRefusal:
                    raise
                except (ADPError, OSError, KeyError, ValueError, TypeError) as error:
                    failure = error
                    raise
            return qualified

        try:
            if claims is not None:
                observed, original, _, _, _ = qualify()
                provider.sources = tuple(replace(claim, evidence=self._proof("policy/" + claim.kind.lower(),
                    provider.source_subject(claim, snapshot), "source",
                    {"claim": data(claim), "snapshot": data(snapshot), "digest": claim.document_digest},
                    "personal:operator", _observed=observed, _history_capture=capture,
                    _source_original=original)) for claim in claims)
            sources = provider.sources
            issued = tuple((source.evidence, "policy/" + source.kind.lower(), provider.source_subject(source, snapshot))
                           for source in sources)

            def verify(evidence, *, purpose, subject):
                require(active and self.c.memory._view_identity() == identity
                        and self.c.memory._owning_view() is owning and owning["lock"] is view_lock
                        and lock_identity(self.c.memory.control) is actual_lock
                        and provider.authority is self and provider.sources == sources
                        and digest(snapshot) == actual_snapshot and (evidence, purpose, subject) in issued,
                        "Source verifier belongs only to its active exact source stage")
                try:
                    observed, original, _, _, _ = qualify()
                    return self._verify(evidence, purpose=purpose, subject=subject,
                        _observed=observed, _history_capture=capture, _source_original=original)
                except BudgetRefusal:
                    raise
                except (ADPError, OSError, KeyError, ValueError, TypeError):
                    return False

            result = (provider.inspect_repository(_snapshot=snapshot, _verify=verify) if build is None
                      else build(qualified[0], verify))
            require(provider.authority is self and provider.sources == sources and digest(snapshot) == actual_snapshot
                    and ((build is None and type(result) is Inspection and result.snapshot == snapshot)
                         or (build is not None and type(result) is Plan and result.snapshot_digest == actual_snapshot)),
                    "Source stage escaped its exact provider/snapshot")
            if qualified is not None:
                observed, original, consent, choices, worker_scope = qualified
                require(self.c.memory._owning_view() is owning and owning["lock"] is view_lock
                        and lock_identity(self.c.memory.control) is actual_lock,
                        "Source observation owning lifetime changed")
                from .accounting_policy import entry
                continuation = entry(observed["state"])
                if self.c.episode or (continuation is not None and
                        key(self.c.task_id) == continuation["child_task"]):
                    # Preserve the separately qualified historical activation
                    # callback; ordinary inactive original Guards are entirely
                    # fixed by the equal canonical subject and live window.
                    current = self.c.memory.observation(_observed=observed)
                    self.c.workers.accounted(original, current)
                try:
                    if worker_scope["runtime"].get(original["request"]["id"]) is not None:
                        runtime, _, _ = self.c.workers._runtime(original)
                    else:
                        runtime = self.c.workers.actual(original, approval=True)
                    require(type(runtime) is RuntimeObservation and runtime.stopped is True
                            and data(runtime) == original["observation"],
                            "Original stopped runtime evidence changed during source qualification")
                except BaseException:
                    self.c.workers._invalidate()
                    raise
                closed = self.c.live(_history_capture=capture) if capture is not None else self.c.live()
                require(closed == observed and self.c.personal.intent == consent and self.c.personal.plan == choices
                        and self.c.record()["original_review"] == original["request"]["id"]
                        and self.c.worker(original["request"]["id"]) == original
                        and self.c.workers._scope() is worker_scope
                        and provider.authority is self and provider.sources == sources
                        and self.c.memory._owning_view() is owning and owning["lock"] is view_lock
                        and lock_identity(self.c.memory.control) is actual_lock
                        and self.c.memory._view_identity() == identity,
                        "Canonical subject or consent changed within source qualification")
            return result
        finally:
            active = False
            qualified = None
    def authorize(self, plan):
        return Authorization(self._proof("policy/operation", PolicyProvider.authorization_subject(plan),
            "operation", {"plan": data(plan)}, "personal:operator"))

    def worker_progress(self, row, observation):
        subject = self.c.guard.progress_subject(self.c.task_id, row["requirement"], typed(Permit, row["permit"]), observation)
        return self._proof("progress", subject, "progress", {"request_id": row["request"]["id"], "observation": data(observation)},
                           "worker:" + row["request"]["id"])

    def worker_attempt(self, purpose, subject, payload):
        return self._proof(purpose, subject, "worker-attempt", payload, "personal:operator")

    def worker_settlement(self, row, facts):
        subject = self.c.guard.settlement_subject(self.c.task_id, row["requirement"], typed(Permit, row["permit"]), facts)
        return self._proof("settlement", subject, "worker-settlement", {"request_id": row["request"]["id"], "facts": facts}, "personal:runtime")

    def task_clock(self, operation, operands):
        subject = self.c.guard.clock_subject(self.c.task_id, operation, operands)
        return self._proof("task-clock/" + operation, subject, "task-clock", {"operation": operation, "operands": operands}, "personal:operator")

    def local_stage(self, coordination):
        from .guard_types import Action
        logical = digest({"task": self.c.task_id, "label": coordination["label"], "context": coordination["context"]})
        subject = self.c.guard.logical_stage_subject(self.c.task_id, coordination["requirement"], logical, typed(Action, coordination["action"]))
        return logical, self._proof("logical-stage", subject, "local-stage", {"label": coordination["label"]}, "personal:operator")

    def local_clock(self, coordination):
        permit, seconds = typed(Permit, coordination["permit"]), coordination["action"]["seconds"]
        subject = self.c.guard.dispatch_clock_subject(self.c.task_id, coordination["requirement"], permit, "LOCAL", seconds)
        return self._proof("dispatch-clock", subject, "local-clock",
            {"label": coordination["label"], "permit": data(permit), "seconds": seconds}, "personal:operator")

    def local_successor(self, coordination):
        subject = self.c.guard.successor_subject(self.c.task_id, coordination['requirement'], coordination['predecessor'], typed(Action, coordination['action']))
        return self._proof('successor', subject, 'local-successor',
            dict(label=coordination['label'], predecessor=coordination['predecessor']), 'personal:operator')

    def task_resources(self, operation, operands):
        subject = self.c.guard.task_resource_subject(self.c.task_id, operation, operands)
        return self._proof('task-resources/' + operation, subject, 'task-resources',
            dict(operation=operation, operands=operands), 'personal:operator')

    def local_readback(self, coordination, entry):
        operands = dict(id=entry['id'], network_requests=0, reconciliations=1)
        subject = self.c.guard.task_resource_subject(self.c.task_id, 'charge', operands)
        return self._proof('task-resources/charge', subject, 'local-readback',
            dict(label=coordination['label'], id=entry['id']), 'personal:local-runtime')

    def local_settlement(self, coordination, facts):
        subject = self.c.guard.settlement_subject(self.c.task_id, coordination["requirement"], typed(Permit, coordination["permit"]), facts)
        return self._proof("settlement", subject, "local-settlement", {"label": coordination["label"], "facts": facts}, "personal:local-runtime")

    def check_policy(self, plan, policy):
        from .project_validation import policy_subject
        return replace(policy, evidence=self._proof("project-validation/policy", policy_subject(plan, policy),
            "check-policy", {"plan": data(plan), "policy": data(policy)}, "personal:operator"))

    def native_observation(self, query, observation):
        """Installed native adapter callback only; never a worker-reported PASS."""
        from .project_validation import observation_subject
        return self._proof("project-validation/observation", observation_subject(query, observation), "native-checks",
            {"query": data(query), "observation": data(observation)}, "personal:native-github")
