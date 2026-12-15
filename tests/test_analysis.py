from copy import deepcopy
from decimal import Decimal
import unittest
from hikari.analytics import attribute, anomalies, decompose
from hikari.contracts import Rejected
from hikari.demo import A, B, PERIOD, NOW
from hikari.planning import CRM, research, action, channel_plan, sensitivity, funnel, plan


class Analytics(unittest.TestCase):
    def setUp(self):
        self.orders = [dict(id="order",amount=10000,at=NOW,currency="JPY",subject="visitor",consent=True)]
        self.claims = [dict(id=name,order="order") for name in ("Google","Meta")]
        self.touches = [dict(id=name,channel=name,at=f"2026-11-{day}T15:00:00+09:00",
                        kind="CLICK",subject="visitor",consent=True)
                        for name,day in [("Google",20),("Meta",25),("direct",26)]]
        self.refund = dict(id="return",order="order",at=NOW,amount=2000,currency="JPY")
        self.rows = [dict(id=str(i),stratum=["social","24h"],value=v,num=i,den=10)
                     for i,v in enumerate((8000,12000,10000,9000,11000,500000,12000,13000,10000,15000))]

    def allocate(self, refunds=(),rates=()):
        return attribute(self.orders,self.touches,self.claims,refunds,window=30,
                         model="LAST_NON_DIRECT",rates=rates)

    def test_single_order_and_adjustment(self):
        self.orders *= 2
        a=self.allocate()
        self.assertEqual((a["claims"],a["order_count"],a["jpy"]),(2,1,{"Meta":10000}))
        self.assertEqual(self.allocate([self.refund]*2)["jpy"],{"Meta":8000})
        with self.assertRaises(Rejected):
            self.allocate([dict(self.refund,amount=10001)])
        with self.assertRaises(Rejected):
            self.allocate([dict(self.refund,order="orphan")])

    def test_unknown_tied_and_unconsented(self):
        self.touches[0]["at"]=self.touches[1]["at"]
        self.assertEqual(self.allocate()["jpy"],{"unknown":10000})
        self.orders[0]["consent"]=False
        self.touches.pop(0)
        self.assertEqual(self.allocate()["jpy"],{"unknown":10000})
        self.touches=[]
        self.assertEqual(self.allocate()["jpy"],{"unknown":10000})

    def test_currency_quarantine(self):
        self.orders[0]["currency"]="USD"
        self.assertEqual(len(self.allocate()["pending"]),1)
        rate=dict(currency="USD",date=NOW[:10],jpy_per_unit=150,approval="review")
        self.assertEqual(self.allocate(rates=[rate])["net"],1500000)

    def test_statistics_and_approved_exclusions(self):
        base=anomalies(self.rows)
        self.assertEqual(base["all"],base["normal"])
        self.assertEqual([base["all"][k] for k in ("count","total","average","median")],
                         [10,600000,60000,11500])
        self.assertEqual(base["candidates"]["5"]["contribution"],Decimal(5)/6)
        changed=anomalies(self.rows,[dict(id="5",kind="VIRAL",approval="yes",reason="event")])
        self.assertEqual(changed["all"],base["all"])
        self.assertEqual(changed["normal"]["average"],Decimal(100000)/9)
        self.assertEqual(changed["normal"]["ratio"],Decimal(40)/90)

    def test_conservative_baseline(self):
        for values in (self.rows[:9],[dict(r,value=10) for r in self.rows],
                       [dict(self.rows[0],stratum="7d")]+self.rows[1:]):
            self.assertEqual(anomalies(values)["status"],"HOLD")
        self.assertEqual(anomalies(self.rows,sparse=True)["status"],"HOLD")
        for kind in ("SEASON","GROWTH"):
            with self.assertRaises(Rejected):
                anomalies(self.rows,[dict(id="5",kind=kind,approval="yes",reason="peak")])

    def test_measurement_correction_preserves_raw(self):
        x=anomalies(self.rows,[dict(id="5",kind="ERROR",approval="yes",reason="tag",
                                     num=1,den=2,value=10000)])
        self.assertEqual(x["all"]["total"],110000)
        self.assertEqual(self.rows[5]["value"],500000)

    def test_interaction(self):
        r=decompose(dict(traffic=100,price=10),dict(traffic=110,price=12))
        self.assertEqual((r["delta"],r["interaction"]),(320,20))


class Strategy(unittest.TestCase):
    def test_sales_bridge(self):
        x=sensitivity(10000,"0.02","0.03","0.20",100000,"0.5")
        self.assertEqual(x["delta"],dict(inquiries=100,wins=20,revenue=2000000,gross=1000000))
        self.assertIsNone(x["incremental_cf"])

    def test_five_models(self):
        for model, values in (
                ("EC",dict(sessions=10,purchase_rate="0.5",order_value=2)),
                ("BOOKING",dict(sessions=10,booking_rate=1,visit_rate=1,purchase_rate=1,price=1)),
                ("SUBSCRIPTION",dict(opening=6,new=2,lost=3,monthly_price=2)),
                ("SERVICE",dict(trials=10,meeting_rate=1,win_rate=1,price=1)),
                ("B2B",dict(sessions=10,inquiry_rate=1,qualified_rate=1,meeting_rate=1,win_rate=1,price=1))):
            self.assertEqual(funnel(model,values,target=100)["revenue"],10)
        self.assertEqual(funnel("EC",dict(sessions=10,purchase_rate="0.5",order_value=3),
                                target=10)["required_input"],7)

    def test_scenarios_and_version(self):
        data={k:[dict(sales=10,receipts=2 if k=="WEAK" else 10,payments=5,hours=3,wins=1,visits=4)
                 for _ in range(12)] for k in ("STRONG","BASE","WEAK")}
        original=plan(data,0,0,4)["scenarios"]
        data["BASE"][0]["sales"]=11
        self.assertEqual(original["BASE"]["quarters"][0]["sales"],30)
        self.assertEqual(original["BASE"]["years"][0]["sales"],120)
        self.assertEqual(original["BASE"]["years"][0]["cash"],60)
        self.assertEqual(original["BASE"]["years"][0]["rate"],Decimal("0.25"))
        self.assertTrue(original["WEAK"]["years"][0]["holds"])
        self.assertEqual(plan(data,0,0,4)["scenarios"]["BASE"]["years"][0]["sales"],121)
        with self.assertRaises(Rejected):
            plan(data,0,0,4,kgi="HIRES")

    def test_monthly_research_conflicts_and_missing(self):
        src=[dict(type=kind,accessed=PERIOD,source=str(i),confidence="0.7",topic="demand",fact=str(i))
             for i,kind in enumerate(("PRIMARY","SECONDARY"))]
        r=research(PERIOD,src,"hyp","meaning","next")
        self.assertEqual((len(r["recipients"]),r["conflicts"]),(6,["demand"]))
        with self.assertRaises(Rejected):
            research(NOW[:10],src,"hyp","meaning","next")
        self.assertEqual(research(NOW[:10],[],None,None,None,reason="budget",
                                  retry="2027-01-01")["status"],"MISSING")

    def test_channel_holds(self):
        brief={k:k for k in "id kgi kpi ksf kai hypothesis owner success failure stop verification rollback research asset".split()}
        brief.update(due=PERIOD,cost=10,hours=2,channel="ADS")
        rules=dict(measurement=True,consent=True,stock=3,available_slots=2,margin=1,budget=10,rights=True)
        for key in rules:
            self.assertEqual(action(brief,**{**rules,key:0})["status"],"HOLD")
        details=dict(platform="test",account="test",campaign="a",group="b",ad="c",creative="d",
                     lp_version=1,bid=2,before=4,after=5)
        self.assertEqual(channel_plan(brief,details,**rules)["status"],"DRAFT")
        with self.assertRaises(Rejected):
            channel_plan(brief,dict(details,after=11),**rules)

    def test_crm_scope_and_consent(self):
        crm=CRM(A)
        crm.consent(A,"p","news",PERIOD,True)
        self.assertTrue(crm.permitted(A,"p","news",PERIOD))
        self.assertFalse(crm.permitted(A,"p","other",PERIOD))
        crm.consent(A,"p","news",PERIOD,False)
        self.assertFalse(crm.permitted(A,"p","news",PERIOD))
        with self.assertRaises(Rejected):
            crm.permitted(B,"p","news",PERIOD)
        for k in ("LEAD","WON","REPEAT","CHURN"):
            crm.record(A,k,"p",k,"SNS")
        self.assertEqual(crm.feedback(A,"SNS"),dict(leads=1,won=1,repeat=1,retention=0,destination="SNS"))
