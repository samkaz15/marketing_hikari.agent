import base64
import unittest
from contextlib import closing
from unittest.mock import patch

from hikari.connectors import GAReader, GoogleTransport, READ, SEND, gmail_delivery
from hikari.contracts import Rejected, digest
from hikari.control import Simulator
from hikari.demo import A, B, NOW, EXPIRY, CHECKS, intent
from hikari.ledger import open_local
from hikari.operations import Calendar, backup, health, isolate
from tests.test_control import approve, configure
from tests.test_sales import message


def report():
    return dict(metadata={"timeZone":"Asia/Tokyo"},dimensionHeaders=[{"name":"date"}],
                metricHeaders=[{"name":"sessions"}],rowCount=1,rows=[dict(
                dimensionValues=[{"value":"20261101"}],metricValues=[{"value":"19"}])],
                propertyQuota={"tokensPerHour":{"remaining":10}})


class ReaderTests(unittest.TestCase):
    def setUp(self):
        self.db=open_local()
        self.addCleanup(self.db.close)
        self.calls=[]
        self.responses=[(200,report())]
        self.pauses=[]

    def provider(self,path,payload):
        self.calls.append((path,payload))
        status=self.responses.pop(0)
        if status is None:
            raise TimeoutError()
        return status

    def reader(self,scope=A,**kwargs):
        settings=dict(permissions=(READ,),expires=EXPIRY,limit=3,price=2,budget=6,retries=2,
                      wait=self.pauses.append)
        return GAReader(self.db,scope,"12345",self.provider,**{**settings,**kwargs})

    def read(self,r,scope=A):
        return r.read(scope,"2026-11-01","2026-11-02",NOW)

    def test_draft_and_gaps(self):
        r=self.reader()
        result=self.read(r)
        self.assertEqual(result["rows"][0]["sessions"],19)
        self.assertEqual(result["rows"][1]["status"],"MISSING")
        self.assertEqual(result["status"],"DRAFT")
        self.assertEqual(self.calls[0][0],"/v1beta/properties/12345:runReport")
        self.responses=[(200,report())]
        self.assertEqual(self.read(r),result)
        self.assertEqual(self.db.execute("SELECT count(*) FROM reports").fetchone()[0],1)

    def test_scopes_revocation_and_ownership(self):
        with self.assertRaises(Rejected):
            self.reader(permissions=(READ,SEND))
        r=self.reader()
        with self.assertRaises(Rejected):
            self.reader(B)
        with self.assertRaises(Rejected):
            self.read(r,B)
        r.revoke(NOW)
        with self.assertRaises(Rejected):
            self.read(self.reader())
        self.assertFalse(self.calls)

    def test_retry_and_quota(self):
        self.responses=[(429,{}),None,(200,report())]
        r=self.reader()
        self.read(r)
        self.assertEqual(self.pauses,[1,2])
        with self.assertRaisesRegex(Rejected,"read_limit"):
            self.read(r)
        self.assertEqual(r.state()["last_ok"],NOW)
        self.assertEqual(len(self.calls),3)

    def test_cost_ceiling_and_expiry(self):
        for settings in ({"budget":1},{"limit":0},{"expires":NOW}):
            with self.assertRaises(Rejected):
                self.read(self.reader(**settings))
        self.assertFalse(self.calls)

    def test_auth_and_stop(self):
        self.responses=[(401,{})]
        r=self.reader()
        with self.assertRaisesRegex(Rejected,"authorization_failed"):
            self.read(r)
        self.assertFalse(r.state()["active"])
        self.assertEqual(len(self.calls),1)

    def test_stopped_never_calls_provider(self):
        r=self.reader()
        r.control.set_stop("all",True,NOW,actor="MANAGER",reason="exercise")
        with self.assertRaisesRegex(Rejected,"stopped"):
            self.read(r)
        self.assertFalse(self.calls)

    def test_mixed_or_partial_response(self):
        r=self.reader()
        for diff in (dict(rowCount=2),dict(metadata=dict(timeZone="UTC")),dict(metricHeaders=[])):
            self.responses=[(200,dict(report(),**diff))]
            with self.assertRaises(Rejected):
                self.read(r)
        self.assertIsNone(r.state()["last_ok"])

    def test_transport_pin_and_mime(self):
        mail=message()
        self.responses=[(200,{"id":"receipt"})]
        send=gmail_delivery(self.provider,mail["sender"],mail["to"],digest(mail),permissions=(SEND,))
        with self.assertRaises(Rejected):
            send(dict(mail,to="other@example.invalid"))
        self.assertEqual(send(mail),"receipt")
        self.assertEqual(len(self.calls),1)
        self.assertIn(b"To: shop@example.invalid",base64.urlsafe_b64decode(self.calls[0][1]["raw"]))
        with patch("hikari.connectors.HTTPSConnection") as http:
            transport=GoogleTransport(READ,lambda:"fixture")
            with self.assertRaisesRegex(Rejected,"endpoint"):
                transport(self.calls[0][0],{})
            http.assert_not_called()
            response=http.return_value.getresponse.return_value
            response.status=200
            response.read.return_value=b'{"rowCount":0}'
            self.assertEqual(transport("/v1beta/properties/12345:runReport",{}),(200,{"rowCount":0}))
            http.assert_called_once_with("analyticsdata.googleapis.com",timeout=10)


class Continuity(unittest.TestCase):
    def setUp(self):
        self.db=open_local()
        self.addCleanup(self.db.close)
        self.sim=Simulator(self.db)
        configure(self.sim,intent())
        for key in ("waiting","sent"):
            approve(self.sim,intent(key),key)
            self.sim.reserve(key,intent(key),NOW,CHECKS)
        self.sim.simulate(intent("sent"),NOW,CHECKS,"UNKNOWN")

    def test_restore_disables_stale_operations(self):
        with closing(open_local()) as target:
            snapshot=backup(self.db,target)
            state=isolate(target,snapshot,NOW)
            self.assertEqual([state[k] for k in ("state","held","unknown")],["STOPPED",0,1])
            self.assertEqual(Simulator(target).balance(intent().buckets[0]),22)
            self.assertEqual(health(self.db)["held"],1)

    def test_restore_diff_stops(self):
        with closing(open_local()) as target:
            snapshot=backup(self.db,target)
            target.execute("DELETE FROM operations")
            with self.assertRaisesRegex(Rejected,"restore_drift"):
                isolate(target,snapshot,NOW)

    def test_backup_refuses_nonempty_target_even_without_audit(self):
        with closing(open_local()) as target:
            target.execute("INSERT INTO projects VALUES('existing','buyer','contract')")
            with self.assertRaisesRegex(Rejected,"target_in_use"):
                backup(self.db,target)
            self.assertEqual(target.execute("SELECT project FROM projects").fetchone()[0],"existing")

    def test_calendar_poll_is_bounded_and_once(self):
        clock=Calendar(self.db)
        later="2026-12-02T12:00:00+09:00"
        with self.assertRaises(Rejected):
            clock.schedule("daily","DR",[NOW,later],EXPIRY,1,"rule",NOW)
        clock.schedule("daily","DR",[NOW,later],EXPIRY,2,"rule",NOW)
        self.assertEqual(len(clock.poll(NOW)),1)
        self.assertEqual(clock.poll(NOW),[])
        for stopped in (True,False):
            self.sim.set_stop("all",stopped,NOW,actor="MANAGER",reason="drill")
        self.assertEqual(clock.poll(later),[])


class Deployment(unittest.TestCase):
    def setUp(self):
        self.db=open_local()
        self.addCleanup(self.db.close)

    def test_smoke_failure_preserves_pointer_and_rollback(self):
        from hikari.operations import Rollout
        rollout=Rollout(self.db)
        def switch(new,prior,key,condition=True,back=False):
            return rollout.switch("sandbox",new,prior,NOW,approval=key,
                                  smoke=lambda version:condition,rollback=back)
        self.assertEqual(switch("v1",None,"a"),"ACTIVE")
        self.assertEqual(switch("bad","v1","b",False),"FAILED")
        self.assertEqual(rollout.current("sandbox"),"v1")
        self.assertEqual(switch("v2","v1","c"),"ACTIVE")
        self.assertEqual(switch("v1","v2","d",back=True),"ROLLBACK")
        with self.assertRaises(Rejected):
            switch("bad","v1","e",back=True)
        rollout.control.set_stop("all",True,NOW,actor="MANAGER",reason="maintenance")
        with self.assertRaisesRegex(Rejected,"deployment_hold"):
            switch("v3","v1","f")

    def test_delivery_of_approved_jobs(self):
        cal=Calendar(self.db)
        for k in ("WR","DR"):
            cal.schedule(k,k,[NOW],EXPIRY,1,"weekly",NOW)
        outcomes=cal.run_due(NOW,{"WR":lambda d:{"date":d}})
        self.assertCountEqual([r["status"] for r in outcomes],["DONE","REVIEW"])
        self.assertEqual(cal.run_due(NOW,{}),[])
