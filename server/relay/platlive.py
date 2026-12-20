"""B 站直播与 YouTube 直播的频道列表与流地址解析（server/relay/platlive.py）。

只用标准库：
- GET /api/live/bilibili[?q=关键词]   家人：已关注的开播主播（登录 B 站时）+ 在线热门直播间，访客 404
- GET /api/live/youtube[?q=关键词]    家人：经本机 ytnode /yt/live 拉取正在直播的 YouTube 频道，访客 404

播放经 home._pc_body -> web.Relay.watch_direct 走 watch.py（HLS 转封装/直推）。
"""

from __future__ import annotations

import json
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from . import bilibili, home
from .bilibili import SourceError

PREFIX = "/api/live/"
CACHE_S = 45.0
TIMEOUT_S = 10.0
_ROOM_RE = re.compile(r"^\d{1,12}$")
_YT_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")

_CACHE_LOCK = threading.Lock()
_CACHE: dict[tuple, tuple[float, list[dict]]] = {}


def _https_cover(raw: str) -> str:
    url = str(raw or "").strip()
    if url.startswith("//"):
        url = "https:" + url
    if url.startswith("http://"):
        url = "https://" + url[7:]
    return home.thumb(url) if url.startswith("https://") else ""


def _https_face(raw: str) -> str:
    url = str(raw or "").strip()
    if url.startswith("//"):
        url = "https:" + url
    if url.startswith("http://"):
        url = "https://" + url[7:]
    return home.thumb(url, "f") if url.startswith("https://") else ""


def _get_json(url: str, headers: dict, opener=None, timeout: float = TIMEOUT_S) -> dict:
    req = urllib.request.Request(url, headers=headers)
    fn = opener or urllib.request.urlopen
    with fn(req, timeout=timeout) as resp:
        return json.loads(resp.read(2 * 1024 * 1024).decode("utf-8", "replace"))


def _login_cookie(login) -> str:
    if login is None:
        return ""
    for attr in ("cookie", "cookie_header"):
        val = getattr(login, attr, None)
        if callable(val):
            try:
                val = val()
            except Exception:  # noqa: BLE001
                val = ""
        if isinstance(val, str) and val.strip():
            return val.strip()
    return ""


def fetch_bilibili_live(relay, user_id: int | None, query: str = "", opener=None) -> dict:
    """获取 B 站直播间列表（已关注的开播主播优先 + 热门在线直播间），带 45 秒内存缓存。"""
    q = " ".join(str(query or "").split())[:60]
    key = ("bili", user_id, q.lower())
    now = time.monotonic()
    with _CACHE_LOCK:
        hit = _CACHE.get(key)
        if hit is not None and now - hit[0] < CACHE_S:
            return {"ok": True, "items": [dict(x) for x in hit[1]]}

    base_hdrs = {"User-Agent": bilibili.UA, "Referer": "https://live.bilibili.com/"}
    login = relay.bili_login(user_id) if user_id is not None and hasattr(relay, "bili_login") else None
    cookie = _login_cookie(login)

    items: list[dict] = []
    seen: set[str] = set()

    def add_room(row: dict, followed: bool = False) -> None:
        room = str(row.get("roomid") or row.get("room_id") or "").strip()
        if not _ROOM_RE.match(room) or room in seen:
            return
        title = " ".join(str(row.get("title") or "").split())[:100]
        uname = " ".join(str(row.get("uname") or "").split())[:60]
        area = " ".join(str(row.get("area_name") or row.get("area_v2_name") or "").split())[:40]
        online = int(row.get("online") or row.get("watched_num") or 0)
        cover_raw = row.get("cover") or row.get("user_cover") or row.get("system_cover") or row.get("keyframe") or ""
        face_raw = row.get("face") or row.get("uface") or ""
        if q:
            hay = f"{title} {uname} {area} {room}".lower()
            if q.lower() not in hay:
                return
        seen.add(room)
        items.append({
            "room": room,
            "title": title or f"直播间 {room}",
            "uname": uname,
            "area": area,
            "online": max(0, online),
            "followed": bool(followed),
            "cover": _https_cover(cover_raw),
            "face": _https_face(face_raw),
        })

    if cookie:
        try:
            f_hdrs = dict(base_hdrs, Cookie=cookie)
            f_data = _get_json(
                "https://api.live.bilibili.com/xlive/web-ucenter/user/following?page=1&page_size=24",
                f_hdrs,
                opener=opener,
            )
            for row in ((f_data.get("data") or {}).get("list") or []):
                if isinstance(row, dict) and int(row.get("live_status") or 0) == 1:
                    add_room(row, followed=True)
        except Exception:  # noqa: BLE001
            pass

    got_hot = False
    for url in (
        "https://api.live.bilibili.com/room/v3/area/getRoomList?platform=web&parent_area_id=0&cate_id=0&area_id=0&sort_type=online&page=1&page_size=24",
        "https://api.live.bilibili.com/xlive/web-interface/v1/webMain/getList?platform=web",
    ):
        try:
            data = _get_json(url, base_hdrs, opener=opener)
            payload = data.get("data") or {}
            lst = payload.get("list") or payload.get("recommend_room_list") or []
            if isinstance(lst, list) and lst:
                for row in lst:
                    if isinstance(row, dict):
                        add_room(row, followed=False)
                got_hot = True
                break
        except Exception:  # noqa: BLE001
            continue

    if not items and not got_hot:
        return {"ok": False, "error": "暂时连不上 B 站直播，请稍后再试", "items": []}

    with _CACHE_LOCK:
        _CACHE[key] = (now, [dict(x) for x in items])
        if len(_CACHE) > 64:
            _CACHE.pop(next(iter(_CACHE)))
    return {"ok": True, "items": items}


def bilibili_live_url(room_id: str, login=None, opener=None) -> str:
    """取 B 站直播间可播地址（优先 http_hls ts/fmp4，回退 http_stream flv）。"""
    room = str(room_id or "").strip()
    if not _ROOM_RE.match(room):
        raise SourceError("B 站直播间号不对", permanent=True, reason="bad")
    hdrs = {"User-Agent": bilibili.UA, "Referer": f"https://live.bilibili.com/{room}"}
    cookie = _login_cookie(login)
    if cookie:
        hdrs["Cookie"] = cookie
    url = ("https://api.live.bilibili.com/xlive/web-room/v2/index/getRoomPlayInfo"
           f"?room_id={room}&protocol=0,1&format=0,1,2&codec=0,1&qn=10000&platform=web")
    try:
        data = _get_json(url, hdrs, opener=opener)
    except Exception as error:  # noqa: BLE001
        raise SourceError(f"B 站直播间连不上：{type(error).__name__}", reason="error") from None
    info = data.get("data") or {}
    if int(info.get("live_status") or 0) != 1:
        raise SourceError("这个直播间现在没开播", permanent=True, reason="offline")
    streams = ((info.get("playurl_info") or {}).get("playurl") or {}).get("stream") or []
    candidates: list[tuple[int, str]] = []
    for s in streams:
        proto = s.get("protocol_name") or ""
        for f in (s.get("format") or []):
            fname = f.get("format_name") or ""
            for c in (f.get("codec") or []):
                base = str(c.get("base_url") or "")
                uinfos = c.get("url_info") or []
                if not base or not uinfos:
                    continue
                host = str(uinfos[0].get("host") or "")
                extra = str(uinfos[0].get("extra") or "")
                full = host + base + extra
                if not full.startswith(("http://", "https://")):
                    continue
                rank = 0 if (proto == "http_hls" and fname == "ts") else (
                    1 if proto == "http_hls" else (2 if fname == "flv" else 3)
                )
                candidates.append((rank, full))
    if not candidates:
        raise SourceError("没取到这个直播间的播放地址", reason="error")
    candidates.sort(key=lambda item: item[0])
    return candidates[0][1]


def fetch_youtube_live(relay, query: str = "") -> dict:
    """经本机 ytnode /yt/live 获取 YouTube 正在直播列表。"""
    yt = relay.clients.get("youtube")
    if yt is None:
        return {"ok": False, "error": "YouTube 还没配置好", "items": []}
    fetcher = getattr(yt, "_fetch", None)
    if fetcher is None:
        return {"ok": False, "error": "当前节点不支持 YouTube 直播列表", "items": []}
    q = " ".join(str(query or "").split())[:60]
    key = ("yt", q.lower())
    now = time.monotonic()
    with _CACHE_LOCK:
        hit = _CACHE.get(key)
        if hit is not None and now - hit[0] < CACHE_S:
            return {"ok": True, "items": [dict(x) for x in hit[1]]}
    try:
        answer = fetcher("/yt/live", {"q": q, "n": 18}, timeout=25)
    except Exception as error:  # noqa: BLE001
        return {"ok": False, "error": f"YouTube 直播暂时取不到（{type(error).__name__}）", "items": []}
    raw_items = (answer or {}).get("items") or []
    items: list[dict] = []
    for row in raw_items:
        vid = str(row.get("id") or "")
        if not _YT_ID_RE.match(vid):
            continue
        items.append({
            "id": vid,
            "title": str(row.get("title") or vid)[:100],
            "uname": str(row.get("channel") or "YouTube 直播")[:60],
            "viewers": max(0, int(row.get("viewers") or 0)),
            "cover": home.youtube_cover(vid),
        })
    with _CACHE_LOCK:
        _CACHE[key] = (now, [dict(x) for x in items])
        if len(_CACHE) > 64:
            _CACHE.pop(next(iter(_CACHE)))
    return {"ok": True, "items": items}


def get(handler, relay, path: str) -> bool:
    if not path.startswith(PREFIX):
        return False
    name = path[len(PREFIX):]
    if name not in ("bilibili", "youtube"):
        return False
    caller = handler._caller() if hasattr(handler, "_caller") else None
    if caller is None or caller.guest or caller.user is None:
        handler._not_found()
        return True
    parsed = urllib.parse.urlparse(handler.path)
    q = (urllib.parse.parse_qs(parsed.query).get("q") or [""])[0]
    if name == "bilibili":
        handler._json(fetch_bilibili_live(relay, caller.user, q))
    else:
        handler._json(fetch_youtube_live(relay, q))
    return True
