"""优酷 / 腾讯视频 / 爱奇艺 / 芒果 TV（方案 1 混合双模式：统一卡片检索/榜单 + 官方扫码登录持久化 + 原生内嵌播放保 VIP 1080P/4K）。

只在自建 / 电脑客户端提供；云端和访客一律 404。访问内地视频平台接口使用直连 opener（ProxyHandler({})），
避免为 YouTube 配置的本地代理把国内视频平台请求弄断。

    GET  /api/cnplat/status                         登录态、最近观看、cookie 同步目录状态
    GET  /api/cnplat/history?site=<site>[&fresh=1]  真实登录用户观看历史（未登录/过期/不支持返回 state=login 并以本地记录兜底）
    GET  /api/cnplat/favorites?site=<site>[&fresh=1] 账号在追/收藏（腾讯视频直连 VideoListService/getAlbumList）
    GET  /api/cnplat/catalog?site=<site>&tab=tv|movie|anime|variety&page=1[&fresh=1]
    GET  /api/cnplat/search?site=<site>&q=<词>[&page=1&fresh=1]
    GET  /api/cnplat/thumb?u=<封面地址>              仅代理允许图床域名（qpic.cn / gtimg.cn / ykimg.com / alicdn.com / iqiyipic.com / mgtv.com / hitv.com）
    POST /api/cnplat/session                        {"site", "logged_in", "cookies_netscape"?}
                                                    保存登录状态；Netscape cookies 只保留对应域名写入 websites/cookies/
    POST /api/cnplat/watch                          {"site", "url", "title", "id"?, "poster"?, "episode"?, "action"?}
                                                    记录、移除单条或清空最近观看（action="clear"）
    POST /api/cnplat/like                           {"site", "url", "title", "id"?, "poster"?, "episode"?, "action"?}
                                                    点赞或取消点赞（action="toggle"|"add"|"remove"）
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

PREFIX = "/api/cnplat"
SITES = ("qq", "youku", "iqiyi", "mgtv")
SITE_LABELS = {"qq": "腾讯视频", "youku": "优酷", "iqiyi": "爱奇艺", "mgtv": "芒果 TV"}
TABS = {"tv": "热播电视剧", "movie": "热门电影", "anime": "热门动漫", "variety": "热门综艺"}
TAB_QUERIES = {
    "tv": ("热播电视剧", "古装电视剧", "悬疑电视剧", "都市电视剧", "口碑好剧", "最新电视剧", "经典电视剧", "喜剧电视剧"),
    "movie": ("热门电影", "高分电影", "动作电影", "喜剧电影", "科幻电影", "悬疑电影", "院线电影", "经典电影"),
    "anime": ("热门动漫", "国漫推荐", "日漫推荐", "热血动漫", "奇幻动漫", "最新番剧", "高分动漫", "经典动漫"),
    "variety": ("热门综艺", "真人秀综艺", "音乐综艺", "喜剧综艺", "脱口秀综艺", "推理综艺", "情感综艺", "最新综艺"),
}
BUCKETS_PER_PAGE = 2
CATALOG_TTL_S = 300
SEARCH_TTL_S = 180
HISTORY_TTL_S = 60
FRESH_GAP_S = 5
TIMEOUT_S = 12
MAX_BYTES = 2 * 1024 * 1024
THUMB_MAX = 2 * 1024 * 1024
THUMB_CACHE_MAX = 120
RECENT_MAX = 80
LIKES_MAX = 200
QUERY_MAX = 80
CACHE_MAX = 120
EPISODES_MAX = 60
THUMB_HOSTS = ("qpic.cn", "gtimg.cn", "ykimg.com", "alicdn.com", "iqiyipic.com", "mgtv.com", "hitv.com")
COOKIE_SITE = {"qq": "v.qq.com", "youku": "youku.com", "iqiyi": "iqiyi.com", "mgtv": "mgtv.com"}
COOKIE_DOMAIN_SUFFIX = {"qq": "qq.com", "youku": "youku.com", "iqiyi": "iqiyi.com", "mgtv": "mgtv.com"}
COOKIE_MAX_BYTES = 256 * 1024
UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
_QQ_SEARCH_URL = "https://pbaccess.video.qq.com/trpc.videosearch.mobile_search.MultiTerminalSearch/MbSearch?vplatform=2"
_QQ_HISTORY_URL = "https://pbaccess.video.qq.com/trpc.video_history.interface_server.InterfaceService/GetList?video_appid=1200022&vplatform=2"
_QQ_FAVORITES_URL = "https://pbaccess.video.qq.com/trpc.universal_backend_service.video_list.VideoListService/getAlbumList?appid=3000005&video_appid=3000005&new_mark_label_enabled=1"
_QQ_HISTORY_TRANS_INFO = '{"history_head": "appid=web_attent&appkey=7ed56d5d-3088-48b4-b2d2-15075bf289ef"}'
_QQ_HISTORY_UNION_REQ = [
    {"table_id": 2003, "fields": {"episode_updated": "", "last_period": "", "uni_imgtag": "", "last_update_time": "", "content_form_id": "", "type": ""}},
    {"table_id": 2010, "fields": {"playing_status": ""}},
    {"table_id": 2001, "fields": {"duration": "", "uni_imgtag": ""}},
    {"table_id": 1006, "fields": {"video_duration": ""}},
]
_YOUKU_SEARCH_URL = "https://search.youku.com/api/search"
_YOUKU_HISTORY_URL = "https://acs.youku.com/h5/mtop.youku.playlog.open.get/1.0/"
_IQIYI_CATALOG_URL = "https://pcw-api.iqiyi.com/search/video/videolists"
_IQIYI_SEARCH_URL = "https://search.video.iqiyi.com/o"
_IQIYI_CHANNELS = {"movie": "1", "tv": "2", "anime": "4", "variety": "6"}
_IQIYI_MODES = ("11", "4", "8")
_MGTV_CATALOG_URL = "https://pianku.api.mgtv.com/rider/list/pcweb/v3"
_MGTV_SEARCH_URL = "https://mobileso.bz.mgtv.com/pc/suggest/v1"
_MGTV_CHANNELS = {"variety": "1", "tv": "2", "movie": "3", "anime": "50"}
_MGTV_SORTS = ("c2", "c1", "c4")
_YOUKU_AUTH_COOKIES = ("P_pck_rm", "P_sck", "yktk")
_QQ_AUTH_COOKIES = ("vqq_vusession", "vqq_access_token", "p_skey", "skey", "main_login")
_IQIYI_AUTH_COOKIES = ("P00001", "P00003")
_MGTV_AUTH_COOKIES = ("HDCN", "mgtv_token", "uuid")
_REMOTE_HISTORY_SITES = ("qq", "youku")
_YEAR_RE = re.compile(r"\b(19\d{2}|20\d{2})\b")

_DIRECT_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
_HTML_TAG = re.compile(r"<[^>]+>")
_CTRL = re.compile(r"[\x00-\x1f\x7f]")
_SAFE_ID = re.compile(r"^[A-Za-z0-9_=.-]{1,64}$")
_SAFE_THUMB_TYPES = ("image/jpeg", "image/png", "image/webp", "image/gif", "image/avif")


# ---------------------------------------------------------------- 纯函数

def _clean(value, limit: int) -> str:
    text = _HTML_TAG.sub("", str(value or ""))
    text = " ".join(text.split())
    return text if len(text) <= limit else text[:limit - 1] + "…"


def good_thumb_url(url: str) -> bool:
    """只认腾讯视频 / 优酷 / 爱奇艺 / 芒果 TV 官方图床域名。"""
    text = str(url or "").strip()
    if not text or len(text) > 400 or _CTRL.search(text):
        return False
    try:
        parsed = urllib.parse.urlsplit(text)
    except ValueError:
        return False
    if parsed.scheme not in ("http", "https") or parsed.username or parsed.password:
        return False
    host = (parsed.hostname or "").lower()
    return any(host == d or host.endswith("." + d) for d in THUMB_HOSTS)


def thumb_proxy(url: str) -> str:
    text = str(url or "").strip()
    if text.startswith("//"):
        text = "https:" + text
    if text.startswith("http://"):
        # 优先尝试原地址（若代理层支持），保留原协议避免个别旧图床证书异常
        pass
    if not good_thumb_url(text):
        return ""
    return "api/cnplat/thumb?" + urllib.parse.urlencode({"u": text})


def safe_platform_url(site: str, url: str) -> str:
    """校验播放页网址必须属于对应平台（qq.com / youku.com / iqiyi.com / mgtv.com），拒绝任意外链和危险协议。"""
    if site not in SITES:
        return ""
    text = str(url or "").strip()
    if not text or len(text) > 500 or _CTRL.search(text):
        return ""
    if text.startswith("//"):
        text = "https:" + text
    try:
        parsed = urllib.parse.urlsplit(text)
    except ValueError:
        return ""
    if parsed.scheme not in ("http", "https") or parsed.username or parsed.password:
        return ""
    host = (parsed.hostname or "").lower()
    suffix = COOKIE_DOMAIN_SUFFIX[site]
    if not (host == suffix or host.endswith("." + suffix)):
        return ""
    return text


def filter_netscape_cookies(site: str, raw: str) -> tuple[str, int]:
    """只保留对应平台域名的 Netscape cookie 行；绝不把值写日志。"""
    if site not in SITES or not raw:
        return "", 0
    if len(raw.encode("utf-8", "ignore")) > COOKIE_MAX_BYTES:
        return "", 0
    suffix = COOKIE_DOMAIN_SUFFIX[site]
    kept = []
    for line in raw.splitlines():
        s = line.strip()
        if not s or s.startswith("#"):
            continue
        parts = s.split("\t")
        if len(parts) < 7:
            continue
        domain = parts[0].strip().lstrip(".").lower()
        if domain == suffix or domain.endswith("." + suffix):
            kept.append("\t".join(parts[:7]))
    if not kept:
        return "", 0
    header = "# Netscape HTTP Cookie File\n# 小鼠电视：仅保留当前平台登录态，请勿发给别人。\n"
    return header + "\n".join(kept) + "\n", len(kept)


def _item_sort_key(item: dict) -> int:
    y = str(item.get("year") or "").strip()[:4]
    return int(y) * 10000 if y.isdigit() and len(y) == 4 else 0


def _to_sec(val) -> int:
    if isinstance(val, bool) or val is None:
        return 0
    try:
        n = int(float(val))
    except (ValueError, TypeError):
        return 0
    if n <= 0:
        return 0
    return n // 1000 if n > 10**12 else n


def _parse_opt_sec(val) -> int | None:
    if val is None or isinstance(val, bool) or val == "":
        return None
    try:
        f = float(val)
    except (ValueError, TypeError):
        return None
    if f != f or f == float("inf") or f == float("-inf"):
        return None
    return max(0, int(f))


_TITLE_NORM_RE = re.compile(r"[\s·:：\-—_（）()《》【】\[\]]+")
_CN_SEO_TAIL_RE = re.compile(
    r"(?:[-_—|]\s*(?:电视剧|电影|动漫|综艺|纪录片|少儿|正片|高清|完整|正版|蓝光|超清|1080p|4k|视频|在线观看|全集|免费观看|优酷|腾讯视频|爱奇艺|芒果\s*tv).*$"
    r"|[-_—|]\s*(?:优酷|腾讯视频|爱奇艺|芒果\s*tv|youku|iqiyi|mgtv|qq)\s*$)",
    re.IGNORECASE,
)
_CN_EP_TAIL_RE = re.compile(
    r"(?:\s+|[_—\-·:：]+)(?:第\s*0*(\d{1,4})\s*([集话期])|EP\s*0*(\d{1,4})|0*(\d{2,3}))(?:\s+.*|$)",
    re.IGNORECASE,
)


def _norm_history_url(url: str) -> str:
    text = str(url or "").strip()
    if not text:
        return ""
    return text.split("#", 1)[0].split("?", 1)[0].rstrip("/")


def _split_show_title_episode(raw_title: str, raw_episode: str = "") -> tuple[str, str]:
    title = _clean(raw_title or "", 100)
    episode = _clean(raw_episode or "", 40)
    if not title:
        return "", episode
    stripped = _CN_SEO_TAIL_RE.sub("", title).strip()
    if stripped:
        title = stripped
    m = _CN_EP_TAIL_RE.search(title)
    if m:
        prefix = title[: m.start()].rstrip(" ·:：-—_")
        if prefix:
            ep_num = m.group(1) or m.group(3) or m.group(4)
            unit = m.group(2) or "集"
            if not episode and ep_num:
                episode = f"第{int(ep_num)}{unit}"
            title = prefix
    return title, episode


def _history_show_key(row: dict) -> str:
    show_title, _ = _split_show_title_episode(row.get("title") or "")
    norm = _TITLE_NORM_RE.sub("", show_title).lower()
    if norm:
        return f"t:{norm}"
    url = _norm_history_url(row.get("url") or "")
    if url:
        return f"u:{url}"
    return str(row.get("id") or "")


def _strip_show_prefix(ep: str, title: str) -> str:
    if ep and title and ep.lower().startswith(title.lower()) and len(ep) > len(title):
        stripped = ep[len(title):].lstrip(" ·:：-—_")
        if stripped:
            return stripped
    return ep


def _dedupe_history_items(items: list[dict], prefer_remote: bool = False) -> list[dict]:
    if prefer_remote:
        ordered = sorted(items, key=lambda r: (not r.get("remote"), -(r.get("at") or 0)))
    else:
        ordered = sorted(items, key=lambda r: (-(r.get("at") or 0), not r.get("remote")))
    out, url_idx, key_idx = [], {}, {}
    for raw in ordered:
        r = dict(raw)
        clean_title, clean_ep = _split_show_title_episode(r.get("title") or "", r.get("episode") or "")
        if clean_title:
            r["title"] = clean_title
        if clean_ep and not r.get("episode"):
            r["episode"] = clean_ep
        site = str(r.get("site") or "").strip().lower()
        nurl = _norm_history_url(r.get("url") or "")
        key = _history_show_key(r)
        uk = (site, nurl) if nurl else None
        kk = (site, key) if key else None
        existing_pos = url_idx.get(uk) if uk and uk in url_idx else (key_idx.get(kk) if kk and kk in key_idx else None)
        if existing_pos is not None:
            winner = out[existing_pos]
            if not winner.get("art") and r.get("art"):
                winner["art"] = r["art"]
            if not winner.get("episode") and r.get("episode"):
                winner["episode"] = r["episode"]
            if not winner.get("device") and r.get("device"):
                winner["device"] = r["device"]
            if not winner.get("duration") and r.get("duration"):
                winner["duration"] = r["duration"]
            if r.get("remote") and not winner.get("remote") and r.get("art"):
                winner["art"] = r["art"]
            if r.get("remote") and r.get("title") and len(r["title"]) < len(winner.get("title") or ""):
                winner["title"] = r["title"]
            continue
        pos = len(out)
        out.append(r)
        if uk:
            url_idx[uk] = pos
        if kk:
            key_idx[kk] = pos
    if prefer_remote:
        out.sort(key=lambda r: -(r.get("at") or 0))
    return out


def _read_site_cookies(cdir: Path | None, site: str) -> dict[str, str]:
    """读取已同步的 Netscape cookies.txt，仅保留对应平台域名；绝不记录任何值。"""
    if cdir is None or site not in SITES:
        return {}
    path = cdir / f"{COOKIE_SITE[site]}.txt"
    try:
        raw = path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return {}
    suffix = COOKIE_DOMAIN_SUFFIX[site]
    jar: dict[str, str] = {}
    for line in raw.splitlines():
        s = line.strip()
        if not s or s.startswith("#"):
            continue
        parts = s.split("\t")
        if len(parts) < 7:
            continue
        domain = parts[0].strip().lstrip(".").lower()
        if not (domain == suffix or domain.endswith("." + suffix)):
            continue
        name = parts[5].strip()
        if name:
            jar[name] = parts[6]
    return jar


def normalize_qq_search(data: dict) -> tuple[list[dict], bool]:
    """解析腾讯视频 MbSearch JSON → (unified_items, has_more)。"""
    normal = ((data or {}).get("data") or {}).get("normalList") or {}
    rows = normal.get("itemList") if isinstance(normal.get("itemList"), list) else []
    items, seen = [], set()
    for it in rows:
        if not isinstance(it, dict):
            continue
        doc = it.get("doc") if isinstance(it.get("doc"), dict) else {}
        vi = it.get("videoInfo") if isinstance(it.get("videoInfo"), dict) else {}
        title = _clean(vi.get("title"), 100)
        doc_id = str(doc.get("id") or "").strip()
        if not title:
            continue
        episodes = []
        primary_url = ""
        for site_info in vi.get("episodeSites") or []:
            if not isinstance(site_info, dict) or site_info.get("enName") != "qq":
                continue
            for idx, ep in enumerate(site_info.get("episodeInfoList") or [], start=1):
                if not isinstance(ep, dict):
                    continue
                ep_url = safe_platform_url("qq", str(ep.get("url") or ""))
                if not ep_url:
                    continue
                ep_title = _clean(ep.get("title") or ep.get("cTitle") or f"第{idx}集", 40)
                if not primary_url:
                    primary_url = ep_url
                if len(episodes) < EPISODES_MAX:
                    mark = str(ep.get("markLabelList") or "")
                    vip = bool(ep.get("vip") or "VIP" in mark.upper() or "付费" in mark)
                    episodes.append({"title": ep_title, "url": ep_url, "vip": vip})
            break
        if not primary_url and doc_id and _SAFE_ID.match(doc_id) and doc.get("dataType") == 2:
            primary_url = safe_platform_url("qq", f"https://v.qq.com/x/cover/{doc_id}.html")
        if not primary_url:
            continue
        key = doc_id or primary_url
        if key in seen:
            continue
        seen.add(key)
        year_raw = vi.get("year")
        year = str(year_raw).strip()[:4] if year_raw else ""
        cover_raw = str(vi.get("imgUrl") or "")
        items.append({
            "id": f"qq:{doc_id or len(items)}",
            "raw_id": doc_id,
            "site": "qq",
            "site_label": SITE_LABELS["qq"],
            "title": title,
            "subtitle": _clean(vi.get("subTitle") or "", 100),
            "year": year,
            "type_name": _clean(vi.get("typeName") or "", 20),
            "area": _clean(vi.get("area") or "", 20),
            "score": _clean(vi.get("score") or "", 10),
            "badge": _clean(vi.get("typeName") or "", 12),
            "art": thumb_proxy(cover_raw),
            "url": primary_url,
            "episodes": episodes,
            "ep_count": len(episodes),
        })
    total_num = normal.get("totalNum")
    has_more = bool(items) and len(items) >= 8 and isinstance(total_num, int) and total_num > len(rows)
    return items, has_more


def normalize_youku_search(data: dict) -> tuple[list[dict], bool]:
    """解析优酷 search.youku.com/api/search JSON → (unified_items, has_more)。"""
    comps = (data or {}).get("pageComponentList")
    if not isinstance(comps, list):
        return [], False
    items, seen = [], set()
    for comp in comps:
        if not isinstance(comp, dict):
            continue
        cm = comp.get("commonData") if isinstance(comp.get("commonData"), dict) else {}
        title_dto = cm.get("titleDTO") if isinstance(cm.get("titleDTO"), dict) else {}
        poster_dto = cm.get("posterDTO") if isinstance(cm.get("posterDTO"), dict) else {}
        btn_dto = cm.get("leftButtonDTO") if isinstance(cm.get("leftButtonDTO"), dict) else {}
        action = btn_dto.get("action") if isinstance(btn_dto.get("action"), dict) else {}
        raw_url = str(action.get("value") or "")
        if not raw_url:
            vid = str(cm.get("videoId") or "").strip()
            if vid and _SAFE_ID.match(vid):
                raw_url = f"https://v.youku.com/v_show/id_{vid}.html"
        play_url = safe_platform_url("youku", raw_url)
        title = _clean(title_dto.get("displayName") or "", 100)
        if not title or not play_url:
            continue
        raw_id = str(cm.get("showId") or cm.get("realShowId") or cm.get("videoId") or "").strip()
        key = raw_id or play_url
        if key in seen:
            continue
        seen.add(key)
        corner = poster_dto.get("iconCorner") if isinstance(poster_dto.get("iconCorner"), dict) else {}
        rep = poster_dto.get("reputation")
        score = f"{rep:.1f}" if isinstance(rep, (int, float)) and rep > 0 else ""
        cover_raw = str(poster_dto.get("vThumbUrl") or poster_dto.get("hThumbUrl") or "")
        feature = _clean(cm.get("feature") or "", 120)
        ym = _YEAR_RE.search(feature)
        items.append({
            "id": f"youku:{raw_id or len(items)}",
            "raw_id": raw_id,
            "site": "youku",
            "site_label": SITE_LABELS["youku"],
            "title": title,
            "subtitle": feature,
            "year": ym.group(1) if ym else "",
            "type_name": "",
            "area": "",
            "score": score,
            "badge": _clean(corner.get("tagText") or "", 12),
            "art": thumb_proxy(cover_raw),
            "url": play_url,
            "episodes": [],
            "ep_count": int(cm.get("episodeTotal")) if isinstance(cm.get("episodeTotal"), int) else 0,
        })
    return items, bool((data or {}).get("more")) and len(items) >= 8


def normalize_youku_history(data: dict) -> list[dict]:
    """解析优酷 mtop.youku.playlog.open.get 的 data.dataList。"""
    rows = (data or {}).get("dataList")
    if not isinstance(rows, list):
        return []
    items, seen = [], set()
    for it in rows:
        if not isinstance(it, dict):
            continue
        title = _clean(it.get("showName") or it.get("title") or it.get("displayTitle"), 100)
        vid = str(it.get("videoId") or "").strip()
        show_id = str(it.get("showId") or "").strip()
        if vid and _SAFE_ID.match(vid):
            raw_url = f"https://v.youku.com/v_show/id_{vid}.html"
        elif show_id and _SAFE_ID.match(show_id):
            raw_url = f"https://v.youku.com/v_nextstage/id_{show_id}.html"
        else:
            continue
        play_url = safe_platform_url("youku", raw_url)
        if not title or not play_url or play_url in seen:
            continue
        seen.add(play_url)
        cover_raw = str(it.get("showVimg") or it.get("showImg") or it.get("img") or "")
        point = _to_sec(it.get("point"))
        duration = _to_sec(it.get("duration"))
        pct_raw = it.get("playPercent")
        try:
            pct_val = int(float(pct_raw)) if pct_raw not in (None, "") else 0
        except (ValueError, TypeError):
            pct_val = 0
        done = bool(it.get("completed") == 1 or (duration > 0 and point >= duration - 15) or pct_val >= 95)
        ep = _strip_show_prefix(
            _clean(it.get("displayTitle") or (f"第{it.get('showVideoStage')}集" if it.get("showVideoStage") else ""), 60),
            title,
        )
        items.append({
            "id": (show_id or vid or play_url)[:120],
            "site": "youku",
            "site_label": SITE_LABELS["youku"],
            "title": title,
            "episode": ep,
            "device": _clean(it.get("deviceName") or "", 20),
            "art": thumb_proxy(cover_raw),
            "url": play_url,
            "position": point,
            "duration": duration,
            "done": done,
            "at": _to_sec(it.get("lastUpdate")),
            "remote": True,
        })
    return _dedupe_history_items(items)


def normalize_qq_history(data: dict) -> tuple[list[dict], bool]:
    """解析腾讯视频 InterfaceService/GetList 的 data.msgs。"""
    rows = (data or {}).get("msgs")
    if not isinstance(rows, list):
        return [], False
    items, seen = [], set()
    for row in rows:
        if not isinstance(row, dict):
            continue
        msg = row.get("msg") if isinstance(row.get("msg"), dict) else {}
        poster = row.get("poster") if isinstance(row.get("poster"), dict) else {}
        title = _clean(poster.get("series_title") or poster.get("title"), 100)
        cid = str(msg.get("cid") or "").strip()
        vid = str(msg.get("vid") or "").strip()
        play_url = safe_platform_url("qq", str(poster.get("web_url") or ""))
        if not play_url:
            if cid and vid and _SAFE_ID.match(cid) and _SAFE_ID.match(vid):
                play_url = safe_platform_url("qq", f"https://v.qq.com/x/cover/{cid}/{vid}.html")
            elif cid and _SAFE_ID.match(cid):
                play_url = safe_platform_url("qq", f"https://v.qq.com/x/cover/{cid}.html")
        if not title or not play_url or play_url in seen:
            continue
        seen.add(play_url)
        pos = _to_sec(msg.get("video_time"))
        dur = _to_sec(poster.get("video_duration"))
        done = bool(dur > 0 and pos >= dur - 15)
        items.append({
            "id": str(msg.get("record_id") or cid or vid or play_url)[:120],
            "site": "qq",
            "site_label": SITE_LABELS["qq"],
            "title": title,
            "episode": _strip_show_prefix(_clean(poster.get("content_title") or "", 60), title),
            "device": "",
            "art": thumb_proxy(str(poster.get("image_url") or "")),
            "url": play_url,
            "position": pos,
            "duration": dur,
            "done": done,
            "at": _to_sec(msg.get("view_date")),
            "remote": True,
        })
    return _dedupe_history_items(items), bool((data or {}).get("has_next"))


def _upgrade_https(url: str) -> str:
    text = str(url or "").strip()
    if text.startswith("//"):
        return "https:" + text
    if text.startswith("http://"):
        return "https://" + text[7:]
    return text


def normalize_qq_favorites(data: dict) -> tuple[list[dict], bool]:
    """解析腾讯视频 VideoListService/getAlbumList 的 data.list（在追/收藏）。"""
    rows = (data or {}).get("list")
    if not isinstance(rows, list):
        return [], False
    items, seen = [], set()
    for row in rows:
        if not isinstance(row, dict) or row.get("is_removed"):
            continue
        asset_type = row.get("asset_type")
        guide = row.get("guide_info") if isinstance(row.get("guide_info"), dict) else {}
        if asset_type == 1 and guide.get("enable_guide"):
            continue
        title = _clean(row.get("title") or "", 100)
        asset_id = str(row.get("asset_id") or "").strip()
        raw_url = str(row.get("url") or "").strip()
        if raw_url:
            play_url = safe_platform_url("qq", raw_url)
            if not play_url:
                continue
        elif asset_id and _SAFE_ID.match(asset_id):
            if asset_type == 2:
                play_url = safe_platform_url("qq", f"https://v.qq.com/x/cover/{asset_id}.html")
            else:
                play_url = safe_platform_url("qq", f"https://v.qq.com/x/page/{asset_id}.html")
        else:
            continue
        if not title or not play_url or play_url in seen:
            continue
        seen.add(play_url)
        extra = row.get("extra") if isinstance(row.get("extra"), dict) else {}
        marks = row.get("mark_label_list") if isinstance(row.get("mark_label_list"), list) else []
        badge = ""
        for mk in marks:
            if isinstance(mk, dict) and mk.get("prime_text"):
                badge = _clean(mk.get("prime_text"), 12)
                break
        at_sec = _to_sec(extra.get("update_time"))
        items.append({
            "id": str(row.get("attent_key") or asset_id or play_url)[:120],
            "raw_id": asset_id,
            "site": "qq",
            "site_label": SITE_LABELS["qq"],
            "title": title,
            "subtitle": _clean(row.get("second_title") or "", 100),
            "badge": badge,
            "art": thumb_proxy(str(row.get("cover") or "")),
            "url": play_url,
            "has_update": bool(extra.get("has_update")),
            "at": at_sec,
            "remote": True,
        })
    return items, bool((data or {}).get("has_next"))


def normalize_iqiyi_catalog(data: dict) -> tuple[list[dict], bool]:
    """解析爱奇艺 pcw-api.iqiyi.com/search/video/videolists JSON → (unified_items, has_more)。"""
    d = (data or {}).get("data") if isinstance((data or {}).get("data"), dict) else {}
    rows = d.get("list") if isinstance(d.get("list"), list) else []
    items, seen = [], set()
    for it in rows:
        if not isinstance(it, dict):
            continue
        title = _clean(it.get("name") or it.get("title") or "", 100)
        play_url = safe_platform_url("iqiyi", _upgrade_https(it.get("playUrl") or ""))
        if not title or not play_url:
            continue
        raw_id = str(it.get("albumId") or it.get("tvId") or it.get("docId") or "").strip()
        key = raw_id or play_url
        if key in seen:
            continue
        seen.add(key)
        issue_ms = _to_sec(it.get("issueTime"))
        year = ""
        if issue_ms > 0:
            try:
                year = str(time.gmtime(issue_ms).tm_year)
            except (OSError, OverflowError, ValueError):
                year = ""
        score_raw = it.get("score")
        score = f"{float(score_raw):.1f}" if isinstance(score_raw, (int, float)) and score_raw > 0 else ""
        cats = it.get("categories") if isinstance(it.get("categories"), list) else []
        cat_names = [
            _clean(c.get("name") if isinstance(c, dict) else c, 12)
            for c in cats[:2]
            if c
        ]
        pay = it.get("payMark")
        badge = "VIP" if pay in (1, 2, "1", "2") else ("独播" if it.get("exclusive") else "")
        latest = it.get("latestOrder")
        total = it.get("videoCount")
        ep_count = int(total) if isinstance(total, int) and total > 0 else (int(latest) if isinstance(latest, int) and latest > 0 else 0)
        items.append({
            "id": f"iqiyi:{raw_id or len(items)}",
            "raw_id": raw_id,
            "site": "iqiyi",
            "site_label": SITE_LABELS["iqiyi"],
            "title": title,
            "subtitle": _clean(it.get("focus") or it.get("description") or "", 100),
            "year": year,
            "type_name": " · ".join(filter(None, cat_names)),
            "area": "",
            "score": score,
            "badge": badge,
            "art": thumb_proxy(str(it.get("imageUrl") or "")),
            "url": play_url,
            "episodes": [],
            "ep_count": ep_count,
        })
    total_num = d.get("total")
    has_more = bool(items) and (isinstance(total_num, int) and total_num > len(rows) or len(rows) >= 12)
    return items, has_more


def normalize_iqiyi_search(data: dict, page: int = 1, page_size: int = 12) -> tuple[list[dict], bool]:
    """解析爱奇艺 search.video.iqiyi.com/o?if=html5 JSON → (unified_items, has_more)。"""
    d = (data or {}).get("data") if isinstance((data or {}).get("data"), dict) else {}
    docs = d.get("docinfos") if isinstance(d.get("docinfos"), list) else []
    items, seen = [], set()
    for doc in docs:
        if not isinstance(doc, dict):
            continue
        info = doc.get("albumDocInfo") if isinstance(doc.get("albumDocInfo"), dict) else {}
        if not info:
            continue
        title = _clean(info.get("albumTitle") or "", 100)
        if not title:
            continue
        episodes = []
        raw_album_link = str(info.get("albumLink") or "").strip()
        if raw_album_link:
            primary_url = safe_platform_url("iqiyi", _upgrade_https(raw_album_link))
            if not primary_url:
                continue
        else:
            primary_url = ""
        for idx, ep in enumerate(info.get("videoinfos") or [], start=1):
            if not isinstance(ep, dict):
                continue
            ep_url = safe_platform_url("iqiyi", _upgrade_https(ep.get("itemLink") or ""))
            if not ep_url:
                continue
            if not primary_url:
                primary_url = ep_url
            if len(episodes) < EPISODES_MAX:
                ep_num = ep.get("itemNumber")
                ep_title = _clean(ep.get("itemTitle") or (f"第{ep_num}集" if ep_num else f"第{idx}集"), 40)
                ep_title = _strip_show_prefix(ep_title, title)
                episodes.append({"title": ep_title, "url": ep_url, "vip": bool(info.get("isPurchase"))})
        if not primary_url:
            continue
        raw_id = str(info.get("albumId") or doc.get("doc_id") or "").strip()
        key = raw_id or primary_url
        if key in seen:
            continue
        seen.add(key)
        rel = str(info.get("releaseDate") or "").strip()
        year = rel[:4] if len(rel) >= 4 and rel[:4].isdigit() else ""
        ch_raw = str(info.get("channel") or "").split(",", 1)[0]
        score_raw = info.get("score")
        score = f"{float(score_raw):.1f}" if isinstance(score_raw, (int, float)) and score_raw > 0 else ""
        cover_raw = str(info.get("albumVImage") or info.get("albumImg") or info.get("albumHImage") or "")
        badge = "VIP" if info.get("isPurchase") in (1, 2, True) else ("独播" if info.get("is_exclusive") else "")
        ep_total = info.get("itemTotalNumber")
        items.append({
            "id": f"iqiyi:{raw_id or len(items)}",
            "raw_id": raw_id,
            "site": "iqiyi",
            "site_label": SITE_LABELS["iqiyi"],
            "title": title,
            "subtitle": _clean(info.get("tvFocus") or info.get("star") or "", 100),
            "year": year,
            "type_name": _clean(ch_raw, 20),
            "area": _clean(info.get("region") or "", 20),
            "score": score,
            "badge": badge,
            "art": thumb_proxy(cover_raw),
            "url": primary_url,
            "episodes": episodes,
            "ep_count": int(ep_total) if isinstance(ep_total, int) and ep_total > 0 else len(episodes),
        })
    result_num = d.get("result_num")
    has_more = bool(items) and len(items) >= 8 and isinstance(result_num, int) and result_num > page * page_size
    return items, has_more


def normalize_mgtv_catalog(data: dict) -> tuple[list[dict], bool]:
    """解析芒果 TV pianku.api.mgtv.com/rider/list/pcweb/v3 JSON → (unified_items, has_more)。"""
    d = (data or {}).get("data") if isinstance((data or {}).get("data"), dict) else {}
    rows = d.get("hitDocs") if isinstance(d.get("hitDocs"), list) else []
    items, seen = [], set()
    for it in rows:
        if not isinstance(it, dict):
            continue
        title = _clean(it.get("title") or "", 100)
        clip_id = str(it.get("clipId") or "").strip()
        part_id = str(it.get("playPartId") or "").strip()
        raw_play_url = str(it.get("playUrl") or "").strip()
        if raw_play_url:
            play_url = safe_platform_url("mgtv", raw_play_url)
            if not play_url:
                continue
        elif clip_id and part_id and _SAFE_ID.match(clip_id) and _SAFE_ID.match(part_id):
            play_url = safe_platform_url("mgtv", f"https://www.mgtv.com/b/{clip_id}/{part_id}.html")
        elif clip_id and _SAFE_ID.match(clip_id):
            play_url = safe_platform_url("mgtv", f"https://www.mgtv.com/h/{clip_id}.html")
        else:
            continue
        if not title or not play_url:
            continue
        key = clip_id or play_url
        if key in seen:
            continue
        seen.add(key)
        corner = it.get("rightCorner") if isinstance(it.get("rightCorner"), dict) else {}
        score_raw = str(it.get("zhihuScore") or "").strip()
        try:
            score_val = float(score_raw) if score_raw else 0.0
        except ValueError:
            score_val = 0.0
        score = f"{score_val:.1f}" if score_val > 0 else ""
        kinds = it.get("kind") if isinstance(it.get("kind"), list) else []
        type_name = " · ".join(_clean(k, 12) for k in kinds[:2] if k)
        year_raw = str(it.get("year") or "").strip()[:4]
        year = year_raw if year_raw.isdigit() and len(year_raw) == 4 else ""
        subtitle = " · ".join(filter(None, [_clean(it.get("updateInfo") or "", 30), _clean(it.get("subtitle") or "", 80)]))
        items.append({
            "id": f"mgtv:{clip_id or len(items)}",
            "raw_id": clip_id,
            "site": "mgtv",
            "site_label": SITE_LABELS["mgtv"],
            "title": title,
            "subtitle": subtitle,
            "year": year,
            "type_name": type_name,
            "area": "",
            "score": score,
            "badge": _clean(corner.get("text") or "", 12),
            "art": thumb_proxy(str(it.get("img") or it.get("imgV") or it.get("imgUrlH") or "")),
            "url": play_url,
            "episodes": [],
            "ep_count": 0,
        })
    return items, bool(items) and bool(d.get("hasMore"))


def normalize_mgtv_search(data: dict) -> tuple[list[dict], bool]:
    """解析芒果 TV mobileso.bz.mgtv.com/pc/suggest/v1 JSON → (unified_items, has_more)。"""
    d = (data or {}).get("data") if isinstance((data or {}).get("data"), dict) else {}
    rows = d.get("suggest") if isinstance(d.get("suggest"), list) else []
    items, seen = [], set()
    for it in rows:
        if not isinstance(it, dict):
            continue
        title = _clean(it.get("showTitle") or it.get("title") or "", 100)
        if not title:
            continue
        raw_url = str(it.get("url") or "").strip()
        cid_raw = it.get("cid")
        cid = str(cid_raw).strip() if cid_raw not in (None, "", 0, "0") else ""
        if raw_url:
            play_url = safe_platform_url("mgtv", raw_url)
            if not play_url:
                continue
        elif cid and _SAFE_ID.match(cid):
            play_url = safe_platform_url("mgtv", f"https://www.mgtv.com/h/{cid}.html")
        else:
            continue
        if not play_url:
            continue
        key = cid or play_url
        if key in seen:
            continue
        seen.add(key)
        episodes = []
        for idx, ep in enumerate(it.get("videoList") or [], start=1):
            if not isinstance(ep, dict):
                continue
            ep_url = safe_platform_url("mgtv", str(ep.get("url") or ""))
            if not ep_url:
                continue
            if len(episodes) < EPISODES_MAX:
                ep_title = _clean(ep.get("title") or f"第{idx}期", 40)
                episodes.append({"title": ep_title, "url": ep_url, "vip": False})
        cover_raw = str(it.get("img") or it.get("cover") or "")
        year_raw = str(it.get("year") or "").strip()[:4]
        year = year_raw if year_raw.isdigit() and len(year_raw) == 4 else ""
        items.append({
            "id": f"mgtv:{cid or len(items)}",
            "raw_id": cid,
            "site": "mgtv",
            "site_label": SITE_LABELS["mgtv"],
            "title": title,
            "subtitle": _clean(it.get("desc") or it.get("subtitle") or "", 100),
            "year": year,
            "type_name": _clean(it.get("typeName") or "", 20),
            "area": "",
            "score": "",
            "badge": _clean(it.get("clipTag") or "", 12),
            "art": thumb_proxy(cover_raw),
            "url": play_url,
            "episodes": episodes,
            "ep_count": len(episodes),
        })
    return items, False


# ---------------------------------------------------------------- 每用户存储

class UserStore:
    """<data>/cnplat/<user_id>.json（目录 0700，文件 0600 原子写入）。"""

    def __init__(self, root: Path):
        self.root = Path(root)
        self.lock = threading.RLock()

    def path(self, user: int) -> Path:
        return self.root / f"{int(user)}.json"

    def load(self, user: int) -> dict:
        with self.lock:
            try:
                data = json.loads(self.path(user).read_text(encoding="utf-8"))
            except (OSError, ValueError):
                data = {}
            if not isinstance(data, dict) or data.get("user") != int(user):
                data = {}
            sessions = data.get("sessions") if isinstance(data.get("sessions"), dict) else {}
            clean_sessions = {}
            for s in SITES:
                row = sessions.get(s) if isinstance(sessions.get(s), dict) else {}
                clean_sessions[s] = {
                    "logged_in": bool(row.get("logged_in")),
                    "updated_at": int(row.get("updated_at") or 0),
                    "cookie_count": int(row.get("cookie_count") or 0),
                }
            recent = data.get("recent") if isinstance(data.get("recent"), list) else []
            likes = data.get("likes") if isinstance(data.get("likes"), list) else []
            data["sessions"] = clean_sessions
            data["recent"] = [r for r in recent if isinstance(r, dict) and r.get("site") in SITES and r.get("url")]
            data["likes"] = [r for r in likes if isinstance(r, dict) and r.get("site") in SITES and r.get("url")]
            data["user"] = int(user)
            return data

    def save(self, user: int, data: dict) -> None:
        with self.lock:
            self.root.mkdir(parents=True, exist_ok=True)
            try:
                os.chmod(self.root, 0o700)
            except OSError:
                pass
            target = self.path(user)
            tmp = target.with_name(f".{target.name}.{os.getpid()}.{threading.get_ident()}.tmp")
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as handle:
                    json.dump(dict(data, user=int(user)), handle, ensure_ascii=False)
                os.chmod(tmp, 0o600)
                os.replace(tmp, target)
            except BaseException:
                try:
                    os.unlink(tmp)
                except OSError:
                    pass
                raise

    def update(self, user: int, change) -> dict:
        with self.lock:
            data = self.load(user)
            change(data)
            self.save(user, data)
            return data

    def delete(self, user: int) -> None:
        with self.lock:
            try:
                self.path(user).unlink()
            except OSError:
                pass


# ---------------------------------------------------------------- 网络（直连，不走 YouTube 代理）

def _http_json(url: str, data: dict | None = None, headers: dict | None = None) -> dict:
    hdr = {"User-Agent": UA, "Accept": "application/json"}
    if headers:
        hdr.update(headers)
    body = None
    if data is not None:
        body = json.dumps(data).encode("utf-8")
        hdr["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=body, headers=hdr, method="POST" if body is not None else "GET")
    with _DIRECT_OPENER.open(req, timeout=TIMEOUT_S) as resp:
        raw = resp.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise ValueError("响应过大")
    parsed = json.loads(raw.decode("utf-8"))
    if not isinstance(parsed, dict):
        raise ValueError("响应不是 JSON 对象")
    return parsed


def _http_thumb(url: str) -> tuple[str, bytes]:
    try:
        host = (urllib.parse.urlsplit(url).hostname or "").lower()
    except ValueError:
        host = ""

    def _matches(*domains: str) -> bool:
        return any(host == d or host.endswith("." + d) for d in domains)

    if _matches("ykimg.com", "alicdn.com"):
        referer = "https://www.youku.com/"
    elif _matches("iqiyipic.com"):
        referer = "https://www.iqiyi.com/"
    elif _matches("mgtv.com", "hitv.com"):
        referer = "https://www.mgtv.com/"
    else:
        referer = "https://v.qq.com/"
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Referer": referer, "Accept": "image/*"})
    with _DIRECT_OPENER.open(req, timeout=TIMEOUT_S) as resp:
        ctype = (resp.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
        if ctype not in _SAFE_THUMB_TYPES:
            raise ValueError("非图片响应")
        raw = resp.read(THUMB_MAX + 1)
    if len(raw) > THUMB_MAX or not raw:
        raise ValueError("图片大小异常")
    return ctype, raw


def _trim_cache(cache: dict, limit: int = CACHE_MAX) -> None:
    while len(cache) > limit:
        cache.pop(next(iter(cache)), None)


# ---------------------------------------------------------------- 服务

class CNPlat:
    def __init__(self, relay, root: Path, fetch_json=None, fetch_thumb=None,
                 clock=time.time, monotonic=time.monotonic):
        self.relay = relay
        self.store = UserStore(root)
        self.fetch_json = fetch_json or _http_json
        self.fetch_thumb = fetch_thumb or _http_thumb
        self.clock = clock
        self.monotonic = monotonic
        self.lock = threading.RLock()
        self._catalog: dict[tuple[str, str, int], tuple[float, list[dict], bool]] = {}
        self._catalog_rot: dict[tuple[str, str], int] = {}
        self._catalog_ts: dict[tuple[str, str], float] = {}
        self._search: dict[tuple[str, str, int], tuple[float, list[dict], bool]] = {}
        self._history: dict[tuple[int, str], tuple[float, str, str, list[dict], bool]] = {}
        self._history_inflight: set[tuple[int, str]] = set()
        self._history_warm_ts: dict[tuple[int, str], float] = {}
        self._favorites: dict[tuple[int, str], tuple[float, str, str, list[dict], bool]] = {}
        self._thumbs: dict[str, tuple[float, str, bytes]] = {}

    def _cookies_dir(self) -> Path | None:
        base = getattr(self.relay, "selfhost_data", None)
        if base is not None:
            return Path(base) / "websites" / "cookies"
        if getattr(self.relay, "accounts", None) is not None:
            return Path(self.relay.accounts.path).parent / "websites" / "cookies"
        return None

    def status(self, caller) -> dict:
        data = self.store.load(caller.user)
        return {
            "ok": True,
            "sessions": data["sessions"],
            "recent": _dedupe_history_items(data["recent"]),
            "likes": data["likes"],
            "tabs": [{"id": k, "label": v} for k, v in TABS.items()],
            "cookies_dir_ready": self._cookies_dir() is not None,
        }

    def save_session(self, caller, body: dict) -> dict:
        if not isinstance(body, dict):
            return {"ok": False, "error": "请求格式不对"}
        site = str(body.get("site") or "").strip().lower()
        if site not in SITES or not isinstance(body.get("logged_in"), bool):
            return {"ok": False, "error": "请求格式不对"}
        logged_in = bool(body["logged_in"])
        cookie_count = 0
        cdir = self._cookies_dir()
        if cdir is not None:
            target = cdir / f"{COOKIE_SITE[site]}.txt"
            if logged_in and isinstance(body.get("cookies_netscape"), str) and body["cookies_netscape"].strip():
                filtered, count = filter_netscape_cookies(site, body["cookies_netscape"])
                if filtered:
                    cdir.mkdir(parents=True, exist_ok=True)
                    try:
                        os.chmod(cdir, 0o700)
                    except OSError:
                        pass
                    tmp = target.with_name(f".{target.name}.{os.getpid()}.{threading.get_ident()}.tmp")
                    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
                    try:
                        with os.fdopen(fd, "w", encoding="utf-8") as handle:
                            handle.write(filtered)
                        os.chmod(tmp, 0o600)
                        os.replace(tmp, target)
                        cookie_count = count
                    except BaseException:
                        try:
                            os.unlink(tmp)
                        except OSError:
                            pass
                        raise
            elif not logged_in:
                try:
                    target.unlink()
                except OSError:
                    pass
        now = int(self.clock())

        def change(d: dict):
            prev = d["sessions"].get(site) or {}
            d["sessions"][site] = {
                "logged_in": logged_in,
                "updated_at": now,
                "cookie_count": cookie_count if logged_in and cookie_count else (0 if not logged_in else int(prev.get("cookie_count") or 0)),
            }

        data = self.store.update(caller.user, change)
        with self.lock:
            self._history.pop((caller.user, site), None)
            self._favorites.pop((caller.user, site), None)
            self._history_warm_ts.pop((caller.user, site), None)
        self.relay.log(f"{SITE_LABELS[site]} 登录态已更新：{'已登录' if logged_in else '已退出'}")
        return {"ok": True, "site": site, **data["sessions"][site]}

    def _query_remote(self, site: str, keyword: str, page: int, cate: str = "") -> tuple[list[dict], bool]:
        if site == "qq":
            payload = {
                "version": "25042201",
                "clientType": 1,
                "filterValue": "",
                "uuid": "00000000-0000-0000-0000-000000000001",
                "retry": 0,
                "query": keyword,
                "pagenum": max(0, page - 1),
                "isPrefetch": True,
                "pagesize": 30,
                "queryFrom": 0,
                "sceneId": 21,
                "searchDatakey": "",
                "transInfo": "",
                "isneedQc": True,
                "preQid": "",
                "adClientInfo": "",
                "extraInfo": {"isNewMarkLabel": "1", "multi_terminal_pc": "1"},
            }
            ans = self.fetch_json(_QQ_SEARCH_URL, data=payload,
                                  headers={"Origin": "https://v.qq.com", "Referer": "https://v.qq.com/"})
            return normalize_qq_search(ans)
        if site == "iqiyi":
            page_size = 12
            params = {
                "if": "html5", "key": keyword, "pageNum": str(page),
                "pageSize": str(page_size), "site": "iqiyi", "mode": "11",
            }
            ans = self.fetch_json(f"{_IQIYI_SEARCH_URL}?{urllib.parse.urlencode(params)}",
                                  headers={"Referer": "https://so.iqiyi.com/"})
            return normalize_iqiyi_search(ans, page=page, page_size=page_size)
        if site == "mgtv":
            params = {"q": keyword, "_support": "10000000"}
            ans = self.fetch_json(f"{_MGTV_SEARCH_URL}?{urllib.parse.urlencode(params)}",
                                  headers={"Referer": "https://www.mgtv.com/"})
            return normalize_mgtv_search(ans)
        params = {"keyword": keyword, "pg": str(page), "pz": "30"}
        if cate:
            params["cate"] = cate
        ans = self.fetch_json(f"{_YOUKU_SEARCH_URL}?{urllib.parse.urlencode(params)}",
                              headers={"Referer": "https://www.youku.com/"})
        return normalize_youku_search(ans)

    def _catalog_native(self, site: str, tab: str, pg: int, fresh: bool) -> dict:
        key = (site, tab, pg)
        now = self.monotonic()
        with self.lock:
            cached = self._catalog.get(key)
            last_ts = self._catalog_ts.get((site, tab))
            if fresh and pg == 1:
                if cached is not None and last_ts is not None and now - last_ts < FRESH_GAP_S:
                    return {
                        "ok": True, "site": site, "tab": tab, "page": pg,
                        "items": cached[1], "more": cached[2],
                        "cooldown": max(1, int(FRESH_GAP_S - (now - last_ts))),
                    }
                modes = _IQIYI_MODES if site == "iqiyi" else _MGTV_SORTS
                self._catalog_rot[(site, tab)] = (self._catalog_rot.get((site, tab), 0) + 1) % len(modes)
                for k in [k for k in self._catalog if k[0] == site and k[1] == tab]:
                    self._catalog.pop(k, None)
            elif not fresh and cached is not None and now - cached[0] < CATALOG_TTL_S:
                return {"ok": True, "site": site, "tab": tab, "page": pg, "items": cached[1], "more": cached[2]}
            rot = self._catalog_rot.get((site, tab), 0)
        try:
            if site == "iqiyi":
                mode = _IQIYI_MODES[rot % len(_IQIYI_MODES)]
                params = {
                    "access_play_control_platform": "14",
                    "channel_id": _IQIYI_CHANNELS[tab],
                    "data_type": "1",
                    "from": "pcw_list",
                    "mode": mode,
                    "pageNum": str(pg),
                    "pageSize": "24",
                    "site": "iqiyi",
                    "without_qipu": "1",
                }
                ans = self.fetch_json(f"{_IQIYI_CATALOG_URL}?{urllib.parse.urlencode(params)}",
                                      headers={"Referer": "https://list.iqiyi.com/"})
                items, has_more = normalize_iqiyi_catalog(ans)
            else:
                sort = _MGTV_SORTS[rot % len(_MGTV_SORTS)]
                params = {
                    "allowedRC": "1",
                    "platform": "pcweb",
                    "channelId": _MGTV_CHANNELS[tab],
                    "pn": str(pg),
                    "pc": "24",
                    "hudong": "1",
                    "_support": "10000000",
                    "kind": "all",
                    "area": "all",
                    "year": "all",
                    "chargeInfo": "all",
                    "sort": sort,
                    "feature": "all",
                }
                ans = self.fetch_json(f"{_MGTV_CATALOG_URL}?{urllib.parse.urlencode(params)}",
                                      headers={"Referer": "https://www.mgtv.com/"})
                items, has_more = normalize_mgtv_catalog(ans)
        except (OSError, ValueError, urllib.error.URLError) as error:
            self.relay.log(f"{SITE_LABELS[site]} 榜单取回失败：{type(error).__name__}")
            return {"ok": False, "site": site, "tab": tab, "page": pg,
                    "error": f"{SITE_LABELS[site]} 暂时连不上，请稍后重试", "items": [], "more": False}
        has_more = bool(items) and has_more and pg < 10
        stamp = self.monotonic()
        with self.lock:
            self._catalog[key] = (stamp, items, has_more)
            if pg == 1:
                self._catalog_ts[(site, tab)] = stamp
            _trim_cache(self._catalog)
        return {"ok": True, "site": site, "tab": tab, "page": pg, "items": items, "more": has_more,
                "rotated": bool(fresh)}

    def catalog(self, site: str, tab: str = "tv", page: int = 1, fresh: bool = False) -> dict:
        if site not in SITES:
            return {"ok": False, "error": "不支持的平台"}
        if tab not in TABS:
            tab = "tv"
        if site in ("iqiyi", "mgtv"):
            pg = max(1, min(10, int(page or 1)))
            return self._catalog_native(site, tab, pg, fresh=fresh)
        buckets = TAB_QUERIES[tab]
        max_pages = max(1, len(buckets) // BUCKETS_PER_PAGE)
        pg = max(1, min(max_pages, int(page or 1)))
        key = (site, tab, pg)
        now = self.monotonic()
        with self.lock:
            cached = self._catalog.get(key)
            last_ts = self._catalog_ts.get((site, tab))
            if fresh and pg == 1:
                if cached is not None and last_ts is not None and now - last_ts < FRESH_GAP_S:
                    return {
                        "ok": True, "site": site, "tab": tab, "page": pg,
                        "items": cached[1], "more": cached[2],
                        "cooldown": max(1, int(FRESH_GAP_S - (now - last_ts))),
                    }
                self._catalog_rot[(site, tab)] = (self._catalog_rot.get((site, tab), 0) + BUCKETS_PER_PAGE) % len(buckets)
                for k in [k for k in self._catalog if k[0] == site and k[1] == tab]:
                    self._catalog.pop(k, None)
                cached = None
            elif not fresh and cached is not None and now - cached[0] < CATALOG_TTL_S:
                return {"ok": True, "site": site, "tab": tab, "page": pg, "items": cached[1], "more": cached[2]}
            rot = self._catalog_rot.get((site, tab), 0)
            prev_seen_ids: set[str] = set()
            prev_seen_titles: set[str] = set()
            if pg > 1:
                for p in range(1, pg):
                    prev_entry = self._catalog.get((site, tab, p))
                    if prev_entry is not None:
                        for it in prev_entry[1]:
                            prev_seen_ids.add(it.get("raw_id") or it.get("url") or "")
                            t = it.get("title") or ""
                            if t:
                                prev_seen_titles.add(t)
        ordered = buckets[rot:] + buckets[:rot]
        page_kws = ordered[(pg - 1) * BUCKETS_PER_PAGE : pg * BUCKETS_PER_PAGE]
        cate = "2007" if site == "youku" else ""

        def _fetch_one(kw: str) -> tuple[list[dict], bool]:
            return self._query_remote(site, kw, 1, cate=cate)

        batches: list[list[dict]] = []
        last_error: Exception | None = None
        if len(page_kws) == 1:
            try:
                batches.append(_fetch_one(page_kws[0])[0])
            except (OSError, ValueError, urllib.error.URLError) as error:
                last_error = error
        else:
            with ThreadPoolExecutor(max_workers=len(page_kws)) as pool:
                futs = [pool.submit(_fetch_one, kw) for kw in page_kws]
                for fut in futs:
                    try:
                        batches.append(fut.result()[0])
                    except (OSError, ValueError, urllib.error.URLError) as error:
                        last_error = error
        if not batches:
            self.relay.log(f"{SITE_LABELS[site]} 榜单取回失败：{type(last_error).__name__ if last_error else 'empty'}")
            return {"ok": False, "site": site, "tab": tab, "page": pg,
                    "error": f"{SITE_LABELS[site]} 暂时连不上，请稍后重试", "items": [], "more": False}
        items: list[dict] = []
        seen_ids = set(prev_seen_ids)
        seen_titles = set(prev_seen_titles)
        for batch in batches:
            for it in batch:
                kid = it.get("raw_id") or it.get("url") or ""
                title = it.get("title") or ""
                if (kid and kid in seen_ids) or (title and title in seen_titles):
                    continue
                if kid:
                    seen_ids.add(kid)
                if title:
                    seen_titles.add(title)
                items.append(it)
        items.sort(key=_item_sort_key, reverse=True)
        has_more = bool(items) and pg < max_pages
        stamp = self.monotonic()
        with self.lock:
            self._catalog[key] = (stamp, items, has_more)
            if pg == 1:
                self._catalog_ts[(site, tab)] = stamp
            _trim_cache(self._catalog)
        return {"ok": True, "site": site, "tab": tab, "page": pg, "items": items, "more": has_more,
                "rotated": bool(fresh)}

    def search(self, site: str, q: str, page: int = 1, fresh: bool = False) -> dict:
        if site not in SITES:
            return {"ok": False, "error": "不支持的平台"}
        query = " ".join(str(q or "").split())
        if not query:
            return {"ok": False, "error": "请输入搜索关键词"}
        if len(query) > QUERY_MAX:
            return {"ok": False, "error": f"关键词太长（最多 {QUERY_MAX} 个字符）"}
        pg = max(1, min(20, int(page or 1)))
        key = (site, query, pg)
        now = self.monotonic()
        with self.lock:
            cached = self._search.get(key)
        if cached is not None:
            age = now - cached[0]
            if fresh and age < FRESH_GAP_S:
                return {
                    "ok": True, "site": site, "q": query, "page": pg,
                    "items": cached[1], "more": cached[2],
                    "cooldown": max(1, int(FRESH_GAP_S - age)),
                }
            if not fresh and age < SEARCH_TTL_S:
                return {"ok": True, "site": site, "q": query, "page": pg, "items": cached[1], "more": cached[2]}
        try:
            items, has_more = self._query_remote(site, query, pg)
        except (OSError, ValueError, urllib.error.URLError) as error:
            self.relay.log(f"{SITE_LABELS[site]} 搜索失败：{type(error).__name__}")
            return {"ok": False, "site": site, "q": query, "page": pg,
                    "error": f"{SITE_LABELS[site]} 搜索暂时失败，请稍后重试", "items": [], "more": False}
        items.sort(key=_item_sort_key, reverse=True)
        with self.lock:
            self._search[key] = (self.monotonic(), items, has_more)
            _trim_cache(self._search)
        return {"ok": True, "site": site, "q": query, "page": pg, "items": items, "more": has_more}

    def _has_auth_cookies(self, site: str, cookies: dict[str, str]) -> bool:
        if site == "youku":
            return bool(cookies.get("_m_h5_tk") and any(cookies.get(k) for k in _YOUKU_AUTH_COOKIES))
        if site == "qq":
            return any(cookies.get(k) for k in _QQ_AUTH_COOKIES)
        if site == "iqiyi":
            return any(cookies.get(k) for k in _IQIYI_AUTH_COOKIES)
        if site == "mgtv":
            return any(cookies.get(k) for k in _MGTV_AUTH_COOKIES)
        return False

    def _fetch_remote_history(self, site: str, cookies: dict[str, str]) -> tuple[str, str, list[dict], bool]:
        if site not in _REMOTE_HISTORY_SITES:
            return "login", f"{SITE_LABELS[site]} 暂未接入云端观看历史，当前显示本地记录", [], False
        if site == "youku":
            if not self._has_auth_cookies("youku", cookies):
                return "login", "请先扫码登录优酷以同步真实观看历史", [], False
            token = cookies["_m_h5_tk"].split("_", 1)[0]
            ts = str(int(self.clock() * 1000))
            app_key = "24679788"
            data_obj = {
                "nlid": cookies.get("cna") or "XlQcF5xQrCcCAWoLKdGqIOhS",
                "uid": "",
                "pageLength": 50,
                "timestamp": ts,
                "appKey": "qPbb2hfIYugHjMaj",
                "appName": "pc",
                "hwClass": 1,
                "deviceName": "web",
                "isPlayController": 1,
                "ccode": "0502",
                "clientDrmAbility": 3,
            }
            data_str = json.dumps(data_obj, separators=(",", ":"), ensure_ascii=False)
            sign = hashlib.md5(f"{token}&{ts}&{app_key}&{data_str}".encode("utf-8")).hexdigest()
            qs = urllib.parse.urlencode({
                "jsv": "2.6.1", "appKey": app_key, "t": ts, "sign": sign,
                "api": "mtop.youku.playlog.open.get", "v": "1.0",
                "type": "json", "dataType": "json", "data": data_str,
            })
            cookie_hdr = "; ".join(f"{k}={v}" for k, v in cookies.items())
            try:
                ans = self.fetch_json(
                    f"{_YOUKU_HISTORY_URL}?{qs}",
                    headers={"Referer": "https://www.youku.com/", "Origin": "https://www.youku.com", "Cookie": cookie_hdr},
                )
            except (OSError, ValueError, urllib.error.URLError) as error:
                self.relay.log(f"优酷观看历史拉取失败：{type(error).__name__}")
                return "error", "优酷观看历史暂时拉取失败，请稍后重试", [], False
            ret_str = " ".join(str(x) for x in (ans.get("ret") or [])) if isinstance(ans.get("ret"), list) else str(ans.get("ret") or "")
            ret_up = ret_str.upper()
            if "SUCCESS" in ret_up:
                return "ready", "", normalize_youku_history(ans.get("data") if isinstance(ans.get("data"), dict) else {}), False
            if any(k in ret_up for k in ("TOKEN", "SESSION", "LOGIN")):
                return "login", "优酷登录态已过期，请点击右上角「重新扫码 / 切换账号」刷新登录", [], False
            return "error", "优酷观看历史暂时拉取失败，请稍后重试", [], False

        if not any(cookies.get(k) for k in _QQ_AUTH_COOKIES):
            return "login", "请先扫码登录腾讯视频以同步真实观看历史", [], False
        cookie_hdr = "; ".join(f"{k}={v}" for k, v in cookies.items())
        body = {
            "union_req": _QQ_HISTORY_UNION_REQ,
            "page_context": {"new_mark_label_enabled": "1", "page_size": "50"},
            "scene": 2,
            "data_version": 0,
        }
        try:
            ans = self.fetch_json(
                _QQ_HISTORY_URL,
                data=body,
                headers={
                    "Origin": "https://v.qq.com",
                    "Referer": "https://v.qq.com/",
                    "Cookie": cookie_hdr,
                    "Trpc-Trans-Info": _QQ_HISTORY_TRANS_INFO,
                },
            )
        except (OSError, ValueError, urllib.error.URLError) as error:
            self.relay.log(f"腾讯视频观看历史拉取失败：{type(error).__name__}")
            return "error", "腾讯视频观看历史暂时拉取失败，请稍后重试", [], False
        ret = ans.get("ret")
        if ret == 0 and isinstance(ans.get("data"), dict):
            items, has_more = normalize_qq_history(ans["data"])
            return "ready", "", items, has_more
        msg_raw = str(ans.get("msg") or "").lower()
        if ret in (10001, 10002, 10003, -1001, -101, 401, 403) or any(k in msg_raw for k in ("login", "auth", "token", "session")):
            return "login", "腾讯视频登录态已过期，请点击右上角「重新扫码 / 切换账号」刷新登录", [], False
        return "error", "腾讯视频观看历史暂时拉取失败，请稍后重试", [], False

    def _fetch_remote_favorites(self, site: str, cookies: dict[str, str]) -> tuple[str, str, list[dict], bool]:
        if site == "qq":
            if not self._has_auth_cookies("qq", cookies):
                return "login", "请先扫码登录腾讯视频以同步在追/收藏", [], False
            cookie_hdr = "; ".join(f"{k}={v}" for k, v in cookies.items())
            body = {"scene": 1, "filter": 1, "page": 1, "size": 50}
            try:
                ans = self.fetch_json(
                    _QQ_FAVORITES_URL,
                    data=body,
                    headers={
                        "Origin": "https://v.qq.com",
                        "Referer": "https://v.qq.com/",
                        "Cookie": cookie_hdr,
                        "pc_video_card_merge": "1",
                    },
                )
            except (OSError, ValueError, urllib.error.URLError) as error:
                self.relay.log(f"腾讯视频收藏拉取失败：{type(error).__name__}")
                return "error", "腾讯视频收藏暂时拉取失败，请稍后重试", [], False
            ret = ans.get("ret")
            if ret == 0 and isinstance(ans.get("data"), dict):
                items, has_more = normalize_qq_favorites(ans["data"])
                return "ready", "", items, has_more
            msg_raw = str(ans.get("msg") or "").lower()
            if ret in (10001, 10002, 10003, 15006, -1001, -101, 401, 403) or any(k in msg_raw for k in ("login", "auth", "token", "session")):
                return "login", "腾讯视频登录态已过期，请点击右上角「重新扫码 / 切换账号」刷新登录", [], False
            return "error", "腾讯视频收藏暂时拉取失败，请稍后重试", [], False
        if not self._has_auth_cookies(site, cookies):
            return "login", f"请先扫码登录{SITE_LABELS[site]}", [], False
        return "unsupported", f"{SITE_LABELS[site]}暂不支持自动同步云端追剧列表，以下为 RooTV 本地收藏", [], False

    def favorites(self, caller, site: str, fresh: bool = False) -> dict:
        if site not in SITES:
            return {"ok": False, "error": "不支持的平台"}
        key = (caller.user, site)
        now = self.monotonic()
        with self.lock:
            cached = self._favorites.get(key)
        cooldown = 0
        state, msg, items, has_more = "", "", [], False
        if cached is not None:
            age = now - cached[0]
            if fresh and age < FRESH_GAP_S:
                cooldown = max(1, int(FRESH_GAP_S - age))
                _, state, msg, items, has_more = cached
            elif not fresh and age < HISTORY_TTL_S:
                _, state, msg, items, has_more = cached
        if not state:
            cookies = _read_site_cookies(self._cookies_dir(), site)
            state, msg, items, has_more = self._fetch_remote_favorites(site, cookies)
            with self.lock:
                self._favorites[key] = (self.monotonic(), state, msg, items, has_more)
                _trim_cache(self._favorites)
        out = {
            "ok": True,
            "site": site,
            "state": state,
            "remote": state == "ready",
            "items": items if state == "ready" else [],
            "more": has_more if state == "ready" else False,
            "message": "" if state == "ready" else msg,
        }
        if cooldown:
            out["cooldown"] = cooldown
        return out

    def _warm_history_bg(self, user: int, site: str) -> None:
        key = (user, site)
        try:
            cookies = _read_site_cookies(self._cookies_dir(), site)
            if not self._has_auth_cookies(site, cookies):
                return
            state, msg, remote_items, has_more = self._fetch_remote_history(site, cookies)
            with self.lock:
                self._history[key] = (self.monotonic(), state, msg, remote_items, has_more)
                _trim_cache(self._history)
        except Exception:  # noqa: BLE001 — 后台预热静默失败，不影响首页
            pass
        finally:
            with self.lock:
                self._history_inflight.discard(key)

    def recent_for_home(self, caller, limit: int = 12) -> list[dict]:
        """首页「继续观看」专用：严格零同步网络 I/O，只读内存缓存 + 本地记录；缺失/过期时后台预热。"""
        max_items = max(0, int(limit or 0))
        if max_items == 0:
            return []
        local_all = self.store.load(caller.user)["recent"]
        cdir = self._cookies_dir()
        now = self.monotonic()
        cached_by_site: dict[str, list[dict]] = {}
        to_warm: list[str] = []
        with self.lock:
            for site in SITES:
                key = (caller.user, site)
                cached = self._history.get(key)
                if cached is not None and cached[1] == "ready":
                    cached_by_site[site] = list(cached[3])
                if site in _REMOTE_HISTORY_SITES:
                    fresh_cache = cached is not None and (now - cached[0]) < HISTORY_TTL_S
                    last_warm = self._history_warm_ts.get(key)
                    warm_ok = last_warm is None or (now - last_warm) >= FRESH_GAP_S
                    if not fresh_cache and warm_ok and key not in self._history_inflight:
                        cookie_path = (cdir / f"{COOKIE_SITE[site]}.txt") if cdir is not None else None
                        if cookie_path is not None and cookie_path.is_file():
                            self._history_inflight.add(key)
                            self._history_warm_ts[key] = now
                            to_warm.append(site)
        for site in to_warm:
            t = threading.Thread(
                target=self._warm_history_bg,
                args=(caller.user, site),
                daemon=True,
                name=f"cnplat-warm-{site}",
            )
            t.start()
        combined: list[dict] = []
        for site in SITES:
            local_site = [r for r in local_all if r.get("site") == site]
            remote_site = cached_by_site.get(site) or []
            if remote_site or local_site:
                combined.extend(_dedupe_history_items(remote_site + local_site))
        combined.sort(key=lambda r: -(r.get("at") or 0))
        return combined[:max_items]

    def history(self, caller, site: str, fresh: bool = False) -> dict:
        if site not in SITES:
            return {"ok": False, "error": "不支持的平台"}
        local_items = _dedupe_history_items([r for r in self.store.load(caller.user)["recent"] if r.get("site") == site])
        key = (caller.user, site)
        now = self.monotonic()
        with self.lock:
            cached = self._history.get(key)
        cooldown = 0
        state, msg, remote_items, has_more = "", "", [], False
        if cached is not None:
            age = now - cached[0]
            if fresh and age < FRESH_GAP_S:
                cooldown = max(1, int(FRESH_GAP_S - age))
                _, state, msg, remote_items, has_more = cached
            elif not fresh and age < HISTORY_TTL_S:
                _, state, msg, remote_items, has_more = cached
        if not state:
            cookies = _read_site_cookies(self._cookies_dir(), site)
            state, msg, remote_items, has_more = self._fetch_remote_history(site, cookies)
            with self.lock:
                self._history[key] = (self.monotonic(), state, msg, remote_items, has_more)
                _trim_cache(self._history)
        if state == "ready":
            merged = _dedupe_history_items(list(remote_items) + list(local_items), prefer_remote=True)
            out = {"ok": True, "site": site, "state": "ready", "remote": True,
                   "items": merged, "more": has_more, "message": ""}
        else:
            out = {"ok": True, "site": site, "state": state, "remote": False,
                   "items": local_items, "more": False, "message": msg}
        if cooldown:
            out["cooldown"] = cooldown
        return out

    def record_watch(self, caller, body: dict) -> dict:
        if not isinstance(body, dict):
            return {"ok": False, "error": "请求格式不对"}
        action = str(body.get("action") or "add")
        site = str(body.get("site") or "").strip().lower()
        if action == "clear":
            if site not in SITES:
                return {"ok": False, "error": "不支持的平台"}
            data = self.store.update(
                caller.user,
                lambda d: d.__setitem__("recent", [r for r in d["recent"] if r.get("site") != site]),
            )
            with self.lock:
                self._history.pop((caller.user, site), None)
            return {"ok": True, "recent": data["recent"]}
        url = safe_platform_url(site, str(body.get("url") or ""))
        if site not in SITES or not url:
            return {"ok": False, "error": "链接不受支持"}
        if action == "remove":
            data = self.store.update(
                caller.user,
                lambda d: d.__setitem__("recent", [r for r in d["recent"] if r.get("url") != url]),
            )
            with self.lock:
                self._history.pop((caller.user, site), None)
            return {"ok": True, "recent": data["recent"]}
        clean_title, clean_episode = _split_show_title_episode(
            str(body.get("title") or SITE_LABELS[site]),
            str(body.get("episode") or ""),
        )
        title = clean_title or SITE_LABELS[site]
        poster_raw = str(body.get("poster") or "").strip()
        poster = poster_raw if poster_raw.startswith("api/cnplat/thumb?") else thumb_proxy(poster_raw)
        pos_val = _parse_opt_sec(body.get("position"))
        dur_val = _parse_opt_sec(body.get("duration"))
        norm_url = _norm_history_url(url)
        entry = {
            "id": str(body.get("id") or f"{site}:{url}")[:120],
            "site": site,
            "site_label": SITE_LABELS[site],
            "title": title,
            "episode": clean_episode,
            "art": poster,
            "url": url,
            "at": int(self.clock()),
        }

        new_key = _history_show_key(entry)

        def change(d: dict):
            prev = next((r for r in d["recent"] if _norm_history_url(r.get("url") or "") == norm_url), None)
            same_show = prev or next((r for r in d["recent"] if r.get("site") == site and _history_show_key(r) == new_key), None)
            if not entry["art"] and same_show and same_show.get("art"):
                entry["art"] = same_show["art"]
            if pos_val is not None or dur_val is not None:
                pos = pos_val if pos_val is not None else max(0, int((prev or {}).get("position") or 0))
                dur = dur_val if dur_val is not None else max(0, int((prev or {}).get("duration") or 0))
                done = bool(dur > 0 and pos >= dur - 15)
            elif prev is not None:
                pos = max(0, int(prev.get("position") or 0))
                dur = max(0, int(prev.get("duration") or 0))
                done = bool(prev.get("done")) if "done" in prev else bool(dur > 0 and pos >= dur - 15)
            else:
                pos, dur, done = 0, 0, False
            entry["position"] = pos
            entry["duration"] = dur
            entry["done"] = done
            remaining = _dedupe_history_items([
                r for r in d["recent"]
                if _norm_history_url(r.get("url") or "") != norm_url
                and not (r.get("site") == site and _history_show_key(r) == new_key)
            ])
            d["recent"] = [entry] + remaining
            del d["recent"][RECENT_MAX:]

        data = self.store.update(caller.user, change)
        with self.lock:
            self._history.pop((caller.user, site), None)
        return {"ok": True, "recent": data["recent"]}

    def toggle_like(self, caller, body: dict) -> dict:
        if not isinstance(body, dict):
            return {"ok": False, "error": "请求格式不对"}
        action = str(body.get("action") or "toggle")
        if action not in ("toggle", "add", "remove"):
            return {"ok": False, "error": "请求格式不对"}
        site = str(body.get("site") or "").strip().lower()
        url = safe_platform_url(site, str(body.get("url") or ""))
        if site not in SITES or not url:
            return {"ok": False, "error": "链接不受支持"}
        title = _clean(body.get("title") or SITE_LABELS[site], 100)
        poster_raw = str(body.get("poster") or "").strip()
        poster = poster_raw if poster_raw.startswith("api/cnplat/thumb?") else thumb_proxy(poster_raw)
        entry = {
            "id": str(body.get("id") or f"{site}:{url}")[:120],
            "site": site,
            "site_label": SITE_LABELS[site],
            "title": title,
            "episode": _clean(body.get("episode") or "", 40),
            "art": poster,
            "url": url,
            "at": int(self.clock()),
        }
        result = {"liked": False}

        def change(d: dict):
            likes = d.get("likes") if isinstance(d.get("likes"), list) else []
            exists = any(r.get("url") == url for r in likes)
            want_add = (action == "add") or (action == "toggle" and not exists)
            if want_add:
                d["likes"] = [entry] + [r for r in likes if r.get("url") != url]
                del d["likes"][LIKES_MAX:]
                result["liked"] = True
            else:
                d["likes"] = [r for r in likes if r.get("url") != url]
                result["liked"] = False

        data = self.store.update(caller.user, change)
        return {"ok": True, "liked": result["liked"], "likes": data["likes"]}

    def thumb(self, url: str) -> tuple[int, str, bytes]:
        text = str(url or "").strip()
        if not good_thumb_url(text):
            return 404, "text/plain", b"not found"
        with self.lock:
            cached = self._thumbs.get(text)
            if cached is not None:
                return 200, cached[1], cached[2]
        try:
            ctype, body = self.fetch_thumb(text)
        except (OSError, ValueError, urllib.error.URLError):
            return 404, "text/plain", b"not found"
        with self.lock:
            self._thumbs[text] = (self.monotonic(), ctype, body)
            _trim_cache(self._thumbs, THUMB_CACHE_MAX)
        return 200, ctype, body

    def forget(self, user: int) -> None:
        with self.lock:
            for k in [k for k in self._history if k[0] == user]:
                self._history.pop(k, None)
            for k in [k for k in self._favorites if k[0] == user]:
                self._favorites.pop(k, None)
            for k in [k for k in self._history_warm_ts if k[0] == user]:
                self._history_warm_ts.pop(k, None)
            for k in [k for k in self._history_inflight if k[0] == user]:
                self._history_inflight.discard(k)
        self.store.delete(user)


# ---------------------------------------------------------------- web.py 转过来的请求

def attach(relay) -> "CNPlat | None":
    if relay.selfhost is None or relay.accounts is None:
        return None
    return CNPlat(relay, Path(relay.accounts.path).parent / "cnplat", clock=relay.clock)


def caller_of(handler, relay):
    if getattr(relay, "cnplat", None) is None:
        return None
    caller = handler._caller()
    if caller is None or caller.guest or caller.user is None:
        return None
    return caller


def get(handler, relay, path: str) -> bool:
    if path not in (
        PREFIX + "/status",
        PREFIX + "/history",
        PREFIX + "/favorites",
        PREFIX + "/catalog",
        PREFIX + "/search",
        PREFIX + "/thumb",
    ):
        return False
    caller = caller_of(handler, relay)
    if caller is None:
        handler._not_found()
        return True
    cp = relay.cnplat
    query = handler._query()
    if path == PREFIX + "/status":
        handler._json(cp.status(caller))
    elif path == PREFIX + "/history":
        handler._json(cp.history(caller, query.get("site") or "", fresh=query.get("fresh") == "1"))
    elif path == PREFIX + "/favorites":
        handler._json(cp.favorites(caller, query.get("site") or "", fresh=query.get("fresh") == "1"))
    elif path == PREFIX + "/thumb":
        status, ctype, data = cp.thumb(query.get("u") or "")
        if status != 200:
            handler._not_found()
            return True
        handler.send_response(200)
        handler.send_header("Content-Type", ctype)
        handler.send_header("Content-Length", str(len(data)))
        handler.send_header("Cache-Control", "public, max-age=86400")
        handler.end_headers()
        handler.wfile.write(data)
    elif path == PREFIX + "/catalog":
        pg_s = query.get("page") or "1"
        pg = int(pg_s) if pg_s.isdigit() and len(pg_s) < 4 else 1
        handler._json(cp.catalog(query.get("site") or "", tab=query.get("tab") or "tv",
                                 page=pg, fresh=query.get("fresh") == "1"))
    else:
        pg_s = query.get("page") or "1"
        pg = int(pg_s) if pg_s.isdigit() and len(pg_s) < 4 else 1
        handler._json(cp.search(query.get("site") or "", query.get("q") or "",
                                page=pg, fresh=query.get("fresh") == "1"))
    return True


def _read_body(handler, limit: int = COOKIE_MAX_BYTES + 8192) -> dict | None:
    try:
        length = int(handler.headers.get("Content-Length") or 0)
    except ValueError:
        return None
    if length == 0:
        return {}
    if not 0 < length <= limit:
        return None
    try:
        handler._read_body = True
        body = json.loads(handler.rfile.read(length))
    except ValueError:
        return None
    return body if isinstance(body, dict) else None


def post(handler, relay, path: str) -> bool:
    if path not in (PREFIX + "/session", PREFIX + "/watch", PREFIX + "/like"):
        return False
    body = _read_body(handler)
    caller = caller_of(handler, relay)
    if caller is None:
        handler._not_found()
        return True
    if body is None:
        handler._json({"ok": False, "error": "请求格式不对"}, 400)
        return True
    if path == PREFIX + "/session":
        handler._json(relay.cnplat.save_session(caller, body))
    elif path == PREFIX + "/like":
        handler._json(relay.cnplat.toggle_like(caller, body))
    else:
        handler._json(relay.cnplat.record_watch(caller, body))
    return True
