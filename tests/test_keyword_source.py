"""S0: gather from several sources, dedupe, keep provenance."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.reddit_radar.keyword_source import (  # noqa: E402
    RECEIPT_SCHEMA_VERSION,
    KeywordSourceError,
    build_lookup_worklist,
    collect_candidates,
    normalize,
    write_keyword_candidates,
)

AGENT = {"actor_type": "agent", "actor_id": "claude-code"}


def _src(kind="autocomplete", ref="phone number generator", words=None, provider="google"):
    return {
        "source_kind": kind, "source_ref": ref, "provider": provider,
        "collected_at": "2026-09-17T10:00:00+08:00",
        "keywords": words if words is not None else ["a", "b"],
    }


def _receipt(tmp: Path, sources, **over) -> Path:
    payload = {
        "schema_version": RECEIPT_SCHEMA_VERSION, "batch_id": "s-01",
        "author": AGENT, "sources": sources,
    }
    payload.update(over)
    path = tmp / "receipt.json"
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return path


class DedupeTest(unittest.TestCase):
    def test_case_and_whitespace_are_not_distinctions(self) -> None:
        self.assertEqual(normalize("  Phone   Number  "), "phone number")

    def test_merges_across_sources_and_counts_corroboration(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out = collect_candidates(_receipt(Path(tmp), [
                _src(ref="cursor-end", words=["alpha", "beta"]),
                _src(ref="cursor-start", words=["Alpha", "gamma"]),
                _src(kind="competitor_organic", ref="rival.com", words=["ALPHA"],
                     provider="semrush"),
            ]))
            self.assertEqual(out["counts"],
                             {"sources": 3, "keywords_supplied": 5,
                              "unique_candidates": 3, "corroborated": 1})
            top = out["candidates"][0]
            self.assertEqual(top["keyword"], "alpha")
            self.assertEqual(top["source_count"], 3)
            self.assertEqual(top["distinct_source_kinds"],
                             ["autocomplete", "competitor_organic"])

    def test_a_source_repeating_itself_is_not_corroboration(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out = collect_candidates(_receipt(Path(tmp), [
                _src(words=["alpha", "Alpha", "ALPHA"]),
            ]))
            self.assertEqual(out["counts"]["unique_candidates"], 1)
            self.assertEqual(out["candidates"][0]["source_count"], 1)
            self.assertEqual(out["counts"]["corroborated"], 0)

    def test_corroboration_orders_the_queue(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out = collect_candidates(_receipt(Path(tmp), [
                _src(ref="one", words=["zzz seen twice", "aaa seen once"]),
                _src(ref="two", words=["zzz seen twice"]),
            ]))
            order = [row["keyword"] for row in out["candidates"]]
            self.assertEqual(order, ["zzz seen twice", "aaa seen once"])
            self.assertEqual([r["lookup_order"] for r in out["candidates"]], [1, 2])

    def test_every_candidate_keeps_its_provenance(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out = collect_candidates(_receipt(Path(tmp), [
                _src(kind="competitor_organic", ref="rival.com", words=["x"], provider="semrush"),
            ]))
            self.assertEqual(out["candidates"][0]["sources"],
                             [{"source_kind": "competitor_organic", "source_ref": "rival.com"}])


class ProvenanceDisciplineTest(unittest.TestCase):
    def test_unknown_source_kind_is_refused(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(KeywordSourceError):
                collect_candidates(_receipt(Path(tmp), [_src(kind="vibes")]))

    def test_competitor_source_must_name_a_domain(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(KeywordSourceError) as ctx:
                collect_candidates(_receipt(Path(tmp), [
                    _src(kind="competitor_organic", ref="some rival", provider="semrush")]))
            self.assertIn("domain", str(ctx.exception))

    def test_same_source_twice_is_refused(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(KeywordSourceError) as ctx:
                collect_candidates(_receipt(Path(tmp), [_src(ref="same"), _src(ref="SAME")]))
            self.assertIn("twice", str(ctx.exception))

    def test_empty_source_or_receipt_is_refused(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(KeywordSourceError):
                collect_candidates(_receipt(Path(tmp), [_src(words=[])]))
            with self.assertRaises(KeywordSourceError):
                collect_candidates(_receipt(Path(tmp), []))

    def test_missing_provenance_field_is_refused(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bad = _src()
            del bad["collected_at"]
            with self.assertRaises(KeywordSourceError):
                collect_candidates(_receipt(Path(tmp), [bad]))


class PublishTest(unittest.TestCase):
    def test_publishes_and_waits_for_the_lookup(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out = collect_candidates(_receipt(Path(tmp), [_src(words=["alpha"])]))
            target = Path(tmp) / "cand"
            manifest = write_keyword_candidates(out, target)
            self.assertEqual(manifest["waiting_for"], "metric_lookup")
            self.assertEqual(
                sorted(p.name for p in target.iterdir()),
                ["keyword-candidates.json", "lookup-worklist.json", "manifest.json"])

    def test_worklist_warns_against_writing_zero_for_a_gap(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out = collect_candidates(_receipt(Path(tmp), [_src(words=["alpha"])]))
            joined = " ".join(build_lookup_worklist(out)["instructions"])
            self.assertIn("不要填 0", joined)
            self.assertIn("unavailable", joined)

    def test_tampering_after_the_digest_is_refused(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out = dict(collect_candidates(_receipt(Path(tmp), [_src(words=["alpha"])])))
            out["counts"] = {**out["counts"], "unique_candidates": 999}
            with self.assertRaises(KeywordSourceError):
                write_keyword_candidates(out, Path(tmp) / "cand")

    def test_refuses_to_overwrite(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out = collect_candidates(_receipt(Path(tmp), [_src(words=["alpha"])]))
            write_keyword_candidates(out, Path(tmp) / "cand")
            with self.assertRaises(KeywordSourceError):
                write_keyword_candidates(out, Path(tmp) / "cand")


class DocumentedExampleTest(unittest.TestCase):
    """《第2步》: 40 autocomplete suggestions deduped to 27 keywords."""

    def test_overlapping_autocomplete_batches_dedupe_to_the_documented_count(self) -> None:
        words = [f"phone number generator {i}" for i in range(27)]
        with tempfile.TemporaryDirectory() as tmp:
            out = collect_candidates(_receipt(Path(tmp), [
                _src(ref="cursor-end", words=words[:12]),
                _src(ref="cursor-mid", words=words[8:20]),
                _src(ref="cursor-pre", words=words[16:27]),
                _src(ref="cursor-start", words=words[:5]),
            ]))
            self.assertEqual(out["counts"]["keywords_supplied"], 40)
            self.assertEqual(out["counts"]["unique_candidates"], 27)


class CliTest(unittest.TestCase):
    def test_cli_publishes_candidates(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            receipt = _receipt(Path(tmp), [
                _src(words=["alpha", "beta"]),
                _src(kind="competitor_organic", ref="rival.com", words=["alpha"],
                     provider="semrush")])
            done = subprocess.run(
                [sys.executable, "-B", "-m", "src.reddit_radar.cli", "keyword", "source",
                 "--receipt", str(receipt), "--output-dir", str(Path(tmp) / "c")],
                cwd=ROOT, capture_output=True, text=True)
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertIn("2 unique", done.stdout)
            self.assertIn("1 corroborated", done.stdout)


if __name__ == "__main__":
    unittest.main()
