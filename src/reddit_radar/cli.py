from __future__ import annotations

import argparse
from dataclasses import asdict
from datetime import date
from pathlib import Path

from .models import CandidatePost
from .scoring import score_candidate
from .storage import load_json, write_json


ROOT = Path(__file__).resolve().parents[2]
RAW_SAMPLE = ROOT / "data" / "raw" / "sample_candidates.json"
SIGNALS = ROOT / "config" / "signals.json"


def init_data() -> None:
    sample = [
        asdict(
            CandidatePost(
                title="I still track client revisions in a spreadsheet and hate it",
                url="https://reddit.com/example/client-revisions",
                subreddit="freelance",
                text="Every project becomes manual copy paste across email, docs, and invoices. I would pay for something simpler than a full project management suite.",
                score=73,
                comments=31,
            )
        )
    ]
    write_json(RAW_SAMPLE, sample)
    print(f"Wrote {RAW_SAMPLE}")


def score_sample() -> None:
    rules = load_json(SIGNALS)
    candidates = [CandidatePost(**item) for item in load_json(RAW_SAMPLE)]
    scored = [score_candidate(candidate, rules) for candidate in candidates]
    output = [
        {
            "title": item.candidate.title,
            "url": item.candidate.url,
            "subreddit": item.candidate.subreddit,
            "total": item.total,
            "recommendation": item.recommendation,
            "matches": item.matches,
        }
        for item in scored
    ]
    write_json(ROOT / "data" / "processed" / "sample_scored.json", output)
    print("Scored sample candidates")


def report() -> None:
    processed = ROOT / "data" / "processed" / "sample_scored.json"
    rows = load_json(processed)
    path = ROOT / "reports" / f"{date.today().isoformat()}-sample-report.md"
    lines = [
        f"# Reddit Opportunity Radar Report - {date.today().isoformat()}",
        "",
        "## Top Signals",
        "",
    ]
    for row in rows:
        lines.extend(
            [
                f"### {row['title']}",
                "",
                f"- Subreddit: r/{row['subreddit']}",
                f"- Score: {row['total']}",
                f"- Recommendation: {row['recommendation']}",
                f"- URL: {row['url']}",
                f"- Matches: {row['matches']}",
                "",
            ]
        )
    path.write_text("\n".join(lines), encoding="utf-8")
    print(f"Wrote {path}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the Reddit Opportunity Radar workflow.")
    subparsers = parser.add_subparsers(dest="command", required=True)
    subparsers.add_parser("init-data")
    subparsers.add_parser("score-sample")
    subparsers.add_parser("report")
    args = parser.parse_args()

    if args.command == "init-data":
        init_data()
    elif args.command == "score-sample":
        score_sample()
    elif args.command == "report":
        report()


if __name__ == "__main__":
    main()

