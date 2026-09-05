"""Stable identities for discovery candidates."""

from __future__ import annotations

import hashlib

from .canonicalization import canonicalize_reddit_url


CANDIDATE_ID_ALGORITHM = "sha256(canonical Reddit URL UTF-8 bytes)"
CANDIDATE_ID_PREFIX = "cand_"


def candidate_id_for_url(url: str) -> str:
    """Return the only supported candidate identity for a canonical Reddit URL."""
    canonical = canonicalize_reddit_url(url)
    digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    return f"{CANDIDATE_ID_PREFIX}{digest}"
