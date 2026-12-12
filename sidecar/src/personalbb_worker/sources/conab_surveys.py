"""CONAB open data beyond the historical series of sources/conab.py (checked live 2026-12-12).

  https://portaldeinformacoes.conab.gov.br/downloads/arquivos/
    LevantamentoGraos.txt  (~6.7 MB) each monthly survey (levantamento 001–012) of each grain, by state
    LevantamentoCafe.txt   coffee surveys by state: area in HECTARES, production in THOUSAND 60-kg BAGS
    LevantamentoCana.txt   cane surveys: area 1000 ha, cane 1000 t, sugar 1000 t, ethanol 1000 litres
    OfertaDemanda.txt      Brazil supply and demand balance, 1000 t (cotton, rice, beans, corn, soybeans, wheat)
    PrecosMensalUF.txt     (~4 MB) monthly prices by state, R$/kg, last 12 months
`;`-separated, Latin-1, values padded with spaces; decimals with a comma or a point. A product can have several
id_produto in the balance file over the years: one row per product and crop year is kept (the highest id wins)."""

import csv
import io
from datetime import date

from .. import config
from ..kvcache import cached
from ..net import SourceError, cached_file

SOURCE = "CONAB Safras"
BASE = "https://portaldeinformacoes.conab.gov.br/downloads/arquivos"
PAGE = "https://portaldeinformacoes.conab.gov.br/"
TTL = 86400
KEEP_YEARS = 3  # crop years kept from the survey files

GRAINS = {"SOJA": "SOJA", "MILHO": "MILHO", "TRIGO": "TRIGO", "ARROZ": "ARROZ", "ALGODAO": "ALGODAO EM PLUMA"}
BALANCE = {"SOJA": "SOJA", "MILHO": "MILHO", "TRIGO": "TRIGO", "ARROZ": "ARROZ", "ALGODAO": "ALGODAO EM PLUMA"}
# our key -> (id_produto set, level prefix, market unit, kg per market unit)
PRICES: dict[str, tuple[tuple[str, ...], str, str, float]] = {
    "SOJA": (("4744",), "PRE", "R$/saca 60 kg", 60.0),
    "MILHO": (("4742",), "PRE", "R$/saca 60 kg", 60.0),
    "TRIGO": (("11153", "11191"), "PRE", "R$/saca 60 kg", 60.0),
    "ARROZ": (("4685",), "PRE", "R$/saca 50 kg", 50.0),
    "CAFE": (("11195", "11232"), "PRE", "R$/saca 60 kg", 60.0),
    "CONILON": (("6935", "7090", "11239", "4719"), "PRE", "R$/saca 60 kg", 60.0),
    # the producer coffee series stopped in 2026-02; wholesale (only Espírito Santo) is still published
    "CAFE_ATACADO": (("11232",), "ATAC", "R$/saca 60 kg", 60.0),
    "CONILON_ATACADO": (("6935",), "ATAC", "R$/saca 60 kg", 60.0),
    "BOI": (("4193",), "PRE", "R$/@ (15 kg)", 15.0),
    "FRANGO": (("4184",), "PRE", "R$/kg vivo", 1.0),
    "SUINO": (("4206",), "PRE", "R$/kg vivo", 1.0),
    "ALGODAO": (("11182",), "PRE", "R$/@ (15 kg)", 15.0),
    "ETANOL": (("4238",), "PRE", "R$/t de cana", 1000.0),  # cane paid to the grower (ethanol and sugar come from it)
    "ACUCAR": (("4218",), "ATAC", "R$/saca 50 kg", 50.0),  # wholesale: the file has no producer price of sugar
}


def num(s: str) -> float | None:
    s = (s or "").strip()
    if not s:
        return None
    if "," in s:
        s = s.replace(".", "").replace(",", ".")
    try:
        return float(s)
    except ValueError:
        return None


def _rows(raw: bytes, need: tuple[str, ...]) -> tuple[dict[str, int], object]:
    """(column -> index, iterator of stripped rows)."""
    text = raw.decode("latin-1", "replace")
    reader = csv.reader(io.StringIO(text), delimiter=";")
    head = [h.strip().lower() for h in next(reader, [])]
    missing = [c for c in need if c not in head]
    if missing:
        raise SourceError(SOURCE, f"formato CONAB mudou: faltam {', '.join(missing)} / CONAB format changed: missing {', '.join(missing)}")
    idx = {c: i for i, c in enumerate(head)}
    top = max(idx[c] for c in need)
    return idx, ([c.strip() for c in row] for row in reader if len(row) > top)


def parse_survey(raw: bytes, products: dict[str, str], keep: int = KEEP_YEARS) -> dict:
    """{KEY: {crop year: {survey no: {UF: [area, production]}}}} of the last `keep` crop years (safras summed)."""
    idx, rows = _rows(raw, ("ano_agricola", "produto", "id_levantamento", "uf", "area_plantada_mil_ha", "producao_mil_t"))
    by_name = {v: k for k, v in products.items()}
    out: dict = {}
    for r in rows:
        key = by_name.get(r[idx["produto"]].upper())
        year, uf = r[idx["ano_agricola"]], r[idx["uf"]].upper()
        area, prod = num(r[idx["area_plantada_mil_ha"]]), num(r[idx["producao_mil_t"]])
        try:
            no = int(r[idx["id_levantamento"]])
        except ValueError:
            continue
        if not key or not year or not uf or (area is None and prod is None):
            continue
        acc = out.setdefault(key, {}).setdefault(year, {}).setdefault(str(no), {}).setdefault(uf, [0.0, 0.0])
        acc[0] += area or 0.0
        acc[1] += prod or 0.0
    if not out:
        raise SourceError(SOURCE, "levantamento CONAB sem dados / CONAB survey without data")
    return {k: {y: v[y] for y in sorted(v)[-keep:]} for k, v in out.items()}


def parse_coffee(raw: bytes, keep: int = KEEP_YEARS) -> dict:
    """Coffee surveys, both species: {"CAFE"|"ARABICA"|"CONILON": {year: {survey: {UF: [ha, 1000 bags]}}}}."""
    idx, rows = _rows(raw, ("ano_agricola", "id_produto", "id_levantamento", "uf", "area_plantada_mil_ha", "producao_mil_t"))
    species = {"7090": "CONILON", "7498": "ARABICA"}
    out: dict = {}
    for r in rows:
        sp = species.get(r[idx["id_produto"]])
        year, uf = r[idx["ano_agricola"]], r[idx["uf"]].upper()
        area, prod = num(r[idx["area_plantada_mil_ha"]]), num(r[idx["producao_mil_t"]])
        try:
            no = int(r[idx["id_levantamento"]])
        except ValueError:
            continue
        if not sp or not year or (area is None and prod is None):
            continue
        for k in ("CAFE", sp):
            acc = out.setdefault(k, {}).setdefault(year, {}).setdefault(str(no), {}).setdefault(uf, [0.0, 0.0])
            acc[0] += area or 0.0
            acc[1] += prod or 0.0
    if not out:
        raise SourceError(SOURCE, "levantamento de café sem dados / coffee survey without data")
    return {k: {y: v[y] for y in sorted(v)[-keep:]} for k, v in out.items()}


CANE_COLS = {"area": "area_plantada_mil_ha", "cane": "producao_mil_t", "sugar": "producao_acucar_mil_t",
             "ethanol_anhydrous": "producao_etanol_anidro_mil_l", "ethanol_hydrous": "producao_etanol_hidratado_mil_l",
             "ethanol": "producao_etanol_total_mil_l"}


def parse_cane(raw: bytes, keep: int = KEEP_YEARS) -> dict:
    """{year: {survey: {UF: {area, cane, sugar, ethanol_anhydrous, ethanol_hydrous, ethanol}}}}."""
    idx, rows = _rows(raw, ("ano_agricola", "id_levantamento", "uf", *CANE_COLS.values()))
    out: dict = {}
    for r in rows:
        year, uf = r[idx["ano_agricola"]], r[idx["uf"]].upper()
        try:
            no = int(r[idx["id_levantamento"]])
        except ValueError:
            continue
        if not year or not uf:
            continue
        acc = out.setdefault(year, {}).setdefault(str(no), {}).setdefault(uf, dict.fromkeys(CANE_COLS, 0.0))
        for k, col in CANE_COLS.items():
            acc[k] += num(r[idx[col]]) or 0.0
    if not out:
        raise SourceError(SOURCE, "levantamento de cana sem dados / cane survey without data")
    return {y: out[y] for y in sorted(out)[-keep:]}


def parse_balance(raw: bytes, products: dict[str, str] = BALANCE) -> dict:
    """{KEY: [{safra, beginning, production, imports, domestic, exports, ending}] oldest first}, 1000 t."""
    idx, rows = _rows(raw, ("produto", "id_produto", "dsc_safra", "estoque_inicial_1000t", "producao_1000t",
                            "importacao_1000t", "consumo_1000t", "exportacao_1000t", "estoque_final_1000t"))
    cols = {"beginning": "estoque_inicial_1000t", "production": "producao_1000t", "imports": "importacao_1000t",
            "domestic": "consumo_1000t", "exports": "exportacao_1000t", "ending": "estoque_final_1000t"}
    by_name = {v: k for k, v in products.items()}
    seen: dict = {}
    for r in rows:
        key = by_name.get(r[idx["produto"]].upper())
        if not key:
            continue
        safra = r[idx["dsc_safra"]]
        pid = r[idx["id_produto"]]
        rank = int(pid) if pid.isdigit() else 0
        old = seen.setdefault(key, {}).get(safra)
        if old and old[0] >= rank:
            continue
        seen[key][safra] = (rank, {"safra": safra, **{k: num(r[idx[c]]) for k, c in cols.items()}})
    if not seen:
        raise SourceError(SOURCE, "balanço CONAB sem dados / CONAB balance without data")
    return {k: [v[s][1] for s in sorted(v)] for k, v in seen.items()}


def parse_prices(raw: bytes, wanted: dict | None = None) -> dict:
    """{KEY: {UF: {"YYYY-MM": R$/kg}}} of the listed products at their level."""
    wanted = wanted or PRICES
    idx, rows = _rows(raw, ("id_produto", "uf", "ano", "mes", "dsc_nivel_comercializacao", "valor_produto_kg"))
    by_id: dict[str, list[tuple[str, str]]] = {}
    for key, (ids, level, _, _) in wanted.items():
        for pid in ids:
            by_id.setdefault(pid, []).append((key, level))
    acc: dict = {}
    for r in rows:
        for key, level in by_id.get(r[idx["id_produto"]], ()):
            if not r[idx["dsc_nivel_comercializacao"]].upper().startswith(level):
                continue
            value = num(r[idx["valor_produto_kg"]])
            if value is None or value <= 0:
                continue
            try:
                month = f"{int(r[idx['ano']]):04d}-{int(r[idx['mes']]):02d}"
            except ValueError:
                continue
            cell = acc.setdefault(key, {}).setdefault(r[idx["uf"]].upper(), {}).setdefault(month, [0.0, 0])
            cell[0] += value
            cell[1] += 1
    if not acc:
        raise SourceError(SOURCE, "arquivo de preços sem os produtos / price file without the products")
    return {k: {uf: {m: round(t / n, 4) for m, (t, n) in ms.items()} for uf, ms in ufs.items()} for k, ufs in acc.items()}


def _load(name: str, key: str, parse) -> tuple[dict, str | None, bool]:
    def fetch():
        path, _ = cached_file(f"{BASE}/{name}", SOURCE, name, TTL)
        return parse(path.read_bytes())

    return cached(key, TTL, fetch)


def grains() -> tuple[dict, str | None, bool]:
    if config.MODE == "fixtures":
        return synthetic_survey(tuple(GRAINS)), None, False
    return _load("LevantamentoGraos.txt", "agri:conab:graos:v1", lambda b: parse_survey(b, GRAINS))


def coffee() -> tuple[dict, str | None, bool]:
    if config.MODE == "fixtures":
        return synthetic_survey(("CAFE", "ARABICA", "CONILON")), None, False
    return _load("LevantamentoCafe.txt", "agri:conab:cafe:v1", parse_coffee)


def cane() -> tuple[dict, str | None, bool]:
    if config.MODE == "fixtures":
        return synthetic_cane(), None, False
    return _load("LevantamentoCana.txt", "agri:conab:cana:v1", parse_cane)


def balance() -> tuple[dict, str | None, bool]:
    if config.MODE == "fixtures":
        return synthetic_balance(), None, False
    return _load("OfertaDemanda.txt", "agri:conab:od:v1", parse_balance)


def prices() -> tuple[dict, str | None, bool]:
    if config.MODE == "fixtures":
        return synthetic_prices(), None, False
    return _load("PrecosMensalUF.txt", "agri:conab:precos:v1", parse_prices)


# ------------------------------------------------------------------ fixtures mode (made up, never real)

_UFS = ("MT", "PR", "GO", "MG")


def _years() -> list[str]:
    y = date.today().year % 100
    return [f"20{y - 2:02d}/{y - 1:02d}", f"20{y - 1:02d}/{y:02d}", f"20{y:02d}/{y + 1:02d}"]


def synthetic_survey(keys: tuple[str, ...]) -> dict:
    return {k: {yr: {str(n): {uf: [1000.0 + 100 * i, 3000.0 + 200 * i + 20 * j + 5 * n] for i, uf in enumerate(_UFS)}
                     for n in range(1, 4)} for j, yr in enumerate(_years())} for k in keys}


def synthetic_cane() -> dict:
    return {yr: {str(n): {uf: {"area": 900.0, "cane": 80000.0 + 100 * n + 500 * j, "sugar": 4000.0, "ethanol_anhydrous": 1.0e6,
                               "ethanol_hydrous": 1.8e6, "ethanol": 2.8e6} for uf in _UFS} for n in range(1, 3)}
            for j, yr in enumerate(_years())}


def synthetic_balance() -> dict:
    return {k: [{"safra": yr, "beginning": 9000.0, "production": 150000.0 + 1000 * j, "imports": 500.0, "domestic": 60000.0,
                 "exports": 90000.0 + 500 * j, "ending": 9500.0} for j, yr in enumerate(_years())] for k in BALANCE}


def synthetic_prices() -> dict:
    today = date.today()
    months = []
    y, m = today.year, today.month
    for _ in range(12):
        m -= 1
        if m == 0:
            y, m = y - 1, 12
        months.append(f"{y:04d}-{m:02d}")
    return {k: {uf: {mm: round(2.0 + 0.1 * i + 0.01 * j, 4) for j, mm in enumerate(sorted(months))} for i, uf in enumerate(_UFS)}
            for k in PRICES}
