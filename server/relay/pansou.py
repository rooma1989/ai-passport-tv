"""网盘资源搜索与影视广场（方案 A + 方案 C 可换源）。

默认对接盘搜 PanHub（https://www.pansou1.com），也支持管理员在界面上切换成任意自建或公开的
fish2018/pansou API 地址。只在自建 / 电脑客户端提供；云端和访客一律 404。

    GET  /api/pansou/config                         当前盘搜源、模式、是否可改、网盘组件是否在跑
    POST /api/pansou/config                         管理员修改 {"base_url", "mode": "auto"|"panhub"|"pansou"}
    GET  /api/pansou/square[?category=0&page=1&fresh=1]
                                                    影视广场（分类 + 热搜 + 资源列表，带缓存与冷却）
    GET  /api/pansou/search?q=<词>[&platform=<p>&fresh=1&sort=smart|time|quality&hide_dead=1&prefer=<p>]
                                                    关键词搜网盘资源（自动适配 PanHub / fish2018/pansou）
    POST /api/pansou/resolve                        {"token"} 或 {"url", "passcode"?, "platform"?}
                                                    换取分享链接并由本机 qr.py 生成扫码 SVG
    POST /api/pansou/check                          {"urls": [...]}（最多 12 条）
                                                    安全校验已知公网网盘分享链接存活状态
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from . import accountfeeds, clouddrive, qr

PREFIX = "/api/pansou"
DEFAULT_URL = "https://www.pansou1.com"
MODES = ("auto", "panhub", "pansou")
SQUARE_TTL_S = 300
SEARCH_TTL_S = 180
RESOLVE_TTL_S = 600
DEAD_TTL_S = 6 * 3600
FRESH_GAP_S = 10
TIMEOUT_S = 12
CHECK_TIMEOUT_S = 4.0
CHECK_MAX_URLS = 12
CHECK_WORKERS = 4
CHECK_MAX_BYTES = 32768
MAX_BYTES = 2 * 1024 * 1024
QUERY_MAX = 80
CACHE_MAX = 120
SQUARE_PAGE_SIZE = 24
UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Safari/537.36"

ALLOWED_CHECK_HOSTS = frozenset({
    "pan.quark.cn",
    "pan.baidu.com",
    "www.alipan.com",
    "alipan.com",
    "www.aliyundrive.com",
    "aliyundrive.com",
    "drive.uc.cn",
    "pan.xunlei.com",
    "115.com",
    "115cdn.com",
    "anxia.com",
    "cloud.189.cn",
    "123pan.com",
    "123684.com",
    "123865.com",
})

_DEAD_PHRASES = (
    "分享已失效",
    "已过期",
    "分享的文件已经被取消",
    "页面不存在",
    "链接失效",
    "来晚了",
    "文件不存在",
    "share not found",
    "已被删除",
)
_CAPTCHA_PHRASES = (
    "captcha",
    "cloudflare",
    "verify you are human",
    "人机验证",
)
_RESOLVE_DEAD_PHRASES = (
    "失效",
    "过期",
    "不存在",
    "已删除",
    "已取消",
    "not found",
    "expired",
    "invalid",
)
_PLATFORM_PRIORITY = {
    "quark": 14,
    "baidu": 12,
    "aliyun": 10,
    "uc": 8,
    "115": 7,
    "123": 6,
    "xunlei": 5,
    "tianyi": 4,
    "pikpak": 3,
    "magnet": 1,
}
_SORT_MODES = ("smart", "time", "quality")
_RE_TITLE_NORM = re.compile(r"[\s·:：\-—_（）()《》【】\[\].,，。!！?？]+")
_RE_4K = re.compile(r"(?<![A-Za-z0-9])(?:4k|2160p)(?![A-Za-z0-9])", re.IGNORECASE)
_RE_BLURAY = re.compile(r"蓝光")
_RE_DISC = re.compile(r"原盘")
_RE_REMUX = re.compile(r"(?<![A-Za-z0-9])remux(?![A-Za-z0-9])", re.IGNORECASE)
_RE_DOLBY = re.compile(r"杜比")
_RE_HDR = re.compile(r"(?<![A-Za-z0-9])hdr(?![A-Za-z0-9])", re.IGNORECASE)
_RE_1080P = re.compile(r"(?<![A-Za-z0-9])1080p(?![A-Za-z0-9])", re.IGNORECASE)
_RE_BD = re.compile(r"(?<![A-Za-z0-9])bd(?![A-Za-z0-9])", re.IGNORECASE)
_RE_WEBDL = re.compile(r"(?<![A-Za-z0-9])web[-_ ]?dl(?![A-Za-z0-9])", re.IGNORECASE)
_RE_720P = re.compile(r"(?<![A-Za-z0-9])720p(?![A-Za-z0-9])", re.IGNORECASE)
_RE_CAM = re.compile(r"(?<![A-Za-z0-9])(?:tc|ts|cam)(?![A-Za-z0-9])|枪版|抢先版", re.IGNORECASE)

PLATFORM_LABELS = {
    "quark": "夸克网盘",
    "baidu": "百度网盘",
    "uc": "UC 网盘",
    "aliyun": "阿里云盘",
    "xunlei": "迅雷云盘",
    "115": "115 网盘",
    "tianyi": "天翼云盘",
    "123": "123 云盘",
    "pikpak": "PikPak",
    "magnet": "磁力链接",
    "ed2k": "电驴",
}
_PLATFORM_ALIASES = {
    "ali": "aliyun",
    "alipan": "aliyun",
    "aliyundrive": "aliyun",
    "baidupan": "baidu",
    "baiduyun": "baidu",
    "115pan": "115",
    "123pan": "123",
    "cloud189": "tianyi",
    "thunder": "xunlei",
    "xl": "xunlei",
    "quarkpan": "quark",
    "ucpan": "uc",
}
_SAFE_TOKEN = re.compile(r"^[A-Za-z0-9_-]{4,128}$")
_SAFE_PLAT = re.compile(r"^[a-z0-9_-]{1,24}$")
_CTRL = re.compile(r"[\x00-\x20\x7f]")


# ---------------------------------------------------------------- 纯函数

def _clean(value, limit: int) -> str:
    text = " ".join(str(value or "").split())
    return text if len(text) <= limit else text[:limit - 1] + "…"


def _norm_platform(raw: str) -> str:
    key = str(raw or "").strip().lower()
    if not key:
        return ""
    return _PLATFORM_ALIASES.get(key, key)


def platform_label(platform: str) -> str:
    key = _norm_platform(platform)
    if not key:
        return "网盘"
    return PLATFORM_LABELS.get(key, key.upper())


def validate_base_url(raw: str) -> tuple[str, str]:
    """校验自定义盘搜源地址：空串恢复默认；只允许无账号密码、无空白控制字符的 http/https 地址。"""
    text = str(raw or "").strip()
    if not text:
        return DEFAULT_URL, ""
    if len(text) > 200 or _CTRL.search(text):
        return "", "盘搜地址格式不对（不要包含空格或特殊字符，最多 200 字符）"
    try:
        parsed = urllib.parse.urlsplit(text)
    except ValueError:
        return "", "盘搜地址解析失败"
    if parsed.scheme not in ("http", "https"):
        return "", "盘搜地址必须以 http:// 或 https:// 开头"
    if parsed.username is not None or parsed.password is not None:
        return "", "盘搜地址里不要包含用户名或密码"
    if not parsed.hostname:
        return "", "盘搜地址缺少域名或 IP"
    try:
        port = parsed.port
    except ValueError:
        return "", "盘搜地址端口不正确"
    host = parsed.hostname
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    netloc = f"{host}:{port}" if port else host
    path = parsed.path.rstrip("/")
    cleaned = f"{parsed.scheme}://{netloc}{path}"
    return cleaned, ""


def safe_share_url(raw: str) -> str:
    """只接受安全的分享链接（http/https/magnet/ed2k），拒绝 javascript:/data: 等危险协议。"""
    text = str(raw or "").strip()
    if not text or len(text) > 1000 or _CTRL.search(text):
        return ""
    low = text.lower()
    if low.startswith(("http://", "https://", "magnet:", "ed2k://")):
        return text
    return ""


def _make_link(platform: str, url: str, passcode: str = "", note: str = "") -> dict | None:
    safe_url = safe_share_url(url)
    if not safe_url:
        return None
    plat = _norm_platform(platform) or _guess_platform(safe_url)
    return {
        "platform": plat,
        "platform_label": platform_label(plat),
        "url": safe_url,
        "passcode": _clean(passcode, 40),
        "note": _clean(note, 80),
    }


def _guess_platform(url: str) -> str:
    low = url.lower()
    if low.startswith("magnet:"):
        return "magnet"
    if low.startswith("ed2k://"):
        return "ed2k"
    if "pan.quark.cn" in low:
        return "quark"
    if "pan.baidu.com" in low:
        return "baidu"
    if "drive.uc.cn" in low:
        return "uc"
    if "alipan.com" in low or "aliyundrive.com" in low:
        return "aliyun"
    if "pan.xunlei.com" in low:
        return "xunlei"
    if "115.com" in low or "115cdn.com" in low or "anxia.com" in low:
        return "115"
    if "cloud.189.cn" in low:
        return "tianyi"
    if "123pan.com" in low or "123684.com" in low or "123865.com" in low:
        return "123"
    if "mypikpak.com" in low:
        return "pikpak"
    return "other"


def normalize_panhub_square(data: dict, page: int = 1, page_size: int = SQUARE_PAGE_SIZE) -> tuple[list[dict], bool]:
    """解析 pansou1.com /api/square/resources 响应的 data → (unified_items, has_more)。"""
    payload = data if isinstance(data, dict) else {}
    rows = payload.get("list") if isinstance(payload.get("list"), list) else []
    items = []
    for r in rows:
        if not isinstance(r, dict):
            continue
        title = _clean(r.get("title"), 160)
        if not title:
            continue
        links = []
        for lk in r.get("links") or []:
            if not isinstance(lk, dict):
                continue
            built = _make_link(str(lk.get("platform") or ""), str(lk.get("url") or ""),
                               str(lk.get("passcode") or lk.get("password") or ""), str(lk.get("note") or ""))
            if built is not None:
                links.append(built)
        if not links:
            continue
        plat = links[0]["platform"]
        cat = r.get("category") if isinstance(r.get("category"), dict) else {}
        items.append({
            "id": f"sq:{r.get('id') or len(items)}",
            "title": title,
            "description": _clean(r.get("description") or r.get("tags") or cat.get("name") or "", 200),
            "platform": plat,
            "platform_label": platform_label(plat),
            "datetime": str(r.get("updated_at") or r.get("created_at") or "")[:32],
            "source": _clean(cat.get("name") or "广场", 24),
            "token": "",
            "links": links,
        })
    total = payload.get("total")
    if isinstance(total, int) and not isinstance(total, bool) and total >= 0:
        has_more = page * page_size < total and bool(rows)
    else:
        has_more = len(rows) >= page_size
    return items, has_more


def normalize_panhub_search(data, platform: str = "") -> list[dict]:
    """解析 pansou1.com /api/search 响应的 data（token 列表）→ unified_items。"""
    rows = data if isinstance(data, list) else []
    want = _norm_platform(platform)
    items, seen = [], set()
    for r in rows:
        if not isinstance(r, dict):
            continue
        title = _clean(r.get("title"), 160)
        token = str(r.get("token") or "").strip()
        if not title:
            continue
        plat = _norm_platform(str(r.get("platform") or ""))
        if want and plat and plat != want:
            continue
        links = []
        raw_url = str(r.get("url") or r.get("access_url") or "")
        if raw_url:
            built = _make_link(plat, raw_url, str(r.get("passcode") or r.get("access_pwd") or ""))
            if built is not None:
                links.append(built)
                if not plat:
                    plat = built["platform"]
        if not token and not links:
            continue
        dedupe = token or f"{title}:{links[0]['url']}"
        if dedupe in seen:
            continue
        seen.add(dedupe)
        items.append({
            "id": f"ph:{token or r.get('key') or r.get('resource_id') or len(items)}",
            "title": title,
            "description": _clean(r.get("description") or r.get("note") or "", 200),
            "platform": plat,
            "platform_label": platform_label(plat),
            "datetime": str(r.get("datetime") or r.get("updated_at") or "")[:32],
            "source": _clean(r.get("line") or r.get("source") or "", 24),
            "token": token if _SAFE_TOKEN.match(token) else "",
            "links": links,
        })
    return items


def normalize_fish_pansou(data: dict, platform: str = "") -> list[dict]:
    """解析标准 fish2018/pansou /api/search 响应的 data（merged_by_type / results）→ unified_items。"""
    payload = data if isinstance(data, dict) else {}
    want = _norm_platform(platform)
    items, seen = [], set()

    def add_entry(row: dict, hint_plat: str = ""):
        if not isinstance(row, dict):
            return
        title = _clean(row.get("title") or row.get("note") or "", 160)
        links = []
        raw_links = row.get("links")
        if isinstance(raw_links, list) and raw_links:
            for lk in raw_links:
                if not isinstance(lk, dict):
                    continue
                built = _make_link(
                    str(lk.get("type") or lk.get("platform") or hint_plat),
                    str(lk.get("url") or ""),
                    str(lk.get("password") or lk.get("pwd") or lk.get("passcode") or ""),
                    str(lk.get("note") or ""),
                )
                if built is not None and (not want or built["platform"] == want):
                    links.append(built)
        elif row.get("url"):
            built = _make_link(
                str(row.get("type") or row.get("platform") or hint_plat),
                str(row.get("url") or ""),
                str(row.get("password") or row.get("pwd") or row.get("passcode") or ""),
            )
            if built is not None and (not want or built["platform"] == want):
                links.append(built)
        if not links:
            return
        if not title:
            title = links[0]["url"][:80]
        plat = links[0]["platform"]
        dedupe = (title.lower(), links[0]["url"])
        if dedupe in seen:
            return
        seen.add(dedupe)
        items.append({
            "id": f"ps:{row.get('unique_id') or len(items)}",
            "title": title,
            "description": _clean(row.get("content") or row.get("description") or row.get("note") or "", 200),
            "platform": plat,
            "platform_label": platform_label(plat),
            "datetime": str(row.get("datetime") or "")[:32],
            "source": _clean(row.get("source") or row.get("channel") or "", 32),
            "token": "",
            "links": links,
        })

    merged = payload.get("merged_by_type")
    if isinstance(merged, dict):
        for pkey, rows in merged.items():
            norm_k = _norm_platform(pkey)
            if want and norm_k != want:
                continue
            if isinstance(rows, list):
                for row in rows:
                    add_entry(row, norm_k)
    results = payload.get("results")
    if isinstance(results, list):
        for row in results:
            add_entry(row)
    return items


def _norm_text(raw: str) -> str:
    return _RE_TITLE_NORM.sub("", str(raw or "")).lower()


def _parse_datetime_ts(raw: str) -> float | None:
    text = str(raw or "").strip()
    if not text:
        return None
    if len(text) >= 10:
        iso = text.replace("Z", "+00:00")
        try:
            dt = datetime.fromisoformat(iso)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.timestamp()
        except ValueError:
            pass
        prefix = text[:10]
        try:
            dt = datetime.strptime(prefix, "%Y-%m-%d").replace(tzinfo=timezone.utc)
            return dt.timestamp()
        except ValueError:
            return None
    return None


def _item_text(item: dict) -> str:
    parts = [str(item.get("title") or ""), str(item.get("description") or "")]
    for lk in item.get("links") or []:
        if isinstance(lk, dict) and lk.get("note"):
            parts.append(str(lk.get("note") or ""))
    return " ".join(parts)


def _quality_tier(item: dict) -> int:
    """质量层级：3=4K/HDR/蓝光/原盘/Remux/杜比，2=1080P/BD/WEB-DL，1=720P，0=未知，-1=枪版/TC/TS/CAM。"""
    text = _item_text(item)
    if _RE_CAM.search(text):
        return -1
    if (_RE_4K.search(text) or _RE_BLURAY.search(text) or _RE_DISC.search(text)
            or _RE_REMUX.search(text) or _RE_DOLBY.search(text) or _RE_HDR.search(text)):
        return 3
    if _RE_1080P.search(text) or _RE_BD.search(text) or _RE_WEBDL.search(text):
        return 2
    if _RE_720P.search(text):
        return 1
    return 0


def _append_tag(tags: list[str], tag: str) -> None:
    if tag and tag not in tags and len(tags) < 5:
        tags.append(tag)


def score_pansou_item(item: dict, query: str = "", prefer_platform: str = "",
                      now_ts: float | None = None) -> tuple[int, list[str]]:
    """对单条网盘资源进行纯函数打分与标签提取，返回 (score, tags)。"""
    if not isinstance(item, dict):
        return 0, []
    text = _item_text(item)
    score = 0
    tags: list[str] = []

    # 清晰度 / 画质
    high_tags: list[str] = []
    if _RE_4K.search(text):
        high_tags.append("4K")
    if _RE_HDR.search(text):
        high_tags.append("HDR")
    if _RE_BLURAY.search(text):
        high_tags.append("蓝光")
    if _RE_REMUX.search(text):
        high_tags.append("Remux")
    if _RE_DISC.search(text):
        high_tags.append("原盘")
    if _RE_DOLBY.search(text):
        high_tags.append("杜比")

    if high_tags:
        score += 35
        for tag in high_tags:
            _append_tag(tags, tag)
    elif _RE_1080P.search(text) or _RE_BD.search(text) or _RE_WEBDL.search(text):
        score += 20
        if _RE_1080P.search(text):
            _append_tag(tags, "1080P")
        if _RE_WEBDL.search(text):
            _append_tag(tags, "WEB-DL")
        elif _RE_BD.search(text) and not _RE_1080P.search(text):
            _append_tag(tags, "BD")
    elif _RE_720P.search(text):
        score += 8
        _append_tag(tags, "720P")

    if _RE_CAM.search(text):
        score -= 25
        _append_tag(tags, "枪版")

    # 平台偏好
    plat = _norm_platform(str(item.get("platform") or ""))
    links = [lk for lk in (item.get("links") or []) if isinstance(lk, dict)]
    if not plat and links:
        plat = _norm_platform(str(links[0].get("platform") or ""))
    pref = _norm_platform(prefer_platform)
    if pref and plat == pref:
        score += 28
    else:
        score += _PLATFORM_PRIORITY.get(plat, 0)

    # 完整度与可用性
    if "完结" in text:
        score += 12
        _append_tag(tags, "完结")
    elif "全集" in text or "合集" in text or "更至" in text:
        score += 12
        _append_tag(tags, "全集")

    if any(str(lk.get("url") or "").strip() for lk in links):
        score += 4
    if any(str(lk.get("passcode") or "").strip() for lk in links):
        score += 4

    # 关键词匹配
    q_raw = " ".join(str(query or "").split())
    if q_raw:
        norm_title = _norm_text(str(item.get("title") or ""))
        norm_query = _norm_text(q_raw)
        if norm_query and norm_query in norm_title:
            score += 18
        else:
            tokens = [_norm_text(tok) for tok in q_raw.split()]
            tokens = [tok for tok in tokens if tok]
            if tokens and all(tok in norm_title for tok in tokens):
                score += 12

    # 新鲜度
    dt_ts = _parse_datetime_ts(str(item.get("datetime") or ""))
    if dt_ts is not None:
        ref = time.time() if now_ts is None else float(now_ts)
        age_days = (ref - dt_ts) / 86400.0
        if age_days <= 7.0:
            score += 12
        elif age_days <= 30.0:
            score += 6
        elif age_days > 180.0:
            score -= 8

    return int(score), tags[:5]


def rank_pansou_items(items: list[dict], query: str = "", sort: str = "smart",
                      prefer_platform: str = "", dead_keys: set[str] | None = None,
                      hide_dead: bool = False, now_ts: float | None = None) -> list[dict]:
    """给资源列表附加 score / tags / dead，并按指定模式排序。"""
    mode = str(sort or "smart").strip().lower()
    if mode not in _SORT_MODES:
        mode = "smart"
    dead_set = dead_keys or set()
    ref_ts = time.time() if now_ts is None else float(now_ts)
    enriched: list[dict] = []
    for item in items or []:
        if not isinstance(item, dict):
            continue
        score, tags = score_pansou_item(item, query=query, prefer_platform=prefer_platform, now_ts=ref_ts)
        tok = str(item.get("token") or "")
        links = [lk for lk in (item.get("links") or []) if isinstance(lk, dict)]
        dead = bool((tok and tok in dead_set) or any(str(lk.get("url") or "") in dead_set for lk in links))
        if hide_dead and dead:
            continue
        row = dict(item)
        row["score"] = score
        row["tags"] = tags
        row["dead"] = dead
        enriched.append(row)

    if mode == "time":
        enriched.sort(key=lambda x: (str(x.get("datetime") or ""), int(x.get("score") or 0)), reverse=True)
    elif mode == "quality":
        enriched.sort(
            key=lambda x: (_quality_tier(x), int(x.get("score") or 0), str(x.get("datetime") or "")),
            reverse=True,
        )
    else:
        enriched.sort(
            key=lambda x: (not bool(x.get("dead")), int(x.get("score") or 0), str(x.get("datetime") or "")),
            reverse=True,
        )
    return enriched


def _is_allowed_check_url(raw: str) -> str:
    text = str(raw or "").strip()
    if not text or len(text) > 1000 or _CTRL.search(text):
        return ""
    try:
        parsed = urllib.parse.urlsplit(text)
    except ValueError:
        return ""
    if parsed.scheme not in ("http", "https"):
        return ""
    if parsed.username is not None or parsed.password is not None:
        return ""
    host = (parsed.hostname or "").lower()
    if host not in ALLOWED_CHECK_HOSTS:
        return ""
    try:
        port = parsed.port
    except ValueError:
        return ""
    if port not in (None, 80, 443):
        return ""
    return text


class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        resolved = urllib.parse.urljoin(req.full_url, str(newurl or ""))
        if not _is_allowed_check_url(resolved):
            return None
        return super().redirect_request(req, fp, code, msg, headers, resolved)


def check_share_url(url: str, opener=None, timeout: float = CHECK_TIMEOUT_S) -> str:
    """严格白名单 SSRF 防护的公网网盘分享链接存活检测，返回 'alive' | 'dead' | 'unknown'。"""
    safe = _is_allowed_check_url(url)
    if not safe:
        return "unknown"
    client = opener if opener is not None else urllib.request.build_opener(
        urllib.request.ProxyHandler({}), _SafeRedirectHandler(),
    )
    req = urllib.request.Request(
        safe,
        headers={"User-Agent": UA, "Range": "bytes=0-8191"},
        method="GET",
    )
    status = 0
    raw = b""
    try:
        with client.open(req, timeout=timeout) as resp:
            status = int(getattr(resp, "status", None) or resp.getcode() or 0)
            if status in (200, 206, 301, 302, 303, 307, 308):
                raw = resp.read(CHECK_MAX_BYTES) or b""
    except urllib.error.HTTPError as err:
        code = int(getattr(err, "code", 0) or 0)
        try:
            err.close()
        except Exception:  # noqa: BLE001
            pass
        if code in (404, 410):
            return "dead"
        return "unknown"
    except (OSError, ValueError, urllib.error.URLError):
        return "unknown"

    if status in (404, 410):
        return "dead"
    if status in (403, 429):
        return "unknown"
    if status not in (200, 206, 301, 302, 303, 307, 308):
        return "unknown"

    text = raw.decode("utf-8", errors="ignore")
    low = text.lower()
    if any(p in low for p in _CAPTCHA_PHRASES):
        return "unknown"
    if any(p in text or p in low for p in _DEAD_PHRASES):
        return "dead"
    return "alive"


# ---------------------------------------------------------------- 配置存储（pansou.json）

class ConfigStore:
    """<data>/pansou.json：{"base_url": str, "mode": "auto"|"panhub"|"pansou"}，权限 0600 原子写入。"""

    def __init__(self, path: Path):
        self.path = Path(path)
        self.lock = threading.RLock()

    def load(self) -> dict:
        with self.lock:
            try:
                raw = json.loads(self.path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                raw = {}
            if not isinstance(raw, dict):
                raw = {}
            base, err = validate_base_url(str(raw.get("base_url") or ""))
            if err or not base:
                base = DEFAULT_URL
            mode = str(raw.get("mode") or "auto")
            if mode not in MODES:
                mode = "auto"
            return {"base_url": base, "mode": mode}

    def save(self, base_url: str, mode: str) -> dict:
        with self.lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            data = {"base_url": base_url, "mode": mode if mode in MODES else "auto"}
            tmp = self.path.with_name(f".{self.path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as handle:
                    json.dump(data, handle, ensure_ascii=False)
                os.chmod(tmp, 0o600)
                os.replace(tmp, self.path)
            except BaseException:
                try:
                    os.unlink(tmp)
                except OSError:
                    pass
                raise
            return data


# ---------------------------------------------------------------- 服务

def _http_json(url: str, data: dict | None = None) -> dict:
    headers = {"User-Agent": UA, "Accept": "application/json"}
    body = None
    if data is not None:
        body = json.dumps(data).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=body, headers=headers, method="POST" if body is not None else "GET")
    with urllib.request.urlopen(req, timeout=TIMEOUT_S) as resp:
        raw = resp.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise ValueError("响应过大")
    parsed = json.loads(raw.decode("utf-8"))
    if not isinstance(parsed, dict):
        raise ValueError("响应不是 JSON 对象")
    return parsed


def _is_default_panhub(base_url: str) -> bool:
    try:
        host = (urllib.parse.urlsplit(base_url).hostname or "").lower()
    except ValueError:
        return False
    return host == "pansou1.com" or host.endswith(".pansou1.com")


def _trim_cache(cache: dict, limit: int = CACHE_MAX) -> None:
    while len(cache) > limit:
        cache.pop(next(iter(cache)), None)


def _qr_svg(url: str) -> str:
    if not url:
        return ""
    try:
        return qr.svg(url, dark="#111111", light="#ffffff")
    except (qr.DataTooLong, ValueError):
        return ""


class PanSou:
    def __init__(self, relay, config_path: Path, fetch_json=None, clock=time.time,
                 monotonic=time.monotonic, check_opener=None):
        self.relay = relay
        self.store = ConfigStore(config_path)
        self.fetch_json = fetch_json or _http_json
        self.clock = clock
        self.monotonic = monotonic
        self.check_opener = check_opener
        self.lock = threading.RLock()
        self._detected_mode: dict[str, str] = {}
        self._categories: tuple[float, str, list[dict]] | None = None
        self._hot: tuple[float, str, list[str]] | None = None
        self._square: dict[tuple[str, int, int], tuple[float, list[dict], bool]] = {}
        self._search: dict[tuple[str, str, str, str], tuple[float, str, list[dict]]] = {}
        self._resolve: dict[tuple[str, str], tuple[float, dict]] = {}
        self._dead: dict[str, float] = {}

    def _clear_cache(self) -> None:
        with self.lock:
            self._detected_mode.clear()
            self._categories = None
            self._hot = None
            self._square.clear()
            self._search.clear()
            self._resolve.clear()

    def _mark_dead(self, key: str) -> None:
        k = str(key or "").strip()
        if not k:
            return
        with self.lock:
            self._dead[k] = self.monotonic()
            _trim_cache(self._dead, CACHE_MAX * 4)

    def _dead_keys(self) -> set[str]:
        now = self.monotonic()
        with self.lock:
            expired = [k for k, ts in self._dead.items() if now - ts >= DEAD_TTL_S]
            for k in expired:
                self._dead.pop(k, None)
            return set(self._dead.keys())

    def _search_response(self, query: str, plat: str, mode: str, base: str,
                         raw_items: list[dict], sort: str = "smart",
                         hide_dead: bool = False, prefer: str = "",
                         cooldown: int = 0) -> dict:
        norm_sort = str(sort or "smart").strip().lower()
        if norm_sort not in _SORT_MODES:
            norm_sort = "smart"
        hide = bool(hide_dead)
        dead_keys = self._dead_keys()
        ranked = rank_pansou_items(
            raw_items,
            query=query,
            sort=norm_sort,
            prefer_platform=prefer,
            dead_keys=dead_keys,
            hide_dead=False,
            now_ts=self.clock(),
        )
        if hide:
            filtered_dead = sum(1 for item in ranked if item.get("dead"))
            items = [item for item in ranked if not item.get("dead")]
        else:
            filtered_dead = 0
            items = ranked
        ans = {
            "ok": True, "q": query, "platform": plat, "mode": mode,
            "base_url": base, "items": items, "total": len(items),
            "sort": norm_sort, "hide_dead": hide, "filtered_dead": filtered_dead,
        }
        if cooldown > 0:
            ans["cooldown"] = cooldown
        return ans

    def _drive_ready(self) -> bool:
        try:
            return clouddrive.running_port(self.relay) > 0
        except Exception:  # noqa: BLE001
            return False

    def config_view(self, caller) -> dict:
        cfg = self.store.load()
        return {
            "ok": True,
            "base_url": cfg["base_url"],
            "mode": cfg["mode"],
            "default_url": DEFAULT_URL,
            "can_edit": getattr(caller, "role", "") == "admin",
            "drive_ready": self._drive_ready(),
        }

    def set_config(self, caller, body: dict) -> tuple[int, dict]:
        if getattr(caller, "role", "") != "admin":
            return 403, {"ok": False, "error": "只有管理员可以修改盘搜源"}
        if not isinstance(body, dict):
            return 400, {"ok": False, "error": "请求格式不对"}
        cur = self.store.load()
        base = cur["base_url"]
        if "base_url" in body:
            cleaned, err = validate_base_url(str(body.get("base_url") or ""))
            if err:
                return 400, {"ok": False, "error": err}
            base = cleaned
        mode = cur["mode"]
        if "mode" in body:
            raw_mode = str(body.get("mode") or "auto").strip().lower()
            if raw_mode not in MODES:
                return 400, {"ok": False, "error": "模式必须是 auto / panhub / pansou"}
            mode = raw_mode
        self.store.save(base, mode)
        self._clear_cache()
        self.relay.log(f"盘搜源已更新：{base}（mode={mode}）")
        return 200, self.config_view(caller)

    def _get_categories(self, base: str, fresh: bool = False) -> list[dict]:
        now = self.monotonic()
        with self.lock:
            if (not fresh and self._categories is not None
                    and self._categories[1] == base and now - self._categories[0] < SQUARE_TTL_S):
                return list(self._categories[2])
        ans = self.fetch_json(f"{base}/api/square/categories")
        rows = ans.get("data") if isinstance(ans, dict) and ans.get("code") == 0 else None
        if not isinstance(rows, list):
            raise ValueError("不支持广场分类接口")
        cats = []
        for r in rows:
            if not isinstance(r, dict) or not isinstance(r.get("id"), int):
                continue
            cats.append({
                "id": int(r["id"]),
                "name": _clean(r.get("name"), 20),
                "slug": _clean(r.get("slug"), 24),
                "icon": _clean(r.get("icon"), 8),
            })
        with self.lock:
            self._categories = (self.monotonic(), base, cats)
        return list(cats)

    def _get_hot(self, base: str, fresh: bool = False) -> list[str]:
        now = self.monotonic()
        with self.lock:
            if (not fresh and self._hot is not None
                    and self._hot[1] == base and now - self._hot[0] < SQUARE_TTL_S):
                return list(self._hot[2])
        try:
            ans = self.fetch_json(f"{base}/api/search/hot")
            rows = ans.get("data") if isinstance(ans, dict) and ans.get("code") == 0 else None
            words = []
            if isinstance(rows, list):
                for r in rows:
                    w = _clean(r.get("word") if isinstance(r, dict) else r, 40)
                    if w and w not in words:
                        words.append(w)
                    if len(words) >= 12:
                        break
        except (OSError, ValueError, urllib.error.URLError):
            words = []
        with self.lock:
            self._hot = (self.monotonic(), base, words)
        return list(words)

    def square(self, category: int = 0, page: int = 1, fresh: bool = False) -> dict:
        cfg = self.store.load()
        base = cfg["base_url"]
        mode = cfg["mode"]
        cat = max(0, int(category or 0))
        pg = max(1, min(50, int(page or 1)))
        if mode == "pansou":
            return {
                "ok": True, "supported": False, "base_url": base, "mode": mode,
                "message": "当前自定义 PanSou 源仅支持关键词搜索，请直接输入片名搜索",
                "categories": [], "hot": [], "items": [], "page": 1, "more": False,
            }
        with self.lock:
            detected = self._detected_mode.get(base)
        if mode == "auto" and detected == "pansou":
            return {
                "ok": True, "supported": False, "base_url": base, "mode": mode,
                "message": "当前自定义 PanSou 源仅支持关键词搜索，请直接输入片名搜索",
                "categories": [], "hot": [], "items": [], "page": 1, "more": False,
            }
        try:
            categories = self._get_categories(base, fresh=(fresh and pg == 1))
        except (OSError, ValueError, urllib.error.URLError) as error:
            if mode == "auto" and not _is_default_panhub(base):
                with self.lock:
                    self._detected_mode[base] = "pansou"
                return {
                    "ok": True, "supported": False, "base_url": base, "mode": mode,
                    "message": "当前自定义 PanSou 源仅支持关键词搜索，请直接输入片名搜索",
                    "categories": [], "hot": [], "items": [], "page": 1, "more": False,
                }
            self.relay.log(f"盘搜广场加载失败：{type(error).__name__}")
            return {
                "ok": False, "supported": True, "base_url": base, "mode": mode,
                "error": "连不上盘搜源，请检查网络或在「盘搜源设置」更换地址",
                "categories": [], "hot": [], "items": [], "page": pg, "more": False,
            }
        hot = self._get_hot(base, fresh=(fresh and pg == 1))
        key = (base, cat, pg)
        now = self.monotonic()
        with self.lock:
            cached = self._square.get(key)
        if cached is not None:
            age = now - cached[0]
            if fresh and age < FRESH_GAP_S:
                return {
                    "ok": True, "supported": True, "base_url": base, "mode": "panhub",
                    "categories": categories, "hot": hot, "category": cat,
                    "items": cached[1], "page": pg, "more": cached[2],
                    "cooldown": max(1, int(FRESH_GAP_S - age)),
                }
            if not fresh and age < SQUARE_TTL_S:
                return {
                    "ok": True, "supported": True, "base_url": base, "mode": "panhub",
                    "categories": categories, "hot": hot, "category": cat,
                    "items": cached[1], "page": pg, "more": cached[2],
                }
        params = {"page": str(pg), "page_size": str(SQUARE_PAGE_SIZE)}
        if cat > 0:
            params["category_id"] = str(cat)
        try:
            ans = self.fetch_json(f"{base}/api/square/resources?{urllib.parse.urlencode(params)}")
        except (OSError, ValueError, urllib.error.URLError) as error:
            self.relay.log(f"盘搜资源列表失败：{type(error).__name__}")
            return {
                "ok": False, "supported": True, "base_url": base, "mode": "panhub",
                "error": "盘搜资源列表加载失败，请稍后重试",
                "categories": categories, "hot": hot, "category": cat,
                "items": [], "page": pg, "more": False,
            }
        items, has_more = normalize_panhub_square(ans.get("data") if isinstance(ans, dict) else {}, pg, SQUARE_PAGE_SIZE)
        items.sort(key=lambda x: str(x.get("datetime") or ""), reverse=True)
        with self.lock:
            self._detected_mode[base] = "panhub"
            self._square[key] = (self.monotonic(), items, has_more)
            _trim_cache(self._square)
        return {
            "ok": True, "supported": True, "base_url": base, "mode": "panhub",
            "categories": categories, "hot": hot, "category": cat,
            "items": items, "page": pg, "more": has_more,
        }

    def search(self, q: str, platform: str = "", fresh: bool = False,
               sort: str = "smart", hide_dead: bool = False, prefer: str = "") -> dict:
        query = " ".join(str(q or "").split())
        if not query:
            return {"ok": False, "error": "请输入要搜索的关键词"}
        if len(query) > QUERY_MAX:
            return {"ok": False, "error": f"关键词太长（最多 {QUERY_MAX} 个字符）"}
        plat = _norm_platform(platform)
        if plat and not _SAFE_PLAT.match(plat):
            plat = ""
        cfg = self.store.load()
        base = cfg["base_url"]
        mode = cfg["mode"]
        key = (base, mode, query, plat)
        now = self.monotonic()
        with self.lock:
            cached = self._search.get(key)
        if cached is not None:
            age = now - cached[0]
            if fresh and age < FRESH_GAP_S:
                return self._search_response(
                    query, plat, cached[1], base, cached[2],
                    sort=sort, hide_dead=hide_dead, prefer=prefer,
                    cooldown=max(1, int(FRESH_GAP_S - age)),
                )
            if not fresh and age < SEARCH_TTL_S:
                return self._search_response(
                    query, plat, cached[1], base, cached[2],
                    sort=sort, hide_dead=hide_dead, prefer=prefer,
                )

        def do_panhub() -> tuple[str, list[dict]]:
            params = {"q": query}
            if plat:
                params["platform"] = plat
            ans = self.fetch_json(f"{base}/api/search?{urllib.parse.urlencode(params)}")
            if isinstance(ans, dict) and ans.get("code") not in (0, None):
                raise ValueError(str(ans.get("msg") or ans.get("message") or "搜索失败"))
            data = ans.get("data") if isinstance(ans, dict) else None
            if isinstance(data, dict) and ("merged_by_type" in data or "results" in data):
                return "pansou", normalize_fish_pansou(data, plat)
            return "panhub", normalize_panhub_search(data, plat)

        def do_fish() -> tuple[str, list[dict]]:
            params = {"kw": query, "res": "merge", "src": "all"}
            ans = self.fetch_json(f"{base}/api/search?{urllib.parse.urlencode(params)}")
            if isinstance(ans, dict) and ans.get("code") not in (0, None):
                raise ValueError(str(ans.get("msg") or ans.get("message") or "搜索失败"))
            data = ans.get("data") if isinstance(ans, dict) else None
            if isinstance(data, list):
                return "panhub", normalize_panhub_search(data, plat)
            return "pansou", normalize_fish_pansou(data if isinstance(data, dict) else {}, plat)

        try:
            if mode == "panhub" or (mode == "auto" and _is_default_panhub(base)):
                used_mode, items = do_panhub()
            elif mode == "pansou":
                used_mode, items = do_fish()
            else:
                try:
                    used_mode, items = do_fish()
                except (OSError, ValueError, urllib.error.URLError):
                    used_mode, items = do_panhub()
        except (OSError, ValueError, urllib.error.URLError) as error:
            self.relay.log(f"盘搜搜索失败（{base}）：{type(error).__name__}")
            return {"ok": False, "error": "盘搜源请求失败，请检查网络或在设置中更换盘搜源"}

        items.sort(key=lambda x: str(x.get("datetime") or ""), reverse=True)
        with self.lock:
            self._detected_mode[base] = used_mode
            self._search[key] = (self.monotonic(), used_mode, items)
            _trim_cache(self._search)
        return self._search_response(
            query, plat, used_mode, base, items,
            sort=sort, hide_dead=hide_dead, prefer=prefer,
        )

    def resolve(self, body: dict) -> dict:
        if not isinstance(body, dict):
            return {"ok": False, "error": "请求格式不对"}
        raw_url = str(body.get("url") or "").strip()
        if raw_url:
            url = safe_share_url(raw_url)
            if not url:
                return {"ok": False, "error": "分享链接格式不安全或不受支持"}
            plat = _norm_platform(str(body.get("platform") or "")) or _guess_platform(url)
            return {
                "ok": True,
                "url": url,
                "passcode": _clean(body.get("passcode") or "", 40),
                "platform": plat,
                "platform_label": platform_label(plat),
                "expire_at": "",
                "qr_svg": _qr_svg(url),
            }
        token = str(body.get("token") or "").strip()
        if not token or not _SAFE_TOKEN.match(token):
            return {"ok": False, "error": "缺少有效的资源令牌"}
        cfg = self.store.load()
        base = cfg["base_url"]
        ck = (base, token)
        now = self.monotonic()
        with self.lock:
            cached = self._resolve.get(ck)
            if cached is not None and now - cached[0] < RESOLVE_TTL_S:
                return dict(cached[1])
        try:
            ans = self.fetch_json(f"{base}/api/fetch", data={"token": token})
        except (OSError, ValueError, urllib.error.URLError) as error:
            self.relay.log(f"盘搜换取链接失败：{type(error).__name__}")
            return {"ok": False, "error": "暂时无法从盘搜源获取分享链接（可能触发了站方配额或网络不通）"}
        if not isinstance(ans, dict) or ans.get("code") not in (0, None):
            raw_msg = str(ans.get("msg") or ans.get("message") or "") if isinstance(ans, dict) else ""
            msg = _clean(raw_msg or "获取分享链接失败", 80)
            low_msg = raw_msg.lower()
            if any(p in raw_msg or p in low_msg for p in _RESOLVE_DEAD_PHRASES):
                self._mark_dead(token)
                data_obj = ans.get("data") if isinstance(ans, dict) and isinstance(ans.get("data"), dict) else {}
                dead_url = safe_share_url(str(data_obj.get("access_url") or data_obj.get("url") or ""))
                if dead_url:
                    self._mark_dead(dead_url)
            return {"ok": False, "error": msg}
        data = ans.get("data") if isinstance(ans.get("data"), dict) else {}
        url = safe_share_url(str(data.get("access_url") or data.get("url") or ""))
        if not url:
            self._mark_dead(token)
            return {"ok": False, "error": "盘搜源没有返回有效的分享链接（可能已失效或需登录源站）"}
        plat = _norm_platform(str(data.get("platform") or "")) or _guess_platform(url)
        result = {
            "ok": True,
            "url": url,
            "passcode": _clean(data.get("access_pwd") or data.get("passcode") or data.get("password") or "", 40),
            "platform": plat,
            "platform_label": platform_label(plat),
            "expire_at": str(data.get("expire_at") or "")[:32],
            "qr_svg": _qr_svg(url),
        }
        with self.lock:
            self._resolve[ck] = (self.monotonic(), result)
            _trim_cache(self._resolve)
        return dict(result)

    def check_urls(self, body: dict) -> dict:
        if not isinstance(body, dict):
            return {"ok": False, "error": "请求格式不对"}
        raw_urls = body.get("urls")
        if not isinstance(raw_urls, list):
            return {"ok": False, "error": "urls 必须是数组"}
        urls: list[str] = []
        seen: set[str] = set()
        for item in raw_urls:
            u = str(item or "").strip()
            if not u or u in seen:
                continue
            seen.add(u)
            urls.append(u)
            if len(urls) >= CHECK_MAX_URLS:
                break
        if not urls:
            return {"ok": True, "results": {}, "dead_count": 0}
        results: dict[str, str] = {}
        workers = min(CHECK_WORKERS, len(urls))
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futs = {u: pool.submit(check_share_url, u, self.check_opener, CHECK_TIMEOUT_S) for u in urls}
            for u, fut in futs.items():
                try:
                    status = fut.result()
                except Exception:  # noqa: BLE001
                    status = "unknown"
                results[u] = status
                if status == "dead":
                    self._mark_dead(u)
        dead_count = sum(1 for s in results.values() if s == "dead")
        return {"ok": True, "results": results, "dead_count": dead_count}


# ---------------------------------------------------------------- web.py 转过来的请求

def attach(relay) -> "PanSou | None":
    if relay.selfhost is None or relay.accounts is None:
        return None
    return PanSou(relay, Path(relay.accounts.path).parent / "pansou.json", clock=relay.clock)


def caller_of(handler, relay):
    if getattr(relay, "pansou", None) is None:
        return None
    caller = handler._caller()
    if caller is None or caller.guest or caller.user is None:
        return None
    return caller


def get(handler, relay, path: str) -> bool:
    if path not in (PREFIX + "/config", PREFIX + "/square", PREFIX + "/search"):
        return False
    caller = caller_of(handler, relay)
    if caller is None:
        handler._not_found()
        return True
    ps = relay.pansou
    query = handler._query()
    if path == PREFIX + "/config":
        handler._json(ps.config_view(caller))
    elif path == PREFIX + "/square":
        cat_s = query.get("category") or "0"
        pg_s = query.get("page") or "1"
        cat = int(cat_s) if cat_s.isdigit() and len(cat_s) < 6 else 0
        pg = int(pg_s) if pg_s.isdigit() and len(pg_s) < 4 else 1
        handler._json(ps.square(category=cat, page=pg, fresh=query.get("fresh") == "1"))
    else:
        handler._json(ps.search(
            query.get("q") or "",
            platform=query.get("platform") or "",
            fresh=query.get("fresh") == "1",
            sort=query.get("sort") or "smart",
            hide_dead=query.get("hide_dead") in ("1", "true", "yes"),
            prefer=query.get("prefer") or "",
        ))
    return True


def post(handler, relay, path: str) -> bool:
    if path not in (PREFIX + "/config", PREFIX + "/resolve", PREFIX + "/check"):
        return False
    body = accountfeeds.read_body(handler)
    caller = caller_of(handler, relay)
    if caller is None:
        handler._not_found()
        return True
    if body is None:
        handler._json({"ok": False, "error": "请求格式不对"}, 400)
        return True
    if path == PREFIX + "/config":
        status, ans = relay.pansou.set_config(caller, body)
        handler._json(ans, status)
    elif path == PREFIX + "/check":
        handler._json(relay.pansou.check_urls(body))
    else:
        handler._json(relay.pansou.resolve(body))
    return True
