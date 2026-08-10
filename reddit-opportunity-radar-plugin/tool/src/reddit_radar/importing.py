from __future__ import annotations

import csv
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from .canonicalization import canonicalize_reddit_url
from .models import ACCESS_STATUSES, CandidatePost
from .storage import load_json, write_json


REQUIRED_FIELDS = {"title", "url", "subreddit"}


class CandidateImportError(ValueError):
    pass


@dataclass(frozen=True)
class ImportResult:
    imported: int
    skipped_duplicates: int
    destination: Path


def import_candidates(source_path: Path, destination_path: Path, source_name: str = "manual-import") -> ImportResult:
    incoming = _load_candidate_rows(source_path)
    existing = load_json(destination_path) if destination_path.exists() else []
    existing_urls = set()
    for row in existing:
        raw_url = str(row.get("url", "")).strip()
        if raw_url:
            try:
                existing_urls.add(canonicalize_reddit_url(raw_url))
            except ValueError:
                existing_urls.add(raw_url)

    imported = 0
    skipped_duplicates = 0
    output = list(existing)

    for index, row in enumerate(incoming, start=1):
        candidate = _candidate_from_row(row, index, source_name)
        if candidate.url in existing_urls:
            skipped_duplicates += 1
            continue
        output.append(asdict(candidate))
        existing_urls.add(candidate.url)
        imported += 1

    write_json(destination_path, output)
    return ImportResult(imported=imported, skipped_duplicates=skipped_duplicates, destination=destination_path)


def _load_candidate_rows(path: Path) -> list[dict[str, Any]]:
    if path.suffix.lower() == ".json":
        rows = load_json(path)
        if not isinstance(rows, list):
            raise CandidateImportError("JSON import file must contain a list of candidate objects.")
        return rows

    if path.suffix.lower() == ".csv":
        with path.open("r", encoding="utf-8", newline="") as handle:
            return list(csv.DictReader(handle))

    raise CandidateImportError("Import file must be .json or .csv.")


def _candidate_from_row(row: dict[str, Any], index: int, source_name: str) -> CandidatePost:
    missing = sorted(field for field in REQUIRED_FIELDS if not str(row.get(field, "")).strip())
    if missing:
        joined = ", ".join(missing)
        raise CandidateImportError(f"Row {index} is missing required field(s): {joined}.")

    try:
        canonical_url = canonicalize_reddit_url(str(row["url"]).strip())
    except ValueError as exc:
        raise CandidateImportError(f"Row {index} has an invalid Reddit URL.") from exc

    text = str(row.get("text") or "").strip()
    if len(text) > 500:
        raise CandidateImportError(f"Row {index} text must be a short summary of at most 500 characters.")
    access_status = str(row.get("access_status") or "unknown").strip().lower()
    if access_status not in ACCESS_STATUSES:
        raise CandidateImportError(f"Row {index} has an invalid access_status: {access_status!r}.")

    return CandidatePost(
        title=str(row["title"]).strip(),
        url=canonical_url,
        subreddit=str(row["subreddit"]).strip().removeprefix("r/"),
        source=str(row.get("source") or source_name).strip(),
        text=text,
        access_status=access_status,
        score=_int_or_default(row.get("score"), 0),
        comments=_int_or_default(row.get("comments"), 0),
        created_at=(
            str(row["created_at"]).strip()
            if row.get("created_at") not in (None, "")
            else None
        ),
    )


def _int_or_default(value: Any, default: int) -> int | None:
    if value in (None, ""):
        return None
    try:
        return int(value)
    except (TypeError, ValueError) as exc:
        raise CandidateImportError(f"Expected an integer value, got {value!r}.") from exc
