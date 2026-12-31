"""Unit & HTTP tests for Milestone 7 (#26 subtools, #27 handoff)."""

from __future__ import annotations

import hashlib
import http.client
import json
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from server.relay import setup, subtools, web
from server.tenancy.accounts import Accounts

from test_relay_web import KEY, FakeClient, FakeYouTube


class SubtoolsUnitTests(unittest.TestCase):
    def test_t2s_table_size_and_required_mappings(self) -> None:
        src, dst = subtools._T2S_FROM_TO
        self.assertEqual(len(src), len(dst))
        self.assertGreaterEqual(len(src), 400)
        self.assertEqual(len(set(src)), len(src))

        self.assertEqual(
            subtools.t2s("這個電影的時間真的太精彩了，讓我們開始觀看吧！"),
            "这个电影的时间真的太精彩了，让我们开始观看吧！",
        )

        pairs = [
            ("臺灣", "台湾"),
            ("香港", "香港"),
            ("歡迎", "欢迎"),
            ("導演", "导演"),
            ("演員", "演员"),
            ("畫面", "画面"),
            ("聲音", "声音"),
            ("字幕", "字幕"),
            ("問題", "问题"),
            ("發現", "发现"),
            ("實際", "实际"),
            ("電腦", "电脑"),
            ("網絡", "网络"),
            ("應該", "应该"),
            ("這裡", "这里"),
            ("那裡", "那里"),
            ("怎麼", "怎么"),
            ("為什麼", "为什么"),
            ("說話", "说话"),
            ("聽見", "听见"),
            ("看見", "看见"),
            ("覺得", "觉得"),
            ("喜歡", "喜欢"),
            ("學習", "学习"),
            ("國家", "国家"),
            ("歷史", "历史"),
            ("未來", "未来"),
            ("現在", "现在"),
            ("已經", "已经"),
            ("繼續", "继续"),
            ("結束", "结束"),
            ("開始", "开始"),
            ("準備", "准备"),
            ("決定", "决定"),
            ("幫助", "帮助"),
            ("感謝", "感谢"),
            ("對不起", "对不起"),
            ("沒關係", "没关系"),
        ]
        for trad, simp in pairs:
            self.assertEqual(subtools.t2s(trad), simp, msg=f"failed for {trad}")

    def test_srt_parse_shift_clamp_and_vtt_convert(self) -> None:
        srt = (
            "\ufeff1\r\n"
            "00:00:00,500 --> 00:00:02,000\r\n"
            "歡迎觀看這個電影\r\n"
            "\r\n"
            "2\r\n"
            "00:00:03,000 --> 00:00:03,200\r\n"
            "沒關係，繼續開始\r\n"
        )
        cues = subtools.parse_cues(srt)
        self.assertEqual(len(cues), 2)
        self.assertAlmostEqual(cues[0][0], 0.5)
        self.assertAlmostEqual(cues[0][1], 2.0)

        # Negative shift clamps start to 0.0 and ensures end >= start + 0.1
        shifted = subtools.shift_cues([(0.5, 0.55, "A"), (2.0, 4.0, "B")], -1.5)
        self.assertEqual(shifted[0][0], 0.0)
        self.assertAlmostEqual(shifted[0][1], 0.1)
        self.assertAlmostEqual(shifted[1][0], 0.5)
        self.assertAlmostEqual(shifted[1][1], 2.5)

        res = subtools.transform_subtitle(
            srt,
            t2s_enabled=True,
            offset_sec=1.25,
            fmt="vtt",
            filename="../../movies/demo\\ep01.ass",
        )
        self.assertTrue(res["ok"])
        self.assertEqual(res["format"], "vtt")
        self.assertEqual(res["cue_count"], 2)
        self.assertEqual(res["filename"], "ep01.vtt")
        self.assertTrue(res["content"].startswith("WEBVTT\n\n"))
        self.assertIn("00:00:01.750 --> 00:00:03.250", res["content"])
        self.assertIn("欢迎观看这个电影", res["content"])
        self.assertIn("没关系，继续开始", res["content"])

    def test_vtt_parse_optional_hours_settings_and_note_skip(self) -> None:
        vtt = (
            "WEBVTT - Demo\n"
            "\n"
            "NOTE skip this comment\n"
            "\n"
            "STYLE\n"
            "::cue { color: white; }\n"
            "\n"
            "cue-1\n"
            "01:02.500 --> 01:05.000 align:start position:10%\n"
            "導演與演員\n"
            "\n"
            "01:02:03.000 --> 01:02:05.500 line:0\n"
            "聲音畫面\n"
        )
        cues = subtools.parse_cues(vtt)
        self.assertEqual(len(cues), 2)
        self.assertAlmostEqual(cues[0][0], 62.5)
        self.assertAlmostEqual(cues[0][1], 65.0)
        self.assertAlmostEqual(cues[1][0], 3723.0)
        self.assertAlmostEqual(cues[1][1], 3725.5)

        out = subtools.transform_subtitle(vtt, t2s_enabled=True, fmt="srt", filename="a\x00b/c:d.vtt")
        self.assertEqual(out["filename"], "c_d.srt")
        self.assertIn("00:01:02,500 --> 00:01:05,000\n导演与演员", out["content"])
        self.assertIn("01:02:03,000 --> 01:02:05,500\n声音画面", out["content"])

    def test_zero_cues_and_validation_errors(self) -> None:
        res = subtools.transform_subtitle("純文字沒有時間軸", t2s_enabled=True, fmt="srt")
        self.assertEqual(res["cue_count"], 0)
        self.assertEqual(res["content"], "纯文字没有时间轴")

        with self.assertRaises(ValueError):
            subtools.transform_subtitle("")
        with self.assertRaises(ValueError):
            subtools.transform_subtitle("   \n")
        with self.assertRaises(ValueError):
            subtools.transform_subtitle(None)  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            subtools.transform_subtitle("x" * (subtools.MAX_SUB_BYTES + 1))
        with self.assertRaises(ValueError):
            subtools.transform_subtitle("hi", offset_sec=True)  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            subtools.transform_subtitle("hi", offset_sec=60.1)
        with self.assertRaises(ValueError):
            subtools.transform_subtitle("hi", offset_sec=-60.1)
        with self.assertRaises(ValueError):
            subtools.transform_subtitle("hi", offset_sec=float("nan"))
        with self.assertRaises(ValueError):
            subtools.transform_subtitle("hi", fmt="ass")


class SubtoolsHandoffHttpTests(unittest.TestCase):
    def setUp(self) -> None:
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
        self.streams, self.manage = web.make_servers(self.relay, 0, 0)
        self.streams.server_close()
        self.port = self.manage.server_address[1]
        threading.Thread(target=self.manage.serve_forever, daemon=True).start()

        self.token = self.accounts.new_session(self.admin, kind="pc")
        self.cookie = f"tvs={self.token}"
        self.guest_token = self.accounts.new_session(None, kind="guest", device_id=self.device_id)
        self.guest_cookie = f"tvs={self.guest_token}"

    def tearDown(self) -> None:
        self.manage.shutdown()
        self.manage.server_close()
        self.accounts.close()
        self.tmp.cleanup()

    def request_json(
        self,
        method: str,
        path: str,
        body: dict | None = None,
        cookie: str | None = None,
    ):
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
            if not raw:
                return resp.status, None
            try:
                return resp.status, json.loads(raw)
            except ValueError:
                return resp.status, raw.decode("utf-8", errors="replace")
        finally:
            conn.close()

    def test_subs_transform_http_auth_validation_and_success(self) -> None:
        sample = "1\n00:00:01,000 --> 00:00:03,000\n這個電影\n"
        # Unauth & guest -> 404
        st, _ = self.request_json("POST", "/api/subs/transform", {"content": sample})
        self.assertEqual(st, 404)
        st, _ = self.request_json("POST", "/api/subs/transform", {"content": sample}, cookie=self.guest_cookie)
        self.assertEqual(st, 404)

        # Happy path
        st, data = self.request_json(
            "POST",
            "/api/subs/transform",
            {"content": sample, "t2s": True, "offset_sec": 2.0, "format": "vtt", "filename": "movie.srt"},
            cookie=self.cookie,
        )
        self.assertEqual(st, 200)
        self.assertTrue(data["ok"])
        self.assertEqual(data["filename"], "movie.vtt")
        self.assertEqual(data["cue_count"], 1)
        self.assertIn("00:00:03.000 --> 00:00:05.000", data["content"])
        self.assertIn("这个电影", data["content"])

        # Bad offset -> 400
        st, data = self.request_json(
            "POST",
            "/api/subs/transform",
            {"content": sample, "offset_sec": 999},
            cookie=self.cookie,
        )
        self.assertEqual(st, 400)
        self.assertFalse(data["ok"])

        # > 2 MB reject -> 400
        big = "a" * (subtools.MAX_SUB_BYTES + 10)
        st, data = self.request_json(
            "POST",
            "/api/subs/transform",
            {"content": big},
            cookie=self.cookie,
        )
        self.assertEqual(st, 400)
        self.assertFalse(data["ok"])

    def test_handoff_auth_and_empty(self) -> None:
        self.assertEqual(self.request_json("GET", "/api/handoff/latest")[0], 404)
        self.assertEqual(self.request_json("GET", "/api/handoff/latest", cookie=self.guest_cookie)[0], 404)

        st, data = self.request_json("GET", "/api/handoff/latest", cookie=self.cookie)
        self.assertEqual(st, 200)
        self.assertEqual(data, {"ok": True, "handoff": None})

    def test_handoff_peer_priority_self_exclusion_and_progress_fallback(self) -> None:
        uid = str(self.admin)
        # Seed unfinished progress entry
        self.relay.pc_progress.put(
            self.admin,
            "lib:movie1",
            {
                "channel": "cast",
                "site": "library",
                "title": "Normal Movie",
                "name": "Library",
                "position": 120.0,
                "duration": 3600.0,
            },
        )
        # Seed stale (>24h), too-short (<10s), and done progress entries
        self.now -= 90000
        self.relay.pc_progress.put(
            self.admin,
            "lib:stale",
            {"title": "Stale Movie", "position": 500.0, "duration": 3600.0},
        )
        self.now += 90000
        self.relay.pc_progress.put(
            self.admin,
            "lib:short",
            {"title": "Short Clip", "position": 5.0, "duration": 600.0},
        )
        self.relay.pc_progress.put(
            self.admin,
            "lib:done1",
            {"title": "Finished Movie", "position": 3590.0, "duration": 3600.0},
        )
        self.relay.pc_progress.put(
            self.admin,
            "lib:done2",
            {"title": "Marked Done", "position": 200.0, "duration": 3600.0},
        )
        self.relay.pc_progress.mark_done(self.admin, "lib:done2", "done2")

        # Heartbeat two peers: pc-1 actively playing, phone-1 idle
        self.relay.pc_remote.heartbeat(
            uid,
            name="Living Room Mac",
            client_id="pc-1",
            kind="pc",
            state={
                "playing": True,
                "title": "Peer Show",
                "subtitle": "EP 2",
                "position": 45.5,
                "duration": 1800.0,
                "channel": "sr01",
                "site": "bilibili",
            },
        )
        self.relay.pc_remote.heartbeat(
            uid,
            name="My Phone",
            client_id="phone-1",
            kind="phone",
            state={"playing": False, "title": "", "position": 0},
        )

        # From phone-1: gets pc-1 peer (priority over progress)
        st, data = self.request_json("GET", "/api/handoff/latest?client=phone-1", cookie=self.cookie)
        self.assertEqual(st, 200)
        h = data["handoff"]
        self.assertIsNotNone(h)
        self.assertEqual(h["source"], "peer")
        self.assertEqual(h["client_id"], "pc-1")
        self.assertEqual(h["device_name"], "Living Room Mac")
        self.assertEqual(h["title"], "Peer Show")
        self.assertEqual(h["subtitle"], "EP 2")
        self.assertEqual(h["position"], 45.5)
        self.assertEqual(h["channel"], "sr01")

        # From pc-1 itself: excludes self, idle phone ignored, falls back to pc_progress
        st, data = self.request_json("GET", "/api/handoff/latest?client=pc-1", cookie=self.cookie)
        self.assertEqual(st, 200)
        h = data["handoff"]
        self.assertIsNotNone(h)
        self.assertEqual(h["source"], "progress")
        self.assertEqual(h["key"], "lib:movie1")
        self.assertEqual(h["title"], "Normal Movie")
        self.assertEqual(h["position"], 120.0)

        # Peer paused with title and position > 0 still counts as active
        self.relay.pc_remote.heartbeat(
            uid,
            name="Bedroom iPad",
            client_id="ipad-1",
            kind="phone",
            state={"playing": False, "paused": True, "title": "Paused Film", "position": 88.0, "duration": 900.0},
        )
        st, data = self.request_json("GET", "/api/handoff/latest?client=pc-1", cookie=self.cookie)
        self.assertEqual(st, 200)
        self.assertEqual(data["handoff"]["source"], "peer")
        self.assertEqual(data["handoff"]["client_id"], "ipad-1")
        self.assertEqual(data["handoff"]["title"], "Paused Film")

    def test_handoff_excludes_locked_vault_items(self) -> None:
        uid = str(self.admin)
        # Setup vault, add secret item, then lock vault
        ok, _, code = self.relay.vault.setup(uid, self.token, pin="1234", auto_lock_min=15)
        self.assertTrue(ok)
        self.assertEqual(code, 200)
        self.relay.vault.add_item(uid, self.token, key="lib:secret99", kind="library", title="Secret Film")
        self.relay.vault.lock(uid)
        self.assertFalse(self.relay.vault.is_unlocked(uid, self.token))
        expected_hash = hashlib.sha256("lib:secret99".encode("utf-8")).hexdigest()
        self.assertIn(expected_hash, self.relay.vault.hidden_hashes(uid, self.token))

        # Older normal progress + newer secret progress
        self.relay.pc_progress.put(
            self.admin,
            "lib:public1",
            {"title": "Public Documentary", "position": 30.0, "duration": 1800.0},
        )
        self.now += 5
        self.relay.pc_progress.put(
            self.admin,
            "lib:secret99",
            {"title": "Secret Film", "position": 150.0, "duration": 3600.0},
        )
        # Peer playing the secret film by title (pcremote strips key)
        self.relay.pc_remote.heartbeat(
            uid,
            name="Private Mac",
            client_id="pc-secret",
            kind="pc",
            state={"playing": True, "title": "Secret Film", "position": 150.0, "duration": 3600.0},
        )

        st, data = self.request_json("GET", "/api/handoff/latest?client=phone-1", cookie=self.cookie)
        self.assertEqual(st, 200)
        raw = json.dumps(data, ensure_ascii=False)
        self.assertNotIn("Secret Film", raw)
        self.assertNotIn("lib:secret99", raw)
        self.assertEqual(data["handoff"]["source"], "progress")
        self.assertEqual(data["handoff"]["key"], "lib:public1")
        self.assertEqual(data["handoff"]["title"], "Public Documentary")

        # Even if the session unlocks the vault, Handoff still refuses to surface vault items
        ok, _, _ = self.relay.vault.unlock(uid, self.token, "1234")
        self.assertTrue(ok)
        st, data2 = self.request_json("GET", "/api/handoff/latest?client=phone-1", cookie=self.cookie)
        self.assertEqual(st, 200)
        raw2 = json.dumps(data2, ensure_ascii=False)
        self.assertNotIn("Secret Film", raw2)
        self.assertNotIn("lib:secret99", raw2)
        self.assertEqual(data2["handoff"]["key"], "lib:public1")


if __name__ == "__main__":
    unittest.main()
