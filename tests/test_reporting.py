import os
import tempfile
import unittest
from copy import deepcopy
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

from hikari.contracts import Rejected, encode
from hikari.live import location, profile, run
from hikari.postgres import Store, literal
from hikari.reporting import charges, envelope, project, verify_delivery, window

NOW = "2027-01-31T13:00:00Z"
CFG = dict(sender="reports@example.invalid", recipient="reports@example.invalid",
           book="fictional_sheet",source="fictional_source",tabs={"週報":11,"月報":22},
           source_start="2026-12-01",week_end="2026-12-20",month_end="2026-12-31",ad_rate="0.10")


def inputs(period):
    return [[n,1,2,3,101] for n in range(period["first"],period["last"]+1)]


def evidence(report):
    return dict(account=CFG["sender"],book=CFG["book"],rate="0.10",
            permissions=[dict(type="user",role="owner"),
                         dict(type="user",role="reader",emailAddress=CFG["recipient"])],
            values=[report["period"]["first"],report["period"]["last"]]+report["totals"]+
                   [report["commission"],report["note"]])


class Reporting(unittest.TestCase):
    def setUp(self):
        self.p = window("WR",NOW)
        self.rows = inputs(self.p)
        self.report = project(self.p,self.rows,CFG["ad_rate"])

    def test_sunday_month_end(self):
        monthly = window("MBR",NOW)
        self.assertEqual(monthly["start"],"2027-01-01")
        self.assertEqual(self.p["start"],"2027-01-25")
        self.assertNotEqual(monthly["key"],self.p["key"])
        self.assertEqual(location(CFG,monthly)["row"],7)
        self.assertEqual(location(CFG,self.p)["row"],12)

    def test_leap_and_year(self):
        self.assertEqual(window("MBR","2028-02-29T22:00:00+09:00")["end"],"2028-02-29")
        self.assertEqual(window("MBR","2026-12-31T22:05:01+09:00")["start"],"2026-12-01")
        self.assertEqual(window("WR","2027-01-03T22:59:59+09:00")["start"],"2026-12-28")

    def test_no_daily_or_out_of_slot(self):
        for k,t in [("DR",NOW),("WR","2026-12-20T12:59:59Z"),("WR","2026-12-20T14:00:00Z"),
                    ("WR","2026-12-19T13:30:00Z"),("MBR","2028-02-28T13:00:00Z")]:
            with self.assertRaises(Rejected):
                window(k,t)

    def test_first_slots(self):
        for kind,day,span in [("WR","20","A19:E25"),("MBR","31","A6:E36")]:
            loc=location(CFG,window(kind,"2026-12-"+day+"T13:00:00Z"))
            self.assertEqual((loc["row"],loc["source_range"]),(6,span))

    def test_separate_unrounded_fee(self):
        self.assertEqual(charges(101,"0.10"),dict(actual=101,commission=Decimal("10.10"),monthly=None))
        self.assertEqual(self.report["commission"],Decimal("70.70"))
        self.assertIsNone(charges(None,"0.10")["commission"])
        self.assertEqual(charges(0,"0.10")["commission"],0)
        self.assertIsNone(charges(0,"0.10","")["monthly"])
        for x in (-1,True,1.1,"NaN"):
            with self.assertRaises(Rejected):
                charges(x,"0.10")

    def test_blank_and_zero(self):
        self.rows[0][1]=None
        for row in self.rows:
            row[-1]=0
        r=project(self.p,self.rows,"0.10")
        self.assertEqual(r["totals"],[None,14,21,0])
        self.assertEqual(r["commission"],0)
        self.assertEqual(project(self.p,self.rows[:-1],"0.10")["totals"],[None]*4)
        self.assertIsNone(project(self.p,[],"0.10")["commission"])

    def test_ignore_no_column_or_formula(self):
        for bad in [self.rows[:1]*2,[[self.p["first"],"=123"]],[[self.p["first"],True]],
                    [[self.p["last"]+1]],[[self.p["first"],0,0,0,0,"private"]]]:
            with self.assertRaises(Rejected):
                project(self.p,bad,"0.10")

    def test_sender_and_book(self):
        mail=envelope(CFG,self.p,6)
        self.assertIn("gid=11&range=A6:H6",mail["body"])
        self.assertNotIn(CFG["source"],mail["body"])
        for override in [dict(recipient="other@example.invalid"),dict(book=CFG["source"]),
                         dict(book="invalid/redirect")]:
            with self.assertRaises(Rejected):
                envelope(dict(CFG,**override),self.p,6)

    def test_readback_ownership_and_recipient(self):
        good=evidence(self.report)
        verify_delivery(CFG,self.report,good)
        for edit in [dict(account="other@example.invalid"),dict(book=CFG["source"]),
                     dict(rate="0.11"),dict(permissions=good["permissions"]+[{"type":"anyone"}]),
                     dict(values=good["values"][:-1]+["different"])]:
            with self.assertRaises(Rejected):
                verify_delivery(CFG,self.report,dict(good,**edit))

    def test_local_owner_only(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/"operations.json"
            path.write_text(encode(dict(CFG,uid=os.getuid())))
            path.chmod(0o600)
            self.assertEqual(profile(folder)["book"],CFG["book"])
            with patch("hikari.live.os.getuid",return_value=os.getuid()+1):
                with self.assertRaises(Rejected):
                    profile(folder)
            path.chmod(0o644)
            with self.assertRaises(Rejected):
                profile(folder)

    def test_psql_data_is_not_sql_or_meta_commands(self):
        injection="' ; SELECT 1; \n\\q"
        self.assertNotIn("SELECT", literal(injection))
        self.assertNotIn("\\q",literal(injection))


@unittest.skipUnless(os.environ.get("HIKARI_FIXTURE_PG")=="1","isolated PostgreSQL fixture only")
class PostgreSQL(unittest.TestCase):
    def setUp(self):
        self.db=Store("private","hikari_fixture")
        self.db.install()
        self.assertEqual(self.db.database,"hikari_fixture")
        self.db._run("TRUNCATE events,report_runs,ems_releases;")
        self.db.switch(False)
        self.p=window("WR",NOW)
        self.report=project(self.p,inputs(self.p),"0.10")

    def call(self,cmd,payload=None):
        return run(self.db,CFG,cmd,"WR",NOW,payload)

    def ready(self):
        saved=self.call("prepare",inputs(self.p))
        return dict(binding=saved["binding"],evidence=evidence(self.report))

    def test_confirm_once_even_after_stop(self):
        attempt=self.ready()
        self.assertEqual(self.call("claim",attempt)["to"],CFG["recipient"])
        for cmd,payload in [("claim",attempt),("prepare",inputs(self.p))]:
            with self.assertRaises(Rejected):
                self.call(cmd,payload)
        self.db.switch(True)
        self.db.confirm(self.p["key"],"fictional")
        self.db.switch(False)
        with self.assertRaises(Rejected):
            self.ready()

    def test_sender_fails_without_spending_claim(self):
        attempt=self.ready()
        wrong=deepcopy(attempt)
        wrong["evidence"]["account"]="other@example.invalid"
        with self.assertRaisesRegex(Rejected,"wrong_sender"):
            self.call("claim",wrong)
        self.call("claim",attempt)

    def test_switch_invalidates_pending(self):
        a=self.ready()
        self.db.switch(True)
        with self.assertRaises(Rejected):
            self.call("prepare",[])
        self.db.switch(False)
        with self.assertRaises(Rejected):
            self.call("claim",a)
        self.call("claim",self.ready())

    def test_stop_survives_database_outage(self):
        attempt=self.ready()
        with patch.object(self.db,"_run",side_effect=Rejected("database_unavailable")):
            with self.assertRaises(Rejected):
                self.db.switch(True)
        self.assertTrue(self.db.status()["stopped"])
        self.assertFalse(self.db.switch(False)["stopped"])
        with self.assertRaises(Rejected):
            self.call("claim",attempt)

    def test_concurrent_delivery(self):
        from concurrent.futures import ThreadPoolExecutor
        a=self.ready()
        def reserve(_):
            try:
                self.call("claim",a)
                return 1
            except Rejected:
                return 0
        with ThreadPoolExecutor(max_workers=4) as pool:
            self.assertEqual(sum(pool.map(reserve,range(4))),1)

    def test_scoped_ems_import(self):
        from hikari.demo import A, B, PERIOD
        from hikari.ledger import open_local
        from hikari.pipeline import CASES, run_case
        from hikari.reports import Releases
        ledger = open_local()
        self.addCleanup(ledger.close)
        release = run_case(CASES[0],ledger)["release"]
        releases = Releases(ledger)
        stamp = self.db.archive(A,PERIOD,releases)
        self.assertEqual(self.db.archive(A,PERIOD,releases),stamp)
        self.assertEqual(self.db.latest(A,PERIOD),release)
        self.assertIsNone(self.db.latest(B,PERIOD))
        self.db.switch(True)
        with self.assertRaises(Rejected):
            self.db.archive(A,PERIOD,releases)


    def test_direct_sheets_to_mail_and_uncertain_response(self):
        import base64
        from email import message_from_bytes
        from urllib.parse import unquote
        from hikari.delivery import deliver
        cfg=dict(CFG, accounts={"sheets":[CFG["book"],CFG["source"]],"drive":[CFG["book"]],
                               "gmail":[CFG["sender"]]})
        row=[self.p["first"],self.p["last"],"","","","",'=IF(ISNUMBER(F12),F12*$B$2,"")']
        sent=[]
        account=["wrong@example.invalid"]
        fail=[False]
        def api(host,path,token,payload=None):
            self.assertEqual(token,"dummy")
            if host=="www.googleapis.com":
                return dict(id=CFG["book"],trashed=False,permissions=evidence(self.report)["permissions"])
            if host=="gmail.googleapis.com":
                if path.endswith("profile"):
                    return dict(emailAddress=account[0])
                data=message_from_bytes(base64.urlsafe_b64decode(payload["raw"]))
                self.assertEqual(data["To"],CFG["recipient"])
                self.assertEqual(data["From"],CFG["sender"])
                self.assertFalse(data.get("Cc"))
                sent.append(data)
                if fail[0]:
                    raise TimeoutError()
                return dict(id="test_receipt")
            self.assertEqual(host,"sheets.googleapis.com")
            if payload is not None:
                self.assertEqual(payload["valueInputOption"],"RAW")
                row[2:6]=payload["data"][0]["values"][0]
                row[7:]=payload["data"][1]["values"][0]
                return {}
            area=unquote(path).split("!")[1].split("?")[0]
            if area=="A5:E5":
                return dict(values=[["実績日","問合せ数","商談数","受注数","広告実費（円）"]])
            if area=="A5:H5":
                return dict(values=[["対象開始日","集計日","問合せ数","商談数","受注数",
                                     "広告実費","運用手数料","集計状況・次の対応"]])
            if area=="B2":
                return dict(values=[["0.1"]])
            if area=="A12:H12":
                return dict(values=[row if path.endswith("FORMULA") else row[:6]+["70.70"]+row[7:]])
            self.assertEqual(area,"A61:E67")
            return dict(values=inputs(self.p))
        def dispatch():
            return deliver(self.db,cfg,"WR",lambda k:"dummy",transport=api,clock=lambda:NOW)
        with self.assertRaisesRegex(Rejected,"wrong_sender"):
            dispatch()
        self.assertFalse(sent)
        self.assertEqual(row[2:6],[7,14,21,707])
        account[0]=CFG["sender"]
        self.assertEqual(dispatch(),{"status":"SENT"})
        with self.assertRaises(Rejected):
            dispatch()
        self.assertEqual(len(sent),1)
        self.db._run("TRUNCATE report_runs;")
        fail[0]=True
        with self.assertRaises(TimeoutError):
            dispatch()
        with self.assertRaises(Rejected):
            dispatch()
        self.assertEqual(len(sent),2)
