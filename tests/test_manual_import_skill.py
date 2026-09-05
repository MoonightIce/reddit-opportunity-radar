from __future__ import annotations

import csv
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from src.reddit_radar.candidate_identity import candidate_id_for_url


ROOT = Path(__file__).resolve().parents[1]
CLI = [sys.executable, "-m", "src.reddit_radar.cli"]


def _write_json(path: Path, value: object) -> None:
    path.write_text(
        json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def _run_cli(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [*CLI, *args],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )


def _sources(*, manual_links: list[dict[str, str]] | None = None) -> dict[str, object]:
    return {
        "channels": ["manual-import"],
        "subreddits": [{"name": "bookkeeping"}],
        "queries": [],
        "manual_links": manual_links or [],
        "exclude_patterns": [],
    }


def _row(batch_id: str = "manual-skill-01") -> dict[str, str]:
    return {
        "title": "Recurring client document reminder",
        "url": "https://www.reddit.com/r/bookkeeping/comments/manualskill/documents",
        "subreddit": "bookkeeping",
        "text": "A short recurring workflow for reminding clients about missing documents.",
        "source": "manual-fixture",
        "channel": "manual-import",
        "original_query": "client document reminder",
        "discovery_method": "manual-fixture",
        "batch_id": batch_id,
        "collected_at": "2026-09-01T00:00:00+00:00",
        "review_status": "pending",
        "access_status": "unknown",
        "score": "",
        "comments": "",
        "created_at": "",
    }


def _publish_plan(root: Path, *, batch_id: str, manual_links: list[dict[str, str]] | None = None) -> Path:
    sources = root / f"{batch_id}-sources.json"
    _write_json(sources, _sources(manual_links=manual_links))
    plan_dir = root / f"{batch_id}-plan"
    result = _run_cli(
        "discover",
        "plan",
        "--sources",
        str(sources),
        "--batch-id",
        batch_id,
        "--channels",
        "manual-import",
        "--output-dir",
        str(plan_dir),
    )
    if result.returncode != 0:
        raise AssertionError(result.stderr)
    return plan_dir


class ManualImportSkillForwardTest(unittest.TestCase):
    def test_plan_manual_links_publish_page_review_checkpoint(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            plan_dir = _publish_plan(
                root,
                batch_id="manual-links-01",
                manual_links=[
                    {
                        "url": "https://reddit.com/r/bookkeeping/comments/linkskill/client-documents",
                        "title": "Client document collection",
                        "original_query": "client documents reminder",
                        "discovery_method": "manual-link",
                        "source": "manual-fixture",
                    }
                ],
            )
            output_dir = root / "manual-links-run"
            result = _run_cli(
                "discover",
                "run",
                "--plan-dir",
                str(plan_dir),
                "--output-dir",
                str(output_dir),
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            manifest = json.loads((output_dir / "stage-manifest.json").read_text(encoding="utf-8"))
            candidate = json.loads((output_dir / "candidates.json").read_text(encoding="utf-8"))[0]
            self.assertEqual(manifest["state"], "waiting_for_page_review")
            self.assertEqual(manifest["required_next_steps"], ["page_review"])
            self.assertEqual(manifest["counts"]["accepted_count"], 1)
            self.assertEqual(candidate["channel"], "manual-import")
            self.assertEqual(candidate["source"], "manual-fixture")
            self.assertTrue(candidate["provenance_complete"])
            self.assertEqual(candidate["review_status"], "pending")
            self.assertEqual(candidate["access_status"], "unknown")

    def test_explicit_csv_publishes_candidate_with_computed_provenance(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            plan_dir = _publish_plan(root, batch_id="manual-csv-01")
            input_path = root / "candidates.csv"
            row = _row("manual-csv-01")
            with input_path.open("w", encoding="utf-8", newline="") as handle:
                writer = csv.DictWriter(handle, fieldnames=list(row))
                writer.writeheader()
                writer.writerow(row)
            output_dir = root / "csv-run"
            result = _run_cli(
                "discover",
                "run",
                "--plan-dir",
                str(plan_dir),
                "--manual-input",
                str(input_path),
                "--output-dir",
                str(output_dir),
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            manifest = json.loads((output_dir / "stage-manifest.json").read_text(encoding="utf-8"))
            candidates = json.loads((output_dir / "candidates.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["state"], "waiting_for_page_review")
            self.assertEqual(manifest["counts"]["accepted_count"], 1)
            self.assertEqual(candidates[0]["batch_id"], "manual-csv-01")
            self.assertTrue(candidates[0]["provenance_complete"])

    def test_explicit_json_publishes_candidate_without_input_boolean(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            plan_dir = _publish_plan(root, batch_id="manual-json-01")
            input_path = root / "candidates.json"
            _write_json(input_path, {"candidates": [_row("manual-json-01")]})
            output_dir = root / "json-run"
            result = _run_cli(
                "discover",
                "run",
                "--plan-dir",
                str(plan_dir),
                "--manual-input",
                str(input_path),
                "--output-dir",
                str(output_dir),
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            candidate = json.loads((output_dir / "candidates.json").read_text(encoding="utf-8"))[0]
            self.assertTrue(candidate["provenance_complete"])
            self.assertEqual(candidate["candidate_id"], candidate_id_for_url(candidate["url"]))
            self.assertNotIn("provenance_complete", _row("manual-json-01"))

    def test_missing_manual_input_remains_explicit_waiting(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            plan_dir = _publish_plan(root, batch_id="manual-missing-01")
            output_dir = root / "missing-run"
            result = _run_cli(
                "discover",
                "run",
                "--plan-dir",
                str(plan_dir),
                "--output-dir",
                str(output_dir),
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            manifest = json.loads((output_dir / "stage-manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["state"], "waiting_for_manual_input")
            self.assertEqual(manifest["waiting_for"], "manual_input")
            self.assertEqual(manifest["required_next_steps"], ["manual_input"])
            self.assertEqual(manifest["counts"]["accepted_count"], 0)
            self.assertEqual(json.loads((output_dir / "candidates.json").read_text()), [])

    def test_invalid_row_remains_raw_and_keeps_manual_input_obligation(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            plan_dir = _publish_plan(root, batch_id="manual-invalid-row-01")
            input_path = root / "invalid-row.json"
            invalid = _row("manual-invalid-row-01")
            invalid["title"] = ""
            _write_json(input_path, [invalid])
            output_dir = root / "invalid-row-run"
            result = _run_cli(
                "discover",
                "run",
                "--plan-dir",
                str(plan_dir),
                "--manual-input",
                str(input_path),
                "--output-dir",
                str(output_dir),
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            manifest = json.loads((output_dir / "stage-manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["state"], "waiting_for_manual_input")
            self.assertEqual(manifest["required_next_steps"], ["manual_input"])
            self.assertEqual(manifest["counts"]["invalid_count"], 1)
            raw = [
                json.loads(line)
                for line in (output_dir / "raw-discovery.jsonl").read_text(encoding="utf-8").splitlines()
            ]
            self.assertEqual(raw[0]["status"], "invalid")
            self.assertEqual(json.loads((output_dir / "candidates.json").read_text()), [])

    def test_invalid_manual_file_fails_without_publishing(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            plan_dir = _publish_plan(root, batch_id="manual-invalid-01")
            input_path = root / "candidates.txt"
            input_path.write_text("not a supported candidate file\n", encoding="utf-8")
            output_dir = root / "invalid-run"
            result = _run_cli(
                "discover",
                "run",
                "--plan-dir",
                str(plan_dir),
                "--manual-input",
                str(input_path),
                "--output-dir",
                str(output_dir),
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertFalse(output_dir.exists())

    def test_path_traversal_symlink_and_duplicate_output_fail_closed(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            plan_dir = _publish_plan(root, batch_id="manual-output-01")
            first_output = root / "first-run"
            first = _run_cli(
                "discover",
                "run",
                "--plan-dir",
                str(plan_dir),
                "--output-dir",
                str(first_output),
            )
            self.assertEqual(first.returncode, 0, first.stderr)
            before = (first_output / "stage-manifest.json").read_bytes()

            duplicate = _run_cli(
                "discover",
                "run",
                "--plan-dir",
                str(plan_dir),
                "--output-dir",
                str(first_output),
            )
            self.assertNotEqual(duplicate.returncode, 0)
            self.assertEqual((first_output / "stage-manifest.json").read_bytes(), before)

            escaped = root / "nested" / ".." / "escaped-run"
            traversal = _run_cli(
                "discover",
                "run",
                "--plan-dir",
                str(plan_dir),
                "--output-dir",
                str(escaped),
            )
            self.assertNotEqual(traversal.returncode, 0)
            self.assertFalse((root / "escaped-run").exists())

            real = root / "real" / "child"
            real.mkdir(parents=True)
            link = root / "link"
            link.symlink_to(root / "real", target_is_directory=True)
            symlinked = _run_cli(
                "discover",
                "run",
                "--plan-dir",
                str(plan_dir),
                "--output-dir",
                str(link / "child" / "symlink-run"),
            )
            self.assertNotEqual(symlinked.returncode, 0)
            self.assertFalse((real / "child" / "symlink-run").exists())


if __name__ == "__main__":
    unittest.main()
