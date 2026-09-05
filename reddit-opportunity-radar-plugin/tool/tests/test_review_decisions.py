import unittest
from datetime import datetime, timezone
from pathlib import Path
import tempfile
import json

from src.reddit_radar.review_decisions import (
    ReviewDecisionError,
    select_cards_for_validation,
    validate_review,
    write_decision_template,
)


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


def _cards(count: int = 10) -> list[dict]:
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
        for index in range(count)
    ]


def _decision(card: dict, *, action: str = "collect-more-evidence", score: int = 1) -> dict:
    return {
        "card_id": card["card_id"],
        "cluster_id": card["cluster_id"],
        "action": action,
        "rationale": "Specific evidence review identifies a repeatable workflow but not buyer proof yet; owner preference unknown.",
        "reviewed_at": datetime.now(timezone.utc).isoformat(),
        "reviewer": "owner",
        "cluster_assessment": {
            "assessment": "coherent",
            "rationale": "Members share one exact persona and workflow.",
            "false_merge_urls": [],
            "missed_merge_cluster_ids": [],
        },
        "evidence_assessment": {
            "independent_url_count": 3,
            "specific_workflow": True,
            "workaround_present": True,
            "buyer_signal": False,
            "payment_signal": False,
            "counterevidence": ["No direct willingness-to-pay evidence."],
            "risks": ["Evidence is public discussion, not customer interviews."],
        },
        "scorecard": {dimension: score for dimension in DIMENSIONS},
        "overrides": {},
        "next_validation_reason": "Interview target users about frequency, workaround, and budget.",
    }


def _passed_market_validation() -> dict:
    observed_at = datetime.now(timezone.utc).isoformat()
    metric = {
        "keyword": "remote accounts payable workflow",
        "provider": "Semrush",
        "country": "US",
        "device": "desktop",
        "observed_at": observed_at,
    }
    return {
        "status": "passed",
        "preregistration": {
            "keyword_cluster": "remote accounts payable workflow",
            "target_market": "US construction bookkeeping firms",
            "business_model": "B2B inbound",
            "pass_threshold": "All four fields present and commercial SERP evidence.",
            "registered_at": observed_at,
        },
        "search_volume": {**metric, "value": 90},
        "kd": {**metric, "value": 24},
        "cpc": {**metric, "value": 8.5, "currency": "USD"},
        "serp_commercial_intent": {
            "manual_review": True,
            "query": "remote accounts payable workflow",
            "locale": "en-US",
            "classification": "commercial",
            "observed_at": observed_at,
        },
    }


def _observations(count: int = 5) -> list[dict]:
    types = ("scoring", "clustering", "template", "channel", "scoring")
    return [
        {
            "type": types[index],
            "finding": f"Finding {index} is grounded in the formal output.",
            "evidence_ref": f"card-{index}; https://www.reddit.com/r/bookkeeping/comments/{index}01/thread",
            "proposed_change": "Keep the current gate and add targeted validation evidence.",
        }
        for index in range(count)
    ]


class ReviewDecisionsTest(unittest.TestCase):
    def test_select_cards_for_validation_uses_validate_and_prototype_actions(self) -> None:
        cards = [
            {"title": "Client document tracker", "target_user": "bookkeeping"},
            {"title": "Inventory report monitor", "target_user": "shopify"},
            {"title": "Generic productivity idea", "target_user": "productivity"},
        ]
        decisions = [
            {"title": "Client document tracker", "action": "validate", "notes": "Repeated workflow pain."},
            {
                "title": "Inventory report monitor",
                "action": "prototype",
                "notes": "Strong workflow fit.",
                "market_validation": _passed_market_validation(),
            },
            {"title": "Generic productivity idea", "action": "discard", "notes": "Too broad."},
        ]

        selected = select_cards_for_validation(cards, decisions)

        self.assertEqual([card["title"] for card in selected], ["Client document tracker", "Inventory report monitor"])
        self.assertEqual(selected[0]["review_notes"], "Repeated workflow pain.")

    def test_select_cards_for_validation_rejects_unknown_actions(self) -> None:
        cards = [{"title": "Client document tracker", "target_user": "bookkeeping"}]
        decisions = [{"title": "Client document tracker", "action": "maybe"}]

        with self.assertRaises(ReviewDecisionError) as context:
            select_cards_for_validation(cards, decisions)

        self.assertIn("maybe", str(context.exception))

    def test_template_uses_card_id_and_leaves_action_empty(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            output = Path(tmpdir) / "template.json"
            write_decision_template(_cards(2), output)
            template = json.loads(output.read_text(encoding="utf-8"))

        self.assertEqual([row["card_id"] for row in template], ["card-0", "card-1"])
        self.assertTrue(all(row["action"] == "" for row in template))
        self.assertTrue(all(row["rationale"] == "" for row in template))
        self.assertTrue(all("title" not in row for row in template))

    def test_formal_gate_accepts_complete_coverage_and_computes_total(self) -> None:
        cards = _cards(10)
        decisions = []
        for index, card in enumerate(cards):
            decision = _decision(
                card,
                action="validate" if index < 3 else "collect-more-evidence",
                score=2 if index < 3 else 1,
            )
            if index >= 3:
                decision["scorecard"]["pain"] = 2
            decisions.append(decision)

        result = validate_review(cards, decisions, _observations())

        self.assertTrue(result.passed)
        self.assertEqual(result.coverage, {"cards": 10, "decisions": 10, "missing": [], "extra": [], "duplicate": []})
        self.assertEqual(result.selected_card_ids, tuple(card["card_id"] for card in cards[:3]))
        self.assertEqual(result.score_totals["card-0"], 16)
        self.assertEqual(result.observations_count, 5)
        self.assertEqual(result.normalized_decisions[0]["scorecard"]["total"], 16)

    def test_formal_gate_rejects_missing_extra_duplicate_title_only_and_legacy_watch(self) -> None:
        cards = _cards(10)
        cases = [
            ([_decision(card) for card in cards[:-1]], "missing card decisions"),
            ([_decision(card) for card in cards] + [_decision({"card_id": "extra", "cluster_id": "extra"})], "extra card decisions"),
            ([_decision(card) for card in cards[:9]] + [_decision(cards[9]), _decision(cards[9])], "duplicate decision card_id"),
            ([{**_decision(card), "card_id": "", "title": card["title"]} for card in cards], "missing card_id"),
            ([_decision(card, action="watch") for card in cards], "legacy action 'watch'"),
        ]

        for decisions, expected in cases:
            with self.subTest(expected=expected):
                result = validate_review(cards, decisions, _observations())
                self.assertFalse(result.passed)
                self.assertTrue(any(expected in error for error in result.errors), result.errors)

    def test_score_total_is_computed_and_upward_override_is_rejected(self) -> None:
        cards = _cards(10)
        decisions = [_decision(card, action="prototype", score=1) for card in cards]
        decisions[0]["scorecard"]["total"] = 24

        result = validate_review(cards, decisions, _observations())

        self.assertFalse(result.passed)
        self.assertTrue(any("upward override" in error for error in result.errors))
        self.assertEqual(result.score_totals["card-0"], 8)

    def test_formal_gate_rejects_prototype_without_passed_market_validation(self) -> None:
        cards = _cards(10)
        decisions = []
        for index, card in enumerate(cards):
            if index < 3:
                decisions.append(_decision(card, action="prototype", score=3))
            else:
                decision = _decision(card, score=1)
                decision["scorecard"]["pain"] = 2
                decisions.append(decision)

        result = validate_review(cards, decisions, _observations())

        self.assertFalse(result.passed)
        self.assertTrue(any("prototype requires passed market validation" in error for error in result.errors))

    def test_formal_gate_accepts_prototype_with_complete_market_validation(self) -> None:
        cards = _cards(10)
        decisions = []
        for index, card in enumerate(cards):
            if index < 3:
                decision = _decision(card, action="prototype", score=3)
                decision["market_validation"] = _passed_market_validation()
            else:
                decision = _decision(card, score=1)
                decision["scorecard"]["pain"] = 2
            decisions.append(decision)

        result = validate_review(cards, decisions, _observations())

        self.assertTrue(result.passed, result.errors)
        self.assertEqual(result.selected_card_ids, tuple(card["card_id"] for card in cards[:3]))

    def test_downward_override_requires_a_reason(self) -> None:
        cards = _cards(10)
        decisions = [_decision(card, action="discard", score=2) for card in cards]

        result = validate_review(cards, decisions, _observations())
        self.assertFalse(result.passed)
        self.assertTrue(any("downward override" in error for error in result.errors))

        for decision in decisions:
            decision["overrides"] = {"direction": "downward", "reason": "No reachable buyer and platform access risk."}
        result = validate_review(cards, decisions, _observations())
        self.assertFalse(result.passed)
        self.assertTrue(any("selected action count" in error for error in result.errors))

    def test_observation_and_selection_gate_is_fail_closed(self) -> None:
        cards = _cards(10)
        decisions = [_decision(card) for card in cards]

        result = validate_review(cards, decisions, _observations(4))

        self.assertFalse(result.passed)
        self.assertTrue(any("at least 5 observations" in error for error in result.errors))
        self.assertTrue(any("selected action count" in error for error in result.errors))


if __name__ == "__main__":
    unittest.main()
