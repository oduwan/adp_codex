"""Existing synchronous-port grammars on the existing supervised HTTP exchange.

No new HTTP stack, credential source, retry loop or durable GET journal.
"""
from __future__ import annotations

import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from adp.discovery_github import PATH, ENROLLMENT_PATH
from adp.execution_github import FORGE_PATH
from adp.network_http_child import MAX_INPUT_BYTES, MAX_OUTPUT_BYTES, validate_request
from adp.personal_network_child import exchange_http
from adp.project_validation_github import validate_get


def exchange(value):
    value = dict(value)
    profile = value.pop('profile')
    def validate(method, path, body, seconds):
        if profile == 'validation':
            validate_get(path, seconds)
            allowed = method == 'GET' and body is None
        elif profile == 'forge':
            allowed = method in ('GET', 'POST') and type(path) is str and FORGE_PATH.fullmatch(path)
        else:
            allowed = (profile in ('discovery', 'personal') and method == 'GET' and body is None
                and type(path) is str and (PATH.fullmatch(path) or ENROLLMENT_PATH.fullmatch(path)
                    or profile == 'personal' and path == '/user'))
        if not allowed:
            raise ValueError('Unsupported native HTTP route')
        if profile == 'forge' and body is not None:
            from adp.schema import encode
            return encode(body)
        # Reuse the original shared input/time bound without broadening its
        # Git-data route authority. Actual route authority is checked above.
        validate_request('GET', '/repos/owned/selected/git/commits/' + '1' * 40, None, seconds)
        raw = json.dumps(body, separators=(',', ':')).encode()
        if len(raw) > MAX_INPUT_BYTES - 8192:
            raise ValueError('Oversized native HTTP body')
        return raw
    return exchange_http(value, validate)


def main():
    try:
        raw = sys.stdin.buffer.read(MAX_INPUT_BYTES + 1)
        if len(raw) > MAX_INPUT_BYTES:
            raise ValueError('Oversized private input')
        result = exchange(json.loads(raw))
        output = json.dumps(result, separators=(',', ':')).encode()
        if len(output) > MAX_OUTPUT_BYTES:
            raise ValueError('Oversized private output')
        sys.stdout.buffer.write(output)
        return 0
    except Exception:
        return 78


if __name__ == '__main__':
    raise SystemExit(main())
