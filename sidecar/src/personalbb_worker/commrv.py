"""CRVP: commodity relative value — processing margins, price ratios and spreads with their place in history.

Route (public data): GET /api/crvp

Inputs: weekly closes of Yahoo's continuous futures (10 years, not back-adjusted at rolls, so a level mixes contracts
around a roll), the World Bank Pink Sheet (monthly since 2000), ANP pump prices (weekly, 3 years) and, for the mill
sugar/ethanol parity, the B3 hydrous ethanol future (needs the brapi token), PTAX and ICE sugar. Every value is
computed here. Percentile = share of the history at or below the latest value; z = (latest − mean) / standard deviation,
on the whole series and on its last five years. Under 20 observations neither is shown.

  soy crush (US$/bu)   = meal (US$/short ton) x 0.022 + oil (US¢/lb) x 0.11 − soybeans (US¢/bu) / 100
                         (the board crush convention: 44 lb of meal and 11 lb of oil per 60 lb bushel)
  oil share            = oil value / (oil + meal value) of the same crush
  cattle / corn        = live cattle (US$/cwt) / corn (US$/bu); hog / corn the same way
  pump parity          = hydrous ethanol / regular gasoline, Brazil average (<= 0.70 favours ethanol)
  mill parity          = ethanol in US¢/lb of raw sugar equivalent: B3 R$/m³ / PTAX / 3567 lb x 100, where 1 m³ of
                         hydrous ethanol takes the sugar of 1,618 kg of VHP (Consecana: 1.6913 kg ATR per litre,
                         1.0453 per kg of VHP). Taxes, freight and fixed costs are left out."""

import math
from datetime import date, timedelta
from statistics import mean, pstdev

from . import config
from .kvcache import cached
from .net import SourceError

SYMBOLS = ["ZC=F", "ZS=F", "ZM=F", "ZL=F", "ZW=F", "KE=F", "LE=F", "HE=F", "GC=F", "SI=F", "HG=F", "CL=F", "BZ=F"]
TTL = 6 * 3600
MIN_OBS = 20
LB_SUGAR_PER_M3 = 3567.0
YAHOO_URL = "https://finance.yahoo.com/commodities/"


def crush(meal: float, oil: float, beans: float) -> float:
    return meal * 0.022 + oil * 0.11 - beans / 100.0


def oil_share(meal: float, oil: float) -> float:
    return oil * 0.11 / (oil * 0.11 + meal * 0.022)


def div(a: float, b: float) -> float | None:
    return a / b if b else None


# id, group, names, unit, symbols, function of their closes, formula text
FUTURES_RATIOS = [
    ("soy_crush", "soja", "Margem de esmagamento da soja (board crush)", "Soybean board crush margin", "US$/bu",
     ("ZM=F", "ZL=F", "ZS=F"), crush, "farelo×0,022 + óleo×0,11 − soja/100", "meal×0.022 + oil×0.11 − soybeans/100"),
    ("oil_share", "soja", "Participação do óleo no esmagamento", "Oil share of the crush", "%",
     ("ZM=F", "ZL=F"), oil_share, "óleo / (óleo + farelo)", "oil / (oil + meal)"),
    ("soy_corn", "grãos", "Soja / milho", "Soybean / corn", "x", ("ZS=F", "ZC=F"), div, "ZS / ZC", "ZS / ZC"),
    ("wheat_corn", "grãos", "Trigo / milho", "Wheat / corn", "x", ("ZW=F", "ZC=F"), div, "ZW / ZC", "ZW / ZC"),
    ("hrw_srw", "grãos", "Trigo duro − mole (KC − Chicago)", "Hard − soft red winter wheat", "US¢/bu", ("KE=F", "ZW=F"),
     lambda a, b: a - b, "KE − ZW", "KE − ZW"),
    ("cattle_corn", "pecuária", "Boi gordo / milho", "Live cattle / corn", "bu/cwt", ("LE=F", "ZC=F"),
     lambda c, z: div(c, z / 100.0), "boi (US$/cwt) / milho (US$/bu)", "cattle (US$/cwt) / corn (US$/bu)"),
    ("hog_corn", "pecuária", "Suíno / milho", "Lean hogs / corn", "bu/cwt", ("HE=F", "ZC=F"),
     lambda h, z: div(h, z / 100.0), "suíno (US$/cwt) / milho (US$/bu)", "hogs (US$/cwt) / corn (US$/bu)"),
    ("gold_silver", "metais", "Ouro / prata", "Gold / silver", "x", ("GC=F", "SI=F"), div, "GC / SI", "GC / SI"),
    ("copper_gold", "metais", "Cobre / ouro (×1000)", "Copper / gold (×1000)", "x", ("HG=F", "GC=F"),
     lambda h, g: div(h * 1000.0, g), "HG (US$/lb) / GC (US$/oz) × 1000", "HG (US$/lb) / GC (US$/oz) × 1000"),
    ("brent_wti", "energia", "Brent − WTI", "Brent − WTI", "US$/bbl", ("BZ=F", "CL=F"), lambda a, b: a - b, "BZ − CL", "BZ − CL"),
]
# the same over the Pink Sheet: id, group, names, unit, (series a, series b), formula
PINK_RATIOS = [
    ("arabica_robusta", "softs", "Café arábica / robusta", "Arabica / robusta coffee", "x", ("Coffee, Arabica", "Coffee, Robusta")),
    ("urea_maize", "insumos", "Ureia / milho (relação de troca)", "Urea / maize (terms of trade)", "x", ("Urea", "Maize")),
    ("dap_soy", "insumos", "DAP / soja (relação de troca)", "DAP / soybeans (terms of trade)", "x", ("DAP", "Soybeans")),
]


def describe(series: list[tuple[str, float]]) -> dict | None:
    """Latest value of a ratio and where it stands in the series and in its last five years."""
    if not series:
        return None
    last_date, value = series[-1]
    cut = (date.fromisoformat(f"{last_date}-01" if len(last_date) == 7 else last_date) - timedelta(days=5 * 365)).isoformat()

    def window(values: list[float]) -> tuple[float | None, float | None, float | None]:
        if len(values) < MIN_OBS:
            return None, None, None
        avg, sd = mean(values), pstdev(values)
        return sum(v <= value for v in values) / len(values), (value - avg) / sd if sd else None, avg

    every = [v for _, v in series]
    pct, z, avg = window(every)
    pct5, z5, avg5 = window([v for d, v in series if d >= cut[:len(last_date)]])
    return {"date": last_date, "value": value, "pct": pct, "z": z, "mean": avg, "pct5": pct5, "z5": z5, "mean5": avg5,
            "min": min(every), "max": max(every), "n": len(every), "first": series[0][0], "series": series}


def weekly_join(bars: dict[str, list], symbols: tuple[str, ...]) -> list[tuple[str, list[float]]]:
    """[(date, closes of the symbols)] for the ISO weeks every symbol traded (latest date of the week)."""
    per = []
    for s in symbols:
        weeks = {}
        for d, v in bars.get(s) or []:
            weeks[date.fromisoformat(d).isocalendar()[:2]] = (d, v)
        per.append(weeks)
    if not per or not all(per):
        return []
    common = sorted(set(per[0]).intersection(*per[1:]))
    return [(max(p[w][0] for p in per), [p[w][1] for p in per]) for w in common]


def futures_items(bars: dict[str, list]) -> list[dict]:
    out = []
    for key, group, pt, en, unit, symbols, fn, f_pt, f_en in FUTURES_RATIOS:
        series = []
        for d, values in weekly_join(bars, symbols):
            v = fn(*values)
            if v is not None and math.isfinite(v):
                series.append((d, round(v, 4)))
        got = describe(series)
        if got:
            out.append({"id": key, "group": group, "pt": pt, "en": en, "unit": unit, "inputs": list(symbols), "formula_pt": f_pt,
                        "formula_en": f_en, "freq": "semanal / weekly", "source": "Yahoo Finance", "url": YAHOO_URL, **got})
    return out


def pink_items(data: dict) -> list[dict]:
    from .sources import wbpink
    out = []
    for key, group, pt, en, unit, (a, b) in PINK_RATIOS:
        sa, sb = (data.get(a) or {}).get("obs") or {}, (data.get(b) or {}).get("obs") or {}
        series = [(m, round(sa[m] / sb[m], 4)) for m in sorted(set(sa) & set(sb)) if sb[m]]
        got = describe(series)
        if got:
            out.append({"id": key, "group": group, "pt": pt, "en": en, "unit": unit, "inputs": [a, b], "formula_pt": f"{a} / {b}",
                        "formula_en": f"{a} / {b}", "freq": "mensal / monthly", "source": wbpink.SOURCE, "url": wbpink.PAGE, **got})
    return out


def pump_item(cells: dict) -> dict | None:
    ethanol, gasoline = cells.get("ETANOL") or {}, cells.get("GASOLINA") or {}
    series = []
    for week in sorted(set(ethanol) & set(gasoline)):
        e, g = ethanol[week].get("BR"), gasoline[week].get("BR")
        if e and g and e[1] and g[1] and g[0]:
            series.append((week, round((e[0] / e[1]) / (g[0] / g[1]), 4)))
    got = describe(series)
    return got and {"id": "pump_parity", "group": "Brasil", "pt": "Etanol / gasolina na bomba (Brasil)",
                    "en": "Ethanol / gasoline at the pump (Brazil)", "unit": "%", "inputs": ["ANP ETANOL", "ANP GASOLINA"],
                    "formula_pt": "etanol hidratado / gasolina comum (≤ 70% favorece o etanol)",
                    "formula_en": "hydrous ethanol / regular gasoline (≤ 70% favours ethanol)", "freq": "semanal / weekly",
                    "source": "ANP", "url": "https://www.gov.br/anp/pt-br/centrais-de-conteudo/dados-abertos/serie-historica-de-precos-de-combustiveis",
                    **got}


def mill_parity(ethanol_brl_m3: float, usdbrl: float, sugar_usc_lb: float) -> tuple[float, float]:
    """(ethanol in US¢/lb of sugar equivalent, premium of sugar over it as a fraction)."""
    equivalent = ethanol_brl_m3 / usdbrl / LB_SUGAR_PER_M3 * 100.0
    return equivalent, sugar_usc_lb / equivalent - 1


def _mill_item(bars: dict) -> dict:
    """Today's sugar vs ethanol parity. Raises SourceError when a leg is missing (e.g. no brapi token)."""
    from . import commodities
    from .sources import bcb_olinda, brapi_futures
    today = date.today()
    if config.MODE == "fixtures":  # brapi has no synthetic ethanol curve
        front = {"settle": 2800.0, "symbol": "ETH (FIXTURE)", "date": today.isoformat()}
    else:
        front = commodities.front(brapi_futures.term_structure("ETH")["contracts"])
    if not front:
        raise SourceError("B3", "sem vencimento de etanol (ETH) / no ethanol (ETH) contract")
    sugar = (bars.get("SB=F") or [None])[-1]
    if not sugar:
        raise SourceError("Yahoo Finance", "sem açúcar SB=F / no SB=F sugar")
    if config.MODE == "fixtures":
        usdbrl = 5.0
    else:
        rows = bcb_olinda.ptax("USD", today - timedelta(days=15), today, closing_only=True)
        if not rows:
            raise SourceError("BCB PTAX", "sem PTAX / no PTAX")
        usdbrl = rows[-1]["ask"]
    equivalent, premium = mill_parity(front["settle"], usdbrl, sugar[1])
    return {"id": "mill_parity", "group": "Brasil", "pt": "Prêmio do açúcar sobre o etanol (usina)",
            "en": "Sugar premium over ethanol (mill)", "unit": "%", "inputs": ["SB=F", front["symbol"], "PTAX"],
            "formula_pt": "açúcar NY / etanol B3 em equivalente açúcar − 1", "formula_en": "NY sugar / B3 ethanol in sugar equivalent − 1",
            "freq": "atual / current", "date": front.get("date"), "value": round(premium, 4), "equivalent_usc_lb": round(equivalent, 3),
            "sugar_usc_lb": sugar[1], "ethanol_brl_m3": front["settle"], "usdbrl": usdbrl, "series": [],
            "pct": None, "z": None, "mean": None, "pct5": None, "z5": None, "mean5": None, "min": None, "max": None, "n": 1,
            "first": None, "source": "Yahoo Finance, B3 (brapi), BCB PTAX", "url": YAHOO_URL}


def synthetic_bars(today: date, weeks: int = 300) -> dict:
    base = {"ZC=F": 430, "ZS=F": 1050, "ZM=F": 310, "ZL=F": 48, "ZW=F": 560, "KE=F": 575, "LE=F": 220, "HE=F": 90, "GC=F": 2600,
            "SI=F": 31, "HG=F": 4.4, "CL=F": 72, "BZ=F": 76, "SB=F": 19}
    return {s: [((today - timedelta(weeks=weeks - 1 - i)).isoformat(), round(v * (1 + 0.1 * math.sin((i + k * 7) / 17)), 4))
                for i in range(weeks)] for k, (s, v) in enumerate(base.items())}


def _bars() -> dict:
    if config.MODE == "fixtures":
        return synthetic_bars(date.today())
    from .sources import yahoofut

    def fetch():
        got = yahoofut.spark(SYMBOLS + ["SB=F"], "10y", "1wk")
        if not got:
            raise SourceError("Yahoo Finance", "sem histórico de futuros / no futures history")
        return {s: x["bars"] for s, x in got.items()}

    return cached("crvp:yahoo:v1", TTL, fetch)[0]


def _pink() -> dict:
    if config.MODE == "fixtures":
        months = [f"{y}-{m:02d}" for y in range(date.today().year - 8, date.today().year) for m in range(1, 13)]
        names = {n for _, _, _, _, _, pair in PINK_RATIOS for n in pair}
        return {n: {"obs": {m: 100.0 + 10 * math.sin((i + len(n)) / 9) for i, m in enumerate(months)}} for n in names}
    from .sources import wbpink
    return wbpink.monthly()[0]


def overview(q: dict) -> dict:
    items: list[dict] = []
    errors: list[str] = []
    bars: dict = {}
    try:
        bars = _bars()
        items += futures_items(bars)
    except SourceError as e:
        errors.append(f"futuros / futures: {e}")
    try:
        items += pink_items(_pink())
    except SourceError as e:
        errors.append(f"Banco Mundial / World Bank: {e}")
    try:
        from .sources import anp
        got = pump_item(anp.weekly(3)["cells"])
        if got:
            items.append(got)
    except SourceError as e:
        errors.append(f"ANP: {e}")
    try:
        items.append(_mill_item(bars))
    except (SourceError, LookupError) as e:
        errors.append(f"paridade açúcar/etanol / sugar/ethanol parity: {e}")
    if not items:
        raise LookupError("; ".join(errors) or "sem dados / no data")
    return {"items": items, "errors": errors, "fixture": config.MODE == "fixtures"}


ROUTES_GET = [(r"^/api/crvp$", overview)]
ROUTES_POST: list = []
