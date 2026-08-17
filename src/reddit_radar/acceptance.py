from __future__ import annotations

import csv
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from .canonicalization import canonicalize_reddit_url, is_reddit_thread_url


PLACEHOLDER_MARKERS = (
    "placeholder",
    "reviewer summary needed",
    "synthetic fixture",
    "sample data",
    "tbd",
)
TOKEN_PATTERNS = (
    re.compile(r"(?i)\bsk-[A-Za-z0-9_-]{20,}\b"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b"),
    re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{20,}\b"),
)
PRIVATE_PATH_PATTERN = re.compile(r"/(?:Users|home)/[A-Za-z0-9._-]+")
TEST_COUNT_PATTERN = re.compile(r"Ran\s+(\d+)\s+tests?")
class AcceptanceRecordError(ValueError):
    pass


@dataclass(frozen=True)
class AcceptanceConfig:
    collection_dir: Path
    run_dir: Path
    review_dir: Path
    validation_dir: Path
    # code_root is where the *installed* package's own src/reddit_radar and
    # tests live (the real plugin invocation points this at the vendored
    # snapshot, e.g. reddit-opportunity-radar-plugin/tool) -- it is used only
    # to run the real test suite. It is deliberately not assumed to be a git
    # checkout: the installed package and the synced batch history live in
    # two separate places in the real Workbench architecture, and neither is
    # reachable as a live git working tree from inside the sandboxed adapter
    # process. Code identity/tamper-evidence is the host's job (Git Plugin
    # Source / RuntimeProvisioner pin and verify the installed package before
    # this process ever runs); this Gate is a functional health check, not an
    # identity check.
    code_root: Path
    output: Path | None = None
    run_full_tests: bool = True


@dataclass(frozen=True)
class AcceptanceResult:
    passed: bool
    generated_at: str
    commit: str
    branch: str
    gates: dict[str, dict[str, Any]]
    commands: tuple[dict[str, Any], ...]
    counts: dict[str, Any]
    failures: tuple[str, ...]
    limitations: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "passed": self.passed,
            "generated_at": self.generated_at,
            "commit": self.commit,
            "branch": self.branch,
            "gates": self.gates,
            "commands": list(self.commands),
            "counts": self.counts,
            "failures": list(self.failures),
            "limitations": list(self.limitations),
        }


def accept_mvp(config: AcceptanceConfig) -> AcceptanceResult:
    """Run the read-only cross-artifact MVP acceptance Gate."""
    generated_at = datetime.now(timezone.utc).isoformat()
    gates: dict[str, dict[str, Any]] = {}
    commands: list[dict[str, Any]] = []
    counts: dict[str, Any] = {}

    collection, collection_counts = _run_gate("collection", lambda: _collection_gate(config))
    gates["collection"] = collection
    counts.update(collection_counts)

    run, run_counts = _run_gate("run", lambda: _run_artifact_gate(config))
    gates["run"] = run
    counts.update(run_counts)

    review, review_counts = _run_gate("review", lambda: _review_gate(config))
    gates["review"] = review
    counts.update(review_counts)

    validation, validation_counts = _run_gate("validation", lambda: _validation_gate(config))
    gates["validation"] = validation
    counts.update(validation_counts)

    python_gate, python_commands = _python_gate(config)
    gates["python"] = python_gate
    commands.extend(python_commands)

    history_gate, history_counts = _run_gate("history", lambda: _history_gate(config))
    gates["history"] = history_gate
    counts.update(history_counts)

    commit, branch = _git_identity(config.code_root)

    failures = tuple(
        f"{name}: {error}"
        for name, gate in gates.items()
        for error in gate.get("errors", [])
    )
    limitations = [
        "Acceptance is read-only for collection, run, review, validation, and repository inputs.",
        "Validation experiments remain planned; no interviews, landing page, concierge rehearsal, payment test, or Reddit outreach was executed.",
        "Public Reddit score, comments, and discussion intensity are not purchase validation.",
    ]
    limitations.extend(gate.get("limitations", []) for gate in gates.values())
    limitations = [item for group in limitations for item in (group if isinstance(group, list) else [group])]
    return AcceptanceResult(
        passed=all(gate.get("passed") is True for gate in gates.values()),
        generated_at=generated_at,
        commit=commit,
        branch=branch,
        gates=gates,
        commands=tuple(commands),
        counts=counts,
        failures=failures,
        limitations=tuple(limitations),
    )


def write_acceptance_record(result: AcceptanceResult, output: Path) -> Path:
    """Write one JSON or Markdown acceptance record without overwriting."""
    output = Path(output)
    if os.path.lexists(output):
        raise AcceptanceRecordError(f"acceptance output already exists; refusing to overwrite: {output}")
    output.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=f".{output.name}.staging-", dir=str(output.parent)))
    try:
        if output.suffix.lower() == ".md":
            staging_file = staging / output.name
            staging_file.write_text(render_acceptance_markdown(result), encoding="utf-8")
        else:
            staging_file = staging / output.name
            staging_file.write_text(
                json.dumps(result.to_dict(), ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
        os.replace(staging_file, output)
    except Exception:
        if staging.exists():
            for child in staging.iterdir():
                child.unlink()
            staging.rmdir()
        raise
    staging.rmdir()
    return output


def render_acceptance_markdown(result: AcceptanceResult) -> str:
    lines = [
        "# Reddit Opportunity Radar MVP Acceptance",
        "",
        f"- Passed: `{str(result.passed).lower()}`",
        f"- Generated at: `{result.generated_at}`",
        f"- Branch: `{result.branch}`",
        f"- Commit: `{result.commit}`",
        "",
        "## Gates",
        "",
    ]
    for name, gate in result.gates.items():
        lines.append(f"- `{name}`: `{str(gate.get('passed', False)).lower()}`")
        for error in gate.get("errors", []):
            lines.append(f"  - {error}")
    lines.extend(["", "## Commands", ""])
    for command in result.commands:
        lines.append(
            f"- `{command.get('command')}` exit `{command.get('exit_code')}`, tests `{command.get('test_count', 'n/a')}`"
        )
    lines.extend(["", "## Counts", "", "```json", json.dumps(result.counts, ensure_ascii=False, indent=2), "```", ""])
    lines.extend(["## Failures", ""])
    lines.extend(f"- {failure}" for failure in result.failures) or lines.append("- None")
    lines.extend(["", "## Limitations", ""])
    lines.extend(f"- {item}" for item in result.limitations)
    return "\n".join(lines) + "\n"


def _run_gate(name: str, function: Callable[[], tuple[dict[str, Any], dict[str, Any]]]) -> tuple[dict[str, Any], dict[str, Any]]:
    try:
        return function()
    except Exception as exc:
        return ({"passed": False, "errors": [str(exc)]}, {})


def _collection_gate(config: AcceptanceConfig) -> tuple[dict[str, Any], dict[str, Any]]:
    directory = config.collection_dir
    candidates_path = directory / "candidates.csv"
    manifest = _load_json(directory / "collection-manifest.json")
    with candidates_path.open(newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    errors: list[str] = []
    counts = {
        "collection_rows": len(rows),
        "collection_subreddits": 0,
        "collection_unique_urls": 0,
    }
    batch_id = _text(manifest.get("batch_id"))
    minimum, maximum = _range_from_manifest(manifest)
    if not minimum <= len(rows) <= maximum:
        errors.append(f"candidate count {len(rows)} is outside {minimum}-{maximum}")
    canonical_urls: list[str] = []
    subreddits: set[str] = set()
    for index, row in enumerate(rows, 1):
        try:
            url = canonicalize_reddit_url(_text(row.get("url")))
            if not is_reddit_thread_url(url):
                raise ValueError("not a Reddit thread URL")
        except ValueError as exc:
            errors.append(f"row {index}: invalid canonical Reddit URL ({exc})")
            continue
        canonical_urls.append(url)
        subreddit = _text(row.get("subreddit")).removeprefix("r/")
        if subreddit:
            subreddits.add(subreddit.lower())
        if row.get("review_status") != "reviewed":
            errors.append(f"row {index}: review_status must be reviewed")
        if row.get("access_status") != "accessible":
            errors.append(f"row {index}: access_status must be accessible")
        if _text(row.get("batch_id")) != batch_id:
            errors.append(f"row {index}: batch_id mismatch")
        if len(_text(row.get("text"))) == 0 or len(_text(row.get("text"))) > 500:
            errors.append(f"row {index}: summary must be 1-500 characters")
        if not _text(row.get("source")) or not _text(row.get("channel")):
            errors.append(f"row {index}: source and channel are required")
        if not (_text(row.get("original_query")) or _text(row.get("discovery_method"))):
            errors.append(f"row {index}: original_query or discovery_method is required")
        if not _timezone_aware(_text(row.get("collected_at"))):
            errors.append(f"row {index}: collected_at must be timezone-aware")
        marker = _placeholder_marker(row)
        if marker:
            errors.append(f"row {index}: forbidden placeholder/sample marker {marker}")
    counts["collection_subreddits"] = len(subreddits)
    counts["collection_unique_urls"] = len(set(canonical_urls))
    if len(canonical_urls) != len(set(canonical_urls)):
        errors.append("candidate URLs are not unique after canonicalization")
    if not 3 <= len(subreddits) <= 5:
        errors.append(f"expected 3-5 subreddits, found {len(subreddits)}")
    integrity = manifest.get("integrity", {})
    expected_sha = _text(integrity.get("candidates_sha256"))
    actual_sha = _sha256(candidates_path)
    if expected_sha != actual_sha:
        errors.append(f"candidates SHA-256 mismatch; expected {expected_sha}, found {actual_sha}")
    candidate_counts = manifest.get("candidate_file_counts", {})
    if candidate_counts.get("rows") != len(rows):
        errors.append("collection manifest row count does not match candidates.csv")
    if candidate_counts.get("unique_canonical_urls") != len(set(canonical_urls)):
        errors.append("collection manifest URL count does not match candidates.csv")
    if candidate_counts.get("subreddits") != len(subreddits):
        errors.append("collection manifest subreddit count does not match candidates.csv")
    collection_counts = manifest.get("collection_counts", {})
    if collection_counts.get("accepted_count") != len(rows):
        errors.append("collection manifest accepted_count does not match candidates.csv")
    for key, value in integrity.items():
        if isinstance(value, bool) and value:
            errors.append(f"collection integrity flag is true: {key}")
    return ({"passed": not errors, "errors": errors, "counts": counts}, counts)


def _run_artifact_gate(config: AcceptanceConfig) -> tuple[dict[str, Any], dict[str, Any]]:
    directory = config.run_dir
    manifest = _load_json(directory / "manifest.json")
    normalized = _load_json(directory / "normalized_candidates.json")
    scored = _load_json(directory / "scored_candidates.json")
    clusters = _load_json(directory / "clusters.json")
    cards = _load_json(directory / "opportunity_cards.json")
    errors: list[str] = []
    raw_rows = _read_candidate_rows(config.collection_dir / "candidates.csv")
    counts = {
        "normalized_count": len(normalized),
        "scored_count": len(scored),
        "cluster_count": len(clusters),
        "card_count": len(cards),
    }
    config_data = manifest.get("config", {})
    counts_data = manifest.get("counts", {})
    if config_data.get("real_data_acceptance") is not True:
        errors.append("run manifest real_data_acceptance is not true")
    output_gate = manifest.get("output_gate", {})
    if output_gate.get("passed") is not True:
        errors.append("run manifest output_gate is not passed")
    if not 5 <= len(cards) <= 10:
        errors.append(f"card count {len(cards)} is outside 5-10")
    expected_pairs = (
        ("accepted_count", len(normalized)),
        ("scored_count", len(scored)),
        ("cluster_count", len(clusters)),
        ("card_count", len(cards)),
    )
    for key, actual in expected_pairs:
        if counts_data.get(key) != actual:
            errors.append(f"run manifest {key} does not match artifact count {actual}")
    if counts_data.get("input_count") != len(raw_rows):
        errors.append("run manifest input_count does not match collection candidates")
    normalized_by_url: dict[str, dict[str, Any]] = {}
    for item in normalized:
        try:
            normalized_by_url[canonicalize_reddit_url(_text(item.get("url")))] = item
        except ValueError:
            errors.append("normalized candidate contains an invalid URL")
    if len(normalized_by_url) != len(normalized):
        errors.append("normalized candidates do not have unique canonical URLs")
    raw_urls = {_canonical_or_empty(item.get("url")) for item in raw_rows}
    if raw_urls != set(normalized_by_url):
        errors.append("normalized candidates are not traceable to the collection candidate set")
    scored_urls = set()
    for item in scored:
        candidate = item.get("candidate", {})
        try:
            scored_urls.add(canonicalize_reddit_url(_text(candidate.get("url"))))
        except ValueError:
            errors.append("scored candidate contains an invalid candidate URL")
    if scored_urls != set(normalized_by_url):
        errors.append("scored candidates are not traceable to normalized candidates")
    clusters_by_id = {item.get("cluster_id"): item for item in clusters}
    for card in cards:
        card_id = _text(card.get("card_id"))
        cluster_id = _text(card.get("cluster_id"))
        cluster = clusters_by_id.get(cluster_id)
        if not cluster:
            errors.append(f"card {card_id} references missing cluster {cluster_id}")
        evidence_urls: list[str] = []
        for evidence in card.get("evidence", []):
            try:
                url = canonicalize_reddit_url(_text(evidence.get("url")))
            except ValueError:
                errors.append(f"card {card_id} has invalid evidence URL")
                continue
            evidence_urls.append(url)
            candidate = normalized_by_url.get(url)
            if not candidate:
                errors.append(f"card {card_id} evidence is not traceable to normalized candidates")
            for field in ("subreddit", "channel", "batch_id", "access_status", "review_status"):
                if not _text(evidence.get(field)):
                    errors.append(f"card {card_id} evidence missing {field}")
            if not (_text(evidence.get("original_query")) or _text(evidence.get("discovery_method"))):
                errors.append(f"card {card_id} evidence missing query/discovery provenance")
            if candidate and _text(evidence.get("batch_id")) != _text(candidate.get("batch_id")):
                errors.append(f"card {card_id} evidence batch mismatch")
        if len(evidence_urls) < 3 or len(evidence_urls) != len(set(evidence_urls)):
            errors.append(f"card {card_id} must have at least 3 unique evidence URLs")
        if cluster and not set(evidence_urls).issubset(set(cluster.get("member_urls", []))):
            errors.append(f"card {card_id} evidence is not traceable to cluster members")
    for filename in manifest.get("files", []):
        if not (directory / filename).exists():
            errors.append(f"run manifest file is missing: {filename}")
    return ({"passed": not errors, "errors": errors, "counts": counts}, counts)


def _review_gate(config: AcceptanceConfig) -> tuple[dict[str, Any], dict[str, Any]]:
    run_cards = _load_json(config.run_dir / "opportunity_cards.json")
    decisions = _load_json(config.review_dir / "review-decisions.json")
    summary = _load_json(config.review_dir / "review-summary.json")
    errors: list[str] = []
    card_ids = {_text(card.get("card_id")) for card in run_cards}
    cards_by_id = {card.get("card_id"): card for card in run_cards}
    decision_ids = [_text(item.get("card_id")) for item in decisions]
    if len(decisions) != 10 or set(decision_ids) != card_ids or len(set(decision_ids)) != len(decision_ids):
        errors.append("review decisions must cover the 10 cards exactly once")
    if summary.get("gate_passed") is not True:
        errors.append("review summary Gate is not passed")
    coverage = summary.get("coverage", {})
    if coverage.get("cards") != 10 or coverage.get("decisions") != 10 or any(coverage.get(key) for key in ("missing", "extra", "duplicate")):
        errors.append("review summary coverage is not 10/10 without missing, extra, or duplicate decisions")
    if not isinstance(summary.get("observations_count"), int) or summary.get("observations_count", 0) < 5:
        errors.append("review requires at least 5 structured observations")
    selected = tuple(sorted(_string_list(summary.get("selected_card_ids"))))
    decision_by_id = {item.get("card_id"): item for item in decisions}
    actual_selected = tuple(sorted(item.get("card_id") for item in decisions if item.get("action") in {"validate", "prototype"}))
    if not 1 <= len(selected) <= 3 or selected != actual_selected:
        errors.append("review selected card IDs do not match 1-3 validate/prototype decisions")
    clusters = {item.get("cluster_id") for item in _load_json(config.run_dir / "clusters.json")}
    for item in decisions:
        if item.get("cluster_id") not in clusters:
            errors.append(f"review decision references missing cluster: {item.get('cluster_id')}")
        card = cards_by_id.get(item.get("card_id"))
        if not card or item.get("cluster_id") != card.get("cluster_id"):
            errors.append(f"review decision card/cluster mismatch: {item.get('card_id')}")
    counts = {"review_cards": len(run_cards), "review_decisions": len(decisions), "review_observations": summary.get("observations_count", 0), "selected_card_count": len(selected)}
    return ({"passed": not errors, "errors": errors, "counts": counts}, counts)


def _validation_gate(config: AcceptanceConfig) -> tuple[dict[str, Any], dict[str, Any]]:
    cards = _load_json(config.run_dir / "opportunity_cards.json")
    review_summary = _load_json(config.review_dir / "review-summary.json")
    manifest = _load_json(config.validation_dir / "manifest.json")
    errors: list[str] = []
    selected = tuple(sorted(_string_list(review_summary.get("selected_card_ids"))))
    if manifest.get("gate_passed") is not True:
        errors.append("validation manifest Gate is not passed")
    if tuple(sorted(_string_list(manifest.get("selected_card_ids")))) != selected:
        errors.append("validation selected IDs do not match review selected IDs")
    if manifest.get("pack_count") != len(selected) or not 1 <= len(selected) <= 3:
        errors.append("validation pack count does not match selected 1-3")
    cards_by_id = {card.get("card_id"): card for card in cards}
    for card_id in selected:
        path = config.validation_dir / f"{card_id}.json"
        if not path.exists():
            errors.append(f"validation pack is missing: {card_id}")
            continue
        pack = _load_json(path)
        card = cards_by_id.get(card_id, {})
        if pack.get("pack_id") != f"pack-{card_id}" or pack.get("card_id") != card_id:
            errors.append(f"validation pack identity mismatch: {card_id}")
        if pack.get("cluster_id") != card.get("cluster_id") or pack.get("review_action") not in {"validate", "prototype"}:
            errors.append(f"validation pack card/action mismatch: {card_id}")
        if pack.get("status") != "planned":
            errors.append(f"validation pack is not planned: {card_id}")
        evidence = pack.get("evidence", [])
        card_urls = {_canonical_or_empty(item.get("url")) for item in card.get("evidence", [])}
        pack_urls = [_canonical_or_empty(item.get("url")) for item in evidence]
        if not 3 <= len(evidence) <= 5 or len(pack_urls) != len(set(pack_urls)) or not set(pack_urls).issubset(card_urls):
            errors.append(f"validation evidence boundary failed: {card_id}")
        for index, item in enumerate(evidence, 1):
            required = ("url", "subreddit", "short_summary", "signal_contribution", "channel", "batch_id", "access_status", "review_status", "why_selected")
            if not isinstance(item, dict) or not all(_text(item.get(field)) for field in required):
                errors.append(f"validation evidence provenance incomplete: {card_id}/{index}")
            if isinstance(item, dict) and not (_text(item.get("original_query")) or _text(item.get("discovery_method"))):
                errors.append(f"validation evidence query/discovery missing: {card_id}/{index}")
        if len(pack.get("pass_criteria", [])) < 3 or len(pack.get("fail_criteria", [])) < 2 or len(pack.get("stop_conditions", [])) < 2:
            errors.append(f"validation quantitative criteria/stop conditions incomplete: {card_id}")
        if any(not re.search(r"\d", _text(item.get("threshold"))) for item in pack.get("pass_criteria", []) + pack.get("fail_criteria", [])):
            errors.append(f"validation thresholds are not quantitative: {card_id}")
        experiment = pack.get("experiment", {})
        if experiment.get("status", "planned") != "planned":
            errors.append(f"validation experiment is not planned: {card_id}")
        if not pack.get("distribution_channels") or not pack.get("compliance_and_platform_dependencies"):
            errors.append(f"validation distribution/compliance incomplete: {card_id}")
        payment = _flatten_text(pack.get("willingness_to_pay_boundary")).lower()
        if "direct" not in payment or ("score" not in payment and "heat" not in payment) or "not" not in payment:
            errors.append(f"validation payment boundary incomplete: {card_id}")
        if _forbidden_marker(pack):
            errors.append(f"validation pack contains placeholder/private marker: {card_id}")
    counts = {"validation_pack_count": manifest.get("pack_count", 0), "validation_selected_count": len(selected)}
    return ({"passed": not errors, "errors": errors, "counts": counts}, counts)


def _python_gate(config: AcceptanceConfig) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    if not config.run_full_tests:
        return ({"passed": False, "errors": ["full unittest was not run in this acceptance invocation"]}, [])
    if sys_version_less_than_311():
        return ({"passed": False, "errors": ["Python >=3.11 is required"]}, [])
    # -B: never write __pycache__/*.pyc into code_root -- in the real plugin
    # invocation this is the vendored tool/ package snapshot, which must stay
    # exactly as installed (see the -B usage in commands.mjs's buildFixedArgv
    # for the same reasoning, applied there to the other three CLI commands).
    # sys.executable, not a bare "python3.11": inside the real sandbox, PATH
    # is restricted and a bare command name resolves to nothing (this is the
    # same class of problem the host's auxiliaryProvisioner mechanism solves
    # for the top-level adapter process). The interpreter already running
    # this Gate check is by construction the correct managed Python 3.11.
    command = [sys.executable, "-B", "-m", "unittest", "discover", "-s", "tests", "-v"]
    try:
        completed = subprocess.run(command, cwd=config.code_root, capture_output=True, text=True, check=False)
    except OSError as exc:
        return ({"passed": False, "errors": [f"full unittest could not start: {exc}"]}, [])
    output = f"{completed.stdout}\n{completed.stderr}"
    match = TEST_COUNT_PATTERN.search(output)
    test_count = int(match.group(1)) if match else None
    # The published record must not embed sys.executable's real absolute
    # path (leaks the local username/filesystem layout, and trips this same
    # file's own PRIVATE_PATH_PATTERN scan below) -- report a stable logical
    # label for what actually ran instead of the resolved interpreter path.
    command_record = {
        "command": " ".join(["python3.11", *command[1:]]),
        "exit_code": completed.returncode,
        "test_count": test_count,
    }
    errors: list[str] = []
    if completed.returncode != 0:
        errors.append(f"full unittest exited {completed.returncode}")
    if test_count is None:
        errors.append("full unittest output did not report a test count")
    return ({"passed": not errors, "errors": errors, "test_count": test_count}, [command_record])


def _history_gate(config: AcceptanceConfig) -> tuple[dict[str, Any], dict[str, Any]]:
    """Scan every materialized batch file (collection/run/review/validation)
    for secrets and private paths.

    This replaces the old git-status-based Gate: the real Workbench adapter
    only ever sees a host-materialized, read-only copy of the batch data
    (stage-projection.mjs), never the real synced history repository's own
    .git directory, so a live git-status check is not something this process
    can perform. Byte-level tamper-evidence for already-accepted stage
    artifacts is the host's own job (every readback re-verifies digest/size,
    per the Workbench's Job-scoped artifact integrity contract) -- this Gate
    exists to catch content this process CAN see: secrets or private paths
    that should never have been published into the history at all.
    """
    errors: list[str] = []
    scanned = 0
    for directory in (config.collection_dir, config.run_dir, config.review_dir, config.validation_dir):
        for path in sorted(directory.rglob("*")):
            if not path.is_file():
                continue
            scanned += 1
            try:
                text = path.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                continue
            relative = str(path.relative_to(directory.parent))
            errors.extend(f"{relative}: {error}" for error in _scan_text(text, relative))
    return ({"passed": not errors, "errors": errors, "files_checked": scanned}, {"history_files_checked": scanned})


def _git_identity(repo_root: Path) -> tuple[str, str]:
    try:
        return (
            _git(repo_root, ["rev-parse", "HEAD"]).strip(),
            _git(repo_root, ["symbolic-ref", "--short", "HEAD"]).strip(),
        )
    except (OSError, subprocess.CalledProcessError):
        return "unknown", "unknown"


def _git(repo_root: Path, args: list[str]) -> str:
    completed = subprocess.run(["git", *args], cwd=repo_root, capture_output=True, text=True, check=True)
    return completed.stdout


def _scan_text(text: str, relative: str) -> list[str]:
    clean = text.replace("REDDIT_BEARER_TOKEN", "")
    errors: list[str] = []
    if PRIVATE_PATH_PATTERN.search(clean):
        errors.append("private absolute path found")
    if any(pattern.search(clean) for pattern in TOKEN_PATTERNS):
        errors.append("possible credential/token found")
    if relative.endswith("candidates.csv"):
        try:
            rows = list(csv.DictReader(clean.splitlines()))
            if any(len(_text(row.get("text"))) > 500 for row in rows):
                errors.append("candidate summary exceeds 500 characters")
        except csv.Error:
            errors.append("candidate CSV cannot be parsed")
    return errors


def _load_json(path: Path) -> Any:
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def _read_candidate_rows(path: Path) -> list[dict[str, Any]]:
    with path.open(newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _range_from_manifest(manifest: dict[str, Any]) -> tuple[int, int]:
    values = manifest.get("acceptable_count_range", [80, 120])
    return int(values[0]), int(values[1])


def _canonical_or_empty(value: Any) -> str:
    try:
        return canonicalize_reddit_url(_text(value))
    except ValueError:
        return ""


def _placeholder_marker(value: Any) -> str:
    lowered = _flatten_text(value).lower()
    return next((marker for marker in PLACEHOLDER_MARKERS if marker in lowered), "")


def _forbidden_marker(value: Any) -> str:
    text = _flatten_text(value).lower()
    if "/users/" in text or "/home/" in text:
        return "private path"
    return next((marker for marker in PLACEHOLDER_MARKERS if marker in text), "")


def _timezone_aware(value: str) -> bool:
    try:
        parsed = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return False
    return parsed.tzinfo is not None and parsed.utcoffset() is not None


def _string_list(value: Any) -> list[str]:
    return [str(item).strip() for item in value] if isinstance(value, list) else []


def _flatten_text(value: Any) -> str:
    if isinstance(value, dict):
        return " ".join(f"{_flatten_text(key)} {_flatten_text(item)}" for key, item in value.items())
    if isinstance(value, (list, tuple, set)):
        return " ".join(_flatten_text(item) for item in value)
    return str(value) if value is not None else ""


def _text(value: Any) -> str:
    return str(value).strip() if value is not None else ""


def sys_version_less_than_311() -> bool:
    return sys.version_info < (3, 11)
