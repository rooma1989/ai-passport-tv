"""The media-center console's endpoints (server/relay/home.py, logos.py; docs/superpowers/specs/2026-10-24-media-center-ui-design.md).

What is checked, over real sockets like the other relay tests:
- GET /api/targets lists the caller's TVs (online, what they play) plus "this computer" only on a
  self-hosted relay; a guest sees just its device; no PC row on the cloud relay.
- POST /api/play dispatches to the existing paths: a live channel to a TV writes the switch event, an
  episode picks it, a cast link casts; an offline TV answers reason "offline"; someone else's device
  is a 404; "pc" opens a PC stream on a self-hosted relay and is a 404 on the cloud relay.
- POST /api/sleep sets and cancels the per-device sleep timer (the voice command's) and /api/state
  reports it; offline, other users' devices and bad input are refused.
- GET /api/home: per caller, cached a few seconds and dropped after a play; guests only get live
  channels; creator and series rows come from the caller's own subscriptions; a logo URL is offered
  only for channels whose M3U meta has one.
- The PC's own progress is persisted per user (pc-progress.json), shown only to that user in
  Continue watching, survives a relay restart as the resume point, and never touches the TV's state.
- The logo cache fetches once, keeps raster images up to the size cap, refuses SVG, non-http(s) and
  private addresses, remembers failures; the thumbnail proxy accepts only i.ytimg.com's fixed names.
- The console page, its stylesheet and script are served with a CSP that allows the stylesheet; the
  classic console's old addresses redirect to /tv/console.
- The phone remote (/tv/, M6) loads the same versioned console.css and defines no tokens of its own; a
  guest gets the same page with 订阅, 我的, group editing, cast history and the scanner hidden, and a state
  and search answer without anyone's subscriptions, history or frequent channels.
- Bilibili covers missing after a restart (they live only in the client's memory) are fetched again in
  the background, once per channel, and /api/home says so (covers_pending) until they are back.
- Continue watching for series watched on the PC has a cover: the one kept with the progress at play
  time, else the episode's own, the whole video's or the series' (bangumi, multi-part, collections,
  YouTube playlists), else one background fetch; old records are filled in once a cover is known, only
  image hosts the thumbnail proxy accepts are used, and a collection's episode covers come with the
  video info.
- The hero's thumbnail size "h" asks the image host for a big uncropped picture; GET /api/bili/space
  pages one creator's uploads (validated, cached, account only); the page's hero, shelf and creator
  filter helpers are tested as pure JS (console_shelves_test.mjs).
"""

from __future__ import annotations

import http.client
import json
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import types
import urllib.parse
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from server import now_playing
from server.relay import bilibili, bilisearch, console, events, home, logos, setup, web
from server.tenancy import files as device_files
from server.tenancy.accounts import Accounts

from test_relay_watch import LIVE_DATA, Popen
from test_relay_web import KEY, FakeClient, FakeYouTube

ALICE_DEVICE = "aaaaaaaaaaa1"
BOB_DEVICE = "bbbbbbbbbbb2"
SECRET = "s" * 43
PNG = b"\x89PNG\r\n\x1a\n" + b"\0" * 32
DIALS = {"volume": 50, "brightness": 1, "steps": 5, "pet": 0, "audio_only": 0}


class HomeTests(unittest.TestCase):
    selfhost = True

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.now = time.time()
        self.accounts = Accounts(self.root / "tv.db")
        self.admin = self.accounts.create_user("管理员", "admin")
        self.alice = self.accounts.create_user("Alice")
        self.bob = self.accounts.create_user("Bob")
        self.carol = self.accounts.create_user("Carol")       # no device
        for device, user in ((ALICE_DEVICE, self.alice), (BOB_DEVICE, self.bob)):
            row = self.accounts.register_device(device, "xingzhi-cube-154", SECRET)
            self.accounts.bind(row["claim_code"], user)
        self.devices_dir = self.root / "devices"
        self.main = self.root / "channels.txt"
        self.main.write_text("ch000 | CCTV1 | https://x/1.m3u8\nch001 | 湖南卫视 | https://x/2.m3u8\n", encoding="utf-8")
        (self.root / "channels.txt.meta.json").write_text(json.dumps({"ch000": {"logo": "https://logo.example/cctv1.png"}}),
                                                          encoding="utf-8")
        self.start_relay()
        self.cookies = {name: "tvs=" + self.accounts.new_session(uid, "pc") for name, uid in
                        (("alice", self.alice), ("bob", self.bob), ("carol", self.carol))}
        self.cookies["guest"] = "tvs=" + self.accounts.new_session(None, "guest", device_id=ALICE_DEVICE)

    def start_relay(self):
        self.relay = web.Relay(None, FakeClient(), None, "/opt/ff", KEY, youtube=FakeYouTube(), main_channels=self.main,
                               accounts=self.accounts, devices_dir=self.devices_dir, log=lambda _m: None,
                               clock=lambda: self.now, selfhost=setup.SelfHost() if self.selfhost else None)
        self.relay.sync_devices(force=True)
        self.fetched = []

        def fetcher(url):
            self.fetched.append(url)
            return PNG
        self.relay.logos = logos.LogoCache(self.root / "logos", self.main, fetcher=fetcher)
        if self.relay.watch is not None:
            self.relay.watch.popen = Popen(data=LIVE_DATA)
        self.streams, self.manage = web.make_servers(self.relay, 0, 0)
        self.streams.server_close()
        threading.Thread(target=self.manage.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()

    def stop_relay(self):
        if self.relay.watch is not None:
            self.relay.watch.stop_all()
        self.manage.shutdown()
        self.manage.server_close()

    def tearDown(self):
        self.stop_relay()
        self.accounts.close()
        self.tmp.cleanup()

    def online(self, device, channel="ch000", dials=True):
        now_playing.write(device_files.device_files(self.devices_dir, device).now, channel, True, True,
                          now=self.now, since=self.now, device=dict(DIALS) if dials else None)

    def request(self, method, path, who=None, body=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.manage.server_address[1], timeout=20)
        headers = {"Cookie": self.cookies[who]} if who else {}
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        connection.request(method, path, body=data, headers=headers)
        response = connection.getresponse()
        raw = response.read()
        result = response.status, dict(response.getheaders()), raw
        connection.close()
        return result

    def call(self, method, path, who="alice", body=None):
        status, _, raw = self.request(method, "/tv" + path, who, body)
        return status, (json.loads(raw) if status == 200 else None)

    def last_event(self, device=ALICE_DEVICE):
        return events.read_event(device_files.device_files(self.devices_dir, device).events)

    # ---- /api/targets ----

    def test_targets(self):
        self.online(ALICE_DEVICE, "ch001")
        status, answer = self.call("GET", "/api/targets")
        self.assertEqual(status, 200)
        rows = {t["id"]: t for t in answer["targets"]}
        self.assertEqual(set(rows), {ALICE_DEVICE, "pc"})
        tv = rows[ALICE_DEVICE]
        self.assertTrue(tv["online"])
        self.assertEqual((tv["now"]["channel"], tv["now"]["name"]), ("ch001", "湖南卫视"))
        self.assertTrue(tv["caps"]["listen"] and tv["caps"]["switch"])
        self.assertTrue(tv["mine"])
        self.assertEqual(rows["pc"]["kind"], "pc")
        bob = {t["id"]: t for t in self.call("GET", "/api/targets", "bob")[1]["targets"]}
        self.assertFalse(bob[BOB_DEVICE]["online"])
        self.assertIsNone(bob[BOB_DEVICE]["now"])
        carol = self.call("GET", "/api/targets", "carol")[1]
        self.assertEqual([t["id"] for t in carol["targets"]], ["pc"], "no TV: only this computer")
        self.assertEqual(carol["auto"], "pc")
        guest = self.call("GET", "/api/targets", "guest")[1]
        self.assertEqual([t["id"] for t in guest["targets"]], [ALICE_DEVICE], "a guest never gets the PC row")
        self.assertEqual(self.request("GET", "/tv/api/targets")[0], 404, "signed out")

    # ---- /api/play ----

    def test_play_live_channel_to_a_tv(self):
        self.online(ALICE_DEVICE, "ch000")
        status, answer = self.call("POST", "/api/play", body={"target": ALICE_DEVICE,
                                                              "item": {"kind": "live", "channel": "ch001"}})
        self.assertEqual(status, 200)
        self.assertTrue(answer["ok"], answer)
        self.assertEqual((answer["target"], answer["channel"]), (ALICE_DEVICE, "ch001"))
        self.assertIn("at", answer)
        event = self.last_event()
        self.assertEqual((event.action, event.channel), ("switch", "ch001"))
        # No target: the caller's auto device.
        self.assertTrue(self.call("POST", "/api/play", body={"item": {"kind": "live", "channel": "ch000"}})[1]["ok"])

    def test_play_refusals(self):
        answer = self.call("POST", "/api/play", body={"target": ALICE_DEVICE, "item": {"kind": "live", "channel": "ch001"}})[1]
        self.assertEqual((answer["ok"], answer["reason"]), (False, "offline"))
        self.assertIsNone(self.last_event(), "nothing sent to an offline TV")
        self.online(ALICE_DEVICE)
        self.assertEqual(self.call("POST", "/api/play", "bob", {"target": ALICE_DEVICE,
                                                               "item": {"kind": "live", "channel": "ch001"}})[0], 404)
        for body in ({"target": ALICE_DEVICE}, {"target": ALICE_DEVICE, "item": {"kind": "nope"}},
                     {"target": ALICE_DEVICE, "item": {"kind": "episode", "channel": "sr01"}},
                     {"target": 5, "item": {"kind": "live", "channel": "ch001"}}):
            answer = self.call("POST", "/api/play", body=body)[1]
            self.assertFalse(answer["ok"], body)
            self.assertEqual(answer["reason"], "bad", body)
        answer = self.call("POST", "/api/play", body={"target": ALICE_DEVICE, "item": {"kind": "live", "channel": "ch404"}})[1]
        self.assertFalse(answer["ok"])
        self.assertIn("没有这个台", answer["error"])
        carol = self.call("POST", "/api/play", "carol", {"item": {"kind": "live", "channel": "ch001"}})[1]
        self.assertEqual(carol["reason"], "no_device")

    def test_play_episode_cast_and_creator_video(self):
        self.relay.add_series("https://www.bilibili.com/bangumi/play/ss1", "", web.Caller(user=self.alice, role="user"))
        self.relay.add_creator("https://space.bilibili.com/42", web.Caller(user=self.alice, role="user"))
        self.online(ALICE_DEVICE)
        answer = self.call("POST", "/api/play", body={"target": ALICE_DEVICE,
                                                      "item": {"kind": "episode", "channel": "sr01", "episode": 2}})[1]
        self.assertTrue(answer["ok"], answer)
        self.assertEqual((answer["episode"], answer["channel"]), (2, "sr01"))
        self.assertEqual(self.relay.user_state(self.alice).episode("sr01"), 2, "picking an episode on a TV moves it")
        answer = self.call("POST", "/api/play", body={"target": ALICE_DEVICE,
                                                      "item": {"kind": "video", "channel": "up01", "index": 3}})[1]
        self.assertTrue(answer["ok"], answer)
        self.assertIn("下一个没看的", answer["note"], "the TV plays the creator channel from its own next video")
        answer = self.call("POST", "/api/play", body={"target": ALICE_DEVICE, "item": {
            "kind": "cast", "url": "https://www.bilibili.com/video/BV1xx411c7mD"}})[1]
        self.assertTrue(answer["ok"], answer)
        self.assertEqual(answer["channel"], "cast")
        answer = self.call("POST", "/api/play", body={"target": ALICE_DEVICE, "item": {
            "kind": "history", "site": "bilibili", "id": "BV1xx411c7mD"}})[1]
        self.assertTrue(answer["ok"], answer)

    def test_play_on_the_pc(self):
        status, answer = self.call("POST", "/api/play", "carol", {"target": "pc", "viewer": "c0ffee00",
                                                                  "item": {"kind": "live", "channel": "ch001"}})
        self.assertEqual(status, 200)
        self.assertTrue(answer["ok"], answer)
        self.assertEqual((answer["target"], answer["kind"], answer["channel"]), ("pc", "live", "ch001"))
        self.assertTrue(answer["url"].startswith("watch/"))
        answer = self.call("POST", "/api/play", "guest", {"target": "pc", "item": {"kind": "live", "channel": "ch001"}})[1]
        self.assertFalse(answer["ok"])
        self.assertIn("访客", answer["error"])

    # ---- /api/sleep ----

    def test_sleep_timer(self):
        self.online(ALICE_DEVICE)
        answer = self.call("POST", "/api/sleep", body={"device": ALICE_DEVICE, "minutes": 30})[1]
        self.assertTrue(answer["ok"], answer)
        self.assertEqual(answer["timer"], {"kind": "time", "left": 1800})
        state = self.call("GET", f"/api/state?device={ALICE_DEVICE}")[1]
        self.assertEqual(state["sleep"], {"kind": "time", "left": 1800})
        self.now += 600
        self.online(ALICE_DEVICE)
        self.assertEqual(self.call("GET", f"/api/state?device={ALICE_DEVICE}")[1]["sleep"]["left"], 1200)
        # The guest of that TV may set it too, like pausing; the voice command sees the same timer.
        self.assertTrue(self.call("POST", "/api/sleep", "guest", {"minutes": 15})[1]["ok"])
        self.assertEqual(self.call("POST", "/api/voice/timer", body={"device": ALICE_DEVICE, "action": "status"})[1]["timer"],
                         {"kind": "time", "left": 900})
        cancelled = self.call("POST", "/api/sleep", body={"device": ALICE_DEVICE, "minutes": 0})[1]
        self.assertEqual((cancelled["ok"], cancelled["timer"]), (True, None))
        self.assertIsNone(self.call("GET", f"/api/state?device={ALICE_DEVICE}")[1]["sleep"])
        for minutes in (-1, 1.5, True, "30", 24 * 60):
            self.assertFalse(self.call("POST", "/api/sleep", body={"device": ALICE_DEVICE, "minutes": minutes})[1]["ok"], minutes)
        self.assertEqual(self.call("POST", "/api/sleep", "bob", {"device": ALICE_DEVICE, "minutes": 30})[0], 404)
        self.assertIn("没在线", self.call("POST", "/api/sleep", "bob", {"device": BOB_DEVICE, "minutes": 30})[1]["error"])
        self.assertIn("还没有绑定", self.call("POST", "/api/sleep", "carol", {"minutes": 30})[1]["error"])

    # ---- /api/home ----

    def test_home_rows_per_caller(self):
        as_alice = web.Caller(user=self.alice, role="user")
        self.relay.add_creator("https://space.bilibili.com/42", as_alice)
        self.relay.add_series("https://www.bilibili.com/bangumi/play/ss1", "", as_alice)
        self.online(ALICE_DEVICE, "ch001")
        status, answer = self.call("GET", "/api/home")
        self.assertEqual(status, 200)
        live = {x["channel"]["id"]: x for x in answer["live_now"]}
        self.assertEqual(set(live), {"ch000", "ch001"})
        self.assertEqual(answer["live_now"][0]["channel"]["id"], "ch001", "what the TV plays comes first")
        self.assertTrue(live["ch001"]["on_tv"])
        self.assertEqual(live["ch000"]["channel"]["logo"], "api/art/logo/ch000")
        self.assertEqual(live["ch001"]["channel"]["logo"], "", "no tvg-logo, no URL: the page draws a badge")
        self.assertEqual(live["ch001"]["play"], {"kind": "live", "channel": "ch001"})
        self.assertEqual([x["title"] for x in answer["creator_updates"]], ["ta", "tb", "tc"])
        self.assertEqual(answer["creator_updates"][0]["play"], {"kind": "video", "channel": "up01", "index": 1})
        self.assertEqual(answer["series_updates"][0]["play"], {"kind": "episode", "channel": "sr01", "episode": 1})
        self.assertTrue(answer["hero"])
        self.assertEqual(answer["library_recent"], [])
        bob = self.call("GET", "/api/home", "bob")[1]
        self.assertEqual((bob["creator_updates"], bob["series_updates"]), ([], []), "Alice's subscriptions are hers")
        guest = self.call("GET", "/api/home", "guest")[1]
        self.assertTrue(guest["guest"])
        self.assertEqual((guest["creator_updates"], guest["continue"]), ([], []))
        self.assertEqual(len(guest["live_now"]), 2)

    def test_favourite_channels_are_not_series_rows_or_hero_but_continue(self):
        """收藏夹台（fv，kind=series）没有剧集资料页：不进「剧集追更」和大图（点了会去 #/series/fv01），
        看到一半的照样在「继续观看」里（播放走得通）。"""
        from server.relay import state as state_mod
        from server.relay.state import Video
        state = self.relay.user_state(self.alice)
        fav = state.add("bilibili", "fav111", "我的收藏", [Video("BVfav1", "收藏的视频", 600, 1)], self.now,
                        kind="series", prefix=state_mod.FAV_PREFIX, most=state_mod.MAX_FAVS)
        state.save_position(fav.id, "BVfav1", 120)
        state.save()
        answer = self.call("GET", "/api/home")[1]
        self.assertEqual(answer["series_updates"], [])
        self.assertFalse([h for h in answer["hero"] if (h.get("series") or {}).get("id") == "fv01"], answer["hero"])
        self.assertEqual([x["id"] for x in answer["continue"]], ["tv:fv01:1"])
        self.assertEqual(answer["continue"][0]["play"], {"kind": "episode", "channel": "fv01", "episode": 1})
        # 删除这条观看记录
        status, rem = self.call("POST", "/api/home/continue/remove", body={"id": "tv:fv01:1"})
        self.assertEqual((status, rem["ok"], rem["removed"]), (200, True, True))
        self.assertEqual(self.call("GET", "/api/home")[1]["continue"], [])
        # pc: 记录也可删除；访客无权删除
        if self.relay.pc_progress is not None:
            self.relay.pc_progress.put(self.alice, "v:bilibili:BVtest1",
                                       {"site": "bilibili", "bvid": "BVtest1", "title": "测试", "position": 100, "duration": 600})
            self.assertEqual(self.call("POST", "/api/home/continue/remove", body={"id": "pc:v:bilibili:BVtest1"})[1]["removed"], True)
            self.assertIsNone(self.relay.pc_progress.get(self.alice, "v:bilibili:BVtest1"))
        self.assertFalse(self.call("POST", "/api/home/continue/remove", "guest", body={"id": "pc:v:bilibili:BVtest1"})[1]["ok"])

    def test_home_is_cached_and_dropped_after_a_play(self):
        first = home.home(self.relay, web.Caller(user=self.alice, role="user"))
        self.assertIs(home.home(self.relay, web.Caller(user=self.alice, role="user")), first)
        self.assertIsNot(home.home(self.relay, web.Caller(user=self.bob, role="user")), first)
        self.online(ALICE_DEVICE)
        self.call("POST", "/api/play", body={"target": ALICE_DEVICE, "item": {"kind": "live", "channel": "ch001"}})
        self.assertIsNot(home.home(self.relay, web.Caller(user=self.alice, role="user")), first)

    def test_home_vault_kids_filtering_and_cache_isolation(self):
        if not self.selfhost:
            return
        from server.relay import library as library_mod

        media_dir = self.root / "media"
        media_dir.mkdir()
        (media_dir / "KidsMovie (2022).mp4").write_bytes(b"\x00" * 64)
        (media_dir / "SecretMovie (2021).mp4").write_bytes(b"\x00" * 64)
        (media_dir / "AdultDrama (2020).mp4").write_bytes(b"\x00" * 64)

        lib = library_mod.Library(self.root, log=lambda _m: None, clock=lambda: self.now, background=False)
        lib.pace = False
        self.relay.library = lib
        library_mod.wired(self.relay)
        added = lib.add({"kind": "local", "path": str(media_dir), "name": "电影"})
        self.assertTrue(added["ok"], added)

        items_by_title = {it["title"]: it for it in lib.items()}
        kids_item = items_by_title["KidsMovie"]
        secret_item = items_by_title["SecretMovie"]
        drama_item = items_by_title["AdultDrama"]

        lib.meta.put("m" + kids_item["id"], {
            "state": "matched", "id": "100001", "title": "KidsMovie", "year": 2022, "genres": ["动画"],
        })
        lib.meta.put("m" + secret_item["id"], {
            "state": "matched", "id": "100002", "title": "SecretMovie", "year": 2021, "genres": ["动画"],
        })
        lib.meta.put("m" + drama_item["id"], {
            "state": "matched", "id": "100003", "title": "AdultDrama", "year": 2020, "genres": ["剧情"],
        })

        for did, title in (("100001", "KidsMovie"), ("100002", "SecretMovie"), ("100003", "AdultDrama")):
            lib.boards.wishes._users.setdefault(str(self.alice), []).append({
                "id": did, "title": title, "year": "2022", "type": "movie", "rating": 8.0,
                "subtitle": "", "img": "", "at": int(self.now), "got": int(self.now), "seen": False,
            })

        for idx, it in enumerate((kids_item, secret_item, drama_item), 1):
            self.relay.pc_progress.put(self.alice, f"lib:{it['id']}", {
                "site": "library", "bvid": it["id"], "title": it["title"],
                "position": 120 + idx * 10, "duration": 1200,
            })

        class FakeCN:
            @staticmethod
            def recent_for_home(_caller, limit=12):
                return [{
                    "id": "yk1", "site": "youku", "site_label": "优酷",
                    "title": "优酷独播剧", "url": "https://v.youku.com/v_show/id_1.html",
                    "position": 90, "duration": 1800, "at": 500,
                }]

        self.relay.cnplat = FakeCN()

        sess_unlocked = "tvs=" + self.accounts.new_session(self.alice, "pc")
        sess_locked = "tvs=" + self.accounts.new_session(self.alice, "phone")
        self.cookies["alice_u"] = sess_unlocked
        self.cookies["alice_l"] = sess_locked

        self.assertEqual(self.call("POST", "/api/vault/setup", "alice_u", {"pin": "1234"})[0], 200)
        self.assertEqual(self.call("POST", "/api/vault/items", "alice_u", {
            "action": "add", "key": f"lib:{secret_item['id']}", "kind": "movie", "title": "SecretMovie",
        })[0], 200)

        home_unlocked = self.call("GET", "/api/home", "alice_u")[1]
        home_locked = self.call("GET", "/api/home", "alice_l")[1]
        self.assertIn("SecretMovie", [r["title"] for r in home_unlocked["library_recent"]])
        self.assertIn("SecretMovie", [r["title"] for r in home_unlocked["continue"]])
        self.assertIn("SecretMovie", [r["title"] for r in home_unlocked["library_wished"]])

        self.assertNotIn("SecretMovie", [r["title"] for r in home_locked["library_recent"]])
        self.assertNotIn("SecretMovie", [r["title"] for r in home_locked["continue"]])
        self.assertNotIn("SecretMovie", [r["title"] for r in home_locked["library_wished"]])

        self.assertEqual(self.call("POST", "/api/vault/lock", "alice_u", {})[0], 200)
        home_after_lock = self.call("GET", "/api/home", "alice_u")[1]
        self.assertNotIn("SecretMovie", [r["title"] for r in home_after_lock["library_recent"]])
        self.assertIn("AdultDrama", [r["title"] for r in home_after_lock["library_recent"]])
        self.assertIn("优酷独播剧", [r["title"] for r in home_after_lock["continue"]])

        self.assertEqual(self.call("POST", "/api/kids/config", "alice_u", {
            "enabled": True, "allowed_tags": ["动画"],
        })[0], 200)
        home_kids = self.call("GET", "/api/home", "alice_u")[1]
        self.assertEqual([r["title"] for r in home_kids["library_recent"]], ["KidsMovie"])
        self.assertEqual([r["title"] for r in home_kids["continue"]], ["KidsMovie"])
        self.assertEqual([r["title"] for r in home_kids["library_wished"]], ["KidsMovie"])

    def test_missing_bilibili_covers_are_fetched_again_in_the_background(self):
        # The cover and face addresses live only in the Bilibili client's memory (the lists themselves are
        # saved), so after a restart "UP 主更新" and "剧集追更" were placeholders until each channel was
        # played. Home now asks for the list once more in the background and says covers are coming.
        class CoverClient(FakeClient):
            def __init__(self):
                super().__init__()
                self.covers, self.faces, self.asked = {}, {}, []

            def cover(self, key):
                return self.covers.get(key, "")

            def face(self, mid):
                return self.faces.get(mid, "")

            def uploads(self, mid):
                self.asked.append(("up", mid))
                found = super().creator(mid)[1]          # the same newest uploads the channel was saved with
                for v in found:
                    self.covers[v.bvid] = f"https://i0.hdslb.com/bfs/archive/{v.bvid}.jpg"
                self.faces[mid] = "https://i0.hdslb.com/bfs/face/f.jpg"
                return found

            def series(self, source):
                self.asked.append(("series", source))
                self.covers[source] = "https://i0.hdslb.com/bfs/bangumi/p.jpg"
                return super().series(source)

        as_alice = web.Caller(user=self.alice, role="user")
        self.relay.add_creator("https://space.bilibili.com/42", as_alice)
        self.relay.add_series("https://www.bilibili.com/bangumi/play/ss1", "", as_alice)
        client = self.relay.clients["bilibili"] = CoverClient()       # a restarted relay: nothing in memory
        held = []
        self.relay._cover_warm = home.CoverWarm(self.relay, start=held.append, clock=lambda: self.now,
                                                sleep=lambda _s: None)
        first = self.call("GET", "/api/home")[1]
        self.assertEqual([x["art"]["url"] for x in first["creator_updates"]], ["", "", ""])
        self.assertEqual(first["series_updates"][0]["art"]["url"], "")
        self.assertTrue(first["covers_pending"], "the page is told to ask again in a few seconds")
        self.assertEqual(len(held), 1, "one worker for the queue")
        held[0]()
        self.assertEqual(client.asked, [("up", "42"), ("series", "ss1")])
        self.relay._home_cache.clear()
        again = self.call("GET", "/api/home")[1]
        self.assertNotIn("covers_pending", again)
        for x in again["creator_updates"]:
            self.assertEqual(x["art"]["url"], home.thumb(f"https://i0.hdslb.com/bfs/archive/{x['id'].split(':')[2]}.jpg"))
            self.assertEqual(x["creator"]["face"], home.thumb("https://i0.hdslb.com/bfs/face/f.jpg", "f"))
        self.assertEqual(again["series_updates"][0]["art"]["url"], home.thumb("https://i0.hdslb.com/bfs/bangumi/p.jpg", "p"))
        # A creator whose covers still do not come back is not asked again for half an hour.
        client.covers.clear()
        self.relay._home_cache.clear()
        self.call("GET", "/api/home")
        self.assertEqual(len(client.asked), 2)

    def test_creator_uploads_from_search_need_an_account(self):
        self.relay.clients["bilibili"] = SpaceTests.Client()
        status, answer = self.call("GET", "/api/bili/space?mid=546195&page=2")
        self.assertEqual(status, 200)
        self.assertEqual((answer["page"], len(answer["items"])), (2, 30))
        self.assertEqual(self.call("GET", "/api/bili/space?mid=546195", "guest")[0], 404)
        self.assertEqual(self.request("GET", "/tv/api/bili/space?mid=546195")[0], 404, "signed out")

    # ---- the PC's own progress ----

    def test_pc_progress_is_per_user_persisted_and_leaves_the_tv_alone(self):
        as_carol = web.Caller(user=self.carol, role="user")
        self.relay.add_creator("https://space.bilibili.com/42", as_carol)
        state = self.relay.user_state(self.carol)
        state.save_position("up01", "b", 130.0)
        self.relay.clients["bilibili"].cover = lambda key: f"https://i0.hdslb.com/bfs/archive/{key}.jpg" \
            if key == "b" else ""
        answer = self.call("POST", "/api/play", "carol", {"target": "pc", "viewer": "c0ffee00",
                                                          "item": {"kind": "channel", "channel": "up01"}})[1]
        self.assertTrue(answer["ok"], answer)
        stream = next(s for s in self.relay.watch.streams() if s.sid == answer["sid"])
        self.assertTrue(stream.wait_ready(5))
        deadline = time.time() + 5
        while stream.window.total_s < 4 and time.time() < deadline:
            time.sleep(0.05)
        self.assertEqual(self.call("POST", "/api/watch/stop", "carol", {"viewer": "c0ffee00"})[1]["ok"], True)
        saved = json.loads((self.root / "pc-progress.json").read_text(encoding="utf-8"))
        self.assertEqual(list(saved), [str(self.carol)], "kept per user")
        record = saved[str(self.carol)]["up01"]
        self.assertEqual((record["bvid"], record["title"], record["index"]), ("b", "tb", 2))
        self.assertEqual(record["cover"], "https://i0.hdslb.com/bfs/archive/b.jpg", "the cover is kept at play time")
        position = record["position"]
        self.assertGreater(position, 110)
        carol = self.call("GET", "/api/home", "carol")[1]
        pc_rows = [x for x in carol["continue"] if x["id"].startswith("pc:")]
        self.assertEqual(len(pc_rows), 1)
        self.assertEqual(pc_rows[0]["progress"]["device"], "这台电脑")
        self.assertEqual(pc_rows[0]["play"], {"kind": "video", "channel": "up01", "index": 2})
        self.assertEqual(pc_rows[0]["art"]["url"], home.thumb("https://i0.hdslb.com/bfs/archive/b.jpg"))
        alice = self.call("GET", "/api/home", "alice")[1]
        self.assertFalse([x for x in alice["continue"] if x["id"].startswith("pc:")], "nobody else sees it")
        # The TV's state is untouched.
        creator = self.relay.user_state(self.carol).get("up01")
        self.assertEqual((creator.watched, creator.positions), ([], {"b": 130.0}))
        # After a restart the PC resumes from the saved spot, not from the TV's.
        self.stop_relay()
        self.start_relay()
        again = self.call("POST", "/api/play", "carol", {"target": "pc", "viewer": "c0ffee00",
                                                         "item": {"kind": "channel", "channel": "up01"}})[1]
        self.assertTrue(again["ok"], again)
        source = next(s for s in self.relay.watch.streams() if s.sid == again["sid"]).source
        self.assertAlmostEqual(source.start, position, delta=0.2)

    # ---- logos ----

    def test_logo_endpoint(self):
        status, headers, body = self.request("GET", "/tv/api/art/logo/ch000", "guest")
        self.assertEqual((status, headers["Content-Type"]), (200, "image/png"))
        self.assertEqual(body, PNG)
        self.assertEqual(self.request("GET", "/tv/api/art/logo/ch000", "alice")[2], PNG)
        self.assertEqual(self.fetched, ["https://logo.example/cctv1.png"], "fetched once, then from disk")
        self.assertEqual(len(list((self.root / "logos").glob("*.png"))), 1)
        self.assertEqual(self.request("GET", "/tv/api/art/logo/ch001", "alice")[0], 404)
        self.assertEqual(self.request("GET", "/tv/api/art/logo/ch000")[0], 404, "signed out")
        self.assertEqual(self.request("GET", "/tv/api/art/logo/..%2Fx", "alice")[0], 404)

    # ---- the pages ----

    def test_console_page_and_assets(self):
        status, headers, page = self.request("GET", "/tv/console")
        self.assertEqual(status, 200)
        policy = headers["Content-Security-Policy"]
        self.assertIn("style-src 'self' 'unsafe-inline'", policy)
        self.assertIn("img-src 'self' data:", policy)
        self.assertIn("frame-ancestors 'none'", policy)
        text = page.decode("utf-8")
        self.assertNotIn("__CONSOLE_", text)
        self.assertRegex(text, r'href="console\.css\?v=[0-9a-f]{12}"')
        self.assertRegex(text, r'src="console\.js\?v=[0-9a-f]{12}"')
        self.assertNotIn("https://", text.replace("http://www.w3.org", ""))
        self.assertRegex(text, r'href="console-admin\.css\?v=[0-9a-f]{12}"')
        self.assertRegex(text, r'data-admin="console-admin\.js\?v=[0-9a-f]{12}"')
        for name, kind in (("console.css", "text/css"), ("console.js", "text/javascript"),
                           ("console-admin.css", "text/css"), ("console-admin.js", "text/javascript")):
            status, headers, body = self.request("GET", "/tv/" + name)
            self.assertEqual(status, 200, name)
            self.assertTrue(headers["Content-Type"].startswith(kind), name)
            # Links the page sends to the relay (a Bilibili space URL to subscribe) are fine; loading from elsewhere is not.
            self.assertIsNone(re.search(r"""(?:src=["']?|url\(|@import\s+|fetch\(["'])https?:""", body.decode("utf-8")),
                              f"{name}: nothing loaded from elsewhere")
        # The classic console is gone; its old addresses (bookmarks) go to the new console.
        for old in ("/tv/console-classic", "/tv/console/classic", "/tv/console/"):
            status, headers, _ = self.request("GET", old, "alice")
            self.assertEqual((status, headers["Location"]), (302, "/tv/console"), old)
        self.assertNotIn("console-classic", text)
        self.assertNotIn("旧版界面", text)

    def test_phone_remote_uses_the_console_tokens(self):
        """M6: the phone remote (/tv/) is built on console.css -- one stylesheet, same versioned address as the
        console's, its own <style> only adds layout and never redefines the colour tokens or loads anything else."""
        status, _, page = self.request("GET", "/tv/", "alice")
        self.assertEqual(status, 200)
        text = page.decode("utf-8")
        self.assertEqual(text, web.PAGE)
        self.assertNotIn("__CONSOLE_", text)
        links = re.findall(r'<link rel="stylesheet" href="([^"]+)"', text)
        self.assertEqual(links, ["console.css?v=" + console.CONSOLE_CSS_STAMP])
        _, _, console_page = self.request("GET", "/tv/console", "alice")
        self.assertIn('href="console.css?v=%s"' % console.CONSOLE_CSS_STAMP, console_page.decode("utf-8"),
                      "the phone and the console share one cached stylesheet")
        status, headers, body = self.request("GET", "/tv/" + links[0])
        self.assertEqual(status, 200, "the stylesheet loads before sign-in, like the manifest")
        self.assertTrue(headers["Content-Type"].startswith("text/css"))
        css = body.decode("utf-8")
        for token in ("--bg:", "--label:", "--fill:", "--brand:", "--mat-thick:", "--sans:", "--amber:"):
            self.assertIn(token, css, token)
        own = re.search(r"<style>(.*?)</style>", text, re.S).group(1)
        self.assertIsNone(re.search(r"--[a-z0-9-]+\s*:", own), "the page's own style defines no tokens of its own")
        for old in ("--ink", "--paper", "Songti", "var(--serif)"):
            self.assertNotIn(old, text, "the old warm palette is gone")
        self.assertIn('<div id="app" class="m', text, "the console's phone layout")
        self.assertNotRegex(text, r"<script[^>]+src", "no script tag loads at page view")
        self.assertNotRegex(text, r"""(?:src=["']?|href=["']?|url\(|@import\s+)https?:""", "nothing from elsewhere")
        # 44 px touch targets for the shared controls the phone uses (design section 9).
        self.assertRegex(own, r"\.chips button \{ height: 44px;")
        self.assertRegex(own, r"\.btn, \.btn\.sm, \.go, \.ghost \{ height: 48px;")
        self.assertRegex(own, r"\.linkbtn \{ min-height: 44px;")

    def test_phone_remote_guest_view(self):
        """A guest (scanned the TV's code) still gets only what it had: the remote, live channels and search
        (channels and guide only, localsearch.py); no 订阅 or 我的, no group editing, no cast history, no scanner,
        and the state it is served carries none of the owner's subscriptions, history or frequent channels."""
        self.online(ALICE_DEVICE, "ch001")
        status, _, page = self.request("GET", "/tv/", "guest")
        self.assertEqual(status, 200)
        text = page.decode("utf-8")
        self.assertEqual(text, web.PAGE, "one page for everyone; the guest view is classes plus the server's answers")
        markup = text.split("<script>", 1)[0]
        for hidden in (r'data-page="creators" class="noguest"', r'data-page="mine" class="noguest"',
                       r'class="linkbtn noguest" id="adjust"', r'class="iconbtn noguest tenantonly" id="scanany"',
                       r'<div class="noguest">\s*<h2 class="h3">放过的</h2>'):
            self.assertRegex(markup, hidden)
        script = text.split("<script>", 1)[1]
        self.assertIn('document.body.classList.toggle("guest", !!me && me.role === "guest")', script)
        self.assertIn('if (me.role === "guest" && onPage(["creators"].concat(MINE_PAGES))) goTab("remote");', script)
        self.assertIn("body.guest .noguest { display: none !important; }", markup)
        # What the page reads for a guest: its one TV, nobody's subscriptions, no 常看.
        self.relay.tally = types.SimpleNamespace(top=lambda _user: ["ch001"])
        guest = self.call("GET", "/api/state", "guest")[1]
        self.assertEqual(guest["me"]["role"], "guest")
        self.assertEqual([d["id"] for d in guest["devices"]], [ALICE_DEVICE])
        self.assertEqual((guest["creators"], guest["series"], guest["history"]), ([], [], []))
        self.assertNotIn("frequent", guest)
        self.assertEqual(self.call("GET", "/api/state")[1]["frequent"], ["ch001"], "members get their 常看")
        search = self.call("GET", "/api/search/local?q=" + urllib.parse.quote("湖南"), "guest")[1]
        self.assertTrue(search["ok"])
        self.assertLessEqual({s["id"] for s in search["sections"]}, {"live", "epg"})
        # Members-only endpoints the page calls from 订阅 / 我的 stay closed to a guest.
        self.assertEqual(self.request("GET", "/tv/api/console/devices", "guest")[0], 404)
        self.assertEqual(self.request("GET", "/tv/api/sessions", "guest")[0], 404)


class CloudHomeTests(HomeTests):
    """The owner's cloud relay (no --selfhost): the same console, no watching on the PC."""
    selfhost = False

    def test_targets(self):
        self.online(ALICE_DEVICE, "ch001")
        answer = self.call("GET", "/api/targets")[1]
        self.assertEqual([t["id"] for t in answer["targets"]], [ALICE_DEVICE], "no 这台电脑 in the cloud")
        carol = self.call("GET", "/api/targets", "carol")[1]
        self.assertEqual((carol["targets"], carol["auto"]), ([], ""))

    def test_play_on_the_pc(self):
        self.assertEqual(self.call("POST", "/api/play", "carol", {"target": "pc", "item": {"kind": "live", "channel": "ch001"}})[0],
                         404)

    def test_pc_progress_is_per_user_persisted_and_leaves_the_tv_alone(self):
        self.assertIsNone(self.relay.pc_progress)
        self.assertEqual(self.call("GET", "/api/home", "carol")[1]["continue"], [])


class LogoCacheTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.table = self.root / "channels.txt"
        self.table.write_text("ch000 | A | https://x/1\n", encoding="utf-8")
        self.now = 0.0
        self.answers = []
        self.fetched = []

    def tearDown(self):
        self.tmp.cleanup()

    def cache(self, logo="https://logo.example/a.png"):
        (self.root / "channels.txt.meta.json").write_text(json.dumps({"ch000": {"logo": logo}}), encoding="utf-8")

        def fetcher(url):
            self.fetched.append(url)
            answer = self.answers.pop(0)
            if isinstance(answer, Exception):
                raise answer
            return answer
        return logos.LogoCache(self.root / "logos", self.table, fetcher=fetcher, clock=lambda: self.now)

    def test_raster_only_and_size_cap(self):
        jpeg, gif, webp = b"\xff\xd8\xff\xe0" + b"\0" * 8, b"GIF89a" + b"\0" * 8, b"RIFF\0\0\0\0WEBPVP8 "
        for body, kind in ((jpeg, "image/jpeg"), (gif, "image/gif"), (webp, "image/webp")):
            self.assertEqual(logos.sniff(body), {"image/jpeg": "jpg", "image/gif": "gif", "image/webp": "webp"}[kind])
        for bad in (b"<svg xmlns='http://www.w3.org/2000/svg'><script>alert(1)</script></svg>", b"<html>", b""):
            self.assertIsNone(logos.sniff(bad))
        cache = self.cache()
        self.answers = [b"<svg/>"]
        self.assertIsNone(cache.get("ch000"), "SVG can carry scripts: refused")
        self.now += logos.RETRY_S + 1
        self.answers = [PNG + b"x" * logos.MAX_BYTES]
        self.assertIsNone(cache.get("ch000"), "too big")
        self.assertFalse((self.root / "logos").exists() and list((self.root / "logos").glob("*.png")))

    def test_failures_are_remembered(self):
        cache = self.cache()
        self.answers = [OSError("down")]
        self.assertIsNone(cache.get("ch000"))
        self.assertIsNone(cache.get("ch000"))
        self.assertEqual(len(self.fetched), 1, "not retried at once")
        self.now += logos.RETRY_S + 1
        self.answers = [PNG]
        self.assertEqual(cache.get("ch000"), ("image/png", PNG))
        self.assertEqual(cache.get("ch000"), ("image/png", PNG))
        self.assertEqual(len(self.fetched), 2)
        self.assertIsNone(cache.get("ch999"))
        self.assertIsNone(cache.get("../../etc"))

    def test_changed_url_is_a_new_file(self):
        self.answers = [PNG, PNG + b"2"]
        self.assertEqual(self.cache().get("ch000")[1], PNG)
        self.assertEqual(self.cache("https://logo.example/b.png").get("ch000")[1], PNG + b"2")
        self.assertEqual(len(self.fetched), 2)

    def test_address_checks(self):
        def resolver(addresses):
            return lambda host, port, proto=0: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (a, port)) for a in addresses]
        public = resolver(["93.184.216.34"])
        self.assertTrue(logos.allowed_url("https://logo.example/a.png", resolve=public))
        self.assertTrue(logos.allowed_url("http://logo.example:8080/a.png", resolve=public))
        for url in ("ftp://logo.example/a.png", "file:///etc/passwd", "https://user:pw@logo.example/a.png",
                    "https://logo.example:22/a.png", "javascript:alert(1)", "https:///a.png"):
            self.assertFalse(logos.allowed_url(url, resolve=public), url)
        for address in ("127.0.0.1", "10.0.0.5", "192.168.1.1", "169.254.169.254", "::1", "fc00::1"):
            self.assertFalse(logos.allowed_url("https://logo.example/a.png", resolve=resolver([address])), address)
        self.assertFalse(logos.allowed_url("https://logo.example/a.png", resolve=resolver(["93.184.216.34", "10.0.0.1"])),
                         "every address must be public")

        def broken(*_args, **_kwargs):
            raise OSError("no such host")
        self.assertFalse(logos.allowed_url("https://nowhere.example/a.png", resolve=broken))
        with self.assertRaises(ValueError):
            logos.fetch("https://logo.example/a.png", check=lambda _url: False)


class ThumbAllowlistTests(unittest.TestCase):
    def test_youtube_names(self):
        good = "https://i.ytimg.com/vi/dQw4w9WgXcQ/mqdefault.jpg"
        self.assertEqual(bilisearch.youtube_thumb_url(good), good)
        self.assertEqual(bilisearch.youtube_thumb_url("//i.ytimg.com/vi/dQw4w9WgXcQ/hqdefault.jpg"),
                         "https://i.ytimg.com/vi/dQw4w9WgXcQ/hqdefault.jpg")
        for bad in ("https://i.ytimg.com/vi/dQw4w9WgXcQ/mqdefault.jpg?x=1", "https://evil.com/vi/dQw4w9WgXcQ/mqdefault.jpg",
                    "https://i.ytimg.com.evil.com/vi/dQw4w9WgXcQ/mqdefault.jpg", "https://i.ytimg.com/vi/short/mqdefault.jpg",
                    "https://i.ytimg.com/vi/dQw4w9WgXcQ/../../x.jpg", "https://i.ytimg.com:8443/vi/dQw4w9WgXcQ/mqdefault.jpg",
                    "ftp://i.ytimg.com/vi/dQw4w9WgXcQ/mqdefault.jpg", "https://i.ytimg.com/vi/dQw4w9WgXcQ/x.png", ""):
            self.assertEqual(bilisearch.youtube_thumb_url(bad), "", bad)

    def test_youtube_goes_through_its_proxy_and_has_its_own_back_off(self):
        calls = []
        now = [0.0]

        def youtube(url, timeout, proxy):
            calls.append(("yt", url, proxy))
            if proxy == "down":
                raise OSError("unreachable")
            return "image/jpeg", b"\xff\xd8\xffjpeg"

        def bili(url, timeout):
            calls.append(("bili", url))
            return "image/webp", b"RIFFwebp"
        search = bilisearch.BiliSearch(clock=lambda: now[0], fetch=bili, fetch_youtube=youtube)
        search.youtube_proxy = lambda: "socks5://127.0.0.1:7890"
        self.assertEqual(search.thumb("https://i.ytimg.com/vi/dQw4w9WgXcQ/mqdefault.jpg", "v")[0], 200)
        self.assertEqual(calls[-1], ("yt", "https://i.ytimg.com/vi/dQw4w9WgXcQ/mqdefault.jpg", "socks5://127.0.0.1:7890"),
                         "no Bilibili size suffix, fetched through YouTube's proxy")
        self.assertEqual(search.thumb("https://evil.com/x.jpg", "v")[0], 404)
        search.youtube_proxy = lambda: "down"
        for n in range(bilisearch.THUMB_DOWN_AFTER):
            self.assertEqual(search.thumb(f"https://i.ytimg.com/vi/aaaaaaaaaa{n}/mqdefault.jpg", "v")[0], 502)
        self.assertEqual(search.thumb("https://i.ytimg.com/vi/bbbbbbbbbbb/mqdefault.jpg", "v")[0], 502)
        self.assertEqual(sum(1 for c in calls if c[0] == "yt"), 1 + bilisearch.THUMB_DOWN_AFTER,
                         "YouTube backs off after network errors in a row")
        self.assertEqual(search.thumb("https://i0.hdslb.com/bfs/archive/a.jpg", "v")[0], 200, "Bilibili is not held back")


class HeroThumbTests(unittest.TestCase):
    def test_hero_size_asks_bilibili_for_a_big_uncropped_image(self):
        asked = []

        def bili(url, timeout):
            asked.append(url)
            return "image/webp", b"RIFFwebp"
        search = bilisearch.BiliSearch(fetch=bili)
        self.assertEqual(search.thumb("http://i0.hdslb.com/bfs/bangumi/p.jpg", "h")[0], 200)
        self.assertEqual(asked[-1], "https://i0.hdslb.com/bfs/bangumi/p.jpg@1920w_90q.webp",
                         "width only, no crop: the image host never enlarges, so the page sees the real size")
        self.assertEqual(search.thumb("https://i0.hdslb.com/bfs/bangumi/p.jpg", "x")[0], 404, "unknown sizes refused")


class SpaceTests(unittest.TestCase):
    """GET /api/bili/space: one creator's uploads, paged, for Search → UP 主 (no subscription needed)."""

    class Client:
        def __init__(self):
            self.calls = []
            self.fail = None

        def uploads_page(self, mid, page, size):
            self.calls.append((mid, page, size))
            if self.fail is not None:
                raise self.fail
            from server.relay.state import Video
            n = min(size, 65 - (page - 1) * size)
            return [Video(bvid=f"BV1{page:02d}{i:07d}", title=f"t{page}-{i}", duration=60, pubdate=1000 - i)
                    for i in range(n)], 65

        def cover(self, bvid):
            return f"https://i0.hdslb.com/bfs/archive/{bvid}.jpg"

        def face(self, mid):
            return "https://i0.hdslb.com/bfs/face/f.jpg"

    def test_pages_cache_and_errors(self):
        now = [0.0]
        search = bilisearch.BiliSearch(clock=lambda: now[0])
        client = self.Client()
        first = search.space(client, "546195", "1")
        self.assertTrue(first["ok"])
        self.assertEqual((first["page"], first["pages"], first["total"], len(first["items"])), (1, 3, 65, 30))
        self.assertEqual(first["items"][0]["cover"], "https://i0.hdslb.com/bfs/archive/BV1010000000.jpg")
        self.assertEqual(first["face"], "https://i0.hdslb.com/bfs/face/f.jpg")
        self.assertIs(search.space(client, "546195", 1), first, "cached")
        self.assertEqual(len(client.calls), 1)
        self.assertEqual(len(search.space(client, "546195", 3)["items"]), 5)
        for mid, page in (("abc", 1), ("1" * 21, 1), ("546195", 0), ("546195", bilisearch.SPACE_PAGES + 1), ("", 1)):
            self.assertFalse(search.space(client, mid, page)["ok"], (mid, page))
        client.fail = bilibili.BilibiliError("x", permanent=True)
        self.assertEqual(search.space(client, "7", 1)["error"], bilisearch.REFUSED_SPACE)
        client.fail = bilibili.BilibiliError("timed out")
        self.assertEqual(search.space(client, "8", 1)["error"], bilisearch.UNREACHABLE)
        now[0] = bilisearch.SPACE_CACHE_S + 1
        client.fail = None
        search.space(client, "546195", 1)
        self.assertEqual(client.calls[-1], ("546195", 1, bilisearch.SPACE_SIZE), "fetched again after the cache time")


@unittest.skipUnless(shutil.which("node"), "node is not installed")
class ShelvesJsTests(unittest.TestCase):
    """The home page's hero size choice, mouse-wheel shelves and creator filter as pure JS functions."""

    def test_pure_functions(self):
        result = subprocess.run(["node", str(Path(__file__).resolve().parent / "console_shelves_test.mjs")],
                                capture_output=True, text=True, encoding="utf-8", timeout=60)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


class PcProgressTests(unittest.TestCase):
    def test_store(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "pc-progress.json"
            now = [100.0]
            store = home.PcProgress(path, clock=lambda: now[0])
            store.put(1, "up01", {"bvid": "a", "position": 50})
            store.put(2, "up01", {"bvid": "z", "position": 10})
            self.assertEqual(store.get(1, "up01")["bvid"], "a")
            self.assertEqual(store.get(2, "up01")["bvid"], "z")
            self.assertIsNone(store.get(3, "up01"))
            now[0] = 200.0
            store.put(1, "up01", {"bvid": "a", "position": 52})
            self.assertEqual(store.get(1, "up01")["at"], 100.0, "small moves are not rewritten")
            store.put(1, "sr01", {"bvid": "e", "position": 70})
            self.assertEqual([k for k, _ in store.rows(1)], ["sr01", "up01"], "newest first")
            reread = home.PcProgress(path)
            self.assertEqual(reread.get(1, "sr01")["position"], 70)
            for n in range(home.PROGRESS_MAX + 5):
                now[0] += 1
                store.put(1, f"v:bilibili:BV{n}", {"bvid": f"BV{n}", "position": 40})
            self.assertEqual(len(store.rows(1)), home.PROGRESS_MAX)
            store.forget(2, "up01")
            self.assertIsNone(home.PcProgress(path).get(2, "up01"))
            path.write_text("not json", encoding="utf-8")
            self.assertEqual(home.PcProgress(path).rows(1), [], "a broken file is an empty store")

    def test_cover_is_filled_once_and_kept_for_the_same_episode(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "pc-progress.json"
            now = [100.0]
            store = home.PcProgress(path, clock=lambda: now[0])
            store.put(1, "sr01", {"bvid": "ep1/1", "position": 50})
            store.set_cover(1, "sr01", "https://i0.hdslb.com/bfs/a.jpg")
            store.set_cover(1, "sr01", "https://i0.hdslb.com/bfs/b.jpg")
            store.set_cover(1, "nope", "https://i0.hdslb.com/bfs/b.jpg")
            self.assertEqual(home.PcProgress(path).get(1, "sr01")["cover"], "https://i0.hdslb.com/bfs/a.jpg")
            self.assertEqual(home.PcProgress(path).get(1, "sr01")["at"], 100.0, "filling a cover is not watching")
            self.assertIsNone(store.get(1, "nope"))
            now[0] = 200.0
            store.put(1, "sr01", {"bvid": "ep1/1", "position": 90})
            self.assertEqual(store.get(1, "sr01")["cover"], "https://i0.hdslb.com/bfs/a.jpg", "same episode keeps it")
            store.put(1, "sr01", {"bvid": "ep2/2", "position": 10})
            self.assertNotIn("cover", store.get(1, "sr01"), "another episode does not inherit it")


class FavouriteChannelKeyTests(unittest.TestCase):
    def test_fv_progress_item_is_an_episode_of_the_channel(self):
        self.assertEqual(home._pc_body({"kind": "episode", "channel": "fv01", "episode": 3}),
                         {"channel": "fv01", "episode": 3})
        self.assertEqual(home._pc_body({"kind": "video", "channel": "fv01"}), {"channel": "fv01"})


class ContinueCoverTests(unittest.TestCase):
    """ui-08: series watched on the PC (bangumi, multi-part, collections, YouTube playlists) have a cover in
    Continue watching: the one kept at play time, else the episode's own, else the whole video's or the
    series', else one background fetch; old records are filled in when the cover is known."""

    COVERS = {"ep2/2": "https://i0.hdslb.com/bfs/bangumi/ep2.jpg", "ss7": "https://i0.hdslb.com/bfs/bangumi/ss7.jpg",
              "BVitem000001": "https://i0.hdslb.com/bfs/archive/item.jpg"}

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = home.PcProgress(Path(self.tmp.name) / "pc-progress.json", clock=lambda: 1000.0)
        covers = dict(self.COVERS)
        self.client = types.SimpleNamespace(cover=lambda key: covers.get(key, ""))
        self.held = []
        self.relay = types.SimpleNamespace(pc_progress=self.store, clients={"bilibili": self.client},
                                           log=lambda _m: None)
        self.relay._cover_warm = home.CoverWarm(self.relay, start=self.held.append, sleep=lambda _s: None)

    def tearDown(self):
        self.tmp.cleanup()

    def rows(self, creators=()):
        class Account:
            lock = threading.Lock()
        Account.creators = list(creators)
        return {r["id"]: r["art"]["url"] for r in
                home._continue_rows(self.relay, web.Caller(user=1, role="user"), Account())}

    def put(self, key, **rec):
        self.store.put(1, key, dict({"position": 100, "duration": 1000}, **rec))

    def test_order_of_covers_and_backfill(self):
        from server.relay.state import Creator, Video
        self.put("v:bilibili:ss7", bvid="ep2/2", item="ss7", site="bilibili")            # its own episode cover
        self.put("v:bilibili:BVitem000001", bvid="BVother00001/5", item="BVitem000001",  # the collection's
                 site="bilibili")
        self.put("sr01", bvid="ep9/9", site="bilibili")                                   # the series' art
        self.put("v:youtube:PLx", bvid="dQw4w9WgXcQ", item="dQw4w9WgXcQ", site="youtube")
        self.put("v:bilibili:BVkept0000001", bvid="BVkept0000001", site="bilibili",
                 cover="https://i0.hdslb.com/bfs/archive/kept.jpg")
        self.put("v:bilibili:BVbad00000001", bvid="BVbad00000001", site="bilibili", cover="https://evil.example/x.jpg")
        series = Creator(id="sr01", site="bilibili", source="ss7", name="番剧", kind="series",
                         videos=[Video(bvid="ep9/9", title="9", duration=1000, pubdate=0)])
        art = self.rows([series])
        self.assertEqual(art["pc:v:bilibili:ss7"], home.thumb(self.COVERS["ep2/2"]))
        self.assertEqual(art["pc:v:bilibili:BVitem000001"], home.thumb(self.COVERS["BVitem000001"]))
        self.assertEqual(art["pc:sr01"], home.thumb(self.COVERS["ss7"]))
        self.assertEqual(art["pc:v:youtube:PLx"], home.thumb("https://i.ytimg.com/vi/dQw4w9WgXcQ/mqdefault.jpg"))
        self.assertEqual(art["pc:v:bilibili:BVkept0000001"], home.thumb("https://i0.hdslb.com/bfs/archive/kept.jpg"))
        self.assertEqual(art["pc:v:bilibili:BVbad00000001"], "", "only image hosts the thumbnail proxy accepts")
        # Found covers are written back, so a restart (empty client memory) still has them.
        again = home.PcProgress(self.store.path)
        self.assertEqual(again.get(1, "sr01")["cover"], self.COVERS["ss7"])
        self.assertEqual(again.get(1, "v:bilibili:ss7")["cover"], self.COVERS["ep2/2"])
        self.assertEqual(again.get(1, "v:bilibili:BVbad00000001").get("cover"), "https://evil.example/x.jpg")
        # The unknown one is fetched once in the background (the video's info carries its cover).
        self.assertEqual(self.relay._cover_warm._queue, [("video", "BVbad00000001")])

    def test_unknown_series_cover_asks_for_the_season(self):
        self.put("v:bilibili:ss8", bvid="ep3/3", item="ss8", site="bilibili")
        self.assertEqual(self.rows(), {"pc:v:bilibili:ss8": ""})
        self.assertEqual(self.relay._cover_warm._queue, [("series", "ss8")])
        self.assertEqual(len(self.held), 1)

    def test_a_favourite_folder_is_never_looked_up_or_fetched_for_a_cover(self):
        """收藏夹（fav…）的列表要主人自己的登录：封面只用那个视频自己的，补取时取那个视频，不取收藏夹。"""
        from server.relay.state import Creator, Video
        asked = []
        covers = {"BVfav0000001": "https://i0.hdslb.com/bfs/archive/fav1.jpg"}
        self.client.cover = lambda key: (asked.append(key), covers.get(key, ""))[1]
        fav = Creator(id="fv01", site="bilibili", source="fav111", name="收藏", kind="series",
                      videos=[Video(bvid="BVfav0000001", title="1", duration=1000, pubdate=0),
                              Video(bvid="BVfav0000002", title="2", duration=1000, pubdate=0)],
                      positions={"BVfav0000001": 120.0, "BVfav0000002": 130.0})
        self.put("fv01", bvid="BVfav0000002", site="bilibili")
        art = self.rows([fav])
        self.assertEqual(art["pc:fv01"], "")
        self.assertEqual(art["tv:fv01:1"], home.thumb(covers["BVfav0000001"]), "the video's own cover")
        self.assertNotIn("fav111", asked)
        self.assertEqual(self.relay._cover_warm._queue, [("video", "BVfav0000002")])

    def test_cover_warm_never_fetches_a_favourite_folder(self):
        self.relay._cover_warm.want("series", "fav111")
        self.assertEqual((self.relay._cover_warm._queue, self.held), ([], []))
        home._warm(self.relay, "series", "bilibili", "fav222")
        self.assertEqual(self.relay._cover_warm._queue, [])

    def test_collection_episode_covers_come_with_the_video_info(self):
        client = bilibili.Bilibili(fetch_json=lambda *_a, **_k: {})
        client._keep_view("BV1", {"pic": "https://i0.hdslb.com/bfs/archive/1.jpg", "ugc_season": {"sections": [
            {"episodes": [{"bvid": "BV2", "arc": {"pic": "//i1.hdslb.com/bfs/archive/2.jpg"}},
                          {"bvid": "BV3", "arc": {"pic": "https://evil.example/3.jpg"}}, "junk"]}]}})
        self.assertEqual(client.cover("BV2"), "https://i1.hdslb.com/bfs/archive/2.jpg")
        self.assertEqual(client.cover("BV3"), "")


class UnifiedContinueTests(unittest.TestCase):
    """Multi-platform Continue Watching: pc_progress + TV + CN platforms + cached B站/YouTube history."""

    def _make_relay(self, tmp: Path, cnplat=None, account_feeds=None, pc_progress=None, now=1000.0):
        store = pc_progress or home.PcProgress(tmp / "pc-progress.json", clock=lambda: now)
        return types.SimpleNamespace(
            pc_progress=store,
            cnplat=cnplat,
            account_feeds=account_feeds,
            clients={},
            log=lambda _m: None,
            clock=lambda: now,
            _home_lock=threading.Lock(),
            _home_cache={},
        )

    def _account(self, creators=()):
        class Account:
            lock = threading.Lock()
        Account.creators = list(creators)
        return Account()

    def test_continue_max_is_24_and_caps_output(self):
        self.assertEqual(home.CONTINUE_MAX, 24)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            now = [1000.0]
            store = home.PcProgress(root / "pc-progress.json", clock=lambda: now[0])
            for i in range(30):
                now[0] += 1
                store.put(1, f"v:bilibili:BV{i:010d}", {
                    "site": "bilibili", "bvid": f"BV{i:010d}", "title": f"视频 {i}",
                    "position": 100, "duration": 600,
                })
            relay = self._make_relay(root, pc_progress=store, now=now[0])
            rows = home._continue_rows(relay, web.Caller(user=1, role="user"), self._account())
            self.assertEqual(len(rows), 24)
            self.assertEqual(rows[0]["title"], "视频 29")
            self.assertEqual(rows[-1]["title"], "视频 6")

    def test_unified_ordering_across_pc_cn_feeds_and_tv(self):
        from server.relay.state import Creator, Video
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            now = [100.0]
            store = home.PcProgress(root / "pc-progress.json", clock=lambda: now[0])
            store.put(1, "v:bilibili:BVpc00000001", {
                "site": "bilibili", "bvid": "BVpc00000001", "title": "PC视频",
                "position": 120, "duration": 600,
            })

            class FakeCN:
                def recent_for_home(self, caller, limit=12):
                    self.last_limit = limit
                    return [
                        {"id": "yk1", "site": "youku", "site_label": "优酷", "title": "长安十二时辰",
                         "episode": "第3集", "art": "api/cnplat/thumb?u=yk", "url": "https://v.youku.com/v_show/id_1.html",
                         "position": 300, "duration": 2700, "device": "优酷", "at": 400},
                        {"id": "iq1", "site": "iqiyi", "site_label": "爱奇艺", "title": "狂飙",
                         "episode": "", "art": "", "url": "https://www.iqiyi.com/v_1.html",
                         "position": 0, "duration": 0, "at": 200},
                    ]

            class FakeFeeds:
                lock = threading.Lock()
                _cache = {
                    (1, "bili_history"): (1.0, [
                        {"site": "bilibili", "id": "BVhist000001", "title": "B站历史未看完",
                         "author": "UP1", "position": 150, "duration": 600, "date": 350, "done": False},
                        {"site": "bilibili", "id": "BVhistDone01", "title": "B站历史已看完",
                         "author": "UP1", "position": 590, "duration": 600, "date": 900, "done": True},
                        {"site": "bilibili", "id": "BVhistShort1", "title": "B站历史太短",
                         "author": "UP1", "position": 10, "duration": 600, "date": 950, "done": False},
                    ]),
                    (1, "yt_history"): (1.0, [
                        {"site": "youtube", "id": "dQw4w9WgXcQ", "title": "YT未看完",
                         "author": "Ch", "position": 0, "duration": 300, "date": 300, "done": False},
                        {"site": "youtube", "id": "abcdefghijk", "title": "YT已看完",
                         "author": "Ch", "position": 290, "duration": 300, "date": 800, "done": False},
                    ]),
                }

                def row(self, *_a, **_kw):
                    raise AssertionError("_continue_rows must never call feeds.row()")

                def _source(self, *_a, **_kw):
                    raise AssertionError("_continue_rows must never call feeds._source()")

            tv_creator = Creator(
                id="up01", site="bilibili", source="42", name="TV UP", kind="up",
                videos=[Video(bvid="BVtv00000001", title="TV视频", duration=600, pubdate=1)],
                positions={"BVtv00000001": 90.0},
            )
            cn = FakeCN()
            relay = self._make_relay(root, cnplat=cn, account_feeds=FakeFeeds(), pc_progress=store, now=500.0)
            rows = home._continue_rows(relay, web.Caller(user=1, role="user"), self._account([tv_creator]))
            self.assertEqual(cn.last_limit, 12)
            self.assertEqual(
                [r["title"] for r in rows],
                ["长安十二时辰", "B站历史未看完", "YT未看完", "狂飙", "PC视频", "TV视频"],
            )
            yk = rows[0]
            self.assertEqual(yk["id"], "cn:youku:https://v.youku.com/v_show/id_1.html")
            self.assertEqual(yk["kind"], "episode")
            self.assertEqual(yk["subtitle"], "优酷 · 第3集")
            self.assertEqual(yk["source"], "youku")
            self.assertEqual(yk["art"], {"url": "api/cnplat/thumb?u=yk", "ratio": "wide"})
            self.assertEqual(yk["progress"], {"position": 300, "duration": 2700, "device": "优酷", "updated_at": 400})
            self.assertEqual(yk["play"], {
                "kind": "cnplat", "site": "youku", "id": "yk1",
                "url": "https://v.youku.com/v_show/id_1.html", "title": "长安十二时辰",
            })
            iq = rows[3]
            self.assertEqual(iq["kind"], "video")
            self.assertEqual(iq["subtitle"], "爱奇艺")
            # Guests see neither CN nor account_feeds rows.
            guest_rows = home._continue_rows(relay, web.Caller(user=None, role="guest"), self._account())
            self.assertFalse([r for r in guest_rows if r["source"] in ("youku", "iqiyi", "youtube")])

    def test_deduplication_cn_show_and_cross_source_media(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            store = home.PcProgress(root / "pc-progress.json", clock=lambda: 200.0)
            store.put(1, "v:bilibili:BVsame000001", {
                "site": "bilibili", "bvid": "BVsame000001", "title": "同一视频-PC",
                "position": 100, "duration": 600,
            })

            class FakeCN:
                def recent_for_home(self, _caller, limit=12):
                    return [
                        {"id": "q1", "site": "qq", "site_label": "腾讯视频", "title": "庆余年 第二季",
                         "episode": "第5集", "url": "https://v.qq.com/x/cover/a/5.html", "at": 500},
                        {"id": "q2", "site": "qq", "site_label": "腾讯视频", "title": "庆余年·第二季",
                         "episode": "第4集", "url": "https://v.qq.com/x/cover/a/4.html", "at": 400},
                        {"id": "q3", "site": "qq", "site_label": "腾讯视频", "title": "另一标题",
                         "episode": "第5集", "url": "https://v.qq.com/x/cover/a/5.html#frag", "at": 450},
                        {"id": "q1-dup", "site": "qq", "site_label": "腾讯视频", "title": "庆余年第二季",
                         "episode": "第1集", "url": "https://v.qq.com/x/cover/a/5.html", "at": 100},
                        {"id": "m1", "site": "mgtv", "site_label": "芒果TV", "title": "庆余年 第二季",
                         "episode": "第2集", "url": "https://www.mgtv.com/b/1/2.html", "at": 300},
                    ]

            class FakeFeeds:
                lock = threading.Lock()
                _cache = {
                    (1, "bili_history"): (1.0, [
                        {"site": "bilibili", "id": "BVsame000001", "title": "同一视频-历史更新",
                         "author": "UP", "position": 200, "duration": 600, "date": 350, "done": False},
                    ]),
                }

            relay = self._make_relay(root, cnplat=FakeCN(), account_feeds=FakeFeeds(), pc_progress=store, now=600.0)
            rows = home._continue_rows(relay, web.Caller(user=1, role="user"), self._account())
            self.assertEqual([r["title"] for r in rows], ["庆余年 第二季", "同一视频-历史更新", "庆余年 第二季"])
            self.assertEqual([r["source"] for r in rows], ["qq", "bilibili", "mgtv"])

    def test_non_blocking_when_cnplat_missing_empty_or_throws(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            acc = self._account()
            caller = web.Caller(user=1, role="user")
            # No recent_for_home attribute yet
            relay1 = self._make_relay(root, cnplat=object())
            self.assertEqual(home._continue_rows(relay1, caller, acc), [])
            # Empty result
            relay2 = self._make_relay(root, cnplat=types.SimpleNamespace(recent_for_home=lambda _c, limit=12: []))
            self.assertEqual(home._continue_rows(relay2, caller, acc), [])
            # Raises an exception
            def boom(_c, limit=12):
                raise RuntimeError("remote down")
            relay3 = self._make_relay(root, cnplat=types.SimpleNamespace(recent_for_home=boom))
            self.assertEqual(home._continue_rows(relay3, caller, acc), [])

    def test_remove_continue_cn_persists_dismissed_and_calls_record_watch(self):
        import os
        import stat
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            calls = []
            remote_rows = [
                {"id": "yk1", "site": "youku", "site_label": "优酷", "title": "远端剧集",
                 "episode": "第1集", "url": "https://v.youku.com/v_show/id_99.html", "at": 500},
                {"id": "qq-nourl", "site": "qq", "site_label": "腾讯视频", "title": "无链接ID测试",
                 "url": "https://v.qq.com/x/cover/z.html", "at": 400},
            ]

            class FakeCN:
                def recent_for_home(self, _caller, limit=12):
                    return list(remote_rows)

                def record_watch(self, caller, body):
                    calls.append((caller.user, dict(body)))
                    return {"ok": True}

            relay = self._make_relay(root, cnplat=FakeCN(), now=600.0)
            caller = web.Caller(user=1, role="user")
            other = web.Caller(user=2, role="user")
            relay._home_cache[caller.key] = (1.0, {"ok": True})
            acc = self._account()

            # Valid CN URL item: calls record_watch + persists dismissed + clears home cache
            cid = "cn:youku:https://v.youku.com/v_show/id_99.html"
            res = home.remove_continue(relay, caller, {"id": cid})
            self.assertEqual(res, {"ok": True, "removed": True})
            self.assertNotIn(caller.key, relay._home_cache)
            self.assertEqual(calls, [(1, {"site": "youku", "url": "https://v.youku.com/v_show/id_99.html", "action": "remove"})])

            dismissed_file = root / "dismissed-continue.json"
            self.assertTrue(dismissed_file.exists())
            mode = stat.S_IMODE(os.stat(dismissed_file).st_mode)
            self.assertEqual(mode, 0o600)

            # Invalid non-http item_id: dismissed locally, does NOT call record_watch
            res2 = home.remove_continue(relay, caller, {"id": "cn:qq:not-a-url"})
            self.assertEqual(res2, {"ok": True, "removed": True})
            self.assertEqual(len(calls), 1)

            # Malformed cn: IDs rejected
            for bad in ("cn:", "cn:unknown:https://example.com/a", "cn:qq:"):
                self.assertFalse(home.remove_continue(relay, caller, {"id": bad})["ok"], bad)

            # Fresh relay (reloaded from disk) still hides dismissed remote row for user 1, not user 2
            relay_reloaded = self._make_relay(root, cnplat=FakeCN(), now=700.0)
            rows_u1 = home._continue_rows(relay_reloaded, caller, acc)
            self.assertEqual([r["title"] for r in rows_u1], ["无链接ID测试"])
            rows_u2 = home._continue_rows(relay_reloaded, other, acc)
            self.assertEqual([r["title"] for r in rows_u2], ["远端剧集", "无链接ID测试"])

    def test_remove_continue_feed_history_dismissed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)

            class FakeFeeds:
                lock = threading.Lock()
                _cache = {
                    (1, "bili_history"): (1.0, [
                        {"site": "bilibili", "id": "BVhistKeep01", "title": "保留B站",
                         "author": "UP", "position": 100, "duration": 600, "date": 500, "done": False},
                        {"site": "bilibili", "id": "BVhistDrop01", "title": "删除B站",
                         "author": "UP", "position": 100, "duration": 600, "date": 450, "done": False},
                    ]),
                    (1, "yt_history"): (1.0, [
                        {"site": "youtube", "id": "dQw4w9WgXcQ", "title": "删除YT",
                         "author": "Ch", "position": 0, "duration": 300, "date": 400, "done": False},
                    ]),
                }

            relay = self._make_relay(root, account_feeds=FakeFeeds(), now=600.0)
            caller = web.Caller(user=1, role="user")
            acc = self._account()

            for bad in ("bili_history:", "bili_history:bilibili:", "yt_history:youtube:"):
                self.assertFalse(home.remove_continue(relay, caller, {"id": bad})["ok"], bad)

            self.assertEqual(
                home.remove_continue(relay, caller, {"id": "bili_history:bilibili:BVhistDrop01"}),
                {"ok": True, "removed": True},
            )
            self.assertEqual(
                home.remove_continue(relay, caller, {"id": "yt_history:youtube:dQw4w9WgXcQ"}),
                {"ok": True, "removed": True},
            )
            relay_reloaded = self._make_relay(root, account_feeds=FakeFeeds(), now=700.0)
            rows = home._continue_rows(relay_reloaded, caller, acc)
            self.assertEqual([r["title"] for r in rows], ["保留B站"])

    def test_dismissed_continue_is_bounded(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "dismissed-continue.json"
            now = [1.0]
            store = home.DismissedContinue(path, clock=lambda: now[0])
            for i in range(home.DISMISSED_CONTINUE_MAX + 25):
                now[0] += 1
                store.add(1, f"cn:qq:https://v.qq.com/x/{i}.html")
            reloaded = home.DismissedContinue(path)
            ids = reloaded.ids(1)
            self.assertEqual(len(ids), home.DISMISSED_CONTINUE_MAX)
            self.assertNotIn("cn:qq:https://v.qq.com/x/0.html", ids)
            self.assertIn(f"cn:qq:https://v.qq.com/x/{home.DISMISSED_CONTINUE_MAX + 24}.html", ids)

            # forget() removes only the target user's dismissed entries (including 0 / None)
            store.add(2, "cn:qq:https://v.qq.com/x/other.html")
            store.add(0, "cn:qq:https://v.qq.com/x/zero.html")
            store.forget(1)
            after_forget = home.DismissedContinue(path)
            self.assertEqual(after_forget.ids(1), set())
            self.assertEqual(after_forget.ids(2), {"cn:qq:https://v.qq.com/x/other.html"})
            after_forget.forget(None)
            self.assertEqual(home.DismissedContinue(path).ids(0), set())


if __name__ == "__main__":
    unittest.main()


class ContinueTitleTests(unittest.TestCase):
    """A drama episode watched on the PC whose title is only its number shows the series name instead."""

    def rows(self, rec):
        import threading
        from server.relay import home

        class Store:
            def rows(self, user):
                return [("v:bilibili:ss41282", rec)]

        class Account:
            lock = threading.Lock()
            creators = []

        relay = types.SimpleNamespace(pc_progress=Store(), clients={})
        return home._continue_rows(relay, web.Caller(user=1, role="user"), Account())

    def test_numbered_episode(self):
        row = self.rows({"title": "1", "name": "Doctor X 第七季", "part": 1, "total": 10, "position": 48, "duration": 3468})[0]
        self.assertEqual((row["title"], row["subtitle"]), ("Doctor X 第七季", "第 1 集"))

    def test_named_episode_keeps_its_title(self):
        row = self.rows({"title": "大门未知子归来", "name": "Doctor X 第七季", "part": 1, "total": 10,
                         "position": 48, "duration": 3468})[0]
        self.assertEqual((row["title"], row["subtitle"]), ("大门未知子归来", "Doctor X 第七季 · 第 1 集"))
