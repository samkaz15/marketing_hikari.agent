"""Host bridge for private spreadsheet inputs, report publication and Gmail receipts."""
from datetime import datetime, timezone
import os
from pathlib import Path
import sys

from .contracts import Rejected, decode, digest, encode, iso_date, require
from .postgres import Store
from .reporting import envelope, project, verify_delivery, window


def profile(root):
    path = Path(root)/"operations.json"
    info = path.stat()
    require(not path.is_symlink() and info.st_uid == os.getuid() and
            info.st_mode & 0o077 == 0, "unsafe_profile")
    cfg = decode(path.read_text(encoding="utf-8"))
    require(cfg["uid"] == os.getuid(), "owner")
    return cfg


def location(config, period):
    end = iso_date(period["end"])
    if period["kind"] == "WR":
        offset, rem = divmod((end-iso_date(config["week_end"])).days,7)
        require(rem==0, "weekly_anchor")
    else:
        anchor = iso_date(config["month_end"])
        offset = 12*(end.year-anchor.year) + end.month-anchor.month
    start = iso_date(config["source_start"])
    first = 6+(iso_date(period["start"])-start).days
    last = 6+(end-start).days
    require(first>=6 and offset>=0, "before_launch")
    return dict(row=6+offset, source_range=f"A{first}:E{last}",
                target_range=f"A{6+offset}:H{6+offset}")


def run(store, config, command, kind, now, payload=None):
    if command in ("stop","resume"):
        return store.switch(command=="stop")
    if command=="init":
        return store.install()
    state = store.status()
    if command=="status":
        return state
    require(not state["stopped"], "stopped")
    if command=="confirm":
        require(payload["key"].startswith(kind+"-"),"wrong_receipt")
        store.confirm(payload["key"],payload["id"])
        return dict(status="SENT")
    period = window(kind, now)
    loc = location(config, period)
    if command=="window":
        return dict(**period, **loc)
    mail = envelope(config, period, loc["row"])
    if command=="prepare":
        report = project(period, payload, config["ad_rate"])
        binding = store.prepare(report, mail)
        return dict(**loc, binding=binding, totals=report["totals"], note=report["note"],
                    commission=report["commission"])
    require(command=="claim", "command")
    saved = store.read(period["key"])
    require(saved["binding"]==payload["binding"] and saved["data"]["mail_hash"]==digest(mail),
            "binding_changed")
    verify_delivery(config, saved["data"]["report"], payload["evidence"])
    store.claim(period["key"], saved["binding"])
    return mail


def main():
    root = Path(__file__).resolve().parents[1]/"private"
    args = sys.argv[1:]
    require(1<=len(args)<=2,"arguments")
    cmd = args[0]
    kind = args[1] if len(args)==2 else None
    require((kind is None and cmd in ("status","stop","resume","init")) or
            (kind in ("WR","MBR") and cmd in ("window","prepare","claim","confirm")), "arguments")
    cfg = profile(root)
    payload = decode(sys.stdin.read(100000)) if cmd in ("prepare","claim","confirm") else None
    result = run(Store(root),cfg,cmd,kind,datetime.now(timezone.utc).isoformat(),payload)
    print(encode(result))


if __name__=="__main__":
    try:
        main()
    except Rejected as exc:
        sys.exit(str(exc))
    except (OSError,KeyError,TypeError,AttributeError,ValueError):
        sys.exit("configuration_or_input_error")
