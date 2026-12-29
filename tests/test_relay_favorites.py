"""Video favorites (server/relay/favorites.py): local storage, Bilibili folders & write-back, YouTube watchlater/liked."""

from __future__ import annotations

import os
import stat
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from server.relay import favorites, youtube, ytnode

from test_relay_bililogin import JCT, MID, SESSDATA, FakeBili, RelayHarness


class FakeClock:
    def __init__(self, start=1000.0):
        self.t = start

    def __call__(self):
        return self.t


class FavBili(FakeBili):
    def __init__(self):
        super().__init__()
        self.folders = [
            {"id": 1001, "title": "默认收藏夹", "media_count": 2},
            {"id": 1002, "title": "技术学习", "media_count": 1},
        ]
        self.folder_pages = {
            ("1001", 1): {
                "has_more": True,
                "medias": [
                    {"type": 2, "attr": 0, "bvid": "BV1fav000001", "title": "收藏视频一", "duration": 180,
                     "cover": "http://i0.hdslb.com/bfs/archive/f1.jpg", "fav_time": 1760000100,
                     "upper": {"mid": 2001, "name": "UP甲", "face": "https://i0.hdslb.com/bfs/face/a.jpg"},
                     "cnt_info": {"play": 1200, "thumb_up": 55}},
                    {"type": 2, "attr": 9, "bvid": "BV1bad000001", "title": "已失效视频", "duration": 10},
                ],
            },
            ("1001", 2): {
                "has_more": False,
                "medias": [
                    {"type": 2, "attr": 0, "bvid": "BV1fav000002", "title": "收藏视频二", "duration": 240,
                     "cover": "http://i0.hdslb.com/bfs/archive/f2.jpg", "fav_time": 1760000050,
                     "upper": {"mid": 2002, "name": "UP乙", "face": ""},
                     "cnt_info": {"play": 500, "thumb_up": 10}},
                ],
            },
            ("1002", 1): {
                "has_more": False,
                "medias": [
                    {"type": 2, "attr": 0, "bvid": "BV1fav000003", "title": "Python 教程", "duration": 600,
                     "cover": "http://i0.hdslb.com/bfs/archive/f3.jpg", "fav_time": 1760000200,
                     "upper": {"mid": 2003, "name": "UP丙", "face": ""},
                     "cnt_info": {"play": 8000, "thumb_up": 300}},
                ],
            },
        }
        self.deal_code = 0
        self.view_aid = 987654
        self.liked_code = 0

    def __call__(self, url, cookie="", data=None, timeout=None):
        if "/x/space/like/video" in url:
            self.calls.append((url, cookie, data))
            if self.liked_code != 0:
                return {"code": self.liked_code, "data": {}}, {}
            return {
                "code": 0,
                "data": {
                    "list": [
                        {"bvid": "BV1like00001", "title": "赞过的视频一", "duration": 150,
                         "pic": "http://i0.hdslb.com/bfs/archive/l1.jpg", "pubdate": 1760000300,
                         "owner": {"mid": 3001, "name": "UP丁", "face": "https://i0.hdslb.com/bfs/face/d.jpg"},
                         "stat": {"view": 9999, "like": 888}},
                    ],
                },
            }, {}
        if "/x/v3/fav/folder/created/list-all" in url:
            self.calls.append((url, cookie, data))
            return {"code": 0, "data": {"list": self.folders}}, {}
        if "/x/v3/fav/resource/list" in url:
            self.calls.append((url, cookie, data))
            mid = url.split("media_id=")[1].split("&")[0]
            pn = int(url.split("pn=")[1].split("&")[0])
            return {"code": 0, "data": self.folder_pages.get((mid, pn), {"has_more": False, "medias": []})}, {}
        if "/x/web-interface/view" in url:
            self.calls.append((url, cookie, data))
            return {"code": 0, "data": {"aid": self.view_aid}}, {}
        if "/x/v3/fav/resource/deal" in url:
            self.calls.append((url, cookie, data))
            return {"code": self.deal_code, "data": {}}, {}
        return super().__call__(url, cookie=cookie, data=data, timeout=timeout)


class FakeYt:
    def __init__(self):
        self.calls = []
        self.error = None

    def feed(self, kind, limit=30, start=1):
        self.calls.append((kind, limit, start))
        if self.error is not None:
            raise self.error
        if start == 1:
            return [
                {"id": f"yt{kind[:2]}00000{i:02d}"[:11], "title": f"{kind} 视频 {i}",
                 "channel": "TestCh", "channel_id": "UC" + "a" * 22, "duration": 120 + i, "views": 100 * i}
                for i in range(1, 3)
            ]
        return [
            {"id": f"yt{kind[:2]}p2000{i:02d}"[:11], "title": f"{kind} 第二页 {i}",
             "channel": "TestCh", "channel_id": "UC" + "a" * 22, "duration": 220 + i, "views": 200 * i}
            for i in range(1, 2)
        ]


class FavoritesTests(RelayHarness):
    selfhost = True

    def setUp(self):
        super().setUp()
        self.clock = FakeClock(1760001000.0)
        self.fake = FavBili()
        self.relay.bili_accounts.fetch = self.fake
        self.yt = FakeYt()
        self.relay.clients["youtube"] = self.yt
        self.relay.youtube_kind = "local"
        self.relay.favorites.background = False
        self.relay.favorites.clock = self.clock
        self.relay.favorites.monotonic = self.mono
        self.relay.account_feeds.yt_cookies = lambda: True

    def login_bili(self, user_id):
        self.relay.bili_accounts._save(user_id, {
            "user": user_id,
            "cookies": {"SESSDATA": SESSDATA, "bili_jct": JCT, "DedeUserID": MID},
            "profile": {"mid": MID, "name": "测试用户", "face": "", "vip": False},
            "saved_at": 1760000000,
            "invalid": False,
        })

    def test_youtube_feed_kinds_registered(self):
        self.assertEqual(ytnode.FEEDS["watchlater"], ":ytwatchlater")
        self.assertEqual(ytnode.FEEDS["liked"], ":ytfav")
        self.assertIn("watchlater", youtube.FEED_KINDS)
        self.assertIn("liked", youtube.FEED_KINDS)

    def test_local_toggle_dedupe_ordering_isolation_mode_and_forget(self):
        s1, r1 = self.request("POST", "/tv/api/favorites/toggle", {
            "item": {"source": "youtube", "id": "dQw4w9WgXcQ", "title": "First",
                     "play": {"kind": "feed", "site": "youtube", "id": "dQw4w9WgXcQ"}}
        }, user=self.admin)
        self.assertEqual(s1, 200)
        self.assertTrue(r1["ok"] and r1["saved"] and r1["added"])
        self.assertEqual(r1["key"], "youtube:dQw4w9WgXcQ")

        s2, r2 = self.request("POST", "/tv/api/favorites/toggle", {
            "item": {"source": "library", "id": "lib001", "title": "Movie",
                     "play": {"kind": "library", "id": "lib001"}}
        }, user=self.admin)
        self.assertEqual(s2, 200)
        self.assertTrue(r2["saved"])

        # Re-add first moves it to front without duplicating
        s3, r3 = self.request("POST", "/tv/api/favorites/toggle", {
            "action": "add",
            "item": {"source": "youtube", "id": "dQw4w9WgXcQ", "title": "First Updated",
                     "play": {"kind": "feed", "site": "youtube", "id": "dQw4w9WgXcQ"}}
        }, user=self.admin)
        self.assertEqual(s3, 200)
        self.assertEqual(r3["count"], 2)

        _, lst1 = self.request("GET", "/tv/api/favorites", user=self.admin)
        self.assertEqual(lst1["keys"], ["youtube:dQw4w9WgXcQ", "library:lib001"])
        self.assertEqual(lst1["items"][0]["title"], "First Updated")

        # Per-user isolation
        _, lst2 = self.request("GET", "/tv/api/favorites", user=self.kid)
        self.assertEqual(lst2["items"], [])

        # File permission is 0600
        fpath = self.relay.favorites.store.path(self.admin)
        self.assertTrue(fpath.exists())
        self.assertEqual(stat.S_IMODE(os.stat(fpath).st_mode), 0o600)

        # Toggle removes it
        _, rem = self.request("POST", "/tv/api/favorites/toggle", {
            "item": {"source": "youtube", "id": "dQw4w9WgXcQ", "title": "First Updated"}
        }, user=self.admin)
        self.assertFalse(rem["saved"])
        _, lst1b = self.request("GET", "/tv/api/favorites", user=self.admin)
        self.assertEqual(lst1b["keys"], ["library:lib001"])

        # forget() removes user file and clears caches
        self.relay.favorites.forget(self.admin)
        self.assertFalse(fpath.exists())
        _, lst_after = self.request("GET", "/tv/api/favorites", user=self.admin)
        self.assertEqual(lst_after["items"], [])
        self.assert_no_leak()

    def test_bilibili_writeback_and_settings_and_folders(self):
        self.login_bili(self.admin)

        # Default bili_sync=True, add writes back using resolved aid and first folder
        _, r1 = self.request("POST", "/tv/api/favorites/toggle", {
            "item": {"source": "bilibili", "id": "BV1fav000009", "title": "Test Bili",
                     "play": {"kind": "feed", "site": "bilibili", "id": "BV1fav000009"}}
        }, user=self.admin)
        self.assertTrue(r1["saved"])
        self.assertTrue(r1["bili_synced"])
        deal_calls = [c for c in self.fake.calls if "/x/v3/fav/resource/deal" in c[0]]
        self.assertEqual(len(deal_calls), 1)
        self.assertEqual(deal_calls[0][2]["rid"], 987654)
        self.assertEqual(deal_calls[0][2]["type"], 2)
        self.assertEqual(deal_calls[0][2]["add_media_ids"], "1001")
        self.assertEqual(deal_calls[0][2]["csrf"], JCT)

        # Code 11201/11202 still count as synced
        self.fake.deal_code = 11202
        _, r2 = self.request("POST", "/tv/api/favorites/toggle", {
            "item": {"source": "bilibili", "id": "BV1fav000009", "title": "Test Bili"}
        }, user=self.admin)
        self.assertFalse(r2["saved"])
        self.assertTrue(r2["bili_synced"])

        # Switch folder & turn off sync
        _, s_res = self.request("POST", "/tv/api/favorites/settings",
                                {"bili_sync": False, "bili_folder": "1002"}, user=self.admin)
        self.assertTrue(s_res["ok"])
        self.assertEqual(s_res["settings"], {"bili_sync": False, "bili_folder": "1002"})
        deal_before = len([c for c in self.fake.calls if "/x/v3/fav/resource/deal" in c[0]])
        _, r3 = self.request("POST", "/tv/api/favorites/toggle", {
            "item": {"source": "bilibili", "id": "BV1fav000010", "title": "Local Only"}
        }, user=self.admin)
        self.assertTrue(r3["saved"])
        self.assertIsNone(r3["bili_synced"])
        self.assertEqual(len([c for c in self.fake.calls if "/x/v3/fav/resource/deal" in c[0]]), deal_before)

        # Browse Bilibili favorite folder page 1 & page 2 & cooldown
        _, p1 = self.request("GET", "/tv/api/favorites/bilibili?page=1", user=self.admin)
        self.assertEqual(p1["state"], "ready")
        self.assertEqual(p1["folder"], "1002")  # uses saved default folder
        self.assertEqual(len(p1["items"]), 1)
        self.assertEqual(p1["items"][0]["title"], "Python 教程")

        _, f1 = self.request("GET", "/tv/api/favorites/bilibili?folder=1001&page=1", user=self.admin)
        self.assertEqual(f1["folder"], "1001")
        self.assertTrue(f1["more"])
        self.assertEqual([x["play"]["id"] for x in f1["items"]], ["BV1fav000001"])

        _, f1_cool = self.request("GET", "/tv/api/favorites/bilibili?folder=1001&page=1&fresh=1", user=self.admin)
        self.assertGreater(f1_cool.get("cooldown", 0), 0)

        _, f2 = self.request("GET", "/tv/api/favorites/bilibili?folder=1001&page=2", user=self.admin)
        self.assertFalse(f2["more"])
        self.assertEqual([x["play"]["id"] for x in f2["items"]], ["BV1fav000002"])
        self.assert_no_leak()

    def test_youtube_favorites_pagination_cooldown_and_admin_gate(self):
        with mock.patch.object(self.relay.favorites, "_yt_cookies", return_value=True):
            # Non-admin gets hidden
            _, non_admin = self.request("GET", "/tv/api/favorites/youtube?kind=watchlater", user=self.kid)
            self.assertEqual(non_admin["state"], "hidden")

            # Admin watchlater page 1
            _, p1 = self.request("GET", "/tv/api/favorites/youtube?kind=watchlater&page=1", user=self.admin)
            self.assertEqual(p1["state"], "ready")
            self.assertTrue(p1["more"])
            self.assertEqual(len(p1["items"]), 2)
            self.assertEqual(self.yt.calls[-1], ("watchlater", favorites.YT_FAV_N, 1))

            # Fresh within cooldown returns cached with cooldown
            _, cool = self.request("GET", "/tv/api/favorites/youtube?kind=watchlater&page=1&fresh=1", user=self.admin)
            self.assertGreater(cool.get("cooldown", 0), 0)

            # Page 2 fetches with start = YT_FAV_N + 1
            _, p2 = self.request("GET", "/tv/api/favorites/youtube?kind=watchlater&page=2", user=self.admin)
            self.assertEqual(p2["state"], "ready")
            self.assertEqual(len(p2["items"]), 1)
            self.assertEqual(self.yt.calls[-1], ("watchlater", favorites.YT_FAV_MORE_N, favorites.YT_FAV_N + 1))

            # Liked tab works independently
            _, liked = self.request("GET", "/tv/api/favorites/youtube?kind=liked&page=1", user=self.admin)
            self.assertEqual(liked["state"], "ready")
            self.assertEqual(liked["kind"], "liked")
            self.assertEqual(len(liked["items"]), 2)

    def test_bilibili_liked_cooldown_privacy_and_auth(self):
        # Unauthenticated returns 404
        s_unauth, _ = self.request("GET", "/tv/api/favorites/bilibili/liked", user=None)
        self.assertEqual(s_unauth, 404)

        # Logged out of Bilibili returns login state
        _, need = self.request("GET", "/tv/api/favorites/bilibili/liked", user=self.admin)
        self.assertEqual(need["state"], "login")

        self.login_bili(self.admin)
        _, ok = self.request("GET", "/tv/api/favorites/bilibili/liked", user=self.admin)
        self.assertTrue(ok["ok"])
        self.assertEqual(ok["state"], "ready")
        self.assertEqual([x["play"]["id"] for x in ok["items"]], ["BV1like00001"])
        self.assertEqual(ok["items"][0]["title"], "赞过的视频一")

        # Cooldown within FRESH_GAP_S
        _, cool = self.request("GET", "/tv/api/favorites/bilibili/liked?fresh=1", user=self.admin)
        self.assertGreater(cool.get("cooldown", 0), 0)

        # Privacy code 53013 after cooldown returns friendly hint
        self.mono.t += favorites.FRESH_GAP_S + 1
        self.fake.liked_code = 53013
        _, priv = self.request("GET", "/tv/api/favorites/bilibili/liked?fresh=1", user=self.admin)
        self.assertEqual(priv["state"], "error")
        self.assertIn("公开最近点赞的视频", priv["message"])

    def test_unauthenticated_returns_404(self):
        s_unauth, _ = self.request("GET", "/tv/api/favorites", user=None)
        self.assertEqual(s_unauth, 404)


class FavoritesCloudTests(RelayHarness):
    selfhost = False

    def test_cloud_mode_returns_404(self):
        self.assertIsNone(self.relay.favorites)
        s1, _ = self.request("GET", "/tv/api/favorites", user=self.admin)
        s2, _ = self.request("POST", "/tv/api/favorites/toggle",
                             {"item": {"source": "youtube", "id": "dQw4w9WgXcQ", "title": "X"}}, user=self.admin)
        self.assertEqual(s1, 404)
        self.assertEqual(s2, 404)


if __name__ == "__main__":
    unittest.main()
