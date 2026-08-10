import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from test_pipeline import fixture_rows


PROJECT_ROOT = Path(__file__).parents[1]


class PipelineCliTest(unittest.TestCase):
    def test_run_mvp_cli_publishes_to_requested_batch_directory(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            input_path = root / "fixture.json"
            output_dir = root / "run-output"
            rows = [row | {"batch_id": "fixture-cli"} for row in fixture_rows()]
            input_path.write_text(json.dumps(rows), encoding="utf-8")

            result = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "src.reddit_radar.cli",
                    "run-mvp",
                    "--input",
                    str(input_path),
                    "--batch-id",
                    "fixture-cli",
                    "--output-dir",
                    str(output_dir),
                    "--require-real-data",
                    "--minimum-count",
                    "15",
                    "--maximum-count",
                    "15",
                ],
                cwd=PROJECT_ROOT,
                capture_output=True,
                text=True,
                check=False,
            )

            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("Published batch fixture-cli", result.stdout)
            self.assertTrue((output_dir / "manifest.json").exists())


if __name__ == "__main__":
    unittest.main()
