from dataclasses import replace
from unittest import TestCase
from unittest.mock import Mock

from hikari.agents import execute
from hikari.contracts import AGENTS, Rejected, digest
from hikari.demo import NOW, grant
from hikari.sales import research_queue
from hikari.services import DISCOVERY, inference_for, model_for, verify_account
from tests.test_contracts import request

MODELS = dict(advanced="complex",routine="simple")


class Services(TestCase):
    def test_all_roles_and_purpose(self):
        for agent in AGENTS:
            expected = "complex" if agent in ("HQ-01","PJ-01","PJ-05") else "simple"
            self.assertEqual(model_for(agent,"daily",MODELS),expected)
        self.assertEqual(model_for("PJ-02","mid_term_plan",MODELS),"complex")
        with self.assertRaises(Rejected):
            model_for("unknown","daily",MODELS)

    def test_no_charge_when_unset_or_stopped(self):
        transport=Mock()
        for cap in [None,0,False,10]:
            f=inference_for(grant(),dict(models=MODELS,api_budget_yen=cap),
                            lambda k:"dummy",lambda *a:False,transport)
            with self.assertRaises(Rejected):
                f("test","{}")
        transport.assert_not_called()

    def test_inference_end_to_end(self):
        access=replace(grant(),columns=("actual","target"))
        msg=request()
        data=dict(actual=100,target=80)
        msg["input_refs"][0].update(columns=list(data),hash=digest(data))
        reserve=Mock(return_value=True)
        answer=dict(status="completed",output=[dict(type="message",role="assistant",
                content=[dict(type="output_text",text='{"findings":[]}')])])
        transport=Mock(return_value=answer)
        inference=inference_for(access,dict(models=MODELS,api_budget_yen=1),
                                lambda k:"dummy",reserve,transport)
        output=execute(msg,access,NOW,data,instructions=dict.fromkeys(AGENTS,"test"),inference=inference)
        self.assertEqual(output["envelope"]["status"],"DRAFT")
        payload=transport.call_args.kwargs["payload"]
        self.assertEqual(payload["model"],"simple")
        self.assertFalse(payload["store"])
        self.assertEqual(reserve.call_count,1)

    def test_incomplete_or_policy_response(self):
        for status,raw in [("incomplete","{}"),("completed",'{"status":"APPROVED"}'),
                           ("completed",'{"artifacts":[]}'),("completed","42")]:
            fixture=dict(status=status,output=[dict(type="message",role="assistant",
                        content=[dict(type="output_text",text=raw)])])
            infer=inference_for(grant(),dict(models=MODELS,api_budget_yen=1),
                                lambda k:"dummy",lambda *a:True,Mock(return_value=fixture))
            with self.assertRaises(Rejected):
                infer("instruction","{}")

    def test_every_discovery_uses_bound_account(self):
        subject="fictional_resource"
        fixtures={
            "ga4":{"accountSummaries":[{"propertySummaries":[{"property":subject}]}]},
            "search_console":{"siteEntry":[{"siteUrl":subject}]},
            "tag_manager":{"account":[{"accountId":subject}]},
            "google_ads":{"resourceNames":[subject]},
            "meta_ads":{"data":[{"id":subject}]},
            "instagram":{"user_id":subject},
            "tiktok":{"data":{"user":{"open_id":subject}},"error":{"code":"ok"}},
            "x":{"data":{"id":subject}},
            "calendar":{"items":[{"id":subject}]},
            "gmail":{"emailAddress":"owner@example.invalid"},
            "sheets":{"spreadsheetId":subject},
            "drive":{"id":subject},
        }
        self.assertEqual(set(fixtures),set(DISCOVERY))
        for k,body in fixtures.items():
            with self.subTest(service=k):
                send=Mock(return_value=body)
                expected="owner@example.invalid" if k=="gmail" else subject
                ack=verify_account(k,expected,lambda s:"fake",lambda *a:True,send)
                self.assertEqual(ack["account"],digest(expected))
                self.assertEqual(send.call_args.args[0],DISCOVERY[k][0])
                self.assertNotIn("fake",send.call_args.args[1])
                wrong="other@example.invalid" if k=="gmail" else "different_resource"
                with self.assertRaisesRegex(Rejected,"account_mismatch"):
                    verify_account(k,wrong,lambda s:"fake",lambda *a:True,send)

    def test_endpoint_and_gate(self):
        tx=Mock()
        for service,expected in [("remote","bad"),("sheets","../alternate"),("gmail","a@example.invalid")]:
            with self.assertRaises(Rejected):
                verify_account(service,expected,lambda s:"fake",lambda *a:False,tx)
        tx.assert_not_called()

    def test_tiktok_provider_error_and_partial(self):
        for k,fixture in [("tiktok",{"error":{"code":"denied"}}),
                          ("ga4",{"accountSummaries":[],"nextPageToken":"more"})]:
            with self.assertRaises(Rejected):
                verify_account(k,"synthetic",lambda s:"fake",lambda *a:True,
                               Mock(return_value=fixture))

    def test_focus_requires_evidence(self):
        rule=dict(demand="visitors",focus="area-1",industries=["service"])
        lead=dict(area="area-1",industry="service",verified=True,demand="visitors",evidence="sample")
        candidates=[dict(lead,id="other",area="area-2"),dict(lead,id="preferred"),
                    dict(lead,id="check",verified=False)]
        q=research_queue(candidates,rule)
        self.assertEqual([x["id"] for x in q],["preferred","other","check"])
        self.assertEqual(q[-1]["stage"],"VERIFY")
        self.assertTrue(all("eligibility" not in x for x in q))
        with self.assertRaises(Rejected):
            research_queue(candidates*2,rule)


    def test_exclusion_precedes_allow_list(self):
        from hikari.services import account_allowed
        urls=["sc-domain:other.invalid","https://app.other.invalid/","https://current.invalid/"]
        cfg=dict(excluded_domains=["other.invalid"],accounts=dict(search_console=urls))
        self.assertEqual([account_allowed(cfg,"search_console",u) for u in urls],[False,False,True])
        self.assertFalse(account_allowed(cfg,"ga4","unbound"))
