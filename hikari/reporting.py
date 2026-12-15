"""Period, amounts and the allowlisted projection shared by both delivery routes."""
from calendar import monthrange
from datetime import date, timedelta
from decimal import Decimal
import re

from .contracts import decimal, iso_date, require, timestamp, zone
from .sales import address

LABEL = {"WR": "週報", "MBR": "月報"}
EPOCH = date(1899, 12, 30)


def window(kind, now):
    local = timestamp(now).astimezone(zone("Asia/Tokyo"))
    end = local.date()
    require(kind in LABEL, "report_kind")
    require(local.hour == 22 and (end.weekday() == 6 if kind == "WR" else
            end.day == monthrange(end.year, end.month)[1]), "not_due")
    start = end - timedelta(days=6) if kind == "WR" else end.replace(day=1)
    return dict(kind=kind, tab=LABEL[kind], start=str(start), end=str(end),
                first=(start-EPOCH).days, last=(end-EPOCH).days,
                key=kind+"-"+str(end))


def charges(actual, rate, monthly=None):
    fraction = decimal(rate)
    require(0 <= fraction <= 1, "fee_rate")
    values = [None if v in ("", None) else decimal(v) for v in (actual, monthly)]
    require(all(v is None or 0 <= v < 10**15 for v in values), "amount")
    spend, fixed = values
    return dict(actual=spend, commission=None if spend is None else spend*fraction, monthly=fixed)


def sheet_date(value):
    if type(value) is int:
        require(1 <= value <= 200000, "sheet_date")
        return value
    require(type(value) is str, "sheet_date")
    return (iso_date(value.replace("/", "-"))-EPOCH).days


def project(period, rows, rate):
    """Read A:E only. Never propagate spreadsheet text, formulas or internal notes."""
    first, last = period["first"], period["last"]
    days = last - first + 1
    require(type(rows) is list and len(rows) <= days, "row_count")
    by_day = {}
    for row in rows:
        require(type(row) is list and 1 <= len(row) <= 5, "input_columns")
        serial = sheet_date(row[0])
        require(first <= serial <= last and serial not in by_day, "date_conflict")
        values = [None if v in (None, "") else v for v in row[1:]]
        require(all(v is None or type(v) is int and 0 <= v < 10**12 for v in values), "invalid_metric")
        by_day[serial] = values+[None]*(4-len(values))
    series = [by_day.get(i, [None]*4) for i in range(first, last+1)]
    totals = [None if None in column else sum(column) for column in zip(*series)]
    fee = charges(totals[-1], rate)["commission"]
    missing = [label for label, v in zip(("問合せ","商談","受注","広告費"),totals) if v is None]
    note = "速報　" + ("要確認　" + "・".join(missing) + "の記録が不足" if missing
            else "全日分を集計。締め後の変更を確認" )
    return dict(period=period, rows=series, totals=totals, commission=fee, note=note)


def envelope(config, period, row):
    require(type(row) is int and 6 <= row <= 100000, "report_row")
    book = config["book"]
    require(re.fullmatch(r"[a-zA-Z0-9_-]{12,128}", book) and book != config["source"], "report_book")
    gid = config["tabs"][period["tab"]]
    require(type(gid) is int and gid >= 0, "report_tab")
    sender, recipient = address(config["sender"]), address(config["recipient"])
    require(sender == recipient, "self_delivery_only")
    url = f"https://docs.google.com/spreadsheets/d/{book}/edit#gid={gid}&range=A{row}:H{row}"
    return dict(sender=sender, to=recipient, subject=f"【{period['tab']}】{period['end']} 22時速報",
                body=f"{period['start']} 〜 {period['end']} の集計結果です（日本時間）。\n{url}",
                reply_to=False)


def verify_delivery(config, report, evidence):
    """Require actual account, Drive ACL and the full row read back from the output book."""
    require(set(evidence) == {"account", "book", "permissions", "values", "rate"}, "evidence")
    require(address(evidence["account"]) == address(config["sender"]), "wrong_sender")
    require(evidence["book"] == config["book"], "wrong_book")
    acl = evidence["permissions"]
    require(len(acl)==2 and all(x["type"]=="user" for x in acl) and
            sum(x["role"]=="owner" for x in acl)==1 and
            any(x["role"]=="reader" and address(x["emailAddress"])==address(config["recipient"])
                for x in acl), "wrong_acl")
    values = evidence["values"]
    require(len(values)==8 and decimal(evidence["rate"])==decimal(config["ad_rate"]), "readback")
    period = report["period"]
    require([sheet_date(x) for x in values[:2]] == [period["first"],period["last"]] and
            values[-1]==report["note"], "readback")
    for i,(actual, expected) in enumerate(zip(values[2:7],report["totals"]+[report["commission"]])):
        if expected is None:
            require(actual in (None,""), "readback")
        else:
            # Sheets returns binary floating point for a fee, while counts and spend are integers.
            tolerance = Decimal("0.000001") if i==4 else 0
            require(abs(decimal(actual)-decimal(expected)) <= tolerance, "readback")
