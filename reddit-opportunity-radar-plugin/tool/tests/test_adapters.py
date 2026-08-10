import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src.reddit_radar.intake import AdapterContext, AdapterError, ManualBatchAdapter, RedditOAuthSearchAdapter


class AdapterTest(unittest.TestCase):
    def test_manual_adapter_reads_csv_without_writing(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            path = Path(tmpdir) / "batch.csv"
            path.write_text("title,url,subreddit\nA,https://reddit.com/r/a/comments/1/t,a\n", encoding="utf-8")

            rows = ManualBatchAdapter().load(AdapterContext(path, "batch", 10))

            self.assertEqual(rows[0]["title"], "A")
            self.assertEqual(path.read_text(encoding="utf-8").count("A"), 1)

    def test_oauth_adapter_fails_closed_without_token(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            context = AdapterContext(Path(tmpdir) / "search.json", "batch", 10, "bookkeeping", "documents")
            with patch.dict(os.environ, {}, clear=True):
                with self.assertRaises(AdapterError) as error:
                    RedditOAuthSearchAdapter().load(context)

            self.assertIn("failed closed", str(error.exception))
            self.assertNotIn("token", str(error.exception).lower())


if __name__ == "__main__":
    unittest.main()
