import unittest

from src.reddit_radar.validation import CandidateValidationError, validate_candidate_rows


def _row(index: int) -> dict:
    return {
        "title": f"Workflow pain candidate {index}",
        "url": f"https://www.reddit.com/r/smallbusiness/comments/{index:04x}/workflow_pain_{index}/",
        "subreddit": "smallbusiness",
        "text": "Reviewer summary of a specific workflow pain and current workaround.",
    }


class CandidateValidationTest(unittest.TestCase):
    def test_validate_candidate_rows_accepts_thirty_reviewed_reddit_candidates(self) -> None:
        result = validate_candidate_rows([_row(index) for index in range(30)])

        self.assertEqual(result.candidate_count, 30)
        self.assertEqual(result.subreddit_count, 1)

    def test_validate_candidate_rows_requires_at_least_thirty_candidates(self) -> None:
        with self.assertRaises(CandidateValidationError) as context:
            validate_candidate_rows([_row(index) for index in range(29)])

        self.assertIn("at least 30", str(context.exception))

    def test_validate_candidate_rows_rejects_placeholder_or_non_reddit_urls(self) -> None:
        rows = [_row(index) for index in range(30)]
        rows[0]["url"] = "https://reddit.com/example/client-revisions"
        rows[1]["url"] = "https://example.com/not-reddit"

        with self.assertRaises(CandidateValidationError) as context:
            validate_candidate_rows(rows)

        message = str(context.exception)
        self.assertIn("placeholder", message)
        self.assertIn("Reddit URL", message)

    def test_validate_candidate_rows_requires_short_review_summary(self) -> None:
        rows = [_row(index) for index in range(30)]
        rows[0]["text"] = ""

        with self.assertRaises(CandidateValidationError) as context:
            validate_candidate_rows(rows)

        self.assertIn("short reviewer summary", str(context.exception))


if __name__ == "__main__":
    unittest.main()
