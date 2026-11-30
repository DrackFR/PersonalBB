"""HDS: shareholders of a company.

Brazil — CVM open data, Formulário de Referência (FRE, item 15 "controle e grupo econômico"),
dados.cvm.gov.br/dados/CIA_ABERTA/DOC/FRE/DADOS/fre_cia_aberta_<ano>.zip (ODbL), cached like the
other CVM zips (net.cached_file). Tables used:
  * posicao_acionaria — controllers and holders of 5%+ of a class, with ON/PN/total quantity and %
    of each, controller flag, shareholder agreement, foreign resident and the date of the holder's
    last change; ID_Acionista_Relacionado links the chain of indirect holders (holders of a holder);
  * distribuicao_capital — shares in free float (ações em circulação) by class and the number of
    individual / corporate / institutional shareholders;
  * capital_social — issued (paid-in) ON/PN/total shares;
  * fre_cia_aberta_<ano>.csv — every delivered version with its CVM receipt date (DT_RECEB).
The open-data tables carry only the latest version of each year's FRE; the panel shows that
version, its receipt date and the reference year (point-in-time: what CVM had received by then).
brapi first (user decision 2026-11-29): the latest structure comes from brapi v2 /stocks/shareholders (the same FRE
item 15, read by brapi, with holders of holders and the ultimate controllers; company.br_shareholders maps it to these
rows) and the CVM open data answer above when brapi fails. A year on the line (point in time: that year's FRE) is
CVM only.

United States — SEC EDGAR Schedule 13D / 13G (beneficial owners of more than 5% of a class).
Since Dec 2024 these are filed as structured XML (primary_doc.xml) and listed in the issuer's
own submissions; the latest filing of each reporting person is shown with its percent of class,
shares and event date. These are only the 5%+ owners; the full institutional list (every manager over
US$100M, from the SEC's free quarterly Form 13F data sets) is HDSI (thirteenf.py, /api/13f/holders).
Older free-text 13D/G filings are listed as links only (not parsed).

Routes are exposed via ROUTES_GET for app.py to mount.
"""

import csv
import io
import json
import re
import xml.etree.ElementTree as ET
import zipfile
from datetime import date, datetime, timedelta

from . import config, markets, store
from .net import SourceError, cached_file, now_iso

CVM = "CVM"
FRE_URL = "https://dados.cvm.gov.br/dados/CIA_ABERTA/DOC/FRE/DADOS/fre_cia_aberta_{y}.zip"
DAY = 86400
_TICKER = re.compile(r"^[A-Z0-9]{4}[0-9]{1,2}[A-Z]?$")


# ------------------------------------------------------------------ helpers (pure)

def _f(v) -> float | None:
    try:
        return float(str(v).strip()) if v not in (None, "") else None
    except ValueError:
        return None


def _pct(v) -> float | None:
    x = _f(v)
    return x / 100 if x is not None else None


def share_class(ticker: str) -> str | None:
    m = re.match(r"^[A-Z0-9]{4}(\d{1,2})", ticker.upper())
    if not m:
        return None
    n = int(m.group(1))
    return "ON" if n == 3 else "PN" if n in (4, 5, 6, 7, 8) else "UNIT" if n == 11 else None


def _kind(name: str) -> str:
    n = (name or "").strip().lower()
    if n.startswith("ações tesouraria") or n.startswith("acoes tesouraria"):
        return "treasury"
    if n == "outros":
        return "others"
    return "holder"


def holder_tree(rows: list[dict]) -> list[dict]:
    """FRE posicao_acionaria rows -> flat list in tree order (DFS) with depth and parent.

    Siblings: largest total % first; "Outros" and "Ações Tesouraria" last."""
    nodes = []
    for r in rows:
        name = (r.get("Acionista") or "").strip()
        nodes.append({
            "id": (r.get("ID_Acionista") or "").strip(), "parent": (r.get("ID_Acionista_Relacionado") or "").strip() or None,
            "name": name, "kind": _kind(name), "person": (r.get("Tipo_Pessoa_Acionista") or "").strip() or None,
            "on_qty": _f(r.get("Quantidade_Acao_Ordinaria_Circulacao")), "on_pct": _pct(r.get("Percentual_Acao_Ordinaria_Circulacao")),
            "pn_qty": _f(r.get("Quantidade_Acao_Preferencial_Circulacao")), "pn_pct": _pct(r.get("Percentual_Acao_Preferencial_Circulacao")),
            "total_qty": _f(r.get("Quantidade_Total_Acoes_Circulacao")), "total_pct": _pct(r.get("Percentual_Total_Acoes_Circulacao")),
            "controller": (r.get("Acionista_Controlador") or "").strip().upper() == "S",
            "agreement": (r.get("Participante_Acordo_Acionistas") or "").strip().upper() == "S",
            "foreign": (r.get("Residente_Exterior") or "").strip().upper() == "S",
            "nationality": (r.get("Nacionalidade") or "").strip() or None,
            "updated": (r.get("Data_Ultima_Alteracao") or "").strip() or None,
        })
    ids = {n["id"] for n in nodes}
    kids: dict[str | None, list] = {}
    for n in nodes:
        kids.setdefault(n["parent"] if n["parent"] in ids else None, []).append(n)
    order = {"holder": 0, "others": 1, "treasury": 2}
    out: list[dict] = []

    def walk(parent, depth, seen):
        for n in sorted(kids.get(parent, []), key=lambda n: (order[n["kind"]], -(n["total_pct"] or 0), n["name"])):
            if n["id"] in seen:  # defensive: a malformed cycle must not loop forever
                continue
            n["depth"] = depth
            n["children"] = len(kids.get(n["id"], []))
            out.append(n)
            walk(n["id"], depth + 1, seen | {n["id"]})

    walk(None, 0, frozenset())
    return out


def summarize(tree: list[dict], dist: dict | None, capital: dict | None) -> dict:
    top = [n for n in tree if n["depth"] == 0]
    ctrl = [n for n in top if n["controller"]]
    s = lambda xs, k: sum(n[k] for n in xs if n[k] is not None) if any(n[k] is not None for n in xs) else None
    treasury = next((n for n in top if n["kind"] == "treasury"), None)
    out = {"holders": sum(1 for n in top if n["kind"] == "holder"), "controllers": len(ctrl),
           "controllers_on_pct": s(ctrl, "on_pct"), "controllers_pn_pct": s(ctrl, "pn_pct"), "controllers_total_pct": s(ctrl, "total_pct"),
           "treasury_total_qty": treasury and treasury["total_qty"], "treasury_total_pct": treasury and treasury["total_pct"]}
    if dist:
        out["free_float"] = {
            "on_qty": _f(dist.get("Quantidade_Acoes_Ordinarias_Circulacao")), "on_pct": _pct(dist.get("Percentual_Acoes_Ordinarias_Circulacao")),
            "pn_qty": _f(dist.get("Quantidade_Acoes_Preferenciais_Circulacao")), "pn_pct": _pct(dist.get("Percentual_Acoes_Preferenciais_Circulacao")),
            "total_qty": _f(dist.get("Quantidade_Total_Acoes_Circulacao")), "total_pct": _pct(dist.get("Percentual_Total_Acoes_Circulacao")),
            "holders_pf": _f(dist.get("Quantidade_Acionistas_PF")), "holders_pj": _f(dist.get("Quantidade_Acionistas_PJ")),
            "holders_institutional": _f(dist.get("Quantidade_Acionistas_Investidores_Institucionais")),
            "last_meeting": (dist.get("Data_Ultima_Assembleia") or "").strip() or None}
    if capital:
        out["capital"] = {"type": capital.get("Tipo_Capital"), "on": _f(capital.get("Quantidade_Acoes_Ordinarias")),
                          "pn": _f(capital.get("Quantidade_Acoes_Preferenciais")), "total": _f(capital.get("Quantidade_Total_Acoes")),
                          "approved": (capital.get("Data_Autorizacao_Aprovacao") or "").strip() or None}
    return out


# ------------------------------------------------------------------ Brazil (CVM FRE)

def _reader(fh):
    return csv.DictReader(io.TextIOWrapper(fh, encoding="latin-1", newline=""), delimiter=";")


def _fre_zip(year: int):
    ttl = DAY if year >= date.today().year - 1 else 30 * DAY
    return cached_file(FRE_URL.format(y=year), CVM, f"fre_cia_aberta_{year}.zip", ttl)


def parse_fre(z: zipfile.ZipFile, year: int, cnpj: str) -> dict | None:
    """One company's FRE tables from an open-data zip; None when the company has no FRE that year."""
    names = set(z.namelist())

    def rows(table: str, key: str = "CNPJ_Companhia") -> list[dict]:
        member = f"fre_cia_aberta_{table}_{year}.csv" if table else f"fre_cia_aberta_{year}.csv"
        if member not in names:
            return []
        with z.open(member) as fh:
            return [r for r in _reader(fh) if (r.get(key) or "").strip() == cnpj]

    pos = rows("posicao_acionaria")
    if not pos:
        return None
    version = max(int(r.get("Versao") or 0) for r in pos)
    pos = [r for r in pos if int(r.get("Versao") or 0) == version]
    doc_id = (pos[0].get("ID_Documento") or "").strip()
    latest = lambda rs: [r for r in rs if int(r.get("Versao") or 0) == max(int(x.get("Versao") or 0) for x in rs)] if rs else []
    dist = (latest(rows("distribuicao_capital")) or [None])[0]
    caps = latest(rows("capital_social"))
    capital = next((c for c in caps if (c.get("Tipo_Capital") or "").strip() == "Capital Integralizado"), caps[0] if caps else None)
    versions = sorted(({"version": int(r.get("VERSAO") or 0), "received": r.get("DT_RECEB"), "doc_id": (r.get("ID_DOC") or "").strip(),
                        "link": r.get("LINK_DOC"), "dt_refer": r.get("DT_REFER")} for r in rows("", "CNPJ_CIA")),
                      key=lambda v: v["version"])
    used = next((v for v in versions if v["doc_id"] == doc_id), None) or next((v for v in versions if v["version"] == version), None)
    tree = holder_tree(pos)
    return {"year": year, "dt_refer": (pos[0].get("Data_Referencia") or "").strip() or (used or {}).get("dt_refer"),
            "version": version, "doc_id": doc_id, "received": (used or {}).get("received"), "link": (used or {}).get("link"),
            "versions": versions, "company_name": (pos[0].get("Nome_Companhia") or "").strip(),
            "rows": tree, "summary": summarize(tree, dist, capital)}


def _security(ticker: str) -> dict:
    sec = store.one("SELECT ticker, name, cnpj, cd_cvm FROM security WHERE ticker=?", (ticker,))
    if not sec and config.MODE != "fixtures":
        from .sources import cvm
        cvm.load_tickers()
        sec = store.one("SELECT ticker, name, cnpj, cd_cvm FROM security WHERE ticker=?", (ticker,))
    if not sec or not sec.get("cnpj"):
        raise LookupError(f"{ticker}: sem CNPJ no cadastro CVM (não é companhia aberta brasileira ou cadastro indisponível) / {ticker}: no CNPJ in the CVM registry (not a Brazilian listed company or registry unavailable)")
    return sec


def br_holders(ticker: str, year: int | None = None) -> dict:
    sec = _security(ticker)
    cnpj = sec["cnpj"].strip()
    years = [year] if year else [date.today().year, date.today().year - 1, date.today().year - 2]
    errors = []
    for y in years:
        try:
            path, meta = _fre_zip(y)
        except SourceError as e:
            errors.append(f"{y}: {e}")
            continue
        key = f"hds:{cnpj}:{y}"
        hit = store.kv_get(key)
        if hit and json.loads(hit)["fetched_at"] == meta["fetched_at"]:
            res = json.loads(hit)["data"]
        else:
            with zipfile.ZipFile(path) as z:
                res = parse_fre(z, y, cnpj)
            store.kv_set(key, json.dumps({"fetched_at": meta["fetched_at"], "data": res}, ensure_ascii=False))
        if res:
            cls = share_class(ticker)
            notes = ["Posição acionária do Formulário de Referência (item 15): controladores e titulares de 5% ou mais de "
                     "uma espécie/classe; 'Outros' = demais acionistas. Percentuais sobre as ações em circulação de cada espécie.",
                     "Os dados abertos da CVM trazem só a versão mais recente do FRE de cada ano; a data de cada acionista é a "
                     "da última alteração informada."]
            if res["summary"].get("free_float"):
                notes.append("Free float (ações em circulação) conforme o item 15.3 do FRE, não a definição da B3 para índices.")
            return {"ticker": ticker, "market": "BR", "name": sec.get("name") or res["company_name"], "cnpj": cnpj,
                    "share_class": cls, "source": "CVM — Formulário de Referência (dados abertos)", "ingested_at": meta["fetched_at"],
                    "stale": bool(meta.get("stale")), **res, "notes": notes, "errors": errors}
    det_pt = "; ".join(str(x).partition(" / ")[0] for x in errors)
    det_en = "; ".join(str(x).partition(" / ")[2] or str(x) for x in errors)
    yrs = ", ".join(map(str, years))
    raise LookupError(f"{ticker}: nenhum Formulário de Referência com posição acionária em {yrs}"
                      + (f" ({det_pt})" if errors else "")
                      + f" / {ticker}: no Reference Form with shareholding data in {yrs}"
                      + (f" ({det_en})" if errors else ""))


# ------------------------------------------------------------------ United States (Schedule 13D/13G)

STRUCTURED = ("SCHEDULE 13G", "SCHEDULE 13G/A", "SCHEDULE 13D", "SCHEDULE 13D/A")
LEGACY = ("SC 13G", "SC 13G/A", "SC 13D", "SC 13D/A")
MAX_DOCS = 30
LOOKBACK_DAYS = 3 * 365


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _text(el, name: str) -> str | None:
    for x in el.iter():
        if _local(x.tag) == name and x.text and x.text.strip():
            return x.text.strip()
    return None


def _us_date(s: str | None) -> str | None:
    try:
        return datetime.strptime(s.strip(), "%m/%d/%Y").date().isoformat() if s else None
    except ValueError:
        return s


def parse_schedule(xml: bytes) -> dict:
    """Structured Schedule 13D/13G primary_doc.xml -> form, class, event date and reporting persons."""
    root = ET.fromstring(xml)
    persons = []
    for el in root.iter():
        tag = _local(el.tag)
        if tag == "coverPageHeaderReportingPersonDetails":       # 13G
            shares, pct = _text(el, "reportingPersonBeneficiallyOwnedAggregateNumberOfShares"), _text(el, "classPercent")
        elif tag == "reportingPersonInfo":                        # 13D
            shares, pct = _text(el, "aggregateAmountOwned"), _text(el, "percentOfClass")
        else:
            continue
        persons.append({"name": _text(el, "reportingPersonName"), "shares": _f(shares), "pct": _pct(pct),
                        "type": _text(el, "typeOfReportingPerson")})
    return {"form": _text(root, "submissionType"), "class": _text(root, "securitiesClassTitle"),
            "event_date": _us_date(_text(root, "eventDateRequiresFilingThisStatement") or _text(root, "dateOfEvent")),
            "persons": [p for p in persons if p["name"]]}


def _norm(name: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", name.upper().replace(",", " ").replace(".", " ")
                  .replace(" INC", "").replace(" LLC", "").replace(" CORP", ""))


def latest_by_person(filings: list[dict]) -> list[dict]:
    """filings: [{filed, accession, form, link, parsed}] newest first -> one row per reporting person."""
    seen: dict[str, dict] = {}
    for f in sorted(filings, key=lambda f: (f["filed"], f["parsed"].get("event_date") or ""), reverse=True):
        p = f["parsed"]
        joint = len(p["persons"])
        for person in p["persons"]:
            k = _norm(person["name"])
            if k in seen:
                continue
            seen[k] = {"name": person["name"], "shares": person["shares"], "pct": person["pct"], "type": person["type"],
                       "form": p.get("form") or f["form"], "event_date": p.get("event_date"), "filed": f["filed"],
                       "class": p.get("class"), "link": f["link"], "accession": f["accession"], "joint": joint,
                       "above_5": person["pct"] is not None and person["pct"] >= 0.05}
    return sorted(seen.values(), key=lambda r: (not r["above_5"], -(r["pct"] or 0), r["name"]))


def us_holders(r) -> dict:
    from .sources import edgar
    row = edgar.lookup(r.symbol)
    if not row:
        raise LookupError(f"{r.id}: não encontrado na lista de tickers da SEC (defina SEC_USER_AGENT em SOURCES) / {r.id}: not found in the SEC ticker list (set SEC_USER_AGENT in SOURCES)")
    cik = int(row["cik"])
    subs, meta = edgar.submissions(cik)
    rec = (subs.get("filings") or {}).get("recent") or {}
    since = (date.today() - timedelta(days=LOOKBACK_DAYS)).isoformat()
    structured, legacy = [], []
    for i, form in enumerate(rec.get("form") or []):
        filed = rec["filingDate"][i]
        if filed < since:
            continue
        acc = rec["accessionNumber"][i]
        base = f"https://www.sec.gov/Archives/edgar/data/{cik}/{acc.replace('-', '')}"
        if form in STRUCTURED:
            structured.append({"filed": filed, "accession": acc, "form": form, "url": f"{base}/primary_doc.xml",
                               "link": f"{base}/{rec['primaryDocument'][i]}" if rec["primaryDocument"][i] else base})
        elif form in LEGACY:
            legacy.append({"filed": filed, "form": form, "link": f"{base}/{rec['primaryDocument'][i]}"})
    structured.sort(key=lambda f: f["filed"], reverse=True)
    parsed, errors = [], []
    for f in structured[:MAX_DOCS]:
        try:  # filings never change once accepted: cache for good
            path, _ = cached_file(f["url"], edgar.SOURCE, f"sched13_{f['accession']}.xml", 3650 * DAY, headers=edgar._headers())
            parsed.append({**f, "parsed": parse_schedule(path.read_bytes())})
        except (SourceError, ET.ParseError) as e:
            errors.append(f"{f['accession']}: {e}")
    rows = latest_by_person(parsed)
    notes = ["SEC Schedule 13D/13G: só beneficiários com mais de 5% de uma classe (13D = ativista/controle; 13G = passivo). "
             "A lista completa de institucionais (formulário 13F, trimestral) está na função HDSI.",
             "Cada linha é o último 13D/13G do declarante nos últimos 3 anos; % e ações na data do evento, não hoje. "
             "Declarações conjuntas repetem as mesmas ações em cada pessoa — não some as linhas."]
    if len(structured) > MAX_DOCS:
        notes.append(f"Lidos os {MAX_DOCS} documentos mais recentes de {len(structured)}.")
    if legacy:
        notes.append(f"{len(legacy)} documento(s) 13D/13G anteriores a dez/2024 em texto livre não foram lidos (links abaixo).")
    return {"ticker": r.id, "market": "US", "name": subs.get("name") or row.get("name"), "cik": cik,
            "source": "SEC EDGAR — Schedule 13D/13G", "ingested_at": meta["fetched_at"], "stale": bool(meta.get("stale")),
            "as_of": max((x["filed"] for x in rows), default=None), "rows": rows, "legacy": legacy[:10],
            "filings_read": len(parsed), "notes": notes, "errors": errors}


# ------------------------------------------------------------------ entry + routes

def holders(ticker: str, year: int | None = None) -> dict:
    t = ticker.upper()
    if r := markets.route(t):
        if r.market != "US":
            raise ValueError(f"{t}: HDS cobre ações brasileiras e americanas (ex.: PETR4, AAPL US) / {t}: HDS covers Brazilian and US stocks (e.g. PETR4, AAPL US)")
        return us_holders(r)
    if not _TICKER.match(t):
        raise ValueError(f"{t}: ticker inválido (ex.: PETR4, AAPL US) / {t}: invalid ticker (e.g. PETR4, AAPL US)")
    if year:
        return br_holders(t, year)
    from . import brapifirst, company  # lazy: company imports this module lazily too
    return brapifirst.prefer(lambda: company.br_shareholders(t), lambda: br_holders(t, None), what=f"{t} acionistas",
                             usable=lambda d: bool(d.get("rows")))


def h_holders(q, ticker):
    year = int(q["year"]) if (q.get("year") or "").isdigit() else None
    return {**holders(ticker, year), "generated_at": now_iso()}


ROUTES_GET = [
    (r"^/api/holders/([A-Za-z0-9.\-]+)$", h_holders),
]
