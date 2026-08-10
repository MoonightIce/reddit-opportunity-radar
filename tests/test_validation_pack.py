import json
import subprocess
import sys
import tempfile
import unittest
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path

from src.reddit_radar.validation_pack import (
    ValidationPackError,
    build_validation_pack,
    build_validation_packs,
    validate_pack_set,
    write_validation_outputs,
)


PROJECT_ROOT = Path(__file__).parents[1]


def _evidence(card_id: str, count: int = 4) -> list[dict]:
    return [
        {
            "url": f"https://www.reddit.com/r/bookkeeping/comments/{card_id}-{index}/thread",
            "subreddit": "bookkeeping",
            "candidate_summary": f"A recurring workflow summary for {card_id} item {index}.",
            "signal_contribution": {"total": 5 + index, "matches": {"workflow_signal": ["manual"]}},
            "channel": "public-web-search",
            "original_query": "site:reddit.com/r/bookkeeping recurring workflow manual",
            "discovery_method": "public-web-search+manual-page-review",
            "batch_id": "fixture-batch",
            "access_status": "accessible",
            "review_status": "reviewed",
        }
        for index in range(count)
    ]


def _card(card_id: str, cluster_id: str, workflow: str = "document_chasing", count: int = 4) -> dict:
    return {
        "card_id": card_id,
        "cluster_id": cluster_id,
        "title": f"r/bookkeeping: {workflow}",
        "target_user": "r/bookkeeping",
        "repeated_workflow": workflow,
        "core_pain": "The workflow repeats monthly and consumes manual coordination time.",
        "current_workaround": "Email reminders and spreadsheet tracking.",
        "alternatives": ["Spreadsheet", "Existing workflow software"],
        "unmet_need": "A focused status and reminder workflow.",
        "mvp_hypothesis": "A narrow workflow can be tested without storing source documents.",
        "evidence": _evidence(card_id, count),
    }


def _decisions(cards: list[dict], action: str = "validate") -> list[dict]:
    return [
        {
            "card_id": card["card_id"],
            "cluster_id": card["cluster_id"],
            "action": action,
            "reviewed_at": datetime(2026, 8, 10, 16, 30, tzinfo=timezone.utc).isoformat(),
        }
        for card in cards
    ]


def _summary(cards: list[dict]) -> dict:
    return {
        "batch_id": "fixture-batch",
        "gate_passed": True,
        "selected_card_ids": [card["card_id"] for card in cards],
    }


class ValidationPackTest(unittest.TestCase):
    def test_build_and_validate_selected_packs_with_traceable_evidence(self) -> None:
        cards = [_card("card-bookkeeping", "cluster-bookkeeping")]
        pack_set = build_validation_packs(cards, _decisions(cards), _summary(cards))

        result = validate_pack_set(pack_set, cards, _decisions(cards), _summary(cards))

        self.assertTrue(result.passed, result.errors)
        self.assertEqual(result.selected_card_ids, ("card-bookkeeping",))
        pack = pack_set.packs[0].to_dict()
        self.assertEqual(len(pack["evidence"]), 4)
        self.assertTrue(all(item["why_selected"] for item in pack["evidence"]))
        self.assertEqual(pack["status"], "planned")
        self.assertIn("score", pack["willingness_to_pay_boundary"])

    def test_selected_ids_must_be_one_to_three_and_match_review(self) -> None:
        cards = [_card("card-one", "cluster-one"), _card("card-two", "cluster-two")]
        decisions = _decisions(cards)
        summary = _summary(cards)
        pack_set = build_validation_packs(cards, decisions, summary)

        result = validate_pack_set(
            pack_set,
            cards,
            [{**decisions[0], "action": "collect-more-evidence"}, decisions[1]],
            summary,
        )

        self.assertFalse(result.passed)
        self.assertTrue(any("selected" in error for error in result.errors))

    def test_evidence_bounds_duplicate_and_cross_card_urls_fail(self) -> None:
        one = _card("card-one", "cluster-one")
        two = _card("card-two", "cluster-two")
        cards = [one, two]
        decisions = _decisions(cards)
        summary = _summary(cards)
        pack_set = build_validation_packs(cards, decisions, summary)

        too_few = replace(pack_set.packs[0], evidence=pack_set.packs[0].evidence[:2])
        result = validate_pack_set(replace(pack_set, packs=(too_few, pack_set.packs[1])), cards, decisions, summary)
        self.assertFalse(result.passed)
        self.assertTrue(any("3-5" in error for error in result.errors))

        too_many = replace(pack_set.packs[0], evidence=pack_set.packs[0].evidence + (pack_set.packs[0].evidence[0],))
        result = validate_pack_set(replace(pack_set, packs=(too_many, pack_set.packs[1])), cards, decisions, summary)
        self.assertFalse(result.passed)
        self.assertTrue(any("unique" in error or "3-5" in error for error in result.errors))

        duplicate = replace(pack_set.packs[0], evidence=(pack_set.packs[0].evidence[0],) * 3)
        result = validate_pack_set(replace(pack_set, packs=(duplicate, pack_set.packs[1])), cards, decisions, summary)
        self.assertFalse(result.passed)
        self.assertTrue(any("unique" in error for error in result.errors))

        cross_card = replace(
            pack_set.packs[1],
            evidence=(pack_set.packs[0].evidence[0], *pack_set.packs[1].evidence[1:]),
        )
        result = validate_pack_set(replace(pack_set, packs=(pack_set.packs[0], cross_card)), cards, decisions, summary)
        self.assertFalse(result.passed)
        self.assertTrue(any("card evidence" in error for error in result.errors))

    def test_required_validation_sections_fail_closed(self) -> None:
        cards = [_card("card-one", "cluster-one")]
        decisions = _decisions(cards)
        summary = _summary(cards)
        base = build_validation_packs(cards, decisions, summary)
        mutations = (
            ("counterevidence", replace(base.packs[0], counterevidence_and_risks=())),
            ("questions", replace(base.packs[0], validation_questions=())),
            ("pass criteria", replace(base.packs[0], pass_criteria=())),
            ("stop conditions", replace(base.packs[0], stop_conditions=())),
            ("distribution", replace(base.packs[0], distribution_channels=())),
            ("compliance", replace(base.packs[0], compliance_and_platform_dependencies=())),
            ("payment boundary", replace(base.packs[0], willingness_to_pay_boundary="")),
        )
        for name, pack in mutations:
            with self.subTest(name=name):
                result = validate_pack_set(replace(base, packs=(pack,)), cards, decisions, summary)
                self.assertFalse(result.passed)
                self.assertTrue(result.errors, name)

    def test_placeholder_and_completed_experiment_claims_fail(self) -> None:
        cards = [_card("card-one", "cluster-one")]
        decisions = _decisions(cards)
        summary = _summary(cards)
        base = build_validation_packs(cards, decisions, summary)

        placeholder = replace(base.packs[0], next_step="TBD")
        result = validate_pack_set(replace(base, packs=(placeholder,)), cards, decisions, summary)
        self.assertFalse(result.passed)
        self.assertTrue(any("placeholder" in error for error in result.errors))

        completed_experiment = dict(base.packs[0].experiment)
        completed_experiment["status"] = "completed"
        completed = replace(base.packs[0], experiment=completed_experiment)
        result = validate_pack_set(replace(base, packs=(completed,)), cards, decisions, summary)
        self.assertFalse(result.passed)
        self.assertTrue(any("planned" in error for error in result.errors))

    def test_atomic_outputs_and_existing_directory_are_safe(self) -> None:
        cards = [_card("card-one", "cluster-one")]
        decisions = _decisions(cards)
        summary = _summary(cards)
        pack_set = build_validation_packs(cards, decisions, summary)
        gate = validate_pack_set(pack_set, cards, decisions, summary)
        self.assertTrue(gate.passed, gate.errors)

        with tempfile.TemporaryDirectory() as tmpdir:
            output = Path(tmpdir) / "validation"
            write_validation_outputs(pack_set, gate, output)
            self.assertEqual(
                sorted(path.name for path in output.iterdir()),
                ["card-one.json", "card-one.md", "index.md", "manifest.json"],
            )
            marker = output / "marker.txt"
            marker.write_text("keep", encoding="utf-8")
            with self.assertRaises(ValidationPackError):
                write_validation_outputs(pack_set, gate, output)
            self.assertEqual(marker.read_text(encoding="utf-8"), "keep")

    def test_failed_gate_does_not_publish_a_partial_directory(self) -> None:
        cards = [_card("card-one", "cluster-one")]
        decisions = _decisions(cards)
        summary = _summary(cards)
        pack_set = build_validation_packs(cards, decisions, summary)
        invalid = replace(pack_set.packs[0], evidence=pack_set.packs[0].evidence[:2])
        invalid_set = replace(pack_set, packs=(invalid,))
        gate = validate_pack_set(invalid_set, cards, decisions, summary)
        self.assertFalse(gate.passed)

        with tempfile.TemporaryDirectory() as tmpdir:
            output = Path(tmpdir) / "not-published"
            with self.assertRaises(ValidationPackError):
                write_validation_outputs(invalid_set, gate, output)
            self.assertFalse(output.exists())

    def test_legacy_helper_remains_available(self) -> None:
        markdown = build_validation_pack(
            [
                {
                    "title": "Client document request tracker",
                    "target_user": "bookkeeping",
                    "core_pain": "Monthly document chasing is repeated and frustrating.",
                    "current_workaround": "Manual reminders and spreadsheets.",
                    "mvp_hypothesis": "A narrow client document request tracker.",
                    "evidence": [
                        {
                            "url": "https://www.reddit.com/r/bookkeeping/comments/abcd/client_docs/",
                            "subreddit": "bookkeeping",
                        }
                    ],
                }
            ]
        )

        self.assertIn("# Validation Pack", markdown)
        self.assertIn("Pass threshold", markdown)
        self.assertGreaterEqual(markdown.count("?"), 3)


class ValidationPackCliTest(unittest.TestCase):
    def test_prepare_validation_cli_publishes_formal_pack_set(self) -> None:
        cards = [_card("card-one", "cluster-one"), _card("card-two", "cluster-two")]
        decisions = _decisions(cards)
        summary = _summary(cards)
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            cards_path = root / "cards.json"
            decisions_path = root / "decisions.json"
            summary_path = root / "summary.json"
            output = root / "validation"
            cards_path.write_text(json.dumps(cards), encoding="utf-8")
            decisions_path.write_text(json.dumps(decisions), encoding="utf-8")
            summary_path.write_text(json.dumps(summary), encoding="utf-8")

            result = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "src.reddit_radar.cli",
                    "prepare-validation",
                    "--cards",
                    str(cards_path),
                    "--decisions",
                    str(decisions_path),
                    "--review-summary",
                    str(summary_path),
                    "--output-dir",
                    str(output),
                ],
                cwd=PROJECT_ROOT,
                capture_output=True,
                text=True,
                check=False,
            )

            self.assertEqual(result.returncode, 0, result.stderr)
            manifest = json.loads((output / "manifest.json").read_text(encoding="utf-8"))
            self.assertTrue(manifest["gate_passed"])
            self.assertEqual(manifest["selected_card_ids"], ["card-one", "card-two"])
            self.assertEqual(manifest["pack_count"], 2)

    def test_legacy_validation_pack_command_remains_available(self) -> None:
        cards = [_card("card-one", "cluster-one")]
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            cards_path = root / "cards.json"
            output = root / "legacy.md"
            cards_path.write_text(json.dumps(cards), encoding="utf-8")
            result = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "src.reddit_radar.cli",
                    "validation-pack",
                    "--input",
                    str(cards_path),
                    "--output",
                    str(output),
                ],
                cwd=PROJECT_ROOT,
                capture_output=True,
                text=True,
                check=False,
            )

            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("# Validation Pack", output.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
