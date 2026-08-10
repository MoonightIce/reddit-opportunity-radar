import json
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from src.reddit_radar.review_decisions import load_selected_cards


DIMENSIONS = (
    "pain",
    "feasibility",
    "distribution",
    "monetization",
    "personal_interest",
    "technical_fit",
    "evidence_quality",
    "compliance_risk",
)
PROJECT_ROOT = Path(__file__).parents[1]


def _cards() -> list[dict]:
    return [
        {
            "card_id": f"card-{index}",
            "cluster_id": f"cluster-{index}",
            "title": f"Direction {index}",
            "evidence": [
                {
                    "url": f"https://www.reddit.com/r/bookkeeping/comments/{index}01/thread",
                    "batch_id": "fixture-batch",
                }
            ],
        }
        for index in range(10)
    ]


def _decisions(cards: list[dict]) -> list[dict]:
    decisions = []
    for index, card in enumerate(cards):
        scorecard = {dimension: 2 if index < 2 else 1 for dimension in DIMENSIONS}
        if index >= 2:
            scorecard["pain"] = 2
        decisions.append(
            {
                "card_id": card["card_id"],
                "cluster_id": card["cluster_id"],
                "action": "validate" if index < 2 else "collect-more-evidence",
                "rationale": "Specific review finds a repeatable workflow; owner preference unknown and buyer proof is incomplete.",
                "reviewed_at": datetime.now(timezone.utc).isoformat(),
                "reviewer": "owner",
                "cluster_assessment": {
                    "assessment": "coherent",
                    "rationale": "Members share one persona and workflow.",
                    "false_merge_urls": [],
                    "missed_merge_cluster_ids": [],
                },
                "evidence_assessment": {
                    "independent_url_count": 3,
                    "specific_workflow": True,
                    "workaround_present": True,
                    "buyer_signal": False,
                    "payment_signal": False,
                    "counterevidence": ["No payment evidence."],
                    "risks": ["Requires direct interviews."],
                },
                "scorecard": scorecard,
                "overrides": {},
                "next_validation_reason": "Interview users about frequency, workaround, and budget.",
            }
        )
    return decisions


def _observations() -> list[dict]:
    return [
        {
            "type": kind,
            "finding": f"Formal review finding for {kind}.",
            "evidence_ref": "card-0; https://www.reddit.com/r/bookkeeping/comments/001/thread",
            "proposed_change": "Keep the current Gate and collect targeted evidence.",
        }
        for kind in ("scoring", "clustering", "template", "channel", "scoring")
    ]


class ReviewCliTest(unittest.TestCase):
    def test_validate_command_publishes_atomic_review_outputs_and_selected_cards_load(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            cards_path = root / "cards.json"
            decisions_path = root / "decisions.json"
            observations_path = root / "observations.json"
            output_dir = root / "review"
            cards = _cards()
            cards_path.write_text(json.dumps(cards), encoding="utf-8")
            decisions_path.write_text(json.dumps(_decisions(cards)), encoding="utf-8")
            observations_path.write_text(json.dumps(_observations()), encoding="utf-8")

            result = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "src.reddit_radar.cli",
                    "review-decisions-validate",
                    "--cards",
                    str(cards_path),
                    "--decisions",
                    str(decisions_path),
                    "--observations",
                    str(observations_path),
                    "--output-dir",
                    str(output_dir),
                ],
                cwd=PROJECT_ROOT,
                capture_output=True,
                text=True,
                check=False,
            )

            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertTrue((output_dir / "review-decisions.json").exists())
            summary = json.loads((output_dir / "review-summary.json").read_text(encoding="utf-8"))
            self.assertTrue(summary["gate_passed"])
            self.assertEqual(summary["selected_card_ids"], ["card-0", "card-1"])
            self.assertEqual(len(load_selected_cards(cards_path, output_dir / "review-decisions.json")), 2)

    def test_validate_command_refuses_existing_output_without_overwrite(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            cards = _cards()
            cards_path = root / "cards.json"
            decisions_path = root / "decisions.json"
            observations_path = root / "observations.json"
            output_dir = root / "review"
            cards_path.write_text(json.dumps(cards), encoding="utf-8")
            decisions_path.write_text(json.dumps(_decisions(cards)), encoding="utf-8")
            observations_path.write_text(json.dumps(_observations()), encoding="utf-8")
            output_dir.mkdir()
            marker = output_dir / "keep.txt"
            marker.write_text("keep", encoding="utf-8")

            result = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "src.reddit_radar.cli",
                    "review-decisions-validate",
                    "--cards",
                    str(cards_path),
                    "--decisions",
                    str(decisions_path),
                    "--observations",
                    str(observations_path),
                    "--output-dir",
                    str(output_dir),
                ],
                cwd=PROJECT_ROOT,
                capture_output=True,
                text=True,
                check=False,
            )

            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(marker.read_text(encoding="utf-8"), "keep")


if __name__ == "__main__":
    unittest.main()
