"""Role-bound local analysis. Only a trusted host registers evidence and private instructions."""
from pathlib import Path
import re

from .contracts import (AGENTS, HQ, OUTPUTS, identifier, encode, decode, digest, require,
                        validate_request, validate_output)
from . import analytics, creative, metrics, planning, pmo, sales, reports


def load_instructions(folder):
    """Load local sections in memory. Do not export or log their contents."""
    root=Path(folder)
    common=(root/"AGENT_CONTRACT.md").read_text(encoding="utf-8")
    header=re.search(r"(?ms)^## 全24プロンプトの必須前文\s+(.+?)^## ",common)
    require(header and header[1].strip(), "missing_preamble")
    result={}
    for filename in ("HQ_AGENT_PROMPTS.md","PROJECT_AGENT_PROMPTS.md"):
        source=(root/filename).read_text(encoding="utf-8")
        for match in re.finditer(r"(?ms)^## ((?:HQ|PJ)-\d\d)\s+(.+?)(?=^## |\Z)",source):
            name,body=match.groups()
            require(name in AGENTS and name not in result and all(k in body for k in
                    ("入力と前提","判断手順","出力形式","記録候補と引継ぎ","禁止・上申","完了・実行条件")),
                    "invalid_role")
            result[name]=header[1].strip()+"\n\n"+body.strip()
    require(result.keys()==AGENTS.keys(),"incomplete_registry")
    return result


def portfolio(options, available, cash):
    ranked=[]
    for opt in options:
        hours, cost = pmo.nonnegative(opt["hours"]), pmo.nonnegative(opt["cost"])
        require(hours>0,"missing_hours")
        gain=metrics.decimal(opt["benefit"])-cost
        ranked.append(dict(id=identifier(opt["id"]),net=gain,per_hour=gain/hours,
                           hours=hours,cost=cost))
    ranked.sort(key=lambda x:(-x["per_hour"],x["id"]))
    free,money=pmo.nonnegative(available),pmo.nonnegative(cash)
    for row in ranked:
        chosen=row["net"]>0 and row["hours"]<=free and row["cost"]<=money
        row["decision"]="CANDIDATE" if chosen else "HOLD"
        if chosen:
            free-=row["hours"]
            money-=row["cost"]
    return dict(options=ranked,remaining_hours=free,remaining_cash=money)


def review(author, evidence, conditions):
    require(author in AGENTS and evidence and conditions,"audit_input")
    issues=[k for k,v in conditions.items() if v is not True]
    return dict(issues=issues,audit_result="HOLD" if issues else "PASS",evidence=digest(evidence))


def knowledge_check(result, sample, repeated, counterevidence):
    require(result in ("SUCCESS","FAILURE","UNKNOWN") and counterevidence, "knowledge_evidence")
    return dict(result=result,confidence="UNVERIFIED" if not sample or result=="UNKNOWN" else
                "HIGH" if repeated else "MEDIUM", counterevidence=counterevidence)


def crm_summary(events, channel, scope):
    crm=planning.CRM(scope)
    for event in events:
        crm.record(scope,**event)
    return crm.feedback(scope,channel)


HANDLERS = {
    "HQ-01":portfolio,"HQ-02":metrics.company,"HQ-03":metrics.assess,
    "HQ-04":planning.channel_plan,"HQ-05":analytics.decompose,"HQ-06":reports.client_report,
    "HQ-07":pmo.capacity,"HQ-08":review,"HQ-09":knowledge_check,"HQ-10":sales.assess_lead,
    "PJ-01":planning.sensitivity,"PJ-02":metrics.client,"PJ-03":planning.research,
    "PJ-04":metrics.assess,"PJ-05":planning.plan,"PJ-06":planning.channel_plan,
    "PJ-07":planning.channel_plan,"PJ-08":planning.channel_plan,"PJ-09":creative.landing_page,
    "PJ-10":crm_summary,"PJ-11":analytics.anomalies,"PJ-12":pmo.capacity,
    "PJ-13":review,"PJ-14":knowledge_check,
}
require(HANDLERS.keys()==AGENTS.keys(),"missing_handler")


def execute(request, grant, now, evidence, *, instructions=None, inference=None):
    """One approved input version per task. Output is a draft with no tools or side effects."""
    validate_request(request,grant,now)
    refs=request["input_refs"]
    require(len(refs)==1, "single_source_required")
    ref=refs[0]
    require(set(evidence)==set(ref["columns"]) and digest(evidence)==ref["hash"],"evidence_mismatch")
    role=grant.agent
    args=dict(evidence)
    if role in ("HQ-08","PJ-13"):
        require(args["author"]!=role,"self_audit")
    expected={"PJ-06":"SNS","PJ-07":"WEB","PJ-08":"ADS","HQ-04":"ADS"}
    if role in expected:
        require(args["brief"]["channel"]==expected[role],"wrong_channel")
    if role in ("HQ-06","PJ-10"):
        require(grant.scope!=HQ and "scope" not in args,"project_grant_required")
        args["scope"]=grant.scope
    result=HANDLERS[role](**args)
    # Serializing the input as data keeps text separate from the system instruction.
    output=decode(encode(request))
    if inference:
        require(instructions and instructions.keys()==AGENTS.keys() and instructions[role],
                "private_instructions_required")
        # Presentation receives only the numeric client projection, including in model mode.
        material={} if role=="HQ-06" else evidence
        candidate=inference(instructions[role],encode(dict(evidence=material,computed=result)))
        require(set(candidate)<=set(OUTPUTS)-{"artifacts"},"control_field_changed")
        output.update(candidate)
    output["artifacts"]=[dict(kind="ANALYSIS",revision=1,reference=ref["source_id"],
                              hash=digest(result),visibility="PRIVATE")]
    validate_output(request,output)
    return dict(envelope=output,analysis=result)
