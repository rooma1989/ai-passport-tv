"""本地恢复命令行工具（仅在运行小鼠电视的这台电脑本机运行，直接输出到终端标准输出）。

用法：
    python3 -m server.selfhost.recover_cli [--data DIR] [--key-file PATH] [--port PORT] [--reset-key]

多用户模式（存在 tv.db）：
    为管理员生成一次性手机登录链接（PhoneLinks.create_for_admin）与本机电脑版登录链接
    （PhoneLinks.create_local），同时打印局域网 IP 网址与 rootv.local 网址。
单用户 / 密钥文件模式（secrets/relay-key、secrets/relay.key 或 --key-file）：
    显示当前密钥（或用 --reset-key 轮换）并打印直连登录网址 http://<lan_ip>:<port>/tv/?k=<key>。
"""

from __future__ import annotations

import argparse
import os
import secrets
import sys
from pathlib import Path


def _write_secret(path: Path, value: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="ascii") as handle:
            handle.write(value + "\n")
    except Exception:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise
    os.replace(tmp, path)


def _has_rootv_state(folder: Path) -> bool:
    return (
        (folder / "tv.db").is_file()
        or (folder / "secrets" / "relay-key").is_file()
        or (folder / "secrets" / "relay.key").is_file()
    )


def detect_data_dir() -> Path:
    """自动识别默认数据目录（desktop_folders / ~/Library/Application Support/RooTV / /data）。"""
    from tools import desktop_folders
    candidates: list[Path] = []
    try:
        candidates.append(desktop_folders.resolve().data.expanduser().resolve())
    except OSError:
        pass
    candidates.append((Path.home() / "Library" / "Application Support" / "RooTV").resolve())
    candidates.append(Path("/data"))
    for candidate in candidates:
        if _has_rootv_state(candidate):
            return candidate
    if Path("/.dockerenv").exists():
        return Path("/data")
    return candidates[0]


def find_key_file(data_dir: Path, explicit: Path | None = None) -> Path | None:
    if explicit is not None:
        return explicit.expanduser().resolve()
    for candidate in (
        data_dir / "secrets" / "relay-key",
        data_dir / "secrets" / "relay.key",
        Path("/etc/ai-passport-tv/relay-key"),
        Path("/etc/ai-passport-tv/relay.key"),
    ):
        if candidate.is_file():
            return candidate
    return None


def _detect_port(data_dir: Path, explicit_port: int | None) -> int:
    if explicit_port is not None and explicit_port > 0:
        return explicit_port
    config_path = data_dir / "config.toml"
    if config_path.is_file():
        try:
            from . import config as config_module
            return config_module.load(config_path).lan_port
        except Exception:       # noqa: BLE001
            pass
    return 8080


def _detect_lan_ip() -> str:
    try:
        from .. import netident
        return netident.lan_info().address or "127.0.0.1"
    except Exception:           # noqa: BLE001
        return "127.0.0.1"


def _recover_key_file(key_path: Path, port: int, lan_ip: str, reset_key: bool) -> int:
    if reset_key:
        key = secrets.token_urlsafe(32)
        _write_secret(key_path, key)
        print(f"已生成并写入新密钥：{key_path}")
        print("注意：如果小鼠电视正在运行，请重启服务使新密钥生效。")
    else:
        if not key_path.is_file():
            print(f"找不到密钥文件：{key_path}", file=sys.stderr)
            return 1
        key = key_path.read_text(encoding="utf-8").strip()
        if not key:
            print(f"密钥文件为空：{key_path}", file=sys.stderr)
            return 1
        print(f"密钥文件：{key_path}")
    print(f"当前密钥：{key}")
    print(f"直连登录（局域网 IP）：http://{lan_ip}:{port}/tv/?k={key}")
    print(f"直连登录（友好域名）：http://rootv.local:{port}/tv/?k={key}")
    return 0


def _recover_multi_user(db_path: Path, data_dir: Path, port: int, lan_ip: str, reset_key: bool) -> int:
    from ..tenancy.accounts import Accounts
    from ..tenancy.phonelinks import PhoneLinks

    if reset_key:
        key_path = find_key_file(data_dir) or (data_dir / "secrets" / "relay-key")
        key = secrets.token_urlsafe(32)
        _write_secret(key_path, key)
        print(f"已生成并写入新中转密钥：{key_path}")
        print("注意：如果小鼠电视正在运行，请重启服务使新密钥生效。")

    accounts = Accounts(db_path)
    try:
        admins = [u for u in accounts.users() if u["role"] == "admin" and u["status"] == "active"]
        if not admins:
            print("没有可用的管理员账号（请先完成首次设置，或检查管理员是否被封禁）。", file=sys.stderr)
            return 1
        links = PhoneLinks(accounts)
        for user in admins:
            phone = links.create_for_admin(user["id"], actor=user["id"])
            local = links.create_local(user["id"])
            print(f"管理员：{user['name']}（用户 id={user['id']}）")
            print(f"  手机一次性登录（局域网 IP）：http://{lan_ip}:{port}/TV/P/{phone['token']}")
            print(f"  手机一次性登录（友好域名）：http://rootv.local:{port}/TV/P/{phone['token']}")
            print(f"  （手机链接 {phone['ttl'] // 60} 分钟内有效，只能用一次）")
            print(f"  本机电脑版一次性登录：http://localhost:{port}/tv/local-login?t={local['token']}")
            print(f"  （仅限本机浏览器打开，{local['ttl']} 秒内有效，只能用一次）")
    finally:
        accounts.close()
    return 0


def main(argv: list[str] | None = None, lan_ip: str | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(
        prog="python3 -m server.selfhost.recover_cli",
        description="小鼠电视本机账号与密钥恢复工具",
    )
    parser.add_argument("--data", type=Path, help="数据目录（省略时自动识别默认 RooTV 目录）")
    parser.add_argument("--key-file", type=Path, help="单用户密钥文件路径（如 secrets/relay-key 或 secrets/relay.key）")
    parser.add_argument("--port", type=int, help="网页端口（默认读取 config.toml 或 8080）")
    parser.add_argument("--reset-key", action="store_true", help="轮换中转密钥并写入密钥文件")
    args = parser.parse_args(argv)

    data_dir = args.data.expanduser().resolve() if args.data else detect_data_dir()
    port = _detect_port(data_dir, args.port)
    ip = lan_ip or _detect_lan_ip()

    if args.key_file is not None:
        return _recover_key_file(args.key_file.expanduser().resolve(), port, ip, args.reset_key)

    db_path = data_dir / "tv.db"
    if db_path.is_file():
        return _recover_multi_user(db_path, data_dir, port, ip, args.reset_key)

    key_path = find_key_file(data_dir)
    if key_path is not None or args.reset_key:
        target = key_path or (data_dir / "secrets" / "relay-key")
        return _recover_key_file(target, port, ip, args.reset_key)

    print(f"在 {data_dir} 下既没有找到 tv.db，也没有找到密钥文件（secrets/relay-key 或 secrets/relay.key）。",
          file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
