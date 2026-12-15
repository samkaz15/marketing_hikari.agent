"""Audit generated local reports, including notes, hidden sheets and embedded workbooks."""
from decimal import Decimal, ROUND_CEILING
from io import BytesIO
from xml.etree import ElementTree as ET
from zipfile import ZipFile
import re

from .contracts import require


def inspect_package(source, forbidden, *, embedded=False):
    charts, books, pages, tables, text = [], [], 0, 0, []
    with ZipFile(source) as z:
        require(sum(i.file_size for i in z.infolist()) < 50000000,"large_package")
        for name in z.namelist():
            require("/media/" not in name and not name.endswith((".bin",".vml")), "unapproved_media")
            if name.endswith(".xlsx"):
                require(not embedded,"nested_book")
                books.append(inspect_package(BytesIO(z.read(name)),forbidden,embedded=True))
            if not name.endswith((".xml",".rels")):
                continue
            root=ET.fromstring(z.read(name))
            combined="".join(root.itertext())+" ".join(v for node in root.iter() for v in node.attrib.values())
            require(all(term not in combined for term in forbidden),"private_text")
            for node in root.iter():
                require(node.get("TargetMode")!="External","external_link")
                require(node.get("hidden") not in ("1","true") and node.get("show") not in ("0","false")
                        and node.get("state") not in ("hidden","veryHidden"), "hidden_content")
            if re.fullmatch(r"ppt/slides/slide\d+\.xml",name):
                pages+=1
                tables+=len(root.findall(".//{*}tbl"))
                text.extend(t.text for t in root.findall(".//{*}t") if t.text)
            if root.tag.endswith("}chartSpace"):
                charts.extend(Decimal(n.text) for n in root.findall(".//{*}val//{*}pt/{*}v"))
            if embedded and name.startswith("xl/worksheets/"):
                for c in root.findall(".//{*}c"):
                    value=c.findtext("{*}v")
                    if value and c.get("t","n")=="n":
                        charts.append(Decimal(value))
    if embedded:
        return charts
    return dict(pages=pages,tables=tables,charts=charts,books=books,text="".join(text))


def check_deck(source, brief, kind, forbidden=()):
    result=inspect_package(source,(*forbidden,"operating_profit","uncollected","@example.invalid"))
    count={"proposal":15,"WR":3,"MBR":4}[kind]
    values=brief["views"]["WR" if kind=="WR" else "MBR"]
    target=(Decimal(values["sessions"])*Decimal(values["goal"])).to_integral_value(rounding=ROUND_CEILING)
    expected=[Decimal(values["conversions"]),target]
    require(result["pages"]==count and result["tables"]>0 and brief["company"] in result["text"],
            "missing_content")
    require(result["charts"]==expected and all(b==expected for b in result["books"]),"numeric_mismatch")
    return dict(pages=count,tables=result["tables"],workbooks=len(result["books"]))
