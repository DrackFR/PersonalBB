"""Grid files behind FLSW and UOUT: plant availability and subsystem interchange (ONS), US balancing authorities
(EIA-930). Keyless; formats checked on the live files on 2026-12-12.

  ONS disponibilidade_usina_ho  one CSV per month (~8 MB), hourly operational availability (val_dispoperacional, MW) and
                                installed capacity of every plant ONS dispatches.
  ONS intercambio_nacional_ho   one CSV per year, hourly MW between subsystems (positive = origin → destination).
  EIA-930 BALANCE six months    one CSV per half year (~45 MB): hourly demand, net generation and total interchange
                                (positive = net export) of every US balancing authority.

Fixtures mode reads nothing and returns a small deterministic set."""

import csv
import io
import random
from datetime import date, timedelta

from .. import config
from ..kvcache import cached
from ..net import SourceError, cached_file, now_iso

ONS = "ONS"
EIA = "EIA"
BASE = "https://ons-aws-prod-opendata.s3.amazonaws.com/dataset/"
AVAIL_URL = BASE + "disponibilidade_usina_ho/DISPONIBILIDADE_USINA_{y}_{m:02d}.csv"
AVAIL_PAGE = "https://dados.ons.org.br/dataset/disponibilidade_usina"
FLOW_URL = BASE + "intercambio_nacional_ho/INTERCAMBIO_NACIONAL_{y}.csv"
FLOW_PAGE = "https://dados.ons.org.br/dataset/intercambio-nacional"
EIA930_URL = "https://www.eia.gov/electricity/gridmonitor/sixMonthFiles/EIA930_BALANCE_{y}_{half}.csv"
EIA930_PAGE = "https://www.eia.gov/electricity/gridmonitor/"
TTL = 6 * 3600
MIN_HOURS = 20
US_DAYS = 90

# The balancing authorities that are whole market areas (names for the screen); others keep their code.
BA_NAMES = {"CISO": "California ISO", "ERCO": "ERCOT", "ISNE": "ISO New England", "MISO": "MISO", "NYIS": "New York ISO",
            "PJM": "PJM", "SWPP": "SPP", "BPAT": "Bonneville", "SOCO": "Southern Co.", "TVA": "Tennessee Valley", "FPL": "Florida P&L",
            "DUK": "Duke Carolinas", "PACE": "PacifiCorp East", "PACW": "PacifiCorp West", "AZPS": "Arizona Public Service",
            "SRP": "Salt River", "LDWP": "Los Angeles DWP", "PSCO": "PS Colorado", "NEVP": "Nevada Power"}
US_TOTALS = "US48"


def fixture_mode() -> bool:
    return config.MODE == "fixtures"


def _num(s) -> float | None:
    s = str(s or "").strip().replace(",", "")
    if not s:
        return None
    try:
        v = float(s)
    except ValueError:
        return None
    return v if v == v and abs(v) != float("inf") else None


def parse_availability(data: bytes) -> dict:
    """{date, plants: [{plant, state, sub, type, fuel, installed, available, unavailable}], days: [[day, installed GW,
    available GW]]}. The plant figures are the mean of the last day that has at least MIN_HOURS hours."""
    reader = csv.DictReader(io.StringIO(data.decode("utf-8-sig", "replace")), delimiter=";")
    need = {"nom_usina", "din_instante", "val_potenciainstalada", "val_dispoperacional"}
    if not reader.fieldnames or not need <= set(reader.fieldnames):
        raise SourceError(ONS, "formato de disponibilidade mudou / availability format changed")
    acc: dict = {}  # day -> plant key -> [hours, installed sum, available sum, meta]
    for r in reader:
        inst, avail = _num(r.get("val_potenciainstalada")), _num(r.get("val_dispoperacional"))
        day = (r.get("din_instante") or "")[:10]
        if inst is None or avail is None or len(day) != 10:
            continue
        key = (r.get("id_ons") or r.get("nom_usina"), r.get("id_subsistema"))
        row = acc.setdefault(day, {}).get(key)
        if row is None:
            row = acc[day][key] = [0, 0.0, 0.0, {"plant": r.get("nom_usina"), "state": r.get("id_estado"), "sub": r.get("id_subsistema"),
                                                 "type": r.get("id_tipousina"), "fuel": r.get("nom_tipocombustivel")}]
        row[0] += 1
        row[1] += inst
        row[2] += avail
    days, last = [], None
    for day in sorted(acc):
        plants = acc[day]
        if max(p[0] for p in plants.values()) < MIN_HOURS:
            continue
        installed = sum(p[1] / p[0] for p in plants.values())
        available = sum(p[2] / p[0] for p in plants.values())
        days.append([day, round(installed / 1000, 2), round(available / 1000, 2)])
        last = day
    if last is None:
        raise SourceError(ONS, "nenhum dia completo de disponibilidade / no complete day of availability")
    rows = []
    for hours, inst, avail, meta in acc[last].values():
        i, a = inst / hours, avail / hours
        rows.append({**meta, "installed": round(i, 1), "available": round(a, 1), "unavailable": round(max(0.0, i - a), 1)})
    return {"date": last, "plants": sorted(rows, key=lambda x: -x["unavailable"]), "days": days}


def availability(today: date | None = None) -> tuple[dict, str | None, bool]:
    today = today or date.today()
    if fixture_mode():
        rows = [{"plant": p, "state": s, "sub": sub, "type": t, "fuel": f, "installed": i, "available": a, "unavailable": i - a}
                for p, s, sub, t, f, i, a in (("Angra 2", "RJ", "SE", "UTN", "Nuclear", 1350.0, 0.0),
                                              ("Tucuruí", "PA", "N", "UHE", "Hidráulica", 8535.0, 7900.0),
                                              ("Termorio", "RJ", "SE", "UTE", "Gás Natural", 1058.0, 700.0))]
        rows.sort(key=lambda x: -x["unavailable"])
        day = (today - timedelta(days=1)).isoformat()
        return {"date": day, "plants": rows, "days": [[(today - timedelta(days=n)).isoformat(), 10.9, 8.6] for n in range(20, 0, -1)]}, now_iso(), False

    def fetch():
        first = today.replace(day=1)
        months = [first, (first - timedelta(days=1)).replace(day=1)]
        error = None
        for m in months:  # the new month's file appears a day late
            try:
                path, _ = cached_file(AVAIL_URL.format(y=m.year, m=m.month), ONS, f"disp_{m.year}_{m.month:02d}.csv", TTL)
                return parse_availability(path.read_bytes())
            except SourceError as e:
                error = e
        raise error
    return cached("nrg:ons:avail", TTL, fetch)


# A pair is always reported in this orientation (N>NE, never NE>N).
SUB_ORDER = ("N", "NE", "SE", "S")


def parse_interchange(data: bytes) -> dict:
    """{"N>NE": {day: MW average, positive from the first to the second}} from the hourly file.

    ONS writes each hour under the direction the power flowed (N>NE in one hour, NE>N in another), so both directions
    of a pair are netted into one signed series and a day counts its distinct hours.
    """
    reader = csv.DictReader(io.StringIO(data.decode("utf-8-sig", "replace")), delimiter=";")
    need = {"din_instante", "id_subsistema_origem", "id_subsistema_destino", "val_intercambiomwmed"}
    if not reader.fieldnames or not need <= set(reader.fieldnames):
        raise SourceError(ONS, "formato de intercâmbio mudou / interchange format changed")
    rank = {sub: i for i, sub in enumerate(SUB_ORDER)}
    acc: dict = {}
    for r in reader:
        v = _num(r.get("val_intercambiomwmed"))
        if v is None:
            continue
        origin, dest = (r["id_subsistema_origem"] or "").strip(), (r["id_subsistema_destino"] or "").strip()
        if (rank.get(origin, len(rank)), origin) > (rank.get(dest, len(rank)), dest):
            origin, dest, v = dest, origin, -v
        cell = acc.setdefault(f"{origin}>{dest}", {}).setdefault(r["din_instante"][:10], [0.0, set()])
        cell[0] += v
        cell[1].add(r["din_instante"])
    out = {k: {d: round(s / len(h), 1) for d, (s, h) in days.items() if len(h) >= MIN_HOURS} for k, days in acc.items()}
    out = {k: v for k, v in out.items() if v}
    if not out:
        raise SourceError(ONS, "intercâmbio sem dias completos / interchange without complete days")
    return out


def interchange(today: date | None = None) -> tuple[dict, str | None, bool]:
    today = today or date.today()
    if fixture_mode():
        rng = random.Random("flsw:br")
        out = {}
        for link, base in (("N>NE", 1800), ("N>SE", 4200), ("NE>SE", 2400), ("S>SE", 1400)):
            out[link] = {(today - timedelta(days=n)).isoformat(): round(base + rng.gauss(0, 300), 1) for n in range(90, 0, -1)}
        return out, now_iso(), False

    def fetch():
        got: dict = {}
        error = None
        for y in (today.year - 1, today.year) if today.month <= 3 else (today.year,):
            try:
                path, _ = cached_file(FLOW_URL.format(y=y), ONS, f"intercambio_{y}.csv", TTL if y == today.year else 30 * 86400)
                for link, days in parse_interchange(path.read_bytes()).items():
                    got.setdefault(link, {}).update(days)
            except SourceError as e:
                error = e
        if not got:
            raise error or SourceError(ONS, "sem intercâmbio / no interchange")
        return got
    return cached("nrg:ons:interchange", TTL, fetch)


def parse_eia930(lines, days: int = US_DAYS) -> dict:
    """{ba: {day: [demand, net generation, total interchange]}} (MW average of the day's hours) for the last `days` days."""
    reader = csv.reader(lines)
    header = next(reader, [])
    try:
        at = [header.index(c) for c in ("Balancing Authority", "Data Date", "Demand (MW)", "Net Generation (MW)", "Total Interchange (MW)")]
    except ValueError:
        raise SourceError(EIA, "formato do EIA-930 mudou / EIA-930 format changed") from None
    acc: dict = {}
    for r in reader:
        if len(r) <= at[4]:
            continue
        ba, raw = r[at[0]].strip(), r[at[1]].strip()
        if not ba or len(raw) != 10:  # MM/DD/YYYY
            continue
        day = f"{raw[6:]}-{raw[:2]}-{raw[3:5]}"
        cell = acc.setdefault(ba, {}).setdefault(day, [[0.0, 0], [0.0, 0], [0.0, 0]])
        for k, i in enumerate(at[2:]):
            v = _num(r[i])
            if v is not None:
                cell[k][0] += v
                cell[k][1] += 1
    newest = max((d for by in acc.values() for d in by), default=None)
    if newest is None:
        raise SourceError(EIA, "EIA-930 sem linhas / EIA-930 without rows")
    floor = (date.fromisoformat(newest) - timedelta(days=days)).isoformat()
    out = {}
    for ba, by in acc.items():
        kept = {d: [round(s / n) if n >= MIN_HOURS else None for s, n in cells] for d, cells in by.items() if d > floor}
        kept = {d: v for d, v in sorted(kept.items()) if any(x is not None for x in v)}
        if kept:
            out[ba] = kept
    return out


def _half(d: date) -> tuple[int, str]:
    return d.year, "Jan_Jun" if d.month <= 6 else "Jul_Dec"


def us_balance(today: date | None = None) -> tuple[dict, str | None, bool]:
    today = today or date.today()
    if fixture_mode():
        rng = random.Random("flsw:us")
        out = {}
        for ba, demand, inter in (("PJM", 95000, 3000), ("MISO", 80000, -5000), ("CISO", 26000, -7000), ("ERCO", 52000, -200)):
            out[ba] = {(today - timedelta(days=n)).isoformat(): [round(demand + rng.gauss(0, 2000)), round(demand + inter + rng.gauss(0, 2000)),
                                                                 round(inter + rng.gauss(0, 500))] for n in range(US_DAYS, 0, -1)}
        return out, now_iso(), False

    def fetch():
        y, half = _half(today)
        error = None
        for attempt in ((y, half), _half(today.replace(day=1) - timedelta(days=1) if today.month in (1, 7) else today)):
            try:
                path, _ = cached_file(EIA930_URL.format(y=attempt[0], half=attempt[1]), EIA, f"eia930_{attempt[0]}_{attempt[1]}.csv", TTL)
                with open(path, encoding="utf-8-sig", errors="replace", newline="") as fh:
                    return parse_eia930(fh)
            except SourceError as e:
                error = e
        raise error
    return cached("nrg:eia930", TTL, fetch)
