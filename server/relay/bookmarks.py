"""跨平台时间轴书签与观影笔记。

只在自建 / 电脑客户端提供；云端、访客和未登录请求一律 404。数据按用户存在数据目录的
bookmarks/<用户 id>.json（目录 0700、文件 0600，原子写入）。

    GET  /api/bookmarks[?key=<media_key>]
         不带 key：全部书签（按 created_at 倒序）
         带 key：该视频的书签（按 position 升序，用于进度条打点）
    POST /api/bookmarks/add     {"key", "site", "title", "note"?, "position", "duration"?, "art"?, "play"?}
    POST /api/bookmarks/delete  {"id": "bm_..."}
"""

from __future__ import annotations

import json
import math
import os
import re
import secrets
import threading
import time
import urllib.parse
from pathlib import Path

PREFIX = "/api/bookmarks"
MAX_BOOKMARKS = 500
MAX_TITLE_LEN = 120
MAX_NOTE_LEN = 200
MAX_KEY_LEN = 200
MAX_URL_LEN = 500
MAX_BODY_BYTES = 32 * 1024
MAX_DICT_KEYS = 16
MAX_DICT_BYTES = 2048
MAX_DICT_STR_LEN = 500

ALLOWED_SITES = frozenset({
    "library", "bilibili", "youtube", "qq", "youku", "iqiyi", "mgtv", "web", "cast",
})

_BOOKMARK_ID_RE = re.compile(r"^bm_[0-9a-f]{8}$")
_SAFE_KEY_RE = re.compile(r"^[A-Za-z0-9:_./=%?-]{1,200}$")
_DICT_KEY_RE = re.compile(r"^[A-Za-z0-9_]{1,32}$")
_CTRL_RE = re.compile(r"[\x00-\x1f\x7f]")
_NOTE_CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_URL_DICT_KEYS = frozenset({"url", "art", "cover", "face"})


# ---------------------------------------------------------------- 校验与规范化

def _clean_line(value, limit: int) -> str:
    text = _CTRL_RE.sub(" ", str(value or ""))
    text = " ".join(text.split())
    return text[:limit]


def _clean_title(value) -> tuple[str | None, str]:
    if not isinstance(value, str):
        return None, "书签标题格式不对"
    title = " ".join(_CTRL_RE.sub(" ", value).split())
    if not title:
        return None, "书签标题不能为空"
    if len(title) > MAX_TITLE_LEN:
        return None, f"书签标题不能超过 {MAX_TITLE_LEN} 个字"
    return title, ""


def _clean_note(value) -> tuple[str | None, str]:
    if value is None:
        return "", ""
    if not isinstance(value, str):
        return None, "书签备注格式不对"
    note = _NOTE_CTRL_RE.sub("", value).strip()
    if len(note) > MAX_NOTE_LEN:
        return None, f"书签备注不能超过 {MAX_NOTE_LEN} 个字"
    return note, ""


def _clean_position(value) -> tuple[float | None, str]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None, "时间点格式不对"
    num = float(value)
    if not math.isfinite(num) or num < 0:
        return None, "时间点格式不对"
    return round(num, 1), ""


def _clean_duration(value) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 0.0
    num = float(value)
    if not math.isfinite(num) or num < 0:
        return 0.0
    return round(num, 1)


def _safe_url(value, limit: int = MAX_URL_LEN) -> str:
    if not isinstance(value, str):
        return ""
    raw = value.strip()
    if not raw or len(raw) > limit or _CTRL_RE.search(raw):
        return ""
    if any(ch.isspace() for ch in raw):
        return ""
    low = raw.lower()
    if low.startswith(("http://", "https://")):
        parts = urllib.parse.urlsplit(raw)
        if parts.scheme not in ("http", "https") or not parts.netloc:
            return ""
        return raw
    if raw.startswith("api/") and not raw.startswith("//") and "\\" not in raw:
        path_part = raw.split("?", 1)[0]
        if ":" in path_part or ".." in path_part.split("/"):
            return ""
        return raw
    return ""


def _sanitize_small_dict(raw) -> dict:
    if not isinstance(raw, dict):
        return {}
    out: dict = {}
    for k, v in raw.items():
        if len(out) >= MAX_DICT_KEYS:
            break
        if not isinstance(k, str) or not _DICT_KEY_RE.match(k):
            continue
        if v is None or isinstance(v, bool):
            out[k] = v
        elif isinstance(v, int):
            if abs(v) <= 10**15:
                out[k] = v
        elif isinstance(v, float):
            if math.isfinite(v) and abs(v) <= 10**15:
                out[k] = v
        elif isinstance(v, str):
            if k in _URL_DICT_KEYS:
                safe = _safe_url(v, MAX_URL_LEN)
                if safe:
                    out[k] = safe
            else:
                out[k] = _clean_line(v, MAX_DICT_STR_LEN)
    try:
        if len(json.dumps(out, ensure_ascii=False, separators=(",", ":")).encode("utf-8")) > MAX_DICT_BYTES:
            return {}
    except (TypeError, ValueError):
        return {}
    return out


def _valid_key(key) -> str:
    if not isinstance(key, str):
        return ""
    if _CTRL_RE.search(key):
        return ""
    cleaned = key.strip()
    if not cleaned or len(cleaned) > MAX_KEY_LEN or not _SAFE_KEY_RE.match(cleaned):
        return ""
    return cleaned


def _new_bookmark_id(existing_ids: set[str]) -> str:
    while True:
        bid = f"bm_{secrets.token_hex(4)}"
        if bid not in existing_ids:
            return bid


def _public_bookmark(bm: dict) -> dict:
    return {
        "id": bm["id"],
        "key": bm["key"],
        "site": bm["site"],
        "title": bm["title"],
        "note": bm.get("note") or "",
        "position": round(float(bm.get("position") or 0.0), 1),
        "duration": round(float(bm.get("duration") or 0.0), 1),
        "art": bm.get("art") or "",
        "play": dict(bm["play"]) if isinstance(bm.get("play"), dict) else {},
        "created_at": int(bm.get("created_at") or 0),
    }


def _sorted_for_key(items: list[dict], key: str) -> list[dict]:
    matched = [it for it in items if it.get("key") == key]
    matched.sort(key=lambda it: (float(it.get("position") or 0.0), int(it.get("created_at") or 0), it["id"]))
    return [_public_bookmark(it) for it in matched]


# ---------------------------------------------------------------- 存储（bookmarks/<用户 id>.json）

class Store:
    """bookmarks/<用户 id>.json：{"user", "items": [...]}。目录 0700、文件 0600。"""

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
            raw_items = data.get("items") if isinstance(data.get("items"), list) else []
            cleaned = []
            for it in raw_items:
                if not isinstance(it, dict):
                    continue
                bid = str(it.get("id") or "")
                if not _BOOKMARK_ID_RE.match(bid):
                    continue
                key = _valid_key(it.get("key"))
                if not key:
                    continue
                site = str(it.get("site") or "").strip().lower()
                if site not in ALLOWED_SITES:
                    continue
                pos, _ = _clean_position(it.get("position"))
                if pos is None:
                    continue
                title = _clean_line(it.get("title") or "", MAX_TITLE_LEN)
                if not title:
                    continue
                note = _NOTE_CTRL_RE.sub("", str(it.get("note") or "")).strip()[:MAX_NOTE_LEN]
                cleaned.append({
                    "id": bid,
                    "key": key,
                    "site": site,
                    "title": title,
                    "note": note,
                    "position": pos,
                    "duration": _clean_duration(it.get("duration")),
                    "art": _safe_url(it.get("art") or ""),
                    "play": _sanitize_small_dict(it.get("play")),
                    "created_at": int(it.get("created_at") or 0),
                })
            return {"user": int(user), "items": cleaned}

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

class Bookmarks:
    def __init__(self, relay, root: Path, clock=time.time):
        self.relay = relay
        self.store = Store(root)
        self.clock = clock

    def list_bookmarks(self, caller, key: str = "") -> dict:
        data = self.store.load(caller.user)
        items = data["items"]
        if key:
            cleaned = _valid_key(key)
            if not cleaned:
                return {"ok": False, "error": "条目 key 不合法"}
            return {"ok": True, "items": _sorted_for_key(items, cleaned)}
        ordered = [
            it for _, it in sorted(
                enumerate(items),
                key=lambda pair: (-(int(pair[1].get("created_at") or 0)), -pair[0]),
            )
        ]
        return {"ok": True, "items": [_public_bookmark(it) for it in ordered]}

    def add(self, caller, body: dict) -> dict:
        key = _valid_key(body.get("key"))
        if not key:
            return {"ok": False, "error": "条目 key 不合法"}
        site = str(body.get("site") or "").strip().lower()
        if site not in ALLOWED_SITES:
            return {"ok": False, "error": "不支持的视频来源"}
        title, err = _clean_title(body.get("title"))
        if title is None:
            return {"ok": False, "error": err}
        note, err = _clean_note(body.get("note"))
        if note is None:
            return {"ok": False, "error": err}
        position, err = _clean_position(body.get("position"))
        if position is None:
            return {"ok": False, "error": err}
        duration = _clean_duration(body.get("duration"))
        art = _safe_url(body.get("art") or "")
        play = _sanitize_small_dict(body.get("play"))
        now = int(self.clock())
        outcome: dict = {}

        def change(data: dict) -> None:
            if len(data["items"]) >= MAX_BOOKMARKS:
                outcome["error"] = f"最多只能保存 {MAX_BOOKMARKS} 条书签"
                return
            existing = {it["id"] for it in data["items"]}
            bm = {
                "id": _new_bookmark_id(existing),
                "key": key,
                "site": site,
                "title": title,
                "note": note,
                "position": position,
                "duration": duration,
                "art": art,
                "play": play,
                "created_at": now,
            }
            data["items"].append(bm)
            outcome["bookmark"] = _public_bookmark(bm)
            outcome["items"] = _sorted_for_key(data["items"], key)

        self.store.update(caller.user, change)
        if "error" in outcome:
            return {"ok": False, "error": outcome["error"]}
        return {"ok": True, "bookmark": outcome["bookmark"], "items": outcome["items"]}

    def delete(self, caller, body: dict) -> dict:
        bid = body.get("id")
        if not isinstance(bid, str) or not _BOOKMARK_ID_RE.match(bid):
            return {"ok": False, "error": "书签编号不对"}
        outcome: dict = {}

        def change(data: dict) -> None:
            idx = next((i for i, it in enumerate(data["items"]) if it["id"] == bid), -1)
            if idx < 0:
                outcome["error"] = "书签不存在"
                return
            data["items"].pop(idx)

        self.store.update(caller.user, change)
        if "error" in outcome:
            return {"ok": False, "error": outcome["error"]}
        return {"ok": True}

    def forget(self, user: int) -> None:
        self.store.delete(user)


# ---------------------------------------------------------------- web.py 转过来的请求

def _read_body(handler, limit: int = MAX_BODY_BYTES) -> dict | None:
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
    except (OSError, ValueError):
        return None
    return body if isinstance(body, dict) else None


def attach(relay) -> "Bookmarks | None":
    if relay.selfhost is None or relay.accounts is None:
        return None
    return Bookmarks(relay, Path(relay.accounts.path).parent / "bookmarks", clock=relay.clock)


def caller_of(handler, relay):
    if getattr(relay, "bookmarks", None) is None:
        return None
    caller = handler._caller()
    if caller is None or caller.guest or caller.user is None:
        return None
    return caller


def get(handler, relay, path: str) -> bool:
    if path != PREFIX:
        return False
    caller = caller_of(handler, relay)
    if caller is None:
        handler._not_found()
        return True
    query = handler._query()
    key = query.get("key") or ""
    handler._json(relay.bookmarks.list_bookmarks(caller, key=key))
    return True


_POST_ACTIONS = {
    PREFIX + "/add": "add",
    PREFIX + "/delete": "delete",
}


def post(handler, relay, path: str) -> bool:
    action = _POST_ACTIONS.get(path)
    if action is None:
        return False
    body = _read_body(handler)
    caller = caller_of(handler, relay)
    if caller is None:
        handler._not_found()
        return True
    if body is None:
        handler._json({"ok": False, "error": "请求格式不对"}, 400)
        return True
    handler._json(getattr(relay.bookmarks, action)(caller, body))
    return True
