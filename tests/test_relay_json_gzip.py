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

    def _get(self, path: str, headers: dict | None = None):
        conn = http.client.HTTPConnection("127.0.0.1", self.manage.server_address[1], timeout=5)
        try:
            req_headers = {"X-Key": KEY}
            if headers:
                req_headers.update(headers)
            conn.request("GET", path, headers=req_headers)
            resp = conn.getresponse()
            body = resp.read()
            return resp.status, dict(resp.getheaders()), body
        finally:
            conn.close()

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


if __name__ == "__main__":
    unittest.main()
