"""Bounded GET-only GitHub REST discovery, with explicit incomplete coverage."""
from __future__ import annotations

import copy
import os
import re
import time
from contextlib import nullcontext
from dataclasses import dataclass, field, replace
from typing import Protocol
from urllib.parse import parse_qs, urlsplit

from .config import Config
from .errors import ADPError
from .git import value
from .schema import integer, require, string
from .runtime_limits import BudgetRefusal, adapter_read, causal_details, http_request, observation_check, read_operation, settings_for
from .discovery_schema import (MAX_ITEMS, NAME, digest, json_value, key, text,
    validate_snapshot, pull_operands_complete)
from .discovery_types import (Coverage, Identity, Issue, PullRequest, Relation,
    Repository, Snapshot, Target, Text)

API = "https://api.github.com"
SKIPPED_DISCUSSION = "Non-governing discussion is outside this decision"
MAX_RESPONSE = 1024 * 1024
HEADER_NAME = re.compile(r"[!#$%&'*+.^_`|~0-9A-Za-z-]+\Z")
# Never combine or select among competing discovery controls, HTTP framing,
# representation metadata or redirect destinations, even if values agree.
SINGLETON_HEADERS = frozenset({
    "link", "retry-after", "x-ratelimit-remaining", "x-ratelimit-reset",
    "content-length", "transfer-encoding", "content-type", "content-encoding", "location",
})
PATH = re.compile(r"/repos/[A-Za-z0-9][A-Za-z0-9_.-]{0,99}/[A-Za-z0-9][A-Za-z0-9_.-]{0,99}(?:/(?:issues|pulls)(?:/[1-9][0-9]*(?:/(?:comments|timeline|sub_issues|dependencies/blocked_by))?)?)?(?:\?[A-Za-z0-9_=&-]+)?\Z")
ENROLLMENT_PATH = re.compile(
    r"/repos/[A-Za-z0-9][A-Za-z0-9_.-]{0,99}/[A-Za-z0-9][A-Za-z0-9_.-]{0,99}"
    r"/(?:rules/)?branches/(?:[A-Za-z0-9_.~-]|%[0-9A-F]{2}){1,768}\Z")


@dataclass(frozen=True)
class Response:
    status: int
    body: object
    headers: tuple[tuple[str, str], ...] = ()
    causal: tuple | None = field(default=None, compare=False, repr=False)

    def __post_init__(self):
        cause = causal_details(self.causal)
        object.__setattr__(self, "causal", tuple(cause.items()) if cause is not None else None)

    def raise_cause(self):
        """Only a rejecting consumer calls this; handling a response is valid."""
        if self.causal is not None:
            error = ADPError("Required external observation is unavailable")
            details = dict(self.causal)
            error.causal, error.reason = self.causal, details["reason"]
            error.request_ordinal, error.last_reached_stage = details["request_ordinal"], details["last_reached_stage"]
            error.http_status = details["http_status"]
            error.required_observation = True  # This consumer already rejected this response.
            raise error


class ReadOnlyTransport(Protocol):
    def get(self, path: str) -> Response: ...


class GitHubHTTPTransport:
    """Only fixed-origin HTTPS GETs, supervised through complete response and stop."""
    def __init__(self, token: str, *, runtime_settings=None):
        require(type(token) is str and 0 < len(token) <= 4096
                and all(32 < ord(c) < 127 for c in token), "A bounded authentication token is required")
        self._token = token
        self.runtime_settings = settings_for(settings=runtime_settings)

    def bind_control(self,directory):
        from .network_http import bind_native_control
        bind_native_control(self,directory)

    @http_request
    def get(self, path: str, *, seconds=None) -> Response:
        require(type(path) is str and (PATH.fullmatch(path) or ENROLLMENT_PATH.fullmatch(path)),
                "Unsupported read-only GitHub path")
        from .network_http import bounded_http
        status, raw, headers = bounded_http("discovery", self._token, "GET", path, None, seconds, control=getattr(self,"control",None))
        return Response(status, json_value(raw, MAX_RESPONSE) if status == 200 else None, headers)


class FixtureTransport:
    """Explicit API responses for offline callers. Missing entries are UNKNOWN."""
    def __init__(self, responses: dict[str, Response | tuple[Response, ...]]):
        self.responses = copy.deepcopy(responses)
        self.calls: list[str] = []
        self._positions: dict[str, int] = {}

    def get(self, path: str) -> Response:
        require(PATH.fullmatch(path) or ENROLLMENT_PATH.fullmatch(path), "Unsupported fixture GET path")
        self.calls.append(path)
        item = self.responses.get(path, Response(404, None))
        if type(item) is tuple:
            position = self._positions.get(path, 0)
            self._positions[path] = position + 1
            item = item[min(position, len(item) - 1)]
        return copy.deepcopy(item)


def _id(item: dict) -> str:
    raw = item.get("node_id", item.get("id"))
    require(type(raw) in (str, int) and type(raw) is not bool, "Missing opaque GitHub object identity")
    result = str(raw)
    string(result)
    return result


def _repo_id(item: dict) -> str:
    raw = item.get("id")
    require(type(raw) in (str, int) and type(raw) is not bool, "Missing stable repository identity")
    string(str(raw))
    return str(raw)


def _author(item: dict) -> str:
    # Numeric/node user identity avoids interpreting mutable login text as role.
    user = item.get("user")
    return "github-user:" + _id(user) if type(user) is dict else "UNKNOWN"


def _issue_revision(item: dict) -> str:
    # List/detail representations have different incidental API fields.
    # Bind the semantic issue revision, not those representation differences.
    return digest({"id": _id(item), "url": item.get("url"), "number": item.get("number"),
        "title": item.get("title"), "body": item.get("body") or "", "state": item.get("state"),
        "state_reason": item.get("state_reason"),
        "author": _author(item)})


def _expected_issue_revision(repository, issue):
    """The native revision of a hydrated Issue, whose stored revision binds its work contract."""
    return digest({"id": issue.identity.issue_id, "url": API + "/repos/" + repository + "/issues/" + str(issue.number),
        "number": issue.number, "title": issue.title, "body": issue.body, "state": issue.state,
        "state_reason": issue.state_reason, "author": issue.authors[0]})


def _observed_issue_revision(path, item, expected_issue_id):
    """Only attach a semantic revision to an available, bound Issue response."""
    try:
        target = _target(item)
        author = _author(item)
        if (item["url"].lower() != (API + path).lower() or "pull_request" in item
                or expected_issue_id is not None and expected_issue_id != target.issue_id
                or item.get("state") not in ("open", "closed") or author == "UNKNOWN"):
            return None
        text(item["title"], 1024)
        text("" if item["body"] is None else item["body"])
        reason = item.get("state_reason")
        if reason is not None:
            string(reason, 128)
        string(author, 128)
        string(item.get("updated_at"), 64)
        return _issue_revision(item)
    except (ADPError, KeyError, TypeError, ValueError):
        return None


def decision_route(reference):
    """Native Issue or comment route for one governing reference."""
    match = re.fullmatch(r'https://github\.com/([\w.-]+/[\w.-]+)/issues/([1-9][0-9]*)(?:#issuecomment-([0-9]+))?', reference)
    name, issue_number, comment_number = match.groups()
    require(NAME.fullmatch(name), "Unsupported authoritative native repository route")
    route = f"/repos/{name}/issues/{issue_number}"
    return name, issue_number, comment_number, route


def minimum_decision_texts(issue, decisions, *, terminal=None):
    """Price only bindings that survive a different native representation."""
    from .discovery_schema import local_comment_number
    groups = {}
    for ref, author, body in decisions:
        sources, numbers = groups.setdefault((author, body), ([], []))
        number = local_comment_number(issue, ref)
        if number is None or ref == terminal:
            sources.append(ref)
        else:
            numbers.append(number)
    for (author, body), (sources, numbers) in groups.items():
        # A Text has one source and one ID. Each exact URL can also
        # match one local number by ID. Any further numbers need more
        # Texts, even if a single Text matches both an ID and a #N suffix.
        for ref in sources:
            yield Text(numbers.pop() if numbers else "?", body, author, "?", ref)
        while numbers:
            identifier = numbers.pop()
            suffix = "#" + numbers.pop() if numbers else "?"
            yield Text(identifier, body, author, "?", suffix)


def with_native_url(aliases):
    """The last native binding survives, even if it is an additional Text."""
    if any(c.source.startswith("https://") for c in aliases):
        return aliases
    target = next((c for c in aliases if c.source == "?"), aliases[0])
    source = "https://github.com/?/?/issues/?"
    if target.source != "?":
        # Every ID is paired. A URL serving two numbers must carry a
        # comment number, or another URL-bearing Text must be present.
        source += "#issuecomment-" + target.source[1:]
    return tuple(replace(c, source=source) if c is target else c for c in aliases)


def native_decisions(issue, decisions):
    """Native reads forced by the resolved contract, in discovery order.

    An exact source is installed by _issue and its body was traversed.
    An ID alias can bind different discussion text after replacement.
    """
    from .discovery_schema import decision_closure, governing_references, local_comment_number
    values = {ref: body for ref, _, body in decisions}
    local = {ref for ref in values if local_comment_number(issue, ref) is not None}
    if not local:
        return tuple(values), False, None, False
    direct = governing_references(issue.body)
    required = decision_closure(direct, lambda ref: "" if ref in local else values[ref])
    terminal = required[-1] if len(direct) == len(required) else None
    # Without a further native read the last direct source survives,
    # so every link in its resolved body must already have been read.
    further = bool(terminal and set(governing_references(values[terminal])).difference(required))
    return required, True, terminal, further


def _document_identity(item):
    target = _target(item)
    return {"id": target.issue_id, "url": item["url"].lower(), "number": target.number}


def _document_contract(item):
    identity = _document_identity(item)
    require(type(item.get("title")) is str and "body" in item
            and (item["body"] is None or type(item["body"]) is str) and _author(item) != "UNKNOWN",
            "Required native document operands unavailable")
    return {**identity, "body": item["title"] + "\n\n" + (item["body"] or ""), "author": _author(item)}


def _comment_identity(path, identifier, item):
    match = re.fullmatch(r"/repos/([\w.-]+/[\w.-]+)/issues/([1-9][0-9]*)/comments", path)
    require(match and re.fullmatch(r"[1-9][0-9]*", identifier)
            and type(item) is dict and type(item.get("id")) in (str, int)
            and str(item["id"]) == identifier,
            "Required native comment operands unavailable")
    base = "/repos/" + match[1] + "/issues/" + match[2]
    reference = "https://github.com/" + match[1] + "/issues/" + match[2] + "#issuecomment-" + identifier
    for field, expected in (("html_url", reference), ("issue_url", API + base),
            ("url", API + "/repos/" + match[1] + "/issues/comments/" + identifier)):
        require(field not in item or type(item[field]) is str and item[field].lower() == expected.lower(),
                "Required native comment identity/route differs")
    return {"id": _id(item), "comment_id": identifier, "url": reference.lower()}


def _comment_contract(path, identifier, item):
    identity = _comment_identity(path, identifier, item)
    require(type(item.get("body")) is str and _author(item) != "UNKNOWN",
            "Required native comment operands unavailable")
    return {**identity, "body": item["body"], "author": _author(item)}


def _pull_contract(item):
    target = _target(item)
    merged = item.get("merged")
    if type(merged) is not bool:
        # GitHub list records expose merged_at; merged itself belongs to detail.
        merged = False if item.get("state") == "open" else (
            item["merged_at"] is not None if "merged_at" in item else None)
    value = {"id": target.issue_id, "url": item["url"].lower(), "number": target.number,
        "state": item.get("state"), "merged": merged}
    if value["state"] != "closed" or merged is not False:
        for field in ("head", "base"):
            part = item.get(field) or {}
            value[field] = {"sha": part.get("sha"), "ref": part.get("ref"),
                "repository": _repo_id(part["repo"]) if part.get("repo") else None}
        value["draft"] = item.get("draft")
        if merged:
            value.update(merge_sha=item.get("merge_commit_sha"), merged_at=item.get("merged_at"))
    return value


def native_field(row, name):
    """Only supported native selector/governing fields, with known absence."""
    try:
        value = row[name]
        if name == "milestone":
            if value is None:
                return True, None
            require(type(value) is dict and type(value.get("number")) is int and value["number"] > 0, "Unknown milestone")
            return True, value["number"]
        require(type(value) is list, "Unknown native list field")
        if name == "labels":
            values = tuple(sorted(v["name"] if type(v) is dict else v for v in value))
            require(all(type(v) is str for v in values), "Unknown native labels")
        else:
            require(name == "assignees", "Unsupported native selection field")
            values = tuple(sorted(_id(v) for v in value))
        return True, values
    except (ADPError, KeyError, TypeError, AttributeError):
        return False, None


def _target(item: dict) -> Target:
    require(type(item) is dict, "Malformed linked issue")
    match = re.fullmatch(r"https://api.github.com/repos/([^/]+/[^/]+)/(?:issues|pulls)/([1-9][0-9]*)", item.get("url", ""))
    require(match and NAME.fullmatch(match[1]), "Unverified linked repository/source URL")
    require(type(item.get("number")) is int and item["number"] == int(match[2]), "Linked issue number/URL mismatch")
    return Target(match[1], int(match[2]), _id(item))


def inferred(body: str, repository: str, source: str) -> tuple[Relation, ...]:
    """Conservative references only; text is never interpreted as authority."""
    result = []
    pattern = r"https://github\.com/([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)/issues/([1-9][0-9]*)|(?<![\w/])(?:([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+))?#([1-9][0-9]*)"
    for match in re.finditer(pattern, body):
        name, number = (match[1], match[2]) if match[1] else (match[3] or repository, match[4])
        clause = max(body.rfind("\n", 0, match.start()), body.rfind(";", 0, match.start())) + 1
        prefix = body[clause:match.start()].lower()
        kind = "DUPLICATE_OF" if "duplicate of" in prefix else "SUPERSEDED_BY" if "superseded by" in prefix else (
            "BLOCKED_BY" if any(p in prefix for p in ("depends on", "blocked by", "requires")) else "RELATED")
        result.append(Relation(kind, Target(name, int(number)), "INFERRED", source + ":" + str(match.start())))
        require(len(result) <= 256, "Too many textual references")
    return tuple(result)


def body_relations(body, repository, base, references):
    """A declared Issue document suppresses an incidental RELATED link."""
    documents = {tuple(re.fullmatch(r'https://github\.com/([\w.-]+/[\w.-]+)/issues/([1-9][0-9]*)', ref).groups())
        for ref in references if '#issuecomment-' not in ref}
    return tuple(edge for edge in inferred(body, repository, API + base + ":body")
        if edge.kind != "RELATED" or (edge.target.repository, str(edge.target.number)) not in documents)


class GitHubDiscoveryAdapter:
    def __init__(self, repository: str, transport: ReadOnlyTransport, *, expected_id: str | None = None,
                 config: Config | None = None, clock=None, per_page=100, max_pages=20, max_requests=2048, selection=None, task=None, accepted=()):
        require(type(repository) is str and NAME.fullmatch(repository), "Select an explicit GitHub owner/repository")
        require(type(per_page) is int and 1 <= per_page <= 100 and type(max_pages) is int
                and 1 <= max_pages <= 20 and type(max_requests) is int and 1 <= max_requests <= 2048, "Invalid discovery budget")
        if expected_id is not None:
            string(expected_id)
        self.name, self.transport, self.expected_id, self.config = repository, transport, expected_id, config
        self.selection, self.task, self.accepted = selection, task, frozenset(accepted)
        self.clock = clock or (lambda: int(time.time()))
        self.per_page, self.max_pages, self.max_requests = per_page, max_pages, max_requests

    def _get(self, path, *, observe_transport=True, issue_check=None):
        if self._halt or self._requests >= self.max_requests:
            return Response(-1, None)
        self._requests += 1
        try:
            scope = observation_check(issue_check[0]) if issue_check is not None else nullcontext()
            with scope, adapter_read(self.name, path, enabled=observe_transport) as observed:
                if observed is not None and issue_check is not None:
                    observed["issue_revision"] = None
                response = self.transport.get(path)
                if observed is not None:
                    observed["returned"] = True
                require(type(response) is Response and type(response.status) is int
                        and type(response.headers) is tuple, "Malformed GitHub transport response")
                require(len(response.headers) <= 128, "Too many HTTP headers")
                headers, controls = [], {}
                for name, value in response.headers:
                    string(name, 128)
                    require(HEADER_NAME.fullmatch(name), "Malformed HTTP header name")
                    name = name.lower()
                    require(isinstance(value, str), "Malformed HTTP header value")
                    # Empty benign metadata is valid; shared portable strings and
                    # control values retain their existing nonempty validation.
                    if value or name in SINGLETON_HEADERS:
                        string(value, 4096)
                    if name in SINGLETON_HEADERS:
                        require(name not in controls, "Duplicate HTTP control header")
                        controls[name] = value
                    # Preserve benign repetitions without coalescing their values.
                    # Only unique controls can affect discovery decisions below.
                    headers.append((name, value))
                # Bound even injected responses; credentials and error bodies are
                # never included in the observation or diagnostics.
                if response.status == 200:
                    from .schema import encode
                    encode(response.body, MAX_RESPONSE)
                if response.status in (401, 403, 429) or controls.get("x-ratelimit-remaining") == "0":
                    self._halt = True
                if observed is not None:
                    etags = [value for name, value in headers if name == "etag"]
                    if len(etags) == 1:
                        observed["etag"] = etags[0]
                    if issue_check is not None and response.status == 200:
                        observed["issue_revision"] = _observed_issue_revision(path, response.body, issue_check[1])
                    observed["validated"] = True
                return Response(response.status, response.body, tuple(headers), response.causal)
        except BudgetRefusal:
            raise
        except (ADPError, OSError, ValueError, TypeError) as error:
            from .execution_ports import UnconfirmedValidation
            if isinstance(error,UnconfirmedValidation):raise
            if getattr(error, "required_observation", False) is True:
                raise
            cause = causal_details(error)
            return Response(0, None, causal=tuple(cause.items()) if cause else None)

    @staticmethod
    def _failure(response):
        headers = dict(response.headers)
        if response.status == -1:
            return "NOTRUN", "Request budget exhausted or rate-limit containment active"
        if response.status == 429 or response.status == 403 and (
                headers.get("x-ratelimit-remaining") == "0" or "retry-after" in headers):
            return "RATE_LIMITED", "Rate limit; no automatic retry"
        if response.status in (401, 403):
            return "FORBIDDEN", "Authentication/permission unavailable"
        return "UNKNOWN", "Unavailable, malformed, redirected or unsupported metadata"

    def _semantic(self, path, values):
        # Default/signed-provider receipts retain their original raw contract.
        return values

    def _fingerprint(self, path, values, *, inventory=False):
        semantic = self._semantic(path, values)
        return digest(sorted(semantic, key=digest) if inventory else semantic)

    @staticmethod
    def _membership(rows):
        # Membership and native selection fields; selected Issue observations
        # independently own requirements and lifecycle currentness.
        try:
            return digest(sorted(({"id": _id(r), "number": _target(r).number, "url": r.get("url"),
                "pull_request": "pull_request" in r} for r in rows), key=lambda r: (str(r["id"]), str(r["number"]))))
        except (ADPError, KeyError, TypeError, AttributeError):
            return None  # Unknown membership must not become an empty inventory.

    def _coverage(self, name, path, status, values, pages, detail="", response=None):
        retry = None
        if response is not None:
            raw = dict(response.headers).get("retry-after", "")
            retry = int(raw) if raw.isdigit() and len(raw) < 10 else None
            reset = dict(response.headers).get("x-ratelimit-reset", "")
            if retry is None and reset.isdigit() and len(reset) < 18:
                retry = max(0, int(reset) - self._now)
        self._coverage_items.append(Coverage(name, status, API + path, self._fingerprint(path, values), pages, detail, retry))

    def _check_bound_observation(self, path, values, names, *, complete=True, detail=None):
        """Keep the old witness; later facts can invalidate, never heal it."""
        changed = []
        for c in self._coverage_items:
            if c.name in names and c.status in ("COMPLETE", "UNKNOWN"):
                status = ("CHANGED" if values is not None and c.digest != self._fingerprint(path, values)
                    else "UNKNOWN" if values is None or not complete else c.status)
                if status != c.status:
                    c = replace(c, status=status, detail=detail or
                        "Required native operand changed or became unavailable during this observation")
            changed.append(c)
        self._coverage_items = changed

    def _observe_identity(self, path, values):
        names = {c.name for c in self._coverage_items if ":decision-" in c.name
            and c.name.endswith(":identity") and c.source.lower() == (API + path).lower()}
        self._check_bound_observation(path, values, names)
        failed = {c.name.removesuffix(":identity") + ":contract": c.status
            for c in self._coverage_items if c.name in names and c.status != "COMPLETE"}
        self._coverage_items = [replace(c, status=failed[c.name], detail="Required native source identity changed or became unavailable")
            if c.name in failed and c.status != "CHANGED" else c for c in self._coverage_items]

    def _document_routes(self, row):
        # A conflicting route cannot hide a positively identified native
        # document. Reuse its existing purpose witness; retain no side cache.
        routes = set()
        url = row.get("url", "")
        if type(url) is str and re.fullmatch(re.escape(API) + r"/repos/[\w.-]+/[\w.-]+/issues/[1-9][0-9]*", url):
            routes.add(url.removeprefix(API))
        try:
            identifier = _id(row)
            for c in self._coverage_items:
                if ":decision-issue:" in c.name and c.name.endswith(":identity"):
                    expected = {"id": identifier, "url": c.source.lower(), "number": int(c.source.rsplit("/", 1)[1])}
                    if c.digest == self._fingerprint(c.source.removeprefix(API), expected):
                        routes.add(c.source.removeprefix(API))
        except (ADPError, KeyError, TypeError, ValueError, AttributeError):
            pass
        return routes

    def _observe_comments(self, path, rows, *, complete, identifier=None, pointer=False):
        prefix = (API + path + "#issuecomment-").lower()
        bindings = {}
        for c in self._coverage_items:
            if ":decision-comment:" not in c.name or not c.name.endswith(":contract") or not c.source.lower().startswith(prefix):
                continue
            number = c.source[len(prefix):]
            if identifier is not None and number != identifier:
                continue
            bindings.setdefault(number, set()).add(c.name)
        for number, names in bindings.items():
            def identifies(row):
                if type(row) is not dict:
                    return False
                if str(row.get("id")) == number:
                    return True
                expected_url = "https://github.com/" + path.split("/repos/", 1)[1].removesuffix("/comments") + "#issuecomment-" + number
                if row.get("html_url") == expected_url or row.get("url") == API + path.partition("/issues/")[0] + "/issues/comments/" + number:
                    return True
                try:
                    value = {"id": _id(row), "comment_id": number, "url": expected_url.lower()}
                    return any(c.name.removesuffix(":identity") + ":contract" in names
                        and c.name.endswith(":identity") and c.digest == self._fingerprint(path, value)
                        for c in self._coverage_items)
                except (ADPError, KeyError, TypeError, ValueError, AttributeError):
                    return False
            matches = [r for r in rows if identifies(r)]
            bound_path = path + "#issuecomment-" + number
            for row in matches:
                try:
                    identity = _comment_identity(path, number, row)
                except (ADPError, KeyError, TypeError, ValueError, AttributeError):
                    identity = None
                self._observe_identity(bound_path, identity)
                if pointer and not any(field in row for field in ("body", "user")):
                    continue
                try:
                    values = _comment_contract(path, number, row)
                except (ADPError, KeyError, TypeError, ValueError, AttributeError):
                    values = None
                # A validated matching row is positive source evidence even
                # if unrelated discussion pages failed. The reading caller's
                # own collection coverage still retains that partial status.
                self._check_bound_observation(bound_path, values, names, complete=len(matches) == 1)
            if not matches or len(matches) != 1:
                try:
                    identities = [_comment_identity(path, str(r["id"]), r) for r in rows]
                    valid_inventory = len({v["comment_id"] for v in identities}) == len({v["id"] for v in identities}) == len(identities)
                except (ADPError, KeyError, TypeError, ValueError, AttributeError):
                    valid_inventory = False
                absent = complete and not matches and not pointer and valid_inventory
                self._check_bound_observation(bound_path, {"absent": True} if absent else None, names, complete=complete,
                    detail="Required comment ABSENT from complete native inventory" if absent else
                        "Required comment unavailable in partial, failed or conflicting native observation")

    def _observe_payload(self, path, rows, *, complete):
        """Only already-supported native payload shapes, without extra reads."""
        if re.fullmatch(r"/repos/[\w.-]+/[\w.-]+/issues/[1-9][0-9]*/comments", path):
            self._observe_comments(path, rows, complete=complete)
        inventory = re.fullmatch(r"/repos/([\w.-]+/[\w.-]+)/issues", path)
        for row in rows:
            if type(row) is not dict:
                continue
            # Native relation lists and cross-reference events may supply full
            # Issue documents. Target-only projections do not assert content.
            values = [row]
            if row.get("event") == "cross-referenced" and type(row.get("source")) is dict:
                values.append(row["source"].get("issue"))
            for value in values:
                if type(value) is not dict:
                    continue
                for route in self._document_routes(value):
                    self._observe_document(route, value, pointer=not inventory)
                # Timeline's native commented payload is a comment observation;
                # arbitrary event text is never interpreted as an operand.
                if row.get("event") == "commented":
                    # Identify first, then validate every supplied route. A
                    # contradictory/missing URL must not hide a known native ID.
                    repos, identifiers = set(), {str(row.get("id"))}
                    native = re.match(r"/repos/([\w.-]+/[\w.-]+)/issues/[1-9][0-9]*/timeline$", path)
                    if native:
                        repos.add(native[1].lower())
                    for field in ("url", "issue_url", "html_url"):
                        supplied = row.get(field)
                        match = re.fullmatch(re.escape(API) + r"/repos/([\w.-]+/[\w.-]+)/issues/comments/([0-9]+)", supplied) if type(supplied) is str else None
                        if match:
                            repos.add(match[1].lower()); identifiers.add(match[2])
                        web = re.fullmatch(r"https://github.com/([\w.-]+/[\w.-]+)/issues/[1-9][0-9]*#issuecomment-([0-9]+)", supplied) if type(supplied) is str else None
                        if web:
                            repos.add(web[1].lower()); identifiers.add(web[2])
                    bindings = set()
                    for c in self._coverage_items:
                        match = re.fullmatch(re.escape(API) + r"(/repos/([\w.-]+/[\w.-]+)/issues/[1-9][0-9]*/comments)#issuecomment-([0-9]+)", c.source)
                        if ":decision-comment:" in c.name and match and match[2].lower() in repos and match[3] in identifiers:
                            bindings.add((match[1], match[3]))
                    for route, number in bindings:
                        self._observe_comments(route, [row], complete=complete, identifier=number, pointer=True)

    def _observe_inventory(self, initial, rows, *, complete):
        # Only known inventory members support an absence comparison. An
        # explicit governing document outside that work inventory remains an
        # independently read operand, not an invented missing task.
        def targets(values):
            result = set()
            for row in values:
                target = _target(row)
                require(target.repository.lower() == self.name.lower(), "Foreign inventory source")
                result.add(row["url"].lower())
            return result
        try:
            before, after = targets(initial), targets(rows)
            complete = complete and self._membership(rows) is not None
        except (ADPError, KeyError, TypeError, ValueError, AttributeError):
            before = {r.get("url", "").lower() for r in initial if type(r) is dict and type(r.get("url")) is str}
            after = {r.get("url", "").lower() for r in rows if type(r) is dict and type(r.get("url")) is str}
            complete = False
        for c in tuple(self._coverage_items):
            if ":decision-issue:" in c.name and c.name.endswith(":contract") and c.source.lower() in before - after:
                self._check_bound_observation(c.source.removeprefix(API), {"absent": True} if complete else None, {c.name},
                    detail="Required document ABSENT from complete native inventory" if complete else
                        "Required document unavailable in incomplete native inventory")

    def _observe_document(self, path, row, *, pointer=False):
        try:
            identity = _document_identity(row)
        except (ADPError, KeyError, TypeError, ValueError, AttributeError):
            identity = None
        self._observe_identity(path, identity)
        if pointer and not any(field in row for field in ("title", "body", "user")):
            return
        names = {c.name for c in self._coverage_items if ":decision-issue:" in c.name
            and c.name.endswith(":contract") and c.source.lower() == (API + path).lower()}
        if names:
            try:
                require(row is not None and row.get("url", "").lower() == (API + path).lower(),
                    "Required document identity unavailable")
                values = _document_contract(row)
            except (ADPError, KeyError, TypeError, ValueError, AttributeError):
                values = None
            self._check_bound_observation(path, values, names)

    def _one(self, path, name, *, required_cause=False, require_body=False, issue_check=None):
        response = self._get(path, issue_check=issue_check) if issue_check is not None else self._get(path)
        row = response.body if response.status == 200 and type(response.body) is dict else None
        for route in {path} | (self._document_routes(row) if row is not None else set()):
            self._observe_document(route, row)
        if response.status != 200 or type(response.body) is not dict:
            if required_cause:
                response.raise_cause()
            status, detail = self._failure(response)
            self._coverage(name, path, status, None, 0, detail, response)
            if require_body:
                error = ADPError("Required native Issue data is unavailable")
                error.required_observation = True
                raise error
            return None
        self._coverage(name, path, "COMPLETE", response.body, 1)
        return response.body

    def _pages(self, path, name, query="", *, page_causes=None):
        obtained = []
        items = self._read_pages(path, name, query, _obtained=obtained, page_causes=page_causes)
        complete = self._coverage_items[-1].status == "COMPLETE"
        # Observe each obtained payload once, including rows refused by the
        # returned inventory's existing bounds. Discarding is not a new read.
        self._observe_payload(path, obtained, complete=complete)
        return items

    def _read_pages(self, path, name, query="", *, _obtained, page_causes):
        items, page = [], 1
        seen = set()
        while page <= self.max_pages:
            route = f"{path}?{query + '&' if query else ''}per_page={self.per_page}&page={page}"
            response = self._get(route)
            if response.status != 200 or type(response.body) is not list:
                status, detail = self._failure(response)
                self._coverage(name, path, status if not items else "PARTIAL", items, page - 1, detail, response)
                if page_causes is not None and response.causal is not None:
                    page_causes[self._coverage_items[-1]] = response.causal
                return items
            batch = response.body
            _obtained.extend(batch)
            if len(batch) > self.per_page:
                self._coverage(name, path, "PARTIAL", items, page - 1, "Page exceeds requested inventory bound")
                return items
            duplicate = any(self._fingerprint(path, item) in seen for item in batch)
            seen.update(self._fingerprint(path, item) for item in batch)
            items.extend(batch)
            if len(items) > MAX_ITEMS or duplicate:
                items = items[:MAX_ITEMS]
                self._coverage(name, path, "PARTIAL", items, page, "Duplicate/overlapping pages or inventory bound exceeded")
                return items
            link = dict(response.headers).get("link", "")
            has_next = False
            if link:
                for entry in link.split(","):
                    match = re.fullmatch(r'\s*<([^>]+)>;\s*rel="([a-z]+)"\s*', entry)
                    if match is None:
                        self._coverage(name, path, "PARTIAL", items, page, "Malformed pagination link")
                        return items
                    if match[2] == "next":
                        try:
                            parsed = urlsplit(match[1])
                        except ValueError:
                            self._coverage(name, path, "PARTIAL", items, page, "Malformed pagination URL")
                            return items
                        expected = parse_qs(route.split("?", 1)[1])
                        expected["page"] = [str(page + 1)]
                        if parsed.scheme != "https" or parsed.netloc != "api.github.com" or parsed.path != path or parsed.fragment or parse_qs(parsed.query) != expected:
                            self._coverage(name, path, "PARTIAL", items, page, "Unsafe or nonsequential pagination link")
                            return items
                        has_next = True
            if not has_next and len(batch) < self.per_page:
                self._coverage(name, path, "COMPLETE", items, page)
                return items
            page += 1
        self._coverage(name, path, "PARTIAL", items, page - 1, "Pagination budget exhausted")
        return items

    def _local(self):
        if self.config is None:
            return None, None, None
        cfg = Config.discover(self.config.root, remote=self.config.remote, repository_id=self.config.identity)
        endpoint = value(cfg.root, "remote", "get-url", cfg.remote)
        match = re.fullmatch(r"(?:https://github\.com/|ssh://git@github\.com/|git@github\.com:)([^/]+/[^/]+?)(?:\.git)?", endpoint)
        require(match and match[1].lower() == self.name.lower(), "Selected Git remote does not identify the requested GitHub repository")
        return cfg.identity, value(cfg.root, "symbolic-ref", "--quiet", "HEAD"), value(cfg.root, "rev-parse", "HEAD")

    def _issue(self, row, repo, *, context=True, required_cause=False, page_causes=None, required_read=None):
        """One native Issue, using the same complete paging and stability checks."""
        initial = row
        prefix = "/repos/" + self.name
        target = _target(row)
        require(target.repository.lower() == repo.name.lower(), "Foreign issue inventory")
        number, iid = target.number, Identity(repo.id, target.issue_id)
        base = prefix + "/issues/" + str(number)
        label = "issue:" + key(iid)
        comments, relations, notices = (), [], []
        body = row.get("body") or ""
        if context:
            from .discovery_schema import governing_references
            scoped = self.selection is not None or self.task is not None
            own_comments = any(r.startswith(repo.url + "/issues/" + str(number) + "#issuecomment-") for r in governing_references(body))
            comments_loaded = not scoped or own_comments

            def read_scope():
                skipped_comments = None if comments_loaded else label + ":comments"
                return required_read(skipped_comments) if required_read is not None else nullcontext()

            def read(fetch, path, name, **options):
                with read_scope():
                    return fetch(path, name, **options)

            if comments_loaded:
                comments_raw = read(self._pages, base + "/comments", label + ":comments", page_causes=page_causes)
            else:
                comments_raw = []
                self._coverage(label + ":comments", base + "/comments", "NOTRUN", None, 0, SKIPPED_DISCUSSION)
            comments = tuple(sorted((Text(_id(c), c.get("body") or "", _author(c), c["updated_at"],
                c.get("html_url") or f"{API}{base}/comments#{_id(c)}") for c in comments_raw), key=lambda c: c.id))
            body = row.get("body") or ""
            text(body)
            from .discovery_schema import governing_references
            pending, seen = list(governing_references(body)), set()
            while pending:
                reference = pending.pop(0)
                if reference in seen:
                    continue
                seen.add(reference)
                require(len(seen) <= 16, "Required governing reference closure exceeds bounds")
                name, issue_number, comment_number, route = decision_route(reference)
                if comment_number is not None:
                    same_issue = name.lower() == repo.name.lower() and int(issue_number) == number
                    if same_issue and not comments_loaded:
                        self._coverage_items = [c for c in self._coverage_items if c.name != label + ":comments"]
                    # Previously loaded comments belong to their original read.
                    with nullcontext() if same_issue and comments_loaded else read_scope():
                        if same_issue and not comments_loaded:
                            comments_raw = self._pages(base + "/comments", label + ":comments", page_causes=page_causes)
                            comments_loaded = True
                        native = comments_raw if same_issue else self._pages(route + "/comments",
                            label + ":decision:" + comment_number, page_causes=page_causes)
                        matches = [c for c in native if type(c) is dict and str(c.get("id")) == comment_number]
                        coverage = next(c for c in reversed(self._coverage_items)
                            if c.source.lower() == (API + route + "/comments").lower())
                        if len(matches) != 1:
                            error = ADPError("Required referenced native comment identity is unavailable")
                            if page_causes is not None:
                                error.causal = page_causes.get(coverage)
                            error.required_observation = required_cause and (not matches or coverage.status != "COMPLETE")
                            raise error
                    raw = matches[0]
                    contract = _comment_contract(route + "/comments", comment_number, raw)
                    source_path = route + "/comments#issuecomment-" + comment_number
                    complete = coverage.status == "COMPLETE"
                    self._coverage(label + ":decision-comment:" + digest(reference) + ":contract", source_path,
                        "COMPLETE" if complete else "UNKNOWN", contract, 1,
                        "" if complete else "Required comment read is incomplete")
                    self._coverage(label + ":decision-comment:" + digest(reference) + ":identity", source_path,
                        "COMPLETE" if complete else "UNKNOWN", _comment_identity(route + "/comments", comment_number, raw), 1)
                    found = Text(contract["id"], contract["body"], contract["author"], raw["updated_at"], reference)
                else:
                    raw = read(self._one, route, label + ":decision-issue:" + digest(reference),
                        required_cause=required_cause, require_body=required_cause)
                    target = _target(raw)
                    require(target.repository.lower() == name.lower() and target.number == int(issue_number)
                            and raw["url"].lower() == (API + route).lower(), "Required authoritative Issue identity differs")
                    document = _document_contract(raw)
                    self._coverage(label + ":decision-issue:" + digest(reference) + ":contract", route, "COMPLETE", document, 1)
                    self._coverage(label + ":decision-issue:" + digest(reference) + ":identity", route, "COMPLETE", _document_identity(raw), 1)
                    found = Text(document["id"], document["body"], document["author"], raw["updated_at"], reference)
                comments = tuple(c for c in comments if c.id != found.id and c.source != reference) + (found,)
                pending.extend(governing_references(found.body))
            timeline = read(self._pages, base + "/timeline", label + ":timeline", page_causes=page_causes)
            dependencies = read(self._pages, base + "/dependencies/blocked_by", label + ":blocked_by", page_causes=page_causes)
            children = read(self._pages, base + "/sub_issues", label + ":sub_issues", page_causes=page_causes)
            relations = [Relation("BLOCKED_BY", _target(dep), "NATIVE", API + base + "/dependencies/blocked_by") for dep in dependencies]
            relations.extend(Relation("SUB_ISSUE", _target(child), "NATIVE", API + base + "/sub_issues") for child in children)
            notices = []
            for event_index, event in enumerate(timeline):
                try:
                    require(type(event) is dict and type(event.get("event")) is str and bool(event["event"]), "Malformed timeline event")
                    if event["event"] in {"marked_as_duplicate", "unmarked_as_duplicate"}:
                        notices.append("Native duplicate history requires current canonical disposition assessment: " + digest(event))
                    if event["event"] == "cross-referenced":
                        require(type(event.get("source")) is dict and type(event["source"].get("issue")) is dict, "Malformed native cross-reference")
                        source = event["source"]["issue"]
                        target = _target(source)
                        relations.append(Relation("PULL_REQUEST" if "pull_request" in source else "RELATED", target,
                            "NATIVE", API + base + "/timeline#" + digest(event)))
                except (ADPError, KeyError, TypeError, ValueError):
                    self._coverage(label + ":invalid-timeline:" + str(event_index), base + "/timeline", "PARTIAL", None, 0,
                                   "Malformed timeline event/cross-reference; known issue retained")
            relations.extend(body_relations(body, repo.name, base, seen))
            for comment in comments:
                if comment.source in seen and '#issuecomment-' in comment.source:
                    relations.extend(inferred(comment.body, repo.name, comment.source))
            current = read(self._one, base, label + ":current", required_cause=required_cause,
                issue_check=("ISSUE_STABILITY_CHECK", iid.issue_id))
            if current is None or _issue_revision(current) != _issue_revision(row):
                self._coverage(label + ":stable", base, "CHANGED", None, 0, "Issue changed or became inaccessible during observation")
            else:
                self._coverage(label + ":stable", base, "COMPLETE", current, 1)
                row = current  # Latest metadata; governing callers bind their declared fields.
            for field in ("milestone", "labels", "assignees"):
                before, after = native_field(initial, field), native_field(row, field)
                status = "UNKNOWN" if not before[0] or not after[0] else "COMPLETE" if before == after else "CHANGED"
                self._coverage(label + ":metadata:" + field, base, status, after, 1,
                    "" if status == "COMPLETE" else "Required native field is unavailable or changed: " + field)
        else:
            self._coverage(label + ":context", base, "UNKNOWN", None, 0, "Inventory only; task/dependency context was not requested")
            for field in ("milestone", "labels", "assignees"):
                known, observed = native_field(row, field)
                self._coverage(label + ":metadata:" + field, base, "COMPLETE" if known else "UNKNOWN", observed, 1)
        raw_labels, raw_assignees = row.get("labels"), row.get("assignees")
        labels_known = type(raw_labels) is list and all(type(l) is str or type(l) is dict and type(l.get("name")) is str for l in raw_labels)
        labels = tuple(sorted(l["name"] if type(l) is dict else l for l in raw_labels)) if labels_known else ()
        try:
            require(type(raw_assignees) is list, "Unknown assignees")
            assignees = tuple(sorted(_id(a) for a in raw_assignees))
            assignees_known = True
        except (ADPError, TypeError, KeyError, AttributeError):
            assignees, assignees_known = (), False
        milestone = row.get("milestone")
        milestone_known = "milestone" in row and (milestone is None or type(milestone) is dict and type(milestone.get("number")) is int and milestone["number"] > 0)
        issue = Issue(iid, number, f"{repo.url}/issues/{number}", row["title"], body, row["state"],
            row.get("state_reason"), row["updated_at"], _issue_revision(row),
            labels, assignees,
            (_author(row),), comments,
            tuple(sorted(set(relations), key=lambda r: (r.kind, r.target.repository, r.target.number, r.source))), tuple(sorted(set(notices))),
            milestone["number"] if milestone_known and milestone is not None else None,
            milestone_known, labels_known, assignees_known)
        from .discovery_schema import validate_issue
        from .discovery_schema import contract_digest
        if context:
            issue = replace(issue, revision=contract_digest(issue))
        validate_issue(issue, repo)
        if "UNKNOWN" in issue.authors:
            self._coverage(label + ":authors", base, "UNKNOWN", None, 0, "Canonical source author identity unavailable")
        return issue

    @read_operation("discovery")
    def discover(self) -> Snapshot:
        self._halt, self._requests, self._coverage_items = False, 0, []
        self._now = self.clock()
        integer(self._now)
        local = self._local()
        prefix = "/repos/" + self.name
        metadata = self._one(prefix, "repository")
        require(metadata is not None, "Repository identity cannot be authenticated; discovery refused")
        rid = _repo_id(metadata)
        require(type(metadata.get("full_name")) is str and metadata["full_name"].lower() == self.name.lower()
                and (self.expected_id is None or rid == self.expected_id), "GitHub repository identity mismatch")
        from .execution_ports import UnconfirmedValidation
        repo = Repository(rid, metadata["full_name"], "https://github.com/" + metadata["full_name"], *local)
        issue_rows = self._pages(prefix + "/issues", "issues", "state=all&sort=created&direction=asc")
        pull_rows = self._pages(prefix + "/pulls", "pulls", "state=all&sort=created&direction=asc")
        issues, pulls, attempted_issues, attempted_pulls = {}, {}, set(), set()
        for row in issue_rows:
            if type(row) is dict and "pull_request" in row:
                continue
            try:
                target = _target(row)
                require(target.repository.lower() == repo.name.lower(), "Foreign issue inventory")
                number = target.number
                require(number not in attempted_issues, "Duplicate/conflicting issue inventory identity")
                attempted_issues.add(number)
                scoped = self.selection is not None or self.task is not None
                issue = self._issue(row, repo, context=not scoped)
                require(number not in issues, "Duplicate/conflicting issue inventory identity")
                issues[number] = issue
            except UnconfirmedValidation:
                raise
            except (ADPError, KeyError, TypeError, ValueError, AttributeError):
                self._coverage("invalid-issue:" + str(len(self._coverage_items)), prefix + "/issues", "PARTIAL", None, 0, "Malformed, conflicting or oversized issue observation")
        if self.selection is not None or self.task is not None:
            from .discovery import selected_member
            pending = [n for n, i in issues.items() if (self.task is None and selected_member(self.selection, i) is True
                and i.identity not in self.selection.context) or n == self.task]
            hydrated = set()
            rows = {r["number"]: r for r in issue_rows if type(r) is dict and "pull_request" not in r and type(r.get("number")) is int}
            while pending:
                number = pending.pop()
                if number in hydrated or (number in issues and issues[number].identity in self.accepted):
                    continue
                hydrated.add(number)
                row = rows.get(number)
                if row is None:
                    row = self._one(prefix + "/issues/" + str(number), "required-issue:" + str(number))
                if row is None:
                    continue  # The actual unresolved relation remains a blocker.
                metadata = []
                try:
                    old = issues.get(number)
                    if old is not None:
                        metadata = [c for c in self._coverage_items if c.name.startswith("issue:" + key(old.identity) + ":metadata:")]
                        self._coverage_items = [c for c in self._coverage_items if not c.name.startswith("issue:" + key(old.identity) + ":")]
                    issues[number] = self._issue(row, repo)
                    if self.task is None:
                        pending.extend(r.target.number for r in issues[number].relations if r.kind == "BLOCKED_BY"
                            and r.confidence == "NATIVE" and r.target.repository.lower() == repo.name.lower()
                            and Identity(repo.id, r.target.issue_id) not in self.accepted)
                except UnconfirmedValidation:
                    raise
                except (ADPError, KeyError, TypeError, ValueError, AttributeError):
                    # Failed context does not erase independently known native
                    # inventory selector fields. Closing drift still checks them;
                    # never restore task/source/current/stability coverage here.
                    names = {c.name for c in self._coverage_items}
                    self._coverage_items.extend(replace(c, detail="Native inventory field retained; required task context unavailable")
                        for c in metadata if c.name not in names)
                    self._coverage("required-issue-invalid:" + str(number), prefix, "UNKNOWN", None, 0, "Required task context unavailable")
        linked_pulls = {r.target.number for i in issues.values() if i.identity not in self.accepted for r in i.relations if r.kind == "PULL_REQUEST"
                        and r.target.repository.lower() == repo.name.lower()}
        for row in pull_rows:
            try:
                require(type(row) is dict and type(row.get("number")) is int, "Malformed PR inventory")
                number = row["number"]
                if (self.selection is not None or self.task is not None) and number not in linked_pulls:
                    continue
                integer(number, 1)
                require(number not in attempted_pulls, "Duplicate/conflicting PR inventory identity")
                attempted_pulls.add(number)
                route = prefix + "/pulls/" + str(number)
                current = self._one(route, "pull:" + str(number))
                if current is None:
                    continue
                require(current.get("number") == number and _id(current) == _id(row)
                        and current.get("url") == API + route, "PR identity mismatch")
                contract = _pull_contract(current)
                stable = _pull_contract(row) == contract
                self._coverage("pull-stable:" + str(number), route, "COMPLETE" if stable else "CHANGED", contract, 1,
                    "" if stable else "Required PR identity/refs/disposition changed during observation")
                head, base = current.get("head") or {}, current.get("base") or {}
                historical = current.get("state") == "closed" and current.get("merged") is False
                require((historical and base.get("repo") is None) or base.get("repo") is not None and _repo_id(base["repo"]) == rid,
                    "Foreign or unavailable PR base repository")
                pr = PullRequest(Identity(rid, _id(current)), number, f"{repo.url}/pull/{number}", current["state"],
                    current["updated_at"], self._fingerprint(route, current), head.get("sha"), head.get("ref"),
                    _repo_id(head["repo"]) if head.get("repo") else None, base.get("sha"), base.get("ref"),
                    current.get("merged"), current.get("draft"), current.get("merge_commit_sha"), current.get("merged_at"),
                    _author({"user": current["merged_by"]}) if type(current.get("merged_by")) is dict else None)
                if not pull_operands_complete(pr):
                    self._coverage("pull-incomplete:" + str(number), route, "UNKNOWN", None, 0, "Incomplete PR refs/disposition")
                require(number not in pulls, "Duplicate PR inventory")
                pulls[number] = pr
            except UnconfirmedValidation:
                raise
            except (ADPError, KeyError, TypeError, ValueError, AttributeError):
                self._coverage("invalid-pull:" + str(len(self._coverage_items)), prefix + "/pulls", "PARTIAL", None, 0, "Malformed or conflicting PR observation")
        # Re-observe inventory membership/revisions and identity. REST does not
        # offer a transaction; drift is reported rather than silently mixed.
        refreshed_issues = self._pages(prefix + "/issues", "issues-refresh", "state=all&sort=created&direction=asc")
        refreshed_pulls = self._pages(prefix + "/pulls", "pulls-refresh", "state=all&sort=created&direction=asc")
        self._observe_inventory(issue_rows, refreshed_issues,
            complete=next(c.status == "COMPLETE" for c in reversed(self._coverage_items) if c.name == "issues-refresh"))
        final_rows = {}
        for row in refreshed_issues:
            try:
                if type(row) is dict and "pull_request" not in row:
                    final_rows[_id(row)] = row
            except ADPError:
                continue  # Inventory coverage retains the missing identity.
        for number in pulls:
            route = prefix + "/pulls/" + str(number)
            matches = [row for row in refreshed_pulls if type(row) is dict and row.get("number") == number]
            try:
                contract = _pull_contract(matches[0]) if len(matches) == 1 else None
            except (ADPError, KeyError, TypeError, ValueError, AttributeError):
                contract = None
            self._check_bound_observation(route, contract, {"pull-stable:" + str(number)})
        for number, issue in issues.items():
            final = final_rows.get(issue.identity.issue_id)
            # Required hydrated work must remain stable through the closing
            # inventory. Unhydrated unrelated bodies do not affect a task read.
            if final is not None and _issue_revision(final) != _expected_issue_revision(repo.name, issue):
                self._coverage_items = [replace(c, status="CHANGED", detail="Required task contract changed before closing inventory")
                    if c.name == "issue:" + key(issue.identity) + ":stable" else c for c in self._coverage_items]
            for field in ("milestone", "labels", "assignees"):
                coverage_name = "issue:" + key(issue.identity) + ":metadata:" + field
                latest = native_field(final, field) if final is not None else (False, None)
                self._coverage_items = [replace(c, status="UNKNOWN" if not latest[0] else "CHANGED",
                    detail="Native selector/governing field changed after its task observation")
                    if c.name == coverage_name and (not latest[0] or latest[1] != getattr(issue, field)) else c for c in self._coverage_items]
        for resource, before, after in (("issues", issue_rows, refreshed_issues), ("pulls", pull_rows, refreshed_pulls)):
            membership = (self._membership(before), self._membership(after)) if resource == "issues" else ()
            stable = (membership[0] is not None and membership[0] == membership[1]) if resource == "issues" else (
                self._fingerprint(prefix + "/" + resource, before, inventory=True) == self._fingerprint(prefix + "/" + resource, after, inventory=True))
            self._coverage(resource + "-stable", prefix, "UNKNOWN" if None in membership else "COMPLETE" if stable else "CHANGED", None, int(stable),
                "" if stable else "Native inventory changed during discovery")
        if (self._fingerprint(prefix + "/issues", issue_rows, inventory=True) != self._fingerprint(prefix + "/issues", refreshed_issues, inventory=True)
                or self._fingerprint(prefix + "/pulls", pull_rows, inventory=True) != self._fingerprint(prefix + "/pulls", refreshed_pulls, inventory=True)):
            self._coverage("inventory-stable", prefix, "CHANGED", None, 0, "Inventory changed during discovery")
        else:
            self._coverage("inventory-stable", prefix, "COMPLETE", None, 1)
        latest = self._one(prefix, "repository-refresh")
        if latest is None or _repo_id(latest) != rid or self._local() != local:
            self._coverage("context-stable", prefix, "CHANGED", None, 0, "Repository identity or checkout changed during discovery")
        else:
            self._coverage("context-stable", prefix, "COMPLETE", None, 1)
        result = Snapshot(repo, tuple(issues[n] for n in sorted(issues)), tuple(pulls[n] for n in sorted(pulls)),
                          tuple(sorted(self._coverage_items, key=lambda c: c.name)), self._now)
        validate_snapshot(result)
        return result
