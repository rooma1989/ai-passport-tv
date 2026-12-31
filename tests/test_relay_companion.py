"""Unit & HTTP integration tests for Combo 9 CompanionStore, manifest shortcuts, and Relay routes."""

from __future__ import annotations

import http.client
import json
import stat
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from server import now_playing
from server.relay import companion, setup, web
from server.tenancy.accounts import Accounts

from test_relay_web import KEY, FakeClient, FakeYouTube


class CompanionStoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.now = 1_700_000_000.0
        self.store = companion.CompanionStore(self.root, clock=lambda: self.now)

    def tearDown(self):
        self.tmp.cleanup()

    def test_defaults_and_mode_persistence_0600(self):
        st = self.store.state("u1")
        self.assertTrue(st["ok"])
        self.assertEqual(st["mode"], "off")
        self.assertTrue(st["mirror"]["sync_pet"])
        self.assertFalse(st["mirror"]["sync_audio_only"])
        self.assertEqual(st["pomodoro"]["work_min"], 25)
        self.assertEqual(st["pomodoro"]["break_min"], 5)
        self.assertEqual(st["pomodoro"]["noise"], "off")
        self.assertTrue(st["pomodoro"]["auto_mute_tv"])
        self.assertEqual(st["photoframe"]["interval_sec"], 20)

        res = self.store.set_mode(
            "u1",
            mode="mirror",
            sync_pet=False,
            sync_audio_only=True,
            now_playing={"title": "三体 EP1", "position": 42.5, "duration": 2400.0, "paused": False},
        )
        self.assertTrue(res["ok"])
        self.assertEqual(res["mode"], "mirror")
        self.assertFalse(res["mirror"]["sync_pet"])
        self.assertTrue(res["mirror"]["sync_audio_only"])
        self.assertEqual(res["mirror"]["now_playing"]["title"], "三体 EP1")
        self.assertGreater(res["mirror"]["now_playing"]["updated_at"], 0)

        self.assertEqual(stat.S_IMODE(self.store.path.stat().st_mode), 0o600)

        reloaded = companion.CompanionStore(self.root, clock=lambda: self.now)
        st2 = reloaded.state("u1")
        self.assertEqual(st2["mode"], "mirror")
        self.assertFalse(st2["mirror"]["sync_pet"])
        self.assertEqual(st2["mirror"]["now_playing"]["title"], "三体 EP1")

        bad = self.store.set_mode("u1", mode="invalid")
        self.assertFalse(bad["ok"])

    def test_pomodoro_lifecycle_and_auto_transition(self):
        # Config clamping
        cfg = self.store.pomodoro_action("u1", "config", work_min=2, break_min=99, noise="rain", auto_mute_tv=False)
        self.assertTrue(cfg["ok"])
        self.assertEqual(cfg["pomodoro"]["work_min"], 5)
        self.assertEqual(cfg["pomodoro"]["break_min"], 30)
        self.assertEqual(cfg["pomodoro"]["noise"], "rain")
        self.assertFalse(cfg["pomodoro"]["auto_mute_tv"])
        self.assertEqual(cfg["pomodoro"]["remaining_sec"], 300)

        bad_noise = self.store.pomodoro_action("u1", "config", noise="thunder")
        self.assertFalse(bad_noise["ok"])

        # Start and advance half way
        started = self.store.pomodoro_action("u1", "start")
        self.assertTrue(started["pomodoro"]["running"])
        self.assertEqual(started["pomodoro"]["phase"], "work")
        self.assertEqual(started["pomodoro"]["remaining_sec"], 300)

        self.now += 120
        paused = self.store.pomodoro_action("u1", "pause")
        self.assertFalse(paused["pomodoro"]["running"])
        self.assertEqual(paused["pomodoro"]["remaining_sec"], 180)

        # Resume and let work finish -> auto transition to break, completed_rounds += 1
        self.store.pomodoro_action("u1", "start")
        self.now += 200  # 20s into 30m break
        st = self.store.state("u1")
        self.assertEqual(st["pomodoro"]["phase"], "break")
        self.assertEqual(st["pomodoro"]["completed_rounds"], 1)
        self.assertEqual(st["pomodoro"]["remaining_sec"], 30 * 60 - 20)

        # Skip break -> back to work (completed_rounds stays 1)
        skipped = self.store.pomodoro_action("u1", "skip")
        self.assertEqual(skipped["pomodoro"]["phase"], "work")
        self.assertEqual(skipped["pomodoro"]["completed_rounds"], 1)

        # Skip work -> break (completed_rounds increments to 2)
        skipped2 = self.store.pomodoro_action("u1", "skip")
        self.assertEqual(skipped2["pomodoro"]["phase"], "break")
        self.assertEqual(skipped2["pomodoro"]["completed_rounds"], 2)

        # Reset -> stopped at work_min
        reset = self.store.pomodoro_action("u1", "reset")
        self.assertFalse(reset["pomodoro"]["running"])
        self.assertEqual(reset["pomodoro"]["phase"], "work")
        self.assertEqual(reset["pomodoro"]["remaining_sec"], 300)

        # Multiple elapsed transitions caught up properly
        self.store.pomodoro_action("u1", "start")
        self.now += 5 * 60 + 30 * 60 + 10
        after_full = self.store.state("u1")
        self.assertEqual(after_full["pomodoro"]["phase"], "work")
        self.assertEqual(after_full["pomodoro"]["completed_rounds"], 3)

    def test_photoframe_and_poster_ranking(self):
        cfg = self.store.photoframe_action("u1", "config", interval_sec=1, shuffle=True, index=0)
        self.assertEqual(cfg["photoframe"]["interval_sec"], 5)
        self.assertTrue(cfg["photoframe"]["shuffle"])

        cfg2 = self.store.photoframe_action("u1", "config", interval_sec=999)
        self.assertEqual(cfg2["photoframe"]["interval_sec"], 300)

        items = [
            {"id": "a", "title": "Local", "poster": "api/library/art/a"},
            {"id": "b", "title": "Douban", "poster": "api/library/art/douban-b.jpg"},
            {"id": "c", "title": "Custom", "poster": "api/library/art/custom-c.jpg"},
        ]
        st = self.store.state("u1", library_items=items)
        self.assertEqual(st["photoframe"]["total"], 3)
        self.assertEqual([i["id"] for i in st["photoframe"]["items"]], ["c", "b", "a"])
        self.assertEqual(st["photoframe"]["current"]["id"], "c")

        nxt = self.store.photoframe_action("u1", "next", total=3)
        self.assertEqual(nxt["photoframe"]["index"], 1)
        prv = self.store.photoframe_action("u1", "prev", total=3)
        self.assertEqual(prv["photoframe"]["index"], 0)
        wrap = self.store.photoframe_action("u1", "prev", total=3)
        self.assertEqual(wrap["photoframe"]["index"], 2)


class RelayCombo9HttpTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.now = time.time()
        self.accounts = Accounts(self.root / "tv.db", clock=lambda: self.now)
        self.admin = self.accounts.create_user("管理员", "admin")
        self.device_id = "aaaaaaaaaaa1"
        self.accounts.register_device(self.device_id, "xingzhi-cube-154", "s" * 43)
        self.accounts.bind(self.accounts.device(self.device_id)["claim_code"], self.admin)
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
        # Seed an online ESP32 device status file
        now_path = self.root / "devices" / self.device_id / "now-playing.json"
        now_path.parent.mkdir(parents=True, exist_ok=True)
        now_path.write_text(json.dumps({
            "at": self.now,
            "channel": "ch000",
            "since": self.now - 10,
            "switch": True,
            "device": {"volume": 50, "brightness": 0, "steps": 5, "pet": 2, "audio_only": False},
        }), encoding="utf-8")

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

    def test_manifest_has_shortcuts_and_no_start_url(self):
        status, raw = self.request("GET", "/manifest.webmanifest")
        self.assertEqual(status, 200)
        manifest = json.loads(raw)
        self.assertEqual(manifest["name"], "小鼠电视")
        self.assertEqual(manifest["scope"], "/tv/")
        self.assertNotIn("start_url", manifest)
        shortcuts = manifest.get("shortcuts")
        self.assertIsInstance(shortcuts, list)
        self.assertEqual(len(shortcuts), 4)
        self.assertEqual(
            [(s["name"], s["url"]) for s in shortcuts],
            [
                ("继续观看", "#/action/continue"),
                ("客厅 TV 模式", "#/action/tv-mode"),
                ("手机遥控", "#/remote"),
                ("私人片库", "#/lib/local"),
            ],
        )

    def test_companion_endpoints_and_auto_mute_on_pomodoro(self):
        # Unauthenticated rejected
        self.assertEqual(self.request("GET", "/api/companion/state")[0], 404)

        # Authenticated state includes online device summary
        status, st = self.request_json("GET", "/api/companion/state", cookie=self.cookie)
        self.assertEqual(status, 200)
        self.assertTrue(st["ok"])
        self.assertEqual(st["mode"], "off")
        self.assertTrue(st["device"]["online"])
        self.assertEqual(st["device"]["pet"], 2)

        # Switch to pomodoro -> triggers best-effort audio_only event on online device
        status, res = self.request_json("POST", "/api/companion/mode", {"mode": "pomodoro"}, cookie=self.cookie)
        self.assertEqual(status, 200)
        self.assertEqual(res["mode"], "pomodoro")
        events_path = self.root / "devices" / self.device_id / "relay-events.json"
        self.assertTrue(events_path.is_file())
        ev_data = json.loads(events_path.read_text(encoding="utf-8"))
        ev_lines = ev_data if isinstance(ev_data, list) else ev_data.get("events", [ev_data])
        self.assertTrue(any(e.get("action") == "audio" and e.get("value") == 1 for e in ev_lines))

        # Pomodoro start & pause
        status, p1 = self.request_json("POST", "/api/companion/pomodoro", {"action": "start", "work_min": 15}, cookie=self.cookie)
        self.assertEqual(status, 200)
        self.assertTrue(p1["pomodoro"]["running"])
        self.assertEqual(p1["pomodoro"]["work_min"], 15)

        status, p2 = self.request_json("POST", "/api/companion/pomodoro", {"action": "pause"}, cookie=self.cookie)
        self.assertEqual(status, 200)
        self.assertFalse(p2["pomodoro"]["running"])

        # Photoframe next & config
        status, f1 = self.request_json(
            "POST", "/api/companion/photoframe",
            {"action": "next", "total": 5, "interval_sec": 15},
            cookie=self.cookie,
        )
        self.assertEqual(status, 200)
        self.assertEqual(f1["photoframe"]["interval_sec"], 15)
        self.assertEqual(f1["photoframe"]["index"], 1)

    def test_vault_endpoints_if_available(self):
        if self.relay.vault is None:
            self.skipTest("server.relay.vault not present yet")
        status, st = self.request_json("GET", "/api/vault/status", cookie=self.cookie)
        self.assertEqual(status, 200)
        self.assertIn("configured", st)
        self.assertFalse(st["configured"])

        status, _ = self.request_json("POST", "/api/vault/setup", {"pin": "1234", "auto_lock_min": 10}, cookie=self.cookie)
        self.assertEqual(status, 200)

        status, added = self.request_json(
            "POST", "/api/vault/items",
            {"action": "add", "key": "lib:secret1", "kind": "library", "title": "私密电影"},
            cookie=self.cookie,
        )
        self.assertEqual(status, 200)
        self.assertTrue(added["ok"])
        self.assertEqual(added["item"]["key"], "lib:secret1")

        status, items = self.request_json("GET", "/api/vault/items", cookie=self.cookie)
        self.assertEqual(status, 200)
        self.assertTrue(items["ok"])
        self.assertEqual(len(items["items"]), 1)

        status, hashes = self.request_json("GET", "/api/vault/hidden-hashes", cookie=self.cookie)
        self.assertEqual(status, 200)
        self.assertTrue(hashes["ok"])
        self.assertEqual(hashes["hashes"], [])

        status, _ = self.request_json("POST", "/api/vault/lock", {}, cookie=self.cookie)
        self.assertEqual(status, 200)

        status, locked = self.request_json("GET", "/api/vault/items", cookie=self.cookie)
        self.assertEqual(status, 403)
        self.assertFalse(locked["ok"])

        status, hashes_locked = self.request_json("GET", "/api/vault/hidden-hashes", cookie=self.cookie)
        self.assertEqual(status, 200)
        self.assertTrue(hashes_locked["ok"])
        self.assertEqual(len(hashes_locked["hashes"]), 1)

        status, _ = self.request_json("POST", "/api/vault/unlock", {"pin": "1234"}, cookie=self.cookie)
        self.assertEqual(status, 200)

        status, removed = self.request_json(
            "POST", "/api/vault/items",
            {"action": "remove", "key": "lib:secret1"},
            cookie=self.cookie,
        )
        self.assertEqual(status, 200)
        self.assertTrue(removed["ok"])
        self.assertTrue(removed["removed"])

        status, missing = self.request_json(
            "POST", "/api/vault/items",
            {"action": "remove", "key": "lib:nope"},
            cookie=self.cookie,
        )
        self.assertEqual(status, 404)
        self.assertFalse(missing["ok"])

    def test_watchparty_endpoints_if_available(self):
        if self.relay.watchparty is None:
            self.skipTest("server.relay.watchparty not present yet")
        status, created = self.request_json(
            "POST", "/api/watchparty/create",
            {"nickname": "房主", "item": {"title": "电影", "key": "lib:1"}},
            cookie=self.cookie,
        )
        self.assertEqual(status, 200)
        self.assertTrue(created["ok"])
        code = created["code"]
        member_id = created["member_id"]

        status, synced = self.request_json(
            "POST", "/api/watchparty/sync",
            {"code": code, "member_id": member_id, "position": 33.5, "paused": False, "rate": 1.0},
            cookie=self.cookie,
        )
        self.assertEqual(status, 200)
        self.assertTrue(synced["ok"])

        status, chat = self.request_json(
            "POST", "/api/watchparty/chat",
            {"code": code, "member_id": member_id, "text": "开始啦", "emoji": "🍿"},
            cookie=self.cookie,
        )
        self.assertEqual(status, 200)
        self.assertTrue(chat["ok"])

        status, polled = self.request_json(
            "GET", f"/api/watchparty/poll?code={code}&member_id={member_id}&after_seq=0&after_msg=0",
            cookie=self.cookie,
        )
        self.assertEqual(status, 200)
        self.assertTrue(polled["ok"])


if __name__ == "__main__":
    unittest.main()
