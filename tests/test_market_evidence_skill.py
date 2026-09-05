from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from src.reddit_radar.market_evidence import (
    MARKET_EVIDENCE_RECEIPT_NAME,
    MARKET_GATE_NAME,
    MarketEvidenceError,
    continue_market_evidence,
)

from tests import test_market_evidence


class MarketEvidenceSkillForwardTest(unittest.TestCase):
    def test_manual_provider_receipt_computes_pass_and_preserves_rules_lineage(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            helper = test_market_evidence.MarketEvidenceTest()
            rules_stage = helper._rules_stage(root / "manual")
            receipt = helper._receipt(rules_stage, root / "manual-receipt.json")
            original = receipt.read_bytes()
            result = continue_market_evidence(
                rules_stage,
                receipt,
                root / "market",
                evaluated_at="2026-08-31T16:00:00+08:00",
            )
            manifest = result.stage_manifest
            self.assertEqual(manifest["state"], "ready_for_acceptance")
            self.assertEqual(manifest["required_next_steps"], ["discovery_acceptance"])
            self.assertEqual(manifest["market_gate"]["outcome"], "passed")
            self.assertNotIn("market_evidence_template_binding", manifest)
            self.assertIn("market-evidence-template.rules-stage.json", manifest["artifacts"])
            self.assertIn(MARKET_EVIDENCE_RECEIPT_NAME, manifest["artifacts"])
            self.assertIn(MARKET_GATE_NAME, manifest["artifacts"])
            self.assertFalse((result.output_dir / "market-evidence-template.json").exists())

            gate = json.loads((result.output_dir / MARKET_GATE_NAME).read_text(encoding="utf-8"))
            self.assertEqual(gate["outcome"], "passed")
            self.assertEqual(len(gate["checks"]), len(helper._receipt_value(rules_stage)["items"]) * 9)
            output_receipt = result.output_dir / MARKET_EVIDENCE_RECEIPT_NAME
            self.assertEqual(output_receipt.read_bytes(), original)
            descriptor = manifest["artifacts"][MARKET_EVIDENCE_RECEIPT_NAME]
            self.assertEqual(descriptor["size"], len(original))
            self.assertEqual(descriptor["sha256"], "sha256:" + hashlib.sha256(original).hexdigest())

    def test_failed_market_checks_are_a_business_result_not_an_import_failure(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            helper = test_market_evidence.MarketEvidenceTest()
            rules_stage = helper._rules_stage(root / "manual")
            value = helper._receipt_value(rules_stage)
            value["items"][0]["search_volume"]["value"] = 0
            receipt = test_market_evidence._write_json(root / "failed.json", value)
            result = continue_market_evidence(
                rules_stage,
                receipt,
                root / "failed-market",
                evaluated_at="2026-08-31T16:00:00+08:00",
            )
            self.assertEqual(result.stage_manifest["market_gate"]["outcome"], "failed")
            self.assertTrue((result.output_dir / MARKET_GATE_NAME).is_file())
            checks = json.loads((result.output_dir / MARKET_GATE_NAME).read_text(encoding="utf-8"))["checks"]
            self.assertTrue(any(not check["passed"] for check in checks))

    def test_stale_but_valid_evidence_publishes_failed_freshness_checks(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            helper = test_market_evidence.MarketEvidenceTest()
            rules_stage = helper._rules_stage(root / "manual")
            receipt = helper._receipt(rules_stage, root / "stale.json")
            result = continue_market_evidence(
                rules_stage,
                receipt,
                root / "stale-output",
                evaluated_at="2026-10-15T16:00:00+08:00",
            )
            self.assertEqual(result.stage_manifest["market_gate"]["outcome"], "failed")
            self.assertTrue((result.output_dir / MARKET_GATE_NAME).is_file())
            checks = json.loads((result.output_dir / MARKET_GATE_NAME).read_text(encoding="utf-8"))["checks"]
            freshness = {
                "search_volume_freshness",
                "keyword_difficulty_freshness",
                "cpc_freshness",
                "serp_freshness",
            }
            freshness_checks = [check for check in checks if check["check"] in freshness]
            self.assertEqual(len(freshness_checks), len(helper._receipt_value(rules_stage)["items"]) * 4)
            self.assertTrue(freshness_checks)
            self.assertTrue(all(not check["passed"] for check in freshness_checks))
            self.assertEqual(
                len([check for check in checks if check["check"] not in freshness]),
                len(helper._receipt_value(rules_stage)["items"]) * 5,
            )

    def test_public_provider_receipt_is_supported_without_cli_network_access(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            helper = test_market_evidence.MarketEvidenceTest()
            rules_stage = helper._rules_stage(root / "public", public=True)
            receipt = helper._receipt(rules_stage, root / "public-receipt.json")
            result = continue_market_evidence(
                rules_stage,
                receipt,
                root / "public-market",
                evaluated_at="2026-08-31T16:00:00+08:00",
            )
            self.assertEqual(result.stage_manifest["market_gate"]["outcome"], "passed")
            self.assertTrue((result.output_dir / "public-web-search-receipt.json").is_file())
            self.assertTrue((result.output_dir / MARKET_GATE_NAME).is_file())

    def test_incomplete_or_malformed_provider_receipt_publishes_nothing(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            helper = test_market_evidence.MarketEvidenceTest()
            rules_stage = helper._rules_stage(root / "manual")
            valid = helper._receipt_value(rules_stage)
            cases = {
                "missing-keyword": valid["items"][:-1],
                "duplicate-keyword": [valid["items"][0], valid["items"][0], *valid["items"][1:]],
            }
            for name, items in cases.items():
                with self.subTest(name=name):
                    value = json.loads(json.dumps(valid))
                    value["items"] = items
                    receipt = test_market_evidence._write_json(root / f"{name}.json", value)
                    output = root / f"{name}-output"
                    with self.assertRaises(MarketEvidenceError):
                        continue_market_evidence(rules_stage, receipt, output)
                    self.assertFalse(output.exists())


if __name__ == "__main__":
    unittest.main()
