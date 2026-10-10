from __future__ import annotations

import argparse
import functools
import datetime as _dt
import json
import sys
from dataclasses import asdict
from datetime import date
from pathlib import Path

from .acceptance import AcceptanceConfig, AcceptanceRecordError, accept_mvp, write_acceptance_record
from .collection_plan import build_collection_plan, write_collection_plan
from .discovery_plan import (
    DiscoveryPlanError,
    build_discovery_plan,
    build_discovery_plan_from_seed,
    write_discovery_plan,
)
from .discovery_continue import DiscoveryContinueError, continue_public_web_search
from .discovery_acceptance import (
    DiscoveryAcceptanceError,
    accept_discovery,
    write_discovery_acceptance,
)
from .discovery_run import DiscoveryRunError, run_discovery
from .page_review import PageReviewError, continue_page_review
from .keyword_cluster import KeywordClusterError, continue_keyword_cluster
from .market_gate_rules import (
    MarketGateRulesError,
    continue_market_gate_rules,
)
from .market_evidence import MarketEvidenceError, continue_market_evidence
from .keyword_import import KeywordImportError, import_semrush_exports
from .keyword_planner import (
    KeywordPlannerError,
    convert_planner_export,
    load_kd_sidecar,
)
from .competitor_scan import (
    CompetitorScanError,
    page_inventory,
    ranked_keywords,
    sitemap_urls,
    slug_keywords,
)
from .metric_export import build_kd_worklist, write_canonical_csv
from .serp_scan import SerpScanError, scan as serp_scan_query, suppression
from .new_word_watch import (
    DEFAULT_LAB_HANDLES,
    DEFAULT_X_CURATORS,
    DEFAULT_SEEDS,
    _cached_registered,
    SEEDS_PER_RUN,
    PLAY_SEEDS,
    TOOL_PHRASE_SEEDS,
    as_leads,
    build_kind,
    collect_hf_trending,
    collect_steam,
    collect_suggest_new,
    collect_trends,
    collect_x_labs,
    collect_x_links,
    collect_x_trends,
    enrich,
    load_state,
    notify,
    rdap_registered,
    run_once,
    seed_batch,
    summary_markdown,
    trends_newness,
    x_reader,
)
from .metrics_api import (
    MAX_KEYWORDS_PER_REQUEST,
    MetricsApiConfigError,
    MetricsApiError,
    fetch_search_volume,
    monthly_series,
    require_credentials,
    rows_from_results,
    year_over_year,
)
from .trend_screen import TrendScreenError, screen_candidates, write_screen
from .trend_api import browser_getter, compare_terms, fetch_rising_queries, fetch_series
from .cdp import CdpError, PageSession, _version
from .keyword_levers import KeywordLeverError, propose_levers, write_levers
from .keyword_family import (
    KeywordFamilyError,
    build_family_tree,
    load_metrics,
    write_family_tree,
)
from .keyword_source import (
    KeywordSourceError,
    collect_candidates,
    write_keyword_candidates,
)
from .serp_verification import (
    SerpVerificationError,
    build_verification_template,
    import_serp_verification,
)
from .keyword_plan import (
    KeywordPlanError,
    build_keyword_plan,
    write_keyword_plan,
)
from .importing import CandidateImportError, import_candidates
from .knowledge_base import (
    KnowledgeBaseError,
    format_status,
    inspect_knowledge_base,
    link_knowledge_base,
)
from .models import CandidatePost
from .opportunity import build_opportunity_card
from .pipeline import PipelineError, RunConfig, run as run_batch_pipeline
from .review import write_review_notes
from .review_decisions import (
    ReviewDecisionError,
    load_selected_cards,
    validate_review,
    write_decision_template,
    write_review_outputs,
)
from .reddit_api import RedditApiConfigError, collect_search_candidates, require_bearer_token, write_candidates
from .scoring import score_candidate
from .storage import load_json, write_json
from .validation import CandidateValidationError, validate_candidate_file
from .validation_pack import (
    ValidationPackError,
    build_validation_packs,
    validate_pack_set,
    write_validation_pack,
    write_validation_outputs,
)


ROOT = Path(__file__).resolve().parents[2]
RAW_SAMPLE = ROOT / "data" / "raw" / "sample_candidates.json"
RAW_CANDIDATES = ROOT / "data" / "raw" / "candidates.json"
SCORED_CANDIDATES = ROOT / "data" / "processed" / "scored_candidates.json"
OPPORTUNITY_CARDS = ROOT / "data" / "processed" / "opportunity_cards.json"
SIGNALS = ROOT / "config" / "signals.json"
SOURCES = ROOT / "config" / "sources.json"


class _DuplicateJSONKey(ValueError):
    """Raised when a seed-plan JSON object contains an ambiguous key."""


def _strict_json_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise _DuplicateJSONKey(f"duplicate JSON key: {key}")
        result[key] = value
    return result


def _load_seed_json(path: Path) -> object:
    """Load a seed plan with duplicate-key rejection at every object depth."""
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle, object_pairs_hook=_strict_json_object)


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


def import_candidate_file(args: argparse.Namespace) -> None:
    result = import_candidates(Path(args.input), Path(args.output), args.source)
    print(
        f"Imported {result.imported} candidates into {result.destination} "
        f"({result.skipped_duplicates} duplicate URLs skipped)"
    )


def validate_candidate_input(args: argparse.Namespace) -> None:
    result = validate_candidate_file(Path(args.input), args.minimum_count)
    print(
        f"Validated {result.candidate_count} candidates "
        f"across {result.subreddit_count} subreddits"
    )


def validation_pack(args: argparse.Namespace) -> None:
    if args.decisions:
        cards = load_selected_cards(Path(args.input), Path(args.decisions))
    else:
        cards = load_json(Path(args.input))
    output_path = Path(args.output) if args.output else ROOT / "reports" / f"{date.today().isoformat()}-validation-pack.md"
    write_validation_pack(cards, output_path, args.limit)
    print(f"Wrote {output_path}")


def prepare_validation(args: argparse.Namespace) -> int:
    try:
        cards = load_json(Path(args.cards))
        decisions = load_json(Path(args.decisions))
        review_summary = load_json(Path(args.review_summary))
        if not isinstance(cards, list):
            raise ValidationPackError("cards input must be a JSON array")
        if not isinstance(decisions, (list, dict)):
            raise ValidationPackError("decisions input must be a JSON array or decisions object")
        if not isinstance(review_summary, dict):
            raise ValidationPackError("review summary must be a JSON object")
        pack_set = build_validation_packs(cards, decisions, review_summary)
        gate = validate_pack_set(pack_set, cards, decisions, review_summary)
        if not gate.passed:
            print("validation-pack Gate failed:", file=sys.stderr)
            for error in gate.errors:
                print(f"- {error}", file=sys.stderr)
            return 2
        output_dir = write_validation_outputs(pack_set, gate, Path(args.output_dir))
    except (OSError, ValueError, ValidationPackError) as exc:
        print(f"prepare-validation failed: {exc}", file=sys.stderr)
        return 2
    print(f"Published validation packs to {output_dir}")
    return 0


def mvp_accept(args: argparse.Namespace) -> int:
    config = AcceptanceConfig(
        collection_dir=Path(args.collection_dir),
        run_dir=Path(args.run_dir),
        review_dir=Path(args.review_dir),
        validation_dir=Path(args.validation_dir),
        code_root=Path(args.code_root),
        output=Path(args.output) if args.output else None,
    )
    try:
        result = accept_mvp(config)
        if config.output:
            write_acceptance_record(result, config.output)
    except (OSError, ValueError, AcceptanceRecordError) as exc:
        print(f"mvp-accept failed: {exc}", file=sys.stderr)
        return 2
    print(
        f"MVP acceptance passed={str(result.passed).lower()} "
        f"commit={result.commit} branch={result.branch}"
    )
    for name, gate in result.gates.items():
        print(f"- {name}: {str(gate.get('passed', False)).lower()}")
    return 0 if result.passed else 2


def collection_plan(args: argparse.Namespace) -> None:
    sources = load_json(Path(args.sources))
    plan = build_collection_plan(sources, args.target_count)
    output_path = Path(args.output) if args.output else ROOT / "reports" / f"{date.today().isoformat()}-collection-plan.md"
    write_collection_plan(plan, output_path)
    print(f"Wrote {output_path}")


def discover_plan(args: argparse.Namespace) -> int:
    try:
        if args.seed_plan:
            seed = _load_seed_json(Path(args.seed_plan))
            plan = build_discovery_plan_from_seed(
                seed,
                batch_id=args.batch_id,
                channels=args.channels,
            )
        else:
            sources_path = Path(args.sources or SOURCES)
            sources = load_json(sources_path)
            if not isinstance(sources, dict):
                raise DiscoveryPlanError("sources configuration must be an object")
            plan = build_discovery_plan(
                sources,
                batch_id=args.batch_id,
                channels=args.channels,
                country=args.country or "US",
                locale=args.locale or "en-US",
            )
        manifest = write_discovery_plan(plan, Path(args.output_dir))
    except (OSError, ValueError, DiscoveryPlanError) as exc:
        print(f"discover plan failed: {exc}", file=sys.stderr)
        return 2
    print(
        f"Published discovery plan {plan['batch_id']} to {args.output_dir} "
        f"({plan['counts']['entries']} entries, manifest {manifest['manifest_digest']})"
    )
    return 0


def discover_run(args: argparse.Namespace) -> int:
    try:
        result = run_discovery(
            Path(args.plan_dir),
            Path(args.output_dir),
            manual_input=Path(args.manual_input) if args.manual_input else None,
        )
    except (OSError, ValueError, DiscoveryRunError) as exc:
        print(f"discover run failed: {exc}", file=sys.stderr)
        return 2
    print(
        f"Published discovery run {result.stage_manifest['batch_id']} to {args.output_dir} "
        f"state={result.stage_manifest['state']}"
    )
    return 0


def discover_continue(args: argparse.Namespace) -> int:
    try:
        if args.receipt_kind == "keyword-cluster":
            result = continue_keyword_cluster(
                Path(args.run_dir), Path(args.receipt), Path(args.output_dir)
            )
        elif args.receipt_kind == "market-gate-rules":
            result = continue_market_gate_rules(
                Path(args.run_dir), Path(args.receipt), Path(args.output_dir)
            )
        elif args.receipt_kind == "market-evidence":
            result = continue_market_evidence(
                Path(args.run_dir), Path(args.receipt), Path(args.output_dir)
            )
        elif args.receipt_kind == "page-review":
            result = continue_page_review(
                Path(args.run_dir), Path(args.receipt), Path(args.output_dir)
            )
        else:
            result = continue_public_web_search(
                Path(args.run_dir),
                Path(args.receipt),
                Path(args.output_dir),
                receipt_kind=args.receipt_kind,
            )
    except (
        OSError,
        ValueError,
        DiscoveryContinueError,
        PageReviewError,
        KeywordClusterError,
        MarketGateRulesError,
        MarketEvidenceError,
    ) as exc:
        print(f"discover continue failed: {exc}", file=sys.stderr)
        return 2
    print(
        f"Published discovery continuation {result.stage_manifest['batch_id']} to {args.output_dir} "
        f"state={result.stage_manifest['state']}"
    )
    return 0



KEYWORD_SEEDS = ROOT / "config" / "keyword-seeds.json"


def keyword_plan(args: argparse.Namespace) -> int:
    seeds: list[dict[str, Any]] = []
    for term in args.seed or []:
        seeds.append({"seed_term": term, "domain_filter": args.domain, "report": args.report})
    if args.all_seeds:
        try:
            catalog = json.loads(Path(args.seed_catalog or KEYWORD_SEEDS).read_text("utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            print(f"keyword plan failed: cannot read seed catalog: {exc}", file=sys.stderr)
            return 2
        for entry in catalog.get("seeds", []):
            seeds.append(
                {"seed_term": entry["term"], "domain_filter": args.domain, "report": args.report}
            )
    if not seeds:
        print("keyword plan failed: provide --seed or --all-seeds", file=sys.stderr)
        return 2

    rules = {
        "max_kd": args.max_kd,
        "min_cpc": args.min_cpc,
        "cpc_currency": args.currency,
        "min_search_volume": args.min_volume,
        "excluded_intents": args.exclude_intent,
        "exclude_patterns": args.exclude_pattern,
        "rank_by": "kdroi",
        "shortlist_size": args.shortlist_size,
        "rules_source": args.rules_source,
        "rules_rationale": args.rules_rationale,
    }
    try:
        plan = build_keyword_plan(
            batch_id=args.batch_id,
            seeds=seeds,
            rules=rules,
            country=args.country,
            locale=args.locale,
            device=args.device,
        )
        manifest = write_keyword_plan(plan, Path(args.output_dir))
    except KeywordPlanError as exc:
        print(f"keyword plan failed: {exc}", file=sys.stderr)
        return 2
    print(
        f"Published keyword plan {plan['batch_id']} to {args.output_dir} "
        f"({manifest['counts']['seeds']} seeds, waiting_for={manifest['waiting_for']})"
    )
    return 0



def keyword_import(args: argparse.Namespace) -> int:
    exports: list[Path] = []
    for raw in args.export or []:
        path = Path(raw)
        if path.is_dir():
            exports.extend(sorted(path.glob("*.csv")))
        else:
            exports.append(path)
    if not exports:
        print("keyword import failed: no CSV export found", file=sys.stderr)
        return 2
    try:
        manifest = import_semrush_exports(Path(args.run_dir), exports, Path(args.output_dir))
    except KeywordImportError as exc:
        print(f"keyword import failed: {exc}", file=sys.stderr)
        return 2
    counts = manifest["counts"]
    print(
        f"Published keyword ranking {manifest['batch_id']} to {args.output_dir} "
        f"({counts['rows_read']} rows read, {counts['survivors']} survived, "
        f"{counts['shortlisted']} shortlisted, waiting_for={manifest['waiting_for']})"
    )
    return 0



def _read_keyword_list(path: Path) -> list[str]:
    """Accept a plain list, a JSON array, or an S0 screened-candidates file."""
    text = path.read_text("utf-8")
    if path.suffix.lower() == ".json" or text.lstrip().startswith(("[", "{")):
        payload = json.loads(text)
        if isinstance(payload, dict):
            payload = (
                payload.get("candidates")
                or payload.get("keywords")
                or payload.get("screened_candidates")
                or []
            )
        out = []
        for entry in payload:
            term = entry if isinstance(entry, str) else (
                entry.get("keyword") or entry.get("term") or "")
            if term.strip():
                out.append(term.strip())
        return out
    return [line.strip() for line in text.splitlines() if line.strip()]


def _dataforseo_volumes():
    """Google Ads volume and CPC through DataForSEO, or None when no credentials are set."""
    try:
        login, password = require_credentials()
    except MetricsApiConfigError:
        return None

    def volumes(keywords: list[str]) -> dict:
        return fetch_search_volume(keywords, login=login, password=password)["results"]
    return volumes


def keyword_new_word_watch(args: argparse.Namespace) -> int:
    """Collect new words, check page one for each, alert on the ones still open."""
    import time as time_module

    out_dir = Path(args.out_dir)
    state_path = out_dir / "state.json"
    seeds = [s.strip() for s in args.seeds.split(",") if s.strip()] if args.seeds else []
    handles = [h.strip().lstrip("@") for h in args.labs.split(",") if h.strip()] if args.labs else []

    while True:
        trends_tab = None
        try:
            _version(args.port)
            trends_tab = PageSession("https://trends.google.com/trends/explore?geo=US&hl=en-US",
                                     port=args.port, settle_seconds=8)
            # Through the user's browser: this machine's IP is rate-limited by Trends.
            trends_get = browser_getter(trends_tab.evaluate)
        except CdpError:
            trends_get = None
        try:
            code = _watch_once(args, out_dir, state_path, seeds, handles, trends_get)
        finally:
            if trends_tab is not None:
                trends_tab.close()
        if code or not args.every:
            return code
        try:
            time_module.sleep(args.every * 60)
        except KeyboardInterrupt:
            return 0


def _watch_once(args, out_dir, state_path, seeds, handles, trends_get) -> int:
    """One collect-and-check pass; `trends_get` routes Trends through the browser when set."""
    import datetime as dt

    state = load_state(state_path)
    now = dt.datetime.now(dt.timezone.utc).replace(microsecond=0)
    registered = _cached_registered(state, rdap_registered)
    try:
        _version(args.port)
        browser = True
    except CdpError:
        browser = False
    reader = x_reader(args.port)

    collectors = []
    batch = seed_batch(state, seeds, args.seeds_per_run) if seeds else []
    tool_batch = [s for s in batch if s not in PLAY_SEEDS]
    play_batch = [s for s in batch if s in PLAY_SEEDS]
    trends_fetch = functools.partial(fetch_rising_queries, getter=trends_get)
    if tool_batch:
        collectors.append(lambda: collect_trends(
            tool_batch, geo=args.geo.upper(), time_range=args.trends_range,
            min_growth=args.min_growth, fetch=trends_fetch))
    if play_batch:
        # A trend's name rarely carries a tool word; it is a lead to expand.
        collectors.append(as_leads("trends-play", lambda: collect_trends(
            play_batch, geo=args.geo.upper(), time_range=args.trends_range,
            min_growth=args.min_growth, fetch=trends_fetch, require_strong=False)))
    if not args.no_suggest_new:
        collectors.append(lambda: collect_suggest_new(state, TOOL_PHRASE_SEEDS))
    if args.steam:
        collectors.append(lambda: collect_steam(
            today=now.date(), window_days=args.steam_window))
    # Names are leads: someone else's proper nouns, expanded into the
    # tool-shaped searches people make around them.
    if not args.no_hf:
        collectors.append(as_leads("hf", lambda: collect_hf_trending(today=now.date())))
    trend_posts: list = []
    if browser and not args.no_x_trends:
        curators = [h.strip().lstrip("@") for h in args.x_curators.split(",") if h.strip()]
        collectors.append(as_leads("x-trends", lambda: collect_x_trends(
            reader=reader, today=now.date(), curators=curators, sink=trend_posts)))
    if browser and handles:
        collectors.append(as_leads("x-labs", lambda: collect_x_labs(
            handles, reader=reader, since=now - dt.timedelta(hours=args.labs_hours))))
    if browser and not args.no_x_links:
        collectors.append(as_leads("x-links", lambda: collect_x_links(
            reader=reader, registered=registered, today=now.date())))

    serp = None
    if browser and not args.collect_only:
        serp = lambda q: serp_scan_query(  # noqa: E731
            q, port=args.port, geo=args.geo.lower(), results=20,
            settle_seconds=args.settle)

    report = run_once(state=state, now=now, collectors=collectors, serp=serp,
                      registered=registered, max_checks=args.max_checks,
                      recheck_hours=args.recheck_hours,
                      fresh_days=args.fresh_days,
                      max_established=args.max_established,
                      newness=lambda term: trends_newness(
                          term, geo=args.geo.upper(),
                          fetch=functools.partial(fetch_series, getter=trends_get)),
                      allow_titles=args.steam,
                      pause_between_checks=args.serp_pause)
    report["x_trend_posts"] = trend_posts
    if not args.no_enrich:
        opened = [c["term"] for c in report["checks"] if c["verdict"] in ("open", "claimed")]
        volumes = _dataforseo_volumes()
        if volumes is None and opened:
            report["notes"].append("volume/CPC skipped: DATAFORSEO_LOGIN / DATAFORSEO_PASSWORD not set")
        report["notes"] += enrich(state, opened,
                                  compare=lambda ts: compare_terms(ts, geo=args.geo.upper(),
                                                                   getter=trends_get),
                                  volumes=volumes)
    if not browser:
        report["notes"].insert(0, f"Chrome not reachable on port {args.port}: "
                                  "X sources and page-one checks skipped; "
                                  "terms stay queued for the next run")

    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "runs").mkdir(exist_ok=True)
    state_path.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")
    run_name = report["at"].replace(":", "").replace("+0000", "Z")
    (out_dir / "runs" / f"{run_name}.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    (out_dir / "latest.md").write_text(summary_markdown(state, report, allow_titles=args.steam),
                                       encoding="utf-8")

    verdicts: dict[str, int] = {}
    for c in report["checks"]:
        verdicts[c["verdict"]] = verdicts.get(c["verdict"], 0) + 1
    print(f"[{report['at']}] 收集 {report['collected']}，新词 {len(report['new_terms'])}，"
          f"检查 {len(report['checks'])}：" + (", ".join(
              f"{k} {v}" for k, v in sorted(verdicts.items())) or "—"))
    for term in report["alerts"]:
        rec = state["terms"][term]
        fresh = rec.get("page_one", {}).get("fresh", [])
        label = "空着" if rec["verdict"] == "open" else f"已有 {len(fresh)} 个新站在做"
        build = {"frontend": "纯前端能做", "backend": "要后端/模型", "unknown": "能否纯前端不确定"}[build_kind(term)]
        print(f"  ★ {label}（{build}）: {term}  [{'/'.join(rec['sources'])}] {rec['signal']}")
    for term in report["claimed_since_open"]:
        print(f"  · 刚有新站进来: {term}")
    for note in report["notes"]:
        print(f"  · {note}")
    print(f"  汇总: {out_dir / 'latest.md'}")
    if args.notify and report["alerts"]:
        notify("新词：第一页还能上", "、".join(report["alerts"][:5]))
    return 0


def keyword_serp_scan(args: argparse.Namespace) -> int:
    """Read page one through the user's Chrome, annotated with traffic and age."""
    try:
        result = serp_scan_query(args.query, port=args.port, geo=args.geo,
                                 results=args.results, settle_seconds=args.settle)
    except SerpScanError as exc:
        print(f"keyword serp-scan failed: {exc}", file=sys.stderr)
        return 2
    counts = result["counts"]
    print(f"{args.query!r} ({args.geo}): {counts['results']} 条, "
          f"{counts['annotated']} 条带流量数据")
    print(f"  {'#':>3}  {'月访问':>10}  {'建站':<11} 域名")
    for row in result["results"]:
        visits = "—" if row["monthly_visits"] is None else f"{row['monthly_visits']:,}"
        print(f"  {row['position']:>3}  {visits:>10}  "
              f"{row['domain_created'] or '—':<11} {row['host'][:38]}")
    s = suppression(result)
    result["suppression"] = s
    print(f"\n  压制概况: 最老域名 {s['oldest_domain']}, "
          f"{s['registered_before_2015']} 个 2015 年前注册, "
          f"月访问中位 {s['median_monthly_visits'] or '—'}")
    print("  注意: KD 看不见域名年龄和站点规模，这两列才是这类 SERP 的真实难度。")
    if args.output:
        out = Path(args.output)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n")
        print(f"  写入 {out}")
    return 0


def keyword_competitor_scan(args: argparse.Namespace) -> int:
    """Read a working site's inventory rather than inventing candidates."""
    try:
        urls = sitemap_urls(args.domain)
    except CompetitorScanError as exc:
        print(f"keyword competitor-scan failed: {exc}", file=sys.stderr)
        return 2
    inv = page_inventory(urls)
    print(f"{args.domain}: {inv['urls_total']} URL, {inv['urls_kept']} 非地域镜像")
    print(f"  层级分布 {inv['depths']}")
    print("  主要分区:")
    for name, count in list(inv["sections"].items())[:10]:
        print(f"    /{name:<26} {count:>6}")

    report = {"domain": args.domain, "inventory": inv}
    if args.section:
        kws = slug_keywords(urls, args.section)
        report["slug_keywords"] = kws
        print(f"\n  /{args.section}/ 的 {len(kws)} 个 slug 关键词（这是它*瞄准*的词）")
        for k in kws[:15]:
            print(f"    {k}")

    if args.ranked:
        try:
            login, password = require_credentials()
            got = ranked_keywords(args.domain, login=login, password=password,
                                  limit=args.limit, max_rank=args.max_rank)
        except (MetricsApiConfigError, CompetitorScanError) as exc:
            print(f"keyword competitor-scan failed: {exc}", file=sys.stderr)
            return 2
        report["ranked"] = got
        print(f"\n  实际排名: 前 {args.max_rank} 名共 {got['total_ranked']:,} 个词, "
              f"取了 {got['returned']} 个, 花费 ${got['cost_usd']:.4f}")
        print(f"  {'排名':>4}{'月量':>10}{'CPC':>7}  关键词")
        for row in got["keywords"][:20]:
            print(f"    #{row['rank']:<3}{(row['search_volume'] or 0):>9,}"
                  f"{(row['cpc'] or 0):>7.2f}  {(row['keyword'] or '')[:44]}")

    if args.output:
        out = Path(args.output)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n")
        print(f"\n  写入 {out}")
    return 0


def keyword_fetch_metrics(args: argparse.Namespace) -> int:
    try:
        keywords = _read_keyword_list(Path(args.keywords))
    except (OSError, ValueError) as exc:
        print(f"keyword fetch-metrics failed: cannot read keywords: {exc}", file=sys.stderr)
        return 2
    if not keywords:
        print("keyword fetch-metrics failed: no keywords found", file=sys.stderr)
        return 2

    unique = len({k.casefold() for k in keywords})
    requests_needed = -(-unique // MAX_KEYWORDS_PER_REQUEST)
    if args.dry_run:
        print(
            f"{len(keywords)} keywords read, {unique} unique -> {requests_needed} "
            f"request(s) at up to {MAX_KEYWORDS_PER_REQUEST} keywords each.\n"
            f"Cost is flat per request, so nothing is saved by trimming the list "
            f"below {MAX_KEYWORDS_PER_REQUEST}."
        )
        return 0

    try:
        login, password = require_credentials()
        fetched = fetch_search_volume(
            keywords, login=login, password=password,
            location_code=args.location_code, language_code=args.language_code,
            date_from=args.date_from,
        )
    except MetricsApiConfigError as exc:
        print(f"keyword fetch-metrics failed: {exc}", file=sys.stderr)
        return 2
    except MetricsApiError as exc:
        print(f"keyword fetch-metrics failed: {exc}", file=sys.stderr)
        return 2

    kd_lookup = {}
    if args.kd:
        try:
            kd_lookup = load_kd_sidecar(Path(args.kd))
        except KeywordPlannerError as exc:
            print(f"keyword fetch-metrics failed: {exc}", file=sys.stderr)
            return 2

    rows, no_data = rows_from_results(
        fetched["requested"], fetched["results"],
        kd_lookup=kd_lookup, intent=args.intent or "",
    )
    # Absolute monthly history is the whole reason to prefer this over Trends:
    # Trends reports share of search and cannot say whether demand itself moved.
    months = monthly_series(fetched["results"])
    absolute_yoy = {}
    for term in fetched["requested"]:
        measured = year_over_year(months.get(term.casefold(), []))
        if measured:
            absolute_yoy[term] = measured
    out_dir = Path(args.output_dir)
    target = write_canonical_csv(rows, out_dir / f"{args.seed_id}.csv")
    worklist = build_kd_worklist(rows)
    report = {
        "schema_version": "reddit-opportunity-radar.metrics-fetch/v1",
        "fetched_at": _dt.datetime.now(_dt.timezone.utc)
        .replace(microsecond=0).isoformat().replace("+00:00", "Z"),
        "seed_id": args.seed_id,
        "source": {
            "provider": "dataforseo_google_ads_search_volume",
            "location_code": fetched["location_code"],
            "language_code": fetched["language_code"],
            "requests_made": fetched["requests_made"],
            "cost_usd": fetched["cost_usd"],
            "date_from": fetched.get("date_from"),
        },
        "counts": {
            "requested": len(fetched["requested"]),
            "rows_written": len(rows),
            "volume_present": sum(1 for row in rows if row["Volume"]),
            "no_volume_reported": len(no_data),
            "kd_supplied": sum(1 for row in rows if row["Keyword Difficulty"]),
            "kd_missing": sum(1 for row in rows if not row["Keyword Difficulty"]),
        },
        "measurement_notes": {
            "kd": "DataForSEO's competition_index is ad-auction competition and is "
                  "deliberately NOT mapped to KD.",
            "no_volume": "Keywords Google reported no volume for are left empty, not "
                         "zero; S2 records them as unavailable.",
        },
        "no_volume_reported": no_data,
        "monthly_searches": months,
        "absolute_year_over_year": absolute_yoy,
        "kd_worklist": worklist,
    }
    (out_dir / f"{args.seed_id}-fetch.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    counts = report["counts"]
    print(
        f"Fetched {counts['requested']} keywords in {fetched['requests_made']} request(s) "
        f"for ${fetched['cost_usd']:.4f} -> {target}\n"
        f"  {counts['volume_present']} with volume, {counts['no_volume_reported']} with none "
        f"reported, {counts['kd_missing']} still needing KD"
    )
    if absolute_yoy:
        print(f"\n  absolute year-over-year, in searches (not Trends share):")
        for term, m in sorted(absolute_yoy.items(), key=lambda kv: -kv[1]["pct_change"]):
            print(f"    {term:<32} {m['earlier']} {m['earlier_volume']:>9,} -> "
                  f"{m['later']} {m['later_volume']:>9,}   {m['pct_change']:+d}%")
    else:
        print("\n  no monthly history returned; absolute year-over-year not computable")
    return 0


def keyword_convert_planner(args: argparse.Namespace) -> int:
    try:
        report = convert_planner_export(
            Path(args.input), Path(args.output_dir),
            seed_id=args.seed_id,
            kd_path=Path(args.kd) if args.kd else None,
            bid=args.bid,
            intent=args.intent,
        )
    except KeywordPlannerError as exc:
        print(f"keyword convert-planner failed: {exc}", file=sys.stderr)
        return 2
    counts = report["counts"]
    print(
        f"Converted {counts['rows_written']} rows to {args.output_dir}/{report['output']['csv']} "
        f"({counts['volume_exact']} exact volumes, {counts['volume_ranged']} ranged, "
        f"{counts['cpc_present']} with a bid, {counts['kd_missing']} still needing KD)"
    )
    if counts["volume_ranged"]:
        print(
            f"  {counts['volume_ranged']} volumes are ranges, recorded as unavailable. "
            f"Use Forecast with a $99 max CPC bid for exact figures.",
            file=sys.stderr,
        )
    if report["kd_worklist"]:
        top = report["kd_worklist"][:3]
        preview = ", ".join(f"{item['keyword']!r}" for item in top)
        print(f"  KD worklist ordered by volume x cpc; look up first: {preview}")
    return 0


def keyword_verify(args: argparse.Namespace) -> int:
    try:
        if args.template:
            payload = build_verification_template(Path(args.run_dir))
            out = Path(args.template)
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", "utf-8")
            print(f"Published verification template to {out} ({len(payload['keywords'])} keywords)")
            return 0
        if not args.receipt or not args.output_dir:
            print("keyword verify failed: provide --template, or --receipt with --output-dir",
                  file=sys.stderr)
            return 2
        manifest = import_serp_verification(
            Path(args.run_dir), Path(args.receipt), Path(args.output_dir)
        )
    except SerpVerificationError as exc:
        print(f"keyword verify failed: {exc}", file=sys.stderr)
        return 2
    counts = manifest["counts"]
    print(
        f"Published SERP verification {manifest['batch_id']} to {args.output_dir} "
        f"({counts['cleared']}/{counts['shortlisted']} cleared, {counts['vetoed']} vetoed)"
    )
    return 0



def keyword_source(args: argparse.Namespace) -> int:
    try:
        candidates = collect_candidates(Path(args.receipt))
        manifest = write_keyword_candidates(candidates, Path(args.output_dir))
    except KeywordSourceError as exc:
        print(f"keyword source failed: {exc}", file=sys.stderr)
        return 2
    counts = manifest["counts"]
    print(
        f"Published keyword candidates {manifest['batch_id']} to {args.output_dir} "
        f"({counts['sources']} sources, {counts['keywords_supplied']} supplied, "
        f"{counts['unique_candidates']} unique, {counts['corroborated']} corroborated)"
    )
    return 0



def keyword_family(args: argparse.Namespace) -> int:
    try:
        path = Path(args.candidates) / "keyword-candidates.json"
        if not path.is_file():
            raise KeywordFamilyError(f"candidates dir has no keyword-candidates.json: {args.candidates}")
        candidates = json.loads(path.read_text("utf-8"))
        metrics = load_metrics(Path(args.ranking)) if args.ranking else None
        tree = build_family_tree(candidates, metrics=metrics)
        manifest = write_family_tree(tree, Path(args.output_dir))
    except KeywordFamilyError as exc:
        print(f"keyword family failed: {exc}", file=sys.stderr)
        return 2
    counts = manifest["counts"]
    print(
        f"Published keyword families {manifest['batch_id']} to {args.output_dir} "
        f"({counts['keywords']} keywords in {counts['families']} families, "
        f"{counts['entry_points']} entry points, {counts['isolated']} isolated)"
    )
    return 0



def keyword_levers(args: argparse.Namespace) -> int:
    try:
        levers = propose_levers(
            Path(args.ranking),
            family_dir=Path(args.family) if args.family else None,
            current_market=args.market,
        )
        manifest = write_levers(levers, Path(args.output_dir))
    except KeywordLeverError as exc:
        print(f"keyword levers failed: {exc}", file=sys.stderr)
        return 2
    counts = manifest["counts"]
    print(
        f"Published lever proposals {manifest['batch_id']} to {args.output_dir} "
        f"({counts['rejected']} rejected, {counts['with_lever']} with a lever, "
        f"{counts['without_lever']} without)"
    )
    return 0



def keyword_screen(args: argparse.Namespace) -> int:
    try:
        path = Path(args.candidates) / "keyword-candidates.json"
        if not path.is_file():
            raise TrendScreenError(f"candidates dir has no keyword-candidates.json: {args.candidates}")
        candidates = json.loads(path.read_text("utf-8"))
        screen = screen_candidates(candidates, Path(args.receipt))
        manifest = write_screen(screen, Path(args.output_dir))
    except TrendScreenError as exc:
        print(f"keyword screen failed: {exc}", file=sys.stderr)
        return 2
    counts = manifest["counts"]
    print(
        f"Published trend screen {manifest['batch_id']} to {args.output_dir} "
        f"({counts['observed']} observed, {counts['dropped']} dropped, "
        f"{counts['kept']} kept incl. {counts['unobserved_kept']} unobserved)"
    )
    return 0


def discover_accept(args: argparse.Namespace) -> int:
    try:
        result = accept_discovery(Path(args.run_dir))
        write_discovery_acceptance(result, Path(args.output))
    except (OSError, ValueError, DiscoveryAcceptanceError) as exc:
        print(f"discover accept failed: {exc}", file=sys.stderr)
        return 2
    print(
        f"Wrote discovery acceptance to {args.output} "
        f"outcome={result.outcome}"
    )
    return 0


def reddit_api_search(args: argparse.Namespace) -> None:
    token = require_bearer_token()
    posts = collect_search_candidates(
        args.subreddit,
        args.query,
        token,
        limit=args.limit,
        sort=args.sort,
        timeframe=args.timeframe,
    )
    write_candidates(posts, Path(args.output))
    print(f"Wrote {len(posts)} Reddit API candidates to {args.output}")


def knowledge_base_link(args: argparse.Namespace) -> int:
    try:
        status = link_knowledge_base(Path(args.path), project_root=ROOT)
    except KnowledgeBaseError as exc:
        print(f"knowledge-base link failed: {exc}", file=sys.stderr)
        return 2
    print(format_status(status))
    return 0


def knowledge_base_status() -> int:
    status = inspect_knowledge_base(project_root=ROOT)
    print(format_status(status))
    return status.exit_code


def review_decisions_template(args: argparse.Namespace) -> None:
    cards = load_json(Path(args.input))
    output_path = Path(args.output)
    write_decision_template(cards, output_path)
    print(f"Wrote {output_path}")


def review_decisions_validate(args: argparse.Namespace) -> int:
    try:
        cards = load_json(Path(args.cards))
        decisions = load_json(Path(args.decisions))
        observations = load_json(Path(args.observations))
        if not isinstance(cards, list):
            raise ReviewDecisionError("cards input must be a JSON array")
        if not isinstance(decisions, list):
            raise ReviewDecisionError("decisions input must be a JSON array")
        if not isinstance(observations, list):
            raise ReviewDecisionError("observations input must be a JSON array")
        result = validate_review(cards, decisions, observations)
        if not result.passed:
            print("review Gate failed:", file=sys.stderr)
            for error in result.errors:
                print(f"- {error}", file=sys.stderr)
            return 2
        output_dir = write_review_outputs(cards, result, Path(args.output_dir))
    except (OSError, ValueError, ReviewDecisionError) as exc:
        print(f"review-decisions-validate failed: {exc}", file=sys.stderr)
        return 2
    print(f"Published structured review to {output_dir}")
    return 0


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
    """Legacy direct workflow retained for callers that do not provide run config."""
    input_path = Path(args.input)
    if getattr(args, "require_real_data", False):
        validate_candidate_file(input_path)
    score_file(input_path, SCORED_CANDIDATES)
    build_cards(SCORED_CANDIDATES, OPPORTUNITY_CARDS, args.limit)
    scored_rows = load_json(SCORED_CANDIDATES)
    cards = load_json(OPPORTUNITY_CARDS)
    report_from_files(
        SCORED_CANDIDATES,
        OPPORTUNITY_CARDS,
        ROOT / "reports" / f"{date.today().isoformat()}-opportunity-report.md",
    )
    review_path = ROOT / "reports" / f"{date.today().isoformat()}-review-notes.md"
    write_review_notes(scored_rows, cards, review_path)
    print(f"Wrote {review_path}")


def run_batch_command(args: argparse.Namespace) -> int:
    manifest = run_batch_pipeline(
        RunConfig(
            input=Path(args.input),
            output_dir=Path(args.output_dir),
            batch_id=args.batch_id,
            limit=args.limit,
            require_real_data=args.require_real_data,
            minimum_count=args.minimum_count,
            maximum_count=args.maximum_count,
            rules_path=Path(args.rules),
            cluster_rules_path=Path(args.cluster_rules),
            sources_path=Path(args.sources),
            adapter=args.adapter,
            subreddit=args.subreddit,
            query=args.query,
        )
    )
    print(
        f"Published batch {manifest.batch_id} to {args.output_dir} "
        f"({manifest.counts['card_count']} opportunity cards)"
    )
    return 0


def main() -> int:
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

    import_parser = subparsers.add_parser("import-candidates")
    import_parser.add_argument("--input", required=True)
    import_parser.add_argument("--output", default=str(RAW_CANDIDATES))
    import_parser.add_argument("--source", default="manual-import")

    validate_parser = subparsers.add_parser("validate-candidates")
    validate_parser.add_argument("--input", default=str(RAW_CANDIDATES))
    validate_parser.add_argument("--minimum-count", type=int, default=30)

    validation_pack_parser = subparsers.add_parser("validation-pack")
    validation_pack_parser.add_argument("--input", default=str(OPPORTUNITY_CARDS))
    validation_pack_parser.add_argument("--decisions", default="")
    validation_pack_parser.add_argument("--output", default="")
    validation_pack_parser.add_argument("--limit", type=int, default=3)

    prepare_validation_parser = subparsers.add_parser("prepare-validation")
    prepare_validation_parser.add_argument("--cards", required=True)
    prepare_validation_parser.add_argument("--decisions", required=True)
    prepare_validation_parser.add_argument("--review-summary", required=True)
    prepare_validation_parser.add_argument("--output-dir", required=True)

    acceptance_parser = subparsers.add_parser("mvp-accept")
    acceptance_parser.add_argument("--collection-dir", required=True)
    acceptance_parser.add_argument("--run-dir", required=True)
    acceptance_parser.add_argument("--review-dir", required=True)
    acceptance_parser.add_argument("--validation-dir", required=True)
    acceptance_parser.add_argument("--code-root", default=".")
    acceptance_parser.add_argument("--output", default="")

    review_decisions_parser = subparsers.add_parser("review-decisions-template")
    review_decisions_parser.add_argument("--input", default=str(OPPORTUNITY_CARDS))
    review_decisions_parser.add_argument("--output", default=str(ROOT / "reports" / f"{date.today().isoformat()}-review-decisions.json"))

    review_validate_parser = subparsers.add_parser("review-decisions-validate")
    review_validate_parser.add_argument("--cards", required=True)
    review_validate_parser.add_argument("--decisions", required=True)
    review_validate_parser.add_argument("--observations", required=True)
    review_validate_parser.add_argument("--output-dir", required=True)

    collection_plan_parser = subparsers.add_parser("collection-plan")
    collection_plan_parser.add_argument("--sources", default=str(SOURCES))
    collection_plan_parser.add_argument("--output", default="")
    collection_plan_parser.add_argument("--target-count", type=int, default=30)

    discover_parser = subparsers.add_parser("discover")
    discover_subparsers = discover_parser.add_subparsers(dest="discover_command", required=True)
    discover_plan_parser = discover_subparsers.add_parser("plan")
    discover_plan_parser.add_argument("--sources", default=None)
    discover_plan_parser.add_argument("--seed-plan", default=None)
    discover_plan_parser.add_argument("--batch-id", required=True)
    discover_plan_parser.add_argument("--channels", action="append", default=None)
    discover_plan_parser.add_argument("--country", default=None)
    discover_plan_parser.add_argument("--locale", default=None)
    discover_plan_parser.add_argument("--output-dir", required=True)
    discover_run_parser = discover_subparsers.add_parser("run")
    discover_run_parser.add_argument("--plan-dir", required=True)
    discover_run_parser.add_argument("--output-dir", required=True)
    discover_run_parser.add_argument("--manual-input", default=None)
    discover_continue_parser = discover_subparsers.add_parser("continue")
    discover_continue_parser.add_argument("--run-dir", required=True)
    discover_continue_parser.add_argument("--receipt-kind", required=True)
    discover_continue_parser.add_argument("--receipt", required=True)
    discover_continue_parser.add_argument("--output-dir", required=True)
    discover_accept_parser = discover_subparsers.add_parser("accept")
    discover_accept_parser.add_argument("--run-dir", required=True)
    discover_accept_parser.add_argument("--output", required=True)

    keyword_parser = subparsers.add_parser("keyword")
    keyword_subparsers = keyword_parser.add_subparsers(dest="keyword_command", required=True)
    keyword_plan_parser = keyword_subparsers.add_parser("plan")
    keyword_plan_parser.add_argument("--batch-id", required=True)
    keyword_plan_parser.add_argument("--output-dir", required=True)
    keyword_plan_parser.add_argument("--seed", action="append", default=None)
    keyword_plan_parser.add_argument("--all-seeds", action="store_true")
    keyword_plan_parser.add_argument("--seed-catalog", default=None)
    keyword_plan_parser.add_argument("--domain", default=None)
    keyword_plan_parser.add_argument("--report", default="keyword_variations")
    keyword_plan_parser.add_argument("--country", default="US")
    keyword_plan_parser.add_argument("--locale", default="en-US")
    keyword_plan_parser.add_argument("--device", default="desktop")
    keyword_plan_parser.add_argument("--max-kd", type=float, default=29)
    keyword_plan_parser.add_argument("--min-cpc", type=float, default=0.1)
    keyword_plan_parser.add_argument("--min-volume", type=int, default=600)
    keyword_plan_parser.add_argument("--currency", default="USD")
    keyword_plan_parser.add_argument(
        "--exclude-intent", action="append", default=["navigational"]
    )
    keyword_plan_parser.add_argument("--exclude-pattern", action="append", default=["near me"])
    keyword_plan_parser.add_argument("--shortlist-size", type=int, default=20)
    keyword_plan_parser.add_argument(
        "--rules-source", default="docs/keyword-selection-standard.md"
    )
    keyword_plan_parser.add_argument("--rules-rationale", required=True)
    keyword_import_parser = keyword_subparsers.add_parser("import")
    keyword_import_parser.add_argument("--run-dir", required=True)
    keyword_import_parser.add_argument("--export", action="append", required=True)
    keyword_import_parser.add_argument("--output-dir", required=True)
    keyword_planner_parser = keyword_subparsers.add_parser("convert-planner")
    keyword_planner_parser.add_argument("--input", required=True)
    keyword_planner_parser.add_argument("--seed-id", required=True)
    keyword_planner_parser.add_argument("--output-dir", required=True)
    keyword_planner_parser.add_argument("--kd", default=None)
    keyword_planner_parser.add_argument("--bid", choices=("low", "high"), default="low")
    keyword_planner_parser.add_argument("--intent", default=None)
    keyword_metrics_parser = keyword_subparsers.add_parser("fetch-metrics")
    keyword_metrics_parser.add_argument("--keywords", required=True)
    keyword_metrics_parser.add_argument("--seed-id", required=True)
    keyword_metrics_parser.add_argument("--output-dir", required=True)
    keyword_metrics_parser.add_argument("--kd", default=None)
    keyword_metrics_parser.add_argument("--intent", default=None)
    keyword_metrics_parser.add_argument("--location-code", type=int, default=2840)
    keyword_metrics_parser.add_argument("--language-code", default="en")
    keyword_metrics_parser.add_argument("--date-from", default=None,
        help="yyyy-mm-dd; widens monthly history so a year-over-year pair exists")
    keyword_metrics_parser.add_argument("--dry-run", action="store_true")
    keyword_scan_parser = keyword_subparsers.add_parser("competitor-scan")
    keyword_scan_parser.add_argument("--domain", required=True)
    keyword_scan_parser.add_argument("--section", default=None,
        help="e.g. tools — dump that section's slug keywords")
    keyword_scan_parser.add_argument("--ranked", action="store_true",
        help="also fetch what the domain actually ranks for (costs money)")
    keyword_scan_parser.add_argument("--limit", type=int, default=100)
    keyword_scan_parser.add_argument("--max-rank", type=int, default=10)
    keyword_scan_parser.add_argument("--output", default=None)
    keyword_serp_parser = keyword_subparsers.add_parser("serp-scan")
    keyword_serp_parser.add_argument("--query", required=True)
    keyword_serp_parser.add_argument("--port", type=int, default=9223,
        help="Chrome 的 --remote-debugging-port")
    keyword_serp_parser.add_argument("--geo", default="us")
    keyword_serp_parser.add_argument("--results", type=int, default=20)
    keyword_serp_parser.add_argument("--settle", type=float, default=11.0,
        help="等扩展回填数据的秒数")
    keyword_serp_parser.add_argument("--output", default=None)
    keyword_watch_parser = keyword_subparsers.add_parser(
        "new-word-watch",
        help="找新词：收集 Trends 上升词、AI 实验室新模型名、X 热帖里的新站（Steam 新游戏需 --steam），"
             "逐个看第一页有没有专门站")
    keyword_watch_parser.add_argument("--every", type=float, default=0,
        help="每隔多少分钟跑一轮（0 = 只跑一轮）；每小时用 60")
    keyword_watch_parser.add_argument("--out-dir", default="data/watch",
        help="状态、每轮记录和 latest.md 的位置")
    keyword_watch_parser.add_argument("--seeds", default=",".join(DEFAULT_SEEDS),
        help="Trends 种子词，逗号分隔；默认是 64 个具体工具短语加 5 个新玩法词；空字符串 = 不查 Trends")
    keyword_watch_parser.add_argument("--seeds-per-run", type=int, default=SEEDS_PER_RUN,
        help="每轮只查这么多个种子词，轮换着把全部查完（避免 Trends 限流）")
    keyword_watch_parser.add_argument("--geo", default="US")
    keyword_watch_parser.add_argument("--trends-range", default="now 1-d")
    keyword_watch_parser.add_argument("--min-growth", type=int, default=300,
        help="上升查询的最低涨幅（%%），Breakout 总是保留")
    keyword_watch_parser.add_argument("--steam", action="store_true",
        help="也收集 Steam 前后 14 天发售的游戏（默认关：游戏名是专有名词，不是工具需求）")
    keyword_watch_parser.add_argument("--steam-window", type=int, default=14,
        help="只看发售日在今天前后多少天内的游戏")
    keyword_watch_parser.add_argument("--labs", default="",
        help="要看的 AI 实验室 X 账号，逗号分隔；默认不看：大厂新模型当天就被聚合站包装。"
             "预设名单：" + ",".join(DEFAULT_LAB_HANDLES))
    keyword_watch_parser.add_argument("--no-suggest-new", action="store_true",
        help="不扫 64 个工具短语的 Google 联想变化")
    keyword_watch_parser.add_argument("--no-hf", action="store_true",
        help="不看 Hugging Face 热门的新模型和 Space")
    keyword_watch_parser.add_argument("--no-x-trends", action="store_true",
        help="不看 X 上的新玩法帖（博主时间线 + 搜索）")
    keyword_watch_parser.add_argument("--x-curators", default=",".join(DEFAULT_X_CURATORS),
        help="追新玩法的 X 博主，逗号分隔；读他们近 3 天的帖子")
    keyword_watch_parser.add_argument("--labs-hours", type=float, default=48,
        help="只取这么多小时内的帖子")
    keyword_watch_parser.add_argument("--no-x-links", action="store_true",
        help="不扫 X 高赞带链接帖里的新域名")
    keyword_watch_parser.add_argument("--max-checks", type=int, default=12,
        help="每轮最多检查多少个词的第一页（每个约 15 秒）")
    keyword_watch_parser.add_argument("--serp-pause", type=float, default=20.0,
        help="两次查 Google 第一页之间停多少秒（太密会触发 Google 的人机验证）")
    keyword_watch_parser.add_argument("--recheck-hours", type=float, default=6,
        help="空着的词隔多久再查一次，看有没有被抢")
    keyword_watch_parser.add_argument("--fresh-days", type=int, default=60,
        help="第一页上注册不超过这么多天的域名算作「已被抢」")
    keyword_watch_parser.add_argument("--max-established", type=int, default=3,
        help="第一页正经网站超过这个数算作「已被占」")
    keyword_watch_parser.add_argument("--no-enrich", action="store_true",
        help="不给空着的词补量级（Trends 对比锚点）和 CPC（DataForSEO）")
    keyword_watch_parser.add_argument("--collect-only", action="store_true",
        help="只收集，不查第一页")
    keyword_watch_parser.add_argument("--notify", action="store_true",
        help="有空着的词时发 macOS 通知")
    keyword_watch_parser.add_argument("--port", type=int, default=9223,
        help="Chrome 的 --remote-debugging-port")
    keyword_watch_parser.add_argument("--settle", type=float, default=11.0)
    keyword_verify_parser = keyword_subparsers.add_parser("verify")
    keyword_verify_parser.add_argument("--run-dir", required=True)
    keyword_verify_parser.add_argument("--template", default=None)
    keyword_verify_parser.add_argument("--receipt", default=None)
    keyword_verify_parser.add_argument("--output-dir", default=None)
    keyword_source_parser = keyword_subparsers.add_parser("source")
    keyword_source_parser.add_argument("--receipt", required=True)
    keyword_source_parser.add_argument("--output-dir", required=True)
    keyword_family_parser = keyword_subparsers.add_parser("family")
    keyword_screen_parser = keyword_subparsers.add_parser("screen")
    keyword_screen_parser.add_argument("--candidates", required=True)
    keyword_screen_parser.add_argument("--receipt", required=True)
    keyword_screen_parser.add_argument("--output-dir", required=True)
    keyword_family_parser.add_argument("--candidates", required=True)
    keyword_family_parser.add_argument("--ranking", default=None)
    keyword_family_parser.add_argument("--output-dir", required=True)
    keyword_levers_parser = keyword_subparsers.add_parser("levers")
    keyword_levers_parser.add_argument("--ranking", required=True)
    keyword_levers_parser.add_argument("--family", default=None)
    keyword_levers_parser.add_argument("--market", default="US")
    keyword_levers_parser.add_argument("--output-dir", required=True)


    reddit_parser = subparsers.add_parser("reddit-api-search")
    reddit_parser.add_argument("--subreddit", required=True)
    reddit_parser.add_argument("--query", required=True)
    reddit_parser.add_argument("--output", required=True)
    reddit_parser.add_argument("--limit", type=int, default=10)
    reddit_parser.add_argument("--sort", default="relevance")
    reddit_parser.add_argument("--timeframe", default="year")

    knowledge_base_parser = subparsers.add_parser(
        "knowledge-base",
        help="Connect this project to a local, read-only knowledge base.",
    )
    knowledge_base_subparsers = knowledge_base_parser.add_subparsers(
        dest="knowledge_base_command", required=True
    )
    knowledge_base_link_parser = knowledge_base_subparsers.add_parser("link")
    knowledge_base_link_parser.add_argument("--path", required=True)
    knowledge_base_subparsers.add_parser("status")

    score_parser = subparsers.add_parser("score")
    score_parser.add_argument("--input", default=str(RAW_CANDIDATES))
    score_parser.add_argument("--output", default=str(SCORED_CANDIDATES))

    cards_parser = subparsers.add_parser("cards")
    cards_parser.add_argument("--input", default=str(SCORED_CANDIDATES))
    cards_parser.add_argument("--output", default=str(OPPORTUNITY_CARDS))
    cards_parser.add_argument("--limit", type=int, default=10)

    mvp_parser = subparsers.add_parser("run-mvp")
    mvp_parser.add_argument("--input", required=True)
    mvp_parser.add_argument("--batch-id", required=True)
    mvp_parser.add_argument("--output-dir", required=True)
    mvp_parser.add_argument("--limit", type=int, default=10)
    mvp_parser.add_argument("--require-real-data", action="store_true")
    mvp_parser.add_argument("--minimum-count", type=int, default=80)
    mvp_parser.add_argument("--maximum-count", type=int, default=120)
    mvp_parser.add_argument("--rules", default=str(SIGNALS))
    mvp_parser.add_argument("--cluster-rules", default=str(ROOT / "config" / "cluster_rules.json"))
    mvp_parser.add_argument("--sources", default=str(SOURCES))
    mvp_parser.add_argument("--adapter", choices=["manual", "reddit-oauth-search"], default="manual")
    mvp_parser.add_argument("--subreddit", default=None)
    mvp_parser.add_argument("--query", default=None)
    args = parser.parse_args()

    if args.command == "init-data":
        init_data()
    elif args.command == "score-sample":
        score_sample()
    elif args.command == "report":
        report()
    elif args.command == "add-candidate":
        add_candidate(args)
    elif args.command == "import-candidates":
        try:
            import_candidate_file(args)
        except CandidateImportError as exc:
            parser.error(str(exc))
    elif args.command == "validate-candidates":
        try:
            validate_candidate_input(args)
        except CandidateValidationError as exc:
            parser.error(str(exc))
    elif args.command == "validation-pack":
        try:
            validation_pack(args)
        except ReviewDecisionError as exc:
            parser.error(str(exc))
    elif args.command == "prepare-validation":
        return prepare_validation(args)
    elif args.command == "mvp-accept":
        return mvp_accept(args)
    elif args.command == "review-decisions-template":
        review_decisions_template(args)
    elif args.command == "review-decisions-validate":
        return review_decisions_validate(args)
    elif args.command == "collection-plan":
        collection_plan(args)
    elif args.command == "discover":
        if args.discover_command == "plan":
            return discover_plan(args)
        if args.discover_command == "run":
            return discover_run(args)
        if args.discover_command == "continue":
            return discover_continue(args)
        if args.discover_command == "accept":
            return discover_accept(args)
    elif args.command == "keyword":
        if args.keyword_command == "plan":
            return keyword_plan(args)
        if args.keyword_command == "import":
            return keyword_import(args)
        if args.keyword_command == "serp-scan":
            return keyword_serp_scan(args)
        if args.keyword_command == "new-word-watch":
            return keyword_new_word_watch(args)
        if args.keyword_command == "competitor-scan":
            return keyword_competitor_scan(args)
        if args.keyword_command == "fetch-metrics":
            return keyword_fetch_metrics(args)
        if args.keyword_command == "convert-planner":
            return keyword_convert_planner(args)
        if args.keyword_command == "verify":
            return keyword_verify(args)
        if args.keyword_command == "source":
            return keyword_source(args)
        if args.keyword_command == "screen":
            return keyword_screen(args)
        if args.keyword_command == "family":
            return keyword_family(args)
        if args.keyword_command == "levers":
            return keyword_levers(args)
    elif args.command == "reddit-api-search":
        try:
            reddit_api_search(args)
        except RedditApiConfigError as exc:
            parser.error(str(exc))
    elif args.command == "knowledge-base":
        if args.knowledge_base_command == "link":
            return knowledge_base_link(args)
        if args.knowledge_base_command == "status":
            return knowledge_base_status()
    elif args.command == "score":
        score_file(Path(args.input), Path(args.output))
    elif args.command == "cards":
        build_cards(Path(args.input), Path(args.output), args.limit)
    elif args.command == "run-mvp":
        try:
            return run_batch_command(args)
        except PipelineError as exc:
            parser.error(str(exc))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
