from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from src.reddit_radar.market_gate_rules import (
    MARKET_EVIDENCE_KEYWORD_STAGE_ARCHIVE_NAME,
    MarketGateRulesError,
    continue_market_gate_rules,
)

from tests import test_market_gate_rules


ROOT = Path(__file__).resolve().parents[1]


class MarketGateRulesSkillForwardTest(unittest.TestCase):
    def _stage(self, root: Path) -> tuple[object, Path]:
        helper = test_market_gate_rules.MarketGateRulesTest()
        return helper, helper._keyword_stage(root / "keyword")

    def test_explicit_rules_publish_archive_and_empty_metric_gate(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            helper, stage = self._stage(root)
            receipt = helper._rules_receipt(stage, root / "rules.json")
            receipt_bytes = receipt.read_bytes()
            result = continue_market_gate_rules(stage, receipt, root / "registered")
            manifest = result.stage_manifest

            self.assertEqual(manifest["state"], "waiting_for_market_evidence")
            self.assertEqual(manifest["required_next_steps"], ["market_evidence"])
            self.assertEqual(
                manifest["rules_digest"],
                test_market_gate_rules._canonical_rules_digest(test_market_gate_rules.DEFAULT_RULES),
            )
            self.assertEqual(
                [name for name in manifest if name.endswith("_binding")],
                ["market_evidence_template_binding"],
            )
            self.assertNotIn("passed", manifest)
            self.assertNotIn("failed", manifest)

            archive = result.output_dir / MARKET_EVIDENCE_KEYWORD_STAGE_ARCHIVE_NAME
            self.assertTrue(archive.is_file())
            old_descriptor = manifest["prior_stage"]["artifacts"][MARKET_EVIDENCE_KEYWORD_STAGE_ARCHIVE_NAME]
            self.assertEqual(old_descriptor["path"], MARKET_EVIDENCE_KEYWORD_STAGE_ARCHIVE_NAME)
            self.assertEqual(old_descriptor["size"], archive.stat().st_size)
            self.assertEqual(
                old_descriptor["sha256"],
                "sha256:" + hashlib.sha256(archive.read_bytes()).hexdigest(),
            )
            new_market = json.loads(
                (result.output_dir / "market-evidence-template.json").read_text(encoding="utf-8")
            )
            self.assertEqual(new_market["rules"], test_market_gate_rules.DEFAULT_RULES)
            self.assertEqual(new_market["rules_digest"], manifest["rules_digest"])
            self.assertTrue(
                all(
                    value is None
                    for cluster in new_market["clusters"]
                    for value in cluster["metric_slots"].values()
                )
            )
            output_receipt = result.output_dir / "market-gate-rules-receipt.json"
            self.assertEqual(output_receipt.read_bytes(), receipt_bytes)
            descriptor = manifest["artifacts"]["market-gate-rules-receipt.json"]
            self.assertEqual(descriptor["size"], len(receipt_bytes))
            self.assertEqual(
                descriptor["sha256"],
                "sha256:" + hashlib.sha256(receipt_bytes).hexdigest(),
            )

    def test_numeric_boundaries_are_explicit_and_digest_is_stable(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            helper, stage = self._stage(root)
            rules = dict(test_market_gate_rules.DEFAULT_RULES)
            rules.update(
                {
                    "min_search_volume": 0,
                    "max_kd": 100,
                    "min_cpc": 0,
                    "metric_freshness_days": 365,
                }
            )
            first = continue_market_gate_rules(
                stage,
                helper._rules_receipt(stage, root / "boundary.json", rules=rules),
                root / "boundary-output",
            )
            self.assertEqual(
                first.stage_manifest["rules_digest"],
                test_market_gate_rules._canonical_rules_digest(rules),
            )

            helper2, stage2 = self._stage(root / "second")
            second_rules = dict(rules)
            second_rules["metric_freshness_days"] = 1
            second = continue_market_gate_rules(
                stage2,
                helper2._rules_receipt(stage2, root / "boundary-2.json", rules=second_rules),
                root / "boundary-output-2",
            )
            self.assertEqual(
                second.stage_manifest["rules_digest"],
                test_market_gate_rules._canonical_rules_digest(second_rules),
            )
            self.assertNotEqual(first.stage_manifest["rules_digest"], second.stage_manifest["rules_digest"])

    def test_invalid_values_extra_fields_and_duplicate_keys_publish_nothing(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            helper, stage = self._stage(root)
            cases = {
                "bool-volume": {"min_search_volume": True},
                "kd-nan": {"max_kd": float("nan")},
                "cpc-inf": {"min_cpc": float("inf")},
                "currency": {"cpc_currency": "usd"},
                "intent-duplicate": {"required_serp_intents": ["commercial", "commercial"]},
                "freshness-zero": {"metric_freshness_days": 0},
                "extra-status": {},
            }
            for name, overrides in cases.items():
                with self.subTest(name=name):
                    rules = dict(test_market_gate_rules.DEFAULT_RULES)
                    extra = None
                    if name == "extra-status":
                        extra = {"status": "passed"}
                    else:
                        rules.update(overrides)
                    receipt = helper._rules_receipt(
                        stage,
                        root / f"{name}.json",
                        rules=rules,
                        extra=extra,
                    )
                    output = root / f"output-{name}"
                    with self.assertRaises(MarketGateRulesError):
                        continue_market_gate_rules(stage, receipt, output)
                    self.assertFalse(output.exists())

            normal = helper._rules_receipt(stage, root / "normal.json")
            raw = normal.read_text(encoding="utf-8")
            needle = '    "min_cpc": 0.5,'
            duplicate = raw.replace(
                needle,
                needle + "\n" + '    "min_cpc": 0.75,',
                1,
            )
            duplicate_path = root / "duplicate-rules-key.json"
            duplicate_path.write_text(duplicate, encoding="utf-8")
            with self.assertRaises(MarketGateRulesError):
                continue_market_gate_rules(stage, duplicate_path, root / "duplicate-output")
            self.assertFalse((root / "duplicate-output").exists())

    def test_fixed_cli_handoff_is_offline_and_does_not_collect_metrics(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            helper, stage = self._stage(root)
            receipt = helper._rules_receipt(stage, root / "cli-rules.json")
            output = root / "cli-output"
            completed = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "src.reddit_radar.cli",
                    "discover",
                    "continue",
                    "--run-dir",
                    str(stage),
                    "--receipt-kind",
                    "market-gate-rules",
                    "--receipt",
                    str(receipt),
                    "--output-dir",
                    str(output),
                ],
                cwd=ROOT,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(completed.returncode, 0, completed.stderr)
            self.assertIn("waiting_for_market_evidence", completed.stdout)
            market = json.loads((output / "market-evidence-template.json").read_text(encoding="utf-8"))
            self.assertTrue(
                all(value is None for cluster in market["clusters"] for value in cluster["metric_slots"].values())
            )


if __name__ == "__main__":
    unittest.main()
