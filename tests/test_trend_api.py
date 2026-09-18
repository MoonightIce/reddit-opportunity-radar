"""S0b's exact reader: the maths, and what it refuses to do."""

from __future__ import annotations

import pytest

from reddit_radar.trend_api import DEFAULT_WINDOW, yoy


def series(values: list[int]) -> list[dict[str, object]]:
    return [{"date": f"w{i}", "value": v} for i, v in enumerate(values)]


def test_compares_the_same_calendar_weeks_one_year_apart() -> None:
    # 55 weeks: the last 3 sit exactly 52 after weeks 0..2.
    values = [10] * 55
    values[-3:] = [20, 20, 20]
    result = yoy(series(values))
    assert result is not None
    assert result["earlier_weeks"] == [10, 10, 10]
    assert result["later_weeks"] == [20, 20, 20]
    assert result["pct_change"] == 100


def test_returns_none_rather_than_shifting_a_window_that_does_not_fit() -> None:
    # Too short to place both windows a year apart. Refuse, do not improvise.
    assert yoy(series([5] * 20)) is None
    assert yoy(series([5] * 60), years_back=2) is None


def test_a_twelve_month_pull_cannot_fit_the_default_window() -> None:
    # The reason DEFAULT_RANGE spans two years. `today 12-m` returns ~53 weeks,
    # which leaves no room for a 3-week window 52 weeks back: a caller who
    # averaged the first three against the last three would be comparing late
    # September to early September and calling the gap a trend.
    assert yoy(series([5] * 53)) is None
    assert yoy(series([5] * (52 + DEFAULT_WINDOW))) is not None


def test_ratio_is_invariant_to_the_normalisation_constant() -> None:
    # The whole reason a term may be queried alone: Trends' peak=100 scaling
    # cancels, so percentages stay comparable across separately-read terms.
    base = [10] * 52 + [20, 20, 20]
    scaled = [v * 5 for v in base]
    assert yoy(series(base))["pct_change"] == yoy(series(scaled))["pct_change"]


def test_zero_baseline_yields_no_percentage_instead_of_a_fabricated_one() -> None:
    values = [0] * 55
    values[-3:] = [7, 7, 7]
    result = yoy(series(values))
    assert result is not None
    assert result["pct_change"] is None
    assert result["later"] == 7.0


def test_two_year_step_reads_a_different_window_than_the_one_year_step() -> None:
    values = list(range(110))
    one = yoy(series(values))
    two = yoy(series(values), years_back=2)
    assert one is not None and two is not None
    assert two["earlier"] < one["earlier"]
    assert one["later"] == two["later"]


@pytest.mark.parametrize("window", [1, DEFAULT_WINDOW, 6])
def test_window_width_selects_that_many_weeks_at_each_end(window: int) -> None:
    result = yoy(series([3] * 80), window=window)
    assert result is not None
    assert len(result["earlier_weeks"]) == window == len(result["later_weeks"])
