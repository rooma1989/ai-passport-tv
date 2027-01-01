"""Milestone 9 (v0.5.7) tests: SSRF-safe Webhooks (#33) & Off-site Backup / Diff (#35)."""

from __future__ import annotations

import hashlib
import io
import json
import os
import socket
import stat
import sys
import tempfile
import threading
import time
import unittest
import unittest.mock
import urllib.error
import urllib.request
import zipfile
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from server.relay import setup, web, webhooks
from server.selfhost import backup
from server.tenancy.accounts import Accounts

from test_relay_web import KEY, FakeClient, FakeYouTube
from test_selfhost_backup import seed

CHROME = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 Chrome/129.0 Safari/537.36"
PUBLIC_IP = "93.184.216.34"
PUBLIC_IPV6 = "2606:2800:220:1:248:1893:25c8:1946"


def _fake_resolve(mapping: dict[str, list[str]]):
    def resolve(host, port, type=socket.SOCK_STREAM):
        ips = mapping.get(host)
        if not ips:
            raise socket.gaierror("not found")
        out = []
        for ip in ips:
            family = socket.AF_INET6 if ":" in ip else socket.AF_INET
            out.append((family, type, 0, "", (ip, port)))
        return out
    return resolve


class WebhookUnitTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.state_dir = Path(self.tmp.name)
        self.now = 1760000000.0
        self.resolve = _fake_resolve({
            "hooks.example.com": [PUBLIC_IP],
            "v6.example.com": [PUBLIC_IPV6],
            "mixed.example.com": [PUBLIC_IP, "10.0.0.5"],
            "private.example.com": ["127.0.0.1"],
            "mapped.example.com": ["::ffff:127.0.0.1"],
            "meta.example.com": ["169.254.169.254"],
        })

    def tearDown(self):
        self.tmp.cleanup()

    def test_validate_webhook_url_blocks_ssrf_and_invalid(self):
        bad_urls = [
            "",
            "http://hooks.example.com/secret",
            "file:///etc/passwd",
            "ftp://hooks.example.com/hook",
            "https:///no-host",
            "https://user:pass@hooks.example.com/hook",
            "https://127.0.0.1/hook",
            "https://10.0.0.1/hook",
            "https://172.16.0.1/hook",
            "https://192.168.1.1/hook",
            "https://169.254.169.254/latest/meta-data/",
            "https://0.0.0.0/hook",
            "https://[::1]/hook",
            "https://[::ffff:127.0.0.1]/hook",
            "https://[::ffff:169.254.169.254]/hook",
            "https://[fe80::1]/hook",
            "https://localhost/hook",
            "https://sub.localhost/hook",
            "https://private.example.com/hook",
            "https://mixed.example.com/hook",
            "https://mapped.example.com/hook",
            "https://meta.example.com/hook",
            "https://hooks.example.com/has space",
            "https://hooks.example.com/bad\r\nheader",
            "https://hooks.example.com/" + ("a" * 512),
            "https://unknown.example.invalid/hook",
        ]
        for url in bad_urls:
            ok, reason = webhooks.validate_webhook_url(url, resolve_fn=self.resolve)
            self.assertFalse(ok, f"should block: {url!r}")
            self.assertTrue(reason, f"missing reason for: {url!r}")

    def test_validate_webhook_url_allows_global_https(self):
        for url in (
            f"https://{PUBLIC_IP}/hook/token",
            f"https://[{PUBLIC_IPV6}]/hook/token",
            "https://hooks.example.com/api/webhooks/12345/secret?key=abc",
            "https://v6.example.com:8443/notify",
        ):
            ok, reason = webhooks.validate_webhook_url(url, resolve_fn=self.resolve)
            self.assertTrue(ok, f"should allow {url!r}: {reason}")

    def test_mask_url_hides_secret_path_and_query(self):
        masked = webhooks.mask_url("https://hooks.example.com/bot123456:SUPERSECRET/send?token=xyz#frag")
        self.assertEqual(masked, "https://hooks.example.com/...****")
        self.assertNotIn("SUPERSECRET", masked)
        self.assertNotIn("token", masked)
        self.assertNotIn("xyz", masked)
        self.assertEqual(webhooks.mask_url("https://hooks.example.com:8443/a/b"), "https://hooks.example.com:8443/...****")
        self.assertEqual(webhooks.mask_url(""), "")
        self.assertEqual(webhooks.mask_url("http://hooks.example.com/x"), "")

    def test_format_payload_for_all_providers(self):
        ts = 1700000123.9
        self.assertEqual(
            webhooks.format_payload("generic", "dvr_done", "录制完成", "新闻联播", ts=ts),
            {"event": "dvr_done", "title": "录制完成", "message": "新闻联播", "ts": 1700000123},
        )
        self.assertEqual(
            webhooks.format_payload("discord", "dvr_done", "录制完成", "新闻联播", ts=ts),
            {"content": "**录制完成**\n新闻联播"},
        )
        self.assertEqual(
            webhooks.format_payload("telegram", "dvr_done", "录制完成", "新闻联播", ts=ts),
            {"text": "录制完成\n新闻联播"},
        )
        self.assertEqual(
            webhooks.format_payload("bark", "dvr_done", "录制完成", "新闻联播", ts=ts),
            {"title": "录制完成", "body": "新闻联播"},
        )
        with self.assertRaises(ValueError):
            webhooks.format_payload("slack", "test", "t", "m", ts=ts)

    def test_store_perms_masking_and_validation(self):
        store = webhooks.WebhookStore(self.state_dir, clock=lambda: self.now, resolve_fn=self.resolve)
        secret_url = "https://hooks.example.com/webhooks/SECRET_ID/SECRET_TOKEN?auth=TOPSECRET"
        data, code = store.save_config(
            enabled=True,
            provider="discord",
            url=secret_url,
            events=["library_new", "backup_done"],
        )
        self.assertEqual(code, 200)
        self.assertTrue(data["ok"])
        self.assertTrue(data["configured"])
        self.assertTrue(data["enabled"])
        self.assertEqual(data["provider"], "discord")
        self.assertEqual(data["url_masked"], "https://hooks.example.com/...****")
        self.assertEqual(data["events"], ["library_new", "backup_done"])
        self.assertNotIn("url", data)
        self.assertNotIn("SECRET_TOKEN", json.dumps(data))

        self.assertEqual(stat.S_IMODE((self.state_dir / "secrets").stat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE((self.state_dir / "secrets" / "webhooks.json").stat().st_mode), 0o600)

        # Bad provider / event / SSRF url rejected without overwriting
        self.assertEqual(store.save_config(provider="unknown")[1], 400)
        self.assertEqual(store.save_config(events=["bogus"])[1], 400)
        self.assertEqual(store.save_config(url="https://127.0.0.1/evil")[1], 400)
        cfg = store.get_config()
        self.assertEqual(cfg["provider"], "discord")
        self.assertEqual(cfg["url_masked"], "https://hooks.example.com/...****")

        # Empty url clears config
        cleared, code = store.save_config(url="")
        self.assertEqual(code, 200)
        self.assertFalse(cleared["configured"])
        self.assertEqual(cleared["url_masked"], "")
        self.assertFalse(cleared["enabled"])

    def test_send_event_respects_enabled_events_and_dns_rebinding(self):
        sent = []

        def fake_sender(url, body_bytes, headers):
            sent.append((url, json.loads(body_bytes.decode("utf-8")), headers))

        ip_holder = [PUBLIC_IP]

        def dynamic_resolve(host, port, type=socket.SOCK_STREAM):
            return [(socket.AF_INET, type, 0, "", (ip_holder[0], port))]

        store = webhooks.WebhookStore(
            self.state_dir,
            clock=lambda: self.now,
            sender=fake_sender,
            resolve_fn=dynamic_resolve,
        )
        url = "https://hooks.example.com/secret-path"
        store.save_config(enabled=False, provider="telegram", url=url, events=["dvr_done"])

        # Disabled skips non-force send
        res, code = store.send_event("dvr_done", "T", "M")
        self.assertEqual(code, 200)
        self.assertTrue(res.get("skipped"))
        self.assertEqual(sent, [])

        # Enable, check event filter
        store.save_config(enabled=True)
        res, code = store.send_event("library_new", "T", "M")
        self.assertTrue(res.get("skipped"))
        self.assertEqual(sent, [])

        # Matching event sends
        res, code = store.send_event("dvr_done", "录制", "完成")
        self.assertEqual(code, 200)
        self.assertTrue(res["ok"])
        self.assertEqual(len(sent), 1)
        self.assertEqual(sent[0][0], url)
        self.assertEqual(sent[0][1], {"text": "录制\n完成"})

        # DNS rebinding to private IP right before send is blocked
        ip_holder[0] = "127.0.0.1"
        res, code = store.send_event("test", "T", "M", force=True)
        self.assertEqual(code, 400)
        self.assertFalse(res["ok"])
        self.assertEqual(len(sent), 1)
        self.assertNotIn("secret-path", res["error"])
        self.assertNotIn("secret-path", store.get_config()["last_error"])

    def test_redirect_handler_blocks_3xx(self):
        handler = webhooks._NoRedirectHandler()
        req = urllib.request.Request("https://hooks.example.com/secret-token", method="POST")
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            handler.redirect_request(req, None, 302, "Found", {}, "http://127.0.0.1/admin")
        self.assertEqual(ctx.exception.code, 302)

        # Also test full send_event path catching redirect HTTPError without leaking URL
        secret_url = "https://hooks.example.com/very-secret-token"
        store = webhooks.WebhookStore(self.state_dir, clock=lambda: self.now, resolve_fn=self.resolve)
        store.save_config(enabled=True, provider="generic", url=secret_url)

        class _RedirectOpener:
            def open(self, req_obj, timeout=None):
                return handler.redirect_request(req_obj, None, 302, "Found", {}, "http://169.254.169.254/")

        with unittest.mock.patch("urllib.request.build_opener", return_value=_RedirectOpener()) as mock_build:
            res, code = store.send_event("test", "T", "M", force=True)
        self.assertEqual(code, 502)
        self.assertFalse(res["ok"])
        self.assertIn("重定向", res["error"])
        self.assertNotIn("very-secret-token", res["error"])
        self.assertNotIn("very-secret-token", store.get_config()["last_error"])
        handlers = mock_build.call_args.args
        self.assertTrue(any(isinstance(h, urllib.request.ProxyHandler) and h.proxies == {} for h in handlers))
        self.assertTrue(any(isinstance(h, webhooks._NoRedirectHandler) for h in handlers))
        self.assertTrue(any(isinstance(h, webhooks._PinnedHTTPSHandler) and h._pinned_ip == PUBLIC_IP for h in handlers))

    def test_override_and_dispatch_async(self):
        done = threading.Event()
        sent = []

        def fake_sender(url, body_bytes, headers):
            sent.append((url, json.loads(body_bytes.decode("utf-8")), headers))
            done.set()

        store = webhooks.WebhookStore(
            self.state_dir,
            clock=lambda: self.now,
            sender=fake_sender,
            resolve_fn=self.resolve,
        )
        saved_url = "https://hooks.example.com/saved"
        store.save_config(enabled=False, provider="generic", url=saved_url, events=["backup_done"])

        # override_url blocked on SSRF
        bad, code = store.send_event("test", "T", "M", force=True, override_url="https://127.0.0.1/x")
        self.assertEqual(code, 400)
        self.assertFalse(bad["ok"])

        # override_url + override_provider works without altering saved config
        ok_res, code = store.send_event(
            "test", "T", "M", force=True,
            override_url="https://hooks.example.com/temp",
            override_provider="bark",
        )
        self.assertEqual(code, 200)
        self.assertTrue(ok_res["ok"])
        self.assertEqual(sent[0][0], "https://hooks.example.com/temp")
        self.assertEqual(sent[0][1], {"title": "T", "body": "M"})
        self.assertEqual(store.get_config()["provider"], "generic")

        # dispatch_async skips when disabled
        self.assertFalse(store.dispatch_async("backup_done", "备份", "完成"))
        # Enable and dispatch async
        store.save_config(enabled=True)
        done.clear()
        self.assertTrue(store.dispatch_async("backup_done", "备份", "完成"))
        self.assertTrue(done.wait(timeout=3.0))
        assert store._async_queue is not None
        store._async_queue.join()
        self.assertEqual(len(sent), 2)
        self.assertEqual(sent[1][0], saved_url)

    def test_dual_stack_ipv6_to_ipv4_fallback_and_bad_override_url(self):
        attempts: list[tuple[str, int]] = []
        wrapped_sni: list[str] = []

        class _FakeRawSock:
            def __init__(self):
                self.closed = False

            def close(self):
                self.closed = True

        class _FakeTLSContext:
            def wrap_socket(self, sock, server_hostname=None):
                wrapped_sni.append(server_hostname)
                return ("tls", sock, server_hostname)

        def fake_create_conn(addr, timeout=None, source_address=None):
            attempts.append(addr)
            if addr[0] == PUBLIC_IPV6:
                raise OSError("Network is unreachable")
            return _FakeRawSock()

        conn = webhooks._PinnedHTTPSConnection(
            "discord.example.com",
            443,
            pinned_ips=[PUBLIC_IPV6, PUBLIC_IP],
            context=_FakeTLSContext(),
        )
        with unittest.mock.patch("socket.create_connection", side_effect=fake_create_conn):
            conn.connect()
        self.assertEqual(attempts, [(PUBLIC_IPV6, 443), (PUBLIC_IP, 443)])
        self.assertEqual(wrapped_sni, ["discord.example.com"])

        # All pinned IPs failing raises the last OSError
        def all_fail(addr, timeout=None, source_address=None):
            raise OSError(f"fail-{addr[0]}")

        conn_fail = webhooks._PinnedHTTPSConnection(
            "discord.example.com",
            443,
            pinned_ips=[PUBLIC_IPV6, PUBLIC_IP],
            context=_FakeTLSContext(),
        )
        with unittest.mock.patch("socket.create_connection", side_effect=all_fail):
            with self.assertRaises(OSError) as ctx:
                conn_fail.connect()
        self.assertIn(PUBLIC_IP, str(ctx.exception))

        # Bad non-string override_url returns 400 BEFORE _record_status; empty override_url uses saved URL
        sent_urls: list[str] = []
        store = webhooks.WebhookStore(
            self.state_dir,
            clock=lambda: self.now,
            sender=lambda u, _b, _h: sent_urls.append(u),
            resolve_fn=self.resolve,
        )
        saved_url = "https://hooks.example.com/saved-secret"
        store.save_config(enabled=True, provider="generic", url=saved_url)
        before_raw = store.path.read_text(encoding="utf-8")

        for bad_override in (123, ["https://hooks.example.com/x"], {"url": "x"}):
            res, code = store.send_event("test", "T", "M", force=True, override_url=bad_override)  # type: ignore[arg-type]
            self.assertEqual(code, 400)
            self.assertFalse(res["ok"])
        self.assertEqual(store.path.read_text(encoding="utf-8"), before_raw, "non-string override_url must not touch webhooks.json")

        # Empty string override_url falls back to saved snap["url"]
        ok_res, code = store.send_event("test", "T", "M", force=True, override_url="")
        self.assertEqual(code, 200)
        self.assertTrue(ok_res["ok"])
        self.assertEqual(sent_urls, [saved_url])
        self.assertEqual(store.get_config()["last_error"], "")


class BackupM9UnitTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "data"
        seed(self.root)
        self.archive = Path(self.tmp.name) / "archive.zip"
        self.offsite = Path(self.tmp.name) / "offsite"
        self.offsite.mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def test_diff_against_current_counts_all_buckets_without_contents(self):
        backup.export(self.root, self.archive, logins=False)
        # Immediately after export, zero files should appear modified
        clean_diff = backup.diff_against_current(self.root, self.archive)
        self.assertEqual(clean_diff["summary"]["modified"], 0, clean_diff)
        self.assertEqual(clean_diff["summary"]["added"], 0, clean_diff)
        self.assertEqual(clean_diff["summary"]["removed"], 0, clean_diff)
        # 1. Modify an existing file
        (self.root / "pc-progress.json").write_text('{"1": {"modified": true}}', encoding="utf-8")
        # 2. Delete a file that IS in the archive (restore would re-add it -> "added")
        (self.root / "dismissed-continue.json").unlink()
        # 3. Create a new file on disk NOT in the archive (restore would remove it -> "removed")
        (self.root / "feeds" / "99.json").write_text('{"secret_marker": "LEAK_NO"}', encoding="utf-8")

        diff = backup.diff_against_current(self.root, self.archive)
        self.assertTrue(diff["ok"])
        self.assertFalse(diff["has_login_secrets"])
        self.assertGreater(diff["archive_files"], 0)
        s = diff["summary"]
        self.assertEqual(s["added"], 1)
        self.assertEqual(s["modified"], 1)
        self.assertEqual(s["removed"], 1)
        self.assertGreater(s["unchanged"], 0)
        self.assertEqual(s["added"] + s["modified"] + s["unchanged"], diff["archive_files"])
        self.assertEqual(diff["groups"]["progress"]["added"], 1)
        self.assertEqual(diff["groups"]["progress"]["modified"], 1)
        self.assertEqual(diff["groups"]["feeds"]["removed"], 1)
        self.assertEqual(diff["groups"]["meta"]["modified"], 0)
        self.assertGreater(diff["groups"]["meta"]["unchanged"], 0)
        # Ensure zero file contents/secrets leaked
        dumped = json.dumps(diff)
        self.assertNotIn("LEAK_NO", dumped)
        self.assertNotIn("hunter2", dumped)
        self.assertNotIn("pw-nas", dumped)

    def test_diff_rejects_bad_archive(self):
        bad = Path(self.tmp.name) / "bad.zip"
        bad.write_bytes(b"not a zip")
        with self.assertRaises(backup.BackupError):
            backup.diff_against_current(self.root, bad)

    def test_export_offsite_atomic_0600_and_validation(self):
        fixed_now = time.mktime((2026, 12, 31, 12, 30, 0, 0, 0, -1))
        result = backup.export_offsite(self.root, self.offsite, logins=False, clock=lambda: fixed_now)
        self.assertTrue(result["ok"])
        self.assertEqual(result["filename"], "RooTV-backup-20261231-123000.zip")
        out_path = self.offsite / result["filename"]
        self.assertTrue(out_path.is_file())
        self.assertEqual(stat.S_IMODE(out_path.stat().st_mode), 0o600)
        self.assertEqual(result["size"], out_path.stat().st_size)
        self.assertEqual(result["sha256"], hashlib.sha256(out_path.read_bytes()).hexdigest())
        self.assertGreater(result["files"], 0)
        self.assertEqual(list(self.offsite.glob("*.part")), [])

        # Same-second collision appends suffix instead of overwriting
        result2 = backup.export_offsite(self.root, self.offsite, logins=False, clock=lambda: fixed_now)
        self.assertEqual(result2["filename"], "RooTV-backup-20261231-123000-2.zip")
        self.assertTrue((self.offsite / result2["filename"]).is_file())

        # Reject dest_dir equal to or inside root
        inside = self.root / "backups"
        inside.mkdir(parents=True, exist_ok=True)
        for bad_target in (self.root, inside):
            with self.assertRaises(backup.BackupError):
                backup.export_offsite(self.root, bad_target)

        # Invalid target dirs rejected
        for bad_dir in ("", "relative/path", "/nonexistent-rootv-dir-xyz", "bad\x00path"):
            with self.assertRaises(backup.BackupError):
                backup.export_offsite(self.root, Path(bad_dir))
        a_file = self.offsite / "file.txt"
        a_file.write_text("x", encoding="utf-8")
        with self.assertRaises(backup.BackupError):
            backup.export_offsite(self.root, a_file)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class M9EndpointTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "data"
        seed(self.root, users=())
        self.offsite = Path(self.tmp.name) / "offsite"
        self.offsite.mkdir()
        self.now = time.mktime((2026, 12, 31, 10, 0, 0, 0, 0, -1))
        self.accounts = Accounts(self.root / "tv.db", clock=lambda: self.now)
        self.admin = self.accounts.create_user("管理员", "admin")
        self.alice = self.accounts.create_user("Alice")
        self.relay = web.Relay(
            None,
            FakeClient(),
            None,
            "/opt/ff",
            KEY,
            youtube=FakeYouTube(),
            main_channels=self.root / "channels.txt",
            accounts=self.accounts,
            devices_dir=self.root / "devices",
            log=lambda _m: None,
            clock=lambda: self.now,
            selfhost=setup.SelfHost(),
        )
        self.relay.selfhost_data = self.root
        self.sent = []
        self.relay.webhooks = webhooks.WebhookStore(
            self.root,
            clock=lambda: self.now,
            sender=lambda url, body, headers: self.sent.append((url, json.loads(body.decode("utf-8")), headers)),
            resolve_fn=_fake_resolve({"hooks.example.com": [PUBLIC_IP]}),
        )
        self.streams, self.manage = web.make_servers(self.relay, 0, 0)
        self.streams.server_close()
        threading.Thread(target=self.manage.serve_forever, daemon=True).start()
        self.accounts.register_device("aaaaaaaaaaa1", "xingzhi-cube-154", "s" * 43)
        guest = self.accounts.new_session(None, "guest", device_id="aaaaaaaaaaa1")
        self.cookies = {
            "admin": "tvs=" + self.accounts.new_session(self.admin),
            "alice": "tvs=" + self.accounts.new_session(self.alice),
            "guest": "tvs=" + guest,
            "nobody": "",
        }

    def tearDown(self):
        self.manage.shutdown()
        self.manage.server_close()
        self.accounts.close()
        self.tmp.cleanup()

    def request(self, who, method, path, body=None):
        data = json.dumps(body).encode("utf-8") if body is not None else None
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.manage.server_address[1]}{path}",
            data=data,
            method=method,
        )
        req.add_header("User-Agent", CHROME)
        if self.cookies[who]:
            req.add_header("Cookie", self.cookies[who])
        if data is not None:
            req.add_header("Content-Type", "application/json")
        try:
            with urllib.request.build_opener(_NoRedirect).open(req, timeout=15) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as err:
            raw = err.read().decode("utf-8", errors="replace")
            try:
                parsed = json.loads(raw)
            except ValueError:
                parsed = None
            return err.code, parsed

    def test_admin_only_404_for_non_admin_and_guest(self):
        for who in ("alice", "guest", "nobody"):
            self.assertEqual(self.request(who, "GET", "/api/admin/webhooks")[0], 404, who)
            self.assertEqual(self.request(who, "POST", "/api/admin/webhooks/save", {"enabled": True})[0], 404, who)
            self.assertEqual(self.request(who, "POST", "/api/admin/webhooks/test", {})[0], 404, who)
            self.assertEqual(self.request(who, "GET", "/api/admin/backup/diff")[0], 404, who)
            self.assertEqual(
                self.request(who, "POST", "/api/admin/backup/offsite", {"target_dir": str(self.offsite)})[0],
                404,
                who,
            )

    def test_webhook_endpoints_save_mask_test_and_ssrf(self):
        st, cfg = self.request("admin", "GET", "/api/admin/webhooks")
        self.assertEqual(st, 200)
        self.assertFalse(cfg["configured"])

        # SSRF blocked over HTTP
        st, err = self.request("admin", "POST", "/api/admin/webhooks/save", {"url": "https://127.0.0.1/hook"})
        self.assertEqual(st, 400)
        self.assertFalse(err["ok"])

        secret_url = "https://hooks.example.com/hook/ULTRA_SECRET_999"
        st, saved = self.request(
            "admin",
            "POST",
            "/api/admin/webhooks/save",
            {"enabled": True, "provider": "bark", "url": secret_url, "events": ["backup_done"]},
        )
        self.assertEqual(st, 200)
        self.assertEqual(saved["url_masked"], "https://hooks.example.com/...****")
        self.assertNotIn("ULTRA_SECRET_999", json.dumps(saved))

        st, fetched = self.request("admin", "GET", "/api/admin/webhooks")
        self.assertEqual(st, 200)
        self.assertEqual(fetched["url_masked"], "https://hooks.example.com/...****")
        self.assertNotIn("ULTRA_SECRET_999", json.dumps(fetched))

        st, tested = self.request("admin", "POST", "/api/admin/webhooks/test", {})
        self.assertEqual(st, 200)
        self.assertTrue(tested["ok"])
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(self.sent[0][1]["title"], "RooTV 测试通知")

    def test_backup_diff_empty_traversal_and_offsite(self):
        # Empty when no daily backup exists
        st, diff = self.request("admin", "GET", "/api/admin/backup/diff")
        self.assertEqual(st, 200)
        self.assertEqual(diff, {"ok": True, "empty": True})

        # Traversal rejected
        for bad_name in ("../tv.db", "..%2Ftv.db", "settings-123.zip", "RooTV-backup-20261231-1000.zip", "settings-20261231.zip%0A"):
            st, err = self.request("admin", "GET", f"/api/admin/backup/diff?name={bad_name}")
            self.assertEqual(st, 400, bad_name)
            self.assertFalse(err["ok"])

        # Create a daily backup and diff
        backup.daily(self.root, clock=lambda: self.now)
        (self.root / "pc-progress.json").write_text('{"1": {"k": 2}}', encoding="utf-8")
        st, diff = self.request("admin", "GET", "/api/admin/backup/diff")
        self.assertEqual(st, 200)
        self.assertTrue(diff["ok"])
        self.assertEqual(diff["groups"]["progress"]["modified"], 1)
        self.assertGreaterEqual(diff["summary"]["modified"], 1)

        st, diff_named = self.request("admin", "GET", "/api/admin/backup/diff?name=settings-20261231.zip")
        self.assertEqual(st, 200)
        self.assertEqual(diff_named["groups"]["progress"]["modified"], 1)
        self.assertGreaterEqual(diff_named["summary"]["modified"], 1)

        # Offsite export invalid dir -> 400
        st, err = self.request("admin", "POST", "/api/admin/backup/offsite", {"target_dir": "relative/bad"})
        self.assertEqual(st, 400)
        self.assertFalse(err["ok"])

        # Offsite export valid dir -> 200, 0o600
        st, out = self.request("admin", "POST", "/api/admin/backup/offsite", {"target_dir": str(self.offsite), "logins": False})
        self.assertEqual(st, 200)
        self.assertTrue(out["ok"])
        exported = self.offsite / out["filename"]
        self.assertTrue(exported.is_file())
        self.assertEqual(stat.S_IMODE(exported.stat().st_mode), 0o600)


if __name__ == "__main__":
    unittest.main()
