"""Tests for server/relay/watchrules.py (PanSou auto watch rules)."""

from __future__ import annotations

import json
import stat
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from server.relay import setup, watchrules, web
from server.tenancy.accounts import Accounts
from test_relay_web import KEY, FakeClient, FakeYouTube

CHROME = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 Chrome/129.0 Safari/537.36"


class FakePansou:
    def __init__(self, responses=None):
        self.responses = dict(responses or {})
        self.calls: list[dict] = []

    def search(self, q: str, platform: str = "", fresh: bool = False,
               sort: str = "smart", hide_dead: bool = False, prefer: str = "") -> dict:
        self.calls.append({
            "q": q,
            "platform": platform,
            "fresh": fresh,
            "sort": sort,
            "hide_dead": hide_dead,
        })
        handler = self.responses.get(q)
        if callable(handler):
            return handler(q, platform)
        if handler is not None:
            return handler
        return {"ok": True, "items": []}


def _item(token: str, title: str, tags=(), platform: str = "quark",
          score: float = 80.0, url: str = "", dt: str = "2026-12-30T12:00:00Z") -> dict:
    links = [{"platform": platform, "platform_label": platform.upper(),
              "url": url or f"https://pan.quark.cn/s/{token}", "passcode": ""}]
    return {
        "id": token,
        "title": title,
        "platform": platform,
        "platform_label": platform.upper(),
        "tags": list(tags),
        "score": score,
        "datetime": dt,
        "token": token,
        "links": links,
    }


class WatchRulesUnitTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.now = 1_760_000_000.0
        self.pansou = FakePansou()
        self.relay = SimpleNamespace(pansou=self.pansou, log=lambda _m: None)
        self.service = watchrules.WatchRules(
            self.relay,
            self.root / "watch-rules",
            clock=lambda: self.now,
            start=False,
        )
        self.alice = SimpleNamespace(user=1, guest=False)
        self.bob = SimpleNamespace(user=2, guest=False)

    def tearDown(self):
        self.service.stop()
        self.tmp.cleanup()

    def test_quality_filter(self):
        item_4k_tag = {"title": "电影", "tags": ["4K"]}
        item_4k_title = {"title": "Movie.2160p.WEB-DL", "tags": []}
        item_remux = {"title": "沙丘 蓝光原盘 Remux", "tags": []}
        item_1080p_tag = {"title": "剧集", "tags": ["1080P"]}
        item_bd = {"title": "剧集.BD.H264", "tags": []}
        item_webdl = {"title": "剧集 WEB-DL", "tags": []}
        item_720p = {"title": "剧集.720p.HDTV", "tags": ["720P"]}

        self.assertTrue(watchrules._matches_quality(item_720p, ""))
        self.assertTrue(watchrules._matches_quality(item_4k_tag, "4K"))
        self.assertTrue(watchrules._matches_quality(item_4k_title, "4K"))
        self.assertTrue(watchrules._matches_quality(item_remux, "4K"))
        self.assertFalse(watchrules._matches_quality(item_1080p_tag, "4K"))
        self.assertFalse(watchrules._matches_quality(item_bd, "4K"))

        self.assertTrue(watchrules._matches_quality(item_4k_tag, "1080P"))
        self.assertTrue(watchrules._matches_quality(item_1080p_tag, "1080P"))
        self.assertTrue(watchrules._matches_quality(item_bd, "1080P"))
        self.assertTrue(watchrules._matches_quality(item_webdl, "1080P"))
        self.assertFalse(watchrules._matches_quality(item_720p, "1080P"))

    def test_crud_clamping_and_permissions(self):
        created = self.service.create(self.alice, {
            "name": "三体追更",
            "query": "三体",
            "platform": "Quark",
            "quality": "4k",
            "interval_hours": 1,  # clamped to 6
        })
        self.assertTrue(created["ok"])
        rule = created["rule"]
        self.assertRegex(rule["id"], r"^wr_[0-9a-f]{8}$")
        self.assertEqual(rule["platform"], "quark")
        self.assertEqual(rule["quality"], "4K")
        self.assertEqual(rule["interval_hours"], 6)
        self.assertTrue(rule["enabled"])

        # Perms 0700 dir / 0600 file
        wr_dir = self.root / "watch-rules"
        wr_file = wr_dir / "1.json"
        self.assertEqual(stat.S_IMODE(wr_dir.stat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE(wr_file.stat().st_mode), 0o600)

        # Clamp upper bound and default
        r2 = self.service.create(self.alice, {"name": "B", "query": "B", "interval_hours": 999})["rule"]
        self.assertEqual(r2["interval_hours"], 168)
        r3 = self.service.create(self.alice, {"name": "C", "query": "C"})["rule"]
        self.assertEqual(r3["interval_hours"], 12)

        # Reject invalid quality
        self.assertFalse(self.service.create(self.alice, {"name": "X", "query": "X", "quality": "8K"})["ok"])

        # Update
        updated = self.service.update(self.alice, {
            "id": rule["id"],
            "name": "三体 4K",
            "enabled": False,
            "quality": "1080P",
            "interval_hours": 24,
        })
        self.assertTrue(updated["ok"])
        self.assertEqual(updated["rule"]["name"], "三体 4K")
        self.assertFalse(updated["rule"]["enabled"])
        self.assertEqual(updated["rule"]["quality"], "1080P")
        self.assertEqual(updated["rule"]["interval_hours"], 24)

        # Isolation: Bob cannot see/update/delete/ack Alice's rules
        self.assertEqual(self.service.list_rules(self.bob)["rules"], [])
        self.assertFalse(self.service.update(self.bob, {"id": rule["id"], "name": "Hacked"})["ok"])
        self.assertFalse(self.service.delete(self.bob, {"id": rule["id"]})["ok"])
        self.assertFalse(self.service.ack(self.bob, {"id": rule["id"]})["ok"])

        # Delete & forget
        self.assertTrue(self.service.delete(self.alice, {"id": r2["id"]})["ok"])
        self.assertEqual(len(self.service.list_rules(self.alice)["rules"]), 2)
        self.service.forget(self.alice.user)
        self.assertFalse(wr_file.exists())

    def test_max_rules_cap(self):
        for i in range(watchrules.MAX_RULES):
            ans = self.service.create(self.alice, {"name": f"R{i}", "query": f"Q{i}"})
            self.assertTrue(ans["ok"], ans)
        extra = self.service.create(self.alice, {"name": "Over", "query": "Over"})
        self.assertFalse(extra["ok"])
        self.assertEqual(len(self.service.list_rules(self.alice)["rules"]), watchrules.MAX_RULES)

    def test_run_dedupe_caps_and_ack(self):
        rule = self.service.create(self.alice, {
            "name": "沙丘",
            "query": "沙丘",
            "platform": "quark",
            "quality": "4K",
        })["rule"]

        # First check: 7 matching 4K items + 1 non-matching 720P -> new_count capped at 5
        first_items = [_item(f"t{i}", f"沙丘 4K 第{i}版", tags=["4K"]) for i in range(7)]
        first_items.append(_item("low1", "沙丘 720p", tags=["720P"]))
        first_items.append(_item("t0", "沙丘 4K 重复", tags=["4K"]))
        self.pansou.responses["沙丘"] = {"ok": True, "items": first_items}

        res1 = self.service.run_rule(1, rule["id"])
        self.assertIsNotNone(res1)
        self.assertEqual(res1["new_count"], 5)
        self.assertEqual(res1["last_check"], int(self.now))
        self.assertEqual(len(res1["seen_ids"]), 7)
        self.assertEqual(len(res1["last_hits"]), 7)
        self.assertEqual(self.pansou.calls[-1], {
            "q": "沙丘",
            "platform": "quark",
            "fresh": False,
            "sort": "smart",
            "hide_dead": True,
        })

        # Second check with same items -> no new_count increase
        self.now += 100
        res2 = self.service.run_rule(1, rule["id"])
        self.assertEqual(res2["new_count"], 5)

        # Third check with 2 brand new 4K items -> increments by 2
        self.now += 100
        batch3 = [_item("t0", "沙丘 4K 第0版", tags=["4K"]),
                  _item("newA", "沙丘 2160p A", tags=[]),
                  _item("newB", "沙丘 原盘 B", tags=[])]
        self.pansou.responses["沙丘"] = {"ok": True, "items": batch3}
        res3 = self.service.run_rule(1, rule["id"])
        self.assertEqual(res3["new_count"], 7)
        self.assertEqual(res3["last_hits"][0]["token"], "newA")

        # Ack resets new_count to 0
        acked = self.service.ack(self.alice, {"id": rule["id"]})
        self.assertTrue(acked["ok"])
        self.assertEqual(acked["rule"]["new_count"], 0)
        self.assertEqual(self.service.list_rules(self.alice)["total_new"], 0)

        # Verify seen_ids <= 200 and last_hits <= 15
        self.now += 100
        huge = [_item(f"h{i}", f"沙丘 4K #{i}", tags=["4K"]) for i in range(230)]
        self.pansou.responses["沙丘"] = {"ok": True, "items": huge}
        res4 = self.service.run_rule(1, rule["id"])
        self.assertEqual(len(res4["seen_ids"]), watchrules.MAX_SEEN)
        self.assertEqual(len(res4["last_hits"]), watchrules.MAX_HITS)
        self.assertEqual(res4["new_count"], 230)

    def test_run_due_rate_limit_and_zero_calls_when_empty_or_disabled(self):
        # Empty: zero network calls
        self.assertEqual(self.service.run_due(1, max_rules=3, gap_s=0), (0, 0))
        self.assertEqual(len(self.pansou.calls), 0)

        # Disabled rule: zero network calls
        r_off = self.service.create(self.alice, {"name": "Off", "query": "Off"})["rule"]
        self.service.update(self.alice, {"id": r_off["id"], "enabled": False})
        self.assertEqual(self.service.run_due(1, max_rules=3, gap_s=0), (0, 0))
        self.assertEqual(len(self.pansou.calls), 0)

        # Create 4 enabled rules -> max_rules=3 only checks 3
        self.pansou.responses = {f"Q{i}": {"ok": True, "items": [_item(f"tok{i}", f"Q{i}")]} for i in range(4)}
        created = [self.service.create(self.alice, {"name": f"R{i}", "query": f"Q{i}", "interval_hours": 12})["rule"]
                   for i in range(4)]
        checked, new_found = self.service.run_due(1, max_rules=3, gap_s=0)
        self.assertEqual((checked, new_found), (3, 3))
        self.assertEqual(len(self.pansou.calls), 3)

        # Running immediately again checks the remaining 1 rule (the 3 just checked are not due)
        checked2, new_found2 = self.service.run_due(1, max_rules=3, gap_s=0)
        self.assertEqual((checked2, new_found2), (1, 1))
        self.assertEqual(len(self.pansou.calls), 4)

        # Running again before 12h elapsed: zero calls
        checked3, new_found3 = self.service.run_due(1, max_rules=3, gap_s=0)
        self.assertEqual((checked3, new_found3), (0, 0))
        self.assertEqual(len(self.pansou.calls), 4)

        # Advance 12h -> due again
        self.now += 12 * 3600
        checked4, new_found4 = self.service.run_due(1, max_rules=3, gap_s=0)
        self.assertEqual((checked4, new_found4), (3, 0))
        self.assertEqual(len(self.pansou.calls), 7)
        self.assertTrue(created[0]["id"].startswith("wr_"))

    def test_daemon_respects_start_false_and_stops_cleanly(self):
        self.assertIsNone(self.service._thread)
        svc = watchrules.WatchRules(
            self.relay,
            self.root / "watch-rules-daemon",
            clock=lambda: self.now,
            start=True,
            initial_delay=60.0,
            poll_interval=60.0,
        )
        self.assertIsNotNone(svc._thread)
        self.assertTrue(svc._thread.is_alive())
        svc.stop()
        svc._thread.join(timeout=2.0)
        self.assertFalse(svc._thread.is_alive())

    def test_cloud_attach_returns_none(self):
        cloud = SimpleNamespace(selfhost=None, accounts=object(), clock=lambda: self.now)
        self.assertIsNone(watchrules.attach(cloud, start=False))


class WatchRulesHttpTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.now = 1_760_000_000.0
        self.accounts = Accounts(self.root / "tv.db", clock=lambda: self.now)
        self.admin = self.accounts.create_user("管理员", "admin")
        self.alice = self.accounts.create_user("Alice")
        self.relay = web.Relay(
            None, FakeClient(), None, "/opt/ff", KEY, youtube=FakeYouTube(),
            main_channels=self.root / "channels.txt", accounts=self.accounts,
            devices_dir=self.root / "devices", log=lambda _m: None, clock=lambda: self.now,
            selfhost=setup.SelfHost(),
        )
        # Replace daemon-started watchrules with non-daemon test instance and stop original
        if self.relay.watchrules is not None:
            self.relay.watchrules.stop()
        self.relay.watchrules = watchrules.attach(self.relay, start=False)
        self.fake_pansou = FakePansou({
            "三体": {"ok": True, "items": [_item("s1", "三体 4K 第1集", tags=["4K"])]}
        })
        self.relay.pansou = self.fake_pansou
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
        if self.relay.watchrules is not None:
            self.relay.watchrules.stop()
        self.manage.shutdown()
        self.manage.server_close()
        self.accounts.close()
        self.tmp.cleanup()

    def req(self, who, method, path, body=None):
        data = json.dumps(body).encode("utf-8") if body is not None else (b"" if method == "POST" else None)
        request = urllib.request.Request(
            f"http://127.0.0.1:{self.manage.server_address[1]}{path}",
            data=data,
            method=method,
        )
        request.add_header("User-Agent", CHROME)
        if self.cookies[who]:
            request.add_header("Cookie", self.cookies[who])
        if method == "POST":
            request.add_header("Content-Type", "application/json")
        try:
            with urllib.request.urlopen(request, timeout=10) as resp:
                return resp.status, json.loads(resp.read())
        except urllib.error.HTTPError as err:
            return err.code, None

    def test_guest_unauth_and_cloud_return_404(self):
        for who in ("guest", "nobody"):
            self.assertEqual(self.req(who, "GET", "/api/watchrules")[0], 404, who)
            for ep in ("create", "update", "delete", "run", "ack"):
                self.assertEqual(self.req(who, "POST", f"/api/watchrules/{ep}", {"id": "wr_01020304"})[0], 404, (who, ep))

        saved = self.relay.watchrules
        self.relay.watchrules = None
        try:
            self.assertEqual(self.req("alice", "GET", "/api/watchrules")[0], 404)
            self.assertEqual(self.req("alice", "POST", "/api/watchrules/create", {"name": "A", "query": "B"})[0], 404)
        finally:
            self.relay.watchrules = saved

    def test_http_crud_run_ack_flow(self):
        st, empty = self.req("alice", "GET", "/api/watchrules")
        self.assertEqual((st, empty["ok"], empty["total_new"], empty["rules"]), (200, True, 0, []))

        st, created = self.req("alice", "POST", "/api/watchrules/create", {
            "name": "三体",
            "query": "三体",
            "platform": "quark",
            "quality": "4K",
            "interval_hours": 6,
        })
        self.assertEqual(st, 200)
        rid = created["rule"]["id"]

        st, run_res = self.req("alice", "POST", "/api/watchrules/run", {"id": rid})
        self.assertEqual((st, run_res["ok"], run_res["checked"], run_res["new_found"], run_res["total_new"]),
                         (200, True, 1, 1, 1))

        # Admin does not see Alice's rules
        _, admin_view = self.req("admin", "GET", "/api/watchrules")
        self.assertEqual(admin_view["rules"], [])

        st, ack_res = self.req("alice", "POST", "/api/watchrules/ack", {"id": rid})
        self.assertEqual((st, ack_res["ok"], ack_res["rule"]["new_count"]), (200, True, 0))

        st, upd_res = self.req("alice", "POST", "/api/watchrules/update", {"id": rid, "enabled": False})
        self.assertEqual((st, upd_res["ok"], upd_res["rule"]["enabled"]), (200, True, False))

        st, del_res = self.req("alice", "POST", "/api/watchrules/delete", {"id": rid})
        self.assertEqual((st, del_res["ok"]), (200, True))
        self.assertEqual(self.req("alice", "GET", "/api/watchrules")[1]["rules"], [])


if __name__ == "__main__":
    unittest.main()
