"""
World Happiness Intelligence — Streamlit (Python).
Deploy: push to GitHub → https://streamlit.io/cloud (free) → public URL.
"""

from __future__ import annotations

import os
import urllib.request
from collections.abc import Callable
from pathlib import Path
from typing import Literal

import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from i18n import tr
from insights import compute_insights, safe_pearson_r
from trend_helpers import (
    MAX_TREND_COUNTRIES,
    apply_preset,
    sparse_country_warning,
    trend_biggest_gains,
    trend_biggest_losses,
    trend_by_slope,
    trend_largest_range,
    trend_most_volatile,
    trend_summary_table,
    trend_vs_global_delta_spread,
)

try:
    import country_converter as coco
except ImportError:
    coco = None


def _qp_get_int(qp: object, key: str, lo: int, hi: int, default: int) -> int:
    try:
        v = qp.get(key)  # type: ignore[union-attr]
    except Exception:
        return default
    if v is None:
        return default
    if isinstance(v, list):
        v = v[0]
    try:
        n = int(str(v))
        if lo <= n <= hi:
            return n
    except ValueError:
        pass
    return default


WH_SOURCE = "World Happiness Report & Gallup World Poll"
WH_SOURCE_FIGURE21 = (
    "World Happiness Report — Figure 2.1 (three-year rolling averages) · "
    "Population: World Bank national totals (datasets registry)"
)
WH_SOURCE_DEMO = "Synthetic demo dataset (local CSV only)"

WHR_FIGURE21_URL = "https://files.worldhappiness.report/WHR26_Data_Figure_2.1.xlsx"
WHR_FIGURE21_FILENAME = "WHR26_Data_Figure_2.1.xlsx"
POP_WORLD_BANK_CSV = "https://raw.githubusercontent.com/datasets/population/master/data/population.csv"

X_LABELS = {
    "GDP": "Log GDP per capita",
    "SocialSupport": "Social support",
    "HealthyLifeExpectancy": "Healthy life expectancy at birth",
    "Freedom": "Freedom to make life choices",
    "Corruption": "Perceptions of corruption",
    "Generosity": "Generosity",
}

# WHR Figure 2.1 workbook: columns are *explained-by* contributions to the national score, not raw indicators.
FIGURE21_X_LABELS = {
    "GDP": "Explained by: log GDP per capita",
    "SocialSupport": "Explained by: social support",
    "HealthyLifeExpectancy": "Explained by: healthy life expectancy",
    "Freedom": "Explained by: freedom to make life choices",
    "Corruption": "Explained by: perceptions of corruption",
    "Generosity": "Explained by: generosity",
}

# Scatter vs map row: same height so the choropleth matches the scatter; plotly_events needs matching override_height.
_CROSS_ROW_PLOT_HEIGHT = 520
# The map has its own row now, so it gets its own height: a world map at full
# width wants to be wide and shallow, not square.
_MAP_HEIGHT = 460


def trend_y_range(lo: float, hi: float) -> list[float]:
    """Y-axis range for the trend chart: the data, plus a little air.

    The axis used to span the whole dataset (1 to 8), so five Nordic countries
    between 7.2 and 7.9 were drawn as five lines on top of each other. Nothing
    to compare.

    The floor of 0.15 matters for the flat case: when every picked country sits
    at the same value the span is 0, and a proportional pad would still be 0 --
    plotly would get a zero-height axis.
    """
    lo, hi = float(min(lo, hi)), float(max(lo, hi))
    pad = max(0.15, (hi - lo) * 0.12)
    return [max(0.0, lo - pad), min(10.0, hi + pad)]


def _inject_app_styles() -> None:
    st.markdown(
        """
<style>
    /* Cap the reading column. The page is set to layout="wide", so on a large
       monitor it ran edge to edge: the four headline metrics ended up almost a
       screen apart and stopped reading as one row. */
    .block-container {
        max-width: 1480px;
        padding-top: 1.8rem;
        padding-bottom: 3rem;
    }
    /* Group the headline numbers into cards so the eye takes them as a set. */
    div[data-testid="stMetric"] {
        background: #f8fafc;
        border: 1px solid #e6eaf0;
        border-radius: 10px;
        padding: 0.8rem 1rem;
    }
    div[data-testid="stMetric"] label p { color: #64748b; font-size: 0.82rem; }
    /* Sections need air between them, or every block looks equally important. */
    h2, h3 { margin-top: 1.4rem; }
    .whr-main-title { font-weight: 700; letter-spacing: -0.03em; color: #0f172a; margin-bottom: 0.15rem; }
    .whr-sub { color: #64748b; font-size: 0.95rem; margin-top: 0; }
    div[data-testid="stSidebarHeader"] { padding-bottom: 0.5rem; }
    /* Sidebar expanders (e.g. Quick reference): keep them readable */
    section[data-testid="stSidebar"] details[data-testid="stExpander"] summary {
        font-size: 1.05rem;
        padding: 0.15rem 0;
    }
    section[data-testid="stSidebar"] details[data-testid="stExpander"] {
        border: 1px solid #e2e8f0;
        border-radius: 0.35rem;
        background: #f8fafc;
    }
</style>
        """,
        unsafe_allow_html=True,
    )


def _truthy_env_or_secret(val: object) -> bool:
    if val is True:
        return True
    if val is False or val is None:
        return False
    s = str(val).strip().lower()
    return s in ("1", "true", "yes", "on")


def _has_secrets_file() -> bool:
    """True only when a secrets file actually exists.

    Touching ``st.secrets`` with no secrets file does not just raise: Streamlit
    paints a red error box in the app first, so wrapping the access in
    ``try/except`` hides the exception and not the box. Running the app locally
    showed three of those stacked above the page.
    """
    try:
        return bool(st.secrets.load_if_toml_exists())
    except Exception:
        return False


def _hide_demo_banner() -> bool:
    """Hide the yellow demo strip (env vars or Streamlit Cloud Secrets)."""
    keys = ("WHR_HIDE_DEMO_BANNER", "HIDE_DEMO_BANNER")
    for k in keys:
        v = os.environ.get(k)
        if v is not None and _truthy_env_or_secret(v):
            return True
    if not _has_secrets_file():
        return False
    try:
        sec = st.secrets
        for k in keys:
            try:
                v = sec[k]
            except Exception:
                continue
            if _truthy_env_or_secret(v):
                return True
    except Exception:
        pass
    return False


def _render_demo_mode_banner() -> None:
    """Banner at the top of the main column.

    It stays inside the content column on purpose. The previous version was
    full-bleed (``width: 100vw`` pulled left by ``margin-left: -50vw``), so on a
    desktop screen the open sidebar covered its left edge -- and the two words
    that matter, "Demo mode", were the ones hidden. The banner read as a note
    about downloading a spreadsheet.
    """
    st.markdown(
        """
<style>
    .whr-demo-fw {
        width: 100%;
        box-sizing: border-box;
        background: #fff3cd;
        border: 1px solid #e6ca72;
        border-radius: 6px;
        padding: 0.7rem 1rem;
        font-size: 0.9rem;
        text-align: center;
        color: #1f2937;
        margin-bottom: 0.85rem;
    }
    .whr-demo-fw code { font-size: 0.85em; }
    .whr-demo-how { display: block; margin-top: 0.35rem; font-size: 0.82rem; color: #4b5563; }
</style>
<div class="whr-demo-fw">
<strong>Demo mode: the numbers on this page are made up.</strong>
They are a synthetic sample of 39 countries, built to show how the tool works.
Do not read them as findings about wellbeing.
<br>
<strong>Modo demostraci&oacute;n: los n&uacute;meros de esta p&aacute;gina son inventados.</strong>
Son una muestra sint&eacute;tica de 39 pa&iacute;ses, hecha para ense&ntilde;ar la herramienta.
No sirven para sacar conclusiones sobre el bienestar.
<span class="whr-demo-how">To load the real data: let the app download the official WHR workbook,
or place your own Excel under <code>data/</code>.</span>
</div>
        """,
        unsafe_allow_html=True,
    )


def _inline_tip(lang: str, key: str) -> None:
    """Popover for help text (compact trigger)."""
    body = tr(lang, key)
    with st.popover("ℹ️", use_container_width=False):
        st.markdown(body)


# Title + ℹ️ in one flat row (no nested st.columns — avoids StreamlitAPIException in sidebar etc.).
# Full-width: [title, tip, empty] so ℹ️ stays near the title, not the viewport edge.
_TIP_HEAD_WEIGHTS_MAIN = (0.44, 0.06, 0.50)


def _markdown_heading_with_tip(
    lang: str,
    title_md: str,
    tip_key: str,
    *,
    full_width_row: bool = True,
) -> None:
    """Section title with ℹ️ grouped to the left of the row (or within a column)."""
    if full_width_row:
        wt, wi, we = _TIP_HEAD_WEIGHTS_MAIN
        c_title, c_tip, _c_spacer = st.columns([wt, wi, we])
    else:
        # Inside st.columns(2): only title + tip (no spacer) so the next widget stays in this column.
        c_title, c_tip = st.columns([0.88, 0.12])
    with c_title:
        st.markdown(title_md)
    with c_tip:
        _inline_tip(lang, tip_key)


def _title_with_tip(lang: str, title_md: str, tip_key: str) -> None:
    """Section title (markdown) with info icon next to it."""
    _markdown_heading_with_tip(lang, title_md, tip_key, full_width_row=True)


def _sync_trend_selection(countries: list[str]) -> None:
    """Reset or prune country selection when the underlying country list changes."""
    avail = set(countries)
    sig = hash(tuple(sorted(countries)))
    if st.session_state.get("_trend_country_sig") != sig:
        st.session_state["_trend_country_sig"] = sig
        from_url: list[str] = []
        try:
            cp = st.query_params.get("c")  # type: ignore[union-attr]
            if cp is not None:
                if isinstance(cp, list):
                    cp = cp[0]
                from_url = [
                    x.strip()
                    for x in str(cp).split("|")
                    if x.strip() and x.strip() in avail
                ][:MAX_TREND_COUNTRIES]
        except Exception:
            pass
        if from_url:
            st.session_state.trend_countries = from_url
        else:
            seed = [c for c in ("Spain", "Germany", "France", "Finland") if c in avail][:4]
            if not seed:
                seed = sorted(avail)[: min(4, len(avail))]
            st.session_state.trend_countries = seed
    else:
        cur = [c for c in st.session_state.get("trend_countries", []) if c in avail]
        st.session_state.trend_countries = cur[:MAX_TREND_COUNTRIES]


def plotly_config_trend() -> dict:
    """Allow export in trend chart; keep main charts clean."""
    return {"displayModeBar": True, "displaylogo": False, "modeBarButtonsToRemove": ["lasso2d", "select2d"]}


def _detect_xlsx_kind(path: Path) -> Literal["legacy", "figure21"]:
    xl = pd.ExcelFile(path)
    if "input-data2008-2023_Happiness_I" in xl.sheet_names:
        return "legacy"
    return "figure21"


def _resolve_explicit_path() -> tuple[Path, Literal["legacy", "figure21"]] | None:
    candidates: list[str] = []
    if _has_secrets_file():
        try:
            p = st.secrets.get("data_path")
            if p:
                candidates.append(str(p))
        except Exception:
            pass
    env = os.environ.get("WHR_DATA_PATH")
    if env:
        candidates.append(env)
    for c in candidates:
        q = Path(c)
        if q.is_file():
            return q, _detect_xlsx_kind(q)
    return None


def _local_legacy_path() -> Path | None:
    here = Path(__file__).resolve().parent
    for name in (
        "data/_WHR-Happiness - Dataset - v5.xlsx",
        "_WHR-Happiness - Dataset - v5.xlsx",
    ):
        cand = here / name
        if cand.is_file():
            return cand
    return None


def _figure21_local_path() -> Path:
    return Path(__file__).resolve().parent / "data" / WHR_FIGURE21_FILENAME


def _ensure_figure21_xlsx() -> Path | None:
    """Use local copy in data/, or download from files.worldhappiness.report once."""
    p = _figure21_local_path()
    if p.is_file():
        return p
    if os.environ.get("WHR_NO_AUTO_DOWNLOAD"):
        return None
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        urllib.request.urlretrieve(WHR_FIGURE21_URL, p)
        return p
    except Exception:
        return None


def _demo_csv_path() -> Path | None:
    here = Path(__file__).resolve().parent
    p = here / "data" / "demo_whr.csv"
    return p if p.is_file() else None


@st.cache_data(show_spinner="Loading data…")
def load_whr_data(path: str) -> pd.DataFrame:
    sheet_h = "input-data2008-2023_Happiness_I"
    sheet_p = "datapop#v8@fasttrackyearcountri"

    h = pd.read_excel(path, sheet_name=sheet_h)
    h = h.rename(
        columns={
            "Country name": "Country",
            "year": "Year",
            "Life Ladder": "Happiness",
            "Log GDP per capita": "GDP",
            "Social support": "SocialSupport",
            "Healthy life expectancy at birth": "HealthyLifeExpectancy",
            "Freedom to make life choices": "Freedom",
            "Perceptions of corruption": "Corruption",
            "Generosity": "Generosity",
        }
    )
    cols = [
        "Country",
        "Year",
        "Happiness",
        "GDP",
        "SocialSupport",
        "HealthyLifeExpectancy",
        "Freedom",
        "Corruption",
        "Generosity",
    ]
    h = h[cols].dropna()

    p = pd.read_excel(path, sheet_name=sheet_p)
    p = p.rename(columns={"name": "Country", "time": "Year", "Population": "Population"})
    p = p[["Country", "Year", "Population"]].dropna()

    df = h.merge(p, on=["Country", "Year"], how="inner")

    if coco is not None:
        cc = coco.CountryConverter()
        df["iso_a3"] = cc.convert(df["Country"].tolist(), to="ISO3")
    else:
        df["iso_a3"] = np.nan

    df = df.dropna(subset=["iso_a3"])
    s = df["iso_a3"].astype(str)
    df = df[s.str.len().eq(3) & ~s.str.lower().eq("not found")]
    return df


def _attach_population_by_year(h: pd.DataFrame, pop: pd.DataFrame) -> pd.DataFrame:
    """Merge-asof population (latest year ≤ WHR year) per ISO3."""

    def attach(g: pd.DataFrame) -> pd.DataFrame:
        iso = g.name
        # Drop iso_a3 from the right-hand side before merging. Both frames carry
        # it, so pandas would rename the pair to iso_a3_x / iso_a3_y and the
        # column the choropleth reads would simply cease to exist. The failure
        # only shows up when the population table actually loads, i.e. when the
        # network works -- so the map broke on a good day and not on a bad one.
        sub = pop[pop["iso_a3"] == iso].drop(columns=["iso_a3"]).sort_values("Year")
        g2 = g.sort_values("Year")
        if sub.empty:
            out = g2.copy()
            out["Population"] = np.nan
            return out
        return pd.merge_asof(g2, sub, on="Year", direction="backward")

    return h.groupby("iso_a3", group_keys=False).apply(attach)


def _empty_population_df() -> pd.DataFrame:
    return pd.DataFrame(columns=["iso_a3", "Year", "Population"])


def _normalize_population_df(pop: pd.DataFrame) -> pd.DataFrame:
    p = pop.copy()
    if "Country Code" in p.columns:
        p = p.rename(columns={"Country Code": "iso_a3"})
    if "Value" in p.columns and "Population" not in p.columns:
        p = p.rename(columns={"Value": "Population"})
    need = ["iso_a3", "Year", "Population"]
    missing = [c for c in need if c not in p.columns]
    if missing:
        raise ValueError(f"Population table missing columns {missing}; found {list(p.columns)}")
    out = p[need].dropna()
    out["Year"] = out["Year"].astype(int)
    return out


@st.cache_data(show_spinner="Loading population series…", ttl=86400)
def _load_worldbank_population_from_url() -> pd.DataFrame:
    pop = pd.read_csv(POP_WORLD_BANK_CSV)
    return _normalize_population_df(pop)


def _load_population_table() -> tuple[pd.DataFrame, Literal["local", "url", "empty"]]:
    """World Bank-style population (ISO3 × year). Local file or URL; empty if offline."""
    here = Path(__file__).resolve().parent
    candidates: list[Path] = []
    for key in ("WHR_POPULATION_CSV", "POPULATION_CSV_PATH"):
        env_p = os.environ.get(key)
        if env_p:
            candidates.append(Path(env_p).expanduser())
    candidates.extend(
        [
            here / "data" / "worldbank_population.csv",
            here / "data" / "population.csv",
        ]
    )
    for path in candidates:
        if path.is_file():
            try:
                pop = pd.read_csv(path)
                st.session_state.pop("_wb_pop_network_disabled", None)
                return _normalize_population_df(pop), "local"
            except Exception:
                continue
    if st.session_state.get("_wb_pop_network_disabled"):
        return _empty_population_df(), "empty"
    try:
        out = _load_worldbank_population_from_url()
        st.session_state.pop("_wb_pop_network_disabled", None)
        return out, "url"
    except Exception:
        st.session_state["_wb_pop_network_disabled"] = True
        return _empty_population_df(), "empty"


@st.cache_data(show_spinner="Loading WHR Fig. 2.1…")
def _parse_whr_figure21_excel(path: str) -> pd.DataFrame:
    raw = pd.read_excel(path, sheet_name=0)
    rename_map = {
        "Country name": "Country",
        "Life evaluation (3-year average)": "Happiness",
        "Explained by: Log GDP per capita": "GDP",
        "Explained by: Social support": "SocialSupport",
        "Explained by: Healthy life expectancy": "HealthyLifeExpectancy",
        "Explained by: Freedom to make life choices": "Freedom",
        "Explained by: Perceptions of corruption": "Corruption",
        "Explained by: Generosity": "Generosity",
    }
    if "Lower whisker" in raw.columns and "Upper whisker" in raw.columns:
        rename_map["Lower whisker"] = "Happiness_ci_low"
        rename_map["Upper whisker"] = "Happiness_ci_high"
    h = raw.rename(columns=rename_map)
    cols = [
        "Country",
        "Year",
        "Happiness",
        "GDP",
        "SocialSupport",
        "HealthyLifeExpectancy",
        "Freedom",
        "Corruption",
        "Generosity",
    ]
    if "Happiness_ci_low" in h.columns:
        cols += ["Happiness_ci_low", "Happiness_ci_high"]
    h = h[cols].dropna(subset=["Country", "Year", "Happiness"])
    h["Year"] = h["Year"].astype(int)

    if coco is None:
        raise RuntimeError("country_converter is required for official WHR data.")

    cc = coco.CountryConverter()
    h["iso_a3"] = cc.convert(h["Country"].tolist(), to="ISO3")
    s = h["iso_a3"].astype(str)
    h = h[s.str.len().eq(3) & ~s.str.lower().eq("not found")].copy()
    return h


def load_whr_figure21(path: str) -> pd.DataFrame:
    h = _parse_whr_figure21_excel(path)
    pop, src = _load_population_table()
    if src != "empty":
        st.session_state.pop("_pop_warned_shown", None)
    elif not st.session_state.get("_pop_warned_shown"):
        st.session_state["_show_pop_note"] = True
    h = _attach_population_by_year(h, pop)
    med = float(h["Population"].median()) if h["Population"].notna().any() else 1.0
    h["Population"] = h["Population"].fillna(med)
    return h


@st.cache_data(show_spinner="Loading demo data…")
def load_demo_data(path: str) -> pd.DataFrame:
    """Bundled CSV when the official WHR Excel is not available."""
    df = pd.read_csv(path)
    need = [
        "Country",
        "Year",
        "Happiness",
        "GDP",
        "SocialSupport",
        "HealthyLifeExpectancy",
        "Freedom",
        "Corruption",
        "Generosity",
        "Population",
        "iso_a3",
    ]
    missing = [c for c in need if c not in df.columns]
    if missing:
        raise ValueError(f"demo_whr.csv missing columns: {missing}")
    df = df[need].dropna()
    df["Year"] = df["Year"].astype(int)
    s = df["iso_a3"].astype(str)
    df = df[s.str.len().eq(3) & ~s.str.lower().eq("not found")]
    return df


def plotly_config():
    return {"displayModeBar": False, "displaylogo": False}


def _safe_polyfit_deg1(x: np.ndarray, y: np.ndarray) -> np.ndarray | None:
    """Linear least squares (degree 1). Returns ``[slope, intercept]`` (polyfit order) or ``None``."""
    xv = np.asarray(x, dtype=np.float64).ravel()
    yv = np.asarray(y, dtype=np.float64).ravel()
    mask = np.isfinite(xv) & np.isfinite(yv)
    xv = xv[mask]
    yv = yv[mask]
    if len(xv) < 2:
        return None
    xm = xv - float(np.mean(xv))
    denom = float(np.dot(xm, xm))
    if not np.isfinite(denom) or denom < 1e-20:
        return None
    try:
        return np.polyfit(xv, yv, 1)
    except np.linalg.LinAlgError:
        pass
    slope = float(np.dot(xm, yv - float(np.mean(yv))) / denom)
    intercept = float(np.mean(yv) - slope * np.mean(xv))
    return np.array([slope, intercept])


DataProfile = Literal["legacy", "figure21", "demo"]

_PROFILE_LABELS: dict[DataProfile, tuple[dict, str]] = {
    "legacy": (X_LABELS, WH_SOURCE),
    "figure21": (FIGURE21_X_LABELS, WH_SOURCE_FIGURE21),
    "demo": (X_LABELS, WH_SOURCE_DEMO),
}


def pick_data_source(
    *,
    explicit: tuple[Path, Literal["legacy", "figure21"]] | None,
    legacy_path: Path | None,
    fetch_figure21: Callable[[], Path | None],
    demo_path: Path | None,
    force_demo: bool = False,
) -> tuple[DataProfile, Path] | None:
    """Which dataset to load, in order of preference; None when there is none.

    ``fetch_figure21`` is a callable because getting the official workbook may
    mean a download, which should only happen when nothing better is on disk.
    ``force_demo`` exists so the app can be run end to end without the network
    and without the bundled official workbook taking precedence.
    """
    if force_demo:
        return ("demo", demo_path) if demo_path is not None else None
    if explicit is not None:
        path, kind = explicit
        return kind, path
    if legacy_path is not None:
        return "legacy", legacy_path
    if (fig := fetch_figure21()) is not None:
        return "figure21", fig
    if demo_path is not None:
        return "demo", demo_path
    return None


def main():
    st.set_page_config(
        page_title="World Happiness Intelligence",
        page_icon="📊",
        layout="wide",
        initial_sidebar_state="expanded",
    )
    st.session_state.setdefault("lang", "en")

    source = pick_data_source(
        explicit=_resolve_explicit_path(),
        legacy_path=_local_legacy_path(),
        fetch_figure21=_ensure_figure21_xlsx,
        demo_path=_demo_csv_path(),
        force_demo=_truthy_env_or_secret(os.environ.get("WHR_FORCE_DEMO")),
    )
    if source is None:
        st.error(
            "No dataset available. Options: (1) Internet access so the app can fetch `WHR26_Data_Figure_2.1.xlsx` into "
            "`data/`, (2) download it manually from the "
            "[World Happiness Report data page](https://worldhappiness.report/data-sharing/), "
            "(3) add a legacy workbook (`_WHR-Happiness - Dataset - v5.xlsx`), or "
            "(4) run `python scripts/generate_demo_whr.py` to build `data/demo_whr.csv`."
        )
        st.stop()

    data_profile, data_path = source
    loader = {"legacy": load_whr_data, "figure21": load_whr_figure21, "demo": load_demo_data}[data_profile]
    df = loader(str(data_path))
    x_labels, wh_source = _PROFILE_LABELS[data_profile]

    if data_profile == "demo" and not _hide_demo_banner():
        _render_demo_mode_banner()

    if st.session_state.pop("_show_pop_note", False):
        st.warning(
            "Could not load World Bank population data (offline, DNS error, or blocked URL). "
            "Scatter marker sizes use a neutral placeholder. To fix: download "
            "[population.csv](https://raw.githubusercontent.com/datasets/population/master/data/population.csv) "
            "and save it as `data/worldbank_population.csv`, or set env `WHR_POPULATION_CSV` to the file path, "
            "then refresh."
        )
        st.session_state["_pop_warned_shown"] = True

    year_min = int(df["Year"].min())
    year_max = int(df["Year"].max())
    happy_min = float(df["Happiness"].min())
    happy_max = float(df["Happiness"].max())
    countries = sorted(df["Country"].unique().tolist())

    if "ref_year" not in st.session_state:
        st.session_state.ref_year = _qp_get_int(st.query_params, "year", year_min, year_max, year_max)
    if "trend_year_window" not in st.session_state:
        _t0 = _qp_get_int(st.query_params, "t0", year_min, year_max, year_min)
        _t1 = _qp_get_int(st.query_params, "t1", year_min, year_max, year_max)
        st.session_state.trend_year_window = (min(_t0, _t1), max(_t0, _t1))

    subtitle = {
        "legacy": "Legacy panel workbook (course / Gapminder-style sheets)",
        "figure21": "Official WHR 2026 — Figure 2.1 (three-year rolling national averages)",
        "demo": "Synthetic demonstration dataset",
    }[data_profile]

    _inject_app_styles()
    st.title("World Happiness Intelligence")
    st.caption(subtitle)

    with st.expander("About & methodology", expanded=False):
        st.markdown(
            """
**Purpose.** Explore cross-country life evaluations (Cantril ladder, 0–10) alongside economic and social
indicators. This dashboard is for **exploratory analysis** and communication — not causal inference.

**What you see.**
- **Scatter:** association between the selected driver and national mean life evaluation for the chosen year.
  Marker area scales with **population** (World Bank totals merged by ISO-3166 alpha-3 where applicable).
- **Map:** same life-evaluation values on a world choropleth (ISO-3 codes).
- **Distribution & ranking:** histogram of life evaluations; top and bottom countries for the year.
- **Trends:** country trajectories against the **unweighted global mean** across years in the sample.

**Interpretation.** Correlations describe **co-movement**, not causal effects. Residuals in the executive snapshot
use a simple **linear fit on the GDP dimension** (raw log GDP in legacy mode; *explained-by* GDP contribution when
using the official Figure 2.1 workbook).

**Data source (this session).**
            """
        )
        st.markdown(f"_{wh_source}_")

    with st.sidebar:
        st.radio(
            "Language / Idioma",
            ["en", "es"],
            horizontal=True,
            key="lang",
        )
        lang = st.session_state.lang
        _markdown_heading_with_tip(lang, tr(lang, "analysis_controls"), "tip_sidebar_controls")
        st.caption(tr(lang, "sidebar_caption"))
        st.caption(tr(lang, "sidebar_data_span").format(year_min=year_min, year_max=year_max))
        year = st.slider(
            tr(lang, "ref_year"),
            year_min,
            year_max,
            key="ref_year",
            help=tr(lang, "help_ref_year"),
        )
        try:
            st.query_params["year"] = str(year)
        except Exception:
            pass
        rank_n = st.slider(tr(lang, "rank_n"), 5, 20, 10, help=tr(lang, "help_rank_n"))
        x_metric = st.selectbox(
            tr(lang, "scatter_axis"),
            options=list(x_labels.keys()),
            format_func=lambda k: x_labels[k],
            index=0,
            help=tr(lang, "help_scatter_axis"),
        )
        with st.expander(tr(lang, "quick_ref")):
            st.markdown(
                "- Scatter plots show **association**, not causation.\n"
                "- Residual highlight uses a simple linear benchmark on the **GDP dimension**.\n"
                f"- **Source:** {wh_source}"
            )

    df_y = df[df["Year"] == year].copy()
    n_ct = df_y["Country"].nunique()
    x_label = x_labels[x_metric]

    _title_with_tip(lang, tr(lang, "cross_section"), "tip_cross_section")
    st.caption(
        tr(lang, "caption_cross_section").format(
            year=year,
            n_ct=n_ct,
            year_min=year_min,
            year_max=year_max,
        )
    )

    # --- KPIs
    m1, m2, m3, m4 = st.columns(4)
    gavg = df_y["Happiness"].mean()
    top = df_y.nlargest(1, "Happiness").iloc[0]
    bot = df_y.nsmallest(1, "Happiness").iloc[0]
    r_val = safe_pearson_r(df_y[x_metric].values, df_y["Happiness"].values)
    r_str = f"{r_val:.2f}" if r_val is not None and np.isfinite(r_val) else "n/a"
    m1.metric(tr(lang, "kpi_global_mean"), f"{gavg:.2f}", delta=f"{tr(lang, 'kpi_year_prefix')} {year}")
    m2.metric(tr(lang, "kpi_n_countries"), f"{n_ct}")
    m3.metric(tr(lang, "kpi_highest"), f"{top['Happiness']:.2f}", delta=str(top["Country"])[:22])
    m4.metric(tr(lang, "kpi_lowest"), f"{bot['Happiness']:.2f}", delta=str(bot["Country"])[:22])

    st.divider()

    # --- Narrative row ("At a glance": title + info clustered left; st.info is full-width below)
    _markdown_heading_with_tip(lang, tr(lang, "h_at_glance"), "tip_glance")
    st.info(
        tr(lang, "info_at_glance").format(
            year=year,
            n_ct=n_ct,
            x_label=x_label,
            r_str=r_str,
            assoc=tr(lang, "assoc_only"),
        )
    )
    _title_with_tip(lang, tr(lang, "insights_h"), "tip_insights_auto")
    for line in compute_insights(
        df,
        df_y,
        year,
        [],
        year_min,
        year_max,
        x_metric,
        x_label,
        lang,
    ):
        st.markdown(f"- {line}")

    if "Happiness_ci_low" in df_y.columns and "Happiness_ci_high" in df_y.columns:
        st.success(tr(lang, "ci_banner"))

    fit = _safe_polyfit_deg1(df_y["GDP"].values, df_y["Happiness"].values)
    if fit is not None:
        pred = np.polyval(fit, df_y["GDP"].values)
    else:
        pred = np.full(len(df_y), float(df_y["Happiness"].mean()))
    resid = df_y["Happiness"].values - pred
    df_y = df_y.assign(_resid=resid)
    star = df_y.nlargest(1, "_resid").iloc[0]

    _markdown_heading_with_tip(lang, tr(lang, "h_interp_notes"), "tip_interp_notes")
    rng = df_y["Happiness"].max() - df_y["Happiness"].min()
    st.markdown(
        tr(lang, "interp_notes_md").format(
            year=year,
            rng=rng,
            x_label=x_label,
            r_str=r_str,
            star=star["Country"],
        )
    )

    st.divider()

    # Scatter
    fit_xy = _safe_polyfit_deg1(df_y[x_metric].values, df_y["Happiness"].values)
    if fit_xy is not None:
        line_x = np.linspace(
            float(np.nanmin(df_y[x_metric].values)),
            float(np.nanmax(df_y[x_metric].values)),
            80,
        )
        line_y = np.polyval(fit_xy, line_x)
    else:
        line_x = np.array([])
        line_y = np.array([])

    sc = go.Figure()
    _pop = df_y["Population"].astype(float)
    _pmax = float(np.nanmax(_pop.values))
    if not np.isfinite(_pmax) or _pmax <= 0:
        _sizes = np.full(len(df_y), 12.0)
    else:
        _sizes = np.clip(_pop / _pmax * 42 + 6, 6, 48)
    scatter_kwargs: dict = dict(
        x=df_y[x_metric],
        y=df_y["Happiness"],
        mode="markers",
        name="Countries",
        marker=dict(
            size=_sizes,
            color=df_y["Happiness"],
            colorscale="Viridis",
            colorbar=dict(title="Life evaluation", thickness=12, len=0.55, outlinewidth=0),
            line=dict(width=0.5, color="rgba(255,255,255,0.5)"),
        ),
        text=df_y["Country"],
        hovertemplate="<b>%{text}</b><br>Life evaluation: %{y:.2f}<extra></extra>",
    )
    if "Happiness_ci_low" in df_y.columns and "Happiness_ci_high" in df_y.columns:
        scatter_kwargs["error_y"] = dict(
            type="data",
            symmetric=False,
            array=df_y["Happiness_ci_high"] - df_y["Happiness"],
            arrayminus=df_y["Happiness"] - df_y["Happiness_ci_low"],
        )
    sc.add_trace(go.Scatter(**scatter_kwargs))
    if len(line_x) > 0 and fit_xy is not None:
        sc.add_trace(
            go.Scatter(
                x=line_x,
                y=line_y,
                mode="lines",
                name="Linear fit",
                line=dict(color="#312e81", width=2.2),
                hoverinfo="skip",
            )
        )
    sc.update_layout(
        title=f"Life evaluation vs selected driver · {year} · r ≈ {r_str}",
        height=_CROSS_ROW_PLOT_HEIGHT,
        paper_bgcolor="#ffffff",
        plot_bgcolor="#fafbfc",
        xaxis_title=x_label,
        yaxis_title="Life evaluation (0–10)",
        yaxis=dict(range=[np.floor(happy_min), np.ceil(happy_max)]),
        margin=dict(t=50, l=8, r=8, b=8),
        annotations=[
            dict(
                text=f"{wh_source} · n = {n_ct}",
                xref="paper",
                yref="paper",
                x=0,
                y=-0.12,
                showarrow=False,
                font=dict(size=10, color="#64748b"),
            )
        ],
    )

    # Map
    mp = go.Figure(
        data=go.Choropleth(
            locations=df_y["iso_a3"],
            z=df_y["Happiness"],
            text=df_y["Country"],
            locationmode="ISO-3",
            colorscale="Viridis",
            zmin=happy_min,
            zmax=happy_max,
            marker_line_width=0.3,
            colorbar=dict(title="Life evaluation", thickness=12, len=0.5),
            hovertemplate="<b>%{text}</b><br>Life evaluation: %{z:.2f}<extra></extra>",
        )
    )
    mp.update_layout(
        title=f"Geographic distribution · {year}",
        height=_MAP_HEIGHT,
        geo=dict(
            showframe=False,
            projection_type="natural earth",
            # Crop Antarctica and the empty water below it. A full-globe frame
            # spends about a quarter of its height on land nobody is ranked in,
            # which is why the map looked small next to the scatter beside it.
            lataxis=dict(range=[-56, 84]),
            lonaxis=dict(range=[-172, 182]),
            bgcolor="rgba(0,0,0,0)",
            landcolor="#e8edf3",
            showocean=True,
            oceancolor="#f8fafc",
            showcountries=True,
            countrycolor="#ffffff",
        ),
        margin=dict(l=0, r=0, t=44, b=0),
    )

    # Scatter first, full width. Then the map, also full width.
    #
    # They used to share a columns(2) row. A world map is about twice as wide as
    # it is tall, so in half a column plotly fitted it to the height and drew it
    # 284px wide inside a 636px box: a postage stamp with white space either
    # side. Stacked, each chart gets the whole reading column.
    _markdown_heading_with_tip(
        lang, tr(lang, "h_scatter_drivers"), "tip_scatter_chart", full_width_row=False
    )
    st.plotly_chart(sc, use_container_width=True, config=plotly_config())

    g2 = st.container()
    with g2:
        _markdown_heading_with_tip(lang, tr(lang, "h_map"), "tip_map", full_width_row=False)
        # The map is drawn with st.plotly_chart, not with plotly_events.
        #
        # plotly_events made the map clickable, and cost two things to get it.
        # It drew the map 284px wide inside a 1320px row -- a stamp with white
        # space either side -- and it bundles an old plotly.js that cannot read
        # the binary array format newer plotly versions emit, so under plotly 6
        # the countries came out blank. Clicking a country is a convenience;
        # the trend list can be built from the sidebar selector. A map nobody
        # can read is not a trade worth making.
        st.plotly_chart(mp, use_container_width=True, config=plotly_config())

    # Histogram + bar
    mu = df_y["Happiness"].mean()
    hist = go.Figure(
        go.Histogram(
            x=df_y["Happiness"],
            nbinsx=26,
            marker_color="#6366f1",
            marker_line_color="#fff",
            marker_line_width=0.6,
            hovertemplate="Life evaluation: %{x:.2f}<br>Count: %{y}<extra></extra>",
        )
    )
    hist.add_vline(x=mu, line_dash="dash", line_color="#312e81", line_width=2)
    hist.update_layout(
        title=f"Distribution of life evaluations · {year} (dashed line = mean {mu:.2f})",
        paper_bgcolor="#ffffff",
        plot_bgcolor="#fafbfc",
        xaxis_title="Life evaluation (0–10)",
        yaxis_title="Frequency",
        margin=dict(t=50, l=8, r=8, b=8),
        height=320,
    )

    rank = df_y.sort_values("Happiness", ascending=False)
    top_df = rank.head(rank_n).assign(seg="Top")
    bot_df = rank.tail(rank_n).assign(seg="Bottom")
    bar_df = pd.concat([top_df, bot_df], ignore_index=True)
    bar_df = bar_df.sort_values("Happiness")
    bar_df["color"] = bar_df["seg"].map({"Top": "#16a34a", "Bottom": "#ef4444"})

    br = go.Figure(
        go.Bar(
            x=bar_df["Happiness"],
            y=bar_df["Country"],
            orientation="h",
            marker_color=bar_df["color"],
            hovertemplate="<b>%{y}</b><br>Life evaluation: %{x:.2f}<extra></extra>",
        )
    )
    br.update_layout(
        title=f"Leaders vs laggards · Top {rank_n} / Bottom {rank_n} · {year}",
        paper_bgcolor="#ffffff",
        plot_bgcolor="#fafbfc",
        xaxis_title="Life evaluation (0–10)",
        yaxis=dict(automargin=True, tickfont=dict(size=10)),
        margin=dict(l=8, r=12, t=50, b=40),
        height=max(380, rank_n * 22),
    )

    g3, g4 = st.columns(2)
    with g3:
        _markdown_heading_with_tip(
            lang, tr(lang, "h_distribution"), "tip_histogram", full_width_row=False
        )
        st.plotly_chart(hist, use_container_width=True, config=plotly_config())
    with g4:
        _markdown_heading_with_tip(
            lang, tr(lang, "h_ranking"), "tip_rank_bars", full_width_row=False
        )
        st.plotly_chart(br, use_container_width=True, config=plotly_config())

    _markdown_heading_with_tip(lang, tr(lang, "h_export_preview"), "tip_export")

    exp1, exp2 = st.columns(2)
    with exp1:
        st.download_button(
            label=tr(lang, "dl_cross_section").format(year=year, n=n_ct),
            data=df_y.to_csv(index=False).encode("utf-8"),
            file_name=f"whr_cross_section_{year}.csv",
            mime="text/csv",
            use_container_width=True,
        )
    with exp2:
        with st.expander(tr(lang, "dl_preview"), expanded=False):
            st.dataframe(
                df_y[
                    ["Country", "Year", "Happiness", x_metric, "Population"]
                ].sort_values("Happiness", ascending=False),
                use_container_width=True,
                height=280,
            )

    st.divider()
    _title_with_tip(lang, tr(lang, "trend_h"), "tip_trend_section")
    st.caption(tr(lang, "trend_caption_intro").format(max_c=MAX_TREND_COUNTRIES))

    # Dos huecos, para que el orden de lectura y el de ejecucion puedan diferir.
    # El selector de paises tiene que salir PRIMERO en pantalla. Los botones de
    # atajo tienen que EJECUTARSE primero: escriben st.session_state.trend_countries,
    # y Streamlit no deja tocar esa clave una vez creado el widget que la usa.
    hueco_selector = st.container()
    hueco_atajos = st.container()

    with hueco_atajos:
        with st.expander(tr(lang, "trend_presets_h"), expanded=False):
            _markdown_heading_with_tip(lang, tr(lang, "h_geo_groups"), "tip_geo_presets")
            geo_a = st.columns(5)
            for col, label in zip(
                geo_a,
                ["Nordic", "G7", "Western EU", "Americas", "Asia–Pacific"],
            ):
                with col:
                    if st.button(label, key=f"preset_geo_{label}", use_container_width=True):
                        st.session_state.trend_countries = apply_preset(label, countries)
            geo_b = st.columns(4)
            for col, label in zip(
                geo_b,
                ["Benelux", "Baltic", "Southern EU", "English-speaking"],
            ):
                with col:
                    if st.button(label, key=f"preset_geo_{label}", use_container_width=True):
                        st.session_state.trend_countries = apply_preset(label, countries)

            st.markdown(tr(lang, "h_ref_year"))
            snap = st.columns(4)
            with snap[0]:
                if st.button(tr(lang, "btn_top5"), use_container_width=True, key="btn_top5"):
                    st.session_state.trend_countries = (
                        df_y.nlargest(5, "Happiness")["Country"].tolist()[:MAX_TREND_COUNTRIES]
                    )
            with snap[1]:
                if st.button(tr(lang, "btn_bot5"), use_container_width=True, key="btn_bot5"):
                    st.session_state.trend_countries = (
                        df_y.nsmallest(5, "Happiness")["Country"].tolist()[:MAX_TREND_COUNTRIES]
                    )
            with snap[2]:
                if st.button(tr(lang, "btn_clear"), use_container_width=True, key="btn_clear"):
                    st.session_state.trend_countries = []
            with snap[3]:
                st.caption(tr(lang, "caption_n_countries").format(n=len(countries)))

            _markdown_heading_with_tip(lang, tr(lang, "h_change_dynamics"), "tip_dyn_presets")
            st.caption(
                f"Metrics use **{year_min}–{year_max}** in this extract. "
                "“vs global” compares each country’s start→end change to the global mean’s start→end change."
            )
            dyn_a = st.columns(4)
            with dyn_a[0]:
                if st.button(tr(lang, "dyn_gain"), use_container_width=True, key="dyn_gain"):
                    st.session_state.trend_countries = trend_biggest_gains(df, MAX_TREND_COUNTRIES)
            with dyn_a[1]:
                if st.button(tr(lang, "dyn_loss"), use_container_width=True, key="dyn_loss"):
                    st.session_state.trend_countries = trend_biggest_losses(df, MAX_TREND_COUNTRIES)
            with dyn_a[2]:
                if st.button(tr(lang, "dyn_vol"), use_container_width=True, key="dyn_vol"):
                    st.session_state.trend_countries = trend_most_volatile(df, MAX_TREND_COUNTRIES)
            with dyn_a[3]:
                if st.button(tr(lang, "dyn_range"), use_container_width=True, key="dyn_range"):
                    st.session_state.trend_countries = trend_largest_range(df, MAX_TREND_COUNTRIES)

            dyn_b = st.columns(4)
            with dyn_b[0]:
                if st.button(tr(lang, "dyn_beat"), use_container_width=True, key="dyn_beat"):
                    st.session_state.trend_countries = trend_vs_global_delta_spread(df, MAX_TREND_COUNTRIES, beat=True)
            with dyn_b[1]:
                if st.button(tr(lang, "dyn_lag"), use_container_width=True, key="dyn_lag"):
                    st.session_state.trend_countries = trend_vs_global_delta_spread(df, MAX_TREND_COUNTRIES, beat=False)
            with dyn_b[2]:
                if st.button(tr(lang, "dyn_slope_up"), use_container_width=True, key="dyn_slope_up"):
                    st.session_state.trend_countries = trend_by_slope(df, MAX_TREND_COUNTRIES, positive=True)
            with dyn_b[3]:
                if st.button(tr(lang, "dyn_slope_dn"), use_container_width=True, key="dyn_slope_dn"):
                    st.session_state.trend_countries = trend_by_slope(df, MAX_TREND_COUNTRIES, positive=False)
        with st.expander("How dynamic presets are defined", expanded=False):
            st.markdown(
                """
    | Preset | Definition |
    |--------|------------|
    | **Largest gain / decline** | Life evaluation in the **last** year minus the **first** year available for that country in this dataset (not necessarily every calendar year). |
    | **Most volatile** | Highest **standard deviation** of annual life evaluations within the country (≥3 years required). |
    | **Largest range** | Largest **max − min** of life evaluation within the country’s series. |
    | **Outpaced / trailed global** | Country **(last − first)** minus **global mean (last − first)** over the same year range. |
    | **Steepest slope** | OLS slope of life evaluation on **calendar year** (≥3 years). |

    Geographic presets match **exact** country names in the file; unmatched names are skipped.
                """
            )

        _sync_trend_selection(countries)


    with hueco_selector:
        sel_countries = st.multiselect(
            tr(lang, "trend_multiselect_label"),
            options=sorted(countries),
            key="trend_countries",
            max_selections=MAX_TREND_COUNTRIES,
            help=tr(lang, "help_trend_multiselect"),
        )
        n_sel = len(sel_countries)
        st.caption(f"**{n_sel} / {MAX_TREND_COUNTRIES}** countries selected.")


    if not sel_countries:
        st.warning(tr(lang, "warn_pick_country"))
        try:
            if "c" in st.query_params:
                del st.query_params["c"]
        except Exception:
            pass
    else:
        df_l = df[df["Country"].isin(sel_countries)].sort_values(["Country", "Year"])
        glob = df.groupby("Year", as_index=False)["Happiness"].mean().rename(columns={"Happiness": "GlobalAvg"})

        tw0, tw1 = st.slider(
            "Years shown in trend chart (and in summary / export)",
            min_value=year_min,
            max_value=year_max,
            # No `value=` when the key already holds one. The window is seeded
            # from the URL (?t0=&t1=) further up, and passing a default as well
            # makes Streamlit print a yellow warning box in the page: "created
            # with a default value but also had its value set via the Session
            # State API". The reader sees a warning about our plumbing.
            **({} if "trend_year_window" in st.session_state else {"value": (year_min, year_max)}),
            key="trend_year_window",
            help=tr(lang, "help_trend_year_slider"),
        )
        try:
            st.query_params["t0"] = str(tw0)
            st.query_params["t1"] = str(tw1)
            st.query_params["c"] = "|".join(sel_countries)
        except Exception:
            pass

        sparse = sparse_country_warning(sel_countries, df, tw0, tw1)
        if sparse:
            st.warning(f"{tr(lang, 'sparse_warn')} {', '.join(sparse)}")

        df_l_plot = df_l[(df_l["Year"] >= tw0) & (df_l["Year"] <= tw1)].copy()
        glob_plot = glob[(glob["Year"] >= tw0) & (glob["Year"] <= tw1)].copy()

        fig = go.Figure()
        palette = (
            "#2563eb",
            "#dc2626",
            "#059669",
            "#d97706",
            "#7c3aed",
            "#db2777",
            "#0d9488",
            "#4f46e5",
        )
        for i, c in enumerate(sel_countries):
            sub = df_l_plot[df_l_plot["Country"] == c]
            fig.add_trace(
                go.Scatter(
                    x=sub["Year"],
                    y=sub["Happiness"],
                    mode="lines+markers",
                    name=c,
                    line=dict(width=2.2, color=palette[i % len(palette)]),
                    marker=dict(size=6),
                )
            )
        fig.add_trace(
            go.Scatter(
                x=glob_plot["Year"],
                y=glob_plot["GlobalAvg"],
                mode="lines",
                name="Global mean",
                line=dict(color="#64748b", dash="dash", width=2.4),
                hovertemplate="Global mean<br>Year %{x}<br>%{y:.2f}<extra></extra>",
            )
        )
        # Fit the y-axis to what is actually on the chart: the picked countries
        # and the global-mean line. It used to span the whole dataset's range,
        # so five Nordic countries between 7.2 and 7.9 were drawn as five lines
        # on top of each other at the top of a 1-to-8 axis. Nothing to compare.
        #
        # The axis is not zero-based, which exaggerates differences if you read
        # the gaps as sizes. The dashed global mean is always inside the range,
        # so there is a fixed anchor to read the gaps against, and the caption
        # under the chart says the axis is cropped.
        vis_lo = float(min(df_l_plot["Happiness"].min(), glob_plot["GlobalAvg"].min()))
        vis_hi = float(max(df_l_plot["Happiness"].max(), glob_plot["GlobalAvg"].max()))
        y_range = trend_y_range(vis_lo, vis_hi)
        fig.update_layout(
            template="plotly_white",
            title=dict(text=f"Life evaluation vs global mean · {tw0}–{tw1}", font=dict(size=16)),
            paper_bgcolor="#ffffff",
            plot_bgcolor="#fafbfc",
            yaxis=dict(range=y_range, title="Life evaluation (0–10 scale, axis cropped to the data)"),
            xaxis_title="Year",
            legend=dict(orientation="h", yanchor="bottom", y=-0.32, x=0.5, xanchor="center"),
            margin=dict(t=48, b=100),
            height=520,
            font=dict(family="Arial, sans-serif", size=12),
            hovermode="x unified",
        )
        st.plotly_chart(fig, use_container_width=True, config=plotly_config_trend())

        trend_bullets = compute_insights(
            df,
            df_y,
            year,
            sel_countries,
            tw0,
            tw1,
            x_metric,
            x_label,
            lang,
            include_cross_section=False,
        )
        if trend_bullets:
            _title_with_tip(lang, tr(lang, "trend_insights_h"), "tip_insights_auto")
            for line in trend_bullets:
                st.markdown(f"- {line}")

        sum_df = trend_summary_table(df, sel_countries, tw0, tw1)
        if len(sum_df) > 0:
            _markdown_heading_with_tip(lang, tr(lang, "h_summary_window"), "tip_trend_summary")
            st.dataframe(sum_df, use_container_width=True)
            st.caption(tr(lang, "summary_foot"))

        trend_csv = df_l_plot[["Country", "Year", "Happiness"]].sort_values(["Country", "Year"]).to_csv(index=False)
        glob_csv = glob_plot.rename(columns={"GlobalAvg": "Global_mean_happiness"}).to_csv(index=False)
        dl1, dl2 = st.columns(2)
        with dl1:
            st.download_button(
                label="Download country series (CSV)",
                data=trend_csv.encode("utf-8"),
                file_name=f"whr_trend_countries_{tw0}_{tw1}.csv",
                mime="text/csv",
                use_container_width=True,
            )
        with dl2:
            st.download_button(
                label=tr(lang, "dl_trend_global"),
                data=glob_csv.encode("utf-8"),
                file_name=f"whr_trend_global_mean_{tw0}_{tw1}.csv",
                mime="text/csv",
                use_container_width=True,
            )

    st.divider()
    st.caption(wh_source)
    st.caption(tr(lang, "footer_disclaimer"))


if __name__ == "__main__":
    main()
