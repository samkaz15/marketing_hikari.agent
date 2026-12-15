"""Small provider-specific transports. Nothing here runs at import or on a timer."""
import base64
from datetime import datetime, timedelta
from email.message import EmailMessage
from http.client import HTTPSConnection
import re
from time import sleep

from .contracts import (HQ, Rejected, decode, digest, encode, identifier,
                        iso_date, require, timestamp, zone)
from .control import Simulator
from .ledger import audit, transaction, verify_audit
from .sales import address

READ = "https://www.googleapis.com/auth/analytics.readonly"
SEND = "https://www.googleapis.com/auth/gmail.send"


class GoogleTransport:
    """Credentials must be supplied separately by the trusted host, never by source records."""
    def __init__(self, scope, token_provider):
        require(scope in (READ,SEND), "unsupported_authorization")
        self.scope, self._get_token = scope, token_provider

    def __call__(self, path, payload):
        if self.scope == READ:
            require(re.fullmatch(r"/v1beta/properties/[1-9][0-9]*:runReport",path), "endpoint")
            host = "analyticsdata.googleapis.com"
        else:
            require(path=="/gmail/v1/users/me/messages/send", "endpoint")
            host = "gmail.googleapis.com"
        token = self._get_token()
        require(isinstance(token,str) and token and not re.search(r"\s",token),"invalid_credentials")
        conn = HTTPSConnection(host, timeout=10)
        try:
            conn.request("POST",path,body=encode(payload).encode(),headers={
                "Authorization":"Bearer "+token, "Content-Type":"application/json"})
            response = conn.getresponse()
            raw = response.read(2000001)
            require(len(raw)<=2000000, "oversize_response")
            return response.status, decode(raw) if response.status==200 else {}
        finally:
            conn.close()


class GAReader:
    """One approved property, calendar and metric. Reject partial or thresholded results."""
    def __init__(self, db, scope, property_id, transport, *, permissions, expires,
                 limit, price, budget, retries=1, wait=sleep):
        require(scope != HQ and re.fullmatch(r"[1-9][0-9]*",property_id) and
                tuple(permissions)==(READ,), "read_scope")
        require(all(type(n) is int and n>=0 for n in (limit,price,budget,retries)) and retries<=3,
                "read_budget")
        self.db,self.scope,self.property,self.transport = db,scope,property_id,transport
        self.control = Simulator(db)
        self.expiry,self.cap,self.price,self.budget = timestamp(expires),limit,price,budget
        self.retries,self.wait = retries,wait
        self.key = digest([scope.pair,property_id])
        db.executescript("""
          CREATE TABLE IF NOT EXISTS sources(property TEXT PRIMARY KEY, owner TEXT,
             active INTEGER, last_ok TEXT, last_error TEXT);
          CREATE TABLE IF NOT EXISTS consumption(source TEXT, period TEXT, calls INTEGER,
             spent INTEGER, PRIMARY KEY(source,period));
          CREATE TABLE IF NOT EXISTS reports(source TEXT, fingerprint TEXT, payload TEXT,
             PRIMARY KEY(source,fingerprint));""")
        with transaction(db):
            db.execute("INSERT OR IGNORE INTO sources VALUES(?,?,1,NULL,NULL)",(property_id,self.key))
            require(self.state()["owner"]==self.key,"property_owner")

    def state(self):
        return dict(self.db.execute("SELECT * FROM sources WHERE property=?", (self.property,)).fetchone())

    def revoke(self, now):
        with transaction(self.db):
            self.db.execute("UPDATE sources SET active=0 WHERE property=?",(self.property,))
            audit(self.db,"REVOKE_SOURCE",now,self.key)

    def _auth(self, now):
        verify_audit(self.db)
        require(self.state()["active"] and timestamp(now) < self.expiry and
                not self.db.execute("SELECT 1 FROM closed_projects WHERE project=?",
                                    (self.scope.project,)).fetchone(),"revoked")
        for gate in ("all", digest(["project",self.scope.pair]),digest(["client",self.scope.client]),
                     digest(["account",self.property]),digest(["action","READ"])):
            require(not self.control._gate(gate)[1],"stopped")

    def _reserve(self, now):
        with transaction(self.db):
            self._auth(now)
            period = timestamp(now).astimezone(zone("Asia/Tokyo")).strftime("%Y-%m")
            self.db.execute("INSERT OR IGNORE INTO consumption VALUES(?,?,0,0)",(self.key,period))
            r=self.db.execute("""UPDATE consumption SET calls=calls+1,spent=spent+?
                WHERE source=? AND period=? AND calls<? AND spent+?<=?""",
                (self.price,self.key,period,self.cap,self.price,self.budget))
            require(r.rowcount==1,"read_limit")
            audit(self.db,"READ_ATTEMPT",now,self.key)

    @staticmethod
    def _parse(body, start, end):
        metadata=body.get("metadata",{})
        require(metadata.get("timeZone")=="Asia/Tokyo" and not any(metadata.get(k) for k in
                ("subjectToThresholding","dataLossFromOtherRow","samplingMetadatas")), "quality_hold")
        require([h["name"] for h in body["dimensionHeaders"]]==["date"] and
                [h["name"] for h in body["metricHeaders"]]==["sessions"], "unexpected_columns")
        rows=body.get("rows",[])
        require(len(rows)==body.get("rowCount",0),"partial_report")
        values={}
        for r in rows:
            require(len(r["dimensionValues"])==len(r["metricValues"])==1,"unexpected_columns")
            day=datetime.strptime(r["dimensionValues"][0]["value"],"%Y%m%d").date()
            val=r["metricValues"][0]["value"]
            require(start<=day<=end and day not in values and re.fullmatch(r"[0-9]{1,18}",val),
                    "invalid_report")
            values[day]=int(val)
        return [{"date":d.isoformat(),"sessions":values.get(d),
                 "status":"PRELIMINARY" if d in values else "MISSING"}
                for d in (start+timedelta(days=i) for i in range((end-start).days+1))]

    def read(self, scope, start, end, now):
        require(scope==self.scope,"read_scope")
        first,last=iso_date(start),iso_date(end)
        require(0 <= (last-first).days < 366 and last <= timestamp(now).date(),"report_period")
        request=dict(dateRanges=[dict(startDate=start,endDate=end)],dimensions=[{"name":"date"}],
                     metrics=[{"name":"sessions"}],returnPropertyQuota=True,limit="366")
        try:
            for attempt in range(self.retries+1):
                self._reserve(now)
                try:
                    status,body=self.transport("/v1beta/properties/"+self.property+":runReport",request)
                except (OSError, TimeoutError):
                    status,body=504,{}
                if status==200:
                    break
                if status in (401,403):
                    self.revoke(now)
                    raise Rejected("authorization_failed")
                require(status in (429,500,502,503,504) and attempt<self.retries,"provider_unavailable")
                self.wait(2**attempt)
            try:
                parsed=self._parse(body,first,last)
            except Rejected:
                raise
            except (KeyError,ValueError,TypeError,IndexError,AttributeError):
                raise Rejected("invalid_report") from None
            with transaction(self.db):
                self._auth(now)
                fingerprint=digest([self.key,request,parsed])
                self.db.execute("INSERT OR IGNORE INTO reports VALUES(?,?,?)",
                                (self.key,fingerprint,encode(parsed)))
                self.db.execute("UPDATE sources SET last_ok=?,last_error=NULL WHERE property=?",
                                (now,self.property))
                audit(self.db,"READ_OK",now,fingerprint)
            return dict(status="DRAFT",rows=parsed,source=fingerprint,
                        remaining=body.get("propertyQuota",{}).get("tokensPerHour",{}).get("remaining"))
        except Rejected as exc:
            with transaction(self.db):
                self.db.execute("UPDATE sources SET last_error=? WHERE property=?",(str(exc),self.property))
                audit(self.db,"READ_HOLD",now,digest([self.key,str(exc)]))
            raise


def gmail_delivery(transport, sender, recipient, approved_hash, *, permissions):
    """Bind one specific MIME message to one recipient. No retry after an uncertain result."""
    require(tuple(permissions)==(SEND,), "send_scope")
    def deliver(mail):
        require(digest(mail)==approved_hash and address(mail["sender"])==address(sender)
                and address(mail["to"])==address(recipient), "mail_binding")
        data=EmailMessage()
        data["From"],data["To"],data["Subject"]=sender,recipient,mail["subject"]
        data.set_content(mail["body"])
        payload={"raw":base64.urlsafe_b64encode(data.as_bytes()).decode("ascii")}
        if mail["reply_to"]:
            payload["threadId"]=identifier(mail["thread"])
        status,response=transport("/gmail/v1/users/me/messages/send",payload)
        return identifier(response["id"]) if status==200 and response.get("id") else None
    return deliver
