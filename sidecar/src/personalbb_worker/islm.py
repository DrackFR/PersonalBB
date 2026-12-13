"""ISLM: Islamic finance from public data (docs/islm.md).

GET /api/islm

* Sukuk funds (US-listed global sukuk ETF, Saudi sovereign sukuk ETF) and Shariah-screened equity funds, and the
  Shariah and Gulf stock indices: TradingView screener (price, day, 1-month, year-to-date and 1-year changes).
* Malaysia, the largest sukuk market with a public API: daily Islamic interbank rates by tenor and the overnight policy
  rate (Bank Negara Malaysia). The spread of the Islamic overnight rate to the policy rate is computed.

New sukuk issuance and outstanding are published only in PDF reports (IIFM, IFSB, Securities Commission Malaysia): they
are linked, not parsed. Missing values stay null. Fixtures mode: synthetic, labelled FIXTURE.
"""
from __future__ import annotations

from datetime import date, timedelta

from . import config, fixtures
from .net import SourceError
from .sources import bnm, tradingview_scanner as tv
from .worldmkts import price_quote, quotes

# symbol -> (group, pt, en, currency)
INSTRUMENTS: dict[str, tuple[str, str, str, str]] = {
    "AMEX:SPSK": ("sukuk", "ETF global de sukuk (Dow Jones Sukuk)", "Global sukuk ETF (Dow Jones Sukuk)", "USD"),
    "TADAWUL:9403": ("sukuk", "ETF de sukuk soberano saudita", "Saudi sovereign sukuk ETF", "SAR"),
    "NASDAQ:HLAL": ("equity_funds", "Ações dos EUA conformes à sharia (FTSE)", "US shariah equities (FTSE)", "USD"),
    "AMEX:SPUS": ("equity_funds", "S&P 500 sem setores proibidos", "S&P 500 sharia exclusions", "USD"),
    "NASDAQ:UMMA": ("equity_funds", "Mundo ex-EUA islâmico (Dow Jones)", "World ex-US Islamic (Dow Jones)", "USD"),
    "LSE:ISWD": ("equity_funds", "MSCI World Islamic (UCITS)", "MSCI World Islamic (UCITS)", "GBX"),
    "LSE:ISDE": ("equity_funds", "MSCI Emergentes Islamic (UCITS)", "MSCI EM Islamic (UCITS)", "USD"),
    "AMEX:SPRE": ("equity_funds", "REITs conformes à sharia", "Shariah REITs", "USD"),
    "PSX:KMI30": ("indices", "Paquistão KMI 30 (sharia)", "Pakistan KMI 30 (shariah)", "PKR"),
    "IDX:ISSI": ("indices", "Indonésia ISSI (sharia)", "Indonesia ISSI (shariah)", "IDR"),
    "TADAWUL:TASI": ("indices", "Arábia Saudita Tadawul", "Saudi Tadawul All Share", "SAR"),
    "DFM:DFMGI": ("indices", "Dubai DFM Geral", "Dubai DFM General", "AED"),
    "ADX:FADGI": ("indices", "Abu Dhabi ADX Geral", "Abu Dhabi ADX General", "AED"),
    "QSE:GNRI": ("indices", "Catar QE", "Qatar QE", "QAR"),
    "KSE:BKA": ("indices", "Kuwait All Share", "Kuwait All Share", "KWF"),
}
GROUPS = [("sukuk", "Fundos de sukuk", "Sukuk funds"), ("equity_funds", "Fundos de ações sharia", "Shariah equity funds"),
          ("indices", "Índices de mercados islâmicos", "Indices of Islamic markets")]
REPORTS = [
    ("IIFM — relatório de sukuk (emissões)", "IIFM Sukuk Report (issuance)", "https://www.iifm.net/frontend/general-documents"),
    ("IFSB — indicadores prudenciais (PSIFIs)", "IFSB PSIFIs (prudential indicators)", "https://www.ifsb.org/psifi.php"),
    ("Securities Commission Malaysia — mercado de capitais islâmico", "SC Malaysia Islamic capital market",
     "https://www.sc.com.my/development/islamic-capital-market"),
]
NOTES = [
    "Emissões e estoque de sukuk só saem em relatórios PDF (links abaixo). / "
    "Sukuk issuance and outstanding are published only in PDF reports (linked below).",
    "Os índices dos países do Golfo e do Paquistão são mostrados como referência de mercados onde a finança islâmica "
    "pesa; só KMI 30 e ISSI são índices sharia. / Gulf and Pakistan indices show markets where Islamic finance weighs "
    "heavily; only KMI 30 and ISSI are shariah indices.",
]


def spread_bp(rates: list[dict], opr: list[dict]) -> float | None:
    """Latest Islamic overnight rate minus the policy rate in force that day, in bp."""
    last = next((r for r in reversed(rates) if r.get("overnight") is not None), None)
    if not last:
        return None
    level = next((o["level"] for o in reversed(opr) if o["date"] <= last["date"] and o["level"] is not None), None)
    return None if level is None else round((last["overnight"] - level) * 100, 1)


def rows_of(got: dict) -> list[dict]:
    out = []
    for symbol, (group, pt, en, ccy) in INSTRUMENTS.items():
        q = price_quote(got.get(symbol))
        out.append({"symbol": symbol, "group": group, "pt": pt, "en": en, "ccy": ccy, **(q or {"last": None,
                    "d1_pct": None, "m1_pct": None, "ytd_pct": None, "y1_pct": None})})
    return out


def _fixture_malaysia(today: date):
    days = [(today - timedelta(days=i)).isoformat() for i in range(60, 0, -1)]
    rates = [{"date": d, "overnight": 2.74, "1_week": 2.85, "1_month": 2.99, "3_month": 3.4, "6_month": None,
              "1_year": None} for d in days]
    return rates, [{"date": days[0], "level": 2.75, "change": 0}]


def _safe(fn):
    try:
        return fn(), None
    except (SourceError, LookupError, ValueError, KeyError) as e:
        return None, str(e)


def h_islm(q):
    today = date.today()
    sources: dict = {}
    res, error = _safe(lambda: quotes("islm", list(INSTRUMENTS), lambda t, s: 10 + s % 90))
    got = res[0] if res else {}
    sources["quotes"] = {"source": fixtures.SOURCE if config.MODE == "fixtures" else tv.SOURCE,
                         "url": tv.URL, "ingested_at": res[1] if res else None, "stale": res[2] if res else True,
                         "error": error}
    if config.MODE == "fixtures":
        rates, opr = _fixture_malaysia(today)
        sources["bnm"] = {"source": fixtures.SOURCE, "url": None, "ingested_at": None, "stale": False, "error": None}
    else:
        r, r_err = _safe(lambda: bnm.islamic_rates(today))
        o, o_err = _safe(lambda: bnm.opr(today))
        rates, opr = r[0] if r else [], o[0] if o else []
        sources["bnm"] = {"source": bnm.SOURCE, "url": bnm.PAGE, "ingested_at": r[1] if r else None,
                          "stale": r[2] if r else True, "error": r_err or o_err}
    if not got and not rates:
        raise SourceError("ISLM", sources["quotes"]["error"] or sources["bnm"]["error"] or "sem dados / no data")
    return {"as_of": today.isoformat(), "rows": rows_of(got), "groups": [{"id": i, "pt": p, "en": e} for i, p, e in GROUPS],
            "malaysia": {"rates": rates, "opr": opr, "latest": rates[-1] if rates else None,
                         "spread_bp": spread_bp(rates, opr), "tenors": list(bnm.TENORS)},
            "reports": [{"pt": p, "en": e, "url": u} for p, e, u in REPORTS], "sources": sources, "notes": NOTES,
            "fixture": config.MODE == "fixtures"}


ROUTES_GET = [(r"^/api/islm$", h_islm)]
