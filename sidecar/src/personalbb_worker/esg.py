"""ESG: what a company itself reports, from free sources. No third-party ESG score: MSCI, Sustainalytics, ISS and S&P
ratings are paid, and no score is made up here.

GET /api/esg/<ticker>
  B3     CVM Formulário de Referência (dados abertos, ODbL; the zip HDS and MGMT cache): self-declared gender, race and
         disability of the board, fiscal council and officers, and of employees by leadership position, age and region;
         presence in B3's sustainability and governance indexes (ISE, ICO2, IGC, Novo Mercado, ITAG); emissions of the
         assets Climate TRACE links to the company.
  Others EPA GHGRP facility emissions under the company as parent (US only) and Climate TRACE assets.
Shares are computed over the people who answered (those without an answer are counted apart), so they are marked as
computed. Companies report on their own basis and may leave tables blank."""

import json
import zipfile
from datetime import date

from . import co2, config, emissions, holders, members, secmaster, store
from .net import SourceError, now_iso
from .sources import energyfeeds as feeds
from .sources import ghgrp

VERSION = 1
INDEXES = ("ISEE", "ICO2", "IGCX", "IGNM", "ITAG")
GENDER = (("female", "Quantidade_Feminino"), ("male", "Quantidade_Masculino"), ("nonbinary", "Quantidade_Nao_Binario"),
          ("other", "Quantidade_Outros"), ("no_answer", "Quantidade_Sem_Resposta"))
RACE = (("white", "Quantidade_Branco"), ("black", "Quantidade_Preto"), ("brown", "Quantidade_Pardo"), ("asian", "Quantidade_Amarelo"),
        ("indigenous", "Quantidade_Indigena"), ("other", "Quantidade_Outros"), ("no_answer", "Quantidade_Sem_Resposta"))
PCD = (("pcd", "Quantidade_PCD"), ("not_pcd", "Quantidade_Nao_PCD"), ("no_answer", "Quantidade_Sem_Resposta"))
AGE = (("under30", "Quantidade_Ate30Anos"), ("from30to50", "Quantidade_30a50Anos"), ("over50", "Quantidade_Acima50Anos"))
# table -> (column naming the group, fields)
TABLES = {"board_gender": ("administrador_declaracao_genero", "Orgao_Administracao", GENDER),
          "board_race": ("administrador_declaracao_raca", "Orgao_Administracao", RACE),
          "board_pcd": ("administrador_PCD", "Orgao_Administracao", PCD),
          "staff_gender": ("empregado_posicao_declaracao_genero", "Posicao", GENDER),
          "staff_race": ("empregado_posicao_declaracao_raca", "Posicao", RACE),
          "staff_pcd": ("empregado_PCD", "Posicao", PCD),
          "staff_age": ("empregado_posicao_faixa_etaria", "Posicao", AGE),
          "region_gender": ("empregado_local_declaracao_genero", "Local", GENDER),
          "region_race": ("empregado_local_declaracao_raca", "Local", RACE)}


def shares(row: dict) -> dict:
    """Adds n (people who answered) and the computed share of women, black+brown, PCD or over 50 where the row has them."""
    declared = sum(v for k, v in row.items() if isinstance(v, int) and k != "no_answer")
    out = {**row, "n": declared}

    def pct(*keys):
        return sum(row.get(k) or 0 for k in keys) / declared * 100 if declared else None
    if "female" in row:
        out["female_pct"] = pct("female")
    if "black" in row:
        out["black_brown_pct"] = pct("black", "brown")
    if "pcd" in row:
        out["pcd_pct"] = pct("pcd")
    if "over50" in row:
        out["over50_pct"] = pct("over50")
    return out


def table_rows(rows: list[dict], group: str, fields: tuple) -> list[dict]:
    """One row per body / position / region of one company's newest version; rows marked not applicable are dropped."""
    if not rows:
        return []
    newest = max(int(r.get("Versao") or 0) for r in rows)
    out = []
    for r in rows:
        if int(r.get("Versao") or 0) != newest or (r.get("Nao_Aplicavel") or "").strip().upper() == "S":
            continue
        row = {"group": (r.get(group) or "").strip()}
        for key, column in fields:
            value = holders._f(r.get(column))
            row[key] = None if value is None else int(value)
        out.append(shares(row))
    return out


def parse_fre(z: zipfile.ZipFile, year: int, cnpj: str) -> dict | None:
    names = set(z.namelist())
    out = {}
    for key, (table, group, fields) in TABLES.items():
        member = f"fre_cia_aberta_{table}_{year}.csv"
        rows = []
        if member in names:
            with z.open(member) as fh:
                rows = [r for r in holders._reader(fh) if (r.get("CNPJ_Companhia") or "").strip() == cnpj]
        out[key] = table_rows(rows, group, fields)
    return out if any(out.values()) else None


def _fixture_diversity() -> dict:
    def rows(table, groups):
        _, group, fields = TABLES[table]
        return table_rows([{"Versao": "1", group: g, **{c: str((i + 1) * (j + 2)) for j, (_, c) in enumerate(fields)}}
                           for i, g in enumerate(groups)], group, fields)
    bodies, staff, regions = ("Conselho de Administração - Efetivos", "Diretoria"), ("Liderança", "Não-liderança"), ("Sudeste", "Sul")
    return {k: rows(k, bodies if k.startswith("board") else staff if k.startswith("staff") else regions) for k in TABLES}


def diversity(cnpj: str, errors: list) -> tuple[dict | None, int | None, str | None, bool]:
    """(tables, form year, ingested_at, stale) of the newest Reference Form that has any of them."""
    if config.MODE == "fixtures":
        return _fixture_diversity(), date.today().year, now_iso(), False
    year_now = date.today().year
    for year in (year_now, year_now - 1):
        try:
            path, meta = holders._fre_zip(year)
        except SourceError as e:
            errors.append(f"CVM FRE {year}: {e}")
            continue
        key = f"esg:fre:{VERSION}:{cnpj}:{year}"
        hit = store.kv_get(key)
        doc = json.loads(hit) if hit else None
        if not doc or doc["fetched_at"] != meta["fetched_at"]:
            with zipfile.ZipFile(path) as z:
                doc = {"fetched_at": meta["fetched_at"], "data": parse_fre(z, year, cnpj)}
            store.kv_set(key, json.dumps(doc, ensure_ascii=False))
        if doc["data"]:
            return doc["data"], year, meta["fetched_at"], bool(meta.get("stale"))
    return None, None, None, False


def memberships(ticker: str, errors: list) -> list[dict]:
    """Each index with whether the company is in its current portfolio (any share class) — None when it could not be read."""
    out = []
    for idx in INDEXES:
        got = feeds.attempt(errors, members.members, idx)
        row = {"index": idx, "name": members.INDEXES[idx], "member": None, "ticker": None, "weight": None, "date": None}
        if got:
            mine = [r for r in got["rows"] if r["ticker"][:4] == ticker[:4]]
            exact = next((r for r in mine if r["ticker"] == ticker), mine[0] if mine else None)
            row.update(member=bool(exact), date=got["date"], ticker=exact and exact["ticker"],
                       weight=exact and exact["weight"])
        out.append(row)
    return out


def assets_emissions(ticker: str, errors: list) -> dict | None:
    got = feeds.attempt(errors, co2.company, ticker)
    if not got:
        return None
    errors.extend(got.get("errors") or [])
    return {"total_co2e_t": got.get("total_co2e_t"), "assets": got.get("assets_read") or 0, "years": got.get("years") or [],
            "owners": [o.get("name") for o in got.get("owners") or []], "by_sector": got.get("by_sector") or {},
            "by_country": got.get("by_country") or {}, "truncated": bool(got.get("truncated")), "note": got.get("note"),
            "source": got.get("source")}


def us_facilities(name: str, errors: list) -> dict | None:
    got = feeds.attempt(errors, ghgrp.facilities)
    if not got:
        return None
    view = emissions.company_view(got[0], name)
    return {"year": got[0]["year"], "co2e_t": view["co2e_t"], "parents": view["parents"], "n_facilities": view["n_facilities"],
            "by_sector": view["by_sector"], "source": "EPA GHGRP", "url": ghgrp.PAGE}


def h_esg(q, ticker):
    t, key = emissions.security_id(ticker)
    brazil = bool(holders._TICKER.match(t))
    errors: list = []
    out = {"ticker": t, "market": "BR" if brazil else "US", "diversity": None, "year": None, "indexes": [], "ghgrp": None,
           "computed": True, "scores": None,
           "scores_note": "Notas ESG (MSCI, Sustainalytics, ISS, S&P) são pagas; nenhuma nota é calculada aqui. / "
                          "ESG ratings are paid; none is made up here."}
    ingested, stale, name = None, False, None
    if brazil:
        sec = holders._security(t)
        name = sec.get("name")
        out["diversity"], out["year"], ingested, stale = diversity(sec["cnpj"].strip(), errors)
        out["indexes"] = memberships(t, errors)
    else:
        try:
            name = secmaster.ids_for(key).get("name")
        except Exception as e:  # noqa: BLE001 — registry unavailable: the panel says so
            errors.append(f"IDS: {e}")
        if name:
            out["ghgrp"] = us_facilities(name, errors)
    out["name"] = name
    out["climate_trace"] = assets_emissions(key, errors)
    out["errors"] = errors
    out.update(feeds.prov("CVM FRE · B3 · Climate TRACE" if brazil else "EPA GHGRP · Climate TRACE",
                          "https://dados.cvm.gov.br/dataset/cia_aberta-doc-fre" if brazil else ghgrp.PAGE, ingested or now_iso(), stale))
    return out


ROUTES_GET = [(r"^/api/esg/([A-Za-z0-9.\-]+(?: (?:US|BZ))?)$", h_esg)]
