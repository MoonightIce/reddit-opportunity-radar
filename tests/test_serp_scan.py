"""Read a real SERP through the user's Chrome, annotated with traffic and domain age."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.reddit_radar.serp_scan import (  # noqa: E402
    SerpScanError,
    parse_annotation,
    scan,
    suppression,
)

# Exactly the shape the extension writes next to a result.
LABEL = ("AITDKMonthly Visits: 3.51MAvg. Visit Duration: 00:00:45"
         "Domain Created: 2008-01-04")


def row(host, title, annotation=LABEL):
    return {"title": title, "url": f"https://{host}/x", "host": host,
            "annotation": annotation}


class AnnotationTest(unittest.TestCase):
    def test_reads_visits_duration_and_creation_date(self):
        got = parse_annotation(LABEL)
        self.assertEqual(got["monthly_visits"], 3_510_000)
        self.assertEqual(got["avg_visit_duration"], "00:00:45")
        self.assertEqual(got["domain_created"], "2008-01-04")

    def test_scales_k_m_and_b(self):
        for text, expected in [("Monthly Visits: 55.36K", 55_360),
                               ("Monthly Visits: 146.06M", 146_060_000),
                               ("Monthly Visits: 1.2B", 1_200_000_000)]:
            self.assertEqual(parse_annotation(text)["monthly_visits"], expected)

    def test_an_unannotated_result_is_null_not_zero(self):
        """A result the extension skipped is unmeasured, not a site with no traffic."""
        got = parse_annotation(None)
        self.assertIsNone(got["monthly_visits"])
        self.assertNotEqual(got["monthly_visits"], 0)

    def test_a_partial_label_fills_only_what_it_carries(self):
        got = parse_annotation("AITDKMonthly Visits: 900K")
        self.assertEqual(got["monthly_visits"], 900_000)
        self.assertIsNone(got["domain_created"])


class ScanTest(unittest.TestCase):
    def test_positions_and_parsed_fields_come_back(self):
        got = scan("unit converter", evaluator=lambda url: [
            row("unitconverters.net", "Unit Converter"),
            row("digitaldutch.com", "Convert Length",
                "AITDKMonthly Visits: 55.36KAvg. Visit Duration: 00:00:12"
                "Domain Created: 1999-11-08")])
        self.assertEqual(got["results"][0]["position"], 1)
        self.assertEqual(got["results"][0]["monthly_visits"], 3_510_000)
        self.assertEqual(got["results"][1]["domain_created"], "1999-11-08")
        self.assertEqual(got["counts"], {"results": 2, "annotated": 2, "unannotated": 0})

    def test_the_query_is_sent_with_geo_and_language(self):
        seen = []
        scan("wire size calculator", geo="us",
             evaluator=lambda url: (seen.append(url), [row("a.com", "A")])[1])
        self.assertIn("q=wire+size+calculator", seen[0])
        self.assertIn("gl=us", seen[0])

    def test_an_unreadable_serp_raises_rather_than_reporting_no_competitors(self):
        """The exact failure this module exists to stop: empty read misread as empty SERP."""
        with self.assertRaises(SerpScanError) as caught:
            scan("anything", evaluator=lambda url: [])
        self.assertIn("Not recorded as an empty SERP", str(caught.exception))

    def test_unannotated_rows_are_counted_separately(self):
        got = scan("x", evaluator=lambda url: [
            row("a.com", "A"), row("b.com", "B", annotation=None)])
        self.assertEqual(got["counts"]["annotated"], 1)
        self.assertEqual(got["counts"]["unannotated"], 1)

    def test_provenance_records_that_this_is_not_the_sandbox(self):
        got = scan("x", evaluator=lambda url: [row("a.com", "A")])
        self.assertIn("user Chrome", got["provenance"]["read_through"])
        self.assertIn("Hong Kong", got["provenance"]["note"])


class SuppressionTest(unittest.TestCase):
    """Summarise page one in the terms KD cannot express."""

    def test_counts_old_domains_and_reports_the_oldest(self):
        got = suppression(scan("unit converter", evaluator=lambda url: [
            row("unitconverters.net", "A"),
            row("digitaldutch.com", "B",
                "AITDKMonthly Visits: 55.36KDomain Created: 1999-11-08"),
            row("new.io", "C", "AITDKMonthly Visits: 2KDomain Created: 2024-06-01")]))
        self.assertEqual(got["registered_before_2015"], 2)
        self.assertEqual(got["oldest_domain"], "1999-11-08")
        self.assertEqual(got["max_monthly_visits"], 3_510_000)

    def test_a_page_with_no_traffic_data_reports_none_not_zero(self):
        got = suppression(scan("x", evaluator=lambda url: [
            row("a.com", "A", annotation=None)]))
        self.assertIsNone(got["median_monthly_visits"])
        self.assertEqual(got["with_traffic_data"], 0)


if __name__ == "__main__":
    unittest.main()
