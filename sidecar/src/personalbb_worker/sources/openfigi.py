"""OpenFIGI mapping API (Bloomberg, keyless or with a free key): identifiers (ISIN, CUSIP, ticker + exchange, FIGI)
to FIGI records (composite / share-class FIGI, name, ticker, exchange code, security type).

Without a key: 25 requests a minute, 10 jobs per request; with OPENFIGI_API_KEY (header X-OPENFIGI-APIKEY):
25 requests every 6 seconds, 100 jobs per request. The worker paces every request at MIN_GAP seconds (the keyless
limit) and caches each answer in kv for a week (secmaster)."""

from .. import net, secrets
from ..net import SourceError

SOURCE = "OpenFIGI"
URL = "https://api.openfigi.com/v3/mapping"
SECRET = "OPENFIGI_API_KEY"
MIN_GAP = 2.5  # seconds: 25 requests a minute without a key
JOBS_NO_KEY, JOBS_KEY = 10, 100
ID_TYPES = ("ID_ISIN", "ID_CUSIP", "TICKER", "ID_BB_GLOBAL", "COMPOSITE_ID_BB_GLOBAL", "ID_BB_GLOBAL_SHARE_CLASS_LEVEL")
net.MIN_INTERVAL.setdefault(SOURCE, MIN_GAP)

FIELDS = ("figi", "compositeFIGI", "shareClassFIGI", "name", "ticker", "exchCode", "securityType", "securityType2",
          "marketSector", "securityDescription")


def _headers() -> dict:
    key = secrets.get(SECRET)
    return {"X-OPENFIGI-APIKEY": key} if key else {}


def job(id_type: str, value: str, exch: str | None = None, mic: str | None = None) -> dict:
    if id_type not in ID_TYPES:
        raise ValueError(f"OpenFIGI: idType {id_type!r}")
    j = {"idType": id_type, "idValue": value}
    if exch:
        j["exchCode"] = exch
    if mic:
        j["micCode"] = mic
    return j


def map_jobs(jobs: list[dict]) -> list[list[dict]]:
    """One list of FIGI records per job, in order ([] when OpenFIGI found nothing). Batches of 10 (100 with a key)."""
    hdrs = _headers()
    size = JOBS_KEY if hdrs else JOBS_NO_KEY
    out: list[list[dict]] = []
    for i in range(0, len(jobs), size):
        chunk = jobs[i:i + size]
        res, _ = net.request_json(URL, SOURCE, headers=hdrs, json_body=chunk, idempotent=True, timeout=30)
        if not isinstance(res, list) or len(res) != len(chunk):
            raise SourceError(SOURCE, "resposta inesperada / unexpected answer")
        for r in res:
            rows = (r or {}).get("data") or []
            out.append([{k: x.get(k) for k in FIELDS} for x in rows if isinstance(x, dict)])
    return out


def pick(rows: list[dict], exch: str | None = None) -> dict | None:
    """The record to show for a listing: the one on `exch` whose FIGI is its own composite, else the first on `exch`,
    else the first composite record."""
    on = [r for r in rows if not exch or r.get("exchCode") == exch]
    for r in on:
        if r.get("figi") and r.get("figi") == r.get("compositeFIGI"):
            return r
    if on:
        return on[0]
    return next((r for r in rows if r.get("figi") == r.get("compositeFIGI")), rows[0] if rows else None)


def test() -> str:
    rows = map_jobs([job("ID_ISIN", "BRPETRACNPR6")])[0]
    best = pick(rows, "BZ")
    if not best:
        raise SourceError(SOURCE, "resposta sem registros / no records")
    return f"BRPETRACNPR6 → {best.get('ticker')} {best.get('exchCode')} {best.get('compositeFIGI')} ({'com chave' if _headers() else 'sem chave: 25 req/min'})"
