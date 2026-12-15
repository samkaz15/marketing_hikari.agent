"""Local, peer-authenticated report store. Values reach psql only as encoded stdin."""
import base64
import os
from pathlib import Path
import subprocess

from .contracts import Rejected, decode, digest, encode, identifier, iso_date, require
from .reports import client_report

DDL = """
CREATE TABLE IF NOT EXISTS owner_control (
 singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton),
 principal name NOT NULL DEFAULT current_user,
 stopped boolean NOT NULL DEFAULT false,
 generation bigint NOT NULL DEFAULT 1);
INSERT INTO owner_control(singleton) VALUES (true) ON CONFLICT DO NOTHING;
CREATE TABLE IF NOT EXISTS report_runs (
 run_key text PRIMARY KEY, generation bigint NOT NULL, snapshot jsonb NOT NULL,
 binding text NOT NULL, state text NOT NULL CHECK(state IN ('READY','CLAIMED','SENT')),
 prepared_at timestamptz NOT NULL DEFAULT now(), claimed_at timestamptz, sent_at timestamptz,
 receipt text UNIQUE);
CREATE TABLE IF NOT EXISTS events (
 seq bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, at_time timestamptz NOT NULL DEFAULT now(),
 actor name NOT NULL DEFAULT current_user, action text NOT NULL, reference text NOT NULL);
CREATE TABLE IF NOT EXISTS ems_releases (
 client text NOT NULL, project text NOT NULL, month date NOT NULL, revision integer NOT NULL,
 signature text NOT NULL, payload jsonb NOT NULL,
 PRIMARY KEY(client,project,month,revision), UNIQUE(client,project,month,signature));
REVOKE ALL ON owner_control, report_runs, events, ems_releases FROM PUBLIC;
"""


def literal(value):
    raw = base64.b64encode(encode(value).encode("utf-8")).decode("ascii")
    return "convert_from(decode('"+raw+"','base64'),'UTF8')::jsonb"


class Store:
    def __init__(self, folder, database="hikari_marketing"):
        self.folder = Path(folder).resolve()
        require(self.folder.stat().st_uid==os.getuid() and
                self.folder.stat().st_mode & 0o077 == 0, "unsafe_directory")
        require(database in ("hikari_marketing","hikari_fixture"), "database")
        self.database = database
        self.stop_marker = self.folder/(database+".stop")

    def _run(self, sql):
        cmd = ["psql","-X","-qAt","-w","-v","ON_ERROR_STOP=1","-h",str(self.folder/"run"),
               "-p","55432","-d",self.database]
        env = {"PATH":os.environ["PATH"], "PGCLIENTENCODING":"UTF8", "PGCONNECT_TIMEOUT":"4"}
        try:
            process = subprocess.run(cmd, input="BEGIN;\nSET LOCAL lock_timeout='5s';\n"+
                    sql+"\nCOMMIT;\n", text=True, capture_output=True, timeout=12, env=env)
        except (OSError,subprocess.TimeoutExpired):
            raise Rejected("database_unavailable") from None
        require(process.returncode==0, "database_unavailable")
        result = process.stdout.strip()
        return decode(result) if result else None

    def install(self):
        self._run(DDL)
        return self.status()

    def status(self):
        state = self._run("""SELECT json_build_object('stopped',stopped,'generation',generation)
           FROM owner_control WHERE principal=current_user AND inet_server_addr() IS NULL;""")
        require(state is not None, "owner")
        if self.stop_marker.exists():
            state["stopped"] = True
        return state

    def switch(self, stopped):
        require(type(stopped) is bool, "invalid_gate")
        if stopped:
            # Keep a local stop effective even if the database is temporarily down.
            self.stop_marker.touch(mode=0o600, exist_ok=True)
        elif self.stop_marker.exists():
            # Invalidate old claims even if the earlier SQL stop could not run.
            self._run("""UPDATE owner_control SET generation=generation+1,stopped=true
                         WHERE principal=current_user AND NOT stopped;""")
        self._run("""WITH changed AS (UPDATE owner_control SET generation=generation+1,
            stopped="""+("true" if stopped else "false")+"""
            WHERE principal=current_user AND stopped IS DISTINCT FROM """+
            ("true" if stopped else "false")+""" RETURNING *)
            INSERT INTO events(action,reference)
            SELECT CASE WHEN stopped THEN 'STOP' ELSE 'RESUME' END,generation::text FROM changed;""")
        if not stopped:
            self.stop_marker.unlink(missing_ok=True)
        return self.status()

    def latest(self, scope, month):
        require(iso_date(month).day == 1, "month")
        spec = literal([*scope.pair,month])
        row = self._run("""WITH src AS (SELECT """+spec+""" AS d)
          SELECT json_build_object('data',payload,'hash',signature) FROM ems_releases,src
          WHERE client=d->>0 AND project=d->>1 AND month=(d->>2)::date
          AND EXISTS (SELECT 1 FROM owner_control WHERE principal=current_user)
          ORDER BY revision DESC LIMIT 1;""")
        if not row:
            return None
        require(digest(row["data"])==row["hash"], "release_integrity")
        client_report(scope,row["data"],"MBR")
        return row["data"]

    def archive(self, scope, month, releases):
        """Import a verified immutable release from a scoped ledger, never a sheet row."""
        require(not self.status()["stopped"], "stopped")
        data = releases.latest(scope,month)
        require(data and data["tabs"]["00"]["month"]==month,"missing_release")
        client_report(scope,data,"MBR")
        signed = digest(data)
        src = literal([*scope.pair,month,data["revision"],signed,data])
        # Serialize publication against stop/restart and other revisions.
        result = self._run("""
          SELECT FROM owner_control WHERE principal=current_user AND NOT stopped FOR UPDATE;
          WITH src AS (SELECT """+src+""" AS d), saved AS (
           INSERT INTO ems_releases(client,project,month,revision,signature,payload)
           SELECT d->>0,d->>1,(d->>2)::date,(d->>3)::integer,d->>4,d->5 FROM src
           WHERE EXISTS (SELECT 1 FROM owner_control WHERE principal=current_user AND NOT stopped)
           AND (((d->>3)::integer=1 AND d->5->>'previous' IS NULL) OR EXISTS (
              SELECT 1 FROM ems_releases WHERE client=d->>0 AND project=d->>1
              AND month=(d->>2)::date AND revision=(d->>3)::integer-1
              AND payload->>'manifest'=d->5->>'previous'))
           ON CONFLICT DO NOTHING RETURNING signature
          ), log AS (INSERT INTO events(action,reference) SELECT 'EMS',signature FROM saved)
          SELECT to_json(signature) FROM saved;""")
        if not result:
            require(not self.status()["stopped"] and self.latest(scope,month)==data, "release_conflict")
        return signed

    def prepare(self, report, mail):
        require(not self.status()["stopped"], "stopped")
        key = report["period"]["key"]
        snapshot = dict(report=report, mail_hash=digest(mail))
        data = literal(dict(key=key, snapshot=snapshot, binding=digest(snapshot)))
        active = self._run("""
          WITH src AS (SELECT """+data+""" AS d), gate AS (
            SELECT generation FROM owner_control WHERE principal=current_user AND NOT stopped FOR UPDATE
          ), saved AS (
            INSERT INTO report_runs(run_key,generation,snapshot,binding,state)
            SELECT d->>'key',generation,d->'snapshot',d->>'binding','READY' FROM src,gate
            ON CONFLICT(run_key) DO UPDATE SET generation=EXCLUDED.generation,
                snapshot=EXCLUDED.snapshot,binding=EXCLUDED.binding,prepared_at=now()
              WHERE report_runs.state='READY'
            RETURNING run_key,binding
          ), log AS (INSERT INTO events(action,reference) SELECT 'PREPARE',binding FROM saved)
          SELECT to_json(binding) FROM saved;""")
        require(active==digest(snapshot), "stopped_or_duplicate")
        return active

    def read(self, key):
        data = self._run("""SELECT json_build_object('data',snapshot,'binding',binding)
           FROM report_runs JOIN owner_control USING (generation)
           WHERE NOT stopped AND principal=current_user AND state='READY'
           AND run_key="""+literal(key)+"#>>'{}';")
        require(data and data["binding"]==digest(data["data"]), "not_ready")
        return data

    def claim(self, key, binding):
        require(not self.status()["stopped"], "stopped")
        data = literal(dict(key=key,binding=binding))
        result = self._run("""
            WITH src AS (SELECT """+data+""" AS d), gate AS (
              SELECT generation FROM owner_control WHERE principal=current_user AND NOT stopped FOR UPDATE
            ), claimed AS (
              UPDATE report_runs r SET state='CLAIMED',claimed_at=now()
              FROM gate,src WHERE r.generation=gate.generation AND r.state='READY'
                AND r.run_key=d->>'key' AND r.binding=d->>'binding' RETURNING r.binding
            ), log AS (INSERT INTO events(action,reference) SELECT 'CLAIM',binding FROM claimed)
            SELECT to_json(binding) FROM claimed;""")
        require(result==binding and result, "claim_conflict")

    def confirm(self, key, receipt):
        # A receipt can arrive after a stop. Recording it never authorizes another send.
        data = literal(dict(key=key, receipt=digest(identifier(receipt))))
        result = self._run("""
            WITH src AS (SELECT """+data+""" AS d), ack AS (
              UPDATE report_runs SET state='SENT',sent_at=now(),receipt=d->>'receipt'
              FROM src WHERE run_key=d->>'key' AND state='CLAIMED'
              AND EXISTS (SELECT 1 FROM owner_control WHERE principal=current_user) RETURNING binding
            ), log AS (INSERT INTO events(action,reference) SELECT 'SENT',binding FROM ack)
            SELECT to_json(binding) FROM ack;""")
        require(result, "confirmation_conflict")
