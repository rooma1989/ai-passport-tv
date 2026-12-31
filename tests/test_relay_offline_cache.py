"""Offline cache center backend tests (server/relay/libraryfull.py, server/relay/library.py)."""

from __future__ import annotations

import json
import random
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from server.relay import library, libraryfull

GB = libraryfull.GB


class _Upstream:
    def __init__(self, data: bytes, at: int = 0, hook=None):
        self.data, self.at, self.pos, self.hook, self.closed = data, at, 0, hook, False

    def read(self, n: int) -> bytes:
        if self.hook is not None:
            self.hook(self.at + self.pos)
        chunk = self.data[self.pos:self.pos + n]
        self.pos += len(chunk)
        return chunk

    def close(self):
        self.closed = True


class _Drive:
    def __init__(self, files: dict[str, bytes]):
        self.files, self.asked, self.hook = files, [], None

    def __call__(self, item, start, last):
        self.asked.append((item["id"], start, last))
        return _Upstream(self.files[item["id"]][start:last + 1], start, self.hook)


class _FakeHandler:
    def __init__(self, body=None, query=None):
        self._raw_body = body
        self._raw_query = query or {}
        self.status = None
        self.payload = None
        self.not_found = False

    def _query(self):
        return self._raw_query

    def _body(self):
        return self._raw_body

    def _json(self, payload, status=200):
        self.status = status
        self.payload = payload

    def _not_found(self):
        self.not_found = True
        self.status = 404


def _item(iid: str, size: int, mtime: int = 7, source: str = "dav00001", **extra) -> dict:
    row = {
        "id": iid,
        "source": source,
        "path": f"Shows/{iid}.mkv",
        "kind": "movie",
        "title": f"Film {iid[:4]}",
        "show": "",
        "ext": ".mkv",
        "size": size,
        "mtime": mtime,
    }
    row.update(extra)
    return row


class FullCacheOfflineTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "library-full"
        self.logs: list[str] = []
        self.now = [1000.0]
        self.free = [100 * GB]
        rng = random.Random(42)
        self.data1 = rng.randbytes(3000)
        self.data2 = rng.randbytes(2400)
        self.data3 = rng.randbytes(1500)
        self.item1 = _item("1111111111111111", len(self.data1))
        self.item2 = _item("2222222222222222", len(self.data2))
        self.item3 = _item("3333333333333333", len(self.data3))
        self.drive = _Drive({
            self.item1["id"]: self.data1,
            self.item2["id"]: self.data2,
            self.item3["id"]: self.data3,
        })

    def tearDown(self):
        self.tmp.cleanup()

    def make_cache(self, limit=30 * GB, slice_size=1000, ahead=500, behind=200):
        cache = libraryfull.FullCache(
            self.root,
            opener=self.drive,
            log=self.logs.append,
            clock=lambda: self.now[0],
            limit=limit,
            disk_free=lambda: self.free[0],
            background=False,
            slice=slice_size,
            ahead=ahead,
            behind=behind,
        )
        cache.chunk = 800
        cache.piece = 250
        return cache

    def test_choices_include_60_gb(self):
        self.assertEqual(libraryfull.CHOICES, (0, 5, 10, 30, 60))

    def test_prefetch_whole_downloads_full_file_beyond_ahead_window(self):
        cache = self.make_cache(ahead=500)
        self.assertEqual(cache.prefetch(self.item1, "One"), "started")
        while cache.step():
            pass
        key = cache.key_of_item(self.item1)
        with cache._lock:
            f = cache._files[key]
            self.assertTrue(f.done())
            self.assertEqual(f.have(), len(self.data1))
        self.assertEqual(cache.prefetch(self.item1, "One"), "done")

    def test_prefetch_upgrades_streaming_job_and_fills_from_zero(self):
        cache = self.make_cache(ahead=500)
        cache.touch(self.item1, 1500, "One")
        # Streaming job only downloads [1500, 2000)
        while cache.step():
            pass
        key = cache.key_of_item(self.item1)
        with cache._lock:
            self.assertEqual(cache._files[key].runs, [[1500, 2000]])
            self.assertFalse(cache._job.whole)
        # Upgrade to whole download
        self.assertEqual(cache.prefetch(self.item1, "One"), "started")
        while cache.step():
            pass
        with cache._lock:
            self.assertTrue(cache._files[key].done())

    def test_prefetch_queue_advances_across_multiple_files(self):
        cache = self.make_cache()
        self.assertEqual(cache.prefetch(self.item1, "One"), "started")
        self.assertEqual(cache.prefetch(self.item2, "Two"), "queued")
        # Dedup
        self.assertEqual(cache.prefetch(self.item2, "Two"), "queued")
        self.assertEqual(len(cache._queue), 1)
        # Check entries() while item1 is active (not yet written) and item2 is queued
        rows = cache.entries()
        self.assertEqual([r["id"] for r in rows], [self.item1["id"], self.item2["id"]])
        self.assertTrue(rows[0]["active"] and rows[0]["whole"] and not rows[0]["queued"])
        self.assertTrue(rows[1]["queued"] and rows[1]["whole"] and not rows[1]["active"])
        self.assertEqual(rows[0]["pct"], 0.0)
        self.assertEqual(rows[1]["pct"], 0.0)
        # Drain queue completely
        while cache.step():
            pass
        for item in (self.item1, self.item2):
            with cache._lock:
                self.assertTrue(cache._files[cache.key_of_item(item)].done())
        self.assertEqual(cache._queue, [])

    def test_prefetch_disabled_and_invalid_and_queue_max(self):
        off = self.make_cache(limit=0)
        self.assertEqual(off.prefetch(self.item1, "One"), "disabled")
        cache = self.make_cache()
        self.assertEqual(cache.prefetch({"id": "x", "size": 0, "mtime": 1}), "invalid")
        self.assertEqual(cache.prefetch({"id": "x", "size": 100}), "invalid")
        self.assertEqual(cache.prefetch(self.item1, "One"), "started")
        for n in range(libraryfull.QUEUE_MAX):
            it = _item(f"{n + 100:016x}", 100)
            self.assertEqual(cache.prefetch(it, f"Q{n}"), "queued")
        overflow = _item("ffffffffffffffff", 100)
        self.assertEqual(cache.prefetch(overflow, "Overflow"), "full")

    def test_whole_job_respects_on_drive_yield(self):
        cache = self.make_cache()
        cache.prefetch(self.item1, "One")
        with cache.on_drive():
            self.assertFalse(cache.step())
        self.assertTrue(cache.step())

    def test_whole_job_does_not_evict_its_own_slices_past_ahead(self):
        # limit=3500 fits item1 (3000) completely even though ahead=500
        cache = self.make_cache(limit=3500, ahead=500)
        cache.prefetch(self.item1, "One")
        while cache.step():
            pass
        with cache._lock:
            self.assertTrue(cache._files[cache.key_of_item(self.item1)].done())

    def test_entries_progress_and_sort_order(self):
        cache = self.make_cache()
        # Write part of item1, finish item2 (older), then queue item3
        self.now[0] = 100.0
        cache.prefetch(self.item2, "OldDone")
        while cache.step():
            pass
        self.now[0] = 200.0
        cache.prefetch(self.item1, "Active")
        self.assertTrue(cache.step())  # 800 / 3000 bytes
        cache.prefetch(self.item3, "Queued")
        rows = cache.entries()
        self.assertEqual([r["id"] for r in rows], [self.item1["id"], self.item3["id"], self.item2["id"]])
        self.assertEqual(rows[0]["have"], 800)
        self.assertEqual(rows[0]["pct"], round(800 * 100.0 / 3000, 1))
        self.assertFalse(rows[0]["done"])
        self.assertTrue(rows[0]["active"] and rows[0]["whole"])
        self.assertTrue(rows[1]["queued"] and rows[1]["whole"])
        self.assertTrue(rows[2]["done"] and not rows[2]["active"] and not rows[2]["queued"])
        self.assertEqual(rows[2]["pct"], 100.0)

    def test_clear_all_respects_active_readers_and_clears_queue(self):
        cache = self.make_cache()
        cache.prefetch(self.item1, "Reading")
        cache.prefetch(self.item2, "Idle")
        while cache.step():
            pass
        cache.prefetch(self.item3, "Queued")
        with cache.reading(self.item1):
            freed = cache.clear_all()
        self.assertEqual(freed, len(self.data2))
        self.assertEqual(cache._queue, [])
        with cache._lock:
            self.assertIn(cache.key_of_item(self.item1), cache._files)
            self.assertNotIn(cache.key_of_item(self.item2), cache._files)
        # Now release reader and clear again
        freed2 = cache.clear_all()
        self.assertEqual(freed2, len(self.data1))
        self.assertEqual(cache.total(), 0)
        self.assertEqual(cache.entries(), [])


class LibraryCacheApiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.data_dir = self.root / "data"
        self.data_dir.mkdir()
        self.dav_src = {"id": "aabb0001", "kind": "webdav", "name": "夸克网盘", "url": "http://127.0.0.1:9/dav"}
        self.loc_src = {"id": "ccdd0001", "kind": "local", "name": "本机视频", "path": str(self.root)}
        self.dav_item1 = _item("aaaaaaaaaaaaaaaa", 2000, source="aabb0001", title="电影A", kind="movie")
        self.dav_item2 = _item("bbbbbbbbbbbbbbbb", 1500, source="aabb0001", title="第 1 集", show="剧B", kind="episode", season=1, episode=1)
        self.loc_item = _item("cccccccccccccccc", 1000, source="ccdd0001", title="本地片", kind="movie")
        (self.data_dir / "library.json").write_text(json.dumps({
            "sources": [self.dav_src, self.loc_src],
            "full_gb": 10,
        }), encoding="utf-8")
        (self.data_dir / "library-index.json").write_text(json.dumps({
            "items": [self.dav_item1, self.dav_item2, self.loc_item],
        }), encoding="utf-8")
        self.drive = _Drive({
            self.dav_item1["id"]: b"a" * 2000,
            self.dav_item2["id"]: b"b" * 1500,
        })
        self.lib = library.Library(self.data_dir, log=lambda _m: None, background=False)
        self.lib.full.opener = self.drive
        self.lib.full.disk_free = lambda: 100 * GB
        self.lib.full.chunk = 1000
        self.lib.full.piece = 250
        self.relay = SimpleNamespace(library=self.lib)
        self.member = SimpleNamespace(user="alice", role="member", guest=False)
        self.guest = SimpleNamespace(user="bob", role="guest", guest=True)

    def tearDown(self):
        self.tmp.cleanup()

    def test_cache_view_enriches_entries(self):
        self.lib.full.prefetch(self.dav_item1, "电影A")
        self.lib.full.prefetch(self.dav_item2, "剧B")
        self.assertTrue(self.lib.full.step())
        view = self.lib.cache_view()
        self.assertTrue(view["ok"])
        self.assertTrue(view["enabled"])
        self.assertEqual(view["full_gb"], 10)
        self.assertEqual(view["choices"], [0, 5, 10, 30, 60])
        self.assertEqual(view["limit_bytes"], 10 * GB)
        self.assertEqual(view["used_bytes"], 1000)
        self.assertGreater(view["disk_free"], 0)
        by_id = {row["id"]: row for row in view["items"]}
        a = by_id[self.dav_item1["id"]]
        self.assertEqual((a["title"], a["show"], a["kind"], a["source"], a["playable"]),
                         ("电影A", "", "movie", "夸克网盘", True))
        b = by_id[self.dav_item2["id"]]
        self.assertEqual((b["title"], b["show"], b["kind"], b["source"], b["queued"]),
                         ("第 1 集", "剧B", "episode", "夸克网盘", True))

    def test_cache_prefetch_disabled_and_local_and_multi(self):
        self.lib.set_full_gb(0)
        code, payload = self.lib.cache_prefetch({"id": self.dav_item1["id"]})
        self.assertEqual(code, 400)
        self.assertFalse(payload["ok"])
        self.assertIn("开启缓存容量上限", payload["error"])

        self.lib.set_full_gb(10)
        # Single local file rejected with 400
        code, payload = self.lib.cache_prefetch({"id": self.loc_item["id"]})
        self.assertEqual(code, 400)
        self.assertEqual(payload["error"], "本机文件无需离线缓存")

        # Multi-ID: started + queued + skipped(local)
        code, payload = self.lib.cache_prefetch({"ids": [
            self.dav_item1["id"], self.dav_item2["id"], self.loc_item["id"],
        ]})
        self.assertEqual(code, 200)
        self.assertTrue(payload["ok"])
        self.assertEqual((payload["started"], payload["queued"], payload["done"], payload["skipped"]),
                         (1, 1, 0, 1))
        # Drain and verify done count
        while self.lib.full.step():
            pass
        code, payload = self.lib.cache_prefetch({"ids": [self.dav_item1["id"], self.dav_item2["id"]]})
        self.assertEqual((code, payload["done"]), (200, 2))

        # > 20 IDs rejected
        too_many = [f"{i:016x}" for i in range(21)]
        code, payload = self.lib.cache_prefetch({"ids": too_many})
        self.assertEqual(code, 400)
        self.assertFalse(payload["ok"])

    def test_cache_drop_single_and_all(self):
        self.lib.cache_prefetch({"ids": [self.dav_item1["id"], self.dav_item2["id"]]})
        while self.lib.full.step():
            pass
        code, payload = self.lib.cache_drop({"id": self.dav_item1["id"]})
        self.assertEqual(code, 200)
        self.assertEqual(payload, {"ok": True, "id": self.dav_item1["id"], "freed_bytes": 2000})
        self.assertEqual(self.lib.full.total(), 1500)

        code, payload = self.lib.cache_drop({"all": True})
        self.assertEqual(code, 200)
        self.assertEqual(payload, {"ok": True, "freed_bytes": 1500, "all": True})
        self.assertEqual(self.lib.full.total(), 0)

    def test_http_routes_auth_and_cloud(self):
        cloud_relay = SimpleNamespace(library=None)
        for relay, caller in (
            (cloud_relay, self.member),
            (self.relay, self.guest),
            (self.relay, None),
        ):
            h_get = _FakeHandler()
            self.assertTrue(library.get(h_get, relay, caller, "/api/library/cache"))
            self.assertTrue(h_get.not_found)
            for path in ("/api/library/cache/prefetch", "/api/library/cache/drop"):
                h_post = _FakeHandler(body={"id": self.dav_item1["id"]})
                self.assertTrue(library.cache_post(h_post, relay, caller, path))
                self.assertTrue(h_post.not_found)

        # Unrelated path returns False
        self.assertFalse(library.cache_post(_FakeHandler(), self.relay, self.member, "/api/library/other"))

        # Household member succeeds
        h_pref = _FakeHandler(body={"id": self.dav_item1["id"]})
        self.assertTrue(library.cache_post(h_pref, self.relay, self.member, "/api/library/cache/prefetch"))
        self.assertEqual(h_pref.status, 200)
        self.assertEqual(h_pref.payload["started"], 1)

        h_get = _FakeHandler()
        self.assertTrue(library.get(h_get, self.relay, self.member, "/api/library/cache"))
        self.assertEqual(h_get.status, 200)
        self.assertEqual(len(h_get.payload["items"]), 1)

        h_drop = _FakeHandler(body={"all": True})
        self.assertTrue(library.cache_post(h_drop, self.relay, self.member, "/api/library/cache/drop"))
        self.assertEqual(h_drop.status, 200)
        self.assertTrue(h_drop.payload["all"])


if __name__ == "__main__":
    unittest.main()
