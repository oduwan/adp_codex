"""One separately authorized substantive report using the actual M7 forge."""
from __future__ import annotations

from dataclasses import replace
from pathlib import Path
import re
import secrets

from .personal_read_frame import qualified as historical_operation
from .discovery_github import API, _author, _id
from .discovery_schema import digest, typed
from .discovery_types import Identity, Issue
from .errors import ADPError
from .execution_memory import EffectReceiptError, invocation_lock
from .execution_types import ExternalObservation
from .guard_types import DecisionKind, Permit, data
from .personal_github import owned_repository
from .personal_product import PersonalProduct, ASSENT, ENVELOPE, TOKEN, DECISION
from .personal_ci import github_ci_required
from .github_product import DelegationProfile, delegation_subject
from .personal_product_http import PersonalProductTransport
from .personal_product_policy import product_text
from .personal_publication import WARRANT
from .personal_report_child import validate_report
from .personal_storage import LIMIT, read_private
from .personal_track import immutable
from .network_git import GitHubTarget
from .policy_types import Effect, Operation, Request, Qualifications, Review
from .schema import encode, fields, key, require
from .storage import atomic
from .runtime_limits import BudgetRefusal, bind_consent, network_operation, reached


class PersonalReportTransport(PersonalProductTransport):
    validator = staticmethod(validate_report)
    http_child = "personal_report_child.py"


def report_target_witness(before, raw, *, contract, policy=None):
    """Post-effect target provenance; never current-work or NEXT authority."""
    from .discovery_schema import contract_digest
    require(contract_digest(before, **(policy or {})) == contract, "Original approved REPORT contract witness changed")
    require(type(raw) is dict and _id(raw) == before.identity.issue_id and raw.get("number") == before.number
            and raw.get("url") == API + "/repos/" + before.url.removeprefix("https://github.com/")
            and raw.get("html_url", before.url) == before.url,
            "Own report target identity is unverified")
    timestamp = raw.get("updated_at")
    return {"schema_version": 2, "identity": data(before.identity), "target": before.url,
        "native_digest": digest(raw), "native_timestamp": timestamp if type(timestamp) is str and len(timestamp) <= 64 else None,
        "state": raw.get("state") if raw.get("state") in ("open", "closed") else "UNKNOWN",
        "work_applicability": "NOT_ASSESSED_BY_EFFECT_SETTLEMENT", "permission_to_continue": "NOT_GRANTED_BY_RESULT"}


class PersonalReport(PersonalProduct):
    def rules(self):
        value = super().rules()
        if self.c.episode or not github_ci_required(self.personal.plan):
            return value
        # These names are the Product/branch CI selection, not a requirement
        # to re-run completed code checks before commenting on an accepted Issue.
        # Current governance/source/operation consent and M3 review still bind.
        return replace(value, checks=())

    def _preparing_authorized(self, *, _observed):
        """Only this original live REPORT may overlay its pre-dispatch reserve."""
        require(not self.c.episode, "Episode REPORT retains submitted qualification")
        view = self.live(_observed=_observed)
        row = self.report_record(_observed=_observed)
        state = _observed["state"]; task = _observed["tasks"][key(self.c.task_id)]
        declared=state['execution']['actions'].get(row['action'])
        require(row == self.active and view["operation"] == "REPORT"
                and (declared is None or declared['status'] == 'PREPARED'
                    and declared.get('effect',{}).get('permit') == row['reservation']
                    and not self.forge._claim_path(row['action']).exists()), "Only the original pre-dispatch REPORT can prepare")
        coordination = self.c.record()["coordination"]
        permit = typed(Permit, row["reservation"])
        item = self.guard._get(state, task, row["requirement"])
        active = self.guard._active(state, task, item, permit.token)
        if declared is not None:
            effect=declared['effect'];seed=effect['seed']
            require(effect['clock'] == active.get('dispatch_clock') and seed['context'] == active['context']
                and seed['action'] == active['action'] and seed['requirement'] == row['requirement']
                and active.get('lineage',{}).get('logical_step') == effect['logical_step'],
                'Original declared REPORT attempt differs')
        require(coordination is not None and coordination["label"] == "personal-report:" + row["action"]
                and coordination["permit"] == row["reservation"] and coordination["requirement"] == row["requirement"]
                and coordination["action"] == active["action"] and coordination["context"] == active["context"]
                and active["action"]["actor"] == "personal:coordinator" and active["action"]["kind"] == "CHECK"
                and active["action"]["hypothesis"] == "personal:personal-report:" + row["action"]
                and item["mode"] in ("normal", "running")
                and (declared is not None or item["sequence"] == permit.decision.baseline.sequence)
                and ('lineage' in active and self.guard._attempt_remaining(active['dispatch_clock'] or active['preparation_clock']) > 0
                    and self.guard._task_remaining(task,require_active=True) > 0
                    or 'lineage' not in active and active["started"] <= self.clock() < active["deadline"]),
                "Original preparing REPORT reservation differs")
        return True

    def accepted_review(self):
        view = self.live()
        require(not self.c.episode and view["operation"] == "REPORT", "Ordinary accepted REPORT proof required")
        accepted = self.c.track.accepted(typed(Identity, self.c.track.link["identity"]),
            transport=self.transport, runtime=self.c.runtime)
        require(accepted is not None and digest(accepted) == view["completion"], "REPORT accepted completion changed")
        worker = self.c.worker(self.record()["review"])
        require(worker["purpose"] == "product" and worker["phase"] == "ACCOUNTED"
                and accepted["source"] == worker["request"]["revision"] == view["revision"]
                and accepted["workers"].get(worker["request"]["id"]) == digest(worker), "Accepted independent Product Worker differs")
        self.c.workers.actual(worker, approval=True)
        return accepted, worker

    def qualifications(self, provider, plan):
        if self.c.episode or not github_ci_required(self.personal.plan):
            return super().qualifications(provider, plan)
        require(plan.request.operation == Operation.REPORT and not plan.required_checks,
                "A current explicit REPORT check constraint cannot be waived")
        accepted, worker = self.accepted_review()
        now = self.clock(); principal = "worker:" + worker["request"]["id"]
        value = Review(principal, accepted["source"], True, now,
            min(now + 300, self.window()["expires_at"], self.personal.plan["window"]["expires_at"]))
        proof = self.proof("policy/review", provider.review_subject(plan, value), "report-review",
            {"plan": data(plan), "value": data(value), "completion": digest(accepted), "worker": worker["request"]["id"]}, principal=principal)
        return Qualifications(reviews=(replace(value, evidence=proof),))

    def __init__(self, coordinator, *, transport=None):
        p = coordinator.personal.plan
        target = GitHubTarget(coordinator.personal.repository_id, p["repository"]["node_id"],
            p["repository"]["database_id"], *p["repository"]["name"].split("/"), p["feature"]["branch"])
        transport = transport or PersonalReportTransport(target,
            protected_roots=(coordinator.personal.feature, Path(p["checkout"]["path"]), coordinator.personal.directory,
                Path(__file__).resolve().parents[1]), authorize_write=self.write_authorized)
        super().__init__(coordinator, transport=transport)
        require(coordinator.track is not None, "Select a current personal track first")
        self.report_path = self.personal.state / "report.json"

    def report_record(self, *, _observed=None):
        row = read_private(self.report_path, optional=True)
        if row is not None:
            fields(row, "view approval binding action requirement reservation observation before after comment")
            require(row["view"]["operation"] == "REPORT" and row["approval"] == self.token(row["view"], row["binding"],
                        durable=self.c.recoverable() and DECISION.fullmatch(row['approval']) is not None)
                    and self.journal.effect_identity((self.c.memory.observation() if _observed is None else _observed)['state']['execution']['actions'],
                        row['action'],self.report_key(_observed=_observed)), "Original report identity/consent changed")
            require(row["reservation"] is None and row["requirement"] is None
                    or row["reservation"] is not None
                    and row["requirement"] == typed(Permit, row["reservation"]).decision.baseline.requirement_id,
                    "Report must retain its exact original M2 requirement/permit")
            if self.c.recoverable():self.retained_action(self.c,row,
                self.c.memory.observation() if _observed is None else _observed,logical=self.report_key(_observed=_observed))
        return row

    def report_key(self, *, _observed=None):
        task = (self.c.memory.observation() if _observed is None else _observed)["tasks"][key(self.c.task_id)]
        return digest({"repository": self.personal.repository_id, "task": self.c.task_id, "iteration": task["iteration"]})

    def save_report(self, row):
        atomic(self.report_path, encode(row, LIMIT))

    @network_operation("product.report_preview")
    @historical_operation
    def report_preview(self, *, approved=None, _observation=None, _lease=None):
        with invocation_lock(self.c.memory.control, lease=_lease, memory=self.c.memory) as lease, \
                self.c.task_clock_boundary(lease,nested=_lease is not None):
            if self.c.recoverable():self.c.quiescent()
            self.c.prepare_task_clock()
            return self._report_preview(approved=approved,_observation=_observation)

    def _report_preview(self, *, approved=None, _observation=None):
        self.predecessors()
        now = self.clock()
        durable = self.c.recoverable() and (approved is None or DECISION.fullmatch(approved or '') is not None)
        if approved is None or durable:
            issued, expires, nonce = now, min(now + 300, self.personal.plan["window"]["expires_at"]), secrets.token_hex(16)
        else:
            match = TOKEN.fullmatch(approved or "")
            require(match is not None, "Exact separate report consent required")
            issued, expires, nonce = int(match[1]), int(match[2]), match[3]
        require(issued <= now < expires <= self.personal.plan["window"]["expires_at"] and expires - issued <= 300,
                "Original report window expired")
        bind_consent({"runtime_limits": self.service.limits.values(), "expires_at": expires}, now)
        track = self.c.track
        identity = typed(Identity, track.link["identity"])
        with self.service.bounded():
            capture = {} if self.c.episode else None
            subjects = {}
            accepted = track.accepted(identity, transport=self.transport, runtime=self.c.runtime, _capture=subjects)
            require(accepted is not None, "Only actual accepted completion can produce a product report")
            require(type(subjects.get(identity)) is tuple and len(subjects[identity]) == 5,
                    "Selected completion qualification is missing or malformed")
            observed = self.c.live(_history_capture=capture) if capture is not None else self.c.live()
            from .personal_episode import same_observation
            same_observation(subjects[identity][1], observed)
            # accepted() just authenticated all stopped roles, packet, source
            # and CI at this same canonical subject. Do not authenticate them
            # a second time through cold local admission in this stage.
            seal = self.local(genuine=False, _observed=observed)
            facts = self.facts()
            original_capture = {}
            original = self.original(_capture=original_capture)
            if _observation is not None:
                _observation.append(next(i for i in original_capture["issues"] if i.identity == identity))
            body = ("Implemented original Issue " + str(self.personal.plan["issue"]) + ": " + self.personal.intent["original"]["title"]
                + "\n\nReviewed source: `" + accepted["source"] + "`. " + accepted["pull"]["url"]
                + "\nRetained project checks: " + accepted["ci"]["status"]
                + ". Independent review approved that exact source."
                + "\nMerged as `" + accepted["merge"] + "` by github-user:" + str(accepted["actor"]) + "."
                + "\nAny next original requires fresh eligibility and separate scope/window approval.")
            product_text("Product outcome", body)
            observed = self.c.memory.observation()
            view = {"operation": "REPORT", "runtime_limits": self.service.limits.values(),
                "setup": self.personal.intent["approval"], "repository": self.personal.plan["repository"],
                "revision": self.c.revision(), "source_tree": accepted["tree"], "source_ref": self.target.ref,
                "facts": facts, "method": None, "title": None, "body": body,
                "target": self.personal.intent["original"]["url"], "completion": digest(accepted),
                "review_binding": seal, "original_observation": original,
                "administration": digest(self.c.record()["feature_administration"]),
                "policy_assent": ASSENT, "administrative_quiescence_warrant": WARRANT,
                "merge_envelope": ENVELOPE, "generation": observed["state"]["generation"],
                "checkpoint": observed["checkpoint"], "issued_at": issued, "expires_at": expires, "nonce": nonce}
            if capture is not None:
                from .personal_episode import same_observation
                same_observation(capture["subject"], observed)
                view.update(self.history_binding(capture=capture))
            return {"status": "REPORT_PROPOSED", "result": view, "approval": self.token(view, self.transport.credential_binding,durable=durable),
                "binding": self.transport.credential_binding}

    def final_boundary(self):
        view = self.live()
        require(self.original() == view["original_observation"] and self.facts() == view["facts"],
                "Current original source/project/report conditions changed")
        require(self.c.track.accepted(typed(Identity, self.c.track.link["identity"]), transport=self.transport,
                    runtime=self.c.runtime) is not None and self._policy_final() is True,
                "Current exact accepted completion and M3 authority required")

    @network_operation("product.report_observation")
    @historical_operation
    def observed_report(self, row, *, on_observation=None):
        bind_consent(row["view"])
        metadata = {}
        owner = owned_repository(self.read, self.forge.repository, self.personal.repository_id, _repository=metadata)
        require(owner["account_id"] == self.personal.plan["owner"]["account_id"]
                and owner["repository_id"] == self.personal.repository_id and owner["read_access"] is True
                and type(metadata) is dict and metadata.get("node_id") == self.target.node_id,
                "Current report repository/account identity or permissions changed")
        action = self.journal.inspect()["state"]["execution"]["actions"].get(row["action"])
        require(action is not None, "Durable canonical report intent required")
        observed = self.forge.observe(row["action"], Operation.REPORT, action["payload"], attempted=True)
        require(observed.status == "PRESENT" and not self.service.unconfirmed_contexts(), "UNKNOWN report; observe only, never POST again")
        inventory = self.forge.inventory(Operation.REPORT, action["payload"])
        require(inventory is not None, "Complete exact target comment inventory required")
        matches = [item for item in inventory if self.forge.marker(row["action"]) in (item.get("body") or "")]
        require(len(matches) == 1, "Duplicate/foreign report marker")
        comment = matches[0]
        expected = "https://github.com/" + self.forge.repository + "/issues/" + str(self.personal.plan["issue"])
        require(type(comment.get("id")) is int and comment["id"] > 0
                and comment.get("html_url") == expected + "#issuecomment-" + str(comment["id"])
                and comment.get("issue_url") == API + self.target.api + "/issues/" + str(self.personal.plan["issue"])
                and type(comment.get("user")) is dict and type(comment["user"].get("id")) is int
                and comment["user"]["id"] == self.personal.plan["owner"]["account_id"]
                and comment.get("body") == row["view"]["body"] + "\n\n" + self.forge.marker(row["action"]),
                "Exact report target/account/identity/body is unknown")
        _id(comment); _author(comment)
        require(observed.reference == comment["html_url"] and observed.revision == row["view"]["revision"]
                and observed.body_digest == digest(row["view"]["body"]), "Consecutive report observations disagree")
        require(all(type(comment.get(name)) is str and re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z", comment[name])
                for name in ("created_at", "updated_at")), "Report timestamp evidence is missing/malformed")
        if row["comment"] is not None:
            before = row["comment"]
            require(all(comment.get(name) == before.get(name) for name in
                ("id", "node_id", "html_url", "issue_url", "body", "created_at", "updated_at"))
                and _author(comment) == _author(before), "Accepted own report identity or metadata changed")
        if on_observation is not None:
            on_observation(observed, comment)
        return observed, comment

    def retain_report(self, observed, comment):
        row = self.report_record()
        expected = read_private(self.report_path)
        action = self.journal.inspect()["state"]["execution"]["actions"][row["action"]]
        permit = typed(Permit, row["reservation"])
        require(row["observation"] in (None, data(observed)), "Original report observation differs")
        row.update(observation=data(observed), comment=comment)
        def persist():
            require(read_private(self.report_path) == expected, "Report evidence changed before handoff")
            atomic(self.report_path, encode(row, LIMIT))
        self.journal.observe_effect(row["action"], action, observed, permit.decision.baseline,
            binding=self.effect_binding(row, action), witness={"comment": comment, "actor": self.personal.plan["owner"]["account_id"]},
            persist=persist, service=self.service)
        self.active = row

    @network_operation("product.report")
    @historical_operation
    def report(self, *, reviewed, authorized, authorize_memory, assume_quiescence, confirm_rules, reconcile_only=False, _lease=None):
        require(reconcile_only is True and authorize_memory is True
                or not reconcile_only and authorized is True and authorize_memory is True and assume_quiescence is True and confirm_rules is True,
                "Separate exact REPORT, memory, rules and administrative-quiescence approvals required")
        with invocation_lock(self.c.memory.control, lease=_lease, memory=self.c.memory) as lease, \
                self.c.task_clock_boundary(lease,nested=_lease is not None), self.current_admission():
            row = self.report_record()
            retained = row is not None
            durable = self.c.recoverable() and DECISION.fullmatch(reviewed or '') is not None
            if row is not None and (row["action"] in self.journal.inspect()["state"]["execution"]["actions"]
                    or self.c.recoverable() and reconcile_only):
                require(row["approval"] == reviewed or durable and reviewed == self.token(row['view'],row['binding'],durable=True),
                    "Only the exact original report may reconcile")
                require(reconcile_only or durable or self.clock() < row["view"]["expires_at"], "Expired REPORT needs explicit local accounting authorization")
                self.active = row
                bind_consent(row["view"])
                result = self.reconcile_report(row)
                if reconcile_only or result['status'] not in ('NETWORK_ATTEMPT_STOPPED','NETWORK_UNADMITTED'):return result
                if result['status'] == 'NETWORK_ATTEMPT_STOPPED':
                    original = self.journal.inspect()['state']['execution']['actions'][row['action']]
                    successor = digest(dict(logical_step=original['effect']['logical_step'],predecessor=original['effect']['permit']['token']))
                    require(successor not in self.journal.inspect()['state']['execution']['actions'], 'Report predecessor already has a successor')
                    row.update(action=successor,requirement=None,reservation=None,observation=None,after=None,comment=None)
                    self.save_report(row)
            require(not reconcile_only, "Observation-only reconciliation cannot create a report")
            self.c.prepare_task_clock()
            if row is None or durable:
                observation = []
                proposal = self.report_preview(approved=reviewed, _observation=observation,_lease=lease)
                require(proposal["approval"] == reviewed, "Exact report proposal changed")
                if durable:
                    require(row is None or reviewed == self.token(row['view'],row['binding'],durable=True),
                        'Current REPORT material differs from its original intent')
                    self._current = proposal['result']
                if row is None:
                    issue = observation[0]
                    row = {"view": proposal["result"], "approval": reviewed, "binding": proposal["binding"],
                        "action": self.report_key(), "requirement": None, "reservation": None, "observation": None,
                        "before": data(issue), "after": None, "comment": None}
                    immutable(self.report_path, row)
            require(row["approval"] == reviewed or durable and reviewed == self.token(row['view'],row['binding'],durable=True),
                "Only the original report may reconcile")
            bind_consent(self.window(row))
            self.active = row
            self.history_binding(view=row["view"])
            actions = self.journal.inspect()["state"]["execution"]["actions"]
            if row["action"] not in actions or 'effect' in actions[row['action']] and actions[row['action']]['effect']['permit'] is None:
                self.live()
                if retained:
                    self.local()
                    require(self.original() == row["view"]["original_observation"] and self.facts() == row["view"]["facts"],
                            "Retained report original or project policy changed")
                permit = (self.reserve_network(row,self.c.requirement('develop')) if self.c.recoverable()
                    else self.c.reserve("personal-report:" + row["action"]))
                row["reservation"] = data(permit)
                row["requirement"] = permit.decision.baseline.requirement_id
                self.save_report(row)
                with self.service.bounded():
                    provider, plan = self.provider(permit, Request(Operation.REPORT, report_target=row["view"]["target"], report_body=row["view"]["body"]))
                    task = plan.task
                    q = self.qualifications(provider, plan)
                    profile = DelegationProfile(self.personal.repository_id, self.personal.plan["issue_id"], self.c.task_id,
                        plan.task.iteration, self.target.ref, row["view"]["facts"]["base_ref"], self.c.revision(), plan.policy_digest,
                        self.personal.plan["original_digest"], ("REPORT",), "MANUAL", (), "UNKNOWN",
                        self.window(row)["issued_at"], self.window(row)["expires_at"])
                    profile = replace(profile, evidence=self.proof("github-product/delegation", delegation_subject(profile),
                        "report-delegation", {"profile": data(profile), "plan": data(plan)}))
                    require(self.c.authority.verify(profile.evidence, purpose="github-product/delegation", subject=delegation_subject(profile)),
                            "Separate operation-specific REPORT delegation required")
                    authorization = self.authorize(provider, plan, q)
                    require(provider._decide(plan, replace(plan, safety=provider._safety(task)), authorization).effect == Effect.ALLOW,
                            "Actual M3 refused the exact REPORT")
                    payload = {**data(plan.payload), "revision": task.revision}
                    action = {"task_key": key(self.c.task_id), "generation": task.generation, "operation": "REPORT",
                        "revision": task.revision, "source_ref": task.source_ref, "target": plan.target_ref,
                        "expected_target": plan.expected_target, "payload": payload, "status": "PREPARED", "observation": None,
                        "plan_digest": digest(plan)}
                    if self.c.recoverable():
                        self.journal.change(lambda e,s,t:e['actions'][row['action']].update(action))
                        action = self.journal.inspect()['state']['execution']['actions'][row['action']]
                    else:
                        self.journal.change(lambda e, s, t: e["actions"].update({row["action"]: action}))
                    reached("effect.prepared")
                    dispatch = self.forge.prepare_dispatch(row["action"], action)
                    self.journal.change(lambda e, s, t: e["actions"][row["action"]].update(status="SUBMITTED"))
                    reached("effect.submitted")
                    # The exact submitted handoff also qualifies read-only
                    # completion verification during checkpoint-bound M3 proof
                    # validation. Transport writes still need their own live
                    # request marker and the resulting effect authorization.
                    accepted_stage = not self.c.episode
                    if accepted_stage:
                        self._writing = (row["action"], {**action, "status": "SUBMITTED"}, self.c.memory.observation())
                    try:
                        current = provider.plan(task, plan.request)
                        require(replace(current, safety=plan.safety) == plan, "Report plan changed after checkpoint")
                        plan = current
                        authorization = self.authorize(provider, plan, q)
                        require(plan.policy_effect == Effect.ALLOW, "Fresh checkpoint-bound M3 refused report")
                        effect = self.proof("execution/effect", digest({"id": row["action"], "plan": digest(plan), "payload": payload}),
                            "effect", {"id": row["action"], "plan": digest(plan), "payload": payload})
                        self._policy_final = lambda: provider.decide(plan, authorization).effect == Effect.ALLOW
                    finally:
                        if accepted_stage:
                            self._writing = None
                from .personal_read_frame import current_source
                current_source(self, row, product=True)  # One immutable handoff.
                self._writing = (row["action"], {**action, "status": "SUBMITTED"}, self.c.memory.observation())
                try:
                    self.forge.submit(row["action"], Operation.REPORT, payload, authorization=effect,
                        plan_digest=digest(plan), dispatch=dispatch, validate=self.final_boundary,
                        baseline=typed(Permit, row["reservation"]).decision.baseline)
                except (BudgetRefusal, EffectReceiptError):
                    raise
                except (ADPError, OSError):
                    pass
                finally:
                    self._writing = None
            return self.reconcile_report(row)

    def reconcile_report(self, row):
        """Exact comment observation/accounting is not new REPORT permission."""
        def readback_clock():
            if self.c.recoverable():
                clock = self.c.memory.observation()['tasks'][key(self.c.task_id)]['execution_clock']
                if clock['open'] is None:self.c.prepare_task_clock()
        recovery=self.network_recovery(row)
        if recovery is not None:return recovery
        original=self.journal.inspect()['state']['execution']['actions'][row['action']]
        if 'effect' in original and original['effect']['permit'] is not None:
            self.journal.settle_effect(row['action'],self.guard,self.service,self.attempt_proof)
        self.c.check_administration(self.c.record())
        from .personal_read_frame import source_checkout
        source_checkout(self, row["view"], row["view"]["source_tree"])
        recovery = self.network_recovery(row)
        if recovery is not None:return recovery
        with self.service.bounded():
            action = self.journal.inspect()["state"]["execution"]["actions"][row["action"]]
            if 'effect' in action and (action['status'] == 'PREPARED'
                    or self.journal.retired_effect(row['action'],self.guard)):
                return self.stopped_network(row)
            if action["status"] == "OBSERVED" and row["comment"] is not None and row["observation"] == action["observation"]:
                observed, comment = typed(ExternalObservation, action["observation"]), row["comment"]
            else:
                readback_clock()
                try:
                    observed, comment = self.observed_report(row, on_observation=self.retain_report)
                except ADPError:
                    if 'effect' in action:return self.stopped_network(row)
                    raise
            row = self.report_record()
            action = self.journal.inspect()["state"]["execution"]["actions"][row["action"]]
            permit = typed(Permit, row["reservation"])
            if 'effect' in action:self.journal.settle_effect(row['action'],self.guard,self.service,self.attempt_proof)
            binding = self.effect_binding(row, action)
            receipt = self.journal.response(row["action"], action, binding[1], binding[2], target=self.target, baseline=permit.decision.baseline)
            measured, decision = self.account_coordination(row, action, observed, permit, receipt,
                "personal:report:" + row["action"])
            canonical = self.journal.inspect()["state"]["execution"]
            publication = {"action": row["action"], "body_digest": digest(row["view"]["body"]), "reference": observed.reference}
            if (row["after"] is not None and row["observation"] == data(observed)
                    and canonical["actions"][row["action"]]["status"] == "OBSERVED"
                    and canonical["publications"].get(row["action"]) == publication
                    and self.c.record()["coordination"] is None):
                return {"status": "REPORTED" if decision.kind == DecisionKind.ALLOW else "REPORT_PRESENT_GUARD_STOPPED", "reference": observed.reference, "revision": self.c.revision(),
                    "accounting": "ALREADY_RECONCILED", "runtime_qualification": "NOTRUN"}
            # Reconcile only this authenticated own comment addition.
            readback_clock()
            p = self.personal.plan
            owner = owned_repository(self.read, p["repository"]["name"], self.personal.repository_id)
            raw = self.service.request("GET", self.target.api + "/issues/" + str(p["issue"]))
            require(owner["account_id"] == p["owner"]["account_id"] and owner["repository_id"] == self.personal.repository_id
                    and owner["read_access"] is True, "Current report read identity changed")
            before = typed(Issue, row["before"])
            after = report_target_witness(before, raw, contract=row["view"]["original_observation"][before.url]["contract"],
                policy=p["contract_policy"])
            expected = read_private(self.report_path)
            row.update(observation=data(observed), comment=comment, after=after)
            def persist():
                require(read_private(self.report_path) == expected, "Report accounting evidence changed")
                atomic(self.report_path, encode(row, LIMIT))
            self.journal.update_effect(row["action"], action, observed, permit.decision.baseline, persist, binding=binding)
            self.journal.change(lambda e, s, t: e["publications"].update({row["action"]:
                {"action": row["action"], "body_digest": digest(row["view"]["body"]), "reference": observed.reference}}))
            if measured is not None:
                reached("effect.settled")
            return {"status": "REPORTED" if decision.kind == DecisionKind.ALLOW else "REPORT_PRESENT_GUARD_STOPPED",
                "reference": observed.reference, "revision": self.c.revision(), "runtime_qualification": "NOTRUN",
                "progress_guard": decision.kind, "accounting": "RECORDED" if measured is not None else "UNRESOLVED_TERMINAL",
                "accounted_outcome": str(measured.outcome) if measured is not None else "UNKNOWN",
                "accounted_risk": measured.risk if measured is not None else None}

    @network_operation("product.report_status")
    @historical_operation
    def report_status(self):
        row = self.report_record()
        if row is None:
            return {"status": "NOT_DELEGATED", "result": {"report": "NOT_DELEGATED"}}
        observed, _ = self.observed_report(row)  # Read only; never reconcile.
        subject = self.journal.inspect()
        execution = subject["state"]["execution"]
        action = execution["actions"][row["action"]]
        accounting, decision = self.effect_state(row, observed=subject)
        projection = (row["after"] is not None and row["comment"] is not None and row["observation"] == data(observed)
            and action["status"] == "OBSERVED" and action["observation"] == data(observed)
            and execution["publications"].get(row["action"]) == {"action": row["action"],
                "body_digest": digest(row["view"]["body"]), "reference": observed.reference}
            and self.c.record()["coordination"] is None)
        status = "REPORTED" if projection and accounting == "RECORDED" and decision == DecisionKind.ALLOW else (
            "REPORT_PRESENT_GUARD_STOPPED" if accounting == "UNRESOLVED_TERMINAL" or accounting == "RECORDED" and decision != DecisionKind.ALLOW
            else "REPORT_OBSERVED_UNACCOUNTED")
        return {"status": status, "result": {"reference": observed.reference, "revision": observed.revision,
            "external_observation": "PRESENT", "canonical_status": action["status"], "accounting": accounting,
            "publication_recording": "RECORDED" if projection else "PENDING", "progress_guard": decision,
            "retry": "NOT_AUTHORIZED", "subsequent_operations": "NOT_AUTHORIZED", "product_acceptance": "NOT_ASSESSED"}}
