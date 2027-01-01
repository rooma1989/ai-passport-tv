"""自定义播放列表（跨平台）。

只在自建 / 电脑客户端提供；云端、访客和未登录请求一律 404。数据按用户存在数据目录的
playlists/<用户 id>.json（目录 0700、文件 0600，原子写入）。

    GET  /api/playlists              全部播放列表（按 updated_at 倒序）
    GET  /api/playlists/shared       全部家庭共享播放列表（自动剔除任意成员保险箱隐藏条目）
    GET  /api/playlists/export       ?id=pl_...&format=json|m3u 导出播放列表
    POST /api/playlists/create       {"name": "...", "desc"?: "...", "shared"?: bool}
    POST /api/playlists/update       {"id": "pl_...", "name"?: "...", "desc"?: "...", "shared"?: bool}
    POST /api/playlists/delete       {"id": "pl_..."}
    POST /api/playlists/add          {"id": "pl_...", "item": {...}}
    POST /api/playlists/remove       {"id": "pl_...", "key": "..."}
    POST /api/playlists/reorder      {"id": "pl_...", "keys": ["..."]}
    POST /api/playlists/import       {"format"?: "json"|"m3u"|"auto", "content": "...", "name"?: "...", "desc"?: "..."}
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import secrets
import threading
import time
import urllib.parse
from pathlib import Path

from . import kids as kids_mod, vault as vault_mod

PREFIX = "/api/playlists"
MAX_PLAYLISTS = 50
MAX_ITEMS = 200
MAX_NAME_LEN = 60
MAX_DESC_LEN = 200
MAX_TITLE_LEN = 120
MAX_SUBTITLE_LEN = 80
MAX_KEY_LEN = 200
MAX_URL_LEN = 500
MAX_BODY_BYTES = 128 * 1024
MAX_DICT_KEYS = 16
MAX_DICT_BYTES = 2048
MAX_DICT_STR_LEN = 500

ALLOWED_SITES = frozenset({
    "library", "bilibili", "youtube", "qq", "youku", "iqiyi", "mgtv", "web", "cast",
})
ALLOWED_RATIOS = frozenset({"wide", "poster", "square", ""})

_PLAYLIST_ID_RE = re.compile(r"^pl_[0-9a-f]{8}$")
_USER_FILE_RE = re.compile(r"^[0-9]+$")
_SAFE_KEY_RE = re.compile(r"^[A-Za-z0-9:_./=%?-]{1,200}$")
_DICT_KEY_RE = re.compile(r"^[A-Za-z0-9_]{1,32}$")
_CTRL_RE = re.compile(r"[\x00-\x1f\x7f]")
_DESC_CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_URL_DICT_KEYS = frozenset({"url", "art", "cover", "face"})
_DEFAULT_OWNER_NAME = "家庭成员"


def _sha256_hex(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _all_vault_hidden_hashes(relay) -> set[str]:
    """读取全部隐私保险箱文件中的隐藏条目展开 SHA-256 哈希（含未解锁保险箱）。

    不解锁任何保险箱，也不暴露明文 key、标题或所属成员。
    """
    vault = getattr(relay, "vault", None)
    if vault is None:
        return set()
    all_fn = getattr(vault, "all_hidden_hashes", None)
    if callable(all_fn):
        try:
            got = all_fn()
            if isinstance(got, set):
                return got
            return {str(h) for h in (got or ()) if isinstance(h, str)}
        except Exception:  # noqa: BLE001
            pass
    vault_dir = getattr(vault, "root", None)
    if vault_dir is None:
        return set()
    vault_path = Path(vault_dir)
    if not vault_path.is_dir():
        return set()
    out: set[str] = set()
    try:
        entries = list(vault_path.glob("*.json"))
    except OSError:
        return out
    for fpath in entries:
        if fpath.name.startswith("."):
            continue
        try:
            if not fpath.is_file():
                continue
            raw = json.loads(fpath.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(raw, dict):
            continue
        raw_items = raw.get("items")
        if not isinstance(raw_items, list):
            continue
        for it in raw_items:
            if not isinstance(it, dict):
                continue
            out.update(vault_mod.expand_item_hashes(it.get("key") or "", it.get("title") or ""))
    return out


def _owner_names(relay) -> dict[str, str]:
    accounts = getattr(relay, "accounts", None)
    if accounts is None:
        return {}
    users_fn = getattr(accounts, "users", None)
    if not callable(users_fn):
        return {}
    try:
        rows = users_fn() or []
    except Exception:  # noqa: BLE001
        return {}
    names: dict[str, str] = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        uid = row.get("id")
        if uid is None or isinstance(uid, bool):
            continue
        name = _clean_line(row.get("name") or "", MAX_NAME_LEN)
        if name:
            names[str(uid)] = name
    return names


def _caller_uid(relay, caller) -> str:
    if caller is not None and caller.user is not None:
        return str(caller.user)
    return "default"


def _caller_hidden_hashes(handler, relay, caller) -> set[str]:
    vault = getattr(relay, "vault", None)
    if vault is None or caller is None:
        return set()
    all_fn = getattr(vault, "all_hidden_hashes", None)
    if callable(all_fn):
        uid = _caller_uid(relay, caller)
        sid = handler._session_id() if hasattr(handler, "_session_id") else ""
        try:
            got = all_fn(exclude_unlocked_for=(uid, sid))
            if isinstance(got, set):
                return got
            return {str(h) for h in (got or ()) if isinstance(h, str)}
        except Exception:  # noqa: BLE001
            return set()
    return _all_vault_hidden_hashes(relay)


def _caller_kids_context(relay, caller) -> tuple[set[str] | None, dict | None]:
    kids_store = getattr(relay, "kids", None)
    if kids_store is None or caller is None:
        return None, None
    uid = _caller_uid(relay, caller)
    try:
        kr = kids_store.restriction(uid)
    except Exception:  # noqa: BLE001
        return None, None
    if not kr.get("enabled"):
        return None, None
    libtags = getattr(relay, "libtags", None)
    utags = libtags.user_map(uid) if libtags is not None else None
    return kr.get("allowed_tags") if kr.get("allowed_tags") is not None else set(), utags


def _is_playlist_item_hidden(library, hidden_set: set[str], it: dict) -> bool:
    if not hidden_set:
        return False
    key = str(it.get("key") or "").strip()
    if key and vault_mod.is_library_item_hidden(library, hidden_set, key):
        return True
    it_title = str(it.get("title") or "").strip()
    if it_title and vault_mod.is_library_item_hidden(None, hidden_set, {"title": it_title}):
        return True
    play_obj = it.get("play") if isinstance(it.get("play"), dict) else {}
    play_id = str(play_obj.get("id") or "").strip()
    if play_id and vault_mod.is_library_item_hidden(library, hidden_set, play_id):
        return True
    open_obj = it.get("open") if isinstance(it.get("open"), dict) else {}
    for ofield in ("item", "show"):
        oval = str(open_obj.get(ofield) or "").strip()
        if oval:
            cand = f"show:{oval}" if ofield == "show" else oval
            if vault_mod.is_library_item_hidden(library, hidden_set, cand):
                return True
    url_val = str(it.get("url") or play_obj.get("url") or "").strip()
    if url_val and vault_mod.is_library_item_hidden(None, hidden_set, url_val):
        return True
    return False


def _is_playlist_item_kids_allowed(
    library,
    it: dict,
    kids_tags: set[str] | None,
    user_tags: dict | None,
) -> bool:
    if kids_tags is None:
        return True
    site = str(it.get("site") or "").strip().lower()
    play_obj = it.get("play") if isinstance(it.get("play"), dict) else {}
    pkind = str(play_obj.get("kind") or "").strip().lower()
    if site in ("qq", "youku", "iqiyi", "mgtv", "web", "cast") or pkind in ("cast", "cnplat"):
        return False
    open_obj = it.get("open") if isinstance(it.get("open"), dict) else {}
    if site == "library" or pkind == "library":
        item_fn = getattr(library, "item", None) if library is not None else None
        for raw_cand in (play_obj.get("id"), open_obj.get("item"), it.get("key")):
            cand = vault_mod._strip_key_prefix(str(raw_cand or "").strip())
            if not cand:
                continue
            if callable(item_fn):
                try:
                    found = item_fn(cand)
                except Exception:  # noqa: BLE001
                    found = None
                if isinstance(found, dict):
                    probe = found
                    if not found.get("category") and callable(getattr(library, "_infer_category", None)):
                        folder = str(found.get("folder") or str(found.get("path") or "").rpartition("/")[0])
                        if library._infer_category(str(found.get("kind") or ""), None, folder) == "anime":
                            probe = dict(found, category="anime")
                    return kids_mod.kids_allows_item(library, probe, kids_tags, user_tags=user_tags)
            base_id = cand.partition("-")[0]
            if re.fullmatch(r"[0-9a-f]{12}", base_id):
                show_probe = {
                    "id": base_id,
                    "show_id": base_id,
                    "kind": "show",
                    "title": str(it.get("title") or ""),
                }
                return kids_mod.kids_allows_item(library, show_probe, kids_tags, user_tags=user_tags)
    return kids_mod.kids_allows_item(library, it, kids_tags, user_tags=user_tags)


def _filter_playlist_items(
    library,
    raw_items: list,
    *,
    hidden_hashes: set[str] | None = None,
    kids_tags: set[str] | None = None,
    user_tags: dict | None = None,
) -> list[dict]:
    hidden_set = {
        str(h).strip().lower()
        for h in (hidden_hashes or ())
        if isinstance(h, str) and h.strip()
    }
    if not hidden_set and kids_tags is None:
        return [it for it in raw_items if isinstance(it, dict) and str(it.get("key") or "").strip()]
    safe_items: list[dict] = []
    for it in raw_items:
        if not isinstance(it, dict):
            continue
        key = str(it.get("key") or "").strip()
        if not key:
            continue
        if _is_playlist_item_hidden(library, hidden_set, it):
            continue
        if not _is_playlist_item_kids_allowed(library, it, kids_tags, user_tags):
            continue
        safe_items.append(it)
    return safe_items


# ---------------------------------------------------------------- 校验与规范化

def _clean_line(value, limit: int) -> str:
    text = _CTRL_RE.sub(" ", str(value or ""))
    text = " ".join(text.split())
    return text[:limit]


def _clean_name(value) -> tuple[str | None, str]:
    if not isinstance(value, str):
        return None, "播放列表名称格式不对"
    name = " ".join(_CTRL_RE.sub(" ", value).split())
    if not name:
        return None, "播放列表名称不能为空"
    if len(name) > MAX_NAME_LEN:
        return None, f"播放列表名称不能超过 {MAX_NAME_LEN} 个字"
    return name, ""


def _clean_desc(value) -> tuple[str | None, str]:
    if not isinstance(value, str):
        return None, "播放列表简介格式不对"
    desc = _DESC_CTRL_RE.sub("", value).strip()
    if len(desc) > MAX_DESC_LEN:
        return None, f"播放列表简介不能超过 {MAX_DESC_LEN} 个字"
    return desc, ""


def _clean_duration(value) -> int:
    if isinstance(value, int) and not isinstance(value, bool) and value > 0:
        return value
    if isinstance(value, float) and math.isfinite(value) and value > 0:
        return int(value)
    return 0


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


def _normalize_item(raw, now: float) -> tuple[dict | None, str]:
    if not isinstance(raw, dict):
        return None, "条目格式不对"
    play_raw = raw.get("play") if isinstance(raw.get("play"), dict) else {}
    open_raw = raw.get("open") if isinstance(raw.get("open"), dict) else {}

    site = str(raw.get("site") or raw.get("source") or play_raw.get("site") or "").strip().lower()
    if not site:
        pkind = str(play_raw.get("kind") or "").strip().lower()
        if pkind in ALLOWED_SITES:
            site = pkind
    if site not in ALLOWED_SITES:
        return None, "不支持的视频来源"

    safe_url = _safe_url(raw.get("url") or "")

    raw_key = raw.get("key")
    if raw_key is not None and raw_key != "":
        key = _valid_key(raw_key)
        if not key:
            return None, "条目 key 不合法"
    else:
        vid = str(raw.get("id") or raw.get("vid") or play_raw.get("id") or "").strip()
        if vid:
            candidate = f"{site}:{vid}"
            if _SAFE_KEY_RE.match(candidate) and not _CTRL_RE.search(candidate):
                key = candidate
            else:
                digest = hashlib.sha256(f"{site}:{vid}".encode("utf-8")).hexdigest()[:16]
                key = f"{site}:{digest}"
        elif safe_url:
            digest = hashlib.sha256(safe_url.encode("utf-8")).hexdigest()[:16]
            key = f"{site}:{digest}"
        else:
            return None, "缺少条目 key"

    art_raw = raw.get("art")
    art_ratio = ""
    if isinstance(art_raw, dict):
        art_ratio = str(art_raw.get("ratio") or "").strip().lower()
        art_url = _safe_url(art_raw.get("url") or "")
    else:
        art_url = _safe_url(art_raw or "")

    ratio = str(raw.get("ratio") or art_ratio or "").strip().lower()
    if ratio not in ALLOWED_RATIOS:
        ratio = ""

    title = _clean_line(raw.get("title") or play_raw.get("title") or "", MAX_TITLE_LEN)
    if not title:
        return None, "缺少视频标题"
    subtitle = _clean_line(raw.get("subtitle") or raw.get("author") or "", MAX_SUBTITLE_LEN)

    item = {
        "key": key,
        "site": site,
        "title": title,
        "subtitle": subtitle,
        "art": art_url,
        "ratio": ratio,
        "duration": _clean_duration(raw.get("duration")),
        "play": _sanitize_small_dict(play_raw),
        "open": _sanitize_small_dict(open_raw),
        "url": safe_url,
        "added_at": int(now),
    }
    return item, ""


def _public_playlist(pl: dict) -> dict:
    items = pl.get("items") if isinstance(pl.get("items"), list) else []
    covers: list[str] = []
    for it in items:
        art = it.get("art") or ""
        if art and art not in covers:
            covers.append(art)
            if len(covers) >= 4:
                break
    return {
        "id": pl["id"],
        "name": pl["name"],
        "desc": pl.get("desc") or "",
        "shared": bool(pl.get("shared", False)),
        "count": len(items),
        "covers": covers,
        "created_at": int(pl.get("created_at") or 0),
        "updated_at": int(pl.get("updated_at") or 0),
        "items": [dict(it) for it in items],
    }


def _new_playlist_id(existing_ids: set[str]) -> str:
    while True:
        pid = f"pl_{secrets.token_hex(4)}"
        if pid not in existing_ids:
            return pid


def _http_url(value) -> str:
    safe = _safe_url(value)
    if safe and safe.lower().startswith(("http://", "https://")):
        return safe
    return ""


def export_json_payload(pl: dict, now: float | None = None) -> dict:
    ts = int(time.time() if now is None else now)
    items = pl.get("items") if isinstance(pl.get("items"), list) else []
    return {
        "format": "rootv-playlist",
        "version": 1,
        "exported_at": ts,
        "name": pl["name"],
        "desc": pl.get("desc", ""),
        "items": [dict(it) for it in items if isinstance(it, dict)],
    }


def export_m3u_text(pl: dict) -> str:
    clean_name = _clean_line(pl.get("name") or "", MAX_NAME_LEN)
    lines = ["#EXTM3U", f"#PLAYLIST:{clean_name}"]
    items = pl.get("items") if isinstance(pl.get("items"), list) else []
    for item in items:
        if not isinstance(item, dict):
            continue
        url = _http_url(item.get("url"))
        if not url and isinstance(item.get("play"), dict):
            url = _http_url(item["play"].get("url"))
        if not url:
            continue
        dur = _clean_duration(item.get("duration"))
        ext_dur = dur if dur > 0 else -1
        title = _clean_line(item.get("title") or url, MAX_TITLE_LEN)
        lines.append(f"#EXTINF:{ext_dur},{title}")
        lines.append(url)
    return "\n".join(lines) + "\n"


_EXTINF_DUR_RE = re.compile(r"^\s*(-?\d+(?:\.\d+)?)")


def _parse_m3u(text: str) -> tuple[str, list[dict], int]:
    name = ""
    items: list[dict] = []
    skipped = 0
    pending_dur = 0
    pending_title = ""
    has_extinf = False
    raw_text = text.lstrip("\ufeff")
    for raw_line in re.split(r"\r\n|\n|\r", raw_text):
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith("#"):
            upper = line.upper()
            if upper.startswith("#PLAYLIST:"):
                val = _clean_line(line.split(":", 1)[1], MAX_NAME_LEN)
                if val and not name:
                    name = val
            elif upper.startswith("#EXTINF:"):
                rest = line.split(":", 1)[1]
                meta, _sep, raw_title = rest.partition(",")
                m = _EXTINF_DUR_RE.match(meta)
                if m:
                    try:
                        parsed_dur = float(m.group(1))
                        pending_dur = int(parsed_dur) if math.isfinite(parsed_dur) and parsed_dur > 0 else 0
                    except ValueError:
                        pending_dur = 0
                else:
                    pending_dur = 0
                pending_title = _clean_line(raw_title, MAX_TITLE_LEN)
                has_extinf = True
            continue

        url = _http_url(line)
        dur = pending_dur if has_extinf else 0
        title = pending_title if has_extinf else ""
        pending_dur = 0
        pending_title = ""
        has_extinf = False
        if not url:
            skipped += 1
            continue
        if len(items) >= MAX_ITEMS:
            skipped += 1
            continue
        digest = hashlib.sha256(url.encode("utf-8")).hexdigest()[:16]
        if not title:
            parts = urllib.parse.urlsplit(url)
            fallback = parts.path.rsplit("/", 1)[-1] or parts.netloc or url
            title = _clean_line(fallback, MAX_TITLE_LEN)
        items.append({
            "key": f"web:{digest}",
            "site": "web",
            "id": digest,
            "title": title,
            "subtitle": "",
            "duration": dur,
            "url": url,
            "play": {"kind": "cast", "url": url},
        })
    return name, items, skipped


def parse_m3u_items(text: str) -> tuple[str, list[dict]]:
    name, items, _skipped = _parse_m3u(text)
    return name, items


# ---------------------------------------------------------------- 存储（playlists/<用户 id>.json）

class Store:
    """playlists/<用户 id>.json：{"user", "playlists": [...]}。目录 0700、文件 0600。"""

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
            raw_lists = data.get("playlists") if isinstance(data.get("playlists"), list) else []
            cleaned = []
            for pl in raw_lists:
                if not isinstance(pl, dict):
                    continue
                pid = str(pl.get("id") or "")
                if not _PLAYLIST_ID_RE.match(pid):
                    continue
                items = pl.get("items") if isinstance(pl.get("items"), list) else []
                cleaned.append({
                    "id": pid,
                    "name": _clean_line(pl.get("name") or "", MAX_NAME_LEN) or pid,
                    "desc": _DESC_CTRL_RE.sub("", str(pl.get("desc") or "")).strip()[:MAX_DESC_LEN],
                    "shared": bool(pl.get("shared", False)),
                    "created_at": int(pl.get("created_at") or 0),
                    "updated_at": int(pl.get("updated_at") or 0),
                    "items": [it for it in items if isinstance(it, dict) and it.get("key")],
                })
            return {"user": int(user), "playlists": cleaned}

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

class Playlists:
    def __init__(self, relay, root: Path, clock=time.time):
        self.relay = relay
        self.store = Store(root)
        self.clock = clock

    @property
    def dir(self) -> Path:
        return self.store.root

    def _find(self, data: dict, pid) -> dict | None:
        if not isinstance(pid, str) or not _PLAYLIST_ID_RE.match(pid):
            return None
        return next((pl for pl in data["playlists"] if pl["id"] == pid), None)

    def list_all(
        self,
        caller,
        *,
        hidden_hashes: set[str] | None = None,
        kids_tags: set[str] | None = None,
        user_tags: dict | None = None,
    ) -> dict:
        data = self.store.load(caller.user)
        ordered = sorted(data["playlists"], key=lambda p: (-(p.get("updated_at") or 0), p["id"]))
        library = getattr(self.relay, "library", None)
        out = []
        for pl in ordered:
            filtered = dict(
                pl,
                items=_filter_playlist_items(
                    library,
                    pl.get("items") if isinstance(pl.get("items"), list) else [],
                    hidden_hashes=hidden_hashes,
                    kids_tags=kids_tags,
                    user_tags=user_tags,
                ),
            )
            out.append(_public_playlist(filtered))
        return {"ok": True, "playlists": out}

    def list_shared(
        self,
        caller,
        *,
        hidden_hashes: set[str] | None = None,
        owner_names: dict[str, str] | None = None,
        kids_tags: set[str] | None = None,
        user_tags: dict | None = None,
    ) -> dict:
        norm_names: dict[str, str] = {}
        if isinstance(owner_names, dict):
            for k, v in owner_names.items():
                if v is None:
                    continue
                cleaned_name = _clean_line(v, MAX_NAME_LEN)
                if cleaned_name:
                    norm_names[str(k)] = cleaned_name
        caller_uid = str(caller.user)
        collected: list[dict] = []
        library = getattr(self.relay, "library", None)

        with self.store.lock:
            root = self.dir
            if not root.is_dir():
                return {"ok": True, "playlists": [], "total": 0}
            try:
                entries = list(root.glob("*.json"))
            except OSError:
                return {"ok": True, "playlists": [], "total": 0}
            for fpath in entries:
                if fpath.name.startswith("."):
                    continue
                owner_uid = fpath.stem
                if not _USER_FILE_RE.fullmatch(owner_uid):
                    continue
                try:
                    if not fpath.is_file():
                        continue
                    raw = json.loads(fpath.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    continue
                if not isinstance(raw, dict):
                    continue
                if raw.get("user") is not None and str(raw.get("user")) != owner_uid:
                    continue
                raw_lists = raw.get("playlists")
                if not isinstance(raw_lists, list):
                    continue
                owner_label = norm_names.get(owner_uid) or _DEFAULT_OWNER_NAME
                is_mine = owner_uid == caller_uid
                for pl in raw_lists:
                    if not isinstance(pl, dict):
                        continue
                    if bool(pl.get("shared")) is not True:
                        continue
                    pid = str(pl.get("id") or "")
                    if not _PLAYLIST_ID_RE.match(pid):
                        continue
                    raw_items = pl.get("items") if isinstance(pl.get("items"), list) else []
                    safe_items = _filter_playlist_items(
                        library,
                        raw_items,
                        hidden_hashes=hidden_hashes,
                        kids_tags=kids_tags,
                        user_tags=user_tags,
                    )
                    cleaned = {
                        "id": pid,
                        "name": _clean_line(pl.get("name") or "", MAX_NAME_LEN) or pid,
                        "desc": _DESC_CTRL_RE.sub("", str(pl.get("desc") or "")).strip()[:MAX_DESC_LEN],
                        "shared": True,
                        "created_at": int(pl.get("created_at") or 0),
                        "updated_at": int(pl.get("updated_at") or 0),
                        "items": safe_items,
                    }
                    pub = _public_playlist(cleaned)
                    pub["owner"] = owner_label
                    pub["is_mine"] = is_mine
                    collected.append(pub)

        collected.sort(key=lambda p: (-(p.get("updated_at") or 0), p["id"]))
        return {"ok": True, "playlists": collected, "total": len(collected)}

    def create(self, caller, body: dict) -> dict:
        name, err = _clean_name(body.get("name"))
        if name is None:
            return {"ok": False, "error": err}
        desc = ""
        if "desc" in body and body.get("desc") is not None:
            desc, err = _clean_desc(body.get("desc"))
            if desc is None:
                return {"ok": False, "error": err}
        shared = False
        if "shared" in body and body.get("shared") is not None:
            if not isinstance(body.get("shared"), bool):
                return {"ok": False, "error": "shared 参数格式不对"}
            shared = body["shared"]
        now = int(self.clock())
        outcome: dict = {}

        def change(data: dict) -> None:
            if len(data["playlists"]) >= MAX_PLAYLISTS:
                outcome["error"] = f"最多只能创建 {MAX_PLAYLISTS} 个播放列表"
                return
            existing = {pl["id"] for pl in data["playlists"]}
            pl = {
                "id": _new_playlist_id(existing),
                "name": name,
                "desc": desc,
                "shared": shared,
                "created_at": now,
                "updated_at": now,
                "items": [],
            }
            data["playlists"].append(pl)
            outcome["playlist"] = _public_playlist(pl)

        self.store.update(caller.user, change)
        if "error" in outcome:
            return {"ok": False, "error": outcome["error"]}
        return {"ok": True, "playlist": outcome["playlist"]}

    def update(self, caller, body: dict) -> dict:
        pid = body.get("id")
        if not isinstance(pid, str) or not _PLAYLIST_ID_RE.match(pid):
            return {"ok": False, "error": "播放列表编号不对"}
        updates: dict = {}
        if "name" in body:
            name, err = _clean_name(body.get("name"))
            if name is None:
                return {"ok": False, "error": err}
            updates["name"] = name
        if "desc" in body:
            desc, err = _clean_desc("" if body.get("desc") is None else body.get("desc"))
            if desc is None:
                return {"ok": False, "error": err}
            updates["desc"] = desc
        if "shared" in body:
            if not isinstance(body.get("shared"), bool):
                return {"ok": False, "error": "shared 参数格式不对"}
            updates["shared"] = body["shared"]
        if not updates:
            return {"ok": False, "error": "没有要修改的内容"}
        now = int(self.clock())
        outcome: dict = {}

        def change(data: dict) -> None:
            pl = self._find(data, pid)
            if pl is None:
                outcome["error"] = "播放列表不存在"
                return
            pl.update(updates)
            pl["updated_at"] = now
            outcome["playlist"] = _public_playlist(pl)

        self.store.update(caller.user, change)
        if "error" in outcome:
            return {"ok": False, "error": outcome["error"]}
        return {"ok": True, "playlist": outcome["playlist"]}

    def delete(self, caller, body: dict) -> dict:
        pid = body.get("id")
        if not isinstance(pid, str) or not _PLAYLIST_ID_RE.match(pid):
            return {"ok": False, "error": "播放列表编号不对"}
        outcome: dict = {}

        def change(data: dict) -> None:
            idx = next((i for i, pl in enumerate(data["playlists"]) if pl["id"] == pid), -1)
            if idx < 0:
                outcome["error"] = "播放列表不存在"
                return
            data["playlists"].pop(idx)

        self.store.update(caller.user, change)
        if "error" in outcome:
            return {"ok": False, "error": outcome["error"]}
        return {"ok": True}

    def add(self, caller, body: dict) -> dict:
        pid = body.get("id")
        if not isinstance(pid, str) or not _PLAYLIST_ID_RE.match(pid):
            return {"ok": False, "error": "播放列表编号不对"}
        raw_item = body.get("item")
        item, err = _normalize_item(raw_item, self.clock())
        if item is None:
            return {"ok": False, "error": err}
        now = int(self.clock())
        outcome: dict = {}

        def change(data: dict) -> None:
            pl = self._find(data, pid)
            if pl is None:
                outcome["error"] = "播放列表不存在"
                return
            if any(it.get("key") == item["key"] for it in pl["items"]):
                outcome["already"] = True
                outcome["playlist"] = _public_playlist(pl)
                return
            if len(pl["items"]) >= MAX_ITEMS:
                outcome["error"] = f"单个播放列表最多放 {MAX_ITEMS} 条"
                return
            pl["items"].append(item)
            pl["updated_at"] = now
            outcome["added"] = True
            outcome["playlist"] = _public_playlist(pl)

        self.store.update(caller.user, change)
        if "error" in outcome:
            return {"ok": False, "error": outcome["error"]}
        if outcome.get("already"):
            return {"ok": True, "playlist": outcome["playlist"], "added": False, "already": True}
        return {"ok": True, "playlist": outcome["playlist"], "added": True}

    def remove(self, caller, body: dict) -> dict:
        pid = body.get("id")
        if not isinstance(pid, str) or not _PLAYLIST_ID_RE.match(pid):
            return {"ok": False, "error": "播放列表编号不对"}
        key = _valid_key(body.get("key"))
        if not key:
            return {"ok": False, "error": "条目 key 不合法"}
        now = int(self.clock())
        outcome: dict = {}

        def change(data: dict) -> None:
            pl = self._find(data, pid)
            if pl is None:
                outcome["error"] = "播放列表不存在"
                return
            before = len(pl["items"])
            pl["items"] = [it for it in pl["items"] if it.get("key") != key]
            if len(pl["items"]) != before:
                pl["updated_at"] = now
            outcome["playlist"] = _public_playlist(pl)

        self.store.update(caller.user, change)
        if "error" in outcome:
            return {"ok": False, "error": outcome["error"]}
        return {"ok": True, "playlist": outcome["playlist"]}

    def reorder(self, caller, body: dict) -> dict:
        pid = body.get("id")
        if not isinstance(pid, str) or not _PLAYLIST_ID_RE.match(pid):
            return {"ok": False, "error": "播放列表编号不对"}
        raw_keys = body.get("keys")
        if not isinstance(raw_keys, list):
            return {"ok": False, "error": "排序参数不对"}
        seen_keys: list[str] = []
        seen_set: set[str] = set()
        for k in raw_keys:
            if not isinstance(k, str):
                return {"ok": False, "error": "排序参数不对"}
            if k in seen_set:
                continue
            seen_set.add(k)
            seen_keys.append(k)
        now = int(self.clock())
        outcome: dict = {}

        def change(data: dict) -> None:
            pl = self._find(data, pid)
            if pl is None:
                outcome["error"] = "播放列表不存在"
                return
            by_key = {it["key"]: it for it in pl["items"] if it.get("key")}
            reordered = [by_key[k] for k in seen_keys if k in by_key]
            reordered.extend(it for it in pl["items"] if it.get("key") not in seen_set)
            pl["items"] = reordered
            pl["updated_at"] = now
            outcome["playlist"] = _public_playlist(pl)

        self.store.update(caller.user, change)
        if "error" in outcome:
            return {"ok": False, "error": outcome["error"]}
        return {"ok": True, "playlist": outcome["playlist"]}

    def export_one(
        self,
        caller,
        pl_id: str,
        fmt: str = "json",
        *,
        hidden_hashes: set[str] | None = None,
        kids_tags: set[str] | None = None,
        user_tags: dict | None = None,
    ) -> tuple[bool, dict | str, str, int]:
        fmt_norm = str(fmt or "json").strip().lower()
        if fmt_norm not in ("json", "m3u"):
            return False, "不支持的导出格式", "", 400
        if not isinstance(pl_id, str) or not _PLAYLIST_ID_RE.match(pl_id):
            return False, "播放列表编号不对", "", 400
        data = self.store.load(caller.user)
        pl = self._find(data, pl_id)
        if pl is None:
            return False, "播放列表不存在", "", 404
        library = getattr(self.relay, "library", None)
        filtered = dict(
            pl,
            items=_filter_playlist_items(
                library,
                pl.get("items") if isinstance(pl.get("items"), list) else [],
                hidden_hashes=hidden_hashes,
                kids_tags=kids_tags,
                user_tags=user_tags,
            ),
        )
        if fmt_norm == "m3u":
            return True, export_m3u_text(filtered), f"playlist-{pl_id}.m3u", 200
        return True, export_json_payload(filtered, now=self.clock()), f"playlist-{pl_id}.json", 200

    def import_playlist(self, caller, body: dict) -> dict:
        fmt = str(body.get("format") or "auto").strip().lower()
        if fmt not in ("json", "m3u", "auto"):
            return {"ok": False, "error": "不支持的导入格式"}

        content = body.get("content")
        parsed_json: dict | None = None
        text = ""
        if isinstance(content, dict):
            if fmt == "m3u":
                return {"ok": False, "error": "M3U 导入内容必须是文本"}
            fmt = "json"
            parsed_json = content
        elif isinstance(content, str):
            text = content
            if not text.lstrip("\ufeff").strip():
                return {"ok": False, "error": "导入内容不能为空"}
        else:
            return {"ok": False, "error": "导入内容格式不对"}

        if fmt == "auto":
            head = text.lstrip("\ufeff \t\r\n")
            head_low = head.lower()
            if head.startswith("{"):
                fmt = "json"
            elif (
                head.upper().startswith(("#EXTM3U", "#PLAYLIST:", "#EXTINF:"))
                or head_low.startswith(("http://", "https://"))
            ):
                fmt = "m3u"
            else:
                return {"ok": False, "error": "无法识别导入格式"}

        m3u_skipped = 0
        default_name = ""
        default_desc = ""
        raw_items: list = []

        if fmt == "json":
            if parsed_json is None:
                try:
                    loaded = json.loads(text.lstrip("\ufeff"))
                except ValueError:
                    return {"ok": False, "error": "JSON 格式不对"}
                if not isinstance(loaded, dict):
                    return {"ok": False, "error": "JSON 内容格式不对"}
                parsed_json = loaded
            if not isinstance(parsed_json.get("items"), list):
                return {"ok": False, "error": "JSON 缺少 items 列表"}
            raw_items = parsed_json["items"]
            default_name = _clean_line(parsed_json.get("name") or "", MAX_NAME_LEN)
            default_desc = _DESC_CTRL_RE.sub("", str(parsed_json.get("desc") or "")).strip()[:MAX_DESC_LEN]
        else:
            default_name, raw_items, m3u_skipped = _parse_m3u(text)

        if "name" in body and body.get("name") is not None and body.get("name") != "":
            name, err = _clean_name(body.get("name"))
            if name is None:
                return {"ok": False, "error": err}
        else:
            name = default_name or "导入的播放列表"

        if "desc" in body and body.get("desc") is not None:
            desc, err = _clean_desc(body.get("desc"))
            if desc is None:
                return {"ok": False, "error": err}
        else:
            desc = default_desc

        now = int(self.clock())
        items: list[dict] = []
        seen: set[str] = set()
        skipped = m3u_skipped
        for raw in raw_items:
            if len(items) >= MAX_ITEMS:
                skipped += 1
                continue
            item, _err = _normalize_item(raw, now)
            if item is None:
                skipped += 1
                continue
            if item["key"] in seen:
                skipped += 1
                continue
            seen.add(item["key"])
            items.append(item)

        outcome: dict = {}

        def change(data: dict) -> None:
            if len(data["playlists"]) >= MAX_PLAYLISTS:
                outcome["error"] = f"最多只能创建 {MAX_PLAYLISTS} 个播放列表"
                return
            existing = {pl["id"] for pl in data["playlists"]}
            pl = {
                "id": _new_playlist_id(existing),
                "name": name,
                "desc": desc,
                "shared": False,
                "created_at": now,
                "updated_at": now,
                "items": items,
            }
            data["playlists"].append(pl)
            outcome["playlist"] = _public_playlist(pl)

        self.store.update(caller.user, change)
        if "error" in outcome:
            return {"ok": False, "error": outcome["error"]}
        return {
            "ok": True,
            "playlist": outcome["playlist"],
            "imported": len(items),
            "skipped": skipped,
        }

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


def attach(relay) -> "Playlists | None":
    if relay.selfhost is None or relay.accounts is None:
        return None
    return Playlists(relay, Path(relay.accounts.path).parent / "playlists", clock=relay.clock)


def caller_of(handler, relay):
    if getattr(relay, "playlists", None) is None:
        return None
    caller = handler._caller()
    if caller is None or caller.guest or caller.user is None:
        return None
    return caller


def get(handler, relay, path: str) -> bool:
    if path == PREFIX + "/shared":
        caller = caller_of(handler, relay)
        if caller is None:
            handler._not_found()
            return True
        hidden = _all_vault_hidden_hashes(relay)
        owners = _owner_names(relay)
        kids_tags, utags = _caller_kids_context(relay, caller)
        handler._json(relay.playlists.list_shared(
            caller, hidden_hashes=hidden, owner_names=owners,
            kids_tags=kids_tags, user_tags=utags,
        ))
        return True
    if path == PREFIX:
        caller = caller_of(handler, relay)
        if caller is None:
            handler._not_found()
            return True
        hidden = _caller_hidden_hashes(handler, relay, caller)
        kids_tags, utags = _caller_kids_context(relay, caller)
        handler._json(relay.playlists.list_all(
            caller, hidden_hashes=hidden, kids_tags=kids_tags, user_tags=utags,
        ))
        return True
    if path == PREFIX + "/export":
        caller = caller_of(handler, relay)
        if caller is None:
            handler._not_found()
            return True
        qs = urllib.parse.parse_qs(urllib.parse.urlsplit(handler.path).query)
        pl_id = (qs.get("id") or [""])[0]
        fmt = (qs.get("format") or ["json"])[0]
        hidden = _caller_hidden_hashes(handler, relay, caller)
        kids_tags, utags = _caller_kids_context(relay, caller)
        ok, result, fname, status = relay.playlists.export_one(
            caller, pl_id, fmt,
            hidden_hashes=hidden, kids_tags=kids_tags, user_tags=utags,
        )
        if not ok:
            handler._json({"ok": False, "error": result}, status)
            return True
        disp = f'attachment; filename="{fname}"'
        if isinstance(result, str):
            handler._send(
                200,
                result.encode("utf-8"),
                "audio/x-mpegurl; charset=utf-8",
                {"Content-Disposition": disp},
            )
        else:
            handler._json(result, 200, {"Content-Disposition": disp})
        return True
    return False


_POST_ACTIONS = {
    PREFIX + "/create": "create",
    PREFIX + "/update": "update",
    PREFIX + "/delete": "delete",
    PREFIX + "/add": "add",
    PREFIX + "/remove": "remove",
    PREFIX + "/reorder": "reorder",
    PREFIX + "/import": "import_playlist",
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
    handler._json(getattr(relay.playlists, action)(caller, body))
    return True
