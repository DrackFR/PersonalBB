"""CAL GLOBAL: the market calendars (TradingView, ForexFactory, FXStreet) merged into the official BR/US calendar of econcal.

Order of authority, per row:
1. Official BR/US rows (IBGE, BCB, Focus, FRED, Fed) stay as they are; a market row for the same release (same
   country and day, time within OFFICIAL_SLACK, title matching OFFICIAL_MATCH[key]) is folded into it and only
   fills what the official sources lack — the consensus (forecast) above all, and prior/actual for releases
   without a series — converted to the official row's unit; the reference period (`ref`), the revised prior and the
   relevance come along. The row's source then reads "IBGE + TradingView".
2. TradingView rows for every requested country (its own forecast, actual, unit, agency).
3. ForexFactory (this week only; no actuals) cross-checks TradingView — the same event (same country, time within
   FF_SLACK, similar title) keeps TradingView's values, gains FF's forecast as `xcheck` and the higher importance —
   and is the fallback: FF rows without a TradingView twin (or all of them when TradingView fails) are listed as
   their own rows, labelled ForexFactory.
4. FXStreet (feeds=all; ~49 countries, past and future weeks) is matched the same way (FXS_SLACK, title tokens,
   equal values as a tie-breaker). On a twin it brings what the other feeds lack: the **revised** prior (then the
   row's prior becomes FXStreet's pre-revision `previous`, since TradingView's `previous` is already the revised
   value after a release), its consensus (the preferred survey), the four-level volatility (relevance), the
   reference period with the preliminary flag, the category and the indicator id (for /api/calendar/event).
   Unmatched FXStreet rows are listed as their own rows, labelled FXStreet.

decorate() then adds the display fields every row carries (period_label, relevance 1–4 + relevance_src, category,
currency, unit/scale/digits hints and a `text` per value, survey, revised, event_key) — see docs/econ-eco.md.

All three feeds are unofficial: personal use only, nothing is redistributed. TradingView and FXStreet are cached per
week (20 min for the current week — actuals come in —, 3 h ahead, a day for past weeks); ForexFactory for an hour and
never polled.
"""

import re
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta

from . import store
from .kvcache import cached
from .net import SourceError
from .sources import forexfactory as ff, fxstreet_calendar as fxs, tradingview_calendar as tv

FF_TTL = 3600  # ForexFactory rate-limits hard: never more than once an hour
FF_SLACK = 10  # minutes between an FF row and its TradingView twin
FXS_SLACK = 10  # minutes between an FXStreet row and its TradingView / ForexFactory twin
OFFICIAL_SLACK = 180  # minutes between an official row and the market row for the same release
FEEDS = ("tv", "ff", "fxs")  # feeds=all; feeds=1 (the legacy default, also GLOBAL without feeds=) = tv + ff
LEGACY_FEEDS = ("tv", "ff")
FEED_NAMES = {"tv": tv.SOURCE, "ff": ff.SOURCE, "fxs": fxs.SOURCE}
# Every country a feed covers (TradingView 27 + FXStreet's 22 others); WLD = world-wide rows (FF "All", OPEC…).
ALL_COUNTRIES = tv.COUNTRIES + tuple(c for c in fxs.COUNTRIES if c not in tv.COUNTRIES)
COUNTRY_NAMES = {
    "US": ("Estados Unidos", "United States"), "CA": ("Canadá", "Canada"), "MX": ("México", "Mexico"), "BR": ("Brasil", "Brazil"),
    "AR": ("Argentina", "Argentina"), "CL": ("Chile", "Chile"), "CO": ("Colômbia", "Colombia"),
    "EU": ("Zona do euro", "Euro Area"), "DE": ("Alemanha", "Germany"), "FR": ("França", "France"), "IT": ("Itália", "Italy"),
    "ES": ("Espanha", "Spain"), "NL": ("Países Baixos", "Netherlands"), "GB": ("Reino Unido", "United Kingdom"),
    "CH": ("Suíça", "Switzerland"), "SE": ("Suécia", "Sweden"), "NO": ("Noruega", "Norway"), "AT": ("Áustria", "Austria"),
    "BE": ("Bélgica", "Belgium"), "CZ": ("Tchéquia", "Czechia"), "DK": ("Dinamarca", "Denmark"), "FI": ("Finlândia", "Finland"),
    "GR": ("Grécia", "Greece"), "HU": ("Hungria", "Hungary"), "IE": ("Irlanda", "Ireland"), "IS": ("Islândia", "Iceland"),
    "PL": ("Polônia", "Poland"), "PT": ("Portugal", "Portugal"), "RO": ("Romênia", "Romania"), "RU": ("Rússia", "Russia"),
    "SK": ("Eslováquia", "Slovakia"), "TR": ("Turquia", "Türkiye"),
    "JP": ("Japão", "Japan"), "CN": ("China", "China"), "HK": ("Hong Kong", "Hong Kong"), "IN": ("Índia", "India"),
    "KR": ("Coreia do Sul", "South Korea"), "SG": ("Singapura", "Singapore"), "AU": ("Austrália", "Australia"),
    "NZ": ("Nova Zelândia", "New Zealand"), "ID": ("Indonésia", "Indonesia"), "TH": ("Tailândia", "Thailand"),
    "VN": ("Vietnã", "Vietnam"),
    "ZA": ("África do Sul", "South Africa"), "IL": ("Israel", "Israel"), "KW": ("Kuwait", "Kuwait"),
    "SA": ("Arábia Saudita", "Saudi Arabia"), "AE": ("Emirados Árabes Unidos", "United Arab Emirates"), "EG": ("Egito", "Egypt"),
    "WLD": ("Mundo (sem país)", "World (no country)"),
}
CURRENCY = {"US": "USD", "CA": "CAD", "MX": "MXN", "BR": "BRL", "AR": "ARS", "CL": "CLP", "CO": "COP", "GB": "GBP", "CH": "CHF",
            "SE": "SEK", "NO": "NOK", "CZ": "CZK", "DK": "DKK", "HU": "HUF", "IS": "ISK", "PL": "PLN", "RO": "RON", "RU": "RUB",
            "TR": "TRY", "JP": "JPY", "CN": "CNY", "HK": "HKD", "IN": "INR", "KR": "KRW", "SG": "SGD", "AU": "AUD", "NZ": "NZD",
            "ID": "IDR", "TH": "THB", "VN": "VND", "ZA": "ZAR", "IL": "ILS", "KW": "KWD", "SA": "SAR", "AE": "AED", "EG": "EGP",
            **{c: "EUR" for c in ("EU", "DE", "FR", "IT", "ES", "NL", "AT", "BE", "FI", "GR", "IE", "PT", "SK")}}
# Region tree (Browse): continent -> countries, in display order.
REGIONS = (
    ("AMER", ("Américas", "Americas"), ("US", "CA", "MX", "BR", "AR", "CL", "CO")),
    ("EUROPE", ("Europa", "Europe"), ("EU", "DE", "FR", "IT", "ES", "NL", "GB", "CH", "SE", "NO", "AT", "BE", "CZ", "DK", "FI",
                                      "GR", "HU", "IE", "IS", "PL", "PT", "RO", "RU", "SK", "TR")),
    ("APAC", ("Ásia-Pacífico", "Asia-Pacific"), ("JP", "CN", "HK", "IN", "KR", "SG", "AU", "NZ", "ID", "TH", "VN")),
    ("MEA", ("Oriente Médio e África", "Middle East & Africa"), ("ZA", "IL", "KW", "SA", "AE", "EG")),
)
# Country groups (members the feeds cover; the note says who is left out).
GROUP_SPECS = (
    ("G7", ("G7", "G7"), ("US", "JP", "DE", "GB", "FR", "IT", "CA"), "a UE participa sem ser membro / the EU takes part without being a member"),
    ("G20", ("G20", "G20"), ("AR", "AU", "BR", "CA", "CN", "FR", "DE", "IN", "ID", "IT", "JP", "KR", "MX", "RU", "SA", "ZA", "TR",
                            "GB", "US", "EU"), "a União Africana não tem calendário próprio / the African Union has no calendar of its own"),
    ("EU27", ("União Europeia", "European Union"), ("EU", "AT", "BE", "CZ", "DK", "FI", "FR", "DE", "GR", "HU", "IE", "IT", "NL",
                                                    "PL", "PT", "RO", "SK", "ES", "SE"),
     "só os membros que os feeds cobrem (sem BG, HR, CY, EE, LV, LT, LU, MT, SI) / only the members the feeds cover (no BG, HR, CY, EE, LV, LT, LU, MT, SI)"),
    ("EA", ("Zona do euro", "Euro Area"), ("EU", "AT", "BE", "FI", "FR", "DE", "GR", "IE", "IT", "NL", "PT", "SK", "ES"),
     "agregado (EU) + membros cobertos (sem BG, HR, CY, EE, LV, LT, LU, MT, SI) / aggregate (EU) + covered members (no BG, HR, CY, EE, LV, LT, LU, MT, SI)"),
    ("EM", ("Emergentes", "Emerging Markets"), ("BR", "MX", "CL", "CO", "AR", "CN", "IN", "ID", "KR", "TH", "VN", "ZA", "TR", "PL",
                                                 "HU", "CZ", "RO", "RU", "SA", "AE", "KW", "EG"),
     "lista própria do PersonalBB (inspirada no MSCI EM, mais AR, VN, RO e RU) / PersonalBB's own list (MSCI EM-like, plus AR, VN, RO and RU)"),
    ("BRICS", ("BRICS", "BRICS"), ("BR", "RU", "IN", "CN", "ZA", "EG", "AE", "ID"),
     "membros cobertos (sem Etiópia e Irã) / covered members (no Ethiopia, Iran)"),
)
# Country groups typed after CAL (EU = euro area and its large members; UK = GB). Single ISO-2 codes also work.
GROUPS = {"EU": ("EU", "DE", "FR", "IT", "ES", "NL"), "UK": ("GB",), "GLOBAL": ALL_COUNTRIES + ("WLD",),
          "WORLD": ALL_COUNTRIES + ("WLD",), **{rid: cs for rid, _, cs in REGIONS}, **{gid: cs for gid, _, cs, _ in GROUP_SPECS}}
FF_COUNTRIES = {"US", "EU", "DE", "FR", "IT", "ES", "GB", "JP", "CN", "AU", "CA", "NZ", "CH", "WLD"}

# CAL key -> title of the same release in TradingView / ForexFactory / FXStreet (case-insensitive, whole title).
OFFICIAL_MATCH = {
    "BR": {
        "IPCA": r"inflation rate mom|ipca inflation", "IPCA15": r"mid-month inflation rate mom( prel)?|ipca-15 inflation( \(mom\))?",
        "PIB": r"gdp growth rate qoq|gross domestic product \(qoq\)",
        "PNAD": r"unemployment rate", "PIM": r"industrial production mom|industrial output \(mom\)",
        "PMC": r"retail sales mom|retail sales \(mom\)", "PMS": r"services volume mom|services volume \(mom\)",
        "IPP": r"ppi mom", "COPOM": r"interest rate decision", "COPOM_ATA": r"copom (meeting )?minutes",
    },
    "US": {
        "PAYROLL": r"non ?farm payrolls|non-farm employment change", "CPI": r"inflation rate mom|cpi m/m|consumer price index \(mom\)",
        "GDP": r"gdp growth rate qoq( adv| 2nd est| 3rd est| final)?|(advance|prelim|final) gdp q/q|gross domestic product annualized",
        "PCE": r"core pce price index (mom|m/m)|core personal consumption expenditures - price index \(mom\)",
        "PPI": r"ppi (mom|m/m)|producer price index \(mom\)", "RETAIL": r"retail sales (mom|m/m)|retail sales \(mom\)",
        "IP": r"industrial production (mom|m/m)|industrial production \(mom\)", "JOLTS": r"jolts job openings",
        "ECI": r"employment cost index (qoq|q/q)|employment cost index( \(qoq\))?", "TRADE": r"balance of trade|trade balance|goods and services trade balance",
        "ADP": r"adp (non-farm )?employment change",
        "CLAIMS": r"initial jobless claims|unemployment claims", "HOUSING": r"housing starts",
        "UMICH": r"michigan consumer sentiment( prel| final| index)?|(prelim |revised )?uom consumer sentiment",
        "FOMC": r"(fed )?interest rate( decision)?|federal funds rate",
    },
}
# Unit of an official value -> how many units of one ("mil" = thousands), to convert K/M/B market values.
UNIT_BASE = {"mil": 1e3, "Δ mil": 1e3, "mil anualiz.": 1e3, "pedidos": 1.0}

_PHRASES = [(r"\bm/m\b", " mom "), (r"\by/y\b", " yoy "), (r"\bq/q\b", " qoq "), (r"non[- ]farm", " nonfarm "),
            (r"federal funds rate|main refinancing rate|official bank rate|(official )?cash rate|overnight rate|policy rate",
             " interest "), (r"\buom\b", " michigan "), (r"\b(\d+)-y\b", r" \1 year "), (r"\bwpi\b", " wholesale prices "),
            (r"crude oil inventories", " crude oil stocks "), (r"economy watchers sentiment|eco watchers survey current", " watchers "),
            (r"federal budget balance|monthly budget statement", " budget "), (r"m2 money (stock|supply)|money supply m2", " m2 "),
            (r"businessnz manufacturing index|business nz pmi", " nz manufacturing pmi "),
            # FXStreet spells indicators out ("Gross Domestic Product (QoQ)", "Consumer Price Index ex Food & Energy (MoM)")
            (r"harmoni[sz]ed index of consumer prices", " harmonised inflation "), (r"consumer price index", " inflation "),
            (r"producer price index", " producer "), (r"gross domestic product", " gdp "),
            (r"personal consumption expenditures?( -)?( price index)?", " pce "), (r"\bex food (&|and) energy\b", " core "),
            (r"purchasing managers'? index", " pmi "), (r"\bn\.s\.a\b\.?|\bs\.a\b\.?", " "),
            # PMI sponsors differ by feed (FXStreet "Jibun Bank Services PMI" = TradingView "S&P Global Services PMI")
            (r"\b(au )?jibun bank\b|\bs&p global\b|\bhcob\b|\bjudo bank\b|\brbc\b", " ")]
_SYN = {"cpi": "inflation", "payrolls": "employment", "jobless": "unemployment", "hicp": "inflation", "note": "bond",
        "ppi": "producer", "inventories": "stocks", "sentiment": "confidence", "gov": "governor", "speaks": "speech",
        "testifies": "speech", "remarks": "speech", "approvals": "permits", "expectation": "expectations"}
_STOP = {"of", "the", "and", "rate", "index", "s", "a", "sa", "nsa", "german", "french", "italian", "spanish", "us", "uk",
         "prel", "prelim", "final", "flash", "adv", "advance", "revised", "2nd", "3rd", "est", "change", "decision", "initial",
         "ecb", "fed", "boj", "boe", "rba", "boc", "snb", "rbnz", "pboc", "eia", "prices"}


# ------------------------------------------------------------------ regions

def countries_for(region: str, extra: str | None = None) -> tuple[str, ...]:
    """Country codes behind a region and an optional comma list (CAL GLOBAL, CAL EU, CAL JP,MX…)."""
    region = (region or "ALL").upper()
    base = {"ALL": ("BR", "US"), "BR": ("BR",), "US": ("US",)}.get(region)
    if base is None and region != "GLOBAL":
        raise ValueError(f"região desconhecida: {region} / unknown region: {region}")
    if not extra:
        return base or GROUPS["GLOBAL"]
    out: list[str] = []
    for c in (x.strip().upper() for x in extra.split(",") if x.strip()):
        group = GROUPS.get(c) or ((c,) if c in ALL_COUNTRIES or c == "WLD" else None)
        if not group:
            names = ", ".join([*sorted(k for k in GROUPS if k != "GLOBAL"), *ALL_COUNTRIES])
            raise ValueError(f"país não coberto: {c} (use {names}) / country not covered: {c} (use {names})")
        out += [g for g in group if g not in out]
    return tuple(out)


# ------------------------------------------------------------------ rows -> CAL events (pure)

def _blank(**kw) -> dict:
    return {"time_known": True, "series": None, "cmd": None, "url": None, "ref": None, "detail": None, "key": None,
            "prior": None, "actual": None, "consensus": None, "kind": "release", **kw}


def _tag(v: dict | None, source: str) -> dict | None:
    return {**v, "source": source} if v and v.get("value") is not None else None


def tv_events(rows: list[dict]) -> list[dict]:
    out = []
    for r in rows:
        detail = " · ".join(x for x in (r.get("agency"), r.get("indicator")) if x)
        out.append(_blank(id=r["id"], at=r["at"], date=r["date"], country=r["country"], title=[r["title"], r["title"]],
                          detail=detail or None, ref=r.get("period"), source=tv.SOURCE, importance=r["importance"],
                          url=r.get("url"), prior=_tag(r.get("previous"), tv.SOURCE), consensus=_tag(r.get("forecast"), tv.SOURCE),
                          actual=_tag(r.get("actual"), tv.SOURCE), currency=r.get("currency") or None,
                          category_src=f"TradingView:{r['category']}" if r.get("category") else None, ticker=r.get("ticker"),
                          unit=r.get("unit") or None, scale=r.get("scale") if r.get("scale") in tv.SCALES else None,
                          relevance_from=tv.SOURCE))
    return out


def ff_events(rows: list[dict]) -> list[dict]:
    out = []
    for r in rows:
        out.append(_blank(id=r["id"], at=r["at"], date=r["date"], time_known=r["at"] is not None, country=r["country"],
                          title=[r["title"], r["title"]], detail=f"ForexFactory · impacto {r['impact']}" if r.get("impact") else None,
                          source=ff.SOURCE, importance=r["importance"], kind="holiday" if r.get("holiday") else "release",
                          url=r.get("url"), prior=_tag(r.get("previous"), ff.SOURCE), consensus=_tag(r.get("forecast"), ff.SOURCE),
                          currency=r.get("currency") if r.get("currency") not in (None, "", "All") else None,
                          relevance_from=ff.SOURCE))
    return out


_CB_TITLE = re.compile(r"interest rate decision|rate decision|monetary policy|minutes|press conference|\bfomc\b|\bcopom\b|"
                       r"governor|speech|speaks|testifies|\b(fed|ecb|boj|boe|rba|rbnz|boc|snb|pboc|cbrt|nbp|rbi|bcb|banxico)\b", re.I)


def _kind_of_fxs(r: dict) -> str:
    if r.get("holiday"):
        return "holiday"
    if r.get("category") == "Interest Rates" or re.search(r"interest rate decision|rate decision", r["title"], re.I):
        return "decision"
    if re.search(r"\bminutes\b", r["title"], re.I):
        return "minutes"
    return "release"


def fxs_events(rows: list[dict]) -> list[dict]:
    """FXStreet rows -> CAL events (`revised`, `relevance`, `period_label`, `event_id` included)."""
    out = []
    for r in rows:
        ref = None
        if r.get("period_label") and r.get("period_date"):
            y = r["period_date"][:4]
            ref = r["period_label"] if r.get("period_type") in ("YEAR",) else (
                f"{r['period_label']}, {y}" if r.get("period_type") in ("DAY", "WEEK") else f"{r['period_label']} {y}")
        detail = " · ".join(x for x in (r.get("category"), "tentativo / tentative" if r.get("tentative") else None) if x)
        out.append(_blank(id=r["id"], at=r["at"], date=r["date"], time_known=r["at"] is not None, country=r["country"],
                          title=[r["title"], r["title"]], detail=detail or None, ref=ref, source=fxs.SOURCE,
                          importance=r["importance"], kind=_kind_of_fxs(r), url=r.get("url"),
                          prior=_tag(r.get("previous"), fxs.SOURCE), consensus=_tag(r.get("consensus"), fxs.SOURCE),
                          actual=_tag(r.get("actual"), fxs.SOURCE), revised=_tag(r.get("revised"), fxs.SOURCE),
                          fxs_consensus=_tag(r.get("consensus"), fxs.SOURCE), currency=r.get("currency"),
                          category_src=f"FXStreet:{r['category']}" if r.get("category") else None, event_id=r.get("event_id"),
                          unit=r.get("unit"), scale=r.get("scale"), period_label=r.get("period_label"),
                          preliminary=r.get("preliminary"), relevance=r.get("relevance"),
                          relevance_src="FXStreet volatility" if r.get("relevance") else None, tentative=r.get("tentative"),
                          speech=r.get("speech"), fxs_ratio_deviation=r.get("ratio_deviation")))
    return out


def tokens(title: str) -> set[str]:
    s = title.lower()
    for pat, rep in _PHRASES:
        s = re.sub(pat, rep, s)
    return {_SYN.get(w, w) for w in re.findall(r"[a-z0-9]+", s)} - _STOP


def similarity(a: str, b: str) -> float:
    x, y = tokens(a), tokens(b)
    return len(x & y) / len(x | y) if x and y else 0.0


def _minutes(a: str | None, b: str | None) -> float | None:
    if not a or not b:
        return None
    pa = datetime.fromisoformat(a.replace("Z", "+00:00"))
    pb = datetime.fromisoformat(b.replace("Z", "+00:00"))
    return abs((pa - pb).total_seconds()) / 60


def merge_ff(tv_ev: list[dict], ff_ev: list[dict]) -> list[dict]:
    """TradingView rows with ForexFactory cross-checks, then the FF rows that have no TradingView twin."""
    taken: set[str] = set()
    extra = []
    for f in ff_ev:
        cands = [t for t in tv_ev if t["id"] not in taken and t["country"] == f["country"]
                 and (m := _minutes(t["at"], f["at"])) is not None and m <= FF_SLACK]
        scored = sorted(((similarity(f["title"][1], t["title"][1]), t) for t in cands), key=lambda x: -x[0])
        best = scored[0] if scored else None
        if best and (best[0] >= 0.5 or (len(cands) == 1 and best[0] >= 0.25)):
            t = best[1]
            taken.add(t["id"])
            t["importance"] = max(t["importance"], f["importance"])
            t["source"] = f"{tv.SOURCE} + {ff.SOURCE}"
            if f.get("consensus"):
                t["xcheck"] = {**f["consensus"], "title": f["title"][1]}
                if not t.get("consensus"):
                    t["consensus"] = f["consensus"]
            continue
        extra.append(f)
    return tv_ev + extra


def rescale(v: dict | None, scale: str | None) -> dict | None:
    """A market value expressed in another K/M/B/T scale (FXStreet 7.525 M -> TradingView's scale); unchanged when
    either scale is missing or they already agree."""
    if not v or v.get("value") is None:
        return v
    have = v.get("scale")
    if not scale or not have or have == scale or have not in tv.SCALES or scale not in tv.SCALES:
        return dict(v)
    return {**v, "value": v["value"] * tv.SCALES[have] / tv.SCALES[scale], "scale": scale}


def _plain(v: dict | None) -> float | None:
    if not v or v.get("value") is None:
        return None
    return v["value"] * tv.SCALES.get(v.get("scale") or "", 1.0)


def _same_value(a: dict | None, b: dict | None) -> bool | None:
    x, y = _plain(a), _plain(b)
    if x is None or y is None:
        return None
    return abs(x - y) <= max(1e-9, 1e-6 * max(abs(x), abs(y)))


def _fxs_score(t: dict, f: dict) -> float:
    """Title similarity plus agreement of the figures both rows carry (TradingView's previous is FXStreet's revised
    once the release is out)."""
    if f.get("kind") == "holiday" and t.get("kind") == "holiday":
        return 1.0
    s = similarity(f["title"][1], t["title"][1])
    if s <= 0:
        return 0.0
    for mine, theirs in ((t.get("actual"), (f.get("actual"),)), (t.get("prior"), (f.get("prior"), f.get("revised"))),
                         (t.get("consensus"), (f.get("consensus"),))):
        checks = [x for x in (_same_value(mine, o) for o in theirs) if x is not None]
        if checks:
            s += 0.25 if any(checks) else -0.15
    return s


def merge_fxs(market: list[dict], fxs_ev: list[dict]) -> list[dict]:
    """Market rows (TradingView + ForexFactory) with their FXStreet twins folded in, then the FXStreet rows that have
    no twin. Pairs are assigned best score first (one twin each)."""
    by_country: dict[str, list[dict]] = {}
    for t in market:
        by_country.setdefault(t["country"], []).append(t)
    pairs = []
    for i, f in enumerate(fxs_ev):
        cands = []
        for t in by_country.get(f["country"], ()):
            if f.get("at") and t.get("at"):
                m = _minutes(t["at"], f["at"])
                if m is None or m > FXS_SLACK:
                    continue
            elif f.get("at") or t.get("at") or f["date"] != t["date"]:
                continue
            cands.append(t)
        for t in cands:
            s = _fxs_score(t, f)
            if s >= 0.5 or (len(cands) == 1 and s >= 0.25):
                pairs.append((s, i, t["id"], t))
    pairs.sort(key=lambda p: -p[0])
    used_f: set[int] = set()
    used_t: set[str] = set()
    for _, i, tid, t in pairs:
        if i in used_f or tid in used_t:
            continue
        used_f.add(i)
        used_t.add(tid)
        _fold_fxs(t, fxs_ev[i])
    return market + [f for i, f in enumerate(fxs_ev) if i not in used_f]


def _fold_fxs(t: dict, f: dict) -> None:
    sc = t.get("scale") or next((v.get("scale") for v in (t.get("actual"), t.get("prior"), t.get("consensus")) if v), None)
    # A currency the twin names ('$', 'BRL') also applies to FXStreet's unit-less figures of the same release.
    cur = next((v.get("unit") for v in (t.get("actual"), t.get("prior"), t.get("consensus")) if v and v.get("unit")), None)
    cur = cur if cur in _SYMBOLS or re.fullmatch(r"[A-Z]{3}", cur or "") else None

    def conv(v):
        out = rescale(v, sc) if sc else dict(v)
        if cur and out and not out.get("unit"):
            out["unit"] = cur
        return out
    t["source"] = f"{t['source']} + {fxs.SOURCE}"
    for k in ("event_id", "period_label", "preliminary", "tentative", "speech", "fxs_ratio_deviation"):
        if f.get(k) is not None and t.get(k) is None:
            t[k] = f[k]
    t["fxs_id"] = f["id"]
    if f.get("relevance"):
        t["relevance"], t["relevance_src"] = f["relevance"], f.get("relevance_src")
    if f.get("category_src"):
        t["category_src"] = f["category_src"]
    for k in ("currency", "unit"):
        if not t.get(k) and f.get(k):
            t[k] = f[k]
    if not t.get("ref") and f.get("ref"):
        t["ref"] = f["ref"]
    if f.get("fxs_consensus"):
        t["fxs_consensus"] = conv(f["fxs_consensus"])
    if f.get("revised"):
        t["revised"] = conv(f["revised"])
    if f.get("prior"):
        # FXStreet's previous is the prior as first reported (its revision comes apart); TradingView's previous is
        # already the revised figure after a release, and sometimes a stale one before it.
        if t.get("prior") and not _same_value(t["prior"], f["prior"]):
            t["xprior"] = t["prior"]
        t["prior"] = conv(f["prior"])
    for k in ("consensus", "prior", "actual"):
        if t.get(k) is None and f.get(k) is not None:
            t[k] = conv(f[k])
    if t.get("kind") == "release" and f.get("kind") in ("decision", "minutes"):
        t["kind"] = f["kind"]


def convert(v: dict | None, official_unit: str | None) -> dict | None:
    """A market value in the unit of the official row (K/M/B into thousands…); its own unit when they differ."""
    if not v or v.get("value") is None:
        return None
    unit, scale = v.get("unit"), v.get("scale")
    if official_unit:
        if official_unit.startswith("%") and unit == "%":
            return {**v, "unit": official_unit}
        if official_unit in UNIT_BASE and unit in (None, "") and (scale in tv.SCALES or scale is None):
            mult = tv.SCALES.get(scale, 1.0) if scale else 1.0
            return {**v, "value": v["value"] * mult / UNIT_BASE[official_unit], "unit": official_unit, "scale": None}
        if official_unit in ("índice",) and not unit and not scale:
            return {**v, "unit": official_unit}
    return dict(v)


def merge_official(official: list[dict], market: list[dict]) -> list[dict]:
    """Fold market rows into the official BR/US rows of the same release; returns the market rows left over."""
    used: set[str] = set()
    for e in official:
        pat = OFFICIAL_MATCH.get(e["country"], {}).get(e.get("key") or "")
        if not pat:
            continue
        rx = re.compile(rf"^(?:{pat})$", re.I)
        best = None
        for m in market:
            if m["id"] in used or m["country"] != e["country"] or not rx.match(m["title"][1]):
                continue
            gap = _minutes(e.get("at"), m.get("at"))
            if m["date"] != e["date"] and gap is None:
                continue
            if gap is not None and gap > OFFICIAL_SLACK:
                continue
            rank = (gap if gap is not None else 0.0, -m["importance"])
            if best is None or rank < best[0]:
                best = (rank, m)
        if not best:
            continue
        m = best[1]
        used.add(m["id"])
        unit = next((x.get("unit") for x in (e.get("actual"), e.get("prior"), e.get("consensus")) if x and x.get("unit")), None)
        filled = []
        for k in ("consensus", "prior", "actual"):
            if e.get(k) is None and m.get(k) is not None:
                e[k] = convert(m[k], unit)
                filled.append(k)
        if m.get("xcheck"):
            e["xcheck"] = convert(m["xcheck"], unit)
        if m.get("revised") and not e.get("revised"):
            e["revised"] = convert(m["revised"], unit)
            filled.append("revised")
        if m.get("fxs_consensus"):
            e["fxs_consensus"] = convert(m["fxs_consensus"], unit)
        # The row's source names every feed whose figures it now shows (FXStreet's consensus is the survey unless
        # Focus has one).
        used_src = [str(e[k].get("source") or "").split(" + ")[0] for k in filled if e.get(k)]
        if e.get("fxs_consensus") and (e.get("consensus") or {}).get("source") != "Focus":
            used_src.append(fxs.SOURCE)
        if filled and not any(used_src):
            used_src = [m["source"].split(" + ")[0]]
        used_src = [s for s in dict.fromkeys(used_src) if s and s not in e["source"].split(" + ")]
        if used_src:
            e["source"] = " + ".join([e["source"], *used_src])
        e.setdefault("market_url", m.get("url"))
        # The period the market row refers to (FRED rows have none of their own) and its display fields.
        if not e.get("ref") and m.get("ref"):
            e["ref"] = m["ref"]
        for k in ("period_label", "preliminary", "event_id", "fxs_id", "ticker", "currency", "category_src", "tentative",
                  "fxs_ratio_deviation"):
            if m.get(k) is not None and e.get(k) is None:
                e[k] = m[k]
        if m.get("relevance") and m.get("relevance_src"):
            e["relevance"], e["relevance_src"] = m["relevance"], m["relevance_src"]
        e["market_title"] = m["title"][1]
    return [m for m in market if m["id"] not in used]


# ------------------------------------------------------------------ loading (cached)

def _tv_ttl(mon: date, today: date) -> int:
    sun = mon + timedelta(days=6)
    if mon - timedelta(days=1) <= today <= sun + timedelta(days=1):
        return 20 * 60
    return 3 * 3600 if mon > today else 24 * 3600


def parse_feeds(raw, region: str = "ALL") -> tuple[str, ...]:
    """feeds= of /api/calendar -> feed ids. "" / 0 = none (GLOBAL: the legacy pair), 1 / true = TradingView +
    ForexFactory (legacy default), all / 2 = + FXStreet, or a comma list of tv, ff, fxs."""
    s = str(raw if raw is not None else "").strip().lower()
    if s in ("", "0", "false", "no"):
        return LEGACY_FEEDS if region == "GLOBAL" else ()
    if s in ("1", "true", "yes"):
        return LEGACY_FEEDS
    if s in ("all", "2"):
        return FEEDS
    out = []
    for x in (p.strip() for p in s.split(",") if p.strip()):
        if x not in FEEDS:
            raise ValueError(f"feed desconhecido: {x} (use tv, ff, fxs, all) / unknown feed: {x} (use tv, ff, fxs, all)")
        if x not in out:
            out.append(x)
    return tuple(out)


def _weekly(prefix: str, fetch, countries_key: str, start: date, end: date, today: date):
    """Week chunks of one feed through kvcache: (rows, status)."""
    store.db()

    def one(ch):
        mon, sun = ch
        try:
            return cached(f"cal:{prefix}:{mon}:{countries_key}", _tv_ttl(mon, today), lambda: fetch(mon, sun)), None
        except (SourceError, ValueError) as e:
            return None, str(e)

    with ThreadPoolExecutor(max_workers=3) as pool:
        got = list(pool.map(one, tv.weeks(start, end)))
    ok = [g for g, _ in got if g]
    rows: list[dict] = []
    for data, _, _ in ok:
        rows += data
    errs = sorted({e for _, e in got if e})
    return rows, {"ingested_at": min((g[1] for g in ok), default=None), "stale": any(g[2] for g in ok) or bool(errs),
                  "error": "; ".join(errs) or None}


def fxs_rows(countries, start: date, end: date, today: date | None = None) -> tuple[list[dict], dict]:
    """FXStreet rows (parsed, not yet CAL events) for the countries in [start, end], cached per week."""
    today = today or date.today()
    cs = tuple(sorted(c for c in countries if c in fxs.COUNTRIES))
    if not cs:
        return [], {"ingested_at": None, "stale": False, "error": None}
    every = set(cs) == set(fxs.COUNTRIES)
    rows, st = _weekly("fxs", lambda mon, sun: fxs.events(mon, sun, None if every else cs), "*" if every else ",".join(cs),
                       start, end, today)
    return [r for r in rows if start.isoformat() <= r["date"] <= end.isoformat() and r["country"] in cs], st


def load(countries: tuple[str, ...], start: date, end: date, today: date | None = None,
         feeds: tuple[str, ...] | None = None) -> tuple[list[dict], dict]:
    """(market events for the countries in [start, end], status per feed) — TradingView merged with ForexFactory, and
    with FXStreet when feeds includes "fxs" (feeds=None: the legacy TradingView + ForexFactory)."""
    today = today or date.today()
    feeds = LEGACY_FEEDS if feeds is None else feeds
    status: dict[str, dict] = {}
    tv_cs = tuple(sorted(c for c in countries if c in tv.COUNTRIES))
    rows: list[dict] = []
    if tv_cs and "tv" in feeds:
        rows, status[tv.SOURCE] = _weekly("tv", lambda mon, sun: tv.events(mon, sun, tv_cs), ",".join(tv_cs), start, end, today)
    tv_ev = tv_events([r for r in rows if start.isoformat() <= r["date"] <= end.isoformat()])
    ff_ev: list[dict] = []
    sunday = today - timedelta(days=(today.weekday() + 1) % 7)  # FF weeks run Sunday–Saturday
    if "ff" in feeds and FF_COUNTRIES & set(countries) and start <= sunday + timedelta(days=13) and end >= sunday:
        store.db()
        try:
            data, ing, stale = cached("cal:ff:thisweek", FF_TTL, lambda: ff.week("thisweek"))
            rows_ff = list(data)
            if end > sunday + timedelta(days=6):
                try:
                    nxt, _, _ = cached("cal:ff:nextweek", FF_TTL, lambda: ff.week("nextweek"))
                    rows_ff += nxt
                except SourceError:
                    pass
            ff_ev = ff_events([r for r in rows_ff if r["country"] in countries and start.isoformat() <= r["date"] <= end.isoformat()])
            status[ff.SOURCE] = {"ingested_at": ing, "stale": stale, "error": None}
        except (SourceError, ValueError) as e:
            status[ff.SOURCE] = {"ingested_at": None, "stale": True, "error": str(e)}
    market = merge_ff(tv_ev, ff_ev)
    if "fxs" in feeds and any(c in fxs.COUNTRIES for c in countries):
        frows, status[fxs.SOURCE] = fxs_rows(countries, start, end, today)
        market = merge_fxs(market, fxs_events(frows))
    return market, status


def enrich(official: list[dict], countries: tuple[str, ...], start: date, end: date, today: date | None = None,
           feeds: tuple[str, ...] | None = None) -> tuple[list[dict], dict]:
    """Official rows (filled in place where they lack values) plus the market rows that are not the same release."""
    market, status = load(countries, start, end, today, feeds)
    rest = merge_official(official, market)
    return official + rest, status


# ------------------------------------------------------------------ display fields (pure)

MONTHS = fxs.MONTHS
_MON = {m.lower(): i + 1 for i, m in enumerate(MONTHS)}
CATEGORY_NAMES = {
    "cb": ("Bancos centrais", "Central banks"), "auctions": ("Leilões de títulos públicos", "Government bond auctions"),
    "inflation": ("Inflação", "Inflation"), "labor": ("Mercado de trabalho", "Labor market"),
    "activity": ("Atividade econômica", "Economic activity"), "consumption": ("Consumo", "Consumption"),
    "housing": ("Imobiliário", "Housing"), "trade": ("Comércio exterior e fluxos", "Trade and capital flows"),
    "energy": ("Energia", "Energy"), "fiscal": ("Fiscal e política", "Fiscal and politics"),
    "money": ("Moeda e crédito", "Money and credit"), "holiday": ("Feriados", "Holidays"), "other": ("Outros", "Other"),
}
_TV_CAT = {"bsnss": "activity", "gdp": "activity", "prce": "inflation", "enrg": "energy", "hse": "housing", "bnd": "auctions",
           "trd": "trade", "lbr": "labor", "cnsm": "consumption", "mny": "money", "gov": "fiscal"}
_FXS_CAT = {"Central Banks": "cb", "Interest Rates": "cb", "Capital Flows": "trade", "Economic Activity": "activity",
            "Energy": "energy", "Holidays": "holiday", "Bond Auctions": "auctions", "Housing Market": "housing",
            "Inflation": "inflation", "Consumption": "consumption", "Labor Market": "labor", "Politics": "fiscal"}
_KEY_CAT = {**{k: "inflation" for k in ("IPCA", "IPCA15", "INPC", "IPP", "CPI", "PPI", "PCE")},
            **{k: "activity" for k in ("PIB", "GDP", "PIM", "IP", "PMS")},
            **{k: "consumption" for k in ("PMC", "RETAIL", "UMICH")},
            **{k: "labor" for k in ("PNAD", "PAYROLL", "JOLTS", "ECI", "ADP", "CLAIMS")},
            "TRADE": "trade", "HOUSING": "housing", "COPOM": "cb", "COPOM_ATA": "cb", "FOMC": "cb", "FOCUS": "other"}
SURVEY_SOURCES = ("Focus median", "FXStreet consensus", "TradingView forecast", "ForexFactory")
_SYMBOLS = {"$", "€", "£", "¥", "₹", "R$", "₩", "₺", "C$", "A$", "NZ$", "HK$", "S$", "CHF"}


def stage_suffix(title: str | None, quarterly: bool = False, preliminary: bool | None = None) -> str | None:
    """Release stage from the title (or FXStreet's preliminary flag): P(relim/flash), F(inal), A(dvance), S(econd),
    T(hird estimate). Advance on a monthly series is a preliminary (P)."""
    t = (title or "").lower()
    if re.search(r"\b(2nd|second) est", t):
        return "S"
    if re.search(r"\b(3rd|third) est", t):
        return "T"
    if re.search(r"\b(adv|advance)\b", t):
        return "A" if quarterly else "P"
    if re.search(r"\b(prel|prelim|preliminary|flash)\b", t):
        return "P"
    if re.search(r"\bfinal\b", t):
        return "F"
    return "P" if preliminary else None


def ref_label(ref: str | None) -> tuple[str | None, bool]:
    """('Nov 2026' | 'Nov. 2026' | '10/2026' | 'Q3 2026' | '3T2026' | '4 Dec 2026' | 'w/o Nov. 30, 2026' | '2026' | 'H1 2026')
    -> ('Nov' | 'Oct' | 'Q3' | 'Dec 4' | 'Nov 30' | '2026' | 'H1', quarterly?). (None, False) when it cannot be read."""
    s = str(ref or "").strip()
    if not s:
        return None, False
    s2 = re.sub(r"^w/o\s+", "", s, flags=re.I).replace(".", "").strip()
    m = re.fullmatch(r"(?:Q([1-4])\s*(\d{4})|([1-4])T(\d{4})|([1-4])Q\s*(\d{4}))", s2, re.I)
    if m:
        return f"Q{m.group(1) or m.group(3) or m.group(5)}", True
    m = re.fullmatch(r"H([12])\s*(\d{4})", s2, re.I)
    if m:
        return f"H{m.group(1)}", False
    m = re.fullmatch(r"(\d{1,2})/(\d{4})", s2)
    if m and 1 <= int(m.group(1)) <= 12:
        return MONTHS[int(m.group(1)) - 1], False
    m = re.fullmatch(r"([A-Za-z]{3,9})\s+(\d{4})", s2)
    if m and m.group(1).lower()[:3] in _MON:
        return MONTHS[_MON[m.group(1).lower()[:3]] - 1], False
    m = re.fullmatch(r"(\d{1,2})\s+([A-Za-z]{3,9})\s+(\d{4})", s2)
    if m and m.group(2).lower()[:3] in _MON:
        return f"{MONTHS[_MON[m.group(2).lower()[:3]] - 1]} {int(m.group(1))}", False
    m = re.fullmatch(r"([A-Za-z]{3,9})\s+(\d{1,2}),?\s+(\d{4})", s2)
    if m and m.group(1).lower()[:3] in _MON:
        return f"{MONTHS[_MON[m.group(1).lower()[:3]] - 1]} {int(m.group(2))}", False
    m = re.fullmatch(r"(\d{4})", s2)
    if m:
        return m.group(1), False
    return None, False


def period_label(e: dict) -> str | None:
    """'Apr', 'Apr F', 'Apr P', 'Q1 A', 'Dec 4' (weekly/daily) — the reference period as the calendar shows it."""
    base, quarterly = e.get("period_label"), False
    if base:
        quarterly = base.startswith("Q")
        base = base.split(" ")[0] if re.fullmatch(r"(Q[1-4]|H[12]|[A-Z][a-z]{2}) [PFAST]", base) else base
    else:
        base, quarterly = ref_label(e.get("ref"))
    if not base and e.get("kind") in ("decision", "minutes") and e.get("date"):
        d = date.fromisoformat(e["date"])
        return f"{MONTHS[d.month - 1]} {d.day}"
    if not base:
        return None
    title = e.get("market_title") or (e["title"][1] if isinstance(e.get("title"), (list, tuple)) else e.get("title"))
    suf = stage_suffix(title, quarterly, e.get("preliminary"))
    return f"{base} {suf}" if suf else base


def category_of(e: dict) -> str:
    if e.get("country") in ("BR", "US") and e.get("key") in _KEY_CAT and not str(e.get("id", "")).startswith(("tv:", "ff:", "fxs:")):
        return _KEY_CAT[e["key"]]
    if e.get("kind") == "holiday":
        return "holiday"
    if e.get("kind") in ("decision", "minutes"):
        return "cb"
    src = e.get("category_src") or ""
    feed, _, raw = src.partition(":")
    cat = (_FXS_CAT.get(raw) if feed == "FXStreet" else _TV_CAT.get(raw) if feed == "TradingView" else None)
    title = e["title"][1] if isinstance(e.get("title"), (list, tuple)) else str(e.get("title") or "")
    if cat in (None, "money", "activity", "other") and _CB_TITLE.search(title):
        return "cb"
    if cat:
        return cat
    if re.search(r"\bauction\b", title, re.I):
        return "auctions"
    if re.search(r"\b(cpi|ppi|inflation|hicp|price index)\b", title, re.I):
        return "inflation"
    if re.search(r"\b(employment|unemployment|payrolls|jobless|claims|jobs|earnings)\b", title, re.I):
        return "labor"
    if re.search(r"\b(gdp|pmi|production|output|orders)\b", title, re.I):
        return "activity"
    if re.search(r"\b(trade|current account|exports|imports)\b", title, re.I):
        return "trade"
    return "other"


def _decimals(v: float) -> int:
    r = repr(round(float(v), 6))
    if "e" in r or "." not in r:
        return 0
    return len(r.split(".")[1].rstrip("0"))


def value_text(v: dict | None, digits: int) -> str | None:
    """Display text in the calendar's own style: '-$137.0b', '-7874m', '0.3%', '195k', '¥2.1t', '12.6b BRL'."""
    if not v or v.get("value") is None:
        return None
    x = float(v["value"])
    unit = (v.get("unit") or "").strip()
    scale = (v.get("scale") or "").lower()
    if unit in ("mil", "Δ mil", "mil anualiz."):
        unit, scale = "", "k"
    elif unit == "pedidos":
        x, unit, scale, digits = x / 1000, "", "k", 0
    # The row's decimals align the columns, but a figure never shows more precision than it has ('8.6b', not '8.600b'
    # next to '9.32b'); one decimal stays when the row uses decimals ('55.0', '-$137.0b').
    digits = min(digits, max(_decimals(x), 1 if digits else 0))
    num =f"{abs(x):,.{digits}f}".replace(",", "") if abs(x) < 1e15 else f"{abs(x):.3g}"
    sign = "-" if x < 0 and float(num or 0) != 0 else ""
    if unit.startswith("%"):
        return f"{sign}{num}%"
    if unit in _SYMBOLS:
        return f"{sign}{unit}{num}{scale}"
    if re.fullmatch(r"[A-Z]{3}", unit):
        return f"{sign}{num}{scale} {unit}"
    return f"{sign}{num}{scale}" + (f" {unit}" if unit else "")


def _survey(e: dict) -> dict | None:
    cands = []
    c = e.get("consensus")
    if c and c.get("value") is not None:
        cands.append((str(c.get("source") or ""), c))
    if e.get("fxs_consensus"):
        cands.append((fxs.SOURCE, e["fxs_consensus"]))
    x = e.get("xcheck")
    if x and x.get("value") is not None:
        cands.append((ff.SOURCE, x))
    label = {"Focus": "Focus median", fxs.SOURCE: "FXStreet consensus", tv.SOURCE: "TradingView forecast", ff.SOURCE: "ForexFactory"}
    best = None
    for src, v in cands:
        name = label.get(src.split(" + ")[0])
        if not name:
            continue
        rank = SURVEY_SOURCES.index(name)
        if best is None or rank < best[0]:
            best = (rank, {k: v.get(k) for k in ("value", "unit", "scale")} | {"source": name})
    return best[1] if best else None


def event_key(e: dict) -> str:
    """Key for /api/calendar/event: the FXStreet indicator when known, else the SURP indicator id."""
    if e.get("event_id"):
        return f"fxs:{e['event_id']}"
    if e.get("key"):
        return f"{e['country']}:{e['key']}"
    title = e["title"][1] if isinstance(e.get("title"), (list, tuple)) else str(e.get("title") or "")
    from .surprise import slug  # lazy: surprise imports econcal, which imports this module
    return f"{e['country']}:tv:{slug(title)}"


def decorate(events: list[dict]) -> list[dict]:
    """Adds the display fields of every row in place (see the module docstring); internal fields are dropped."""
    for e in events:
        e["period_label"] = period_label(e)
        if not e.get("relevance"):
            imp = int(e.get("importance") or 1)
            e["relevance"] = max(1, min(4, imp + 1))
            src = e.get("relevance_from") or (str(e.get("source") or "").split(" + ")[0])
            e["relevance_src"] = (f"{src} importance (1–3) + 1" if src in (tv.SOURCE, ff.SOURCE, fxs.SOURCE)
                                  else "PersonalBB release table (importance 1–3) + 1")
        e["category"] = category_of(e)
        e["currency"] = e.get("currency") or CURRENCY.get(e.get("country") or "")
        e["survey"] = _survey(e)
        e.setdefault("revised", None)
        vals = [v for v in (e.get("actual"), e.get("survey"), e.get("prior"), e.get("revised"), e.get("consensus")) if v and v.get("value") is not None]
        market = [v for v in vals if v.get("source") in (tv.SOURCE, ff.SOURCE, fxs.SOURCE) or v.get("scale")]
        digits = min(3, max((_decimals(v["value"]) for v in (market or vals)), default=0))
        if not market:
            digits = min(digits, 2)
        if vals and not any(v.get("scale") or v.get("unit") in UNIT_BASE for v in vals) and all(abs(v["value"]) < 1000 for v in vals):
            digits = max(digits, 1)  # an index or a rate reads 55.0 / 4.0%, as the sources print it
        e["digits"] = digits
        if not e.get("unit"):
            e["unit"] = next((v.get("unit") for v in vals if v.get("unit")), None)
        if not e.get("scale"):
            e["scale"] = next((v.get("scale") for v in vals if v.get("scale")), None)
        for k in ("actual", "consensus", "prior", "revised", "survey", "xcheck", "xprior"):
            v = e.get(k)
            if v and v.get("value") is not None:
                v["text"] = value_text(v, digits)
        e["event_key"] = event_key(e)
        for k in ("relevance_from", "fxs_consensus"):
            e.pop(k, None)
    return events
