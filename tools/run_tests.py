#!/usr/bin/env python3
"""Unified test runner for RooTV (strips proxy env vars and runs with -W default).

Usage:
    python3 tools/run_tests.py --fast   # core relay/combo/health/playlists/resp_cache/backup + *.mjs + repo checks
    python3 tools/run_tests.py --full   # full unittest discover + *.mjs + repo checks
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PROXY_VARS = ("http_proxy", "https_proxy", "all_proxy", "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY")

FAST_PATTERNS = (
    "test_front",
    "test_macos_shell",
    "test_relay_console",
    "test_relay_admin",
    "test_tenancy",
    "test_pc_remote",
    "test_relay_cnplat",
    "test_relay_favorites",
    "test_relay_pansou",
    "test_relay_dlna",
    "test_relay_bookmarks",
    "test_relay_watchrules",
    "test_relay_companion",
    "test_relay_resp_cache",
    "test_relay_static",
    "test_relay_json_gzip",
    "test_relay_health",
    "test_relay_playlists",
    "test_playlist_presets",
    "test_selfhost_backup",
    "test_relay_combo6_pan_cal",
    "test_relay_combo7_chapters_subs",
    "test_relay_combo8_stats_colls",
    "test_relay_combo9_vault_party",
    "test_relay_library_combo4",
    "test_relay_ytvod",
    "test_relay_web",
    "test_relay_nfo_export",
    "test_relay_localdrop",
    "test_relay_kids_reminders",
    "test_relay_pinyin_clipper",
    "test_relay_libtags",
    "test_relay_dvr_clock",
    "test_relay_m6_social_stats",
    "test_relay_subtools_handoff",
    "test_relay_m8_kiosk_insights",
    "test_relay_m9_webhooks_backup",
    "test_smoke_e2e",
)


def clean_env() -> dict[str, str]:
    env = dict(os.environ)
    for name in PROXY_VARS:
        env.pop(name, None)
    env["NO_PROXY"] = "127.0.0.1,localhost"
    return env


def run_step(label: str, cmd: list[str], env: dict[str, str]) -> int:
    print(f"==> {label}", flush=True)
    proc = subprocess.run(cmd, cwd=ROOT, env=env)
    if proc.returncode != 0:
        print(f"FAILED: {label} (exit {proc.returncode})", file=sys.stderr, flush=True)
    return proc.returncode


def collect_fast_modules() -> list[str]:
    tests_dir = ROOT / "tests"
    modules = [f"tests.{name}" for name in FAST_PATTERNS if (tests_dir / f"{name}.py").is_file()]
    return modules


def collect_mjs_tests() -> list[Path]:
    return sorted((ROOT / "tests").glob("*.mjs"))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run RooTV tests with clean proxy env and -W default.")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--fast", action="store_true", help="Run core Python tests, all *.mjs tests, and repo checks.")
    mode.add_argument("--full", action="store_true", help="Run full unittest discover, all *.mjs tests, and repo checks.")
    args = parser.parse_args(argv)

    full = bool(args.full)
    env = clean_env()
    python = sys.executable

    if full:
        rc = run_step(
            "Python unittest discover",
            [python, "-W", "default", "-m", "unittest", "discover", "-s", "tests", "-p", "test_*.py"],
            env,
        )
        if rc != 0:
            return rc
    else:
        modules = collect_fast_modules()
        if not modules:
            print("No fast test modules found.", file=sys.stderr)
            return 1
        rc = run_step(
            f"Python fast tests ({len(modules)} modules)",
            [python, "-W", "default", "-m", "unittest", *modules],
            env,
        )
        if rc != 0:
            return rc

    mjs_files = collect_mjs_tests()
    if mjs_files:
        node = shutil.which("node")
        if not node:
            print("node not found in PATH; cannot run tests/*.mjs", file=sys.stderr)
            return 1
        for mjs in mjs_files:
            rel = mjs.relative_to(ROOT)
            rc = run_step(f"Node {rel}", [node, str(rel)], env)
            if rc != 0:
                return rc

    for script in ("tools/check_repo.py", "tools/check_config_agreement.py"):
        rc = run_step(f"Check {script}", [python, "-W", "default", script], env)
        if rc != 0:
            return rc

    print("ALL CHECKS PASSED", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
