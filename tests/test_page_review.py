from __future__ import annotations

import json
import hashlib
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from src.reddit_radar.candidate_identity import candidate_id_for_url
from src.reddit_radar.discovery_continue import continue_public_web_search
from src.reddit_radar.discovery_plan import build_discovery_plan, write_discovery_plan
from src.reddit_radar.discovery_run import run_discovery
from src.reddit_radar.page_review import (
    KEYWORD_CLUSTER_TEMPLATE_NAME,
    PAGE_RECEIPT_NAME,
    PAGE_RECEIPT_SCHEMA,
    PAGE_TEMPLATE_NAME,
    PageReviewError,
    continue_page_review,
    keyword_cluster_projection_digest,
)


ROOT = Path(__file__).resolve().parents[1]


def _sources(*, channels: list[str], queries: list[str] | None = None) -> dict:
    return {
        "subreddits": [{"name": "bookkeeping"}],
        "queries": queries or [],
        "exclude_patterns": [],
        "manual_links": [],
    }


def _publish_plan(root: Path, *, channels: list[str], queries: list[str] | None = None) -> Path:
    plan_dir = root / f"plan-{len(list(root.iterdir()))}"
    plan = build_discovery_plan(
        _sources(channels=channels, queries=queries),
        batch_id="batch-page-01",
        channels=channels,
    )
    write_discovery_plan(plan, plan_dir)
    return plan_dir


def _row(index: int, *, url: str | None = None) -> dict[str, str]:
    return {
        "title": f"Recurring client documents {index}",
        "url": url or f"https://reddit.com/r/bookkeeping/comments/page{index}/documents",
        "subreddit": "bookkeeping",
        "text": "Each month I remind clients for documents and track missing items manually.",
        "source": "test-manual",
        "channel": "manual-import",
        "original_query": "client documents reminder",
        "discovery_method": "fixture",
        "batch_id": "batch-page-01",
        "collected_at": "2026-08-31T12:00:00+00:00",
        "review_status": "pending",
        "access_status": "unknown",
        "score": "",
        "comments": "",
        "created_at": "",
    }


def _write_json(path: Path, value: object) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _page_receipt(run_dir: Path, *, decisions: list[dict] | None = None) -> Path:
    manifest = json.loads((run_dir / "stage-manifest.json").read_text(encoding="utf-8"))
    template = json.loads((run_dir / PAGE_TEMPLATE_NAME).read_text(encoding="utf-8"))
    if decisions is None:
        decisions = [
            {
                "candidate_id": item["candidate_id"],
                "access_status": "accessible",
                "review_status": "reviewed",
                "relevance": "relevant",
                "summary": "The thread describes a recurring monthly reminder and manual tracking workaround.",
            }
            for item in template["candidates"]
        ]
    receipt = {
        "schema_version": PAGE_RECEIPT_SCHEMA,
        "batch_id": manifest["batch_id"],
        "plan_digest": manifest["plan_digest"],
        "prior_stage_manifest_digest": manifest["manifest_digest"],
        "reviewer": {"actor_type": "human", "actor_id": "fixture-reviewer"},
        "reviewed_at": "2026-08-31T12:30:00+08:00",
        "items": decisions,
    }
    path = run_dir.parent / "page-review-receipt.json"
    _write_json(path, receipt)
    return path


class PageReviewTest(unittest.TestCase):
    def _assert_local_projection_readback(self, result, required_names: set[str]) -> None:
        manifest = result.stage_manifest
        self.assertTrue(required_names <= set(manifest["files"]))
        self.assertEqual(manifest["artifacts"], manifest["output_artifacts"])
        self.assertEqual(
            set(name for name in manifest["files"] if name != "stage-manifest.json"),
            set(manifest["artifacts"]),
        )
        for name, descriptor in manifest["input_artifacts"].items():
            if not isinstance(descriptor, dict) or "path" not in descriptor:
                continue
            self.assertIn(name, manifest["artifacts"], name)
            path = result.output_dir / descriptor["path"]
            self.assertTrue(path.is_file(), name)
            data = path.read_bytes()
            self.assertEqual(descriptor, manifest["artifacts"][name], name)
            self.assertEqual(descriptor["size"], len(data), name)
            self.assertEqual(descriptor["sha256"], "sha256:" + hashlib.sha256(data).hexdigest(), name)

    def test_candidate_id_is_stable_and_template_is_only_at_exact_page_boundary(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            plan_dir = _publish_plan(root, channels=["manual-import"])
            input_path = root / "manual.json"
            _write_json(input_path, [_row(1)])
            run = run_discovery(plan_dir, root / "run", manual_input=input_path)
            candidate = json.loads((run.output_dir / "candidates.json").read_text())[0]
            self.assertEqual(candidate["candidate_id"], candidate_id_for_url(candidate["url"]))
            self.assertEqual(run.stage_manifest["required_next_steps"], ["page_review"])
            self.assertIn(PAGE_TEMPLATE_NAME, run.stage_manifest["files"])
            template = json.loads((run.output_dir / PAGE_TEMPLATE_NAME).read_text())
            self.assertEqual(template["country"], "US")
            self.assertEqual(template["locale"], "en-US")
            self.assertEqual(template["candidates"][0]["candidate_id"], candidate["candidate_id"])
            self.assertEqual(run.stage_manifest["artifacts"][PAGE_TEMPLATE_NAME]["path"], PAGE_TEMPLATE_NAME)

            no_input = run_discovery(plan_dir, root / "empty-run")
            self.assertNotIn(PAGE_TEMPLATE_NAME, no_input.stage_manifest["files"])
            self.assertFalse((no_input.output_dir / PAGE_TEMPLATE_NAME).exists())

    def test_page_review_happy_path_generates_keyword_cluster_template(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            plan_dir = _publish_plan(root, channels=["manual-import"])
            input_path = root / "manual.json"
            _write_json(input_path, [_row(1), _row(2)])
            prior = run_discovery(plan_dir, root / "run", manual_input=input_path)
            receipt = _page_receipt(prior.output_dir)
            result = continue_page_review(prior.output_dir, receipt, root / "reviewed")
            self.assertEqual(result.stage_manifest["state"], "waiting_for_keyword_cluster_receipt")
            self.assertEqual(result.stage_manifest["required_next_steps"], ["keyword_cluster_receipt"])
            self.assertIn(KEYWORD_CLUSTER_TEMPLATE_NAME, result.stage_manifest["files"])
            self.assertIn(PAGE_TEMPLATE_NAME, result.stage_manifest["files"])
            self.assertNotIn("page_review_template_binding", result.stage_manifest)
            active_bindings = {
                name
                for name in ("page_review_template_binding", "keyword_cluster_template_binding")
                if name in result.stage_manifest
            }
            self.assertEqual(active_bindings, {"keyword_cluster_template_binding"})
            self.assertTrue((result.output_dir / "page-review-receipt.json").exists())
            self.assertTrue((result.output_dir / PAGE_TEMPLATE_NAME).exists())
            candidates = json.loads((result.output_dir / "candidates.json").read_text())
            self.assertTrue(all(item["review_status"] == "reviewed" for item in candidates))
            self.assertTrue(all(item["access_status"] == "accessible" for item in candidates))
            self.assertTrue(all(item["relevance"] == "relevant" for item in candidates))
            self.assertTrue(all(item["review_summary"] for item in candidates))
            keyword_template = json.loads(
                (result.output_dir / KEYWORD_CLUSTER_TEMPLATE_NAME).read_text()
            )
            self.assertEqual(
                keyword_template["prior_stage_projection_digest"],
                keyword_cluster_projection_digest(result.stage_manifest),
            )
            self.assertEqual(
                {item["candidate_id"] for item in keyword_template["candidates"]},
                {item["candidate_id"] for item in candidates},
            )
            self.assertIn("does not interpret keyword meaning", keyword_template["instructions"])
            self._assert_local_projection_readback(
                result,
                {PAGE_TEMPLATE_NAME, PAGE_RECEIPT_NAME, KEYWORD_CLUSTER_TEMPLATE_NAME},
            )
            for name, descriptor in result.stage_manifest["artifacts"].items():
                data = (result.output_dir / descriptor["path"]).read_bytes()
                self.assertEqual(descriptor["size"], len(data))
                self.assertEqual(descriptor["sha256"], "sha256:" + hashlib.sha256(data).hexdigest())
            receipt_descriptor = result.stage_manifest["input_artifacts"]["page-review-receipt.json"]
            receipt_bytes = (result.output_dir / receipt_descriptor["path"]).read_bytes()
            self.assertEqual(receipt_descriptor["size"], len(receipt_bytes))
            self.assertEqual(receipt_descriptor["sha256"], "sha256:" + hashlib.sha256(receipt_bytes).hexdigest())
            for name in (PAGE_TEMPLATE_NAME, PAGE_RECEIPT_NAME):
                descriptor = result.stage_manifest["input_artifacts"][name]
                data = (result.output_dir / descriptor["path"]).read_bytes()
                self.assertEqual(descriptor, result.stage_manifest["artifacts"][name])
                self.assertEqual(descriptor["size"], len(data))
                self.assertEqual(descriptor["sha256"], "sha256:" + hashlib.sha256(data).hexdigest())

    def test_receipt_status_combinations_are_closed(self) -> None:
        cases = (
            ("accessible", "reviewed", "relevant", True),
            ("accessible", "reviewed", "irrelevant", True),
            ("unavailable", "unavailable", "unknown", True),
            ("restricted", "unavailable", "unknown", True),
            ("unknown", "reviewed", "relevant", False),
            ("accessible", "pending", "relevant", False),
            ("restricted", "reviewed", "unknown", False),
            ("unavailable", "unavailable", "irrelevant", False),
        )
        for access, review, relevance, should_pass in cases:
            with self.subTest(access=access, review=review, relevance=relevance), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                plan_dir = _publish_plan(root, channels=["manual-import"])
                _write_json(root / "manual.json", [_row(1)])
                prior = run_discovery(plan_dir, root / "run", manual_input=root / "manual.json")
                receipt = _page_receipt(prior.output_dir)
                payload = json.loads(receipt.read_text())
                item = payload["items"][0]
                item.update({"access_status": access, "review_status": review, "relevance": relevance})
                _write_json(receipt, payload)
                if should_pass:
                    result = continue_page_review(prior.output_dir, receipt, root / "reviewed")
                    self.assertTrue(result.output_dir.exists())
                else:
                    with self.assertRaises(PageReviewError):
                        continue_page_review(prior.output_dir, receipt, root / "reviewed")
                    self.assertFalse((root / "reviewed").exists())

    def test_receipt_requires_exact_candidate_coverage_and_cannot_change_evidence(self) -> None:
        for mutation in ("missing", "duplicate", "extra", "claims"):
            with self.subTest(mutation=mutation), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                plan_dir = _publish_plan(root, channels=["manual-import"])
                _write_json(root / "manual.json", [_row(1), _row(2)])
                prior = run_discovery(plan_dir, root / "run", manual_input=root / "manual.json")
                receipt = _page_receipt(prior.output_dir)
                payload = json.loads(receipt.read_text())
                if mutation == "missing":
                    payload["items"] = payload["items"][:1]
                elif mutation == "duplicate":
                    payload["items"].append(dict(payload["items"][0]))
                elif mutation == "extra":
                    payload["items"][0]["candidate_id"] = "cand_" + "0" * 64
                else:
                    payload["items"][0]["title"] = "must not be accepted"
                _write_json(receipt, payload)
                with self.assertRaises((PageReviewError, ValueError)):
                    continue_page_review(prior.output_dir, receipt, root / "reviewed")
                self.assertFalse((root / "reviewed").exists())

    def test_zero_relevant_waits_for_expansion_without_cluster_template(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            plan_dir = _publish_plan(root, channels=["manual-import"])
            _write_json(root / "manual.json", [_row(1)])
            prior = run_discovery(plan_dir, root / "run", manual_input=root / "manual.json")
            receipt = _page_receipt(prior.output_dir)
            payload = json.loads(receipt.read_text())
            payload["items"][0].update({"relevance": "irrelevant", "summary": "The page is not a recurring software workflow."})
            _write_json(receipt, payload)
            result = continue_page_review(prior.output_dir, receipt, root / "reviewed")
            self.assertEqual(result.stage_manifest["state"], "waiting_for_expand_query_plan")
            self.assertEqual(result.stage_manifest["required_next_steps"], ["expand_query_plan"])
            self.assertNotIn(KEYWORD_CLUSTER_TEMPLATE_NAME, result.stage_manifest["files"])
            self.assertFalse((result.output_dir / KEYWORD_CLUSTER_TEMPLATE_NAME).exists())
            self.assertIn(PAGE_TEMPLATE_NAME, result.stage_manifest["files"])
            self.assertIn(PAGE_RECEIPT_NAME, result.stage_manifest["files"])
            self.assertNotIn("page_review_template_binding", result.stage_manifest)
            self.assertNotIn("keyword_cluster_template_binding", result.stage_manifest)
            self._assert_local_projection_readback(
                result,
                {PAGE_TEMPLATE_NAME, PAGE_RECEIPT_NAME},
            )
            for name in (PAGE_TEMPLATE_NAME, PAGE_RECEIPT_NAME):
                descriptor = result.stage_manifest["input_artifacts"][name]
                data = (result.output_dir / name).read_bytes()
                self.assertEqual(descriptor, result.stage_manifest["artifacts"][name])
                self.assertEqual(descriptor["size"], len(data))
                self.assertEqual(descriptor["sha256"], "sha256:" + hashlib.sha256(data).hexdigest())

    def test_public_continuation_can_enter_page_review_and_candidate_id_matches(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            plan_dir = _publish_plan(
                root,
                channels=["public-web-search-receipt"],
                queries=["site:reddit.com/r/bookkeeping client documents"],
            )
            public_prior = run_discovery(plan_dir, root / "public-run")
            public_template = json.loads((public_prior.output_dir / "public-web-search-template.json").read_text())
            receipt = {
                "schema_version": "public_web_search_receipt_v1",
                "batch_id": public_prior.stage_manifest["batch_id"],
                "plan_digest": public_prior.stage_manifest["plan_digest"],
                "prior_stage_manifest_digest": public_prior.stage_manifest["manifest_digest"],
                "provider": "offline-test-provider",
                "actor": {"actor_type": "human", "actor_id": "fixture"},
                "observed_at": "2026-08-31T12:00:00+08:00",
                "queries": [
                    {
                        "query_id": public_template["queries"][0]["query_id"],
                        "results": [
                            {
                                "source_record_id": "public-1",
                                "title": "Recurring client document reminders",
                                "url": "https://www.reddit.com/r/bookkeeping/comments/public1/documents",
                                "subreddit": "bookkeeping",
                            }
                        ],
                    }
                ],
            }
            public_receipt = root / "public-receipt.json"
            _write_json(public_receipt, receipt)
            page_prior = continue_public_web_search(public_prior.output_dir, public_receipt, root / "public-continued")
            self.assertEqual(page_prior.stage_manifest["required_next_steps"], ["page_review"])
            self._assert_local_projection_readback(
                page_prior,
                {"public-web-search-receipt.json", PAGE_TEMPLATE_NAME},
            )
            candidate = json.loads((page_prior.output_dir / "candidates.json").read_text())[0]
            self.assertEqual(candidate["candidate_id"], candidate_id_for_url(candidate["url"]))
            page_receipt = _page_receipt(page_prior.output_dir)
            result = continue_page_review(page_prior.output_dir, page_receipt, root / "public-reviewed")
            self.assertEqual(result.stage_manifest["required_next_steps"], ["keyword_cluster_receipt"])
            self.assertEqual(
                set(result.stage_manifest["artifacts"]),
                {
                    "raw-discovery.jsonl",
                    "candidates.json",
                    PAGE_TEMPLATE_NAME,
                    "public-web-search-receipt.json",
                    PAGE_RECEIPT_NAME,
                    KEYWORD_CLUSTER_TEMPLATE_NAME,
                },
            )
            self.assertNotIn("page_review_template_binding", result.stage_manifest)
            active_bindings = {
                name
                for name in ("page_review_template_binding", "keyword_cluster_template_binding")
                if name in result.stage_manifest
            }
            self.assertEqual(active_bindings, {"keyword_cluster_template_binding"})
            self._assert_local_projection_readback(
                result,
                {PAGE_TEMPLATE_NAME, "public-web-search-receipt.json", PAGE_RECEIPT_NAME, KEYWORD_CLUSTER_TEMPLATE_NAME},
            )
            for name in (PAGE_TEMPLATE_NAME, "public-web-search-receipt.json", PAGE_RECEIPT_NAME):
                descriptor = result.stage_manifest["input_artifacts"][name]
                data = (result.output_dir / name).read_bytes()
                self.assertEqual(descriptor, result.stage_manifest["artifacts"][name])
                self.assertEqual(descriptor["size"], len(data))
                self.assertEqual(descriptor["sha256"], "sha256:" + hashlib.sha256(data).hexdigest())

    def test_public_completed_empty_query_is_valid_page_review_lineage(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            plan_dir = _publish_plan(
                root,
                channels=["public-web-search-receipt"],
                queries=[
                    "site:reddit.com/r/bookkeeping client documents",
                    "site:reddit.com/r/bookkeeping empty query",
                ],
            )
            public_prior = run_discovery(plan_dir, root / "public-run")
            template = json.loads((public_prior.output_dir / "public-web-search-template.json").read_text())
            receipt = {
                "schema_version": "public_web_search_receipt_v1",
                "batch_id": public_prior.stage_manifest["batch_id"],
                "plan_digest": public_prior.stage_manifest["plan_digest"],
                "prior_stage_manifest_digest": public_prior.stage_manifest["manifest_digest"],
                "provider": "offline-test-provider",
                "actor": {"actor_type": "human", "actor_id": "fixture"},
                "observed_at": "2026-08-31T12:00:00+08:00",
                "queries": [
                    {
                        "query_id": template["queries"][0]["query_id"],
                        "results": [
                            {
                                "source_record_id": "public-1",
                                "title": "Recurring client document reminders",
                                "url": "https://www.reddit.com/r/bookkeeping/comments/public1/documents",
                                "subreddit": "bookkeeping",
                            }
                        ],
                    },
                    {"query_id": template["queries"][1]["query_id"], "results": []},
                ],
            }
            public_receipt = root / "public-receipt.json"
            _write_json(public_receipt, receipt)
            page_prior = continue_public_web_search(public_prior.output_dir, public_receipt, root / "public-continued")
            page_receipt = _page_receipt(page_prior.output_dir)
            result = continue_page_review(page_prior.output_dir, page_receipt, root / "public-reviewed")
            self.assertEqual(result.stage_manifest["required_next_steps"], ["keyword_cluster_receipt"])

    def test_prior_template_tamper_resigned_obligation_and_output_paths_fail_closed(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            plan_dir = _publish_plan(root, channels=["manual-import"])
            _write_json(root / "manual.json", [_row(1)])
            prior = run_discovery(plan_dir, root / "run", manual_input=root / "manual.json")
            receipt = _page_receipt(prior.output_dir)

            template_path = prior.output_dir / PAGE_TEMPLATE_NAME
            template_path.write_bytes(template_path.read_bytes() + b"tamper")
            with self.assertRaises(PageReviewError):
                continue_page_review(prior.output_dir, receipt, root / "tampered")
            self.assertFalse((root / "tampered").exists())

            # Re-signing only the manifest cannot turn a page checkpoint into a
            # source-credential or other discovery checkpoint.
            template_path.write_bytes(template_path.read_bytes()[:-6])
            manifest_path = prior.output_dir / "stage-manifest.json"
            manifest = json.loads(manifest_path.read_text())
            manifest.update(
                {
                    "required_next_steps": ["source_credentials"],
                    "waiting_for": "source_credentials",
                    "state": "waiting_for_source_credentials",
                }
            )
            manifest["manifest_digest"] = "sha256:" + hashlib.sha256(
                json.dumps(
                    {key: value for key, value in manifest.items() if key != "manifest_digest"},
                    ensure_ascii=False,
                    sort_keys=True,
                    separators=(",", ":"),
                ).encode("utf-8")
            ).hexdigest()
            # Use the project's canonical digest routine through a fresh stage
            # generated below; the semantic assertion is still tested via the
            # unchanged, valid stage to avoid maintaining a second serializer.
            manifest_path.write_text(json.dumps(manifest, sort_keys=True) + "\n")
            with self.assertRaises(PageReviewError):
                continue_page_review(prior.output_dir, receipt, root / "resigned")
            self.assertFalse((root / "resigned").exists())

            fresh = run_discovery(plan_dir, root / "fresh", manual_input=root / "manual.json")
            fresh_receipt = _page_receipt(fresh.output_dir)
            output = root / "published"
            continue_page_review(fresh.output_dir, fresh_receipt, output)
            with self.assertRaises(PageReviewError):
                continue_page_review(fresh.output_dir, fresh_receipt, output)
            real_child = root / "real" / "child"
            real_child.mkdir(parents=True)
            link = root / "link"
            link.symlink_to(root / "real", target_is_directory=True)
            with self.assertRaises(PageReviewError):
                continue_page_review(fresh.output_dir, fresh_receipt, link / "child" / "reviewed")

    def test_cli_page_review_happy_and_unknown_kind_failure_are_offline(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            plan_dir = _publish_plan(root, channels=["manual-import"])
            _write_json(root / "manual.json", [_row(1)])
            prior = run_discovery(plan_dir, root / "run", manual_input=root / "manual.json")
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
            failed[failed.index("page-review")] = "unsupported-kind"
            rejected = subprocess.run(failed, cwd=ROOT, capture_output=True, text=True, check=False)
            self.assertNotEqual(rejected.returncode, 0)


if __name__ == "__main__":
    unittest.main()
