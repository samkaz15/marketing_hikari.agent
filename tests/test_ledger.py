import sqlite3
import unittest
from dataclasses import replace

from hikari.contracts import HQ, Rejected, Scope
from hikari.demo import (A, B, EXPIRY, NOW, PERIOD, base, daily, definition, grant,
                         reviewed, simulate)
from hikari.ledger import EMS, open_local, verify_audit
from hikari.schema import ENUMS, TABS, fields, validate


class Catalog(unittest.TestCase):
    def test_all_31_projection_types_and_required_keys(self):
        self.assertEqual(set(TABS), {f"{i:02}" for i in range(31)})
        samples = dict(I="id", F="reference", T="text", K="CODE", B=False,
                       V=1, C=0, J=-1, N="1", M="12.34", R="0.5", H="2",
                       D="2026-11-01", Z=NOW, L=["example"])
        for tab, spec in TABS.items():
            with self.subTest(tab=tab):
                self.assertTrue(spec["keys"] and spec["inputs"] and spec["derived"])
                self.assertFalse(set(spec["derived"]) & set(spec["inputs"]))
                self.assertTrue(spec["readers"] and spec["owner"])
                record = {k: samples[c] for k, c in fields(tab, True).items() if not c.endswith("?")}
                for k in record.keys() & ENUMS.keys():
                    record[k] = sorted(ENUMS[k])[0]
                record.update(base(grant(), "sample"), currency="JPY", tax_basis="EXCLUSIVE",
                              unit="ratio", period_end="2026-12-01", customer_id="pseudonym",
                              parent_id=None, dependencies=[], direction="HIGHER",
                              aggregation="SUM", agent_id="PJ-04", approval_state="APPROVED")
                data = {k: v for k, v in record.items() if k in fields(tab, True)}
                self.assertEqual(set(validate(tab, data, projection=True)), set(fields(tab, True)))
                for key in spec["keys"]:
                    with self.assertRaises(Rejected):
                        validate(tab, {**data, key: None}, projection=True)

    def test_type_and_null_policy(self):
        for key, val in [("revision", 0), ("min_sample", -1), ("min_sample", True),
                         ("delay_hours", -1), ("source_timezone", "Mars/Planet"),
                         ("direction", "LEFT"), ("valid_to", "2025-01-01"),
                         ("data_status", "ok"), ("approval_id", None),
                         ("industry_ids", ["all", "all"]), ("unit", None)]:
            with self.subTest(key=key), self.assertRaises(Rejected):
                validate("06", dict(definition(), **{key: val}))
        with self.assertRaises(Rejected):
            validate("06", dict(definition(), direction="RANGE"))
        with self.assertRaises(Rejected):
            validate("06", dict(definition(), denominator_def=None))
        for tab in ("00", "07", "21", "23"):
            with self.assertRaisesRegex(Rejected, "read_only"):
                validate(tab, {})


class Ledger(unittest.TestCase):
    def setUp(self):
        self.db = open_local()
        self.addCleanup(self.db.close)
        self.ems = EMS(self.db)
        self.admin = grant(HQ, "HQ-03")
        self.access = grant()
        for scope, contract in [(A, "contract-a"), (B, "contract-b")]:
            self.ems.register_project(scope, contract)
        for access in [self.admin, self.access, grant(B)]:
            self.ems.authorize(access)
        reviewed(self.ems, "06", definition(), self.admin)

    def put(self, row):
        return reviewed(self.ems, "08", row, self.access)

    def close(self):
        return self.ems.close_month(self.access, NOW, PERIOD, "CVR", 1, "organic", target="0.01")

    def test_parent_and_access(self):
        with self.assertRaises(Rejected):
            self.ems.authorize(grant(Scope("other", A.project)))
        with self.assertRaises(Rejected):
            self.ems.register_project(Scope("other", A.project), "contract")
        with self.assertRaises(Rejected):
            self.ems.register_project(A, "other")
        self.put(daily(1, 1, 10))
        self.close()
        for tab in ("07", "08"):
            self.assertEqual(len(self.ems.records(tab, self.access, NOW)), 1)
            self.assertEqual(self.ems.records(tab, grant(B), NOW), [])
            restricted = replace(self.access, source_ids=("other",))
            self.ems.authorize(restricted)
            self.assertEqual(self.ems.records(tab, restricted, NOW), [])
        with self.assertRaisesRegex(Rejected, "wrong_scope"):
            self.ems.ingest("08", daily(2, 2, 10, grant(B)), self.access, NOW)
        foreign = replace(self.access, principal="intruder")
        with self.assertRaises(Rejected):
            self.ems.records("08", foreign, NOW)
        with self.assertRaises(Rejected):
            self.ems.records("08", self.access, EXPIRY)
        self.ems.revoke(self.access)
        with self.assertRaises(Rejected):
            self.ems.records("08", self.access, NOW)

    def test_sales_crm_boundary(self):
        for access, tab in [(grant(HQ, "HQ-10"), "13"), (grant(A, "PJ-10"), "24"),
                            (grant(A, "PJ-10"), "11"), (grant(A, "PJ-08"), "13"),
                            (grant(HQ, "HQ-02"), "04"), (grant(A, "PJ-02"), "03")]:
            self.ems.authorize(access)
            with self.assertRaises(Rejected):
                self.ems.records(tab, access, NOW)

    def test_version_bound_approval_and_formula_protection(self):
        row = daily(1, 1, 10)
        with self.assertRaisesRegex(Rejected, "unverified_approval"):
            self.ems.ingest("08", row, self.access, NOW)
        with self.assertRaises(Rejected):
            self.ems.review("08", row, self.access, NOW, actor="MANAGER", auditor=row["owner"])
        self.ems.review("08", row, self.access, NOW, actor="MANAGER", auditor="audit")
        for change in [dict(numerator=8), dict(approval_id="different"), dict(actual_value=100),
                       dict(duplicate_flag=False), dict(unknown="unexpected")]:
            with self.assertRaises(Rejected):
                self.ems.ingest("08", dict(row, **change), self.access, NOW)
        self.assertEqual(self.ems.records("08", self.access, NOW), [])
        self.ems.ingest("08", row, self.access, NOW)
        stored = self.ems.records("08", self.access, NOW)[0]
        self.assertEqual(stored["actual_value"], "0.1")
        self.assertNotIn("unexpected", str([tuple(r) for r in self.db.execute("SELECT * FROM quarantined")]))

    def test_duplicate_conflict_and_correction(self):
        first = dict(daily(1, 1, 10), data_status="PRELIMINARY", approval_id=None,
                     audit_id=None, approver=None)
        self.ems.ingest("08", first, self.access, NOW)
        self.put(daily(2, 9, 990))
        again = dict(first, run_id="next-run")
        self.assertEqual(self.ems.ingest("08", again, self.access, NOW), "DUPLICATE")
        with self.assertRaisesRegex(Rejected, "conflicting_revision"):
            self.ems.ingest("08", dict(first, numerator=8), self.access, NOW)
        with self.assertRaisesRegex(Rejected, "source_key_conflict"):
            self.ems.ingest("08", dict(first, event_date="2026-11-03"), self.access, NOW)
        before = self.close()
        self.assertEqual(before["actual_value"], "0.01")
        self.assertEqual(before["data_status"], "PRELIMINARY")
        self.assertEqual(self.close(), before)
        changed = dict(daily(1, 2, 10), revision=2, previous_revision=1, change_reason="late")
        self.put(changed)
        after = self.close()
        self.assertEqual((after["revision"], after["actual_value"], after["data_status"]),
                         (2, "0.011", "FINAL"))
        self.assertEqual(after["previous_hash"], before["input_hash"])
        self.assertEqual(len(self.ems.records("08", self.access, NOW)), 2)
        self.put(daily(3, 1, 200))
        self.assertEqual(self.close()["revision"], 3)
        self.assertEqual(self.db.execute("SELECT count(*) FROM monthly").fetchone()[0], 3)
        self.assertEqual(self.db.execute("SELECT count(*) FROM records WHERE tab='08'").fetchone()[0], 4)

    def test_unknown_definition_and_breaking_change(self):
        with self.assertRaisesRegex(Rejected, "unregistered_metric"):
            self.put(dict(daily(1, 1, 10), metric_version=3))
        with self.assertRaisesRegex(Rejected, "wrong_unit"):
            self.put(dict(daily(2, 1, 10), unit="money"))
        with self.assertRaisesRegex(Rejected, "overlapping_definition"):
            reviewed(self.ems, "06", dict(definition(), metric_version=2, source_record_id="v2",
                     approval_id="app2", audit_id="test2"), self.admin)
        self.assertEqual(len(self.ems.records("06", self.admin, NOW)), 1)

    def test_comparable_month_and_revised_history(self):
        self.put(daily(1, 1, 10))
        original = self.close()
        self.assertIsNone(original["mom"])
        self.assertIsNone(original["yoy"])
        october = "2026-10-01"
        def reclose():
            return self.ems.close_month(self.access, NOW, october, "CVR", 1, "organic")
        self.put(dict(daily(2, 1, 20), event_date=october))
        reclose()
        updated = self.close()
        self.assertEqual((updated["previous_month"], updated["mom"]), ("0.05", "0.05"))
        self.assertEqual(updated["revision"], 2)
        self.assertEqual(updated["daily_manifest"], original["daily_manifest"])
        self.assertEqual(self.close(), updated)
        self.put(dict(daily(3, 2, 20), event_date="2026-10-02"))
        reclose()
        self.assertEqual(self.close()["mom"], "0.025")

    def test_previous_year_requires_matching_measurement_basis(self):
        prior = "2026-01-01"
        current = "2027-01-01"
        today = "2027-02-01T00:00:00+09:00"
        access = replace(self.access, expires="2027-03-01T00:00:00+09:00")
        self.ems.authorize(access)
        for axis, old_channel in (("organic", None), ("mixed", "other")):
            for period, num, channel in ((prior, 3, old_channel), (current, 2, None)):
                key = axis + period
                row = dict(daily(1, num, 20), event_date=period, channel_id=channel,
                           observed_at=today, updated_at=today, ingested_at=today,
                           axis_id=axis, source_record_id=key, event_set=key,
                           approval_id="review-" + key, audit_id="audit-" + key)
                self.ems.review("08", row, access, today, actor="MANAGER", auditor="audit")
                self.ems.ingest("08", row, access, today)
                result = self.ems.close_month(access, today, period, "CVR", 1, axis)
            expected = ("0.15", "-0.05") if axis == "organic" else (None, None)
            self.assertEqual((result["previous_year"], result["yoy"]), expected)

    def test_missing_is_never_zero(self):
        missing = dict(daily(1, None, None), data_status="MISSING",
                       approval_id=None, approver=None, audit_id=None)
        with self.assertRaises(Rejected):
            self.ems.ingest("08", missing, self.access, NOW)
        self.ems.ingest("08", dict(missing, reason_code="NEVER_OBSERVED",
                                     next_check_at=EXPIRY), self.access, NOW)
        self.assertEqual(self.close()["reason"], "INCOMPLETE")
        self.assertIsNone(self.close()["actual_value"])

    def test_column_filter_and_restricted_aggregation(self):
        self.put(daily(1, 1, 10))
        self.close()
        narrow = replace(self.access, columns=("metric_id",))
        self.ems.authorize(narrow)
        for tab in ("07", "08"):
            self.assertEqual(self.ems.records(tab, narrow, NOW), [{"metric_id": "CVR"}])
        with self.assertRaisesRegex(Rejected, "incomplete_aggregation_access"):
            self.ems.close_month(narrow, NOW, PERIOD, "CVR", 1, "organic")

    def test_unreviewed_approval_fields_and_cross_purpose_correction(self):
        row = daily(1, 1, 10)
        with self.assertRaisesRegex(Rejected, "unverified_approval"):
            self.ems.ingest("08", dict(row, data_status="PRELIMINARY"), self.access, NOW)
        self.put(row)
        other = replace(self.access, purpose="restricted")
        self.ems.authorize(other)
        changed = dict(row, permission_scope=other.purpose, revision=2, previous_revision=1,
                       change_reason="late", approval_id="app-2", audit_id="audit-2")
        with self.assertRaisesRegex(Rejected, "foreign_revision"):
            reviewed(self.ems, "08", changed, other)
        self.assertEqual(self.ems.records("08", other, NOW), [])
        self.assertEqual(self.ems.records("08", self.access, NOW)[0]["revision"], 1)

    def test_both_finance_tabs(self):
        own, customer = grant(HQ, "HQ-02"), grant(A, "PJ-02")
        self.ems.authorize(own)
        self.ems.authorize(customer)
        r = {**base(own, "own"), "client_id": A.client, "project_id": A.project}
        r.update(reporting_month=PERIOD, ledger_scope="COMPANY", cost_item_id="service",
                 currency="JPY", tax_basis="EXCLUSIVE", revenue=100, cogs=40, sga=10,
                 invoiced=100, receipts=60, payments=35, opening_ar=0, adjustment=0,
                 direct_cost=40, allocated_fixed=10, actual_hours=5, allocation_ref="v1")
        reviewed(self.ems, "03", r, own)
        r = dict(base(customer, "client"), reporting_month=PERIOD, basis_id="b",
                 currency="JPY", tax_basis="EXCLUSIVE", cash_in=90, cash_out=50,
                 baseline_cf=30, baseline_method="ESTIMATE", accounting_scope="scope",
                 settlement_state="FINAL")
        reviewed(self.ems, "04", r, customer)
        self.assertEqual(self.ems.records("03", own, NOW)[0]["cash_flow"], "25")
        self.assertEqual(self.ems.records("04", customer, NOW)[0]["incremental_cf"], "10")
        with self.assertRaises(Rejected):
            self.ems.ingest("04", dict(r, currency=None), customer, NOW)

    def test_append_only_and_audit(self):
        self.put(daily(1, 1, 20))
        self.close()
        for table in ("audit", "records", "monthly"):
            with self.assertRaises(sqlite3.IntegrityError):
                self.db.execute(f"DELETE FROM {table}")
        self.assertEqual(len(verify_audit(self.db)), 64)

    def test_repeatable_end_to_end(self):
        self.assertEqual(simulate(), simulate())
        self.assertEqual(simulate()["monthly_cvr"], "1.00%")
