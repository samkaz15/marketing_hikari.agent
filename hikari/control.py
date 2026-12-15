"""Offline authorization and budget simulator. There is no network dispatch method."""
from dataclasses import asdict, dataclass

from .contracts import Scope, digest, encode, decode, identifier, require, timestamp
from .ledger import transaction, audit, verify_audit

DDL = """
CREATE TABLE IF NOT EXISTS gates(
 scope TEXT PRIMARY KEY, generation INTEGER NOT NULL, stopped INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS limits_(
 bucket TEXT PRIMARY KEY, ceiling INTEGER NOT NULL, spent INTEGER NOT NULL,
 held INTEGER NOT NULL DEFAULT 0, generation INTEGER NOT NULL,
 CHECK (spent >= 0 AND held >= 0 AND spent + held <= ceiling));
CREATE TABLE IF NOT EXISTS approvals(
 id TEXT PRIMARY KEY, binding TEXT NOT NULL, valid_from TEXT NOT NULL, expires TEXT NOT NULL,
 generation TEXT NOT NULL, mode INTEGER NOT NULL, revoked INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS operations(
 key TEXT PRIMARY KEY, approval TEXT NOT NULL REFERENCES approvals(id),
 status TEXT NOT NULL, maximum INTEGER NOT NULL, buckets TEXT NOT NULL,
 gates TEXT NOT NULL, receipt TEXT, actual INTEGER);
"""
ALLOWED = {"SEND", "AD_CHANGE", "PUBLISH", "SCHEDULE", "READ", "FILE_WRITE",
           "DEPLOY", "RECURRING", "API", "CONTRACT", "REFUND", "NEGOTIATE", "COMPLAINT"}
PERSONAL = {"CONTRACT", "REFUND", "NEGOTIATE", "COMPLAINT"}


@dataclass(frozen=True)
class Intent:
    scope: Scope
    action: str
    account: str
    resource: str
    request: str
    version_hash: str
    category: str
    channel: str
    period: str
    maximum: int
    currency: str = "JPY"
    occurrence: int = 1

    def __post_init__(self):
        require(isinstance(self.scope, Scope) and self.action in ALLOWED, "invalid_intent")
        for key in (self.account, self.resource, self.request, self.category, self.channel):
            identifier(key)
        require(type(self.maximum) is int and 0 <= self.maximum <= 10**15 and
                type(self.occurrence) is int and self.occurrence > 0, "invalid_limit")
        require(self.currency == "JPY", "unsupported_currency")
        require(isinstance(self.version_hash, str) and len(self.version_hash) == 64
                and set(self.version_hash) <= set("0123456789abcdef"), "invalid_fingerprint")
        from .contracts import iso_date
        iso_date(self.period + "-01")

    @property
    def key(self):
        return digest([self.scope.pair, self.account, self.action, self.resource,
                       self.request, self.occurrence])

    @property
    def gates(self):
        return ["all", digest(["client", self.scope.client]), digest(["project", self.scope.pair]),
                digest(["action", self.action]), digest(["account", self.account]),
                digest(["recipient", self.account, self.resource])]

    @property
    def buckets(self):
        # All matching ceilings must exist. Units are whole yen.
        path = [self.scope.client, self.scope.project, self.channel]
        return [digest([self.currency, self.period, self.category, path[:i]]) for i in range(4)]


@dataclass(frozen=True)
class Checks:
    contract: bool = False
    authority: bool = False
    fresh: bool = False
    consent: bool = False
    measured: bool = False
    not_suppressed: bool = False
    quota: bool = False
    audited: bool = False

    def require_all(self):
        require(all(value is True for value in asdict(self).values()), "preflight_failed")


class Simulator:
    def __init__(self, db):
        self.db = db
        self.db.executescript(DDL)

    def configure(self, bucket, ceiling, spent, now):
        require(type(ceiling) is int and type(spent) is int and 0 <= spent <= ceiling <= 10**15,
                "invalid_limit")
        identifier(bucket)
        with transaction(self.db):
            old = self.db.execute("SELECT * FROM limits_ WHERE bucket=?", (bucket,)).fetchone()
            if old:
                require(old["held"] == 0 and old["spent"] == spent, "open_or_changed_balance")
                self.db.execute("UPDATE limits_ SET ceiling=?,generation=generation+1 WHERE bucket=?",
                                (ceiling, bucket))
            else:
                self.db.execute("INSERT INTO limits_ VALUES(?,?,?,0,1)", (bucket, ceiling, spent))
            audit(self.db, "LIMIT", now, digest([bucket, ceiling, spent]))

    def balance(self, key):
        r = self.db.execute("SELECT * FROM limits_ WHERE bucket=?", (key,)).fetchone()
        require(r, "unset_limit")
        return r["ceiling"] - r["spent"] - r["held"]

    def _gate(self, gate):
        # A missing projection after a restore must not look like an unused gate.
        marker = digest(gate)
        history = self.db.execute("""SELECT kind FROM audit WHERE kind IN (?,?)
            ORDER BY sequence""", ("STOP/" + marker, "REOPEN/" + marker)).fetchall()
        row = self.db.execute("SELECT generation,stopped FROM gates WHERE scope=?", (gate,)).fetchone()
        if not history:
            require(row is None, "gate_integrity")
            return 0, False
        stopped = history[-1][0].startswith("STOP/")
        require(row and tuple(row) == (len(history), int(stopped)), "gate_integrity")
        return len(history), stopped

    def _generation(self, intent):
        require(not self.db.execute("SELECT 1 FROM closed_projects WHERE project=?",
                                    (intent.scope.project,)).fetchone(), "project_closed")
        snapshot = []
        for gate in intent.gates:
            generation, stopped = self._gate(gate)
            require(not stopped, "stopped")
            snapshot.append(generation)
        for bucket in intent.buckets:
            row = self.db.execute("SELECT generation FROM limits_ WHERE bucket=?", (bucket,)).fetchone()
            require(row, "unset_limit")
            snapshot.append(row[0])
        return digest(snapshot)

    def approve(self, approval, intent, mode, now, expires, *, actor, reviewer, author, checks):
        """Manager fixture. Level 3 is represented by pre-approved, numbered occurrences."""
        for key in (approval, actor, reviewer, author):
            identifier(key)
        require(actor == "MANAGER" and len({actor, reviewer, author}) == 3,
                "independent_review_required")
        require(type(mode) is int and mode in (2, 3), "not_execution_mode")
        require(mode != 3 or intent.action not in PERSONAL, "manual_only")
        require(timestamp(now) < timestamp(expires), "expired")
        checks.require_all()
        with transaction(self.db):
            verify_audit(self.db)
            generation = self._generation(intent)
            binding = digest(asdict(intent))
            self.db.execute("INSERT INTO approvals VALUES(?,?,?,?,?,?,0)",
                            (approval, binding, now, expires, generation, mode))
            audit(self.db, "APPROVAL", now, digest([approval, binding, actor, reviewer, author]))

    def _check(self, approval, intent, now, checks):
        checks.require_all()
        verify_audit(self.db)
        record = self.db.execute("SELECT * FROM approvals WHERE id=?", (approval,)).fetchone()
        require(record and not record["revoked"] and record["binding"] == digest(asdict(intent)),
                "not_approved")
        moment = timestamp(now)
        require(timestamp(record["valid_from"]) <= moment < timestamp(record["expires"]), "expired")
        from .contracts import zone
        require(moment.astimezone(zone("Asia/Tokyo")).strftime("%Y-%m") == intent.period,
                "wrong_budget_period")
        require(record["generation"] == self._generation(intent), "stale_generation")

    def reserve(self, approval, intent, now, checks):
        with transaction(self.db):
            return self.reserve_locked(approval, intent, now, checks)

    def reserve_locked(self, approval, intent, now, checks):
        require(self.db.in_transaction, "transaction_required")
        self._check(approval, intent, now, checks)
        require(self._operation(intent.key) is None, "already_reserved")
        for bucket in intent.buckets:
            require(self.balance(bucket) >= intent.maximum, "over_limit")
            self.db.execute("UPDATE limits_ SET held=held+? WHERE bucket=?", (intent.maximum, bucket))
        self.db.execute("INSERT INTO operations VALUES(?,?,'HELD',?,?,?,NULL,NULL)",
                        (intent.key, approval, intent.maximum, encode(intent.buckets), encode(intent.gates)))
        audit(self.db, "HELD", now, intent.key)
        return intent.key

    def _operation(self, key):
        return self.db.execute("SELECT * FROM operations WHERE key=?", (key,)).fetchone()

    def _release(self, op, status, actual, receipt, now):
        for bucket in decode(op["buckets"]):
            self.db.execute("UPDATE limits_ SET held=held-?,spent=spent+? WHERE bucket=?",
                            (op["maximum"], actual, bucket))
        self.db.execute("UPDATE operations SET status=?,actual=?,receipt=? WHERE key=?",
                        (status, actual, receipt, op["key"]))
        audit(self.db, status, now, digest([op["key"], receipt, actual]))

    def set_stop(self, gate, enabled, now, *, actor, reason):
        require(actor == "MANAGER" and type(enabled) is bool, "manager_required")
        identifier(gate)
        identifier(reason)
        with transaction(self.db):
            if not enabled:
                verify_audit(self.db)
                require(self._gate(gate)[1], "not_stopped")
            self.db.execute("""INSERT INTO gates VALUES(?,1,?)
                  ON CONFLICT(scope) DO UPDATE SET stopped=excluded.stopped,generation=generation+1""",
                            (gate, int(enabled)))
            for row in self.db.execute("SELECT * FROM operations WHERE status='HELD'").fetchall():
                if gate in decode(row["gates"]):
                    self._release(row, "CANCELLED", 0, None, now)
            audit(self.db, ("STOP/" if enabled else "REOPEN/") + digest(gate),
                  now, digest([gate, reason]))

    def revoke(self, approval, now, *, actor):
        require(actor == "MANAGER", "manager_required")
        with transaction(self.db):
            result = self.db.execute("UPDATE approvals SET revoked=1 WHERE id=?", (approval,))
            require(result.rowcount == 1, "unknown_approval")
            for row in self.db.execute("""SELECT * FROM operations
                    WHERE status='HELD' AND approval=?""", (approval,)).fetchall():
                self._release(row, "CANCELLED", 0, None, now)
            audit(self.db, "REVOKED", now, digest(approval))

    def simulate(self, intent, now, checks, outcome, *, actual=None, receipt=None):
        """Second check and mock receipt; never calls a provider."""
        from .contracts import Rejected
        denied = None
        with transaction(self.db):
            op = self._operation(intent.key)
            require(op and op["status"] == "HELD", "not_held")
            try:
                self._check(op["approval"], intent, now, checks)
            except Rejected as err:
                denied = err
                self._release(op, "CANCELLED", 0, None, now)
            else:
                if outcome == "UNKNOWN":
                    require(actual is None and receipt is None, "unexpected_receipt")
                    self.db.execute("UPDATE operations SET status='UNKNOWN' WHERE key=?", (intent.key,))
                    audit(self.db, "UNKNOWN", now, intent.key)
                else:
                    self._settle(op, outcome, actual, receipt, now)
        if denied:
            raise denied
        return outcome

    def _settle(self, op, outcome, actual, receipt, now):
        require(outcome in {"SUCCESS", "FAILURE"} and type(actual) is int and
                0 <= actual <= op["maximum"], "invalid_settlement")
        identifier(receipt)
        self._release(op, outcome, actual, receipt, now)

    def reconcile(self, key, now, outcome, actual, receipt, *, actor):
        require(actor == "MANAGER", "manager_required")
        with transaction(self.db):
            op = self._operation(key)
            require(op and op["status"] == "UNKNOWN", "not_unknown")
            self._settle(op, outcome, actual, receipt, now)
