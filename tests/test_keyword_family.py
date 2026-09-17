"""小词 → 兄弟词 → 父词, derived from token containment and nothing else."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.reddit_radar.keyword_family import (  # noqa: E402
    KeywordFamilyError,
    build_family_tree,
    tokenize,
    write_family_tree,
)
from src.reddit_radar.keyword_source import SCHEMA_VERSION as CANDIDATES_SCHEMA  # noqa: E402


def _candidates(words):
    payload = {
        "schema_version": CANDIDATES_SCHEMA, "batch_id": "f-01",
        "candidates_digest": "sha256:" + "0" * 64,
        "candidates": [{"keyword": w} for w in words],
    }
    return payload


def _tree(words, **kw):
    return build_family_tree(_candidates(words), **kw)


def _by_keyword(tree):
    return {row["keyword"]: row for row in tree["keywords"]}


class KinshipTest(unittest.TestCase):
    def test_parent_is_the_nearest_token_subset(self) -> None:
        rows = _by_keyword(_tree([
            "invoice generator",
            "invoice generator free",
            "invoice generator online free",
        ]))
        self.assertIsNone(rows["invoice generator"]["parent"])
        self.assertEqual(rows["invoice generator free"]["parent"], "invoice generator")
        # nearest, not topmost: the 3-token term is closer than the 2-token one
        self.assertEqual(rows["invoice generator online free"]["parent"],
                         "invoice generator free")

    def test_siblings_share_a_parent(self) -> None:
        rows = _by_keyword(_tree([
            "invoice generator", "invoice generator free", "invoice generator ai",
        ]))
        self.assertEqual(rows["invoice generator free"]["siblings"],
                         ["invoice generator ai"])
        self.assertEqual(rows["invoice generator ai"]["sibling_count"], 1)

    def test_word_order_is_not_kinship(self) -> None:
        # same tokens, different order -> not a parent/child relation
        rows = _by_keyword(_tree(["free invoice generator", "invoice generator free"]))
        self.assertIsNone(rows["free invoice generator"]["parent"])
        self.assertIsNone(rows["invoice generator free"]["parent"])

    def test_merely_looking_related_is_not_enough(self) -> None:
        # overlapping but neither is a subset of the other
        rows = _by_keyword(_tree(["invoice generator", "invoice template"]))
        self.assertIsNone(rows["invoice template"]["parent"])
        self.assertEqual(rows["invoice template"]["family_size"], 1)

    def test_case_and_spacing_do_not_create_kin(self) -> None:
        self.assertEqual(tokenize("  Invoice   Generator "), tokenize("invoice generator"))
        tree = _tree(["invoice generator", "Invoice  Generator"])
        self.assertEqual(tree["counts"]["keywords"], 1)


class FamilyShapeTest(unittest.TestCase):
    def test_family_root_size_and_depth(self) -> None:
        tree = _tree([
            "invoice generator", "invoice generator free", "invoice generator ai free",
            "receipt maker",
        ])
        rows = _by_keyword(tree)
        self.assertEqual(rows["invoice generator ai free"]["family_root"], "invoice generator")
        self.assertEqual(rows["invoice generator ai free"]["depth"], 2)
        self.assertEqual(rows["invoice generator"]["family_size"], 3)
        self.assertEqual(rows["receipt maker"]["family_size"], 1)
        self.assertEqual({f["root"]: f["size"] for f in tree["families"]},
                         {"invoice generator": 3, "receipt maker": 1})

    def test_isolated_keyword_is_flagged(self) -> None:
        """《保小图大》's actual worry: a term that leads nowhere."""
        rows = _by_keyword(_tree(["invoice generator", "invoice generator free", "solo term"]))
        self.assertTrue(rows["solo term"]["is_isolated"])
        self.assertFalse(rows["solo term"]["is_entry_point"])
        # a root with children is not isolated even though it has no parent
        self.assertFalse(rows["invoice generator"]["is_isolated"])
        # a child is an entry point: winning it leads somewhere
        self.assertTrue(rows["invoice generator free"]["is_entry_point"])

    def test_counts_summarise_the_pool(self) -> None:
        tree = _tree(["a b", "a b c", "solo term"])
        self.assertEqual(tree["counts"]["keywords"], 3)
        self.assertEqual(tree["counts"]["families"], 2)
        self.assertEqual(tree["counts"]["isolated"], 1)
        self.assertEqual(tree["counts"]["entry_points"], 1)


class NoScoreTest(unittest.TestCase):
    def test_nothing_is_scored_or_ranked(self) -> None:
        tree = _tree(["invoice generator", "invoice generator free"])
        blob = json.dumps(tree, ensure_ascii=False)
        for invented in ("family_score", "weighted", "recommendation", "rank"):
            self.assertNotIn(f'"{invented}"', blob)
        self.assertIn("没说怎么加权", " ".join(tree["notes"]))

    def test_metrics_are_attached_not_combined(self) -> None:
        tree = _tree(
            ["invoice generator", "invoice generator free"],
            metrics={"invoice generator": {"kdroi": 12.0}, "invoice generator free": {"kdroi": 3.0}},
        )
        rows = _by_keyword(tree)
        child = rows["invoice generator free"]
        self.assertEqual(child["metrics"]["kdroi"], 3.0)
        # what the parent is worth is shown beside the child, never merged into it
        self.assertEqual(child["parent_metrics"]["kdroi"], 12.0)
        self.assertEqual(tree["counts"]["metrics_attached"], 2)


class PublishTest(unittest.TestCase):
    def test_publishes_and_records_the_kinship_basis(self) -> None:
        tree = _tree(["invoice generator", "invoice generator free"])
        with tempfile.TemporaryDirectory() as tmp:
            manifest = write_family_tree(tree, Path(tmp) / "fam")
            self.assertEqual(manifest["kinship_basis"], "token_containment")
            self.assertIsNone(manifest["waiting_for"])
            self.assertEqual(sorted(p.name for p in (Path(tmp) / "fam").iterdir()),
                             ["keyword-families.json", "manifest.json"])

    def test_tampering_and_overwrite_are_refused(self) -> None:
        tree = dict(_tree(["invoice generator", "invoice generator free"]))
        with tempfile.TemporaryDirectory() as tmp:
            write_family_tree(tree, Path(tmp) / "fam")
            with self.assertRaises(KeywordFamilyError):
                write_family_tree(tree, Path(tmp) / "fam")
            tree["counts"] = {**tree["counts"], "keywords": 99}
            with self.assertRaises(KeywordFamilyError):
                write_family_tree(tree, Path(tmp) / "other")

    def test_empty_or_wrong_input_is_refused(self) -> None:
        with self.assertRaises(KeywordFamilyError):
            build_family_tree({"schema_version": "nope", "candidates": [{"keyword": "x"}]})
        with self.assertRaises(KeywordFamilyError):
            _tree([])


class CliTest(unittest.TestCase):
    def test_cli_builds_from_a_candidates_dir(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "source"
            src.mkdir()
            (src / "keyword-candidates.json").write_text(
                json.dumps(_candidates(["invoice generator", "invoice generator free",
                                        "solo term"]), ensure_ascii=False), encoding="utf-8")
            done = subprocess.run(
                [sys.executable, "-B", "-m", "src.reddit_radar.cli", "keyword", "family",
                 "--candidates", str(src), "--output-dir", str(Path(tmp) / "fam")],
                cwd=ROOT, capture_output=True, text=True)
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertIn("2 families", done.stdout)
            self.assertIn("1 isolated", done.stdout)


if __name__ == "__main__":
    unittest.main()
