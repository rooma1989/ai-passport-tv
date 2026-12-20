"""Offline unit tests for zero-dependency mDNS / Bonjour advertiser and wiring."""

from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from server.selfhost import bootstrap, control, desktop
from server.selfhost.mdns import MdnsAdvertiser, is_valid_lan_ipv4, sanitize_host_label


class FakeProc:
    def __init__(self, timeout_once: bool = False):
        self.terminated = False
        self.killed = False
        self.waited = 0
        self._timeout_once = timeout_once

    def poll(self):
        return None if not (self.terminated or self.killed) else 0

    def terminate(self):
        self.terminated = True

    def kill(self):
        self.killed = True

    def wait(self, timeout=None):
        self.waited += 1
        if self._timeout_once and not self.killed:
            self._timeout_once = False
            raise subprocess.TimeoutExpired(cmd="fake", timeout=timeout or 0)
        return 0


class MdnsHelperTests(unittest.TestCase):
    def test_sanitize_host_label(self):
        self.assertEqual(sanitize_host_label("Rooma's MacBook.local"), "Rooma-s-MacBook")
        self.assertEqual(sanitize_host_label("  rootv  "), "rootv")
        self.assertEqual(sanitize_host_label("---", fallback="rootv"), "rootv")
        self.assertEqual(sanitize_host_label("中文机器"), "")

    def test_is_valid_lan_ipv4(self):
        for good in ("192.168.1.20", "10.0.0.5", "172.16.0.10", "192.0.2.10"):
            self.assertTrue(is_valid_lan_ipv4(good), good)
        for bad in ("", "127.0.0.1", "0.0.0.0", "::1", "not-an-ip", "999.1.1.1"):
            self.assertFalse(is_valid_lan_ipv4(bad), bad)


class MdnsAdvertiserTests(unittest.TestCase):
    def test_darwin_spawns_service_and_proxy_and_stops_cleanly(self):
        spawned = []

        def fake_spawn(argv):
            proc = FakeProc()
            spawned.append((argv, proc))
            return proc

        adv = MdnsAdvertiser(
            port=8080,
            lan_ip="192.168.1.25",
            platform_name="Darwin",
            spawn=fake_spawn,
            which=lambda name: "/usr/bin/dns-sd" if name == "dns-sd" else None,
            local_hostname=lambda: "My-Mac",
            log=lambda _m: None,
        )
        adv.start()
        self.assertEqual(len(spawned), 2)
        self.assertEqual(spawned[0][0], ["/usr/bin/dns-sd", "-R", "RooTV", "_http._tcp", "local", "8080", "path=/tv/"])
        self.assertEqual(
            spawned[1][0],
            ["/usr/bin/dns-sd", "-P", "rootv", "_http._tcp", "local", "8080", "rootv.local", "192.168.1.25", "path=/tv/"],
        )
        self.assertEqual(adv.host, "rootv.local")
        self.assertEqual(adv.friendly_url, "http://rootv.local:8080/tv/")

        adv.stop()
        for _, proc in spawned:
            self.assertTrue(proc.terminated)
            self.assertGreaterEqual(proc.waited, 1)
        self.assertEqual(adv.host, "")
        self.assertEqual(adv.friendly_url, "")

    def test_darwin_falls_back_to_local_hostname_when_no_lan_ip(self):
        spawned = []

        def fake_spawn(argv):
            proc = FakeProc()
            spawned.append(argv)
            return proc

        adv = MdnsAdvertiser(
            port=8090,
            lan_ip="",
            platform_name="Darwin",
            spawn=fake_spawn,
            which=lambda name: "/usr/bin/dns-sd" if name == "dns-sd" else None,
            local_hostname=lambda: "Living Room Mac",
            log=lambda _m: None,
        )
        adv.start()
        self.assertEqual(len(spawned), 1)
        self.assertEqual(adv.host, "Living-Room-Mac.local")
        self.assertEqual(adv.friendly_url, "http://Living-Room-Mac.local:8090/tv/")
        adv.stop()

    def test_darwin_falls_back_when_proxy_spawn_fails(self):
        calls = []

        def flaky_spawn(argv):
            calls.append(argv)
            if "-P" in argv:
                raise OSError("dns-sd -P failed")
            return FakeProc()

        adv = MdnsAdvertiser(
            port=8080,
            lan_ip="192.168.1.50",
            platform_name="Darwin",
            spawn=flaky_spawn,
            which=lambda name: "dns-sd" if name == "dns-sd" else None,
            local_hostname=lambda: "FallbackMac",
            log=lambda _m: None,
        )
        adv.start()
        self.assertEqual(len(calls), 2)
        self.assertEqual(adv.host, "FallbackMac.local")
        self.assertEqual(adv.friendly_url, "http://FallbackMac.local:8080/tv/")
        adv.stop()

    def test_linux_uses_avahi_when_present_and_noop_when_absent(self):
        spawned = []
        adv = MdnsAdvertiser(
            port=18080,
            lan_ip="10.0.0.42",
            platform_name="Linux",
            spawn=lambda argv: spawned.append(argv) or FakeProc(),
            which=lambda name: f"/usr/bin/{name}" if name.startswith("avahi-publish") else None,
            log=lambda _m: None,
        )
        adv.start()
        self.assertEqual(len(spawned), 2)
        self.assertEqual(spawned[0], ["/usr/bin/avahi-publish-service", "RooTV", "_http._tcp", "18080", "path=/tv/"])
        self.assertEqual(spawned[1], ["/usr/bin/avahi-publish-address", "rootv.local", "10.0.0.42"])
        self.assertEqual(adv.host, "rootv.local")
        self.assertEqual(adv.friendly_url, "http://rootv.local:18080/tv/")
        adv.stop()

        none_spawned = []
        noop = MdnsAdvertiser(
            port=18080,
            lan_ip="10.0.0.42",
            platform_name="Linux",
            spawn=lambda argv: none_spawned.append(argv) or FakeProc(),
            which=lambda _name: None,
            log=lambda _m: None,
        )
        noop.start()
        self.assertEqual(none_spawned, [])
        self.assertEqual(noop.host, "")
        self.assertEqual(noop.friendly_url, "")

    def test_windows_is_clean_noop(self):
        spawned = []
        adv = MdnsAdvertiser(
            port=8080,
            lan_ip="192.168.1.10",
            platform_name="Windows",
            spawn=lambda argv: spawned.append(argv) or FakeProc(),
            which=lambda _name: "something",
            log=lambda _m: None,
        )
        adv.start()
        self.assertEqual(spawned, [])
        self.assertEqual(adv.friendly_url, "")

    def test_update_restarts_and_stop_kills_hung_process(self):
        procs = []

        def spawn(_argv):
            proc = FakeProc(timeout_once=True)
            procs.append(proc)
            return proc

        adv = MdnsAdvertiser(
            port=8080,
            lan_ip="192.168.1.10",
            platform_name="Darwin",
            spawn=spawn,
            which=lambda name: "dns-sd" if name == "dns-sd" else None,
            log=lambda _m: None,
        )
        adv.start()
        self.assertEqual(len(procs), 2)
        adv.update(port=8080, lan_ip="192.168.1.10")
        self.assertEqual(len(procs), 2, "unchanged port and IP should not respawn")

        adv.update(port=8090, lan_ip="192.168.1.99")
        self.assertTrue(all(p.terminated and p.killed and p.waited >= 2 for p in procs[:2]))
        self.assertEqual(len(procs), 4)
        self.assertEqual(adv.friendly_url, "http://rootv.local:8090/tv/")

        adv.stop()
        self.assertTrue(all(p.terminated and p.killed and p.waited >= 2 for p in procs[2:]))

    def test_zero_port_does_not_spawn(self):
        spawned = []
        adv = MdnsAdvertiser(port=0, lan_ip="192.168.1.10", platform_name="Darwin",
                             spawn=lambda argv: spawned.append(argv) or FakeProc(), log=lambda _m: None)
        adv.start()
        self.assertEqual(spawned, [])
        self.assertEqual(adv.friendly_url, "")


@unittest.skipIf(sys.version_info < (3, 11), "tomllib needs Python 3.11")
class DesktopAndControlMdnsTests(unittest.TestCase):
    def test_desktop_and_phone_qr_expose_friendly_url(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            layout = bootstrap.Layout(root)
            bootstrap.prepare(layout)
            accounts = bootstrap.database(layout)
            accounts.create_user("管理员", "admin")
            accounts.close()
            adv = MdnsAdvertiser(
                8080,
                "192.168.1.15",
                platform_name="Darwin",
                spawn=lambda _argv: FakeProc(),
                which=lambda name: "dns-sd" if name == "dns-sd" else None,
                log=lambda _m: None,
            )
            adv.start()
            self.addCleanup(adv.stop)
            state = desktop.Desktop(
                layout,
                root / "logs",
                lambda _m: None,
                "0.0.0.0",
                8080,
                8080,
                {"xingzhi": 8098, "passport": 8097},
                "192.168.1.15",
                desktop.Ffmpeg(root / "bin"),
                desktop.Settings(root / "desktop.json"),
                mdns=adv,
            )
            state.ffmpeg.state = "ready"
            state.ffmpeg.resolved = True
            state.supervisor = mock.Mock(started=True, children=[], stopping=mock.Mock(is_set=lambda: False))

            self.assertEqual(state.mdns_host, "rootv.local")
            self.assertEqual(state.friendly_url, "http://rootv.local:8080/tv/")
            status = state.status()
            self.assertEqual(status["friendly_url"], "http://rootv.local:8080/tv/")
            self.assertEqual(status["mdns_host"], "rootv.local")

            code, answer = control.Actions(state).phone_qr({})
            self.assertEqual(code, 200)
            self.assertEqual(answer["friendly_url"], "http://rootv.local:8080/tv/")
            self.assertTrue(answer["url"].startswith("HTTP://192.168.1.15:8080/TV/P/"))

            state.configured_bind = "127.0.0.1"
            self.assertEqual(state.friendly_url, "")
            self.assertEqual(state.mdns_host, "")


if __name__ == "__main__":
    unittest.main()
