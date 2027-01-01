"""本地观影统计与报告后端（#5 Watch Statistics & Report）。

纯本地聚合，绝对不发起任何外网 HTTP 请求。只在自建 / 电脑客户端提供；云端、访客和未登录请求一律 404。

    GET /api/stats/watch[?days=30][&month=YYYY-MM]
        days 允许 0（全部）、7、30、90、365；缺失或非法默认 30。
        month 为严格 YYYY-MM（2000-01..2099-12）时按自然月统计；非法则回退到 days。
"""

from __future__ import annotations

from collections import Counter
from datetime import date, datetime, timedelta
import math
import re
import time
import urllib.parse

from . import home, libmeta, vault as vault_mod

PATH = "/api/stats/watch"
ALLOWED_DAYS = (0, 7, 30, 90, 365)
DEFAULT_DAYS = 30
MAX_ITEM_SECONDS = 86400
TOP_LIMIT = 8
FINISHED_WALL_MAX = 24

PLATFORM_LABELS = {
    "library": "私人片库",
    "bilibili": "B 站",
    "youtube": "YouTube",
    "qq": "腾讯视频",
    "youku": "优酷",
    "iqiyi": "爱奇艺",
    "mgtv": "芒果 TV",
    "web": "网址片源",
    "cast": "投屏",
    "other": "其他",
}


# ---------------------------------------------------------------- 纯函数

def compute_streak(dates: set[str], today: date) -> int:
    """计算连续观影天数：以今天结尾，若今天尚无记录则从昨天起算。"""
    if not dates:
        return 0
    if today.isoformat() in dates:
        cursor = today
    elif (today - timedelta(days=1)).isoformat() in dates:
        cursor = today - timedelta(days=1)
    else:
        return 0
    streak = 0
    while cursor.isoformat() in dates:
        streak += 1
        cursor -= timedelta(days=1)
    return streak


def bucket_watch_seconds(position: float, duration: float, done: bool = False) -> int:
    """估算单条记录的观看秒数：已完成且知道时长时取时长，否则取非负进度；单条封顶 86400 秒。"""
    try:
        pos = 0.0 if isinstance(position, bool) or position is None else float(position)
        dur = 0.0 if isinstance(duration, bool) or duration is None else float(duration)
    except (TypeError, ValueError):
        return 0
    if not math.isfinite(pos):
        pos = 0.0
    if not math.isfinite(dur):
        dur = 0.0
    raw = dur if (done and dur > 0) else max(0.0, pos)
    if raw <= 0:
        return 0
    return min(MAX_ITEM_SECONDS, int(raw))


_MONTH_RE = re.compile(r"^(20\d{2})-(0[1-9]|1[0-2])$")


def _parse_month(raw) -> str:
    if not isinstance(raw, str):
        return ""
    text = raw.strip()
    return text if _MONTH_RE.fullmatch(text) else ""


def _parse_days(raw) -> int:
    if raw is None or raw == "":
        return DEFAULT_DAYS
    try:
        n = int(str(raw).strip())
    except (TypeError, ValueError):
        return DEFAULT_DAYS
    return n if n in ALLOWED_DAYS else DEFAULT_DAYS


def _safe_float(value) -> float:
    if isinstance(value, bool) or value is None:
        return 0.0
    try:
        num = float(value)
    except (TypeError, ValueError):
        return 0.0
    return num if math.isfinite(num) else 0.0


def _classify_site(key: str, rec: dict) -> str:
    if key.startswith("lib:"):
        return "library"
    for field in ("site", "channel"):
        val = str(rec.get(field) or "").strip().lower()
        if val in PLATFORM_LABELS and val != "other":
            return val
    if key.startswith("v:"):
        parts = key.split(":", 2)
        if len(parts) >= 2:
            cand = parts[1].strip().lower()
            if cand in PLATFORM_LABELS and cand != "other":
                return cand
    return "other"


def _norm_url(url: str) -> str:
    text = str(url or "").strip()
    if not text:
        return ""
    try:
        parsed = urllib.parse.urlsplit(text)
    except ValueError:
        return text
    path = parsed.path.rstrip("/") or "/"
    return urllib.parse.urlunsplit((parsed.scheme.lower(), parsed.netloc.lower(), path, parsed.query, ""))


def _norm_title(title: str) -> str:
    return libmeta.norm(title)


def _rec_done_flag(key: str, rec: dict) -> bool:
    raw = rec.get("done")
    if isinstance(raw, bool):
        return raw
    if isinstance(raw, (list, set, tuple)):
        candidates: set[str] = set()
        if key.startswith("lib:"):
            candidates.add(key[4:])
        elif key.startswith("v:"):
            parts = key.split(":", 2)
            if len(parts) == 3:
                candidates.add(parts[2])
        for field in ("bvid", "item", "id"):
            val = rec.get(field)
            if isinstance(val, str) and val:
                candidates.add(val)
        return any(c in raw for c in candidates)
    return False


def _record_art(rec: dict, site: str) -> str:
    for field in ("art", "cover"):
        val = rec.get(field)
        if isinstance(val, dict):
            val = val.get("url") or ""
        text = str(val or "").strip()
        if not text:
            continue
        if text.startswith("api/"):
            return text
        if text.startswith(("http://", "https://")):
            if site in ("bilibili", "youtube"):
                return home.thumb(text)
            return text
    return ""


def _store_count(relay, attr: str, field: str, user: int) -> int:
    svc = getattr(relay, attr, None)
    store = getattr(svc, "store", None) if svc is not None else None
    load = getattr(store, "load", None) if store is not None else None
    if not callable(load):
        return 0
    try:
        data = load(user)
    except Exception:  # noqa: BLE001
        return 0
    if not isinstance(data, dict):
        return 0
    rows = data.get(field)
    return len(rows) if isinstance(rows, list) else 0


def _matched_meta(library, item: dict) -> dict:
    meta_store = getattr(library, "meta", None)
    if meta_store is None:
        return {}
    meta_key_fn = getattr(library, "meta_key", None)
    if not callable(meta_key_fn):
        return {}
    try:
        mkey = meta_key_fn(item)
        entry = meta_store.get(mkey)
    except Exception:  # noqa: BLE001
        return {}
    if isinstance(entry, dict) and entry.get("state") == "matched":
        return entry
    return {}


# ---------------------------------------------------------------- 统计聚合

def stats(
    relay,
    caller,
    days: int = DEFAULT_DAYS,
    month: str = "",
    *,
    hidden_hashes: set[str] | None = None,
) -> dict:
    n_days = days if days in ALLOWED_DAYS else DEFAULT_DAYS
    month_norm = _parse_month(month)
    clock = getattr(relay, "clock", time.time)
    now_ts = float(clock())
    today = datetime.fromtimestamp(now_ts).date()
    cutoff = max(0.0, now_ts - n_days * 86400.0) if n_days > 0 else 0.0

    month_start_ts: float | None = None
    next_month_start_ts: float | None = None
    period_label = ""
    if month_norm:
        year = int(month_norm[:4])
        m = int(month_norm[5:7])
        month_start = datetime(year, m, 1, 0, 0, 0)
        next_month_start = datetime(year + 1, 1, 1, 0, 0, 0) if m == 12 else datetime(year, m + 1, 1, 0, 0, 0)
        month_start_ts = month_start.timestamp()
        next_month_start_ts = next_month_start.timestamp()
        period_label = f"{year} 年 {m} 月"

    def _in_window(at: float) -> bool:
        if month_start_ts is not None and next_month_start_ts is not None:
            return month_start_ts <= at < next_month_start_ts
        if n_days > 0:
            return at >= cutoff
        return True

    total_seconds = 0
    total_items = 0
    finished_count = 0
    hourly = [0] * 24
    weekdays = [0] * 7
    active_dates: set[str] = set()
    platforms: dict[str, dict[str, int]] = {}
    genres_counter: Counter[str] = Counter()
    people_counter: Counter[tuple[str, str]] = Counter()
    finished_wall: list[dict] = []

    seen_urls: set[str] = set()
    seen_site_titles: set[tuple[str, str]] = set()

    library = getattr(relay, "library", None)

    def _record_activity(site: str, at: float, sec: int, is_done: bool) -> None:
        nonlocal total_seconds, total_items, finished_count
        total_seconds += sec
        total_items += 1
        if is_done:
            finished_count += 1
        bucket = platforms.setdefault(site, {"count": 0, "seconds": 0})
        bucket["count"] += 1
        bucket["seconds"] += sec
        if at > 0:
            dt = datetime.fromtimestamp(at)
            hourly[dt.hour] += 1
            weekdays[dt.weekday()] += 1
            active_dates.add(dt.date().isoformat())

    # 1. relay.pc_progress
    pc_progress = getattr(relay, "pc_progress", None)
    if pc_progress is not None and callable(getattr(pc_progress, "rows", None)):
        try:
            pc_rows = pc_progress.rows(caller.user) or []
        except Exception:  # noqa: BLE001
            pc_rows = []
        for entry in pc_rows:
            if not isinstance(entry, (tuple, list)) or len(entry) != 2:
                continue
            key, rec = entry
            if not isinstance(key, str) or not isinstance(rec, dict):
                continue
            at = _safe_float(rec.get("at"))
            if not _in_window(at):
                continue

            site = _classify_site(key, rec)
            pos = _safe_float(rec.get("position"))
            dur = _safe_float(rec.get("duration"))
            item_done = _rec_done_flag(key, rec)
            title = str(rec.get("title") or rec.get("name") or "").strip()
            art = _record_art(rec, site)

            if key.startswith("lib:") and library is not None:
                iid = key[4:]
                found = None
                try:
                    found = library.item(iid)
                except Exception:  # noqa: BLE001
                    found = None
                if hidden_hashes and vault_mod.is_library_item_hidden(library, hidden_hashes, found if isinstance(found, dict) else key):
                    continue
                if isinstance(found, dict):
                    if dur <= 0:
                        media = found.get("media") if isinstance(found.get("media"), dict) else {}
                        dur = _safe_float(media.get("dur"))
                    try:
                        shown = library.shown(found)
                    except Exception:  # noqa: BLE001
                        shown = {}
                    if isinstance(shown, dict):
                        if not art and shown.get("art"):
                            art = str(shown["art"])
                        if not title and shown.get("name"):
                            title = str(shown["name"])
                    meta = _matched_meta(library, found)
                    for g in meta.get("genres") or []:
                        if isinstance(g, str) and g.strip():
                            genres_counter[g.strip()] += 1
                    for d_name in meta.get("directors") or []:
                        if isinstance(d_name, str) and d_name.strip():
                            people_counter[(d_name.strip(), "导演")] += 1
                    for a_name in meta.get("actors") or []:
                        if isinstance(a_name, str) and a_name.strip():
                            people_counter[(a_name.strip(), "演员")] += 1
            elif hidden_hashes and vault_mod.is_library_item_hidden(library, hidden_hashes, {"key": key, "title": title}):
                continue

            is_done = home.finished(pos, dur, item_done)
            sec = bucket_watch_seconds(pos, dur, done=is_done)
            _record_activity(site, at, sec, is_done)

            norm_u = _norm_url(str(rec.get("url") or ""))
            if norm_u:
                seen_urls.add(norm_u)
            for cand_title in (title, str(rec.get("name") or "")):
                nt = _norm_title(cand_title)
                if nt:
                    seen_site_titles.add((site, nt))

            if is_done:
                finished_wall.append({
                    "id": key,
                    "title": title or key,
                    "site": site,
                    "art": art,
                    "at": int(at),
                    "duration": int(dur) if dur > 0 else sec,
                })

    # 2. relay.cnplat.store.load(caller.user)["recent"]
    cnplat = getattr(relay, "cnplat", None)
    cn_store = getattr(cnplat, "store", None) if cnplat is not None else None
    if cn_store is not None and callable(getattr(cn_store, "load", None)):
        try:
            cn_data = cn_store.load(caller.user)
            recent = cn_data.get("recent") if isinstance(cn_data, dict) else []
        except Exception:  # noqa: BLE001
            recent = []
        for rec in recent if isinstance(recent, list) else []:
            if not isinstance(rec, dict):
                continue
            at = _safe_float(rec.get("at"))
            if not _in_window(at):
                continue
            site = str(rec.get("site") or "").strip().lower()
            if site not in PLATFORM_LABELS or site == "other":
                site = "other"
            title = str(rec.get("title") or "").strip()
            rec_id = str(rec.get("id") or "")
            if hidden_hashes and vault_mod.is_library_item_hidden(None, hidden_hashes, {"key": rec_id, "title": title}):
                continue
            norm_u = _norm_url(str(rec.get("url") or ""))
            norm_t = _norm_title(title)
            if (norm_u and norm_u in seen_urls) or (norm_t and (site, norm_t) in seen_site_titles):
                continue
            if norm_u:
                seen_urls.add(norm_u)
            if norm_t:
                seen_site_titles.add((site, norm_t))

            pos = _safe_float(rec.get("position"))
            dur = _safe_float(rec.get("duration"))
            is_done = home.finished(pos, dur, bool(rec.get("done")))
            sec = bucket_watch_seconds(pos, dur, done=is_done)
            _record_activity(site, at, sec, is_done)

            if is_done:
                rec_id = str(rec.get("id") or norm_u or f"{site}:{title}")
                finished_wall.append({
                    "id": rec_id,
                    "title": title or rec_id,
                    "site": site,
                    "art": _record_art(rec, site),
                    "at": int(at),
                    "duration": int(dur) if dur > 0 else sec,
                })

    # 3. 平台占比
    platform_rows = []
    denom = float(total_seconds) if total_seconds > 0 else float(total_items)
    for site, bucket in sorted(platforms.items(), key=lambda kv: (-kv[1]["seconds"], -kv[1]["count"], kv[0])):
        num = float(bucket["seconds"]) if total_seconds > 0 else float(bucket["count"])
        pct = round(num * 100.0 / denom, 1) if denom > 0 else 0.0
        platform_rows.append({
            "site": site,
            "label": PLATFORM_LABELS.get(site, "其他"),
            "count": bucket["count"],
            "seconds": bucket["seconds"],
            "pct": pct,
        })

    # 4. 偏好排行与完播墙
    top_genres = [
        {"name": name, "count": count}
        for name, count in sorted(genres_counter.items(), key=lambda kv: (-kv[1], kv[0]))[:TOP_LIMIT]
    ]
    top_people = [
        {"name": name, "role": role, "count": count}
        for (name, role), count in sorted(people_counter.items(), key=lambda kv: (-kv[1], kv[0][1], kv[0][0]))[:TOP_LIMIT]
    ]
    finished_wall.sort(key=lambda r: (-int(r.get("at") or 0), str(r.get("title") or "")))
    del finished_wall[FINISHED_WALL_MAX:]

    # 5. 收藏 / 书签 / 播放列表计数
    favorites_count = _store_count(relay, "favorites", "items", caller.user)
    bookmarks_count = _store_count(relay, "bookmarks", "items", caller.user)
    playlists_count = _store_count(relay, "playlists", "playlists", caller.user)

    result = {
        "ok": True,
        "days": n_days,
        "month": month_norm,
        "summary": {
            "total_seconds": total_seconds,
            "total_items": total_items,
            "finished_count": finished_count,
            "active_days": len(active_dates),
            "streak_days": compute_streak(active_dates, today),
            "favorites_count": favorites_count,
            "bookmarks_count": bookmarks_count,
            "playlists_count": playlists_count,
        },
        "hourly": hourly,
        "weekdays": weekdays,
        "platforms": platform_rows,
        "top_genres": top_genres,
        "top_people": top_people,
        "finished_wall": finished_wall,
    }
    if month_norm:
        result["period_label"] = period_label
    return result


# ---------------------------------------------------------------- web.py 转过来的请求

def caller_of(handler, relay):
    if getattr(relay, "selfhost", None) is None:
        return None
    caller = handler._caller()
    if caller is None or caller.guest or caller.user is None:
        return None
    return caller


def get(handler, relay, path: str) -> bool:
    if path != PATH:
        return False
    caller = caller_of(handler, relay)
    if caller is None:
        handler._not_found()
        return True
    query = handler._query()
    days = _parse_days(query.get("days"))
    month = _parse_month(query.get("month"))
    handler._json(stats(relay, caller, days=days, month=month))
    return True
