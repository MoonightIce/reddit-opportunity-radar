"""Trends requests routed through another client, such as the user's browser."""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.reddit_radar.trend_api import (  # noqa: E402
    TrendApiError,
    TrendRateLimited,
    browser_getter,
    fetch_rising_queries,
)

EXPLORE = ")]}',\n" + json.dumps({"widgets": [
    {"id": "RELATED_QUERIES", "request": {"x": 1}, "token": "t"}]})
RELATED = ")]}',\n" + json.dumps({"default": {"rankedList": [
    {"rankedKeyword": []},
    {"rankedKeyword": [{"query": "hotel lobby ai video generator", "value": 3050,
                        "formattedValue": "+3,050%"}]}]}})


class BrowserGetterTest(unittest.TestCase):
    def test_a_429_is_retried_then_the_body_returned(self):
        answers = iter([{"status": 429, "text": ""}, {"status": 200, "text": "ok"}])
        get = browser_getter(lambda js, await_promise: next(answers), sleeper=lambda s: None)
        self.assertEqual(get("https://trends.google.com/trends/api/explore"), "ok")

    def test_a_persistent_429_is_rate_limited(self):
        get = browser_getter(lambda js, await_promise: {"status": 429, "text": ""},
                             attempts=2, sleeper=lambda s: None)
        with self.assertRaises(TrendRateLimited):
            get("https://trends.google.com/trends/api/explore")

    def test_another_error_status_is_an_error_not_an_empty_answer(self):
        get = browser_getter(lambda js, await_promise: {"status": 500, "text": "boom"})
        with self.assertRaises(TrendApiError):
            get("https://trends.google.com/trends/api/explore")

    def test_the_request_is_a_credentialed_fetch_of_that_url(self):
        seen = []
        get = browser_getter(lambda js, await_promise: (seen.append((js, await_promise)),
                                                        {"status": 200, "text": "x"})[1])
        get("https://trends.google.com/trends/api/explore?req=1")
        self.assertIn('"https://trends.google.com/trends/api/explore?req=1"', seen[0][0])
        self.assertIn("credentials: 'include'", seen[0][0])
        self.assertTrue(seen[0][1])


class InjectedGetterTest(unittest.TestCase):
    def test_rising_queries_use_the_injected_getter(self):
        def get(url):
            if "/api/explore" in url:
                return EXPLORE
            if "/api/widgetdata/relatedsearches" in url:
                return RELATED
            return "<html></html>"
        rows = fetch_rising_queries("ai video", getter=get)
        self.assertEqual(rows[0]["query"], "hotel lobby ai video generator")
        self.assertEqual(rows[0]["growth_pct"], 3050)


if __name__ == "__main__":
    unittest.main()
