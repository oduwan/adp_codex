"""Narrow observed Git/forge effects. No merge, release, deployment or force."""
from __future__ import annotations

import hashlib
import json
import math
import os
import selectors
import secrets
import signal
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from copy import deepcopy
from pathlib import Path

from .config import load_json, remote_identity, safe_path
from .discovery_schema import digest, typed
from .errors import ADPError, GitError
from .execution_types import ExternalObservation, ValidationResult
from .git import author, git, value
from .guard_types import Outcome, data
from .policy_adapters import working_tree_digest
from .policy_types import Effect, Operation, OutcomeCount
from .schema import decode, encode, fields, integer, require
from .storage import atomic, locked, mkdir_private



def local_observer_result(output, *, allow_refused=False):
    from .schema import decode
    reply = decode(output, 8192);fields(reply, 'observation refusal' + (' usage' if 'usage' in reply else ''))
    if 'usage' in reply:  # Literal retained replies; fresh stages have only compact result/stop evidence.
        fields(reply['usage'], 'admitted launched samples payload_bytes')
        require(all(type(v) is int and v >= 0 for v in reply['usage'].values())
            and reply['usage']['launched'] <= min(128, reply['usage']['admitted']) and reply['usage']['admitted'] <= 129
            and reply['usage']['samples'] <= reply['usage']['payload_bytes'] <= 57345, 'Malformed native inner Git accounting')
    require(reply['refusal'] in (None, 'ORIGINAL_ADMINISTRATION_CHANGED', 'LOCAL_EFFECT_UNVERIFIED', 'RESOURCE_LIMIT_EXHAUSTED'), 'Malformed native local observer result')
    if reply['refusal'] == 'RESOURCE_LIMIT_EXHAUSTED':
        from .runtime_limits import BudgetRefusal
        raise BudgetRefusal('RESOURCE_LIMIT_EXHAUSTED', 'Original cleanup Git IO allowance exhausted; retain native facts')
    if 'usage' in reply:
        require(reply['usage']['samples'] <= 96 and reply['usage']['payload_bytes'] <= 57344
            and reply['usage']['admitted'] <= 128, 'Native Git observer exceeded its original read allowance')
    if allow_refused and reply['refusal'] in ('ORIGINAL_ADMINISTRATION_CHANGED', 'LOCAL_EFFECT_UNVERIFIED'):
        require(reply['observation'] is None, 'A refused observer cannot claim an effect')
        return None
    require(reply['refusal'] is None, 'Original local observation refused: ' + str(reply['refusal']))
    return typed(ExternalObservation, reply['observation'])


class LocalGitExecution:
    """Finite native commands under one existing local action/Guard owner.

    Private intent-bound process receipts supply facts only. Canonical attempts,
    settlement and successor admission remain in the original Guard.
    """
    def __init__(self, directory, owner, bound, *, create=False, samples=1000, payload_bytes=1048576):
        from .guard_schema import attempt_clock
        from .execution_schema import fingerprint
        attempt_clock(bound)
        fingerprint(owner)
        integer(samples, 1);integer(payload_bytes, 1)
        require(samples <= 1000 and payload_bytes <= 1048576, 'Local output limits exceed the admitted action ceiling')
        require(bound['kind'] in ('LOCAL', 'CLEANUP'), 'A local operation needs its original LOCAL or factual CLEANUP clock')
        if bound['kind'] == 'CLEANUP':
            require(bound['limit_ms'] <= 5000 and bound['limit_source'] == 'ATTEMPT', 'Factual local readback needs its separate finite cleanup bound')
        self.directory, self.owner, self.bound = safe_path(directory), owner, deepcopy(bound)
        binding = dict(schema_version=1, owner=owner, clock=self.bound, limits=dict(samples=samples, payload_bytes=payload_bytes))
        path = self.directory / 'owner.json'
        if create:
            require(not self.directory.exists(), 'A local execution owner cannot be reminted')
            mkdir_private(self.directory, parents=True)
            atomic(path, encode(dict(binding, commands=0)), replace=False)
        require(self.directory.exists() and self.directory.stat().st_uid == os.getuid()
            and self.directory.stat().st_mode & 0o777 == 0o700, 'Retain the protected original local execution directory')
        self.binding = binding
        self._owner()

    def _owner(self):
        try:
            row = load_json(self.directory / 'owner.json', protected=True)
        except OSError:
            raise ADPError('Original local execution owner is unavailable; stop remains unknown') from None
        fields(row, 'schema_version owner clock limits commands')
        from .guard_schema import attempt_clock
        attempt_clock(row['clock'])
        fields(row['limits'], 'samples payload_bytes')
        for amount in row['limits'].values():integer(amount, 1)
        require(type(row['schema_version']) is int and all(row[k] == v for k,v in self.binding.items())
            and type(row['commands']) is int and 0 <= row['commands'] <= 128,
            'Original local execution binding changed')
        return row

    def observations(self):
        paths = sorted(self.directory.glob('command-*.json'))
        owner = self._owner()
        require(owner['commands'] <= len(paths) <= min(128, owner['commands'] + 1), 'Original submitted local command intent is missing')
        rows = []
        for index, path in enumerate(paths):
            row = load_json(path, 8192, protected=True)
            fields(row, 'ordinal owner subject nonce phase pid output_bytes output_samples' + (' nonlaunch_at_ms' if row.get('phase') == 'NOT_LAUNCHED' else ''))
            require(path.name == 'command-%03d.json' % index and type(row['ordinal']) is int and row['ordinal'] == index and row['owner'] == self.owner
                and row['phase'] in ('STARTING', 'RUNNING', 'NOT_LAUNCHED') and type(row['nonce']) is str and len(row['nonce']) == 32,
                'Original local command binding changed')
            from .execution_schema import fingerprint
            fingerprint(row['subject'])
            require(all(c in '0123456789abcdef' for c in row['nonce'])
                and (row['pid'] is None if row['phase'] in ('STARTING', 'NOT_LAUNCHED') else type(row['pid']) is int and row['pid'] > 0)
                and type(row['output_bytes']) is int and 0 < row['output_bytes'] <= self.binding['limits']['payload_bytes']
                and type(row['output_samples']) is int and 0 < row['output_samples'] <= self.binding['limits']['samples'],
                'Original local command launch identity differs')
            nonlaunch = row['phase'] == 'NOT_LAUNCHED'
            if nonlaunch:
                require(type(row['nonlaunch_at_ms']) is int and row['nonlaunch_at_ms'] >= self.bound['started_ms'],
                    'Original positively observed local nonlaunch timing differs')
            stop_path = self.directory / ('stop-%03d.json' % index)
            stop = load_json(stop_path, 8192, protected=True) if stop_path.exists() else None
            prepared = index == owner['commands']
            if prepared:
                require(row['phase'] == 'STARTING' and row['pid'] is None and stop is None,
                    'Unsubmitted local command conflicts with native launch evidence')
            capture = stop.get('capture', {}) if type(stop) is dict else {}
            positive = (type(stop) is dict and stop.get('stopped') is True and stop.get('request_digest') == row['subject']
                and (row['pid'] is None or stop.get('pid') == row['pid']) and capture.get('launch_nonce') == row['nonce']
                and capture.get('domain') == self.bound['domain'] and type(capture.get('started_ms')) is int
                and type(capture.get('stopped_ms')) is int and capture['stopped_ms'] >= capture['started_ms'] >= self.bound['started_ms']
                and type(capture.get('cli_started')) is bool and type(stop.get('pid')) is int and stop['pid'] > 0
                and type(capture.get('bytes')) is int and 0 <= capture['bytes'] <= row['output_bytes'] + 1
                and type(capture.get('samples')) is int and 0 <= capture['samples'] <= capture['bytes'])
            require(not nonlaunch or stop is None, 'Positive local nonlaunch conflicts with a supervisor receipt')
            rows.append(dict(intent=row, stop=stop if positive else None, nonlaunch=nonlaunch or prepared))
        return rows

    def stopped(self):
        rows = self.observations()
        require(all(row['stop'] is not None or row['nonlaunch'] for row in rows), 'Original local command stop receipt is missing or unconfirmed')
        return rows

    def output(self, ordinal, argv, input=None):
        """Authenticate a retained completed command; never launch or renew it."""
        rows = self.stopped()
        require(type(ordinal) is int and 0 <= ordinal < len(rows), 'Original command output ordinal is missing')
        row = rows[ordinal];intent, stop = row['intent'], row['stop']
        expected = digest(dict(owner=self.owner, ordinal=ordinal, argv=argv,
            input=hashlib.sha256(input or b'').hexdigest(), nonce=intent['nonce'],
            output_bytes=intent['output_bytes'], output_samples=intent['output_samples']))
        require(not row['nonlaunch'] and stop is not None and stop['status'] == 'EXITED' and stop['cli_exit'] == 0
            and intent['subject'] == expected, 'Original completed command input/result binding differs')
        return self.captured(row)

    def captured(self, row, *, within_limits=True):
        """Result/usage integrity is separate from original process stop facts."""
        intent, stop = row['intent'], row['stop']
        require(stop is not None, 'Original captured result has no authentic stopped process')
        import stat
        try:
            path = safe_path(self.directory / ('output-%03d.bin' % intent['ordinal']))
            descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            try:
                metadata = os.fstat(descriptor)
                require(stat.S_ISREG(metadata.st_mode) and metadata.st_uid == os.getuid() and metadata.st_nlink == 1
                    and not metadata.st_mode & 0o077 and metadata.st_size <= intent['output_bytes'] + 1,
                    'Invalid protected captured command output')
                require(metadata.st_size == stop['capture']['bytes'], 'Original completed command output differs from stopped capture')
                output = os.read(descriptor, intent['output_bytes'] + 2)
            finally:os.close(descriptor)
        except OSError:
            raise ADPError('Original captured command output is unavailable; stop grants no result or quota') from None
        capture = stop['capture']
        require(len(output) <= intent['output_bytes'] + 1 and len(output) == capture['bytes']
            and output.count(b'\n') == capture['samples'] and hashlib.sha256(output).hexdigest() == capture['sha256'],
            'Original completed command output differs from stopped capture')
        require(not within_limits or len(output) <= intent['output_bytes'] and capture['samples'] <= intent['output_samples'],
            'Original captured command exceeded its output allowance')
        return output

    def run(self, argv, environment, input, limit):
        from .runtime_limits import attempt_remaining
        from .execution_supervisor import launch_mask
        rows = self.stopped()  # A cold unknown stage cannot overlap its replacement.
        if self.bound['kind'] == 'CLEANUP':
            self._readback_argv(argv, input)
        else:
            expected = (sys.executable, '-I', '-B', str(Path(__file__).with_name('execution_local_observer.py')), '--execute-local')
            require(tuple(argv) == expected and type(input) is bytes and 0 < len(input) <= 65536,
                'Local execution admits one fixed original Git stage')
        require(not rows, 'Original local stage already has a dispatch; reconcile its facts before a successor')
        remaining = attempt_remaining(self.bound) / 1000
        caps = self.binding['limits']
        index, nonce = 0, secrets.token_hex(16)
        cap = min(limit, caps['payload_bytes'])
        subject = digest(dict(owner=self.owner, ordinal=index, argv=argv, input=hashlib.sha256(input or b'').hexdigest(), nonce=nonce,
            output_bytes=cap, output_samples=caps['samples']))
        path = self.directory / ('command-%03d.json' % index)
        stop_path, output_path = self.directory / ('stop-%03d.json' % index), self.directory / ('output-%03d.bin' % index)
        row = dict(ordinal=index, owner=self.owner, subject=subject, nonce=nonce, phase='STARTING', pid=None,
            output_bytes=cap, output_samples=caps['samples'])
        atomic(path, encode(row), replace=False)
        owner = self._owner()
        require(owner['commands'] == index, 'Local command ordinal changed before submission')
        owner['commands'] += 1
        atomic(self.directory / 'owner.json', encode(owner))  # Before Popen, independent of the child receipt.
        command = (sys.executable, '-I', '-B', str(Path(__file__).with_name('execution_supervisor.py')),
            '--receipt', str(stop_path), '--request-digest', subject, '--seconds', str(max(1, math.ceil(remaining))),
            '--monotonic-deadline', str((self.bound['started_ms'] + self.bound['limit_ms']) / 1000),
            '--output', str(output_path), '--output-bytes', str(cap), '--output-samples', str(caps['samples']),
            '--launch-nonce', nonce,
            '--workspace', decode(input, 65536)['root'], '--admitted', '[]', '--', *argv)
        process = None
        try:
            try:
                with launch_mask():
                    process = subprocess.Popen(command, stdin=subprocess.PIPE if input is not None else subprocess.DEVNULL,
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=environment, umask=0o077,
                        start_new_session=True, bufsize=0)
            except OSError:
                if process is None:  # Completed native Popen failure, never a missing receipt inference.
                    row.update(phase='NOT_LAUNCHED', nonlaunch_at_ms=int(time.monotonic() * 1000));atomic(path, encode(row))
                raise
            row.update(phase='RUNNING', pid=process.pid);atomic(path, encode(row))
            try:
                process.communicate(input=input, timeout=max(.001, attempt_remaining(self.bound) / 1000) + 6)
            except BaseException:
                if process.poll() is None:os.kill(process.pid, signal.SIGTERM)
                process.wait(timeout=8)
                raise
            observed = self.stopped()[-1]
            stopped = observed['stop']
            require(stopped['status'] == 'EXITED' and stopped['cli_exit'] == 0, 'Local Git command did not complete successfully')
            return self.captured(observed)
        except (OSError, subprocess.TimeoutExpired) as error:
            raise GitError('Local Git execution requires original stop/result reconciliation') from error
        finally:
            if process is not None and process.stdin is not None:process.stdin.close()
            if process is not None and process.poll() is None:
                try:
                    os.kill(process.pid, signal.SIGTERM);process.wait(timeout=8)
                finally:
                    self.stopped()

    @staticmethod
    def _readback_argv(argv, input):
        """Only the existing local effect observer's fixed nonmutating shapes."""
        observer = (sys.executable, '-I', '-B', str(Path(__file__).with_name('execution_local_observer.py')))
        if tuple(argv) == observer:
            require(type(input) is bytes and 0 < len(input) <= 65536, 'Bounded local observer input required')
            return
        raise ADPError('Factual cleanup admits only the fixed local effect observer')


def local_readback_facts(base, entries):
    """The existing owners share native cleanup authentication, not a ledger."""
    observations=[]
    for entry in entries:
        directory=base/entry['id']
        if entry['phase']=='PREPARED' and not directory.exists():
            observations.append(dict(id=entry['id'],commands=[]));continue
        require(entry['clock'] is not None,'Readback owner exists before its original dispatch clock')
        native=LocalGitExecution(directory,entry['id'],entry['clock'],samples=128,payload_bytes=65536)
        records=native.stopped()
        for record in records:
            if record['stop'] is not None:native.captured(record,within_limits=False)
        require(entry['phase']=='SUBMITTED' or not records,'Unsubmitted readback has conflicting native execution')
        observations.append(dict(id=entry['id'],commands=records))
    return observations


def retained_local_readback(base, entries, argv, packet):
    local_readback_facts(base,entries)  # A newer uncertain child fences every cached result.
    if not entries or entries[-1]['phase']!='SUBMITTED':return None
    entry=entries[-1]
    native=LocalGitExecution(base/entry['id'],entry['id'],entry['clock'],samples=128,payload_bytes=65536)
    records=native.stopped()
    if len(records)!=1 or records[0]['stop'] is None or records[0]['stop']['status']!='EXITED' or records[0]['stop']['cli_exit']!=0:return None
    return local_observer_result(native.output(0,argv,packet),allow_refused=True)


class UnconfirmedValidation(ADPError):
    def __init__(self, reference, artifact_path):
        super().__init__("Validation stop is unconfirmed; remaining inventory NOTRUN")
        self.reference, self.artifact_path = reference, artifact_path
        self.results = ()


@contextmanager
def supervised_validation(argv, seconds, *, monotonic_deadline=None):
    temporary = tempfile.TemporaryDirectory(prefix="adp-validation-supervisor-")
    try:
        directory = temporary.name
        path = Path(directory) / "stop.json"
        subject = digest(argv)
        command = (sys.executable, str(Path(__file__).with_name("execution_supervisor.py")),
            "--receipt", str(path), "--request-digest", subject, "--seconds", str(seconds),
            *(("--monotonic-deadline", str(monotonic_deadline)) if monotonic_deadline is not None else ()), "--", *argv)
        yield command, path, subject
    except UnconfirmedValidation:
        temporary._finalizer.detach()  # Private forensic evidence, never product output.
        raise
    finally:
        if temporary._finalizer.alive:
            # Keep actual failed-supervisor cause evidence in its existing
            # private directory even when the caller discards stderr. This
            # diagnostic retention confers no stop or retry authority.
            try:
                observed = load_json(path, 8192) if path.exists() else {}
                retain = type(observed) is dict and bool(observed.get("diagnostics"))
            except (ADPError, OSError):
                retain = True  # Do not destroy an unreadable original receipt.
            if retain:
                temporary._finalizer.detach()
            else:
                temporary.cleanup()


def validation_stopped(path, subject, pid):
    try:
        observed = load_json(path, 8192) if path.exists() else {}
    except (ADPError, OSError):
        observed = {}
    if not (type(observed) is dict and observed.get("stopped") is True
            and observed.get("request_digest") == subject and observed.get("pid") == pid):
        raise UnconfirmedValidation("validation:" + subject, str(path.parent))
    return observed


def validation_capture(directory, index, intent):
    """Authenticate the original check's native stop, separately from output."""
    fields(intent,'root revision command argv clock nonce phase pid')
    from .guard_schema import attempt_clock
    if intent['clock'] is None:
        require(intent['phase'] == 'PREPARED' and intent['pid'] is None,
            'Only an unlaunched declaration may lack its dispatch clock')
    else:attempt_clock(intent['clock'])
    require(intent['phase'] in ('PREPARED','SUBMITTED','NOT_LAUNCHED')
        and type(intent['nonce']) is str and len(intent['nonce']) == 32
        and all(c in '0123456789abcdef' for c in intent['nonce'])
        and (intent['pid'] is None or type(intent['pid']) is int and intent['pid'] > 0), 'Original validation launch binding differs')
    path = directory/('stop-%03d.json'%index)
    if intent['phase'] != 'SUBMITTED':
        require(intent['pid'] is None and not path.exists(), 'Original validation nonlaunch conflicts with native evidence')
        return None
    subject = digest({k:v for k,v in intent.items() if k not in ('phase','pid')})
    native_pid = load_json(path,8192,protected=True).get('pid') if path.exists() else None
    require(type(native_pid) is int and native_pid > 0 and intent['pid'] in (None,native_pid), 'Original validation PID differs')
    stop = validation_stopped(path,subject,native_pid)
    capture = stop.get('capture',{})
    require(capture.get('launch_nonce') == intent['nonce'] and capture.get('domain') == intent['clock']['domain']
        and type(capture.get('cli_started')) is bool
        and type(capture.get('started_ms')) is int and type(capture.get('stopped_ms')) is int
        and capture['stopped_ms'] >= capture['started_ms'] >= intent['clock']['started_ms'],
        'Original validation native capture identity differs')
    return stop


def index_digest(root):
    result = hashlib.sha256()
    git(root, "ls-files", "--stage", "-z", _stream=result.update)
    return result.hexdigest()


def tree_index_digest(root, revision, *, git_reader=None):
    git_reader = git_reader or git
    path_max = os.pathconf(root, 'PC_PATH_MAX')
    name_max = os.pathconf(root, 'PC_NAME_MAX')
    result, pending, previous = hashlib.sha256(), bytearray(), None
    def consume(block):
        nonlocal previous
        pending.extend(block)
        while b'\0' in pending:
            end = pending.index(0)
            require(end <= path_max + 80, 'Native tree path cannot be represented in the selected workspace')
            entry = bytes(pending[:end]);del pending[:end + 1]
            metadata, path = entry.split(b"\t", 1)
            mode, kind, sha = metadata.split()
            require(kind in (b"blob", b"commit") and (previous is None or previous < path),
                "Unsupported or unordered tree entry")
            require(0 < len(path) < path_max and all(0 < len(part) <= name_max for part in path.split(b'/')),
                'Native tree path cannot be represented in the selected workspace')
            result.update(mode + b" " + sha + b" 0\t" + path + b"\0")
            previous = path
        require(len(pending) <= path_max + 80, 'Native tree path cannot be represented in the selected workspace')
    git_reader(root, "ls-tree", "-rz", revision, _stream=consume)
    require(not pending, 'Incomplete native tree listing')
    return result.hexdigest()


class GitExecutionPort:
    """Real local Git effects. Network push requires another strict-CAS port.

    Local push destinations must be explicitly allowlisted bare repositories.
    Immutable object transfer is followed by update-ref's exact old-SHA CAS.
    No force/lease option or unadvertised temporary ref is used.
    """
    def __init__(self, config, *, local_remotes=(), bound_git_directory=None, execution=None, expected_author=None,
                 expected_administration=None):
        self.config = config
        self.root = config.root
        self.execution = execution
        from .git import validate_author
        self.expected_author = validate_author(*expected_author) if expected_author is not None else None
        self.bound_git_directory = safe_path(bound_git_directory) if bound_git_directory is not None else None
        if self.execution is not None or expected_administration is not None:
            from .personal_git import administration
            observed = administration(self.root)
            require(expected_administration is None or observed == expected_administration,
                'Original pinned product administration changed')
            self._original_administration = deepcopy(expected_administration or observed)
        if self.bound_git_directory is not None:
            initial = self._indirections()
            if self.execution is not None or expected_administration is not None:
                marker = self._original_administration['marker']
                require(initial[0] == (marker['device'], marker['inode'], marker['mode'], marker.get('content')),
                    'Original pinned product administration changed')
            require(self._pin_value('rev-parse', '--absolute-git-dir') == str(self.bound_git_directory),
                    "Explicit product Git directory differs from the selected checkout")
            self._bound_common = safe_path(Path(self._pin_value('rev-parse', '--path-format=absolute', '--git-common-dir')))
            self._bound_identities = tuple((p.stat().st_dev, p.stat().st_ino) for p in
                (self.root, self.bound_git_directory, self._bound_common))
            if self.execution is not None or expected_administration is not None:
                original = self._original_administration
                require(str(self.bound_git_directory) == original['directory']['path']
                    and str(self._bound_common) == original['common']['path']
                    and self._bound_identities == tuple((original[n]['device'], original[n]['inode'])
                        for n in ('root', 'directory', 'common')), 'Original pinned product administration changed')
                self._bound_identities = tuple((original[n]['device'], original[n]['inode'])
                    for n in ('root', 'directory', 'common'))
            require(initial == self._indirections(), 'Product Git indirection changed during bounded pinning')
            self._bound_indirections = initial
        self.local_remotes = tuple(safe_path(Path(p)) for p in local_remotes)

    def _pin_value(self, *args):
        return git(self.root, *args).decode('utf-8', 'strict').strip()

    def _indirections(self):
        import stat
        rows = []
        for path in (self.root / '.git', self.bound_git_directory / 'commondir'):
            if not path.exists():
                require(not path.is_symlink(), 'Product Git indirection is a dangling symlink')
                rows.append(None);continue
            safe_path(path)
            info = path.lstat()
            require(info.st_uid == os.getuid() and not info.st_mode & 0o022
                and (stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and info.st_size <= 4096),
                'Product Git indirection is not protected')
            rows.append((info.st_dev, info.st_ino, info.st_mode,
                hashlib.sha256(path.read_bytes()).hexdigest() if stat.S_ISREG(info.st_mode) else None))
        return rows

    def _git(self, *args, **kwargs):
        if self.bound_git_directory is not None:
            require(tuple((safe_path(p).stat().st_dev, p.stat().st_ino) for p in
                    (self.root, self.bound_git_directory, self._bound_common)) == self._bound_identities
                    and self._indirections() == self._bound_indirections,
                    "Pinned product Git administration changed")
        prefix = (("--git-dir", str(self.bound_git_directory), "--work-tree", str(self.root))
                  if self.bound_git_directory is not None else ())
        output = git(self.root, *prefix, *args, **kwargs)
        if self.bound_git_directory is not None:
            require(tuple((safe_path(p).stat().st_dev, p.stat().st_ino) for p in
                (self.root, self.bound_git_directory, self._bound_common)) == self._bound_identities
                and self._indirections() == self._bound_indirections, 'Pinned Git administration changed during native command')
        return output

    def _value(self, *args):
        if self.bound_git_directory is None and self.execution is None:
            return value(self.root, *args)
        return self._git(*args).decode("utf-8", "strict").strip()

    def _reader(self, root, *args, **kwargs):
        require(root == self.root, "Pinned product reader changed workspace")
        return self._git(*args, **kwargs)

    def _index_digest(self):
        result = hashlib.sha256()
        self._git("ls-files", "--stage", "-z", _stream=result.update)
        return result.hexdigest()

    def _working_tree_digest(self):
        if self.bound_git_directory is None and self.execution is None:
            return working_tree_digest(self.root)
        return working_tree_digest(self.root, git_reader=self._reader)

    def local_packet(self, action, administration, *, expected_author=None):
        packet = dict(root=str(self.root), remote=self.config.remote, repository=self.config.identity,
            author=list(expected_author or self.expected_author or author(self.root)),
            administrations=[dict(root=str(self.root), expected=administration)],
            action={k:action[k] for k in ('operation', 'revision', 'source_ref', 'target', 'expected_target', 'payload')})
        argv = (sys.executable, '-I', '-B', str(Path(__file__).with_name('execution_local_observer.py')))
        return argv, encode(packet, 65536)

    def _remote(self):
        endpoint = self._value("remote", "get-url", self.config.remote)
        identity = remote_identity(endpoint, self.root)
        require(identity.startswith("file:"), "UNSUPPORTED_ATOMIC_REF: network push needs an exact-CAS backend")
        path = safe_path(Path(identity[5:]))
        require(path in self.local_remotes and value(path, "rev-parse", "--is-bare-repository") == "true",
                "Local remote is not explicitly authorized")
        return path

    def remote_revision(self, ref):
        lines = self._value("ls-remote", "--refs", self.config.remote, ref).splitlines()
        require(len(lines) <= 1, "Ambiguous remote branch")
        return lines[0].split()[0] if lines else None

    def observe(self, action):
        root, operation, payload = self.root, action["operation"], action["payload"]
        head = self._value("rev-parse", "HEAD")
        source = self._value("symbolic-ref", "HEAD")
        if source != action["source_ref"]:
            return ExternalObservation("UNKNOWN")
        if operation == Operation.STAGE:
            unstaged = self._git("diff", "--no-ext-diff", "--no-textconv", "--name-only", "--", *payload["paths"])
            new = self._git("ls-files", "--others", "--exclude-standard", "--", *payload["paths"])
            if not unstaged and not new and head == action["revision"]:
                return ExternalObservation("PRESENT", "index:" + self._index_digest(), head)
            if head == action["revision"] and self._index_digest() == payload["index_digest"] and self._working_tree_digest() == payload["worktree_digest"]:
                return ExternalObservation("ABSENT")
            return ExternalObservation("UNKNOWN")
        if operation == Operation.COMMIT:
            if head == action["revision"]:
                return ExternalObservation("ABSENT")
            parent = self._value("rev-parse", head + "^")
            message = payload["subject"] + ("\n\n" + payload["body"] if payload["body"] else "")
            if (parent == action["revision"] and tree_index_digest(root, head, git_reader=self._reader) == payload["index_digest"]
                    and self._value("log", "-1", "--format=%B", head) == message.strip()
                    and (self.expected_author is None or tuple(self._value('log', '-1', '--format=%an%x00%ae%x00%cn%x00%ce', head).split('\0')) == self.expected_author * 2)):
                return ExternalObservation("PRESENT", "commit:" + head, head)
            return ExternalObservation("UNKNOWN")
        if operation == Operation.BRANCH:
            refs = self._value("for-each-ref", "--format=%(objectname)", action["target"]).splitlines()
            if refs == [payload["start_revision"]]:
                return ExternalObservation("PRESENT", action["target"], refs[0])
            return ExternalObservation("ABSENT" if not refs else "UNKNOWN")
        if operation == Operation.PUSH:
            remote = self._remote()
            refs = value(remote, "for-each-ref", "--format=%(objectname)", action["target"]).splitlines()
            old = refs[0] if len(refs) == 1 else None
            if old == action["revision"]:
                return ExternalObservation("PRESENT", action["target"], old)
            return ExternalObservation("ABSENT" if old == action["expected_target"] else "UNKNOWN")
        raise ADPError("Unsupported Git execution operation")

    def submit(self, action, provider, plan, authorization):
        require(provider.decide(plan, authorization).effect == Effect.ALLOW, "Fresh exact-operation M3 authorization is required")
        require(plan.request.operation == action["operation"] and plan.task.revision == action["revision"], "Execution plan changed")
        require(plan.task.repository_id == self.config.identity and provider.adapter.config.root == self.root
                and plan.task.source_ref == action["source_ref"] and plan.target_ref == action["target"]
                and plan.expected_target == action["expected_target"] and data(plan.payload) == action["payload"],
                "Execution effect differs from the exact authorized plan")
        require(self._value("rev-parse", "HEAD") == action["revision"]
                and self._value("symbolic-ref", "HEAD") == action["source_ref"], "Source drift before Git mutation")
        if self.execution is not None:
            require(action['operation'] in (Operation.STAGE, Operation.COMMIT), 'Owned local stages admit only STAGE/COMMIT')
            argv, packet = self.local_packet(action, self._original_administration)
            environment = {name:os.environ[name] for name in ('PATH', 'LANG', 'LC_ALL', 'TMPDIR', 'HOME', 'TZ') if name in os.environ}
            reply = decode(self.execution.run((*argv, '--execute-local'), environment, packet, 8192), 8192)
            fields(reply, 'observation refusal')
            require(reply['refusal'] is None, 'Original local stage requires effect reconciliation')
            from .discovery_schema import typed
            return typed(ExternalObservation, reply['observation'])
        return self._submit_local(action)

    def _submit_local(self, action):
        """Fixed local operation body, entered only after the parent M3 grant."""
        require(self._value('rev-parse', 'HEAD') == action['revision']
            and self._value('symbolic-ref', 'HEAD') == action['source_ref'], 'Source drift before Git mutation')
        payload, operation = action["payload"], action["operation"]
        if operation == Operation.STAGE:
            require(self._index_digest() == payload["index_digest"]
                    and self._working_tree_digest() == payload["worktree_digest"], "Staging content/index changed")
            require(all(not (self.root / p).is_dir() for p in payload["paths"]), "Stage explicit files, not an unbounded directory")
            self._git("add", "--", *payload["paths"])
        elif operation == Operation.COMMIT:
            if self.execution is None:
                name, email = author(self.root)
            else:
                from .git import validate_author
                name, email = validate_author(self._value('config', '--get', 'user.name'), self._value('config', '--get', 'user.email'))
            require(self.expected_author is None or (name, email) == self.expected_author, 'Original commit author changed')
            require(self._index_digest() == payload["index_digest"], "Commit index changed")
            tree = self._value("write-tree")
            require(tree_index_digest(self.root, tree, git_reader=self._reader) == payload['index_digest'],
                'Written commit tree differs from the authorized index')
            if tree == self._value("rev-parse", "HEAD^{tree}"):
                return ExternalObservation("PRESENT", "commit:" + action["revision"], action["revision"])
            message = payload["subject"] + ("\n\n" + payload["body"] if payload["body"] else "")
            commit = self._git('-c', 'user.name=' + name, '-c', 'user.email=' + email,
                "commit-tree", tree, "-p", action["revision"], "-F", "-", input=message.encode()).decode().strip()
            self._git("update-ref", action["source_ref"], commit, action["revision"])
        elif operation == Operation.BRANCH:
            require(not payload["reuse"], "Existing branch requires observation, not overwrite")
            self._git("update-ref", action["target"], payload["start_revision"], "0" * len(action["revision"]))
        elif operation == Operation.PUSH:
            remote = self._remote()
            # Copy immutable objects only; create no FETCH_HEAD or tracking ref.
            git(remote, "fetch", "--no-tags", "--no-write-fetch-head", "--no-auto-maintenance", str(self.root), action["revision"])
            git(remote, "update-ref", action["target"], action["revision"], action["expected_target"] or "0" * len(action["revision"]))
        else:
            raise ADPError("No merge, release, deployment or force execution port exists")
        return self.observe(action)


class LocalForgeBackend:
    """Disposable durable forge with atomic idempotency; never contacts GitHub."""
    def __init__(self, directory: Path):
        self.directory = safe_path(directory)
        self.lose_response = False

    def _read(self):
        path = self.directory / "forge.json"
        return load_json(path, 1048576) if path.exists() else {"items": {}}

    def observe(self, key, operation, payload, *, attempted=False):
        item = self._read()["items"].get(key)
        if item is None:
            return ExternalObservation("ABSENT")  # Atomic ledger, not eventual search.
        if item["operation"] != operation or item["digest"] != digest(payload):
            return ExternalObservation("UNKNOWN")
        return ExternalObservation("PRESENT", item["reference"], item["revision"], item["body_digest"])

    def submit(self, key, operation, payload, *, authorization=None, plan_digest=None):
        require(operation in (Operation.PR, Operation.REPORT), "Only PR/product-report effects are supported")
        with locked(self.directory):
            state = self._read()
            if key not in state["items"]:
                require(len(state["items"]) < 32, "Synthetic forge capacity exhausted")
                state["items"][key] = {"operation": operation, "digest": digest(payload),
                    "reference": "fixture:forge/" + str(len(state["items"]) + 1),
                    "revision": payload["revision"], "body_digest": digest(payload.get("body", ""))}
                atomic(self.directory / "forge.json", encode(state, 1048576))
        if self.lose_response:
            self.lose_response = False
            raise OSError("Synthetic lost response after durable external creation")
        return self.observe(key, operation, payload, attempted=True)


class SubprocessValidation:
    """Explicit project-owned argv only; no shell or issue-text commands."""
    def __init__(self, commands, *, trusted_disposable=False, sandbox_prefix=()):
        self.commands = commands
        self.trusted_disposable = trusted_disposable
        self.sandbox_prefix = sandbox_prefix

    def _inventory(self, required):
        require(self.trusted_disposable or self.sandbox_prefix,
                "UNSUPPORTED_VALIDATION_RUNTIME: explicitly select a qualified sandbox or trusted disposable project")
        require(len(self.commands) == len(set(required)) and set(required) == {c.name for c in self.commands},
                "Validation matrix must match each unique required project check exactly once")
        for command in self.commands:
            require(command.argv and command.denominator > 0 and 0 < command.seconds <= 300,
                "Invalid explicit validation budget")

    def prepare(self, directory, root, revision, bound):
        """Original declared units, before the owning canonical SUBMITTED claim."""
        self._inventory(tuple(c.name for c in self.commands))
        mkdir_private(directory, parents=True)
        for index, command in enumerate(self.commands):
            intent = dict(root=str(root), revision=revision, command=data(command), argv=[*self.sandbox_prefix, *command.argv], clock=bound,
                nonce=secrets.token_hex(16), phase='PREPARED', pid=None)
            atomic(directory / ('check-%03d.json' % index), encode(intent), replace=False)

    def bind(self, directory, root, revision, bound):
        """Attach the actual clock to original, still-unlaunched declarations."""
        from .guard_schema import attempt_clock
        attempt_clock(bound)
        for index in range(len(self.commands)):
            intent = self._intent(directory,root,revision,None,index)
            require(intent['phase'] == 'PREPARED' and intent['pid'] is None
                and not (directory/('stop-%03d.json'%index)).exists(), 'Validation declaration already consumed')
            intent['clock'] = bound
            atomic(directory/('check-%03d.json'%index),encode(intent))

    def undispatched(self, directory, root, revision, bound):
        """The owner has canonical PREPARED authority, never SUBMITTED."""
        for index, _ in enumerate(self.commands):
            path = directory / ('check-%03d.json' % index)
            if not path.exists():continue
            intent = self._intent(directory, root, revision, bound, index, allow_unbound=True)
            require(intent['phase'] == 'PREPARED' and intent['pid'] is None
                and not (directory / ('stop-%03d.json' % index)).exists(),
                'Canonical prepared validation conflicts with native dispatch evidence')

    @staticmethod
    def _result(command, revision, outcome, reference, *, counts=None, quarantined=0):
        counts = counts or {name:command.denominator if name == outcome else 0 for name in Outcome}
        return ValidationResult(command.name, revision, outcome, command.denominator, counts[Outcome.PASS],
            reference, tuple(OutcomeCount(name, counts[name]) for name in Outcome), quarantined)

    def _intent(self, directory, root, revision, bound, index, *, allow_unbound=False):
        command = self.commands[index]
        intent = load_json(directory / ('check-%03d.json' % index), 65536, protected=True)
        fields(intent, 'root revision command argv clock nonce phase pid')
        from .guard_schema import attempt_clock
        if bound is not None:attempt_clock(bound)
        require(intent['root'] == str(root) and intent['revision'] == revision
            and intent['command'] == data(command) and (intent['clock'] == bound
                or allow_unbound and intent['clock'] is None and intent['phase'] == 'PREPARED' and intent['pid'] is None)
            and intent['argv'] == [*self.sandbox_prefix, *command.argv]
            and type(intent['nonce']) is str and len(intent['nonce']) == 32
            and all(c in '0123456789abcdef' for c in intent['nonce'])
            and intent['phase'] in ('PREPARED', 'SUBMITTED', 'NOT_LAUNCHED')
            and (intent['pid'] is None or type(intent['pid']) is int and intent['pid'] > 0), 'Original validation unit changed')
        return intent

    def _observed(self, directory, root, revision, bound, index):
        """One original native receipt; direct-child exit is never stop proof."""
        command = self.commands[index]
        intent = self._intent(directory, root, revision, bound, index, allow_unbound=True)
        subject = digest({k:v for k,v in intent.items() if k not in ('phase', 'pid')})
        reference = 'validation:' + subject
        stop = validation_capture(directory,index,intent)
        if stop is None:
            return self._result(command,revision,Outcome.ERROR if intent['phase']=='NOT_LAUNCHED' else Outcome.NOTRUN,reference),None
        capture = stop['capture']
        import stat
        descriptor = os.open(directory / ('output-%03d.bin' % index), os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(descriptor, 'rb', buffering=0) as source:
            require(stat.S_ISREG(os.fstat(source.fileno()).st_mode), 'Original validation output is not regular')
            raw = source.read(65538)
        require(len(raw) <= 65537 and capture.get('bytes') == len(raw)
            and capture.get('sha256') == hashlib.sha256(raw).hexdigest(), 'Original validation output capture differs')
        outcome, counts, quarantined = Outcome.UNKNOWN, None, 0
        if stop['status'] == 'TIMEOUT':outcome = Outcome.TIMEOUT
        elif stop['status'] == 'EXITED' and len(raw) <= 65536:
            try:
                payload = decode(raw, 65536)
                fields(payload, 'denominator counts quarantined')
                require(type(payload['denominator']) is int and payload['denominator'] == command.denominator,
                    'Original check denominator changed')
                require(type(payload['counts']) is dict and set(payload['counts']) == set(Outcome), 'Complete outcome accounting required')
                for amount in payload['counts'].values():integer(amount)
                integer(payload['quarantined'])
                require(sum(payload['counts'].values()) == command.denominator
                    and payload['quarantined'] <= command.denominator, 'Incomplete validation coverage')
                counts, quarantined = payload['counts'], payload['quarantined']
                outcome = Outcome.PASS if stop['cli_exit'] == 0 and counts['PASS'] == command.denominator and quarantined == 0 else Outcome.FAIL
            except ADPError:pass
        return self._result(command, revision, outcome, reference, counts=counts, quarantined=quarantined), stop

    def stop_facts(self, directory, root, revision, bound):
        stops = []
        for index in range(len(self.commands)):
            intent = self._intent(directory, root, revision, bound, index, allow_unbound=True)
            stop = validation_capture(directory, index, intent)
            if stop is not None:stops.append(stop)
        return stops

    def observe(self, root, revision, required, *, directory, bound):
        """Read factual prefix after interruption; never launch a check."""
        self._inventory(required)
        results, stops = [], []
        for index, command in enumerate(self.commands):
            try:
                result, stop = self._observed(directory, root, revision, bound, index)
            except (ADPError, OSError) as exc:
                reference = getattr(exc, 'reference', 'validation:original-unit-unavailable')
                error = UnconfirmedValidation(reference, str(directory))
                error.results = tuple([*results, self._result(command, revision, Outcome.UNKNOWN, reference),
                    *[self._result(c, revision, Outcome.NOTRUN, 'validation:unconfirmed-prior-stop') for c in self.commands[index+1:]]])
                raise error from exc
            results.append(result)
            if stop is not None:stops.append(stop)
        return tuple(results), stops

    def run(self, root, revision, required, *, seconds, directory=None, bound=None, retained=(), on_result=None):
        self._inventory(required)
        if directory is None:
            temporary = tempfile.TemporaryDirectory(prefix='adp-validation-supervisor-')
            directory = Path(temporary.name) / 'attempt'
            from .runtime_limits import clock_domain
            bound = dict(kind='LOCAL', domain=clock_domain(), started_ms=int(time.monotonic()*1000),
                limit_ms=max(1, int(seconds*1000)), limit_source='ATTEMPT')
            self.prepare(directory, root, revision, bound)
            try:
                return self.run(root, revision, required, seconds=seconds, directory=directory, bound=bound,
                    retained=retained, on_result=on_result)
            except BaseException:
                temporary._finalizer.detach()
                raise
            finally:
                if temporary._finalizer.alive:temporary.cleanup()
        require(tuple(r.name for r in retained) == tuple(c.name for c in self.commands[:len(retained)])
            and all(r.outcome == Outcome.PASS and r.revision == revision for r in retained),
            'Only an authentic applicable completed validation prefix may be reused')
        results = list(retained)
        deadline = min(time.monotonic()+seconds, (bound['started_ms']+bound['limit_ms'])/1000)
        for index, command in enumerate(self.commands[len(retained):], len(retained)):
            if time.monotonic() >= deadline:
                results.extend(self._result(c, revision, Outcome.NOTRUN, 'validation:budget-exhausted') for c in self.commands[index:])
                break
            intent_path = directory / ('check-%03d.json' % index)
            intent = self._intent(directory, root, revision, bound, index)
            require(intent['phase'] == 'PREPARED' and intent['pid'] is None, 'Original validation unit already consumed; reconcile its facts')
            from .runtime_limits import attempt_remaining
            attempt_remaining(bound)
            subject = digest({k:v for k,v in intent.items() if k not in ('phase','pid')})
            end = min(deadline, time.monotonic()+command.seconds)
            argv = (sys.executable, '-I', '-B', str(Path(__file__).with_name('execution_supervisor.py')),
                '--receipt', str(directory / ('stop-%03d.json' % index)), '--request-digest', subject,
                '--seconds', str(command.seconds), '--monotonic-deadline', str(end),
                '--launch-nonce', intent['nonce'], '--output', str(directory / ('output-%03d.bin' % index)),
                '--output-bytes', '65536', '--output-samples', '1000', '--workspace', str(root), '--admitted', '[]',
                '--', *self.sandbox_prefix, *command.argv)
            environment = {n:os.environ[n] for n in ('PATH','LANG','LC_ALL','TMPDIR','HOME','TZ') if n in os.environ}
            intent['phase'] = 'SUBMITTED';atomic(intent_path, encode(intent))
            process, timed_out, cleaned = None, False, False
            try:
                from .execution_supervisor import launch_mask
                with launch_mask():
                    process = subprocess.Popen(argv, cwd=root, stdin=subprocess.DEVNULL, env=environment,
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
                intent['pid'] = process.pid;atomic(intent_path, encode(intent))
                try:process.wait(timeout=max(.001, end-time.monotonic())+6)
                except BaseException as interrupted:
                    timed_out = isinstance(interrupted, subprocess.TimeoutExpired)
                    cleaned = True
                    try:os.kill(process.pid, signal.SIGTERM)
                    except ProcessLookupError:pass
                    try:process.wait(timeout=8)
                    except subprocess.TimeoutExpired:pass
                    # Always authenticate the original whole-tree stop, even
                    # after a second wait timeout or eventual direct-child exit.
                    validation_stopped(directory / ('stop-%03d.json' % index), subject, process.pid)
                    if not timed_out:raise
                result, stop = self._observed(directory, root, revision, bound, index)
                if timed_out:result = self._result(command, revision, Outcome.TIMEOUT, result.evidence)
            except OSError as exc:
                if process is not None:
                    error = UnconfirmedValidation('validation:' + subject, str(directory))
                    error.results = tuple([*results, self._result(command, revision, Outcome.UNKNOWN, error.reference),
                        *[self._result(c, revision, Outcome.NOTRUN, 'validation:unconfirmed-prior-stop') for c in self.commands[index+1:]]])
                    raise error from exc
                intent.update(phase='NOT_LAUNCHED', pid=None);atomic(intent_path, encode(intent))
                result = self._result(command, revision, Outcome.ERROR, 'validation:' + subject)
            except (ADPError, subprocess.TimeoutExpired) as exc:
                result = self._result(command, revision, Outcome.TIMEOUT if timed_out else Outcome.UNKNOWN,
                    getattr(exc, 'reference', 'validation:original-stop-unconfirmed'))
                error = UnconfirmedValidation(result.evidence, str(directory))
                error.results = tuple([*results, result, *[self._result(c, revision, Outcome.NOTRUN,
                    'validation:unconfirmed-prior-stop') for c in self.commands[index+1:]]])
                raise error from exc
            finally:
                # No Popen context manager or unbounded implicit reap.
                if process is not None and not cleaned and process.poll() is None:
                    try:os.kill(process.pid, signal.SIGTERM)
                    except ProcessLookupError:pass
                    try:process.wait(timeout=8)
                    except subprocess.TimeoutExpired:pass
            require(value(root, 'rev-parse', 'HEAD') == revision, 'Validation changed source HEAD')
            results.append(result)
            if on_result is not None:on_result(tuple(results))
            if result.outcome in (Outcome.FAIL, Outcome.TIMEOUT, Outcome.ERROR, Outcome.UNKNOWN):
                reference = 'validation:failed-prior-unit' if result.outcome == Outcome.FAIL else 'validation:interrupted-prior-unit'
                results.extend(self._result(c, revision, Outcome.NOTRUN, reference) for c in self.commands[index+1:])
                break
        return tuple(results)
