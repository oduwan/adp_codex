"""Opt-in, bounded observational export. Never canonical state or authority."""
from dataclasses import is_dataclass, replace
import base64
import re

from .discovery_schema import digest
from .execution_privacy import credential_shaped
from .guard_types import data
from .network_git import GitHubCAS, GitHubTarget, REF_QUERY
from .network_objects import oid
from .schema import MAX_JSON, encode, require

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


def snapshot(memory, identity, milestone):
    """Fixed allowlisted projection of actual committed facts, not a restore format.

    Excludes owner secrets/hashes, permits, raw evidence, prompts, private paths,
    action payloads and arbitrary Worker summaries. Oversize is unavailable.
    """
    require(milestone in ('PR_OPEN', 'TICKET_COMPLETE'), 'Unsupported export boundary')
    observed = memory.observation()
    require(observed['health'] == 'SYNCED' and observed['local_owner'], 'Current local owner required')
    state, tasks = observed['state'], observed['tasks']
    guard = state['progress_guard']
    result = {'format': 'ADP_OBSERVATION_NOT_RESTORABLE', 'checkpoint': observed['checkpoint'],
        'repository_id': memory.repository_id, 'identity': data(identity) if is_dataclass(identity) else identity, 'milestone': milestone,
        'bundle_digest': digest({'state': state, 'tasks': tasks}),
        'state': {k: state[k] for k in ('schema_version', 'revision', 'generation', 'assignment_sequence')},
        'task_epochs': guard['task_epochs'],
        'tasks': {k: {name: t[name] for name in ('id', 'source_revision', 'iteration', 'phase')}
                  for k, t in tasks.items()},
        'requirements': {k: {name: r[name] for name in ('mode', 'sequence', 'counters')}
                         for k, r in guard['requirements'].items()},
        'effects': {k: {name: a[name] for name in ('operation', 'task_key', 'revision', 'source_ref', 'status')}
                    for k, a in state['execution']['actions'].items()}}
    require(not credential_shaped(result), 'Snapshot contains credential-shaped data')
    return observed, encode(result, MAX_JSON)


def export(memory, destination, identity, milestone, service, authorize):
    """One ordinary bounded export; no retry, checkpoint, reservation or restore.

    The caller's finite authority is rechecked before every changing request.
    An unconfirmed service stop remains in the existing control receipt even
    though an export failure never changes the preceding product success.
    """
    checkpoint = None
    try:
        validate_selection(destination)
        require(destination is not None and service.target.owner + '/' + service.target.name == destination
                and service.target.branch == BRANCH, 'Exact selected backup recipient required')
        service.bind_control(memory.control)
        with service.bounded(name='backup.export'):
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
            repo = service.request('GET', service.target.api)
            require(type(repo) is dict and (repo.get('id'), repo.get('node_id'), repo.get('full_name')) ==
                (service.target.database_id, service.target.node_id, destination)
                and type(repo.get('permissions')) is dict and repo['permissions'].get('push') is True,
                'Current backup repository identity and write permission required')
            branch = service._repository(REF_QUERY, {'ref': service.target.ref})
            require('ref' in branch, 'Exact backup ref observation required')
            if branch['ref'] is None:
                from .policy_schema import branch as validate_branch
                validate_branch(repo.get('default_branch'))
                seed = GitHubCAS(replace(service.target, branch=repo['default_branch']), service.transport,
                    runtime_settings=service.runtime_settings, clock=service.clock)
                seed.bind_control(memory.control)
                base = seed._inspect_ref()
                require(base is not None, 'Existing default commit required to create backup branch')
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
                'warning': 'Optional export unavailable; product result unchanged; no automatic retry'}


def personal(c, milestone):
    destination = c.personal.plan['backup_repository']
    if destination is None:
        return None
    if destination != c.personal.plan['repository']['name']:
        return {'status': 'UNAVAILABLE', 'destination': destination,
                'warning': 'No existing authenticated backup recipient binding; no destination discovery or permission widening'}
    try:
        from .personal_network import PersonalGitHubTransport
        original = c.product.service
        target = replace(original.target, branch=BRANCH)
        service = GitHubCAS(target, PersonalGitHubTransport(target,
            protected_roots=(c.personal.directory, c.personal.feature)),
            runtime_settings=original.runtime_settings, clock=c.clock)
        return export(c.memory, destination, c.personal.intent['original']['identity'], milestone, service,
                      lambda: bool(c.personal.live(c.clock(), owner=True)))
    except Exception:
        return {'status': 'UNAVAILABLE', 'destination': destination, 'warning': 'Optional backup recipient unavailable; product result unchanged'}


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
    service = GitHubCAS(replace(original.target, branch=BRANCH), original.transport,
                        runtime_settings=original.runtime_settings, clock=original.clock)
    def authorize():
        profile.live()
        return True
    return export(c.memory, destination, identity, stage, service, authorize)
