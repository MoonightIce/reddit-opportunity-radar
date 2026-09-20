"""Convert a Google Keyword Planner export into the CSV S2 already accepts."""

from __future__ import annotations

import csv
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.reddit_radar.keyword_import import import_semrush_exports  # noqa: E402
from src.reddit_radar.keyword_plan import build_keyword_plan, write_keyword_plan  # noqa: E402
from src.reddit_radar.keyword_planner import (  # noqa: E402
    KeywordPlannerError,
    convert_planner_export,
)

# A real export opens with a title line, is tab-separated despite the .csv
# name, and carries the ad-auction competition column that must not become KD.
PREAMBLE = "Keyword Stats 2026-09-20 at 10:23:45"
HEADER = [
    "Keyword", "Currency", "Avg. monthly searches", "Competition",
    "Competition (indexed value)", "Top of page bid (low range)",
    "Top of page bid (high range)",
]
ROWS = [
    ["audiobook speed calculator", "USD", "1600", "Low", "12", "13.90", "19.40"],
    ["mortgage calculator", "USD", "6,600", "High", "94", "1.71", "4.20"],
    ["paycheck calculator", "USD", "5400", "Medium", "55", "2.64", "6.10"],
]


def write_export(path: Path, rows=None, *, encoding="utf-16", delimiter="\t",
                 header=None, preamble=PREAMBLE) -> Path:
    lines = []
    if preamble:
        lines.append(preamble)
    lines.append(delimiter.join(header or HEADER))
    for row in rows if rows is not None else ROWS:
        lines.append(delimiter.join(row))
    path.write_bytes(("\n".join(lines) + "\n").encode(encoding))
    return path


class FormatTest(unittest.TestCase):
    """The format gotchas that make a Keyword Planner export awkward."""

    def convert(self, tmp: Path, **kwargs):
        export = write_export(tmp / "kp.csv", kwargs.pop("rows", None),
                              encoding=kwargs.pop("encoding", "utf-16"),
                              delimiter=kwargs.pop("delimiter", "\t"),
                              header=kwargs.pop("header", None),
                              preamble=kwargs.pop("preamble", PREAMBLE))
        report = convert_planner_export(export, tmp / "out", seed_id="calc", **kwargs)
        with (tmp / "out" / "calc.csv").open(encoding="utf-8") as handle:
            return report, list(csv.DictReader(handle))

    def test_reads_utf16_tab_separated_export_with_a_preamble(self):
        with tempfile.TemporaryDirectory() as raw:
            report, rows = self.convert(Path(raw))
        self.assertEqual(report["counts"]["rows_written"], 3)
        self.assertEqual(report["source"]["header_line"], 2)
        self.assertEqual(rows[0]["Keyword"], "audiobook speed calculator")

    def test_reads_utf8_comma_separated_export_without_a_preamble(self):
        with tempfile.TemporaryDirectory() as raw:
            report, rows = self.convert(
                Path(raw), encoding="utf-8", delimiter=",", preamble=None)
        self.assertEqual(report["counts"]["rows_written"], 3)
        self.assertEqual(rows[1]["Keyword"], "mortgage calculator")

    def test_strips_thousands_separators_from_volume(self):
        with tempfile.TemporaryDirectory() as raw:
            _, rows = self.convert(Path(raw))
        self.assertEqual(rows[1]["Volume"], "6600")

    def test_rejects_an_export_with_no_recognisable_header(self):
        with tempfile.TemporaryDirectory() as raw:
            export = write_export(Path(raw) / "kp.csv", header=["a", "b", "c"])
            with self.assertRaises(KeywordPlannerError) as caught:
                convert_planner_export(export, Path(raw) / "out", seed_id="calc")
        self.assertIn("no Keyword Planner header", str(caught.exception))


class HonestyTest(unittest.TestCase):
    """The three refusals. Each one is a number the export does not contain."""

    def test_competition_index_is_never_mapped_to_kd(self):
        """A 0-100 ad-auction column that looks exactly like KD, and is not."""
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            export = write_export(tmp / "kp.csv")
            report = convert_planner_export(export, tmp / "out", seed_id="calc")
            with (tmp / "out" / "calc.csv").open(encoding="utf-8") as handle:
                rows = list(csv.DictReader(handle))

        self.assertEqual(report["counts"]["kd_missing"], 3)
        self.assertEqual(report["counts"]["kd_supplied"], 0)
        for row in rows:
            self.assertEqual(row["Keyword Difficulty"], "")
        # The observation is kept, just not under KD's name.
        self.assertEqual([row["Competition"] for row in rows], ["Low", "High", "Medium"])
        self.assertIn("deliberately NOT mapped", report["measurement_notes"]["kd"])

    def test_a_volume_range_becomes_a_gap_and_keeps_the_range(self):
        """1,300 and 9,400 both read `1K - 10K`; a midpoint would invent precision."""
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            rows_in = [
                ["ev charger install cost", "USD", "1K - 10K", "High", "88", "4.10", "9.00"],
                ["nacs adapter", "USD", "10K – 100K", "Medium", "40", "0.90", "2.10"],
            ]
            report, rows = FormatTest.convert(self, tmp, rows=rows_in)

        self.assertEqual(report["counts"]["volume_ranged"], 2)
        self.assertEqual(report["counts"]["volume_exact"], 0)
        for row in rows:
            self.assertEqual(row["Volume"], "")
        self.assertEqual(
            [entry["range"] for entry in report["ranged_volumes"]],
            ["1000-10000", "10000-100000"],
        )
        # En dash and hyphen are both Keyword Planner spellings.
        self.assertEqual(rows[1]["Volume Range"], "10000-100000")

    def test_cpc_is_labelled_as_a_bid_not_an_observed_cost(self):
        with tempfile.TemporaryDirectory() as raw:
            report, rows = self.convert_via(Path(raw))
        self.assertEqual(rows[0]["CPC"], "13.90")
        self.assertIn("advertiser bid", report["measurement_notes"]["cpc"])

    def convert_via(self, tmp, **kwargs):
        return FormatTest.convert(self, tmp, **kwargs)

    def test_high_bid_can_be_selected_instead(self):
        with tempfile.TemporaryDirectory() as raw:
            _, rows = self.convert_via(Path(raw), bid="high")
        self.assertEqual(rows[0]["CPC"], "19.40")


class KdSidecarTest(unittest.TestCase):
    """KD arrives from somewhere else, as its own observation."""

    def test_sidecar_fills_kd_and_shrinks_the_worklist(self):
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            export = write_export(tmp / "kp.csv")
            kd = tmp / "kd.csv"
            kd.write_text("keyword,kd\naudiobook speed calculator,7\n", encoding="utf-8")
            report = convert_planner_export(
                export, tmp / "out", seed_id="calc", kd_path=kd)
            with (tmp / "out" / "calc.csv").open(encoding="utf-8") as handle:
                rows = list(csv.DictReader(handle))

        self.assertEqual(rows[0]["Keyword Difficulty"], "7")
        self.assertEqual(report["counts"]["kd_supplied"], 1)
        self.assertEqual(report["counts"]["kd_missing"], 2)
        self.assertNotIn(
            "audiobook speed calculator",
            [item["keyword"] for item in report["kd_worklist"]],
        )

    def test_worklist_orders_by_volume_times_cpc(self):
        """KD is now the scarce lookup, so spend it on commercial value first."""
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            export = write_export(tmp / "kp.csv")
            report = convert_planner_export(export, tmp / "out", seed_id="calc")

        worklist = report["kd_worklist"]
        self.assertEqual([item["lookup_order"] for item in worklist], [1, 2, 3])
        self.assertEqual(worklist[0]["keyword"], "audiobook speed calculator")
        self.assertEqual(worklist[0]["commercial_value"], 1600 * 13.90)
        values = [item["commercial_value"] for item in worklist]
        self.assertEqual(values, sorted(values, reverse=True))

    def test_rejects_an_out_of_range_kd(self):
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            export = write_export(tmp / "kp.csv")
            kd = tmp / "kd.csv"
            kd.write_text("keyword,kd\nmortgage calculator,140\n", encoding="utf-8")
            with self.assertRaises(KeywordPlannerError) as caught:
                convert_planner_export(export, tmp / "out", seed_id="calc", kd_path=kd)
        self.assertIn("0..100", str(caught.exception))


class SeamTest(unittest.TestCase):
    """The converted file has to survive S2 unchanged. That is the whole point."""

    RULES = {
        "max_kd": 29, "min_cpc": 0.1, "cpc_currency": "USD", "min_search_volume": 600,
        "excluded_intents": ["navigational"], "exclude_patterns": ["near me"],
        "rank_by": "kdroi", "shortlist_size": 20,
        "rules_source": "docs/keyword-selection-standard.md",
        "rules_rationale": "test",
    }

    def _plan(self, tmp: Path):
        plan = build_keyword_plan(
            batch_id="kp-01", seeds=[{"seed_term": "Calculator"}], rules=self.RULES)
        plan_dir = tmp / "plan"
        write_keyword_plan(plan, plan_dir)
        return plan_dir, plan["seed_specs"][0]["seed_id"]

    def test_import_consumes_the_converted_csv_with_kd_supplied(self):
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            plan_dir, seed_id = self._plan(tmp)
            export = write_export(tmp / "kp.csv")
            kd = tmp / "kd.csv"
            kd.write_text(
                "keyword,kd\n"
                "audiobook speed calculator,7\n"
                "mortgage calculator,14\n"
                "paycheck calculator,18\n",
                encoding="utf-8",
            )
            convert_planner_export(
                export, tmp / "converted", seed_id=seed_id,
                kd_path=kd, intent="Commercial")
            manifest = import_semrush_exports(
                plan_dir, [tmp / "converted" / f"{seed_id}.csv"], tmp / "rank")

        self.assertEqual(manifest["counts"]["rows_read"], 3)
        self.assertEqual(manifest["counts"]["survivors"], 3)

    def test_without_kd_every_row_is_rejected_as_a_stated_gap(self):
        """Not a crash and not a silent pass — S2 says why, one reason per row."""
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            plan_dir, seed_id = self._plan(tmp)
            export = write_export(tmp / "kp.csv")
            convert_planner_export(
                export, tmp / "converted", seed_id=seed_id, intent="Commercial")
            manifest = import_semrush_exports(
                plan_dir, [tmp / "converted" / f"{seed_id}.csv"], tmp / "rank")
            # Read inside the tempdir's lifetime, not after it is torn down.
            rejected = json.loads(
                (tmp / "rank" / "rejected-keywords.json").read_text())

        self.assertEqual(manifest["counts"]["rows_read"], 3)
        self.assertEqual(manifest["counts"]["survivors"], 0)
        self.assertEqual(rejected["rejected_by_reason"]["kd_unavailable"], 3)
        self.assertEqual(len(rejected["keywords"]), 3)
        for row in rejected["keywords"]:
            self.assertIn("kd_unavailable", row["reasons"])
            # Volume and CPC still arrived, for free and in bulk.
            self.assertIsNotNone(row["volume"])
            self.assertIsNotNone(row["cpc"])


if __name__ == "__main__":
    unittest.main()
