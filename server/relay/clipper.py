"""A-B 片段导出管理（调用本地 ffmpeg，纯标准库，无 shell=True）。

生成 1–30 秒的 MP4 或 GIF 临时片段，按账号隔离，带单并发互斥锁、TTL 过期清理和文件数上限淘汰。
"""

from __future__ import annotations

import math
import os
from pathlib import Path
import re
import secrets
import shutil
import stat
import subprocess
import threading
import time

MAX_CLIP_SEC = 30.0
MIN_CLIP_SEC = 1.0
TTL_SECONDS = 7200
MAX_FILES = 16
FFMPEG_TIMEOUT = 90
CHUNK_SIZE = 65536

_MIMES = {"mp4": "video/mp4", "gif": "image/gif"}
_TOKEN_RE = re.compile(r"[A-Za-z0-9_-]{16,64}")
_SAFE_SLUG_RE = re.compile(r"[^A-Za-z0-9_-]+")


def _safe_filename(title: str, clip_id: str, fmt: str) -> str:
    """生成安全的 ASCII 下载文件名，避免响应头注入或特殊字符问题。"""
    short = clip_id[:8]
    raw = _SAFE_SLUG_RE.sub("-", str(title or "")).strip("._-")[:40].strip("._-")
    if raw:
        return f"{raw}-{short}.{fmt}"
    return f"clip-{short}.{fmt}"


def _as_finite_float(value) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    return num if math.isfinite(num) else None


def _unlink_quiet(path: Path | str) -> None:
    try:
        os.unlink(path)
    except OSError:
        pass


class ClipManager:
    """管理本地视频 A-B 片段导出、过期清理与流式下载。"""

    def __init__(self, state_dir: Path, ffmpeg: str = "", clock=time.time, runner=None):
        self.state_dir = Path(state_dir)
        self.clips_dir = self.state_dir / "clips"
        self.ffmpeg = str(ffmpeg or "")
        self.clock = clock
        self.runner = runner
        self._lock = threading.Lock()
        self._busy_lock = threading.Lock()
        self._items: dict[str, dict] = {}
        self._ensure_dir()
        self._sweep_orphans()

    def _sweep_orphans(self) -> None:
        try:
            for entry in os.scandir(self.clips_dir):
                if entry.is_file(follow_symlinks=False) or entry.is_symlink():
                    _unlink_quiet(entry.path)
        except OSError:
            pass

    def _ensure_dir(self) -> None:
        self.clips_dir.mkdir(parents=True, exist_ok=True)
        os.chmod(self.clips_dir, 0o700)

    def _prune_locked(self, now: float) -> None:
        expired = [
            cid for cid, entry in self._items.items()
            if now - entry["created"] >= TTL_SECONDS or not os.path.isfile(entry["path"])
        ]
        for cid in expired:
            entry = self._items.pop(cid, None)
            if entry is not None:
                _unlink_quiet(entry["path"])
        by_uid: dict = {}
        for entry in self._items.values():
            by_uid.setdefault(entry["uid"], []).append(entry)
        for entries in by_uid.values():
            if len(entries) <= MAX_FILES:
                continue
            entries.sort(key=lambda e: (e["created"], e["id"]))
            for entry in entries[: len(entries) - MAX_FILES]:
                self._items.pop(entry["id"], None)
                _unlink_quiet(entry["path"])

    def _build_cmd(self, exe: str, real_src: str, start: float, dur: float, fmt: str, out_path: Path) -> list[str]:
        base = [
            exe, "-y", "-hide_banner", "-loglevel", "error",
            "-protocol_whitelist", "file",
            "-ss", f"{start:.3f}", "-i", real_src, "-t", f"{dur:.3f}",
        ]
        if fmt == "mp4":
            return base + [
                "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
                "-c:a", "aac", "-movflags", "+faststart", str(out_path),
            ]
        return base + [
            "-vf", "fps=12,scale=480:-1:flags=lanczos", "-loop", "0", str(out_path),
        ]

    def create_clip(
        self,
        uid,
        *,
        source_path: str,
        start_sec: float,
        end_sec: float,
        fmt: str = "mp4",
        title: str = "",
    ) -> tuple[dict, int]:
        """导出单个片段，返回 (json_dict, http_status)。"""
        fmt_norm = str(fmt or "").strip().lower()
        if fmt_norm not in _MIMES:
            return {"ok": False, "error": "不支持的导出格式"}, 400

        start = _as_finite_float(start_sec)
        end = _as_finite_float(end_sec)
        if start is None or end is None or start < 0:
            return {"ok": False, "error": "片段时间范围无效"}, 400
        dur = end - start
        if dur < MIN_CLIP_SEC or dur > MAX_CLIP_SEC:
            return {"ok": False, "error": "片段时长须在 1 到 30 秒之间"}, 400

        if not isinstance(source_path, str) or not source_path or "\x00" in source_path:
            return {"ok": False, "error": "源文件路径无效"}, 400
        real_src = os.path.realpath(source_path)
        try:
            st = os.stat(real_src)
        except OSError:
            return {"ok": False, "error": "源文件不存在"}, 400
        if not stat.S_ISREG(st.st_mode):
            return {"ok": False, "error": "源文件不是普通文件"}, 400

        if self.runner is None:
            exe = self.ffmpeg or shutil.which("ffmpeg") or ""
            if not exe:
                return {"ok": False, "error": "未找到 ffmpeg，无法导出片段"}, 503
        else:
            exe = self.ffmpeg or shutil.which("ffmpeg") or "ffmpeg"

        if not self._busy_lock.acquire(blocking=False):
            return {"ok": False, "error": "当前已有片段正在导出，请稍候"}, 429

        out_path: Path | None = None
        try:
            self._ensure_dir()
            clip_id = secrets.token_urlsafe(16)
            out_path = self.clips_dir / f"{clip_id}.{fmt_norm}"
            cmd = self._build_cmd(exe, real_src, start, dur, fmt_norm, out_path)

            if self.runner is not None:
                try:
                    res = self.runner(cmd, out_path)
                except Exception:
                    _unlink_quiet(out_path)
                    return {"ok": False, "error": "片段导出失败"}, 500
                rc = res if isinstance(res, int) and not isinstance(res, bool) else getattr(res, "returncode", 0)
                if rc != 0:
                    _unlink_quiet(out_path)
                    return {"ok": False, "error": "片段导出失败"}, 500
            else:
                try:
                    proc = subprocess.run(cmd, check=False, timeout=FFMPEG_TIMEOUT, capture_output=True)
                except subprocess.TimeoutExpired:
                    _unlink_quiet(out_path)
                    return {"ok": False, "error": "导出超时，请缩短片段重试"}, 504
                except OSError:
                    _unlink_quiet(out_path)
                    return {"ok": False, "error": "无法启动 ffmpeg"}, 503
                if proc.returncode != 0:
                    _unlink_quiet(out_path)
                    return {"ok": False, "error": "片段导出失败"}, 500

            try:
                out_stat = os.stat(out_path)
            except OSError:
                return {"ok": False, "error": "导出文件不存在"}, 500
            if not stat.S_ISREG(out_stat.st_mode) or out_stat.st_size <= 0:
                _unlink_quiet(out_path)
                return {"ok": False, "error": "导出文件为空"}, 500

            os.chmod(out_path, 0o600)
            size = out_stat.st_size
            filename = _safe_filename(title, clip_id, fmt_norm)
            mime = _MIMES[fmt_norm]
            now = float(self.clock())
            entry = {
                "id": clip_id,
                "uid": uid,
                "path": str(out_path),
                "filename": filename,
                "size": size,
                "mime": mime,
                "format": fmt_norm,
                "duration": round(dur, 2),
                "created": now,
            }
            with self._lock:
                self._items[clip_id] = entry
                self._prune_locked(now)

            return {
                "ok": True,
                "id": clip_id,
                "filename": filename,
                "size": size,
                "mime": mime,
                "format": fmt_norm,
                "duration": round(dur, 2),
                "url": f"/tv/api/clip/download/{clip_id}",
            }, 200
        finally:
            self._busy_lock.release()

    def get_clip(self, uid, clip_id: str) -> dict | None:
        """校验令牌、过期时间与归属后返回片段元信息。"""
        if not isinstance(clip_id, str) or not _TOKEN_RE.fullmatch(clip_id):
            return None
        now = float(self.clock())
        with self._lock:
            self._prune_locked(now)
            entry = self._items.get(clip_id)
            if entry is None or entry["uid"] != uid:
                return None
            if not os.path.isfile(entry["path"]):
                self._items.pop(clip_id, None)
                return None
            return dict(entry)

    def serve_download(self, handler, uid, clip_id: str, head_only: bool = False) -> bool:
        """按 64KB 分块流式返回片段下载响应；不可见或不存在时返回 False。"""
        entry = self.get_clip(uid, clip_id)
        if entry is None:
            return False
        try:
            fh = open(entry["path"], "rb")
        except OSError:
            return False
        with fh:
            try:
                size = os.fstat(fh.fileno()).st_size
            except OSError:
                return False
            handler.send_response(200)
            handler.send_header("Content-Type", entry["mime"])
            handler.send_header("Content-Length", str(size))
            handler.send_header("Content-Disposition", f'attachment; filename="{entry["filename"]}"')
            handler.send_header("Cache-Control", "no-store")
            handler.send_header("X-Content-Type-Options", "nosniff")
            handler.end_headers()
            if head_only:
                return True
            try:
                while True:
                    chunk = fh.read(CHUNK_SIZE)
                    if not chunk:
                        break
                    handler.wfile.write(chunk)
            except (BrokenPipeError, ConnectionResetError):
                pass
        return True

    def forget(self, uid) -> None:
        """删除用户：清理该用户的全部导出片段及临时文件。"""
        if uid is None:
            return
        uid_str = str(uid)
        paths: list[str] = []
        with self._lock:
            gone = [
                cid for cid, entry in self._items.items()
                if entry.get("uid") == uid or str(entry.get("uid")) == uid_str
            ]
            for cid in gone:
                entry = self._items.pop(cid, None)
                if entry is not None and entry.get("path"):
                    paths.append(entry["path"])
        for path in paths:
            _unlink_quiet(path)
