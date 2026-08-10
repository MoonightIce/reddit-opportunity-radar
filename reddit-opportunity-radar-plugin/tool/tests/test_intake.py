import unittest

from src.reddit_radar.intake import dedupe_and_exclude, normalize_rows


def _row(index: int, *, url: str | None = None, text: str = "Manual client follow up") -> dict:
    return {
        "title": f"Candidate {index}",
        "url": url or f"https://reddit.com/r/bookkeeping/comments/{index:03d}/client_docs/",
        "subreddit": "bookkeeping",
        "text": text,
        "source": "fixture",
        "channel": "manual-import",
        "discovery_method": "fixture",
        "original_query": "client documents",
        "batch_id": "batch-fixture",
        "collected_at": "2026-08-10T00:00:00+00:00",
        "review_status": "reviewed",
        "score": None,
        "comments": None,
    }


class IntakeTest(unittest.TestCase):
    def test_normalize_rows_canonicalizes_and_marks_complete_provenance(self) -> None:
        result = normalize_rows(
            [_row(1, url="https://old.reddit.com//r/bookkeeping//comments/abc/title/?utm=x")],
            batch_id="batch-fixture",
        )

        self.assertEqual(result.invalid_count, 0)
        self.assertEqual(result.candidates[0].url, "https://www.reddit.com/r/bookkeeping/comments/abc/title")
        self.assertTrue(result.candidates[0].provenance_complete)
        self.assertEqual(result.candidates[0].access_status, "unknown")

    def test_dedupe_is_by_canonical_url_and_exclude_records_reason(self) -> None:
        result = normalize_rows(
            [
                _row(1, url="https://reddit.com/r/bookkeeping/comments/abc/title/"),
                _row(2, url="https://www.reddit.com/r/bookkeeping/comments/abc/title/?sort=top"),
                _row(3, text="This is a self promotion post"),
            ],
            batch_id="batch-fixture",
        )

        filtered = dedupe_and_exclude(result.candidates, exclude_patterns=["self promotion"])

        self.assertEqual(len(filtered.candidates), 1)
        self.assertEqual(filtered.duplicate_count, 1)
        self.assertEqual(filtered.excluded_count, 1)
        self.assertEqual(filtered.rejection_summary[0]["reason"], "duplicate_url")
        self.assertEqual(filtered.rejection_summary[1]["reason"], "exclude_pattern:self promotion")

    def test_existing_batch_url_is_deduplicated_after_canonicalization(self) -> None:
        result = normalize_rows([_row(1)], batch_id="batch-fixture")

        filtered = dedupe_and_exclude(
            result.candidates,
            existing_urls=["https://old.reddit.com/r/bookkeeping/comments/001/client_docs/?sort=top"],
        )

        self.assertEqual(filtered.candidates, ())
        self.assertEqual(filtered.duplicate_count, 1)

    def test_normalize_rejects_long_text_without_truncating_it(self) -> None:
        result = normalize_rows([_row(1, text="x" * 501)], batch_id="batch-fixture")

        self.assertEqual(result.invalid_count, 1)
        self.assertIn("500 characters", result.errors[0])

    def test_normalize_rejects_a_cross_batch_row(self) -> None:
        result = normalize_rows(
            [_row(1) | {"batch_id": "another-batch"}],
            batch_id="batch-fixture",
        )

        self.assertEqual(result.invalid_count, 1)
        self.assertIn("batch_id mismatch", result.errors[0])


if __name__ == "__main__":
    unittest.main()
