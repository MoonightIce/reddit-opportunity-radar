from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from typing import Any, Iterable

from .models import ScoredSignal


@dataclass(frozen=True)
class Cluster:
    cluster_id: str
    direction_key: str
    persona_family: str
    member_urls: tuple[str, ...]
    matched_tags: tuple[str, ...]
    merge_rationale: str
    candidate_count: int
    aggregate_score: int
    members: tuple[ScoredSignal, ...] = field(repr=False, compare=False)
    member_tags: tuple[dict[str, Any], ...] = field(
        default_factory=tuple, repr=False, compare=False
    )
    primary_workflow: str = ""
    secondary_workflows: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "cluster_id": self.cluster_id,
            "direction_key": self.direction_key,
            "persona_family": self.persona_family,
            "primary_workflow": self.primary_workflow or _cluster_workflow_fallback(self.matched_tags),
            "secondary_workflows": list(self.secondary_workflows),
            "member_urls": list(self.member_urls),
            "matched_tags": list(self.matched_tags),
            "merge_rationale": self.merge_rationale,
            "candidate_count": self.candidate_count,
            "aggregate_score": self.aggregate_score,
            "members": [
                _member_audit_record(
                    signal,
                    self.member_tags[index]
                    if index < len(self.member_tags)
                    else _fallback_member_tags(self.matched_tags),
                )
                for index, signal in enumerate(self.members)
            ],
        }


@dataclass(frozen=True)
class ClusteringResult:
    clusters: tuple[Cluster, ...]
    unclassified: tuple[dict[str, Any], ...]


@dataclass(frozen=True)
class _Profile:
    signal: ScoredSignal
    persona_family: str
    workflow_tags: frozenset[str]
    problem_tags: frozenset[str]
    workflow_matches: tuple[tuple[str, tuple[str, ...]], ...]
    primary_workflow: str | None
    secondary_workflows: tuple[str, ...]
    workflow_selection_rationale: str


def cluster_scored_candidates(
    signals: Iterable[ScoredSignal],
    rules: dict[str, Any],
) -> ClusteringResult:
    profiles = [_profile(signal, rules) for signal in signals]
    profiles.sort(key=lambda item: item.signal.candidate.url)
    groups: dict[str, list[_Profile]] = {}
    unclassified: list[dict[str, Any]] = []

    for profile in profiles:
        if not profile.primary_workflow:
            unclassified.append(
                {
                    "url": profile.signal.candidate.url,
                    "subreddit": profile.signal.candidate.subreddit,
                    "reason": "no explicit workflow tag",
                    "matched_tags": sorted(profile.problem_tags),
                    "workflow_tags": sorted(profile.workflow_tags),
                }
            )
            continue
        direction_key = f"{profile.persona_family}|{profile.primary_workflow}"
        groups.setdefault(direction_key, []).append(profile)

    clusters = tuple(
        sorted((_build_cluster(group) for group in groups.values()), key=lambda item: item.direction_key)
    )
    unclassified.sort(key=lambda item: item["url"])
    return ClusteringResult(clusters=clusters, unclassified=tuple(unclassified))


def _profile(signal: ScoredSignal, rules: dict[str, Any]) -> _Profile:
    candidate = signal.candidate
    corpus = f"{candidate.title}\n{candidate.text}\n" + " ".join(
        term for terms in signal.matches.values() for term in terms
    )
    lowered = corpus.lower()
    persona = _persona_family(candidate.subreddit, rules.get("persona_aliases", {}))
    workflow_matches, primary, secondary, rationale = _select_workflow(lowered, rules)
    problems = _matched_tags(lowered, rules.get("problem_tags", {}))
    return _Profile(
        signal=signal,
        persona_family=persona,
        workflow_tags=frozenset(workflow_matches),
        problem_tags=frozenset(problems),
        workflow_matches=tuple(
            (tag, tuple(workflow_matches[tag])) for tag in sorted(workflow_matches)
        ),
        primary_workflow=primary,
        secondary_workflows=secondary,
        workflow_selection_rationale=rationale,
    )


def _persona_family(subreddit: str, rules: dict[str, Any]) -> str:
    lowered_subreddit = subreddit.lower()
    for persona, aliases in rules.items():
        accepted = {str(persona).lower(), *(str(item).lower() for item in aliases)}
        if lowered_subreddit in accepted:
            return f"persona:{persona}"
    return f"subreddit:{lowered_subreddit or 'unknown'}"


def _matched_tags(corpus: str, rules: dict[str, Any]) -> set[str]:
    return {
        tag
        for tag, terms in rules.items()
        if any(str(term).lower() in corpus for term in terms)
    }


def _select_workflow(
    corpus: str,
    rules: dict[str, Any],
) -> tuple[dict[str, tuple[str, ...]], str | None, tuple[str, ...], str]:
    evidence: dict[str, tuple[tuple[str, int], ...]] = {}
    for tag, terms in rules.get("workflow_tags", {}).items():
        matches: list[tuple[str, int]] = []
        for raw_term in terms:
            term = str(raw_term).strip()
            lowered_term = term.lower()
            if lowered_term and lowered_term in corpus:
                matches.append((term, corpus.count(lowered_term)))
        if matches:
            evidence[str(tag)] = tuple(matches)

    if not evidence:
        return {}, None, (), "no workflow term matched"

    priorities = rules.get("workflow_priority", {})

    def rank(item: tuple[str, tuple[tuple[str, int], ...]]) -> tuple[int, int, int, int, str]:
        tag, matches = item
        longest_term = max(len(term) for term, _ in matches)
        hit_count = sum(count for _, count in matches)
        weighted_length = sum(len(term) * count for term, count in matches)
        try:
            priority = int(priorities.get(tag, 0))
        except (TypeError, ValueError):
            priority = 0
        return (-longest_term, -hit_count, -weighted_length, -priority, tag)

    ranked = sorted(evidence.items(), key=rank)
    primary, primary_matches = ranked[0]
    secondary = tuple(tag for tag, _ in ranked[1:])
    matched_terms = ", ".join(term for term, _ in primary_matches)
    priority = priorities.get(primary, 0)
    rationale = (
        f"selected {primary} from matched terms [{matched_terms}]; "
        "ranked by longest phrase, hit count, weighted term length, "
        f"workflow_priority ({priority}), then tag name"
    )
    return (
        {tag: tuple(term for term, _ in matches) for tag, matches in evidence.items()},
        primary,
        secondary,
        rationale,
    )


def _build_cluster(group: list[_Profile]) -> Cluster:
    group = sorted(group, key=lambda item: item.signal.candidate.url)
    persona = group[0].persona_family
    primary = group[0].primary_workflow or "unclassified"
    workflows = sorted(set().union(*(item.workflow_tags for item in group)))
    problems = sorted(set().union(*(item.problem_tags for item in group)))
    secondary = tuple(sorted(set().union(*(item.secondary_workflows for item in group))))
    direction_key = "|".join([persona, primary])
    digest = hashlib.sha256(direction_key.encode("utf-8")).hexdigest()[:12]
    tags = [f"persona:{persona}"]
    tags.extend(f"workflow:{tag}" for tag in workflows)
    tags.extend(f"problem:{tag}" for tag in problems)
    return Cluster(
        cluster_id=f"cluster-{digest}",
        direction_key=direction_key,
        persona_family=persona,
        member_urls=tuple(item.signal.candidate.url for item in group),
        matched_tags=tuple(tags),
        merge_rationale=(
            f"same persona family {persona}; primary workflow {primary}; "
            f"secondary workflow tags are explanatory only ({', '.join(secondary) or 'none'}); "
            f"problem tags {', '.join(problems) or 'not explicit'}"
        ),
        candidate_count=len(group),
        aggregate_score=sum(item.signal.total for item in group),
        members=tuple(item.signal for item in group),
        member_tags=tuple(
            {
                "workflow_tags": tuple(sorted(item.workflow_tags)),
                "problem_tags": tuple(sorted(item.problem_tags)),
                "primary_workflow": item.primary_workflow or "",
                "secondary_workflows": item.secondary_workflows,
                "matched_terms": dict(item.workflow_matches),
                "selection_rationale": item.workflow_selection_rationale,
            }
            for item in group
        ),
        primary_workflow=primary,
        secondary_workflows=secondary,
    )


def _fallback_member_tags(tags: tuple[str, ...]) -> dict[str, Any]:
    workflows = tuple(
        sorted(tag.removeprefix("workflow:") for tag in tags if tag.startswith("workflow:"))
    )
    return {
        "workflow_tags": workflows,
        "problem_tags": tuple(
            sorted(tag.removeprefix("problem:") for tag in tags if tag.startswith("problem:"))
        ),
        "primary_workflow": workflows[0] if workflows else "",
        "secondary_workflows": workflows[1:],
        "matched_terms": {},
        "selection_rationale": "legacy cluster without workflow selection audit",
    }


def _member_audit_record(
    signal: ScoredSignal,
    tags: dict[str, Any],
) -> dict[str, Any]:
    candidate = signal.candidate
    primary_workflow = str(tags.get("primary_workflow") or "")
    secondary_workflows = tuple(tags.get("secondary_workflows", ()))
    matched_terms = tags.get("matched_terms", {})
    return {
        "title": candidate.title,
        "url": candidate.url,
        "subreddit": candidate.subreddit,
        "short_summary": candidate.text[:500],
        "score_total": signal.total,
        "recommendation": signal.recommendation,
        "scoring_matches": signal.matches,
        "channel": candidate.channel,
        "source": candidate.source,
        "original_query": candidate.original_query,
        "discovery_method": candidate.discovery_method,
        "batch_id": candidate.batch_id,
        "review_status": candidate.review_status,
        "access_status": candidate.access_status,
        "primary_workflow": primary_workflow,
        "secondary_workflows": list(secondary_workflows),
        "workflow_selection": {
            "matched_terms": {
                str(tag): list(terms) for tag, terms in matched_terms.items()
            },
            "selection_rationale": tags.get("selection_rationale", ""),
        },
        "merge_contribution": {
            "workflow_tags": list(tags.get("workflow_tags", ())),
            "problem_tags": list(tags.get("problem_tags", ())),
            "primary_workflow": primary_workflow,
            "secondary_workflows": list(secondary_workflows),
        },
    }


def _cluster_workflow_fallback(tags: tuple[str, ...]) -> str:
    return next(
        (
            tag.removeprefix("workflow:")
            for tag in tags
            if tag.startswith("workflow:")
        ),
        "unclassified",
    )
