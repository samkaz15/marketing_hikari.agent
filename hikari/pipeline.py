"""Two isolated synthetic engagements, from a lead to a versioned 31-tab review."""
import argparse
from contextlib import closing
from dataclasses import replace
from pathlib import Path

from . import agents, analytics, creative, planning, reports, sales
from .connectors import GAReader, READ, gmail_delivery, SEND
from .contracts import HQ, OUTPUTS, digest, require, encode, decode
from .demo import A, B, NOW, PERIOD, CHECKS, EXPIRY, grant, daily, definition, reviewed
from .fixtures import TODAY, DUE, HOLIDAYS, contract, website, lp
from .ledger import EMS, open_local, verify_audit
from .operations import backup, isolate, health, Calendar
from .pmo import Projects, procurement, schedule
from .schema import TABS

CASES = ((A,"青葉工房","製造業","見積依頼",1000,10,20,100000),
         (B,"朝凪教室","教育","体験予約",800,24,32,12000))


class LocalTeam:
    def __init__(self, scope, instructions=None):
        self.scope,self.instructions,self.results=scope,instructions,{}

    def run(self, role, **inputs):
        project=self.scope if role.startswith("PJ-") or role=="HQ-06" else HQ
        access=replace(grant(project,role),columns=tuple(inputs))
        event="task-"+role
        request=dict(schema_version="1.0",run_id="trial",task_id=event,agent_id=role,
            client_id=project.client,project_id=project.project,purpose=access.purpose,
            authority_scope=access.authority(),kind="ANALYSIS",approval_required=True,
            created_at=NOW,error_reason=None,status="DRAFT",budget_scope=[{"exempt":"offline_analysis"}],
            period=dict(start=PERIOD,end=NOW[:10],source_timezone="Asia/Tokyo",reporting_timezone="Asia/Tokyo"),
            input_refs=[dict(source_id="synthetic",revision=1,hash=digest(inputs),observed_at=NOW,
                             expires=EXPIRY,client_id=project.client,project_id=project.project,
                             purpose=access.purpose,columns=list(inputs))],**{k:[] for k in OUTPUTS})
        result=agents.execute(request,access,NOW,inputs,instructions=self.instructions)
        self.results[role]=result["envelope"]["artifacts"][0]["hash"]
        return result["analysis"]


def outreach(db, team, company, goal):
    office=sales.Sales(db)
    deals=sales.Deals(db)
    points=[22,18,19,12,9,8]
    checks=dict(verified=True,terms=True,permission=True,fresh=True,lawful=True)
    lead=team.run("HQ-10",points=points,checks=checks)
    contact="2026-11-01T09:00:00+09:00"
    msg=dict(account="demo-mail",thread="initial",request="contact",template="letter-v1",
             sender="sender@example.invalid",to="contact@example.invalid",company="fixture",when=contact,
             reply_to=None,**sales.draft(company,"問い合わせの流れを調べました",
                          goal+"の手順を短くできる","改善例をご紹介します","検証担当","返信でお知らせください"))
    office.poll(msg["account"],contact,[])
    require(lead==deals.qualify(msg["company"],msg["to"],"synthetic",contact,points,checks),
            "lead_mismatch")
    op=sales.intent_for(msg,1)
    for bucket in op.buckets:
        office.sim.configure(bucket,10,0,contact)
    office.sim.approve("synthetic-send",op,2,contact,EXPIRY,actor="MANAGER",
                       reviewer="reviewer",author="writer",checks=CHECKS)
    office.enqueue(op,msg,lead,"synthetic-send",contact,CHECKS,2)
    transport=lambda path,payload:(200,{"id":"local-receipt"})
    deliver=gmail_delivery(transport,msg["sender"],msg["to"],digest(msg),permissions=(SEND,))
    outcome=office.dispatch(op,msg,lead,contact,CHECKS,2,deliver)
    category=office.receive(msg["account"],"2026-11-01T10:00:00+09:00",message="reply",sender=msg["to"],
                            thread="initial",received="2026-11-01T09:50:00+09:00",text="日程を相談したいです")
    proofs=["assessment",op.key,"received","reply","meeting","proposal-v1",
            "won-doc","invoice","paid"]
    for i,stage in enumerate(sales.STAGES):
        at="2026-11-01T"+("09","09","09","10","11","12","13","13","13")[i]+":00:00+09:00"
        deals.advance("opportunity",msg["company"],"sale-"+str(i),stage,at,proofs[i],
                      300000 if stage in ("WON","INVOICED","RECEIPT") else 0)
    events=deals.history("opportunity")
    return lead, outcome, category, sales.cohort(events,PERIOD[:7])


def measure(db,scope,sessions,conversions,goal):
    def source(path, request):
        counts=[sessions//30 + (i<sessions%30) for i in range(30)]
        return 200, dict(metadata={"timeZone":"Asia/Tokyo"},dimensionHeaders=[{"name":"date"}],
              metricHeaders=[{"name":"sessions"}],rowCount=30,rows=[
              dict(dimensionValues=[{"value":f"202611{i:02}"}],metricValues=[{"value":str(n)}])
              for i,n in enumerate(counts,1)])
    reader=GAReader(db,scope,"101" if scope==A else "202",source,permissions=(READ,),
                    expires=EXPIRY,limit=2,price=0,budget=0,retries=0)
    data=reader.read(scope,PERIOD,"2026-11-30",NOW)
    ems=EMS(db)
    admin,analyst=grant(HQ,"HQ-03"),grant(scope)
    for access in (admin,analyst):
        ems.authorize(access)
    reviewed(ems,"06",definition(),admin)
    for i,row in enumerate(data["rows"],1):
        n=conversions*i//30-conversions*(i-1)//30
        row["conversions"]=n
        reviewed(ems,"08",daily(i,n,row["sessions"],analyst),analyst)
    from decimal import Decimal
    monthly=ems.close_month(analyst,NOW,PERIOD,"CVR",1,"organic",target=str(Decimal(goal)/sessions),
                            expected_dates=[r["date"] for r in data["rows"]])
    return monthly,data


def channel_inputs(channel, **details):
    return dict(brief=dict(id="action-"+channel,kgi="CF",kpi="CVR",ksf="clarity",
        kai="review",hypothesis="reduce_steps",owner="planner",due="2026-12-08",
        success="target_met",failure="below_baseline",stop="broken_tracking",
        verification="controlled_test",channel=channel,rollback="restore_version",
        research="study",asset="hero",cost=10000,hours=6),
        details=details,measurement=True,consent=True,stock=50,available_slots=10,
        margin=50000,budget=15000,rights=True)


def run_case(case, db, instructions=None):
    scope,company,industry,goal,sessions,conversions,target,price=case
    team=LocalTeam(scope,instructions)
    run=team.run
    lead,outcome,reply,cohort=outreach(db,team,company,goal)
    needs,tasks=website()
    project=Projects(db).start(scope,"opportunity",contract(),tasks,"2026-11-01T14:00:00+09:00",
                            won=cohort["wins"]==1,approval="fixture-approval")
    workflow=procurement(needs,tasks,TODAY)
    timetable=schedule(tasks,workflow,TODAY,{"designer":{f"2026-11-0{i}":2 for i in range(3,7)}},HOLIDAYS)
    monthly,web=measure(db,scope,sessions,conversions,target)
    cap=dict(total=160,deductions=dict(sales=20,admin=20,leave=8),plan=84,actual=56,pending=28,safety=8)
    capacity=run("HQ-07",**cap)
    hours=run("PJ-12",**cap)
    portfolio=run("HQ-01",options=[dict(id="trial",hours=6,cost=10000,benefit=20000)],
                  available=capacity["bookable"],cash=30000)
    company_finance=run("HQ-02",revenue=300000,cogs=120000,sga=30000,invoiced=300000,
                   receipts=cohort["cash"],payments=110000,opening_ar=0,adjustment=0,direct_cost=120000,
                   allocated_fixed=30000,actual_hours=56)
    client=run("PJ-02",sales=price*conversions,cogs=price*conversions//2,variable_cost=price*conversions//3,
               cash_in=price*conversions,cash_out=price*conversions//2,
               baseline_cf=price*conversions//2-10000,baseline_method="ESTIMATE")
    assessment=run("PJ-04",actual=monthly["actual_value"],target=monthly["target_value"])
    run("HQ-03",actual=company_finance["operating_profit"],target=180000)
    bridge=run("PJ-01",sessions=sessions,cvr=monthly["actual_value"],improved=monthly["target_value"],
               win="0.2",price=price,margin="0.5")
    strategy=run("PJ-05",scenarios={k:[dict(sales=n,receipts=n,payments=100000,hours=30,wins=2,visits=80)
                  for _ in range(12)] for k,n in (("STRONG",180000),("BASE",125000),("WEAK",90000))},
                  opening=50000,floor=0,capacity=40)
    research=run("PJ-03",month=PERIOD,sources=[dict(type="PRIMARY",source="study",topic="form",
                 accessed=TODAY,fact="申込前の質問が多い",confidence="0.7")],
                 hypothesis="入力負担が離脱につながる",implication="手順を先に示す",recommendation="フォームを比較する")
    sns=run("PJ-06",**channel_inputs("SNS",platform="Instagram",audience=industry,date=TODAY,
            format="video",hook=goal+"の手順",script="対象条件と手続きの説明",copy="手順を見る",cta=goal,music_rights="none"))
    site=run("PJ-07",**channel_inputs("WEB",page="top",search_intent=goal,title=goal+"の流れ",
             link="form",conversion=goal,tracking="cv"))
    params=channel_inputs("ADS",platform="Google",account="sandbox",campaign="demo",
                          group="core",ad="ad-a",creative="hero",lp_version=1,bid=50,before=8000,after=10000)
    ad=run("PJ-08",**params)
    run("HQ-04",**params)
    page=run("PJ-09",data=dict(lp(),cta=goal,ad_cta=goal,headline=goal+"の流れ"),day=TODAY)
    crm=run("PJ-10",events=[dict(event=k,person="sample",kind=k,channel="SNS")
                             for k in ("LEAD","WON","REPEAT")],channel="SNS")
    observations=[dict(id=str(i),stratum=["social","24h"],value=v,num=i,den=10) for i,v in
                  enumerate([8000,12000,10000,9000,11000,500000,12000,13000,10000,15000])]
    stats=run("PJ-11",observations=observations)
    changes=run("HQ-05",before=dict(sessions=sessions,cvr=monthly["actual_value"]),
                 after=dict(sessions=sessions,cvr=monthly["target_value"]))
    lesson=dict(result="UNKNOWN",sample=sessions,repeated=False,counterevidence="selection_bias")
    learning=run("PJ-14",**lesson)
    run("HQ-09",**lesson)
    evaluation=run("PJ-13",author="PJ-04",evidence=monthly,conditions=dict(totals=True,
                 same_version=monthly["metric_version"]==1, identity=monthly["project_id"]==scope.project))
    audit=run("HQ-08",author="HQ-05",evidence=verify_audit(db),conditions=dict(
               checks=evaluation["audit_result"]=="PASS",reconciled=health(db)["unknown"]==0))
    sample=sales.forecast(1000,"0.05","0.4","0.25",300000,"0.6")
    trial=creative.Experiment("subject",["v1","v2"],PERIOD,TODAY,100,"0.02",unit="company")
    trial.assign("fixture",PERIOD)
    experiment=trial.evaluate(TODAY,measurement=True,margin=True,rights=True,within_budget=True)
    rows=[dict(portfolio=portfolio,goal=assessment,drivers=changes),dict(name=company,industry=industry),
          dict(contract=project["contract"]["contract"],state=project["status"]),company_finance,client,
          strategy,definition(),monthly,dict(rows=web["rows"]),sns,dict(site,source=web["source"]),ad,
          page,crm,research,stats,dict(schedule=timetable),hours,project["contract"],dict(assets=needs),
          learning,audit,dict(bridge=bridge,action=site),cohort,lead,
          dict(opportunity=project["opportunity"],forecast=sample),dict(result=outcome),dict(category=reply),
          dict(template="letter-v1",version=1),experiment,
          dict(stopped=db.execute("SELECT count(*) FROM suppressed").fetchone()[0])]
    frames={f"{i:02}":reports.frame(scope,PERIOD,f"{i:02}",data) for i,data in enumerate(rows)}
    release=reports.Releases(db).publish(scope,PERIOD,frames,NOW,approved_hash=reports.manifest(
                scope,PERIOD,frames),approval="monthly-review",reviewer="HQ-08")
    views={period:run("HQ-06",release=release,period=period) for period in sorted(reports.PERIODS)}
    require(team.results.keys()==agents.AGENTS.keys(),"incomplete_team")
    return dict(company=company,industry=industry,goal=goal,price=price,views=views,
                release=release,roles=team.results)


def generate(out, prompts=None):
    instructions=agents.load_instructions(prompts) if prompts else None
    out.mkdir(parents=True,exist_ok=True)
    results=[]
    for i,case in enumerate(CASES,1):
        folder=out/("case-"+str(i))
        folder.mkdir(exist_ok=True)
        with closing(open_local()) as db, closing(open_local()) as recovery:
            result=run_case(case,db,instructions)
            restored=isolate(recovery,backup(db,recovery),NOW)
        (folder/"dashboard.html").write_text(reports.dashboard(result["release"]),encoding="utf-8")
        (folder/"internal.json").write_text(encode(result["release"]),encoding="utf-8")
        (folder/"brief.json").write_text(encode({k:result[k] for k in
            ("company","industry","goal","price","views")}),encoding="utf-8")
        results.append(dict(case=i,agents=len(result["roles"]),tabs=len(result["release"]["tabs"]),
            manifest=result["release"]["manifest"],recovery=restored["state"],unknown=restored["unknown"]))
    return results


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out",type=Path,default=Path("outputs/local"))
    parser.add_argument("--instructions",type=Path)
    args=parser.parse_args()
    print(encode(generate(args.out,args.instructions)))
