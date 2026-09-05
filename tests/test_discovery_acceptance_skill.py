from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from src.reddit_radar.discovery_acceptance import (
    DiscoveryAcceptanceError,
    accept_discovery,
)

from tests import test_discovery_acceptance


ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / "skills" / "reddit-radar-discovery-acceptance"


class DiscoveryAcceptanceSkillTest(unittest.TestCase):
    def test_skill_metadata_is_specific_and_invokable(self) -> None:
        skill = (SKILL / "SKILL.md").read_text(encoding="utf-8")
        ui = (SKILL / "agents" / "openai.yaml").read_text(encoding="utf-8")
        self.assertIn("name: reddit-radar-discovery-acceptance", skill)
        self.assertIn("without network access", skill)
        self.assertNotIn("TODO", skill)
        self.assertIn("$reddit-radar-discovery-acceptance", ui)

    def test_skill_states_fixed_command_and_read_only_boundary(self) -> None:
        skill = (SKILL / "SKILL.md").read_text(encoding="utf-8")
        required_phrases = (
            "python3.11 -m src.reddit_radar.cli discover accept",
            "--run-dir <completed-market-gate-stage>",
            "--output <new-discovery-acceptance.json>",
            "The `run-dir` is read-only",
            "does not collect market data",
            "does not invoke public Web Search",
        )
        for phrase in required_phrases:
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, skill)

    def test_manual_and_public_business_results_are_distinct_from_technical_failure(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            helper = test_discovery_acceptance.DiscoveryAcceptanceTest()
            manual_pass = helper._market_stage(root / "manual-pass")
            public_pass = helper._market_stage(root / "public-pass", public=True)
            manual_fail = helper._market_stage(root / "manual-fail", failed=True)
            public_fail = helper._market_stage(root / "public-fail", failed=True, public=True)

            self.assertEqual(
                accept_discovery(manual_pass, issued_at="2026-09-01T17:00:00+00:00").outcome,
                "accepted",
            )
            self.assertEqual(
                accept_discovery(public_pass, issued_at="2026-09-01T17:00:00+00:00").outcome,
                "accepted",
            )
            self.assertEqual(
                accept_discovery(manual_fail, issued_at="2026-09-01T17:00:00+00:00").outcome,
                "rejected",
            )
            self.assertEqual(
                accept_discovery(public_fail, issued_at="2026-09-01T17:00:00+00:00").outcome,
                "rejected",
            )

            gate = json.loads((manual_pass / "market-gate.json").read_text(encoding="utf-8"))
            gate["outcome"] = "failed"
            (manual_pass / "market-gate.json").write_text(
                json.dumps(gate, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
                encoding="utf-8",
            )
            with self.assertRaises(DiscoveryAcceptanceError):
                accept_discovery(manual_pass, issued_at="2026-09-01T17:00:00+00:00")

    def test_fixed_issued_at_is_reproducible_and_receipt_is_not_demand_validation(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            helper = test_discovery_acceptance.DiscoveryAcceptanceTest()
            stage = helper._market_stage(root / "stage")
            first = accept_discovery(stage, issued_at="2026-09-01T17:00:00+00:00")
            second = accept_discovery(stage, issued_at="2026-09-01T17:00:00+00:00")
            self.assertEqual(first.to_dict(), second.to_dict())
            self.assertIn("purchase validation", (SKILL / "SKILL.md").read_text(encoding="utf-8"))

    def test_cli_exit_zero_reports_rejected_business_gate(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            helper = test_discovery_acceptance.DiscoveryAcceptanceTest()
            stage = helper._market_stage(root / "stage", failed=True)
            output = root / "discovery-acceptance.json"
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
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(completed.returncode, 0, completed.stderr)
            self.assertEqual(json.loads(output.read_text(encoding="utf-8"))["outcome"], "rejected")

    def test_cli_technical_tamper_is_nonzero_and_leaves_no_output(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            helper = test_discovery_acceptance.DiscoveryAcceptanceTest()
            stage = helper._market_stage(root / "stage")
            gate_path = stage / "market-gate.json"
            gate = json.loads(gate_path.read_text(encoding="utf-8"))
            gate["outcome"] = "failed"
            gate_path.write_text(
                json.dumps(gate, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
                encoding="utf-8",
            )
            output = root / "technical-failure.json"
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
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertNotEqual(completed.returncode, 0)
            self.assertFalse(output.exists())


if __name__ == "__main__":
    unittest.main()
