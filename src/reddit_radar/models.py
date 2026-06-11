from dataclasses import dataclass, field
from datetime import datetime, timezone


@dataclass(frozen=True)
class CandidatePost:
    title: str
    url: str
    subreddit: str = ""
    source: str = "manual"
    text: str = ""
    score: int = 0
    comments: int = 0
    created_at: str = ""
    collected_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())


@dataclass(frozen=True)
class ScoredSignal:
    candidate: CandidatePost
    total: int
    matches: dict[str, list[str]]
    recommendation: str

