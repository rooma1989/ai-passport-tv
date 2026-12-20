"""Offline unit tests for LanAuth queue, recover_cli, admin subcommands, and reconnect.html."""

from __future__ import annotations

import contextlib
import io
import os
import re
import stat
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from server.relay.state import State
from server.selfhost import recover_cli
from server.tenancy import admin as tenancy_admin
from server.tenancy.accounts import Accounts
from server.tenancy.lanauth import LanAuth, is_lan_ip
from server.tenancy.phonelinks import PhoneLinks
from server.tenancy.tickets import Limited


class LanIpTests(unittest.TestCase):
    def test_accepts_loopback_rfc1918_and_link_local_including_v4_mapped(self):
        allowed = (
            "127.0.0.1",
            "127.0.1.5",
            "::1",
            "::ffff:127.0.0.1",
            "10.0.0.8",
            "172.16.0.1",
            "172.31.255.254",
            "192.168.1.42",
            "::ffff:192.168.1.42",
            "::ffff:10.1.2.3",
            "169.254.12.34",
            "fe80::1",
            "fd12:3456:789a::1",
        )
        for ip in allowed:
            self.assertTrue(is_lan_ip(ip), ip)

    def test_rejects_public_tun_cgnat_unspecified_and_bad_ips(self):
        denied = (
            "8.8.8.8",
            "1.1.1.1",
            "203.0.113.5",
            "::ffff:8.8.8.8",
            "198.18.0.1",
            "100.64.0.1",
            "172.32.0.1",
            "0.0.0.0",
            "::",
            "2001:4860:4860::8888",
            "2001:db8::1",
            "",
            "not-an-ip",
        )
        for ip in denied:
            self.assertFalse(is_lan_ip(ip), ip)


class LanAuthMultiUserTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.now = 10000.0
        self.accounts = Accounts(Path(self.tmp.name) / "tv.db", clock=lambda: self.now)
        self.addCleanup(self.accounts.close)
        self.admin = self.accounts.create_user("管理员", "admin")
        self.lan = LanAuth(accounts=self.accounts)

    def test_rejects_non_lan_ip(self):
        with self.assertRaises(PermissionError):
            self.lan.request("8.8.8.8", "Mozilla/5.0")

    def test_request_pending_approve_and_strict_one_time_poll(self):
        req = self.lan.request("::ffff:192.168.1.22", "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0) Safari/604.1")
        self.assertEqual(req["expires_in"], 180)
        self.assertRegex(req["code"], r"^\d{4}$")
        self.assertTrue(len(req["req_id"]) >= 16)
        self.assertTrue(len(req["secret"]) >= 20)

        items = self.lan.pending()
        self.assertEqual(len(items), 1)
        self.assertEqual(set(items[0]), {"req_id", "code", "device", "ip", "expires_in"})
        self.assertNotIn("secret", items[0])
        self.assertNotIn("token", items[0])
        self.assertEqual(items[0]["ip"], "192.168.1.22")

        # Wrong secret does not consume or reveal state.
        self.assertEqual(self.lan.poll(req["req_id"], "wrong-secret"), {"state": "expired"})
        self.assertEqual(self.lan.poll(req["req_id"], req["secret"])["state"], "pending")

        decided = self.lan.decide(req["req_id"], accept=True, approver_user_id=self.admin, approver_ip="127.0.0.1")
        self.assertTrue(decided["ok"])
        self.assertEqual(self.lan.pending(), [])

        # Wrong secret still fails after approval and does not consume token.
        self.assertEqual(self.lan.poll(req["req_id"], "wrong-secret"), {"state": "expired"})

        polled = self.lan.poll(req["req_id"], req["secret"])
        self.assertEqual(polled["state"], "approved")
        token = polled["token"]
        session = self.accounts.session(token)
        self.assertIsNotNone(session)
        self.assertEqual((session["kind"], session["user_id"]), ("phone", self.admin))

        # Session lasts 180 days.
        self.now += 179 * 24 * 3600
        self.assertIsNotNone(self.accounts.session(token))
        self.now += 2 * 24 * 3600
        self.assertIsNone(self.accounts.session(token))

        # Second poll is strictly expired / one-time.
        self.assertEqual(self.lan.poll(req["req_id"], req["secret"]), {"state": "expired"})
        audits = [row["action"] for row in self.accounts.audit_rows(10)]
        self.assertIn("login.lan_approve", audits)

    def test_reject_and_double_decide(self):
        req = self.lan.request("192.168.1.33", "Mozilla/5.0 Android Chrome/120.0")
        res = self.lan.decide(req["req_id"], accept=False, approver_user_id=self.admin)
        self.assertEqual(res, {"ok": True, "state": "rejected"})
        self.assertEqual(self.lan.pending(), [])
        self.assertEqual(self.lan.poll(req["req_id"], req["secret"]), {"state": "rejected"})
        again = self.lan.decide(req["req_id"], accept=True, approver_user_id=self.admin)
        self.assertFalse(again["ok"])

    def test_rate_limit_and_queue_cap_and_expiry(self):
        for i in range(6):
            ip = "192.168.1.50" if i < 5 else "::ffff:192.168.1.50"
            self.lan.request(ip, "Safari")
        with self.assertRaises(Limited):
            self.lan.request("192.168.1.50", "Safari")

        # Global cap of 10 pending entries across different LAN IPs (6 already queued).
        for idx in range(4):
            self.lan.request(f"192.168.2.{10 + idx}", "Chrome")
        with self.assertRaises(Limited):
            self.lan.request("192.168.2.99", "Chrome")

        # Advance past TTL (180s): queue empties and expired entries cannot be decided or polled.
        first_id = self.lan.pending()[0]["req_id"]
        self.now += 181
        self.assertEqual(self.lan.pending(), [])
        self.assertFalse(self.lan.decide(first_id, accept=True)["ok"])

        # Advance past rate limit window (600s): IP can request again.
        self.now += 500
        fresh = self.lan.request("192.168.1.50", "Safari")
        self.assertEqual(self.lan.poll(fresh["req_id"], fresh["secret"])["state"], "pending")


class LanAuthSingleUserTests(unittest.TestCase):
    def test_single_user_state_session_minting_and_save(self):
        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "relay-state.json"
            state = State(state_path)
            now = 5000.0
            lan = LanAuth(state=state, clock=lambda: now)
            req = lan.request("192.168.1.77", "Mozilla/5.0 (iPhone) Safari")
            res = lan.decide(req["req_id"], accept=True)
            self.assertEqual(res, {"ok": True, "state": "approved"})
            polled = lan.poll(req["req_id"], req["secret"])
            self.assertEqual(polled["state"], "approved")
            token = polled["token"]
            self.assertTrue(state.session_ok(token, now))
            reloaded = State(state_path)
            self.assertTrue(reloaded.session_ok(token, now))


class RecoverCliAndAdminTests(unittest.TestCase):
    def test_recover_cli_multi_user(self):
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp)
            db_path = data_dir / "tv.db"
            accounts = Accounts(db_path)
            accounts.create_user("爸妈", "admin")
            accounts.close()

            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = recover_cli.main(["--data", str(data_dir), "--port", "8090"], lan_ip="192.168.1.88")
            self.assertEqual(rc, 0)
            out = buf.getvalue()
            self.assertIn("http://192.168.1.88:8090/TV/P/", out)
            self.assertIn("http://rootv.local:8090/TV/P/", out)
            self.assertIn("http://localhost:8090/tv/local-login?t=", out)

            m_phone = re.search(r"http://192\.168\.1\.88:8090/TV/P/([A-Z2-7]{26})", out)
            m_local = re.search(r"/tv/local-login\?t=([A-Z2-7]{26})", out)
            self.assertIsNotNone(m_phone)
            self.assertIsNotNone(m_local)

            accounts = Accounts(db_path)
            try:
                links = PhoneLinks(accounts)
                self.assertEqual(links.origin_of(token=m_phone.group(1))["origin"], "admin")
                self.assertEqual(links.origin_of(token=m_local.group(1))["origin"], "local")
            finally:
                accounts.close()

    def test_recover_cli_single_user_key_file_and_reset(self):
        with tempfile.TemporaryDirectory() as tmp:
            key_path = Path(tmp) / "secrets" / "relay.key"
            key_path.parent.mkdir(parents=True)
            key_path.write_text("initial-secret-key-0123456789\n", encoding="utf-8")

            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = recover_cli.main(["--key-file", str(key_path), "--port", "18080"], lan_ip="192.168.1.12")
            self.assertEqual(rc, 0)
            out = buf.getvalue()
            self.assertIn("initial-secret-key-0123456789", out)
            self.assertIn("http://192.168.1.12:18080/tv/?k=initial-secret-key-0123456789", out)

            buf_reset = io.StringIO()
            with contextlib.redirect_stdout(buf_reset):
                rc = recover_cli.main(
                    ["--key-file", str(key_path), "--port", "18080", "--reset-key"],
                    lan_ip="192.168.1.12",
                )
            self.assertEqual(rc, 0)
            rotated = key_path.read_text(encoding="utf-8").strip()
            self.assertNotEqual(rotated, "initial-secret-key-0123456789")
            self.assertIn(f"http://192.168.1.12:18080/tv/?k={rotated}", buf_reset.getvalue())
            if os.name == "posix":
                self.assertEqual(stat.S_IMODE(key_path.stat().st_mode), 0o600)

    def test_admin_local_login_and_key_info(self):
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp)
            db_path = data_dir / "tv.db"
            accounts = Accounts(db_path)
            admin_id = accounts.create_user("主管理员", "admin")
            accounts.set_meta("public_url", "http://192.168.1.20:8090")
            accounts.close()

            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = tenancy_admin.main(["--db", str(db_path), "local-login"])
            self.assertEqual(rc, 0)
            out = buf.getvalue()
            self.assertIn("http://localhost:8090/tv/local-login?t=", out)

            buf_uid = io.StringIO()
            with contextlib.redirect_stdout(buf_uid):
                rc = tenancy_admin.main(["--db", str(db_path), "local-login", "--user-id", str(admin_id)])
            self.assertEqual(rc, 0)
            m = re.search(r"/tv/local-login\?t=([A-Z2-7]{26})", buf_uid.getvalue())
            self.assertIsNotNone(m)

            # key-info works even without tv.db (single-user mode)
            solo_key = data_dir / "solo.key"
            solo_key.write_text("solo-relay-key-abcdef0123456789\n", encoding="utf-8")
            buf_key = io.StringIO()
            with contextlib.redirect_stdout(buf_key):
                rc = tenancy_admin.main(["--db", str(data_dir / "missing.db"), "key-info", "--key-file", str(solo_key)])
            self.assertEqual(rc, 0)
            self.assertIn("solo-relay-key-abcdef0123456789", buf_key.getvalue())

            buf_key_reset = io.StringIO()
            with contextlib.redirect_stdout(buf_key_reset):
                rc = tenancy_admin.main(
                    ["--db", str(data_dir / "missing.db"), "key-info", "--key-file", str(solo_key), "--reset"]
                )
            self.assertEqual(rc, 0)
            new_key = solo_key.read_text(encoding="utf-8").strip()
            self.assertNotEqual(new_key, "solo-relay-key-abcdef0123456789")
            self.assertIn(new_key, buf_key_reset.getvalue())


class ReconnectHtmlTests(unittest.TestCase):
    def test_reconnect_html_is_standalone_and_csp_safe(self):
        html_path = ROOT / "server" / "relay" / "assets" / "reconnect.html"
        self.assertTrue(html_path.is_file())
        text = html_path.read_text(encoding="utf-8")
        self.assertNotIn("http://", text)
        self.assertNotIn("https://", text)
        self.assertNotRegex(text, r"\son[a-z]+\s*=")
        for expected in (
            "一键请求电脑授权",
            "api/lan-auth/request",
            "api/lan-auth/poll",
            "输入 8 位登录码",
            "/tv/p",
            "这台电脑直接打开",
            "api/local-recover",
            "/tv/console",
        ):
            self.assertIn(expected, text)


if __name__ == "__main__":
    unittest.main()
