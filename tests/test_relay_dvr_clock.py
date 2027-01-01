"""Unit & HTTP integration tests for Milestone 6 Local DVR Lite (#9) and Pixel Clock (#22)."""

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

from server.relay import companion, dvr, setup, web
from server.tenancy.accounts import Accounts

from test_relay_web import KEY, FakeClient, FakeYouTube


class FakeProc:
    """Minimal Popen-compatible fake for DvrManager unit & HTTP tests."""

    def __init__(self, out_path: Path, payload: bytes = b"", auto_finish_rc: int | None = None):
        self.out_path = Path(out_path)
        self.payload = payload
        self._event = threading.Event()
        self.returncode: int | None = None
        self.terminated = False
        self.killed = False
        if payload:
            self.out_path.write_bytes(payload)
        if auto_finish_rc is not None:
            self.finish(auto_finish_rc)

    def finish(self, rc: int = 0) -> None:
        self.returncode = rc
        self._event.set()

    def poll(self):
        return self.returncode

    def wait(self, timeout: float | None = None):
        if timeout is None:
            self._event.wait()
            return self.returncode
        if not self._event.wait(timeout):
            import subprocess
            raise subprocess.TimeoutExpired("fake-ffmpeg", timeout)
        return self.returncode

    def terminate(self):
        self.terminated = True
        self.finish(0)

    def kill(self):
        self.killed = True
        self.finish(-9)


class DvrManagerUnitTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.now = 1_700_000_000.0
        self.free_bytes = dvr.MIN_FREE_BYTES + 1024 * 1024
        self.spawned: list[tuple[list[str], Path, FakeProc]] = []

    def tearDown(self):
        self.tmp.cleanup()

    def _make_manager(self, *, spawner=None, ffmpeg: str = "/opt/ff"):
        def _default_spawner(cmd, out_path):
            proc = FakeProc(out_path, payload=b"0123456789abcdefABCDEF0123456789")
            self.spawned.append((cmd, out_path, proc))
            return proc

        return dvr.DvrManager(
            self.root,
            ffmpeg=ffmpeg,
            clock=lambda: self.now,
            disk_free_fn=lambda _p: self.free_bytes,
            spawner=spawner if spawner is not None else _default_spawner,
        )

    def _wait_status(self, mgr: dvr.DvrManager, uid: str, rec_id: str, wanted: str, timeout: float = 2.0):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            data = mgr.list_all(uid)
            row = next((i for i in data["items"] if i["id"] == rec_id), None)
            if row and row["status"] == wanted:
                return row
            time.sleep(0.01)
        self.fail(f"Recording {rec_id} did not reach status {wanted!r}")

    def test_validation_disk_floor_and_missing_ffmpeg(self):
        mgr = self._make_manager()

        # Duration validation (including rejecting bool & non-integer floats)
        for bad in (0, -1, 241, True, False, 1.5, "abc", None):
            res, status = mgr.start(
                "u1",
                channel_id="ch01",
                channel_name="CCTV1",
                stream_url="http://127.0.0.1/live.m3u8",
                duration_min=bad,
            )
            self.assertEqual(status, 400, f"expected 400 for duration_min={bad!r}")
            self.assertFalse(res["ok"])

        # Channel & URL validation
        res, status = mgr.start("u1", channel_id="", channel_name="X", stream_url="http://a/b.m3u8")
        self.assertEqual(status, 400)
        for bad_url in ("file:///etc/passwd", "rtsp://example.com/live", "ftp://a/b", ""):
            res, status = mgr.start("u1", channel_id="ch01", channel_name="CCTV1", stream_url=bad_url)
            self.assertEqual(status, 400, f"expected 400 for stream_url={bad_url!r}")

        # 2 GB disk floor -> 507
        self.free_bytes = dvr.MIN_FREE_BYTES - 1
        res, status = mgr.start("u1", channel_id="ch01", channel_name="CCTV1", stream_url="http://a/b.m3u8")
        self.assertEqual(status, 507)
        self.assertFalse(res["ok"])

        # Missing ffmpeg (no spawner) -> 503
        self.free_bytes = dvr.MIN_FREE_BYTES
        real_mgr = dvr.DvrManager(
            self.root / "no_ff",
            ffmpeg="",
            clock=lambda: self.now,
            disk_free_fn=lambda _p: self.free_bytes,
            spawner=None,
        )
        # Monkeypatch shutil.which in module to guarantee missing ffmpeg
        orig_which = dvr.shutil.which
        dvr.shutil.which = lambda _name: None
        try:
            res, status = real_mgr.start("u1", channel_id="ch01", channel_name="CCTV1", stream_url="http://a/b.m3u8")
            self.assertEqual(status, 503)
            self.assertFalse(res["ok"])
        finally:
            dvr.shutil.which = orig_which

    def test_concurrent_limit_perms_cmd_stop_delete_and_owner_isolation(self):
        mgr = self._make_manager()
        try:
            r1, s1 = mgr.start("u1", channel_id="c1", channel_name="CCTV1", stream_url="http://127.0.0.1/1.m3u8", title="晚间新闻", duration_min=30)
            self.assertEqual(s1, 200)
            self.assertTrue(r1["ok"])
            id1 = r1["item"]["id"]
            self.assertEqual(r1["item"]["url"], f"/tv/api/dvr/file/{id1}")
            self.assertNotIn("stream_url", r1["item"])
            self.assertNotIn("file", r1["item"])

            cmd1, out1, proc1 = self.spawned[0]
            expected_fs = str(max(dvr.MAX_FILE_BYTES_FLOOR, min(dvr.MAX_FILE_BYTES_CEIL, self.free_bytes - dvr.MAX_FILE_BYTES_FLOOR)))
            self.assertEqual(
                cmd1,
                [
                    "/opt/ff", "-y", "-hide_banner", "-loglevel", "error",
                    "-protocol_whitelist", "http,https,tls,tcp,crypto,httpproxy",
                    "-rw_timeout", "15000000",
                    "-i", "http://127.0.0.1/1.m3u8",
                    "-t", "1800",
                    "-fs", expected_fs,
                    "-c", "copy",
                    "-movflags", "+faststart",
                    str(out1),
                ],
            )

            # Second recording by u2 succeeds (with sanitized User-Agent)
            r2, s2 = mgr.start("u2", channel_id="c2", channel_name="CCTV2",
                               stream_url="https://example.com/2.m3u8", duration_min=10,
                               user_agent="RooTV/1.0\r\nX-Inject: 1\x00")
            self.assertEqual(s2, 200)
            id2 = r2["item"]["id"]
            cmd2 = self.spawned[1][0]
            ua_idx = cmd2.index("-user_agent")
            self.assertLess(ua_idx, cmd2.index("-i"))
            self.assertEqual(cmd2[ua_idx + 1], "RooTV/1.0X-Inject: 1")

            # Third concurrent recording returns 429
            r3, s3 = mgr.start("u1", channel_id="c3", channel_name="CCTV3", stream_url="http://example.com/3.m3u8")
            self.assertEqual(s3, 429)
            self.assertFalse(r3["ok"])

            # Permissions check: dir 0o700, index 0o600
            self.assertEqual(stat.S_IMODE(mgr.dvr_dir.stat().st_mode), 0o700)
            self.assertEqual(stat.S_IMODE(mgr.index_path.stat().st_mode), 0o600)

            # Owner isolation
            self.assertEqual([i["id"] for i in mgr.list_all("u1")["items"]], [id1])
            self.assertEqual([i["id"] for i in mgr.list_all("u2")["items"]], [id2])
            self.assertEqual(mgr.stop("u2", id1)[1], 404)
            self.assertEqual(mgr.delete("u2", id1)[1], 404)

            # Stop first recording cleanly -> status stopped, file chmod 0o600
            stopped, st_code = mgr.stop("u1", id1)
            self.assertEqual(st_code, 200)
            self.assertEqual(stopped["item"]["status"], "stopped")
            self.assertTrue(proc1.terminated)
            self.assertEqual(stat.S_IMODE(out1.stat().st_mode), 0o600)

            # Now slot is free -> u1 can start another and let it finish cleanly
            r4, s4 = mgr.start("u1", channel_id="c4", channel_name="CCTV4", stream_url="http://example.com/4.m3u8", duration_min=1)
            self.assertEqual(s4, 200)
            id4 = r4["item"]["id"]
            self.spawned[2][2].finish(0)
            done_row = self._wait_status(mgr, "u1", id4, "done")
            self.assertEqual(done_row["size"], 32)

            # Delete active recording stops it and unlinks file
            _, out2, proc2 = self.spawned[1]
            self.assertTrue(out2.exists())
            del_res, del_code = mgr.delete("u2", id2)
            self.assertEqual(del_code, 200)
            self.assertTrue(del_res["ok"])
            self.assertTrue(proc2.terminated)
            self.assertFalse(out2.exists())
            self.assertEqual(mgr.list_all("u2")["items"], [])
        finally:
            mgr.stop_all()

    def test_pruning_max_recordings_and_stop_all(self):
        done_events = []
        mgr = self._make_manager()
        mgr.on_done = lambda item: done_events.append(item)
        try:
            # Record one item for u2; u1 exceeding MAX_RECORDINGS must NOT evict u2's recording.
            u2_res, u2_st = mgr.start("u2", channel_id="cu2", channel_name="U2", stream_url="http://a/u2.m3u8")
            self.assertEqual(u2_st, 200)
            u2_id = u2_res["item"]["id"]
            self.spawned[-1][2].finish(0)
            self._wait_status(mgr, "u2", u2_id, "done")

            total = dvr.MAX_RECORDINGS + 3
            ids = []
            for i in range(total):
                self.now += 1
                res, status = mgr.start("u1", channel_id=f"c{i}", channel_name=f"CH{i}", stream_url=f"http://a/{i}.m3u8")
                self.assertEqual(status, 200)
                rec_id = res["item"]["id"]
                ids.append(rec_id)
                self.spawned[-1][2].finish(0)
                self._wait_status(mgr, "u1", rec_id, "done")

            all_items = mgr.list_all("u1")["items"]
            self.assertEqual(len(all_items), dvr.MAX_RECORDINGS)
            self.assertEqual([r["id"] for r in mgr.list_all("u2")["items"]], [u2_id], "per-user pruning preserves u2")
            self.assertGreaterEqual(len(done_events), total + 1)
            kept_ids = {row["id"] for row in all_items}
            for old_id in ids[:3]:
                self.assertNotIn(old_id, kept_ids)
                self.assertFalse((mgr.dvr_dir / f"{old_id}.mp4").exists())
            self.assertIn(ids[-1], kept_ids)

            # Start two active recordings and call forget("u1")
            self.now += 1
            a1, _ = mgr.start("u1", channel_id="ca", channel_name="A", stream_url="http://a/a.m3u8")
            self.now += 1
            a2, _ = mgr.start("u2", channel_id="cb", channel_name="B", stream_url="http://a/b.m3u8")
            mgr.forget("u1")
            self.assertEqual(mgr.list_all("u1")["items"], [])
            self.assertTrue(self.spawned[-2][2].terminated)
            self.assertFalse((mgr.dvr_dir / f"{a1['item']['id']}.mp4").exists())
            self.assertEqual(len(mgr.list_all("u2")["active"]), 1)

            mgr.stop_all()
            self.assertEqual(mgr.list_all("u2")["active"], [])
            self.assertTrue(self.spawned[-1][2].terminated)
            self.assertEqual(a2["item"]["id"], mgr.list_all("u2")["items"][0]["id"])
        finally:
            mgr.stop_all()

    def test_reload_converts_stale_recording_to_stopped(self):
        dvr_dir = self.root / "dvr"
        dvr_dir.mkdir(parents=True, exist_ok=True)
        rec_id = "staleRecId123456"
        (dvr_dir / f"{rec_id}.mp4").write_bytes(b"abc")
        (dvr_dir / "index.json").write_text(json.dumps({
            "version": 1,
            "items": [{
                "id": rec_id,
                "uid": "u1",
                "channel_id": "ch1",
                "channel_name": "CCTV1",
                "title": "Stale",
                "duration_min": 30,
                "status": "recording",
                "file": f"{rec_id}.mp4",
                "size": 0,
                "started_at": self.now - 60,
                "ended_at": None,
            }],
        }), encoding="utf-8")
        mgr = self._make_manager()
        data = mgr.list_all("u1")
        self.assertEqual(data["active"], [])
        self.assertEqual(data["items"][0]["status"], "stopped")
        self.assertEqual(data["items"][0]["size"], 3)

    def test_spawn_window_cancellation_delete_and_stop_races(self):
        # 1. delete() during spawner window terminates proc, unlinks file, and returns 409
        mgr_holder: list[dvr.DvrManager] = []
        spawned_procs: list[FakeProc] = []

        def delete_during_spawn(cmd, out_path):
            proc = FakeProc(out_path, payload=b"partial")
            spawned_procs.append(proc)
            mgr = mgr_holder[0]
            rec_id = out_path.stem
            del_res, del_code = mgr.delete("u1", rec_id)
            self.assertEqual(del_code, 200)
            self.assertTrue(del_res["ok"])
            return proc

        mgr_del = self._make_manager(spawner=delete_during_spawn)
        mgr_holder.append(mgr_del)
        res, code = mgr_del.start("u1", channel_id="c1", channel_name="CCTV1", stream_url="http://127.0.0.1/1.m3u8")
        self.assertEqual(code, 409)
        self.assertFalse(res["ok"])
        self.assertTrue(spawned_procs[0].terminated)
        self.assertFalse(spawned_procs[0].out_path.exists())
        self.assertEqual(mgr_del.list_all("u1")["items"], [])

        # 2. stop() during spawner window terminates proc and returns 200 stopped item
        stop_holder: list[dvr.DvrManager] = []
        stop_procs: list[FakeProc] = []

        def stop_during_spawn(cmd, out_path):
            proc = FakeProc(out_path, payload=b"stoppedbytes")
            stop_procs.append(proc)
            mgr = stop_holder[0]
            rec_id = out_path.stem
            st_res, st_code = mgr.stop("u1", rec_id)
            self.assertEqual(st_code, 200)
            self.assertEqual(st_res["item"]["status"], "stopped")
            return proc

        mgr_stop = self._make_manager(spawner=stop_during_spawn)
        stop_holder.append(mgr_stop)
        res2, code2 = mgr_stop.start("u1", channel_id="c1", channel_name="CCTV1", stream_url="http://127.0.0.1/1.m3u8")
        self.assertEqual(code2, 200)
        self.assertTrue(res2["ok"])
        self.assertEqual(res2["item"]["status"], "stopped")
        self.assertTrue(stop_procs[0].terminated)
        self.assertEqual(mgr_stop.list_all("u1")["active"], [])


class CompanionClockUnitTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.now = 1_700_000_123.7
        self.store = companion.CompanionStore(self.root, clock=lambda: self.now)

    def tearDown(self):
        self.tmp.cleanup()

    def test_clock_mode_and_config_persistence(self):
        self.assertIn("clock", companion.VALID_MODES)
        self.assertEqual(companion.VALID_CLOCK_STYLES, ("pixel", "neon", "retro", "minimal"))

        st = self.store.state("u1")
        self.assertEqual(st["server_time"], int(self.now))
        self.assertEqual(
            st["clock"],
            {
                "style": "pixel",
                "hour24": True,
                "show_seconds": True,
                "show_date": True,
                "show_now_playing": True,
                "city": "",
            },
        )

        mode_res = self.store.set_mode("u1", mode="clock")
        self.assertTrue(mode_res["ok"])
        self.assertEqual(mode_res["mode"], "clock")

        bad_style = self.store.clock_config("u1", style="analog")
        self.assertFalse(bad_style["ok"])

        long_city = "上海\x00浦东新区张江高科技园区非常非常长非常长的城市名字"
        cfg = self.store.clock_config(
            "u1",
            style="neon",
            hour24=False,
            show_seconds=False,
            show_date=True,
            show_now_playing=False,
            city=long_city,
        )
        self.assertTrue(cfg["ok"])
        self.assertEqual(cfg["clock"]["style"], "neon")
        self.assertFalse(cfg["clock"]["hour24"])
        self.assertFalse(cfg["clock"]["show_seconds"])
        self.assertTrue(cfg["clock"]["show_date"])
        self.assertFalse(cfg["clock"]["show_now_playing"])
        self.assertNotIn("\x00", cfg["clock"]["city"])
        self.assertLessEqual(len(cfg["clock"]["city"]), 24)
        self.assertEqual(stat.S_IMODE(self.store.path.stat().st_mode), 0o600)

        reloaded = companion.CompanionStore(self.root, clock=lambda: self.now)
        st2 = reloaded.state("u1")
        self.assertEqual(st2["mode"], "clock")
        self.assertEqual(st2["clock"], cfg["clock"])

        # forget removes user entry from memory and disk
        reloaded.forget("u1")
        reloaded2 = companion.CompanionStore(self.root, clock=lambda: self.now)
        self.assertEqual(reloaded2.state("u1")["mode"], "off")

        # No duplicate clock_config definitions in source
        src = Path(companion.__file__).read_text(encoding="utf-8")
        self.assertEqual(src.count("def clock_config("), 1)


class RelayDvrClockHttpTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.now = time.time()
        self.accounts = Accounts(self.root / "tv.db", clock=lambda: self.now)
        self.admin = self.accounts.create_user("管理员", "admin")
        self.other = self.accounts.create_user("用户B", "user")
        self.device_id = "bbbbbbbbbbb1"
        self.accounts.register_device(self.device_id, "xingzhi-cube-154", "s" * 43)
        self.accounts.bind(self.accounts.device(self.device_id)["claim_code"], self.admin)
        self.guest_code = self.accounts.device(self.device_id)["remote_code"]

        self.channels_path = self.root / "channels.txt"
        self.channels_path.write_text(
            "\n".join([
                "# test channels",
                "ch01 | CCTV-1 | http://127.0.0.1:9999/cctv1.m3u8",
                "ch02 | 非法协议 | file:///etc/passwd",
            ]) + "\n",
            encoding="utf-8",
        )

        self.relay = web.Relay(
            None, FakeClient(), None, "/opt/ff", KEY,
            youtube=FakeYouTube(),
            main_channels=self.channels_path,
            accounts=self.accounts,
            devices_dir=self.root / "devices",
            log=lambda _m: None,
            clock=lambda: self.now,
            selfhost=setup.SelfHost(),
        )
        self.spawned: list[tuple[list[str], Path, FakeProc]] = []
        self.payload = b"ABCDEFGHIJKLMNOPQRSTUVWXYZ012345"

        def _spawner(cmd, out_path):
            proc = FakeProc(out_path, payload=self.payload)
            self.spawned.append((cmd, out_path, proc))
            return proc

        self.relay.dvr.disk_free_fn = lambda _p: dvr.MIN_FREE_BYTES + 1024
        self.relay.dvr.spawner = _spawner

        self.streams, self.manage = web.make_servers(self.relay, 0, 0)
        self.streams.server_close()
        self.port = self.manage.server_address[1]
        threading.Thread(target=self.manage.serve_forever, daemon=True).start()

        self.admin_cookie = f"tvs={self.accounts.new_session(self.admin)}"
        self.other_cookie = f"tvs={self.accounts.new_session(self.other)}"
        self.guest_cookie = f"tvs={self.accounts.new_session(None, kind='guest', device_id=self.device_id)}"

    def tearDown(self):
        self.relay.dvr.stop_all()
        self.manage.shutdown()
        self.manage.server_close()
        self.accounts.close()
        self.tmp.cleanup()

    def request(self, method: str, path: str, body: dict | None = None, cookie: str | None = None, headers: dict | None = None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            hdrs = dict(headers or {})
            if cookie is not None:
                hdrs["Cookie"] = cookie
            payload = None
            if body is not None:
                payload = json.dumps(body).encode("utf-8")
                hdrs["Content-Type"] = "application/json"
            conn.request(method, path, body=payload, headers=hdrs)
            resp = conn.getresponse()
            raw = resp.read()
            return resp.status, raw, dict((k.lower(), v) for k, v in resp.getheaders())
        finally:
            conn.close()

    def request_json(self, method: str, path: str, body: dict | None = None, cookie: str | None = None):
        status, raw, hdrs = self.request(method, path, body=body, cookie=cookie)
        return status, (json.loads(raw) if raw else None), hdrs

    def test_auth_and_guest_rejected_with_404(self):
        for cookie in (None, self.guest_cookie):
            self.assertEqual(self.request("GET", "/api/dvr", cookie=cookie)[0], 404)
            self.assertEqual(self.request("POST", "/api/dvr/start", {"channel_id": "ch01"}, cookie=cookie)[0], 404)
            self.assertEqual(self.request("POST", "/api/dvr/stop", {"id": "abcdefgh1234"}, cookie=cookie)[0], 404)
            self.assertEqual(self.request("POST", "/api/dvr/delete", {"id": "abcdefgh1234"}, cookie=cookie)[0], 404)
            self.assertEqual(self.request("GET", "/api/dvr/file/abcdefgh1234", cookie=cookie)[0], 404)
            self.assertEqual(self.request("POST", "/api/companion/clock", {"style": "neon"}, cookie=cookie)[0], 404)

    def test_dvr_http_start_raw_url_rejection_range_206_and_isolation(self):
        # Reject raw url/stream_url/src/path injection
        for field in ("url", "stream_url", "src", "path"):
            status, body, _ = self.request_json(
                "POST",
                "/api/dvr/start",
                {"channel_id": "ch01", field: "http://evil.example/live.m3u8"},
                cookie=self.admin_cookie,
            )
            self.assertEqual(status, 400, f"expected 400 for forbidden field {field}")
            self.assertFalse(body["ok"])

        # Reject unknown channel or non-http(s) channel
        self.assertEqual(
            self.request_json("POST", "/api/dvr/start", {"channel_id": "nope"}, cookie=self.admin_cookie)[0],
            400,
        )
        self.assertEqual(
            self.request_json("POST", "/api/dvr/start", {"channel_id": "ch02"}, cookie=self.admin_cookie)[0],
            400,
        )

        # Start valid recording resolved from relay.main_channels
        status, started, _ = self.request_json(
            "POST",
            "/api/dvr/start",
            {"channel_id": "ch01", "title": "测试录像", "duration_min": 5},
            cookie=self.admin_cookie,
        )
        self.assertEqual(status, 200)
        self.assertTrue(started["ok"])
        rec_id = started["item"]["id"]
        self.assertEqual(started["item"]["channel_name"], "CCTV-1")
        self.assertEqual(self.spawned[0][0][cmd_idx := self.spawned[0][0].index("-i") + 1], "http://127.0.0.1:9999/cctv1.m3u8")
        self.assertEqual(self.spawned[0][0][cmd_idx + 2], "300")
        self.assertIn("-protocol_whitelist", self.spawned[0][0])

        # GET /api/dvr owner-scoped
        status, lst, _ = self.request_json("GET", "/api/dvr", cookie=self.admin_cookie)
        self.assertEqual(status, 200)
        self.assertEqual(len(lst["active"]), 1)
        self.assertEqual(lst["max_concurrent"], dvr.MAX_CONCURRENT)
        self.assertEqual(self.request_json("GET", "/api/dvr", cookie=self.other_cookie)[1]["items"], [])

        # Other user cannot download, stop, or delete
        self.assertEqual(self.request("GET", f"/api/dvr/file/{rec_id}", cookie=self.other_cookie)[0], 404)
        self.assertEqual(self.request_json("POST", "/api/dvr/stop", {"id": rec_id}, cookie=self.other_cookie)[0], 404)
        self.assertEqual(self.request_json("POST", "/api/dvr/delete", {"id": rec_id}, cookie=self.other_cookie)[0], 404)

        # Stop recording
        status, stopped, _ = self.request_json("POST", "/api/dvr/stop", {"id": rec_id}, cookie=self.admin_cookie)
        self.assertEqual(status, 200)
        self.assertEqual(stopped["item"]["status"], "stopped")

        # Full 200 download
        status, raw, hdrs = self.request("GET", f"/api/dvr/file/{rec_id}", cookie=self.admin_cookie)
        self.assertEqual(status, 200)
        self.assertEqual(raw, self.payload)
        self.assertEqual(hdrs.get("content-type"), "video/mp4")
        self.assertEqual(hdrs.get("accept-ranges"), "bytes")
        self.assertEqual(hdrs.get("cache-control"), "no-store")
        self.assertEqual(hdrs.get("x-content-type-options"), "nosniff")

        # Partial Range 206
        status, raw, hdrs = self.request(
            "GET",
            f"/api/dvr/file/{rec_id}",
            cookie=self.admin_cookie,
            headers={"Range": "bytes=4-11"},
        )
        self.assertEqual(status, 206)
        self.assertEqual(raw, self.payload[4:12])
        self.assertEqual(hdrs.get("content-range"), f"bytes 4-11/{len(self.payload)}")

        # Suffix Range 206
        status, raw, hdrs = self.request(
            "GET",
            f"/api/dvr/file/{rec_id}",
            cookie=self.admin_cookie,
            headers={"Range": "bytes=-4"},
        )
        self.assertEqual(status, 206)
        self.assertEqual(raw, self.payload[-4:])

        # Out-of-range 416
        status, _raw, hdrs = self.request(
            "GET",
            f"/api/dvr/file/{rec_id}",
            cookie=self.admin_cookie,
            headers={"Range": "bytes=999-1000"},
        )
        self.assertEqual(status, 416)
        self.assertEqual(hdrs.get("content-range"), f"bytes */{len(self.payload)}")

        # Delete recording
        status, deleted, _ = self.request_json("POST", "/api/dvr/delete", {"id": rec_id}, cookie=self.admin_cookie)
        self.assertEqual(status, 200)
        self.assertTrue(deleted["ok"])
        self.assertEqual(self.request("GET", f"/api/dvr/file/{rec_id}", cookie=self.admin_cookie)[0], 404)

    def test_companion_clock_http_endpoints(self):
        status, mode_res, _ = self.request_json(
            "POST", "/api/companion/mode", {"mode": "clock"}, cookie=self.admin_cookie
        )
        self.assertEqual(status, 200)
        self.assertEqual(mode_res["mode"], "clock")
        self.assertIn("server_time", mode_res)

        status, bad, _ = self.request_json(
            "POST", "/api/companion/clock", {"style": "unknown"}, cookie=self.admin_cookie
        )
        self.assertEqual(status, 400)
        self.assertFalse(bad["ok"])

        status, cfg, _ = self.request_json(
            "POST",
            "/api/companion/clock",
            {
                "style": "retro",
                "hour24": False,
                "show_seconds": False,
                "show_date": True,
                "show_now_playing": False,
                "city": "北京",
            },
            cookie=self.admin_cookie,
        )
        self.assertEqual(status, 200)
        self.assertEqual(
            cfg["clock"],
            {
                "style": "retro",
                "hour24": False,
                "show_seconds": False,
                "show_date": True,
                "show_now_playing": False,
                "city": "北京",
            },
        )

        status, st, _ = self.request_json("GET", "/api/companion/state", cookie=self.admin_cookie)
        self.assertEqual(status, 200)
        self.assertEqual(st["mode"], "clock")
        self.assertEqual(st["clock"]["style"], "retro")
        self.assertIsInstance(st["server_time"], int)


if __name__ == "__main__":
    unittest.main()
