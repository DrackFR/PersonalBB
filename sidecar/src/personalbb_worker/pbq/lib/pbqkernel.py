"""Kernel-side defaults of PBQuant Desktop.

Run once when a kernel starts, by the IPython startup file the worker writes (pbquant.prepare). Configures notebook tables
and the default Plotly theme.

    plotly.io.templates["pbquant_dark"], ["pbquant_light"]   the two skins (overlays for plotly_dark / plotly_white)
    plotly.io.templates["pbquant"]                            the skin of the theme this kernel started under
    plotly.io.templates.default = "plotly_dark+pbquant"       (or "plotly_white+pbquant")

The backgrounds are transparent, so a figure sits on the page whatever the theme; only the text and grid colours depend
on the theme, which is read once at kernel start (a published app: the `theme` of its URL; a notebook: JupyterLab's
theme setting). After switching theme, restart the kernel or pass `template="plotly_white+pbquant_light"`.

Stdlib only at import; plotly is imported inside setup() (about 0.1 s) and its absence is not an error. Must not import
personalbb_worker.
"""

import json
import os
import re
from pathlib import Path
from urllib.parse import parse_qs

# Titles are amber and centred; the series start with white, blue and violet on the dark page (ink, blue and violet on
# the light one); a scale that crosses zero runs red - yellow - green, any other one from white to blue.
SKINS = {
    "dark": {
        "text": "#d8d8d8",
        "title": "#f59c24",
        "grid": "#333333",
        "line": "#7a7a7a",
        "hover": "#262626",
        "colorway": ["#ffffff", "#1f8fff", "#c77dff", "#f29100", "#29c75a", "#f03e3e", "#5cc8ff", "#e6c229"],
        "down": "#d62728", "mid": "#f5cc00", "up": "#1e9e3e",
        "low": "#ffffff", "high": "#1f4fa8",
    },
    "light": {
        "text": "#3b3b39",
        "title": "#8a4b00",
        "grid": "#dcdcd7",
        "line": "#8a8a86",
        "hover": "#ffffff",
        "colorway": ["#16304f", "#1c5ccc", "#8a46c9", "#b86a00", "#0a7a3c", "#c21f26", "#0a6a9c", "#8f7a00"],
        "down": "#c21f26", "mid": "#f2d24a", "up": "#0a7a3c",
        "low": "#e6eefb", "high": "#16304f",
    },
}
BASE = {"dark": "plotly_dark", "light": "plotly_white"}
# The page draws the text, so this is a CSS stack: the first family that is installed on the computer wins.
FONT = '"Avenir Next M for BBG", "Segoe UI", Arial, sans-serif'
FONT_SIZE = 12  # px at 100 %
_THEME_SETTING = ("lab", "user-settings", "@jupyterlab", "apputils-extension", "themes.jupyterlab-settings")


def _named(value: str) -> str | None:
    v = (value or "").strip().lower()
    return "light" if "light" in v else "dark" if "dark" in v else None


def theme(environ=None) -> str:
    """'dark' or 'light': the theme of the page this kernel serves, as far as the kernel can know it."""
    env = os.environ if environ is None else environ
    # A published app: Voilà hands the request's query string to the kernel.
    q = parse_qs(env.get("QUERY_STRING") or "")
    for key in ("theme", "voila-theme"):
        t = _named((q.get(key) or [""])[0])
        if t:
            return t
    # A notebook: the theme JupyterLab saved (a JSON5 file; the shell's theme switch writes it too).
    cfg = env.get("JUPYTER_CONFIG_DIR")
    if cfg:
        try:
            raw = Path(cfg).joinpath(*_THEME_SETTING).read_text(encoding="utf-8")
            m = re.search(r'"theme"\s*:\s*"([^"]*)"', raw)
            if m and _named(m.group(1)):
                return _named(m.group(1))
        except OSError:
            pass
    return "dark"


def font(environ=None) -> tuple[str, float]:
    """(CSS font stack, size factor) chosen in PBQuant Desktop (settings menu → Font), else the defaults.

    The shell writes the choice into the `overrides` of JupyterLab's theme settings (ui-font-family, ui-font-size1 =
    12 px × the factor): the one settings file a kernel can read, for a notebook and for a published app alike. A value
    that is not a plain list of family names, or a size outside 8–24 px, is ignored."""
    env = os.environ if environ is None else environ
    cfg = env.get("JUPYTER_CONFIG_DIR")
    family, factor = FONT, 1.0
    if not cfg:
        return family, factor
    try:
        raw = Path(cfg).joinpath(*_THEME_SETTING).read_text(encoding="utf-8")
    except OSError:
        return family, factor
    try:
        ov = json.loads(raw).get("overrides") or {}
    except (ValueError, AttributeError):
        ov = {}  # a settings file with comments (edited by hand in JupyterLab): keep the defaults
    fam = ov.get("ui-font-family") if isinstance(ov, dict) else None
    if isinstance(fam, str) and 0 < len(fam) <= 400 and re.fullmatch(r"""[\w \-.,"']+""", fam):
        family = fam
    m = re.fullmatch(r"\s*(\d+(?:\.\d+)?)px\s*", str(ov.get("ui-font-size1") or "")) if isinstance(ov, dict) else None
    if m and 8 <= float(m.group(1)) <= 24:
        factor = float(m.group(1)) / FONT_SIZE
    return family, factor


def layout(which: str, family: str = FONT, factor: float = 1.0) -> dict:
    """The plotly layout overlay of a skin ('dark' or 'light')."""
    s = SKINS[which]
    axis = {"gridcolor": s["grid"], "linecolor": s["line"], "zerolinecolor": s["line"], "tickcolor": s["line"],
            "automargin": True, "title": {"standoff": 8}}
    return {
        "paper_bgcolor": "rgba(0,0,0,0)", "plot_bgcolor": "rgba(0,0,0,0)",
        "font": {"family": family, "color": s["text"], "size": round(FONT_SIZE * factor, 1)},
        "title": {"x": 0.5, "xanchor": "center", "font": {"size": round(15 * factor, 1), "color": s["title"]}},
        "colorway": s["colorway"],
        "xaxis": axis, "yaxis": axis,
        "legend": {"bgcolor": "rgba(0,0,0,0)"},
        "hoverlabel": {"bgcolor": s["hover"], "bordercolor": s["line"], "font": {"color": s["text"]}},
        "margin": {"l": 56, "r": 24, "t": 56, "b": 44},
        "colorscale": {"diverging": [[0.0, s["down"]], [0.5, s["mid"]], [1.0, s["up"]]],
                       "sequential": [[0.0, s["low"]], [1.0, s["high"]]],
                       "sequentialminus": [[0.0, s["high"]], [1.0, s["low"]]]},
        "separators": ",.",  # Brazilian number format: decimal comma, thousands dot
    }


# plotly_dark / plotly_white give these traces a fixed scale (Plasma); with autocolorscale they take the scales of the
# layout above instead: diverging when the values cross zero, sequential otherwise.
SCALED = ("heatmap", "contour", "histogram2d", "histogram2dcontour", "surface", "choropleth")


def traces() -> dict:
    """The trace defaults of both skins."""
    return {kind: [{"autocolorscale": True}] for kind in SCALED}


def setup_plotly(which: str | None = None) -> str | None:
    """Register the skins and make the current one plotly's default. Returns the default, or None without plotly."""
    try:
        import plotly.graph_objects as go
        import plotly.io as pio
    except ImportError:
        return None
    which = which if which in SKINS else theme()
    family, factor = font()
    for name in SKINS:
        pio.templates[f"pbquant_{name}"] = go.layout.Template(layout=layout(name, family, factor), data=traces())
    pio.templates["pbquant"] = pio.templates[f"pbquant_{which}"]
    pio.templates.default = f"{BASE[which]}+pbquant"
    return pio.templates.default


def setup() -> None:
    try:
        from IPython import get_ipython
        from pql.display import notebook_html
    except ImportError:
        pass
    else:
        shell = get_ipython()
        if shell is not None:
            html = shell.display_formatter.formatters["text/html"]
            for module in ("pandas", "pandas.core.frame"):
                html.for_type_by_name(module, "DataFrame", notebook_html)
    setup_plotly()
