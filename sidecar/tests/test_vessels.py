"""SHIP: AISStream normalization, cache merge, trails, and the minimal WebSocket client (no network)."""

from _isolation import TMP as _TMP  # noqa: F401

import base64
import hashlib
import json
import re
import socket
import struct
import time
import unittest
import zlib
from unittest import mock

from personalbb_worker import vessels
from personalbb_worker.sources import aisstream

T = "2026-10-28 15:00:00.123456789 +0000 UTC"


def env(mtype, body, mmsi=710000001, name="NAVIO TESTE", t=T):
    """Envelope shaped like AISStream messages (MetaData uses lowercase latitude/longitude/time_utc)."""
    return {"MessageType": mtype, "Message": {mtype: body},
            "MetaData": {"MMSI": mmsi, "MMSI_String": str(mmsi), "ShipName": name + "    ", "latitude": body.get("Latitude"),
                         "longitude": body.get("Longitude"), "time_utc": t}}


def pos(lat=-23.98, lon=-46.30, sog=12.3, cog=45.0, hdg=44, nav=0, mmsi=710000001, t=T):
    return env("PositionReport", {"MessageID": 1, "UserID": mmsi, "Valid": True, "NavigationalStatus": nav, "Sog": sog,
                                  "Cog": cog, "TrueHeading": hdg, "Latitude": lat, "Longitude": lon, "Timestamp": 0}, mmsi, t=t)


STATIC = env("ShipStaticData", {"MessageID": 5, "UserID": 710000001, "Valid": True, "ImoNumber": 9876543,
                                "CallSign": "PPXY@@@", "Name": "NAVIO TESTE@@@@@", "Type": 70,
                                "Dimension": {"A": 150, "B": 40, "C": 16, "D": 16},
                                "Eta": {"Month": 10, "Day": 29, "Hour": 24, "Minute": 60}, "MaximumStaticDraught": 11.2,
                                "Destination": "BRSSZ SANTOS@@@"})


def reset():
    vessels._vessels.clear()
    vessels._trails.clear()
    vessels._views.clear()
    for k in ("messages", "positions", "statics", "invalid", "out_of_order", "dropped"):
        vessels._state[k] = 0
    vessels._state.update(last_error=None, key_problem=False)


class NormalizeTest(unittest.TestCase):
    def test_position_sentinels_become_none(self):
        r = aisstream.normalize(pos(sog=102.3, cog=360.0, hdg=511, nav=15), 0)
        self.assertEqual((r["kind"], r["class"], r["lat"], r["lon"]), ("position", "A", -23.98, -46.3))
        self.assertEqual((r["sog_kn"], r["cog"], r["heading"], r["nav_status"]), (None, None, None, None))
        self.assertEqual(r["t_source"], "feed")
        self.assertAlmostEqual(r["t"], 1793199600.123456, places=4)
        self.assertEqual(aisstream.normalize(pos(lat=91, lon=181), 0)["kind"], "invalid_position")
        self.assertEqual(aisstream.normalize(pos(lat=0, lon=0), 0)["kind"], "invalid_position")
        b = aisstream.normalize(env("StandardClassBPositionReport", {"UserID": 710000002, "Sog": 3.1, "Cog": 10.0,
                                                                     "TrueHeading": 511, "Latitude": -25.5, "Longitude": -48.5}, 710000002, t="bad"), 99.0)
        self.assertEqual((b["class"], b["nav_status"], b["t"], b["t_source"]), ("B", None, 99.0, "receipt"))

    def test_static_reports(self):
        s = aisstream.normalize(STATIC, 0)["static"]
        self.assertEqual((s["name"], s["callsign"], s["imo"], s["type"]), ("NAVIO TESTE", "PPXY", 9876543, 70))
        self.assertEqual((s["length"], s["beam"], s["draught"], s["destination"]), (190, 32, 11.2, "BRSSZ SANTOS"))
        self.assertEqual(s["eta"], {"month": 10, "day": 29, "hour": None, "minute": None})
        a = aisstream.normalize(env("StaticDataReport", {"UserID": 710000003, "PartNumber": False,
                                                         "ReportA": {"Valid": True, "Name": "VELEIRO@@"}, "ReportB": {"Valid": False}}, 710000003), 0)
        self.assertEqual(a["static"], {"class": "B", "name": "VELEIRO"})
        b = aisstream.normalize(env("StaticDataReport", {"UserID": 710000003, "PartNumber": True, "ReportA": {"Valid": False},
                                                         "ReportB": {"Valid": True, "ShipType": 37, "CallSign": "PU1234",
                                                                     "Dimension": {"A": 0, "B": 0, "C": 0, "D": 0}}}, 710000003), 0)
        self.assertEqual(b["static"], {"class": "B", "callsign": "PU1234", "type": 37})  # zero dimensions = unknown
        self.assertEqual(aisstream.subscription("k", [(-24.2, -46.55, -23.85, -46.05)])["BoundingBoxes"],
                         [[[-24.2, -46.55], [-23.85, -46.05]]])

    def test_lookups(self):
        self.assertEqual((vessels.flag_of(710000001), vessels.flag_of(636012345), vessels.flag_of(992710001)), ("Brazil", "Liberia", None))
        self.assertEqual([vessels.type_group(c) for c in (70, 84, 52, 60, 37, 0, None)],
                         ["cargo", "tanker", "tug", "passenger", "pleasure", None, None])


class CacheTest(unittest.TestCase):
    def setUp(self):
        reset()

    def feed(self, msg, now):
        vessels.ingest(json.dumps(msg).encode(), now)

    def test_merge_order_trails_and_read(self):
        t0 = 1793199600.0
        self.feed(STATIC, t0)                                       # static first, no position yet
        self.feed(pos(t="2026-10-28 15:00:00 +0000 UTC"), t0 + 1)
        self.feed(pos(lat=-23.97, t="2026-10-28 14:59:00 +0000 UTC"), t0 + 2)   # older observation
        self.feed(pos(lat=-23.97, t="2026-10-28 15:00:30 +0000 UTC"), t0 + 31)  # < 60 s later: no new trail point
        self.feed(pos(lat=-23.96, t="2026-10-28 15:01:10 +0000 UTC"), t0 + 71)
        self.feed(pos(lat=-23.96, t="2026-10-28 15:02:20 +0000 UTC"), t0 + 141)  # did not move: no trail point
        v = vessels._vessels[710000001]
        self.assertEqual((v["lat"], v["name"], v["imo"], v["flag"]), (-23.96, "NAVIO TESTE", 9876543, "Brazil"))
        self.assertEqual(vessels._state["out_of_order"], 1)
        self.assertEqual([p[1] for p in vessels._trails[710000001]], [-23.98, -23.96])
        vessels.ingest(b"{not json", t0)
        vessels.ingest(json.dumps({"error": "Api Key Is Not Valid"}).encode(), t0)
        self.assertEqual((vessels._state["invalid"], vessels._state["key_problem"]), (1, True))
        with mock.patch.object(vessels.secrets, "get", return_value="test-key"), \
                mock.patch.object(vessels, "_ensure_running"), mock.patch.object(vessels.time, "time", return_value=t0 + 150):
            r = vessels.vessels({"bbox": "SANTOS"})
            self.assertEqual(r["count"], 1)
            row = r["vessels"][0]
            self.assertEqual((row["mmsi"], row["type_group"], row["destination"], row["static"]), (710000001, "cargo", "BRSSZ SANTOS", True))
            self.assertEqual(row["age_s"], 10)                      # receipt at t0+141, observed 15:02:20
            self.assertTrue(r["subscribed"])
            self.assertEqual(vessels.vessels({"bbox": "PARANAGUA"})["count"], 0)
            d = vessels.vessel({}, "710000001")
            self.assertEqual(len(d["segments"]), 1)
            with self.assertRaises(LookupError):
                vessels.vessel({}, "710009999")

    def test_key_required_and_view_subscription(self):
        with mock.patch.object(vessels.secrets, "get", return_value=""):
            r = vessels.vessels({})
        self.assertTrue(r["key_required"])
        self.assertEqual(r["secret"], "AISSTREAM_API_KEY")
        vessels._note_view((-23.1, -43.4, -22.7, -43.0))              # Rio: outside every port box -> subscribed
        vessels._note_view((-24.1, -46.4, -23.9, -46.1))              # inside Santos: already covered
        vessels._note_view((-34.0, -55.0, 5.0, -30.0))               # whole coast: too large to subscribe
        boxes = vessels._desired_boxes()
        self.assertEqual(len(boxes), len(vessels.PORTS) + 1)
        self.assertEqual(boxes[-1], (-23.5, -43.5, -22.5, -43.0))

    def test_cache_is_bounded(self):
        with mock.patch.object(vessels, "MAX_VESSELS", 3):
            for i in range(5):
                self.feed(pos(mmsi=710000010 + i), 100.0 + i)
        self.assertEqual(sorted(vessels._vessels), [710000012, 710000013, 710000014])
        self.assertEqual(vessels._state["dropped"], 2)


# ------------------------------------------------------------------ WebSocket client

def server_frame(opcode, payload, fin=True, rsv1=False):
    n = len(payload)
    head = bytes([(0x80 if fin else 0) | (0x40 if rsv1 else 0) | opcode])
    head += bytes([n]) if n < 126 else bytes([126]) + struct.pack("!H", n) if n < 65536 else bytes([127]) + struct.pack("!Q", n)
    return head + payload


def decode_client_frame(b):
    """(opcode, unmasked payload) of one masked client frame."""
    op, n = b[0] & 0x0F, b[1] & 0x7F
    pos = 2
    if n == 126:
        n, pos = struct.unpack("!H", b[2:4])[0], 4
    key = b[pos:pos + 4]
    data = bytes(x ^ key[i % 4] for i, x in enumerate(b[pos + 4:pos + 4 + n]))
    assert b[1] & 0x80, "client frames must be masked"
    return op, data


class FakeSock:
    """Answers the upgrade request, then serves scripted chunks (None = a socket timeout)."""

    def __init__(self, chunks, deflate=True):
        self.chunks, self.deflate, self.sent, self.closed = list(chunks), deflate, [], False

    def settimeout(self, t):
        pass

    def sendall(self, b):
        if b.startswith(b"GET "):
            key = re.search(rb"Sec-WebSocket-Key: (\S+)", b).group(1).decode()
            accept = base64.b64encode(hashlib.sha1((key + aisstream._GUID).encode()).digest()).decode()
            ext = "Sec-WebSocket-Extensions: permessage-deflate; server_no_context_takeover\r\n" if self.deflate else ""
            resp = (f"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                    f"Sec-WebSocket-Accept: {accept}\r\n{ext}\r\n").encode()
            self.chunks.insert(0, resp)
        else:
            self.sent.append(b)

    def recv(self, n):
        if not self.chunks:
            return b""
        c = self.chunks.pop(0)
        if c is None:
            raise socket.timeout("timed out")
        if len(c) > n:
            self.chunks.insert(0, c[n:])
            c = c[:n]
        return c

    def close(self):
        self.closed = True


def deflate(msg: bytes) -> bytes:
    c = zlib.compressobj(wbits=-15)
    out = c.compress(msg) + c.flush(zlib.Z_SYNC_FLUSH)
    assert out.endswith(b"\x00\x00\xff\xff")
    return out[:-4]


class WebSocketTest(unittest.TestCase):
    def connect(self, chunks, **kw):
        fake = FakeSock(chunks, **kw)
        with mock.patch.object(aisstream.socket, "create_connection", return_value=fake):
            ws = aisstream.WebSocket("ws://stream.example.test/v0/stream").connect()
        return ws, fake

    def test_frames_fragments_ping_deflate_close(self):
        big = json.dumps(pos()).encode() * 3
        first = server_frame(1, b'{"a":1}')
        rest = (server_frame(9, b"hi") +                                              # ping between data frames
                server_frame(1, b'{"part":', fin=False) + server_frame(0, b'1}') +    # fragmented message
                server_frame(2, deflate(big), rsv1=True) +                            # compressed binary message
                server_frame(8, struct.pack("!H", 1008) + b"policy"))
        # a socket timeout in the middle of a frame, then 7-byte reads: partial frames must survive both
        pieces = [first[:3], None, first[3:]] + [rest[i:i + 7] for i in range(0, len(rest), 7)]
        ws, fake = self.connect(pieces)
        self.assertTrue(ws.compressed)
        with self.assertRaises(socket.timeout):
            ws.recv()
        self.assertEqual(ws.recv(), (1, b'{"a":1}'))
        self.assertEqual(ws.recv(), (1, b'{"part":1}'))
        self.assertEqual(decode_client_frame(fake.sent[0]), (0xA, b"hi"))       # pong echoes the ping payload
        self.assertEqual(ws.recv(), (2, big))
        with self.assertRaises(aisstream.WebSocketClosed) as cm:
            ws.recv()
        self.assertEqual((cm.exception.code, cm.exception.reason), (1008, "policy"))
        self.assertTrue(fake.closed)

    def test_send_is_masked_and_handshake_checked(self):
        ws, fake = self.connect([], deflate=False)
        self.assertFalse(ws.compressed)
        sub = json.dumps(aisstream.subscription("k", [(-1, -2, 1, 2)]))
        ws.send_text(sub)
        self.assertEqual(decode_client_frame(fake.sent[0]), (1, sub.encode()))
        bad = FakeSock([])
        bad.sendall = lambda b: bad.chunks.insert(0, b"HTTP/1.1 401 Unauthorized\r\n\r\n") if b.startswith(b"GET") else None
        with mock.patch.object(aisstream.socket, "create_connection", return_value=bad):
            with self.assertRaises(aisstream.WebSocketClosed) as cm:
                aisstream.WebSocket("ws://stream.example.test/").connect()
        self.assertEqual(cm.exception.code, 401)
        self.assertTrue(bad.closed)

    def test_oversized_message_is_refused(self):
        ws, _ = self.connect([server_frame(1, b"x" * 300)])
        ws.max_message = 100
        with self.assertRaises(aisstream.WebSocketClosed) as cm:
            ws.recv()
        self.assertEqual(cm.exception.code, 1009)


if __name__ == "__main__":
    unittest.main()
