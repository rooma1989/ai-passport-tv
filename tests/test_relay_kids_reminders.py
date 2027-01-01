"""Unit & HTTP integration tests for Kids Mode, EPG Reminders, PC Remote search, and backup categories."""

from __future__ import annotations

import http.client
import json
import stat
import sys
import tempfile
import threading
import unittest
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from server.relay import kids, pcremote, reminders, setup, web
from server.selfhost import backup
from server.tenancy.accounts import Accounts

from test_relay_web import KEY, FakeClient, FakeYouTube


class KidsStoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.now = 1_700_000_000.0
        self.day = "2026-12-31"
        self.store = kids.KidsStore(
            self.root,
            clock=lambda: self.now,
            date_fn=lambda: self.day,
        )

    def tearDown(self):
        self.tmp.cleanup()

    def _assert_no_secrets(self, payload: dict, raw_pin: str = ""):
        self.assertNotIn("pin_salt", payload)
        self.assertNotIn("pin_hash", payload)
        self.assertNotIn("pin", payload)
        if raw_pin:
            self.assertNotIn(raw_pin, json.dumps(payload, ensure_ascii=False))

    def test_defaults_and_pin_hashing_and_0600_perms(self):
        st = self.store.status("u1")
        self.assertTrue(st["ok"])
        self.assertFalse(st["enabled"])
        self.assertEqual(st["daily_limit_min"], 60)
        self.assertEqual(st["allowed_tags"], ["动画", "少儿", "纪录片", "儿童", "动漫"])
        self.assertFalse(st["has_pin"])
        self.assertEqual(st["watched_sec"], 0)
        self.assertEqual(st["watched_min"], 0)
        self.assertEqual(st["remaining_sec"], 3600)
        self.assertFalse(st["limit_reached"])
        self.assertEqual(st["date"], "2026-12-31")
        self._assert_no_secrets(st)

        data, code = self.store.configure("u1", enabled=True, new_pin="2468")
        self.assertEqual(code, 200)
        self.assertTrue(data["enabled"])
        self.assertTrue(data["has_pin"])
        self._assert_no_secrets(data, "2468")

        self.assertEqual(stat.S_IMODE(self.store.path.stat().st_mode), 0o600)
        raw_text = self.store.path.read_text(encoding="utf-8")
        self.assertNotIn("2468", raw_text)
        raw_json = json.loads(raw_text)
        entry = raw_json["users"]["u1"]
        self.assertEqual(len(entry["pin_salt"]), 32)
        self.assertEqual(len(entry["pin_hash"]), 64)

        reloaded = kids.KidsStore(self.root, clock=lambda: self.now, date_fn=lambda: self.day)
        st2 = reloaded.status("u1")
        self.assertTrue(st2["enabled"])
        self.assertTrue(st2["has_pin"])
        self._assert_no_secrets(st2, "2468")

    def test_guards_and_rate_limit_lockout(self):
        _, code = self.store.configure("u1", enabled=True, daily_limit_min=60, new_pin="1357")
        self.assertEqual(code, 200)

        # Disabling, raising limit, setting unlimited, changing tags, changing PIN all require PIN
        self.assertEqual(self.store.configure("u1", enabled=False)[1], 403)
        self.assertEqual(self.store.configure("u1", daily_limit_min=90)[1], 403)
        self.assertEqual(self.store.configure("u1", daily_limit_min=0)[1], 403)
        self.assertEqual(self.store.configure("u1", allowed_tags=["动画", "恐怖"])[1], 403)
        self.assertEqual(self.store.configure("u1", new_pin="9999")[1], 403)
        self.assertEqual(self.store.configure("u1", new_pin="")[1], 403)

        # Lowering limit or passing identical tags does not require PIN
        st, code = self.store.configure(
            "u1",
            daily_limit_min=30,
            allowed_tags=["动画", "少儿", "纪录片", "儿童", "动漫"],
        )
        self.assertEqual(code, 200)
        self.assertEqual(st["daily_limit_min"], 30)

        # 5 wrong PINs -> 6th returns 429
        for _ in range(5):
            err, code = self.store.configure("u1", enabled=False, pin="0000")
            self.assertEqual(code, 403)
            self.assertFalse(err["ok"])
        err, code = self.store.configure("u1", enabled=False, pin="1357")
        self.assertEqual(code, 429)
        self.assertFalse(err["ok"])

        # Another user is not affected
        u2, code = self.store.configure("u2", enabled=True)
        self.assertEqual(code, 200)
        self.assertTrue(u2["enabled"])

        # After 300s lockout clears
        self.now += 301
        ok, code = self.store.configure("u1", enabled=False, pin="1357")
        self.assertEqual(code, 200)
        self.assertFalse(ok["enabled"])

        # Even when disabled, changing or clearing PIN requires existing PIN
        self.assertEqual(self.store.configure("u1", new_pin="")[1], 403)
        cleared, code = self.store.configure("u1", new_pin="", pin="1357")
        self.assertEqual(code, 200)
        self.assertFalse(cleared["has_pin"])

    def test_validation_rules(self):
        for bad_limit in (1, 14, 241, -5, True, "60"):
            err, code = self.store.configure("u1", daily_limit_min=bad_limit)
            self.assertEqual(code, 400, f"limit={bad_limit!r}")
            self.assertFalse(err["ok"])

        for bad_pin in ("123", "   ", "1234567890123", 1234):
            err, code = self.store.configure("u1", new_pin=bad_pin)
            self.assertEqual(code, 400, f"pin={bad_pin!r}")
            self.assertFalse(err["ok"])

        err, code = self.store.configure("u1", allowed_tags="动画")
        self.assertEqual(code, 400)
        err, code = self.store.configure("u1", allowed_tags=["动画", 123])
        self.assertEqual(code, 400)
        err, code = self.store.configure("u1", enabled="yes")
        self.assertEqual(code, 400)

        long_tag = "长" * 30
        tags_in = [" 动画 ", "", "动画"] + [f"标签{i}" for i in range(20)] + [long_tag]
        st, code = self.store.configure("u1", allowed_tags=tags_in)
        self.assertEqual(code, 200)
        self.assertEqual(len(st["allowed_tags"]), 16)
        self.assertEqual(st["allowed_tags"][0], "动画")

        st_long, code = self.store.configure("u1", allowed_tags=[long_tag])
        self.assertEqual(code, 200)
        self.assertEqual(len(st_long["allowed_tags"][0]), 24)

    def test_heartbeat_limit_rollover_and_reset_today(self):
        # Ignored when disabled
        st = self.store.heartbeat("u1", 60)
        self.assertEqual(st["watched_sec"], 0)

        # Enable with 15 min limit and PIN
        self.store.configure("u1", enabled=True, daily_limit_min=15, new_pin="4321")

        # Clamped to 1..120
        self.assertEqual(self.store.heartbeat("u1", -10)["watched_sec"], 1)
        self.assertEqual(self.store.heartbeat("u1", 500)["watched_sec"], 121)

        for _ in range(7):
            st = self.store.heartbeat("u1", 120)
        self.assertEqual(st["watched_sec"], 961)
        self.assertEqual(st["watched_min"], 16)
        self.assertEqual(st["remaining_sec"], 0)
        self.assertTrue(st["limit_reached"])

        # Unlimited mode has remaining_sec=None and limit_reached=False
        st_unlim, code = self.store.configure("u1", daily_limit_min=0, pin="4321")
        self.assertEqual(code, 200)
        self.assertIsNone(st_unlim["remaining_sec"])
        self.assertFalse(st_unlim["limit_reached"])

        # Reset today requires PIN
        self.assertEqual(self.store.reset_today("u1", pin="0000")[1], 403)
        st_reset, code = self.store.reset_today("u1", pin="4321")
        self.assertEqual(code, 200)
        self.assertEqual(st_reset["watched_sec"], 0)

        # Accumulate again and roll over midnight
        self.store.heartbeat("u1", 100)
        self.assertEqual(self.store.status("u1")["watched_sec"], 100)
        self.day = "2027-01-01"
        st_next = self.store.status("u1")
        self.assertEqual(st_next["date"], "2027-01-01")
        self.assertEqual(st_next["watched_sec"], 0)


class ReminderStoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.now = 1_700_000_000.0
        self.store = reminders.ReminderStore(self.root, clock=lambda: self.now)

    def tearDown(self):
        self.tmp.cleanup()

    def test_add_dedup_sort_validation_and_0600(self):
        # Empty list
        self.assertEqual(self.store.list_all("u1"), {"ok": True, "items": [], "due": []})

        # Validation failures
        self.assertFalse(self.store.add("u1", channel_id="", title="A", start=self.now + 600, end=self.now + 1200)["ok"])
        self.assertFalse(self.store.add("u1", channel_id="c1", title=" ", start=self.now + 600, end=self.now + 1200)["ok"])
        self.assertFalse(self.store.add("u1", channel_id="c1", title="A", start="bad", end=self.now + 1200)["ok"])
        self.assertFalse(self.store.add("u1", channel_id="c1", title="Past", start=self.now - 1000, end=self.now - 10)["ok"])
        self.assertFalse(self.store.add("u1", channel_id="c1", title="PastFallback", start=self.now - 601, end=0)["ok"])

        # Add two out of order, verify lead_min clamp and 0600 permissions
        r2 = self.store.add("u1", channel_id="c2", channel_name="CCTV2", title="晚间节目", start=self.now + 3600, end=self.now + 7200, lead_min=99)
        r1 = self.store.add("u1", channel_id="c1", channel_name="CCTV1", title="新闻联播", start=self.now + 1200, end=self.now + 3000, lead_min=-5)
        self.assertTrue(r1["ok"] and not r1["duplicate"])
        self.assertTrue(r2["ok"] and not r2["duplicate"])
        self.assertEqual(r1["item"]["lead_min"], 0)
        self.assertEqual(r2["item"]["lead_min"], 30)
        self.assertEqual(stat.S_IMODE(self.store.path.stat().st_mode), 0o600)

        # Dedup by (channel_id, int(start))
        dup = self.store.add("u1", channel_id="c1", title="重复", start=self.now + 1200, end=self.now + 3000)
        self.assertTrue(dup["ok"])
        self.assertTrue(dup["duplicate"])
        self.assertEqual(dup["item"]["id"], r1["item"]["id"])

        # Sorted ascending by start
        all_items = self.store.list_all("u1")["items"]
        self.assertEqual([x["channel_id"] for x in all_items], ["c1", "c2"])

        # Reload preserves
        reloaded = reminders.ReminderStore(self.root, clock=lambda: self.now)
        self.assertEqual(len(reloaded.list_all("u1")["items"]), 2)

    def test_due_ack_delete_and_prune(self):
        r1 = self.store.add("u1", channel_id="c1", title="即将开播", start=self.now + 600, end=self.now + 1200, lead_min=3)["item"]
        r2 = self.store.add("u1", channel_id="c2", title="无结束时间", start=self.now + 300, end=0, lead_min=2)["item"]

        # Not due yet
        self.assertEqual(self.store.list_all("u1")["due"], [])

        # Advance to r2's lead window (start - 120 = now + 180)
        self.now += 180
        due = self.store.list_all("u1")["due"]
        self.assertEqual([x["id"] for x in due], [r2["id"]])

        # Advance into r1's window too
        self.now += 240  # +420s -> r1 starts in 180s (lead_min=3)
        due = self.store.list_all("u1")["due"]
        self.assertEqual([x["id"] for x in due], [r2["id"], r1["id"]])

        # Ack r2 -> removed from due, stays in items
        acked = self.store.ack("u1", r2["id"])
        self.assertTrue(acked["ok"])
        self.assertTrue(acked["item"]["notified"])
        self.assertEqual([x["id"] for x in self.store.list_all("u1")["due"]], [r1["id"]])
        self.assertFalse(self.store.ack("u1", "rem_missing")["ok"])

        # Advance past r2 prune threshold (start + 3600 < now) but before r1 prune (end < now - 3600)
        # r2.start = T0+300 -> pruned when now > T0+3900
        # r1.end = T0+1200 -> pruned when now > T0+4800
        self.now = 1_700_000_000.0 + 4000
        ids = [x["id"] for x in self.store.list_all("u1")["items"]]
        self.assertEqual(ids, [r1["id"]])

        # Delete r1
        self.assertTrue(self.store.delete("u1", r1["id"])["deleted"])
        self.assertFalse(self.store.delete("u1", r1["id"])["deleted"])

        # Auto-prune r3 after end + 3600
        self.store.add("u1", channel_id="c3", title="晚场", start=self.now + 100, end=self.now + 500)
        self.now += 4101
        self.assertEqual(self.store.list_all("u1")["items"], [])

    def test_max_64_reminders(self):
        for i in range(64):
            res = self.store.add("u1", channel_id="c1", title=f"P{i}", start=self.now + 1000 + i * 60, end=self.now + 1060 + i * 60)
            self.assertTrue(res["ok"])
        overflow = self.store.add("u1", channel_id="c1", title="P64", start=self.now + 10000, end=self.now + 10600)
        self.assertFalse(overflow["ok"])


class PcRemoteSearchTests(unittest.TestCase):
    def test_search_action_validation_and_delivery(self):
        self.assertIn("search", pcremote.ALLOWED_ACTIONS)
        now = 1_700_000_000.0
        bridge = pcremote.PcRemoteBridge(clock=lambda: now)
        bridge.heartbeat("u1", name="Mac", state={"playing": False})

        bad = bridge.enqueue("u1", "search", {"query": "   "})
        self.assertFalse(bad["ok"])
        self.assertEqual(bad["error"], "搜索词不能为空")

        bad2 = bridge.enqueue("u1", "search", {})
        self.assertFalse(bad2["ok"])
        self.assertEqual(bad2["error"], "搜索词不能为空")

        long_q = "  " + ("三体" * 80) + "  "
        ok = bridge.enqueue("u1", "search", {"query": long_q, "auto_play": 1, "extra": "drop-me"})
        self.assertTrue(ok["ok"])

        polled = bridge.poll("u1", after_id=0, wait_s=0.0)
        self.assertEqual(len(polled["commands"]), 1)
        cmd = polled["commands"][0]
        self.assertEqual(cmd["action"], "search")
        self.assertEqual(cmd["payload"]["query"], ("三体" * 80)[:120])
        self.assertIs(cmd["payload"]["auto_play"], True)
        self.assertNotIn("extra", cmd["payload"])


class BackupCategoryTests(unittest.TestCase):
    def test_kids_and_reminders_in_backup(self):
        self.assertIn("kids.json", backup.BASE_FILES)
        self.assertIn("reminders.json", backup.BASE_FILES)
        self.assertEqual(backup.category("kids.json"), ("kids", False))
        self.assertEqual(backup.category("reminders.json"), ("reminders", False))
        groups = dict(backup.GROUPS)
        self.assertIn("kids", groups)
        self.assertIn("reminders", groups)

        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "data"
            out = Path(td) / "out.zip"
            root.mkdir()
            accounts = Accounts(root / "tv.db")
            accounts.create_user("管理员", "admin")
            accounts.close()
            (root / "kids.json").write_text('{"version": 1, "users": {}}', encoding="utf-8")
            (root / "reminders.json").write_text('{"version": 1, "users": {}}', encoding="utf-8")
            backup.export(root, out, logins=False, version="0.5.2")
            with zipfile.ZipFile(out) as zf:
                names = set(zf.namelist())
            self.assertIn("kids.json", names)
            self.assertIn("reminders.json", names)
            info = backup.summary(backup.inspect(out), root)
            keys = {g["key"]: g for g in info["groups"]}
            self.assertIn("kids", keys)
            self.assertIn("reminders", keys)
            self.assertFalse(keys["kids"]["logins"])
            self.assertFalse(keys["reminders"]["logins"])


class KidsAndRemindersHttpTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.now = 1_700_000_000.0
        (self.root / "channels.txt").write_text("ch000 | CCTV1 | https://x/1.m3u8\n", encoding="utf-8")
        self.accounts = Accounts(self.root / "tv.db")
        self.admin = self.accounts.create_user("管理员", "admin")
        self.relay = web.Relay(
            None, FakeClient(), None, "/opt/ff", KEY,
            youtube=FakeYouTube(),
            main_channels=self.root / "channels.txt",
            accounts=self.accounts,
            devices_dir=self.root / "devices",
            log=lambda _m: None,
            clock=lambda: self.now,
            selfhost=setup.SelfHost(),
        )
        self.streams, self.manage = web.make_servers(self.relay, 0, 0)
        self.streams.server_close()
        self.port = self.manage.server_address[1]
        threading.Thread(target=self.manage.serve_forever, daemon=True).start()
        self.token = self.accounts.new_session(self.admin)
        self.cookie = f"tvs={self.token}"

    def tearDown(self):
        self.manage.shutdown()
        self.manage.server_close()
        self.accounts.close()
        self.tmp.cleanup()

    def request(self, method: str, path: str, body: dict | None = None, cookie: str | None = None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            headers = {}
            if cookie is not None:
                headers["Cookie"] = cookie
            payload = None
            if body is not None:
                payload = json.dumps(body).encode("utf-8")
                headers["Content-Type"] = "application/json"
            conn.request(method, path, body=payload, headers=headers)
            resp = conn.getresponse()
            raw = resp.read()
            return resp.status, raw
        finally:
            conn.close()

    def request_json(self, method: str, path: str, body: dict | None = None, cookie: str | None = None):
        status, raw = self.request(method, path, body=body, cookie=cookie)
        return status, (json.loads(raw) if raw else None)

    def test_unauthenticated_rejected(self):
        for method, path, body in (
            ("GET", "/api/kids/status", None),
            ("POST", "/api/kids/config", {"enabled": True}),
            ("POST", "/api/kids/heartbeat", {"delta_sec": 10}),
            ("POST", "/api/kids/reset-today", {}),
            ("GET", "/api/epg/reminders", None),
            ("POST", "/api/epg/reminders/add", {"channel_id": "c1", "title": "A", "start": self.now + 60, "end": self.now + 120}),
            ("POST", "/api/epg/reminders/delete", {"id": "rem_1"}),
            ("POST", "/api/epg/reminders/ack", {"id": "rem_1"}),
        ):
            status, _ = self.request(method, path, body=body)
            self.assertEqual(status, 404, f"{method} {path}")

    def test_kids_http_lifecycle(self):
        status, st = self.request_json("GET", "/api/kids/status", cookie=self.cookie)
        self.assertEqual(status, 200)
        self.assertFalse(st["enabled"])
        self.assertNotIn("pin_hash", st)
        self.assertNotIn("pin_salt", st)

        status, cfg = self.request_json(
            "POST", "/api/kids/config",
            {"enabled": True, "daily_limit_min": 15, "new_pin": "2580"},
            cookie=self.cookie,
        )
        self.assertEqual(status, 200)
        self.assertTrue(cfg["enabled"])
        self.assertTrue(cfg["has_pin"])
        self.assertNotIn("2580", json.dumps(cfg))

        # Heartbeat accumulates
        status, hb = self.request_json("POST", "/api/kids/heartbeat", {"delta_sec": 120}, cookie=self.cookie)
        self.assertEqual(status, 200)
        self.assertEqual(hb["watched_sec"], 120)

        # Wrong PIN on reset-today -> 403
        status, err = self.request_json("POST", "/api/kids/reset-today", {"pin": "0000"}, cookie=self.cookie)
        self.assertEqual(status, 403)
        self.assertFalse(err["ok"])

        # Right PIN on reset-today -> 200
        status, reset = self.request_json("POST", "/api/kids/reset-today", {"pin": "2580"}, cookie=self.cookie)
        self.assertEqual(status, 200)
        self.assertEqual(reset["watched_sec"], 0)

        # 5 wrong PINs trigger 429
        for _ in range(5):
            s, _ = self.request_json("POST", "/api/kids/config", {"enabled": False, "pin": "1111"}, cookie=self.cookie)
            self.assertEqual(s, 403)
        s, _ = self.request_json("POST", "/api/kids/config", {"enabled": False, "pin": "2580"}, cookie=self.cookie)
        self.assertEqual(s, 429)

    def test_reminders_http_lifecycle(self):
        # Past program rejected with 400
        status, err = self.request_json(
            "POST", "/api/epg/reminders/add",
            {"channel_id": "ch000", "title": "旧节目", "start": self.now - 1000, "end": self.now - 100},
            cookie=self.cookie,
        )
        self.assertEqual(status, 400)
        self.assertFalse(err["ok"])

        # Add valid reminder due soon
        status, added = self.request_json(
            "POST", "/api/epg/reminders/add",
            {
                "channel_id": "ch000",
                "channel_name": "CCTV1",
                "title": "动画片",
                "start": self.now + 60,
                "end": self.now + 1800,
                "lead_min": 3,
            },
            cookie=self.cookie,
        )
        self.assertEqual(status, 200)
        self.assertTrue(added["ok"])
        rem_id = added["item"]["id"]

        # List shows it in items and due
        status, listed = self.request_json("GET", "/api/epg/reminders", cookie=self.cookie)
        self.assertEqual(status, 200)
        self.assertEqual(len(listed["items"]), 1)
        self.assertEqual(len(listed["due"]), 1)

        # Ack removes from due
        status, acked = self.request_json("POST", "/api/epg/reminders/ack", {"id": rem_id}, cookie=self.cookie)
        self.assertEqual(status, 200)
        self.assertTrue(acked["item"]["notified"])
        status, listed2 = self.request_json("GET", "/api/epg/reminders", cookie=self.cookie)
        self.assertEqual(status, 200)
        self.assertEqual(listed2["due"], [])

        # Delete
        status, deleted = self.request_json("POST", "/api/epg/reminders/delete", {"id": rem_id}, cookie=self.cookie)
        self.assertEqual(status, 200)
        self.assertTrue(deleted["deleted"])

        # Missing ack / delete return 404
        self.assertEqual(self.request_json("POST", "/api/epg/reminders/ack", {"id": rem_id}, cookie=self.cookie)[0], 404)
        self.assertEqual(self.request_json("POST", "/api/epg/reminders/delete", {"id": rem_id}, cookie=self.cookie)[0], 404)

    def test_pc_remote_search_http(self):
        # Register PC online
        status, _ = self.request_json("POST", "/api/pc/state", {"name": "Mac", "state": {"playing": False}}, cookie=self.cookie)
        self.assertEqual(status, 200)

        status, res = self.request_json(
            "POST", "/api/pc/command",
            {"action": "search", "query": "流浪地球", "auto_play": True},
            cookie=self.cookie,
        )
        self.assertEqual(status, 200)
        self.assertTrue(res["ok"])

        status, polled = self.request_json("GET", "/api/pc/poll?after=0&wait=0", cookie=self.cookie)
        self.assertEqual(status, 200)
        self.assertEqual(len(polled["commands"]), 1)
        cmd = polled["commands"][0]
        self.assertEqual(cmd["action"], "search")
        self.assertEqual(cmd["payload"], {"query": "流浪地球", "auto_play": True})

    def test_kids_restriction_forget_and_allow_filter(self):
        with tempfile.TemporaryDirectory() as td:
            kstore = kids.KidsStore(Path(td), clock=lambda: 1_700_000_000.0)
            # No write when reading unconfigured user
            r0 = kstore.restriction("ghost")
            self.assertEqual(r0, {"enabled": False, "limit_reached": False, "allowed_tags": set()})
            self.assertFalse(kstore.path.exists())

            kstore.configure("u1", enabled=True, daily_limit_min=15, allowed_tags=["动画"])
            r1 = kstore.restriction("u1")
            self.assertTrue(r1["enabled"])
            self.assertFalse(r1["limit_reached"])
            self.assertEqual(r1["allowed_tags"], {"动画"})

            self.assertTrue(kids.kids_allows_item(None, {"genres": ["动画片"]}, r1["allowed_tags"]))
            self.assertFalse(kids.kids_allows_item(None, {"genres": ["恐怖"]}, r1["allowed_tags"]))

            kstore.forget("u1")
            self.assertFalse(kstore.restriction("u1")["enabled"])

            rstore = reminders.ReminderStore(Path(td), clock=lambda: 1_700_000_000.0)
            rstore.add("u1", channel_id="c1", title="T", start=1_700_000_600, end=1_700_001_200)
            rstore.forget("u1")
            self.assertEqual(rstore.list_all("u1")["items"], [])

    def test_kids_season_anime_library_playback_and_watchcal_enforcement(self):
        from server import now_playing
        from server.relay import dlna as dlna_mod, library as library_mod
        from server.tenancy import files as device_files
        from test_relay_watch import LIVE_DATA, Popen

        if self.relay.watch is not None:
            self.relay.watch.popen = Popen(data=LIVE_DATA)

        dev_id = "aaaaaaaaaaa1"
        row = self.accounts.register_device(dev_id, "xingzhi-cube-154", "s" * 43)
        self.accounts.bind(row["claim_code"], self.admin)
        self.relay.sync_devices(force=True)
        now_playing.write(
            device_files.device_files(self.root / "devices", dev_id).now,
            "ch000", True, True, now=self.now, since=self.now,
        )

        media_dir = self.root / "lib_media"
        (media_dir / "KidsShow" / "Season 1").mkdir(parents=True)
        (media_dir / "KidsShow" / "Season 1" / "S01E01.mp4").write_bytes(b"\x00" * 128)
        (media_dir / "KidsShow" / "Season 2").mkdir(parents=True)
        (media_dir / "KidsShow" / "Season 2" / "S02E01.mp4").write_bytes(b"\x00" * 128)
        (media_dir / "HorrorMovie (2023).mp4").write_bytes(b"\x00" * 128)
        (media_dir / "HorrorMovie (2023).srt").write_text("1\n00:00:01,000 --> 00:00:02,000\nBoo\n", encoding="utf-8")
        (media_dir / "VaultSecret (2022).mp4").write_bytes(b"\x00" * 128)

        lib = library_mod.Library(self.root, log=lambda _m: None, clock=lambda: self.now, background=False)
        lib.pace = False
        self.relay.library = lib
        library_mod.wired(self.relay)
        self.assertTrue(lib.add({"kind": "local", "path": str(media_dir), "name": "本地"})["ok"])

        ep_s1 = next(i for i in lib.items() if i.get("kind") == "episode" and i.get("season") == 1)
        horror = next(i for i in lib.items() if i.get("title") == "HorrorMovie")
        secret = next(i for i in lib.items() if i.get("title") == "VaultSecret")
        show_id = lib.show_key(ep_s1["show"])

        # Season-only meta match (s<show_id>-1) + anime category check
        lib.meta.put(f"s{show_id}-1", {
            "state": "matched", "id": "200001", "title": "儿童动画 第一季", "genres": ["少儿"],
        })
        lib.meta.put("m" + horror["id"], {
            "state": "matched", "id": "200002", "title": "HorrorMovie", "genres": ["恐怖"],
        })
        lib.meta.put("m" + secret["id"], {
            "state": "matched", "id": "200003", "title": "VaultSecret", "genres": ["少儿"],
        })

        self.assertTrue(kids.kids_allows_item(lib, ep_s1, {"少儿"}))
        self.assertTrue(kids.kids_allows_item(lib, {"id": show_id, "kind": "show"}, {"少儿"}))
        self.assertTrue(kids.kids_allows_item(None, {"category": "anime"}, {"动漫"}))
        self.assertTrue(kids.kids_allows_item(None, {"category": "anime"}, {"动画"}))

        # Record history for both ep_s1 and horror, plus wishes for watchcal
        self.relay.pc_progress.put(self.admin, f"lib:{ep_s1['id']}", {
            "site": "library", "bvid": ep_s1["id"], "title": ep_s1["title"], "position": 60, "duration": 600,
        })
        self.relay.pc_progress.put(self.admin, f"lib:{horror['id']}", {
            "site": "library", "bvid": horror["id"], "title": horror["title"], "position": 60, "duration": 600,
        })
        for did, title in (("200001", "儿童动画"), ("200002", "HorrorMovie"), ("200003", "VaultSecret")):
            lib.boards.wishes._users.setdefault(str(self.admin), []).append({
                "id": did, "title": title, "year": "2023", "type": "movie", "rating": 8.0,
                "subtitle": "", "img": "", "at": int(self.now), "got": int(self.now), "seen": False,
            })

        # Setup Vault, hide VaultSecret, and lock Vault
        self.assertEqual(self.request_json("POST", "/api/vault/setup", {"pin": "1234"}, cookie=self.cookie)[0], 200)
        self.assertEqual(self.request_json("POST", "/api/vault/items", {
            "action": "add", "key": f"lib:{secret['id']}", "kind": "movie", "title": "VaultSecret",
        }, cookie=self.cookie)[0], 200)
        self.assertEqual(self.request_json("POST", "/api/vault/lock", {}, cookie=self.cookie)[0], 200)

        # Vault blocks _pc_library / POST /api/watch and play_tv / POST /api/play
        st_vw, ans_vw = self.request_json("POST", "/api/watch", {"library": secret["id"], "viewer": "v001"}, cookie=self.cookie)
        self.assertEqual(st_vw, 403)
        self.assertFalse(ans_vw["ok"])
        st_vp, ans_vp = self.request_json("POST", "/api/play", {
            "target": dev_id, "item": {"kind": "library", "id": secret["id"]},
        }, cookie=self.cookie)
        self.assertEqual(st_vp, 403)
        self.assertFalse(ans_vp["ok"])

        caller_obj = web.Caller(user=self.admin, role="admin")
        self.assertFalse(self.relay._pc_library(caller_obj, "v001", secret["id"], None)["ok"])
        self.assertFalse(library_mod.play_tv(self.relay, caller_obj, self.relay.devices[0], secret["id"])["ok"])

        # Enable Kids Mode (limit NOT reached!)
        st_kc, _ = self.request_json("POST", "/api/kids/config", {
            "enabled": True, "daily_limit_min": 60, "allowed_tags": ["少儿"],
        }, cookie=self.cookie)
        self.assertEqual(st_kc, 200)

        # GET /api/library and /api/library/history filter out horror & vault items
        st_lib, lib_view = self.request_json("GET", "/api/library", cookie=self.cookie)
        self.assertEqual(st_lib, 200)
        self.assertEqual(lib_view["movies"], [])
        self.assertEqual([s["id"] for s in lib_view["shows"]], [show_id])

        st_hist, hist_view = self.request_json("GET", "/api/library/history", cookie=self.cookie)
        self.assertEqual(st_hist, 200)
        self.assertEqual([r["id"] for r in hist_view["items"]], [ep_s1["id"]])

        # Sub-endpoints block non-Kids item (details, chapters, preview, subs, file GET & HEAD)
        for ep_path in (
            f"/api/library/details/{horror['id']}",
            f"/api/library/chapters/{horror['id']}",
            f"/api/library/preview/{horror['id']}?t=5",
            f"/api/library/subs/{horror['id']}/0.vtt",
            f"/api/library/file/{horror['id']}",
        ):
            st_sub, _ = self.request("GET", ep_path, cookie=self.cookie)
            self.assertEqual(st_sub, 403, ep_path)
        self.assertEqual(self.request("HEAD", f"/api/library/file/{horror['id']}", cookie=self.cookie)[0], 403)
        self.assertEqual(self.request("GET", f"/api/library/file/{ep_s1['id']}", cookie=self.cookie)[0], 200)
        self.assertEqual(self.request("HEAD", f"/api/library/file/{ep_s1['id']}", cookie=self.cookie)[0], 200)

        # Playback endpoints block raw URL and non-Kids library item, allow Kids library item
        self.assertEqual(self.request_json("POST", "/api/watch", {"url": "https://www.bilibili.com/video/BV1xx411c7mD"}, cookie=self.cookie)[0], 403)
        self.assertEqual(self.request_json("POST", "/api/watch", {"library": horror["id"], "viewer": "v002"}, cookie=self.cookie)[0], 403)
        st_ok_w, ans_ok_w = self.request_json("POST", "/api/watch", {"library": ep_s1["id"], "viewer": "v002"}, cookie=self.cookie)
        self.assertEqual(st_ok_w, 200)
        self.assertTrue(ans_ok_w["ok"])

        self.assertEqual(self.request_json("POST", "/api/play", {
            "target": dev_id, "item": {"kind": "cast", "url": "https://www.bilibili.com/video/BV1xx411c7mD"},
        }, cookie=self.cookie)[0], 403)
        self.assertEqual(self.request_json("POST", "/api/play", {
            "target": dev_id, "item": {"kind": "library", "id": horror["id"]},
        }, cookie=self.cookie)[0], 403)
        st_ok_p, ans_ok_p = self.request_json("POST", "/api/play", {
            "target": dev_id, "item": {"kind": "library", "id": ep_s1["id"]},
        }, cookie=self.cookie)
        self.assertEqual(st_ok_p, 200)
        self.assertTrue(ans_ok_p["ok"])

        # DLNA cast blocks raw URL & non-Kids library item in Kids Mode
        if self.relay.dlna is not None:
            self.relay.dlna._devices["dlna_tv1"] = {
                "id": "dlna_tv1", "name": "TV", "location": "http://192.168.1.20:8200/desc.xml",
                "av_transport": "http://192.168.1.20:8200/ctl",
            }
            self.assertEqual(self.request_json("POST", "/api/dlna/cast", {
                "device_id": "dlna_tv1", "url": "https://cdn.example.com/a.mp4",
            }, cookie=self.cookie)[0], 403)
            self.assertEqual(self.request_json("POST", "/api/dlna/cast", {
                "device_id": "dlna_tv1", "item": {"kind": "library", "id": horror["id"]},
            }, cookie=self.cookie)[0], 403)
        else:
            dlna_mod  # unused guard

        # Watch calendar filters Vault-hidden & non-Kids wishes and library items
        st_cal, cal = self.request_json("GET", "/api/updates/calendar", cookie=self.cookie)
        self.assertEqual(st_cal, 200)
        cal_titles = [it["title"] for d in cal["days"] for it in d["items"]]
        self.assertNotIn("HorrorMovie", cal_titles)
        self.assertNotIn("VaultSecret", cal_titles)
        self.assertIn("儿童动画", cal_titles)


if __name__ == "__main__":
    unittest.main()
