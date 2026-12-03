"""PersonalBB Second Measure: the Python facade over the licensed panel feeds of smfeeds.py (no routes).

- spend_index(): the daily consumer-spend tree of a feed — total -> NAICS sector -> subsector (MCC crosswalk in
  smf_mcc.json), or total -> channel -> sector — for the econ session's WMA dataset US.SPEND.
- feed_metrics_for() / metric_series() / metric_by_periods(): the `feed_*` metrics of ALTD (docs/altd.md section 7)
  for a ticker that an imported feed maps.

Feed choice: the most recent ready feed that is not synthetic (and, for a ticker, maps it); the synthetic DEMO only
when it is the only feed, and then every result says `synthetic: true` with a note.

Panel normalisation: members join and leave a panel, so a raw sum grows with the panel. Flows (sales, transactions,
customers) are scaled day by day to the panel size on the feed's last day: value(d) = raw(d) x N(last) / N(d), where
N(d) = members whose tenure (first to last transaction, or the panel_member file's dates) covers day d. A feed only
shows a member from its first transaction in the file to its last, so tenure inferred from purchases gets a grace at
both edges: a member first seen within the grace of the feed's first day counts from that day, one last seen within
the grace of its last day still counts then (without it, N(d) fills up over a feed's first weeks and its start is
scaled up, and empties over its last ones). The grace grows with how often the feed's members buy (tenure()):
GRACE_GAPS (5) x the median of the members' mean gap between transaction days, kept between GRACE_DAYS (60) and
GRACE_MAX (183). Dates a panel_member file gives are used as they are, without grace. Ratios (ATV, transactions or
sales per customer) need no scaling. Only rows in the feed's main currency count.
"""

import bisect
import json
import statistics
import threading
from collections import defaultdict
from datetime import date, timedelta

from . import smfeeds

METRIC_IDS = ("feed_sales", "feed_transactions", "feed_customers", "feed_atv", "feed_tpc", "feed_spc")
BASE = {"feed_sales": "sales", "feed_transactions": "transactions", "feed_customers": "customers",
        "feed_atv": "atv", "feed_tpc": "tpc", "feed_spc": "spc"}
LABELS = {
    "feed_sales": ["Vendas observadas (feed)", "Observed Sales (feed)"],
    "feed_transactions": ["Transações observadas (feed)", "Observed Transactions (feed)"],
    "feed_customers": ["Clientes observados (feed)", "Observed Customers (feed)"],
    "feed_atv": ["Ticket médio (feed)", "Average Transaction Value (feed)"],
    "feed_tpc": ["Transações por cliente (feed)", "Transactions per Customer (feed)"],
    "feed_spc": ["Vendas por cliente (feed)", "Sales per Customer (feed)"],
}
AGG_METRIC = {"sales": "sales", "transactions": "transactions", "customers": "customers", "atv": "avg_ticket",
              "tpc": "transactions_per_customer", "spc": "sales_per_customer"}
FLOWS = ("sales", "transactions")
GRACE_DAYS = 60                 # the least tenure grace at each edge of a feed (module doc)
GRACE_MAX = 183                 # ... and the most
GRACE_GAPS = 5                  # grace = GRACE_GAPS x the median member's mean gap between transaction days
MIN_MONTH_COVERAGE = 0.9
CACHE_MAX = 32
CHANNEL_LABELS = {"online": ["Online", "Online"], "in_store": ["Lojas físicas", "In-store"],
                  "unknown": ["Canal desconhecido", "Unknown channel"]}
DIMS = ("income_band", "age_band", "geo_code", "channel", "card_type")

NOTE_DEMO_ONLY = {"pt": "O único feed importado é o DEMO sintético: estes números não são dados reais.",
                  "en": "The only imported feed is the synthetic DEMO: these numbers are not real data."}
NOTE_SPEND = {"pt": "Gasto observado no painel por setor NAICS a partir do MCC (smf_mcc.json, aproximado); saques e "
                    "quase-dinheiro ficam de fora; MCC desconhecido = 'Não classificado'; os três últimos dias são "
                    "provisórios (lançamentos atrasados).",
              "en": "Observed panel spend by NAICS sector from the MCC (smf_mcc.json, approximate); cash and "
                    "quasi-cash are left out; unknown MCC = 'Unclassified'; the last three days are provisional (late "
                    "postings)."}
NOTE_AGG = {"pt": "Feed agregado do fornecedor: valores como entregues (sem normalização pelo PersonalBB).",
            "en": "Vendor aggregate feed: values as delivered (no PersonalBB normalisation)."}

_cache: dict = {}
_cache_lock = threading.Lock()


def clear_cache() -> None:
    with _cache_lock:
        _cache.clear()


def _cached(key, build):
    key = (smfeeds.generation(), str(smfeeds.db_path())) + tuple(key)
    with _cache_lock:
        if key in _cache:
            return _cache[key]
    val = build()
    with _cache_lock:
        while len(_cache) >= CACHE_MAX:
            _cache.pop(next(iter(_cache)))
        _cache[key] = val
    return val


# ------------------------------------------------------------------ feed choice

def _ticker(sec: str) -> str:
    """'WING.US', 'WING US Equity', 'wing' -> 'WING'; 'MGLU3' stays (the import cuts tickers the same way)."""
    t = smfeeds.norm_ticker(sec)
    if not t:
        raise ValueError("sec: obrigatório / required")
    return t


def _metric(metric: str) -> str:
    m = str(metric or "").strip().lower()
    if m not in BASE:
        raise ValueError(f"metric: {' | '.join(METRIC_IDS)}")
    return BASE[m]


def _pool() -> list[dict]:
    """Ready feeds to read, most recent first: the non-synthetic ones, or the DEMO when it is the only feed."""
    feeds = smfeeds.ready_feeds()
    real = [f for f in feeds if not f["synthetic"]]
    return real or feeds


def _feed_for(sec: str):
    """(feed, brands of the ticker, primary brand first) of the most recent feed that maps the ticker, or None."""
    tk = _ticker(sec)
    for f in _pool():
        brands = smfeeds.brands_with_ticker(f["id"], tk)
        if brands:
            return f, brands
    return None


def _need_feed(sec: str):
    hit = _feed_for(sec)
    if hit is None:
        raise LookupError(f"{sec}: nenhum feed importado mapeia este ticker / no imported feed maps this ticker")
    return hit


def _feed_info(f: dict) -> dict:
    return {"id": f["id"], "name": f["name"], "vendor": f["vendor"], "kind": f["kind"], "synthetic": f["synthetic"],
            "first": f["first"], "last": f["last"], "members": f["members"], "currency": smfeeds.main_currency(f),
            "imported_at": f["imported_at"]}


def _notes(f: dict, *extra) -> list:
    out = [smfeeds.NOTE_SYNTHETIC, NOTE_DEMO_ONLY] if f["synthetic"] else []
    return out + [n for n in extra if n]


# ------------------------------------------------------------------ panel size and active days

def _days(a: str, b: str) -> int:
    return (date.fromisoformat(b[:10]) - date.fromisoformat(a[:10])).days


def tenure(feed: dict) -> dict:
    """How panel_size reads the members' tenure (module doc), computed once per feed generation: {"grace": days at
    each edge, "median_gap": the median member's mean gap in days between its transaction days (over the members
    with two or more; None when none has, and the grace is GRACE_DAYS), "measured": that member count, "file": what
    the feed's panel_member file gave (smfeeds._members_info; None without a file or when it gave no date),
    "inferred": None when every date comes from purchases, else a bytearray by member id whose bit 1 / bit 2 say
    that the member's first / last day does not come from the file (only those get the grace)}. With a member file, a
    first day earlier (a last day later) than the member's transactions is the file's; a date equal to them is read
    as the file's only when the file dates that edge for every member it lists and lists every member with a
    transaction. A listed member without a transaction has the file's first day, and its last day is the file's
    unless it equals the first (the file gave none: the grace applies, as before)."""
    def build():
        db, fid = smfeeds._db(), feed["id"]
        row = db.execute("SELECT manifest FROM smf_feeds WHERE id = ?", (fid,)).fetchone()
        info = (json.loads(row[0] or "{}") if row else {}).get("members_file") or None
        if info and not (info.get("first_seen") or info.get("last_seen")):
            info = None                                 # demographics only: tenure comes from purchases
        per_member = ("SELECT member, MIN(date) AS f, MAX(date) AS l, COUNT(DISTINCT date) AS n FROM smf_transactions "
                      "WHERE feed = ? GROUP BY member")
        gaps, inferred = [], None
        if info is None:
            for _m, f0, l0, n in db.execute(per_member, (fid,)):
                if n >= 2:
                    gaps.append(_days(f0, l0) / (n - 1))
        else:
            listed = int(info.get("members") or 0)
            whole = bool(listed) and info.get("unlisted") == 0
            all_first = whole and int(info.get("first_seen") or 0) >= listed
            all_last = whole and int(info.get("last_seen") or 0) >= listed
            top = db.execute("SELECT MAX(mid) FROM smf_members WHERE feed = ?", (fid,)).fetchone()[0] or 0
            inferred = bytearray(top + 1)               # members without a transaction: the file's dates (0)
            if not all_last:                            # ... but last = first: the file gave no last day
                for (mid,) in db.execute("SELECT mid FROM smf_members WHERE feed = ? AND txns = 0 AND "
                                         "last_seen = first_seen", (fid,)):
                    inferred[mid] = 2
            for mid, fs, ls, f0, l0, n in db.execute(
                    f"SELECT m.mid, m.first_seen, m.last_seen, t.f, t.l, t.n FROM smf_members m JOIN ({per_member}) t "
                    f"ON t.member = m.mid WHERE m.feed = ?", (fid, fid)):
                if n >= 2:
                    gaps.append(_days(f0, l0) / (n - 1))
                inferred[mid] = (0 if all_first or (fs and fs[:10] < f0) else 1) | \
                    (0 if all_last or (ls and ls[:10] > l0) else 2)
        med = statistics.median(gaps) if gaps else None
        grace = GRACE_DAYS if med is None else min(GRACE_MAX, max(GRACE_DAYS, round(GRACE_GAPS * med)))
        return {"grace": grace, "median_gap": None if med is None else round(med, 1), "measured": len(gaps),
                "file": info, "inferred": inferred}
    return _cached(("tenure", feed["id"]), build)


def note_normalized(feed: dict) -> dict:
    """NOTE_NORMALIZED of a transaction feed: the panel normalisation, with the grace in days it used (tenure())."""
    t = tenure(feed)
    g, gap = t["grace"], t["median_gap"]
    pt = ("Fluxos normalizados pelo tamanho do painel: valor do dia x membros no último dia / membros no painel "
          "naquele dia (o crescimento do painel não vira crescimento de vendas).")
    en = ("Flows normalised by panel size: the day's value x members on the last day / members in the panel that day "
          "(panel growth does not show up as sales growth).")
    if t["inferred"] is not None and not any(t["inferred"]):
        return {"pt": pt + " Permanência no painel pelas datas do arquivo de membros, como estão.",
                "en": en + " Tenure from the member file's dates, as they are."}
    why = (f"{g} dias = {GRACE_GAPS} x o intervalo mediano entre os dias de compra dos membros ({gap:g} dias), entre "
           f"{GRACE_DAYS} e {GRACE_MAX}" if gap is not None else f"{g} dias: poucas compras repetidas para medir o "
           f"intervalo",
           f"{g} days = {GRACE_GAPS} x the members' median gap between purchase days ({gap:g} days), kept between "
           f"{GRACE_DAYS} and {GRACE_MAX}" if gap is not None else f"{g} days: too few repeat purchases to measure "
           f"the gap")
    pt += (f" O tamanho do painel é estimado nos primeiros e últimos {g} dias do feed ({why[0]}). Um membro visto "
           "pela primeira vez na janela inicial conta desde o primeiro dia. Um membro visto pela última vez na "
           "janela final conta até o último dia.")
    en += (f" The panel size is inferred in the feed's first and last {g} days ({why[1]}). A member first seen in "
           "the opening window counts from the first day. A member last seen in the closing window counts through "
           "the last day.")
    if t["file"]:
        pt += " As datas do arquivo de membros valem como estão: a folga vale só para o que vem das compras."
        en += " The member file's dates are used as they are: the grace applies only to tenure inferred from purchases."
    return {"pt": pt, "en": en}


def panel_size(feed: dict, tier: str | None = None) -> dict[str, int]:
    """{day: members in the panel} over the feed's coverage, optionally for one income band (see the module doc and
    tenure())."""
    def build():
        t = tenure(feed)
        flags = t["inferred"]
        first, last = date.fromisoformat(feed["first"]), date.fromisoformat(feed["last"])
        lead = (first + timedelta(days=t["grace"])).isoformat()
        grace = (last - timedelta(days=t["grace"])).isoformat()
        n = (last - first).days + 1
        diff = [0] * (n + 1)
        sql, args = "SELECT mid, first_seen, last_seen FROM smf_members WHERE feed = ?", [feed["id"]]
        if tier:
            sql += " AND income_band = ?"
            args.append(tier)
        for mid, f0, l0 in smfeeds._db().execute(sql, args):
            # both edges of the file cut tenures inferred from purchases (module doc): a member first seen within the
            # grace of its first day was there from that day, one last seen within the grace of its last day is still
            # there on it; dates from a member file stay as they are
            bits = 3 if flags is None else (flags[mid] if mid < len(flags) else 0)
            f0 = feed["first"] if not f0 or (bits & 1 and f0 <= lead) else f0
            l0 = feed["last"] if not l0 or (bits & 2 and l0 >= grace) else l0
            i = max(0, (date.fromisoformat(f0[:10]) - first).days)
            j = min(n, (date.fromisoformat(l0[:10]) - first).days + 1)
            if j > i:
                diff[i] += 1
                diff[j] -= 1
        out, run = {}, 0
        for k in range(n):
            run += diff[k]
            out[(first + timedelta(days=k)).isoformat()] = run
        return out
    return _cached(("size", feed["id"], tier), build)


def active_days(feed: dict) -> list[str]:
    """Days with any transaction in the feed, ascending (a day without one is missing, never zero)."""
    return _cached(("days", feed["id"]), lambda: [r[0] for r in smfeeds._db().execute(
        "SELECT DISTINCT date FROM smf_transactions WHERE feed = ? ORDER BY date", (feed["id"],))])


def _ref(size: dict, feed: dict) -> int:
    return size.get(feed["last"]) or max(size.values(), default=0)


def _in(brands: list[str]) -> str:
    return ", ".join("?" * len(brands))


# ------------------------------------------------------------------ ALTD feed metrics

def feed_metrics_for(sec: str) -> list[str]:
    """The feed_* metric ids an imported feed gives for this ticker ([] when no feed maps it)."""
    hit = _feed_for(sec)
    if hit is None:
        return []
    f, brands = hit
    if f["kind"] == "txn":
        return list(METRIC_IDS)
    have = {r["metric"] for b in brands for r in smfeeds._agg_rows(f, b) if not any(r[c] for c in DIMS)}
    derived = {"atv": {"sales", "transactions"}, "tpc": {"transactions", "customers"}, "spc": {"sales", "customers"}}
    return [m for m in METRIC_IDS if AGG_METRIC[BASE[m]] in have or derived.get(BASE[m], {None}) <= have]


def metric_series(sec: str, metric: str) -> dict:
    """A series (docs/altd.md section 2) of one feed metric for a ticker: sales and transactions as daily flows,
    customers / ATV / per-customer metrics per calendar month (months covered < 90 % left out); vendor aggregate
    feeds as delivered (freq P). LookupError when no feed maps the ticker."""
    base = _metric(metric)
    f, brands = _need_feed(sec)
    head = {"metric": metric, "label": LABELS[metric], "provider": "feeds", "sec": sec, "ticker": _ticker(sec),
            "brands": brands, "feed": _feed_info(f), "synthetic": f["synthetic"], "fixture": False,
            "source": {"id": f"smf:{f['id']}", "label": f"{f['name']} ({f['vendor'] or '?'})",
                       "fetched_at": f["imported_at"]}}
    if f["kind"] == "agg":
        ptype, pts = _agg_points(f, brands, base)
        return {**head, "freq": "P", "kind": "flow" if base in FLOWS else ("stock" if base == "customers" else "level"),
                "points": [[e, v, s] for s, e, v in pts], "vendor_period": ptype, "normalized": False,
                "unit": _unit(f, base, False), "notes": _notes(f, NOTE_AGG)}
    points = _cached(("series", f["id"], tuple(brands), base), lambda: _txn_series(f, brands, base))
    out = {**head, "points": [list(p) for p in points], "normalized": base not in ("atv", "tpc", "spc"),
           "unit": _unit(f, base, True), "notes": _notes(f, note_normalized(f))}
    if base in FLOWS:
        last = date.fromisoformat(f["last"])
        out.update(freq="D", kind="flow",
                   provisional_from=(last - timedelta(days=smfeeds.PROVISIONAL_DAYS - 1)).isoformat())
    else:
        out.update(freq="M", kind="stock" if base == "customers" else "level")
    return out


def _unit(f: dict, base: str, normalized: bool) -> str:
    money = smfeeds.main_currency(f).lower()
    u = {"sales": money, "transactions": "count", "customers": "count", "atv": money, "tpc": "ratio",
         "spc": money}[base]
    return f"{u}_panel_normalized" if normalized and base in ("sales", "transactions", "customers") else u


def _txn_series(f: dict, brands: list[str], base: str) -> list:
    db = smfeeds._db()
    size = panel_size(f)
    ref = _ref(size, f)
    args = [f["id"], smfeeds.main_currency(f), *brands]
    if base in FLOWS:
        by_day = {r[0]: (r[1], r[2]) for r in db.execute(
            f"SELECT date, SUM(amount), SUM(amount > 0) FROM smf_transactions WHERE feed = ? AND currency = ? AND "
            f"brand IN ({_in(brands)}) GROUP BY date", args)}
        out = []
        for d in active_days(f):
            n = size.get(d)
            if not n:
                continue
            s, t = by_day.get(d, (0.0, 0))
            out.append([d, round((s if base == "sales" else t) * ref / n, 4)])
        return out
    kx = smfeeds._pkey_sql("M", "date")
    rows = {r[0]: r[1:] for r in db.execute(
        f"SELECT {kx} AS k, SUM(amount), SUM(amount > 0), COUNT(DISTINCT CASE WHEN amount > 0 THEN member END) "
        f"FROM smf_transactions WHERE feed = ? AND currency = ? AND brand IN ({_in(brands)}) GROUP BY k", args)}
    days = active_days(f)
    out = []
    for k in smfeeds.period_keys(f["first"], f["last"], "M"):
        start, end, _ = smfeeds.period_bounds(k, "M")
        covered = [d for d in days[bisect.bisect_left(days, start):bisect.bisect_right(days, end)] if size.get(d)]
        total = (date.fromisoformat(end) - date.fromisoformat(start)).days + 1
        if len(covered) < MIN_MONTH_COVERAGE * total:
            continue
        s, t, c = rows.get(k, (0.0, 0, 0))
        out.append([end, _ratio_value(base, s or 0.0, t or 0, c or 0, ref, covered, size)])
    return out


def _ratio_value(base: str, s: float, t: int, c: int, ref: int, covered: list[str], size: dict):
    if base == "customers":
        mean_n = sum(size[d] for d in covered) / len(covered)
        return round(c * ref / mean_n, 4) if mean_n else None
    if base == "atv":
        return round(s / t, 4) if t else None
    if base == "tpc":
        return round(t / c, 4) if c else None
    return round(s / c, 4) if c else None  # spc


def metric_by_periods(sec: str, metric: str, periods: list[dict]) -> list[dict]:
    """Exact values of a feed metric over arbitrary periods (fiscal quarters): [{"label", "start", "end", "value",
    "coverage" (share of the period's days with panel data), "days", "through", "raw", "n_txn", "synthetic"}].
    Flows are the sum of the normalised daily values (the same as summing metric_series); customers are distinct
    customers over the whole period, normalised by the mean panel size; ATV / TPC / SPC are ratios of the period's
    totals. Never extrapolated: a partly covered period keeps its coverage."""
    base = _metric(metric)
    f, brands = _need_feed(sec)
    if f["kind"] == "agg":
        return _agg_by_periods(f, brands, base, periods)
    db = smfeeds._db()
    size = panel_size(f)
    ref = _ref(size, f)
    days = active_days(f)
    out = []
    for p in periods or []:
        start, end = str(p.get("start") or "")[:10], str(p.get("end") or "")[:10]
        try:
            total = (date.fromisoformat(end) - date.fromisoformat(start)).days + 1
        except ValueError:
            raise ValueError("periods: start / end YYYY-MM-DD") from None
        row = {"label": p.get("label"), "start": start, "end": end, "value": None, "coverage": 0.0,
               "days": max(total, 0), "through": None, "raw": None, "n_txn": 0, "synthetic": f["synthetic"]}
        out.append(row)
        covered = [d for d in days[bisect.bisect_left(days, start):bisect.bisect_right(days, end)] if size.get(d)]
        if total <= 0 or not covered:
            continue
        row.update(coverage=round(len(covered) / total, 4), through=covered[-1])
        args = [f["id"], smfeeds.main_currency(f), *brands, covered[0], covered[-1]]
        where = f"feed = ? AND currency = ? AND brand IN ({_in(brands)}) AND date BETWEEN ? AND ?"
        if base in FLOWS:
            raw = value = 0.0
            n_txn = 0
            for d, s, t in db.execute(f"SELECT date, SUM(amount), SUM(amount > 0) FROM smf_transactions WHERE {where} "
                                      f"GROUP BY date", args):
                v = s if base == "sales" else t
                n_txn += t
                if size.get(d):
                    raw += v
                    value += v * ref / size[d]
            row.update(value=round(value, 4), raw=round(raw, 4), n_txn=n_txn)
        else:
            s, t, c = db.execute(f"SELECT SUM(amount), SUM(amount > 0), COUNT(DISTINCT CASE WHEN amount > 0 THEN "
                                 f"member END) FROM smf_transactions WHERE {where}", args).fetchone()
            s, t, c = s or 0.0, t or 0, c or 0
            value = _ratio_value(base, s, t, c, ref, covered, size)
            row.update(value=value, n_txn=t, raw=c if base == "customers" else value)
    return out


# ------------------------------------------------------------------ vendor aggregate feeds (as delivered)

def _agg_points(f: dict, brands: list[str], base: str):
    """(vendor period type, [(start, end, value)]) at the finest period the vendor delivered. Flows add up over the
    ticker's brands; customers and ratios come from its primary brand (customers do not add up)."""
    rows = [r for b in brands for r in smfeeds._agg_rows(f, b) if not any(r[c] for c in DIMS)]
    types = {r["period_type"] for r in rows}
    ptype = next((t for t in "DWMQ" if t in types), None)
    if ptype is None:
        return None, []
    vals: dict = defaultdict(dict)
    for r in rows:
        if r["period_type"] != ptype:
            continue
        # a row without an end lasts one period from its start (smfeeds' Observed keys the same rows the same way)
        key = (r["period_start"], r["period_end"] or smfeeds.end_from_start(r["period_start"], ptype))
        m = r["metric"]
        if base in FLOWS and m == AGG_METRIC[base]:
            vals[m][key] = vals[m].get(key, 0.0) + r["value"]
        elif r["entity_name"] == brands[0]:
            vals[m][key] = r["value"]
    want = AGG_METRIC[base]
    if vals.get(want):
        series = vals[want]
    else:
        num, den = {"atv": ("sales", "transactions"), "tpc": ("transactions", "customers"),
                    "spc": ("sales", "customers")}.get(base, (None, None))
        a, b = vals.get(num) or {}, vals.get(den) or {}
        series = {k: a[k] / b[k] for k in a if b.get(k)}
    return ptype, sorted((k[0], k[1], v) for k, v in series.items())


def _agg_by_periods(f: dict, brands: list[str], base: str, periods: list[dict]) -> list[dict]:
    _ptype, pts = _agg_points(f, brands, base)
    out = []
    for p in periods or []:
        start, end = str(p.get("start") or "")[:10], str(p.get("end") or "")[:10]
        total = (date.fromisoformat(end) - date.fromisoformat(start)).days + 1
        acc = wsum = 0.0
        covered = 0
        through = None
        for s, e, v in pts:
            lo, hi = max(s, start), min(e, end)
            if lo > hi or v is None:
                continue
            days = (date.fromisoformat(hi) - date.fromisoformat(lo)).days + 1
            span = (date.fromisoformat(e) - date.fromisoformat(s)).days + 1
            covered += days
            through = max(through or hi, hi)
            if base in FLOWS:
                acc += v * days / span
            else:
                acc += v * days
                wsum += days
        value = (acc if base in FLOWS else (acc / wsum if wsum else None)) if covered else None
        out.append({"label": p.get("label"), "start": start, "end": end,
                    "value": round(value, 4) if value is not None else None,
                    "coverage": round(min(covered, total) / total, 4) if total > 0 else 0.0, "days": total,
                    "through": through, "raw": None, "n_txn": None, "synthetic": f["synthetic"]})
    return out


# ------------------------------------------------------------------ spend index (econ WMA US.SPEND)

def _spend_feed() -> dict:
    feeds = [f for f in _pool() if f["kind"] == "txn"]
    if not feeds:
        raise LookupError("sem feed de painel com transações importado / no panel feed (transaction-level) imported")
    return feeds[0]


def _mcc_info(mm: dict, mcc) -> tuple:
    """MCC -> (subsector or None, sector, default channel or None, excluded)."""
    code = str(mcc or "").strip()
    hit = mm["mcc"].get(code.zfill(4) if code.isdigit() else code)
    if hit is None and code.isdigit():
        n = int(code)
        hit = next((r for r in mm["ranges"] if r["from"] <= n <= r["to"]), None)
    if hit is None:
        return None, "other", None, False
    naics = hit["naics"]
    sector = "44-45" if naics[:2] in ("44", "45") else "48-49" if naics[:2] in ("48", "49") else naics[:2]
    return naics, sector, hit.get("channel"), bool(hit.get("exclude"))


def spend_index(group_by: str = "sector", tier: str | None = None, start: str | None = None) -> dict:
    """The daily consumer-spend tree of the panel (docs/altd.md section 8): {"title", "source", "ingested_at",
    "stale", "tiers", "tier", "nodes": [{"id", "parent", "label", "naics", "channel"}], "daily": {node id: [[date,
    value, provisional]]}, "unit": "usd_panel_normalized", "synthetic", "feed", ...}. The root is the total and every
    node's children add up to it each day. group_by "sector" (total -> sector -> subsector) or "channel" (total ->
    channel -> sector); tier = "all" or one income band of the feed (the members of that band and their panel size);
    start = first day (YYYY-MM-DD). No transaction feed -> LookupError ("no panel feed")."""
    group_by = str(group_by or "sector").strip().lower()
    if group_by not in ("sector", "channel"):
        raise ValueError("group_by: sector | channel")
    if start:
        try:
            start = date.fromisoformat(str(start)[:10]).isoformat()
        except ValueError:
            raise ValueError("start: YYYY-MM-DD") from None
    f = _spend_feed()
    bands = list((f.get("band_def") or {}).keys()) or [r[0] for r in smfeeds._db().execute(
        "SELECT DISTINCT income_band FROM smf_members WHERE feed = ? AND income_band IS NOT NULL ORDER BY 1",
        (f["id"],))]
    tiers = ["all"] + bands
    tier = str(tier or "all").strip()
    if tier not in tiers:
        raise ValueError(f"tier: {' | '.join(tiers)}")
    res = _cached(("spend", f["id"], group_by, tier, start or ""), lambda: _spend_build(f, group_by, tier, start))
    return {**res, "tiers": tiers, "nodes": [dict(n) for n in res["nodes"]],
            "daily": {k: [list(p) for p in v] for k, v in res["daily"].items()}}


def _spend_build(f: dict, group_by: str, tier: str, start: str | None) -> dict:
    db = smfeeds._db()
    mm = smfeeds.mcc_map()
    ccy = smfeeds.main_currency(f)
    join, where, args = "", "t.feed = ? AND t.currency = ?", [f["id"], ccy]
    if tier != "all":
        join = "JOIN smf_members m ON m.feed = t.feed AND m.mid = t.member"
        where += " AND m.income_band = ?"
        args.append(tier)
    if start:
        where += " AND t.date >= ?"
        args.append(start)
    rows = list(db.execute(f"SELECT t.date, t.mcc, NULL, t.channel, SUM(t.amount) FROM smf_transactions t {join} "
                           f"WHERE {where} AND t.mcc IS NOT NULL GROUP BY t.date, t.mcc, t.channel", args))
    rows += list(db.execute(f"SELECT t.date, NULL, t.brand, t.channel, SUM(t.amount) FROM smf_transactions t {join} "
                            f"WHERE {where} AND t.mcc IS NULL GROUP BY t.date, t.brand, t.channel", args))
    info: dict = {}
    raw: dict = defaultdict(lambda: defaultdict(float))     # day -> leaf -> amount
    excluded = 0.0
    for d, mcc, brand, ch, s in rows:
        if mcc is None:
            mcc = (smfeeds.BRAND_INFO.get(brand) or (None, None))[1]
        k = (mcc, ch)
        if k not in info:
            naics, sector, default_ch, excl = _mcc_info(mm, mcc)
            chan = ch if ch in ("online", "in_store") else (default_ch or "unknown")
            leaf = (sector, naics if sector != "other" else None) if group_by == "sector" else (chan, sector)
            info[k] = None if excl else leaf
        leaf = info[k]
        if leaf is None:
            excluded += s or 0.0
            continue
        raw[d][leaf] += s or 0.0
    # the tree: leaves are (parent key, child key); level 1 = sector or channel
    totals: dict = defaultdict(float)
    for by_leaf in raw.values():
        for leaf, v in by_leaf.items():
            totals[leaf] += v
    level1: dict = defaultdict(float)
    for (a, _b), v in totals.items():
        level1[a] += v
    sectors, subsectors = mm["sectors"], mm["subsectors"]
    nodes = [{"id": "TOTAL", "parent": None, "label": ["Gasto total no painel", "Total panel spend"], "naics": None,
              "channel": None}]
    children: dict = defaultdict(list)                       # level-1 id -> [(node id, leaf)]
    order1 = sorted(level1, key=lambda a: (a == "other" or a == "unknown", -abs(level1[a]), a))
    for a in order1:
        if group_by == "sector":
            nodes.append({"id": a, "parent": "TOTAL", "label": list(sectors.get(a, sectors["other"])),
                          "naics": None if a == "other" else a, "channel": None})
            subs = sorted({b for (x, b) in totals if x == a and b}, key=lambda b: (-abs(totals[(a, b)]), b))
            for b in subs:
                nodes.append({"id": b, "parent": a, "label": list(subsectors.get(b, [b, b])), "naics": b,
                              "channel": None})
                children[a].append((b, (a, b)))
            if not subs:
                children[a].append((None, (a, None)))
        else:
            nodes.append({"id": a, "parent": "TOTAL", "label": list(CHANNEL_LABELS.get(a, [a, a])), "naics": None,
                          "channel": a})
            for b in sorted({b for (x, b) in totals if x == a}, key=lambda b: (b == "other", -abs(totals[(a, b)]), b)):
                nid = f"{a}:{b}"
                nodes.append({"id": nid, "parent": a, "label": list(sectors.get(b, sectors["other"])),
                              "naics": None if b == "other" else b, "channel": a})
                children[a].append((nid, (a, b)))
    tier_band = None if tier == "all" else tier
    size = panel_size(f, tier_band)
    ref = _ref(size, f)
    prov_from = (date.fromisoformat(f["last"]) - timedelta(days=smfeeds.PROVISIONAL_DAYS - 1)).isoformat()
    daily: dict = {n["id"]: [] for n in nodes}
    for d in active_days(f):
        if (start and d < start) or not size.get(d):
            continue
        k = ref / size[d]
        by_leaf = raw.get(d, {})
        prov = d >= prov_from
        total = 0.0
        for a in order1:
            s1 = 0.0
            for nid, leaf in children[a]:
                v = round(by_leaf.get(leaf, 0.0) * k, 2)
                s1 += v
                if nid is not None:
                    daily[nid].append([d, v, prov])
            s1 = round(s1, 2)
            daily[a].append([d, s1, prov])
            total += s1
        daily["TOTAL"].append([d, round(total, 2), prov])
    synthetic = bool(f["synthetic"])
    title = "PersonalBB Second Measure — consumer spend" + (" (DEMO: synthetic data, not real)" if synthetic else "")
    return {"title": title, "source": f"{f['name']} — {f['vendor'] or '?'}", "ingested_at": f["imported_at"],
            "stale": False, "tier": tier, "group_by": group_by, "nodes": nodes, "daily": daily,
            "unit": f"{ccy.lower()}_panel_normalized", "synthetic": synthetic, "feed": _feed_info(f),
            "provisional_from": prov_from, "panel": {"reference_members": ref, "reference_day": f["last"]},
            "excluded_cash_like": round(excluded, 2), "notes": _notes(f, NOTE_SPEND, note_normalized(f))}
