import argparse
import tempfile
import unittest
from pathlib import Path

from src.reddit_radar.cli import run_mvp
from src.reddit_radar.storage import write_json
from src.reddit_radar.validation import CandidateValidationError


class CliWorkflowTest(unittest.TestCase):
    def test_run_mvp_can_require_real_candidate_data(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            input_path = Path(tmpdir) / "sample.json"
            write_json(
                input_path,
                [
                    {
                        "title": "Placeholder sample",
                        "url": "https://reddit.com/example/placeholder",
                        "subreddit": "freelance",
                        "text": "Sample workflow pain.",
                    }
                ],
            )
            args = argparse.Namespace(input=str(input_path), limit=10, require_real_data=True)

            with self.assertRaises(CandidateValidationError):
                run_mvp(args)


if __name__ == "__main__":
    unittest.main()
