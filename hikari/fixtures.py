"""Reproducible synthetic inputs. No account or contact is real."""
from .demo import A

TODAY = "2026-11-02"
DUE = "2026-11-06"
HOLIDAYS = ("2026-11-04",)


def contract():
    return dict(contract="demo-contract", payment="net30", owner="planner", kgi="incremental_cf",
                proposal="proposal-v1", evidence="won-doc", permission="test-only",
                start="2026-10-01", end="2027-03-31", notice_days=30, price=300000,
                limits={"pages": 3, "posts": 4}, budget=10000, revisions=2, hours=40,
                response_h=4, resolution_h=16)


def website():
    def task(*deps, hours=1, **extra):
        return dict(after=list(deps), left=hours, owner="designer", due=DUE, **extra)
    tasks = {"WEB-001": task(hours=0, accepted=True, evidence="brief", finished=TODAY),
             "WEB-020": task("WEB-010P", "WEB-010S", "WEB-011"),
             "WEB-021": task("WEB-012"), "WEB-030": task("WEB-020", "WEB-021"),
             "WEB-040": task("WEB-030"), "launch": task("WEB-040", release=True)}
    needs = []
    for ref, device, spec, use in [("010P","PC","16x9","020"), ("010S","SP","9x16","020"),
                                    ("011","ALL","logo.svg","020"), ("012","ALL","case","021"),
                                    ("013","ALL","video","020")]:
        n = dict(id="n-"+ref, asset="photo-"+ref, task="WEB-"+ref, owner="designer",
                 due=DUE, cost=0, required=ref != "013", method="license", page="index",
                 section="case" if use=="021" else "hero", device=device, spec=spec,
                 accepted=True, rights="permit", expires="2027-01-01", uses=["WEB-"+use],
                 acceptance="spec-and-license")
        needs.append(n)
        if ref == "013":
            tasks["WEB-020"]["after"].append(n["task"])
        tasks[n["task"]] = task("WEB-001", need=n["id"], hours=0)
    return needs, tasks


def lp():
    return dict(research="research-11", audience="shops", offer="trial", headline="来店予約の体験",
                ad="ad-a", ad_offer="trial", cta="予約", ad_cta="予約", conversion="booking",
                version=1, evidence="terms", lp="lp-a", tracking="measurement-1",
                sections=[dict(copy="体験の流れ", needs=["hero"])],
                assets={"hero":dict(approval="creative-a", rights="rights-a",
                                    expires="2027-03-01", task="WEB-010P")})
