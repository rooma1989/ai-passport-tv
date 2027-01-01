"""自动电影系列合集与智能规则集合（#6 Auto Movie Franchises & Smart Rule Collections）。

只在自建 / 电脑客户端提供；云端、访客和未登录请求一律 404。自定义智能规则存在数据目录的
smart-collections.json（0600，原子写入，最多 30 条）。

    GET  /api/collections          返回自动电影系列合集（franchises）与内置 + 自定义智能集合（smart）
    POST /api/collections/create   创建自定义智能规则集合
    POST /api/collections/delete   删除自定义智能规则集合（内置规则不可删除，返回 400）
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import secrets
import threading
import time
from pathlib import Path

from . import home, kids as kids_mod, libmeta, vault as vault_mod

PREFIX = "/api/collections"
MAX_RULES = 30
MAX_NAME_LEN = 60
MAX_FILTER_LEN = 40
MAX_TAG_FILTER_LEN = 20
MAX_BODY_BYTES = 32 * 1024

ALLOWED_KINDS = ("all", "movie", "show")
ALLOWED_RESOLUTIONS = ("", "4K", "1080P")

_RULE_ID_RE = re.compile(r"^sc_[0-9a-f]{8}$")
_CTRL_RE = re.compile(r"[\x00-\x1f\x7f]")

_SUBTITLE_SEPS = ("：", ": ", " - ", "—", "–")
_DOT_YU_RE = re.compile(r"^(.{2,10}?·.{1,8}?)与")
_SEQUEL_PATTERNS = (
    re.compile(r"\s*第[一二三四五六七八九十\d]+[部季篇弹集]$"),
    re.compile(r"(?i)\s*\bPart\s*(?:\d+|One|Two|Three|Four|Five|I{1,3}|IV|VI{0,3}|IX|X)$"),
    re.compile(r"(?i)\s*\bVol\.?\s*\d+$"),
    re.compile(r"\s+(?:II|III|IV|VI|VII|VIII|IX|X)$"),
    re.compile(r"\s*[上中下]篇$"),
    re.compile(r"(?:(?<=[\u3400-\u9fff])|\s+)[1-9]\d?$"),
)

BUILTIN_RULES: tuple[dict, ...] = (
    {
        "id": "bi_high_rated",
        "name": "高分佳作（≥ 8.0）",
        "builtin": True,
        "rule": {"min_rating": 8.0},
    },
    {
        "id": "bi_unwatched_movies",
        "name": "未看电影",
        "builtin": True,
        "rule": {"kind": "movie", "unwatched_only": True},
    },
    {
        "id": "bi_short_movies",
        "name": "下饭短片（≤ 100 分钟）",
        "builtin": True,
        "rule": {"kind": "movie", "max_minutes": 100},
    },
    {
        "id": "bi_recent_30d",
        "name": "近 30 天入库",
        "builtin": True,
        "rule": {"recent_days": 30},
    },
)
BUILTIN_IDS = frozenset(r["id"] for r in BUILTIN_RULES)


# ---------------------------------------------------------------- 自动电影系列（纯函数）

def franchise_stem(title: str) -> str:
    """从电影片名提取系列词干：去副标题分隔符、特定「·...与」前缀及末尾续集编号。"""
    raw = " ".join(str(title or "").strip().split())
    if not raw:
        return ""
    stem = raw

    # 按最靠前的显式副标题分隔符切分（头部至少 2 个字符）
    best_idx = -1
    for sep in _SUBTITLE_SEPS:
        idx = stem.find(sep)
        if idx >= 2 and (best_idx < 0 or idx < best_idx):
            best_idx = idx
    if best_idx >= 2:
        head = stem[:best_idx].strip()
        if len(head) >= 2:
            stem = head

    # 如「哈利·波特与魔法石」→「哈利·波特」（避免对普通片名误拆「与」）
    dot_yu = _DOT_YU_RE.match(stem)
    if dot_yu is not None:
        head = dot_yu.group(1).strip()
        if len(head) >= 2:
            stem = head

    # 循环剥离末尾续集标记（每次剥离后仍需 >= 2 字符）
    while True:
        changed = False
        for pat in _SEQUEL_PATTERNS:
            cand = pat.sub("", stem).rstrip(" \t·:：-—–")
            if cand != stem and len(cand) >= 2:
                stem = cand
                changed = True
                break
        if not changed:
            break

    return stem.strip(" \t·:：-—–") or raw


def _valid_year(val) -> int | None:
    if isinstance(val, bool) or val is None:
        return None
    try:
        y = int(val)
    except (TypeError, ValueError):
        return None
    return y if 1800 <= y <= 2100 else None


def auto_franchises(movies: list[dict]) -> list[dict]:
    """将 >= 2 部不同电影按规范化的系列词干自动归组为电影系列合集。"""
    groups: dict[str, dict] = {}
    for mv in movies:
        if not isinstance(mv, dict):
            continue
        title = str(mv.get("title") or "").strip()
        if not title:
            continue
        stem = franchise_stem(title)
        key = libmeta.norm(stem)
        if len(key) < 2:
            continue
        bucket = groups.setdefault(key, {"stems": [], "items": [], "seen_ids": set()})
        mid = str(mv.get("id") or "")
        if mid:
            if mid in bucket["seen_ids"]:
                continue
            bucket["seen_ids"].add(mid)
        bucket["stems"].append(stem)
        bucket["items"].append(dict(mv))

    result: list[dict] = []
    for key, bucket in groups.items():
        items = bucket["items"]
        if len(items) < 2:
            continue
        items.sort(key=lambda it: (_valid_year(it.get("year")) or 9999, str(it.get("title") or "")))
        stems = bucket["stems"]
        display_name = min(stems, key=lambda s: (-stems.count(s), len(s), s))
        years = sorted({y for it in items if (y := _valid_year(it.get("year"))) is not None})
        if not years:
            year_span = ""
        elif years[0] == years[-1]:
            year_span = str(years[0])
        else:
            year_span = f"{years[0]}–{years[-1]}"
        covers: list[str] = []
        for it in items:
            art = str(it.get("art") or "").strip()
            if art and art not in covers:
                covers.append(art)
                if len(covers) >= 4:
                    break
        result.append({
            "id": "fr_" + hashlib.sha1(key.encode("utf-8")).hexdigest()[:10],
            "name": display_name,
            "count": len(items),
            "year_span": year_span,
            "covers": covers,
            "items": items,
        })

    result.sort(key=lambda fr: (-fr["count"], fr["name"]))
    return result


# ---------------------------------------------------------------- 智能规则（纯函数）

def _safe_float(value) -> float | None:
    if isinstance(value, bool) or value is None or value == "":
        return None
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    return num if math.isfinite(num) else None


def _safe_int(value) -> int | None:
    if isinstance(value, bool) or value is None or value == "":
        return None
    try:
        num = int(float(value))
    except (TypeError, ValueError):
        return None
    return num


def _clean_line(value, limit: int) -> str:
    text = _CTRL_RE.sub(" ", str(value or ""))
    return " ".join(text.split())[:limit]


def _validate_rule_body(body: dict) -> tuple[str | None, dict | None, str]:
    if not isinstance(body, dict):
        return None, None, "请求格式不对"
    raw_name = body.get("name")
    if not isinstance(raw_name, str):
        return None, None, "集合名称格式不对"
    name = _clean_line(raw_name, MAX_NAME_LEN + 1)
    if not name:
        return None, None, "集合名称不能为空"
    if len(name) > MAX_NAME_LEN:
        return None, None, f"集合名称不能超过 {MAX_NAME_LEN} 个字"

    rule: dict = {}

    if "kind" in body and body.get("kind") not in (None, ""):
        kind = str(body["kind"]).strip().lower()
        if kind not in ALLOWED_KINDS:
            return None, None, "片种筛选只支持 all / movie / show"
        if kind != "all":
            rule["kind"] = kind

    if "min_rating" in body and body.get("min_rating") not in (None, ""):
        rating = _safe_float(body["min_rating"])
        if rating is None or not (0.0 <= rating <= 10.0):
            return None, None, "最低评分范围应为 0–10"
        if rating > 0:
            rule["min_rating"] = round(rating, 1)

    if "genre" in body and body.get("genre") not in (None, ""):
        if not isinstance(body["genre"], str):
            return None, None, "类型筛选格式不对"
        genre = _clean_line(body["genre"], MAX_FILTER_LEN)
        if genre:
            rule["genre"] = genre

    if "country" in body and body.get("country") not in (None, ""):
        if not isinstance(body["country"], str):
            return None, None, "地区筛选格式不对"
        country = _clean_line(body["country"], MAX_FILTER_LEN)
        if country:
            rule["country"] = country

    if "resolution" in body and body.get("resolution") not in (None, ""):
        res = str(body["resolution"]).strip().upper()
        if res not in ALLOWED_RESOLUTIONS:
            return None, None, "分辨率只支持 4K / 1080P"
        if res:
            rule["resolution"] = res

    if "unwatched_only" in body and body.get("unwatched_only") not in (None, False, ""):
        if not isinstance(body["unwatched_only"], bool):
            return None, None, "未看筛选格式不对"
        if body["unwatched_only"]:
            rule["unwatched_only"] = True

    if "max_minutes" in body and body.get("max_minutes") not in (None, ""):
        mins = _safe_int(body["max_minutes"])
        if mins is None or not (1 <= mins <= 1000):
            return None, None, "最长片长范围应为 1–1000 分钟"
        rule["max_minutes"] = mins

    year_from = None
    if "year_from" in body and body.get("year_from") not in (None, ""):
        year_from = _safe_int(body["year_from"])
        if year_from is None or not (1800 <= year_from <= 2100):
            return None, None, "起始年份范围应为 1800–2100"
        rule["year_from"] = year_from

    year_to = None
    if "year_to" in body and body.get("year_to") not in (None, ""):
        year_to = _safe_int(body["year_to"])
        if year_to is None or not (1800 <= year_to <= 2100):
            return None, None, "结束年份范围应为 1800–2100"
        rule["year_to"] = year_to

    if year_from is not None and year_to is not None and year_from > year_to:
        return None, None, "起始年份不能大于结束年份"

    if "recent_days" in body and body.get("recent_days") not in (None, ""):
        rd = _safe_int(body["recent_days"])
        if rd is None or not (1 <= rd <= 3650):
            return None, None, "入库天数范围应为 1–3650"
        rule["recent_days"] = rd

    if "tag" in body and body.get("tag") not in (None, ""):
        if not isinstance(body["tag"], str):
            return None, None, "标签筛选格式不对"
        if _CTRL_RE.search(body["tag"]):
            return None, None, "标签筛选不能包含控制字符"
        tag = body["tag"].strip()
        if len(tag) > MAX_TAG_FILTER_LEN:
            return None, None, f"标签筛选不能超过 {MAX_TAG_FILTER_LEN} 个字"
        if tag:
            rule["tag"] = tag

    if "min_user_rating" in body and body.get("min_user_rating") not in (None, ""):
        mur = body["min_user_rating"]
        if isinstance(mur, bool) or not isinstance(mur, int) or not (1 <= mur <= 5):
            return None, None, "个人最低评分范围应为 1–5"
        rule["min_user_rating"] = mur

    return name, rule, ""


def describe_rule(rule: dict) -> str:
    parts: list[str] = []
    kind = str(rule.get("kind") or "all").lower()
    if kind == "movie":
        parts.append("电影")
    elif kind == "show":
        parts.append("剧集")
    if rule.get("min_rating") is not None:
        parts.append(f"评分 ≥ {rule['min_rating']}")
    if rule.get("genre"):
        parts.append(f"类型含「{rule['genre']}」")
    if rule.get("country"):
        parts.append(f"地区含「{rule['country']}」")
    if rule.get("resolution"):
        parts.append(str(rule["resolution"]))
    if rule.get("unwatched_only"):
        parts.append("未看")
    if rule.get("max_minutes") is not None:
        parts.append(f"≤ {rule['max_minutes']} 分钟")
    yf, yt = rule.get("year_from"), rule.get("year_to")
    if yf is not None and yt is not None:
        parts.append(f"{yf}–{yt} 年")
    elif yf is not None:
        parts.append(f"{yf} 年起")
    elif yt is not None:
        parts.append(f"{yt} 年前")
    if rule.get("recent_days") is not None:
        parts.append(f"近 {rule['recent_days']} 天入库")
    if rule.get("tag"):
        parts.append(f"标签「{rule['tag']}」")
    if rule.get("min_user_rating") is not None:
        parts.append(f"个人评分 ≥ {rule['min_user_rating']} 星")
    return " · ".join(parts) if parts else "全部片库"


def _entry_user_meta(entry: dict, user_tags: dict | None) -> dict | None:
    if not isinstance(user_tags, dict):
        return None
    eid = str(entry.get("id") or "")
    if not eid:
        return None
    meta = user_tags.get(eid)
    if meta is None:
        meta = user_tags.get("lib:" + eid)
    return meta if isinstance(meta, dict) else None


def match_smart_rule(
    entry: dict,
    rule: dict,
    watched_ids: set[str],
    now: float,
    user_tags: dict | None = None,
) -> bool:
    """判断一条归一化片库条目是否命中智能规则。"""
    if not isinstance(entry, dict) or not isinstance(rule, dict):
        return False

    kind = str(rule.get("kind") or "all").strip().lower()
    if kind in ("movie", "show") and str(entry.get("kind") or "").lower() != kind:
        return False

    if rule.get("min_rating") is not None:
        req = _safe_float(rule.get("min_rating"))
        rating = _safe_float(entry.get("rating"))
        if req is not None and req > 0:
            if rating is None or rating < req:
                return False

    genre = str(rule.get("genre") or "").strip().casefold()
    if genre:
        genres = entry.get("genres") or []
        if not any(genre in str(g or "").casefold() for g in genres):
            return False

    country = str(rule.get("country") or "").strip().casefold()
    if country:
        countries = entry.get("countries") or []
        if not any(country in str(c or "").casefold() for c in countries):
            return False

    res_req = str(rule.get("resolution") or "").strip().upper()
    if res_req in ("4K", "1080P"):
        entry_res = str(entry.get("resolution") or "").strip().upper()
        height = _safe_int(entry.get("height")) or 0
        if res_req == "4K":
            if not (entry_res == "4K" or height >= 2000):
                return False
        else:
            if not (entry_res == "1080P" or 1000 <= height < 2000):
                return False

    if rule.get("unwatched_only"):
        eid = str(entry.get("id") or "")
        if eid and eid in watched_ids:
            return False

    if rule.get("max_minutes") is not None:
        max_min = _safe_float(rule.get("max_minutes"))
        dur = _safe_float(entry.get("duration")) or 0.0
        if max_min is not None and max_min > 0:
            if dur <= 0 or dur > max_min * 60.0:
                return False

    year_from = _safe_int(rule.get("year_from"))
    year_to = _safe_int(rule.get("year_to"))
    if year_from is not None or year_to is not None:
        yr = _valid_year(entry.get("year"))
        if yr is None:
            return False
        if year_from is not None and yr < year_from:
            return False
        if year_to is not None and yr > year_to:
            return False

    recent_days = _safe_float(rule.get("recent_days"))
    if recent_days is not None and recent_days > 0:
        added = _safe_float(entry.get("added")) or 0.0
        cutoff = max(0.0, float(now) - recent_days * 86400.0)
        if added <= 0 or added < cutoff:
            return False

    tag_req = str(rule.get("tag") or "").strip().casefold()
    if tag_req:
        umeta = _entry_user_meta(entry, user_tags)
        tags = umeta.get("tags") if umeta is not None and isinstance(umeta.get("tags"), list) else []
        if not any(str(t or "").strip().casefold() == tag_req for t in tags):
            return False

    if rule.get("min_user_rating") is not None:
        req = rule.get("min_user_rating")
        if isinstance(req, int) and not isinstance(req, bool) and req > 0:
            umeta = _entry_user_meta(entry, user_tags)
            urating = umeta.get("rating") if umeta is not None else 0
            if isinstance(urating, bool) or not isinstance(urating, int) or urating < req:
                return False

    return True


# ---------------------------------------------------------------- 存储（<state_dir>/smart-collections.json）

class Store:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.lock = threading.RLock()

    def load(self) -> list[dict]:
        with self.lock:
            try:
                data = json.loads(self.path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                return []
            if isinstance(data, dict):
                raw = data.get("rules")
            elif isinstance(data, list):
                raw = data
            else:
                return []
            if not isinstance(raw, list):
                return []
            out: list[dict] = []
            for item in raw:
                if not isinstance(item, dict):
                    continue
                rid = str(item.get("id") or "")
                if not _RULE_ID_RE.match(rid):
                    continue
                name = _clean_line(item.get("name") or "", MAX_NAME_LEN)
                rule = item.get("rule") if isinstance(item.get("rule"), dict) else {}
                if not name:
                    continue
                out.append({
                    "id": rid,
                    "name": name,
                    "builtin": False,
                    "rule": dict(rule),
                    "created_at": int(item.get("created_at") or 0),
                })
            return out

    def save(self, rules: list[dict]) -> None:
        with self.lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_name(f".{self.path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as handle:
                    json.dump({"rules": rules}, handle, ensure_ascii=False)
                os.chmod(tmp, 0o600)
                os.replace(tmp, self.path)
            except BaseException:
                try:
                    os.unlink(tmp)
                except OSError:
                    pass
                raise

    def update(self, change) -> list[dict]:
        with self.lock:
            rules = self.load()
            change(rules)
            self.save(rules)
            return rules


# ---------------------------------------------------------------- 服务

def _resolution_label(height: int) -> str:
    if height >= 2000:
        return "4K"
    if height >= 1000:
        return "1080P"
    return ""


def _build_entries(library) -> tuple[list[dict], list[dict]]:
    if library is None or not callable(getattr(library, "view", None)):
        return [], []
    try:
        view = library.view()
    except Exception:  # noqa: BLE001
        return [], []
    if not isinstance(view, dict):
        return [], []

    item_lookup = getattr(library, "item", None)
    movies: list[dict] = []
    for m in view.get("movies") or []:
        if not isinstance(m, dict) or not m.get("id"):
            continue
        meta = m.get("meta") if isinstance(m.get("meta"), dict) and m["meta"].get("state") == "matched" else {}
        height = _safe_int(m.get("height")) or 0
        dur = _safe_float(m.get("duration")) or 0.0
        if dur <= 0 and callable(item_lookup):
            try:
                raw_item = item_lookup(m["id"])
            except Exception:  # noqa: BLE001
                raw_item = None
            if isinstance(raw_item, dict):
                media = raw_item.get("media") if isinstance(raw_item.get("media"), dict) else {}
                dur = _safe_float(media.get("dur")) or 0.0
        movies.append({
            "id": str(m["id"]),
            "kind": "movie",
            "title": str(m.get("title") or ""),
            "year": _valid_year(m.get("year") or meta.get("year")),
            "rating": _safe_float(meta.get("rating")),
            "genres": [str(g) for g in (meta.get("genres") or []) if isinstance(g, str) and g],
            "countries": [str(c) for c in (meta.get("countries") or []) if isinstance(c, str) and c],
            "art": str(m.get("art") or ""),
            "added": _safe_float(m.get("added")) or 0.0,
            "duration": dur,
            "height": height,
            "resolution": _resolution_label(height),
            "playable": bool(m.get("playable", True)),
            "show": "",
        })

    shows: list[dict] = []
    for s in view.get("shows") or []:
        if not isinstance(s, dict) or not s.get("id"):
            continue
        meta = s.get("meta") if isinstance(s.get("meta"), dict) and s["meta"].get("state") == "matched" else {}
        eps = s.get("episodes") if isinstance(s.get("episodes"), list) else []
        height = max((_safe_int(ep.get("height")) or 0 for ep in eps if isinstance(ep, dict)), default=0)
        entry = {
            "id": str(s["id"]),
            "kind": "show",
            "title": str(s.get("title") or ""),
            "year": _valid_year(s.get("year") or meta.get("year")),
            "rating": _safe_float(meta.get("rating")),
            "genres": [str(g) for g in (meta.get("genres") or []) if isinstance(g, str) and g],
            "countries": [str(c) for c in (meta.get("countries") or []) if isinstance(c, str) and c],
            "art": str(s.get("art") or ""),
            "added": _safe_float(s.get("added")) or 0.0,
            "duration": 0.0,
            "height": height,
            "resolution": _resolution_label(height),
            "playable": bool(s.get("playable", True)),
            "show": str(s.get("title") or ""),
        }
        shows.append(entry)

    return movies, shows


def _watched_ids(relay, user: int) -> set[str]:
    pc_progress = getattr(relay, "pc_progress", None)
    if pc_progress is None or not callable(getattr(pc_progress, "rows", None)):
        return set()
    watched: set[str] = set()
    try:
        rows = pc_progress.rows(user) or []
    except Exception:  # noqa: BLE001
        return set()
    for entry in rows:
        if not isinstance(entry, (tuple, list)) or len(entry) != 2:
            continue
        key, rec = entry
        if not isinstance(key, str) or not key.startswith("lib:") or not isinstance(rec, dict):
            continue
        iid = key[4:]
        pos = _safe_float(rec.get("position")) or 0.0
        dur = _safe_float(rec.get("duration")) or 0.0
        raw_done = rec.get("done")
        if isinstance(raw_done, bool):
            done_flag = raw_done
        elif isinstance(raw_done, (list, set, tuple)):
            done_flag = iid in raw_done
        else:
            done_flag = False
        if home.finished(pos, dur, done_flag):
            watched.add(iid)
    return watched


def _new_rule_id(existing: set[str]) -> str:
    while True:
        rid = f"sc_{secrets.token_hex(4)}"
        if rid not in existing:
            return rid


class Collections:
    def __init__(self, relay, path: Path, clock=time.time):
        self.relay = relay
        self.store = Store(path)
        self.clock = clock

    def list_all(
        self,
        caller,
        user_tags: dict | None = None,
        hidden_hashes: set[str] | None = None,
        kids_tags: set[str] | None = None,
    ) -> dict:
        now = float(self.clock())
        library = getattr(self.relay, "library", None)
        movies, shows = _build_entries(library)
        if hidden_hashes or kids_tags is not None:
            movies = [
                it for it in movies
                if not vault_mod.is_library_item_hidden(library, hidden_hashes, it)
                and kids_mod.kids_allows_item(library, it, kids_tags, user_tags=user_tags)
            ]
            shows = [
                it for it in shows
                if not vault_mod.is_library_item_hidden(library, hidden_hashes, dict(it, show=it.get("show") or it.get("title"), show_id=it.get("id")))
                and kids_mod.kids_allows_item(library, it, kids_tags, user_tags=user_tags)
            ]
        entries = movies + shows
        watched = _watched_ids(self.relay, caller.user)

        franchises = auto_franchises(movies)

        all_rules = list(BUILTIN_RULES) + self.store.load()
        smart: list[dict] = []
        for rdef in all_rules:
            rule = rdef.get("rule") or {}
            matched = [it for it in entries if match_smart_rule(it, rule, watched, now, user_tags=user_tags)]
            matched.sort(key=lambda it: (-(_safe_float(it.get("added")) or 0.0), str(it.get("title") or "")))
            covers: list[str] = []
            for it in matched:
                art = str(it.get("art") or "").strip()
                if art and art not in covers:
                    covers.append(art)
                    if len(covers) >= 4:
                        break
            smart.append({
                "id": rdef["id"],
                "name": rdef["name"],
                "desc": describe_rule(rule),
                "builtin": bool(rdef.get("builtin")),
                "rule": dict(rule),
                "count": len(matched),
                "covers": covers,
                "items": matched,
            })

        return {
            "ok": True,
            "franchises": franchises,
            "smart": smart,
        }

    def create(self, body: dict) -> tuple[dict, int]:
        name, rule, err = _validate_rule_body(body)
        if name is None or rule is None:
            return {"ok": False, "error": err}, 400
        now = int(self.clock())
        outcome: dict = {}

        def change(rules: list[dict]) -> None:
            if len(rules) >= MAX_RULES:
                outcome["error"] = f"最多只能创建 {MAX_RULES} 条自定义规则"
                return
            existing = {r["id"] for r in rules}
            created = {
                "id": _new_rule_id(existing),
                "name": name,
                "builtin": False,
                "rule": rule,
                "created_at": now,
            }
            rules.append(created)
            outcome["rule"] = dict(created, desc=describe_rule(rule))

        self.store.update(change)
        if "error" in outcome:
            return {"ok": False, "error": outcome["error"]}, 400
        return {"ok": True, "rule": outcome["rule"]}, 200

    def delete(self, body: dict) -> tuple[dict, int]:
        rid = body.get("id")
        if not isinstance(rid, str) or not rid.strip():
            return {"ok": False, "error": "规则编号不对"}, 400
        rid = rid.strip()
        if rid in BUILTIN_IDS:
            return {"ok": False, "error": "内置规则不能删除"}, 400
        if not _RULE_ID_RE.match(rid):
            return {"ok": False, "error": "规则编号不对"}, 400
        outcome: dict = {}

        def change(rules: list[dict]) -> None:
            idx = next((i for i, r in enumerate(rules) if r["id"] == rid), -1)
            if idx < 0:
                outcome["error"] = "规则不存在"
                return
            rules.pop(idx)

        self.store.update(change)
        if "error" in outcome:
            return {"ok": False, "error": outcome["error"]}, 404
        return {"ok": True}, 200


# ---------------------------------------------------------------- web.py 转过来的请求

def _read_body(handler, limit: int = MAX_BODY_BYTES) -> dict | None:
    try:
        length = int(handler.headers.get("Content-Length") or 0)
    except ValueError:
        return None
    if length == 0:
        return {}
    if not 0 < length <= limit:
        return None
    try:
        handler._read_body = True
        body = json.loads(handler.rfile.read(length))
    except (OSError, ValueError):
        return None
    return body if isinstance(body, dict) else None


def attach(relay) -> "Collections | None":
    if getattr(relay, "selfhost", None) is None or getattr(relay, "accounts", None) is None:
        return None
    return Collections(relay, Path(relay.accounts.path).parent / "smart-collections.json", clock=relay.clock)


def caller_of(handler, relay):
    if getattr(relay, "collections", None) is None:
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
    handler._json(relay.collections.list_all(caller))
    return True


def post(handler, relay, path: str) -> bool:
    if path not in (PREFIX + "/create", PREFIX + "/delete"):
        return False
    body = _read_body(handler)
    caller = caller_of(handler, relay)
    if caller is None:
        handler._not_found()
        return True
    if body is None:
        handler._json({"ok": False, "error": "请求格式不对"}, 400)
        return True
    if path == PREFIX + "/create":
        payload, status = relay.collections.create(body)
    else:
        payload, status = relay.collections.delete(body)
    handler._json(payload, status)
    return True
