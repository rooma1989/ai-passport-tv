"""Cross-platform custom playlists (server/relay/playlists.py): CRUD, dedupe, reorder, sanitization, caps, perms."""

from __future__ import annotations

import json
import os
import stat
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from server.relay import playlists

from test_relay_bililogin import RelayHarness


class FakeClock:
    def __init__(self, start=1760000000.0):
        self.t = start

    def __call__(self):
        return self.t


class PlaylistsTests(RelayHarness):
    selfhost = True

    def setUp(self):
        super().setUp()
        self.clock = FakeClock(1760000000.0)
        self.relay.playlists.clock = self.clock

    def _create(self, name="我的片单", desc="", user=None):
        status, res = self.request(
            "POST",
            "/tv/api/playlists/create",
            {"name": name, "desc": desc},
            user=self.admin if user is None else user,
        )
        self.assertEqual(status, 200)
        self.assertTrue(res["ok"], res)
        return res["playlist"]

    def test_crud_ordering_covers_and_permissions(self):
        # Create two playlists with advancing clock so ordering is deterministic
        p1 = self._create("  晚间\n片单  ", "  适合放松看  ")
        self.assertRegex(p1["id"], r"^pl_[0-9a-f]{8}$")
        self.assertEqual(p1["name"], "晚间 片单")
        self.assertEqual(p1["desc"], "适合放松看")
        self.assertEqual(p1["count"], 0)
        self.assertEqual(p1["covers"], [])
        self.assertEqual(p1["items"], [])

        self.clock.t += 10
        p2 = self._create("第二份", "desc")

        status, lst = self.request("GET", "/tv/api/playlists", user=self.admin)
        self.assertEqual(status, 200)
        self.assertTrue(lst["ok"])
        self.assertEqual([p["id"] for p in lst["playlists"]], [p2["id"], p1["id"]])

        # Directory is 0o700 and file is 0o600
        dpath = self.relay.playlists.store.root
        fpath = self.relay.playlists.store.path(self.admin)
        self.assertEqual(stat.S_IMODE(os.stat(dpath).st_mode), 0o700)
        self.assertEqual(stat.S_IMODE(os.stat(fpath).st_mode), 0o600)

        # Even if dir mode is loosened externally, next save restores 0o700
        os.chmod(dpath, 0o755)

        # Update p1 so it moves ahead of p2
        self.clock.t += 20
        status, upd = self.request("POST", "/tv/api/playlists/update", {
            "id": p1["id"], "name": "更新后片单", "desc": "新简介",
        }, user=self.admin)
        self.assertEqual(status, 200)
        self.assertTrue(upd["ok"])
        self.assertEqual(upd["playlist"]["name"], "更新后片单")
        self.assertEqual(upd["playlist"]["desc"], "新简介")
        self.assertEqual(stat.S_IMODE(os.stat(dpath).st_mode), 0o700)

        _, lst2 = self.request("GET", "/tv/api/playlists", user=self.admin)
        self.assertEqual([p["id"] for p in lst2["playlists"]], [p1["id"], p2["id"]])

        # Add 5 items with art (one duplicate art) -> covers capped at 4 distinct non-empty URLs
        arts = [
            "https://example.com/1.jpg",
            "https://example.com/1.jpg",
            "http://example.com/2.jpg",
            "api/bili/thumb?u=3",
            "https://example.com/4.jpg",
            "https://example.com/5.jpg",
        ]
        for idx, art in enumerate(arts):
            self.clock.t += 1
            _, added = self.request("POST", "/tv/api/playlists/add", {
                "id": p1["id"],
                "item": {
                    "key": f"bilibili:BV1test00000{idx}",
                    "site": "bilibili",
                    "title": f"视频 {idx}",
                    "subtitle": f"UP{idx}",
                    "art": art,
                    "ratio": "wide" if idx % 2 == 0 else "poster",
                    "duration": 120 + idx,
                    "play": {"kind": "feed", "site": "bilibili", "id": f"BV1test00000{idx}"},
                    "open": {"route": "watch"},
                    "url": f"https://www.bilibili.com/video/BV1test00000{idx}",
                },
            }, user=self.admin)
            self.assertTrue(added["ok"])
            self.assertTrue(added["added"])

        _, lst3 = self.request("GET", "/tv/api/playlists", user=self.admin)
        got = next(p for p in lst3["playlists"] if p["id"] == p1["id"])
        self.assertEqual(got["count"], 6)
        self.assertEqual(got["covers"], [
            "https://example.com/1.jpg",
            "http://example.com/2.jpg",
            "api/bili/thumb?u=3",
            "https://example.com/4.jpg",
        ])

        # Dedupe preserves curated append order
        _, dup = self.request("POST", "/tv/api/playlists/add", {
            "id": p1["id"],
            "item": {
                "key": "bilibili:BV1test000000",
                "site": "bilibili",
                "title": "重复视频",
            },
        }, user=self.admin)
        self.assertTrue(dup["ok"])
        self.assertFalse(dup["added"])
        self.assertTrue(dup["already"])
        self.assertEqual(dup["playlist"]["count"], 6)
        self.assertEqual(dup["playlist"]["items"][0]["title"], "视频 0")

        # Remove item
        _, rem = self.request("POST", "/tv/api/playlists/remove", {
            "id": p1["id"],
            "key": "bilibili:BV1test000002",
        }, user=self.admin)
        self.assertTrue(rem["ok"])
        self.assertEqual(rem["playlist"]["count"], 5)
        self.assertNotIn("bilibili:BV1test000002", [it["key"] for it in rem["playlist"]["items"]])

        # Delete playlist
        _, deleted = self.request("POST", "/tv/api/playlists/delete", {"id": p2["id"]}, user=self.admin)
        self.assertTrue(deleted["ok"])
        _, lst4 = self.request("GET", "/tv/api/playlists", user=self.admin)
        self.assertEqual([p["id"] for p in lst4["playlists"]], [p1["id"]])

        # Delete missing fails cleanly
        _, miss = self.request("POST", "/tv/api/playlists/delete", {"id": p2["id"]}, user=self.admin)
        self.assertFalse(miss["ok"])

        # forget() removes file
        self.relay.playlists.forget(self.admin)
        self.assertFalse(fpath.exists())
        self.assert_no_leak()

    def test_reorder_large_payload_and_unlisted_retained(self):
        pl = self._create("长列表")
        keys = [f"library:collection/season-01/episode-{i:03d}-" + ("x" * 24) for i in range(120)]
        for i, key in enumerate(keys):
            _, res = self.request("POST", "/tv/api/playlists/add", {
                "id": pl["id"],
                "item": {
                    "key": key,
                    "site": "library",
                    "title": f"Episode {i}",
                    "ratio": "wide",
                    "play": {"kind": "library", "id": key},
                },
            }, user=self.admin)
            self.assertTrue(res["ok"], res)

        # Send 110 reversed keys (leaving 10 unlisted) with payload > 4KB
        subset = list(reversed(keys[:110]))
        # Include a duplicate and an unknown key to ensure they are handled cleanly
        sent_keys = subset + [subset[0], "library:nonexistent"]
        payload = {"id": pl["id"], "keys": sent_keys}
        raw_bytes = json.dumps(payload).encode("utf-8")
        self.assertGreater(len(raw_bytes), 4096, "payload must exceed web.MAX_BODY_BYTES (4096)")

        status, res = self.request("POST", "/tv/api/playlists/reorder", payload, user=self.admin)
        self.assertEqual(status, 200)
        self.assertTrue(res["ok"], res)
        got_keys = [it["key"] for it in res["playlist"]["items"]]
        self.assertEqual(got_keys, subset + keys[110:])

        # Oversized body (> 128KB) rejected with 400
        huge = {"id": pl["id"], "keys": ["a" * 1024 for _ in range(140)]}
        status_huge, _ = self.request("POST", "/tv/api/playlists/reorder", huge, user=self.admin)
        self.assertEqual(status_huge, 400)

    def test_url_and_field_sanitization_and_validation(self):
        pl = self._create("安全测试")

        # Unsafe URLs for art, url, and play/open url are stripped
        for bad_url in (
            "javascript:alert(1)",
            "JAVASCRIPT:alert(1)",
            "data:text/html,<script>alert(1)</script>",
            "vbscript:msgbox(1)",
            "//evil.example/a.jpg",
            "api/../secrets/relay-key",
            "http://",
        ):
            _, res = self.request("POST", "/tv/api/playlists/add", {
                "id": pl["id"],
                "item": {
                    "key": f"web:bad-{abs(hash(bad_url)) % 100000}",
                    "site": "web",
                    "title": "Unsafe",
                    "art": bad_url,
                    "url": bad_url,
                    "ratio": "invalid_ratio",
                    "play": {"kind": "web", "url": bad_url, "title": "Unsafe", "nested": {"bad": 1}},
                    "open": {"url": bad_url, "mode": "inline"},
                },
            }, user=self.admin)
            self.assertTrue(res["ok"], res)
            item = res["playlist"]["items"][-1]
            self.assertEqual(item["art"], "", bad_url)
            self.assertEqual(item["url"], "", bad_url)
            self.assertEqual(item["ratio"], "")
            self.assertNotIn("url", item["play"], bad_url)
            self.assertNotIn("nested", item["play"])
            self.assertNotIn("url", item["open"], bad_url)
            self.assertEqual(item["open"]["mode"], "inline")

        # Key with control chars or > 200 chars is rejected
        for bad_key in ("web:bad\nkey", "web:has space", "a" * 201, "web:bad<script>"):
            _, res = self.request("POST", "/tv/api/playlists/add", {
                "id": pl["id"],
                "item": {"key": bad_key, "site": "web", "title": "Bad Key"},
            }, user=self.admin)
            self.assertFalse(res["ok"], bad_key)

        # Invalid site rejected
        _, bad_site = self.request("POST", "/tv/api/playlists/add", {
            "id": pl["id"],
            "item": {"key": "evil:1", "site": "evil", "title": "Bad Site"},
        }, user=self.admin)
        self.assertFalse(bad_site["ok"])

        # Derived key from url hash when key omitted
        _, derived = self.request("POST", "/tv/api/playlists/add", {
            "id": pl["id"],
            "item": {
                "site": "qq",
                "title": "Derived",
                "url": "https://v.qq.com/x/cover/abc.html",
                "ratio": "square",
            },
        }, user=self.admin)
        self.assertTrue(derived["ok"], derived)
        d_item = derived["playlist"]["items"][-1]
        self.assertRegex(d_item["key"], r"^qq:[0-9a-f]{16}$")
        self.assertEqual(d_item["ratio"], "square")

        # Name and desc limits
        _, empty_name = self.request("POST", "/tv/api/playlists/create", {"name": "   \n\t  "}, user=self.admin)
        self.assertFalse(empty_name["ok"])
        _, long_name = self.request("POST", "/tv/api/playlists/create", {"name": "名" * 61}, user=self.admin)
        self.assertFalse(long_name["ok"])
        _, long_desc = self.request("POST", "/tv/api/playlists/create", {"name": "ok", "desc": "字" * 201}, user=self.admin)
        self.assertFalse(long_desc["ok"])

        # All allowed sites accepted
        for site in sorted(playlists.ALLOWED_SITES):
            _, ok_site = self.request("POST", "/tv/api/playlists/add", {
                "id": pl["id"],
                "item": {"key": f"{site}:item1", "site": site, "title": f"{site} item"},
            }, user=self.admin)
            self.assertTrue(ok_site["ok"], (site, ok_site))

    def test_user_isolation_and_auth_gates(self):
        p_admin = self._create("管理员私有", user=self.admin)

        # Kid cannot see or mutate admin's playlist
        _, kid_list = self.request("GET", "/tv/api/playlists", user=self.kid)
        self.assertEqual(kid_list["playlists"], [])
        for path, body in (
            ("/tv/api/playlists/update", {"id": p_admin["id"], "name": "hacked"}),
            ("/tv/api/playlists/delete", {"id": p_admin["id"]}),
            ("/tv/api/playlists/add", {"id": p_admin["id"], "item": {"key": "web:1", "site": "web", "title": "X"}}),
            ("/tv/api/playlists/remove", {"id": p_admin["id"], "key": "web:1"}),
            ("/tv/api/playlists/reorder", {"id": p_admin["id"], "keys": []}),
        ):
            _, res = self.request("POST", path, body, user=self.kid)
            self.assertFalse(res["ok"], path)

        # Unauthenticated -> 404
        for method, path, body in (
            ("GET", "/tv/api/playlists", None),
            ("POST", "/tv/api/playlists/create", {"name": "X"}),
            ("POST", "/tv/api/playlists/reorder", {"id": p_admin["id"], "keys": []}),
        ):
            s, _ = self.request(method, path, body, user=None)
            self.assertEqual(s, 404, (method, path))

        # Guest -> 404
        self.accounts.register_device("aaaaaaaaaaa1", "xingzhi-cube-154", "s" * 43)
        guest_token = self.accounts.new_session(None, "guest", device_id="aaaaaaaaaaa1")
        guest_id = -999
        self.tokens[guest_id] = guest_token
        s_get, _ = self.request("GET", "/tv/api/playlists", user=guest_id)
        s_post, _ = self.request("POST", "/tv/api/playlists/create", {"name": "G"}, user=guest_id)
        self.assertEqual(s_get, 404)
        self.assertEqual(s_post, 404)

    def test_max_playlists_and_max_items_caps(self):
        # Create MAX_PLAYLISTS playlists
        created = [self._create(f"清单 {i}") for i in range(playlists.MAX_PLAYLISTS)]
        self.assertEqual(len(created), playlists.MAX_PLAYLISTS)

        _, over = self.request("POST", "/tv/api/playlists/create", {"name": "超额"}, user=self.admin)
        self.assertFalse(over["ok"])

        # Fill first playlist to MAX_ITEMS
        pid = created[0]["id"]
        for i in range(playlists.MAX_ITEMS):
            _, res = self.request("POST", "/tv/api/playlists/add", {
                "id": pid,
                "item": {"key": f"bilibili:item{i}", "site": "bilibili", "title": f"T{i}"},
            }, user=self.admin)
            self.assertTrue(res["ok"], (i, res))

        # Adding duplicate still succeeds with already=True even at cap
        _, dup = self.request("POST", "/tv/api/playlists/add", {
            "id": pid,
            "item": {"key": "bilibili:item0", "site": "bilibili", "title": "Dup"},
        }, user=self.admin)
        self.assertTrue(dup["ok"])
        self.assertTrue(dup["already"])

        # Adding a brand-new item beyond cap fails
        _, over_item = self.request("POST", "/tv/api/playlists/add", {
            "id": pid,
            "item": {"key": "bilibili:overflow", "site": "bilibili", "title": "Overflow"},
        }, user=self.admin)
        self.assertFalse(over_item["ok"])


class PlaylistsCloudTests(RelayHarness):
    selfhost = False

    def test_cloud_mode_returns_404(self):
        self.assertIsNone(self.relay.playlists)
        s1, _ = self.request("GET", "/tv/api/playlists", user=self.admin)
        s2, _ = self.request("POST", "/tv/api/playlists/create", {"name": "X"}, user=self.admin)
        self.assertEqual(s1, 404)
        self.assertEqual(s2, 404)


if __name__ == "__main__":
    unittest.main()
