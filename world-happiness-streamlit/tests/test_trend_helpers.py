"""Unit tests for trend_helpers (no Streamlit).

Each ranking is pinned with data where the answer is one specific list, never a tie and never
"something non-empty": a ranking that came back reversed, or that counted a series it should skip,
has to turn a test red.
"""

from __future__ import annotations

import pandas as pd
import pytest

from trend_helpers import (
    apply_preset,
    sparse_country_warning,
    trend_biggest_gains,
    trend_biggest_losses,
    trend_by_slope,
    trend_end_to_end_delta,
    trend_largest_range,
    trend_most_volatile,
    trend_summary_table,
    trend_vs_global_delta_spread,
)


def _panel(**series: list[float]) -> pd.DataFrame:
    """One row per country per year from 2020: `_panel(A=[5, 6], B=[7])`."""
    rows = [
        {"Country": c, "Year": 2020 + i, "Happiness": v}
        for c, values in series.items()
        for i, v in enumerate(values)
    ]
    return pd.DataFrame(rows)


@pytest.fixture
def tiny_df() -> pd.DataFrame:
    """A climbs 5 -> 6, B falls 7 -> 6; the global mean is 6.0 at both ends."""
    return _panel(A=[5.0, 5.5, 6.0], B=[7.0, 6.5, 6.0])


# --- presets ---------------------------------------------------------------------------------------

@pytest.mark.parametrize(
    "preset, countries, expected",
    [
        # members come back in the preset's own order, only those present in the data
        ("Nordic", ["Norway", "Finland", "Spain"], ["Finland", "Norway"]),
        ("Nordic", ["A", "B"], []),
        ("NonexistentPreset", ["Finland"], []),
    ],
)
def test_apply_preset(preset, countries, expected):
    assert apply_preset(preset, countries) == expected


# --- rankings --------------------------------------------------------------------------------------

def test_trend_end_to_end_delta_skips_short_series():
    assert trend_end_to_end_delta(_panel(A=[5.0])) == []


def test_trend_biggest_gains(tiny_df):
    assert trend_biggest_gains(tiny_df, 1) == ["A"]


def test_trend_biggest_losses(tiny_df):
    assert trend_biggest_losses(tiny_df, 1) == ["B"]


@pytest.mark.parametrize("positive, expected", [(True, ["A", "B"]), (False, ["B", "A"])])
def test_trend_by_slope_orders_by_the_sign_asked_for(tiny_df, positive, expected):
    assert trend_by_slope(tiny_df, 2, positive=positive) == expected


def test_trend_by_slope_skips_series_under_three_points():
    """A two-point line always has a slope, but not one worth ranking."""
    assert trend_by_slope(_panel(A=[5.0, 5.1]), 3, positive=True) == []


@pytest.mark.parametrize("beat, expected", [(True, ["A", "B"]), (False, ["B", "A"])])
def test_trend_vs_global_orders_by_the_gap_to_the_global_delta(tiny_df, beat, expected):
    """The global delta is 0, so A (+1) beats it and B (-1) trails it."""
    assert trend_vs_global_delta_spread(tiny_df, 2, beat=beat) == expected


def test_trend_vs_global_needs_two_years_of_global_mean():
    df = pd.DataFrame({"Country": ["A", "B"], "Year": [2020, 2020], "Happiness": [5.0, 6.0]})
    assert trend_vs_global_delta_spread(df, 2, beat=True) == []


def test_trend_vs_global_skips_single_observation_countries():
    out = trend_vs_global_delta_spread(_panel(Lonely=[5.0], B=[6.0, 6.1]), 3, beat=True)
    assert out == ["B"]


def test_trend_most_volatile_ranks_by_spread_and_skips_two_point_series():
    # A swings 1 -> 9 but has two points, so it must not be ranked at all
    df = _panel(A=[1.0, 9.0], Calm=[5.0, 5.1, 5.2], Wild=[5.0, 7.0, 5.0])
    assert trend_most_volatile(df, 3) == ["Wild", "Calm"]


def test_trend_largest_range_ranks_by_range_and_skips_single_observations():
    # Single has range 0 and would come last if it were not skipped
    df = _panel(Single=[5.0], Small=[5.0, 5.2], Big=[2.0, 5.0, 3.0])
    assert trend_largest_range(df, 3) == ["Big", "Small"]


# --- summary table and warnings --------------------------------------------------------------------

def test_trend_summary_row_has_coverage_and_the_delta(tiny_df):
    (row,) = trend_summary_table(tiny_df, ["A"], 2020, 2022).to_dict("records")
    assert row["Years obs."] == 3
    assert row["Coverage %"] == 100.0
    assert row["Missing yrs*"] == 0
    assert row["Δ (last−first)"] == 1.0


def test_trend_summary_counts_missing_years():
    t = trend_summary_table(_panel(A=[5.0, 5.5]), ["A"], 2020, 2023)
    assert t["Missing yrs*"].iloc[0] == 2
    assert t["Coverage %"].iloc[0] == 50.0


@pytest.mark.parametrize("sel", [[], ["Nobody"]])
def test_trend_summary_has_no_row_without_data(tiny_df, sel):
    assert len(trend_summary_table(tiny_df, sel, 2020, 2022)) == 0


def test_trend_summary_single_observation_has_zero_sigma():
    t = trend_summary_table(_panel(A=[5.0]), ["A"], 2020, 2020)
    assert len(t) == 1
    assert float(t["σ"].iloc[0]) == 0.0


def test_sparse_country_warning(tiny_df):
    bad = sparse_country_warning(["A", "Missing"], tiny_df, 2020, 2022, min_years=3)
    assert bad == ["Missing"]
