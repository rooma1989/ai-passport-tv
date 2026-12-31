"""Combo 6 backend tests: #12 PanSou smart ranking / safe dead-link check + #11 Watch Calendar."""

from __future__ import annotations

from datetime import datetime, timedelta
import io
import sys
import unittest
import urllib.error
import urllib.parse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from server.relay import home, pansou, watchcal
from server.relay.tenants import Caller

from test_relay_bililogin import RelayHarness


class _FakeResp:
    def __init__(self, status: int = 200, body: bytes = b"ok"):
        self.status = status
        self._buf = io.BytesIO(body)

    def getcode(self):
        return self.status

    def read(self, n=-1):
        return self._buf.read(n)

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class _FakeOpener:
    def __init__(self, behavior):
        self.behavior = behavior
        self.calls = []

    def open(self, req, timeout=4.0):
        url = req.full_url if hasattr(req, "full_url") else str(req)
        self.calls.append((url, timeout, req.get_header("Range")))
        res = self.behavior(url)
        if isinstance(res, Exception):
            raise res
        return res


class _FakeHandler:
    def __init__(self, caller=None, query=None):
        self._c = caller
        self._q = query or {}
        self.not_found = False
        self.status = None
        self.payload = None

    def _caller(self):
        return self._c

    def _query(self):
        return self._q

    def _not_found(self):
        self.not_found = True
        self.status = 404

    def _json(self, data, status=200):
        self.status = status
        self.payload = data


class _FakeLibrary:
    def __init__(self, items, wishes=None):
        self._items = items
        self._wishes = wishes or []
        self.boards = None

    def items(self):
        return list(self._items)

    def shown(self, item):
        name = (item.get("show") if item.get("kind") == "episode" else item.get("title")) or ""
        return {"name": name, "art": f"api/library/art/{item['id']}" if item.get("poster") else ""}

    def wished_arrived(self, caller):
        return list(self._wishes)


class PanSouRankingTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 6, 15, 12, 0, 0).timestamp()

    def test_score_4k_hdr_beats_cam_and_boundaries(self):
        good = {
            "id": "1",
            "title": "流浪地球2 4K HDR 蓝光 Remux 杜比 全集",
            "description": "高清",
            "platform": "quark",
            "datetime": "2026-06-14T10:00:00Z",
            "links": [{"platform": "quark", "url": "https://pan.quark.cn/s/good", "passcode": "ab12"}],
        }
        cam = {
            "id": "2",
            "title": "流浪地球2 抢先版 TC",
            "description": "枪版",
            "platform": "quark",
            "datetime": "2026-06-14T10:00:00Z",
            "links": [{"platform": "quark", "url": "https://pan.quark.cn/s/cam", "passcode": ""}],
        }
        normal_words = {
            "id": "3",
            "title": "Catch the Camera Cats Sports BDAY",
            "description": "abcdef",
            "platform": "baidu",
            "datetime": "2026-06-10T10:00:00Z",
            "links": [{"platform": "baidu", "url": "https://pan.baidu.com/s/norm", "passcode": ""}],
        }

        s_good, t_good = pansou.score_pansou_item(good, query="流浪地球2", now_ts=self.now)
        s_cam, t_cam = pansou.score_pansou_item(cam, query="流浪地球2", now_ts=self.now)
        self.assertGreater(s_good, s_cam + 50)
        self.assertLessEqual(len(t_good), 5)
        self.assertIn("4K", t_good)
        self.assertIn("HDR", t_good)
        self.assertIn("枪版", t_cam)

        _, t_norm = pansou.score_pansou_item(normal_words, query="", now_ts=self.now)
        self.assertNotIn("枪版", t_norm)
        self.assertNotIn("BD", t_norm)

    def test_score_prefer_platform_and_freshness_and_tokens(self):
        ali = {
            "id": "a",
            "title": "沙丘 第二部 1080P",
            "platform": "aliyun",
            "datetime": "2026-06-01",
            "links": [{"platform": "aliyun", "url": "https://www.alipan.com/s/a"}],
        }
        quark = {
            "id": "q",
            "title": "沙丘 第二部 1080P",
            "platform": "quark",
            "datetime": "2025-01-01",
            "links": [{"platform": "quark", "url": "https://pan.quark.cn/s/q"}],
        }
        sa, ta = pansou.score_pansou_item(ali, query="沙丘 1080P", prefer_platform="ali", now_ts=self.now)
        sq, _ = pansou.score_pansou_item(quark, query="沙丘 1080P", prefer_platform="ali", now_ts=self.now)
        self.assertIn("1080P", ta)
        self.assertGreater(sa, sq)

    def test_rank_sort_modes_and_hide_dead(self):
        items = [
            {
                "id": "old_4k",
                "title": "电影 4K HDR",
                "platform": "baidu",
                "datetime": "2026-01-01T00:00:00Z",
                "token": "tok_old_4k",
                "links": [{"platform": "baidu", "url": "https://pan.baidu.com/s/old4k"}],
            },
            {
                "id": "new_1080",
                "title": "电影 1080P 全集",
                "platform": "quark",
                "datetime": "2026-06-14T00:00:00Z",
                "token": "tok_new_1080",
                "links": [{"platform": "quark", "url": "https://pan.quark.cn/s/new1080", "passcode": "1234"}],
            },
            {
                "id": "dead_4k",
                "title": "电影 4K 原盘 全集",
                "platform": "quark",
                "datetime": "2026-06-15T00:00:00Z",
                "token": "tok_dead",
                "links": [{"platform": "quark", "url": "https://pan.quark.cn/s/dead"}],
            },
        ]
        dead = {"tok_dead"}

        smart = pansou.rank_pansou_items(items, query="电影", sort="smart", dead_keys=dead, now_ts=self.now)
        self.assertEqual(smart[-1]["id"], "dead_4k")
        self.assertTrue(smart[-1]["dead"])

        hidden = pansou.rank_pansou_items(items, query="电影", sort="smart", dead_keys=dead, hide_dead=True, now_ts=self.now)
        self.assertEqual([x["id"] for x in hidden], ["new_1080", "old_4k"])

        by_time = pansou.rank_pansou_items(items, query="电影", sort="time", dead_keys=dead, now_ts=self.now)
        self.assertEqual([x["id"] for x in by_time], ["dead_4k", "new_1080", "old_4k"])

        by_quality = pansou.rank_pansou_items(items, query="电影", sort="quality", dead_keys=dead, hide_dead=True, now_ts=self.now)
        self.assertEqual([x["id"] for x in by_quality], ["old_4k", "new_1080"])


class CheckShareUrlTests(unittest.TestCase):
    def test_ssrf_allowlist_blocks_without_calling_opener(self):
        opener = _FakeOpener(lambda url: _FakeResp(200, b"ok"))
        blocked_urls = [
            "http://127.0.0.1/s/abc",
            "http://169.254.169.254/latest/meta-data/",
            "http://192.168.1.1/admin",
            "https://evil.example.com/s/abc",
            "magnet:?xt=urn:btih:123456",
            "javascript:alert(1)",
            "https://user:pass@pan.quark.cn/s/abc",
            "https://pan.quark.cn:8443/s/abc",
        ]
        for u in blocked_urls:
            self.assertEqual(pansou.check_share_url(u, opener=opener), "unknown", u)
        self.assertEqual(opener.calls, [])

    def test_alive_dead_and_unknown_detection(self):
        def behavior(url):
            if "alive" in url:
                return _FakeResp(200, "正常分享页面".encode("utf-8"))
            if "phrase" in url:
                return _FakeResp(200, "抱歉，分享已失效，来晚了".encode("utf-8"))
            if "notfound" in url:
                return urllib.error.HTTPError(url, 404, "Not Found", {}, None)
            if "gone" in url:
                return urllib.error.HTTPError(url, 410, "Gone", {}, None)
            if "forbidden" in url:
                return urllib.error.HTTPError(url, 403, "Forbidden", {}, None)
            if "captcha" in url:
                return _FakeResp(200, b"Please verify you are human - Cloudflare")
            if "timeout" in url:
                raise TimeoutError("timed out")
            return _FakeResp(200, b"ok")

        opener = _FakeOpener(behavior)
        self.assertEqual(pansou.check_share_url("https://pan.quark.cn/s/alive", opener=opener), "alive")
        self.assertEqual(pansou.check_share_url("https://pan.baidu.com/s/phrase", opener=opener), "dead")
        self.assertEqual(pansou.check_share_url("https://www.alipan.com/s/notfound", opener=opener), "dead")
        self.assertEqual(pansou.check_share_url("https://drive.uc.cn/s/gone", opener=opener), "dead")
        self.assertEqual(pansou.check_share_url("https://pan.xunlei.com/s/forbidden", opener=opener), "unknown")
        self.assertEqual(pansou.check_share_url("https://115.com/s/captcha", opener=opener), "unknown")
        self.assertEqual(pansou.check_share_url("https://cloud.189.cn/t/timeout", opener=opener), "unknown")
        self.assertTrue(all(rng == "bytes=0-8191" for _, _, rng in opener.calls))


class PanSouCombo6IntegrationTests(RelayHarness):
    selfhost = True

    def test_check_endpoint_caps_12_and_filters_search_and_resolve_marks_dead(self):
        search_calls = []

        def fake_http(url, data=None):
            if "/api/search?" in url:
                search_calls.append(url)
                return {
                    "code": 0,
                    "data": {
                        "merged_by_type": {
                            "quark": [
                                {
                                    "unique_id": "q1",
                                    "title": "星际穿越 4K HDR 全集",
                                    "datetime": "2026-06-14T10:00:00Z",
                                    "links": [{"type": "quark", "url": "https://pan.quark.cn/s/live1", "password": "aaaa"}],
                                },
                                {
                                    "unique_id": "q2",
                                    "title": "星际穿越 4K 原盘",
                                    "datetime": "2026-06-15T10:00:00Z",
                                    "links": [{"type": "quark", "url": "https://pan.quark.cn/s/dead1", "password": "bbbb"}],
                                },
                            ],
                        },
                    },
                }
            if "/api/fetch" in url:
                return {"code": 404, "msg": "分享已失效"}
            raise AssertionError(url)

        def check_behavior(url):
            if "dead1" in url:
                return urllib.error.HTTPError(url, 404, "Not Found", {}, None)
            return _FakeResp(200, b"ok")

        self.relay.pansou.fetch_json = fake_http
        self.relay.pansou.check_opener = _FakeOpener(check_behavior)
        self.relay.pansou.clock = lambda: datetime(2026, 6, 15, 12, 0, 0).timestamp()

        # Switch to fish mode so search returns direct URLs
        st, _ = self.request("POST", "/tv/api/pansou/config", {"base_url": "http://127.0.0.1:8899", "mode": "pansou"}, user=self.admin)
        self.assertEqual(st, 200)

        # Initial search caches 2 items
        q = urllib.parse.quote("星际穿越")
        _, sr1 = self.request("GET", f"/tv/api/pansou/search?q={q}&sort=smart", user=self.admin)
        self.assertTrue(sr1["ok"])
        self.assertEqual(sr1["total"], 2)
        self.assertEqual(sr1["filtered_dead"], 0)
        self.assertEqual(sr1["sort"], "smart")
        self.assertEqual(len(search_calls), 1)

        # Check 15 URLs -> capped at 12
        urls = ["https://pan.quark.cn/s/dead1", "https://pan.quark.cn/s/live1"] + [
            f"https://pan.quark.cn/s/extra{i}" for i in range(13)
        ]
        st_chk, chk = self.request("POST", "/tv/api/pansou/check", {"urls": urls}, user=self.admin)
        self.assertEqual(st_chk, 200)
        self.assertTrue(chk["ok"])
        self.assertEqual(len(chk["results"]), 12)
        self.assertEqual(chk["results"]["https://pan.quark.cn/s/dead1"], "dead")
        self.assertEqual(chk["results"]["https://pan.quark.cn/s/live1"], "alive")
        self.assertEqual(chk["dead_count"], 1)

        # Cached search is re-ranked dynamically with hide_dead=1 (no extra upstream fetch!)
        _, sr2 = self.request("GET", f"/tv/api/pansou/search?q={q}&hide_dead=1&sort=quality", user=self.admin)
        self.assertTrue(sr2["ok"])
        self.assertEqual(len(search_calls), 1)
        self.assertEqual(sr2["filtered_dead"], 1)
        self.assertEqual(sr2["total"], 1)
        self.assertEqual(sr2["items"][0]["links"][0]["url"], "https://pan.quark.cn/s/live1")

        # resolve returning expired/invalid message records token in _dead
        _, res = self.request("POST", "/tv/api/pansou/resolve", {"token": "tok_expired_99"}, user=self.admin)
        self.assertFalse(res["ok"])
        self.assertIn("tok_expired_99", self.relay.pansou._dead_keys())


class WatchCalendarTests(RelayHarness):
    selfhost = True

    def setUp(self):
        super().setUp()
        self.now_dt = datetime(2026, 6, 15, 18, 0, 0)
        self.now_ts = self.now_dt.timestamp()
        self.relay.clock = lambda: self.now_ts

    def _call(self, caller, query=None):
        h = _FakeHandler(caller=caller, query=query)
        handled = watchcal.get(h, self.relay, "/api/updates/calendar")
        self.assertTrue(handled)
        return h.status, h.payload

    def test_calendar_collapses_episodes_and_merges_sources(self):
        d_today = self.now_dt.timestamp()
        d_yday = (self.now_dt - timedelta(days=1)).timestamp()
        d_old = (self.now_dt - timedelta(days=20)).timestamp()

        self.relay.library = _FakeLibrary(
            items=[
                {"id": "ep10", "kind": "episode", "show": "漫长的季节", "title": "第10集", "episode": 10, "added": d_today - 300, "source": "s1", "poster": True},
                {"id": "ep11", "kind": "episode", "show": "漫长的季节", "title": "第11集", "episode": 11, "added": d_today - 200, "source": "s1", "poster": True},
                {"id": "ep12", "kind": "episode", "show": "漫长的季节", "title": "第12集", "episode": 12, "added": d_today - 100, "source": "s1", "poster": True},
                {"id": "ep1_y", "kind": "episode", "show": "繁花", "title": "第1集", "episode": 1, "added": d_yday, "source": "s1"},
                {"id": "mv1", "kind": "movie", "title": "奥本海默", "year": 2023, "added": d_today - 500, "source": "s1"},
                {"id": "mv2", "kind": "movie", "title": "老电影", "year": 1999, "added": d_old, "source": "s1"},
            ],
            wishes=[
                {"id": "wish:123", "title": "想看的大片", "subtitle": "想看的到了 · 2025", "source": "library", "got": d_today - 50, "wish": "123", "have": {"item": "mv1"}},
            ],
        )

        # Cached account_feeds row (no network call)
        class _StubFeeds:
            def __init__(self, uid, ts):
                self._cache = {
                    (uid, "bili_dyn"): (ts, [
                        {"site": "bilibili", "id": "BV1xx411c7mD", "title": "UP 更新视频A", "author": "影视飓风", "date": int(ts - 150)},
                        {"site": "bilibili", "id": "BV1yy411c7mE", "title": "UP 更新视频B", "author": "小约翰", "date": int(ts - 250)},
                    ])
                }

        self.relay.account_feeds = _StubFeeds(self.admin, d_today)

        # Stub series/creator rows safely
        orig_series = home._series_rows
        orig_creator = home._creator_rows
        home._series_rows = lambda r, a: [
            {"id": "sr:sr01", "title": "追更番剧", "subtitle": "看到第 2 集 · 共 12 集", "source": "bilibili",
             "art": {"url": "", "ratio": "poster"}, "play": {"kind": "episode", "channel": "sr01", "episode": 2},
             "series": {"done": False}},
        ]
        home._creator_rows = lambda r, a: []
        try:
            caller = Caller(user=self.admin, role="admin")
            status, data = self._call(caller, {"days": "14"})
        finally:
            home._series_rows = orig_series
            home._creator_rows = orig_creator

        self.assertEqual(status, 200)
        self.assertTrue(data["ok"])
        self.assertEqual(len(data["days"]), 2)  # today and yesterday (20d old movie excluded)
        self.assertEqual(data["days"][0]["label"], "今天")
        self.assertTrue(data["days"][0]["is_today"])
        self.assertEqual(data["days"][1]["label"], "昨天")
        self.assertFalse(data["days"][1]["is_today"])

        today_items = data["days"][0]["items"]
        season = next(x for x in today_items if x["title"] == "漫长的季节")
        self.assertEqual(season["subtitle"], "新增 3 集（第 10–12 集）")
        self.assertEqual(season["kind"], "library")
        self.assertEqual(season["play"]["id"], "ep12")

        yday_items = data["days"][1]["items"]
        self.assertEqual(yday_items[0]["title"], "繁花")
        self.assertEqual(yday_items[0]["subtitle"], "第 1 集")

        self.assertEqual(len(data["latest"]), 5)
        self.assertEqual(data["total"], 7)

        # Days clamping
        _, d1 = self._call(caller, {"days": "0"})
        self.assertEqual(len(d1["days"]), 1)
        _, d30 = self._call(caller, {"days": "999"})
        self.assertEqual(len(d30["days"]), 3)  # includes 20d old movie

    def test_calendar_rejects_guest_unauth_and_cloud(self):
        self.assertEqual(self._call(None)[0], 404)
        guest = Caller(user=None, role="guest")
        self.assertEqual(self._call(guest)[0], 404)

        orig_selfhost = self.relay.selfhost
        self.relay.selfhost = None
        try:
            caller = Caller(user=self.admin, role="admin")
            self.assertEqual(self._call(caller)[0], 404)
        finally:
            self.relay.selfhost = orig_selfhost


if __name__ == "__main__":
    unittest.main()
