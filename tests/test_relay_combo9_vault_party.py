"""Unit tests for Combo 9 backend modules: VaultStore and WatchPartyHub."""

from __future__ import annotations

import hashlib
import json
import stat
import tempfile
import unittest
from pathlib import Path

from server.relay import vault as vault_mod
from server.relay import watchparty as wp_mod


class FakeClock:
    def __init__(self, start: float = 1_700_000_000.0):
        self.now = float(start)

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += float(seconds)


class VaultStoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.state_dir = Path(self._tmp.name)
        self.clock = FakeClock()
        self.store = vault_mod.VaultStore(self.state_dir, clock=self.clock)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_unconfigured_status_and_protections(self) -> None:
        st = self.store.status("alice", "s1")
        self.assertEqual(
            st,
            {
                "configured": False,
                "unlocked": False,
                "count": 0,
                "auto_lock_min": 15,
                "biometric_enabled": False,
                "lock_in_sec": 0,
            },
        )
        self.assertFalse(self.store.is_unlocked("alice", "s1"))
        self.assertEqual(self.store.hidden_hashes("alice", "s1"), [])
        with self.assertRaises(vault_mod.VaultError) as ctx:
            self.store.list_items("alice", "s1")
        self.assertEqual(ctx.exception.status, 403)
        with self.assertRaises(vault_mod.VaultError) as ctx:
            self.store.add_item("alice", "s1", key="lib:1")
        self.assertEqual(ctx.exception.status, 403)
        with self.assertRaises(vault_mod.VaultError) as ctx:
            self.store.remove_item("alice", "s1", "lib:1")
        self.assertEqual(ctx.exception.status, 403)
        ok, _, code = self.store.enroll_biometric("alice", "s1")
        self.assertFalse(ok)
        self.assertEqual(code, 403)

    def test_uid_sanitization_prevents_path_traversal(self) -> None:
        for bad_uid in ("", "../etc/passwd", "a/b", "a\\b", "..", "alice bob", "a.b", True, None):
            with self.assertRaises(vault_mod.VaultError) as ctx:
                self.store.status(bad_uid, "s1")  # type: ignore[arg-type]
            self.assertEqual(ctx.exception.status, 400)
        st = self.store.status("user_1@home+tv-2", "s1")
        self.assertFalse(st["configured"])

    def test_setup_pin_validation_and_file_permissions(self) -> None:
        for bad_pin in ("123", "123456789", "abcd", "12a4", "١٢٣٤"):
            ok, _, code = self.store.setup("alice", "s1", pin=bad_pin)
            self.assertFalse(ok)
            self.assertEqual(code, 400)

        ok, st, code = self.store.setup("alice", "s1", pin="246810", auto_lock_min=999)
        self.assertTrue(ok)
        self.assertEqual(code, 200)
        self.assertTrue(st["configured"])
        self.assertTrue(st["unlocked"])
        self.assertEqual(st["auto_lock_min"], 120)
        self.assertEqual(st["lock_in_sec"], 120 * 60)

        vault_dir = self.state_dir / "vault"
        vault_file = vault_dir / "alice.json"
        self.assertTrue(vault_file.exists())
        self.assertEqual(stat.S_IMODE(vault_dir.stat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE(vault_file.stat().st_mode), 0o600)

        raw_text = vault_file.read_text(encoding="utf-8")
        self.assertNotIn("246810", raw_text)
        raw = json.loads(raw_text)
        self.assertIn("salt_hex", raw)
        self.assertIn("pin_hash_hex", raw)
        self.assertEqual(len(bytes.fromhex(raw["salt_hex"])), 16)

    def test_auto_lock_clamp_lower_and_expiration(self) -> None:
        ok, st, code = self.store.setup("alice", "s1", pin="1234", auto_lock_min=0)
        self.assertTrue(ok)
        self.assertEqual(code, 200)
        self.assertEqual(st["auto_lock_min"], 1)
        self.assertTrue(self.store.is_unlocked("alice", "s1"))

        self.clock.advance(59)
        self.assertTrue(self.store.is_unlocked("alice", "s1"))
        self.assertEqual(self.store.status("alice", "s1")["lock_in_sec"], 1)

        self.clock.advance(1)
        self.assertFalse(self.store.is_unlocked("alice", "s1"))
        self.assertEqual(self.store.status("alice", "s1")["lock_in_sec"], 0)

    def test_pin_change_and_disable(self) -> None:
        self.store.setup("alice", "s1", pin="1234", auto_lock_min=15)
        self.store.add_item("alice", "s1", key="lib:secret", kind="movie", title="Secret Film")

        ok, _, code = self.store.setup("alice", "s1", pin="5678", old_pin=None)
        self.assertFalse(ok)
        self.assertEqual(code, 403)

        ok, _, code = self.store.setup("alice", "s1", pin="5678", old_pin="9999")
        self.assertFalse(ok)
        self.assertEqual(code, 403)

        ok, st, code = self.store.setup("alice", "s1", pin="5678", old_pin="1234", auto_lock_min=30)
        self.assertTrue(ok)
        self.assertEqual(code, 200)
        self.assertEqual(st["auto_lock_min"], 30)
        self.assertEqual(st["count"], 1)

        self.store.lock("alice", "s1")
        ok, _, code = self.store.unlock("alice", "s1", "1234")
        self.assertFalse(ok)
        self.assertEqual(code, 403)
        ok, _, code = self.store.unlock("alice", "s1", "5678")
        self.assertTrue(ok)
        self.assertEqual(code, 200)

        # Wrong PIN cannot disable
        ok, _, code = self.store.disable("alice", "1234")
        self.assertFalse(ok)
        self.assertEqual(code, 403)
        self.assertTrue((self.state_dir / "vault" / "alice.json").exists())

        # Correct PIN disables and removes file + sessions
        ok, st, code = self.store.disable("alice", "5678")
        self.assertTrue(ok)
        self.assertEqual(code, 200)
        self.assertFalse(st["configured"])
        self.assertFalse(self.store.is_unlocked("alice", "s1"))
        self.assertFalse((self.state_dir / "vault" / "alice.json").exists())

    def test_brute_force_rate_limit_five_fails_then_429(self) -> None:
        self.store.setup("alice", "s1", pin="1234")
        self.store.lock("alice", "s1")

        for i in range(5):
            ok, _, code = self.store.unlock("alice", "s1", f"000{i}")
            self.assertFalse(ok)
            self.assertEqual(code, 403)

        # Even the right PIN is blocked inside the 5-minute window
        ok, msg, code = self.store.unlock("alice", "s1", "1234")
        self.assertFalse(ok)
        self.assertEqual(code, 429)
        self.assertEqual(msg, "尝试次数过多，请 5 分钟后再试")

        # Window expires after 300s
        self.clock.advance(300)
        ok, st, code = self.store.unlock("alice", "s1", "1234")
        self.assertTrue(ok)
        self.assertEqual(code, 200)
        self.assertTrue(st["unlocked"])

        # Successful unlock resets counter
        self.store.lock("alice", "s1")
        for i in range(4):
            ok, _, code = self.store.unlock("alice", "s1", f"999{i}")
            self.assertFalse(ok)
            self.assertEqual(code, 403)
        ok, _, code = self.store.unlock("alice", "s1", "1234")
        self.assertTrue(ok)
        self.assertEqual(code, 200)

    def test_items_hidden_hashes_and_reload_persistence(self) -> None:
        self.store.setup("alice", "s1", pin="1357")
        added = self.store.add_item(
            "alice",
            "s1",
            key="  lib:movie:42  ",
            kind="movie",
            title="Private Movie",
            cover="https://example.com/c.jpg",
        )
        self.assertEqual(added["key"], "lib:movie:42")

        # Upsert updates metadata instead of duplicating
        self.store.add_item("alice", "s1", key="lib:movie:42", kind="series", title="Updated")
        self.store.add_item("alice", "s1", key="bili:BV1xx", kind="video", title="Hidden Bili")
        items = self.store.list_items("alice", "s1")
        self.assertEqual(len(items), 2)
        self.assertEqual(items[0]["title"], "Updated")
        self.assertEqual(items[0]["kind"], "series")

        # While unlocked, hidden_hashes is empty
        self.assertEqual(self.store.hidden_hashes("alice", "s1"), [])
        # Another locked session sees hashes!
        expected = [
            hashlib.sha256(b"lib:movie:42").hexdigest(),
            hashlib.sha256(b"bili:BV1xx").hexdigest(),
        ]
        self.assertEqual(self.store.hidden_hashes("alice", "s2"), expected)

        # Simulate restart / reload
        reloaded = vault_mod.VaultStore(self.state_dir, clock=self.clock)
        self.assertFalse(reloaded.is_unlocked("alice", "s1"))
        self.assertEqual(reloaded.status("alice", "s1")["count"], 2)
        self.assertEqual(reloaded.hidden_hashes("alice", "s1"), expected)
        with self.assertRaises(vault_mod.VaultError) as ctx:
            reloaded.list_items("alice", "s1")
        self.assertEqual(ctx.exception.status, 403)

        ok, _, code = reloaded.unlock("alice", "s1", "1357")
        self.assertTrue(ok)
        self.assertEqual(code, 200)
        self.assertTrue(reloaded.remove_item("alice", "s1", "bili:BV1xx"))
        self.assertFalse(reloaded.remove_item("alice", "s1", "bili:BV1xx"))
        self.assertEqual(len(reloaded.list_items("alice", "s1")), 1)

    def test_boss_key_global_lock(self) -> None:
        self.store.setup("alice", "s1", pin="1234")
        self.store.unlock("alice", "s2", "1234")
        self.store.setup("bob", "b1", pin="4321")
        self.assertTrue(self.store.is_unlocked("alice", "s1"))
        self.assertTrue(self.store.is_unlocked("alice", "s2"))
        self.assertTrue(self.store.is_unlocked("bob", "b1"))

        st = self.store.lock("alice", None)
        self.assertFalse(st["unlocked"])
        self.assertFalse(self.store.is_unlocked("alice", "s1"))
        self.assertFalse(self.store.is_unlocked("alice", "s2"))
        self.assertTrue(self.store.is_unlocked("bob", "b1"))

    def test_biometric_enroll_cap_unlock_and_clear(self) -> None:
        self.store.setup("alice", "s1", pin="1234")
        tokens = []
        for _ in range(5):
            ok, res, code = self.store.enroll_biometric("alice", "s1")
            self.assertTrue(ok)
            self.assertEqual(code, 200)
            self.assertTrue(res["status"]["biometric_enabled"])
            tokens.append(res["token"])

        raw_text = (self.state_dir / "vault" / "alice.json").read_text(encoding="utf-8")
        for tok in tokens:
            self.assertNotIn(tok, raw_text)

        raw = json.loads(raw_text)
        self.assertEqual(len(raw["biometric_hashes"]), 4)

        self.store.lock("alice", "s1")
        # Oldest token was evicted
        ok, _, code = self.store.unlock_with_biometric("alice", "s1", tokens[0])
        self.assertFalse(ok)
        self.assertEqual(code, 403)

        # Newest token unlocks
        ok, st, code = self.store.unlock_with_biometric("alice", "s1", tokens[-1])
        self.assertTrue(ok)
        self.assertEqual(code, 200)
        self.assertTrue(st["unlocked"])

        # Clear biometric requires unlocked session or valid PIN
        self.store.lock("alice", "s1")
        with self.assertRaises(vault_mod.VaultError) as ctx_locked:
            self.store.clear_biometric("alice", session_id="s1")
        self.assertEqual(ctx_locked.exception.status, 403)

        # Wrong PIN fails with 403 and counts toward rate limit
        with self.assertRaises(vault_mod.VaultError) as ctx_bad_pin:
            self.store.clear_biometric("alice", session_id="s1", pin="9999")
        self.assertEqual(ctx_bad_pin.exception.status, 403)

        # Valid PIN clears biometric even when session is locked, returning real sid state (unlocked=False)
        st_pin = self.store.clear_biometric("alice", session_id="s1", pin="1234")
        self.assertFalse(st_pin["biometric_enabled"])
        self.assertFalse(st_pin["unlocked"])

        # Re-enroll via unlocked session and verify clearing via unlocked session returns unlocked=True
        ok, st, code = self.store.unlock("alice", "s1", "1234")
        self.assertTrue(ok)
        self.assertEqual(code, 200)
        ok, res2, _ = self.store.enroll_biometric("alice", "s1")
        self.assertTrue(ok)
        tok2 = res2["token"]
        st_unlocked = self.store.clear_biometric("alice", session_id="s1")
        self.assertFalse(st_unlocked["biometric_enabled"])
        self.assertTrue(st_unlocked["unlocked"])
        self.store.lock("alice", "s1")
        ok, _, code = self.store.unlock_with_biometric("alice", "s1", tok2)
        self.assertFalse(ok)
        self.assertEqual(code, 403)

    def test_expand_all_hidden_all_user_forget_and_parent_show(self) -> None:
        expanded = vault_mod.expand_item_hashes("lib:m0123abcd", "  Secret  Film ")
        for cand in ("lib:m0123abcd", "0123abcd", "lib:0123abcd", "library:0123abcd", "show:0123abcd", "m0123abcd", "s0123abcd", "Secret  Film", "secret film"):
            self.assertIn(vault_mod._sha256_hex(cand), expanded)
        # Normal word starting with 'm' or 's' is NOT stripped
        movie_word = vault_mod.expand_item_hashes("matrix")
        self.assertIn(vault_mod._sha256_hex("matrix"), movie_word)
        self.assertNotIn(vault_mod._sha256_hex("atrix"), movie_word)

        self.store.setup("alice", "sa", pin="1111")
        self.store.add_item("alice", "sa", key="show:sh1234567890", kind="show", title="Hidden Show")
        self.store.setup("bob", "sb", pin="2222")
        self.store.add_item("bob", "sb", key="lib:0000111122223333", kind="movie", title="Bob Private")

        # all_user_hashes returns expanded hashes even when unlocked
        alice_all = set(self.store.all_user_hashes("alice"))
        self.assertIn(vault_mod._sha256_hex("show:sh1234567890"), alice_all)
        self.assertIn(vault_mod._sha256_hex("Hidden Show"), alice_all)

        # all_hidden_hashes excludes ONLY the unlocked user's own items (bob stays hidden!)
        hidden_for_alice = self.store.all_hidden_hashes(exclude_unlocked_for=("alice", "sa"))
        self.assertNotIn(vault_mod._sha256_hex("show:sh1234567890"), hidden_for_alice)
        self.assertIn(vault_mod._sha256_hex("lib:0000111122223333"), hidden_for_alice)

        # is_library_item_hidden resolves parent show for episode
        self.store.lock("alice", "sa")
        hidden_all = self.store.all_hidden_hashes()

        class _FakeLib:
            @staticmethod
            def show_key(name):
                return "sh1234567890" if name == "Hidden Show" else "other0000000"

            @staticmethod
            def item(iid):
                if iid == "ep00000000000001":
                    return {"id": iid, "kind": "episode", "show": "Hidden Show", "title": "第 1 集"}
                return None

        self.assertTrue(vault_mod.is_library_item_hidden(_FakeLib(), hidden_all, "ep00000000000001"))

        # forget deletes file and clears sessions
        self.store.forget("alice")
        self.assertFalse((self.state_dir / "vault" / "alice.json").exists())
        self.assertFalse(self.store.is_unlocked("alice", "sa"))

    def test_show_and_season_vault_matching_and_custom_meta_art_blocking(self) -> None:
        import base64
        import http.client
        import threading
        from server.relay import library as library_mod, setup, web
        from server.relay.state import State

        # 1x1 valid PNG
        png_1x1 = base64.b64decode(
            "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
        )
        media_dir = self.state_dir / "media_show"
        (media_dir / "SecretSeries" / "Season 1").mkdir(parents=True)
        (media_dir / "SecretSeries" / "Season 1" / "S01E01.mp4").write_bytes(b"\x00" * 64)
        (media_dir / "SecretSeries" / "Season 2").mkdir(parents=True)
        (media_dir / "SecretSeries" / "Season 2" / "S02E01.mp4").write_bytes(b"\x00" * 64)

        # Non-tenant selfhost relay to also verify "default" UID vault integration
        st_obj = State(self.state_dir / "relay-state.json")
        relay = web.Relay(
            st_obj, None, self.state_dir / "ch.txt", "/opt/ff", "test-vault-key-1234567890",
            log=lambda _m: None, clock=self.clock, selfhost=setup.SelfHost(),
        )
        lib = library_mod.Library(self.state_dir, log=lambda _m: None, clock=self.clock, background=False)
        lib.pace = False
        relay.library = lib
        library_mod.wired(relay)
        self.assertTrue(lib.add({"kind": "local", "path": str(media_dir), "name": "剧集"})["ok"])

        ep1 = next(i for i in lib.items() if i.get("season") == 1)
        show_id = lib.show_key(ep1["show"])
        lib.art_dir.mkdir(parents=True, exist_ok=True)
        (lib.art_dir / "douban-999111.png").write_bytes(png_1x1)
        lib.meta.put(f"s{show_id}-1", {
            "state": "matched", "id": "999111", "title": "绝密档案 第一季", "poster": "douban-999111.png",
        })
        code, art_res = lib.set_custom_art({
            "key": f"s{show_id}", "slot": "poster", "data": base64.b64encode(png_1x1).decode("ascii"),
        })
        self.assertEqual(code, 200)
        custom_url = "/" + art_res["url"]

        # Hide ONLY by episode ID -> s<show_id>, s<show_id>-1, and show:<show_id> must all match hidden_hashes!
        ep_hidden = vault_mod.expand_item_hashes(f"lib:{ep1['id']}")
        self.assertTrue(vault_mod.is_library_item_hidden(lib, ep_hidden, f"s{show_id}"))
        self.assertTrue(vault_mod.is_library_item_hidden(lib, ep_hidden, f"s{show_id}-1"))
        self.assertTrue(vault_mod.is_library_item_hidden(lib, ep_hidden, f"show:{show_id}"))

        # Hide ONLY by matched season Douban title -> s<show_id> and s<show_id>-1 must match!
        title_hidden = vault_mod.expand_item_hashes("", "绝密档案 第一季")
        self.assertTrue(vault_mod.is_library_item_hidden(lib, title_hidden, f"s{show_id}"))
        self.assertTrue(vault_mod.is_library_item_hidden(lib, title_hidden, f"s{show_id}-1"))

        streams, manage = web.make_servers(relay, 0, 0)
        streams.server_close()
        port = manage.server_address[1]
        threading.Thread(target=manage.serve_forever, daemon=True).start()
        try:
            def _call(method: str, path: str, body: dict | None = None):
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                try:
                    hdrs = {"X-Key": "test-vault-key-1234567890"}
                    payload = None
                    if body is not None:
                        payload = json.dumps(body).encode("utf-8")
                        hdrs["Content-Type"] = "application/json"
                    conn.request(method, path, body=payload, headers=hdrs)
                    resp = conn.getresponse()
                    raw = resp.read()
                    return resp.status, raw
                finally:
                    conn.close()

            self.assertEqual(_call("POST", "/api/vault/setup", {"pin": "1234"})[0], 200)
            self.assertEqual(_call("POST", "/api/vault/items", {
                "action": "add", "key": f"show:{show_id}", "kind": "show", "title": "SecretSeries",
            })[0], 200)
            # While unlocked, meta-art and custom-art are accessible (200)
            self.assertEqual(_call("GET", f"/api/library/meta-art/s{show_id}-1")[0], 200)
            self.assertEqual(_call("GET", custom_url)[0], 200)

            # Once locked (under non-tenant "default" UID!), both return 404!
            self.assertEqual(_call("POST", "/api/vault/lock", {})[0], 200)
            self.assertEqual(_call("GET", f"/api/library/meta-art/s{show_id}-1")[0], 404)
            self.assertEqual(_call("GET", custom_url)[0], 404)
        finally:
            manage.shutdown()
            manage.server_close()


class WatchPartyHubTests(unittest.TestCase):
    def setUp(self) -> None:
        self.clock = FakeClock()
        self.hub = wp_mod.WatchPartyHub(clock=self.clock)

    def test_create_join_leave_and_host_handoff(self) -> None:
        created = self.hub.create_room(
            1,
            "Host",
            item={
                "key": "lib:1",
                "kind": "movie",
                "title": "Dune",
                "cover": "https://example.com/dune.jpg",
                "url": "https://example.com/stream.m3u8",
                "ep": "1",
                "duration": 7200,
                "extra_ignored": "nope",
            },
        )
        self.assertTrue(created["ok"])
        self.assertTrue(created["is_host"])
        code = created["code"]
        self.assertEqual(len(code), 6)
        for ch in code:
            self.assertIn(ch, "ABCDEFGHJKLMNPQRSTUVWXYZ23456789")
            self.assertNotIn(ch, "0O1I")
        self.assertNotIn("extra_ignored", created["room"]["state"]["item"])
        host_id = created["member_id"]

        # Case-insensitive join
        ok, joined, status = self.hub.join_room(code.lower(), 2, "Guest")
        self.assertTrue(ok)
        self.assertEqual(status, 200)
        self.assertFalse(joined["is_host"])
        guest_id = joined["member_id"]

        # Host leaves -> guest becomes host
        left = self.hub.leave_room(code, host_id)
        self.assertTrue(left["ok"])
        self.assertFalse(left["deleted"])
        self.assertEqual(left["host_id"], guest_id)

        ok, polled, status = self.hub.poll(code, guest_id)
        self.assertTrue(ok)
        self.assertEqual(status, 200)
        self.assertTrue(polled["is_host"])

        # Guest leaves -> room deleted
        left2 = self.hub.leave_room(code, guest_id)
        self.assertTrue(left2["ok"])
        self.assertTrue(left2["deleted"])

        ok, _, status = self.hub.join_room(code, 3, "Late")
        self.assertFalse(ok)
        self.assertEqual(status, 404)

    def test_sync_permissions_seq_and_clamping(self) -> None:
        created = self.hub.create_room(1, "Host")
        code = created["code"]
        host_id = created["member_id"]
        _, joined, _ = self.hub.join_room(code, 2, "Guest")
        guest_id = joined["member_id"]

        # Non-host denied
        ok, _, status = self.hub.sync_state(code, guest_id, position=10, paused=False, rate=1.5)
        self.assertFalse(ok)
        self.assertEqual(status, 403)

        # Host clamps rate & position and increments seq
        ok, synced, status = self.hub.sync_state(
            code,
            host_id,
            position=-25.5,
            paused=False,
            rate=10.0,
            item={"key": "lib:2", "title": "Next", "duration": -5},
        )
        self.assertTrue(ok)
        self.assertEqual(status, 200)
        self.assertEqual(synced["seq"], 1)
        self.assertEqual(synced["state"]["position"], 0.0)
        self.assertEqual(synced["state"]["rate"], 3.0)
        self.assertFalse(synced["state"]["paused"])
        self.assertEqual(synced["state"]["item"]["duration"], 0.0)

        ok, synced2, status = self.hub.sync_state(code, host_id, position=42.2, paused=True, rate=0.1)
        self.assertTrue(ok)
        self.assertEqual(status, 200)
        self.assertEqual(synced2["seq"], 2)
        self.assertEqual(synced2["state"]["rate"], 0.5)
        self.assertEqual(synced2["state"]["item"]["key"], "lib:2")

    def test_chat_truncation_incremental_poll_ring_and_rate_limit(self) -> None:
        created = self.hub.create_room(1, "Host")
        code = created["code"]
        host_id = created["member_id"]
        _, joined, _ = self.hub.join_room(code, 2, "Guest")
        guest_id = joined["member_id"]

        ok, res, status = self.hub.send_chat(code, host_id, "x" * 200, emoji="😀" * 12)
        self.assertTrue(ok)
        self.assertEqual(status, 200)
        self.assertEqual(len(res["message"]["text"]), 120)
        self.assertEqual(len(res["message"]["emoji"]), 8)
        first_id = res["message"]["id"]

        ok, res2, status = self.hub.send_chat(code, guest_id, "hi")
        self.assertTrue(ok)
        self.assertEqual(status, 200)

        # Incremental poll returns only id > after_msg
        ok, polled, status = self.hub.poll(code, guest_id, after_seq=0, after_msg=first_id)
        self.assertTrue(ok)
        self.assertEqual(status, 200)
        self.assertEqual([m["text"] for m in polled["messages"]], ["hi"])

        # Rate limit: host already sent 1, can send 7 more in 10s, 9th fails 429
        for i in range(7):
            ok, _, status = self.hub.send_chat(code, host_id, f"m{i}")
            self.assertTrue(ok)
            self.assertEqual(status, 200)
        ok, _, status = self.hub.send_chat(code, host_id, "too fast")
        self.assertFalse(ok)
        self.assertEqual(status, 429)

        # Ring buffer holds max 100 messages
        for batch in range(15):
            self.clock.advance(10.1)
            for i in range(8):
                ok, _, status = self.hub.send_chat(code, host_id, f"b{batch}-{i}")
                self.assertTrue(ok)
                self.assertEqual(status, 200)
        ok, polled_all, _ = self.hub.poll(code, host_id, after_msg=0)
        self.assertTrue(ok)
        self.assertEqual(len(polled_all["messages"]), 100)

    def test_room_capacity_member_capacity_and_timeout_handoff(self) -> None:
        codes = []
        for i in range(16):
            res = self.hub.create_room(i, f"U{i}")
            self.assertTrue(res["ok"])
            codes.append(res["code"])
        capped = self.hub.create_room(99, "Overflow")
        self.assertFalse(capped["ok"])
        self.assertEqual(capped["status"], 429)

        # Fill room 0 to 12 members (1 host + 11 guests)
        code = codes[0]
        guests = []
        for i in range(11):
            ok, joined, status = self.hub.join_room(code, 100 + i, f"G{i}")
            self.assertTrue(ok)
            self.assertEqual(status, 200)
            guests.append(joined["member_id"])
        ok, _, status = self.hub.join_room(code, 999, "Extra")
        self.assertFalse(ok)
        self.assertEqual(status, 429)

        # Guest 0 polls before 45s; host & other rooms go silent and time out
        self.clock.advance(30)
        ok, _, _ = self.hub.poll(code, guests[0])
        self.assertTrue(ok)
        self.clock.advance(16)  # 46s since creation, 16s since guest 0 polled
        ok, polled, status = self.hub.poll(code, guests[0])
        self.assertTrue(ok)
        self.assertEqual(status, 200)
        self.assertTrue(polled["is_host"])
        self.assertEqual(len(polled["members"]), 1)

        # All other rooms were pruned due to member timeout
        ok, _, status = self.hub.join_room(codes[1], 1, "Check")
        self.assertFalse(ok)
        self.assertEqual(status, 404)


if __name__ == "__main__":
    unittest.main()
