"""Stone Índice do Varejo (IVS) and Índice Abrasel-Stone: monthly Brazilian retail sales volume by activity from Stone's
acquiring data (cards, vouchers and Pix at physical stores), keyless (checked live 2026-12-03).

The CSVs are linked from https://conteudo.stone.com.br/indice-do-varejo/ (no stated data licence; attribute "Índice do
Varejo Stone" and Abrasel): dataset_de_divulgacao_<mês>_<ano>.csv (comma, dot decimals) and
indice-abrasel-stone-<mês>-<ano>.csv (semicolon, decimal commas). Each file carries the whole history (2022-01 on)
for Brazil, the 27 UFs and regions: mes, indice_stone (deflated volume index, not seasonally adjusted),
indice_stone_yoy_change (%), the seasonally adjusted index and its m/m change, 'uf / país', 'setor de atividade'.
Activity names follow IBGE's PMC classification (c85), so each one pairs with a BR.PMC code. The URL scheme is
undocumented: links are scraped from the page (canary), with the upload-path pattern as a fallback. Stone revises
history at every release; IVS comes out ~11 days after the month, Abrasel-Stone ~27 days.
"""

import csv
import io
import json
import random
import re
import unicodedata
import urllib.parse
from datetime import date, timedelta

from .. import config, fixtures, net, store
from ..kvcache import cached
from ..net import SourceError

SOURCE = "Stone"
PAGE = "https://conteudo.stone.com.br/indice-do-varejo/"
UPLOADS = "https://conteudo.stone.com.br/wp-content/uploads"
TTL = 12 * 3600
MIN_GAP = 1.0
net.MIN_INTERVAL.setdefault(SOURCE, MIN_GAP)
KEY = "spend:stone:v1"

# slug -> (Stone's activity name, normalised; pt; en; matching PMC panel code)
ACTIVITIES = {
    "geral_restrito": ("geral restrito", "Varejo restrito (todas as atividades)", "Retail, narrow (all activities)", "TOTAL"),
    "geral_ampliado": ("geral ampliado", "Varejo ampliado (todas as atividades)", "Retail, broad (all activities)", "AMPLIADO"),
    "combustiveis": ("combustiveis e lubrificantes", "Combustíveis e lubrificantes", "Fuel and lubricants", "90671"),
    "supermercados": ("hipermercados, supermercados, produtos alimenticios, bebidas e fumo",
                      "Hiper e supermercados, alimentos, bebidas e fumo", "Hyper/supermarkets, food, beverages and tobacco", "90672"),
    "vestuario": ("tecidos, vestuario e calcados", "Tecidos, vestuário e calçados", "Textiles, apparel and footwear", "90673"),
    "moveis_eletro": ("moveis e eletrodomesticos", "Móveis e eletrodomésticos", "Furniture and household appliances", "2759"),
    "farmacia": ("artigos farmaceuticos, medicos, ortopedicos, de perfumaria e cosmeticos",
                 "Farmácia, perfumaria e cosméticos", "Pharmacy, medical goods, perfumery and cosmetics", "103155"),
    "livros": ("livros, jornais, revistas e papelaria", "Livros, jornais, revistas e papelaria",
               "Books, newspapers, magazines and stationery", "103156"),
    "construcao": ("material de construcao", "Material de construção", "Construction materials", "2762"),
    "outros": ("outros artigos de uso pessoal e domestico", "Outros artigos de uso pessoal e doméstico",
               "Other personal and household goods", "103158"),
    "sens_renda": ("setores sensiveis a renda", "Setores sensíveis à renda", "Income-sensitive sectors", None),
    "sens_credito": ("setores sensiveis ao credito", "Setores sensíveis ao crédito", "Credit-sensitive sectors", None),
    "restaurantes": ("abrasel", "Bares e restaurantes (Índice Abrasel-Stone)", "Bars and restaurants (Abrasel-Stone index)", None),
}
IVS_SLUGS = tuple(s for s in ACTIVITIES if s != "restaurantes")
MESES = {"janeiro": 1, "fevereiro": 2, "marco": 3, "abril": 4, "maio": 5, "junho": 6, "julho": 7, "agosto": 8,
         "setembro": 9, "outubro": 10, "novembro": 11, "dezembro": 12}
MES_NOME = {v: k for k, v in MESES.items()}
LINK = re.compile(r"""href=["']([^"']*(?:dataset_de_divulgacao|indice-abrasel-stone)[^"']*\.csv)["']""", re.I)
FILE = re.compile(r"(dataset_de_divulgacao|indice-abrasel-stone)[_-]([a-z]+)[_-](\d{4})(?:-\d+)?\.csv$")  # "-1": a re-upload


def norm(s: str) -> str:
    """Lower-case, accents removed, blanks collapsed ("Setores sensíveis à renda" -> "setores sensiveis a renda")."""
    s = unicodedata.normalize("NFKD", str(s or "")).encode("ascii", "ignore").decode("ascii")
    return re.sub(r"\s+", " ", s).strip().lower()


_BY_NAME = {v[0]: k for k, v in ACTIVITIES.items()}


def _month_end(ym: str) -> str:
    y, m = int(ym[:4]), int(ym[5:7])
    return (date(y + (m == 12), m % 12 + 1, 1) - timedelta(days=1)).isoformat()


def find_links(html: str, base: str = PAGE) -> dict:
    """Pure: {"ivs": [[YYYY-MM, url], ...], "abrasel": [...]} of the CSV links on the index page, oldest first
    (YYYY-MM is the data month named in the file)."""
    out: dict[str, dict[str, str]] = {"ivs": {}, "abrasel": {}}
    for href in LINK.findall(html or ""):
        url = urllib.parse.urljoin(base, href.strip())
        name = norm(urllib.parse.unquote(url.rsplit("/", 1)[-1]))
        m = FILE.search(name)
        if not m or m.group(2) not in MESES:
            continue
        kind = "ivs" if m.group(1) == "dataset_de_divulgacao" else "abrasel"
        out[kind][f"{m.group(3)}-{MESES[m.group(2)]:02d}"] = url
    return {k: [[ym, v[ym]] for ym in sorted(v)] for k, v in out.items()}


def guess_links(today: date | None = None) -> dict:
    """Pure: the upload-path pattern for the two most recent data months (released the following month), newest
    first; used only when the page yields no link."""
    today = today or date.today()
    out = {"ivs": [], "abrasel": []}
    for back in (1, 2):
        i = today.year * 12 + today.month - 1 - back
        y, m = divmod(i, 12)
        m += 1
        r = i + 1
        ry, rm = divmod(r, 12)
        folder = f"{UPLOADS}/{ry}/{rm + 1:02d}"
        out["ivs"].append([f"{y}-{m:02d}", f"{folder}/dataset_de_divulgacao_{MES_NOME[m]}_{y}.csv"])
        out["abrasel"].append([f"{y}-{m:02d}", f"{folder}/indice-abrasel-stone-{MES_NOME[m]}-{y}.csv"])
    return out


def _float(s: str) -> float | None:
    """A cell -> float. The decimal mark is read from the value, not from the file's delimiter: a ';' file may carry
    dot decimals ("90.5", not 905) and a ',' file quoted decimal commas ("54,7"). Next to a comma, dots are thousands
    separators ("1.234,5")."""
    s = str(s or "").strip()
    if "," in s:
        s = s.replace(".", "").replace(",", ".")
    try:
        return float(s)
    except ValueError:
        return None


def parse(text: str) -> dict:
    """Pure: an IVS or Abrasel-Stone CSV -> {slug: {"points": [[month end, index]], "yoy": [[month end, decimal]]}} for
    Brazil (national rows). Unknown activity names are skipped; a file without the expected columns or without national
    rows is a SourceError."""
    text = text.lstrip("﻿")
    first = text.split("\n", 1)[0]
    semi = first.count(";") > first.count(",")
    reader = csv.reader(io.StringIO(text), delimiter=";" if semi else ",")
    rows = list(reader)
    if not rows:
        raise SourceError(SOURCE, "CSV da Stone vazio / empty Stone CSV")
    head = [norm(h) for h in rows[0]]
    try:
        i_mes, i_idx = head.index("mes"), head.index("indice_stone")
        i_yoy = head.index("indice_stone_yoy_change")
        i_uf = next(i for i, h in enumerate(head) if h.startswith("uf"))
        i_set = next(i for i, h in enumerate(head) if h.startswith("setor"))
    except (ValueError, StopIteration):
        raise SourceError(SOURCE, f"colunas do CSV da Stone mudaram: {rows[0][:7]} / Stone CSV columns changed") from None
    acc: dict[str, dict[str, tuple]] = {}
    for r in rows[1:]:
        if len(r) <= max(i_mes, i_idx, i_yoy, i_uf, i_set) or norm(r[i_uf]) != "brasil":
            continue
        slug = _BY_NAME.get(norm(r[i_set]))
        m = re.match(r"(\d{4})-(\d{2})", r[i_mes].strip())
        if not slug or not m:
            continue
        yoy = _float(r[i_yoy])
        acc.setdefault(slug, {})[f"{m.group(1)}-{m.group(2)}"] = (_float(r[i_idx]), None if yoy is None else round(yoy / 100, 6))
    if not acc:
        raise SourceError(SOURCE, "CSV da Stone sem linhas do Brasil / Stone CSV without national rows")
    return {slug: {"points": [[_month_end(ym), v[0]] for ym, v in sorted(by.items())],
                   "yoy": [[_month_end(ym), v[1]] for ym, v in sorted(by.items()) if v[1] is not None]}
            for slug, by in acc.items()}


def synthetic() -> dict:
    """Deterministic data in the live shape (fixtures mode)."""
    today = date.today()
    last = today.year * 12 + today.month - 2  # 0-based index of the previous month
    acts = {}
    for slug in ACTIVITIES:
        rng = random.Random(f"stone:{slug}")
        idx, level = {}, 90.0
        for i in range(2021 * 12, last + 1):
            y, m = divmod(i, 12)
            level *= 1 + rng.gauss(0.002, 0.008)  # a random walk: y/y of a few percent
            season = 1 + 0.12 * (m == 11) - 0.08 * (m == 1)
            idx[f"{y}-{m + 1:02d}"] = round(level * season, 1)
        pts = [[_month_end(ym), v] for ym, v in sorted(idx.items()) if ym >= "2022"]
        yoy = [[_month_end(ym), round(v / idx[f"{int(ym[:4]) - 1}{ym[4:]}"] - 1, 4)] for ym, v in sorted(idx.items())
               if ym >= "2022"]
        acts[slug] = {"points": pts, "yoy": yoy}
    return {"activities": acts, "files": {}, "through": pts[-1][0][:7], "discovered": "fixture", "errors": [],
            "fetched_at": None, "stale": False, "fixture": True, "source": fixtures.SOURCE, "url": PAGE}


def _download(cands: list) -> tuple[str, str]:
    """(url, text) of the newest candidate that downloads; SourceError when none does."""
    errors = []
    for _, url in cands:
        try:
            return url, net.get_bytes(url, SOURCE).decode("utf-8-sig", "replace")
        except SourceError as e:
            errors.append(str(e))
    raise SourceError(SOURCE, "; ".join(errors)[:300] or "nenhum CSV encontrado / no CSV found")


def _previous_abrasel() -> tuple[dict, str | None, str] | None:
    """(restaurants series, its file, when it was downloaded) of the cached record, read raw like bcb_pix._previous: a
    refresh whose Abrasel-Stone download fails keeps that series instead of storing a fresh record without it."""
    try:
        rec = json.loads(store.kv_get(KEY) or "null")
    except ValueError:
        return None
    old = rec.get("data") if isinstance(rec, dict) else None
    act = (old.get("activities") or {}).get("restaurantes") if isinstance(old, dict) else None
    if not isinstance(act, dict) or not act.get("points"):
        return None
    # a series kept at an earlier refresh keeps the time it was really downloaded
    at = (old.get("kept") or {}).get("restaurantes") or rec.get("ingested_at")
    return act, (old.get("files") or {}).get("abrasel"), at


def _fetch() -> dict:
    errors, discovered = [], "page"
    try:
        links = find_links(net.get_bytes(PAGE, SOURCE).decode("utf-8", "replace"))
    except SourceError as e:
        links, discovered = {"ivs": [], "abrasel": []}, "guess"
        errors.append(f"página / page: {e}")
    if not links["ivs"]:
        discovered = "guess"
        links = {**guess_links(), **({"abrasel": links["abrasel"][::-1]} if links["abrasel"] else {})}
    else:
        links = {k: v[::-1] for k, v in links.items()}  # newest first
    url_ivs, text = _download(links["ivs"][:2])
    acts = parse(text)
    files, kept = {"ivs": url_ivs}, {}
    try:
        url_ab, text_ab = _download((links["abrasel"] or guess_links()["abrasel"])[:2])
        acts.update({k: v for k, v in parse(text_ab).items() if k == "restaurantes"})
        files["abrasel"] = url_ab
    except SourceError as e:
        errors.append(f"Abrasel-Stone: {e}")
        prev = _previous_abrasel()
        if prev:  # the last good series, served as stale (spend reads "kept"), not dropped for the next 12 h
            acts["restaurantes"], url_ab, kept["restaurantes"] = prev
            if url_ab:
                files["abrasel"] = url_ab
    through = max((v["points"][-1][0][:7] for v in acts.values() if v["points"]), default=None)
    return {"activities": acts, "files": files, "through": through, "discovered": discovered, "errors": errors,
            "kept": kept}


def data(force: bool = False) -> dict:
    """{"activities": {slug: {"points", "yoy"}}, "files", "through", "discovered", "errors", "kept": {slug: fetched_at
    of an older copy kept because its file failed at the last refresh}, "fetched_at", "stale", "fixture", "source",
    "url"}; cached 12 h in kv spend:stone:v1."""
    if config.MODE == "fixtures":  # first: every net call raises SourceError in fixtures mode
        return synthetic()
    got, fetched_at, stale = cached(KEY, 0 if force else TTL, _fetch)
    return {**got, "fetched_at": fetched_at, "stale": stale, "fixture": False, "source": "Stone (Índice do Varejo)",
            "url": (got.get("files") or {}).get("ivs") or PAGE}


def check(links: dict, acts: dict, today: date | None = None) -> str:
    """Pure canary check: the page still links an IVS CSV and the newest file has every activity, recent data."""
    today = today or date.today()
    if not (links or {}).get("ivs"):
        raise AssertionError("página da Stone sem link dataset_de_divulgacao_*.csv")
    missing = [s for s in IVS_SLUGS if s not in (acts or {})]
    if missing:
        raise AssertionError(f"CSV da Stone sem as atividades: {', '.join(missing)}")
    last = max(v["points"][-1][0][:7] for v in acts.values() if v["points"])
    if (today.year * 12 + today.month) - (int(last[:4]) * 12 + int(last[5:7])) > 3:
        raise AssertionError(f"Índice do Varejo Stone parado em {last}")
    return f"{len(links['ivs'])} CSV(s) na página; {len(acts)} atividades até {last}"


def test() -> str:
    """One live pass: the page, its newest IVS CSV (canary of the scraped links and of the file layout)."""
    links = find_links(net.get_bytes(PAGE, SOURCE).decode("utf-8", "replace"))
    if not links["ivs"]:
        raise AssertionError("página da Stone sem link dataset_de_divulgacao_*.csv")
    _, text = _download(links["ivs"][::-1][:1])
    return check(links, parse(text))
