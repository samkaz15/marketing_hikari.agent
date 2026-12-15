from contextlib import closing
from copy import deepcopy
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from hikari.agents import HANDLERS, execute, load_instructions
from hikari.contracts import AGENTS, Rejected, digest
from hikari.demo import A, B, NOW, PERIOD, grant
from hikari.ledger import open_local
from hikari.pipeline import CASES, generate, run_case
from hikari.reports import Releases, client_report, dashboard, frame, manifest
from tests.test_contracts import request


class Pipeline(unittest.TestCase):
    def setUp(self):
        self.db=open_local()
        self.addCleanup(self.db.close)
        self.out=run_case(CASES[0], self.db)
        self.release=self.out["release"]
        self.frames=deepcopy(self.release["tabs"])
        self.store=Releases(self.db)

    def publish(self,approval="new",reason="late"):
        return self.store.publish(A,PERIOD,self.frames,NOW,approval=approval,reason=reason,
               approved_hash=manifest(A,PERIOD,self.frames),reviewer="HQ-08")

    def test_full_cycle_registry_and_temporal_views(self):
        self.assertEqual(self.out["roles"].keys(),AGENTS.keys())
        self.assertEqual(HANDLERS.keys(),AGENTS.keys())
        self.assertEqual(len(self.frames),31)
        views=self.out["views"]
        self.assertEqual([views[k]["sessions"] for k in ("DR","WR","MBR")],[33,231,1000])
        self.assertIsNone(views["WR"]["cash_flow"])
        self.assertEqual(self.release,self.publish())

    def test_mixed_calendar_or_foreign_fails(self):
        for key,val in (("month","2026-10-01"),("project",B.project),("client",B.client)):
            self.frames["12"][key]=val
            with self.assertRaisesRegex(Rejected,"mixed_release"):
                self.publish()
            self.frames=deepcopy(self.release["tabs"])
        self.frames["02"]["values"]["project_id"]=B.project
        with self.assertRaisesRegex(Rejected,"foreign_projection"):
            self.publish()
        self.frames.pop("17")
        with self.assertRaisesRegex(Rejected,"incomplete_month"):
            self.publish()
        self.assertEqual(self.store.latest(A,PERIOD),self.release)

    def test_missing_study_never_replaces_release(self):
        self.frames["14"]=frame(A,PERIOD,"14",{},revision=2,missing="over_budget")
        with self.assertRaisesRegex(Rejected,"incomplete_release"):
            self.publish()
        self.assertEqual(self.store.latest(A,PERIOD),self.release)

    def test_exact_approval_and_atomic_rollback(self):
        self.frames["04"]["values"]["actual_cf"]="400000"
        self.frames["04"]["revision"]+=1
        with self.assertRaisesRegex(Rejected,"release_changed"):
            self.store.publish(A,PERIOD,self.frames,NOW,approved_hash=self.release["manifest"],
                               approval="change",reviewer="HQ-08")
        for approval,reason in [(self.release["approval"],"why"),("change",None)]:
            with self.assertRaisesRegex(Rejected,"correction_evidence"):
                self.publish(approval,reason)
        self.db.execute("""CREATE TRIGGER unavailable BEFORE INSERT ON audit
                        BEGIN SELECT RAISE(ABORT,'unavailable'); END""")
        with self.assertRaises(sqlite3.IntegrityError):
            self.publish()
        self.assertEqual(self.store.latest(A,PERIOD),self.release)
        self.db.execute("DROP TRIGGER unavailable")
        new=self.publish()
        self.assertEqual((new["previous"],new["changed"],new["revision"]),
                         (self.release["manifest"],["04"],2))

    def test_totals_and_hidden_data(self):
        self.frames["07"]["values"]["actual_value"]="0.3"
        self.frames["07"]["revision"]=2
        with self.assertRaisesRegex(Rejected,"numeric_mismatch"):
            self.publish()
        with self.assertRaises(Rejected):
            client_report(B,self.release,"WR")
        self.frames=deepcopy(self.release["tabs"])
        self.frames["03"]["values"]["private"]="other-company <script>alert()</script>"
        self.frames["03"]["revision"]=2
        revised=self.publish()
        brief=client_report(A,revised,"MBR")
        self.assertNotIn("private",str(brief))
        self.assertNotIn("operating_profit",str(brief))
        self.assertNotIn("<script>",dashboard(revised))
        self.assertIsNone(self.store.latest(B,PERIOD))

    def test_daily_and_monthly_reconcile(self):
        self.frames["08"]["values"]["rows"].pop()
        self.frames["08"]["revision"]=2
        with self.assertRaisesRegex(Rejected,"inconsistent_days"):
            self.publish()

    def test_evidence_tamper_rejected(self):
        msg=request()
        with self.assertRaisesRegex(Rejected,"evidence_mismatch"):
            execute(msg,grant(),NOW,{"metric_id":"changed"})

    def test_clean_offline_files(self):
        with TemporaryDirectory() as d, patch("socket.socket.connect",side_effect=AssertionError):
            results=generate(Path(d))
            self.assertEqual([r["unknown"] for r in results],[0,0])
            self.assertEqual([r["recovery"] for r in results],["STOPPED","STOPPED"])
            for i in [1,2]:
                data=(Path(d)/f"case-{i}"/"brief.json").read_text(encoding="utf-8")
                self.assertNotIn(CASES[2-i][1],data)
                self.assertNotIn("operating_profit",data)
                self.assertEqual(json.loads(data)["company"],CASES[i-1][1])
            self.assertEqual(results,generate(Path(d)))

    def test_incomplete_local_instructions(self):
        with TemporaryDirectory() as d:
            p=Path(d)
            (p/"AGENT_CONTRACT.md").write_text("invalid",encoding="utf-8")
            with self.assertRaisesRegex(Rejected,"preamble"):
                load_instructions(p)



class PackageAudit(unittest.TestCase):
    def test_hidden_rows_foreign_text_and_media(self):
        from io import BytesIO
        from zipfile import ZipFile
        from hikari.deckcheck import inspect_package
        for name,content,reason in [
            ("xl/worksheets/sheet1.xml",b'<sheet><row hidden="1"/></sheet>',"hidden_content"),
            ("ppt/notesSlides/notesSlide1.xml",b'<notes>foreign-company</notes>',"private_text"),
            ("ppt/media/image.png",b"unchecked","unapproved_media"),
            ("ppt/slides/slide1.xml",b'<slide show="0"/>',"hidden_content"),
            ("ppt/_rels/links.rels",b'<link TargetMode="External"/>',"external_link")]:
            buf=BytesIO()
            with ZipFile(buf,"w") as z:
                z.writestr(name,content)
            with self.assertRaisesRegex(Rejected,reason):
                inspect_package(buf,["foreign-company"])

    def test_internal_model_inputs_are_optional_and_bound(self):
        from dataclasses import replace
        access=replace(grant(),columns=("actual","target"))
        msg=request()
        data={"actual":100,"target":80}
        msg["input_refs"][0].update(columns=list(data),hash=digest(data))
        def infer(instruction,payload):
            self.assertEqual(instruction,"unit-test")
            self.assertEqual(json.loads(payload)["computed"]["rating"],"好調")
            return {"findings":[dict(finding_id="one",evidence="fixture",limits="test")]}
        with self.assertRaisesRegex(Rejected,"private_instructions_required"):
            execute(msg,access,NOW,data,inference=infer)
        result=execute(msg,access,NOW,data,inference=infer,instructions=dict.fromkeys(AGENTS,"unit-test"))
        self.assertEqual(len(result["envelope"]["findings"]),1)
        with self.assertRaisesRegex(Rejected,"control_field_changed"):
            execute(msg,access,NOW,data,inference=lambda *_:{"status":"APPROVED"},
                    instructions=dict.fromkeys(AGENTS,"unit-test"))

