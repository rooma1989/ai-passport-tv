"""Unit and HTTP integration tests for Phone -> PC remote control (`server/relay/pcremote.py` & `web.py`)."""

from __future__ import annotations

import sys
import threading
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from server.relay import pcremote
from test_selfhost_relay import RelayHarness


class PcRemoteBridgeTests(unittest.TestCase):
    def test_heartbeat_stale_and_isolation(self):
        now = [1000.0]
        bridge = pcremote.PcRemoteBridge(clock=lambda: now[0])

        self.assertFalse(bridge.status("1")["online"])
        off = bridge.enqueue("1", "play", {"item": {"kind": "channel", "channel": "cctv1"}})
        self.assertFalse(off["ok"])
        self.assertEqual(off["reason"], "offline")

        snap = bridge.heartbeat("1", name="Mac · 小鼠电视", state={
            "playing": True, "paused": False, "mode": "live",
            "channel": "cctv1", "n": 1, "name": "CCTV1", "title": "CCTV1 · 新闻联播",
            "volume": 80, "muted": False,
        })
        self.assertTrue(snap["online"])
        self.assertEqual(snap["name"], "Mac · 小鼠电视")
        self.assertTrue(snap["state"]["playing"])
        self.assertEqual(snap["state"]["volume"], 80)

        # Other user cannot see or control user "1".
        self.assertFalse(bridge.status("2")["online"])
        self.assertFalse(bridge.enqueue("2", "pause")["ok"])

        # Invalid action rejected.
        bad = bridge.enqueue("1", "rm_rf")
        self.assertFalse(bad["ok"])

        # Extended controls: fullscreen, big, pip, pin, open_cn, mute, rate and sanitized state fields.
        for action, payload in (
            ("fullscreen", {"on": True}),
            ("big", {"on": True}),
            ("pip", {"on": True}),
            ("pin", {"on": True}),
            ("open_cn", {"site": "youku", "url": "https://v.youku.com/v_show/id_X1.html", "title": "测试剧"}),
            ("mute", {"muted": True}),
            ("rate", {"rate": 1.5}),
        ):
            res = bridge.enqueue("1", action, payload)
            self.assertTrue(res["ok"], f"{action} should be accepted")

        snap_ext = bridge.heartbeat("1", name="Mac · 小鼠电视", state={
            "playing": True, "fullscreen": True, "big": True, "cn": True,
            "site": "youku", "pip": True, "pinned": True, "muted": True, "rate": 1.5,
        })
        self.assertTrue(snap_ext["state"]["fullscreen"])
        self.assertTrue(snap_ext["state"]["big"])
        self.assertTrue(snap_ext["state"]["cn"])
        self.assertEqual(snap_ext["state"]["site"], "youku")
        self.assertTrue(snap_ext["state"]["pip"])
        self.assertTrue(snap_ext["state"]["pinned"])
        self.assertTrue(snap_ext["state"]["muted"])
        self.assertEqual(snap_ext["state"]["rate"], 1.5)

        snap_bad_site = bridge.heartbeat("1", state={"playing": True, "cn": True, "site": "evil"})
        self.assertEqual(snap_bad_site["state"]["site"], "")

        snap_clamped = bridge.heartbeat("1", state={"playing": True, "rate": 99})
        self.assertEqual(snap_clamped["state"]["rate"], 3.0)
        snap_fallback = bridge.heartbeat("1", state={"playing": True, "rate": -1})
        self.assertEqual(snap_fallback["state"]["rate"], 1.0)

        # Becomes stale after STALE_S.
        now[0] += pcremote.STALE_S + 0.5
        st_stale = bridge.status("1")
        self.assertFalse(st_stale["online"])
        self.assertFalse(st_stale["state"]["playing"])

    def test_multi_client_isolation(self):
        bridge = pcremote.PcRemoteBridge()
        bridge.heartbeat("1", name="Mac · 小鼠电视", state={"playing": False}, client_id="pc", kind="pc")
        bridge.heartbeat("1", name="iPhone", state={"playing": False}, client_id="p1", kind="phone")
        bridge.heartbeat("1", name="iPhone · 微信", state={"playing": True, "title": "CCTV1"}, client_id="p2", kind="phone")

        st = bridge.status("1")
        # Phones never overwrite the primary PC top-level state.
        self.assertTrue(st["online"])
        self.assertEqual(st["name"], "Mac · 小鼠电视")
        self.assertFalse(st["state"]["playing"])
        self.assertEqual(len(st["clients"]), 3)
        self.assertEqual(st["clients"][0]["id"], "pc")

        # Enqueue targeting phone p1 only delivers to p1, not pc or p2.
        res_p1 = bridge.enqueue("1", "play", {"item": {"kind": "channel", "channel": "cctv5"}}, client_id="p1")
        self.assertTrue(res_p1["ok"])
        self.assertEqual(len(bridge.poll("1", after_id=0, wait_s=0.0, client_id="pc")["commands"]), 0)
        self.assertEqual(len(bridge.poll("1", after_id=0, wait_s=0.0, client_id="p2")["commands"]), 0)
        cmds_p1 = bridge.poll("1", after_id=0, wait_s=0.0, client_id="p1")["commands"]
        self.assertEqual(len(cmds_p1), 1)
        self.assertEqual(cmds_p1[0]["action"], "play")

        # Enqueue without client_id targets primary PC.
        res_pc = bridge.enqueue("1", "fullscreen", {"on": True})
        self.assertTrue(res_pc["ok"])
        cmds_pc = bridge.poll("1", after_id=0, wait_s=0.0, client_id="pc")["commands"]
        self.assertEqual(len(cmds_pc), 1)
        self.assertEqual(cmds_pc[0]["action"], "fullscreen")

    def test_poll_wakes_on_enqueue(self):
        bridge = pcremote.PcRemoteBridge()
        bridge.heartbeat("1", name="Mac", state={"playing": False})

        result: list[dict] = []

        def waiter():
            result.append(bridge.poll("1", after_id=0, wait_s=5.0, name="Mac"))

        t = threading.Thread(target=waiter, daemon=True)
        t.start()
        time.sleep(0.05)
        queued = bridge.enqueue("1", "play", {"item": {"kind": "channel", "channel": "cctv5"}, "label": "CCTV5"})
        self.assertTrue(queued["ok"])
        t.join(timeout=2.0)
        self.assertFalse(t.is_alive())
        self.assertEqual(len(result), 1)
        self.assertTrue(result[0]["ok"])
        self.assertEqual(len(result[0]["commands"]), 1)
        self.assertEqual(result[0]["commands"][0]["action"], "play")
        self.assertEqual(result[0]["commands"][0]["payload"]["label"], "CCTV5")

    def test_queue_actions_and_sanitization(self):
        bridge = pcremote.PcRemoteBridge()
        bridge.heartbeat("1", name="Mac", state={"playing": False})

        # queue_add and queue_play are accepted and enqueued cleanly.
        add_res = bridge.enqueue("1", "queue_add", {"item": {"kind": "channel", "channel": "cctv1"}, "label": "CCTV1"})
        play_res = bridge.enqueue("1", "queue_play", {"index": 2})
        self.assertTrue(add_res["ok"])
        self.assertTrue(play_res["ok"])
        cmds = bridge.poll("1", after_id=0, wait_s=0.0)["commands"]
        self.assertEqual([c["action"] for c in cmds], ["queue_add", "queue_play"])
        self.assertEqual(cmds[0]["payload"]["label"], "CCTV1")
        self.assertEqual(cmds[1]["payload"]["index"], 2)

        # Queue defaults to [] when absent or invalid.
        self.assertEqual(bridge.heartbeat("1", state={"playing": False})["state"]["queue"], [])
        self.assertEqual(bridge.heartbeat("1", state={"playing": False, "queue": "bad"})["state"]["queue"], [])
        self.assertEqual(pcremote._sanitize_state("not-a-dict", 1.0)["queue"], [])

        # Valid items preserved, malformed items skipped, strings truncated, index clamped.
        long_title = "T" * 150
        long_sub = "S" * 100
        snap = bridge.heartbeat("1", state={
            "playing": True,
            "queue": [
                "bad",
                None,
                {"title": f"  {long_title}  ", "subtitle": long_sub, "index": 0, "active": 1},
                42,
                {"title": "Second", "subtitle": "Ep 2", "index": -3, "active": False},
                {"title": 123, "subtitle": None, "index": "bad", "active": ""},
            ],
        })
        self.assertEqual(snap["state"]["queue"], [
            {"title": "T" * 120, "subtitle": "S" * 80, "index": 0, "active": True},
            {"title": "Second", "subtitle": "Ep 2", "index": 0, "active": False},
            {"title": "", "subtitle": "", "index": 0, "active": False},
        ])

        # Capped at 15 items (even with malformed items interspersed).
        many = ["skip"] + [{"title": f"Item {i}", "subtitle": "", "index": i, "active": i == 0} for i in range(20)]
        snap_cap = bridge.heartbeat("1", state={"playing": True, "queue": many})
        self.assertEqual(len(snap_cap["state"]["queue"]), 15)
        self.assertEqual(snap_cap["state"]["queue"][0]["title"], "Item 0")
        self.assertEqual(snap_cap["state"]["queue"][-1]["title"], "Item 14")

        # key and library fields are preserved in sanitized state
        snap_keys = bridge.heartbeat("1", state={
            "playing": True,
            "key": "lib:0123456789abcdef",
            "library": "0123456789abcdef",
        })
        self.assertEqual(snap_keys["state"]["key"], "lib:0123456789abcdef")
        self.assertEqual(snap_keys["state"]["library"], "0123456789abcdef")


class PcRemoteHttpTests(RelayHarness):
    def setUp(self):
        super().setUp()
        _, response, _ = self.setup_admin()
        self.admin_cookie = (response.getheader("Set-Cookie") or "").split(";")[0]
        if self.relay.watch is None:
            self.relay.watch = object()

    def test_state_heartbeat_command_and_poll_roundtrip(self):
        headers = {"Cookie": self.admin_cookie}

        # Initially PC is listed in /api/state as offline.
        st_code, _, state0 = self.request("GET", "/tv/api/state", headers=headers)
        self.assertEqual(st_code, 200)
        self.assertIn("pc", state0)
        self.assertFalse(state0["pc"]["online"])

        # PC posts heartbeat + playback snapshot.
        hb_code, _, hb = self.request("POST", "/tv/api/pc/state", {
            "name": "Mac · 小鼠电视",
            "state": {
                "playing": True, "paused": False, "mode": "video",
                "channel": "sr01", "name": "良医", "title": "良医 第 1 集",
                "position": 42.5, "duration": 2400.0, "seekable": True,
                "volume": 65, "episode": 1, "total": 18,
            },
        }, headers=headers)
        self.assertEqual(hb_code, 200)
        self.assertTrue(hb["ok"])

        st_code, _, state1 = self.request("GET", "/tv/api/state", headers=headers)
        self.assertEqual(st_code, 200)
        self.assertTrue(state1["pc"]["online"])
        self.assertEqual(state1["pc"]["name"], "Mac · 小鼠电视")
        self.assertEqual(state1["pc"]["state"]["volume"], 65)
        self.assertTrue(state1["pc"]["state"]["seekable"])

        # Phone sends play command.
        cmd_code, _, cmd_ans = self.request("POST", "/tv/api/pc/command", {
            "action": "play",
            "item": {"kind": "channel", "channel": "cctv1"},
            "label": "CCTV1",
        }, headers=headers)
        self.assertEqual(cmd_code, 200)
        self.assertTrue(cmd_ans["ok"])

        # PC polls and receives command immediately.
        poll_code, _, poll_ans = self.request("GET", "/tv/api/pc/poll?after=0&wait=0", headers=headers)
        self.assertEqual(poll_code, 200)
        self.assertTrue(poll_ans["ok"])
        self.assertEqual(len(poll_ans["commands"]), 1)
        self.assertEqual(poll_ans["commands"][0]["action"], "play")

    def test_guest_cannot_access_pc_remote_routes(self):
        row = self.accounts.register_device("001122334455", "xingzhi", "secret")
        self.accounts.bind(row["claim_code"], self.accounts.admin_id())
        guest_cookie = "tvs=" + self.accounts.new_session(None, "guest", device_id="001122334455")
        headers = {"Cookie": guest_cookie}

        st_code, _, state = self.request("GET", "/tv/api/state", headers=headers)
        self.assertEqual(st_code, 200)
        self.assertNotIn("pc", state)

        poll_code, _, _ = self.request("GET", "/tv/api/pc/poll?after=0&wait=0", headers=headers)
        self.assertEqual(poll_code, 404)

        cmd_code, _, _ = self.request("POST", "/tv/api/pc/command", {"action": "pause"}, headers=headers)
        self.assertEqual(cmd_code, 404)

    def test_multi_client_http_and_phone_link_dismiss(self):
        headers = {"Cookie": self.admin_cookie}
        self.request("POST", "/tv/api/pc/state", {
            "client": "pc", "kind": "pc", "name": "Mac · 小鼠电视", "state": {"playing": False},
        }, headers=headers)
        self.request("POST", "/tv/api/pc/state", {
            "client": "c_phone1", "kind": "phone", "name": "iPhone", "state": {"playing": False},
        }, headers=headers)

        _, _, st = self.request("GET", "/tv/api/state", headers=headers)
        self.assertEqual(st["pc"]["name"], "Mac · 小鼠电视")
        ids = [c["id"] for c in st["pc"]["clients"]]
        self.assertIn("pc", ids)
        self.assertIn("c_phone1", ids)

        # Target phone explicitly via HTTP POST /api/pc/command.
        code, _, res = self.request("POST", "/tv/api/pc/command", {
            "client": "c_phone1",
            "action": "play",
            "item": {"kind": "channel", "channel": "cctv1"},
        }, headers=headers)
        self.assertEqual((code, res["ok"]), (200, True))
        _, _, pc_poll = self.request("GET", "/tv/api/pc/poll?after=0&wait=0&client=pc&kind=pc", headers=headers)
        self.assertEqual(pc_poll["commands"], [])
        _, _, p_poll = self.request("GET", "/tv/api/pc/poll?after=0&wait=0&client=c_phone1&kind=phone", headers=headers)
        self.assertEqual(len(p_poll["commands"]), 1)

        # Create phone link and dismiss from already signed-in member: no extra session created.
        sessions_before = len(self.accounts.session_list(self.accounts.admin_id()))
        _, _, link_res = self.request("POST", "/tv/api/phone-link", headers=headers)
        self.assertTrue(link_res["ok"])
        token = link_res["link"].rsplit("/", 1)[-1]
        d_code, _, d_res = self.request("POST", "/tv/api/phone-link/dismiss", {"token": token}, headers=headers)
        self.assertEqual((d_code, d_res["ok"]), (200, True))
        sessions_after = len(self.accounts.session_list(self.accounts.admin_id()))
        self.assertEqual(sessions_after, sessions_before)
        _, _, p_stat = self.request("GET", "/tv/api/phone-link/status?poll=" + link_res["poll"], headers=headers)
        self.assertEqual(p_stat["state"], "used")


if __name__ == "__main__":
    unittest.main()
