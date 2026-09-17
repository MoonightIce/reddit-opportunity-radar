"""S2b: 小词 → 兄弟词 → 父词.

《保小图大》 says a keyword's worth is not only its own numbers but where it
leads: win a small term on its own domain, pull the siblings in, then the
parent. Its consequence for selection is blunt — an isolated high-kdroi term
with no parent to grow into is worth less than a slightly weaker one sitting
in a good family.

A flat ranking cannot express that, so this derives the family tree.

Kinship is read from token containment and nothing else. `invoice generator`
is a parent of `invoice generator free` because its tokens are a proper subset;
no meaning is inferred, no synonym is guessed, and two keywords that merely
look related stay unrelated unless the tokens say so. That is narrow on
purpose — a wrong parent would quietly mislead selection.

This computes no score. 《保小图大》 states the consideration exists; it never
says how to weigh a family against a kdroi, so the structure is exposed and
the choice stays with the reader.
"""

from __future__ import annotations

import datetime as _dt
import json
import re
import shutil
import tempfile
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from .discovery_plan import (
    _bytes_digest,
    _digest,
    _pretty_json,
    _publish_staging_directory,
)
from .keyword_source import SCHEMA_VERSION as CANDIDATES_SCHEMA_VERSION

SCHEMA_VERSION = "reddit-opportunity-radar.keyword-family/v1"
MANIFEST_SCHEMA_VERSION = "reddit-opportunity-radar.keyword-family-manifest/v1"

_WS = re.compile(r"\s+")


class KeywordFamilyError(ValueError):
    """Raised when a candidate set cannot be read as a family tree."""


def tokenize(keyword: str) -> frozenset[str]:
    """Kinship is decided on this set. Order and repetition are not meaning."""
    return frozenset(t for t in _WS.split(keyword.strip().casefold()) if t)


def _nearest_parent(
    keyword: str, tokens: frozenset[str], pool: Sequence[tuple[str, frozenset[str]]]
) -> str | None:
    """The most specific keyword this one extends, or None if it extends nothing.

    Among all proper token-subsets present in the pool the nearest parent is the
    largest; ties break on the keyword text so the tree is deterministic.
    """
    best: tuple[int, str] | None = None
    for other, other_tokens in pool:
        if other == keyword or not other_tokens < tokens:
            continue
        rank = (len(other_tokens), other)
        if best is None or rank > best:
            best = rank
    return best[1] if best else None


def build_family_tree(
    candidates: Mapping[str, Any],
    *,
    metrics: Mapping[str, Mapping[str, Any]] | None = None,
    built_at: str | None = None,
) -> dict[str, Any]:
    """Derive parents, siblings and families from a candidate set."""
    if candidates.get("schema_version") != CANDIDATES_SCHEMA_VERSION:
        raise KeywordFamilyError("input is not a supported keyword candidate set")
    rows = candidates.get("candidates")
    if not isinstance(rows, Sequence) or not rows:
        raise KeywordFamilyError("candidate set is empty")

    pool: list[tuple[str, frozenset[str]]] = []
    seen: set[str] = set()
    for row in rows:
        keyword = row["keyword"]
        key = _WS.sub(" ", keyword.strip().casefold())
        if key in seen:
            continue
        seen.add(key)
        pool.append((keyword, tokenize(keyword)))

    parent_of: dict[str, str | None] = {
        keyword: _nearest_parent(keyword, tokens, pool) for keyword, tokens in pool
    }
    children: dict[str, list[str]] = {keyword: [] for keyword, _ in pool}
    for keyword, parent in parent_of.items():
        if parent is not None:
            children[parent].append(keyword)

    def root_of(keyword: str) -> str:
        seen_chain: set[str] = set()
        current = keyword
        while True:
            parent = parent_of.get(current)
            # A cycle cannot arise from proper subsets, but never loop on bad input.
            if parent is None or parent in seen_chain:
                return current
            seen_chain.add(current)
            current = parent

    roots = {keyword: root_of(keyword) for keyword, _ in pool}
    family_size: dict[str, int] = {}
    for root in roots.values():
        family_size[root] = family_size.get(root, 0) + 1

    def depth_of(keyword: str) -> int:
        depth, current = 0, keyword
        while (parent := parent_of.get(current)) is not None and depth < 64:
            depth += 1
            current = parent
        return depth

    entries: list[dict[str, Any]] = []
    for keyword, tokens in pool:
        parent = parent_of[keyword]
        siblings = sorted(
            other for other, other_parent in parent_of.items()
            if other != keyword and other_parent == parent and parent is not None
        )
        entry: dict[str, Any] = {
            "keyword": keyword,
            "tokens": len(tokens),
            "parent": parent,
            "children": sorted(children[keyword]),
            "child_count": len(children[keyword]),
            "siblings": siblings,
            "sibling_count": len(siblings),
            "family_root": roots[keyword],
            "family_size": family_size[roots[keyword]],
            "depth": depth_of(keyword),
            # 《保小图大》's actual question: does winning this one lead anywhere?
            "is_entry_point": parent is not None,
            "is_isolated": parent is None and not children[keyword],
        }
        if metrics and keyword in metrics:
            entry["metrics"] = dict(metrics[keyword])
        if metrics and parent and parent in metrics:
            entry["parent_metrics"] = dict(metrics[parent])
        entries.append(entry)

    entries.sort(key=lambda row: (row["family_root"], row["depth"], row["keyword"]))

    families = sorted(
        (
            {
                "root": root,
                "size": size,
                "max_depth": max(
                    (e["depth"] for e in entries if e["family_root"] == root), default=0
                ),
            }
            for root, size in family_size.items()
        ),
        key=lambda f: (-f["size"], f["root"]),
    )

    timestamp = built_at or _dt.datetime.now(_dt.timezone.utc).astimezone().replace(
        microsecond=0
    ).isoformat()
    result: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "stage": "keyword_family",
        "batch_id": candidates["batch_id"],
        "candidates_digest": candidates["candidates_digest"],
        "built_at": timestamp,
        "kinship_basis": "token_containment",
        "counts": {
            "keywords": len(entries),
            "families": len(families),
            "isolated": sum(1 for e in entries if e["is_isolated"]),
            "entry_points": sum(1 for e in entries if e["is_entry_point"]),
            "roots_with_children": sum(1 for f in families if f["size"] > 1),
            "metrics_attached": sum(1 for e in entries if "metrics" in e),
        },
        "families": families,
        "keywords": entries,
        "notes": [
            "亲缘关系只由 token 包含决定，不推断语义、不猜同义词。",
            "本阶段不计算任何分数；《保小图大》只说选词要看它通向哪里，没说怎么加权。",
            "is_isolated=true 表示既无父词也无子词：kdroi 再高也只有它自己。",
        ],
    }
    result["family_digest"] = _digest({k: v for k, v in result.items() if k != "family_digest"})
    return result


def load_metrics(ranking_dir: Path) -> dict[str, dict[str, Any]]:
    """Optional overlay: metrics for whichever keywords survived S2."""
    path = Path(ranking_dir) / "ranked-keywords.json"
    if not path.is_file():
        raise KeywordFamilyError(f"ranking dir has no ranked-keywords.json: {ranking_dir}")
    ranking = json.loads(path.read_text("utf-8"))
    return {
        row["keyword"]: {
            "volume": row.get("volume"),
            "keyword_difficulty": row.get("keyword_difficulty"),
            "cpc": row.get("cpc"),
            "kdroi": row.get("kdroi"),
            "rank": row.get("rank"),
        }
        for row in ranking.get("ranked_keywords", [])
    }


def write_family_tree(tree: Mapping[str, Any], output_dir: Path) -> dict[str, Any]:
    """Atomically publish the family tree and a manifest."""
    if tree.get("schema_version") != SCHEMA_VERSION:
        raise KeywordFamilyError("invalid family tree")
    expected = _digest({k: v for k, v in tree.items() if k != "family_digest"})
    if tree.get("family_digest") != expected:
        raise KeywordFamilyError("family digest does not match its content")

    target = Path(output_dir)
    if target.exists():
        raise KeywordFamilyError(f"output directory already exists: {target}")
    target.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=f".{target.name}.", dir=str(target.parent)))
    try:
        data = _pretty_json(dict(tree))
        (staging / "keyword-families.json").write_bytes(data)
        artifact = {
            "path": "keyword-families.json", "mime": "application/json",
            "size": len(data), "sha256": _bytes_digest(data),
        }
        manifest: dict[str, Any] = {
            "schema_version": MANIFEST_SCHEMA_VERSION,
            "batch_id": tree["batch_id"],
            "stage": "keyword_family",
            "state": "built",
            "waiting_for": None,
            "generated_at": tree["built_at"],
            "started_at": tree["built_at"],
            "finished_at": tree["built_at"],
            "candidates_digest": tree["candidates_digest"],
            "family_digest": tree["family_digest"],
            "kinship_basis": tree["kinship_basis"],
            "counts": dict(tree["counts"]),
            "adapter_versions": {"keyword_family": SCHEMA_VERSION},
            "output_artifacts": {"keyword-families.json": artifact},
            "artifacts": {"keyword-families.json": artifact},
            "files": ["keyword-families.json", "manifest.json"],
            "limitations": [
                "offline derivation only; no network request was made",
                "kinship is token containment, not meaning",
                "no score is computed; selection remains a human judgement",
            ],
        }
        manifest["manifest_digest"] = _digest(manifest)
        (staging / "manifest.json").write_bytes(_pretty_json(manifest))
        _publish_staging_directory(staging, target)
    except Exception:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    return manifest
