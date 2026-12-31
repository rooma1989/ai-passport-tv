"""Unit & HTTP integration tests for Library Tags/Ratings/Batch-Watched, Collections rules,
Backup mapping, and Clipper web.py wiring."""

from __future__ import annotations

import http.client
import json
import os
import stat
import sys
import tempfile
import threading
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from server.relay import collections, home, library as library_api, libtags, setup, web
from server.selfhost import backup
from server.tenancy.accounts import Accounts

from test_relay_web import KEY, FakeClient, FakeYouTube


class _FakeLibrary:
    """Minimal library stub exposing local/webdav items for collections & clip export tests."""

    def __init__(self, root: Path, items: list[dict], sources: list[dict]):
        self.index_path = root / "library-index.json"
        self.meta = None
        self._items = {it["id"]: dict(it) for it in items}
        self._sources = [dict(s) for s in sources]
        self.index_path.write_text("{}", encoding="utf-8")

    def item(self, iid: str) -> dict | None:
        found = self._items.get(iid)
        return dict(found) if found is not None else None

    def episodes_of(self, item: dict) -> list[dict]:
        if item.get("kind") != "episode":
            return []
        show = item.get("show") or ""
        return sorted(
            [dict(it) for it in self._items.values() if it.get("kind") == "episode" and it.get("show") == show],
            key=lambda it: (it.get("season") or 0, it.get("episode") or 0, it.get("path") or ""),
        )

    def _load_sources(self) -> list[dict]:
        return [dict(s) for s in self._sources]

    def view(self) -> dict:
        movies = []
        shows = []
        for it in self._items.values():
            entry = {
                "id": it["id"],
                "title": it.get("title") or "",
                "year": it.get("year"),
                "art": "",
                "added": it.get("added") or 1_700_000_000,
                "duration": it.get("duration") or 5400,
                "height": it.get("height") or 1080,
                "playable": True,
                "meta": it.get("meta") or {},
            }
            if it.get("kind") == "episode":
                shows.append({**entry, "episodes": [entry]})
            else:
                movies.append(entry)
        return {"movies": movies, "shows": shows}


class LibTagsStoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.now = 1_700_000_000.0
        self.store = libtags.LibTagsStore(self.root, clock=lambda: self.now)

    def tearDown(self):
        self.tmp.cleanup()

    def test_set_get_remove_and_0600_perms(self):
        self.assertEqual(self.store.mtime_ns(), 0)
        res = self.store.set_item("u1", "  lib_a  ", tags=[" 科幻 ", "经典", "科幻"], rating=5)
        self.assertTrue(res["ok"])
        self.assertEqual(res["key"], "lib_a")
        self.assertEqual(res["tags"], ["科幻", "经典"])
        self.assertEqual(res["rating"], 5)
        self.assertEqual(res["all_tags"], ["科幻", "经典"])
        self.assertEqual(stat.S_IMODE(self.store.path.stat().st_mode), 0o600)
        self.assertGreater(self.store.mtime_ns(), 0)

        # Partial update preserves tags when only rating changes
        res2 = self.store.set_item("u1", "lib_a", rating=4)
        self.assertEqual(res2["tags"], ["科幻", "经典"])
        self.assertEqual(res2["rating"], 4)

        # Reload persistence & user isolation
        reloaded = libtags.LibTagsStore(self.root, clock=lambda: self.now)
        self.assertEqual(reloaded.get_item("u1", "lib_a")["tags"], ["科幻", "经典"])
        self.assertEqual(reloaded.get_item("u1", "lib_a")["rating"], 4)
        self.assertEqual(reloaded.get_item("u2", "lib_a")["tags"], [])
        self.assertEqual(reloaded.get_item("u2", "lib_a")["rating"], 0)

        # Mutating returned copy does not mutate internal state
        umap = reloaded.user_map("u1")
        umap["lib_a"]["tags"].append("mutated")
        self.assertEqual(reloaded.get_item("u1", "lib_a")["tags"], ["科幻", "经典"])

        # Removing both tags and rating deletes the entry
        res3 = reloaded.set_item("u1", "lib_a", tags=[], rating=0)
        self.assertEqual(res3["tags"], [])
        self.assertEqual(res3["rating"], 0)
        self.assertEqual(reloaded.list_all("u1")["items"], {})
        self.assertEqual(reloaded.list_all("u1")["all_tags"], [])

    def test_validation_and_limits(self):
        # Rating validation
        for bad_rating in (-1, 6, True, False, 3.5, "4"):
            with self.assertRaises(ValueError):
                self.store.set_item("u1", "k1", rating=bad_rating)

        # Key validation
        for bad_key in ("", "   ", "a\nb", "x" * 121, 123):
            with self.assertRaises(ValueError):
                self.store.set_item("u1", bad_key, rating=3)

        # Tag validation & max 12 unique tags
        for bad_tags in ("科幻", [""], ["a\tb"], ["长" * 21], [f"t{i}" for i in range(13)]):
            with self.assertRaises(ValueError):
                self.store.set_item("u1", "k1", tags=bad_tags)

        # Exactly 12 unique tags (with duplicates ignored) succeeds
        tags_12 = [f"t{i}" for i in range(12)] + ["t0", "t1"]
        res = self.store.set_item("u1", "k1", tags=tags_12, rating=2)
        self.assertEqual(len(res["tags"]), 12)

        # Max 2000 items per user
        for i in range(libtags.MAX_ITEMS_PER_USER - 1):
            self.store._users["u1"][f"bulk_{i}"] = {
                "tags": ["a"], "rating": 0, "updated_at": self.now,
            }
        with self.assertRaises(ValueError):
            self.store.set_item("u1", "overflow", tags=["a"])

    def test_batch_tag_atomic_and_limits(self):
        self.store.set_item("u1", "k1", tags=["旧", "保留"], rating=0)
        self.store.set_item("u1", "k2", tags=["旧"], rating=3)
        saves = 0
        orig_save = self.store._save_locked

        def count_save():
            nonlocal saves
            saves += 1
            orig_save()

        self.store._save_locked = count_save
        res = self.store.batch_tag("u1", ["k1", "k2", "k3"], add_tags=["新", "保留"], remove_tags=["旧"])
        self.assertEqual(saves, 1)
        self.assertTrue(res["ok"])
        self.assertEqual(res["updated"], 3)
        self.assertEqual(res["all_tags"], ["保留", "新"])
        self.assertEqual(self.store.get_item("u1", "k1")["tags"], ["保留", "新"])
        self.assertEqual(self.store.get_item("u1", "k2")["tags"], ["新", "保留"])
        self.assertEqual(self.store.get_item("u1", "k2")["rating"], 3)
        self.assertEqual(self.store.get_item("u1", "k3")["tags"], ["新", "保留"])

        # Removing last tag when rating == 0 removes entry
        res2 = self.store.batch_tag("u1", ["k1"], remove_tags=["保留", "新"])
        self.assertEqual(res2["updated"], 1)
        self.assertNotIn("k1", self.store.list_all("u1")["items"])

        # >100 keys rejected
        with self.assertRaises(ValueError):
            self.store.batch_tag("u1", [f"k{i}" for i in range(101)], add_tags=["x"])

        # Capping at 12 tags per item in batch_tag
        self.store.set_item("u1", "cap", tags=[f"t{i}" for i in range(11)])
        self.store.batch_tag("u1", ["cap"], add_tags=["a", "b", "c"])
        self.assertEqual(len(self.store.get_item("u1", "cap")["tags"]), 12)


class CollectionsAndBackupTests(unittest.TestCase):
    def test_collections_tag_and_min_user_rating(self):
        name, rule, err = collections._validate_rule_body({
            "name": "必看科幻",
            "tag": " 科幻 ",
            "min_user_rating": 4,
        })
        self.assertEqual(err, "")
        self.assertEqual(name, "必看科幻")
        self.assertEqual(rule, {"tag": "科幻", "min_user_rating": 4})
        self.assertIn("标签「科幻」", collections.describe_rule(rule))
        self.assertIn("个人评分 ≥ 4 星", collections.describe_rule(rule))

        for bad_body in (
            {"name": "x", "tag": "字" * 21},
            {"name": "x", "tag": "a\nb"},
            {"name": "x", "min_user_rating": 0},
            {"name": "x", "min_user_rating": 6},
            {"name": "x", "min_user_rating": True},
            {"name": "x", "min_user_rating": 4.5},
        ):
            n, r, e = collections._validate_rule_body(bad_body)
            self.assertIsNone(n)
            self.assertIsNone(r)
            self.assertTrue(e)

        entry = {"id": "aaaabbbbccccdddd", "kind": "movie", "title": "三体", "added": 1000}
        # Without user_tags: does not match
        self.assertFalse(collections.match_smart_rule(entry, rule, set(), 2000))
        # Plain id key matches
        utags = {"aaaabbbbccccdddd": {"tags": ["科幻", "收藏"], "rating": 5}}
        self.assertTrue(collections.match_smart_rule(entry, rule, set(), 2000, user_tags=utags))
        # lib:<id> key matches
        utags_prefixed = {"lib:aaaabbbbccccdddd": {"tags": ["科幻"], "rating": 4}}
        self.assertTrue(collections.match_smart_rule(entry, rule, set(), 2000, user_tags=utags_prefixed))
        # Low user rating does not match
        utags_low = {"aaaabbbbccccdddd": {"tags": ["科幻"], "rating": 3}}
        self.assertFalse(collections.match_smart_rule(entry, rule, set(), 2000, user_tags=utags_low))

    def test_backup_category_libtags(self):
        self.assertIn("lib-tags.json", backup.BASE_FILES)
        self.assertIn(("libtags", "片库自定义标签与个人评分"), backup.GROUPS)
        self.assertEqual(backup.category("lib-tags.json"), ("libtags", False))


class HttpIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.media_dir = self.root / "media"
        self.media_dir.mkdir()
        self.video_file = self.media_dir / "movie.mp4"
        self.video_file.write_bytes(b"fake-mp4-data" * 100)
        self.ep1_file = self.media_dir / "ep1.mp4"
        self.ep1_file.write_bytes(b"fake-ep1-data" * 100)
        self.ep2_file = self.media_dir / "ep2.mp4"
        self.ep2_file.write_bytes(b"fake-ep2-data" * 100)

        self.accounts = Accounts(self.root / "tv.db")
        self.addCleanup(self.accounts.close)
        self.u1 = self.accounts.create_user("Alice", "admin")
        self.u2 = self.accounts.create_user("Bob", "user")
        self.dev = self.accounts.register_device("001122334455", "esp32", "dev-secret")
        self.accounts.bind(self.dev["claim_code"], self.u1)
        self.s1 = self.accounts.new_session(self.u1, "pc")
        self.s2 = self.accounts.new_session(self.u2, "pc")
        self.guest = self.accounts.new_session(None, kind="guest", device_id="001122334455")

        self.relay = web.Relay(
            None,
            FakeClient(),
            None,
            "ffmpeg",
            KEY,
            youtube=FakeYouTube(),
            accounts=self.accounts,
            devices_dir=self.root / "devices",
            selfhost=setup.SelfHost(),
            log=lambda _m: None,
        )
        # Replace clipper runner with deterministic fake that writes output bytes
        self.clip_calls = []

        def fake_runner(cmd, out_path):
            self.clip_calls.append(cmd)
            Path(out_path).write_bytes(b"clipped-bytes-ok")
            return 0

        self.relay.clipper.runner = fake_runner
        self.relay.library = _FakeLibrary(
            self.root,
            items=[
                {
                    "id": "1111222233334444",
                    "source": "aaaa1111",
                    "kind": "movie",
                    "title": "星际穿越",
                    "year": 2014,
                    "path": "movie.mp4",
                    "added": 1_700_000_000,
                },
                {
                    "id": "5555666677778888",
                    "source": "bbbb2222",
                    "kind": "movie",
                    "title": "云盘电影",
                    "year": 2020,
                    "path": "cloud.mp4",
                    "added": 1_700_000_000,
                },
                {
                    "id": "aaaabbbb00000001",
                    "source": "aaaa1111",
                    "kind": "episode",
                    "show": "测试剧",
                    "season": 1,
                    "episode": 1,
                    "title": "第 1 集",
                    "path": "ep1.mp4",
                    "added": 1_700_000_000,
                },
                {
                    "id": "aaaabbbb00000002",
                    "source": "aaaa1111",
                    "kind": "episode",
                    "show": "测试剧",
                    "season": 1,
                    "episode": 2,
                    "title": "第 2 集",
                    "path": "ep2.mp4",
                    "added": 1_700_000_000,
                },
            ],
            sources=[
                {"id": "aaaa1111", "kind": "local", "name": "本机", "path": str(self.media_dir)},
                {"id": "bbbb2222", "kind": "webdav", "name": "网盘", "url": "http://127.0.0.1:5005/dav"},
            ],
        )

        self.streams, self.server = web.make_servers(self.relay, 0, 0)
        self.streams.server_close()
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)

    def _req(self, method: str, path: str, body: dict | None = None, cookie: str | None = None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        headers = {}
        payload = None
        if body is not None:
            payload = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
            headers["Content-Length"] = str(len(payload))
        if cookie:
            headers["Cookie"] = f"tvs={cookie}"
        conn.request(method, path, body=payload, headers=headers)
        resp = conn.getresponse()
        raw = resp.read()
        ctype = resp.getheader("Content-Type") or ""
        conn.close()
        data = json.loads(raw.decode("utf-8")) if "application/json" in ctype else raw
        return resp.status, data

    def test_auth_and_guest_rejected_with_404(self):
        checks = [
            ("GET", "/api/library/tags", None),
            ("POST", "/api/library/tags/set", {"key": "1111222233334444", "tags": ["a"]}),
            ("POST", "/api/library/tags/batch", {"keys": ["1111222233334444"], "add_tags": ["a"]}),
            ("POST", "/api/library/batch-watched", {"keys": ["1111222233334444"], "watched": True}),
            ("POST", "/api/clip/export", {"lib_id": "1111222233334444", "start_sec": 0, "end_sec": 5}),
            ("GET", "/api/clip/download/nonexistenttoken1234", None),
        ]
        for method, path, body in checks:
            st_unauth, _ = self._req(method, path, body, cookie=None)
            self.assertEqual(st_unauth, 404, f"unauth {method} {path}")
            st_guest, _ = self._req(method, path, body, cookie=self.guest)
            self.assertEqual(st_guest, 404, f"guest {method} {path}")

    def test_tags_collections_cache_invalidation_and_batch_watched(self):
        # Create a smart collection matching tag="科幻" and min_user_rating=4
        st, created = self._req(
            "POST",
            "/api/collections/create",
            {"name": "私人严选", "tag": "科幻", "min_user_rating": 4},
            cookie=self.s1,
        )
        self.assertEqual(st, 200)
        sc_id = created["rule"]["id"]

        # Initially empty
        st, col1 = self._req("GET", "/api/collections", cookie=self.s1)
        self.assertEqual(st, 200)
        sc1 = next(r for r in col1["smart"] if r["id"] == sc_id)
        self.assertEqual(sc1["count"], 0)

        # Tag & rate the movie via HTTP
        st, set_res = self._req(
            "POST",
            "/api/library/tags/set",
            {"key": "1111222233334444", "tags": ["科幻", "最爱"], "rating": 5},
            cookie=self.s1,
        )
        self.assertEqual(st, 200)
        self.assertEqual(set_res["rating"], 5)

        st, all_tags = self._req("GET", "/api/library/tags", cookie=self.s1)
        self.assertEqual(st, 200)
        self.assertEqual(all_tags["all_tags"], ["最爱", "科幻"])

        # Collections cache must invalidate and now match the movie!
        st, col2 = self._req("GET", "/api/collections", cookie=self.s1)
        self.assertEqual(st, 200)
        sc2 = next(r for r in col2["smart"] if r["id"] == sc_id)
        self.assertEqual(sc2["count"], 1)
        self.assertEqual(sc2["items"][0]["id"], "1111222233334444")

        # User 2 does not see user 1's tags
        st, col_u2 = self._req("GET", "/api/collections", cookie=self.s2)
        sc_u2 = next(r for r in col_u2["smart"] if r["id"] == sc_id)
        self.assertEqual(sc_u2["count"], 0)

        # Batch tag
        st, batch_res = self._req(
            "POST",
            "/api/library/tags/batch",
            {"keys": ["1111222233334444", "5555666677778888"], "add_tags": ["二刷"], "remove_tags": ["最爱"]},
            cookie=self.s1,
        )
        self.assertEqual(st, 200)
        self.assertEqual(batch_res["updated"], 2)

        # Seed a partially watched record so batch-watched also advances position to duration
        self.relay.pc_progress.put(self.u1, "lib:1111222233334444", {
            "bvid": "1111222233334444", "position": 120.0, "duration": 600.0,
        })
        st, bw1 = self._req(
            "POST",
            "/api/library/batch-watched",
            {"keys": ["1111222233334444", "lib:5555666677778888"], "watched": True},
            cookie=self.s1,
        )
        self.assertEqual(st, 200)
        self.assertEqual(bw1, {"ok": True, "updated": 2, "watched": True})
        rec = self.relay.pc_progress.get(self.u1, "lib:1111222233334444")
        self.assertTrue(home.finished(rec["position"], rec["duration"], True))

        # Built-in unwatched movies collection excludes both marked movies
        st, col3 = self._req("GET", "/api/collections", cookie=self.s1)
        unwatched = next(r for r in col3["smart"] if r["id"] == "bi_unwatched_movies")
        self.assertEqual(unwatched["count"], 0)

        # Unmark watched
        st, bw2 = self._req(
            "POST",
            "/api/library/batch-watched",
            {"keys": ["1111222233334444", "lib:5555666677778888"], "watched": False},
            cookie=self.s1,
        )
        self.assertEqual(st, 200)
        self.assertEqual(bw2, {"ok": True, "updated": 2, "watched": False})
        self.assertIsNone(self.relay.pc_progress.get(self.u1, "lib:1111222233334444"))

        st, col4 = self._req("GET", "/api/collections", cookie=self.s1)
        unwatched4 = next(r for r in col4["smart"] if r["id"] == "bi_unwatched_movies")
        self.assertEqual(unwatched4["count"], 2)

    def test_clip_export_security_localdrop_libid_and_owner_isolation(self):
        # Reject raw filesystem paths and remote URLs
        for bad_body in (
            {"path": str(self.video_file), "start_sec": 0, "end_sec": 5},
            {"source_path": str(self.video_file), "start_sec": 0, "end_sec": 5},
            {"url": "https://example.com/v.mp4", "start_sec": 0, "end_sec": 5},
            {"lib_id": "1111222233334444", "path": str(self.video_file), "start_sec": 0, "end_sec": 5},
            # Non-local WebDAV library item rejected
            {"lib_id": "5555666677778888", "start_sec": 0, "end_sec": 5},
            # Missing source
            {"start_sec": 0, "end_sec": 5},
        ):
            st, data = self._req("POST", "/api/clip/export", bad_body, cookie=self.s1)
            self.assertEqual(st, 400, f"expected 400 for {bad_body}, got {st}: {data}")

        # Export from localdrop token
        reg = self.relay.localdrop_store.register(str(self.video_file))
        st, clip = self._req(
            "POST",
            "/api/clip/export",
            {"local_token": reg["token"], "start_sec": 1, "end_sec": 6, "fmt": "mp4", "title": "demo"},
            cookie=self.s1,
        )
        self.assertEqual(st, 200)
        self.assertTrue(clip["ok"])
        clip_id = clip["id"]

        # Owner can download
        st_dl, dl_bytes = self._req("GET", f"/api/clip/download/{clip_id}", cookie=self.s1)
        self.assertEqual(st_dl, 200)
        self.assertEqual(dl_bytes, b"clipped-bytes-ok")

        # Other user gets 404 (owner isolation)
        st_other, _ = self._req("GET", f"/api/clip/download/{clip_id}", cookie=self.s2)
        self.assertEqual(st_other, 404)

        # Export from local library episode with ep=2 selects ep2.mp4
        st_ep, clip_ep = self._req(
            "POST",
            "/api/clip/export",
            {"lib_id": "aaaabbbb00000001", "ep": 2, "start_sec": 0, "end_sec": 5, "fmt": "gif"},
            cookie=self.s1,
        )
        self.assertEqual(st_ep, 200)
        self.assertIn(str(self.ep2_file.resolve()), self.clip_calls[-1])


if __name__ == "__main__":
    unittest.main()
