"""Strict, scoped data contracts. A grant comes from the host, never from content."""
import hashlib
import json
import re
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


class Rejected(ValueError):
    """Stable reason without echoing input values into logs."""


def require(condition, reason):
    if not condition:
        raise Rejected(reason)


def identifier(value):
    require(isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.:-]{0,127}", value),
            "invalid_id")
    return value


def decimal(value):
    require(type(value) in (str, int, Decimal), "decimal_required")
    try:
        n = Decimal(value)
    except (InvalidOperation, ValueError):
        raise Rejected("invalid_decimal") from None
    require(n.is_finite() and len(n.as_tuple().digits) <= 28 and
            -12 <= n.as_tuple().exponent <= 18 and n.adjusted() <= 18, "decimal_bounds")
    return n


def iso_date(value):
    try:
        result = date.fromisoformat(value)
    except (ValueError, TypeError):
        raise Rejected("invalid_date") from None
    require(result.isoformat() == value, "invalid_date")
    return result


def timestamp(value):
    require(isinstance(value, str) and "T" in value, "invalid_timestamp")
    try:
        result = datetime.fromisoformat(value.removesuffix("Z") + ("+00:00" if value.endswith("Z") else ""))
    except ValueError:
        raise Rejected("invalid_timestamp") from None
    require(result.utcoffset() is not None, "offset_required")
    return result


def zone(name):
    try:
        return ZoneInfo(name)
    except (ValueError, TypeError, ZoneInfoNotFoundError):
        raise Rejected("invalid_timezone") from None


def reporting_day(occurred_at, source_timezone, reporting_timezone="Asia/Tokyo"):
    moment = timestamp(occurred_at)
    require(moment.utcoffset() == moment.astimezone(zone(source_timezone)).utcoffset(),
            "source_offset_mismatch")
    return moment.astimezone(zone(reporting_timezone)).date().isoformat()


def encode(obj):
    def number(n):
        require(isinstance(n, Decimal) and n.is_finite(), "invalid_value")
        return format(n, "f")
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
                      allow_nan=False, default=number)


def digest(obj):
    return hashlib.sha256(encode(obj).encode()).hexdigest()


def decode(raw):
    def pairs(items):
        obj = dict(items)
        require(len(obj) == len(items), "duplicate_key")
        return obj
    def invalid(_):
        raise Rejected("invalid_number")
    try:
        return json.loads(raw, object_pairs_hook=pairs, parse_float=decimal, parse_constant=invalid)
    except (json.JSONDecodeError, TypeError):
        raise Rejected("invalid_json") from None


@dataclass(frozen=True)
class Scope:
    client: str
    project: str

    def __post_init__(self):
        identifier(self.client)
        identifier(self.project)
        require((self.client == "HQ") == (self.project == "HQ"), "invalid_pair")

    @property
    def pair(self):
        return self.client, self.project


HQ = Scope("HQ", "HQ")
ROLES = {
    "HQ": ("strategy", "finance", "metrics", "media", "analytics", "presentation",
           "pmo", "audit", "knowledge", "sales"),
    "PJ": ("strategy", "finance", "research", "metrics", "planning", "social", "web",
           "media", "landing", "crm", "analytics", "pmo", "audit", "knowledge"),
}
AGENTS = {f"{org}-{i:02}": role for org, roles in ROLES.items()
          for i, role in enumerate(roles, 1)}


@dataclass(frozen=True)
class Grant:
    scope: Scope
    agent: str
    principal: str
    purpose: str
    expires: str
    generation: int = 1
    level: int = 0
    source_ids: tuple = ()
    columns: tuple = ()

    def __post_init__(self):
        identifier(self.principal)
        identifier(self.purpose)
        require(isinstance(self.scope, Scope) and self.agent in AGENTS, "unknown_agent")
        # HQ presentation can receive one restricted project grant, never a CRM grant.
        require((self.scope == HQ) == self.agent.startswith("HQ-") or self.agent == "HQ-06",
                "wrong_organization")
        require(type(self.level) is int and 0 <= self.level <= 3 and
                type(self.generation) is int and self.generation > 0, "invalid_grant")
        timestamp(self.expires)
        for items in (self.source_ids, self.columns):
            require(type(items) is tuple, "immutable_sources")
            for item in items:
                identifier(item)
            require(len(items) == len(set(items)), "duplicate_permission")

    def authority(self):
        return dict(principal=self.principal, agent=self.agent, purpose=self.purpose,
                    level=self.level, generation=self.generation, expires=self.expires,
                    client_id=self.scope.client, project_id=self.scope.project)


OUTPUTS = ("facts", "hypotheses", "calculations", "findings", "recommendations",
           "risks", "artifacts", "next_actions")
FIELDS = set(OUTPUTS) | set(
    "schema_version run_id agent_id client_id project_id task_id period input_refs "
    "authority_scope budget_scope approval_required status error_reason created_at purpose kind".split()
)
TRANSITIONS = {
    "DRAFT": {"NEEDS_DATA", "NEEDS_APPROVAL", "COMPLETED", "BLOCKED"},
    "NEEDS_DATA": {"DRAFT", "BLOCKED"},
    "NEEDS_APPROVAL": {"APPROVED", "REJECTED", "BLOCKED"},
    "APPROVED": {"COMPLETED", "FAILED", "BLOCKED"},
}
RESULT_FIELDS = {
    "facts": {"fact_id", "source_id", "value", "unit", "observed_at", "data_status"},
    "hypotheses": {"hypothesis_id", "assumption", "confidence", "test"},
    "calculations": {"formula_id", "version", "fact_ids", "value", "unit", "method"},
    "findings": {"finding_id", "evidence", "limits"},
    "recommendations": {"proposal_id", "cost", "hours", "conditions"},
    "risks": {"kind", "severity", "owner", "mitigation"},
    "artifacts": {"kind", "revision", "reference", "hash", "visibility"},
    "next_actions": {"agent_id", "task_id", "purpose", "approval_required"},
}
STATES = {"PRELIMINARY", "FINAL", "ESTIMATED", "MISSING", "INVALID"}


def validate_request(message, grant, now):
    """Only local analysis requests enter this interface. Execution uses a separate simulator."""
    require(type(message) is dict and set(message) == FIELDS, "invalid_fields")
    require(message["schema_version"] == "1.0", "unsupported_schema")
    require(grant.level >= 1 and timestamp(now) < timestamp(grant.expires), "inactive_grant")
    require(message["kind"] == "ANALYSIS" and message["status"] == "DRAFT"
            and message["approval_required"] is True and message["error_reason"] is None,
            "invalid_initial_state")
    require(encode(message["authority_scope"]) == encode(grant.authority()), "scope_mismatch")
    for key in ("run_id", "task_id"):
        identifier(message[key])
    require((message["client_id"], message["project_id"]) == grant.scope.pair
            and message["purpose"] == grant.purpose and message["agent_id"] == grant.agent,
            "scope_mismatch")
    require(timestamp(message["created_at"]) <= timestamp(now), "future_request")
    period = message["period"]
    require(type(period) is dict and set(period) == {"start", "end", "reporting_timezone", "source_timezone"}
            and iso_date(period["start"]) < iso_date(period["end"]), "invalid_period")
    zone(period["reporting_timezone"])
    zone(period["source_timezone"])
    require(all(message[key] == [] for key in OUTPUTS), "preloaded_output")
    require(message["budget_scope"] == [{"exempt": "offline_analysis"}], "cost_not_allowed")
    refs = message["input_refs"]
    require(type(refs) is list and refs, "no_evidence")
    for ref in refs:
        require(type(ref) is dict and set(ref) == {"source_id", "revision", "hash", "observed_at",
                "purpose", "expires", "columns", "client_id", "project_id"}, "bad_reference")
        require((ref["client_id"], ref["project_id"]) == grant.scope.pair
                and ref["purpose"] == grant.purpose and ref["source_id"] in grant.source_ids,
                "foreign_source")
        require(type(ref["revision"]) is int and ref["revision"] > 0 and
                isinstance(ref["hash"], str) and re.fullmatch("[a-f0-9]{64}", ref["hash"])
                and type(ref["columns"]) is list and ref["columns"], "bad_reference")
        for column in ref["columns"]:
            identifier(column)
        require(len(set(ref["columns"])) == len(ref["columns"]) and
                set(ref["columns"]) <= set(grant.columns), "forbidden_column")
        require(timestamp(ref["observed_at"]) <= timestamp(now) < timestamp(ref["expires"]),
                "expired_source")
    return digest(message)


def validate_output(request, result):
    require(type(result) is dict and set(result) == FIELDS, "invalid_fields")
    require(all(encode(request[key]) == encode(result[key]) for key in FIELDS - set(OUTPUTS)),
            "control_field_changed")
    sources = {x["source_id"] for x in request["input_refs"]}
    facts = set()
    for kind in OUTPUTS:
        require(type(result[kind]) is list, "expected_array")
        for item in result[kind]:
            require(type(item) is dict and set(item) == RESULT_FIELDS[kind], "bad_output")
            if kind == "facts":
                key = identifier(item["fact_id"])
                require(item["source_id"] in sources and key not in facts and
                        item["data_status"] in STATES, "bad_evidence")
                timestamp(item["observed_at"])
                facts.add(key)
            elif kind == "calculations":
                require(type(item["fact_ids"]) is list and item["fact_ids"]
                        and set(item["fact_ids"]) <= facts, "unlinked_calculation")
            elif kind == "next_actions":
                require(item["agent_id"] in AGENTS and item["approval_required"] is True,
                        "unauthorized_handoff")
    return digest(result)


@dataclass
class Run:
    """Aggregate for ordered, idempotent lifecycle events from the local controller."""
    run_id: str
    author: str
    kind: str = "ANALYSIS"
    status: str = field(default="DRAFT", init=False)
    events: dict = field(default_factory=dict, init=False)

    def __post_init__(self):
        identifier(self.run_id)
        identifier(self.author)
        require(self.kind in {"ANALYSIS", "EXECUTION"}, "bad_kind")

    def advance(self, event_id, sequence, target, actor, when, *, audit_by=None, evidence=None):
        identifier(event_id)
        identifier(actor)
        moment = timestamp(when)
        data = dict(run=self.run_id, event=event_id, sequence=sequence, target=target, actor=actor,
                    at=when, audit_by=audit_by, evidence=evidence)
        if event_id in self.events:
            require(self.events[event_id] == data, "conflicting_event")
            return self.status
        require(type(sequence) is int and sequence == len(self.events) + 1, "sequence_gap")
        if self.events:
            require(moment >= timestamp(next(reversed(self.events.values()))["at"]), "event_order")
        require(target in TRANSITIONS.get(self.status, set()), "illegal_transition")
        if target in {"NEEDS_APPROVAL", "COMPLETED"}:
            identifier(audit_by)
            identifier(evidence)
            require(audit_by != self.author, "self_audit")
        if target == "NEEDS_APPROVAL":
            require(self.kind == "EXECUTION", "analysis_cannot_execute")
        if target == "APPROVED":
            require(actor == "MANAGER" and actor != self.author, "self_approval")
            identifier(evidence)
        if target == "COMPLETED" and self.kind == "EXECUTION":
            require(self.status == "APPROVED" and actor == "SIMULATOR", "not_approved")
        if target in {"FAILED", "BLOCKED", "REJECTED", "NEEDS_DATA", "DRAFT"}:
            identifier(evidence)
        self.events[event_id] = data
        self.status = target
        return target
