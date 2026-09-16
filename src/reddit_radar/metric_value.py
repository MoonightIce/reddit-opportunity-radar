"""Metric values that can honestly say "the provider had no data".

Real providers return gaps.  Semrush reported no Keyword Difficulty at all
for `EV battery state of health`, and the schema at the time demanded a
finite 0-100 number — leaving only two dishonest options: write 0, which
*passes* a `max_kd <= 45` check and manufactures a false positive, or invent
100.  Neither is an observation.

So a metric is either an observed number or an explicit unavailable record,
and an unavailable metric **never satisfies a threshold**.  It is not zero,
it is not a pass, and it cannot be silently treated as either.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

UNAVAILABLE_REASON_KEY = "unavailable_reason"
_MAX_REASON = 300


class MetricValueError(ValueError):
    """Raised when a metric is neither a valid number nor a valid gap record."""


@dataclass(frozen=True)
class MetricValue:
    """An observed number, or a recorded absence of one."""

    available: bool
    value: float | None = None
    reason: str | None = None

    @property
    def actual(self) -> Any:
        """What to record in a check's `actual` field."""
        if self.available:
            return self.value
        return {"status": "unavailable", "reason": self.reason}


def parse_metric_value(metric: Mapping[str, Any], label: str, *, kind: str) -> MetricValue:
    """Read a metric's value, accepting `value: null` + a stated reason as a gap.

    `kind` is "int" (non-negative whole), "kd" (0-100) or "number" (>= 0).
    """
    if not isinstance(metric, Mapping):
        raise MetricValueError(f"{label} must be an object")
    value = metric.get("value")

    if value is None:
        reason = metric.get(UNAVAILABLE_REASON_KEY)
        if not isinstance(reason, str) or not reason.strip():
            raise MetricValueError(
                f"{label}.value is null, so {label}.{UNAVAILABLE_REASON_KEY} must state "
                f"what the provider reported"
            )
        if len(reason) > _MAX_REASON:
            raise MetricValueError(f"{label}.{UNAVAILABLE_REASON_KEY} exceeds {_MAX_REASON} characters")
        return MetricValue(available=False, reason=reason.strip())

    if UNAVAILABLE_REASON_KEY in metric:
        raise MetricValueError(
            f"{label} carries both a value and {UNAVAILABLE_REASON_KEY}; it must be one or the other"
        )

    if kind == "int":
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise MetricValueError(f"{label}.value must be a non-negative integer")
        return MetricValue(available=True, value=float(value))

    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise MetricValueError(f"{label}.value must be a number")
    number = float(value)
    if not math.isfinite(number):
        raise MetricValueError(f"{label}.value must be finite")
    if number < 0:
        raise MetricValueError(f"{label}.value must be >= 0")
    if kind == "kd" and number > 100:
        raise MetricValueError(f"{label}.value must be 0..100")
    return MetricValue(available=True, value=number)


def satisfies(metric: MetricValue, operator: str, threshold: float) -> bool:
    """Compare a metric against a threshold. An unavailable metric always fails."""
    if not metric.available:
        return False
    if operator == ">=":
        return metric.value >= threshold
    if operator == "<=":
        return metric.value <= threshold
    raise MetricValueError(f"unsupported operator {operator!r}")


def kdroi(volume: MetricValue, cpc: MetricValue, kd: MetricValue) -> float | None:
    """`volume * cpc / kd`, or None when it cannot honestly be computed.

    Returns None if any input is unavailable, and also when KD is zero — the
    source table shows `~` rather than a number for its KD-0 row, so an
    undefined ratio is reported as undefined rather than as infinity.
    """
    if not (volume.available and cpc.available and kd.available):
        return None
    if kd.value == 0:
        return None
    return volume.value * cpc.value / kd.value


def rank_by_kdroi(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Order rows by kdroi descending; rows without a kdroi sort last, by keyword.

    Ranking is produced independently of any pass/fail gate.  The method's
    primary output is "which one first", and a binary gate cannot express it.
    """
    def key(row: dict[str, Any]) -> tuple[int, float, str]:
        score = row.get("kdroi")
        if score is None:
            return (1, 0.0, str(row.get("keyword", "")))
        return (0, -float(score), str(row.get("keyword", "")))

    ordered = sorted(rows, key=key)
    for position, row in enumerate(ordered, start=1):
        row["rank"] = position
    return ordered
