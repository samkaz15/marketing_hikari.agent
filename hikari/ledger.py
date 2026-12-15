"""Local SQLite record log. Only the trusted test host creates grants or master references."""
import sqlite3
from contextlib import contextmanager
from datetime import timedelta
from decimal import Decimal

from .contracts import (HQ, Rejected, Scope, decode, digest, encode, identifier,
                        iso_date, require, timestamp)
from .metrics import AXES, aggregate, client, company, divide
from .schema import HQ_ONLY, SHARED_TYPES, TABS, fields, validate

DDL = """
CREATE TABLE IF NOT EXISTS closed_projects(project TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS projects(
 project TEXT PRIMARY KEY, client TEXT NOT NULL, contract TEXT NOT NULL,
 UNIQUE(client,project));
CREATE TABLE IF NOT EXISTS grants(
 grant_hash TEXT PRIMARY KEY, active INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS reviewed(
 approval TEXT PRIMARY KEY, binding TEXT NOT NULL UNIQUE, audit_id TEXT NOT NULL UNIQUE);
CREATE TABLE IF NOT EXISTS records(
 client TEXT NOT NULL, project TEXT NOT NULL, tab TEXT NOT NULL, record_key TEXT NOT NULL,
 revision INTEGER NOT NULL, source_key TEXT NOT NULL, fingerprint TEXT NOT NULL,
 payload TEXT NOT NULL, PRIMARY KEY(client,project,tab,record_key,revision),
 UNIQUE(client,project,tab,source_key,revision));
CREATE VIEW IF NOT EXISTS current_records AS
 SELECT r.* FROM records r WHERE NOT EXISTS
 (SELECT 1 FROM records n WHERE n.client=r.client AND n.project=r.project AND n.tab=r.tab
  AND n.record_key=r.record_key AND n.revision>r.revision);
CREATE TABLE IF NOT EXISTS quarantined(
 id INTEGER PRIMARY KEY, tab TEXT NOT NULL, fingerprint TEXT NOT NULL, reason TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS monthly(
 client TEXT NOT NULL, project TEXT NOT NULL, series TEXT NOT NULL, version INTEGER NOT NULL,
 input_hash TEXT NOT NULL, payload TEXT NOT NULL, PRIMARY KEY(client,project,series,version));
CREATE TABLE IF NOT EXISTS audit(
 sequence INTEGER PRIMARY KEY, kind TEXT NOT NULL, recorded_at TEXT NOT NULL,
 fingerprint TEXT NOT NULL, prior TEXT NOT NULL, signature TEXT NOT NULL);
"""
# Only owner roles can write drafts. Synthetic 00/07/21/23 are never input forms.
WRITERS = {
    "01": {"HQ-07"}, "02": {"HQ-07"}, "03": {"HQ-02"}, "04": {"PJ-02"},
    "05": {"PJ-05"}, "06": {"HQ-03"}, "08": {"PJ-04"}, "09": {"PJ-06"},
    "10": {"PJ-07"}, "11": {"PJ-08"}, "12": {"PJ-09"}, "13": {"PJ-10"},
    "14": {"PJ-03"}, "15": {"PJ-11"}, "16": {"PJ-12", "HQ-07"}, "17": {"HQ-07"},
    "18": {"PJ-12", "HQ-07"}, "19": {"HQ-09", "PJ-07", "PJ-09", "PJ-06", "PJ-08"},
    "20": {"PJ-14", "HQ-09"}, "22": {"HQ-01", "HQ-07", "PJ-01", "PJ-12"},
    "24": {"HQ-10"}, "25": {"HQ-10", "HQ-02"}, "26": {"HQ-10"}, "27": {"HQ-10"},
    "28": {"HQ-10", "HQ-09"}, "29": {"HQ-05"}, "30": {"HQ-10", "HQ-08"},
}


def open_local(path=":memory:"):
    db = sqlite3.connect(str(path), isolation_level=None, timeout=5)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    db.executescript(DDL)
    for table in ("records", "monthly", "audit"):
        for action in ("UPDATE", "DELETE"):
            db.execute(f"""CREATE TRIGGER IF NOT EXISTS protect_{table}_{action}
                        BEFORE {action} ON {table}
                        BEGIN SELECT RAISE(ABORT,'append_only'); END""")
    return db


@contextmanager
def transaction(db):
    db.execute("BEGIN IMMEDIATE")
    try:
        yield
        db.commit()
    except BaseException:
        db.rollback()
        raise


def audit(db, kind, now, fingerprint):
    timestamp(now)
    last = db.execute("SELECT signature FROM audit ORDER BY sequence DESC LIMIT 1").fetchone()
    prior = last[0] if last else "0" * 64
    sig = digest([prior, kind, now, fingerprint])
    db.execute("INSERT INTO audit(kind,recorded_at,fingerprint,prior,signature) VALUES(?,?,?,?,?)",
               (kind, now, fingerprint, prior, sig))


def verify_audit(db):
    previous = "0" * 64
    for index, row in enumerate(db.execute("SELECT * FROM audit ORDER BY sequence"), 1):
        expected = digest([previous, row["kind"], row["recorded_at"], row["fingerprint"]])
        require((row["sequence"], row["prior"], row["signature"]) == (index, previous, expected),
                "audit_integrity")
        previous = expected
    return previous


def _token(grant):
    return digest([grant.authority(), grant.source_ids, grant.columns])


class EMS:
    def __init__(self, db):
        self.db = db

    def register_project(self, scope, contract):
        """Atomic synthetic parent references before importing the master records."""
        require(scope != HQ, "reserved_scope")
        identifier(contract)
        with transaction(self.db):
            self.db.execute("INSERT OR IGNORE INTO projects VALUES(?,?,?)",
                            (scope.project, scope.client, contract))
            self._project(scope, contract)

    def _project(self, scope, contract=None):
        require(not self.db.execute("SELECT 1 FROM closed_projects WHERE project=?",
                                    (scope.project,)).fetchone(), "project_closed")
        row = self.db.execute("SELECT contract FROM projects WHERE client=? AND project=?",
                              scope.pair).fetchone()
        require(row and (contract is None or contract == row[0]), "unregistered_parent")

    def authorize(self, grant):
        """Trusted host action. Never invoked from an imported message or field."""
        if grant.scope != HQ:
            self._project(grant.scope)
        self.db.execute("INSERT OR IGNORE INTO grants VALUES(?,1)", (_token(grant),))

    def revoke(self, grant):
        self.db.execute("UPDATE grants SET active=0 WHERE grant_hash=?", (_token(grant),))

    def _access(self, tab, grant, now, write=False):
        if grant.scope != HQ:
            self._project(grant.scope)
        require(tab in TABS, "unknown_tab")
        require(self.db.execute("SELECT 1 FROM grants WHERE grant_hash=? AND active=1",
                                (_token(grant),)).fetchone()
                and grant.level >= 1 and timestamp(now) < timestamp(grant.expires), "inactive_grant")
        require(tab in SHARED_TYPES or (tab in HQ_ONLY) == (grant.scope == HQ), "wrong_ledger")
        allowed = grant.agent in WRITERS.get(tab, set())
        if not write:
            allowed |= grant.agent in {"HQ-08", "PJ-13"} or (
                tab == "07" and grant.agent in {"PJ-04", "PJ-11"})
        require(allowed, "forbidden_tab")

    def _active(self, scope, tab):
        rows = self.db.execute("""SELECT payload FROM current_records
            WHERE client=? AND project=? AND tab=? ORDER BY record_key""", (*scope.pair, tab))
        return [decode(row[0]) for row in rows]

    def records(self, tab, grant, now):
        self._access(tab, grant, now)
        require(grant.columns, "no_read_columns")
        return [self._project_columns(r, grant) for r in self._scoped_records(tab, grant)]

    @staticmethod
    def _project_columns(row, grant):
        return {k: row[k] for k in grant.columns if k in row}

    def _scoped_records(self, tab, grant):
        if tab == "07":
            records = self.db.execute("""SELECT m.payload FROM monthly m WHERE client=? AND project=?
                AND version=(SELECT MAX(version) FROM monthly n WHERE n.client=m.client
                AND n.project=m.project AND n.series=m.series) ORDER BY m.series""", grant.scope.pair)
            return [row for row in (decode(r[0]) for r in records)
                    if row["permission_scope"] == grant.purpose and
                    tuple(row["source_ids"]) == grant.source_ids]
        return [r for r in self._active(grant.scope, tab)
                if r["permission_scope"] == grant.purpose and r["source_reference"] in grant.source_ids]

    @staticmethod
    def _binding(tab, row, grant):
        content = {k: v for k, v in row.items()
                   if k not in {"run_id", "task_id", "ingested_at", "updated_at"}}
        return digest([tab, _token(grant), content])

    def review(self, tab, source, grant, now, *, actor, auditor):
        """Simulate an independent host review for this exact immutable input."""
        identifier(auditor)
        require(actor == "MANAGER" and source.get("approver") == actor
                and len({actor, auditor, grant.principal}) == 3, "independent_review_required")
        with transaction(self.db):
            self._access(tab, grant, now, write=True)
            row = validate(tab, source)
            self._check_refs(tab, row, grant)
            require(row["approval_id"] and row["audit_id"], "review_required")
            binding = self._binding(tab, row, grant)
            self.db.execute("INSERT INTO reviewed VALUES(?,?,?)",
                            (row["approval_id"], binding, row["audit_id"]))
            audit(self.db, "REVIEWED", now, digest([auditor, actor, binding]))

    def _definition(self, row):
        matches = [d for d in self._active(HQ, "06") if d["metric_id"] == row["metric_id"]
                   and d["metric_version"] == row["metric_version"] and d["data_status"] == "FINAL"]
        require(len(matches) == 1, "unregistered_metric")
        return matches[0]

    def _check_refs(self, tab, row, grant):
        if tab not in {"01", "02", "03", "17"}:
            require((row["client_id"], row["project_id"]) == grant.scope.pair, "wrong_scope")
        elif tab == "01":
            require(row["project_id"] == "HQ" and row["client_id"] != "HQ", "wrong_master_scope")
        else:
            self._project(Scope(row["client_id"], row["project_id"]), row.get("contract_id"))
        if tab == "02":
            require(any(r["client_id"] == row["client_id"] for r in self._active(HQ, "01")),
                    "unregistered_client")
            require(any(r["metric_id"] == row["kgi_id"] and r["data_status"] == "FINAL"
                        for r in self._active(HQ, "06")), "unregistered_metric")
        if tab == "18" and grant.scope != HQ:
            self._project(grant.scope, row["contract_id"])
        if tab in {"05", "08", "15"}:
            definition = self._definition(row)
            require(definition["unit"] == row["unit"], "wrong_unit")
            if tab == "08":
                day = row["event_date"]
                require(definition["valid_from"] <= day and
                        (not definition["valid_to"] or day < definition["valid_to"]),
                        "outside_definition")
        if tab in {"25", "26", "27"} and row.get("lead_id"):
            require(any(r["lead_id"] == row["lead_id"] for r in self._active(HQ, "24")),
                    "unregistered_lead")
        if tab in {"26", "29"} and (row.get("template_id") or row.get("template_version")):
            require(any((r["template_id"], r["template_version"]) ==
                        (row["template_id"], row["template_version"]) for r in self._active(HQ, "28")),
                    "unregistered_template")
        if tab == "06":
            for prior in self._active(HQ, "06"):
                if prior["metric_id"] == row["metric_id"] and prior["metric_version"] != row["metric_version"]:
                    require((prior["valid_to"] and prior["valid_to"] <= row["valid_from"]) or
                            (row["valid_to"] and row["valid_to"] <= prior["valid_from"]),
                            "overlapping_definition")

    def _compute(self, tab, row):
        if tab == "03":
            keys = ("revenue", "cogs", "sga", "invoiced", "receipts", "payments", "opening_ar",
                    "adjustment", "direct_cost", "allocated_fixed", "actual_hours")
            values = company(**{k: row[k] for k in keys})
            values.pop("expected_revenue")
            return values
        if tab == "04":
            keys = ("sales", "cogs", "variable_cost", "cash_in", "cash_out",
                    "baseline_cf", "baseline_method", "settlement_state")
            return client(**{k: row[k] for k in keys})
        if tab == "08":
            definition = self._definition(row)
            missing = row["data_status"] in {"MISSING", "INVALID"}
            if definition["aggregation"] == "RATIO" and not missing:
                require(row["numerator"] is not None and row["denominator"] is not None,
                        "missing_components")
                val = divide(row["numerator"], row["denominator"],
                             1000 if row["metric_id"] == "CPM" else 1)
                return dict(actual_value=val.amount, reason_code=val.reason,
                            missing_flag=val.amount is None, duplicate_flag=False,
                            aggregation_state="DAILY")
            if not missing:
                require(row["actual_value"] is not None, "missing_value")
            return dict(missing_flag=missing, duplicate_flag=False, aggregation_state="DAILY")
        return {}

    def ingest(self, tab, source, grant, now):
        """Rejected rows leave a reason and digest, never the untrusted text."""
        try:
            with transaction(self.db):
                self._access(tab, grant, now, write=True)
                allowed = {"actual_value", "numerator", "denominator"} if tab == "08" else set()
                require(type(source) is dict and not (source.keys() &
                        (TABS[tab]["derived"].keys() - allowed)), "protected_field")
                row = validate(tab, source)
                require(row["owner"] == grant.principal and row["permission_scope"] == grant.purpose
                        and row["source_reference"] in grant.source_ids, "unapproved_source")
                require(timestamp(row["updated_at"]) <= timestamp(now), "future_update")
                self._check_refs(tab, row, grant)
                if (row["data_status"] == "FINAL" or row["revision"] > 1 or
                        any(row[k] is not None for k in ("approver", "approval_id", "audit_id"))):
                    require(self.db.execute("""SELECT 1 FROM reviewed WHERE approval=?
                            AND binding=? AND audit_id=?""",
                            (row["approval_id"], self._binding(tab, row, grant),
                             row["audit_id"])).fetchone(), "unverified_approval")
                if tab == "08" and self._definition(row)["aggregation"] == "RATIO":
                    require("actual_value" not in source, "protected_field")
                row.update(self._compute(tab, row))
                key = digest([row[k] for k in TABS[tab]["keys"]])
                source_key = digest([row[k] for k in ("client_id", "project_id", "source_system",
                                                       "source_record_id")])
                content = {k: v for k, v in row.items()
                           if k not in {"run_id", "task_id", "ingested_at", "updated_at"}}
                fp = digest(content)
                prefix = (*grant.scope.pair, tab)
                existing = self.db.execute("""SELECT * FROM current_records
                    WHERE client=? AND project=? AND tab=? AND (record_key=? OR source_key=?)""",
                    (*prefix, key, source_key)).fetchall()
                if existing:
                    last = existing[0]
                    require(len(existing) == 1 and last["record_key"] == key and
                            last["source_key"] == source_key, "source_key_conflict")
                    if fp == last["fingerprint"]:
                        audit(self.db, "DUPLICATE", now, fp)
                        return "DUPLICATE"
                    require(row["revision"] == last["revision"] + 1, "conflicting_revision")
                    old = decode(last["payload"])
                    require(old["permission_scope"] == grant.purpose and
                            old["source_reference"] == row["source_reference"], "foreign_revision")
                    require(old["approval_id"] != row["approval_id"], "stale_approval")
                    if tab == "06":
                        require(all(old[k] == row[k] for k in TABS[tab]["inputs"]
                                    if k != "valid_to"), "new_metric_version_required")
                else:
                    require(row["revision"] == 1, "orphan_revision")
                self.db.execute("INSERT INTO records VALUES(?,?,?,?,?,?,?,?)",
                                (*prefix, key, row["revision"], source_key, fp, encode(row)))
                audit(self.db, "IMPORTED", now, fp)
            return "IMPORTED"
        except Rejected as err:
            try:
                fingerprint = digest(source)
            except (ValueError, TypeError):
                fingerprint = digest("invalid")
            with transaction(self.db):
                self.db.execute("INSERT INTO quarantined(tab,fingerprint,reason) VALUES(?,?,?)",
                                (tab if tab in TABS else "unknown", fingerprint, str(err)))
                audit(self.db, "REJECTED", now, fingerprint)
            raise

    def _latest_month(self, grant, series):
        return self.db.execute("""SELECT * FROM monthly WHERE client=? AND project=?
            AND series=? ORDER BY version DESC LIMIT 1""", (*grant.scope.pair, series)).fetchone()

    def _comparisons(self, grant, series, row, result):
        start = iso_date(series[0])
        require(start.year > 1, "unsupported_year")
        prior_month = (start - timedelta(days=1)).replace(day=1)
        prior_year = start.replace(year=start.year - 1)
        axes = {key: row.get(key) for key in AXES}
        result.update(axes)
        refs = []
        for day, field, gap in ((prior_month, "previous_month", "mom"),
                                (prior_year, "previous_year", "yoy")):
            prior_series = (day.isoformat(), *series[1:])
            key = digest([prior_series, grant.purpose, grant.source_ids])
            record = self._latest_month(grant, key)
            prior = decode(record["payload"]) if record else None
            comparable = prior and all(prior.get(k) == v for k, v in axes.items())
            before = prior["actual_value"] if comparable else None
            result[field] = Decimal(before) if before is not None else None
            actual = result["actual_value"]
            result[gap] = actual - result[field] if actual is not None and before is not None else None
            refs.append(record["input_hash"] if comparable else None)
        result["daily_manifest"] = result["input_hash"]
        result["comparison_ref"] = digest(refs) if any(refs) else None
        result["input_hash"] = digest([result["daily_manifest"], refs])

    def close_month(self, grant, now, month, metric_id, version, axis, *, target=None,
                    expected_dates=None):
        """Materialize one 07 series atomically from 08, preserving all previous versions."""
        with transaction(self.db):
            self._access("08", grant, now, write=True)
            require(fields("08", projection=True).keys() <= set(grant.columns),
                    "incomplete_aggregation_access")
            series = (month, metric_id, version, axis)
            rows = [r for r in self._scoped_records("08", grant)
                    if (r["event_date"][:7] + "-01", r["metric_id"], r["metric_version"],
                        r["axis_id"]) == series]
            require(rows, "no_rows")
            definition = self._definition(rows[0])
            result = aggregate(rows, month, definition, target, expected_dates=expected_dates)
            self._comparisons(grant, series, rows[0], result)
            key = digest([series, grant.purpose, grant.source_ids])
            previous = self._latest_month(grant, key)
            if previous and previous["input_hash"] == result["input_hash"]:
                return self._project_columns(decode(previous["payload"]), grant)
            revision = previous["version"] + 1 if previous else 1
            result.update(client_id=grant.scope.client, project_id=grant.scope.project,
                          reporting_month=month, metric_id=metric_id, metric_version=version,
                          axis_id=axis, revision=revision, target_value=target, updated_at=now,
                          previous_hash=previous["input_hash"] if previous else None,
                          permission_scope=grant.purpose, source_ids=grant.source_ids,
                          publication="INTERNAL_REVIEW")
            self.db.execute("INSERT INTO monthly VALUES(?,?,?,?,?,?)",
                            (*grant.scope.pair, key, revision, result["input_hash"], encode(result)))
            audit(self.db, "MONTHLY_CANDIDATE", now, digest(result))
            return self._project_columns(decode(encode(result)), grant)
