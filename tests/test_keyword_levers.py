"""The two levers: propose what to re-check, never what the answer will be."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.reddit_radar.keyword_family import SCHEMA_VERSION as FAMILY_SCHEMA  # noqa: E402
from src.reddit_radar.keyword_import import SCHEMA_VERSION as RANKING_SCHEMA  # noqa: E402
from src.reddit_radar.keyword_levers import (  # noqa: E402
    DOCUMENTED_MARKETS,
    KeywordLeverError,
    propose_levers,
    write_levers,
)


def _rejected(tmp: Path, rows) -> Path:
    d = tmp / "rank"
    d.mkdir(parents=True, exist_ok=True)
    (d / "rejected-keywords.json").write_text(json.dumps({
        "schema_version": RANKING_SCHEMA, "batch_id": "l-01",
        "plan_digest": "sha256:" + "1" * 64, "rules_digest": "sha256:" + "2" * 64,
        "ranking_digest": "sha256:" + "3" * 64,
        "rejected_by_reason": {}, "keywords": rows,
    }, ensure_ascii=False), encoding="utf-8")
    return d


def _row(keyword, reasons, volume=100.0, kd=60.0, cpc=1.0):
    return {"keyword": keyword, "reasons": reasons, "volume": volume,
            "keyword_difficulty": kd, "cpc": cpc}


def _family(tmp: Path, mapping) -> Path:
    d = tmp / "fam"
    d.mkdir(parents=True, exist_ok=True)
    (d / "keyword-families.json").write_text(json.dumps({
        "schema_version": FAMILY_SCHEMA, "family_digest": "sha256:" + "4" * 64,
        "keywords": [{"keyword": k, "children": v} for k, v in mapping.items()],
    }, ensure_ascii=False), encoding="utf-8")
    return d


def _levers_of(proposal):
    return {lv["lever"] for lv in proposal["levers"]}


class ApplicabilityTest(unittest.TestCase):
    def test_kd_rejection_offers_both_levers(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out = propose_levers(
                _rejected(Path(tmp), [_row("a b", ["above_max_kd"])]),
                family_dir=_family(Path(tmp), {"a b": ["a b c"]}))
            self.assertEqual(_levers_of(out["proposals"][0]),
                             {"alternate_market", "add_qualifier"})

    def test_cpc_rejection_offers_neither(self) -> None:
        """No source claims a market or a qualifier fixes a cheap keyword."""
        with tempfile.TemporaryDirectory() as tmp:
            out = propose_levers(_rejected(Path(tmp), [_row("a b", ["below_min_cpc"])]))
            self.assertEqual(out["proposals"][0]["levers"], [])
            self.assertEqual(out["counts"]["without_lever"], 1)

    def test_volume_rejection_offers_market_only(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out = propose_levers(
                _rejected(Path(tmp), [_row("a b", ["below_min_search_volume"])]),
                family_dir=_family(Path(tmp), {"a b": ["a b c"]}))
            self.assertEqual(_levers_of(out["proposals"][0]), {"alternate_market"})

    def test_unmeasured_keyword_gets_no_lever(self) -> None:
        """The two invoice keywords Semrush had nothing for: nothing to lever."""
        with tempfile.TemporaryDirectory() as tmp:
            out = propose_levers(_rejected(Path(tmp), [
                _row("a b", ["kd_unavailable", "volume_unavailable", "cpc_unavailable"],
                     volume=None, kd=None, cpc=None)]))
            self.assertEqual(out["proposals"][0]["levers"], [])


class QualifierTest(unittest.TestCase):
    def test_only_observed_children_are_proposed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out = propose_levers(
                _rejected(Path(tmp), [_row("a b", ["above_max_kd"])]),
                family_dir=_family(Path(tmp), {"a b": ["a b c", "a b d"]}))
            qual = next(lv for lv in out["proposals"][0]["levers"]
                        if lv["lever"] == "add_qualifier")
            self.assertEqual(qual["qualified_forms_to_check"], ["a b c", "a b d"])

    def test_no_children_means_no_qualifier_lever(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out = propose_levers(
                _rejected(Path(tmp), [_row("a b", ["above_max_kd"])]),
                family_dir=_family(Path(tmp), {"a b": []}))
            self.assertEqual(_levers_of(out["proposals"][0]), {"alternate_market"})

    def test_without_a_family_no_qualifier_is_invented(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out = propose_levers(_rejected(Path(tmp), [_row("a b", ["above_max_kd"])]))
            self.assertEqual(_levers_of(out["proposals"][0]), {"alternate_market"})


class MarketTest(unittest.TestCase):
    def test_current_market_is_excluded(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out = propose_levers(_rejected(Path(tmp), [_row("a b", ["above_max_kd"])]),
                                 current_market="FR")
            markets = out["proposals"][0]["levers"][0]["markets_to_check"]
            self.assertNotIn("FR", markets)
            self.assertEqual(set(markets), set(DOCUMENTED_MARKETS) - {"FR"})

    def test_market_lever_warns_volume_moves_too(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out = propose_levers(_rejected(Path(tmp), [_row("a b", ["above_max_kd"])]))
            lever = out["proposals"][0]["levers"][0]
            self.assertIn("量与难度", lever["caveat"])


class NoPredictionTest(unittest.TestCase):
    def test_nothing_is_estimated_or_predicted(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out = propose_levers(
                _rejected(Path(tmp), [_row("a b", ["above_max_kd"])]),
                family_dir=_family(Path(tmp), {"a b": ["a b c"]}))
            blob = json.dumps(out, ensure_ascii=False)
            for invented in ("estimated_kd", "expected_volume", "projected", "likely_kd"):
                self.assertNotIn(invented, blob)
            self.assertIn("不估算、不外推", " ".join(out["notes"]))

    def test_observed_metrics_are_carried_unchanged(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out = propose_levers(_rejected(Path(tmp),
                                           [_row("a b", ["above_max_kd"], volume=880.0, kd=60.0)]))
            self.assertEqual(out["proposals"][0]["observed"],
                             {"volume": 880.0, "keyword_difficulty": 60.0, "cpc": 1.0})

    def test_retries_are_pushed_to_a_new_batch(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out = propose_levers(_rejected(Path(tmp), [_row("a b", ["above_max_kd"])]))
            manifest = write_levers(out, Path(tmp) / "lev")
            self.assertEqual(manifest["waiting_for"], "lever_retry_batch")
            self.assertIn("不得回填", " ".join(out["notes"]))


class PublishTest(unittest.TestCase):
    def test_missing_rejected_artifact_is_refused(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(KeywordLeverError):
                propose_levers(Path(tmp) / "nowhere")

    def test_tampering_and_overwrite_are_refused(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out = dict(propose_levers(_rejected(Path(tmp), [_row("a b", ["above_max_kd"])])))
            write_levers(out, Path(tmp) / "lev")
            with self.assertRaises(KeywordLeverError):
                write_levers(out, Path(tmp) / "lev")
            out["counts"] = {**out["counts"], "rejected": 99}
            with self.assertRaises(KeywordLeverError):
                write_levers(out, Path(tmp) / "other")


class CliTest(unittest.TestCase):
    def test_cli_reports_lever_coverage(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            rank = _rejected(Path(tmp), [_row("a b", ["above_max_kd"]),
                                         _row("c d", ["below_min_cpc"])])
            done = subprocess.run(
                [sys.executable, "-B", "-m", "src.reddit_radar.cli", "keyword", "levers",
                 "--ranking", str(rank), "--output-dir", str(Path(tmp) / "lev")],
                cwd=ROOT, capture_output=True, text=True)
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertIn("2 rejected", done.stdout)
            self.assertIn("1 with a lever", done.stdout)


if __name__ == "__main__":
    unittest.main()
