from __future__ import annotations

import csv
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
CLI = [sys.executable, "-m", "src.reddit_radar.cli"]


def _write_json(path: Path, value: object) -> None:
    path.write_text(
        json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def _run_cli(*args: str, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [*CLI, *args],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def _sources(*, channel: str, query: bool = False) -> dict[str, object]:
    return {
        "channels": [channel],
        "subreddits": [{"name": "bookkeeping"}],
        "queries": (
            [
                {
                    "query": "site:reddit.com/r/bookkeeping document reminder",
                    "sort": "relevance",
                    "timeframe": "year",
                    "limit": 1,
                }
            ]
            if query
            else []
        ),
        "manual_links": [],
        "exclude_patterns": [],
    }


class CandidateAcquisitionSkillForwardTest(unittest.TestCase):
    def test_route_channel_is_closed_by_the_published_plan_contract(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            sources = root / "sources.json"
            _write_json(sources, _sources(channel="manual-import"))
            output_dir = root / "unknown-channel-plan"
            failed = _run_cli(
                "discover",
                "plan",
                "--sources",
                str(sources),
                "--batch-id",
                "skill-invalid-01",
                "--channels",
                "unknown-channel",
                "--output-dir",
                str(output_dir),
            )
            self.assertNotEqual(failed.returncode, 0)
            self.assertFalse(output_dir.exists())

    def test_manual_route_is_ready_and_stops_at_page_review(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            sources = root / "sources.json"
            _write_json(sources, _sources(channel="manual-import"))
            plan_dir = root / "plan"
            planned = _run_cli(
                "discover",
                "plan",
                "--sources",
                str(sources),
                "--batch-id",
                "skill-manual-01",
                "--channels",
                "manual-import",
                "--output-dir",
                str(plan_dir),
            )
            self.assertEqual(planned.returncode, 0, planned.stderr)

            manual_input = root / "manual.csv"
            with manual_input.open("w", encoding="utf-8", newline="") as handle:
                writer = csv.DictWriter(
                    handle,
                    fieldnames=[
                        "title",
                        "url",
                        "subreddit",
                        "text",
                        "source",
                        "channel",
                        "original_query",
                        "discovery_method",
                        "batch_id",
                        "collected_at",
                        "review_status",
                        "access_status",
                        "score",
                        "comments",
                        "created_at",
                    ],
                )
                writer.writeheader()
                writer.writerow(
                    {
                        "title": "Recurring document reminder workflow",
                        "url": "https://www.reddit.com/r/bookkeeping/comments/skillmanual/documents",
                        "subreddit": "bookkeeping",
                        "text": "A short recurring client-document reminder workflow using manual follow-up.",
                        "source": "manual-fixture",
                        "channel": "manual-import",
                        "original_query": "client document reminder",
                        "discovery_method": "manual-fixture",
                        "batch_id": "skill-manual-01",
                        "collected_at": "2026-09-01T00:00:00+00:00",
                        "review_status": "pending",
                        "access_status": "unknown",
                        "score": "",
                        "comments": "",
                        "created_at": "",
                    }
                )
            run_dir = root / "manual-run"
            executed = _run_cli(
                "discover",
                "run",
                "--plan-dir",
                str(plan_dir),
                "--manual-input",
                str(manual_input),
                "--output-dir",
                str(run_dir),
            )
            self.assertEqual(executed.returncode, 0, executed.stderr)
            manifest = json.loads((run_dir / "stage-manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["state"], "waiting_for_page_review")
            self.assertEqual(manifest["required_next_steps"], ["page_review"])
            candidate = json.loads((run_dir / "candidates.json").read_text(encoding="utf-8"))[0]
            self.assertEqual(candidate["review_status"], "pending")
            self.assertEqual(candidate["access_status"], "unknown")
            self.assertTrue(candidate["provenance_complete"])

    def test_oauth_route_missing_credential_waits_without_adapter_execution(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            sources = root / "sources.json"
            _write_json(sources, _sources(channel="reddit-oauth-search", query=True))
            plan_dir = root / "plan"
            planned = _run_cli(
                "discover",
                "plan",
                "--sources",
                str(sources),
                "--batch-id",
                "skill-oauth-01",
                "--channels",
                "reddit-oauth-search",
                "--output-dir",
                str(plan_dir),
            )
            self.assertEqual(planned.returncode, 0, planned.stderr)
            env = os.environ.copy()
            env.pop("REDDIT_BEARER_TOKEN", None)
            run_dir = root / "oauth-run"
            executed = _run_cli(
                "discover",
                "run",
                "--plan-dir",
                str(plan_dir),
                "--output-dir",
                str(run_dir),
                env=env,
            )
            self.assertEqual(executed.returncode, 0, executed.stderr)
            manifest = json.loads((run_dir / "stage-manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["state"], "waiting_for_source_credentials")
            self.assertIn("source_credentials", manifest["required_next_steps"])
            self.assertEqual(manifest["credentials"], {"status": "missing", "source": "environment"})
            channel = manifest["channels"][0]
            self.assertFalse(channel["executed"])
            self.assertEqual(channel["result_count"], 0)
            self.assertEqual(json.loads((run_dir / "candidates.json").read_text(encoding="utf-8")), [])
            self.assertNotIn("offline-secret-token", (run_dir / "stage-manifest.json").read_text())

    def test_public_route_waits_then_imports_only_a_bound_receipt(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            sources = root / "sources.json"
            _write_json(sources, _sources(channel="public-web-search-receipt", query=True))
            plan_dir = root / "plan"
            planned = _run_cli(
                "discover",
                "plan",
                "--sources",
                str(sources),
                "--batch-id",
                "skill-public-01",
                "--channels",
                "public-web-search-receipt",
                "--output-dir",
                str(plan_dir),
            )
            self.assertEqual(planned.returncode, 0, planned.stderr)
            run_dir = root / "public-run"
            waiting = _run_cli(
                "discover",
                "run",
                "--plan-dir",
                str(plan_dir),
                "--output-dir",
                str(run_dir),
            )
            self.assertEqual(waiting.returncode, 0, waiting.stderr)
            prior_manifest = json.loads((run_dir / "stage-manifest.json").read_text(encoding="utf-8"))
            template = json.loads(
                (run_dir / "public-web-search-template.json").read_text(encoding="utf-8")
            )
            self.assertEqual(prior_manifest["state"], "waiting_for_source_receipt")
            self.assertEqual(prior_manifest["required_next_steps"], ["source_receipt"])
            self.assertEqual(len(template["queries"]), 1)
            query = template["queries"][0]
            receipt = {
                "schema_version": "public_web_search_receipt_v1",
                "batch_id": prior_manifest["batch_id"],
                "plan_digest": prior_manifest["plan_digest"],
                "prior_stage_manifest_digest": prior_manifest["manifest_digest"],
                "provider": "offline-fixture-provider",
                "actor": {"actor_type": "human", "actor_id": "offline-fixture"},
                "observed_at": "2026-09-01T00:00:00+00:00",
                "queries": [
                    {
                        "query_id": query["query_id"],
                        "results": [
                            {
                                "source_record_id": "skill-public-result-001",
                                "title": "Recurring document reminder workflow",
                                "url": "https://www.reddit.com/r/bookkeeping/comments/skillpublic/documents",
                                "subreddit": "bookkeeping",
                            }
                        ],
                    }
                ],
            }
            receipt_path = root / "public-receipt.json"
            _write_json(receipt_path, receipt)
            continued_dir = root / "public-continued"
            continued = _run_cli(
                "discover",
                "continue",
                "--run-dir",
                str(run_dir),
                "--receipt-kind",
                "public-web-search",
                "--receipt",
                str(receipt_path),
                "--output-dir",
                str(continued_dir),
            )
            self.assertEqual(continued.returncode, 0, continued.stderr)
            manifest = json.loads((continued_dir / "stage-manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["state"], "waiting_for_page_review")
            self.assertEqual(manifest["required_next_steps"], ["page_review"])
            candidate = json.loads((continued_dir / "candidates.json").read_text(encoding="utf-8"))[0]
            self.assertEqual(candidate["review_status"], "pending")
            self.assertEqual(candidate["access_status"], "unknown")
            self.assertTrue((continued_dir / "public-web-search-receipt.json").is_file())


if __name__ == "__main__":
    unittest.main()
