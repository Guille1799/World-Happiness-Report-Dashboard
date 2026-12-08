"""The whole app runs end to end on the bundled demo data, offline.

Everything else under tests/ calls single functions; this is the only check
that the page itself renders without an exception.
"""

from __future__ import annotations

from pathlib import Path

from streamlit.testing.v1 import AppTest

APP = Path(__file__).resolve().parent.parent / "app.py"


def test_app_runs_on_demo_data(monkeypatch):
    monkeypatch.setenv("WHR_FORCE_DEMO", "1")
    monkeypatch.setenv("WHR_NO_AUTO_DOWNLOAD", "1")
    for k in ("WHR_DATA_PATH", "WHR_HIDE_DEMO_BANNER", "HIDE_DEMO_BANNER"):
        monkeypatch.delenv(k, raising=False)

    at = AppTest.from_file(str(APP), default_timeout=60).run()

    assert not at.exception
    assert at.title[0].value == "World Happiness Intelligence"
    assert at.caption[0].value == "Synthetic demonstration dataset"
    assert any("Demo mode: the numbers on this page are made up." in m.value for m in at.markdown)
