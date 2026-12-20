"""Other websites in the relay (server/relay/websites.py and its wiring in web.py).

Pure parts: share-text URLs, the local-address refusal, site keys, cookies.txt
filtering, the per-site settings files, the HLS input choice and the node's
error classes. Through the relay (a fake "web" client, real HTTP): a pasted
page plays on the PC as a browser file (vod), as HLS through the relay's own
ffmpeg, or through the node's stream when the site goes through the YouTube
proxy; DRM is said as such; guests are refused; casting to the TV records the
video with site "web" and the TV's stream opens it through the node.
"""

from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
from server.relay import web, websites
from server.relay.bilibili import SourceError
from server.relay.state import Video
from server.relay.youtube import NodeError

import test_relay_vod as tv
import test_relay_watch as tw
from test_relay_web import FakeProc

PAGE = "https://www.dailymotion.com/video/x8abcd"
NOW = 1_800_000_000


def cookie_line(domain, name="sid", expiry=NOW + 3600):
    return "\t".join([domain, "TRUE", "/", "TRUE", str(expiry), name, "value"])


class UrlTests(unittest.TestCase):
    def test_share_text(self):
        self.assertEqual(websites.first_url("看这个 https://v.youku.com/v_show/id_X.html?a=1，好看"),
                         "https://v.youku.com/v_show/id_X.html?a=1")
        self.assertEqual(websites.first_url("no link here"), "")

    def test_which_site(self):
        self.assertTrue(websites.is_web_link(PAGE))
        for other in ("https://www.bilibili.com/video/BV1xx411c7mD", "https://b23.tv/abc",
                      "https://www.youtube.com/watch?v=jNQXAC9IVRw", "https://youtu.be/jNQXAC9IVRw",
                      "BV1xx411c7mD", "www.dailymotion.com/video/x"):
            self.assertFalse(websites.is_web_link(other), other)
        self.assertEqual(web._site_of(PAGE), "web")
        self.assertEqual(web._site_of("https://b23.tv/abc"), "bilibili")
        self.assertEqual(web._site_of("BV1xx411c7mD"), "bilibili")
        self.assertEqual(web._site_of("https://youtu.be/jNQXAC9IVRw"), "youtube")

    def test_safe_url(self):
        self.assertEqual(websites.safe_url("分享 HTTPS://WWW.Dailymotion.com/video/x8abcd#t=3"),
                         "https://www.dailymotion.com/video/x8abcd")
        self.assertEqual(websites.safe_url("https://tv.cctv.com"), "https://tv.cctv.com/")
        for bad in ("http://127.0.0.1:8080/tv", "http://localhost/x", "http://10.0.0.2/v", "http://192.168.31.1/",
                    "http://[::1]/v", "http://nas.local/v", "http://router/", "file:///etc/passwd",
                    "https://a:b@example.com/", "https://example.com/" + "x" * 2100, ""):
            self.assertIsNone(websites.safe_url(bad), bad)

    def test_site_key(self):
        self.assertEqual(websites.site_key("https://v.youku.com/x"), "youku.com")
        self.assertEqual(websites.site_key("https://news.cctv.com.cn/x"), "cctv.com.cn")
        self.assertEqual(websites.site_key("https://1.2.3.4/x"), "")
        self.assertEqual(websites.clean_site("Youku.com"), "youku.com")
        self.assertEqual(websites.clean_site("https://www.iqiyi.com/v_1.html"), "iqiyi.com")
        self.assertEqual(websites.clean_site("not a site"), "")


class CookieTests(unittest.TestCase):
    def test_keeps_only_the_site(self):
        text = "\n".join(["# Netscape HTTP Cookie File", cookie_line(".youku.com"), cookie_line("v.youku.com", "a"),
                          "#HttpOnly_" + cookie_line(".youku.com", "h"), cookie_line(".google.com", "g"),
                          cookie_line(".youku.com", "old", NOW - 10), "junk line"])
        content, count = websites.parse_cookies(text, "youku.com", now=NOW)
        self.assertEqual(count, 3)
        self.assertNotIn("google", content)
        self.assertEqual(content.count("\n"), 2 + 4)

    def test_refusals_do_not_echo_the_file(self):
        for text, site in (("", "youku.com"), ("hello\nworld", "youku.com"),
                           (cookie_line(".google.com", "secretname"), "youku.com")):
            with self.assertRaises(websites.CookieError) as caught:
                websites.parse_cookies(text, site, now=NOW)
            self.assertNotIn("secretname", str(caught.exception))

    def test_settings_files(self):
        with tempfile.TemporaryDirectory() as folder:
            settings = websites.Settings(Path(folder) / "websites")
            self.assertEqual(settings.summary(), [])
            settings.save_cookies("youku.com", cookie_line(".youku.com"))
            path = settings.cookies_path("youku.com")
            self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)
            settings.set_proxy("dailymotion.com", "youtube")
            rows = {r["site"]: r for r in settings.summary()}
            self.assertEqual(set(rows), {"youku.com", "dailymotion.com"})
            self.assertTrue(rows["youku.com"]["cookies"]["present"])
            self.assertEqual(rows["youku.com"]["proxy"], "direct")
            self.assertEqual(rows["dailymotion.com"]["proxy"], "youtube")
            settings.set_proxy("dailymotion.com", "direct")
            self.assertTrue(settings.delete_cookies("youku.com"))
            self.assertFalse(settings.delete_cookies("youku.com"))
            self.assertEqual(settings.summary(), [])


class ClientTests(unittest.TestCase):
    def test_errors_become_kinds(self):
        def fetch(path, params, timeout=None):
            raise NodeError(422, json.dumps({"error": "x", "kind": "drm"}))
        client = websites.Web(fetch_json=fetch)
        with self.assertRaises(SourceError) as caught:
            client.video(PAGE)
        self.assertTrue(caught.exception.permanent)
        self.assertEqual(websites.message_of(caught.exception), websites.MESSAGES["drm"])

        def busy(path, params, timeout=None):
            raise NodeError(503, "busy")
        with self.assertRaises(SourceError) as caught:
            websites.Web(fetch_json=busy).video(PAGE)
        self.assertFalse(caught.exception.permanent)
        self.assertEqual(caught.exception.reason, "busy")

    def test_list_is_not_a_video(self):
        client = websites.Web(fetch_json=lambda path, params, timeout=None: {"kind": "list", "entries": []})
        with self.assertRaises(SourceError) as caught:
            client.video(PAGE)
        self.assertEqual(websites.message_of(caught.exception), websites.MESSAGES["list"])

    def test_video(self):
        asked = []

        def fetch(path, params, timeout=None):
            asked.append((path, params))
            return {"kind": "video", "id": params["url"], "title": "A clip", "duration": 61}
        video = websites.Web(fetch_json=fetch).video(PAGE)
        self.assertEqual((video.bvid, video.title, video.duration, video.site), (PAGE, "A clip", 61, "web"))
        self.assertEqual(asked, [("/web/info", {"url": PAGE})])

    def test_hls_input(self):
        hls = {"format_id": "hls-480", "url": "https://cdn.example/480.m3u8", "vcodec": "avc1", "acodec": "mp4a",
               "headers": {"User-Agent": "UA", "Referer": "https://www.dailymotion.com/"}}
        self.assertEqual(websites.hls_input({"format_id": "hls-480", "formats": [hls]}),
                         ("https://cdn.example/480.m3u8", "UA", "https://www.dailymotion.com/"))
        split = {"format_id": "v+a", "formats": [dict(hls, format_id="v", acodec="none"),
                                                 dict(hls, format_id="a", vcodec="none")]}
        self.assertIsNone(websites.hls_input(split), "separate video and audio go through the node")
        self.assertEqual(websites.hls_input({"format_id": "x+y", "formats": [hls]})[0], hls["url"])


class FakeWeb:
    """The "web" client: one page whose formats are set per test."""

    def __init__(self, base):
        self.base = base
        self.kind = "mp4"
        self.fail = None
        self.opened = []
        self.infos = 0

    def video_id(self, text):
        return websites.safe_url(text)

    def video(self, url):
        self.infos += 1
        if self.fail is not None:
            raise self.fail
        return Video(bvid=url, title="A clip", duration=60, pubdate=0, site="web")

    def formats(self, url, prefetch=False, fresh=False, timeout=None):
        if self.fail is not None:
            raise self.fail
        expire = int(time.time()) + 20000
        if self.kind == "mp4":
            formats = [{"format_id": "http-360", "url": f"{self.base}/clip.mp4?expire={expire}", "protocol": "https",
                        "vcodec": "avc1.42001E", "acodec": "mp4a.40.2", "height": 360, "ext": "mp4"}]
        else:
            formats = [{"format_id": "hls-480", "url": "https://cdn.example/480.m3u8", "protocol": "m3u8_native",
                        "vcodec": "avc1.4d401e", "acodec": "mp4a.40.2", "height": 480, "ext": "mp4",
                        "headers": {"User-Agent": "WebUA", "Referer": "https://www.dailymotion.com/"}}]
        return {"id": url, "title": "A clip", "duration": 60, "format_id": formats[0]["format_id"],
                "formats": formats}

    def open(self, url, offset):
        self.opened.append((url, offset))
        return FakeProc()

    def creator_id(self, text):
        return None

    def series_id(self, text):
        return None


class RelayWebTests(unittest.TestCase):
    selfhost = True
    setUp_relay = tw.RelayWatchTests.setUp
    tearDown_relay = tw.RelayWatchTests.tearDown
    online = tw.RelayWatchTests.online
    request = tw.RelayWatchTests.request
    media = tv.RelayVodTests.media

    def setUp(self):
        self.setUp_relay()
        self.upstream = tv.Upstream()
        self.upstream.files["/clip.mp4"] = tv.CLIP
        self.data = tempfile.TemporaryDirectory()
        self.relay.selfhost_data = Path(self.data.name)
        self.relay.youtube_kind = "local"
        self.relay.youtube_proxy = lambda: "http://127.0.0.1:9"
        self.logs = []
        self.relay.log = self.logs.append
        self.site = FakeWeb(self.upstream.base)
        self.relay.clients["web"] = self.site
        self.relay.webvod = websites.WebVod(lambda: self.relay.clients.get("web"),
                                            proxy_of=lambda url: websites.proxy_url(self.relay, url),
                                            log=lambda _m: None)
        self.relay.vod.opener = tv.no_proxy_open
        self.carol = self.accounts.create_user("Carol")
        self.cookies["carol"] = "tvs=" + self.accounts.new_session(self.carol, "pc")

    def tearDown(self):
        self.relay.vod.stop_all()
        self.tearDown_relay()
        self.upstream.close()
        self.data.cleanup()

    def watch(self, who="carol", text=PAGE, **body):
        body.setdefault("viewer", "c0ffee00")
        body.setdefault("vod", True)
        status, _, raw = self.request("POST", "/tv/api/watch", who, dict(body, url=text))
        self.assertEqual(status, 200)
        return json.loads(raw)

    def test_a_browser_file_plays_as_vod(self):
        answer = self.watch(dash=True)
        self.assertTrue(answer["ok"], answer)
        self.assertEqual((answer["mode"], answer["title"], answer["duration"]), ("vod", "A clip", 60))
        code, _, data = self.media(answer["url"], "bytes=0-99")
        self.assertEqual((code, data), (206, tv.CLIP[:100]))
        self.assertEqual(self.site.opened, [], "no node stream")
        self.assertFalse(any(PAGE in line for line in self.logs), "the log names the site, not the address")
        history = self.relay.user_state(self.carol).history_entry("web", PAGE)
        self.assertIsNotNone(history, "remembered in the cast history with site web")

    def test_hls_through_the_relays_ffmpeg(self):
        self.site.kind = "hls"
        answer = self.watch(dash=True)
        self.assertEqual(answer["mode"], "hls", answer)
        stream = next(s for s in self.relay.watch.streams() if s.sid == answer["sid"])
        self.assertEqual(stream.source.url, "https://cdn.example/480.m3u8")
        self.assertEqual((stream.source.user_agent, stream.source.referer), ("WebUA", "https://www.dailymotion.com/"))
        self.assertEqual(self.site.opened, [])

    def test_a_proxied_site_uses_the_nodes_stream(self):
        self.site.kind = "hls"
        websites.settings_of(self.relay).set_proxy("dailymotion.com", "youtube")
        answer = self.watch(dash=True)
        self.assertEqual(answer["mode"], "hls")
        stream = next(s for s in self.relay.watch.streams() if s.sid == answer["sid"])
        self.assertTrue(stream.wait_ready(5))
        self.assertEqual(self.site.opened, [(PAGE, 0.0)])

    def test_drm_and_lists_are_said(self):
        self.site.fail = SourceError("web /web/info: drm", permanent=True, reason="drm")
        answer = self.watch()
        self.assertFalse(answer["ok"])
        self.assertEqual(answer["error"], websites.MESSAGES["drm"])

    def test_guests_and_no_local_mode(self):
        status, _, raw = self.request("POST", "/tv/api/watch", "guest", {"viewer": "c0ffee00", "url": PAGE})
        self.assertIn("访客", json.loads(raw).get("error", ""))
        guest = web.Caller(user=None, role="guest", device=tw.ALICE_DEVICE)
        self.assertEqual(self.relay.cast(PAGE, guest)["error"], web.WEB_GUEST)
        del self.relay.clients["web"]
        self.assertEqual(self.watch()["error"], web.WEB_OFF)

    def test_cast_to_the_tv(self):
        alice = web.Caller(user=self.alice, role="user", name="Alice")
        answer = self.relay.cast("看看这个 " + PAGE, alice)
        self.assertTrue(answer["ok"], answer)
        slot = self.relay._cast_of(self.relay._pick(alice, None))
        self.assertEqual((slot.cast.site, slot.cast.bvid), ("web", PAGE))
        self.relay._start(slot.cast, 12.0)
        self.assertEqual(self.site.opened, [(PAGE, 12.0)])
        self.assertEqual(self.relay.cast("http://192.168.1.2/video", alice)["ok"], False)

    def test_info_and_settings_endpoints(self):
        status, _, raw = self.request("GET", "/tv/api/websites/settings", "carol")
        self.assertEqual(status, 404, "only the admin")
        self.cookies["admin"] = "tvs=" + self.accounts.new_session(self.admin, "pc")
        status, _, raw = self.request("GET", "/tv/api/websites/settings", "admin")
        self.assertEqual((status, json.loads(raw)["sites"]), (200, []))
        status, _, raw = self.request("POST", "/tv/api/websites/cookies", "admin",
                                      {"url": PAGE, "text": cookie_line(".dailymotion.com", expiry=0)})
        answer = json.loads(raw)
        self.assertTrue(answer["ok"], answer)
        self.assertEqual(answer["sites"][0]["site"], "dailymotion.com")
        self.assertNotIn("value", raw.decode())
        status, _, raw = self.request("POST", "/tv/api/websites/proxy", "admin",
                                      {"site": "dailymotion.com", "proxy": "youtube"})
        self.assertEqual(json.loads(raw)["sites"][0]["proxy"], "youtube")
        self.assertEqual(websites.proxy_url(self.relay, PAGE), "http://127.0.0.1:9")
        status, _, raw = self.request("POST", "/tv/api/websites/cookies/delete", "admin", {"site": "dailymotion.com"})
        self.assertFalse(json.loads(raw)["sites"][0]["cookies"]["present"])
        status, _, _ = self.request("GET", "/tv/api/websites/info?url=" + PAGE, "guest")
        self.assertEqual(status, 404, "guests do not see websites")


@unittest.skipUnless(shutil.which("node"), "node is not installed")
class ConsoleWebTests(unittest.TestCase):
    def test_console_web_logic(self):
        result = subprocess.run(["node", str(ROOT / "tests" / "console_web_test.mjs")],
                                capture_output=True, text=True, encoding="utf-8", timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr)


class ThumbTests(unittest.TestCase):
    def test_only_seen_covers_are_proxied(self):
        thumbs = websites.Thumbs(size=2)
        self.assertEqual(thumbs.add("http://192.168.1.1/a.jpg", PAGE), "")
        self.assertEqual(thumbs.add("", PAGE), "")
        link = thumbs.add("https://img.example/a.jpg", PAGE)
        self.assertEqual(link, "api/websites/thumb?u=https%3A%2F%2Fimg.example%2Fa.jpg")
        self.assertEqual(thumbs.page_of("https://img.example/a.jpg"), PAGE)
        self.assertIsNone(thumbs.page_of("https://img.example/other.jpg"))
        thumbs.add("https://img.example/b.jpg", PAGE)
        thumbs.add("https://img.example/c.jpg", PAGE)
        self.assertIsNone(thumbs.page_of("https://img.example/a.jpg"), "the oldest is forgotten")

    def test_fetch_checks_type_and_size(self):
        class Answer:
            def __init__(self, kind, data):
                self.headers = {"Content-Type": kind}
                self.data = data

            def read(self, n):
                return self.data[:n]

            def __enter__(self):
                return self

            def __exit__(self, *_):
                return False

        self.assertEqual(websites.fetch_thumb("https://i/x", opener=lambda r, timeout: Answer("image/jpeg", b"jpg")),
                         (b"jpg", "image/jpeg"))
        self.assertIsNone(websites.fetch_thumb("https://i/x", opener=lambda r, timeout: Answer("text/html", b"<x>")))
        big = b"x" * (websites.THUMB_MAX + 1)
        self.assertIsNone(websites.fetch_thumb("https://i/x", opener=lambda r, timeout: Answer("image/png", big)))


class SniffAndWebLibraryTests(unittest.TestCase):
    selfhost = True
    setUp_relay = tw.RelayWatchTests.setUp
    tearDown_relay = tw.RelayWatchTests.tearDown
    online = tw.RelayWatchTests.online
    request = tw.RelayWatchTests.request

    def setUp(self):
        self.setUp_relay()
        self.data = tempfile.TemporaryDirectory()
        self.relay.selfhost_data = Path(self.data.name)
        self.cookies["carol"] = "tvs=" + self.accounts.new_session(self.carol if hasattr(self, "carol") else self.alice, "pc")

    def tearDown(self):
        bridge = getattr(self.relay, "_hls_bridge", None)
        if bridge is not None:
            bridge.close()
        self.tearDown_relay()
        self.data.cleanup()

    def test_direct_media_urls_work_without_ytnode(self):
        self.assertEqual(websites.is_direct_media_url("https://cdn.example.com/live/stream.m3u8?token=1"), "hls")
        self.assertEqual(websites.is_direct_media_url("https://cdn.example.com/movie.mp4"), "mp4")
        self.assertEqual(websites.is_direct_media_url("https://www.dailymotion.com/video/x8abcd"), "")

        info = websites.sniff_html_media("https://cdn.example.com/cinema/matrix.m3u8")
        self.assertEqual(info["kind"], "video")
        self.assertEqual(info["formats"][0]["protocol"], "m3u8_native")
        self.assertEqual(info["formats"][0]["url"], "https://cdn.example.com/cinema/matrix.m3u8")

        client = websites.Web()
        vid = client.video("https://cdn.example.com/clips/trailer.mp4")
        self.assertEqual((vid.bvid, vid.title, vid.site), ("https://cdn.example.com/clips/trailer.mp4", "trailer", "web"))

    def test_html5_sniff_fallback_and_cloudflare_antibot(self):
        html_ok = ('<html><head><meta property="og:title" content="Test Film">'
                   '<meta property="og:image" content="https://img.example.com/poster.jpg"></head>'
                   '<body><video src="https://cdn.example.com/video/hls/index.m3u8"></video></body></html>')

        def unsupported_node(path, params, timeout=None):
            raise NodeError(400, json.dumps({"error": "unsupported", "kind": "unsupported"}))

        client = websites.Web(
            fetch_json=unsupported_node,
            sniffer=lambda url, proxy="": websites.sniff_html_media(url, fetcher=lambda _u: html_ok),
        )
        info = client.info("https://example.org/watch/123")
        self.assertEqual(info["title"], "Test Film")
        self.assertEqual(info["formats"][0]["url"], "https://cdn.example.com/video/hls/index.m3u8")

        cf_html = '<html><body><div data-auth=\'{"provider":"CLOUDFLARE"}\'></div></body></html>'
        with self.assertRaises(SourceError) as caught:
            websites.sniff_html_media("https://www.kubb.tv/play/abc", fetcher=lambda _u: cf_html)
        self.assertEqual(caught.exception.reason, "antibot")
        self.assertEqual(websites.message_of(caught.exception), websites.MESSAGES["antibot"])

    def test_web_library_crud_http(self):
        # Guest receives 404.
        st, _, _ = self.request("GET", "/tv/api/library/web-items", "guest")
        self.assertEqual(st, 404)

        # Signed-in user can add, list, and delete web library items.
        st, _, raw = self.request("POST", "/tv/api/library/web-items", "carol", {
            "url": "https://cdn.example.com/movie/dune.m3u8",
            "title": "Dune",
            "channel": "movie",
        })
        self.assertEqual(st, 200)
        added = json.loads(raw)
        self.assertTrue(added["ok"], added)
        wid = added["item"]["id"]
        self.assertEqual((added["item"]["title"], added["item"]["channel"]), ("Dune", "movie"))

        st, _, raw = self.request("GET", "/tv/api/library/web-items", "carol")
        self.assertEqual(st, 200)
        items = json.loads(raw)["items"]
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["id"], wid)

        st, _, raw = self.request("POST", "/tv/api/library/web-items/delete", "carol", {"id": wid})
        self.assertEqual(st, 200)
        self.assertEqual(json.loads(raw)["items"], [])

    def test_capture_endpoint_and_stream_hints_referer(self):
        # Guest receives 404.
        st, _, _ = self.request("POST", "/tv/api/websites/capture", "guest", {
            "url": "https://cdn.example.com/hls/master.m3u8",
            "kind": "hls",
        })
        self.assertEqual(st, 404)

        # Private/LAN IP rejected.
        st, _, raw = self.request("POST", "/tv/api/websites/capture", "carol", {
            "url": "http://192.168.1.50/live.m3u8",
            "kind": "hls",
        })
        self.assertEqual(st, 200)
        self.assertFalse(json.loads(raw)["ok"])

        # Capture a stream whose path does not end with .m3u8 (type=hls) + Referer + page_url.
        stream_url = "https://cdn.example.com/stream/998877?token=abc"
        page_url = "https://www.kubb.tv/play/dmGpkLDQfO6"
        st, _, raw = self.request("POST", "/tv/api/websites/capture", "carol", {
            "url": stream_url,
            "kind": "hls",
            "title": "Captured Movie",
            "thumb": "https://img.kubb.tv/poster.jpg",
            "referer": page_url,
            "page_url": page_url,
            "user_agent": "CustomSafariUA",
        })
        self.assertEqual(st, 200)
        ans = json.loads(raw)
        self.assertTrue(ans["ok"], ans)
        self.assertEqual(ans["url"], stream_url)
        self.assertEqual(ans["referer"], page_url)
        self.assertEqual(ans["page_url"], page_url)
        self.assertEqual(ans["stream_kind"], "hls")
        self.assertTrue(ans["thumb"].startswith("api/websites/thumb?u="))

        # StreamHints feeds Web.info / Web.formats / hls_input with Referer & UA.
        client = websites.Web(hints_of_fn=lambda: websites.hints_of(self.relay))
        fmt_info = client.formats(stream_url)
        self.assertEqual(websites.hls_input(fmt_info), (stream_url, "CustomSafariUA", page_url))

        # Save into WebLibrary and verify metadata persists and reloads into a fresh StreamHints.
        st, _, raw = self.request("POST", "/tv/api/library/web-items", "carol", {
            "url": stream_url,
            "title": "Captured Movie",
            "channel": "movie",
            "referer": page_url,
            "page_url": page_url,
            "stream_kind": "hls",
        })
        self.assertEqual(st, 200)
        saved_item = json.loads(raw)["item"]
        self.assertEqual(saved_item["referer"], page_url)
        self.assertEqual(saved_item["page_url"], page_url)
        self.assertEqual(saved_item["stream_kind"], "hls")

        delattr(self.relay, "_web_hints")
        reloaded_hint = websites.hints_of(self.relay).get(stream_url)
        self.assertIsNotNone(reloaded_hint)
        self.assertEqual(reloaded_hint["referer"], page_url)
        self.assertEqual(reloaded_hint["kind"], "hls")

    def test_probe_m3u8_duration(self):
        class FakeResp:
            def __init__(self, body: bytes):
                self._body = body

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self, _n=None):
                return self._body

        master = (
            "#EXTM3U\n"
            "#EXT-X-STREAM-INF:BANDWIDTH=800000\n"
            "low/index.m3u8\n"
            "#EXT-X-STREAM-INF:BANDWIDTH=2400000\n"
            "high/index.m3u8\n"
        ).encode()
        vod_media = (
            "#EXTM3U\n"
            "#EXTINF:10.5,\nseg0.ts\n"
            "#EXTINF:10.5,\nseg1.ts\n"
            "#EXTINF:9.0,\nseg2.ts\n"
            "#EXT-X-ENDLIST\n"
        ).encode()
        live_short = (
            "#EXTM3U\n"
            "#EXTINF:6.0,\nseg0.ts\n"
            "#EXTINF:6.0,\nseg1.ts\n"
        ).encode()

        seen: list[tuple[str, str, str]] = []

        def opener(req, timeout=0):
            seen.append((
                req.full_url,
                req.get_header("Referer") or "",
                req.get_header("User-agent") or "",
            ))
            if req.full_url == "https://cdn.example.com/v/master.m3u8":
                return FakeResp(master)
            if req.full_url in ("https://cdn.example.com/v/low/index.m3u8", "https://cdn.example.com/v/high/index.m3u8"):
                return FakeResp(vod_media)
            if req.full_url == "https://cdn.example.com/live/short.m3u8":
                return FakeResp(live_short)
            raise AssertionError(f"unexpected url: {req.full_url}")

        dur = websites.probe_m3u8_duration(
            "https://cdn.example.com/v/master.m3u8",
            referer="https://www.kubb.tv/play/123",
            user_agent="TestUA",
            opener=opener,
        )
        self.assertEqual(dur, 30)
        self.assertEqual(seen[0], ("https://cdn.example.com/v/master.m3u8", "https://www.kubb.tv/play/123", "TestUA"))
        self.assertEqual(seen[1][0], "https://cdn.example.com/v/low/index.m3u8")

        self.assertEqual(
            websites.probe_m3u8_duration("https://cdn.example.com/live/short.m3u8", opener=opener),
            0,
        )

        # ensure_hint_duration backfills saved duration==0 HLS hints AND heals bogus duration==1 hints,
        # persisting the healed duration back into WebLibrary and probing only once.
        hints = websites.StreamHints()
        lib = websites.WebLibrary(Path(self.data.name) / "heal-web.json")
        lib_url = "https://cdn.example.com/v/master.m3u8"
        lib.add(lib_url, title="Saved HLS", channel="movie", referer="https://www.kubb.tv/play/123",
                stream_kind="hls", duration=1)
        saved = hints.remember(
            lib_url,
            title="Saved HLS",
            referer="https://www.kubb.tv/play/123",
            user_agent="TestUA",
            kind="hls",
            duration=1,
        )
        self.assertFalse(saved["probed"])
        before_calls = len(seen)
        self.assertEqual(
            websites.ensure_hint_duration(hints, lib_url, saved, opener=opener, library=lib),
            30,
        )
        after_first = len(seen)
        self.assertGreater(after_first, before_calls)
        updated = hints.get(lib_url)
        self.assertEqual(updated["duration"], 30)
        self.assertTrue(updated["probed"])
        self.assertEqual(lib.list()[0]["duration"], 30)
        # Second call does not hit opener again.
        self.assertEqual(
            websites.ensure_hint_duration(hints, lib_url, updated, opener=opener, library=lib),
            30,
        )
        self.assertEqual(len(seen), after_first)

        # _capture ignores bogus duration=1 on HLS streams (does not persist 1).
        st_bogus, _, raw_bogus = self.request("POST", "/tv/api/websites/capture", "carol", {
            "url": "https://cdn.example.com/v/unreachable.m3u8",
            "kind": "hls",
            "title": "Placeholder Bug",
            "referer": "https://www.kubb.tv/play/123",
            "duration": 1,
        })
        self.assertEqual(st_bogus, 200)
        bogus_ans = json.loads(raw_bogus)
        self.assertTrue(bogus_ans["ok"], bogus_ans)
        self.assertEqual(bogus_ans["duration"], 0)

    def test_captured_vod_hls_source_is_bounded_and_seekable(self):
        stream_url = "https://cdn.example.com/vod/movie.m3u8"
        page_url = "https://www.kubb.tv/play/dmGpkLDQfO6"

        st, _, raw = self.request("POST", "/tv/api/websites/capture", "carol", {
            "url": stream_url,
            "kind": "hls",
            "title": "Bounded Movie",
            "referer": page_url,
            "page_url": page_url,
            "duration": 5420,
        })
        self.assertEqual(st, 200)
        cap = json.loads(raw)
        self.assertTrue(cap["ok"], cap)
        self.assertEqual(cap["duration"], 5420)

        # Even with clients["web"] absent, direct captured HLS builds bounded VOD source and seeks.
        self.relay.clients["web"] = None
        acct = self.relay.user_state(self.alice)
        cast1 = self.relay._pc_cast(acct, stream_url, None, user=self.alice)
        self.assertIsInstance(cast1, dict)
        self.assertEqual(cast1["item"].duration, 5420)

        video = cast1["item"]
        src = self.relay._web_source(("video", "pc", "web", stream_url), video, 120.0, None)
        self.assertTrue(src.url.startswith("http://127.0.0.1:") and "/hls/" in src.url)
        self.assertTrue(src.bounded)
        self.assertFalse(src.paced)
        self.assertEqual(src.offset, 120.0)
        self.assertEqual(src.referer, page_url)

        stream_obj = type("FakeStream", (), {
            "sid": "s1",
            "device": "pc-dev-1",
            "source": src,
            "channel_name": "Bounded Movie",
            "video": video,
            "player": "pc",
            "pos": lambda self_s: 120.0,
        })()
        ans = self.relay._watch_answer(stream_obj, duration=5420, start=120.0)
        self.assertTrue(ans["seekable"])
        self.assertTrue(ans["bounded"])
        self.assertEqual(ans["duration"], 5420)
        self.assertEqual(ans["start"], 120.0)

        # Replay / seek path via _pc_cast(account, None, {"site": "web", "id": ...}) with client["web"] = None.
        cast2 = self.relay._pc_cast(acct, None, {"site": "web", "id": stream_url}, user=self.alice)
        self.assertIsInstance(cast2, dict)
        self.assertEqual(cast2["item"].duration, 5420)
        src2 = self.relay._web_source(("video", "pc", "web", stream_url), cast2["item"], 300.0, None)
        self.assertTrue(src2.url.startswith("http://127.0.0.1:") and "/hls/" in src2.url)
        self.assertTrue(src2.bounded)
        self.assertFalse(src2.paced)
        self.assertEqual(src2.offset, 300.0)

    def test_hls_bridge_rewrites_master_and_serves_disguised_segments(self):
        import re
        import urllib.error
        import urllib.parse
        import urllib.request

        # Pure playlist rewrite picks highest bandwidth variant & normalizes disguised .jpeg -> .ts,
        # plus #EXT-X-KEY / #EXT-X-MAP URIs.
        master = (
            "#EXTM3U\n"
            "#EXT-X-STREAM-INF:BANDWIDTH=800000,RESOLUTION=640x360\n"
            "640x360/video.m3u8\n"
            "#EXT-X-STREAM-INF:BANDWIDTH=2800000,RESOLUTION=1280x720\n"
            "1280x720/video.m3u8\n"
        )
        rewritten_master = websites.rewrite_hls_playlist(
            master,
            "https://c.surrit.com/vid/playlist.m3u8",
            lambda u, ext: f"http://127.0.0.1:9999/hls/s/{ext}?u={urllib.parse.quote(u, safe='')}",
        )
        self.assertNotIn("640x360", rewritten_master)
        self.assertIn("1280x720%2Fvideo.m3u8", rewritten_master)

        sub = (
            "#EXTM3U\n"
            '#EXT-X-KEY:METHOD=AES-128,URI="enc.key"\n'
            '#EXT-X-MAP:URI="init.dat"\n'
            "#EXTINF:4.8,\n"
            "video0.jpeg\n"
            "#EXT-X-ENDLIST\n"
        )
        rewritten_sub = websites.rewrite_hls_playlist(
            sub,
            "https://c.surrit.com/vid/1280x720/video.m3u8",
            lambda u, ext: f"http://127.0.0.1:9999/hls/s/item.{ext}?u={urllib.parse.quote(u, safe='')}",
        )
        self.assertIn('URI="http://127.0.0.1:9999/hls/s/item.key?', rewritten_sub)
        self.assertIn('URI="http://127.0.0.1:9999/hls/s/item.mp4?', rewritten_sub)
        self.assertIn("item.ts?u=https%3A%2F%2Fc.surrit.com%2Fvid%2F1280x720%2Fvideo0.jpeg", rewritten_sub)

        class FakeResp:
            def __init__(self, body: bytes, status: int = 200, ctype: str = "application/octet-stream"):
                self._body = body
                self._pos = 0
                self.status = status
                self.headers = {"Content-Type": ctype, "Content-Length": str(len(body))}

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self, n: int = -1):
                if n is None or n < 0:
                    out = self._body[self._pos:]
                    self._pos = len(self._body)
                    return out
                out = self._body[self._pos:self._pos + n]
                self._pos += len(out)
                return out

        seen_hdrs: list[tuple[str, str, str, str]] = []
        seg_bytes = b"\x47" * 188

        def opener_factory(_proxy: str):
            def _open(req, timeout=0):
                seen_hdrs.append((
                    req.full_url,
                    req.get_header("Referer") or "",
                    req.get_header("Origin") or "",
                    req.get_header("User-agent") or "",
                ))
                if req.full_url == "https://c.surrit.com/vid/playlist.m3u8":
                    return FakeResp(master.encode(), ctype="application/vnd.apple.mpegurl")
                if req.full_url == "https://c.surrit.com/vid/1280x720/video.m3u8":
                    return FakeResp(sub.encode(), ctype="application/vnd.apple.mpegurl")
                if req.full_url == "https://c.surrit.com/vid/1280x720/video0.jpeg":
                    return FakeResp(seg_bytes, ctype="image/jpeg")
                raise AssertionError(f"unexpected upstream request: {req.full_url}")
            return _open

        bridge = websites.HlsBridge(opener_factory=opener_factory)
        loopback = urllib.request.build_opener(urllib.request.ProxyHandler({})).open
        try:
            wrapped = bridge.wrap(
                "https://c.surrit.com/vid/playlist.m3u8",
                referer="https://missav.ws/dm31/en/fc2-ppv-797159",
                user_agent="TestSafariUA",
            )
            with loopback(wrapped, timeout=5) as r1:
                self.assertEqual(r1.status, 200)
                m_body = r1.read().decode("utf-8")
            sub_proxy = [ln.strip() for ln in m_body.splitlines() if ln.strip() and not ln.startswith("#")][0]
            self.assertIn(".m3u8", sub_proxy)

            with loopback(sub_proxy, timeout=5) as r2:
                self.assertEqual(r2.status, 200)
                s_body = r2.read().decode("utf-8")
            seg_proxy = [ln.strip() for ln in s_body.splitlines() if ln.strip() and not ln.startswith("#")][0]
            self.assertIn("/seg.ts?", seg_proxy)

            with loopback(seg_proxy, timeout=5) as r3:
                self.assertEqual(r3.status, 200)
                self.assertEqual(r3.read(), seg_bytes)

            self.assertEqual(
                seen_hdrs[0],
                ("https://c.surrit.com/vid/playlist.m3u8", "https://missav.ws/dm31/en/fc2-ppv-797159",
                 "https://missav.ws", "TestSafariUA"),
            )

            # Bad HMAC signature -> 403 Forbidden.
            tampered = re.sub(r"(&s=)[^&]+", r"\1badsignature000000000000", seg_proxy)
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                loopback(tampered, timeout=5)
            self.assertEqual(ctx.exception.code, 403)
        finally:
            bridge.close()

    def test_web_continue_watching_cover_and_thumb_preload(self):
        from server.relay import home

        stream_url = "https://cdn.example.com/film/playlist.m3u8"
        page_url = "https://www.kubb.tv/play/cover-test"
        poster_url = "https://img.example.com/poster.jpg"

        st, _, raw = self.request("POST", "/tv/api/websites/capture", "carol", {
            "url": stream_url,
            "kind": "hls",
            "title": "Cover Film",
            "thumb": poster_url,
            "referer": page_url,
            "page_url": page_url,
            "duration": 3600,
        })
        self.assertEqual(st, 200)
        cap = json.loads(raw)
        self.assertTrue(cap["ok"], cap)

        st, _, raw = self.request("POST", "/tv/api/library/web-items", "carol", {
            "url": stream_url,
            "title": "Cover Film",
            "channel": "movie",
            "thumb": cap["thumb"],
            "referer": page_url,
            "page_url": page_url,
            "stream_kind": "hls",
            "duration": 3600,
        })
        self.assertEqual(st, 200)

        if self.relay.pc_progress is None:
            self.relay.pc_progress = home.PcProgress(Path(self.data.name) / "pc-progress.json")
        self.relay.pc_progress.put(self.alice, f"v:web:{stream_url}", {
            "channel": "cast",
            "bvid": stream_url,
            "item": stream_url,
            "site": "web",
            "title": "Cover Film",
            "name": "我的投屏",
            "position": 120.0,
            "duration": 3600.0,
        })

        # Simulate server restart by clearing in-memory thumb and hint caches.
        if hasattr(self.relay, "_web_thumbs"):
            delattr(self.relay, "_web_thumbs")
        if hasattr(self.relay, "_web_hints"):
            delattr(self.relay, "_web_hints")
        if hasattr(self.relay, "_home_cache"):
            self.relay._home_cache.clear()

        caller = web.Caller(user=self.alice, role="user", name="Alice")
        payload = home.home(self.relay, caller)
        cont = [r for r in payload["continue"] if r["id"] == f"pc:v:web:{stream_url}"]
        self.assertEqual(len(cont), 1)
        self.assertTrue(cont[0]["art"]["url"].startswith("api/websites/thumb?u="), cont[0]["art"])
        self.assertIsNotNone(websites.thumbs_of(self.relay).page_of(poster_url))

        saved_rows = dict(self.relay.pc_progress.rows(self.alice))
        self.assertEqual(saved_rows[f"v:web:{stream_url}"].get("cover"), poster_url)


if __name__ == "__main__":
    unittest.main()
