"""Opt-in, bounded observational export. Never canonical state or authority."""
from dataclasses import is_dataclass, replace
import base64
import re

from .discovery_schema import digest
from .execution_privacy import credential_shaped
from .execution_ports import UnconfirmedValidation
from .guard_types import data
from .network_git import GitHubCAS, GitHubTarget, REF_QUERY
from .network_objects import oid
from .schema import MAX_JSON, encode, require
from .runtime_limits import current_budget, operation_scope
from .git import value

BRANCH = 'adp/backup'


def selection(enabled, repository, product_repository):
    require(type(enabled) is bool, 'Explicit backup opt-in required')
    require(enabled or repository is None, '--backup-repository requires --use-redundant-copy')
    destination = (repository or product_repository) if enabled else None
    validate_selection(destination)
    return destination


def validate_selection(destination):
    require(destination is None or type(destination) is str and re.fullmatch(
        r'[A-Za-z0-9][A-Za-z0-9-]{0,38}/[A-Za-z0-9_.-]{1,100}', destination)
        and destination.split('/')[1] not in ('.', '..'), 'Use an exact GitHub backup owner/repo')


def _reference(value):
    # Only opaque evidence IDs, literal Git refs and public GitHub references.
    # Private receipt paths remain local; omitted references are explicit nulls.
    return value if type(value) is str and (re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.:-]{0,511}', value)
        or re.fullmatch(r'refs/(?:heads|tags)/[A-Za-z0-9._/-]{1,240}', value)
        or re.fullmatch(r'https://(?:api\.)?github\.com/[A-Za-z0-9_./#-]{1,480}', value)) else None


def _result(value):
    if value is None:
        return None
    references = [_reference(r) for r in value.get('evidence', [])]
    return {'outcome': value['outcome'], 'approved': value.get('approved'),
            'evidence': [r for r in references if r is not None], 'evidence_excluded': references.count(None)}


def _gate(value):
    if value is None:
        return None
    return {**{k: value[k] for k in ('status', 'complete', 'missing', 'reason')},
        'evidence': _reference(value['evidence']),
        'request': {k: value['request'][k] for k in ('repository_id', 'task_id', 'revision', 'source_ref', 'phase', 'generation', 'task_epoch', 'iteration')},
        'results': [{k: r[k] for k in ('name', 'provider', 'revision', 'status', 'complete', 'current', 'denominator', 'counts', 'quarantined')}
                    for r in value['results']]}


def snapshot(memory, identity, milestone):
    """Actual committed facts, fixed field projections, no restore/authority data.

    Excludes owner secrets/hashes, permits, raw evidence/prompts/summaries,
    private paths and action/request payloads. Oversize is unavailable.
    """
    require(milestone in ('PR_OPEN', 'TICKET_COMPLETE'), 'Unsupported export boundary')
    observed = memory.observation()
    require(observed['health'] == 'SYNCED' and observed['local_owner'], 'Current local owner required')
    state, tasks = observed['state'], observed['tasks']
    execution, guard = state['execution'], state['progress_guard']
    result = {'format': 'ADP_OBSERVATION_NOT_RESTORABLE', 'checkpoint': observed['checkpoint'],
        'repository_id': memory.repository_id, 'identity': data(identity) if is_dataclass(identity) else identity, 'milestone': milestone,
        'bundle_digest': digest({'state': state, 'tasks': tasks}),
        'state': {k: state[k] for k in ('schema_version', 'revision', 'generation', 'assignment_sequence')},
        'task_epochs': guard['task_epochs'],
        'tasks': {k: {**{n: t[n] for n in ('id', 'source_revision', 'iteration', 'phase')},
            'assignments': {aid: {**{n: a[n] for n in ('generation', 'worker', 'source_revision', 'status')},
                                 'result': _result(a['result'])} for aid, a in t['assignments'].items()}} for k, t in tasks.items()},
        'requirements': {k: {n: r[n] for n in ('mode', 'sequence', 'counters', 'limits', 'seen_facts', 'unresolved', 'pending_dependencies')}
                         for k, r in guard['requirements'].items()},
        'execution_tasks': {k: {**{n: t[n] for n in ('task_id', 'identity', 'revision', 'source_ref', 'product_iteration', 'kind', 'stage')},
            'jobs': {aid: {**{n: j[n] for n in ('request_id', 'role', 'generation', 'revision', 'status', 'validation_stop', 'started', 'deadline', 'elapsed')},
                          'receipt': _reference(j['receipt']), 'result': _result(j['result'])} for aid, j in t['jobs'].items()},
            'review': None if t['review'] is None else {n: _reference(t['review'][n]) for n in ('revision', 'reviewer', 'receipt')}}
            for k, t in execution['tasks'].items()},
        'effects': {k: {**{n: a[n] for n in ('operation', 'task_key', 'generation', 'revision', 'source_ref', 'expected_target', 'status')},
            'target': _reference(a['target']), 'observation': None if a['observation'] is None else
                {n: _reference(a['observation'][n]) for n in ('status', 'reference', 'revision', 'body_digest')}} for k, a in execution['actions'].items()},
        'publications': {k: {**{n: p[n] for n in ('action', 'body_digest')}, 'reference': _reference(p['reference'])}
                         for k, p in execution['publications'].items()},
        'product_flows': {k: {**{n: f[n] for n in ('revision', 'phase', 'merge_result')},
            'original': _reference(f['original']), 'preparation': _reference(f['preparation']),
            'pull': None if f['pull'] is None else {**{n: f['pull'][n] for n in ('id', 'number', 'repository_id')}, 'url': _reference(f['pull']['url'])},
            'gates': [_gate(g) for g in f['gates']]} for k, f in execution['product_flows'].items()},
        'lifecycles': {k: {**{n: l[n] for n in ('mode', 'phase', 'job', 'expires', 'policy', 'journal')}, 'packet': _reference(l['packet'])}
                       for k, l in execution['lifecycles'].items()},
        'track': None if execution['track'] is None else {
            **{n: execution['track'][n] for n in ('id', 'config', 'generation', 'issued_at', 'expires', 'maximum_rounds', 'used_rounds',
                                                 'maximum_tasks', 'maximum_parallel', 'status')},
            'slots': {k: {**{n: s[n] for n in ('identity', 'task_id', 'status', 'disposition')}, 'packet': _reference(s['packet'])}
                      for k, s in execution['track']['slots'].items()}},
        'ticket_effects': {k: {**{n: t[n] for n in ('task_id', 'generation', 'requirement', 'status', 'observed_revision', 'assignment')},
            'reference': _reference(t['reference']), 'receipt': _reference(t['receipt']),
            'identity': {'repository_id': memory.repository_id, 'issue_id': t['request']['issue_id'], 'number': t['request']['number']}}
            for k, t in execution['ticket_effects'].items()}}
    require(not credential_shaped(result), 'Snapshot contains credential-shaped data')
    return observed, encode(result, MAX_JSON)


def export(memory, destination, identity, milestone, service, authorize, *, seconds=None):
    """One ordinary bounded export; no retry, checkpoint, reservation or restore.

    The caller's finite authority is rechecked before every changing request.
    Unconfirmed stop remains UNKNOWN in this service and in the existing
    supervisor evidence; it never shares or clears a product stop receipt.
    """
    checkpoint = None
    seed = None
    try:
        validate_selection(destination)
        require(destination is not None and service.target.owner + '/' + service.target.name == destination
                and service.target.branch == BRANCH, 'Exact selected backup recipient required')
        require(service.control is None, 'Optional export must not share product stop accounting')
        if current_budget() is not None and current_budget().name != 'backup.export':
            return {'status': 'UNAVAILABLE', 'destination': destination,
                    'warning': 'Optional export skipped inside a mandatory network operation'}
        with service.bounded(name='backup.export', seconds=seconds):
            observed, raw = snapshot(memory, identity, milestone)
            checkpoint = observed['checkpoint']
            def fence():
                require(authorize() is True, 'Current finite backup authority required')
                current = memory.observation()
                require(current['health'] == 'SYNCED' and current['local_owner']
                    and (current['checkpoint'], current['state']['generation'], current['state']['owner']) ==
                    (checkpoint, observed['state']['generation'], observed['state']['owner']), 'Export subject changed')
                return True
            service.transport.authorize_write = fence
            fence()
            def repository():
                repo = service.request('GET', service.target.api)
                require(type(repo) is dict and (repo.get('id'), repo.get('node_id'), repo.get('full_name')) ==
                (service.target.database_id, service.target.node_id, destination)
                and type(repo.get('permissions')) is dict and repo['permissions'].get('push') is True,
                    'Current backup repository identity and write permission required')
                from .policy_schema import branch as validate_branch
                validate_branch(repo.get('default_branch'))
                require(repo['default_branch'] != BRANCH, 'Backup branch is the current default branch')
                return repo
            repo = repository()
            branch = service._repository(REF_QUERY, {'ref': service.target.ref})
            require('ref' in branch, 'Exact backup ref observation required')
            if branch['ref'] is None:
                from .policy_schema import branch as validate_branch
                validate_branch(repo.get('default_branch'))
                seed = GitHubCAS(replace(service.target, branch=repo['default_branch']), service.transport,
                    runtime_settings=service.runtime_settings, clock=service.clock)
                base = seed._inspect_ref()
                require(base is not None, 'Existing default commit required to create backup branch')
                repository()
                fence()
                service.cas(None, base, digest({'checkpoint': checkpoint, 'destination': destination}))
            else:
                item = branch['ref']
                require(item.get('prefix') == 'refs/heads/' and item.get('name') == BRANCH
                    and type(item.get('target')) is dict and item['target'].get('__typename') == 'Commit', 'Invalid backup branch')
                oid(item['target'].get('oid'))
            path = service.target.api + '/contents/.adp/backup/' + digest(memory.repository_id) + '/' + digest(identity) + '/snapshot.json'
            previous = service.request('GET', path + '?ref=adp%2Fbackup', missing=True)
            payload = {'message': 'ADP portable snapshot', 'branch': BRANCH,
                       'content': base64.b64encode(raw).decode('ascii')}
            if previous is not None:
                require(type(previous) is dict and previous.get('type') == 'file', 'Exact backup file required')
                payload['sha'] = oid(previous.get('sha'))
            repository()
            fence()
            response = service.request('PUT', path, payload)
            expected = __import__('hashlib').sha1(b'blob ' + str(len(raw)).encode() + b'\0' + raw).hexdigest()
            require(type(response) is dict and type(response.get('content')) is dict
                and response['content'].get('sha') == expected and type(response.get('commit')) is dict,
                'Snapshot acknowledgement identity differs')
            commit = oid(response['commit'].get('sha'))
            actual = service.request('GET', path + '?ref=adp%2Fbackup')
            require(type(actual) is dict and actual.get('type') == 'file' and actual.get('sha') == expected
                and actual.get('encoding') == 'base64' and type(actual.get('content')) is str
                and base64.b64decode(actual['content'].replace('\n', ''), validate=True) == raw, 'Snapshot observation differs')
            return {'status': 'BACKUP_EXPORTED', 'checkpoint': checkpoint, 'destination': destination, 'commit': commit}
    except Exception:
        # No raw error/response is public. Never cancel, reconcile, retry or clear
        # the service's original uncertain-stop receipt from this warning path.
        return {'status': 'BACKUP_FAILED', 'checkpoint': checkpoint, 'destination': destination,
                'unconfirmed_transport': bool(service.unconfirmed_contexts() or seed is not None and seed.unconfirmed_contexts()),
                'warning': 'Optional export unavailable; product result unchanged; no automatic retry'}


def personal(c, milestone):
    destination = c.personal.plan['backup_repository']
    if destination is None:
        return None
    if current_budget() is not None:
        return {'status': 'UNAVAILABLE', 'destination': destination,
                'warning': 'Optional export skipped inside a mandatory network operation'}
    try:
        from .personal_network import PersonalGitHubTransport
        original = c.product.service
        transport = PersonalGitHubTransport(destination,
            protected_roots=(c.personal.directory, c.personal.feature), runtime_settings=original.runtime_settings)
        c.personal.live(c.clock(), owner=True)
        with operation_scope(transport.runtime_settings, name='backup.export',
                             seconds=c.personal.plan['window']['expires_at'] - c.clock()):
            c.personal.live(c.clock(), owner=True)
            repo = GitHubCAS._response(transport.get('/repos/' + destination))
            require(type(repo) is dict and repo.get('full_name') == destination
                and type(repo.get('permissions')) is dict and repo['permissions'].get('push') is True,
                'Selected backup recipient is unavailable or not writable')
            target = GitHubTarget(c.memory.repository_id, repo['node_id'], repo['id'], *destination.split('/'), BRANCH)
            transport.target = target  # Pin only this actual authenticated response; no speculative IDs.
            service = GitHubCAS(target, transport, runtime_settings=original.runtime_settings, clock=c.clock)
            def authorize():
                c.personal.live(c.clock(), owner=True)
                require(destination != c.personal.plan['repository']['name'] or
                    all(value(root, 'symbolic-ref', 'HEAD') != 'refs/heads/' + BRANCH
                        for root in (c.personal.plan['checkout']['path'], c.personal.feature)),
                    'Backup branch is the actual product branch')
                return True
            return export(c.memory, destination, c.personal.intent['original']['identity'], milestone, service, authorize)
    except Exception as error:
        return {'status': 'UNAVAILABLE', 'destination': destination,
                'unconfirmed_transport': isinstance(error, UnconfirmedValidation),
                'warning': 'Optional backup recipient unavailable; product result unchanged'}


def milestone(c, identity, stage):
    """Attach only actual milestone outcomes to the existing invocation result."""
    callback = getattr(c, 'backup_export', None)
    if callback is not None:
        # The optional callback is installed from the verified signed selection.
        try:
            result = callback(identity, stage)
        except Exception:
            result = {'status': 'BACKUP_FAILED', 'warning': 'Optional export unavailable; product result unchanged'}
        c.backup_results.append(result)


def signed(c, profile, original, identity, stage):
    destination = profile.payload['memory']['backup_repository']
    if destination != profile.payload['repository']['name']:
        return {'status': 'UNAVAILABLE', 'destination': destination,
                'warning': 'Selected backup is outside the existing immutable credential scope; no permission widening'}
    from .network_http import GitHubHTTPTransport
    transport = GitHubHTTPTransport(original.transport._credential, authority=original.transport._authority,
                                   clock=original.clock, runtime_settings=original.runtime_settings)
    service = GitHubCAS(replace(original.target, branch=BRANCH), transport,
                        runtime_settings=original.runtime_settings, clock=original.clock)
    def authorize():
        profile.live()
        require(all(value(t.workspace, 'symbolic-ref', 'HEAD') != 'refs/heads/' + BRANCH for t in profile.tasks),
                'Backup branch is an actual selected product branch')
        return True
    return export(c.memory, destination, identity, stage, service, authorize,
                  seconds=min(profile.evidence.expires_at, profile.payload['window']['expires_at']) - profile.trust.clock())
