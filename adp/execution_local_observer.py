"""One fixed read-only local effect observation under the native subreaper.

No mutation entry, shell, project Python, credential or execution authority.
The parent supplies an original bounded CLEANUP clock and authenticates output.
"""
from pathlib import Path
import sys

if __package__ in (None, ''):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    __package__ = 'adp'

from .config import Config, safe_path
from .discovery_schema import typed
from .execution_ports import GitExecutionPort
from .execution_types import ExternalObservation
from .errors import ADPError
from .guard_types import data
from .git import read_allowance
from .personal_git import administration
from .policy_schema import fingerprint, product_path, ref, sha
from .schema import decode, encode, fields, require


def observe(packet):
    fields(packet, 'root remote repository author administrations action')
    root = safe_path(Path(packet['root']))
    action = packet['action']
    fields(action, 'operation revision source_ref target expected_target payload')
    require(action['operation'] in ('STAGE', 'COMMIT'), 'Unsupported local readback operation')
    sha(action['revision']);ref(action['source_ref']);ref(action['target'])
    if action['expected_target'] is not None:sha(action['expected_target'])
    payload = action['payload']
    if action['operation'] == 'STAGE':
        fields(payload, 'paths index_digest worktree_digest')
        require(type(payload['paths']) is list and 0 < len(payload['paths']) <= 32, 'Bounded original paths required')
        for path in payload['paths']:product_path(path)
        fingerprint(payload['worktree_digest'])
    else:
        fields(payload, 'subject body index_digest')
        require(type(payload['subject']) is str and type(payload['body']) is str
            and len(payload['subject']) <= 512 and len(payload['body']) <= 8192, 'Original commit message exceeds bound')
    fingerprint(payload['index_digest'])
    originals = packet['administrations']
    require(type(originals) is list and 1 <= len(originals) <= 2, 'Original administration inventory required')
    def unchanged():
        for entry in originals:
            fields(entry, 'root expected')
            if administration(safe_path(Path(entry['root']))) != entry['expected']:return False
        return True
    if not unchanged():return dict(observation=None, refusal='ORIGINAL_ADMINISTRATION_CHANGED')
    feature = [entry['expected'] for entry in originals if entry['root'] == str(root)]
    require(bool(feature) and all(expected == feature[0] for expected in feature), 'Original feature administration is missing')
    port = GitExecutionPort(Config(root, packet['remote'], packet['repository']),
        bound_git_directory=Path(feature[0]['directory']['path']), expected_author=packet['author'])
    result = port.observe(action)
    if not unchanged():return dict(observation=None, refusal='ORIGINAL_ADMINISTRATION_CHANGED')
    typed(ExternalObservation, data(result))
    return dict(observation=data(result), refusal=None)


def main():
    # Reserve the bounded control envelope within the original 64KiB/128-line
    # capture. Every inner Git admission, launch and stdout/stderr byte counts.
    with read_allowance(calls=128, samples=96, payload_bytes=57344) as usage:
        try:
            result = observe(decode(sys.stdin.buffer.read(65537), 65536))
        except (ADPError, OSError, ValueError, TypeError, KeyError):
            exhausted = (usage['admitted'] > 128 or usage['samples'] >= 96 or usage['payload_bytes'] >= 57344)
            result = dict(observation=None, refusal='RESOURCE_LIMIT_EXHAUSTED' if exhausted else 'LOCAL_EFFECT_UNVERIFIED')
    result['usage'] = {k:v for k,v in usage.items() if k != 'limits'}
    sys.stdout.buffer.write(encode(result, 8192))


if __name__ == '__main__':main()
