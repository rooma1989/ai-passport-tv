"""Unit & HTTP tests for Milestone 8 (#29 Upgrade Radar, #30 Person Filmography, #31 Live Health & Clean M3U, #32 LAN Guest Kiosk)."""

from __future__ import annotations

import hashlib
import http.client
import json
import sys
import tempfile
import threading
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from server import routes as live_routes
from server.relay import kiosk as kiosk_mod, libinsights, setup, web
from server.tenancy.accounts import Accounts

from test_relay_web import KEY, FakeClient, FakeYouTube


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class FakeMeta:
    def __init__(self, entries: dict):
        self._entries = entries

    def all(self) -> dict:
        return dict(self._entries)


class FakeLibrary:
    def __init__(self, items: list[dict], meta: dict | None = None):
        self._items = items
        self.meta = FakeMeta(meta or {})

    def items(self) -> list[dict]:
        return [dict(i) for i in self._items]

    @staticmethod
    def show_key(name: str) -> str:
        return hashlib.sha1(" ".join(name.casefold().split()).encode("utf-8")).hexdigest()[:12]


class FakeRelay:
    def __init__(self, library=None, main_channels: Path | None = None):
        self.library = library
        self.main_channels = main_channels


class FakeClock:
    def __init__(self, now: float = 1_700_000_000.0):
        self.now = now

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class LibInsightsUnitTests(unittest.TestCase):
    def test_upgrade_radar_filters_resolution_rating_and_vault(self) -> None:
        items = [
            {
                "id": "1111111111111111",
                "kind": "movie",
                "title": "经典老片",
                "year": 1994,
                "path": "movies/classic.720p.mp4",
                "media": {"streams": [{"t": "video", "c": "h264", "h": 720}]},
            },
            {
                "id": "2222222222222222",
                "kind": "movie",
                "title": "高清大片",
                "year": 2024,
                "path": "movies/hd.1080p.mkv",
                "media": {"streams": [{"t": "video", "c": "hevc", "h": 1080}]},
            },
            {
                "id": "3333333333333333",
                "kind": "movie",
                "title": "四K佳片",
                "year": 2023,
                "path": "movies/uhd.2160p.mkv",
                "media": {"streams": [{"t": "video", "c": "hevc", "h": 2160}]},
            },
            {
                "id": "4444444444444444",
                "kind": "movie",
                "title": "未探测DVD",
                "year": 2001,
                "path": "movies/old.DVDRip.avi",
            },
            {
                "id": "5555555555555555",
                "kind": "movie",
                "title": "低分老片",
                "year": 2005,
                "path": "movies/low.480p.mp4",
                "media": {"streams": [{"t": "video", "c": "h264", "h": 480}]},
            },
            {
                "id": "6666666666666666",
                "kind": "movie",
                "title": "用户五星低清",
                "year": 2010,
                "path": "movies/fav.480p.mp4",
                "media": {"streams": [{"t": "video", "c": "h264", "h": 480}]},
            },
            {
                "id": "7777777777777777",
                "kind": "movie",
                "title": "私密神作",
                "year": 2015,
                "path": "movies/secret.720p.mp4",
                "media": {"streams": [{"t": "video", "c": "h264", "h": 720}]},
            },
            {
                "id": "8888888888888888",
                "kind": "episode",
                "show": "经典剧集",
                "season": 1,
                "episode": 1,
                "year": 2008,
                "path": "shows/classic/S01E01.720p.mkv",
                "media": {"streams": [{"t": "video", "c": "h264", "h": 720}]},
            },
            {
                "id": "9999999999999999",
                "kind": "movie",
                "title": "未探测1080P标记",
                "year": 2020,
                "path": "movies/good.1080p.WEB-DL.mkv",
            },
            {
                "id": "aaaaaaaaaaaaaaaa",
                "kind": "movie",
                "title": "普通TS封装",
                "year": 2019,
                "path": "movies/plain.ts",
            },
        ]
        show_key = "s" + FakeLibrary.show_key("经典剧集")
        meta = {
            "m1111111111111111": {"state": "matched", "title": "经典老片", "year": 1994, "rating": 9.3},
            "m2222222222222222": {"state": "matched", "title": "高清大片", "year": 2024, "rating": 9.5},
            "m3333333333333333": {"state": "matched", "title": "四K佳片", "year": 2023, "rating": 9.8},
            "m4444444444444444": {"state": "matched", "title": "未探测DVD", "year": 2001, "rating": 8.4},
            "m5555555555555555": {"state": "matched", "title": "低分老片", "year": 2005, "rating": 5.2},
            "m6666666666666666": {"state": "matched", "title": "用户五星低清", "year": 2010, "rating": 6.0},
            "m7777777777777777": {"state": "matched", "title": "私密神作", "year": 2015, "rating": 9.1},
            show_key: {"state": "matched", "title": "经典剧集", "year": 2008, "rating": 8.8},
            "m9999999999999999": {"state": "matched", "title": "未探测1080P标记", "year": 2020, "rating": 9.0},
            "maaaaaaaaaaaaaaaa": {"state": "matched", "title": "普通TS封装", "year": 2019, "rating": 8.5},
        }
        user_tags = {"m6666666666666666": {"rating": 5, "tags": ["最爱"]}}
        hidden = {_sha256("lib:7777777777777777")}

        ans = libinsights.upgrade_radar(
            FakeRelay(FakeLibrary(items, meta)),
            min_rating=7.5,
            user_tags=user_tags,
            hidden_hashes=hidden,
        )
        self.assertTrue(ans["ok"])
        titles = [row["title"] for row in ans["items"]]
        self.assertEqual(titles, ["经典老片", "经典剧集", "未探测DVD", "用户五星低清"])
        self.assertEqual(ans["total"], 4)
        self.assertEqual(ans["items"][0]["resolution"], "720P")
        self.assertEqual(ans["items"][2]["resolution"], "DVD")
        self.assertIn("1080p", ans["items"][0]["suggest_query"])

    def test_person_filmography_matches_roles_and_excludes_vault(self) -> None:
        items = [
            {"id": "1111111111111111", "kind": "movie", "title": "功夫", "year": 2004, "path": "m1.mp4"},
            {"id": "2222222222222222", "kind": "movie", "title": "大话西游", "year": 1995, "path": "m2.mp4"},
            {"id": "3333333333333333", "kind": "movie", "title": "私密电影", "year": 2008, "path": "m3.mp4"},
            {"id": "4444444444444444", "kind": "episode", "show": "西游剧", "year": 2010, "path": "s1.mp4"},
        ]
        show_key = "s" + FakeLibrary.show_key("西游剧")
        meta = {
            "m1111111111111111": {
                "state": "matched",
                "title": "功夫",
                "year": 2004,
                "rating": 8.9,
                "directors": ["周星驰"],
                "actors": ["周星驰", "元华"],
            },
            "m2222222222222222": {
                "state": "matched",
                "title": "大话西游",
                "year": 1995,
                "rating": 9.2,
                "director": "刘镇伟",
                "cast": ["周星驰", "朱茵"],
            },
            "m3333333333333333": {
                "state": "matched",
                "title": "私密电影",
                "year": 2008,
                "rating": 8.0,
                "directors": ["周星驰"],
            },
            show_key: {
                "state": "matched",
                "title": "西游剧",
                "year": 2010,
                "rating": 7.6,
                "actors": ["周星驰"],
            },
        }
        relay = FakeRelay(FakeLibrary(items, meta))
        hidden = {_sha256("私密电影")}

        ans = libinsights.person_filmography(relay, None, "周星驰", hidden_hashes=hidden)
        self.assertTrue(ans["ok"])
        self.assertEqual([m["title"] for m in ans["movies"]], ["功夫", "大话西游"])
        self.assertEqual([s["title"] for s in ans["shows"]], ["西游剧"])
        self.assertEqual(ans["role_counts"], {"director": 1, "actor": 3})
        self.assertEqual(ans["total"], 3)

        bad = libinsights.person_filmography(relay, None, "   ")
        self.assertFalse(bad["ok"])

    def test_live_health_scoring_and_clean_m3u_crlf_safe(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            channels_path = Path(tmp) / "channels.txt"
            fast_url = "https://stream.example.com/fast.m3u8"
            slow_url = "https://stream.example.com/slow.m3u8"
            dead_url = "https://stream.example.com/dead.m3u8"
            backup_ok_url = "https://stream.example.com/backup_ok.m3u8"
            unchecked_url = "https://stream.example.com/unchecked.m3u8"
            evil_name_url = "https://stream.example.com/evil.m3u8"

            channels_path.write_text(
                "\n".join([
                    f"ch01 | CCTV1 | {fast_url}",
                    f"ch02 | CCTV2 | {slow_url}",
                    f"ch03 | DeadTV | {dead_url}",
                    f"ch04 | UncheckedTV | {unchecked_url}",
                    f'ch05 | Evil\r\n#EXTINF:-1,INJECTED | {evil_name_url}',
                ]) + "\n",
                encoding="utf-8",
            )
            meta = {
                "ch01": {
                    "checks": {
                        live_routes.fingerprint(fast_url): {"ok": True, "ms": 200, "at": 100},
                    }
                },
                "ch02": {
                    "routes": [{"url": backup_ok_url}],
                    "checks": {
                        live_routes.fingerprint(slow_url): {"ok": False, "ms": 0, "at": 100},
                        live_routes.fingerprint(backup_ok_url): {"ok": True, "ms": 1200, "at": 100},
                    },
                },
                "ch03": {
                    "checks": {
                        live_routes.fingerprint(dead_url): {"ok": False, "ms": 0, "at": 100},
                    }
                },
                "ch05": {
                    "checks": {
                        live_routes.fingerprint(evil_name_url): {"ok": True, "ms": 250, "at": 100},
                    }
                },
            }
            live_routes.write_meta(channels_path, meta)

            relay = FakeRelay(main_channels=channels_path)
            health = libinsights.live_health(relay)
            self.assertTrue(health["ok"])
            by_id = {c["id"]: c for c in health["channels"]}
            self.assertEqual(by_id["ch01"]["score"], 100)
            self.assertEqual(by_id["ch01"]["status"], "healthy")
            self.assertEqual(by_id["ch01"]["best_ms"], 200)
            self.assertEqual(by_id["ch02"]["status"], "degraded")
            self.assertEqual(by_id["ch02"]["ok_lines"], 1)
            self.assertEqual(by_id["ch02"]["total_lines"], 2)
            self.assertEqual(by_id["ch03"]["score"], 0)
            self.assertEqual(by_id["ch03"]["status"], "dead")
            self.assertEqual(by_id["ch04"]["score"], 65)
            self.assertEqual(by_id["ch04"]["status"], "unknown")
            # Raw URLs must never appear in live_health response
            self.assertNotIn("fast.m3u8", json.dumps(health))

            # Clean M3U export: excludes dead ch03, keeps ch01/ch04/ch02 (depending on min_score)
            m3u = libinsights.export_clean_m3u(relay, min_score=50)
            self.assertTrue(m3u.startswith("#EXTM3U\n"))
            self.assertIn(fast_url, m3u)
            self.assertIn(backup_ok_url, m3u)
            self.assertIn(unchecked_url, m3u)
            self.assertNotIn(dead_url, m3u)
            self.assertNotIn("\r", m3u)
            # Note: Evil\r\n#EXTINF:-1,INJECTED line in channels.txt splits on \n during file read,
            # so test CRLF injection via direct record mocking as well.
            self.assertNotIn("INJECTED", m3u)

            orig_read = libinsights._read_channel_records
            try:
                libinsights._read_channel_records = lambda _r: [
                    {
                        "id": 'c1"\r\nX',
                        "name": "Bad\r\n#EXTINF:-1,Injected\nName",
                        "group": 'G"\r\n#EXTVLCOPT:http',
                        "score": 95,
                        "best_ms": 100,
                        "ok_lines": 1,
                        "total_lines": 1,
                        "status": "healthy",
                        "_best_url": "https://ok.example.com/a.m3u8",
                    },
                    {
                        "id": "c2",
                        "name": "EvilUrl",
                        "group": "G",
                        "score": 95,
                        "best_ms": 100,
                        "ok_lines": 1,
                        "total_lines": 1,
                        "status": "healthy",
                        "_best_url": "https://evil.example.com/a.m3u8\r\n#EXTINF:-1,Boom",
                    },
                ]
                safe_m3u = libinsights.export_clean_m3u(relay, min_score=50)
                self.assertNotIn("\r", safe_m3u)
                self.assertNotIn("evil.example.com", safe_m3u)
                self.assertNotIn("Boom", safe_m3u)
                lines = [ln for ln in safe_m3u.splitlines() if ln]
                self.assertEqual(len(lines), 3)  # #EXTM3U, single #EXTINF, single URL
                self.assertEqual(lines[2], "https://ok.example.com/a.m3u8")
            finally:
                libinsights._read_channel_records = orig_read


class KioskStoreUnitTests(unittest.TestCase):
    def test_ttl_expiry_revoke_cooldown_and_max_requests(self) -> None:
        clock = FakeClock()
        store = kiosk_mod.KioskStore(clock=clock)

        created = store.create("u1", label="周末电影夜", ttl_hours=99)
        self.assertTrue(created["ok"])
        sess = created["session"]
        self.assertTrue(sess["id"].startswith("ks_"))
        self.assertIn("/tv/kiosk?t=", sess["url"])
        token = sess["url"].split("?t=", 1)[1]
        # Clamped to MAX_TTL_HOURS = 6
        self.assertEqual(sess["expires_at"], clock.now + 6 * 3600)

        self.assertIsNotNone(store.verify_token(token))
        self.assertIsNone(store.verify_token("wrong-token"))

        # First request succeeds
        body, status = store.submit_request(token, title="流浪地球\r\n2", kind="movie", key="m1", guest_name="小明")
        self.assertEqual(status, 200)
        self.assertTrue(body["ok"])
        self.assertNotIn("\r", body["request"]["title"])
        self.assertNotIn("\n", body["request"]["title"])

        # Immediate second request hits cooldown (429)
        body, status = store.submit_request(token, title="三体")
        self.assertEqual(status, 429)
        self.assertFalse(body["ok"])

        # Fill up to MAX_REQUESTS (24)
        for i in range(1, kiosk_mod.MAX_REQUESTS):
            clock.advance(kiosk_mod.REQ_COOLDOWN_S)
            body, status = store.submit_request(token, title=f"片子 {i}")
            self.assertEqual(status, 200)

        clock.advance(kiosk_mod.REQ_COOLDOWN_S)
        body, status = store.submit_request(token, title="第25条")
        self.assertEqual(status, 400)

        # Max 8 sessions per host (evicts oldest)
        for i in range(kiosk_mod.MAX_SESSIONS_PER_HOST + 2):
            clock.advance(1.0)
            store.create("u1", label=f"会话{i}")
        self.assertEqual(len(store.list_sessions("u1")["sessions"]), kiosk_mod.MAX_SESSIONS_PER_HOST)

        # Revoke works and invalidates token
        fresh = store.create("u2", label="临时")["session"]
        fresh_token = fresh["url"].split("?t=", 1)[1]
        self.assertFalse(store.revoke("u1", fresh["id"])["ok"])  # wrong host
        self.assertTrue(store.revoke("u2", fresh["id"])["ok"])
        self.assertIsNone(store.verify_token(fresh_token))

        # Expiry works
        exp = store.create("u2", label="到期", ttl_hours=1)["session"]
        exp_token = exp["url"].split("?t=", 1)[1]
        clock.advance(3600)
        self.assertIsNone(store.verify_token(exp_token))
        _, status = store.submit_request(exp_token, title="超时点播")
        self.assertEqual(status, 401)


class Milestone8HttpTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.clock = FakeClock()
        self.accounts = Accounts(self.root / "accounts.db", clock=self.clock)
        self.devices_dir = self.root / "devices"
        self.devices_dir.mkdir()
        self.channels_path = self.root / "channels.txt"
        self.live_ok_url = "https://live.example.com/cctv1.m3u8"
        self.live_dead_url = "https://live.example.com/dead.m3u8"
        self.channels_path.write_text(
            f"ch01 | CCTV1 | {self.live_ok_url}\nch02 | DeadTV | {self.live_dead_url}\n",
            encoding="utf-8",
        )
        live_routes.write_meta(
            self.channels_path,
            {
                "ch01": {"checks": {live_routes.fingerprint(self.live_ok_url): {"ok": True, "ms": 180, "at": 100}}},
                "ch02": {"checks": {live_routes.fingerprint(self.live_dead_url): {"ok": False, "ms": 0, "at": 100}}},
            },
        )
        self.relay = web.Relay(
            None,
            FakeClient(),
            None,
            "/opt/ff",
            KEY,
            youtube=FakeYouTube(),
            accounts=self.accounts,
            devices_dir=self.devices_dir,
            selfhost=setup.SelfHost(),
            main_channels=self.channels_path,
            log=lambda _m: None,
            clock=self.clock,
        )
        self.relay.library = FakeLibrary(
            items=[
                {
                    "id": "1111111111111111",
                    "kind": "movie",
                    "title": "公开电影",
                    "year": 2020,
                    "path": "movies/public.720p.mp4",
                    "media": {"streams": [{"t": "video", "c": "h264", "h": 720}]},
                },
                {
                    "id": "2222222222222222",
                    "kind": "movie",
                    "title": "保险箱私密片",
                    "year": 2021,
                    "path": "movies/vault.720p.mp4",
                    "media": {"streams": [{"t": "video", "c": "h264", "h": 720}]},
                },
            ],
            meta={
                "m1111111111111111": {
                    "state": "matched",
                    "title": "公开电影",
                    "year": 2020,
                    "rating": 8.6,
                    "directors": ["诺兰"],
                    "actors": ["演员A"],
                },
                "m2222222222222222": {
                    "state": "matched",
                    "title": "保险箱私密片",
                    "year": 2021,
                    "rating": 9.2,
                    "directors": ["诺兰"],
                    "actors": ["演员A"],
                },
            },
        )
        self.streams, self.server = web.make_servers(self.relay, 0, 0)
        self.streams.server_close()
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

        self.uid = self.accounts.create_user("管理员", "admin")
        self.session = self.accounts.new_session(self.uid, kind="pc")
        self.cookie = f"{web.COOKIE}={self.session}"

        self.device_id = "aaaaaaaaaaa1"
        self.accounts.register_device(self.device_id, "xingzhi-cube-154", "s" * 43)
        self.accounts.bind(self.accounts.device(self.device_id)["claim_code"], self.uid)
        self.guest_session = self.accounts.new_session(None, kind="guest", device_id=self.device_id)
        self.guest_cookie = f"{web.COOKIE}={self.guest_session}"

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.accounts.close()
        self._tmp.cleanup()

    def _req(self, method: str, path: str, body: dict | None = None, headers: dict | None = None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            req_headers = dict(headers or {})
            payload = None
            if body is not None:
                payload = json.dumps(body).encode("utf-8")
                req_headers.setdefault("Content-Type", "application/json")
            conn.request(method, path, body=payload, headers=req_headers)
            resp = conn.getresponse()
            raw = resp.read()
            return resp.status, dict(resp.getheaders()), raw
        finally:
            conn.close()

    def test_host_endpoints_vault_isolation_and_kiosk_security(self) -> None:
        # Setup vault, add secret item, then lock it
        st, _, raw = self._req(
            "POST", "/api/vault/setup", {"pin": "1234"}, {"Cookie": self.cookie},
        )
        self.assertEqual(st, 200)
        st, _, raw = self._req(
            "POST",
            "/api/vault/items",
            {"action": "add", "key": "lib:2222222222222222", "kind": "movie", "title": "保险箱私密片"},
            {"Cookie": self.cookie},
        )
        self.assertEqual(st, 200)
        # Keep vault UNLOCKED first to verify kiosk STILL hides vault items across all users!
        st, _, raw = self._req("POST", "/api/kiosk/create", {"label": "客厅"}, {"Cookie": self.cookie})
        self.assertEqual(st, 200)
        sess = json.loads(raw)["session"]
        token = sess["url"].split("?t=", 1)[1]

        # Kiosk catalog works with token, issues NO Set-Cookie, hides vault items, hides stream URLs
        st, hdrs, raw = self._req("GET", f"/api/kiosk/catalog?t={token}")
        self.assertEqual(st, 200)
        self.assertNotIn("Set-Cookie", hdrs)
        self.assertNotIn("set-cookie", {k.lower() for k in hdrs})
        cat = json.loads(raw)
        self.assertTrue(cat["ok"])
        self.assertEqual([m["title"] for m in cat["movies"]], ["公开电影"])
        self.assertEqual(cat["channels"], [
            {"id": "ch01", "name": "CCTV1", "group": "央视"},
            {"id": "ch02", "name": "DeadTV", "group": "国际"},
        ])
        self.assertNotIn("live.example.com", raw.decode("utf-8"))

        # Kiosk token CANNOT access /api/state or /api/admin/*
        st, _, _ = self._req("GET", f"/api/state?t={token}", headers={"X-Kiosk-Token": token})
        self.assertEqual(st, 404)
        st, _, _ = self._req("GET", f"/api/admin/channels?t={token}", headers={"X-Kiosk-Token": token})
        self.assertEqual(st, 404)

        # Invalid kiosk token returns 401
        st, _, _ = self._req("GET", "/api/kiosk/catalog?t=badtoken")
        self.assertEqual(st, 401)
        st, _, _ = self._req("POST", "/api/kiosk/request?t=badtoken", {"title": "偷渡"})
        self.assertEqual(st, 401)

        # Kiosk request via X-Kiosk-Token works and respects cooldown
        st, hdrs, raw = self._req(
            "POST", "/api/kiosk/request", {"title": "公开电影", "guest_name": "小李"}, {"X-Kiosk-Token": token},
        )
        self.assertEqual(st, 200)
        self.assertNotIn("set-cookie", {k.lower() for k in hdrs})
        st, _, _ = self._req(
            "POST", "/api/kiosk/request", {"title": "太快了"}, {"X-Kiosk-Token": token},
        )
        self.assertEqual(st, 429)

        # Host sees kiosk status
        st, _, raw = self._req("GET", "/api/kiosk/status", headers={"Cookie": self.cookie})
        self.assertEqual(st, 200)
        self.assertEqual(json.loads(raw)["sessions"][0]["request_count"], 1)

        # Now lock vault -> upgrade radar and person filmography MUST exclude vault item
        st, _, _ = self._req("POST", "/api/vault/lock", {}, {"Cookie": self.cookie})
        self.assertEqual(st, 200)

        st, _, raw = self._req("GET", "/api/library/upgrade-radar", headers={"Cookie": self.cookie})
        self.assertEqual(st, 200)
        radar = json.loads(raw)
        self.assertEqual([i["title"] for i in radar["items"]], ["公开电影"])

        st, _, raw = self._req("GET", "/api/library/person?name=%E8%AF%BA%E5%85%B0", headers={"Cookie": self.cookie})
        self.assertEqual(st, 200)
        person = json.loads(raw)
        self.assertEqual([m["title"] for m in person["movies"]], ["公开电影"])

        # Live health & Clean M3U export
        st, _, raw = self._req("GET", "/api/live/health", headers={"Cookie": self.cookie})
        self.assertEqual(st, 200)
        self.assertEqual(json.loads(raw)["summary"]["healthy"], 1)

        st, hdrs, raw = self._req("GET", "/api/live/export-clean.m3u", headers={"Cookie": self.cookie})
        self.assertEqual(st, 200)
        hdrs_low = {k.lower(): v for k, v in hdrs.items()}
        self.assertIn("audio/x-mpegurl", hdrs_low.get("content-type", ""))
        self.assertIn("rootv-clean-live.m3u", hdrs_low.get("content-disposition", ""))
        self.assertEqual(hdrs_low.get("cache-control"), "no-store")
        m3u_text = raw.decode("utf-8")
        self.assertIn(self.live_ok_url, m3u_text)
        self.assertNotIn(self.live_dead_url, m3u_text)

        # Revoke kiosk session -> 401
        st, _, _ = self._req("POST", "/api/kiosk/revoke", {"id": sess["id"]}, {"Cookie": self.cookie})
        self.assertEqual(st, 200)
        st, _, _ = self._req("GET", f"/api/kiosk/catalog?t={token}")
        self.assertEqual(st, 401)

        # Unauthenticated and guest-cookie requests to host endpoints return 404
        for ep in ("/api/library/upgrade-radar", "/api/library/person?name=a", "/api/live/health", "/api/live/export-clean.m3u", "/api/kiosk/status"):
            st, _, _ = self._req("GET", ep)
            self.assertEqual(st, 404, f"{ep} should require auth")
            st, _, _ = self._req("GET", ep, headers={"Cookie": self.guest_cookie})
            self.assertEqual(st, 404, f"{ep} should reject guest cookie")

        # GET /kiosk returns 404 gracefully when kiosk.html is absent, 200 with CSP when present
        kiosk_file = web._ASSET_DIR / "kiosk.html"
        if not kiosk_file.exists():
            st, _, _ = self._req("GET", "/kiosk")
            self.assertEqual(st, 404)
        else:
            st, hdrs, _ = self._req("GET", "/kiosk")
            self.assertEqual(st, 200)
            hdrs_low = {k.lower(): v for k, v in hdrs.items()}
            self.assertEqual(hdrs_low.get("cache-control"), "no-store")
            self.assertIn("default-src 'self'", hdrs_low.get("content-security-policy", ""))

            # Public tunnel header blocks /kiosk and /api/kiosk/*
            st, _, _ = self._req("GET", "/kiosk", headers={"X-Front-Public": "1"})
            self.assertEqual(st, 404)

    def test_safe_kiosk_library_art_and_admin_export_m3u(self) -> None:
        movies, shows = libinsights.safe_kiosk_library(self.relay, hidden_hashes=set())
        for row in movies + shows:
            self.assertNotIn("?t=", row.get("art") or "")
            if row.get("art"):
                self.assertTrue(row["art"].startswith("/tv/api/kiosk/art?kind="))
                self.assertEqual(row.get("poster"), row["art"])

        # Non-admin member cannot export clean M3U
        member_id = self.accounts.create_user("成员", "user")
        member_cookie = "tvs=" + self.accounts.new_session(member_id, "phone")
        st, _, _ = self._req("GET", "/api/live/export-clean.m3u", headers={"Cookie": member_cookie})
        self.assertEqual(st, 404)

        # Kiosk forget removes host sessions
        res = self.relay.kiosk.create("host-x", label="Party")
        self.assertTrue(res["ok"])
        self.relay.kiosk.forget("host-x")
        self.assertEqual(self.relay.kiosk.list_sessions("host-x")["sessions"], [])

        # Kiosk forget(0) removes uid "0", while forget(None)/forget("") target "default"
        self.relay.kiosk.create(0, label="ZeroHost")
        self.relay.kiosk.create("default", label="DefaultHost")
        self.relay.kiosk.forget(0)
        self.assertEqual(self.relay.kiosk.list_sessions(0)["sessions"], [])
        self.assertEqual(len(self.relay.kiosk.list_sessions("default")["sessions"]), 1)
        self.relay.kiosk.forget(None)
        self.assertEqual(self.relay.kiosk.list_sessions("default")["sessions"], [])

    def test_kiosk_custom_and_season_art_head_lazy_poster_and_person_kids_role_counts(self) -> None:
        import base64
        from server.relay import library as library_mod

        png_1x1 = base64.b64decode(
            "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
        )
        media_dir = self.root / "kiosk_media"
        (media_dir / "SeasonShow" / "Season 1").mkdir(parents=True)
        (media_dir / "SeasonShow" / "Season 1" / "S01E01.mp4").write_bytes(b"\x00" * 64)
        (media_dir / "SeasonShow" / "Season 2").mkdir(parents=True)
        (media_dir / "SeasonShow" / "Season 2" / "S02E01.mp4").write_bytes(b"\x00" * 64)
        (media_dir / "KidsAnim (2021).720p.mp4").write_bytes(b"\x00" * 64)
        (media_dir / "AdultFilm (2022).720p.mp4").write_bytes(b"\x00" * 64)

        lib = library_mod.Library(self.root, log=lambda _m: None, clock=self.clock, background=False)
        lib.pace = False
        lib.douban.image = lambda _url: ("png", png_1x1)
        self.relay.library = lib
        library_mod.wired(self.relay)
        self.assertTrue(lib.add({"kind": "local", "path": str(media_dir), "name": "KioskLib"})["ok"])

        ep_s1 = next(i for i in lib.items() if i.get("kind") == "episode" and i.get("season") == 1)
        kids_movie = next(i for i in lib.items() if i.get("title") == "KidsAnim")
        adult_movie = next(i for i in lib.items() if i.get("title") == "AdultFilm")
        show_id = lib.show_key(ep_s1["show"])

        # Season-1 matched meta WITHOUT pre-cached poster file on disk (tests lazy library._poster fallback!)
        lib.meta.put(f"s{show_id}-1", {
            "state": "matched",
            "id": "888001",
            "title": "分季匹配剧 第一季",
            "year": 2023,
            "rating": 8.9,
            "img": "https://img1.doubanio.com/view/photo/s_ratio_poster/public/p888001.jpg",
            "genres": ["动画"],
            "actors": ["张伟"],
        })
        lib.meta.put("m" + kids_movie["id"], {
            "state": "matched",
            "id": "888002",
            "title": "KidsAnim",
            "year": 2021,
            "rating": 8.5,
            "genres": ["动画"],
            "directors": ["张伟"],
        })
        lib.meta.put("m" + adult_movie["id"], {
            "state": "matched",
            "id": "888003",
            "title": "AdultFilm",
            "year": 2022,
            "rating": 8.7,
            "genres": ["惊悚"],
            "directors": ["张伟"],
            "actors": ["张伟"],
        })

        # Set custom poster on KidsAnim
        code, custom_res = lib.set_custom_art({
            "key": "m" + kids_movie["id"],
            "slot": "poster",
            "data": base64.b64encode(png_1x1).decode("ascii"),
        })
        self.assertEqual(code, 200)
        custom_name = custom_res["url"].rsplit("/", 1)[-1]

        movies, shows = libinsights.safe_kiosk_library(self.relay, hidden_hashes=set())
        kids_row = next(m for m in movies if m["id"] == kids_movie["id"])
        self.assertEqual(kids_row["art"], f"/tv/api/kiosk/art?kind=custom&id={custom_name}")
        self.assertEqual(shows[0]["art"], f"/tv/api/kiosk/art?kind=meta&id=s{show_id}-1")

        # Create kiosk session and test GET & HEAD /api/kiosk/art (no session cookie!)
        st, _, raw = self._req("POST", "/api/kiosk/create", {"label": "ArtTest"}, {"Cookie": self.cookie})
        self.assertEqual(st, 200)
        token = json.loads(raw)["session"]["url"].split("?t=", 1)[1]

        # Invalid token on HEAD -> 401
        st_bad_h, _, body_bad_h = self._req("HEAD", f"/api/kiosk/art?kind=custom&id={custom_name}&t=bad")
        self.assertEqual(st_bad_h, 401)
        self.assertEqual(body_bad_h, b"")

        # Valid HEAD & GET on custom art + verify NO duplicate X-Content-Type-Options header
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            conn.request("GET", f"/api/kiosk/art?kind=custom&id={custom_name}&t={token}")
            resp = conn.getresponse()
            raw_list_hdrs = resp.getheaders()
            body_get = resp.read()
            self.assertEqual(resp.status, 200)
            self.assertEqual(body_get, png_1x1)
            xcto = [v for k, v in raw_list_hdrs if k.lower() == "x-content-type-options"]
            self.assertEqual(xcto, ["nosniff"])
        finally:
            conn.close()

        st_head_c, hdr_head_c, body_head_c = self._req("HEAD", f"/api/kiosk/art?kind=custom&id={custom_name}&t={token}")
        self.assertEqual(st_head_c, 200)
        self.assertEqual(body_head_c, b"")
        self.assertEqual(int(hdr_head_c.get("Content-Length") or hdr_head_c.get("content-length") or 0), len(png_1x1))

        # HEAD on season meta art triggers lazy _poster() fetch and succeeds with 200
        st_head_m, hdr_head_m, body_head_m = self._req("HEAD", f"/api/kiosk/art?kind=meta&id=s{show_id}-1&t={token}")
        self.assertEqual(st_head_m, 200)
        self.assertEqual(body_head_m, b"")
        self.assertEqual(int(hdr_head_m.get("Content-Length") or hdr_head_m.get("content-length") or 0), len(png_1x1))

        # Unmatched meta entry must 404 even if poster field is forged
        lib.meta.put("m" + adult_movie["id"], {
            "state": "miss", "poster": "douban-888001.png",
        })
        self.assertEqual(
            self._req("GET", f"/api/kiosk/art?kind=meta&id=m{adult_movie['id']}&t={token}")[0], 404,
        )
        # Restore adult_movie meta for person test
        lib.meta.put("m" + adult_movie["id"], {
            "state": "matched", "id": "888003", "title": "AdultFilm", "year": 2022, "rating": 8.7,
            "genres": ["惊悚"], "directors": ["张伟"], "actors": ["张伟"],
        })

        # Person filmography recomputes role_counts after Kids Mode filtering!
        st_p0, _, raw_p0 = self._req(
            "GET", "/api/library/person?name=%E5%BC%A0%E4%BC%9F", headers={"Cookie": self.cookie},
        )
        self.assertEqual(st_p0, 200)
        p0 = json.loads(raw_p0)
        self.assertEqual(p0["role_counts"], {"director": 2, "actor": 2})
        self.assertEqual(p0["total"], 3)

        self.assertEqual(self._req("POST", "/api/kids/config", {
            "enabled": True, "allowed_tags": ["动画"],
        }, {"Cookie": self.cookie})[0], 200)
        st_p1, _, raw_p1 = self._req(
            "GET", "/api/library/person?name=%E5%BC%A0%E4%BC%9F", headers={"Cookie": self.cookie},
        )
        self.assertEqual(st_p1, 200)
        p1 = json.loads(raw_p1)
        self.assertEqual([m["title"] for m in p1["movies"]], ["KidsAnim"])
        self.assertEqual([s["title"] for s in p1["shows"]], ["分季匹配剧 第一季"])
        self.assertEqual(p1["role_counts"], {"director": 1, "actor": 1})
        self.assertEqual(p1["total"], 2)


if __name__ == "__main__":
    unittest.main()
