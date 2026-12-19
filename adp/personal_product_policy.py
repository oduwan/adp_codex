"""Translate positively observed native constraints; unknown is never absence."""
from __future__ import annotations

import re
from urllib.parse import quote

from .discovery_schema import digest
from .runtime_limits import observation_check
from .schema import integer, require, string

_UNOBSERVED_HEAD = object()


def product_text(title, body):
    string(title, 256)
    require(type(body) is str and 0 < len(body) <= 4096 and all(ord(c) >= 32 and ord(c) != 127 or c == "\n" for c in body), "Invalid bounded PR body")
    require("adp-product:" not in title + body and not closing_directive(title + "\n" + body),
            "PR text cannot grant undelegated issue closure or forge markers")
    return title, body


def closing_directive(text):
    return re.search(r"\b(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?)\s*:?\s+(?:#[1-9][0-9]*|[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+#[1-9][0-9]*|https://github\.com/[^\s]+/issues/[1-9][0-9]*)", text, re.I) is not None


def constraints(branch, rules, legacy=None):
    """Supported subset, no bypass: unknown fields with acceptance effects refuse."""
    require(type(branch) is dict and type(branch.get("protected")) is bool
            and type(rules) is list and len(rules) <= 100, "Current branch/rule knowledge required")
    checks, origins, reviews, linear = set(), {}, 0, False

    def statuses(entries, key):
        require(type(entries) is list and len(entries) <= 32, "Required check inventory is incomplete")
        for row in entries:
            require(type(row) is dict, "Malformed required check")
            name = row.get("context"); string(name, 128)
            provider = row.get(key)
            require(provider is None or type(provider) is int and provider >= -1, "Unknown check origin")
            checks.add(name)
            if provider not in (None, -1):
                require(name not in origins or origins[name] == provider, "Conflicting required check origins")
                origins[name] = provider

    def pull(parameters, *, classic=False):
        require(type(parameters) is dict, "Incomplete native PR requirements")
        nonlocal reviews
        count = parameters.get("required_approving_review_count")
        integer(count)
        require(count <= 16, "Native review requirement exceeds bounds")
        reviews = max(reviews, count)
        booleans = (("dismiss_stale_reviews", "require_code_owner_reviews", "require_last_push_approval") if classic else
            ("dismiss_stale_reviews_on_push", "require_code_owner_review", "require_last_push_approval", "required_review_thread_resolution"))
        require(all(type(parameters.get(name)) is bool for name in booleans), "Unknown mandatory native review field")
        for name in booleans:
            if name not in ("dismiss_stale_reviews", "dismiss_stale_reviews_on_push"):
                require(parameters[name] is False, "Unsupported native review obligation: " + name)
        allowed = ({"url", "dismissal_restrictions", "bypass_pull_request_allowances", "dismiss_stale_reviews", "require_code_owner_reviews", "require_last_push_approval", "required_approving_review_count"}
            if classic else {"dismiss_stale_reviews_on_push", "require_code_owner_review", "require_last_push_approval", "required_approving_review_count", "required_review_thread_resolution", "allowed_merge_methods"})
        require(set(parameters) <= allowed, "Unsupported native review parameter")
        if classic:
            require(all(parameters.get(k) in (None, {}) for k in ("dismissal_restrictions", "bypass_pull_request_allowances")), "Unsupported review actor exceptions")

    for row in rules:
        require(type(row) is dict and type(row.get("type")) is str, "Malformed native rule")
        kind, p = row["type"], row.get("parameters")
        if kind == "required_status_checks":
            require(type(p) is dict, "Incomplete native status rule")
            statuses(p.get("required_status_checks"), "integration_id")
            require(type(p.get("strict_required_status_checks_policy")) is bool,
                    "Unknown required status branch policy")
        elif kind == "pull_request":
            pull(p)
            if "allowed_merge_methods" in p:
                require(type(p["allowed_merge_methods"]) is list and p["allowed_merge_methods"], "Unknown merge methods")
        elif kind == "required_linear_history":
            linear = True
        else:
            require(kind in ("deletion", "non_fast_forward"), "Unsupported active native rule: " + kind)
    if branch["protected"]:
        require(type(legacy) is dict, "UNKNOWN: protected branch metadata unavailable")
        # Rulesets may coexist with classic protection; a 404 is not absence.
        status = legacy.get("required_status_checks")
        require(status is None or type(status) is dict, "Malformed classic checks")
        if status is not None:
            require(type(status.get("strict")) is bool, "Unknown classic check policy")
            entries = status.get("checks")
            if entries is None:
                entries = [{"context": name} for name in status.get("contexts", [])]
            statuses(entries, "app_id")
            require(set(status.get("contexts", [])) <= checks, "Inconsistent native check inventory")
        pr = legacy.get("required_pull_request_reviews")
        if pr is not None:
            pull(pr, classic=True)
        for name in ("required_signatures", "required_conversation_resolution", "lock_branch"):
            value = legacy.get(name)
            require(value is None or type(value) is dict and value.get("enabled") is False,
                    "Unsupported enabled native protection: " + name)
        require(legacy.get("restrictions") is None, "Restricted actor policy requires human verification")
        value = legacy.get("required_linear_history")
        require(value is None or type(value) is dict and type(value.get("enabled")) is bool,
                "Unknown native linear-history policy")
        linear |= value is not None and value["enabled"]
        allowed = {"url", "required_status_checks", "required_pull_request_reviews", "restrictions", "enforce_admins",
                   "required_linear_history", "allow_force_pushes", "allow_deletions", "block_creations", "required_signatures",
                   "required_conversation_resolution", "lock_branch", "allow_fork_syncing"}
        require(set(legacy) <= allowed, "Unknown classic protection constraint")
    require(len(checks) <= 32, "Required checks exceed accepted capacity")
    methods = {"squash"} if linear else {"merge", "squash"}
    for row in rules:
        if row["type"] == "pull_request" and "allowed_merge_methods" in row["parameters"]:
            methods &= set(row["parameters"]["allowed_merge_methods"])
    return {"checks": sorted(checks), "origins": origins, "native_reviews": reviews, "methods": sorted(methods)}


def observe_policy(read, target, base_ref, *, personal=None, expected_sha=None, service=None,
                   expected_head=_UNOBSERVED_HEAD, _identity=None, material=False):
    """Exact None is observed prepublication absence, never an omitted operand."""
    branch = base_ref.removeprefix("refs/heads/")
    prefix = target.api
    from .github_rules import checked, plan_error
    current = checked(read, target.owner + "/" + target.name, prefix + "/branches/" + quote(branch, safe=""))
    if current.status != 200 or type(current.body) is not dict:
        current.raise_cause()
    require(current.status == 200 and type(current.body) is dict and current.body.get("name") == branch,
            "UNKNOWN: current base branch is unavailable")
    rules, ids = [], set()
    for page in range(1, 21):
        path = prefix + "/rules/branches/" + quote(branch, safe="") + f"?per_page=100&page={page}"
        result = checked(read, target.owner + "/" + target.name, path)
        unavailable = plan_error(result, path) if personal is not None and page == 1 else None
        if unavailable is not None:
            from .personal_rules import PERSONAL_REF_QUERY, private_repository, ref_value, supported_branch
            from .network_git import GitHubCAS
            repository, owner = personal
            require(expected_sha is not None, "PLAN_UNAVAILABLE: exact observed base SHA required")
            require(repository["node_id"] == target.node_id and repository["database_id"] == target.database_id
                    and repository["repository_id"] == str(target.database_id) == target.memory_id
                    and repository["name"] == target.owner + "/" + target.name
                    and base_ref == "refs/heads/" + repository["default_branch"], "Plan capability targets a different base/repository")
            identity = private_repository(read, repository, owner, _identity=_identity)
            require(type(service) is GitHubCAS and service.target == target and expected_head is not _UNOBSERVED_HEAD,
                    "PLAN_UNAVAILABLE: current authenticated source/ref service required")
            with observation_check("PRODUCT_POLICY_RECHECK"):
                repo = service._repository(PERSONAL_REF_QUERY, {"ref": target.ref}, observed_base_ref=base_ref)
            require(repo.get("viewerPermission") == "ADMIN" and ref_value(repo, target.branch) == expected_head
                    and ref_value({"ref": repo.get("defaultBranchRef")}, branch) == expected_sha,
                    "UNKNOWN: independent current GraphQL owner/base/source evidence differs")
            supported_branch(current, branch, expected_sha)
            classic_path = prefix + "/branches/" + quote(branch, safe="") + "/protection"
            classic_response = checked(read, repository["name"], classic_path)
            classic = plan_error(classic_response, classic_path)
            if classic is None:
                classic_response.raise_cause()
            require(classic is not None, "UNKNOWN: classic protection is not verified plan-disabled")
            availability = {"rules": unavailable, "classic": classic,
                "protection_absence": "NOT_INDEPENDENTLY_OBSERVED", "identity": identity}
            # These are supported operational minima under separate personal
            # assent, not an observed-empty native rule/check/review inventory.
            value = {"checks": [], "origins": {}, "native_reviews": 0, "methods": ["merge", "squash"],
                "availability": availability, "digest": digest({"branch": current.body, "rules": None, "availability": availability})}
            if material:
                value['material'] = digest({'branch': {k: v for k, v in current.body.items() if k != 'commit'},
                    'rules': None, 'availability': availability})
            return value
        if result.status != 200 or type(result.body) is not list:
            result.raise_cause()
        require(result.status == 200 and type(result.body) is list and len(result.body) <= 100,
                "UNKNOWN: current native rules are unavailable")
        for row in result.body:
            identity = digest(row)
            require(identity not in ids, "Duplicate native rule observation")
            ids.add(identity); rules.append(row)
        require(len(rules) <= 100, "Native policy exceeds supported bound")
        if len(result.body) < 100:
            require(not any(k.lower() == "link" for k, _ in result.headers), "Ambiguous rule pagination")
            break
    else:
        raise ValueError("Incomplete native rules")
    legacy = None
    if current.body.get("protected") is True:
        observed = checked(read, target.owner + "/" + target.name, prefix + "/branches/" + quote(branch, safe="") + "/protection")
        if observed.status != 200:
            observed.raise_cause()
        require(observed.status == 200, "UNKNOWN: required classic protection access unavailable")
        legacy = observed.body
    value = constraints(current.body, rules, legacy)
    result = {**value, "digest": digest({"branch": current.body, "rules": rules, "legacy": legacy})}
    if material:
        # Source/base SHA is independently bound by actual facts and dispatch.
        # Retain every raw policy operand, including strict checks, separately
        # from the moving commit's URL/node/author metadata.
        result['material'] = digest({'branch':{k:v for k,v in current.body.items() if k != 'commit'},
            'rules':rules,'legacy':legacy})
    return result
