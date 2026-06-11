import unittest

from src.reddit_radar.models import CandidatePost
from src.reddit_radar.scoring import score_candidate


class ScoringTest(unittest.TestCase):
    def test_score_candidate_flags_strong_workflow_pain(self) -> None:
        rules = {
            "weights": {
                "pain_intensity": 3,
                "alternative_dissatisfaction": 2,
                "paying_signal": 2,
                "frequency": 2,
                "evidence_quality": 2,
            },
            "keywords": {
                "pain_intensity": ["hate"],
                "alternative_dissatisfaction": ["overkill"],
                "paying_signal": ["pay for"],
            },
        }
        candidate = CandidatePost(
            title="I hate using overkill tools for client tracking",
            url="https://reddit.com/example",
            text="I would pay for a focused version.",
            score=80,
            comments=25,
        )

        scored = score_candidate(candidate, rules)

        self.assertEqual(scored.recommendation, "review-now")
        self.assertEqual(scored.matches["pain_intensity"], ["hate"])
        self.assertEqual(scored.matches["alternative_dissatisfaction"], ["overkill"])
        self.assertEqual(scored.matches["paying_signal"], ["pay for"])


if __name__ == "__main__":
    unittest.main()
