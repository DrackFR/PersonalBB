"""AUCT: government bond auctions — US Treasury (FiscalData + TreasuryDirect) and Tesouro Nacional (BCB Selic).

  GET /api/auct/us?years=&type=        past auctions (results, bid-to-cover recomputed and checked, bidder shares,
                                       high vs median), the announced calendar, demand per security over time
  GET /api/auct/us/maturities          marketable debt outstanding by maturity (MSPD, latest month): the wall
  GET /api/auct/br?years=&audience=&offer=   Tesouro auctions: offered vs accepted, average and cut-off rate and
                                       PU, financial volume; demand per title over time; issuance by maturity

Sources and their limits are in sources/treasury_auctions.py and sources/selic_leiloes.py. Two things are NOT
computed because the free data does not have them, and the result says so in `notes`: the US auction tail (needs
the when-issued yield at 1 pm) and a Brazilian bid-to-cover (Selic publishes offered and accepted, not bids).
"""

from datetime import date

from .sources import selic_leiloes as br
from .sources import treasury_auctions as us

US_TYPES = ("Bill", "CMB", "Note", "Bond", "TIPS", "FRN")
BR_TITLES = ("LTN", "NTN-F", "NTN-B", "LFT")
MAX_ROWS = 1500


def _int(q: dict, key: str, default: int, lo: int, hi: int) -> int:
    try:
        v = int(q.get(key) or default)
    except ValueError:
        raise ValueError(f"{key} deve ser um inteiro") from None
    return max(lo, min(hi, v))


def series_key(r: dict) -> str:
    """Demand series: bills by the auctioned term (a 6-week reopening of a 52-week bill is a 6-week auction), coupons
    by the original term (a 9-year 10-month reopening belongs to the 10-year)."""
    term = r.get("term") if r["type"] in ("Bill", "CMB") else (r.get("original_term") or r.get("term"))
    return f"{r['type']} {term}"


def _mean(xs):
    xs = [x for x in xs if x is not None]
    return sum(xs) / len(xs) if xs else None


def us_demand(rows: list[dict], last_n: int = 6) -> tuple[dict, list[dict]]:
    """{key: [points oldest→newest]} and a summary per key: latest auction vs the mean of the previous `last_n`."""
    by: dict[str, list[dict]] = {}
    for r in rows:
        if r["has_results"]:
            by.setdefault(series_key(r), []).append(r)
    out, summary = {}, []
    for k, rs in by.items():
        rs.sort(key=lambda r: r["auction_date"] or "")
        out[k] = [{"date": r["auction_date"], "btc": r["btc"] if r["btc"] is not None else r["btc_computed"],
                   "indirect_pct": r["indirect_pct"], "direct_pct": r["direct_pct"], "dealers_pct": r["dealers_pct"],
                   "high": r["high"], "offering": r["offering"], "reopening": r["reopening"]} for r in rs]
        last, prev = out[k][-1], out[k][-(last_n + 1):-1]
        avg = {f: _mean(p[f] for p in prev) for f in ("btc", "indirect_pct", "dealers_pct")}
        summary.append({"key": k, "type": rs[-1]["type"], "count": len(rs), "last_date": last["date"],
                        "btc": last["btc"], "btc_avg": avg["btc"], "indirect_pct": last["indirect_pct"],
                        "indirect_avg": avg["indirect_pct"], "dealers_pct": last["dealers_pct"], "dealers_avg": avg["dealers_pct"],
                        "high": last["high"], "rate_basis": rs[-1]["rate_basis"], "prev_n": len(prev)})
    order = {t: i for i, t in enumerate(US_TYPES)}
    summary.sort(key=lambda s: (order.get(s["type"], 99), _term_days(s["key"])))
    return out, summary


def _term_days(key: str) -> float:
    """'Note 10-Year' -> 3652; 'Bill 13-Week' -> 91; '9-Year 10-Month' adds both (for sorting only)."""
    total, num = 0.0, None
    for tok in key.replace("-", " ").split():
        if tok.isdigit():
            num = int(tok)
        elif num is not None:
            total += num * {"Year": 365.25, "Month": 30.4, "Week": 7, "Day": 1}.get(tok, 0)
            num = None
    return total


def us_view(q: dict) -> dict:
    """AUCT US: Treasury auction results (bid-to-cover recomputed and checked, bidder shares), calendar, demand.

    q: years= 1–30 (default 2); type= Bill|CMB|Note|Bond|TIPS|FRN"""
    years = _int(q, "years", 2, 1, 30)
    kind = (q.get("type") or "").strip()
    notes, errors = [], []
    hist, h_at, h_stale = us.history(years)
    try:
        rec, r_at, r_stale = us.recent()
    except Exception as e:  # noqa: BLE001 — FiscalData alone still answers
        rec, r_at, r_stale = [], None, True
        errors.append(f"TreasuryDirect: {e}")
    try:
        up, _, _ = us.upcoming()
    except Exception as e:  # noqa: BLE001
        up = []
        errors.append(f"TreasuryDirect (calendário): {e}")
    rows = us.merge(hist, rec)
    fd_last = max((r["auction_date"] for r in hist if r["has_results"]), default=None)
    if kind:
        rows = [r for r in rows if r["type"] == kind]
        up = [r for r in up if r["type"] == kind]
    demand, summary = us_demand(rows)
    checked = [r for r in rows if r["btc_check"] is not None]
    mism = [{"cusip": r["cusip"], "date": r["auction_date"], "reported": r["btc"], "computed": r["btc_computed"]}
            for r in checked if not r["btc_check"]]
    notes.append("Tail não calculado: FiscalData e TreasuryDirect não publicam o rendimento when-issued das 13h; "
                 "mostramos máxima − mediana e % alocado na máxima.|Tail not computed: FiscalData and TreasuryDirect do "
                 "not publish the 1 pm when-issued yield; high − median and % allotted at the high are shown instead.")
    if fd_last:
        notes.append(f"FiscalData tem resultados até {fd_last}; leilões posteriores vêm do TreasuryDirect "
                     f"(últimos {us.RECENT_DAYS} dias).|FiscalData has results up to {fd_last}; later auctions come from "
                     f"TreasuryDirect (last {us.RECENT_DAYS} days).")
    return {
        "years": years, "type": kind or None, "auctions": rows[:MAX_ROWS], "count": len(rows), "upcoming": up,
        "demand": demand, "summary": summary,
        "checks": {"btc_checked": len(checked), "btc_mismatch": mism[:50],
                   "shares_checked": sum(1 for r in rows if r["shares_check"] is not None),
                   "shares_mismatch": sum(1 for r in rows if r["shares_check"] is False)},
        "fiscaldata_last_results": fd_last, "notes": notes, "errors": errors, "tail_available": False,
        "source": f"{us.SOURCE} + {us.SOURCE_TD}", "url": us.PAGE_FD, "url_td": us.PAGE_TD,
        "ingested_at": r_at or h_at, "stale": bool(h_stale or r_stale),
    }


def wall(securities: list[dict], today: date | None = None, months: int = 36) -> dict:
    """Outstanding (US$ bn) by maturity month for the next `months` and by year after that, split by class."""
    today = today or date.today()
    start = today.replace(day=1).isoformat()[:7]
    by_month: dict[str, dict] = {}
    by_year: dict[str, dict] = {}
    end_y, end_m = divmod(today.month - 1 + months, 12)
    cut = f"{today.year + end_y:04d}-{end_m + 1:02d}"
    for s in securities:
        if s["outstanding"] is None or s["maturity"][:7] < start:
            continue
        bucket = by_month.setdefault(s["maturity"][:7], {}) if s["maturity"][:7] < cut else by_year.setdefault(s["maturity"][:4], {})
        bucket[s["class"]] = bucket.get(s["class"], 0.0) + s["outstanding"] / 1e3
    rows = lambda d: [{"period": k, "by_class": v, "total": sum(v.values())} for k, v in sorted(d.items())]
    return {"months": rows(by_month), "years": rows(by_year)}


def us_maturities(q: dict) -> dict:
    """AUCT US maturities: marketable Treasury debt outstanding by maturity month/year (MSPD table 3).

    q: months= 6–120 monthly buckets before yearly ones (default 36)"""
    m, at, stale = us.maturities()
    months = _int(q, "months", 36, 6, 120)
    w = wall(m["securities"], months=months)
    total = sum(s["outstanding"] or 0 for s in m["securities"]) / 1e3
    nxt12 = sum(r["total"] for r in w["months"][:12])
    return {"record_date": m["record_date"], **w, "total_bn": total,
            "total_marketable_bn": None if m["total_marketable"] is None else m["total_marketable"] / 1e3,
            "next_12m_bn": nxt12, "check": m.get("check"), "classes": sorted({s["class"] for s in m["securities"]}), "count": len(m["securities"]),
            "note": "Valor de face em circulação (TIPS com ajuste de inflação); US$ bi. Fonte: MSPD tabela 3 (mensal).|"
                    "Outstanding face value (TIPS inflation-adjusted); US$ bn. Source: MSPD table 3 (monthly).",
            "source": us.SOURCE, "url": us.PAGE_MSPD, "ingested_at": at, "stale": stale}


def br_demand(rows: list[dict]) -> dict:
    """Per title, one point per auction date (sales to the whole market only): offered/accepted (units, first round),
    accepted ÷ offered, financial (R$ mm, both rounds), cut-off rate weighted by accepted quantity."""
    out: dict[str, dict[str, dict]] = {}
    for r in rows:
        if r["offer"] != "sale" or r["audience"] != "TodoMercado":
            continue
        p = out.setdefault(r["title"], {}).setdefault(r["date"], {"date": r["date"], "offered": 0.0, "accepted": 0.0,
                                                                   "financial_mm": 0.0, "_w": 0.0, "_rw": 0.0, "lots": 0})
        p["offered"] += r["offered"] or 0
        p["accepted"] += r["accepted"] or 0
        p["financial_mm"] += r["financial_mm"] or 0
        p["lots"] += 1
        if r["rate_cut"] is not None and r["accepted"]:
            p["_w"] += r["accepted"]
            p["_rw"] += r["accepted"] * r["rate_cut"]
    res = {}
    for title, pts in out.items():
        lst = []
        for p in sorted(pts.values(), key=lambda x: x["date"]):
            w, rw = p.pop("_w"), p.pop("_rw")
            p["accept_ratio"] = p["accepted"] / p["offered"] if p["offered"] else None
            p["rate_cut_w"] = rw / w if w else None
            lst.append(p)
        res[title] = lst
    return res


def br_wall(rows: list[dict], today: date | None = None) -> list[dict]:
    """Financial volume sold in the window by maturity year and title (R$ bn) — issuance, NOT the outstanding stock."""
    today = today or date.today()
    by: dict[str, dict] = {}
    for r in rows:
        if r["offer"] != "sale" or not r["financial_mm"] or not r["maturity"] or r["maturity"] < today.isoformat():
            continue
        b = by.setdefault(r["maturity"][:4], {})
        b[r["title"]] = b.get(r["title"], 0.0) + r["financial_mm"] / 1e3
    return [{"year": y, "by_title": v, "total": sum(v.values())} for y, v in sorted(by.items())]


def br_view(q: dict) -> dict:
    """AUCT BR: Tesouro Nacional auctions from BCB Selic — offered vs accepted, average/cut-off rate, volume.

    q: years= 1–19 (default 2); audience= all|market|dealers; offer= all|sale|buyback|exchange"""
    years = _int(q, "years", 2, 1, 19)
    audience = (q.get("audience") or "all").lower()
    offer = (q.get("offer") or "all").lower()
    if audience not in ("all", "market", "dealers"):
        raise ValueError("audience deve ser all, market ou dealers")
    if offer not in ("all", "sale", "buyback", "exchange"):
        raise ValueError("offer deve ser all, sale, buyback ou exchange")
    this = date.today().year
    rows, at, stale = [], None, False
    for y in range(this - years + 1, this + 1):
        rs, a, s = br.year(y)
        rows += rs
        at, stale = a or at, stale or s
    if audience != "all":
        want = "TodoMercado" if audience == "market" else "SomenteDealerApto"
        rows = [r for r in rows if r["audience"] == want]
    if offer != "all":
        rows = [r for r in rows if r["offer"] == offer]
    rows.sort(key=lambda r: (r["date"] or "", r["title"], r["maturity"] or ""), reverse=True)
    last = rows[0]["date"] if rows else None
    last_rows = [r for r in rows if r["date"] == last]
    return {
        "years": years, "audience": audience, "offer": offer, "auctions": rows[:MAX_ROWS], "count": len(rows),
        "last_date": last, "last": last_rows, "demand": br_demand(rows), "wall": br_wall(rows),
        "notes": ["Selic não publica a quantidade demandada: não há bid-to-cover; 'aceito/ofertado' é a fração da oferta "
                  "vendida na 1ª rodada.|Selic does not publish the quantity bid: there is no bid-to-cover; "
                  "'accepted/offered' is the share of the offer sold in the first round.",
                  "Vencimentos = volume vendido nos leilões da janela, por ano de vencimento — não é o estoque da dívida.|"
                  "Maturities = volume sold in the window's auctions, by maturity year — not the outstanding debt stock.",
                  "Taxa da LFT = ágio/deságio sobre a Selic (% a.a.).|LFT rate = spread over Selic (% p.a.)."],
        "source": br.SOURCE, "url": br.PAGE, "ingested_at": at, "stale": stale,
    }


ROUTES_GET = [
    (r"^/api/auct/us$", us_view),
    (r"^/api/auct/us/maturities$", us_maturities),
    (r"^/api/auct/br$", br_view),
]
