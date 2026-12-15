"""Attribution is an allocation, never an estimate of causal lift."""
from collections import defaultdict
from datetime import timedelta
from decimal import Decimal
from math import prod
from statistics import mean, median, stdev

from .contracts import decimal, digest, identifier, iso_date, require, timestamp
from .metrics import divide
from .pmo import nonnegative


def unique(rows):
    seen = {}
    for row in rows:
        key = identifier(row["id"])
        require(key not in seen or seen[key] == row, "conflicting_event")
        seen[key] = row
    return list(seen.values())


def attribute(orders, touches, claims, refunds, *, window, model, rates=()):
    require(type(window) is int and 0 < window <= 365 and model in ("LAST_NON_DIRECT", None),
            "attribution_rules")
    orders = {o["id"]:o for o in unique(orders)}
    touches, claims, refunds = map(unique, (touches, claims, refunds))
    require(all(x["order"] in orders for x in claims+refunds), "unmatched_event")
    fx = {}
    for r in rates:
        require(r.get("approval") and decimal(r["jpy_per_unit"]) > 0 and r["currency"]!="JPY",
                "currency_basis")
        key = r["currency"], iso_date(r["date"]).isoformat()
        require(key not in fx, "conflicting_rate")
        fx[key] = r
    totals, rows, pending = defaultdict(Decimal), [], []
    for oid, order in orders.items():
        t = timestamp(order["at"])
        amount = nonnegative(order["amount"])
        changes = [r for r in refunds if r["order"] == oid]
        require(all(r["currency"] == order["currency"] and timestamp(r["at"]) >= t for r in changes),
                "invalid_refund")
        net = amount - sum(nonnegative(r["amount"]) for r in changes)
        require(net >= 0,"excess_refund")
        candidates = [v for v in touches if model and order.get("consent") is True
                      and v["subject"] == order["subject"] and v["consent"] is True
                      and v["channel"] not in {"direct","unknown"} and v["kind"]=="CLICK"
                      and t-timedelta(days=window) <= timestamp(v["at"]) <= t]
        latest = max((timestamp(v["at"]) for v in candidates),default=None)
        channels = {v["channel"] for v in candidates if timestamp(v["at"])==latest}
        source = next(iter(channels)) if len(channels)==1 else "unknown"
        rate = fx.get((order["currency"],t.date().isoformat()))
        if order["currency"]=="JPY":
            factor = Decimal(1)
        elif rate:
            factor = decimal(rate["jpy_per_unit"])
        else:
            pending.append(dict(order=oid,currency=order["currency"],net=net))
            continue
        totals[source] += net * factor
        rows.append(dict(order=oid,channel=source,gross=amount*factor,net=net*factor,
                         refund_ids=[r["id"] for r in changes],rate=rate["approval"] if rate else None))
    return dict(order_count=len(orders), claims=len(claims), allocations=rows, model=model,
                pending=pending, jpy=dict(totals), net=sum(totals.values()), causal=False)


def percentile(values, p):
    x = (len(values)-1)*decimal(p)
    i = int(x)
    return values[i] + (x-i)*(values[min(i+1,len(values)-1)]-values[i])


def summarize(rows):
    values = [r["value"] for r in rows]
    if not values:
        return dict(count=0, total=0, average=None, median=None, ratio=None)
    avg = mean(values)
    std = stdev(values) if len(values)>1 else None
    trim = len(values)//10
    return dict(count=len(rows),total=sum(values),average=avg,median=median(values),
                stdev=std,cv=std/avg if avg>0 and std is not None else None,
                trimmed=mean(sorted(values)[trim:len(values)-trim]),
                ratio=divide(sum(r["num"] for r in rows),sum(r["den"] for r in rows)).amount)


def anomalies(observations, decisions=(), *, minimum=10, sparse=False):
    require(observations and minimum>=4, "empty_sample")
    raw = unique(observations)
    require(len(raw)==len(observations),"duplicate_observation")
    by_id = {r["id"]:dict(r,value=decimal(r["value"]),num=decimal(r["num"]),
                          den=nonnegative(r["den"])) for r in raw}
    excluded, reviewed = set(), set()
    for d in decisions:
        key = d["id"]
        require(key in by_id and d.get("approval") and d.get("reason") and key not in reviewed,
                "decision_evidence")
        reviewed.add(key)
        if d["kind"]=="ERROR":
            by_id[key] = dict(by_id[key],value=decimal(d["value"]),num=decimal(d["num"]),
                              den=nonnegative(d["den"]))
        else:
            require(d["kind"] in ("VIRAL","PROMO","SPEND"), "protected_observation")
            excluded.add(key)
    rows = list(by_id.values())
    mixed = len({digest(r["stratum"]) for r in rows}) != 1
    values = sorted(r["value"] for r in rows)
    q1,q3 = (percentile(values,p) for p in ("0.25","0.75"))
    iqr, center = q3-q1, median(values)
    mad = median([abs(v-center) for v in values])
    hold = mixed or sparse or len(rows)<minimum or not iqr or not mad
    require(not (excluded and hold), "insufficient_baseline")
    flags = {}
    for r in rows:
        v = r["value"]
        z = Decimal("0.6745")*(v-center)/mad if mad else None
        if not hold and (v < q1-Decimal("1.5")*iqr or v > q3+Decimal("1.5")*iqr or abs(z)>Decimal("3.5")):
            flags[r["id"]] = dict(iqr=v<q1-Decimal("1.5")*iqr or v>q3+Decimal("1.5")*iqr,
                                  modified_z=z, mad=abs(z)>Decimal("3.5"),
                                  contribution=divide(v,sum(values)).amount)
    return dict(raw_hash=digest(raw),raw_count=len(raw),q1=q1,q3=q3,mad=mad,candidates=flags,
                status="HOLD" if hold else "REVIEW" if flags else "OK",excluded=sorted(excluded),
                all=summarize(rows),normal=summarize([r for r in rows if r["id"] not in excluded]))


def decompose(before, after):
    require(before and before.keys()==after.keys(),"different_factors")
    def result(values):
        return prod(decimal(x) for x in values.values())
    base = result(before)
    delta = result(after) - base
    changes = {k: result({**before,k:v})-base for k,v in after.items()}
    return dict(delta=delta,single=changes,interaction=delta-sum(changes.values()))
