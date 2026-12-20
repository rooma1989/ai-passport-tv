"""局域网一键重连队列：家里的新手机（丢了登录、换了手机）发一个 4 位数字请求，
在已登录的电脑版（或托盘/控制端）点同意后，拿回一个 180 天手机会话。

同时支持多用户（accounts != None）和单用户（accounts == None，使用 state.new_session + state.save）。
只在家庭局域网 IP（回环、RFC1918 私有地址、链路本地，含 ::ffff: 映射）内允许发起。
"""

from __future__ import annotations

import hmac
import ipaddress
import secrets
import threading
import time

from .tickets import Limited, RateLimit, describe_agent

REQUEST_TTL_S = 180
RATE_LIMIT = (6, 600)
MAX_ACTIVE = 10

_RFC1918 = (
    ipaddress.IPv4Network("10.0.0.0/8"),
    ipaddress.IPv4Network("172.16.0.0/12"),
    ipaddress.IPv4Network("192.168.0.0/16"),
)
_IPV6_ULA = ipaddress.IPv6Network("fc00::/7")


def _parse_ip(ip: str | None) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    if not ip or not isinstance(ip, str):
        return None
    text = ip.strip()
    if not text:
        return None
    try:
        addr = ipaddress.ip_address(text)
    except ValueError:
        return None
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        return addr.ipv4_mapped
    return addr


def _normalize_ip(ip: str | None) -> str:
    addr = _parse_ip(ip)
    return str(addr) if addr is not None else (ip or "").strip()


def is_lan_ip(ip: str) -> bool:
    """只允许回环、RFC1918 私有地址或链路本地地址（含 IPv4 映射的 IPv6）。"""
    addr = _parse_ip(ip)
    if addr is None or addr.is_unspecified or addr.is_multicast:
        return False
    if addr.version == 4:
        return addr.is_loopback or addr.is_link_local or any(addr in net for net in _RFC1918)
    return addr.is_loopback or addr.is_link_local or addr in _IPV6_ULA


class LanAuth:
    """局域网一键重连确认队列（内存态，严格一次性领取）。"""

    def __init__(self, accounts=None, state=None, clock=None, ttl_s: int = REQUEST_TTL_S,
                 max_active: int = MAX_ACTIVE):
        self.accounts = accounts
        self.state = state
        if clock is not None:
            self.clock = clock
        elif accounts is not None and getattr(accounts, "clock", None) is not None:
            self.clock = accounts.clock
        else:
            self.clock = time.time
        self.ttl_s = int(ttl_s)
        self.max_active = int(max_active)
        self._lock = threading.Lock()
        self._entries: dict[str, dict] = {}
        self._rate = RateLimit(*RATE_LIMIT, clock=self.clock)

    def _prune_locked(self, now: float) -> None:
        expired = [rid for rid, row in self._entries.items() if row["expires_at"] <= now]
        for rid in expired:
            del self._entries[rid]

    def request(self, ip: str, user_agent: str = "") -> dict:
        """局域网设备发起请求：返回 {req_id, code, secret, expires_in}。"""
        if not is_lan_ip(ip):
            raise PermissionError("仅限家庭局域网内使用")
        norm_ip = _normalize_ip(ip)
        if not self._rate.hit(norm_ip):
            raise Limited("请求太频繁，请过几分钟再试")
        now = self.clock()
        with self._lock:
            self._prune_locked(now)
            active = sum(1 for row in self._entries.values() if row["state"] == "pending")
            if active >= self.max_active:
                raise Limited("等待确认的请求太多了，请稍后再试")
            req_id = secrets.token_urlsafe(18)
            code = f"{secrets.randbelow(10000):04d}"
            secret = secrets.token_urlsafe(24)
            device = describe_agent(user_agent)
            self._entries[req_id] = {
                "req_id": req_id,
                "code": code,
                "secret": secret,
                "device": device,
                "user_agent": (user_agent or "")[:160],
                "ip": norm_ip,
                "created_at": now,
                "expires_at": now + self.ttl_s,
                "state": "pending",
                "token": None,
            }
        return {"req_id": req_id, "code": code, "secret": secret, "expires_in": self.ttl_s}

    def pending(self) -> list[dict]:
        """待电脑端确认的请求列表（绝不返回 secret 或 token）。"""
        now = self.clock()
        with self._lock:
            self._prune_locked(now)
            rows = [
                {
                    "req_id": row["req_id"],
                    "code": row["code"],
                    "device": row["device"],
                    "ip": row["ip"],
                    "expires_in": max(0, int(row["expires_at"] - now)),
                }
                for row in sorted(self._entries.values(), key=lambda item: item["created_at"])
                if row["state"] == "pending"
            ]
        return rows

    def decide(self, req_id: str, accept: bool, approver_user_id: int | None = None,
               approver_ip: str = "") -> dict:
        """电脑端同意或拒绝请求。同意时签发 180 天手机会话。"""
        now = self.clock()
        with self._lock:
            self._prune_locked(now)
            row = self._entries.get(req_id)
            if row is None:
                return {"ok": False, "error": "请求不存在或已过期"}
            if row["state"] != "pending":
                return {"ok": False, "error": "这个请求已经处理过了"}
            if not accept:
                row["state"] = "rejected"
                if self.accounts is not None:
                    uid = approver_user_id if approver_user_id is not None else self.accounts.admin_id()
                    self.accounts.audit("login.lan_reject", uid, approver_ip, "user",
                                        str(uid or ""), f"ip={row['ip']} {row['device']}")
                return {"ok": True, "state": "rejected"}

            if self.accounts is not None:
                uid = approver_user_id if approver_user_id is not None else self.accounts.admin_id()
                if uid is None:
                    return {"ok": False, "error": "没有可用的管理员账号"}
                user = self.accounts.user(uid)
                if user is None or user["status"] != "active":
                    return {"ok": False, "error": "账号不可用"}
                token = self.accounts.new_session(uid, "phone", user_agent=row["user_agent"], ip=row["ip"])
                self.accounts.audit("login.lan_approve", uid, approver_ip, "user", str(uid),
                                    f"ip={row['ip']} {row['device']}")
            elif self.state is not None:
                token = self.state.new_session(now)
                self.state.save()
            else:
                return {"ok": False, "error": "服务端未配置会话存储"}

            row["state"] = "approved"
            row["token"] = token
            return {"ok": True, "state": "approved"}

    def poll(self, req_id: str, secret: str) -> dict:
        """手机端轮询结果；核对 secret，approved 仅在首次领取时返回 token 并立即销毁记录。"""
        if not req_id or not isinstance(req_id, str) or not secret or not isinstance(secret, str):
            return {"state": "expired"}
        now = self.clock()
        with self._lock:
            row = self._entries.get(req_id)
            if row is None or not hmac.compare_digest(row["secret"], secret):
                return {"state": "expired"}
            if row["expires_at"] <= now:
                del self._entries[req_id]
                return {"state": "expired"}
            state = row["state"]
            if state == "pending":
                return {"state": "pending", "expires_in": max(0, int(row["expires_at"] - now))}
            if state == "rejected":
                return {"state": "rejected"}
            if state == "approved":
                token = row["token"]
                del self._entries[req_id]
                return {"state": "approved", "token": token}
        return {"state": "expired"}
