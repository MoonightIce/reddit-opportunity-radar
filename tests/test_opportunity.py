import unittest

from src.reddit_radar.models import CandidatePost
from src.reddit_radar.opportunity import build_opportunity_card
from src.reddit_radar.scoring import score_candidate


class OpportunityCardTest(unittest.TestCase):
    def test_build_opportunity_card_from_scored_signal(self) -> None:
        rules = {
            "weights": {
                "pain_intensity": 3,
                "workflow_signal": 1,
                "paying_signal": 2,
            },
            "thresholds": {
                "review_now": 5,
                "watch": 3,
            },
            "keywords": {
                "pain_intensity": ["hate"],
                "workflow_signal": ["spreadsheet"],
                "paying_signal": ["pay for"],
            },
        }
        candidate = CandidatePost(
            title="I hate tracking client work in spreadsheets",
            url="https://reddit.com/example",
            subreddit="freelance",
            text="I would pay for a simpler workflow.",
        )
        signal = score_candidate(candidate, rules)

        card = build_opportunity_card(signal)

        self.assertEqual(card["recommendation"], "review-now")
        self.assertEqual(card["target_user"], "freelance")
        self.assertEqual(card["next_action"], "interview")
        self.assertEqual(card["evidence"][0]["url"], "https://reddit.com/example")
        self.assertEqual(card["evidence"][0]["access_status"], "unknown")


if __name__ == "__main__":
    unittest.main()
