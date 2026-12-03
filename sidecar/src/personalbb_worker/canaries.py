"""Offline-testable shape canaries for unofficial, scraped and keyless data sources.

Each canary has:
  * a pure `validate_<id>(payload)` function that inspects a parsed or raw payload and raises AssertionError / SourceError
    when the provider's layout or schema changed (tested offline with small fixtures in test_canaries_dg5.py);
  * a live `run_<id>()` function called by sidecar/canary.py and connectors.test().

When a shape check fails after an HTTP 200 (so net.get_json already recorded last_ok), `record_failure(source, msg)`
marks the failure in net.STATS so the SOURCES panel immediately surfaces the connector as state="error" with last_error.
"""

from datetime import date, datetime, timedelta, timezone

from . import net
from .net import SourceError


def _req(cond: bool, what: str) -> None:
    if not cond:
        raise AssertionError(what)


def record_failure(source: str, message: str) -> None:
    """Record a shape/canary failure in net.STATS so SOURCES surfaces state='error'."""
    net.record_error(source, str(message)[:300])


def _run_checked(source: str, fn):
    """Run a canary callable and record any AssertionError / schema failure into net.STATS for SOURCES."""
    try:
        return fn()
    except AssertionError as e:
        record_failure(source, f"canary shape: {e}")
        raise
    except (KeyError, IndexError, TypeError, ValueError) as e:
        record_failure(source, f"canary format: {type(e).__name__}: {e}")
        raise


# ------------------------------------------------------------------ 1. Yahoo quoteSummary + chart

YAHOO_QS_REQUIRED_MODULES = (
    "earningsTrend", "earnings", "defaultKeyStatistics", "price",
    "calendarEvents", "financialData", "recommendationTrend",
    "summaryDetail", "upgradeDowngradeHistory",
)


def validate_yahoo_qs(res: dict) -> str:
    """Validate Yahoo quoteSummary result[0] keys required by ee.py and analyst.py."""
    _req(isinstance(res, dict), "quoteSummary result[0] não é dict")
    missing = [k for k in YAHOO_QS_REQUIRED_MODULES if k not in res]
    _req(not missing, f"quoteSummary sem módulos obrigatórios: {', '.join(missing)}")
    fd = res.get("financialData") or {}
    et = res.get("earningsTrend") or {}
    rt = res.get("recommendationTrend") or {}
    px = res.get("price") or {}
    _req(isinstance(fd, dict) and ("currentPrice" in fd or "targetMeanPrice" in fd),
         "quoteSummary.financialData sem currentPrice/targetMeanPrice")
    _req(isinstance(et, dict) and isinstance(et.get("trend"), list) and len(et["trend"]) > 0,
         "quoteSummary.earningsTrend.trend vazio ou ausente")
    _req(isinstance(rt, dict) and isinstance(rt.get("trend"), list) and len(rt["trend"]) > 0,
         "quoteSummary.recommendationTrend.trend vazio ou ausente")
    _req(isinstance(px, dict) and bool(px.get("symbol") or px.get("regularMarketPrice")),
         "quoteSummary.price sem symbol/regularMarketPrice")
    sym = px.get("symbol") or "?"
    return f"quoteSummary {sym}: {len(YAHOO_QS_REQUIRED_MODULES)} módulos OK ({len(et['trend'])} períodos)"


def run_yahoo_qs() -> str:
    from . import ee
    from .sources import yahoo
    return _run_checked(yahoo.SOURCE, lambda: validate_yahoo_qs(yahoo.quote_summary("AAPL", ee.MODULES)))


def validate_yahoo_chart(rows: list[dict]) -> str:
    _req(isinstance(rows, list) and len(rows) > 0, "Yahoo chart sem barras")
    last = rows[-1]
    _req(bool(last.get("date")) and isinstance(last.get("close"), (int, float)) and last["close"] > 0,
         f"barra Yahoo inválida: {last}")
    return f"{len(rows)} barras, último {last['date']} close {last['close']}"


def run_yahoo_chart() -> str:
    from .sources import yahoo
    def _go():
        bars = yahoo.history("AAPL", date.today() - timedelta(days=14))
        return validate_yahoo_chart(bars)
    return _run_checked(yahoo.SOURCE, _go)


# ------------------------------------------------------------------ 2. ForexFactory

def validate_forexfactory(rows: list[dict]) -> str:
    _req(isinstance(rows, list) and len(rows) > 0, "ForexFactory sem eventos nesta semana")
    first = rows[0]
    for k in ("id", "date", "country", "title", "impact"):
        _req(bool(first.get(k)), f"evento ForexFactory sem campo '{k}': {first}")
    return f"{len(rows)} eventos (ex.: {first['date']} {first['country']} {first['title'][:40]})"


def run_forexfactory() -> str:
    from .sources import forexfactory
    return _run_checked(forexfactory.SOURCE, lambda: validate_forexfactory(forexfactory.week("thisweek")))


# ------------------------------------------------------------------ 3. TradingView (calendar + scanner)

def validate_tradingview_cal(rows: list[dict]) -> str:
    _req(isinstance(rows, list) and len(rows) > 0, "TradingView calendar sem eventos")
    first = rows[0]
    for k in ("id", "at", "date", "country", "title"):
        _req(bool(first.get(k)), f"evento TradingView sem '{k}': {first}")
    return f"{len(rows)} eventos (ex.: {first['date']} {first['country']} {first['title'][:40]})"


def run_tradingview_cal() -> str:
    from .sources import tradingview_calendar as tvc
    return _run_checked(
        tvc.SOURCE,
        lambda: validate_tradingview_cal(tvc.events(date.today() - timedelta(days=3), date.today() + timedelta(days=7), ["US", "EU", "BR"])),
    )


def validate_tradingview_scan(total: int, rows: list[dict]) -> str:
    _req(isinstance(total, int) and total > 0 and isinstance(rows, list) and len(rows) > 0,
         "TradingView scanner sem linhas")
    first = rows[0]
    _req(isinstance(first.get("symbol"), str) and ":" in first["symbol"], f"símbolo inválido: {first}")
    _req(isinstance(first.get("close"), (int, float)) and first["close"] > 0, f"coluna close nula/inválida: {first}")
    _req(isinstance(first.get("market_cap_basic"), (int, float)) and first["market_cap_basic"] > 0,
         f"coluna market_cap_basic nula/inválida: {first}")
    return f"{total} ações (top: {first['symbol']} close {first['close']})"


def run_tradingview_scan() -> str:
    from .sources import tradingview_scanner as tvs
    def _go():
        total, rows = tvs.scan("america", ["name", "close", "market_cap_basic"], [], sort="market_cap_basic", desc=True, limit=3)
        return validate_tradingview_scan(total, rows)
    return _run_checked(tvs.SOURCE, _go)


# ------------------------------------------------------------------ 4. ICE futures

def validate_ice_futures(rows: list[dict]) -> str:
    _req(isinstance(rows, list) and len(rows) >= 2, f"ICE strip curto ({len(rows) if isinstance(rows, list) else 0} meses)")
    first = rows[0]
    _req(bool(first.get("month")) and isinstance(first.get("last"), (int, float)) and first["last"] > 0,
         f"contrato ICE inválido: {first}")
    return f"{len(rows)} meses, frente {first['month']} {first['last']}"


def run_ice_futures() -> str:
    from .sources import icefut
    return _run_checked(icefut.SOURCE, lambda: validate_ice_futures(icefut.strip(254, 27596)))


# ------------------------------------------------------------------ 5. Sovereign ratings

def validate_sovereign_ratings(data: dict) -> str:
    _req(isinstance(data, dict), "sovereign_ratings não retornou dict")
    for ag in ("SP", "FITCH", "MOODYS"):
        tbl = data.get(ag) or {}
        _req(len(tbl) >= 20, f"sovereign_ratings agência {ag} com só {len(tbl)} países")
        sample = next(iter(tbl.values()))
        _req(bool(sample.get("rating")), f"linha sem rating em {ag}: {sample}")
    return f"S&P {len(data['SP'])}, Fitch {len(data['FITCH'])}, Moody's {len(data['MOODYS'])} países"


def run_sovereign_ratings() -> str:
    from .sources import sovereign_ratings as sr
    return _run_checked(sr.WIKI, lambda: validate_sovereign_ratings(sr.wikipedia()))


# ------------------------------------------------------------------ 6. ETF options

def validate_etf_options(data: dict) -> str:
    _req(isinstance(data, dict), "etf_options não retornou dict")
    _req(isinstance(data.get("spot"), (int, float)) and data["spot"] > 0, f"spot inválido: {data.get('spot')}")
    exps = data.get("expiries") or {}
    _req(isinstance(exps, dict) and len(exps) > 0, "etf_options sem vencimentos")
    exp, legs = next(iter(exps.items()))
    _req(isinstance(legs, list) and len(legs) > 0 and len(legs[0]) >= 5, f"pernas inválidas em {exp}")
    return f"spot {data['spot']} · {len(exps)} vencimentos ({data.get('source', '?')})"


def run_etf_options() -> str:
    from .sources import etf_options
    return _run_checked("ETF options", lambda: validate_etf_options(etf_options.chain("FXE")))


# ------------------------------------------------------------------ 7. FX feeds

def validate_fxfeeds(rows: list[dict]) -> str:
    _req(isinstance(rows, list) and len(rows) > 0, "fxfeeds sem cotações")
    first = rows[0]
    bid, ask = first.get("bid"), first.get("ask")
    _req(isinstance(bid, (int, float)) and isinstance(ask, (int, float)) and bid > 0 and ask >= bid,
         f"cotação FX inválida/cruzada: {first}")
    return f"{len(rows)} perfis, {first.get('profile', first.get('code', '?'))} {bid}/{ask}"


def run_fxfeeds() -> str:
    from .sources import fxfeeds
    return _run_checked(fxfeeds.SWQ, lambda: validate_fxfeeds(fxfeeds.swissquote("EUR", "USD")))


# ------------------------------------------------------------------ 8. News RSS (BR + World)

def validate_news_rss(items: list[dict]) -> str:
    _req(isinstance(items, list) and len(items) > 0, "feed RSS Brasil vazio")
    first = items[0]
    _req(bool(first.get("title")) and bool(first.get("url")), f"item RSS sem título/url: {first}")
    return f"{len(items)} itens (ex.: {first['title'][:50]})"


def run_news_rss() -> str:
    from . import newsfeed
    def _go():
        raw = net.get_bytes("https://g1.globo.com/rss/g1/economia/", "news", timeout=20).decode("utf-8", "replace")
        items = newsfeed.parse_press("g1_economia", raw)
        return validate_news_rss(items)
    return _run_checked("news", _go)


def validate_world_news(items: list[dict]) -> str:
    _req(isinstance(items, list) and len(items) > 0, "feed RSS internacional vazio")
    first = items[0]
    _req(bool(first.get("title")) and bool(first.get("url")), f"item internacional sem título/url: {first}")
    return f"{len(items)} itens (ex.: {first['title'][:50]})"


def run_world_news() -> str:
    from . import bi_feed, newspages
    def _go():
        f = newspages.WORLD_BY_ID["w_bbc_biz"]
        raw = net.get_bytes(f["url"], "BBC", timeout=20)
        items = bi_feed.parse_feed(raw, f)
        return validate_world_news(items)
    return _run_checked("BBC", _go)


# ------------------------------------------------------------------ 9. Cboe

def validate_cboe_vx(rows: list[dict]) -> str:
    _req(isinstance(rows, list) and len(rows) > 0, "CSV de futuros VX Cboe vazio")
    last = rows[-1]
    _req(bool(last.get("date")) and any(isinstance(last.get(k), (int, float)) for k in ("settle", "close")),
         f"linha VX inválida: {last}")
    return f"{len(rows)} pregões VX, último {last['date']} settle {last.get('settle')}"


def run_cboe() -> str:
    from .sources import cboe
    def _go():
        exps = cboe.vx_expiries(date.today() + timedelta(days=5), date.today() + timedelta(days=90))
        _req(bool(exps), "sem vencimento VX próximo")
        exp = exps[0].isoformat()
        raw = net.get_bytes(cboe.VX_URL.format(exp=exp), cboe.SOURCE, timeout=20).decode("utf-8", "replace")
        return validate_cboe_vx(cboe.parse_vx(raw))
    return _run_checked(cboe.SOURCE, _go)


# ------------------------------------------------------------------ 10. FINRA short interest

def validate_finra(rows: list[dict]) -> str:
    _req(isinstance(rows, list) and len(rows) > 0, "FINRA short interest vazio")
    last = rows[-1]
    _req(bool(last.get("date")) and isinstance(last.get("short_qty"), (int, float)) and last["short_qty"] > 0,
         f"linha FINRA inválida: {last}")
    return f"{len(rows)} quinzenas, última {last['date']} ({int(last['short_qty']):,} ações)"


def run_finra() -> str:
    from .sources import finra
    return _run_checked(finra.SOURCE, lambda: validate_finra(finra.short_interest("AAPL", years=1, force=True)["rows"]))


# ------------------------------------------------------------------ 11. Additional fragile & keyless sources

def validate_anbima(rows: list[dict]) -> str:
    _req(isinstance(rows, list) and len(rows) > 20, f"ANBIMA debêntures com só {len(rows) if isinstance(rows, list) else 0} linhas")
    first = rows[0]
    _req(bool(first.get("code")) and (first.get("pu") is not None or first.get("rate") is not None), f"linha ANBIMA inválida: {first}")
    return f"{len(rows)} debêntures (ex.: {first['code']})"


def run_anbima() -> str:
    from . import debentures
    from .calendar_br import is_business_day
    def _go():
        d = date.today()
        for _ in range(10):
            if is_business_day(d):
                try:
                    raw = net.get_bytes(debentures.ANBIMA_URL.format(d=d.strftime("%y%m%d")), debentures.ANBIMA, timeout=20)
                    rows = debentures.parse_anbima(raw.decode("latin-1"), d.isoformat())
                    return validate_anbima(rows)
                except SourceError as e:
                    if e.status == 404:
                        d -= timedelta(days=1)
                        continue
                    raise
            d -= timedelta(days=1)
        raise AssertionError("nenhum arquivo ANBIMA encontrado nos últimos 10 dias")
    return _run_checked(debentures.ANBIMA, _go)


def validate_snd(rows: list[dict]) -> str:
    _req(isinstance(rows, list) and len(rows) > 100, f"SND com só {len(rows) if isinstance(rows, list) else 0} emissões")
    first = rows[0]
    _req(bool(first.get("code")) and bool(first.get("issuer")), f"linha SND inválida: {first}")
    return f"{len(rows)} emissões SND (ex.: {first['code']})"


def run_snd() -> str:
    from . import debentures
    def _go():
        raw = net.get_bytes(debentures.SND_URL, debentures.SND, timeout=30).decode("latin-1")
        return validate_snd(debentures.parse_snd(raw))
    return _run_checked(debentures.SND, _go)


def validate_cftc(rows: list[dict]) -> str:
    _req(isinstance(rows, list) and len(rows) > 0, "CFTC COT sem linhas")
    last = rows[-1]
    _req(bool(last.get("date")), f"linha CFTC sem data: {last}")
    return f"{len(rows)} semanas, última {last['date']}"


def run_cftc() -> str:
    from .sources import cftc
    return _run_checked("CFTC", cftc.test)


def run_dbnomics() -> str:
    from .sources import dbnomics
    return _run_checked("DBnomics", dbnomics.test)


def run_eurostat() -> str:
    from .sources import eurostat
    return _run_checked("Eurostat", eurostat.test)


def run_oecd() -> str:
    from .sources import oecd
    return _run_checked("OECD", oecd.test)


def run_bis() -> str:
    from .sources import bis
    return _run_checked("BIS", bis.test)


def validate_kalshi(events: list[dict]) -> str:
    _req(isinstance(events, list) and len(events) > 0, "Kalshi sem eventos na série")
    first = events[0]
    _req(bool(first.get("title")), f"evento Kalshi sem título: {first}")
    return f"{len(events)} eventos (ex.: {first['title'][:45]})"


def run_kalshi() -> str:
    from .sources import kalshi
    return _run_checked("Kalshi", lambda: validate_kalshi(kalshi.series_events("KXFEDDECISION")[0]))


def validate_polymarket(events: list[dict]) -> str:
    _req(isinstance(events, list) and len(events) > 0, "Polymarket sem eventos")
    first = events[0]
    _req(bool(first.get("title")), f"evento Polymarket sem título: {first}")
    return f"{len(events)} eventos (ex.: {first['title'][:45]})"


def run_polymarket() -> str:
    from .sources import polymarket_gamma
    return _run_checked("Polymarket", lambda: validate_polymarket(polymarket_gamma.top_events("fed-rates", 5)[0]))


def validate_pmperps(instruments: list[dict]) -> str:
    _req(isinstance(instruments, list) and len(instruments) > 0, "Polymarket Perps sem instrumentos")
    first = instruments[0]
    _req(bool(first.get("symbol") or first.get("id")), f"instrumento pmperps inválido: {first}")
    return f"{len(instruments)} instrumentos"


def run_pmperps() -> str:
    from .sources import pmperps
    return _run_checked("Polymarket Perps", lambda: validate_pmperps(pmperps.instruments()))


def validate_hyperliquid(rows: list[dict]) -> str:
    _req(isinstance(rows, list) and len(rows) > 0, "Hyperliquid sem mercados")
    btc = next((r for r in rows if r.get("coin") == "BTC"), rows[0])
    _req(isinstance(btc.get("mark"), (int, float)) and btc["mark"] > 0, f"mercado Hyperliquid inválido: {btc}")
    return f"{len(rows)} perps ({btc.get('coin')} mark {btc['mark']})"


def run_hyperliquid() -> str:
    from .sources import hyperliquid
    return _run_checked("Hyperliquid", lambda: validate_hyperliquid(hyperliquid.markets("")["rows"]))


def validate_adsblol(ac: list[dict]) -> str:
    _req(isinstance(ac, list), "adsb.lol não retornou lista de aeronaves")
    if ac:
        _req(isinstance(ac[0], dict) and bool(ac[0].get("hex")), f"aeronave adsb.lol sem hex: {ac[0]}")
    return f"{len(ac)} aeronaves na área de teste"


def run_adsblol() -> str:
    from .sources import adsblol
    return _run_checked("adsb.lol", lambda: validate_adsblol(adsblol.point(-23.55, -46.63, 150)[0]))


def validate_wikipedia_gics(mapping: dict) -> str:
    _req(isinstance(mapping, dict) and len(mapping) >= 400, f"Wikipedia GICS com só {len(mapping) if isinstance(mapping, dict) else 0} tickers")
    sample = mapping.get("AAPL") or next(iter(mapping.values()))
    _req(bool(sample.get("sector")) and bool(sample.get("sub")), f"entrada GICS incompleta: {sample}")
    return f"{len(mapping)} constituintes S&P 500"


def run_wikipedia_gics() -> str:
    from .sources import wikipedia_gics
    return _run_checked(wikipedia_gics.SOURCE, lambda: validate_wikipedia_gics(wikipedia_gics.fetch()))


def validate_bcb_site(meetings: list[dict]) -> str:
    _req(isinstance(meetings, list) and len(meetings) > 0, "calendário FOMC/Copom vazio")
    first = meetings[0]
    _req(bool(first.get("date") or first.get("end") or first.get("start")), f"reunião sem data: {first}")
    return f"{len(meetings)} reuniões"


def run_bcb_site() -> str:
    from .sources import fed
    return _run_checked("Fed", lambda: validate_bcb_site(fed.meetings()))


def validate_nyfed(rows: list[dict]) -> str:
    _req(isinstance(rows, list) and len(rows) > 100, f"NY Fed ACM com só {len(rows) if isinstance(rows, list) else 0} linhas")
    last = rows[-1]
    _req(bool(last.get("date")) and isinstance(last.get("tp10"), (int, float)), f"linha ACM inválida: {last}")
    return f"{len(rows)} dias, último {last['date']} TP10 {last['tp10']:.2f}%"


def run_nyfed() -> str:
    from .sources import nyfed
    return _run_checked("NY Fed", lambda: validate_nyfed(nyfed.acm()["rows"]))


def validate_nefin(rows: list[dict]) -> str:
    _req(isinstance(rows, list) and len(rows) > 100, f"NEFIN com só {len(rows) if isinstance(rows, list) else 0} linhas")
    last = rows[-1]
    _req(bool(last.get("date")), f"linha NEFIN sem data: {last}")
    return f"{len(rows)} dias, último {last['date']}"


def run_nefin() -> str:
    from .sources import nefin
    return _run_checked("NEFIN", lambda: validate_nefin(nefin.factors()["rows"]))


def validate_jgb_boe(out: dict) -> str:
    _req(isinstance(out, dict) and bool(out.get("tenors")) and bool(out.get("rows")), "curva JGB vazia")
    labels = [t[0] for t in out["tenors"]]
    _req("10Y" in labels or "10 Yr" in labels or any("10" in str(x) for x in labels), f"curva JGB sem 10Y: {labels}")
    return f"{len(out['tenors'])} vértices JGB"


def run_jgb_boe() -> str:
    from .sources import jgb_boe
    return _run_checked("MoF Japan", lambda: validate_jgb_boe(jgb_boe.jgb()))


def validate_tesouro_transparente(data: dict) -> str:
    _req(isinstance(data, dict) and len(data) > 0, "Tesouro Transparente sem títulos")
    return f"{len(data)} títulos"


def run_tesouro_transparente() -> str:
    from .sources import tesouro_transparente as tt
    return _run_checked("Tesouro Transparente", lambda: validate_tesouro_transparente(tt.titles()))


def validate_ibge_sidra(rows: list) -> str:
    _req(isinstance(rows, list) and len(rows) >= 2, "IBGE SIDRA sem linhas")
    last = rows[-1]
    _req(isinstance(last, dict) and bool(last.get("V")) and bool(last.get("D3C") or last.get("D2C")), f"linha SIDRA inválida: {last}")
    return f"{len(rows) - 1} meses, último {last.get('D3C') or last.get('D2C')} = {last['V']}"


def run_ibge_sidra() -> str:
    def _go():
        d = net.get_json("https://apisidra.ibge.gov.br/values/t/1737/n1/all/v/2266/p/last%206", "IBGE SIDRA", timeout=20)
        return validate_ibge_sidra(d)
    return _run_checked("IBGE SIDRA", _go)


def validate_owid(rows: list[dict]) -> str:
    _req(isinstance(rows, list) and len(rows) > 10, f"OWID com só {len(rows) if isinstance(rows, list) else 0} linhas")
    return f"{len(rows)} observações"


def run_owid() -> str:
    from .sources import owid
    return _run_checked("Our World in Data", lambda: validate_owid(owid.chart(next(iter(owid.CHARTS)))["rows"]))


def validate_entsog(rows: list[dict]) -> str:
    _req(isinstance(rows, list) and len(rows) > 0, "ENTSOG sem fluxos")
    return f"{len(rows)} registros"


def run_entsog() -> str:
    from .sources import entsog
    return _run_checked("ENTSOG", entsog.test)


def run_comtrade() -> str:
    from .sources import comtrade
    return _run_checked("UN Comtrade", comtrade.test)


def run_energycharts() -> str:
    from .sources import energycharts
    return _run_checked("energy-charts.info", energycharts.test)


def validate_estatgas(rows: list[dict]) -> str:
    _req(isinstance(rows, list) and len(rows) > 0, "Eurostat gás sem linhas")
    return f"{len(rows)} observações"


def run_estatgas() -> str:
    from .sources import estatgas
    return _run_checked("Eurostat", lambda: validate_estatgas(estatgas.stocks(since=f"{date.today().year - 1}-01")))


def validate_imfweo(data: dict) -> str:
    _req(isinstance(data, dict) and len(data) > 20, f"IMF WEO com só {len(data) if isinstance(data, dict) else 0} países")
    return f"{len(data)} países"


def run_imfweo() -> str:
    from .sources import imfweo
    return _run_checked("IMF WEO", lambda: validate_imfweo(imfweo.indicator("NGDP_RPCH")["countries"]))


def validate_damodaran(data: dict) -> str:
    rows = data.get("rows") if isinstance(data, dict) else data
    _req(isinstance(rows, (list, dict)) and len(rows) > 30, "Damodaran CDS com poucas linhas")
    return f"{len(rows)} países"


def run_damodaran() -> str:
    from .sources import damodaran
    return _run_checked("Damodaran", lambda: validate_damodaran(damodaran.cds()))


def validate_gscpi(rows: list[dict]) -> str:
    _req(isinstance(rows, list) and len(rows) > 50, f"GSCPI com só {len(rows) if isinstance(rows, list) else 0} meses")
    last = rows[-1]
    _req(bool(last.get("date")) and isinstance(last.get("value"), (int, float)), f"linha GSCPI inválida: {last}")
    return f"{len(rows)} meses, último {last['date']} ({last['value']:.2f})"


def run_gscpi() -> str:
    from .sources import gscpi
    return _run_checked("NY Fed", lambda: validate_gscpi(gscpi.monthly()["rows"]))


def validate_ofac(rows: list[dict]) -> str:
    _req(isinstance(rows, list) and len(rows) > 100, f"OFAC com só {len(rows) if isinstance(rows, list) else 0} entradas")
    return f"{len(rows)} entradas"


def run_ofac() -> str:
    from .sources import ofac
    def _go():
        idx, _ = ofac.lists()
        _req(isinstance(idx, dict) and len(idx) > 100, "lista OFAC vazia")
        return f"OFAC OK ({len(idx)} entradas)"
    return _run_checked("OFAC", _go)


def validate_ishares_ca(rows: list[dict]) -> str:
    _req(isinstance(rows, list) and len(rows) > 50, f"iShares XIC com só {len(rows) if isinstance(rows, list) else 0} constituintes")
    return f"{len(rows)} constituintes XIC"


def run_ishares_ca() -> str:
    from .sources import ishares_ca
    return _run_checked("iShares Canada", lambda: validate_ishares_ca(ishares_ca.tsx_composite()["rows"]))


def validate_bidask(q: dict) -> str:
    _req(isinstance(q, dict) and isinstance(q.get("bid"), (int, float)) and isinstance(q.get("ask"), (int, float))
         and q["bid"] > 0 and q["ask"] >= q["bid"], f"bid/ask inválido: {q}")
    return f"bid {q['bid']} / ask {q['ask']} ({q.get('source', '?')})"


def run_bidask() -> str:
    from . import bidask
    return _run_checked("Coinbase", lambda: validate_bidask(bidask.bidask("BTC-USD.CRYPTO")))


# ------------------------------------------------------------------ 12. New DG-5 sources: GDELT, Deribit, Wikimedia

def validate_gdelt_timeline(rows: list[dict]) -> str:
    _req(isinstance(rows, list) and len(rows) > 0, "GDELT timelinevol sem pontos")
    last = rows[-1]
    _req(bool(last.get("date")) and isinstance(last.get("value"), (int, float)), f"ponto GDELT inválido: {last}")
    return f"{len(rows)} dias, último {last['date']} ({last['value']:.4f})"


def run_gdelt() -> str:
    from .sources import gdelt
    return _run_checked(gdelt.SOURCE, gdelt.test)


def validate_deribit(dvol: list[dict], futs: list[dict], opts: list[dict] | None = None) -> str:
    _req(isinstance(dvol, list) and len(dvol) > 0, "Deribit DVOL sem observações")
    last = dvol[-1]
    _req(bool(last.get("date")) and isinstance(last.get("close"), (int, float)) and last["close"] > 0,
         f"ponto DVOL inválido: {last}")
    _req(isinstance(futs, list) and len(futs) > 0, "Deribit futuros vazios")
    if opts is not None:
        _req(isinstance(opts, list) and len(opts) > 0 and opts[0].get("strike") and opts[0].get("expiry"),
             "Deribit cadeia de opções inválida")
    return f"DVOL {last['close']:.2f}% ({last['date']}) · {len(futs)} futuros"


def run_deribit() -> str:
    from .sources import deribit
    return _run_checked(deribit.SOURCE, deribit.test)


def validate_wikimedia(rows: list[dict]) -> str:
    _req(isinstance(rows, list) and len(rows) > 0, "Wikimedia pageviews vazio")
    last = rows[-1]
    _req(bool(last.get("date")) and isinstance(last.get("views"), int) and last["views"] >= 0,
         f"linha Wikimedia inválida: {last}")
    return f"{len(rows)} dias, último {last['date']} ({last['views']} views)"


def run_wikimedia() -> str:
    from .sources import wikimedia
    return _run_checked(wikimedia.SOURCE, wikimedia.test)


def run_stocktwits() -> str:
    from .sources import stocktwits
    return _run_checked(stocktwits.SOURCE, stocktwits.test)


def run_apewisdom() -> str:
    from .sources import apewisdom
    return _run_checked(apewisdom.SOURCE, apewisdom.test)


# ALTD / SMF sources (docs/altd.md): undocumented site files and unofficial endpoints. Google Trends has none: Google
# marks scripted sessions as automated (sources_inventory "gtrends" canary_gap).
def run_carts() -> str:
    from .sources import carts
    return _run_checked(carts.SOURCE, carts.test)


def run_stone_ivs() -> str:
    from .sources import stone_ivs
    return _run_checked(stone_ivs.SOURCE, stone_ivs.test)


def run_itunes_rss() -> str:
    from .sources import appstores
    return _run_checked(appstores.SOURCE, appstores.test_rss)


def run_play_details() -> str:
    from .sources import appstores
    return _run_checked(appstores.PLAY_SOURCE, appstores.test_play)


def run_tranco() -> str:
    from .sources import tranco
    return _run_checked(tranco.SOURCE, tranco.test)


def run_atp_latest() -> str:
    from .sources import alltheplaces
    return _run_checked(alltheplaces.SOURCE, alltheplaces.test)


# Extra checks registered in sidecar/canary.py (id, label, needs_env, fn) -> mapped in sources_inventory.CANARY_TO_ENTRY
EXTRA_CHECKS = [
    ("yahoo_qs", "Yahoo quoteSummary (EE/ANR)", None, run_yahoo_qs),
    ("yahoo_chart", "Yahoo chart (preços)", None, run_yahoo_chart),
    ("forexfactory", "ForexFactory calendário", None, run_forexfactory),
    ("tradingview_cal", "TradingView calendário", None, run_tradingview_cal),
    ("tradingview_scan", "TradingView screener", None, run_tradingview_scan),
    ("ice_futures", "ICE futuros (Brent)", None, run_ice_futures),
    ("sovereign_ratings", "Ratings soberanos (Wiki)", None, run_sovereign_ratings),
    ("etf_options", "Opções de ETFs (FXE)", None, run_etf_options),
    ("fxfeeds", "FX feeds (Swissquote)", None, run_fxfeeds),
    ("news_rss", "Notícias Brasil (RSS)", None, run_news_rss),
    ("world_news", "Imprensa internacional (RSS)", None, run_world_news),
    ("cboe", "Cboe futuros VX", None, run_cboe),
    ("finra", "FINRA short interest", None, run_finra),
    ("anbima", "ANBIMA debêntures", None, run_anbima),
    ("snd", "debentures.com.br (SND)", None, run_snd),
    ("cftc", "CFTC COT", None, run_cftc),
    ("dbnomics", "DBnomics", None, run_dbnomics),
    ("eurostat", "Eurostat", None, run_eurostat),
    ("oecd", "OCDE (SDMX)", None, run_oecd),
    ("bis", "BIS", None, run_bis),
    ("kalshi", "Kalshi", None, run_kalshi),
    ("polymarket", "Polymarket", None, run_polymarket),
    ("pmperps", "Polymarket Perps", None, run_pmperps),
    ("hyperliquid", "Hyperliquid", None, run_hyperliquid),
    ("adsblol", "adsb.lol", None, run_adsblol),
    ("wikipedia_gics", "Wikipedia GICS (S&P 500)", None, run_wikipedia_gics),
    ("bcb_site", "Calendário BC (FOMC)", None, run_bcb_site),
    ("nyfed", "NY Fed ACM term premia", None, run_nyfed),
    ("nefin", "NEFIN-USP fatores", None, run_nefin),
    ("jgb_boe", "MoF Japan (JGB)", None, run_jgb_boe),
    ("tesouro_transparente", "Tesouro Transparente", None, run_tesouro_transparente),
    ("ibge_sidra", "IBGE SIDRA (IPCA)", None, run_ibge_sidra),
    ("owid", "Our World in Data", None, run_owid),
    ("entsog", "ENTSOG gas flows", None, run_entsog),
    ("comtrade", "UN Comtrade", None, run_comtrade),
    ("energycharts", "energy-charts.info", None, run_energycharts),
    ("estatgas", "Eurostat (gás)", None, run_estatgas),
    ("imfweo", "FMI WEO DataMapper", None, run_imfweo),
    ("damodaran", "Damodaran CDS", None, run_damodaran),
    ("gscpi", "NY Fed GSCPI", None, run_gscpi),
    ("ofac", "OFAC Sanctions", None, run_ofac),
    ("ishares_ca", "iShares Canada (XIC)", None, run_ishares_ca),
    ("bidask", "Bid/Ask cabeçalho", None, run_bidask),
    ("gdelt", "GDELT DOC 2.0", None, run_gdelt),
    ("deribit", "Deribit (DVOL/futuros)", None, run_deribit),
    ("wikimedia", "Wikimedia Pageviews", None, run_wikimedia),
    ("stocktwits", "StockTwits", None, run_stocktwits),
    ("apewisdom", "ApeWisdom", None, run_apewisdom),
    ("carts", "Chicago Fed CARTS (arquivo do site)", None, run_carts),
    ("stone_ivs", "Stone Índice do Varejo (CSV do site)", None, run_stone_ivs),
    ("itunes_rss", "iTunes RSS (paradas de apps)", None, run_itunes_rss),
    ("play_details", "Google Play (página do app)", None, run_play_details),
    ("tranco", "Tranco (ranking de domínios)", None, run_tranco),
    ("atp_latest", "All the Places (latest.json)", None, run_atp_latest),
]
