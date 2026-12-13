"""NRGB: the energy price menu, one page per contributor or venue, from free public sources (docs/nrgb.md).

GET /api/nrgb      contributors: EIA spot, EIA next-day gas and power by US region, NYMEX/ICE front futures (Yahoo,
                   delayed), ICE public pages, National Gas (Britain), B3 (CBIO), CCEE (Brazil's power settlement price),
                   ANP (Brazil's pumps); each with its latest prices and the function that opens the history
GET /api/nrgb/otc  OTC energy swap trades reported to DTCC's U.S. swap data repository (sources/sdr_energy.py)

The menu reuses the readers of NRGP and BNEF. Broker screens and price-reporting agencies (ICAP, PVM, Marex, Platts,
Argus, OPIS assessments) are paid and are not here."""

from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta

from . import bnef, energymath as m, energyprices
from .net import SourceError, now_iso
from .sources import ccee, dtcc_sdr, energyfeeds as feeds, energymkts as mkts, sdr_energy

FUTURES = (("CL=F", "NYMEX WTI", "NYMEX WTI", "US$/bbl"), ("BZ=F", "Brent (NYMEX, liquidação financeira)", "Brent (NYMEX, financial)", "US$/bbl"),
           ("HO=F", "NYMEX óleo de aquecimento / ULSD", "NYMEX heating oil / ULSD", "US$/gal"), ("RB=F", "NYMEX gasolina RBOB", "NYMEX RBOB gasoline", "US$/gal"),
           ("NG=F", "NYMEX gás Henry Hub", "NYMEX Henry Hub gas", "US$/MMBtu"), ("TTF=F", "TTF Europa (NYMEX)", "TTF Europe (NYMEX)", "EUR/MWh"),
           ("JKM=F", "JKM Ásia (NYMEX)", "JKM Asia (NYMEX)", "US$/MMBtu"))


def row(pt: str, en: str, price, unit: str, day: str | None, chg_pct=None, cmd: str = "") -> dict | None:
    """One menu line; None without a price (never zero)."""
    if price is None:
        return None
    return {"pt": pt, "en": en, "price": price, "unit": unit, "date": day, "chg_pct": chg_pct, "cmd": cmd}


def _change(series: dict) -> tuple[float | None, str | None, float | None]:
    c = m.changes(series)
    return c["last"], c["date"], c["d_pct"]


def eia_spot(errors: list) -> list:
    got = energyprices.h_spot({})
    errors.extend(got["errors"])
    return [row(r["name_pt"], r["name_en"], r["last"], r["unit"], r["date"], r["d_pct"], "NRGP PRECOS") for r in got["rows"]]


def hubs(errors: list) -> tuple[list, list]:
    """(US next-day gas and power by region, Britain's spot gas)."""
    got = energyprices.h_hubs({})
    errors.extend(got["errors"])
    us = []
    for r in got["regions"]:
        us.append(row(f"Gás, {r['gas_point']}", f"Gas, {r['gas_point']}", r.get("gas"), "US$/MMBtu", got["close"], r.get("gas_d_pct"), "NATG"))
        us.append(row(f"Eletricidade, {r['power_point']}", f"Power, {r['power_point']}", r.get("power"), "US$/MWh", got["close"],
                      r.get("power_d_pct"), "NATG"))
    uk = [row(w["name_pt"], w["name_en"], w["last"], "US$/MMBtu", w["date"], w.get("d_pct"), "EGAS")
          for w in got["world"] if w["id"] == "NBP_SPOT"]
    return us, uk


def futures(errors: list) -> list:
    bars, _, _ = feeds.yahoo_bars(tuple(s for s, *_ in FUTURES))
    out = []
    for symbol, pt, en, unit in FUTURES:
        if bars.get(symbol):
            last, day, chg = _change(bars[symbol])
            out.append(row(pt, en, last, unit, day, chg, "CCRV" if symbol not in ("TTF=F", "JKM=F") else "EGAS"))
    return out


def ice(errors: list) -> list:
    out = []
    for sid, (_, _, pt, en, unit) in mkts.ICE_SERIES.items():
        got = feeds.attempt(errors, mkts.ice_series, sid)
        if not got:
            continue
        data = got[0]
        last, day, chg = _change(data["history"])
        out.append(row(f"{pt} {data['contract']}", f"{en} {data['contract']}", last, unit, day, chg, "COAL" if sid == "API2" else "BIOM"))
    return out


def cbio(errors: list) -> list:
    data, _, _ = mkts.cbio_trades(date.today() - timedelta(days=60))
    avg = {d: v["avg"] for d, v in data.items() if v.get("avg") is not None}
    if not avg:
        return []
    last, day, chg = _change(avg)
    return [row("CBIO (preço médio do dia)", "CBIO (day's average price)", last, "R$", day, chg, "BIOM")]


def pld(errors: list) -> list:
    days, _, _ = bnef.pld_days(2)
    out = []
    for r in bnef.pld_table(days):
        chg = None if r["value"] is None or not r["d1"] else round((r["value"] / r["d1"] - 1) * 100, 2)
        out.append(row(f"PLD {r['label'][0]} (média do dia)", f"PLD {r['label'][1]} (day average)",
                       None if r["value"] is None else round(r["value"], 2), "R$/MWh", r["date"], chg, "BNEF"))
    return out


def anp(errors: list) -> list:
    got = energyprices.h_brazil({})
    errors.extend(got["errors"])
    return [row(f"{r['name_pt']} (média Brasil)", f"{r['name_en']} (Brazil average)", round(r["last"], 3), r["unit"], r["date"],
                r.get("w_pct"), "NRGP BRASIL") for r in got["rows"]]


# id, name, pt, en (what the contributor is), url
PAGES = (
    ("eia", "EIA", "Agência de energia dos EUA: físico à vista", "US energy agency: physical spot", "https://www.eia.gov/dnav/pet/pet_pri_spt_s1_d.htm"),
    ("eiadaily", "EIA Daily Prices", "Gás e eletricidade para o dia seguinte nos EUA", "US next-day gas and power", mkts.TIE_URL),
    ("nymex", "NYMEX (Yahoo)", "Futuros de primeiro vencimento, com atraso", "Front-month futures, delayed", "https://finance.yahoo.com/commodities/"),
    ("ice", "ICE", "Liquidações das páginas públicas, com atraso, uso pessoal", "Public-page settlements, delayed, personal use",
     "https://www.ice.com/products"),
    ("ngas", "National Gas", "Gás físico britânico (operador da rede)", "British physical gas (grid operator)", mkts.NGAS_PAGE),
    ("b3", "B3", "Crédito de carbono do RenovaBio", "Brazil's RenovaBio carbon credit", "https://www.b3.com.br/"),
    ("ccee", "CCEE", "Preço de liquidação da eletricidade no Brasil", "Brazil's power settlement price", ccee.PAGE),
    ("anp", "ANP", "Preços de bomba no Brasil", "Brazilian pump prices",
     "https://www.gov.br/anp/pt-br/assuntos/precos-e-defesa-da-concorrencia/precos"),
)


def h_nrgb(q):
    errors: list = []

    def safe(fn):
        try:
            return fn(errors)
        except (SourceError, LookupError, ValueError, KeyError) as e:
            errors.append(str(e))
            return None

    with ThreadPoolExecutor(max_workers=7) as pool:
        jobs = {key: pool.submit(safe, fn) for key, fn in (("eia", eia_spot), ("hubs", hubs), ("nymex", futures), ("ice", ice),
                                                              ("b3", cbio), ("ccee", pld), ("anp", anp))}
    got = {key: job.result() for key, job in jobs.items()}
    us, uk = got.pop("hubs") or ([], [])
    got.update(eiadaily=us, ngas=uk)
    contributors = [{"id": cid, "name": name, "pt": pt, "en": en, "url": url, "rows": [r for r in got.get(cid) or [] if r]}
                    for cid, name, pt, en, url in PAGES]
    if not any(c["rows"] for c in contributors):
        raise SourceError("NRGB", "; ".join(errors) or "nenhuma fonte respondeu / no source answered")
    return {"contributors": contributors, "errors": errors,
            **feeds.prov("EIA · NYMEX · ICE · National Gas · B3 · CCEE · ANP", mkts.TIE_URL, now_iso(), False)}


def h_otc(q):
    got = sdr_energy.latest()
    rows = [{**g, "venues": [dtcc_sdr.venue_name(v) for v in g["venues"]]} for g in got["groups"]]
    return {"date": got["date"], "previous_date": got["previous_date"], "rows": rows, "kept": got["kept"],
            "left_out": got["left_out"], "computed": True,
            **feeds.prov(sdr_energy.SOURCE, sdr_energy.PAGE, got["ingested_at"], got["stale"])}


ROUTES_GET = [(r"^/api/nrgb$", h_nrgb), (r"^/api/nrgb/otc$", h_otc)]
