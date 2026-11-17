"""CENB: central bank resource hub — Copom (BCB) and FOMC (Federal Reserve).

Copom: the meeting calendar (yearly Comunicado, shared with CAL's cache), decision statements and minutes
(bcb.gov.br site JSON APIs: comunicados / atas and their _detalhes), with the text of either readable inside
the panel and the minutes PDF link. Upcoming meetings are numbered on from the last statement; the minutes
are due the Tuesday after the decision (08:00, per the calendar Comunicado). FOMC: the federalreserve.gov
calendar page parsed per meeting for the statement (HTML/PDF), implementation note, press conference,
projection materials (SEP) and minutes (HTML/PDF, release date); minutes of upcoming meetings are due
three weeks after the decision (Fed practice, shown as an estimate). Policy rates: Selic (SGS 432) and the
fed funds target range (FRED DFEDTARL/DFEDTARU, needs the key). Plus fixed links to each bank's pages.
"""

import html
import re
import urllib.parse
from datetime import date, timedelta

from . import config, econcal, focus, store
from .kvcache import cached
from .net import SourceError, get_bytes, get_json, now_iso
from .sources import bcb, bcb_site, fed, fred

TTL = 6 * 3600
DOC_TTL = 30 * 86400
FED_BASE = "https://www.federalreserve.gov"
BCB_API = "https://www.bcb.gov.br/api/servico/sitebcb/copom"
COPOM_LINKS = [
    ("Copom — página do BCB", "Copom — BCB page", bcb_site.URL),
    ("Histórico das taxas de juros (Selic)", "Policy rate history (Selic)", "https://www.bcb.gov.br/controleinflacao/historicotaxasjuros"),
    ("Relatório Focus", "Focus survey", "https://www.bcb.gov.br/publicacoes/focus"),
]
FED_LINKS = [
    ("Calendário e documentos do FOMC", "FOMC calendar and documents", fed.URL),
    ("FOMC — página", "FOMC — page", f"{FED_BASE}/monetarypolicy/fomc.htm"),
    ("Implementação da política (faixa-alvo)", "Policy implementation (target range)", f"{FED_BASE}/monetarypolicy/openmarket.htm"),
    ("Livro Bege", "Beige Book", f"{FED_BASE}/monetarypolicy/beige-book-default.htm"),
    ("Relatório de Política Monetária", "Monetary Policy Report", f"{FED_BASE}/monetarypolicy/publications/mpr_default.htm"),
    ("H.15 — taxas de juros selecionadas", "H.15 — selected interest rates", f"{FED_BASE}/releases/h15/"),
]
_EN_MONTHS = {m: i + 1 for i, m in enumerate(("january", "february", "march", "april", "may", "june", "july", "august",
                                              "september", "october", "november", "december"))}
# href pattern → link kind on the FOMC calendar page
_FED_LINKS = [
    (re.compile(r"monetary\d{8}a\.htm$"), "statement"),
    (re.compile(r"monetary\d{8}a1\.pdf$"), "statement_pdf"),
    (re.compile(r"monetary\d{8}a1\.htm$"), "implementation"),
    (re.compile(r"fomcpres+conf\d{8}\.htm$"), "press"),
    (re.compile(r"fomcprojtabl\d{8}\.htm$"), "projections"),
    (re.compile(r"fomcminutes\d{8}\.htm$"), "minutes"),
    (re.compile(r"fomcminutes\d{8}\.pdf$"), "minutes_pdf"),
]


# ------------------------------------------------------------------ parsing (pure)

def parse_fomc(page: str) -> list[dict]:
    """Scheduled meetings on the FOMC calendar page with their document links, oldest first."""
    heads = [(m.start(), int(m.group(1))) for m in re.finditer(r"(\d{4}) FOMC Meetings", page)]
    out = []
    for i, (pos, year) in enumerate(heads):
        seg = page[pos: heads[i + 1][0] if i + 1 < len(heads) else len(page)]
        starts = [m.start() for m in re.finditer(r"fomc-meeting__month", seg)]
        for j, s in enumerate(starts):
            block = seg[s: starts[j + 1] if j + 1 < len(starts) else len(seg)]
            mm = re.search(r"fomc-meeting__month[^>]*>\s*<strong>([^<]+)</strong>", block)
            dd = re.search(r"fomc-meeting__date[^>]*>([^<]+)<", block)
            m = re.match(r"\s*(\d{1,2})\s*-\s*(\d{1,2})(\*?)", dd.group(1)) if dd else None
            if not mm or not m:
                continue  # unscheduled meetings / notation votes
            names = [fed.MONTHS.get(x.strip()[:3].lower()) for x in mm.group(1).split("/")]
            if not names[0]:
                continue
            d1, d2 = int(m.group(1)), int(m.group(2))
            m2 = names[-1] if names[-1] and d2 < d1 else names[0]
            row = {"start": date(year, names[0], d1).isoformat(), "end": date(year, m2, d2).isoformat(), "sep": m.group(3) == "*"}
            for href in re.findall(r'<a href="([^"]+)"', block):
                for pat, kind in _FED_LINKS:
                    if pat.search(href) and kind not in row:
                        row[kind] = urllib.parse.urljoin(FED_BASE, href)
            rel = re.search(r"Released ([A-Za-z]+) (\d{1,2}), (\d{4})", block)
            if rel and rel.group(1).lower() in _EN_MONTHS:
                row["minutes_released"] = date(int(rel.group(3)), _EN_MONTHS[rel.group(1).lower()], int(rel.group(2))).isoformat()
            out.append(row)
    return sorted(out, key=lambda r: r["end"])


def text_blocks(fragment: str) -> list[dict]:
    """BCB statement/minutes HTML → [{"text", "h"}] paragraphs (headings flagged); no markup survives."""
    s = re.sub(r"<(sup|script|style)[^>]*>.*?</\1>", "", fragment or "", flags=re.S | re.I)
    s = re.sub(r"<h\d[^>]*>", "\n\x00", s, flags=re.I)
    s = re.sub(r"</h\d>|<br\s*/?>|</p>|</li>|</div>|</tr>", "\n", s, flags=re.I)
    s = html.unescape(re.sub(r"<[^>]+>", " ", s)).replace("​", "")
    out = []
    for line in s.split("\n"):
        h = line.startswith("\x00")
        t = re.sub(r"\s+([.,;:])", r"\1", re.sub(r"\s+", " ", line.replace("\x00", ""))).strip()
        if t:
            out.append({"text": t, "h": h})
    return out


def copom_upcoming(calendars: list[dict], statements: list[dict], focus_meetings: list[dict], today: date) -> list[dict]:
    """Ordinary meetings with decision today or later: number, dates, minutes due date, Focus median."""
    last = max(statements, key=lambda s: s["date"]) if statements else None
    fmed = {m["meeting"]: m for m in focus_meetings}
    rows = []
    for cal in calendars:
        for i, (d1, d2) in enumerate(cal["meetings"], start=1):
            rows.append({"key": f"R{i}/{cal['year']}", "start": d1, "decision": d2})
    rows.sort(key=lambda r: r["decision"])
    later = [r for r in rows if last and r["decision"] > last["date"]]
    out = []
    for r in rows:
        if r["decision"] < today.isoformat():
            continue
        n = int(last["meeting"]) + later.index(r) + 1 if last and r in later else None
        f = fmed.get(r["key"])
        out.append({**r, "meeting": n, "decision_at": "18:30 BRT",
                    "minutes_due": econcal.next_tuesday(date.fromisoformat(r["decision"])).isoformat(),
                    "focus": f["median"] if f else None})
    return out


def copom_recent(statements: list[dict], minutes: list[dict]) -> list[dict]:
    """Decisions newest first with the Selic, change vs the previous statement and the minutes date."""
    st = sorted(statements, key=lambda s: s["date"])
    mins = {int(m["meeting"]): m for m in minutes if m.get("meeting") is not None}
    out = []
    for i, s in enumerate(st):
        prev = st[i - 1]["selic"] if i else None
        n = int(s["meeting"]) if s.get("meeting") is not None else None
        m = mins.get(n) if n is not None else None
        out.append({"meeting": n, "date": s["date"], "title": s["title"], "selic": s["selic"],
                    "chg_bp": round((s["selic"] - prev) * 100) if s["selic"] is not None and prev is not None else None,
                    "minutes_published": m and m.get("published"), "has_minutes": m is not None})
    return out[::-1]


# ------------------------------------------------------------------ loading

def _minutes(n: int = 12) -> list[dict]:
    rows = get_json(f"{BCB_API}/atas?quantidade={n}", bcb_site.SOURCE, timeout=60).get("conteudo") or []
    return [{"meeting": r.get("nroReuniao"), "date": (r.get("dataReferencia") or "")[:10],
             "published": (r.get("dataPublicacao") or "")[:10] or None, "title": bcb_site.plain(r.get("titulo") or "")} for r in rows]


def _fomc() -> list[dict]:
    return parse_fomc(get_bytes(fed.URL, fed.SOURCE).decode("utf-8", "replace"))


def _last(obs: list[dict]) -> dict | None:
    pts = [o for o in obs if o.get("value") is not None and o["date"] <= date.today().isoformat()]
    return pts[-1] if pts else None


def copom(today: date, errors: dict) -> dict:
    def take(name, fn):
        try:
            data, ing, stale = fn()
            return data, ing, stale
        except (SourceError, LookupError, ValueError, KeyError) as e:
            errors[name] = str(e)
            return [], None, True

    cals, _, _ = take("Calendário do Copom", lambda: cached("cal:copom", econcal.WEEK, econcal._copom_calendars))
    sts, ing, stale = take("Comunicados do Copom", lambda: cached("cal:copom-st", TTL, lambda: bcb_site.statements(12)))
    mins, _, _ = take("Atas do Copom", lambda: cached("cenb:copom-atas", TTL, _minutes))
    try:
        fm = focus.h_copom({}).get("meetings") or []
    except (SourceError, LookupError, ValueError):
        fm = []
    selic = None
    try:
        store.db()
        selic = _last(bcb.series("432", 1)["obs"])
    except SourceError as e:
        errors["Selic"] = str(e)
    return {"upcoming": copom_upcoming(cals, sts, fm, today), "recent": copom_recent(sts, mins)[:10], "selic": selic,
            "links": [{"pt": pt, "en": en, "url": u} for pt, en, u in COPOM_LINKS], "source": bcb_site.SOURCE,
            "ingested_at": ing, "stale": stale}


def fomc(today: date, errors: dict) -> dict:
    try:
        rows, ing, stale = cached("cenb:fomc", 12 * 3600, _fomc)
    except SourceError as e:
        errors["FOMC"] = str(e)
        rows, ing, stale = [], None, True
    upcoming = [{**r, "minutes_due": (date.fromisoformat(r["end"]) + timedelta(days=21)).isoformat()}
                for r in rows if r["end"] >= today.isoformat()]
    recent = [r for r in rows if r["end"] < today.isoformat()][::-1][:10]
    target = None
    if config.FRED_API_KEY:
        try:
            store.db()
            hi, lo = _last(fred.series("DFEDTARU", 1)["obs"]), _last(fred.series("DFEDTARL", 1)["obs"])
            target = {"lo": lo["value"], "hi": hi["value"], "date": hi["date"]} if hi and lo else None
        except SourceError as e:
            errors["FRED"] = str(e)
    return {"upcoming": upcoming[:8], "recent": recent, "target": target, "source": fed.SOURCE, "url": fed.URL,
            "links": [{"pt": pt, "en": en, "url": u} for pt, en, u in FED_LINKS], "ingested_at": ing, "stale": stale}


def h_cenb(q):
    today = date.today()
    errors: dict[str, str] = {}
    return {"copom": copom(today, errors), "fomc": fomc(today, errors), "errors": errors, "today": today.isoformat(),
            "fetched_at": now_iso()}


def h_copom_doc(q, kind, n):
    """Text of one Copom statement (comunicado) or minutes (ata), plus the minutes PDF link."""
    path = {"comunicado": "comunicados_detalhes", "ata": "atas_detalhes"}[kind]

    def fetch():
        rows = get_json(f"{BCB_API}/{path}?nro_reuniao={int(n)}", bcb_site.SOURCE, timeout=60).get("conteudo") or []
        if not rows:
            raise LookupError(f"Copom: {kind} da reunião {n} não encontrado / Copom: {kind} of meeting {n} not found")
        r = rows[0]
        body = r.get("textoComunicado") if kind == "comunicado" else r.get("textoAta")
        return {"kind": kind, "meeting": int(n), "date": (r.get("dataReferencia") or "")[:10],
                "published": (r.get("dataPublicacao") or "")[:10] or None, "title": bcb_site.plain(r.get("titulo") or ""),
                "pdf": r.get("urlPdfAta"), "blocks": text_blocks(body or "")}

    data, ing, stale = cached(f"cenb:copom:{kind}:{int(n)}", DOC_TTL, fetch)
    return {**data, "source": bcb_site.SOURCE, "url": bcb_site.URL, "ingested_at": ing, "stale": stale}


ROUTES_GET = [
    (r"^/api/cenb$", h_cenb),
    (r"^/api/cenb/copom/(comunicado|ata)/(\d{1,4})$", h_copom_doc),
]
