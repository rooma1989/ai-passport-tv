"""视频收藏（本地收藏 + B 站收藏夹对接 + YouTube 稍后再看 / 赞过的视频）。

只在自建 / 电脑客户端提供；云端和访客一律 404。数据按用户存在数据目录的 favorites/<用户 id>.json
（目录 0700、文件 0600，原子写入）。

    GET  /api/favorites                              本地收藏列表 + 设置（不访问外网）
    POST /api/favorites/toggle                       {"item": {...}, "action"?: "add"|"remove"|"toggle"}
                                                     收藏或取消收藏；B 站视频且开了 bili_sync 时同步写回 B 站收藏夹
    POST /api/favorites/settings                     {"bili_sync"?: bool, "bili_folder"?: "<media_id>"}
    GET  /api/favorites/bilibili[?folder=<id>&page=<n>&fresh=1]
                                                     B 站收藏夹列表 + 指定收藏夹的视频（带分页、缓存、冷却）
    GET  /api/favorites/bilibili/liked[?fresh=1]     B 站赞过的视频（带缓存、冷却）
    GET  /api/favorites/youtube[?kind=watchlater|liked&page=<n>&fresh=1]
                                                     YouTube 稍后再看 / 赞过的视频（仅管理员，带分页、缓存、冷却）
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
from pathlib import Path

from . import accountfeeds, home
from .bilibili import API, BLOCKED_HINT, _query, blocked, cover_url

PREFIX = "/api/favorites"
LOCAL_MAX = 500
BILI_PAGE_N = 40
YT_FAV_N = 40
YT_FAV_MORE_N = 48
YT_PAGE_MAX = 9
TTL_BILI_S = 120
TTL_YT_S = 300
FRESH_GAP_S = 10
ERROR_GAP_S = 60
BLOCKED_GAP_S = 300
VIEW_KEEP = 300
DEFAULT_SETTINGS = {"bili_sync": True, "bili_folder": ""}
YT_KINDS = ("watchlater", "liked")

_BVID = re.compile(r"^BV[0-9A-Za-z]{10}$")
_YTID = re.compile(r"^[A-Za-z0-9_-]{11}$")
_MID = re.compile(r"^[0-9]{1,20}$")
_FOLDER_ID = re.compile(r"^[0-9]{1,20}$")
_SAFE_KEY = re.compile(r"^[A-Za-z0-9:_./-]{1,200}$")
_SITE_OK = frozenset({"bilibili", "youtube", "library", "web", "cast", "qq", "youku"})

LOGIN_BILI = "先在「设置 → B 站账号」扫码登录 B 站"
INVALID_BILI = "B 站登录已失效，请重新扫码"
UNREACHABLE_BILI = "B 站连不上：检查路由器或代理"
REFUSED_BILI = "B 站拒绝了这次请求（可能太频繁），过几分钟再试"
YT_ADMIN_ONLY = "YouTube 收藏只有管理员可见"
YT_LOGIN = "YouTube 说没有登录：cookies 可能过期了，在「设置 → YouTube」重新导入或从浏览器读取"
YT_DOWN = "连不上 YouTube：检查「设置 → YouTube」的代理"
YT_OLD = "YouTube 节点太旧，不认识稍后再看/点赞：更新节点（ytnode.py）后再试"
YT_SLOW = "YouTube 这次太慢了，过一会儿再试"


class FavError(Exception):
    def __init__(self, state: str, message: str, gap: float = ERROR_GAP_S):
        super().__init__(message)
        self.state = state
        self.message = message
        self.gap = gap


# ---------------------------------------------------------------- 纯函数

def _int(value) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else 0


def _clean(value, limit: int) -> str:
    text = " ".join(str(value or "").split())
    return text if len(text) <= limit else text[:limit - 1] + "…"


def fav_key(site: str, vid: str, play: dict | None = None) -> str:
    """规范的收藏去重键：bilibili:BV... / youtube:<11位> / library:<id> / web:<id> / cast:<site>:<id>。"""
    s = str(site or "").strip().lower()
    v = str(vid or "").strip()
    if not v and isinstance(play, dict):
        v = str(play.get("id") or play.get("item") or "").strip()
    if not s and isinstance(play, dict):
        s = str(play.get("site") or play.get("kind") or "").strip().lower()
    if s in ("feed", "history"):
        s = str((play or {}).get("site") or "").strip().lower()
    if s == "bilibili" and _BVID.match(v):
        return f"bilibili:{v}"
    if s == "bilibili" and v.startswith("ss") and v[2:].isdigit():
        return f"bilibili:{v}"
    if s == "youtube" and _YTID.match(v):
        return f"youtube:{v}"
    if s in _SITE_OK and v:
        head = v[:180]
        key = f"{s}:{head}"
        return key if _SAFE_KEY.match(key) else f"{s}:{re.sub(r'[^A-Za-z0-9:_./-]', '_', head)}"
    if v and _BVID.match(v):
        return f"bilibili:{v}"
    if v and _YTID.match(v):
        return f"youtube:{v}"
    return ""


def _safe_art(url: str, site: str, vid: str) -> str:
    raw = str(url or "").strip()
    if raw.startswith(("api/bili/thumb?", "api/cnplat/thumb?")):
        return raw[:400]
    if raw.startswith(("http://", "https://")):
        return cover_url(raw) or (home.youtube_cover(vid) if site == "youtube" and _YTID.match(vid) else raw[:400])
    if site == "youtube" and _YTID.match(vid):
        return home.youtube_cover(vid)
    return ""


def bili_fav_items(data: dict) -> list[dict]:
    """B 站 /x/v3/fav/resource/list 的 data.medias → 内部条目列表。"""
    found, seen = [], set()
    for m in (data or {}).get("medias") or []:
        if not isinstance(m, dict):
            continue
        if m.get("type") != 2 or m.get("attr") not in (0, None):
            continue
        bvid = str(m.get("bvid") or m.get("bv_id") or "")
        title = _clean(m.get("title"), 120)
        if not _BVID.match(bvid) or not title or title == "已失效视频" or bvid in seen:
            continue
        seen.add(bvid)
        upper = m.get("upper") if isinstance(m.get("upper"), dict) else {}
        cnt = m.get("cnt_info") if isinstance(m.get("cnt_info"), dict) else {}
        mid = str(upper.get("mid") or "")
        found.append(accountfeeds.entry(
            "bilibili", bvid, title,
            author=_clean(upper.get("name"), 40),
            author_id=mid if _MID.match(mid) else "",
            face=cover_url(upper.get("face")),
            cover=cover_url(m.get("cover")),
            duration=_int(m.get("duration")),
            date=_int(m.get("fav_time") or m.get("pubtime")),
            views=_int(cnt.get("play")),
            likes=_int(cnt.get("thumb_up") or cnt.get("collect")),
        ))
    return found


def local_media(row: dict) -> dict:
    """本地收藏存盘记录 → 首页卡片节目结构（home.py / console.js 可直接播放）。"""
    site = str(row.get("site") or "bilibili")
    vid = str(row.get("vid") or "")
    key = str(row.get("key") or fav_key(site, vid, row.get("play")))
    title = _clean(row.get("title") or vid or key, 120)
    author = _clean(row.get("author") or "", 40)
    play = dict(row.get("play")) if isinstance(row.get("play"), dict) else None
    if not play:
        if site in ("bilibili", "youtube"):
            play = {"kind": "feed", "site": site, "id": vid, "title": title}
        elif site == "library":
            play = {"kind": "library", "id": vid}
        else:
            play = {"kind": "feed", "site": site, "id": vid, "title": title}
    art = str(row.get("art") or "")
    if art and art.startswith(("http://", "https://")) and site == "bilibili":
        art = home.thumb(cover_url(art) or art)
    elif not art and site == "youtube" and _YTID.match(vid):
        art = home.youtube_cover(vid)
    item = {
        "id": f"fav:{key}",
        "fav_key": key,
        "kind": "video",
        "title": title,
        "subtitle": author,
        "source": site,
        "duration": _int(row.get("duration")),
        "pubdate": _int(row.get("saved_at")),
        "saved_at": _int(row.get("saved_at")),
        "art": {"url": art, "ratio": "wide"},
        "creator": {"id": str(row.get("author_id") or ""), "name": author, "face": str(row.get("face") or "")},
        "play": play,
    }
    if site == "bilibili" and vid.startswith("ss"):
        item["pc_only"] = True
    return item


def _normalize_row(raw: dict, now: float) -> tuple[dict | None, str]:
    if not isinstance(raw, dict):
        return None, "请求格式不对"
    play = raw.get("play") if isinstance(raw.get("play"), dict) else {}
    site = str(raw.get("site") or raw.get("source") or play.get("site") or "").strip().lower()
    vid = str(raw.get("vid") or raw.get("id") or play.get("id") or "").strip()
    if site in ("feed", "history"):
        site = str(play.get("site") or "").strip().lower()
    if not site and _BVID.match(vid):
        site = "bilibili"
    if not site and _YTID.match(vid):
        site = "youtube"
    key = str(raw.get("key") or raw.get("fav_key") or "").strip()
    if not key:
        key = fav_key(site, vid, play)
    if not key:
        return None, "不支持收藏这个条目"
    if ":" in key and not site:
        site = key.split(":", 1)[0]
    if ":" in key and not vid:
        vid = key.split(":", 1)[1]
    title = _clean(raw.get("title") or play.get("title") or vid, 120)
    if not title:
        return None, "缺少视频标题"
    art_raw = raw.get("art")
    if isinstance(art_raw, dict):
        art_raw = art_raw.get("url") or ""
    creator = raw.get("creator") if isinstance(raw.get("creator"), dict) else {}
    author = _clean(raw.get("author") or raw.get("subtitle") or creator.get("name") or "", 40)
    author_id = str(raw.get("author_id") or creator.get("id") or "")[:40]
    face = str(raw.get("face") or creator.get("face") or "")[:400]
    if not face.startswith(("api/bili/thumb?", "http://", "https://")):
        face = ""
    safe_play = {}
    if play:
        pkind = str(play.get("kind") or "")
        if pkind == "feed" and play.get("site") in ("bilibili", "youtube") and play.get("id"):
            safe_play = {"kind": "feed", "site": str(play["site"]), "id": str(play["id"]), "title": title}
            if _int(play.get("part")):
                safe_play["part"] = int(play["part"])
            if _int(play.get("ep")):
                safe_play["ep"] = int(play["ep"])
        elif pkind == "library" and play.get("id"):
            safe_play = {"kind": "library", "id": str(play["id"])}
        elif pkind in ("web", "direct", "cast", "cnplat") and (play.get("id") or play.get("item") or play.get("url")):
            safe_play = {k: v for k, v in play.items() if k in ("kind", "site", "id", "item", "url", "title", "ep")}
    if not safe_play:
        if site in ("bilibili", "youtube"):
            safe_play = {"kind": "feed", "site": site, "id": vid, "title": title}
        elif site == "library":
            safe_play = {"kind": "library", "id": vid}
        else:
            safe_play = {"kind": "feed", "site": site, "id": vid, "title": title}
    row = {
        "key": key,
        "site": site or "web",
        "vid": vid[:180],
        "title": title,
        "author": author,
        "author_id": author_id,
        "face": face,
        "art": _safe_art(str(art_raw or ""), site, vid),
        "duration": _int(raw.get("duration")),
        "saved_at": int(now),
        "play": safe_play,
    }
    return row, ""


# ---------------------------------------------------------------- 存储（favorites/<用户 id>.json）

class Store:
    """favorites/<用户 id>.json：{"user", "settings": {...}, "items": [...]}。目录 0700、文件 0600。"""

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
            settings = data.get("settings") if isinstance(data.get("settings"), dict) else {}
            folder = str(settings.get("bili_folder") or "")
            data["settings"] = {
                "bili_sync": bool(settings.get("bili_sync", DEFAULT_SETTINGS["bili_sync"])),
                "bili_folder": folder if _FOLDER_ID.match(folder) else "",
            }
            items = data.get("items") if isinstance(data.get("items"), list) else []
            data["items"] = [it for it in items if isinstance(it, dict) and it.get("key")]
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


# ---------------------------------------------------------------- 服务

class Favorites:
    def __init__(self, relay, root: Path, background: bool = True, clock=time.time, monotonic=time.monotonic):
        self.relay = relay
        self.store = Store(root)
        self.background = background
        self.clock = clock
        self.monotonic = monotonic
        self.lock = threading.RLock()
        self._yt_lock = threading.Lock()
        # (user,) -> (at, folders)
        self._bili_folders: dict[int, tuple[float, list[dict]]] = {}
        # (user, folder_id, page) -> (at, items, has_more)
        self._bili_pages: dict[tuple[int, str, int], tuple[float, list[dict], bool]] = {}
        self._bili_errors: dict[tuple[int, str, int], tuple[float, str, str, float]] = {}
        self._bili_liked: dict[int, tuple[float, list[dict]]] = {}
        self._bili_liked_errors: dict[int, tuple[float, str, str, float]] = {}
        self._bili_aids: dict[str, int] = {}
        # (user, kind) -> (at, items)
        self._yt_cache: dict[tuple[int, str], tuple[float, list[dict]]] = {}
        self._yt_errors: dict[tuple[int, str], tuple[float, str, str, float]] = {}
        self._yt_busy: set[tuple[int, str]] = set()
        # user -> {kind: {"at", "seen", "pages", "raw"}}
        self._yt_pages: dict[int, dict[str, dict]] = {}

    # ---- 登录状态 ----

    def _bili_status(self, user: int) -> tuple[str, str]:
        accounts = getattr(self.relay, "bili_accounts", None)
        if accounts is None:
            return "error", LOGIN_BILI
        record = accounts.record(user)
        if record is None:
            return "login", LOGIN_BILI
        if record.get("invalid"):
            return "login", INVALID_BILI
        return "ok", ""

    def _owner_mid(self, user: int) -> str:
        accounts = getattr(self.relay, "bili_accounts", None)
        if accounts is None:
            return ""
        record = accounts.record(user) or {}
        mid = str((record.get("cookies") or {}).get("DedeUserID") or (record.get("profile") or {}).get("mid") or "")
        return mid if _MID.match(mid) else ""

    def _yt_cookies(self) -> bool:
        feeds = getattr(self.relay, "account_feeds", None)
        if feeds is not None and hasattr(feeds, "yt_cookies"):
            return bool(feeds.yt_cookies())
        if getattr(self.relay, "youtube_kind", "") != "local":
            return True
        from . import ytaccount
        try:
            return not ytaccount.subscriptions(self.relay).gate()
        except (OSError, ValueError, TypeError):
            return False

    def _youtube_status(self, caller) -> tuple[str, str]:
        if getattr(caller, "role", "") != "admin" or self.relay.clients.get("youtube") is None:
            return "hidden", YT_ADMIN_ONLY
        if not self._yt_cookies():
            return "login", YT_LOGIN
        return "ok", ""

    # ---- 本地收藏 ----

    def local_list(self, caller) -> dict:
        data = self.store.load(caller.user)
        items = [local_media(row) for row in data["items"]]
        bili_state, _ = self._bili_status(caller.user)
        yt_state, _ = self._youtube_status(caller)
        with self.lock:
            cached_folders = self._bili_folders.get(caller.user)
            folders = list(cached_folders[1]) if cached_folders else []
        return {
            "ok": True,
            "items": items,
            "keys": [row["key"] for row in data["items"]],
            "settings": dict(data["settings"]),
            "bili_login": bili_state == "ok",
            "bili_folders": folders,
            "yt_ready": yt_state == "ok",
            "yt_hidden": yt_state == "hidden",
        }

    def set_settings(self, caller, body: dict) -> dict:
        if not isinstance(body, dict):
            return {"ok": False, "error": "请求格式不对"}
        changes = {}
        if "bili_sync" in body:
            if not isinstance(body["bili_sync"], bool):
                return {"ok": False, "error": "请求格式不对"}
            changes["bili_sync"] = body["bili_sync"]
        if "bili_folder" in body:
            folder = str(body["bili_folder"] or "")
            if folder and not _FOLDER_ID.match(folder):
                return {"ok": False, "error": "收藏夹编号不对"}
            changes["bili_folder"] = folder
        if not changes:
            return {"ok": False, "error": "请求格式不对"}
        data = self.store.update(caller.user, lambda d: d["settings"].update(changes))
        return {"ok": True, "settings": dict(data["settings"])}

    def toggle(self, caller, body: dict) -> dict:
        if not isinstance(body, dict):
            return {"ok": False, "error": "请求格式不对"}
        action = str(body.get("action") or "toggle")
        if action not in ("add", "remove", "toggle"):
            return {"ok": False, "error": "请求格式不对"}
        raw_item = body.get("item") if isinstance(body.get("item"), dict) else body
        row, err = _normalize_row(raw_item, self.clock())
        if row is None:
            return {"ok": False, "error": err}
        key = row["key"]
        result = {"added": False, "saved": False}

        def change(data: dict):
            existing_idx = next((i for i, it in enumerate(data["items"]) if it.get("key") == key), -1)
            want_add = (action == "add") or (action == "toggle" and existing_idx < 0)
            if want_add:
                if existing_idx >= 0:
                    data["items"].pop(existing_idx)
                data["items"].insert(0, row)
                if len(data["items"]) > LOCAL_MAX:
                    del data["items"][LOCAL_MAX:]
                result["added"] = True
                result["saved"] = True
            else:
                if existing_idx >= 0:
                    data["items"].pop(existing_idx)
                result["added"] = False
                result["saved"] = False

        data = self.store.update(caller.user, change)
        synced = None
        sync_error = ""
        if (row["site"] == "bilibili" and _BVID.match(row["vid"])
                and data["settings"].get("bili_sync")
                and self._bili_status(caller.user)[0] == "ok"):
            synced, sync_error = self._bili_deal(
                caller.user, row["vid"], add=result["saved"],
                folder_id=data["settings"].get("bili_folder") or "",
            )
            if synced:
                self._invalidate_bili(caller.user)
        return {
            "ok": True,
            "key": key,
            "saved": result["saved"],
            "added": result["added"],
            "item": local_media(row) if result["saved"] else None,
            "count": len(data["items"]),
            "bili_synced": synced,
            "bili_error": sync_error,
        }

    # ---- B 站收藏夹对接 & 写回 ----

    def _invalidate_bili(self, user: int) -> None:
        with self.lock:
            self._bili_folders.pop(user, None)
            for k in [k for k in self._bili_pages if k[0] == user]:
                self._bili_pages.pop(k, None)
            for k in [k for k in self._bili_errors if k[0] == user]:
                self._bili_errors.pop(k, None)

    def _bili_get_json(self, user: int, path: str, params: dict) -> dict:
        accounts = self.relay.bili_accounts
        login = accounts.login_for(user) if accounts is not None else None
        if login is None:
            raise FavError("login", LOGIN_BILI)
        try:
            answer, _ = accounts.fetch(f"{API}{path}?{_query(params)}", login.header())
        except (OSError, ValueError) as error:
            self.relay.log(f"用户 {user} 取 B 站收藏 {path} 失败：{type(error).__name__}")
            if blocked(error):
                raise FavError("blocked", BLOCKED_HINT, BLOCKED_GAP_S) from None
            raise FavError("error", UNREACHABLE_BILI) from None
        if not isinstance(answer, dict):
            raise FavError("error", REFUSED_BILI)
        if answer.get("code") == -101:
            accounts.mark_invalid(user)
            raise FavError("login", INVALID_BILI)
        if answer.get("code") != 0:
            self.relay.log(f"用户 {user} 取 B 站收藏 {path}：code={answer.get('code')}")
            raise FavError("error", REFUSED_BILI)
        data = answer.get("data")
        return data if isinstance(data, dict) else {}

    def _bili_folders_for(self, user: int, fresh: bool = False) -> list[dict]:
        now = self.monotonic()
        with self.lock:
            cached = self._bili_folders.get(user)
            if cached is not None and not fresh and now - cached[0] < TTL_BILI_S:
                return list(cached[1])
            if cached is not None and fresh and now - cached[0] < FRESH_GAP_S:
                return list(cached[1])
        mid = self._owner_mid(user)
        if not mid:
            raise FavError("login", LOGIN_BILI)
        data = self._bili_get_json(user, "/x/v3/fav/folder/created/list-all", {"up_mid": mid})
        folders = []
        for row in data.get("list") or []:
            if not isinstance(row, dict) or not str(row.get("id") or "").isdigit():
                continue
            folders.append({
                "id": str(row["id"]),
                "title": _clean(row.get("title"), 40) or str(row["id"]),
                "count": _int(row.get("media_count")),
            })
        with self.lock:
            self._bili_folders[user] = (self.monotonic(), folders)
        return list(folders)

    def _bili_aid(self, user: int, bvid: str) -> int:
        with self.lock:
            aid = self._bili_aids.get(bvid)
            if aid:
                return aid
        data = self._bili_get_json(user, "/x/web-interface/view", {"bvid": bvid})
        aid = _int(data.get("aid"))
        if aid:
            with self.lock:
                self._bili_aids[bvid] = aid
                while len(self._bili_aids) > VIEW_KEEP:
                    self._bili_aids.pop(next(iter(self._bili_aids)))
        return aid

    def _bili_deal(self, user: int, bvid: str, add: bool, folder_id: str = "") -> tuple[bool, str]:
        accounts = self.relay.bili_accounts
        login = accounts.login_for(user) if accounts is not None else None
        if login is None or not getattr(login, "csrf", ""):
            return False, LOGIN_BILI
        try:
            target = folder_id if _FOLDER_ID.match(folder_id) else ""
            if not target:
                folders = self._bili_folders_for(user, fresh=False)
                if not folders:
                    return False, "没有找到 B 站收藏夹"
                target = folders[0]["id"]
            aid = self._bili_aid(user, bvid)
            if not aid:
                return False, "找不到这个视频的 av 号"
            payload = {
                "rid": aid,
                "type": 2,
                "add_media_ids": target if add else "",
                "del_media_ids": "" if add else target,
                "platform": "web",
                "csrf": login.csrf,
            }
            answer, _ = accounts.fetch(f"{API}/x/v3/fav/resource/deal", login.header(), data=payload)
        except FavError as error:
            return False, error.message
        except (OSError, ValueError) as error:
            self.relay.log(f"用户 {user} 同步 B 站收藏失败：{type(error).__name__}")
            return False, UNREACHABLE_BILI
        if not isinstance(answer, dict):
            return False, REFUSED_BILI
        code = answer.get("code")
        if code in (0, 11201, 11202):
            # 11201 已在收藏夹，11202 已不在收藏夹
            return True, ""
        if code == -101:
            accounts.mark_invalid(user)
            return False, INVALID_BILI
        return False, f"B 站返回错误（{code}）"

    def bili_list(self, caller, folder_id: str = "", page: int = 1, fresh: bool = False) -> dict:
        page = max(1, min(50, int(page or 1)))
        status, message = self._bili_status(caller.user)
        if status != "ok":
            return {"ok": True, "state": status, "message": message, "folders": [], "folder": "",
                    "page": page, "more": False, "items": []}
        try:
            folders = self._bili_folders_for(caller.user, fresh=(fresh and page == 1))
        except FavError as error:
            return {"ok": True, "state": error.state, "message": error.message, "folders": [], "folder": "",
                    "page": page, "more": False, "items": []}
        if not folders:
            return {"ok": True, "state": "ready", "message": "", "folders": [], "folder": "",
                    "page": page, "more": False, "items": []}
        valid_ids = {f["id"] for f in folders}
        chosen = folder_id if folder_id in valid_ids else ""
        if not chosen:
            pref = self.store.load(caller.user)["settings"].get("bili_folder") or ""
            chosen = pref if pref in valid_ids else folders[0]["id"]
        key = (caller.user, chosen, page)
        now = self.monotonic()
        with self.lock:
            cached = self._bili_pages.get(key)
            err = self._bili_errors.get(key)
        cooldown = 0
        if cached is not None:
            age = now - cached[0]
            if fresh and age < FRESH_GAP_S:
                cooldown = max(1, int(FRESH_GAP_S - age))
                return {"ok": True, "state": "ready", "message": "", "folders": folders, "folder": chosen,
                        "page": page, "more": cached[2], "age": int(age), "cooldown": cooldown,
                        "items": [accountfeeds.media("bili_fav", e) for e in cached[1]]}
            if not fresh and age < TTL_BILI_S:
                return {"ok": True, "state": "ready", "message": "", "folders": folders, "folder": chosen,
                        "page": page, "more": cached[2], "age": int(age),
                        "items": [accountfeeds.media("bili_fav", e) for e in cached[1]]}
        if err is not None and not fresh and now - err[0] < err[3]:
            return {"ok": True, "state": err[1], "message": err[2], "folders": folders, "folder": chosen,
                    "page": page, "more": False, "items": []}
        try:
            data = self._bili_get_json(caller.user, "/x/v3/fav/resource/list", {
                "media_id": chosen, "pn": page, "ps": BILI_PAGE_N, "platform": "web",
            })
        except FavError as error:
            with self.lock:
                self._bili_errors[key] = (self.monotonic(), error.state, error.message, error.gap)
            return {"ok": True, "state": error.state, "message": error.message, "folders": folders, "folder": chosen,
                    "page": page, "more": False, "items": []}
        entries = sorted(bili_fav_items(data), key=lambda e: -(e.get("date") or 0))
        has_more = bool(data.get("has_more")) and bool(entries)
        with self.lock:
            self._bili_pages[key] = (self.monotonic(), entries, has_more)
            self._bili_errors.pop(key, None)
        return {"ok": True, "state": "ready", "message": "", "folders": folders, "folder": chosen,
                "page": page, "more": has_more, "items": [accountfeeds.media("bili_fav", e) for e in entries]}

    def bili_liked(self, caller, fresh: bool = False) -> dict:
        status, message = self._bili_status(caller.user)
        if status != "ok":
            return {"ok": True, "state": status, "message": message, "items": []}
        mid = self._owner_mid(caller.user)
        if not mid:
            return {"ok": True, "state": "login", "message": LOGIN_BILI, "items": []}
        now = self.monotonic()
        with self.lock:
            cached = self._bili_liked.get(caller.user)
            err = self._bili_liked_errors.get(caller.user)
        if cached is not None:
            age = now - cached[0]
            if fresh and age < FRESH_GAP_S:
                return {"ok": True, "state": "ready", "message": "", "age": int(age),
                        "cooldown": max(1, int(FRESH_GAP_S - age)),
                        "items": [accountfeeds.media("bili_liked", e) for e in cached[1]]}
            if not fresh and age < TTL_BILI_S:
                return {"ok": True, "state": "ready", "message": "", "age": int(age),
                        "items": [accountfeeds.media("bili_liked", e) for e in cached[1]]}
        if err is not None and not fresh and now - err[0] < err[3]:
            return {"ok": True, "state": err[1], "message": err[2], "items": []}
        accounts = self.relay.bili_accounts
        login = accounts.login_for(caller.user) if accounts is not None else None
        if login is None:
            return {"ok": True, "state": "login", "message": LOGIN_BILI, "items": []}
        try:
            answer, _ = accounts.fetch(f"{API}/x/space/like/video?{_query({'vmid': mid})}", login.header())
        except (OSError, ValueError) as error:
            self.relay.log(f"用户 {caller.user} 取 B 站赞过的视频失败：{type(error).__name__}")
            st, msg, gap = ("blocked", BLOCKED_HINT, BLOCKED_GAP_S) if blocked(error) else ("error", UNREACHABLE_BILI, ERROR_GAP_S)
            with self.lock:
                self._bili_liked_errors[caller.user] = (self.monotonic(), st, msg, gap)
            return {"ok": True, "state": st, "message": msg, "items": []}
        if not isinstance(answer, dict):
            with self.lock:
                self._bili_liked_errors[caller.user] = (self.monotonic(), "error", REFUSED_BILI, ERROR_GAP_S)
            return {"ok": True, "state": "error", "message": REFUSED_BILI, "items": []}
        code = answer.get("code")
        if code == -101:
            accounts.mark_invalid(caller.user)
            return {"ok": True, "state": "login", "message": INVALID_BILI, "items": []}
        if code == 53013:
            msg = "B 站隐私设置未开启「公开最近点赞的视频」，请在 B 站隐私设置开启后刷新"
            with self.lock:
                self._bili_liked_errors[caller.user] = (self.monotonic(), "error", msg, ERROR_GAP_S)
            return {"ok": True, "state": "error", "message": msg, "items": []}
        if code != 0:
            self.relay.log(f"用户 {caller.user} 取 B 站赞过的视频：code={code}")
            with self.lock:
                self._bili_liked_errors[caller.user] = (self.monotonic(), "error", REFUSED_BILI, ERROR_GAP_S)
            return {"ok": True, "state": "error", "message": REFUSED_BILI, "items": []}
        data = answer.get("data") if isinstance(answer.get("data"), dict) else {}
        entries = sorted(accountfeeds.bili_popular(data), key=lambda e: -(e.get("date") or 0))
        with self.lock:
            self._bili_liked[caller.user] = (self.monotonic(), entries)
            self._bili_liked_errors.pop(caller.user, None)
        return {"ok": True, "state": "ready", "message": "",
                "items": [accountfeeds.media("bili_liked", e) for e in entries]}

    # ---- YouTube 稍后再看 / 赞过的视频 ----

    def _youtube_feed(self, kind: str, start: int = 1, count: int = 0) -> list[dict]:
        from .bilibili import SourceError
        client = self.relay.clients.get("youtube")
        if client is None or not hasattr(client, "feed"):
            raise FavError("error", "YouTube 还没开启")
        with self._yt_lock:
            try:
                limit = count or YT_FAV_N
                videos = client.feed(kind, limit, start=start) if start > 1 else client.feed(kind, limit)
            except SourceError as error:
                reason = getattr(error, "reason", "")
                self.relay.log(f"取 YouTube 收藏 {kind} 失败：{reason or type(error).__name__}")
                if reason == "login":
                    self.relay._youtube_health = None
                    raise FavError("login", YT_LOGIN) from None
                if reason == "unsupported":
                    raise FavError("error", YT_OLD, BLOCKED_GAP_S) from None
                if reason == "slow":
                    raise FavError("error", YT_SLOW) from None
                raise FavError("error", YT_DOWN) from None
        return accountfeeds.youtube_entries(videos)

    def _run_yt(self, user: int, kind: str) -> None:
        key = (user, kind)
        try:
            entries = self._youtube_feed(kind, start=1, count=YT_FAV_N)
        except FavError as error:
            with self.lock:
                self._yt_errors[key] = (self.monotonic(), error.state, error.message, error.gap)
            return
        except Exception as error:  # noqa: BLE001
            self.relay.log(f"取用户 {user} 的 YouTube 收藏 {kind} 出错：{type(error).__name__}")
            with self.lock:
                self._yt_errors[key] = (self.monotonic(), "error", "取不到，看日志", ERROR_GAP_S)
            return
        finally:
            with self.lock:
                self._yt_busy.discard(key)
        now = self.monotonic()
        with self.lock:
            self._yt_cache[key] = (now, entries)
            self._yt_errors.pop(key, None)
            self._yt_pages.setdefault(user, {})[kind] = {
                "at": now, "pages": {}, "seen": {e["id"] for e in entries}, "raw": {},
            }

    def yt_list(self, caller, kind: str = "watchlater", page: int = 1, fresh: bool = False) -> dict:
        if kind not in YT_KINDS:
            return {"ok": False, "error": "请求格式不对"}
        page = max(1, int(page or 1))
        status, message = self._youtube_status(caller)
        if status != "ok":
            return {"ok": True, "state": status, "kind": kind, "page": page, "loading": False,
                    "more": False, "message": message, "items": []}
        key = (caller.user, kind)
        if page <= 1:
            now = self.monotonic()
            need_fetch = False
            cooldown = 0
            with self.lock:
                cached = self._yt_cache.get(key)
                err = self._yt_errors.get(key)
                busy = key in self._yt_busy
                if cached is not None:
                    age = now - cached[0]
                    if fresh and age < FRESH_GAP_S:
                        cooldown = max(1, int(FRESH_GAP_S - age))
                    elif fresh or age >= TTL_YT_S:
                        need_fetch = not busy
                elif err is not None and not fresh and now - err[0] < err[3]:
                    return {"ok": True, "state": err[1], "kind": kind, "page": 1, "loading": False,
                            "more": False, "message": err[2], "items": []}
                else:
                    need_fetch = not busy
                if need_fetch:
                    self._yt_busy.add(key)
                    busy = True
            if need_fetch:
                if self.background:
                    threading.Thread(target=self._run_yt, args=(caller.user, kind), daemon=True,
                                     name=f"fav-yt-{kind}").start()
                else:
                    self._run_yt(caller.user, kind)
                    busy = False
            with self.lock:
                cached = self._yt_cache.get(key)
                err = self._yt_errors.get(key)
            if cached is not None:
                items = sorted(cached[1], key=lambda e: -(e.get("date") or 0))
                age = int(self.monotonic() - cached[0])
                ans = {
                    "ok": True, "state": "ready", "kind": kind, "page": 1,
                    "loading": busy, "age": age, "more": bool(items) and YT_PAGE_MAX > 1,
                    "message": "", "items": [accountfeeds.media(f"yt_{kind}", e) for e in items],
                }
                if cooldown:
                    ans["cooldown"] = cooldown
                return ans
            if busy:
                return {"ok": True, "state": "loading", "kind": kind, "page": 1, "loading": True,
                        "more": False, "message": "", "items": []}
            if err is not None:
                return {"ok": True, "state": err[1], "kind": kind, "page": 1, "loading": False,
                        "more": False, "message": err[2], "items": []}
            return {"ok": True, "state": "ready", "kind": kind, "page": 1, "loading": False,
                    "more": False, "message": "", "items": []}

        # page >= 2
        with self.lock:
            book = (self._yt_pages.get(caller.user) or {}).get(kind)
            if book is None and page == 2:
                cached = self._yt_cache.get(key)
                if cached is not None:
                    book = self._yt_pages.setdefault(caller.user, {})[kind] = {
                        "at": cached[0], "pages": {}, "seen": {e["id"] for e in cached[1]}, "raw": {},
                    }
            found = book["pages"].get(page) if book is not None else None
        if book is None or page > YT_PAGE_MAX or (found is None and page > 2 and page - 1 not in book["pages"]):
            return {"ok": True, "state": "ready", "kind": kind, "page": page, "loading": False,
                    "more": False, "message": "", "items": []}
        if found is None:
            try:
                items = self._youtube_feed(kind, start=YT_FAV_N + (page - 2) * YT_FAV_MORE_N + 1, count=YT_FAV_MORE_N)
            except FavError as error:
                return {"ok": True, "state": error.state, "kind": kind, "page": page, "loading": False,
                        "more": False, "message": error.message, "items": []}
            with self.lock:
                found = [e for e in items if e["id"] not in book["seen"]]
                book["seen"].update(e["id"] for e in items)
                book["pages"][page] = found
                book.setdefault("raw", {})[page] = bool(found)
        with self.lock:
            raw = book.get("raw", {}).get(page, True)
        found_sorted = sorted(found, key=lambda e: -(e.get("date") or 0))
        return {
            "ok": True, "state": "ready", "kind": kind, "page": page, "loading": False,
            "more": bool(raw) and page < YT_PAGE_MAX, "message": "",
            "items": [accountfeeds.media(f"yt_{kind}", e) for e in found_sorted],
        }

    # ---- 删除用户 ----

    def forget(self, user: int) -> None:
        with self.lock:
            self._bili_folders.pop(user, None)
            for k in [k for k in self._bili_pages if k[0] == user]:
                self._bili_pages.pop(k, None)
            for k in [k for k in self._bili_errors if k[0] == user]:
                self._bili_errors.pop(k, None)
            self._bili_liked.pop(user, None)
            self._bili_liked_errors.pop(user, None)
            for k in [k for k in self._yt_cache if k[0] == user]:
                self._yt_cache.pop(k, None)
            for k in [k for k in self._yt_errors if k[0] == user]:
                self._yt_errors.pop(k, None)
            self._yt_pages.pop(user, None)
        self.store.delete(user)


# ---------------------------------------------------------------- web.py 转过来的请求

def attach(relay) -> "Favorites | None":
    if relay.selfhost is None or relay.accounts is None:
        return None
    return Favorites(relay, Path(relay.accounts.path).parent / "favorites", clock=relay.clock)


def caller_of(handler, relay):
    if getattr(relay, "favorites", None) is None:
        return None
    caller = handler._caller()
    if caller is None or caller.guest or caller.user is None:
        return None
    return caller


def get(handler, relay, path: str) -> bool:
    if path not in (PREFIX, PREFIX + "/bilibili", PREFIX + "/bilibili/liked", PREFIX + "/youtube"):
        return False
    caller = caller_of(handler, relay)
    if caller is None:
        handler._not_found()
        return True
    favs = relay.favorites
    query = handler._query()
    if path == PREFIX:
        handler._json(favs.local_list(caller))
    elif path == PREFIX + "/bilibili":
        n = query.get("page") or "1"
        page = int(n) if n.isdigit() and len(n) < 4 else 1
        handler._json(favs.bili_list(caller, folder_id=query.get("folder") or "", page=page,
                                     fresh=query.get("fresh") == "1"))
    elif path == PREFIX + "/bilibili/liked":
        handler._json(favs.bili_liked(caller, fresh=query.get("fresh") == "1"))
    else:
        n = query.get("page") or "1"
        page = int(n) if n.isdigit() and len(n) < 4 else 1
        handler._json(favs.yt_list(caller, kind=query.get("kind") or "watchlater", page=page,
                                   fresh=query.get("fresh") == "1"))
    return True


def post(handler, relay, path: str) -> bool:
    if path not in (PREFIX + "/toggle", PREFIX + "/settings"):
        return False
    body = accountfeeds.read_body(handler)
    caller = caller_of(handler, relay)
    if caller is None:
        handler._not_found()
        return True
    if body is None:
        handler._json({"ok": False, "error": "请求格式不对"}, 400)
        return True
    if path == PREFIX + "/toggle":
        handler._json(relay.favorites.toggle(caller, body))
    else:
        handler._json(relay.favorites.set_settings(caller, body))
    return True
