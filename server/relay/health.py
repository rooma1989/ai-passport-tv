"""系统健康摘要（Combo 12 / v0.4.7）。

纯标准库实现，仅汇总非敏感运行状态指标：
- 磁盘剩余空间（``shutil.disk_usage``）
- 主数据库 ``tv.db`` 存在性与字节大小（仅 ``stat``，绝不读取内容）
- 最近一次 ``backups/settings-*.zip`` 自动备份的新鲜度（仅 ``stat`` mtime）
- 片库统计（电影 / 剧集 / 未匹配 / 来源错误数）
- 离线缓存使用率
- 隐私保险箱是否启用（仅布尔状态）

严禁读取、检查或输出任何 cookie、密钥、PIN、token 或凭据文件。
"""

from __future__ import annotations

import shutil
import time
from pathlib import Path

GIB = 1024 ** 3
MIB = 1024 ** 2
KIB = 1024

DISK_BAD_BYTES = 1 * GIB
DISK_WARN_BYTES = 5 * GIB
BACKUP_MAX_AGE_SEC = 48 * 3600
CACHE_WARN_PCT = 95.0

_LEVEL_RANK = {"ok": 0, "warn": 1, "bad": 2}


def _format_bytes(num: int) -> str:
    value = max(0, int(num))
    if value >= GIB:
        return f"{value / GIB:.2f} GiB"
    if value >= MIB:
        return f"{value / MIB:.1f} MiB"
    if value >= KIB:
        return f"{value / KIB:.1f} KiB"
    return f"{value} B"


def _format_age(seconds: int) -> str:
    sec = max(0, int(seconds))
    if sec < 60:
        return "刚刚"
    if sec < 3600:
        return f"{sec // 60} 分钟前"
    if sec < 48 * 3600:
        return f"{sec / 3600:.1f} 小时前"
    return f"{sec / 86400:.1f} 天前"


def _safe_int(value, default: int = 0) -> int:
    if isinstance(value, bool) or value is None:
        return default
    try:
        num = int(value)
    except (TypeError, ValueError):
        return default
    return max(0, num)


def build_health_summary(
    *,
    state_dir: Path | None,
    library_summary: dict | None = None,
    cache_summary: dict | None = None,
    watchparty_rooms: int = 0,
    vault_configured: bool = False,
    devices_online: int = 0,
    devices_total: int = 0,
    version: str = "",
    now: float | None = None,
) -> dict:
    """构建非敏感的系统健康摘要 JSON 对象。"""
    now_ts = float(time.time() if now is None else now)
    root = Path(state_dir) if state_dir is not None else None
    checks: list[dict] = []

    disk_free_bytes: int | None = None
    db_bytes: int | None = None
    backup_age_sec: int | None = None
    cache_used_bytes: int | None = None
    cache_limit_bytes: int | None = None

    # 1. 磁盘空间（仅在 state_dir 存在时检测）
    if root is not None:
        try:
            exists = root.exists()
        except OSError:
            exists = False
        if exists:
            try:
                usage = shutil.disk_usage(root)
                free = int(usage.free)
                disk_free_bytes = free
                if free < DISK_BAD_BYTES:
                    level = "bad"
                elif free < DISK_WARN_BYTES:
                    level = "warn"
                else:
                    level = "ok"
                checks.append({
                    "id": "disk",
                    "level": level,
                    "title": "磁盘空间",
                    "detail": f"可用 {_format_bytes(free)}",
                })
            except OSError as error:
                checks.append({
                    "id": "disk",
                    "level": "warn",
                    "title": "磁盘空间",
                    "detail": f"无法检测磁盘空间（{type(error).__name__}）",
                })

    # 2. 主数据库 tv.db（仅 stat 存在性与大小，绝不读取内容）
    if root is not None:
        db_path = root / "tv.db"
        try:
            st = db_path.stat()
            if db_path.is_file():
                db_bytes = int(st.st_size)
                checks.append({
                    "id": "db",
                    "level": "ok",
                    "title": "数据库",
                    "detail": f"tv.db 正常（{_format_bytes(db_bytes)}）",
                })
            else:
                checks.append({
                    "id": "db",
                    "level": "warn",
                    "title": "数据库",
                    "detail": "未找到 tv.db 文件",
                })
        except FileNotFoundError:
            checks.append({
                "id": "db",
                "level": "warn",
                "title": "数据库",
                "detail": "未找到 tv.db",
            })
        except OSError as error:
            checks.append({
                "id": "db",
                "level": "warn",
                "title": "数据库",
                "detail": f"无法检查 tv.db（{type(error).__name__}）",
            })

    # 3. 自动备份 backups/settings-*.zip（仅检查最新 mtime）
    if root is not None:
        backups_dir = root / "backups"
        newest_mtime: float | None = None
        newest_name = ""
        try:
            if backups_dir.is_dir():
                for candidate in backups_dir.glob("settings-*.zip"):
                    try:
                        if not candidate.is_file():
                            continue
                        mtime = float(candidate.stat().st_mtime)
                    except OSError:
                        continue
                    if newest_mtime is None or mtime > newest_mtime:
                        newest_mtime = mtime
                        newest_name = candidate.name
        except OSError:
            newest_mtime = None

        if newest_mtime is None:
            checks.append({
                "id": "backup",
                "level": "warn",
                "title": "自动备份",
                "detail": "未找到 settings-*.zip 备份",
            })
        else:
            age = max(0, int(now_ts - newest_mtime))
            backup_age_sec = age
            level = "ok" if age <= BACKUP_MAX_AGE_SEC else "warn"
            prefix = "最近备份" if level == "ok" else "备份已过期"
            checks.append({
                "id": "backup",
                "level": level,
                "title": "自动备份",
                "detail": f"{prefix}：{_format_age(age)}（{newest_name}）",
            })

    # 4. 片库摘要（可选）
    if isinstance(library_summary, dict):
        movies = _safe_int(library_summary.get("movies"))
        shows = _safe_int(library_summary.get("shows"))
        unmatched = _safe_int(library_summary.get("unmatched"))
        source_errors = _safe_int(library_summary.get("source_errors"))
        level = "warn" if source_errors > 0 else "ok"
        detail = f"电影 {movies} · 剧集 {shows} · 未匹配 {unmatched}"
        if source_errors > 0:
            detail += f" · 来源错误 {source_errors}"
        else:
            detail += " · 来源正常"
        checks.append({
            "id": "library",
            "level": level,
            "title": "片库",
            "detail": detail,
        })

    # 5. 离线缓存摘要（可选）
    if isinstance(cache_summary, dict):
        used = _safe_int(cache_summary.get("used_bytes"))
        limit = _safe_int(cache_summary.get("limit_bytes"))
        cache_used_bytes = used
        cache_limit_bytes = limit
        if limit > 0:
            pct = (used * 100.0) / limit
            level = "warn" if pct >= CACHE_WARN_PCT else "ok"
            detail = f"已用 {pct:.1f}%（{_format_bytes(used)} / {_format_bytes(limit)}）"
        else:
            level = "ok"
            detail = f"未设置上限（已用 {_format_bytes(used)}）"
        checks.append({
            "id": "cache",
            "level": level,
            "title": "离线缓存",
            "detail": detail,
        })

    # 6. 隐私保险箱（仅布尔状态）
    configured = bool(vault_configured)
    checks.append({
        "id": "vault",
        "level": "ok",
        "title": "隐私保险箱",
        "detail": "已启用" if configured else "未启用",
    })

    overall = "ok"
    for item in checks:
        lvl = item.get("level", "ok")
        if _LEVEL_RANK.get(lvl, 0) > _LEVEL_RANK.get(overall, 0):
            overall = lvl

    return {
        "ok": True,
        "version": str(version or ""),
        "overall": overall,
        "generated_at": int(now_ts),
        "metrics": {
            "disk_free_bytes": disk_free_bytes,
            "db_bytes": db_bytes,
            "backup_age_sec": backup_age_sec,
            "devices_online": _safe_int(devices_online),
            "devices_total": _safe_int(devices_total),
            "watchparty_rooms": _safe_int(watchparty_rooms),
            "vault_configured": configured,
            "cache_used_bytes": cache_used_bytes,
            "cache_limit_bytes": cache_limit_bytes,
        },
        "checks": checks,
    }
