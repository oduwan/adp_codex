"""Offline version-dependent native PR responses through the actual HTTPS children."""
import base64
from copy import deepcopy
import json
from unittest.mock import patch

from adp.forge_http_child import validate_request
from adp.network_http import Response
from adp.network_http_child import exchange
from adp.personal_network_child import exchange_http
from adp.personal_product_child import validate_product


class VersionedConnection:
    def __init__(self, response, headers=(), *, force_version=None):
        self.response, self.headers = response, headers
        self.force_version = force_version
        self.requests = []
        self.closed = False

    def request(self, method, path, *, body=None, headers):
        self.requests.append((method, path, deepcopy(headers)))
        value = json.loads(self.response.body)
        if (self.force_version or headers['X-GitHub-Api-Version']) == '2026-03-10':
            for row in value if isinstance(value, list) else (value,):
                if isinstance(row, dict):
                    row.pop('merge_commit_sha', None)
        self.raw = json.dumps(value).encode()

    def getresponse(self):
        return self

    @property
    def status(self):
        return self.response.status

    def getheaders(self):
        return self.headers

    def read(self, maximum):
        return self.raw[:maximum]

    def close(self):
        self.closed = True


def child_response(response, method, path, body, seconds, *, personal, headers=(), force_version=None):
    connection = VersionedConnection(response, headers, force_version=force_version)
    payload = dict(method=method, path=path, body=body, seconds=seconds, token='synthetic-api-contract')
    with patch('http.client.HTTPSConnection', return_value=connection):
        wire = (exchange_http(dict(kind='http', **payload), validate_product) if personal
                else exchange(payload, validate_request))
    assert connection.closed and len(connection.requests) == 1
    return Response(wire['status'], base64.b64decode(wire['body_base64'])), wire.get('headers', list(headers)), connection.requests[0]
