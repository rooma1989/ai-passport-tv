"""Cross-platform timeline bookmarks (server/relay/bookmarks.py): add/list/delete, sort, sanitization, caps, perms."""

from __future__ import annotations

import json
import os
import stat
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from server.relay import bookmarks

from test_relay_bililogin import RelayHarness


class FakeClock:
    def __init__(self, start=1760000000.0):
        self.t = start

    def __call__(self):
        return self.t


class BookmarksTests(RelayHarness):
    selfhost = True

    def setUp(self):
        super().setUp()
        self.clock = FakeClock(1760000000.0)
        self.relay.bookmarks.clock = self.clock

    def _add(self, user=None, **overrides):
        body = {
            "key": "bilibili:BV1test000001",
            "site": "bilibili",
            "title": "测试视频",
            "note": "精彩片段",
            "position": 12.34,
            "duration": 120.56,
            "art": "https://example.com/cover.jpg",
            "play": {"kind": "feed", "site": "bilibili", "id": "BV1test000001"},
        }
        body.update(overrides)
        return self.request(
            "POST",
            "/tv/api/bookmarks/add",
            body,
            user=self.admin if user is None else user,
        )

    def test_add_list_filter_sort_delete_and_permissions(self):
        # Add two bookmarks for key A out of position order, and one newer for key B
        status, r1 = self._add(key="bilibili:BV1A", title="  片\n段A1  ", position=95.67, note="后半段")
        self.assertEqual(status, 200)
        self.assertTrue(r1["ok"], r1)
        b1 = r1["bookmark"]
        self.assertRegex(b1["id"], r"^bm_[0-9a-f]{8}$")
        self.assertEqual(b1["title"], "片 段A1")
        self.assertEqual(b1["position"], 95.7)
        self.assertEqual(b1["duration"], 120.6)
        self.assertEqual([it["id"] for it in r1["items"]], [b1["id"]])

        # Directory is 0o700 and file is 0o600
        dpath = self.relay.bookmarks.store.root
        fpath = self.relay.bookmarks.store.path(self.admin)
        self.assertEqual(stat.S_IMODE(os.stat(dpath).st_mode), 0o700)
        self.assertEqual(stat.S_IMODE(os.stat(fpath).st_mode), 0o600)

        # Loosening dir externally is restored to 0o700 on next save
        os.chmod(dpath, 0o755)
        self.clock.t += 10
        status, r2 = self._add(key="bilibili:BV1A", title="片段A2", position=12.34, note="开头", art="api/bili/thumb?u=1")
        self.assertEqual(status, 200)
        self.assertTrue(r2["ok"], r2)
        b2 = r2["bookmark"]
        self.assertEqual(stat.S_IMODE(os.stat(dpath).st_mode), 0o700)
        self.assertEqual(stat.S_IMODE(os.stat(fpath).st_mode), 0o600)
        # Returned items for key A are sorted by position asc
        self.assertEqual([it["id"] for it in r2["items"]], [b2["id"], b1["id"]])

        self.clock.t += 10
        status, r3 = self._add(key="library:movies/demo.mkv", site="library", title="电影B", position=0, note="")
        self.assertEqual(status, 200)
        self.assertTrue(r3["ok"], r3)
        b3 = r3["bookmark"]

        # Global list sorted by created_at desc
        s_all, all_res = self.request("GET", "/tv/api/bookmarks", user=self.admin)
        self.assertEqual(s_all, 200)
        self.assertTrue(all_res["ok"])
        self.assertEqual([it["id"] for it in all_res["items"]], [b3["id"], b2["id"], b1["id"]])

        # Filtered by key sorted by position asc
        s_key, key_res = self.request("GET", "/tv/api/bookmarks?key=bilibili:BV1A", user=self.admin)
        self.assertEqual(s_key, 200)
        self.assertTrue(key_res["ok"])
        self.assertEqual([it["id"] for it in key_res["items"]], [b2["id"], b1["id"]])

        # URL-encoded key filter works too
        s_enc, enc_res = self.request("GET", "/tv/api/bookmarks?key=library%3Amovies%2Fdemo.mkv", user=self.admin)
        self.assertEqual(s_enc, 200)
        self.assertEqual([it["id"] for it in enc_res["items"]], [b3["id"]])

        # Invalid key filter rejected cleanly
        s_badk, badk_res = self.request("GET", "/tv/api/bookmarks?key=web%3Abad%0Akey", user=self.admin)
        self.assertEqual(s_badk, 200)
        self.assertFalse(badk_res["ok"])

        # Delete bookmark
        s_del, del_res = self.request("POST", "/tv/api/bookmarks/delete", {"id": b2["id"]}, user=self.admin)
        self.assertEqual(s_del, 200)
        self.assertTrue(del_res["ok"])
        _, after_del = self.request("GET", "/tv/api/bookmarks?key=bilibili:BV1A", user=self.admin)
        self.assertEqual([it["id"] for it in after_del["items"]], [b1["id"]])

        # Deleting missing or malformed id fails cleanly
        _, miss = self.request("POST", "/tv/api/bookmarks/delete", {"id": b2["id"]}, user=self.admin)
        self.assertFalse(miss["ok"])
        _, bad_id = self.request("POST", "/tv/api/bookmarks/delete", {"id": "pl_01020304"}, user=self.admin)
        self.assertFalse(bad_id["ok"])

        # forget() removes user file
        self.relay.bookmarks.forget(self.admin)
        self.assertFalse(fpath.exists())
        self.assert_no_leak()

    def test_sanitization_and_validation(self):
        # Unsafe art and play URLs stripped, nested play dropped
        for bad_url in (
            "javascript:alert(1)",
            "JAVASCRIPT:alert(1)",
            "data:text/html,<script>alert(1)</script>",
            "vbscript:msgbox(1)",
            "//evil.example/a.jpg",
            "api/../secrets/relay-key",
            "http://",
        ):
            status, res = self._add(
                art=bad_url,
                play={"kind": "web", "url": bad_url, "title": "Safe", "nested": {"x": 1}},
            )
            self.assertEqual(status, 200)
            self.assertTrue(res["ok"], res)
            bm = res["bookmark"]
            self.assertEqual(bm["art"], "", bad_url)
            self.assertNotIn("url", bm["play"], bad_url)
            self.assertNotIn("nested", bm["play"])
            self.assertEqual(bm["play"]["title"], "Safe")

        # Invalid keys rejected
        for bad_key in ("", "web:bad\nkey", "web:has space", "a" * 201, "web:<script>"):
            _, res = self._add(key=bad_key)
            self.assertFalse(res["ok"], bad_key)

        # Invalid sites rejected; all allowed sites accepted
        _, bad_site = self._add(site="evil")
        self.assertFalse(bad_site["ok"])
        for site in sorted(bookmarks.ALLOWED_SITES):
            _, ok_site = self._add(site=site, key=f"{site}:1")
            self.assertTrue(ok_site["ok"], (site, ok_site))

        # Title length limits
        _, empty_t = self._add(title="   \n\t  ")
        self.assertFalse(empty_t["ok"])
        _, long_t = self._add(title="标" * 121)
        self.assertFalse(long_t["ok"])
        _, exact_t = self._add(title="标" * 120)
        self.assertTrue(exact_t["ok"])

        # Note length limits & type check
        _, long_n = self._add(note="注" * 201)
        self.assertFalse(long_n["ok"])
        _, bad_n = self._add(note=123)
        self.assertFalse(bad_n["ok"])
        _, exact_n = self._add(note="注" * 200)
        self.assertTrue(exact_n["ok"])

        # Position validation (negative, NaN, Inf, bool, string rejected)
        for bad_pos in (-0.1, True, False, "12", None):
            _, res = self._add(position=bad_pos)
            self.assertFalse(res["ok"], bad_pos)
        self.assertIsNone(bookmarks._clean_position(float("nan"))[0])
        self.assertIsNone(bookmarks._clean_position(float("inf"))[0])

        # Duration edge cases safely default to 0.0
        _, dur_res = self._add(duration=-5)
        self.assertTrue(dur_res["ok"])
        self.assertEqual(dur_res["bookmark"]["duration"], 0.0)
        self.assertEqual(bookmarks._clean_duration(float("nan")), 0.0)
        self.assertEqual(bookmarks._clean_duration(True), 0.0)

        # Oversized body (> 32KB) rejected with 400
        huge = {"key": "web:1", "site": "web", "title": "x", "pad": "a" * (33 * 1024)}
        s_huge, _ = self.request("POST", "/tv/api/bookmarks/add", huge, user=self.admin)
        self.assertEqual(s_huge, 400)

    def test_max_bookmarks_cap(self):
        # Seed 499 items directly so the test runs fast, then hit the cap via HTTP
        seeded = [
            {
                "id": f"bm_{i:08x}",
                "key": "bilibili:BV1cap",
                "site": "bilibili",
                "title": f"BM {i}",
                "note": "",
                "position": float(i),
                "duration": 600.0,
                "art": "",
                "play": {},
                "created_at": 1760000000 + i,
            }
            for i in range(bookmarks.MAX_BOOKMARKS - 1)
        ]
        self.relay.bookmarks.store.save(self.admin, {"user": self.admin, "items": seeded})

        s_ok, r_ok = self._add(key="bilibili:BV1cap", title="Last one", position=999.0)
        self.assertEqual(s_ok, 200)
        self.assertTrue(r_ok["ok"], r_ok)
        self.assertEqual(len(r_ok["items"]), bookmarks.MAX_BOOKMARKS)

        s_over, r_over = self._add(key="bilibili:BV1cap", title="Overflow", position=1000.0)
        self.assertEqual(s_over, 200)
        self.assertFalse(r_over["ok"])

        # After deleting one, adding succeeds again
        _, d_res = self.request("POST", "/tv/api/bookmarks/delete", {"id": r_ok["bookmark"]["id"]}, user=self.admin)
        self.assertTrue(d_res["ok"])
        _, r_again = self._add(key="bilibili:BV1cap", title="Fits again", position=1001.0)
        self.assertTrue(r_again["ok"])

    def test_user_isolation_and_auth_gates(self):
        _, added = self._add(user=self.admin, title="管理员书签")
        bid = added["bookmark"]["id"]

        # Kid cannot see or delete admin's bookmark
        _, kid_list = self.request("GET", "/tv/api/bookmarks", user=self.kid)
        self.assertEqual(kid_list["items"], [])
        _, kid_del = self.request("POST", "/tv/api/bookmarks/delete", {"id": bid}, user=self.kid)
        self.assertFalse(kid_del["ok"])

        # Unauthenticated -> 404
        for method, path, body in (
            ("GET", "/tv/api/bookmarks", None),
            ("POST", "/tv/api/bookmarks/add", {"key": "web:1", "site": "web", "title": "X", "position": 1}),
            ("POST", "/tv/api/bookmarks/delete", {"id": bid}),
        ):
            s, _ = self.request(method, path, body, user=None)
            self.assertEqual(s, 404, (method, path))

        # Guest -> 404
        self.accounts.register_device("aaaaaaaaaaa1", "xingzhi-cube-154", "s" * 43)
        guest_token = self.accounts.new_session(None, "guest", device_id="aaaaaaaaaaa1")
        guest_id = -999
        self.tokens[guest_id] = guest_token
        s_get, _ = self.request("GET", "/tv/api/bookmarks", user=guest_id)
        s_post, _ = self.request(
            "POST", "/tv/api/bookmarks/add",
            {"key": "web:1", "site": "web", "title": "G", "position": 1},
            user=guest_id,
        )
        self.assertEqual(s_get, 404)
        self.assertEqual(s_post, 404)


class BookmarksCloudTests(RelayHarness):
    selfhost = False

    def test_cloud_mode_returns_404(self):
        self.assertIsNone(self.relay.bookmarks)
        s1, _ = self.request("GET", "/tv/api/bookmarks", user=self.admin)
        s2, _ = self.request(
            "POST", "/tv/api/bookmarks/add",
            {"key": "web:1", "site": "web", "title": "X", "position": 1},
            user=self.admin,
        )
        s3, _ = self.request("POST", "/tv/api/bookmarks/delete", {"id": "bm_01020304"}, user=self.admin)
        self.assertEqual(s1, 404)
        self.assertEqual(s2, 404)
        self.assertEqual(s3, 404)


if __name__ == "__main__":
    unittest.main()
