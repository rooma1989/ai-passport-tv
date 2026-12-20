"""Unit tests for Bilibili/YouTube live (platlive.py), fast ffmpeg probes, and HlsBridge prefetch."""

from __future__ import annotations

import json
import sys
import unittest
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from server.relay import platlive, watch, websites
from server.relay.bilibili import SourceError


class FakeResp:
    def __init__(self, body: bytes, status: int = 200, ctype: str = "application/json"):
        self._body = body
        self._pos = 0
        self.status = status
        self.headers = {"Content-Type": ctype, "Content-Length": str(len(body))}

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self, n: int = -1):
        if n is None or n < 0:
            out = self._body[self._pos:]
            self._pos = len(self._body)
            return out
        out = self._body[self._pos:self._pos + n]
        self._pos += len(out)
        return out


class FakeRelay:
    def __init__(self, login=None):
        self._login = login
        self.clients = {}

    def bili_login(self, _user_id):
        return self._login


class PlatLiveTests(unittest.TestCase):
    def setUp(self):
        platlive._CACHE.clear()

    def test_fetch_bilibili_live_followed_hot_and_filter(self):
        class Login:
            cookie = "SESSDATA=abc"

        def opener(req, timeout=0):
            if "user/following" in req.full_url:
                return FakeResp(json.dumps({
                    "code": 0,
                    "data": {"list": [
                        {"roomid": 1001, "live_status": 1, "title": "老友直播", "uname": "Alice", "area_name": "聊天", "online": 500, "cover": "//i0.hdslb.com/a.jpg", "face": "//i0.hdslb.com/af.jpg"},
                        {"roomid": 1002, "live_status": 0, "title": "未开播", "uname": "Bob"},
                    ]},
                }).encode())
            if "getRoomList" in req.full_url:
                return FakeResp(json.dumps({
                    "code": 0,
                    "data": {"list": [
                        {"roomid": 1001, "title": "重复项", "uname": "Alice", "online": 500},
                        {"roomid": 2001, "title": "LOL 比赛", "uname": "赛事官方", "area_name": "英雄联盟", "online": 99000, "cover": "https://i0.hdslb.com/b.jpg"},
                    ]},
                }).encode())
            raise AssertionError(req.full_url)

        ans = platlive.fetch_bilibili_live(FakeRelay(login=Login()), 1, opener=opener)
        self.assertTrue(ans["ok"])
        self.assertEqual([x["room"] for x in ans["items"]], ["1001", "2001"])
        self.assertTrue(ans["items"][0]["followed"])
        self.assertFalse(ans["items"][1]["followed"])
        self.assertTrue(ans["items"][0]["cover"].startswith("api/bili/thumb?s=v&u="))

        filtered = platlive.fetch_bilibili_live(FakeRelay(login=Login()), 1, query="英雄联盟", opener=opener)
        self.assertEqual([x["room"] for x in filtered["items"]], ["2001"])

    def test_bilibili_live_url_prefers_hls_ts_and_rejects_offline(self):
        def opener_online(req, timeout=0):
            return FakeResp(json.dumps({
                "code": 0,
                "data": {
                    "live_status": 1,
                    "playurl_info": {"playurl": {"stream": [
                        {"protocol_name": "http_stream", "format": [{"format_name": "flv", "codec": [{"base_url": "/a.flv", "url_info": [{"host": "https://h1.example", "extra": "?k=1"}]}]}]},
                        {"protocol_name": "http_hls", "format": [
                            {"format_name": "fmp4", "codec": [{"base_url": "/b.m3u8", "url_info": [{"host": "https://h2.example", "extra": "?k=2"}]}]},
                            {"format_name": "ts", "codec": [{"base_url": "/c.m3u8", "url_info": [{"host": "https://h3.example", "extra": "?k=3"}]}]},
                        ]},
                    ]}},
                },
            }).encode())

        self.assertEqual(platlive.bilibili_live_url("7734200", opener=opener_online), "https://h3.example/c.m3u8?k=3")

        def opener_offline(req, timeout=0):
            return FakeResp(json.dumps({"code": 0, "data": {"live_status": 0}}).encode())

        with self.assertRaises(SourceError) as caught:
            platlive.bilibili_live_url("7734200", opener=opener_offline)
        self.assertEqual(caught.exception.reason, "offline")

    def test_fast_probe_args_for_web_and_bilibili(self):
        src_web = watch.Source(("video", "pc", "web", "x"), url="http://127.0.0.1:9/a.m3u8", site="web")
        args_web = watch.ffmpeg_args("ffmpeg", src_web, src_web.url, watch.FIRST_MODE)
        self.assertIn("-probesize", args_web)
        self.assertEqual(args_web[args_web.index("-probesize") + 1], "500000")

        src_bili = watch.Source(("video", "pc", "bilibili", "BV1"), url="https://example.com/a.mp4", site="bilibili")
        args_bili = watch.ffmpeg_args("ffmpeg", src_bili, src_bili.url, watch.FIRST_MODE)
        self.assertIn("-probesize", args_bili)
        self.assertEqual(args_bili[args_bili.index("-probesize") + 1], "1000000")

    def test_hls_bridge_prefetches_first_segments(self):
        import time

        hits: dict[str, int] = {}
        playlist = "#EXTM3U\n#EXTINF:4.0,\nseg0.ts\n#EXTINF:4.0,\nseg1.ts\n#EXT-X-ENDLIST\n"

        def opener_factory(_proxy: str):
            def _open(req, timeout=0):
                hits[req.full_url] = hits.get(req.full_url, 0) + 1
                if req.full_url.endswith("/list.m3u8"):
                    return FakeResp(playlist.encode(), ctype="application/vnd.apple.mpegurl")
                if req.full_url.endswith("/seg0.ts"):
                    return FakeResp(b"\x47" * 188, ctype="video/mp2t")
                if req.full_url.endswith("/seg1.ts"):
                    return FakeResp(b"\x47" * 376, ctype="video/mp2t")
                raise AssertionError(req.full_url)
            return _open

        bridge = websites.HlsBridge(opener_factory=opener_factory, prefetch=True)
        loopback = urllib.request.build_opener(urllib.request.ProxyHandler({})).open
        try:
            wrapped = bridge.wrap("https://cdn.example.com/live/list.m3u8")
            with loopback(wrapped, timeout=5) as r:
                body = r.read().decode("utf-8")
            segs = [ln.strip() for ln in body.splitlines() if ln.strip() and not ln.startswith("#")]
            # Wait briefly for background prefetch to populate cache.
            deadline = time.monotonic() + 2.0
            while time.monotonic() < deadline and hits.get("https://cdn.example.com/live/seg0.ts", 0) < 1:
                time.sleep(0.02)
            self.assertEqual(hits.get("https://cdn.example.com/live/seg0.ts"), 1)
            with loopback(segs[0], timeout=5) as r0:
                self.assertEqual(r0.read(), b"\x47" * 188)
            # Served from prefetch cache: still only 1 upstream fetch!
            self.assertEqual(hits.get("https://cdn.example.com/live/seg0.ts"), 1)
        finally:
            bridge.close()


if __name__ == "__main__":
    unittest.main()
