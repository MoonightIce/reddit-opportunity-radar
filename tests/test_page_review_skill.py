from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from src.reddit_radar.discovery_continue import continue_public_web_search
from src.reddit_radar.discovery_plan import build_discovery_plan, write_discovery_plan
from src.reddit_radar.discovery_run import run_discovery
from src.reddit_radar.page_review import (
    KEYWORD_CLUSTER_TEMPLATE_NAME,
    PAGE_RECEIPT_SCHEMA,
    PAGE_TEMPLATE_NAME,
    PageReviewError,
    continue_page_review,
)


ROOT = Path(__file__).resolve().parents[1]


def _write_json(path: Path, value: object) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _manual_sources() -> dict[str, object]:
    return {
        "subreddits": [{"name": "bookkeeping"}],
        "queries": [],
        "exclude_patterns": [],
        "manual_links": [],
    }


def _manual_plan(root: Path) -> Path:
    plan_dir = root / "plan"
    plan = build_discovery_plan(
        _manual_sources(),
        batch_id="page-skill-01",
        channels=["manual-import"],
    )
    write_discovery_plan(plan, plan_dir)
    return plan_dir


def _row(index: int) -> dict[str, str]:
    return {
        "title": f"Recurring client documents {index}",
        "url": f"https://reddit.com/r/bookkeeping/comments/pageskill{index}/documents",
        "subreddit": "bookkeeping",
        "text": "Each month I remind clients for documents and track missing items manually.",
        "source": "page-review-skill-fixture",
        "channel": "manual-import",
        "original_query": "client document reminder",
        "discovery_method": "offline-fixture",
        "batch_id": "page-skill-01",
        "collected_at": "2026-09-01T00:00:00+00:00",
        "review_status": "pending",
        "access_status": "unknown",
        "score": "",
        "comments": "",
        "created_at": "",
    }


def _page_receipt(run_dir: Path, *, items: list[dict[str, object]] | None = None) -> Path:
    manifest = json.loads((run_dir / "stage-manifest.json").read_text(encoding="utf-8"))
    template = json.loads((run_dir / PAGE_TEMPLATE_NAME).read_text(encoding="utf-8"))
    if items is None:
        items = [
            {
                "candidate_id": item["candidate_id"],
                "access_status": "accessible",
                "review_status": "reviewed",
                "relevance": "relevant",
                "summary": "The page visibly describes recurring document reminders and manual tracking.",
            }
            for item in template["candidates"]
        ]
    receipt = {
        "schema_version": PAGE_RECEIPT_SCHEMA,
        "batch_id": manifest["batch_id"],
        "plan_digest": manifest["plan_digest"],
        "prior_stage_manifest_digest": manifest["manifest_digest"],
        "reviewer": {"actor_type": "human", "actor_id": "offline-page-reviewer"},
        "reviewed_at": "2026-09-01T01:00:00+00:00",
        "items": items,
    }
    path = run_dir.parent / "page-review-receipt.json"
    _write_json(path, receipt)
    return path


def _manual_page_stage(root: Path, *, count: int = 2):
    plan_dir = _manual_plan(root)
    input_path = root / "manual.json"
    _write_json(input_path, [_row(index) for index in range(1, count + 1)])
    return run_discovery(plan_dir, root / "run", manual_input=input_path)


class PageReviewSkillForwardTest(unittest.TestCase):
    def test_all_relevant_pages_handoff_without_semantic_inference(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            prior = _manual_page_stage(root, count=2)
            receipt = _page_receipt(prior.output_dir)
            result = continue_page_review(prior.output_dir, receipt, root / "reviewed")

            self.assertEqual(result.stage_manifest["state"], "waiting_for_keyword_cluster_receipt")
            self.assertEqual(result.stage_manifest["required_next_steps"], ["keyword_cluster_receipt"])
            self.assertIn(KEYWORD_CLUSTER_TEMPLATE_NAME, result.stage_manifest["files"])
            candidates = json.loads((result.output_dir / "candidates.json").read_text(encoding="utf-8"))
            self.assertEqual(len(candidates), 2)
            self.assertTrue(all(item["review_status"] == "reviewed" for item in candidates))
            self.assertTrue(all(item["access_status"] == "accessible" for item in candidates))
            self.assertTrue(all(item["relevance"] == "relevant" for item in candidates))
            keyword_template = json.loads(
                (result.output_dir / KEYWORD_CLUSTER_TEMPLATE_NAME).read_text(encoding="utf-8")
            )
            self.assertEqual(
                {item["candidate_id"] for item in keyword_template["candidates"]},
                {item["candidate_id"] for item in candidates},
            )
            self.assertNotIn("primary_keyword", keyword_template)
            self.assertNotIn("intent", keyword_template)
            self.assertNotIn("pain_statement", keyword_template)

    def test_mixed_review_results_only_relevant_accessible_candidates_continue(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            prior = _manual_page_stage(root, count=3)
            template = json.loads((prior.output_dir / PAGE_TEMPLATE_NAME).read_text(encoding="utf-8"))
            decisions = [
                {
                    "candidate_id": template["candidates"][0]["candidate_id"],
                    "access_status": "accessible",
                    "review_status": "reviewed",
                    "relevance": "relevant",
                    "summary": "The page visibly describes a recurring document collection workflow.",
                },
                {
                    "candidate_id": template["candidates"][1]["candidate_id"],
                    "access_status": "accessible",
                    "review_status": "reviewed",
                    "relevance": "irrelevant",
                    "summary": "The page is accessible but does not describe the target workflow.",
                },
                {
                    "candidate_id": template["candidates"][2]["candidate_id"],
                    "access_status": "restricted",
                    "review_status": "unavailable",
                    "relevance": "unknown",
                    "summary": "The canonical thread was restricted and could not be reviewed.",
                },
            ]
            result = continue_page_review(
                prior.output_dir,
                _page_receipt(prior.output_dir, items=decisions),
                root / "reviewed",
            )
            self.assertEqual(result.stage_manifest["review"]["relevant_count"], 1)
            reviewed = json.loads((result.output_dir / "candidates.json").read_text(encoding="utf-8"))
            self.assertEqual(
                {(item["relevance"], item["access_status"], item["review_status"]) for item in reviewed},
                {
                    ("relevant", "accessible", "reviewed"),
                    ("irrelevant", "accessible", "reviewed"),
                    ("unknown", "restricted", "unavailable"),
                },
            )
            keyword_template = json.loads(
                (result.output_dir / KEYWORD_CLUSTER_TEMPLATE_NAME).read_text(encoding="utf-8")
            )
            self.assertEqual(len(keyword_template["candidates"]), 1)
            self.assertEqual(keyword_template["candidates"][0]["candidate_id"], decisions[0]["candidate_id"])

    def test_receipt_coverage_status_summary_and_duplicate_keys_fail_closed(self) -> None:
        cases = (
            "missing",
            "duplicate",
            "extra",
            "empty-summary",
            "bad-status",
            "duplicate-key-top",
            "duplicate-key-reviewer",
        )
        for case in cases:
            with self.subTest(case=case), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                prior = _manual_page_stage(root, count=2)
                template = json.loads((prior.output_dir / PAGE_TEMPLATE_NAME).read_text(encoding="utf-8"))
                receipt_path = _page_receipt(prior.output_dir)
                payload = json.loads(receipt_path.read_text(encoding="utf-8"))
                if case == "missing":
                    payload["items"] = payload["items"][:1]
                    _write_json(receipt_path, payload)
                elif case == "duplicate":
                    payload["items"].append(dict(payload["items"][0]))
                    _write_json(receipt_path, payload)
                elif case == "extra":
                    payload["items"][0]["candidate_id"] = "cand_" + "0" * 64
                    _write_json(receipt_path, payload)
                elif case == "empty-summary":
                    payload["items"][0]["summary"] = ""
                    _write_json(receipt_path, payload)
                elif case == "bad-status":
                    payload["items"][0].update(
                        {"access_status": "restricted", "review_status": "reviewed", "relevance": "unknown"}
                    )
                    _write_json(receipt_path, payload)
                else:
                    raw = json.dumps(payload, ensure_ascii=False, indent=2)
                    if case == "duplicate-key-top":
                        needle = f'  "batch_id": "{payload["batch_id"]}",'
                        replacement = needle + "\n" + needle
                    else:
                        needle = '    "actor_type": "human",'
                        replacement = needle + "\n" + needle
                    raw = raw.replace(needle, replacement, 1) + "\n"
                    receipt_path.write_text(raw, encoding="utf-8")

                output_dir = root / "rejected"
                with self.assertRaises(PageReviewError):
                    continue_page_review(prior.output_dir, receipt_path, output_dir)
                self.assertFalse(output_dir.exists())
                self.assertEqual(
                    json.loads((prior.output_dir / PAGE_TEMPLATE_NAME).read_text(encoding="utf-8")),
                    template,
                )

    def test_public_checkpoint_can_use_same_page_review_handoff_without_network(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            sources = {
                "subreddits": [{"name": "bookkeeping"}],
                "queries": [
                    {
                        "query": "site:reddit.com/r/bookkeeping document workflow",
                        "sort": "relevance",
                        "timeframe": "year",
                        "limit": 1,
                    }
                ],
                "exclude_patterns": [],
                "manual_links": [],
            }
            plan = build_discovery_plan(
                sources,
                batch_id="public-page-skill-01",
                channels=["public-web-search-receipt"],
            )
            plan_dir = root / "plan"
            write_discovery_plan(plan, plan_dir)
            public_prior = run_discovery(plan_dir, root / "public-run")
            public_manifest = public_prior.stage_manifest
            public_template = json.loads(
                (public_prior.output_dir / "public-web-search-template.json").read_text(encoding="utf-8")
            )
            query = public_template["queries"][0]
            receipt = {
                "schema_version": "public_web_search_receipt_v1",
                "batch_id": public_manifest["batch_id"],
                "plan_digest": public_manifest["plan_digest"],
                "prior_stage_manifest_digest": public_manifest["manifest_digest"],
                "provider": "offline-page-skill-fixture",
                "actor": {"actor_type": "human", "actor_id": "fixture"},
                "observed_at": "2026-09-01T00:00:00+00:00",
                "queries": [
                    {
                        "query_id": query["query_id"],
                        "results": [
                            {
                                "source_record_id": "public-page-skill-01",
                                "title": "Recurring client document reminders",
                                "url": "https://www.reddit.com/r/bookkeeping/comments/publicpageskill/documents",
                                "subreddit": "bookkeeping",
                            }
                        ],
                    }
                ],
            }
            public_receipt_path = root / "public-receipt.json"
            _write_json(public_receipt_path, receipt)
            page_prior = continue_public_web_search(
                public_prior.output_dir,
                public_receipt_path,
                root / "public-page-checkpoint",
            )
            page_result = continue_page_review(
                page_prior.output_dir,
                _page_receipt(page_prior.output_dir),
                root / "public-reviewed",
            )
            self.assertEqual(
                page_result.stage_manifest["state"],
                "waiting_for_keyword_cluster_receipt",
            )
            self.assertIn(KEYWORD_CLUSTER_TEMPLATE_NAME, page_result.stage_manifest["files"])
            self.assertIn("public-web-search-receipt.json", page_result.stage_manifest["files"])

    def test_cli_fixed_page_review_command_happy_and_failure_are_offline(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            prior = _manual_page_stage(root, count=1)
            receipt = _page_receipt(prior.output_dir)
            command = [
                sys.executable,
                "-m",
                "src.reddit_radar.cli",
                "discover",
                "continue",
                "--run-dir",
                str(prior.output_dir),
                "--receipt-kind",
                "page-review",
                "--receipt",
                str(receipt),
                "--output-dir",
                str(root / "reviewed"),
            ]
            completed = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, check=False)
            self.assertEqual(completed.returncode, 0, completed.stderr)
            self.assertIn("waiting_for_keyword_cluster_receipt", completed.stdout)

            failed = list(command)
            failed[failed.index("page-review")] = "keyword-cluster"
            rejected = subprocess.run(failed, cwd=ROOT, capture_output=True, text=True, check=False)
            self.assertNotEqual(rejected.returncode, 0)
            self.assertFalse((root / "reviewed-2").exists())


if __name__ == "__main__":
    unittest.main()
