import unittest

from src.reddit_radar.canonicalization import canonicalize_reddit_url
from src.reddit_radar.intake import normalize_rows
from src.reddit_radar.models import CandidatePost


class CandidateContractTest(unittest.TestCase):
    def test_old_sample_and_nullable_metrics_are_compatible(self) -> None:
        candidate = CandidatePost.from_mapping(
            {
                "title": "Legacy sample",
                "url": "https://reddit.com/r/example/comments/abc/title/",
                "subreddit": "example",
                "score": None,
                "comments": None,
                "unknown": None,
            }
        )

        self.assertEqual(candidate.score, None)
        self.assertEqual(candidate.comments, None)
        self.assertEqual(candidate.title, "Legacy sample")
        self.assertEqual(candidate.access_status, "unknown")
        self.assertFalse(candidate.provenance_complete)

    def test_canonicalize_reddit_thread_url_removes_host_noise_query_and_slashes(self) -> None:
        canonical = canonicalize_reddit_url(
            "HTTP://old.reddit.com//r/bookkeeping//comments/abc123/title///?utm_source=x#comments"
        )

        self.assertEqual(
            canonical,
            "https://www.reddit.com/r/bookkeeping/comments/abc123/title",
        )

    def test_canonicalize_rejects_non_reddit_hosts(self) -> None:
        with self.assertRaises(ValueError):
            canonicalize_reddit_url("https://example.com/r/bookkeeping/comments/abc/title")

    def test_provenance_is_derived_and_input_boolean_is_ignored(self) -> None:
        row = {
            "title": "Reviewed candidate",
            "url": "https://www.reddit.com/r/bookkeeping/comments/abc/title",
            "subreddit": "bookkeeping",
            "text": "Short reviewed summary",
            "source": "fixture",
            "channel": "manual-import",
            "original_query": "client documents",
            "batch_id": "batch-1",
            "collected_at": "2026-08-10T00:00:00+00:00",
            "review_status": "reviewed",
            "access_status": "accessible",
            "provenance_complete": False,
        }

        result = normalize_rows([row], batch_id="batch-1")

        self.assertTrue(result.candidates[0].provenance_complete)
        self.assertEqual(result.candidates[0].access_status, "accessible")
        row.pop("channel")
        missing_field = normalize_rows([row], batch_id="batch-1")
        self.assertFalse(missing_field.candidates[0].provenance_complete)


if __name__ == "__main__":
    unittest.main()
