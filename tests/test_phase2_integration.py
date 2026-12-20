"""End-to-end integration tests for Phase 2 routes: front.py, web.py, console.py, libbrowse, and lanauth."""

from __future__ import annotations

import json
import sys
import tempfile
import threading
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from server import front
from server.relay import library as library_api, setup, web
from test_selfhost_relay import RelayHarness


class FrontRouteBlockingTests(unittest.TestCase):
    def test_public_port_refuses_reconnect_lan_auth_and_local_recover(self):
        opts = front.Options()
        for path in ("/tv/reconnect", "/tv/api/lan-auth/request", "/tv/api/lan-auth/poll", "/tv/api/local-recover"):
            self.assertEqual(front.route(path, "", True, opts).kind, "refuse", path)
            self.assertEqual(front.route(path, "", False, opts).kind, "proxy", path)


class Phase2SelfhostIntegrationTests(RelayHarness):
    def setUp(self):
        super().setUp()
        self.relay.public_url = "http://192.168.1.20:8080"
        _, response, _ = self.setup_admin()
        cookie = (response.getheader("Set-Cookie") or "").split(";")[0]
        self.admin_cookie = cookie
        self.admin_id = self.accounts.admin_id()
        # Attach a local folder library with a subfolder and two files.
        lib_dir = Path(self.tmp.name) / "media"
        (lib_dir / "Movies").mkdir(parents=True)
        (lib_dir / "Movies" / "Test.Movie.2024.mp4").write_bytes(b"mp4")
        (lib_dir / "Loose.Video.mp4").write_bytes(b"mp4")
        self.relay.library = library_api.Library(Path(self.tmp.name), log=self.logs.append)
        added = self.relay.library.add({"kind": "local", "path": str(lib_dir), "name": "本地盘"})
        self.assertTrue(added["ok"], added)
        self.source_id = added["source"]["id"]
        self.relay.library.scan_now(self.source_id)

    def test_library_browse_and_recent_routes(self):
        headers = {"Cookie": self.admin_cookie}
        status, _, root = self.request("GET", "/tv/api/library/browse", headers=headers)
        self.assertEqual(status, 200)
        self.assertTrue(root["ok"])
        self.assertEqual(len(root["sources"]), 1)

        status, _, sub = self.request("GET", f"/tv/api/library/browse?source={self.source_id}&dir=Movies", headers=headers)
        self.assertEqual(status, 200)
        self.assertEqual([f["name"] for f in sub["files"]], ["Test.Movie.2024.mp4"])

        status, _, bad = self.request("GET", f"/tv/api/library/browse?source={self.source_id}&dir=../etc", headers=headers)
        self.assertEqual(status, 400)
        self.assertFalse(bad["ok"])

        status, _, recent = self.request("GET", "/tv/api/library/recent?limit=10", headers=headers)
        self.assertEqual(status, 200)
        self.assertTrue(recent["ok"])
        self.assertEqual(len(recent["items"]), 2)

        # Unauthenticated and guest get 404.
        self.assertEqual(self.request("GET", "/tv/api/library/recent")[0], 404)
        self.accounts.register_device("001122334455", "xingzhi", "secret")
        guest_cookie = "tvs=" + self.accounts.new_session(None, "guest", device_id="001122334455")
        self.assertEqual(self.request("GET", "/tv/api/library/browse", headers={"Cookie": guest_cookie})[0], 404)

    def test_reconnect_page_and_lan_html_fallback(self):
        status, _, page = self.request("GET", "/tv/reconnect", headers={"X-Real-IP": "192.168.1.50"})
        self.assertEqual(status, 200)
        self.assertIn("重新连上家里的小鼠电视".encode(), page)
        self.assertNotIn(b'<meta name="tv-local-hint" content="1">', page)

        # Local loopback hint meta is injected only for verified loopback / X-Front-Local=1.
        status, _, local_page = self.request("GET", "/tv/", headers={"Accept": "text/html", "X-Front-Local": "1"})
        self.assertEqual(status, 200)
        self.assertIn(b'name="tv-local-hint" content="1"', local_page)

        # Without Accept: text/html, unauthenticated GET /tv/ remains 404.
        self.assertEqual(self.request("GET", "/tv/")[0], 404)
        # Non-LAN IP is refused.
        self.assertEqual(self.request("GET", "/tv/reconnect", headers={"X-Real-IP": "8.8.8.8"})[0], 404)

    def test_lan_auth_end_to_end_and_local_recover(self):
        # 1. Phone requests reconnect from LAN IP.
        status, _, req = self.request("POST", "/tv/api/lan-auth/request", {},
                                      headers={"X-Real-IP": "192.168.1.66", "User-Agent": "Mozilla/5.0 (iPhone)"})
        self.assertEqual(status, 200)
        self.assertTrue(req["ok"])
        self.assertRegex(req["code"], r"^\d{4}$")

        # 2. Logged-in admin sees pending request (without secret) and approves it.
        status, _, pend = self.request("GET", "/tv/api/lan-auth/pending", headers={"Cookie": self.admin_cookie})
        self.assertEqual(status, 200)
        self.assertEqual(len(pend["items"]), 1)
        self.assertNotIn("secret", pend["items"][0])

        status, _, dec = self.request("POST", "/tv/api/lan-auth/decide",
                                      {"req_id": req["req_id"], "accept": True},
                                      headers={"Cookie": self.admin_cookie})
        self.assertEqual(status, 200)
        self.assertTrue(dec["ok"])

        # 3. Phone polls and receives one-time token + Set-Cookie; second poll is expired.
        status, resp, poll1 = self.request(
            "GET", f"/tv/api/lan-auth/poll?id={req['req_id']}&s={req['secret']}",
            headers={"X-Real-IP": "192.168.1.66"},
        )
        self.assertEqual(status, 200)
        self.assertEqual(poll1["state"], "approved")
        phone_cookie = (resp.getheader("Set-Cookie") or "").split(";")[0]
        self.assertTrue(phone_cookie.startswith("tvs="))
        self.assertEqual(self.request("GET", "/tv/api/state", headers={"Cookie": phone_cookie})[0], 200)

        _, _, poll2 = self.request(
            "GET", f"/tv/api/lan-auth/poll?id={req['req_id']}&s={req['secret']}",
            headers={"X-Real-IP": "192.168.1.66"},
        )
        self.assertEqual(poll2["state"], "expired")

        # 4. /api/local-recover works only for local loopback, not remote LAN IP.
        self.assertEqual(self.request("POST", "/tv/api/local-recover", {}, headers={"X-Real-IP": "192.168.1.66"})[0], 404)
        status, resp, rec = self.request("POST", "/tv/api/local-recover", {}, headers={"X-Front-Local": "1"})
        self.assertEqual(status, 200)
        self.assertTrue(rec["ok"])
        self.assertEqual(rec["redirect"], "/tv/console")
        self.assertTrue((resp.getheader("Set-Cookie") or "").startswith("tvs="))

    def test_state_and_phone_link_include_friendly_url_on_darwin(self):
        headers = {"Cookie": self.admin_cookie}
        status, _, state = self.request("GET", "/tv/api/state", headers=headers)
        self.assertEqual(status, 200)
        self.assertEqual(state["lan_url"], "http://192.168.1.20:8080/tv/")
        if sys.platform == "darwin":
            self.assertEqual(state["friendly_url"], "http://rootv.local:8080/tv/")

        status, _, pl = self.request("POST", "/tv/api/phone-link", {}, headers=headers)
        self.assertEqual(status, 200)
        if sys.platform == "darwin":
            self.assertEqual(pl["friendly_url"], "http://rootv.local:8080/tv/")


class CloudModeIsolationTests(RelayHarness):
    selfhost = False

    def test_cloud_mode_keeps_reconnect_and_lan_auth_404(self):
        self.accounts.create_user("管理员", "admin")
        self.assertEqual(self.request("GET", "/tv/", headers={"Accept": "text/html"})[0], 404)
        self.assertEqual(self.request("GET", "/tv/reconnect", headers={"Accept": "text/html"})[0], 404)
        self.assertEqual(self.request("POST", "/tv/api/lan-auth/request", {})[0], 404)
        self.assertEqual(self.request("POST", "/tv/api/local-recover", {}, headers={"X-Front-Local": "1"})[0], 404)


if __name__ == "__main__":
    unittest.main()
