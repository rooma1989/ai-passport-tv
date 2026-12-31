"""网盘自动追更规则（PanSou 自动追更）。

只在自建 / 电脑客户端提供；云端、访客和未登录请求一律 404。数据按用户存在数据目录的
watch-rules/<用户 id>.json（目录 0700、文件 0600，原子写入）。

    GET  /api/watchrules         规则列表 + 未读新资源总数 total_new
    POST /api/watchrules/create  {"name", "query", "platform"?, "quality"?, "interval_hours"?}
    POST /api/watchrules/update  {"id", "name"?, "query"?, "platform"?, "quality"?, "interval_hours"?, "enabled"?}
    POST /api/watchrules/delete  {"id": "wr_..."}
    POST /api/watchrules/run     {"id"?}  立即检查指定规则或全部到期规则（受 max_rules 限制）
    POST /api/watchrules/ack     {"id": "wr_..."}  清零 new_count
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import threading
import time
import urllib.parse
from pathlib import Path

PREFIX = "/api/watchrules"
MAX_RULES = 30
MAX_SEEN = 200
MAX_HITS = 15
MAX_BODY_BYTES = 32 * 1024
MAX_NAME_LEN = 60
MAX_QUERY_LEN = 80
MAX_PLATFORM_LEN = 24
MAX_TITLE_LEN = 160
MAX_TAGS = 8
MAX_LINKS = 4
MIN_INTERVAL_HOURS = 6
MAX_INTERVAL_HOURS = 168
DEFAULT_INTERVAL_HOURS = 12
INITIAL_DELAY_S = 120.0
POLL_INTERVAL_S = 900.0
CYCLE_MAX_RULES = 3
CYCLE_GAP_S = 2.0
FIRST_CHECK_NEW_CAP = 5

ALLOWED_QUALITIES = ("", "4K", "1080P")
_RULE_ID_RE = re.compile(r"^wr_[0-9a-f]{8}$")
_SAFE_PLAT_RE = re.compile(r"^[a-z0-9_-]{1,24}$")
_CTRL_RE = re.compile(r"[\x00-\x1f\x7f]")
_RE_4K_TITLE = re.compile(r"4k|2160p|原盘|remux", re.IGNORECASE)
_RE_1080P_TITLE = re.compile(r"4k|2160p|1080p|(?<![a-z])bd(?![a-z])|web[-_ ]?dl", re.IGNORECASE)


# ---------------------------------------------------------------- 校验与规范化

def _clean_line(value, limit: int) -> str:
    text = _CTRL_RE.sub(" ", str(value or ""))
    return " ".join(text.split())[:limit]


def _clean_name(value) -> tuple[str | None, str]:
    if not isinstance(value, str):
        return None, "规则名称格式不对"
    name = _clean_line(value, MAX_NAME_LEN)
    if not name:
        return None, "规则名称不能为空"
    return name, ""


def _clean_query(value) -> tuple[str | None, str]:
    if not isinstance(value, str):
        return None, "搜索关键词格式不对"
    query = _clean_line(value, MAX_QUERY_LEN)
    if not query:
        return None, "搜索关键词不能为空"
    return query, ""


def _clean_platform(value) -> str:
    if value is None:
        return ""
    plat = str(value).strip().lower()
    if not plat or not _SAFE_PLAT_RE.match(plat):
        return ""
    return plat[:MAX_PLATFORM_LEN]


def _clean_quality(value, strict: bool = False) -> tuple[str | None, str]:
    if value is None or value == "":
        return "", ""
    if not isinstance(value, str):
        return (None, "清晰度筛选格式不对") if strict else ("", "")
    upper = value.strip().upper()
    if upper in ALLOWED_QUALITIES:
        return upper, ""
    if strict:
        return None, "清晰度筛选只支持不限、4K 或 1080P"
    return "", ""


def _clamp_interval(value) -> int:
    if value is None or isinstance(value, bool):
        return DEFAULT_INTERVAL_HOURS
    try:
        hours = int(value)
    except (TypeError, ValueError):
        return DEFAULT_INTERVAL_HOURS
    if hours < MIN_INTERVAL_HOURS:
        return MIN_INTERVAL_HOURS
    if hours > MAX_INTERVAL_HOURS:
        return MAX_INTERVAL_HOURS
    return hours


def _safe_link_url(value) -> str:
    text = str(value or "").strip()
    if not text or len(text) > 1000 or _CTRL_RE.search(text):
        return ""
    if any(ch.isspace() for ch in text):
        return ""
    low = text.lower()
    if low.startswith(("magnet:?", "ed2k://")):
        return text
    if low.startswith(("http://", "https://")):
        try:
            parts = urllib.parse.urlsplit(text)
        except ValueError:
            return ""
        if parts.scheme in ("http", "https") and parts.netloc:
            return text
    return ""


def _matches_quality(item: dict, quality: str) -> bool:
    q = str(quality or "").strip().upper()
    if not q:
        return True
    if not isinstance(item, dict):
        return False
    raw_tags = item.get("tags")
    tags_upper = {str(t).strip().upper() for t in raw_tags if isinstance(t, str)} if isinstance(raw_tags, list) else set()
    title = str(item.get("title") or "")
    if q == "4K":
        return "4K" in tags_upper or bool(_RE_4K_TITLE.search(title))
    if q == "1080P":
        return "4K" in tags_upper or "1080P" in tags_upper or bool(_RE_1080P_TITLE.search(title))
    return True


def _item_key(item: dict) -> str:
    if not isinstance(item, dict):
        return ""
    for field in ("token", "id"):
        raw = str(item.get(field) or "").strip()
        if raw:
            return raw if len(raw) <= 256 else "h:" + hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]
    links = item.get("links")
    if isinstance(links, list):
        for lk in links:
            if isinstance(lk, dict):
                url = str(lk.get("url") or "").strip()
                if url:
                    return url if len(url) <= 256 else "h:" + hashlib.sha256(url.encode("utf-8")).hexdigest()[:32]
    return ""


def _sanitize_links(raw_links) -> list[dict]:
    if not isinstance(raw_links, list):
        return []
    out: list[dict] = []
    for lk in raw_links:
        if len(out) >= MAX_LINKS:
            break
        if not isinstance(lk, dict):
            continue
        url = _safe_link_url(lk.get("url"))
        if not url:
            continue
        plat = _clean_platform(lk.get("platform"))
        out.append({
            "platform": plat,
            "platform_label": _clean_line(lk.get("platform_label") or plat.upper() or "网盘", 24),
            "url": url,
            "passcode": _clean_line(lk.get("passcode") or "", 40),
        })
    return out


def _sanitize_hit(item: dict) -> dict:
    raw_tags = item.get("tags")
    tags = []
    if isinstance(raw_tags, list):
        for tag in raw_tags:
            if len(tags) >= MAX_TAGS:
                break
            cleaned = _clean_line(tag, 20)
            if cleaned:
                tags.append(cleaned)
    raw_score = item.get("score")
    if isinstance(raw_score, bool) or not isinstance(raw_score, (int, float)):
        score: int | float = 0
    else:
        score = round(float(raw_score), 1)
    plat = _clean_platform(item.get("platform"))
    return {
        "id": _clean_line(item.get("id") or _item_key(item), 200),
        "title": _clean_line(item.get("title") or "", MAX_TITLE_LEN),
        "platform": plat,
        "platform_label": _clean_line(item.get("platform_label") or plat.upper() or "网盘", 24),
        "tags": tags,
        "score": score,
        "datetime": _clean_line(item.get("datetime") or "", 40),
        "token": _clean_line(item.get("token") or "", 256),
        "links": _sanitize_links(item.get("links")),
    }


def _new_rule_id(existing_ids: set[str]) -> str:
    while True:
        rid = f"wr_{secrets.token_hex(4)}"
        if rid not in existing_ids:
            return rid


def _public_rule(rule: dict) -> dict:
    return {
        "id": rule["id"],
        "name": rule["name"],
        "query": rule["query"],
        "platform": rule.get("platform") or "",
        "quality": rule.get("quality") or "",
        "interval_hours": _clamp_interval(rule.get("interval_hours")),
        "enabled": bool(rule.get("enabled", True)),
        "last_check": int(rule.get("last_check") or 0),
        "new_count": max(0, int(rule.get("new_count") or 0)),
        "seen_ids": list(rule.get("seen_ids") or [])[:MAX_SEEN],
        "last_hits": [dict(h) for h in (rule.get("last_hits") or [])[:MAX_HITS]],
    }


def _clean_seen_ids(raw) -> list[str]:
    if not isinstance(raw, list):
        return []
    out, seen = [], set()
    for val in raw:
        if len(out) >= MAX_SEEN:
            break
        key = str(val or "").strip()
        if not key or len(key) > 256 or key in seen:
            continue
        seen.add(key)
        out.append(key)
    return out


# ---------------------------------------------------------------- 存储（watch-rules/<用户 id>.json）

class Store:
    """watch-rules/<用户 id>.json：{"user", "rules": [...]}。目录 0700、文件 0600。"""

    def __init__(self, root: Path):
        self.root = Path(root)
        self.lock = threading.RLock()

    def path(self, user: int) -> Path:
        return self.root / f"{int(user)}.json"

    def users(self) -> list[int]:
        with self.lock:
            if not self.root.is_dir():
                return []
            ids: list[int] = []
            try:
                entries = sorted(os.scandir(self.root), key=lambda e: e.name)
            except OSError:
                return []
            for entry in entries:
                if not entry.is_file(follow_symlinks=False) or not entry.name.endswith(".json"):
                    continue
                stem = entry.name[:-5]
                if stem.isdigit():
                    ids.append(int(stem))
            return ids

    def load(self, user: int) -> dict:
        with self.lock:
            try:
                data = json.loads(self.path(user).read_text(encoding="utf-8"))
            except (OSError, ValueError):
                data = {}
            if not isinstance(data, dict) or data.get("user") != int(user):
                data = {}
            raw_rules = data.get("rules") if isinstance(data.get("rules"), list) else []
            cleaned = []
            seen_rule_ids: set[str] = set()
            for r in raw_rules:
                if len(cleaned) >= MAX_RULES:
                    break
                if not isinstance(r, dict):
                    continue
                rid = str(r.get("id") or "")
                if not _RULE_ID_RE.match(rid) or rid in seen_rule_ids:
                    continue
                name = _clean_line(r.get("name") or "", MAX_NAME_LEN)
                query = _clean_line(r.get("query") or "", MAX_QUERY_LEN)
                if not name or not query:
                    continue
                quality, _ = _clean_quality(r.get("quality"), strict=False)
                raw_hits = r.get("last_hits") if isinstance(r.get("last_hits"), list) else []
                hits = [_sanitize_hit(h) for h in raw_hits if isinstance(h, dict)][:MAX_HITS]
                seen_rule_ids.add(rid)
                cleaned.append({
                    "id": rid,
                    "name": name,
                    "query": query,
                    "platform": _clean_platform(r.get("platform")),
                    "quality": quality or "",
                    "interval_hours": _clamp_interval(r.get("interval_hours")),
                    "enabled": bool(r.get("enabled", True)),
                    "last_check": max(0, int(r.get("last_check") or 0)),
                    "new_count": max(0, int(r.get("new_count") or 0)),
                    "seen_ids": _clean_seen_ids(r.get("seen_ids")),
                    "last_hits": hits,
                })
            return {"user": int(user), "rules": cleaned}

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

class WatchRules:
    def __init__(self, relay, root: Path, clock=time.time, start: bool = True,
                 sleep=time.sleep, initial_delay: float = INITIAL_DELAY_S,
                 poll_interval: float = POLL_INTERVAL_S):
        self.relay = relay
        self.store = Store(root)
        self.clock = clock
        self._sleep = sleep
        self._initial_delay = float(initial_delay)
        self._poll_interval = float(poll_interval)
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        if start:
            self._thread = threading.Thread(target=self._loop, name="watchrules", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _loop(self) -> None:
        if self._stop.wait(self._initial_delay):
            return
        while not self._stop.is_set():
            try:
                self._run_all_due(max_rules=CYCLE_MAX_RULES, gap_s=CYCLE_GAP_S)
            except Exception as error:  # noqa: BLE001
                try:
                    self.relay.log(f"追更后台检查出错：{type(error).__name__}")
                except Exception:  # noqa: BLE001
                    pass
            if self._stop.wait(self._poll_interval):
                return

    def _run_all_due(self, max_rules: int = CYCLE_MAX_RULES, gap_s: float = CYCLE_GAP_S) -> tuple[int, int]:
        remaining = max(0, int(max_rules))
        total_checked = 0
        total_new = 0
        if remaining == 0:
            return 0, 0
        for uid in self.store.users():
            if self._stop.is_set() or remaining <= 0:
                break
            checked, new_found = self.run_due(uid, max_rules=remaining, gap_s=gap_s)
            total_checked += checked
            total_new += new_found
            remaining -= checked
        return total_checked, total_new

    def _list_payload(self, user: int) -> dict:
        data = self.store.load(user)
        rules = [_public_rule(r) for r in data["rules"]]
        return {"ok": True, "rules": rules, "total_new": sum(r["new_count"] for r in rules)}

    def list_rules(self, caller) -> dict:
        return self._list_payload(caller.user)

    def create(self, caller, body: dict) -> dict:
        name, err = _clean_name(body.get("name"))
        if name is None:
            return {"ok": False, "error": err}
        query, err = _clean_query(body.get("query"))
        if query is None:
            return {"ok": False, "error": err}
        quality, err = _clean_quality(body.get("quality"), strict=True)
        if quality is None:
            return {"ok": False, "error": err}
        platform = _clean_platform(body.get("platform"))
        interval_hours = _clamp_interval(body.get("interval_hours"))
        outcome: dict = {}

        def change(data: dict) -> None:
            if len(data["rules"]) >= MAX_RULES:
                outcome["error"] = f"最多只能创建 {MAX_RULES} 条追更规则"
                return
            existing = {r["id"] for r in data["rules"]}
            rule = {
                "id": _new_rule_id(existing),
                "name": name,
                "query": query,
                "platform": platform,
                "quality": quality,
                "interval_hours": interval_hours,
                "enabled": True,
                "last_check": 0,
                "new_count": 0,
                "seen_ids": [],
                "last_hits": [],
            }
            data["rules"].append(rule)
            outcome["rule"] = _public_rule(rule)

        self.store.update(caller.user, change)
        if "error" in outcome:
            return {"ok": False, "error": outcome["error"]}
        return {"ok": True, "rule": outcome["rule"]}

    def update(self, caller, body: dict) -> dict:
        rid = body.get("id")
        if not isinstance(rid, str) or not _RULE_ID_RE.match(rid):
            return {"ok": False, "error": "追更规则编号不对"}
        updates: dict = {}
        if "name" in body:
            name, err = _clean_name(body.get("name"))
            if name is None:
                return {"ok": False, "error": err}
            updates["name"] = name
        if "query" in body:
            query, err = _clean_query(body.get("query"))
            if query is None:
                return {"ok": False, "error": err}
            updates["query"] = query
        if "platform" in body:
            updates["platform"] = _clean_platform(body.get("platform"))
        if "quality" in body:
            quality, err = _clean_quality(body.get("quality"), strict=True)
            if quality is None:
                return {"ok": False, "error": err}
            updates["quality"] = quality
        if "interval_hours" in body:
            updates["interval_hours"] = _clamp_interval(body.get("interval_hours"))
        if "enabled" in body:
            if not isinstance(body.get("enabled"), bool):
                return {"ok": False, "error": "启用状态格式不对"}
            updates["enabled"] = body["enabled"]
        outcome: dict = {}

        def change(data: dict) -> None:
            rule = next((r for r in data["rules"] if r["id"] == rid), None)
            if rule is None:
                outcome["error"] = "追更规则不存在"
                return
            rule.update(updates)
            outcome["rule"] = _public_rule(rule)

        self.store.update(caller.user, change)
        if "error" in outcome:
            return {"ok": False, "error": outcome["error"]}
        return {"ok": True, "rule": outcome["rule"]}

    def delete(self, caller, body: dict) -> dict:
        rid = body.get("id")
        if not isinstance(rid, str) or not _RULE_ID_RE.match(rid):
            return {"ok": False, "error": "追更规则编号不对"}
        outcome: dict = {}

        def change(data: dict) -> None:
            idx = next((i for i, r in enumerate(data["rules"]) if r["id"] == rid), -1)
            if idx < 0:
                outcome["error"] = "追更规则不存在"
                return
            data["rules"].pop(idx)

        self.store.update(caller.user, change)
        if "error" in outcome:
            return {"ok": False, "error": outcome["error"]}
        return {"ok": True}

    def ack(self, caller, body: dict) -> dict:
        rid = body.get("id")
        if not isinstance(rid, str) or not _RULE_ID_RE.match(rid):
            return {"ok": False, "error": "追更规则编号不对"}
        outcome: dict = {}

        def change(data: dict) -> None:
            rule = next((r for r in data["rules"] if r["id"] == rid), None)
            if rule is None:
                outcome["error"] = "追更规则不存在"
                return
            rule["new_count"] = 0
            outcome["rule"] = _public_rule(rule)

        self.store.update(caller.user, change)
        if "error" in outcome:
            return {"ok": False, "error": outcome["error"]}
        return {"ok": True, "rule": outcome["rule"]}

    def run_rule(self, user: int, rule_id: str) -> dict | None:
        if not isinstance(rule_id, str) or not _RULE_ID_RE.match(rule_id):
            return None
        pansou_svc = getattr(self.relay, "pansou", None)
        if pansou_svc is None:
            return None
        with self.store.lock:
            data = self.store.load(user)
            target = next((r for r in data["rules"] if r["id"] == rule_id), None)
            if target is None:
                return None
            query = target["query"]
            platform = target.get("platform") or ""
            quality = target.get("quality") or ""

        res = pansou_svc.search(
            query,
            platform=platform,
            fresh=False,
            sort="smart",
            hide_dead=True,
        )
        if not isinstance(res, dict) or not res.get("ok"):
            with self.store.lock:
                latest = self.store.load(user)
                found = next((r for r in latest["rules"] if r["id"] == rule_id), None)
                return _public_rule(found) if found is not None else None

        raw_items = res.get("items") if isinstance(res.get("items"), list) else []
        matched: list[tuple[str, dict]] = []
        batch_seen: set[str] = set()
        for item in raw_items:
            if not _matches_quality(item, quality):
                continue
            key = _item_key(item)
            if not key or key in batch_seen:
                continue
            batch_seen.add(key)
            matched.append((key, _sanitize_hit(item)))

        now = int(self.clock())
        outcome: dict = {}

        def change(latest: dict) -> None:
            rule = next((r for r in latest["rules"] if r["id"] == rule_id), None)
            if rule is None:
                return
            existing_seen = list(rule.get("seen_ids") or [])
            seen_set = set(existing_seen)
            new_pairs = [(k, h) for k, h in matched if k not in seen_set]
            first_check = int(rule.get("last_check") or 0) == 0

            if first_check:
                rule["new_count"] = min(len(matched), FIRST_CHECK_NEW_CAP)
                merged_seen = [k for k, _ in matched] + [k for k in existing_seen if k not in batch_seen]
                rule["seen_ids"] = merged_seen[:MAX_SEEN]
                rule["last_hits"] = [h for _, h in matched[:MAX_HITS]]
            else:
                rule["new_count"] = max(0, int(rule.get("new_count") or 0)) + len(new_pairs)
                new_keys = [k for k, _ in new_pairs]
                new_key_set = set(new_keys)
                rule["seen_ids"] = (new_keys + [k for k in existing_seen if k not in new_key_set])[:MAX_SEEN]
                if new_pairs:
                    old_hits = [h for h in (rule.get("last_hits") or []) if _item_key(h) not in new_key_set]
                    rule["last_hits"] = ([h for _, h in new_pairs] + old_hits)[:MAX_HITS]
            rule["last_check"] = now
            outcome["rule"] = _public_rule(rule)

        self.store.update(user, change)
        return outcome.get("rule")

    def run_due(self, user: int, max_rules: int = CYCLE_MAX_RULES, gap_s: float = 0.0) -> tuple[int, int]:
        limit = max(0, int(max_rules))
        if limit == 0:
            return 0, 0
        now = int(self.clock())
        with self.store.lock:
            data = self.store.load(user)
            due = [
                r for r in data["rules"]
                if r.get("enabled", True)
                and (now - int(r.get("last_check") or 0)) >= _clamp_interval(r.get("interval_hours")) * 3600
            ]
        if not due:
            return 0, 0
        due.sort(key=lambda r: (int(r.get("last_check") or 0), r["id"]))
        checked = 0
        new_found = 0
        for idx, rule in enumerate(due[:limit]):
            if self._stop.is_set():
                break
            if idx > 0 and gap_s > 0:
                self._sleep(gap_s)
            before_new = max(0, int(rule.get("new_count") or 0))
            updated = self.run_rule(user, rule["id"])
            if updated is not None:
                checked += 1
                new_found += max(0, int(updated["new_count"]) - before_new)
        return checked, new_found

    def run(self, caller, body: dict) -> dict:
        rid = body.get("id")
        if rid is not None and rid != "":
            if not isinstance(rid, str) or not _RULE_ID_RE.match(rid):
                return {"ok": False, "error": "追更规则编号不对"}
            data = self.store.load(caller.user)
            before = next((r for r in data["rules"] if r["id"] == rid), None)
            if before is None:
                return {"ok": False, "error": "追更规则不存在"}
            before_new = max(0, int(before.get("new_count") or 0))
            updated = self.run_rule(caller.user, rid)
            if updated is None:
                return {"ok": False, "error": "盘搜服务不可用或规则不存在"}
            new_found = max(0, int(updated["new_count"]) - before_new)
            payload = self._list_payload(caller.user)
            payload.update({"checked": 1, "new_found": new_found})
            return payload
        checked, new_found = self.run_due(caller.user, max_rules=CYCLE_MAX_RULES, gap_s=0.0)
        payload = self._list_payload(caller.user)
        payload.update({"checked": checked, "new_found": new_found})
        return payload

    def forget(self, user: int) -> None:
        self.store.delete(user)


# ---------------------------------------------------------------- web.py 转过来的请求

def _read_body(handler, limit: int = MAX_BODY_BYTES) -> dict | None:
    try:
        length = int(handler.headers.get("Content-Length") or 0)
    except ValueError:
        return None
    if length == 0:
        handler._read_body = True
        return {}
    if not 0 < length <= limit:
        return None
    try:
        handler._read_body = True
        body = json.loads(handler.rfile.read(length))
    except (OSError, ValueError):
        return None
    return body if isinstance(body, dict) else None


def attach(relay, start: bool = True) -> "WatchRules | None":
    if relay.selfhost is None or relay.accounts is None:
        return None
    return WatchRules(
        relay,
        Path(relay.accounts.path).parent / "watch-rules",
        clock=relay.clock,
        start=start,
    )


def caller_of(handler, relay):
    if getattr(relay, "watchrules", None) is None:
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
    handler._json(relay.watchrules.list_rules(caller))
    return True


_POST_ACTIONS = {
    PREFIX + "/create": "create",
    PREFIX + "/update": "update",
    PREFIX + "/delete": "delete",
    PREFIX + "/run": "run",
    PREFIX + "/ack": "ack",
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
    handler._json(getattr(relay.watchrules, action)(caller, body))
    return True
