"""ESP32 小电视伴侣、番茄钟专注模式与桌面相框状态存储（纯标准库）。

数据持久化到 `<state_dir>/companion.json`（原子写入，权限 `0o600`）。
按用户 id（uid）隔离配置：
- `mode`: `"off" | "mirror" | "pomodoro" | "photoframe" | "clock"`
- `mirror`: `sync_pet`、`sync_audio_only`、`now_playing`
- `pomodoro`: `work_min` (5..90)、`break_min` (1..30)、`noise`、`auto_mute_tv`、`phase`、`running`、
  `ends_at`、`paused_remaining`、`completed_rounds`
- `photoframe`: `interval_sec` (5..300)、`shuffle`、`index`
- `clock`: `style` (`pixel | neon | retro | minimal`)、`hour24`、`show_seconds`、`show_date`、
  `show_now_playing`、`city` (最长 24 字符)
"""

from __future__ import annotations

import json
import math
import os
import re
import threading
import time
from pathlib import Path

VALID_MODES = ("off", "mirror", "pomodoro", "photoframe", "clock")
VALID_CLOCK_STYLES = ("pixel", "neon", "retro", "minimal")
VALID_NOISES = ("off", "rain", "fireplace", "ocean", "cafe")
VALID_PHASES = ("work", "break")
VALID_POMODORO_ACTIONS = ("start", "pause", "reset", "skip", "config")
VALID_PHOTOFRAME_ACTIONS = ("next", "prev", "config")

WORK_MIN_RANGE = (5, 90)
BREAK_MIN_RANGE = (1, 30)
INTERVAL_SEC_RANGE = (5, 300)
MAX_PHOTOFRAME_ITEMS = 40
MAX_TITLE_LEN = 160
MAX_POSTER_LEN = 500
MAX_ID_LEN = 120
MAX_CITY_LEN = 24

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


def _clamp_int(value, lo: int, hi: int, default: int) -> int:
    if isinstance(value, bool):
        return default
    try:
        num = int(value)
    except (TypeError, ValueError):
        return default
    if num < lo:
        return lo
    if num > hi:
        return hi
    return num


def _clean_float(value, default: float = 0.0) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return default
    num = float(value)
    if not math.isfinite(num) or num < 0.0:
        return default
    return round(num, 2)


def _default_now_playing() -> dict:
    return {
        "title": "",
        "position": 0.0,
        "duration": 0.0,
        "paused": False,
        "updated_at": 0.0,
    }


def _normalize_now_playing(raw, fallback: dict | None = None) -> dict:
    base = dict(fallback) if isinstance(fallback, dict) else _default_now_playing()
    if not isinstance(raw, dict):
        return base
    if "title" in raw:
        base["title"] = _clean_str(raw.get("title"), MAX_TITLE_LEN)
    if "position" in raw:
        base["position"] = _clean_float(raw.get("position"), base.get("position", 0.0))
    if "duration" in raw:
        base["duration"] = _clean_float(raw.get("duration"), base.get("duration", 0.0))
    if "paused" in raw:
        base["paused"] = bool(raw.get("paused"))
    if "updated_at" in raw:
        base["updated_at"] = _clean_float(raw.get("updated_at"), base.get("updated_at", 0.0))
    return base


def _default_entry() -> dict:
    return {
        "mode": "off",
        "mirror": {
            "sync_pet": True,
            "sync_audio_only": False,
            "now_playing": _default_now_playing(),
        },
        "pomodoro": {
            "work_min": 25,
            "break_min": 5,
            "noise": "off",
            "auto_mute_tv": True,
            "phase": "work",
            "running": False,
            "ends_at": 0.0,
            "paused_remaining": 25 * 60.0,
            "completed_rounds": 0,
        },
        "photoframe": {
            "interval_sec": 20,
            "shuffle": False,
            "index": 0,
        },
        "clock": {
            "style": "pixel",
            "hour24": True,
            "show_seconds": True,
            "show_date": True,
            "show_now_playing": True,
            "city": "",
        },
    }


def _normalize_entry(raw) -> dict:
    entry = _default_entry()
    if not isinstance(raw, dict):
        return entry
    mode = raw.get("mode")
    if mode in VALID_MODES:
        entry["mode"] = mode

    mirror = raw.get("mirror")
    if isinstance(mirror, dict):
        if "sync_pet" in mirror:
            entry["mirror"]["sync_pet"] = bool(mirror.get("sync_pet"))
        if "sync_audio_only" in mirror:
            entry["mirror"]["sync_audio_only"] = bool(mirror.get("sync_audio_only"))
        if "now_playing" in mirror:
            entry["mirror"]["now_playing"] = _normalize_now_playing(mirror.get("now_playing"))

    pomo = raw.get("pomodoro")
    if isinstance(pomo, dict):
        work_min = _clamp_int(pomo.get("work_min"), *WORK_MIN_RANGE, 25)
        break_min = _clamp_int(pomo.get("break_min"), *BREAK_MIN_RANGE, 5)
        noise = pomo.get("noise") if pomo.get("noise") in VALID_NOISES else "off"
        phase = pomo.get("phase") if pomo.get("phase") in VALID_PHASES else "work"
        running = bool(pomo.get("running"))
        ends_at = _clean_float(pomo.get("ends_at"), 0.0)
        default_rem = float((work_min if phase == "work" else break_min) * 60)
        paused_remaining = _clean_float(pomo.get("paused_remaining"), default_rem)
        completed_rounds = _clamp_int(pomo.get("completed_rounds"), 0, 1_000_000, 0)
        entry["pomodoro"] = {
            "work_min": work_min,
            "break_min": break_min,
            "noise": noise,
            "auto_mute_tv": bool(pomo.get("auto_mute_tv", True)),
            "phase": phase,
            "running": running,
            "ends_at": ends_at,
            "paused_remaining": paused_remaining,
            "completed_rounds": completed_rounds,
        }

    frame = raw.get("photoframe")
    if isinstance(frame, dict):
        entry["photoframe"] = {
            "interval_sec": _clamp_int(frame.get("interval_sec"), *INTERVAL_SEC_RANGE, 20),
            "shuffle": bool(frame.get("shuffle")),
            "index": _clamp_int(frame.get("index"), 0, 1_000_000, 0),
        }

    clk = raw.get("clock")
    if isinstance(clk, dict):
        style = clk.get("style") if clk.get("style") in VALID_CLOCK_STYLES else "pixel"
        entry["clock"] = {
            "style": style,
            "hour24": bool(clk.get("hour24", True)),
            "show_seconds": bool(clk.get("show_seconds", True)),
            "show_date": bool(clk.get("show_date", True)),
            "show_now_playing": bool(clk.get("show_now_playing", True)),
            "city": _clean_str(clk.get("city"), MAX_CITY_LEN),
        }
    return entry


def _phase_duration(pomo: dict) -> float:
    return float((pomo["work_min"] if pomo["phase"] == "work" else pomo["break_min"]) * 60)


def _normalize_photoframe_items(library_items) -> list[dict]:
    if not isinstance(library_items, (list, tuple)):
        return []
    ranked: list[tuple[int, int, dict]] = []
    seen_ids: set[str] = set()
    for pos, raw in enumerate(library_items):
        if not isinstance(raw, dict):
            continue
        poster = _clean_str(raw.get("poster") or raw.get("art") or "", MAX_POSTER_LEN)
        if not poster:
            continue
        item_id = _clean_str(str(raw.get("id") or f"item-{pos}"), MAX_ID_LEN)
        if not item_id or item_id in seen_ids:
            continue
        seen_ids.add(item_id)
        title = _clean_str(raw.get("title") or raw.get("name") or item_id, MAX_TITLE_LEN)
        # Prefer custom art first, then douban art, then other posters.
        priority = int(raw.get("priority") or 2)
        if "custom" in poster:
            priority = 0
        elif "douban" in poster or raw.get("source") == "douban":
            priority = min(priority, 1)
        ranked.append((priority, pos, {"id": item_id, "title": title, "poster": poster}))
    ranked.sort(key=lambda t: (t[0], t[1]))
    return [row for _, _, row in ranked[:MAX_PHOTOFRAME_ITEMS]]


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


class CompanionStore:
    """Thread-safe persistent store for ESP32 companion, pomodoro, and photoframe settings."""

    def __init__(self, state_dir: Path | str, clock=time.time):
        self.state_dir = Path(state_dir)
        self.path = self.state_dir / "companion.json"
        self.clock = clock
        self._lock = threading.RLock()
        self._users: dict[str, dict] = {}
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
            if isinstance(value, dict):
                self._users[_clean_uid(key)] = _normalize_entry(value)

    def _save(self) -> None:
        _atomic_write_json(self.path, {"version": 1, "users": self._users})

    def _entry_locked(self, uid) -> tuple[str, dict]:
        key = _clean_uid(uid)
        entry = self._users.get(key)
        if entry is None:
            entry = _default_entry()
            self._users[key] = entry
        return key, entry

    def _advance_pomodoro_locked(self, pomo: dict, now: float) -> bool:
        """Advance running pomodoro through any elapsed phases. Returns True if state changed."""
        if not pomo["running"]:
            return False
        ends_at = float(pomo.get("ends_at") or 0.0)
        if ends_at <= 0.0:
            pomo["ends_at"] = now + _phase_duration(pomo)
            return True
        changed = False
        # Guard against absurd clock jumps while still catching normal multi-round gaps.
        steps = 0
        while now >= ends_at and steps < 500:
            changed = True
            steps += 1
            if pomo["phase"] == "work":
                pomo["completed_rounds"] = int(pomo.get("completed_rounds") or 0) + 1
                pomo["phase"] = "break"
                ends_at += float(pomo["break_min"] * 60)
            else:
                pomo["phase"] = "work"
                ends_at += float(pomo["work_min"] * 60)
        if now >= ends_at:
            ends_at = now + _phase_duration(pomo)
            changed = True
        pomo["ends_at"] = round(ends_at, 2)
        return changed

    def _pomodoro_view(self, pomo: dict, now: float) -> dict:
        if pomo["running"] and pomo["ends_at"] > 0.0:
            remaining = max(0, int(round(pomo["ends_at"] - now)))
        else:
            remaining = max(0, int(round(pomo["paused_remaining"])))
        return {
            "work_min": pomo["work_min"],
            "break_min": pomo["break_min"],
            "noise": pomo["noise"],
            "auto_mute_tv": bool(pomo["auto_mute_tv"]),
            "phase": pomo["phase"],
            "running": bool(pomo["running"]),
            "ends_at": float(pomo["ends_at"]),
            "paused_remaining": round(float(pomo["paused_remaining"]), 2),
            "remaining_sec": remaining,
            "completed_rounds": int(pomo["completed_rounds"]),
        }

    def _render(self, entry: dict, now: float, *, library_items=None, pc_now=None,
                device_summary=None) -> dict:
        mirror_np = dict(entry["mirror"]["now_playing"])
        if isinstance(pc_now, dict) and pc_now:
            mirror_np = _normalize_now_playing(pc_now, fallback=mirror_np)
        mirror = {
            "sync_pet": bool(entry["mirror"]["sync_pet"]),
            "sync_audio_only": bool(entry["mirror"]["sync_audio_only"]),
            "now_playing": mirror_np,
        }
        items = _normalize_photoframe_items(library_items)
        total = len(items)
        index = int(entry["photoframe"]["index"] or 0)
        if total > 0:
            index = index % total
            current = items[index]
        else:
            current = None
        photoframe = {
            "interval_sec": int(entry["photoframe"]["interval_sec"]),
            "shuffle": bool(entry["photoframe"]["shuffle"]),
            "index": index,
            "total": total,
            "current": current,
            "items": items,
        }
        view = {
            "ok": True,
            "mode": entry["mode"],
            "mirror": mirror,
            "pomodoro": self._pomodoro_view(entry["pomodoro"], now),
            "photoframe": photoframe,
            "clock": dict(entry["clock"]),
            "server_time": int(now),
        }
        if device_summary is not None:
            view["device"] = device_summary
        return view

    def state(self, uid, *, library_items=None, pc_now=None, device_summary=None) -> dict:
        with self._lock:
            _, entry = self._entry_locked(uid)
            now = float(self.clock())
            if self._advance_pomodoro_locked(entry["pomodoro"], now):
                self._save()
            return self._render(
                entry, now,
                library_items=library_items,
                pc_now=pc_now,
                device_summary=device_summary,
            )

    def set_mode(self, uid, *, mode=None, sync_pet=None, sync_audio_only=None,
                 now_playing=None) -> dict:
        with self._lock:
            _, entry = self._entry_locked(uid)
            now = float(self.clock())
            self._advance_pomodoro_locked(entry["pomodoro"], now)
            if mode is not None:
                if mode not in VALID_MODES:
                    return {"ok": False, "error": "不支持的伴侣模式"}
                entry["mode"] = mode
            if sync_pet is not None:
                entry["mirror"]["sync_pet"] = bool(sync_pet)
            if sync_audio_only is not None:
                entry["mirror"]["sync_audio_only"] = bool(sync_audio_only)
            if now_playing is not None:
                if not isinstance(now_playing, dict):
                    return {"ok": False, "error": "now_playing 格式不对"}
                updated = _normalize_now_playing(now_playing, fallback=entry["mirror"]["now_playing"])
                if "updated_at" not in now_playing:
                    updated["updated_at"] = round(now, 2)
                entry["mirror"]["now_playing"] = updated
            self._save()
            return self._render(entry, now)

    def clock_config(
        self,
        uid,
        *,
        style=None,
        hour24=None,
        show_seconds=None,
        show_date=None,
        show_now_playing=None,
        city=None,
    ) -> dict:
        if style is not None and style not in VALID_CLOCK_STYLES:
            return {"ok": False, "error": "不支持的时钟样式"}
        with self._lock:
            _, entry = self._entry_locked(uid)
            clk = entry["clock"]
            now = float(self.clock())
            self._advance_pomodoro_locked(entry["pomodoro"], now)
            if style is not None:
                clk["style"] = style
            if hour24 is not None:
                clk["hour24"] = bool(hour24)
            if show_seconds is not None:
                clk["show_seconds"] = bool(show_seconds)
            if show_date is not None:
                clk["show_date"] = bool(show_date)
            if show_now_playing is not None:
                clk["show_now_playing"] = bool(show_now_playing)
            if city is not None:
                clk["city"] = _clean_str(city, MAX_CITY_LEN)
            self._save()
            return self._render(entry, now)

    def pomodoro_action(self, uid, action, *, work_min=None, break_min=None,
                        noise=None, auto_mute_tv=None) -> dict:
        if action not in VALID_POMODORO_ACTIONS:
            return {"ok": False, "error": "不支持的番茄钟操作"}
        with self._lock:
            _, entry = self._entry_locked(uid)
            pomo = entry["pomodoro"]
            now = float(self.clock())
            self._advance_pomodoro_locked(pomo, now)

            old_full = _phase_duration(pomo)
            if work_min is not None:
                pomo["work_min"] = _clamp_int(work_min, *WORK_MIN_RANGE, pomo["work_min"])
            if break_min is not None:
                pomo["break_min"] = _clamp_int(break_min, *BREAK_MIN_RANGE, pomo["break_min"])
            if noise is not None:
                if noise not in VALID_NOISES:
                    return {"ok": False, "error": "不支持的白噪音类型"}
                pomo["noise"] = noise
            if auto_mute_tv is not None:
                pomo["auto_mute_tv"] = bool(auto_mute_tv)

            if action == "config":
                new_full = _phase_duration(pomo)
                if not pomo["running"] and pomo["ends_at"] == 0.0:
                    if pomo["paused_remaining"] <= 0.0 or abs(pomo["paused_remaining"] - old_full) < 1.0:
                        pomo["paused_remaining"] = new_full
                    else:
                        pomo["paused_remaining"] = min(pomo["paused_remaining"], new_full)
            elif action == "start":
                if not pomo["running"]:
                    rem = float(pomo["paused_remaining"]) if pomo["paused_remaining"] > 0 else _phase_duration(pomo)
                    pomo["running"] = True
                    pomo["ends_at"] = round(now + rem, 2)
                    pomo["paused_remaining"] = 0.0
            elif action == "pause":
                if pomo["running"]:
                    rem = max(0.0, float(pomo["ends_at"]) - now)
                    pomo["running"] = False
                    pomo["ends_at"] = 0.0
                    pomo["paused_remaining"] = round(rem, 2)
            elif action == "reset":
                pomo["running"] = False
                pomo["phase"] = "work"
                pomo["ends_at"] = 0.0
                pomo["paused_remaining"] = float(pomo["work_min"] * 60)
            elif action == "skip":
                if pomo["phase"] == "work":
                    pomo["completed_rounds"] = int(pomo.get("completed_rounds") or 0) + 1
                    pomo["phase"] = "break"
                else:
                    pomo["phase"] = "work"
                duration = _phase_duration(pomo)
                if pomo["running"]:
                    pomo["ends_at"] = round(now + duration, 2)
                    pomo["paused_remaining"] = 0.0
                else:
                    pomo["ends_at"] = 0.0
                    pomo["paused_remaining"] = duration

            self._save()
            return self._render(entry, now)

    def clock_config(
        self,
        uid,
        *,
        style=None,
        hour24=None,
        show_seconds=None,
        show_date=None,
        show_now_playing=None,
        city=None,
    ) -> dict:
        if style is not None and style not in VALID_CLOCK_STYLES:
            return {"ok": False, "error": "不支持的时钟样式"}
        with self._lock:
            _, entry = self._entry_locked(uid)
            clk = entry["clock"]
            now = float(self.clock())
            self._advance_pomodoro_locked(entry["pomodoro"], now)
            if style is not None:
                clk["style"] = style
            if hour24 is not None:
                clk["hour24"] = bool(hour24)
            if show_seconds is not None:
                clk["show_seconds"] = bool(show_seconds)
            if show_date is not None:
                clk["show_date"] = bool(show_date)
            if show_now_playing is not None:
                clk["show_now_playing"] = bool(show_now_playing)
            if city is not None:
                clk["city"] = _clean_str(city, MAX_CITY_LEN)
            self._save()
            return self._render(entry, now)

    def photoframe_action(self, uid, action, *, total=0, interval_sec=None,
                          shuffle=None, index=None) -> dict:
        if action not in VALID_PHOTOFRAME_ACTIONS:
            return {"ok": False, "error": "不支持的相框操作"}
        with self._lock:
            _, entry = self._entry_locked(uid)
            frame = entry["photoframe"]
            now = float(self.clock())
            self._advance_pomodoro_locked(entry["pomodoro"], now)

            if interval_sec is not None:
                frame["interval_sec"] = _clamp_int(interval_sec, *INTERVAL_SEC_RANGE, frame["interval_sec"])
            if shuffle is not None:
                frame["shuffle"] = bool(shuffle)
            if index is not None:
                frame["index"] = _clamp_int(index, 0, 1_000_000, frame["index"])

            total_n = _clamp_int(total, 0, 1_000_000, 0)
            if action == "next":
                if total_n > 0:
                    frame["index"] = (int(frame["index"]) + 1) % total_n
                else:
                    frame["index"] = int(frame["index"]) + 1
            elif action == "prev":
                if total_n > 0:
                    frame["index"] = (int(frame["index"]) - 1) % total_n
                else:
                    frame["index"] = max(0, int(frame["index"]) - 1)

            self._save()
            return self._render(entry, now)

    def clock_config(
        self,
        uid,
        *,
        style=None,
        hour24=None,
        show_seconds=None,
        show_date=None,
        show_now_playing=None,
        city=None,
    ) -> dict:
        if style is not None and style not in VALID_CLOCK_STYLES:
            return {"ok": False, "error": "不支持的时钟样式"}
        with self._lock:
            _, entry = self._entry_locked(uid)
            clk = entry["clock"]
            now = float(self.clock())
            self._advance_pomodoro_locked(entry["pomodoro"], now)
            if style is not None:
                clk["style"] = style
            if hour24 is not None:
                clk["hour24"] = bool(hour24)
            if show_seconds is not None:
                clk["show_seconds"] = bool(show_seconds)
            if show_date is not None:
                clk["show_date"] = bool(show_date)
            if show_now_playing is not None:
                clk["show_now_playing"] = bool(show_now_playing)
            if city is not None:
                clk["city"] = _clean_str(city, MAX_CITY_LEN)
            self._save()
            return self._render(entry, now)
