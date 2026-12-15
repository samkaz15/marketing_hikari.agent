"""Project handover, contract revisions and finite-capacity scheduling."""
from datetime import timedelta
from decimal import Decimal
from graphlib import TopologicalSorter, CycleError

from .contracts import (HQ, Rejected, decimal, decode, digest, encode, identifier,
                        iso_date, require, timestamp, zone)
from .ledger import audit, transaction
from .metrics import divide

DAY = timedelta(days=1)


def nonnegative(n):
    n = decimal(n)
    require(n >= 0, "negative_quantity")
    return n


def working(day, holidays=()):
    return day.weekday() < 5 and day.isoformat() not in holidays


def remaining(start, due, holidays=(), done=False):
    if done:
        return None
    a, b = iso_date(start), iso_date(due)
    lo, hi = min(a, b), max(a, b)
    return (1 if a <= b else -1) * sum(working(lo + DAY * d, holidays)
                                       for d in range(1, (hi-lo).days + 1))


def sla(received, hours, holidays=(), opening=9, closing=18):
    require(0 <= opening < closing <= 24, "hours")
    t = timestamp(received).astimezone(zone("Asia/Tokyo"))
    minutes = nonnegative(hours) * 60
    require(minutes == int(minutes) and minutes <= 525600, "sla_range")
    delta = timedelta(minutes=int(minutes))
    while delta:
        day = t.replace(hour=0, minute=0, second=0, microsecond=0)
        end = day + timedelta(hours=closing)
        if not working(day.date(), holidays) or t >= end:
            t = day + DAY
            continue
        t = max(t, day + timedelta(hours=opening))
        step = min(delta, end - t)
        t += step
        delta -= step
    return t.isoformat()


def capacity(total, deductions, plan, actual, *, pending=0, safety=0, prospects=()):
    free = nonnegative(total) - sum(nonnegative(v) for v in deductions.values())
    require(free >= 0, "excess_deductions")
    balance = free - nonnegative(pending)
    weighted = gross = Decimal(0)
    for hours, p, reason in prospects:
        require(reason and nonnegative(p) <= 1, "probability_basis")
        gross += nonnegative(hours)
        weighted += nonnegative(hours) * decimal(p)
    return dict(available=free, planned=divide(nonnegative(plan), free).amount,
                realized=divide(nonnegative(actual), free).amount, balance=balance,
                bookable=max(0, balance - nonnegative(safety)), forecast=weighted,
                full_load=gross + decimal(pending), shortage=max(0, -balance))


def procurement(needs, tasks, as_of):
    """Connect each device-specific requirement to its consumers, then propagate holds."""
    keyset = set(tasks)
    require(len({n["id"] for n in needs}) == len(needs), "duplicate_need")
    graph = {identifier(k): set(t["after"]) for k, t in tasks.items()}
    require(all(deps <= keyset for deps in graph.values()), "unknown_dependency")
    blocked, seen = set(), set()
    for n in needs:
        key = identifier(n["task"])
        require(key in graph and key not in seen and tasks[key].get("need") == n["id"]
                and n["uses"] and all(k in graph and key in graph[k] for k in n["uses"]),
                "orphan_asset")
        seen.add(key)
        require(all(n.get(k) for k in ("page", "section", "device", "spec", "owner",
                                       "due", "method", "acceptance", "asset")), "asset_details")
        iso_date(n["due"])
        nonnegative(n["cost"])
        if not n["required"] and n.get("omit_approval") and n.get("omit_reason"):
            continue
        if not (n.get("accepted") and n.get("rights") and n.get("expires")
                and iso_date(n["expires"]) >= iso_date(as_of)):
            blocked.add(key)
    require(seen == {k for k, t in tasks.items() if t.get("need")}, "missing_need")
    try:
        order = list(TopologicalSorter({k: sorted(v) for k, v in graph.items()}).static_order())
    except CycleError:
        raise Rejected("dependency_cycle") from None
    for k in order:
        if blocked & graph[k] or tasks[k].get("release") and not tasks[k].get("release_approval"):
            blocked.add(k)
    return dict(order=order, blocked=sorted(blocked),
                procurement_cost=sum(nonnegative(n["cost"]) for n in needs if not
                                     (not n["required"] and n.get("omit_approval") and n.get("omit_reason"))))


def schedule(tasks, plan, today, availability, holidays=()):
    """Consume a shared owner/day pool once, honoring predecessor finish and lead time."""
    pool = {owner: {iso_date(d): nonnegative(h) for d, h in days.items()}
            for owner, days in availability.items()}
    result = {}
    for k in plan["order"]:
        t = tasks[k]
        work = nonnegative(t["left"])
        require(not t.get("accepted") or work == 0, "unfinished_work")
        due = iso_date(t["due"])
        prior = [result[p]["finish"] for p in t["after"]]
        held = k in plan["blocked"] or None in prior
        start = max([iso_date(today) + DAY, iso_date(t.get("start", today))] +
                    [iso_date(p) for p in prior if p])
        lag = t.get("lag", 0)
        require(type(lag) is int and 0 <= lag <= 365, "bad_lag")
        while lag:
            start += DAY
            lag -= working(start, holidays)
        days = pool.get(t["owner"], {})
        allocation, available = {}, Decimal(0)
        for day in sorted(days):
            if held or day < start or not working(day, holidays):
                continue
            if day <= due:
                available += days[day]
            take = min(work, days[day])
            if take:
                days[day] -= take
                allocation[day.isoformat()] = take
                work -= take
        done = bool(t.get("accepted"))
        finish = None if held or work else max(allocation, default=start.isoformat())
        if done and not held:
            require(t.get("evidence") and iso_date(t["finished"]) <= iso_date(today), "unverified_finish")
            finish, work = t["finished"], Decimal(0)
        result[k] = dict(finish=finish, held=held, allocated=allocation, unplanned=work,
                         available=available, shortage=max(0, nonnegative(t["left"]) - available),
                         days_left=remaining(today, t["due"], holidays, done),
                         overdue=not done and due < iso_date(today),
                         slack=remaining(finish, t["due"], holidays) if finish else None)
    return result


def review_change(contract, service, requested, revisions, hours, rate, due):
    require(type(revisions) is int and revisions >= 0, "bad_revisions")
    excess = max(0, nonnegative(requested) - contract["limits"].get(service, 0))
    review = service not in contract["limits"] or excess > 0 or revisions >= contract["revisions"]
    iso_date(due)
    return dict(decision="CHANGE_REVIEW" if review else "IN_SCOPE", excess=excess,
                added_cost=nonnegative(hours) * nonnegative(rate) if review else 0, due=due)


def terms(c):
    for name in ("contract", "payment", "owner", "kgi", "proposal", "evidence", "permission"):
        identifier(c[name])
    require(iso_date(c["start"]) <= iso_date(c["end"]) and c["limits"]
            and all(nonnegative(v) >= 0 for v in c["limits"].values()), "bad_terms")
    for k in ("price", "hours", "budget", "revisions", "notice_days", "response_h", "resolution_h"):
        nonnegative(c[k])
    require(c["response_h"] <= c["resolution_h"] and c["notice_days"] <= 3650, "bad_sla")
    return (iso_date(c["end"]) - DAY * c["notice_days"]).isoformat()


class Projects:
    def __init__(self, db):
        self.db = db
        db.executescript("""
        CREATE TABLE IF NOT EXISTS contracts(
          project TEXT, revision INTEGER, opportunity TEXT, status TEXT,
          data TEXT, PRIMARY KEY(project,revision), UNIQUE(opportunity,revision));
        CREATE TABLE IF NOT EXISTS closed_projects(project TEXT PRIMARY KEY);
        """)

    def current(self, scope):
        row = self.db.execute("""SELECT c.* FROM contracts c JOIN projects p USING(project)
            WHERE p.client=? AND c.project=? ORDER BY revision DESC LIMIT 1""", scope.pair).fetchone()
        require(row, "unknown_project")
        return decode(row["data"])

    def _append(self, data, now):
        self.db.execute("INSERT INTO contracts VALUES(?,?,?,?,?)",
                        (data["project"], data["revision"], data["opportunity"],
                         data["status"], encode(data)))
        audit(self.db, "PROJECT_" + data["status"], now, digest(data))
        return decode(encode(data))

    def start(self, scope, opportunity, contract, tasks, now, *, won, approval):
        require(scope != HQ and won is True and approval and tasks, "handover_blocked")
        data = dict(client=scope.client, project=scope.project, opportunity=identifier(opportunity),
                    contract=contract, tasks=tasks, revision=1, approval=identifier(approval),
                    status="ACTIVE", renewal_notice=terms(contract))
        with transaction(self.db):
            old = self.db.execute("SELECT * FROM contracts WHERE opportunity=? OR project=?",
                                  (opportunity, scope.project)).fetchall()
            if old:
                require(len(old) == 1 and digest(decode(old[0]["data"])) == digest(data),
                        "handover_conflict")
                return decode(old[0]["data"])
            self.db.execute("INSERT INTO projects VALUES(?,?,?)", (scope.project, scope.client,
                            contract["contract"]))
            return self._append(data, now)

    def amend(self, scope, version, contract, tasks, now, *, client_consent, approval, reason):
        require(client_consent and approval and reason and tasks, "change_not_agreed")
        with transaction(self.db):
            old = self.current(scope)
            require(old["status"] == "ACTIVE" and old["revision"] == version and
                    old["contract"]["contract"] == contract["contract"], "stale_contract")
            return self._append(dict(old, revision=version + 1, contract=contract,
                                     tasks=tasks, renewal_notice=terms(contract), reason=reason,
                                     consent=client_consent, approval=approval), now)

    def close(self, scope, now, *, returned, outstanding, retain_until, receipt):
        require(returned and receipt and all(x.get("owner") for x in outstanding) and
                iso_date(retain_until) >= timestamp(now).date(), "incomplete_exit")
        with transaction(self.db):
            old = self.current(scope)
            require(old["status"] == "ACTIVE", "already_closed")
            self.db.execute("INSERT INTO closed_projects VALUES(?)", (scope.project,))
            return self._append(dict(old, status="CLOSED", revision=old["revision"]+1,
                                     returned=returned, outstanding=outstanding,
                                     retain_until=retain_until, receipt=receipt), now)
