"""RooTV Combo 8 backend tests: watchstats (#5) + collections (#6)."""

from __future__ import annotations

from datetime import date, datetime, timedelta
import io
import json
import os
import re
import stat
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from server.relay import collections, watchstats


class FakeHandler:
    def __init__(self, caller=None, query: dict | None = None, body: dict | bytes | None = None):
        self._caller_obj = caller
        self._query_map = query or {}
        self.status = None
        self.payload = None
        self.not_found = False
        self._read_body = False
        if body is None:
            raw = b""
        elif isinstance(body, (bytes, bytearray)):
            raw = bytes(body)
        else:
            raw = json.dumps(body, ensure_ascii=False).encode("utf-8")
        self.headers = {"Content-Length": str(len(raw))}
        self.rfile = io.BytesIO(raw)

    def _caller(self):
        return self._caller_obj

    def _query(self):
        return dict(self._query_map)

    def _json(self, payload, status: int = 200):
        self.payload = payload
        self.status = status

    def _not_found(self):
        self.not_found = True
        self.status = 404


class FakeStore:
    def __init__(self, data: dict):
        self._data = data

    def load(self, user: int):
        return self._data.get(user, {})


class FakePcProgress:
    def __init__(self, rows_by_user: dict):
        self._rows = rows_by_user

    def rows(self, user: int):
        return list(self._rows.get(user, []))


class FakeLibrary:
    def __init__(self, items: dict, meta: dict, view_data: dict | None = None):
        self._items = items
        self._meta_map = meta
        self._view_data = view_data or {"movies": [], "shows": []}
        self.meta = SimpleNamespace(get=lambda key: self._meta_map.get(key))

    def item(self, iid: str):
        found = self._items.get(iid)
        return dict(found) if found is not None else None

    def meta_key(self, item: dict) -> str:
        if item.get("kind") == "episode":
            return "s" + str(item.get("show") or "")
        return "m" + str(item["id"])

    def shown(self, item: dict) -> dict:
        return {"name": item.get("title") or item.get("show") or "", "art": item.get("art") or ""}

    def view(self):
        return self._view_data


def _admin(user: int = 1):
    return SimpleNamespace(user=user, guest=False, role="admin")


def _guest():
    return SimpleNamespace(user=None, guest=True, role="guest")


def _ts(dt: datetime) -> float:
    return dt.timestamp()


class WatchStatsPureTests(unittest.TestCase):
    def test_compute_streak(self):
        today = date(2026, 6, 10)
        self.assertEqual(watchstats.compute_streak(set(), today), 0)
        self.assertEqual(watchstats.compute_streak({"2026-06-10"}, today), 1)
        self.assertEqual(
            watchstats.compute_streak({"2026-06-10", "2026-06-09", "2026-06-08"}, today),
            3,
        )
        # No record today, streak ending yesterday still counts
        self.assertEqual(
            watchstats.compute_streak({"2026-06-09", "2026-06-08", "2026-06-06"}, today),
            2,
        )
        # Gap on yesterday and today -> 0
        self.assertEqual(
            watchstats.compute_streak({"2026-06-08", "2026-06-07"}, today),
            0,
        )

    def test_bucket_watch_seconds(self):
        self.assertEqual(watchstats.bucket_watch_seconds(123.7, 3600, done=False), 123)
        self.assertEqual(watchstats.bucket_watch_seconds(50, 3600, done=True), 3600)
        self.assertEqual(watchstats.bucket_watch_seconds(420, 0, done=True), 420)
        self.assertEqual(watchstats.bucket_watch_seconds(-10, 3600, done=False), 0)
        self.assertEqual(watchstats.bucket_watch_seconds(200000, 0, done=False), 86400)
        self.assertEqual(watchstats.bucket_watch_seconds(100, 200000, done=True), 86400)
        self.assertEqual(watchstats.bucket_watch_seconds(float("nan"), float("inf"), done=False), 0)
        self.assertEqual(watchstats.bucket_watch_seconds(True, False, done=False), 0)


class WatchStatsRouteTests(unittest.TestCase):
    def _build_relay(self, now_dt: datetime):
        day0 = now_dt.replace(hour=21, minute=15, second=0, microsecond=0)
        day1 = (now_dt - timedelta(days=1)).replace(hour=9, minute=30, second=0, microsecond=0)
        day2 = (now_dt - timedelta(days=2)).replace(hour=21, minute=45, second=0, microsecond=0)
        day10 = (now_dt - timedelta(days=10)).replace(hour=14, minute=0, second=0, microsecond=0)
        day100 = (now_dt - timedelta(days=100)).replace(hour=20, minute=0, second=0, microsecond=0)

        lib_items = {
            "mv1": {"id": "mv1", "kind": "movie", "title": "盗梦空间", "art": "api/library/art/mv1", "media": {"dur": 8880}},
            "mv2": {"id": "mv2", "kind": "movie", "title": "星际穿越", "art": "api/library/art/mv2", "media": {"dur": 10140}},
        }
        lib_meta = {
            "mmv1": {
                "state": "matched",
                "genres": ["科幻", "悬疑", "动作", "剧情", "冒险", "犯罪", "惊悚", "奇幻", "战争"],
                "directors": ["诺兰"],
                "actors": ["莱昂纳多", "汤姆·哈迪"],
            },
            "mmv2": {
                "state": "matched",
                "genres": ["科幻", "冒险"],
                "directors": ["诺兰"],
                "actors": ["马修·麦康纳", "安妮·海瑟薇"],
            },
        }
        pc_rows = [
            ("lib:mv1", {"site": "library", "title": "盗梦空间", "position": 8870, "duration": 8880, "at": _ts(day0)}),
            ("lib:mv2", {"site": "library", "title": "星际穿越", "position": 3600, "duration": 10140, "done": ["mv2"], "at": _ts(day1)}),
            ("v:bilibili:BV1234567890", {"site": "bilibili", "bvid": "BV1234567890", "title": "科技评测", "position": 600, "duration": 620, "at": _ts(day2), "cover": "https://i0.hdslb.com/bfs/test.jpg"}),
            ("v:youtube:abcdefghijk", {"site": "youtube", "bvid": "abcdefghijk", "title": "Music Mix", "position": 1200, "duration": 3600, "at": _ts(day10)}),
            ("v:qq:dup1", {"site": "qq", "title": "庆余年", "url": "https://v.qq.com/x/cover/abc.html?a=1", "position": 1800, "duration": 2700, "at": _ts(day0)}),
            ("v:unknown:xyz", {"channel": "up99", "title": "神秘视频", "position": 300, "duration": 300, "at": _ts(day100)}),
        ]
        cn_recent = [
            # Duplicate by URL (fragment differs, scheme uppercase) -> ignored
            {"site": "qq", "title": "庆余年 第二季", "url": "HTTPS://v.qq.com/x/cover/abc.html?a=1#frag", "position": 2000, "duration": 2700, "done": True, "at": _ts(day0)},
            # Duplicate by normalized (site, title) -> ignored
            {"site": "qq", "title": "庆 余 年！", "url": "https://v.qq.com/x/cover/other.html", "position": 2000, "duration": 2700, "done": False, "at": _ts(day0)},
            # Unique iqiyi record -> counted
            {"site": "iqiyi", "id": "iq1", "title": "狂飙", "url": "https://www.iqiyi.com/v_123.html", "position": 2690, "duration": 2700, "done": True, "art": "api/cnplat/thumb?u=x", "at": _ts(day0)},
        ]

        return SimpleNamespace(
            selfhost=object(),
            clock=lambda: _ts(now_dt),
            pc_progress=FakePcProgress({1: pc_rows}),
            cnplat=SimpleNamespace(store=FakeStore({1: {"recent": cn_recent}})),
            library=FakeLibrary(lib_items, lib_meta),
            favorites=SimpleNamespace(store=FakeStore({1: {"items": [{}, {}, {}]}})),
            bookmarks=SimpleNamespace(store=FakeStore({1: {"items": [{}, {}]}})),
            playlists=SimpleNamespace(store=FakeStore({1: {"playlists": [{}]}})),
        )

    def test_auth_gating_returns_404(self):
        now_dt = datetime(2026, 6, 10, 22, 0, 0)
        relay = self._build_relay(now_dt)

        # Guest -> 404
        h_guest = FakeHandler(caller=_guest())
        self.assertTrue(watchstats.get(h_guest, relay, "/api/stats/watch"))
        self.assertTrue(h_guest.not_found)

        # Unauthenticated -> 404
        h_none = FakeHandler(caller=None)
        self.assertTrue(watchstats.get(h_none, relay, "/api/stats/watch"))
        self.assertTrue(h_none.not_found)

        # Cloud (selfhost=None) -> 404
        cloud = SimpleNamespace(selfhost=None)
        h_cloud = FakeHandler(caller=_admin())
        self.assertTrue(watchstats.get(h_cloud, cloud, "/api/stats/watch"))
        self.assertTrue(h_cloud.not_found)

        # Non-matching path -> False
        h_other = FakeHandler(caller=_admin())
        self.assertFalse(watchstats.get(h_other, relay, "/api/stats/other"))

    def test_default_30d_dedupe_and_breakdowns(self):
        now_dt = datetime(2026, 6, 10, 22, 0, 0)
        relay = self._build_relay(now_dt)
        h = FakeHandler(caller=_admin(), query={"days": "999"})  # invalid -> default 30
        self.assertTrue(watchstats.get(h, relay, "/api/stats/watch"))
        self.assertEqual(h.status, 200)
        data = h.payload
        self.assertTrue(data["ok"])
        self.assertEqual(data["days"], 30)

        s = data["summary"]
        # Within 30d: mv1(8880,done) + mv2(3600,in-progress! home.finished(3600,10140,True)==False)
        # + bili(620,done) + yt(1200) + qq(1800) + iqiyi(2700,done). Duplicate qq entries excluded!
        self.assertEqual(s["total_items"], 6)
        self.assertEqual(s["total_seconds"], 8880 + 3600 + 620 + 1200 + 1800 + 2700)
        self.assertEqual(s["finished_count"], 3)
        self.assertEqual(s["active_days"], 4)  # day0, day1, day2, day10
        self.assertEqual(s["streak_days"], 3)  # day0, day1, day2
        self.assertEqual(s["favorites_count"], 3)
        self.assertEqual(s["bookmarks_count"], 2)
        self.assertEqual(s["playlists_count"], 1)

        self.assertEqual(len(data["hourly"]), 24)
        self.assertEqual(data["hourly"][21], 4)  # mv1, qq, iqiyi on day0 21:15; bili on day2 21:45
        self.assertEqual(data["hourly"][9], 1)   # mv2
        self.assertEqual(data["hourly"][14], 1)  # yt
        self.assertEqual(len(data["weekdays"]), 7)
        self.assertEqual(sum(data["weekdays"]), 6)

        by_site = {p["site"]: p for p in data["platforms"]}
        self.assertEqual(by_site["library"]["label"], "私人片库")
        self.assertEqual(by_site["library"]["count"], 2)
        self.assertEqual(by_site["library"]["seconds"], 8880 + 3600)
        self.assertEqual(by_site["bilibili"]["label"], "B 站")
        self.assertEqual(by_site["youtube"]["label"], "YouTube")
        self.assertEqual(by_site["qq"]["label"], "腾讯视频")
        self.assertEqual(by_site["qq"]["count"], 1)  # deduped
        self.assertEqual(by_site["iqiyi"]["label"], "爱奇艺")
        self.assertNotIn("other", by_site)  # day100 excluded by 30d window
        self.assertAlmostEqual(sum(p["pct"] for p in data["platforms"]), 100.0, delta=0.3)

        # top_genres capped at 8, 科幻 & 冒险 have count 2
        self.assertEqual(len(data["top_genres"]), 8)
        top_g = {g["name"]: g["count"] for g in data["top_genres"]}
        self.assertEqual(top_g["科幻"], 2)
        self.assertEqual(top_g["冒险"], 2)

        # top_people capped at 8, 诺兰 as 导演 count 2
        self.assertEqual(data["top_people"][0], {"name": "诺兰", "role": "导演", "count": 2})

        # finished_wall sorted desc by at
        wall = data["finished_wall"]
        self.assertEqual(len(wall), 3)
        self.assertTrue(wall[0]["at"] >= wall[1]["at"] >= wall[2]["at"])
        arts = {w["id"]: w["art"] for w in wall}
        self.assertEqual(arts["lib:mv1"], "api/library/art/mv1")
        self.assertEqual(arts["iq1"], "api/cnplat/thumb?u=x")
        self.assertTrue(arts["v:bilibili:BV1234567890"].startswith("api/bili/thumb?"))

    def test_days_all_and_7_and_finished_wall_cap(self):
        now_dt = datetime(2026, 6, 10, 22, 0, 0)
        relay = self._build_relay(now_dt)

        h_all = FakeHandler(caller=_admin(), query={"days": "0"})
        watchstats.get(h_all, relay, "/api/stats/watch")
        self.assertEqual(h_all.payload["days"], 0)
        self.assertEqual(h_all.payload["summary"]["total_items"], 7)  # includes day100 "other"

        h_7 = FakeHandler(caller=_admin(), query={"days": "7"})
        watchstats.get(h_7, relay, "/api/stats/watch")
        self.assertEqual(h_7.payload["days"], 7)
        self.assertEqual(h_7.payload["summary"]["total_items"], 5)  # excludes day10 yt & day100 other

        # Missing optional stores -> 0 counts
        bare = SimpleNamespace(selfhost=object(), clock=lambda: _ts(now_dt))
        h_bare = FakeHandler(caller=_admin())
        watchstats.get(h_bare, bare, "/api/stats/watch")
        self.assertEqual(h_bare.payload["summary"]["favorites_count"], 0)
        self.assertEqual(h_bare.payload["summary"]["bookmarks_count"], 0)
        self.assertEqual(h_bare.payload["summary"]["playlists_count"], 0)

        # finished_wall capped at 24
        many_rows = [
            (f"v:bilibili:BV{i:010d}", {"site": "bilibili", "title": f"Vid {i}", "position": 100, "duration": 100, "at": _ts(now_dt - timedelta(minutes=i))})
            for i in range(30)
        ]
        many_relay = SimpleNamespace(
            selfhost=object(),
            clock=lambda: _ts(now_dt),
            pc_progress=FakePcProgress({1: many_rows}),
        )
        h_many = FakeHandler(caller=_admin())
        watchstats.get(h_many, many_relay, "/api/stats/watch")
        self.assertEqual(len(h_many.payload["finished_wall"]), 24)
        self.assertEqual(h_many.payload["finished_wall"][0]["title"], "Vid 0")


class CollectionsPureTests(unittest.TestCase):
    def test_franchise_stem(self):
        self.assertEqual(collections.franchise_stem("名侦探柯南：黑铁的鱼影"), "名侦探柯南")
        self.assertEqual(collections.franchise_stem("Dune: Part Two"), "Dune")
        self.assertEqual(collections.franchise_stem("指环王：护戒使者"), "指环王")
        self.assertEqual(collections.franchise_stem("Star Wars - A New Hope"), "Star Wars")
        self.assertEqual(collections.franchise_stem("流浪地球2"), "流浪地球")
        self.assertEqual(collections.franchise_stem("无间道 II"), "无间道")
        self.assertEqual(collections.franchise_stem("John Wick 3"), "John Wick")
        self.assertEqual(collections.franchise_stem("Kill Bill Vol. 2"), "Kill Bill")
        self.assertEqual(collections.franchise_stem("神秘电影 第三部"), "神秘电影")
        self.assertEqual(collections.franchise_stem("神秘电影 上篇"), "神秘电影")
        self.assertEqual(collections.franchise_stem("哈利·波特与魔法石"), "哈利·波特")
        self.assertEqual(collections.franchise_stem("哈利·波特与密室"), "哈利·波特")
        # Short head before separator kept intact
        self.assertEqual(collections.franchise_stem("A: Subtitle"), "A: Subtitle")

    def test_auto_franchises(self):
        movies = [
            {"id": "m1", "title": "Dune: Part Two", "year": 2024, "art": "art2"},
            {"id": "m2", "title": "Dune: Part One", "year": 2021, "art": "art1"},
            {"id": "m3", "title": "哈利·波特与魔法石", "year": 2001, "art": "hp1"},
            {"id": "m4", "title": "哈利·波特与密室", "year": 2002, "art": "hp2"},
            {"id": "m5", "title": "哈利·波特与阿兹卡班的囚徒", "year": 2004, "art": "hp3"},
            {"id": "m6", "title": "哈利·波特与火焰杯", "year": 2005, "art": "hp4"},
            {"id": "m7", "title": "哈利·波特与凤凰社", "year": 2007, "art": "hp5"},
            {"id": "m8", "title": "肖申克的救赎", "year": 1994, "art": "solo"},
            # Duplicate id ignored
            {"id": "m8", "title": "肖申克的救赎", "year": 1994, "art": "solo"},
        ]
        frs = collections.auto_franchises(movies)
        self.assertEqual(len(frs), 2)
        # Sorted by count desc
        self.assertEqual(frs[0]["name"], "哈利·波特")
        self.assertEqual(frs[0]["count"], 5)
        self.assertEqual(frs[0]["year_span"], "2001–2007")
        self.assertEqual(len(frs[0]["covers"]), 4)
        self.assertTrue(re.match(r"^fr_[0-9a-f]{10}$", frs[0]["id"]))
        self.assertEqual([it["year"] for it in frs[0]["items"]], [2001, 2002, 2004, 2005, 2007])

        self.assertEqual(frs[1]["name"], "Dune")
        self.assertEqual(frs[1]["count"], 2)
        self.assertEqual(frs[1]["year_span"], "2021–2024")
        self.assertEqual([it["title"] for it in frs[1]["items"]], ["Dune: Part One", "Dune: Part Two"])

    def test_match_smart_rule(self):
        now = 1_700_000_000.0
        movie = {
            "id": "m1",
            "kind": "movie",
            "title": "Test Movie",
            "year": 2022,
            "rating": 8.5,
            "genres": ["科幻", "剧情"],
            "countries": ["美国", "英国"],
            "resolution": "4K",
            "height": 2160,
            "duration": 95 * 60,
            "added": now - 5 * 86400,
        }
        self.assertTrue(collections.match_smart_rule(movie, {"kind": "movie", "min_rating": 8.0}, set(), now))
        self.assertFalse(collections.match_smart_rule(movie, {"kind": "show"}, set(), now))
        self.assertFalse(collections.match_smart_rule(movie, {"min_rating": 9.0}, set(), now))
        self.assertTrue(collections.match_smart_rule(movie, {"genre": "科幻", "country": "英国"}, set(), now))
        self.assertFalse(collections.match_smart_rule(movie, {"genre": "恐怖"}, set(), now))
        self.assertTrue(collections.match_smart_rule(movie, {"resolution": "4K"}, set(), now))
        self.assertFalse(collections.match_smart_rule(movie, {"resolution": "1080P"}, set(), now))
        self.assertTrue(collections.match_smart_rule(movie, {"unwatched_only": True}, set(), now))
        self.assertFalse(collections.match_smart_rule(movie, {"unwatched_only": True}, {"m1"}, now))
        self.assertTrue(collections.match_smart_rule(movie, {"max_minutes": 100}, set(), now))
        self.assertFalse(collections.match_smart_rule(movie, {"max_minutes": 90}, set(), now))
        self.assertTrue(collections.match_smart_rule(movie, {"year_from": 2020, "year_to": 2023}, set(), now))
        self.assertFalse(collections.match_smart_rule(movie, {"year_from": 2023}, set(), now))
        self.assertTrue(collections.match_smart_rule(movie, {"recent_days": 30}, set(), now))
        self.assertFalse(collections.match_smart_rule(movie, {"recent_days": 3}, set(), now))


class CollectionsRouteTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.now = 1_700_000_000.0
        self.relay = self._build_relay()
        self.relay.collections = collections.attach(self.relay)

    def tearDown(self):
        self.tmp.cleanup()

    def _build_relay(self):
        lib_items = {
            "m1": {"id": "m1", "kind": "movie", "title": "指环王：护戒使者", "media": {"dur": 10680}},
            "m2": {"id": "m2", "kind": "movie", "title": "指环王：双塔奇兵", "media": {"dur": 10740}},
            "m3": {"id": "m3", "kind": "movie", "title": "短片小品", "media": {"dur": 5400}},
        }
        view_data = {
            "movies": [
                {
                    "id": "m1", "title": "指环王：护戒使者", "year": 2001, "art": "art1",
                    "added": self.now - 10 * 86400, "height": 2160, "playable": True,
                    "meta": {"state": "matched", "rating": 9.1, "genres": ["奇幻", "冒险"], "countries": ["新西兰"]},
                },
                {
                    "id": "m2", "title": "指环王：双塔奇兵", "year": 2002, "art": "art2",
                    "added": self.now - 60 * 86400, "height": 1080, "playable": True,
                    "meta": {"state": "matched", "rating": 9.2, "genres": ["奇幻"], "countries": ["新西兰"]},
                },
                {
                    "id": "m3", "title": "短片小品", "year": 2024, "art": "art3",
                    "added": self.now - 2 * 86400, "height": 1080, "playable": True,
                    "meta": {"state": "matched", "rating": 7.2, "genres": ["喜剧"], "countries": ["中国大陆"]},
                },
            ],
            "shows": [
                {
                    "id": "sh1", "title": "权力的游戏", "year": 2011, "art": "art_sh1",
                    "added": self.now - 5 * 86400, "playable": True,
                    "episodes": [{"id": "ep1", "height": 2160}],
                    "meta": {"state": "matched", "rating": 9.4, "genres": ["奇幻", "剧情"], "countries": ["美国"]},
                },
            ],
        }
        pc_rows = [
            ("lib:m1", {"site": "library", "position": 10675, "duration": 10680, "at": self.now - 86400}),
        ]
        return SimpleNamespace(
            selfhost=object(),
            accounts=SimpleNamespace(path=self.root / "accounts.db"),
            clock=lambda: self.now,
            library=FakeLibrary(lib_items, {}, view_data=view_data),
            pc_progress=FakePcProgress({1: pc_rows}),
        )

    def test_auth_gating_and_attach_cloud(self):
        cloud = SimpleNamespace(selfhost=None, accounts=None)
        self.assertIsNone(collections.attach(cloud))

        for path, method in (
            ("/api/collections", collections.get),
            ("/api/collections/create", collections.post),
            ("/api/collections/delete", collections.post),
        ):
            for caller in (_guest(), None):
                h = FakeHandler(caller=caller, body={"name": "X"})
                self.assertTrue(method(h, self.relay, path))
                self.assertTrue(h.not_found)

    def test_builtin_and_custom_crud_perms_and_cap(self):
        # Initial GET: franchise + 4 built-in smart rules
        h = FakeHandler(caller=_admin())
        self.assertTrue(collections.get(h, self.relay, "/api/collections"))
        self.assertEqual(h.status, 200)
        data = h.payload
        self.assertEqual(len(data["franchises"]), 1)
        self.assertEqual(data["franchises"][0]["name"], "指环王")
        self.assertEqual(data["franchises"][0]["count"], 2)

        smart = {s["id"]: s for s in data["smart"]}
        self.assertEqual(smart["bi_high_rated"]["count"], 3)  # m1, m2, sh1
        self.assertEqual(smart["bi_unwatched_movies"]["count"], 2)  # m2, m3 (m1 watched)
        self.assertEqual(smart["bi_short_movies"]["count"], 1)  # m3 (90m <= 100m)
        self.assertEqual(smart["bi_recent_30d"]["count"], 3)  # m1, m3, sh1
        self.assertTrue(all(smart[k]["builtin"] for k in collections.BUILTIN_IDS))

        # Cannot delete built-in rule -> 400
        h_del_bi = FakeHandler(caller=_admin(), body={"id": "bi_high_rated"})
        collections.post(h_del_bi, self.relay, "/api/collections/delete")
        self.assertEqual(h_del_bi.status, 400)
        self.assertFalse(h_del_bi.payload["ok"])
        self.assertTrue(h_del_bi._read_body)

        # Create custom rule
        h_create = FakeHandler(
            caller=_admin(),
            body={"name": "4K 奇幻", "resolution": "4K", "genre": "奇幻"},
        )
        collections.post(h_create, self.relay, "/api/collections/create")
        self.assertEqual(h_create.status, 200)
        self.assertTrue(h_create._read_body)
        rule_obj = h_create.payload["rule"]
        rid = rule_obj["id"]
        self.assertTrue(re.match(r"^sc_[0-9a-f]{8}$", rid))
        self.assertFalse(rule_obj["builtin"])

        # File permissions 0o600
        store_path = self.root / "smart-collections.json"
        self.assertTrue(store_path.exists())
        mode = stat.S_IMODE(os.stat(store_path).st_mode)
        self.assertEqual(mode, 0o600)

        # GET reflects custom rule matches (m1 + sh1)
        h_get2 = FakeHandler(caller=_admin())
        collections.get(h_get2, self.relay, "/api/collections")
        custom_entry = next(s for s in h_get2.payload["smart"] if s["id"] == rid)
        self.assertEqual(custom_entry["count"], 2)
        self.assertEqual({it["id"] for it in custom_entry["items"]}, {"m1", "sh1"})

        # Delete custom rule
        h_del = FakeHandler(caller=_admin(), body={"id": rid})
        collections.post(h_del, self.relay, "/api/collections/delete")
        self.assertEqual(h_del.status, 200)
        self.assertTrue(h_del.payload["ok"])

        # Deleting missing rule -> 404
        h_del_miss = FakeHandler(caller=_admin(), body={"id": rid})
        collections.post(h_del_miss, self.relay, "/api/collections/delete")
        self.assertEqual(h_del_miss.status, 404)

        # Cap of 30 rules
        for i in range(30):
            hc = FakeHandler(caller=_admin(), body={"name": f"Rule {i}", "min_rating": 5.0})
            collections.post(hc, self.relay, "/api/collections/create")
            self.assertEqual(hc.status, 200)
        h_over = FakeHandler(caller=_admin(), body={"name": "Rule 30"})
        collections.post(h_over, self.relay, "/api/collections/create")
        self.assertEqual(h_over.status, 400)
        self.assertFalse(h_over.payload["ok"])

    def test_collections_and_watchstats_hidden_and_kids_filters(self):
        from server.relay import vault as vault_mod

        hidden = vault_mod.expand_item_hashes("lib:m1", "指环王：护戒使者")
        colls = collections.Collections(self.relay, self.root / "smart-collections.json", clock=lambda: self.now)
        res = colls.list_all(_admin(), hidden_hashes=hidden)
        all_smart_ids = {it["id"] for s in res["smart"] for it in s["items"]}
        self.assertNotIn("m1", all_smart_ids)

        kids_res = colls.list_all(_admin(), kids_tags={"动画"})
        kids_ids = {it["id"] for s in kids_res["smart"] for it in s["items"]}
        self.assertNotIn("m1", kids_ids)

        st = watchstats.stats(self.relay, _admin(), days=0, hidden_hashes=hidden)
        wall_ids = {it["id"] for it in st["finished_wall"]}
        self.assertNotIn("lib:m1", wall_ids)


if __name__ == "__main__":
    unittest.main()
