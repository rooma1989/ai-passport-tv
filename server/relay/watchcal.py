"""更新日历后端（#11 Watch Calendar）。

纯本地与内存缓存聚合，绝对不发起任何外网 HTTP 请求。只在自建 / 电脑客户端提供；云端、访客和未登录一律 404。

    GET /api/updates/calendar[?days=14]    按本地日期倒序聚合最近 N 天（1..30）的片库新增、剧集追更、UP 主更新、豆瓣想看到达
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
import hashlib
import time

from . import accountfeeds, home, kids as kids_mod, vault as vault_mod

PATH = "/api/updates/calendar"
DEFAULT_DAYS = 14
MIN_DAYS = 1
MAX_DAYS = 30
LATEST_MAX = 5
_WEEKDAYS = ("一", "二", "三", "四", "五", "六", "日")
_ROUTES = {
    "library": "#/lib/local",
    "series": "#/series",
    "creator": "#/up",
    "wish": "#/lib/douban",
}


class _NoWarm:
    def want(self, *args, **kwargs) -> None:
        pass

    def pending(self) -> bool:
        return False


class _ReadOnlyRelay:
    """只读代理：防止 home._series_rows / home._creator_rows 触发后台 CoverWarm 线程。"""

    def __init__(self, relay):
        self._relay = relay
        self._cover_warm = _NoWarm()

    def __getattr__(self, name: str):
        return getattr(self._relay, name)


def _clamp_days(raw) -> int:
    try:
        n = int(str(raw).strip())
    except (ValueError, TypeError):
        return DEFAULT_DAYS
    return max(MIN_DAYS, min(MAX_DAYS, n))


def _ts(value) -> float:
    if isinstance(value, bool) or value is None:
        return 0.0
    try:
        num = float(value)
    except (ValueError, TypeError):
        return 0.0
    return num if num > 0 else 0.0


def _local_date(ts: float) -> date:
    return datetime.fromtimestamp(ts).date()


def _day_label(day: date, today: date) -> str:
    if day == today:
        return "今天"
    if day == today - timedelta(days=1):
        return "昨天"
    return f"{day.month:02d}-{day.day:02d} 周{_WEEKDAYS[day.weekday()]}"


def _show_key(library, name: str) -> str:
    fn = getattr(library, "show_key", None)
    if callable(fn):
        return str(fn(name))
    return hashlib.sha1(" ".join(name.casefold().split()).encode("utf-8")).hexdigest()[:12]


def _shown(library, item: dict) -> dict:
    fn = getattr(library, "shown", None)
    if callable(fn):
        try:
            ans = fn(item)
            if isinstance(ans, dict):
                return {
                    "name": str(ans.get("name") or item.get("show") or item.get("title") or ""),
                    "art": str(ans.get("art") or ""),
                }
        except Exception:  # noqa: BLE001
            pass
    name = (item.get("show") if item.get("kind") == "episode" else item.get("title")) or ""
    art = f"api/library/art/{item['id']}" if item.get("poster") and item.get("id") else ""
    return {"name": str(name), "art": art}


def _episode_num(val) -> int | None:
    if isinstance(val, bool) or val is None:
        return None
    try:
        n = int(val)
    except (ValueError, TypeError):
        return None
    return n if n >= 0 else None


def _collapse_subtitle(count: int, ep_nums: list[int]) -> str:
    if count <= 1:
        if ep_nums:
            return f"第 {ep_nums[0]} 集"
        return "新增 1 集"
    if ep_nums:
        lo, hi = min(ep_nums), max(ep_nums)
        if lo == hi:
            return f"新增 {count} 集（第 {lo} 集）"
        return f"新增 {count} 集（第 {lo}–{hi} 集）"
    return f"新增 {count} 集"


def _add_item(buckets: dict[date, list[dict]], seen: set[str], day: date, item: dict) -> None:
    item_id = str(item.get("id") or "")
    if not item_id or item_id in seen:
        return
    seen.add(item_id)
    buckets.setdefault(day, []).append(item)


def _item_kids_allowed(
    library,
    item: dict,
    kids_tags: set[str] | None,
    user_tags: dict | None,
) -> bool:
    if kids_tags is None:
        return True
    probe = item
    if not item.get("category") and library is not None and callable(getattr(library, "_infer_category", None)):
        folder = str(item.get("folder") or str(item.get("path") or "").rpartition("/")[0])
        cat = library._infer_category(str(item.get("kind") or ""), None, folder)
        if cat == "anime":
            probe = dict(item, category="anime")
    return kids_mod.kids_allows_item(library, probe, kids_tags, user_tags=user_tags)


def _gather_library(relay, today: date, oldest: date, now_ts: float,
                    buckets: dict[date, list[dict]], seen: set[str],
                    hidden_hashes: set[str] | None = None,
                    kids_tags: set[str] | None = None,
                    user_tags: dict | None = None) -> None:
    library = getattr(relay, "library", None)
    if library is None:
        return
    try:
        raw_items = library.items() or []
    except Exception:  # noqa: BLE001
        return

    ep_groups: dict[tuple[str, date], list[dict]] = {}
    for item in raw_items:
        if not isinstance(item, dict) or not item.get("id"):
            continue
        if hidden_hashes and vault_mod.is_library_item_hidden(library, hidden_hashes, item):
            continue
        if not _item_kids_allowed(library, item, kids_tags, user_tags):
            continue
        added = _ts(item.get("added"))
        if added <= 0:
            continue
        day = _local_date(added)
        if day < oldest or day > today:
            continue
        if item.get("kind") == "episode":
            skey = _show_key(library, str(item.get("show") or ""))
            ep_groups.setdefault((skey, day), []).append(item)
        else:
            shown = _shown(library, item)
            year = item.get("year")
            subtitle = str(year) if year else "片库新增"
            _add_item(buckets, seen, day, {
                "id": f"cal:lib:{item['id']}",
                "kind": "library",
                "source": "library",
                "title": shown["name"],
                "subtitle": subtitle,
                "art": shown["art"],
                "at": int(added),
                "play": {"kind": "library", "id": item["id"]},
                "open": {"item": item["id"], "source_id": item.get("source") or ""},
            })

    for (skey, day), eps in ep_groups.items():
        eps.sort(key=lambda e: (_episode_num(e.get("episode")) or 0, _ts(e.get("added"))))
        latest_ep = eps[-1]
        max_at = max(_ts(e.get("added")) for e in eps)
        ep_nums = sorted({n for e in eps if (n := _episode_num(e.get("episode"))) is not None})
        shown = _shown(library, latest_ep)
        _add_item(buckets, seen, day, {
            "id": f"cal:lib:s:{skey}:{day.isoformat()}",
            "kind": "library",
            "source": "library",
            "title": shown["name"],
            "subtitle": _collapse_subtitle(len(eps), ep_nums),
            "art": shown["art"],
            "at": int(max_at),
            "play": {"kind": "library", "id": latest_ep["id"]},
            "open": {"show": skey, "source_id": latest_ep.get("source") or ""},
        })


def _gather_account_rows(relay, caller, today: date, oldest: date, now_ts: float,
                         buckets: dict[date, list[dict]], seen: set[str]) -> None:
    account = None
    get_account = getattr(relay, "_account", None)
    if callable(get_account):
        try:
            account = get_account(caller)
        except Exception:  # noqa: BLE001
            account = None
    if account is None:
        return

    ro_relay = _ReadOnlyRelay(relay)
    try:
        series_rows = home._series_rows(ro_relay, account) or []
    except Exception:  # noqa: BLE001
        series_rows = []
    for row in series_rows:
        if not isinstance(row, dict) or not row.get("title"):
            continue
        series_info = row.get("series") if isinstance(row.get("series"), dict) else {}
        if series_info.get("done"):
            continue
        ts = _ts(row.get("pubdate") or row.get("at") or series_info.get("updated_at"))
        if ts > 0:
            day = _local_date(ts)
            if day < oldest or day > today:
                continue
            at = int(ts)
        else:
            day = today
            at = int(now_ts)
        play = dict(row["play"]) if isinstance(row.get("play"), dict) else None
        art_obj = row.get("art")
        art = str(art_obj.get("url") or "") if isinstance(art_obj, dict) else str(art_obj or "")
        _add_item(buckets, seen, day, {
            "id": str(row.get("id") or f"cal:sr:{row['title']}"),
            "kind": "series",
            "source": str(row.get("source") or ""),
            "title": str(row["title"]),
            "subtitle": str(row.get("subtitle") or "剧集追更"),
            "art": art,
            "at": at,
            "play": play,
            "open": {"channel": (play or {}).get("channel") or ""},
        })

    try:
        creator_rows = home._creator_rows(ro_relay, account) or []
    except Exception:  # noqa: BLE001
        creator_rows = []
    for row in creator_rows:
        if not isinstance(row, dict) or not row.get("title"):
            continue
        ts = _ts(row.get("pubdate") or row.get("at"))
        if ts > 0:
            day = _local_date(ts)
            if day < oldest or day > today:
                continue
            at = int(ts)
        else:
            day = today
            at = int(now_ts)
        play = dict(row["play"]) if isinstance(row.get("play"), dict) else None
        art_obj = row.get("art")
        art = str(art_obj.get("url") or "") if isinstance(art_obj, dict) else str(art_obj or "")
        _add_item(buckets, seen, day, {
            "id": str(row.get("id") or f"cal:up:{row['title']}"),
            "kind": "creator",
            "source": str(row.get("source") or ""),
            "title": str(row["title"]),
            "subtitle": str(row.get("subtitle") or "UP 主更新"),
            "art": art,
            "at": at,
            "play": play,
            "open": {"channel": (play or {}).get("channel") or ""},
        })


def _gather_cached_feeds(relay, caller, today: date, oldest: date, now_ts: float,
                         buckets: dict[date, list[dict]], seen: set[str]) -> None:
    feeds = getattr(relay, "account_feeds", None)
    if feeds is None:
        return
    cache = getattr(feeds, "_cache", None)
    if not isinstance(cache, dict):
        return
    lock = getattr(feeds, "lock", None)
    snapshot: list[tuple[str, list]] = []
    keys = ("bili_dyn", "yt_subs", "updates")
    if lock is not None:
        with lock:
            for rid in keys:
                hit = cache.get((caller.user, rid))
                if hit is not None and len(hit) >= 2 and isinstance(hit[1], list):
                    snapshot.append((rid, list(hit[1])))
    else:
        for rid in keys:
            hit = cache.get((caller.user, rid))
            if hit is not None and len(hit) >= 2 and isinstance(hit[1], list):
                snapshot.append((rid, list(hit[1])))

    for rid, entries in snapshot:
        for e in entries:
            if not isinstance(e, dict) or not e.get("title"):
                continue
            ts = _ts(e.get("date") or e.get("pubdate") or e.get("at"))
            if ts > 0:
                day = _local_date(ts)
                if day < oldest or day > today:
                    continue
                at = int(ts)
            else:
                day = today
                at = int(now_ts)
            if e.get("site") and e.get("id"):
                try:
                    m = accountfeeds.media(rid, e)
                except Exception:  # noqa: BLE001
                    m = None
            else:
                m = None
            if m is not None:
                item_id = str(m.get("id") or f"cal:feed:{rid}:{e.get('id')}")
                art_obj = m.get("art")
                art = str(art_obj.get("url") or "") if isinstance(art_obj, dict) else ""
                _add_item(buckets, seen, day, {
                    "id": item_id,
                    "kind": "creator",
                    "source": str(m.get("source") or ""),
                    "title": str(m.get("title") or e["title"]),
                    "subtitle": str(m.get("subtitle") or "关注的更新"),
                    "art": art,
                    "at": at,
                    "play": dict(m["play"]) if isinstance(m.get("play"), dict) else None,
                    "open": {"site": str(m.get("source") or ""), "id": str(e.get("id") or "")},
                })
            else:
                item_id = str(e.get("id") or f"cal:feed:{rid}:{e['title']}")
                art = str(e.get("art") or e.get("cover") or "")
                _add_item(buckets, seen, day, {
                    "id": item_id,
                    "kind": "creator",
                    "source": str(e.get("source") or e.get("site") or rid),
                    "title": str(e["title"]),
                    "subtitle": str(e.get("subtitle") or e.get("author") or "关注的更新"),
                    "art": art,
                    "at": at,
                    "play": dict(e["play"]) if isinstance(e.get("play"), dict) else None,
                    "open": {},
                })


def _gather_wishes(relay, caller, today: date, oldest: date, now_ts: float,
                   buckets: dict[date, list[dict]], seen: set[str],
                   hidden_hashes: set[str] | None = None,
                   kids_tags: set[str] | None = None,
                   user_tags: dict | None = None) -> None:
    library = getattr(relay, "library", None)
    if library is None:
        return
    rows: list[dict] = []
    custom = getattr(library, "wished_arrived", None)
    if callable(custom):
        try:
            got = custom(caller) or []
            if isinstance(got, list):
                rows = got
        except Exception:  # noqa: BLE001
            rows = []
    elif getattr(library, "boards", None) is not None:
        try:
            from .libdouban import home_rows as wished_rows
            rows = wished_rows(relay, caller) or []
        except Exception:  # noqa: BLE001
            rows = []

    for row in rows:
        if not isinstance(row, dict) or not row.get("title"):
            continue
        have = row.get("have") if isinstance(row.get("have"), dict) else {}
        have_item = str(have.get("item") or "").strip()
        have_show = str(have.get("show") or "").strip()
        play_obj = row.get("play") if isinstance(row.get("play"), dict) else {}
        play_id = str(play_obj.get("id") or "").strip()
        if hidden_hashes:
            if vault_mod.is_library_item_hidden(library, hidden_hashes, row):
                continue
            if have_item and vault_mod.is_library_item_hidden(library, hidden_hashes, have_item):
                continue
            if have_show and vault_mod.is_library_item_hidden(library, hidden_hashes, f"show:{have_show}"):
                continue
            if play_id and vault_mod.is_library_item_hidden(library, hidden_hashes, play_id):
                continue
        if kids_tags is not None:
            target = None
            item_fn = getattr(library, "item", None)
            if have_item and callable(item_fn):
                try:
                    target = item_fn(have_item)
                except Exception:  # noqa: BLE001
                    target = None
            elif play_id and callable(item_fn):
                try:
                    target = item_fn(play_id)
                except Exception:  # noqa: BLE001
                    target = None
            elif have_show:
                target = {
                    "id": have_show,
                    "show_id": have_show,
                    "kind": "show",
                    "title": str(row.get("title") or ""),
                }
                if have.get("season") is not None:
                    target["season"] = have.get("season")
            else:
                target = row
            if not isinstance(target, dict) or not _item_kids_allowed(library, target, kids_tags, user_tags):
                continue
        ts = _ts(row.get("got") or row.get("at") or row.get("added"))
        if ts > 0:
            day = _local_date(ts)
            if day < oldest or day > today:
                continue
            at = int(ts)
        else:
            day = today
            at = int(now_ts)
        art_obj = row.get("art")
        art = str(art_obj.get("url") or "") if isinstance(art_obj, dict) else str(art_obj or "")
        _add_item(buckets, seen, day, {
            "id": str(row.get("id") or f"wish:{row['title']}"),
            "kind": "wish",
            "source": str(row.get("source") or "library"),
            "title": str(row["title"]),
            "subtitle": str(row.get("subtitle") or "想看的到了"),
            "art": art,
            "at": at,
            "play": dict(row["play"]) if isinstance(row.get("play"), dict) else None,
            "open": {"wish": str(row.get("wish") or ""), "have": dict(row.get("have") or {})},
        })


def calendar(
    relay,
    caller,
    days: int = DEFAULT_DAYS,
    *,
    hidden_hashes: set[str] | None = None,
    kids_tags: set[str] | None = None,
    user_tags: dict | None = None,
) -> dict:
    """聚合最近 days（1..30）天的更新日历，纯本地/缓存读取，不发任何外网请求。"""
    n_days = max(MIN_DAYS, min(MAX_DAYS, int(days or DEFAULT_DAYS)))
    clock = getattr(relay, "clock", time.time)
    now_ts = float(clock())
    today = _local_date(now_ts)
    oldest = today - timedelta(days=n_days - 1)

    buckets: dict[date, list[dict]] = {}
    seen: set[str] = set()

    _gather_library(
        relay, today, oldest, now_ts, buckets, seen,
        hidden_hashes=hidden_hashes, kids_tags=kids_tags, user_tags=user_tags,
    )
    if kids_tags is None:
        _gather_account_rows(relay, caller, today, oldest, now_ts, buckets, seen)
        _gather_cached_feeds(relay, caller, today, oldest, now_ts, buckets, seen)
    _gather_wishes(
        relay, caller, today, oldest, now_ts, buckets, seen,
        hidden_hashes=hidden_hashes, kids_tags=kids_tags, user_tags=user_tags,
    )

    days_out: list[dict] = []
    all_items: list[dict] = []
    for day in sorted(buckets.keys(), reverse=True):
        items = sorted(buckets[day], key=lambda x: (-int(x.get("at") or 0), str(x.get("title") or "")))
        if not items:
            continue
        days_out.append({
            "date": day.isoformat(),
            "label": _day_label(day, today),
            "is_today": day == today,
            "items": items,
        })
        all_items.extend(items)

    all_items.sort(key=lambda x: (-int(x.get("at") or 0), str(x.get("title") or "")))
    latest = [
        {
            "id": it["id"],
            "title": it["title"],
            "subtitle": it["subtitle"],
            "route": _ROUTES.get(it["kind"], "#/"),
        }
        for it in all_items[:LATEST_MAX]
    ]
    return {
        "ok": True,
        "days": days_out,
        "total": len(all_items),
        "latest": latest,
    }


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
    days = _clamp_days(query.get("days")) if "days" in query and query.get("days") not in (None, "") else DEFAULT_DAYS
    uid = str(caller.user) if caller.user is not None else "default"
    sid = handler._session_id() if hasattr(handler, "_session_id") else ""
    vault = getattr(relay, "vault", None)
    hidden = vault.all_hidden_hashes(exclude_unlocked_for=(uid, sid)) if vault is not None else set()
    kids_store = getattr(relay, "kids", None)
    kr = kids_store.restriction(uid) if kids_store is not None else {"enabled": False, "allowed_tags": set()}
    kids_tags = kr["allowed_tags"] if kr.get("enabled") else None
    libtags = getattr(relay, "libtags", None)
    utags = libtags.user_map(uid) if (kids_tags is not None and libtags is not None) else None
    handler._json(calendar(relay, caller, days=days, hidden_hashes=hidden, kids_tags=kids_tags, user_tags=utags))
    return True
