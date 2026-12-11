"""Closed bounded guard schema embedded only in explicitly upgraded v2 state."""
from __future__ import annotations

import hashlib

from .git import SHA
from .schema import KEY, encode, fields, integer, require, string
from .guard_types import (ActionKind, Classification, Limits,
                          Outcome, ProgressKind)

MAX_REQUIREMENTS = 16
MAX_ACCEPTANCE = 16
MAX_FACTS = 32
MAX_AUTHORS = 16
MAX_CAMPAIGN = 256
MAX_ACTION_SECONDS = 300
MAX_CAMPAIGN_SECONDS = 3600
MAX_SAMPLES = 10000
MAX_PAYLOAD = 1048576
COUNTERS = "failures corrections explorations reviews stalls"
MODES = {"normal", "forensic", "ready", "running", "operator", "unsafe"}


def digest(value: dict) -> str:
    return hashlib.sha256(encode(value)).hexdigest()


def requirement_id(contract: str, gate: str) -> str:
    string(contract)
    string(gate, 128)
    return digest({"contract": contract, "gate": gate})


def choice(value: object, allowed: object) -> None:
    require(isinstance(value, str) and value in allowed, "Invalid guard enum")


def strings(values: object, maximum: int, length: int = 256, *, nonempty: bool = False) -> None:
    require(type(values) is list and int(nonempty) <= len(values) <= maximum, "Invalid bounded guard list")
    for value in values:
        string(value, length)
    require(len(set(values)) == len(values), "Duplicate guard list entries")


def sha(value: object, *, nullable: bool = False) -> None:
    require(nullable and value is None or isinstance(value, str) and SHA.fullmatch(value), "Invalid guard revision")


def limits(value: dict) -> None:
    fields(value, COUNTERS)
    for name, default in vars(Limits()).items():
        integer(value[name], 1)
        require(value[name] <= default, "Guard thresholds cannot be relaxed")


def budget(value: dict, *, campaign: bool = False) -> None:
    integer(value["seconds"], 1)
    integer(value["samples"], 1)
    integer(value["payload_bytes"], 1)
    require(value["seconds"] <= (MAX_CAMPAIGN_SECONDS if campaign else MAX_ACTION_SECONDS)
            and value["samples"] <= MAX_SAMPLES and value["payload_bytes"] <= MAX_PAYLOAD,
            "Guard containment limits cannot be raised")


def action(value: dict) -> None:
    fields(value, "actor kind hypothesis exit_criteria seconds samples payload_bytes")
    string(value["actor"], 128)
    choice(value["kind"], set(ActionKind))
    string(value["hypothesis"], 512)
    if value["exit_criteria"] is not None:
        string(value["exit_criteria"], 512)
    budget(value)


def followup_action(value):
    """Structural D labels only; Guard admission authenticates canonical owners."""
    return ((value.get('actor') in ('conductor:local-stage', 'conductor:project-observation')
            and value.get('kind') == ActionKind.CHECK)
        or (value.get('actor') == 'conductor:independent-observation' and value.get('kind') == ActionKind.REVIEW))


def progress(value: dict) -> None:
    fields(value, "kind fact evidence parent_cause")
    choice(value["kind"], set(ProgressKind))
    string(value["fact"], 128)
    strings(value["evidence"], 4, nonempty=True)
    if value["parent_cause"] is not None:
        string(value["parent_cause"], 128)


def observation(value: dict) -> None:
    fields(value, "outcome evidence unresolved progress finding risk elapsed_seconds samples payload_bytes")
    choice(value["outcome"], set(Outcome))
    strings(value["evidence"], 4, nonempty=True)
    strings(value["unresolved"], MAX_ACCEPTANCE, 128)
    if value["progress"] is not None:
        progress(value["progress"])
    if value["finding"] is not None:
        string(value["finding"], 128)
    if value["risk"] is not None:
        choice(value["risk"], {"safety", "authority", "contamination", "containment"})
    for name in ("elapsed_seconds", "samples", "payload_bytes"):
        integer(value[name])


def plan(value: dict) -> None:
    fields(value, "action pass_means fail_means unknown_means stop_conditions seconds samples payload_bytes")
    for name in ("action", "pass_means", "fail_means", "unknown_means"):
        string(value[name], 512)
    strings(value["stop_conditions"], 4, nonempty=True)
    budget(value)


def report(value: dict) -> None:
    fields(value, "request_id classification evidence diagnosis plan")
    string(value["request_id"], 64)
    choice(value["classification"], set(Classification))
    strings(value["evidence"], 4, nonempty=True)
    string(value["diagnosis"], 512)
    if value["plan"] is not None:
        plan(value["plan"])


def campaign_spec(value: dict) -> None:
    fields(value, "inventory evidence_reference quarantined seconds samples payload_bytes")
    strings(value["inventory"], MAX_CAMPAIGN, 96, nonempty=True)
    string(value["evidence_reference"])
    strings(value["quarantined"], MAX_CAMPAIGN, 96)
    require(set(value["quarantined"]) <= set(value["inventory"]), "Quarantine must preserve original inventory")
    budget(value, campaign=True)


def context(value: dict, repository_id: str | None = None) -> None:
    fields(value, "repository_id task_key revision iteration generation task_epoch")
    string(value["repository_id"])
    if repository_id is not None:
        require(value["repository_id"] == repository_id, "Guard context repository identity mismatch")
    require(isinstance(value["task_key"], str) and KEY.fullmatch(value["task_key"]), "Invalid guard task key")
    sha(value["revision"], nullable=True)
    integer(value["iteration"], 1)
    integer(value["generation"], 1)
    integer(value["task_epoch"], 1)


def lineage(value):
    fields(value, "logical_step predecessor ordinal")
    require(type(value["logical_step"]) is str and KEY.fullmatch(value["logical_step"]), "Exact logical step required")
    require(value["predecessor"] is None or type(value["predecessor"]) is str and KEY.fullmatch(value["predecessor"]),
            "Invalid predecessor identity")
    integer(value["ordinal"], 1)


def resource_record(value, repository_id=None):
    if value.get('schema_version') == 2:
        fields(value, 'schema_version root roots')
        require(type(value['schema_version']) is int, 'Invalid physical-attempt contract')
        strings(value['roots'], 128, 64)
        require(all(KEY.fullmatch(root) for root in value['roots'])
                and (value['root'] is None) == (not value['roots']), 'Consumed logical root inventory differs')
        if value['root'] is not None:
            fields(value['root'], 'logical_step context attempt')
            require(value['root']['logical_step'] in value['roots'] and type(value['root']['attempt']) is str
                    and KEY.fullmatch(value['root']['attempt']),
                    'Original physical root differs')
            context(value['root']['context'], repository_id)
        return
    fields(value, "limits used root roots" + (" observed" if "observed" in value else ""))
    if "observed" in value:
        fields(value["observed"], "samples payload_bytes")
        for amount in value["observed"].values():integer(amount)
    if value["root"] is not None:
        fields(value["root"], "logical_step context attempt")
        for name in ("logical_step", "attempt"):
            require(type(value["root"][name]) is str and KEY.fullmatch(value["root"][name]), "Invalid original logical root")
        context(value["root"]["context"], repository_id)
    for name in ("limits", "used"):
        fields(value[name], "attempts samples payload_bytes")
        for amount in value[name].values():integer(amount, 1 if name == "limits" else 0)
    require(value["limits"]["attempts"] <= 128, "Attempt capacity exceeds canonical assignment bound")
    strings(value["roots"], 128, 64)
    require(all(KEY.fullmatch(root) for root in value["roots"])
            and len(value["roots"]) <= value["used"]["attempts"]
            and (value["root"] is None) == (value["used"]["attempts"] == 0)
            and (value["root"] is None or value["root"]["logical_step"] in value["roots"]),
            "Logical root admission history differs from charged attempts")
    require(all(value["used"][name] <= limit for name, limit in value["limits"].items()),
            "Cumulative attempt resources exceeded")


def attempt_facts(value):
    fields(value, "attempt logical_step predecessor dispatch stop result effect verdict outcome evidence observed_at stopped_at stop_clock elapsed_ms risk"
        + (" usage" if "usage" in value else "") + (" finding" if "finding" in value else ""))
    if value.get("finding") is not None:string(value["finding"], 128)
    if "usage" in value:
        fields(value["usage"], "samples payload_bytes")
        for amount in value["usage"].values():integer(amount)
    for name in ("attempt", "logical_step"):
        require(type(value[name]) is str and KEY.fullmatch(value[name]), "Invalid exact attempt identity")
    require(value["predecessor"] is None or type(value["predecessor"]) is str and KEY.fullmatch(value["predecessor"]),
            "Invalid settled predecessor")
    choice(value["dispatch"], {"NOT_DISPATCHED", "DISPATCHED", "UNKNOWN"})
    choice(value["stop"], {"NOT_STARTED", "STOPPED", "UNKNOWN"})
    choice(value["effect"], {"NONE", "PRESENT", "ABSENT", "REJECTED", "UNKNOWN", "CONFLICTING"})
    choice(value["outcome"], set(Outcome))
    if value["verdict"] is not None:choice(value["verdict"], set(Outcome))
    if value["result"] is not None:string(value["result"], 512)
    if value["risk"] is not None:choice(value["risk"], {"safety", "authority", "contamination", "containment"})
    strings(value["evidence"], 8, 512, nonempty=True)
    integer(value["observed_at"])
    integer(value["elapsed_ms"])
    if value["stopped_at"] is not None:integer(value["stopped_at"])
    if value["stop_clock"] is not None:
        fields(value["stop_clock"], "domain observed_ms")
        require(value["stop"] == "STOPPED" and type(value["stop_clock"]["domain"]) is str
                and KEY.fullmatch(value["stop_clock"]["domain"]), "Exact authentic stop clock required")
        integer(value["stop_clock"]["observed_ms"])
    require(value["verdict"] is None or value["result"] is not None,
            "A product judgment needs its authentic retained result")
    if value["dispatch"] == "NOT_DISPATCHED":
        require(value["stop"] == "NOT_STARTED" and value["result"] is None and value["verdict"] is None
                and value["effect"] in ("NONE", "ABSENT") and value["stopped_at"] is None and value["stop_clock"] is None,
                "Nonexecution cannot manufacture a result, effect or stop time")
    if value["stop"] == "NOT_STARTED":
        require(value["dispatch"] == "NOT_DISPATCHED", "Missing launch evidence is not nonexecution")


def attempt_clock(value):
    fields(value, "kind domain started_ms limit_ms limit_source")
    choice(value["kind"], {"LOCAL", "WORKER", "REQUEST", "CLEANUP", "PREPARATION"})
    choice(value["limit_source"], {"ATTEMPT", "TASK", "PREPARATION"})
    require(type(value["domain"]) is str and KEY.fullmatch(value["domain"]), "Exact attempt clock domain required")
    integer(value["started_ms"])
    integer(value["limit_ms"], 1)


def task_resources(value):
    """Validate retained historical task-meter records without refilling them.

    New execution uses the task fuse and bounded operation/request owner instead.
    """
    fields(value, 'schema_version limits used charges')
    require(type(value['schema_version']) is int and value['schema_version'] == 1, 'Unsupported task resource contract')
    for name in ('limits', 'used'):
        fields(value[name], 'network_requests reconciliations')
        for amount in value[name].values():integer(amount)
    require(1 <= value['limits']['network_requests'] <= 256 and 1 <= value['limits']['reconciliations'] <= 128,
        'Original task resources exceed the finite ceiling')
    rows = value['charges']
    require(type(rows) is list and len(rows) <= sum(value['limits'].values()), 'Task resource charge capacity exhausted')
    seen, used = set(), dict(network_requests=0, reconciliations=0)
    for row in rows:
        require(type(row) is list and len(row) == 2 and type(row[0]) is str and KEY.fullmatch(row[0])
            and row[0] not in seen and type(row[1]) is int and row[1] in (1, 2, 3), 'Invalid original task resource charge')
        seen.add(row[0]);used['network_requests'] += row[1] & 1;used['reconciliations'] += (row[1] >> 1) & 1
    require(value['used'] == used and all(used[n] <= maximum for n,maximum in value['limits'].items()),
        'Original task resource accounting differs or exceeds admission')


def record(value: dict, identifier: str, repository_id: str | None = None) -> None:
    fields(value, "contract gate acceptance dependencies limits tasks sequence mode counters authors seen_facts cause unresolved pending_dependencies last last_event active forensic_round request plan approval campaign campaign_runs reason" +
           (" resources" if "resources" in value else ""))
    if "resources" in value:
        resource_record(value["resources"], repository_id)
    require(requirement_id(value["contract"], value["gate"]) == identifier, "Guard requirement identity mismatch")
    strings(value["acceptance"], MAX_ACCEPTANCE, 128, nonempty=True)
    strings(value["dependencies"], MAX_ACCEPTANCE, 128)
    limits(value["limits"])
    strings(value["tasks"], 64, 64, nonempty=True)
    require(all(KEY.fullmatch(k) for k in value["tasks"]), "Invalid guard task binding")
    integer(value["sequence"])
    choice(value["mode"], MODES)
    string(value["reason"], 512)
    fields(value["counters"], COUNTERS)
    for counter in value["counters"].values():
        integer(counter)
    if value["mode"] == "normal":
        require(all(value["counters"][name] <= threshold if name == "explorations"
                    else value["counters"][name] < threshold for name, threshold in value["limits"].items()),
                "A stalled guard cannot claim a normal mode")
    strings(value["authors"], MAX_AUTHORS, 128)
    strings(value["seen_facts"], MAX_FACTS, 64)
    require(all(KEY.fullmatch(f) for f in value["seen_facts"]), "Invalid progress fact digest")
    if value["cause"] is not None:
        string(value["cause"], 128)
    strings(value["unresolved"], MAX_ACCEPTANCE, 128)
    strings(value["pending_dependencies"], MAX_ACCEPTANCE, 128)
    require(set(value["unresolved"]) <= set(value["acceptance"])
            and set(value["pending_dependencies"]) <= set(value["dependencies"]), "Guard baseline drift")
    integer(value["forensic_round"])
    require(value["forensic_round"] <= 2, "Forensic reassessment bound exceeded")
    integer(value["campaign_runs"])
    require(value["campaign_runs"] <= 1, "Repeated census without progress")
    if value["last_event"] is not None:
        choice(value["last_event"], {"attempt", "campaign"})
    if value["last"] is not None:
        fields(value["last"], "context action observation counters" +
               (" settlement" if "settlement" in value["last"] else ""))
        if "settlement" in value["last"]:
            settled = value["last"]["settlement"]
            fields(settled, "facts accounted_at accounting_after_reservation_utc reported_duration_over_dispatch_limit stop_observed_after_dispatch_limit accepted acceptance" +
                (' lineage' if 'lineage' in settled else ''))
            if 'lineage' in settled:
                lineage(settled['lineage'])
                require(value.get('resources', {}).get('schema_version') == 2
                    and 1 <= settled['lineage']['ordinal'] <= 3
                    and all(settled['lineage'][n] == settled['facts'][n] for n in ('logical_step', 'predecessor')),
                    'Original fixed-policy settlement lineage differs')
            attempt_facts(settled["facts"])
            integer(settled["accounted_at"])
            require(all(type(settled[n]) is bool for n in ("accounting_after_reservation_utc", "reported_duration_over_dispatch_limit", "accepted"))
                    and (settled["stop_observed_after_dispatch_limit"] is None
                         or type(settled["stop_observed_after_dispatch_limit"]) is bool), "Invalid settlement timing facts")
            if settled["acceptance"] is not None:
                fields(settled["acceptance"], "subject evidence")
                require(type(settled["acceptance"]["subject"]) is str and KEY.fullmatch(settled["acceptance"]["subject"]),
                        "Exact current acceptance subject required")
                from .guard_types import Attestation
                from .discovery_schema import typed
                typed(Attestation, settled["acceptance"]["evidence"])
            require(settled["accepted"] == (settled["acceptance"] is not None), "Settlement acceptance provenance missing")
        context(value["last"]["context"], repository_id)
        action(value["last"]["action"])
        observation(value["last"]["observation"])
        fields(value["last"]["counters"], COUNTERS)
        for counter in value["last"]["counters"].values():
            integer(counter)
    if value["active"] is not None:
        active = value["active"]
        fields(active, "id context action bounded started deadline" +
               (" lineage preparation_clock dispatch_clock" if "lineage" in active else "") +
               (" resource_sequence last_charge" if "lineage" in active and value.get('resources', {}).get('schema_version') != 2 else "") +
               (" observed_usage" if "observed_usage" in active else "") +
               (' forensic_request' if 'forensic_request' in active else '') +
               (" facts" if "facts" in active else ""))
        if 'forensic_request' in active:
            request = value['request']
            require(value['mode'] in ('forensic', 'unsafe') and request is not None
                and active['forensic_request'] == request['id'] and active['context'] == request['context']
                and active['bounded'] is False and 'lineage' in active
                and active['lineage']['logical_step'] == digest(dict(forensic_request=request['id'],
                    task_key=active['context']['task_key'], requirement=identifier))
                and active['action']['actor'] == 'conductor:independent-observation'
                and active['action']['kind'] == 'REVIEW' and active['action']['hypothesis'] == 'forensic:' + request['id']
                and active['action']['exit_criteria'] == 'One authentic independent forensic report',
                'Physical Forensic reservation differs from its original independent request')
            require(active['dispatch_clock'] is None or active['dispatch_clock']['kind'] == 'WORKER',
                'Physical Forensic reservation has a non-Worker watchdog')
        if "observed_usage" in active:
            fields(active["observed_usage"], "samples payload_bytes")
            require("lineage" in active, "Measured usage belongs to the original bounded attempt")
            for amount in active["observed_usage"].values():integer(amount)
        if "facts" in active:
            attempt_facts(active["facts"])
            require(active["facts"]["attempt"] == active["id"], "Attempt facts name another reservation")
            if 'forensic_request' in active:
                require(active['facts']['verdict'] is None and active['facts']['effect'] == 'NONE',
                    'Physical Forensic facts cannot substitute for a product judgment or external effect')
        if "lineage" in active:
            lineage(active["lineage"])
            attempt_clock(active["preparation_clock"])
            require(active["preparation_clock"]["kind"] == "PREPARATION", "Preparation has its own inclusive safety bound")
            if active["dispatch_clock"] is not None:
                attempt_clock(active["dispatch_clock"])
                require(active["dispatch_clock"]["limit_ms"] <= active["action"]["seconds"] * 1000,
                        "Dispatch clock exceeds original attempt allowance")
            if value.get('resources', {}).get('schema_version') == 2:
                require(1 <= active['lineage']['ordinal'] <= 3 and 'resource_sequence' not in active,
                        'Fixed-policy physical admission has an invalid ordinal or redundant charge')
            if 'resource_sequence' in active:
                integer(active["resource_sequence"])
                if active["last_charge"] is not None:
                    fields(active["last_charge"], "sequence samples payload_bytes")
                    require(active["last_charge"]["sequence"] == active["resource_sequence"], "Charge identity changed")
                    integer(active["last_charge"]["samples"])
                    integer(active["last_charge"]["payload_bytes"])
        string(active["id"], 64)
        context(active["context"], repository_id)
        action(active["action"])
        require(type(active["bounded"]) is bool, "Invalid bounded action flag")
        integer(active["started"])
        integer(active["deadline"])
        require(active["deadline"] == active["started"] + active["action"]["seconds"], "Action deadline changed")
    if value["request"] is not None:
        request = value["request"]
        fields(request, "id round context baseline excluded_authors evidence contract gate unresolved counters hypothesis outcome observation_context cause reason")
        string(request["id"], 64)
        integer(request["round"], 1)
        require(request["round"] == value["forensic_round"], "Forensic request round mismatch")
        context(request["context"], repository_id)
        string(request["baseline"], 64)
        strings(request["excluded_authors"], MAX_AUTHORS, 128)
        strings(request["evidence"], 4, nonempty=True)
        require(request["contract"] == value["contract"] and request["gate"] == value["gate"], "Forensic contract drift")
        strings(request["unresolved"], MAX_ACCEPTANCE, 128)
        fields(request["counters"], COUNTERS)
        for counter in request["counters"].values():
            integer(counter)
        context(request["observation_context"], repository_id)
        if request["hypothesis"] is not None:
            string(request["hypothesis"], 512)
        if request["outcome"] is not None:
            choice(request["outcome"], set(Outcome))
        if request["cause"] is not None:
            string(request["cause"], 128)
        string(request["reason"], 512)
    if value["plan"] is not None:
        fields(value["plan"], "report reviewer reference" + (' execution_step' if 'execution_step' in value['plan'] else ''))
        if 'execution_step' in value['plan']:
            step = value['plan']['execution_step']
            require(step is None or type(step) is str and KEY.fullmatch(step), 'Original bounded execution step is invalid')
        report(value["plan"]["report"])
        string(value["plan"]["reviewer"], 128)
        string(value["plan"]["reference"])
    if value["approval"] is not None:
        fields(value["approval"], "context reviewer reference subject")
        context(value["approval"]["context"], repository_id)
        string(value["approval"]["reviewer"], 128)
        string(value["approval"]["reference"])
        string(value["approval"]["subject"], 64)
    if value["campaign"] is not None:
        campaign = value["campaign"]
        fields(campaign, "id context spec results started deadline last_time samples payload_bytes stopped active_case interruption")
        string(campaign["id"], 64)
        context(campaign["context"], repository_id)
        campaign_spec(campaign["spec"])
        results = campaign["results"]
        require(type(results) is list and len(results) == len(campaign["spec"]["inventory"]), "Campaign denominator changed")
        for outcome in results:
            if outcome is not None:
                choice(outcome, set(Outcome) - {Outcome.UNKNOWN})
        for name in ("started", "deadline", "last_time", "samples", "payload_bytes"):
            integer(campaign[name])
        require(campaign["samples"] <= campaign["spec"]["samples"] + 1
                and campaign["payload_bytes"] <= campaign["spec"]["payload_bytes"] + 1,
                "Campaign overflow counters must remain bounded")
        require(campaign["deadline"] == campaign["started"] + campaign["spec"]["seconds"], "Campaign deadline changed")
        if campaign["stopped"] is not None:
            string(campaign["stopped"], 128)
        if campaign["active_case"] is not None:
            case = campaign["active_case"]
            fields(case, "id case_id index started")
            string(case["id"], 64)
            integer(case["index"])
            integer(case["started"])
            require(case["index"] < len(results) and results[case["index"]] is None
                    and case["index"] == results.index(None)
                    and case["case_id"] == campaign["spec"]["inventory"][case["index"]],
                    "Invalid or reordered in-flight campaign case")
        if campaign["interruption"] is not None:
            fields(campaign["interruption"], "case_id evidence")
            require(campaign["interruption"]["case_id"] in campaign["spec"]["inventory"], "Invalid interrupted case")
            string(campaign["interruption"]["evidence"])
    if value["mode"] in ("ready", "running"):
        require(value["request"] is not None and value["plan"] is not None
                and value["plan"]["report"]["plan"] is not None,
                "Ready/running guard requires an independent finite review plan")
    if value["mode"] == "ready":
        require(value["active"] is None, "Ready guard already has an active attempt")
    if value["mode"] == "running":
        active = value['active']
        followup = (active is not None and active.get('bounded') is False
            and value['plan'].get('execution_step') is not None and 'lineage' in active
            and active['lineage']['logical_step'] != value['plan']['execution_step'] and followup_action(active['action']))
        require(active is not None and (active["bounded"] or followup), "Running guard requires its bounded reservation or closed followup")
    active = value["active"]
    facts = active.get("facts") if active is not None else None
    fenced = (value["mode"] == "unsafe" and facts is not None
        and (facts["stop"] == "UNKNOWN" or facts["effect"] in ("UNKNOWN", "CONFLICTING"))
        and (facts["risk"] is not None or any(amount > active["action"][name] for name, amount in facts.get("usage", {}).items())))
    if active is not None and active["bounded"]:
        require(value["mode"] == "running" or fenced, "Bounded reservation has an inconsistent mode")
        if value['plan'] is not None and 'execution_step' in value['plan'] and 'lineage' in active:
            require(value['plan']['execution_step'] == active['lineage']['logical_step'], 'Bounded reservation changed its original execution step')
    if value["mode"] in ("unsafe", "operator"):
        require(active is None or fenced, "Terminal guard cannot retain an actionable reservation")
        require(value["campaign"] is None or value["campaign"]["active_case"] is None,
                "Terminal guard cannot retain an actionable campaign case")
    if value["mode"] == "normal":
        require(value["request"] is None and value["plan"] is None, "Normal guard cannot carry an unresolved forensic plan")
    if value["plan"] is not None:
        require(value["request"] is not None and value["plan"]["report"]["request_id"] == value["request"]["id"],
                "Forensic plan/request mismatch")
    if value["last_event"] == "attempt":
        require(value["last"] is not None, "Latest attempt observation is missing")
    if value["last_event"] == "campaign":
        require(value["campaign"] is not None and any(outcome is not None for outcome in value["campaign"]["results"]),
                "Latest campaign observation is missing")
    encode(value)


def guard_schema(value: dict, repository_id: str | None = None) -> None:
    require(type(value) is dict, "Expected a guard registry object")
    require(type(value.get("schema_version")) is int and value["schema_version"] in (1, 2), "Unsupported guard schema")
    fields(value, "schema_version requirements task_epochs" + (" accounting_continuation" if value["schema_version"] == 2 else ""))
    epochs = value["task_epochs"]
    require(type(epochs) is dict and len(epochs) <= 64, "Invalid guard task incarnations")
    for task_key, epoch in epochs.items():
        require(isinstance(task_key, str) and KEY.fullmatch(task_key), "Invalid guard incarnation key")
        integer(epoch, 1)
    requirements = value["requirements"]
    require(type(requirements) is dict and len(requirements) <= MAX_REQUIREMENTS, "Guard requirement bound exceeded")
    for identifier, requirement in requirements.items():
        require(isinstance(identifier, str) and KEY.fullmatch(identifier), "Invalid requirement ID")
        record(requirement, identifier, repository_id)
    if value["schema_version"] == 2:
        from .accounting_policy import validate
        validate(value, repository_id)
