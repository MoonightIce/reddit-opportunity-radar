from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src.reddit_radar.discovery_continue import (
    DiscoveryContinueError,
    continue_public_web_search,
)
from src.reddit_radar.discovery_plan import (
    _bytes_digest,
    _digest,
    build_discovery_plan,
    write_discovery_plan,
)
from src.reddit_radar.discovery_public import public_template_projection_digest
from src.reddit_radar.discovery_run import run_discovery


ROOT = Path(__file__).resolve().parents[1]


def _sources(*, queries: list[str] | None = None, exclude_patterns: list[str] | None = None, manual_links: list[dict] | None = None) -> dict:
    return {
        "subreddits": [{"name": "bookkeeping"}],
        "queries": queries or ["site:reddit.com/r/bookkeeping client documents"],
        "exclude_patterns": exclude_patterns or [],
        "manual_links": manual_links or [],
    }


def _publish_plan(
    root: Path,
    *,
    channels: list[str] | None = None,
    queries: list[str] | None = None,
    exclude_patterns: list[str] | None = None,
    manual_links: list[dict] | None = None,
) -> Path:
    plan_dir = root / "plan"
    plan = build_discovery_plan(
        _sources(
            queries=queries,
            exclude_patterns=exclude_patterns,
            manual_links=manual_links,
        ),
        batch_id="batch-public-01",
        channels=channels or ["public-web-search-receipt"],
    )
    write_discovery_plan(plan, plan_dir)
    return plan_dir


def _run_public(plan_dir: Path, root: Path) -> tuple[Path, dict]:
    result = run_discovery(plan_dir, root / "run")
    return result.output_dir, result.stage_manifest


def _result(source_record_id: str = "provider-result-1", *, title: str = "Recurring document reminders") -> dict:
    return {
        "source_record_id": source_record_id,
        "title": title,
        "url": "https://www.reddit.com/r/bookkeeping/comments/abc123/document-reminders",
        "subreddit": "bookkeeping",
    }


def _receipt(run_dir: Path, *, results: list[dict] | None = None, queries: list[dict] | None = None) -> Path:
    manifest = json.loads((run_dir / "stage-manifest.json").read_text(encoding="utf-8"))
    template = json.loads(
        (run_dir / "public-web-search-template.json").read_text(encoding="utf-8")
    )
    receipt_queries = queries
    if receipt_queries is None:
        receipt_queries = [
            {
                "query_id": query["query_id"],
                "results": results if results is not None else [_result()],
            }
            for query in template["queries"]
        ]
    receipt = {
        "schema_version": "public_web_search_receipt_v1",
        "batch_id": manifest["batch_id"],
        "plan_digest": manifest["plan_digest"],
        "prior_stage_manifest_digest": manifest["manifest_digest"],
        "provider": "manual-browser-or-approved-tool",
        "actor": {"actor_type": "human", "actor_id": "local-owner"},
        "observed_at": "2026-08-31T12:00:00+08:00",
        "queries": receipt_queries,
    }
    path = run_dir.parent / "receipt.json"
    path.write_text(json.dumps(receipt, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path


def _resign_public_manifest(run_dir: Path, mutate) -> None:
    manifest_path = run_dir / "stage-manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    mutate(manifest)
    template_path = run_dir / "public-web-search-template.json"
    template = json.loads(template_path.read_text(encoding="utf-8"))
    template["prior_stage_projection_digest"] = public_template_projection_digest(manifest)
    template_bytes = (
        json.dumps(template, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    ).encode("utf-8")
    template_path.write_bytes(template_bytes)
    descriptor = {
        "path": "public-web-search-template.json",
        "mime": "application/json",
        "size": len(template_bytes),
        "sha256": _bytes_digest(template_bytes),
    }
    manifest["artifacts"]["public-web-search-template.json"] = descriptor
    manifest["output_artifacts"]["public-web-search-template.json"] = descriptor
    manifest["template_binding"]["sha256"] = template["prior_stage_projection_digest"]
    manifest["manifest_digest"] = _digest(
        {key: value for key, value in manifest.items() if key != "manifest_digest"}
    )
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


class DiscoveryContinueTest(unittest.TestCase):
    def test_public_run_publishes_template_with_independent_projection_digest(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            plan_dir = _publish_plan(root)
            run_dir, manifest = _run_public(plan_dir, root)

            self.assertEqual(manifest["state"], "waiting_for_source_receipt")
            self.assertEqual(manifest["waiting_for"], "source_receipt")
            self.assertIn("public-web-search-template.json", manifest["files"])
            template = json.loads(
                (run_dir / "public-web-search-template.json").read_text(encoding="utf-8")
            )
            self.assertEqual(template["schema_version"], "public_web_search_template_v1")
            self.assertEqual(template["batch_id"], manifest["batch_id"])
            self.assertEqual(template["plan_digest"], manifest["plan_digest"])
            self.assertEqual(
                template["prior_stage_projection_digest"],
                public_template_projection_digest(manifest),
            )
            descriptor = manifest["artifacts"]["public-web-search-template.json"]
            data = (run_dir / descriptor["path"]).read_bytes()
            self.assertEqual(descriptor["size"], len(data))
            self.assertEqual(descriptor["sha256"], _bytes_digest(data))
            digest_input = dict(manifest)
            digest_input.pop("manifest_digest")
            self.assertEqual(manifest["manifest_digest"], _digest(digest_input))

    def test_happy_continue_merges_candidates_and_preserves_lineage(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            plan_dir = _publish_plan(root)
            run_dir, prior_manifest = _run_public(plan_dir, root)
            receipt_path = _receipt(run_dir)

            result = continue_public_web_search(run_dir, receipt_path, root / "continued")
            manifest = result.stage_manifest
            self.assertEqual(manifest["state"], "waiting_for_page_review")
            self.assertEqual(manifest["waiting_for"], "page_review")
            self.assertEqual(manifest["prior_stage"]["manifest_digest"], prior_manifest["manifest_digest"])
            candidate = json.loads((result.output_dir / "candidates.json").read_text())[0]
            self.assertEqual(candidate["batch_id"], "batch-public-01")
            self.assertEqual(candidate["review_status"], "pending")
            self.assertEqual(candidate["access_status"], "unknown")
            self.assertEqual(candidate["channel"], "public-web-search-receipt")
            self.assertEqual(candidate["original_query"], "site:reddit.com/r/bookkeeping client documents")
            self.assertEqual(candidate["discovery_refs"][0]["channel"], "public-web-search-receipt")
            self.assertEqual(candidate["discovery_refs"][0]["batch_id"], "batch-public-01")
            self.assertEqual(manifest["query_receipts"][0]["result_count"], 1)
            self.assertEqual(manifest["query_receipts"][0]["candidate_contribution_count"], 1)
            self.assertEqual(manifest["query_receipts"][0]["accepted_count"], 1)
            receipt_descriptor = manifest["input_artifacts"]["public-web-search-receipt.json"]
            receipt_bytes = (result.output_dir / receipt_descriptor["path"]).read_bytes()
            self.assertEqual(receipt_descriptor["mime"], "application/json")
            self.assertEqual(receipt_descriptor["size"], len(receipt_bytes))
            self.assertEqual(receipt_descriptor["sha256"], _bytes_digest(receipt_bytes))
            self.assertEqual(
                receipt_descriptor,
                manifest["artifacts"]["public-web-search-receipt.json"],
            )
            self.assertEqual(
                receipt_bytes,
                receipt_path.read_bytes(),
            )
            self.assertIn("public-web-search-receipt.json", manifest["files"])
            for name, descriptor in manifest["artifacts"].items():
                data = (result.output_dir / descriptor["path"]).read_bytes()
                self.assertEqual(descriptor["size"], len(data))
                self.assertEqual(descriptor["sha256"], _bytes_digest(data))

    def test_receipt_must_cover_exact_pending_queries(self) -> None:
        cases = {
            "missing": lambda template: template["queries"][1:],
            "extra": lambda template: [
                {"query_id": "q_" + "0" * 64, "results": []},
                *[
                    {"query_id": query["query_id"], "results": []}
                    for query in template["queries"]
                ],
            ],
            "duplicate": lambda template: [
                {"query_id": template["queries"][0]["query_id"], "results": []},
                {"query_id": template["queries"][0]["query_id"], "results": []},
            ],
        }
        for name, make_queries in cases.items():
            with self.subTest(name=name), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                plan_dir = _publish_plan(
                    root,
                    queries=[
                        "site:reddit.com/r/bookkeeping client documents",
                        "site:reddit.com/r/bookkeeping receipt reminders",
                    ],
                )
                run_dir, _ = _run_public(plan_dir, root)
                template = json.loads(
                    (run_dir / "public-web-search-template.json").read_text()
                )
                receipt = _receipt(
                    run_dir,
                    queries=make_queries(template),
                )
                with self.assertRaises(DiscoveryContinueError):
                    continue_public_web_search(run_dir, receipt, root / "continued")
                self.assertFalse((root / "continued").exists())

    def test_receipt_results_respect_query_spec_limit_boundaries(self) -> None:
        for result_count, should_pass in ((0, True), (10, True), (11, False)):
            with self.subTest(result_count=result_count), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                plan_dir = _publish_plan(root)
                run_dir, _ = _run_public(plan_dir, root)
                results = [
                    _result(
                        source_record_id=f"provider-result-{index}",
                        title=f"Recurring document reminder {index}",
                    )
                    | {
                        "url": f"https://www.reddit.com/r/bookkeeping/comments/limit{index}/document-reminders"
                    }
                    for index in range(result_count)
                ]
                receipt_path = _receipt(run_dir, results=results)
                if should_pass:
                    result = continue_public_web_search(run_dir, receipt_path, root / "continued")
                    self.assertEqual(
                        result.stage_manifest["query_receipts"][0]["result_count"],
                        result_count,
                    )
                else:
                    with self.assertRaises(DiscoveryContinueError):
                        continue_public_web_search(run_dir, receipt_path, root / "continued")
                    self.assertFalse((root / "continued").exists())

    def test_receipt_binding_and_prior_artifact_tamper_fail_closed(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            plan_dir = _publish_plan(root)
            run_dir, _ = _run_public(plan_dir, root)
            receipt_path = _receipt(run_dir)
            stage_path = run_dir / "stage-manifest.json"
            tampered = json.loads(stage_path.read_text(encoding="utf-8"))
            tampered["state"] = "tampered"
            stage_path.write_text(json.dumps(tampered) + "\n", encoding="utf-8")

            with self.assertRaises(DiscoveryContinueError):
                continue_public_web_search(run_dir, receipt_path, root / "continued")
            self.assertFalse((root / "continued").exists())

    def test_each_prior_output_artifact_is_rehashed_before_continue(self) -> None:
        for filename in ("raw-discovery.jsonl", "candidates.json", "public-web-search-template.json"):
            with self.subTest(filename=filename), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                plan_dir = _publish_plan(root)
                run_dir, _ = _run_public(plan_dir, root)
                receipt_path = _receipt(run_dir)
                artifact_path = run_dir / filename
                artifact_path.write_bytes(artifact_path.read_bytes() + b"tamper")

                with self.assertRaises(DiscoveryContinueError):
                    continue_public_web_search(run_dir, receipt_path, root / "continued")
                self.assertFalse((root / "continued").exists())

    def test_receipt_batch_plan_and_prior_digest_bindings_are_required(self) -> None:
        for field, value in (
            ("batch_id", "wrong-batch"),
            ("plan_digest", "sha256:" + "0" * 64),
            ("prior_stage_manifest_digest", "sha256:" + "1" * 64),
        ):
            with self.subTest(field=field), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                plan_dir = _publish_plan(root)
                run_dir, _ = _run_public(plan_dir, root)
                receipt_path = _receipt(run_dir)
                receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
                receipt[field] = value
                receipt_path.write_text(
                    json.dumps(receipt, ensure_ascii=False, indent=2) + "\n",
                    encoding="utf-8",
                )

                with self.assertRaises(DiscoveryContinueError):
                    continue_public_web_search(run_dir, receipt_path, root / "continued")
                self.assertFalse((root / "continued").exists())

    def test_receipt_source_record_id_cannot_replay_prior_raw_record(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            plan_dir = _publish_plan(
                root,
                channels=["manual-import", "public-web-search-receipt"],
                manual_links=[
                    {
                        "url": _result()["url"],
                        "title": "Manual document reminder",
                        "original_query": "client documents",
                    }
                ],
            )
            run_dir, _ = _run_public(plan_dir, root)
            receipt_path = _receipt(
                run_dir,
                results=[_result(source_record_id="plan-manual-link-001")],
            )

            with self.assertRaises(DiscoveryContinueError):
                continue_public_web_search(run_dir, receipt_path, root / "continued")
            self.assertFalse((root / "continued").exists())

    def test_resigned_prior_obligation_relationships_fail_closed(self) -> None:
        mutations = {
            "credentials": lambda manifest: manifest["credentials"].update(status="available"),
            "channel": lambda manifest: next(
                item for item in manifest["channels"] if item["channel"] == "reddit-oauth-search"
            ).update(status="completed_empty", waiting_for="expand_query_plan", executed=True),
            "query_receipt": lambda manifest: manifest["query_receipts"][0].update(
                status="completed_empty", executed=True, effective_limit=10
            ),
            "required_next_steps": lambda manifest: manifest.update(
                required_next_steps=["source_receipt", "expand_query_plan"]
            ),
        }
        for name, mutate in mutations.items():
            with self.subTest(name=name), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                plan_dir = _publish_plan(
                    root,
                    channels=["reddit-oauth-search", "public-web-search-receipt"],
                )
                with patch.dict(os.environ, {}, clear=True):
                    run_dir, _ = _run_public(plan_dir, root)
                receipt_path = _receipt(run_dir)
                _resign_public_manifest(run_dir, mutate)

                with self.assertRaises(DiscoveryContinueError):
                    continue_public_web_search(run_dir, receipt_path, root / "continued")
                self.assertFalse((root / "continued").exists())

    def test_invalid_result_url_subreddit_and_type_fail_as_one_batch(self) -> None:
        invalid_results = (
            _result(title=""),
            _result() | {"url": "https://example.com/not-reddit"},
            _result() | {"subreddit": "freelance"},
            _result() | {"score": -1},
            _result() | {"comments": True},
            _result() | {"source_record_id": ["not", "string"]},
        )
        for index, invalid in enumerate(invalid_results):
            with self.subTest(index=index), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                plan_dir = _publish_plan(root)
                run_dir, _ = _run_public(plan_dir, root)
                receipt_path = _receipt(run_dir, results=[invalid])
                with self.assertRaises(DiscoveryContinueError):
                    continue_public_web_search(run_dir, receipt_path, root / "continued")
                self.assertFalse((root / "continued").exists())

    def test_empty_and_exclude_only_results_wait_for_query_expansion(self) -> None:
        for name, results, exclude_patterns in (
            ("empty", [], []),
            ("excluded", [_result(title="spam offer")], ["spam"]),
        ):
            with self.subTest(name=name), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                plan_dir = _publish_plan(root, exclude_patterns=exclude_patterns)
                run_dir, _ = _run_public(plan_dir, root)
                receipt_path = _receipt(run_dir, results=results)
                result = continue_public_web_search(run_dir, receipt_path, root / "continued")
                self.assertEqual(result.stage_manifest["state"], "waiting_for_expand_query_plan")
                self.assertEqual(result.stage_manifest["required_next_steps"], ["expand_query_plan"])
                self.assertEqual(result.stage_manifest["counts"]["accepted_count"], 0)

    def test_cross_stage_duplicate_preserves_both_discovery_refs(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            plan_dir = _publish_plan(
                root,
                channels=["manual-import", "public-web-search-receipt"],
                manual_links=[
                    {
                        "url": _result()["url"],
                        "title": "Manual document reminder",
                        "original_query": "client documents",
                    }
                ],
            )
            run_dir, _ = _run_public(plan_dir, root)
            receipt_path = _receipt(run_dir)
            result = continue_public_web_search(run_dir, receipt_path, root / "continued")
            candidate = json.loads((result.output_dir / "candidates.json").read_text())[0]
            self.assertEqual(len(candidate["discovery_refs"]), 2)
            self.assertEqual(
                {ref["origin"] for ref in candidate["discovery_refs"]},
                {"plan.manual_link", "public_web_search_receipt"},
            )
            channels = {item["channel"]: item for item in result.stage_manifest["channels"]}
            self.assertEqual(channels["manual-import"]["accepted_count"], 1)
            self.assertEqual(channels["public-web-search-receipt"]["accepted_count"], 0)

    def test_repeated_output_and_nested_symlink_are_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            plan_dir = _publish_plan(root)
            run_dir, _ = _run_public(plan_dir, root)
            receipt_path = _receipt(run_dir)
            output = root / "continued"
            continue_public_web_search(run_dir, receipt_path, output)
            with self.assertRaises(DiscoveryContinueError):
                continue_public_web_search(run_dir, receipt_path, output)

            real_child = root / "real" / "child"
            real_child.mkdir(parents=True)
            link = root / "link"
            link.symlink_to(root / "real", target_is_directory=True)
            with self.assertRaises(DiscoveryContinueError):
                continue_public_web_search(run_dir, receipt_path, link / "child" / "continued")
            self.assertFalse((real_child / "continued").exists())

    def test_cli_continue_happy_and_failure_paths_are_offline(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            plan_dir = _publish_plan(root)
            run_dir, _ = _run_public(plan_dir, root)
            receipt_path = _receipt(run_dir)
            output = root / "continued"
            command = [
                sys.executable,
                "-m",
                "src.reddit_radar.cli",
                "discover",
                "continue",
                "--run-dir",
                str(run_dir),
                "--receipt-kind",
                "public-web-search",
                "--receipt",
                str(receipt_path),
                "--output-dir",
                str(output),
            ]
            completed = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, check=False)
            self.assertEqual(completed.returncode, 0, completed.stderr)
            self.assertIn("waiting_for_page_review", completed.stdout)
            self.assertTrue((output / "stage-manifest.json").exists())

            failed_command = list(command)
            failed_command[failed_command.index("public-web-search")] = "page-review"
            failed = subprocess.run(
                failed_command,
                cwd=ROOT,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertNotEqual(failed.returncode, 0)
            self.assertIn("discover continue failed", failed.stderr)


if __name__ == "__main__":
    unittest.main()
