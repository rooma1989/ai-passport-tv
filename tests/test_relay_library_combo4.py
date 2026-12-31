"""Tests for RooTV Combo 4 backend media enhancements:
#4  Seek thumbnail preview (GET /api/library/preview/<id>?t=<seconds>)
#14 Media technical details (GET /api/library/details/<id>),
    duplicate detection (GET /api/library/duplicates),
    safe trash cleanup (POST /api/admin/library/trash-file)
#15 Custom uploaded poster & backdrop (POST /api/admin/library/artwork,
    POST /api/admin/library/artwork/delete, GET /api/library/custom-art/<name>)
"""

from __future__ import annotations

import base64
import io
import json
import os
import stat
import sys
import tempfile
import threading
import unittest
import urllib.parse
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from server.relay import admin, libmeta, library  # noqa: E402
from server.relay.tenants import Caller  # noqa: E402

# Minimal valid magic-byte payloads
FAKE_JPG = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00" + b"\x00" * 64 + b"\xff\xd9"
FAKE_PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
FAKE_WEBP = b"RIFF\x24\x00\x00\x00WEBP" + b"\x00" * 32


class FakeAccounts:
    def __init__(self):
        self.audits: list[tuple] = []

    def audit(self, *args):
        self.audits.append(args)


class FakeRelay:
    def __init__(self, lib: library.Library, selfhost: bool = True):
        self.library = lib
        self.selfhost = object() if selfhost else None
        self.accounts = FakeAccounts()
        self.ffmpeg = "/usr/bin/ffmpeg"
        self.key = "k" * 32
        self.manage_port = 18310
        self.logs: list[str] = []

    def log(self, msg: str):
        self.logs.append(msg)


class FakeHandler:
    """Minimal HTTP handler stub for calling library.get() and admin.post() directly."""

    def __init__(self, path: str, caller: Caller | None, body: bytes = b"", peer: str = "127.0.0.1"):
        self.path = path
        self._caller_obj = caller
        self.headers = {"Content-Length": str(len(body))} if body else {}
        self.rfile = io.BytesIO(body)
        self.client_address = (peer, 54321)
        self.close_connection = False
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


def _setup_lib(tmp_dir: Path, clock=None):
    logs: list[str] = []
    lib = library.Library(tmp_dir, log=logs.append, clock=clock or (lambda: 1700000000.0), background=False)
    lib.pace = False
    lib.trash_dir = tmp_dir / "fake-trash"
    lib.wire("/usr/bin/ffmpeg", "k" * 32, lambda: 18310)
    return lib, logs


def _add_local_item(lib: library.Library, src_dir: Path, rel: str, content: bytes = b"x" * 1000,
                    src_id: str = "aaaaaaaa", src_name: str = "本机", **extra) -> dict:
    full = src_dir / rel
    full.parent.mkdir(parents=True, exist_ok=True)
    full.write_bytes(content)
    sources = lib._load_sources()
    if not any(s["id"] == src_id for s in sources):
        sources.append({"id": src_id, "kind": "local", "name": src_name, "path": str(src_dir)})
        lib._save_sources(sources)
    iid = library.item_id(src_id, rel)
    parsed = library.parse_name(rel)
    st = full.stat()
    row = {
        "id": iid,
        "source": src_id,
        "path": rel,
        "title": parsed["title"] or full.stem,
        "year": parsed["year"],
        "kind": parsed["kind"],
        "show": parsed["show"],
        "season": parsed["season"],
        "episode": parsed["episode"],
        "alt": parsed["alt"],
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
    row.update(extra)
    lib._items[iid] = row
    lib._save_index()
    return row


def _add_dav_item(lib: library.Library, rel: str, size: int = 5000, src_id: str = "bbbbbbbb",
                  src_name: str = "网盘", **extra) -> dict:
    sources = lib._load_sources()
    if not any(s["id"] == src_id for s in sources):
        sources.append({"id": src_id, "kind": "webdav", "name": src_name,
                        "url": "http://127.0.0.1:9999/dav", "user": "u", "password": "p"})
        lib._save_sources(sources)
    iid = library.item_id(src_id, rel)
    parsed = library.parse_name(rel)
    row = {
        "id": iid,
        "source": src_id,
        "path": rel,
        "title": parsed["title"] or Path(rel).stem,
        "year": parsed["year"],
        "kind": parsed["kind"],
        "show": parsed["show"],
        "season": parsed["season"],
        "episode": parsed["episode"],
        "alt": parsed["alt"],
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
    row.update(extra)
    lib._items[iid] = row
    lib._save_index()
    return row


class SeekPreviewTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.media_dir = self.root / "videos"
        self.lib, self.logs = _setup_lib(self.root / "data")
        self.relay = FakeRelay(self.lib)
        self.item = _add_local_item(
            self.lib, self.media_dir, "Movie (2024).mp4", b"v" * 2048,
            media={"v": library.PROBE_VERSION, "size": 2048, "mtime": 0, "dur": 120.0,
                   "streams": [library._stream_row(0, "video", "h264", width=1920, height=1080)]},
        )
        self.item["media"]["mtime"] = self.item["mtime"]
        self.lib._items[self.item["id"]]["media"] = self.item["media"]

    def tearDown(self):
        self.tmp.cleanup()

    def test_preview_bucket_quantization_and_clamping(self):
        # Unknown or <= 1800 -> step 5
        self.assertEqual(library.preview_bucket(0, 0), 0)
        self.assertEqual(library.preview_bucket(2.4, 0), 0)
        self.assertEqual(library.preview_bucket(2.6, 0), 5)
        self.assertEqual(library.preview_bucket(12.2, 1800), 10)
        self.assertEqual(library.preview_bucket(12.6, 1800), 15)
        # Clamped to max(0, duration - 1)
        self.assertEqual(library.preview_bucket(999, 60), 60)
        self.assertEqual(library.preview_bucket(10, 0.5), 0)
        # 1800 < dur <= 7200 -> step 10
        self.assertEqual(library.preview_bucket(14.9, 3600), 10)
        self.assertEqual(library.preview_bucket(15.1, 3600), 20)
        # > 7200 -> step 15
        self.assertEqual(library.preview_bucket(22, 9000), 15)
        self.assertEqual(library.preview_bucket(23, 9000), 30)
        # Non-finite / negative -> clamped to 0
        self.assertEqual(library.preview_bucket(-5, 3600), 0)
        self.assertEqual(library.preview_bucket(float("nan"), 3600), 0)
        self.assertEqual(library.preview_bucket(float("inf"), 3600), 0)

    def test_preview_auth_and_invalid_t(self):
        iid = self.item["id"]
        for caller in (None, _make_guest()):
            h = FakeHandler(f"/api/library/preview/{iid}?t=10", caller)
            self.assertTrue(library.get(h, self.relay, caller, f"/api/library/preview/{iid}"))
            self.assertEqual(h.status, 404)

        for bad_q in ("", "?t=", "?t=abc", "?t=-1", "?t=nan", "?t=inf"):
            h = FakeHandler(f"/api/library/preview/{iid}{bad_q}", _make_member())
            library.get(h, self.relay, _make_member(), f"/api/library/preview/{iid}")
            self.assertEqual(h.status, 400, bad_q)

        # Unknown id
        h = FakeHandler("/api/library/preview/0123456789abcdef?t=5", _make_member())
        library.get(h, self.relay, _make_member(), "/api/library/preview/0123456789abcdef")
        self.assertEqual(h.status, 404)

    def test_preview_extraction_cache_hit_and_perms(self):
        iid = self.item["id"]
        calls: list[list[str]] = []

        def fake_run(args, **kwargs):
            calls.append(args)
            self.assertEqual(kwargs.get("timeout"), 8.0)
            self.assertTrue(kwargs.get("capture_output"))
            return mock.Mock(returncode=0, stdout=FAKE_JPG, stderr=b"")

        with mock.patch.object(library.subprocess, "run", side_effect=fake_run):
            h1 = FakeHandler(f"/api/library/preview/{iid}?t=12", _make_member())
            library.get(h1, self.relay, _make_member(), f"/api/library/preview/{iid}")
            self.assertEqual(h1.status, 200)
            self.assertEqual(h1.content_type, "image/jpeg")
            self.assertEqual(h1.body, FAKE_JPG)
            self.assertEqual(h1.resp_headers.get("Cache-Control"), "private, max-age=86400")
            self.assertEqual(len(calls), 1)
            cmd = calls[0]
            self.assertIn("-skip_frame", cmd)
            self.assertIn("nokey", cmd)
            self.assertIn("-noaccurate_seek", cmd)
            self.assertIn("scale=240:-2:flags=bilinear", " ".join(cmd))
            self.assertIn("image2pipe", cmd)

            # Check directory & file permissions
            dir_mode = stat.S_IMODE(self.lib.preview_dir.stat().st_mode)
            self.assertEqual(dir_mode, 0o700)
            expected_file = self.lib.preview_dir / f"{iid}-{self.item['size']}-{self.item['mtime']}-10.jpg"
            self.assertTrue(expected_file.is_file())
            self.assertEqual(stat.S_IMODE(expected_file.stat().st_mode), 0o600)

            # Cache hit for same bucket (t=11 -> bucket 10)
            h2 = FakeHandler(f"/api/library/preview/{iid}?t=11", _make_member())
            library.get(h2, self.relay, _make_member(), f"/api/library/preview/{iid}")
            self.assertEqual(h2.status, 200)
            self.assertEqual(h2.body, FAKE_JPG)
            self.assertEqual(len(calls), 1)

        # Ensure no raw_url/token/path logged
        joined = "\n".join(self.logs)
        self.assertNotIn("libraw", joined)
        self.assertNotIn("?t=", joined)
        self.assertNotIn(str(self.media_dir), joined)

    def test_preview_missing_ffmpeg_and_bad_output(self):
        iid = self.item["id"]
        self.lib.ffmpeg = ""
        h = FakeHandler(f"/api/library/preview/{iid}?t=5", _make_member())
        library.get(h, self.relay, _make_member(), f"/api/library/preview/{iid}")
        self.assertEqual(h.status, 404)
        self.assertEqual(h.resp_headers.get("Cache-Control"), "private, max-age=60")

        self.lib.ffmpeg = "/usr/bin/ffmpeg"
        for bad_out in (b"", b"not-a-jpeg", b"\xff\xd8\xff" + b"\x00" * (1024 * 1024)):
            with mock.patch.object(library.subprocess, "run", return_value=mock.Mock(returncode=0, stdout=bad_out)):
                h = FakeHandler(f"/api/library/preview/{iid}?t=20", _make_member())
                library.get(h, self.relay, _make_member(), f"/api/library/preview/{iid}")
                self.assertEqual(h.status, 404)
                self.assertEqual(h.resp_headers.get("Cache-Control"), "private, max-age=60")

    def test_preview_concurrency_503(self):
        iid = self.item["id"]
        self.assertTrue(self.lib._preview_sem.acquire(blocking=False))
        self.assertTrue(self.lib._preview_sem.acquire(blocking=False))
        try:
            h = FakeHandler(f"/api/library/preview/{iid}?t=30", _make_member())
            library.get(h, self.relay, _make_member(), f"/api/library/preview/{iid}")
            self.assertEqual(h.status, 503)
            self.assertEqual(h.resp_headers.get("Retry-After"), "1")
        finally:
            self.lib._preview_sem.release()
            self.lib._preview_sem.release()


class MediaDetailsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.media_dir = self.root / "videos"
        self.lib, _ = _setup_lib(self.root / "data")
        self.relay = FakeRelay(self.lib)

    def tearDown(self):
        self.tmp.cleanup()

    def test_parse_probe_json_extra_fields(self):
        data = json.dumps({
            "format": {"format_name": "matroska,webm", "duration": "7200.0", "start_time": "0.0", "bit_rate": "12000000"},
            "streams": [
                {
                    "index": 0, "codec_type": "video", "codec_name": "hevc", "profile": "Main 10",
                    "pix_fmt": "yuv420p10le", "width": 3840, "height": 2160,
                    "avg_frame_rate": "24000/1001", "r_frame_rate": "24/1",
                    "bit_rate": "11500000", "bits_per_raw_sample": "10",
                    "color_transfer": "smpte2084", "color_primaries": "bt2020",
                    "side_data_list": [{"side_data_type": "DOVI configuration record"}],
                },
                {
                    "index": 1, "codec_type": "video", "codec_name": "h264",
                    "pix_fmt": "yuv420p", "width": 1920, "height": 1080,
                    "avg_frame_rate": "0/0", "r_frame_rate": "500/1",
                    "color_transfer": "arib-std-b67",
                },
                {
                    "index": 2, "codec_type": "audio", "codec_name": "eac3",
                    "channels": 6, "bit_rate": "640000", "tags": {"language": "eng"},
                },
                {
                    "index": 3, "codec_type": "video", "codec_name": "hevc",
                    "pix_fmt": "yuv420p12le", "width": 1280, "height": 720,
                    "color_transfer": "smpte2084",
                },
            ],
        })
        parsed = library.parse_probe_json(data)
        self.assertEqual(parsed["bitrate"], 12000000)
        v0, v1, a0, v2 = parsed["streams"]
        self.assertEqual(v0["fps"], 23.98)
        self.assertEqual(v0["bitrate"], 11500000)
        self.assertEqual(v0["bit_depth"], 10)
        self.assertEqual(v0["hdr"], "Dolby Vision")
        # 0/0 and absurd 500/1 ignored; container bitrate fallback used
        self.assertNotIn("fps", v1)
        self.assertEqual(v1["bitrate"], 12000000)
        self.assertEqual(v1["bit_depth"], 8)
        self.assertEqual(v1["hdr"], "HLG")
        # Audio bitrate preserved
        self.assertEqual(a0["bitrate"], 640000)
        self.assertEqual(library.audio_tracks(parsed)[0]["bitrate"], 640000)
        # 12-bit HDR10
        self.assertEqual(v2["bit_depth"], 12)
        self.assertEqual(v2["hdr"], "HDR10")

    def test_resolution_labels(self):
        self.assertEqual(library.resolution_label(2160), "4K")
        self.assertEqual(library.resolution_label(1440), "2K")
        self.assertEqual(library.resolution_label(1080), "1080P")
        self.assertEqual(library.resolution_label(720), "720P")
        self.assertEqual(library.resolution_label(480), "480P")
        self.assertEqual(library.resolution_label(0), "")

    def test_details_endpoint_and_estimated_bitrate(self):
        item = _add_local_item(self.lib, self.media_dir, "Test Movie (2025).mkv", b"a" * 10000, subs=["Test Movie (2025).srt"])
        probed = {
            "v": library.PROBE_VERSION, "size": item["size"], "mtime": item["mtime"],
            "dur": 100.0, "start": 0.0, "fmt": "matroska,webm",
            "streams": [
                library._stream_row(0, "video", "hevc", profile="Main 10", pix="yuv420p10le",
                                    width=3840, height=2160, trc="smpte2084", fps=23.98, bit_depth=10, hdr="HDR10"),
                library._stream_row(1, "audio", "aac", channels=2, lang="chi", default=True, bitrate=192000),
            ],
        }
        self.lib._items[item["id"]]["media"] = probed

        # Guest denied
        hg = FakeHandler(f"/api/library/details/{item['id']}", _make_guest())
        library.get(hg, self.relay, _make_guest(), f"/api/library/details/{item['id']}")
        self.assertEqual(hg.status, 404)

        # Member gets estimated bitrate
        hm = FakeHandler(f"/api/library/details/{item['id']}", _make_member())
        library.get(hm, self.relay, _make_member(), f"/api/library/details/{item['id']}")
        self.assertEqual(hm.status, 200)
        d = hm.json_body()
        self.assertTrue(d["ok"])
        self.assertEqual(d["id"], item["id"])
        self.assertEqual(d["source_kind"], "local")
        self.assertEqual(d["bitrate"], int(10000 * 8 / 100.0))
        self.assertTrue(d["bitrate_estimated"])
        self.assertEqual(d["video"]["resolution"], "4K")
        self.assertEqual(d["video"]["fps"], 23.98)
        self.assertEqual(d["video"]["bit_depth"], 10)
        self.assertEqual(d["video"]["hdr"], "HDR10")
        self.assertEqual(d["audios"][0]["bitrate"], 192000)
        self.assertEqual(len(d["subtitles"]), 1)

        # Explicit container bitrate -> bitrate_estimated False
        item2 = _add_local_item(self.lib, self.media_dir, "Exact (2025).mp4", b"b" * 5000)
        with mock.patch.object(self.lib, "probe", return_value={
            "dur": 50.0, "start": 0.0, "fmt": "mp4", "bitrate": 4000000,
            "streams": [library._stream_row(0, "video", "h264", width=1920, height=1080)],
        }) as probe_mock:
            h2 = FakeHandler(f"/api/library/details/{item2['id']}", _make_member())
            library.get(h2, self.relay, _make_member(), f"/api/library/details/{item2['id']}")
            self.assertEqual(h2.status, 200)
            self.assertEqual(probe_mock.call_count, 1)
            d2 = h2.json_body()
            self.assertEqual(d2["bitrate"], 4000000)
            self.assertFalse(d2["bitrate_estimated"])
            self.assertEqual(d2["video"]["resolution"], "1080P")


class DuplicatesAndTrashTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.media_dir = self.root / "videos"
        self.lib, _ = _setup_lib(self.root / "data")
        self.relay = FakeRelay(self.lib)

    def tearDown(self):
        self.tmp.cleanup()

    def test_duplicates_grouping_and_ranking(self):
        # Movie duplicate: 4K local vs 1080P webdav (same title + year)
        m_4k = _add_local_item(
            self.lib, self.media_dir, "Dune (2021).mkv", b"a" * 4000,
            media={"v": 1, "streams": [library._stream_row(0, "video", "hevc", width=3840, height=2160)]},
        )
        m_1080 = _add_dav_item(
            self.lib, "movies/Dune.2021.1080p.mp4", size=2000,
            media={"v": 1, "streams": [library._stream_row(0, "video", "h264", width=1920, height=1080)]},
        )
        # Movie duplicate via Douban meta match (different raw filenames)
        ma = _add_local_item(self.lib, self.media_dir, "Inception (2010).mp4", b"c" * 3000)
        mb = _add_local_item(self.lib, self.media_dir, "盗梦空间 (2010).mp4", b"d" * 1000)
        self.lib.meta.put("m" + ma["id"], {"state": "matched", "src": "douban", "id": "3541415", "title": "盗梦空间"})
        self.lib.meta.put("m" + mb["id"], {"state": "matched", "src": "douban", "id": "3541415", "title": "盗梦空间"})

        # Episode duplicate
        e1 = _add_local_item(self.lib, self.media_dir, "Show/Show.S01E01.1080p.mkv", b"e" * 5000,
                             media={"v": 1, "streams": [library._stream_row(0, "video", "h264", width=1920, height=1080)]})
        e2 = _add_local_item(self.lib, self.media_dir, "Show2/Show.S01E01.720p.mp4", b"f" * 1500,
                             media={"v": 1, "streams": [library._stream_row(0, "video", "h264", width=1280, height=720)]})

        # Video duplicate (same size + norm title)
        v1 = _add_local_item(self.lib, self.media_dir, "Clip A.mp4", b"v" * 800, title="My Clip")
        v2 = _add_local_item(self.lib, self.media_dir, "sub/my-clip.mp4", b"v" * 800, title="my-clip")

        # Unique movie (should NOT appear)
        _add_local_item(self.lib, self.media_dir, "Unique (2020).mp4", b"u" * 999)

        h = FakeHandler("/api/library/duplicates", _make_admin())
        library.get(h, self.relay, _make_admin(), "/api/library/duplicates")
        self.assertEqual(h.status, 200)
        data = h.json_body()
        self.assertTrue(data["ok"])
        self.assertTrue(data["admin"])
        self.assertEqual(data["total_groups"], 4)
        self.assertEqual(data["total_extra_files"], 4)
        self.assertEqual(data["reclaimable_bytes"], 2000 + 1000 + 1500 + 800)

        by_ids = {frozenset(i["id"] for i in g["items"]): g for g in data["groups"]}
        g_dune = by_ids[frozenset((m_4k["id"], m_1080["id"]))]
        kept = [i for i in g_dune["items"] if i["recommended_keep"]]
        self.assertEqual([i["id"] for i in kept], [m_4k["id"]])
        self.assertTrue(next(i for i in g_dune["items"] if i["id"] == m_4k["id"])["can_trash"])
        self.assertFalse(next(i for i in g_dune["items"] if i["id"] == m_1080["id"])["can_trash"])

        g_ep = by_ids[frozenset((e1["id"], e2["id"]))]
        self.assertTrue(next(i for i in g_ep["items"] if i["id"] == e1["id"])["recommended_keep"])
        self.assertEqual(g_ep["reclaimable_bytes"], 1500)

        # Non-admin sees admin=False
        hm = FakeHandler("/api/library/duplicates", _make_member())
        library.get(hm, self.relay, _make_member(), "/api/library/duplicates")
        self.assertFalse(hm.json_body()["admin"])

    def test_trash_file_safety_collisions_and_auth(self):
        local_item = _add_local_item(self.lib, self.media_dir, "Dup.mp4", b"dup-data-123")
        dav_item = _add_dav_item(self.lib, "Dup.mp4", size=1234)
        # Seed preview & thumb cache files for cleanup check
        self.lib.preview_dir.mkdir(parents=True, exist_ok=True)
        prev = self.lib.preview_dir / f"{local_item['id']}-12-1-5.jpg"
        prev.write_bytes(FAKE_JPG)
        self.lib.thumbs.root.mkdir(parents=True, exist_ok=True)
        thumb = self.lib.thumbs.root / f"{local_item['id']}-12-1.jpg"
        thumb.write_bytes(FAKE_JPG)

        # Pre-create same name in trash to trigger collision renaming " (1)"
        self.lib.trash_dir.mkdir(parents=True, exist_ok=True)
        (self.lib.trash_dir / "Dup.mp4").write_bytes(b"existing-in-trash")

        # Non-admin -> 404
        body = json.dumps({"id": local_item["id"]}).encode("utf-8")
        hm = FakeHandler("/api/admin/library/trash-file", _make_member(), body)
        admin.post(hm, self.relay, "/api/admin/library/trash-file")
        self.assertEqual(hm.status, 404)

        # WebDAV rejected with 400
        h_dav = FakeHandler("/api/admin/library/trash-file", _make_admin(),
                            json.dumps({"id": dav_item["id"]}).encode("utf-8"))
        admin.post(h_dav, self.relay, "/api/admin/library/trash-file")
        self.assertEqual(h_dav.status, 400)
        self.assertIn("网盘", h_dav.json_body()["error"])

        # Local moved to trash with collision rename
        h_ok = FakeHandler("/api/admin/library/trash-file", _make_admin(), body)
        admin.post(h_ok, self.relay, "/api/admin/library/trash-file")
        self.assertEqual(h_ok.status, 200)
        ans = h_ok.json_body()
        self.assertTrue(ans["ok"])
        self.assertTrue(ans["trashed"])
        self.assertEqual(ans["trash_name"], "Dup (1).mp4")
        self.assertEqual(ans["freed_bytes"], len(b"dup-data-123"))
        self.assertFalse((self.media_dir / "Dup.mp4").exists())
        self.assertEqual((self.lib.trash_dir / "Dup (1).mp4").read_bytes(), b"dup-data-123")
        self.assertIsNone(self.lib.item(local_item["id"]))
        self.assertFalse(prev.exists())
        self.assertFalse(thumb.exists())
        self.assertTrue(any(a[0] == "library.trash" for a in self.relay.accounts.audits))

    def test_trash_file_rejects_traversal_and_symlink_escape(self):
        outside = self.root / "outside.mp4"
        outside.write_bytes(b"secret-outside")
        self.media_dir.mkdir(parents=True, exist_ok=True)
        sources = [{"id": "aaaaaaaa", "kind": "local", "name": "本机", "path": str(self.media_dir)}]
        self.lib._save_sources(sources)

        # Traversal item in index
        trav_id = library.item_id("aaaaaaaa", "../outside.mp4")
        self.lib._items[trav_id] = {
            "id": trav_id, "source": "aaaaaaaa", "path": "../outside.mp4",
            "title": "bad", "kind": "video", "size": 14, "mtime": 1, "ext": ".mp4",
        }
        # Symlink escaping root
        link = self.media_dir / "escape.mp4"
        link.symlink_to(outside)
        link_id = library.item_id("aaaaaaaa", "escape.mp4")
        self.lib._items[link_id] = {
            "id": link_id, "source": "aaaaaaaa", "path": "escape.mp4",
            "title": "escape", "kind": "video", "size": 14, "mtime": 1, "ext": ".mp4",
        }
        self.lib._save_index()

        for bad_id in (trav_id, link_id):
            h = FakeHandler("/api/admin/library/trash-file", _make_admin(),
                            json.dumps({"id": bad_id}).encode("utf-8"))
            admin.post(h, self.relay, "/api/admin/library/trash-file")
            self.assertEqual(h.status, 400)
            self.assertTrue(outside.exists())


class CustomArtworkTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.media_dir = self.root / "videos"
        self.now = [1700000100.0]
        self.lib, _ = _setup_lib(self.root / "data", clock=lambda: self.now[0])
        self.relay = FakeRelay(self.lib)

    def tearDown(self):
        self.tmp.cleanup()

    def _upload(self, key: str, slot: str, data: str, caller=None):
        body = json.dumps({"key": key, "slot": slot, "data": data}).encode("utf-8")
        h = FakeHandler("/api/admin/library/artwork", caller or _make_admin(), body)
        admin.post(h, self.relay, "/api/admin/library/artwork")
        return h

    def test_upload_serve_validate_perms_and_delete(self):
        movie = _add_local_item(self.lib, self.media_dir, "Art Movie (2024).mp4", b"m" * 1000, poster="poster.jpg")
        (self.media_dir / "poster.jpg").write_bytes(FAKE_JPG)
        mkey = "m" + movie["id"]

        # Reject non-admin
        hm = self._upload(mkey, "poster", base64.b64encode(FAKE_JPG).decode(), caller=_make_member())
        self.assertEqual(hm.status, 404)

        # Reject bad formats / SVG / HTML / bad key / bad slot / oversize
        svg_b64 = base64.b64encode(b"<svg xmlns='http://www.w3.org/2000/svg'></svg>").decode()
        html_b64 = base64.b64encode(b"<html><body>x</body></html>").decode()
        self.assertEqual(self._upload(mkey, "poster", svg_b64).status, 400)
        self.assertEqual(self._upload(mkey, "poster", "data:image/svg+xml;base64," + svg_b64).status, 400)
        self.assertEqual(self._upload(mkey, "poster", html_b64).status, 400)
        self.assertEqual(self._upload(mkey, "poster", "!!!not-base64!!!").status, 400)
        self.assertEqual(self._upload("badkey", "poster", base64.b64encode(FAKE_JPG).decode()).status, 400)
        self.assertEqual(self._upload(mkey, "banner", base64.b64encode(FAKE_JPG).decode()).status, 400)
        huge = base64.b64encode(FAKE_JPG[:4] + b"\x00" * (6 * 1024 * 1024)).decode()
        self.assertEqual(self._upload(mkey, "poster", huge).status, 400)

        # Large valid upload (> 4096 bytes) works through admin.post()
        big_jpg = FAKE_JPG[:-2] + (b"\x11" * 50000) + FAKE_JPG[-2:]
        h_up = self._upload(mkey, "poster", "data:image/jpeg;base64," + base64.b64encode(big_jpg).decode())
        self.assertEqual(h_up.status, 200)
        ans = h_up.json_body()
        self.assertTrue(ans["ok"])
        self.assertTrue(ans["url"].startswith("api/library/custom-art/custom-"))
        self.assertTrue(ans["url"].endswith(".jpg"))

        # Permissions 0700 / 0600
        fname = ans["url"].rsplit("/", 1)[1]
        self.assertEqual(stat.S_IMODE(self.lib.custom_art_dir.stat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE((self.lib.custom_art_dir / fname).stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(self.lib.custom_art_file.stat().st_mode), 0o600)

        # Serve with nosniff + immutable cache
        hg = FakeHandler("/" + ans["url"], _make_member())
        library.get(hg, self.relay, _make_member(), "/" + ans["url"])
        self.assertEqual(hg.status, 200)
        self.assertEqual(hg.content_type, "image/jpeg")
        self.assertEqual(hg.body, big_jpg)
        self.assertEqual(hg.resp_headers.get("X-Content-Type-Options"), "nosniff")
        self.assertEqual(hg.resp_headers.get("Cache-Control"), "private, max-age=31536000, immutable")

        # Guest denied
        hg2 = FakeHandler("/" + ans["url"], _make_guest())
        library.get(hg2, self.relay, _make_guest(), "/" + ans["url"])
        self.assertEqual(hg2.status, 404)

        # PNG backdrop & WebP replace poster (deletes previous poster file)
        h_bg = self._upload(mkey, "backdrop", base64.b64encode(FAKE_PNG).decode())
        self.assertEqual(h_bg.status, 200)
        self.assertTrue(h_bg.json_body()["url"].endswith(".png"))
        bg_name = h_bg.json_body()["url"].rsplit("/", 1)[1]
        h_bg_get = FakeHandler("/" + h_bg.json_body()["url"], _make_member())
        library.get(h_bg_get, self.relay, _make_member(), "/" + h_bg.json_body()["url"])
        self.assertEqual(h_bg_get.content_type, "image/png")

        self.now[0] += 5
        h_webp = self._upload(mkey, "poster", base64.b64encode(FAKE_WEBP).decode())
        self.assertEqual(h_webp.status, 200)
        webp_url = h_webp.json_body()["url"]
        self.assertTrue(webp_url.endswith(".webp"))
        self.assertFalse((self.lib.custom_art_dir / fname).exists())
        h_wp_get = FakeHandler("/" + webp_url, _make_member())
        library.get(h_wp_get, self.relay, _make_member(), "/" + webp_url)
        self.assertEqual(h_wp_get.content_type, "image/webp")

        # Priority override in shown(), history_art(), and view() even with local + Douban poster
        self.lib.meta.put(mkey, {"state": "matched", "src": "douban", "id": "123456",
                                 "title": "艺术电影", "poster": "douban-123456.jpg"})
        self.assertEqual(self.lib.shown(movie)["art"], webp_url)
        self.assertEqual(self.lib.history_art(movie), webp_url)
        view = self.lib.view()
        card = next(c for c in view["movies"] if c["id"] == movie["id"])
        self.assertEqual(card["art"], webp_url)
        self.assertEqual(card["backdrop"], h_bg.json_body()["url"])
        self.assertTrue(card["custom_poster"])
        self.assertTrue(card["custom_backdrop"])

        # Delete poster only -> restores local poster, backdrop remains
        hd = FakeHandler("/api/admin/library/artwork/delete", _make_admin(),
                         json.dumps({"key": mkey, "slot": "poster"}).encode("utf-8"))
        admin.post(hd, self.relay, "/api/admin/library/artwork/delete")
        self.assertEqual(hd.status, 200)
        self.assertEqual(self.lib.shown(movie)["art"], f"api/library/art/{movie['id']}")
        card2 = next(c for c in self.lib.view()["movies"] if c["id"] == movie["id"])
        self.assertFalse(card2["custom_poster"])
        self.assertTrue(card2["custom_backdrop"])

        # Delete all -> removes backdrop file
        hd2 = FakeHandler("/api/admin/library/artwork/delete", _make_admin(),
                          json.dumps({"key": mkey, "slot": "all"}).encode("utf-8"))
        admin.post(hd2, self.relay, "/api/admin/library/artwork/delete")
        self.assertEqual(hd2.status, 200)
        self.assertFalse((self.lib.custom_art_dir / bg_name).exists())
        card3 = next(c for c in self.lib.view()["movies"] if c["id"] == movie["id"])
        self.assertEqual(card3["backdrop"], "")
        self.assertFalse(card3["custom_backdrop"])

    def test_custom_art_on_multiseason_show_and_videos(self):
        e1 = _add_local_item(self.lib, self.media_dir, "Drama/Season 1/Drama.S01E01.mp4", b"1" * 1000, poster="poster.jpg")
        e2 = _add_local_item(self.lib, self.media_dir, "Drama/Season 2/Drama.S02E01.mp4", b"2" * 1000)
        vid = _add_local_item(self.lib, self.media_dir, "RandomClip.mp4", b"3" * 1000)
        skey = self.lib.meta_key(e1)
        s2key = f"{skey}-2"
        vkey = "m" + vid["id"]

        u_show = self._upload(skey, "poster", base64.b64encode(FAKE_JPG).decode()).json_body()["url"]
        u_show_bg = self._upload(skey, "backdrop", base64.b64encode(FAKE_PNG).decode()).json_body()["url"]
        u_s2 = self._upload(s2key, "poster", base64.b64encode(FAKE_WEBP).decode()).json_body()["url"]
        u_vid = self._upload(vkey, "poster", base64.b64encode(FAKE_PNG).decode()).json_body()["url"]

        view = self.lib.view()
        show = next(s for s in view["shows"] if s["key"] == skey)
        self.assertEqual(show["art"], u_show)
        self.assertEqual(show["backdrop"], u_show_bg)
        self.assertTrue(show["custom_poster"])
        self.assertTrue(show["custom_backdrop"])
        s2 = next(r for r in show["season_rows"] if r["n"] == 2)
        self.assertEqual(s2["art"], u_s2)
        self.assertTrue(s2["custom_poster"])
        self.assertFalse(s2["custom_backdrop"])

        # history_art uses custom season poster for S2 episode
        self.assertEqual(self.lib.history_art(e2), u_s2)
        # video card gets custom poster
        vc = next(v for v in view["videos"] if v["id"] == vid["id"])
        self.assertEqual(vc["art"], u_vid)
        self.assertTrue(vc["custom_poster"])


if __name__ == "__main__":
    unittest.main()
