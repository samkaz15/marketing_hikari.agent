"""Optional direct Google API host. Shares the same PostgreSQL claims as the app."""
from datetime import datetime, timezone
from urllib.parse import quote

from .connectors import SEND, gmail_delivery
from .contracts import decimal, digest, require
from .live import run
from .reporting import sheet_date
from .sales import address
from .services import account_allowed, request


def utcnow():
    return datetime.now(timezone.utc).isoformat()


def deliver(store, config, kind, credential, *, transport=request, clock=utcnow):
    """Host supplies short-lived, separately scoped access tokens. No retry after claim."""
    def call(cmd, data=None):
        return run(store, config, cmd, kind, clock(), data)

    slot = call("window")
    start_state = store.status()
    book, source = config["book"], config["source"]
    require(book!=source and all(account_allowed(config,"sheets",x) for x in (book,source))
            and account_allowed(config,"drive",book) and
            account_allowed(config,"gmail",config["sender"]), "binding")
    for key in (book,source):
        from re import fullmatch
        require(fullmatch(r"[A-Za-z0-9_-]{12,128}",key),"invalid_book")
    def check():
        require(not start_state["stopped"] and store.status()==start_state and
                call("window")==slot, "gate_changed")
    def get(service,host,path,token=None,payload=None):
        check()
        token=token or credential(service)
        require(token, "missing_credential")
        return transport(host,path,token,payload=payload)
    def acl():
        data=get("drive","www.googleapis.com","/drive/v3/files/"+book+
                 "?fields=id,trashed,permissions(type,role,emailAddress)")
        require(data["id"]==book and data.get("trashed") is False, "wrong_book")
        perms=data["permissions"]
        require(len(perms)==2 and all(p["type"]=="user" for p in perms) and
                any(p["role"]=="owner" for p in perms) and any(p["role"]=="reader" and
                address(p["emailAddress"])==address(config["recipient"]) for p in perms), "wrong_acl")
        return perms
    def read(key,tab,area,formulas=False):
        path="/v4/spreadsheets/"+key+"/values/"+quote("'"+tab+"'!"+area,safe="")
        option="FORMULA" if formulas else "UNFORMATTED_VALUE"
        return get("sheets","sheets.googleapis.com",path+"?valueRenderOption="+option).get("values",[])
    acl()
    tab, row, area=slot["tab"],slot["row"],slot["target_range"]
    require(read(source,"運用実績","A5:E5")==[["実績日","問合せ数","商談数","受注数","広告実費（円）"]],
            "input_header")
    require(read(book,tab,"A5:H5")==[["対象開始日","集計日","問合せ数","商談数","受注数",
            "広告実費","運用手数料","集計状況・次の対応"]], "report_header")
    cells=read(book,tab,area,True)
    require(len(cells)==1 and 7<=len(cells[0])<=8 and
            [sheet_date(x) for x in cells[0][:2]]==[slot["first"],slot["last"]] and
            cells[0][6]==f'=IF(ISNUMBER(F{row}),F{row}*$B$2,"")', "target_layout")
    require(decimal(read(book,tab,"B2")[0][0])==decimal(config["ad_rate"]), "fee_changed")
    inputs=read(source,"運用実績",slot["source_range"])
    require(len(inputs)==slot["last"]-slot["first"]+1, "incomplete_source")
    saved=call("prepare",inputs)
    vals=[v if v is not None else "" for v in saved["totals"]]
    target=tab+"!"
    if any(v not in (None,"") for v in cells[0][2:6]+cells[0][7:]):
        require(cells[0][2:6]==vals and cells[0][7:]==[saved["note"]],"already_populated")
    else:
        updates=[dict(range=target+f"C{row}:F{row}",values=[vals]),
                 dict(range=target+f"H{row}",values=[[saved["note"]]])]
        get("sheets","sheets.googleapis.com","/v4/spreadsheets/"+book+"/values:batchUpdate",
            payload=dict(valueInputOption="RAW",data=updates))
    actual=read(book,tab,area)[0]
    token=credential("gmail")
    require(token,"missing_credential")
    current=get("gmail","gmail.googleapis.com","/gmail/v1/users/me/profile",token)["emailAddress"]
    evidence=dict(account=current,book=book,permissions=acl(),values=actual,
                  rate=read(book,tab,"B2")[0][0])
    mail=call("claim",dict(binding=saved["binding"],evidence=evidence))
    def send(path,payload):
        return 200,get("gmail","gmail.googleapis.com",path,token,payload)
    receipt=gmail_delivery(send,mail["sender"],mail["to"],digest(mail),permissions=[SEND])(mail)
    require(receipt,"uncertain_delivery")
    return call("confirm",dict(key=slot["key"],id=receipt))
