"""SKPI — Brazilian regulator sector KPIs mapped explicitly to listed B3 equities.

Sources (open public data, verified live 2026-11-26):
  - SUSEP SES      (sources/susep.py)    -> BBSE3, PSSA3, CXSE3, IRBR3 (+ Bradesco/Itaú peers)
  - ANAC           (sources/anac.py)     -> AZUL4, GOLL4 (+ LATAM peer)
  - ANS            (sources/ans.py)      -> HAPV3, RDOR3, PSSA3 (+ Bradesco Saúde, Amil, Prevent Senior peers)
  - ANATEL         (sources/anatel.py)   -> VIVT3, TIMS3, BRIT3, DESK3, FIQE3 (+ Claro peer)
  - ANP Produção   (sources/anp_prod.py) -> PETR4, PRIO3, RECV3, BRAV3
  - CONAB Safras   (sources/conab.py)    -> SLCE3, AGRO3, TTEN3, SMTO3 (Brazil crop context)
  - ANM CFEM       (unavailable)         -> VALE3, CMIN3 (dadosabertos.anm.gov.br fails strict TLS verification:
                                            incomplete cert chain missing Sectigo OV R36 intermediate; legacy
                                            app.anm.gov.br resets TCP connections)

All ticker -> regulator entity mappings are explicit, static, reviewable tables (CNPJ / SUSEP coenti / ANS registro /
ANAC ICAO / ANATEL Grupo Econômico / CONAB crop). Missing values are always None (never 0).
"""

from __future__ import annotations

from datetime import date

from . import config, fixtures
from .net import SourceError
from .sources import anac, anatel, anp_prod, ans, conab, susep

# ------------------------------------------------------------------ explicit metadata & mapping tables

SECTORS: list[dict] = [
    {"id": "insurance", "label": ["Seguros e Resseguros", "Insurance & Reinsurance"], "regulator": "SUSEP SES", "status": "live"},
    {"id": "airlines", "label": ["Aviação Civil", "Airlines"], "regulator": "ANAC", "status": "live"},
    {"id": "health", "label": ["Saúde Suplementar", "Health Plans"], "regulator": "ANS", "status": "live"},
    {"id": "telecom", "label": ["Telecomunicações", "Telecom"], "regulator": "ANATEL", "status": "live"},
    {"id": "oil_gas", "label": ["Petróleo e Gás (E&P)", "Oil & Gas (E&P)"], "regulator": "ANP Produção", "status": "live"},
    {"id": "agro", "label": ["Agronegócio (Safras)", "Agribusiness (Crops)"], "regulator": "CONAB Safras", "status": "live"},
    {"id": "mining", "label": ["Mineração (CFEM)", "Mining (CFEM)"], "regulator": "ANM CFEM", "status": "unavailable"},
]
SECTOR_BY_ID = {s["id"]: s for s in SECTORS}

SOURCES_META: list[dict] = [
    {"id": "susep", "name": susep.SOURCE, "sector": "insurance", "status": "live", "url": susep.PAGE,
     "freq": "M", "note": "BaseCompleta.zip via Range (Ses_seguros.csv, Ses_ramos.csv)"},
    {"id": "anac", "name": anac.SOURCE, "sector": "airlines", "status": "live", "url": anac.PAGE,
     "freq": "M", "note": "Dados_Estatisticos.csv via Range (últimos 4 anos)"},
    {"id": "ans", "name": ans.SOURCE, "sector": "health", "status": "live", "url": ans.PAGE,
     "freq": "M", "note": "Beneficiarios_operadora_e_carteira.csv + Relatorio_cadop.csv"},
    {"id": "anatel", "name": anatel.SOURCE, "sector": "telecom", "status": "live", "url": anatel.PAGE,
     "freq": "M", "note": "acessos_telefonia_movel.zip & acessos_banda_larga_fixa.zip via Range (*_Colunas.csv)"},
    {"id": "anp_prod", "name": anp_prod.SOURCE, "sector": "oil_gas", "status": "live", "url": anp_prod.PAGE,
     "freq": "M", "note": "extracao-campo-concessionarios.csv + produção mar/terra por poço"},
    {"id": "conab", "name": conab.SOURCE, "sector": "agro", "status": "live", "url": conab.PAGE,
     "freq": "A", "note": "SerieHistoricaGraos.txt (estimativas por safra e produto)"},
    {"id": "anm_cfem", "name": "ANM CFEM", "sector": "mining", "status": "unavailable",
     "url": "https://dadosabertos.anm.gov.br/CFEM/", "freq": "M",
     "reason": ("Servidor dadosabertos.anm.gov.br com cadeia TLS incompleta (falta intermediário Sectigo OV R36; "
                "verificação TLS estrita mantida) e endpoint legado app.anm.gov.br encerra conexão. / "
                "dadosabertos.anm.gov.br serves an incomplete TLS chain (missing Sectigo OV R36 intermediate; "
                "strict TLS verification kept) and legacy app.anm.gov.br resets TCP connections.")},
]

# Explicit ticker aliases (e.g. ON/PN share classes of the same issuer). Never fuzzy.
TICKER_ALIASES: dict[str, str] = {
    "PETR3": "PETR4",
    "AZUL3": "AZUL4",
    "GOLL3": "GOLL4",
    "VALE": "VALE3",
}

UNAVAILABLE_TICKERS: dict[str, dict] = {
    "VALE3": {
        "name": "Vale S.A.",
        "sector": "mining",
        "regulator": "ANM CFEM",
        "cnpj": "33592510000154",
        "reason": SOURCES_META[-1]["reason"],
    },
    "CMIN3": {
        "name": "CSN Mineração S.A.",
        "sector": "mining",
        "regulator": "ANM CFEM",
        "cnpj": "08902291000115",
        "reason": SOURCES_META[-1]["reason"],
    },
}

# Metric definitions per regulator:
# (metric_code, raw_field, pt_label, en_label, unit, yoy_kind)
METRICS: dict[str, list[tuple[str, str, str, str, str, str]]] = {
    "susep": [
        ("PREMIUMS", "premiums_m", "Prêmios diretos / emitidos", "Written premiums", "R$ mi", "pct"),
        ("EARNED", "earned_premiums_m", "Prêmios ganhos", "Earned premiums", "R$ mi", "pct"),
        ("CLAIMS", "claims_m", "Sinistros ocorridos", "Incurred claims", "R$ mi", "pct"),
        ("LOSS_RATIO", "loss_ratio", "Sinistralidade", "Loss ratio", "%", "pp"),
        ("SHARE", "market_share", "Participação de mercado", "Market share", "%", "pp"),
    ],
    "anac": [
        ("RPK", "rpk_m", "Demanda (RPK)", "Demand (RPK)", "mi pax-km", "pct"),
        ("ASK", "ask_m", "Oferta (ASK)", "Capacity (ASK)", "mi ass-km", "pct"),
        ("LOAD_FACTOR", "load_factor", "Taxa de ocupação", "Load factor", "%", "pp"),
        ("PASSENGERS", "passengers_k", "Passageiros pagos", "Paid passengers", "mil", "pct"),
        ("DEPARTURES", "departures", "Decolagens", "Departures", "voos", "pct"),
        ("DOM_SHARE", "dom_rpk_share", "Share doméstico (RPK)", "Domestic RPK share", "%", "pp"),
    ],
    "ans": [
        ("MEDICAL", "medical_k", "Beneficiários médico-hosp.", "Medical beneficiaries", "mil", "pct"),
        ("DENTAL", "dental_k", "Beneficiários odonto", "Dental beneficiaries", "mil", "pct"),
        ("TOTAL", "total_k", "Beneficiários totais", "Total beneficiaries", "mil", "pct"),
        ("MED_SHARE", "medical_share", "Participação médica", "Medical market share", "%", "pp"),
    ],
    "anatel": [
        ("MOBILE", "mobile_k", "Acessos móveis", "Mobile accesses", "mil", "pct"),
        ("MOBILE_SHARE", "mobile_share", "Share móvel", "Mobile market share", "%", "pp"),
        ("POSTPAID_SHARE", "postpaid_share", "Mix pós-pago", "Postpaid mix", "%", "pp"),
        ("G5_SHARE", "g5_share", "Mix 5G", "5G mix", "%", "pp"),
        ("BROADBAND", "broadband_k", "Banda larga fixa", "Fixed broadband", "mil", "pct"),
        ("BROADBAND_SHARE", "broadband_share", "Share banda larga", "Broadband market share", "%", "pp"),
        ("FIBER_SHARE", "fiber_share", "Mix fibra", "Fiber mix", "%", "pp"),
    ],
    "anp": [
        ("TOTAL_BOED", "total_kboed", "Produção total (WI)", "Total production (WI)", "kboe/d", "pct"),
        ("OIL_KBD", "oil_kbd", "Petróleo + condensado (WI)", "Oil & condensate (WI)", "kbbl/d", "pct"),
        ("GAS_MMCMD", "gas_mmcmd", "Gás natural (WI)", "Natural gas (WI)", "MMm³/d", "pct"),
        ("BR_SHARE", "brazil_share", "Participação Brasil", "Brazil production share", "%", "pp"),
    ],
    "conab": [
        ("PRODUCTION", "production_mt", "Produção Brasil", "Brazil production", "Mt", "pct"),
        ("AREA", "area_mha", "Área plantada Brasil", "Brazil planted area", "Mha", "pct"),
        ("YIELD", "yield_kgha", "Produtividade média", "Average yield", "kg/ha", "pct"),
    ],
}


def build_entity_map() -> list[dict]:
    """Explicit, reviewable ticker -> regulator entity table across all 7 regulators."""
    rows: list[dict] = []
    for tid, info in susep.GROUPS.items():
        rows.append({
            "ticker": tid, "name": info["name"], "sector": "insurance", "regulator": susep.SOURCE,
            "regulator_id": "susep", "is_peer": info["is_peer"], "status": "live",
            "id_kind": "SUSEP coenti", "entities": info["entities"],
        })
    for tid, info in anac.AIRLINES.items():
        rows.append({
            "ticker": tid, "name": info["name"], "sector": "airlines", "regulator": anac.SOURCE,
            "regulator_id": "anac", "is_peer": info["is_peer"], "status": "live",
            "id_kind": "ANAC ICAO / CNPJ",
            "entities": [{"code": c, "cnpj": info["cnpj"], "name": info["name"]} for c in info["icao"]],
        })
    for tid, info in ans.OPERATORS.items():
        rows.append({
            "ticker": tid, "name": info["name"], "sector": "health", "regulator": ans.SOURCE,
            "regulator_id": "ans", "is_peer": info["is_peer"], "status": "live",
            "id_kind": "ANS registro / CNPJ", "entities": info["entities"],
        })
    for tid, info in anatel.CARRIERS.items():
        rows.append({
            "ticker": tid, "name": info["name"], "sector": "telecom", "regulator": anatel.SOURCE,
            "regulator_id": "anatel", "is_peer": info["is_peer"], "status": "live",
            "id_kind": "ANATEL Grupo Econômico / CNPJ",
            "entities": [{"code": info["groups"][0], "cnpj": c, "name": info["name"]} for c in info["cnpjs"]],
        })
    for tid, info in anp_prod.PRODUCERS.items():
        rows.append({
            "ticker": tid, "name": info["name"], "sector": "oil_gas", "regulator": anp_prod.SOURCE,
            "regulator_id": "anp", "is_peer": info["is_peer"], "status": "live",
            "id_kind": "ANP CNPJ (working interest)", "entities": info["entities"],
        })
    for tid, info in conab.TICKER_CROPS.items():
        rows.append({
            "ticker": tid, "name": info["name"], "sector": "agro", "regulator": conab.SOURCE,
            "regulator_id": "conab", "is_peer": False, "status": "live",
            "id_kind": "CONAB produto (contexto Brasil)",
            "entities": [{"code": c, "cnpj": info["cnpj"], "name": conab.CROPS[c][1]} for c in info["crops"]],
        })
    for tid, info in UNAVAILABLE_TICKERS.items():
        rows.append({
            "ticker": tid, "name": info["name"], "sector": "mining", "regulator": info["regulator"],
            "regulator_id": "anm_cfem", "is_peer": False, "status": "unavailable",
            "id_kind": "ANM CFEM CNPJ",
            "entities": [{"cnpj": info["cnpj"], "name": info["name"]}],
            "reason": info["reason"],
        })
    return rows


ENTITY_MAP: list[dict] = build_entity_map()


def series_catalogue() -> list[dict]:
    """Flat list of every addressable KPI series id (for /api/skpi and globalseries search)."""
    out: list[dict] = []
    for tid, info in susep.GROUPS.items():
        for mcode, _f, pt, en, unit, yk in METRICS["susep"]:
            out.append({"id": f"SUSEP.{tid}.{mcode}", "ticker": tid, "sector": "insurance", "source": susep.SOURCE,
                        "label": [f"{tid} — {pt}", f"{tid} — {en}"], "unit": unit, "freq": "M", "yoy_kind": yk,
                        "is_peer": info["is_peer"]})
    for tid, info in anac.AIRLINES.items():
        for mcode, _f, pt, en, unit, yk in METRICS["anac"]:
            out.append({"id": f"ANAC.{tid}.{mcode}", "ticker": tid, "sector": "airlines", "source": anac.SOURCE,
                        "label": [f"{tid} — {pt}", f"{tid} — {en}"], "unit": unit, "freq": "M", "yoy_kind": yk,
                        "is_peer": info["is_peer"]})
    for tid, info in ans.OPERATORS.items():
        for mcode, _f, pt, en, unit, yk in METRICS["ans"]:
            out.append({"id": f"ANS.{tid}.{mcode}", "ticker": tid, "sector": "health", "source": ans.SOURCE,
                        "label": [f"{tid} — {pt}", f"{tid} — {en}"], "unit": unit, "freq": "M", "yoy_kind": yk,
                        "is_peer": info["is_peer"]})
    for tid, info in anatel.CARRIERS.items():
        for mcode, _f, pt, en, unit, yk in METRICS["anatel"]:
            out.append({"id": f"ANATEL.{tid}.{mcode}", "ticker": tid, "sector": "telecom", "source": anatel.SOURCE,
                        "label": [f"{tid} — {pt}", f"{tid} — {en}"], "unit": unit, "freq": "M", "yoy_kind": yk,
                        "is_peer": info["is_peer"]})
    for tid, info in anp_prod.PRODUCERS.items():
        for mcode, _f, pt, en, unit, yk in METRICS["anp"]:
            out.append({"id": f"ANP.{tid}.{mcode}", "ticker": tid, "sector": "oil_gas", "source": anp_prod.SOURCE,
                        "label": [f"{tid} — {pt}", f"{tid} — {en}"], "unit": unit, "freq": "M", "yoy_kind": yk,
                        "is_peer": info["is_peer"]})
    for ckey, (_raw, cpt, cen) in conab.CROPS.items():
        for mcode, _f, pt, en, unit, yk in METRICS["conab"]:
            out.append({"id": f"CONAB.{ckey}.{mcode}", "ticker": "SLCE3", "sector": "agro", "source": conab.SOURCE,
                        "label": [f"CONAB {cpt} — {pt}", f"CONAB {cen} — {en}"], "unit": unit, "freq": "A",
                        "yoy_kind": yk, "is_peer": False})
    return out


# ------------------------------------------------------------------ fixtures mode (synthetic, offline)

def _synth_months(n: int = 24) -> list[str]:
    today = date.today()
    y, m = today.year, today.month - 1
    if m == 0:
        y, m = y - 1, 12
    out = []
    for _ in range(n):
        out.append(f"{y:04d}-{m:02d}-01")
        m -= 1
        if m == 0:
            y, m = y - 1, 12
    return list(reversed(out))


def _fixture_data(reg_id: str) -> tuple[dict, str | None, bool]:
    months = _synth_months(24)
    as_of = months[-1]
    if reg_id == "susep":
        bases = {"BBSE3": (1450.0, 29.0, 8.2), "PSSA3": (2400.0, 52.0, 13.5), "CXSE3": (1100.0, 31.0, 6.2),
                 "IRBR3": (520.0, 62.0, None), "BRADESCO_SEG": (3100.0, 48.0, 17.5), "ITAU_SEG": (900.0, 34.0, 5.1)}
        groups = {}
        for gid, (prem, lr, sh) in bases.items():
            pts = []
            for i, d in enumerate(months):
                p = round(prem * (1 + 0.004 * i + 0.03 * ((i % 4) - 1.5)), 2)
                pg = round(p * 0.94, 2)
                r = round(lr + ((i % 5) - 2) * 0.8, 2)
                cl = round(pg * r / 100.0, 2)
                pts.append({"date": d, "ym": d[:7].replace("-", ""), "premiums_m": p, "earned_premiums_m": pg,
                            "claims_m": cl, "loss_ratio": r, "market_share": sh})
            groups[gid] = {"points": pts, "top_lines": [
                {"code": "0993", "name": "Vida", "premiums_12m_m": round(prem * 5.2, 1), "loss_ratio_12m": round(lr - 3, 1)},
                {"code": "0531", "name": "Automóvel - Casco", "premiums_12m_m": round(prem * 3.8, 1), "loss_ratio_12m": round(lr + 4, 1)},
            ]}
        return {"as_of": as_of, "rows_read": 240, "market": [], "groups": groups}, None, False

    if reg_id == "anac":
        bases = {"AZUL4": (3100.0, 3850.0, 2500.0, 26000, 31.0),
                 "GOLL4": (2850.0, 3450.0, 2400.0, 19000, 29.5),
                 "LATAM": (3900.0, 4650.0, 3100.0, 23500, 39.5)}
        groups = {}
        for gid, (rpk, ask, pax, dep, sh) in bases.items():
            pts = []
            for i, d in enumerate(months):
                seas = 1.0 + 0.08 * (1 if int(d[5:7]) in (1, 7, 12) else -0.2)
                r = round(rpk * seas * (1 + 0.003 * i), 2)
                a = round(ask * seas * (1 + 0.0025 * i), 2)
                pts.append({"date": d, "ym": d[:7].replace("-", ""), "rpk_m": r, "ask_m": a,
                            "load_factor": round(r / a * 100.0, 2), "passengers_k": round(pax * seas, 2),
                            "departures": int(dep * seas), "dom_rpk_share": sh})
            groups[gid] = {"points": pts}
        return {"as_of": as_of, "rows_read": 360, "market_domestic": [], "groups": groups}, None, False

    if reg_id == "ans":
        bases = {"HAPV3": (8600.0, 6900.0, 16.5), "RDOR3": (2750.0, 2100.0, 5.3), "PSSA3": (640.0, 920.0, 1.2),
                 "BRADESCO_SAUDE": (3750.0, 0.0, 7.2), "AMIL": (3150.0, 2200.0, 6.0), "PREVENT_SENIOR": (560.0, 0.0, 1.1)}
        groups = {}
        for gid, (med, dent, sh) in bases.items():
            pts = []
            for i, d in enumerate(months):
                m_v = round(med * (1 + 0.0015 * i), 2)
                d_v = round(dent * (1 + 0.002 * i), 2)
                pts.append({"date": d, "ym": d[:7].replace("-", ""), "medical_k": m_v, "dental_k": d_v,
                            "total_k": round(m_v + d_v, 2), "medical_share": sh})
            groups[gid] = {"points": pts}
        return {"as_of": as_of, "rows_read": 240, "market": [], "groups": groups}, None, False

    if reg_id == "anatel":
        bases = {"VIVT3": (103000.0, 39.2, 64.5, 22.0, 8100.0, 14.5, 92.0),
                 "TIMS3": (61000.0, 23.2, 48.0, 19.5, 910.0, 1.6, 88.0),
                 "CLARO": (90000.0, 34.3, 56.0, 21.0, 10600.0, 18.8, 35.0),
                 "BRIT3": (900.0, 0.35, 92.0, 35.0, 1520.0, 2.7, 99.5),
                 "DESK3": (None, None, None, None, 1150.0, 2.0, 99.8),
                 "FIQE3": (310.0, 0.12, 95.0, 28.0, 860.0, 1.5, 99.2)}
        groups = {}
        for gid, (mk, msh, pp, g5, bk, bsh, fb) in bases.items():
            pts = []
            for i, d in enumerate(months):
                pts.append({
                    "date": d, "ym": d[:7].replace("-", ""),
                    "mobile_k": round(mk * (1 + 0.002 * i), 2) if mk is not None else None,
                    "mobile_share": msh, "postpaid_share": pp,
                    "g5_share": round(g5 + 0.4 * i, 2) if g5 is not None else None,
                    "broadband_k": round(bk * (1 + 0.003 * i), 2) if bk is not None else None,
                    "broadband_share": bsh, "fiber_share": fb,
                })
            groups[gid] = {"points": pts}
        return {"as_of": as_of, "market": [], "groups": groups}, None, False

    if reg_id == "anp":
        bases = {"PETR4": (2150.0, 74.0, 2615.0, 62.5), "PRIO3": (92.0, 0.4, 94.5, 2.3),
                 "RECV3": (17.5, 1.45, 26.6, 0.64), "BRAV3": (48.0, 1.9, 60.0, 1.43)}
        groups = {}
        for gid, (oil, gas, boe, sh) in bases.items():
            pts = []
            for i, d in enumerate(months):
                f = 1 + 0.003 * i + 0.015 * ((i % 3) - 1)
                pts.append({"date": d, "ym": d[:7].replace("-", ""), "oil_kbd": round(oil * f, 2),
                            "gas_mmcmd": round(gas * f, 3), "total_kboed": round(boe * f, 2), "brazil_share": sh})
            groups[gid] = {"points": pts}
        return {"as_of": as_of, "market": [], "groups": groups}, None, False

    if reg_id == "conab":
        crops = {}
        specs = {"SOJA": (150.0, 45.0), "MILHO": (122.0, 21.0), "ALGODAO": (3.7, 1.95), "TRIGO": (8.5, 3.1), "ARROZ": (11.2, 1.65)}
        for ckey, (vol, area) in specs.items():
            pts = []
            for yr in range(2016, 2026):
                saf = f"{yr}/{str(yr + 1)[-2:]}"
                v = round(vol * (0.78 + 0.025 * (yr - 2016)), 2)
                a = round(area * (0.82 + 0.02 * (yr - 2016)), 2)
                pts.append({"date": f"{yr + 1}-06-01", "safra": saf, "production_mt": v, "area_mha": a,
                            "yield_kgha": round(v / a * 1000.0, 1)})
            crops[ckey] = {"label": [conab.CROPS[ckey][1], conab.CROPS[ckey][2]], "points": pts}
        return {"as_of": "2026-06-01", "latest_safra": "2025/26", "rows_read": 50, "crops": crops}, None, False

    raise LookupError(f"regulador desconhecido: {reg_id}")


def _load_regulator(reg_id: str, refresh: bool = False) -> tuple[dict, str | None, bool, str, str]:
    """Load one regulator's dataset -> (data, ingested_at, stale, source_name, page_url)."""
    if config.MODE == "fixtures":
        data, ing, stale = _fixture_data(reg_id)
        return data, ing, stale, fixtures.SOURCE, ""
    loaders = {
        "susep": (susep.load, susep.SOURCE, susep.PAGE),
        "anac": (anac.load, anac.SOURCE, anac.PAGE),
        "ans": (ans.load, ans.SOURCE, ans.PAGE),
        "anatel": (anatel.load, anatel.SOURCE, anatel.PAGE),
        "anp": (anp_prod.load, anp_prod.SOURCE, anp_prod.PAGE),
        "conab": (conab.load, conab.SOURCE, conab.PAGE),
    }
    if reg_id not in loaders:
        raise LookupError(f"regulador desconhecido: {reg_id}")
    fn, src, url = loaders[reg_id]
    data, ing, stale = fn(refresh=refresh)
    return data, ing, stale, src, url


# ------------------------------------------------------------------ YoY & series helpers

def _yoy_change(obs: list[dict], idx: int, freq: str, kind: str) -> float | None:
    """Compute YoY change (pct or pp) for obs[idx] against the exact same month 1 year earlier (or prior safra)."""
    cur = obs[idx].get("value")
    if cur is None:
        return None
    if freq == "A":
        prev = obs[idx - 1].get("value") if idx > 0 else None
    else:
        cur_d = obs[idx]["date"]
        target = f"{int(cur_d[:4]) - 1:04d}{cur_d[4:7]}"
        prev = None
        for j in range(idx - 1, -1, -1):
            if obs[j]["date"][:7] == target:
                prev = obs[j].get("value")
                break
            if obs[j]["date"][:7] < target:
                break
    if prev is None:
        return None
    if kind == "pct":
        return round((cur / prev - 1.0) * 100.0, 2) if prev != 0 else None
    return round(cur - prev, 2)


def _extract_series(
    points: list[dict],
    field: str,
    freq: str,
    yoy_kind: str,
) -> list[dict]:
    """Turn regulator points into [{date, period, value, yoy}], keeping missing values as None (skipped in obs)."""
    obs = []
    for p in points:
        v = p.get(field)
        if v is None:
            continue
        period = p.get("safra") or p["date"][:7]
        obs.append({"date": p["date"], "period": period, "value": v})
    for i in range(len(obs)):
        obs[i]["yoy"] = _yoy_change(obs, i, freq, yoy_kind)
    return obs


def _card_from_obs(
    sid: str, label: list[str], unit: str, freq: str, yoy_kind: str, obs: list[dict],
    source: str, url: str, ingested_at: str | None, stale: bool,
) -> dict:
    last = obs[-1] if obs else None
    prev = obs[-2] if len(obs) > 1 else None
    mom = None
    if last and prev and last["value"] is not None and prev["value"] is not None:
        if yoy_kind == "pct":
            mom = round((last["value"] / prev["value"] - 1.0) * 100.0, 2) if prev["value"] != 0 else None
        else:
            mom = round(last["value"] - prev["value"], 2)
    return {
        "id": sid,
        "label": label,
        "unit": unit,
        "freq": freq,
        "yoy_kind": yoy_kind,
        "value": last["value"] if last else None,
        "period": last["period"] if last else None,
        "as_of": last["date"] if last else None,
        "prev_value": prev["value"] if prev else None,
        "mom": mom,
        "yoy": last["yoy"] if last else None,
        "spark": [o["value"] for o in obs[-18:]],
        "source": source,
        "url": url,
        "ingested_at": ingested_at,
        "stale": stale,
    }


# ------------------------------------------------------------------ public API functions

def get_series(series_id: str, refresh: bool = False) -> dict:
    """Return a single SKPI series by id, e.g. 'ANAC.AZUL4.RPK' or 'CONAB.SOJA.PRODUCTION'."""
    sid = series_id.strip().upper()
    if sid.startswith("SKPI:"):
        sid = sid[5:]
    parts = sid.split(".")
    if len(parts) != 3:
        raise ValueError(f"ID SKPI inválido ({sid}): use REGULADOR.ENTIDADE.METRICA, ex.: ANAC.AZUL4.RPK")
    reg_raw, entity, mcode = parts
    reg_map = {"SUSEP": "susep", "ANAC": "anac", "ANS": "ans", "ANATEL": "anatel", "ANP": "anp", "CONAB": "conab"}
    reg_id = reg_map.get(reg_raw)
    if not reg_id:
        raise LookupError(f"regulador SKPI desconhecido: {reg_raw}")

    metric = next((m for m in METRICS[reg_id] if m[0] == mcode), None)
    if not metric:
        raise LookupError(f"métrica desconhecida para {reg_raw}: {mcode}")
    _, field, pt, en, unit, yk = metric
    freq = "A" if reg_id == "conab" else "M"

    data, ing, stale, src, url = _load_regulator(reg_id, refresh=refresh)
    if reg_id == "conab":
        crop = data.get("crops", {}).get(entity)
        if not crop:
            raise LookupError(f"cultura CONAB desconhecida: {entity}")
        pts = crop["points"]
        label = f"CONAB {crop['label'][0]} — {pt}"
        label_pair = [f"CONAB {crop['label'][0]} — {pt}", f"CONAB {crop['label'][1]} — {en}"]
    else:
        ent_key = TICKER_ALIASES.get(entity, entity)
        grp = data.get("groups", {}).get(ent_key)
        if not grp:
            raise LookupError(f"entidade desconhecida em {reg_raw}: {entity}")
        pts = grp["points"]
        label = f"{ent_key} — {pt}"
        label_pair = [f"{ent_key} — {pt}", f"{ent_key} — {en}"]

    obs = _extract_series(pts, field, freq, yk)
    last = obs[-1] if obs else None
    return {
        "id": sid,
        "ticker": entity,
        "regulator": reg_raw,
        "label": label,
        "label_pair": label_pair,
        "unit": unit,
        "freq": freq,
        "yoy_kind": yk,
        "obs": obs,
        "latest": last,
        "as_of": last["date"] if last else data.get("as_of"),
        "source": src,
        "url": url,
        "ingested_at": ing,
        "stale": stale,
        "error": None if obs else "sem observações / no observations",
    }


def sector_overview(sector_id: str, refresh: bool = False) -> dict:
    """Live sector overview table comparing listed companies + peers on primary KPIs."""
    sec = SECTOR_BY_ID.get(sector_id.lower())
    if not sec:
        raise LookupError(f"setor desconhecido: {sector_id}")
    if sec["status"] == "unavailable":
        return {
            "sector": sec["id"], "label": sec["label"], "regulator": sec["regulator"],
            "status": "unavailable", "reason": SOURCES_META[-1]["reason"],
            "columns": [], "rows": [], "source": sec["regulator"], "url": SOURCES_META[-1]["url"],
            "as_of": None, "ingested_at": None, "stale": False,
        }

    reg_by_sec = {"insurance": "susep", "airlines": "anac", "health": "ans", "telecom": "anatel",
                  "oil_gas": "anp", "agro": "conab"}
    reg_id = reg_by_sec[sec["id"]]
    data, ing, stale, src, url = _load_regulator(reg_id, refresh=refresh)
    freq = "A" if reg_id == "conab" else "M"
    rows = []

    if reg_id == "conab":
        cols = [
            {"key": "name", "label": ["Cultura", "Crop"]},
            {"key": "period", "label": ["Safra", "Crop year"]},
            {"key": "production_mt", "label": ["Produção (Mt)", "Production (Mt)"], "num": True},
            {"key": "production_yoy", "label": ["YoY %", "YoY %"], "num": True, "kind": "pct"},
            {"key": "area_mha", "label": ["Área (Mha)", "Area (Mha)"], "num": True},
            {"key": "yield_kgha", "label": ["Produtiv. (kg/ha)", "Yield (kg/ha)"], "num": True},
        ]
        for ckey, crop in data.get("crops", {}).items():
            pts = crop["points"]
            obs_p = _extract_series(pts, "production_mt", "A", "pct")
            last_p = obs_p[-1] if obs_p else None
            last_raw = pts[-1] if pts else {}
            rows.append({
                "ticker": "SLCE3", "entity": ckey, "name": crop["label"][0], "is_peer": False,
                "period": last_raw.get("safra"),
                "production_mt": last_raw.get("production_mt"),
                "production_yoy": last_p["yoy"] if last_p else None,
                "area_mha": last_raw.get("area_mha"),
                "yield_kgha": last_raw.get("yield_kgha"),
            })
        return {
            "sector": sec["id"], "label": sec["label"], "regulator": src, "status": "live",
            "columns": cols, "rows": rows, "source": src, "url": url,
            "as_of": data.get("as_of"), "ingested_at": ing, "stale": stale,
        }

    meta_tables = {"susep": susep.GROUPS, "anac": anac.AIRLINES, "ans": ans.OPERATORS,
                   "anatel": anatel.CARRIERS, "anp": anp_prod.PRODUCERS}[reg_id]
    col_specs = {
        "susep": [
            {"key": "premiums_m", "label": ["Prêmios (R$ mi)", "Premiums (R$ m)"], "num": True},
            {"key": "premiums_yoy", "label": ["Prêm. YoY %", "Prem. YoY %"], "num": True, "kind": "pct"},
            {"key": "loss_ratio", "label": ["Sinistralidade %", "Loss Ratio %"], "num": True},
            {"key": "loss_ratio_yoy", "label": ["Sinistr. YoY pp", "LR YoY pp"], "num": True, "kind": "pp"},
            {"key": "market_share", "label": ["Share %", "Share %"], "num": True},
        ],
        "anac": [
            {"key": "rpk_m", "label": ["RPK (mi)", "RPK (m)"], "num": True},
            {"key": "rpk_yoy", "label": ["RPK YoY %", "RPK YoY %"], "num": True, "kind": "pct"},
            {"key": "load_factor", "label": ["Ocupação %", "Load Factor %"], "num": True},
            {"key": "passengers_k", "label": ["Pax (mil)", "Pax (k)"], "num": True},
            {"key": "dom_rpk_share", "label": ["Share Dom. %", "Dom. Share %"], "num": True},
        ],
        "ans": [
            {"key": "medical_k", "label": ["Médico (mil)", "Medical (k)"], "num": True},
            {"key": "medical_yoy", "label": ["Médico YoY %", "Medical YoY %"], "num": True, "kind": "pct"},
            {"key": "dental_k", "label": ["Odonto (mil)", "Dental (k)"], "num": True},
            {"key": "medical_share", "label": ["Share Médico %", "Med. Share %"], "num": True},
        ],
        "anatel": [
            {"key": "mobile_k", "label": ["Móvel (mil)", "Mobile (k)"], "num": True},
            {"key": "mobile_share", "label": ["Share Móvel %", "Mob. Share %"], "num": True},
            {"key": "g5_share", "label": ["5G %", "5G %"], "num": True},
            {"key": "broadband_k", "label": ["Banda Larga (mil)", "Broadband (k)"], "num": True},
            {"key": "fiber_share", "label": ["Fibra %", "Fiber %"], "num": True},
        ],
        "anp": [
            {"key": "total_kboed", "label": ["Total (kboe/d)", "Total (kboe/d)"], "num": True},
            {"key": "total_yoy", "label": ["YoY %", "YoY %"], "num": True, "kind": "pct"},
            {"key": "oil_kbd", "label": ["Óleo (kbbl/d)", "Oil (kbbl/d)"], "num": True},
            {"key": "gas_mmcmd", "label": ["Gás (MMm³/d)", "Gas (MMm³/d)"], "num": True},
            {"key": "brazil_share", "label": ["Share BR %", "BR Share %"], "num": True},
        ],
    }[reg_id]

    for tid, info in meta_tables.items():
        pts = data.get("groups", {}).get(tid, {}).get("points", [])
        last = pts[-1] if pts else {}
        row = {
            "ticker": tid, "name": info["name"], "is_peer": info["is_peer"],
            "period": last["date"][:7] if last.get("date") else None,
        }
        if reg_id == "susep":
            obs_p = _extract_series(pts, "premiums_m", freq, "pct")
            obs_lr = _extract_series(pts, "loss_ratio", freq, "pp")
            row.update(
                premiums_m=last.get("premiums_m"), premiums_yoy=obs_p[-1]["yoy"] if obs_p else None,
                loss_ratio=last.get("loss_ratio"), loss_ratio_yoy=obs_lr[-1]["yoy"] if obs_lr else None,
                market_share=last.get("market_share"),
            )
        elif reg_id == "anac":
            obs_r = _extract_series(pts, "rpk_m", freq, "pct")
            row.update(
                rpk_m=last.get("rpk_m"), rpk_yoy=obs_r[-1]["yoy"] if obs_r else None,
                load_factor=last.get("load_factor"), passengers_k=last.get("passengers_k"),
                dom_rpk_share=last.get("dom_rpk_share"),
            )
        elif reg_id == "ans":
            obs_m = _extract_series(pts, "medical_k", freq, "pct")
            row.update(
                medical_k=last.get("medical_k"), medical_yoy=obs_m[-1]["yoy"] if obs_m else None,
                dental_k=last.get("dental_k"), medical_share=last.get("medical_share"),
            )
        elif reg_id == "anatel":
            row.update(
                mobile_k=last.get("mobile_k"), mobile_share=last.get("mobile_share"),
                g5_share=last.get("g5_share"), broadband_k=last.get("broadband_k"),
                fiber_share=last.get("fiber_share"),
            )
        elif reg_id == "anp":
            obs_t = _extract_series(pts, "total_kboed", freq, "pct")
            row.update(
                total_kboed=last.get("total_kboed"), total_yoy=obs_t[-1]["yoy"] if obs_t else None,
                oil_kbd=last.get("oil_kbd"), gas_mmcmd=last.get("gas_mmcmd"),
                brazil_share=last.get("brazil_share"),
            )
        rows.append(row)

    return {
        "sector": sec["id"], "label": sec["label"], "regulator": src, "status": "live",
        "columns": col_specs, "rows": rows, "source": src, "url": url,
        "as_of": data.get("as_of"), "ingested_at": ing, "stale": stale,
    }


def for_ticker(ticker: str, refresh: bool = False) -> dict:
    """Complete KPI dashboard payload for a B3 ticker (cards, monthly series, YoY table, peer overview, mapping)."""
    raw_t = ticker.strip().upper()
    canon = TICKER_ALIASES.get(raw_t, raw_t)

    if canon in UNAVAILABLE_TICKERS:
        info = UNAVAILABLE_TICKERS[canon]
        return {
            "ticker": canon, "requested_ticker": raw_t, "name": info["name"],
            "sector": info["sector"], "sector_label": SECTOR_BY_ID[info["sector"]]["label"],
            "status": "unavailable", "reason": info["reason"],
            "mapping": [m for m in ENTITY_MAP if m["ticker"] == canon],
            "cards": [], "series": [], "peers": None, "breakdown": [],
            "source": info["regulator"], "url": SOURCES_META[-1]["url"],
            "as_of": None, "ingested_at": None, "stale": False, "errors": [info["reason"]],
        }

    mappings = [m for m in ENTITY_MAP if m["ticker"] == canon]
    if not mappings:
        return {
            "ticker": canon, "requested_ticker": raw_t, "name": None,
            "sector": None, "sector_label": None, "status": "unmapped",
            "reason": (f"{canon} não está mapeado para um regulador setorial em SKPI. "
                       f"Tickers disponíveis: {', '.join(listed_tickers())}. / "
                       f"{canon} is not mapped to a Brazilian regulator in SKPI."),
            "mapping": [], "cards": [], "series": [], "peers": None, "breakdown": [],
            "source": None, "url": None, "as_of": None, "ingested_at": None, "stale": False, "errors": [],
        }

    cards: list[dict] = []
    series_list: list[dict] = []
    sources_used: list[str] = []
    urls_used: list[str] = []
    as_ofs: list[str] = []
    ingested: list[str] = []
    stale = False
    errors: list[str] = []
    breakdown: list[dict] = []
    peers = None
    primary = mappings[0]

    for m in mappings:
        reg_id = m["regulator_id"]
        try:
            data, ing, st, src, url = _load_regulator(reg_id, refresh=refresh)
        except SourceError as e:
            errors.append(f"{m['regulator']}: {e}")
            continue

        if src not in sources_used:
            sources_used.append(src)
        if url and url not in urls_used:
            urls_used.append(url)
        if ing:
            ingested.append(ing)
        stale = stale or bool(st)
        if data.get("as_of"):
            as_ofs.append(data["as_of"])

        if reg_id == "conab":
            for ckey in conab.TICKER_CROPS[canon]["crops"]:
                crop = data.get("crops", {}).get(ckey)
                if not crop:
                    continue
                pts = crop["points"]
                for mcode, field, pt, en, unit, yk in METRICS["conab"]:
                    sid = f"CONAB.{ckey}.{mcode}"
                    lbl = [f"{crop['label'][0]} — {pt}", f"{crop['label'][1]} — {en}"]
                    obs = _extract_series(pts, field, "A", yk)
                    if not obs:
                        continue
                    cards.append(_card_from_obs(sid, lbl, unit, "A", yk, obs, src, url, ing, st))
                    series_list.append({"id": sid, "label": lbl, "unit": unit, "freq": "A", "yoy_kind": yk,
                                        "source": src, "url": url, "ingested_at": ing, "stale": st, "obs": obs})
        else:
            grp = data.get("groups", {}).get(canon, {})
            pts = grp.get("points", [])
            reg_prefix = reg_id.upper()
            for mcode, field, pt, en, unit, yk in METRICS[reg_id]:
                sid = f"{reg_prefix}.{canon}.{mcode}"
                lbl = [pt, en]
                obs = _extract_series(pts, field, "M", yk)
                if not obs:
                    continue
                cards.append(_card_from_obs(sid, lbl, unit, "M", yk, obs, src, url, ing, st))
                series_list.append({"id": sid, "label": lbl, "unit": unit, "freq": "M", "yoy_kind": yk,
                                    "source": src, "url": url, "ingested_at": ing, "stale": st, "obs": obs})
            if reg_id == "susep" and grp.get("top_lines"):
                breakdown = grp["top_lines"]

        if peers is None:
            try:
                peers = sector_overview(m["sector"], refresh=False)
            except Exception:
                peers = None

    return {
        "ticker": canon,
        "requested_ticker": raw_t,
        "name": primary["name"],
        "sector": primary["sector"],
        "sector_label": SECTOR_BY_ID[primary["sector"]]["label"],
        "status": "ok" if cards else ("error" if errors else "empty"),
        "mapping": mappings,
        "cards": cards,
        "series": series_list,
        "peers": peers,
        "breakdown": breakdown,
        "source": " + ".join(sources_used) if sources_used else primary["regulator"],
        "url": urls_used[0] if urls_used else None,
        "as_of": max(as_ofs) if as_ofs else None,
        "ingested_at": min(ingested) if ingested else None,
        "stale": stale,
        "errors": errors,
    }


def listed_tickers() -> list[str]:
    """Deduplicated list of mapped non-peer B3 tickers in display order."""
    seen: list[str] = []
    for m in ENTITY_MAP:
        if not m["is_peer"] and m["ticker"] not in seen:
            seen.append(m["ticker"])
    return seen


def catalogue(sector: str | None = None, refresh: bool = False) -> dict:
    """Catalogue payload for GET /api/skpi (with optional live sector overview when `sector` is passed)."""
    tickers = []
    seen = set()
    for m in ENTITY_MAP:
        if m["is_peer"] or m["ticker"] in seen:
            continue
        seen.add(m["ticker"])
        tickers.append({
            "ticker": m["ticker"], "name": m["name"], "sector": m["sector"],
            "regulator": m["regulator"], "status": m["status"],
        })
    out: dict = {
        "sectors": SECTORS,
        "sources": SOURCES_META,
        "tickers": tickers,
        "aliases": TICKER_ALIASES,
        "entity_map": ENTITY_MAP,
        "series": series_catalogue(),
    }
    if sector:
        out["overview"] = sector_overview(sector, refresh=refresh)
    return out


# ------------------------------------------------------------------ HTTP route handlers

def h_catalogue(q: dict):
    sector = (q.get("sector") or "").strip().lower() or None
    refresh = q.get("refresh") in ("1", "true")
    return catalogue(sector=sector, refresh=refresh)


def h_series(q: dict, series_id: str):
    refresh = q.get("refresh") in ("1", "true")
    return get_series(series_id, refresh=refresh)


def h_ticker(q: dict, ticker: str):
    refresh = q.get("refresh") in ("1", "true")
    return for_ticker(ticker, refresh=refresh)


# IMPORTANT: /api/skpi/series/<id> MUST precede /api/skpi/<ticker>
ROUTES_GET = [
    (r"^/api/skpi$", h_catalogue),
    (r"^/api/skpi/series/([A-Za-z0-9:_.\-]+)$", h_series),
    (r"^/api/skpi/([A-Za-z0-9._\-]+)$", h_ticker),
]
