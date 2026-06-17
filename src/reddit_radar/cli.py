from __future__ import annotations

import argparse
from dataclasses import asdict
from datetime import date
from pathlib import Path

from .models import CandidatePost
from .opportunity import build_opportunity_card
from .scoring import score_candidate
from .storage import load_json, write_json


ROOT = Path(__file__).resolve().parents[2]
RAW_SAMPLE = ROOT / "data" / "raw" / "sample_candidates.json"
RAW_CANDIDATES = ROOT / "data" / "raw" / "candidates.json"
SCORED_CANDIDATES = ROOT / "data" / "processed" / "scored_candidates.json"
OPPORTUNITY_CARDS = ROOT / "data" / "processed" / "opportunity_cards.json"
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
        ),
        asdict(
            CandidatePost(
                title="Monthly client document chasing is a nightmare",
                url="https://reddit.com/example/bookkeeping-documents",
                subreddit="bookkeeping",
                text="Every month I manually remind clients for receipts and statements. Current portals feel bloated and too expensive for my small practice.",
                score=58,
                comments=24,
            )
        ),
        asdict(
            CandidatePost(
                title="My Shopify inventory reporting workflow is still manual",
                url="https://reddit.com/example/shopify-inventory",
                subreddit="shopify",
                text="I copy paste reports into a spreadsheet every week and would pay for a dashboard that catches issues before customers complain.",
                score=64,
                comments=28,
            )
        ),
        asdict(
            CandidatePost(
                title="Following up with real estate leads across tools is frustrating",
                url="https://reddit.com/example/realtor-follow-up",
                subreddit="realtors",
                text="Our CRM is overkill, reminders are clunky, and I constantly lose track of follow up after showings.",
                score=46,
                comments=22,
            )
        ),
        asdict(
            CandidatePost(
                title="Teacher admin work is eating my planning time",
                url="https://reddit.com/example/teacher-admin",
                subreddit="Teachers",
                text="I spend hours every week on grading notes, parent messages, and status updates. The process is manual and annoying.",
                score=51,
                comments=36,
            )
        ),
    ]
    write_json(RAW_SAMPLE, sample)
    print(f"Wrote {RAW_SAMPLE}")


def add_candidate(args: argparse.Namespace) -> None:
    existing = []
    if RAW_CANDIDATES.exists():
        existing = load_json(RAW_CANDIDATES)

    candidate = CandidatePost(
        title=args.title,
        url=args.url,
        subreddit=args.subreddit,
        source=args.source,
        text=args.text or "",
        score=args.score,
        comments=args.comments,
    )
    existing.append(asdict(candidate))
    write_json(RAW_CANDIDATES, existing)
    print(f"Added candidate to {RAW_CANDIDATES}")


def score_file(input_path: Path, output_path: Path) -> None:
    rules = load_json(SIGNALS)
    candidates = [CandidatePost(**item) for item in load_json(input_path)]
    scored = [score_candidate(candidate, rules) for candidate in candidates]
    output = [
        {
            "title": item.candidate.title,
            "url": item.candidate.url,
            "subreddit": item.candidate.subreddit,
            "source": item.candidate.source,
            "total": item.total,
            "recommendation": item.recommendation,
            "matches": item.matches,
            "candidate": asdict(item.candidate),
        }
        for item in scored
    ]
    write_json(output_path, output)
    print(f"Scored {len(output)} candidates into {output_path}")


def score_sample() -> None:
    score_file(RAW_SAMPLE, ROOT / "data" / "processed" / "sample_scored.json")


def build_cards(input_path: Path, output_path: Path, limit: int) -> None:
    rows = load_json(input_path)
    rules = load_json(SIGNALS)
    signals = []
    for row in rows:
        candidate = CandidatePost(**row["candidate"])
        signals.append(score_candidate(candidate, rules))

    ranked = sorted(signals, key=lambda item: item.total, reverse=True)
    cards = [
        build_opportunity_card(signal)
        for signal in ranked
        if signal.recommendation in {"review-now", "watch"}
    ][:limit]
    write_json(output_path, cards)
    print(f"Wrote {len(cards)} opportunity cards to {output_path}")


def report_from_files(scored_path: Path, cards_path: Path, report_path: Path) -> None:
    rows = load_json(scored_path)
    cards = load_json(cards_path) if cards_path.exists() else []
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
    lines.extend(["## Opportunity Cards", ""])
    for card in cards:
        lines.extend(
            [
                f"### {card['title']}",
                "",
                f"- Target user: {card['target_user']}",
                f"- Category: {card['problem_category']}",
                f"- Confidence: {card['confidence']}",
                f"- Next action: {card['next_action']}",
                f"- Core pain: {card['core_pain']}",
                f"- MVP hypothesis: {card['mvp_hypothesis']}",
                "",
            ]
        )
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text("\n".join(lines), encoding="utf-8")
    print(f"Wrote {report_path}")


def report() -> None:
    report_from_files(
        ROOT / "data" / "processed" / "sample_scored.json",
        OPPORTUNITY_CARDS,
        ROOT / "reports" / f"{date.today().isoformat()}-sample-report.md",
    )


def run_mvp(args: argparse.Namespace) -> None:
    input_path = Path(args.input)
    score_file(input_path, SCORED_CANDIDATES)
    build_cards(SCORED_CANDIDATES, OPPORTUNITY_CARDS, args.limit)
    report_from_files(
        SCORED_CANDIDATES,
        OPPORTUNITY_CARDS,
        ROOT / "reports" / f"{date.today().isoformat()}-opportunity-report.md",
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the Reddit Opportunity Radar workflow.")
    subparsers = parser.add_subparsers(dest="command", required=True)
    subparsers.add_parser("init-data")
    subparsers.add_parser("score-sample")
    subparsers.add_parser("report")
    add_parser = subparsers.add_parser("add-candidate")
    add_parser.add_argument("--title", required=True)
    add_parser.add_argument("--url", required=True)
    add_parser.add_argument("--subreddit", required=True)
    add_parser.add_argument("--text", default="")
    add_parser.add_argument("--source", default="manual")
    add_parser.add_argument("--score", type=int, default=0)
    add_parser.add_argument("--comments", type=int, default=0)

    score_parser = subparsers.add_parser("score")
    score_parser.add_argument("--input", default=str(RAW_CANDIDATES))
    score_parser.add_argument("--output", default=str(SCORED_CANDIDATES))

    cards_parser = subparsers.add_parser("cards")
    cards_parser.add_argument("--input", default=str(SCORED_CANDIDATES))
    cards_parser.add_argument("--output", default=str(OPPORTUNITY_CARDS))
    cards_parser.add_argument("--limit", type=int, default=10)

    mvp_parser = subparsers.add_parser("run-mvp")
    mvp_parser.add_argument("--input", default=str(RAW_SAMPLE))
    mvp_parser.add_argument("--limit", type=int, default=10)
    args = parser.parse_args()

    if args.command == "init-data":
        init_data()
    elif args.command == "score-sample":
        score_sample()
    elif args.command == "report":
        report()
    elif args.command == "add-candidate":
        add_candidate(args)
    elif args.command == "score":
        score_file(Path(args.input), Path(args.output))
    elif args.command == "cards":
        build_cards(Path(args.input), Path(args.output), args.limit)
    elif args.command == "run-mvp":
        run_mvp(args)


if __name__ == "__main__":
    main()
