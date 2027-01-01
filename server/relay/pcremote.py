"""手机遥控电脑播放器（PC Remote Bridge）：让手机遥控页把这台电脑/Mac 当成一台可控制的播放设备。

电脑客户端（console.js）每隔几秒报一次状态与心跳（POST /api/pc/state）并长轮询收指令（GET /api/pc/poll）；
手机遥控（remote.html）选定电脑后，从 /api/state 的 pc 字段读状态，并用 POST /api/pc/command 发指令。
只用标准库、线程安全；按用户隔离（user_key）。
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
import re
import threading
import time
from typing import Any

STALE_S = 25.0
MAX_WAIT_S = 20.0
MAX_COMMANDS = 32
ALLOWED_ACTIONS = frozenset({
    "play", "open_cn", "pause", "resume", "toggle", "seek", "next", "previous",
    "ch_up", "ch_down", "volume", "stop", "fullscreen", "big", "pip", "pin", "mute", "rate",
    "queue_add", "queue_play", "search",
})


def _num(val: Any, default: float = 0.0) -> float:
    if isinstance(val, (int, float)) and not isinstance(val, bool):
        return float(val)
    return default


def _int(val: Any, default: int = 0) -> int:
    if isinstance(val, int) and not isinstance(val, bool):
        return val
    if isinstance(val, float) and val.is_integer():
        return int(val)
    return default


def _str(val: Any, limit: int = 160) -> str:
    if not isinstance(val, str):
        return ""
    return val.strip()[:limit]


_CLIENT_RE = re.compile(r"[^A-Za-z0-9_-]")


def _clean_client_id(val: Any) -> str:
    if not isinstance(val, str):
        return "pc"
    cleaned = _CLIENT_RE.sub("", val.strip())[:40]
    return cleaned or "pc"


def _clean_kind(val: Any) -> str:
    return "phone" if val == "phone" else "pc"


def _sanitize_state(raw: Any, now: float) -> dict[str, Any]:
    if not isinstance(raw, dict):
        return {"playing": False, "queue": [], "updated_at": now}
    vol = max(0, min(100, _int(raw.get("volume"), 100)))
    pos = max(0.0, _num(raw.get("position"), 0.0))
    dur = max(0.0, _num(raw.get("duration"), 0.0))
    raw_rate = _num(raw.get("rate"), 1.0)
    rate = round(max(0.5, min(3.0, raw_rate if raw_rate > 0 else 1.0)), 2)
    mode = raw.get("mode") if raw.get("mode") in ("idle", "live", "video") else ("live" if raw.get("channel") else "idle")
    raw_queue = raw.get("queue")
    queue: list[dict[str, Any]] = []
    if isinstance(raw_queue, list):
        for x in raw_queue:
            if not isinstance(x, dict):
                continue
            queue.append({
                "title": _str(x.get("title"), 120),
                "subtitle": _str(x.get("subtitle"), 80),
                "index": max(0, _int(x.get("index"), 0)),
                "active": bool(x.get("active")),
            })
            if len(queue) >= 15:
                break
    return {
        "playing": bool(raw.get("playing")),
        "paused": bool(raw.get("paused")),
        "mode": mode,
        "key": _str(raw.get("key"), 160),
        "library": _str(raw.get("library"), 64),
        "channel": _str(raw.get("channel"), 32),
        "n": max(0, _int(raw.get("n"), 0)),
        "name": _str(raw.get("name"), 120),
        "group": _str(raw.get("group"), 60),
        "title": _str(raw.get("title"), 200),
        "subtitle": _str(raw.get("subtitle"), 200),
        "position": pos,
        "duration": dur,
        "seekable": bool(raw.get("seekable")),
        "volume": vol,
        "muted": bool(raw.get("muted")),
        "fullscreen": bool(raw.get("fullscreen")),
        "big": bool(raw.get("big")),
        "cn": bool(raw.get("cn")),
        "site": _str(raw.get("site"), 16) if raw.get("site") in ("qq", "youku", "iqiyi", "mgtv") else "",
        "pip": bool(raw.get("pip")),
        "pinned": bool(raw.get("pinned")),
        "rate": rate,
        "episode": max(0, _int(raw.get("episode"), 0)),
        "total": max(0, _int(raw.get("total"), 0)),
        "queue": queue,
        "updated_at": now,
    }


@dataclass
class _Entry:
    client_id: str = "pc"
    kind: str = "pc"
    last_seen: float = 0.0
    name: str = "这台电脑"
    state: dict[str, Any] = field(default_factory=lambda: {"playing": False})
    seq: int = 0
    commands: deque[dict[str, Any]] = field(default_factory=lambda: deque(maxlen=MAX_COMMANDS))


class PcRemoteBridge:
    """线程安全的桌面/手机播放端状态缓存与指令队列（按 user_key 与 client_id 隔离）。"""

    def __init__(self, clock=time.time) -> None:
        self._clock = clock
        self._lock = threading.Lock()
        self._cond = threading.Condition(self._lock)
        self._entries: dict[str, dict[str, _Entry]] = {}

    def _entry(self, user_key: str, client_id: str = "pc", kind: str | None = None, now: float | None = None) -> _Entry:
        cid = _clean_client_id(client_id)
        bucket = self._entries.setdefault(user_key, {})
        if now is not None:
            stale = [xid for xid, x in bucket.items() if xid != "pc" and xid != cid and x.last_seen > 0.0 and (now - x.last_seen) > STALE_S * 10]
            for xid in stale:
                bucket.pop(xid, None)
        entry = bucket.get(cid)
        if entry is None:
            k = _clean_kind(kind if kind is not None else ("pc" if cid == "pc" else "phone"))
            entry = _Entry(client_id=cid, kind=k, name="手机" if k == "phone" else "这台电脑")
            bucket[cid] = entry
        elif kind is not None:
            entry.kind = _clean_kind(kind)
        return entry

    def _is_online(self, entry: _Entry, now: float) -> bool:
        return entry.last_seen > 0.0 and (now - entry.last_seen) <= STALE_S

    def _primary_pc_locked(self, bucket: dict[str, _Entry], now: float) -> _Entry | None:
        if "pc" in bucket and bucket["pc"].kind == "pc" and self._is_online(bucket["pc"], now):
            return bucket["pc"]
        pcs = [e for e in bucket.values() if e.kind == "pc"]
        if not pcs:
            return None
        online_pcs = [e for e in pcs if self._is_online(e, now)]
        if online_pcs:
            return max(online_pcs, key=lambda e: e.last_seen)
        if "pc" in bucket and bucket["pc"].kind == "pc":
            return bucket["pc"]
        return pcs[0]

    def _status_locked(self, entry: _Entry, now: float) -> dict[str, Any]:
        online = self._is_online(entry, now)
        name = entry.name or ("手机" if entry.kind == "phone" else "这台电脑")
        if not online:
            return {"online": False, "name": name, "state": {"playing": False}}
        return {"online": True, "name": name, "state": dict(entry.state)}

    def heartbeat(
        self,
        user_key: str,
        name: str = "",
        state: dict[str, Any] | None = None,
        client_id: str = "pc",
        kind: str | None = None,
    ) -> dict[str, Any]:
        now = float(self._clock())
        clean_name = _str(name, 40)
        with self._cond:
            entry = self._entry(user_key, client_id=client_id, kind=kind, now=now)
            entry.last_seen = now
            if clean_name:
                entry.name = clean_name
            if state is not None:
                entry.state = _sanitize_state(state, now)
            return self._status_locked(entry, now)

    def poll(
        self,
        user_key: str,
        after_id: int = 0,
        wait_s: float = 15.0,
        name: str = "",
        client_id: str = "pc",
        kind: str | None = None,
    ) -> dict[str, Any]:
        now = float(self._clock())
        clean_name = _str(name, 40)
        wait_clamped = min(max(0.0, float(wait_s)), MAX_WAIT_S)
        deadline = time.monotonic() + wait_clamped
        with self._cond:
            entry = self._entry(user_key, client_id=client_id, kind=kind, now=now)
            entry.last_seen = now
            if clean_name:
                entry.name = clean_name
            while True:
                pending = [dict(c) for c in entry.commands if c["id"] > after_id]
                if pending or wait_clamped <= 0.0:
                    return {"ok": True, "seq": entry.seq, "commands": pending}
                remaining = deadline - time.monotonic()
                if remaining <= 0.0:
                    return {"ok": True, "seq": entry.seq, "commands": []}
                self._cond.wait(timeout=remaining)

    def enqueue(
        self,
        user_key: str,
        action: str,
        payload: dict[str, Any] | None = None,
        client_id: str | None = None,
    ) -> dict[str, Any]:
        if not isinstance(action, str) or action not in ALLOWED_ACTIONS:
            return {"ok": False, "error": "不支持的操作"}
        clean_payload = dict(payload) if isinstance(payload, dict) else {}
        if action == "search":
            query = _str(clean_payload.get("query"), 120)
            if not query:
                return {"ok": False, "error": "搜索词不能为空"}
            auto_play = bool(clean_payload.get("auto_play")) if "auto_play" in clean_payload else False
            clean_payload = {"query": query, "auto_play": auto_play}
        now = float(self._clock())
        with self._cond:
            bucket = self._entries.get(user_key) or {}
            if isinstance(client_id, str) and client_id.strip():
                entry = bucket.get(_clean_client_id(client_id))
                if entry is None or not self._is_online(entry, now):
                    return {"ok": False, "reason": "offline", "error": "这台设备没在线"}
            else:
                entry = self._primary_pc_locked(bucket, now)
                if entry is None or not self._is_online(entry, now):
                    return {
                        "ok": False,
                        "reason": "offline",
                        "error": "电脑客户端没打开或已离线，请先在电脑上打开小鼠电视",
                    }
            entry.seq += 1
            cmd = {"id": entry.seq, "action": action, "payload": clean_payload, "at": now}
            entry.commands.append(cmd)
            self._cond.notify_all()
            return {"ok": True, "id": entry.seq, "at": now}

    def status(self, user_key: str) -> dict[str, Any]:
        now = float(self._clock())
        with self._cond:
            bucket = self._entries.get(user_key)
            if not bucket:
                return {"online": False, "name": "这台电脑", "state": {"playing": False}, "clients": []}
            primary = self._primary_pc_locked(bucket, now)
            out = self._status_locked(primary, now) if primary is not None else {
                "online": False, "name": "这台电脑", "state": {"playing": False}
            }
            out["clients"] = [
                {
                    "id": e.client_id,
                    "kind": e.kind,
                    "name": e.name or ("手机" if e.kind == "phone" else "这台电脑"),
                    "online": True,
                    "state": dict(e.state),
                }
                for e in sorted(
                    (x for x in bucket.values() if self._is_online(x, now)),
                    key=lambda x: (0 if x.kind == "pc" else 1, -x.last_seen),
                )
            ]
            return out
