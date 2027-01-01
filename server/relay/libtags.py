"""片库自定义标签与个人评分（纯标准库，线程安全）。

数据持久化到 ``<state_dir>/lib-tags.json``（原子写入，权限 ``0o600``）。
- 按用户（``user_key``）隔离：``key -> {"tags": [str], "rating": int (0..5), "review": str, "updated_at": float}``。
- 单用户最多 2000 个条目；key 去首尾空白后 1..120 字符且不含控制字符。
- 单条目最多 12 个标签；每个标签去首尾空白后 1..20 字符且不含控制字符（按顺序去重）。
- 个人评分 ``rating`` 为整数 ``0..5``（0 表示未评分）。
- 短评 ``review`` 去首尾空白、剔除除 ``\\n`` 外的控制字符，最长 300 字符（默认 ``""``）。
- 当一个条目的 ``tags`` 为空、``rating == 0`` 且 ``review`` 为空时自动从存储中移除。
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
from pathlib import Path

MAX_ITEMS_PER_USER = 2000
MAX_KEY_LEN = 120
MAX_TAGS_PER_ITEM = 12
MAX_TAG_LEN = 20
MAX_BATCH_KEYS = 100
MIN_RATING = 0
MAX_RATING = 5
MAX_REVIEW_LEN = 300

_UID_RE = re.compile(r"[^A-Za-z0-9_.-]")
_CTRL_RE = re.compile(r"[\x00-\x1f\x7f]")
_REVIEW_CTRL_RE = re.compile(r"[\x00-\x09\x0b-\x1f\x7f]")


def _clean_uid(uid) -> str:
    raw = str(uid if uid is not None else "default").strip()
    cleaned = _UID_RE.sub("_", raw)[:64]
    return cleaned or "default"


def _validate_key(key) -> str:
    if not isinstance(key, str):
        raise ValueError("条目标识格式不对")
    if _CTRL_RE.search(key):
        raise ValueError("条目标识不能包含控制字符")
    cleaned = key.strip()
    if not cleaned or len(cleaned) > MAX_KEY_LEN:
        raise ValueError(f"条目标识长度需在 1–{MAX_KEY_LEN} 个字符之间")
    return cleaned


def _validate_tag(tag) -> str:
    if not isinstance(tag, str):
        raise ValueError("标签格式不对")
    if _CTRL_RE.search(tag):
        raise ValueError("标签不能包含控制字符")
    cleaned = tag.strip()
    if not cleaned or len(cleaned) > MAX_TAG_LEN:
        raise ValueError(f"标签长度需在 1–{MAX_TAG_LEN} 个字符之间")
    return cleaned


def _validate_tags(raw_tags, *, enforce_limit: bool = True) -> list[str]:
    if not isinstance(raw_tags, (list, tuple)):
        raise ValueError("标签列表格式不对")
    out: list[str] = []
    seen: set[str] = set()
    for item in raw_tags:
        tag = _validate_tag(item)
        if tag in seen:
            continue
        seen.add(tag)
        out.append(tag)
        if enforce_limit and len(out) > MAX_TAGS_PER_ITEM:
            raise ValueError(f"每个条目最多 {MAX_TAGS_PER_ITEM} 个标签")
    return out


def _validate_rating(value) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"评分需为 {MIN_RATING}–{MAX_RATING} 的整数")
    if not (MIN_RATING <= value <= MAX_RATING):
        raise ValueError(f"评分需为 {MIN_RATING}–{MAX_RATING} 的整数")
    return value


def _validate_review(value) -> str:
    if not isinstance(value, str):
        raise ValueError("短评格式不对")
    return _REVIEW_CTRL_RE.sub("", value).strip()[:MAX_REVIEW_LEN]


def _validate_keys(raw_keys) -> list[str]:
    if not isinstance(raw_keys, (list, tuple)):
        raise ValueError("条目列表格式不对")
    if not raw_keys:
        raise ValueError("请至少选择一个条目")
    if len(raw_keys) > MAX_BATCH_KEYS:
        raise ValueError(f"单次最多批量操作 {MAX_BATCH_KEYS} 个条目")
    out: list[str] = []
    seen: set[str] = set()
    for raw in raw_keys:
        key = _validate_key(raw)
        if key in seen:
            continue
        seen.add(key)
        out.append(key)
    return out


def _normalize_loaded_entry(raw) -> dict | None:
    if not isinstance(raw, dict):
        return None
    tags: list[str] = []
    seen: set[str] = set()
    raw_tags = raw.get("tags")
    if isinstance(raw_tags, list):
        for item in raw_tags:
            if not isinstance(item, str) or _CTRL_RE.search(item):
                continue
            cleaned = item.strip()
            if not cleaned or len(cleaned) > MAX_TAG_LEN or cleaned in seen:
                continue
            seen.add(cleaned)
            tags.append(cleaned)
            if len(tags) >= MAX_TAGS_PER_ITEM:
                break
    raw_rating = raw.get("rating", 0)
    rating = (
        raw_rating
        if isinstance(raw_rating, int) and not isinstance(raw_rating, bool) and MIN_RATING <= raw_rating <= MAX_RATING
        else 0
    )
    raw_review = raw.get("review", "")
    review = _REVIEW_CTRL_RE.sub("", raw_review).strip()[:MAX_REVIEW_LEN] if isinstance(raw_review, str) else ""
    if not tags and rating == 0 and not review:
        return None
    raw_ts = raw.get("updated_at", 0.0)
    updated_at = float(raw_ts) if isinstance(raw_ts, (int, float)) and not isinstance(raw_ts, bool) else 0.0
    return {"tags": tags, "rating": rating, "review": review, "updated_at": updated_at}


def _atomic_write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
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


def _all_tags(mine: dict[str, dict]) -> list[str]:
    found: set[str] = set()
    for entry in mine.values():
        for tag in entry.get("tags") or ():
            found.add(tag)
    return sorted(found)


def _copy_entry(entry: dict) -> dict:
    return {
        "tags": list(entry["tags"]),
        "rating": int(entry["rating"]),
        "review": str(entry.get("review") or ""),
        "updated_at": float(entry["updated_at"]),
    }


class LibTagsStore:
    """线程安全的片库自定义标签与个人评分存储。"""

    def __init__(self, state_dir: Path | str, clock=time.time):
        self.state_dir = Path(state_dir)
        self.path = self.state_dir / "lib-tags.json"
        self.clock = clock
        self._lock = threading.RLock()
        self._users: dict[str, dict[str, dict]] = {}
        self._load()

    def _load(self) -> None:
        if not self.path.is_file():
            return
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if not isinstance(raw, dict):
            return
        users = raw.get("users") if isinstance(raw.get("users"), dict) else raw
        if not isinstance(users, dict):
            return
        for raw_uid, book in users.items():
            if not isinstance(book, dict):
                continue
            uid = _clean_uid(raw_uid)
            cleaned_book: dict[str, dict] = {}
            for raw_key, raw_entry in book.items():
                try:
                    key = _validate_key(raw_key)
                except ValueError:
                    continue
                norm = _normalize_loaded_entry(raw_entry)
                if norm is None:
                    continue
                cleaned_book[key] = norm
                if len(cleaned_book) >= MAX_ITEMS_PER_USER:
                    break
            if cleaned_book:
                self._users[uid] = cleaned_book

    def _save_locked(self) -> None:
        _atomic_write_json(self.path, {"version": 1, "users": self._users})

    def mtime_ns(self) -> int:
        try:
            return self.path.stat().st_mtime_ns
        except OSError:
            return 0

    def user_map(self, uid) -> dict[str, dict]:
        ukey = _clean_uid(uid)
        with self._lock:
            mine = self._users.get(ukey) or {}
            return {k: _copy_entry(v) for k, v in mine.items()}

    def list_all(self, uid) -> dict:
        ukey = _clean_uid(uid)
        with self._lock:
            mine = self._users.get(ukey) or {}
            return {
                "ok": True,
                "items": {k: _copy_entry(v) for k, v in mine.items()},
                "all_tags": _all_tags(mine),
            }

    def get_item(self, uid, key) -> dict:
        cleaned_key = _validate_key(key)
        ukey = _clean_uid(uid)
        with self._lock:
            entry = (self._users.get(ukey) or {}).get(cleaned_key)
            if entry is None:
                return {"ok": True, "key": cleaned_key, "tags": [], "rating": 0, "review": ""}
            return {
                "ok": True,
                "key": cleaned_key,
                "tags": list(entry["tags"]),
                "rating": int(entry["rating"]),
                "review": str(entry.get("review") or ""),
            }

    def set_item(self, uid, key, *, tags=None, rating=None, review=None) -> dict:
        cleaned_key = _validate_key(key)
        new_tags_in = _validate_tags(tags, enforce_limit=True) if tags is not None else None
        new_rating_in = _validate_rating(rating) if rating is not None else None
        new_review_in = _validate_review(review) if review is not None else None
        ukey = _clean_uid(uid)

        with self._lock:
            mine = self._users.get(ukey)
            existing = mine.get(cleaned_key) if mine is not None else None
            final_tags = list(new_tags_in) if new_tags_in is not None else (
                list(existing["tags"]) if existing is not None else []
            )
            final_rating = new_rating_in if new_rating_in is not None else (
                int(existing["rating"]) if existing is not None else 0
            )
            final_review = new_review_in if new_review_in is not None else (
                str(existing.get("review") or "") if existing is not None else ""
            )

            if not final_tags and final_rating == 0 and not final_review:
                if existing is not None and mine is not None:
                    mine.pop(cleaned_key, None)
                    if not mine:
                        self._users.pop(ukey, None)
                    self._save_locked()
            else:
                if mine is None:
                    mine = self._users[ukey] = {}
                if existing is None and len(mine) >= MAX_ITEMS_PER_USER:
                    raise ValueError(f"每个账号最多保存 {MAX_ITEMS_PER_USER} 个标签条目")
                mine[cleaned_key] = {
                    "tags": final_tags,
                    "rating": final_rating,
                    "review": final_review,
                    "updated_at": float(self.clock()),
                }
                self._save_locked()

            current_mine = self._users.get(ukey) or {}
            return {
                "ok": True,
                "key": cleaned_key,
                "tags": final_tags,
                "rating": final_rating,
                "review": final_review,
                "all_tags": _all_tags(current_mine),
            }

    def batch_tag(self, uid, keys: list[str], *, add_tags=None, remove_tags=None) -> dict:
        cleaned_keys = _validate_keys(keys)
        to_add = _validate_tags(add_tags, enforce_limit=False) if add_tags is not None else []
        to_remove = set(_validate_tags(remove_tags, enforce_limit=False)) if remove_tags is not None else set()
        ukey = _clean_uid(uid)

        with self._lock:
            mine = self._users.get(ukey)
            existing_map = mine if mine is not None else {}

            # Pre-validate capacity so the entire batch is atomic.
            new_needed = 0
            planned: list[tuple[str, list[str], int, str, bool]] = []
            for key in cleaned_keys:
                existing = existing_map.get(key)
                old_tags = list(existing["tags"]) if existing is not None else []
                rating = int(existing["rating"]) if existing is not None else 0
                review = str(existing.get("review") or "") if existing is not None else ""
                cur_tags = [t for t in old_tags if t not in to_remove]
                seen = set(cur_tags)
                for tag in to_add:
                    if tag in seen:
                        continue
                    if len(cur_tags) >= MAX_TAGS_PER_ITEM:
                        break
                    seen.add(tag)
                    cur_tags.append(tag)
                if cur_tags == old_tags:
                    continue
                if not cur_tags and rating == 0 and not review:
                    if existing is not None:
                        planned.append((key, cur_tags, rating, review, True))
                else:
                    if existing is None:
                        new_needed += 1
                    planned.append((key, cur_tags, rating, review, False))

            if new_needed > 0 and len(existing_map) + new_needed > MAX_ITEMS_PER_USER:
                raise ValueError(f"每个账号最多保存 {MAX_ITEMS_PER_USER} 个标签条目")

            updated = 0
            if planned:
                if mine is None:
                    mine = self._users[ukey] = {}
                now = float(self.clock())
                for key, cur_tags, rating, review, remove_entry in planned:
                    if remove_entry:
                        mine.pop(key, None)
                    else:
                        mine[key] = {
                            "tags": cur_tags,
                            "rating": rating,
                            "review": review,
                            "updated_at": now,
                        }
                    updated += 1
                if not mine:
                    self._users.pop(ukey, None)
                self._save_locked()

            current_mine = self._users.get(ukey) or {}
            return {
                "ok": True,
                "updated": updated,
                "all_tags": _all_tags(current_mine),
            }

    def forget(self, uid) -> None:
        """删除指定用户的全部自定义标签与评分。"""
        ukey = _clean_uid(uid)
        with self._lock:
            if self._users.pop(ukey, None) is not None:
                self._save_locked()
