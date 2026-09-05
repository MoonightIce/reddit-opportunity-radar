from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src.reddit_radar.discovery_plan import build_discovery_plan, write_discovery_plan
from src.reddit_radar.discovery_run import DiscoveryRunError, run_discovery


def _sources(
    *,
    queries: list[dict[str, object]] | None = None,
    exclude_patterns: list[str] | None = None,
) -> dict[str, object]:
    return {
        "channels": ["reddit-oauth-search"],
        "subreddits": [{"name": "bookkeeping"}],
        "queries": queries
        or [
            {
                "query": "site:reddit.com/r/bookkeeping document reminder",
                "sort": "relevance",
                "timeframe": "year",
                "limit": 2,
            }
        ],
        "manual_links": [],
        "exclude_patterns": exclude_patterns or [],
    }


def _publish_plan(
    root: Path,
    *,
    batch_id: str = "oauth-skill-01",
    queries: list[dict[str, object]] | None = None,
    exclude_patterns: list[str] | None = None,
) -> Path:
    plan_dir = root / f"{batch_id}-plan"
    plan = build_discovery_plan(
        _sources(queries=queries, exclude_patterns=exclude_patterns),
        batch_id=batch_id,
        channels=["reddit-oauth-search"],
    )
    write_discovery_plan(plan, plan_dir)
    return plan_dir


class _RecordingAdapter:
    def __init__(self, *, fail_at: int | None = None, invalid: bool = False) -> None:
        self.calls: list[tuple[dict[str, object], str]] = []
        self.fail_at = fail_at
        self.invalid = invalid

    def discover(self, query_spec: dict[str, object], bearer_token: str) -> list[dict[str, object]]:
        self.calls.append((dict(query_spec), bearer_token))
        if self.fail_at == len(self.calls):
            raise RuntimeError("offline adapter failure")
        if self.invalid:
            return [{
                "url": "https://www.reddit.com/r/bookkeeping/comments/oauthskill/invalid",
                "subreddit": "bookkeeping",
            }]
        query_id = str(query_spec["query_id"])
        return [
            {
                "title": f"Recurring workflow {query_id[-8:]}",
                "url": f"https://www.reddit.com/r/bookkeeping/comments/{query_id[-8:]}/workflow",
                "subreddit": "bookkeeping",
            }
        ]


class OAuthSearchSkillForwardTest(unittest.TestCase):
    def test_missing_credential_is_zero_call_waiting_checkpoint(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            plan_dir = _publish_plan(root)
            adapter = _RecordingAdapter()
            with patch.dict(os.environ, {}, clear=True):
                result = run_discovery(plan_dir, root / "missing-run", oauth_adapter=adapter)
            manifest = result.stage_manifest
            self.assertEqual(adapter.calls, [])
            self.assertEqual(manifest["state"], "waiting_for_source_credentials")
            self.assertEqual(manifest["waiting_for"], "source_credentials")
            self.assertIn("source_credentials", manifest["required_next_steps"])
            self.assertEqual(manifest["credentials"], {"status": "missing", "source": "environment"})
            self.assertTrue(all(not receipt["executed"] for receipt in manifest["query_receipts"]))
            self.assertTrue(all(receipt["result_count"] == 0 for receipt in manifest["query_receipts"]))

    def test_authorized_queries_follow_plan_order_and_preserve_receipts(self) -> None:
        queries = [
            {
                "query": "site:reddit.com/r/bookkeeping client documents",
                "sort": "top",
                "timeframe": "month",
                "limit": 2,
            },
            {
                "query": "site:reddit.com/r/bookkeeping receipt collection",
                "sort": "new",
                "timeframe": "week",
                "limit": 1,
            },
        ]
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            plan_dir = _publish_plan(root, queries=queries)
            adapter = _RecordingAdapter()
            token = "offline-secret-token"
            with patch.dict(os.environ, {"REDDIT_BEARER_TOKEN": token}, clear=True):
                result = run_discovery(plan_dir, root / "authorized-run", oauth_adapter=adapter)
            plan = json.loads((plan_dir / "plan.json").read_text(encoding="utf-8"))
            manifest = result.stage_manifest
            self.assertEqual(
                [call[0]["query_id"] for call in adapter.calls],
                [spec["query_id"] for spec in plan["query_specs"]],
            )
            self.assertEqual([call[1] for call in adapter.calls], [token, token])
            self.assertEqual(
                [(call[0]["sort"], call[0]["timeframe"], call[0]["limit"]) for call in adapter.calls],
                [("top", "month", 2), ("new", "week", 1)],
            )
            self.assertEqual(manifest["state"], "waiting_for_page_review")
            self.assertEqual(manifest["counts"]["accepted_count"], 2)
            self.assertEqual(
                [receipt["result_count"] for receipt in manifest["query_receipts"]],
                [1, 1],
            )
            self.assertEqual(
                [receipt["candidate_contribution_count"] for receipt in manifest["query_receipts"]],
                [1, 1],
            )
            self.assertTrue(all(receipt["executed"] for receipt in manifest["query_receipts"]))
            output_bytes = b"".join(
                path.read_bytes()
                for path in (root / "authorized-run").iterdir()
                if path.is_file()
            )
            self.assertNotIn(token.encode(), output_bytes)

    def test_filtered_only_results_wait_for_query_expansion(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            plan_dir = _publish_plan(root, exclude_patterns=["spam"])
            with patch.dict(os.environ, {"REDDIT_BEARER_TOKEN": "offline-token"}, clear=True):
                result = run_discovery(plan_dir, root / "filtered-run", oauth_adapter=_SpamAdapter())
            manifest = result.stage_manifest
            self.assertEqual(manifest["state"], "waiting_for_expand_query_plan")
            self.assertEqual(manifest["waiting_for"], "expand_query_plan")
            self.assertEqual(manifest["required_next_steps"], ["expand_query_plan"])
            self.assertEqual(manifest["counts"]["accepted_count"], 0)
            self.assertEqual(manifest["query_receipts"][0]["result_count"], 1)
            self.assertEqual(manifest["query_receipts"][0]["candidate_contribution_count"], 0)
            self.assertTrue((root / "filtered-run").is_dir())

    def test_adapter_contract_error_is_atomic_and_not_manual_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            plan_dir = _publish_plan(root, batch_id="oauth-error-01")
            adapter = _RecordingAdapter(invalid=True)
            output_dir = root / "invalid-adapter-run"
            with patch.dict(os.environ, {"REDDIT_BEARER_TOKEN": "offline-token"}, clear=True):
                with self.assertRaises(DiscoveryRunError):
                    run_discovery(plan_dir, output_dir, oauth_adapter=adapter)
            self.assertEqual(len(adapter.calls), 1)
            self.assertFalse(output_dir.exists())

    def test_later_query_failure_does_not_publish_partial_results(self) -> None:
        queries = [
            {
                "query": "site:reddit.com/r/bookkeeping first workflow",
                "sort": "relevance",
                "timeframe": "year",
                "limit": 1,
            },
            {
                "query": "site:reddit.com/r/bookkeeping second workflow",
                "sort": "relevance",
                "timeframe": "year",
                "limit": 1,
            },
        ]
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            plan_dir = _publish_plan(root, batch_id="oauth-failure-01", queries=queries)
            output_dir = root / "failure-run"
            adapter = _RecordingAdapter(fail_at=2)
            with patch.dict(os.environ, {"REDDIT_BEARER_TOKEN": "offline-token"}, clear=True):
                with self.assertRaises(DiscoveryRunError):
                    run_discovery(plan_dir, output_dir, oauth_adapter=adapter)
            self.assertEqual(len(adapter.calls), 2)
            self.assertFalse(output_dir.exists())


class _SpamAdapter:
    def discover(self, query_spec: dict[str, object], bearer_token: str) -> list[dict[str, object]]:
        return [
            {
                "title": "Spam offer",
                "url": "https://www.reddit.com/r/bookkeeping/comments/oauthspam/offer",
                "subreddit": "bookkeeping",
            }
        ]


if __name__ == "__main__":
    unittest.main()
