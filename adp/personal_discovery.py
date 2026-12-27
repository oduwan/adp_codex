"""Personal-only semantic receipts; raw discovery observations remain untouched."""
from __future__ import annotations

from dataclasses import replace
import re

from .discovery_github import (API, GitHubDiscoveryAdapter, _expected_issue_revision,
    _observed_issue_revision, _target, native_field)
from .discovery_schema import NAME, validate_issue
from .errors import ADPError
from .personal_storage import PersonalBlocked
from .schema import require, string


class PersonalGitHubDiscoveryAdapter(GitHubDiscoveryAdapter):
    """Ignore one established transport field in qualified repository slots.

    This is not a recursive redactor or an alternative authority provider.
    Unknown fields and user content remain bound. Historical/default receipts
    are deliberately not migrated to this personal observation contract.
    """

    def refresh_issue(self, approved, repository):
        """Check native work before refreshing selector fields on the approved witness.

        A detail response cannot refresh independent decisions, notices or edges.
        """
        self._halt, self._requests = False, 0
        path = f"/repos/{self.name}/issues/{approved.number}"
        response = self._get(path, issue_check=("ISSUE_STABILITY_CHECK", approved.identity.issue_id))
        revision = _observed_issue_revision(path, response.body, None) if response.status == 200 else None
        if self._halt or revision is None:
            response.raise_cause()
            raise PersonalBlocked("SELECTOR_OBSERVATION_INCOMPLETE", "Current selected Issue detail is unavailable.")
        if revision != _expected_issue_revision(self.name, approved):
            return None
        milestone_known, milestone = native_field(response.body, "milestone")
        labels_known, labels = native_field(response.body, "labels")
        assignees_known, assignees = native_field(response.body, "assignees")
        current = replace(approved, milestone=milestone, milestone_observed=milestone_known,
            labels=labels or (), labels_observed=labels_known,
            assignees=assignees or (), assignees_observed=assignees_known)
        try:
            validate_issue(current, repository)
        except ADPError as error:
            raise PersonalBlocked("SELECTOR_OBSERVATION_INCOMPLETE", "Invalid selected Issue metadata.") from error
        return current

    def direct_blockers(self, number):
        """Refresh only native edge identities, with the usual complete page checks."""
        self._halt, self._requests, self._coverage_items = False, 0, []
        self._now = self.clock()
        path = f"/repos/{self.name}/issues/{number}/dependencies/blocked_by"
        causes = {}
        rows = self._pages(path, "blocked_by", page_causes=causes)
        if causes:
            error = ADPError("Current direct blockers are unavailable")
            error.causal = causes[self._coverage_items[-1]]
            raise error
        require(not self._halt and self._coverage_items[-1].status == "COMPLETE",
                "Current direct blockers are unavailable")
        return frozenset(_target(row) for row in rows)

    def _repository(self, value, *, selected):
        if type(value) is not dict or "temp_clone_token" not in value:
            return value
        # Validate before projecting: a lookalike object cannot shed fields.
        message = "Malformed personal repository transport metadata"
        rid, name, owner = value.get("id"), value.get("full_name"), value.get("owner")
        require(type(rid) is int and rid > 0 and type(name) is str and NAME.fullmatch(name), message)
        string(value.get("node_id"), 256)
        require(value.get("name") == name.split("/")[1] and value.get("url") == API + "/repos/" + name
                and type(value.get("private")) is bool, message)
        require(type(owner) is dict and type(owner.get("id")) is int and owner["id"] > 0
                and owner.get("login") == name.split("/")[0] and owner.get("type") in ("User", "Organization"), message)
        if "html_url" in value:
            require(value["html_url"] == "https://github.com/" + name, message)
        if "permissions" in value:
            require(type(value["permissions"]) is dict
                    and all(type(v) is bool for v in value["permissions"].values()), message)
        matches_name = name.lower() == self.name.lower()
        matches_id = self.expected_id is not None and str(rid) == self.expected_id
        require(not selected or matches_name and (self.expected_id is None or matches_id), message)
        # A fork may have its own identity, but cannot contradict the selected
        # repository's name/ID binding even in a head.repo slot.
        require(self.expected_id is None or matches_name == matches_id, message)
        token = value["temp_clone_token"]
        string(token, 4096)
        return {k: v for k, v in value.items() if k != "temp_clone_token"}

    def _pull(self, value):
        if type(value) is not dict:
            return value
        result = dict(value)
        for side in ("head", "base"):
            ref = value.get(side)
            if type(ref) is dict:
                result[side] = {**ref, "repo": self._repository(ref["repo"], selected=side == "base")} if "repo" in ref else ref
        return result

    def _semantic(self, path, values):
        prefix = "/repos/" + self.name
        if path == prefix:
            return self._repository(values, selected=True)
        if path == prefix + "/pulls":
            return [self._pull(v) for v in values] if type(values) is list else self._pull(values)
        if re.fullmatch(re.escape(prefix) + r"/pulls/[1-9][0-9]*", path):
            return self._pull(values)
        return values
