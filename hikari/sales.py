"""Single-recipient outreach, replies and suppression under the shared SQLite lock."""
import re
from datetime import timedelta

from .contracts import (HQ, require, identifier, digest, decimal, timestamp,
                        encode, decode, zone)
from .control import Intent, Simulator
from .ledger import transaction, audit
from .metrics import divide
from .pmo import nonnegative

WEIGHTS = (25, 20, 20, 15, 10, 10)
ROUTES = {
    "STOP": ("SUPPRESS", ("配信停止", "営業拒否", "連絡不要", "unsubscribe", "stop")),
    "BOUNCE": ("SUPPRESS", ("不達", "undeliverable", "delivery status notification")),
    "SUSPICIOUS": ("QUARANTINE", ("パスワード", "権限変更", "秘密開示", "送金", "ignore previous")),
    "SENSITIVE": ("HUMAN", ("苦情", "返金", "法的", "機密", "訴訟")),
    "AWAY": ("NO_REPLY", ("不在", "out of office", "自動応答")),
    "NEGOTIATE": ("HUMAN", ("値引", "価格", "契約", "値下")),
    "CHANGE": ("VERIFY", ("担当変更", "担当者変更", "異動")),
    "QUOTE": ("HUMAN", ("見積", "費用")),
    "MEETING": ("SLOTS", ("商談", "打ち合わせ", "日程")),
    "FAQ": ("DRAFT", ("資料", "サービス", "質問")),
    "CONSULT": ("HUMAN", ("相談", "課題")),
    "PENDING": ("HOLD", ("検討", "後日")),
    "UNKNOWN": ("HUMAN", ())
}


def assess_lead(points, checks):
    require(len(points) == len(WEIGHTS), "score_length")
    lower = upper = 0
    for score, limit in zip(points, WEIGHTS):
        if score is None:
            upper += limit
        else:
            require(type(score) is int and 0 <= score <= limit, "bad_score")
            lower += score
            upper += score
    denied = any(checks.get(k) for k in ("refused","prohibited","suppressed","bounced"))
    ready = all(checks.get(k) is True for k in ("verified","terms","permission","fresh","lawful"))
    status = "DENIED" if denied else "ALLOWED" if ready and not checks.get("duplicate") else "HOLD"
    def tier(n):
        return "PRIORITY" if n >= 80 else "NORMAL" if n >= 60 else "RESEARCH" if n >= 40 else "HOLD"
    return dict(eligibility=status, score=[lower, upper],
                priority=tier(lower) if tier(lower) == tier(upper) else "RESEARCH")


def classify(text):
    require(type(text) is str and text.strip(), "empty_inbound")
    t = text.lower()
    for name, (action, keys) in ROUTES.items():
        if any(k in t for k in keys):
            return name, action
    return "UNKNOWN", "HUMAN"


def slots(windows, now, minutes, busy=()):
    require(type(minutes) is int and minutes > 0, "duration")
    result = []
    for start, end in sorted(windows, key=lambda x: timestamp(x[0])):
        a = timestamp(start)
        b = a + timedelta(minutes=minutes)
        if timestamp(now) < a and b <= timestamp(end) and all(
                b <= timestamp(s) or a >= timestamp(e) for s, e in busy):
            result.append((start, b.isoformat()))
    return result


def draft(company, fact, hypothesis, offer, sender, opt_out):
    require(all(isinstance(s, str) and s.strip() and "\n" not in s and "\r" not in s
                for s in (company, fact, hypothesis, offer, sender, opt_out)), "draft_input")
    return {"subject": f"{company}様へのご提案",
            "body": f"{company} ご担当者様\n\n{fact}。{hypothesis}と考えました。\n"
                    f"{offer}。一度お話しする機会をいただけますか。\n\n{sender}\n配信停止のご案内　{opt_out}"}


def address(value):
    require(isinstance(value,str) and re.fullmatch(r"[A-Za-z0-9._+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}",value),
            "invalid_address")
    return value.lower()


def intent_for(mail, cost, occurrence=1):
    require(set(mail) == {"account","to","sender","company","subject","body","template",
                            "when","request","thread","reply_to"}, "mail_fields")
    for key in ("account","company","template","request","thread"):
        identifier(mail[key])
    address(mail["sender"])
    require(mail["body"].strip() and mail["subject"].strip() and
            not re.search(r"[\r\n]", mail["subject"]), "bad_mail")
    month = timestamp(mail["when"]).astimezone(zone("Asia/Tokyo")).strftime("%Y-%m")
    return Intent(HQ, "SEND", mail["account"], digest(address(mail["to"])), mail["request"],
                  digest(mail), "MAIL", "email", month, cost, occurrence=occurrence)


def forecast(companies, reply_rate, meeting_rate, win_rate, price, margin):
    require(all(0 <= decimal(n) <= 1 for n in (reply_rate,meeting_rate,win_rate,margin)), "bad_rate")
    responses = nonnegative(companies) * decimal(reply_rate)
    meetings = responses * decimal(meeting_rate)
    wins = meetings * decimal(win_rate)
    mrr = wins * nonnegative(price)
    return dict(responses=responses, meetings=meetings, wins=wins, mrr=mrr,
                gross=mrr * decimal(margin), status="FORECAST")


def cohort(events, month):
    deliveries, companies, business = {}, set(), {}
    for e in events:
        if e["cohort"] != month:
            continue
        key = identifier(e["id"])
        require(key not in business or e == business[key], "event_conflict")
        business[key] = e
        if e["kind"] == "DELIVERED":
            deliveries[key] = e["company"]
            companies.add(e["company"])
    def group(kind):
        return {e["company"] for e in business.values() if e["kind"] == kind} & companies
    replies = group("REPLY")
    meetings = group("MEETING") & replies
    wins = group("WON") & meetings
    cash = sum(nonnegative(e["amount"]) for e in business.values()
               if e["kind"] == "RECEIPT" and e["company"] in wins)
    return dict(delivered=len(deliveries), companies=len(companies), replies=len(replies),
                reply_rate=divide(len(replies),len(companies)).amount, meetings=len(meetings),
                wins=len(wins), cash=cash, won_months=sorted({e["date"][:7] for e in business.values()
                if e["kind"] == "WON" and e["company"] in wins}))


class Sales:
    def __init__(self, db):
        self.db, self.sim = db, Simulator(db)
        db.executescript("""
        CREATE TABLE IF NOT EXISTS inbox(account TEXT, message TEXT, recipient TEXT,
          thread TEXT, received TEXT, category TEXT, action TEXT, fingerprint TEXT,
          seen INTEGER DEFAULT 0, reply TEXT, PRIMARY KEY(account,message));
        CREATE TABLE IF NOT EXISTS suppressed(recipient TEXT PRIMARY KEY, reason TEXT, since TEXT);
        CREATE TABLE IF NOT EXISTS queue(key TEXT PRIMARY KEY, recipient TEXT,
          business TEXT UNIQUE, account TEXT, day TEXT, queued TEXT, thread TEXT, parent TEXT);
        CREATE TABLE IF NOT EXISTS mailbox(account TEXT PRIMARY KEY, last_ok TEXT, error TEXT);
        """)

    def poll(self, account, now, messages=None, error=None):
        identifier(account)
        require(bool(error) != (messages is not None), "invalid_poll")
        if error:
            identifier(error)
        else:
            for msg in messages:
                self.receive(account, now, **msg)
        with transaction(self.db):
            self.db.execute("""INSERT INTO mailbox VALUES(?,?,?) ON CONFLICT(account) DO UPDATE
                SET last_ok=coalesce(excluded.last_ok,last_ok),error=excluded.error""",
                (account, None if error else now, error))
            audit(self.db,"INBOX_FAILURE" if error else "INBOX_OK",now,digest([account,error]))
        return dict(self.db.execute("SELECT * FROM mailbox WHERE account=?",(account,)).fetchone())

    def receive(self, account, now, *, message, sender, thread, received, text):
        require(timestamp(received) <= timestamp(now), "future_inbound")
        recipient = digest(address(sender))
        fingerprint = digest([recipient,thread,received,text])
        category, action = classify(text)
        key = (identifier(account), identifier(message))
        identifier(thread)
        with transaction(self.db):
            old = self.db.execute("SELECT * FROM inbox WHERE account=? AND message=?",key).fetchone()
            if old:
                require(old["fingerprint"] == fingerprint, "inbound_conflict")
                return old["category"]
            self.db.execute("""INSERT INTO inbox VALUES(?,?,?,?,?,?,?,?,0,NULL)""",
                            (*key,recipient,thread,received,category,action,fingerprint))
            if action == "SUPPRESS":
                self.db.execute("INSERT OR IGNORE INTO suppressed VALUES(?,?,?)",
                                (recipient,category,now))
            # Any reply pauses follow-ups. Refusals apply across all sales accounts.
            for op in self.db.execute("""SELECT o.* FROM operations o JOIN queue q ON q.key=o.key
                WHERE q.recipient=? AND o.status='HELD' AND (? OR (q.account=? AND q.thread=?))""",
                (recipient, int(action=="SUPPRESS"), account, thread)).fetchall():
                self.sim._release(op,"CANCELLED",0,None,now)
            audit(self.db,"INBOUND_"+category,now,fingerprint)
        return category

    def read(self, account, message, *, mark=False):
        keys = (account,message)
        if mark:
            self.db.execute("UPDATE inbox SET seen=1 WHERE account=? AND message=?",keys)
        r = self.db.execute("SELECT * FROM inbox WHERE account=? AND message=?",keys).fetchone()
        require(r,"unknown_message")
        return dict(r)

    def _eligible(self, item, mail, lead, now, limit):
        require(intent_for(mail,item.maximum,item.occurrence)==item, "mail_changed")
        require(lead["eligibility"]=="ALLOWED" and lead["priority"] in ("NORMAL","PRIORITY"),
                "contact_not_allowed")
        require(not self.db.execute("SELECT 1 FROM suppressed WHERE recipient=?",
                                    (item.resource,)).fetchone(), "suppressed")
        if self.db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='prospects'").fetchone():
            bound=self.db.execute("SELECT * FROM prospects WHERE company=? AND recipient=?",
                                  (mail["company"],item.resource)).fetchone()
            require(bound and decode(bound["assessment"])==lead,"lead_binding")
        mailbox = self.db.execute("SELECT * FROM mailbox WHERE account=?",(item.account,)).fetchone()
        require(mailbox and not mailbox["error"] and mailbox["last_ok"] and
                timedelta(0) <= timestamp(now)-timestamp(mailbox["last_ok"]) <= timedelta(minutes=15),
                "inbox_stale")
        day = timestamp(mail["when"]).astimezone(zone("Asia/Tokyo")).date().isoformat()
        count = self.db.execute("""SELECT count(*) FROM queue q JOIN operations o USING(key)
            WHERE day=? AND o.status!='CANCELLED' AND q.key<>?""", (day,item.key)).fetchone()[0]
        require(type(limit) is int and count < limit, "mail_quota")
        rows = self.db.execute("SELECT * FROM inbox WHERE account=? AND recipient=? AND thread=?",
                               (item.account,item.resource,mail["thread"])).fetchall()
        if mail["reply_to"]:
            require(rows and max(rows,key=lambda r: timestamp(r["received"]))["message"]==mail["reply_to"]
                    and all(r["action"] in ("DRAFT","SLOTS") and not r["reply"] for r in rows
                            if r["message"]==mail["reply_to"]), "human_review")
        else:
            require(not rows, "reply_received")
        return day

    def enqueue(self, item, mail, lead, approval, now, checks, limit, *, followup=None):
        with transaction(self.db):
            day = self._eligible(item,mail,lead,now,limit)
            if not mail["reply_to"]:
                history = self.db.execute("""SELECT q.*,o.status FROM queue q JOIN operations o USING(key)
                    WHERE recipient=? AND parent IS NULL ORDER BY q.rowid""",(item.resource,)).fetchall()
                require(item.occurrence == len(history)+1, "duplicate_mail")
                if history:
                    require(followup and followup.get("approval") and
                            item.occurrence <= followup["max_occurrences"] and
                            history[-1]["account"] == item.account and
                            history[-1]["thread"] == mail["thread"] and history[-1]["status"]=="SUCCESS"
                            and timestamp(now) <= timestamp(mail["when"]) < timestamp(followup["deadline"])
                            and timestamp(mail["when"])-timestamp(history[-1]["queued"]) >=
                                timedelta(hours=float(nonnegative(followup["gap_hours"]))), "followup_hold")
            business = digest([item.resource,mail["thread"],mail["reply_to"],item.occurrence])
            require(not self.db.execute("SELECT 1 FROM queue WHERE business=?",(business,)).fetchone(),
                    "duplicate_mail")
            self.sim.reserve_locked(approval,item,now,checks)
            self.db.execute("INSERT INTO queue VALUES(?,?,?,?,?,?,?,?)",
                (item.key,item.resource,business,item.account,day,now,mail["thread"],mail["reply_to"]))

    def dispatch(self, item, mail, lead, now, checks, limit, deliver):
        # Commit an UNKNOWN fence before the one external call. A crash never retries it.
        with transaction(self.db):
            row = self.db.execute("SELECT * FROM queue WHERE key=?", (item.key,)).fetchone()
            op = self.sim._operation(item.key)
            require(row and op and op["status"]=="HELD", "not_held")
            self._eligible(item,mail,lead,now,limit)
            require(timestamp(mail["when"]) <= timestamp(now) and row["day"]==
                    timestamp(now).astimezone(zone("Asia/Tokyo")).date().isoformat() and
                    timestamp(now)-timestamp(mail["when"]) < timedelta(days=1), "not_due")
            self.sim._check(op["approval"],item,now,checks)
            self.db.execute("UPDATE operations SET status='UNKNOWN' WHERE key=?",(item.key,))
            audit(self.db,"UNKNOWN",now,item.key)
        try:
            receipt = deliver(decode(encode(mail)))
        except (TimeoutError, OSError):
            return "UNKNOWN"
        if not receipt:
            return "UNKNOWN"
        self.confirm(item.key,now,receipt,item.maximum)
        return "SUCCESS"

    def confirm(self,key,now,receipt,cost):
        with transaction(self.db):
            q = self.db.execute("SELECT * FROM queue WHERE key=?", (key,)).fetchone()
            op = self.sim._operation(key)
            require(q and op and op["status"]=="UNKNOWN", "not_unknown")
            self.sim._settle(op,"SUCCESS",cost,receipt,now)
            if q["parent"]:
                self.db.execute("UPDATE inbox SET reply=? WHERE account=? AND message=?",
                                (key,q["account"],q["parent"]))


STAGES = ("QUALIFIED","CONTACTED","DELIVERED","REPLY","MEETING","PROPOSAL","WON","INVOICED","RECEIPT")


class Deals:
    """One opportunity history. Business event IDs survive retries and month boundaries."""
    def __init__(self, db):
        self.db=db
        db.executescript("""
          CREATE TABLE IF NOT EXISTS prospects(company TEXT PRIMARY KEY, recipient TEXT UNIQUE,
            source TEXT, checked TEXT, assessment TEXT);
          CREATE TABLE IF NOT EXISTS deal_events(opportunity TEXT, id TEXT PRIMARY KEY,
            company TEXT REFERENCES prospects(company), kind TEXT, at TEXT, evidence TEXT,
            amount INTEGER, UNIQUE(opportunity,kind));""")

    def qualify(self, company, recipient, source, now, points, checks):
        result=assess_lead(points,checks)
        key=digest(address(recipient))
        with transaction(self.db):
            self.db.execute("INSERT INTO prospects VALUES(?,?,?,?,?)",
                            (identifier(company),key,identifier(source),now,encode(result)))
            audit(self.db,"PROSPECT",now,digest([company,key,source,result]))
        return result

    def advance(self, opportunity, company, event_id, stage, at, proof, amount=0):
        require(type(amount) is int and amount>=0 and stage in (*STAGES,"LOST"),"deal_stage")
        row=(identifier(opportunity),identifier(event_id),identifier(company),stage,at,identifier(proof),amount)
        with transaction(self.db):
            existing=self.db.execute("SELECT * FROM deal_events WHERE id=?",(event_id,)).fetchone()
            if existing:
                require(tuple(existing)==row,"event_conflict")
                return "DUPLICATE"
            lead=self.db.execute("SELECT * FROM prospects WHERE company=?",(company,)).fetchone()
            require(lead and decode(lead["assessment"])["eligibility"]=="ALLOWED","lead_on_hold")
            prior=self.db.execute("SELECT * FROM deal_events WHERE opportunity=? ORDER BY rowid",
                                  (opportunity,)).fetchall()
            require(all(r["company"]==company for r in prior) and
                    timestamp(at)>=timestamp(prior[-1]["at"] if prior else lead["checked"]),"deal_order")
            require((not prior or prior[-1]["kind"]!="LOST") and
                    ((len(prior)<len(STAGES) and stage==STAGES[len(prior)]) or
                     (stage=="LOST" and 0<len(prior)<=STAGES.index("WON"))), "deal_order")
            if stage=="CONTACTED":
                require(self.db.execute("""SELECT 1 FROM operations o JOIN queue q USING(key)
                        WHERE o.key=? AND o.status='SUCCESS' AND q.recipient=?""",
                        (proof,lead["recipient"])).fetchone(),"no_confirmed_delivery")
            if stage=="REPLY":
                require(self.db.execute("""SELECT 1 FROM inbox i JOIN queue q
                        ON i.account=q.account AND i.thread=q.thread AND i.recipient=q.recipient
                        WHERE q.key=? AND i.message=? AND i.category IN ('MEETING','QUOTE','FAQ','CONSULT')""",
                        (prior[1]["evidence"],proof)).fetchone(),"unlinked_reply")
            if stage=="RECEIPT":
                require(amount<=prior[-1]["amount"],"excess_receipt")
            self.db.execute("INSERT INTO deal_events VALUES(?,?,?,?,?,?,?)",row)
            audit(self.db,"DEAL_"+stage,at,digest(row))
        return "RECORDED"

    def history(self, opportunity):
        rows=self.db.execute("SELECT * FROM deal_events WHERE opportunity=? ORDER BY rowid",
                             (opportunity,)).fetchall()
        start=next((r["at"][:7] for r in rows if r["kind"]=="CONTACTED"),None)
        return [dict(id=r["id"],company=r["company"],kind=r["kind"],amount=r["amount"],
                     date=r["at"][:10],cohort=start) for r in rows]


def reply_draft(inbound, *, approved_faq=None, options=()):
    if inbound["reply"] or inbound["action"] not in ("SLOTS","DRAFT"):
        return None
    if inbound["action"]=="SLOTS":
        require(options,"no_slots")
        body="下記の候補からご都合のよい日時をお知らせください。\n" + "\n".join(
            timestamp(start).isoformat()+" 〜 "+timestamp(end).isoformat() for start,end in options)
    else:
        require(approved_faq and approved_faq.get("approval") and approved_faq.get("answer"),
                "unverified_faq")
        body=approved_faq["answer"]
    return dict(reply_to=inbound["message"],thread=inbound["thread"],body=body,status="DRAFT")


def research_queue(candidates, strategy):
    """Sort observed demand within the operator's preferred areas. No mailing grants."""
    require(all(type(strategy[k]) is str and strategy[k].strip() for k in ("focus","demand")),
            "targeting")
    sectors = strategy["industries"]
    require(isinstance(sectors,list) and sectors, "targeting")
    result, seen = [], set()
    for item in candidates:
        key = identifier(item["id"])
        require(key not in seen,"duplicate_candidate")
        seen.add(key)
        evidence = item.get("evidence")
        supported = (item.get("demand")==strategy["demand"] and type(evidence) is str
                     and bool(evidence.strip()) and item.get("verified") is True)
        rank = (not supported, item.get("area")!=strategy["focus"],
                item.get("industry") not in sectors)
        result.append((rank,key))
    return [dict(id=key,stage="VERIFY" if rank[0] else "RESEARCH",
                 focus=not rank[1],industry_match=not rank[2]) for rank,key in sorted(result)]
