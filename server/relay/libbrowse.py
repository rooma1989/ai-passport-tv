"""片库高速内存浏览与最近文件（不走 WebDAV / 磁盘 I/O，只读内存索引）：

- browse(library, source_id="", rel_dir="", sort="recent", progress=None) -> dict
  - source_id == ""：把各来源列为根目录（sources / folders）。
  - 指定 source_id：返回当前目录下的子文件夹与直属文件，带面包屑与播放进度。
  - 非法 source_id 或非法/越权路径（..、前导 /、反斜杠、空字节）返回 {"ok": False, "error": "..."}。
- recent(library, limit=40, progress=None) -> dict
  - 按 added 倒序返回最近加入的片库条目。
"""

from __future__ import annotations

import re

from . import home, kids as kids_mod, vault as vault_mod

_NAT_RE = re.compile(r"(\d+)")


def _natural_key(text: str) -> tuple:
    parts = _NAT_RE.split((text or "").casefold())
    return tuple((0, int(p)) if p.isdigit() else (1, p) for p in parts if p)


def _validate_rel_dir(rel_dir) -> tuple[bool, str]:
    """校验并规整相对目录；拒绝任何路径穿越、前导 /、反斜杠和空字节。"""
    if rel_dir is None:
        return True, ""
    if not isinstance(rel_dir, str):
        return False, "路径格式不对"
    if "\x00" in rel_dir or "\\" in rel_dir or rel_dir.startswith("/"):
        return False, "无效的文件夹路径"
    cleaned = rel_dir.rstrip("/")
    if not cleaned:
        return True, ""
    parts = cleaned.split("/")
    if any(p in ("", ".", "..") for p in parts):
        return False, "无效的文件夹路径"
    return True, cleaned


def _progress_of(item_id: str, progress: dict | None) -> dict | None:
    if not isinstance(progress, dict) or not item_id:
        return None
    rec = progress.get(item_id)
    if not isinstance(rec, dict):
        rec = progress.get(f"lib:{item_id}")
    if not isinstance(rec, dict):
        return None
    position = float(rec.get("position") or 0)
    duration = float(rec.get("duration") or 0)
    done = item_id in (rec.get("done") or [])
    is_finished = bool(rec.get("finished")) or home.finished(position, duration, done)
    if position <= 0 and not is_finished:
        return None
    return {"position": int(position), "duration": int(duration),
            "finished": is_finished, "at": rec.get("at") or 0}


def _item_art(library, item: dict, entries: dict) -> str:
    if item.get("poster"):
        return f"api/library/art/{item['id']}"
    if item.get("kind") == "episode":
        thumbs = getattr(library, "thumbs", None)
        if thumbs is not None:
            url = thumbs.url(item)
            if url:
                return url
    key = library.meta_key(item)
    entry = entries.get(key)
    if entry and entry.get("state") == "matched" and (entry.get("poster") or entry.get("img")):
        return library._meta_art_url(key, entry)
    return ""


def _sample_art(library, items: list[dict], entries: dict) -> str:
    """从一组条目中挑一张封面图（优先最近加入的、本地海报优先于截帧）。"""
    ordered = sorted(items, key=lambda i: (-(i.get("added") or 0), i["path"]))
    for item in ordered:
        if item.get("poster"):
            return f"api/library/art/{item['id']}"
    for item in ordered:
        art = _item_art(library, item, entries)
        if art:
            return art
    return ""


def _file_row(library, item: dict, name: str, entries: dict, progress: dict | None) -> dict:
    episode = item.get("kind") == "episode"
    key = library.meta_key(item)
    entry = entries.get(key)
    matched = entry if (entry and entry.get("state") == "matched") else None
    if episode:
        show_name = (matched.get("title") if matched and not item.get("nfo_show") else None) or item.get("show") or ""
        title = item.get("title") or name
        show_id = library.show_key(item.get("show") or "")
    else:
        show_name = ""
        title = (matched.get("title") if matched and not item.get("nfo") else None) or item.get("title") or name
        show_id = ""
    return {
        "id": item["id"],
        "name": name,
        "title": title,
        "kind": item["kind"],
        "show": show_name,
        "show_id": show_id,
        "season": item.get("season"),
        "episode": item.get("episode"),
        "size": item.get("size") or 0,
        "added": item.get("added") or 0,
        "playable": library.playable(item),
        "art": _item_art(library, item, entries),
        "ext": (item.get("ext") or "").lstrip("."),
        "progress": _progress_of(item["id"], progress),
    }


def browse(library, source_id: str = "", rel_dir: str = "", sort: str = "recent",
           progress: dict | None = None, hidden_hashes: set[str] | None = None,
           kids_tags: set[str] | None = None, user_tags: dict | None = None) -> dict:
    """按文件夹浏览片库索引（纯内存，不访问 WebDAV 或磁盘）。
    错误返回 {"ok": False, "error": "..."}（非法路径或未知来源），供 web.py 映射为 400/404。"""
    if source_id is None:
        source_id = ""
    if not isinstance(source_id, str) or "\x00" in source_id or "/" in source_id or "\\" in source_id or ".." in source_id:
        return {"ok": False, "error": "无效的片库来源"}
    ok_dir, clean_dir = _validate_rel_dir(rel_dir)
    if not ok_dir:
        return {"ok": False, "error": clean_dir}

    sources = library.sources()
    entries = library.meta.all()
    all_items = library.items()
    if hidden_hashes or kids_tags is not None:
        all_items = [
            it for it in all_items
            if not vault_mod.is_library_item_hidden(library, hidden_hashes, it)
            and kids_mod.kids_allows_item(library, it, kids_tags, user_tags=user_tags)
        ]
    sort_mode = "name" if sort == "name" else "recent"

    if source_id == "":
        if clean_dir:
            return {"ok": False, "error": "请先选择片库来源"}
        by_src: dict[str, list[dict]] = {}
        for item in all_items:
            by_src.setdefault(item.get("source") or "", []).append(item)
        root_rows = []
        for src in sources:
            sid = src["id"]
            src_items = by_src.get(sid, [])
            latest = max((i.get("added") or 0 for i in src_items), default=0)
            root_rows.append({
                "id": sid,
                "name": src.get("name") or "",
                "kind": src.get("kind") or "",
                "video_count": len(src_items),
                "latest_added": latest,
                "sample_art": _sample_art(library, src_items, entries),
            })
        if sort_mode == "name":
            root_rows.sort(key=lambda r: _natural_key(r["name"]))
        else:
            root_rows.sort(key=lambda r: (-r["latest_added"], _natural_key(r["name"])))
        return {
            "ok": True,
            "source_id": "",
            "dir": "",
            "breadcrumbs": [],
            "sources": root_rows,
            "folders": list(root_rows),
            "files": [],
        }

    src = next((s for s in sources if s["id"] == source_id), None)
    if src is None:
        return {"ok": False, "error": "没有这个片库来源"}

    breadcrumbs = []
    if clean_dir:
        acc = []
        for seg in clean_dir.split("/"):
            acc.append(seg)
            breadcrumbs.append({"name": seg, "path": "/".join(acc)})

    prefix = f"{clean_dir}/" if clean_dir else ""
    folder_items: dict[str, list[dict]] = {}
    folder_names: dict[str, str] = {}
    files: list[dict] = []

    for item in all_items:
        if item.get("source") != source_id:
            continue
        path = item.get("path") or ""
        if prefix:
            if not path.startswith(prefix):
                continue
            rest = path[len(prefix):]
        else:
            rest = path
        if not rest:
            continue
        if "/" in rest:
            child_name, _ = rest.split("/", 1)
            child_path = f"{clean_dir}/{child_name}" if clean_dir else child_name
            folder_names[child_path] = child_name
            folder_items.setdefault(child_path, []).append(item)
        else:
            files.append(_file_row(library, item, rest, entries, progress))

    folders = []
    for child_path, grouped in folder_items.items():
        latest = max((i.get("added") or 0 for i in grouped), default=0)
        folders.append({
            "name": folder_names[child_path],
            "path": child_path,
            "video_count": len(grouped),
            "latest_added": latest,
            "sample_art": _sample_art(library, grouped, entries),
        })

    if sort_mode == "name":
        folders.sort(key=lambda f: _natural_key(f["name"]))
        files.sort(key=lambda f: _natural_key(f["name"]))
    else:
        folders.sort(key=lambda f: (-f["latest_added"], _natural_key(f["name"])))
        files.sort(key=lambda f: (-f["added"], _natural_key(f["name"])))

    return {
        "ok": True,
        "source_id": source_id,
        "source_name": src.get("name") or "",
        "dir": clean_dir,
        "breadcrumbs": breadcrumbs,
        "folders": folders,
        "files": files,
    }


def recent(library, limit: int = 40, progress: dict | None = None,
           hidden_hashes: set[str] | None = None, kids_tags: set[str] | None = None,
           user_tags: dict | None = None) -> dict:
    """按 added 倒序返回最近加入片库的视频文件（纯内存索引）。"""
    cap = max(0, int(limit)) if isinstance(limit, int) and not isinstance(limit, bool) else 40
    source_names = {s["id"]: s.get("name") or "" for s in library.sources()}
    entries = library.meta.all()
    raw_items = library.items()
    if hidden_hashes or kids_tags is not None:
        raw_items = [
            it for it in raw_items
            if not vault_mod.is_library_item_hidden(library, hidden_hashes, it)
            and kids_mod.kids_allows_item(library, it, kids_tags, user_tags=user_tags)
        ]
    ordered = sorted(raw_items, key=lambda i: (-(i.get("added") or 0), i["path"]))[:cap]
    rows = []
    for item in ordered:
        episode = item.get("kind") == "episode"
        folder, _, filename = (item.get("path") or "").rpartition("/")
        key = library.meta_key(item)
        entry = entries.get(key)
        matched = entry if (entry and entry.get("state") == "matched") else None
        if episode:
            show_name = (matched.get("title") if matched and not item.get("nfo_show") else None) or item.get("show") or ""
            title = item.get("title") or filename
            show_id = library.show_key(item.get("show") or "")
        else:
            show_name = ""
            title = (matched.get("title") if matched and not item.get("nfo") else None) or item.get("title") or filename
            show_id = ""
        rows.append({
            "id": item["id"],
            "title": title,
            "show": show_name,
            "show_id": show_id,
            "kind": item["kind"],
            "source_id": item.get("source") or "",
            "source": source_names.get(item.get("source") or "", ""),
            "folder": folder,
            "file": filename,
            "added": item.get("added") or 0,
            "art": _item_art(library, item, entries),
            "playable": library.playable(item),
            "progress": _progress_of(item["id"], progress),
        })
    return {"ok": True, "items": rows}
