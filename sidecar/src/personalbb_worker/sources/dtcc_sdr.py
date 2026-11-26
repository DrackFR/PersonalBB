"""DTCC Data Repository (U.S.) real-time public price dissemination: cumulative end-of-day files and intraday slices
(keyless, public by CFTC part 43 / SEC Regulation SBSR).

Files (zip with one 110-column csv), on the repository's public bucket:
  cftc/eod/CFTC_CUMULATIVE_{RATES|CREDITS|FOREX}_YYYY_MM_DD.zip   published about 00:15 UTC of the next day
  sec/eod/SEC_CUMULATIVE_CREDITS_YYYY_MM_DD.zip                   single-name credit (security-based swaps)
  cftc/slices/CFTC_SLICE_{...}_YYYY_MM_DD_n.zip                   n = 1, 2, 3… through the UTC day, about 1 kB each
A missing file answers 403. SEC equities (130 MB a day) is never requested. Verified 2026-11-25: 2026-11-23 rates
1.56 MB / 26,829 rows, credits 0.12 MB / 2,691, forex 4.05 MB / 115,722 (58 MB csv), SEC credits 78 kB / 1,066.

What the rows mean (Parts 43/45 technical specification):
  * Action type NEWT = a new trade; CORR replaces an earlier row (Original Dissemination Identifier), EROR cancels it,
    REVI reinstates it; MODI / TERM are life-cycle events of older trades, not new volume.
  * Event type TRAD = negotiated trade; NOVA novation, COMP compression, EXER exercise, CLRG clearing, CORP corporate
    action: kept with their code and left out of volumes unless asked for.
  * A notional ending in "+" is capped by the rules of block / large trades: the true size is at least that.
  * Cleared: I (intent to clear) / Y = cleared, N = bilateral. Platform identifier = ISO 10383 MIC; BILT / XOFF / XXXX
    = off-facility. CDS index series are not named: the expiry tells the roll.
Nothing here touches the disk or a database (see sdr.py)."""

import csv
import io
import re
import threading
import time
import zipfile
from datetime import date, datetime, timedelta

from .. import net
from ..net import SourceError

SOURCE = "DTCC SDR"
LABEL = "DTCC Data Repository — public price dissemination (CFTC/SEC)"
URL = "https://pddata.dtcc.com/ppd/"
BASE = "https://kgc0418-tdw-data-0.s3.amazonaws.com"
MAX_ZIP = 40 * 1024**2  # refuse a larger zip than any file this module asks for
MAX_CSV = 600 * 1024**2
KEEP_EOD = 3                # end-of-day zips kept in memory for KEEP_EOD_S: SDRV and the FX screens reduce the same files differently
KEEP_EOD_S = 900
net.MIN_INTERVAL.setdefault(SOURCE, 0.08)  # at most ~12 requests/s (slices are ~1 kB each)

# dataset -> (regulator, name in the file)
DATASETS = {"credit": ("CFTC", "CREDITS"), "sec": ("SEC", "CREDITS"), "rates": ("CFTC", "RATES"), "fx": ("CFTC", "FOREX")}
CODE = {"credit": 0, "rates": 1, "fx": 2, "sec": 3}

# flags of one trade (a bit mask, also part of the key of the aggregates)
CLEARED, BLOCK, PACKAGE, PRIME, CAPPED, ONRUN, LATE, NOT_TRAD, UNCONV, CONVERTED = 1, 2, 4, 8, 16, 32, 64, 128, 256, 512

TENORS = ["<1W", "1W", "2W", "1M", "2M", "3M", "6M", "9M", "1Y", "18M", "2Y", "3Y", "4Y", "5Y", "7Y", "10Y", "12Y", "15Y",
          "20Y", "25Y", "30Y", "40Y", "50Y"]
_EDGES = [5, 11, 23, 46, 76, 136, 229, 321, 457, 639, 914, 1279, 1644, 2192, 3105, 4018, 4931, 6392, 8218, 10044, 12784, 16436]
SLOTS = 48  # half hours of the UTC day; a late report (executed on an earlier day) sits in slot 48


def tenor_index(days: int | None) -> int:
    """The bucket of a term in days (the standard tenor it is nearest to), -1 when unknown."""
    if days is None or days < 0:
        return -1
    for i, e in enumerate(_EDGES):
        if days < e:
            return i
    return len(TENORS) - 1


# ------------------------------------------------------------------ venues (ISO 10383, snapshot of 2026-11-25)

_SEFS = set("ASEF BBSF BGCD BHSF CESF DWSF FXNM FXPS GSBS GSEF ICES LPSF NEXS OMET REST RTXF SPAX TERA THRE TPSB TPSE TSBF TSEF "
            "TWSF U360 LASF".split())  # LASF: category NSPD in the list, registered with the CFTC as a SEF
_OTFS = set("""AFSA AFSI AFSL AFSO AFSX ALLT AURO BEBG BGCO BRAE BSEE CAPI CAPT CIMB CIMD CIME CIMV CXOT EMCE EQSE EXOT FRTE FTFS
FXOP GFBO GFPO GFSO GMEO GMGE GSLO HPCO HPCS HPCV HPSO HPSX ICOD ICOR ICOT IECL IFLS IMCO IOCD IOED IOFI IOGB IOGI
IOIR IOTF IUOB IVCM KBLM MKTF MSEL MSSA MSXB MSXO OBGE OBGP OHVO ONEP ONEX PDPT PLPO PVMF SPEC SQUA TCDS TDON TDXS
TECO TEUR TPEO TPER TPEU TSAF TSCD TSED TSFI TSGB TSGI TSIR TWEO VAMS VTPS XLQC""".split())
_MTFS = set("""360D 360M 360T 360X ABXX ACCX AFSE AIMX ALXB ALXL ALXP AQEA AQED AQEU AQSF AQSG AQSN AQST AQXA AQXD AQXE ARCB ARCE
ARCH ARTX ATFX AVEU AVXE AXIO BARR BATD BATE BATF BATP BCXE BERB BETA BEUP BFSD BGEM BLOX BMTF BMTS BNTW BOSP BPXD
BPXR BPXX BRFQ BRMF BSME BTEA BTEE BTFE BTRG CCXE CEUD CEUO CEUX CHID CHIO CHIX CLVE CPTX CXRT D2XC D2XG DBDX DBXT
DNDK DNFI DNIS DNSE DOSE DOWG DSME DUSB DUSD EBLX EBMX EBRA EBSF EBSN EBSO EIXE ELXE EM3S EMTF ENAX ENTW ENXL EQIE
EQTC ERFQ ETLX EXGM FGML FGMP FMTS FNDK FNEE FNFI FNIS FNLT FNLV FNSE FRAB FRAS FRAV FRAW FSME FTFM FXEU FXFM FXGB
FXRQ FXRS FXUK G360 GBUL GFBM GFIF GFIN GFIR GFSM GROW HAMB HAMN HAMQ HAMZ HANB HAND HCER HMOD HMTF HRFQ ICPM IEBS
IGDL IMCE IMED IMET IMFD IMGB IMGI IMMM IMRD IMSB IMTF ISWA ISWB ISWC ISWE ISWN ISWO ISWP ISWQ ISWR ISWT ISWV ITGL
ITSL JBUL KRFX LEBV LIQF LIQU LISE LISG LISS LISX LISZ LMAF LMAO LNEQ LNFI LOXY M2AE MABX MANL MARF MBUL MCAD MEPX
MERK MFXA MFXC MFXR MLXB MNDK MNFI MNIS MNSE MOSE MTAH MTSD MTSF MTSO MUNB MUND NMTF NPEX NSME OCXE OCXL ONSE OPTX
OTEU OTXT PEPH PEPM PEPQ PEPW PEPY PERP PEUR PFSE PMXX POSE PROS RESF RFQN RFQU RMTF SCLE SEDX SFMP SGMU SGMV SGMW
SGMX SGMY SGMZ SPDK SPEU SPEX SPFI SPNO SPSD SSME SSOB STUB STUD STUF STUH STUJ STUL TBSA TBSP TEFD TEMR TMEU TMUK
TNLB TPDR TPEE TPEL TPIC TPIO TPIR TPSL TQEA TQEM TQEX TRAL TRQA TRQM TRQX TRXE TSMR TWEM UKOR UKRE VAGM VMEX VPXB
VWAP WBDM WBDP WMFS WMSL WMSW WMTF XACD XATL XBND XCAN XCTS XEBS XECM XEMB XEMI XEQU XERE XERT XESM XETB XETE XETS
XETV XETW XETX XEYE XFCX XGAT XGLO XGPS XGRW XIGG XLAT XLJM XLOM XLOX XMLI XMOT XMTI XNAF XNCO XNOM XNXD XPAC XPAL
XPOL XPOS XPRM XRFQ XRMO XSAT XSPM XTND XWAP XZAP ZHEU""".split())
_OFF = {"", "BILT", "XOFF", "XXXX"}
VENUE_NAMES = {
    "BBSF": "Bloomberg SEF", "TWSF": "TW SEF (Tradeweb)", "DWSF": "DW SEF (Dealerweb)", "TPSE": "TP SEF", "TPSB": "TP ICAP SEF (SBS)",
    "TREU": "Tradeweb Europe", "TSCD": "TP ICAP UK OTF credit", "BMTF": "Bloomberg MTF", "IOCD": "ICAP UK OTF credit",
    "GSEF": "GFI Swaps Exchange", "GSBS": "GFI Swaps Exchange (SBS)", "GFSO": "GFI Securities OTF", "BGCO": "BGC Brokers OTF",
    "BGCD": "BGC Derivative Markets", "TWEM": "Tradeweb EU MTF", "BTFE": "Bloomberg Trading Facility BV", "UTSL": "Ueda Tradition",
    "BHSF": "Cboe SEF", "THRE": "Refinitiv US SEF", "TSEF": "Tradition SEF", "REST": "OSTTRA SEF Reset",
    "BTBS": "Bloomberg Tradebook Singapore", "MFXR": "FX Connect MTF RFQ", "MFXA": "FX Connect MTF allocations", "24EX": "24 Exchange",
    "XEBS": "EBS UK MTF", "U360": "360 Trading Networks SEF", "RTSP": "Refinitiv TS Singapore", "FXPS": "Refinitiv SEF RFS",
    "360T": "360T MTF", "TRAL": "Refinitiv TS MTF", "TRDC": "TFS Currencies Singapore", "FXOP": "TFS Volbroker OTF",
    "IMFD": "TP ICAP UK MTF FX", "FXRQ": "FX RFQ MTF", "IMTF": "Integral MTF", "LASF": "LatAm SEF", "DVFX": "Digital Vega",
    "TCDS": "Tradition OTF", "G360": "G360 MTF", "SPAX": "SpectrAxe", "BGSG": "BGC Singapore RMO", "XLCH": "LCH", "ICPM": "TP ICAP UK MTF",
    "GFSG": "GFI Singapore RMO", "TSIG": "Tradition Singapore", "TRAS": "Tradition Asia", "ISWV": "ICAP Global Derivatives voice",
    "IMRD": "TP ICAP UK MTF rates", "IOIR": "TP ICAP UK OTF rates", "AURO": "Aurel OTF", "TPIR": "TP ICAP EU MTF", "RTXF": "RTX",
    "HPCV": "HPC OTF", "XYIE": "Tradeweb Australia", "CXRT": "Creditex MTF", "BILT": "Off-facility (bilateral)",
    "XOFF": "Off-facility (listed instrument)", "XXXX": "No market",
}


def venue_kind(mic: str) -> str:
    """off | sef | mtf (MTF and OTF: European platforms) | other, by the MIC's market category in ISO 10383."""
    if mic in _OFF:
        return "off"
    if mic in _SEFS:
        return "sef"
    if mic in _MTFS or mic in _OTFS:
        return "mtf"
    return "other"


def venue_name(mic: str) -> str:
    return VENUE_NAMES.get(mic) or mic or "—"


# ------------------------------------------------------------------ files

def file_url(dataset: str, day: date) -> str:
    reg, name = DATASETS[dataset]
    return f"{BASE}/{reg.lower()}/eod/{reg}_CUMULATIVE_{name}_{day:%Y_%m_%d}.zip"


def slice_url(dataset: str, day: date, n: int) -> str:
    reg, name = DATASETS[dataset]
    return f"{BASE}/{reg.lower()}/slices/{reg}_SLICE_{name}_{day:%Y_%m_%d}_{n}.zip"


_recent: dict[str, tuple[float, bytes]] = {}
_recent_lock = threading.Lock()


def _remember(url: str, blob: bytes) -> None:
    with _recent_lock:
        now = time.monotonic()
        for k in [k for k, (at, _) in _recent.items() if now - at > KEEP_EOD_S]:
            del _recent[k]
        _recent[url] = (now, blob)
        while len(_recent) > KEEP_EOD:
            del _recent[min(_recent, key=lambda k: _recent[k][0])]


def _remembered(url: str) -> bytes | None:
    with _recent_lock:
        hit = _recent.get(url)
        return hit[1] if hit and time.monotonic() - hit[0] <= KEEP_EOD_S else None


def fetch(url: str, progress=None, cancelled=None) -> bytes | None:
    """The zip, read in chunks with a size cap; None when the repository has no such file (403 / 404). An end-of-day
    file asked again within KEEP_EOD_S (SDRV and sources/sdr_fx.py read the same ones) is not downloaded twice."""
    if "/eod/" in url and (hit := _remembered(url)) is not None:
        return hit
    last: SourceError | None = None
    for _ in range(2):  # open_stream never retries: one second try after a network failure
        try:
            resp = net.open_stream(url, SOURCE, headers={"Accept": "*/*"}, timeout=60)
        except SourceError as e:
            if e.status in (403, 404):
                return None
            if e.status is not None or e.saturated:
                raise
            last = e
            continue
        buf, done = [], 0
        try:
            with resp:
                while chunk := resp.read(1 << 16):
                    buf.append(chunk)
                    done += len(chunk)
                    if done > MAX_ZIP:
                        raise SourceError(SOURCE, "arquivo maior que o esperado / file larger than expected")
                    if cancelled and cancelled():
                        raise SourceError(SOURCE, "cancelado / cancelled")
                    if progress:
                        progress(done)
        except (OSError, EOFError) as e:
            net.record_ok(SOURCE, False, "network error")
            last = SourceError(SOURCE, f"network error: {type(e).__name__}")
            continue
        net.record_ok(SOURCE)
        blob = b"".join(buf)
        if "/eod/" in url:
            _remember(url, blob)
        return blob
    raise last or SourceError(SOURCE, "network error")


# columns read (a renamed or missing one reads as empty)
_COLS = {
    "id": "Dissemination Identifier", "orig": "Original Dissemination Identifier", "action": "Action type", "event": "Event type",
    "event_ts": "Event timestamp", "cleared": "Cleared", "exec": "Execution Timestamp", "eff": "Effective Date",
    "exp": "Expiration Date", "und_mat": "Maturity date of the underlier", "mic": "Platform identifier",
    "pb": "Prime brokerage transaction indicator", "block": "Block trade election indicator",
    "lnofs": "Large notional off-facility swap election indicator", "n1": "Notional amount-Leg 1", "n2": "Notional amount-Leg 2",
    "c1": "Notional currency-Leg 1", "c2": "Notional currency-Leg 2", "fxrate": "Exchange rate", "fix1": "Fixed rate-Leg 1",
    "fix2": "Fixed rate-Leg 2", "prem": "Option Premium Amount", "premccy": "Option Premium Currency", "price": "Price",
    "spr1": "Spread-Leg 1", "spr2": "Spread-Leg 2", "sn1": "Spread notation-Leg 1", "sn2": "Spread notation-Leg 2",
    "strike": "Strike Price", "opa": "Other payment amount", "opt": "Other payment type", "und_id": "Underlier ID-Leg 1",
    "und_name": "Underlying Asset Name", "package": "Package indicator", "upi": "Unique Product Identifier", "fisn": "UPI FISN",
    "under": "UPI Underlier Name",
}


def rows(data: bytes):
    """The csv rows of one zip as dicts of the columns above, streamed (the csv is never held whole)."""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            members = [m for m in z.infolist() if m.filename.lower().endswith(".csv")]
            if not members:
                raise SourceError(SOURCE, "zip sem csv / zip without a csv")
            m = members[0]
            if m.file_size > MAX_CSV:
                raise SourceError(SOURCE, "csv maior que o esperado / csv larger than expected")
            with z.open(m) as fh:
                r = csv.reader(io.TextIOWrapper(fh, "utf-8-sig", errors="replace", newline=""))
                head = next(r, None)
                if not head or _COLS["action"] not in head:
                    raise SourceError(SOURCE, "cabeçalho inesperado / unexpected header")
                at = [(k, head.index(c)) for k, c in _COLS.items() if c in head]
                missing = {k: "" for k, c in _COLS.items() if c not in head}
                width = max(i for _, i in at) + 1
                for line in r:
                    if len(line) >= width:
                        yield {**missing, **{k: line[i] for k, i in at}}
    except zipfile.BadZipFile as e:
        raise SourceError(SOURCE, "zip inválido / bad zip") from e


# ------------------------------------------------------------------ fields

_PLACEHOLDER = re.compile(r"^9{10,}(\.9*)?$")  # "99999999999999.99": the specification's "not yet known"


def amount(s: str) -> tuple[float | None, bool]:
    """('250,000,000+') -> (250000000.0, True): the number and whether it is capped."""
    s = (s or "").strip()
    capped = s.endswith("+")
    s = s.rstrip("+").replace(",", "").split(";")[0].strip()
    if not s:
        return None, capped
    if _PLACEHOLDER.match(s):
        return None, capped
    try:
        v = float(s)
    except ValueError:
        return None, capped
    return (v if v == v and abs(v) != float("inf") else None), capped


def _num(s: str) -> float | None:
    return amount(s)[0]


def _day(s: str) -> date | None:
    try:
        return date.fromisoformat((s or "")[:10])
    except ValueError:
        return None


def _stamp(s: str) -> datetime | None:
    try:
        return datetime.fromisoformat((s or "").strip().replace("Z", "+00:00")).replace(tzinfo=None)
    except ValueError:
        return None


# ------------------------------------------------------------------ what a trade is

_FXBASE = ["XAU", "XAG", "XPT", "XPD", "EUR", "GBP", "AUD", "NZD", "USD", "CAD", "CHF", "SGD", "NOK", "SEK"]
_ISO = re.compile(r"^[A-Z]{3}$")


def fx_pair(a: str, b: str) -> str:
    """The pair the way the market writes it ("BRL", "USD" -> USDBRL)."""
    def rank(c):
        return (_FXBASE.index(c) if c in _FXBASE else len(_FXBASE), c)
    x, y = sorted((a, b), key=rank)
    return x + y


_INDEX = {"CDX.NA.IG": "CDX IG", "CDX.NA.HY": "CDX HY", "CDX.EM": "CDX EM", "CDX.EM.HY": "CDX EM HY", "CDX.FINANCIALS": "CDX FIN",
          "ITRAXX EUROPE": "ITRX EUR", "ITRAXX EUROPE CROSSOVER": "ITRX XOVER", "ITRAXX EUROPE SENIOR FINANCIALS": "ITRX SNRFIN",
          "ITRAXX EUROPE SUB FINANCIALS": "ITRX SUBFIN", "ITRAXX ASIA EX-JAPAN IG": "ITRX XJIG", "ITRAXX AUSTRALIA": "ITRX AUS",
          "ITRAXX JAPAN": "ITRX JAPAN", "ITRAXX EUROPE HIVOL": "ITRX HIVOL", "IBOXX USD LIQUID IG": "IBOXX IG",
          "IBOXX USD LIQUID HIGH YIELD INDEX": "IBOXX HY", "IBOXX USD LIQUID LEVERAGED LOANS INDEX": "IBOXX LL"}

# (text in the UPI underlier, its name here): the first hit wins, so the longer names come first
_CURVES = [("SOFR CME TERM", "USD Term SOFR"), ("SOFR AVERAGE", "USD SOFR Avg"), ("SOFR", "USD SOFR"), ("FEDERAL FUNDS", "USD Fed Funds"),
           ("MUNICIPAL SWAP", "USD SIFMA"), ("USD-LIBOR", "USD LIBOR"), ("EURIBOR", "EUR EURIBOR"), ("EUROSTR", "EUR ESTR"),
           ("EONIA", "EUR EONIA"), ("FRC-EXT-CPI", "EUR FRCPIx"), ("EXT-CPI", "EUR HICPxT"), ("EUR-AI-CPI", "EUR HICP"),
           ("SONIA", "GBP SONIA"), ("UK-RPI", "GBP RPI"), ("USA-CPI-U", "USD CPI-U"), ("BRL-CDI", "BRL CDI"), ("TIIE ON", "MXN F-TIIE"),
           ("TIIE", "MXN TIIE"), ("ZARONIA", "ZAR ZARONIA"), ("JIBAR", "ZAR JIBAR"), ("KRW-CD", "KRW CD"), ("KOFR", "KRW KOFR"),
           ("SARON", "CHF SARON"), ("TONA", "JPY TONA"), ("AONIA", "AUD AONIA"), ("BBSW", "AUD BBSW"), ("SORA", "SGD SORA"),
           ("CORRA", "CAD CORRA"), ("NZIONA", "NZD NZIONA"), ("NZD-BBR", "NZD BKBM"), ("BKBM", "NZD BKBM"), ("BUBOR", "HUF BUBOR"),
           ("TAIBOR", "TWD TAIBOR"), ("PRIBOR", "CZK PRIBOR"), ("CZEONIA", "CZK CZEONIA"), ("WIBOR", "PLN WIBOR"),
           ("POLSTR", "PLN POLSTR"), ("POLONIA", "PLN POLONIA"), ("NIBOR", "NOK NIBOR"), ("NOWA", "NOK NOWA"), ("COP-IBR", "COP IBR"),
           ("CNREPOFIX", "CNY 7D Repo"), ("FIXING REPO", "CNY 7D Repo"), ("SHIBOR", "CNY SHIBOR"), ("THOR", "THB THOR"),
           ("SWESTR", "SEK SWESTR"), ("STIBOR", "SEK STIBOR"), ("CLP-TNA", "CLP Camara"), ("CLP-ICP", "CLP Camara"),
           ("CLICP", "CLP Camara"), ("SHIR", "ILS SHIR"), ("TELBOR", "ILS TELBOR"), ("HIBOR", "HKD HIBOR"), ("HONIA", "HKD HONIA"),
           ("KLIBOR", "MYR KLIBOR"), ("MYOR", "MYR MYOR"), ("MIFOR", "INR MIFOR"), ("MIBOR", "INR MIBOR"), ("TLREF", "TRY TLREF"),
           ("CIBOR", "DKK CIBOR"), ("DESTR", "DKK DESTR"), ("TIBOR", "JPY TIBOR"), ("SAIBOR", "SAR SAIBOR"), ("SRIOR", "SAR SAIBOR"),
           ("CLP-CPI", "CLP CPI")]


def curve_name(underlier: str, ccy: str) -> str:
    u = (underlier or "").upper()
    if not u or u.startswith(("NA/", "N/A", "NO NAME", "OTHER", "BASKET", "DTD ")):
        return f"{ccy} n/a"
    for key, label in _CURVES:
        if key in u:
            return label
    return re.sub(r"[-\s]+", " ", underlier).strip()[:24]


_DESC = re.compile(r"^(SR |SR$|NT|BD|GLOBAL|GTD|MEDIUM TERM|SHORT TERM|US\$|DTD|TRANCHE|EUR \d|USD \d|GBP \d|BONDS?\b|NOTES?\b|"
                   r"REGISTERED|NO NAME|BASKET|SUB |SECD|FIRST LIEN|CALLABLE|GENERIC|TREASURY|NATIONAL TREASURY|NA/|N/A|OTHER|"
                   r"[\d.]+%|STB |\.)", re.I)
_SUFFIX = {"INC", "INCORPORATED", "CORP", "CORPORATION", "LLC", "LP", "PLC", "COMPANY", "CO", "LTD", "LIMITED", "SA", "AG", "NV", "SE",
           "SPA", "AB", "ASA", "OYJ", "AS", "GMBH"}


def issuer_name(s: str) -> str:
    """A reference entity's name in one spelling ("COREWEAVE;INC." / "CoreWeave, Inc." -> COREWEAVE), '' for a bond
    description or an identifier."""
    s = re.sub(r"[;,]+", " ", s or "")
    s = re.sub(r"\.(?=\s|$)", "", s)
    s = re.sub(r"\s+", " ", s).strip().upper()
    if not s or not re.search(r"[A-Z]{2}", s) or _DESC.match(s) or re.fullmatch(r"[A-Z]{2}[A-Z0-9]{9}\d", s):
        return ""
    words = s.split(" ")
    while len(words) > 1 and (words[-1].replace(".", "") in _SUFFIX or words[-1] == "&"):
        words.pop()
    if len(words) > 1 and words[0] == "THE":
        words.pop(0)
    return " ".join(words)[:40]


def _classify_credit(r: dict, fu: str) -> tuple[str, str, str]:
    up = (r.get("under") or "").strip().upper()
    words = fu.replace("/", " ").split()
    if up.startswith(("CMBX", "ABX", "PRIMEX", "IOS.", "MBX")):
        return "mortgage", up.split(".")[0], up.replace(".NA.", " ").replace(".", " ")
    if "IDX SWT" in fu or "OP SWPS" in fu:
        return "options", "SWPTN", f"{r.get('c1') or ''} index swaption".strip()
    name = _INDEX.get(up)
    if not name and up.startswith(("CDX", "ITRAXX")):
        name = up.replace("ITRAXX", "ITRX").replace(".", " ")[:24]
    if "TRTN" in words or up.startswith("IBOXX"):
        return "other", "TRS", name or "Total return"
    if name and "TRA" in words:
        return "options", "TRANCHE", f"{name} tranche"
    if name:
        return "swaps", "INDEX", name
    if "SN" in words or "NSTD VAN" in fu:
        return "single", "CDS SOV" if "SOV" in words else "CDS CORP", ""
    return "other", "OTHER", "Basket / other"


def _classify_rates(r: dict, fu: str) -> tuple[str, str, str]:
    u = (r.get("under") or "").strip()
    c1, c2 = r.get("c1") or "", r.get("c2") or ""
    ccy = c1 or c2
    two = bool(c1 and c2 and c1 != c2)
    if fu.startswith("NA/O "):
        # "Maturity date of the underlier" = the option is on a swap; without it, on the index itself
        return ("options", "SWAPTION", f"{ccy} swaption") if r.get("und_mat") else ("options", "CAP/FLOOR", f"{ccy} cap/floor")
    if "INFL" in fu:
        return "inflation", "INFLATION", curve_name(u, ccy)
    if "FLT FLT" in fu or "FXD FXD" in fu or ("FXD FLT" in fu and two):
        if two:
            return "basis", "XCCY", f"{fx_pair(c1, c2)} x-ccy"
        return "basis", "BASIS", (" / ".join(curve_name(p, ccy) for p in u.split(" vs ")) if " vs " in u else f"{ccy} basis")[:30]
    if "FWD PR INT RT" in fu or "RT FW" in fu:
        return "fra", "FRA", curve_name(u, ccy)
    if "SWAP OIS" in fu:
        return "ois", "OIS", curve_name(u, ccy)
    if "SWAP FXD FLT" in fu or "ZERO CPN" in fu:
        return "swaps", "ZERO CPN" if "ZERO" in fu else "FXD FLT", curve_name(u, ccy)
    return "other", "OTHER", f"{ccy} other"


def _classify_fx(r: dict, f: str, fu: str) -> tuple[str, str, str]:
    u = (r.get("under") or "").strip()
    a, b = r.get("c1") or "", r.get("c2") or ""
    if not (_ISO.match(a) and _ISO.match(b)) or a == b:
        tail = (u if re.fullmatch(r"[A-Z]{3} [A-Z]{3}", u) else " ".join(f.split()[-2:])).split()
        if len(tail) == 2 and all(_ISO.match(x) for x in tail):
            a, b = tail
    name = fx_pair(a, b) if _ISO.match(a) and _ISO.match(b) and a != b else "n/a"
    if "/O NDO" in fu:
        return "options", "NDO", name
    if "/O VAN" in fu:
        return "options", "VANILLA", name
    if "/O " in fu or "FX O " in fu or " OPT" in fu:
        return "options", "EXOTIC", name
    if "NDS" in fu:
        return "swaps", "NDS", name
    if "NDF" in fu:
        return "forwards", "NDF", name
    if "SWAP" in fu:
        return "swaps", "FX SWAP", name
    if "FWD" in fu:
        return "forwards", "NON-STD" if "NSTD" in fu else "FORWARD", name
    return ("options" if r.get("strike") or r.get("prem") else "forwards"), "OTHER", name


def classify(dataset: str, r: dict) -> tuple[str, str, str]:
    """(sub, kind, name) of a row: the sub-tab, the product type and the instrument. The name of a single name is
    settled later (it needs the whole file: single_names)."""
    f = r.get("fisn") or ""
    fu = f.upper()
    if dataset in ("credit", "sec"):
        return _classify_credit(r, fu)
    if dataset == "rates":
        return _classify_rates(r, fu)
    return _classify_fx(r, f, fu)


def roll_base(d: date) -> tuple[int, int]:
    """(month, year) of the credit index roll in force: Dec after the 20-Sep roll, Jun after the 20-Mar roll."""
    if (d.month, d.day) >= (9, 20):
        return 12, d.year
    if (d.month, d.day) < (3, 20):
        return 12, d.year - 1
    return 6, d.year


_STD_YEARS = (1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 12, 15, 20, 25, 30, 40, 50)


def on_the_run(dataset: str, trade: date, eff: date | None, exp: date | None, term_days: int | None) -> bool:
    """Credit: the expiry of the series in force (20-Jun / 20-Dec) at 1, 2, 3, 5, 7 or 10 years. Rates: spot or IMM start
    and a standard term. FX: a standard tenor from the trade date. Approximations, stated in the UI."""
    if exp is None:
        return False
    if dataset in ("credit", "sec"):
        month, year = roll_base(trade)
        return exp.month == month and exp.day == 20 and exp.year - year in (1, 2, 3, 5, 7, 10)
    if term_days is None or term_days < 0:
        return False
    years = term_days / 365.25
    std = (any(abs(term_days - m * 30.4375) <= 4 for m in (1, 2, 3, 6, 9, 18))
           or (round(years) in _STD_YEARS and abs(years - round(years)) * 365.25 <= 5))
    if dataset == "fx":
        return std or any(abs(term_days - w) <= 2 for w in (7, 14))
    if eff is None:
        return False
    imm = eff.month in (3, 6, 9, 12) and eff.weekday() == 2 and 15 <= eff.day <= 21
    return std and (-1 <= (eff - trade).days <= 6 or imm)


def _price(dataset: str, sub: str, r: dict) -> tuple[float | None, str]:
    """(value, what it is): bp spread, % rate, option strike, outright FX rate or a price."""
    if sub == "options":
        k = _num(r.get("strike", ""))
        if k is not None:
            return (round(k * 100, 8), "strike %") if dataset == "rates" and abs(k) < 1 else (k, "strike")
    if dataset in ("credit", "sec"):
        s = _num(r.get("spr1", ""))
        if s is not None and r.get("sn1") in ("3", "4"):
            v = round(s * 1e4 if r["sn1"] == "3" else s, 8)
            # CDX HY and EM trade on price: the field then carries 0.0104895 for 104.895% of par
            on_price = (r.get("under") or "").upper() in ("CDX.NA.HY", "CDX.EM", "CDX.EM.HY") and 60 <= v <= 130
            return v, "price" if on_price else "bp"
        p = _num(r.get("price", ""))
        return (p, "price") if p is not None else (None, "")
    if dataset == "rates":
        for k in ("fix1", "fix2"):
            v = _num(r.get(k, ""))
            if v is not None:
                return round(v * 100, 8), "%"
        for k, n in (("spr1", "sn1"), ("spr2", "sn2")):
            v = _num(r.get(k, ""))
            if v is not None and r.get(n) in ("3", "4") and v:
                return round(v * 1e4 if r[n] == "3" else v, 8), "bp"
        return None, ""
    v = _num(r.get("fxrate", ""))
    return (v, "rate") if v is not None else (None, "")


class Trade:
    """One disseminated trade, reduced. `loc` is the notional in `ccy`, `usd` the USD leg when there is one."""

    __slots__ = ("id", "sub", "kind", "name", "ccy", "ts", "eff", "exp", "tenor", "mic", "flags", "loc", "usd", "px", "pxk",
                 "prem", "premccy", "upf", "ev", "opt", "keys")


def parse(dataset: str, r: dict, session: date) -> Trade | None:
    """A NEWT / CORR row as a Trade, or None when it has no usable notional or time."""
    ts = _stamp(r.get("exec", ""))
    if ts is None:
        return None
    try:
        tid = int(r["id"])
    except (KeyError, ValueError):
        return None
    n1, cap1 = amount(r.get("n1", ""))
    n2, cap2 = amount(r.get("n2", ""))
    c1, c2 = (r.get("c1") or "").strip(), (r.get("c2") or "").strip()
    if not n1 and not n2:
        return None
    t = Trade()
    t.id, t.ts, t.ev = tid, ts, (r.get("event") or "").strip()
    t.sub, t.kind, t.name = classify(dataset, r)
    t.usd = n1 if c1 == "USD" and n1 else n2 if c2 == "USD" and n2 else None
    if dataset == "fx" and c1 and c2 and n1 and n2 and c1 != c2:
        # local = the leg that is not USD; without a USD leg, the pair's first currency
        if c1 == "USD" or c2 == "USD":
            t.loc, t.ccy = (n2, c2) if c1 == "USD" else (n1, c1)
        else:
            t.loc, t.ccy = (n1, c1) if t.name[:3] == c1 else (n2, c2)
    elif n1:
        t.loc, t.ccy = n1, c1
    else:
        t.loc, t.ccy = n2, c2
    t.eff, t.exp = _day(r.get("eff", "")), _day(r.get("exp", ""))
    trade_day = ts.date()
    term = None
    if t.exp:
        start = t.eff if dataset == "rates" and t.sub in ("swaps", "ois", "inflation", "basis", "other") and t.eff else trade_day
        term = (t.exp - start).days
    mortgage = t.sub == "mortgage"  # the legal final of a mortgage index is decades out: not a tenor
    t.tenor = -1 if mortgage else tenor_index(term)
    t.mic = (r.get("mic") or "").strip().upper()[:8]
    f = 0
    if r.get("cleared") in ("I", "Y"):
        f |= CLEARED
    if r.get("block") == "TRUE" or r.get("lnofs") == "TRUE":
        f |= BLOCK
    if r.get("package") == "TRUE":
        f |= PACKAGE
    if r.get("pb") == "TRUE":
        f |= PRIME
    if cap1 or cap2:
        f |= CAPPED
    if not mortgage and on_the_run(dataset, trade_day, t.eff, t.exp, term):
        f |= ONRUN
    if trade_day != session:
        f |= LATE
    if t.ev and t.ev != "TRAD":
        f |= NOT_TRAD
    t.flags = f
    t.px, t.pxk = _price(dataset, t.sub, r)
    t.prem, t.premccy = _num(r.get("prem", "")), (r.get("premccy") or "").strip()
    t.upf = None  # upfront %: only a single payment typed as an upfront, against an uncapped notional
    if dataset in ("credit", "sec") and r.get("opt") == "UFRO" and not cap1 and t.loc:
        up = _num(r.get("opa", ""))
        t.upf = up / t.loc * 100 if up is not None else None
    words = (r.get("fisn") or "").split()
    t.opt = ("C" if "Call" in words else "P" if "Put" in words or "P" in words else "") if t.sub == "options" else ""
    t.keys = (r.get("upi") or "", r.get("und_id") or "", r.get("und_name") or "", r.get("under") or "") if t.sub == "single" else None
    return t


def single_names(trades) -> None:
    """Names of the single-name CDS of one file: the reference entity a row states, else the one another row with the same
    ISIN, RED code (first 6 characters = the entity) or UPI states, else the identifier itself."""
    by: dict[str, dict[str, int]] = {}
    todo = [t for t in trades if t.sub == "single" and t.keys]

    def ids(keys):
        out = [x for x in re.split(r"[;,]\s*", keys[1]) if x and not x.startswith("XSSNR")]
        return [x if len(x) == 12 else f"RED:{x[:6]}" for x in out] + ([keys[0]] if keys[0] else [])

    for t in todo:
        n = issuer_name(t.keys[2]) or issuer_name(t.keys[3])
        if n:
            for k in ids(t.keys):
                names = by.setdefault(k, {})
                names[n] = names.get(n, 0) + 1
    for t in todo:
        name = ""
        for k in ids(t.keys):
            if by.get(k):
                name = max(by[k].items(), key=lambda kv: (kv[1], kv[0]))[0]
                break
        t.name = (name or issuer_name(t.keys[2]) or issuer_name(t.keys[3])
                  or next((x for x in re.split(r"[;,]", t.keys[1]) if x), "") or (f"UPI {t.keys[0]}" if t.keys[0] else "n/a"))


# ------------------------------------------------------------------ one day's book

class Book:
    """The live trades of one dataset and day: NEWT rows, corrected, cancelled and reinstated by the later rows."""

    def __init__(self, dataset: str, session: date):
        self.dataset, self.session = dataset, session
        self.trades: dict[int, Trade] = {}
        self.alias: dict[int, int] = {}   # dissemination id of a correction -> id of the trade it corrects
        self.gone: dict[int, Trade] = {}  # cancelled in this session (REVI puts them back)
        self.stats = {"rows": 0, "new": 0, "corrected": 0, "cancelled": 0, "reinstated": 0, "other_days": 0, "lifecycle": 0,
                      "unusable": 0}

    def _root(self, s: str) -> int | None:
        try:
            i = int(s)
        except ValueError:
            return None
        return self.alias.get(i, i)

    def feed(self, rows_) -> None:
        """Adds the rows of one file (or of some slices): new trades first, then what changes them, in time order."""
        corr, eror, revi = [], [], []
        st = self.stats
        for r in rows_:
            st["rows"] += 1
            a = r["action"]
            if a == "NEWT":
                t = parse(self.dataset, r, self.session)
                if t is None:
                    st["unusable"] += 1
                elif t.id not in self.trades and t.id not in self.gone:
                    self.trades[t.id] = t
                    st["new"] += 1
            elif a == "CORR":
                corr.append(r)
            elif a == "EROR":
                if r["orig"] == r["id"]:  # a purge of an old record, with no trade behind it
                    st["other_days"] += 1
                else:
                    eror.append(r["orig"])
            elif a == "REVI":
                revi.append(r["orig"])
            else:
                st["lifecycle"] += 1
        corr.sort(key=lambda r: (r["event_ts"], r["id"]))
        for r in corr:
            root = self._root(r["orig"])
            old = self.trades.get(root) if root is not None else None
            if old is None:
                st["other_days"] += 1
                continue
            t = parse(self.dataset, r, self.session)
            if t is None:
                st["unusable"] += 1
                continue
            self.alias[t.id] = root
            t.id, t.ev = root, old.ev
            t.flags = (t.flags & ~NOT_TRAD) | (old.flags & NOT_TRAD)
            self.trades[root] = t
            st["corrected"] += 1
        for orig in eror:
            root = self._root(orig)
            t = self.trades.pop(root, None) if root is not None else None
            if t is None:
                st["other_days"] += 1
            else:
                self.gone[root] = t
                st["cancelled"] += 1
        for orig in revi:
            root = self._root(orig)
            t = self.gone.pop(root, None) if root is not None else None
            if t is not None:
                self.trades[root] = t
                st["reinstated"] += 1
        if self.dataset in ("credit", "sec"):
            single_names(self.trades.values())


def last_published(now: datetime) -> date:
    """The last weekday whose end-of-day files should be out (they appear about 00:15 UTC of the next day)."""
    d = now.date() - timedelta(days=1 if (now.hour, now.minute) >= (0, 25) else 2)
    while d.weekday() > 4:
        d -= timedelta(days=1)
    return d
