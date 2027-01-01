"""DLNA 客厅投屏后端测试（server/relay/dlna.py）：SSRF、SSDP、XXE、HMAC 媒体代理、SOAP 与鉴权。"""

from __future__ import annotations

import hashlib
import io
import json
import sys
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from server.relay import dlna


DEVICE_XML = b"""<?xml version="1.0" encoding="utf-8"?>
<root xmlns="urn:schemas-upnp-org:device-1-0">
  <device>
    <friendlyName>Living Room TV</friendlyName>
    <manufacturer>AcmeTV</manufacturer>
    <modelName>X100</modelName>
    <UDN>uuid:12345678-1234-1234-1234-1234567890ab</UDN>
    <serviceList>
      <service>
        <serviceType>urn:schemas-upnp-org:service:AVTransport:1</serviceType>
        <controlURL>/upnp/control/AVTransport1</controlURL>
      </service>
      <service>
        <serviceType>urn:schemas-upnp-org:service:RenderingControl:1</serviceType>
        <controlURL>/upnp/control/RenderingControl1</controlURL>
      </service>
    </serviceList>
  </device>
</root>
"""

POS_XML = b"""<?xml version="1.0" encoding="utf-8"?>
<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/">
  <s:Body>
    <u:GetPositionInfoResponse xmlns:u="urn:schemas-upnp-org:service:AVTransport:1">
      <TrackDuration>01:23:45</TrackDuration>
      <RelTime>00:12:34</RelTime>
    </u:GetPositionInfoResponse>
  </s:Body>
</s:Envelope>
"""

TRANS_XML = b"""<?xml version="1.0" encoding="utf-8"?>
<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/">
  <s:Body>
    <u:GetTransportInfoResponse xmlns:u="urn:schemas-upnp-org:service:AVTransport:1">
      <CurrentTransportState>PLAYING</CurrentTransportState>
    </u:GetTransportInfoResponse>
  </s:Body>
</s:Envelope>
"""


class FakeClock:
    def __init__(self, t: float = 1760000000.0):
        self.t = t

    def __call__(self) -> float:
        return self.t


class FakeLibrary:
    def __init__(self, items: dict[str, dict]):
        self.items = items
        self.served: list[str] = []

    def item(self, iid: str):
        return self.items.get(iid)

    def serve_file(self, handler, iid: str) -> None:
        self.served.append(iid)
        handler._send(200, b"video-bytes", "video/mp4")


class FakeHandler:
    def __init__(self, ip="192.168.1.50", caller=None, query=None, body=None, headers=None):
        self._client_ip = ip
        self._fake_caller = caller
        self._fake_query = query or {}
        raw = json.dumps(body).encode("utf-8") if isinstance(body, (dict, list)) else (body or b"")
        self.rfile = io.BytesIO(raw)
        self.headers = dict(headers or {})
        if raw and "Content-Length" not in self.headers:
            self.headers["Content-Length"] = str(len(raw))
        self.status = None
        self.payload = None
        self.raw_body = None
        self.content_type = None
        self.not_found = False

    def _ip(self):
        return self._client_ip

    def _caller(self):
        return self._fake_caller

    def _query(self):
        return self._fake_query

    def _json(self, data, code=200, headers=None):
        self.status = code
        self.payload = data

    def _send(self, code, data, content_type, headers=None):
        self.status = code
        self.raw_body = data
        self.content_type = content_type

    def _not_found(self):
        self.status = 404
        self.not_found = True


def _make_relay(selfhost=True, accounts=True, public_url="http://192.168.1.10:8080", library=None, clock=None):
    return SimpleNamespace(
        selfhost=object() if selfhost else None,
        accounts=object() if accounts else None,
        key="test-relay-secret-key",
        public_url=public_url,
        library=library,
        clock=clock or FakeClock(),
        dlna=None,
    )


class SsrfAndParsingTests(unittest.TestCase):
    def test_is_lan_device_url(self):
        allowed = [
            "http://10.0.0.1/desc.xml",
            "http://10.255.255.254:49152/description.xml",
            "http://172.16.0.1:80/a",
            "http://172.31.255.254:1900/b",
            "http://192.168.0.1/xml",
            "http://192.168.1.88:8200/rootDesc.xml",
        ]
        for url in allowed:
            self.assertTrue(dlna._is_lan_device_url(url), f"expected allow: {url}")

        blocked = [
            "",
            "http://127.0.0.1/desc.xml",
            "http://127.1.2.3:8080/desc.xml",
            "http://169.254.169.254/latest/meta-data/",
            "http://169.254.1.1/desc.xml",
            "http://8.8.8.8/desc.xml",
            "http://172.15.0.1/desc.xml",
            "http://172.32.0.1/desc.xml",
            "http://0.0.0.0/desc.xml",
            "http://224.0.0.1/desc.xml",
            "http://239.255.255.250:1900/desc.xml",
            "http://[::1]/desc.xml",
            "http://[fe80::1]/desc.xml",
            "http://[fc00::1]/desc.xml",
            "http://localhost/desc.xml",
            "http://tv.local/desc.xml",
            "http://example.com/desc.xml",
            "https://192.168.1.5/desc.xml",
            "file:///etc/passwd",
            "ftp://192.168.1.5/desc.xml",
            "http://user:pass@192.168.1.5/desc.xml",
            "http://192.168.1.5@8.8.8.8/desc.xml",
            "http://192.168.1.5/desc.xml\r\nX-Inject: 1",
            "http://192.168.1.5:99999/desc.xml",
        ]
        for url in blocked:
            self.assertFalse(dlna._is_lan_device_url(url), f"expected block: {url}")

    def test_parse_ssdp_locations_dedupes_and_filters(self):
        packets = [
            b"HTTP/1.1 200 OK\r\nLOCATION: http://192.168.1.20:49152/desc.xml\r\nST: upnp:rootdevice\r\n\r\n",
            b"HTTP/1.1 200 OK\r\nlocation: http://192.168.1.20:49152/desc.xml\r\n\r\n",
            b"HTTP/1.1 200 OK\r\nLocation: http://169.254.169.254/latest/meta-data/\r\n\r\n",
            b"HTTP/1.1 200 OK\r\nLOCATION: http://127.0.0.1:8080/internal.xml\r\n\r\n",
            b"HTTP/1.1 200 OK\r\nLOCATION: http://evil.example.com/x.xml\r\n\r\n",
            b"HTTP/1.1 200 OK\r\nLocation: http://10.0.0.5:1400/xml/device.xml\r\n\r\n",
        ]
        self.assertEqual(
            dlna.parse_ssdp_locations(packets),
            [
                "http://192.168.1.20:49152/desc.xml",
                "http://10.0.0.5:1400/xml/device.xml",
            ],
        )

    def test_parse_device_xml_valid_and_security(self):
        loc = "http://192.168.1.20:49152/desc.xml"
        dev = dlna.parse_device_xml(DEVICE_XML, loc)
        self.assertIsNotNone(dev)
        expected_id = hashlib.sha1(f"uuid:12345678-1234-1234-1234-1234567890ab|{loc}".encode()).hexdigest()[:12]
        self.assertEqual(dev["id"], expected_id)
        self.assertEqual(dev["name"], "Living Room TV")
        self.assertEqual(dev["manufacturer"], "AcmeTV")
        self.assertEqual(dev["model"], "X100")
        self.assertEqual(dev["location"], loc)
        self.assertEqual(dev["av_transport"], "http://192.168.1.20:49152/upnp/control/AVTransport1")
        self.assertEqual(dev["rendering_control"], "http://192.168.1.20:49152/upnp/control/RenderingControl1")

        # XXE DOCTYPE / ENTITY rejection (UTF-8 and UTF-16 null-byte form)
        xxe = b'<?xml version="1.0"?><!DOCTYPE foo [<!ENTITY xxe SYSTEM "file:///etc/passwd">]><root/>'
        self.assertIsNone(dlna.parse_device_xml(xxe, loc))
        xxe_utf16 = xxe.decode("ascii").encode("utf-16-le")
        self.assertIsNone(dlna.parse_device_xml(xxe_utf16, loc))

        # Billion laughs rejection
        laughs = b'<!DOCTYPE lolz [<!ENTITY lol "lol">]><root>&lol;</root>'
        self.assertIsNone(dlna.parse_device_xml(laughs, loc))

        # Size limit (> 256 KB)
        oversized = b"<root>" + (b"a" * (dlna.MAX_DEVICE_XML_BYTES + 1)) + b"</root>"
        self.assertIsNone(dlna.parse_device_xml(oversized, loc))

        # Non-LAN location
        self.assertIsNone(dlna.parse_device_xml(DEVICE_XML, "http://8.8.8.8/desc.xml"))

        # Cross-host controlURL rejected
        cross_host = DEVICE_XML.replace(b"/upnp/control/AVTransport1", b"http://192.168.1.99/evil")
        self.assertIsNone(dlna.parse_device_xml(cross_host, loc))

        # Loopback controlURL rejected
        loopback_ctrl = DEVICE_XML.replace(b"/upnp/control/RenderingControl1", b"http://127.0.0.1/evil")
        dev2 = dlna.parse_device_xml(loopback_ctrl, loc)
        self.assertIsNotNone(dev2)
        self.assertEqual(dev2["rendering_control"], "")


class SoapAndTokenTests(unittest.TestCase):
    def test_didl_lite_and_soap_escape(self):
        didl = dlna.build_didl_lite('A & B <"Test">', "http://192.168.1.10:8080/v?a=1&b=2", "video/mp4")
        self.assertIn("&amp;", didl)
        self.assertIn("&lt;&quot;Test&quot;&gt;", didl)
        self.assertIn("a=1&amp;b=2", didl)
        root = ET.fromstring(didl)
        self.assertEqual(root.find(".//{http://purl.org/dc/elements/1.1/}title").text, 'A & B <"Test">')

        env = dlna.build_soap_envelope(
            dlna.AV_TRANSPORT_DEFAULT, "SetAVTransportURI", "<InstanceID>0</InstanceID>"
        )
        ET.fromstring(env)

    def test_rel_time_and_parsers(self):
        self.assertEqual(dlna.format_rel_time(0), "00:00:00")
        self.assertEqual(dlna.format_rel_time(-5), "00:00:00")
        self.assertEqual(dlna.format_rel_time(3661.9), "01:01:01")
        self.assertEqual(dlna.format_rel_time(float("nan")), "00:00:00")

        self.assertEqual(dlna.parse_rel_time("01:23:45"), 5025.0)
        self.assertEqual(dlna.parse_rel_time("0:01:02.500"), 62.5)
        self.assertEqual(dlna.parse_rel_time("05:10"), 310.0)
        self.assertEqual(dlna.parse_rel_time("NOT_IMPLEMENTED"), 0.0)
        self.assertEqual(dlna.parse_rel_time(""), 0.0)

        self.assertEqual(dlna.parse_position_info(POS_XML), {"position": 754.0, "duration": 5025.0})
        self.assertEqual(dlna.parse_transport_info(TRANS_XML), "PLAYING")

        xxe = b'<!DOCTYPE a [<!ENTITY b "c">]><RelTime>&b;</RelTime>'
        self.assertEqual(dlna.parse_position_info(xxe), {"position": 0.0, "duration": 0.0})
        self.assertEqual(dlna.parse_transport_info(xxe), "UNKNOWN")

    def test_media_token_sign_verify_expire_tamper(self):
        secret = dlna.derive_secret("relay-key-123")
        tok = dlna.sign_media_token(secret, "library", "0123456789abcdef", exp=1000)
        self.assertEqual(dlna.verify_media_token(secret, tok, now=999), ("library", "0123456789abcdef"))
        self.assertIsNone(dlna.verify_media_token(secret, tok, now=1000))
        self.assertIsNone(dlna.verify_media_token(secret, tok, now=1001))
        self.assertIsNone(dlna.verify_media_token(b"other-secret", tok, now=500))
        payload, sig = tok.split(".")
        self.assertIsNone(dlna.verify_media_token(secret, f"{payload}x.{sig}", now=500))
        self.assertIsNone(dlna.verify_media_token(secret, f"{payload}.{sig[:-1]}A", now=500))
        self.assertIsNone(dlna.verify_media_token(secret, "not-a-valid-token", now=500))

    def test_discover_direct_opener_mocked(self):
        loc = "http://192.168.1.20:49152/desc.xml"
        raw_pkt = f"HTTP/1.1 200 OK\r\nLOCATION: {loc}\r\n\r\n".encode("ascii")
        with mock.patch.object(dlna, "_ssdp_msearch", return_value=[raw_pkt]), \
             mock.patch.object(dlna, "_fetch_device_xml", return_value=DEVICE_XML):
            found = dlna.discover(timeout_s=0.1)
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]["name"], "Living Room TV")


class RouteTests(unittest.TestCase):
    def setUp(self):
        self.clock = FakeClock(1760000000.0)
        self.lib_id = "0123456789abcdef"
        self.library = FakeLibrary({self.lib_id: {"id": self.lib_id, "title": "演示电影", "ext": ".mp4"}})
        self.relay = _make_relay(library=self.library, clock=self.clock)
        self.dev = dlna.parse_device_xml(DEVICE_XML, "http://192.168.1.20:49152/desc.xml")
        self.soap_calls: list[tuple[str, str, str, str]] = []

        def fake_soap(url, svc, action, args_xml):
            self.soap_calls.append((url, svc, action, args_xml))
            if action == "GetPositionInfo":
                return POS_XML
            if action == "GetTransportInfo":
                return TRANS_XML
            return b"<ok/>"

        self.relay.dlna = dlna.DlnaService(
            self.relay,
            dlna.derive_secret(self.relay.key),
            clock=self.clock,
            scanner=lambda: [self.dev],
            soap_caller=fake_soap,
        )
        self.user = SimpleNamespace(guest=False, user=1)
        self.guest = SimpleNamespace(guest=True, user=None)

    def test_attach_disabled_outside_selfhost_accounts(self):
        self.assertIsNone(dlna.attach(_make_relay(selfhost=False, accounts=True)))
        self.assertIsNone(dlna.attach(_make_relay(selfhost=True, accounts=False)))
        self.assertIsNotNone(dlna.attach(_make_relay(selfhost=True, accounts=True)))

    def test_auth_404_for_cloud_guest_and_unauthenticated(self):
        for path, fn in (
            ("/api/dlna/devices", dlna.get),
            ("/api/dlna/status", dlna.get),
        ):
            for caller in (None, self.guest):
                h = FakeHandler(caller=caller)
                self.assertTrue(fn(h, self.relay, path))
                self.assertEqual(h.status, 404)

        for path in ("/api/dlna/cast", "/api/dlna/control"):
            for caller in (None, self.guest):
                h = FakeHandler(caller=caller, body={"device_id": self.dev["id"]})
                self.assertTrue(dlna.post(h, self.relay, path))
                self.assertEqual(h.status, 404)

        # Cloud (relay.dlna is None)
        cloud_relay = _make_relay(selfhost=False, accounts=False)
        h = FakeHandler(caller=self.user)
        self.assertTrue(dlna.get(h, cloud_relay, "/api/dlna/devices"))
        self.assertEqual(h.status, 404)

    def test_devices_scan_and_cache(self):
        h0 = FakeHandler(caller=self.user)
        self.assertTrue(dlna.get(h0, self.relay, "/api/dlna/devices"))
        self.assertEqual(h0.payload, {"ok": True, "devices": [], "scanning": False})

        h1 = FakeHandler(caller=self.user, query={"scan": "1"})
        self.assertTrue(dlna.get(h1, self.relay, "/api/dlna/devices"))
        self.assertEqual(h1.status, 200)
        self.assertTrue(h1.payload["ok"])
        self.assertFalse(h1.payload["scanning"])
        self.assertEqual(len(h1.payload["devices"]), 1)
        self.assertEqual(h1.payload["devices"][0]["id"], self.dev["id"])

    def test_cast_library_direct_and_cnplat_rejection(self):
        self.relay.dlna.list_devices(scan=True)

        # Encrypted CN platform friendly rejection
        for site, kind in (("qq", "cnplat"), ("youku", ""), ("iqiyi", ""), ("mgtv", "")):
            h = FakeHandler(caller=self.user, body={
                "device_id": self.dev["id"],
                "item": {"kind": kind, "site": site, "title": "VIP"},
            })
            self.assertTrue(dlna.post(h, self.relay, "/api/dlna/cast"))
            self.assertEqual(h.status, 400)
            self.assertFalse(h.payload["ok"])
            self.assertIn("AirPlay", h.payload["error"])

        # Library cast -> generates signed LAN proxy URL
        h_lib = FakeHandler(caller=self.user, body={
            "device_id": self.dev["id"],
            "item": {"kind": "library", "id": self.lib_id, "title": "演示电影"},
        })
        self.assertTrue(dlna.post(h_lib, self.relay, "/api/dlna/cast"))
        self.assertEqual(h_lib.status, 200)
        self.assertEqual(h_lib.payload, {"ok": True, "device_name": "Living Room TV", "title": "演示电影"})
        self.assertEqual([c[2] for c in self.soap_calls], ["SetAVTransportURI", "Play"])
        self.assertIn("/tv/api/dlna/media/", self.soap_calls[0][3])

        # Direct URL cast
        self.soap_calls.clear()
        h_dir = FakeHandler(caller=self.user, body={
            "device_id": self.dev["id"],
            "url": "https://cdn.example.com/movie.mp4?a=1&b=2",
            "title": "外链电影 <HD>",
        })
        self.assertTrue(dlna.post(h_dir, self.relay, "/api/dlna/cast"))
        self.assertEqual(h_dir.status, 200)
        self.assertIn("a=1&amp;b=2", self.soap_calls[0][3])
        self.assertIn("&amp;lt;HD&amp;gt;", self.soap_calls[0][3])
        # Round-trip parse SOAP envelope -> CurrentURIMetaData -> DIDL-Lite dc:title
        env = dlna.build_soap_envelope(
            dlna.AV_TRANSPORT_DEFAULT, "SetAVTransportURI", self.soap_calls[0][3]
        )
        soap_root = ET.fromstring(env)
        meta = soap_root.find(".//CurrentURIMetaData").text
        didl_root = ET.fromstring(meta)
        self.assertEqual(
            didl_root.find(".//{http://purl.org/dc/elements/1.1/}title").text,
            "外链电影 <HD>",
        )

        # Reject loopback/metadata direct URL
        for bad_url in ("http://127.0.0.1:8080/secret", "http://169.254.169.254/latest/meta-data/"):
            h_bad = FakeHandler(caller=self.user, body={"device_id": self.dev["id"], "url": bad_url})
            self.assertTrue(dlna.post(h_bad, self.relay, "/api/dlna/cast"))
            self.assertEqual(h_bad.status, 400)

    def test_media_proxy_lan_gate_and_token_validation(self):
        tok = dlna.sign_media_token(
            self.relay.dlna.secret, "library", self.lib_id, exp=int(self.clock()) + 3600
        )

        # Public IP rejected even with valid token
        h_pub = FakeHandler(ip="8.8.8.8", caller=None)
        self.assertTrue(dlna.media(h_pub, self.relay, f"/api/dlna/media/{tok}"))
        self.assertEqual(h_pub.status, 404)
        self.assertEqual(self.library.served, [])

        # Invalid token rejected on LAN IP
        h_bad = FakeHandler(ip="192.168.1.50", caller=None)
        self.assertTrue(dlna.media(h_bad, self.relay, "/api/dlna/media/bad.token"))
        self.assertEqual(h_bad.status, 404)

        # Valid token on LAN IP succeeds without cookie/caller
        h_ok = FakeHandler(ip="192.168.1.50", caller=None)
        self.assertTrue(dlna.media(h_ok, self.relay, f"/api/dlna/media/{tok}"))
        self.assertEqual(h_ok.status, 200)
        self.assertEqual(self.library.served, [self.lib_id])

        # Public tunnel header blocks LAN IP access
        h_tunnel = FakeHandler(ip="192.168.1.50", caller=None)
        h_tunnel._is_public_tunnel = lambda: True
        self.assertTrue(dlna.media(h_tunnel, self.relay, f"/api/dlna/media/{tok}"))
        self.assertEqual(h_tunnel.status, 404)

        # Expired token rejected
        self.clock.t += 4000
        h_exp = FakeHandler(ip="192.168.1.50", caller=None)
        self.assertTrue(dlna.media(h_exp, self.relay, f"/api/dlna/media/{tok}"))
        self.assertEqual(h_exp.status, 404)

    def test_control_and_status(self):
        self.relay.dlna.list_devices(scan=True)
        for body, expected_action, expected_fragment in (
            ({"device_id": self.dev["id"], "action": "play"}, "Play", "<Speed>1</Speed>"),
            ({"device_id": self.dev["id"], "action": "pause"}, "Pause", "<InstanceID>0</InstanceID>"),
            ({"device_id": self.dev["id"], "action": "stop"}, "Stop", "<InstanceID>0</InstanceID>"),
            ({"device_id": self.dev["id"], "action": "seek", "position": 125}, "Seek", "<Target>00:02:05</Target>"),
            ({"device_id": self.dev["id"], "action": "volume", "volume": 150}, "SetVolume", "<DesiredVolume>100</DesiredVolume>"),
            ({"device_id": self.dev["id"], "action": "volume", "volume": -20}, "SetVolume", "<DesiredVolume>0</DesiredVolume>"),
        ):
            self.soap_calls.clear()
            h = FakeHandler(caller=self.user, body=body)
            self.assertTrue(dlna.post(h, self.relay, "/api/dlna/control"))
            self.assertEqual(h.status, 200)
            self.assertEqual(h.payload, {"ok": True})
            self.assertEqual(self.soap_calls[0][2], expected_action)
            self.assertIn(expected_fragment, self.soap_calls[0][3])

        h_st = FakeHandler(caller=self.user, query={"device_id": self.dev["id"]})
        self.assertTrue(dlna.get(h_st, self.relay, "/api/dlna/status"))
        self.assertEqual(h_st.status, 200)
        self.assertEqual(h_st.payload, {"ok": True, "state": "PLAYING", "position": 754.0, "duration": 5025.0})

        h_unknown = FakeHandler(caller=self.user, query={"device_id": "000000000000"})
        self.assertTrue(dlna.get(h_unknown, self.relay, "/api/dlna/status"))
        self.assertEqual(h_unknown.status, 404)


class WebWiringTests(unittest.TestCase):
    def test_web_routes_via_relay_harness(self):
        from test_relay_bililogin import RelayHarness

        class _Harness(RelayHarness):
            selfhost = True

            def runTest(self):
                pass

        h = _Harness()
        h.setUp()
        try:
            dev = dlna.parse_device_xml(DEVICE_XML, "http://192.168.1.20:49152/desc.xml")
            h.relay.dlna._scanner = lambda: [dev]

            # Unauthenticated request -> 404
            status, _ = h.request("GET", "/tv/api/dlna/devices")
            self.assertEqual(status, 404)

            # Guest request -> 404
            h.accounts.register_device("aaaaaaaaaaa1", "xingzhi-cube-154", "s" * 43)
            guest_token = h.accounts.new_session(None, "guest", device_id="aaaaaaaaaaa1")
            h.tokens[-999] = guest_token
            status, _ = h.request("GET", "/tv/api/dlna/devices", user=-999)
            self.assertEqual(status, 404)

            # Admin scan -> 200 with device
            status, res = h.request("GET", "/tv/api/dlna/devices?scan=1", user=h.admin)
            self.assertEqual(status, 200)
            self.assertTrue(res["ok"])
            self.assertEqual(len(res["devices"]), 1)

            # Media proxy works BEFORE cookie auth when token is valid & LAN IP
            lib_id = "0123456789abcdef"
            h.relay.library = FakeLibrary({lib_id: {"id": lib_id, "title": "测试", "ext": ".mp4"}})
            tok = dlna.sign_media_token(
                h.relay.dlna.secret, "library", lib_id, exp=int(h.relay.clock()) + 3600
            )
            status, raw = h.request("GET", f"/tv/api/dlna/media/{tok}")
            self.assertEqual(status, 200)
            self.assertEqual(h.relay.library.served, [lib_id])

            # Media proxy rejects tampered token
            status, _ = h.request("GET", "/tv/api/dlna/media/invalid.token")
            self.assertEqual(status, 404)

            # POST /api/dlna/cast cnplat friendly rejection
            status, res = h.request("POST", "/tv/api/dlna/cast", {
                "device_id": dev["id"],
                "item": {"kind": "cnplat", "site": "qq", "title": "VIP"},
            }, user=h.admin)
            self.assertEqual(status, 400)
            self.assertIn("AirPlay", res["error"])
        finally:
            h.tearDown()


if __name__ == "__main__":
    unittest.main()
