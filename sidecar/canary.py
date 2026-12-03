"""Nightly canary: one small live call per public source, through the worker's own adapters, checking the parsed
shape. Catches a provider that changed its format or URL before a user meets a broken panel.

    python sidecar/canary.py [--only cvm_cad,bcb_sgs] [--markdown summary.md]

FRED runs only when PERSONALBB_TEST_FRED_API_KEY is set and SEC EDGAR only when PERSONALBB_TEST_SEC_USER_AGENT is set;
every other check needs no key. The worker runs here with PERSONALBB_PROFILE=test, which reads only PERSONALBB_TEST_<NAME>
(secrets.py), never the user's own keys. This file copies nothing: the CI workflow exports the repository secrets under
those names (PERSONALBB_TEST_FRED_API_KEY, PERSONALBB_TEST_SEC_USER_AGENT, PERSONALBB_TEST_BRAPI_TOKEN), and a plain
FRED_API_KEY in the environment never reaches a run. Without the test variables the keyed checks are skipped.
State and downloads go to a throwaway directory, so nothing is served from a cache and the user's data is untouched.
Exit status: 0 when every check that ran passed, 1 otherwise. Error texts go through diag.redact with the value of
every configured secret, so the output is safe to publish in a CI log or an issue.

Every failure also carries an alert (C09): what failed, the likely cause (classify()), the fallback the app uses for that
source and what it means for the user, taken from sources_inventory (docs/sources.md). The table keeps its columns; the
alerts follow it, and the Markdown summary gains an "Alertas" section.
"""

import argparse
import os
import shutil
import sys
import tempfile
import time
import traceback
from datetime import date, timedelta
from pathlib import Path


def _isolate() -> str:
    """Throwaway state/data before the worker package binds its paths at import."""
    tmp = tempfile.mkdtemp(prefix="pbb-canary-")
    # PERSONALBB_PROFILE=test: config.py refuses state/data dirs inside the real %LOCALAPPDATA%\PersonalBB.
    os.environ.update({"PERSONALBB_MODE": "live", "PERSONALBB_VAULT": "0", "PERSONALBB_PROFILE": "test",
                       "PERSONALBB_STATE_DIR": os.path.join(tmp, "state"),
                       "PERSONALBB_DATA_DIR": os.path.join(tmp, "data")})
    sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))
    return tmp


def _require(cond: bool, what: str) -> None:
    if not cond:
        raise AssertionError(what)


def _fresh(out: dict, what: str) -> dict:
    """Adapters that serve a stale copy on failure report it instead of raising."""
    _require(not out.get("error") and not out.get("stale"), f"{what}: {out.get('error') or 'stale'}")
    return out


# ------------------------------------------------------------------ checks: each returns a one-line detail

def cvm_cadastro():
    from personalbb_worker import store
    from personalbb_worker.sources import cvm
    cvm.load_cadastro()
    n = store.one("SELECT COUNT(*) AS n FROM company")["n"]
    _require(n > 500, f"cadastro com só {n} companhias")
    return f"{n} companhias"


def cvm_ipe():
    from personalbb_worker.sources import ipe_feed
    items = ipe_feed.feed(limit=20)["items"]
    _require(len(items) > 0, "nenhum documento IPE no ano")
    first = items[0]
    _require(all(first.get(k) for k in ("delivered", "company", "category", "link")), f"campos faltando: {first}")
    return f"último {first['delivered']} {first['category']}"


def bcb_sgs():
    from personalbb_worker.sources import bcb
    obs = _fresh(bcb.series("432", years=1), "SGS 432")["obs"]
    _require(len(obs) > 0 and isinstance(obs[-1]["value"], (int, float)), "Selic meta sem observações numéricas")
    return f"Selic meta {obs[-1]['value']} em {obs[-1]['date']}"


def bcb_ptax():
    from personalbb_worker.sources import bcb_olinda
    rows = bcb_olinda.ptax("USD", date.today() - timedelta(days=14), date.today(), closing_only=True)
    _require(len(rows) > 0, "nenhum boletim PTAX em 14 dias")
    last = rows[-1]
    _require(last["type"] == "CLOSE" and isinstance(last["ask"], (int, float)) and last["ask"] > 0, f"boletim: {last}")
    return f"USD {last['ask']} em {last['date']}"


def bcb_focus():
    from personalbb_worker.sources import bcb_olinda
    since = (date.today() - timedelta(days=21)).isoformat()
    rows = bcb_olinda.focus("ExpectativasMercadoAnuais", f"Indicador eq 'IPCA' and Data ge '{since}' and baseCalculo eq 0",
                            select="Indicador,Data,DataReferencia,Mediana", orderby="Data desc")
    _require(len(rows) > 0, "Focus IPCA sem linhas em 3 semanas")
    r = rows[0]
    _require(isinstance(r.get("Mediana"), (int, float)) and r.get("DataReferencia"), f"linha: {r}")
    return f"IPCA {r['DataReferencia']} mediana {r['Mediana']} ({r['Data']})"


def ibge():
    from personalbb_worker.sources import ibge as src
    rows = src.releases(date.today() - timedelta(days=7), date.today() + timedelta(days=45))
    _require(len(rows) > 0, "calendário vazio")
    _require(all(r["at"] and r["product"] for r in rows), "divulgação sem data ou produto")
    return f"{len(rows)} divulgações"


def b3_bdi():
    from personalbb_worker.sources import b3_bdi
    day = b3_bdi.workday()
    out = _fresh(b3_bdi.table("InstrumentsEquities", day, code="PETR4", max_pages=1), "BDI InstrumentsEquities")
    _require(out["columns"] and out["rows"], f"tabela vazia em {day}")
    return f"PETR4 em {day} ({len(out['columns'])} colunas)"


def us_treasury():
    from personalbb_worker.sources import ust
    y = date.today().year
    out = ust.year("nominal", y)
    if not out["rows"]:  # first business days of January
        out = ust.year("nominal", y - 1)
    labels = [label for label, _ in out["tenors"]]
    _require("10 Yr" in labels and out["rows"], f"curva sem 10 Yr: {labels}")
    last = max(out["rows"])
    return f"{len(out['tenors'])} vértices, último {last}"


def ecb():
    from personalbb_worker.sources import ecb as src
    rates, _ = src.rates(["USD"], date.today() - timedelta(days=14))
    usd = rates.get("USD") or {}
    _require(len(usd) > 0, "sem EUR/USD em 14 dias")
    last = max(usd)
    return f"EUR/USD {usd[last]} em {last}"


def brapi():
    from personalbb_worker.sources import brapi as src
    q = src.quote("PETR4")
    _require(not q.get("stale") and isinstance(q.get("price"), (int, float)) and q["price"] > 0, "PETR4 sem preço")
    return f"PETR4 {q['price']}"


def fred():
    from personalbb_worker.sources import fred as src
    obs = [o for o in _fresh(src.series("DGS10", years=1), "FRED DGS10")["obs"] if o["value"] is not None]
    _require(len(obs) > 0, "DGS10 sem observações")
    return f"DGS10 {obs[-1]['value']} em {obs[-1]['date']}"


def sec():
    from personalbb_worker.sources import edgar
    edgar.load_tickers()
    hit = edgar.lookup("AAPL")
    _require(bool(hit) and int(hit.get("cik") or 0) == 320193, f"AAPL: {hit}")
    return "AAPL → CIK 320193"


def coinbase():
    from datetime import datetime, timezone
    from personalbb_worker.sources import crypto
    rows = crypto._coinbase("BTC-USD", datetime.now(timezone.utc) - timedelta(days=3))
    _require(len(rows) > 0, "Coinbase sem candles de BTC-USD em 3 dias")
    day, _o, _h, _l, close, _v = rows[0]
    _require(isinstance(close, (int, float)) and close > 0, f"candle: {rows[0]}")
    return f"BTC-USD {close} em {day}"


def kraken():
    from datetime import datetime, timezone
    from personalbb_worker.sources import kraken as src
    rows = src.candles("BTC-USD", datetime.now(timezone.utc) - timedelta(days=3))  # the route the fallback chain protects
    _require(len(rows) > 0, "Kraken sem candles de BTC-USD em 3 dias")
    day, _o, _h, _l, close, _v = rows[-1]
    _require(isinstance(close, (int, float)) and close > 0, f"candle: {rows[-1]}")
    return f"BTC-USD {close} em {day}"


def defillama():
    from personalbb_worker.sources import defillama as src
    hist = src.parse_history(src.fetch_total_history())
    _require(len(hist) > 365, f"histórico de TVL com só {len(hist)} pontos")
    day, tvl = hist[-1]
    _require(tvl > 0 and date.fromisoformat(day) >= date.today() - timedelta(days=4), f"último ponto: {day} {tvl}")
    return f"TVL US$ {tvl / 1e9:.1f} bi em {day}"


def altme():
    from personalbb_worker.sources import altme as src
    hist = src.parse(src.fetch(3))["history"]
    _require(len(hist) > 0, "índice Medo & Ganância sem pontos")
    day, value = hist[-1]
    _require(0 <= value <= 100 and date.fromisoformat(day) >= date.today() - timedelta(days=4), f"último ponto: {day} {value}")
    return f"Medo & Ganância {value} em {day}"


def worldbank():
    from personalbb_worker.sources import worldbank as src
    out = _fresh(src.series("NY.GDP.MKTP.KD.ZG.BRA", 10), "WDI PIB Brasil")
    obs = [o for o in out["obs"] if o["value"] is not None]
    _require(len(obs) > 5, f"PIB do Brasil com só {len(obs)} anos")
    return f"PIB Brasil {obs[-1]['value']:.1f}% em {obs[-1]['date'][:4]}"


def fiscaldata():
    from personalbb_worker.sources import fiscaldata as src
    out = _fresh(src.series("DEBT", 1), "FiscalData DEBT")
    obs = [o for o in out["obs"] if o["value"] is not None]
    _require(len(obs) > 0 and obs[-1]["value"] > 1000, "dívida pública sem observações plausíveis (US$ bi)")
    return f"dívida US$ {obs[-1]['value']:.0f} bi em {obs[-1]['date']}"


def _lazy(fn_name: str):
    """Late-import runner from personalbb_worker.canaries (worker package is only importable after _isolate())."""
    def _run():
        from personalbb_worker import canaries
        return getattr(canaries, fn_name)()
    _run.__name__ = fn_name
    return _run


CHECKS = [  # (id, label, environment variable that must be set, function)
    ("cvm_cad", "CVM cadastro", None, cvm_cadastro),
    ("cvm_ipe", "CVM IPE", None, cvm_ipe),
    ("bcb_sgs", "BCB SGS", None, bcb_sgs),
    ("bcb_ptax", "BCB Olinda PTAX", None, bcb_ptax),
    ("bcb_focus", "BCB Focus", None, bcb_focus),
    ("ibge", "IBGE calendário", None, ibge),
    ("b3_bdi", "B3 BDI", None, b3_bdi),
    ("ust", "US Treasury", None, us_treasury),
    ("ecb", "ECB", None, ecb),
    ("brapi", "brapi (PETR4)", None, brapi),
    ("fred", "FRED", "FRED_API_KEY", fred),
    ("sec", "SEC EDGAR", "SEC_USER_AGENT", sec),
    ("coinbase", "Coinbase (BTC-USD)", None, coinbase),
    ("kraken", "Kraken (BTC-USD)", None, kraken),
    ("defillama", "DefiLlama TVL", None, defillama),
    ("altme", "alternative.me Medo & Ganância", None, altme),
    ("worldbank", "Banco Mundial (PIB Brasil)", None, worldbank),
    ("fiscaldata", "US Treasury FiscalData", None, fiscaldata),
    # Fragile / unofficial / scraped and keyless canaries (DG-5)
    ("yahoo_qs", "Yahoo quoteSummary (EE/ANR)", None, _lazy("run_yahoo_qs")),
    ("yahoo_chart", "Yahoo chart (preços)", None, _lazy("run_yahoo_chart")),
    ("forexfactory", "ForexFactory calendário", None, _lazy("run_forexfactory")),
    ("tradingview_cal", "TradingView calendário", None, _lazy("run_tradingview_cal")),
    ("tradingview_scan", "TradingView screener", None, _lazy("run_tradingview_scan")),
    ("ice_futures", "ICE futuros (Brent)", None, _lazy("run_ice_futures")),
    ("sovereign_ratings", "Ratings soberanos (Wiki)", None, _lazy("run_sovereign_ratings")),
    ("etf_options", "Opções de ETFs (FXE)", None, _lazy("run_etf_options")),
    ("fxfeeds", "FX feeds (Swissquote)", None, _lazy("run_fxfeeds")),
    ("news_rss", "Notícias Brasil (RSS)", None, _lazy("run_news_rss")),
    ("world_news", "Imprensa internacional (RSS)", None, _lazy("run_world_news")),
    ("cboe", "Cboe futuros VX", None, _lazy("run_cboe")),
    ("finra", "FINRA short interest", None, _lazy("run_finra")),
    ("anbima", "ANBIMA debêntures", None, _lazy("run_anbima")),
    ("snd", "debentures.com.br (SND)", None, _lazy("run_snd")),
    ("cftc", "CFTC COT", None, _lazy("run_cftc")),
    ("dbnomics", "DBnomics", None, _lazy("run_dbnomics")),
    ("eurostat", "Eurostat", None, _lazy("run_eurostat")),
    ("oecd", "OCDE (SDMX)", None, _lazy("run_oecd")),
    ("bis", "BIS", None, _lazy("run_bis")),
    ("kalshi", "Kalshi", None, _lazy("run_kalshi")),
    ("polymarket", "Polymarket", None, _lazy("run_polymarket")),
    ("pmperps", "Polymarket Perps", None, _lazy("run_pmperps")),
    ("hyperliquid", "Hyperliquid", None, _lazy("run_hyperliquid")),
    ("adsblol", "adsb.lol", None, _lazy("run_adsblol")),
    ("wikipedia_gics", "Wikipedia GICS (S&P 500)", None, _lazy("run_wikipedia_gics")),
    ("bcb_site", "Calendário BC (FOMC)", None, _lazy("run_bcb_site")),
    ("nyfed", "NY Fed ACM term premia", None, _lazy("run_nyfed")),
    ("nefin", "NEFIN-USP fatores", None, _lazy("run_nefin")),
    ("jgb_boe", "MoF Japan (JGB)", None, _lazy("run_jgb_boe")),
    ("tesouro_transparente", "Tesouro Transparente", None, _lazy("run_tesouro_transparente")),
    ("ibge_sidra", "IBGE SIDRA (IPCA)", None, _lazy("run_ibge_sidra")),
    ("owid", "Our World in Data", None, _lazy("run_owid")),
    ("entsog", "ENTSOG gas flows", None, _lazy("run_entsog")),
    ("comtrade", "UN Comtrade", None, _lazy("run_comtrade")),
    ("energycharts", "energy-charts.info", None, _lazy("run_energycharts")),
    ("estatgas", "Eurostat (gás)", None, _lazy("run_estatgas")),
    ("imfweo", "FMI WEO DataMapper", None, _lazy("run_imfweo")),
    ("damodaran", "Damodaran CDS", None, _lazy("run_damodaran")),
    ("gscpi", "NY Fed GSCPI", None, _lazy("run_gscpi")),
    ("ofac", "OFAC Sanctions", None, _lazy("run_ofac")),
    ("ishares_ca", "iShares Canada (XIC)", None, _lazy("run_ishares_ca")),
    ("bidask", "Bid/Ask cabeçalho", None, _lazy("run_bidask")),
    ("gdelt", "GDELT DOC 2.0", None, _lazy("run_gdelt")),
    ("deribit", "Deribit (DVOL/futuros)", None, _lazy("run_deribit")),
    ("wikimedia", "Wikimedia Pageviews", None, _lazy("run_wikimedia")),
    ("stocktwits", "StockTwits", None, _lazy("run_stocktwits")),
    ("apewisdom", "ApeWisdom", None, _lazy("run_apewisdom")),
    ("carts", "Chicago Fed CARTS (arquivo do site)", None, _lazy("run_carts")),
    ("stone_ivs", "Stone Índice do Varejo (CSV do site)", None, _lazy("run_stone_ivs")),
    ("itunes_rss", "iTunes RSS (paradas de apps)", None, _lazy("run_itunes_rss")),
    ("play_details", "Google Play (página do app)", None, _lazy("run_play_details")),
    ("tranco", "Tranco (ranking de domínios)", None, _lazy("run_tranco")),
    ("atp_latest", "All the Places (latest.json)", None, _lazy("run_atp_latest")),
]


# ------------------------------------------------------------------ interpretable alerts

def classify(exc: BaseException) -> tuple[str, str]:
    """(category, likely cause) of a failed check, from the exception alone. SourceError carries the provider and, when
    it came from an HTTP answer, the status; an AssertionError is one of this file's shape checks (the call worked, the
    data did not look as expected); other parse errors mean the provider changed its format."""
    status = getattr(exc, "status", None)
    text = str(exc).lower()
    if isinstance(exc, AssertionError):
        if "stale" in text or "servindo cache" in text or "dados em cache" in text:
            return "stale", "a fonte respondeu com erro e o adaptador serviu cópia antiga (ou os dados pararam de ser atualizados)"
        return "shape", "a fonte respondeu, mas sem os dados esperados: série vazia, valor fora do intervalo ou publicação atrasada"
    if status in (401, 403) or "chave" in text and ("inválid" in text or "ausente" in text) or "unauthorized" in text:
        return "auth", "credencial ausente, inválida, sem permissão ou IP não autorizado"
    if status == 429 or "limite" in text or "too many requests" in text or "rate limit" in text:
        return "rate_limit", "limite de requisições do provedor atingido (ou breaker de 60 s aberto no cliente)"
    if status == 451 or "restricted location" in text:
        return "blocked", "bloqueio por região ou IP do runner de CI"
    if status in (404, 410):
        return "moved", "endereço mudou ou o recurso foi retirado do ar"
    if isinstance(status, int) and status >= 500:
        return "provider_down", "fonte fora do ar ou em manutenção (erro 5xx)"
    if "temporariamente indisponível" in text:
        return "provider_down", "breaker do cliente aberto depois de falhas seguidas da fonte"
    if "network error" in text or "timed out" in text or "timeout" in text or "certificate" in text or "ssl" in text:
        return "network", "falha de rede, DNS, certificado ou tempo esgotado até a fonte"
    if _is_source_error(exc):  # the provider answered (status < 500, no status) with something the adapter refused
        return "format", "a fonte respondeu, mas o adaptador recusou o conteúdo (formato mudou ou resposta de erro com HTTP 200)"
    if isinstance(exc, (KeyError, IndexError, TypeError, ValueError, AttributeError, ZeroDivisionError)):
        return "format", "o formato da resposta mudou (campo ausente ou de outro tipo)"
    return "unknown", "causa não classificada: veja o detalhe"


def _is_source_error(exc: BaseException) -> bool:
    """isinstance(exc, net.SourceError), imported late: the worker package is only importable after _isolate()."""
    from personalbb_worker.net import SourceError
    return isinstance(exc, SourceError)


def alert(check_id: str, label: str, detail: str, exc: BaseException) -> dict:
    """What failed, the likely cause, which fallback the app uses for that source and what that means for the user."""
    from personalbb_worker import sources_inventory as inv
    category, cause = classify(exc)
    sid = inv.CANARY_TO_ENTRY.get(check_id)
    entry = inv.INVENTORY.get(sid) if sid else None
    if entry:
        by_route: dict[str, list[str]] = {}
        for f in inv.automatic_fallbacks(sid):  # direct edges only: what the app itself tries after this source
            by_route.setdefault(f["route"], []).append(inv.INVENTORY[f["to"]]["name"])
        if by_route:
            fallback = ("contorno automático: " + "; ".join(f"{route}: {' → '.join(names)}" for route, names in by_route.items())
                        + f" ({entry['fallback_note']})")
        else:
            fallback = f"sem contorno automático ({entry['fallback_note']})"
        alts = [inv.INVENTORY[a]["name"] for a in inv.alternatives(sid)]
        if alts:
            fallback += " | alternativas manuais (não automáticas): " + ", ".join(alts)
        where = f"docs/sources.md, entrada '{sid}'"
    else:
        fallback, where = "sem entrada no inventário (sources_inventory.CANARY_TO_ENTRY)", "docs/sources.md"
    return {"source": sid, "category": category, "what": detail, "cause": cause, "fallback": fallback, "where": where,
            "text": f"{label}: FALHOU — {detail} | causa provável: {cause} | {fallback} | ver {where}"}


def run(only: set[str] | None = None, checks: list | None = None) -> list[dict]:
    from personalbb_worker import diag
    known = diag.secret_values()
    results = []
    for cid, label, needs, fn in (CHECKS if checks is None else checks):
        if only and cid not in only:
            continue
        if needs and not os.environ.get(f"PERSONALBB_TEST_{needs}"):
            results.append({"id": cid, "label": label, "status": "SKIP", "ms": 0,
                            "detail": f"PERSONALBB_TEST_{needs} não definido"})
            continue
        t0 = time.monotonic()
        exc = None
        try:
            status, detail = "OK", fn()
        except Exception as e:  # any failure is a finding, reported with its type, never with a secret
            exc = e
            status, detail = "FAIL", f"{type(e).__name__}: {e}"
            if not isinstance(e, AssertionError):
                tb = traceback.extract_tb(e.__traceback__)[-1]
                detail += f" ({Path(tb.filename).name}:{tb.lineno})"
        res = {"id": cid, "label": label, "status": status, "ms": round((time.monotonic() - t0) * 1000),
               "detail": diag.redact(str(detail), known)[:300]}
        if exc is not None:
            a = alert(cid, label, res["detail"], exc)
            res["alert"] = {**a, "text": diag.redact(a["text"], known)}
        results.append(res)
    return results


def table(results: list[dict]) -> str:
    w = max(len(r["label"]) for r in results)
    lines = [f"{'fonte':<{w}}  status  {'ms':>6}  detalhe"]
    lines += [f"{r['label']:<{w}}  {r['status']:<6}  {r['ms']:>6}  {r['detail']}" for r in results]
    return "\n".join(lines)


def alerts_text(results: list[dict]) -> str:
    return "\n".join(f"ALERTA {r['alert']['text']}" for r in results if r.get("alert"))


def markdown(results: list[dict]) -> str:
    rows = [f"| {r['label']} | {r['status']} | {r['ms']} | {r['detail'].replace('|', '/')} |" for r in results]
    out = "\n".join(["| fonte | status | ms | detalhe |", "|---|---|---:|---|", *rows]) + "\n"
    alerts = [r for r in results if r.get("alert")]
    if alerts:
        out += "\n## Alertas\n\n" + "".join(
            f"- **{r['label']}** — {r['alert']['what']}\n  - causa provável: {r['alert']['cause']}\n"
            f"  - {r['alert']['fallback']}\n  - ver {r['alert']['where']}\n" for r in alerts)
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="PersonalBB live-source canary")
    ap.add_argument("--only", help="comma-separated check ids: " + ",".join(c[0] for c in CHECKS))
    ap.add_argument("--markdown", help="also write the summary as a Markdown table to this file")
    args = ap.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):  # a cp1252 console must not crash on "→" in an alert
        try:
            stream.reconfigure(errors="replace")
        except (AttributeError, ValueError):
            pass
    only = {s.strip() for s in args.only.split(",")} if args.only else None
    tmp = _isolate()
    try:
        results = run(only)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    if not results:
        print("nenhuma verificação selecionada", file=sys.stderr)
        return 2
    print(table(results))
    if any(r.get("alert") for r in results):
        print("\n" + alerts_text(results))
    if args.markdown:
        Path(args.markdown).write_text(markdown(results), "utf-8")
    failed = [r["id"] for r in results if r["status"] == "FAIL"]
    passed = sum(r["status"] == "OK" for r in results)
    print(f"\n{passed} ok, {len(results) - passed - len(failed)} puladas, {len(failed)} falharam"
          + (f": {', '.join(failed)}" if failed else ""))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
