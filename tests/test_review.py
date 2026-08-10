import unittest

from src.reddit_radar.review import build_review_notes


class ReviewNotesTest(unittest.TestCase):
    def test_build_review_notes_summarizes_report_and_checklist(self) -> None:
        scored_rows = [
            {
                "title": "Client documents are a monthly nightmare",
                "url": "https://reddit.com/r/bookkeeping/comments/abc/post",
                "subreddit": "bookkeeping",
                "total": 16,
                "recommendation": "review-now",
                "matches": {"pain_intensity": ["nightmare"], "frequency": ["20+ comments"]},
            },
            {
                "title": "Inventory spreadsheet workaround",
                "url": "https://reddit.com/r/shopify/comments/def/post",
                "subreddit": "shopify",
                "total": 8,
                "recommendation": "watch",
                "matches": {"workflow_signal": ["spreadsheet"]},
            },
        ]
        cards = [
            {
                "title": "Client documents are a monthly nightmare",
                "target_user": "bookkeeping",
                "next_action": "interview",
                "evidence": [{"url": "https://reddit.com/r/bookkeeping/comments/abc/post"}],
            }
        ]

        notes = build_review_notes(scored_rows, cards)

        self.assertIn("Candidates reviewed: 2", notes)
        self.assertIn("Opportunity cards: 1", notes)
        self.assertIn("review-now: 1", notes)
        self.assertIn("watch: 1", notes)
        self.assertIn("Client documents are a monthly nightmare", notes)
        self.assertGreaterEqual(notes.count("- [ ]"), 5)


if __name__ == "__main__":
    unittest.main()
