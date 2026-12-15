"""Deterministic amounts, ratios, goal evaluation and revision-aware summaries."""
from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP, localcontext
from typing import Optional

from .contracts import decimal, digest, iso_date, require


@dataclass(frozen=True)
class Value:
    amount: Optional[Decimal]
    reason: Optional[str] = None

    def display(self, percent=False):
        if self.amount is None:
            return "N/A"
        with localcontext() as ctx:
            ctx.prec = max(ctx.prec, self.amount.adjusted() + 6)
            value = self.amount * (100 if percent else 1)
            rounded = value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        return f"{rounded:,}" + ("%" if percent else "")


def divide(numerator, denominator, multiplier=1):
    if numerator is None or denominator is None:
        return Value(None, "MISSING")
    n, d = decimal(numerator), decimal(denominator)
    if not d:
        return Value(None, "ZERO_DENOMINATOR")
    require(d > 0, "negative_denominator")
    return Value(n * decimal(multiplier) / d)


# Keyed by definition, not by display label. Aggregation never averages rates.
RATIOS = {
    "GPM": ("gross_profit", "sales"),
    "CVR": ("conversions", "sessions"),
    "CVR_CLICK": ("conversions", "clicks"),
    "CTR": ("clicks", "impressions"),
    "CPC": ("ad_spend", "clicks"),
    "CPM": ("ad_spend", "impressions"),
    "CPA": ("ad_spend", "conversions"),
    "CPL": ("ad_spend", "leads"),
    "CAC": ("acquisition_cost", "new_customers"),
    "ROAS": ("attributed_sales", "ad_spend"),
    "ROI": ("net_incremental_profit", "investment"),
    "WIN": ("won", "opportunities"),
    "MEETING": ("meetings", "leads"),
    "AOV": ("order_sales", "orders"),
    "LTV_REV": ("cohort_revenue", "cohort_size"),
    "LTV_CM": ("cohort_margin", "cohort_size"),
    "RET": ("retained", "cohort_size"),
    "CHURN": ("cancelled", "opening_contracts"),
    "COLLECT": ("collected_due", "invoices_due"),
    "PER_HOUR": ("contribution", "actual_hours"),
    "UTIL_PLAN": ("planned_hours", "available_hours"),
    "UTIL_ACT": ("actual_hours", "available_hours"),
    "QUAL": ("qualified", "inquiries"),
    "VISIT": ("visits", "bookings"),
    "REPURCHASE": ("return_buyers", "eligible_customers"),
}


def metric(name, values):
    require(name in RATIOS, "unknown_metric")
    num, den = RATIOS[name]
    return divide(values.get(num), values.get(den), 1000 if name == "CPM" else 1)


def _difference(base, *costs):
    if any(x is None for x in (base, *costs)):
        return None
    return decimal(base) - sum(decimal(c) for c in costs)


def company(*, revenue, cogs, sga, invoiced, receipts, payments, opening_ar,
            adjustment, direct_cost, allocated_fixed, actual_hours, pipeline=()):
    """Pipeline items are (amount, probability, evidence) for open deals only."""
    gross = _difference(revenue, cogs)
    contribution = _difference(revenue, direct_cost, allocated_fixed)
    expected = Decimal(0)
    for amount, probability, evidence in pipeline:
        require(evidence and 0 <= decimal(probability) <= 1, "unsupported_probability")
        expected += decimal(amount) * decimal(probability)
    ar = None
    if None not in (opening_ar, invoiced, receipts, adjustment):
        ar = decimal(opening_ar) + decimal(invoiced) - decimal(receipts) + decimal(adjustment)
    return dict(gross_profit=gross, operating_profit=_difference(gross, sga),
                cash_flow=_difference(receipts, payments), uncollected=ar,
                contribution=contribution, profit_per_hour=divide(contribution, actual_hours).amount,
                expected_revenue=expected)


def client(*, sales, cogs, variable_cost, cash_in, cash_out, baseline_cf=None,
           baseline_method=None, settlement_state="FINAL"):
    require(settlement_state in {"FINAL", "PRELIMINARY", "MISSING"}, "invalid_settlement")
    actual = _difference(cash_in, cash_out)
    require(not (settlement_state == "MISSING" and actual is not None), "missing_with_value")
    if baseline_cf is not None:
        require(baseline_method in {"ESTIMATE", "CONTROL", "SEASONAL", "PREVIOUS"}, "missing_basis")
    increment = _difference(actual, baseline_cf)
    return dict(gross_profit=_difference(sales, cogs),
                contribution_margin=_difference(sales, variable_cost), actual_cf=actual,
                incremental_cf=increment, effect_class="ESTIMATED" if increment is not None else "N/A")


def payback(cash_flows):
    """Index zero is the initial outflow. No second subtraction of investment."""
    require(cash_flows and decimal(cash_flows[0]) < 0, "initial_outflow_required")
    balance = Decimal(0)
    for index, value in enumerate(cash_flows):
        if value is None:
            return Value(None, "MISSING")
        balance += decimal(value)
        if balance >= 0:
            return Value(Decimal(index))
    return Value(None, "NOT_RECOVERED")


BANDS = (("1.10", "好調"), ("1", "達成"), ("0.90", "正常監視"),
         ("0.80", "注意"), ("0.70", "警告"), ("0", "要改善"))


def assess(actual, target=None, direction="HIGHER", *, lower=None, upper=None):
    return _assess(None if actual is None else decimal(actual), target, direction, lower, upper)


def _assess(x, target, direction, lower, upper):
    """A quotient can have more decimal places than an external input permits."""
    require(direction in {"HIGHER", "LOWER", "RANGE"}, "invalid_direction")
    if x is None:
        return dict(rating="N/A", achievement=None, gap=None, reason="NO_ACTUAL")
    if direction == "RANGE":
        lo, hi = decimal(lower), decimal(upper)
        require(lo <= hi, "invalid_range")
        return dict(rating="適合" if lo <= x <= hi else ("下限未満" if x < lo else "上限超過"),
                    achievement=None, gap=x - min(max(x, lo), hi), reason="RANGE")
    if target is None:
        return dict(rating="N/A", achievement=None, gap=None, reason="NO_TARGET")
    y = decimal(target)
    gap = x - y
    if min(x, y) <= 0:
        good = gap >= 0 if direction == "HIGHER" else gap <= 0
        return dict(rating="達成" if good else "未達", achievement=None, gap=gap, reason="SIGNED")
    ratio = x / y if direction == "HIGHER" else y / x
    return dict(rating=next(label for bound, label in BANDS if ratio >= Decimal(bound)),
                achievement=ratio, gap=gap, reason=None)


AXES = ("client_id", "project_id", "metric_id", "metric_version", "axis_id", "unit",
        "currency", "tax_basis", "maturity", "reporting_timezone", "source_set", "channel_id")


def aggregate(rows, month, definition, target=None, *, expected_dates=None):
    """Rows must be the active revisions of one comparable series, already scoped."""
    require(iso_date(month).day == 1, "not_month_start")
    require(rows, "no_rows")
    if target is not None:
        target = decimal(target)
    if expected_dates is not None:
        expected_dates = sorted(expected_dates)
        require(expected_dates and len(expected_dates) == len(set(expected_dates))
                and all(iso_date(day).replace(day=1).isoformat() == month for day in expected_dates),
                "invalid_calendar")
    mode = definition["aggregation"]
    require(mode in {"RATIO", "SUM", "LAST"}, "requires_distinct_event_source")
    require((rows[0]["metric_id"], rows[0]["metric_version"]) ==
            (definition["metric_id"], definition["metric_version"]), "wrong_definition")
    dates, unique = set(), {}
    for row in rows:
        require(all(row.get(k) == rows[0].get(k) for k in AXES), "incomparable")
        day = iso_date(row["event_date"])
        require(day.replace(day=1).isoformat() == month, "wrong_month")
        require(iso_date(definition["valid_from"]) <= day and
                (not definition.get("valid_to") or day < iso_date(definition["valid_to"])),
                "outside_definition")
        key = row["event_date"], row["subject_id"]
        if key in unique:
            require(digest(row) == digest(unique[key]), "conflicting_daily_value")
        unique[key] = row
        dates.add(row["event_date"])
    ordered = [unique[key] for key in sorted(unique)]
    require(len({r["event_set"] for r in ordered}) == len(ordered), "overlapping_event_set")
    missing = any(r["data_status"] in {"MISSING", "INVALID"} for r in ordered)
    if expected_dates is not None:
        missing |= dates != set(expected_dates)
    n = d = None
    if missing:
        result = Value(None, "INCOMPLETE")
    elif mode == "RATIO":
        require(all(r.get("numerator") is not None and r.get("denominator") is not None
                    and decimal(r["denominator"]) >= 0 for r in ordered), "missing_components")
        n = sum(decimal(r["numerator"]) for r in ordered)
        d = sum(decimal(r["denominator"]) for r in ordered)
        result = divide(n, d, 1000 if definition["metric_id"] == "CPM" else 1)
    elif mode == "LAST":
        require(len({r["subject_id"] for r in ordered}) == 1, "ambiguous_balance")
        result = Value(decimal(ordered[-1]["actual_value"]))
    else:
        result = Value(sum(decimal(r["actual_value"]) for r in ordered))
    minimum = definition.get("min_sample", 0)
    too_small = (d if d is not None else len(ordered)) < minimum
    rating = _assess(None if too_small else result.amount, target, definition["direction"],
                     definition.get("lower"), definition.get("upper"))
    reason = result.reason or ("SMALL_SAMPLE" if too_small else rating["reason"])
    states = {r["data_status"] for r in ordered}
    status = ("MISSING" if result.amount is None else "ESTIMATED" if "ESTIMATED" in states
              else "PRELIMINARY" if "PRELIMINARY" in states else "FINAL")
    return dict(rating=rating["rating"], achievement=rating["achievement"], gap=rating["gap"],
                actual_value=result.amount, numerator=n, denominator=d, reason=reason,
                data_status=status, input_hash=digest([ordered, definition, month, target,
                    sorted(expected_dates) if expected_dates is not None else None]))
