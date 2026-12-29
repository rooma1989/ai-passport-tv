"""Tests for the library backend overhaul (parsing, regrouping, category/counts, libbrowse, home & search)."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from server.relay import home, libbrowse, library, localsearch  # noqa: E402
from server.relay.tenants import Caller, NotFound  # noqa: E402
import test_relay_library as lib_base  # noqa: E402
from test_relay_library import MP4, quiet, touch  # noqa: E402


def _make_item(iid: str, source: str, rel: str, added: int = 100, **extra) -> dict:
    parsed = library.parse_name(rel)
    ext = Path(rel).suffix.casefold() or ".mp4"
    row = {
        "id": iid,
        "source": source,
        "path": rel,
        "title": parsed["title"] or Path(rel).stem,
        "year": parsed["year"],
        "kind": parsed["kind"],
        "show": parsed["show"],
        "season": parsed["season"],
        "episode": parsed["episode"],
        "alt": parsed["alt"],
        "plot": "",
        "size": 1024,
        "mtime": added,
        "ext": ext,
        "playable": True,
        "poster": "",
        "subs": [],
        "pv": library.PARSE_VERSION,
        "added": added,
    }
    row.update(extra)
    return row


class ParseOverhaulTests(unittest.TestCase):
    def check(self, rel: str, **want):
        found = library.parse_name(rel)
        self.assertEqual({k: found[k] for k in want}, want, (rel, found))

    def test_fansub_brackets_and_netdisk_noise(self):
        self.assertGreaterEqual(library.PARSE_VERSION, 10)
        self.check("[字幕组] 剧名 [01][1080P].mp4", kind="episode", show="剧名", episode=1, title="第 1 集")
        self.check("动画/某番/某番【05】[1080P].mp4", kind="episode", show="某番", episode=5, title="第 5 集")
        self.check("【4K】片名 (2024) 国语中字.mkv", kind="movie", title="片名", year=2024)
        self.check("剧名_EP03_HDR10.mp4", kind="episode", show="剧名", episode=3, title="第 3 集")
        self.check("剧名_EP04_HDR10+.mp4", kind="episode", show="剧名", episode=4, title="第 4 集")
        self.check("剧名_E05_DV_DoVi_Remux_60fps_NF_AMZN.mkv", kind="episode", show="剧名", episode=5, title="第 5 集")
        self.check("电影【4K蓝光】【高码率】[国粤双语].mkv", kind="video", title="电影")
        self.check("电影 (2024) 特效字幕 未删减 高码率 国语中字 双语字幕 HDR10+ DoVi DV Remux 60fps NF AMZN.mkv",
                   kind="movie", title="电影", year=2024)
        self.assertEqual(library.clean_title("剧名 (更新至24集)"), "剧名")
        self.assertEqual(library.clean_title("剧名 (全40集) [4K蓝光]"), "剧名")

    def test_dashed_episode_in_series_or_season_folder(self):
        self.check("某剧 全24集/某剧 - 01.mp4", kind="episode", show="某剧", episode=1, title="第 1 集")
        self.check("某剧 全24集/某剧 - 02 - 重逢 [1080P].mp4", kind="episode", show="某剧", episode=2, title="第 2 集 · 重逢")
        self.check("某剧/Season 2/某剧 - 03.mp4", kind="episode", show="某剧", season=2, episode=3, title="第 3 集")

    def test_legitimate_titles_not_stripped(self):
        self.check("The.English.Patient.1996.1080p.mkv", kind="movie", title="The English Patient", year=1996)
        self.check("21 Grams.mkv", kind="video", title="21 Grams", episode=None)
        self.check("WALL-E (2008).mp4", kind="movie", title="WALL-E", year=2008, episode=None)

    def test_bracketed_show_unwrapping_and_alias_and_junk(self):
        self.assertGreaterEqual(library.PARSE_VERSION, 11)
        # 良医：全方括号剧名文件夹 + 跨季英文/中文/纯数字文件名统一合并为「良医」
        self.check("[良医][全1-7季][内封双语字幕][1080P蓝光高码][206G]/S01/The.Good.Doctor.S01E01.1080p.mkv",
                   kind="episode", show="良医", alt="The Good Doctor", season=1, episode=1)
        self.check("[良医][全1-7季][内封双语字幕][1080P蓝光高码][206G]/S04/良医.第四季.2020.EP01.mkv",
                   kind="episode", show="良医", season=4, episode=1, year=2020)
        self.check("[良医][全1-7季][内封双语字幕][1080P蓝光高码][206G]/S07/01.mp4",
                   kind="episode", show="良医", season=7, episode=1)
        # 信号2：未闭合括号别名 + 地区标签剥离
        self.check("夸克/来自：分享/信号2 韩剧【第二个信号 (2026)】1080.SDR.HMAX高码/03.mkv",
                   kind="episode", show="信号2", alt="第二个信号", year=2026, episode=3)
        # 连续画质词 + 潮汕话/杜比音频 + H.265 + 24fps + 臻彩Max
        self.check("GEIAMEDEQINGSHU2026-1/4KHQHDR60FPS_杜比音频_国语&潮汕话.mp4",
                   kind="movie", title="GEIAMEDEQINGSHU", year=2026)
        self.check("痴迷 臻彩Max（2026）高码率完整版/2160p.MA.WEB-DL.DDP5.1.Atmos.DV.HDR.H.265.mkv",
                   kind="movie", title="痴迷", year=2026)
        # 拆字防屏蔽 + 短字母上传者后缀
        self.check("【S】生（亻匕）危（木几）：（火暴）发（Ye）(1)/1080p.SDR.24fps.mkv",
                   kind="movie", title="生化危机：爆发")
        # 4字中文片名中间误插空格
        self.check("蒸蒸 日上 (2024)/2160p.WEB-DL.mp4",
                   kind="movie", title="蒸蒸日上", year=2024)


class RegroupOverhaulTests(unittest.TestCase):
    def rows(self, rels):
        rows = []
        for idx, rel in enumerate(rels, 1):
            rows.append(_make_item(f"{idx:016x}", "aaaaaaaa", rel))
        library.regroup(rows)
        return rows

    def test_cjk_and_alnum_common_prefix_grouping(self):
        cjk = self.rows(["剧集/狂飙01.mp4", "剧集/狂飙02.mp4", "剧集/狂飙03.mp4"])
        self.assertTrue(all(r["kind"] == "episode" and r["show"] == "狂飙" and not r.get("pending") for r in cjk))
        self.assertEqual([r["episode"] for r in cjk], [1, 2, 3])
        self.assertEqual([r["title"] for r in cjk], ["第 1 集", "第 2 集", "第 3 集"])

        dashed = self.rows(["目录/仙剑奇侠传 - 01.mp4", "目录/仙剑奇侠传 - 02.mp4", "目录/仙剑奇侠传 - 03 [4K].mp4"])
        self.assertTrue(all(r["kind"] == "episode" and r["show"] == "仙剑奇侠传" for r in dashed))
        self.assertEqual([r["episode"] for r in dashed], [1, 2, 3])

        ascii_show = self.rows(["dir/MyShow.01.mp4", "dir/MyShow.02.mp4", "dir/MyShow.03.mp4"])
        self.assertTrue(all(r["kind"] == "episode" and r["show"] == "MyShow" for r in ascii_show))
        self.assertEqual([r["episode"] for r in ascii_show], [1, 2, 3])

    def test_camera_prefixes_are_not_grouped(self):
        for prefix in ("IMG_01", "DSC_01", "VID_01", "PXL_01", "MOV_01", "Screenshot 01", "P10_01", "P1001"):
            stem_base = prefix[:-2]
            rels = [f"相册/{stem_base}{n:02d}.mp4" for n in (1, 2, 3)]
            rows = self.rows(rels)
            self.assertTrue(all(r["kind"] == "video" for r in rows), (prefix, rows))

    def test_merge_sibling_noisy_show_names(self):
        rows = self.rows([
            "剧/庆余年.S01E01.mp4",
            "剧/庆余年.S01E02.mp4",
            "剧/庆余年.S01E03.mp4",
            "剧/庆余年 帧享.S01E04.mp4",
        ])
        self.assertEqual({r["show"] for r in rows}, {"庆余年"})

        rows2 = self.rows([
            "剧2/某剧.S01E01.mp4",
            "剧2/某剧 (2024).S01E02.mp4",
        ])
        self.assertEqual({r["show"] for r in rows2}, {"某剧"})

    def test_multi_version_movie_folder_stays_movie(self):
        rows = self.rows([
            "痴迷 臻彩Max（2026）高码率完整版/2160p.MA.WEB-DL.DDP5.1.Atmos.DV.HDR.H.265.mkv",
            "痴迷 臻彩Max（2026）高码率完整版/2160p.WEB-DL.DDP5.1.H.265.mkv",
            "痴迷 臻彩Max（2026）高码率完整版/Obsession.2026.1080p中英字幕.mp4",
            "痴迷 臻彩Max（2026）高码率完整版/Obsession.2026.2160p.4K中英字幕.mp4",
        ])
        self.assertTrue(all(r["kind"] == "movie" and r["title"] == "痴迷" and r["year"] == 2026 for r in rows), rows)


class ViewCategoryCountsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.lib = quiet(Path(self.tmp.name) / "data")
        self.lib._save_sources([
            {"id": "11111111", "kind": "local", "name": "片库A", "path": str(Path(self.tmp.name) / "a"), "last_scan": 1, "ok": True},
            {"id": "22222222", "kind": "webdav", "name": "网盘B", "url": "http://127.0.0.1/dav", "last_scan": 1, "ok": True},
        ])
        items = [
            _make_item("0000000000000001", "11111111", "电影/盗梦空间 (2010).mp4", added=500),
            _make_item("0000000000000002", "11111111", "电影/千与千寻 (2001).mp4", added=400),
            _make_item("0000000000000003", "11111111", "动漫/进击的巨人/S01E01.mp4", added=300),
            _make_item("0000000000000004", "22222222", "综艺/奔跑吧/S01E01.mp4", added=250),
            _make_item("0000000000000005", "22222222", "电视剧/狂飙/S01E01.mp4", added=200),
            _make_item("0000000000000006", "22222222", "转存/MTJBYDD-01.mp4", added=150, kind="episode", show="MTJBYDD", episode=1, pending=True),
            _make_item("0000000000000007", "11111111", "家庭/聚会.mp4", added=100, kind="video"),
        ]
        self.lib._items = {i["id"]: i for i in items}
        self.lib.meta.put("m0000000000000002", {"state": "matched", "title": "千与千寻", "genres": ["剧情", "动画", "奇幻"], "year": 2001})
        self.lib.meta.put("s" + self.lib.show_key("狂飙"), {"state": "matched", "title": "狂飙", "genres": ["剧情", "犯罪"], "year": 2023})

    def test_view_has_category_counts_source_id_and_folder(self):
        view = self.lib.view()
        self.assertEqual(view["counts"], {"movies": 2, "shows": 4, "videos": 1, "pending": 1, "total": 7})
        by_title = {m["title"]: m for m in view["movies"]}
        self.assertEqual(by_title["盗梦空间"]["category"], "movie")
        self.assertEqual(by_title["盗梦空间"]["source_id"], "11111111")
        self.assertEqual(by_title["盗梦空间"]["folder"], "电影")
        self.assertEqual(by_title["千与千寻"]["category"], "anime")

        shows_by_title = {s["title"]: s for s in view["shows"]}
        self.assertEqual(shows_by_title["进击的巨人"]["category"], "anime")
        self.assertEqual(shows_by_title["进击的巨人"]["source_id"], "11111111")
        self.assertEqual(shows_by_title["进击的巨人"]["folder"], "动漫/进击的巨人")
        self.assertEqual(shows_by_title["奔跑吧"]["category"], "variety")
        self.assertEqual(shows_by_title["狂飙"]["category"], "tv")

        self.assertEqual(view["videos"][0]["category"], "other")
        self.assertEqual(view["videos"][0]["source_id"], "11111111")
        self.assertEqual(view["videos"][0]["folder"], "家庭")
        self.assertEqual(len(self.lib.sources()), 2)


class LibBrowseTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.lib = quiet(Path(self.tmp.name) / "data")
        self.lib._save_sources([
            {"id": "aaaa1111", "kind": "local", "name": "本机片库", "path": str(Path(self.tmp.name) / "a"), "last_scan": 1, "ok": True},
            {"id": "bbbb2222", "kind": "webdav", "name": "网盘", "url": "http://127.0.0.1/dav", "last_scan": 1, "ok": True},
        ])
        items = [
            _make_item("1000000000000001", "aaaa1111", "root_clip.mp4", added=10),
            _make_item("1000000000000002", "aaaa1111", "剧集/老友记/Season 1/Friends.S01E10.mp4", added=300, poster="剧集/老友记/poster.jpg"),
            _make_item("1000000000000003", "aaaa1111", "剧集/老友记/Season 1/Friends.S01E02.mp4", added=400, poster="剧集/老友记/poster.jpg"),
            _make_item("1000000000000004", "aaaa1111", "剧集/另一部/E01.mp4", added=200),
            _make_item("1000000000000005", "bbbb2222", "电影/流浪地球 (2019).mp4", added=500, poster="电影/poster.jpg"),
        ]
        self.lib._items = {i["id"]: i for i in items}

    def test_browse_root_and_nested_and_sorting(self):
        with mock.patch.object(self.lib, "_source", side_effect=AssertionError("must not touch source I/O")):
            root = libbrowse.browse(self.lib, "", "")
            self.assertTrue(root["ok"])
            self.assertEqual(root["breadcrumbs"], [])
            self.assertEqual(root["files"], [])
            self.assertEqual([s["id"] for s in root["sources"]], ["bbbb2222", "aaaa1111"])
            self.assertEqual(root["folders"][0]["video_count"], 1)
            self.assertEqual(root["folders"][1]["video_count"], 4)
            self.assertEqual(root["folders"][0]["sample_art"], "api/library/art/1000000000000005")

            # Nested browse with breadcrumbs & progress
            prog = {"1000000000000003": {"position": 120, "duration": 1200, "at": 999}}
            s1_recent = libbrowse.browse(self.lib, "aaaa1111", "剧集/老友记/Season 1", sort="recent", progress=prog)
            self.assertTrue(s1_recent["ok"])
            self.assertEqual(s1_recent["source_name"], "本机片库")
            self.assertEqual(s1_recent["breadcrumbs"], [
                {"name": "剧集", "path": "剧集"},
                {"name": "老友记", "path": "剧集/老友记"},
                {"name": "Season 1", "path": "剧集/老友记/Season 1"},
            ])
            self.assertEqual([f["name"] for f in s1_recent["files"]], ["Friends.S01E02.mp4", "Friends.S01E10.mp4"])
            self.assertEqual(s1_recent["files"][0]["progress"]["position"], 120)
            self.assertEqual(s1_recent["files"][0]["show_id"], self.lib.show_key("老友记"))

            s1_name = libbrowse.browse(self.lib, "aaaa1111", "剧集/老友记/Season 1", sort="name")
            self.assertEqual([f["name"] for f in s1_name["files"]], ["Friends.S01E02.mp4", "Friends.S01E10.mp4"])

            # Natural sort: folder ep2 before ep10
            self.lib._items["1000000000000006"] = _make_item("1000000000000006", "aaaa1111", "剧集/ep10/a.mp4", added=50)
            self.lib._items["1000000000000007"] = _make_item("1000000000000007", "aaaa1111", "剧集/ep2/a.mp4", added=60)
            sub_name = libbrowse.browse(self.lib, "aaaa1111", "剧集", sort="name")
            self.assertEqual([f["name"] for f in sub_name["folders"]], ["ep2", "ep10", "另一部", "老友记"])

    def test_traversal_and_invalid_inputs_rejected(self):
        for bad_dir in ("..", "a/../b", "/etc", "/", "a\x00b", "a\\b", "a/./b"):
            ans = libbrowse.browse(self.lib, "aaaa1111", bad_dir)
            self.assertFalse(ans["ok"], bad_dir)
        self.assertFalse(libbrowse.browse(self.lib, "unknown", "")["ok"])
        self.assertFalse(libbrowse.browse(self.lib, "../bad", "")["ok"])
        self.assertFalse(libbrowse.browse(self.lib, "", "剧集")["ok"])

    def test_recent_ordering_and_limit(self):
        ans = libbrowse.recent(self.lib, limit=3, progress={"lib:1000000000000005": {"position": 90, "duration": 3600}})
        self.assertTrue(ans["ok"])
        self.assertEqual(len(ans["items"]), 3)
        self.assertEqual([i["id"] for i in ans["items"]], [
            "1000000000000005",
            "1000000000000003",
            "1000000000000002",
        ])
        first = ans["items"][0]
        self.assertEqual((first["source_id"], first["source"], first["folder"], first["file"]),
                         ("bbbb2222", "网盘", "电影", "流浪地球 (2019).mp4"))
        self.assertEqual(first["progress"]["position"], 90)


class HomeAndSearchLinkageTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.lib = quiet(self.root / "lib")
        self.lib._save_sources([
            {"id": "cccc3333", "kind": "local", "name": "客厅NAS", "path": str(self.root / "nas"), "last_scan": 1, "ok": True},
        ])
        self.lib._items = {
            "2000000000000001": _make_item("2000000000000001", "cccc3333", "电影/盗梦空间 (2010).mp4", added=100),
            "2000000000000002": _make_item("2000000000000002", "cccc3333", "相册视频/2026_旅行Vlog_Raw.mp4", added=300, kind="video", title="旅行记录"),
            "2000000000000003": _make_item("2000000000000003", "cccc3333", "剧集/绝命毒师/S01E01.mp4", added=200),
        }

        class FakeRelay:
            tenant = False
            main_channels = None
            guide = None
            logos = None
            linecheck = None
            watch = object()
            clients = {}
            library = self.lib
            pc_progress = None
            _home_cache = {}
            _home_lock = __import__("threading").Lock()

            def clock(self_r):
                return 1000.0

            def target(self_r, _caller):
                return {"id": ""}

            def _account(self_r, _caller):
                return type("Acc", (), {"lock": __import__("threading").Lock(), "creators": []})()

            def pc_sync(self_r, _user):
                pass

        self.relay = FakeRelay()
        self.caller = Caller(user=1, role="user", name="Alice")

    def test_home_library_recent_includes_loose_videos_and_folder_linkage(self):
        ans = home.home(self.relay, self.caller)
        recent = ans["library_recent"]
        self.assertEqual([r["id"] for r in recent], [
            "lib:2000000000000002",
            "lib:2000000000000003",
            "lib:2000000000000001",
        ])
        loose, show, movie = recent
        self.assertEqual((loose["source_id"], loose["folder"]), ("cccc3333", "相册视频"))
        self.assertEqual(loose["open"], {"item": "2000000000000002", "source_id": "cccc3333", "folder": "相册视频"})
        self.assertEqual(show["open"], {"show": self.lib.show_key("绝命毒师"), "source_id": "cccc3333", "folder": "剧集/绝命毒师"})
        self.assertEqual(movie["open"], {"item": "2000000000000001", "source_id": "cccc3333", "folder": "电影"})

    def test_localsearch_matches_folder_raw_stem_and_source_name(self):
        # Match by folder name
        res_folder = localsearch.search(self.relay, self.caller, "相册视频")
        lib_items = next(s["items"] for s in res_folder["sections"] if s["id"] == "library")
        self.assertEqual(lib_items[0]["id"], "lib:2000000000000002")
        self.assertEqual((lib_items[0]["source_id"], lib_items[0]["source"], lib_items[0]["folder"]),
                         ("cccc3333", "客厅NAS", "相册视频"))

        # Match by raw filename stem
        res_stem = localsearch.search(self.relay, self.caller, "旅行Vlog")
        lib_items2 = next(s["items"] for s in res_stem["sections"] if s["id"] == "library")
        self.assertEqual(lib_items2[0]["open"], {"item": "2000000000000002"})

        # Match by source name
        res_src = localsearch.search(self.relay, self.caller, "客厅NAS")
        lib_items3 = next(s["items"] for s in res_src["sections"] if s["id"] == "library")
        self.assertEqual(len(lib_items3), 3)


if __name__ == "__main__":
    unittest.main()
