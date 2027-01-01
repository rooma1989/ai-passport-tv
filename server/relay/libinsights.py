"""片库洞察与直播健康度（Milestone 8：#29 洗版雷达、#30 导演/演员作品集、#31 直播健康分与纯净 M3U 导出）。

纯标准库实现：
- upgrade_radar：扫描片库电影与剧集，找出高分（豆瓣/NFO ≥ min_rating 或个人评分 ≥ 4）但分辨率低于 1080p 的条目。
- person_filmography：按导演/演员姓名（子串、忽略大小写）聚合片库内的电影与剧集。
- live_health / export_clean_m3u：读取频道表与旁边的 .meta.json 检测结果，计算频道健康分（0..100），并安全导出无死链、防 CRLF 注入的纯净 M3U。
- safe_live_channels / safe_kiosk_library：给访客点播台（kiosk.py）使用的脱敏列表（无流地址、无文件路径，严格过滤所有隐私保险箱隐藏条目）。
"""

from __future__ import annotations

import hashlib
import math
import re
from pathlib import Path

from .. import channel_groups, routes as live_routes
from .vault import is_library_item_hidden as _vault_is_library_item_hidden

_CTRL_RE = re.compile(r"[\x00-\x1f\x7f]")
_EXT_RE = re.compile(r"\.[A-Za-z0-9]{1,8}$")

# 无探测高度时，先看文件名里是否已有 1080p / 4K 等高画质标记。
_HIGH_RES_RE = re.compile(
    r"(?i)(?<![0-9a-z])(?:2160p|4k|8k|uhd|1440p|2k|1080[pi]|fhd|bdremux|remux)(?![0-9a-z])"
)
# 低画质标记（按常见清晰度顺序检测；匹配前会去掉扩展名，避免 .ts 文件被误判为 TS 枪版；短词排除汉字边界，避免“普通TS封装”误判）。
_LOW_RES_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"(?i)(?<![0-9a-z])720p(?![0-9a-z])"), "720P"),
    (re.compile(r"(?i)(?<![0-9a-z])576p(?![0-9a-z])"), "576P"),
    (re.compile(r"(?i)(?<![0-9a-z])480p(?![0-9a-z])"), "480P"),
    (re.compile(r"(?i)(?<![0-9a-z])360p(?![0-9a-z])"), "360P"),
    (re.compile(r"(?i)(?<![0-9a-z\u3400-\u9fff])(?:hdcam|camrip|cam)(?![0-9a-z\u3400-\u9fff])"), "CAM"),
    (re.compile(r"(?i)(?<![0-9a-z\u3400-\u9fff])(?:hdts|telesync|ts)(?![0-9a-z\u3400-\u9fff])"), "TS"),
    (re.compile(r"(?i)(?<![0-9a-z\u3400-\u9fff])(?:dvdrip|dvdscr|dvd|vcd|rmvb)(?![0-9a-z\u3400-\u9fff])"), "DVD"),
    (re.compile(r"(?i)(?<![0-9a-z\u3400-\u9fff])(?:sdtv|hdtv)(?![0-9a-z\u3400-\u9fff])"), "HDTV"),
)


def _sha256_hex(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _clean_text(value, limit: int = 120) -> str:
    text = _CTRL_RE.sub(" ", str(value or ""))
    return " ".join(text.split())[:limit]


def _clean_m3u_attr(value, limit: int = 80) -> str:
    text = _CTRL_RE.sub("", str(value or ""))
    text = text.replace('"', "'")
    return " ".join(text.split())[:limit]


def _clean_m3u_name(value, limit: int = 120) -> str:
    text = _CTRL_RE.sub("", str(value or ""))
    return " ".join(text.split())[:limit]


def _clean_m3u_url(url) -> str:
    if not isinstance(url, str):
        return ""
    if _CTRL_RE.search(url) or any(ch.isspace() for ch in url):
        return ""
    if not url.startswith(("http://", "https://")):
        return ""
    return url


def _is_hidden(hidden: set[str] | None, candidates) -> bool:
    if not hidden:
        return False
    for raw in candidates:
        val = str(raw or "").strip()
        if not val:
            continue
        if _sha256_hex(val) in hidden:
            return True
        collapsed = " ".join(val.split())
        if collapsed and (
            _sha256_hex(collapsed) in hidden
            or _sha256_hex(collapsed.lower()) in hidden
            or _sha256_hex(collapsed.casefold()) in hidden
        ):
            return True
    return False


def _float_rating(value) -> float:
    if isinstance(value, bool) or value is None:
        return 0.0
    try:
        num = float(value)
    except (TypeError, ValueError):
        return 0.0
    if not math.isfinite(num) or num <= 0:
        return 0.0
    return round(min(10.0, num), 1)


def _int_year(value) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        y = int(value)
    except (TypeError, ValueError):
        return None
    return y if 1800 <= y <= 2100 else None


def _item_height(item: dict) -> int:
    media = item.get("media")
    if isinstance(media, dict):
        streams = media.get("streams")
        if isinstance(streams, list):
            for st in streams:
                if not isinstance(st, dict):
                    continue
                if st.get("t") == "video" and not st.get("pic"):
                    raw_h = st.get("h") if st.get("h") is not None else st.get("height")
                    try:
                        h = int(raw_h or 0)
                    except (TypeError, ValueError):
                        h = 0
                    if h > 0:
                        return h
    raw_h = item.get("height")
    try:
        h = int(raw_h or 0)
    except (TypeError, ValueError):
        h = 0
    return max(0, h)


def _resolution_from_height(height: int) -> str:
    if height >= 2000:
        return "4K"
    if height >= 1300:
        return "2K"
    if height >= 1080:
        return "1080P"
    if height >= 700:
        return "720P"
    if height > 0:
        return f"{height}P"
    return ""


def _strip_ext(text: str) -> str:
    return _EXT_RE.sub("", text or "")


def _detect_low_res_marker(item: dict) -> tuple[bool, str]:
    """无探测高度时，检查文件名/路径中的画质标记。

    返回 (is_high_res, low_res_label)。
    """
    raw_path = str(item.get("path") or "")
    folder, _, file_name = raw_path.rpartition("/")
    probe = f"{_strip_ext(file_name or raw_path)} {folder}"
    if _HIGH_RES_RE.search(probe):
        return True, ""
    for pat, label in _LOW_RES_PATTERNS:
        if pat.search(probe):
            return False, label
    return False, ""


def _user_rating_of(user_tags: dict | None, *keys: str) -> int:
    if not isinstance(user_tags, dict):
        return 0
    table = user_tags.get("items") if isinstance(user_tags.get("items"), dict) else user_tags
    best = 0
    for key in keys:
        if not key:
            continue
        entry = table.get(key)
        if not isinstance(entry, dict):
            continue
        raw = entry.get("rating")
        if isinstance(raw, bool):
            continue
        try:
            r = int(raw or 0)
        except (TypeError, ValueError):
            r = 0
        if r > best:
            best = r
    return max(0, min(5, best))


def _meta_entries(library) -> dict:
    meta = getattr(library, "meta", None)
    if meta is None or not hasattr(meta, "all"):
        return {}
    try:
        entries = meta.all()
    except Exception:
        return {}
    return entries if isinstance(entries, dict) else {}


def _show_key_of(library, name: str) -> str:
    if hasattr(library, "show_key"):
        return str(library.show_key(name or ""))
    return hashlib.sha1(" ".join((name or "").casefold().split()).encode("utf-8")).hexdigest()[:12]


def _meta_art_of(library, key: str, entry: dict | None) -> str:
    if not isinstance(entry, dict) or entry.get("state") != "matched":
        return ""
    if not (entry.get("poster") or entry.get("img")):
        return ""
    if hasattr(library, "_meta_art_url"):
        return str(library._meta_art_url(key, entry) or "")
    return f"api/library/meta-art/{key}"


def _custom_art_map(library) -> dict:
    fn = getattr(library, "_load_custom_art", None)
    if callable(fn):
        try:
            got = fn()
            return got if isinstance(got, dict) else {}
        except Exception:
            return {}
    return {}


def _custom_poster_of(library, key: str, custom_art: dict | None = None) -> str:
    if not key or not hasattr(library, "_custom_art_url"):
        return ""
    try:
        return str(library._custom_art_url(key, "poster", custom_art) or "")
    except Exception:
        return ""


def _movie_art_of(
    library,
    item: dict,
    key: str,
    matched: dict | None,
    custom_art: dict | None = None,
) -> str:
    custom = _custom_poster_of(library, key, custom_art)
    if custom:
        return custom
    if item.get("poster"):
        return f"api/library/art/{item['id']}"
    return _meta_art_of(library, key, matched)


def _show_art_of(
    library,
    episodes: list[dict],
    key: str,
    matched: dict | None,
    *,
    meta_key: str = "",
    custom_art: dict | None = None,
) -> str:
    custom = _custom_poster_of(library, key, custom_art)
    if custom:
        return custom
    if meta_key and meta_key != key:
        custom_meta = _custom_poster_of(library, meta_key, custom_art)
        if custom_meta:
            return custom_meta
    seasons = sorted({int(ep.get("season") or 1) for ep in episodes})
    for n in seasons:
        custom_season = _custom_poster_of(library, f"{key}-{n}", custom_art)
        if custom_season:
            return custom_season
    for ep in episodes:
        if ep.get("poster"):
            return f"api/library/art/{ep['id']}"
    return _meta_art_of(library, meta_key or key, matched)


def _matched_entry(entry) -> dict | None:
    if isinstance(entry, dict) and entry.get("state") == "matched":
        return entry
    return None


def _show_meta_with_key(entries: dict, show_id: str, episodes: list[dict]) -> tuple[str, dict | None]:
    base_key = "s" + show_id
    main = _matched_entry(entries.get(base_key))
    if main is not None:
        return base_key, main
    seasons = sorted({int(ep.get("season") or 1) for ep in episodes})
    for n in seasons:
        skey = f"s{show_id}-{n}"
        season_entry = _matched_entry(entries.get(skey))
        if season_entry is not None:
            return skey, season_entry
    return base_key, None


def _show_meta_entry(entries: dict, show_id: str, episodes: list[dict]) -> dict | None:
    return _show_meta_with_key(entries, show_id, episodes)[1]


def _collect_genres(matched: dict | None, *items: dict | None) -> list[str]:
    out: list[str] = []
    sources = [s for s in (matched, *items) if isinstance(s, dict)]
    for src in sources:
        for field in ("genres", "tags", "category"):
            val = src.get(field)
            if isinstance(val, str):
                for part in re.split(r"[,，/、]", val):
                    p = part.strip()
                    if p and p not in out:
                        out.append(p)
            elif isinstance(val, (list, tuple, set)):
                for raw in val:
                    p = str(raw or "").strip()
                    if p and p not in out:
                        out.append(p)
    return out


def _names_list(value) -> list[str]:
    if isinstance(value, str):
        parts = [p.strip() for p in re.split(r"[,，/、]", value)]
        return [p for p in parts if p]
    if isinstance(value, (list, tuple)):
        out: list[str] = []
        for row in value:
            if isinstance(row, dict):
                name = str(row.get("name") or "").strip()
            else:
                name = str(row or "").strip()
            if name and name not in out:
                out.append(name)
        return out
    return []


def _collect_people(matched: dict | None, item: dict | None = None) -> tuple[list[str], list[str]]:
    directors: list[str] = []
    actors: list[str] = []
    sources = [s for s in (matched, item) if isinstance(s, dict)]
    for src in sources:
        for field in ("directors", "director"):
            for name in _names_list(src.get(field)):
                if name not in directors:
                    directors.append(name)
        for field in ("actors", "cast"):
            for name in _names_list(src.get(field)):
                if name not in actors:
                    actors.append(name)
    return directors, actors


def _group_library(library) -> tuple[list[dict], dict[str, list[dict]]]:
    try:
        items = library.items()
    except Exception:
        return [], {}
    movies: list[dict] = []
    shows: dict[str, list[dict]] = {}
    for raw in items if isinstance(items, (list, tuple)) else ():
        if not isinstance(raw, dict):
            continue
        item_id = str(raw.get("id") or "").strip()
        if not item_id:
            continue
        if raw.get("kind") == "episode":
            show_id = _show_key_of(library, str(raw.get("show") or ""))
            shows.setdefault(show_id, []).append(raw)
        else:
            movies.append(raw)
    return movies, shows


def _movie_hidden_candidates(item: dict, key: str, matched: dict | None) -> tuple[str, ...]:
    iid = str(item.get("id") or "")
    out = [iid, f"lib:{iid}", f"library:{iid}", key, f"lib:{key}", str(item.get("title") or "")]
    if matched is not None:
        out.append(str(matched.get("title") or ""))
        out.append(str(matched.get("original") or ""))
    return tuple(out)


def _show_hidden_candidates(show_id: str, key: str, raw_title: str, episodes: list[dict], matched: dict | None) -> tuple[str, ...]:
    out = [show_id, f"lib:{show_id}", f"library:{show_id}", f"show:{show_id}", key, f"lib:{key}", raw_title]
    if matched is not None:
        out.append(str(matched.get("title") or ""))
        out.append(str(matched.get("original") or ""))
    for ep in episodes:
        eid = str(ep.get("id") or "")
        if eid:
            out.append(eid)
            out.append(f"lib:{eid}")
            out.append(f"library:{eid}")
    return tuple(out)


def _kiosk_art_url(raw_art: str) -> str:
    """将片库内部图片 URL 转换为访客点播台专用代理路径（不含令牌）。"""
    text = str(raw_art or "").strip()
    if not text:
        return ""
    path_only = text.split("?", 1)[0].lstrip("/")
    if path_only.startswith("api/library/art/"):
        iid = path_only[len("api/library/art/"):]
        return f"/tv/api/kiosk/art?kind=art&id={iid}" if iid else ""
    if path_only.startswith("api/library/meta-art/"):
        key = path_only[len("api/library/meta-art/"):]
        return f"/tv/api/kiosk/art?kind=meta&id={key}" if key else ""
    if path_only.startswith("api/library/custom-art/"):
        name = path_only[len("api/library/custom-art/"):]
        return f"/tv/api/kiosk/art?kind=custom&id={name}" if name else ""
    return ""


def _library_item_hidden(library, hidden_hashes: set[str] | None, item_or_id) -> bool:
    return _vault_is_library_item_hidden(library, hidden_hashes, item_or_id)


# ---------------------------------------------------------------- #29 洗版雷达


def upgrade_radar(
    relay,
    caller=None,
    *,
    min_rating: float = 7.5,
    user_tags: dict | None = None,
    hidden_hashes: set[str] | None = None,
) -> dict:
    """扫描片库电影与剧集，返回高分但画质低于 1080p 的待洗版条目。"""
    del caller  # 预留签名一致
    library = getattr(relay, "library", None)
    if library is None:
        return {"ok": True, "items": [], "total": 0}
    try:
        threshold = float(min_rating)
    except (TypeError, ValueError):
        threshold = 7.5
    if not math.isfinite(threshold):
        threshold = 7.5
    threshold = max(0.0, min(10.0, threshold))

    entries = _meta_entries(library)
    custom_art = _custom_art_map(library)
    movies, shows = _group_library(library)
    results: list[dict] = []

    for item in movies:
        iid = str(item.get("id") or "")
        key = "m" + iid
        matched = _matched_entry(entries.get(key))
        is_movie = item.get("kind") == "movie" or matched is not None
        if not is_movie:
            continue
        if _is_hidden(hidden_hashes, _movie_hidden_candidates(item, key, matched)) or _library_item_hidden(
            library, hidden_hashes, item
        ):
            continue
        title = (
            (str(matched.get("title") or "") if matched and not item.get("nfo") else "")
            or str(item.get("title") or "")
        ).strip()
        year = _int_year((matched or {}).get("year") or item.get("year"))
        rating = _float_rating((matched or {}).get("rating") or item.get("rating"))
        user_rating = _user_rating_of(user_tags, key, iid, f"lib:{iid}", f"lib:{key}")
        if not (rating >= threshold or user_rating >= 4):
            continue

        height = _item_height(item)
        if height > 0:
            if height >= 1080:
                continue
            res_label = _resolution_from_height(height)
        else:
            is_high, low_label = _detect_low_res_marker(item)
            if is_high or not low_label:
                continue
            res_label = low_label

        suggest = f"{title} {year} 1080p".strip() if year else f"{title} 1080p".strip()
        results.append({
            "id": iid,
            "key": key,
            "kind": "movie",
            "title": title,
            "year": year,
            "rating": rating if rating > 0 else None,
            "user_rating": user_rating,
            "resolution": res_label,
            "height": height,
            "genres": _collect_genres(matched, item),
            "art": _movie_art_of(library, item, key, matched, custom_art=custom_art),
            "suggest_query": suggest,
        })

    for show_id, episodes in shows.items():
        if not episodes:
            continue
        key = "s" + show_id
        meta_key, matched = _show_meta_with_key(entries, show_id, episodes)
        raw_show = str(episodes[0].get("show") or "").strip()
        if _is_hidden(hidden_hashes, _show_hidden_candidates(show_id, key, raw_show, episodes, matched)) or _library_item_hidden(
            library, hidden_hashes, key
        ):
            continue
        nfo_show = any(ep.get("nfo_show") for ep in episodes)
        title = (
            (str(matched.get("title") or "") if matched and not nfo_show else "")
            or raw_show
        ).strip()
        year = _int_year((matched or {}).get("year") or next((ep.get("year") for ep in episodes if ep.get("year")), None))
        rating = _float_rating((matched or {}).get("rating") or next((ep.get("rating") for ep in episodes if ep.get("rating")), None))
        user_rating = _user_rating_of(user_tags, key, meta_key, show_id, f"lib:{show_id}", f"lib:{key}")
        if not (rating >= threshold or user_rating >= 4):
            continue

        best_height = max(_item_height(ep) for ep in episodes)
        if best_height > 0:
            if best_height >= 1080:
                continue
            res_label = _resolution_from_height(best_height)
        else:
            flags = [_detect_low_res_marker(ep) for ep in episodes]
            if any(is_high for is_high, _ in flags):
                continue
            low_label = next((lbl for _, lbl in flags if lbl), "")
            if not low_label:
                continue
            res_label = low_label

        suggest = f"{title} {year} 1080p".strip() if year else f"{title} 1080p".strip()
        results.append({
            "id": show_id,
            "key": key,
            "kind": "show",
            "title": title,
            "year": year,
            "rating": rating if rating > 0 else None,
            "user_rating": user_rating,
            "resolution": res_label,
            "height": best_height,
            "genres": _collect_genres(matched, *episodes),
            "art": _show_art_of(library, episodes, key, matched, meta_key=meta_key, custom_art=custom_art),
            "suggest_query": suggest,
        })

    results.sort(key=lambda r: (
        -(float(r["rating"]) if r["rating"] is not None else 0.0),
        -int(r["user_rating"] or 0),
        str(r["title"] or "").casefold(),
    ))
    return {"ok": True, "items": results, "total": len(results)}


# ---------------------------------------------------------------- #30 导演 / 演员作品集


def person_filmography(
    relay,
    caller=None,
    name: str = "",
    *,
    hidden_hashes: set[str] | None = None,
) -> dict:
    """按导演或演员姓名（忽略大小写子串）检索片库内作品集。"""
    del caller
    if not isinstance(name, str):
        return {"ok": False, "error": "请输入 1–60 个字符的人名"}
    cleaned = _clean_text(name, 120)
    if not cleaned or len(cleaned) > 60:
        return {"ok": False, "error": "请输入 1–60 个字符的人名"}
    needle = cleaned.casefold()

    library = getattr(relay, "library", None)
    if library is None:
        return {
            "ok": True,
            "name": cleaned,
            "movies": [],
            "shows": [],
            "role_counts": {"director": 0, "actor": 0},
            "total": 0,
        }

    entries = _meta_entries(library)
    custom_art = _custom_art_map(library)
    raw_movies, raw_shows = _group_library(library)
    movies_out: list[dict] = []
    shows_out: list[dict] = []
    director_count = 0
    actor_count = 0

    for item in raw_movies:
        iid = str(item.get("id") or "")
        key = "m" + iid
        matched = _matched_entry(entries.get(key))
        if _is_hidden(hidden_hashes, _movie_hidden_candidates(item, key, matched)) or _library_item_hidden(
            library, hidden_hashes, item
        ):
            continue
        directors, actors = _collect_people(matched, item)
        roles: list[str] = []
        if any(needle in p.casefold() for p in directors):
            roles.append("director")
        if any(needle in p.casefold() for p in actors):
            roles.append("actor")
        if not roles:
            continue
        if "director" in roles:
            director_count += 1
        if "actor" in roles:
            actor_count += 1
        title = (
            (str(matched.get("title") or "") if matched and not item.get("nfo") else "")
            or str(item.get("title") or "")
        ).strip()
        year = _int_year((matched or {}).get("year") or item.get("year"))
        rating = _float_rating((matched or {}).get("rating") or item.get("rating"))
        movies_out.append({
            "id": iid,
            "key": key,
            "kind": "movie",
            "title": title,
            "year": year,
            "rating": rating if rating > 0 else None,
            "genres": _collect_genres(matched, item),
            "art": _movie_art_of(library, item, key, matched, custom_art=custom_art),
            "roles": roles,
        })

    for show_id, episodes in raw_shows.items():
        if not episodes:
            continue
        key = "s" + show_id
        meta_key, matched = _show_meta_with_key(entries, show_id, episodes)
        raw_show = str(episodes[0].get("show") or "").strip()
        if _is_hidden(hidden_hashes, _show_hidden_candidates(show_id, key, raw_show, episodes, matched)) or _library_item_hidden(
            library, hidden_hashes, key
        ):
            continue
        directors, actors = _collect_people(matched, episodes[0])
        roles = []
        if any(needle in p.casefold() for p in directors):
            roles.append("director")
        if any(needle in p.casefold() for p in actors):
            roles.append("actor")
        if not roles:
            continue
        if "director" in roles:
            director_count += 1
        if "actor" in roles:
            actor_count += 1
        nfo_show = any(ep.get("nfo_show") for ep in episodes)
        title = (
            (str(matched.get("title") or "") if matched and not nfo_show else "")
            or raw_show
        ).strip()
        year = _int_year((matched or {}).get("year") or next((ep.get("year") for ep in episodes if ep.get("year")), None))
        rating = _float_rating((matched or {}).get("rating") or next((ep.get("rating") for ep in episodes if ep.get("rating")), None))
        shows_out.append({
            "id": show_id,
            "key": key,
            "kind": "show",
            "title": title,
            "year": year,
            "rating": rating if rating > 0 else None,
            "genres": _collect_genres(matched, *episodes),
            "art": _show_art_of(library, episodes, key, matched, meta_key=meta_key, custom_art=custom_art),
            "roles": roles,
        })

    sort_key = lambda r: (
        -int(r["year"] or 0),
        -(float(r["rating"]) if r["rating"] is not None else 0.0),
        str(r["title"] or "").casefold(),
    )
    movies_out.sort(key=sort_key)
    shows_out.sort(key=sort_key)
    return {
        "ok": True,
        "name": cleaned,
        "movies": movies_out,
        "shows": shows_out,
        "role_counts": {"director": director_count, "actor": actor_count},
        "total": len(movies_out) + len(shows_out),
    }


# ---------------------------------------------------------------- #31 直播健康分与纯净 M3U 导出


def _latency_score(ms: int | None) -> int:
    if ms is None:
        return 75
    if ms < 300:
        return 100
    if ms < 800:
        return 90
    if ms < 1500:
        return 75
    if ms < 3000:
        return 60
    return 50


def _read_channel_records(relay) -> list[dict]:
    """解析 relay.main_channels 与旁边的 .meta.json 检测信息。"""
    path = getattr(relay, "main_channels", None)
    if path is None:
        return []
    path = Path(path)
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return []
    meta = live_routes.read_meta(path)
    records: list[dict] = []
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        parts = [p.strip() for p in line.split("|")]
        if len(parts) not in (3, 4):
            continue
        cid, name, primary_url = parts[0], parts[1], parts[2]
        if not cid or not name or not primary_url.startswith(("http://", "https://")):
            continue
        entry = meta.get(cid) if isinstance(meta.get(cid), dict) else {}
        checks = entry.get("checks") if isinstance(entry.get("checks"), dict) else {}
        all_urls = [primary_url]
        seen = {primary_url}
        for backup in live_routes.backups_of(entry):
            burl = backup.get("url") or ""
            if burl and burl not in seen:
                seen.add(burl)
                all_urls.append(burl)

        ok_candidates: list[tuple[bool, int, str]] = []
        unchecked_urls: list[str] = []
        ok_lines = 0
        dead_lines = 0
        for u in all_urls:
            mark = live_routes.fingerprint(u)
            chk = checks.get(mark) if isinstance(checks.get(mark), dict) else None
            if chk is None:
                unchecked_urls.append(u)
                continue
            if chk.get("ok") is True:
                ok_lines += 1
                raw_ms = chk.get("ms")
                ms = raw_ms if isinstance(raw_ms, int) and not isinstance(raw_ms, bool) and raw_ms > 0 else None
                ok_candidates.append((ms is None, ms or 0, u))
            elif chk.get("ok") is False:
                dead_lines += 1
            else:
                unchecked_urls.append(u)

        total_lines = len(all_urls)
        best_ms: int | None = None
        best_url = ""
        if ok_candidates:
            ok_candidates.sort(key=lambda t: (t[0], t[1]))
            missing_ms, ms_val, best_url = ok_candidates[0]
            best_ms = None if missing_ms else ms_val
            ratio = ok_lines / total_lines
            base = _latency_score(best_ms)
            score = int(round(max(1, min(100, base * (0.4 + 0.6 * ratio)))))
            status = "healthy" if dead_lines == 0 and score >= 60 else "degraded"
        elif dead_lines == total_lines:
            score = 0
            status = "dead"
            best_url = ""
        else:
            best_url = unchecked_urls[0] if unchecked_urls else ""
            if dead_lines == 0:
                score = 65
                status = "unknown"
            else:
                score = int(round(65 * (len(unchecked_urls) / total_lines)))
                status = "degraded"

        group = channel_groups.classify(cid, name)
        records.append({
            "id": cid,
            "name": name,
            "group": group,
            "score": score,
            "best_ms": best_ms,
            "ok_lines": ok_lines,
            "total_lines": total_lines,
            "status": status,
            "_best_url": best_url,
        })
    return records


def live_health(relay) -> dict:
    """计算直播频道健康分与摘要（不暴露原始流地址）。"""
    records = _read_channel_records(relay)
    channels = [
        {
            "id": r["id"],
            "name": r["name"],
            "group": r["group"],
            "score": r["score"],
            "best_ms": r["best_ms"],
            "ok_lines": r["ok_lines"],
            "total_lines": r["total_lines"],
            "status": r["status"],
        }
        for r in records
    ]
    channels.sort(key=lambda c: (-c["score"], c["best_ms"] is None, c["best_ms"] or 0, c["name"].casefold()))
    healthy = sum(1 for c in channels if c["status"] == "healthy")
    degraded = sum(1 for c in channels if c["status"] == "degraded")
    dead = sum(1 for c in channels if c["status"] == "dead")
    avg_score = int(round(sum(c["score"] for c in channels) / len(channels))) if channels else 0
    return {
        "ok": True,
        "channels": channels,
        "summary": {
            "total": len(channels),
            "healthy": healthy,
            "degraded": degraded,
            "dead": dead,
            "avg_score": avg_score,
        },
    }


def export_clean_m3u(relay, *, min_score: int = 50) -> str:
    """导出仅包含 score >= min_score 且非死链的纯净 M3U（严格防 CRLF/M3U 注入）。"""
    try:
        threshold = int(min_score)
    except (TypeError, ValueError):
        threshold = 50
    threshold = max(0, min(100, threshold))

    records = _read_channel_records(relay)
    records.sort(key=lambda r: (-r["score"], r["best_ms"] is None, r["best_ms"] or 0, r["name"].casefold()))

    lines = ["#EXTM3U"]
    for rec in records:
        if rec["status"] == "dead" or rec["score"] < threshold:
            continue
        url = _clean_m3u_url(rec.get("_best_url"))
        if not url:
            continue
        safe_id = _clean_m3u_attr(rec["id"], 64)
        safe_group = _clean_m3u_attr(rec["group"], 40)
        safe_name = _clean_m3u_name(rec["name"], 120) or safe_id or "Channel"
        lines.append(f'#EXTINF:-1 tvg-id="{safe_id}" group-title="{safe_group}",{safe_name}')
        lines.append(url)
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------- #32 访客点播台脱敏目录


def safe_live_channels(relay) -> list[dict]:
    """仅返回直播频道的 id / name / group（绝不含流地址或 UA）。"""
    return [
        {"id": r["id"], "name": r["name"], "group": r["group"]}
        for r in _read_channel_records(relay)
    ]


def safe_kiosk_library(relay, *, hidden_hashes: set[str] | None = None) -> tuple[list[dict], list[dict]]:
    """返回访客点播台可见的非保险箱电影与剧集列表（无路径、无流地址）。"""
    library = getattr(relay, "library", None)
    if library is None:
        return [], []
    entries = _meta_entries(library)
    custom_art = _custom_art_map(library)
    raw_movies, raw_shows = _group_library(library)
    movies: list[dict] = []
    shows: list[dict] = []

    for item in raw_movies:
        iid = str(item.get("id") or "")
        key = "m" + iid
        matched = _matched_entry(entries.get(key))
        if item.get("kind") != "movie" and matched is None:
            continue
        if _is_hidden(hidden_hashes, _movie_hidden_candidates(item, key, matched)) or _library_item_hidden(
            library, hidden_hashes, item
        ):
            continue
        title = (
            (str(matched.get("title") or "") if matched and not item.get("nfo") else "")
            or str(item.get("title") or "")
        ).strip()
        art_url = _kiosk_art_url(_movie_art_of(library, item, key, matched, custom_art=custom_art))
        movies.append({
            "id": iid,
            "key": key,
            "kind": "movie",
            "title": title,
            "year": _int_year((matched or {}).get("year") or item.get("year")),
            "rating": _float_rating((matched or {}).get("rating") or item.get("rating")) or None,
            "art": art_url,
            "poster": art_url,
        })

    for show_id, episodes in raw_shows.items():
        if not episodes:
            continue
        key = "s" + show_id
        meta_key, matched = _show_meta_with_key(entries, show_id, episodes)
        raw_show = str(episodes[0].get("show") or "").strip()
        if _is_hidden(hidden_hashes, _show_hidden_candidates(show_id, key, raw_show, episodes, matched)) or _library_item_hidden(
            library, hidden_hashes, key
        ):
            continue
        nfo_show = any(ep.get("nfo_show") for ep in episodes)
        title = (
            (str(matched.get("title") or "") if matched and not nfo_show else "")
            or raw_show
        ).strip()
        art_url = _kiosk_art_url(
            _show_art_of(library, episodes, key, matched, meta_key=meta_key, custom_art=custom_art)
        )
        shows.append({
            "id": show_id,
            "key": key,
            "kind": "show",
            "title": title,
            "year": _int_year((matched or {}).get("year") or next((ep.get("year") for ep in episodes if ep.get("year")), None)),
            "rating": _float_rating((matched or {}).get("rating") or next((ep.get("rating") for ep in episodes if ep.get("rating")), None)) or None,
            "art": art_url,
            "poster": art_url,
            "episodes": len(episodes),
        })

    movies.sort(key=lambda r: (-(r["year"] or 0), str(r["title"] or "").casefold()))
    shows.sort(key=lambda r: (-(r["year"] or 0), str(r["title"] or "").casefold()))
    return movies, shows
