"""Tests for server/relay/health.py and GET /api/health/summary."""

from __future__ import annotations

import http.client
import json
import os
import shutil
import sys
import tempfile
import threading
import unittest
from collections import namedtuple
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from server.relay import health, web
from server.relay.state import State

KEY = "health-test-key-0123456789"
_Usage = namedtuple("usage", ["total", "used", "free"])


def _check_map(summary: dict) -> dict[str, dict]:
    return {item["id"]: item for item in summary["checks"]}


class HealthUnitTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.state_dir = Path(self.tmp.name)
        self.now = 1_700_000_000.0

    def tearDown(self):
        self.tmp.cleanup()

    def _make_db(self, size: int = 2048) -> Path:
        db = self.state_dir / "tv.db"
        db.write_bytes(b"0" * size)
        return db

    def _make_backup(self, name: str, age_sec: float) -> Path:
        backups = self.state_dir / "backups"
        backups.mkdir(parents=True, exist_ok=True)
        path = backups / name
        path.write_bytes(b"PK\x05\x06" + b"\x00" * 18)
        mtime = self.now - age_sec
        os.utime(path, (mtime, mtime))
        return path

    def test_healthy_summary(self):
        self._make_db(4096)
        self._make_backup("settings-20231114.zip", age_sec=3600)
        with mock.patch.object(
            shutil, "disk_usage", return_value=_Usage(100 * health.GIB, 20 * health.GIB, 80 * health.GIB)
        ):
            summary = health.build_health_summary(
                state_dir=self.state_dir,
                library_summary={"movies": 12, "shows": 4, "unmatched": 1, "source_errors": 0},
                cache_summary={"used_bytes": 500 * health.MIB, "limit_bytes": 10 * health.GIB},
                watchparty_rooms=2,
                vault_configured=True,
                devices_online=1,
                devices_total=3,
                version="0.4.7",
                now=self.now,
            )

        self.assertTrue(summary["ok"])
        self.assertEqual(summary["version"], "0.4.7")
        self.assertEqual(summary["overall"], "ok")
        self.assertEqual(summary["generated_at"], int(self.now))

        checks = _check_map(summary)
        self.assertEqual(checks["disk"]["level"], "ok")
        self.assertEqual(checks["db"]["level"], "ok")
        self.assertEqual(checks["backup"]["level"], "ok")
        self.assertEqual(checks["library"]["level"], "ok")
        self.assertEqual(checks["cache"]["level"], "ok")
        self.assertEqual(checks["vault"]["level"], "ok")
        self.assertEqual(checks["vault"]["detail"], "已启用")

        metrics = summary["metrics"]
        self.assertEqual(metrics["disk_free_bytes"], 80 * health.GIB)
        self.assertEqual(metrics["db_bytes"], 4096)
        self.assertEqual(metrics["backup_age_sec"], 3600)
        self.assertEqual(metrics["devices_online"], 1)
        self.assertEqual(metrics["devices_total"], 3)
        self.assertEqual(metrics["watchparty_rooms"], 2)
        self.assertTrue(metrics["vault_configured"])
        self.assertEqual(metrics["cache_used_bytes"], 500 * health.MIB)
        self.assertEqual(metrics["cache_limit_bytes"], 10 * health.GIB)

    def test_disk_warn_under_5gb(self):
        self._make_db()
        self._make_backup("settings-20231114.zip", age_sec=60)
        free = 3 * health.GIB
        with mock.patch.object(shutil, "disk_usage", return_value=_Usage(50 * health.GIB, 47 * health.GIB, free)):
            summary = health.build_health_summary(state_dir=self.state_dir, now=self.now)
        checks = _check_map(summary)
        self.assertEqual(checks["disk"]["level"], "warn")
        self.assertEqual(summary["overall"], "warn")
        self.assertEqual(summary["metrics"]["disk_free_bytes"], free)

    def test_disk_bad_under_1gb(self):
        self._make_db()
        self._make_backup("settings-20231114.zip", age_sec=60)
        free = 512 * health.MIB
        with mock.patch.object(shutil, "disk_usage", return_value=_Usage(50 * health.GIB, 49 * health.GIB, free)):
            summary = health.build_health_summary(state_dir=self.state_dir, now=self.now)
        checks = _check_map(summary)
        self.assertEqual(checks["disk"]["level"], "bad")
        self.assertEqual(summary["overall"], "bad")
        self.assertEqual(summary["metrics"]["disk_free_bytes"], free)

    def test_backup_fresh_stale_and_missing(self):
        self._make_db()
        with mock.patch.object(
            shutil, "disk_usage", return_value=_Usage(100 * health.GIB, 20 * health.GIB, 80 * health.GIB)
        ):
            # Missing backup -> warn
            missing = health.build_health_summary(state_dir=self.state_dir, now=self.now)
            self.assertEqual(_check_map(missing)["backup"]["level"], "warn")
            self.assertIsNone(missing["metrics"]["backup_age_sec"])
            self.assertEqual(missing["overall"], "warn")

            # Stale backup (> 48h) -> warn
            self._make_backup("settings-20231110.zip", age_sec=49 * 3600)
            stale = health.build_health_summary(state_dir=self.state_dir, now=self.now)
            self.assertEqual(_check_map(stale)["backup"]["level"], "warn")
            self.assertEqual(stale["metrics"]["backup_age_sec"], 49 * 3600)

            # Newer fresh backup (<= 48h) overrides older stale backup -> ok
            self._make_backup("settings-20231114.zip", age_sec=48 * 3600)
            fresh = health.build_health_summary(state_dir=self.state_dir, now=self.now)
            self.assertEqual(_check_map(fresh)["backup"]["level"], "ok")
            self.assertEqual(fresh["metrics"]["backup_age_sec"], 48 * 3600)
            self.assertEqual(fresh["overall"], "ok")

    def test_library_source_error_warns(self):
        self._make_db()
        self._make_backup("settings-20231114.zip", age_sec=100)
        with mock.patch.object(
            shutil, "disk_usage", return_value=_Usage(100 * health.GIB, 20 * health.GIB, 80 * health.GIB)
        ):
            summary = health.build_health_summary(
                state_dir=self.state_dir,
                library_summary={"movies": 10, "shows": 3, "unmatched": 2, "source_errors": 1},
                now=self.now,
            )
        checks = _check_map(summary)
        self.assertEqual(checks["library"]["level"], "warn")
        self.assertIn("1", checks["library"]["detail"])
        self.assertEqual(summary["overall"], "warn")

    def test_high_cache_warns_at_95_percent(self):
        self._make_db()
        self._make_backup("settings-20231114.zip", age_sec=100)
        with mock.patch.object(
            shutil, "disk_usage", return_value=_Usage(100 * health.GIB, 20 * health.GIB, 80 * health.GIB)
        ):
            summary_ok = health.build_health_summary(
                state_dir=self.state_dir,
                cache_summary={"used_bytes": 94, "limit_bytes": 100},
                now=self.now,
            )
            self.assertEqual(_check_map(summary_ok)["cache"]["level"], "ok")

            summary_warn = health.build_health_summary(
                state_dir=self.state_dir,
                cache_summary={"used_bytes": 95, "limit_bytes": 100},
                now=self.now,
            )
            self.assertEqual(_check_map(summary_warn)["cache"]["level"], "warn")
            self.assertEqual(summary_warn["overall"], "warn")

    def test_no_secrets_leaked_from_state_dir(self):
        self._make_db()
        self._make_backup("settings-20231114.zip", age_sec=100)
        secrets_dir = self.state_dir / "secrets" / "bilibili"
        secrets_dir.mkdir(parents=True)
        (secrets_dir / "1.json").write_text('{"SESSDATA": "SUPER_SECRET_COOKIE_XYZ"}', encoding="utf-8")
        vault_dir = self.state_dir / "vault"
        vault_dir.mkdir(parents=True)
        (vault_dir / "default.json").write_text(
            '{"pin_hash": "DEADBEEFPINHASH", "items": [{"title": "SECRET_ITEM"}]}', encoding="utf-8"
        )
        (self.state_dir / "relay-key.txt").write_text("SECRET_RELAY_KEY_999", encoding="utf-8")

        summary = health.build_health_summary(
            state_dir=self.state_dir,
            vault_configured=False,
            now=self.now,
        )
        raw = json.dumps(summary, ensure_ascii=False)
        for needle in (
            "SESSDATA",
            "SUPER_SECRET_COOKIE_XYZ",
            "DEADBEEFPINHASH",
            "SECRET_ITEM",
            "SECRET_RELAY_KEY_999",
            "pin_hash",
            "cookie",
            "token",
        ):
            self.assertNotIn(needle.lower(), raw.lower())
        self.assertEqual(_check_map(summary)["vault"]["detail"], "未启用")

    def test_state_dir_none_and_missing_db(self):
        summary_none = health.build_health_summary(state_dir=None, now=self.now)
        self.assertTrue(summary_none["ok"])
        self.assertEqual(summary_none["overall"], "ok")
        self.assertIsNone(summary_none["metrics"]["disk_free_bytes"])
        self.assertIsNone(summary_none["metrics"]["db_bytes"])
        self.assertIsNone(summary_none["metrics"]["backup_age_sec"])
        self.assertIn("vault", _check_map(summary_none))

        summary_missing_db = health.build_health_summary(state_dir=self.state_dir, now=self.now)
        checks = _check_map(summary_missing_db)
        self.assertEqual(checks["db"]["level"], "warn")
        self.assertEqual(checks["backup"]["level"], "warn")
        self.assertEqual(summary_missing_db["overall"], "warn")


class _FakeVault:
    def status(self, uid, session_id):
        return {"configured": True, "unlocked": False, "items": [{"title": "MUST_NOT_APPEAR"}]}


class _FakeMeta:
    def all(self):
        return {"m1": {"state": "matched"}, "sS1": {"state": "unmatched"}}


class _FakeLibrary:
    def __init__(self):
        self.meta = _FakeMeta()

    def items(self):
        return [
            {"id": "1", "kind": "movie"},
            {"id": "2", "kind": "episode", "show": "Demo"},
        ]

    def meta_key(self, item):
        return "m" + item["id"]

    def show_key(self, name):
        return "S1"

    def _load_sources(self):
        return [{"id": "src1", "ok": False, "error": "timeout"}]

    def cache_view(self):
        return {"used_bytes": 96, "limit_bytes": 100}


class HealthWebIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "tv.db").write_bytes(b"x" * 1024)
        backups = self.root / "backups"
        backups.mkdir()
        (backups / "settings-20261231.zip").write_bytes(b"PK\x05\x06" + b"\x00" * 18)

        self.state = State(self.root / "relay-state.json")
        self.relay = web.Relay(
            self.state,
            client=None,
            channels_out=self.root / "relay-channels.txt",
            ffmpeg="/opt/ff",
            key=KEY,
            log=lambda _m: None,
            selfhost=web.setup.SelfHost(),
        )
        self.relay.library = _FakeLibrary()
        self.relay.vault = _FakeVault()
        self.relay.watchparty.create_room("u1", "Host")

        self.streams, self.manage = web.make_servers(self.relay, 0, 0)
        for server in (self.streams, self.manage):
            threading.Thread(target=server.serve_forever, daemon=True).start()

    def tearDown(self):
        for server in (self.streams, self.manage):
            server.shutdown()
            server.server_close()
        self.tmp.cleanup()

    def _get(self, path: str, headers: dict | None = None):
        conn = http.client.HTTPConnection("127.0.0.1", self.manage.server_address[1], timeout=5)
        try:
            conn.request("GET", path, headers=headers or {})
            resp = conn.getresponse()
            body = resp.read()
            return resp.status, body, dict(resp.getheaders())
        finally:
            conn.close()

    def test_unauthenticated_is_404(self):
        status, _body, _headers = self._get("/api/health/summary")
        self.assertEqual(status, 404)

    def test_authenticated_returns_health_summary(self):
        status, body, _headers = self._get("/api/health/summary", headers={"X-Key": KEY})
        self.assertEqual(status, 200)
        data = json.loads(body.decode("utf-8"))
        self.assertTrue(data["ok"])
        self.assertIn(data["overall"], ("ok", "warn", "bad"))
        self.assertIsInstance(data["checks"], list)
        self.assertIsInstance(data["metrics"], dict)

        checks = _check_map(data)
        self.assertIn("db", checks)
        self.assertIn("backup", checks)
        self.assertIn("library", checks)
        self.assertIn("cache", checks)
        self.assertIn("vault", checks)
        self.assertEqual(checks["library"]["level"], "warn")
        self.assertEqual(checks["cache"]["level"], "warn")
        self.assertEqual(checks["vault"]["detail"], "已启用")
        self.assertEqual(data["metrics"]["watchparty_rooms"], 1)
        self.assertTrue(data["metrics"]["vault_configured"])
        self.assertEqual(data["metrics"]["cache_used_bytes"], 96)
        self.assertEqual(data["metrics"]["cache_limit_bytes"], 100)
        self.assertNotIn("MUST_NOT_APPEAR", body.decode("utf-8"))

    def test_health_warn_bad_level_webhook_dedup_and_backup_done_webhook(self):
        from server.tenancy.accounts import Accounts

        dispatched: list[tuple[str, str, str]] = []
        enabled_flag = [False]

        class _SpyWebhooks:
            @staticmethod
            def dispatch_async(event: str, title: str, message: str) -> bool:
                if not enabled_flag[0]:
                    return False
                dispatched.append((event, title, message))
                return True

        self.relay.webhooks = _SpyWebhooks()

        # 1. While webhooks disabled (dispatch_async returns False), _health_warn_sent MUST NOT lock out future sends!
        with mock.patch.object(
            shutil, "disk_usage", return_value=_Usage(50 * health.GIB, 49 * health.GIB, 512 * health.MIB)
        ):
            status, body, _ = self._get("/api/health/summary", headers={"X-Key": KEY})
            self.assertEqual(status, 200)
            self.assertEqual(json.loads(body)["overall"], "bad")
            self.assertEqual(dispatched, [])
            self.assertEqual(self.relay._health_warn_sent, {})

            # 2. Enable webhooks -> immediate next request dispatches health_warn for "bad" overall with check titles!
            enabled_flag[0] = True
            status, _, _ = self._get("/api/health/summary", headers={"X-Key": KEY})
            self.assertEqual(status, 200)
            self.assertEqual(len(dispatched), 1)
            self.assertEqual(dispatched[0][0], "health_warn")
            self.assertIn("bad", dispatched[0][1])
            self.assertIn("磁盘空间", dispatched[0][2])

        # 3. Minor free-space fluctuation with same id:level signature does NOT spam duplicate alerts within 6h
        with mock.patch.object(
            shutil, "disk_usage", return_value=_Usage(50 * health.GIB, 49 * health.GIB, 400 * health.MIB)
        ):
            self._get("/api/health/summary", headers={"X-Key": KEY})
            self.assertEqual(len(dispatched), 1)

        # 4. POST /api/admin/backup/offsite dispatches backup_done webhook
        with tempfile.TemporaryDirectory() as offsite_td, tempfile.TemporaryDirectory() as acc_td:
            acc_root = Path(acc_td)
            accounts = Accounts(acc_root / "tv.db")
            try:
                admin_uid = accounts.create_user("管理员", "admin")
                tok = accounts.new_session(admin_uid, "pc")
                r2 = web.Relay(
                    None, None, None, "/opt/ff", KEY,
                    accounts=accounts, devices_dir=acc_root / "devices",
                    log=lambda _m: None, selfhost=web.setup.SelfHost(),
                )
                r2.selfhost_data = acc_root
                r2.webhooks = _SpyWebhooks()
                s2, m2 = web.make_servers(r2, 0, 0)
                s2.server_close()
                threading.Thread(target=m2.serve_forever, daemon=True).start()
                try:
                    conn = http.client.HTTPConnection("127.0.0.1", m2.server_address[1], timeout=10)
                    try:
                        payload = json.dumps({"target_dir": offsite_td, "logins": False}).encode("utf-8")
                        conn.request(
                            "POST", "/api/admin/backup/offsite", body=payload,
                            headers={"Cookie": f"tvs={tok}", "Content-Type": "application/json"},
                        )
                        resp = conn.getresponse()
                        resp_data = json.loads(resp.read())
                        self.assertEqual(resp.status, 200)
                        self.assertTrue(resp_data["ok"])
                    finally:
                        conn.close()
                finally:
                    m2.shutdown()
                    m2.server_close()
            finally:
                accounts.close()
            self.assertEqual(dispatched[-1][0], "backup_done")
            self.assertEqual(dispatched[-1][1], "备份已完成")


if __name__ == "__main__":
    unittest.main()
