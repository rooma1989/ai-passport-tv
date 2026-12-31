"""Tests for Milestone 3 localdrop temporary file streaming (server/relay/localdrop.py + web.py)."""

from __future__ import annotations

import http.client
import json
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from server.relay import localdrop, setup, web  # noqa: E402
from server.relay.state import State  # noqa: E402
from server.tenancy.accounts import Accounts  # noqa: E402
from test_relay_web import KEY, FakeClient, FakeYouTube  # noqa: E402


class _FakeHeaders:
    def __init__(self, pairs):
        self._pairs = list(pairs)

    def get_all(self, name):
        target = name.lower()
        return [v for k, v in self._pairs if k.lower() == target]

    def get(self, name, default=None):
        vals = self.get_all(name)
        return vals[0] if vals else default


class LocalDropUnitTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.now = 1_700_000_000.0
        self.store = localdrop.LocalDropStore(clock=lambda: self.now)

    def tearDown(self):
        self.tmp.cleanup()

    def _make_file(self, name: str, content: bytes = b"0123456789" * 10) -> Path:
        p = self.root / name
        p.write_bytes(content)
        return p

    def test_register_allowed_extensions(self):
        cases = [
            ("clip.mp4", "video/mp4"),
            ("movie.mkv", "video/x-matroska"),
            ("live.m3u8", "application/vnd.apple.mpegurl"),
            ("CLIP.MOV", "video/quicktime"),
            ("alt.m4v", "video/mp4"),
            ("web.webm", "video/webm"),
        ]
        for filename, expected_mime in cases:
            path = self._make_file(filename, b"abc123")
            info = self.store.register(str(path))
            self.assertEqual(info["name"], filename)
            self.assertEqual(info["size"], 6)
            self.assertEqual(info["mime"], expected_mime)
            self.assertEqual(info["url"], f"/tv/api/local/stream/{info['token']}")
            self.assertEqual(info["expires_at"], self.now + localdrop.TTL_SECONDS)
            got = self.store.get(info["token"])
            self.assertIsNotNone(got)
            assert got is not None
            self.assertEqual(got["path"], os.path.realpath(path))

    def test_register_rejects_invalid_inputs(self):
        txt = self._make_file("notes.txt", b"hello")
        sub = self.root / "folder.mp4"
        sub.mkdir()
        broken = self.root / "broken.mp4"
        broken.symlink_to(self.root / "does-not-exist.mp4")

        for bad in (
            None,
            123,
            "",
            "   ",
            f"{self.root / 'clip.mp4'}\x00.txt",
            str(self.root / "missing.mp4"),
            str(sub),
            str(broken),
            str(txt),
        ):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError) as ctx:
                    self.store.register(bad)  # type: ignore[arg-type]
                self.assertNotIn(str(self.root), str(ctx.exception))

    def test_fifo_eviction_at_max_entries(self):
        tokens = []
        for i in range(localdrop.MAX_ENTRIES + 3):
            p = self._make_file(f"v{i:02d}.mp4", b"x")
            info = self.store.register(str(p))
            tokens.append(info["token"])

        for tok in tokens[:3]:
            self.assertIsNone(self.store.get(tok))
        for tok in tokens[3:]:
            self.assertIsNotNone(self.store.get(tok))

    def test_ttl_expiry_with_injected_clock(self):
        p = self._make_file("ttl.mp4", b"data")
        info = self.store.register(str(p))
        self.now += localdrop.TTL_SECONDS - 1
        self.assertIsNotNone(self.store.get(info["token"]))
        self.now += 1
        self.assertIsNone(self.store.get(info["token"]))

    def test_get_returns_none_when_file_deleted(self):
        p = self._make_file("ephemeral.mp4", b"data")
        info = self.store.register(str(p))
        p.unlink()
        self.assertIsNone(self.store.get(info["token"]))

    def test_is_loopback_request(self):
        def req(ip, headers=None):
            return SimpleNamespace(client_address=(ip, 12345), headers=headers or {})

        self.assertTrue(localdrop.is_loopback_request(req("127.0.0.1")))
        self.assertTrue(localdrop.is_loopback_request(req("::1")))
        self.assertTrue(localdrop.is_loopback_request(req("::ffff:127.0.0.1")))
        self.assertTrue(localdrop.is_loopback_request(req("127.0.0.1", {"X-Forwarded-For": "   "})))

        self.assertFalse(localdrop.is_loopback_request(req("192.168.1.5")))
        self.assertFalse(localdrop.is_loopback_request(req("::ffff:192.168.1.5")))
        self.assertFalse(localdrop.is_loopback_request(req("127.0.0.1", {"X-Forwarded-For": "1.2.3.4"})))
        self.assertFalse(localdrop.is_loopback_request(req("127.0.0.1", {"x-forwarded-for": "1.2.3.4"})))
        self.assertFalse(localdrop.is_loopback_request(req("127.0.0.1", {"X-Real-IP": "10.0.0.2"})))
        self.assertFalse(
            localdrop.is_loopback_request(
                req("127.0.0.1", _FakeHeaders([("X-Forwarded-For", ""), ("X-Forwarded-For", "9.9.9.9")]))
            )
        )
        self.assertTrue(localdrop.is_loopback_request(req("127.0.0.1", {"X-Front-Local": "1", "X-Real-IP": "127.0.0.1"})))
        self.assertFalse(localdrop.is_loopback_request(req("127.0.0.1", {"X-Front-Local": "1", "X-Real-IP": "192.168.1.9"})))
        self.assertFalse(localdrop.is_loopback_request(req("127.0.0.1", {"X-Front-Local": "1", "X-Forwarded-For": "1.2.3.4"})))
        self.assertFalse(localdrop.is_loopback_request(req("192.168.1.5", {"X-Front-Local": "1", "X-Real-IP": "127.0.0.1"})))
        self.assertFalse(localdrop.is_loopback_request(req("not-an-ip")))


class LocalDropHttpTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.accounts = Accounts(self.root / "tv.db")
        self.admin_id = self.accounts.create_user("管理员", "admin")
        self.user_id = self.accounts.create_user("普通用户", "user")
        self.admin_cookie = "tvs=" + self.accounts.new_session(self.admin_id, "pc")
        self.user_cookie = "tvs=" + self.accounts.new_session(self.user_id, "pc")
        main = self.root / "channels.txt"
        main.write_text("ch000 | CCTV1 | https://x/1.m3u8\n", encoding="utf-8")
        self.relay = web.Relay(
            None,
            FakeClient(),
            None,
            "/opt/ff",
            KEY,
            youtube=FakeYouTube(),
            main_channels=main,
            accounts=self.accounts,
            devices_dir=self.root / "devices",
            log=lambda _m: None,
            selfhost=setup.SelfHost(),
        )
        streams, self.manage = web.make_servers(self.relay, 0, 0)
        streams.server_close()
        self.port = self.manage.server_address[1]
        threading.Thread(target=self.manage.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()

        self.payload = bytes(range(256)) * 300  # 76800 bytes (> 64 KB chunk)
        self.video = self.root / "sample.mp4"
        self.video.write_bytes(self.payload)

    def tearDown(self):
        self.manage.shutdown()
        self.manage.server_close()
        if self.relay.watch is not None:
            self.relay.watch.stop_all()
        if self.relay.ytvod is not None:
            self.relay.ytvod.close()
        self.accounts.close()
        self.tmp.cleanup()

    def _req(self, method: str, path: str, body: dict | None = None, headers: dict | None = None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        hdrs = dict(headers or {})
        raw = None
        if body is not None:
            raw = json.dumps(body).encode("utf-8")
            hdrs.setdefault("Content-Type", "application/json")
            hdrs["Content-Length"] = str(len(raw))
        try:
            conn.request(method, path, body=raw, headers=hdrs)
            resp = conn.getresponse()
            data = resp.read()
            return resp.status, dict(resp.getheaders()), data
        finally:
            conn.close()

    def _open_file(self, path: str | None, cookie: str | None = None, extra_headers: dict | None = None):
        hdrs = {}
        if cookie is not None:
            hdrs["Cookie"] = cookie
        if extra_headers:
            hdrs.update(extra_headers)
        return self._req("POST", "/api/local/open-file", {"path": path}, headers=hdrs)

    def test_open_file_auth_and_proxy_guards(self):
        # X-Forwarded-For rejected with 403 JSON even without auth or with admin cookie.
        status, _, data = self._open_file(
            str(self.video), cookie=self.admin_cookie, extra_headers={"X-Forwarded-For": "203.0.113.10"}
        )
        self.assertEqual(status, 403)
        self.assertEqual(json.loads(data.decode("utf-8")), {"ok": False, "error": "仅限本机访问"})

        status, _, data = self._open_file(
            str(self.video), cookie=self.admin_cookie, extra_headers={"X-Real-IP": "192.168.1.9"}
        )
        self.assertEqual(status, 403)

        # Unauthenticated and non-admin callers get 404.
        status, _, _ = self._open_file(str(self.video), cookie=None)
        self.assertEqual(status, 404)
        status, _, _ = self._open_file(str(self.video), cookie=self.user_cookie)
        self.assertEqual(status, 404)

        # Invalid extension returns 400 JSON without leaking full path.
        txt = self.root / "secret.txt"
        txt.write_text("nope", encoding="utf-8")
        status, _, data = self._open_file(str(txt), cookie=self.admin_cookie)
        self.assertEqual(status, 400)
        parsed = json.loads(data.decode("utf-8"))
        self.assertFalse(parsed["ok"])
        self.assertNotIn(str(self.root), parsed["error"])

    def test_stream_full_range_head_416_404_and_proxy_reject(self):
        status, _, data = self._open_file(str(self.video), cookie=self.admin_cookie)
        self.assertEqual(status, 200)
        opened = json.loads(data.decode("utf-8"))
        self.assertTrue(opened["ok"])
        self.assertEqual(opened["name"], "sample.mp4")
        self.assertEqual(opened["size"], len(self.payload))
        self.assertEqual(opened["mime"], "video/mp4")
        stream_url = opened["url"]
        self.assertTrue(stream_url.startswith("/tv/api/local/stream/"))

        # Full 200 OK across multiple 64 KB chunks.
        status, hdrs, body = self._req("GET", stream_url)
        self.assertEqual(status, 200)
        self.assertEqual(body, self.payload)
        self.assertEqual(hdrs.get("Content-Type"), "video/mp4")
        self.assertEqual(hdrs.get("Content-Length"), str(len(self.payload)))
        self.assertEqual(hdrs.get("Accept-Ranges"), "bytes")
        self.assertEqual(hdrs.get("Cache-Control"), "no-store")
        self.assertEqual(hdrs.get("X-Content-Type-Options"), "nosniff")

        # Also works without /tv prefix directly on ManageHandler.
        status, _, body = self._req("GET", stream_url[3:], headers={"Range": "bytes=0-15"})
        self.assertEqual(status, 206)
        self.assertEqual(body, self.payload[:16])

        # Closed range 206.
        status, hdrs, body = self._req("GET", stream_url, headers={"Range": "bytes=100-149"})
        self.assertEqual(status, 206)
        self.assertEqual(hdrs.get("Content-Range"), f"bytes 100-149/{len(self.payload)}")
        self.assertEqual(hdrs.get("Content-Length"), "50")
        self.assertEqual(body, self.payload[100:150])

        # Open-ended range 206.
        status, hdrs, body = self._req("GET", stream_url, headers={"Range": f"bytes={len(self.payload) - 20}-"})
        self.assertEqual(status, 206)
        self.assertEqual(hdrs.get("Content-Range"), f"bytes {len(self.payload) - 20}-{len(self.payload) - 1}/{len(self.payload)}")
        self.assertEqual(body, self.payload[-20:])

        # Suffix range 206.
        status, hdrs, body = self._req("GET", stream_url, headers={"Range": "bytes=-32"})
        self.assertEqual(status, 206)
        self.assertEqual(hdrs.get("Content-Range"), f"bytes {len(self.payload) - 32}-{len(self.payload) - 1}/{len(self.payload)}")
        self.assertEqual(body, self.payload[-32:])

        # Unsatisfiable / malformed ranges -> 416.
        for bad_range in (f"bytes={len(self.payload)}-", "bytes=20-10", "bytes=0-1, 2-3", "bytes=-0", "items=0-5"):
            with self.subTest(range=bad_range):
                status, hdrs, body = self._req("GET", stream_url, headers={"Range": bad_range})
                self.assertEqual(status, 416)
                self.assertEqual(hdrs.get("Content-Range"), f"bytes */{len(self.payload)}")
                self.assertEqual(body, b"")

        # HEAD returns headers with empty body.
        status, hdrs, body = self._req("HEAD", stream_url)
        self.assertEqual(status, 200)
        self.assertEqual(hdrs.get("Content-Length"), str(len(self.payload)))
        self.assertEqual(body, b"")

        status, hdrs, body = self._req("HEAD", stream_url, headers={"Range": "bytes=10-19"})
        self.assertEqual(status, 206)
        self.assertEqual(hdrs.get("Content-Length"), "10")
        self.assertEqual(hdrs.get("Content-Range"), f"bytes 10-19/{len(self.payload)}")
        self.assertEqual(body, b"")

        # Proxy header rejected with 403 on GET and HEAD.
        status, _, data = self._req("GET", stream_url, headers={"X-Forwarded-For": "1.2.3.4"})
        self.assertEqual(status, 403)
        self.assertEqual(json.loads(data.decode("utf-8")), {"ok": False, "error": "仅限本机访问"})

        status, _, data = self._req("HEAD", stream_url, headers={"X-Forwarded-For": "1.2.3.4"})
        self.assertEqual(status, 403)
        self.assertEqual(data, b"")

        # Unknown token -> 404.
        unknown = "/api/local/stream/" + "a" * 32
        status, _, _ = self._req("GET", unknown)
        self.assertEqual(status, 404)
        status, _, data = self._req("HEAD", unknown)
        self.assertEqual(status, 404)
        self.assertEqual(data, b"")


class LocalDropSingleUserHttpTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        state = State(self.root / "state.json")
        self.relay = web.Relay(
            state,
            FakeClient(),
            self.root / "relay.txt",
            "/opt/ff",
            KEY,
            youtube=FakeYouTube(),
            log=lambda _m: None,
        )
        streams, self.manage = web.make_servers(self.relay, 0, 0)
        streams.server_close()
        self.port = self.manage.server_address[1]
        threading.Thread(target=self.manage.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
        self.video = self.root / "single.mkv"
        self.video.write_bytes(b"mkvdata123456")

    def tearDown(self):
        self.manage.shutdown()
        self.manage.server_close()
        self.tmp.cleanup()

    def test_single_user_open_and_stream(self):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        raw = json.dumps({"path": str(self.video)}).encode("utf-8")
        try:
            conn.request(
                "POST",
                "/tv/api/local/open-file",
                body=raw,
                headers={"Content-Type": "application/json", "Content-Length": str(len(raw)), "X-Key": KEY},
            )
            resp = conn.getresponse()
            body = json.loads(resp.read().decode("utf-8"))
            self.assertEqual(resp.status, 200)
            self.assertTrue(body["ok"])
            self.assertEqual(body["mime"], "video/x-matroska")

            conn.request("GET", body["url"])
            sresp = conn.getresponse()
            sdata = sresp.read()
            self.assertEqual(sresp.status, 200)
            self.assertEqual(sdata, b"mkvdata123456")
        finally:
            conn.close()


if __name__ == "__main__":
    unittest.main()
