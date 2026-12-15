"""Scenario planning, monthly research, channel decisions and consent-scoped CRM."""
from decimal import Decimal, ROUND_CEILING
from .contracts import HQ, digest, identifier, iso_date, require, decimal
from .metrics import divide
from .pmo import nonnegative

RECEIVERS = ("PJ-01","PJ-02","PJ-04","PJ-09","PJ-08","PJ-06")
MODELS = {
    "EC": ("sessions","purchase_rate","order_value"),
    "B2B": ("sessions","inquiry_rate","qualified_rate","meeting_rate","win_rate","price"),
    "BOOKING": ("sessions","booking_rate","visit_rate","purchase_rate","price"),
    "SERVICE": ("trials","meeting_rate","win_rate","price"),
    "SUBSCRIPTION": ("active","monthly_price"),
}


def funnel(model, factors, target=None):
    require(model in MODELS, "model")
    values = dict(factors)
    if model == "SUBSCRIPTION":
        values["active"] = nonnegative(values["opening"]) + nonnegative(values["new"]) - nonnegative(values["lost"])
    first, *rest = MODELS[model]
    multiplier = Decimal(1)
    stages = {first: nonnegative(values[first])}
    for key in rest:
        value = nonnegative(values[key])
        require(not key.endswith("_rate") or value <= 1, "rate")
        multiplier *= value
        stages[key] = stages[first] * multiplier
    required = None if target is None or multiplier == 0 else (
        nonnegative(target)/multiplier).to_integral_value(rounding=ROUND_CEILING)
    return dict(stages=stages, revenue=stages[first] * multiplier, required_input=required)


def sensitivity(sessions, cvr, improved, win, price, margin):
    require(nonnegative(margin) <= 1, "margin")
    def scenario(rate):
        stages = funnel("B2B",dict(sessions=sessions,inquiry_rate=rate,qualified_rate=1,
                                   meeting_rate=1,win_rate=win,price=price))["stages"]
        return dict(inquiries=stages["inquiry_rate"], wins=stages["win_rate"],
                    revenue=stages["price"], gross=stages["price"]*decimal(margin))
    a, b = scenario(cvr), scenario(improved)
    return dict(base=a, change=b, delta={k:b[k]-a[k] for k in a}, incremental_cf=None)


def plan(scenarios, opening, floor, capacity, *, kgi="CF", alternative_approval=None):
    require(set(scenarios)=={"STRONG","BASE","WEAK"}, "scenarios")
    require(kgi=="CF" or alternative_approval, "alternative_kgi")
    count = len(scenarios["BASE"])
    require(count in (12,24,36), "horizon")
    def roll(rows):
        return dict(sales=sum(x["sales"] for x in rows), cash=rows[-1]["cash"],
                    rate=divide(sum(x["wins"] for x in rows),sum(x["visits"] for x in rows)).amount,
                    holds=[x["month"] for x in rows if x["hold"]])
    result = {}
    for name, months in scenarios.items():
        require(len(months)==count,"horizon")
        cash, rows = decimal(opening), []
        for i, m in enumerate(months,1):
            cash += nonnegative(m["receipts"]) - nonnegative(m["payments"])
            require(nonnegative(m["wins"]) <= nonnegative(m["visits"]), "impossible_count")
            held = cash < decimal(floor) or nonnegative(m["hours"]) > nonnegative(capacity)
            rows.append(dict(month=i,cash=cash,hold=held,sales=nonnegative(m["sales"]),
                             wins=decimal(m["wins"]),visits=decimal(m["visits"])))
        result[name] = dict(months=rows, quarters=[roll(rows[i:i+3]) for i in range(0,count,3)],
                            years=[roll(rows[i:i+12]) for i in range(0,count,12)])
    return dict(kgi=kgi,scenarios=result,version=digest(scenarios),status="DRAFT")


def research(month, sources, hypothesis, implication, recommendation, *, reason=None, retry=None):
    require(iso_date(month).day==1, "month_start")
    if not sources:
        require(reason and retry and iso_date(retry) >= iso_date(month), "missing_followup")
        return dict(month=month,status="MISSING",reason=reason,owner="PJ-03",retry=retry,
                    impact="REVIEW_REQUIRED",recipients=[])
    require(hypothesis and implication and recommendation,"missing_interpretation")
    facts, by_topic = [], {}
    for src in sources:
        require(iso_date(src["accessed"]).replace(day=1).isoformat()==month
                and src["type"] in ("PRIMARY","SECONDARY") and src["fact"]
                and 0 <= decimal(src["confidence"]) <= 1, "invalid_evidence")
        identifier(src["source"])
        by_topic.setdefault(src["topic"],set()).add(src["fact"])
        facts.append({k:src[k] for k in ("type","source","accessed","confidence","topic","fact")})
    return dict(month=month,status="REVIEW" if any(len(v)>1 for v in by_topic.values()) else "READY",
                conflicts=sorted(k for k,v in by_topic.items() if len(v)>1),facts=facts,
                hypothesis=hypothesis, implication=implication,recommendation=recommendation,
                recipients=list(RECEIVERS),fingerprint=digest(facts))


def action(brief, *, measurement, consent, stock, available_slots, margin, budget, rights):
    for field in ("id","kgi","kpi","ksf","kai","hypothesis","owner","due","success",
                  "failure","stop","verification","channel","rollback","research","asset"):
        require(brief.get(field),"action_details")
    iso_date(brief["due"])
    require(brief["channel"] in ("SNS","WEB","ADS","LP","CRM"), "channel")
    reasons = [name for name,ok in (("MEASUREMENT",measurement is True),
        ("CONSENT",consent is True), ("RIGHTS",rights is True),
        ("STOCK",nonnegative(stock)>0), ("SLOTS",nonnegative(available_slots)>0),
        ("MARGIN",decimal(margin)>0), ("BUDGET",nonnegative(brief["cost"]) <= nonnegative(budget)))
        if not ok]
    nonnegative(brief["hours"])
    return dict(brief, status="HOLD" if reasons else "DRAFT", reasons=reasons, version=digest(brief))


def channel_plan(brief, details, **constraints):
    required = {
        "SNS":("platform","audience","date","format","hook","script","copy","cta","music_rights"),
        "WEB":("page","search_intent","title","link","conversion","tracking"),
        "ADS":("platform","account","campaign","group","ad","creative","lp_version","bid","before","after"),
        "LP":("offer","variant","cta","experiment"),
        "CRM":("segment","purpose","frequency","timing","template")}
    require(brief["channel"] in required and all(details.get(k) is not None
            for k in required[brief["channel"]]),"incomplete_channel")
    if brief["channel"]=="ADS":
        require(nonnegative(details["after"]) <= nonnegative(constraints["budget"]),"ad_ceiling")
    return action(dict(brief,details=details),**constraints)


class CRM:
    def __init__(self, scope):
        require(scope != HQ,"crm_scope")
        self.scope, self.people, self.events = scope, {}, {}

    def consent(self, scope, person, purpose, expires, granted):
        require(self.scope==scope and type(granted) is bool,"crm_scope")
        iso_date(expires)
        self.people[identifier(person),identifier(purpose)] = (expires,granted)

    def permitted(self,scope,person,purpose,day):
        require(self.scope==scope,"crm_scope")
        expiry, allowed = self.people.get((person,purpose),(None,False))
        return allowed and iso_date(day) <= iso_date(expiry)

    def record(self,scope,event,person,kind,channel):
        require(self.scope==scope and kind in ("LEAD","WON","REPEAT","CHURN"),"crm_event")
        row = identifier(person), kind, identifier(channel)
        require(self.events.get(identifier(event),row)==row,"event_conflict")
        self.events[event]=row

    def feedback(self,scope,channel):
        require(self.scope==scope,"crm_scope")
        groups = {k:{p for p,kind,ch in self.events.values() if ch==channel and k==kind}
                  for k in ("LEAD","WON","REPEAT","CHURN")}
        won = groups["WON"] & groups["LEAD"]
        return dict(leads=len(groups["LEAD"]),won=len(won),repeat=len(groups["REPEAT"] & won),
                    retention=divide(len(won-groups["CHURN"]),len(won)).amount,
                    destination=channel)
