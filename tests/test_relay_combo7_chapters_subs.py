"""Tests for RooTV Combo 7 backend:
#1  Library chapter extraction (parse_chapters_json, Library.chapters, GET /api/library/chapters/<id>)
#2  Online subtitle search & fetch (server/relay/subsearch.py)
"""

from __future__ import annotations

import io
import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
import urllib.parse
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from server.relay import library, subsearch  # noqa: E402
from server.relay.tenants import Caller  # noqa: E402


class FakeRelay:
    def __init__(self, state_dir: Path, lib: library.Library | None = None, *,
                 selfhost: bool = True, accounts: bool = True):
        self.library = lib
        self.selfhost = object() if selfhost else None
        self.accounts = SimpleNamespace(path=str(state_dir / "accounts.db")) if accounts else None
        self.selfhost_data = None
        self.ffmpeg = "/usr/bin/ffmpeg"
        self.key = "k" * 32
        self.manage_port = 18310
        self.logs: list[str] = []

    def log(self, msg: str):
        self.logs.append(msg)


class FakeHandler:
    def __init__(self, path: str, caller: Caller | None, body: bytes = b"", peer: str = "127.0.0.1"):
        self.path = path
        self._caller_obj = caller
        self.headers = {"Content-Length": str(len(body))} if body else {}
        self.rfile = io.BytesIO(body)
        self.client_address = (peer, 54321)
        self.close_connection = False
        self._read_body = False
        self.status: int | None = None
        self.body: bytes = b""
        self.content_type: str = ""
        self.resp_headers: dict[str, str] = {}

    def _caller(self):
        return self._caller_obj

    def _ip(self) -> str:
        return self.client_address[0]

    def _query(self) -> dict[str, str]:
        qs = urllib.parse.urlsplit(self.path).query
        return {k: v[-1] for k, v in urllib.parse.parse_qs(qs, keep_blank_values=True).items()}

    def _send(self, code: int, body: bytes, content_type: str, headers: dict | None = None):
        self.status = code
        self.body = body
        self.content_type = content_type
        self.resp_headers = dict(headers or {})

    def _json(self, data: dict, code: int = 200, headers: dict | None = None):
        raw = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self._send(code, raw, "application/json; charset=utf-8", headers)

    def _not_found(self):
        self._send(404, b"not found", "text/plain; charset=utf-8")

    def json_body(self) -> dict:
        return json.loads(self.body.decode("utf-8"))


def _make_admin(uid: int = 1) -> Caller:
    return Caller(user=uid, role="admin")


def _make_member(uid: int = 2) -> Caller:
    return Caller(user=uid, role="user")


def _make_guest() -> Caller:
    return Caller(user=None, role="guest", device="dev1")


def _setup_lib(tmp_dir: Path):
    logs: list[str] = []
    lib = library.Library(tmp_dir, log=logs.append, clock=lambda: 1700000000.0, background=False)
    lib.pace = False
    lib.wire("/usr/bin/ffmpeg", "k" * 32, lambda: 18310)
    return lib, logs


def _add_local_item(lib: library.Library, src_dir: Path, rel: str, content: bytes = b"x" * 1000,
                    src_id: str = "aaaaaaaa", src_name: str = "本机") -> dict:
    full = src_dir / rel
    full.parent.mkdir(parents=True, exist_ok=True)
    full.write_bytes(content)
    sources = lib._load_sources()
    if not any(s["id"] == src_id for s in sources):
        sources.append({"id": src_id, "kind": "local", "name": src_name, "path": str(src_dir)})
        lib._save_sources(sources)
    iid = library.item_id(src_id, rel)
    st = full.stat()
    row = {
        "id": iid,
        "source": src_id,
        "path": rel,
        "title": full.stem,
        "year": 2024,
        "kind": "movie",
        "show": "",
        "season": None,
        "episode": None,
        "alt": "",
        "plot": "",
        "size": st.st_size,
        "mtime": int(st.st_mtime),
        "ext": full.suffix.casefold(),
        "playable": True,
        "poster": "",
        "subs": [],
        "pv": library.PARSE_VERSION,
        "added": 1000,
    }
    lib._items[iid] = row
    lib._save_index()
    return row


def _add_dav_item(lib: library.Library, rel: str, size: int = 5000, src_id: str = "bbbbbbbb") -> dict:
    sources = lib._load_sources()
    if not any(s["id"] == src_id for s in sources):
        sources.append({"id": src_id, "kind": "webdav", "name": "网盘",
                        "url": "http://127.0.0.1:9999/dav", "user": "u", "password": "secret"})
        lib._save_sources(sources)
    iid = library.item_id(src_id, rel)
    row = {
        "id": iid,
        "source": src_id,
        "path": rel,
        "title": Path(rel).stem,
        "year": 2024,
        "kind": "movie",
        "show": "",
        "season": None,
        "episode": None,
        "alt": "",
        "plot": "",
        "size": size,
        "mtime": 1700000000,
        "ext": Path(rel).suffix.casefold(),
        "playable": True,
        "poster": "",
        "subs": [],
        "pv": library.PARSE_VERSION,
        "added": 1000,
    }
    lib._items[iid] = row
    lib._save_index()
    return row


def _make_zip(entries: list[tuple[str, bytes, int | None]]) -> bytes:
    """entries: [(arcname, data, external_attr_or_None)]"""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, data, ext_attr in entries:
            info = zipfile.ZipInfo(name)
            if ext_attr is not None:
                info.external_attr = ext_attr
            zf.writestr(info, data)
    return buf.getvalue()


class ChaptersTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.media_dir = self.root / "videos"
        self.lib, self.logs = _setup_lib(self.root / "data")
        self.relay = FakeRelay(self.root / "data", lib=self.lib)
        self.local_item = _add_local_item(self.lib, self.media_dir, "Film (2024).mkv")
        self.dav_item = _add_dav_item(self.lib, "Cloud/Film (2024).mkv")

    def tearDown(self):
        self.tmp.cleanup()

    def test_parse_chapters_json(self):
        payload = {
            "chapters": [
                {"start_time": "120.4567", "end_time": "240.0", "tags": {"title": "  " + "A" * 150}},
                {"start_time": "0.0", "end_time": "120.4567", "tags": {"title": ""}},
                {"start_time": "300", "end_time": "300", "tags": {"title": "zero"}},
                {"start_time": "310", "end_time": "290", "tags": {"title": "backwards"}},
                {"start_time": "-5", "end_time": "10", "tags": {"title": "negative"}},
                {"start_time": "nan", "end_time": "10", "tags": {"title": "nan"}},
                {"start_time": "10", "end_time": "inf", "tags": {"title": "inf"}},
                {"start_time": "bad", "end_time": "10"},
                "not-a-dict",
            ]
        }
        chapters = library.parse_chapters_json(json.dumps(payload).encode("utf-8"))
        self.assertEqual(len(chapters), 2)
        self.assertEqual(chapters[0], {"title": "第 1 章", "start": 0.0, "end": 120.457})
        self.assertEqual(chapters[1]["title"], "A" * 120)
        self.assertEqual(chapters[1]["start"], 120.457)
        self.assertEqual(chapters[1]["end"], 240.0)

        # Invalid JSON / wrong schema
        self.assertEqual(library.parse_chapters_json(b"{bad"), [])
        self.assertEqual(library.parse_chapters_json("{}"), [])
        self.assertEqual(library.parse_chapters_json('{"chapters": "nope"}'), [])

        # Capped at 200
        many = {
            "chapters": [
                {"start_time": str(i * 10), "end_time": str(i * 10 + 9), "tags": {}}
                for i in range(250)
            ]
        }
        capped = library.parse_chapters_json(json.dumps(many))
        self.assertEqual(len(capped), 200)
        self.assertEqual(capped[0]["title"], "第 1 章")
        self.assertEqual(capped[199]["title"], "第 200 章")

    def test_chapters_local_cache_and_invalidation(self):
        iid = self.local_item["id"]
        sample_out = json.dumps({
            "chapters": [
                {"start_time": "0.0", "end_time": "90.0", "tags": {"title": "Opening"}},
                {"start_time": "90.0", "end_time": "180.0", "tags": {"title": "Act 1"}},
            ]
        }).encode("utf-8")
        calls: list[list[str]] = []

        def fake_run(args, **kwargs):
            calls.append(args)
            self.assertEqual(kwargs.get("timeout"), 8.0)
            return mock.Mock(returncode=0, stdout=sample_out, stderr=b"")

        with mock.patch.object(library, "_ffprobe_of", return_value="/usr/bin/ffprobe"), \
             mock.patch.object(library.subprocess, "run", side_effect=fake_run):
            h1 = FakeHandler(f"/api/library/chapters/{iid}", _make_member())
            self.assertTrue(library.get(h1, self.relay, _make_member(), f"/api/library/chapters/{iid}"))
            self.assertEqual(h1.status, 200)
            data1 = h1.json_body()
            self.assertTrue(data1["ok"])
            self.assertEqual(data1["id"], iid)
            self.assertEqual(len(data1["chapters"]), 2)
            self.assertEqual(data1["chapters"][0]["title"], "Opening")
            self.assertEqual(len(calls), 1)
            self.assertEqual(calls[0][:6], ["/usr/bin/ffprobe", "-v", "error", "-print_format", "json", "-show_chapters"])
            self.assertTrue(calls[0][6].endswith("Film (2024).mkv"))

            # Cache hit
            res2 = self.lib.chapters(iid)
            self.assertEqual(len(calls), 1)
            self.assertEqual(res2[0]["title"], "Opening")

            # Mutating returned copy does not corrupt cache
            res2[0]["title"] = "MUTATED"
            self.assertEqual(self.lib.chapters(iid)[0]["title"], "Opening")

            # Cache invalidation on mtime change
            self.lib._items[iid]["mtime"] += 1
            self.lib.chapters(iid)
            self.assertEqual(len(calls), 2)

            # Unknown id
            self.assertEqual(self.lib.chapters("0123456789abcdef"), [])
            self.assertEqual(len(calls), 2)

    def test_chapters_dav_and_errors_do_not_leak(self):
        iid = self.dav_item["id"]
        calls: list[list[str]] = []

        def fake_run_ok(args, **kwargs):
            calls.append(args)
            return mock.Mock(returncode=0, stdout=b'{"chapters":[]}', stderr=b"")

        with mock.patch.object(library, "_ffprobe_of", return_value="/usr/bin/ffprobe"), \
             mock.patch.object(library.subprocess, "run", side_effect=fake_run_ok):
            self.assertEqual(self.lib.chapters(iid), [])
            self.assertIn("/api/library/raw/", calls[0][-1])

        # Timeout & missing ffprobe handled cleanly, nothing logged
        self.lib._chapters.clear()
        with mock.patch.object(library, "_ffprobe_of", return_value=None):
            self.assertEqual(self.lib.chapters(iid), [])

        with mock.patch.object(library, "_ffprobe_of", return_value="/usr/bin/ffprobe"), \
             mock.patch.object(library.subprocess, "run", side_effect=subprocess.TimeoutExpired("ffprobe", 8.0)):
            self.assertEqual(self.lib.chapters(iid), [])

        joined = "\n".join(self.logs)
        self.assertNotIn("raw/", joined)
        self.assertNotIn("?t=", joined)
        self.assertNotIn(str(self.media_dir), joined)

    def test_chapters_auth_guest_cloud_unauth(self):
        iid = self.local_item["id"]
        path = f"/api/library/chapters/{iid}"
        for caller in (None, _make_guest()):
            h = FakeHandler(path, caller)
            self.assertTrue(library.get(h, self.relay, caller, path))
            self.assertEqual(h.status, 404)

        cloud_relay = FakeRelay(self.root / "data", lib=None, selfhost=False, accounts=False)
        h = FakeHandler(path, _make_member())
        self.assertTrue(library.get(h, cloud_relay, _make_member(), path))
        self.assertEqual(h.status, 404)


class SubtitleHelpersTests(unittest.TestCase):
    def test_decode_subtitle_bytes(self):
        self.assertEqual(subsearch.decode_subtitle_bytes("\ufeff你好世界".encode("utf-8")), "你好世界")
        self.assertEqual(subsearch.decode_subtitle_bytes(b"\xff\xfe" + "中文UTF16LE".encode("utf-16-le")), "中文UTF16LE")
        self.assertEqual(subsearch.decode_subtitle_bytes(b"\xfe\xff" + "中文UTF16BE".encode("utf-16-be")), "中文UTF16BE")
        self.assertEqual(subsearch.decode_subtitle_bytes("纯UTF-8字幕".encode("utf-8")), "纯UTF-8字幕")
        self.assertEqual(subsearch.decode_subtitle_bytes("简体中文字幕".encode("gb18030")), "简体中文字幕")

    def test_normalize_to_vtt_srt_ass_vtt(self):
        srt = "1\r\n00:00:01,250 --> 00:00:04,500\r\nHello, world!\r\n\r\n2\r\n00:00:05,000 --> 00:00:07,000\r\n你好\r\n"
        vtt = subsearch.normalize_to_vtt(srt.encode("utf-8"), "test.srt")
        self.assertTrue(vtt.startswith("WEBVTT\n\n"))
        self.assertIn("00:00:01.250 --> 00:00:04.500", vtt)
        self.assertIn("00:00:05.000 --> 00:00:07.000", vtt)
        self.assertNotIn("\r", vtt)

        ass = (
            "[Script Info]\r\n"
            "Title: Demo\r\n"
            "[Events]\r\n"
            "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\r\n"
            "Dialogue: 0,0:00:10.50,0:00:13.25,Default,,0,0,0,,{\\an8\\pos(100,50)}Second\\Ncue, here\\h!\r\n"
            "Dialogue: 0,0:00:02.00,0:00:05.00,Default,,0,0,0,,{\\i1}First\\nline{\\i0}\r\n"
            "Dialogue: 0,0:00:06.00,0:00:07.00,Default,,0,0,0,,{\\p1}m 0 0 l 100 0{\\p0}\r\n"
            "Dialogue: 0,0:00:08.00,0:00:08.00,Default,,0,0,0,,Zero dur\r\n"
        )
        ass_vtt = subsearch.normalize_to_vtt(ass.encode("gb18030"), "demo.ass")
        self.assertTrue(ass_vtt.startswith("WEBVTT\n\n"))
        idx_first = ass_vtt.find("First\nline")
        idx_second = ass_vtt.find("Second\ncue, here !")
        self.assertGreater(idx_first, 0)
        self.assertGreater(idx_second, idx_first)
        self.assertIn("00:00:02.000 --> 00:00:05.000", ass_vtt)
        self.assertIn("00:00:10.500 --> 00:00:13.250", ass_vtt)
        self.assertNotIn("\\an8", ass_vtt)
        self.assertNotIn("m 0 0", ass_vtt)
        self.assertNotIn("Zero dur", ass_vtt)

        existing_vtt = "WEBVTT\r\n\r\n00:00:01.000 --> 00:00:02.000\r\nAlready VTT\r\n"
        out_vtt = subsearch.normalize_to_vtt(existing_vtt.encode("utf-8"), "ok.vtt")
        self.assertTrue(out_vtt.startswith("WEBVTT\n\n"))
        self.assertEqual(out_vtt.count("WEBVTT"), 1)
        self.assertIn("Already VTT", out_vtt)

    def test_extract_subtitle_from_zip(self):
        # Normal zip skips __MACOSX and ._ files and picks .srt
        raw = _make_zip([
            ("__MACOSX/._movie.srt", b"junk", None),
            ("subs/._movie.srt", b"junk", None),
            ("subs/readme.txt", b"readme", None),
            ("subs/movie.chs.srt", "1\n00:00:01,000 --> 00:00:02,000\n你好\n".encode("utf-8"), None),
        ])
        got = subsearch.extract_subtitle_from_zip(raw)
        self.assertIsNotNone(got)
        self.assertEqual(got[0], "movie.chs.srt")
        self.assertIn("你好".encode("utf-8"), got[1])

        # Zip-slip / absolute / backslash traversal / symlink rejected
        bad_zip = _make_zip([
            ("../evil.srt", b"bad", None),
            ("/etc/passwd.srt", b"bad", None),
            ("a\\..\\b.srt", b"bad", None),
            ("C:/win/sub.srt", b"bad", None),
            ("sym.srt", b"target", (0o120777 << 16)),
        ])
        self.assertIsNone(subsearch.extract_subtitle_from_zip(bad_zip))

        # Oversize rejected (both declared and via max_bytes)
        big_data = b"A" * 500
        big_zip = _make_zip([("big.srt", big_data, None)])
        self.assertIsNone(subsearch.extract_subtitle_from_zip(big_zip, max_bytes=200))
        self.assertIsNotNone(subsearch.extract_subtitle_from_zip(big_zip, max_bytes=1000))

        # Corrupted zip
        self.assertIsNone(subsearch.extract_subtitle_from_zip(b"not a zip"))

    def test_ssrf_guard(self):
        self.assertTrue(subsearch._is_safe_download_url("https://dl.opensubtitles.com/file.srt"))
        self.assertTrue(subsearch._is_safe_download_url("https://cdn.assrt.net/sub/123.zip"))
        for bad in (
            "http://dl.opensubtitles.com/file.srt",
            "ftp://dl.opensubtitles.com/file.srt",
            "https://user:pass@dl.opensubtitles.com/file.srt",
            "https://127.0.0.1/sub.srt",
            "https://[::1]/sub.srt",
            "https://[::ffff:127.0.0.1]/sub.srt",
            "https://169.254.169.254/latest/meta-data/",
            "https://192.168.1.1/sub.srt",
            "https://10.0.0.5/sub.srt",
            "https://172.16.0.10/sub.srt",
            "https://0.0.0.0/sub.srt",
            "https://224.0.0.1/sub.srt",
            "https://localhost/sub.srt",
            "https://foo.local/sub.srt",
            "https://metadata.google.internal/sub.srt",
            "https://[fe80::1%25eth0]/sub.srt",
            "",
        ):
            self.assertFalse(subsearch._is_safe_download_url(bad), f"Should reject: {bad}")
        self.assertTrue(subsearch._is_blocked_ip("fe80::1%eth0"))
        self.assertTrue(subsearch._is_blocked_ip("100.64.0.1"))  # CGNAT: not is_global
        self.assertFalse(subsearch._is_blocked_ip("93.184.216.34"))

        # Both _default_fetch_json and _default_download_bytes must check DNS even with proxy configured.
        with mock.patch.object(subsearch.library, "_proxy", return_value="http://127.0.0.1:7890"), \
             mock.patch.object(subsearch, "_host_resolves_public", return_value=False) as mock_check:
            with self.assertRaises(ValueError):
                subsearch._default_download_bytes(object(), "https://dl.opensubtitles.com/file.srt")
            with self.assertRaises(ValueError):
                subsearch._default_fetch_json(object(), "GET", "https://api.opensubtitles.com/api/v1/subtitles", {})
            self.assertGreaterEqual(mock_check.call_count, 2)

    def test_fake_ip_under_proxy_and_redirect_socket_close_and_ip_pinning(self):
        import email.message
        import socket
        import urllib.error

        def _addrinfo(ip: str):
            fam = socket.AF_INET6 if ":" in ip else socket.AF_INET
            return [(fam, socket.SOCK_STREAM, 0, "", (ip, 443))]

        # Fake-IP 198.18.0.0/15 allowed ONLY for domain names when allow_fake_ip=True
        for fake_ip in ("198.18.0.42", "198.19.255.200"):
            with mock.patch.object(subsearch.socket, "getaddrinfo", return_value=_addrinfo(fake_ip)):
                self.assertFalse(subsearch._host_resolves_public("https://api.opensubtitles.com/api/v1/subtitles"))
                self.assertTrue(
                    subsearch._host_resolves_public(
                        "https://api.opensubtitles.com/api/v1/subtitles",
                        allow_fake_ip=True,
                    )
                )
            # Literal Fake-IP URL is NEVER allowed, even with allow_fake_ip=True
            self.assertFalse(subsearch._is_safe_download_url(f"https://{fake_ip}/sub.srt"))
            self.assertFalse(subsearch._host_resolves_public(f"https://{fake_ip}/sub.srt", allow_fake_ip=True))

        # Private / loopback / link-local / CGNAT / IPv6 non-global remain strictly blocked even with allow_fake_ip=True
        for blocked_ip in (
            "10.0.0.5",
            "172.16.0.1",
            "192.168.1.1",
            "127.0.0.1",
            "169.254.169.254",
            "100.64.0.1",
            "::1",
            "fe80::1",
            "::ffff:127.0.0.1",
            "::ffff:198.18.0.42",
        ):
            with mock.patch.object(subsearch.socket, "getaddrinfo", return_value=_addrinfo(blocked_ip)):
                self.assertFalse(
                    subsearch._host_resolves_public("https://api.opensubtitles.com/api/v1/subtitles", allow_fake_ip=True),
                    f"Must block {blocked_ip} even under allow_fake_ip=True",
                )

        # Redirect HTTPError closes underlying fp in BOTH _default_fetch_json and _default_download_bytes,
        # and direct mode resolves DNS once per hop and pins IPs via _PinnedHTTPSHandler.
        closed_fps: list[str] = []

        class _TrackFP(io.BytesIO):
            def __init__(self, tag: str):
                super().__init__(b"")
                self.tag = tag

            def close(self):
                closed_fps.append(self.tag)
                super().close()

        class _FakeResp(io.BytesIO):
            def __enter__(self):
                return self

            def __exit__(self, *args):
                self.close()

        pinned_seen: list[tuple[str, ...]] = []

        def _fake_build_opener(proxy: str, pinned_ips=()):
            pinned_seen.append(tuple(pinned_ips))

            class _Opener:
                def open(self, req, timeout=None):
                    if "step1.example.com" in req.full_url:
                        hdrs = email.message.Message()
                        hdrs["Location"] = "https://step2.example.com/final"
                        fp = _TrackFP(f"redir:{req.full_url}")
                        raise urllib.error.HTTPError(req.full_url, 302, "Found", hdrs, fp)
                    return _FakeResp(b'{"ok": true}')

            return _Opener()

        dns_calls: list[str] = []

        def _fake_getaddrinfo(host, port, type=0):
            dns_calls.append(host)
            ip = "93.184.216.34" if host == "step1.example.com" else "93.184.216.35"
            return _addrinfo(ip)

        with mock.patch.object(subsearch.library, "_proxy", return_value=""), \
             mock.patch.object(subsearch.socket, "getaddrinfo", side_effect=_fake_getaddrinfo), \
             mock.patch.object(subsearch, "_build_opener", side_effect=_fake_build_opener):
            out_json = subsearch._default_fetch_json(object(), "GET", "https://step1.example.com/start", {})
            self.assertEqual(out_json, {"ok": True})
            out_bytes = subsearch._default_download_bytes(object(), "https://step1.example.com/start")
            self.assertEqual(out_bytes, b'{"ok": true}')

        self.assertEqual(len(closed_fps), 2, "Both redirect HTTPErrors must close their underlying socket fp")
        # Direct mode resolves DNS exactly once per hop (2 hops * 2 calls = 4) and pins each hop's IP
        self.assertEqual(dns_calls, ["step1.example.com", "step2.example.com", "step1.example.com", "step2.example.com"])
        self.assertEqual(
            pinned_seen,
            [("93.184.216.34",), ("93.184.216.35",), ("93.184.216.34",), ("93.184.216.35",)],
        )


class SubSearchRoutesTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.state_dir = Path(self.tmp.name)
        self.relay = FakeRelay(self.state_dir)
        self.svc = subsearch.attach(self.relay)
        self.assertIsNotNone(self.svc)

    def tearDown(self):
        self.tmp.cleanup()

    def test_attach_returns_none_for_cloud(self):
        cloud1 = FakeRelay(self.state_dir, selfhost=False, accounts=True)
        cloud2 = FakeRelay(self.state_dir, selfhost=True, accounts=False)
        self.assertIsNone(subsearch.attach(cloud1))
        self.assertIsNone(subsearch.attach(cloud2))

    def test_guest_cloud_unauth_return_404(self):
        for caller in (None, _make_guest()):
            h1 = FakeHandler("/api/subtitles/config", caller)
            self.assertTrue(subsearch.get(h1, self.relay, "/api/subtitles/config"))
            self.assertEqual(h1.status, 404)

            h2 = FakeHandler("/api/subtitles/search?q=test", caller)
            self.assertTrue(subsearch.get(h2, self.relay, "/api/subtitles/search"))
            self.assertEqual(h2.status, 404)

            h3 = FakeHandler("/api/admin/subtitles/config", caller, b'{"opensubtitles_key":"abc"}')
            self.assertTrue(subsearch.post(h3, self.relay, "/api/admin/subtitles/config"))
            self.assertEqual(h3.status, 404)
            self.assertTrue(h3._read_body)

            h4 = FakeHandler("/api/subtitles/fetch", caller, b'{"provider":"opensubtitles","file_id":"1"}')
            self.assertTrue(subsearch.post(h4, self.relay, "/api/subtitles/fetch"))
            self.assertEqual(h4.status, 404)
            self.assertTrue(h4._read_body)

        cloud_relay = FakeRelay(self.state_dir, selfhost=False, accounts=False)
        h = FakeHandler("/api/subtitles/config", _make_member())
        self.assertTrue(subsearch.get(h, cloud_relay, "/api/subtitles/config"))
        self.assertEqual(h.status, 404)

    def test_secret_storage_permissions_non_admin_403_and_never_echoed(self):
        # Non-admin POST -> 403
        h_deny = FakeHandler("/api/admin/subtitles/config", _make_member(),
                             json.dumps({"opensubtitles_key": "OS_SECRET_123"}).encode("utf-8"))
        self.assertTrue(subsearch.post(h_deny, self.relay, "/api/admin/subtitles/config"))
        self.assertEqual(h_deny.status, 403)
        self.assertTrue(h_deny._read_body)

        # Admin POST -> 200 and 0600 file in 0700 dir
        os_secret = "OS_SUPER_SECRET_XYZ"
        assrt_secret = "ASSRT_SUPER_SECRET_999"
        h_set = FakeHandler(
            "/api/admin/subtitles/config",
            _make_admin(),
            json.dumps({"opensubtitles_key": os_secret, "assrt_key": assrt_secret}).encode("utf-8"),
        )
        self.assertTrue(subsearch.post(h_set, self.relay, "/api/admin/subtitles/config"))
        self.assertEqual(h_set.status, 200)
        set_text = h_set.body.decode("utf-8")
        self.assertNotIn(os_secret, set_text)
        self.assertNotIn(assrt_secret, set_text)
        self.assertEqual(h_set.json_body(), {"ok": True, "opensubtitles_set": True, "assrt_set": True})

        sec_dir = self.state_dir / "secrets"
        self.assertEqual(stat.S_IMODE(sec_dir.stat().st_mode), 0o700)
        os_file = sec_dir / "opensubtitles-key"
        assrt_file = sec_dir / "assrt-key"
        self.assertEqual(stat.S_IMODE(os_file.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(assrt_file.stat().st_mode), 0o600)
        self.assertEqual(os_file.read_text(encoding="utf-8"), os_secret)
        self.assertEqual(assrt_file.read_text(encoding="utf-8"), assrt_secret)

        # GET config never echoes secrets
        h_cfg_user = FakeHandler("/api/subtitles/config", _make_member())
        subsearch.get(h_cfg_user, self.relay, "/api/subtitles/config")
        self.assertEqual(h_cfg_user.json_body(), {
            "ok": True, "opensubtitles_set": True, "assrt_set": True, "admin": False
        })
        self.assertNotIn(os_secret, h_cfg_user.body.decode("utf-8"))
        self.assertNotIn(assrt_secret, h_cfg_user.body.decode("utf-8"))

        # Clear key with ""
        h_clr = FakeHandler("/api/admin/subtitles/config", _make_admin(), b'{"assrt_key":""}')
        subsearch.post(h_clr, self.relay, "/api/admin/subtitles/config")
        self.assertEqual(h_clr.json_body(), {"ok": True, "opensubtitles_set": True, "assrt_set": False})
        self.assertFalse(assrt_file.exists())

    def test_search_unconfigured_hint(self):
        h = FakeHandler("/api/subtitles/search?q=Dune", _make_member())
        self.assertTrue(subsearch.get(h, self.relay, "/api/subtitles/search"))
        self.assertEqual(h.status, 200)
        ans = h.json_body()
        self.assertTrue(ans["ok"])
        self.assertFalse(ans["configured"])
        self.assertEqual(ans["items"], [])
        self.assertIn("OpenSubtitles", ans["hint"])

    def test_mock_opensubtitles_and_assrt_search_and_fetch(self):
        # Configure both keys
        h_set = FakeHandler(
            "/api/admin/subtitles/config",
            _make_admin(),
            json.dumps({"opensubtitles_key": "OS_KEY_ABC", "assrt_key": "ASSRT_TOKEN_XYZ"}).encode("utf-8"),
        )
        subsearch.post(h_set, self.relay, "/api/admin/subtitles/config")

        fetch_calls: list[tuple[str, str, dict, bytes | None]] = []

        def fake_fetch(method: str, url: str, headers: dict, body: bytes | None):
            fetch_calls.append((method, url, headers, body))
            if "api.opensubtitles.com/api/v1/subtitles" in url:
                self.assertEqual(headers.get("Api-Key"), "OS_KEY_ABC")
                self.assertEqual(headers.get("User-Agent"), "RooTV v0.4")
                return {
                    "data": [{
                        "attributes": {
                            "language": "zh-cn",
                            "release": "Dune.2021.1080p",
                            "download_count": 420,
                            "files": [{"file_id": 12345, "file_name": "Dune.zh.srt"}],
                        }
                    }]
                }
            if "api.assrt.net/v1/sub/search" in url:
                self.assertIn("token=ASSRT_TOKEN_XYZ", url)
                return {
                    "sub": {
                        "subs": [{
                            "id": 98765,
                            "native_name": "沙丘 简英双语",
                            "lang": {"desc": "中英"},
                            "subtype": "ASS",
                            "vote_score": 99,
                        }]
                    }
                }
            if "api.opensubtitles.com/api/v1/download" in url:
                assert method == "POST"
                req_json = json.loads((body or b"{}").decode("utf-8"))
                if req_json["file_id"] == 99999:
                    return {"link": "http://127.0.0.1/ssrf.srt", "file_name": "evil.srt"}
                return {"link": "https://cdn.opensubtitles.com/dl/dune.srt", "file_name": "Dune.zh.srt"}
            if "api.assrt.net/v1/sub/detail" in url:
                return {
                    "sub": {
                        "subs": [{
                            "id": 98765,
                            "filename": "dune_pack.zip",
                            "url": "https://file0.assrt.net/download/dune_pack.zip",
                        }]
                    }
                }
            raise AssertionError(f"Unexpected URL: {url}")

        srt_bytes = "1\r\n00:00:01,000 --> 00:00:03,500\r\n沙丘世界\r\n".encode("utf-8")
        ass_bytes = (
            "[Events]\r\n"
            "Format: Start, End, Text\r\n"
            "Dialogue: 0:00:02.00,0:00:04.50,{\\b1}射手字幕\\N双语\r\n"
        ).encode("gb18030")
        zip_bytes = _make_zip([
            ("__MACOSX/._bad.ass", b"junk", None),
            ("Dune.chs.ass", ass_bytes, None),
        ])

        def fake_download(url: str) -> bytes:
            if url == "https://cdn.opensubtitles.com/dl/dune.srt":
                return srt_bytes
            if url == "https://file0.assrt.net/download/dune_pack.zip":
                return zip_bytes
            raise AssertionError(f"Unexpected download URL: {url}")

        self.svc.fetch_fn = fake_fetch
        self.svc.download_fn = fake_download

        # Search
        h_s = FakeHandler("/api/subtitles/search?q=Dune&lang=zh,en", _make_member())
        subsearch.get(h_s, self.relay, "/api/subtitles/search")
        self.assertEqual(h_s.status, 200)
        s_ans = h_s.json_body()
        self.assertTrue(s_ans["ok"])
        self.assertTrue(s_ans["configured"])
        self.assertEqual(s_ans["notes"], [])
        self.assertEqual(len(s_ans["items"]), 2)
        self.assertEqual(s_ans["items"][0]["provider"], "opensubtitles")
        self.assertEqual(s_ans["items"][0]["file_id"], "12345")
        self.assertEqual(s_ans["items"][1]["provider"], "assrt")
        self.assertEqual(s_ans["items"][1]["file_id"], "98765")

        # Fetch OpenSubtitles
        h_os = FakeHandler("/api/subtitles/fetch", _make_member(),
                           b'{"provider":"opensubtitles","file_id":"12345"}')
        subsearch.post(h_os, self.relay, "/api/subtitles/fetch")
        self.assertEqual(h_os.status, 200)
        os_ans = h_os.json_body()
        self.assertTrue(os_ans["ok"])
        self.assertEqual(os_ans["name"], "Dune.zh.srt")
        self.assertTrue(os_ans["vtt"].startswith("WEBVTT\n\n"))
        self.assertIn("00:00:01.000 --> 00:00:03.500", os_ans["vtt"])
        self.assertIn("沙丘世界", os_ans["vtt"])

        # Fetch SSRF link rejected
        h_ssrf = FakeHandler("/api/subtitles/fetch", _make_member(),
                             b'{"provider":"opensubtitles","file_id":"99999"}')
        subsearch.post(h_ssrf, self.relay, "/api/subtitles/fetch")
        self.assertEqual(h_ssrf.status, 400)
        self.assertFalse(h_ssrf.json_body()["ok"])

        # Fetch Assrt zip -> extracted ASS (gb18030) -> VTT
        h_as = FakeHandler("/api/subtitles/fetch", _make_member(),
                           b'{"provider":"assrt","file_id":"98765"}')
        subsearch.post(h_as, self.relay, "/api/subtitles/fetch")
        self.assertEqual(h_as.status, 200)
        as_ans = h_as.json_body()
        self.assertTrue(as_ans["ok"])
        self.assertEqual(as_ans["name"], "Dune.chs.ass")
        self.assertTrue(as_ans["vtt"].startswith("WEBVTT\n\n"))
        self.assertIn("射手字幕\n双语", as_ans["vtt"])
        self.assertNotIn("\\b1", as_ans["vtt"])

    def test_provider_error_never_leaks_secret(self):
        h_set = FakeHandler("/api/admin/subtitles/config", _make_admin(),
                            b'{"assrt_key":"SECRET_TOKEN_LEAK_CHECK"}')
        subsearch.post(h_set, self.relay, "/api/admin/subtitles/config")

        def boom(method, url, headers, body):
            raise RuntimeError(f"failed url={url}")

        self.svc.fetch_fn = boom
        h_s = FakeHandler("/api/subtitles/search?q=test", _make_member())
        subsearch.get(h_s, self.relay, "/api/subtitles/search")
        self.assertEqual(h_s.status, 200)
        raw = h_s.body.decode("utf-8")
        self.assertNotIn("SECRET_TOKEN_LEAK_CHECK", raw)
        self.assertEqual(len(h_s.json_body()["notes"]), 1)


if __name__ == "__main__":
    unittest.main()
