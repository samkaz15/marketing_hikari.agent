"""Reproducible offline smoke run. Names, records, dates and approvals are fictional."""
from contextlib import closing
import json

from .contracts import HQ, Grant, Scope, digest, encode
from .control import Checks, Intent, Simulator
from .ledger import EMS, open_local, verify_audit
from .metrics import client, company, Value, decimal
from .schema import TABS, fields

NOW = "2026-12-01T12:00:00+09:00"
EXPIRY = "2027-01-01T00:00:00+09:00"
A = Scope("demo-client-a", "demo-project-a")
B = Scope("demo-client-b", "demo-project-b")
PERIOD = "2026-11-01"
CHECKS = Checks(contract=True, authority=True, fresh=True, consent=True,
                measured=True, not_suppressed=True, quota=True, audited=True)


def grant(scope=A, agent="PJ-04"):
    columns = set()
    for tab in {"PJ-04": ("07", "08"), "HQ-03": ("06",), "PJ-02": ("04",),
                "HQ-02": ("03",)}.get(agent, ()):
        columns.update(fields(tab, projection=True))
    if agent == "PJ-04":
        columns.update(("input_hash", "previous_hash", "reason", "publication", "source_ids"))
    return Grant(scope, agent, "fixture-" + agent, "verification", EXPIRY,
                 level=1, source_ids=("synthetic",), columns=tuple(sorted(columns)))


def base(access, source):
    return dict(client_id=access.scope.client, project_id=access.scope.project, revision=1,
                owner=access.principal, permission_scope=access.purpose, data_status="FINAL",
                updated_at=NOW, observed_at=NOW, ingested_at=NOW, source_system="FIXTURE",
                source_record_id=source, source_reference="synthetic",
                reporting_timezone="Asia/Tokyo", source_timezone="Asia/Tokyo",
                run_id="demo-run", task_id="demo-task", approver="MANAGER",
                approval_id="approval-" + source, audit_id="audit-" + source)


def definition():
    return dict(**base(grant(HQ, "HQ-03"), "master"), metric_id="CVR", metric_version=1,
                name="Conversion rate", definition="Eligible sessions", formula="RATIO",
                numerator_def="conversions", denominator_def="sessions", unit="ratio",
                grain="DAY", aggregation="RATIO", direction="HIGHER", source_ref="synthetic",
                period_rule="MONTH", threshold_ref="fixture", missing_rule="NA",
                industry_ids=["ALL"], agent_id="PJ-04", target_basis="fixture",
                exclusions="none", window_ref="standard", delay_hours=0, min_sample=1,
                valid_from="2026-01-01")


def daily(day, numerator, denominator, access=None):
    access = access or grant()
    return dict(**base(access, f"day-{day}"), event_date=f"2026-11-{day:02}",
                metric_id="CVR", metric_version=1, subject_id="site", axis_id="organic",
                source_set="synthetic", event_set=f"sample-{day}", maturity="FINAL",
                unit="ratio", numerator=numerator, denominator=denominator)


def reviewed(store, tab, row, access):
    store.review(tab, row, access, NOW, actor="MANAGER", auditor="independent-fixture")
    return store.ingest(tab, row, access, NOW)


def intent(request="example", maximum=8):
    return Intent(A, "API", "mock-account", "mock-resource", request,
                  digest("synthetic-content"), "TOOLS", "offline", "2026-12", maximum)


def simulate():
    with closing(open_local()) as db:
        ems = EMS(db)
        ems.register_project(A, "contract-a")
        admin, analyst = grant(HQ, "HQ-03"), grant()
        for access in (admin, analyst):
            ems.authorize(access)
        reviewed(ems, "06", definition(), admin)
        for row in (daily(1, 1, 10), daily(2, 9, 990)):
            reviewed(ems, "08", row, analyst)
        duplicate = ems.ingest("08", daily(1, 1, 10), analyst, NOW)
        args = (analyst, NOW, PERIOD, "CVR", 1, "organic")
        dates = ["2026-11-01", "2026-11-02"]
        month = ems.close_month(*args, target="0.01", expected_dates=dates)
        again = ems.close_month(*args, target="0.01", expected_dates=dates)
        own = company(revenue=100, cogs=40, sga=10, invoiced=100, receipts=60, payments=35,
                      opening_ar=0, adjustment=0, direct_cost=40, allocated_fixed=10,
                      actual_hours=5, pipeline=[(200, "0.5", "mock-forecast")])
        customer = client(sales=120, cogs=60, variable_cost=45, cash_in=90, cash_out=50,
                          baseline_cf=30, baseline_method="ESTIMATE")
        sim = Simulator(db)
        item = intent()
        for bucket in item.buckets:
            sim.configure(bucket, 100, 70, NOW)
        sim.approve("mock-approval", item, 2, NOW, EXPIRY, actor="MANAGER",
                    reviewer="reviewer", author="author", checks=CHECKS)
        sim.reserve("mock-approval", item, NOW, CHECKS)
        held = sim.balance(item.buckets[0])
        sim.set_stop("all", True, NOW, actor="MANAGER", reason="exercise")
        verify_audit(db)
        return {"mode": "LOCAL_SYNTHETIC", "tabs": len(TABS), "duplicate": duplicate,
                "monthly_cvr": Value(decimal(month["actual_value"])).display(percent=True),
                "monthly_revision": month["revision"], "same_release": month == again,
                "company": own, "client": customer, "while_held_jpy": held,
                "after_stop_jpy": sim.balance(item.buckets[0]),
                "operation": sim._operation(item.key)["status"],
                "audit_events": db.execute("SELECT COUNT(*) FROM audit").fetchone()[0]}


if __name__ == "__main__":
    print(json.dumps(json.loads(encode(simulate())), ensure_ascii=False, indent=2))
