import tempfile
import unittest
from pathlib import Path

from src.reddit_radar.importing import CandidateImportError, import_candidates
from src.reddit_radar.storage import load_json, write_json


class CandidateImportTest(unittest.TestCase):
    def test_import_candidates_from_json_deduplicates_existing_urls(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            source = root / "incoming.json"
            destination = root / "candidates.json"
            write_json(
                destination,
                [
                    {
                        "title": "Existing candidate",
                        "url": "https://reddit.com/r/freelance/comments/abc/existing",
                        "subreddit": "freelance",
                        "text": "Existing summary",
                    }
                ],
            )
            write_json(
                source,
                [
                    {
                        "title": "Existing candidate duplicate",
                        "url": "https://reddit.com/r/freelance/comments/abc/existing",
                        "subreddit": "freelance",
                        "text": "Duplicate summary",
                    },
                    {
                        "title": "New candidate",
                        "url": "https://reddit.com/r/bookkeeping/comments/def/new",
                        "subreddit": "bookkeeping",
                        "text": "Client document reminder pain.",
                        "score": 12,
                        "comments": 7,
                    },
                ],
            )

            result = import_candidates(source, destination)

            self.assertEqual(result.imported, 1)
            self.assertEqual(result.skipped_duplicates, 1)
            rows = load_json(destination)
            self.assertEqual(len(rows), 2)
            self.assertEqual(rows[1]["title"], "New candidate")
            self.assertEqual(rows[1]["source"], "manual-import")
            self.assertEqual(rows[1]["access_status"], "unknown")

    def test_import_candidates_from_csv_requires_title_url_and_subreddit(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            source = root / "incoming.csv"
            destination = root / "candidates.json"
            source.write_text(
                "title,url,text\n"
                "Missing subreddit,https://reddit.com/r/smallbusiness/comments/ghi/post,Summary\n",
                encoding="utf-8",
            )

            with self.assertRaises(CandidateImportError) as context:
                import_candidates(source, destination)

            self.assertIn("subreddit", str(context.exception))


if __name__ == "__main__":
    unittest.main()
