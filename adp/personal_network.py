"""Separate gh-auth transport under an explicitly warranted personal envelope.

Unlike signed App mode, repository confinement during object uploads depends on
the operator's finite administrative-quiescence guarantee. No App scope or
independent issuer proof is fabricated. The original signed transport is intact.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
from pathlib import Path
import pwd
import re
import shutil
import time
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

from .discovery_github import ENROLLMENT_PATH, PATH, Response as ReadResponse
from .errors import ADPError
from .network_git import GitHubTarget, NetworkUncertain, REF_QUERY, REFS_QUERY, UPDATE_REFS_MUTATION
from .network_http import NetworkTransportError, RequestNotLaunched, Response, _supported, supervised_output
from .execution_ports import UnconfirmedValidation
from .personal_network_child import context, head_inventory, validate_personal
from .schema import decode, fields, require
from .github_rules import checked, retained_error
from .runtime_limits import (AuthorizationPredicate, BudgetRefusal, causal_details, current_request, reached, request_allowance,
    request_remaining, settings_for, http_request, authorization_require, observation_stage, observe_etag)
from .personal_storage import PersonalBlocked
from .personal_rules import PERSONAL_REF_QUERY


def validate_forge_page(path, response, headers):
    """Existing Product page predicate, shared by historical publication reads."""
    try:
        page = int(parse_qs(path.partition("?")[2])["page"][0])
        rows = json.loads(response.body)
        require(type(rows) is list and len(rows) <= 100 and page <= 20, "Incomplete forge page")
        expected = parse_qs(path.partition("?")[2], strict_parsing=True)
        relations = set()
        targets = {}
        link = dict(headers).get("link")
        for entry in (() if link is None else link.split(",")):
            require(bool(entry.strip()), "Empty pagination entry")
            match = re.fullmatch(r'\s*<([^>]+)>;\s*rel="(next|prev|first|last)"\s*', entry)
            require(match is not None and match[2] not in relations, "Malformed or duplicate pagination control")
            relations.add(match[2])
            url = urlsplit(match[1])
            query = parse_qs(url.query, keep_blank_values=True, strict_parsing=True)
            number = query.get("page", [])
            require(len(number) == 1 and re.fullmatch(r"[1-9][0-9]*", number[0]) is not None, "Ambiguous page")
            target = int(number[0])
            targets[match[2]] = target
            require(1 <= target <= 20 and url.scheme == "https" and url.netloc == "api.github.com"
                    and url.path == path.partition("?")[0] and not url.fragment
                    and query == {**expected, "page": [str(target)]}, "Unsafe or unsupported pagination URL")
            require((match[2] != "next" or target == page + 1 and len(rows) == 100)
                    and (match[2] != "prev" or target == page - 1)
                    and (match[2] != "first" or target == 1)
                    and (match[2] != "last" or target >= page and (target == page or len(rows) == 100)),
                    "Nonsequential or contradictory forge pagination")
        require("next" not in targets or "last" not in targets or targets["next"] <= targets["last"],
                "Next page contradicts final page")
    except (ADPError, ValueError, TypeError, KeyError):
        raise NetworkTransportError("UNKNOWN: incomplete or ambiguous forge pagination") from None


class PersonalGitHubTransport:
    validator = staticmethod(validate_personal)
    http_child = "personal_network_child.py"
    def __init__(self, target: GitHubTarget | str, *, protected_roots=(), authorize_write=None, runtime_settings=None):
        from .discovery_schema import NAME
        require(type(target) is GitHubTarget or type(target) is str and NAME.fullmatch(target),
                "Pin the exact personal target or select one metadata-only repository")
        self.target, self.protected_roots = target, tuple(Path(p).resolve() for p in protected_roots)
        self.runtime_settings = settings_for(settings=runtime_settings)
        self.authorize_write = authorize_write
        self._binding = None
        self._context = None
        self._token = None
        self._version = None
        self.last_response = None

    def bind_repository(self, node_id, database_id):
        # This pins the chosen recipient, NOT a server-side token scope.
        require(type(self.target) is GitHubTarget, "Observe and pin the actual repository before binding")
        expected = (self.target.node_id, self.target.database_id)
        require(type(database_id) is int and (node_id, database_id) == expected
                and self._binding in (None, expected), "Personal HTTP recipient changed")
        self._binding = expected

    @http_request
    def get(self, path, *, seconds=None):
        """One supervised metadata read before an explicit backup recipient is pinned."""
        require(type(self.target) is str and path == "/repos/" + self.target,
                "Only the selected repository metadata is available before pinning")
        return self.request("GET", path, None, seconds=seconds)

    def _actor(self):
        require(os.getuid() != 0 and os.getuid() == os.geteuid() and os.getgid() == os.getegid(),
                "Use the normal nonprivileged gh operator account")
        path = shutil.which("gh")
        require(path is not None, "Supported gh auth token command is required")
        binary = Path(path).resolve()
        config = Path(os.environ.get("GH_CONFIG_DIR") or
            str(Path(os.environ.get("XDG_CONFIG_HOME") or str(Path(pwd.getpwuid(os.getuid()).pw_dir) / ".config")) / "gh")).absolute()
        require(all(not binary.is_relative_to(root) and not config.resolve().is_relative_to(root) for root in self.protected_roots),
                "Keep gh credentials and executable outside all product and coordination roots")
        return context(str(binary), str(config))

    def _credential(self, seconds):
        deadline = time.monotonic() + seconds
        observation_stage("credential.requested")
        actor = self._actor()
        require(self._context in (None, actor), "Selected gh account/configuration/executable changed")
        if self._token is None:
            payload = json.dumps({"kind": "credential", "context": actor}, separators=(",", ":")).encode()
            environment = {name: os.environ[name] for name in ("LANG", "LC_ALL", "DBUS_SESSION_BUS_ADDRESS", "XDG_RUNTIME_DIR") if name in os.environ}
            remaining = request_remaining(deadline, no_transport=True)
            row = current_request()
            try:
                output = supervised_output(payload, remaining, child="personal_network_child.py", environment=environment, role="credential")
            except (BudgetRefusal, NetworkTransportError) as error:
                if (error.reason in ("REQUEST_DEADLINE_EXHAUSTED", "OPERATION_TIME_EXHAUSTED")
                        and row is not None and current_request() is row and error.request_ordinal == row["ordinal"]
                        and row["events"] and row["events"][-1]["stage"] == "credential.stop_confirmed"):
                    # This live call ended before entering HTTP supervision.
                    row["http_client"] = "NOT_STARTED"
                raise
            reply = decode(output, 16384)
            fields(reply, "context token version")
            token = reply["token"]
            require(reply["context"] == actor and type(token) is str and 0 < len(token) <= 4096
                    and all(33 <= ord(c) < 127 for c in token) and type(reply["version"]) is str
                    and re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", reply["version"]), "Actual private gh credential identity differs")
            self._context, self._token = actor, token
            self._version = reply["version"]
            reached("credential.response_validated")
        else:
            observation_stage("credential.reused")
        return self._token

    @property
    def credential_binding(self):
        if self._token is None or self._actor() != self._context:
            raise NetworkTransportError("Observe the actual gh account first", reason="CREDENTIAL_UNAVAILABLE")
        # Private only; never part of public output or portable state.
        return hashlib.sha256(json.dumps(self._context, sort_keys=True).encode() + b"\0" + self._token.encode()).hexdigest()

    @property
    def credential_provenance(self):
        require(self._token is not None and self._actor() == self._context, "Observe the actual gh credential first")
        return {"provider": "gh", "version": self._version, "host": "github.com", "account_context": "NORMAL_LOCAL_UID",
                "executable_sha256": self._context["executable"]["sha256"]}

    def request(self, method, path, body, *, seconds):
        self.last_response = None
        started = time.monotonic()
        reason = "REQUEST_INVALID"
        try:
            request_allowance(seconds)
            deadline = started + min(seconds, self.runtime_settings.limits.request_timeout_seconds)
            self.validator(method, path, body, seconds)
            reason = "RECIPIENT_UNVERIFIED"
            metadata_only = type(self.target) is str
            name = self.target if metadata_only else self.target.owner + "/" + self.target.name
            if metadata_only:
                require(self._binding is None and method == "GET" and path == "/repos/" + name and body is None,
                        "Only exact selected metadata may be read before actual identity pinning")
            else:
                require(self._binding == (self.target.node_id, self.target.database_id), "Bind the personal recipient first")
                require(path == "/user" or path == "/graphql" or path.partition("?")[0] == self.target.api
                        or path.startswith(self.target.api + "/"), "Personal route targets another repository")
            if path == "/graphql":
                require(body["query"] in (REF_QUERY, PERSONAL_REF_QUERY, REFS_QUERY, UPDATE_REFS_MUTATION), "Unsupported personal GraphQL query")
                identity = body["variables"]["input"]["repositoryId"] if body["query"] == UPDATE_REFS_MUTATION else body["variables"].get("id")
                require(identity == self.target.node_id, "Personal GraphQL recipient differs")
            mutation = method == "PUT" or method == "POST" and (path != "/graphql" or body["query"] == UPDATE_REFS_MUTATION)
            if mutation:
                reason = "AUTHORIZATION_UNVERIFIED"
                require(callable(self.authorize_write), "Separate current publication/quiescence approval is required")
                try:
                    authorized = self.authorize_write()
                    authorization_require(authorized is True, "Separate current publication/quiescence approval is required", "CALLBACK_DENIED")
                except AuthorizationPredicate as predicate:
                    # The callback completed a known predicate before either
                    # credential or HTTP launch. An arbitrary exception is not
                    # this proof, and a nested unknown cannot be hidden here.
                    try:
                        nonlaunch = RequestNotLaunched(predicate)
                    except ADPError:
                        raise NetworkUncertain("Current authorization has unresolved request provenance", cause=predicate) from None
                    raise nonlaunch from None
                except (BudgetRefusal, PersonalBlocked, NetworkUncertain, UnconfirmedValidation):
                    raise
                except (ADPError, OSError) as error:
                    # A nested operation can have unknown containment even
                    # though this HTTP command has not launched.
                    raise NetworkUncertain("Current authorization did not complete", reason=reason, cause=error) from None
                reached("http.authorization_checked")
            reason = "TRANSPORT_UNSUPPORTED"
            authorization_require(_supported() is True,"Bounded Linux credential/HTTP supervision unavailable",'REQUEST_BOUNDARY',phase='HTTP_LAUNCH')
            remaining = request_remaining(deadline, no_transport=True)
            reason = "CREDENTIAL_UNAVAILABLE"
            token = self._credential(remaining)
            remaining = request_remaining(deadline, no_transport=True)
            payload = json.dumps({"kind": "http", "method": method, "path": path, "body": body,
                "seconds": remaining, "token": token}, separators=(",", ":"), allow_nan=False).encode()
            if mutation:
                from .runtime_limits import authorize_http_launch
                authorize_http_launch()
            raw_reply = supervised_output(payload, remaining, child=self.http_child)
            reached("http.supervision_returned")
            reason = "RESPONSE_UNVERIFIED"
            reply = decode(raw_reply, 2097152)
            fields(reply, "status body_base64 headers")
            require(type(reply["status"]) is int and 100 <= reply["status"] <= 599 and not 300 <= reply["status"] <= 399
                    and type(reply["body_base64"]) is str and type(reply["headers"]) is list and len(reply["headers"]) <= 128,
                    "Malformed private HTTP response")
            headers = reply["headers"]
            require(all(type(h) is list and len(h) == 2 and all(type(x) is str for x in h) for h in headers)
                    and sum(len(k) + len(v) for k, v in headers) <= 65536, "Malformed private response headers")
            raw = base64.b64decode(reply["body_base64"], validate=True)
            require(len(raw) <= 1048576 and self._actor() == self._context, "Response or gh execution context changed")
            headers = tuple((k.lower(), v) for k, v in headers)
            observation_stage("response.decoded")
            native = ReadResponse(reply["status"], None, headers)
            ordinary_read = method == "GET" and (path == "/user" or bool(PATH.fullmatch(path)
                or ENROLLMENT_PATH.fullmatch(path)) and "/rules/branches/" not in path)
            validated = checked(SimpleNamespace(get=lambda _: native), name,
                path, retain_final_response=ordinary_read, observe_transport=False)
            reason = "GITHUB_CONTROL_UNVERIFIED"
            require(validated.status == reply["status"], "Unknown native control headers or exhausted rate budget")
            require(not (method == "GET" and reply["status"] == 200 and "/rules/branches/" in path
                    and "?" not in path and any(k == "link" for k, _ in headers)), "Ambiguous nonpaginated rules response")
            if method == "GET" and reply["status"] == 200 and head_inventory(path):
                validate_forge_page(path, Response(reply["status"], raw), validated.headers)
            # Rejected responses cannot be resurfaced through the read adapter.
            self.last_response = (reply["status"], raw, headers)
            observe_etag(headers)
            reached("http.response_validated")
            return Response(reply["status"], raw)
        except UnconfirmedValidation:
            raise  # The shared M7 service must retain its durable stop hazard.
        except AuthorizationPredicate as predicate:
            if predicate.boundary is not None:
                try:nonlaunch=RequestNotLaunched(predicate)
                except ADPError:raise NetworkUncertain('Original preflight has unresolved nested provenance',cause=predicate) from None
                raise nonlaunch from None
            raise NetworkTransportError('Current native HTTP preflight refused',reason=reason) from None
        except (BudgetRefusal, PersonalBlocked):
            raise
        except (NetworkTransportError, NetworkUncertain):
            raise
        except (ADPError, ValueError, TypeError, KeyError, OSError):
            raise NetworkTransportError("UNKNOWN_PERSONAL_HTTP: verify normal-user gh login, exact approval and supported bounded transport", reason=reason) from None


class PersonalDiscoveryRead:
    """Preserve actual native status/headers through the accepted M4 parser."""
    def __init__(self, service):
        self.service = service
        self.runtime_settings = service.runtime_settings

    def get(self, path, *, seconds=None):
        self.service.transport.last_response = None
        cause = None
        try:
            body = self.service.request("GET", path, missing=True, seconds=seconds)
        except BudgetRefusal:
            raise
        except (ADPError, OSError) as error:
            body = None
            details = causal_details(error)
            cause = tuple(details.items()) if details else None
        observed = self.service.transport.last_response
        if observed is None or self.service.unconfirmed_contexts():
            return ReadResponse(0, None, causal=cause)
        status, raw, headers = observed
        return ReadResponse(status, body if status == 200 else retained_error(status, raw, headers, path), headers, cause)
