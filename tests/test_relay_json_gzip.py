"""Gzip compression and compact serialization for ManageHandler._json()."""

import gzip
import http.client
import json
import sys
import tempfile
import threading
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from server.relay import web
from server.relay.state import Creator, State, Video

KEY = "test-key-0123456789"


class RelayJsonGzipTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.state = State(root / "relay-state.json")
        self.table = root / "relay-channels.txt"
        self.main = root / "channels.txt"
        self.main.write_text("ch000 | CCTV1 | https://x/1.m3u8\n", encoding="utf-8")
        self.relay = web.Relay(
            self.state,
            object(),
            self.table,
            "/opt/ff",
            KEY,
            main_channels=self.main,
            log=lambda _m: None,
        )
        self.streams, self.manage = web.make_servers(self.relay, 0, 0)
        for server in (self.streams, self.manage):
            self.addCleanup(server.server_close)
            self.addCleanup(server.shutdown)
            threading.Thread(target=server.serve_forever, daemon=True).start()

    def tearDown(self):
        pass

    def _request(self, method: str, path: str, body: bytes | None = None, headers: dict | None = None):
        conn = http.client.HTTPConnection("127.0.0.1", self.manage.server_address[1], timeout=5)
        try:
            req_headers = {"X-Key": KEY}
            if headers:
                req_headers.update(headers)
            conn.request(method, path, body=body, headers=req_headers)
            resp = conn.getresponse()
            resp_body = resp.read()
            return resp.status, dict(resp.getheaders()), resp_body
        finally:
            conn.close()

    def _get(self, path: str, headers: dict | None = None):
        return self._request("GET", path, headers=headers)

    def _post(self, path: str, payload: dict, headers: dict | None = None):
        req_headers = {"Content-Type": "application/json"}
        if headers:
            req_headers.update(headers)
        raw = json.dumps(payload).encode("utf-8")
        return self._request("POST", path, body=raw, headers=req_headers)

    def _populate_large_state(self):
        self.state.creators = [
            Creator(
                id=f"sr{i:02d}",
                site="bilibili",
                source=f"ss{1000 + i}",
                name=f"测试剧集{i:02d} — 很长很长的名称用于确保响应超过两千字节",
                kind="series",
                videos=[
                    Video(bvid=f"ep{i:02d}{j:02d}", title=f"第{j}集", duration=1400, pubdate=1000 + j)
                    for j in range(1, 5)
                ],
                fetched_at=1000.0,
            )
            for i in range(1, 25)
        ]

    def test_small_json_stays_uncompressed(self):
        status, headers, body = self._get("/api/state", {"Accept-Encoding": "gzip"})
        self.assertEqual(status, 200)
        self.assertLess(len(body), 2048)
        lower = {k.lower(): v for k, v in headers.items()}
        self.assertNotIn("content-encoding", lower)
        self.assertEqual(int(lower["content-length"]), len(body))
        data = json.loads(body.decode("utf-8"))
        self.assertEqual(body, json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))

    def test_large_json_gzip_when_accepted(self):
        self._populate_large_state()
        status_plain, headers_plain, plain_body = self._get("/api/state")
        self.assertEqual(status_plain, 200)
        self.assertGreaterEqual(len(plain_body), 2048)
        plain_lower = {k.lower(): v for k, v in headers_plain.items()}
        self.assertNotIn("content-encoding", plain_lower)
        self.assertEqual(int(plain_lower["content-length"]), len(plain_body))

        status_gz, headers_gz, gz_body = self._get("/api/state", {"Accept-Encoding": "gzip"})
        self.assertEqual(status_gz, 200)
        gz_lower = {k.lower(): v for k, v in headers_gz.items()}
        self.assertEqual(gz_lower.get("content-encoding"), "gzip")
        vary_tokens = [v.strip().lower() for v in gz_lower.get("vary", "").split(",") if v.strip()]
        self.assertIn("accept-encoding", vary_tokens)
        self.assertEqual(int(gz_lower["content-length"]), len(gz_body))
        self.assertLess(len(gz_body), len(plain_body))
        decompressed = gzip.decompress(gz_body)
        self.assertEqual(decompressed, plain_body)
        self.assertEqual(json.loads(decompressed.decode("utf-8")), json.loads(plain_body.decode("utf-8")))

    def test_large_json_uncompressed_without_accept_or_q0(self):
        self._populate_large_state()
        status_none, headers_none, body_none = self._get("/api/state")
        self.assertEqual(status_none, 200)
        self.assertGreaterEqual(len(body_none), 2048)
        none_lower = {k.lower(): v for k, v in headers_none.items()}
        self.assertNotIn("content-encoding", none_lower)

        status_q0, headers_q0, body_q0 = self._get("/api/state", {"Accept-Encoding": "gzip;q=0"})
        self.assertEqual(status_q0, 200)
        q0_lower = {k.lower(): v for k, v in headers_q0.items()}
        self.assertNotIn("content-encoding", q0_lower)
        self.assertEqual(body_q0, body_none)
        self.assertEqual(int(q0_lower["content-length"]), len(body_q0))

    def test_large_json_get_returns_weak_etag_and_no_store(self):
        self._populate_large_state()
        status, headers, body = self._get("/api/state")
        self.assertEqual(status, 200)
        self.assertGreaterEqual(len(body), 2048)
        lower = {k.lower(): v for k, v in headers.items()}
        etag = lower.get("etag", "")
        self.assertRegex(etag, r'^W/"[0-9a-f]{16}"$')
        self.assertEqual(lower.get("cache-control"), "no-store")

    def test_large_json_conditional_304_plain_and_gzip(self):
        self._populate_large_state()
        status, headers, _ = self._get("/api/state")
        self.assertEqual(status, 200)
        etag = {k.lower(): v for k, v in headers.items()}["etag"]
        strong_form = etag.removeprefix("W/")

        # Matching ETag (plain)
        st_plain, hdr_plain, body_plain = self._get("/api/state", {"If-None-Match": etag})
        self.assertEqual((st_plain, body_plain), (304, b""))
        low_plain = {k.lower(): v for k, v in hdr_plain.items()}
        self.assertEqual(low_plain.get("etag"), etag)
        self.assertEqual(low_plain.get("cache-control"), "no-store")
        self.assertEqual(low_plain.get("referrer-policy"), "no-referrer")
        self.assertEqual(low_plain.get("x-content-type-options"), "nosniff")
        vary_plain = [v.strip().lower() for v in low_plain.get("vary", "").split(",") if v.strip()]
        self.assertIn("accept-encoding", vary_plain)
        self.assertNotIn("content-encoding", low_plain)
        self.assertNotIn("content-length", low_plain)
        self.assertNotIn("content-type", low_plain)

        # Matching ETag (with Accept-Encoding: gzip)
        st_gz, hdr_gz, body_gz = self._get(
            "/api/state",
            {"Accept-Encoding": "gzip", "If-None-Match": etag},
        )
        self.assertEqual((st_gz, body_gz), (304, b""))
        low_gz = {k.lower(): v for k, v in hdr_gz.items()}
        self.assertEqual(low_gz.get("etag"), etag)
        vary_gz = [v.strip().lower() for v in low_gz.get("vary", "").split(",") if v.strip()]
        self.assertIn("accept-encoding", vary_gz)
        self.assertNotIn("content-encoding", low_gz)

        # Weak comparison against strong form and comma-separated list
        st_weak, _, body_weak = self._get(
            "/api/state",
            {"If-None-Match": f'"0000000000000000", {strong_form}, "ffffffffffffffff"'},
        )
        self.assertEqual((st_weak, body_weak), (304, b""))

        # Wildcard "*"
        st_star, _, body_star = self._get("/api/state", {"If-None-Match": "*"})
        self.assertEqual((st_star, body_star), (304, b""))

    def test_large_json_non_matching_and_stale_etag_return_200(self):
        self._populate_large_state()
        st1, hdr1, body1 = self._get("/api/state")
        self.assertEqual(st1, 200)
        etag1 = {k.lower(): v for k, v in hdr1.items()}["etag"]

        # Non-matching If-None-Match returns 200 with full JSON body
        st_miss, hdr_miss, body_miss = self._get("/api/state", {"If-None-Match": 'W/"deadbeefdeadbeef"'})
        self.assertEqual(st_miss, 200)
        self.assertEqual(body_miss, body1)
        self.assertEqual({k.lower(): v for k, v in hdr_miss.items()}["etag"], etag1)

        # Mutate underlying state -> stale ETag returns 200 with a new ETag
        self.state.creators[0].name = "已更新的剧集标题 — 触发全新的 ETag 摘要"
        st_stale, hdr_stale, body_stale = self._get("/api/state", {"If-None-Match": etag1})
        self.assertEqual(st_stale, 200)
        etag2 = {k.lower(): v for k, v in hdr_stale.items()}["etag"]
        self.assertRegex(etag2, r'^W/"[0-9a-f]{16}"$')
        self.assertNotEqual(etag2, etag1)
        self.assertNotEqual(body_stale, body1)

        # Re-checking with new ETag returns 304
        st_hit, _, body_hit = self._get("/api/state", {"If-None-Match": etag2})
        self.assertEqual((st_hit, body_hit), (304, b""))

    def test_small_json_and_post_have_no_etag_or_304(self):
        # Small GET (< 2 KB)
        st_small, hdr_small, body_small = self._get("/api/state", {"If-None-Match": "*"})
        self.assertEqual(st_small, 200)
        self.assertLess(len(body_small), 2048)
        self.assertNotIn("etag", {k.lower(): v for k, v in hdr_small.items()})

        # Real POST request
        st_post, hdr_post, _ = self._post("/api/code", {}, {"If-None-Match": "*"})
        self.assertEqual(st_post, 200)
        self.assertNotIn("etag", {k.lower(): v for k, v in hdr_post.items()})

        # Verify large POST / DELETE / non-200 GET never emit ETag or 304
        large_payload = {"items": ["x" * 100 for _ in range(40)]}

        class _DummyHandler:
            def __init__(self, command: str, req_headers: dict[str, str]):
                self.command = command
                self.headers = req_headers
                self.status = None
                self.sent_headers: list[tuple[str, str]] = []
                self.ended = False
                self.sent_calls: list[tuple] = []

            def send_response(self, code: int):
                self.status = code

            def send_header(self, name: str, value: str):
                self.sent_headers.append((name, value))

            def end_headers(self):
                self.ended = True

            def _send(self, code: int, body: bytes, kind: str, headers: dict | None = None):
                self.sent_calls.append((code, body, kind, dict(headers or {})))

        handler_cls = self.manage.RequestHandlerClass
        for cmd, code in (("POST", 200), ("DELETE", 200), ("GET", 201), ("GET", 404)):
            dummy = _DummyHandler(cmd, {"If-None-Match": "*"})
            handler_cls._json(dummy, large_payload, code=code)
            self.assertIsNone(dummy.status)
            self.assertEqual(len(dummy.sent_calls), 1)
            sent_code, _, _, sent_headers = dummy.sent_calls[0]
            self.assertEqual(sent_code, code)
            self.assertFalse(any(k.lower() == "etag" for k in sent_headers))

        # 304 preserves custom Cache-Control, merges Vary without duplicates,
        # and forwards extra headers while skipping Content-* headers.
        dummy_304 = _DummyHandler("GET", {"If-None-Match": "*"})
        handler_cls._json(
            dummy_304,
            large_payload,
            code=200,
            headers={
                "Cache-Control": "private, max-age=0",
                "Vary": "Origin, Accept-Encoding",
                "X-Custom": "ok",
                "Content-Encoding": "gzip",
                "Content-Length": "999",
                "Content-Type": "text/plain",
            },
        )
        self.assertEqual(dummy_304.status, 304)
        self.assertTrue(dummy_304.ended)
        self.assertEqual(dummy_304.sent_calls, [])
        hdr_map = {k.lower(): v for k, v in dummy_304.sent_headers}
        self.assertEqual(hdr_map["cache-control"], "private, max-age=0")
        self.assertEqual(hdr_map["vary"], "Origin, Accept-Encoding")
        self.assertEqual(hdr_map["x-custom"], "ok")
        self.assertNotIn("content-encoding", hdr_map)
        self.assertNotIn("content-length", hdr_map)
        self.assertNotIn("content-type", hdr_map)
        # No duplicate headers emitted
        header_names = [k.lower() for k, _ in dummy_304.sent_headers]
        self.assertEqual(len(header_names), len(set(header_names)))

        # Pre-existing ETag header is left untouched (no overwrite, no 304)
        dummy_pre = _DummyHandler("GET", {"If-None-Match": "*"})
        handler_cls._json(dummy_pre, large_payload, code=200, headers={"etag": '"custom-tag"'})
        self.assertIsNone(dummy_pre.status)
        self.assertEqual(len(dummy_pre.sent_calls), 1)
        self.assertEqual(dummy_pre.sent_calls[0][3]["etag"], '"custom-tag"')


if __name__ == "__main__":
    unittest.main()
