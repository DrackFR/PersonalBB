"""AISStream (AISSTREAM_API_KEY): live AIS messages over a WebSocket, normalized.

The stdlib has no WebSocket client, so this module carries a minimal RFC 6455
client (TLS via net's verified SSL context, text frames out, text/binary
frames in, fragmentation, ping/pong/close, permessage-deflate inflate). Only
what AISStream needs: one long-lived connection, small JSON messages.

AISStream rules (https://aisstream.io/documentation): send the subscription
within 3 s of connecting; bounding boxes are mandatory ([[lat, lon], [lat, lon]]
corner pairs); a resend replaces the subscription (at most 1/s); 3 connections
per account and per IP; no replay of missed messages. The key stays in the
worker: browsers must not connect directly. Error texts never include the key.

Coverage is whatever volunteer terrestrial receivers hear: observed positions
only, gaps offshore and between receivers, no cargo or manifest data.
"""

import base64
import hashlib
import json
import os
import re
import socket
import struct
import urllib.parse
import zlib
from datetime import datetime, timezone

from .. import config
from ..net import _SSL, USER_AGENT, SourceError

SOURCE = "AISStream"
URL = "wss://stream.aisstream.io/v0/stream"
SECRET = "AISSTREAM_API_KEY"
_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
MESSAGE_TYPES = ["PositionReport", "StandardClassBPositionReport", "ExtendedClassBPositionReport",
                 "ShipStaticData", "StaticDataReport"]


# ------------------------------------------------------------------ minimal WebSocket client

class WebSocketClosed(Exception):
    def __init__(self, code: int | None = None, reason: str = ""):
        super().__init__(f"closed ({code}) {reason}".strip())
        self.code, self.reason = code, reason


class WebSocket:
    """Blocking RFC 6455 client. recv() keeps partial frames across socket timeouts, so a
    timeout is never fatal: the caller may ping, check a stop flag and call recv() again."""

    def __init__(self, url: str, timeout: float = 15, deflate: bool = True, max_message: int = 4 << 20):
        self.url, self.timeout, self.want_deflate, self.max_message = url, timeout, deflate, max_message
        self.sock = None
        self.compressed = False
        self._inflate = None
        self._buf = bytearray()
        self._frag_op: int | None = None
        self._frag_rsv1 = False
        self._frag = bytearray()

    # -- handshake
    def connect(self) -> "WebSocket":
        u = urllib.parse.urlsplit(self.url)
        if u.scheme not in ("ws", "wss") or not u.hostname:
            raise ValueError("WebSocket URL must be ws:// or wss://")
        port = u.port or (443 if u.scheme == "wss" else 80)
        raw = socket.create_connection((u.hostname, port), timeout=self.timeout)
        try:
            self.sock = _SSL.wrap_socket(raw, server_hostname=u.hostname) if u.scheme == "wss" else raw
            self.sock.settimeout(self.timeout)
            key = base64.b64encode(os.urandom(16)).decode()
            path = (u.path or "/") + (f"?{u.query}" if u.query else "")
            host = u.hostname if u.port in (None, 443, 80) else f"{u.hostname}:{u.port}"
            lines = [f"GET {path} HTTP/1.1", f"Host: {host}", "Upgrade: websocket", "Connection: Upgrade",
                     f"Sec-WebSocket-Key: {key}", "Sec-WebSocket-Version: 13", f"User-Agent: {USER_AGENT}"]
            if self.want_deflate:
                lines.append("Sec-WebSocket-Extensions: permessage-deflate")
            self.sock.sendall(("\r\n".join(lines) + "\r\n\r\n").encode("ascii"))
            while b"\r\n\r\n" not in self._buf:
                if len(self._buf) > 65536:
                    raise WebSocketClosed(None, "handshake response too large")
                chunk = self.sock.recv(4096)
                if not chunk:
                    raise WebSocketClosed(None, "connection closed during handshake")
                self._buf += chunk
            head, _, rest = bytes(self._buf).partition(b"\r\n\r\n")
            self._buf = bytearray(rest)
            status, *hdr_lines = head.decode("latin-1").split("\r\n")
            m = re.match(r"HTTP/1\.[01] (\d{3})", status)
            code = int(m.group(1)) if m else 0
            if code != 101:
                raise WebSocketClosed(code, f"handshake refused: HTTP {code}")
            hdrs = {}
            for ln in hdr_lines:
                k, _, v = ln.partition(":")
                hdrs[k.strip().lower()] = v.strip()
            accept = base64.b64encode(hashlib.sha1((key + _GUID).encode()).digest()).decode()
            if hdrs.get("upgrade", "").lower() != "websocket" or hdrs.get("sec-websocket-accept") != accept:
                raise WebSocketClosed(None, "invalid handshake response")
            if "permessage-deflate" in hdrs.get("sec-websocket-extensions", "").lower():
                self.compressed = True
                self._inflate = zlib.decompressobj(-15)  # a 15-bit window decodes any smaller server window
        except BaseException:
            self.close(send=False)
            raise
        return self

    # -- sending (client frames are always masked; we never compress outgoing frames)
    @staticmethod
    def _mask(key: bytes, data: bytes) -> bytes:
        n = len(data)
        if not n:
            return b""
        k = (key * (n // 4 + 1))[:n]
        return (int.from_bytes(data, "big") ^ int.from_bytes(k, "big")).to_bytes(n, "big")

    def _send_frame(self, opcode: int, payload: bytes = b"") -> None:
        n = len(payload)
        head = bytes([0x80 | opcode])
        if n < 126:
            head += bytes([0x80 | n])
        elif n < 65536:
            head += bytes([0x80 | 126]) + struct.pack("!H", n)
        else:
            head += bytes([0x80 | 127]) + struct.pack("!Q", n)
        key = os.urandom(4)
        self.sock.sendall(head + key + self._mask(key, payload))

    def send_text(self, text: str) -> None:
        self._send_frame(0x1, text.encode("utf-8"))

    def ping(self, payload: bytes = b"") -> None:
        self._send_frame(0x9, payload[:125])

    # -- receiving
    def _parse_frame(self):
        """(fin, rsv1, opcode, payload) for the first complete frame in the buffer, else None."""
        b = self._buf
        if len(b) < 2:
            return None
        fin, rsv1, opcode = b[0] & 0x80, b[0] & 0x40, b[0] & 0x0F
        masked, n, pos = b[1] & 0x80, b[1] & 0x7F, 2
        if n == 126:
            if len(b) < 4:
                return None
            n, pos = struct.unpack_from("!H", b, 2)[0], 4
        elif n == 127:
            if len(b) < 10:
                return None
            n, pos = struct.unpack_from("!Q", b, 2)[0], 10
        if n > self.max_message:
            raise WebSocketClosed(1009, "frame too large")
        mkey = b""
        if masked:  # servers must not mask; tolerate it anyway
            if len(b) < pos + 4:
                return None
            mkey, pos = bytes(b[pos:pos + 4]), pos + 4
        if len(b) < pos + n:
            return None
        payload = bytes(b[pos:pos + n])
        del b[:pos + n]
        if masked:
            payload = self._mask(mkey, payload)
        return bool(fin), bool(rsv1), opcode, payload

    def recv(self) -> tuple[int, bytes]:
        """Next complete data message as (opcode, bytes); 1 = text, 2 = binary. Answers pings;
        raises WebSocketClosed on a close frame or EOF, and socket timeouts unchanged."""
        while True:
            fr = self._parse_frame()
            if fr is None:
                chunk = self.sock.recv(65536)
                if not chunk:
                    raise WebSocketClosed(None, "connection lost")
                self._buf += chunk
                continue
            fin, rsv1, opcode, payload = fr
            if opcode == 0x8:
                code = struct.unpack("!H", payload[:2])[0] if len(payload) >= 2 else None
                reason = payload[2:].decode("utf-8", "replace")
                try:
                    self._send_frame(0x8, payload[:2])
                except OSError:
                    pass
                self.close(send=False)
                raise WebSocketClosed(code, reason)
            if opcode == 0x9:
                self._send_frame(0xA, payload)
                continue
            if opcode == 0xA:
                continue
            if opcode in (0x1, 0x2):
                if self._frag_op is not None:
                    raise WebSocketClosed(1002, "new message inside a fragmented one")
                self._frag_op, self._frag_rsv1, self._frag = opcode, rsv1, bytearray(payload)
            elif opcode == 0x0:
                if self._frag_op is None:
                    raise WebSocketClosed(1002, "unexpected continuation frame")
                self._frag += payload
            else:
                raise WebSocketClosed(1002, f"unknown opcode {opcode}")
            if len(self._frag) > self.max_message:
                raise WebSocketClosed(1009, "message too large")
            if not fin:
                continue
            op, data, comp = self._frag_op, bytes(self._frag), self._frag_rsv1
            self._frag_op, self._frag = None, bytearray()
            if comp:
                if not self._inflate:
                    raise WebSocketClosed(1002, "compressed frame without permessage-deflate")
                data = self._inflate.decompress(data + b"\x00\x00\xff\xff", self.max_message)
                if self._inflate.unconsumed_tail:
                    raise WebSocketClosed(1009, "inflated message too large")
            return op, data

    def close(self, send: bool = True) -> None:
        if self.sock is None:
            return
        if send:
            try:
                self._send_frame(0x8, struct.pack("!H", 1000))
            except OSError:
                pass
        try:
            self.sock.close()
        except OSError:
            pass
        self.sock = None


# ------------------------------------------------------------------ subscription / normalization

def subscription(key: str, boxes: list[tuple[float, float, float, float]]) -> dict:
    """boxes are (south, west, north, east); AISStream wants [[lat, lon], [lat, lon]] corners."""
    return {"APIKey": key, "BoundingBoxes": [[[s, w], [n, e]] for s, w, n, e in boxes],
            "FilterMessageTypes": MESSAGE_TYPES}


def connect(key: str, boxes, timeout: float = 15) -> WebSocket:
    if config.MODE == "fixtures":
        raise SourceError(SOURCE, "offline (fixtures mode)")
    try:
        ws = WebSocket(URL, timeout=timeout).connect()
    except WebSocketClosed as e:
        raise SourceError(SOURCE, str(e), e.code) from e
    except OSError as e:
        raise SourceError(SOURCE, f"network error: {type(e).__name__}") from e
    ws.send_text(json.dumps(subscription(key, boxes)))
    return ws


def _text(s) -> str | None:
    """AIS 6-bit strings are padded with '@' and spaces."""
    if not isinstance(s, str):
        return None
    s = s.replace("@", " ").strip()
    return re.sub(r"\s{2,}", " ", s) or None


def _num(x):
    return x if isinstance(x, (int, float)) and not isinstance(x, bool) else None


_TIME = re.compile(r"(\d{4})-(\d{2})-(\d{2})[ T](\d{2}):(\d{2}):(\d{2})(?:\.(\d+))?")


def parse_time(s) -> float | None:
    """MetaData.time_utc, e.g. '2022-12-29 18:22:32.318353 +0000 UTC' (Go time format) -> epoch."""
    m = _TIME.match(s) if isinstance(s, str) else None
    if not m:
        return None
    y, mo, d, h, mi, se, frac = m.groups()
    dt = datetime(int(y), int(mo), int(d), int(h), int(mi), int(se), tzinfo=timezone.utc)
    return dt.timestamp() + (float("0." + frac[:6]) if frac else 0.0)


def _dims(d) -> tuple[float | None, float | None]:
    if not isinstance(d, dict):
        return None, None
    a, b, c, dd = (_num(d.get(k)) or 0 for k in ("A", "B", "C", "D"))
    return (a + b or None), (c + dd or None)


def _eta(e) -> dict | None:
    """Reported ETA as sent (month/day/hour/minute, no year); 0 / 24 / 60 mean 'not available'."""
    if not isinstance(e, dict):
        return None
    mo, d, h, mi = (_num(e.get(k)) for k in ("Month", "Day", "Hour", "Minute"))
    if not mo or not d or mo > 12 or d > 31:
        return None
    return {"month": mo, "day": d, "hour": h if h is not None and h < 24 else None,
            "minute": mi if mi is not None and mi < 60 else None}


def normalize(msg: dict, received: float) -> dict | None:
    """One AISStream envelope -> {"kind": "position"|"static", "mmsi", ...} with AIS 'not available'
    sentinels turned into None (never into a plausible speed, heading or coordinate)."""
    if not isinstance(msg, dict):
        return None
    mt = msg.get("MessageType")
    body = (msg.get("Message") or {}).get(mt) or {}
    meta = msg.get("MetaData") or {}
    mmsi = _num(meta.get("MMSI")) or _num(body.get("UserID"))
    if not mmsi or not isinstance(body, dict):
        return None
    mmsi = int(mmsi)
    t = parse_time(meta.get("time_utc"))
    base = {"mmsi": mmsi, "t": t or received, "t_source": "feed" if t else "receipt", "received": received,
            "meta_name": _text(meta.get("ShipName"))}
    if mt in ("PositionReport", "StandardClassBPositionReport", "ExtendedClassBPositionReport"):
        lat, lon = _num(body.get("Latitude")), _num(body.get("Longitude"))
        if lat is None or lon is None or abs(lat) > 90 or abs(lon) > 180 or (lat == 0 and lon == 0):
            return {**base, "kind": "invalid_position"}
        sog, cog, hdg = _num(body.get("Sog")), _num(body.get("Cog")), _num(body.get("TrueHeading"))
        nav = _num(body.get("NavigationalStatus")) if mt == "PositionReport" else None
        rec = {**base, "kind": "position", "class": "A" if mt == "PositionReport" else "B",
               "lat": round(lat, 6), "lon": round(lon, 6),
               "sog_kn": sog if sog is not None and 0 <= sog < 102.2 else None,
               "cog": cog if cog is not None and 0 <= cog < 360 else None,
               "heading": hdg if hdg is not None and 0 <= hdg < 360 else None,
               "nav_status": nav if nav is not None and 0 <= nav <= 14 else None}
        if mt == "ExtendedClassBPositionReport":
            length, beam = _dims(body.get("Dimension"))
            rec["static"] = {k: v for k, v in {"name": _text(body.get("Name")), "type": _num(body.get("Type")) or None,
                                               "length": length, "beam": beam}.items() if v is not None}
        return rec
    if mt == "ShipStaticData":
        length, beam = _dims(body.get("Dimension"))
        draught = _num(body.get("MaximumStaticDraught"))
        static = {"name": _text(body.get("Name")), "callsign": _text(body.get("CallSign")),
                  "imo": _num(body.get("ImoNumber")) or None, "type": _num(body.get("Type")) or None,
                  "length": length, "beam": beam, "draught": draught or None,
                  "destination": _text(body.get("Destination")), "eta": _eta(body.get("Eta")), "class": "A"}
        return {**base, "kind": "static", "static": {k: v for k, v in static.items() if v is not None}}
    if mt == "StaticDataReport":
        static: dict = {"class": "B"}
        a, b = body.get("ReportA") or {}, body.get("ReportB") or {}
        if a.get("Valid") and _text(a.get("Name")):
            static["name"] = _text(a.get("Name"))
        if b.get("Valid"):
            length, beam = _dims(b.get("Dimension"))
            static.update({k: v for k, v in {"callsign": _text(b.get("CallSign")), "type": _num(b.get("ShipType")) or None,
                                             "length": length, "beam": beam}.items() if v is not None})
        return {**base, "kind": "static", "static": static}
    return None
