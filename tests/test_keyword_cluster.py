from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from src.reddit_radar.discovery_continue import continue_public_web_search
from src.reddit_radar.discovery_plan import _digest
from src.reddit_radar.discovery_run import run_discovery
from src.reddit_radar.keyword_cluster import (
    KEYWORD_CLUSTER_ID_ALGORITHM,
    KEYWORD_CLUSTER_RECEIPT_SCHEMA,
    KeywordClusterError,
    MARKET_EVIDENCE_TEMPLATE_NAME,
    continue_keyword_cluster,
    keyword_cluster_id_for,
    market_evidence_projection_digest,
)
from src.reddit_radar.page_review import (
    KEYWORD_CLUSTER_TEMPLATE_NAME,
    PAGE_RECEIPT_NAME,
    PAGE_TEMPLATE_NAME,
    PageReviewError,
    continue_page_review,
)

from tests.test_page_review import _page_receipt, _publish_plan, _row, _write_json


class KeywordClusterTest(unittest.TestCase):
    def _manual_page(self, root: Path, count: int = 3):
        root.mkdir(parents=True, exist_ok=True)
        plan_dir = _publish_plan(root, channels=["manual-import"])
        input_path = root / "manual.json"
        _write_json(input_path, [_row(index) for index in range(1, count + 1)])
        discovery = run_discovery(plan_dir, root / "discovery", manual_input=input_path)
        return continue_page_review(
            discovery.output_dir,
            _page_receipt(discovery.output_dir),
            root / "page",
        ).output_dir

    def _receipt(self, page_dir: Path, *, clusters: list[dict] | None = None) -> Path:
        manifest = json.loads((page_dir / "stage-manifest.json").read_text(encoding="utf-8"))
        candidates = json.loads((page_dir / "candidates.json").read_text(encoding="utf-8"))
        ids = [item["candidate_id"] for item in candidates if item["relevance"] == "relevant"]
        if clusters is None:
            clusters = [
                {
                    "primary_keyword": "client document reminders",
                    "variants": ["missing client documents"],
                    "intent": "commercial",
                    "pain_statement": "Recurring collection work is tracked manually.",
                    "candidate_ids": ids,
                    "keyword_evidence": [
                        {"keyword": "client document reminders", "candidate_ids": ids[:2]},
                        {"keyword": "missing client documents", "candidate_ids": ids[2:] or ids[:1]},
                    ],
                }
            ]
        receipt = {
            "schema_version": KEYWORD_CLUSTER_RECEIPT_SCHEMA,
            "batch_id": manifest["batch_id"],
            "plan_digest": manifest["plan_digest"],
            "prior_stage_manifest_digest": manifest["manifest_digest"],
            "author": {"actor_type": "human", "actor_id": "keyword-reviewer"},
            "generated_at": "2026-08-31T13:00:00+08:00",
            "clusters": clusters,
        }
        path = page_dir.parent / "keyword-cluster-receipt.json"
        _write_json(path, receipt)
        return path

    def test_manual_happy_path_is_auditable_and_builds_empty_market_slots(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            page = self._manual_page(root)
            receipt = self._receipt(page)
            result = continue_keyword_cluster(page, receipt, root / "keyword")
            manifest = result.stage_manifest
            self.assertEqual(manifest["stage"], "keyword_cluster")
            self.assertEqual(manifest["state"], "waiting_for_market_gate_rules")
            self.assertEqual(manifest["required_next_steps"], ["market_gate_rules"])
            self.assertEqual(manifest["keyword_cluster_id_algorithm"], KEYWORD_CLUSTER_ID_ALGORITHM)
            self.assertNotIn("keyword_cluster_template_binding", manifest)
            self.assertIn(KEYWORD_CLUSTER_TEMPLATE_NAME, manifest["prior_stage"]["artifacts"])
            expected_files = {
                "raw-discovery.jsonl",
                "candidates.json",
                PAGE_TEMPLATE_NAME,
                PAGE_RECEIPT_NAME,
                KEYWORD_CLUSTER_TEMPLATE_NAME,
                "keyword-cluster-receipt.json",
                "keyword-clusters.json",
                MARKET_EVIDENCE_TEMPLATE_NAME,
                "stage-manifest.json",
            }
            self.assertEqual(set(manifest["files"]), expected_files)
            self.assertEqual(manifest["artifacts"], manifest["output_artifacts"])
            clusters = json.loads((result.output_dir / "keyword-clusters.json").read_text())
            self.assertEqual(len(clusters), 1)
            cluster = clusters[0]
            self.assertEqual(cluster["cluster_id"], keyword_cluster_id_for("US", "en-US", "client document reminders"))
            self.assertEqual(cluster["cluster_id"].startswith("kwc_"), True)
            self.assertEqual(cluster["country"], "US")
            self.assertEqual(cluster["locale"], "en-US")
            market = json.loads((result.output_dir / MARKET_EVIDENCE_TEMPLATE_NAME).read_text())
            self.assertEqual(market["country"], "US")
            self.assertEqual(market["locale"], "en-US")
            self.assertEqual(
                market["prior_stage_projection_digest"],
                manifest["market_evidence_template_binding"]["sha256"],
            )
            self.assertEqual(
                market["prior_stage_projection_digest"],
                market_evidence_projection_digest(manifest),
            )
            self.assertEqual(
                set(market["clusters"][0]["metric_slots"]),
                {"search_volume", "keyword_difficulty", "cpc", "serp_intent"},
            )
            self.assertTrue(all(value is None for value in market["clusters"][0]["metric_slots"].values()))
            for name, descriptor in manifest["artifacts"].items():
                data = (result.output_dir / descriptor["path"]).read_bytes()
                self.assertEqual(descriptor["size"], len(data), name)
                self.assertEqual(descriptor["sha256"], "sha256:" + hashlib.sha256(data).hexdigest(), name)

    def test_public_page_prior_is_supported_and_receipt_is_preserved(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            plan = _publish_plan(
                root,
                channels=["public-web-search-receipt"],
                queries=["site:reddit.com/r/bookkeeping client documents"],
            )
            discovery = run_discovery(plan, root / "discovery")
            template = json.loads((discovery.output_dir / "public-web-search-template.json").read_text())
            public_receipt = root / "public.json"
            _write_json(
                public_receipt,
                {
                    "schema_version": "public_web_search_receipt_v1",
                    "batch_id": discovery.stage_manifest["batch_id"],
                    "plan_digest": discovery.stage_manifest["plan_digest"],
                    "prior_stage_manifest_digest": discovery.stage_manifest["manifest_digest"],
                    "provider": "offline-test",
                    "actor": {"actor_type": "human", "actor_id": "tester"},
                    "observed_at": "2026-08-31T12:00:00+08:00",
                    "queries": [{
                        "query_id": template["queries"][0]["query_id"],
                        "results": [{
                            "source_record_id": "public-1",
                            "title": "Recurring client document reminders",
                            "url": "https://www.reddit.com/r/bookkeeping/comments/public1/documents",
                            "subreddit": "bookkeeping",
                        }],
                    }],
                },
            )
            public_receipt_bytes = public_receipt.read_bytes()
            public_page = continue_public_web_search(discovery.output_dir, public_receipt, root / "public-page")
            page = continue_page_review(public_page.output_dir, _page_receipt(public_page.output_dir), root / "page")
            result = continue_keyword_cluster(page.output_dir, self._receipt(page.output_dir), root / "keyword")
            preserved_receipt = result.output_dir / "public-web-search-receipt.json"
            self.assertTrue(preserved_receipt.is_file())
            self.assertEqual(preserved_receipt.read_bytes(), public_receipt_bytes)
            self.assertIn("public-web-search-receipt.json", result.stage_manifest["artifacts"])
            self.assertIn("public-web-search-receipt.json", result.stage_manifest["input_artifacts"])
            for name, descriptor in result.stage_manifest["input_artifacts"].items():
                if "path" not in descriptor:
                    continue
                path = result.output_dir / descriptor["path"]
                self.assertTrue(path.is_file(), name)
                data = path.read_bytes()
                self.assertEqual(descriptor, result.stage_manifest["artifacts"][name], name)
                self.assertEqual(descriptor["size"], len(data), name)
                self.assertEqual(descriptor["sha256"], "sha256:" + hashlib.sha256(data).hexdigest(), name)

    def test_multi_cluster_receipt_keeps_author_boundaries_and_mechanical_lineage(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            page = self._manual_page(root, count=3)
            candidates = json.loads((page / "candidates.json").read_text())
            ids = [item["candidate_id"] for item in candidates]
            receipt = self._receipt(
                page,
                clusters=[
                    {
                        "primary_keyword": "client document reminders",
                        "variants": ["missing client documents"],
                        "intent": "commercial",
                        "pain_statement": "Repeated document chasing consumes monthly operations time.",
                        "candidate_ids": ids[:2],
                        "keyword_evidence": [
                            {"keyword": "client document reminders", "candidate_ids": [ids[0]]},
                            {"keyword": "missing client documents", "candidate_ids": [ids[1]]},
                        ],
                    },
                    {
                        "primary_keyword": "monthly close checklist",
                        "variants": [],
                        "intent": "informational",
                        "pain_statement": "The recurring close process lacks a single checklist.",
                        "candidate_ids": ids[2:],
                        "keyword_evidence": [
                            {"keyword": "monthly close checklist", "candidate_ids": ids[2:]},
                        ],
                    },
                ],
            )
            result = continue_keyword_cluster(page, receipt, root / "multi")
            clusters = json.loads((result.output_dir / "keyword-clusters.json").read_text())
            self.assertEqual(len(clusters), 2)
            self.assertEqual(
                {item["cluster_id"] for item in clusters},
                {
                    keyword_cluster_id_for("US", "en-US", "client document reminders"),
                    keyword_cluster_id_for("US", "en-US", "monthly close checklist"),
                },
            )
            self.assertEqual(
                {candidate_id for item in clusters for candidate_id in item["candidate_ids"]},
                set(ids),
            )
            self.assertTrue(all(item["query_ids"] for item in clusters))
            self.assertTrue(all(item["channels"] == ["manual-import"] for item in clusters))

    def test_receipt_is_closed_and_semantics_are_not_inferred(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            page = self._manual_page(root, count=2)
            manifest = json.loads((page / "stage-manifest.json").read_text())
            candidates = json.loads((page / "candidates.json").read_text())
            ids = [item["candidate_id"] for item in candidates]
            base = {
                "primary_keyword": "invoice follow up",
                "variants": [],
                "intent": "commercial",
                "pain_statement": "Payment follow-up is repeated.",
                "candidate_ids": ids,
                "keyword_evidence": [{"keyword": "invoice follow up", "candidate_ids": ids}],
            }
            mutations = {
                "duplicate": {**base, "variants": [" INVOICE   follow up "]},
                "unknown_candidate": {**base, "candidate_ids": ids + ["cand_" + "0" * 64]},
                "bad_intent": {**base, "intent": "guaranteed"},
                "semantic_extra": {**base, "cluster_id": "must-not-be-accepted"},
                "missing_evidence": {**base, "keyword_evidence": []},
            }
            for name, cluster in mutations.items():
                with self.subTest(name=name):
                    receipt = self._receipt(page, clusters=[cluster])
                    with self.assertRaises(KeywordClusterError):
                        continue_keyword_cluster(page, receipt, root / f"bad-{name}")
                    self.assertFalse((root / f"bad-{name}").exists())

    def test_each_cluster_member_must_have_keyword_evidence(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            page = self._manual_page(root, count=3)
            candidates = json.loads((page / "candidates.json").read_text())
            ids = [item["candidate_id"] for item in candidates]

            missing_member = self._receipt(
                page,
                clusters=[
                    {
                        "primary_keyword": "document reminder workflow",
                        "variants": [],
                        "intent": "commercial",
                        "pain_statement": "The recurring workflow is tracked manually.",
                        "candidate_ids": ids,
                        "keyword_evidence": [
                            {"keyword": "document reminder workflow", "candidate_ids": ids[:2]}
                        ],
                    }
                ],
            )
            with self.assertRaises(KeywordClusterError):
                continue_keyword_cluster(page, missing_member, root / "missing-member")
            self.assertFalse((root / "missing-member").exists())

            complete_with_reuse = self._receipt(
                page,
                clusters=[
                    {
                        "primary_keyword": "document reminder workflow",
                        "variants": ["missing document tracker"],
                        "intent": "commercial",
                        "pain_statement": "The recurring workflow is tracked manually.",
                        "candidate_ids": ids[:2],
                        "keyword_evidence": [
                            {"keyword": "document reminder workflow", "candidate_ids": [ids[0]]},
                            {"keyword": "missing document tracker", "candidate_ids": [ids[1]]},
                        ],
                    },
                    {
                        "primary_keyword": "monthly close checklist",
                        "variants": ["close task list"],
                        "intent": "informational",
                        "pain_statement": "The close process lacks a shared checklist.",
                        "candidate_ids": ids[1:],
                        "keyword_evidence": [
                            {"keyword": "monthly close checklist", "candidate_ids": [ids[1]]},
                            {"keyword": "close task list", "candidate_ids": [ids[2]]},
                        ],
                    },
                ],
            )
            result = continue_keyword_cluster(page, complete_with_reuse, root / "complete")
            self.assertEqual(len(json.loads((result.output_dir / "keyword-clusters.json").read_text())), 2)

    def test_every_relevant_candidate_must_be_covered_and_cluster_id_is_stable(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            page = self._manual_page(root, count=2)
            candidates = json.loads((page / "candidates.json").read_text())
            first = candidates[0]["candidate_id"]
            cluster = {
                "primary_keyword": "missing documents",
                "variants": [],
                "intent": "informational",
                "pain_statement": "Missing documents delay the recurring process.",
                "candidate_ids": [first],
                "keyword_evidence": [{"keyword": "missing documents", "candidate_ids": [first]}],
            }
            receipt = self._receipt(page, clusters=[cluster])
            with self.assertRaises(KeywordClusterError):
                continue_keyword_cluster(page, receipt, root / "incomplete")
            self.assertEqual(
                keyword_cluster_id_for("US", "en-US", "  Missing   Documents "),
                keyword_cluster_id_for("US", "en-US", "missing documents"),
            )

    def test_prior_artifact_tamper_and_output_collision_fail_closed(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            page = self._manual_page(root)
            receipt = self._receipt(page)
            template = page / KEYWORD_CLUSTER_TEMPLATE_NAME
            template.write_bytes(template.read_bytes() + b"tamper")
            with self.assertRaises(KeywordClusterError):
                continue_keyword_cluster(page, receipt, root / "tampered")
            self.assertFalse((root / "tampered").exists())
            fresh_page = self._manual_page(root / "fresh")
            fresh_receipt = self._receipt(fresh_page)
            output = root / "published"
            continue_keyword_cluster(fresh_page, fresh_receipt, output)
            with self.assertRaises(KeywordClusterError):
                continue_keyword_cluster(fresh_page, fresh_receipt, output)
            real = root / "real"
            (real / "child").mkdir(parents=True)
            link = root / "link"
            link.symlink_to(real, target_is_directory=True)
            with self.assertRaises(KeywordClusterError):
                continue_keyword_cluster(fresh_page, fresh_receipt, link / "child" / "keyword")

    def test_resigned_prior_binding_cannot_bypass_projection_gate(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            page = self._manual_page(root)
            receipt = self._receipt(page)
            manifest_path = page / "stage-manifest.json"
            manifest = json.loads(manifest_path.read_text())
            manifest["keyword_cluster_template_binding"]["sha256"] = "sha256:" + "0" * 64
            manifest["manifest_digest"] = _digest(
                {key: value for key, value in manifest.items() if key != "manifest_digest"}
            )
            manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, sort_keys=True) + "\n")
            with self.assertRaises(KeywordClusterError):
                continue_keyword_cluster(page, receipt, root / "resigned")
            self.assertFalse((root / "resigned").exists())

    def test_cli_happy_path_and_unknown_receipt_kind_are_offline(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            page = self._manual_page(root)
            receipt = self._receipt(page)
            command = [
                sys.executable,
                "-m",
                "src.reddit_radar.cli",
                "discover",
                "continue",
                "--run-dir",
                str(page),
                "--receipt-kind",
                "keyword-cluster",
                "--receipt",
                str(receipt),
                "--output-dir",
                str(root / "cli-keyword"),
            ]
            completed = subprocess.run(command, cwd=Path(__file__).resolve().parents[1], text=True, capture_output=True)
            self.assertEqual(completed.returncode, 0, completed.stderr)
            self.assertTrue((root / "cli-keyword" / MARKET_EVIDENCE_TEMPLATE_NAME).is_file())


if __name__ == "__main__":
    unittest.main()
