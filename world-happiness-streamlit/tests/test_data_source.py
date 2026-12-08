"""Which dataset the app loads, and in what order.

The official workbook may need a download, so it is only fetched when neither an
explicit path nor a legacy workbook is on disk.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from app import pick_data_source

EXPLICIT = Path("chosen.xlsx")
LEGACY = Path("legacy.xlsx")
FIGURE21 = Path("fig21.xlsx")
DEMO = Path("demo.csv")


class Fetch:
    """Stands in for the download; records whether it was attempted."""

    def __init__(self, result: Path | None) -> None:
        self.result = result
        self.calls = 0

    def __call__(self) -> Path | None:
        self.calls += 1
        return self.result


@pytest.mark.parametrize("kind", ["legacy", "figure21"])
def test_explicit_path_wins_and_nothing_is_downloaded(kind):
    fetch = Fetch(FIGURE21)
    got = pick_data_source(
        explicit=(EXPLICIT, kind), legacy_path=LEGACY, fetch_figure21=fetch, demo_path=DEMO
    )
    assert got == (kind, EXPLICIT)
    assert fetch.calls == 0


def test_legacy_workbook_beats_the_download():
    fetch = Fetch(FIGURE21)
    got = pick_data_source(explicit=None, legacy_path=LEGACY, fetch_figure21=fetch, demo_path=DEMO)
    assert got == ("legacy", LEGACY)
    assert fetch.calls == 0


def test_official_workbook_when_nothing_local():
    fetch = Fetch(FIGURE21)
    got = pick_data_source(explicit=None, legacy_path=None, fetch_figure21=fetch, demo_path=DEMO)
    assert got == ("figure21", FIGURE21)
    assert fetch.calls == 1


def test_demo_when_the_download_fails():
    got = pick_data_source(explicit=None, legacy_path=None, fetch_figure21=Fetch(None), demo_path=DEMO)
    assert got == ("demo", DEMO)


def test_no_data_at_all():
    got = pick_data_source(explicit=None, legacy_path=None, fetch_figure21=Fetch(None), demo_path=None)
    assert got is None


def test_force_demo_skips_everything_else():
    fetch = Fetch(FIGURE21)
    got = pick_data_source(
        explicit=(EXPLICIT, "figure21"), legacy_path=LEGACY, fetch_figure21=fetch, demo_path=DEMO, force_demo=True
    )
    assert got == ("demo", DEMO)
    assert fetch.calls == 0


def test_force_demo_without_the_demo_file_is_no_data():
    got = pick_data_source(
        explicit=(EXPLICIT, "figure21"), legacy_path=LEGACY, fetch_figure21=Fetch(FIGURE21), demo_path=None,
        force_demo=True,
    )
    assert got is None
