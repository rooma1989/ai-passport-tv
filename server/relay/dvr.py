"""本地直播轻录管理（#9 Local DVR Lite，纯标准库 + 本地 ffmpeg 子进程，无 shell=True）。

- 数据与录像保存在 `<state_dir>/dvr/`（目录权限 `0o700`，索引 `index.json` 与成片权限 `0o600`）。
- 最多同时录制 2 路直播，单次时长 1–240 分钟，可用磁盘空间低于 2 GB 时拒绝起录。
- 完成后保留最近 48 条记录并自动淘汰最旧的已结束录像与文件。
- 流式播放/下载支持 HTTP Range（200 / 206 / 416，64 KB 分块）并严格校验归属权。
"""

from __future__ import annotations

import json
import math
import os
import re
import secrets
import shutil
import stat
import subprocess
import threading
import time
import urllib.parse
from pathlib import Path

from .localdrop import _parse_range

MAX_CONCURRENT = 2
MIN_DURATION_MIN = 1
MAX_DURATION_MIN = 240
MIN_FREE_BYTES = 2 * 1024 * 1024 * 1024  # 2 GB
MAX_RECORDINGS = 48
CHUNK_SIZE = 65536
MIN_RUNTIME_FREE_BYTES = 512 * 1024 * 1024  # 512 MB safety stop
MAX_FILE_BYTES_FLOOR = 1024 * 1024 * 1024   # 1 GB
MAX_FILE_BYTES_CEIL = 16 * 1024 * 1024 * 1024  # 16 GB
WATCH_POLL_S = 5.0
WATCH_GRACE_S = 60.0

_REC_ID_RE = re.compile(r"^[A-Za-z0-9_-]{8,64}$")
_CTRL_RE = re.compile(r"[\x00-\x1f\x7f]")
_UID_RE = re.compile(r"[^A-Za-z0-9_.-]")
_ACTIVE_STATUS = "recording"
_DONE_STATUSES = ("done", "stopped", "error")


def _clean_uid(uid) -> str:
    raw = str(uid if uid is not None else "default").strip()
    cleaned = _UID_RE.sub("_", raw)[:64]
    return cleaned or "default"


def _clean_text(value, limit: int) -> str:
    if not isinstance(value, str):
        return ""
    return " ".join(_CTRL_RE.sub(" ", value).split())[:limit]


def _validate_duration_min(value) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        num = value
    elif isinstance(value, float):
        if not math.isfinite(value) or not value.is_integer():
            return None
        num = int(value)
    elif isinstance(value, str):
        stripped = value.strip()
        if not stripped:
            return None
        try:
            num = int(stripped)
        except ValueError:
            return None
    else:
        return None
    if num < MIN_DURATION_MIN or num > MAX_DURATION_MIN:
        return None
    return num


def _validate_stream_url(url) -> str | None:
    if not isinstance(url, str):
        return None
    cleaned = url.strip()
    if not cleaned or _CTRL_RE.search(cleaned):
        return None
    if not cleaned.startswith(("http://", "https://")):
        return None
    try:
        parsed = urllib.parse.urlsplit(cleaned)
    except ValueError:
        return None
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return None
    return cleaned


def _atomic_write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    payload = json.dumps(data, ensure_ascii=False, indent=2).encode("utf-8")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
    except BaseException:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)
    os.chmod(path, 0o600)


def _terminate_proc(proc, timeout: float = 5.0) -> int | None:
    """尝试温和结束子进程，超时后强制 kill。"""
    if proc is None:
        return None
    try:
        rc = proc.poll()
    except Exception:  # noqa: BLE001
        rc = None
    if rc is not None:
        return rc
    try:
        proc.terminate()
    except ProcessLookupError:
        pass
    except Exception:  # noqa: BLE001
        pass
    try:
        return proc.wait(timeout=timeout)
    except TypeError:
        # 兼容不接受 timeout 参数的测试替身
        try:
            return proc.wait()
        except Exception:  # noqa: BLE001
            return None
    except subprocess.TimeoutExpired:
        try:
            proc.kill()
        except Exception:  # noqa: BLE001
            pass
        try:
            return proc.wait(timeout=2.0)
        except Exception:  # noqa: BLE001
            return None
    except Exception:  # noqa: BLE001
        return None


def _wait_proc(proc) -> int | None:
    try:
        return proc.wait()
    except Exception:  # noqa: BLE001
        return None


class DvrManager:
    """线程安全的本地直播 DVR 录制管理器。"""

    def __init__(
        self,
        state_dir: Path,
        ffmpeg: str = "",
        clock=time.time,
        disk_free_fn=None,
        spawner=None,
        on_done=None,
    ):
        self.state_dir = Path(state_dir)
        self.dvr_dir = self.state_dir / "dvr"
        self.index_path = self.dvr_dir / "index.json"
        self.ffmpeg = str(ffmpeg or "")
        self.clock = clock
        self.disk_free_fn = disk_free_fn
        self.spawner = spawner
        self.on_done = on_done
        self._lock = threading.RLock()
        self._items: dict[str, dict] = {}
        self._procs: dict[str, object] = {}
        self._stop_requested: set[str] = set()
        self._ensure_dir()
        self._load()

    def _ensure_dir(self) -> None:
        self.dvr_dir.mkdir(parents=True, exist_ok=True)
        os.chmod(self.dvr_dir, 0o700)

    def _disk_free(self) -> int:
        try:
            if self.disk_free_fn is not None:
                return int(self.disk_free_fn(self.dvr_dir))
            return int(shutil.disk_usage(self.dvr_dir).free)
        except OSError:
            return 0

    def _safe_file_path(self, filename: str) -> Path | None:
        if not isinstance(filename, str) or not filename or "/" in filename or "\\" in filename:
            return None
        base = os.path.realpath(self.dvr_dir)
        candidate = os.path.realpath(self.dvr_dir / filename)
        if os.path.dirname(candidate) != base:
            return None
        return Path(candidate)

    def _unlink_file(self, filename: str) -> None:
        target = self._safe_file_path(filename)
        if target is None:
            return
        try:
            target.unlink()
        except OSError:
            pass

    def _file_size_and_chmod(self, filename: str, *, fix_mode: bool = False) -> int:
        target = self._safe_file_path(filename)
        if target is None:
            return 0
        try:
            st = os.stat(target)
        except OSError:
            return 0
        if not stat.S_ISREG(st.st_mode):
            return 0
        if fix_mode:
            try:
                os.chmod(target, 0o600)
            except OSError:
                pass
        return int(st.st_size)

    def _load(self) -> None:
        if not self.index_path.is_file():
            return
        try:
            raw = json.loads(self.index_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if not isinstance(raw, dict):
            return
        rows = raw.get("items")
        if not isinstance(rows, list):
            return
        dirty = False
        now = float(self.clock())
        for row in rows:
            if not isinstance(row, dict):
                continue
            rec_id = row.get("id")
            if not isinstance(rec_id, str) or not _REC_ID_RE.fullmatch(rec_id):
                continue
            status = row.get("status") if row.get("status") in (_ACTIVE_STATUS, *_DONE_STATUSES) else "stopped"
            filename = row.get("file") if isinstance(row.get("file"), str) else f"{rec_id}.mp4"
            if self._safe_file_path(filename) is None:
                continue
            item = {
                "id": rec_id,
                "uid": _clean_uid(row.get("uid")),
                "channel_id": _clean_text(row.get("channel_id"), 80),
                "channel_name": _clean_text(row.get("channel_name"), 80),
                "title": _clean_text(row.get("title"), 160),
                "duration_min": _validate_duration_min(row.get("duration_min")) or 60,
                "status": status,
                "file": filename,
                "size": max(0, int(row.get("size") or 0)) if not isinstance(row.get("size"), bool) else 0,
                "started_at": float(row.get("started_at") or 0.0) if isinstance(row.get("started_at"), (int, float)) else 0.0,
                "ended_at": float(row["ended_at"]) if isinstance(row.get("ended_at"), (int, float)) and not isinstance(row.get("ended_at"), bool) else None,
            }
            if row.get("error"):
                item["error"] = _clean_text(row.get("error"), 120)
            if item["status"] == _ACTIVE_STATUS:
                # 服务重启后孤立的 recording 记录收敛为 stopped，避免永久占用并发槽位。
                item["status"] = "stopped"
                item["ended_at"] = item["ended_at"] if item["ended_at"] is not None else now
                item["size"] = self._file_size_and_chmod(filename, fix_mode=True)
                dirty = True
            self._items[rec_id] = item
        if dirty:
            self._save_locked()

    def _save_locked(self) -> None:
        self._ensure_dir()
        _atomic_write_json(self.index_path, {"version": 1, "items": list(self._items.values())})

    def _prune_locked(self) -> None:
        by_owner: dict[str, list[dict]] = {}
        for item in self._items.values():
            if item["status"] != _ACTIVE_STATUS:
                by_owner.setdefault(item["uid"], []).append(item)
        for finished in by_owner.values():
            if len(finished) <= MAX_RECORDINGS:
                continue
            finished.sort(key=lambda e: (float(e.get("ended_at") or e.get("started_at") or 0.0), e["id"]))
            for entry in finished[: len(finished) - MAX_RECORDINGS]:
                self._items.pop(entry["id"], None)
                self._unlink_file(entry["file"])

    def _active_count_locked(self) -> int:
        return sum(1 for item in self._items.values() if item["status"] == _ACTIVE_STATUS)

    def _public(self, item: dict, *, live_size: bool = False) -> dict:
        size = int(item.get("size") or 0)
        if live_size and item.get("status") == _ACTIVE_STATUS:
            size = max(size, self._file_size_and_chmod(item["file"]))
        view = {
            "id": item["id"],
            "channel_id": item["channel_id"],
            "channel_name": item["channel_name"],
            "title": item["title"],
            "duration_min": item["duration_min"],
            "status": item["status"],
            "size": size,
            "started_at": item["started_at"],
            "ended_at": item["ended_at"],
            "url": f"/tv/api/dvr/file/{item['id']}",
        }
        if item.get("error"):
            view["error"] = item["error"]
        return view

    def _finalize_locked(self, rec_id: str, rc: int | None, *, forced_stop: bool = False,
                         error: str | None = None) -> dict | None:
        self._procs.pop(rec_id, None)
        stop_req = rec_id in self._stop_requested or forced_stop
        self._stop_requested.discard(rec_id)
        item = self._items.get(rec_id)
        if item is None:
            return None
        if item["status"] != _ACTIVE_STATUS:
            return None
        item["size"] = self._file_size_and_chmod(item["file"], fix_mode=True)
        item["ended_at"] = float(self.clock())
        if stop_req:
            item["status"] = "stopped"
            if error:
                item["error"] = _clean_text(error, 120)
        elif rc == 0:
            item["status"] = "done"
        else:
            item["status"] = "error"
            item["error"] = _clean_text(error or "录制进程异常退出", 120)
        done_copy = dict(item) if item["status"] == "done" else None
        self._prune_locked()
        self._save_locked()
        return done_copy

    def _watch_proc(self, rec_id: str, proc, out_path: Path, duration_min: int = 60) -> None:
        deadline = time.monotonic() + duration_min * 60 + WATCH_GRACE_S
        rc: int | None = None
        stop_reason: str | None = None
        cancelled = False
        while True:
            try:
                rc = proc.poll()
            except Exception:  # noqa: BLE001
                rc = None
            if rc is not None:
                break
            with self._lock:
                cancelled = rec_id not in self._items or rec_id in self._stop_requested
            if cancelled:
                rc = _terminate_proc(proc)
                break
            if time.monotonic() >= deadline:
                stop_reason = "录制超时，已自动停止"
                rc = _terminate_proc(proc)
                break
            if self._disk_free() < MIN_RUNTIME_FREE_BYTES:
                stop_reason = "磁盘剩余空间不足，已自动停止"
                rc = _terminate_proc(proc)
                break
            remaining = max(0.05, min(WATCH_POLL_S, deadline - time.monotonic()))
            try:
                rc = proc.wait(timeout=remaining)
                break
            except TypeError:
                rc = _wait_proc(proc)
                break
            except subprocess.TimeoutExpired:
                continue
            except Exception:  # noqa: BLE001
                rc = None
                break

        done_item: dict | None = None
        with self._lock:
            if rec_id not in self._items:
                self._procs.pop(rec_id, None)
                self._stop_requested.discard(rec_id)
                try:
                    out_path.unlink()
                except OSError:
                    pass
                return
            done_item = self._finalize_locked(
                rec_id,
                rc,
                forced_stop=stop_reason is not None or cancelled,
                error=stop_reason,
            )
        if done_item is not None and self.on_done is not None:
            try:
                self.on_done(done_item)
            except Exception:  # noqa: BLE001
                pass

    def start(
        self,
        uid,
        *,
        channel_id,
        channel_name,
        stream_url,
        title: str = "",
        duration_min=60,
        user_agent: str = "",
    ) -> tuple[dict, int]:
        """启动一路直播录制，返回 (json_dict, http_status)。"""
        cid = _clean_text(channel_id, 80)
        if not cid:
            return {"ok": False, "error": "缺少频道编号"}, 400
        clean_url = _validate_stream_url(stream_url)
        if clean_url is None:
            return {"ok": False, "error": "无效的直播流地址"}, 400
        dur = _validate_duration_min(duration_min)
        if dur is None:
            return {"ok": False, "error": f"录制时长须在 {MIN_DURATION_MIN} 到 {MAX_DURATION_MIN} 分钟之间"}, 400

        self._ensure_dir()
        free_bytes = self._disk_free()
        if free_bytes < MIN_FREE_BYTES:
            return {"ok": False, "error": "磁盘可用空间不足 2 GB，无法开始录制"}, 507

        if self.spawner is None:
            exe = self.ffmpeg or shutil.which("ffmpeg") or ""
            if not exe:
                return {"ok": False, "error": "未找到 ffmpeg，无法开始录制"}, 503
        else:
            exe = self.ffmpeg or shutil.which("ffmpeg") or "ffmpeg"

        owner = _clean_uid(uid)
        cname = _clean_text(channel_name, 80) or cid
        rec_title = _clean_text(title, 160) or cname
        rec_id = secrets.token_urlsafe(12)
        filename = f"{rec_id}.mp4"
        out_path = self.dvr_dir / filename
        max_file_bytes = max(MAX_FILE_BYTES_FLOOR, min(MAX_FILE_BYTES_CEIL, free_bytes - MAX_FILE_BYTES_FLOOR))
        cmd = [
            exe, "-y", "-hide_banner", "-loglevel", "error",
            "-protocol_whitelist", "http,https,tls,tcp,crypto,httpproxy",
            "-rw_timeout", "15000000",
        ]
        ua = _CTRL_RE.sub("", user_agent).strip() if isinstance(user_agent, str) else ""
        if ua:
            cmd.extend(["-user_agent", ua])
        cmd.extend([
            "-i", clean_url,
            "-t", str(dur * 60),
            "-fs", str(max_file_bytes),
            "-c", "copy",
            "-movflags", "+faststart",
            str(out_path),
        ])

        now = float(self.clock())
        item = {
            "id": rec_id,
            "uid": owner,
            "channel_id": cid,
            "channel_name": cname,
            "title": rec_title,
            "duration_min": dur,
            "status": _ACTIVE_STATUS,
            "file": filename,
            "size": 0,
            "started_at": now,
            "ended_at": None,
        }

        with self._lock:
            if self._active_count_locked() >= MAX_CONCURRENT:
                return {"ok": False, "error": f"最多同时录制 {MAX_CONCURRENT} 路直播"}, 429
            self._items[rec_id] = item
            self._save_locked()

        try:
            if self.spawner is not None:
                proc = self.spawner(cmd, out_path)
            else:
                proc = subprocess.Popen(
                    cmd,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
        except Exception:  # noqa: BLE001
            with self._lock:
                self._items.pop(rec_id, None)
                self._procs.pop(rec_id, None)
                self._stop_requested.discard(rec_id)
                self._save_locked()
            self._unlink_file(filename)
            return {"ok": False, "error": "无法启动录制进程"}, 503

        abort_spawn = False
        with self._lock:
            cur = self._items.get(rec_id)
            if cur is None or cur["status"] != _ACTIVE_STATUS or rec_id in self._stop_requested:
                self._stop_requested.discard(rec_id)
                self._procs.pop(rec_id, None)
                abort_spawn = True
            else:
                self._procs[rec_id] = proc
                public = self._public(cur)

        if abort_spawn:
            rc = _terminate_proc(proc)
            with self._lock:
                cur = self._items.get(rec_id)
                self._procs.pop(rec_id, None)
                self._stop_requested.discard(rec_id)
                if cur is None:
                    deleted = True
                    stopped_view = None
                else:
                    deleted = False
                    if cur["status"] == _ACTIVE_STATUS:
                        self._finalize_locked(rec_id, rc, forced_stop=True)
                    else:
                        cur["size"] = self._file_size_and_chmod(cur["file"], fix_mode=True)
                        self._save_locked()
                    stopped_view = self._public(self._items[rec_id])
            if deleted:
                self._unlink_file(filename)
                return {"ok": False, "error": "录制任务已取消"}, 409
            return {"ok": True, "item": stopped_view}, 200

        watcher = threading.Thread(
            target=self._watch_proc,
            args=(rec_id, proc, out_path, dur),
            name=f"dvr-{rec_id[:8]}",
            daemon=True,
        )
        watcher.start()
        return {"ok": True, "item": public}, 200

    def stop(self, uid, rec_id) -> tuple[dict, int]:
        """停止指定录制任务（校验归属权）。"""
        if not isinstance(rec_id, str) or not _REC_ID_RE.fullmatch(rec_id):
            return {"ok": False, "error": "未找到录制任务"}, 404
        owner = _clean_uid(uid)
        with self._lock:
            item = self._items.get(rec_id)
            if item is None or item["uid"] != owner:
                return {"ok": False, "error": "未找到录制任务"}, 404
            if item["status"] != _ACTIVE_STATUS:
                return {"ok": True, "item": self._public(item)}, 200
            self._stop_requested.add(rec_id)
            proc = self._procs.get(rec_id)

        rc = _terminate_proc(proc) if proc is not None else None
        with self._lock:
            if rec_id not in self._items:
                return {"ok": False, "error": "未找到录制任务"}, 404
            self._finalize_locked(rec_id, rc, forced_stop=True)
            return {"ok": True, "item": self._public(self._items[rec_id])}, 200

    def list_all(self, uid) -> dict:
        """列出当前用户的全部录制记录与活跃任务（按开始时间倒序）。"""
        owner = _clean_uid(uid)
        with self._lock:
            mine = [item for item in self._items.values() if item["uid"] == owner]
            mine.sort(key=lambda e: (float(e.get("started_at") or 0.0), e["id"]), reverse=True)
            items = [self._public(item, live_size=True) for item in mine]
            active = [row for row in items if row["status"] == _ACTIVE_STATUS]
        return {
            "ok": True,
            "active": active,
            "items": items,
            "disk_free_bytes": self._disk_free(),
            "max_concurrent": MAX_CONCURRENT,
        }

    def delete(self, uid, rec_id) -> tuple[dict, int]:
        """删除指定录制记录及成片（活跃任务先停止，校验归属权）。"""
        if not isinstance(rec_id, str) or not _REC_ID_RE.fullmatch(rec_id):
            return {"ok": False, "error": "未找到录制记录"}, 404
        owner = _clean_uid(uid)
        with self._lock:
            item = self._items.get(rec_id)
            if item is None or item["uid"] != owner:
                return {"ok": False, "error": "未找到录制记录"}, 404
            is_active = item["status"] == _ACTIVE_STATUS
            if is_active:
                self._stop_requested.add(rec_id)
            proc = self._procs.get(rec_id)
            filename = item["file"]

        if is_active and proc is not None:
            _terminate_proc(proc)

        with self._lock:
            removed = self._items.pop(rec_id, None)
            self._procs.pop(rec_id, None)
            self._stop_requested.discard(rec_id)
            if removed is None:
                return {"ok": False, "error": "未找到录制记录"}, 404
            self._unlink_file(filename)
            self._save_locked()
        return {"ok": True, "deleted": rec_id}, 200

    def serve_download(self, handler, uid, rec_id: str, head_only: bool = False) -> bool:
        """按 HTTP Range（200 / 206 / 416）流式输出指定录制文件；不可见或不存在返回 False。"""
        if not isinstance(rec_id, str) or not _REC_ID_RE.fullmatch(rec_id):
            return False
        owner = _clean_uid(uid)
        with self._lock:
            item = self._items.get(rec_id)
            if item is None or item["uid"] != owner:
                return False
            filename = item["file"]
        target = self._safe_file_path(filename)
        if target is None:
            return False
        try:
            handle = open(target, "rb")
        except OSError:
            return False
        with handle:
            try:
                st = os.fstat(handle.fileno())
            except OSError:
                return False
            if not stat.S_ISREG(st.st_mode):
                return False
            size = st.st_size
            wanted = _parse_range(handler.headers.get("Range"), size)
            if wanted == "bad":
                handler.send_response(416)
                handler.send_header("Content-Type", "text/plain; charset=utf-8")
                handler.send_header("Content-Range", f"bytes */{size}")
                handler.send_header("Content-Length", "0")
                handler.send_header("Accept-Ranges", "bytes")
                handler.send_header("Cache-Control", "no-store")
                handler.send_header("X-Content-Type-Options", "nosniff")
                handler.end_headers()
                return True

            if wanted is None:
                status = 200
                start = 0
                length = size
                content_range = None
            else:
                start, end = wanted
                status = 206
                length = end - start + 1
                content_range = f"bytes {start}-{end}/{size}"

            handler.send_response(status)
            handler.send_header("Content-Type", "video/mp4")
            handler.send_header("Content-Length", str(length))
            if content_range is not None:
                handler.send_header("Content-Range", content_range)
            handler.send_header("Accept-Ranges", "bytes")
            handler.send_header("Cache-Control", "no-store")
            handler.send_header("X-Content-Type-Options", "nosniff")
            handler.end_headers()

            if head_only or length == 0:
                return True

            handle.seek(start)
            remaining = length
            try:
                while remaining > 0:
                    chunk = handle.read(min(CHUNK_SIZE, remaining))
                    if not chunk:
                        handler.close_connection = True
                        break
                    handler.wfile.write(chunk)
                    remaining -= len(chunk)
            except (BrokenPipeError, ConnectionResetError):
                handler.close_connection = True
        return True

    def forget(self, uid) -> None:
        """删除用户：停止该用户的活跃录制并清除全部录制记录与文件。"""
        owner = _clean_uid(uid)
        with self._lock:
            mine = [(rec_id, item) for rec_id, item in self._items.items() if item["uid"] == owner]
            if not mine:
                return
            procs = []
            for rec_id, item in mine:
                if item["status"] == _ACTIVE_STATUS or rec_id in self._procs:
                    self._stop_requested.add(rec_id)
                    proc = self._procs.get(rec_id)
                    if proc is not None:
                        procs.append(proc)

        for proc in procs:
            _terminate_proc(proc)

        with self._lock:
            removed = False
            for rec_id, _item in mine:
                entry = self._items.pop(rec_id, None)
                self._procs.pop(rec_id, None)
                self._stop_requested.discard(rec_id)
                if entry is not None:
                    self._unlink_file(entry["file"])
                    removed = True
            if removed:
                self._save_locked()

    def stop_all(self) -> None:
        """优雅终止全部活跃录制进程（用于服务关闭或测试清理）。"""
        with self._lock:
            active_ids = [
                rec_id for rec_id, item in self._items.items()
                if item["status"] == _ACTIVE_STATUS or rec_id in self._procs
            ]
            procs = [(rec_id, self._procs.get(rec_id)) for rec_id in active_ids]
            for rec_id in active_ids:
                self._stop_requested.add(rec_id)

        results: dict[str, int | None] = {}
        for rec_id, proc in procs:
            results[rec_id] = _terminate_proc(proc) if proc is not None else None

        with self._lock:
            for rec_id in active_ids:
                self._finalize_locked(rec_id, results.get(rec_id), forced_stop=True)
