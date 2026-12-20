"""Selective folder sync in the library (server/relay/library.py & admin.py).

Checks:
- Library._normalize_paths normalizes clean relative folder names, deduplicates nested
  child folders when a parent is selected, and refuses path traversal / backslashes.
- Library.walk(..., roots=...) and scan_now() only index selected folders when `paths`
  is set on a source, while an empty `paths` keeps scanning the whole root.
- Library.list_source_dirs and Library.set_source_paths + /api/admin/library/dirs and
  /api/admin/library/paths (admin only; non-admin gets 404).
"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from server.relay import library

import test_relay_library as tlib
import test_relay_watch as tw


class PathNormalizationTests(unittest.TestCase):
    def test_normalize_paths_rules(self):
        self.assertEqual(library.Library._normalize_paths(None), [])
        self.assertEqual(library.Library._normalize_paths([]), [])
        self.assertEqual(library.Library._normalize_paths(["/电影/", " 剧集/美剧/ "]), ["电影", "剧集/美剧"])
        # Nested child is pruned when parent is also selected.
        self.assertEqual(library.Library._normalize_paths(["电影/科幻", "电影", "动画"]), ["动画", "电影"])
        for bad in ("not-a-list", ["../secret"], ["电影\\科幻"], ["a\x00b"], [".git"]):
            self.assertIsNone(library.Library._normalize_paths(bad), bad)


class SelectiveScanTests(unittest.TestCase):
    def setUp(self):
        self.media_dir = tempfile.TemporaryDirectory()
        self.data_dir = tempfile.TemporaryDirectory()
        root = Path(self.media_dir.name)
        (root / "Movies").mkdir()
        (root / "Movies" / "Inception (2010).mp4").write_bytes(tlib.MP4)
        (root / "Shows" / "Signal").mkdir(parents=True)
        (root / "Shows" / "Signal" / "S01E01.mp4").write_bytes(tlib.MP4)
        (root / "Work" / "Raw").mkdir(parents=True)
        (root / "Work" / "Raw" / "clip (2020).mp4").write_bytes(tlib.MP4)
        self.lib = library.Library(Path(self.data_dir.name), background=False)
        self.lib.pace = False
        self.lib._meta_can = lambda: False

    def tearDown(self):
        self.lib.close()
        self.media_dir.cleanup()
        self.data_dir.cleanup()

    def test_walk_and_set_source_paths(self):
        res = self.lib.add({"kind": "local", "path": self.media_dir.name, "name": "Nas"})
        self.assertTrue(res["ok"], res)
        sid = res["source"]["id"]
        # Initially scans everything (Movies + Shows + Work).
        titles = {i["title"] for i in self.lib.items()}
        self.assertEqual(len(titles), 3, titles)

        # List root dirs: should show Movies, Shows, Work sorted.
        dirs = self.lib.list_source_dirs(sid, "")
        self.assertTrue(dirs["ok"], dirs)
        self.assertEqual([d["name"] for d in dirs["dirs"]], ["Movies", "Shows", "Work"])

        # Traversal rejected.
        bad = self.lib.list_source_dirs(sid, "../etc")
        self.assertFalse(bad["ok"])

        # Restrict to Movies and Shows only -> Work is dropped!
        upd = self.lib.set_source_paths(sid, ["Movies", "Shows"])
        self.assertTrue(upd["ok"], upd)
        self.assertEqual(upd["paths"], ["Movies", "Shows"])
        kept_paths = sorted(i["path"] for i in self.lib.items())
        self.assertEqual(kept_paths, ["Movies/Inception (2010).mp4", "Shows/Signal/S01E01.mp4"])

        # Source public metadata exposes selected paths.
        src = next(s for s in self.lib.sources() if s["id"] == sid)
        self.assertEqual(src["paths"], ["Movies", "Shows"])

        # Clear paths -> scans all 3 again.
        clr = self.lib.set_source_paths(sid, [])
        self.assertTrue(clr["ok"])
        self.assertEqual(len(self.lib.items()), 3)


class AdminDirEndpointsTests(unittest.TestCase):
    selfhost = True
    setUp_relay = tw.RelayWatchTests.setUp
    tearDown_relay = tw.RelayWatchTests.tearDown
    online = tw.RelayWatchTests.online
    request = tw.RelayWatchTests.request

    def setUp(self):
        self.setUp_relay()
        self.media_dir = tempfile.TemporaryDirectory()
        self.data_dir = tempfile.TemporaryDirectory()
        root = Path(self.media_dir.name)
        (root / "Cinema").mkdir()
        (root / "Cinema" / "Dune (2021).mp4").write_bytes(tlib.MP4)
        (root / "Backup").mkdir()
        (root / "Backup" / "Old (2001).mp4").write_bytes(tlib.MP4)
        self.relay.library = library.Library(Path(self.data_dir.name), background=False)
        self.relay.library.pace = False
        self.relay.library._meta_can = lambda: False
        self.cookies["admin"] = "tvs=" + self.accounts.new_session(self.admin, "pc")
        self.cookies["alice"] = "tvs=" + self.accounts.new_session(self.alice, "pc")

    def tearDown(self):
        self.relay.library.close()
        self.tearDown_relay()
        self.media_dir.cleanup()
        self.data_dir.cleanup()

    def test_admin_dirs_and_paths_http(self):
        added = self.relay.library.add({"kind": "local", "path": self.media_dir.name, "name": "Disk"})
        sid = added["source"]["id"]

        # Non-admin gets 404.
        st, _, _ = self.request("GET", f"/tv/api/admin/library/dirs?id={sid}", "alice")
        self.assertEqual(st, 404)
        st, _, _ = self.request("POST", "/tv/api/admin/library/paths", "alice", {"id": sid, "paths": ["Cinema"]})
        self.assertEqual(st, 404)

        # Admin lists dirs and sets paths.
        st, _, raw = self.request("GET", f"/tv/api/admin/library/dirs?id={sid}", "admin")
        self.assertEqual(st, 200)
        body = json.loads(raw)
        self.assertTrue(body["ok"])
        self.assertEqual([d["name"] for d in body["dirs"]], ["Backup", "Cinema"])

        st, _, raw = self.request("POST", "/tv/api/admin/library/paths", "admin", {"id": sid, "paths": ["Cinema"]})
        self.assertEqual(st, 200)
        ans = json.loads(raw)
        self.assertTrue(ans["ok"])
        self.assertEqual(ans["paths"], ["Cinema"])
        self.assertEqual([i["path"] for i in self.relay.library.items()], ["Cinema/Dune (2021).mp4"])


if __name__ == "__main__":
    unittest.main()
