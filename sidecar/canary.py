"""Nightly canary: one small live call per public source, through the worker's own adapters, checking the parsed
shape. Catches a provider that changed its format or URL before a user meets a broken panel.

    python sidecar/canary.py [--only cvm_cad,bcb_sgs] [--markdown summary.md]

FRED runs only when FRED_API_KEY is set and SEC EDGAR only when SEC_USER_AGENT is set (both read from the process
environment); every other check needs no key. A brapi BRAPI_TOKEN, when present, is used by the adapter as usual.
State and downloads go to a throwaway directory, so nothing is served from a cache and the user's data is untouched.
Exit status: 0 when every check that ran passed, 1 otherwise. Error texts go through diag.redact with the value of
every configured secret, so the output is safe to publish in a CI log or an issue.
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
]


def run(only: set[str] | None = None) -> list[dict]:
    from personalbb_worker import diag
    known = diag.secret_values()
    results = []
    for cid, label, needs, fn in CHECKS:
        if only and cid not in only:
            continue
        if needs and not os.environ.get(needs):
            results.append({"id": cid, "label": label, "status": "SKIP", "ms": 0, "detail": f"{needs} não definido"})
            continue
        t0 = time.monotonic()
        try:
            status, detail = "OK", fn()
        except Exception as e:  # any failure is a finding, reported with its type, never with a secret
            status, detail = "FAIL", f"{type(e).__name__}: {e}"
            if not isinstance(e, AssertionError):
                tb = traceback.extract_tb(e.__traceback__)[-1]
                detail += f" ({Path(tb.filename).name}:{tb.lineno})"
        results.append({"id": cid, "label": label, "status": status, "ms": round((time.monotonic() - t0) * 1000),
                        "detail": diag.redact(str(detail), known)[:300]})
    return results


def table(results: list[dict]) -> str:
    w = max(len(r["label"]) for r in results)
    lines = [f"{'fonte':<{w}}  status  {'ms':>6}  detalhe"]
    lines += [f"{r['label']:<{w}}  {r['status']:<6}  {r['ms']:>6}  {r['detail']}" for r in results]
    return "\n".join(lines)


def markdown(results: list[dict]) -> str:
    rows = [f"| {r['label']} | {r['status']} | {r['ms']} | {r['detail'].replace('|', '/')} |" for r in results]
    return "\n".join(["| fonte | status | ms | detalhe |", "|---|---|---:|---|", *rows]) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="PersonalBB live-source canary")
    ap.add_argument("--only", help="comma-separated check ids: " + ",".join(c[0] for c in CHECKS))
    ap.add_argument("--markdown", help="also write the summary as a Markdown table to this file")
    args = ap.parse_args(argv)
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
    if args.markdown:
        Path(args.markdown).write_text(markdown(results), "utf-8")
    failed = [r["id"] for r in results if r["status"] == "FAIL"]
    passed = sum(r["status"] == "OK" for r in results)
    print(f"\n{passed} ok, {len(results) - passed - len(failed)} puladas, {len(failed)} falharam"
          + (f": {', '.join(failed)}" if failed else ""))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
