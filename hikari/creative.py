"""Reusable creative inventories, pre-registered experiments and revocable knowledge."""
from math import sqrt
from statistics import NormalDist

from .contracts import (HQ, digest, identifier, iso_date, require, decimal,
                        encode, decode)
from .pmo import nonnegative


def shortlist(designs, day, purpose, cms, tags):
    results = []
    for item in designs:
        reasons = [code for code, ok in (
            ("reference_only", item["reuse"] is True and item.get("license")),
            ("expired", iso_date(day) <= iso_date(item["expires"])),
            ("purpose", purpose in item["purposes"]), ("cms", item["cms"] == cms)) if not ok]
        results.append(dict(id=identifier(item["id"]), version=item["version"], reasons=reasons,
                            matched=len(set(tags) & set(item["tags"])), hours=nonnegative(item["hours"])))
    return sorted(results, key=lambda x: (bool(x["reasons"]), -x["matched"], x["hours"], x["id"]))


def landing_page(data, day):
    for key in ("research", "audience", "offer", "headline", "ad", "cta", "conversion",
                "version", "evidence", "sections", "assets", "lp", "tracking"):
        require(data.get(key), "missing_lp_detail")
    require(data["offer"] == data["ad_offer"] and data["cta"] == data["ad_cta"],
            "message_mismatch")
    require(all(s.get("copy") and set(s["needs"]) <= data["assets"].keys()
                for s in data["sections"]), "missing_section_asset")
    require(all(asset.get("approval") and asset.get("rights") and
                iso_date(asset["expires"]) >= iso_date(day) and asset.get("task")
                for asset in data["assets"].values()), "rights_hold")
    return dict(fingerprint=digest(data), publication="DRAFT", lp=data["lp"], version=data["version"])


class Experiment:
    """A stable per-unit assignment. Only a single primary binary outcome is counted."""
    def __init__(self, key, versions, start, end, required, effect, *, unit="visitor", confidence=.95):
        require(unit in ("visitor", "company") and len(versions) == 2 and len(set(versions)) == 2
                and iso_date(start) <= iso_date(end) and type(required) is int and required > 0
                and 0 < confidence < 1 and 0 <= decimal(effect) <= 1, "experiment_plan")
        self.versions, self.start, self.end = tuple(versions), start, end
        self.required, self.effect, self.confidence = required, float(effect), confidence
        self.key = digest([identifier(key), versions, unit, start, end, required, effect, confidence])
        self.assignments, self.converted, self.quarantine = {}, set(), set()

    def assign(self, subject, day, observed=None):
        require(iso_date(self.start) <= iso_date(day) <= iso_date(self.end), "outside_experiment")
        variant = self.versions[int(digest([self.key, identifier(subject)]), 16) % 2]
        if observed is not None and observed != variant:
            self.quarantine.add(subject)
        require(subject not in self.quarantine, "assignment_conflict")
        self.assignments[subject] = variant
        return variant

    def convert(self, subject, version, day):
        require(self.assignments.get(subject) == version and subject not in self.quarantine
                and self.start <= iso_date(day).isoformat() <= self.end, "unassigned_conversion")
        self.converted.add(subject)

    def evaluate(self, day, *, measurement, margin, rights, within_budget):
        counts = [(sum(v == k and u in self.converted for u, v in self.assignments.items()),
                   sum(v == k for v in self.assignments.values())) for k in self.versions]
        decision = dict(counts=counts, status="MORE_DATA", plan=self.key)
        if not all((rights, within_budget, measurement)):
            return dict(decision, status="STOP")
        (a, n), (b, m) = counts
        if (self.quarantine or iso_date(day) < iso_date(self.end) or min(n, m) < self.required
                or abs(n-m) > 3 * sqrt(n+m) or min(a, b, n-a, m-b) < 5):
            return decision
        p, q = a/n, b/m
        radius = NormalDist().inv_cdf((1+self.confidence)/2) * sqrt(p*(1-p)/n + q*(1-q)/m)
        delta = q - p
        return dict(decision, delta=delta, interval=[delta-radius, delta+radius],
                    status="ADOPT" if margin and delta >= self.effect and delta > radius else "REVIEW")


class Knowledge:
    """Publish aggregates only. Search checks every source again at retrieval time."""
    def __init__(self):
        self.private, self.groups, self.revoked, self.derivatives = {}, {}, set(), {}

    def record(self, scope, entry):
        require(scope != HQ and entry["result"] in {"SUCCESS", "FAILURE", "UNKNOWN"}
                and all(entry.get(k) for k in ("evidence", "counter", "hypothesis", "purpose",
                                                "sample", "expires", "condition", "reproducibility"))
                and type(entry["sample"]) is int and entry["sample"] > 0, "incomplete_knowledge")
        key = digest([scope.pair, entry])
        self.private[key] = (scope, decode(encode(entry)))
        return key

    def _valid(self, keys, day, purpose):
        return all(k in self.private and k not in self.revoked and
                   self.private[k][1].get("permission") and self.private[k][1]["purpose"] == purpose
                   and iso_date(self.private[k][1]["expires"]) >= iso_date(day) for k in keys)

    def share(self, keys, day, purpose, *, minimum, max_share, reviewers, anonymized):
        require(anonymized is True and {"PJ-13", "HQ-08", "MANAGER"} <= set(reviewers)
                and self._valid(keys, day, purpose), "sharing_denied")
        require(minimum >= 2 and len({self.private[k][0].client for k in keys}) == len(keys)
                and len(keys) >= minimum, "small_group")
        rows = [self.private[k][1] for k in keys]
        total = sum(r["sample"] for r in rows)
        require(0 < decimal(max_share) < 1 and max(r["sample"] for r in rows)
                <= total * decimal(max_share), "dominant_contributor")
        for old, _, _ in self.groups.values():
            require(not set(old) & set(keys) or set(old) == set(keys), "differencing_risk")
        group = digest([sorted(keys), purpose])
        self.groups[group] = (tuple(keys), purpose, dict(sample=total, studies=len(keys),
            outcomes={v: sum(r["result"] == v for r in rows)
                      for v in ("SUCCESS", "FAILURE", "UNKNOWN")}, status="HYPOTHESIS"))
        return group

    def search(self, day, purpose):
        return {g: decode(encode(data)) for g, (keys, p, data) in self.groups.items()
                if p == purpose and self._valid(keys, day, p)}

    def use(self, group, artifact, day, purpose):
        require(group in self.search(day, purpose), "expired_knowledge")
        self.derivatives.setdefault(group, set()).add(identifier(artifact))

    def revoke(self, key):
        require(key in self.private, "unknown_knowledge")
        self.revoked.add(key)
        return sorted({artifact for g, (keys, _, _) in self.groups.items() if key in keys
                       for artifact in self.derivatives.get(g, ())})
