"""Installed authorization: delegated operations and separately authenticated facts.

No Python, shell, approval expression or credential is loaded from a project.
Semantic approvals are external signed inputs, never inferred from file paths.
"""
from __future__ import annotations

from dataclasses import replace
import hashlib

from .discovery import review_subject
from .discovery_schema import digest, typed
from .discovery_types import ReadinessReview
from .errors import ADPError
from .execution_types import Role, RuntimeStatus
from .guard_types import Attestation, data
from .operator_evidence import OperatorEvidence
from .operator_profile import private_file
from .policy_types import Authorization, Effect, Operation, Plan, Qualifications
from .schema import fields, require


def remote_semantics(snapshots):
    """Signed remote facts, excluding ONLY observation time/local checkout binding.

    Bodies, source versions, authors, dependency/PR identities and coverage remain.
    Local source/ref/policy are bound separately by M3, M1 and exact plan grants.
    """
    rows=[]
    for snapshot in sorted(snapshots,key=lambda s:s.repository.id):
        row=data(snapshot)
        row.pop('observed_at',None)
        for key in ('memory_id','checkout_ref','checkout_sha'):
            row['repository'].pop(key,None)
        rows.append(row)
    return digest(rows)


class OperatorAuthority:
    def __init__(self, profile, *, mutating=False):
        self.profile=profile
        self.mutating=mutating
        self.store=OperatorEvidence(profile)
        self.conductor=None
        self.validators={}
        self._tokens={}
        self._ephemeral={}
        self.preparers={}

    def live(self):
        return self.profile.live(retain=self.mutating)

    def signed(self, kind, path=None):
        self.live()
        return self.profile.trust.read(path or self.profile.payload['providers'][kind],kind,self.profile.repository_id)

    def proof(self, purpose, subject, source, *, binding=None):
        binding=dict(binding or {})
        binding['expires_at']=min(binding.get('expires_at',source.expires_at),source.expires_at,self.profile.evidence.expires_at)
        if not self.mutating:
            evidence=Attestation(source.principal,'operator-preview:'+digest({'source':source.fingerprint,'purpose':purpose,'subject':subject}),subject)
            self._ephemeral[(evidence,purpose,subject)]=source
            return evidence
        return self.store.attest(purpose,subject,source.principal,
            provenance=(self.store.source(source),),binding=binding)

    def preview_sources(self, domain: str) -> set[str]:
        require(not self.mutating, 'Preview sources are available only from read-only observations')
        return {source.fingerprint for (_, purpose, _), source in self._ephemeral.items()
                if purpose.startswith(domain)}

    def request_data(self, kind, purpose, context):
        from .operator_decisions import exchange
        require(kind in ('policy','assessment','project-evidence'),'Unsupported installed project data request')
        endpoint=self.profile.payload['providers']['decision_socket']
        require(endpoint is not None,'UNKNOWN_PROVIDER: '+purpose+'; provide current authenticated project data')
        self.live()
        challenge={'schema_version':1,'repository_id':self.profile.repository_id,'profile_digest':self.profile.fingerprint,
            'purpose':purpose,'subject':digest(context),'context':context,'context_digest':digest(context),'required_kind':kind}
        document=exchange(endpoint,challenge)
        return self.profile.trust.verify_document(document,kind,self.profile.repository_id)

    def decision(self, purpose, subject, context=None, *, operator=False):
        """Exact-purpose semantic decisions only. No wildcard or positive flag."""
        inventory=private_file(self.profile.payload['providers']['decisions'])
        fields(inventory,'schema_version decisions')
        require(type(inventory['schema_version']) is int and inventory['schema_version']==1
            and type(inventory['decisions']) is list and len(inventory['decisions'])<=64,'Bounded signed decisions required')
        matches=[]
        for document in inventory['decisions']:
            if document.get('kind') != ('operator-decision' if operator else 'decision'):
                continue
            source=self.profile.trust.verify_document(document,document['kind'],self.profile.repository_id,current=False)
            payload=source.payload
            fields(payload,'repository_id purpose subject context_digest')
            if ((payload['purpose'],payload['subject'],payload['context_digest'])==(purpose,subject,digest(context or {}))
                and source.issued_at<=self.profile.trust.clock()<source.expires_at):
                matches.append(source)
        require(len(matches)<=1,'BLOCKED_OPERATOR: current exact semantic decision is ambiguous')
        if not matches:
            from .operator_decisions import exchange
            endpoint=self.profile.payload['providers']['decision_socket']
            require(endpoint is not None,'UNKNOWN_PROVIDER: '+purpose+'; install the independently authorized signed decision provider')
            challenge={'schema_version':1,'repository_id':self.profile.repository_id,'profile_digest':self.profile.fingerprint,
                'purpose':purpose,'subject':subject,'context':context or {},'context_digest':digest(context or {}),
                'required_kind':'operator-decision' if operator else 'decision'}
            document=exchange(endpoint,challenge)
            source=self.profile.trust.verify_document(document,challenge['required_kind'],self.profile.repository_id)
            fields(source.payload,'repository_id purpose subject context_digest')
            require(source.payload=={key:challenge[key] for key in ('repository_id','purpose','subject','context_digest')},
                'Independent response differs from the actual complete challenge')
            matches.append(source)
        source=matches[0]
        require(source.principal != self.profile.payload['authority'],'Independent decision cannot be automation self-approval')
        return self.proof(purpose,subject,source,binding={'context_digest':digest(context or {}),'expires_at':source.expires_at})

    def verify(self, evidence, *, purpose, subject):
        factual = purpose == 'settlement' or purpose in ('task-clock/charge','task-clock/recover','task-clock/wait')
        try:
            if factual:self.profile.factual(retain=self.mutating)
            else:self.live()
        except (ADPError,OSError,ValueError,TypeError): return False
        if not self.mutating and (evidence,purpose,subject) in self._ephemeral:
            try:
                self.live()
                source=self._ephemeral[(evidence,purpose,subject)]
                self.profile.trust.verify_document(source.document,source.document['kind'],self.profile.repository_id)
                return True
            except (ADPError,OSError,ValueError,TypeError): return False
        if purpose=='github/installation-token-scope':
            try:
                self.live()
                path,permissions=self._tokens[(evidence,subject)]
                token=self.credential(path,permissions,remember=False)
                from .network_http import installation_scope_subject
                return installation_scope_subject(token,permissions=permissions)==subject and token.evidence==evidence
            except (ADPError,OSError,KeyError,ValueError,TypeError):
                return False
        if not self.store.verify(evidence,purpose=purpose,subject=subject):
            return False
        try:
            body=self.store.read(evidence.reference)
            expires=body['binding'].get('expires_at')
            if expires is not None and self.profile.trust.clock()>=expires:
                return False
            return True
        except (ADPError,OSError,KeyError,TypeError):
            return False

    def credential(self, path, permissions, *, remember=True):
        """Trusted issuer signs actual issuance request/response and exact token.

        Issuance proof stays in its protected issuer file, never the receipt store.
        This verifies provenance only; a valid token grants no project operation.
        """
        from .network_http import ScopedInstallationToken, installation_scope_subject
        source=self.signed('credential',path)
        p=source.payload
        fields(p,'repository_id token issuance_request issuance_response')
        token=typed(ScopedInstallationToken,p['token'])
        request,response=p['issuance_request'],p['issuance_response']
        fields(request,'installation_id repository_ids permissions')
        fields(response,'token_sha256 repository_ids repository_node_id permissions issued_at expires_at')
        require(request=={'installation_id':token.installation_id,'repository_ids':list(token.repository_ids),
            'permissions':dict(permissions)} and response=={
            'token_sha256':hashlib.sha256(token.token.encode()).hexdigest(),'repository_ids':list(token.repository_ids),
            'repository_node_id':token.repository_node_id,'permissions':dict(permissions),
            'issued_at':token.issued_at,'expires_at':token.expires_at},'Actual token issuance records differ')
        r=self.profile.payload['repository']
        require(token.repository_ids==(r['database_id'],) and token.repository_node_id==r['node_id']
            and source.issued_at<=token.issued_at<=self.profile.trust.clock()<token.expires_at<=source.expires_at,
            'Credential repository or issuance lifetime differs')
        subject=installation_scope_subject(token,permissions=permissions)
        evidence=Attestation(source.principal,'issuer:'+source.fingerprint,subject)
        token=replace(token,evidence=evidence)
        if remember: self._tokens[(evidence,subject)]=(path,permissions)
        return token

    def _task(self, task_id):
        matches=[task for task in self.profile.tasks if task.task_id==task_id]
        require(len(matches)==1,'Task is outside installed delegation')
        return matches[0]

    def _current(self, task_id):
        require(self.conductor is not None,'Installed Conductor unavailable')
        observed=self.conductor.journal.inspect()
        require(observed['health']=='SYNCED' and observed['local_owner'],'Current M1 ownership required')
        self._task(task_id)
        return observed

    def authorize(self, plan, qualifications=Qualifications()):
        require(self.mutating,'Read-only enrollment cannot authorize product effects')
        require(type(plan) is Plan and plan.policy_effect==Effect.ALLOW,'Verified project policy must allow this operation')
        self.live()
        task=self._task(plan.task.task_id)
        d=self.profile.delegation
        require(plan.task.repository_id==self.profile.repository_id and plan.task.source_ref in d['branches']
            and plan.request.operation in d['operations'],'Operation or source branch is not delegated')
        cfg=self.profile.project_config(task)
        from .git import value
        require(value(cfg.root,'rev-parse','HEAD')==plan.task.revision,'Exact source changed before authorization')
        observed=self._current(task.task_id)
        require(plan.task.generation==observed['state']['generation'],'Owner generation changed')
        require(plan.required_reviews>=d['reviews'] or not plan.gated,'Project independent-review gate is weaker than enrollment')
        if plan.request.operation==Operation.MERGE:
            require(d['merge_mode']=='DELEGATED' and plan.payload.method in d['merge_methods']
                and d['merge_envelope']=='HEAD_ATOMIC_BASE_OBSERVED','WAITING_HUMAN_APPROVAL: merge is not delegated or supported')
        from .policy import PolicyProvider
        # operation_subject is static in behavior but includes exact safety/memory.
        subject=PolicyProvider.authorization_subject(plan,qualifications)
        evidence=self.store.attest('policy/operation',subject,self.profile.evidence.principal,
            provenance=(self.store.source(self.profile.evidence),),binding={'plan':digest(plan),'expires_at':self.profile.evidence.expires_at})
        return Authorization(evidence,qualifications)

    def qualify_stage(self, state, task, identifier, permit, measured):
        """The existing lifecycle owns synchronous project observation facts."""
        self.live()
        require(self.conductor is not None, 'Installed Conductor unavailable')
        self._task(task['id'])
        project = next((p for p in self.conductor.projects.values()
            if p.lifecycle is not None and getattr(p.lifecycle, '_admission', None) is not None
            and p.lifecycle._admission.task_id == task['id']), None)
        require(project is not None, 'Original project observation lifecycle is unavailable')
        return project.lifecycle.qualify_stage(state, task, identifier, permit, measured)

    def runtime_fact(self, receipt, principal=None, *, role=Role.REVIEWER, revision=None):
        """Authenticate a canonical, stopped real runtime result, never a label."""
        from .codex_runtime import CodexExecRuntime
        c=self.conductor
        require(c is not None and type(c.runtime) is CodexExecRuntime,'Real runtime provenance is unavailable')
        state=c.journal.inspect()['state']
        jobs=[job for task in state['execution']['tasks'].values() for job in task['jobs'].values() if job['receipt']==receipt]
        require(len(jobs)==1,'Unique durable actual worker receipt required')
        job=jobs[0]
        actual=c.runtime.observe(job['request_id'])
        require(job['role']==role and job['generation']==state['generation']
            and actual.request_id==job['request_id'] and actual.request_digest==job['request_digest']
            and actual.receipt==receipt and actual.stopped is True and actual.status==RuntimeStatus.COMPLETED
            and actual.context_id==job['context'] and actual.result is not None
            and data(actual.result)==job['result'] and (revision is None or job['revision']==revision)
            and (principal is None or principal=='worker:'+job['request_id']), 'Actual stopped independent worker proof differs')
        if role==Role.REVIEWER:
            require(actual.result.approved is True and actual.result.outcome=='PASS','Independent Reviewer did not approve')
        developer_contexts={j['context'] for t in state['execution']['tasks'].values() for j in t['jobs'].values() if j['role']==Role.DEVELOPER}
        require(actual.context_id is not None and actual.context_id not in developer_contexts,'Reviewer/Forensic context is not independent')
        return job

    def grant(self, *, purpose, subject, context=None):
        require(self.mutating,'Read-only enrollment cannot grant execution authority')
        if (purpose.startswith('task-clock/') or purpose in ('logical-stage','successor','dispatch-clock','forensic-attempt','settlement')):
            return self._mechanical(purpose,subject,context or {})
        self.live(); context=context or {}
        if purpose in ('ticket/edit','ticket/observed-version'):
            d=self.profile.delegation
            require(Operation.TICKET_EDIT in d['operations'] and d['ticket_envelope']=='OBSERVED_VERSION',
                'BLOCKED_OPERATOR: existing-ticket edits/native observed-version envelope are not delegated')
            bundle=context.get('bundle',context)
            from .autonomous_track import PreparationInputs
            from .discovery_types import Track
            from .ticket_preparation import original_scope_subject, preparation_subject
            inputs=typed(PreparationInputs,bundle['inputs']);track=typed(Track,bundle['track'])
            matches=[]
            for task_id,preparer in self.preparers.items():
                if preparer.archive.frozen_reference(self._task_identity(task_id))==bundle['original']:
                    matches.append((task_id,preparer))
            require(len(matches)==1,'Exact frozen ticket preparation is unavailable')
            task_id,preparer=matches[0];original=preparer.archive.original(bundle['original'])
            self._current(task_id)
            require(self.verify(inputs.scope.evidence,purpose='ticket/original-scope',subject=original_scope_subject(inputs.scope))
                and self.verify(inputs.review.evidence,purpose='ticket/preparation',subject=preparation_subject(
                    original,inputs.scope,inputs.proposal,inputs.review,track)), 'Independent exact ticket preparation is unavailable')
            return self.proof(purpose,subject,self.profile.evidence,binding={'preparation':inputs.review.evidence.reference})
        if purpose in ('progress','forensic','policy/review'):
            if 'receipt' in context:
                role=Role.FORENSIC if purpose=='forensic' else Role.REVIEWER
                job=self.runtime_fact(context['receipt'],context.get('principal') or context.get('reviewer'),role=role,
                    revision=context.get('revision'))
                return self.store.attest(purpose,subject,'worker:'+job['request_id'],
                    binding={'job':digest(job),'receipt':job['receipt'],'expires_at':self.profile.payload['window']['expires_at']})
            # Prerequisite and cause-narrowing semantic progress needs its own
            # independent proof. No prior failure automatically becomes progress.
            if context.get('prior_failure'): return None
            return self.decision(purpose,subject,context)
        if purpose in ('execution/run','track/window','track/refresh','execution/dispatch','execution/validate','admission',
                       'execution/effect','effect','track/lifecycle'):
            return self._delegated(purpose,subject,context)
        if purpose=='track/worker-scope':
            request=context.get('request',{})
            if request.get('role')==Role.DEVELOPER:
                return self.decision(purpose,subject,context)
            return self._delegated(purpose,subject,context)
        if purpose in ('policy/project-check','policy/project-validation'):
            self.validate_gates(context)
            return self.store.attest(purpose,subject,self.profile.payload['authority'],binding={'expires_at':self.profile.evidence.expires_at})
        if purpose in ('effect/observed','effect/submit','forge/operation'):
            return self.decision(purpose,subject,context,operator=True)
        return self.decision(purpose,subject,context,
            operator=purpose in ('ticket/scope-addition','track/adopt-generation'))

    def _task_identity(self, task_id):
        from .discovery_types import Identity
        return Identity(self.profile.repository_id,self._task(task_id).issue_id)

    def _mechanical(self,purpose,subject,context):
        """Existing delegation for typed machine transitions, never judgments.

        The single Conductor's adapters compute closed native facts. Positive
        process claims are checked against the original native owner here;
        independent semantic approval still goes through runtime_fact.
        """
        from .guard_types import Action, Permit
        from .guard_schema import attempt_facts
        from .schema import key
        factual = purpose == 'settlement' or purpose in ('task-clock/charge','task-clock/recover','task-clock/wait')
        if factual:self.profile.factual(retain=True)
        else:self.live()
        task_id=context['task_id'];observed=self._current(task_id)
        c=self.conductor;g=c.guard
        if 'ticket_effect_id' in context:
            identifier=context['ticket_effect_id']
            require(c.track is not None,'Original ticket publisher is unavailable')
            specs=[spec for spec in c.track.tasks if spec.task_id == task_id and spec.ticket_publisher is not None]
            require(len(specs) == 1,'Original ticket publisher is not unique')
            publisher=specs[0].ticket_publisher
            row=observed['state']['execution']['ticket_effects'][identifier]
            if purpose == 'settlement' and row['status'] == 'OBSERVED':
                publisher._retained_observation(specs[0].preparer.archive,identifier,row)
            c.journal.effect_transition(g,publisher.service,purpose,subject,context['payload'])
            return self.store.attest(purpose,subject,self.profile.payload['authority'],
                provenance=(self.store.source(self.profile.evidence),),binding={'context_digest':digest(context),
                    **({} if factual else {'expires_at':self.profile.evidence.expires_at})})
        if 'effect_id' in context:
            row=observed['state']['execution']['actions'][context['effect_id']]
            task=observed['state']['execution']['tasks'][row['task_key']]
            project=c.projects[task['workspace_key']]
            port=project.git_port if row['operation'] == Operation.PUSH else project.forge
            c.journal.effect_transition(g,port.service,purpose,subject,context['payload'])
            return self.store.attest(purpose,subject,self.profile.payload['authority'],
                provenance=(self.store.source(self.profile.evidence),),binding={'context_digest':digest(context),
                    **({} if factual else {'expires_at':self.profile.evidence.expires_at})})
        if purpose.startswith('task-clock/'):
            operation=purpose.split('/',1)[1];operands=context['operands']
            expected=g.clock_subject(task_id,operation,operands)
            if operation=='admit':
                window=self.profile.payload['window']
                require(0 < operands['allowance_ms'] <= (window['expires_at']-window['issued_at'])*1000,
                    'Task allowance exceeds original finite delegation')
            if operation in ('charge','recover','wait'):
                require(not c._quiesce(None,cancel=False),'Original native children are not positively quiescent')
        elif purpose in ('logical-stage','successor','forensic-attempt'):
            identifier=context['requirement'];action=typed(Action,context['action'])
            if purpose=='logical-stage':expected=g.logical_stage_subject(task_id,identifier,context['logical_step'],action)
            elif purpose=='successor':expected=g.successor_subject(task_id,identifier,context['predecessor'],action)
            else:expected=g.forensic_attempt_subject(task_id,identifier,context['request_id'],action,predecessor=context['predecessor'])
        elif purpose=='dispatch-clock':
            permit=typed(Permit,context['permit']);identifier=permit.decision.baseline.requirement_id
            expected=g.dispatch_clock_subject(task_id,identifier,permit,context['kind'],context['seconds'])
        else:
            facts=context['facts'];attempt_facts(facts)
            execution=observed['state']['execution'];task=execution['tasks'][key(task_id)]
            if 'request_id' in context:
                jobs=[j for j in task['jobs'].values() if j['request_id']==context['request_id']]
                require(len(jobs)==1,'Original factual Worker is not uniquely bound')
                job=jobs[0];permit=typed(Permit,job['permit'])
                from .codex_runtime import CodexExecRuntime
                require(type(c.runtime) is CodexExecRuntime,'Installed factual Worker requires the actual native runtime')
                capture={};actual=c.runtime.observe(job['request_id'],_capture=capture)
                require(actual.request_id==job['request_id'] and actual.host==job['host']
                    and actual.request_digest in (None,job['request_digest']),'Original factual Worker binding differs')
                if facts['stop']=='STOPPED':
                    require(actual.stopped is True and actual.request_digest==job['request_digest']
                        and capture.get('stop') is not None,'Original native Worker stop is not proven')
                elif facts['stop']=='NOT_STARTED':
                    require(job['dispatch_state']=='PREPARED' and actual.status==RuntimeStatus.NOT_STARTED
                        or actual.request_digest==job['request_digest'] and actual.stopped is True
                            and (actual.status==RuntimeStatus.NOT_STARTED or capture.get('stop',{}).get('capture',{}).get('cli_started') is False),
                        'Missing submitted runtime telemetry is not positive nonlaunch')
                if facts['result'] is not None:
                    require(actual.result is not None and actual.receipt==facts['result'],'Original native result differs')
            else:
                row=execution['actions'][context['action_id']];local=row['local'];permit=typed(Permit,local['permit'])
                require(row['task_key']==key(task_id),'Original factual stage task differs')
                if facts['stop'] != 'UNKNOWN':self._stage_stop(context['action_id'],row,facts)
            identifier=permit.decision.baseline.requirement_id
            require(facts['attempt']==permit.token,'Original factual permit differs')
            expected=g.settlement_subject(task_id,identifier,permit,facts)
        require(expected==subject,'Typed machine transition differs from its current original subject')
        return self.store.attest(purpose,subject,self.profile.payload['authority'],
            provenance=(self.store.source(self.profile.evidence),),binding={'context_digest':digest(context),
                **({} if factual else {'expires_at':self.profile.evidence.expires_at})})

    def _stage_stop(self,identifier,row,facts):
        from .config import load_json
        from .execution_ports import LocalGitExecution, validation_capture
        local=row['local'];token=local['permit']['token']
        if row['status']=='PREPARED':
            require(facts['dispatch']=='NOT_DISPATCHED' and facts['stop']=='NOT_STARTED',
                'Canonical prepared stage grants only nonexecution facts')
            if row['operation'] in (Operation.STAGE,Operation.COMMIT):
                directory=self.conductor.memory.control/'local-actions'/token
                if directory.exists():
                    native=LocalGitExecution(directory,token,local['clock'])
                    require(all(r['nonlaunch'] or r['stop'] is not None and r['stop']['capture']['cli_started'] is False
                        for r in native.observations()),'Prepared stage conflicts with native launch evidence')
            elif row['operation']==Operation.VALIDATE:
                directory=self.conductor.memory.control/'validation'/token
                for path in directory.glob('check-*.json'):
                    intent=load_json(path,65536,protected=True)
                    require(intent['phase']=='PREPARED' and intent['pid'] is None
                        and not (directory/path.name.replace('check-','stop-')).exists(),
                        'Prepared validation conflicts with native launch evidence')
            return
        if row['operation'] in (Operation.STAGE,Operation.COMMIT):
            native=LocalGitExecution(self.conductor.memory.control/'local-actions'/token,token,local['clock'])
            records=native.stopped()
            launched=any(r['stop'] is not None and r['stop']['capture']['cli_started'] for r in records)
        else:
            require(row['operation']==Operation.VALIDATE,'Unsupported native local stage')
            directory=self.conductor.memory.control/'validation'/token
            stops=[]
            for index in range(len(row['payload']['required'])):
                intent=load_json(directory/('check-%03d.json'%index),65536,protected=True)
                require(intent['clock']==local['clock'] or intent['clock'] is None
                    and intent['phase']=='PREPARED' and intent['pid'] is None,'Original validation clock differs')
                stop=validation_capture(directory,index,intent)
                if stop is not None:stops.append(stop)
            launched=any(s['capture']['cli_started'] for s in stops)
        require(facts['stop']==('STOPPED' if launched else 'NOT_STARTED'),
            'Original native stage stop/nonlaunch differs')

    def _delegated(self, purpose, subject, context):
        d=self.profile.delegation
        require(context,'Exact typed operation context is unavailable')
        if purpose=='admission':
            self._task(context['task_id']); self._current(context['task_id'])
            from .guard_types import Requirement, Limits
            requirement=typed(Requirement,context['requirement'])
            require(requirement.limits==Limits(),'Installed profile cannot increase accepted M2 limits')
        elif purpose in ('execution/effect','effect','execution/validate'):
            plan=typed(Plan,context['plan'])
            self.authorize(plan)
        elif purpose in ('execution/dispatch','track/worker-scope'):
            request=context['request']; self._current(request['task_id'])
            require(request['generation']==self.conductor.journal.inspect()['state']['generation']
                and request['role'] in (Role.RESEARCH,Role.DEVELOPER,Role.REVIEWER,Role.FORENSIC)
                and request['workspace']==str(self._task(request['task_id']).workspace), 'Worker execution context differs')
        else:
            observed=self.conductor.journal.inspect()
            require(observed['local_owner'] and observed['health']=='SYNCED','M1 ownership required')
            if purpose=='execution/run':
                require(context['parallel']<=self.profile.payload['window']['maximum_parallel'] and context['rounds']<=4,'Run exceeds finite delegation')
            if purpose=='track/window':
                w=context['window']; expected=self.profile.payload['window']
                require(w['id']==expected['id'] and w['maximum_rounds']==expected['maximum_rounds']
                    and w['maximum_tasks']==expected['maximum_tasks'] and w['maximum_parallel']==expected['maximum_parallel']
                    and w['expires']==expected['expires_at'],'Track budgets/deadline changed')
        return self.store.attest(purpose,subject,self.profile.evidence.principal,
            provenance=(self.store.source(self.profile.evidence),),binding={'context_digest':digest(context),'expires_at':self.profile.evidence.expires_at})

    def validate_gates(self, context):
        from .project_validation_types import EvidenceGate, ObservationQuery, ProjectObservation
        gates=context.get('gates') or [context.get('gate')]
        require(gates and all(gates),'Authentic project gate provenance required')
        for raw in gates:
            gate=typed(EvidenceGate,raw)
            reference=gate.evidence.split(':',1)[1]
            proof=self.store.find('project-validation/observation',reference)
            require(proof is not None,'Actual project observation receipt is missing')
            body=self.store.read(proof.reference)['binding']
            query=typed(ObservationQuery,body['query'])
            observation=typed(ProjectObservation,body['observation'])
            observation=replace(observation,evidence=proof)
            matches=[v for v in self.validators.values() if v.task.task_id==gate.request.task_id and data(v.policy)==context['policy']]
            require(matches and any(data(v._evaluate(query,observation))==raw for v in matches),
                'Current project policy or actual observation differs')
