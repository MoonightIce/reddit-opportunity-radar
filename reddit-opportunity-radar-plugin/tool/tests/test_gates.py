import unittest

from src.reddit_radar.gates import DataQualityGateError, validate_real_batch
from src.reddit_radar.models import CandidatePost


def _candidate(index: int, subreddit: str = "bookkeeping", *, reviewed: bool = True) -> CandidatePost:
    return CandidatePost(
        title=f"Recurring client document workflow {index}",
        url=f"https://www.reddit.com/r/{subreddit}/comments/{index:04x}/client_docs",
        subreddit=subreddit,
        source="fixture-source",
        text="Reviewed summary of a recurring document workflow and its workaround.",
        channel="manual-import",
        original_query="client documents",
        discovery_method="fixture",
        batch_id="fixture-batch",
        review_status="reviewed" if reviewed else "pending",
        access_status="accessible",
        score=12,
        comments=4,
        created_at="2026-08-10T00:00:00+00:00",
        collected_at="2026-08-10T00:00:00+00:00",
        provenance_complete=True,
    )


def _valid_batch(count: int = 80) -> list[CandidatePost]:
    subreddits = ["bookkeeping", "freelance", "shopify"]
    return [_candidate(index, subreddits[index % len(subreddits)]) for index in range(count)]


class RealDataGateTest(unittest.TestCase):
    def test_default_gate_accepts_eighty_candidates_across_three_subreddits(self) -> None:
        result = validate_real_batch(_valid_batch())

        self.assertEqual(result.candidate_count, 80)
        self.assertEqual(result.subreddit_count, 3)

    def test_gate_rejects_below_minimum_and_above_maximum(self) -> None:
        with self.assertRaises(DataQualityGateError) as low:
            validate_real_batch(_valid_batch(79))
        self.assertIn("at least 80", str(low.exception))

        with self.assertRaises(DataQualityGateError) as high:
            validate_real_batch(_valid_batch(121))
        self.assertIn("at most 120", str(high.exception))

    def test_gate_rejects_single_subreddit_over_sixty_percent(self) -> None:
        rows = [_candidate(index, "bookkeeping") for index in range(49)]
        rows.extend(_candidate(index + 49, "freelance") for index in range(20))
        rows.extend(_candidate(index + 69, "shopify") for index in range(11))

        with self.assertRaises(DataQualityGateError) as context:
            validate_real_batch(rows)

        self.assertIn("60%", str(context.exception))

    def test_gate_allows_missing_optional_created_at(self) -> None:
        rows = _valid_batch(3)
        rows[0] = CandidatePost(**{**rows[0].as_dict(), "created_at": None})

        result = validate_real_batch(
            rows, minimum_count=3, maximum_count=3, expected_batch_id="fixture-batch"
        )

        self.assertEqual(result.candidate_count, 3)

    def test_gate_lists_review_provenance_summary_and_created_at_problems(self) -> None:
        candidate = _candidate(1, reviewed=False)
        candidate = CandidatePost(
            **{
                **candidate.as_dict(),
                "text": "Reviewer summary needed: sample candidate",
                "original_query": "",
                "discovery_method": "",
                "created_at": "not-a-date",
            }
        )

        with self.assertRaises(DataQualityGateError) as context:
            validate_real_batch(
                [candidate],
                minimum_count=1,
                maximum_count=1,
                expected_batch_id="fixture-batch",
            )

        message = str(context.exception)
        self.assertIn("review_status=reviewed", message)
        self.assertIn("complete provenance", message)
        self.assertIn("placeholder/sample/promotion", message)
        self.assertIn("created_at", message)

    def test_gate_rejects_a_cross_batch_candidate(self) -> None:
        candidate = CandidatePost(
            **{**_candidate(1).as_dict(), "batch_id": "other-batch"}
        )

        with self.assertRaises(DataQualityGateError) as context:
            validate_real_batch(
                [candidate], minimum_count=1, maximum_count=1, expected_batch_id="fixture-batch"
            )

        self.assertIn("does not match expected", str(context.exception))

    def test_gate_rejects_non_accessible_evidence_statuses(self) -> None:
        for access_status in ("unknown", "unavailable", "restricted"):
            with self.subTest(access_status=access_status):
                candidate = CandidatePost(
                    **{**_candidate(1).as_dict(), "access_status": access_status}
                )

                with self.assertRaises(DataQualityGateError) as context:
                    validate_real_batch(
                        [candidate],
                        minimum_count=1,
                        maximum_count=1,
                        expected_batch_id="fixture-batch",
                    )

                self.assertIn("access_status must be accessible", str(context.exception))

    def test_gate_rejects_noncanonical_and_placeholder_thread_urls(self) -> None:
        candidate = _candidate(1, "bookkeeping")
        candidate = CandidatePost(
            **{
                **candidate.as_dict(),
                "url": "https://reddit.com/r/example/comments/post_id/placeholder/",
            }
        )

        with self.assertRaises(DataQualityGateError) as context:
            validate_real_batch([candidate], minimum_count=1, maximum_count=1)

        message = str(context.exception)
        self.assertIn("not canonical", message)
        self.assertIn("placeholder/sample", message)


if __name__ == "__main__":
    unittest.main()
