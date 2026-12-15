"""Executable column contracts for 31 logical EMS projections."""
import re
from pathlib import Path

from .contracts import (AGENTS, STATES, decimal, decode, identifier, iso_date,
                        require, timestamp, zone)

TABS = decode(Path(__file__).with_name("tabs.json").read_text(encoding="utf-8"))
require(set(TABS) == {f"{i:02}" for i in range(31)}, "incomplete_catalog")
COMMON = {
    "client_id": "I", "project_id": "I", "revision": "V", "owner": "I",
    "permission_scope": "F", "updated_at": "Z", "data_status": "K",
    "source_system": "K", "source_record_id": "I", "source_reference": "F",
    "observed_at": "Z", "ingested_at": "Z", "run_id": "I", "task_id": "I",
    "reporting_timezone": "K", "source_timezone": "K",
    "approver": "I?", "approval_id": "I?", "audit_id": "I?",
    "previous_revision": "V?", "change_reason": "T?", "reason_code": "K?",
    "last_success_at": "Z?", "next_check_at": "Z?", "field_status_ref": "F?",
    "unit": "K?", "currency": "K?", "tax_basis": "K?", "rate_id": "I?",
    "metric_version": "V?", "snapshot_id": "I?", "coverage": "R?",
}
READ_ONLY = {"00", "07", "21", "23"}
HQ_ONLY = {"00", "01", "02", "03", "06", "17", "23", "24", "25", "26", "27", "28", "29", "30"}
SHARED_TYPES = {"16", "18", "19", "20", "21", "22"}
FRACTIONS = {"coverage", "retention", "progress", "probability", "win_probability"}
ENUMS = {
    "data_status": STATES,
    "direction": {"HIGHER", "LOWER", "RANGE"},
    "aggregation": {"SUM", "RATIO", "LAST", "DISTINCT"},
    "scenario": {"BASE", "STRONG", "WEAK"},
    "traffic_type": {"PAID", "ORGANIC"},
    "tax_basis": {"INCLUSIVE", "EXCLUSIVE", "EXEMPT", "NA"},
    "reproducibility": {"HIGH", "MEDIUM", "LOW", "UNVERIFIED"},
    "settlement_state": {"PRELIMINARY", "FINAL", "MISSING"},
    "ledger_scope": {"COMPANY"},
    "approval_state": {"DRAFT", "NEEDS_APPROVAL", "APPROVED", "REJECTED", "REVOKED"},
    "audit_result": {"PASS", "FAIL", "HOLD"},
    "eligibility": {"ALLOWED", "HOLD", "DENIED"},
    "visibility": {"PRIVATE", "SHARED"},
    "grain": {"DAY", "WEEK", "MONTH"},
    "asset_type": {"WEB_DESIGN", "LP", "AD", "SNS", "PRESENTATION", "OTHER"},
}


def fields(tab, projection=False):
    require(tab in TABS, "unknown_tab")
    spec = TABS[tab]
    # Daily raw counts can be supplied by a source, never aggregation flags.
    daily = {k: spec["derived"][k] for k in ("actual_value", "numerator", "denominator")} if tab == "08" else {}
    return {**COMMON, **spec["keys"], **spec["inputs"],
            **(spec["derived"] if projection else daily)}


def _typed(key, code, value):
    if value is None:
        require(code.endswith("?"), "required_field")
        return None
    kind = code[0]
    if kind in "IF":
        identifier(value)
    elif kind in "TK":
        require(type(value) is str and 0 < len(value) <= (128 if kind == "K" else 4096)
                and value.strip() and not re.search(r"[\x00-\x08\x0b-\x1f\x7f]", value),
                "invalid_text")
        if kind == "K":
            require(re.fullmatch(r"[\w./+-]+", value) and not value.startswith(("+", "-")),
                    "invalid_code")
            if key in ENUMS:
                require(value in ENUMS[key], "unknown_code")
    elif kind == "B":
        require(type(value) is bool, "boolean_required")
    elif kind in "VCJ":
        require(type(value) is int and (kind == "J" or value >= (kind == "V")),
                "invalid_integer")
    elif kind in "NMRH":
        value = decimal(value)
        if kind == "H":
            require(value >= 0, "negative_hours")
        if key in FRACTIONS:
            require(0 <= value <= 1, "fraction_out_of_range")
    elif kind == "D":
        iso_date(value)
    elif kind == "Z":
        timestamp(value)
    elif kind == "L":
        require(type(value) is list, "list_required")
        for item in value:
            identifier(item)
        require(len(value) == len(set(value)), "duplicate_reference")
    else:
        require(False, "bad_type_code")
    return value


def validate(tab, source, *, projection=False):
    """Normalize a complete revision. Missing optional fields have canonical nulls."""
    spec = fields(tab, projection)
    require(type(source) is dict and set(source) <= spec.keys(), "unknown_or_protected_field")
    require(projection or tab not in READ_ONLY, "read_only")
    row = {col: _typed(col, code, source.get(col)) for col, code in spec.items()}
    zone(row["reporting_timezone"])
    zone(row["source_timezone"])
    require(timestamp(row["observed_at"]) <= timestamp(row["ingested_at"]) <= timestamp(row["updated_at"]),
            "invalid_chronology")
    if row.get("reporting_month"):
        require(iso_date(row["reporting_month"]).day == 1, "not_month_start")
    for start, end in (("period_start", "period_end"), ("valid_from", "valid_to"),
                       ("planned_start", "planned_end"), ("start_date", "end_date")):
        if row.get(start) and row.get(end):
            require(row[start] <= row[end] and (start not in {"valid_from", "period_start"}
                    or row[start] < row[end]), "invalid_period")
    if any(v[0] == "M" and row[k] is not None for k, v in spec.items()) or row.get("currency"):
        require(row.get("currency") and re.fullmatch("[A-Z]{3}", row["currency"])
                and row.get("tax_basis"), "currency_and_tax_required")
    if row["data_status"] in {"MISSING", "INVALID"}:
        require(row["reason_code"] and row["next_check_at"] and
                (row["last_success_at"] or row["reason_code"] == "NEVER_OBSERVED"),
                "missing_followup")
    if row["data_status"] == "FINAL" or row["revision"] > 1:
        require(row["approval_id"] and row["approver"] and row["audit_id"]
                and row["approver"] != row["owner"], "review_required")
    if row["revision"] > 1:
        require(row["previous_revision"] == row["revision"] - 1 and row["change_reason"],
                "revision_requires_reason")
    else:
        require(row["previous_revision"] is None, "unexpected_parent")
    if tab == "06":
        require(row["agent_id"] in AGENTS, "unknown_agent")
        if row["direction"] == "RANGE":
            require(row["lower"] is not None and row["upper"] is not None
                    and row["lower"] <= row["upper"], "range_required")
        if row["aggregation"] == "RATIO":
            require(row["numerator_def"] and row["denominator_def"], "components_required")
    if tab in {"07", "08"}:
        require(row["unit"], "unit_required")
        if row["data_status"] in {"MISSING", "INVALID"}:
            require(all(row.get(k) is None for k in ("actual_value", "numerator", "denominator")),
                    "missing_with_value")
    if tab == "13":
        require(row["customer_id"] or row["lead_id"], "pseudonym_required")
    if tab == "16":
        require(row["wbs_id"] != row["parent_id"] and row["wbs_id"] not in row["dependencies"],
                "self_dependency")
    if tab == "25" and row["win_probability"] is not None:
        require(row["probability_basis"], "probability_basis_required")
    return row


def safe_cell(value):
    """Escape spreadsheet formulas only at the text export boundary."""
    if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + value
    return value
