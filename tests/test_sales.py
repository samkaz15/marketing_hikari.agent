from dataclasses import replace
import unittest

from hikari.contracts import Rejected
from hikari.demo import NOW, EXPIRY, CHECKS
from hikari.ledger import open_local, verify_audit
from hikari.sales import (WEIGHTS, ROUTES, Sales, assess_lead, classify, draft, slots,
                          forecast, cohort, intent_for)
from tests.test_control import approve, configure


def message(**kw):
    item = dict(account="sandbox",thread="thread1",sender="team@example.invalid",
                to="shop@example.invalid",company="shop",template="v1",when=NOW,
                request="hello",reply_to=None,**draft("架空店舗","予約ページを確認しました",
                "手順を短くできる","改善案をお送りします","架空担当","返信でご連絡ください"))
    return {**item,**kw}


def lead(**kw):
    facts = dict(verified=True,permission=True,lawful=True,terms=True,fresh=True)
    return assess_lead(WEIGHTS, {**facts,**kw})


class SalesTests(unittest.TestCase):
    def setUp(self):
        self.db = open_local()
        self.addCleanup(self.db.close)
        self.sales = Sales(self.db)
        self.mail = message()
        self.item = intent_for(self.mail,2)
        self.sim = self.sales.sim
        configure(self.sim,self.item)
        approve(self.sim,self.item)
        self.sales.poll("sandbox",NOW,[])
        self.sent = []

    def incoming(self,text="商談希望",message="q",at=NOW):
        return self.sales.receive("sandbox",at,message=message,sender=self.mail["to"],
                                 thread="thread1",received=at,text=text)

    def queue(self, record=None, limit=1):
        self.sales.enqueue(self.item,self.mail,record or lead(),"approved",NOW,CHECKS,limit)

    def deliver(self,mail):
        self.sent.append(mail)
        return "receipt"

    def send(self,mail=None,deliver=None):
        return self.sales.dispatch(self.item,mail or self.mail,lead(),NOW,CHECKS,1,deliver or self.deliver)

    def test_high_score_never_beats_denial(self):
        for k in ("prohibited","refused","bounced","suppressed","duplicate","lawful","fresh","permission"):
            with self.assertRaises(Rejected):
                self.queue(lead(**{k:k not in ("lawful","fresh","permission")}))
        with self.assertRaises(Rejected):
            self.queue(limit=0)
        self.assertEqual(self.sim.balance(self.item.buckets[0]),30)
        self.assertEqual(assess_lead((None,20,20,15,10,10),{})["score"],[75,100])

    def test_receipt_idempotency_and_content(self):
        self.queue()
        with self.assertRaises(Rejected):
            self.send(dict(self.mail,body="replacement"))
        self.assertEqual(self.send(),"SUCCESS")
        with self.assertRaises(Rejected):
            self.send()
        self.assertEqual(len(self.sent),1)
        with self.assertRaises(Rejected):
            self.queue()

    def test_suppression_undoes_queue(self):
        self.queue()
        self.assertEqual(self.incoming("打ち合わせと配信停止"),"STOP")
        self.assertEqual(self.sim.balance(self.item.buckets[0]),30)
        with self.assertRaises(Rejected):
            self.send()
        with self.assertRaisesRegex(Rejected,"suppressed"):
            self.queue()
        self.assertFalse(self.sent)
        verify_audit(self.db)

    def test_replied_before_send(self):
        self.queue()
        self.incoming()
        with self.assertRaises(Rejected):
            self.send()
        self.assertFalse(self.sent)

    def test_followup_needs_approved_interval(self):
        self.queue()
        self.send()
        mail=message(request="followup")
        item=intent_for(mail,2,occurrence=2)
        approve(self.sim,item,"next")
        for rule in (None,dict(approval="time-rule",max_occurrences=2,deadline=EXPIRY,gap_hours=24)):
            with self.assertRaisesRegex(Rejected,"followup_hold"):
                self.sales.enqueue(item,mail,lead(),"next",NOW,CHECKS,2,followup=rule)
        self.assertEqual(len(self.sent),1)

    def test_lost_response_reconciled_once(self):
        def lost(mail):
            self.deliver(mail)
            raise TimeoutError()
        self.queue()
        self.assertEqual(self.send(deliver=lost),"UNKNOWN")
        self.assertEqual(self.sim.balance(self.item.buckets[0]),28)
        with self.assertRaises(Rejected):
            self.send()
        self.sales.confirm(self.item.key,NOW,"receipt",1)
        self.assertEqual(self.sim.balance(self.item.buckets[0]),29)
        self.assertEqual(len(self.sent),1)

    def test_inbox_fetch_error_halts(self):
        self.queue()
        state = self.sales.poll("sandbox",NOW,error="TIMEOUT")
        self.assertEqual(state["last_ok"],NOW)
        with self.assertRaisesRegex(Rejected,"inbox_stale"):
            self.send()
        self.assertFalse(self.sent)

    def test_all_routes_and_calendar(self):
        self.assertEqual(len(ROUTES),13)
        for kind,(action,examples) in ROUTES.items():
            self.assertEqual(classify(examples[0] if examples else "hello"),(kind,action))
        self.assertEqual(classify("パスワードと資料")[1],"QUARANTINE")
        self.assertEqual(classify("不在。資料受領")[1],"NO_REPLY")
        window = ("2026-12-02T10:00:00+09:00","2026-12-02T11:00:00+09:00")
        self.assertEqual(slots([window],NOW,60),[window])
        self.assertEqual(slots([window],NOW,60,[window]),[])

    def test_read_does_not_reply_new_message_reopens(self):
        self.incoming()
        self.incoming()
        self.assertEqual(self.db.execute("SELECT count(*) FROM inbox").fetchone()[0],1)
        self.assertIsNone(self.sales.read("sandbox","q",mark=True)["reply"])
        self.mail = message(reply_to="q",request="response")
        self.item = intent_for(self.mail,2)
        approve(self.sim,self.item,"reply")
        self.sales.enqueue(self.item,self.mail,lead(),"reply",NOW,CHECKS,1)
        self.send()
        self.assertEqual(self.sales.read("sandbox","q")["reply"],self.item.key)
        self.incoming("資料希望","new","2026-12-01T12:01:00+09:00")
        self.assertIsNone(self.sales.read("sandbox","new")["reply"])

    def test_human_cases_cannot_reply(self):
        self.incoming("価格交渉")
        mail = message(reply_to="q",request="response")
        item = intent_for(mail,2)
        approve(self.sim,item,"reply")
        with self.assertRaisesRegex(Rejected,"human_review"):
            self.sales.enqueue(item,mail,lead(),"reply",NOW,CHECKS,1)

    def test_forecast_and_cohorts(self):
        f=forecast(1000,"0.05","0.4","0.25",300000,"0.6")
        self.assertEqual([f[k] for k in ("responses","meetings","wins","mrr","gross")],
                         [50,20,5,1500000,900000])
        events=[dict(id=str(i),kind=k,company="a",cohort="2026-10",date="2026-11-08",amount=200)
                for i,k in enumerate(("DELIVERED","DELIVERED","REPLY","REPLY","MEETING","WON","RECEIPT"))]
        c=cohort(events+events,"2026-10")
        self.assertEqual((c["companies"],c["delivered"],c["replies"],c["cash"],c["won_months"]),
                         (1,2,1,200,["2026-11"]))


    def test_linked_pipeline_refuses_out_of_order_and_conflicting_proofs(self):
        from hikari.sales import Deals
        deals=Deals(self.db)
        deals.qualify("shop",self.mail["to"],"form",NOW,WEIGHTS,
                      dict(verified=True,permission=True,lawful=True,terms=True,fresh=True))
        def record(kind,proof="proof"):
            return deals.advance("sale","shop",kind,kind,NOW,proof)
        with self.assertRaises(Rejected):
            record("WON")
        record("QUALIFIED")
        self.assertEqual(record("QUALIFIED"),"DUPLICATE")
        with self.assertRaises(Rejected):
            record("QUALIFIED","new")
        with self.assertRaisesRegex(Rejected,"no_confirmed_delivery"):
            record("CONTACTED",self.item.key)
        self.queue()
        self.send()
        record("CONTACTED",self.item.key)
        record("DELIVERED")
        with self.assertRaisesRegex(Rejected,"unlinked_reply"):
            record("REPLY","nonexistent")

    def test_replies_are_drafts_and_require_evidence(self):
        from hikari.sales import reply_draft
        self.incoming("サービスの質問")
        mail=self.sales.read("sandbox","q")
        with self.assertRaises(Rejected):
            reply_draft(mail)
        self.assertEqual(reply_draft(mail,approved_faq={"approval":"faq","answer":"回答"})["status"],
                         "DRAFT")
        self.assertIsNone(reply_draft(dict(mail,action="HUMAN")))
        self.assertFalse(self.sent)
