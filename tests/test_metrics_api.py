"""Fetch volume and CPC from DataForSEO without letting a gap become a zero."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.reddit_radar.keyword_import import import_semrush_exports  # noqa: E402
from src.reddit_radar.keyword_plan import build_keyword_plan, write_keyword_plan  # noqa: E402
from src.reddit_radar.metric_export import write_canonical_csv  # noqa: E402
from src.reddit_radar.metrics_api import (  # noqa: E402
    MAX_KEYWORDS_PER_REQUEST,
    MetricsApiConfigError,
    MetricsApiError,
    fetch_keyword_difficulty,
    fetch_search_volume,
    monthly_series,
    require_credentials,
    rows_from_results,
    year_over_year,
)


def item(keyword, volume=1000, cpc=1.50, competition="LOW", competition_index=12, **extra):
    payload = {
        "keyword": keyword, "search_volume": volume, "cpc": cpc,
        "competition": competition, "competition_index": competition_index,
        "low_top_of_page_bid": 0.80, "high_top_of_page_bid": 2.40,
    }
    payload.update(extra)
    return payload


def response(items, cost=0.0102):
    return {
        "status_code": 20000, "cost": cost,
        "tasks": [{"status_code": 20000, "cost": cost, "result": list(items)}],
    }


class Recorder:
    """Stands in for the network so batching and cost can be asserted."""

    def __init__(self, responses):
        self.responses = list(responses)
        self.payloads = []
        self.slept = []

    def post(self, payload):
        self.payloads.append(payload)
        return self.responses[len(self.payloads) - 1]

    def sleep(self, seconds):
        self.slept.append(seconds)

    def fetch(self, keywords, **kwargs):
        return fetch_search_volume(
            keywords, login="x", password="y",
            poster=self.post, sleeper=self.sleep, **kwargs)


class CredentialsTest(unittest.TestCase):
    def test_missing_credentials_name_both_variables(self):
        with self.assertRaises(MetricsApiConfigError) as caught:
            require_credentials({})
        message = str(caught.exception)
        self.assertIn("DATAFORSEO_LOGIN", message)
        self.assertIn("DATAFORSEO_PASSWORD", message)

    def test_credentials_are_read_from_the_environment(self):
        login, password = require_credentials(
            {"DATAFORSEO_LOGIN": " me@example.com ", "DATAFORSEO_PASSWORD": " secret "})
        self.assertEqual((login, password), ("me@example.com", "secret"))


class BatchingTest(unittest.TestCase):
    def test_deduplicates_before_spending_a_request(self):
        rec = Recorder([response([item("mortgage calculator")])])
        result = rec.fetch(["mortgage calculator", "Mortgage Calculator", " "])
        self.assertEqual(rec.payloads[0][0]["keywords"], ["mortgage calculator"])
        self.assertEqual(result["requested"], ["mortgage calculator"])

    def test_splits_at_the_endpoint_limit_and_waits_between_requests(self):
        keywords = [f"kw{n}" for n in range(MAX_KEYWORDS_PER_REQUEST + 5)]
        rec = Recorder([
            response([item(k) for k in keywords[:MAX_KEYWORDS_PER_REQUEST]]),
            response([item(k) for k in keywords[MAX_KEYWORDS_PER_REQUEST:]]),
        ])
        result = rec.fetch(keywords)
        self.assertEqual(len(rec.payloads), 2)
        self.assertEqual(len(rec.payloads[0][0]["keywords"]), MAX_KEYWORDS_PER_REQUEST)
        self.assertEqual(len(rec.payloads[1][0]["keywords"]), 5)
        self.assertEqual(len(rec.slept), 1)  # only between, never before the first
        self.assertEqual(result["requests_made"], 2)

    def test_reports_the_cost_the_provider_charged(self):
        rec = Recorder([response([item("a")], cost=0.0102)])
        self.assertEqual(rec.fetch(["a"])["cost_usd"], 0.0102)

    def test_a_failed_task_raises_rather_than_returning_no_rows(self):
        """An error must not read downstream as 'these keywords have no data'."""
        rec = Recorder([{
            "status_code": 20000, "cost": 0,
            "tasks": [{"status_code": 40501, "status_message": "invalid field", "result": None}],
        }])
        with self.assertRaises(MetricsApiError) as caught:
            rec.fetch(["a"])
        self.assertIn("40501", str(caught.exception))

    def test_a_failed_response_raises(self):
        rec = Recorder([{"status_code": 40200, "status_message": "payment required", "tasks": []}])
        with self.assertRaises(MetricsApiError):
            rec.fetch(["a"])


class HonestyTest(unittest.TestCase):
    """The same three refusals as the Keyword Planner path."""

    def test_competition_index_is_never_mapped_to_kd(self):
        rows, _ = rows_from_results(
            ["mortgage calculator"],
            {"mortgage calculator": item("mortgage calculator", competition_index=94,
                                         competition="HIGH")},
        )
        self.assertEqual(rows[0]["Keyword Difficulty"], "")
        self.assertEqual(rows[0]["Competition"], "HIGH")

    def test_a_null_volume_becomes_a_gap_not_a_zero(self):
        """Zero would fail `>= min_search_volume` as 'too small', not 'unknown'."""
        rows, no_data = rows_from_results(
            ["obscure term"], {"obscure term": item("obscure term", volume=None)})
        self.assertEqual(rows[0]["Volume"], "")
        self.assertNotEqual(rows[0]["Volume"], "0")
        self.assertEqual(no_data, ["obscure term"])

    def test_a_keyword_the_provider_omitted_still_gets_a_row(self):
        rows, no_data = rows_from_results(["asked but absent"], {})
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["Keyword"], "asked but absent")
        self.assertEqual(rows[0]["Volume"], "")
        self.assertEqual(no_data, ["asked but absent"])

    def test_cpc_falls_back_to_the_low_top_of_page_bid(self):
        rows, _ = rows_from_results(
            ["x"], {"x": item("x", cpc=None, low_top_of_page_bid=0.80)})
        self.assertEqual(rows[0]["CPC"], "0.80")

    def test_kd_sidecar_is_carried_through(self):
        rows, _ = rows_from_results(
            ["x"], {"x": item("x")}, kd_lookup={"x": 17})
        self.assertEqual(rows[0]["Keyword Difficulty"], "17")


class SeamTest(unittest.TestCase):
    """Fetched rows must be indistinguishable from converted ones, to S2."""

    RULES = {
        "max_kd": 29, "min_cpc": 0.1, "cpc_currency": "USD", "min_search_volume": 600,
        "excluded_intents": ["navigational"], "exclude_patterns": ["near me"],
        "rank_by": "kdroi", "shortlist_size": 20,
        "rules_source": "docs/keyword-selection-standard.md", "rules_rationale": "test",
    }

    def test_import_consumes_a_fetched_csv(self):
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            plan = build_keyword_plan(
                batch_id="df-01", seeds=[{"seed_term": "Calculator"}], rules=self.RULES)
            plan_dir = tmp / "plan"
            write_keyword_plan(plan, plan_dir)
            seed_id = plan["seed_specs"][0]["seed_id"]

            requested = ["mortgage calculator", "paycheck calculator", "no volume term"]
            results = {
                "mortgage calculator": item("mortgage calculator", volume=6600, cpc=1.71),
                "paycheck calculator": item("paycheck calculator", volume=5400, cpc=2.64),
                "no volume term": item("no volume term", volume=None, cpc=None,
                                       low_top_of_page_bid=None),
            }
            rows, no_data = rows_from_results(
                requested, results,
                kd_lookup={"mortgage calculator": 14, "paycheck calculator": 18},
                intent="Commercial")
            write_canonical_csv(rows, tmp / "fetched" / f"{seed_id}.csv")
            manifest = import_semrush_exports(
                plan_dir, [tmp / "fetched" / f"{seed_id}.csv"], tmp / "rank")

        self.assertEqual(no_data, ["no volume term"])
        self.assertEqual(manifest["counts"]["rows_read"], 3)
        self.assertEqual(manifest["counts"]["survivors"], 2)


if __name__ == "__main__":
    unittest.main()


class AbsoluteVolumeTest(unittest.TestCase):
    """The monthly array is the point: Trends gives share, this gives searches."""

    def months(self, pairs):
        return [{"year": y, "month": m, "search_volume": v} for y, m, v in pairs]

    def test_year_over_year_compares_the_same_month(self):
        got = year_over_year(self.months([
            (2025, 9, 100_000), (2025, 10, 90_000),
            (2026, 8, 130_000), (2026, 9, 120_000),
        ]))
        self.assertEqual(got["earlier"], "2025-09")
        self.assertEqual(got["later"], "2026-09")
        self.assertEqual(got["pct_change"], 20)

    def test_returns_none_when_the_series_does_not_reach_back_a_year(self):
        """Never compare whatever two points happen to exist."""
        self.assertIsNone(year_over_year(self.months([
            (2026, 7, 100), (2026, 8, 120), (2026, 9, 140)])))

    def test_ignores_months_with_no_volume(self):
        self.assertIsNone(year_over_year([
            {"year": 2025, "month": 9, "search_volume": None},
            {"year": 2026, "month": 9, "search_volume": 500},
        ]))

    def test_monthly_series_is_carried_out_of_the_response(self):
        series = monthly_series({"coffee maker": item(
            "coffee maker", monthly_searches=self.months([
                (2025, 9, 246_000), (2026, 9, 201_000)]))})
        self.assertEqual(len(series["coffee maker"]), 2)
        self.assertEqual(series["coffee maker"][0]["search_volume"], 246_000)

    def test_a_term_with_no_monthly_array_yields_an_empty_series(self):
        self.assertEqual(monthly_series({"x": item("x")})["x"], [])


class DateRangeTest(unittest.TestCase):
    def test_date_from_is_passed_through_when_given(self):
        rec = Recorder([response([item("a")])])
        rec.fetch(["a"], date_from="2024-09-01")
        self.assertEqual(rec.payloads[0][0]["date_from"], "2024-09-01")

    def test_date_from_is_omitted_when_not_given(self):
        """A 12-month default window has no same-month pair; asking is explicit."""
        rec = Recorder([response([item("a")])])
        rec.fetch(["a"])
        self.assertNotIn("date_from", rec.payloads[0][0])


class DifficultyShapeTest(unittest.TestCase):
    """Labs nests keywords under result[].items; reading result[] gives nothing."""

    def labs(self, items):
        return {"status_code": 20000, "cost": 0.012, "tasks": [
            {"status_code": 20000, "result": [{"items": items}]}]}

    def test_reads_the_nested_items_array(self):
        seen = []
        got = fetch_keyword_difficulty(
            ["password generator", "unit converter"], login="x", password="y",
            poster=lambda p: (seen.append(p), self.labs([
                {"keyword": "password generator", "keyword_difficulty": 55},
                {"keyword": "unit converter", "keyword_difficulty": 24}]))[1])
        self.assertEqual(got["difficulty"]["password generator"], 55)
        self.assertEqual(got["difficulty"]["unit converter"], 24)

    def test_a_missing_difficulty_stays_null_never_zero(self):
        """0 would sail through a max_kd check as the easiest word there is."""
        got = fetch_keyword_difficulty(
            ["obscure"], login="x", password="y",
            poster=lambda p: self.labs([{"keyword": "obscure", "keyword_difficulty": None}]))
        self.assertIsNone(got["difficulty"]["obscure"])

    def test_a_returned_zero_is_treated_as_missing_not_as_the_easiest_word(self):
        """The endpoint cannot distinguish a real 0 from no data, and 0 passes
        max_kd<=29 as the easiest keyword that could exist."""
        got = fetch_keyword_difficulty(
            ["perler beads", "perler bead pattern maker"], login="x", password="y",
            poster=lambda p: self.labs([
                {"keyword": "perler beads", "keyword_difficulty": 0},
                {"keyword": "perler bead pattern maker", "keyword_difficulty": 31}]))
        self.assertIsNone(got["difficulty"]["perler beads"])
        self.assertEqual(got["difficulty"]["perler bead pattern maker"], 31)
        # Reinterpreted, not discarded.
        self.assertEqual(got["zeros_treated_as_missing"], ["perler beads"])
