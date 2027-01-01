"""局域网访客点播台（Milestone 8：#32 LAN Guest Kiosk）。

纯标准库、线程安全的内存态会话与点播队列管理器：
- 每个会话默认且最长有效期 6 小时（MAX_TTL_HOURS = 6）。
- 每个房主最多保留 8 个活跃会话（超出时自动淘汰最早创建的会话）。
- 每个会话最多接收 24 条访客点播请求（MAX_REQUESTS = 24），且带 3 秒冷却限流（REQ_COOLDOWN_S = 3.0）。
- 访客令牌使用 secrets.token_urlsafe(24) 生成，并采用 hmac.compare_digest 常量时间校验。
- 访客接口仅认 Kiosk token，绝不签发 tvs 登录 Cookie，也绝不授予其他 /api/* 访问权限。
"""

from __future__ import annotations

import hmac
import re
import secrets
import threading
import time

MAX_TTL_HOURS = 6
DEFAULT_TTL_HOURS = 6
MAX_SESSIONS_PER_HOST = 8
MAX_REQUESTS = 24
REQ_COOLDOWN_S = 3.0

_CTRL_RE = re.compile(r"[\x00-\x1f\x7f]")
_MAX_LABEL_LEN = 40
_MAX_TITLE_LEN = 120
_MAX_KIND_LEN = 32
_MAX_KEY_LEN = 160
_MAX_GUEST_NAME_LEN = 32
_MAX_TOKEN_LEN = 256


def _norm_uid(uid) -> str:
    if isinstance(uid, bool) or uid is None or uid == "":
        return "default"
    return str(uid)


def _clean_text(value, limit: int) -> str:
    text = _CTRL_RE.sub(" ", str(value or ""))
    return " ".join(text.split())[:limit]


def _clamp_ttl_hours(ttl_hours) -> int:
    if isinstance(ttl_hours, bool) or ttl_hours is None:
        return DEFAULT_TTL_HOURS
    try:
        hours = int(ttl_hours)
    except (TypeError, ValueError):
        return DEFAULT_TTL_HOURS
    return max(1, min(MAX_TTL_HOURS, hours))


def _copy_request(req: dict) -> dict:
    return {
        "id": req["id"],
        "title": req["title"],
        "kind": req["kind"],
        "key": req["key"],
        "guest_name": req["guest_name"],
        "created_at": req["created_at"],
    }


def _public_session(session: dict, *, include_url: bool = True) -> dict:
    reqs = [_copy_request(r) for r in session["requests"]]
    out = {
        "id": session["id"],
        "label": session["label"],
        "created_at": session["created_at"],
        "expires_at": session["expires_at"],
        "request_count": len(reqs),
        "requests": reqs,
    }
    if include_url:
        out["url"] = f"/tv/kiosk?t={session['token']}"
    return out


class KioskStore:
    """线程安全的访客点播台内存态会话存储。"""

    def __init__(self, clock=time.time):
        self.clock = clock
        self._lock = threading.RLock()
        self._sessions: dict[str, dict] = {}

    def _prune_locked(self, now: float) -> None:
        expired = [sid for sid, sess in self._sessions.items() if now >= sess["expires_at"]]
        for sid in expired:
            self._sessions.pop(sid, None)

    def _find_by_token_locked(self, token: str, now: float) -> dict | None:
        if not isinstance(token, str):
            return None
        candidate = token.strip()
        if not candidate or len(candidate) > _MAX_TOKEN_LEN or _CTRL_RE.search(candidate):
            return None
        self._prune_locked(now)
        matched: dict | None = None
        for sess in self._sessions.values():
            if hmac.compare_digest(candidate, sess["token"]):
                matched = sess
        return matched

    def create(
        self,
        host_uid: str | int,
        *,
        label: str = "客厅派对",
        ttl_hours: int = DEFAULT_TTL_HOURS,
    ) -> dict:
        uid = _norm_uid(host_uid)
        safe_label = _clean_text(label, _MAX_LABEL_LEN) or "客厅派对"
        hours = _clamp_ttl_hours(ttl_hours)
        now = float(self.clock())

        with self._lock:
            self._prune_locked(now)
            mine = [s for s in self._sessions.values() if s["host_uid"] == uid]
            if len(mine) >= MAX_SESSIONS_PER_HOST:
                mine.sort(key=lambda s: (s["created_at"], s["id"]))
                to_drop = len(mine) - MAX_SESSIONS_PER_HOST + 1
                for old in mine[:to_drop]:
                    self._sessions.pop(old["id"], None)

            sid = "ks_" + secrets.token_hex(4)
            while sid in self._sessions:
                sid = "ks_" + secrets.token_hex(4)
            token = secrets.token_urlsafe(24)
            session = {
                "id": sid,
                "token": token,
                "host_uid": uid,
                "label": safe_label,
                "created_at": now,
                "expires_at": now + hours * 3600.0,
                "requests": [],
                "last_req_at": 0.0,
            }
            self._sessions[sid] = session
            return {"ok": True, "session": _public_session(session, include_url=True)}

    def list_sessions(self, host_uid: str | int) -> dict:
        uid = _norm_uid(host_uid)
        now = float(self.clock())
        with self._lock:
            self._prune_locked(now)
            mine = [s for s in self._sessions.values() if s["host_uid"] == uid]
            mine.sort(key=lambda s: (-s["created_at"], s["id"]))
            return {"ok": True, "sessions": [_public_session(s, include_url=True) for s in mine]}

    def revoke(self, host_uid: str | int, session_id: str) -> dict:
        uid = _norm_uid(host_uid)
        sid = str(session_id or "").strip()
        if not sid:
            return {"ok": False, "error": "缺少会话编号"}
        now = float(self.clock())
        with self._lock:
            self._prune_locked(now)
            sess = self._sessions.get(sid)
            if sess is None or sess["host_uid"] != uid:
                return {"ok": False, "error": "会话不存在或已过期"}
            self._sessions.pop(sid, None)
            return {"ok": True, "removed": True, "id": sid}

    def forget(self, uid: str | int | None) -> None:
        """移除指定房主创建的全部访客点播台会话。"""
        target = _norm_uid(uid)
        with self._lock:
            gone = [sid for sid, sess in self._sessions.items() if sess["host_uid"] == target]
            for sid in gone:
                self._sessions.pop(sid, None)

    def verify_token(self, token: str) -> dict | None:
        now = float(self.clock())
        with self._lock:
            sess = self._find_by_token_locked(token, now)
            if sess is None:
                return None
            return _public_session(sess, include_url=False)

    def submit_request(
        self,
        token: str,
        *,
        title: str,
        kind: str = "",
        key: str = "",
        guest_name: str = "",
    ) -> tuple[dict, int]:
        now = float(self.clock())
        with self._lock:
            sess = self._find_by_token_locked(token, now)
            if sess is None:
                return {"ok": False, "error": "访客链接无效或已过期"}, 401

            safe_title = _clean_text(title, _MAX_TITLE_LEN)
            if not safe_title:
                return {"ok": False, "error": "请输入想看的片名或频道"}, 400

            if len(sess["requests"]) >= MAX_REQUESTS:
                return {"ok": False, "error": f"点播请求已达上限（{MAX_REQUESTS} 条）"}, 400

            last_req = float(sess["last_req_at"] or 0.0)
            if last_req > 0.0 and (now - last_req) < REQ_COOLDOWN_S:
                return {"ok": False, "error": "点播太频繁，请稍后再试"}, 429

            req = {
                "id": "kr_" + secrets.token_hex(4),
                "title": safe_title,
                "kind": _clean_text(kind, _MAX_KIND_LEN),
                "key": _clean_text(key, _MAX_KEY_LEN),
                "guest_name": _clean_text(guest_name, _MAX_GUEST_NAME_LEN) or "访客",
                "created_at": now,
            }
            sess["requests"].append(req)
            sess["last_req_at"] = now
            return {"ok": True, "request": _copy_request(req)}, 200
