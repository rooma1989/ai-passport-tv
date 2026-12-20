"""其他网站的视频（A1）：粘贴 yt-dlp 认得的任意视频网址，在电脑上放、投到小电视。

设计：docs/superpowers/specs/2026-11-05-web-sources-design.md。只在家庭服务器、电脑客户端的 YouTube 本机模式下有
（解析靠本机的 yt-dlp 节点 ytnode.py 的 /web/*）；精简版、云端没有。

边界：只认 yt-dlp 有专门解析器的普通视频网页（节点拒绝 generic 解析器）；本机、内网地址一律不收；有 DRM 的照实说、
不重试；不认「苹果CMS 采集接口」那类资源站。

    GET  /api/websites/info?url=        家人：解析一个网址（视频 → 标题、时长；列表 → 里面的视频），访客 404
    GET  /api/websites/thumb?u=         家人：封面图（电脑版的 CSP 只许本站的图片）。只取刚才解析时节点给过的封面地址
                                        （THUMBS_MAX 个，不收别的地址：不能拿它去访问任意网址），只要图片、至多 THUMB_MAX 字节
    GET  /api/websites/settings         管理员：每个站的 cookies（有没有、几条、什么时候导入）和代理
    POST /api/websites/cookies          管理员：{"site" 或 "url", "text": cookies.txt}：只留这个站的条目，存成 0600
    POST /api/websites/cookies/delete   管理员：{"site"}
    POST /api/websites/proxy            管理员：{"site", "proxy": "direct" | "youtube"}

站点的设置在数据目录的 websites/ 里：cookies/<站>.txt、sites.json（{"<站>": {"proxy": "youtube"}}，没写的直连）。
节点每次调用时现读，改了不用重启。cookies 的内容从不进日志、不进回答；日志里只写站名，不写完整网址和媒体地址。
"""

from __future__ import annotations

import collections
import hashlib
import hmac
import html as html_lib
import http.server
import ipaddress
import json
import os
import re
import secrets
import socketserver
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from . import vod, ytvod
from .bilibili import SourceError
from .state import Video
from .youtube import NodeError, StreamProc, YouTube

PREFIX = "/api/websites/"
URL_MAX = 2000
BODY_MAX = 512 * 1024
COOKIES_MAX = 400 * 1024
INFO_TIMEOUT_S = 90
FORMATS_TIMEOUT_S = 90
STREAM_TIMEOUT_S = 60
PROXIES = ("direct", "youtube")
# 封面：记住最近解析出来的这么多个封面地址，只给这些做代理；一张至多这么大、等这么久。
THUMBS_MAX = 2000
THUMB_MAX = 2 * 1024 * 1024
THUMB_TIMEOUT_S = 10
THUMB_TYPES = ("image/jpeg", "image/png", "image/webp", "image/gif", "image/avif")
_SITE = re.compile(r"^[a-z0-9-]+(?:\.[a-z0-9-]+)+$")
# 分享文字里的网址：一定要带 http(s)://（不像 B 站那样认裸的域名，免得把随便一个词当成网站）。
_URL = re.compile(r"https?://[^\s<>\"'，。、！？；：“”‘’（）【】《》]+", re.IGNORECASE)
# 这些后缀下面一层才是站名（xxx.com.cn 的站是 xxx.com.cn）。
_SECOND_LEVEL = ("com", "net", "org", "gov", "edu", "co", "ac")
_LOCAL_SUFFIXES = (".local", ".lan", ".localhost", ".internal", ".home", ".arpa")
_BILIBILI = ("bilibili.com", "b23.tv")
_YOUTUBE = ("youtube.com", "youtu.be")
COOKIE_HEADER = "# Netscape HTTP Cookie File\n# 小鼠电视：只留了这个网站的条目。不要发给别人。\n"

# 节点归好类的错误（ytnode.web_error）→ 给人看的话。
MESSAGES = {
    "drm": "这个视频有版权加密（DRM），放不了",
    "login": "这个网站要登录：请管理员在「设置 → 网站」导入它的 cookies（可能过期了）",
    "unsupported": "这个网址不支持（只认 yt-dlp 能解析的视频网站、视频直链 .m3u8/.mp4，或常规 HTML5 视频页）",
    "antibot": "这个网站开启了人机验证（Cloudflare），无法自动解析；如果能拿到视频直链（.m3u8 / .mp4），可以直接粘贴添加",
    "gone": "这个视频看不了（可能删了、私享或者要会员）",
    "geo": "这个视频有地区限制，这里放不了",
    "busy": "解析器正忙，过几秒再试",
    "slow": "网站回答太慢，稍后再试",
    "missing": "解析组件还没装好：请管理员到「设置 → YouTube」安装",
    "list": "这是一个列表（作者页或播放列表）：到「网站」页粘贴它，挑里面的视频放",
    "error": "这个网站暂时取不到，稍后再试",
}
PERMANENT = ("drm", "unsupported", "gone", "geo", "antibot")
DIRECT_MEDIA_EXTS = (".m3u8", ".mp4", ".webm", ".m4v", ".mov", ".mkv", ".flv")
HTML_SNIFF_MAX = 512 * 1024
M3U8_PROBE_MAX = 2 * 1024 * 1024
MIN_TRUSTED_HLS_DURATION = 15
HTML_SNIFF_TIMEOUT_S = 10.0
WEB_LIBRARY_MAX = 500
WEB_CHANNELS = ("movie", "series", "anime", "video")
_WEB_UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
           "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36")
_ANTIBOT_MARKERS = (
    "challenges.cloudflare.com",
    '"provider":"cloudflare"',
    '"provider": "cloudflare"',
    "cf-turnstile",
    "cf-browser-verification",
    "just a moment...",
)


# ---- 网址 ----

def first_url(text: str) -> str:
    """分享文字里的第一个 http(s) 网址（去掉末尾的标点）；没有时空串。"""
    found = _URL.search(text or "")
    return found.group(0).rstrip(".,;:!?)]}>") if found else ""


def _host_in(host: str, domains) -> bool:
    return any(host == d or host.endswith("." + d) for d in domains)


def is_web_link(text: str) -> bool:
    """有网址，而且不是 B 站、YouTube（它们有自己的客户端）。"""
    url = first_url(text)
    if not url:
        return False
    try:
        host = (urllib.parse.urlsplit(url).hostname or "").lower()
    except ValueError:
        return False
    return bool(host) and not _host_in(host, _BILIBILI) and not _host_in(host, _YOUTUBE)


def _local_host(host: str) -> bool:
    try:
        address = ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        return host == "localhost" or "." not in host or host.endswith(_LOCAL_SUFFIXES)
    return not address.is_global


def safe_url(text: str) -> str | None:
    """能交给节点的网址：http/https、有主机、不是本机或内网（字面的 IP、localhost、.local 之类），不太长；
    规范化（主机小写、去掉 #…）后返回，不行就 None。不查 DNS：代理软件的 fake-IP 会把所有域名都解析成内网段。"""
    url = first_url(text) if not (text or "").lower().startswith(("http://", "https://")) else (text or "").strip()
    if not url or len(url) > URL_MAX or any(ord(ch) < 33 for ch in url):
        return None
    try:
        parts = urllib.parse.urlsplit(url)
        host = (parts.hostname or "").lower()
        port = parts.port
    except ValueError:
        return None
    if parts.scheme.lower() not in ("http", "https") or not host or parts.username or parts.password \
            or _local_host(host):
        return None
    netloc = host if port is None else f"{host}:{port}"
    if ":" in host:
        netloc = f"[{host}]" if port is None else f"[{host}]:{port}"
    return urllib.parse.urlunsplit((parts.scheme.lower(), netloc, parts.path or "/", parts.query, ""))


def site_key(url: str) -> str:
    """站点的键：主机的最后两段（xxx.com.cn、xxx.co.uk 这种取三段）；看不懂时空串。"""
    try:
        host = (urllib.parse.urlsplit(url).hostname or "").lower().strip(".")
    except ValueError:
        return ""
    labels = [label for label in host.split(".") if label]
    if len(labels) < 2 or not _SITE.match(host) or labels[-1].isdigit():
        return ""
    take = 3 if len(labels) >= 3 and len(labels[-1]) == 2 and labels[-2] in _SECOND_LEVEL else 2
    return ".".join(labels[-take:])


def clean_site(text: str) -> str:
    """页面给的站名（"youku.com"）或网址 → 站点的键；不像站名时空串。"""
    text = (text or "").strip().lower()
    if "://" in text:
        return site_key(text)
    return site_key("https://" + text) if _SITE.match(text) else ""


def is_direct_media_url(url: str) -> str:
    """网址路径是否直接指向媒体文件（.m3u8 / .mp4 等）：返回 "hls" 或扩展名，不是则返回空串。"""
    try:
        path = (urllib.parse.urlsplit(url).path or "").lower()
    except ValueError:
        return ""
    if path.endswith(".m3u8"):
        return "hls"
    for ext in DIRECT_MEDIA_EXTS:
        if ext != ".m3u8" and path.endswith(ext):
            return ext.lstrip(".")
    return ""


def _title_from_url(url: str) -> str:
    try:
        parts = urllib.parse.urlsplit(url)
        tail = urllib.parse.unquote(parts.path.rstrip("/").rsplit("/", 1)[-1])
        stem = os.path.splitext(tail)[0].strip()
        if stem and stem.lower() not in ("index", "playlist", "master", "play"):
            return stem[:120]
        return site_key(url) or parts.hostname or url
    except ValueError:
        return url


def _direct_media_info(url: str, title: str = "", thumb: str = "", referer: str = "",
                       user_agent: str = "", kind: str = "", duration: int = 0) -> dict | None:
    resolved_kind = kind if kind in ("hls", "mp4", "webm", "m4v", "mov", "mkv", "flv") else is_direct_media_url(url)
    if not resolved_kind:
        return None
    headers = {"User-Agent": user_agent or _WEB_UA}
    ref = safe_url(referer) if referer else None
    if ref:
        headers["Referer"] = ref
    site_ref = ref or url
    if resolved_kind == "hls":
        fmt = {"format_id": "hls-direct", "url": url, "protocol": "m3u8_native",
               "vcodec": "avc1", "acodec": "mp4a", "ext": "mp4", "headers": headers}
    else:
        fmt = {"format_id": "http-direct", "url": url, "protocol": "https",
               "vcodec": "avc1", "acodec": "mp4a", "ext": resolved_kind, "headers": headers}
    dur = max(0, int(duration or 0))
    return {
        "kind": "video",
        "id": url,
        "title": (title or _title_from_url(site_ref))[:120],
        "duration": dur,
        "thumb": thumb,
        "uploader": site_key(site_ref),
        "site": site_key(site_ref),
        "format_id": fmt["format_id"],
        "formats": [fmt],
    }


def _origin_of(referer: str) -> str:
    cleaned = safe_url(referer) if referer else None
    if cleaned is None:
        return ""
    parts = urllib.parse.urlparse(cleaned)
    return f"{parts.scheme}://{parts.netloc}" if parts.scheme and parts.netloc else ""


def probe_m3u8_duration(url: str, *, referer: str = "", user_agent: str = "", proxy: str = "",
                        timeout: float = 4.0, opener=None) -> int:
    """读取 m3u8 列表估算点播总时长（秒）；主列表自动跟一跳到第一条子列表，直播短窗口/读不到返回 0。"""
    cleaned = safe_url(url)
    if cleaned is None:
        return 0
    if opener is None:
        handlers = urllib.request.ProxyHandler({"http": proxy, "https": proxy} if proxy else {})
        opener = urllib.request.build_opener(handlers).open
    hdrs = {"User-Agent": user_agent or _WEB_UA}
    ref = safe_url(referer) if referer else None
    if ref:
        hdrs["Referer"] = ref
        origin = _origin_of(ref)
        if origin:
            hdrs["Origin"] = origin

    def fetch_text(target: str) -> str:
        req = urllib.request.Request(target, headers=hdrs)
        try:
            with opener(req, timeout=timeout) as resp:
                data = resp.read(M3U8_PROBE_MAX)
        except Exception:  # noqa: BLE001
            return ""
        return data.decode("utf-8", "replace")

    text = fetch_text(cleaned)
    if not text or "#EXTM3U" not in text:
        return 0
    if "#EXT-X-STREAM-INF" in text:
        lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
        sub = next((ln for ln in lines if not ln.startswith("#")), "")
        sub_url = safe_url(urllib.parse.urljoin(cleaned, sub)) if sub else None
        if sub_url is None:
            return 0
        text = fetch_text(sub_url)
        if not text or "#EXTM3U" not in text:
            return 0
    total = 0.0
    for m in re.finditer(r"#EXTINF:\s*([\d.]+)", text):
        try:
            total += float(m.group(1))
        except ValueError:
            pass
    if total <= 0:
        return 0
    if "#EXT-X-ENDLIST" in text or total >= 45.0:
        return int(round(total))
    return 0


def _meta_content(page_html: str, *names: str) -> str:
    for name in names:
        pat = re.compile(
            r'<meta\b[^>]*\b(?:property|name)\s*=\s*["\']' + re.escape(name)
            + r'["\'][^>]*\bcontent\s*=\s*["\']([^"\']+)["\']',
            re.IGNORECASE,
        )
        m = pat.search(page_html)
        if not m:
            pat2 = re.compile(
                r'<meta\b[^>]*\bcontent\s*=\s*["\']([^"\']+)["\'][^>]*\b(?:property|name)\s*=\s*["\']'
                + re.escape(name) + r'["\']',
                re.IGNORECASE,
            )
            m = pat2.search(page_html)
        if m:
            return html_lib.unescape(m.group(1)).strip()
    return ""


def _extract_media_candidates(page_html: str, base_url: str) -> list[str]:
    candidates: list[str] = []
    for prop in ("og:video:secure_url", "og:video:url", "og:video"):
        val = _meta_content(page_html, prop)
        if val:
            candidates.append(val)
    for m in re.finditer(r'<(?:video|source)\b[^>]*\bsrc\s*=\s*["\']([^"\']+)["\']', page_html, re.IGNORECASE):
        candidates.append(html_lib.unescape(m.group(1)).strip())
    for m in re.finditer(r'https?://[^\s"\'<>\\]+?\.(?:m3u8|mp4|webm)(?:\?[^\s"\'<>\\]*)?', page_html, re.IGNORECASE):
        candidates.append(html_lib.unescape(m.group(0)).strip())
    resolved: list[str] = []
    for raw in candidates:
        joined = urllib.parse.urljoin(base_url, raw)
        checked = safe_url(joined)
        if checked and is_direct_media_url(checked) and checked not in resolved:
            resolved.append(checked)
    return resolved


def sniff_html_media(url: str, *, proxy: str = "", timeout: float = HTML_SNIFF_TIMEOUT_S, fetcher=None) -> dict:
    """尝试直接解析媒体直链或普通 HTML5 视频页（遇到 Cloudflare 等人机验证明确拒绝，不尝试绕过）。"""
    cleaned = safe_url(url)
    if cleaned is None:
        raise SourceError("web sniff: bad url", permanent=True, reason="unsupported")
    direct = _direct_media_info(cleaned)
    if direct is not None:
        if is_direct_media_url(cleaned) == "hls" and fetcher is None:
            direct["duration"] = probe_m3u8_duration(cleaned, proxy=proxy)
        return direct
    if fetcher is not None:
        raw_html = fetcher(cleaned)
    else:
        handlers = urllib.request.ProxyHandler({"http": proxy, "https": proxy} if proxy else {})
        opener = urllib.request.build_opener(handlers).open
        req = urllib.request.Request(cleaned, headers={
            "User-Agent": _WEB_UA,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        })
        try:
            with opener(req, timeout=timeout) as resp:
                ctype = str(resp.headers.get("Content-Type") or "").lower()
                if "mpegurl" in ctype or ctype.startswith("video/"):
                    kind_ext = "m3u8" if "mpegurl" in ctype else ctype.split("/", 1)[1].split(";", 1)[0].strip()
                    fmt_id = "hls-direct" if kind_ext == "m3u8" else "http-direct"
                    return {
                        "kind": "video", "id": cleaned, "title": _title_from_url(cleaned), "duration": 0,
                        "thumb": "", "uploader": site_key(cleaned), "site": site_key(cleaned),
                        "format_id": fmt_id,
                        "formats": [{"format_id": fmt_id, "url": cleaned,
                                     "protocol": "m3u8_native" if kind_ext == "m3u8" else "https",
                                     "vcodec": "avc1", "acodec": "mp4a", "ext": "mp4",
                                     "headers": {"User-Agent": _WEB_UA}}],
                    }
                data = resp.read(HTML_SNIFF_MAX)
        except urllib.error.HTTPError as err:
            try:
                body_err = err.read(64 * 1024).decode("utf-8", "replace").lower()
            except Exception:  # noqa: BLE001
                body_err = ""
            if any(m in body_err for m in _ANTIBOT_MARKERS) or err.code in (403, 429) and "cloudflare" in str(err.headers or "").lower():
                raise SourceError("web sniff: antibot", permanent=True, reason="antibot") from None
            raise SourceError("web sniff: http error", permanent=True, reason="unsupported") from None
        except (OSError, ValueError, urllib.error.URLError):
            raise SourceError("web sniff: fetch failed", permanent=False, reason="error") from None
        raw_html = data.decode("utf-8", "replace")
    lowered = raw_html.lower()
    if any(marker in lowered for marker in _ANTIBOT_MARKERS):
        raise SourceError("web sniff: antibot", permanent=True, reason="antibot")
    title = _meta_content(raw_html, "og:title", "twitter:title")
    if not title:
        tm = re.search(r"<title[^>]*>(.*?)</title>", raw_html, re.IGNORECASE | re.DOTALL)
        if tm:
            title = " ".join(html_lib.unescape(tm.group(1)).split())
    thumb = _meta_content(raw_html, "og:image", "twitter:image")
    if thumb:
        thumb = safe_url(urllib.parse.urljoin(cleaned, thumb)) or ""
    media_urls = _extract_media_candidates(raw_html, cleaned)
    if not media_urls:
        raise SourceError("web sniff: no media", permanent=True, reason="unsupported")
    picked = next((u for u in media_urls if is_direct_media_url(u) == "hls"), media_urls[0])
    info = _direct_media_info(picked, title=title, thumb=thumb, referer=cleaned)
    if info is None:
        raise SourceError("web sniff: unsupported media", permanent=True, reason="unsupported")
    return info


# ---- cookies ----

class CookieError(ValueError):
    """cookies.txt 不对；消息不带文件内容。"""


def parse_cookies(text: str, site: str, now: float | None = None) -> tuple[str, int]:
    """Netscape 格式的 cookies.txt → (只留这个站的条目的新内容, 没过期的条数)。"""
    if not isinstance(text, str) or not text.strip():
        raise CookieError("文件是空的")
    if len(text.encode("utf-8", "replace")) > COOKIES_MAX:
        raise CookieError("文件太大了：只导出这个网站的 cookies 再试")
    if "\x00" in text:
        raise CookieError("这不是文本文件")
    now = time.time() if now is None else now
    kept, live, valid = [], 0, 0
    for raw in text.replace("\r\n", "\n").split("\n"):
        line = raw.strip("\r")
        if not line.strip():
            continue
        http_only = line.startswith("#HttpOnly_")
        if line.startswith("#") and not http_only:
            continue
        fields = line.split("\t")
        if len(fields) != 7:
            continue
        domain = (fields[0][len("#HttpOnly_"):] if http_only else fields[0]).lower()
        flag, path, secure, expiry, name = fields[1], fields[2], fields[3], fields[4], fields[5]
        if flag.upper() not in ("TRUE", "FALSE") or secure.upper() not in ("TRUE", "FALSE") \
                or not path.startswith("/") or not name or not re.match(r"^-?\d+$", expiry or "0"):
            continue
        valid += 1
        if not _host_in(domain.lstrip("."), (site,)):
            continue
        kept.append(line)
        expires = int(expiry or 0)
        if expires == 0 or expires > now:
            live += 1
    if not valid:
        raise CookieError("不是 Netscape 格式的 cookies.txt（用浏览器扩展「Get cookies.txt LOCALLY」之类导出）")
    if not kept:
        raise CookieError(f"里面没有 {site} 的 cookies：在浏览器里登录这个网站后再导出")
    return COOKIE_HEADER + "\n".join(kept) + "\n", live


class Settings:
    """数据目录里 websites/ 的读写：cookies/<站>.txt（0600）和 sites.json（每个站的代理）。"""

    def __init__(self, root: Path):
        self.root = Path(root)
        self._lock = threading.Lock()

    def _dir(self) -> Path:
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        return self.root

    def cookies_path(self, site: str) -> Path:
        return self.root / "cookies" / f"{site}.txt"

    def _sites(self) -> dict:
        try:
            data = json.loads((self.root / "sites.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return {k: v for k, v in data.items() if isinstance(k, str) and isinstance(v, dict)} \
            if isinstance(data, dict) else {}

    def _write_sites(self, sites: dict) -> None:
        path = self._dir() / "sites.json"
        tmp = path.with_name("sites.json.tmp")
        tmp.write_text(json.dumps(sites, ensure_ascii=False, indent=1, sort_keys=True), encoding="utf-8")
        os.replace(tmp, path)

    def proxy(self, site: str) -> str:
        return "youtube" if self._sites().get(site, {}).get("proxy") == "youtube" else "direct"

    def set_proxy(self, site: str, proxy: str) -> None:
        with self._lock:
            sites = self._sites()
            entry = dict(sites.get(site) or {})
            if proxy == "youtube":
                entry["proxy"] = "youtube"
            else:
                entry.pop("proxy", None)
            if entry:
                sites[site] = entry
            else:
                sites.pop(site, None)
            self._write_sites(sites)

    def save_cookies(self, site: str, text: str) -> int:
        content, count = parse_cookies(text, site)
        folder = self._dir() / "cookies"
        folder.mkdir(mode=0o700, exist_ok=True)
        path = self.cookies_path(site)
        tmp = path.with_name(path.name + ".tmp")
        try:
            tmp.unlink()
        except OSError:
            pass
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(content)
        os.replace(tmp, path)
        return count

    def delete_cookies(self, site: str) -> bool:
        try:
            self.cookies_path(site).unlink()
            return True
        except FileNotFoundError:
            return False

    def summary(self) -> list[dict]:
        """[{site, cookies: {present, count, updated}, proxy}]：导入过 cookies 或改过代理的站，按站名排。"""
        sites = set(self._sites())
        folder = self.root / "cookies"
        try:
            sites |= {p.name[:-4] for p in folder.iterdir() if p.name.endswith(".txt")}
        except OSError:
            pass
        rows = []
        for site in sorted(s for s in sites if _SITE.match(s)):
            path = self.cookies_path(site)
            try:
                text, updated = path.read_text(encoding="utf-8", errors="replace"), path.stat().st_mtime
                try:
                    count = parse_cookies(text, site)[1]
                except CookieError:
                    count = 0
                cookies = {"present": True, "count": count, "updated": updated}
            except OSError:
                cookies = {"present": False, "count": 0, "updated": 0}
            rows.append({"site": site, "cookies": cookies, "proxy": self.proxy(site)})
        return rows


# ---- 客户端（和 youtube.YouTube 同一个本机节点）----

def _kind_of(error: NodeError) -> str:
    """节点的错误回答（{"error", "kind"}）里的归类；旧样子的回答按 HTTP 码猜。"""
    text = str(error)
    found = re.search(r'"kind":\s*"([a-z]+)"', text)
    if found and found.group(1) in MESSAGES:
        return found.group(1)
    if error.status == 503 and "tools missing" in text:
        return "missing"
    return {503: "busy", 504: "slow", 404: "gone", 400: "unsupported"}.get(error.status, "error")


def message_of(error: Exception) -> str:
    """给人看的话（SourceError 的 reason 是归类时）。"""
    return MESSAGES.get(getattr(error, "reason", "") or "", MESSAGES["error"])


class StreamHints:
    """记住应用内网页捕获或私人片库带来的流提示（Referer / UA / 类型 / 标题），供播放和 yt-dlp 回退直接透传。"""

    def __init__(self, size: int = 500):
        self.size = size
        self._items: collections.OrderedDict[str, dict] = collections.OrderedDict()
        self._lock = threading.Lock()

    def remember(self, url: str, *, title: str = "", referer: str = "", thumb: str = "",
                 user_agent: str = "", page_url: str = "", kind: str = "", duration: int = 0,
                 probed: bool = False) -> dict | None:
        cleaned = safe_url(url)
        if cleaned is None:
            return None
        safe_ref = safe_url(referer) if referer else None
        safe_page = safe_url(page_url) if page_url else None
        resolved_kind = kind if kind in ("hls", "mp4", "webm", "m4v", "mov", "mkv", "flv") else is_direct_media_url(cleaned)
        dur = max(0, int(duration or 0))
        entry = {
            "url": cleaned,
            "kind": resolved_kind or "",
            "title": " ".join(str(title or "").split())[:120],
            "referer": safe_ref or "",
            "page_url": safe_page or safe_ref or "",
            "user_agent": str(user_agent or "").strip()[:300],
            "thumb": str(thumb or "").strip()[:600],
            "duration": dur,
        }
        with self._lock:
            prev = self._items.get(cleaned) or {}
            prev_dur = int(prev.get("duration") or 0)
            merged = {k: (entry[k] or prev.get(k, 0 if k == "duration" else "")) for k in entry}
            if probed:
                merged["duration"] = dur if dur > 0 else (prev_dur if prev_dur >= MIN_TRUSTED_HLS_DURATION else 0)
            else:
                merged["duration"] = max(dur, prev_dur)
            merged["probed"] = bool(probed or prev.get("probed") or merged["duration"] >= MIN_TRUSTED_HLS_DURATION)
            self._items[cleaned] = merged
            self._items.move_to_end(cleaned)
            while len(self._items) > self.size:
                self._items.popitem(last=False)
        return dict(merged)

    def get(self, url: str) -> dict | None:
        cleaned = safe_url(url) if isinstance(url, str) else None
        if cleaned is None:
            return None
        with self._lock:
            found = self._items.get(cleaned)
            return dict(found) if found is not None else None


def unwrap_thumb_url(raw: str) -> str:
    """从 api/websites/thumb?u=... 或原始 http(s) 地址中还原安全的原图地址。"""
    if not isinstance(raw, str):
        return ""
    s = raw.strip()
    if not s:
        return ""
    if s.startswith("api/websites/thumb?"):
        q = urllib.parse.parse_qs(s.split("?", 1)[1])
        s = (q.get("u") or [""])[0]
    return safe_url(s) or ""


def hints_of(relay) -> StreamHints:
    found = getattr(relay, "_web_hints", None)
    if found is None:
        found = relay._web_hints = StreamHints()
        store = web_library_of(relay)
        if store is not None:
            for item in reversed(store.list()):
                if item.get("referer") or item.get("stream_kind") or item.get("duration") or item.get("thumb"):
                    found.remember(
                        item.get("url") or "",
                        title=item.get("title") or "",
                        referer=item.get("referer") or "",
                        page_url=item.get("page_url") or "",
                        thumb=unwrap_thumb_url(item.get("thumb") or ""),
                        kind=item.get("stream_kind") or "",
                        duration=int(item.get("duration") or 0),
                    )
    return found


def web_cover_of(relay, *keys) -> tuple[str, str]:
    """按 url/key 从 StreamHints 或私人网址片库找封面原图与来源页，返回 (raw_thumb_url, page_ref)。"""
    hints = hints_of(relay)
    for key in keys:
        if not key:
            continue
        hint = hints.get(str(key))
        if hint and hint.get("thumb"):
            raw = unwrap_thumb_url(hint["thumb"])
            if raw:
                return raw, hint.get("page_url") or hint.get("referer") or str(key)
    store = web_library_of(relay)
    if store is not None:
        wanted = {safe_url(str(k)) for k in keys if k}
        wanted.discard(None)
        if wanted:
            for item in store.list():
                if item.get("url") in wanted and item.get("thumb"):
                    raw = unwrap_thumb_url(item["thumb"])
                    if raw:
                        return raw, item.get("page_url") or item.get("referer") or item.get("url") or ""
    return "", ""


def ensure_hint_duration(hints: StreamHints | None, url: str, hint: dict | None,
                         *, proxy: str = "", opener=None, library: WebLibrary | None = None) -> int:
    """如果已保存或捕获的 HLS 提示缺少时长（或曾存入 1 秒等异常小值），按 hint 只探测一次并写回。"""
    if hint is None:
        return 0
    dur = int(hint.get("duration") or 0)
    if dur >= MIN_TRUSTED_HLS_DURATION or hint.get("probed"):
        return dur
    if (hint.get("kind") or is_direct_media_url(url)) != "hls":
        return dur
    probed_dur = probe_m3u8_duration(
        url,
        referer=hint.get("referer") or hint.get("page_url") or "",
        user_agent=hint.get("user_agent") or "",
        proxy=proxy,
        opener=opener,
    )
    final_dur = probed_dur if probed_dur > 0 else (dur if dur >= MIN_TRUSTED_HLS_DURATION else 0)
    if hints is not None:
        hints.remember(url, duration=final_dur, probed=True)
    if library is not None and final_dur >= MIN_TRUSTED_HLS_DURATION:
        library.update_duration(url, final_dur)
    return final_dur


class Web(YouTube):
    """其他网站的客户端，接口和 youtube.YouTube 一样（web.py 的 clients["web"]）：视频的 id 是规范化的网址。"""

    def __init__(self, fetch_json=None, config: dict | None = None, sniffer=None, proxy_of=None, hints_of_fn=None):
        super().__init__(fetch_json=fetch_json, config=config)
        self._sniffer = sniffer or sniff_html_media
        self._proxy_of = proxy_of
        self._hints_of = hints_of_fn
        self._sniff_cache: collections.OrderedDict[str, tuple[float, dict]] = collections.OrderedDict()
        self._sniff_lock = threading.Lock()

    def _hint_info(self, url: str) -> dict | None:
        hints = self._hints_of() if self._hints_of is not None else None
        hint = hints.get(url) if hints is not None else None
        if hint is None and not is_direct_media_url(url):
            return None
        if hint is not None:
            proxy = ""
            if self._proxy_of is not None:
                try:
                    proxy = self._proxy_of(hint.get("page_url") or url) or ""
                except Exception:  # noqa: BLE001
                    proxy = ""
            dur = ensure_hint_duration(hints, url, hint, proxy=proxy)
            return _direct_media_info(
                url,
                title=hint.get("title") or "",
                thumb=hint.get("thumb") or "",
                referer=hint.get("referer") or hint.get("page_url") or "",
                user_agent=hint.get("user_agent") or "",
                kind=hint.get("kind") or "",
                duration=dur,
            )
        return None

    def _sniff(self, url: str, fresh: bool = False) -> dict:
        now = time.monotonic()
        if not fresh:
            with self._sniff_lock:
                hit = self._sniff_cache.get(url)
                if hit is not None and now - hit[0] < 180.0:
                    return dict(hit[1])
        proxy = ""
        if self._proxy_of is not None:
            try:
                proxy = self._proxy_of(url) or ""
            except Exception:  # noqa: BLE001
                proxy = ""
        found = self._sniffer(url, proxy=proxy)
        with self._sniff_lock:
            self._sniff_cache[url] = (now, dict(found))
            self._sniff_cache.move_to_end(url)
            while len(self._sniff_cache) > 128:
                self._sniff_cache.popitem(last=False)
        return dict(found)

    def _call(self, path: str, _timeout: float | None = None, **params) -> dict:
        if self._fetch is None:
            raise SourceError("其他网站还没配置（要 YouTube 本机模式）", reason="missing")
        try:
            answer = self._fetch(path, params, timeout=_timeout or INFO_TIMEOUT_S)
        except NodeError as error:
            kind = _kind_of(error)
            failure = SourceError(f"web {path}: {kind}", permanent=kind in PERMANENT, reason=kind)
            failure.status = error.status
            raise failure from None
        except (OSError, ValueError) as error:
            raise SourceError(f"web {path}: {type(error).__name__}", reason="error") from None
        if not isinstance(answer, dict):
            raise SourceError(f"web {path}: 回答格式不对")
        return answer

    def video_id(self, text: str) -> str | None:
        return safe_url(text)

    def info(self, url: str) -> dict:
        """/web/info：{"kind": "video", "id", "title", "duration", "thumb", "uploader", "site"} 或
        {"kind": "list", "title", "entries": [{"url", "title", "duration", "thumb"}]}。"""
        hinted = self._hint_info(url)
        if hinted is not None:
            return hinted
        if is_direct_media_url(url):
            return self._sniff(url)
        try:
            return self._call("/web/info", _timeout=INFO_TIMEOUT_S, url=url)
        except SourceError as error:
            if getattr(error, "reason", "") == "unsupported":
                return self._sniff(url)
            raise

    def video(self, url: str) -> Video:
        answer = self.info(url)
        if answer.get("kind") != "video":
            raise SourceError(f"web {site_key(url)}: 这是列表", permanent=True, reason="list")
        try:
            return Video(bvid=url, title=str(answer.get("title") or url), duration=int(answer.get("duration") or 0),
                         pubdate=0, site="web")
        except (TypeError, ValueError):
            raise SourceError(f"web {site_key(url)}: 视频信息格式不对") from None

    def formats(self, url: str, prefetch: bool = False, fresh: bool = False,
                timeout: float = FORMATS_TIMEOUT_S) -> dict:
        hinted = self._hint_info(url)
        if hinted is not None:
            return hinted
        if is_direct_media_url(url):
            return self._sniff(url, fresh=fresh)
        params = {"url": url}
        if fresh:
            params["fresh"] = 1
        try:
            answer = self._call("/web/formats", _timeout=timeout, **params)
        except SourceError as error:
            if getattr(error, "reason", "") == "unsupported":
                return self._sniff(url, fresh=fresh)
            raise
        if not isinstance(answer.get("formats"), list):
            raise SourceError(f"web /web/formats {site_key(url)}: 回答格式不对")
        return answer

    def open(self, url: str, offset: float) -> StreamProc:
        if self.config is None:
            raise SourceError("其他网站还没配置", reason="missing")
        request = self._request("/web/stream", {"url": url, "ss": int(offset)})
        try:
            response = self._urlopen(request, STREAM_TIMEOUT_S)
        except Exception as error:  # noqa: BLE001 —— HTTPError / OSError 都当作这次放不了
            code = getattr(error, "code", 0)
            body = ""
            try:
                body = error.read(2000).decode("utf-8", "replace") if code else ""
            except Exception:  # noqa: BLE001
                body = ""
            kind = _kind_of(NodeError(code, body)) if code else "error"
            raise SourceError(f"web stream {site_key(url)}: {kind}", permanent=kind in PERMANENT,
                              reason=kind) from None
        return StreamProc(response)

    # 下面这些 YouTube 有、网站（A1）还没有：web.py 按 None 处理。
    def creator_id(self, text: str) -> str | None:
        return None

    def series_id(self, text: str) -> str | None:
        return None


# ---- 电脑上点播（MP4、DASH；复用 ytvod 那一套，网站各走各的代理）----

class WebVod(ytvod.YtVod):
    """ytvod.YtVod 换成网站的客户端：site="web"，取字节按这个站的代理设置（直连或 YouTube 的代理）。"""

    def __init__(self, client, proxy_of, log=print, clock=time.time, fetcher=ytvod.Fetcher):
        super().__init__(client, proxy=lambda: "", log=log, clock=clock, fetcher=fetcher)
        self.proxy_of = proxy_of

    def fetcher_for(self, url: str):
        try:
            proxy = self.proxy_of(url) or ""
        except Exception:  # noqa: BLE001 —— 读不了设置就直连
            proxy = ""
        with self._lock:
            found = self._fetchers.get(proxy)
            if found is None:
                found = self._fetchers[proxy] = self._make_fetcher(proxy)
            return found


    def info(self, url: str) -> dict:
        return self.resolver.resolve(url)

    def source(self, key: tuple, video, position: float, quality: str, dash: bool):
        """MP4（H.264 + AAC 合体）或 DASH（只有画面的 H.264 + 只有声音的 AAC，带索引）时 vod.VodSource；
        别的（HLS、FLV、HEVC……）None，交给 web.py 走 HLS。取不到地址抛 SourceError。"""
        url = video.bvid
        info = self.resolver.resolve(url)
        choice, why = ytvod.choose(info.get("formats") or [], quality, dash=dash)
        if choice is None:
            return None
        resolver = self.resolver

        def resolve() -> vod.Media:
            again = resolver.resolve(url, fresh=True)
            same = ytvod.same_choice(again.get("formats") or [], choice)
            if same is None:
                raise vod.NotPlayable("格式变了")
            return ytvod.media_of(same, again)

        dashed = choice.kind == "dash"
        return vod.VodSource(key, resolve=resolve, headers=ytvod.upstream_headers(choice), label=video.title,
                             site="web", start=position,
                             duration=float(video.duration or info.get("duration") or 0),
                             first=ytvod.media_of(choice, info), quality=choice.current,
                             choices=choice.choices if dashed else (), opener=self.fetcher_for(url), dash=dashed,
                             manifest=self.manifest if dashed else None, variant=choice.variant,
                             refresh_s=max(600.0, ytvod.keep_until(info, self.clock()) - self.clock()))


def hls_input(info: dict) -> tuple[str, str, str] | None:
    """浏览器不能直接放时给中转自己的 ffmpeg 读的那一个地址：(地址, User-Agent, Referer)。
    yt-dlp 选中的是一个合体的格式（m3u8 或文件）才行；画面、声音分开的两个地址 None（交给节点的流）。"""
    formats = info.get("formats") or []
    chosen = str(info.get("format_id") or "")
    found = next((f for f in formats if str(f.get("format_id") or "") == chosen), None) if chosen else None
    if found is None:
        muxed = [f for f in formats if str(f.get("vcodec") or "none") != "none"
                 and str(f.get("acodec") or "none") != "none"]
        found = max(muxed, key=lambda f: (int(f.get("height") or 0) <= 1080, int(f.get("height") or 0)),
                    default=None)
    if found is None or str(found.get("acodec") or "") == "none" or str(found.get("vcodec") or "") == "none":
        return None
    url = str(found.get("url") or "")
    if not url.startswith(("https://", "http://")):
        return None
    headers = found.get("headers") or {}
    lowered = {str(k).lower(): str(v) for k, v in headers.items()}
    return url, lowered.get("user-agent", ""), lowered.get("referer", "")


# ---- 接到中转上 ----

def settings_of(relay) -> Settings | None:
    data = getattr(relay, "selfhost_data", None)
    if data is None:
        return None
    found = getattr(relay, "_web_settings", None)
    if found is None or found.root != Path(data) / "websites":
        found = relay._web_settings = Settings(Path(data) / "websites")
    return found



def attach(relay) -> None:
    """本机 YouTube 模式时给中转加上 clients["web"] 和 webvod（__main__ 在设好 youtube_kind 之后调用）。"""
    youtube = relay.clients.get("youtube")
    if getattr(relay, "youtube_kind", "") != "local" or youtube is None or not getattr(youtube, "config", None):
        return
    relay.clients["web"] = Web(config=dict(youtube.config), proxy_of=lambda url: proxy_url(relay, url),
                               hints_of_fn=lambda: hints_of(relay))
    if getattr(relay, "vod", None) is not None:
        relay.webvod = WebVod(lambda: relay.clients.get("web"), proxy_of=lambda url: proxy_url(relay, url),
                              log=lambda m: relay.log(m))


def proxy_url(relay, url: str) -> str:
    """这个网址的站取字节走哪个代理：设置成 YouTube 代理的站给它的地址，别的空串（直连）。"""
    settings = settings_of(relay)
    if settings is None or settings.proxy(site_key(url)) != "youtube":
        return ""
    return relay.youtube_proxy()


def _admin(handler, relay) -> bool:
    if relay.selfhost is None or getattr(relay, "selfhost_data", None) is None:
        return False
    caller = handler._caller()
    return caller is not None and caller.role == "admin" and not caller.guest


def _family(handler, relay) -> bool:
    caller = handler._caller()
    return caller is not None and not caller.guest and caller.user is not None


def _read_body(handler) -> dict | None:
    try:
        length = int(handler.headers.get("Content-Length") or 0)
    except ValueError:
        return None
    if not 0 < length <= BODY_MAX:
        if length > BODY_MAX:
            handler.close_connection = True
        return None
    try:
        handler._read_body = True
        body = json.loads(handler.rfile.read(length))
    except ValueError:
        return None
    return body if isinstance(body, dict) else None


def _info(relay, query: dict) -> dict:
    url = safe_url(query.get("url", ""))
    if url is None:
        return {"ok": False, "error": "请粘贴 http:// 或 https:// 开头的视频网址（本机、局域网的地址不收）"}
    hint = hints_of(relay).get(url)
    client = relay.clients.get("web")
    if client is None and hint is None and not is_direct_media_url(url):
        return {"ok": False, "error": "其他网站要在「设置 → YouTube」开本机模式才能用"}
    try:
        if hint is not None:
            answer = _direct_media_info(
                url,
                title=hint.get("title") or "",
                thumb=hint.get("thumb") or "",
                referer=hint.get("referer") or hint.get("page_url") or "",
                user_agent=hint.get("user_agent") or "",
                kind=hint.get("kind") or "",
                duration=int(hint.get("duration") or 0),
            )
        elif client is None:
            answer = sniff_html_media(url)
        else:
            answer = client.info(url)
    except SourceError as error:
        relay.log(f"网站 {site_key(url)} 解析失败（{getattr(error, 'reason', '') or 'error'}）")
        return {"ok": False, "error": message_of(error), "kind": getattr(error, "reason", "") or "error"}
    thumbs = thumbs_of(relay)
    answer = dict(answer, ok=True, url=url, site_key=site_key(url))
    answer["thumb"] = thumbs.add(answer.get("thumb") or "", url)
    if answer.get("kind") == "list":
        entries = []
        for e in answer.get("entries") or []:
            link = safe_url(str(e.get("url") or ""))
            if link:
                entries.append(dict(e, url=link, thumb=thumbs.add(e.get("thumb") or "", link)))
        answer["entries"] = entries
    return answer


# ---- 私人片库：收藏的网址片源 ----

class WebLibrary:
    """存入私人片库的网址片源 / 媒体直链（数据目录的 library-web.json）。"""

    def __init__(self, path: Path, clock=time.time):
        self.path = Path(path)
        self.clock = clock
        self._lock = threading.Lock()

    def _load(self) -> list[dict]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        rows = data.get("items") if isinstance(data, dict) else None
        if not isinstance(rows, list):
            return []
        out = []
        for row in rows:
            if isinstance(row, dict) and isinstance(row.get("id"), str) and isinstance(row.get("url"), str):
                out.append(row)
        return out

    def _save(self, items: list[dict]) -> None:
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        tmp = self.path.with_name(self.path.name + ".tmp")
        tmp.write_text(json.dumps({"items": items}, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        os.chmod(tmp, 0o600)
        os.replace(tmp, self.path)

    def list(self) -> list[dict]:
        with self._lock:
            items = list(self._load())
        items.sort(key=lambda r: (-(r.get("added") or 0), r.get("title") or ""))
        return items

    def add(self, url: str, title: str = "", channel: str = "movie", thumb: str = "", site: str = "",
            referer: str = "", page_url: str = "", stream_kind: str = "", duration: int = 0) -> dict:
        cleaned = safe_url(url)
        if cleaned is None:
            return {"ok": False, "error": "网址格式不对（不能是本机或内网地址）"}
        ch = channel if channel in WEB_CHANNELS else "movie"
        wid = "w" + hashlib.sha256(cleaned.encode("utf-8")).hexdigest()[:12]
        safe_ref = safe_url(referer) if referer else ""
        safe_page = safe_url(page_url) if page_url else ""
        kind_val = stream_kind if stream_kind in ("hls", "mp4", "webm", "m4v", "mov", "mkv", "flv") else is_direct_media_url(cleaned)
        name = " ".join(str(title or "").split())[:120] or _title_from_url(safe_page or safe_ref or cleaned)
        site_name = clean_site(str(site or "")) or site_key(safe_page or safe_ref or cleaned)
        thumb_str = str(thumb or "").strip()[:600]
        if thumb_str and not thumb_str.startswith("api/websites/thumb?"):
            thumb_str = ""
        row = {
            "id": wid,
            "url": cleaned,
            "title": name,
            "channel": ch,
            "thumb": thumb_str,
            "site": site_name,
            "added": int(self.clock()),
        }
        if safe_ref:
            row["referer"] = safe_ref
        if safe_page:
            row["page_url"] = safe_page
        if kind_val:
            row["stream_kind"] = kind_val
        dur = max(0, int(duration or 0))
        if dur:
            row["duration"] = dur
        with self._lock:
            items = [i for i in self._load() if i.get("id") != wid]
            items.insert(0, row)
            items = items[:WEB_LIBRARY_MAX]
            self._save(items)
        return {"ok": True, "item": row, "items": items}

    def update_duration(self, url: str, duration: int) -> bool:
        cleaned = safe_url(url) if isinstance(url, str) else None
        dur = int(duration or 0)
        if cleaned is None or dur <= 0:
            return False
        with self._lock:
            items = self._load()
            for item in items:
                if item.get("url") == cleaned:
                    if int(item.get("duration") or 0) == dur:
                        return False
                    item["duration"] = dur
                    self._save(items)
                    return True
        return False

    def remove(self, wid: str) -> dict:
        if not isinstance(wid, str) or not re.fullmatch(r"w[0-9a-f]{12}", wid):
            return {"ok": False, "error": "条目 id 不对"}
        with self._lock:
            items = self._load()
            kept = [i for i in items if i.get("id") != wid]
            removed = len(items) - len(kept)
            if removed:
                self._save(kept)
        return {"ok": True, "removed": removed, "items": kept}


def web_library_of(relay) -> WebLibrary | None:
    found = getattr(relay, "_web_library", None)
    if found is not None:
        return found

    library = getattr(relay, "library", None)
    base = getattr(library, "dir", None) or getattr(relay, "selfhost_data", None)
    if base is None:
        return None
    found = relay._web_library = WebLibrary(Path(base) / "library-web.json")
    return found



def library_get(handler, relay, caller, path: str) -> bool:
    if path != "/api/library/web-items":
        return False
    store = web_library_of(relay)
    if store is None or caller is None or caller.guest or caller.user is None:
        handler._not_found()
        return True
    handler._json({"ok": True, "items": store.list()})
    return True


def library_post(handler, relay, caller, path: str, body: dict | None = None) -> bool:
    if path not in ("/api/library/web-items", "/api/library/web-items/delete"):
        return False
    store = web_library_of(relay)
    if store is None or caller is None or caller.guest or caller.user is None:
        handler._not_found()
        return True
    if body is None:
        body = handler._body()
    if body is None:
        handler._json({"ok": False, "error": "请求格式不对"}, 400)
        return True
    if path == "/api/library/web-items/delete":
        answer = store.remove(body.get("id") or "")
    else:
        raw_url = str(body.get("url") or "")
        kind_req = str(body.get("stream_kind") or "")
        req_dur = int(body.get("duration") or 0) if isinstance(body.get("duration"), (int, float)) else 0
        existing_hint = hints_of(relay).get(raw_url)
        hint_dur = int(existing_hint.get("duration") or 0) if existing_hint else 0
        cleaned_req = safe_url(raw_url)
        is_hls = (kind_req == "hls") or (cleaned_req is not None and is_direct_media_url(cleaned_req) == "hls")
        if hint_dur >= MIN_TRUSTED_HLS_DURATION:
            save_dur = max(req_dur, hint_dur)
        elif is_hls and req_dur < MIN_TRUSTED_HLS_DURATION:
            save_dur = 0
        else:
            save_dur = req_dur
        answer = store.add(
            raw_url,
            title=str(body.get("title") or ""),
            channel=str(body.get("channel") or "movie"),
            thumb=str(body.get("thumb") or ""),
            site=str(body.get("site") or ""),
            referer=str(body.get("referer") or ""),
            page_url=str(body.get("page_url") or ""),
            stream_kind=kind_req,
            duration=save_dur,
        )
        if answer.get("ok"):
            item = answer["item"]
            hints_of(relay).remember(
                item["url"],
                title=item.get("title") or "",
                referer=item.get("referer") or "",
                page_url=item.get("page_url") or "",
                kind=item.get("stream_kind") or "",
                duration=int(item.get("duration") or 0),
                probed=bool(hint_dur >= MIN_TRUSTED_HLS_DURATION),
            )
            relay.log(f"私人片库加入了网址片源「{item['title'][:30]}」")
    handler._json(answer)
    return True


class Thumbs:
    """解析时见过的封面地址（LRU）；/api/websites/thumb 只取这些。"""

    def __init__(self, size: int = THUMBS_MAX):
        self.size = size
        self._seen: collections.OrderedDict[str, str] = collections.OrderedDict()
        self._lock = threading.Lock()

    def add(self, url: str, page: str) -> str:
        """记下一个封面（page：它所属的网页，按那个站的代理取），返回页面用的地址；不能用的给空串。"""
        url = safe_url(url) if isinstance(url, str) and url.lower().startswith(("http://", "https://")) else None
        if url is None:
            return ""
        with self._lock:
            self._seen[url] = page
            self._seen.move_to_end(url)
            while len(self._seen) > self.size:
                self._seen.popitem(last=False)
        return "api/websites/thumb?" + urllib.parse.urlencode({"u": url})

    def page_of(self, url: str) -> str | None:
        with self._lock:
            return self._seen.get(url)


def thumbs_of(relay) -> Thumbs:
    found = getattr(relay, "_web_thumbs", None)
    if found is None:
        found = relay._web_thumbs = Thumbs()
        store = web_library_of(relay)
        if store is not None:
            for item in store.list():
                raw = unwrap_thumb_url(item.get("thumb") or "")
                if raw:
                    found.add(raw, item.get("page_url") or item.get("referer") or item.get("url") or "")
        prog = getattr(relay, "pc_progress", None)
        if prog is not None and hasattr(prog, "users") and hasattr(prog, "rows"):
            for uid in prog.users():
                for _, rec in prog.rows(uid):
                    if rec.get("site") == "web" and rec.get("cover"):
                        raw = unwrap_thumb_url(rec["cover"])
                        if raw:
                            found.add(raw, rec.get("item") or rec.get("bvid") or raw)
    return found



def fetch_thumb(url: str, proxy: str = "", opener=None, referer: str = "") -> tuple[bytes, str] | None:
    """取一张封面：(字节, 类型)；不是图片、太大、取不到时 None。未指定站点代理时跟随系统代理环境。"""
    if opener is None:
        if proxy:
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({"http": proxy, "https": proxy})).open
        else:
            opener = urllib.request.urlopen
    hdrs = {"User-Agent": _WEB_UA, "Accept": "image/*"}
    ref = safe_url(referer) if referer else None
    if ref:
        hdrs["Referer"] = ref
    request = urllib.request.Request(url, headers=hdrs)
    try:
        with opener(request, timeout=THUMB_TIMEOUT_S) as answer:
            kind = str(answer.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
            if kind not in THUMB_TYPES:
                return None
            data = answer.read(THUMB_MAX + 1)
    except (OSError, ValueError, urllib.error.URLError):
        return None
    return (data, kind) if 0 < len(data) <= THUMB_MAX else None


def _thumb(handler, relay, query: dict) -> None:
    url = query.get("u", "")
    page = thumbs_of(relay).page_of(url)
    if page is None:
        handler._not_found()
        return
    found = fetch_thumb(url, proxy_url(relay, page), referer=page)
    if found is None:
        handler._not_found()
        return
    data, kind = found
    handler.send_response(200)
    handler.send_header("Content-Type", kind)
    handler.send_header("Content-Length", str(len(data)))
    handler.send_header("Cache-Control", "private, max-age=86400")
    handler.send_header("X-Content-Type-Options", "nosniff")
    handler.end_headers()
    handler.wfile.write(data)


def get(handler, relay, path: str) -> bool:
    if not path.startswith(PREFIX):
        return False
    name = path[len(PREFIX):]
    if name in ("info", "thumb"):
        if not _family(handler, relay):
            handler._not_found()
            return True
        query = {k: v[0] for k, v in urllib.parse.parse_qs(urllib.parse.urlsplit(handler.path).query).items()}
        if name == "thumb":
            _thumb(handler, relay, query)
        else:
            qurl = safe_url(query.get("url", "")) or ""
            if relay.clients.get("web") is None and not is_direct_media_url(qurl) and hints_of(relay).get(qurl) is None:
                handler._not_found()
                return True
            handler._json(_info(relay, query))
        return True
    if name == "settings":
        settings = settings_of(relay)
        if not _admin(handler, relay) or settings is None:
            handler._not_found()
            return True
        handler._json({"ok": True, "on": relay.clients.get("web") is not None, "sites": settings.summary()})
        return True
    return False


def _capture(relay, body: dict) -> dict:
    url = safe_url(str(body.get("url") or ""))
    if url is None:
        return {"ok": False, "error": "视频流网址不合法（不收本机或内网地址）"}
    kind = str(body.get("kind") or "").strip().lower()
    if kind not in ("hls", "mp4", "webm", "m4v", "mov", "mkv", "flv"):
        kind = is_direct_media_url(url)
    if not kind:
        return {"ok": False, "error": "没认出这是可播放的视频流"}
    ref = safe_url(str(body.get("referer") or "")) or ""
    page = safe_url(str(body.get("page_url") or "")) or ref
    ua = str(body.get("user_agent") or "").strip()[:300]
    title = " ".join(str(body.get("title") or "").split())[:120]
    raw_thumb = safe_url(str(body.get("thumb") or "")) or ""
    site_ref = page or ref or url
    body_dur = int(body.get("duration") or 0) if isinstance(body.get("duration"), (int, float)) and body.get("duration") > 0 else 0
    if kind == "hls":
        probed_dur = probe_m3u8_duration(url, referer=ref or page, user_agent=ua, proxy=proxy_url(relay, site_ref))
        dur = probed_dur if probed_dur > 0 else (body_dur if body_dur >= MIN_TRUSTED_HLS_DURATION else 0)
        probed = True
    else:
        dur = body_dur if body_dur >= 5 else 0
        probed = dur > 0
    hint = hints_of(relay).remember(
        url, title=title, referer=ref or page, thumb=raw_thumb,
        user_agent=ua, page_url=page, kind=kind, duration=dur, probed=probed,
    )
    skey = site_key(site_ref)
    proxied_thumb = thumbs_of(relay).add(raw_thumb, site_ref) if raw_thumb else ""
    info = _direct_media_info(
        url,
        title=hint["title"] if hint else title,
        thumb=proxied_thumb,
        referer=ref or page,
        user_agent=ua,
        kind=kind,
        duration=dur,
    )
    relay.log(f"应用内捕获了 {skey or '网站'} 的视频流（{kind}" + (f"，{dur} 秒" if dur else "") + "）")
    return {
        "ok": True,
        "kind": "video",
        "id": url,
        "url": url,
        "title": info["title"] if info else (title or _title_from_url(site_ref)),
        "duration": dur,
        "thumb": proxied_thumb,
        "uploader": skey,
        "site_key": skey,
        "referer": ref or page,
        "page_url": page,
        "stream_kind": kind,
        "captured": True,
    }


def post(handler, relay, path: str) -> bool:
    if not path.startswith(PREFIX) or path[len(PREFIX):] not in ("cookies", "cookies/delete", "proxy", "capture"):
        return False
    name = path[len(PREFIX):]
    body = _read_body(handler)
    if name == "capture":
        if not _family(handler, relay):
            handler._not_found()
            return True
        if body is None:
            handler._json({"ok": False, "error": "请求格式不对"}, 400)
            return True
        handler._json(_capture(relay, body))
        return True
    settings = settings_of(relay)
    if not _admin(handler, relay) or settings is None:
        handler._not_found()
        return True
    if body is None:
        handler._json({"ok": False, "error": "请求格式不对（cookies 文件太大时也会这样）"}, 400)
        return True
    site = clean_site(str(body.get("site") or body.get("url") or ""))
    if not site:
        handler._json({"ok": False, "error": "请填网站的网址或域名（比如 youku.com）"})
        return True
    if name == "cookies":
        try:
            count = settings.save_cookies(site, body.get("text"))
        except CookieError as error:
            handler._json({"ok": False, "error": str(error)})
            return True
        except OSError as error:
            handler._json({"ok": False, "error": f"存不了 cookies：{type(error).__name__}"})
            return True
        relay.log(f"导入了 {site} 的 cookies（{count} 条）")
    elif name == "cookies/delete":
        if settings.delete_cookies(site):
            relay.log(f"删除了 {site} 的 cookies")
    else:
        proxy = body.get("proxy")
        if proxy not in PROXIES:
            handler._json({"ok": False, "error": "请求格式不对"})
            return True
        settings.set_proxy(site, proxy)
        relay.log(f"{site} 改成{'走 YouTube 的代理' if proxy == 'youtube' else '直连'}")
    handler._json({"ok": True, "sites": settings.summary()})
    return True


def _hls_seg_ext(abs_url: str) -> str:
    path = urllib.parse.urlparse(abs_url).path.lower()
    if path.endswith(".m3u8"):
        return "m3u8"
    if path.endswith(".m4s"):
        return "m4s"
    if path.endswith(".mp4"):
        return "mp4"
    if path.endswith(".key"):
        return "key"
    return "ts"


_URI_ATTR_RE = re.compile(r'URI="([^"]+)"')
_BW_ATTR_RE = re.compile(r'\bBANDWIDTH=(\d+)')


def rewrite_hls_playlist(text: str, base_url: str, make_url) -> str:
    """重写 m3u8 列表里的子列表/分片/密钥地址到本机代理；主列表只保留最高码率一条流。"""
    lines = text.splitlines()

    def rewrite_uri_attr(line: str, default_ext: str = "") -> str:
        def repl(m):
            abs_u = urllib.parse.urljoin(base_url, m.group(1).strip())
            ext = default_ext or _hls_seg_ext(abs_u)
            return f'URI="{make_url(abs_u, ext)}"'
        return _URI_ATTR_RE.sub(repl, line)

    if "#EXT-X-STREAM-INF" in text:
        header: list[str] = []
        variants: list[tuple[int, str, str]] = []
        i = 0
        while i < len(lines):
            ln = lines[i]
            s = ln.strip()
            if s.startswith("#EXT-X-STREAM-INF"):
                bw_m = _BW_ATTR_RE.search(s)
                bw = int(bw_m.group(1)) if bw_m else 0
                j = i + 1
                while j < len(lines) and (not lines[j].strip() or lines[j].strip().startswith("#")):
                    j += 1
                if j < len(lines):
                    variants.append((bw, ln, lines[j].strip()))
                    i = j + 1
                    continue
            if s.startswith("#EXT-X-MEDIA") or s.startswith("#EXT-X-I-FRAME-STREAM-INF"):
                header.append(rewrite_uri_attr(ln, "m3u8"))
            elif s.startswith("#EXT-X-KEY"):
                header.append(rewrite_uri_attr(ln, "key"))
            elif s.startswith("#EXT-X-MAP"):
                header.append(rewrite_uri_attr(ln, "mp4"))
            else:
                header.append(ln)
            i += 1
        if variants:
            _, best_inf, best_uri = max(variants, key=lambda v: v[0])
            abs_u = urllib.parse.urljoin(base_url, best_uri)
            header.append(best_inf)
            header.append(make_url(abs_u, "m3u8"))
        return "\n".join(header) + "\n"

    out: list[str] = []
    for ln in lines:
        s = ln.strip()
        if not s:
            out.append(ln)
        elif s.startswith("#EXT-X-KEY"):
            out.append(rewrite_uri_attr(ln, "key"))
        elif s.startswith("#EXT-X-MAP"):
            out.append(rewrite_uri_attr(ln, "mp4"))
        elif s.startswith("#EXT-X-MEDIA"):
            out.append(rewrite_uri_attr(ln, "m3u8"))
        elif s.startswith("#"):
            out.append(ln)
        else:
            abs_u = urllib.parse.urljoin(base_url, s)
            out.append(make_url(abs_u, _hls_seg_ext(abs_u)))
    return "\n".join(out) + "\n"


class _LoopbackTCPServer(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


class HlsBridge:
    """本机回环 HLS 代理（只走 127.0.0.1，HMAC 签名鉴权）：用 Python urllib 替 ffmpeg 拉取被 Cloudflare TLS 指纹或伪装分片后缀挡住的站点流。"""

    def __init__(self, opener_factory=None, prefetch: bool = True):
        self._secret = secrets.token_bytes(24)
        self._lock = threading.Lock()
        self._sessions: collections.OrderedDict[str, dict] = collections.OrderedDict()
        self._opener_factory = opener_factory
        self._prefetch_on = bool(prefetch)
        self._server: _LoopbackTCPServer | None = None
        self._port = 0

    def _start(self) -> int:
        with self._lock:
            if self._server is not None:
                return self._port
            bridge = self

            class Handler(http.server.BaseHTTPRequestHandler):
                protocol_version = "HTTP/1.1"

                def log_message(self, format, *args):  # noqa: A002
                    return

                def do_GET(self):
                    parsed = urllib.parse.urlparse(self.path)
                    parts = parsed.path.lstrip("/").split("/", 2)
                    if len(parts) != 3 or parts[0] != "hls":
                        self.send_error(404)
                        return
                    sid, name = parts[1], parts[2]
                    sess = bridge._get_session(sid)
                    if sess is None:
                        self.send_error(403)
                        return
                    q = urllib.parse.parse_qs(parsed.query, keep_blank_values=True)
                    raw_u = (q.get("u") or [""])[0]
                    sig = (q.get("s") or [""])[0]
                    if not raw_u or not sig or not hmac.compare_digest(sig, bridge._sign(sid, raw_u)):
                        self.send_error(403)
                        return
                    cleaned = safe_url(raw_u)
                    if cleaned is None:
                        self.send_error(403)
                        return
                    hdrs = {"User-Agent": sess["user_agent"], "Accept": "*/*"}
                    if sess["referer"]:
                        hdrs["Referer"] = sess["referer"]
                    if sess["origin"]:
                        hdrs["Origin"] = sess["origin"]
                    is_playlist = name.lower().endswith(".m3u8")
                    if not is_playlist:
                        rng = self.headers.get("Range")
                        if rng:
                            hdrs["Range"] = rng
                    req = urllib.request.Request(cleaned, headers=hdrs)
                    opener = bridge._opener_for(sess["proxy"])
                    try:
                        if not is_playlist and not self.headers.get("Range") and name.lower().endswith(".ts"):
                            bridge._schedule_prefetch_after(sid, cleaned)
                            cached = bridge._get_cached_seg(sid, cleaned)
                            if cached is not None:
                                status, ctype, data = cached
                                self.send_response(status)
                                self.send_header("Content-Type", ctype)
                                self.send_header("Content-Length", str(len(data)))
                                self.send_header("Connection", "close")
                                self.end_headers()
                                self.wfile.write(data)
                                return
                        with opener(req, timeout=20.0) as resp:
                            if is_playlist:
                                raw_bytes = resp.read(M3U8_PROBE_MAX)
                                final_url = resp.geturl() if hasattr(resp, "geturl") else cleaned
                                text = raw_bytes.decode("utf-8", "replace")
                                seg_urls: list[str] = []

                                def _make(absu: str, ext: str) -> str:
                                    if ext == "ts":
                                        seg_urls.append(absu)
                                    return bridge._make_url(sid, absu, ext)

                                rewritten = rewrite_hls_playlist(text, final_url, _make).encode("utf-8")
                                if seg_urls:
                                    bridge._set_session_segs(sid, seg_urls)
                                    bridge._prefetch_urls(sid, seg_urls[:2])
                                self.send_response(200)
                                self.send_header("Content-Type", "application/vnd.apple.mpegurl")
                                self.send_header("Content-Length", str(len(rewritten)))
                                self.send_header("Connection", "close")
                                self.end_headers()
                                self.wfile.write(rewritten)
                            else:
                                status = int(getattr(resp, "status", 200) or 200)
                                resp_hdrs = getattr(resp, "headers", {})
                                ctype = (resp_hdrs.get("Content-Type") if resp_hdrs else None) or (
                                    "video/mp2t" if name.lower().endswith(".ts") else "application/octet-stream"
                                )
                                clen = resp_hdrs.get("Content-Length") if resp_hdrs else None
                                crange = resp_hdrs.get("Content-Range") if resp_hdrs else None
                                self.send_response(status)
                                self.send_header("Content-Type", ctype)
                                if clen:
                                    self.send_header("Content-Length", clen)
                                if crange:
                                    self.send_header("Content-Range", crange)
                                self.send_header("Connection", "close")
                                self.end_headers()
                                while True:
                                    chunk = resp.read(65536)
                                    if not chunk:
                                        break
                                    self.wfile.write(chunk)
                    except urllib.error.HTTPError as error:
                        try:
                            self.send_error(int(error.code or 502))
                        except (BrokenPipeError, ConnectionResetError, OSError):
                            pass
                    except (BrokenPipeError, ConnectionResetError):
                        return
                    except Exception:  # noqa: BLE001
                        try:
                            self.send_error(502)
                        except (BrokenPipeError, ConnectionResetError, OSError):
                            pass

            srv = _LoopbackTCPServer(("127.0.0.1", 0), Handler)
            self._server = srv
            self._port = int(srv.server_address[1])
            threading.Thread(target=srv.serve_forever, name="hls-bridge", daemon=True).start()
            return self._port

    def _opener_for(self, proxy: str):
        if self._opener_factory is not None:
            return self._opener_factory(proxy)
        if proxy:
            return urllib.request.build_opener(urllib.request.ProxyHandler({"http": proxy, "https": proxy})).open
        return urllib.request.urlopen

    def _get_session(self, sid: str) -> dict | None:
        with self._lock:
            found = self._sessions.get(sid)
            return dict(found) if found is not None else None

    def _set_session_segs(self, sid: str, segs: list[str]) -> None:
        with self._lock:
            sess = self._sessions.get(sid)
            if sess is not None:
                sess["segs"] = list(segs)

    def _schedule_prefetch_after(self, sid: str, current_url: str) -> None:
        if not self._prefetch_on:
            return
        with self._lock:
            sess = self._sessions.get(sid)
            segs = sess.get("segs") if sess is not None else None
        if not segs:
            return
        try:
            idx = segs.index(current_url)
        except ValueError:
            return
        self._prefetch_urls(sid, segs[idx + 1:idx + 3])

    def _get_cached_seg(self, sid: str, url: str) -> tuple[int, str, bytes] | None:
        ev = None
        with self._lock:
            sess = self._sessions.get(sid)
            if sess is None:
                return None
            cache = sess.setdefault("cache", collections.OrderedDict())
            if url in cache:
                cache.move_to_end(url)
                return cache[url]
            inflight = sess.setdefault("inflight", {})
            ev = inflight.get(url)
        if ev is not None:
            ev.wait(timeout=15.0)
            with self._lock:
                sess = self._sessions.get(sid)
                if sess is not None and url in sess.get("cache", {}):
                    return sess["cache"][url]
        return None

    def _prefetch_urls(self, sid: str, urls: list[str]) -> None:
        if not self._prefetch_on or not urls:
            return
        for target in urls:
            cleaned = safe_url(target)
            if cleaned is None:
                continue
            with self._lock:
                sess = self._sessions.get(sid)
                if sess is None:
                    return
                cache = sess.setdefault("cache", collections.OrderedDict())
                inflight = sess.setdefault("inflight", {})
                if cleaned in cache or cleaned in inflight:
                    continue
                ev = threading.Event()
                inflight[cleaned] = ev
                hdrs = {"User-Agent": sess["user_agent"], "Accept": "*/*"}
                if sess["referer"]:
                    hdrs["Referer"] = sess["referer"]
                if sess["origin"]:
                    hdrs["Origin"] = sess["origin"]
                proxy = sess["proxy"]
            threading.Thread(
                target=self._do_prefetch,
                args=(sid, cleaned, hdrs, proxy, ev),
                daemon=True,
                name="hls-prefetch",
            ).start()

    def _do_prefetch(self, sid: str, target: str, hdrs: dict, proxy: str, ev: threading.Event) -> None:
        try:
            req = urllib.request.Request(target, headers=hdrs)
            opener = self._opener_for(proxy)
            with opener(req, timeout=15.0) as resp:
                status = int(getattr(resp, "status", 200) or 200)
                if status not in (200, 206):
                    return
                resp_hdrs = getattr(resp, "headers", {})
                ctype = (resp_hdrs.get("Content-Type") if resp_hdrs else None) or "video/mp2t"
                data = resp.read(16 * 1024 * 1024)
            if not data:
                return
            with self._lock:
                sess = self._sessions.get(sid)
                if sess is not None:
                    cache = sess.setdefault("cache", collections.OrderedDict())
                    cache[target] = (status, ctype, data)
                    cache.move_to_end(target)
                    while len(cache) > 4:
                        cache.popitem(last=False)
        except Exception:  # noqa: BLE001
            pass
        finally:
            with self._lock:
                sess = self._sessions.get(sid)
                if sess is not None:
                    sess.get("inflight", {}).pop(target, None)
            ev.set()

    def _sign(self, sid: str, target: str) -> str:
        return hmac.new(self._secret, f"{sid}\n{target}".encode("utf-8"), hashlib.sha256).hexdigest()[:24]

    def _make_url(self, sid: str, target: str, ext: str) -> str:
        sig = self._sign(sid, target)
        stem = "stream" if ext == "m3u8" else ("init" if ext == "mp4" else ("key" if ext == "key" else "seg"))
        return f"http://127.0.0.1:{self._port}/hls/{sid}/{stem}.{ext}?u={urllib.parse.quote(target, safe='')}&s={sig}"

    def wrap(self, url: str, *, referer: str = "", user_agent: str = "", proxy: str = "") -> str:
        cleaned = safe_url(url)
        if cleaned is None:
            return url
        self._start()
        sid = secrets.token_hex(12)
        ref = safe_url(referer) if referer else None
        sess = {
            "referer": ref or "",
            "origin": _origin_of(ref) if ref else "",
            "user_agent": str(user_agent or "").strip()[:300] or _WEB_UA,
            "proxy": str(proxy or "").strip(),
        }
        with self._lock:
            self._sessions[sid] = sess
            self._sessions.move_to_end(sid)
            while len(self._sessions) > 64:
                self._sessions.popitem(last=False)
        return self._make_url(sid, cleaned, "m3u8")

    def close(self) -> None:
        with self._lock:
            srv = self._server
            self._server = None
            self._port = 0
        if srv is not None:
            try:
                srv.shutdown()
            except Exception:  # noqa: BLE001
                pass
            try:
                srv.server_close()
            except Exception:  # noqa: BLE001
                pass


def hls_bridge_of(relay) -> HlsBridge:
    found = getattr(relay, "_hls_bridge", None)
    if found is None:
        found = relay._hls_bridge = HlsBridge()
    return found
