"""MGMT: who runs a company — executives, board, fiscal council, committees, pay and auditor.

  GET /api/mgmt/<ID>?year=

Brazil: CVM open data, Formulário de Referência (the zip HDS already caches, holders._fre_zip), checked 2026-11-25:
  administrador_membro_conselho_fiscal — directors (CA), statutory officers and fiscal council: name, profession, elected
      position, election / investiture / first-mandate dates, term, whether the controller elected them, meeting
      attendance and the professional background the company wrote;
  membro_comite — committee members;  remuneracao_total_orgao and remuneracao_maxima_minima_media — pay by body and year
      (bodies, never people: the form does not publish pay by name);  auditor;  responsavel — who signs the form;
      relacao_familiar — family relations between managers.
  Tax numbers (CPF) are never read into the answer; the birth date becomes an age.
Other markets: Yahoo quoteSummary assetProfile (companyOfficers: name, title, age, total pay of a fiscal year — unofficial,
personal use, executives only) and, for the US, the directors and officers that filed a Form 4 in the last two years
(sources/edgar_form4.py; needs SEC_USER_AGENT), which is where the directors come from. A person without filings in the
window is not listed there, and that is said. Nothing is inferred: no biography, tenure or pay that the source lacks."""

import json
import zipfile
from datetime import date

from . import config, holders, markets, store
from .net import SourceError

VERSION = 3
BODIES = (("board", ("conselho de administra",)), ("executive", ("diretoria",)), ("fiscal", ("conselho fiscal",)))
PAY_FIELDS = (("salary", "Salario"), ("benefits", "Beneficios_Diretos_Indiretos"), ("committees", "Participacoes_Comites"),
              ("other_fixed", "Outros_Valores_Fixos"), ("bonus", "Bonus"), ("profit_sharing", "Participacao_Resultados"),
              ("meetings", "Participacao_Reunioes"), ("other_variable", "Outros_Valores_Variaveis"), ("commissions", "Comissoes"),
              ("post_employment", "Pos_emprego"), ("termination", "Cessacao_Cargo"), ("shares", "Baseada_Acoes"))
FORM4_MONTHS = 24


def _s(r: dict, k: str) -> str | None:
    v = (r.get(k) or "").replace("\x07", "\n").strip()  # the form's line breaks arrive as BEL
    return v if v and v.lower() not in ("não aplicável", "nao aplicavel", "n/a", "-") else None


def _age(born: str | None, today: date) -> int | None:
    try:
        b = date.fromisoformat((born or "")[:10])
    except ValueError:
        return None
    n = today.year - b.year - ((today.month, today.day) < (b.month, b.day))
    return n if 15 < n < 110 else None


def title_case(name: str | None) -> str | None:
    """'MAGDA MARIA DE REGINA' -> 'Magda Maria de Regina' (the form is filled in capitals); mixed case stays."""
    if not name or name != name.upper():
        return name
    small = {"de", "da", "do", "das", "dos", "e"}
    return " ".join(w.lower() if w.lower() in small and i else w.capitalize() for i, w in enumerate(name.split()))


def position(r: dict) -> str | None:
    """'19 - Outros Diretores' + 'Diretora Executiva de Logística' -> the more specific of the two."""
    coded = _s(r, "Cargo_Eletivo_Ocupado")
    coded = coded.split(" - ", 1)[1] if coded and " - " in coded else coded
    extra = _s(r, "Complemento_Cargo_Eletivo_Ocupado") or _s(r, "Outro_Cargo_Funcao")
    if coded and extra and coded.lower().startswith("outros"):
        return extra
    return coded or extra


def bodies_of(text: str | None) -> list[str]:
    t = (text or "").lower()
    out = [k for k, needles in BODIES if any(n in t for n in needles)]
    return out or ["other"]


def person(r: dict, today: date) -> dict:
    return {"name": title_case(_s(r, "Nome")), "position": position(r), "other_role": _s(r, "Outro_Cargo_Funcao"),
            "bodies": bodies_of(r.get("Orgao_Administracao")), "body_text": _s(r, "Orgao_Administracao"), "profession": _s(r, "Profissao"),
            "age": _age(r.get("Data_Nascimento"), today), "elected": _s(r, "Data_Eleicao"), "took_office": _s(r, "Data_Posse"),
            "since": _s(r, "Data_Inicio_Primeiro_Mandato"), "term": _s(r, "Prazo_Mandato"),
            "by_controller": {"S": True, "N": False}.get((r.get("Eleito_Controlador") or "").strip().upper()),
            "mandates": holders._f(r.get("Numero_Mandatos_Consecutivos")), "attendance": holders._pct(r.get("Percentual_Participacao_Reunioes")),
            "bio": _s(r, "Experiencia_Profissional")}


def committee_row(r: dict, today: date) -> dict:
    kind = _s(r, "Tipo_Comite")
    name = _s(r, "Descricao_Outros_Comites")
    return {"committee": name if name and (not kind or kind.lower().startswith("outros")) else kind or name, "name": title_case(_s(r, "Nome")),
            "position": _s(r, "Descricao_Outro_Cargo_Ocupado") or _s(r, "Cargo_Ocupado"), "profession": _s(r, "Profissao"),
            "age": _age(r.get("Data_Nascimento"), today), "elected": _s(r, "Data_Eleicao"), "since": _s(r, "Data_Inicio_Primeiro_Mandato"),
            "term": _s(r, "Prazo_Mandato"), "other_role": _s(r, "Outro_Cargo_Funcao"),
            "attendance": holders._pct(r.get("Percentual_Participacao_Reunioes")), "bio": _s(r, "Experiencia_Profissional")}


def pay_rows(total: list[dict], spread: list[dict], received: str | None = None) -> list[dict]:
    """One row per body and fiscal year: total and its parts, plus the highest / lowest / average individual pay.
    A fiscal year that had not ended when the form was filed is the company's own forecast."""
    f = holders._f
    extra = {((r.get("Data_Fim_Exercicio_Social") or "")[:10], (r.get("Orgao_Administracao") or "").strip()): r for r in spread}
    out = []
    for r in total:
        key = ((r.get("Data_Fim_Exercicio_Social") or "")[:10], (r.get("Orgao_Administracao") or "").strip())
        x = extra.get(key, {})
        out.append({"year_end": key[0] or None, "body": key[1] or None, "bodies": bodies_of(key[1]), "members": f(r.get("Numero_Membros")),
                    "paid_members": f(r.get("Numero_Membros_Remunerados")), "total": f(r.get("Total_Remuneracao_Orgao")),
                    "forecast": bool(received and key[0] > received[:10]), "company_total": f(r.get("Total_Remuneracao")), **{k: f(r.get(c)) for k, c in PAY_FIELDS},
                    "highest": f(x.get("Valor_Maior_Remuneracao")), "lowest": f(x.get("Valor_Menor_Remuneracao")),
                    "average": f(x.get("Valor_Medio_Remuneracao")), "note": _s(r, "Observacao") or _s(x, "Observacao")})
    return sorted(out, key=lambda r: (r["year_end"] or "", r["body"] or ""), reverse=True)


def parse_fre(z: zipfile.ZipFile, year: int, cnpj: str, today: date) -> dict | None:
    """One company's management tables of the year's zip; None when it has no FRE there."""
    names = set(z.namelist())

    def rows(table: str, key: str = "CNPJ_Companhia") -> list[dict]:
        member = f"fre_cia_aberta_{table}_{year}.csv" if table else f"fre_cia_aberta_{year}.csv"
        if member not in names:
            return []
        with z.open(member) as fh:
            rs = [r for r in holders._reader(fh) if (r.get(key) or "").strip() == cnpj]
        if not table or not rs:
            return rs
        v = max(int(r.get("Versao") or 0) for r in rs)
        return [r for r in rs if int(r.get("Versao") or 0) == v]

    people = rows("administrador_membro_conselho_fiscal")
    if not people:
        return None
    version, doc_id = int(people[0].get("Versao") or 0), (people[0].get("ID_Documento") or "").strip()
    filed = next((r for r in rows("", "CNPJ_CIA") if (r.get("ID_DOC") or "").strip() == doc_id), {})
    auditors = [{"name": _s(r, "Auditor"), "from": _s(r, "Data_Inicio_Prestacao_Servico") or _s(r, "Data_Inicio_Contratacao"),
                 "until": _s(r, "Data_Fim_Contratacao"), "service": _s(r, "Servico_Contratado"), "fees": _s(r, "Remuneracao_Auditor"),
                 "change_reason": _s(r, "Justificativa_Substituicao")} for r in rows("auditor")]
    family = [{"manager": title_case(_s(r, "Nome_Administrador")), "relation": _s(r, "Tipo_Parentesco") or _s(r, "Tipo_Relacao"),
               "person": title_case(_s(r, "Nome_Pessoa_Relacionada")), "role": _s(r, "Cargo_Pessoa_Relacionada"),
               "note": _s(r, "Observacao")} for r in rows("relacao_familiar")]
    return {"year": year, "version": version, "doc_id": doc_id, "received": filed.get("DT_RECEB"), "link": filed.get("LINK_DOC"),
            "company_name": (people[0].get("Nome_Companhia") or "").strip(), "people": [person(r, today) for r in people],
            "committees": [committee_row(r, today) for r in rows("membro_comite")],
            "pay": pay_rows(rows("remuneracao_total_orgao"), rows("remuneracao_maxima_minima_media"), filed.get("DT_RECEB")), "auditors": auditors,
            "family": [x for x in family if x["person"]],
            "signers": [{"name": title_case(_s(r, "Nome_Responsavel")), "position": _s(r, "Cargo_Responsavel")} for r in rows("responsavel")]}


def br(ticker: str, year: int | None = None) -> dict:
    sec = holders._security(ticker)
    cnpj, today = sec["cnpj"].strip(), date.today()
    years = [year] if year else [today.year, today.year - 1, today.year - 2]
    errors = []
    for y in years:
        try:
            path, meta = holders._fre_zip(y)
        except SourceError as e:
            errors.append(f"{y}: {e}")
            continue
        key = f"mgmt:{VERSION}:{cnpj}:{y}"
        hit = store.kv_get(key)
        doc = json.loads(hit) if hit else None
        if not doc or doc["fetched_at"] != meta["fetched_at"]:
            with zipfile.ZipFile(path) as z:
                doc = {"fetched_at": meta["fetched_at"], "data": parse_fre(z, y, cnpj, today)}
            store.kv_set(key, json.dumps(doc, ensure_ascii=False))
        if doc["data"]:
            return {"ticker": ticker, "market": "BR", "name": sec.get("name") or doc["data"]["company_name"], "currency": "BRL", **doc["data"],
                    "missing": ["Remuneração por pessoa: a CVM publica só por órgão. / Pay by person: CVM publishes it by body only."],
                    "errors": errors, "source": "CVM — Formulário de Referência (dados abertos)", "url": doc["data"]["link"],
                    "ingested_at": meta["fetched_at"], "as_of": doc["data"]["received"], "stale": bool(meta.get("stale"))}
    yrs = ", ".join(map(str, years))
    det = f" ({'; '.join(str(e).partition(' / ')[0] for e in errors)})" if errors else ""
    raise LookupError(f"{ticker}: nenhum Formulário de Referência com administradores em {yrs}{det} / {ticker}: no Reference Form with management in {yrs}{det}")


# ------------------------------------------------------------------ other markets

def yahoo_officers(profile: dict) -> list[dict]:
    raw = lambda v: v.get("raw") if isinstance(v, dict) else v
    out = []
    for o in profile.get("companyOfficers") or []:
        if o.get("name"):
            out.append({"name": " ".join(o["name"].split()), "position": o.get("title"), "bodies": ["executive"], "age": o.get("age"),
                        "pay_total": raw(o.get("totalPay")), "pay_year": o.get("fiscalYear"), "basis": "yahoo"})
    return out


def form4_people(rows: list[dict]) -> list[dict]:
    """Reporting persons of Form 4 filings: the newest filing of each gives the role it states."""
    by: dict[str, dict] = {}
    for r in sorted(rows, key=lambda r: r.get("filing_date") or "", reverse=True):
        key = r.get("owner_cik") or r.get("name")
        if not key or r.get("role_group") not in ("officer", "board"):
            continue
        p = by.setdefault(key, {"name": title_case(r["name"]), "position": r.get("role"), "bodies": [], "last_filing": r.get("filing_date"),
                                "link": r.get("link"), "shares_after": None, "security": None, "filings": set(), "basis": "form4"})
        role = (r.get("role") or "").lower()
        for k, on in (("board", "director" in role.split(";")[-1] or r["role_group"] == "board"), ("executive", r["role_group"] == "officer")):
            if on and k not in p["bodies"]:
                p["bodies"].append(k)
        p["filings"].add(r.get("accession"))
        if p["shares_after"] is None and not r.get("derivative") and r.get("shares_after") is not None and r.get("direct") == "D":
            p["shares_after"], p["security"] = r["shares_after"], r.get("security_type")
    return [{**p, "filings": len(p["filings"])} for p in sorted(by.values(), key=lambda p: ("board" not in p["bodies"], p["name"] or ""))]


def other(r) -> dict:
    from . import eeg
    from .sources import yahoo
    errors, missing, people, out = [], [], [], {}
    ingested, stale, sources = None, False, []
    try:
        sym = eeg.yahoo_symbol(r.id)[0]
        res, ingested, stale = yahoo.summary_cached(sym, ("assetProfile",))
        prof = res.get("assetProfile") or {}
        people = yahoo_officers(prof)
        out = {"website": prof.get("website"), "ir_website": prof.get("irWebsite"), "employees": prof.get("fullTimeEmployees"),
               "city": prof.get("city"), "country": prof.get("country"),
               "governance": {k: prof.get(k) for k in ("auditRisk", "boardRisk", "compensationRisk", "shareHolderRightsRisk", "overallRisk") if prof.get(k)}}
        sources.append(yahoo.LABEL)
    except (SourceError, LookupError, ValueError, OSError) as e:
        errors.append(f"Yahoo: {e}")
    board: list[dict] = []
    if r.market == "US":
        from .sources import edgar_form4
        try:
            f4 = edgar_form4.transactions(r.symbol, FORM4_MONTHS)
            board = form4_people(f4["transactions"])
            errors += list(f4.get("notes") or [])
            sources.append("SEC Form 4")
            missing.append(f"Conselheiros e diretores vêm dos Form 4 dos últimos {FORM4_MONTHS} meses: quem não negociou não aparece. / "
                           f"Directors and officers come from the Form 4 filings of the last {FORM4_MONTHS} months: whoever did not file is not listed.")
        except (SourceError, LookupError, ValueError) as e:
            errors.append(f"SEC Form 4: {e}")
            missing.append("Conselho: precisa de SEC_USER_AGENT em SOURCES (Form 4). / Board: needs SEC_USER_AGENT in SOURCES (Form 4).")
    else:
        missing.append("Conselho: sem fonte gratuita para este mercado. / Board: no free source for this market.")
    if not people and not board:
        raise LookupError(f"{r.id}: sem dados de administração ({'; '.join(str(e) for e in errors) or '—'}) / {r.id}: no management data")
    missing.append("Biografias e mandatos: sem fonte gratuita fora do Brasil. / Biographies and terms: no free source outside Brazil.")
    cur = "USD" if r.market == "US" else None
    return {"ticker": r.id, "market": r.market, "name": None, "currency": cur, "people": people, "filers": board, "committees": [], "pay": [],
            "auditors": [], "family": [], "signers": [], **out, "missing": missing, "errors": errors, "source": " · ".join(sources),
            "url": f"https://finance.yahoo.com/quote/{r.symbol}/profile", "ingested_at": ingested, "as_of": None, "stale": stale}


def h_mgmt(q, ticker):
    """MGMT: executives, board, fiscal council, committees, pay by body and auditor (CVM Reference Form for B3; Yahoo and SEC
    Form 4 elsewhere). q: year= of the form (B3)."""
    t = ticker.upper()
    r = markets.route(t)
    if config.MODE == "fixtures":
        raise LookupError("modo fixtures não tem dados de administração / fixtures mode has no management data")
    if r is not None:
        if r.market not in ("US", "YF"):
            raise LookupError(f"{t}: MGMT cobre empresas / {t}: MGMT covers companies")
        return other(r)
    return br(t, int(q["year"]) if (q.get("year") or "").isdigit() else None)


ROUTES_GET = [(r"^/api/mgmt/([A-Za-z0-9._\-]+)$", h_mgmt)]
