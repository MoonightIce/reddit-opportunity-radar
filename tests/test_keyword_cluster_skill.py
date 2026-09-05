from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from src.reddit_radar.discovery_run import run_discovery
from src.reddit_radar.keyword_cluster import (
    KEYWORD_CLUSTER_RECEIPT_SCHEMA,
    KeywordClusterError,
    MARKET_EVIDENCE_TEMPLATE_NAME,
    continue_keyword_cluster,
    keyword_cluster_id_for,
)
from src.reddit_radar.page_review import continue_page_review

from tests.test_page_review import _page_receipt, _publish_plan, _row, _write_json


ROOT = Path(__file__).resolve().parents[1]


def _manual_page(root: Path, *, count: int = 3) -> Path:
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


def _receipt(page_dir: Path, clusters: list[dict] | None = None) -> Path:
    manifest = json.loads((page_dir / "stage-manifest.json").read_text(encoding="utf-8"))
    candidates = json.loads((page_dir / "candidates.json").read_text(encoding="utf-8"))
    ids = [item["candidate_id"] for item in candidates if item["relevance"] == "relevant"]
    if clusters is None:
        clusters = [
            {
                "primary_keyword": "client document reminders",
                "variants": ["missing client documents"],
                "intent": "commercial",
                "pain_statement": "Recurring document collection is tracked manually.",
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
        "author": {"actor_type": "human", "actor_id": "offline-keyword-author"},
        "generated_at": "2026-09-01T02:00:00+00:00",
        "clusters": clusters,
    }
    path = page_dir.parent / "keyword-cluster-receipt.json"
    _write_json(path, receipt)
    return path


class KeywordClusterSkillForwardTest(unittest.TestCase):
    def test_valid_receipt_is_evidence_backed_and_stops_before_market_metrics(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            page = _manual_page(root, count=3)
            receipt = _receipt(page)
            receipt_bytes = receipt.read_bytes()
            result = continue_keyword_cluster(page, receipt, root / "keyword")
            manifest = result.stage_manifest

            self.assertEqual(manifest["stage"], "keyword_cluster")
            self.assertEqual(manifest["state"], "waiting_for_market_gate_rules")
            self.assertEqual(manifest["required_next_steps"], ["market_gate_rules"])
            self.assertIn("keyword-clusters.json", manifest["files"])
            self.assertIn(MARKET_EVIDENCE_TEMPLATE_NAME, manifest["files"])
            self.assertNotIn("keyword_cluster_template_binding", manifest)
            self.assertEqual(manifest["artifacts"], manifest["output_artifacts"])

            clusters = json.loads(
                (result.output_dir / "keyword-clusters.json").read_text(encoding="utf-8")
            )
            self.assertEqual(len(clusters), 1)
            self.assertEqual(
                clusters[0]["cluster_id"],
                keyword_cluster_id_for("US", "en-US", "client document reminders"),
            )
            self.assertEqual(clusters[0]["channels"], ["manual-import"])
            self.assertTrue(clusters[0]["query_ids"])

            market = json.loads(
                (result.output_dir / MARKET_EVIDENCE_TEMPLATE_NAME).read_text(encoding="utf-8")
            )
            self.assertTrue(
                all(value is None for value in market["clusters"][0]["metric_slots"].values())
            )
            receipt_artifact = manifest["artifacts"]["keyword-cluster-receipt.json"]
            self.assertEqual(
                (result.output_dir / receipt_artifact["path"]).read_bytes(),
                receipt_bytes,
            )
            self.assertEqual(receipt_artifact["size"], len(receipt_bytes))
            self.assertEqual(receipt_artifact["sha256"], "sha256:" + hashlib.sha256(receipt_bytes).hexdigest())

    def test_multi_cluster_reuse_requires_local_keyword_evidence_union(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            page = _manual_page(root, count=3)
            candidates = json.loads((page / "candidates.json").read_text(encoding="utf-8"))
            ids = [item["candidate_id"] for item in candidates]
            clusters = [
                {
                    "primary_keyword": "document reminder workflow",
                    "variants": ["missing document tracker"],
                    "intent": "commercial",
                    "pain_statement": "The recurring document workflow is tracked manually.",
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
            ]
            result = continue_keyword_cluster(page, _receipt(page, clusters), root / "complete")
            output_clusters = json.loads(
                (result.output_dir / "keyword-clusters.json").read_text(encoding="utf-8")
            )
            self.assertEqual(len(output_clusters), 2)
            self.assertEqual(
                {candidate_id for cluster in output_clusters for candidate_id in cluster["candidate_ids"]},
                set(ids),
            )

            missing_union = [dict(clusters[0])]
            missing_union[0]["keyword_evidence"] = [
                {"keyword": "document reminder workflow", "candidate_ids": [ids[0]]},
                {"keyword": "missing document tracker", "candidate_ids": []},
            ]
            with self.assertRaises(KeywordClusterError):
                continue_keyword_cluster(page, _receipt(page, missing_union), root / "missing-union")
            self.assertFalse((root / "missing-union").exists())

    def test_uncovered_unknown_and_duplicate_semantics_fail_without_output(self) -> None:
        mutations = ("unknown", "uncovered", "duplicate-term", "semantic-extra")
        for mutation in mutations:
            with self.subTest(mutation=mutation), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                page = _manual_page(root, count=2)
                candidates = json.loads((page / "candidates.json").read_text(encoding="utf-8"))
                ids = [item["candidate_id"] for item in candidates]
                cluster = {
                    "primary_keyword": "invoice follow up",
                    "variants": [],
                    "intent": "commercial",
                    "pain_statement": "Payment follow-up is repeated in the reviewed workflow.",
                    "candidate_ids": ids,
                    "keyword_evidence": [{"keyword": "invoice follow up", "candidate_ids": ids}],
                }
                if mutation == "unknown":
                    cluster["candidate_ids"] = ids + ["cand_" + "0" * 64]
                elif mutation == "uncovered":
                    cluster["candidate_ids"] = ids[:1]
                elif mutation == "duplicate-term":
                    cluster["variants"] = [" INVOICE   follow up "]
                else:
                    cluster["cluster_id"] = "must-not-be-accepted"
                output = root / "rejected"
                with self.assertRaises(KeywordClusterError):
                    continue_keyword_cluster(page, _receipt(page, [cluster]), output)
                self.assertFalse(output.exists())

    def test_duplicate_json_keys_and_prior_tamper_are_fail_closed(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            page = _manual_page(root, count=1)
            receipt = _receipt(page)
            payload = json.loads(receipt.read_text(encoding="utf-8"))
            raw = json.dumps(payload, ensure_ascii=False, indent=2)
            needle = '      "primary_keyword": "client document reminders",'
            raw = raw.replace(needle, needle + "\n" + needle, 1) + "\n"
            receipt.write_text(raw, encoding="utf-8")
            with self.assertRaises(KeywordClusterError):
                continue_keyword_cluster(page, receipt, root / "duplicate-key")
            self.assertFalse((root / "duplicate-key").exists())

            fresh_page = _manual_page(root / "fresh", count=1)
            fresh_receipt = _receipt(fresh_page)
            template = fresh_page / "keyword-cluster-template.json"
            template.write_bytes(template.read_bytes() + b"tamper")
            with self.assertRaises(KeywordClusterError):
                continue_keyword_cluster(fresh_page, fresh_receipt, root / "tampered")
            self.assertFalse((root / "tampered").exists())

    def test_fixed_cli_handoff_is_offline_and_does_not_start_market_rules(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            page = _manual_page(root, count=1)
            receipt = _receipt(page)
            output = root / "keyword"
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
                str(output),
            ]
            completed = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, check=False)
            self.assertEqual(completed.returncode, 0, completed.stderr)
            self.assertIn("waiting_for_market_gate_rules", completed.stdout)
            manifest = json.loads((output / "stage-manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["required_next_steps"], ["market_gate_rules"])


if __name__ == "__main__":
    unittest.main()
