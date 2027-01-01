"""Cross-platform custom playlists (server/relay/playlists.py): CRUD, dedupe, reorder, sanitization, caps, perms."""

from __future__ import annotations

import hashlib
import http.client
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

    def _request_full(self, method, path, body=None, user=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.manage.server_address[1], timeout=5)
        data = json.dumps(body).encode() if body is not None else None
        headers = {"Content-Type": "application/json"} if data is not None else {}
        if user is not None:
            headers["Cookie"] = "tvs=" + self.tokens[user]
        connection.request(method, path, body=data, headers=headers)
        response = connection.getresponse()
        raw = response.read()
        resp_headers = dict(response.getheaders())
        connection.close()
        return response.status, resp_headers, raw

    def test_export_json_and_m3u_helpers_and_endpoints(self):
        # Pure helper checks for M3U CRLF / control char sanitization and URL filtering
        dirty_pl = {
            "id": "pl_deadbeef",
            "name": "片单\r\n#EXTINF:1,Injected\x00名",
            "desc": "简介",
            "items": [
                {
                    "key": "web:1",
                    "site": "web",
                    "title": "标题\r\nEVIL\t一行",
                    "duration": 95,
                    "url": "https://example.com/a.m3u8",
                    "play": {"kind": "cast", "url": "https://example.com/a.m3u8"},
                },
                {
                    "key": "cast:2",
                    "site": "cast",
                    "title": "来自 play.url",
                    "duration": 0,
                    "url": "",
                    "play": {"kind": "cast", "url": "http://example.com/b.mp4"},
                },
                {
                    "key": "library:local1",
                    "site": "library",
                    "title": "本地片库",
                    "duration": 180,
                    "url": "api/library/stream?id=1",
                    "play": {"kind": "library", "id": "local1"},
                },
                {
                    "key": "web:unsafe",
                    "site": "web",
                    "title": "危险链接",
                    "duration": 10,
                    "url": "javascript:alert(1)",
                    "play": {"kind": "cast", "url": "javascript:alert(1)"},
                },
            ],
        }
        j_payload = playlists.export_json_payload(dirty_pl, now=1760000123.9)
        self.assertEqual(j_payload["format"], "rootv-playlist")
        self.assertEqual(j_payload["version"], 1)
        self.assertEqual(j_payload["exported_at"], 1760000123)
        self.assertEqual(j_payload["name"], dirty_pl["name"])
        self.assertEqual(j_payload["desc"], "简介")
        self.assertEqual(len(j_payload["items"]), 4)
        # Mutating exported payload must not mutate original playlist
        j_payload["items"][0]["title"] = "changed"
        self.assertNotEqual(dirty_pl["items"][0]["title"], "changed")

        m3u_text = playlists.export_m3u_text(dirty_pl)
        lines = m3u_text.splitlines()
        self.assertEqual(lines[0], "#EXTM3U")
        self.assertTrue(lines[1].startswith("#PLAYLIST:"))
        self.assertNotIn("\r", m3u_text)
        self.assertNotIn("\x00", m3u_text)
        # Injected CRLF did not create a spurious EXTINF line
        extinf_lines = [ln for ln in lines if ln.startswith("#EXTINF:")]
        self.assertEqual(len(extinf_lines), 2)
        self.assertEqual(extinf_lines[0], "#EXTINF:95,标题 EVIL 一行")
        self.assertEqual(lines[lines.index(extinf_lines[0]) + 1], "https://example.com/a.m3u8")
        self.assertEqual(extinf_lines[1], "#EXTINF:-1,来自 play.url")
        self.assertEqual(lines[lines.index(extinf_lines[1]) + 1], "http://example.com/b.mp4")
        self.assertNotIn("api/library", m3u_text)
        self.assertNotIn("javascript:", m3u_text)

        # Endpoint checks
        pl = self._create("导出测试", "说明文字")
        self.request("POST", "/tv/api/playlists/add", {
            "id": pl["id"],
            "item": {
                "key": "web:ep1",
                "site": "web",
                "title": "第1集",
                "duration": 120,
                "url": "https://example.com/ep1.m3u8",
                "play": {"kind": "cast", "url": "https://example.com/ep1.m3u8"},
            },
        }, user=self.admin)
        self.request("POST", "/tv/api/playlists/add", {
            "id": pl["id"],
            "item": {
                "key": "library:skip",
                "site": "library",
                "title": "本地跳过",
                "url": "api/library/video?id=9",
                "play": {"kind": "library", "id": "skip"},
            },
        }, user=self.admin)

        # Default (json) export
        st_j, hdr_j, raw_j = self._request_full(
            "GET", f"/tv/api/playlists/export?id={pl['id']}", user=self.admin,
        )
        self.assertEqual(st_j, 200)
        self.assertIn(f'attachment; filename="playlist-{pl["id"]}.json"', hdr_j.get("Content-Disposition", ""))
        body_j = json.loads(raw_j)
        self.assertEqual(body_j["format"], "rootv-playlist")
        self.assertEqual(body_j["version"], 1)
        self.assertEqual(body_j["exported_at"], int(self.clock.t))
        self.assertEqual(body_j["name"], "导出测试")
        self.assertEqual(body_j["desc"], "说明文字")
        self.assertEqual(len(body_j["items"]), 2)

        # M3U export (uppercase query param)
        st_m, hdr_m, raw_m = self._request_full(
            "GET", f"/tv/api/playlists/export?id={pl['id']}&format=M3U", user=self.admin,
        )
        self.assertEqual(st_m, 200)
        self.assertEqual(hdr_m.get("Content-Type"), "audio/x-mpegurl; charset=utf-8")
        self.assertIn(f'attachment; filename="playlist-{pl["id"]}.m3u"', hdr_m.get("Content-Disposition", ""))
        txt_m = raw_m.decode("utf-8")
        self.assertIn("#PLAYLIST:导出测试\n", txt_m)
        self.assertIn("#EXTINF:120,第1集\nhttps://example.com/ep1.m3u8\n", txt_m)
        self.assertNotIn("api/library", txt_m)

        # Error cases: bad format, bad id, missing / other user's playlist, unauth, guest
        st_bad_fmt, _, raw_bad_fmt = self._request_full(
            "GET", f"/tv/api/playlists/export?id={pl['id']}&format=xml", user=self.admin,
        )
        self.assertEqual(st_bad_fmt, 400)
        self.assertFalse(json.loads(raw_bad_fmt)["ok"])

        st_bad_id, _, _ = self._request_full(
            "GET", "/tv/api/playlists/export?id=not_a_valid_id&format=json", user=self.admin,
        )
        self.assertEqual(st_bad_id, 400)

        st_miss, _, _ = self._request_full(
            "GET", "/tv/api/playlists/export?id=pl_00000000&format=json", user=self.admin,
        )
        self.assertEqual(st_miss, 404)

        st_other, _, _ = self._request_full(
            "GET", f"/tv/api/playlists/export?id={pl['id']}&format=json", user=self.kid,
        )
        self.assertEqual(st_other, 404)

        st_unauth, _, _ = self._request_full(
            "GET", f"/tv/api/playlists/export?id={pl['id']}&format=json", user=None,
        )
        self.assertEqual(st_unauth, 404)

        self.accounts.register_device("bbbbbbbbbbb2", "xingzhi-cube-154", "s" * 43)
        guest_token = self.accounts.new_session(None, "guest", device_id="bbbbbbbbbbb2")
        self.tokens[-998] = guest_token
        st_guest, _, _ = self._request_full(
            "GET", f"/tv/api/playlists/export?id={pl['id']}&format=json", user=-998,
        )
        self.assertEqual(st_guest, 404)

    def test_parse_m3u_and_import_playlist(self):
        # Pure helper parse_m3u_items
        m3u_src = (
            "\ufeff#EXTM3U\r\n"
            "#PLAYLIST:晚间\t精选\r\n"
            "#EXTINF:180 tvg-id=\"c1\",新闻频道\r\n"
            "https://example.com/news.m3u8\r\n"
            "#EXTINF:60,坏链\r\n"
            "javascript:alert(1)\r\n"
            "file:///etc/passwd\r\n"
            "https://example.com/has space.m3u8\r\n"
            "https://example.com/with\x0bctrl.m3u8\r\n"
            "http://example.com/bare.mp4\r\n"
        )
        parsed_name, parsed_items = playlists.parse_m3u_items(m3u_src)
        self.assertEqual(parsed_name, "晚间 精选")
        self.assertEqual(len(parsed_items), 2)
        expected_key = "web:" + hashlib.sha256(b"https://example.com/news.m3u8").hexdigest()[:16]
        self.assertEqual(parsed_items[0]["key"], expected_key)
        self.assertEqual(parsed_items[0]["site"], "web")
        self.assertEqual(parsed_items[0]["title"], "新闻频道")
        self.assertEqual(parsed_items[0]["duration"], 180)
        self.assertEqual(parsed_items[0]["play"], {"kind": "cast", "url": "https://example.com/news.m3u8"})
        # Rejected EXTINF metadata must not leak onto bare URL
        self.assertEqual(parsed_items[1]["duration"], 0)
        self.assertEqual(parsed_items[1]["title"], "bare.mp4")

        # Cap at MAX_ITEMS
        many_m3u = "\n".join(["#EXTM3U"] + [f"https://example.com/v{i}.mp4" for i in range(playlists.MAX_ITEMS + 15)])
        _, capped_items = playlists.parse_m3u_items(many_m3u)
        self.assertEqual(len(capped_items), playlists.MAX_ITEMS)

        # JSON import via auto detection (dedup, skips malformed & unkeyed unsafe, strips unsafe url on keyed item)
        json_content = json.dumps({
            "format": "rootv-playlist",
            "version": 1,
            "name": "导入 JSON",
            "desc": "来自文件",
            "items": [
                {"key": "bilibili:BV1a", "site": "bilibili", "title": "第一条", "url": "https://www.bilibili.com/video/BV1a"},
                {"key": "bilibili:BV1a", "site": "bilibili", "title": "重复条目"},
                {"site": "web", "title": "无key且危险链接", "url": "javascript:alert(1)"},
                {"key": "web:unsafe_keyed", "site": "web", "title": "带key危险链接", "url": "javascript:alert(2)", "art": "data:text/html,x", "play": {"kind": "cast", "url": "vbscript:x"}},
                "not-a-dict",
                {"site": "evil", "key": "evil:1", "title": "不支持来源"},
                {"key": "web:notitle", "site": "web", "title": ""},
            ],
        })
        st, res = self.request("POST", "/tv/api/playlists/import", {"content": json_content}, user=self.admin)
        self.assertEqual(st, 200)
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["imported"], 2)
        self.assertEqual(res["skipped"], 5)
        imp_pl = res["playlist"]
        self.assertEqual(imp_pl["name"], "导入 JSON")
        self.assertEqual(imp_pl["desc"], "来自文件")
        self.assertEqual(imp_pl["items"][0]["key"], "bilibili:BV1a")
        self.assertEqual(imp_pl["items"][1]["key"], "web:unsafe_keyed")
        self.assertEqual(imp_pl["items"][1]["url"], "")
        self.assertEqual(imp_pl["items"][1]["art"], "")
        self.assertNotIn("url", imp_pl["items"][1]["play"])

        # JSON dict content + explicit name/desc override
        _, res_dict = self.request("POST", "/tv/api/playlists/import", {
            "format": "json",
            "name": "自定义名字",
            "desc": "自定义简介",
            "content": {
                "name": "原名",
                "items": [{"key": "web:d1", "site": "web", "title": "D1", "url": "https://example.com/d1.mp4"}],
            },
        }, user=self.admin)
        self.assertTrue(res_dict["ok"], res_dict)
        self.assertEqual(res_dict["playlist"]["name"], "自定义名字")
        self.assertEqual(res_dict["playlist"]["desc"], "自定义简介")
        self.assertEqual(res_dict["imported"], 1)
        self.assertEqual(res_dict["skipped"], 0)

        # M3U import via auto detection (includes duplicate URL and unsafe URL)
        m3u_import = (
            "#EXTM3U\n"
            "#PLAYLIST:导入 M3U\n"
            "#EXTINF:100,第一段\n"
            "https://example.com/1.m3u8\n"
            "#EXTINF:100,重复段\n"
            "https://example.com/1.m3u8\n"
            "#EXTINF:50,恶意段\n"
            "javascript:alert(1)\n"
            "#EXTINF:200,第二段\n"
            "http://example.com/2.mp4\n"
        )
        _, res_m3u = self.request("POST", "/tv/api/playlists/import", {"content": m3u_import}, user=self.admin)
        self.assertTrue(res_m3u["ok"], res_m3u)
        self.assertEqual(res_m3u["playlist"]["name"], "导入 M3U")
        self.assertEqual(res_m3u["imported"], 2)
        self.assertEqual(res_m3u["skipped"], 2)

        # Auto-detect bare URL list as M3U
        _, res_bare = self.request("POST", "/tv/api/playlists/import", {
            "content": "https://example.com/only-url.m3u8\n",
        }, user=self.admin)
        self.assertTrue(res_bare["ok"], res_bare)
        self.assertEqual(res_bare["imported"], 1)

        # Error handling
        for bad_body in (
            {"content": "   "},
            {"format": "xml", "content": "<xml/>"},
            {"content": "not json and not m3u"},
            {"format": "json", "content": "{bad json"},
            {"format": "json", "content": '{"name": "no items"}'},
            {"format": "m3u", "content": {"items": []}},
        ):
            _, bad = self.request("POST", "/tv/api/playlists/import", bad_body, user=self.admin)
            self.assertFalse(bad["ok"], bad_body)

        # Auth gate
        st_unauth, _ = self.request("POST", "/tv/api/playlists/import", {"content": m3u_import}, user=None)
        self.assertEqual(st_unauth, 404)

    def test_import_respects_max_playlists_cap(self):
        for i in range(playlists.MAX_PLAYLISTS):
            self._create(f"已占 {i}")
        _, over = self.request("POST", "/tv/api/playlists/import", {
            "format": "m3u",
            "content": "#EXTM3U\nhttps://example.com/x.m3u8\n",
        }, user=self.admin)
        self.assertFalse(over["ok"])
        self.assertIn(str(playlists.MAX_PLAYLISTS), over["error"])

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
        s3, _ = self.request("GET", "/tv/api/playlists/export?id=pl_00000000&format=json", user=self.admin)
        s4, _ = self.request("POST", "/tv/api/playlists/import", {"content": "#EXTM3U\nhttps://example.com/a.m3u8"}, user=self.admin)
        self.assertEqual(s1, 404)
        self.assertEqual(s2, 404)
        self.assertEqual(s3, 404)
        self.assertEqual(s4, 404)

    def test_shared_filters_parent_show_and_expanded_hashes(self):
        import tempfile
        from server.relay import vault as vault_mod

        class _Caller:
            user = 1

        class _Lib:
            @staticmethod
            def show_key(name):
                return "deadbeef0001" if name == "Secret Show" else "other0000001"

            @staticmethod
            def item(iid):
                if iid == "ep11112222333344":
                    return {"id": iid, "kind": "episode", "show": "Secret Show", "title": "E1"}
                return None

        with tempfile.TemporaryDirectory() as td:
            pl_svc = playlists.Playlists(type("_R", (), {"library": _Lib()})(), Path(td))
            pl_svc.create(_Caller(), {"name": "Shared", "shared": True})
            pid = pl_svc.list_all(_Caller())["playlists"][0]["id"]
            pl_svc.add(_Caller(), {"id": pid, "item": {"key": "library:ep11112222333344", "site": "library", "title": "Episode 1"}})
            pl_svc.add(_Caller(), {"id": pid, "item": {"key": "web:public1", "site": "web", "title": "Public"}})
            hidden = vault_mod.expand_item_hashes("show:deadbeef0001", "Secret Show")
            out = pl_svc.list_shared(_Caller(), hidden_hashes=hidden)
            self.assertEqual([it["title"] for it in out["playlists"][0]["items"]], ["Public"])

    def test_list_all_and_export_filter_vault_and_kids(self):
        import tempfile
        from server.relay import vault as vault_mod

        class _Caller:
            user = 1

        class _Meta:
            @staticmethod
            def all():
                return {
                    "m1111222233334444": {"state": "matched", "genres": ["动画"]},
                    "m5555666677778888": {"state": "matched", "genres": ["恐怖"]},
                    "m99990000aaaabbbb": {"state": "matched", "genres": ["动画"]},
                }

        class _Lib:
            meta = _Meta()

            @staticmethod
            def item(iid):
                table = {
                    "1111222233334444": {"id": "1111222233334444", "kind": "movie", "title": "KidsToon"},
                    "5555666677778888": {"id": "5555666677778888", "kind": "movie", "title": "HorrorFilm"},
                    "99990000aaaabbbb": {"id": "99990000aaaabbbb", "kind": "movie", "title": "VaultToon"},
                }
                return table.get(iid)

        with tempfile.TemporaryDirectory() as td:
            pl_svc = playlists.Playlists(type("_R", (), {"library": _Lib()})(), Path(td))
            pid = pl_svc.create(_Caller(), {"name": "Mixed", "shared": True})["playlist"]["id"]
            for iid, title in (
                ("1111222233334444", "KidsToon"),
                ("5555666677778888", "HorrorFilm"),
                ("99990000aaaabbbb", "VaultToon"),
            ):
                pl_svc.add(_Caller(), {
                    "id": pid,
                    "item": {"key": f"library:{iid}", "site": "library", "title": title, "play": {"kind": "library", "id": iid}},
                })
            pl_svc.add(_Caller(), {
                "id": pid,
                "item": {"key": "web:secret_url", "site": "web", "title": "SecretWeb", "url": "https://example.com/secret.m3u8"},
            })
            pl_svc.add(_Caller(), {
                "id": pid,
                "item": {"key": "web:public_url", "site": "web", "title": "PublicWeb", "url": "https://example.com/public.m3u8"},
            })

            hidden = vault_mod.expand_item_hashes("lib:99990000aaaabbbb", "VaultToon") | vault_mod.expand_item_hashes(
                "https://example.com/secret.m3u8", "SecretWeb"
            )

            # list_all filters hidden items without deleting from storage
            listed_locked = pl_svc.list_all(_Caller(), hidden_hashes=hidden)["playlists"][0]
            self.assertEqual([it["title"] for it in listed_locked["items"]], ["KidsToon", "HorrorFilm", "PublicWeb"])
            listed_unlocked = pl_svc.list_all(_Caller())["playlists"][0]
            self.assertEqual(len(listed_unlocked["items"]), 5)

            # export_one (json & m3u) filters hidden items
            ok_j, payload_j, _, _ = pl_svc.export_one(_Caller(), pid, "json", hidden_hashes=hidden)
            self.assertTrue(ok_j)
            self.assertEqual([it["title"] for it in payload_j["items"]], ["KidsToon", "HorrorFilm", "PublicWeb"])

            ok_m, m3u_txt, _, _ = pl_svc.export_one(_Caller(), pid, "m3u", hidden_hashes=hidden)
            self.assertTrue(ok_m)
            self.assertNotIn("secret.m3u8", m3u_txt)
            self.assertIn("public.m3u8", m3u_txt)

            # Kids Mode filtering on list_all, list_shared, and export_one
            kids_all = pl_svc.list_all(_Caller(), hidden_hashes=hidden, kids_tags={"动画"})["playlists"][0]
            self.assertEqual([it["title"] for it in kids_all["items"]], ["KidsToon"])
            kids_shared = pl_svc.list_shared(_Caller(), hidden_hashes=hidden, kids_tags={"动画"})["playlists"][0]
            self.assertEqual([it["title"] for it in kids_shared["items"]], ["KidsToon"])
            _, kids_exp_j, _, _ = pl_svc.export_one(_Caller(), pid, "json", hidden_hashes=hidden, kids_tags={"动画"})
            self.assertEqual([it["title"] for it in kids_exp_j["items"]], ["KidsToon"])
            _, kids_exp_m3u, _, _ = pl_svc.export_one(_Caller(), pid, "m3u", hidden_hashes=hidden, kids_tags={"动画"})
            self.assertNotIn("public.m3u8", kids_exp_m3u)


if __name__ == "__main__":
    unittest.main()
