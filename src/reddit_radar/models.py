from dataclasses import asdict, dataclass, field, replace
from datetime import datetime, timezone
from typing import Any, Optional

from .candidate_identity import candidate_id_for_url

REVIEW_STATUSES = frozenset({"pending", "reviewed", "unavailable", "rejected"})
ACCESS_STATUSES = frozenset({"accessible", "unavailable", "restricted", "unknown"})


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _optional_int(value: Any) -> Optional[int]:
    if value in (None, ""):
        return None
    try:
        return int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"expected an integer or null, got {value!r}") from exc


@dataclass(frozen=True)
class CandidatePost:
    title: str
    url: str
    subreddit: str = ""
    source: str = "manual"
    text: str = ""
    channel: str = ""
    original_query: str = ""
    discovery_method: str = ""
    batch_id: str = ""
    candidate_id: str = ""
    review_status: str = "pending"
    access_status: str = "unknown"
    score: Optional[int] = None
    comments: Optional[int] = None
    created_at: Optional[str] = None
    collected_at: str = field(default_factory=utc_now_iso)
    provenance_complete: bool = False

    def __post_init__(self) -> None:
        # Candidate identity is derived from the URL, never from an input claim.
        if self.url:
            try:
                object.__setattr__(self, "candidate_id", candidate_id_for_url(self.url))
            except ValueError:
                # Legacy non-Reddit sample rows remain readable; discovery validators
                # reject them before they can become a discovery candidate.
                object.__setattr__(self, "candidate_id", "")

    @property
    def canonical_url(self) -> str:
        return self.url

    @classmethod
    def from_mapping(cls, row: dict[str, Any]) -> "CandidatePost":
        """Read known fields while keeping old files and nullable metrics compatible."""
        url = row.get("url") or row.get("canonical_url") or ""
        candidate = cls(
            title=str(row.get("title") or "").strip(),
            url=str(url).strip(),
            subreddit=str(row.get("subreddit") or "").strip().removeprefix("r/"),
            source=str(row.get("source") or "").strip(),
            text=str(row.get("text") or "").strip(),
            channel=str(row.get("channel") or "").strip(),
            original_query=str(row.get("original_query") or "").strip(),
            discovery_method=str(row.get("discovery_method") or "").strip(),
            batch_id=str(row.get("batch_id") or "").strip(),
            candidate_id="",
            review_status=str(row.get("review_status") or "pending").strip(),
            access_status=str(row.get("access_status") or "unknown").strip().lower(),
            score=_optional_int(row.get("score")),
            comments=_optional_int(row.get("comments")),
            created_at=(str(row["created_at"]).strip() if row.get("created_at") not in (None, "") else None),
            collected_at=str(row.get("collected_at") or "").strip(),
            provenance_complete=False,
        )
        return replace(
            candidate,
            provenance_complete=(
                "review_status" in row and has_complete_provenance(candidate)
            ),
        )

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def has_complete_provenance(candidate: CandidatePost) -> bool:
    """Compute provenance from fields; the serialized boolean is never authoritative."""
    return bool(
        candidate.source
        and candidate.channel
        and candidate.batch_id
        and candidate.collected_at
        and candidate.review_status in REVIEW_STATUSES
        and (candidate.original_query or candidate.discovery_method)
    )


@dataclass(frozen=True)
class ScoredSignal:
    candidate: CandidatePost
    total: int
    matches: dict[str, list[str]]
    recommendation: str
