"""The relay's two HTTP services, driven over real sockets with fakes behind them.

Bilibili and ffmpeg are replaced; what is checked is the part that runs on the
server: the key, the API answers the page reads, the channel table, and what a
stream request does to the saved state.
"""

import io
import json
import re
import sys
import tempfile
import threading
import unittest
import unittest.mock
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from server import channel_groups, now_playing
from server.relay import events, web
from server.relay.bilibili import BilibiliError
from server.relay.state import State, Video

KEY = "test-key-0123456789"


def videos(*ids):
    return [Video(bvid=v, title=f"t{v}", duration=600, pubdate=1000 - n)
            for n, v in enumerate(ids)]


class FakeClient:
    def __init__(self):
        self.gone = set()
        self.down = False

    def creator_id(self, text):
        if self.down:
            raise BilibiliError("offline")
        match = re.search(r"space\.bilibili\.com/(\d+)", text)
        return match.group(1) if match else None

    def creator(self, mid):
        return f"UP{mid}", videos("a", "b", "c")

    def uploads(self, mid):
        return videos("new", "a", "b")

    def video_id(self, text):
        if self.down:
            raise BilibiliError("offline")
        match = re.search(r"/video/(BV\w{10})", text)
        return match.group(1) if match else None

    def video(self, bvid):
        return Video(bvid=bvid, title=f"t{bvid}", duration=600, pubdate=0)

    def series_id(self, text):
        if self.down:
            raise BilibiliError("offline")
        match = re.search(r"/bangumi/play/(ss\d+)", text)
        return match.group(1) if match else None

    def series(self, source):
        if source == "ss9":
            raise BilibiliError("ss9: 没有免费的集（都要会员）", permanent=True)
        return f"番剧{source}", [Video(bvid=f"ep{n}/{n}", title=f"第{n}集", duration=600, pubdate=0)
                                 for n in (1, 2, 3)]

    def media_url(self, bvid):
        if self.down:
            raise BilibiliError("offline")
        if bvid in self.gone:
            raise BilibiliError("gone", permanent=True)
        return f"https://media.example/{bvid}.mp4"


class FakeProc:
    def kill(self):
        pass

    def wait(self, timeout=None):
        return 0


class FakeYouTube:
    """The cstone node's client: never touched by Bilibili links."""

    def __init__(self):
        self.opened = []

    def creator_id(self, text):
        return "https://www.youtube.com/@ltt" if "youtube.com/@ltt" in text else None

    def creator(self, channel):
        return "LTT", [Video(bvid="ytvideo0001", title="y1", duration=600, pubdate=0, site="youtube"),
                       Video(bvid="ytvideo0002", title="y2", duration=600, pubdate=0, site="youtube")]

    def uploads(self, channel):
        return self.creator(channel)[1]

    def video_id(self, text):
        return "ytcast00001" if "youtu.be/ytcast00001" in text else None

    def video(self, video_id):
        return Video(bvid=video_id, title="yt cast", duration=60, pubdate=0, site="youtube")

    def series_id(self, text):
        return "PLvWg2OZGt8Huee65hzUZ4Md3vMKZMnTYw" if "list=PLvWg2OZGt8Huee65hzUZ4Md3vMKZMnTYw" in text else None

    def series(self, playlist):
        return "灌籃高手", [Video(bvid=f"slamdunk00{n}", title=f"第{n}集", duration=1400, pubdate=0,
                                  site="youtube") for n in (1, 2)]

    def open(self, video_id, offset):
        self.opened.append((video_id, offset))
        return FakeProc()

    state = "ok"

    def health(self):
        if self.state is None:
            raise BilibiliError("node down")
        return {"state": self.state, "at": 1.0, "version": "x"}


class WebTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.table = root / "relay-channels.txt"
        self.state = State(root / "relay-state.json")
        self.client = FakeClient()
        self.started = []
        self.outcome = "ended"
        self.now = 1000.0
        self.events = root / "relay-events.json"
        self.youtube = FakeYouTube()
        self.main = root / "channels.txt"
        self.main.write_text("ch000 | CCTV1 | https://x/1.m3u8\nch001 | 湖南卫视 | https://x/2.m3u8\n"
                             "ch002 | 老高与小茉 | https://x/3.m3u8\n", encoding="utf-8")
        self.groups_file = root / "channel-groups.json"
        self.playing = root / "now-playing.json"
        self.remote_url = root / "remote-url.txt"
        self.relay = web.Relay(self.state, self.client, self.table, "/opt/ff", KEY,
                               events_out=self.events, youtube=self.youtube,
                               main_channels=self.main, groups_out=self.groups_file,
                               now_playing_in=self.playing, remote_url_out=self.remote_url,
                               public_url="https://iewww.com",
                               log=lambda _m: None, clock=lambda: self.now,
                               starter=self.fake_start, pumper=self.fake_pump)
        self.streams, self.manage = web.make_servers(self.relay, 0, 0)
        for server in (self.streams, self.manage):
            threading.Thread(target=server.serve_forever, daemon=True).start()

    def tearDown(self):
        for server in (self.streams, self.manage):
            server.shutdown()
            server.server_close()
        self.tmp.cleanup()

    def fake_start(self, ffmpeg, url, offset):
        self.started.append((url, offset))
        return FakeProc()

    def fake_pump(self, proc, write, on_tick):
        write(b"\x47" * 188)
        # A failure counted as "quick" is one that ends before any progress tick.
        if self.outcome != "failed":
            on_tick(30.0)
        return self.outcome

    def manage_url(self, path):
        return f"http://127.0.0.1:{self.manage.server_address[1]}{path}"

    def call(self, method, path, body=None, key=KEY):
        data = json.dumps(body).encode() if body is not None else None
        request = urllib.request.Request(self.manage_url(path), data=data, method=method)
        if key:
            request.add_header("X-Key", key)
        if data:
            request.add_header("Content-Type", "application/json")
        with urllib.request.urlopen(request, timeout=5) as answer:
            return json.loads(answer.read())

    def status(self, url):
        try:
            with urllib.request.urlopen(url, timeout=5) as answer:
                return answer.status, answer.read()
        except urllib.error.HTTPError as error:
            return error.code, b""

    def stream(self, cid):
        return self.status(f"http://127.0.0.1:{self.streams.server_address[1]}/ch/{cid}")

    # ---- key ----

    def test_wrong_or_missing_key_is_404(self):
        for key in (None, "wrong"):
            with self.assertRaises(urllib.error.HTTPError) as caught:
                self.call("GET", "/api/state", key=key)
            self.assertEqual(caught.exception.code, 404)
        self.assertEqual(self.status(self.manage_url("/"))[0], 404)

    def raw(self, method, path, headers=None, body=None):
        import http.client
        connection = http.client.HTTPConnection("127.0.0.1", self.manage.server_address[1], timeout=5)
        try:
            connection.request(method, path, body=body, headers=headers or {})
            answer = connection.getresponse()
            data = answer.read()
            return answer, data
        finally:
            connection.close()

    def login_cookie(self, path):
        answer, _ = self.raw("GET", path)
        self.assertEqual(answer.status, 302)
        self.assertRegex(answer.getheader("Location"), r"^/tv/\?s=[A-Za-z0-9_-]{40,}$")
        self.last_location = answer.getheader("Location")
        cookie = answer.getheader("Set-Cookie")
        for part in ("HttpOnly", "Secure", "SameSite=Lax", "Path=/tv/", "Max-Age=15552000"):
            self.assertIn(part, cookie)
        return cookie.split(";")[0]

    def test_key_link_logs_in_and_cookie_opens_the_page(self):
        cookie = self.login_cookie(f"/?k={KEY}")
        answer, body = self.raw("GET", "/tv/", {"Cookie": cookie})
        self.assertEqual(answer.status, 200)
        self.assertIn("小鼠电视".encode(), body)
        answer, body = self.raw("GET", "/api/state", {"Cookie": cookie})
        self.assertEqual(answer.status, 200)
        self.assertEqual(self.raw("GET", "/tv/", {"Cookie": "tvs=forged"})[0].status, 404)

    def test_home_screen_url_carries_the_session(self):
        """An iPhone home-screen app starts without Safari's cookies."""
        self.login_cookie(f"/?k={KEY}")
        answer, body = self.raw("GET", self.last_location)
        self.assertEqual(answer.status, 200)
        cookie = answer.getheader("Set-Cookie").split(";")[0]
        self.assertEqual(self.raw("GET", "/api/state", {"Cookie": cookie})[0].status, 200)
        self.assertEqual(self.raw("GET", "/tv/?s=forged")[0].status, 404)

    def test_code_link_and_new_code(self):
        self.relay.write_remote_url()
        code = self.state.ensure_code()
        self.assertEqual(self.remote_url.read_text().strip(), f"HTTPS://IEWWW.COM/TV/R/{code}")
        cookie = self.login_cookie(f"/r/{code}")
        self.assertEqual(self.raw("GET", "/r/AAAAAAAAAAAAAAAAAAAA")[0].status, 404)
        answer, body = self.raw("POST", "/api/code", {"Cookie": cookie, "Content-Type": "application/json"}, b"{}")
        self.assertEqual(json.loads(body), {"ok": True})
        self.assertNotIn(code, self.remote_url.read_text())
        self.assertEqual(self.raw("GET", "/api/state", {"Cookie": cookie})[0].status, 404)
        self.assertEqual(self.raw("GET", f"/r/{code}")[0].status, 404)

    def test_assets_need_no_login(self):
        answer, body = self.raw("GET", "/manifest.webmanifest")
        self.assertEqual(answer.status, 200)
        self.assertEqual(json.loads(body)["scope"], "/tv/")
        self.assertNotIn("start_url", json.loads(body))
        self.assertEqual(self.raw("GET", "/icon-180.png")[1][:4], b"\x89PNG")
        # RooTV: the manifest names the product and lists every icon, and each is served.
        manifest = json.loads(body)
        self.assertEqual(manifest["name"], "小鼠电视")
        def png(data):
            """(width, height, colour type) from a PNG's IHDR chunk."""
            self.assertEqual(data[:8], b"\x89PNG\r\n\x1a\n")
            return int.from_bytes(data[16:20], "big"), int.from_bytes(data[20:24], "big"), data[25]

        purposes = set()
        for icon in manifest["icons"]:
            answer, data = self.raw("GET", "/" + icon["src"])
            self.assertEqual(answer.status, 200, icon["src"])
            self.assertEqual(answer.headers["Content-Type"], icon["type"], icon["src"])
            purposes.add(icon["purpose"])
            if icon["type"] == "image/png":
                width, height = (int(n) for n in icon["sizes"].split("x"))
                self.assertEqual(png(data)[:2], (width, height), icon["src"])
                if icon["purpose"] == "maskable":
                    self.assertEqual(png(data)[2], 2, "a maskable icon is opaque (RGB)")
        self.assertEqual(purposes, {"any", "maskable"})
        sizes = {icon["sizes"] for icon in manifest["icons"] if icon["purpose"] == "any"}
        self.assertTrue({"192x192", "512x512"} <= sizes)
        for path, kind in (("/favicon.ico", "image/x-icon"), ("/favicon.svg", "image/svg+xml"),
                           ("/apple-touch-icon.png", "image/png")):
            answer, data = self.raw("GET", path)
            self.assertEqual((answer.status, answer.headers["Content-Type"]), (200, kind), path)
        # Opaque (RGB, colour type 2): iOS turns transparent corners black.
        self.assertEqual(png(self.raw("GET", "/apple-touch-icon.png")[1]), (180, 180, 2))
        self.assertEqual(self.raw("GET", "/pets/cici_mood1.png")[1][:4], b"\x89PNG")
        # The sound-provisioning page: public, at /tv/wifi (and /TV/W through nginx).
        for path in ("/wifi", "/tv/wifi", "/TV/W"):
            answer, body = self.raw("GET", path)
            self.assertEqual(answer.status, 200)
            self.assertIn("声波配网".encode(), body)

    # ---- remote ----

    def test_state_groups_and_now_playing(self):
        from server import now_playing
        self.relay.add_creator("https://space.bilibili.com/42")
        now_playing.write(self.playing, "ch001", True, True, now=self.now, since=self.now)
        state = self.call("GET", "/api/state")
        names = [g["name"] for g in state["groups"]]
        self.assertEqual(names, ["我的投屏", "UP 主", "央视", "卫视", "其他"])
        self.assertEqual(state["now"], {"channel": "ch001", "online": True, "switch": True,
                                        "group": "卫视", "name": "湖南卫视", "n": 1, "title": "",
                                        "since": self.now, "episode": 0, "total": 0,
                                        "video": None, "device": None, "listen": None})
        creators = next(g for g in state["groups"] if g["name"] == "UP 主")["channels"]
        self.assertEqual(creators, [{"id": "up01", "name": "UP42", "n": 1}])

    def test_switch(self):
        from server import now_playing
        self.assertEqual(self.call("POST", "/api/switch", {"channel": "ch000"})["error"], "小智没在线")
        now_playing.write(self.playing, "ch001", True, False, now=self.now)
        self.assertIn("手动换台", self.call("POST", "/api/switch", {"channel": "ch000"})["error"])
        now_playing.write(self.playing, "ch001", True, True, now=self.now)
        self.assertEqual(self.call("POST", "/api/switch", {"channel": "nope"})["error"], "没有这个台")
        self.assertEqual(self.call("POST", "/api/switch", {"channel": "ch000"}), {"ok": True, "at": self.now})
        self.assertEqual(events.read_event(self.events), (1, "switch", "ch000", None, "", 0))

    def test_device_volume_and_brightness(self):
        from server import now_playing
        self.assertEqual(self.call("POST", "/api/device", {"volume": 50})["error"], "小智没在线")
        now_playing.write(self.playing, "ch001", True, True, now=self.now, since=self.now)
        self.assertIn("固件", self.call("POST", "/api/device", {"volume": 50})["error"])
        # The firmware's step 0 is its brightest; the phone counts upwards.
        now_playing.write(self.playing, "ch001", True, True, now=self.now, since=self.now,
                          device={"volume": 70, "brightness": 1, "steps": 5})
        self.assertEqual(self.call("GET", "/api/state")["now"]["device"],
                         {"volume": 70, "brightness": 3, "steps": 5})
        self.assertTrue(self.call("POST", "/api/device", {"volume": 47})["ok"])
        self.assertEqual(events.read_event(self.events), (1, "volume", "", 50, "", 0), "rounded to a step of 10")
        self.assertTrue(self.call("POST", "/api/device", {"brightness": 4})["ok"])
        self.assertEqual(events.read_event(self.events), (2, "brightness", "", 0, "", 0), "the brightest step")
        self.assertFalse(self.call("POST", "/api/device", {"brightness": 5})["ok"])
        self.assertFalse(self.call("POST", "/api/device", {"volume": 120})["ok"])
        self.assertFalse(self.call("POST", "/api/device", {})["ok"])

    def test_pet_from_the_phone(self):
        from server import now_playing
        self.assertEqual(self.call("POST", "/api/pet", {"pet": 3})["error"], "小智没在线")
        now_playing.write(self.playing, "ch001", True, True, now=self.now, since=self.now,
                          device={"volume": 70, "brightness": 1, "steps": 5})
        self.assertIn("固件", self.call("POST", "/api/pet", {"pet": 3})["error"])
        now_playing.write(self.playing, "ch001", True, True, now=self.now, since=self.now,
                          device={"volume": 70, "brightness": 1, "steps": 5, "pet": 2})
        self.assertEqual(self.call("GET", "/api/state")["now"]["device"]["pet"], 2, "the pet in use")
        self.assertTrue(self.call("POST", "/api/pet", {"pet": 10})["ok"])
        self.assertEqual(events.read_event(self.events), (1, "pet", "", 10, "", 0))
        for bad in (11, -1, "3", True, None):
            self.assertFalse(self.call("POST", "/api/pet", {"pet": bad})["ok"], bad)

    def test_audio_only_from_the_phone(self):
        from server import now_playing
        self.assertEqual(self.call("POST", "/api/audio", {"on": True})["error"], "小智没在线")
        now_playing.write(self.playing, "ch001", True, True, now=self.now, since=self.now,
                          device={"volume": 70, "brightness": 1, "steps": 5})
        self.assertIn("固件", self.call("POST", "/api/audio", {"on": True})["error"])
        now_playing.write(self.playing, "ch001", True, True, now=self.now, since=self.now,
                          device={"volume": 70, "brightness": 1, "steps": 5, "audio_only": 0})
        self.assertEqual(self.call("GET", "/api/state")["now"]["device"]["audio_only"], 0)
        self.assertTrue(self.call("POST", "/api/audio", {"on": True})["ok"])
        self.assertEqual(events.read_event(self.events), (1, "audio", "", 1, "", 0))
        self.assertFalse(self.call("POST", "/api/audio", {"on": "yes"})["ok"])

    def test_move_a_channel_to_another_group(self):
        self.assertEqual(self.call("POST", "/api/groups", {"channel": "ch002", "group": "音乐"}), {"ok": True})
        groups = {g["name"]: [c["id"] for c in g["channels"]] for g in self.call("GET", "/api/state")["groups"]}
        self.assertEqual(groups["音乐"], ["ch002"])
        self.assertNotIn("其他", groups)
        self.call("POST", "/api/groups", {"channel": "ch002", "group": None})
        self.assertEqual(json.loads(self.groups_file.read_text()), {})
        self.assertFalse(self.call("POST", "/api/groups", {"channel": "cast", "group": "音乐"})["ok"])
        self.assertFalse(self.call("POST", "/api/groups", {"channel": "ch002", "group": "UP 主"})["ok"])
        self.state.add("bilibili", "fav111", "我的收藏", [Video("BVf", "f", 60, 1)], self.now, kind="series",
                       prefix="fv", most=8)
        self.assertFalse(self.call("POST", "/api/groups", {"channel": "fv01", "group": "动画影视"})["ok"],
                         "a favourite channel is fixed in B站收藏")
        self.assertFalse(self.call("POST", "/api/groups", {"channel": "fv01", "group": None})["ok"])
        self.assertNotIn("fv01", json.loads(self.groups_file.read_text()))

    def test_history_replay_and_delete(self):
        self.call("POST", "/api/cast", {"url": "https://www.bilibili.com/video/BV1aZpw6DEKJ"})
        self.now += 10
        self.call("POST", "/api/cast", {"url": "https://youtu.be/ytcast00001"})
        history = self.call("GET", "/api/state")["history"]
        self.assertEqual([(h["site"], h["id"]) for h in history],
                         [("youtube", "ytcast00001"), ("bilibili", "BV1aZpw6DEKJ")])
        answer = self.call("POST", "/api/history/play", {"site": "bilibili", "id": "BV1aZpw6DEKJ"})
        self.assertEqual(answer, {"ok": True, "title": "tBV1aZpw6DEKJ", "at": self.now})
        self.assertEqual(self.state.cast.bvid, "BV1aZpw6DEKJ")
        self.assertEqual(self.state.history[0]["id"], "BV1aZpw6DEKJ")
        self.assertEqual(self.call("DELETE", "/api/history/youtube/ytcast00001"), {"ok": True})
        self.assertEqual(len(self.state.history), 1)
        self.assertFalse(self.call("POST", "/api/history/play", {"site": "youtube", "id": "ytcast00001"})["ok"])

    # ---- creators ----

    def test_add_and_remove_update_the_table(self):
        answer = self.call("POST", "/api/creators", {"url": "https://space.bilibili.com/42"})
        self.assertEqual(answer, {"ok": True, "creator": {"id": "up01", "name": "UP42"}})
        self.assertIn("up01 | UP42(B站) | http://127.0.0.1:8099/ch/up01", self.table.read_text())
        state = self.call("GET", "/api/state")
        self.assertEqual(state["creators"][0]["left"], 3)
        self.assertEqual(self.call("DELETE", "/api/creators/up01"), {"ok": True})
        self.assertNotIn("up01", self.table.read_text())
        self.assertFalse(self.call("DELETE", "/api/creators/up01")["ok"])

    def test_site_marks_on_the_device_not_on_the_phone(self):
        """The device's list carries the site after the name; the phone page shows the bare name
        (it has its own site tag), and the room left is counted with the marks."""
        before = self.relay.room()["bytes"]
        self.call("POST", "/api/creators", {"url": "https://space.bilibili.com/42"})
        self.call("POST", "/api/creators", {"url": "https://www.youtube.com/@ltt"})
        table = self.table.read_text()
        self.assertIn("up01 | UP42(B站) |", table)
        self.assertIn("up02 | LTT(油管) |", table)
        state = self.call("GET", "/api/state")
        creators = next(g for g in state["groups"] if g["name"] == "UP 主")["channels"]
        self.assertEqual([c["name"] for c in creators], ["UP42", "LTT"])
        self.assertEqual([(c["id"], c["site"]) for c in state["creators"]], [("up01", "bilibili"), ("up02", "youtube")])
        cast = [("cast", "我的投屏")]
        used = channel_groups.config_bytes(cast + [("up01", "UP42(B站)"), ("up02", "LTT(油管)")]) - \
            channel_groups.config_bytes(cast)
        self.assertEqual(before - self.relay.room()["bytes"], used)

    def test_add_errors(self):
        self.assertFalse(self.call("POST", "/api/creators", {"url": "https://example.com/"})["ok"])
        self.assertFalse(self.call("POST", "/api/creators", {"url": ""})["ok"])
        self.call("POST", "/api/creators", {"url": "https://space.bilibili.com/42"})
        again = self.call("POST", "/api/creators", {"url": "https://space.bilibili.com/42"})
        self.assertEqual(again["ok"], False)
        self.client.down = True
        offline = self.call("POST", "/api/creators", {"url": "https://space.bilibili.com/43"})
        self.assertIn("稍后", offline["error"])

    # ---- series ----

    def test_series_added_played_in_order_and_removed(self):
        answer = self.call("POST", "/api/series", {"url": "https://www.bilibili.com/bangumi/play/ss7",
                                                   "name": " 海尔  兄弟 "})
        self.assertEqual(answer, {"ok": True, "series": {"id": "sr01", "name": "海尔 兄弟", "total": 3}})
        self.assertIn("sr01 | 海尔 兄弟(B站) | http://127.0.0.1:8099/ch/sr01", self.table.read_text())
        state = self.call("GET", "/api/state")
        self.assertEqual(state["series"], [{"id": "sr01", "name": "海尔 兄弟", "site": "bilibili", "source": "ss7",
                                            "episode": 1, "total": 3}])
        self.assertEqual(state["creators"], [])
        self.assertTrue(state["room"]["fits"])
        group = next(g for g in state["groups"] if g["name"] == "动画影视")
        self.assertEqual(group["channels"][0]["id"], "sr01")
        self.stream("sr01")
        self.stream("sr01")
        self.assertEqual([url for url, _ in self.started],
                         ["https://media.example/ep1/1.mp4", "https://media.example/ep2/2.mp4"])
        self.assertEqual(self.call("GET", "/api/state")["series"][0]["episode"], 3)
        self.assertEqual(self.call("DELETE", "/api/series/sr01"), {"ok": True})
        self.assertNotIn("sr01", self.table.read_text())

    def test_youtube_playlist_series_streams_through_the_node(self):
        answer = self.call("POST", "/api/series", {
            "url": "https://www.youtube.com/playlist?list=PLvWg2OZGt8Huee65hzUZ4Md3vMKZMnTYw", "name": "灌篮高手"})
        self.assertEqual(answer["series"], {"id": "sr01", "name": "灌篮高手", "total": 2})
        self.assertEqual(self.call("GET", "/api/state")["series"][0]["site"], "youtube")
        self.stream("sr01")
        self.stream("sr01")
        self.assertEqual(self.youtube.opened, [("slamdunk001", 0.0), ("slamdunk002", 0.0)])
        self.assertEqual(self.started, [])
        self.assertIn("播放列表", self.call("POST", "/api/series", {"url": "https://www.youtube.com/@ltt"})["error"])

    def test_series_default_name_and_errors(self):
        answer = self.call("POST", "/api/series", {"url": "https://www.bilibili.com/bangumi/play/ss7"})
        self.assertEqual(answer["series"]["name"], "番剧ss7")
        again = self.call("POST", "/api/series", {"url": "https://www.bilibili.com/bangumi/play/ss7"})
        self.assertEqual(again, {"ok": False, "error": "这部剧已经添加过了"})
        paid = self.call("POST", "/api/series", {"url": "https://www.bilibili.com/bangumi/play/ss9"})
        self.assertEqual(paid["error"], "没有免费的集（都要会员）")
        self.assertFalse(self.call("POST", "/api/series", {"url": "https://example.com/"})["ok"])
        self.client.down = True
        offline = self.call("POST", "/api/series", {"url": "https://www.bilibili.com/bangumi/play/ss8"})
        self.assertIn("稍后", offline["error"])

    def test_series_refused_only_when_its_own_channels_are_full(self):
        # A live table past the device's CONFIG packet does not count: the device just shows less of it.
        rows = [f"ch{n:03d} | 很长很长很长的频道名字{n} | https://x/{n}.m3u8" for n in range(300)]
        self.main.write_text("\n".join(rows) + "\n", encoding="utf-8")
        self.assertTrue(self.relay.room()["fits"])
        self.assertEqual(len(self.relay.channel_rows()), 301)       # the phone and the PC see the whole table
        # The user's own channels (cast, creators, series) must still fit as a whole.
        with unittest.mock.patch.object(channel_groups, "CONFIG_MAX", channel_groups.config_bytes(
                [("cast", "我的投屏")]) + web.CONFIG_SPARE_BYTES + 10):
            self.assertFalse(self.relay.room("海尔兄弟(B站)")["fits"])
            answer = self.call("POST", "/api/series", {"url": "https://www.bilibili.com/bangumi/play/ss7"})
            self.assertIn("满了", answer["error"])
            self.assertIsNone(self.state.get("sr01"))
        answer = self.call("POST", "/api/series", {"url": "https://www.bilibili.com/bangumi/play/ss7"})
        self.assertTrue(answer["ok"], answer)

    def test_series_episode_list_and_choice(self):
        self.relay.add_series("https://www.bilibili.com/bangumi/play/ss7")
        listed = self.call("GET", "/api/series/sr01/episodes")
        self.assertEqual(listed, {"ok": True, "id": "sr01", "name": "番剧ss7", "total": 3, "next": 1, "playing": 0,
                                  "episodes": [{"n": 1, "title": "第1集", "duration": 600, "state": "current"},
                                               {"n": 2, "title": "第2集", "duration": 600, "state": "left"},
                                               {"n": 3, "title": "第3集", "duration": 600, "state": "left"}]})
        self.stream("sr01")
        self.outcome = "client_gone"
        self.stream("sr01")
        rows = self.call("GET", "/api/series/sr01/episodes")["episodes"]
        self.assertEqual([r["state"] for r in rows], ["watched", "current", "left"])
        self.assertEqual(rows[1]["position"], 30, "progress of the episode in progress")
        # Device offline: the choice is kept for the next time the channel opens.
        answer = self.call("POST", "/api/series/sr01/play", {"episode": 3})
        self.assertEqual((answer["ok"], answer["episode"], answer["title"]), (True, 3, "第3集"))
        self.assertIn("没在线", answer["note"])
        self.assertIsNone(events.read_event(self.events))
        self.assertEqual(self.call("GET", "/api/state")["series"][0]["episode"], 3)
        self.started.clear()
        self.stream("sr01")
        self.assertEqual(self.started, [("https://media.example/ep3/3.mp4", 0.0)])
        # Device on another channel: switched to the series, which starts at the chosen episode.
        now_playing.write(self.playing, "ch001", True, True, now=self.now, since=self.now)
        answer = self.call("POST", "/api/series/sr01/play", {"episode": 1})
        self.assertEqual(answer, {"ok": True, "at": self.now, "episode": 1, "title": "第1集"})
        self.assertEqual(events.read_event(self.events), (1, "switch", "sr01", None, "", 0))
        self.assertEqual([r["state"] for r in self.call("GET", "/api/series/sr01/episodes")["episodes"]],
                         ["current", "left", "left"], "later episodes are unwatched again")
        # Firmware that cannot be switched from the phone.
        now_playing.write(self.playing, "ch001", True, False, now=self.now, since=self.now)
        self.assertIn("固件", self.call("POST", "/api/series/sr01/play", {"episode": 2})["note"])

    def test_series_episode_errors(self):
        self.relay.add_series("https://www.bilibili.com/bangumi/play/ss7")
        self.add()
        self.assertEqual(self.call("GET", "/api/series/sr09/episodes"), {"ok": False, "error": "没有这部剧"})
        self.assertEqual(self.call("POST", "/api/series/sr01/play", {"episode": 4})["error"], "没有第 4 集")
        self.assertEqual(self.call("POST", "/api/series/sr01/play", {"episode": 0})["error"], "没有第 0 集")
        self.assertEqual(self.relay.play_episode("up01", 1)["error"], "没有这部剧")
        self.assertEqual(self.relay.episodes("up01")["error"], "没有这部剧")
        for bad in ("2", True, 1.5, None):
            with self.assertRaises(urllib.error.HTTPError) as caught:
                self.call("POST", "/api/series/sr01/play", {"episode": bad})
            self.assertEqual(caught.exception.code, 400)
        with self.assertRaises(urllib.error.HTTPError) as caught:
            self.call("GET", "/api/series/sr01/episodes", key="wrong")
        self.assertEqual(caught.exception.code, 404)

    def test_series_list_refreshed_twice_a_day(self):
        self.relay.add_series("https://www.bilibili.com/bangumi/play/ss7")
        self.state.get("sr01").videos = self.state.get("sr01").videos[:1]
        self.now += 31 * 60
        self.relay.refresh_if_stale("sr01")
        self.assertEqual(len(self.state.get("sr01").videos), 1)
        self.now += 12 * 3600
        self.relay.refresh_if_stale("sr01")
        self.assertEqual(len(self.state.get("sr01").videos), 3)

    # ---- streams ----

    def add(self):
        self.relay.add_creator("https://space.bilibili.com/42")

    def test_stream_ended_marks_watched(self):
        self.add()
        code, body = self.stream("up01")
        self.assertEqual((code, body[:1]), (200, b"\x47"))
        self.assertEqual(self.started, [("https://media.example/a.mp4", 0.0)])
        self.assertEqual(self.state.get("up01").watched, ["a"])
        self.stream("up01")
        self.assertEqual(self.started[-1][0], "https://media.example/b.mp4")

    def test_stream_cut_short_saves_position(self):
        self.add()
        self.outcome = "client_gone"
        self.stream("up01")
        self.assertEqual(self.state.get("up01").watched, [])
        self.assertAlmostEqual(self.state.get("up01").positions["a"], 30.0, delta=1.0)
        reloaded = State(self.state.path)
        self.assertIn("a", reloaded.get("up01").positions)

    def test_source_failure_resumes_where_it_broke(self):
        """A switch away comes back 10 s early; a broken source carries on where it broke."""
        self.add()

        def play_then(outcome):
            def pump(proc, write, on_tick):
                write(b"\x47" * 188)
                on_tick(30.0)
                return outcome
            return pump

        self.relay.pumper = play_then("failed")
        self.stream("up01")
        self.relay.pumper = play_then("client_gone")
        self.stream("up01")
        self.assertAlmostEqual(self.started[-1][1], 30.0, delta=1.0)
        self.stream("up01")
        self.assertAlmostEqual(self.started[-1][1], 50.0, delta=1.0)

    def test_gone_video_skipped_transient_not(self):
        self.add()
        self.client.gone = {"a"}
        self.stream("up01")
        self.assertEqual(self.started[-1][0], "https://media.example/b.mp4")
        self.client.down = True
        self.assertEqual(self.stream("up01")[0], 503)
        self.assertNotIn("c", self.state.get("up01").watched)

    def test_quick_failures_skip_after_three(self):
        self.add()
        self.outcome = "failed"
        for _ in range(web.MAX_QUICK_FAILURES):
            self.stream("up01")
        self.assertIn("a", self.state.get("up01").watched)

    def test_stale_list_refreshed(self):
        self.add()
        self.now += 31 * 60
        self.stream("up01")
        self.assertEqual(self.started[-1][0], "https://media.example/new.mp4")

    # ---- cast ----

    def test_cast_switches_plays_and_returns(self):
        answer = self.call("POST", "/api/cast", {"url": "https://www.bilibili.com/video/BV1aZpw6DEKJ"})
        self.assertEqual(answer, {"ok": True, "title": "tBV1aZpw6DEKJ", "at": self.now})
        self.assertEqual(events.read_event(self.events), (1, "cast", "", None, "", 0))
        self.assertEqual(self.call("GET", "/api/state")["cast"],
                         {"title": "tBV1aZpw6DEKJ", "done": False})
        self.outcome = "client_gone"
        self.stream("cast")
        self.assertEqual(self.started[-1], ("https://media.example/BV1aZpw6DEKJ.mp4", 0.0))
        self.assertAlmostEqual(self.state.cast_position, 30.0, delta=1.0)
        self.outcome = "ended"
        self.stream("cast")
        self.assertEqual(self.started[-1][1], 20.0)
        self.assertTrue(self.state.cast_done)
        self.assertEqual(events.read_event(self.events), (2, "return", "", None, "", 0))
        # Chosen by hand afterwards, it plays again from the start.
        self.stream("cast")
        self.assertEqual(self.started[-1][1], 0.0)

    def test_cast_errors(self):
        self.assertFalse(self.call("POST", "/api/cast", {"url": "https://space.bilibili.com/42"})["ok"])
        self.assertEqual(self.stream("cast")[0], 404)
        self.assertIsNone(events.read_event(self.events))
        self.client.down = True
        offline = self.call("POST", "/api/cast", {"url": "https://www.bilibili.com/video/BV1aZpw6DEKJ"})
        self.assertIn("稍后", offline["error"])

    # ---- YouTube ----

    def test_youtube_creator_streams_through_the_node(self):
        answer = self.call("POST", "/api/creators", {"url": "https://www.youtube.com/@ltt/videos"})
        self.assertEqual(answer, {"ok": True, "creator": {"id": "up01", "name": "LTT"}})
        self.assertEqual(self.state.get("up01").site, "youtube")
        self.assertEqual(self.call("GET", "/api/state")["creators"][0]["site"], "youtube")
        self.stream("up01")
        self.assertEqual(self.youtube.opened, [("ytvideo0001", 0.0)])
        self.assertEqual(self.started, [])
        self.assertEqual(self.state.get("up01").watched, ["ytvideo0001"])

    def test_youtube_cast(self):
        answer = self.call("POST", "/api/cast", {"url": "https://youtu.be/ytcast00001"})
        self.assertEqual(answer, {"ok": True, "title": "yt cast", "at": self.now})
        self.stream("cast")
        self.assertEqual(self.youtube.opened, [("ytcast00001", 0.0)])
        self.assertEqual(self.state.cast.site, "youtube")

    def test_youtube_health_is_cached_and_reported(self):
        self.youtube.state = "login"
        self.assertEqual(self.call("GET", "/api/state")["youtube"], {"state": "login"})
        self.youtube.state = "ok"
        self.assertEqual(self.call("GET", "/api/state")["youtube"], {"state": "login"},
                         "asked at most once a minute")
        self.now += 61
        self.assertEqual(self.call("GET", "/api/state")["youtube"], {"state": "ok"})
        self.youtube.state = None
        self.now += 61
        self.assertEqual(self.call("GET", "/api/state")["youtube"], {"state": "unreachable"})
        self.relay.clients["youtube"] = None
        self.assertNotIn("youtube", self.call("GET", "/api/state"))

    def test_youtube_not_configured(self):
        self.relay.clients["youtube"] = None
        answer = self.call("POST", "/api/cast", {"url": "https://youtu.be/ytcast00001"})
        self.assertFalse(answer["ok"])
        self.assertIn("YouTube", answer["error"])

    def test_stream_info_over_http(self):
        self.relay.add_series("https://www.bilibili.com/bangumi/play/ss7")
        base = f"http://127.0.0.1:{self.streams.server_address[1]}"
        with urllib.request.urlopen(base + "/info/sr01", timeout=5) as answer:
            self.assertEqual(answer.headers["Content-Type"], "application/json; charset=utf-8")
            self.assertEqual(json.loads(answer.read()),
                             {"channel": "sr01", "title": "第1集", "episode": 1, "total": 3, "duration": 600})
        self.assertEqual(self.status(base + "/info/sr09")[0], 404)
        self.assertEqual(self.status(base + "/info/ch000")[0], 404)
        self.assertEqual(self.status(base + "/info/")[0], 404)

    def test_unknown_channel(self):
        self.assertEqual(self.stream("up09")[0], 404)
        self.assertEqual(self.status(f"http://127.0.0.1:{self.streams.server_address[1]}/x")[0], 404)


class FavouriteChannelIdTests(unittest.TestCase):
    def test_fv_channels_are_relay_channels(self):
        for cid in ("fv01", "fv08", "sr01", "up01", "cast"):
            self.assertTrue(web._relay_channel(cid), cid)
        for pattern in (web._CHANNEL, web._INFO):
            self.assertTrue(pattern.match(("/ch/" if pattern is web._CHANNEL else "/info/") + "fv01"))
        self.assertTrue(web._EPISODES.match("/api/series/fv01/episodes"))
        self.assertTrue(web._CREATOR.match("/api/series/fv01"))
        for cid in ("fvx", "ch000", "fv", "zz01"):
            self.assertFalse(web._relay_channel(cid), cid)


class DeviceTests(unittest.TestCase):
    """Two devices on their own media servers: the phone follows the one in use."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.now = 1000.0
        self.xz_now, self.xz_events = root / "xz-now.json", root / "xz-events.json"
        self.pp_now, self.pp_events = root / "pp-now.json", root / "pp-events.json"
        main = root / "channels.txt"
        main.write_text("ch000 | CCTV1 | https://x/1.m3u8\nch001 | 湖南卫视 | https://x/2.m3u8\n",
                        encoding="utf-8")
        self.relay = web.Relay(State(root / "state.json"), FakeClient(), root / "relay.txt", "/opt/ff", KEY,
                               events_out=self.xz_events, now_playing_in=self.xz_now,
                               main_channels=main, device_name="小智",
                               extra_devices=[("Passport", self.pp_now, self.pp_events)],
                               log=lambda _m: None, clock=lambda: self.now)

    def tearDown(self):
        self.tmp.cleanup()

    def names(self):
        return [(d["name"], d["online"], d["target"]) for d in self.relay.summary()["devices"]]

    def test_follows_the_device_in_use(self):
        self.assertEqual(self.names(), [("小智", False, True), ("Passport", False, False)])
        now_playing.write(self.pp_now, "ch000", True, True, now=self.now, since=self.now - 50)
        self.assertEqual(self.names(), [("小智", False, False), ("Passport", True, True)])
        self.assertTrue(self.relay.switch("ch001")["ok"])
        self.assertEqual(events.read_event(self.pp_events).channel, "ch001")
        self.assertIsNone(events.read_event(self.xz_events))
        # Both online: the one whose session (channel) started last.
        now_playing.write(self.xz_now, "ch001", True, True, now=self.now, since=self.now - 10)
        self.assertEqual(self.relay.target()["name"], "小智")
        self.relay.switch("ch000")
        self.assertEqual(events.read_event(self.xz_events).channel, "ch000")

    def test_episode_choice_goes_to_the_device_in_use(self):
        self.relay.add_series("https://www.bilibili.com/bangumi/play/ss7")
        now_playing.write(self.pp_now, "ch000", True, True, now=self.now, since=self.now)
        self.assertTrue(self.relay.play_episode("sr01", 2)["ok"])
        self.assertEqual(events.read_event(self.pp_events).channel, "sr01")
        self.assertIsNone(events.read_event(self.xz_events))

    def test_phone_picks_a_device(self):
        now_playing.write(self.xz_now, "ch001", True, True, now=self.now, since=self.now)
        now_playing.write(self.pp_now, "ch000", True, True, now=self.now, since=self.now - 50)
        self.assertEqual(self.relay.set_target("d1"), {"ok": True})
        self.assertEqual(self.relay.summary()["now"]["channel"], "ch000")
        self.assertFalse(self.relay.summary()["auto"])
        self.relay.switch("ch001")
        self.assertEqual(events.read_event(self.pp_events).channel, "ch001")
        self.assertFalse(self.relay.set_target("d9")["ok"])
        self.relay.set_target(None)
        self.assertEqual(self.relay.target()["name"], "小智")


class PlaybackControlTests(unittest.TestCase):
    """Seek and next cut the stream being served; the reopened one starts at the target."""

    def setUp(self):
        import threading as _threading
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.state = State(root / "relay-state.json")
        self.client = FakeClient()
        self.playing = root / "now-playing.json"
        self.events = root / "relay-events.json"
        self.started = []
        self.procs = []
        self.now = 1000.0
        self.mono = 50.0
        self.relay = web.Relay(self.state, self.client, root / "relay-channels.txt", "/opt/ff", KEY,
                               events_out=self.events, now_playing_in=self.playing,
                               log=lambda _m: None, clock=lambda: self.now,
                               monotonic=lambda: self.mono,
                               starter=self.fake_start, pumper=self.fake_pump)
        self.relay.add_creator("https://space.bilibili.com/42")
        from server import now_playing
        now_playing.write(self.playing, "up01", True, True, now=self.now, since=self.now)
        self._threading = _threading
        self.threads = []

    def tearDown(self):
        for proc in self.procs:
            proc.kill()
        # The play threads save state as they finish; let them, before the files go.
        for thread in self.threads:
            thread.join(5)
        self.tmp.cleanup()

    def fake_start(self, ffmpeg, url, offset):
        self.started.append((url, offset))
        proc = BlockingProc()
        self.procs.append(proc)
        return proc

    def fake_pump(self, proc, write, on_tick):
        proc.killed.wait(5)
        return "failed"

    def serve(self, cid="up01"):
        """Play the channel in a thread, as the TV server's decoder would."""
        class Handler:
            def __init__(self):
                self.wfile = io.BytesIO()
            def send_response(self, code): pass
            def send_header(self, *a): pass
            def end_headers(self): pass
            def send_error(self, code): self.error = code
        # Wait for THIS stream: its process started and registered as the channel's
        # active stream. A stream cut just before (next, previous, seek) can still be
        # registered while its thread unwinds, and under load it outlives this call's
        # start, so "the channel has an active stream" alone returned too early.
        started = len(self.procs)
        thread = self._threading.Thread(target=self.relay.play, args=(cid, Handler()), daemon=True)
        thread.start()
        self.threads.append(thread)
        import time as _time
        deadline = _time.monotonic() + 5
        while _time.monotonic() < deadline:
            with self.relay._active_lock:
                entry = self.relay._active.get(("", cid))
            if len(self.procs) > started and entry is not None and entry["proc"] is self.procs[-1]:
                return thread
            _time.sleep(0.005)
        self.fail("stream did not start")

    def test_progress_is_reported(self):
        self.serve()
        self.mono += 42
        video = self.relay.summary()["now"]["video"]
        lag = web.PLAYBACK_LAG_S
        self.assertEqual((video["position"], video["duration"], video["paused"]), (42.0 - lag, 600, False),
                         "what the device shows, behind what the relay has sent")
        self.assertTrue(video["moving"])
        self.mono = 50.0 + 1
        video = self.relay.summary()["now"]["video"]
        self.assertEqual((video["position"], video["moving"]), (0.0, False),
                         "never before the start, and not moving while the TV server buffers")
        self.assertEqual(video["started"], self.now)

    def test_seek_cuts_and_reopens_at_the_target(self):
        thread = self.serve()
        self.mono += 100 + web.PLAYBACK_LAG_S
        answer = self.relay.seek(delta=30)
        self.assertEqual((answer["ok"], answer["position"]), (True, 130.0))
        thread.join(2)
        self.assertTrue(self.procs[0].killed.is_set())
        self.assertEqual(self.state.get("up01").positions["a"], 130.0 + 10,
                         "the cut stream did not overwrite the target")
        self.serve()
        self.assertEqual(self.started[-1], ("https://media.example/a.mp4", 130.0))

    def test_quick_presses_add_up_before_the_new_stream(self):
        thread = self.serve()
        self.mono += 100 + web.PLAYBACK_LAG_S
        self.relay.seek(delta=30)
        thread.join(2)
        # The TV server has not reopened yet: the next press builds on the first.
        self.assertEqual(self.relay.summary()["now"]["video"]["position"], 130.0)
        self.assertEqual(self.relay.summary()["now"]["video"]["started"], 0.0)
        self.assertEqual(self.relay.seek(delta=30)["position"], 160.0)
        self.assertEqual(self.relay.seek(delta=-90)["position"], 70.0)
        self.serve()
        self.assertEqual(self.started[-1], ("https://media.example/a.mp4", 70.0))
        self.now += web.SEEK_BRIDGE_S + 1
        self.assertIsNotNone(self.relay.summary()["now"]["video"], "the new stream reports itself")

    def test_seek_and_next_tell_the_device(self):
        thread = self.serve()
        self.mono += 100 + web.PLAYBACK_LAG_S
        self.relay.seek(delta=-30)
        thread.join(2)
        last = events.read_event(self.events)
        self.assertEqual((last.action, last.value), ("seek", -30))
        self.serve()
        self.relay.next()
        self.assertEqual(events.read_event(self.events).action, "next")

    def test_seek_bounds(self):
        self.serve()
        self.mono += 10
        self.assertEqual(self.relay.seek(delta=-30)["position"], 0.0)
        self.serve()
        self.relay.seek(position=599)
        self.assertIn("a", self.state.get("up01").watched, "past the end is next")

    def test_voice_seek_targets(self):
        """Voice: a fraction or the end of the playing video, and a spoken time past the end refused."""
        thread = self.serve()
        self.assertEqual(self.relay.seek(fraction=0.5)["position"], 300.0)
        thread.join(2)
        self.serve()
        self.assertEqual(self.relay.seek(from_end=30)["position"], 570.0)
        self.serve()
        self.assertEqual(self.relay.seek(fraction=0.999)["position"], 590.0, "a fraction never becomes next")
        self.serve()
        self.assertEqual(self.relay.seek(position=700, within=True),
                         {"ok": False, "error": "这个视频只有 10 分"})
        self.assertEqual(self.relay.seek(position=598, within=True)["ok"], False)
        self.assertEqual(self.state.get("up01").watched, [], "refused, not skipped to the next")
        self.assertEqual(self.relay.seek(position=200, within=True)["position"], 200.0)

    def test_voice_seek_needs_the_duration(self):
        self.state.get("up01").videos[0].duration = 0
        self.serve()
        for given in ({"fraction": 0.5}, {"from_end": 30}):
            self.assertEqual(self.relay.seek(**given),
                             {"ok": False, "error": "不知道这个视频有多长，没法按比例跳"}, given)
        self.assertEqual(self.relay.seek(position=700, within=True)["position"], 700.0)

    def test_voice_seek_over_http(self):
        import json as _json
        import urllib.request as _request
        streams, manage = web.make_servers(self.relay, 0, 0)
        self._threading.Thread(target=manage.serve_forever, daemon=True).start()
        try:
            self.serve()

            def post(body):
                request = _request.Request(f"http://127.0.0.1:{manage.server_address[1]}/api/seek",
                                           data=_json.dumps(body).encode(), method="POST",
                                           headers={"X-Key": KEY, "Content-Type": "application/json"})
                try:
                    with _request.urlopen(request, timeout=5) as answer:
                        return _json.loads(answer.read())
                except urllib.error.HTTPError as error:
                    return error.code
            self.assertEqual(post({"fraction": 0.25})["position"], 150.0)
            self.serve()
            self.assertEqual(post({"position": 900, "within": True})["error"], "这个视频只有 10 分")
            self.assertEqual(post({"fraction": True}), 400)
            self.assertEqual(post({}), 400)
        finally:
            manage.shutdown()
            manage.server_close()
            streams.server_close()

    def test_next_marks_watched(self):
        thread = self.serve()
        self.assertTrue(self.relay.next()["ok"])
        thread.join(2)
        self.assertEqual(self.state.get("up01").watched, ["a"])
        self.serve()
        self.assertEqual(self.started[-1][0], "https://media.example/b.mp4")

    def test_next_on_a_cast_returns(self):
        from server import now_playing
        self.relay.cast("https://www.bilibili.com/video/BV1aZpw6DEKJ")
        now_playing.write(self.playing, "cast", True, True, now=self.now, since=self.now)
        self.serve("cast")
        self.assertTrue(self.relay.next()["ok"])
        self.assertEqual(events.read_event(self.events).action, "return")
        self.assertTrue(self.state.cast_done)

    def series(self):
        from server import now_playing
        self.relay.add_series("https://www.bilibili.com/bangumi/play/ss7")
        now_playing.write(self.playing, "sr01", True, True, now=self.now, since=self.now)

    def test_choosing_an_episode_on_the_channel_cuts_and_reopens_there(self):
        self.series()
        thread = self.serve("sr01")
        now = self.relay.summary()["now"]
        self.assertEqual((now["episode"], now["total"], now["title"]), (1, 3, "第1集"))
        self.mono += 100 + web.PLAYBACK_LAG_S
        answer = self.relay.play_episode("sr01", 3)
        self.assertEqual((answer["ok"], answer["cut"], answer["episode"]), (True, True, 3))
        self.assertNotIn("note", answer)
        thread.join(2)
        self.assertTrue(self.procs[0].killed.is_set())
        self.assertEqual(events.read_event(self.events), (1, "loading", "sr01", 3, "第3集", 3),
                         "no switch: the device is already there, it is only told what loads")
        self.assertEqual(self.state.get("sr01").watched, ["ep1/1", "ep2/2"])
        self.assertEqual(self.state.get("sr01").positions, {}, "the cut stream saved nothing")
        self.serve("sr01")
        self.assertEqual(self.started[-1], ("https://media.example/ep3/3.mp4", 0.0))
        self.assertEqual(self.relay.episodes("sr01")["playing"], 3)
        self.assertEqual(self.relay.summary()["now"]["episode"], 3)
        # The episode already playing: nothing is cut.
        answer = self.relay.play_episode("sr01", 3)
        self.assertEqual(answer["note"], "正在播这一集")
        self.assertFalse(self.procs[-1].killed.is_set())

    def test_previous_episode(self):
        self.series()
        self.serve("sr01")
        self.assertEqual(self.relay.previous()["error"], "已经是第 1 集")
        self.relay.next()
        self.serve("sr01")
        self.assertEqual(self.started[-1][0], "https://media.example/ep2/2.mp4")
        self.mono += 200
        answer = self.relay.previous()
        self.assertEqual((answer["ok"], answer["cut"], answer["episode"], answer["title"]), (True, True, 1, "第1集"))
        self.serve("sr01")
        self.assertEqual(self.started[-1], ("https://media.example/ep1/1.mp4", 0.0), "from the start")
        self.assertEqual(self.state.get("sr01").watched, [])

    def test_previous_only_on_series(self):
        self.serve()
        self.assertEqual(self.relay.previous()["error"], "只有剧集台能回到上一集")
        from server import now_playing
        now_playing.write(self.playing, "ch000", True, True, now=self.now, since=self.now)
        self.assertEqual(self.relay.previous()["error"], "现在没有在播视频")

    def test_choosing_an_episode_while_paused_resumes_on_it(self):
        self.series()
        thread = self.serve("sr01")
        self.relay.next()
        thread.join(2)
        thread = self.serve("sr01")
        self.mono += 50 + web.PLAYBACK_LAG_S
        self.relay.pause()
        thread.join(2)
        self.assertEqual(self.relay.summary()["now"]["episode"], 2, "known while paused")
        answer = self.relay.previous()
        self.assertTrue(answer["cut"])
        self.assertEqual(events.read_event(self.events).action, "resume")
        self.assertFalse(self.relay._paused)
        self.serve("sr01")
        self.assertEqual(self.started[-1], ("https://media.example/ep1/1.mp4", 0.0))

    def test_next_tells_the_device_what_loads(self):
        self.series()
        thread = self.serve("sr01")
        self.relay.next()
        thread.join(2)
        listed = events.read_events(self.events)
        self.assertEqual([(e.action, e.channel, e.value, e.text, e.total) for e in listed],
                         [("loading", "sr01", 2, "第2集", 3), ("next", "", None, "", 0)],
                         "loading first, so firmware that draws it skips the next box")
        # A creator's channel: the next video's title, no episode.
        from server import now_playing
        now_playing.write(self.playing, "up01", True, True, now=self.now, since=self.now)
        thread = self.serve("up01")
        self.relay.next()
        thread.join(2)
        loading = [e for e in events.read_events(self.events) if e.action == "loading"][-1]
        self.assertEqual((loading.channel, loading.value, loading.text, loading.total), ("up01", 0, "tb", 0))

    def test_previous_while_paused_says_loading_before_resume(self):
        self.series()
        thread = self.serve("sr01")
        self.relay.next()
        thread.join(2)
        thread = self.serve("sr01")
        self.relay.pause()
        thread.join(2)
        self.relay.previous()
        listed = events.read_events(self.events)
        self.assertEqual([e.action for e in listed[-2:]], ["loading", "resume"])
        self.assertEqual((listed[-2].value, listed[-2].text), (1, "第1集"))

    def test_stream_info_names_what_plays_or_would_open(self):
        self.series()
        self.assertEqual(self.relay.stream_info("sr01"),
                         {"channel": "sr01", "title": "第1集", "episode": 1, "total": 3, "duration": 600},
                         "before the stream opens: what it would open (no offset: nothing streams)")
        thread = self.serve("sr01")
        self.assertEqual(self.relay.stream_info("sr01")["episode"], 1)
        self.assertEqual(self.relay.stream_info("sr01")["offset"], 0.0, "streaming: from where")
        self.relay.next()
        thread.join(2)
        self.assertEqual(self.relay.stream_info("sr01")["episode"], 2, "after next: the next episode")
        self.assertNotIn("offset", self.relay.stream_info("sr01"), "cut: not streaming any more")
        self.assertEqual(self.relay.stream_info("up01"), {"channel": "up01", "title": "ta", "duration": 600})
        self.assertIsNone(self.relay.stream_info("up09"))
        self.assertIsNone(self.relay.stream_info("cast"), "nothing cast yet")
        self.relay.cast("https://www.bilibili.com/video/BV1aZpw6DEKJ")
        self.assertEqual(self.relay.stream_info("cast")["channel"], "cast")
        self.assertNotIn("episode", self.relay.stream_info("cast"))
        # Everything watched: the first again, without clearing the marks.
        state = self.state.get("sr01")
        state.watched = [v.bvid for v in state.videos]
        self.assertEqual(self.relay.stream_info("sr01")["episode"], 1)
        self.assertEqual(len(self.state.get("sr01").watched), 3, "only looked")

    def test_pause_and_resume_continue_exactly(self):
        thread = self.serve()
        self.mono += 50 + web.PLAYBACK_LAG_S
        answer = self.relay.pause()
        self.assertTrue(answer["ok"])
        thread.join(2)
        self.assertEqual(events.read_event(self.events).action, "pause")
        video = self.relay.summary()["now"]["video"]
        self.assertEqual((video["paused"], video["position"]), (True, 50.0))
        self.assertEqual(self.relay.open_channel("up01"), 503, "no stream while paused")
        self.assertTrue(self.relay.resume()["ok"])
        self.assertEqual(events.read_event(self.events).action, "resume")
        self.serve()
        self.assertEqual(self.started[-1], ("https://media.example/a.mp4", 50.0))

    def test_stream_info_offset_follows_seek_and_pause(self):
        """The progress bar's anchor: the new stream after a seek or a pause starts where it says."""
        thread = self.serve()
        self.mono += 30 + web.PLAYBACK_LAG_S
        self.assertTrue(self.relay.seek(delta=60)["ok"])
        thread.join(2)
        self.assertNotIn("offset", self.relay.stream_info("up01"), "between the cut and the new stream")
        thread = self.serve()
        info = self.relay.stream_info("up01")
        self.assertEqual((info["duration"], info["offset"]), (600, 90.0))
        self.mono += 10 + web.PLAYBACK_LAG_S
        self.relay.pause()
        thread.join(2)
        self.relay.resume()
        self.serve()
        self.assertEqual(self.relay.stream_info("up01")["offset"], 100.0)
        self.relay.state.get("up01").videos[0].duration = 0
        self.assertNotIn("duration", self.relay.stream_info("up01"), "length unknown: no bar")

    def test_pause_expires_and_ends_on_another_channel(self):
        from server import now_playing
        self.serve()
        self.relay.pause()
        self.now += web.PAUSE_MAX_S + 1
        self.assertNotEqual(self.relay.open_channel("up01"), 503, "a long pause ends by itself")
        self.relay.pause()  # nothing playing now: refused
        self.serve()
        self.relay.pause()
        now_playing.write(self.playing, "ch000", True, True, now=self.now, since=self.now)
        self.assertNotEqual(self.relay.open_channel("up01"), 503, "switching away ends the pause")

    def test_nothing_to_control(self):
        from server import now_playing
        self.assertFalse(self.relay.seek(delta=30)["ok"])
        now_playing.write(self.playing, "ch000", True, True, now=self.now, since=self.now)
        self.assertFalse(self.relay.next()["ok"])


class BlockingProc:
    def __init__(self):
        import threading as _threading
        self.killed = _threading.Event()

    def kill(self):
        self.killed.set()

    def wait(self, timeout=None):
        return -9


class PageFieldTests(unittest.TestCase):
    """The page's script and the API agree on field names (see test_channel_config.py)."""

    def test_page_fields_are_served(self):
        script = web.PAGE.split("<script>", 1)[1]
        used = set(re.findall(r"\b(?:data|now|data\.now|data\.now\.video|data\.now\.device|data\.youtube|v|d|g|c|h|cr|sr|room|answer|answer\.creator|answer\.series|eps|ep)\.(\w+)", script))
        used -= {"length", "find", "map", "includes"}
        served = {"now", "groups", "creators", "cast", "history", "group_names", "youtube", "state",
                  "channel", "online", "switch", "group", "name", "n", "title", "channels", "id",
                  "site", "at", "since", "left", "total", "ok", "error", "creator",
                  "video", "position", "duration", "paused", "started", "moving",
                  "device", "volume", "brightness", "steps", "pet", "audio_only",
                  "series", "room", "fits", "episode", "devices", "auto", "target",
                  "episodes", "next", "playing", "cut", "note", "me", "link",
                  # GET/POST /api/wifi (server/relay/wifi.py, server/tenancy/wifi.py state()).
                  "supported", "networks", "current", "reported_at", "pending", "key_changed", "seq",
                  # 我的: POST /api/phone-link and /api/qr, GET /api/sessions, POST /api/sessions/revoke
                  # {others}, POST /api/scan (console.py, web.py _scan).
                  "svg", "code", "poll", "ttl", "typed", "sessions", "count", "not_mine",
                  # GET /api/state for a member after another phone signed in by device recovery.
                  "notice",
                  # GET /api/state on a self-hosted relay: the bind code is 6 digits (web.py summary()).
                  "claim_digits",
                  # 用手机听: now.listen, POST /api/listen (web.py Relay.listen).
                  "listen", "url", "bye",
                  # 节目单: data.epg in GET /api/state when the guide is on (epg.py); /api/epg is read as a whole.
                  "epg",
                  # M6 phone remote: the 常看 group (data.frequent, livetally.py), the sleep timer (data.sleep,
                  # POST /api/sleep in home.py) and the search tab (GET /api/search/local, localsearch.py).
                  "frequent", "sleep", "sections",
                  # GET /api/state: which product (server/edition.py); the lite edition hides its turned-off parts.
                  "edition",
                  # Phone -> PC remote control (server/relay/pcremote.py): data.pc in GET /api/state.
                  "pc"}
        self.assertTrue(used, "no field reads found; the pattern no longer matches the page")
        self.assertLessEqual(used, served)

    def test_tabs_and_where_things_live(self):
        """Five tabs (M6): 遥控, 直播, 搜索 (which took over 投屏), 订阅 and 我的; guests keep the first three.
        订阅 holds only creators and series; devices, sign-ins and the rest live under 我的."""
        page = web.PAGE.split("<script>", 1)[0]
        nav = re.search(r'<nav id="tabs"[^>]*>(.*?)</nav>', page, re.S).group(1)
        self.assertEqual(re.findall(r'data-page="(\w+)"', nav), ["remote", "live", "search", "creators", "mine"])
        self.assertRegex(nav, r'data-page="creators" class="noguest"')
        self.assertRegex(nav, r'data-page="mine" class="noguest"')
        for tab in ("remote", "live", "search"):
            self.assertNotRegex(nav, rf'data-page="{tab}"[^>]*noguest', f"guests keep {tab}")

        def section(name):
            return re.search(rf'<section class="page[^"]*" id="{name}"[^>]*>(.*?)</section>', page, re.S).group(1)

        subs = section("creators")
        for field in ("creator", "add", "creatorList", "seriesLink", "seriesName", "addSeries", "seriesList"):
            self.assertIn(f'id="{field}"', subs, field)
        mine = section("mine")
        for field in ("deviceList", "bindopen", "scanpc", "phonelink", "sessionsopen", "adminBox", "invite",
                      "logout", "newcode"):
            self.assertNotIn(f'id="{field}"', subs, f"{field} moved out of 订阅")
            self.assertIn(f'id="{field}"', mine, f"{field} lives under 我的")
        self.assertIn('href="login"', mine, "输入登录码")
        self.assertIn('id="claim"', section("bindpage"))
        self.assertIn('id="sessionList"', section("sessions"))
        self.assertIn('id="logoutOthers"', section("sessions"))
        self.assertIn('id="scanany"', section("remote"))
        # 投屏 lives in 搜索 now: a pasted link is cast with the same POST /api/cast, the history stays for members.
        self.assertIn('id="play"', section("search"))
        self.assertRegex(section("search"), r'<div class="noguest">\s*<h2 class="h3">放过的</h2>')
        script = web.PAGE.split("<script>", 1)[1]
        self.assertIn("MOVED_TABS", script, "a remembered tab that no longer exists is moved, not ignored")
        self.assertIn('cast: "search"', script)
        self.assertIn('call("POST", "api/cast", { url: $("q").value })', script)


if __name__ == "__main__":
    unittest.main()
