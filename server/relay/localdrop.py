"""本机拖放/打开视频文件的临时流式播放（仅限本机 loopback 访问）。

- 注册时校验文件路径为存在的普通文件，扩展名在白名单内，生成随机不透明令牌。
- 默认最多保留 32 条记录（FIFO 淘汰最旧）、6 小时 TTL 过期。
- 流式输出仅允许本机 loopback 直连（拒绝带 X-Forwarded-For / X-Real-IP 的代理请求），
  支持 HTTP Range（完整 200、分段 206、后缀、开放结尾、416 越界）和 HEAD，不记录完整路径或令牌。
"""

from __future__ import annotations

from collections import OrderedDict
import ipaddress
import json
import os
import re
import secrets
import stat
import threading
import time

ALLOWED_EXTS = frozenset({".mp4", ".mkv", ".mov", ".m4v", ".webm", ".m3u8"})
MIME_TYPES = {
    ".mp4": "video/mp4",
    ".m4v": "video/mp4",
    ".mov": "video/quicktime",
    ".mkv": "video/x-matroska",
    ".webm": "video/webm",
    ".m3u8": "application/vnd.apple.mpegurl",
}
MAX_ENTRIES = 32
TTL_SECONDS = 6 * 3600
CHUNK_SIZE = 65536
STREAM_PREFIX = "/api/local/stream/"

_TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{16,128}$")
_RANGE_RE = re.compile(r"^bytes=(\d*)-(\d*)$")


def _header_values(headers, name: str) -> list[str]:
    if not headers:
        return []
    target = name.lower()
    get_all = getattr(headers, "get_all", None)
    if callable(get_all):
        return [str(v) for v in (get_all(name) or ()) if v is not None]
    items = getattr(headers, "items", None)
    if callable(items):
        return [str(v) for k, v in items() if str(k).lower() == target and v is not None]
    return []


def _is_loopback_ip(raw_ip: str | None) -> bool:
    if not isinstance(raw_ip, str):
        return False
    cleaned = raw_ip.strip()
    if not cleaned:
        return False
    try:
        addr = ipaddress.ip_address(cleaned)
    except ValueError:
        return False
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        return addr.ipv4_mapped.is_loopback
    return addr.is_loopback


def is_loopback_request(handler) -> bool:
    """判断请求是否来自本机回环地址。

    - 直连中转端口时：对端必须是回环地址，且不得带 X-Forwarded-For / X-Real-IP。
    - 经 server/front.py 本机端口转发时：front 会剥离外部伪造头并在确认为本机直连时写入
      X-Front-Local: 1 与 X-Real-IP，此时仍校验对端与 X-Real-IP 均为回环地址且无 X-Forwarded-For。
    """
    client = getattr(handler, "client_address", None)
    if not isinstance(client, (tuple, list)) or not client:
        return False
    if not _is_loopback_ip(client[0]):
        return False
    headers = getattr(handler, "headers", None)
    if any(v.strip() for v in _header_values(headers, "X-Forwarded-For")):
        return False
    front_local = [v.strip() for v in _header_values(headers, "X-Front-Local") if v.strip()]
    real_ips = [v.strip() for v in _header_values(headers, "X-Real-IP") if v.strip()]
    if front_local == ["1"]:
        return all(_is_loopback_ip(ip) for ip in real_ips)
    return not real_ips


def _parse_range(header_value: str | None, size: int):
    """解析单段 bytes Range 头。

    返回 None（未请求分段）、"bad"（格式非法或越界 -> 416），或闭区间 (start, end)。
    """
    if header_value is None:
        return None
    value = header_value.strip()
    if not value:
        return None
    match = _RANGE_RE.match(value)
    if match is None:
        return "bad"
    start_s, end_s = match.groups()
    if not start_s and not end_s:
        return "bad"
    if size <= 0:
        return "bad"
    if not start_s:
        suffix = int(end_s)
        if suffix <= 0:
            return "bad"
        return max(0, size - suffix), size - 1
    start = int(start_s)
    if start >= size:
        return "bad"
    if not end_s:
        return start, size - 1
    end = int(end_s)
    if start > end:
        return "bad"
    return start, min(end, size - 1)


def send_forbidden(handler, head_only: bool = False) -> None:
    """发送 403 仅限本机访问响应。"""
    body = b"" if head_only else json.dumps(
        {"ok": False, "error": "仅限本机访问"}, ensure_ascii=False
    ).encode("utf-8")
    handler.send_response(403)
    handler.send_header("Content-Type", "application/json; charset=utf-8")
    handler.send_header("Content-Length", str(len(body)))
    handler.send_header("Cache-Control", "no-store")
    handler.send_header("X-Content-Type-Options", "nosniff")
    handler.end_headers()
    if not head_only and body:
        try:
            handler.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            handler.close_connection = True


class LocalDropStore:
    """线程安全的本机视频文件临时令牌登记表。"""

    def __init__(
        self,
        max_entries: int = MAX_ENTRIES,
        ttl_seconds: float = TTL_SECONDS,
        clock=time.time,
    ):
        self.max_entries = max(1, int(max_entries))
        self.ttl_seconds = float(ttl_seconds)
        self.clock = clock
        self._lock = threading.Lock()
        self._entries: OrderedDict[str, dict] = OrderedDict()

    def _prune_locked(self, now: float) -> None:
        expired = [tok for tok, item in self._entries.items() if now >= item["expires_at"]]
        for tok in expired:
            del self._entries[tok]

    def register(self, path: str) -> dict:
        """校验并登记一个本机视频文件，返回可供本机播放器访问的信息。"""
        if not isinstance(path, str) or not path or not path.strip() or "\x00" in path:
            raise ValueError("文件路径无效")
        resolved = os.path.realpath(path)
        if "\x00" in resolved:
            raise ValueError("文件路径无效")
        try:
            st = os.stat(resolved)
        except OSError:
            raise ValueError("文件不存在或无法访问") from None
        if not stat.S_ISREG(st.st_mode):
            raise ValueError("只能打开普通视频文件")
        ext = os.path.splitext(resolved)[1].lower()
        if ext not in ALLOWED_EXTS:
            raise ValueError("不支持的视频格式")

        now = float(self.clock())
        token = secrets.token_urlsafe(24)
        entry = {
            "path": resolved,
            "name": os.path.basename(resolved),
            "size": st.st_size,
            "mtime": st.st_mtime,
            "mime": MIME_TYPES.get(ext, "application/octet-stream"),
            "created_at": now,
            "expires_at": now + self.ttl_seconds,
        }
        with self._lock:
            self._prune_locked(now)
            self._entries[token] = entry
            while len(self._entries) > self.max_entries:
                self._entries.popitem(last=False)

        return {
            "token": token,
            "name": entry["name"],
            "size": entry["size"],
            "mime": entry["mime"],
            "url": f"/tv{STREAM_PREFIX}{token}",
            "expires_at": entry["expires_at"],
        }

    def get(self, token: str) -> dict | None:
        """按令牌查询有效记录，过期或底层文件消失时自动移除并返回 None。"""
        if not isinstance(token, str) or not _TOKEN_RE.match(token):
            return None
        now = float(self.clock())
        with self._lock:
            self._prune_locked(now)
            entry = self._entries.get(token)
            if entry is None:
                return None
            snapshot = dict(entry)
        try:
            st = os.stat(snapshot["path"])
        except OSError:
            with self._lock:
                self._entries.pop(token, None)
            return None
        if not stat.S_ISREG(st.st_mode):
            with self._lock:
                self._entries.pop(token, None)
            return None
        snapshot["size"] = st.st_size
        snapshot["mtime"] = st.st_mtime
        return snapshot

    def serve_range(self, handler, token: str, head_only: bool = False) -> bool:
        """按 HTTP Range 流式输出已登记文件；令牌无效或文件不存在返回 False。"""
        entry = self.get(token)
        if entry is None:
            return False
        try:
            handle = open(entry["path"], "rb")
        except OSError:
            with self._lock:
                self._entries.pop(token, None)
            return False
        with handle:
            try:
                st = os.fstat(handle.fileno())
            except OSError:
                return False
            if not stat.S_ISREG(st.st_mode):
                with self._lock:
                    self._entries.pop(token, None)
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
            handler.send_header("Content-Type", entry["mime"])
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
