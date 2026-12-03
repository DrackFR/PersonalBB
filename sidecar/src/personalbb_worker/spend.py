"""Second Measure category panels (ALTD WP3, docs/altd.md section 5): public survey, card, payment and receipt panels
of consumer spending by category, for the US and Brazil. Catalogue, series (level or y/y), a y/y heatmap by region
and income cohorts; for_ticker() maps listed companies to the panels of their category.

Panel ids:
  US.FRED.<id>        Census retail sales by kind of business as mirrored by FRED (sources/fred.py, keyless CSV)
  US.CENSUS.<naics>   the same Census data from the econ module sources/census_retail.py, only when it exists
                      (found lazily with importlib.util.find_spec; agreed API monthly(codes, adjusted, years), meta)
  US.CARTS.W / .M     Chicago Fed CARTS weekly / monthly nowcast of retail sales ex autos (sources/carts.py)
  US.VISA.<id>        Visa Spending Momentum Index on FRED: breadth of spending growth, not a level of sales
  BR.STONE.<slug>     Stone Índice do Varejo by activity, Abrasel-Stone for restaurants (sources/stone_ivs.py)
  BR.PMC.<code>       IBGE PMC retail volume by activity (sources/sidra_pmc.py)
  BR.PIX.<section>    BCB Pix person-to-business payments by the receiver's CNAE section (sources/bcb_pix.py)
  COHORT.EHI.<sector>.<band>[.real]   NY Fed EHI spending y/y by household income band (sources/nyfed_ehi.py)

Honesty: none of these is company data. Every series carries its basis (survey / card / card_nowcast / payments /
receipts), kind, unit, provenance and bilingual notes; the Visa index is labelled breadth, Pix y/y is flagged as
inflated by adoption, CARTS as a nowcast.
"""

import importlib
import importlib.util
import random
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta

from . import admission, config, fixtures, store
from .net import SourceError
from .sources import bcb_pix, carts, fred, nyfed_ehi, sidra_pmc, stone_ivs

# One fetch window for every FRED panel (and the Census module). FRED counts it back from today, but a 10-year y/y
# window ends at the last observation (1-3 months before today) and its first month needs the month a year earlier:
# ten years, the base year and the publication lag.
FRED_YEARS = 12
MAX_IDS = 12
POOL = 4
CENSUS_MODULE = "personalbb_worker.sources.census_retail"
CENSUS_URL = "https://www.census.gov/retail/index.html"

REGIONS = {"US": ("Estados Unidos", "United States"), "BR": ("Brasil", "Brazil")}
CATEGORIES = {  # display order of the heatmap groups
    "total": ("Total e agregados", "Totals and aggregates"),
    "restaurants": ("Restaurantes e bares", "Restaurants and bars"),
    "general": ("Mercadorias em geral, clubes e atacarejo", "General merchandise, warehouse clubs, cash & carry"),
    "ecommerce": ("Comércio eletrônico", "E-commerce"),
    "grocery": ("Supermercados e alimentos", "Grocery and food stores"),
    "health": ("Farmácias e saúde", "Pharmacies and health"),
    "apparel": ("Vestuário e calçados", "Apparel and footwear"),
    "home": ("Casa, móveis e eletrônicos", "Home, furniture and electronics"),
    "building": ("Material de construção", "Building materials"),
    "leisure": ("Lazer, esporte e livros", "Leisure, sporting goods and books"),
    "fuel": ("Combustíveis", "Fuel"),
    "vehicles": ("Veículos e peças", "Vehicles and parts"),
    "other": ("Outros artigos", "Other goods"),
    "services": ("Serviços (Pix por seção)", "Services (Pix by section)"),
    "breadth": ("Amplitude do gasto (Visa)", "Spending breadth (Visa)"),
    "cohort": ("Coortes de renda", "Income cohorts"),
}

# FRED id -> (pt, en, category, seasonally adjusted). Checked live 2026-12-03: all current (advance RS* through
# 2026-10, MRTS* through 2026-09). Left out: MRTSSM45291USN (warehouse clubs, stopped), MRTSSM4522USS (404).
FRED_PANELS = {
    "RSAFS": ("Varejo e alimentação fora do lar — total (antecipado)", "Retail and food services — total (advance)", "total", True),
    "RSXFS": ("Varejo sem alimentação fora do lar (antecipado)", "Retail trade excl. food services (advance)", "total", True),
    "RSFSDP": ("Serviços de alimentação e bares (antecipado)", "Food services and drinking places (advance)", "restaurants", True),
    "MRTSSM7225USN": ("Restaurantes e outros locais de refeição", "Restaurants and other eating places", "restaurants", False),
    "RSGMS": ("Lojas de mercadorias em geral (antecipado)", "General merchandise stores (advance)", "general", True),
    "RSNSR": ("Varejo fora de loja (antecipado)", "Nonstore retailers (advance)", "ecommerce", True),
    "MRTSSM4541USS": ("Comércio eletrônico e venda por catálogo", "Electronic shopping and mail-order houses", "ecommerce", True),
    "RSDBS": ("Lojas de alimentos e bebidas (antecipado)", "Food and beverage stores (advance)", "grocery", True),
    "RSHPCS": ("Saúde e cuidados pessoais (antecipado)", "Health and personal care stores (advance)", "health", True),
    "MRTSSM44611USS": ("Farmácias e drogarias", "Pharmacies and drug stores", "health", True),
    "RSCCAS": ("Vestuário e acessórios (antecipado)", "Clothing and accessories stores (advance)", "apparel", True),
    "RSFHFS": ("Móveis e artigos para o lar (antecipado)", "Furniture and home furnishings stores (advance)", "home", True),
    "RSEAS": ("Eletrônicos e eletrodomésticos (antecipado)", "Electronics and appliance stores (advance)", "home", True),
    "RSBMGESD": ("Material de construção e jardinagem (antecipado)", "Building materials and garden dealers (advance)", "building", True),
    "RSSGHBMS": ("Esporte, hobby, música e livros (antecipado)", "Sporting goods, hobby, music and book stores (advance)", "leisure", True),
    "RSGASS": ("Postos de combustível (antecipado)", "Gasoline stations (advance)", "fuel", True),
}
VISA_PANELS = {
    "VISASMIHSA": ("Visa Spending Momentum — geral", "Visa Spending Momentum — headline"),
    "VISASMIDSA": ("Visa Spending Momentum — discricionário", "Visa Spending Momentum — discretionary"),
    "VISASMINSA": ("Visa Spending Momentum — não discricionário", "Visa Spending Momentum — non-discretionary"),
}
# NAICS code as Census writes it -> (pt, en, category); offered only when the Census module exists
CENSUS_PANELS = {
    "44X72": ("Varejo e alimentação fora do lar — total", "Retail and food services — total", "total"),
    "722": ("Serviços de alimentação e bares", "Food services and drinking places", "restaurants"),
    "452": ("Lojas de mercadorias em geral", "General merchandise stores", "general"),
    "452311": ("Clubes de compras e hipermercados", "Warehouse clubs and supercenters", "general"),
    "4541": ("Comércio eletrônico e venda por catálogo", "Electronic shopping and mail-order houses", "ecommerce"),
    "445": ("Lojas de alimentos e bebidas", "Food and beverage stores", "grocery"),
    "446": ("Saúde e cuidados pessoais", "Health and personal care stores", "health"),
    "44611": ("Farmácias e drogarias", "Pharmacies and drug stores", "health"),
    "448": ("Vestuário e acessórios", "Clothing and accessories stores", "apparel"),
}
STONE_CATEGORY = {"geral_restrito": "total", "geral_ampliado": "total", "sens_renda": "total", "sens_credito": "total",
                  "combustiveis": "fuel", "supermercados": "grocery", "vestuario": "apparel", "moveis_eletro": "home",
                  "farmacia": "health", "livros": "leisure", "construcao": "building", "outros": "other",
                  "restaurantes": "restaurants"}
PMC_CATEGORY = {"TOTAL": "total", "AMPLIADO": "total", "90671": "fuel", "90672": "grocery", "103154": "grocery",
                "90673": "apparel", "2759": "home", "31555": "home", "31556": "home", "103155": "health",
                "103156": "leisure", "103157": "home", "103158": "other", "103159": "vehicles", "2762": "building",
                "56741": "general"}
# Section R (arts, sports, recreation) is left out: until 2026-09 it was mostly betting operators (R$ 25-39 bi a month)
# and in 2026-10 it fell ~90% while K and M rose (seen live 2026-12-03): it does not measure leisure spending.
PIX_PANELS = {"TOTAL": "total", "G": "total", "I": "restaurants", "H": "services", "J": "services", "P": "services",
              "Q": "health", "S": "services"}

# ---------------------------------------------------------------- notes (bilingual) and provenance labels


def _n(pt: str, en: str) -> dict:
    return {"pt": pt, "en": en}


NOTE_CATEGORY = _n("Painel de categoria, não dados de uma empresa: for_ticker() só indica o setor mais próximo.",
                   "A category panel, not company data: for_ticker() only points to the closest category.")
NOTES = {
    "fred": [_n("Pesquisa oficial do Census (MARTS antecipado, depois MRTS) replicada pelo FRED: vendas declaradas pelas "
                "empresas, US$ milhões correntes; os meses recentes são revisados.",
                "Official Census survey (advance MARTS, then MRTS) mirrored by FRED: sales reported by firms, current "
                "US$ millions; recent months are revised.")],
    "census": [_n("Pesquisa oficial do Census (MRTS + MARTS antecipado), sem ajuste sazonal, US$ milhões correntes; "
                  "os meses recentes são revisados.",
                  "Official Census survey (MRTS + advance MARTS), not seasonally adjusted, current US$ millions; recent "
                  "months are revised.")],
    "visa": [_n("Visa Spending Momentum mede amplitude (parcela de consumidores gastando mais que há um ano; 100 = "
                "neutro), não o nível nem o crescimento das vendas. Em y/y o valor mostrado é (índice − 100) / 100.",
                "Visa Spending Momentum measures breadth (share of consumers spending more than a year ago; 100 = "
                "neutral), not the level or growth of sales. As y/y the value shown is (index − 100) / 100."),
             _n("Série com direitos da Visa no FRED: uso pessoal com citação, sem redistribuição.",
                "Visa copyrighted series on FRED: personal use with citation, no redistribution.")],
    "carts": [_n("CARTS é um nowcast do Chicago Fed (Census, painéis de cartão, fluxo em lojas, preços), não uma "
                 "medição direta: varejo e alimentação sem veículos, US$ milhões com ajuste sazonal, ritmo mensal.",
                 "CARTS is a Chicago Fed nowcast (Census, card panels, foot traffic, prices), not a direct measurement: "
                 "retail and food services ex autos, seasonally adjusted US$ millions at a monthly rate."),
              _n("© Chicago Fed (também no FRED): uso pessoal com citação, sem redistribuição.",
                 "© Chicago Fed (also on FRED): personal use with citation, no redistribution.")],
    "stone": [_n("Índice do Varejo Stone: volume deflacionado das vendas em lojas físicas capturadas pela Stone (cartão, "
                 "voucher e Pix), sem ajuste sazonal; é um índice, não valores, e cobre só a base de clientes da Stone. "
                 "A variação a/a é a publicada pela Stone.",
                 "Stone retail index: deflated volume of physical-store sales captured by Stone (cards, vouchers and "
                 "Pix), not seasonally adjusted; an index, not amounts, covering only Stone's merchant base. y/y as "
                 "published by Stone.")],
    "pmc": [_n("IBGE PMC: pesquisa oficial, volume de vendas (deflacionado), índice 2022 = 100 sem ajuste sazonal; a "
               "variação a/a é a publicada pelo IBGE.",
               "IBGE PMC: official survey, sales volume (deflated), index 2022 = 100, not seasonally adjusted; y/y as "
               "published by IBGE.")],
    "pix": [_n("Pix de pessoas para empresas pela seção CNAE do recebedor, R$ nominais: cresce também pela adoção do "
               "Pix (troca de cartão, boleto e dinheiro), então o a/a superestima o consumo. O último mês é provisório.",
               "Pix person-to-business payments by the receiver's CNAE section, nominal R$: they also grow with Pix "
               "adoption (replacing cards, boletos and cash), so y/y overstates spending. The latest month is "
               "provisional."),
            _n("As seções mudam quando recebedores trocam de CNAE ou de intermediário (em out/2026 a seção R, quase só "
               "casas de apostas, caiu ~90% e K e M subiram): compare com PMC e Stone antes de ler o a/a de uma seção.",
               "Sections move when receivers change CNAE or intermediary (in Oct-2026 section R, mostly betting "
               "operators, fell ~90% while K and M rose): check against PMC and Stone before reading a section's y/y.")],
    "ehi": [_n("NY Fed EHI: variação a/a do gasto por faixa de renda domiciliar, painel de recibos da Numerator (não "
               "cartão); real = deflacionado pelo CPI da categoria. Uso com citação.",
               "NY Fed EHI: y/y spending change by household income band, Numerator receipt panel (not cards); real = "
               "deflated by the category CPI. Use with citation.")],
}
SOURCE_LABEL = {"fred": "FRED (US Census)", "census": "US Census (MRTS/MARTS)", "visa": "FRED (Visa)",
                "carts": "Chicago Fed CARTS", "stone": "Stone (Índice do Varejo)", "pmc": "IBGE PMC (SIDRA)",
                "pix": "BCB (Pix por CNAE)", "ehi": "NY Fed EHI (Numerator)"}
SOURCE_URL = {"fred": "https://fred.stlouisfed.org/", "census": CENSUS_URL, "visa": "https://fred.stlouisfed.org/",
              "carts": carts.PAGE, "stone": stone_ivs.PAGE, "pmc": sidra_pmc.PAGE, "pix": bcb_pix.PAGE,
              "ehi": nyfed_ehi.PAGE}

# ---------------------------------------------------------------- ticker map (static, reviewable; primary first)

_US = {
    "restaurants": (["US.FRED.MRTSSM7225USN", "US.FRED.RSFSDP", "US.CENSUS.722", "US.CARTS.M", "US.VISA.VISASMIDSA"],
                    "MCD SBUX CMG WING DPZ YUM QSR DRI TXRH CAVA SHAK PZZA WEN JACK SG EAT CAKE BLMN DENN BROS DIN PTLO"),
    "warehouse": (["US.FRED.RSGMS", "US.CENSUS.452311", "US.CENSUS.452", "US.CARTS.M", "US.VISA.VISASMINSA"], "COST WMT BJ"),
    "general": (["US.FRED.RSGMS", "US.CENSUS.452", "US.CARTS.M", "US.VISA.VISASMINSA"], "TGT DG DLTR OLLI FIVE"),
    "department": (["US.FRED.RSGMS", "US.CENSUS.452", "US.FRED.RSCCAS", "US.CENSUS.448"], "M KSS DDS"),
    "ecommerce": (["US.FRED.MRTSSM4541USS", "US.FRED.RSNSR", "US.CENSUS.4541", "US.CARTS.M"], "AMZN EBAY ETSY CHWY"),
    "drugstores": (["US.FRED.MRTSSM44611USS", "US.FRED.RSHPCS", "US.CENSUS.44611", "US.CENSUS.446"], "CVS WBA"),
    "grocery": (["US.FRED.RSDBS", "US.CENSUS.445", "US.VISA.VISASMINSA"], "KR ACI SFM GO WMK IMKTA VLGEA"),
    "apparel": (["US.FRED.RSCCAS", "US.CENSUS.448", "US.VISA.VISASMIDSA"], "TJX ROST BURL GAP ANF AEO URBN BKE LULU BOOT"),
    "home_improvement": (["US.FRED.RSBMGESD", "US.CARTS.M"], "HD LOW FND TSCO"),
    "home_furnishings": (["US.FRED.RSFHFS", "US.FRED.MRTSSM4541USS", "US.VISA.VISASMIDSA"], "WSM RH ARHS W HVT LOVE"),
    "electronics": (["US.FRED.RSEAS", "US.VISA.VISASMIDSA"], "BBY GME"),
    "sporting": (["US.FRED.RSSGHBMS", "US.VISA.VISASMIDSA"], "DKS ASO"),
    "fuel": (["US.FRED.RSGASS", "US.VISA.VISASMINSA"], "CASY MUSA ARKO"),
    "visa": (["US.VISA.VISASMIHSA", "US.VISA.VISASMIDSA", "US.VISA.VISASMINSA", "US.CARTS.M", "US.FRED.RSAFS"], "V"),
    "card_networks": (["US.CARTS.M", "US.FRED.RSAFS", "US.VISA.VISASMIHSA", "US.CARTS.W"], "MA AXP SYF COF"),
}
_BR = {
    "moveis_eletro": (["BR.PMC.2759", "BR.STONE.moveis_eletro", "BR.PMC.31556", "BR.PMC.31555", "BR.PIX.G"], "MGLU3 BHIA3"),
    "vestuario": (["BR.PMC.90673", "BR.STONE.vestuario", "BR.PIX.G"], "LREN3 CEAB3 GUAR3 AZZA3 AMAR3"),
    "farmacia": (["BR.PMC.103155", "BR.STONE.farmacia", "BR.PIX.G"], "RADL3 PGMN3 PNVL3"),
    "atacarejo": (["BR.PMC.56741", "BR.PMC.90672", "BR.STONE.supermercados", "BR.PIX.G"], "ASAI3"),
    "supermercados": (["BR.PMC.103154", "BR.PMC.90672", "BR.STONE.supermercados", "BR.PMC.56741"], "PCAR3 GMAT3"),
    "combustiveis": (["BR.PMC.90671", "BR.STONE.combustiveis"], "VBBR3 UGPA3 RAIZ4"),
    "construcao": (["BR.PMC.2762", "BR.STONE.construcao", "BR.PMC.2759"], "LJQQ3"),
    "outros": (["BR.PMC.103158", "BR.STONE.outros"], "PETZ3 AUAU3 SBFG3 VIVA3"),
    "restaurantes": (["BR.STONE.restaurantes", "BR.PIX.I"], "ZAMP3 ARCO.US"),
    "adquirencia": (["BR.STONE.geral_ampliado", "BR.STONE.geral_restrito", "BR.PIX.TOTAL", "BR.PMC.AMPLIADO"], "STNE.US PAGS.US"),
    "educacao": (["BR.PIX.P"], "COGN3 YDUQ3 ANIM3 CSED3 SEER3"),
    "saude": (["BR.PIX.Q"], "RDOR3 FLRY3 DASA3"),
}


def _ticker_map() -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for groups, us in ((_US, True), (_BR, False)):
        for ids, names in groups.values():
            for t in names.split():
                key = t if "." in t or not us else f"{t}.US"
                out.setdefault(key, [])
                out[key] += [i for i in ids if i not in out[key]]
    return out


TICKERS = _ticker_map()

# ---------------------------------------------------------------- small date helpers


def _month_end(ym: str) -> str:
    y, m = int(ym[:4]), int(ym[5:7])
    return (date(y + (m == 12), m % 12 + 1, 1) - timedelta(days=1)).isoformat()


def _shift_ym(ym: str, k: int) -> str:
    i = int(ym[:4]) * 12 + int(ym[5:7]) - 1 + k
    return f"{i // 12:04d}-{i % 12 + 1:02d}"


def _year_before(d: str, freq: str, have: dict) -> str:
    """The date a y/y compares with: the same month a year earlier (M), the same calendar day if it is a point
    (CARTS weeks end on the 7th/14th/21st/28th) else 364 days earlier (W / D)."""
    if freq == "M":
        return _month_end(f"{int(d[:4]) - 1:04d}-{d[5:7]}")
    same = f"{int(d[:4]) - 1:04d}{d[4:]}"
    if same in have:
        return same
    return (date.fromisoformat(d) - timedelta(days=364)).isoformat()


def yoy_points(points: list, freq: str = "M", kind: str = "flow") -> list:
    """Pure: [[end, y/y decimal or None]] for a series. Growth series are returned as they are (never
    re-differenced); a missing, zero or negative base gives None."""
    if kind == "growth":
        return [[d, v] for d, v in points]
    have = {d: v for d, v in points}
    out = []
    for d, v in points:
        base = have.get(_year_before(d, freq, have))
        out.append([d, round(v / base - 1, 6) if v is not None and base is not None and base > 0 else None])
    return out


def breadth_points(points: list) -> list:
    """Pure: Visa SMI -> (index − 100) / 100 (share of momentum above neutral), labelled 'breadth', not growth."""
    return [[d, None if v is None else round((v - 100) / 100, 6)] for d, v in points]


def monthly_mean(points: list, need: int = 4) -> list:
    """Pure: weekly points -> [[month end, mean]] of the months with at least `need` weekly values."""
    by: dict[str, list[float]] = {}
    for d, v in points:
        if v is not None:
            by.setdefault(d[:7], []).append(v)
    return [[_month_end(ym), round(sum(vs) / len(vs), 3)] for ym, vs in sorted(by.items()) if len(vs) >= need]


def trim(points: list, years: int) -> list:
    """Pure: the points of the last `years` years, counted back from the newest point."""
    if not points:
        return []
    last = points[-1][0]
    cut = f"{int(last[:4]) - years:04d}{last[4:]}"
    return [p for p in points if p[0] > cut]


def _clean(points: list) -> list:
    """Ascending, unique dates (the last value of a repeated date wins)."""
    by = {}
    for d, v in points:
        by[d] = v
    return [[d, by[d]] for d in sorted(by)]


# ---------------------------------------------------------------- registry


def _census():
    """The econ session's Census module when it exists and offers the agreed monthly() (docs/altd.md section 5), else
    None (an older module with only levels() counts as missing: the FRED mirrors serve)."""
    try:
        if importlib.util.find_spec(CENSUS_MODULE) is None:
            return None
        mod = importlib.import_module(CENSUS_MODULE)
    except Exception:  # noqa: BLE001 — a broken or half-landed module must not take the panels down
        return None
    return mod if callable(getattr(mod, "monthly", None)) else None


def _spec(pid, region, category, label, basis, freq, kind, unit, provider, arg, heatmap=True, measure="yoy") -> dict:
    return {"id": pid, "region": region, "category": category, "label": list(label), "basis": basis, "freq": freq,
            "kind": kind, "unit": unit, "provider": provider, "arg": arg, "heatmap": heatmap, "measure": measure,
            "source": SOURCE_LABEL[provider]}


def _static_panels() -> list[dict]:
    out = []
    for fid, (pt, en, cat, sa) in FRED_PANELS.items():
        out.append(_spec(f"US.FRED.{fid}", "US", cat, (pt + ("" if sa else " (sem ajuste sazonal)"),
                                                     en + ("" if sa else " (not seasonally adjusted)")),
                         "survey", "M", "flow", "usd_mn", "fred", fid))
    out.append(_spec("US.CARTS.W", "US", "total", ("CARTS semanal — varejo e alimentação sem veículos (nowcast)",
                                                    "CARTS weekly — retail and food services ex autos (nowcast)"),
                     "card_nowcast", "W", "level", "usd_mn_monthly_rate", "carts", "W", heatmap=False))
    out.append(_spec("US.CARTS.M", "US", "total", ("CARTS mensal — varejo e alimentação sem veículos (nowcast)",
                                                    "CARTS monthly — retail and food services ex autos (nowcast)"),
                     "card_nowcast", "M", "flow", "usd_mn", "carts", "M"))
    for vid, (pt, en) in VISA_PANELS.items():
        out.append(_spec(f"US.VISA.{vid}", "US", "breadth", (pt, en), "card", "M", "level", "index_100_neutral",
                         "visa", vid, measure="breadth"))
    for slug, (_, pt, en, _pmc) in stone_ivs.ACTIVITIES.items():
        out.append(_spec(f"BR.STONE.{slug}", "BR", STONE_CATEGORY.get(slug, "other"), (f"Stone — {pt}", f"Stone — {en}"),
                         "card", "M", "flow", "index", "stone", slug))
    for code, (_, pt, en) in sidra_pmc.CODES.items():
        out.append(_spec(f"BR.PMC.{code}", "BR", PMC_CATEGORY.get(code, "other"), (f"PMC — {pt}", f"PMC — {en}"),
                         "survey", "M", "flow", "index_2022_100", "pmc", code))
    for sec, cat in PIX_PANELS.items():
        pt, en = ("Todas as seções", "All sections") if sec == "TOTAL" else bcb_pix.SECTIONS[sec]
        out.append(_spec(f"BR.PIX.{sec}", "BR", cat, (f"Pix P2B — {pt}", f"Pix P2B — {en}"), "payments", "M", "flow",
                         "brl", "pix", sec))
    for sector, (_, spt, sen) in nyfed_ehi.SECTORS.items():
        for real in (False, True):
            for band, (_, bpt, ben) in nyfed_ehi.BANDS.items():
                suffix = ".real" if real else ""
                mpt, men = ("real", "real") if real else ("nominal", "nominal")
                out.append(_spec(f"COHORT.EHI.{sector}.{band}{suffix}", "US", "cohort",
                                 (f"EHI {spt} ({mpt}) — {bpt}", f"EHI {sen} ({men}) — {ben}"), "receipts", "M", "growth",
                                 "decimal", "ehi", (sector, band, real), heatmap=False, measure="growth"))
    return out


STATIC = _static_panels()


def panels() -> dict[str, dict]:
    """Every panel id -> its spec (Census panels only when the Census module exists)."""
    out = {p["id"]: p for p in STATIC}
    if _census() is not None:
        for code, (pt, en, cat) in CENSUS_PANELS.items():
            pid = f"US.CENSUS.{code}"
            out[pid] = _spec(pid, "US", cat, (f"{pt} (Census, sem ajuste sazonal)", f"{en} (Census, not seasonally adjusted)"),
                             "survey", "M", "flow", "usd_mn", "census", code)
    return out


def _spec_of(panel_id: str, reg: dict | None = None) -> dict:
    reg = reg if reg is not None else panels()
    pid = str(panel_id or "").strip()
    if pid not in reg:
        if pid.startswith("US.CENSUS."):
            raise LookupError(f"{pid}: módulo Census ainda não instalado (use US.FRED.*) / Census module not installed yet "
                              "(use US.FRED.*)")
        raise LookupError(f"painel desconhecido {pid} / unknown panel {pid}")
    return reg[pid]


# ---------------------------------------------------------------- loaders (one per provider)


def _synthetic(seed: str, freq: str, base: float, drift: float, noise: float, start: str = "2015-01") -> list:
    """Deterministic monthly points from `start` to the last complete month (fixtures mode)."""
    rng = random.Random(seed)
    today = date.today()
    last = _shift_ym(f"{today.year:04d}-{today.month:02d}", -1)
    out, ym, level = [], start, base
    while ym <= last:
        level *= 1 + drift + rng.gauss(0, noise)
        out.append([_month_end(ym), round(level, 3)])
        ym = _shift_ym(ym, 1)
    return out


def _fixture_meta() -> dict:
    return {"source": fixtures.SOURCE, "url": None, "fetched_at": None, "stale": False, "fixture": True}


def _load_fred(fid: str, visa: bool = False) -> dict:
    if config.MODE == "fixtures":  # first: fred.series raises in fixtures mode without a key
        pts = ([[d, round(100 + random.Random(f"visa:{fid}:{d}").gauss(0.5, 1.5), 2)]
                for d, _ in _synthetic(fid, "M", 1, 0, 0)] if visa else _synthetic(f"fred:{fid}", "M", 50000, 0.003, 0.01))
        return {"points": pts, **_fixture_meta()}
    got = fred.series(fid, FRED_YEARS)
    pts = []
    for o in got.get("obs") or []:
        d, v = str(o.get("date") or ""), o.get("value")
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", d):
            pts.append([_month_end(d[:7]), None if v is None else float(v)])
    if not any(v is not None for _, v in pts):
        err = got.get("error")
        raise SourceError("FRED", f"{fid}: sem observações / no observations" + (f" ({err})" if err else ""))
    return {"points": _clean(pts), "source": got.get("source") or "FRED", "url": f"https://fred.stlouisfed.org/series/{fid}",
            "fetched_at": got.get("ingested_at"), "stale": bool(got.get("stale")), "fixture": False}


def _load_census(code: str) -> dict:
    mod = _census()
    if mod is None:
        raise LookupError("módulo Census ainda não instalado / Census module not installed yet")
    if config.MODE == "fixtures":
        return {"points": _synthetic(f"census:{code}", "M", 40000, 0.003, 0.02), **_fixture_meta()}
    try:
        got = mod.monthly([code], adjusted=False, years=FRED_YEARS)
        if not isinstance(got, dict):  # None, [] or "" too: the module failed, not "Census has no data"
            raise SourceError("Census", f"census_retail: monthly() respondeu {type(got).__name__}, não um dict / "
                                        f"monthly() answered a {type(got).__name__}, not a dict")
        pts = [[_month_end(str(ym)[:7]), None if v is None else float(v)] for ym, v in got.get(code) or []
               if re.fullmatch(r"\d{4}-\d{2}", str(ym)[:7])]
    except SourceError:
        raise
    except Exception as e:  # noqa: BLE001 — like the import in _census(): a half-landed module (a stub, a parse bug,
        # an answer of another shape) is a provider error of its own panels, not of the whole heatmap or series request
        raise SourceError("Census", f"census_retail: {type(e).__name__}: {e}") from None
    if not any(v is not None for _, v in pts):
        raise LookupError(f"Census {code}: sem dados / no data")
    return {"points": _clean(pts), "source": "US Census (MRTS/MARTS)", "url": CENSUS_URL, **_census_provenance(mod),
            "fixture": False}


def _census_provenance(mod) -> dict:
    """{"fetched_at", "stale"} of the not-adjusted series monthly() just read: census_retail.levels() reports the
    download time of its MRTS / MARTS files and whether an old copy is served because census.gov failed (its _mem and
    cached files are warm after monthly()). Unknown (an older module, an error): None / False."""
    if callable(getattr(mod, "levels", None)):
        try:
            info = mod.levels()[1]
            fetched = info.get("fetched_at")
            return {"fetched_at": fetched if isinstance(fetched, str) and fetched else None,
                    "stale": bool(info.get("stale"))}
        except Exception:  # noqa: BLE001 — provenance only: the points already came from monthly()
            pass
    return {"fetched_at": None, "stale": False}


def _load_carts(which: str) -> dict:
    got = carts.data()
    pts = got["weekly"] if which == "W" else got["monthly"]
    if not pts:
        raise LookupError("CARTS sem dados / CARTS without data")
    # nowcast_from: the first month Census has not published yet (its weeks too are CARTS estimates only)
    out = {"points": _clean([[d, v] for d, v in pts]), "source": got["source"], "url": got.get("url") or carts.PAGE,
           "fetched_at": got.get("fetched_at"), "stale": bool(got.get("stale")), "fixture": bool(got.get("fixture")),
           "nowcast_from": got.get("nowcast_from")}
    if got.get("origin") == "fred":
        out["origin_note"] = _n("Arquivo do Chicago Fed indisponível: valores semanais do FRED (CARTS).",
                                "Chicago Fed file unavailable: weekly values from FRED (CARTS).")
    return out


def _load_stone(slug: str) -> dict:
    got = stone_ivs.data()
    act = (got.get("activities") or {}).get(slug)
    if not act or not act.get("points"):
        raise LookupError(f"Stone sem a atividade {slug} / Stone without activity {slug}")
    url = (got.get("files") or {}).get("abrasel" if slug == "restaurantes" else "ivs") or stone_ivs.PAGE
    kept = (got.get("kept") or {}).get(slug)  # its file failed at the last refresh: an older copy, downloaded then
    return {"points": _clean(act["points"]), "yoy_published": act.get("yoy") or [], "source": got["source"],
            "url": url, "fetched_at": kept or got.get("fetched_at"), "stale": bool(got.get("stale") or kept),
            "fixture": bool(got.get("fixture"))}


def _load_pmc(code: str) -> dict:
    got = sidra_pmc.series(code)
    return {"points": _clean(got["points"]), "yoy_published": got.get("yoy") or [], "source": got["source"],
            "url": got["url"], "fetched_at": got.get("fetched_at"), "stale": bool(got.get("stale")),
            "fixture": bool(got.get("fixture"))}


def _load_pix(section: str) -> dict:
    got = bcb_pix.series(section)
    return {"points": _clean(got["points"]), "provisional_from": got.get("provisional_from"), "source": got["source"],
            "url": got["url"], "fetched_at": got.get("fetched_at"), "stale": bool(got.get("stale")),
            "fixture": bool(got.get("fixture"))}


def _load_ehi(arg) -> dict:
    sector, band, real = arg
    got = nyfed_ehi.cohort(sector, real)
    pts = next((s["points"] for s in got["series"] if s["band"] == band), [])
    if not pts:
        raise LookupError(f"EHI sem {sector}/{band} / EHI without {sector}/{band}")
    return {"points": _clean(pts), "source": got["source"], "url": got["url"], "fetched_at": got.get("fetched_at"),
            "stale": bool(got.get("stale")), "fixture": bool(got.get("fixture")), "band_def": got["band_def"]}


def _load(spec: dict) -> dict:
    p, arg = spec["provider"], spec["arg"]
    if p in ("fred", "visa"):
        return _load_fred(arg, visa=p == "visa")
    return {"census": _load_census, "carts": _load_carts, "stone": _load_stone, "pmc": _load_pmc, "pix": _load_pix,
            "ehi": _load_ehi}[p](arg)


def _assemble(spec: dict, got: dict, years: int | None) -> dict:
    out = {k: spec[k] for k in ("id", "label", "region", "category", "freq", "kind", "basis", "unit", "measure")}
    pts = got["points"] if years is None else trim(got["points"], years)
    notes = [NOTE_CATEGORY, *NOTES[spec["provider"]]] + ([got["origin_note"]] if got.get("origin_note") else [])
    out.update({"points": pts, "source": got["source"], "url": got.get("url"), "fetched_at": got.get("fetched_at"),
                "stale": bool(got.get("stale")), "fixture": bool(got.get("fixture")), "notes": notes,
                "tickers": tickers_of(spec["id"])})
    for k in ("nowcast_from", "provisional_from", "band_def"):
        if got.get(k):
            out[k] = got[k]
    if got.get("yoy_published"):
        out["yoy_published"] = got["yoy_published"] if years is None else trim(got["yoy_published"], years)
    return out


def _years(years, lo: int = 1, hi: int = 20) -> int:
    try:
        y = int(years)
    except (TypeError, ValueError):
        raise ValueError(f"years: inteiro de {lo} a {hi} / years: an integer from {lo} to {hi}") from None
    if not lo <= y <= hi:
        raise ValueError(f"years: de {lo} a {hi} / years: from {lo} to {hi}")
    return y


def series(panel_id: str, years: int = 10) -> dict:
    """One panel: {"id", "label": [pt, en], "region", "category", "freq", "kind", "basis", "unit", "measure",
    "points": [[end, value]], "source", "url", "fetched_at", "stale", "fixture", "notes": [{"pt", "en"}],
    "tickers"} plus "nowcast_from" (CARTS), "provisional_from" (Pix), "yoy_published" (Stone, PMC), "band_def"
    (EHI). LookupError for an unknown id or no data, SourceError when the provider fails without a cached copy."""
    years = _years(years)
    spec = _spec_of(panel_id)
    return _assemble(spec, _load(spec), years)


def values(s: dict, growth: str = "yoy", full: list | None = None) -> tuple[list, str]:
    """Pure: (points, measure) of an assembled series for growth=level|yoy. y/y prefers the provider's published
    change (Stone, PMC); Visa gives breadth; growth series stay as they are. `full` = the untrimmed points, so the
    first year of a trimmed window still has its base."""
    if growth == "level" or s["kind"] == "growth":
        return [[d, v] for d, v in s["points"]], ("growth" if s["kind"] == "growth" else "level")
    if s.get("measure") == "breadth":
        return breadth_points(s["points"]), "breadth"
    calc = dict(map(tuple, yoy_points(full if full is not None else s["points"], s["freq"], s["kind"])))
    pub = dict(map(tuple, s.get("yoy_published") or []))
    return [[d, pub[d] if pub.get(d) is not None else calc.get(d)] for d, _ in s["points"]], "yoy"


# ---------------------------------------------------------------- catalogue, ticker map


def tickers_of(panel_id: str) -> list[str]:
    return sorted(t for t, ids in TICKERS.items() if panel_id in ids)


def _norm_sec(sec: str) -> str:
    s = str(sec or "").strip().upper()
    if ":" in s:
        s = s.split(":", 1)[1]
    if s.endswith(".SA"):
        s = s[:-3]
    if not s or re.fullmatch(r"[A-Z]{4}\d{1,2}", s):
        return s
    return s if "." in s else f"{s}.US"


def for_ticker(sec: str) -> list[str]:
    """Static map: a security as the UI sends it ('WING.US', 'MGLU3'; also 'WING', 'MGLU3.SA') -> panel ids of its
    category, primary first; [] for an unmapped name. US.CENSUS ids only when the Census module exists."""
    reg = panels()
    return [i for i in TICKERS.get(_norm_sec(sec), []) if i in reg]


def catalog() -> dict:
    """{"regions", "categories", "panels": [{"id", "region", "category", "label", "basis", "freq", "kind", "unit",
    "measure", "heatmap", "tickers", "source"}], "cohorts", "sources", "notes", "fixture"} — no network."""
    reg = panels()
    rows = [{**{k: p[k] for k in ("id", "region", "category", "label", "basis", "freq", "kind", "unit", "measure",
                                    "heatmap", "source")}, "tickers": tickers_of(p["id"])}
            for p in reg.values() if p["provider"] != "ehi"]
    providers = list(dict.fromkeys(p["provider"] for p in reg.values()))
    return {
        "regions": [{"id": k, "label": list(v)} for k, v in REGIONS.items()],
        "categories": [{"id": k, "label": list(v)} for k, v in CATEGORIES.items()],
        "panels": rows,
        "cohorts": [{"id": "EHI", "label": ["NY Fed EHI — gasto por faixa de renda", "NY Fed EHI — spending by income band"],
                     "sectors": list(nyfed_ehi.SECTORS), "bands": list(nyfed_ehi.BANDS),
                     "sector_labels": {k: [v[1], v[2]] for k, v in nyfed_ehi.SECTORS.items()},
                     "band_labels": {k: [v[1], v[2]] for k, v in nyfed_ehi.BANDS.items()},
                     "measures": ["nominal", "real"], "band_def": nyfed_ehi.BAND_DEF, "basis": "receipts",
                     "id_pattern": "COHORT.EHI.<sector>.<band>[.real]"}],
        "census": _census() is not None,
        "sources": [{"id": p, "label": SOURCE_LABEL[p], "url": SOURCE_URL[p]} for p in providers],
        "notes": [NOTE_CATEGORY],
        "fixture": config.MODE == "fixtures",
    }


# ---------------------------------------------------------------- heatmap


def _monthly_yoy(spec: dict, s: dict) -> dict[str, float | None]:
    """{YYYY-MM: y/y (or breadth)} of an assembled, untrimmed series, by calendar month."""
    if spec["freq"] == "W":
        s = {**s, "points": monthly_mean(s["points"]), "freq": "M", "yoy_published": []}
    vals, _ = values(s, "yoy")
    return {d[:7]: v for d, v in vals}


def _row(spec: dict) -> dict:
    """One heatmap row (y/y by month, untrimmed) or the error; runs in a pool thread."""
    try:
        s = _assemble(spec, _load(spec), None)
        return {"spec": spec, "series": s, "yoy": _monthly_yoy(spec, s)}
    except (LookupError, ValueError, SourceError) as e:
        return {"spec": spec, "error": str(e)}
    finally:
        store.close()


def heatmap(region: str = "US", months: int = 13) -> dict:
    """{"region", "months": ["YYYY-MM"...], "rows": [{"id", "label", "category", "basis", "measure", "yoy": [...],
    "latest", "latest_month", "tickers", "stale"}], "categories", "sources", "notes", "errors", "fixture"}: y/y per
    month (same month a year earlier, or the provider's published y/y) for every panel of the region, grouped by
    category; None where a month is missing. Cohorts and the weekly CARTS series are left out (cohorts route; CARTS
    monthly is the same data). SourceError when no panel answers."""
    region = str(region or "").upper()
    if region not in REGIONS:
        raise ValueError(f"region: {' | '.join(REGIONS)} / region: {' | '.join(REGIONS)}")
    months = int(months)
    if not 1 <= months <= 36:
        raise ValueError("months: de 1 a 36 / months: from 1 to 36")
    specs = [p for p in panels().values() if p["region"] == region and p["heatmap"]]
    with ThreadPoolExecutor(max_workers=POOL) as pool:
        done = list(pool.map(admission.carry(_row), specs))
    ok = [r for r in done if "error" not in r]
    errors = [{"id": r["spec"]["id"], "error": r["error"]} for r in done if "error" in r]
    ends = [ym for r in ok for ym, v in r["yoy"].items() if v is not None]
    if not ends:
        raise SourceError("spend", "nenhum painel respondeu / no panel answered: "
                          + "; ".join(e["error"] for e in errors[:3]))
    last = max(ends)
    axis = [_shift_ym(last, -k) for k in range(months - 1, -1, -1)]
    order = {c: i for i, c in enumerate(CATEGORIES)}
    rows = []
    for r in sorted(done, key=lambda r: order.get(r["spec"]["category"], 99)):
        spec = r["spec"]
        base = {"id": spec["id"], "label": spec["label"], "category": spec["category"], "basis": spec["basis"],
                "measure": spec["measure"], "unit": spec["unit"], "tickers": tickers_of(spec["id"])}
        if "error" in r:
            rows.append({**base, "yoy": [None] * len(axis), "latest": None, "latest_month": None, "error": r["error"]})
            continue
        cells = [r["yoy"].get(ym) for ym in axis]
        k = max((i for i, v in enumerate(cells) if v is not None), default=None)
        s = r["series"]
        rows.append({**base, "yoy": cells, "latest": cells[k] if k is not None else None,
                     "latest_month": axis[k] if k is not None else None, "stale": s["stale"],
                     **({"provisional_from": s["provisional_from"][:7]} if s.get("provisional_from") else {}),
                     **({"nowcast_from": s["nowcast_from"][:7]} if s.get("nowcast_from") else {})})
    sources: dict[str, dict] = {}
    for r in ok:
        s, prov = r["series"], r["spec"]["provider"]
        cur = sources.setdefault(prov, {"id": prov, "label": s["source"], "url": SOURCE_URL[prov],
                                        "fetched_at": s.get("fetched_at"), "stale": False})
        cur["stale"] = cur["stale"] or s["stale"]
        if s.get("fetched_at") and (not cur["fetched_at"] or s["fetched_at"] < cur["fetched_at"]):
            cur["fetched_at"] = s["fetched_at"]  # the oldest copy behind the table
    provs = list(dict.fromkeys(r["spec"]["provider"] for r in ok))
    notes = [NOTE_CATEGORY,
             _n("Cada célula é a variação sobre o mesmo mês do ano anterior (a publicada pela fonte, quando existe); "
                "vazia quando falta o mês ou a base.",
                "Each cell is the change on the same month a year earlier (the source's published one when it exists); "
                "empty when the month or its base is missing.")]
    for p in provs:
        notes += NOTES[p]
    return {"region": region, "months": axis, "rows": rows,
            "categories": [{"id": k, "label": list(v)} for k, v in CATEGORIES.items()
                           if any(row["category"] == k for row in rows)],
            "sources": list(sources.values()), "notes": notes, "errors": errors,
            "fixture": config.MODE == "fixtures" or any(r["series"]["fixture"] for r in ok)}


# ---------------------------------------------------------------- cohorts


def cohorts(sector: str = "retail", real: bool = False) -> dict:
    """{"sector", "measure", "band_def", "series": [{"band": "low"|"middle"|"high", "label", "points": [[end, yoy]]}],
    "source", "url", "through", "fetched_at", "stale", "fixture", "sources", "notes"} from the NY Fed EHI."""
    got = nyfed_ehi.cohort(sector, bool(real))
    return {**got, "sources": [{"id": "ehi", "label": got["source"], "url": got["url"], "fetched_at": got.get("fetched_at"),
                                "stale": bool(got.get("stale"))}],
            "notes": [*NOTES["ehi"], _n("Faixas: " + nyfed_ehi.BAND_DEF, "Bands: " + nyfed_ehi.BAND_DEF)]}


# ---------------------------------------------------------------- routes


def _int_param(q: dict, name: str, default: int, lo: int, hi: int) -> int:
    raw = q.get(name)
    if raw in (None, ""):
        return default
    try:
        n = int(raw)
    except ValueError:
        raise ValueError(f"{name}: inteiro de {lo} a {hi} / {name}: an integer from {lo} to {hi}") from None
    if not lo <= n <= hi:
        raise ValueError(f"{name}: de {lo} a {hi} / {name}: from {lo} to {hi}")
    return n


def h_catalog(q):
    """SPEND: the category spending panels (US and Brazil), regions, categories, income cohorts and the tickers each
    panel is mapped to. No parameters, no network."""
    return catalog()


def h_series(q):
    """SPEND: one or more category spending panels as levels or y/y.

    q: ids= comma-separated panel ids, up to 12 (US.FRED.RSFSDP, BR.STONE.vestuario, BR.PIX.G, COHORT.EHI.retail.low);
    growth= yoy|level (default yoy); years= 1–10 (default 5)"""
    ids = list(dict.fromkeys(s.strip() for s in str(q.get("ids") or "").split(",") if s.strip()))
    if not ids:
        raise ValueError("ids: informe ao menos um painel / ids: give at least one panel")
    if len(ids) > MAX_IDS:
        raise ValueError(f"ids: no máximo {MAX_IDS} / ids: at most {MAX_IDS}")
    growth = str(q.get("growth") or "yoy").lower()
    if growth not in ("yoy", "level"):
        raise ValueError("growth: yoy | level")
    years = _int_param(q, "years", 5, 1, 10)
    reg = panels()
    out, errors, sources = [], [], {}
    for pid in ids:
        try:
            spec = _spec_of(pid, reg)
            got = _load(spec)
            s = _assemble(spec, got, years)
            vals, measure = values(_assemble(spec, got, None), growth)
            s["values"], s["values_measure"] = trim(vals, years), measure
            out.append(s)
        except (LookupError, ValueError, SourceError) as e:
            errors.append({"id": pid, "error": str(e)})
            continue
        src = sources.setdefault(spec["provider"], {"id": spec["provider"], "label": s["source"], "url": SOURCE_URL[spec["provider"]],
                                                    "fetched_at": s.get("fetched_at"), "stale": False})
        src["stale"] = src["stale"] or s["stale"]
    return {"series": out, "errors": errors, "growth": growth, "years": years, "sources": list(sources.values()),
            "notes": [NOTE_CATEGORY], "fixture": config.MODE == "fixtures" or any(s["fixture"] for s in out)}


def h_heatmap(q):
    """SPEND: y/y heatmap of every category panel of a region, by month, grouped by category.

    q: region= US|BR (default US); months= 1–36 (default 13)"""
    region = str(q.get("region") or "US").upper()
    if region not in REGIONS:
        raise ValueError("region: US | BR")
    return heatmap(region, _int_param(q, "months", 13, 1, 36))


def h_cohorts(q):
    """SPEND: NY Fed EHI spending y/y by household income band (low / middle / high) for one sector.

    q: sector= retail|food|gas (default retail); real= 0|1 (default 0: nominal)"""
    sector = str(q.get("sector") or "retail").lower()
    if sector not in nyfed_ehi.SECTORS:
        raise ValueError("sector: retail | food | gas")
    real = str(q.get("real") or "0")
    if real not in ("0", "1"):
        raise ValueError("real: 0 | 1")
    return cohorts(sector, real == "1")


ROUTES_GET = [
    (r"^/api/spend/catalog$", h_catalog),
    (r"^/api/spend/series$", h_series),
    (r"^/api/spend/heatmap$", h_heatmap),
    (r"^/api/spend/cohorts$", h_cohorts),
]
ROUTES_POST = []
