"""Bounded source/admin seals supplement the supported worker OS sandbox."""
from __future__ import annotations

import hashlib
import json
import os
import stat
from pathlib import Path

if __package__ in (None, ''):
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    __package__ = 'adp'

from .discovery_schema import digest
from .git import git, value
from .schema import require


def source_seal(root: Path, admitted=()):
    from .runtime_limits import Watchdog, settings_for
    watchdog = Watchdog('LOCAL', settings_for().limits.operation_timeout_seconds)
    result, first = hashlib.sha256(), True
    result.update(b'[')
    for directory, names, files in os.walk(root, followlinks=False):
        watchdog.remaining()
        names[:] = sorted(n for n in names if not (Path(directory) == root and n == '.git')
            and not any((Path(directory)/n).relative_to(root).as_posix() == a
                or (Path(directory)/n).relative_to(root).as_posix().startswith(a + '/') for a in admitted))
        for name in sorted(files + names):
            watchdog.remaining()
            path = Path(directory)/name
            relative = path.relative_to(root).as_posix()
            if relative == '.git' or any(relative == a or relative.startswith(a + '/') for a in admitted):
                continue
            info = path.lstat()
            require(stat.S_ISREG(info.st_mode) or stat.S_ISLNK(info.st_mode) or stat.S_ISDIR(info.st_mode), 'Unsupported worker filesystem entry')
            watchdog.remaining()
            content = hashlib.sha256()
            if stat.S_ISLNK(info.st_mode):content.update(os.readlink(path).encode())
            elif stat.S_ISREG(info.st_mode):
                descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
                with os.fdopen(descriptor, 'rb', buffering=0) as source:
                    require(stat.S_ISREG(os.fstat(source.fileno()).st_mode), 'Worker source entry changed type')
                    while block := source.read(65536):
                        watchdog.remaining();content.update(block)
            if not first:result.update(b',')
            result.update(json.dumps((relative, info.st_mode, content.hexdigest()), ensure_ascii=True,
                allow_nan=False, separators=(',', ':')).encode())
            first = False
    result.update(b']\n')
    return result.hexdigest()  # Byte-identical to the original digest(rows), without a listing/byte quota.


def admin_seal(root: Path, *, allow_detached=False):
    config = git(root, 'config', '--null', '--list')
    require(not any(row.lower().startswith(b'filter.') for row in config.split(b'\0')),
            'UNSUPPORTED_GIT_FILTER: executable clean/smudge filters require a contained Git port')
    head = (git(root, 'rev-parse', '--symbolic-full-name', 'HEAD') if allow_detached
            else git(root, 'symbolic-ref', 'HEAD'))
    if allow_detached and head == b'HEAD\n':
        head = b''  # An explicit detached observation; never a dispatch ref.
    result = hashlib.sha256(config)
    git(root, 'ls-files', '--stage', '-z', _stream=result.update)
    git(root, 'for-each-ref', '--format=%(refname) %(objectname)', _stream=result.update)
    result.update(head)
    return result.hexdigest()


if __name__ == '__main__':
    import json
    import sys
    root = Path(sys.argv[1])
    admitted = json.loads(sys.argv[2]) if len(sys.argv) > 2 else []
    from .policy_schema import product_path
    require(type(admitted) is list and len(admitted) <= 32 and all(type(path) is str for path in admitted)
            and len(set(admitted)) == len(admitted), 'Bounded snapshot paths required')
    for path in admitted:product_path(path)
    # Executed only by the existing subreaper, with its separate finite cleanup
    # watchdog. This prints digests/identity, never product bytes or credentials.
    print(json.dumps({"source": source_seal(root), "administration": admin_seal(root),
        "revision": value(root, 'rev-parse', 'HEAD'), "outside": source_seal(root, tuple(admitted)), "admitted": admitted}))
