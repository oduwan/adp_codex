"""Explicitly authorized PR/product-comment port, separate from M4 GETs."""
from __future__ import annotations

import json
import re
from urllib.parse import quote

from .discovery_github import Response
from .discovery_schema import NAME, digest, json_value
from .execution_types import ExternalObservation
from .policy_types import Operation
from .schema import encode, require
from .runtime_limits import http_request, read_operation, settings_for


FORGE_PATH = re.compile(r"/repos/[A-Za-z0-9][A-Za-z0-9_.-]*/[A-Za-z0-9][A-Za-z0-9_.-]*(?:/(?:pulls|issues)(?:/[1-9][0-9]*(?:/comments)?)?)?(?:\?[A-Za-z0-9_=&-]+)?")

class GitHubMutationTransport:
    def __init__(self, token, *, runtime_settings=None):
        require(type(token) is str and 0 < len(token) <= 4096 and all(32 < ord(c) < 127 for c in token), "Explicit forge authentication is required")
        self._token = token
        self.runtime_settings = settings_for(settings=runtime_settings)

    def bind_control(self,directory):
        from .network_http import bind_native_control
        bind_native_control(self,directory)

    @http_request
    def request(self, method, path, payload=None, *, seconds=None):
        require(method in ("GET", "POST") and FORGE_PATH.fullmatch(path), "Unsupported forge request")
        if payload is not None:encode(payload)  # Original port's finite canonical JSON grammar.
        from .network_http import bounded_http
        status, raw, headers = bounded_http("forge", self._token, method, path, payload, seconds, control=getattr(self,"control",None))
        return Response(status, json_value(raw, 1048576) if status in (200, 201) else None, headers)


class GitHubForgeBackend:
    """Observe before submission and after uncertain responses. Never retry blind.

    GitHub comments have no atomic create-if-absent key. After any possible
    submission, an empty search is UNKNOWN, even if pagination completed. Only
    the actual exact marker/body/HEAD can reconcile a lost response as PRESENT.
    """
    def __init__(self, repository, repository_id, transport, authority, *, head_ref=None, actor_id=None):
        require(type(repository) is str and NAME.fullmatch(repository), "Explicit GitHub repository required")
        self.repository, self.repository_id = repository, str(repository_id)
        self.transport, self.authority = transport, authority
        if head_ref is not None:
            from .policy_schema import ref
            ref(head_ref)
            require(head_ref.startswith("refs/heads/"), "Exact PR head branch required")
        self.head_ref = head_ref
        require(actor_id is None or type(actor_id) is int and actor_id > 0, 'Invalid native actor identity')
        self.actor_id = actor_id
        self._native_created = {}

    def _actor_matches(self, key, item):
        actor = (item.get('user') or {}).get('id') if type(item.get('user')) is dict else None
        expected = self.actor_id or self._native_created.get(key, {}).get('actor')
        native = self._native_created.get(key)
        return (type(actor) is int and actor > 0 and type(expected) is int and expected > 0 and actor == expected
            and (native is None or item.get('id') == native['id'] and item.get('html_url') == native['url']
                and digest(item.get('body')) == native['body_digest']))

    @staticmethod
    def marker(key):
        require(re.fullmatch(r"[0-9a-f]{64}", key), "Invalid stable publication identity")
        return "<!-- adp-product:v1:" + key + " -->"

    def _identity(self):
        observed = self.transport.request("GET", "/repos/" + self.repository)
        if observed.status != 200:
            observed.raise_cause()
        return (observed.status == 200 and type(observed.body) is dict
            and str(observed.body.get("id")) == self.repository_id
            and observed.body.get("full_name", "").lower() == self.repository.lower())

    def _route(self, operation, payload):
        if operation == Operation.PR:
            return "/repos/" + self.repository + "/pulls"
        require(operation == Operation.REPORT, "Only PR and product-report mutations are supported")
        match = re.fullmatch(r"https://github\.com/([^/]+/[^/]+)/issues/([1-9][0-9]*)", payload.get("target", ""))
        require(match and match[1].lower() == self.repository.lower(), "Product report target is outside the admitted repository")
        return "/repos/" + self.repository + "/issues/" + match[2] + "/comments"

    @read_operation("forge.inventory")
    def inventory(self, operation, payload):
        """One shared bounded native inventory for observation and preflight."""
        if not self._identity():
            return None
        route = self._route(operation, payload)
        suffix = "state=all&" if operation == Operation.PR else ""
        if operation == Operation.PR and self.head_ref is not None:
            suffix += "head=" + quote(self.repository.split("/")[0] + ":" + self.head_ref.removeprefix("refs/heads/"), safe="") + "&"
        rows, identities = [], set()
        for page in range(1, 21):
            response = self.transport.request("GET", f"{route}?{suffix}per_page=100&page={page}")
            if response.status != 200 or type(response.body) is not list:
                response.raise_cause()
                return None
            rows.extend(response.body)
            if len(rows) > 256:
                return None
            if any(type(item) is not dict or item.get("body") is not None and type(item.get("body")) is not str for item in response.body):
                return None
            if operation == Operation.PR and self.head_ref is not None:
                for item in response.body:
                    head = item.get("head")
                    if (type(head) is not dict or head.get("ref") != self.head_ref.removeprefix("refs/heads/")
                            or type(head.get("repo")) is not dict
                            or str(head["repo"].get("id")) != self.repository_id
                            or type(head["repo"].get("full_name")) is not str
                            or head["repo"].get("full_name", "").lower() != self.repository.lower()
                            or type(item.get("id")) is not int or item["id"] <= 0
                            or item["id"] in identities):
                        return None
                    identities.add(item["id"])
            if len(response.body) < 100:
                return tuple(rows)
        return None

    @read_operation("forge.observe")
    def observe(self, key, operation, payload, *, attempted=False, on_observation=None):
        native = self._native_created.get(key) if operation == Operation.REPORT and getattr(self, '_direct_report_readback', False) else None
        if native is not None and type(native.get('id')) is int and native['id'] > 0:
            reply = self.transport.request('GET', '/repos/' + self.repository + '/issues/comments/' + str(native['id']))
            if reply.status != 200 or type(reply.body) is not dict:
                reply.raise_cause()
                return ExternalObservation("UNKNOWN")
            rows = [reply.body]
        else:
            rows = self.inventory(operation, payload)
        if rows is None:
            return ExternalObservation("UNKNOWN")
        route = self._route(operation, payload)
        marker = self.marker(key)
        expected_body = payload["body"] + "\n\n" + marker
        matches = [item for item in rows if marker in (item.get("body") or "")]
        if len(matches) > 1:
            return ExternalObservation("UNKNOWN")
        if not matches:
            return ExternalObservation("UNKNOWN" if attempted else "ABSENT")
        item = matches[0]
        if item.get("body") != expected_body or not self._actor_matches(key, item):
            return ExternalObservation("UNKNOWN")
        revision = payload["revision"]
        if operation == Operation.PR:
            number = item.get("number")
            if type(number) is not int or number < 1:
                return ExternalObservation("UNKNOWN")
            detail = self.transport.request("GET", route + "/" + str(number))
            if detail.status != 200 or type(detail.body) is not dict:
                detail.raise_cause()
                return ExternalObservation("UNKNOWN")
            head, base = detail.body.get("head") or {}, detail.body.get("base") or {}
            if type(head) is not dict or type(base) is not dict or any(type(ref.get("repo")) is not dict for ref in (head, base)):
                return ExternalObservation("UNKNOWN")
            revision = head.get("sha")
            if (revision != payload["revision"] or detail.body.get("title") != payload["title"]
                    or detail.body.get('id') != item.get('id') or not self._actor_matches(key, detail.body)
                    or detail.body.get("body") != expected_body or detail.body.get("draft") is not payload["draft"]
                    or base.get("ref") != payload["base_ref"].removeprefix("refs/heads/")
                    or head.get("ref") != payload["head_ref"].removeprefix("refs/heads/")
                    or any(str(ref.get("repo", {}).get("id")) != self.repository_id
                           or ref.get("repo", {}).get("full_name", "").lower() != self.repository.lower() for ref in (head, base))):
                return ExternalObservation("UNKNOWN")
        reference = item.get("html_url")
        if type(reference) is not str or not reference.startswith("https://github.com/" + self.repository + "/"):
            return ExternalObservation("UNKNOWN")
        result = ExternalObservation("PRESENT", reference, revision, digest(payload["body"]))
        if on_observation is not None:
            on_observation(result, detail.body if operation == Operation.PR else item)
        return result

    @read_operation("forge.submit")
    def submit(self, key, operation, payload, *, authorization=None, plan_digest=None, before_mutation=None,
               response_handoff=None, on_observation=None, on_refusal=None):
        subject = digest({"id": key, "plan": plan_digest, "payload": payload})
        require(authorization is not None and self.authority is not None
                and self.authority.verify(authorization, purpose="execution/effect", subject=subject) is True,
                "Git credentials grant no mutation authority")
        require(self._identity(), "Repository identity/permissions changed")
        route = self._route(operation, payload)
        body = payload["body"] + "\n\n" + self.marker(key)
        if operation == Operation.PR:
            request = {"head": payload["head_ref"].removeprefix("refs/heads/"),
                "base": payload["base_ref"].removeprefix("refs/heads/"), "title": payload["title"], "draft": payload["draft"], "body": body}
        else:
            request = {"body": body}
        if before_mutation is not None:
            before_mutation()
        from .runtime_limits import reached
        reached("effect.dispatch_requested")
        response = (self.transport.request("POST", route, request) if response_handoff is None else
                    self.transport.request("POST", route, request, receipt=response_handoff))
        if response.status in (200, 201) and type(response.body) is dict:
            native = response.body
            self._native_created[key] = dict(id=native.get('id'), url=native.get('html_url'),
                actor=(native.get('user') or {}).get('id') if type(native.get('user')) is dict else None,body_digest=digest(native.get('body')))
        elif on_refusal is not None and response.causal is not None:
            on_refusal(response.causal)
        if response_handoff is None and response.status in (200, 201):
            reached("effect.acknowledged")
        # A response alone is not sufficient: observe actual source/body/HEAD.
        return self.observe(key, operation, payload, attempted=True,
            **({"on_observation": on_observation} if on_observation is not None else {}))
