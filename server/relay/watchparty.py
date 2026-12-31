"""一起看房间协调中心（Combo 9）。

纯标准库内存态线程安全实现：
- 6 位大写房间码，字符集排除易混淆字符 ``0O1I``。
- 最多 16 个活跃房间，单房最多 12 人，6 小时空闲自动回收。
- 成员 45 秒轮询超时自动剔除；房主离开或超时后自动顺延移交房主。
- 仅房主可执行 ``sync_state``（非房主返回 403），``seq`` 递增，``rate`` 限幅 ``[0.5, 3.0]``。
- 聊天消息限长（文本 ≤ 120 字，表情 ≤ 8 字），单成员 10 秒最多 8 条（超限 429），
  单房环形缓冲保留最新 100 条。
"""

from __future__ import annotations

import collections
import math
import re
import secrets
import threading
import time

ROOM_CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
ROOM_CODE_LEN = 6
MAX_ROOMS = 16
MAX_MEMBERS_PER_ROOM = 12
ROOM_IDLE_TTL_SEC = 6 * 3600.0
MEMBER_TIMEOUT_SEC = 45.0
MAX_CHAT_MESSAGES = 100
MAX_CHAT_TEXT_LEN = 120
MAX_CHAT_EMOJI_LEN = 8
MAX_NICKNAME_LEN = 40
CHAT_RATE_MAX = 8
CHAT_RATE_WINDOW_SEC = 10.0
MIN_RATE = 0.5
MAX_RATE = 3.0

_ITEM_STR_LIMITS = {
    "key": 300,
    "kind": 64,
    "title": 200,
    "cover": 1000,
    "url": 2000,
    "ep": 64,
}
_CTRL_RE = re.compile(r"[\x00-\x1f\x7f]")


def _norm_code(code) -> str:
    return str(code or "").strip().upper()


def _clean_line(value, limit: int) -> str:
    text = _CTRL_RE.sub(" ", str(value or ""))
    return text.strip()[:limit]


def _clean_float(value, default: float = 0.0) -> float:
    if isinstance(value, bool) or value is None:
        return default
    try:
        num = float(value)
    except (TypeError, ValueError):
        return default
    if not math.isfinite(num):
        return default
    return num


def _clean_item(item) -> dict | None:
    if not isinstance(item, dict):
        return None
    out: dict = {}
    for field, limit in _ITEM_STR_LIMITS.items():
        out[field] = _clean_line(item.get(field), limit)
    out["duration"] = max(0.0, _clean_float(item.get("duration"), 0.0))
    return out


def _copy_state(state: dict) -> dict:
    item = state.get("item")
    return {
        "position": state["position"],
        "paused": state["paused"],
        "rate": state["rate"],
        "item": dict(item) if isinstance(item, dict) else None,
        "updated_at": state["updated_at"],
    }


def _public_member(member: dict, host_id: str) -> dict:
    return {
        "member_id": member["member_id"],
        "user_id": member["user_id"],
        "nickname": member["nickname"],
        "is_host": member["member_id"] == host_id,
        "joined_at": member["joined_at"],
        "last_seen": member["last_seen"],
    }


class WatchPartyHub:
    """线程安全的一起看房间内存协调中心。

    Args:
        clock: 可选时钟函数，默认 ``time.time``，便于单元测试控制超时与限流窗口。
    """

    def __init__(self, clock=time.time):
        self.clock = clock
        self._lock = threading.RLock()
        self._rooms: dict[str, dict] = {}

    # ------------------------------------------------------------ 内部辅助

    def _gen_code_locked(self) -> str:
        while True:
            code = "".join(secrets.choice(ROOM_CODE_ALPHABET) for _ in range(ROOM_CODE_LEN))
            if code not in self._rooms:
                return code

    @staticmethod
    def _gen_member_id(members: dict[str, dict]) -> str:
        while True:
            mid = f"m_{secrets.token_hex(6)}"
            if mid not in members:
                return mid

    @staticmethod
    def _ordered_members(room: dict) -> list[dict]:
        return sorted(room["members"].values(), key=lambda m: (m["joined_seq"], m["member_id"]))

    @classmethod
    def _assign_next_host(cls, room: dict) -> None:
        if not room["members"]:
            room["host_id"] = ""
            return
        if room["host_id"] in room["members"]:
            return
        ordered = cls._ordered_members(room)
        room["host_id"] = ordered[0]["member_id"]

    def _gc_locked(self, now: float) -> None:
        for code in list(self._rooms):
            room = self._rooms[code]
            if now - room["last_active"] >= ROOM_IDLE_TTL_SEC:
                self._rooms.pop(code, None)
                continue
            members = room["members"]
            expired = [
                mid for mid, m in members.items()
                if now - m["last_seen"] >= MEMBER_TIMEOUT_SEC
            ]
            for mid in expired:
                members.pop(mid, None)
                room["chat_times"].pop(mid, None)
            if not members:
                self._rooms.pop(code, None)
                continue
            self._assign_next_host(room)

    @classmethod
    def _room_summary(cls, room: dict) -> dict:
        ordered = cls._ordered_members(room)
        host_id = room["host_id"]
        return {
            "code": room["code"],
            "host_id": host_id,
            "seq": room["seq"],
            "state": _copy_state(room["state"]),
            "member_count": len(ordered),
            "max_members": MAX_MEMBERS_PER_ROOM,
            "members": [_public_member(m, host_id) for m in ordered],
            "created_at": room["created_at"],
            "last_active": room["last_active"],
        }

    # ------------------------------------------------------------ 公开接口

    def create_room(self, user_id, nickname: str, item: dict | None = None) -> dict:
        """创建一起看房间。

        成功返回 ``{"ok": True, "code": code, "member_id": mid, "is_host": True, "room": summary}``；
        房间数达到上限（16）时返回 ``{"ok": False, "error": ..., "status": 429}``。
        """
        now = float(self.clock())
        clean_nick = _clean_line(nickname, MAX_NICKNAME_LEN) or "观众"
        clean_item = _clean_item(item)
        with self._lock:
            self._gc_locked(now)
            if len(self._rooms) >= MAX_ROOMS:
                return {"ok": False, "error": "房间数量已达上限", "status": 429}
            code = self._gen_code_locked()
            mid = f"m_{secrets.token_hex(6)}"
            member = {
                "member_id": mid,
                "user_id": user_id,
                "nickname": clean_nick,
                "joined_at": now,
                "joined_seq": 1,
                "last_seen": now,
            }
            room = {
                "code": code,
                "host_id": mid,
                "seq": 0,
                "msg_seq": 0,
                "join_seq": 1,
                "created_at": now,
                "last_active": now,
                "state": {
                    "position": 0.0,
                    "paused": True,
                    "rate": 1.0,
                    "item": clean_item,
                    "updated_at": now,
                },
                "members": {mid: member},
                "messages": collections.deque(maxlen=MAX_CHAT_MESSAGES),
                "chat_times": {},
            }
            self._rooms[code] = room
            return {
                "ok": True,
                "code": code,
                "member_id": mid,
                "is_host": True,
                "room": self._room_summary(room),
            }

    def join_room(self, code: str, user_id, nickname: str) -> tuple[bool, dict, int]:
        """按房间码（忽略大小写）加入房间。

        房间不存在返回 ``404``，人数已满（12）返回 ``429``。
        """
        norm = _norm_code(code)
        now = float(self.clock())
        clean_nick = _clean_line(nickname, MAX_NICKNAME_LEN) or "观众"
        with self._lock:
            self._gc_locked(now)
            room = self._rooms.get(norm)
            if room is None:
                return False, {"ok": False, "error": "房间不存在或已关闭"}, 404
            if len(room["members"]) >= MAX_MEMBERS_PER_ROOM:
                return False, {"ok": False, "error": "房间人数已满"}, 429
            mid = self._gen_member_id(room["members"])
            room["join_seq"] += 1
            room["members"][mid] = {
                "member_id": mid,
                "user_id": user_id,
                "nickname": clean_nick,
                "joined_at": now,
                "joined_seq": room["join_seq"],
                "last_seen": now,
            }
            room["last_active"] = now
            return (
                True,
                {
                    "ok": True,
                    "code": room["code"],
                    "member_id": mid,
                    "is_host": False,
                    "room": self._room_summary(room),
                },
                200,
            )

    def leave_room(self, code: str, member_id: str) -> dict:
        """离开房间。若房主离开则自动顺延移交房主；若房间为空则自动销毁。"""
        norm = _norm_code(code)
        now = float(self.clock())
        with self._lock:
            self._gc_locked(now)
            room = self._rooms.get(norm)
            if room is None:
                return {"ok": True, "code": norm, "deleted": True, "host_id": None}
            room["members"].pop(member_id, None)
            room["chat_times"].pop(member_id, None)
            if not room["members"]:
                self._rooms.pop(norm, None)
                return {"ok": True, "code": norm, "deleted": True, "host_id": None}
            self._assign_next_host(room)
            room["last_active"] = now
            return {
                "ok": True,
                "code": room["code"],
                "deleted": False,
                "host_id": room["host_id"],
                "room": self._room_summary(room),
            }

    def sync_state(
        self,
        code: str,
        member_id: str,
        *,
        position: float,
        paused: bool,
        rate: float = 1.0,
        item: dict | None = None,
    ) -> tuple[bool, dict, int]:
        """房主同步播放状态。非房主返回 ``403``；递增 ``seq`` 并限幅 ``rate`` 与 ``position``。"""
        norm = _norm_code(code)
        now = float(self.clock())
        with self._lock:
            self._gc_locked(now)
            room = self._rooms.get(norm)
            if room is None:
                return False, {"ok": False, "error": "房间不存在或已关闭"}, 404
            member = room["members"].get(member_id)
            if member is None:
                return False, {"ok": False, "error": "成员不在房间中"}, 403
            if room["host_id"] != member_id:
                return False, {"ok": False, "error": "只有房主可以同步播放状态"}, 403
            safe_pos = max(0.0, _clean_float(position, 0.0))
            safe_rate = max(MIN_RATE, min(MAX_RATE, _clean_float(rate, 1.0)))
            state = room["state"]
            state["position"] = safe_pos
            state["paused"] = bool(paused)
            state["rate"] = safe_rate
            if item is not None:
                state["item"] = _clean_item(item)
            state["updated_at"] = now
            room["seq"] += 1
            member["last_seen"] = now
            room["last_active"] = now
            return (
                True,
                {
                    "ok": True,
                    "code": room["code"],
                    "seq": room["seq"],
                    "state": _copy_state(state),
                    "server_time": now,
                },
                200,
            )

    def send_chat(
        self,
        code: str,
        member_id: str,
        text: str,
        emoji: str = "",
    ) -> tuple[bool, dict, int]:
        """发送聊天弹幕。文本截断至 120 字，表情截断至 8 字，每成员 10 秒最多 8 条（429）。"""
        norm = _norm_code(code)
        clean_text = _clean_line(text, MAX_CHAT_TEXT_LEN)
        clean_emoji = _clean_line(emoji, MAX_CHAT_EMOJI_LEN)
        now = float(self.clock())
        with self._lock:
            self._gc_locked(now)
            room = self._rooms.get(norm)
            if room is None:
                return False, {"ok": False, "error": "房间不存在或已关闭"}, 404
            member = room["members"].get(member_id)
            if member is None:
                return False, {"ok": False, "error": "成员不在房间中"}, 403
            if not clean_text and not clean_emoji:
                return False, {"ok": False, "error": "消息内容不能为空"}, 400
            times = [t for t in room["chat_times"].get(member_id, []) if now - t < CHAT_RATE_WINDOW_SEC]
            if len(times) >= CHAT_RATE_MAX:
                room["chat_times"][member_id] = times
                return False, {"ok": False, "error": "发言过于频繁，请稍后再试"}, 429
            times.append(now)
            room["chat_times"][member_id] = times
            room["msg_seq"] += 1
            msg = {
                "id": room["msg_seq"],
                "member_id": member_id,
                "nickname": member["nickname"],
                "text": clean_text,
                "emoji": clean_emoji,
                "ts": now,
            }
            room["messages"].append(msg)
            member["last_seen"] = now
            room["last_active"] = now
            return True, {"ok": True, "code": room["code"], "message": dict(msg)}, 200

    def poll(
        self,
        code: str,
        member_id: str,
        after_seq: int = 0,
        after_msg: int = 0,
    ) -> tuple[bool, dict, int]:
        """成员心跳与增量拉取状态/消息（仅返回 ``id > after_msg`` 的消息）。"""
        norm = _norm_code(code)
        now = float(self.clock())
        try:
            seq_cursor = int(after_seq)
        except (TypeError, ValueError):
            seq_cursor = 0
        try:
            msg_cursor = int(after_msg)
        except (TypeError, ValueError):
            msg_cursor = 0
        with self._lock:
            self._gc_locked(now)
            room = self._rooms.get(norm)
            if room is None:
                return False, {"ok": False, "error": "房间不存在或已关闭"}, 404
            member = room["members"].get(member_id)
            if member is None:
                return False, {"ok": False, "error": "成员不在房间中或已超时"}, 404
            member["last_seen"] = now
            room["last_active"] = now
            ordered = self._ordered_members(room)
            host_id = room["host_id"]
            messages = [dict(m) for m in room["messages"] if m["id"] > msg_cursor]
            return (
                True,
                {
                    "ok": True,
                    "code": room["code"],
                    "server_time": now,
                    "is_host": member_id == host_id,
                    "host_id": host_id,
                    "seq": room["seq"],
                    "state_changed": room["seq"] > seq_cursor,
                    "state": _copy_state(room["state"]),
                    "members": [_public_member(m, host_id) for m in ordered],
                    "messages": messages,
                },
                200,
            )
