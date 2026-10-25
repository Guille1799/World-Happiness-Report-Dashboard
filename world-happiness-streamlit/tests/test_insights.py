"""Tests for insights / correlation helpers."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from insights import compute_insights, safe_pearson_r


def test_safe_pearson_r_perfect_line():
    x = np.array([1.0, 2.0, 3.0, 4.0])
    y = np.array([2.0, 4.0, 6.0, 8.0])
    r = safe_pearson_r(x, y)
    assert r is not None
    assert abs(r - 1.0) < 1e-9


def test_safe_pearson_r_zero_variance_x():
    assert safe_pearson_r([1.0, 1.0, 1.0], [1.0, 2.0, 3.0]) is None


def test_safe_pearson_r_too_few_points():
    assert safe_pearson_r([1.0], [2.0]) is None


def test_safe_pearson_r_overflow_is_none_not_nan():
    """Real inputs, no mock: the covariance overflows to inf and numpy hands back nan."""
    assert safe_pearson_r([1e160, 2e160, 3e160], [1e160, 3e160, 2e160]) is None


def _trend_panel() -> pd.DataFrame:
    """X rises 5.0 -> 6.2, Y falls 7.0 -> 5.0, Z is nearly flat."""
    return pd.DataFrame(
        {
            "Country": ["X", "X", "X", "Y", "Y", "Y", "Z", "Z", "Z"],
            "Year": [2020, 2021, 2022] * 3,
            "Happiness": [5.0, 5.5, 6.2, 7.0, 6.0, 5.0, 6.0, 6.1, 6.2],
        }
    )


def _slice(happiness: list[float], gdp: list[float]) -> pd.DataFrame:
    return pd.DataFrame(
        {"Country": ["A", "B", "C", "D"][: len(gdp)], "Happiness": happiness, "GDP": gdp}
    )


def test_compute_insights_too_few_countries_cross_section():
    df = _trend_panel()
    df_y = df[df["Year"] == 2022].head(2)
    assert compute_insights(df, df_y, 2022, [], 2020, 2022, "GDP", "GDP", lang="en") == []


def test_compute_insights_trend_only_empty_selection():
    df = _trend_panel()
    df_y = df[df["Year"] == 2022]
    out = compute_insights(
        df, df_y, 2022, [], 2020, 2022, "GDP", "GDP", lang="en", include_cross_section=False
    )
    assert out == []


@pytest.mark.parametrize(
    "lang, label, expected",
    [("en", "GDP", "n/a"), ("es", "PIB", "no definida")],
)
def test_compute_insights_pearson_undefined_when_one_side_is_constant(lang, label, expected):
    df_y = _slice([5.0, 5.0, 5.0], [1.0, 2.0, 3.0])
    out = compute_insights(_trend_panel(), df_y, 2022, ["X"], 2020, 2022, "GDP", label, lang=lang)
    assert expected in out[0]
    assert "r ≈" not in out[0]


def test_compute_insights_full_slice_has_the_five_lines_with_their_numbers():
    """Pearson, top country, best and worst pick, spread: five lines, each with the right figure and name."""
    df_y = _slice([4.0, 8.0, 6.0, 5.0], [1.0, 4.0, 2.0, 3.0])
    out = compute_insights(
        _trend_panel(), df_y, 2022, ["X", "Y", "Z"], 2020, 2022, "GDP", "GDP", lang="en"
    )
    assert len(out) == 5
    assert "r ≈ 0.83" in out[0]
    assert "**B** (8.00)" in out[1]
    assert "improvement" in out[2] and "**X**" in out[2] and "+1.20" in out[2]
    assert "decline" in out[3] and "**Y**" in out[3] and "-2.00" in out[3]
    assert "4.00" in out[4]


def test_compute_insights_spanish_has_the_same_figures():
    df_y = _slice([4.0, 8.0, 6.0, 5.0], [1.0, 4.0, 2.0, 3.0])
    out = compute_insights(
        _trend_panel(), df_y, 2022, ["X", "Y", "Z"], 2020, 2022, "GDP", "PIB", lang="es"
    )
    assert len(out) == 5
    assert "r ≈ 0.83" in out[0] and "**PIB**" in out[0]
    assert "**B** (8.00)" in out[1]
    assert "mejora" in out[2] and "**X**" in out[2]
    assert "caída" in out[3] and "**Y**" in out[3]
    assert "4.00" in out[4]


def test_compute_insights_trend_only_has_no_cross_section_lines():
    df = _trend_panel()
    out = compute_insights(
        df, df[df["Year"] == 2022], 2022, ["X", "Y"], 2020, 2022, "GDP", "GDP",
        lang="en", include_cross_section=False,
    )
    assert len(out) == 2
    assert "**X**" in out[0] and "**Y**" in out[1]


def test_compute_insights_skips_a_pick_with_one_year_in_the_window():
    df = pd.DataFrame(
        {
            "Country": ["OnlyOne", "X", "X", "X"],
            "Year": [2022, 2020, 2021, 2022],
            "Happiness": [9.0, 5.0, 5.5, 6.0],
        }
    )
    df_y = _slice([5.0, 7.0, 6.0], [1.0, 3.0, 2.0])
    out = " ".join(
        compute_insights(df, df_y, 2022, ["OnlyOne", "X"], 2020, 2022, "GDP", "GDP", lang="en")
    )
    assert "**X**" in out and "OnlyOne" not in out


def test_compute_insights_one_pick_is_both_best_and_worst_so_no_second_line():
    df = pd.DataFrame(
        {"Country": ["Same"] * 3, "Year": [2020, 2021, 2022], "Happiness": [6.0, 6.1, 6.2]}
    )
    out = compute_insights(
        df, _slice([5.0, 7.0, 6.0], [1.0, 3.0, 2.0]), 2022, ["Same"], 2020, 2022, "GDP", "GDP",
        lang="en",
    )
    assert sum("**Same**" in line for line in out) == 1
