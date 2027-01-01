"""在线字幕搜索与下载（#2 Online Subtitle Search & Fetch）。

只在自建 / 电脑客户端提供；云端、访客和未登录一律 404。管理员配置接口要求 caller.role == "admin"。

    GET  /api/subtitles/config                   当前密钥是否已配置及是否管理员（从不返回密钥）
    POST /api/admin/subtitles/config             管理员保存或清空 opensubtitles_key / assrt_key
    GET  /api/subtitles/search?q=<title>[&lang=zh,en]
                                                 通过 OpenSubtitles v1 和/或 射手网(Assrt) 搜索在线字幕
    POST /api/subtitles/fetch                    {"provider": "opensubtitles"|"assrt", "file_id": "..."}
                                                 安全下载并转换为 WebVTT
"""

from __future__ import annotations

import http.client
import io
import ipaddress
import json
import os
import re
import secrets
import socket
import threading
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from collections.abc import Sequence
from pathlib import Path, PurePosixPath

from . import library

UA = "RooTV v0.4"
TIMEOUT_S = 10.0
MAX_BYTES = 2 * 1024 * 1024
BODY_LIMIT = 32 * 1024
KEY_MAX = 256
QUERY_MAX = 120
MAX_REDIRECTS = 5
MAX_ITEMS = 50
MAX_CUES = 10000

CONFIG_PATH = "/api/subtitles/config"
ADMIN_CONFIG_PATH = "/api/admin/subtitles/config"
SEARCH_PATH = "/api/subtitles/search"
FETCH_PATH = "/api/subtitles/fetch"

OS_KEY_FILE = "opensubtitles-key"
ASSRT_KEY_FILE = "assrt-key"

OS_BASE = "https://api.opensubtitles.com/api/v1"
ASSRT_BASE = "https://api.assrt.net/v1"

HINT_UNCONFIGURED = "请在下方配置 OpenSubtitles 或射手网(Assrt) API 密钥后搜索在线字幕"

_SAFE_FILE_ID = re.compile(r"^\d{1,20}$")
_SAFE_LANG = re.compile(r"^[a-zA-Z,\-]{1,40}$")
_CTRL_RE = re.compile(r"[\x00-\x1f\x7f]")
_SRT_TIME_RE = re.compile(r"(\d{1,2}:\d{2}:\d{2}),(\d{3})")
_ASS_TAG_RE = re.compile(r"\{[^}]*\}")
_ASS_DRAWING_RE = re.compile(r"\{[^}]*\\p[1-9][^}]*\}.*?(?:\{[^}]*\\p0[^}]*\}|$)")
_TIME_PARTS_RE = re.compile(r"^(?:(\d{1,3}):)?(\d{1,2}):(\d{1,2})(?:[.,](\d{1,3}))?$")
_SUB_EXTS = (".srt", ".ass", ".ssa", ".vtt")
_LOCAL_HOSTNAMES = frozenset({"localhost", "localhost.localdomain", "metadata.google.internal"})
_FAKE_IP_NET = ipaddress.ip_network("198.18.0.0/15")


# ---------------------------------------------------------------- 密钥存储

def _secrets_dir(state_dir: Path) -> Path:
    return Path(state_dir) / "secrets"


def _read_secret(path: Path) -> str:
    try:
        if not path.is_file():
            return ""
        data = path.read_text(encoding="utf-8")
    except OSError:
        return ""
    return data.strip()


def _write_secret(path: Path, value: str) -> None:
    parent = path.parent
    if not value:
        try:
            path.unlink()
        except FileNotFoundError:
            pass
        return
    parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(parent, 0o700)
    tmp = parent / f".{path.name}.{secrets.token_hex(4)}.tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(value)
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    except Exception:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise


def _clean_key(raw) -> str | None:
    if not isinstance(raw, str):
        return None
    val = raw.strip()
    if len(val) > KEY_MAX or _CTRL_RE.search(val):
        return None
    return val


# ---------------------------------------------------------------- HTTP 与 SSRF 守卫

def _read_body(handler, limit: int = BODY_LIMIT) -> dict | None:
    """读取 JSON 请求体（最大 limit 字节），并标记 handler._read_body = True。"""
    handler._read_body = True
    try:
        length = int(handler.headers.get("Content-Length") or "0")
    except (TypeError, ValueError):
        return None
    if length < 0 or length > limit:
        return None
    if length == 0:
        return {}
    try:
        raw = handler.rfile.read(length)
        data = json.loads(raw.decode("utf-8"))
    except (OSError, UnicodeDecodeError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _is_blocked_ip(addr: str | ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if isinstance(addr, str):
        if "%" in addr:
            return True
        try:
            addr = ipaddress.ip_address(addr)
        except ValueError:
            return True
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        return _is_blocked_ip(addr.ipv4_mapped)
    if (
        addr.is_loopback
        or addr.is_private
        or addr.is_link_local
        or addr.is_multicast
        or addr.is_reserved
        or addr.is_unspecified
    ):
        return True
    return not bool(addr.is_global)


def _is_public_ip(addr: str | ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    return not _is_blocked_ip(addr)


def _is_safe_download_url(url: str) -> bool:
    """严格 SSRF 守卫：仅允许 https://，无凭据，拒绝 loopback/private/link-local/multicast/reserved。"""
    if not isinstance(url, str) or not url or _CTRL_RE.search(url) or any(ch.isspace() for ch in url):
        return False
    try:
        parsed = urllib.parse.urlsplit(url)
    except ValueError:
        return False
    if parsed.scheme.lower() != "https":
        return False
    if parsed.username is not None or parsed.password is not None:
        return False
    host = (parsed.hostname or "").strip().rstrip(".").lower()
    if not host or "%" in host:
        return False
    if host in _LOCAL_HOSTNAMES or host.endswith(".localhost") or host.endswith(".local") or host.endswith(".internal"):
        return False
    try:
        port = parsed.port
    except ValueError:
        return False
    if port is not None and not (1 <= port <= 65535):
        return False
    try:
        addr = ipaddress.ip_address(host)
    except ValueError:
        return True
    return not _is_blocked_ip(addr)


def _resolve_public_ips(url: str, *, allow_fake_ip: bool = False) -> list[str]:
    """解析 URL 主机名并返回已验证的公网 IP 列表；任一解析结果受限时返回空列表。"""
    if not _is_safe_download_url(url):
        return []
    parsed = urllib.parse.urlsplit(url)
    host = (parsed.hostname or "").strip()
    if not host or "%" in host:
        return []
    try:
        literal = ipaddress.ip_address(host)
    except ValueError:
        literal = None
    if literal is not None:
        return [] if _is_blocked_ip(literal) else [str(literal)]
    try:
        infos = socket.getaddrinfo(host, parsed.port or 443, type=socket.SOCK_STREAM)
    except OSError:
        return []
    if not infos:
        return []
    ips: list[str] = []
    for info in infos:
        try:
            sockaddr = info[4]
            if not sockaddr:
                return []
            ip_str = str(sockaddr[0])
        except (IndexError, TypeError):
            return []
        if "%" in ip_str:
            return []
        try:
            addr = ipaddress.ip_address(ip_str)
        except ValueError:
            return []
        if allow_fake_ip and isinstance(addr, ipaddress.IPv4Address) and addr in _FAKE_IP_NET:
            norm = str(addr)
            if norm not in ips:
                ips.append(norm)
            continue
        if _is_blocked_ip(addr):
            return []
        norm = str(addr)
        if norm not in ips:
            ips.append(norm)
    return ips


def _host_resolves_public(url: str, *, allow_fake_ip: bool = False) -> bool:
    """在线下载前检查 DNS 解析结果均不是内网/回环/保留地址（代理模式下允许域名解析为 Fake-IP）。"""
    return bool(_resolve_public_ips(url, allow_fake_ip=allow_fake_ip))


_DEFAULT_HOST_RESOLVES_PUBLIC = _host_resolves_public


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class _PinnedHTTPSConnection(http.client.HTTPSConnection):
    """HTTPS connection pinned to pre-validated IP address(es) with original TLS SNI."""

    def __init__(self, host, port=None, *, pinned_ips: Sequence[str] | str = (), **kwargs):
        if isinstance(pinned_ips, str):
            ips = (pinned_ips,) if pinned_ips else ()
        else:
            ips = tuple(str(ip) for ip in pinned_ips if ip)
        self._pinned_ips = ips
        self._pinned_ip = ips[0] if ips else ""
        super().__init__(host, port=port, **kwargs)
        self._orig_host = self.host

    def connect(self):
        if not self._pinned_ips:
            raise OSError("未提供已验证的目标 IP")
        raw_sock = None
        last_err: OSError | None = None
        for ip in self._pinned_ips:
            try:
                raw_sock = socket.create_connection(
                    (ip, self.port),
                    self.timeout,
                    self.source_address,
                )
                break
            except OSError as err:
                last_err = err
        if raw_sock is None:
            assert last_err is not None
            raise last_err
        try:
            if self._tunnel_host:
                self.sock = raw_sock
                self._tunnel()
            server_hostname = self._tunnel_host if self._tunnel_host else self._orig_host
            self.sock = self._context.wrap_socket(raw_sock, server_hostname=server_hostname)
        except BaseException:
            raw_sock.close()
            raise


class _PinnedHTTPSHandler(urllib.request.HTTPSHandler):
    """HTTPS handler connecting strictly to validated global IP(s) to stop DNS rebinding."""

    def __init__(self, pinned_ips: Sequence[str] | str, context=None):
        super().__init__(context=context)
        if isinstance(pinned_ips, str):
            ips = (pinned_ips,) if pinned_ips else ()
        else:
            ips = tuple(str(ip) for ip in pinned_ips if ip)
        self._pinned_ips = ips
        self._pinned_ip = ips[0] if ips else ""

    def https_open(self, req):
        pinned_ips = self._pinned_ips

        def _factory(host, **kwargs):
            return _PinnedHTTPSConnection(host, pinned_ips=pinned_ips, **kwargs)

        return self.do_open(_factory, req, context=self._context)


def _build_opener(proxy: str, pinned_ips: Sequence[str] = ()) -> urllib.request.OpenerDirector:
    handlers: list = [_NoRedirect()]
    if proxy:
        handlers.append(urllib.request.ProxyHandler({"http": proxy, "https": proxy}))
    else:
        handlers.append(urllib.request.ProxyHandler({}))
        if pinned_ips:
            handlers.append(_PinnedHTTPSHandler(pinned_ips))
    return urllib.request.build_opener(*handlers)


def _prepare_hop_opener(url: str, proxy: str, *, blocked_msg: str) -> urllib.request.OpenerDirector:
    if proxy:
        if not _host_resolves_public(url, allow_fake_ip=True):
            raise ValueError(blocked_msg)
        return _build_opener(proxy)
    if _host_resolves_public is not _DEFAULT_HOST_RESOLVES_PUBLIC:
        if not _host_resolves_public(url):
            raise ValueError(blocked_msg)
    ips = _resolve_public_ips(url, allow_fake_ip=False)
    if not ips:
        raise ValueError(blocked_msg)
    return _build_opener("", pinned_ips=ips)


def _read_capped(resp, limit: int = MAX_BYTES) -> bytes:
    data = resp.read(limit + 1)
    if len(data) > limit:
        raise ValueError("响应内容超过大小限制")
    return data


def _default_fetch_json(relay, method: str, url: str, headers: dict, body: bytes | None = None) -> dict:
    proxy = library._proxy(relay)
    cur_url = url
    cur_method = method
    cur_body = body
    for hop in range(MAX_REDIRECTS + 1):
        if not _is_safe_download_url(cur_url):
            raise ValueError("不安全的跳转地址" if hop else "不安全的请求地址")
        opener = _prepare_hop_opener(
            cur_url,
            proxy,
            blocked_msg="跳转地址解析到受限网络" if hop else "请求地址解析到受限网络",
        )
        req = urllib.request.Request(cur_url, data=cur_body, headers=headers, method=cur_method)
        try:
            with opener.open(req, timeout=TIMEOUT_S) as resp:
                raw = _read_capped(resp, MAX_BYTES)
                parsed = json.loads(raw.decode("utf-8", errors="replace"))
                return parsed if isinstance(parsed, dict) else {}
        except urllib.error.HTTPError as err:
            try:
                if err.code in (301, 302, 303, 307, 308):
                    loc = (err.headers.get("Location") if err.headers else "") or ""
                    nxt = urllib.parse.urljoin(cur_url, loc)
                    if not loc or not _is_safe_download_url(nxt):
                        raise ValueError("不安全的跳转地址") from None
                    if err.code in (301, 302, 303) and cur_method != "GET":
                        cur_method = "GET"
                        cur_body = None
                    cur_url = nxt
                    continue
                raise
            finally:
                err.close()
    raise ValueError("跳转次数过多")


def _default_download_bytes(relay, url: str) -> bytes:
    proxy = library._proxy(relay)
    cur_url = url
    for hop in range(MAX_REDIRECTS + 1):
        if not _is_safe_download_url(cur_url):
            raise ValueError("不安全的跳转地址" if hop else "不安全的下载地址")
        opener = _prepare_hop_opener(
            cur_url,
            proxy,
            blocked_msg="跳转地址解析到受限网络" if hop else "下载地址解析到受限网络",
        )
        req = urllib.request.Request(cur_url, headers={"User-Agent": UA}, method="GET")
        try:
            with opener.open(req, timeout=TIMEOUT_S) as resp:
                return _read_capped(resp, MAX_BYTES)
        except urllib.error.HTTPError as err:
            try:
                if err.code in (301, 302, 303, 307, 308):
                    loc = (err.headers.get("Location") if err.headers else "") or ""
                    nxt = urllib.parse.urljoin(cur_url, loc)
                    if not loc or not _is_safe_download_url(nxt):
                        raise ValueError("不安全的跳转地址") from None
                    cur_url = nxt
                    continue
                raise
            finally:
                err.close()
    raise ValueError("跳转次数过多")


# ---------------------------------------------------------------- 字幕纯函数

def decode_subtitle_bytes(raw: bytes) -> str:
    """BOM 感知解码：UTF-8 BOM / UTF-16LE BOM / UTF-16BE BOM / 严格 UTF-8 / gb18030 回退。"""
    if raw.startswith(b"\xef\xbb\xbf"):
        return raw[3:].decode("utf-8", errors="replace")
    if raw.startswith(b"\xff\xfe"):
        return raw[2:].decode("utf-16-le", errors="replace")
    if raw.startswith(b"\xfe\xff"):
        return raw[2:].decode("utf-16-be", errors="replace")
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("gb18030", errors="replace")


def _norm_nl(text: str) -> str:
    return text.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")


def _parse_seconds(stamp: str) -> float:
    m = _TIME_PARTS_RE.match(stamp.strip())
    if not m:
        raise ValueError("bad timestamp")
    h = int(m.group(1) or 0)
    mi = int(m.group(2))
    s = int(m.group(3))
    frac = m.group(4) or ""
    ms = int(frac.ljust(3, "0")[:3]) if frac else 0
    return h * 3600.0 + mi * 60.0 + s + ms / 1000.0


def _format_vtt_time(seconds: float) -> str:
    total_ms = max(0, int(round(seconds * 1000.0)))
    h, rem = divmod(total_ms, 3_600_000)
    m, rem = divmod(rem, 60_000)
    s, ms = divmod(rem, 1000)
    return f"{h:02d}:{m:02d}:{s:02d}.{ms:03d}"


def srt_to_vtt(text: str) -> str:
    """将 SRT 文本转换为 WebVTT。"""
    norm = _norm_nl(text)
    lines = []
    for line in norm.split("\n"):
        if "-->" in line:
            line = _SRT_TIME_RE.sub(lambda m: f"{m.group(1)}.{m.group(2)}", line)
        lines.append(line)
    body = "\n".join(lines).strip()
    if body.startswith("WEBVTT"):
        return body + "\n"
    return f"WEBVTT\n\n{body}\n" if body else "WEBVTT\n\n"


def ass_to_vtt(text: str) -> str:
    """解析 ASS/SSA 的 [Events] Format:/Dialogue: 并转为 WebVTT。"""
    norm = _norm_nl(text)
    in_events = False
    saw_events_header = False
    fields: list[str] | None = None
    cues: list[tuple[float, float, str]] = []

    for raw_line in norm.split("\n"):
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith("[") and line.endswith("]"):
            section = line[1:-1].strip().lower()
            in_events = section == "events"
            if in_events:
                saw_events_header = True
                fields = None
            continue
        if saw_events_header and not in_events:
            continue
        low = line.lower()
        if low.startswith("format:") and fields is None:
            fields = [f.strip().lower() for f in line.split(":", 1)[1].split(",")]
            continue
        if not low.startswith("dialogue:") or not fields or "text" not in fields:
            continue
        values = line.split(":", 1)[1].split(",", len(fields) - 1)
        if len(values) < len(fields):
            continue
        row = dict(zip(fields, (v.strip() for v in values)))
        try:
            start = _parse_seconds(row.get("start", ""))
            end = _parse_seconds(row.get("end", ""))
        except ValueError:
            continue
        if end <= start:
            continue
        body = _ASS_DRAWING_RE.sub("", row.get("text", ""))
        body = _ASS_TAG_RE.sub("", body)
        body = body.replace("\\N", "\n").replace("\\n", "\n").replace("\\h", " ")
        cleaned_lines = [part.strip() for part in body.split("\n") if part.strip()]
        cleaned = "\n".join(cleaned_lines)
        if not cleaned:
            continue
        cues.append((start, end, cleaned))
        if len(cues) >= MAX_CUES:
            break

    cues.sort(key=lambda c: (c[0], c[1]))
    out = ["WEBVTT", ""]
    for start, end, body in cues:
        out.append(f"{_format_vtt_time(start)} --> {_format_vtt_time(end)}")
        out.append(body)
        out.append("")
    return "\n".join(out) + "\n"


def normalize_to_vtt(raw: bytes, filename: str = "") -> str:
    """自动识别 VTT / ASS / SSA / SRT 并输出合法 WebVTT。"""
    text = decode_subtitle_bytes(raw)
    norm = _norm_nl(text)
    stripped = norm.lstrip()
    ext = PurePosixPath((filename or "").replace("\\", "/")).suffix.lower()
    if stripped.startswith("WEBVTT"):
        return stripped.rstrip() + "\n"
    if ext in (".ass", ".ssa") or "[Events]" in norm or "[Script Info]" in norm or "\nDialogue:" in norm or stripped.startswith("Dialogue:"):
        return ass_to_vtt(norm)
    return srt_to_vtt(norm)


def _is_safe_zip_entry(name: str) -> bool:
    if not name or "\x00" in name:
        return False
    posix = name.replace("\\", "/")
    if posix.startswith("/") or posix.startswith("\\"):
        return False
    if len(posix) >= 2 and posix[1] == ":" and posix[0].isalpha():
        return False
    parts = PurePosixPath(posix).parts
    if any(p in ("..", ".") for p in parts):
        return False
    if any(p.lower() == "__macosx" for p in parts):
        return False
    basename = PurePosixPath(posix).name
    if not basename or basename.startswith("._"):
        return False
    return True


def extract_subtitle_from_zip(raw: bytes, max_bytes: int = MAX_BYTES) -> tuple[str, bytes] | None:
    """安全从内存 ZIP 中提取最佳字幕文件，防 zip-slip / 符号链接 / __MACOSX / zip bomb。"""
    if not isinstance(raw, (bytes, bytearray)) or not raw:
        return None
    try:
        zf = zipfile.ZipFile(io.BytesIO(raw))
    except (zipfile.BadZipFile, OSError, ValueError):
        return None
    with zf:
        candidates: list[tuple[int, int, str, zipfile.ZipInfo]] = []
        for idx, info in enumerate(zf.infolist()):
            if info.is_dir():
                continue
            # Reject symlinks (Unix S_IFLNK = 0o120000)
            if ((info.external_attr >> 16) & 0o170000) == 0o120000:
                continue
            if not _is_safe_zip_entry(info.filename):
                continue
            posix = info.filename.replace("\\", "/")
            basename = PurePosixPath(posix).name
            ext = PurePosixPath(basename).suffix.lower()
            if ext not in _SUB_EXTS:
                continue
            if info.file_size < 0 or info.file_size > max_bytes:
                continue
            pref = _SUB_EXTS.index(ext)
            candidates.append((pref, idx, basename, info))
        candidates.sort(key=lambda c: (c[0], c[1]))
        for _pref, _idx, basename, info in candidates:
            try:
                with zf.open(info, "r") as handle:
                    data = handle.read(max_bytes + 1)
            except (OSError, RuntimeError, zipfile.BadZipFile, ValueError):
                continue
            if 0 < len(data) <= max_bytes:
                return (basename, data)
    return None


def _safe_filename(name: str, fallback: str = "subtitle.vtt") -> str:
    base = PurePosixPath((name or "").replace("\\", "/")).name
    base = _CTRL_RE.sub("", base).strip(" .")
    if not base:
        return fallback
    return base[:120]


def _safe_int(value) -> int:
    try:
        return max(0, int(value or 0))
    except (TypeError, ValueError):
        return 0


# ---------------------------------------------------------------- 服务类

class SubSearch:
    def __init__(self, relay, state_dir: Path, *, fetch_fn=None, download_fn=None):
        self.relay = relay
        self.secrets_dir = _secrets_dir(state_dir)
        self.os_key_path = self.secrets_dir / OS_KEY_FILE
        self.assrt_key_path = self.secrets_dir / ASSRT_KEY_FILE
        self._lock = threading.RLock()
        self.fetch_fn = fetch_fn
        self.download_fn = download_fn

    def _os_key(self) -> str:
        with self._lock:
            return _read_secret(self.os_key_path)

    def _assrt_key(self) -> str:
        with self._lock:
            return _read_secret(self.assrt_key_path)

    def _fetch_json(self, method: str, url: str, headers: dict, body: bytes | None = None) -> dict:
        if self.fetch_fn is not None:
            res = self.fetch_fn(method, url, headers, body)
            if isinstance(res, (bytes, bytearray)):
                res = json.loads(res.decode("utf-8", errors="replace"))
            elif isinstance(res, str):
                res = json.loads(res)
            return res if isinstance(res, dict) else {}
        return _default_fetch_json(self.relay, method, url, headers, body)

    def _download_bytes(self, url: str) -> bytes:
        if not _is_safe_download_url(url):
            raise ValueError("不安全的下载地址")
        if self.download_fn is not None:
            data = self.download_fn(url)
            if len(data) > MAX_BYTES:
                raise ValueError("字幕文件过大")
            return data
        return _default_download_bytes(self.relay, url)

    def config_view(self, caller) -> dict:
        return {
            "ok": True,
            "opensubtitles_set": bool(self._os_key()),
            "assrt_set": bool(self._assrt_key()),
            "admin": getattr(caller, "role", "") == "admin",
        }

    def set_config(self, caller, body: dict) -> tuple[int, dict]:
        if getattr(caller, "role", "") != "admin":
            return 403, {"ok": False, "error": "需要管理员权限"}
        if not isinstance(body, dict):
            return 400, {"ok": False, "error": "请求格式不对"}
        with self._lock:
            if "opensubtitles_key" in body:
                key = _clean_key(body["opensubtitles_key"])
                if key is None:
                    return 400, {"ok": False, "error": "OpenSubtitles 密钥格式无效"}
                _write_secret(self.os_key_path, key)
            if "assrt_key" in body:
                key = _clean_key(body["assrt_key"])
                if key is None:
                    return 400, {"ok": False, "error": "射手网(Assrt) 密钥格式无效"}
                _write_secret(self.assrt_key_path, key)
            return 200, {
                "ok": True,
                "opensubtitles_set": bool(_read_secret(self.os_key_path)),
                "assrt_set": bool(_read_secret(self.assrt_key_path)),
            }

    def _search_opensubtitles(self, key: str, query: str, lang: str) -> list[dict]:
        params = {"query": query}
        if lang and _SAFE_LANG.match(lang):
            params["languages"] = lang.lower()
        url = f"{OS_BASE}/subtitles?{urllib.parse.urlencode(params)}"
        headers = {"Api-Key": key, "User-Agent": UA, "Accept": "application/json"}
        data = self._fetch_json("GET", url, headers, None)
        rows = data.get("data") if isinstance(data.get("data"), list) else []
        out: list[dict] = []
        for entry in rows:
            if not isinstance(entry, dict):
                continue
            attrs = entry.get("attributes") if isinstance(entry.get("attributes"), dict) else {}
            files = attrs.get("files") if isinstance(attrs.get("files"), list) else []
            first = files[0] if files and isinstance(files[0], dict) else {}
            fid = str(first.get("file_id") or "").strip()
            if not _SAFE_FILE_ID.match(fid):
                continue
            fname = str(first.get("file_name") or "").strip()
            title = str(attrs.get("release") or fname or query).strip()[:160]
            ext = PurePosixPath(fname.replace("\\", "/")).suffix.lstrip(".").lower()
            out.append({
                "id": f"os:{fid}",
                "provider": "opensubtitles",
                "title": title,
                "lang": str(attrs.get("language") or "")[:20],
                "format": ext or "srt",
                "downloads": _safe_int(attrs.get("download_count")),
                "file_id": fid,
            })
        return out

    def _search_assrt(self, key: str, query: str) -> list[dict]:
        params = {"token": key, "q": query}
        url = f"{ASSRT_BASE}/sub/search?{urllib.parse.urlencode(params)}"
        headers = {"User-Agent": UA, "Accept": "application/json"}
        data = self._fetch_json("GET", url, headers, None)
        sub_obj = data.get("sub") if isinstance(data.get("sub"), dict) else {}
        rows = sub_obj.get("subs") if isinstance(sub_obj.get("subs"), list) else []
        out: list[dict] = []
        for entry in rows:
            if not isinstance(entry, dict):
                continue
            sid = str(entry.get("id") or "").strip()
            if not _SAFE_FILE_ID.match(sid):
                continue
            title = str(entry.get("native_name") or entry.get("videoname") or entry.get("filename") or query).strip()[:160]
            lang_obj = entry.get("lang")
            if isinstance(lang_obj, dict):
                lang = str(lang_obj.get("desc") or "").strip()[:20]
            else:
                lang = str(lang_obj or "").strip()[:20]
            fmt = str(entry.get("subtype") or "").strip().lower()
            if not fmt:
                fn = str(entry.get("filename") or "")
                fmt = PurePosixPath(fn.replace("\\", "/")).suffix.lstrip(".").lower() or "srt"
            out.append({
                "id": f"assrt:{sid}",
                "provider": "assrt",
                "title": title,
                "lang": lang,
                "format": fmt[:12],
                "downloads": _safe_int(entry.get("vote_score") or entry.get("down_count") or entry.get("downloads")),
                "file_id": sid,
            })
        return out

    def search(self, query: str, lang: str = "") -> tuple[int, dict]:
        q = _CTRL_RE.sub("", str(query or "")).strip()[:QUERY_MAX]
        if not q:
            return 400, {"ok": False, "error": "请输入搜索关键词"}
        os_key = self._os_key()
        assrt_key = self._assrt_key()
        if not os_key and not assrt_key:
            return 200, {"ok": True, "configured": False, "items": [], "hint": HINT_UNCONFIGURED}
        items: list[dict] = []
        notes: list[str] = []
        if os_key:
            try:
                items.extend(self._search_opensubtitles(os_key, q, str(lang or "").strip()))
            except Exception as err:  # noqa: BLE001
                notes.append(f"OpenSubtitles 搜索失败（{type(err).__name__}）")
        if assrt_key:
            try:
                items.extend(self._search_assrt(assrt_key, q))
            except Exception as err:  # noqa: BLE001
                notes.append(f"射手网搜索失败（{type(err).__name__}）")
        return 200, {"ok": True, "configured": True, "items": items[:MAX_ITEMS], "notes": notes}

    def fetch(self, body: dict) -> tuple[int, dict]:
        if not isinstance(body, dict):
            return 400, {"ok": False, "error": "请求格式不对"}
        provider = str(body.get("provider") or "").strip().lower()
        file_id = str(body.get("file_id") or "").strip()
        if provider not in ("opensubtitles", "assrt") or not _SAFE_FILE_ID.match(file_id):
            return 400, {"ok": False, "error": "字幕来源或编号无效"}

        if provider == "opensubtitles":
            key = self._os_key()
            if not key:
                return 400, {"ok": False, "error": "尚未配置 OpenSubtitles API 密钥"}
            headers = {
                "Api-Key": key,
                "User-Agent": UA,
                "Content-Type": "application/json",
                "Accept": "application/json",
            }
            payload = json.dumps({"file_id": int(file_id)}).encode("utf-8")
            try:
                meta = self._fetch_json("POST", f"{OS_BASE}/download", headers, payload)
            except Exception as err:  # noqa: BLE001
                return 502, {"ok": False, "error": f"OpenSubtitles 获取下载地址失败（{type(err).__name__}）"}
            dl_url = str(meta.get("link") or "").strip()
            file_name = str(meta.get("file_name") or f"subtitle-{file_id}.srt")
            if not _is_safe_download_url(dl_url):
                return 400, {"ok": False, "error": "返回的下载地址不安全或无效"}
            try:
                raw = self._download_bytes(dl_url)
            except Exception as err:  # noqa: BLE001
                return 502, {"ok": False, "error": f"字幕下载失败（{type(err).__name__}）"}
            vtt = normalize_to_vtt(raw, file_name)
            return 200, {"ok": True, "name": _safe_filename(file_name), "vtt": vtt}

        # assrt
        key = self._assrt_key()
        if not key:
            return 400, {"ok": False, "error": "尚未配置射手网(Assrt) API 密钥"}
        params = {"token": key, "id": file_id}
        headers = {"User-Agent": UA, "Accept": "application/json"}
        try:
            meta = self._fetch_json("GET", f"{ASSRT_BASE}/sub/detail?{urllib.parse.urlencode(params)}", headers, None)
        except Exception as err:  # noqa: BLE001
            return 502, {"ok": False, "error": f"射手网获取详情失败（{type(err).__name__}）"}
        sub_obj = meta.get("sub") if isinstance(meta.get("sub"), dict) else {}
        subs = sub_obj.get("subs") if isinstance(sub_obj.get("subs"), list) else []
        first = subs[0] if subs and isinstance(subs[0], dict) else {}
        dl_url = str(first.get("url") or "").strip()
        file_name = str(first.get("filename") or f"subtitle-{file_id}.srt")
        if not dl_url:
            flist = first.get("filelist") if isinstance(first.get("filelist"), list) else []
            f0 = flist[0] if flist and isinstance(flist[0], dict) else {}
            dl_url = str(f0.get("url") or "").strip()
            file_name = str(f0.get("f") or file_name)
        if not _is_safe_download_url(dl_url):
            return 400, {"ok": False, "error": "返回的下载地址不安全或无效"}
        try:
            raw = self._download_bytes(dl_url)
        except Exception as err:  # noqa: BLE001
            return 502, {"ok": False, "error": f"字幕下载失败（{type(err).__name__}）"}
        is_zip = file_name.lower().endswith(".zip") or raw[:4] in (b"PK\x03\x04", b"PK\x05\x06")
        if is_zip:
            extracted = extract_subtitle_from_zip(raw, MAX_BYTES)
            if extracted is None:
                return 400, {"ok": False, "error": "压缩包中未找到安全可用的字幕文件"}
            file_name, raw = extracted
        vtt = normalize_to_vtt(raw, file_name)
        return 200, {"ok": True, "name": _safe_filename(file_name), "vtt": vtt}


# ---------------------------------------------------------------- web.py 转过来的请求

def attach(relay) -> SubSearch | None:
    if getattr(relay, "selfhost", None) is None or getattr(relay, "accounts", None) is None:
        return None
    svc = SubSearch(relay, Path(relay.accounts.path).parent)
    relay.subsearch = svc
    return svc


def caller_of(handler, relay):
    if getattr(relay, "subsearch", None) is None:
        return None
    caller = handler._caller()
    if caller is None or caller.guest or caller.user is None:
        return None
    return caller


def get(handler, relay, path: str) -> bool:
    if path not in (CONFIG_PATH, SEARCH_PATH):
        return False
    caller = caller_of(handler, relay)
    if caller is None:
        handler._not_found()
        return True
    svc = relay.subsearch
    if path == CONFIG_PATH:
        handler._json(svc.config_view(caller))
    else:
        query = handler._query()
        code, ans = svc.search(query.get("q") or "", query.get("lang") or "")
        handler._json(ans, code)
    return True


def post(handler, relay, path: str) -> bool:
    if path not in (ADMIN_CONFIG_PATH, FETCH_PATH):
        return False
    body = _read_body(handler)
    caller = caller_of(handler, relay)
    if caller is None:
        handler._not_found()
        return True
    if path == ADMIN_CONFIG_PATH and getattr(caller, "role", "") != "admin":
        handler._json({"ok": False, "error": "需要管理员权限"}, 403)
        return True
    if body is None:
        handler._json({"ok": False, "error": "请求格式不对"}, 400)
        return True
    svc = relay.subsearch
    if path == ADMIN_CONFIG_PATH:
        code, ans = svc.set_config(caller, body)
        handler._json(ans, code)
    else:
        code, ans = svc.fetch(body)
        handler._json(ans, code)
    return True
