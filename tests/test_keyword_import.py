"""S2: apply the frozen rules to a Semrush export and rank by kdroi."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.reddit_radar.keyword_import import (  # noqa: E402
    KeywordImportError,
    import_semrush_exports,
)
from src.reddit_radar.keyword_plan import build_keyword_plan, write_keyword_plan  # noqa: E402

RULES = {
    "max_kd": 29, "min_cpc": 0.1, "cpc_currency": "USD", "min_search_volume": 600,
    "excluded_intents": ["navigational"], "exclude_patterns": ["near me"],
    "rank_by": "kdroi", "shortlist_size": 20,
    "rules_source": "docs/keyword-selection-standard.md", "rules_rationale": "新域名",
}

HEADER = "Keyword,Intent,Volume,Keyword Difficulty,CPC\n"
# The three survivors reproduce rows from the source article's own top-ten table.
GOOD = (
    "audiobook speed calculator,Commercial,1600,7,13.90\n"
    "mortgage calculator,Commercial,6600,14,1.71\n"
    "paycheck calculator,Commercial,5400,18,2.64\n"
)


class _Fixture:
    def __init__(self, tmp: Path, rules=None, seeds=None):
        self.tmp = tmp
        plan = build_keyword_plan(
            batch_id="t-01", seeds=seeds or [{"seed_term": "Calculator"}],
            rules={**RULES, **(rules or {})},
        )
        self.plan_dir = tmp / "plan"
        write_keyword_plan(plan, self.plan_dir)
        self.plan = plan
        self.seed_id = plan["seed_specs"][0]["seed_id"]
        self.exports = tmp / "exports"
        self.exports.mkdir()

    def write(self, body: str, seed_id: str | None = None, header: str = HEADER) -> Path:
        path = self.exports / f"{seed_id or self.seed_id}.csv"
        path.write_text(header + body, encoding="utf-8")
        return path

    def run(self, *paths: Path, out: str = "rank"):
        return import_semrush_exports(self.plan_dir, list(paths), self.tmp / out)


class RankingTest(unittest.TestCase):
    def test_reproduces_the_published_kdroi_values(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fx = _Fixture(Path(tmp))
            fx.run(fx.write(GOOD))
            ranked = json.loads((Path(tmp) / "rank" / "ranked-keywords.json").read_text("utf-8"))
            rows = {r["keyword"]: round(r["kdroi"], 2) for r in ranked["ranked_keywords"]}
            self.assertEqual(rows["audiobook speed calculator"], 3177.14)
            self.assertEqual(rows["mortgage calculator"], 806.14)
            self.assertEqual(rows["paycheck calculator"], 792.00)
            self.assertEqual(
                [r["rank"] for r in ranked["ranked_keywords"]], [1, 2, 3]
            )

    def test_shortlist_honours_the_frozen_size(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fx = _Fixture(Path(tmp), rules={"shortlist_size": 2})
            fx.run(fx.write(GOOD))
            short = json.loads((Path(tmp) / "rank" / "shortlist.json").read_text("utf-8"))
            self.assertEqual(len(short["keywords"]), 2)
            self.assertEqual(short["keywords"][0]["keyword"], "audiobook speed calculator")


class FilterTest(unittest.TestCase):
    def _reasons(self, body: str, rules=None) -> dict:
        with tempfile.TemporaryDirectory() as tmp:
            fx = _Fixture(Path(tmp), rules=rules)
            manifest = fx.run(fx.write(body))
            return manifest["rejected_by_reason"]

    def test_each_threshold_rejects_with_its_own_reason(self) -> None:
        self.assertEqual(self._reasons("small,Commercial,300,10,1.20\n"),
                         {"below_min_search_volume": 1})
        self.assertEqual(self._reasons("hard,Commercial,5000,62,3.00\n"),
                         {"above_max_kd": 1})
        self.assertEqual(self._reasons("cheap,Commercial,5000,20,0.05\n"),
                         {"below_min_cpc": 1})
        self.assertEqual(self._reasons("portal,Navigational,4000,5,2.00\n"),
                         {"excluded_intent": 1})
        self.assertEqual(self._reasons("tip near me,Commercial,900,12,0.80\n"),
                         {"matched_exclude_pattern": 1})

    def test_missing_kd_is_a_gap_and_fails_rather_than_passing_as_zero(self) -> None:
        # A blank KD cell must not slip through the way 0 would.
        self.assertEqual(self._reasons("no kd,Commercial,2000,,1.50\n"), {"kd_unavailable": 1})
        self.assertEqual(self._reasons("na kd,Commercial,2000,n/a,1.50\n"), {"kd_unavailable": 1})

    def test_zero_kd_still_passes_and_is_not_confused_with_a_gap(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fx = _Fixture(Path(tmp))
            manifest = fx.run(fx.write("zero kd,Commercial,2000,0,1.50\n"))
            self.assertEqual(manifest["rejected_by_reason"], {})
            self.assertEqual(manifest["counts"]["survivors"], 1)
            # kdroi is undefined at KD 0, matching the source table's "~".
            self.assertEqual(manifest["counts"]["uncomputable_kdroi"], 1)

    def test_multi_intent_row_survives_when_one_intent_is_kept(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fx = _Fixture(Path(tmp))
            manifest = fx.run(fx.write('both,"Navigational,Commercial",2000,10,1.50\n'))
            self.assertEqual(manifest["counts"]["survivors"], 1)

    def test_duplicate_keywords_are_dropped_once(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fx = _Fixture(Path(tmp))
            manifest = fx.run(fx.write(
                "mortgage calculator,Commercial,6600,14,1.71\n"
                "Mortgage Calculator,Commercial,6600,14,1.71\n"
            ))
            self.assertEqual(manifest["counts"]["duplicates_dropped"], 1)
            self.assertEqual(manifest["counts"]["survivors"], 1)


class BindingTest(unittest.TestCase):
    def test_export_must_be_named_after_a_planned_seed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fx = _Fixture(Path(tmp))
            with self.assertRaises(KeywordImportError) as ctx:
                fx.run(fx.write(GOOD, seed_id="seed_not_in_plan"))
            self.assertIn("does not match any seed", str(ctx.exception))

    def test_binds_plan_rules_and_prior_manifest_digests(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fx = _Fixture(Path(tmp))
            manifest = fx.run(fx.write(GOOD))
            prior = json.loads((fx.plan_dir / "manifest.json").read_text("utf-8"))
            self.assertEqual(manifest["plan_digest"], fx.plan["plan_digest"])
            self.assertEqual(manifest["rules_digest"], fx.plan["rules_digest"])
            self.assertEqual(manifest["prior_stage_manifest_digest"], prior["manifest_digest"])
            self.assertEqual(manifest["waiting_for"], "serp_verification")

    def test_records_each_export_file_digest(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fx = _Fixture(Path(tmp))
            fx.run(fx.write(GOOD))
            ranked = json.loads((Path(tmp) / "rank" / "ranked-keywords.json").read_text("utf-8"))
            source = ranked["sources"][0]
            self.assertTrue(source["sha256"].startswith("sha256:"))
            self.assertEqual(source["rows"], 3)
            self.assertTrue(source["intent_column_present"])

    def test_refuses_a_run_dir_that_is_not_a_waiting_plan(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fx = _Fixture(Path(tmp))
            export = fx.write(GOOD)
            fx.run(export)                       # first import consumes the stage
            with self.assertRaises(KeywordImportError):
                import_semrush_exports(Path(tmp) / "rank", [export], Path(tmp) / "again")

    def test_missing_required_column_is_refused(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fx = _Fixture(Path(tmp))
            path = fx.write("x,Commercial,600\n", header="Keyword,Intent,Volume\n")
            with self.assertRaises(KeywordImportError) as ctx:
                fx.run(path)
            self.assertIn("missing required column", str(ctx.exception))

    def test_refuses_to_overwrite_an_existing_output(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fx = _Fixture(Path(tmp))
            export = fx.write(GOOD)
            fx.run(export)
            with self.assertRaises(KeywordImportError):
                fx.run(export)


class CliTest(unittest.TestCase):
    def test_cli_imports_a_directory_of_exports(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fx = _Fixture(Path(tmp))
            fx.write(GOOD)
            done = subprocess.run(
                [sys.executable, "-B", "-m", "src.reddit_radar.cli", "keyword", "import",
                 "--run-dir", str(fx.plan_dir), "--export", str(fx.exports),
                 "--output-dir", str(Path(tmp) / "rank")],
                cwd=ROOT, capture_output=True, text=True,
            )
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertIn("3 survived", done.stdout)


if __name__ == "__main__":
    unittest.main()
