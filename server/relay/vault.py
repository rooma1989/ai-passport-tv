"""隐私保险箱存储与认证（Combo 9）。

纯标准库实现，按用户存储在 ``<state_dir>/vault/<uid>.json``：
- 目录权限 ``0o700``，文件权限 ``0o600``，临时文件 + ``os.replace`` 原子写入。
- PIN 码仅接受 4–8 位 ASCII 数字，使用 16 字节随机盐 + PBKDF2-HMAC-SHA256（200,000 次迭代）
  存储哈希，常量时间比对，绝不保存或记录明文 PIN。
- 内存态解锁会话 ``(uid, session_id) -> expires_at``（默认 15 分钟，范围 1–120 分钟）。
- 内存态防暴力破解滑窗限流：每 ``uid`` 在 300 秒内最多连续失败 5 次，超出返回 HTTP 429。
- 可选 macOS Touch ID / Keychain 生物识别令牌：仅保存 SHA-256 哈希，最多保留最新 4 个设备令牌。
"""

from __future__ import annotations

import hashlib
import hmac
import json
import math
import os
import re
import secrets
import threading
import time
from pathlib import Path

PBKDF2_ITERATIONS = 200_000
SALT_BYTES = 16
PIN_MIN_LEN = 4
PIN_MAX_LEN = 8
DEFAULT_AUTO_LOCK_MIN = 15
MIN_AUTO_LOCK_MIN = 1
MAX_AUTO_LOCK_MIN = 120
RATE_LIMIT_MAX_FAILS = 5
RATE_LIMIT_WINDOW_SEC = 300.0
MAX_ITEMS = 500
MAX_BIOMETRIC_TOKENS = 4
MAX_KEY_LEN = 512
MAX_KIND_LEN = 64
MAX_TITLE_LEN = 200
MAX_COVER_LEN = 1000
VAULT_VERSION = 1

ERR_RATE_LIMIT = "尝试次数过多，请 5 分钟后再试"
ERR_LOCKED = "请先解锁隐私保险箱"
ERR_NOT_CONFIGURED = "保险箱尚未设置"
ERR_PIN_FORMAT = "PIN 码需为 4–8 位数字"
ERR_PIN_WRONG = "PIN 码错误"
ERR_OLD_PIN_REQUIRED = "请输入原 PIN 码"
ERR_OLD_PIN_WRONG = "原 PIN 码错误"
ERR_BIOMETRIC_DISABLED = "未启用生物识别解锁"
ERR_BIOMETRIC_WRONG = "生物识别校验失败"

_UID_RE = re.compile(r"^[A-Za-z0-9_@+-]{1,128}$")
_PIN_RE = re.compile(r"^[0-9]{4,8}$")
_CTRL_RE = re.compile(r"[\x00-\x1f\x7f]")
_HEX_PREFIX_ID_RE = re.compile(r"^[ms]([0-9a-f]{4,}(?:-\d{1,2})?)$")
_ITEM_KEY_PREFIXES = ("lib:", "library:", "show:")


class VaultError(Exception):
    """保险箱操作错误，附带建议的 HTTP 状态码（400 / 403 / 429）。"""

    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.message = message
        self.status = int(status)


def _sanitize_uid(uid) -> str:
    if isinstance(uid, bool) or uid is None:
        raise VaultError("无效的用户标识", 400)
    text = str(uid)
    if not _UID_RE.fullmatch(text):
        raise VaultError("无效的用户标识", 400)
    return text


def _norm_session(session_id) -> str:
    if session_id is None:
        return ""
    return str(session_id).strip()


def _valid_pin_format(pin) -> bool:
    return isinstance(pin, str) and bool(_PIN_RE.fullmatch(pin))


def _clamp_auto_lock(value) -> int:
    if isinstance(value, bool) or value is None:
        return DEFAULT_AUTO_LOCK_MIN
    try:
        minutes = int(value)
    except (TypeError, ValueError):
        return DEFAULT_AUTO_LOCK_MIN
    return max(MIN_AUTO_LOCK_MIN, min(MAX_AUTO_LOCK_MIN, minutes))


def _clean_line(value, limit: int) -> str:
    text = _CTRL_RE.sub(" ", str(value or ""))
    return text.strip()[:limit]


def _hash_pin(pin: str, salt: bytes) -> str:
    return hashlib.pbkdf2_hmac(
        "sha256",
        pin.encode("utf-8"),
        salt,
        PBKDF2_ITERATIONS,
    ).hex()


def _verify_pin_hash(pin: str, salt_hex: str, pin_hash_hex: str) -> bool:
    if not _valid_pin_format(pin):
        return False
    if not isinstance(salt_hex, str) or not isinstance(pin_hash_hex, str):
        return False
    try:
        salt = bytes.fromhex(salt_hex)
    except ValueError:
        return False
    if not salt or not pin_hash_hex:
        return False
    computed = _hash_pin(pin, salt)
    return hmac.compare_digest(computed, pin_hash_hex)


def _sha256_hex(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _strip_key_prefix(key: str) -> str:
    bare = key.strip()
    changed = True
    while changed and bare:
        changed = False
        for prefix in _ITEM_KEY_PREFIXES:
            if bare.startswith(prefix):
                bare = bare[len(prefix):].strip()
                changed = True
                break
    match = _HEX_PREFIX_ID_RE.fullmatch(bare)
    if match:
        bare = match.group(1)
    return bare


def expand_item_hashes(key: str, title: str = "") -> set[str]:
    """将保险箱条目的 key/title 展开为覆盖常见前缀/变体的 SHA-256 哈希集合。"""
    out: set[str] = set()
    raw = str(key or "").strip()
    if raw:
        out.add(_sha256_hex(raw))
        bare = _strip_key_prefix(raw)
        if bare:
            for variant in (
                bare,
                f"lib:{bare}",
                f"library:{bare}",
                f"show:{bare}",
                f"m{bare}",
                f"s{bare}",
            ):
                out.add(_sha256_hex(variant))
    t_raw = str(title or "").strip()
    if t_raw:
        out.add(_sha256_hex(t_raw))
        t_collapsed = " ".join(t_raw.split())
        if t_collapsed:
            out.add(_sha256_hex(t_collapsed))
            out.add(_sha256_hex(t_collapsed.lower()))
            out.add(_sha256_hex(t_collapsed.casefold()))
    return out


def _library_show_key(library, name: str) -> str:
    text = str(name or "").strip()
    if not text:
        return ""
    fn = getattr(library, "show_key", None)
    if callable(fn):
        try:
            return str(fn(text))
        except Exception:  # noqa: BLE001
            pass
    return hashlib.sha1(" ".join(text.casefold().split()).encode("utf-8")).hexdigest()[:12]


def _library_meta_entry(library, key: str):
    meta = getattr(library, "meta", None)
    if meta is None or not key:
        return None
    getter = getattr(meta, "get", None)
    if callable(getter):
        try:
            return getter(key)
        except Exception:  # noqa: BLE001
            pass
    all_fn = getattr(meta, "all", None)
    if callable(all_fn):
        try:
            entries = all_fn()
            return entries.get(key) if isinstance(entries, dict) else None
        except Exception:  # noqa: BLE001
            pass
    return None


def _hash_hit(hidden: set[str], value: str) -> bool:
    raw = str(value or "").strip()
    if not raw:
        return False
    if _sha256_hex(raw) in hidden:
        return True
    collapsed = " ".join(raw.split())
    if collapsed and (
        _sha256_hex(collapsed) in hidden
        or _sha256_hex(collapsed.lower()) in hidden
        or _sha256_hex(collapsed.casefold()) in hidden
    ):
        return True
    return False


def is_library_item_hidden(library, hidden_hashes: set[str] | None, item_or_id) -> bool:
    """检查片库条目（或其 ID/key）是否命中保险箱隐藏哈希集合。

    对于剧集（episode）或剧集/分季 key（``s<show_id>`` / ``s<show_id>-<n>`` / ``show:<show_id>``），
    同时解析父剧集 show_id、剧名、分集及豆瓣/TMDB 匹配标题。
    """
    if not hidden_hashes:
        return False
    item = None
    if isinstance(item_or_id, dict):
        item = item_or_id
    elif isinstance(item_or_id, str):
        raw = item_or_id.strip()
        if not raw:
            return False
        if (expand_item_hashes(raw) & hidden_hashes) or _hash_hit(hidden_hashes, raw):
            return True
        bare = _strip_key_prefix(raw)
        if library is not None and bare and callable(getattr(library, "item", None)):
            try:
                found = library.item(bare)
                if isinstance(found, dict):
                    item = found
            except Exception:  # noqa: BLE001
                item = None
        if item is None:
            base_id = bare.partition("-")[0] if bare else ""
            if re.fullmatch(r"[0-9a-f]{12}", base_id):
                if expand_item_hashes(base_id) & hidden_hashes:
                    return True
                if library is not None:
                    meta_keys = [f"s{base_id}"]
                    if bare != base_id:
                        meta_keys.append(f"s{bare}")
                    meta_obj = getattr(library, "meta", None)
                    all_fn = getattr(meta_obj, "all", None) if meta_obj is not None else None
                    if bare == base_id and callable(all_fn):
                        try:
                            all_entries = all_fn()
                            if isinstance(all_entries, dict):
                                prefix = f"s{base_id}-"
                                for mk in all_entries:
                                    if isinstance(mk, str) and mk.startswith(prefix) and mk not in meta_keys:
                                        meta_keys.append(mk)
                        except Exception:  # noqa: BLE001
                            pass
                    for mkey in meta_keys:
                        entry = _library_meta_entry(library, mkey)
                        if isinstance(entry, dict) and entry.get("state") == "matched":
                            for field in ("title", "original"):
                                if _hash_hit(hidden_hashes, str(entry.get(field) or "")):
                                    return True
                    items_fn = getattr(library, "items", None)
                    if callable(items_fn):
                        try:
                            all_items = items_fn() or ()
                        except Exception:  # noqa: BLE001
                            all_items = ()
                        for ep in all_items:
                            if not isinstance(ep, dict):
                                continue
                            ep_show_id = str(ep.get("show_id") or "").strip() or _library_show_key(
                                library, str(ep.get("show") or "")
                            )
                            if ep_show_id == base_id and is_library_item_hidden(library, hidden_hashes, ep):
                                return True
            return False
    else:
        return False

    iid = str(item.get("id") or "").strip()
    if iid:
        for cand in (iid, f"lib:{iid}", f"library:{iid}", f"m{iid}", f"s{iid}", f"show:{iid}"):
            if _sha256_hex(cand) in hidden_hashes:
                return True
    raw_key = str(item.get("key") or "").strip()
    if raw_key and (expand_item_hashes(raw_key) & hidden_hashes):
        return True
    for field in ("title", "name"):
        if _hash_hit(hidden_hashes, str(item.get(field) or "")):
            return True

    show_name = str(item.get("show") or "").strip()
    show_id = str(item.get("show_id") or "").strip()
    if not show_id and show_name:
        show_id = _library_show_key(library, show_name)
    if show_id:
        for cand in (show_id, f"lib:{show_id}", f"library:{show_id}", f"show:{show_id}", f"s{show_id}"):
            if _sha256_hex(cand) in hidden_hashes:
                return True
    if show_name and _hash_hit(hidden_hashes, show_name):
        return True

    if library is not None:
        meta_keys: list[str] = []
        if item.get("kind") == "episode" or show_id:
            if show_id:
                meta_keys.append(f"s{show_id}")
                season = item.get("season")
                if season is not None and not isinstance(season, bool):
                    try:
                        meta_keys.append(f"s{show_id}-{int(season)}")
                    except (TypeError, ValueError):
                        pass
        elif iid:
            meta_keys.append(f"m{iid}")
        for mkey in meta_keys:
            entry = _library_meta_entry(library, mkey)
            if isinstance(entry, dict) and entry.get("state") == "matched":
                for field in ("title", "original"):
                    if _hash_hit(hidden_hashes, str(entry.get(field) or "")):
                        return True
    return False


def _public_item(item: dict) -> dict:
    return {
        "key": str(item.get("key") or ""),
        "kind": str(item.get("kind") or ""),
        "title": str(item.get("title") or ""),
        "cover": str(item.get("cover") or ""),
        "added_at": int(item.get("added_at") or 0),
    }


class VaultStore:
    """线程安全的隐私保险箱存储与会话解锁管理器。

    Args:
        state_dir: 状态根目录；数据落在 ``state_dir / "vault" / f"{uid}.json"``。
        clock: 可选时钟函数，默认 ``time.time``，便于单元测试注入假时钟。

    返回约定：
        - 控制/认证类方法（``setup`` / ``unlock`` / ``disable`` / ``enroll_biometric`` /
          ``unlock_with_biometric``）返回 ``(ok: bool, data_or_error: dict | str, status: int)``。
        - 状态 dict 字段：``{configured, unlocked, count, auto_lock_min, biometric_enabled, lock_in_sec}``。
        - ``enroll_biometric`` 成功时 ``data`` 为 ``{"token": str, "status": dict}``（明文令牌仅返回一次）。
        - 受保护数据操作（``list_items`` / ``add_item`` / ``remove_item``）在未配置或未解锁时
          抛出 ``VaultError(msg, status=403)``。
    """

    def __init__(self, state_dir: Path, clock=time.time):
        self.state_dir = Path(state_dir)
        self.root = self.state_dir / "vault"
        self.clock = clock
        self._lock = threading.RLock()
        self._unlocks: dict[tuple[str, str], float] = {}
        self._failures: dict[str, list[float]] = {}

    # ------------------------------------------------------------ 内部存储与限流

    def _path(self, uid: str) -> Path:
        return self.root / f"{uid}.json"

    def _load_locked(self, uid: str) -> dict | None:
        target = self._path(uid)
        try:
            raw = json.loads(target.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if not isinstance(raw, dict):
            return None
        salt_hex = raw.get("salt_hex")
        pin_hash_hex = raw.get("pin_hash_hex")
        if not isinstance(salt_hex, str) or not salt_hex:
            return None
        if not isinstance(pin_hash_hex, str) or not pin_hash_hex:
            return None
        raw_hashes = raw.get("biometric_hashes")
        bio_hashes = [
            h for h in (raw_hashes if isinstance(raw_hashes, list) else [])
            if isinstance(h, str) and len(h) == 64
        ][-MAX_BIOMETRIC_TOKENS:]
        raw_items = raw.get("items")
        items: list[dict] = []
        seen_keys: set[str] = set()
        for it in (raw_items if isinstance(raw_items, list) else []):
            if not isinstance(it, dict):
                continue
            key = str(it.get("key") or "").strip()
            if not key or key in seen_keys:
                continue
            seen_keys.add(key)
            items.append({
                "key": key,
                "kind": _clean_line(it.get("kind"), MAX_KIND_LEN),
                "title": _clean_line(it.get("title"), MAX_TITLE_LEN),
                "cover": _clean_line(it.get("cover"), MAX_COVER_LEN),
                "added_at": int(it.get("added_at") or 0),
            })
            if len(items) >= MAX_ITEMS:
                break
        return {
            "version": VAULT_VERSION,
            "salt_hex": salt_hex,
            "pin_hash_hex": pin_hash_hex,
            "auto_lock_min": _clamp_auto_lock(raw.get("auto_lock_min")),
            "biometric_hashes": bio_hashes,
            "items": items,
        }

    def _save_locked(self, uid: str, data: dict) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(self.root, 0o700)
        except OSError:
            pass
        target = self._path(uid)
        tmp = target.with_name(f".{target.name}.{os.getpid()}.{threading.get_ident()}.tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(data, handle, ensure_ascii=False)
            os.chmod(tmp, 0o600)
            os.replace(tmp, target)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise

    def _remove_file_locked(self, uid: str) -> None:
        try:
            self._path(uid).unlink()
        except OSError:
            pass

    def _recent_failures_locked(self, uid: str, now: float) -> list[float]:
        raw = self._failures.get(uid) or []
        kept = [t for t in raw if now - t < RATE_LIMIT_WINDOW_SEC]
        if kept:
            self._failures[uid] = kept
        else:
            self._failures.pop(uid, None)
        return kept

    def _is_rate_limited_locked(self, uid: str, now: float) -> bool:
        return len(self._recent_failures_locked(uid, now)) >= RATE_LIMIT_MAX_FAILS

    def _record_failure_locked(self, uid: str, now: float) -> None:
        kept = self._recent_failures_locked(uid, now)
        kept.append(now)
        self._failures[uid] = kept

    def _clear_failures_locked(self, uid: str) -> None:
        self._failures.pop(uid, None)

    def _unlock_remaining_locked(self, uid: str, sid: str, now: float) -> tuple[bool, int]:
        key = (uid, sid)
        expires_at = self._unlocks.get(key)
        if expires_at is None:
            return False, 0
        remaining = expires_at - now
        if remaining <= 0:
            self._unlocks.pop(key, None)
            return False, 0
        return True, int(math.ceil(remaining))

    def _grant_unlock_locked(self, uid: str, sid: str, auto_lock_min: int, now: float) -> None:
        self._unlocks[(uid, sid)] = now + auto_lock_min * 60.0

    def _lock_sessions_locked(self, uid: str, sid: str | None) -> None:
        if sid is None:
            stale = [k for k in self._unlocks if k[0] == uid]
            for k in stale:
                self._unlocks.pop(k, None)
        else:
            self._unlocks.pop((uid, sid), None)

    def _status_locked(self, uid: str, sid: str, data: dict | None, now: float) -> dict:
        if data is None:
            self._lock_sessions_locked(uid, None)
            return {
                "configured": False,
                "unlocked": False,
                "count": 0,
                "auto_lock_min": DEFAULT_AUTO_LOCK_MIN,
                "biometric_enabled": False,
                "lock_in_sec": 0,
            }
        unlocked, lock_in_sec = self._unlock_remaining_locked(uid, sid, now)
        return {
            "configured": True,
            "unlocked": unlocked,
            "count": len(data["items"]),
            "auto_lock_min": data["auto_lock_min"],
            "biometric_enabled": bool(data["biometric_hashes"]),
            "lock_in_sec": lock_in_sec,
        }

    def _require_unlocked_locked(self, uid: str, sid: str, now: float) -> dict:
        data = self._load_locked(uid)
        if data is None:
            self._lock_sessions_locked(uid, None)
            raise VaultError(ERR_NOT_CONFIGURED, 403)
        unlocked, _ = self._unlock_remaining_locked(uid, sid, now)
        if not unlocked:
            raise VaultError(ERR_LOCKED, 403)
        return data

    # ------------------------------------------------------------ 公开接口

    def is_unlocked(self, uid: str, session_id: str) -> bool:
        """检查指定会话当前是否已解锁（且保险箱已配置）。"""
        safe_uid = _sanitize_uid(uid)
        sid = _norm_session(session_id)
        now = float(self.clock())
        with self._lock:
            if self._load_locked(safe_uid) is None:
                self._lock_sessions_locked(safe_uid, None)
                return False
            unlocked, _ = self._unlock_remaining_locked(safe_uid, sid, now)
            return unlocked

    def status(self, uid: str, session_id: str) -> dict:
        """返回保险箱状态摘要；绝不包含明文条目。"""
        safe_uid = _sanitize_uid(uid)
        sid = _norm_session(session_id)
        now = float(self.clock())
        with self._lock:
            data = self._load_locked(safe_uid)
            return self._status_locked(safe_uid, sid, data, now)

    def lock(self, uid: str, session_id: str | None = None) -> dict:
        """锁定保险箱。``session_id is None`` 时锁定该用户的全部会话（老板键 / 全局锁定）。"""
        safe_uid = _sanitize_uid(uid)
        sid = None if session_id is None else _norm_session(session_id)
        now = float(self.clock())
        with self._lock:
            self._lock_sessions_locked(safe_uid, sid)
            data = self._load_locked(safe_uid)
            return self._status_locked(safe_uid, "" if sid is None else sid, data, now)

    def setup(
        self,
        uid: str,
        session_id: str,
        *,
        pin: str,
        old_pin: str | None = None,
        auto_lock_min: int = DEFAULT_AUTO_LOCK_MIN,
    ) -> tuple[bool, dict | str, int]:
        """首次设置或修改 PIN 码。

        - 首次设置立即生效并解锁当前会话。
        - 已配置时修改 PIN 必须校验 ``old_pin``（计入 5 分钟 5 次防爆破限流）。
        - 返回 ``(True, status_dict, 200)`` 或 ``(False, error_message, status_code)``。
        """
        safe_uid = _sanitize_uid(uid)
        sid = _norm_session(session_id)
        now = float(self.clock())
        clamped_min = _clamp_auto_lock(auto_lock_min)
        with self._lock:
            existing = self._load_locked(safe_uid)
            if existing is not None:
                if self._is_rate_limited_locked(safe_uid, now):
                    return False, ERR_RATE_LIMIT, 429
                if old_pin is None or old_pin == "":
                    return False, ERR_OLD_PIN_REQUIRED, 403
                if not _verify_pin_hash(old_pin, existing["salt_hex"], existing["pin_hash_hex"]):
                    self._record_failure_locked(safe_uid, now)
                    return False, ERR_OLD_PIN_WRONG, 403
            if not _valid_pin_format(pin):
                return False, ERR_PIN_FORMAT, 400

            salt = os.urandom(SALT_BYTES)
            data = {
                "version": VAULT_VERSION,
                "salt_hex": salt.hex(),
                "pin_hash_hex": _hash_pin(pin, salt),
                "auto_lock_min": clamped_min,
                "biometric_hashes": list(existing["biometric_hashes"]) if existing else [],
                "items": list(existing["items"]) if existing else [],
            }
            self._save_locked(safe_uid, data)
            self._clear_failures_locked(safe_uid)
            self._grant_unlock_locked(safe_uid, sid, clamped_min, now)
            return True, self._status_locked(safe_uid, sid, data, now), 200

    def unlock(self, uid: str, session_id: str, pin: str) -> tuple[bool, dict | str, int]:
        """使用 PIN 码解锁指定会话。返回 ``(ok, status_or_error, status_code)``。"""
        safe_uid = _sanitize_uid(uid)
        sid = _norm_session(session_id)
        now = float(self.clock())
        with self._lock:
            data = self._load_locked(safe_uid)
            if data is None:
                return False, ERR_NOT_CONFIGURED, 400
            if self._is_rate_limited_locked(safe_uid, now):
                return False, ERR_RATE_LIMIT, 429
            if not _valid_pin_format(pin):
                return False, ERR_PIN_FORMAT, 400
            if not _verify_pin_hash(pin, data["salt_hex"], data["pin_hash_hex"]):
                self._record_failure_locked(safe_uid, now)
                return False, ERR_PIN_WRONG, 403
            self._clear_failures_locked(safe_uid)
            self._grant_unlock_locked(safe_uid, sid, data["auto_lock_min"], now)
            return True, self._status_locked(safe_uid, sid, data, now), 200

    def disable(self, uid: str, pin: str) -> tuple[bool, dict | str, int]:
        """校验 PIN 后停用并清除保险箱文件及该用户的全部解锁会话。"""
        safe_uid = _sanitize_uid(uid)
        now = float(self.clock())
        with self._lock:
            data = self._load_locked(safe_uid)
            if data is None:
                return False, ERR_NOT_CONFIGURED, 400
            if self._is_rate_limited_locked(safe_uid, now):
                return False, ERR_RATE_LIMIT, 429
            if not _valid_pin_format(pin):
                return False, ERR_PIN_FORMAT, 400
            if not _verify_pin_hash(pin, data["salt_hex"], data["pin_hash_hex"]):
                self._record_failure_locked(safe_uid, now)
                return False, ERR_PIN_WRONG, 403
            self._remove_file_locked(safe_uid)
            self._lock_sessions_locked(safe_uid, None)
            self._clear_failures_locked(safe_uid)
            return True, self._status_locked(safe_uid, "", None, now), 200

    def enroll_biometric(self, uid: str, session_id: str) -> tuple[bool, dict | str, int]:
        """在已解锁会话中注册一个生物识别设备令牌。

        仅持久化 SHA-256 哈希（最多保留最新 4 个），返回明文令牌一次：
        ``(True, {"token": token, "status": status_dict}, 200)``。
        未解锁或未配置时返回 ``(False, error_message, 403)``。
        """
        safe_uid = _sanitize_uid(uid)
        sid = _norm_session(session_id)
        now = float(self.clock())
        with self._lock:
            try:
                data = self._require_unlocked_locked(safe_uid, sid, now)
            except VaultError as exc:
                return False, exc.message, exc.status
            token = secrets.token_urlsafe(32)
            hashes = list(data["biometric_hashes"])
            hashes.append(_sha256_hex(token))
            data["biometric_hashes"] = hashes[-MAX_BIOMETRIC_TOKENS:]
            self._save_locked(safe_uid, data)
            return True, {"token": token, "status": self._status_locked(safe_uid, sid, data, now)}, 200

    def clear_biometric(self, uid: str, session_id: str = "", pin: str | None = None) -> dict:
        """清空该用户已保存的全部生物识别令牌哈希并落盘。

        需要当前会话已解锁，或提供正确的 PIN 码（受防爆破限流保护）；否则抛出 ``VaultError(..., 403/429)``。
        """
        safe_uid = _sanitize_uid(uid)
        sid = _norm_session(session_id)
        now = float(self.clock())
        with self._lock:
            data = self._load_locked(safe_uid)
            if data is None:
                return self._status_locked(safe_uid, sid, None, now)
            unlocked, _ = self._unlock_remaining_locked(safe_uid, sid, now)
            if not unlocked:
                if self._is_rate_limited_locked(safe_uid, now):
                    raise VaultError(ERR_RATE_LIMIT, 429)
                if pin is None or pin == "":
                    raise VaultError(ERR_LOCKED, 403)
                if not _valid_pin_format(pin):
                    raise VaultError(ERR_PIN_FORMAT, 400)
                if not _verify_pin_hash(pin, data["salt_hex"], data["pin_hash_hex"]):
                    self._record_failure_locked(safe_uid, now)
                    raise VaultError(ERR_PIN_WRONG, 403)
                self._clear_failures_locked(safe_uid)
            data["biometric_hashes"] = []
            self._save_locked(safe_uid, data)
            return self._status_locked(safe_uid, sid, data, now)

    def forget(self, uid: str) -> None:
        """删除指定用户的保险箱文件并清理内存解锁会话与限流记录。"""
        safe_uid = _sanitize_uid(uid)
        with self._lock:
            self._remove_file_locked(safe_uid)
            self._lock_sessions_locked(safe_uid, None)
            self._clear_failures_locked(safe_uid)

    def unlock_with_biometric(
        self,
        uid: str,
        session_id: str,
        token: str,
    ) -> tuple[bool, dict | str, int]:
        """使用生物识别令牌解锁会话（常量时间比对 SHA-256 哈希，受防爆破限流保护）。"""
        safe_uid = _sanitize_uid(uid)
        sid = _norm_session(session_id)
        now = float(self.clock())
        with self._lock:
            data = self._load_locked(safe_uid)
            if data is None:
                return False, ERR_NOT_CONFIGURED, 400
            if self._is_rate_limited_locked(safe_uid, now):
                return False, ERR_RATE_LIMIT, 429
            stored_hashes = data["biometric_hashes"]
            if not stored_hashes:
                return False, ERR_BIOMETRIC_DISABLED, 403
            if not isinstance(token, str) or not token:
                self._record_failure_locked(safe_uid, now)
                return False, ERR_BIOMETRIC_WRONG, 403
            candidate = _sha256_hex(token)
            matched = False
            for stored in stored_hashes:
                if isinstance(stored, str) and hmac.compare_digest(candidate, stored):
                    matched = True
            if not matched:
                self._record_failure_locked(safe_uid, now)
                return False, ERR_BIOMETRIC_WRONG, 403
            self._clear_failures_locked(safe_uid)
            self._grant_unlock_locked(safe_uid, sid, data["auto_lock_min"], now)
            return True, self._status_locked(safe_uid, sid, data, now), 200

    def all_user_hashes(self, uid: str) -> list[str]:
        """无视当前解锁状态，返回该用户保险箱全部条目的展开 SHA-256 哈希列表（供 Spotlight 防御性过滤）。"""
        safe_uid = _sanitize_uid(uid)
        with self._lock:
            data = self._load_locked(safe_uid)
            if data is None:
                return []
            out: set[str] = set()
            for item in data["items"]:
                out.update(expand_item_hashes(item.get("key") or "", item.get("title") or ""))
            return sorted(out)

    def all_hidden_hashes(
        self,
        *,
        exclude_unlocked_for: tuple[str, str] | None = None,
    ) -> set[str]:
        """合并所有用户保险箱文件中的隐藏条目展开哈希。

        若 ``exclude_unlocked_for=(uid, session_id)`` 且该用户的该会话当前已解锁，
        仅排除该用户自己的保险箱条目（其他用户的隐藏条目依然保持隐藏）。
        """
        now = float(self.clock())
        with self._lock:
            if not self.root.is_dir():
                return set()
            skip_uid: str | None = None
            if exclude_unlocked_for is not None:
                raw_uid, raw_sid = exclude_unlocked_for
                try:
                    ex_uid = _sanitize_uid(raw_uid)
                    ex_sid = _norm_session(raw_sid)
                except VaultError:
                    ex_uid = ""
                    ex_sid = ""
                if ex_uid:
                    ex_data = self._load_locked(ex_uid)
                    if ex_data is not None:
                        unlocked, _ = self._unlock_remaining_locked(ex_uid, ex_sid, now)
                        if unlocked:
                            skip_uid = ex_uid
            out: set[str] = set()
            try:
                entries = list(self.root.glob("*.json"))
            except OSError:
                return out
            for fpath in entries:
                if fpath.name.startswith("."):
                    continue
                if skip_uid is not None and fpath.stem == skip_uid:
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
                for item in raw_items:
                    if not isinstance(item, dict):
                        continue
                    out.update(expand_item_hashes(item.get("key") or "", item.get("title") or ""))
            return out

    def hidden_hashes(self, uid: str, session_id: str) -> list[str]:
        """保险箱已配置且当前会话未解锁时，返回隐藏条目 key 的完整 64 位 SHA-256 列表。

        未配置或已解锁时返回空列表 ``[]``。
        """
        safe_uid = _sanitize_uid(uid)
        sid = _norm_session(session_id)
        now = float(self.clock())
        with self._lock:
            data = self._load_locked(safe_uid)
            if data is None:
                return []
            unlocked, _ = self._unlock_remaining_locked(safe_uid, sid, now)
            if unlocked:
                return []
            out: list[str] = []
            seen: set[str] = set()
            for item in data["items"]:
                key = str(item.get("key") or "").strip()
                if not key:
                    continue
                digest = _sha256_hex(key)
                if digest not in seen:
                    seen.add(digest)
                    out.append(digest)
            return out

    def list_items(self, uid: str, session_id: str) -> list[dict]:
        """返回保险箱全部隐藏条目；未配置或未解锁时抛出 ``VaultError(..., status=403)``。"""
        safe_uid = _sanitize_uid(uid)
        sid = _norm_session(session_id)
        now = float(self.clock())
        with self._lock:
            data = self._require_unlocked_locked(safe_uid, sid, now)
            return [_public_item(it) for it in data["items"]]

    def add_item(
        self,
        uid: str,
        session_id: str,
        *,
        key: str,
        kind: str = "",
        title: str = "",
        cover: str = "",
    ) -> dict:
        """向保险箱添加或更新（按 ``key`` upsert）隐藏条目。

        未配置或未解锁时抛出 ``VaultError(..., status=403)``；
        ``key`` 为空、超长或新条目超出 500 上限时抛出 ``VaultError(..., status=400)``。
        """
        safe_uid = _sanitize_uid(uid)
        sid = _norm_session(session_id)
        norm_key = str(key or "").strip()
        if not norm_key:
            raise VaultError("条目 key 不能为空", 400)
        if len(norm_key) > MAX_KEY_LEN:
            raise VaultError("条目 key 过长", 400)
        now = float(self.clock())
        entry = {
            "key": norm_key,
            "kind": _clean_line(kind, MAX_KIND_LEN),
            "title": _clean_line(title, MAX_TITLE_LEN),
            "cover": _clean_line(cover, MAX_COVER_LEN),
            "added_at": int(now),
        }
        with self._lock:
            data = self._require_unlocked_locked(safe_uid, sid, now)
            for idx, existing in enumerate(data["items"]):
                if existing["key"] == norm_key:
                    data["items"][idx] = entry
                    self._save_locked(safe_uid, data)
                    return _public_item(entry)
            if len(data["items"]) >= MAX_ITEMS:
                raise VaultError(f"保险箱最多保存 {MAX_ITEMS} 条内容", 400)
            data["items"].append(entry)
            self._save_locked(safe_uid, data)
            return _public_item(entry)

    def remove_item(self, uid: str, session_id: str, key: str) -> bool:
        """按 ``key`` 移除隐藏条目。未配置或未解锁时抛出 ``VaultError(..., status=403)``。"""
        safe_uid = _sanitize_uid(uid)
        sid = _norm_session(session_id)
        norm_key = str(key or "").strip()
        now = float(self.clock())
        with self._lock:
            data = self._require_unlocked_locked(safe_uid, sid, now)
            before = len(data["items"])
            data["items"] = [it for it in data["items"] if it["key"] != norm_key]
            if len(data["items"]) == before:
                return False
            self._save_locked(safe_uid, data)
            return True
