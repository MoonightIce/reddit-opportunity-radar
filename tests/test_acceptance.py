import json
import tempfile
import unittest
from pathlib import Path
from shutil import copytree

from src.reddit_radar.acceptance import (
    AcceptanceConfig,
    AcceptanceRecordError,
    accept_mvp,
    write_acceptance_record,
)


PROJECT_ROOT = Path(__file__).parents[1]
BATCH = "mvp-real-2026-08-10-01"


def _config(root: Path, *, collection: Path | None = None, run: Path | None = None, review: Path | None = None, validation: Path | None = None) -> AcceptanceConfig:
    return AcceptanceConfig(
        collection_dir=collection or PROJECT_ROOT / "data" / "raw" / BATCH,
        run_dir=run or PROJECT_ROOT / "data" / "processed" / BATCH,
        review_dir=review or PROJECT_ROOT / "data" / "processed" / BATCH / "review",
        validation_dir=validation or PROJECT_ROOT / "data" / "processed" / BATCH / "validation",
        code_root=PROJECT_ROOT,
        run_full_tests=False,
    )


class AcceptanceTest(unittest.TestCase):
    def test_product_fixture_gates_pass_without_writing_inputs(self) -> None:
        result = accept_mvp(_config(Path(tempfile.gettempdir())))

        self.assertTrue(result.gates["collection"]["passed"], result.gates["collection"])
        self.assertTrue(result.gates["run"]["passed"], result.gates["run"])
        self.assertTrue(result.gates["review"]["passed"], result.gates["review"])
        self.assertTrue(result.gates["validation"]["passed"], result.gates["validation"])
        self.assertTrue(result.gates["history"]["passed"], result.gates["history"])
        self.assertGreater(result.gates["history"]["files_checked"], 0)
        self.assertFalse(result.passed)
        self.assertTrue(any("full unittest" in item.lower() for item in result.failures))

    def test_history_gate_scans_every_batch_directory_not_just_collection(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            validation = root / "validation"
            copytree(PROJECT_ROOT / "data" / "processed" / BATCH / "validation", validation)
            # Plant a secret-looking value in a validation pack file specifically
            # (not collection) to prove the history Gate scans all four batch
            # directories, not just the one the old git-gate's pathspec happened
            # to name first.
            manifest_path = validation / "manifest.json"
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            manifest["_planted"] = "token: sk-" + ("a" * 24)
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

            result = accept_mvp(_config(root, validation=validation))

            self.assertFalse(result.gates["history"]["passed"])
            self.assertTrue(any("secret" in error.lower() or "credential" in error.lower() for error in result.gates["history"]["errors"]))
            self.assertFalse(result.passed)

    def test_collection_hash_break_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            collection = root / "collection"
            copytree(PROJECT_ROOT / "data" / "raw" / BATCH, collection)
            candidates = collection / "candidates.csv"
            candidates.write_text(candidates.read_text(encoding="utf-8") + "\n", encoding="utf-8")

            result = accept_mvp(_config(root, collection=collection))

            self.assertFalse(result.gates["collection"]["passed"])
            self.assertTrue(any("sha" in error.lower() for error in result.gates["collection"]["errors"]))

    def test_review_break_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            review = root / "review"
            copytree(PROJECT_ROOT / "data" / "processed" / BATCH / "review", review)
            summary_path = review / "review-summary.json"
            summary = json.loads(summary_path.read_text(encoding="utf-8"))
            summary["selected_card_ids"] = ["card-not-selected"]
            summary_path.write_text(json.dumps(summary), encoding="utf-8")

            result = accept_mvp(_config(root, review=review))

            self.assertFalse(result.gates["review"]["passed"])
            self.assertTrue(result.gates["review"]["errors"])

    def test_validation_break_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            validation = root / "validation"
            copytree(PROJECT_ROOT / "data" / "processed" / BATCH / "validation", validation)
            manifest_path = validation / "manifest.json"
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            manifest["gate_passed"] = False
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

            result = accept_mvp(_config(root, validation=validation))

            self.assertFalse(result.gates["validation"]["passed"])
            self.assertTrue(result.gates["validation"]["errors"])

    def test_acceptance_record_is_atomic_and_does_not_overwrite(self) -> None:
        result = accept_mvp(_config(Path(tempfile.gettempdir())))
        with tempfile.TemporaryDirectory() as tmpdir:
            output = Path(tmpdir) / "acceptance.json"
            write_acceptance_record(result, output)
            original = output.read_text(encoding="utf-8")
            with self.assertRaises(AcceptanceRecordError):
                write_acceptance_record(result, output)
            self.assertEqual(output.read_text(encoding="utf-8"), original)


if __name__ == "__main__":
    unittest.main()
