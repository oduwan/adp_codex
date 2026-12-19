"""Invocation-local request measurements. Never used for admission or recovery."""
from __future__ import annotations

from collections import Counter
import hmac
import json
import secrets
from urllib.parse import parse_qsl


TARGET_LIMIT = 32
_TOKEN_LENGTH = 32
_CASES = ("identified", "unknown", "overflow")
HTTP_METHODS = frozenset({"GET", "POST", "PUT", "PATCH", "DELETE"})
_PAGINATION = frozenset({"page", "per_page", "cursor", "after", "before"})


class RequestAccounting:
    def __init__(self):
        self._key = None
        self.roots = Counter()
        self.stages = Counter()
        self.unscoped_stages = Counter()
        self.task_charge_samples = Counter()
        self.task_charge_ms = Counter()
        self.targets = {}
        self.unattributed = {name: Counter() for name in _CASES[1:]}

    def _opaque(self, kind, value):
        if self._key is None:
            self._key = secrets.token_bytes(32)
        encoded = json.dumps((kind, value), ensure_ascii=True, separators=(",", ":"), sort_keys=True)
        return hmac.digest(self._key, encoded.encode("ascii"), "sha256").hex()[:_TOKEN_LENGTH]

    def identify(self, method, path, body, project, operand):
        """Use only the supplied call operands. No hash of a response/error body."""
        if (type(path) is not str or len(path) > 4096 or type(method) is not str or method not in HTTP_METHODS
                or operand is not None and (type(operand) is not str or not 0 < len(operand) <= 1024)):
            return {}
        route, _, query = path.partition("?")
        if route.startswith("/repos/"):
            parts = route.split("/", 4)
            if len(parts) < 4:
                return {}
            project = "/".join(parts[2:4]).lower()
        if type(project) is not str or not 0 < len(project) <= 512:
            return {}
        if route == "/graphql":
            if type(body) is not dict or type(body.get("query")) is not str or len(body["query"]) > 4096:
                return {}
            supplied = body.get("variables")
            if type(supplied) is not dict or len(supplied) > 16 or any(type(k) is not str or len(k) > 64 for k in supplied):
                return {}
            if operand is not None:
                # The CAS owner supplies repo/ref identity independently of versions
                # and the client mutation identifier.
                variables = {"ref": operand}
            else:
                variables = supplied
                if any(v is not None and (type(v) is not str or len(v) > 1024) for v in variables.values()):
                    return {}
            parameters = sorted(variables.items())
            shape = " ".join(body["query"].split())
            kind = "GRAPHQL_MUTATION" if shape.startswith("mutation") else "GRAPHQL_QUERY" if shape.startswith("query") else "UNKNOWN"
            subject = ("repository-ref" if shape.startswith("query ADPRef(") and set(variables) == {"id", "ref"}
                       else shape)
        else:
            parameters = sorted(parse_qsl(query, keep_blank_values=True, max_num_fields=32, strict_parsing=True, errors="strict"))
            subject = route
            kind = "REST_READ" if method == "GET" else "REST_WRITE"
            if kind == "REST_WRITE" and operand is None:
                if route.endswith("/pulls") and type(body) is dict and all(
                        type(body.get(k)) is str and 0 < len(body[k]) <= 512 for k in ("head", "base")):
                    operand = (body["head"], body["base"])
                elif method == "POST" and route.endswith("/dependencies/blocked_by") and type(body) is dict:
                    issue = body.get("issue_id")
                    if type(issue) is not int or not 0 < issue < 10**18:
                        return {"request_kind": kind}
                    operand = issue
                elif method not in ("PATCH", "DELETE") and not (route.endswith("/comments") or route.endswith("/merge")):
                    return {"request_kind": kind}
        page = [(k, v) for k, v in parameters if k in _PAGINATION]
        target = self._opaque("target", (project.lower(), method, kind, subject,
            [(k, v) for k, v in parameters if k not in _PAGINATION], operand))
        identity = {"target": target, "page": self._opaque("page", (target, page)) if page else None,
                    "request_kind": kind}
        if route == "/graphql":
            identity["request_shape"] = self._opaque("graphql-shape", (project.lower(), shape))
        return identity

    def version(self, target, kind, value):
        if target is not None and type(value) is str and 0 < len(value) <= 512:
            return self._opaque("version", (target, kind, value))
        return None

    def request(self, row, stages):
        target = row.get("target")
        label = "unknown"
        if target is not None:
            key = row["request_kind"], target, row.get("page")
            if key in self.targets or len(self.targets) < TARGET_LIMIT:
                counts = self.targets.setdefault(key, Counter())
                label = "identified"
            else:
                label = "overflow"
        if label != "identified":
            counts = self.unattributed[label]
        counts.update(stages)
        counts["records"] += 1
        self.roots[label + "_records"] += 1
        return counts

    def completed(self, budget):
        self.roots.update(completed_roots=1, request_attempts=budget.calls, transport_calls=budget.transport_calls,
            request_records=budget.request_records, request_events=budget.request_events,
            request_tail_omitted=budget.request_records - len(budget.requests),
            event_tail_omitted=budget.request_event_drops)
        self.stages.update(budget.boundaries)

    def projection(self):
        return {
            "completed": {name: self.roots[name] for name in (
                "completed_roots", "request_attempts", "transport_calls", "request_records", "request_events",
                "request_tail_omitted", "event_tail_omitted", "adapter_only_records",
                *(name + "_records" for name in _CASES))},
            "stages": dict(self.stages),
            "unscoped_stages": dict(self.unscoped_stages),
            "observed_task_charge": {basis: {"milliseconds": self.task_charge_ms[basis],
                "settlements": self.task_charge_samples[basis]}
                for basis in ("MONOTONIC", "INTERRUPTED_BOUND") if self.task_charge_samples[basis]} or None,
            "by_target": [{"request_kind": kind, "target": target, "page": page, "requests_reaching": dict(counts)}
                          for (kind, target, page), counts in self.targets.items()],
            "unknown_target": dict(self.unattributed["unknown"]),
            "target_overflow": dict(self.unattributed["overflow"]),
        }
