"""My library's online details from Douban (server/relay/libmeta.py and its use in library.py).

No network: every Douban answer here is a small synthetic fixture written by hand with the same
structure as the real one (the suggest JSON, the mobile subject JSON, a subject page with its
ld+json and info block), served by a fake fetch that records each request.

What is checked: the owner's real paths parse into what Douban knows (「苏.里.南 (2022) 4K…」 with
English episode files → the show 苏里南, 2022, alt title Narco-Saints; a junk file name in an
obfuscated folder → the folder's title and year; the Quark promo clip stays an "other video");
suggest, mobile and subject-page parsing (TV detected from the episode count, ld+json with raw
newlines, image addresses only from doubanio.com); the matching rules (exact normalized title or
original title, year and type must agree, ambiguity refused, the English title accepted through
the subject's aka); politeness (one request at a time, at least GAP_S apart) and the hour-long
back-off on 403, 429, a sec.douban.com redirect or the "abnormal request" page, during which
nothing is sent; posters are checked to be images and capped; the background matcher only
sends titles of movies and shows (never "other videos"), stores misses and retries them later,
keeps details that were cut short by a block as partial and completes them later; manual
choices and "do not match" are never overwritten by the automatic matcher; a local .nfo title
and a local poster win over Douban; with online details off nothing is sent; the endpoints:
family members see the details and the stored poster, guests and signed-out callers get 404,
and only admins search, pick, clear, refresh and switch the setting (audited).
"""

from __future__ import annotations

import json
import os
import stat
import sys
import tempfile
import unittest
import unittest.mock
from unittest import mock
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from server.relay import libmeta, library

import test_relay_library as lib_base
import test_relay_watch as watch_base

SURINAM = "夸克/来自：分享/苏.里.南 (2022) 4K.HDR.NF高码版 内封精修官译简中字幕 收藏版片源"
EPISODE = "Narco-Saints.S01E0{n}.2160p.NF.WEB-DL.DDP.5.1.Atmos.HDR.H.265-年糕.mkv"
MASKED = "夸克/来自：分享/10J间G敢S死D队2026/4K HQ SDR 高码率 DDP DTS.mp4"
PROMO = "夸克/夸克网盘能干什么.mp4"
JPEG = b"\xff\xd8\xff\xe0" + b"\x00\x10JFIF" + bytes(200)
PNG = b"\x89PNG\r\n\x1a\n" + bytes(64)

# ---------------------------------------------------------------- synthetic Douban answers

SUGGEST_SURINAM = json.dumps([
    {"episode": "6", "img": "https://img9.doubanio.com/view/photo/s_ratio_poster/public/p100.jpg", "title": "苏里南",
     "url": "https://movie.douban.com/subject/1000001/?suggest=x", "type": "movie", "year": "2022",
     "sub_title": "수리남", "id": "1000001"},
    {"episode": "", "img": "https://img9.doubanio.com/view/photo/s_ratio_poster/public/p101.jpg", "title": "苏里南的夏天",
     "url": "https://movie.douban.com/subject/1000002/", "type": "movie", "year": "2019", "sub_title": "", "id": "1000002"},
    {"episode": "", "img": "https://evil.example.com/x.jpg", "title": "某人", "type": "celebrity", "year": "",
     "sub_title": "", "id": "1000003"},
], ensure_ascii=False)

MOBILE_SURINAM = json.dumps({
    "id": "1000001", "title": "苏里南", "original_title": "수리남", "year": "2022", "type": "tv", "is_tv": True,
    "episodes_count": 6, "genres": ["剧情", "动作", "惊悚"], "rating": {"count": 1234, "max": 10, "value": 6.9},
    "pic": {"large": "https://img9.doubanio.com/view/photo/m_ratio_poster/public/p100.jpg",
            "normal": "https://img9.doubanio.com/view/photo/s_ratio_poster/public/p100.jpg"},
    "directors": [{"name": "导演甲"}], "actors": [{"name": f"演员{i}"} for i in range(12)],
    "countries": ["韩国"], "intro": "一个商人接下了政府的秘密任务。", "aka": ["毒枭圣徒", "Narco-Saints"],
    "pubdate": ["2022-09-09(韩国)"]}, ensure_ascii=False)

SUBJECT_PAGE = """<!DOCTYPE html><html><head><title>某电影 (2010)</title>
<script type="application/ld+json">
{
  "@context": "http://schema.org",
  "name": "某电影 Some Film",
  "url": "/subject/2000001/",
  "image": "https://img9.doubanio.com/view/photo/s_ratio_poster/public/p200.jpg",
  "director": [{"@type": "Person", "url": "/celebrity/1/", "name": "导演乙 Director B"}],
  "actor": [{"@type": "Person", "url": "/celebrity/2/", "name": "演员丙"}],
  "datePublished": "2010-07-16",
  "genre": ["\\u79d1\\u5e7b", "\\u60ac\\u7591"],
  "@type": "Movie",
  "description": "第一行
第二行",
  "aggregateRating": {"@type": "AggregateRating", "ratingCount": "999", "ratingValue": "9.4"}
}
</script></head><body><h1><span property="v:itemreviewed">某电影 Some Film</span> <span class="year">(2010)</span></h1>
<div id="info"><span class="pl">又名:</span> 另一个名字 / Another Name<br/></div></body></html>"""


class FakeDouban:
    """fetch(url, headers, cap) → (状态, 跳转地址, 内容)：按地址回答，记下每个请求。"""

    def __init__(self):
        self.calls: list[tuple[str, dict]] = []
        self.pages: dict[str, tuple[int, str, bytes]] = {}
        self.blocked = False

    def add(self, url: str, body, status: int = 200, location: str = "") -> None:
        self.pages[url] = (status, location, body.encode("utf-8") if isinstance(body, str) else body)

    def suggest(self, query: str, body) -> None:
        import urllib.parse
        self.add(libmeta.SUGGEST_URL + urllib.parse.quote(query), body)

    def __call__(self, url, headers, cap):
        self.calls.append((url, headers))
        if self.blocked:
            return 302, "https://sec.douban.com/c?r=x", b""
        if url.startswith(libmeta.SUGGEST_URL) and url not in self.pages:
            return 200, "", b"[]"
        return self.pages.get(url, (404, "", b"not found"))

    def urls(self) -> list[str]:
        return [u for u, _ in self.calls]


def surinam(fake: FakeDouban) -> None:
    fake.suggest("苏里南", SUGGEST_SURINAM)
    fake.add(libmeta.MOBILE_URL.format("1000001"), MOBILE_SURINAM)
    fake.add("https://img9.doubanio.com/view/photo/m_ratio_poster/public/p100.jpg", JPEG)
    fake.add("https://img9.doubanio.com/view/photo/s_ratio_poster/public/p100.jpg", JPEG)


def wire(lib: library.Library, fake: FakeDouban, now=None) -> FakeDouban:
    clock = now or (lambda: 1_800_000_000.0)
    lib.douban = libmeta.Douban(fetch=fake, clock=clock, sleep=lambda _s: None, log=lambda _m: None)
    lib.clock = clock
    return fake


# ---------------------------------------------------------------- names

class OwnerPathTests(unittest.TestCase):
    def test_owner_paths(self):
        found = library.parse_name(f"{SURINAM}/{EPISODE.format(n=1)}")
        self.assertEqual({k: found[k] for k in ("kind", "show", "year", "season", "episode", "alt", "title")},
                         {"kind": "episode", "show": "苏里南", "year": 2022, "season": 1, "episode": 1,
                          "alt": "Narco-Saints", "title": "第 1 集"})
        found = library.parse_name(MASKED)
        self.assertEqual((found["kind"], found["title"], found["year"]), ("movie", "10间敢死队", 2026))
        found = library.parse_name(PROMO)
        self.assertEqual((found["kind"], found["title"], found["year"]), ("video", "夸克网盘能干什么", None))
        # Saved later the same day: tags and a stray repeated character before the year, an English scene name.
        found = library.parse_name("夸克/来自：分享/铁拳教育 4K高清完整版.育（2026）NF DV&HDR/Teach.You.S01E01.mkv")
        self.assertEqual((found["kind"], found["show"], found["year"], found["alt"]), ("episode", "铁拳教育", 2026, "Teach You"))
        # A garbled file name in a folder named after the film (a copy number "(2)" from saving twice).
        found = library.parse_name("夸克/来自：分享/神探之痕迹(2)/SHEN-碳.TC1080P.mp4")
        self.assertEqual((found["kind"], found["title"], found["year"]), ("movie", "神探之痕迹", None))
        self.assertTrue(library.junk_only("TC1080P"))
        self.assertEqual(library.clean_title("什么意思夫妇(2)(1)"), "什么意思夫妇")

    def test_cleaning(self):
        self.assertEqual(library.unmask("苏.里.南 (2022)"), "苏里南 (2022)")
        self.assertEqual(library.unmask("苏 里 南"), "苏里南")
        self.assertEqual(library.unmask("2024 春节 聚会"), "2024 春节 聚会", "real words keep their spaces")
        self.assertEqual(library.unmask("10J间G敢S死D队2026"), "10间敢死队2026")
        self.assertEqual(library.unmask("A计划"), "A计划", "one letter before CJK is a real title")
        self.assertTrue(library.junk_only("4K HQ SDR 高码率 DDP DTS"))
        self.assertTrue(library.junk_only("2160p.NF.WEB-DL.DDP.5.1.Atmos.HDR.H.265"))
        self.assertFalse(library.junk_only("Narco-Saints"))
        self.assertFalse(library.junk_only("夸克网盘能干什么"))
        # 中文标签挨着英文标签也能截掉；年份前的才是片名。
        self.assertEqual(library.parse_name("流浪地球 4K.HDR.NF高码版.mkv")["title"], "流浪地球")
        self.assertEqual(library.parse_name("电影/流浪地球 内封简中字幕.mkv")["title"], "流浪地球")
        # 英文名的电影在带年份的中文文件夹里：片名用中文的；文件夹没有年份（分类文件夹）就不换。
        found = library.parse_name("盗梦空间 (2010)/Inception.2010.1080p.mkv")
        self.assertEqual((found["title"], found["alt"], found["year"]), ("盗梦空间", "Inception", 2010))
        found = library.parse_name("华语电影/Inception.2010.1080p.mkv")
        self.assertEqual((found["title"], found["alt"]), ("Inception", ""))
        # 只有标记的文件名在分类文件夹里：分类文件夹不算片名，再往上找。
        found = library.parse_name("黑客帝国 (1999)/电影/1080p.x264.mkv")
        self.assertEqual((found["title"], found["year"]), ("黑客帝国", 1999))


# ---------------------------------------------------------------- parsing and matching

class ParseTests(unittest.TestCase):
    def test_invisible_marks_are_dropped(self):
        found = libmeta.parse_search(json.dumps({"items": [{"target_type": "movie", "target": {
            "id": "1000123", "title": "神探之痕迹\u200e", "year": "2026"}}]}))
        self.assertEqual(found[0]["title"], "神探之痕迹")

    def test_suggest(self):
        found = libmeta.parse_suggest(SUGGEST_SURINAM)
        self.assertEqual([(c["id"], c["type"], c["year"], c["episodes"]) for c in found],
                         [("1000001", "tv", 2022, 6), ("1000002", "movie", 2019, None)])
        self.assertEqual(found[0]["sub_title"], "수리남")
        self.assertTrue(found[0]["img"].startswith("https://img9.doubanio.com/"))
        self.assertEqual(libmeta.parse_suggest(b"<html>"), [])
        self.assertEqual(libmeta.parse_suggest(json.dumps([{"id": "../x", "title": "a"}])), [])

    def test_mobile(self):
        found = libmeta.parse_mobile(MOBILE_SURINAM)
        self.assertEqual((found["title"], found["original"], found["year"], found["type"], found["rating"],
                          found["episodes"]), ("苏里南", "수리남", 2022, "tv", 6.9, 6))
        self.assertEqual(found["genres"], ["剧情", "动作", "惊悚"])
        self.assertEqual(len(found["actors"]), libmeta.PEOPLE_MAX)
        self.assertIn("Narco-Saints", found["aka"])
        self.assertIn("m_ratio_poster", found["img"])
        self.assertIsNone(libmeta.parse_mobile(b'{"msg": "error"}'))

    def test_subject_page(self):
        found = libmeta.parse_subject(SUBJECT_PAGE)
        self.assertEqual((found["id"], found["title"], found["original"], found["year"], found["type"], found["rating"]),
                         ("2000001", "某电影", "Some Film", 2010, "movie", 9.4))
        self.assertEqual(found["genres"], ["科幻", "悬疑"])
        self.assertEqual(found["directors"], ["导演乙 Director B"])
        self.assertEqual(found["plot"], "第一行 第二行")
        self.assertEqual(found["aka"], ["另一个名字", "Another Name"])
        self.assertIn("m_ratio_poster", found["img"])
        tv = SUBJECT_PAGE.replace('<div id="info">', '<div id="info"><span class="pl">集数:</span> 16<br/>')
        self.assertEqual((libmeta.parse_subject(tv)["type"], libmeta.parse_subject(tv)["episodes"]), ("tv", 16))
        self.assertIsNone(libmeta.parse_subject("<html>no data</html>"))

    def test_image_checks(self):
        self.assertEqual(libmeta.image_kind(JPEG), "jpg")
        self.assertEqual(libmeta.image_kind(PNG), "png")
        self.assertEqual(libmeta.image_kind(b"RIFF\x00\x00\x00\x00WEBPVP8 "), "webp")
        self.assertEqual(libmeta.image_kind(b"<html>"), "")
        self.assertTrue(libmeta.good_image_url("https://img3.doubanio.com/view/photo/s_ratio_poster/public/p1.jpg"))
        for bad in ("http://img3.doubanio.com/x.jpg", "https://img3.doubanio.com.evil.com/x.jpg",
                    "https://evil.com/img3.doubanio.com/x.jpg", "file:///etc/passwd", None):
            self.assertFalse(libmeta.good_image_url(bad), bad)

    def test_pick(self):
        cands = libmeta.parse_suggest(SUGGEST_SURINAM)
        self.assertEqual(libmeta.pick(cands, ["苏里南"], 2022, "tv")["id"], "1000001")
        self.assertEqual(libmeta.pick(cands, ["苏 里 南"], None, "tv")["id"], "1000001", "normalized, no year needed")
        self.assertEqual(libmeta.pick(cands, ["", "수리남"], 2022, "tv")["id"], "1000001", "original title")
        self.assertIsNone(libmeta.pick(cands, ["苏里南"], 2021, "tv"), "year must agree")
        self.assertIsNone(libmeta.pick(cands, ["苏里南"], 2022, "movie"), "type must agree")
        self.assertIsNone(libmeta.pick(cands, ["苏里"], 2022, "tv"), "no partial titles")
        twins = [dict(cands[0]), dict(cands[0], id="1000009")]
        self.assertIsNone(libmeta.pick(twins, ["苏里南"], 2022, "tv"), "two alike → not sure")

    def test_pick_tv_season_suffix_fallback(self):
        seasons = [
            {"id": "gd1", "title": "良医 第一季", "sub_title": "The Good Doctor Season 1", "year": 2017, "type": "tv"},
            {"id": "gd2", "title": "良医 第二季", "sub_title": "The Good Doctor Season 2", "year": 2018, "type": "tv"},
            {"id": "gd4", "title": "良医 第四季", "sub_title": "The Good Doctor Season 4", "year": 2020, "type": "tv"},
        ]
        self.assertEqual(libmeta.pick(seasons, ["良医"], 2020, "tv")["id"], "gd4")
        self.assertEqual(libmeta.pick(seasons, ["良医"], None, "tv")["id"], "gd1")
        self.assertEqual(libmeta.pick(seasons, ["The Good Doctor"], 2018, "tv")["id"], "gd2")
        self.assertIsNone(libmeta.pick(seasons, ["良医"], 2023, "tv"), "wrong year still rejected")
        same_s = [
            {"id": "a1", "title": "某剧 第一季", "sub_title": "", "year": 2017, "type": "tv"},
            {"id": "a2", "title": "某剧 第一季", "sub_title": "", "year": 2021, "type": "tv"},
        ]
        self.assertIsNone(libmeta.pick(same_s, ["某剧"], None, "tv"), "ambiguous same season rejected")


class PolitenessTests(unittest.TestCase):
    def setUp(self):
        self.now = 1_800_000_000.0
        self.slept: list[float] = []
        self.fake = FakeDouban()
        surinam(self.fake)
        self.douban = libmeta.Douban(fetch=self.fake, clock=lambda: self.now, sleep=self.sleep, log=lambda _m: None)

    def sleep(self, seconds):
        self.slept.append(seconds)
        self.now += seconds

    def test_gap_headers_and_no_cookies(self):
        self.douban.suggest("苏里南")
        self.douban.details("1000001")
        self.assertEqual(len(self.slept), 1)
        self.assertGreaterEqual(self.slept[0], libmeta.GAP_S - 0.01)
        for _, headers in self.fake.calls:
            self.assertIn("Mozilla/5.0", headers["User-Agent"])
            self.assertTrue(headers["Referer"].startswith("https://m"))
            self.assertNotIn("Cookie", headers)

    def test_backoff(self):
        for status, location, body in ((403, "", b""), (429, "", b""), (302, "https://sec.douban.com/c?r=1", b""),
                                       (200, "", "<p>检测到有异常请求从你的 IP 发出</p>".encode())):
            self.fake.pages[libmeta.MOBILE_URL.format("7")] = (status, location, body)
            self.douban.blocked_until = 0
            calls = len(self.fake.calls)
            with self.assertRaises(libmeta.Blocked):
                self.douban.details("7")
            self.assertEqual(len(self.fake.calls), calls + 1, "the subject page is not tried while blocked")
            self.assertTrue(self.douban.blocked())
            with self.assertRaises(libmeta.Blocked):
                self.douban.suggest("苏里南")
            self.assertEqual(len(self.fake.calls), calls + 1, "nothing is sent during the back-off")
        self.now += libmeta.BACKOFF_S + 1
        self.assertEqual(self.douban.suggest("苏里南")[0]["id"], "1000001")

    def test_subject_page_fallback_and_image_cap(self):
        self.fake.add(libmeta.MOBILE_URL.format("2000001"), "gone", status=404)
        self.fake.add(libmeta.SUBJECT_URL.format("2000001"), SUBJECT_PAGE)
        self.assertEqual(self.douban.details("2000001")["title"], "某电影")
        url = "https://img9.doubanio.com/view/photo/m_ratio_poster/public/p300.jpg"
        self.fake.add(url, b"<html>not an image</html>")
        with self.assertRaises(libmeta.Failed):
            self.douban.image(url)
        self.fake.add(url, JPEG + bytes(libmeta.POSTER_MAX))
        with self.assertRaises(libmeta.Failed):
            self.douban.image(url)
        with self.assertRaises(libmeta.Failed):
            self.douban.image("https://evil.example.com/p.jpg")
        self.assertFalse(any("evil" in u for u in self.fake.urls()))


# ---------------------------------------------------------------- the library's matcher

class MatcherTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.root = base / "videos"
        for n in range(1, 4):
            lib_base.touch(self.root / SURINAM / EPISODE.format(n=n), lib_base.MP4)
        lib_base.touch(self.root / MASKED, lib_base.MP4)
        lib_base.touch(self.root / PROMO, lib_base.MP4)
        self.now = 1_800_000_000.0
        self.lib = lib_base.quiet(base / "data")
        self.fake = wire(self.lib, FakeDouban(), lambda: self.now)
        surinam(self.fake)
        self.assertTrue(self.lib.add({"kind": "local", "path": str(self.root)})["ok"])

    def tearDown(self):
        self.tmp.cleanup()

    def run_all(self):
        steps = 0
        while self.lib.meta_step():
            steps += 1
            self.assertLess(steps, 20)
        return steps

    def view(self):
        view = self.lib.view()
        return view, {c["guess"]: c for c in view["movies"] + view["videos"]}, {s["guess"]: s for s in view["shows"]}

    def test_matches_the_show_misses_the_masked_film_never_sends_the_promo(self):
        self.assertEqual(self.lib.view()["pending"], 2, "the page polls while titles are pending")
        self.assertEqual(self.run_all(), 2)
        self.assertEqual(self.lib.view()["pending"], 0)
        sent = " ".join(self.fake.urls())
        self.assertNotIn("%E5%A4%B8%E5%85%8B", sent, "an 'other video' title is never sent automatically")
        view, cards, shows = self.view()
        show = shows["苏里南"]
        self.assertEqual((show["title"], show["year"], show["count"]), ("苏里南", 2022, 3))
        self.assertEqual(show["meta"]["rating"], 6.9)
        self.assertEqual(show["meta"]["actors"][:2], ["演员0", "演员1"])
        self.assertTrue(show["art"].startswith(f"api/library/meta-art/{show['key']}"))
        poster = self.lib.art_dir / "douban-1000001.jpg"
        self.assertEqual(poster.read_bytes(), JPEG)
        masked = cards["10间敢死队"]
        self.assertEqual((masked["meta"]["state"], masked["title"], masked["art"]), ("miss", "10间敢死队", ""))
        self.assertIsNone(cards["夸克网盘能干什么"]["meta"])
        meta_file = self.lib.dir / "library-meta.json"
        self.assertEqual(stat.S_IMODE(os.stat(meta_file).st_mode), 0o600)
        # 重新扫描不丢资料，也不再查。
        calls = len(self.fake.calls)
        self.lib.scan()
        self.assertEqual(self.run_all(), 0)
        self.assertEqual(len(self.fake.calls), calls)
        self.assertEqual(self.view()[2]["苏里南"]["title"], "苏里南")
        # 没对上的过几天再试一次。
        self.now += libmeta.MISS_RETRY_S + 1
        self.assertEqual(self.lib.meta_due(), ["m" + cards["10间敢死队"]["id"]])

    def test_a_show_with_several_seasons_drops_the_season_from_douban_title(self):
        """Douban has one entry per season ("苏里南 第一季"); a card holding two seasons doesn't name one."""
        self.run_all()
        key = self.view()[2]["苏里南"]["key"]
        entries = self.lib.meta.all()
        entries[key] = dict(entries[key], title="苏里南 第一季")
        with unittest.mock.patch.object(self.lib.meta, "all", return_value=entries):
            self.assertEqual(self.view()[2]["苏里南"]["title"], "苏里南 第一季", "one season: kept as Douban says")
            with library._LOCK:
                item = next(i for i in self.lib._items.values() if i["kind"] == "episode")
                item["season"] = 2
            self.assertEqual(self.view()[2]["苏里南"]["title"], "苏里南")

    def test_titles_parsed_the_old_way_wait_for_a_rescan(self):
        """An index from before the name cleanup still says "Narco-Saints": don't send that to Douban; scan first."""
        with library._LOCK:
            for item in self.lib._items.values():
                item["pv"] = library.PARSE_VERSION - 1
                if item["kind"] == "episode":
                    item["show"], item["alt"], item["year"] = "Narco-Saints", "", None
        self.lib._save_sources([{**s, "last_scan": self.now} for s in self.lib._load_sources()])
        self.assertEqual(self.lib.meta_due(), [], "nothing is looked up before the rescan")
        self.assertEqual(self.lib.due(), [self.lib._load_sources()[0]["id"]], "the source is rescanned at once")
        self.lib.scan()
        self.assertEqual(self.run_all(), 2)
        self.assertNotIn("Narco-Saints", " ".join(self.fake.urls()), "looked up as 苏里南, found at once")
        self.assertEqual(self.view()[2]["苏里南"]["meta"]["rating"], 6.9)

    def test_empty_suggest_falls_back_to_the_mobile_search(self):
        """Without cookies subject_suggest often answers [] for everything; the mobile search still answers."""
        import urllib.parse
        del self.fake.pages[libmeta.SUGGEST_URL + urllib.parse.quote("苏里南")]
        search = {"count": 2, "items": [
            {"layout": "subject", "target_type": "movie", "target": {"id": "1000099", "title": "苏里南之子", "year": "2001"}},
            {"layout": "subject", "target_type": "tv", "target": {
                "id": "1000001", "title": "苏里南", "year": "2022",
                "cover_url": "https://img9.doubanio.com/view/photo/m_ratio_poster/public/p100.jpg"}}]}
        self.fake.add(libmeta.SEARCH_URL + urllib.parse.quote("苏里南"), json.dumps(search))
        self.run_all()
        self.assertEqual(self.view()[2]["苏里南"]["meta"]["rating"], 6.9)
        self.assertEqual([c["id"] for c in libmeta.parse_search(json.dumps(search))], ["1000099", "1000001"])
        self.assertEqual(libmeta.parse_search(b"<html>"), [])

    def test_unrelated_suggestions_fall_back_to_the_mobile_search(self):
        """subject_suggest gives a few popular hits ("龙" gave "欢迎来龙餐馆"); the fuller mobile search is tried next."""
        import urllib.parse
        self.fake.suggest("苏里南", json.dumps([{"id": "1000098", "title": "苏里南之子", "type": "movie", "year": "2001"}]))
        search = {"items": [{"target_type": "tv", "target": {"id": "1000001", "title": "苏里南", "year": "2022"}}]}
        self.fake.add(libmeta.SEARCH_URL + urllib.parse.quote("苏里南"), json.dumps(search))
        self.run_all()
        self.assertEqual(self.view()[2]["苏里南"]["meta"]["rating"], 6.9)

    def test_english_title_through_aka(self):
        # 中文名查不到（文件夹里是另一个写法）：英文名查出来的候选又名里有 Narco-Saints 才认。
        os.rename(self.root / SURINAM, self.root / "夸克/来自：分享/毒枭圣徒 (2022)")
        self.lib.scan()
        self.fake.suggest("Narco-Saints", SUGGEST_SURINAM)
        self.run_all()
        shows = self.view()[2]
        self.assertEqual(shows["毒枭圣徒"]["title"], "苏里南")
        self.assertEqual(shows["毒枭圣徒"]["meta"]["id"], "1000001")

    def test_blocked_details_are_kept_partial_and_completed_later(self):
        self.fake.add(libmeta.MOBILE_URL.format("1000001"), "", status=403)
        self.run_all()
        show = self.view()[2]["苏里南"]
        self.assertEqual((show["title"], show["meta"]["partial"]), ("苏里南", True), "suggest data kept")
        self.assertTrue(self.lib.douban.blocked())
        self.assertFalse(self.lib.meta_step(), "nothing while blocked")
        surinam(self.fake)
        self.now += libmeta.PARTIAL_RETRY_S + 1
        self.run_all()
        show = self.view()[2]["苏里南"]
        self.assertEqual((show["meta"]["partial"], show["meta"]["rating"]), (False, 6.9))

    def test_manual_choices_are_sticky(self):
        self.run_all()
        _, cards, shows = self.view()
        masked = cards["10间敢死队"]
        self.fake.suggest("敢死队", json.dumps([{"episode": "", "img": "https://img9.doubanio.com/view/photo/s_ratio_poster/public/p500.jpg",
                                               "title": "敢死队", "type": "movie", "year": "2010", "sub_title": "The Expendables",
                                               "id": "3000001"}]))
        self.fake.add(libmeta.MOBILE_URL.format("3000001"), json.dumps(
            {"id": "3000001", "title": "敢死队", "year": "2010", "type": "movie", "rating": {"value": 7.0, "count": 5}}))
        self.fake.add("https://img9.doubanio.com/view/photo/m_ratio_poster/public/p500.jpg", PNG)
        found = self.lib.search("敢死队")
        self.assertEqual(found["candidates"][0]["thumb"], "api/admin/library/douban/thumb/3000001")
        self.assertTrue(self.lib.match(masked["key"], "3000001")["ok"])
        # 不匹配：剧也不用豆瓣的了。
        self.assertTrue(self.lib.unmatch(shows["苏里南"]["key"])["ok"])
        # 文件名的解析变了（PARSE_VERSION、改名）、过了很久：自动的都不碰手动的。
        self.now += libmeta.MISS_RETRY_S * 10
        self.lib.scan()
        self.assertEqual(self.lib.meta_due(), [])
        _, cards, shows = self.view()
        self.assertEqual((cards["10间敢死队"]["title"], cards["10间敢死队"]["meta"]["manual"]), ("敢死队", True))
        self.assertTrue(cards["10间敢死队"]["art"].startswith("api/library/meta-art/"))
        self.assertTrue((self.lib.art_dir / "douban-3000001.png").is_file())
        self.assertIn(cards["10间敢死队"], self.view()[0]["movies"])
        self.assertEqual((shows["苏里南"]["meta"]["state"], shows["苏里南"]["art"]), ("none", ""))
        # 重新取：对上了的重新取详细资料，手动的标记留着。
        self.assertTrue(self.lib.refresh(cards["10间敢死队"]["key"])["meta"]["manual"])

    def test_local_nfo_and_poster_win(self):
        folder = self.root / SURINAM
        lib_base.touch(folder / "poster.jpg", b"\xff\xd8local")
        lib_base.touch(self.root / "夸克/来自：分享/10J间G敢S死D队2026/4K HQ SDR 高码率 DDP DTS.nfo",
                       "<movie><title>本地的片名</title><year>2026</year></movie>".encode())
        lib_base.touch(self.root / MASKED, lib_base.MP4[:5000])     # 换了文件（大小变了）才重新读 .nfo
        self.lib.scan()
        self.fake.suggest("本地的片名", json.dumps([{"episode": "", "title": "本地的片名", "type": "movie", "year": "2026",
                                                   "sub_title": "", "id": "4000001", "img": ""}]))
        self.fake.add(libmeta.MOBILE_URL.format("4000001"), json.dumps(
            {"id": "4000001", "title": "豆瓣的片名", "year": "2026", "type": "movie", "intro": "豆瓣的简介"}))
        self.run_all()
        _, cards, shows = self.view()
        card = cards["本地的片名"]
        self.assertEqual((card["title"], card["plot"]), ("本地的片名", "豆瓣的简介"), "nfo title wins, plot fills in")
        self.assertTrue(shows["苏里南"]["art"].startswith("api/library/art/"), "local poster wins")
        self.assertEqual(shows["苏里南"]["meta"]["rating"], 6.9)

    def test_offline_sends_nothing(self):
        self.assertTrue(self.lib.set_online(False)["ok"])
        self.assertEqual(self.run_all(), 0)
        self.assertFalse(self.lib.search("苏里南")["ok"])
        self.assertFalse(self.lib.refresh("s" + library.Library.show_key("苏里南"))["ok"])
        self.assertEqual(self.fake.calls, [])
        self.assertFalse(self.lib.view()["online"])
        # 开关和来源存在一起；加、删来源不会把它弄丢。
        self.assertFalse(json.loads((self.lib.dir / "library.json").read_text())["online"])
        self.lib.scan()
        self.assertFalse(self.lib.online())
        self.lib.set_online(True)
        self.assertEqual(self.run_all(), 2)


# ---------------------------------------------------------------- endpoints

class EndpointTests(unittest.TestCase):
    selfhost = True
    setUp_relay = watch_base.RelayWatchTests.setUp
    tearDown_relay = watch_base.RelayWatchTests.tearDown
    online = watch_base.RelayWatchTests.online
    request = lib_base.ApiTests.request
    call = lib_base.ApiTests.call

    def setUp(self):
        self.setUp_relay()
        self.cookies["admin"] = "tvs=" + self.accounts.new_session(self.admin, "pc")
        self.root = Path(self.tmp.name) / "videos"
        for n in range(1, 3):
            lib_base.touch(self.root / SURINAM / EPISODE.format(n=n), lib_base.MP4)
        lib_base.touch(self.root / MASKED, lib_base.MP4)
        self.relay.library = lib_base.quiet(Path(self.accounts.path).parent)
        self.fake = wire(self.relay.library, FakeDouban())
        surinam(self.fake)
        self.assertTrue(self.relay.library.add({"kind": "local", "path": str(self.root)})["ok"])
        while self.relay.library.meta_step():
            pass

    def tearDown(self):
        self.tearDown_relay()

    def test_family_reads_admin_changes(self):
        view = self.call("alice", "GET", "/tv/api/library")[1]
        show = view["shows"][0]
        self.assertEqual((show["title"], show["meta"]["rating"]), ("苏里南", 6.9))
        self.assertNotIn("doubanio", json.dumps(view), "the page never gets Douban image addresses")
        art = show["art"].split("?")[0]
        status, response, body = self.request("GET", "/tv/" + art, "alice")
        self.assertEqual((status, response.getheader("Content-Type"), body), (200, "image/jpeg", JPEG))
        for who in ("guest", None):
            self.assertEqual(self.request("GET", "/tv/" + art, who)[0], 404)
            self.assertEqual(self.request("GET", "/tv/api/library", who)[0], 404)
        key = view["movies"][0]["key"]
        changes = (("GET", "/tv/api/admin/library/douban?q=%E8%8B%8F%E9%87%8C%E5%8D%97", None),
                   ("POST", "/tv/api/admin/library/match", {"key": key, "id": "1000001"}),
                   ("POST", "/tv/api/admin/library/match", {"key": key, "none": True}),
                   ("POST", "/tv/api/admin/library/meta/refresh", {"key": key}),
                   ("POST", "/tv/api/admin/library/settings", {"online": False}))
        for who in ("alice", "guest", None):
            for method, path, body in changes:
                self.assertEqual(self.call(who, method, path, body)[0], 404, (who, path))
        calls = len(self.fake.calls)
        found = self.call("admin", "GET", "/tv/api/admin/library/douban?q=%E8%8B%8F%E9%87%8C%E5%8D%97")[1]
        self.assertEqual(found["candidates"][0]["id"], "1000001")
        self.assertEqual(self.request("GET", "/tv/" + found["candidates"][0]["thumb"], "alice")[0], 404)
        status, _, body = self.request("GET", "/tv/" + found["candidates"][0]["thumb"], "admin")
        self.assertEqual((status, body[:3]), (200, JPEG[:3]))
        self.assertEqual(self.request("GET", "/tv/api/admin/library/douban/thumb/999", "admin")[0], 404, "only seen ones")
        self.assertGreater(len(self.fake.calls), calls)
        answer = self.call("admin", "POST", "/tv/api/admin/library/match", {"key": key, "id": "1000001"})[1]
        self.assertTrue(answer["ok"] and answer["meta"]["manual"], answer)
        self.assertFalse(self.call("admin", "POST", "/tv/api/admin/library/match", {"key": "../x", "id": "1"})[1]["ok"])
        self.assertTrue(self.call("admin", "POST", "/tv/api/admin/library/match", {"key": key, "none": True})[1]["ok"])
        self.assertTrue(self.call("admin", "POST", "/tv/api/admin/library/settings", {"online": False})[1]["ok"])
        self.assertFalse(self.call("admin", "GET", "/tv/api/admin/library")[1]["online"])
        actions = sorted(r["action"] for r in self.accounts.audit_rows(100) if r["action"].startswith("library."))
        self.assertEqual(actions, ["library.match", "library.settings", "library.unmatch"])


# ---------------------------------------------------------------- seasons

def _tv(did: str, title: str, year: int, episodes: int) -> dict:
    return {"id": did, "title": title, "type": "movie", "year": str(year), "episode": str(episodes), "sub_title": "",
            "img": "", "url": f"https://movie.douban.com/subject/{did}/"}


class SeasonTests(unittest.TestCase):
    """A show with several seasons: Douban has one entry per season ("X医生 第一季", "X医生 第2季"), each with its own
    poster and rating. Each season is looked up as "<show> 第N季"; the page gets season_rows and the season the viewer
    is on. A show renamed by a parser change keeps its matches; a rename that finds nothing keeps the old match."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.root = base / "videos"
        for rel in ("X医生 (2012)/S01/S01E01.mkv", "X医生 (2012)/S01/S01E02.mkv", "X医生 (2012)/S02/S02E01.mkv"):
            lib_base.touch(self.root / rel, lib_base.MP4)
        self.lib = lib_base.quiet(base / "data")
        self.fake = wire(self.lib, FakeDouban())
        self.fake.suggest("X医生", json.dumps([_tv("2000000", "X医生", 2012, 8)]))
        self.fake.suggest("X医生 第1季", json.dumps([_tv("2000001", "X医生 第一季", 2012, 8),
                                                      _tv("2000009", "X医生 第一季 特别篇", 2012, 1)]))
        self.fake.suggest("X医生 第2季", json.dumps([_tv("2000002", "X医生 第2季", 2013, 9)]))
        self.assertTrue(self.lib.add({"kind": "local", "path": str(self.root)})["ok"])
        self.key = self.lib.show_key("X医生")

    def tearDown(self):
        self.tmp.cleanup()

    def run_all(self):
        steps = 0
        while self.lib.meta_step():
            steps += 1
            self.assertLess(steps, 20)

    def test_each_season_has_its_own_entry(self):
        titles = self.lib.titles()
        self.assertEqual({k: (v["kind"], v["season"], v["year"]) for k, v in titles.items() if v["kind"] == "season"},
                         {f"s{self.key}-1": ("season", 1, 2012), f"s{self.key}-2": ("season", 2, None)},
                         "the folder's year is the show's: only season 1 is held to it")
        self.run_all()
        entries = self.lib.meta.all()
        self.assertEqual(entries[f"s{self.key}-1"]["title"], "X医生 第一季")
        self.assertEqual(entries[f"s{self.key}-2"]["title"], "X医生 第2季", "arabic or Chinese numerals both count")
        self.assertEqual(entries[f"s{self.key}"]["title"], "X医生")
        show = self.lib.view({self.key: 2})["shows"][0]
        self.assertEqual([(r["n"], r["count"], r["title"]) for r in show["season_rows"]],
                         [(1, 2, "X医生 第一季"), (2, 1, "X医生 第2季")])
        self.assertEqual((show["now_season"], show["seasons"]), (2, 2))
        self.assertNotIn("now_season", self.lib.view()["shows"][0], "nothing watched: no season of one's own")

    def test_seasons_use_the_shows_douban_name(self):
        """The files say "绝命毒师 Breaking Bad"; Douban says "绝命毒师 第三季": the season is looked up under the name the
        show matched on Douban (season dropped), then under the Chinese half of the file's name."""
        for rel in ("Breaking Bad/S01/绝命毒师 Breaking Bad S01E01.mkv", "Breaking Bad/S03/绝命毒师 Breaking Bad S03E01.mkv"):
            lib_base.touch(self.root / rel, lib_base.MP4)
        self.lib.scan()
        self.fake.suggest("绝命毒师 Breaking Bad", json.dumps([_tv("3000001", "绝命毒师 第一季", 2008, 7)]))
        self.fake.suggest("绝命毒师 第3季", json.dumps([_tv("3000003", "绝命毒师 第三季", 2010, 13)]))
        self.fake.suggest("绝命毒师 第1季", json.dumps([_tv("3000001", "绝命毒师 第一季", 2008, 7)]))
        key = "s" + self.lib.show_key("绝命毒师 Breaking Bad")
        self.lib.meta.put(key, {"state": "matched", "manual": True, "id": "3000001", "title": "绝命毒师 第一季",
                                "q": "", "at": 1})
        self.run_all()
        self.assertEqual(self.lib.meta.get(key + "-3")["title"], "绝命毒师 第三季")
        self.assertEqual(self.lib.meta.get(key + "-1")["title"], "绝命毒师 第一季")

    def test_a_single_season_show_has_no_season_rows(self):
        lib_base.touch(self.root / "某剧 (2020)/S01E01.mkv", lib_base.MP4)
        self.lib.scan()
        self.assertFalse([k for k, v in self.lib.titles().items() if v["kind"] == "season" and "-" in k
                          and k.startswith("s" + self.lib.show_key("某剧"))])
        shows = {s["title"]: s for s in self.lib.view()["shows"]}
        self.assertNotIn("season_rows", shows["某剧"])

    def test_a_renamed_show_keeps_its_matches(self):
        self.run_all()
        self.lib.meta.put(f"s{self.key}-2", dict(self.lib.meta.get(f"s{self.key}-2"), manual=True))
        real = library.parse_name
        renamed = lambda rel: dict(real(rel), show="Doctor X") if real(rel)["kind"] == "episode" else real(rel)
        with mock.patch.object(library, "parse_name", renamed), \
                mock.patch.object(library, "PARSE_VERSION", library.PARSE_VERSION + 1):
            self.lib.scan()
        new = self.lib.show_key("Doctor X")
        entries = self.lib.meta.all()
        self.assertEqual(entries[f"s{new}"]["title"], "X医生")
        self.assertEqual((entries[f"s{new}-2"]["title"], entries[f"s{new}-2"]["manual"]), ("X医生 第2季", True))
        calls = len(self.fake.calls)
        with mock.patch.object(library, "parse_name", renamed), \
                mock.patch.object(library, "PARSE_VERSION", library.PARSE_VERSION + 1):
            self.run_all()
        self.assertEqual(len(self.fake.calls), calls, "carried entries are not looked up again under the new name")

    def test_one_show_per_season_before_becomes_that_season(self):
        real = library.parse_name
        per_season = lambda rel: dict(real(rel), show=f"X医生S0{real(rel)['season']}") \
            if real(rel)["kind"] == "episode" else real(rel)
        with mock.patch.object(library, "parse_name", per_season), \
                mock.patch.object(library, "PARSE_VERSION", library.PARSE_VERSION - 1):
            self.lib.scan()
        old = "s" + self.lib.show_key("X医生S02")
        self.lib.meta.put(old, {"state": "matched", "manual": True, "id": "2000002", "title": "X医生 第2季",
                                "q": "X医生S02|||show", "at": 1})
        self.lib.scan()                            # parsed the current way: one show, two seasons
        entry = self.lib.meta.get(f"s{self.key}-2")
        self.assertEqual((entry["title"], entry["manual"]), ("X医生 第2季", True))
        self.assertIsNone(self.lib.meta.get(f"s{self.key}"), "the show itself is looked up on its own")

    def test_a_new_name_that_finds_nothing_keeps_the_old_match(self):
        self.run_all()
        key = f"s{self.key}"
        self.lib.meta.put(key, dict(self.lib.meta.get(key), q="旧的片名|||show"))
        self.lib._lookup(key, self.lib.titles()[key])
        self.assertEqual(self.lib.meta.get(key)["state"], "matched")
        self.fake.suggest("X医生", "[]")
        self.lib.meta.put(key, dict(self.lib.meta.get(key), q="旧的片名|||show"))
        entry = self.lib._lookup(key, self.lib.titles()[key])
        self.assertEqual((entry["state"], entry["title"], entry["q"]), ("matched", "X医生", "X医生||2012|show"))

    def test_good_image_url_rejects_douban_default_placeholder(self):
        self.assertFalse(libmeta.good_image_url(
            "https://img2.doubanio.com/f/frodo/753fa1e93c945e533e52dddab73b2b55a1083083/pics/subject/movie_large.jpg"
        ))
        self.assertFalse(libmeta.good_image_url(
            "https://img1.doubanio.com/f/movie/123/pics/subject/tv_default_large.png"
        ))
        self.assertTrue(libmeta.good_image_url(
            "https://img2.doubanio.com/view/photo/m_ratio_poster/public/p1234567890.jpg"
        ))


class CensoredAndManualMatchTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.root = base / "videos"
        self.lib = lib_base.quiet(base / "data")
        self.fake = wire(self.lib, FakeDouban())

    def tearDown(self):
        self.tmp.cleanup()

    def test_censored_cjk_pick_and_auto_match(self):
        # Direct libmeta.pick checks
        cands = [
            {"id": "35087699", "title": "咒术回战0", "sub_title": "劇場版 呪術廻戦 0", "year": 2021, "type": "movie"},
            {"id": "35087700", "title": "咒术回战", "sub_title": "呪術廻戦", "year": 2020, "type": "tv"},
        ]
        self.assertEqual(libmeta.pick(cands, ["咒S回战0"], None, None)["id"], "35087699")
        self.assertEqual(libmeta.pick(cands, ["咒S回战0"], 2021, "movie")["id"], "35087699")
        self.assertIsNone(libmeta.pick(cands, ["咒S回战0"], 2022, "movie"), "wrong year still rejected")
        self.assertIsNone(libmeta.pick(cands, ["咒S回战0"], 2021, "tv"), "wrong type still rejected")
        # Ambiguity rejected
        ambiguous = [
            {"id": "1", "title": "死亡笔记", "sub_title": "", "year": 2006, "type": "tv"},
            {"id": "2", "title": "死神笔记", "sub_title": "", "year": 2006, "type": "tv"},
        ]
        self.assertIsNone(libmeta.pick(ambiguous, ["死W笔记"], 2006, "tv"))
        # Legitimate mixed titles are never expanded as censored wildcards
        self.assertIsNone(libmeta.pick([{"id": "9", "title": "战警", "sub_title": "", "year": 2000, "type": "movie"}],
                                       ["X战警"], 2000, "movie"))
        self.assertIsNone(libmeta.pick([{"id": "10", "title": "甲计划", "sub_title": "", "year": 1983, "type": "movie"}],
                                       ["A计划"], 1983, "movie"))

        # End-to-end auto-match for 咒S回战0 日语官中 (2021)
        lib_base.touch(self.root / "电影" / "咒S回战0 (2021) 日语官中.mkv", lib_base.MP4)
        self.assertTrue(self.lib.add({"kind": "local", "path": str(self.root)})["ok"])
        self.fake.suggest("咒S回战0", "[]")
        self.fake.suggest("咒回战0", json.dumps([{
            "id": "35087699", "title": "咒术回战0", "sub_title": "劇場版 呪術廻戦 0",
            "year": "2021", "type": "movie", "episode": "",
            "img": "https://img9.doubanio.com/view/photo/s_ratio_poster/public/p350.jpg",
        }], ensure_ascii=False))
        self.fake.add(libmeta.MOBILE_URL.format("35087699"), json.dumps({
            "id": "35087699", "title": "咒术回战0", "year": "2021", "type": "movie",
            "rating": {"value": 8.0, "count": 500},
            "pic": {"large": "https://img9.doubanio.com/view/photo/m_ratio_poster/public/p350.jpg"},
        }, ensure_ascii=False))
        self.fake.add("https://img9.doubanio.com/view/photo/m_ratio_poster/public/p350.jpg", JPEG)
        while self.lib.meta_step():
            pass
        movie = self.lib.view()["movies"][0]
        self.assertEqual((movie["title"], movie["year"], movie["meta"]["id"]), ("咒术回战0", 2021, "35087699"))
        self.assertTrue((self.lib.art_dir / "douban-35087699.jpg").is_file())

        # Manual search fallback for censored query with noise
        found = self.lib.search("咒S回战0 日语官中")
        self.assertTrue(found["ok"], found)
        self.assertEqual(found["candidates"][0]["id"], "35087699")

    def test_manual_match_clears_miss_for_movie_and_show_and_downloads_poster(self):
        lib_base.touch(self.root / "GEIAMEDEQINGSHU2026-1.mp4", lib_base.MP4)
        lib_base.touch(self.root / "死W笔记" / "S01E01.mkv", lib_base.MP4)
        self.assertTrue(self.lib.add({"kind": "local", "path": str(self.root)})["ok"])
        while self.lib.meta_step():
            pass
        view = self.lib.view()
        movie = view["movies"][0]
        show = view["shows"][0]
        self.assertEqual(movie["guess"], "GEIAMEDEQINGSHU")
        self.assertEqual(movie["year"], 2026)
        self.assertEqual(movie["meta"]["state"], "miss")
        self.assertEqual(show["meta"]["state"], "miss")

        self.fake.add(libmeta.MOBILE_URL.format("4000001"), json.dumps({
            "id": "4000001", "title": "给阿嬷的情书", "year": "2026", "type": "movie",
            "rating": {"value": 8.5, "count": 100},
            "pic": {"large": "https://img9.doubanio.com/view/photo/m_ratio_poster/public/p400.jpg"},
        }, ensure_ascii=False))
        self.fake.add("https://img9.doubanio.com/view/photo/m_ratio_poster/public/p400.jpg", JPEG)
        self.fake.add(libmeta.MOBILE_URL.format("4000002"), json.dumps({
            "id": "4000002", "title": "死亡笔记", "year": "2006", "type": "tv", "is_tv": True,
            "episodes_count": 37, "rating": {"value": 9.2, "count": 9000},
            "pic": {"large": "https://img9.doubanio.com/view/photo/m_ratio_poster/public/p401.jpg"},
        }, ensure_ascii=False))
        self.fake.add("https://img9.doubanio.com/view/photo/m_ratio_poster/public/p401.jpg", PNG)

        self.lib._meta_failed[movie["key"]] = 1_800_000_000.0
        self.lib.prioritize_meta([movie["key"], show["key"]])

        res_m = self.lib.match(movie["key"], "4000001")
        self.assertTrue(res_m["ok"], res_m)
        self.assertEqual((res_m["key"], res_m["meta"]["state"], res_m["meta"]["manual"], res_m["meta"]["title"]),
                         (movie["key"], "matched", True, "给阿嬷的情书"))
        self.assertTrue(res_m["art"].startswith(f"api/library/meta-art/{movie['key']}"))
        self.assertTrue((self.lib.art_dir / "douban-4000001.jpg").is_file())
        self.assertNotIn(movie["key"], self.lib._meta_failed)
        self.assertNotIn(movie["key"], self.lib._meta_priority)

        res_s = self.lib.match(show["key"], "4000002")
        self.assertTrue(res_s["ok"], res_s)
        self.assertEqual((res_s["key"], res_s["meta"]["state"], res_s["meta"]["manual"], res_s["meta"]["title"]),
                         (show["key"], "matched", True, "死亡笔记"))
        self.assertTrue(res_s["art"].startswith(f"api/library/meta-art/{show['key']}"))
        self.assertTrue((self.lib.art_dir / "douban-4000002.png").is_file())
        self.assertNotIn(show["key"], self.lib._meta_priority)

        after = self.lib.view()
        self.assertEqual(after["movies"][0]["title"], "给阿嬷的情书")
        self.assertEqual(after["shows"][0]["title"], "死亡笔记")


if __name__ == "__main__":
    unittest.main()
