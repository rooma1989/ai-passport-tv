"""Tests for ResponseCache, /sw.js headers, conditional 304 caching, and health-summary in diagnostics."""

from __future__ import annotations

import gzip
import http.client
import json
import sys
import tempfile
import threading
import unittest
import zipfile
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from server.relay import setup, web  # noqa: E402
from server.relay.resp_cache import GZIP_MIN_BYTES, ResponseCache  # noqa: E402
from server.selfhost import control, diagnostics  # noqa: E402
from server.tenancy.accounts import Accounts  # noqa: E402

from test_relay_web import KEY, FakeClient, FakeYouTube  # noqa: E402

ASSETS_DIR = Path(__file__).resolve().parents[1] / "server" / "relay" / "assets"


class ResponseCacheUnitTests(unittest.TestCase):
    def test_hit_skips_builder_and_stats(self):
        cache = ResponseCache(max_entries=4)
        calls = 0

        def build():
            nonlocal calls
            calls += 1
            return {"ok": True, "n": calls}

        r1 = cache.get_or_build(("k", 1), build)
        r2 = cache.get_or_build(("k", 1), build)
        self.assertEqual(r1, r2)
        self.assertEqual(calls, 1)
        self.assertEqual(json.loads(r1[0].decode("utf-8")), {"ok": True, "n": 1})
        self.assertIsNone(r1[1], "small payloads are not gzipped")
        self.assertTrue(r1[2].startswith('W/"') and r1[2].endswith('"'))
        self.assertEqual(cache.stats(), {"entries": 1, "hits": 1, "misses": 1})

    def test_gzip_and_compact_json_and_etag(self):
        cache = ResponseCache(max_entries=4)
        payload = {"ok": True, "items": [{"title": "RooTV", "desc": "x" * 40} for _ in range(80)]}
        raw, gz, etag = cache.get_or_build(("big", 1), lambda: payload)
        self.assertGreaterEqual(len(raw), GZIP_MIN_BYTES)
        self.assertNotIn(b": ", raw, "compact JSON serialization")
        self.assertIsNotNone(gz)
        assert gz is not None
        self.assertLess(len(gz), len(raw))
        self.assertEqual(gzip.decompress(gz), raw)
        self.assertTrue(etag.startswith('W/"'))

    def test_lru_eviction(self):
        cache = ResponseCache(max_entries=2)
        cache.get_or_build(("a", 1), lambda: {"v": "a"})
        cache.get_or_build(("b", 1), lambda: {"v": "b"})
        # Touch "a" so "b" becomes least recently used.
        cache.get_or_build(("a", 1), lambda: {"v": "a2"})
        cache.get_or_build(("c", 1), lambda: {"v": "c"})
        self.assertEqual(cache.stats()["entries"], 2)
        calls = []
        cache.get_or_build(("a", 1), lambda: (calls.append("a"), {"v": "a3"})[1])
        cache.get_or_build(("b", 1), lambda: (calls.append("b"), {"v": "b2"})[1])
        self.assertEqual(calls, ["b"])

    def test_prefix_invalidation_and_clear(self):
        cache = ResponseCache(max_entries=8)
        cache.get_or_build(("stats", 1, 30), lambda: {"v": 1})
        cache.get_or_build(("stats", 1, 7), lambda: {"v": 2})
        cache.get_or_build(("stats", 2, 30), lambda: {"v": 3})
        cache.get_or_build(("colls", 1), lambda: {"v": 4})
        removed = cache.invalidate(("stats", 1))
        self.assertEqual(removed, 2)
        self.assertEqual(cache.stats()["entries"], 2)
        removed_all = cache.invalidate()
        self.assertEqual(removed_all, 2)
        self.assertEqual(cache.stats()["entries"], 0)


class ResponseCacheHttpTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.root = root
        self.accounts = Accounts(root / "tv.db")
        self.accounts.create_user("管理员", "admin")
        self.alice = self.accounts.create_user("Alice")
        self.cookie = "tvs=" + self.accounts.new_session(self.alice, "pc")
        main = root / "channels.txt"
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
            devices_dir=root / "devices",
            log=lambda _m: None,
            selfhost=setup.SelfHost(),
        )
        streams, self.manage = web.make_servers(self.relay, 0, 0)
        streams.server_close()
        threading.Thread(target=self.manage.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()

    def tearDown(self):
        self.manage.shutdown()
        self.manage.server_close()
        if self.relay.watch is not None:
            self.relay.watch.stop_all()
        if self.relay.ytvod is not None:
            self.relay.ytvod.close()
        self.accounts.close()
        self.tmp.cleanup()

    def request(self, path: str, **headers):
        conn = http.client.HTTPConnection("127.0.0.1", self.manage.server_address[1], timeout=10)
        try:
            conn.putrequest("GET", path, skip_accept_encoding=True)
            for name, value in headers.items():
                conn.putheader(name.replace("_", "-"), value)
            conn.endheaders()
            resp = conn.getresponse()
            body = resp.read()
            return resp.status, dict(resp.getheaders()), body
        finally:
            conn.close()

    def test_watch_stats_cached_and_304(self):
        status, headers, body = self.request("/tv/api/stats/watch?days=30", Cookie=self.cookie)
        self.assertEqual(status, 200)
        self.assertTrue(json.loads(body.decode("utf-8"))["ok"])
        etag = headers.get("ETag")
        self.assertTrue(etag and etag.startswith('W/"'))
        self.assertEqual(self.relay.resp_cache.stats()["misses"], 1)

        # Second identical request hits cache and returns 304 on If-None-Match.
        status2, headers2, body2 = self.request(
            "/tv/api/stats/watch?days=30",
            Cookie=self.cookie,
            If_None_Match=etag,
        )
        self.assertEqual(status2, 304)
        self.assertEqual(body2, b"")
        self.assertEqual(headers2.get("ETag"), etag)
        self.assertIn("Accept-Encoding", headers2.get("Vary", ""))
        self.assertEqual(headers2.get("Cache-Control"), "no-store")
        self.assertEqual(headers2.get("X-Content-Type-Options"), "nosniff")
        self.assertEqual(headers2.get("Referrer-Policy"), "no-referrer")
        self.assertEqual(self.relay.resp_cache.stats()["hits"], 1)

        # Mutating pc-progress.json bumps mtime_ns/ino and invalidates the cache key.
        assert self.relay.pc_progress is not None
        self.relay.pc_progress.put(self.alice, "v:bilibili:BV1xx411c7mD", {
            "bvid": "BV1xx411c7mD",
            "title": "Test Video",
            "site": "bilibili",
            "position": 120,
            "duration": 300,
        })
        status3, headers3, body3 = self.request(
            "/tv/api/stats/watch?days=30",
            Cookie=self.cookie,
            If_None_Match=etag,
        )
        self.assertEqual(status3, 200)
        self.assertNotEqual(headers3.get("ETag"), etag)
        self.assertEqual(self.relay.resp_cache.stats()["misses"], 2)
        self.assertEqual(json.loads(body3.decode("utf-8"))["summary"]["total_items"], 1)

    def test_watch_stats_gzip_and_month_key(self):
        big_payload = {"ok": True, "pad": "a" * 3000}
        with mock.patch("server.relay.watchstats.stats", return_value=big_payload):
            status, headers, body = self.request(
                "/tv/api/stats/watch?days=30&month=2026-12",
                Cookie=self.cookie,
                Accept_Encoding="gzip",
            )
            self.assertEqual(status, 200)
            self.assertEqual(headers.get("Content-Encoding"), "gzip")
            self.assertIn("Accept-Encoding", headers.get("Vary", ""))
            self.assertEqual(json.loads(gzip.decompress(body).decode("utf-8")), big_payload)

            # Different month parameter misses the cache.
            status2, _, _ = self.request(
                "/tv/api/stats/watch?days=30&month=2026-11",
                Cookie=self.cookie,
            )
            self.assertEqual(status2, 200)
            self.assertEqual(self.relay.resp_cache.stats()["misses"], 2)

    def test_collections_cached_and_304(self):
        status, headers, body = self.request("/tv/api/collections", Cookie=self.cookie)
        self.assertEqual(status, 200)
        self.assertTrue(json.loads(body.decode("utf-8"))["ok"])
        etag = headers.get("ETag")
        self.assertTrue(etag and etag.startswith('W/"'))

        status2, _, body2 = self.request(
            "/tv/api/collections",
            Cookie=self.cookie,
            If_None_Match=etag,
        )
        self.assertEqual(status2, 304)
        self.assertEqual(body2, b"")
        self.assertGreaterEqual(self.relay.resp_cache.stats()["hits"], 1)

    def test_sw_js_headers_when_present(self):
        sw_path = ASSETS_DIR / "sw.js"
        if not sw_path.is_file():
            status, _, _ = self.request("/sw.js")
            self.assertEqual(status, 404)
            return
        status, headers, body = self.request("/sw.js")
        self.assertEqual(status, 200)
        self.assertEqual(headers.get("Content-Type"), "text/javascript; charset=utf-8")
        self.assertEqual(headers.get("Cache-Control"), "no-cache")
        self.assertEqual(headers.get("Service-Worker-Allowed"), "/tv/")
        self.assertEqual(body, sw_path.read_bytes())


class ControlDiagnosticsHealthTests(unittest.TestCase):
    def test_diagnostics_appends_redacted_health_summary(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            out_dir = root / "out"
            out_dir.mkdir()
            (root / "tv.db").write_bytes(b"sqlite-placeholder")
            fake_desktop = mock.Mock()
            fake_desktop.layout.root = root
            fake_desktop.layout.config = root / "config.toml"
            fake_desktop.logs_dir = root / "logs"
            fake_desktop.lan_port = 8098
            fake_desktop.bind = "127.0.0.1"
            fake_desktop.ffmpeg.snapshot.return_value = {"state": "ready", "source": "sys", "version": "7.0"}
            fake_desktop.status.return_value = {"ok": True}

            actions = control.Actions(fake_desktop)
            with mock.patch.object(diagnostics, "port_holder", return_value=""):
                code, resp = actions.diagnostics({"dest_dir": str(out_dir)})

            self.assertEqual(code, 200)
            self.assertTrue(resp["ok"])
            zip_path = Path(resp["path"])
            with zipfile.ZipFile(zip_path, "r") as zf:
                names = set(zf.namelist())
                self.assertIn("health-summary.json", names)
                summary = json.loads(zf.read("health-summary.json").decode("utf-8"))
                self.assertTrue(summary["ok"])
                self.assertIn("checks", summary)
                self.assertIn("metrics", summary)
                self.assertNotIn("cookie", json.dumps(summary).lower())
                self.assertNotIn("pin", json.dumps(summary).lower())


if __name__ == "__main__":
    unittest.main()
