"""PanSou integration (server/relay/pansou.py): PanHub square/search/resolve and switchable fish2018/pansou API."""

from __future__ import annotations

import os
import stat
import sys
import unittest
import urllib.parse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from server.relay import pansou

from test_relay_bililogin import RelayHarness


class FakeClock:
    def __init__(self, start=1000.0):
        self.t = start

    def __call__(self):
        return self.t


class FakePanSouHttp:
    def __init__(self):
        self.calls = []
        self.fish_mode = False
        self.fail_square = False

    def __call__(self, url, data=None):
        self.calls.append((url, data))
        if "/api/square/categories" in url:
            if self.fish_mode or self.fail_square:
                raise ValueError("no square")
            return {"code": 0, "msg": "ok", "data": [
                {"id": 1, "name": "热门电影", "slug": "movie", "icon": "🎬"},
                {"id": 3, "name": "热门剧集", "slug": "tv", "icon": "📺"},
            ]}
        if "/api/search/hot" in url:
            return {"code": 0, "msg": "ok", "data": [
                {"score": 9000, "word": "流浪地球"},
                {"score": 8000, "word": "信号"},
            ]}
        if "/api/square/resources" in url:
            return {"code": 0, "msg": "ok", "data": {
                "total": 40,
                "list": [
                    {
                        "id": 101, "title": "暗杀者们", "description": "4K",
                        "category": {"id": 1, "name": "热门电影"},
                        "links": [{"platform": "quark", "url": "https://pan.quark.cn/s/ffa23c914b40", "passcode": "ab12"}],
                        "updated_at": "2026-12-24T20:25:33Z",
                    },
                    {
                        "id": 102, "title": "危险链接测试",
                        "links": [{"platform": "quark", "url": "javascript:alert(1)", "passcode": ""}],
                    },
                ],
            }}
        if "/api/search?" in url:
            if "kw=" in url:
                return {
                    "code": 0,
                    "message": "success",
                    "total": 2,
                    "data": {
                        "merged_by_type": {
                            "quark": [
                                {"unique_id": "q1", "title": "流浪地球 4K", "content": "HDR",
                                 "datetime": "2026-06-01T10:00:00Z", "source": "tg",
                                 "links": [{"type": "quark", "url": "https://pan.quark.cn/s/abc123", "password": "qwer"}]},
                            ],
                            "baidu": [
                                {"unique_id": "b1", "title": "流浪地球 1080P", "content": "BD",
                                 "datetime": "2026-06-02T10:00:00Z", "source": "plugin:demo",
                                 "links": [{"type": "baidu", "url": "https://pan.baidu.com/s/xyz789", "password": "1234"}]},
                            ],
                        },
                    },
                }
            return {"code": 0, "msg": "ok", "data": [
                {"token": "tok_earth_001", "title": "流浪地球 全两部", "description": "4K HDR",
                 "platform": "quark", "line": "夸克", "datetime": "2026-02-13T03:09:44Z", "source": "local"},
                {"token": "tok_baidu_002", "title": "流浪地球 百度版",
                 "platform": "baidu", "line": "百度", "datetime": "2026-02-14T03:09:44Z", "source": "external"},
            ]}
        if "/api/fetch" in url and isinstance(data, dict):
            return {"code": 0, "msg": "ok", "data": {
                "access_url": "https://pan.quark.cn/s/c992148cc5db",
                "access_pwd": "9988",
                "platform": "quark",
                "expire_at": "2026-12-25T15:40:57Z",
            }}
        raise AssertionError(f"unexpected url: {url}")


class PurePanSouTests(unittest.TestCase):
    def test_validate_base_url(self):
        self.assertEqual(pansou.validate_base_url(""), (pansou.DEFAULT_URL, ""))
        self.assertEqual(pansou.validate_base_url("https://ps.example.com/"), ("https://ps.example.com", ""))
        self.assertEqual(pansou.validate_base_url("http://127.0.0.1:8888/api/"), ("http://127.0.0.1:8888/api", ""))
        for bad in ("ftp://a.com", "https://user:pass@a.com", "https://a.com/ bad", "not-a-url"):
            cleaned, err = pansou.validate_base_url(bad)
            self.assertEqual(cleaned, "")
            self.assertTrue(err, bad)

    def test_safe_share_url(self):
        self.assertEqual(pansou.safe_share_url("https://pan.quark.cn/s/abc"), "https://pan.quark.cn/s/abc")
        self.assertEqual(pansou.safe_share_url("magnet:?xt=urn:btih:123456"), "magnet:?xt=urn:btih:123456")
        self.assertEqual(pansou.safe_share_url("javascript:alert(1)"), "")
        self.assertEqual(pansou.safe_share_url("data:text/html,hi"), "")

    def test_normalizers(self):
        sq, more = pansou.normalize_panhub_square({
            "total": 30,
            "list": [
                {"id": 1, "title": "A", "links": [{"platform": "quark", "url": "https://pan.quark.cn/s/1", "passcode": "x"}]},
                {"id": 2, "title": "Bad", "links": [{"platform": "quark", "url": "javascript:1"}]},
            ],
        }, page=1, page_size=24)
        self.assertTrue(more)
        self.assertEqual(len(sq), 1)
        self.assertEqual(sq[0]["platform_label"], "夸克网盘")

        ph = pansou.normalize_panhub_search([
            {"token": "tok_12345", "title": "T1", "platform": "quark"},
            {"token": "tok_67890", "title": "T2", "platform": "baidu"},
        ], platform="quark")
        self.assertEqual([x["token"] for x in ph], ["tok_12345"])

        fish = pansou.normalize_fish_pansou({
            "merged_by_type": {
                "ali": [{"unique_id": "a1", "title": "阿里电影", "links": [{"url": "https://www.alipan.com/s/1", "password": "pw"}]}],
                "quark": [{"unique_id": "q1", "title": "夸克电影", "links": [{"url": "https://pan.quark.cn/s/2"}]}],
            },
        }, platform="aliyun")
        self.assertEqual(len(fish), 1)
        self.assertEqual(fish[0]["platform"], "aliyun")
        self.assertEqual(fish[0]["links"][0]["passcode"], "pw")


class PanSouTests(RelayHarness):
    selfhost = True

    def setUp(self):
        super().setUp()
        self.mono = FakeClock(100.0)
        self.http = FakePanSouHttp()
        self.relay.pansou.fetch_json = self.http
        self.relay.pansou.monotonic = self.mono

    def test_panhub_square_search_resolve_and_cooldown(self):
        s, sq = self.request("GET", "/tv/api/pansou/square?category=1&page=1", user=self.admin)
        self.assertEqual(s, 200)
        self.assertTrue(sq["ok"] and sq["supported"] and sq["more"])
        self.assertEqual(len(sq["items"]), 1)  # dangerous javascript: link filtered out
        self.assertEqual(sq["hot"], ["流浪地球", "信号"])

        # Cooldown on immediate fresh
        _, sq_cool = self.request("GET", "/tv/api/pansou/square?category=1&page=1&fresh=1", user=self.admin)
        self.assertGreater(sq_cool.get("cooldown", 0), 0)

        # Search default PanHub
        _, sr = self.request("GET", f"/tv/api/pansou/search?q={urllib.parse.quote('流浪地球')}&platform=quark", user=self.admin)
        self.assertTrue(sr["ok"])
        self.assertEqual(sr["mode"], "panhub")
        self.assertEqual([x["token"] for x in sr["items"]], ["tok_earth_001"])

        # Resolve token -> returns URL + local SVG QR and caches subsequent call
        fetch_before = sum("/api/fetch" in c[0] for c in self.http.calls)
        _, rs1 = self.request("POST", "/tv/api/pansou/resolve", {"token": "tok_earth_001"}, user=self.admin)
        self.assertTrue(rs1["ok"])
        self.assertEqual(rs1["url"], "https://pan.quark.cn/s/c992148cc5db")
        self.assertEqual(rs1["passcode"], "9988")
        self.assertTrue(rs1["qr_svg"].startswith("<svg"))
        _, rs2 = self.request("POST", "/tv/api/pansou/resolve", {"token": "tok_earth_001"}, user=self.admin)
        self.assertEqual(rs2["url"], rs1["url"])
        self.assertEqual(sum("/api/fetch" in c[0] for c in self.http.calls), fetch_before + 1)

        # Direct URL resolve & reject unsafe scheme
        _, d_ok = self.request("POST", "/tv/api/pansou/resolve",
                               {"url": "https://pan.quark.cn/s/ffa23c914b40", "passcode": "ab12", "platform": "quark"},
                               user=self.admin)
        self.assertTrue(d_ok["ok"] and d_ok["qr_svg"].startswith("<svg"))
        _, d_bad = self.request("POST", "/tv/api/pansou/resolve", {"url": "javascript:alert(1)"}, user=self.admin)
        self.assertFalse(d_bad["ok"])

    def test_switch_source_to_fish_pansou_and_admin_gate(self):
        # Non-admin cannot change source
        st_kid, _ = self.request("POST", "/tv/api/pansou/config",
                                 {"base_url": "http://127.0.0.1:8888", "mode": "pansou"}, user=self.kid)
        self.assertEqual(st_kid, 403)

        # Admin switches to custom fish2018/pansou API
        st_adm, cfg = self.request("POST", "/tv/api/pansou/config",
                                   {"base_url": "http://127.0.0.1:8888", "mode": "pansou"}, user=self.admin)
        self.assertEqual(st_adm, 200)
        self.assertEqual(cfg["base_url"], "http://127.0.0.1:8888")
        self.assertEqual(cfg["mode"], "pansou")
        self.assertEqual(stat.S_IMODE(os.stat(self.relay.pansou.store.path).st_mode), 0o600)

        # Square gracefully reports unsupported on fish2018/pansou source
        self.http.fish_mode = True
        _, sq = self.request("GET", "/tv/api/pansou/square", user=self.admin)
        self.assertTrue(sq["ok"])
        self.assertFalse(sq["supported"])

        # Search hits kw= endpoint and returns direct links
        _, sr = self.request("GET", f"/tv/api/pansou/search?q={urllib.parse.quote('流浪地球')}", user=self.admin)
        self.assertTrue(sr["ok"])
        self.assertEqual(sr["mode"], "pansou")
        self.assertEqual(len(sr["items"]), 2)
        self.assertTrue(any("http://127.0.0.1:8888/api/search?kw=" in c[0] for c in self.http.calls))

        # Reset to default
        _, reset = self.request("POST", "/tv/api/pansou/config", {"base_url": "", "mode": "auto"}, user=self.admin)
        self.assertEqual(reset["base_url"], pansou.DEFAULT_URL)

    def test_unauthenticated_returns_404(self):
        s, _ = self.request("GET", "/tv/api/pansou/config", user=None)
        self.assertEqual(s, 404)


class PanSouCloudTests(RelayHarness):
    selfhost = False

    def test_cloud_mode_returns_404(self):
        self.assertIsNone(self.relay.pansou)
        self.assertEqual(self.request("GET", "/tv/api/pansou/config", user=self.admin)[0], 404)
        self.assertEqual(self.request("GET", "/tv/api/pansou/search?q=test", user=self.admin)[0], 404)
        self.assertEqual(self.request("POST", "/tv/api/pansou/resolve", {"token": "tok_12345"}, user=self.admin)[0], 404)


if __name__ == "__main__":
    unittest.main()
