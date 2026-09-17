"""S0b: a free screen that saves lookups — and must never cost a good keyword."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.reddit_radar.keyword_source import SCHEMA_VERSION as CANDIDATES_SCHEMA  # noqa: E402
from src.reddit_radar.trend_screen import (  # noqa: E402
    RECEIPT_SCHEMA_VERSION,
    TrendScreenError,
    screen_candidates,
    write_screen,
)

AGENT = {"actor_type": "agent", "actor_id": "claude-code"}


def _candidates(words, batch="t-01"):
    return {"schema_version": CANDIDATES_SCHEMA, "batch_id": batch,
            "candidates_digest": "sha256:" + "0" * 64,
            "candidates": [{"keyword": w} for w in words]}


def _receipt(tmp: Path, items, batch="t-01", **over) -> Path:
    payload = {"schema_version": RECEIPT_SCHEMA_VERSION, "batch_id": batch,
               "provider": "google-trends", "geo": "US", "window": "today 12-m",
               "author": AGENT,
               "controls": over.pop("controls", [_item("coffee maker", "stable", "对照：全年平稳")]),
               "items": items}
    payload.update(over)
    path = tmp / "trend.json"
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return path


def _item(keyword, verdict, evidence="读到的曲线"):
    return {"keyword": keyword, "verdict": verdict, "evidence": evidence}


class DirectionOfCautionTest(unittest.TestCase):
    """The screen defaults to keeping; only S3 defaults to denying."""

    def test_unreadable_curve_keeps_the_keyword(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out = screen_candidates(_candidates(["a b"]),
                                    _receipt(Path(tmp), [_item("a b", "insufficient_data")]))
            self.assertEqual(out["counts"]["dropped"], 0)
            self.assertEqual(out["kept_keywords"], ["a b"])

    def test_unobserved_candidates_survive_untouched(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out = screen_candidates(_candidates(["a b", "c d", "e f"]),
                                    _receipt(Path(tmp), [_item("a b", "stable")]))
            self.assertEqual(out["counts"]["unobserved_kept"], 2)
            self.assertEqual(sorted(out["kept_keywords"]), ["a b", "c d", "e f"])

    def test_only_observed_decline_drops(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out = screen_candidates(
                _candidates(["fall", "spike", "flat", "blank"]),
                _receipt(Path(tmp), [_item("fall", "declining"), _item("spike", "seasonal"),
                                     _item("flat", "stable")]))
            self.assertEqual(out["counts"]["dropped"], 2)
            self.assertEqual(out["dropped_by_verdict"], {"declining": 1, "seasonal": 1})
            self.assertEqual(sorted(out["kept_keywords"]), ["blank", "flat"])


class EvidenceTest(unittest.TestCase):
    def test_dropping_requires_evidence(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(TrendScreenError):
                screen_candidates(_candidates(["a b"]),
                                  _receipt(Path(tmp), [_item("a b", "declining", "  ")]))

    def test_every_drop_carries_its_curve(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out = screen_candidates(
                _candidates(["a b"]),
                _receipt(Path(tmp), [_item("a b", "declining", "峰值100→最新23")]))
            dropped = out["dropped_keywords"][0]
            self.assertIn("峰值100", dropped["evidence"])
            self.assertIn("滞后均值", dropped["reason"])

    def test_unknown_verdict_is_refused(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(TrendScreenError) as ctx:
                screen_candidates(_candidates(["a b"]), _receipt(Path(tmp), [_item("a b", "meh")]))
            self.assertIn("insufficient_data", str(ctx.exception))

    def test_keyword_outside_the_pool_is_refused(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(TrendScreenError):
                screen_candidates(_candidates(["a b"]),
                                  _receipt(Path(tmp), [_item("not in pool", "stable")]))

    def test_duplicate_observation_is_refused(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(TrendScreenError):
                screen_candidates(_candidates(["a b"]),
                                  _receipt(Path(tmp), [_item("a b", "stable"),
                                                       _item("a b", "declining")]))

    def test_receipt_must_match_the_batch(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(TrendScreenError):
                screen_candidates(_candidates(["a b"], batch="one"),
                                  _receipt(Path(tmp), [_item("a b", "stable")], batch="two"))


class RealCaseTest(unittest.TestCase):
    def test_the_keyword_that_cost_a_lookup_is_caught_first(self) -> None:
        """`estimate template` cleared S2 then died in S3. The screen gets it earlier."""
        with tempfile.TemporaryDirectory() as tmp:
            out = screen_candidates(
                _candidates(["estimate template", "receipt generator"]),
                _receipt(Path(tmp), [
                    _item("estimate template", "declining",
                          "Trends US 12m：峰值100→最新23（-77%）；7月5日95→7月12日51，"
                          "此后10周全部≤52，均值77.7→35.5，未回升。"),
                    _item("receipt generator", "stable", "全年无单向下滑"),
                ]))
            self.assertEqual([d["keyword"] for d in out["dropped_keywords"]],
                             ["estimate template"])
            self.assertEqual(out["kept_keywords"], ["receipt generator"])


class PublishTest(unittest.TestCase):
    def test_publishes_screened_pool_and_waits_for_lookup(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out = screen_candidates(_candidates(["a b", "c d"]),
                                    _receipt(Path(tmp), [_item("a b", "declining")]))
            manifest = write_screen(out, Path(tmp) / "scr")
            self.assertEqual(manifest["waiting_for"], "metric_lookup")
            kept = json.loads((Path(tmp) / "scr" / "screened-candidates.json").read_text("utf-8"))
            self.assertEqual(kept["keywords"], ["c d"])

    def test_tampering_and_overwrite_are_refused(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out = dict(screen_candidates(_candidates(["a b"]),
                                         _receipt(Path(tmp), [_item("a b", "stable")])))
            write_screen(out, Path(tmp) / "scr")
            with self.assertRaises(TrendScreenError):
                write_screen(out, Path(tmp) / "scr")
            out["counts"] = {**out["counts"], "dropped": 99}
            with self.assertRaises(TrendScreenError):
                write_screen(out, Path(tmp) / "other")

    def test_notes_state_the_screen_is_not_the_verdict(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out = screen_candidates(_candidates(["a b"]),
                                    _receipt(Path(tmp), [_item("a b", "stable")]))
            joined = " ".join(out["notes"])
            self.assertIn("不是判定", joined)
            self.assertIn("S3", joined)


class CliTest(unittest.TestCase):
    def test_cli_reports_kept_and_dropped(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "source"
            src.mkdir()
            (src / "keyword-candidates.json").write_text(
                json.dumps(_candidates(["a b", "c d"]), ensure_ascii=False), encoding="utf-8")
            done = subprocess.run(
                [sys.executable, "-B", "-m", "src.reddit_radar.cli", "keyword", "screen",
                 "--candidates", str(src),
                 "--receipt", str(_receipt(Path(tmp), [_item("a b", "declining")])),
                 "--output-dir", str(Path(tmp) / "scr")],
                cwd=ROOT, capture_output=True, text=True)
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertIn("1 dropped", done.stdout)
            self.assertIn("1 unobserved", done.stdout)


if __name__ == "__main__":
    unittest.main()


class ControlTest(unittest.TestCase):
    """2026-09-17: five unrelated template terms fell together in one week."""

    def test_a_control_is_required(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(TrendScreenError) as ctx:
                screen_candidates(_candidates(["a b"]),
                                  _receipt(Path(tmp), [_item("a b", "stable")], controls=[]))
            self.assertIn("control", str(ctx.exception))

    def test_control_must_be_outside_the_candidate_pool(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(TrendScreenError) as ctx:
                screen_candidates(
                    _candidates(["a b"]),
                    _receipt(Path(tmp), [_item("a b", "stable")],
                             controls=[_item("a b", "stable")]))
            self.assertIn("external", str(ctx.exception))

    def test_a_falling_control_suspends_all_dropping(self) -> None:
        """If the yardstick moved, a 'decline' may be the data source."""
        with tempfile.TemporaryDirectory() as tmp:
            out = screen_candidates(
                _candidates(["a b", "c d"]),
                _receipt(Path(tmp),
                         [_item("a b", "declining", "7/12 后腰斩"),
                          _item("c d", "stable", "平稳")],
                         controls=[_item("coffee maker", "declining", "对照词同周也跌")]))
            self.assertFalse(out["controls_held"])
            self.assertEqual(out["counts"]["dropped"], 0)
            self.assertEqual(out["counts"]["withheld_by_control"], 1)
            self.assertEqual(sorted(out["kept_keywords"]), ["a b", "c d"])
            # the reading is retained, just not acted on
            self.assertEqual(out["withheld_drops"][0]["keyword"], "a b")
            self.assertIn("7/12", out["withheld_drops"][0]["evidence"])

    def test_an_unreadable_control_also_suspends_dropping(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out = screen_candidates(
                _candidates(["a b"]),
                _receipt(Path(tmp), [_item("a b", "declining", "看似下滑")],
                         controls=[_item("coffee maker", "insufficient_data", "对照曲线读不出")]))
            self.assertFalse(out["controls_held"])
            self.assertEqual(out["counts"]["dropped"], 0)

    def test_holding_controls_allow_dropping(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out = screen_candidates(
                _candidates(["a b"]),
                _receipt(Path(tmp), [_item("a b", "declining", "持续下滑")],
                         controls=[_item("coffee maker", "stable", "平稳"),
                                   _item("pizza", "stable", "平稳")]))
            self.assertTrue(out["controls_held"])
            self.assertEqual(out["counts"]["dropped"], 1)
            self.assertEqual(out["counts"]["withheld_by_control"], 0)
