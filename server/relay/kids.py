"""儿童模式与每日观影时长限制（纯标准库）。

数据持久化到 ``<state_dir>/kids.json``（原子写入，权限 ``0o600``）。
- 按用户隔离（``user_key``）。
- 家长 PIN 使用 16 字节随机盐 + PBKDF2-HMAC-SHA256（200,000 次迭代）存储哈希，
  常量时间比对；绝不在响应或日志中暴露 ``pin_salt``、``pin_hash`` 或明文 PIN。
- 内存态滑窗限流：每 ``uid`` 在 300 秒内最多连续失败 5 次，超出返回 HTTP 429。
- 观影时长按日期自动跨天清零。
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import threading
import time
from pathlib import Path

PBKDF2_ITERATIONS = 200_000
SALT_BYTES = 16
DEFAULT_DAILY_LIMIT_MIN = 60
MIN_LIMIT_MIN = 15
MAX_LIMIT_MIN = 240
DEFAULT_ALLOWED_TAGS = ("动画", "少儿", "纪录片", "儿童", "动漫")
MAX_ALLOWED_TAGS = 16
MAX_TAG_LEN = 24
PIN_MIN_LEN = 4
PIN_MAX_LEN = 12
RATE_LIMIT_MAX_FAILS = 5
RATE_LIMIT_WINDOW_SEC = 300.0
MIN_HEARTBEAT_SEC = 1
MAX_HEARTBEAT_SEC = 120

ERR_RATE_LIMIT = "尝试次数过多，请 5 分钟后再试"
ERR_PIN_REQUIRED = "请输入家长 PIN 码"
ERR_PIN_WRONG = "家长 PIN 码错误"
ERR_PIN_FORMAT = f"PIN 码需为 {PIN_MIN_LEN}–{PIN_MAX_LEN} 位非空字符"
ERR_LIMIT_FORMAT = f"每日时长需为 0（不限）或 {MIN_LIMIT_MIN}–{MAX_LIMIT_MIN} 分钟的整数"
ERR_TAGS_FORMAT = "允许的分类标签格式不正确"

_UID_RE = re.compile(r"[^A-Za-z0-9_.-]")
_CTRL_RE = re.compile(r"[\x00-\x1f\x7f]")


def _clean_uid(uid) -> str:
    raw = str(uid if uid is not None else "default").strip()
    cleaned = _UID_RE.sub("_", raw)[:64]
    return cleaned or "default"


def _clean_tag(value) -> str:
    if not isinstance(value, str):
        return ""
    return " ".join(_CTRL_RE.sub(" ", value).split())[:MAX_TAG_LEN]


def _normalize_tags(raw) -> list[str]:
    if not isinstance(raw, (list, tuple)):
        return list(DEFAULT_ALLOWED_TAGS)
    out: list[str] = []
    seen: set[str] = set()
    for item in raw:
        tag = _clean_tag(item)
        if not tag or tag in seen:
            continue
        seen.add(tag)
        out.append(tag)
        if len(out) >= MAX_ALLOWED_TAGS:
            break
    return out


def _validate_tags(raw) -> list[str]:
    if not isinstance(raw, (list, tuple)):
        raise ValueError(ERR_TAGS_FORMAT)
    out: list[str] = []
    seen: set[str] = set()
    for item in raw:
        if not isinstance(item, str):
            raise ValueError(ERR_TAGS_FORMAT)
        tag = _clean_tag(item)
        if not tag or tag in seen:
            continue
        seen.add(tag)
        out.append(tag)
        if len(out) >= MAX_ALLOWED_TAGS:
            break
    return out


def _validate_daily_limit(value) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(ERR_LIMIT_FORMAT)
    if value != 0 and not (MIN_LIMIT_MIN <= value <= MAX_LIMIT_MIN):
        raise ValueError(ERR_LIMIT_FORMAT)
    return value


def _clamp_daily_limit(value, default: int = DEFAULT_DAILY_LIMIT_MIN) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        return default
    if value == 0 or MIN_LIMIT_MIN <= value <= MAX_LIMIT_MIN:
        return value
    return default


def _hash_pin(pin: str, salt: bytes) -> str:
    return hashlib.pbkdf2_hmac(
        "sha256",
        pin.encode("utf-8"),
        salt,
        PBKDF2_ITERATIONS,
    ).hex()


def _verify_pin_hash(pin: str, salt_hex: str, pin_hash_hex: str) -> bool:
    if not isinstance(pin, str):
        return False
    stripped = pin.strip()
    if not stripped:
        return False
    if not isinstance(salt_hex, str) or not isinstance(pin_hash_hex, str):
        return False
    try:
        salt = bytes.fromhex(salt_hex)
    except ValueError:
        return False
    if not salt or not pin_hash_hex:
        return False
    computed = _hash_pin(stripped, salt)
    return hmac.compare_digest(computed, pin_hash_hex)


def _atomic_write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    payload = json.dumps(data, ensure_ascii=False, indent=2).encode("utf-8")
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


def _default_entry(today: str) -> dict:
    return {
        "enabled": False,
        "daily_limit_min": DEFAULT_DAILY_LIMIT_MIN,
        "allowed_tags": list(DEFAULT_ALLOWED_TAGS),
        "pin_salt": "",
        "pin_hash": "",
        "watched_date": today,
        "watched_sec": 0,
    }


def _normalize_entry(raw, today: str) -> dict:
    entry = _default_entry(today)
    if not isinstance(raw, dict):
        return entry
    entry["enabled"] = bool(raw.get("enabled", False))
    entry["daily_limit_min"] = _clamp_daily_limit(raw.get("daily_limit_min"), DEFAULT_DAILY_LIMIT_MIN)
    if "allowed_tags" in raw:
        entry["allowed_tags"] = _normalize_tags(raw.get("allowed_tags"))
    salt = raw.get("pin_salt")
    p_hash = raw.get("pin_hash")
    if isinstance(salt, str) and isinstance(p_hash, str) and salt and p_hash:
        entry["pin_salt"] = salt
        entry["pin_hash"] = p_hash
    wdate = raw.get("watched_date")
    if isinstance(wdate, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", wdate):
        entry["watched_date"] = wdate
    wsec = raw.get("watched_sec")
    if isinstance(wsec, int) and not isinstance(wsec, bool) and wsec >= 0:
        entry["watched_sec"] = wsec
    return entry


class KidsStore:
    """线程安全的儿童模式配置与每日观影计时存储。"""

    def __init__(self, state_dir: Path | str, clock=time.time, date_fn=None):
        self.state_dir = Path(state_dir)
        self.path = self.state_dir / "kids.json"
        self.clock = clock
        self._date_fn = date_fn
        self._lock = threading.RLock()
        self._users: dict[str, dict] = {}
        self._failures: dict[str, list[float]] = {}
        self._load()

    def _today(self, now: float) -> str:
        if self._date_fn is not None:
            return str(self._date_fn())
        return time.strftime("%Y-%m-%d", time.localtime(now))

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
        today = self._today(float(self.clock()))
        for key, value in users.items():
            if isinstance(value, dict):
                self._users[_clean_uid(key)] = _normalize_entry(value, today)

    def _save_locked(self) -> None:
        _atomic_write_json(self.path, {"version": 1, "users": self._users})

    def _entry_locked(self, uid, now: float) -> tuple[str, dict, bool]:
        key = _clean_uid(uid)
        today = self._today(now)
        entry = self._users.get(key)
        rolled = False
        if entry is None:
            entry = _default_entry(today)
            self._users[key] = entry
        elif entry["watched_date"] != today:
            entry["watched_date"] = today
            entry["watched_sec"] = 0
            rolled = True
        return key, entry, rolled

    def _recent_failures_locked(self, key: str, now: float) -> list[float]:
        raw = self._failures.get(key) or []
        kept = [t for t in raw if now - t < RATE_LIMIT_WINDOW_SEC]
        if kept:
            self._failures[key] = kept
        else:
            self._failures.pop(key, None)
        return kept

    def _is_rate_limited_locked(self, key: str, now: float) -> bool:
        return len(self._recent_failures_locked(key, now)) >= RATE_LIMIT_MAX_FAILS

    def _record_failure_locked(self, key: str, now: float) -> None:
        kept = self._recent_failures_locked(key, now)
        kept.append(now)
        self._failures[key] = kept

    def _clear_failures_locked(self, key: str) -> None:
        self._failures.pop(key, None)

    def _has_pin(self, entry: dict) -> bool:
        return bool(entry.get("pin_salt") and entry.get("pin_hash"))

    def _check_pin_locked(self, key: str, entry: dict, pin, now: float) -> tuple[bool, dict | None, int]:
        if self._is_rate_limited_locked(key, now):
            return False, {"ok": False, "error": ERR_RATE_LIMIT}, 429
        if not isinstance(pin, str) or not pin.strip():
            return False, {"ok": False, "error": ERR_PIN_REQUIRED}, 403
        if not _verify_pin_hash(pin, entry["pin_salt"], entry["pin_hash"]):
            self._record_failure_locked(key, now)
            return False, {"ok": False, "error": ERR_PIN_WRONG}, 403
        self._clear_failures_locked(key)
        return True, None, 200

    def _status_dict(self, entry: dict) -> dict:
        enabled = bool(entry["enabled"])
        limit_min = int(entry["daily_limit_min"])
        watched_sec = int(entry["watched_sec"])
        remaining_sec = None if limit_min == 0 else max(0, limit_min * 60 - watched_sec)
        limit_reached = bool(enabled and limit_min > 0 and watched_sec >= limit_min * 60)
        return {
            "ok": True,
            "enabled": enabled,
            "daily_limit_min": limit_min,
            "allowed_tags": list(entry["allowed_tags"]),
            "has_pin": self._has_pin(entry),
            "watched_sec": watched_sec,
            "watched_min": watched_sec // 60,
            "remaining_sec": remaining_sec,
            "limit_reached": limit_reached,
            "date": entry["watched_date"],
        }

    def verify_pin(self, uid, pin) -> tuple[dict, int]:
        """校验家长 PIN 码（带 5 分钟 5 次限流）。"""
        now = float(self.clock())
        with self._lock:
            key, entry, rolled = self._entry_locked(uid, now)
            if rolled:
                self._save_locked()
            if not self._has_pin(entry):
                return {"ok": True}, 200
            ok, err, code = self._check_pin_locked(key, entry, pin, now)
            if not ok:
                return err, code
            return {"ok": True}, 200

    def restriction(self, uid) -> dict:
        """快速只读查询儿童模式限制状态（不写盘）。"""
        key = _clean_uid(uid)
        now = float(self.clock())
        with self._lock:
            entry = self._users.get(key)
            if entry is None or not entry.get("enabled"):
                return {"enabled": False, "limit_reached": False, "allowed_tags": set()}
            today = self._today(now)
            watched_sec = int(entry.get("watched_sec") or 0) if entry.get("watched_date") == today else 0
            limit_min = int(entry.get("daily_limit_min") or 0)
            limit_reached = bool(limit_min > 0 and watched_sec >= limit_min * 60)
            return {
                "enabled": True,
                "limit_reached": limit_reached,
                "allowed_tags": set(entry.get("allowed_tags") or ()),
            }

    def forget(self, uid) -> None:
        """删除指定用户的儿童模式配置与限流记录。"""
        key = _clean_uid(uid)
        with self._lock:
            removed = self._users.pop(key, None)
            self._failures.pop(key, None)
            if removed is not None:
                self._save_locked()

    def status(self, uid) -> dict:
        """返回儿童模式当前状态（绝不包含盐、哈希或明文 PIN）。"""
        now = float(self.clock())
        with self._lock:
            _, entry, rolled = self._entry_locked(uid, now)
            if rolled:
                self._save_locked()
            return self._status_dict(entry)

    def configure(
        self,
        uid,
        *,
        enabled=None,
        daily_limit_min=None,
        allowed_tags=None,
        pin=None,
        new_pin=None,
    ) -> tuple[dict, int]:
        """更新儿童模式设置，受家长 PIN 与限流保护。"""
        now = float(self.clock())
        with self._lock:
            key, entry, rolled = self._entry_locked(uid, now)

            new_enabled = None
            if enabled is not None:
                if not isinstance(enabled, bool):
                    return {"ok": False, "error": "enabled 需为布尔值"}, 400
                new_enabled = enabled

            new_limit = None
            if daily_limit_min is not None:
                try:
                    new_limit = _validate_daily_limit(daily_limit_min)
                except ValueError as exc:
                    return {"ok": False, "error": str(exc)}, 400

            new_tags = None
            if allowed_tags is not None:
                try:
                    new_tags = _validate_tags(allowed_tags)
                except ValueError as exc:
                    return {"ok": False, "error": str(exc)}, 400

            has_pin = self._has_pin(entry)
            cur_enabled = bool(entry["enabled"])
            cur_limit = int(entry["daily_limit_min"])

            disabling = cur_enabled and new_enabled is False
            raising_limit = cur_enabled and new_limit is not None and (
                (new_limit == 0 and cur_limit > 0) or (cur_limit > 0 and new_limit > cur_limit)
            )
            changing_tags = cur_enabled and new_tags is not None and new_tags != entry["allowed_tags"]
            changing_pin = new_pin is not None

            need_pin = has_pin and (
                changing_pin or disabling or raising_limit or changing_tags
            )
            if need_pin:
                ok, err, code = self._check_pin_locked(key, entry, pin, now)
                if not ok:
                    if rolled:
                        self._save_locked()
                    return err, code

            if new_pin is not None:
                if not isinstance(new_pin, str):
                    return {"ok": False, "error": ERR_PIN_FORMAT}, 400
                if new_pin == "":
                    entry["pin_salt"] = ""
                    entry["pin_hash"] = ""
                else:
                    stripped = new_pin.strip()
                    if not (PIN_MIN_LEN <= len(stripped) <= PIN_MAX_LEN):
                        return {"ok": False, "error": ERR_PIN_FORMAT}, 400
                    salt = os.urandom(SALT_BYTES)
                    entry["pin_salt"] = salt.hex()
                    entry["pin_hash"] = _hash_pin(stripped, salt)

            if new_enabled is not None:
                entry["enabled"] = new_enabled
            if new_limit is not None:
                entry["daily_limit_min"] = new_limit
            if new_tags is not None:
                entry["allowed_tags"] = new_tags

            self._save_locked()
            return self._status_dict(entry), 200

    def heartbeat(self, uid, delta_sec: int) -> dict:
        """上报儿童模式观影秒数（仅在启用时累加，跨天自动归零）。"""
        now = float(self.clock())
        if isinstance(delta_sec, bool):
            delta = MIN_HEARTBEAT_SEC
        else:
            try:
                delta = int(delta_sec)
            except (TypeError, ValueError):
                delta = MIN_HEARTBEAT_SEC
        delta = max(MIN_HEARTBEAT_SEC, min(MAX_HEARTBEAT_SEC, delta))
        with self._lock:
            _, entry, rolled = self._entry_locked(uid, now)
            changed = rolled
            if entry["enabled"]:
                entry["watched_sec"] = int(entry["watched_sec"]) + delta
                changed = True
            if changed:
                self._save_locked()
            return self._status_dict(entry)

    def reset_today(self, uid, *, pin=None) -> tuple[dict, int]:
        """重置今日已观影时长（已设 PIN 时需校验）。"""
        now = float(self.clock())
        with self._lock:
            key, entry, rolled = self._entry_locked(uid, now)
            if self._has_pin(entry):
                ok, err, code = self._check_pin_locked(key, entry, pin, now)
                if not ok:
                    if rolled:
                        self._save_locked()
                    return err, code
            entry["watched_sec"] = 0
            entry["watched_date"] = self._today(now)
            self._save_locked()
            return self._status_dict(entry), 200


def kids_allows_item(library, item: dict, allowed_tags: set[str] | None, user_tags: dict | None = None) -> bool:
    """儿童模式启用的标签白名单过滤：allowed_tags 为 None 时不限制。"""
    if allowed_tags is None:
        return True
    norm_allowed = {str(t or "").strip().casefold() for t in allowed_tags if str(t or "").strip()}
    if not norm_allowed:
        return False
    if not isinstance(item, dict):
        return False
    candidates: list[str] = []

    def _collect(val) -> None:
        if isinstance(val, str):
            text = val.strip()
            if text:
                candidates.append(text.casefold())
        elif isinstance(val, (list, tuple, set)):
            for x in val:
                if isinstance(x, str) and x.strip():
                    candidates.append(x.strip().casefold())

    for field in ("genres", "tags", "category"):
        _collect(item.get(field))
    if "anime" in candidates:
        candidates.extend(("动漫", "动画"))
    meta_obj = item.get("meta")
    if isinstance(meta_obj, dict) and meta_obj.get("state") == "matched":
        _collect(meta_obj.get("genres"))

    iid = str(item.get("id") or "").strip()
    raw_key = str(item.get("key") or "").strip()
    show_id = str(item.get("show_id") or "").strip()
    show_name = str(item.get("show") or "").strip()
    kind = str(item.get("kind") or "").strip()
    season_num: int | None = None
    raw_season = item.get("season")
    if raw_season is not None and not isinstance(raw_season, bool):
        try:
            season_num = int(raw_season)
        except (TypeError, ValueError):
            season_num = None

    if not show_id and kind == "show" and iid:
        show_id = iid[1:] if re.fullmatch(r"s[0-9a-f]{12}", iid) else iid

    if library is not None:
        if not show_id and show_name and callable(getattr(library, "show_key", None)):
            try:
                show_id = str(library.show_key(show_name))
            except Exception:  # noqa: BLE001
                pass
        meta_store = getattr(library, "meta", None)
        if meta_store is not None:
            all_entries: dict | None = None
            all_fn = getattr(meta_store, "all", None)
            if callable(all_fn):
                try:
                    got = all_fn()
                    if isinstance(got, dict):
                        all_entries = got
                except Exception:  # noqa: BLE001
                    all_entries = None

            def _get_meta(mkey: str):
                getter = getattr(meta_store, "get", None)
                if callable(getter):
                    try:
                        return getter(mkey)
                    except Exception:  # noqa: BLE001
                        pass
                return all_entries.get(mkey) if isinstance(all_entries, dict) else None

            meta_keys: list[str] = []
            if kind == "episode":
                if show_id:
                    meta_keys.append(f"s{show_id}")
                    if season_num is not None:
                        meta_keys.append(f"s{show_id}-{season_num}")
                    else:
                        meta_keys.append(f"s{show_id}-1")
            elif kind == "show":
                eff_sid = show_id or iid
                if eff_sid:
                    meta_keys.append(f"s{eff_sid}")
                    if season_num is not None:
                        meta_keys.append(f"s{eff_sid}-{season_num}")
                    if isinstance(all_entries, dict):
                        prefix = f"s{eff_sid}-"
                        for mk in all_entries:
                            if isinstance(mk, str) and mk.startswith(prefix) and mk not in meta_keys:
                                meta_keys.append(mk)
            elif iid:
                meta_keys.append(f"m{iid}")

            for mkey in meta_keys:
                entry = _get_meta(mkey)
                if isinstance(entry, dict) and entry.get("state") == "matched":
                    _collect(entry.get("genres"))

    if isinstance(user_tags, dict):
        table = user_tags.get("items") if isinstance(user_tags.get("items"), dict) else user_tags
        if isinstance(table, dict):
            ukeys: list[str] = [
                iid,
                f"lib:{iid}" if iid else "",
                f"m{iid}" if iid else "",
                f"s{iid}" if iid else "",
                raw_key,
                f"lib:{raw_key}" if raw_key else "",
                show_id,
                f"lib:{show_id}" if show_id else "",
                f"show:{show_id}" if show_id else "",
                f"s{show_id}" if show_id else "",
                f"lib:s{show_id}" if show_id else "",
            ]
            if show_id and season_num is not None:
                ukeys.append(f"s{show_id}-{season_num}")
                ukeys.append(f"lib:s{show_id}-{season_num}")
            elif show_id and kind == "episode":
                ukeys.append(f"s{show_id}-1")
                ukeys.append(f"lib:s{show_id}-1")
            if kind == "show" and show_id:
                prefixes = (f"s{show_id}-", f"lib:s{show_id}-")
                for tk in table:
                    if isinstance(tk, str) and tk.startswith(prefixes):
                        ukeys.append(tk)
            seen_uk: set[str] = set()
            for ukey in ukeys:
                if not ukey or ukey in seen_uk:
                    continue
                seen_uk.add(ukey)
                uent = table.get(ukey)
                if isinstance(uent, dict):
                    _collect(uent.get("tags"))

    if "anime" in candidates and "动漫" not in candidates:
        candidates.extend(("动漫", "动画"))

    if not candidates:
        return False
    return any(cand == tag or tag in cand for cand in candidates for tag in norm_allowed)
