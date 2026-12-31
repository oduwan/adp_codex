"""Personal product authority verifies actual local receipts, never credentials."""
from __future__ import annotations

from dataclasses import replace
from copy import deepcopy
import re

from .discovery_schema import digest, typed
from .errors import ADPError
from .discovery_types import Identity, Issue
from .github_product import DelegationProfile, delegation_subject
from .guard_types import ActionKind, Observation, Outcome, Permit, ProgressKind, DecisionKind, data
from .execution_policy import ReservedSafety
from .execution_types import RuntimeObservation, RuntimeStatus
from .personal_git import administration
from .personal_enrollment import governance
from .personal_authority import PersonalAuthority
from .personal_runner import PersonalCoordinator
from .policy import PolicyProvider
from .policy_types import (Operation, Plan, ProjectCheck, ProjectQualifications, Protection,
    Qualifications, RepositorySnapshot, Review, SourceClaim, SourceKind, Task)
from .project_validation import observation_subject, policy_subject
from .project_validation_types import EvidencePolicy, ObservationQuery, Phase, ProjectObservation, RequiredCheck
from .schema import require, fields, key
from .runtime_limits import check_observation, causal_details, causal_require, current_budget


class ProductCoordinator(PersonalCoordinator):
    def worker_accounted(self, worker):
        if not self.episode and worker["purpose"] == "product" and getattr(self, "product", None) is not None:
            return self.product.finalize_review(worker)
        return super().worker_accounted(worker)

    def status(self):
        result = super().status()
        if getattr(self, "product", None) is not None and result.get("memory_health") == "SYNCED":
            observed = self.memory.inspect()
            unavailable = {"status": "OBSERVATION_UNAVAILABLE", "permission_to_continue": "NOT_GRANTED_BY_RESULT"}
            if observed.get("checkpoint") != result["memory_checkpoint"] or observed["health"] != "SYNCED":
                return {"mode": "PERSONAL", "status": "OBSERVATION_UNAVAILABLE", "foreground": "UNKNOWN"}
            if not observed["local_owner"]:
                retained = [w for w in result["workers"] if w["role"] == "product"]
                result["product_review"] = {**unavailable, "reason": "OWNER_NOT_ACTIVE",
                    "retained_worker": retained[-1] if retained else None}
            else:
                try:
                    result["product_review"] = self.product.review_status()
                except (ADPError, OSError, KeyError, TypeError, ValueError):
                    result["product_review"] = {**unavailable, "reason": "RETAINED_EVIDENCE_UNVERIFIED"}
            try:
                self.memory._view_boundary(observed)  # No mixed canonical status prefix.
            except ADPError:
                return {"mode": "PERSONAL", "status": "OBSERVATION_UNAVAILABLE", "foreground": "UNKNOWN"}
        return result

    def _advance_native(self, transport):
        """Existing bounded native transport; no publication/feature required."""
        from .network_git import GitHubCAS, GitHubTarget
        from .personal_product_http import PersonalProductTransport
        p = self.personal.plan
        target = GitHubTarget(self.personal.repository_id, p["repository"]["node_id"], p["repository"]["database_id"],
            *p["repository"]["name"].split("/"), p["feature"]["branch"])
        http = transport or PersonalProductTransport(target, protected_roots=(self.personal.directory,
            self.personal.feature, p["checkout"]["path"]))
        service = GitHubCAS(target, http, personal=True, clock=self.clock)
        service.personal_context = (p["repository"], p["owner"])
        service.bind_control(self.memory.control)
        return target, http, service

    def _advance_proposal(self, choices, transport, *, _consent=None, _lease=None, _preview=False):
        from .personal_runner import AdvanceSelection
        from .network_git import GitHubCAS, GitHubTarget
        from .personal_product_http import PersonalProductTransport, PersonalProjectRead
        from .personal_product_policy import observe_policy, product_text
        from .personal_publication import read_originals, WARRANT, POLICY_ASSENT
        from .personal_github import owned_repository
        from .personal_rules import PERSONAL_REF_QUERY, ref_value, inspect_ref
        from .personal_storage import read_private
        from .personal_product import PersonalProduct
        require(type(choices) is AdvanceSelection, "Exact typed advance choices required")
        selected = choices.values()
        if choices.operations == ("NEXT",) and choices.stop_after == "NEXT":
            return self._advance_next_proposal(choices, transport)
        disposition = (self.record() or {}).get("disposition")
        if disposition is not None:
            if "NEXT" in choices.operations and choices.stop_after == "NEXT":
                return self._advance_next_proposal(choices, transport)
            return {"status": disposition["kind"], "completion": "NOT_ACCEPTED",
                "next_action": "PROPOSE_CURRENT_NEXT", "successor_execution": "NOT_AUTHORIZED"}, None, None
        accepted = self.track.accepted(typed(Issue, self.personal.intent["original"]).identity) if self.track is not None else None
        if accepted is not None and choices.stop_after not in ("REPORT", "NEXT"):
            return {"status": "ACCEPTED_COMPLETION", "result": accepted,
                "next_decision": "REVIEW_ORIGINAL_REPORT"}, None, None
        if choices.stop_after == "NEXT" and accepted is not None:
            return self._advance_next_proposal(choices, transport)
        if "PR" in choices.operations:
            product_text(choices.title, choices.body)
        canonical = self.memory.observation()
        checkpoint = canonical['checkpoint']
        invocation, _ = self.invocation(replan_code=choices.replan_code, resolve_development=choices.resolve_development,
            **({'_decision':_consent['approval']} if _consent is not None else {}))
        p = self.personal.plan
        target, http, service = self._advance_native(transport)
        read = PersonalProjectRead(service)
        # A distinct bounded admission observation, never the lifecycle Budget.
        if _consent is not None:
            from .runtime_limits import attempt_remaining
            task = self.memory.observation()['tasks'][key(self.task_id)]
            interval = task['execution_clock']['open']
            preparation = {'kind':'PREPARATION', 'domain':interval['domain'], 'started_ms':interval['started_ms'],
                'limit_ms':interval['recovery_ms'], 'limit_source':'PREPARATION'}
            seconds = min(attempt_remaining(preparation), self.guard._task_remaining(task, require_active=True)) / 1000
        else:seconds = p['window']['expires_at'] - self.clock()
        with service.bounded(name="personal.advance_preview", seconds=seconds):
            repo = {}
            owner = owned_repository(read, p["repository"]["name"], self.personal.repository_id, _repository=repo)
            require(owner == p["owner"] and owner["push_access"] and repo.get("node_id") == target.node_id
                    and repo.get("default_branch") == p["repository"]["default_branch"], "Advance repository/owner changed")
            old = inspect_ref(service, writable=True, _identity=(repo, owner))
            remote = service._repository(PERSONAL_REF_QUERY, {"ref": target.ref})
            base_ref = "refs/heads/" + p["repository"]["default_branch"]
            base = ref_value({"ref": remote.get("defaultBranchRef")}, p["repository"]["default_branch"])
            require(base is not None and ref_value(remote, target.branch) == old, "Advance ref observations differ")
            policy = observe_policy(read, target, base_ref, personal=(p["repository"], p["owner"]),
                expected_sha=base, expected_head=old, service=service, _identity=(repo, owner),
                material=PersonalProduct.material_policy(self))
            if (self.personal.state / "product.json").exists():
                PersonalProduct(self, transport=transport)
            issues = []
            read_originals(read, self.personal.repository_id, p["repository"]["name"],
                (target.api + "/issues/" + str(p["issue"]),), clock=self.clock,
                request_limit=service.limits.request_limit, _issues=issues)
            require(len(issues) == 1, "Advance original scope unavailable")
            changed = None
            report = read_private(self.personal.state / "report.json", optional=True)
            if report is not None and report["after"] is not None:
                require(self.track is not None, "Original reported track required")
                self.track.original_issue(issues[0].identity, issues[0])
            else:
                from .personal_storage import PersonalBlocked
                try:
                    self.original_matches(issues[0])
                except PersonalBlocked as error:
                    if (error.reason != "WORK_CONTRACT_CHANGED" or "RUN" not in choices.operations
                            or any(w["purpose"] == "original" for w in self.workers.records())):
                        raise
                    # Preview current requirements within the existing finite
                    # paths/roles; actual RUN reconciles before its first Scope.
                    # No old token or already-used judgment is retargeted.
                    changed = issues[0]
            from .discovery_schema import work_contract
            current_work = work_contract(issues[0], **p["contract_policy"])
            external = {"base_ref": base_ref, "base_sha": base, "expected_old": old, "policy": policy,
                "feature_policy": service.personal_policy, "credential_provenance": http.credential_provenance,
                "merge_methods": [m for m, k in (("merge", "allow_merge_commit"), ("squash", "allow_squash_merge")) if repo.get(k) is True]}
            binding = http.credential_binding
        if _preview and "RUN" in choices.operations:
            self.preview_scope(changed)
        if _consent is not None:attempt_remaining(preparation)
        require(self.memory.observation()["checkpoint"] == checkpoint, "Advance canonical subject changed")
        retained = {name: digest(read_private(self.personal.state / name, optional=True))
            for name in ("product.json", "publication.json", "report.json", "track-link.json", "next-intent.json")}
        view = {"invocation": invocation, "selection": selected, "external": external, "retained": retained,
            "original": current_work, "original_witness": digest(self.personal.intent["original"]),
            "governance": self.personal.intent["governance"],
            "paths": p["paths"], "window": p["window"], "backup_repository": p["backup_repository"],
            "runtime_limits": service.limits.values(), "publication_warrant": WARRANT, "publication_rules_assent": POLICY_ASSENT,
            "report_rule": "Existing PersonalReport accepted-completion summary, original Issue target only; no closure/edit",
            "future_source": "Only the exact independently reviewed source produced by this admitted RUN/CORRECT",
            "acceptance": "Separate actual observed completion token required", "successor": "Separate exact NEXT/setup tokens; no child Worker"}
        product = getattr(self, 'product', None)
        if _consent is not None and type(product) is PersonalProduct:
            observed = self.memory.observation()
            row = product.record(_observed=observed)
            recovery = product.settled_review(self, row, observed)
            if recovery is not None:
                original = row['execution'][-1]
                require(choices.operations == ('REVIEW',) and choices.stop_after == 'REVIEW'
                        and choices.reassess_review == (original['view'].get('reassessment') or {}).get('request_id'),
                        'Select REVIEW alone for the original Product nonlaunch')
                require(binding == original['binding'] and old == original['view']['revision']
                        and all(external[k] == original['view']['facts'][k] for k in ('base_ref', 'base_sha', 'policy')),
                        'Current Product material differs from the original nonlaunch')
                view['product_recovery'] = recovery
        if choices.reassess_review is not None:
            require(product is not None, 'Current Product Review required')
            product.reassessment(choices.reassess_review, proposing='product_recovery' not in view)
        if _consent is not None:
            from .personal_continuation import _subject
            _, subject = _subject(self, _fence=False, _clock=True)
            view['window'] = {k:v for k,v in p['window'].items() if k not in ('issued_at','expires_at','nonce')}
            view['current_consent'] = {'previous':digest(_consent),
                'seconds':_consent['expires_at'] - _consent['issued_at'], 'github_ci':_consent['ci'],
                'subject':{k:v for k,v in subject.items() if k != 'checkpoint'},
                'machine_window':'STARTS_AFTER_CURRENT_REVALIDATION', 'task_allowance':'CUMULATIVE_UNCHANGED'}
        identity = typed(Issue, self.personal.intent["original"]).identity
        if self.track is not None and self.track.completion_path(identity).exists():
            accepted = self.track.accepted(identity, transport=transport, runtime=self.runtime)
            require(accepted is not None, "Current accepted completion unavailable")
            view["accepted_completion"] = digest(accepted)
        elif choices.confirm_acceptance:
            from .personal_product import PersonalProduct
            require(self.track is not None, "Completion requires the current selector and retained track")
            completion = self.track.completion_preview(PersonalProduct(self, transport=transport), _lease=_lease)
            require(choices.completion_reviewed == completion["approval"], "Actual accepted-completion proposal changed")
            view["completion"] = completion
        answer = view
        if self.recoverable() and "completion" in view:
            # Track's material decision already binds the completion evidence.
            # The displayed checkpoint and machine expiry are observations of
            # this preparation, which can change when the answer is resumed.
            answer = {**view, "completion": view["completion"]["approval"]}
            if _consent is None:
                # The original timed enrollment also charges its cold preview.
                # Bind canonical material instead of the resulting Git revision.
                task_key = key(self.task_id)
                task = canonical["tasks"][task_key]
                clock = task["execution_clock"]
                terms = {name: clock[name] for name in ("schema_version", "allowance_ms", "waiting", "reset") if name in clock}
                terms["active_decision"] = (clock["open"] or {}).get("decision")
                material = {"state": {k: v for k, v in canonical["state"].items() if k != "revision"},
                    "tasks": {**canonical["tasks"], task_key: {**task, "execution_clock": terms}}}
                answer["invocation"] = {k: v for k, v in invocation.items() if k != "checkpoint"}
                answer["invocation"]["canonical_subject"] = digest(material)
        return view, "personal-advance:" + digest({"view": answer, "credential": binding}), binding

    def _advance_next_proposal(self, choices, transport):
        """Accepted predecessor/current successor source, never new RUN consent."""
        from pathlib import Path
        from .git import value
        from .personal_report import PersonalReport
        from .personal_storage import read_private
        require(self.track is not None, "NEXT requires the current selector and retained track")
        reader = PersonalReport.for_next(self, transport=transport)
        http, service = reader.transport, reader.service
        retained = self.track.next_record()
        if retained is not None:
            # A durable handoff is an existing subject, including after release.
            # Foreground advance never retries it or issues replacement tokens.
            if choices.next_choices is not None:
                result = self.track.next_preview(reader, choices.next_choices, approved=choices.setup_approved)
            else:
                child, complete = self.track.successor(retained["view"])
                if not complete:
                    reader.report_record()
                result = {"status": "NEXT_ALREADY_ENROLLED" if complete else "RECONCILIATION_REQUIRED",
                    "result": {"directory": retained["view"]["plan"]["effects"]["directory"],
                        "approval": retained["approval"], "setup_approval": retained["setup"],
                        "recovery": "Reconnect to the original successor or use original manual NEXT recovery; no new grant."},
                    "approval": None}
                if complete:
                    result["next_decision"] = "RECONNECT_ORIGINAL_SUCCESSOR"
            return result, None, None
        identity = typed(Issue, self.personal.intent["original"]).identity
        original = self.track.accepted(identity)
        require(original is not None or (self.record() or {}).get("disposition") is not None,
                "NEXT requires the actual accepted original predecessor")
        owner = reader.c if original is not None else self
        current_owner = owner.factual() if owner.recoverable() else owner.live()
        self.track._require_next_owner(current_owner)
        invocation = {"operation": "handoff", "checkpoint": current_owner["checkpoint"],
            "generation": current_owner["state"]["generation"], "journal": digest(self.record())}
        p = self.personal.plan
        with service.bounded(name="personal.advance_preview", seconds=None if self.recoverable() else p["window"]["expires_at"] - self.clock()):
            service._check_stop()
            binding = reader.credential_binding()
            if original is not None:
                reader.require_settled()
            current, observation, completed = self.track.status(transport=http)
            accepted = completed.get(identity)
            require(accepted == original, "Accepted completion changed during NEXT")
            disposition = (self.record() or {}).get("disposition")
            settled = next((r for r in current["issues"] if r["identity"] == data(identity)), None)
            cancelled = disposition is not None and disposition["kind"] in ("CANCELLED", "SUPERSEDED")
            require(accepted is not None and accepted["setup"] == self.personal.intent["approval"]
                or cancelled and settled is not None and settled["status"] == disposition["kind"],
                "NEXT requires actual accepted/reported work or an explicitly settled cancellation")
            facts = {"base_ref": "refs/heads/" + p["repository"]["default_branch"],
                "base_sha": self.track.native_base(self, current=True)}
            checkout = observation.checkout
            if current["status"] == "NEXT_SCOPE_REQUIRED" and choices.next_choices is not None:
                self.track.check_next_source(checkout, facts["base_sha"])
                require(not value(Path(p["checkout"]["path"]), "status", "--porcelain", "--untracked-files=all"),
                        "Select the clean current native default/base source; tree equivalence is insufficient")
            final = owner.factual() if owner.recoverable() else owner.live()
            require(final["checkpoint"] == invocation["checkpoint"]
                    and http.credential_binding == binding, "NEXT owning subject or credential changed")
        view = {"subject": "NEXT", "invocation": invocation, "selection": choices.values(),
            "accepted_completion": digest(accepted) if accepted is not None else None,
            "settled_disposition": disposition if accepted is None else None, "report": digest(reader.report_record() if accepted is not None else None),
            "track": current, "snapshot": data(replace(observation.snapshot, observed_at=0)),
            "checkout": checkout, "facts": facts, "window": p["window"],
            "next_intent": digest(read_private(self.personal.state / "next-intent.json", optional=True))}
        stable = {**view, "track": {**current, "native_observed_at": 0}}
        if current["next_issue"] is not None:
            completion_digests = {digest(i): digest(r) for i, r in completed.items()}
            stable["snapshot"] = {**self.track.next_subject(observation.snapshot, current["next_issue"],
                completions=completion_digests), "completions": completion_digests}
        token = "personal-advance:" + digest({"view": stable, "credential": binding})
        view["track"] = self.track.present_status(current, observation.snapshot, completed)
        return view, token, binding

    def _accepted_report(self, choices, transport):
        from .personal_report import PersonalReport
        if (choices.stop_after == 'REPORT' and 'REPORT' in choices.operations
                and PersonalReport.has_terminal_evidence(self.personal, task_id=self.task_id)):
            return PersonalReport(self, transport=transport)
        return None

    def _accepted_completion(self, choices):
        if choices.stop_after not in ('REPORT', 'NEXT') and self.track is not None:
            accepted = self.track.accepted(typed(Issue, self.personal.intent['original']).identity)
            if accepted is not None:
                return {'status': 'ACCEPTED_COMPLETION', 'result': accepted, 'approval': None,
                    'next_decision': 'REVIEW_ORIGINAL_REPORT'}
        return None

    def advance_preview(self, choices, *, transport=None):
        accepted = self._accepted_completion(choices)
        if accepted is not None:return accepted
        report = self._accepted_report(choices, transport)
        if report is not None:
            proposal = report.report_preview()
            approval = 'personal-advance:' + digest({'selection': choices.values(), 'report': proposal['approval']})
            if not self.recoverable() and report.report_record() is None:
                # Carry the existing timed consent so apply can reconstruct its
                # issued/expires/nonce. Retained attempts keep their old token.
                approval += ':' + proposal['approval']
            return {'status': 'ADVANCE_PROPOSED', 'result': {'selection': choices.values(), 'report': proposal['result']},
                'approval': approval}
        if self._durable_advance(choices):
            from .execution_memory import invocation_lock
            from .personal_continuation import _resume_decision, _park, _park_refusal, _subject
            with invocation_lock(self.memory.control, memory=self.memory) as lease:
                if 'REVIEW' in choices.operations:
                    from .personal_product import PersonalProduct
                    PersonalProduct.finish_review_seed_discard(self)
                _subject(self, _fence=False, _clock=True)
                clock = self.memory.observation()['tasks'][key(self.task_id)]['execution_clock']
                pending = clock['waiting']
                require(choices.resolve_development is None or pending is None
                    or pending['choice'].get('operation') == 'advance',
                    'Answer the pending ordinary execution decision before resolution advance')
                choice = self._advance_choice()
                decision = pending['decision'] if pending else digest({'advance':choices.values(), 'setup':self.personal.intent['approval']})
                try:
                    if pending is not None:_resume_decision(self, decision)
                    else:self.open_task_clock()
                    self.preparation_ms(self.memory.observation()['tasks'][key(self.task_id)]['execution_clock'])
                    view, token, _ = self._advance_proposal(choices, transport, _consent=self.personal.grant, _lease=lease, _preview=True)
                    _park(self, token.removeprefix('personal-advance:'), choice)
                except (ADPError, OSError):
                    _park_refusal(self, decision, choice, _lease=lease)
                    raise
        else:
            view, token, _ = self._advance_proposal(choices, transport, _preview=True)
        if token is None:
            return view
        return {"status": "ADVANCE_PROPOSED", "result": view, "approval": token}

    def _durable_advance(self, choices):
        return (self.recoverable() and self.personal.grant is not None
            and self.personal.grant['approval'].startswith('pc2.') and choices.stop_after != 'NEXT'
            and key(self.task_id) in self.memory.observation()['tasks'])

    def _advance_choice(self):
        grant = self.personal.grant
        return {'seconds':grant['expires_at'] - grant['issued_at'], 'github_ci':grant['ci'], 'operation':'advance'}

    def _advance_stage(self, proposal, choices, admitted, binding, transport, revision, old):
        """Check actual existing proposal operands against the reviewed selection."""
        p = self.personal.plan
        require(transport.credential_binding == binding, "Advance credential changed")
        require(proposal.get("revision") == revision == self.revision()
                and proposal.get("source_ref") == "refs/heads/" + p["feature"]["branch"]
                and proposal.get("setup", proposal.get("setup_approval")) == self.personal.intent["approval"],
                "Advance source/enrollment changed")
        if proposal["operation"] == "PUSH":
            require(proposal["expected_old"] == old and proposal.get("plan_policy") == admitted["feature_policy"],
                    "Advance expected-old feature or feature policy changed")
        elif proposal['operation'] != 'REPORT':
            facts = proposal["facts"]
            require(all(facts[k] == admitted[k] for k in ("base_ref", "base_sha", "policy")), "Advance base or policy changed")
            if proposal["operation"] == "PR":
                require(proposal["title"] == choices.title and proposal["body"] == choices.body, "Advance PR text changed")
            if proposal["operation"] == "MERGE":
                require(proposal["method"] == choices.merge_method and proposal["method"] in admitted["merge_methods"],
                        "Advance merge method changed")

    def advance(self, choices, *, reviewed, authorized, transport=None):
        result = None
        handoff = choices.stop_after == "NEXT" and self.track is not None
        try:
            from .execution_memory import invocation_lock
            require(authorized is True, "Separately approve the exact conditional foreground invocation")
            accepted = self._accepted_completion(choices)
            if accepted is not None:return accepted
            report = self._accepted_report(choices, transport)
            if report is not None:
                causal_require(type(reviewed) is str and re.fullmatch(r'personal-advance:[0-9a-f]{64}(?::[^:]{1,144})?', reviewed),
                    'Exact accepted REPORT advance consent required', phase="ADMISSION", invariant="CONSENT_VALIDITY")
                _, carried, inner = reviewed.removeprefix('personal-advance:').partition(':')
                retained = report.report_record()
                approval = (retained["approval"] if retained is not None
                    else report.report_preview(approved=inner if carried else None)["approval"])
                expected = 'personal-advance:' + digest({'selection': choices.values(), 'report': approval})
                if carried:expected += ':' + approval
                causal_require(reviewed == expected, 'Accepted REPORT advance material changed',
                    phase="ADMISSION", invariant="CONSENT_VALIDITY")
                return report.report(reviewed=approval, authorized=True,
                    authorize_memory=choices.authorize_memory, assume_quiescence=choices.assume_quiescence,
                    confirm_rules=choices.confirm_rules, _check_retained_binding=True)
            if handoff:
                if self.track.next_record() is not None:
                    # Validate the selection without a released-owner lease or automatic retry.
                    return self.advance_preview(choices, transport=transport)
                handoff = (choices.operations == ("NEXT",) or (self.record() or {}).get("disposition") is not None
                    or self.track.accepted(typed(Issue, self.personal.intent["original"]).identity) is not None)
                if handoff and transport is None:
                    from .personal_report import PersonalReport
                    transport = PersonalReport.for_next(self, transport=None).transport
            from contextlib import nullcontext
            with invocation_lock(self.memory.control, memory=self.memory) as lease, (
                    nullcontext() if handoff else self.task_clock_boundary(lease)):
                if not handoff and 'REVIEW' in choices.operations:
                    from .personal_product import PersonalProduct
                    PersonalProduct.finish_review_seed_discard(self)
                if choices.resolve_development is not None:
                    pending = self.memory.observation()['tasks'][key(self.task_id)]['execution_clock']['waiting']
                    require(pending is None or pending['choice'].get('operation') == 'advance',
                        'Answer the pending ordinary execution decision before resolution advance')
                durable = self._durable_advance(choices)
                choice = self._advance_choice() if durable else None
                decision = reviewed.removeprefix('personal-advance:') if durable and type(reviewed) is str else None
                if decision is not None and choices.operations == ('REVIEW',) and choices.stop_after == 'REVIEW':
                    from .personal_product import PersonalProduct
                    observed = self.memory.observation()
                    clock = observed['tasks'][key(self.task_id)]['execution_clock']
                    consumed = ((clock['last'] or {}).get('decision') or {}).get('decision')
                    if clock['open'] is None and clock['waiting'] is None and consumed == decision:
                        row = PersonalProduct.retained_record(self, _observed=observed)
                        require(not row or not row['execution'] or row['execution'][-1]['phase'] != 'COMPLETE',
                                'Original REVIEW decision was consumed; observe its retained result')
                failure = None
                bound = None
                try:
                    if durable:
                        from .personal_continuation import _revalidate, _subject, machine_admission
                        require(decision is not None, 'Exact advance approval required')
                        bound = _revalidate(self, decision, choice)
                        clock = self.memory.observation()['tasks'][key(self.task_id)]['execution_clock']
                        consent = self.personal.grant
                        old_state, old_tasks = self.memory._read_ref(consent['checkpoint'])
                        prior = old_tasks[key(self.task_id)].get('execution_clock', {}).get('open')
                        if prior is not None and prior['id'] == clock['open']['id']:
                            consent = old_state['execution']['personal_grant']
                        view, token, binding = self._advance_proposal(choices, transport, _consent=consent, _lease=lease)
                    else:
                        view, token, binding = self._advance_proposal(choices, transport, _lease=lease)
                    if token is None:
                        return view
                    require(token == reviewed, "Advance changed under the original invocation lease")
                    if durable:
                        _, subject = _subject(self, _fence=False)
                        machine_admission(self, subject, bound, current_decision=True)
                        if self.track is not None:self.track.personal = self.personal
                        if getattr(self,'product',None) is not None:
                            from .personal_product import PersonalProduct
                            PersonalProduct(self, transport=transport)
                    result = self._advance_selected(choices, view, binding, lease, transport)
                    if durable and view.get('product_recovery') is None:
                        from .personal_continuation import _park_refusal
                        _park_refusal(self, decision, choice)
                except (ADPError, OSError) as error:
                    failure = error
                    if bound is not None:
                        from .personal_continuation import _park_refusal
                        try:
                            _park_refusal(self, decision, choice, _lease=lease)
                        except (ADPError, OSError) as accounting_error:
                            cause = causal_details(error)
                            if cause is not None:
                                accounting_error.causal = tuple(cause.items())
                                accounting_error.known_result = {
                                    **(getattr(error, "known_result", None) or {}), "task_accounting": "UNCONFIRMED"}
                            raise accounting_error from error
                    raise
                finally:
                    try:
                        if not handoff:
                            self.stop_workers()
                    except (ADPError, OSError) as stop_error:
                        if failure is not None:
                            if isinstance(known := getattr(failure, "known_result", None), dict):
                                stop_error.known_result = known
                            raise stop_error from failure
                        raise
            # NEXT owns its existing separate track/old-owner/child namespace path.
            # Never pass the old owning lease/view through that transition.
            if result["status"] == "NEXT_PROPOSED" and choices.next_reviewed is not None:
                from .personal_report import PersonalReport
                require("NEXT" in choices.operations and choices.authorize_memory,
                        "Separate successor admission is not delegated")
                require(result["result"]["approval"] == choices.next_reviewed
                        and result["result"]["setup_approval"] == choices.setup_approved, "Exact successor approvals changed")
                product = None if view.get("settled_disposition") is not None else PersonalReport.for_next(self, transport=transport)
                if view.get("subject") == "NEXT":
                    owner = product.c if product is not None else self
                    owner.factual() if owner.recoverable() else owner.live()
                    actual_transport = product.transport if product is not None else self._advance_native(transport)[1]
                    require(actual_transport.credential_binding == binding, "NEXT credential changed before handoff")
                return self.track.next(product, choices.next_choices,
                    reviewed=choices.next_reviewed, setup_approval=choices.setup_approved, authorized=choices.authorize_memory)
            return result

        except (ADPError, OSError, ValueError, TypeError, KeyError) as error:
            if isinstance(result, dict):
                self.retain_effect_refusal(error, result.get("result"))
            if handoff or callable(getattr(getattr(self, 'product', None), 'accepted_result', None)):
                raise  # REPORT failure is not a request to replay product/Worker status.
            if getattr(error, "known_result", None) is not None or causal_details(error) is not None:
                raise  # The current refusal already has evidence. Status is a separate observation.
            try:
                error.known_result = self.status()
            except (ADPError, OSError, ValueError, TypeError, KeyError):
                pass
            raise

    def _advance_selected(self, choices, view, binding, lease, transport):
        from .personal_product import PersonalProduct
        from .personal_publication import PersonalPublication
        from .personal_report import PersonalReport
        stages = "RUN PUSH PR CI REVIEW MERGE COMPLETE REPORT NEXT".split()
        through = stages.index(choices.stop_after)
        history = []
        def stop(status, detail=None, *, next_decision=None):
            result = {"status": status, "result": detail, "stages": history,
                "expires_at": self.personal.plan["window"]["expires_at"], "successor_execution": "NOT_AUTHORIZED"}
            if next_decision is not None:
                result["next_decision"] = next_decision
            return result
        if view.get("subject") == "NEXT":
            if view["track"]["status"] != "NEXT_SCOPE_REQUIRED" or choices.next_choices is None:
                return stop(view["track"]["status"], view["track"])
            report = None if view.get("settled_disposition") is not None else PersonalReport.for_next(self, transport=transport)
            proposal = self.track.next_preview(report, choices.next_choices, approved=choices.setup_approved)
            owner = report.c if report is not None else self
            owner.factual() if owner.recoverable() else owner.live()
            actual_transport = report.transport if report is not None else self._advance_native(transport)[1]
            require(actual_transport.credential_binding == binding, "NEXT credential changed during preview")
            return stop(proposal["status"], proposal)
        def permitted(stage):
            return stage in choices.operations and stages.index(stage) <= through
        def reached_stage(stage, result):
            evidence = {k: result[k] for k in ("action", "accounting", "stopped", "effect_evidence",
                "external_observation", "product_acceptance")
                if k in result}
            verdict = result.get("verdict")
            if isinstance(verdict, dict):
                evidence["verdict"] = {k: verdict[k] for k in ("outcome", "approved") if k in verdict}
            history.append({"stage": stage, "status": result["status"], "revision": self.revision(), **evidence})
        observed = self.live()
        from .personal_storage import read_private
        actions = observed["state"]["execution"]["actions"]
        pending = [{"action": identifier, "operation": a["operation"], "phase": a["status"]} for identifier, a in actions.items()
            if a["task_key"] == key(self.task_id) and not self.guard.settled_action(a)]
        product = read_private(self.personal.state / "product.json", optional=True)
        if product is not None:
            product = PersonalProduct.retained_record(self)
        recovery = view.get('product_recovery')
        incomplete = [e for e in product['execution'] if e['phase'] not in ('COMPLETE', 'INTERRUPTED')] if product else []
        if recovery is not None:
            require(choices.operations == ('REVIEW',) and through == 4
                    and recovery == PersonalProduct.settled_review(self, product, observed),
                    'Original Product nonlaunch changed before recovery')
            incomplete = []  # settled_review proved the sole exact incomplete entry.
        retained = [{"approval": e["approval"], "operation": e["view"]["operation"], "phase": e["phase"]} for e in incomplete]
        intents = list(product["intents"]) if product else []
        report = read_private(self.personal.state / "report.json", optional=True)
        publication = read_private(self.personal.state / "publication.json", optional=True)
        if report:
            intents.append(report)
        if publication:
            intents.append({**publication, "action": publication["action_id"]})
        retained += [{"approval": e["approval"], "operation": e["view"]["operation"],
            "action": e["action"], "phase": actions.get(e["action"], {}).get("status", "PRIVATE_INTENT")}
            for e in intents if e["action"] not in actions or not self.guard.settled_action(actions[e["action"]])]
        workers = self.workers.records()
        unsettled = [w["request"]["id"] for w in workers if not self.workers.settled(w, _observed=observed)]
        recovering = None
        if choices.replan_code is not None:
            replan_binding = view["invocation"]["replan_code"]
            require(replan_binding == self.code_replan(choices.replan_code), "Code replan predecessor changed")
            children = [w for w in workers if w["purpose"] == "code" and w["context"].get("code_replan") == replan_binding]
            if len(children) == 1 and children[0]["phase"] in ("SEED", "PREPARED"):
                recovering = children[0]
                self.workers._not_started(recovering)  # Only this exact unsubmitted request may continue.
                unsettled = [identifier for identifier in unsettled if identifier != recovering["request"]["id"]]
        if choices.resolve_development is not None:
            evidence_binding = view["invocation"]["evidence_resolution"]
            require(evidence_binding == self.development_resolution(choices.resolve_development), "Evidence-resolution material changed")
            children = [w for w in workers if w["purpose"] == "develop" and w["context"].get("evidence_resolution") == evidence_binding]
            tail = self.workers.physical_tail(children)
            if tail is not None and tail["phase"] in ("SEED", "PREPARED"):
                recovering = tail
                self.workers._not_started(recovering)
                unsettled = [identifier for identifier in unsettled if identifier != recovering["request"]["id"]]
        if pending or retained or unsettled or (self.record() or {}).get("coordination"):
            return stop("RECONCILIATION_REQUIRED", {"actions": pending,
                "executions": retained,
                "requests": unsettled})
        for identifier, item in observed["state"]["progress_guard"]["requirements"].items():
            if key(self.task_id) in item["tasks"]:
                if recovering is not None and identifier == recovering["requirement"] and item["active"] is not None:
                    continue  # code_replan authenticated its live original permit; allocate no replacement.
                self.allowed(identifier, _observed=observed)
        if recovery is not None:
            f = PersonalProduct(self, transport=transport)
            revision = self.revision()
            result = f._recover_review(recovery, reassess_review=choices.reassess_review, _lease=lease,
                validate=lambda proposal: self._advance_stage(
                    proposal, choices, view['external'], binding, f.transport, revision, revision))
            reached_stage('REVIEW', result)
            return stop(result['status'], result)
        if self.record() is None or self.record()["phase"] != "LOCAL_DRAFT_CODE_REVIEWED":
            if not permitted("RUN"):
                return stop("NOT_DELEGATED", "RUN")
            _, run_token = self.invocation(replan_code=choices.replan_code, resolve_development=choices.resolve_development)
            result = self.run(reviewed=run_token, authorized="RUN" in choices.operations, _lease=lease,
                _work=view["original"], replan_code=choices.replan_code, resolve_development=choices.resolve_development)
            reached_stage("RUN", result)
            if result["status"] != "LOCAL_DRAFT_CODE_REVIEWED":
                return stop(result["status"], result)
            if through == 0:
                return stop(result["status"], next_decision=result.get("next_decision")
                    or (result.get("permission") or {}).get("next_action"))
        revision, old = self.revision(), view["external"]["expected_old"]
        if through == 0:
            return stop("LOCAL_DRAFT_CODE_REVIEWED", next_decision=self.reviewed_source_step(actions, revision))
        effect = dict(authorize_memory=choices.authorize_memory, assume_quiescence=choices.assume_quiescence,
            confirm_rules=choices.confirm_rules, accept_plan_unavailable=choices.accept_plan_unavailable, _lease=lease)
        for attempt in range(self.personal.plan["window"]["developers"]):
            self.live()  # Original enrollment/owner/expiry, not a new window.
            f = PersonalProduct(self, transport=transport) if (self.personal.state / "product.json").exists() else None
            pub = f.publication_backend(transport=transport) if f is not None else PersonalPublication(self, transport=transport)
            current = pub.record()
            if current is None:
                if not permitted("PUSH"):
                    return stop("NOT_DELEGATED", "PUSH")
                proposal = pub.preview(_lease=lease)
                self._advance_stage(proposal["result"], choices, view["external"], binding, pub.transport, revision, old)
                result = pub.publish(reviewed=proposal["approval"], authorized="PUSH" in choices.operations,
                    assume_quiescence=choices.assume_quiescence, confirm_project_rules=choices.confirm_rules,
                    accept_plan_unavailable=choices.accept_plan_unavailable, _lease=lease)
                reached_stage("PUSH", result)
                if result["status"] != "PUBLISHED_UNACCEPTED" or result.get("accounting") != "RECORDED":
                    return stop(result["status"], result)
            else:
                f = PersonalProduct(self, transport=transport)
                accounting, decision = f.effect_state(current, publication=True)
                if accounting != "RECORDED" or decision != DecisionKind.ALLOW:
                    return stop("RECONCILIATION_REQUIRED", {"accounting": accounting, "progress_guard": decision,
                        "approval": current["approval"], "action": current["action_id"]})
                require(current["view"]["revision"] == old == revision, "Previously published source/ref changed")
            old = revision
            f = PersonalProduct(self, transport=transport)  # Actual current stage writer/authority.
            f.predecessors()
            if through == 1:
                return stop("PUBLISHED_UNACCEPTED", next_decision=pub.published_next_decision(actions))
            row = f.record()
            if row is None or row["pull"] is None:
                if not permitted("PR"):
                    return stop("NOT_DELEGATED", "PR")
                result = f._create_pr_stage(authorized="PR" in choices.operations, title=choices.title, body=choices.body,
                    validate=lambda proposal: self._advance_stage(
                        proposal, choices, view["external"], binding, f.transport, revision, old), **effect)
                reached_stage("PR", result)
                if result["status"] != "PR_PRESENT" or result.get("accounting") != "RECORDED":
                    return stop(result["status"], result)
            f.predecessors()
            if through == 2:
                return stop("PR_PRESENT", next_decision="OBSERVE_PRODUCT_AND_CHECK_REQUIREMENTS")
            merge_status = None
            merged = any(a["task_key"] == key(self.task_id) and a["operation"] == Operation.MERGE and a["status"] == "OBSERVED"
                for a in self.memory.observation()["state"]["execution"]["actions"].values())
            if merged or through > 4:
                current_status = f.status(manual_method=choices.merge_method)
                if current_status["status"] in ("MERGED_DELEGATED_VERIFIED", "MERGED_EXTERNALLY_VERIFIED"):
                    merge_status = current_status
                require(not merged or merge_status is not None, "Recorded merge is not currently verified/accounted")
            if merge_status is None:
                row = f.record()
                from .personal_ci import github_ci_required
                ci_required = github_ci_required(self.personal.plan)
                latest = row["gates"][-1] if ci_required and row["gates"] else None
                gate_revision = latest.get("revision", (latest.get("gate") or {}).get("request", {}).get("revision")) if latest else None
                policy = view['external']['policy']
                if latest is not None and gate_revision == revision and f.validation_policy(latest) != policy.get('material',policy['digest']):
                    return stop("POLICY_REASSESSMENT_REQUIRED", "Retained CI/Product evidence belongs to another native policy")
                failed = latest is not None and gate_revision == revision and latest["status"] == "FAIL"
                needs_ci = ci_required and (choices.operations == ('CI',) or latest is None or gate_revision != revision or latest["status"] not in ("PASS", "NOT_REQUIRED")
                    or not 0 <= self.clock() - latest["observed_at"] <= 300)
                ci_result = latest
                if needs_ci and not failed:
                    if not permitted("CI"):
                        return stop("NOT_DELEGATED", "CI")
                    proposal = f.execution_preview("CI", accept_native=choices.accept_native, confirm_no_checks=choices.confirm_no_checks)
                    self._advance_stage(proposal["result"], choices, view["external"], binding, f.transport, revision, old)
                    result = f.execute("CI", reviewed=proposal["approval"], authorized="CI" in choices.operations,
                        accept_native=choices.accept_native, confirm_no_checks=choices.confirm_no_checks, _lease=lease)
                    reached_stage("CI", result)
                    ci_result = result
                    failed = result["status"] == "FAIL"
                    if not failed and result["status"] not in ("PASS", "NOT_REQUIRED"):
                        return stop(result["status"], result)
                if through == 3:
                    if not ci_required:
                        return stop("NOT_REQUIRED", next_decision="REVIEW_PRODUCT_PREVIEW")
                    return stop(ci_result["status"], next_decision=f.ci_next_decision(ci_result))
                review = f.record()["review"]
                changed_review = (review is not None and self.personal.grant is not None
                    and self.worker(review)["context"]["validation_binding"] != f.validation_binding())
                if not failed and (review is None or changed_review or choices.reassess_review is not None):
                    if not permitted("REVIEW"):
                        return stop("NOT_DELEGATED", "REVIEW")
                    result = f._execute_review_stage(authorized="REVIEW" in choices.operations,
                        reassess_review=choices.reassess_review, _lease=lease,
                        validate=lambda proposal: self._advance_stage(
                            proposal, choices, view["external"], binding, f.transport, revision, old))
                    reached_stage("REVIEW", result)
                    failed = f.correction_feedback() is not None
                    if not failed and result["status"] != "PRODUCT_REVIEWED":
                        return stop(result["status"], result)
                if failed or f.correction_feedback() is not None:
                    if "CORRECT" not in choices.operations:
                        return stop("REQUIRES_CORRECTION", f.correction_feedback())
                    counts = self.workers.role_usage();window = self.personal.plan["window"]
                    if (counts["developers"] >= window["developers"]
                        or counts["candidate_reviewers"] >= window["candidate_reviewers"]
                        or counts["code_reviewers"] + 2 > window["code_reviewers"]
                        or (ci_required and self.record()["observations"] + 2 > window["maximum_check_observations"])):
                        return stop("CORRECTION_CAPACITY_EXHAUSTED", "Original allowances cannot cover required independent follow-up")
                    proposal = f.execution_preview("CORRECT")
                    self._advance_stage(proposal["result"], choices, view["external"], binding, f.transport, revision, old)
                    result = f.execute("CORRECT", reviewed=proposal["approval"], authorized="CORRECT" in choices.operations, _lease=lease)
                    reached_stage("CORRECT", result)
                    if result["status"] != "CORRECTED_REQUIRES_NEW_PUBLICATION":
                        return stop(result["status"], result)
                    revision = result["revision"]
                    self.verify_local_review()
                    continue
                if f.record()["review"] is not None and not self.worker(f.record()["review"])["observation"]["result"]["approved"]:
                    return stop("UNKNOWN", f.review_status())
                f.verify_review()
                if through == 4:
                    return stop("PRODUCT_REVIEWED", next_decision="ASSESS_EXACT_MERGE")
                if through > 4:
                    current_status = f.status(manual_method=choices.merge_method)
                    if current_status['status'] in ('MERGED_DELEGATED_VERIFIED','MERGED_EXTERNALLY_VERIFIED'):
                        merge_status = current_status
            elif through <= 4:
                return stop(merge_status["status"], merge_status)
            merged = merge_status is not None
            if not merged:
                if not permitted("MERGE"):
                    return stop("NOT_DELEGATED", "MERGE")
                proposal = f.proposed("MERGE", method=choices.merge_method, delegate=choices.delegate_merge, _lease=lease)
                if proposal["status"] == "WAITING_HUMAN_APPROVAL" or proposal["approval"] is None:
                    return stop(proposal["status"], proposal)
                require(proposal["status"] == "MERGE_PROPOSED" and choices.delegate_merge is True
                        and choices.accept_envelope is True, "Exact delegated MERGE proposal required")
                self._advance_stage(proposal["result"], choices, view["external"], binding, f.transport, revision, old)
                result = f.intent("MERGE", reviewed=proposal["approval"], authorized="MERGE" in choices.operations,
                    method=choices.merge_method, delegate=choices.delegate_merge, accept_envelope=choices.accept_envelope, **effect)
                reached_stage("MERGE", result)
                if result["status"] != "MERGED_DELEGATED_VERIFIED":
                    return stop(result["status"], result)
            if through == 5:
                current = f.status(manual_method=choices.merge_method)
                return stop(current["status"], next_decision=current.get("next_decision"))
            require(self.track is not None, "Completion/REPORT/NEXT require the current selector and retained track")
            identity = typed(Issue, self.personal.intent["original"]).identity
            accepted = self.track.accepted(identity, transport=transport, runtime=self.runtime)
            if accepted is None:
                if not permitted("COMPLETE") or not choices.confirm_acceptance:
                    completion = self.track.completion_preview(f, _lease=lease)
                    return stop("AWAITING_ACCEPTANCE", completion, next_decision="REVIEW_PROJECT_ACCEPTANCE")
                result = self.track.accept_completion(f, reviewed=choices.completion_reviewed,
                    authorized=choices.authorize_memory, confirm_acceptance=choices.confirm_acceptance, _lease=lease)
                reached_stage("COMPLETE", result)
            else:
                result = {"status": "ACCEPTED_COMPLETION", "evidence": digest(accepted),
                    "next_decision": "REVIEW_ORIGINAL_REPORT"}
            if through == 6:
                return stop("ACCEPTED_COMPLETION", result)
            report = PersonalReport(self, transport=transport)
            current = report.report_record()
            if current is None:
                if not permitted("REPORT"):
                    return stop("NOT_DELEGATED", "REPORT")
                proposal = report.report_preview(_lease=lease)
                self._advance_stage(proposal["result"], choices, view["external"], binding, report.transport, revision, old)
                require(proposal["result"]["target"] == self.personal.intent["original"]["url"], "Advance REPORT target changed")
                result = report.report(reviewed=proposal["approval"], authorized="REPORT" in choices.operations,
                    **{k: v for k, v in effect.items() if k != "accept_plan_unavailable"})
                reached_stage("REPORT", result)
            else:
                result = report.report_status()
                if result["status"] != "REPORTED":
                    return stop("RECONCILIATION_REQUIRED", result)
            if through == 7:
                detail = result.get("result", result)
                return stop(result["status"], result, next_decision=detail.get("next_decision"))
            track, observation, completed = self.track.status(transport=transport)
            if track["status"] != "NEXT_SCOPE_REQUIRED" or choices.next_choices is None:
                return stop(track["status"], self.track.present_status(track, observation.snapshot, completed))
            proposal = self.track.next_preview(report, choices.next_choices, approved=choices.setup_approved)
            return stop("NEXT_PROPOSED", proposal)
        return stop("CORRECTION_CAPACITY_EXHAUSTED")

    def verify_local_review(self):
        requirement = self.review_requirement()
        state, task, item = self.guard._snapshot(self.task_id, requirement)
        if item["active"] is None:
            return super().verify_local_review()
        run = self.record()
        coordination = run["coordination"]
        if coordination is not None and coordination["label"].startswith("personal-report:"):
            require(callable(getattr(self.product, "report_record", None)), "Exact REPORT composition required")
            intent = self.product.report_record()
            require(intent is not None and coordination["label"] == "personal-report:" + intent["action"]
                    and intent["reservation"] == coordination["permit"] and intent["view"]["operation"] == "REPORT",
                    "Unrelated report reservation cannot reuse an approval")
            return self.reserved_code_review(typed(Permit, coordination["permit"]))
        require(coordination is not None and coordination["label"].startswith("personal-merge:")
                and coordination["requirement"] == requirement, "Only the exact active MERGE may use reserved approval")
        effect_id = coordination["label"].removeprefix("personal-merge:")
        intent = next((i for i in self.product.record()["intents"] if i["action"] == effect_id), None)
        require(intent is not None and intent["view"]["operation"] == "MERGE" and intent["view"]["merge_mode"] == "DELEGATED"
                and intent["reservation"] == coordination["permit"] and intent["requirement"] == requirement,
                "Current exact delegated MERGE reservation required")
        permit = typed(Permit, coordination["permit"])
        active = self.guard._active(state, task, item, permit.token)
        require(active["action"]["hypothesis"] == "personal:personal-merge:" + effect_id, "Unrelated original action")
        return self.reserved_code_review(permit)

    def reserved_code_review(self, permit, *, recovering=False):
        run = self.record()
        requirement = self.review_requirement()
        state, task, item = self.guard._snapshot(self.task_id, requirement)
        self.guard._active(state, task, item, permit.token)
        self.check_administration(run)
        review = self.worker(run["code_review"])
        port = self.product.port
        require(review["purpose"] == "code" and review["request"]["revision"] == run["revision"] == task["source_revision"]
                and port._value("rev-parse", "HEAD") == run["revision"]
                and port._value("symbolic-ref", "HEAD") == "refs/heads/" + self.personal.plan["feature"]["branch"]
                and not port._value("status", "--porcelain", "--untracked-files=all"), "Exact current clean code review required")
        self.workers.actual(review, approval=True, accounted=not recovering)
        if recovering:
            assignment = task["assignments"].get(review["assignment"]["assignment_id"])
            require(review["phase"] == "ACCOUNTED" and assignment is not None
                    and assignment["status"] == "accepted" and assignment["result"] == self.workers.result(review),
                    "Prior genuine code delivery is not canonically accounted")
        current = Task(self.personal.repository_id, self.task_id, self.personal.plan["feature"]["branch"].split("/")[-1],
            task["source_revision"], "refs/heads/" + self.personal.plan["feature"]["branch"], requirement,
            state["generation"], state["progress_guard"]["task_epochs"][key(self.task_id)], task["iteration"], tuple(item["authors"]))
        safety = ReservedSafety(self.guard, permit).observe(current)
        require(safety.owns_memory is True and safety.guard.kind == DecisionKind.ALLOW
                and safety.approval == safety.guard.baseline == self.guard._baseline(requirement, state, task, item),
                "Current original M1/M2 canonical approval required")

    def resume_product_review(self, entry, *, _dispatch_fence=None, _dispatch_window=None):
        if self.recoverable() and entry['reservation'] is not None:
            # The physical owner reconciles the original attempt and admits
            # an eligible successor. Its expired request watchdog is never
            # reused as a consumer or approval deadline.
            self.live()
            self.workers.fence()
            worker = self.worker(entry['reservation']['request_id'])
            view = entry['view']
            current = self.memory.observation()
            require(worker['purpose'] == 'product' and entry['phase'] == 'PREPARED'
                and entry['reservation'] == self.product.review_binding(worker)
                and view['operation'] == 'REVIEW' and self.record()['coordination'] is None
                and view['generation'] == current['state']['generation']
                and view['revision'] == worker['request']['revision'] == self.revision()
                == current['tasks'][key(self.task_id)]['source_revision']
                and view['administration'] == digest(administration(self.personal.feature))
                and view['source_tree'] == self.product.port._value('rev-parse','HEAD^{tree}')
                and view['review_binding'] == self.product.review_seal(review_worker=worker),
                'Original Product review source/ownership binding changed')
            self.local()
            with self.product.service.bounded(name='product.review_admission'):
                self.product.original()
            self.original_approval()
            self.workers.actual(self.worker(self.record()['code_review']), approval=True, accounted=True)
            context = self.product.review_context(_worker=worker)
            require(context == worker['context'] and context.get('reassessment') == view.get('reassessment'),
                'Original Product review context/selection changed')
            if _dispatch_fence is None and self.personal.plan['execution_semantics']['version'] == 3:
                _dispatch_fence = lambda selected: self.product.review_dispatch_fence(entry, selected, original=worker)
                _dispatch_window = view
            return self.workers.execute('product',context,self.personal.feature,
                **({'_dispatch_fence': _dispatch_fence, '_dispatch_window': _dispatch_window}
                    if _dispatch_fence is not None else {}),
                **({'execution':entry['approval']} if not self.episode else {}))
        requirement = self.requirement("product")
        state, task, item = self.guard._snapshot(self.task_id, requirement)
        if item["active"] is None:
            return None
        self.live()
        self.workers.fence()  # Every existing process must already be stopped.
        self.local()
        remaining = min(item["active"]["deadline"], entry["view"]["expires_at"]) - self.clock()
        require(item["mode"] in ("normal", "running") and item["active"]["started"] <= self.clock() and remaining > 0,
                "Original product review permit expired or stopped")
        with self.product.service.bounded(name="product.review_admission", seconds=remaining):
            self.product.original()  # One bounded targeted scope read, not per-GET roots.
        self.original_approval()
        view = entry["view"]
        require(entry["phase"] != "COMPLETE" and view["operation"] == "REVIEW"
                and self.record()["coordination"] is None
                and view["revision"] == self.revision() == task["source_revision"]
                and view["administration"] == digest(administration(self.personal.feature))
                and view["source_tree"] == self.product.port._value("rev-parse", "HEAD^{tree}")
                and digest(governance(self.personal.feature)) == self.personal.plan["governance_digest"],
                "Only this original incomplete exact-source review can recover")
        matches = [r for r in self.workers.records() if r["purpose"] == "product"
            and r["phase"] in ("SUBMITTED", "STOPPED") and r["requirement"] == requirement
            and r["permit"]["token"] == item["active"]["id"]]
        require(len(matches) == 1, "Original product review request/context missing or ambiguous")
        worker = matches[0]
        context = self.product.review_context(_worker=worker)
        require(worker["context"] == context and context.get("reassessment") == entry["view"].get("reassessment"),
                "Original product review context/selection changed")
        require(worker["phase"] in ("SUBMITTED", "STOPPED") and worker["requirement"] == requirement
                and worker["request"]["revision"] == view["revision"]
                and worker["request"]["generation"] == state["generation"]
                and worker["guard_context"] == item["active"]["context"]
                and item["active"]["action"]["hypothesis"] == "worker:" + worker["request"]["id"]
                and item["active"]["action"]["kind"] == "REVIEW"
                and self.clock() < worker["request"]["deadline"], "Unrelated or expired review reservation")
        permit = typed(Permit, worker["permit"])
        self.guard._active(state, task, item, permit.token)
        observed = self.runtime.observe(worker["request"]["id"])
        require(type(observed) is RuntimeObservation and observed.status == RuntimeStatus.COMPLETED
                and observed.stopped is True and observed.request_id == worker["request"]["id"]
                and observed.request_digest == digest(worker["request"])
                and observed.host == worker["host"] == self.runtime.host, "Existing stopped genuine review result unavailable")
        require(view["generation"] == state["generation"]
                and view["review_binding"] == self.product.review_seal(review_worker=worker),
                "Original operator-approved code/ownership seal changed")
        self.reserved_code_review(permit, recovering=True)
        # Existing execute reconciles the same immutable request and M1/M2
        # delivery; a SUBMITTED request may never be dispatched again.
        return self.workers.execute("product", context, self.personal.feature,
            **({"execution": entry["approval"]} if not self.episode else {}))

    @check_observation("REVIEW_AUTHORIZATION", final=True)
    def authorize_worker(self, row, *, _dispatch_fence=None):
        if row["purpose"] == "product":
            require(row["context"] == self.product.review_context(_worker=row), "Product review context/CI changed before dispatch")
            if _dispatch_fence is not None:
                _dispatch_fence(row)
            elif "reassessment" in row["context"]:
                require(any(e["phase"] != "COMPLETE" and e["view"]["operation"] == "REVIEW"
                    and e["view"].get("reassessment") == row["context"]["reassessment"]
                    and e["view"]["revision"] == row["request"]["revision"]
                    and e["view"]["validation"] == row["context"]["validation_binding"]
                    and e["view"]["issued_at"] <= self.clock() < e["view"]["expires_at"]
                    for e in self.product.record()["execution"]), "Original explicit reassessment consent missing")
        super().authorize_worker(row)

    def check_stage(self):
        product = getattr(self, "product", None)
        if product is not None and product.record() is not None and product.record()["correction"] is not None:
            # #41 explicitly admits AFTER_PR evidence for unpublished commits.
            # The original scope Reviewer already refuses unsupported mandatory
            # precommit checks. Do not consume another native observation on an
            # unpublished SHA or copy the old gate to that new SHA.
            row = self.record()
            require(row["phase"] == "CHECKS" and row["coordination"] is None,
                    "Reconcile original correction checks first")
            row["phase"] = "LOCAL_DRAFT_CODE_REVIEWED"
            self.save(row)
            return
        super().check_stage()


class ProductAuthority(PersonalAuthority):
    def __init__(self, coordinator, *, qualification=None):
        super().__init__(coordinator)
        # Invocation-local authenticated facts, not a positive decision. The
        # default authority (including after restart) always authenticates anew.
        self.qualification = deepcopy(qualification)
        self.operation = current_budget() if qualification is not None else None

    def qualify_stage(self, state, task, identifier, permit, measured, *, factual=False):
        from .guard_schema import requirement_id
        flow = self.c.product
        if self.c.episode or identifier != requirement_id(flow.ci_specification.contract, flow.ci_specification.gate):
            return super().qualify_stage(state, task, identifier, permit, measured, factual=factual)
        neutral = factual and self.c.recoverable()
        observed = self.c.factual() if neutral else self.c.live()
        require(observed["state"] == state and observed["tasks"].get(key(self.c.task_id)) == task
                and state["repository_id"] == self.c.personal.repository_id, "CI stage canonical subject differs")
        row = flow.record(_observed=observed)
        matches = [e for e in row["execution"] if e["view"]["operation"] == "CI"
            and e["reservation"] is not None and e["reservation"]["permit"] == data(permit)]
        require(len(matches) == 1, "CI stage requires its exact retained execution")
        entry = matches[0]
        v, reservation, result = entry["view"], entry["reservation"], entry["result"]
        item = flow.guard._get(state, task, identifier)
        active = flow.guard._active(state, task, item, permit.token)
        require(entry["phase"] == "SUBMITTED" and entry["approval"] == flow.token(v, entry["binding"])
                and entry["binding"] == flow.transport.credential_binding
                and v["setup"] == self.c.personal.intent["approval"]
                and (neutral or v["issued_at"] <= self.c.clock() < v["expires_at"] <= self.c.execution_window()["expires_at"])
                and v["generation"] == state["generation"] and v["revision"] == task["source_revision"] == self.c.revision()
                and v["source_ref"] == flow.target.ref == "refs/heads/" + self.c.personal.plan["feature"]["branch"]
                and v["pull"] == row["pull"] and result is not None and row["gates"][-1] == result,
                "CI stage original consent/source/result differs")
        require(reservation["requirement"] == identifier and reservation["context"] == flow.guard._context(state, task)
                and reservation["observation"] == data(measured) and item["mode"] == "normal"
                and active["action"]["kind"] == ActionKind.CHECK
                and active["action"]["actor"] == "personal:coordinator"
                and active["action"]["hypothesis"] == digest(v)
                and (neutral or measured.outcome == Outcome.PASS) and measured.progress is None and measured.finding is None
                and measured.risk is None and measured.unresolved == tuple(item["unresolved"])
                and measured.evidence == ("personal:post-pr-ci:" + digest(result),), "CI stage permit/observation differs")
        before = reservation.get("observation_before")
        require(type(before) is int and 0 <= before < self.c.personal.plan["window"]["maximum_check_observations"]
                and self.c.record()["observations"] == before + 1, "CI stage original observation charge differs")
        if neutral:
            flow.service._check_stop()
            from .network_http import native_read_contexts
            require(not native_read_contexts(self.c.memory.control), 'Original CI native stop remains unknown')
            require(flow.local(genuine=False, _observed=observed) == v['review_binding'],
                    'Original CI reviewed source changed')
            expected = Outcome.FAIL if result['status'] in ('FAIL','ERROR','TIMEOUT','CANCELLED') else Outcome.PASS if result['status'] in ('PASS','NOT_REQUIRED') else Outcome.UNKNOWN
            require(measured.outcome == expected, 'Original CI disposition differs from its retained result')
            if expected == Outcome.UNKNOWN:return True  # No positive/semantic judgment or dispatch permission.
            if result['status'] == 'NOT_REQUIRED':
                require(result.get('verified_absence') is True and result['revision'] == v['revision'],
                        'Original absence is unverified')
                return True
            if expected == Outcome.FAIL:
                flow.ci_receipt(result, observed, _at=result['observed_at'])
                return True
        if not neutral:self.c.original_approval()
        require(flow.local(genuine=False, _observed=observed) == v["review_binding"]
                and flow.port._value("rev-parse", "HEAD") == v["revision"]
                and flow.port._value("symbolic-ref", "HEAD") == v["source_ref"]
                and flow.port._value("--no-replace-objects", "rev-parse", "HEAD^{tree}") == v["source_tree"],
                "CI stage current reviewed source differs")
        flow.service._check_stop()
        gate = flow.qualified_ci_receipt(result, observed, **({'_at':result['observed_at']} if neutral else {}))
        request = gate.request
        checks = tuple(typed(RequiredCheck, c) for c in entry["checks"])
        require(request.phase == Phase.AFTER_PR and request.source_ref == v["source_ref"]
                and request.task_id == self.c.task_id and request.generation == state["generation"]
                and request.task_epoch == state["progress_guard"]["task_epochs"][task["key"]]
                and request.iteration == task["iteration"] and result["policy"] == v["facts"]["policy"]["digest"]
                and v["issued_at"] <= result["observed_at"] <= self.c.clock()
                and (neutral or self.c.clock() - result["observed_at"] <= 300)
                and checks and all(c.phase == Phase.AFTER_PR for c in checks)
                and tuple(c.name for c in checks) == tuple(v["facts"]["checks"])
                and len(gate.results) == len(checks)
                and all(any(r.name == c.name and r.provider == c.provider and r.origin == c.origin
                    and r.repository_id == request.repository_id and r.revision == request.revision
                    and r.complete and r.current and str(r.status) == "PASS" for r in gate.results) for c in checks),
                "CI stage current policy/check receipt differs")
        return True

    def _validate(self, body, *, _observed=None, _history_capture=None):
        fields(body, "schema_version purpose subject kind payload principal approval generation expires_at" + (" grant" if "grant" in body else ""))
        require(type(body["schema_version"]) is int and body["schema_version"] == 1, "Unsupported personal authority")
        kind = body.get("kind", "")
        if kind == 'product-attempt':
            purpose, subject, payload = body['purpose'], body['subject'], body['payload']
            observed = (self.c.factual() if purpose == 'settlement' else self.c.live()) if _observed is None else _observed
            flow = self.c.product
            require(body['approval'] == self.c.personal.intent['approval']
                and body['generation'] == observed['state']['generation']
                and self._consent(body, observed) and flow.active is not None
                and payload['action_id'] == flow.active['action']
                and (purpose == 'settlement' or flow.window()['issued_at'] <= self.c.clock() < flow.window()['expires_at']),
                'Original product effect transition authority differs')
            flow.journal.effect_transition(flow.guard, flow.service, purpose, subject, payload)
            return
        if kind == "progress" and self.c.worker(body["payload"]["request_id"])["purpose"] == "product":
            row = self.c.worker(body["payload"]["request_id"])
            if _observed is None:
                self.c.live()
            self.c.workers.actual(row, approval=True)
            require(row["context"] == self.c.product.review_context(_worker=row), "Product acceptance review/CI is stale")
            measured = typed(Observation, body["payload"]["observation"])
            state, task, item = self.c.guard._snapshot(self.c.task_id, row["requirement"])
            require(body["approval"] == self.c.personal.intent["approval"] and body["generation"] == state["generation"]
                    and self._consent(body, self.c.memory.observation())
                    and body["purpose"] == "progress" and body["principal"] == "worker:" + row["request"]["id"]
                    and measured.progress is not None and measured.progress.kind == ProgressKind.REQUIREMENT_VERIFIED
                    and measured.progress.fact == self.c.personal.plan["criterion"]
                    and measured.progress.evidence == measured.evidence == (row["observation"]["receipt"],)
                    and measured.unresolved == (), "Actual product acceptance proof differs")
            if (item['active'] is not None and item['active']['id'] == row['permit']['token']
                    or item['active'] is None and item['last'] is not None and 'settlement' in item['last']
                    and item['last']['settlement']['facts']['attempt'] == row['permit']['token']
                    and not item['last']['settlement']['accepted']):
                require(body["subject"] == self.c.guard.progress_subject(self.c.task_id, row["requirement"], typed(Permit, row["permit"]), measured), "Product progress subject differs")
            else:
                last = item['last']
                settled = (last or {}).get('settlement')
                require((settled is not None and settled['accepted']
                        and settled['facts']['attempt'] == row['permit']['token']
                        and last['context'] == row['guard_context'] and last['observation'] == data(measured)
                        and settled['acceptance']['subject'] == body['subject'])
                    or (item['approval'] is not None and item['approval']['context'] == row['guard_context']
                        and item['approval']['subject'] == body['subject']), 'Current canonical product approval missing')
            return
        if not kind.startswith("product-"):
            return super()._validate(body, _observed=_observed, _history_capture=_history_capture)
        observed = self.c.live() if _observed is None else _observed
        flow = self.c.product
        require(body["approval"] == self.c.personal.intent["approval"]
                and body["generation"] == observed["state"]["generation"]
                and self._consent(body, self.c.memory.observation()), "Expired product authority")
        purpose, subject, p = (body[k] for k in ("purpose", "subject", "payload"))
        kind = kind.removeprefix("product-")
        if kind == "admission":
            spec = flow.specification if p == data(flow.specification) else flow.ci_specification
            require(purpose == "admission" and p == data(spec)
                    and subject == flow.guard.admission_subject(self.c.task_id, spec), "Unapproved effect requirement")
        elif kind == "source":
            s, snapshot = typed(SourceClaim, p["source"]), typed(RepositorySnapshot, p["snapshot"])
            require(s.rules == flow.rules() and s.evidence is None and purpose == "policy/" + s.kind.lower()
                    and subject == PolicyProvider(None).source_subject(s, snapshot)
                    and (s.kind == SourceKind.OPERATOR and s.reference == "personal:exact-product-policy" and s.document_digest == digest(flow.window())
                         or s.kind == SourceKind.GOVERNANCE and any(d.reference == s.reference and d.digest == s.document_digest for d in snapshot.documents)), "Unverified project governance interpretation")
        elif kind == "protection":
            protection, snapshot = typed(Protection, p["protection"]), typed(RepositorySnapshot, p["snapshot"])
            v, f = flow.window(), flow.active["view"]["facts"]
            expected = Protection(f["base_ref"], f["base_sha"], True, False, True, tuple(f["checks"]),
                max(1, f["policy"]["native_reviews"]), tuple(f["methods"]), (),
                "personal:operator-plan-disabled-base-policy" if "availability" in f["policy"] else "personal:actual-native-base-policy",
                v["issued_at"], v["expires_at"], mergeable_methods=tuple(f["methods"]))
            require(protection == expected and purpose == "policy/protection"
                    and subject == PolicyProvider(None).protection_subject(protection, snapshot), "Native protection proof differs")
        elif kind == "operation":
            plan = typed(Plan, p["plan"])
            qualifications = typed(ProjectQualifications if "required" in p["qualifications"] else Qualifications, p["qualifications"])
            flow.live(_observed=observed, _history_capture=_history_capture)
            require(plan.policy_effect == "ALLOW" and plan.task.repository_id == self.c.personal.repository_id
                    and plan.task.task_id == self.c.task_id and plan.task.revision == self.c.revision()
                    and plan.task.source_ref == flow.target.ref and plan.request.operation in (flow.active["view"]["operation"], Operation.VALIDATE)
                    and purpose == "policy/operation" and subject == PolicyProvider.authorization_subject(plan, qualifications), "Operation outside exact product delegation")
            if plan.request.operation == Operation.MERGE:
                require(flow.active["view"]["merge_mode"] == "DELEGATED" and plan.payload.method == flow.active["view"]["method"]
                        and plan.payload.expected_base == flow.active["view"]["facts"]["base_sha"], "Separate exact merge authority missing")
            elif plan.request.operation == Operation.PR:
                v = flow.active["view"]
                require(plan.payload.title == v["title"] and plan.payload.draft is True
                        and plan.payload.head_ref == v["source_ref"] and plan.payload.base_ref == v["facts"]["base_ref"]
                        and plan.expected_target == v["facts"]["base_sha"], "PR operands differ from immutable consent")
            elif plan.request.operation == Operation.REPORT:
                v = flow.active["view"]
                require(callable(getattr(flow, "report_record", None)) and flow.report_record() == flow.active
                        and plan.payload.target == v["target"] == self.c.personal.intent["original"]["url"]
                        and plan.payload.body == v["body"], "Separate exact target/body REPORT authority required")
        elif kind == "effect":
            flow.live(_observed=observed, _history_capture=_history_capture)
            row = flow.journal.inspect()["state"]["execution"]["actions"].get(p["id"])
            require(purpose == "execution/effect" and p["id"] == flow.active["action"] and row is not None
                    and row["status"] == "SUBMITTED" and row["payload"] == p["payload"]
                    and row["operation"] == flow.active["view"]["operation"] and subject == digest(p), "Exact submitted effect authority missing")
        elif kind == "check-policy":
            plan, policy = typed(Plan, p["plan"]), typed(EvidencePolicy, p["policy"])
            require(purpose == "project-validation/policy" and policy.evidence is None
                    and policy.checks == flow.checks() and subject == policy_subject(plan, policy), "Actual prescribed check policy differs")
        elif kind == "native":
            query, native = typed(ObservationQuery, p["query"]), typed(ProjectObservation, p["observation"])
            require(purpose == "project-validation/observation" and native.evidence is None
                    and query.request.repository_id == self.c.personal.repository_id and query.request.revision == self.c.revision()
                    and query.request.pull == flow.ci_identity(_observed=observed) and subject == observation_subject(query, native)
                    and 0 <= self.c.clock() - native.observed_at <= 300, "Native CI observation identity/freshness differs")
        elif kind in ("project-check", "project-policy", "review"):
            plan = typed(Plan, p["plan"])
            latest = None
            if self.qualification is not None:
                require(self.operation is not None and current_budget() is self.operation,
                        "Stage qualification cannot cross an operation or restart")
                self.operation.check()
                view, latest, worker = self.qualification
                row = flow.record(_observed=observed)
                from .personal_ci import github_ci_required
                ci_required = github_ci_required(self.c.personal.plan)
                require(view == digest(flow.window())
                        and (row["gates"][-1] == latest if ci_required else flow.qualified() == latest)
                        and flow.window()["issued_at"] <= self.c.clock() < flow.window()["expires_at"]
                        and row["review"] == worker["request"]["id"]
                        and self.c.worker(row["review"]) == worker
                        and worker["request"]["revision"] == self.c.revision()
                        and (not ci_required or 0 <= self.c.clock() - latest["observed_at"] <= 300),
                        "Owning-stage review/check evidence changed or expired")
                from .guard_schema import requirement_id
                if ci_required:
                    self.c.allowed(requirement_id(flow.ci_specification.contract, flow.ci_specification.gate), _observed=observed)
                self.c.workers.accounted(worker, observed)
            if kind == "project-check":
                value = typed(ProjectCheck, p["value"])
                require(purpose == "policy/project-check" and subject == PolicyProvider(None).project_check_subject(plan, value)
                        and flow.check_matches(value, _latest=latest), "Project check lacks actual current #21 provenance")
            elif kind == "project-policy":
                value = typed(ProjectQualifications, p["value"])
                if latest is None:
                    flow.qualified()
                require(purpose == "policy/project-validation" and subject == PolicyProvider(None).project_policy_subject(plan, value)
                        and value.required == tuple((c.name, str(c.phase)) for c in flow.checks()), "Project phase policy differs")
            else:
                value = typed(Review, p["value"])
                if latest is None:
                    flow.verify_review()
                reviewers = flow.review_principals()
                require(purpose == "policy/review" and value.reviewer in reviewers and value.approved is True
                        and value.revision == self.c.revision() and value.observed_at <= self.c.clock() < value.expires_at
                        and body["principal"] == value.reviewer and subject == PolicyProvider(None).review_subject(plan, value), "Independent exact-SHA review differs")
        elif kind == "delegation":
            value = typed(DelegationProfile, p)
            v = flow.active["view"]
            require(purpose == "github-product/delegation" and subject == delegation_subject(value) and value.evidence is None
                    and value.repository_id == self.c.personal.repository_id and value.issue_id == self.c.personal.plan["issue_id"]
                    and value.task_id == self.c.task_id and value.revision == self.c.revision() and value.scope_digest == self.c.personal.plan["original_digest"]
                    and v["merge_mode"] == value.merge_mode == "DELEGATED" and value.operations == ("MERGE",)
                    and value.methods == (v["method"],) and value.merge_envelope == v["merge_envelope"], "Explicit current merge delegation missing")
        else:
            raise ValueError("Unsupported personal product proof")
        if kind != "review":
            require(body["principal"] == ("personal:native-github" if kind == "native" else "personal:operator"), "Unqualified product principal")
