"""直播节目单开播提醒（纯标准库）。

数据持久化到 ``<state_dir>/reminders.json``（原子写入，权限 ``0o600``）。
- 按用户隔离（``user_key``），每个用户最多保留 64 条活跃提醒。
- 自动清理过期提醒：``end > start`` 时清理 ``end < now - 3600``；否则清理 ``start + 3600 < now``。
- 按 ``(channel_id, int(start))`` 去重。
"""

from __future__ import annotations

import json
import math
import os
import re
import secrets
import threading
import time
from pathlib import Path

MAX_REMINDERS = 64
MIN_LEAD_MIN = 0
MAX_LEAD_MIN = 30
DEFAULT_LEAD_MIN = 3
PRUNE_GRACE_SEC = 3600
FALLBACK_DURATION_SEC = 600

MAX_CHANNEL_ID_LEN = 64
MAX_CHANNEL_NAME_LEN = 80
MAX_TITLE_LEN = 160

_UID_RE = re.compile(r"[^A-Za-z0-9_.-]")
_CTRL_RE = re.compile(r"[\x00-\x1f\x7f]")


def _clean_uid(uid) -> str:
    raw = str(uid if uid is not None else "default").strip()
    cleaned = _UID_RE.sub("_", raw)[:64]
    return cleaned or "default"


def _clean_str(value, limit: int) -> str:
    if not isinstance(value, str):
        return ""
    return " ".join(_CTRL_RE.sub(" ", value).split())[:limit]


def _clamp_lead(value) -> int:
    if isinstance(value, bool) or value is None:
        return DEFAULT_LEAD_MIN
    try:
        minutes = int(value)
    except (TypeError, ValueError):
        return DEFAULT_LEAD_MIN
    return max(MIN_LEAD_MIN, min(MAX_LEAD_MIN, minutes))


def _parse_ts(value) -> int | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    num = float(value)
    if not math.isfinite(num):
        return None
    return int(num)


def _is_expired(item: dict, now: float) -> bool:
    start = float(item.get("start") or 0)
    end = float(item.get("end") or 0)
    if end > start:
        return end < now - PRUNE_GRACE_SEC
    return start + PRUNE_GRACE_SEC < now


def _is_due(item: dict, now: float) -> bool:
    if item.get("notified"):
        return False
    start = float(item.get("start") or 0)
    end = float(item.get("end") or 0)
    lead_sec = int(item.get("lead_min") or 0) * 60
    window_end = max(end, start + FALLBACK_DURATION_SEC)
    return (start - lead_sec) <= now <= window_end


def _normalize_item(raw) -> dict | None:
    if not isinstance(raw, dict):
        return None
    rem_id = _clean_str(raw.get("id"), 40)
    channel_id = _clean_str(raw.get("channel_id"), MAX_CHANNEL_ID_LEN)
    title = _clean_str(raw.get("title"), MAX_TITLE_LEN)
    start = _parse_ts(raw.get("start"))
    end = _parse_ts(raw.get("end"))
    if not rem_id or not channel_id or not title or start is None or end is None:
        return None
    created_at = _parse_ts(raw.get("created_at"))
    return {
        "id": rem_id,
        "channel_id": channel_id,
        "channel_name": _clean_str(raw.get("channel_name"), MAX_CHANNEL_NAME_LEN),
        "title": title,
        "start": start,
        "end": end,
        "lead_min": _clamp_lead(raw.get("lead_min")),
        "notified": bool(raw.get("notified", False)),
        "created_at": created_at if created_at is not None else 0,
    }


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


class ReminderStore:
    """线程安全的直播节目单开播提醒存储。"""

    def __init__(self, state_dir: Path | str, clock=time.time):
        self.state_dir = Path(state_dir)
        self.path = self.state_dir / "reminders.json"
        self.clock = clock
        self._lock = threading.RLock()
        self._users: dict[str, list[dict]] = {}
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
        for key, value in users.items():
            if not isinstance(value, list):
                continue
            items: list[dict] = []
            for entry in value:
                norm = _normalize_item(entry)
                if norm is not None:
                    items.append(norm)
                if len(items) >= MAX_REMINDERS:
                    break
            self._users[_clean_uid(key)] = items

    def _save_locked(self) -> None:
        _atomic_write_json(self.path, {"version": 1, "users": self._users})

    def _prune_locked(self, key: str, now: float) -> bool:
        items = self._users.get(key)
        if not items:
            return False
        kept = [it for it in items if not _is_expired(it, now)]
        if len(kept) != len(items):
            self._users[key] = kept
            return True
        return False

    def list_all(self, uid) -> dict:
        """返回排序后的全部提醒和当前到期未通知的提醒列表。"""
        now = float(self.clock())
        key = _clean_uid(uid)
        with self._lock:
            pruned = self._prune_locked(key, now)
            if pruned:
                self._save_locked()
            items = sorted(
                self._users.get(key) or [],
                key=lambda x: (int(x["start"]), int(x.get("created_at") or 0), x["id"]),
            )
            items_copy = [dict(x) for x in items]
            due_copy = [dict(x) for x in items if _is_due(x, now)]
            return {"ok": True, "items": items_copy, "due": due_copy}

    def add(
        self,
        uid,
        *,
        channel_id,
        channel_name="",
        title,
        start,
        end,
        lead_min=DEFAULT_LEAD_MIN,
    ) -> dict:
        """新增一条开播提醒；按 ``(channel_id, int(start))`` 去重，拒绝已结束节目。"""
        cid = _clean_str(channel_id, MAX_CHANNEL_ID_LEN)
        if not cid:
            return {"ok": False, "error": "缺少频道编号"}
        clean_title = _clean_str(title, MAX_TITLE_LEN)
        if not clean_title:
            return {"ok": False, "error": "缺少节目标题"}
        start_ts = _parse_ts(start)
        end_ts = _parse_ts(end)
        if start_ts is None or end_ts is None:
            return {"ok": False, "error": "节目时间格式不正确"}

        now = float(self.clock())
        effective_end = end_ts if end_ts > start_ts else (start_ts + FALLBACK_DURATION_SEC)
        if effective_end <= now:
            return {"ok": False, "error": "该节目已经结束"}

        cname = _clean_str(channel_name, MAX_CHANNEL_NAME_LEN)
        lead = _clamp_lead(lead_min)
        key = _clean_uid(uid)

        with self._lock:
            pruned = self._prune_locked(key, now)
            items = self._users.setdefault(key, [])
            for existing in items:
                if existing["channel_id"] == cid and int(existing["start"]) == start_ts:
                    if pruned:
                        self._save_locked()
                    return {"ok": True, "duplicate": True, "item": dict(existing)}
            if len(items) >= MAX_REMINDERS:
                if pruned:
                    self._save_locked()
                return {"ok": False, "error": f"最多同时设置 {MAX_REMINDERS} 条提醒"}

            item = {
                "id": f"rem_{secrets.token_hex(6)}",
                "channel_id": cid,
                "channel_name": cname,
                "title": clean_title,
                "start": start_ts,
                "end": end_ts,
                "lead_min": lead,
                "notified": False,
                "created_at": int(now),
            }
            items.append(item)
            self._save_locked()
            return {"ok": True, "duplicate": False, "item": dict(item)}

    def delete(self, uid, rem_id) -> dict:
        """按 id 删除一条提醒。"""
        rid = _clean_str(rem_id, 40)
        if not rid:
            return {"ok": False, "deleted": False, "error": "缺少提醒编号"}
        now = float(self.clock())
        key = _clean_uid(uid)
        with self._lock:
            pruned = self._prune_locked(key, now)
            items = self._users.get(key) or []
            kept = [it for it in items if it["id"] != rid]
            if len(kept) == len(items):
                if pruned:
                    self._save_locked()
                return {"ok": False, "deleted": False, "error": "提醒不存在"}
            self._users[key] = kept
            self._save_locked()
            return {"ok": True, "deleted": True, "id": rid}

    def ack(self, uid, rem_id) -> dict:
        """将指定提醒标记为已通知（notified=True）。"""
        rid = _clean_str(rem_id, 40)
        if not rid:
            return {"ok": False, "error": "缺少提醒编号"}
        now = float(self.clock())
        key = _clean_uid(uid)
        with self._lock:
            pruned = self._prune_locked(key, now)
            items = self._users.get(key) or []
            for item in items:
                if item["id"] == rid:
                    item["notified"] = True
                    self._save_locked()
                    return {"ok": True, "item": dict(item)}
            if pruned:
                self._save_locked()
            return {"ok": False, "error": "提醒不存在"}

    def forget(self, uid) -> None:
        """删除指定用户的全部开播提醒。"""
        key = _clean_uid(uid)
        with self._lock:
            if self._users.pop(key, None) is not None:
                self._save_locked()
