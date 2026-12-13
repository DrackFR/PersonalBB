"""ANBIMA secondary market of federal government bonds (títulos públicos): the daily msYYMMDD.txt file (keyless).

One line per title: kind (LTN, NTN-F, NTN-B, NTN-C, LFT), reference date, SELIC code, base/issue date, maturity, the
dealer buy and sell rates (Tx. Compra / Tx. Venda: the rates at which the panel buys and sells, % a.a.), the indicative
rate (Tx. Indicativas), the PU at the indicative rate, the standard deviation of the contributions and the indicative
intervals for D0 and D+1 (the band within which the panel's quotes are accepted). '@'-separated, decimal comma,
latin-1. ANBIMA keeps only the last few business days online: each file read is kept as a raw copy (cached_file).

The rates are the ANBIMA panel's quotes, not trades. LFT rates are the spread over Selic (ágio/deságio, % a.a.).
"""

from datetime import date, timedelta

from .. import config, fixtures
from ..calendar_br import is_business_day
from ..net import SourceError, cached_file

SOURCE = "ANBIMA"
URL = "https://www.anbima.com.br/informacoes/merc-sec/arqs/ms{d}.txt"
PAGE = "https://www.anbima.com.br/pt_br/informar/taxas-de-titulos-publicos.htm"
TTL = 6 * 3600
KINDS = ("LTN", "NTN-F", "NTN-B", "NTN-C", "LFT")


def _num(s: str) -> float | None:
    s = (s or "").strip().replace(".", "").replace(",", ".")
    if s in ("", "--", "-", "N/D"):
        return None
    try:
        return float(s)
    except ValueError:
        return None


def _day(s: str) -> str | None:
    s = (s or "").strip()
    return f"{s[:4]}-{s[4:6]}-{s[6:8]}" if len(s) == 8 and s.isdigit() else None


def parse(text: str) -> list[dict]:
    """ms file text -> rows (rates in % a.a., PU in R$)."""
    out = []
    for line in text.splitlines():
        p = line.split("@")
        if len(p) < 14 or p[0].strip() not in KINDS:
            continue
        out.append({"kind": p[0].strip(), "date": _day(p[1]), "selic_code": p[2].strip(), "issue": _day(p[3]),
                    "maturity": _day(p[4]), "bid_rate": _num(p[5]), "ask_rate": _num(p[6]), "rate": _num(p[7]),
                    "pu": _num(p[8]), "std": _num(p[9]), "low_d0": _num(p[10]), "high_d0": _num(p[11]),
                    "low_d1": _num(p[12]), "high_d1": _num(p[13]), "criterion": p[14].strip() if len(p) > 14 else None})
    return [r for r in out if r["maturity"] and r["date"]]


FIXTURE = """ANBIMA

Titulo@Data Referencia@Codigo SELIC@Data Base/Emissao@Data Vencimento@Tx. Compra@Tx. Venda@Tx. Indicativas@PU@Desvio padrao@Interv. Ind. Inf. (D0)@Interv. Ind. Sup. (D0)@Interv. Ind. Inf. (D+1)@Interv. Ind. Sup. (D+1)@Criterio
LTN@{d}@100000@20250110@{y1}0401@13,6229@13,5902@13,6044@963,237029@0,0097@13,4545@13,7829@13,4559@13,7808@Calculado
LTN@{d}@100000@20240105@{y2}0101@13,6792@13,6667@13,6732@873,917957@0,0005@13,1931@14,3289@13,1381@14,2711@Calculado
LTN@{d}@100000@20250704@{y3}0701@14,0037@13,9907@13,9970@718,101892@0@13,2433@14,8451@13,1705@14,7717@Calculado
NTN-F@{d}@950199@20200110@{y5}0101@14,0710@14,0500@14,0612@930,512345@0,0040@13,4000@14,7000@13,3500@14,6500@Calculado
NTN-F@{d}@950199@20220107@{y9}0101@14,0410@14,0200@14,0310@890,101234@0,0030@13,3000@14,8000@13,2500@14,7500@Calculado
NTN-B@{d}@760199@20000715@{y2}0515@8,1200@8,0900@8,1050@4380,123456@0,0050@7,6000@8,6000@7,5500@8,5500@Calculado
NTN-B@{d}@760199@20000715@{y5}0815@7,6100@7,5900@7,6010@4300,654321@0,0040@7,1000@8,1000@7,0500@8,0500@Calculado
NTN-B@{d}@760199@20000715@{y9}0515@7,3100@7,2900@7,3010@4210,987654@0,0030@6,8000@7,8000@6,7500@7,7500@Calculado
LFT@{d}@210100@20000701@{y2}0301@0,0610@0,0550@0,0580@17850,123456@0,0010@0,0300@0,0900@0,0300@0,0900@Calculado
"""


def fixture_rows(today: date | None = None) -> list[dict]:
    t = today or date.today()
    fill = {f"y{k}": str(t.year + k) for k in (1, 2, 3, 5, 9)}
    return parse(FIXTURE.format(d=t.strftime("%Y%m%d"), **fill))


def latest(max_back: int = 10) -> dict:
    """{"date", "rows", "source", "url", "ingested_at", "stale", "fixture"} of the newest published file."""
    if config.MODE == "fixtures":
        rows = fixture_rows()
        return {"date": rows[0]["date"], "rows": rows, "source": fixtures.SOURCE, "url": PAGE, "ingested_at": None,
                "stale": False, "fixture": True}
    d = date.today()
    errors = []
    for _ in range(max_back):
        if is_business_day(d):
            name = d.strftime("%y%m%d")
            ttl = TTL if d >= date.today() - timedelta(days=1) else 30 * 86400
            try:
                path, meta = cached_file(URL.format(d=name), SOURCE, f"ms{name}.txt", ttl)
                rows = parse(path.read_bytes().decode("latin-1"))
                if rows:
                    return {"date": rows[0]["date"], "rows": rows, "source": SOURCE, "url": URL.format(d=name),
                            "ingested_at": meta.get("fetched_at"), "stale": bool(meta.get("stale")), "fixture": False}
            except SourceError as e:
                if e.status != 404:
                    errors.append(str(e))
        d -= timedelta(days=1)
    raise SourceError(SOURCE, "nenhum arquivo de títulos públicos nos últimos dias / no government bond file in the last "
                              "days" + (f" ({errors[0]})" if errors else ""))


def test() -> str:
    d = latest()
    return f"{len(d['rows'])} títulos em {d['date']}"
