"""Tests for extended .nfo parsing, XML rendering, safe local export, and admin HTTP route."""

import http.client
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from server.relay import library
from tests import test_relay_library as lib_tests
from tests import test_relay_watch as watch_base


def touch(path: Path, data: bytes = b"") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


class ParseNfoExtendedTests(unittest.TestCase):
    def test_extended_fields_and_caps(self):
        xml = """<?xml version="1.0" encoding="utf-8"?>
<movie>
  <title> 盗梦空间 </title>
  <year>2010</year>
  <rating>8.84</rating>
  <plot> A thief steals secrets. </plot>
  <genre>科幻</genre>
  <genre>科幻</genre>
  <genre>悬疑</genre>
  <genre>动作</genre>
  <genre>冒险</genre>
  <genre>剧情</genre>
  <genre>犯罪</genre>
  <genre>惊悚</genre>
  <genre>奇幻</genre>
  <genre>ExtraGenre</genre>
  <country>""" + ("美国/" * 25) + """</country>
  <director>Christopher Nolan</director>
  <director>christopher nolan</director>
  <director>Director 2</director>
  <director>Director 3</director>
  <director>Director 4</director>
  <director>Director 5</director>
  <actor><name>Leonardo DiCaprio</name></actor>
  <actor><name>leonardo dicaprio</name></actor>
  <actor><role>No Name Role</role></actor>
  <actor><name>Joseph Gordon-Levitt</name></actor>
  <actor><name>Actor 3</name></actor>
  <actor><name>Actor 4</name></actor>
  <actor><name>Actor 5</name></actor>
  <actor><name>Actor 6</name></actor>
  <actor><name>Actor 7</name></actor>
  <actor><name>Actor 8</name></actor>
  <actor><name>Actor 9</name></actor>
</movie>
https://www.imdb.com/title/tt1375666/
"""
        parsed = library.parse_nfo(xml.encode("utf-8"))
        self.assertEqual(parsed["kind"], "movie")
        self.assertEqual(parsed["title"], "盗梦空间")
        self.assertEqual(parsed["year"], 2010)
        self.assertEqual(parsed["rating"], 8.8)
        self.assertEqual(parsed["plot"], "A thief steals secrets.")
        self.assertEqual(len(parsed["genres"]), 8)
        self.assertEqual(parsed["genres"][:3], ["科幻", "悬疑", "动作"])
        self.assertEqual(len(parsed["country"]), 60)
        self.assertEqual(parsed["directors"], ["Christopher Nolan", "Director 2", "Director 3", "Director 4"])
        self.assertEqual(len(parsed["actors"]), 8)
        self.assertEqual(parsed["actors"][0], "Leonardo DiCaprio")

    def test_ratings_nested_value_and_invalid_rejected(self):
        nested = (
            b"<movie><title>T</title><ratings>"
            b'<rating name="tmdb" max="10"><value>7.26</value></rating>'
            b'<rating name="imdb" max="10" default="true"><value>8.55</value></rating>'
            b"</ratings></movie>"
        )
        self.assertEqual(library.parse_nfo(nested)["rating"], 8.6)

        fallback = (
            b"<movie><title>T</title><rating>  </rating><ratings>"
            b'<rating name="tmdb"><value>9.1</value></rating>'
            b"</ratings></movie>"
        )
        self.assertEqual(library.parse_nfo(fallback)["rating"], 9.1)

        zero_ok = b"<movie><title>T</title><rating>0.0</rating></movie>"
        self.assertEqual(library.parse_nfo(zero_ok)["rating"], 0.0)

        for bad in (b"-0.1", b"10.1", b"nan", b"inf", b"abc"):
            parsed = library.parse_nfo(b"<movie><title>T</title><rating>" + bad + b"</rating></movie>")
            self.assertNotIn("rating", parsed, bad)

    def test_xxe_rejected(self):
        for payload in (
            b'<?xml version="1.0"?><!DOCTYPE m [<!ENTITY xxe "boom">]><movie><title>&xxe;</title></movie>',
            b'<!doctype movie><movie><title>x</title></movie>',
            b'<movie><!ENTITY a "b"><title>x</title></movie>',
        ):
            self.assertEqual(library.parse_nfo(payload), {})


class RenderNfoTests(unittest.TestCase):
    def test_movie_and_tvshow_round_trip_and_escaping(self):
        meta = {
            "title": 'War & Peace <"Special"> Edition',
            "year": 2021,
            "rating": 8.76,
            "plot": 'A & B < C > D "quoted" story.',
            "genres": ["Drama", "Sci-Fi & Fantasy"],
            "country": "UK & US",
            "directors": ['Jane "J" Doe', "Bob & Ray"],
            "actors": ["Alice <One>", "Charlie & Two"],
        }
        movie_xml = library.render_movie_nfo(meta)
        self.assertTrue(movie_xml.startswith('<?xml version="1.0" encoding="utf-8" standalone="yes"?>\n<movie>'))
        self.assertIn("&amp;", movie_xml)
        self.assertIn("&lt;", movie_xml)
        self.assertIn("&gt;", movie_xml)
        parsed_movie = library.parse_nfo(movie_xml.encode("utf-8"))
        self.assertEqual(parsed_movie, {
            "kind": "movie",
            "title": meta["title"],
            "year": 2021,
            "rating": 8.8,
            "plot": meta["plot"],
            "genres": meta["genres"],
            "country": meta["country"],
            "directors": meta["directors"],
            "actors": meta["actors"],
        })

        show_xml = library.render_tvshow_nfo(meta)
        self.assertTrue(show_xml.startswith('<?xml version="1.0" encoding="utf-8" standalone="yes"?>\n<tvshow>'))
        parsed_show = library.parse_nfo(show_xml.encode("utf-8"))
        self.assertEqual(parsed_show["kind"], "show")
        self.assertEqual(parsed_show["title"], meta["title"])
        self.assertEqual(parsed_show["rating"], 8.8)
        self.assertEqual(parsed_show["actors"], meta["actors"])


class ExportNfoTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.data = base / "data"
        self.root = base / "videos"
        self.outside = base / "outside"
        self.outside.mkdir(parents=True, exist_ok=True)
        touch(self.root / "Movies" / "Inception.2010.mp4", lib_tests.MP4)
        touch(self.root / "Shows" / "Lost" / "Season 1" / "Lost.S01E01.mp4", lib_tests.MP4[:1000])
        touch(self.root / "Shows" / "Lost" / "Season 1" / "Lost.S01E02.mp4", lib_tests.MP4[:1000])
        self.lib = lib_tests.quiet(self.data)
        res = self.lib.add({"kind": "local", "path": str(self.root)})
        self.assertTrue(res["ok"], res)
        self.dav_server, _ = lib_tests.dav_server(lib_tests.DAV_FILES)
        self.dav_url = f"http://127.0.0.1:{self.dav_server.server_address[1]}/dav"
        dav_res = self.lib.add({"kind": "webdav", "name": "网盘", "url": self.dav_url,
                                "user": "family", "password": lib_tests.PASSWORD})
        self.assertTrue(dav_res["ok"], dav_res)
        self.movie = next(i for i in self.lib.items() if i["path"] == "Movies/Inception.2010.mp4")
        self.ep = next(i for i in self.lib.items() if i["path"] == "Shows/Lost/Season 1/Lost.S01E01.mp4")
        self.show_id = self.lib.show_key(self.ep["show"])
        self.dav_movie = next(i for i in self.lib.items() if i["source"] == dav_res["source"]["id"]
                              and i["kind"] == "movie")
        self.lib.meta.put("m" + self.movie["id"], {
            "state": "matched",
            "title": "盗梦空间",
            "year": 2010,
            "rating": 9.4,
            "plot": "Dream heist.",
            "genres": ["科幻", "悬疑"],
            "countries": ["美国", "英国"],
            "directors": ["克里斯托弗·诺兰"],
            "actors": ["莱昂纳多·迪卡普里奥"],
        })
        self.lib.meta.put("s" + self.show_id, {
            "state": "matched",
            "title": "迷失",
            "year": 2004,
            "rating": 8.7,
            "plot": "Island survival.",
            "genres": ["剧情", "悬疑"],
            "countries": ["美国"],
            "directors": ["J·J·艾布拉姆斯"],
            "actors": ["马修·福克斯"],
        })

    def tearDown(self):
        self.dav_server.shutdown()
        self.dav_server.server_close()
        self.tmp.cleanup()

    def test_movie_and_show_export_skip_and_overwrite(self):
        res = self.lib.export_nfo(item_id=self.movie["id"])
        self.assertEqual(res, {"ok": True, "written": True, "path": "Movies/Inception.2010.nfo"})
        nfo_path = self.root / "Movies" / "Inception.2010.nfo"
        self.assertTrue(nfo_path.is_file())
        parsed = library.parse_nfo(nfo_path.read_bytes())
        self.assertEqual(parsed, {
            "kind": "movie",
            "title": "盗梦空间",
            "year": 2010,
            "rating": 9.4,
            "plot": "Dream heist.",
            "genres": ["科幻", "悬疑"],
            "country": "美国",
            "directors": ["克里斯托弗·诺兰"],
            "actors": ["莱昂纳多·迪卡普里奥"],
        })

        # Existing .nfo skipped when overwrite=False
        nfo_path.write_text("<movie><title>Keep Me</title></movie>", encoding="utf-8")
        skipped = self.lib.export_nfo(item_id=self.movie["id"], overwrite=False)
        self.assertEqual(skipped, {
            "ok": True,
            "skipped": True,
            "path": "Movies/Inception.2010.nfo",
            "message": "已存在 .nfo（未覆盖）",
        })
        self.assertIn("Keep Me", nfo_path.read_text(encoding="utf-8"))

        # Overwrite=True replaces it
        overwritten = self.lib.export_nfo(item_id=self.movie["id"], overwrite=True)
        self.assertEqual(overwritten, {"ok": True, "written": True, "path": "Movies/Inception.2010.nfo"})
        self.assertEqual(library.parse_nfo(nfo_path.read_bytes())["title"], "盗梦空间")

        # Show writes tvshow.nfo inside show directory (above Season 1)
        show_res = self.lib.export_nfo(show_id=self.show_id)
        self.assertEqual(show_res, {"ok": True, "written": True, "path": "Shows/Lost/tvshow.nfo"})
        show_nfo = self.root / "Shows" / "Lost" / "tvshow.nfo"
        self.assertTrue(show_nfo.is_file())
        parsed_show = library.parse_nfo(show_nfo.read_bytes())
        self.assertEqual(parsed_show["kind"], "show")
        self.assertEqual(parsed_show["title"], "迷失")
        self.assertEqual(parsed_show["rating"], 8.7)
        self.assertEqual(parsed_show["country"], "美国")

    def test_webdav_and_invalid_targets_rejected(self):
        res = self.lib.export_nfo(item_id=self.dav_movie["id"])
        self.assertEqual(res, {"ok": False, "error": "仅支持为本机文件夹片库导出 .nfo"})
        self.assertFalse(self.lib.export_nfo()["ok"])
        self.assertFalse(self.lib.export_nfo(item_id=self.movie["id"], show_id=self.show_id)["ok"])
        self.assertFalse(self.lib.export_nfo(item_id=self.ep["id"])["ok"])

    def test_symlink_escapes_and_traversal_rejected(self):
        # 1. Target .nfo is a symlink pointing outside
        outside_nfo = self.outside / "evil.nfo"
        outside_nfo.write_text("original", encoding="utf-8")
        link_nfo = self.root / "Movies" / "Inception.2010.nfo"
        os.symlink(outside_nfo, link_nfo)
        res = self.lib.export_nfo(item_id=self.movie["id"], overwrite=True)
        self.assertFalse(res["ok"])
        self.assertEqual(outside_nfo.read_text(encoding="utf-8"), "original")
        link_nfo.unlink()

        # 2. Video file is a symlink pointing outside
        outside_vid = touch(self.outside / "secret.mp4", b"secret")
        sym_vid = self.root / "Movies" / "LinkVid.2020.mp4"
        os.symlink(outside_vid, sym_vid)
        sid = self.movie["source"]
        sym_id = library.item_id(sid, "Movies/LinkVid.2020.mp4")
        with library._LOCK:
            self.lib._items[sym_id] = {
                "id": sym_id, "source": sid, "path": "Movies/LinkVid.2020.mp4",
                "title": "LinkVid", "year": 2020, "kind": "movie", "ext": ".mp4",
            }
        self.assertFalse(self.lib.export_nfo(item_id=sym_id)["ok"])
        self.assertFalse((self.outside / "LinkVid.2020.nfo").exists())

        # 3. Symlink directory pointing outside
        sym_dir = self.root / "LinkedDir"
        os.symlink(self.outside, sym_dir)
        dir_id = library.item_id(sid, "LinkedDir/secret.mp4")
        with library._LOCK:
            self.lib._items[dir_id] = {
                "id": dir_id, "source": sid, "path": "LinkedDir/secret.mp4",
                "title": "Secret", "year": 2020, "kind": "movie", "ext": ".mp4",
            }
        self.assertFalse(self.lib.export_nfo(item_id=dir_id)["ok"])
        self.assertFalse((self.outside / "secret.nfo").exists())

        # 4. Path traversal
        trav_id = library.item_id(sid, "../outside/secret.mp4")
        with library._LOCK:
            self.lib._items[trav_id] = {
                "id": trav_id, "source": sid, "path": "../outside/secret.mp4",
                "title": "Trav", "year": 2020, "kind": "movie", "ext": ".mp4",
            }
        self.assertFalse(self.lib.export_nfo(item_id=trav_id)["ok"])
        self.assertFalse((self.outside / "secret.nfo").exists())


class ExportNfoHttpTests(unittest.TestCase):
    selfhost = True
    setUp_relay = watch_base.RelayWatchTests.setUp
    tearDown_relay = watch_base.RelayWatchTests.tearDown
    online = watch_base.RelayWatchTests.online

    def setUp(self):
        self.setUp_relay()
        self.cookies["admin"] = "tvs=" + self.accounts.new_session(self.admin, "pc")
        self.root = Path(self.tmp.name) / "videos"
        touch(self.root / "Inception.2010.mp4", lib_tests.MP4)
        touch(self.root / "家庭剧" / "S01E01.mp4", lib_tests.MP4[:1000])
        self.logs = []
        self.relay.library = lib_tests.quiet(Path(self.accounts.path).parent, self.logs)

    def tearDown(self):
        self.tearDown_relay()

    def request(self, method, path, who=None, body=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.manage.server_address[1], timeout=20)
        try:
            headers = {}
            if who:
                headers["Cookie"] = self.cookies[who]
            data = None
            if body is not None:
                data = json.dumps(body, ensure_ascii=False).encode("utf-8")
                headers["Content-Type"] = "application/json"
            connection.request(method, path, body=data, headers=headers)
            response = connection.getresponse()
            raw = response.read()
            return response.status, (json.loads(raw) if raw and response.getheader("Content-Type", "").startswith("application/json") else None)
        finally:
            connection.close()

    def test_admin_only_export_nfo_route(self):
        status, added = self.request("POST", "/tv/api/admin/library", "admin",
                                     {"kind": "local", "path": str(self.root)})
        self.assertEqual(status, 200)
        self.assertTrue(added["ok"], added)
        movie = next(i for i in self.relay.library.items() if i["path"] == "Inception.2010.mp4")

        for who in (None, "guest", "alice"):
            status, _ = self.request("POST", "/tv/api/admin/library/export-nfo", who, {"id": movie["id"]})
            self.assertEqual(status, 404, f"expected 404 for {who}")
        self.assertFalse((self.root / "Inception.2010.nfo").exists())

        status, res = self.request("POST", "/tv/api/admin/library/export-nfo", "admin", {"id": movie["id"]})
        self.assertEqual(status, 200)
        self.assertEqual(res, {"ok": True, "written": True, "path": "Inception.2010.nfo"})
        self.assertTrue((self.root / "Inception.2010.nfo").is_file())

        status, skipped = self.request("POST", "/tv/api/admin/library/export-nfo", "admin",
                                       {"id": movie["id"], "overwrite": False})
        self.assertEqual(status, 200)
        self.assertTrue(skipped["skipped"])

        status, overwritten = self.request("POST", "/tv/api/admin/library/export-nfo", "admin",
                                           {"id": movie["id"], "overwrite": True})
        self.assertEqual(status, 200)
        self.assertTrue(overwritten["written"])

        ep = next(i for i in self.relay.library.items() if i["kind"] == "episode")
        show_id = self.relay.library.show_key(ep["show"])
        status, show_res = self.request("POST", "/tv/api/admin/library/export-nfo", "admin", {"show_id": show_id})
        self.assertEqual(status, 200)
        self.assertEqual(show_res, {"ok": True, "written": True, "path": "家庭剧/tvshow.nfo"})
        self.assertTrue((self.root / "家庭剧" / "tvshow.nfo").is_file())

        actions = [r["action"] for r in self.accounts.audit_rows(50)]
        self.assertIn("library.export_nfo", actions)


if __name__ == "__main__":
    unittest.main()
