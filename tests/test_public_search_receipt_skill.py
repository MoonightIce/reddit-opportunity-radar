from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from src.reddit_radar.discovery_continue import (
    DiscoveryContinueError,
    continue_public_web_search,
)
from src.reddit_radar.discovery_plan import (
    _bytes_digest,
    build_discovery_plan,
    write_discovery_plan,
)
from src.reddit_radar.discovery_run import run_discovery


def _sources(*, query_count: int = 1) -> dict[str, object]:
    queries = [
        {
            "query": f"site:reddit.com/r/bookkeeping document workflow {index}",
            "sort": "relevance",
            "timeframe": "year",
            "limit": 1,
        }
        for index in range(query_count)
    ]
    return {
        "channels": ["public-web-search-receipt"],
        "subreddits": [{"name": "bookkeeping"}],
        "queries": queries,
        "manual_links": [],
        "exclude_patterns": [],
    }


def _public_stage(root: Path, *, query_count: int = 1) -> Path:
    plan_dir = root / "plan"
    plan = build_discovery_plan(
        _sources(query_count=query_count),
        batch_id="public-skill-01",
        channels=["public-web-search-receipt"],
    )
    write_discovery_plan(plan, plan_dir)
    run_discovery(plan_dir, root / "run")
    return root / "run"


def _receipt(run_dir: Path, *, results_by_query: dict[str, list[dict[str, object]]] | None = None) -> dict[str, object]:
    manifest = json.loads((run_dir / "stage-manifest.json").read_text(encoding="utf-8"))
    template = json.loads((run_dir / "public-web-search-template.json").read_text(encoding="utf-8"))
    result_map = results_by_query or {
        query["query_id"]: [
            {
                "source_record_id": f"public-skill-{index:03d}",
                "title": "Recurring client document workflow",
                "url": f"https://www.reddit.com/r/bookkeeping/comments/publicskill{index:03d}/workflow",
                "subreddit": "bookkeeping",
            }
        ]
        for index, query in enumerate(template["queries"], start=1)
    }
    return {
        "schema_version": "public_web_search_receipt_v1",
        "batch_id": manifest["batch_id"],
        "plan_digest": manifest["plan_digest"],
        "prior_stage_manifest_digest": manifest["manifest_digest"],
        "provider": "offline-approved-fixture",
        "actor": {"actor_type": "human", "actor_id": "offline-fixture"},
        "observed_at": "2026-09-01T00:00:00+00:00",
        "queries": [
            {"query_id": query["query_id"], "results": result_map[query["query_id"]]}
            for query in template["queries"]
        ],
    }


def _write_receipt(path: Path, receipt: dict[str, object]) -> bytes:
    data = (json.dumps(receipt, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")
    path.write_bytes(data)
    return data


class PublicSearchReceiptSkillForwardTest(unittest.TestCase):
    def test_run_waits_and_template_exactly_projects_plan_queries(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            run_dir = _public_stage(root, query_count=2)
            plan = json.loads((root / "plan" / "plan.json").read_text(encoding="utf-8"))
            manifest = json.loads((run_dir / "stage-manifest.json").read_text(encoding="utf-8"))
            template = json.loads((run_dir / "public-web-search-template.json").read_text(encoding="utf-8"))
            expected = [
                spec["query_id"]
                for spec in plan["query_specs"]
                if spec["channel"] == "public-web-search-receipt"
            ]
            self.assertEqual(manifest["state"], "waiting_for_source_receipt")
            self.assertEqual(manifest["waiting_for"], "source_receipt")
            self.assertEqual(manifest["required_next_steps"], ["source_receipt"])
            self.assertEqual([query["query_id"] for query in template["queries"]], expected)
            self.assertTrue(all(query["limit"] == 1 for query in template["queries"]))

    def test_valid_receipt_continue_preserves_bytes_and_stops_at_page_review(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            run_dir = _public_stage(root)
            receipt_path = root / "receipt.json"
            receipt_bytes = _write_receipt(receipt_path, _receipt(run_dir))
            output_dir = root / "continued"
            result = continue_public_web_search(run_dir, receipt_path, output_dir)
            manifest = result.stage_manifest
            self.assertEqual(manifest["state"], "waiting_for_page_review")
            self.assertEqual(manifest["required_next_steps"], ["page_review"])
            candidate = json.loads((output_dir / "candidates.json").read_text(encoding="utf-8"))[0]
            self.assertEqual(candidate["review_status"], "pending")
            self.assertEqual(candidate["access_status"], "unknown")
            self.assertEqual(
                (output_dir / "public-web-search-receipt.json").read_bytes(),
                receipt_bytes,
            )
            descriptor = manifest["input_artifacts"]["public-web-search-receipt.json"]
            self.assertEqual(descriptor["size"], len(receipt_bytes))
            self.assertEqual(descriptor["sha256"], _bytes_digest(receipt_bytes))

    def test_empty_receipt_preserves_query_expansion_obligation(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            run_dir = _public_stage(root)
            receipt_path = root / "empty-receipt.json"
            receipt = _receipt(run_dir)
            receipt["queries"][0]["results"] = []
            _write_receipt(receipt_path, receipt)
            result = continue_public_web_search(run_dir, receipt_path, root / "empty-continued")
            self.assertEqual(result.stage_manifest["state"], "waiting_for_expand_query_plan")
            self.assertEqual(result.stage_manifest["required_next_steps"], ["expand_query_plan"])
            self.assertEqual(result.stage_manifest["counts"]["accepted_count"], 0)

    def test_duplicate_canonical_url_is_deduped_with_complete_discovery_refs(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            run_dir = _public_stage(root, query_count=2)
            template = json.loads(
                (run_dir / "public-web-search-template.json").read_text(encoding="utf-8")
            )
            shared_url = (
                "https://www.reddit.com/r/bookkeeping/comments/publicskillshared/workflow"
            )
            results_by_query = {
                template["queries"][0]["query_id"]: [
                    {
                        "source_record_id": "public-skill-shared-a",
                        "title": "Recurring client document workflow",
                        "url": shared_url,
                        "subreddit": "bookkeeping",
                    }
                ],
                template["queries"][1]["query_id"]: [
                    {
                        "source_record_id": "public-skill-shared-b",
                        "title": "Recurring client document workflow",
                        "url": shared_url,
                        "subreddit": "bookkeeping",
                    }
                ],
            }
            receipt_path = root / "duplicate-url.json"
            _write_receipt(
                receipt_path,
                _receipt(run_dir, results_by_query=results_by_query),
            )

            output_dir = root / "continued"
            result = continue_public_web_search(run_dir, receipt_path, output_dir)
            manifest = result.stage_manifest
            self.assertEqual(manifest["counts"]["input_count"], 2)
            self.assertEqual(manifest["counts"]["accepted_count"], 1)
            self.assertEqual(manifest["counts"]["duplicate_count"], 1)
            self.assertEqual(manifest["counts"]["invalid_count"], 0)

            raw_records = [
                json.loads(line)
                for line in (output_dir / "raw-discovery.jsonl")
                .read_text(encoding="utf-8")
                .splitlines()
                if line.strip()
            ]
            self.assertEqual(
                {record["status"] for record in raw_records},
                {"accepted", "duplicate"},
            )
            self.assertEqual(
                sum(record["status"] == "duplicate" for record in raw_records),
                1,
            )
            candidate = json.loads(
                (output_dir / "candidates.json").read_text(encoding="utf-8")
            )[0]
            self.assertEqual(candidate["url"], shared_url)
            self.assertEqual(
                {ref["source_record_id"] for ref in candidate["discovery_refs"]},
                {"public-skill-shared-a", "public-skill-shared-b"},
            )
            self.assertEqual(
                {ref["query_id"] for ref in candidate["discovery_refs"]},
                {query["query_id"] for query in template["queries"]},
            )
            query_receipts = manifest["query_receipts"]
            self.assertEqual(
                [receipt["candidate_contribution_count"] for receipt in query_receipts],
                [1, 0],
            )

    def test_unplanned_and_limit_plus_one_receipts_publish_nothing(self) -> None:
        for case in ("unplanned", "limit"):
            with self.subTest(case=case), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                run_dir = _public_stage(root)
                receipt = _receipt(run_dir)
                if case == "unplanned":
                    receipt["queries"][0]["query_id"] = "q_" + "0" * 64
                else:
                    result = dict(receipt["queries"][0]["results"][0])
                    result["source_record_id"] = "public-skill-002"
                    result["url"] = "https://www.reddit.com/r/bookkeeping/comments/publicskill002/workflow"
                    receipt["queries"][0]["results"].append(result)
                receipt_path = root / f"{case}.json"
                _write_receipt(receipt_path, receipt)
                output_dir = root / "rejected"
                with self.assertRaises(DiscoveryContinueError):
                    continue_public_web_search(run_dir, receipt_path, output_dir)
                self.assertFalse(output_dir.exists())

    def test_invalid_url_prior_tamper_and_duplicate_keys_publish_nothing(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            run_dir = _public_stage(root)
            receipt = _receipt(run_dir)
            invalid = dict(receipt)
            invalid["queries"] = [dict(receipt["queries"][0])]
            invalid["queries"][0]["results"] = [dict(receipt["queries"][0]["results"][0])]
            invalid["queries"][0]["results"][0]["url"] = "https://example.com/not-reddit"
            invalid_path = root / "invalid.json"
            _write_receipt(invalid_path, invalid)
            with self.assertRaises(DiscoveryContinueError):
                continue_public_web_search(run_dir, invalid_path, root / "invalid-output")
            self.assertFalse((root / "invalid-output").exists())

            tampered = run_dir / "public-web-search-template.json"
            tampered.write_bytes(tampered.read_bytes() + b"tamper")
            normal_path = root / "normal.json"
            _write_receipt(normal_path, receipt)
            with self.assertRaises(DiscoveryContinueError):
                continue_public_web_search(run_dir, normal_path, root / "tamper-output")
            self.assertFalse((root / "tamper-output").exists())

    def test_duplicate_top_level_and_nested_receipt_keys_are_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            run_dir = _public_stage(root)
            manifest = json.loads((run_dir / "stage-manifest.json").read_text(encoding="utf-8"))
            query_id = json.loads((run_dir / "public-web-search-template.json").read_text(encoding="utf-8"))["queries"][0]["query_id"]
            prefix = (
                '{"schema_version":"public_web_search_receipt_v1",'
                f'"batch_id":"{manifest["batch_id"]}",'
                f'"plan_digest":"{manifest["plan_digest"]}",'
                f'"prior_stage_manifest_digest":"{manifest["manifest_digest"]}",'
            )
            suffix = (
                f'"observed_at":"2026-09-01T00:00:00+00:00",'
                f'"queries":[{{"query_id":"{query_id}","results":[]}}]}}\n'
            )
            cases = {
                "top-level": prefix + '"provider":"one","provider":"two",' + '"actor":{"actor_type":"human","actor_id":"fixture"},' + suffix,
                "actor": prefix + '"provider":"one",' + '"actor":{"actor_type":"human","actor_id":"one","actor_id":"two"},' + suffix,
            }
            for name, raw in cases.items():
                with self.subTest(name=name):
                    receipt_path = root / f"{name}.json"
                    receipt_path.write_text(raw, encoding="utf-8")
                    output_dir = root / f"{name}-output"
                    with self.assertRaises(DiscoveryContinueError):
                        continue_public_web_search(run_dir, receipt_path, output_dir)
                    self.assertFalse(output_dir.exists())

    def test_existing_output_and_nested_symlink_are_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            run_dir = _public_stage(root)
            receipt_path = root / "receipt.json"
            _write_receipt(receipt_path, _receipt(run_dir))
            output_dir = root / "continued"
            continue_public_web_search(run_dir, receipt_path, output_dir)
            with self.assertRaises(DiscoveryContinueError):
                continue_public_web_search(run_dir, receipt_path, output_dir)

            real = root / "real" / "child"
            real.mkdir(parents=True)
            link = root / "link"
            link.symlink_to(root / "real", target_is_directory=True)
            with self.assertRaises(DiscoveryContinueError):
                continue_public_web_search(run_dir, receipt_path, link / "child" / "next")
            self.assertFalse((real / "child" / "next").exists())


if __name__ == "__main__":
    unittest.main()
