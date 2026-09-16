"""Metric gaps must stay gaps: unavailable never satisfies a threshold."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.reddit_radar.metric_value import (  # noqa: E402
    MetricValueError,
    kdroi,
    parse_metric_value,
    rank_by_kdroi,
    satisfies,
)


def _num(value):
    return {"value": value, "provider": "semrush"}


def _gap(reason="Semrush reports 不可用"):
    return {"value": None, "provider": "semrush", "unavailable_reason": reason}


class ParseTest(unittest.TestCase):
    def test_null_value_needs_a_stated_reason(self) -> None:
        with self.assertRaises(MetricValueError):
            parse_metric_value({"value": None, "provider": "semrush"}, "kd", kind="kd")
        with self.assertRaises(MetricValueError):
            parse_metric_value(
                {"value": None, "provider": "semrush", "unavailable_reason": "  "},
                "kd", kind="kd",
            )

    def test_value_and_reason_together_are_refused(self) -> None:
        with self.assertRaises(MetricValueError):
            parse_metric_value(
                {"value": 34, "provider": "semrush", "unavailable_reason": "x"},
                "kd", kind="kd",
            )

    def test_gap_is_not_zero(self) -> None:
        gap = parse_metric_value(_gap(), "kd", kind="kd")
        zero = parse_metric_value(_num(0), "kd", kind="kd")
        self.assertFalse(gap.available)
        self.assertTrue(zero.available)
        self.assertIsNone(gap.value)
        self.assertEqual(zero.value, 0.0)

    def test_kind_bounds(self) -> None:
        with self.assertRaises(MetricValueError):
            parse_metric_value(_num(101), "kd", kind="kd")
        with self.assertRaises(MetricValueError):
            parse_metric_value(_num(-1), "cpc", kind="number")
        with self.assertRaises(MetricValueError):
            parse_metric_value(_num(1.5), "volume", kind="int")
        with self.assertRaises(MetricValueError):
            parse_metric_value(_num(True), "volume", kind="int")

    def test_actual_reports_the_gap_not_a_number(self) -> None:
        gap = parse_metric_value(_gap("no data"), "kd", kind="kd")
        self.assertEqual(gap.actual, {"status": "unavailable", "reason": "no data"})


class SatisfiesTest(unittest.TestCase):
    def test_unavailable_fails_every_threshold(self) -> None:
        gap = parse_metric_value(_gap(), "kd", kind="kd")
        # The exact scenario that forced the EV batch into a false choice:
        # a missing KD must not slip past `max_kd <= 45` the way 0 would.
        self.assertFalse(satisfies(gap, "<=", 45))
        self.assertFalse(satisfies(gap, "<=", 100))
        self.assertFalse(satisfies(gap, ">=", 0))

    def test_zero_still_behaves_as_zero(self) -> None:
        zero = parse_metric_value(_num(0), "kd", kind="kd")
        self.assertTrue(satisfies(zero, "<=", 45))
        self.assertFalse(satisfies(zero, ">=", 100))

    def test_unknown_operator_is_rejected(self) -> None:
        with self.assertRaises(MetricValueError):
            satisfies(parse_metric_value(_num(1), "x", kind="number"), "!=", 1)


class KdroiTest(unittest.TestCase):
    def _v(self, volume, cpc, kd):
        return (
            parse_metric_value(_num(volume), "v", kind="int"),
            parse_metric_value(_num(cpc), "c", kind="number"),
            parse_metric_value(_num(kd), "k", kind="kd"),
        )

    def test_matches_the_documented_example(self) -> None:
        # audiobook speed calculator: 1600 * 13.9 / 7 = 3177.14 in the source table
        v, c, k = self._v(1600, 13.9, 7)
        self.assertAlmostEqual(kdroi(v, c, k), 3177.14, places=2)

    def test_measured_ev_keyword(self) -> None:
        v, c, k = self._v(140, 1.16, 34)
        self.assertAlmostEqual(kdroi(v, c, k), 4.78, places=2)

    def test_kd_zero_is_undefined_not_infinite(self) -> None:
        v, c, k = self._v(1900, 0.98, 0)
        self.assertIsNone(kdroi(v, c, k))

    def test_any_gap_makes_it_uncomputable(self) -> None:
        v, c, _ = self._v(140, 1.16, 34)
        gap = parse_metric_value(_gap(), "k", kind="kd")
        self.assertIsNone(kdroi(v, c, gap))


class RankTest(unittest.TestCase):
    def test_orders_desc_and_puts_uncomputable_last(self) -> None:
        rows = [
            {"keyword": "b", "kdroi": 4.78},
            {"keyword": "z", "kdroi": None},
            {"keyword": "a", "kdroi": 729.0},
            {"keyword": "c", "kdroi": 0.80},
        ]
        ordered = rank_by_kdroi(rows)
        self.assertEqual([r["keyword"] for r in ordered], ["a", "b", "c", "z"])
        self.assertEqual([r["rank"] for r in ordered], [1, 2, 3, 4])

    def test_ranking_needs_no_gate(self) -> None:
        # Ranking is a first-class artifact: no pass/fail input, no gate.
        ordered = rank_by_kdroi([{"keyword": "x", "kdroi": 1.0}])
        self.assertEqual(ordered[0]["rank"], 1)
        self.assertNotIn("passed", ordered[0])


if __name__ == "__main__":
    unittest.main()
