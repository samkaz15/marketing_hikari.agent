"""Fail-closed recovery, health probes and a finite, explicitly polled task calendar."""
from .contracts import digest, identifier, require, timestamp
from .control import Simulator
from .ledger import audit, transaction, verify_audit


def fingerprint(db):
    require(db.execute("PRAGMA integrity_check").fetchone()[0]=="ok" and
            not db.execute("PRAGMA foreign_key_check").fetchall(),"database_integrity")
    tables={}
    for row in db.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"):
        name=row["name"]
        quoted='"'+name.replace('"','""')+'"'
        hashes=sorted(digest(list(r)) for r in db.execute("SELECT * FROM "+quoted))
        tables[name]=dict(count=len(hashes),hash=digest(hashes))
    return dict(tables=tables,tail=verify_audit(db),database=digest(tables))


def backup(db, target):
    require(db is not target and not db.in_transaction, "invalid_target")
    require(not target.in_transaction and all(not r["count"] for k,r in
            fingerprint(target)["tables"].items() if not k.startswith("sqlite_")), "target_in_use")
    health(db)
    db.backup(target)
    return fingerprint(target)


def isolate(restored, expected, now):
    """Compare against an independently retained manifest. Always stop restored work."""
    require(fingerprint(restored)==expected,"restore_drift")
    health(restored)
    sim=Simulator(restored)
    with transaction(restored):
        held=restored.execute("SELECT * FROM operations WHERE status='HELD'").fetchall()
        for row in held:
            sim._release(row,"CANCELLED",0,None,now)
        restored.execute("UPDATE approvals SET revoked=1")
        restored.execute("UPDATE grants SET active=0")
        if "sources" in expected["tables"]:
            restored.execute("UPDATE sources SET active=0")
        if "jobs" in expected["tables"]:
            restored.execute("UPDATE jobs SET status='CANCELLED' WHERE status='WAITING'")
        restored.execute("""INSERT INTO gates VALUES('all',1,1) ON CONFLICT(scope)
            DO UPDATE SET generation=generation+1,stopped=1""")
        audit(restored,"STOP/"+digest("all"),now,digest(["recovery",expected["tail"]]))
        sim._gate("all")
    return health(restored)


def health(db):
    sim=Simulator(db)
    tail=verify_audit(db)
    missing=db.execute("SELECT count(*) FROM operations WHERE status='UNKNOWN'").fetchone()[0]
    held=db.execute("SELECT count(*) FROM operations WHERE status='HELD'").fetchone()[0]
    stopped=sim._gate("all")[1]
    for row in db.execute("SELECT scope FROM gates"):
        sim._gate(row["scope"])
    for row in db.execute("SELECT DISTINCT kind FROM audit WHERE kind LIKE 'STOP/%' OR kind LIKE 'REOPEN/%'"):
        require(any(digest(r[0])==row[0].split("/")[1] for r in db.execute("SELECT scope FROM gates")),
                "gate_integrity")
    return dict(state="STOPPED" if stopped else "REVIEW" if missing else "READY",
                unknown=missing,held=held,tail=tail)


class Calendar:
    """Finite local occurrence list. Never starts a daemon or executes arbitrary code."""
    def __init__(self,db):
        self.db,self.control=db,Simulator(db)
        db.execute("""CREATE TABLE IF NOT EXISTS jobs(key TEXT PRIMARY KEY, kind TEXT, due TEXT,
             expires TEXT, generation INTEGER, status TEXT, approval TEXT)""")

    def schedule(self, name, kind, dates, expiry, limit, approval, now):
        require(kind in ("DR","WR","MBR","HEALTH") and type(limit) is int and
                0<len(dates)<=limit and len(set(dates))==len(dates), "calendar_limit")
        identifier(approval)
        moments = [timestamp(d) for d in dates]
        require(moments==sorted(set(moments)) and timestamp(now)<=moments[0]
                and moments[-1]<timestamp(expiry),"calendar_dates")
        with transaction(self.db):
            verify_audit(self.db)
            generation,stopped=self.control._gate("all")
            require(not stopped,"stopped")
            for d in dates:
                key=digest([identifier(name),kind,timestamp(d).timestamp()])
                self.db.execute("INSERT INTO jobs VALUES(?,?,?,?,?,'WAITING',?)",
                                (key,kind,d,expiry,generation,approval))
            audit(self.db,"SCHEDULE",now,digest([name,kind,dates,expiry,approval]))

    def poll(self,now):
        result=[]
        with transaction(self.db):
            verify_audit(self.db)
            generation,stopped=self.control._gate("all")
            for job in self.db.execute("SELECT * FROM jobs WHERE status='WAITING' ORDER BY due").fetchall():
                if stopped or job["generation"]!=generation or timestamp(now)>=timestamp(job["expires"]):
                    status="CANCELLED"
                elif timestamp(job["due"])<=timestamp(now):
                    status="CLAIMED"
                    result.append(dict(key=job["key"],kind=job["kind"],due=job["due"]))
                else:
                    continue
                self.db.execute("UPDATE jobs SET status=? WHERE key=?",(status,job["key"]))
                audit(self.db,status,now,job["key"])
        return result


    def run_due(self, now, handlers):
        """At most one attempt. Recovery requires review of unfinished claims."""
        require(set(handlers) <= {"DR","WR","MBR","HEALTH"}, "invalid_job")
        results=[]
        for job in self.poll(now):
            with transaction(self.db):
                gen,stopped=self.control._gate("all")
                row=self.db.execute("SELECT * FROM jobs WHERE key=?",(job["key"],)).fetchone()
                require(not stopped and gen==row["generation"] and row["status"]=="CLAIMED",
                        "job_cancelled")
                verify_audit(self.db)
                try:
                    require(job["kind"] in handlers, "missing_handler")
                    data=handlers[job["kind"]](job["due"])
                    signature=digest(data)
                    status="DONE"
                except Exception:
                    status,signature="REVIEW",digest(job["key"])
                self.db.execute("UPDATE jobs SET status=? WHERE key=?",(status,job["key"]))
                audit(self.db,"JOB_"+status,now,digest([job["key"],signature]))
                results.append(dict(job=job["key"],status=status,signature=signature))
        return results


class Rollout:
    """Switch one local release pointer only after a bounded smoke check."""
    def __init__(self, db):
        self.db,self.control=db,Simulator(db)
        db.execute("""CREATE TABLE IF NOT EXISTS deployments(
           sequence INTEGER PRIMARY KEY, target TEXT, version TEXT, previous TEXT,
           state TEXT, approval TEXT UNIQUE, at TEXT)""")

    def current(self,target):
        r=self.db.execute("""SELECT version FROM deployments WHERE target=?
            AND state IN ('ACTIVE','ROLLBACK') ORDER BY sequence DESC LIMIT 1""",(target,)).fetchone()
        return r[0] if r else None

    def switch(self, target, version, expected, now, *, approval, smoke, rollback=False):
        identifier(target)
        identifier(version)
        identifier(approval)
        with transaction(self.db):
            require(health_locked(self.db,self.control)=="READY","deployment_hold")
            require(self.current(target)==expected and version!=expected,"deployment_changed")
            if rollback:
                require(self.db.execute("""SELECT 1 FROM deployments WHERE target=? AND version=?
                            AND state='ACTIVE'""",(target,version)).fetchone(), "unknown_release")
            state="ROLLBACK" if rollback else "ACTIVE"
            try:
                if smoke(version) is not True:
                    state="FAILED"
            except Exception:
                state="FAILED"
            self.db.execute("INSERT INTO deployments VALUES(NULL,?,?,?,?,?,?)",
                            (target,version,expected,state,approval,now))
            audit(self.db,"DEPLOY_"+state,now,digest([target,version,expected,approval]))
        return state


def health_locked(db, control):
    verify_audit(db)
    if control._gate("all")[1] or control._gate(digest(["action","DEPLOY"]))[1]:
        return "STOPPED"
    if db.execute("SELECT 1 FROM operations WHERE status IN ('UNKNOWN','HELD')").fetchone():
        return "REVIEW"
    return "READY"
