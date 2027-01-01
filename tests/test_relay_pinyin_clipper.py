"""Tests for Milestone 5 (v0.5.3) pinyin search (#10) and A-B clipper (#5)."""

from __future__ import annotations

import io
import os
from pathlib import Path
import stat
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from server.relay import clipper, localsearch, pinyin
from server.relay.tenants import Caller


class FakeHandler:
    def __init__(self, fail_on_write: Exception | None = None):
        self.status = None
        self.headers: dict[str, str] = {}
        self.ended = False
        self.fail_on_write = fail_on_write
        self.wfile = _FakeWriter(fail_on_write)

    def send_response(self, status: int):
        self.status = status

    def send_header(self, key: str, value: str):
        self.headers[key] = value

    def end_headers(self):
        self.ended = True


class _FakeWriter(io.BytesIO):
    def __init__(self, fail: Exception | None = None):
        super().__init__()
        self._fail = fail

    def write(self, data):
        if self._fail is not None:
            raise self._fail
        return super().write(data)


class PinyinTests(unittest.TestCase):
    def test_examples_and_punctuation(self):
        self.assertEqual(pinyin.initials("流浪地球2"), "lldq2")
        self.assertEqual(pinyin.initials("湖南卫视"), "hnws")
        self.assertEqual(pinyin.initials("CCTV-5 体育"), "cctv5ty")
        self.assertEqual(pinyin.initials("！@#……（）  "), "")
        self.assertEqual(pinyin.initials("ＣＣＴＶ－５ 體育"), "cctv5ty")

    def test_level2_and_traditional_overrides(self):
        self.assertEqual(pinyin.initials("哪吒"), "nz")
        self.assertEqual(pinyin.initials("甄嬛傳"), "zhc")
        self.assertEqual(pinyin.initials("囧"), "j")
        self.assertEqual(pinyin.initials("龍夢國無風雲愛俠戰記"), "lmgwfyaxzj")
        self.assertEqual(pinyin.initials("長樂臺灣電影"), "cltwdy")
        self.assertEqual(pinyin.initials("懸疑驚動畫綜藝紀錄"), "xyjdhzyjl")
        self.assertEqual(pinyin.initials("貓鷹獅鳳鶴"), "mysfh")

    def test_char_initial_edge_cases(self):
        self.assertEqual(pinyin.char_initial(""), "")
        self.assertEqual(pinyin.char_initial("ab"), "")
        self.assertEqual(pinyin.char_initial("A"), "a")
        self.assertEqual(pinyin.char_initial("9"), "9")
        self.assertEqual(pinyin.char_initial(" "), "")
        self.assertEqual(pinyin.char_initial("啊"), "a")
        self.assertEqual(pinyin.char_initial("座"), "z")

    def test_is_pinyin_query(self):
        self.assertTrue(pinyin.is_pinyin_query("hnws"))
        self.assertTrue(pinyin.is_pinyin_query("lldq2"))
        self.assertTrue(pinyin.is_pinyin_query("ab"))
        self.assertFalse(pinyin.is_pinyin_query("a"))
        self.assertFalse(pinyin.is_pinyin_query("1234"))
        self.assertFalse(pinyin.is_pinyin_query("a1"))
        self.assertFalse(pinyin.is_pinyin_query("a" * 21))
        self.assertFalse(pinyin.is_pinyin_query("湖南"))
        self.assertFalse(pinyin.is_pinyin_query("ab\n"))


class PinyinSearchTests(unittest.TestCase):
    def test_query_scores_and_ranking(self):
        q = localsearch.Query("lldq")
        self.assertEqual(q.score(["流浪地球2"]), localsearch.PINYIN_PREFIX)
        self.assertEqual(q.score(["2019 流浪地球"]), localsearch.PINYIN_INSIDE)
        self.assertEqual(q.score(["LLDQ"]), localsearch.EXACT)
        self.assertEqual(q.score(["LLDQ Movie"]), localsearch.PREFIX)
        self.assertEqual(q.score(["The LLDQ"]), localsearch.INSIDE)
        self.assertLess(localsearch.WORDS, localsearch.PINYIN_PREFIX)
        self.assertLess(localsearch.PINYIN_PREFIX, localsearch.PINYIN_INSIDE)
        self.assertIsNone(q.score(["湖南卫视"]))

    def test_search_integration(self):
        from test_relay_localsearch import Account, FakeRelay, creator, library_with_titles

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            now = int(time.time())
            lib = library_with_titles(root)
            account = Account([creator("up01", "老番茄", "up", 20), creator("sr01", "庆余年 第二季", "series", 36)])
            relay = FakeRelay(root, now, account, lib)
            member = Caller(user=1, role="user")

            # Live channel pinyin match.
            res = localsearch.search(relay, member, "hnws")
            sections = {s["id"]: s["items"] for s in res["sections"]}
            self.assertEqual([x["title"] for x in sections["live"]], ["湖南卫视"])

            # Library pinyin match.
            res = localsearch.search(relay, member, "lldq")
            sections = {s["id"]: s["items"] for s in res["sections"]}
            self.assertEqual(sections["library"][0]["title"], "流浪地球")

            # Text match strictly outranks pinyin match.
            q = localsearch.Query("qyn")
            self.assertEqual(q.score(["qyn text"]), localsearch.PREFIX)
            self.assertEqual(q.score(["庆余年"]), localsearch.PINYIN_PREFIX)
            self.assertLess(q.score(["qyn text"]), q.score(["庆余年"]))


class ClipperTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.src = self.root / "sample.mp4"
        self.src.write_bytes(b"fake-video-data" * 100)
        self.now = 1_700_000_000.0
        self.recorded_cmds: list[list[str]] = []

    def tearDown(self):
        self.tmp.cleanup()

    def _clock(self):
        return self.now

    def _make_runner(self, payload: bytes = b"clip-bytes"):
        def runner(cmd: list[str], out_path: Path):
            self.recorded_cmds.append(list(cmd))
            out_path.write_bytes(payload)
            return 0
        return runner

    def test_clips_dir_permissions(self):
        mgr = clipper.ClipManager(self.root / "state", clock=self._clock, runner=self._make_runner())
        mode = stat.S_IMODE(os.stat(mgr.clips_dir).st_mode)
        self.assertEqual(mode, 0o700)

    def test_validation_and_missing_ffmpeg(self):
        mgr = clipper.ClipManager(self.root / "state", clock=self._clock, runner=self._make_runner())
        bad_cases = [
            dict(source_path=str(self.src), start_sec=0, end_sec=0.5, fmt="mp4"),
            dict(source_path=str(self.src), start_sec=0, end_sec=30.1, fmt="mp4"),
            dict(source_path=str(self.src), start_sec=-1, end_sec=5, fmt="mp4"),
            dict(source_path=str(self.src), start_sec=float("nan"), end_sec=5, fmt="mp4"),
            dict(source_path=str(self.src), start_sec=0, end_sec=float("inf"), fmt="mp4"),
            dict(source_path=str(self.src), start_sec=True, end_sec=5, fmt="mp4"),
            dict(source_path=str(self.src), start_sec=0, end_sec=5, fmt="webm"),
            dict(source_path="", start_sec=0, end_sec=5, fmt="mp4"),
            dict(source_path=str(self.src) + "\x00bad", start_sec=0, end_sec=5, fmt="mp4"),
            dict(source_path=str(self.root / "missing.mp4"), start_sec=0, end_sec=5, fmt="mp4"),
            dict(source_path=str(self.root), start_sec=0, end_sec=5, fmt="mp4"),
        ]
        for kwargs in bad_cases:
            body, status = mgr.create_clip(1, **kwargs)
            self.assertEqual(status, 400, kwargs)
            self.assertFalse(body["ok"])

        no_ff = clipper.ClipManager(self.root / "state2", ffmpeg="", clock=self._clock, runner=None)
        with mock.patch("server.relay.clipper.shutil.which", return_value=None):
            body, status = no_ff.create_clip(1, source_path=str(self.src), start_sec=0, end_sec=5, fmt="mp4")
        self.assertEqual(status, 503)
        self.assertEqual(body["error"], "未找到 ffmpeg，无法导出片段")

    def test_mp4_and_gif_args_and_file_perms(self):
        mgr = clipper.ClipManager(self.root / "state", ffmpeg="/usr/bin/ffmpeg", clock=self._clock, runner=self._make_runner(b"abc123"))

        mp4, status = mgr.create_clip(7, source_path=str(self.src), start_sec=1.5, end_sec=6.5, fmt="mp4", title="Test Clip!")
        self.assertEqual(status, 200)
        self.assertTrue(mp4["ok"])
        self.assertEqual(mp4["format"], "mp4")
        self.assertEqual(mp4["mime"], "video/mp4")
        self.assertEqual(mp4["duration"], 5.0)
        self.assertEqual(mp4["size"], 6)
        self.assertEqual(mp4["url"], f"/tv/api/clip/download/{mp4['id']}")
        self.assertTrue(mp4["filename"].endswith(".mp4"))
        self.assertIn("-movflags", self.recorded_cmds[0])
        self.assertEqual(self.recorded_cmds[0][:-1], [
            "/usr/bin/ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
            "-protocol_whitelist", "file",
            "-ss", "1.500", "-i", os.path.realpath(self.src), "-t", "5.000",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-c:a", "aac", "-movflags", "+faststart",
        ])

        entry = mgr.get_clip(7, mp4["id"])
        self.assertIsNotNone(entry)
        self.assertEqual(stat.S_IMODE(os.stat(entry["path"]).st_mode), 0o600)

        gif, status = mgr.create_clip(7, source_path=str(self.src), start_sec=2.0, end_sec=4.0, fmt="gif")
        self.assertEqual(status, 200)
        self.assertEqual(gif["mime"], "image/gif")
        self.assertEqual(gif["format"], "gif")
        self.assertEqual(self.recorded_cmds[1][:-1], [
            "/usr/bin/ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
            "-protocol_whitelist", "file",
            "-ss", "2.000", "-i", os.path.realpath(self.src), "-t", "2.000",
            "-vf", "fps=12,scale=480:-1:flags=lanczos", "-loop", "0",
        ])

    def test_single_concurrency_busy_lock(self):
        entered = threading.Event()
        release = threading.Event()

        def blocking_runner(cmd: list[str], out_path: Path):
            entered.set()
            release.wait(timeout=5)
            out_path.write_bytes(b"done")
            return 0

        mgr = clipper.ClipManager(self.root / "state", clock=self._clock, runner=blocking_runner)
        result_box = []

        def first():
            result_box.append(mgr.create_clip(1, source_path=str(self.src), start_sec=0, end_sec=2, fmt="mp4"))

        t = threading.Thread(target=first)
        t.start()
        self.assertTrue(entered.wait(timeout=5))
        body, status = mgr.create_clip(2, source_path=str(self.src), start_sec=0, end_sec=2, fmt="mp4")
        self.assertEqual(status, 429)
        self.assertEqual(body["error"], "当前已有片段正在导出，请稍候")
        release.set()
        t.join(timeout=5)
        self.assertEqual(result_box[0][1], 200)

    def test_owner_isolation_ttl_and_max_files(self):
        orphan_dir = self.root / "state" / "clips"
        orphan_dir.mkdir(parents=True, exist_ok=True)
        orphan = orphan_dir / "leftover.mp4"
        orphan.write_bytes(b"stale")
        mgr = clipper.ClipManager(self.root / "state", clock=self._clock, runner=self._make_runner(b"x"))
        self.assertFalse(orphan.exists(), "orphan files swept on init")
        res, status = mgr.create_clip(1, source_path=str(self.src), start_sec=0, end_sec=1, fmt="mp4")
        self.assertEqual(status, 200)
        cid = res["id"]
        self.assertIsNotNone(mgr.get_clip(1, cid))
        self.assertIsNone(mgr.get_clip(2, cid))
        self.assertIsNone(mgr.get_clip(1, "../bad"))

        # TTL expiration.
        first_path = mgr.get_clip(1, cid)["path"]
        self.now += clipper.TTL_SECONDS
        self.assertIsNone(mgr.get_clip(1, cid))
        self.assertFalse(os.path.exists(first_path))

        # Per-uid max files eviction keeps newest MAX_FILES for user 1 without evicting user 2.
        u2_res, u2_st = mgr.create_clip(2, source_path=str(self.src), start_sec=0, end_sec=1, fmt="mp4")
        self.assertEqual(u2_st, 200)
        ids = []
        for i in range(clipper.MAX_FILES + 3):
            self.now += 1
            body, status = mgr.create_clip(1, source_path=str(self.src), start_sec=0, end_sec=1, fmt="mp4")
            self.assertEqual(status, 200)
            ids.append(body["id"])
        for old_id in ids[:3]:
            self.assertIsNone(mgr.get_clip(1, old_id))
        for new_id in ids[3:]:
            self.assertIsNotNone(mgr.get_clip(1, new_id))
        self.assertIsNotNone(mgr.get_clip(2, u2_res["id"]), "user 2 clip must not be evicted by user 1")
        self.assertEqual(len(list(mgr.clips_dir.iterdir())), clipper.MAX_FILES + 1)

    def test_serve_download_headers_and_disconnect(self):
        payload = b"0123456789abcdef" * 5000  # > 64KB chunk
        mgr = clipper.ClipManager(self.root / "state", clock=self._clock, runner=self._make_runner(payload))
        body, status = mgr.create_clip(42, source_path=str(self.src), start_sec=0, end_sec=3, fmt="mp4")
        self.assertEqual(status, 200)

        # Wrong owner returns False.
        self.assertFalse(mgr.serve_download(FakeHandler(), 99, body["id"]))

        # HEAD request sends headers only.
        head_h = FakeHandler()
        self.assertTrue(mgr.serve_download(head_h, 42, body["id"], head_only=True))
        self.assertEqual(head_h.status, 200)
        self.assertEqual(head_h.headers["Content-Length"], str(len(payload)))
        self.assertEqual(head_h.wfile.getvalue(), b"")

        handler = FakeHandler()
        self.assertTrue(mgr.serve_download(handler, 42, body["id"]))
        self.assertEqual(handler.status, 200)
        self.assertEqual(handler.headers["Content-Type"], "video/mp4")
        self.assertEqual(handler.headers["Content-Length"], str(len(payload)))
        self.assertEqual(handler.headers["Content-Disposition"], f'attachment; filename="{body["filename"]}"')
        self.assertEqual(handler.headers["Cache-Control"], "no-store")
        self.assertEqual(handler.headers["X-Content-Type-Options"], "nosniff")
        self.assertEqual(handler.wfile.getvalue(), payload)

        # BrokenPipeError / ConnectionResetError are swallowed cleanly.
        for exc in (BrokenPipeError(), ConnectionResetError()):
            h = FakeHandler(fail_on_write=exc)
            self.assertTrue(mgr.serve_download(h, 42, body["id"]))


if __name__ == "__main__":
    unittest.main()
