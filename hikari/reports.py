"""Immutable monthly manifests, explicitly projected client views and local reporting."""
from html import escape
from decimal import Decimal
from datetime import timedelta

from .contracts import (HQ, digest, require, identifier, iso_date, encode, decode,
                        timestamp, decimal)
from .ledger import audit, transaction, verify_audit
from .schema import TABS
from .metrics import divide

PERIODS = {"DR","WR","MBR"}


def frame(scope, month, tab, values, *, revision=1, missing=None):
    require(tab in TABS and iso_date(month).day==1 and type(revision) is int and revision>0,
            "frame_key")
    require(isinstance(values,dict) and bool(values) != bool(missing),"empty_projection")
    return dict(client=scope.client, project=scope.project, month=month, tab=tab, revision=revision,
                values=values,missing=missing,schema=digest(TABS[tab]))


def manifest(scope, month, frames):
    require(scope!=HQ and frames.keys()==TABS.keys(), "incomplete_month")
    for key,f in frames.items():
        require(f == frame(scope,month,key,f["values"],revision=f["revision"],missing=f["missing"]),
                "mixed_release")
        values=f["values"]
        owner=HQ if key=="06" else scope
        require(values.get("client_id",owner.client)==owner.client and
                values.get("project_id",owner.project)==owner.project and
                values.get("reporting_month",month)==month,"foreign_projection")
    return digest(frames)


class Releases:
    def __init__(self, db):
        self.db=db
        db.executescript("""
          CREATE TABLE IF NOT EXISTS releases(client TEXT, project TEXT, month TEXT,
            revision INTEGER, signature TEXT, payload TEXT, PRIMARY KEY(client,project,month,revision));
          CREATE TRIGGER IF NOT EXISTS lock_releases BEFORE UPDATE ON releases
            BEGIN SELECT RAISE(ABORT,'immutable_release'); END;
          CREATE TRIGGER IF NOT EXISTS keep_releases BEFORE DELETE ON releases
            BEGIN SELECT RAISE(ABORT,'immutable_release'); END;""")

    def latest(self, scope, month):
        row=self.db.execute("""SELECT payload,signature FROM releases WHERE client=? AND project=?
            AND month=? ORDER BY revision DESC LIMIT 1""",(*scope.pair,month)).fetchone()
        if not row:
            return None
        data=decode(row["payload"])
        require(digest(data)==row["signature"],"release_integrity")
        return data

    def publish(self, scope, month, frames, now, *, approved_hash, approval, reviewer, reason=None):
        identifier(approval)
        require(reviewer=="HQ-08","audit_required")
        with transaction(self.db):
            verify_audit(self.db)
            require(self.db.execute("SELECT 1 FROM projects WHERE client=? AND project=?",
                                    scope.pair).fetchone() and not self.db.execute(
                        "SELECT 1 FROM closed_projects WHERE project=?",(scope.project,)).fetchone(),
                    "inactive_project")
            fingerprint=manifest(scope,month,frames)
            require(approved_hash==fingerprint, "release_changed")
            require(not any(f["missing"] for f in frames.values()) and
                    frames["14"]["values"].get("status")=="READY" and
                    frames["21"]["values"].get("audit_result")=="PASS", "incomplete_release")
            prior=self.latest(scope,month)
            if prior and prior["manifest"]==fingerprint:
                return prior
            changed=[k for k in TABS if not prior or digest(prior["tabs"][k])!=digest(frames[k])]
            if prior:
                require(reason and approval!=prior["approval"] and timestamp(now)>=timestamp(prior["at"]),
                        "correction_evidence")
                for k in changed:
                    require(frames[k]["revision"]>prior["tabs"][k]["revision"],"stale_frame")
            data=dict(manifest=fingerprint,at=now,revision=prior["revision"]+1 if prior else 1,
                      previous=prior["manifest"] if prior else None, changed=changed,reason=reason,
                      approval=approval,tabs=frames)
            client_report(scope, data, "MBR")
            self.db.execute("INSERT INTO releases VALUES(?,?,?,?,?,?)",
                            (*scope.pair,month,data["revision"],digest(data),encode(data)))
            audit(self.db,"RELEASE",now,digest(data))
            return decode(encode(data))


def client_report(scope, release, period):
    """A fresh list of numeric fields; never filter a serialized company-wide document."""
    require(period in PERIODS,"period")
    tabs=release["tabs"]
    month=tabs["00"]["month"]
    require(manifest(scope,month,tabs)==release["manifest"],"release_changed")
    kpi=tabs["07"]["values"]
    finance=tabs["04"]["values"]
    num,den=(decimal(kpi[k]) for k in ("numerator","denominator"))
    require(num>=0 and den>0,"invalid_counts")
    actual=divide(num,den).amount
    require(actual==Decimal(str(kpi["actual_value"])), "numeric_mismatch")
    rows=sorted(tabs["08"]["values"]["rows"],key=lambda r:r["date"])
    require(rows and all(iso_date(r["date"])==iso_date(month)+timedelta(days=i)
                         for i,r in enumerate(rows)) and
            (iso_date(rows[-1]["date"])+timedelta(days=1)).day==1 and
            sum(r["sessions"] for r in rows)==den and
            sum(r["conversions"] for r in rows)==num, "inconsistent_days")
    if period!="MBR":
        rows=rows[-(1 if period=="DR" else 7):]
        num=sum(r["conversions"] for r in rows)
        den=sum(r["sessions"] for r in rows)
        actual=divide(num,den).amount
        finance={}
    return dict(period=period,month=month,start=rows[0]["date"],end=rows[-1]["date"],revision=release["revision"],
                sessions=den,conversions=num,cvr=actual,goal=decimal(kpi["target_value"]),
                cash_flow=decimal(finance["actual_cf"]) if finance.get("actual_cf") is not None else None,
                estimated_increment=decimal(finance["incremental_cf"])
                if finance.get("incremental_cf") is not None else None)


def dashboard(release):
    tabs=release["tabs"]
    def get(tab, key, factor=1):
        x=tabs[tab]["values"].get(key)
        if x is None:
            return "未計測"
        n=Decimal(str(x))*factor
        return f"{n:,.2f}".rstrip("0").rstrip(".")
    data=[
        ("自社の収支", [("営業利益","03","operating_profit","円"),("実績CF","03","cash_flow","円"),
                   ("未収","03","uncollected","円")]),
        ("案件の成果",[("実績CF","04","actual_cf","円"),("増分CFの推計","04","incremental_cf","円"),
                   ("CVR","07","actual_value","%"),("目標CVR","07","target_value","%")]),
        ("契約と稼働",[("稼働予定","17","planned","%"),("稼働実績","17","realized","%"),
                   ("受注可能時間","17","bookable","時間")]),
        ("自社営業",[("到達","23","companies","社"),("有効返信","23","replies","社"),
                  ("商談","23","meetings","社"),("受注","23","wins","社")])]
    lines=[]
    for title, cols in data:
        cells="".join(f"<tr><th>{label}</th><td>{get(tab,k,100 if unit=='%' else 1)} {unit}</td>"
                      f"<td><a href='#t{tab}'>台帳 {tab}</a></td></tr>" for label,tab,k,unit in cols)
        lines.append(f"<h2>{title}</h2><table>{cells}</table>")
    sections=[]
    for k,f in sorted(tabs.items()):
        sections.append(f"<details id='t{k}'><summary>{k}　{escape(TABS[k]['name'])}　"
                        f"第{int(f['revision'])}版</summary><pre>{escape(encode(f['values']))}</pre></details>")
    return """<!doctype html><html lang="ja"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none';style-src 'unsafe-inline'">
<title>経営月報</title><style>
body{margin:4% auto;max-width:920px;padding:1rem;font:16px/1.65 system-ui;color:#051c2c}
h1{font-size:2.5rem;margin:.3em 0}h2{margin:2em 0 .4em}
p,a{color:#214abe}table{border-collapse:collapse;width:100%}th,td{padding:.7em 0;
border-bottom:1px solid #cbd8e4;text-align:right;font-variant-numeric:tabular-nums}
th{width:40%;text-align:left}td:last-child{width:26%}details{padding:1em 0;border-top:1px solid #cad6e0}
details:target{background:#edf3fa}summary{cursor:pointer}pre{white-space:pre-wrap;overflow-wrap:anywhere}
</style><main><p>社内検証用　架空データ</p><h1>経営月報</h1>""" + (
        f"<p>{escape(tabs['00']['month'][:7])}　・　第{release['revision']}版　・　全31台帳</p>"
        + "".join(lines) + "<h2>台帳別の集計と根拠</h2>" + "".join(sections) + "</main></html>")
