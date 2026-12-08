"""The panel called a rise a decline.

`compute_insights` picks the country with the smallest change in the window and
announced it as the "Largest decline". It never checked the sign. When every
selected country improved, the one that improved least was labelled a decline —
with a positive delta printed right beside the word.
"""

from __future__ import annotations

import pandas as pd
import pytest

from insights import compute_insights


def _panel(deltas: dict[str, tuple[float, float]]) -> pd.DataFrame:
    """One row per country per year: (value in 2020, value in 2024)."""
    rows = []
    for country, (start, end) in deltas.items():
        rows.append({"Country": country, "Year": 2020, "Happiness": start, "GDP": 10.0})
        rows.append({"Country": country, "Year": 2024, "Happiness": end, "GDP": 10.5})
    return pd.DataFrame(rows)


def _lines(deltas: dict[str, tuple[float, float]], lang: str = "en") -> str:
    df = _panel(deltas)
    df_y = df[df["Year"] == 2024]
    return " ".join(
        compute_insights(
            df, df_y, 2024, list(deltas), 2020, 2024, "GDP", "Log GDP", lang,
            include_cross_section=False,
        )
    )


@pytest.mark.parametrize(
    "lang, decline_word, gain_phrase",
    [("en", "decline", "smallest **gain**"), ("es", "caída", "menor **subida**")],
)
def test_everyone_rose_so_nobody_declined(lang, decline_word, gain_phrase):
    """+0.60 and +0.10 are both gains. Neither is a decline, and the printed delta is positive."""
    out = _lines({"Finland": (7.0, 7.6), "Spain": (6.0, 6.1)}, lang)
    assert decline_word not in out.lower(), (
        f"the smallest gain was announced as a decline: {out!r}"
    )
    assert gain_phrase in out.lower()
    assert "≈ +0.10" in out


def test_a_real_fall_is_still_called_a_decline():
    """The counterweight: dodging the word must not mean never using it. The delta printed is negative."""
    out = _lines({"Finland": (7.0, 7.6), "Spain": (6.0, 5.4)})
    assert "decline" in out.lower()
    assert "smallest" not in out.lower()
    assert "≈ -0.60" in out
