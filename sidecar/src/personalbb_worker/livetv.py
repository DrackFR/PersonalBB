"""Live TV (`TV`): what a YouTube channel is broadcasting right now.

The UI keeps the user's channels itself (localStorage `pbb.tv.channels`, synced with the account); nothing is bundled
or curated here. A channel saved as a handle (`@SkyNews`, or its page `youtube.com/@SkyNews`, `/channel/UC…`, `/c/…`,
`/user/…`) is stored as that handle, and this route asks YouTube what it is showing at the moment the user presses
play, so a saved channel does not go dark when the broadcast it was showing yesterday ends.

How: GET `https://www.youtube.com/<channel>/live`. While the channel is live (or has a stream scheduled) that page is
the watch page of the stream and its canonical link names the video; otherwise it is the channel page. No API key.
Only www.youtube.com is ever fetched, and only for a reference that parses as one of the channel forms above (the
reference never becomes part of a URL unchecked).

Route: GET /api/tv/resolve?ref=<handle or channel URL>
  -> {"ref", "channel_url", "status": "live" | "upcoming" | "offline", "video_id", "title", "channel", "checked_at"}
"""

import html
import re
import threading
import time
import urllib.parse

from . import net

SOURCE = "YouTube"
TTL = 30  # seconds: two presses of play in a row ask once; a broadcast that just ended is noticed within half a minute
_cache: dict[str, tuple[float, dict]] = {}
_lock = threading.Lock()

_HANDLE = r"@[\w.\-]{3,100}"
_FORMS = (
    re.compile(rf"^({_HANDLE})$", re.UNICODE),
    re.compile(r"^(channel/UC[\w\-]{22})$"),
    re.compile(r"^((?:c|user)/[\w.\-]{1,100})$", re.UNICODE),
)
_HOSTS = {"youtube.com", "www.youtube.com", "m.youtube.com"}
_VIDEO = re.compile(r"^[\w\-]{11}$")


def channel_path(ref: str) -> str:
    """'@handle', 'channel/UC…', 'c/name' or 'user/name' from what the user typed; ValueError otherwise."""
    s = (ref or "").strip()
    if not s:
        raise ValueError("ref vazio / empty ref")
    if "/" in s or "." in s.split("@")[0]:
        u = urllib.parse.urlsplit(s if "://" in s else f"https://{s}")
        if u.scheme not in ("http", "https") or (u.hostname or "").lower() not in _HOSTS:
            raise ValueError("não é um canal do YouTube / not a YouTube channel")
        parts = [urllib.parse.unquote(p) for p in u.path.split("/") if p]
        if not parts:
            raise ValueError("não é um canal do YouTube / not a YouTube channel")
        s = parts[0] if parts[0].startswith("@") else "/".join(parts[:2])
    elif not s.startswith("@"):
        s = "@" + s
    for f in _FORMS:
        m = f.match(s)
        if m:
            return m.group(1)
    raise ValueError("não é um canal do YouTube / not a YouTube channel")


def _first(pattern: str, text: str) -> str | None:
    m = re.search(pattern, text)
    return html.unescape(m.group(1)) if m else None


def parse_live_page(text: str) -> dict:
    """Status, video id, title and channel name from the HTML of <channel>/live (pure; tested with saved pages)."""
    canonical = _first(r'<link rel="canonical" href="([^"]+)"', text) or ""
    vid = None
    m = re.search(r"[?&]v=([\w\-]{11})", canonical)
    if m:
        vid = m.group(1)
    if not vid:
        return {"status": "offline", "video_id": None, "title": None, "channel": _first(r'<meta property="og:title" content="([^"]*)"', text)}
    live = '"isLiveNow":true' in text or '"isLive":true' in text
    upcoming = '"isUpcoming":true' in text
    title = _first(r'<meta name="title" content="([^"]*)"', text) or _first(r'<meta property="og:title" content="([^"]*)"', text)
    channel = _first(r'"ownerChannelName":"((?:[^"\\]|\\.)*)"', text) or _first(r'<link itemprop="name" content="([^"]*)"', text)
    if channel:
        channel = channel.encode("utf-8").decode("unicode_escape", "ignore") if "\\u" in channel else channel
    return {"status": "live" if live else "upcoming" if upcoming else "offline",
            "video_id": vid if (live or upcoming) else None, "title": title, "channel": channel}


def resolve(ref: str) -> dict:
    path = channel_path(ref)
    now = time.time()
    with _lock:
        hit = _cache.get(path)
        if hit and now - hit[0] < TTL:
            return hit[1]
    url = f"https://www.youtube.com/{urllib.parse.quote(path, safe='@/')}/live"
    raw = net.get_bytes(url, SOURCE, timeout=20, headers={
        "Accept": "text/html", "Accept-Language": "en-US,en;q=0.8",
        "Cookie": "SOCS=CAI; CONSENT=YES+",  # skip the EU consent interstitial
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0 Safari/537.36",
    })
    out = {"ref": path, "channel_url": f"https://www.youtube.com/{path}",
           **parse_live_page(raw.decode("utf-8", "replace")), "checked_at": net.now_iso()}
    if out["video_id"] and not _VIDEO.match(out["video_id"]):
        out["video_id"], out["status"] = None, "offline"
    with _lock:
        _cache[path] = (now, out)
        if len(_cache) > 256:
            _cache.pop(next(iter(_cache)))
    return out


def h_resolve(q):
    return resolve(q.get("ref", ""))


ROUTES_GET = [(r"^/api/tv/resolve$", h_resolve)]
