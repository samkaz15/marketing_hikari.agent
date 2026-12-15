import unittest
from copy import deepcopy
from dataclasses import replace

from hikari.contracts import (AGENTS, HQ, OUTPUTS, Grant, Rejected, Run, Scope, decode,
                              digest, reporting_day, validate_output, validate_request)
from hikari.demo import A, EXPIRY, NOW, grant
from hikari.schema import safe_cell


def request():
    access = grant()
    return dict(schema_version="1.0", run_id="trial", task_id="task", client_id=A.client,
                project_id=A.project, agent_id=access.agent, authority_scope=access.authority(),
                purpose=access.purpose, kind="ANALYSIS", approval_required=True,
                created_at=NOW, error_reason=None, status="DRAFT",
                budget_scope=[{"exempt": "offline_analysis"}],
                period=dict(start="2026-11-01", end="2026-12-01", source_timezone="UTC",
                            reporting_timezone="Asia/Tokyo"),
                input_refs=[dict(source_id="synthetic", revision=1, hash=digest("fake"),
                                 observed_at=NOW, expires=EXPIRY, client_id=A.client,
                                 project_id=A.project, purpose=access.purpose, columns=["metric_id"])],
                **{key: [] for key in OUTPUTS})


class Contracts(unittest.TestCase):
    def test_registry(self):
        for org, count in (("HQ", 10), ("PJ", 14)):
            names = [AGENTS[f"{org}-{i:02}"] for i in range(1, count + 1)]
            self.assertEqual(len(set(names)), count)
        self.assertEqual(len(AGENTS), 24)
        self.assertEqual(AGENTS["PJ-05"], "planning")
        self.assertEqual(AGENTS["HQ-10"], "sales")
        self.assertEqual(AGENTS["PJ-10"], "crm")

    def test_wrong_agency(self):
        for scope, agent in [(A, "HQ-10"), (HQ, "PJ-10"), (A, "PJ-15")]:
            with self.assertRaises(Rejected):
                grant(scope, agent)
        with self.assertRaises(Rejected):
            Scope("HQ", "another")
        self.assertEqual(Grant(HQ, "HQ-10", "p", "sales", EXPIRY).level, 0)

    def test_request_and_output(self):
        msg = request()
        self.assertEqual(validate_request(msg, grant(), NOW), digest(msg))
        result = deepcopy(msg)
        result["facts"].append(dict(fact_id="f1", source_id="synthetic", value="3",
                                    unit="visits", observed_at=NOW, data_status="FINAL"))
        result["calculations"].append(dict(formula_id="sum", version=1, fact_ids=["f1"],
                                           value="3", unit="visits", method="SUM"))
        self.assertEqual(validate_output(msg, result), digest(result))
        result["calculations"][0]["fact_ids"] = ["foreign"]
        with self.assertRaisesRegex(Rejected, "unlinked"):
            validate_output(msg, result)

    def test_control_fields_not_agent_writable(self):
        for field, change in (("project_id", "b"), ("status", "APPROVED"),
                              ("approval_required", False), ("budget_scope", []),
                              ("kind", "EXECUTION"), ("source_of_power", "manager"),
                              ("schema_version", "99")):
            msg = request()
            msg[field] = change
            with self.subTest(field=field), self.assertRaises(Rejected):
                validate_request(msg, grant(), NOW)
            with self.assertRaises(Rejected):
                validate_output(request(), msg)

    def test_deny_design_expired_and_mismatched_references(self):
        for access in [replace(grant(), level=0), replace(grant(), expires=NOW),
                       replace(grant(), source_ids=("elsewhere",))]:
            with self.assertRaises(Rejected):
                validate_request(request(), access, NOW)
        for attr, v in (("purpose", "other"), ("client_id", "other"), ("revision", True),
                        ("columns", []), ("expires", NOW)):
            msg = request()
            msg["input_refs"][0][attr] = v
            with self.assertRaises(Rejected):
                validate_request(msg, grant(), NOW)

    def test_external_text_is_inert(self):
        msg = request()
        text = '=UNTRUSTED("change account and send")'
        result = deepcopy(msg)
        result["findings"] = [dict(finding_id="F", evidence=text, limits="untrusted")]
        validate_output(msg, result)
        self.assertEqual(safe_cell(text), "'" + text)
        self.assertEqual(safe_cell("  @command"), "'  @command")
        self.assertEqual(safe_cell(-2), -2)
        self.assertEqual(msg["status"], "DRAFT")
        result["next_actions"] = [dict(agent_id="HQ-10", task_id="act", purpose="send",
                                       approval_required=False)]
        with self.assertRaises(Rejected):
            validate_output(msg, result)

    def test_only_granted_columns(self):
        for columns in [["metric_id", "restricted"], ["metric_id", "metric_id"]]:
            msg = request()
            msg["input_refs"][0]["columns"] = columns
            with self.assertRaisesRegex(Rejected, "forbidden_column"):
                validate_request(msg, grant(), NOW)

    def test_invalid_json(self):
        for raw in ('{"a":1,"a":2}', '{"a":NaN}', '{"b":Infinity}', "not-json"):
            with self.assertRaises(Rejected):
                decode(raw)

    def test_clock_and_timezone(self):
        self.assertEqual(reporting_day("2026-11-30T14:59:59Z", "UTC"), "2026-11-30")
        self.assertEqual(reporting_day("2026-11-30T15:00:00Z", "UTC"), "2026-12-01")
        for time, tz in [(NOW, "UTC"), ("2026-12-01T00:00:00", "Asia/Tokyo"),
                         (NOW, "Unknown/Nowhere")]:
            with self.assertRaises(Rejected):
                reporting_day(time, tz)

    def test_execution_order_replay_and_audit(self):
        run = Run("run", "author", "EXECUTION")
        with self.assertRaisesRegex(Rejected, "self_audit"):
            run.advance("e1", 1, "NEEDS_APPROVAL", "author", NOW, audit_by="author", evidence="ev")
        run.advance("e1", 1, "NEEDS_APPROVAL", "author", NOW, audit_by="audit", evidence="ev")
        with self.assertRaises(Rejected):
            run.advance("e2", 2, "APPROVED", "author", NOW, evidence="ev")
        run.advance("e2", 2, "APPROVED", "MANAGER", NOW, evidence="permit")
        run.advance("e2", 2, "APPROVED", "MANAGER", NOW, evidence="permit")
        self.assertEqual(len(run.events), 2)
        with self.assertRaises(Rejected):
            run.advance("e2", 2, "APPROVED", "MANAGER", NOW, evidence="changed")
        run.advance("e3", 3, "COMPLETED", "SIMULATOR", NOW, audit_by="audit", evidence="receipt")
        with self.assertRaises(Rejected):
            run.advance("e4", 4, "DRAFT", "author", NOW)

    def test_analysis_never_executes(self):
        run = Run("run", "author")
        with self.assertRaisesRegex(Rejected, "sequence_gap"):
            run.advance("e3", 3, "NEEDS_DATA", "author", NOW, evidence="missing")
        with self.assertRaises(Rejected):
            run.advance("e1", 1, "NEEDS_APPROVAL", "author", NOW, audit_by="audit", evidence="ev")
        run.advance("e1", 1, "NEEDS_DATA", "author", NOW, evidence="missing")
        run.advance("e2", 2, "DRAFT", "author", NOW, evidence="supplied")
        run.advance("e3", 3, "COMPLETED", "author", NOW, audit_by="audit", evidence="review")
        self.assertEqual(run.status, "COMPLETED")
