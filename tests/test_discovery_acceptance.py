from __future__ import annotations

import copy
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src.reddit_radar.discovery_acceptance import (
    DiscoveryAcceptanceError,
    _rebuild_pre_review_candidate_bytes,
    accept_discovery,
    write_discovery_acceptance,
)
from src.reddit_radar.discovery_plan import _bytes_digest, _digest
from src.reddit_radar.market_evidence import continue_market_evidence

from tests.test_market_evidence import MarketEvidenceTest, _write_json


ROOT = Path(__file__).resolve().parents[1]


class DiscoveryAcceptanceTest(unittest.TestCase):
    def _market_stage(
        self, root: Path, *, failed: bool = False, public: bool = False
    ) -> Path:
        helper = MarketEvidenceTest()
        rules_stage = helper._rules_stage(root / "rules", public=public)
        receipt_value = helper._receipt_value(rules_stage)
        if failed:
            receipt_value["items"][0]["search_volume"]["value"] = 99
        receipt = _write_json(root / "market-receipt.json", receipt_value)
        return continue_market_evidence(
            rules_stage,
            receipt,
            root / "market-stage",
            evaluated_at="2026-09-01T16:00:00+00:00",
        ).output_dir

    @staticmethod
    def _resign_final_manifest(stage: Path, manifest: dict[str, object]) -> None:
        manifest["manifest_digest"] = _digest(
            {key: value for key, value in manifest.items() if key != "manifest_digest"}
        )
        (stage / "stage-manifest.json").write_bytes(
            (json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode()
        )

    def test_passed_market_gate_is_accepted_and_written_atomically(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            stage = self._market_stage(root)
            result = accept_discovery(stage, issued_at="2026-09-01T17:00:00+00:00")
            self.assertEqual(result.outcome, "accepted")
            self.assertEqual(result.market_gate_evaluated_at, "2026-09-01T16:00:00+00:00")
            self.assertEqual(result.schema_version, "discovery_acceptance_v1")
            output = write_discovery_acceptance(result, root / "acceptance" / "discovery-acceptance.json")
            self.assertTrue(output.is_file())
            value = json.loads(output.read_text())
            self.assertEqual(value["outcome"], "accepted")
            self.assertEqual(value["batch_id"], result.batch_id)
            self.assertIn("market-gate.json", value["evidence_artifacts"])
            for name, descriptor in value["evidence_artifacts"].items():
                data = (stage / descriptor["path"]).read_bytes()
                self.assertEqual(descriptor["size"], len(data), name)
                self.assertEqual(descriptor["sha256"], _bytes_digest(data), name)
            self.assertEqual(
                value["evidence_artifacts_digest"], _digest(value["evidence_artifacts"])
            )

    def test_failed_market_gate_is_rejected_as_business_result(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            stage = self._market_stage(root, failed=True)
            result = accept_discovery(stage, issued_at="2026-09-01T17:00:00+00:00")
            self.assertEqual(result.outcome, "rejected")
            output = write_discovery_acceptance(result, root / "rejected.json")
            self.assertEqual(json.loads(output.read_text())["outcome"], "rejected")

    def test_fixed_issued_at_produces_identical_acceptance_bytes(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            stage = self._market_stage(root)
            issued_at = "2026-09-01T17:00:00+00:00"
            first = accept_discovery(stage, issued_at=issued_at)
            second = accept_discovery(stage, issued_at=issued_at)
            first_path = write_discovery_acceptance(first, root / "one.json")
            second_path = write_discovery_acceptance(second, root / "two.json")
            self.assertEqual(first_path.read_bytes(), second_path.read_bytes())
            self.assertEqual(first.to_dict(), second.to_dict())

    def test_gate_tamper_fails_without_acceptance_output(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            stage = self._market_stage(root)
            gate_path = stage / "market-gate.json"
            gate = json.loads(gate_path.read_text())
            gate["outcome"] = "failed"
            gate_path.write_text(json.dumps(gate, ensure_ascii=False, indent=2, sort_keys=True) + "\n")
            with self.assertRaises(DiscoveryAcceptanceError):
                accept_discovery(stage, issued_at="2026-09-01T17:00:00+00:00")
            self.assertFalse((root / "acceptance.json").exists())

    def test_resigned_gate_bytes_are_recomputed_not_trusted(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            stage = self._market_stage(root)
            manifest_path = stage / "stage-manifest.json"
            manifest = json.loads(manifest_path.read_text())
            gate_path = stage / "market-gate.json"
            gate_text = gate_path.read_text()
            tampered = gate_text.replace(
                '  "outcome": "passed",\n',
                '  "outcome": "failed",\n',
                1,
            )
            gate_path.write_text(tampered)
            descriptor = {
                "path": "market-gate.json",
                "mime": "application/json",
                "size": len(tampered.encode()),
                "sha256": _bytes_digest(tampered.encode()),
            }
            for section in ("artifacts", "output_artifacts", "input_artifacts"):
                if "market-gate.json" in manifest[section]:
                    manifest[section]["market-gate.json"] = copy.deepcopy(descriptor)
            manifest["manifest_digest"] = _digest(
                {key: value for key, value in manifest.items() if key != "manifest_digest"}
            )
            manifest_path.write_bytes(
                (json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode()
            )
            with self.assertRaises(DiscoveryAcceptanceError):
                accept_discovery(stage, issued_at="2026-09-01T17:00:00+00:00")
            self.assertFalse((root / "acceptance.json").exists())

    def test_strict_loader_rejects_duplicate_gate_key_after_descriptor_resign(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            stage = self._market_stage(root)
            manifest_path = stage / "stage-manifest.json"
            manifest = json.loads(manifest_path.read_text())
            gate_path = stage / "market-gate.json"
            duplicate = gate_path.read_text().replace(
                '  "outcome": "passed",\n',
                '  "outcome": "passed",\n  "outcome": "passed",\n',
                1,
            )
            gate_path.write_text(duplicate)
            descriptor = {
                "path": "market-gate.json",
                "mime": "application/json",
                "size": len(duplicate.encode()),
                "sha256": _bytes_digest(duplicate.encode()),
            }
            for section in ("artifacts", "output_artifacts", "input_artifacts"):
                manifest[section]["market-gate.json"] = copy.deepcopy(descriptor)
            manifest["manifest_digest"] = _digest(
                {key: value for key, value in manifest.items() if key != "manifest_digest"}
            )
            manifest_path.write_bytes(
                (json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode()
            )
            with self.assertRaises(DiscoveryAcceptanceError):
                accept_discovery(stage, issued_at="2026-09-01T17:00:00+00:00")
            self.assertFalse((root / "acceptance.json").exists())

    def test_strict_loader_rejects_duplicate_nested_receipt_keys(self) -> None:
        cases = {
            "author.actor_id": (
                '    "actor_id": "market-rules-reviewer"\n',
                '    "actor_id": "market-rules-reviewer",\n'
                '    "actor_id": "market-rules-reviewer"\n',
            ),
            "rules.min_cpc": (
                '    "min_cpc": 0.5,\n',
                '    "min_cpc": 0.5,\n    "min_cpc": 0.5,\n',
            ),
        }
        for label, (needle, replacement) in cases.items():
            with self.subTest(label=label), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                stage = self._market_stage(root)
                manifest_path = stage / "stage-manifest.json"
                manifest = json.loads(manifest_path.read_text())
                receipt_path = stage / "market-gate-rules-receipt.json"
                duplicate = receipt_path.read_text().replace(needle, replacement, 1)
                self.assertNotEqual(duplicate, receipt_path.read_text())
                receipt_path.write_text(duplicate)
                descriptor = {
                    "path": "market-gate-rules-receipt.json",
                    "mime": "application/json",
                    "size": len(duplicate.encode()),
                    "sha256": _bytes_digest(duplicate.encode()),
                }

                def replace_descriptors(value: object) -> None:
                    if isinstance(value, dict):
                        for section_name in ("artifacts", "output_artifacts", "input_artifacts"):
                            section = value.get(section_name)
                            if isinstance(section, dict) and "market-gate-rules-receipt.json" in section:
                                section["market-gate-rules-receipt.json"] = copy.deepcopy(descriptor)
                        for child in value.values():
                            replace_descriptors(child)
                    elif isinstance(value, list):
                        for child in value:
                            replace_descriptors(child)

                replace_descriptors(manifest)
                manifest["manifest_digest"] = _digest(
                    {key: value for key, value in manifest.items() if key != "manifest_digest"}
                )
                manifest_path.write_bytes(
                    (json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode()
                )
                with self.assertRaises(DiscoveryAcceptanceError):
                    accept_discovery(stage, issued_at="2026-09-01T17:00:00+00:00")

    def test_historical_descriptor_resign_is_rejected_across_all_lineages(self) -> None:
        cases = {
            "rules": (["prior_stage"], "raw-discovery.jsonl"),
            "keyword": (["prior_stage", "lineage"], "keyword-cluster-template.json"),
            "page": (["prior_stage", "lineage", "lineage"], "page-review-template.json"),
            "discover": (
                ["prior_stage", "lineage", "lineage", "lineage"],
                "raw-discovery.jsonl",
            ),
        }
        for label, (lineage, artifact_name) in cases.items():
            with self.subTest(label=label), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                stage = self._market_stage(root)
                manifest_path = stage / "stage-manifest.json"
                manifest = json.loads(manifest_path.read_text())
                historical = manifest
                for key in lineage:
                    historical = historical[key]
                tampered = copy.deepcopy(historical["artifacts"][artifact_name])
                tampered["sha256"] = "sha256:" + "0" * 64
                historical["artifacts"][artifact_name] = tampered
                historical["output_artifacts"][artifact_name] = copy.deepcopy(tampered)
                if isinstance(historical.get("input_artifacts"), dict) and artifact_name in historical["input_artifacts"]:
                    historical["input_artifacts"][artifact_name] = copy.deepcopy(tampered)
                self._resign_final_manifest(stage, manifest)

                output = root / "acceptance.json"
                with self.assertRaises(DiscoveryAcceptanceError):
                    accept_discovery(stage, issued_at="2026-09-01T17:00:00+00:00")
                self.assertFalse(output.exists())

    def test_discover_candidate_descriptor_rebuild_and_tamper_are_closed(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            stage = self._market_stage(root)
            manifest_path = stage / "stage-manifest.json"
            manifest = json.loads(manifest_path.read_text())
            discover = manifest["prior_stage"]["lineage"]["lineage"]["lineage"]
            reviewed_candidates = json.loads((stage / "candidates.json").read_text())
            rebuilt = _rebuild_pre_review_candidate_bytes(reviewed_candidates)
            expected = {
                "path": "candidates.json",
                "mime": "application/json",
                "size": len(rebuilt),
                "sha256": _bytes_digest(rebuilt),
            }
            self.assertEqual(discover["artifacts"]["candidates.json"], expected)
            self.assertEqual(discover["output_artifacts"]["candidates.json"], expected)

            tampered = copy.deepcopy(expected)
            tampered["sha256"] = "sha256:" + "0" * 64
            discover["artifacts"]["candidates.json"] = tampered
            discover["output_artifacts"]["candidates.json"] = copy.deepcopy(tampered)
            # An input projection is optional for older discovery summaries;
            # if present, it must be checked by the same expected descriptor.
            discover.setdefault("input_artifacts", {})["candidates.json"] = copy.deepcopy(tampered)
            self._resign_final_manifest(stage, manifest)
            with self.assertRaises(DiscoveryAcceptanceError):
                accept_discovery(stage, issued_at="2026-09-01T17:00:00+00:00")
            self.assertFalse((root / "acceptance.json").exists())

    def test_historical_manifest_and_projection_resign_is_rejected(self) -> None:
        cases = {
            "rules manifest": ("manifest_digest", ["prior_stage"]),
            "keyword manifest": ("manifest_digest", ["prior_stage", "lineage"]),
            "page manifest": ("manifest_digest", ["prior_stage", "lineage", "lineage"]),
            "discover manifest": (
                "manifest_digest",
                ["prior_stage", "lineage", "lineage", "lineage"],
            ),
            "rules projection": ("projection_digest", ["prior_stage"]),
            "keyword projection": ("projection_digest", ["prior_stage", "lineage"]),
            "page projection": ("projection_digest", ["prior_stage", "lineage", "lineage"]),
            "discover projection": (
                "projection_digest",
                ["prior_stage", "lineage", "lineage", "lineage"],
            ),
        }
        for label, (field, lineage) in cases.items():
            with self.subTest(label=label), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                stage = self._market_stage(root)
                manifest_path = stage / "stage-manifest.json"
                manifest = json.loads(manifest_path.read_text())
                historical = manifest
                for key in lineage:
                    historical = historical[key]
                historical[field] = "sha256:" + "0" * 64
                self._resign_final_manifest(stage, manifest)
                with self.assertRaises(DiscoveryAcceptanceError):
                    accept_discovery(stage, issued_at="2026-09-01T17:00:00+00:00")

    def test_public_stage_is_revalidated_without_network(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            stage = self._market_stage(root, public=True)
            result = accept_discovery(stage, issued_at="2026-09-01T17:00:00+00:00")
            self.assertEqual(result.outcome, "accepted")
            self.assertIn("public-web-search-receipt.json", result.evidence_artifacts)

    def test_output_collision_and_nested_symlink_are_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            stage = self._market_stage(root)
            result = accept_discovery(stage, issued_at="2026-09-01T17:00:00+00:00")
            output = root / "acceptance.json"
            write_discovery_acceptance(result, output)
            with self.assertRaises(DiscoveryAcceptanceError):
                write_discovery_acceptance(result, output)
            real = root / "real"
            (real / "child").mkdir(parents=True)
            link = root / "link"
            link.symlink_to(real, target_is_directory=True)
            with self.assertRaises(DiscoveryAcceptanceError):
                write_discovery_acceptance(result, link / "child" / "acceptance.json")
            self.assertFalse((real / "child" / "acceptance.json").exists())

    def test_acceptance_publish_race_preserves_competitor_target(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            stage = self._market_stage(root)
            result = accept_discovery(stage, issued_at="2026-09-01T17:00:00+00:00")

            import src.reddit_radar.discovery_acceptance as acceptance_module

            original_link = acceptance_module.os.link
            for competitor_kind in ("empty-directory", "file", "non-empty-directory"):
                with self.subTest(competitor_kind=competitor_kind):
                    output = root / f"race-{competitor_kind}.json"

                    def create_competitor(source: Path, target: Path) -> None:
                        target = Path(target)
                        if competitor_kind == "file":
                            target.write_text("competitor-file", encoding="utf-8")
                        else:
                            target.mkdir()
                            if competitor_kind == "non-empty-directory":
                                (target / "competitor.txt").write_text("competitor", encoding="utf-8")
                        original_link(source, target)

                    with patch.object(
                        acceptance_module.os,
                        "link",
                        side_effect=create_competitor,
                    ):
                        with self.assertRaises(DiscoveryAcceptanceError):
                            write_discovery_acceptance(result, output)

                    self.assertTrue(output.exists())
                    if competitor_kind == "file":
                        self.assertEqual(output.read_text(encoding="utf-8"), "competitor-file")
                    elif competitor_kind == "non-empty-directory":
                        self.assertEqual(
                            (output / "competitor.txt").read_text(encoding="utf-8"),
                            "competitor",
                        )
                    else:
                        self.assertEqual(list(output.iterdir()), [])

    def test_cli_accept_happy_path_is_offline(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            stage = self._market_stage(root)
            output = root / "cli-acceptance.json"
            completed = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "src.reddit_radar.cli",
                    "discover",
                    "accept",
                    "--run-dir",
                    str(stage),
                    "--output",
                    str(output),
                ],
                cwd=ROOT,
                text=True,
                capture_output=True,
            )
            self.assertEqual(completed.returncode, 0, completed.stderr)
            self.assertEqual(json.loads(output.read_text())["outcome"], "accepted")


if __name__ == "__main__":
    unittest.main()
