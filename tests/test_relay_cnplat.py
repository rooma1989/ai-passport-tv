"""Youku / Tencent Video / iQIYI / MangoTV (server/relay/cnplat.py): normalizers, cookie isolation, catalog/search/history/favorites/home/thumb."""

from __future__ import annotations

import os
import stat
import sys
import threading
import time
import unittest
import urllib.parse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from server.relay import cnplat

from test_relay_bililogin import RelayHarness


class FakeClock:
    def __init__(self, start=1000.0):
        self.t = start

    def __call__(self):
        return self.t


class FakeCNHttp:
    def __init__(self):
        self.calls = []
        self.yk_hist_ret = ["SUCCESS::调用成功"]
        self.qq_hist_ret = 0
        self.qq_fav_ret = 0
        self.hist_delay = 0.0
        self.hist_gate: threading.Event | None = None

    def __call__(self, url, data=None, headers=None):
        self.calls.append((url, data))
        if "acs.youku.com/h5/mtop.youku.playlog.open.get" in url:
            if self.hist_gate is not None:
                self.hist_gate.wait(timeout=3.0)
            if self.hist_delay:
                time.sleep(self.hist_delay)
            return {
                "ret": self.yk_hist_ret,
                "data": {
                    "dataList": [
                        {
                            "showName": "疾风劲草",
                            "showId": "ykshow1",
                            "videoId": "XNjU5MTQ3Nzc5Mg==",
                            "displayTitle": "疾风劲草 第02集",
                            "deviceName": "电脑",
                            "showVimg": "http://m.ykimg.com/050E00006B128F08.jpg",
                            "point": 540,
                            "duration": 2518,
                            "completed": 0,
                            "lastUpdate": 1760002000000,
                        },
                        {
                            "showName": "更早的剧",
                            "showId": "ykshow0",
                            "videoId": "XNjAwMDAwMDAwMA==",
                            "displayTitle": "第01集",
                            "point": 2400,
                            "duration": 2400,
                            "completed": 1,
                            "lastUpdate": 1760001000,
                        },
                    ],
                },
            }
        if "trpc.universal_backend_service.video_list.VideoListService/getAlbumList" in url:
            return {
                "ret": self.qq_fav_ret,
                "data": {
                    "has_next": True,
                    "list": [
                        {
                            "attent_key": "att1",
                            "asset_id": "mzc001",
                            "asset_type": 2,
                            "title": "庆余年第二季",
                            "second_title": "更新至36集",
                            "cover": "https://vcover-vt-pic.puui.qpic.cn/fav1.jpg",
                            "mark_label_list": [{"prime_text": "VIP"}],
                            "extra": {"has_update": True, "update_time": 1760004000},
                        },
                        {
                            "attent_key": "short_block",
                            "asset_id": "vshort",
                            "asset_type": 1,
                            "title": "收藏过的短视频",
                            "guide_info": {"enable_guide": True},
                        },
                        {
                            "attent_key": "removed1",
                            "asset_id": "mzc_rm",
                            "asset_type": 2,
                            "title": "已下架",
                            "is_removed": True,
                        },
                        {
                            "attent_key": "bad_url",
                            "asset_id": "mzc_bad",
                            "asset_type": 2,
                            "title": "坏链",
                            "url": "javascript:alert(1)",
                        },
                    ],
                },
            }
        if "trpc.video_history.interface_server.InterfaceService/GetList" in url:
            if self.hist_gate is not None:
                self.hist_gate.wait(timeout=3.0)
            if self.hist_delay:
                time.sleep(self.hist_delay)
            return {
                "ret": self.qq_hist_ret,
                "data": {
                    "has_next": True,
                    "msgs": [
                        {
                            "msg": {"record_id": "rec1", "cid": "mzc001", "vid": "v001", "video_time": 300, "view_date": 1760003000},
                            "poster": {"series_title": "庆余年", "content_title": "第05集", "video_duration": 2700,
                                       "image_url": "https://vcover-vt-pic.puui.qpic.cn/a.jpg",
                                       "web_url": "https://v.qq.com/x/cover/mzc001/v001.html"},
                        },
                    ],
                },
            }
        if "pbaccess.video.qq.com" in url:
            kw = (data or {}).get("query") or "热播电视剧"
            return {
                "data": {
                    "normalList": {
                        "totalNum": 40,
                        "itemList": [
                            {
                                "doc": {"id": f"mzc_{kw}", "dataType": 2},
                                "videoInfo": {
                                    "title": f"<em>庆余年</em>·{kw}",
                                    "subTitle": "与范闲再探庙堂江湖",
                                    "year": "2024",
                                    "typeName": "电视剧",
                                    "area": "内地",
                                    "imgUrl": "https://vcover-vt-pic.puui.qpic.cn/vcover_vt_pic/0/abc/260",
                                    "episodeSites": [
                                        {
                                            "enName": "qq",
                                            "episodeInfoList": [
                                                {"title": "01", "url": f"https://v.qq.com/x/cover/mzc_{kw}/ep1.html", "vip": False},
                                                {"title": "02", "url": f"https://v.qq.com/x/cover/mzc_{kw}/ep2.html", "vip": True},
                                                {"title": "bad", "url": "javascript:alert(1)"},
                                            ],
                                        },
                                    ],
                                },
                            },
                        ],
                    },
                },
            }
        if "search.youku.com" in url:
            return {
                "more": True,
                "pageComponentList": [
                    {
                        "commonData": {
                            "showId": "yk_old",
                            "episodeTotal": 20,
                            "feature": "2021 · 电视剧 · 中国",
                            "titleDTO": {"displayName": "旧剧"},
                            "posterDTO": {
                                "vThumbUrl": "http://r1.ykimg.com/old.jpg",
                                "reputation": 7.5,
                            },
                            "leftButtonDTO": {
                                "action": {"value": "https://v.youku.com/v_show/id_XMTExMQ==.html"},
                            },
                        },
                    },
                    {
                        "commonData": {
                            "showId": "yk001",
                            "episodeTotal": 40,
                            "feature": "2025 · 电视剧 · 中国",
                            "titleDTO": {"displayName": "藏海传"},
                            "posterDTO": {
                                "vThumbUrl": "http://r1.ykimg.com/05260000682EB1F413EFA310F58EF142",
                                "reputation": 8.7,
                                "iconCorner": {"tagText": "独播"},
                            },
                            "leftButtonDTO": {
                                "action": {"value": "https://v.youku.com/v_show/id_XNjQ3Nzc2ODgwOA==.html"},
                            },
                        },
                    },
                    {
                        "commonData": {
                            "showId": "bad01",
                            "titleDTO": {"displayName": "坏链"},
                            "leftButtonDTO": {"action": {"value": "https://evil.example/v.html"}},
                        },
                    },
                ],
            }
        if "pcw-api.iqiyi.com/search/video/videolists" in url:
            qs = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)
            mode = (qs.get("mode") or ["11"])[0]
            return {
                "code": "A00000",
                "data": {
                    "total": 100,
                    "list": [
                        {
                            "albumId": f"iq_{mode}_1",
                            "name": f"爱奇艺热剧_{mode}",
                            "playUrl": "http://www.iqiyi.com/v_12345abc.html",
                            "imageUrl": "http://pic1.iqiyipic.com/image/20261222/a.jpg",
                            "issueTime": 1760000000000,
                            "score": 8.4,
                            "payMark": 1,
                            "focus": "高能悬疑",
                            "categories": [{"name": "悬疑"}, {"name": "犯罪"}],
                            "videoCount": 24,
                        },
                        {
                            "albumId": "iq_bad",
                            "name": "坏链爱奇艺",
                            "playUrl": "https://evil.example/iq.html",
                        },
                    ],
                },
            }
        if "search.video.iqiyi.com/o" in url:
            return {
                "data": {
                    "code": 0,
                    "result_num": 50,
                    "docinfos": [
                        {
                            "doc_id": "d1",
                            "albumDocInfo": {
                                "albumId": 123456,
                                "albumTitle": "狂飙",
                                "albumLink": "http://www.iqiyi.com/a_kuangbiao.html",
                                "albumVImage": "http://pic8.iqiyipic.com/image/kb.jpg",
                                "releaseDate": "20230114",
                                "channel": "电视剧,2",
                                "region": "内地",
                                "isPurchase": 1,
                                "tvFocus": "扫黑风暴",
                                "itemTotalNumber": 39,
                                "videoinfos": [
                                    {"itemTitle": "狂飙 第1集", "itemNumber": 1, "itemLink": "http://www.iqiyi.com/v_kb1.html"},
                                    {"itemTitle": "bad", "itemNumber": 2, "itemLink": "javascript:alert(1)"},
                                ],
                            },
                        },
                    ],
                },
            }
        if "pianku.api.mgtv.com/rider/list/pcweb/v3" in url:
            qs = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)
            sort = (qs.get("sort") or ["c2"])[0]
            return {
                "code": 200,
                "data": {
                    "hasMore": True,
                    "hitDocs": [
                        {
                            "clipId": f"9126{sort[-1]}",
                            "playPartId": "24871825",
                            "title": f"芒果热剧_{sort}",
                            "img": "https://1img.hitv.com/preview/a.jpg",
                            "subtitle": "白鹿,王鹤棣",
                            "year": "2026",
                            "zhihuScore": "8.1",
                            "rightCorner": {"text": "VIP"},
                            "kind": ["言情", "都市"],
                            "updateInfo": "全24集",
                        },
                        {
                            "clipId": "bad",
                            "playUrl": "https://evil.example/mg.html",
                            "title": "坏链芒果",
                        },
                    ],
                },
            }
        if "mobileso.bz.mgtv.com/pc/suggest/v1" in url:
            return {
                "code": 200,
                "data": {
                    "suggest": [
                        {
                            "title": "歌手2026",
                            "type": 4,
                            "typeName": "节目",
                            "img": "https://0img.hitv.com/preview/singer.jpg",
                            "url": "//www.mgtv.com/h/867929.html?fpa=se",
                            "videoList": [
                                {"title": "第1期", "url": "//www.mgtv.com/b/867929/24381902.html?fpa=se"},
                                {"title": "bad", "url": "https://evil.example/v.html"},
                            ],
                        },
                        {
                            "cid": 598410,
                            "showTitle": "以爱为营 卫视版",
                            "title": "以爱为营 卫视版",
                        },
                        {
                            "cid": 0,
                            "title": "无链接热词",
                        },
                    ],
                },
            }
        raise AssertionError(f"unexpected url: {url}")


class PureCNPlatTests(unittest.TestCase):
    def test_thumb_and_platform_url_validation(self):
        self.assertTrue(cnplat.good_thumb_url("https://vcover-vt-pic.puui.qpic.cn/a.jpg"))
        self.assertTrue(cnplat.good_thumb_url("http://r1.ykimg.com/0526.jpg"))
        self.assertTrue(cnplat.good_thumb_url("http://pic6.iqiyipic.com/image/a.jpg"))
        self.assertTrue(cnplat.good_thumb_url("https://1img.hitv.com/preview/a.jpg"))
        self.assertTrue(cnplat.good_thumb_url("https://i.mgtv.com/a.jpg"))
        self.assertFalse(cnplat.good_thumb_url("https://evil.example/a.jpg"))
        self.assertFalse(cnplat.good_thumb_url("javascript:alert(1)"))

        self.assertTrue(cnplat.safe_platform_url("qq", "https://v.qq.com/x/cover/abc.html"))
        self.assertFalse(cnplat.safe_platform_url("qq", "https://v.youku.com/v_show/id_x.html"))
        self.assertTrue(cnplat.safe_platform_url("youku", "https://v.youku.com/v_show/id_x.html"))
        self.assertFalse(cnplat.safe_platform_url("youku", "https://evil.example/x.html"))
        self.assertTrue(cnplat.safe_platform_url("iqiyi", "https://www.iqiyi.com/v_123abc.html"))
        self.assertFalse(cnplat.safe_platform_url("iqiyi", "https://www.mgtv.com/b/1/2.html"))
        self.assertTrue(cnplat.safe_platform_url("mgtv", "https://www.mgtv.com/b/912602/24871825.html"))
        self.assertTrue(cnplat.safe_platform_url("mgtv", "//www.mgtv.com/h/867929.html"))
        self.assertFalse(cnplat.safe_platform_url("mgtv", "https://evil.example/b/1/2.html"))

    def test_filter_netscape_cookies_keeps_only_matching_domain(self):
        raw = "\n".join([
            "# Netscape HTTP Cookie File",
            ".qq.com\tTRUE\t/\tTRUE\t1900000000\tvqq_vusession\tabc123",
            ".v.qq.com\tTRUE\t/\tTRUE\t1900000000\tuin\to12345",
            ".evil.com\tTRUE\t/\tTRUE\t1900000000\tsecret\txyz",
        ])
        filtered, count = cnplat.filter_netscape_cookies("qq", raw)
        self.assertEqual(count, 2)
        self.assertIn("vqq_vusession", filtered)
        self.assertNotIn("evil.com", filtered)

        raw_iq = ".iqiyi.com\tTRUE\t/\tTRUE\t1900000000\tP00001\tiqtok\n.evil.com\tTRUE\t/\tTRUE\t0\tx\ty\n"
        iq_f, iq_c = cnplat.filter_netscape_cookies("iqiyi", raw_iq)
        self.assertEqual(iq_c, 1)
        self.assertIn("P00001", iq_f)
        self.assertNotIn("evil.com", iq_f)

        raw_mg = ".mgtv.com\tTRUE\t/\tTRUE\t1900000000\tHDCN\tmgtok\n.evil.com\tTRUE\t/\tTRUE\t0\tx\ty\n"
        mg_f, mg_c = cnplat.filter_netscape_cookies("mgtv", raw_mg)
        self.assertEqual(mg_c, 1)
        self.assertIn("HDCN", mg_f)
        self.assertNotIn("evil.com", mg_f)


class CNPlatTests(RelayHarness):
    selfhost = True

    def setUp(self):
        super().setUp()
        self.mono = FakeClock(100.0)
        self.http = FakeCNHttp()
        self.relay.cnplat.fetch_json = self.http
        self.relay.cnplat.fetch_thumb = lambda url: ("image/jpeg", b"\xff\xd8\xffdemo")
        self.relay.cnplat.monotonic = self.mono

    def test_catalog_search_cooldown_and_thumb_proxy(self):
        s, cat = self.request("GET", "/tv/api/cnplat/catalog?site=qq&tab=tv&page=1", user=self.admin)
        self.assertEqual(s, 200)
        self.assertTrue(cat["ok"] and cat["more"])
        self.assertEqual(len(cat["items"]), cnplat.BUCKETS_PER_PAGE)
        self.assertEqual(cat["items"][0]["title"], "庆余年·热播电视剧")
        self.assertEqual(len(cat["items"][0]["episodes"]), 2)  # bad javascript: ep dropped
        self.assertTrue(cat["items"][0]["art"].startswith("api/cnplat/thumb?"))

        _, cool = self.request("GET", "/tv/api/cnplat/catalog?site=qq&tab=tv&page=1&fresh=1", user=self.admin)
        self.assertGreater(cool.get("cooldown", 0), 0)

        # Page 2 fetches distinct buckets
        _, p2 = self.request("GET", "/tv/api/cnplat/catalog?site=qq&tab=tv&page=2", user=self.admin)
        self.assertTrue(p2["ok"] and p2["more"])
        self.assertEqual(p2["items"][0]["title"], "庆余年·悬疑电视剧")
        self.assertFalse({x["title"] for x in cat["items"]} & {x["title"] for x in p2["items"]})

        # Page 4 is the last page
        _, p4 = self.request("GET", "/tv/api/cnplat/catalog?site=qq&tab=tv&page=4", user=self.admin)
        self.assertTrue(p4["ok"])
        self.assertFalse(p4["more"])

        # Fresh after cooldown rotates buckets and returns fresh items
        self.mono.t += cnplat.FRESH_GAP_S + 1
        _, rot = self.request("GET", "/tv/api/cnplat/catalog?site=qq&tab=tv&page=1&fresh=1", user=self.admin)
        self.assertTrue(rot["ok"] and rot.get("rotated"))
        self.assertNotEqual(rot["items"][0]["title"], cat["items"][0]["title"])
        self.assertEqual(rot["items"][0]["title"], "庆余年·悬疑电视剧")

        _, yk = self.request("GET", f"/tv/api/cnplat/search?site=youku&q={urllib.parse.quote('藏海传')}", user=self.admin)
        self.assertTrue(yk["ok"])
        self.assertFalse(yk["more"])  # <8 results hides misleading 加载更多
        self.assertEqual(len(yk["items"]), 2)  # evil.example entry dropped
        self.assertEqual(yk["items"][0]["title"], "藏海传")  # sorted by year desc (2025 before 2021)
        self.assertEqual(yk["items"][0]["year"], "2025")
        self.assertEqual(yk["items"][1]["title"], "旧剧")
        self.assertEqual(yk["items"][0]["score"], "8.7")

        # Thumb proxy allows official host and blocks others
        st_ok, raw_img = self.request(
            "GET",
            "/tv/api/cnplat/thumb?u=" + urllib.parse.quote("https://vcover-vt-pic.puui.qpic.cn/a.jpg", safe=""),
            user=self.admin,
        )
        self.assertEqual(st_ok, 200)
        self.assertEqual(raw_img[:3], b"\xff\xd8\xff")
        st_bad, _ = self.request(
            "GET",
            "/tv/api/cnplat/thumb?u=" + urllib.parse.quote("https://evil.example/a.jpg", safe=""),
            user=self.admin,
        )
        self.assertEqual(st_bad, 404)

    def test_session_cookie_sync_and_watch_history_and_favorites(self):
        raw_cookies = ".qq.com\tTRUE\t/\tTRUE\t1900000000\tvqq_vusession\tsupersecret\n.evil.com\tTRUE\t/\tFALSE\t0\tbad\t1\n"
        _, ss = self.request("POST", "/tv/api/cnplat/session", {
            "site": "qq", "logged_in": True, "cookies_netscape": raw_cookies,
        }, user=self.admin)
        self.assertTrue(ss["ok"] and ss["logged_in"])
        self.assertEqual(ss["cookie_count"], 1)
        cookie_file = self.relay.cnplat._cookies_dir() / "v.qq.com.txt"
        self.assertTrue(cookie_file.exists())
        self.assertEqual(stat.S_IMODE(os.stat(cookie_file).st_mode), 0o600)
        content = cookie_file.read_text(encoding="utf-8")
        self.assertIn("vqq_vusession", content)
        self.assertNotIn("evil.com", content)
        self.assertNotIn("supersecret", " ".join(self.logs))

        # Watch history add & clear per site
        _, w = self.request("POST", "/tv/api/cnplat/watch", {
            "site": "qq", "id": "mzc002002kqssyu",
            "url": "https://v.qq.com/x/cover/mzc002002kqssyu/ep1.html",
            "title": "庆余年第二季", "episode": "01",
        }, user=self.admin)
        self.assertTrue(w["ok"])
        self.assertEqual(len(w["recent"]), 1)

        _, w2 = self.request("POST", "/tv/api/cnplat/watch", {
            "site": "youku", "id": "yk1",
            "url": "https://v.youku.com/v_show/id_XNjQ3Nzc2ODgwOA==.html",
            "title": "藏海传",
        }, user=self.admin)
        self.assertEqual(len(w2["recent"]), 2)

        _, cleared = self.request("POST", "/tv/api/cnplat/watch", {"site": "qq", "action": "clear"}, user=self.admin)
        self.assertTrue(cleared["ok"])
        self.assertEqual([r["site"] for r in cleared["recent"]], ["youku"])

        # Like toggle & status returns likes
        _, lk_on = self.request("POST", "/tv/api/cnplat/like", {
            "site": "qq", "id": "mzc002002kqssyu",
            "url": "https://v.qq.com/x/cover/mzc002002kqssyu/ep1.html",
            "title": "庆余年第二季", "action": "toggle",
        }, user=self.admin)
        self.assertTrue(lk_on["ok"] and lk_on["liked"])
        self.assertEqual(len(lk_on["likes"]), 1)

        _, st = self.request("GET", "/tv/api/cnplat/status", user=self.admin)
        self.assertTrue(st["ok"])
        self.assertEqual(len(st["likes"]), 1)

        _, lk_off = self.request("POST", "/tv/api/cnplat/like", {
            "site": "qq", "url": "https://v.qq.com/x/cover/mzc002002kqssyu/ep1.html", "action": "toggle",
        }, user=self.admin)
        self.assertTrue(lk_off["ok"] and not lk_off["liked"])
        self.assertEqual(lk_off["likes"], [])

        # Favorite integration accepts cnplat play dict
        _, fav = self.request("POST", "/tv/api/favorites/toggle", {
            "item": {
                "source": "qq", "id": "mzc002002kqssyu", "title": "庆余年第二季",
                "play": {"kind": "cnplat", "site": "qq", "id": "mzc002002kqssyu",
                         "url": "https://v.qq.com/x/cover/mzc002002kqssyu/ep1.html", "title": "庆余年第二季"},
            },
        }, user=self.admin)
        self.assertTrue(fav["ok"] and fav["saved"])
        self.assertEqual(fav["key"], "qq:mzc002002kqssyu")

        # Logout removes cookie file
        _, out = self.request("POST", "/tv/api/cnplat/session", {"site": "qq", "logged_in": False}, user=self.admin)
        self.assertTrue(out["ok"] and not out["logged_in"])
        self.assertFalse(cookie_file.exists())

    def test_unauthenticated_returns_404(self):
        self.assertEqual(self.request("GET", "/tv/api/cnplat/status", user=None)[0], 404)
        self.assertEqual(self.request("GET", "/tv/api/cnplat/history?site=youku", user=None)[0], 404)
        self.assertEqual(self.request("GET", "/tv/api/cnplat/favorites?site=qq", user=None)[0], 404)

    def test_iqiyi_and_mgtv_catalog_search_and_local_state(self):
        # iQIYI catalog + cooldown + rotation
        s, iq_cat = self.request("GET", "/tv/api/cnplat/catalog?site=iqiyi&tab=tv&page=1", user=self.admin)
        self.assertEqual(s, 200)
        self.assertTrue(iq_cat["ok"] and iq_cat["more"])
        self.assertEqual(len(iq_cat["items"]), 1)  # evil.example dropped
        self.assertEqual(iq_cat["items"][0]["site"], "iqiyi")
        self.assertEqual(iq_cat["items"][0]["title"], "爱奇艺热剧_11")
        self.assertTrue(iq_cat["items"][0]["url"].startswith("https://www.iqiyi.com/"))
        self.assertTrue(iq_cat["items"][0]["art"].startswith("api/cnplat/thumb?"))

        _, iq_cool = self.request("GET", "/tv/api/cnplat/catalog?site=iqiyi&tab=tv&page=1&fresh=1", user=self.admin)
        self.assertGreater(iq_cool.get("cooldown", 0), 0)

        self.mono.t += cnplat.FRESH_GAP_S + 1
        _, iq_rot = self.request("GET", "/tv/api/cnplat/catalog?site=iqiyi&tab=tv&page=1&fresh=1", user=self.admin)
        self.assertTrue(iq_rot["ok"] and iq_rot.get("rotated"))
        self.assertEqual(iq_rot["items"][0]["title"], "爱奇艺热剧_4")

        # iQIYI search
        _, iq_sr = self.request("GET", f"/tv/api/cnplat/search?site=iqiyi&q={urllib.parse.quote('狂飙')}", user=self.admin)
        self.assertTrue(iq_sr["ok"])
        self.assertEqual(len(iq_sr["items"]), 1)
        self.assertEqual(iq_sr["items"][0]["title"], "狂飙")
        self.assertEqual(len(iq_sr["items"][0]["episodes"]), 1)  # javascript: dropped
        self.assertEqual(iq_sr["items"][0]["episodes"][0]["title"], "第1集")

        # MangoTV catalog + rotation
        _, mg_cat = self.request("GET", "/tv/api/cnplat/catalog?site=mgtv&tab=tv&page=1", user=self.admin)
        self.assertTrue(mg_cat["ok"] and mg_cat["more"])
        self.assertEqual(len(mg_cat["items"]), 1)
        self.assertEqual(mg_cat["items"][0]["url"], "https://www.mgtv.com/b/91262/24871825.html")
        self.assertEqual(mg_cat["items"][0]["score"], "8.1")
        self.assertEqual(mg_cat["items"][0]["badge"], "VIP")

        self.mono.t += cnplat.FRESH_GAP_S + 1
        _, mg_rot = self.request("GET", "/tv/api/cnplat/catalog?site=mgtv&tab=tv&page=1&fresh=1", user=self.admin)
        self.assertTrue(mg_rot["ok"] and mg_rot.get("rotated"))
        self.assertEqual(mg_rot["items"][0]["title"], "芒果热剧_c1")

        # MangoTV search
        _, mg_sr = self.request("GET", f"/tv/api/cnplat/search?site=mgtv&q={urllib.parse.quote('歌手')}", user=self.admin)
        self.assertTrue(mg_sr["ok"])
        self.assertFalse(mg_sr["more"])
        self.assertEqual(len(mg_sr["items"]), 2)  # bare hotword dropped
        self.assertEqual(mg_sr["items"][0]["url"], "https://www.mgtv.com/h/867929.html?fpa=se")
        self.assertEqual(len(mg_sr["items"][0]["episodes"]), 1)  # evil.example ep dropped
        self.assertEqual(mg_sr["items"][1]["url"], "https://www.mgtv.com/h/598410.html")

        # Thumb proxy accepts iqiyipic.com and hitv.com
        st_iq, _ = self.request(
            "GET",
            "/tv/api/cnplat/thumb?u=" + urllib.parse.quote("http://pic1.iqiyipic.com/image/a.jpg", safe=""),
            user=self.admin,
        )
        st_mg, _ = self.request(
            "GET",
            "/tv/api/cnplat/thumb?u=" + urllib.parse.quote("https://1img.hitv.com/preview/a.jpg", safe=""),
            user=self.admin,
        )
        self.assertEqual((st_iq, st_mg), (200, 200))

        # Watch + history fallback for iqiyi & mgtv
        self.request("POST", "/tv/api/cnplat/watch", {
            "site": "iqiyi", "url": "https://www.iqiyi.com/v_kb1.html", "title": "狂飙",
        }, user=self.admin)
        _, iq_hist = self.request("GET", "/tv/api/cnplat/history?site=iqiyi", user=self.admin)
        self.assertTrue(iq_hist["ok"])
        self.assertEqual(iq_hist["state"], "login")
        self.assertFalse(iq_hist["remote"])
        self.assertEqual([x["title"] for x in iq_hist["items"]], ["狂飙"])

    def test_favorites_sync_and_states(self):
        # Unauthenticated for QQ returns clean login state
        _, no_login = self.request("GET", "/tv/api/cnplat/favorites?site=qq", user=self.admin)
        self.assertTrue(no_login["ok"])
        self.assertEqual(no_login["state"], "login")
        self.assertFalse(no_login["remote"])
        self.assertEqual(no_login["items"], [])

        # iqiyi/mgtv/youku return clean login state when unauthenticated
        for site in ("youku", "iqiyi", "mgtv"):
            _, res = self.request("GET", f"/tv/api/cnplat/favorites?site={site}", user=self.admin)
            self.assertTrue(res["ok"])
            self.assertEqual(res["state"], "login")
            self.assertFalse(res["remote"])
            self.assertEqual(res["items"], [])

        # Logged-in Youku (and iqiyi/mgtv) return unsupported instead of nagging to re-login
        yk_cookies = "\n".join([
            ".youku.com\tTRUE\t/\tTRUE\t1900000000\t_m_h5_tk\ttok123_999",
            ".youku.com\tTRUE\t/\tTRUE\t1900000000\tP_pck_rm\tykfavsecret",
        ])
        self.request("POST", "/tv/api/cnplat/session", {
            "site": "youku", "logged_in": True, "cookies_netscape": yk_cookies,
        }, user=self.admin)
        _, yk_fav = self.request("GET", "/tv/api/cnplat/favorites?site=youku", user=self.admin)
        self.assertTrue(yk_fav["ok"])
        self.assertEqual(yk_fav["state"], "unsupported")
        self.assertFalse(yk_fav["remote"])
        self.assertEqual(yk_fav["items"], [])
        self.assertNotIn("ykfavsecret", " ".join(self.logs))

        iq_cookies = ".iqiyi.com\tTRUE\t/\tTRUE\t1900000000\tP00001\tiqfavsecret\n"
        self.request("POST", "/tv/api/cnplat/session", {
            "site": "iqiyi", "logged_in": True, "cookies_netscape": iq_cookies,
        }, user=self.admin)
        _, iq_fav = self.request("GET", "/tv/api/cnplat/favorites?site=iqiyi", user=self.admin)
        self.assertTrue(iq_fav["ok"])
        self.assertEqual(iq_fav["state"], "unsupported")
        self.assertFalse(iq_fav["remote"])
        self.assertEqual(iq_fav["items"], [])
        self.assertNotIn("iqfavsecret", " ".join(self.logs))

        # Invalid site returns ok=False
        _, bad = self.request("GET", "/tv/api/cnplat/favorites?site=unknown", user=self.admin)
        self.assertFalse(bad["ok"])

        # Sync QQ cookies & fetch real favorites
        qq_cookies = ".qq.com\tTRUE\t/\tTRUE\t1900000000\tvqq_vusession\tqqfavsecret\n"
        self.request("POST", "/tv/api/cnplat/session", {
            "site": "qq", "logged_in": True, "cookies_netscape": qq_cookies,
        }, user=self.admin)
        _, fav_ok = self.request("GET", "/tv/api/cnplat/favorites?site=qq", user=self.admin)
        self.assertTrue(fav_ok["ok"] and fav_ok["remote"] and fav_ok["more"])
        self.assertEqual(fav_ok["state"], "ready")
        self.assertEqual([x["title"] for x in fav_ok["items"]], ["庆余年第二季"])
        self.assertEqual(fav_ok["items"][0]["url"], "https://v.qq.com/x/cover/mzc001.html")
        self.assertEqual(fav_ok["items"][0]["badge"], "VIP")
        self.assertNotIn("qqfavsecret", " ".join(self.logs))

        # Cooldown within FRESH_GAP_S
        _, cool = self.request("GET", "/tv/api/cnplat/favorites?site=qq&fresh=1", user=self.admin)
        self.assertGreater(cool.get("cooldown", 0), 0)

        # Auth expired (15006) returns login state
        self.mono.t += cnplat.FRESH_GAP_S + 1
        self.http.qq_fav_ret = 15006
        _, exp = self.request("GET", "/tv/api/cnplat/favorites?site=qq&fresh=1", user=self.admin)
        self.assertEqual(exp["state"], "login")
        self.assertFalse(exp["remote"])
        self.assertEqual(exp["items"], [])

    def test_recent_for_home_is_non_blocking_and_warms_background(self):
        # Local records across sites
        self.request("POST", "/tv/api/cnplat/watch", {
            "site": "iqiyi", "url": "https://www.iqiyi.com/v_a.html", "title": "爱奇艺剧",
        }, user=self.admin)
        self.request("POST", "/tv/api/cnplat/watch", {
            "site": "mgtv", "url": "https://www.mgtv.com/b/1/2.html", "title": "芒果剧",
        }, user=self.admin)
        # Sync QQ cookies and block remote history behind a gate event
        qq_cookies = ".qq.com\tTRUE\t/\tTRUE\t1900000000\tvqq_vusession\thome_secret\n"
        self.request("POST", "/tv/api/cnplat/session", {
            "site": "qq", "logged_in": True, "cookies_netscape": qq_cookies,
        }, user=self.admin)
        gate = threading.Event()
        self.http.hist_gate = gate
        caller = type("Caller", (), {"user": self.admin})()
        t0 = time.monotonic()
        items = self.relay.cnplat.recent_for_home(caller, limit=12)
        elapsed = time.monotonic() - t0
        self.assertLess(elapsed, 0.5)  # strictly non-blocking!
        self.assertEqual({x["site"] for x in items}, {"iqiyi", "mgtv"})

        # Second immediate call must NOT launch duplicate in-flight background threads
        calls_before = sum(1 for u, _ in self.http.calls if "video_history" in u)
        self.relay.cnplat.recent_for_home(caller, limit=1)
        self.assertEqual(len(self.relay.cnplat.recent_for_home(caller, limit=1)), 1)
        time.sleep(0.05)
        calls_after = sum(1 for u, _ in self.http.calls if "video_history" in u)
        self.assertLessEqual(calls_after, 1)
        self.assertGreaterEqual(calls_after, calls_before)

        # Release background thread and verify subsequent call includes remote history
        gate.set()
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline:
            with self.relay.cnplat.lock:
                if (self.admin, "qq") in self.relay.cnplat._history:
                    break
            time.sleep(0.02)
        items2 = self.relay.cnplat.recent_for_home(caller, limit=12)
        self.assertIn("庆余年", [x["title"] for x in items2])
        self.assertNotIn("home_secret", " ".join(self.logs))

    def test_real_remote_history_youku_and_qq(self):
        # Local fallback when not logged in (two duplicate 疾风劲草 URLs should collapse to 1)
        self.request("POST", "/tv/api/cnplat/watch", {
            "site": "youku", "id": "dup1",
            "url": "https://v.youku.com/v_show/id_XOLD1.html",
            "title": "疾风劲草",
        }, user=self.admin)
        self.request("POST", "/tv/api/cnplat/watch", {
            "site": "youku", "id": "dup2",
            "url": "https://v.youku.com/v_nextstage/id_SHOW1.html",
            "title": "疾风劲草",
        }, user=self.admin)
        self.request("POST", "/tv/api/cnplat/watch", {
            "site": "youku", "id": "local1",
            "url": "https://v.youku.com/v_show/id_XLOCAL.html",
            "title": "本地剧",
        }, user=self.admin)
        _, no_login = self.request("GET", "/tv/api/cnplat/history?site=youku", user=self.admin)
        self.assertTrue(no_login["ok"])
        self.assertEqual(no_login["state"], "login")
        self.assertFalse(no_login["remote"])
        self.assertEqual([x["title"] for x in no_login["items"]], ["本地剧", "疾风劲草"])

        # Sync Youku cookies & fetch real history
        yk_cookies = "\n".join([
            ".youku.com\tTRUE\t/\tTRUE\t1900000000\t_m_h5_tk\ttok123_999",
            ".youku.com\tTRUE\t/\tTRUE\t1900000000\tP_pck_rm\tyksecretcookie",
            ".youku.com\tTRUE\t/\tTRUE\t1900000000\tcna\tabccna",
        ])
        self.request("POST", "/tv/api/cnplat/session", {
            "site": "youku", "logged_in": True, "cookies_netscape": yk_cookies,
        }, user=self.admin)
        self.mono.t += cnplat.FRESH_GAP_S + 1
        _, yk_hist = self.request("GET", "/tv/api/cnplat/history?site=youku&fresh=1", user=self.admin)
        self.assertTrue(yk_hist["ok"] and yk_hist["remote"])
        self.assertEqual(yk_hist["state"], "ready")
        # Merged descending by watch timestamp, deduplicated by show title (remote 疾风劲草 wins)
        self.assertEqual([x["title"] for x in yk_hist["items"]], ["本地剧", "疾风劲草", "更早的剧"])
        remote_ep = yk_hist["items"][1]
        self.assertEqual(remote_ep["episode"], "第02集")
        self.assertEqual(remote_ep["position"], 540)
        self.assertEqual(remote_ep["device"], "电脑")
        self.assertTrue(yk_hist["items"][2]["done"])
        self.assertNotIn("yksecretcookie", " ".join(self.logs))

        # Cooldown within FRESH_GAP_S
        _, cool = self.request("GET", "/tv/api/cnplat/history?site=youku&fresh=1", user=self.admin)
        self.assertGreater(cool.get("cooldown", 0), 0)

        # Token expired returns login state
        self.mono.t += cnplat.FRESH_GAP_S + 1
        self.http.yk_hist_ret = ["FAIL_SYS_SESSION_EXPIRED::Session过期"]
        _, exp = self.request("GET", "/tv/api/cnplat/history?site=youku&fresh=1", user=self.admin)
        self.assertEqual(exp["state"], "login")
        self.assertFalse(exp["remote"])

        # QQ remote history
        qq_cookies = ".qq.com\tTRUE\t/\tTRUE\t1900000000\tvqq_vusession\tqqsecret\n"
        self.request("POST", "/tv/api/cnplat/session", {
            "site": "qq", "logged_in": True, "cookies_netscape": qq_cookies,
        }, user=self.admin)
        _, qq_hist = self.request("GET", "/tv/api/cnplat/history?site=qq", user=self.admin)
        self.assertTrue(qq_hist["ok"] and qq_hist["remote"] and qq_hist["more"])
        self.assertEqual(qq_hist["items"][0]["title"], "庆余年")
        self.assertEqual(qq_hist["items"][0]["episode"], "第05集")
        self.assertNotIn("qqsecret", " ".join(self.logs))

        # QQ auth error returns login state
        self.mono.t += cnplat.FRESH_GAP_S + 1
        self.http.qq_hist_ret = 10001
        _, qq_exp = self.request("GET", "/tv/api/cnplat/history?site=qq&fresh=1", user=self.admin)
        self.assertEqual(qq_exp["state"], "login")

    def test_record_watch_progress_persistence_and_home(self):
        ep1 = "https://v.qq.com/x/cover/mzc999/ep1.html"
        ep2 = "https://v.qq.com/x/cover/mzc999/ep2.html"
        # Save progress midway through episode 1
        _, r1 = self.request("POST", "/tv/api/cnplat/watch", {
            "site": "qq", "id": "mzc999", "url": ep1, "title": "三体", "episode": "第01集",
            "position": 600, "duration": 2700,
        }, user=self.admin)
        self.assertTrue(r1["ok"])
        self.assertEqual((r1["recent"][0]["position"], r1["recent"][0]["duration"], r1["recent"][0]["done"]),
                         (600, 2700, False))

        # Bare re-open with matching URL preserves position/duration/done
        _, r2 = self.request("POST", "/tv/api/cnplat/watch", {
            "site": "qq", "id": "mzc999", "url": ep1, "title": "三体", "episode": "第01集",
        }, user=self.admin)
        self.assertEqual((r2["recent"][0]["position"], r2["recent"][0]["duration"], r2["recent"][0]["done"]),
                         (600, 2700, False))

        # Partial update (position only) preserves duration and computes done threshold (dur - 15)
        _, r3 = self.request("POST", "/tv/api/cnplat/watch", {
            "site": "qq", "id": "mzc999", "url": ep1, "title": "三体", "episode": "第01集",
            "position": 2685,
        }, user=self.admin)
        self.assertEqual((r3["recent"][0]["position"], r3["recent"][0]["duration"], r3["recent"][0]["done"]),
                         (2685, 2700, True))

        # Bare re-open after done preserves done=True
        _, r4 = self.request("POST", "/tv/api/cnplat/watch", {
            "site": "qq", "id": "mzc999", "url": ep1, "title": "三体", "episode": "第01集",
        }, user=self.admin)
        self.assertEqual((r4["recent"][0]["position"], r4["recent"][0]["duration"], r4["recent"][0]["done"]),
                         (2685, 2700, True))

        # recent_for_home surfaces persisted progress fields
        caller = type("Caller", (), {"user": self.admin})()
        home_items = self.relay.cnplat.recent_for_home(caller, limit=12)
        self.assertEqual(len(home_items), 1)
        self.assertEqual((home_items[0]["position"], home_items[0]["duration"], home_items[0]["done"]),
                         (2685, 2700, True))

        # Opening a different episode URL of the same show does NOT inherit ep1 progress
        _, r5 = self.request("POST", "/tv/api/cnplat/watch", {
            "site": "qq", "id": "mzc999", "url": ep2, "title": "三体", "episode": "第02集",
        }, user=self.admin)
        self.assertEqual((r5["recent"][0]["position"], r5["recent"][0]["duration"], r5["recent"][0]["done"]),
                         (0, 0, False))

        # Invalid/negative values are clamped/ignored safely
        _, r6 = self.request("POST", "/tv/api/cnplat/watch", {
            "site": "qq", "id": "mzc999", "url": ep2, "title": "三体", "episode": "第02集",
            "position": -5, "duration": 100,
        }, user=self.admin)
        self.assertEqual((r6["recent"][0]["position"], r6["recent"][0]["duration"], r6["recent"][0]["done"]),
                         (0, 100, False))

    def test_watch_history_seo_title_normalization_and_dedupe(self):
        from server.relay import cnplat

        self.assertEqual(
            cnplat._split_show_title_episode("疾风劲草 第8集 妍柒接受审问-电视剧-高清完整正版视频在线观看-优酷"),
            ("疾风劲草", "第8集"),
        )
        self.assertEqual(
            cnplat._split_show_title_episode("疾风劲草 第8集 08-电视剧-高清完整正版视频在线观看-优酷"),
            ("疾风劲草", "第8集"),
        )
        self.assertEqual(cnplat._split_show_title_episode("我们生活在南京 第1集 联播"), ("我们生活在南京", "第1集"))
        self.assertEqual(cnplat._split_show_title_episode("我们生活在南京 01"), ("我们生活在南京", "第1集"))
        # Sequel digits, season numbers, and years must NOT be stripped.
        self.assertEqual(cnplat._split_show_title_episode("敢死队2"), ("敢死队2", ""))
        self.assertEqual(cnplat._split_show_title_episode("749局"), ("749局", ""))
        self.assertEqual(cnplat._split_show_title_episode("间谍过家家 第二季"), ("间谍过家家 第二季", ""))
        self.assertEqual(cnplat._split_show_title_episode("某电影 2026"), ("某电影 2026", ""))

        self.assertEqual(
            cnplat._history_show_key({"title": "我们生活在南京 第1集 联播"}),
            cnplat._history_show_key({"title": "我们生活在南京"}),
        )
        self.assertEqual(
            cnplat._history_show_key({"title": "疾风劲草 第8集 妍柒接受-电视剧-高清完整正版视频在线观看-优酷"}),
            cnplat._history_show_key({"title": "疾风劲草"}),
        )

        ep_a = "https://v.youku.com/v_show/id_XNjAxMDAwMA==.html?spm=a2hja.1"
        ep_b = "https://v.youku.com/v_show/id_XNjAxMDAwMA==.html?spm=a2hja.2"
        _, w1 = self.request("POST", "/tv/api/cnplat/watch", {
            "site": "youku", "id": ep_a, "url": ep_a,
            "title": "疾风劲草 第8集 妍柒接受-电视剧-高清完整正版视频在线观看-优酷",
            "poster": "https://img.alicdn.com/jifeng.jpg",
            "position": 120, "duration": 2700,
        }, user=self.admin)
        self.assertEqual(len(w1["recent"]), 1)
        self.assertEqual(w1["recent"][0]["title"], "疾风劲草")
        self.assertEqual(w1["recent"][0]["episode"], "第8集")
        self.assertTrue(w1["recent"][0]["art"].startswith("api/cnplat/thumb?"))

        # Same show with another SEO title & tracking query param collapses into 1 and preserves art.
        _, w2 = self.request("POST", "/tv/api/cnplat/watch", {
            "site": "youku", "id": ep_b, "url": ep_b,
            "title": "疾风劲草 第8集 08-电视剧-高清完整正版视频在线观看-优酷",
            "position": 240, "duration": 2700,
        }, user=self.admin)
        self.assertEqual(len(w2["recent"]), 1)
        self.assertEqual((w2["recent"][0]["title"], w2["recent"][0]["position"]), ("疾风劲草", 240))
        self.assertTrue(w2["recent"][0]["art"].startswith("api/cnplat/thumb?"))

        # Legacy dirty duplicates persisted on disk are deduplicated by status(), history(), and recent_for_home().
        legacy = [
            {"id": "1", "site": "youku", "site_label": "优酷", "title": "疾风劲草", "episode": "第12集", "art": "api/cnplat/thumb?u=1", "url": "https://v.youku.com/v_show/id_X1.html", "at": 100, "remote": True},
            {"id": "2", "site": "youku", "site_label": "优酷", "title": "疾风劲草 第8集 妍柒接受-电视剧-高清完整正版视频在线观看-优酷", "episode": "", "art": "", "url": "https://v.youku.com/v_show/id_X2.html", "at": 200},
            {"id": "3", "site": "youku", "site_label": "优酷", "title": "疾风劲草 第8集 08-电视剧-高清完整正版视频在线观看-优酷", "episode": "", "art": "", "url": "https://v.youku.com/v_show/id_X3.html", "at": 150},
            {"id": "4", "site": "youku", "site_label": "优酷", "title": "我们生活在南京 第1集 联播", "episode": "", "art": "", "url": "https://v.youku.com/v_show/id_X4.html", "at": 300, "position": 554, "duration": 3000},
            {"id": "5", "site": "youku", "site_label": "优酷", "title": "我们生活在南京", "episode": "第01集", "art": "api/cnplat/thumb?u=5", "url": "https://v.youku.com/v_show/id_X4.html", "at": 250, "remote": True},
        ]
        deduped = cnplat._dedupe_history_items(legacy)
        self.assertEqual([r["title"] for r in deduped], ["我们生活在南京", "疾风劲草"])
        self.assertEqual(deduped[0]["art"], "api/cnplat/thumb?u=5")
        self.assertEqual(deduped[0]["position"], 554)
        self.assertEqual(deduped[1]["art"], "api/cnplat/thumb?u=1")
        self.assertEqual(deduped[1]["episode"], "第8集")

        self.relay.cnplat.store.update(self.admin, lambda d: d.__setitem__("recent", legacy))
        _, st = self.request("GET", "/tv/api/cnplat/status", user=self.admin)
        self.assertEqual([r["title"] for r in st["recent"]], ["我们生活在南京", "疾风劲草"])
        self.assertEqual(len(self.relay.cnplat.recent_for_home(type("C", (), {"user": self.admin})())), 2)


class CNPlatCloudTests(RelayHarness):
    selfhost = False

    def test_cloud_mode_returns_404(self):
        self.assertIsNone(self.relay.cnplat)
        self.assertEqual(self.request("GET", "/tv/api/cnplat/status", user=self.admin)[0], 404)
        self.assertEqual(self.request("GET", "/tv/api/cnplat/catalog?site=qq", user=self.admin)[0], 404)
        self.assertEqual(self.request("GET", "/tv/api/cnplat/favorites?site=qq", user=self.admin)[0], 404)


if __name__ == "__main__":
    unittest.main()
