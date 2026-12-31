"""Milestone 6 (v0.5.4) backend tests:
- #14 Family Shared Playlists with locked Privacy Vault hidden-hash filtering
- #15 Short Reviews in libtags
- #15 Monthly Watch Report (?month=YYYY-MM) in watchstats
"""

from __future__ import annotations

import hashlib
import json
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from server.relay import libtags, playlists, vault, watchstats
from test_relay_bililogin import RelayHarness


class FakeClock:
    def __init__(self, start: float = 1_760_000_000.0):
        self.t = start

    def __call__(self) -> float:
        return self.t


class FakeHandler:
    def __init__(self, caller=None, query: dict | None = None):
        self._caller_obj = caller
        self._query_map = query or {}
        self.status = None
        self.payload = None
        self.not_found = False

    def _caller(self):
        return self._caller_obj

    def _query(self):
        return dict(self._query_map)

    def _json(self, payload, status: int = 200):
        self.payload = payload
        self.status = status

    def _not_found(self):
        self.not_found = True
        self.status = 404


class FakePcProgress:
    def __init__(self, rows_by_user: dict):
        self._rows = rows_by_user

    def rows(self, user: int):
        return list(self._rows.get(user, []))


class FakeStore:
    def __init__(self, data: dict):
        self._data = data

    def load(self, user: int):
        return self._data.get(user, {})


class SharedPlaylistsTests(RelayHarness):
    selfhost = True

    def setUp(self):
        super().setUp()
        self.clock = FakeClock(1_760_000_000.0)
        self.relay.playlists.clock = self.clock

    def _add_item(self, pid: str, user: int, key: str, title: str, art: str = ""):
        status, res = self.request(
            "POST",
            "/tv/api/playlists/add",
            {
                "id": pid,
                "item": {
                    "key": key,
                    "site": "bilibili" if key.startswith("bilibili:") else "library",
                    "title": title,
                    "art": art,
                },
            },
            user=user,
        )
        self.assertEqual(status, 200)
        self.assertTrue(res["ok"], res)

    def test_shared_playlists_crud_owners_order_and_locked_vault_privacy(self):
        # Default shared=False on create
        st, r_priv = self.request(
            "POST",
            "/tv/api/playlists/create",
            {"name": "管理员私有"},
            user=self.admin,
        )
        self.assertEqual(st, 200)
        self.assertFalse(r_priv["playlist"]["shared"])

        # Create shared playlist directly
        self.clock.t += 10
        st, r_admin_sh = self.request(
            "POST",
            "/tv/api/playlists/create",
            {"name": "家庭晚间精选", "desc": "一起看", "shared": True},
            user=self.admin,
        )
        self.assertEqual(st, 200)
        p_admin_sh = r_admin_sh["playlist"]
        self.assertTrue(p_admin_sh["shared"])

        # Non-boolean shared rejected
        st_bad, r_bad = self.request(
            "POST",
            "/tv/api/playlists/create",
            {"name": "bad", "shared": "yes"},
            user=self.admin,
        )
        self.assertEqual(st_bad, 200)
        self.assertFalse(r_bad["ok"])

        # Create playlist for kid, then toggle shared=True via update
        self.clock.t += 20
        st, r_kid = self.request(
            "POST",
            "/tv/api/playlists/create",
            {"name": "动漫清单"},
            user=self.kid,
        )
        self.assertEqual(st, 200)
        p_kid = r_kid["playlist"]
        self.assertFalse(p_kid["shared"])

        self.clock.t += 5
        st, r_kid_upd = self.request(
            "POST",
            "/tv/api/playlists/update",
            {"id": p_kid["id"], "shared": True},
            user=self.kid,
        )
        self.assertEqual(st, 200)
        self.assertTrue(r_kid_upd["playlist"]["shared"])

        # Reject non-boolean shared on update
        _, r_bad_upd = self.request(
            "POST",
            "/tv/api/playlists/update",
            {"id": p_kid["id"], "shared": 1},
            user=self.kid,
        )
        self.assertFalse(r_bad_upd["ok"])

        # Add one public item and one secret item to admin's shared playlist
        secret_key = "bilibili:BV1SECRET9999"
        public_key = "bilibili:BV1PUBLIC1111"
        self._add_item(p_admin_sh["id"], self.admin, public_key, "公开视频", art="https://example.com/pub.jpg")
        self._add_item(p_admin_sh["id"], self.admin, secret_key, "隐私视频", art="https://example.com/sec.jpg")
        self._add_item(p_kid["id"], self.kid, "bilibili:BV1ANIME0001", "动画第1集", art="https://example.com/ani.jpg")

        # Real VaultStore hides secret_key under admin's vault, then locks ALL sessions
        state_dir = Path(self.relay.accounts.path).parent
        vstore = vault.VaultStore(state_dir, clock=self.clock)
        self.relay.vault = vstore
        ok, _, status_code = vstore.setup(str(self.admin), "sess_a", pin="2468")
        self.assertTrue(ok)
        self.assertEqual(status_code, 200)
        vstore.add_item(str(self.admin), "sess_a", key=secret_key, kind="video", title="隐私视频")
        vstore.lock(str(self.admin))
        self.assertFalse(vstore.is_unlocked(str(self.admin), "sess_a"))
        # Confirm hidden_hashes matches SHA-256 hex format from vault.py
        expected_hash = hashlib.sha256(secret_key.encode("utf-8")).hexdigest()
        self.assertEqual(vstore.hidden_hashes(str(self.admin), "sess_a"), [expected_hash])

        # Drop temp, corrupt, and non-numeric JSON files in playlists dir to verify safe skipping
        pl_dir = self.relay.playlists.dir
        (pl_dir / ".1.json.999.tmp").write_text(json.dumps({"user": 1, "playlists": []}), encoding="utf-8")
        (pl_dir / "9999.json").write_text("{corrupt json", encoding="utf-8")
        (pl_dir / "notes.json").write_text(json.dumps({"playlists": [{"id": "pl_deadbeef", "shared": True}]}), encoding="utf-8")

        # Kid requests GET /tv/api/playlists/shared:
        # - Sees both shared playlists (excluding admin's private playlist)
        # - Secret item is filtered out from items, count, AND covers even though admin's vault is LOCKED
        # - Order is updated_at desc
        st, shared = self.request("GET", "/tv/api/playlists/shared", user=self.kid)
        self.assertEqual(st, 200)
        self.assertTrue(shared["ok"])
        self.assertEqual(shared["total"], 2)
        pls = shared["playlists"]
        self.assertEqual(len(pls), 2)
        self.assertTrue(pls[0]["updated_at"] >= pls[1]["updated_at"])

        by_id = {p["id"]: p for p in pls}
        self.assertNotIn(r_priv["playlist"]["id"], by_id)

        got_admin = by_id[p_admin_sh["id"]]
        self.assertFalse(got_admin["is_mine"])
        self.assertEqual(got_admin["owner"], self.accounts.user(self.admin)["name"])
        self.assertEqual(got_admin["count"], 1)
        self.assertEqual([it["key"] for it in got_admin["items"]], [public_key])
        self.assertEqual(got_admin["covers"], ["https://example.com/pub.jpg"])
        self.assertNotIn("salt_hex", got_admin)
        self.assertNotIn("pin_hash_hex", got_admin)
        self.assertNotIn(str(pl_dir), json.dumps(shared, ensure_ascii=False))

        got_kid = by_id[p_kid["id"]]
        self.assertTrue(got_kid["is_mine"])
        self.assertEqual(got_kid["owner"], self.accounts.user(self.kid)["name"])
        self.assertEqual(got_kid["count"], 1)

        # Fallback owner display name when missing
        direct = self.relay.playlists.list_shared(
            SimpleNamespace(user=self.kid),
            hidden_hashes={expected_hash},
            owner_names={},
        )
        self.assertEqual(direct["total"], 2)
        self.assertTrue(all(p["owner"] == "家庭成员" for p in direct["playlists"]))

        # Admin also sees is_mine=True for own shared playlist, False for kid's
        st_a, shared_a = self.request("GET", "/tv/api/playlists/shared", user=self.admin)
        self.assertEqual(st_a, 200)
        by_id_a = {p["id"]: p for p in shared_a["playlists"]}
        self.assertTrue(by_id_a[p_admin_sh["id"]]["is_mine"])
        self.assertFalse(by_id_a[p_kid["id"]]["is_mine"])

        # Unauthenticated & guest get 404
        st_unauth, _ = self.request("GET", "/tv/api/playlists/shared", user=None)
        self.assertEqual(st_unauth, 404)
        self.accounts.register_device("ccccccccccc3", "xingzhi-cube-154", "s" * 43)
        self.tokens[-997] = self.accounts.new_session(None, "guest", device_id="ccccccccccc3")
        st_guest, _ = self.request("GET", "/tv/api/playlists/shared", user=-997)
        self.assertEqual(st_guest, 404)

    def test_legacy_playlist_file_defaults_shared_false(self):
        legacy_path = self.relay.playlists.store.path(self.admin)
        legacy_path.parent.mkdir(parents=True, exist_ok=True)
        legacy_path.write_text(
            json.dumps({
                "user": self.admin,
                "playlists": [{
                    "id": "pl_12345678",
                    "name": "旧片单",
                    "desc": "无 shared 字段",
                    "created_at": 100,
                    "updated_at": 200,
                    "items": [],
                }],
            }),
            encoding="utf-8",
        )
        st, lst = self.request("GET", "/tv/api/playlists", user=self.admin)
        self.assertEqual(st, 200)
        self.assertFalse(lst["playlists"][0]["shared"])

        st_sh, sh = self.request("GET", "/tv/api/playlists/shared", user=self.admin)
        self.assertEqual(st_sh, 200)
        self.assertEqual(sh["total"], 0)


class SharedPlaylistsCloudTests(RelayHarness):
    selfhost = False

    def test_cloud_mode_shared_returns_404(self):
        st, _ = self.request("GET", "/tv/api/playlists/shared", user=self.admin)
        self.assertEqual(st, 404)


class LibTagsReviewTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.clock = FakeClock(1_760_000_000.0)
        self.store = libtags.LibTagsStore(self.root, clock=self.clock)

    def test_review_add_preserve_update_clamp_clear_and_validation(self):
        # Empty entry has review=""
        self.assertEqual(self.store.get_item("u1", "mv1")["review"], "")

        # Add review only (no tags, rating=0) keeps entry persisted
        res = self.store.set_item("u1", "mv1", review="  第一行\x00\x07\r\n第二行  ")
        self.assertTrue(res["ok"])
        self.assertEqual(res["tags"], [])
        self.assertEqual(res["rating"], 0)
        self.assertEqual(res["review"], "第一行\n第二行")
        self.assertIn("mv1", self.store.list_all("u1")["items"])
        self.assertEqual(self.store.list_all("u1")["items"]["mv1"]["review"], "第一行\n第二行")

        # Updating tags/rating with review=None preserves review
        res2 = self.store.set_item("u1", "mv1", tags=["科幻"], rating=5)
        self.assertEqual(res2["review"], "第一行\n第二行")
        self.assertEqual(res2["tags"], ["科幻"])
        self.assertEqual(res2["rating"], 5)

        # Updating review with tags=None, rating=None preserves tags & rating and clamps at 300 chars
        long_text = "评" * 350
        res3 = self.store.set_item("u1", "mv1", review=long_text)
        self.assertEqual(len(res3["review"]), 300)
        self.assertEqual(res3["tags"], ["科幻"])
        self.assertEqual(res3["rating"], 5)

        # Non-string review rejected
        for bad in (123, ["a"], {"text": "a"}, True):
            with self.assertRaises(ValueError):
                self.store.set_item("u1", "mv1", review=bad)

        # Reload preserves review
        reloaded = libtags.LibTagsStore(self.root, clock=self.clock)
        self.assertEqual(len(reloaded.get_item("u1", "mv1")["review"]), 300)

        # batch_tag removing all tags when rating==0 still preserves entry if review is non-empty
        reloaded.set_item("u1", "mv2", tags=["临时"], rating=0, review="留着短评")
        reloaded.batch_tag("u1", ["mv2"], remove_tags=["临时"])
        got_mv2 = reloaded.get_item("u1", "mv2")
        self.assertEqual(got_mv2["tags"], [])
        self.assertEqual(got_mv2["rating"], 0)
        self.assertEqual(got_mv2["review"], "留着短评")

        # Clearing tags & rating while review remains non-empty keeps entry
        res4 = reloaded.set_item("u1", "mv2", tags=[], rating=0)
        self.assertEqual(res4["review"], "留着短评")
        self.assertIn("mv2", reloaded.list_all("u1")["items"])

        # Clearing review when tags & rating are empty removes entry completely
        res5 = reloaded.set_item("u1", "mv2", review="   ")
        self.assertEqual(res5["review"], "")
        self.assertNotIn("mv2", reloaded.list_all("u1")["items"])

    def test_legacy_entry_without_review_defaults_empty(self):
        path = self.root / "lib-tags.json"
        path.write_text(
            json.dumps({
                "version": 1,
                "users": {
                    "u1": {
                        "old_mv": {"tags": ["经典"], "rating": 4, "updated_at": 123.0},
                    }
                },
            }),
            encoding="utf-8",
        )
        store = libtags.LibTagsStore(self.root, clock=self.clock)
        self.assertEqual(store.get_item("u1", "old_mv")["review"], "")
        self.assertEqual(store.list_all("u1")["items"]["old_mv"]["review"], "")


class WatchStatsMonthlyTests(unittest.TestCase):
    def _relay_with_rows(self, now_dt: datetime):
        nov_end = datetime(2025, 11, 30, 23, 59, 59)
        dec_start = datetime(2025, 12, 1, 0, 0, 0)
        dec_mid = datetime(2025, 12, 15, 20, 30, 0)
        dec_end = datetime(2025, 12, 31, 23, 59, 59)
        jan_start = datetime(2026, 1, 1, 0, 0, 0)
        jan_mid = datetime(2026, 1, 10, 12, 0, 0)

        pc_rows = [
            ("v:bilibili:BVNOV", {"site": "bilibili", "title": "11月尾", "position": 100, "duration": 100, "at": nov_end.timestamp()}),
            ("v:bilibili:BVDEC1", {"site": "bilibili", "title": "12月初", "position": 200, "duration": 200, "at": dec_start.timestamp()}),
            ("v:youtube:YTDEC2", {"site": "youtube", "title": "12月中", "position": 300, "duration": 600, "at": dec_mid.timestamp()}),
            ("v:bilibili:BVJAN1", {"site": "bilibili", "title": "1月整点", "position": 400, "duration": 400, "at": jan_start.timestamp()}),
            ("v:bilibili:BVJAN2", {"site": "bilibili", "title": "1月中", "position": 500, "duration": 500, "at": jan_mid.timestamp()}),
        ]
        cn_recent = [
            {"site": "qq", "id": "qq_dec", "title": "12月尾", "url": "https://v.qq.com/x/dec.html", "position": 600, "duration": 600, "done": True, "at": dec_end.timestamp()},
            {"site": "iqiyi", "id": "iq_jan", "title": "1月爱奇艺", "url": "https://www.iqiyi.com/jan.html", "position": 700, "duration": 700, "done": True, "at": jan_start.timestamp()},
        ]
        return SimpleNamespace(
            selfhost=object(),
            clock=lambda: now_dt.timestamp(),
            pc_progress=FakePcProgress({1: pc_rows}),
            cnplat=SimpleNamespace(store=FakeStore({1: {"recent": cn_recent}})),
        )

    def test_parse_month_strict(self):
        self.assertEqual(watchstats._parse_month("2000-01"), "2000-01")
        self.assertEqual(watchstats._parse_month("2099-12"), "2099-12")
        self.assertEqual(watchstats._parse_month(" 2025-12 "), "2025-12")
        for bad in ("", None, 202512, "1999-12", "2100-01", "2025-00", "2025-13", "2025-1", "2025-12-01", "abc"):
            self.assertEqual(watchstats._parse_month(bad), "", repr(bad))

    def test_december_to_january_boundary_and_labels(self):
        now_dt = datetime(2026, 1, 15, 18, 0, 0)
        relay = self._relay_with_rows(now_dt)
        caller = SimpleNamespace(user=1, guest=False, role="admin")

        # December 2025: includes [2025-12-01 00:00:00, 2026-01-01 00:00:00)
        h_dec = FakeHandler(caller=caller, query={"month": "2025-12", "days": "7"})
        self.assertTrue(watchstats.get(h_dec, relay, "/api/stats/watch"))
        self.assertEqual(h_dec.status, 200)
        dec = h_dec.payload
        self.assertTrue(dec["ok"])
        self.assertEqual(dec["month"], "2025-12")
        self.assertEqual(dec["period_label"], "2025 年 12 月")
        self.assertEqual(dec["summary"]["total_items"], 3)
        self.assertEqual(dec["summary"]["total_seconds"], 200 + 300 + 600)
        self.assertEqual(dec["summary"]["finished_count"], 2)
        self.assertEqual(dec["summary"]["active_days"], 3)

        # January 2026: includes 2026-01-01 00:00:00 exact boundary
        h_jan = FakeHandler(caller=caller, query={"month": "2026-01"})
        watchstats.get(h_jan, relay, "/api/stats/watch")
        jan = h_jan.payload
        self.assertEqual(jan["month"], "2026-01")
        self.assertEqual(jan["period_label"], "2026 年 1 月")
        self.assertEqual(jan["summary"]["total_items"], 3)
        self.assertEqual(jan["summary"]["total_seconds"], 400 + 500 + 700)

        # Invalid month falls back to days window with month="" and no period_label
        h_bad = FakeHandler(caller=caller, query={"month": "2025-13", "days": "7"})
        watchstats.get(h_bad, relay, "/api/stats/watch")
        bad = h_bad.payload
        self.assertEqual(bad["month"], "")
        self.assertNotIn("period_label", bad)
        self.assertEqual(bad["days"], 7)
        self.assertEqual(bad["summary"]["total_items"], 1)  # only jan_mid (5d ago)


if __name__ == "__main__":
    unittest.main()
