"""CVM public offerings registered under Resolução CVM 160 (since 2023): dados.cvm.gov.br OFERTA/DISTRIB (keyless).

oferta_distribuicao.zip holds oferta_resolucao_160.csv: one line per registration request — rite (automatic /
ordinary), request and registration dates, status, security (debêntures, CRI, CRA, notas comerciais, cotas de FIDC /
FII…), issuer and lead manager (CNPJ, name), primary / secondary, quantity and amount registered, target audience
(profissional / qualificado / público em geral), bookbuilding, incentivised (Lei 12.431) and sustainable labels,
fiduciary agent and the rating agency when there is one. Semicolon-separated, latin-1. Refreshed daily by the CVM.
"""

import csv
import io
import zipfile
from datetime import date, timedelta
from functools import lru_cache
from pathlib import Path

from .. import config, fixtures
from ..net import SourceError, cached_file

SOURCE = "CVM (dados abertos)"
URL = "https://dados.cvm.gov.br/dados/OFERTA/DISTRIB/DADOS/oferta_distribuicao.zip"
PAGE = "https://dados.cvm.gov.br/dataset/oferta-distrib"
MEMBER = "oferta_resolucao_160.csv"
TTL = 12 * 3600
FIELDS = {"Numero_Requerimento": "id", "Rito_Requerimento": "rite", "Numero_Processo": "process",
          "Data_requerimento": "requested", "Data_Registro": "registered", "Data_Encerramento": "closed",
          "Status_Requerimento": "status", "Valor_Mobiliario": "security", "Tipo_requerimento": "request_type",
          "Bookbuilding": "bookbuilding", "CNPJ_Emissor": "issuer_cnpj", "Nome_Emissor": "issuer", "CNPJ_Lider": "lead_cnpj",
          "Nome_Lider": "lead", "Tipo_Oferta": "offer_type", "Emissao": "emission", "Qtde_Total_Registrada": "quantity",
          "Valor_Total_Registrado": "amount", "Publico_alvo": "audience", "Titulo_classificado_como_sustentavel": "sustainable",
          "Titulo_incentivado": "incentivized", "Regime_distribuicao": "regime", "Agente_fiduciario": "trustee",
          "Avaliador_Risco": "rating_agency", "Mercado_negociacao": "market"}


def _num(s: str) -> float | None:
    s = (s or "").strip()
    if not s:
        return None
    try:
        return float(s.replace(",", ".")) if s.count(".") <= 1 else float(s.replace(".", "").replace(",", "."))
    except ValueError:
        return None


def _day(s: str) -> str | None:
    s = (s or "").strip()
    if len(s) >= 10 and s[4] == "-":
        return s[:10]
    if len(s) == 10 and s[2] == "/":
        return f"{s[6:10]}-{s[3:5]}-{s[0:2]}"
    return None


def parse_csv(text: str) -> list[dict]:
    rd = csv.DictReader(io.StringIO(text), delimiter=";")
    if not rd.fieldnames or "Valor_Mobiliario" not in rd.fieldnames:
        raise SourceError(SOURCE, "formato do arquivo de ofertas mudou / offerings file format changed")
    out = []
    for row in rd:
        r = {k2: (row.get(k1) or "").strip() or None for k1, k2 in FIELDS.items()}
        for k in ("requested", "registered", "closed"):
            r[k] = _day(r[k] or "")
        r["quantity"], r["amount"] = _num(row.get("Qtde_Total_Registrada") or ""), _num(row.get("Valor_Total_Registrado") or "")
        for k in ("sustainable", "incentivized", "bookbuilding"):
            r[k] = (r[k] or "").upper() in ("S", "SIM")
        out.append(r)
    return out


def parse_zip(data: bytes) -> list[dict]:
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
        return parse_csv(z.read(MEMBER).decode("latin-1"))
    except (zipfile.BadZipFile, KeyError):
        raise SourceError(SOURCE, f"zip sem {MEMBER} / zip without {MEMBER}") from None


@lru_cache(maxsize=2)
def _parsed(path: str, fetched_at: str) -> list[dict]:
    return parse_zip(Path(path).read_bytes())


def synthetic() -> list[dict]:
    today = date.today()
    specs = [("Debêntures", "EMPRESA A S.A.", 500e6, "Profissional", True), ("CRI", "SECURITIZADORA B", 120e6, "Qualificado", False),
             ("Notas Comerciais", "EMPRESA C LTDA", 80e6, "Profissional", False), ("Debêntures", "EMPRESA D S.A.", 1.2e9, "Público em Geral", True),
             ("CRA", "SECURITIZADORA E", 300e6, "Profissional", False), ("Cotas de FIDC", "FIDC F", 100e6, "Profissional", False)]
    out = []
    for i, (sec, iss, amt, aud, inc) in enumerate(specs):
        d = (today - timedelta(days=2 * i + 1)).isoformat()
        out.append({"id": str(1000 + i), "rite": "Automático", "process": f"SRE/{i}/2026", "requested": d, "registered": d, "closed": None,
                    "status": "Registro Concedido", "security": sec, "request_type": "OPD Aut", "bookbuilding": i % 2 == 0,
                    "issuer_cnpj": f"00.000.000/000{i}-00", "issuer": iss, "lead_cnpj": None, "lead": "BANCO X S.A.",
                    "offer_type": "PRIMARIA", "emission": "1", "quantity": amt / 1000, "amount": amt, "audience": aud,
                    "sustainable": False, "incentivized": inc, "regime": "Garantia Firme", "trustee": None, "rating_agency": None,
                    "market": None})
    return out


def offerings() -> dict:
    if config.MODE == "fixtures":
        return {"rows": synthetic(), "source": fixtures.SOURCE, "url": PAGE, "ingested_at": None, "stale": False, "fixture": True}
    path, meta = cached_file(URL, SOURCE, "oferta_distribuicao.zip", TTL)
    return {"rows": _parsed(str(path), meta.get("fetched_at") or ""), "source": SOURCE, "url": PAGE,
            "ingested_at": meta.get("fetched_at"), "stale": bool(meta.get("stale")), "fixture": False}


def test() -> str:
    return f"{len(offerings()['rows'])} ofertas RCVM 160"
