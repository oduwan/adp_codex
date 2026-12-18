"""Read-only enrollment plus explicitly authorized, restartable M1 setup."""
from __future__ import annotations
from dataclasses import dataclass

from .config import safe_path
from .discovery import complete_snapshot
from .discovery_schema import digest
from .errors import ADPError
from .execution_memory import ExecutionJournal
from .git import value
from .guard_types import data
from .memory import Memory
from .operator_evidence import OperatorEvidence
from .operator_profile import private_file
from .schema import encode, fields, require, string
from .storage import atomic, locked, mkdir_private, temporary_slot
import os
import stat

ENROLLMENT_RECORD = 'enrollment.json'


def manifest(profile, *, guided_directory=None):
    record={'schema_version':1,'profile':profile.fingerprint,'trust':profile.trust.fingerprint,
        'repository_id':profile.repository_id,'window':profile.payload['window']['id']}
    if guided_directory is not None:
        string(guided_directory,4096)
        record.update(schema_version=2,guided_directory=guided_directory)
    return record


def retained_manifest(profile):
    path=safe_path(profile.state/ENROLLMENT_RECORD)
    return private_file(path) if path.exists() else None


def matches_manifest(profile, record):
    return (record is not None and type(record.get('schema_version')) is int
            and record==manifest(profile,guided_directory=record.get('guided_directory')))


def guided_binding(profile):
    record=retained_manifest(profile)
    if record is None or ('guided_directory' not in record and record.get('schema_version') != 2):
        return None
    require(matches_manifest(profile,record),'Guided enrollment state does not match the retained profile and trust')
    return record['guided_directory']


def verify_enrollment(profile):
    require(matches_manifest(profile,retained_manifest(profile)),
        'BLOCKED_OPERATOR: no matching retained enrollment; use explicit setup or reconcile the original profile')
    require((profile.state/'revocation.json').exists() and (profile.state/'authority').is_dir(),
        'BLOCKED_OPERATOR: retained private authority history is missing; do not recreate execution authority')
    profile.live()


def status(profile, *, bound_memory: Memory | None = None, recovery=False):
    profile.live()
    reader=bound_memory or profile.memory()
    memory=reader.inspect()
    state=memory.get('state',{})
    execution=state.get('execution',{})
    from .guard import ProgressGuard
    remaining = {t['id']:ProgressGuard.remaining(state,t) for t in memory.get('tasks',{}).values()}
    blockers = [v['mode'] for t in remaining.values() for v in t['requirements'].values() if v['mode'] != 'normal']
    unresolved = any(a['status'] != 'OBSERVED' and not ProgressGuard(reader).settled_action(a)
        for a in execution.get('actions',{}).values())
    if memory['health'] == 'SYNCED':reader._view_boundary(memory)
    # No runtime construction, recovery, lock, discovery, or migration.
    return {'mode':'READ_ONLY','repository_id':profile.repository_id,'delegation':profile.identifier,
        'memory_health':memory['health'],'local_owner':memory.get('local_owner',False),
        'generation':state.get('generation'),'track':execution.get('track'),
        'task_stages':{row['id'] if 'id' in row else name:row.get('stage','UNKNOWN') for name,row in execution.get('tasks',{}).items()},
        'enrollment':'MATCHED' if matches_manifest(profile,retained_manifest(profile)) else 'NOT_ENROLLED',
        'execution_liveness':'UNKNOWN','background_work':'UNKNOWN',
        'remaining':remaining, 'retained_guard_dispositions':blockers,
        'next_action':'RECONCILE_ORIGINAL_EFFECT' if unresolved else 'OPERATOR_DECISION_REQUIRED' if any(m in ('operator','unsafe') for m in blockers)
            else 'RECONCILE_ORIGINAL_ATTEMPT' if any(m in ('forensic','running') for m in blockers)
            else 'OBSERVE_CURRENT_ACTION_BOUNDARY; status grants no execution authority'}


@dataclass(frozen=True)
class PreviewBinding:
    discovery: str
    policy: str
    assessment: str
    checkout_ref: str
    checkout_sha: str
    github: tuple[int, str, str, str]


def preview(profile, *, installed=None, expected: PreviewBinding | None = None):
    from .operator_controller import InstalledProject
    installed=installed or InstalledProject(profile)
    require(not installed.authority.mutating,'Preview requires read-only providers')
    snapshots=tuple(adapter.discover() for adapter in installed.readiness.adapters)
    if expected is not None:
        from .operator_authority import remote_semantics
        require(remote_semantics(snapshots) == expected.discovery,
                'Guided enrollment discovery changed after review')
        require(len(snapshots) == 1 and snapshots[0].repository.checkout_ref == expected.checkout_ref
                and snapshots[0].repository.checkout_sha == expected.checkout_sha,
                'Guided enrollment checkout changed after review')
    complete=all(complete_snapshot(s) for s in snapshots)
    inspections=[]
    for task in profile.tasks:
        inspection=installed.policy_factories[task.task_id]().inspect_repository()
        inspections.append(inspection)
    try:
        reviews=installed.providers.reviews(snapshots)
        track=installed.planner.plan(snapshots,reviews=reviews)
        tasks=[{'issue_id':c.identity.issue_id,'status':str(c.status),'reasons':list(c.reasons),
            'dependencies':[data(i) for i in c.prerequisites]} for c in track.candidates
            if c.identity.issue_id in profile.delegation['issues']]
        source=installed.providers.assessment(snapshots)
        for index,spec in enumerate(profile.tasks):
            row=next(t for t in tasks if t['issue_id']==spec.issue_id)
            candidate=next(c for c in track.candidates if c.identity.issue_id==spec.issue_id)
            snapshot=next(s for s in snapshots if s.repository.id==profile.repository_id)
            row['packet_preview']=installed.providers.preview_task(spec,candidate,inspections[index],snapshot,source)
            if row['packet_preview']['blockers']:
                row['status']='BLOCKED_OPERATOR';row['reasons']+=row['packet_preview']['blockers']
    except ADPError:
        tasks=[{'issue_id':task.issue_id,'status':'UNKNOWN','reasons':['Current independent task assessment is unavailable'],
            'dependencies':'UNKNOWN'} for task in profile.tasks]
    conflicts=[reason for inspection in inspections for reason in inspection.conflicts]
    verified=complete and not conflicts and all(i.sources for i in inspections) and len(tasks)==len(profile.tasks) and all(
        t['status'] not in ('UNKNOWN','NEEDS_SPEC','BLOCKED_OPERATOR') and t.get('packet_preview') for t in tasks)
    if expected is not None:
        require(verified, 'Guided enrollment configuration is incomplete')
        require(source.fingerprint == expected.assessment
                and installed.authority.preview_sources('discovery/') == {expected.assessment}
                and installed.authority.preview_sources('policy/') == {expected.policy},
                'Guided enrollment provider observations changed after review')
        response = installed.read_transport.get('/repos/' + snapshots[0].repository.name)
        metadata = response.body
        require(response.status == 200 and type(metadata) is dict and type(metadata.get('id')) is int
                and tuple(metadata.get(k) for k in ('id','node_id','full_name','default_branch')) == expected.github
                and expected.checkout_ref != 'refs/heads/' + expected.github[3],
                'Guided enrollment canonical repository or default branch changed')
    return {'mode':'READ_ONLY','status':'CONFIGURATION_VERIFIED' if verified else 'UNKNOWN',
        'repository_id':profile.repository_id,'repository':profile.payload['repository']['name'],
        'delegation':profile.identifier,'window':profile.payload['window'],
        'operations':profile.delegation['operations'],'branches':profile.delegation['branches'],
        'merge_mode':profile.delegation['merge_mode'],'merge_envelope':profile.delegation['merge_envelope'],
        'policy':[{'digest':i.digest,'rules':[data(s.rules) for s in i.sources],'conflicts':list(i.conflicts)} for i in inspections],
        'checks':[data(c) for c in profile.checks],'tasks':tasks,
        'discovery':'COMPLETE' if complete else 'UNKNOWN',
        'runtime':{'qualification':'NOTRUN; deferred to M8','capability_observation':'UNKNOWN',
            'version':'UNKNOWN','independent_contexts':'UNKNOWN','workspace_write':'UNKNOWN',
            'observe':'UNKNOWN','cancel':'UNKNOWN','next_action':'Execution performs the accepted capability-only preflight before dispatch'},
        'operator_actions':['Unknown scope or authority needs a specific external decision',
            'Manual merge and Draft readiness require project approval',
            'Project supplies its own CI environment and evidence'],
        'next_action':'Explicit setup --apply --authorize-memory-write' if verified else 'Refresh project policy, permissions or complete remote metadata'}


def setup(profile, *, authorized=False, expected_preview: PreviewBinding | None = None,
          bound_memory: Memory | None = None):
    require(authorized and profile.delegation['allow_setup'],'Explicit memory-write authority and project setup delegation required')
    require(profile.trust.read(profile.path, 'profile', profile.repository_id).fingerprint == profile.fingerprint,
            'Setup requires the persisted, verified operator profile')
    memory=profile.memory()
    if bound_memory is not None:
        require(type(bound_memory) is Memory and
                (bound_memory.directory, bound_memory.repository_id, bound_memory.ref, bound_memory.author) ==
                (memory.directory, memory.repository_id, memory.ref, memory.author), 'Guided canonical destination changed')
        memory=bound_memory
    directory = str(profile.path.parent) if expected_preview is not None else None
    existing = guided_binding(profile)
    require(existing is None or existing==directory,'Use the original guided enrollment and its approved intent')
    observed=memory.inspect()
    path=profile.state/ENROLLMENT_RECORD
    expected_manifest=manifest(profile,guided_directory=directory)
    initial=observed['health']=='UNINITIALIZED'
    if path.exists() and not initial:
        require(private_file(path)==expected_manifest and (profile.state/'revocation.json').exists()
            and (profile.state/'authority').is_dir(),'Retained enrollment/authority history is missing or changed')
    profile.live(retain=path.exists() and (profile.state/'revocation.json').exists())
    preflight=preview(profile) if expected_preview is None else preview(profile, expected=expected_preview)
    require(preflight['status']=='CONFIGURATION_VERIFIED','UNKNOWN: complete independently verified enrollment is required before memory writes')
    def check_guided_checkout():
        if expected_preview is not None:
            workspace=profile.tasks[0].workspace
            require(value(workspace,'symbolic-ref','--quiet','HEAD')==expected_preview.checkout_ref
                    and value(workspace,'rev-parse','HEAD')==expected_preview.checkout_sha,
                    'Guided enrollment feature checkout changed after final preflight')
    check_guided_checkout()
    def initial_layout():
        if not profile.state.exists(): return
        info=safe_path(profile.state).stat()
        require(stat.S_ISDIR(info.st_mode) and info.st_uid==os.getuid() and stat.S_IMODE(info.st_mode)==0o700,
            'Private enrollment directory is not owned/protected')
        entries=list(profile.state.iterdir())
        names=('authority','revocation.json',ENROLLMENT_RECORD,'lock',
               temporary_slot(path).name,temporary_slot(profile.state/'revocation.json').name)
        require(all(p.name in names and not p.is_symlink() for p in entries),
            'Unknown existing private history cannot be adopted')
        if (profile.state/'authority').exists():
            require(not any((profile.state/'authority').iterdir()),'Existing authority receipts require retained enrollment')
        if path.exists(): require(private_file(path)==expected_manifest,'Enrollment intent differs')
    if path.exists() and not initial:
        verify_enrollment(profile)
    else:
        # Do not adopt pre-existing worker/effect state by creating new receipts.
        require(initial,
            'BLOCKED_OPERATOR: existing memory/private state requires its retained enrollment')
        initial_layout()
        for task in profile.tasks:
            require(value(task.workspace,'rev-parse','HEAD')==task.expected_revision,
                'Enrollment source changed from explicitly selected original revision')
        mkdir_private(profile.state, parents=True, exist_ok=True)
        with locked(profile.state):
            initial_layout()
            if not path.exists():
                atomic(path,encode(expected_manifest)) # locked intent before M1 effects
            OperatorEvidence(profile).prepare()
        profile.live(retain=True)
    with locked(profile.state):
        profile.live()
        check_guided_checkout()
        require(retained_manifest(profile)==expected_manifest,'The original enrollment record is required')
        observed=memory.inspect()
        if expected_preview is not None and initial:
            require(observed['health']=='UNINITIALIZED','Guided enrollment cannot adopt a concurrently initialized checkpoint')
        initialized_here=False
        if observed['health']=='UNINITIALIZED':
            if expected_preview is None:
                memory.initialize(authorized=True)
            else:
                memory.initialize(authorized=True, initial_only=True)
            initialized_here=True
            observed=memory.inspect()
        require(observed['health']=='SYNCED','Use explicit M1 recovery for an interrupted checkpoint; never reset memory')
        if observed['state']['owner'] is None:
            require(profile.delegation['allow_claim'],'Project did not delegate M1 claim')
            if expected_preview is None:
                memory.claim(profile.payload['memory']['owner'])
            else:
                require(initialized_here,'An existing unowned checkpoint requires separate explicit M1 ownership')
                memory.claim(profile.payload['memory']['owner'], initial_only=True)
        else:
            require(observed['local_owner'],'BLOCKED_OPERATOR: foreign owner requires confirmed-stop handoff')
        profile.live()
        profile.live()
    return {'status':'SETUP_COMPLETE','repository_id':profile.repository_id,
        'generation':memory.inspect()['state']['generation'],'execution':'NOT_STARTED',
        'next_action':'preview, then run --authorize-execution with finite invocation limits'}
