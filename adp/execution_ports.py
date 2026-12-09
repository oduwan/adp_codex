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
from .discovery_schema import digest
from .errors import ADPError, GitError
from .execution_types import ExternalObservation, ValidationResult
from .git import author, git, value
from .guard_types import Outcome, data
from .policy_adapters import working_tree_digest
from .policy_types import Effect, Operation, OutcomeCount
from .schema import decode, encode, fields, integer, require
from .storage import atomic, locked, mkdir_private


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
        rows = self.stopped()  # A cold unknown command cannot overlap any successor command.
        if self.bound['kind'] == 'CLEANUP':
            self._readback_argv(argv, input)
        require(all(not row['nonlaunch'] and row['stop']['status'] == 'EXITED' and row['stop']['cli_exit'] == 0 for row in rows),
            'Original local command failed; settle before a successor')
        for row in rows:self.captured(row)  # Corrupt metrics cannot create quota for another command.
        require(len(rows) < 128, 'Local command evidence limit exhausted')
        remaining = attempt_remaining(self.bound) / 1000
        caps = {name: maximum - sum(row['stop']['capture'][field] for row in rows) for name,field,maximum in
            (('samples', 'samples', self.binding['limits']['samples']), ('payload_bytes', 'bytes', self.binding['limits']['payload_bytes']))}
        if any(amount <= 0 for amount in caps.values()):
            from .runtime_limits import BudgetRefusal
            raise BudgetRefusal('RESOURCE_LIMIT_EXHAUSTED', 'Original local action output allowance exhausted')
        index, nonce = len(rows), secrets.token_hex(16)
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
            '--launch-nonce', nonce, '--', *argv)
        process = None
        try:
            try:
                with launch_mask():
                    process = subprocess.Popen(command, stdin=subprocess.PIPE if input is not None else subprocess.DEVNULL,
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=environment, umask=0o077, start_new_session=True)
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
        require(input is None and argv[0] == 'git' and '-C' in argv, 'Factual Git readback cannot carry input or another executable')
        args = list(argv[argv.index('-C') + 2:])
        for option in ('--git-dir', '--work-tree'):
            if args[:1] == [option]:
                require(len(args) >= 2, 'Original Git readback prefix is incomplete')
                args = args[2:]
        from .policy_schema import sha, ref
        require(bool(args), 'Missing factual Git readback command')
        verb, rest = args[0], args[1:]
        safe = False
        if verb == 'rev-parse' and len(rest) == 1:
            operand = rest[0]
            if operand in ('HEAD', 'HEAD^', '--absolute-git-dir', '--show-toplevel'):safe = True
            else:
                sha(operand.removesuffix('^'));safe = True
        elif verb == 'rev-parse':safe = rest == ['--path-format=absolute', '--git-common-dir']
        elif verb == 'symbolic-ref':safe = rest == ['HEAD']
        elif verb == 'diff':
            safe = rest == ['--no-ext-diff', '--no-textconv', '--binary'] or rest[:4] == ['--no-ext-diff', '--no-textconv', '--name-only', '--']
        elif verb == 'ls-files':
            safe = rest in (['--stage', '-z'], ['--others', '--exclude-standard', '-z']) or rest[:3] == ['--others', '--exclude-standard', '--']
        elif verb == 'ls-tree' and len(rest) == 2 and rest[0] == '-rz':
            sha(rest[1]);safe = True
        elif verb == 'log' and len(rest) == 3 and rest[0] == '-1' and rest[1] in ('--format=%B', '--format=%an%x00%ae%x00%cn%x00%ce'):
            sha(rest[2]);safe = True
        elif verb == 'for-each-ref' and len(rest) == 2 and rest[0] == '--format=%(objectname)':
            ref(rest[1]);safe = True
        require(safe, 'Factual Git cleanup permits only exact local observation commands')


class UnconfirmedValidation(ADPError):
    def __init__(self, reference, artifact_path):
        super().__init__("Validation stop is unconfirmed; remaining inventory NOTRUN")
        self.reference, self.artifact_path = reference, artifact_path
        self.results = ()


@contextmanager
def supervised_validation(argv, seconds):
    temporary = tempfile.TemporaryDirectory(prefix="adp-validation-supervisor-")
    try:
        directory = temporary.name
        path = Path(directory) / "stop.json"
        subject = digest(argv)
        command = (sys.executable, str(Path(__file__).with_name("execution_supervisor.py")),
            "--receipt", str(path), "--request-digest", subject, "--seconds", str(seconds), "--", *argv)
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


def index_digest(root):
    return hashlib.sha256(git(root, "ls-files", "--stage", "-z")).hexdigest()


def tree_index_digest(root, revision, *, git_reader=None):
    git_reader = git_reader or git
    entries = []
    for entry in filter(None, git_reader(root, "ls-tree", "-rz", revision).split(b"\0")):
        metadata, path = entry.split(b"\t", 1)
        mode, kind, sha = metadata.split()
        require(kind in (b"blob", b"commit"), "Unsupported tree entry")
        entries.append((path, mode + b" " + sha + b" 0\t" + path + b"\0"))
    return hashlib.sha256(b"".join(raw for _, raw in sorted(entries))).hexdigest()


class GitExecutionPort:
    """Real local Git effects. Network push requires another strict-CAS port.

    Local push destinations must be explicitly allowlisted bare repositories.
    Immutable object transfer is followed by update-ref's exact old-SHA CAS.
    No force/lease option or unadvertised temporary ref is used.
    """
    def __init__(self, config, *, local_remotes=(), bound_git_directory=None, execution=None, expected_author=None):
        self.config = config
        self.root = config.root
        self.execution = execution
        from .git import validate_author
        self.expected_author = validate_author(*expected_author) if expected_author is not None else None
        self.bound_git_directory = safe_path(bound_git_directory) if bound_git_directory is not None else None
        if self.bound_git_directory is not None:
            initial = self._indirections() if self.execution is not None else None
            require(self._pin_value('rev-parse', '--absolute-git-dir') == str(self.bound_git_directory),
                    "Explicit product Git directory differs from the selected checkout")
            self._bound_common = safe_path(Path(self._pin_value('rev-parse', '--path-format=absolute', '--git-common-dir')))
            self._bound_identities = tuple((p.stat().st_dev, p.stat().st_ino) for p in
                (self.root, self.bound_git_directory, self._bound_common))
            if self.execution is not None:
                require(initial == self._indirections(), 'Product Git indirection changed during bounded pinning')
                self._bound_indirections = initial
        self.local_remotes = tuple(safe_path(Path(p)) for p in local_remotes)

    def _pin_value(self, *args):
        return git(self.root, *args, _execution=self.execution).decode('utf-8', 'strict').strip()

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
                    and (self._indirections() == self._bound_indirections if self.execution is not None else
                        self._pin_value('rev-parse', '--absolute-git-dir') == str(self.bound_git_directory)
                        and self._pin_value('rev-parse', '--path-format=absolute', '--git-common-dir') == str(self._bound_common)),
                    "Pinned product Git administration changed")
        prefix = (("--git-dir", str(self.bound_git_directory), "--work-tree", str(self.root))
                  if self.bound_git_directory is not None else ())
        output = git(self.root, *prefix, *args, _execution=self.execution, **kwargs)
        if self.execution is not None and self.bound_git_directory is not None:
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
        return hashlib.sha256(self._git("ls-files", "--stage", "-z")).hexdigest()

    def _working_tree_digest(self):
        if self.bound_git_directory is None and self.execution is None:
            return working_tree_digest(self.root)
        return working_tree_digest(self.root, git_reader=self._reader)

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

    def run(self, root, revision, required, *, seconds):
        require(self.trusted_disposable or self.sandbox_prefix,
                "UNSUPPORTED_VALIDATION_RUNTIME: explicitly select a qualified sandbox or trusted disposable project")
        require(set(required) == {c.name for c in self.commands}, "Validation matrix must match every required project check")
        results = []
        deadline = time.monotonic() + seconds
        for index, command in enumerate(self.commands):
            require(command.argv and command.denominator > 0 and 0 < command.seconds <= 300, "Invalid explicit validation budget")
            if time.monotonic() >= deadline:
                counts = tuple(OutcomeCount(name, command.denominator if name == Outcome.NOTRUN else 0) for name in Outcome)
                results.append(ValidationResult(command.name, revision, Outcome.NOTRUN, command.denominator, 0,
                    "validation:budget-exhausted", counts, 0))
                continue
            counts, quarantined, passed = (), 0, 0
            try:
                # No forge/ADP credentials or arbitrary parent variables in test code.
                environment = {name: os.environ[name] for name in ("PATH", "LANG", "LC_ALL", "TMPDIR") if name in os.environ}
                with supervised_validation((*self.sandbox_prefix, *command.argv), command.seconds) as (argv, stop_path, subject), subprocess.Popen(argv, cwd=root, stdin=subprocess.DEVNULL, env=environment,
                        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, start_new_session=True) as process:
                    raw = bytearray()
                    end = min(deadline, time.monotonic() + command.seconds)
                    try:
                        with selectors.DefaultSelector() as selector:
                            selector.register(process.stdout, selectors.EVENT_READ)
                            while True:
                                left = end - time.monotonic()
                                if left <= 0 or not selector.select(left):
                                    raise subprocess.TimeoutExpired(command.argv, command.seconds)
                                block = os.read(process.stdout.fileno(), 65536)
                                if not block:
                                    break
                                raw.extend(block)
                                require(len(raw) <= 65536, "Validation receipt exceeds bounds")
                        code = process.wait(timeout=max(0.01, end - time.monotonic()))
                        stop = validation_stopped(stop_path, subject, process.pid)
                        if stop["status"] == "TIMEOUT":
                            raise subprocess.TimeoutExpired(command.argv, command.seconds)
                    except BaseException:
                        import signal
                        try:
                            if process.poll() is None:
                                os.kill(process.pid, signal.SIGTERM)
                        except ProcessLookupError:
                            pass
                        process.wait(timeout=8)
                        validation_stopped(stop_path, subject, process.pid)
                        raise
                payload = decode(bytes(raw))
                fields(payload, "denominator counts quarantined")
                require(type(payload["denominator"]) is int and payload["denominator"] == command.denominator,
                        "Original check denominator changed")
                require(type(payload["counts"]) is dict and set(payload["counts"]) == set(Outcome), "Complete outcome accounting is required")
                for count in payload["counts"].values():
                    integer(count)
                integer(payload["quarantined"])
                require(sum(payload["counts"].values()) == command.denominator
                        and payload["quarantined"] <= command.denominator, "Incomplete validation coverage")
                counts = tuple(OutcomeCount(name, payload["counts"][name]) for name in sorted(payload["counts"]))
                quarantined = payload["quarantined"]
                passed = payload["counts"]["PASS"]
                outcome = Outcome.PASS if code == 0 and passed == command.denominator and quarantined == 0 else Outcome.FAIL
            except UnconfirmedValidation as exc:
                counts = tuple(OutcomeCount(name, command.denominator if name == Outcome.UNKNOWN else 0) for name in Outcome)
                results.append(ValidationResult(command.name, revision, Outcome.UNKNOWN, command.denominator, 0, exc.reference, counts, 0))
                for later in self.commands[index + 1:]:
                    counts = tuple(OutcomeCount(name, later.denominator if name == Outcome.NOTRUN else 0) for name in Outcome)
                    results.append(ValidationResult(later.name, revision, Outcome.NOTRUN, later.denominator, 0,
                        "validation:unconfirmed-prior-stop", counts, 0))
                exc.results = tuple(results)
                raise
            except subprocess.TimeoutExpired:
                outcome = Outcome.TIMEOUT
            except OSError:
                outcome = Outcome.ERROR
            except ADPError:
                outcome = Outcome.UNKNOWN
            if not counts:
                counts = tuple(OutcomeCount(name, command.denominator if name == outcome else 0) for name in Outcome)
            require(value(root, "rev-parse", "HEAD") == revision, "Validation changed source HEAD")
            results.append(ValidationResult(command.name, revision, outcome, command.denominator,
                passed, "validation:" + digest({"argv": command.argv, "revision": revision, "counts": [c.__dict__ for c in counts]}), counts, quarantined))
        return tuple(results)
