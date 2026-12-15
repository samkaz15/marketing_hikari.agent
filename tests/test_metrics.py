import unittest
from decimal import Decimal

from hikari.contracts import Rejected, decimal
from hikari.demo import PERIOD, daily, definition
from hikari.metrics import (RATIOS, aggregate, assess, client, company, divide,
                            metric, payback)


class Finance(unittest.TestCase):
    def test_independent_statements(self):
        actual = company(revenue=100, cogs=40, sga=10, invoiced=100, receipts=60,
                         payments=35, opening_ar=0, adjustment=0, direct_cost=40,
                         allocated_fixed=10, actual_hours=5, pipeline=[(200, "0.5", "evidence")])
        self.assertEqual(actual, dict(gross_profit=60, operating_profit=50, cash_flow=25,
                                      uncollected=40, expected_revenue=100, contribution=50,
                                      profit_per_hour=10))
        customer = client(sales=120, cogs=60, variable_cost=50, cash_in=90, cash_out=50,
                          baseline_cf=30, baseline_method="PREVIOUS")
        self.assertEqual(customer["actual_cf"], 40)
        self.assertEqual(customer["incremental_cf"], 10)
        self.assertEqual(customer["effect_class"], "ESTIMATED")
        self.assertEqual(customer["contribution_margin"], 70)

    def test_proxy_missing_and_baseline(self):
        args = dict(sales=100, cogs=40, variable_cost=35, cash_in=None, cash_out=80)
        self.assertIsNone(client(**args)["actual_cf"])
        args["cash_in"] = 10
        self.assertEqual(client(**args)["actual_cf"], -70)
        self.assertIsNone(client(**args)["incremental_cf"])
        with self.assertRaises(Rejected):
            client(**args, baseline_cf=1)

    def test_exact_decimal_inputs(self):
        self.assertEqual(decimal("0.1") + decimal("0.2"), Decimal("0.3"))
        for bad in ["NaN", True, "1e400", "Infinity", 0.1, "bad"]:
            with self.assertRaises(Rejected):
                decimal(bad)
        self.assertEqual(divide(1, 8).display(percent=True), "12.50%")

    def test_all_rates_and_zero(self):
        for name, (num, den) in RATIOS.items():
            with self.subTest(name=name):
                factor = 1000 if name == "CPM" else 1
                self.assertEqual(metric(name, {num: 8, den: 2}).amount, 4 * factor)
                self.assertEqual(metric(name, {num: 0, den: 2}).amount, 0)
                self.assertEqual(metric(name, {num: 1, den: 0}).reason, "ZERO_DENOMINATOR")
                self.assertEqual(metric(name, {}).display(), "N/A")

    def test_payback_without_double_subtraction(self):
        self.assertEqual(payback([-100, 20, 35, 45]).amount, 3)
        self.assertEqual(payback([-100, 20]).reason, "NOT_RECOVERED")
        self.assertEqual(payback([-100, None, 100]).reason, "MISSING")

    def test_score_bands_unrounded(self):
        for actual, label in [("69.999", "要改善"), (70, "警告"), (80, "注意"),
                              (90, "正常監視"), (100, "達成"), (110, "好調")]:
            self.assertEqual(assess(actual, 100)["rating"], label)
        self.assertEqual(assess(100, 80, "LOWER")["achievement"], Decimal("0.8"))
        self.assertEqual(assess(-60, -100)["gap"], 40)
        self.assertIsNone(assess(-60, -100)["achievement"])
        self.assertEqual(assess(0, 0)["rating"], "達成")
        self.assertEqual(assess(1, None)["rating"], "N/A")
        for x in (70, 90):
            self.assertEqual(assess(x, direction="RANGE", lower=70, upper=90)["rating"], "適合")
        self.assertEqual(assess(92, direction="RANGE", lower=70, upper=90)["gap"], 2)

    def test_ratio_reduction(self):
        a, b = daily(1, 1, 10), daily(2, 9, 990)
        result = aggregate([a, b, a], PERIOD, definition(), "0.01")
        self.assertEqual(result["actual_value"], Decimal("0.01"))
        self.assertEqual((result["numerator"], result["denominator"]), (10, 1000))
        self.assertEqual(result, aggregate([b, a], PERIOD, definition(), "0.01"))
        self.assertEqual(aggregate([daily(1, 0, 0)], PERIOD, definition())["reason"],
                         "ZERO_DENOMINATOR")

    def test_incomplete_and_mixed(self):
        a, b = daily(1, 1, 10), daily(2, 9, 990)
        self.assertIsNone(aggregate([a], PERIOD, definition(), expected_dates=[a["event_date"],
                                  b["event_date"]])["actual_value"])
        result = aggregate([a], PERIOD, dict(definition(), min_sample=11), "0.2")
        self.assertEqual((result["rating"], result["reason"]), ("N/A", "SMALL_SAMPLE"))
        for key, val in [("project_id", "other"), ("maturity", "24H"), ("metric_version", 2),
                         ("axis_id", "other"), ("currency", "USD"), ("unit", "percent"),
                         ("event_date", "2026-10-31")]:
            with self.subTest(key=key), self.assertRaises(Rejected):
                aggregate([a, {**b, key: val}], PERIOD, definition())

    def test_recurring_quotient_is_rated_before_display_rounding(self):
        result = aggregate([daily(1, 1, 3)], PERIOD, definition(), "0.333333333334")
        self.assertEqual(result["actual_value"], Decimal(1) / 3)
        self.assertEqual(result["rating"], "正常監視")
        self.assertEqual(divide(1, 3).display(percent=True), "33.33%")
        self.assertEqual(divide("1e18", "1e-12").display(), "1,000,000,000,000,000,000,000,000,000,000.00")

    def test_disjoint_events_and_expected_calendar(self):
        a, b = daily(1, 1, 10), daily(2, 9, 990)
        for diff in (dict(event_set=a["event_set"]), dict(channel_id="other"),
                     dict(source_set="different")):
            with self.assertRaises(Rejected):
                aggregate([a, dict(b, **diff)], PERIOD, definition())
        for dates in ([], ["2026-10-01"], [PERIOD, PERIOD]):
            with self.assertRaisesRegex(Rejected, "invalid_calendar"):
                aggregate([a], PERIOD, definition(), expected_dates=dates)

    def test_sum_and_end_balance(self):
        rows = [dict(daily(i, 0, 1), actual_value=i) for i in (2, 1)]
        for mode, value in [("SUM", 3), ("LAST", 2)]:
            self.assertEqual(aggregate(rows, PERIOD, dict(definition(), aggregation=mode))["actual_value"],
                             value)
        with self.assertRaises(Rejected):
            aggregate(rows, PERIOD, dict(definition(), aggregation="DISTINCT"))
