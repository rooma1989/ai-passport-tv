#!/usr/bin/env python3
"""Full-stack loopback E2E smoke test for RooTV (Milestone 10, #40).

Pure Python stdlib. Spins up an isolated temp-dir Relay on an ephemeral
loopback port with zero external network access and exercises key HTTP flows
spanning Milestones 1-10.

Usage:
    python3 tools/smoke_e2e.py
"""

from __future__ import annotations

import gzip
import http.client
import json
import os
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

PROXY_VARS = ("http_proxy", "https_proxy", "all_proxy", "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY")
CHROME_UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 Chrome/129.0 Safari/537.36"
SMOKE_KEY = "smoke-e2e-key-0123456789abcdef"


def _strip_proxy_env() -> None:
    for name in PROXY_VARS:
        os.environ.pop(name, None)
    os.environ["NO_PROXY"] = "127.0.0.1,localhost"


def _http_req(
    port: int,
    method: str,
    path: str,
    *,
    body: dict | None = None,
    headers: dict[str, str] | None = None,
    timeout: float = 5.0,
) -> tuple[int, dict[str, str], bytes]:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
    try:
        req_headers: dict[str, str] = {"User-Agent": CHROME_UA}
        if headers:
            req_headers.update(headers)
        payload = None
        if body is not None:
            payload = json.dumps(body, ensure_ascii=False).encode("utf-8")
            req_headers.setdefault("Content-Type", "application/json")
            req_headers["Content-Length"] = str(len(payload))
        conn.request(method, path, body=payload, headers=req_headers)
        resp = conn.getresponse()
        raw = resp.read()
        resp_headers = {k.lower(): v for k, v in resp.getheaders()}
        return resp.status, resp_headers, raw
    finally:
        conn.close()


def _decode_json(headers: dict[str, str], raw: bytes) -> dict:
    if headers.get("content-encoding", "").lower() == "gzip":
        raw = gzip.decompress(raw)
    return json.loads(raw.decode("utf-8"))


class _DummyClient:
    """Minimal offline stub client so Relay never touches external networks."""

    def fetch(self, *_args, **_kwargs):
        return []

    def health(self) -> dict:
        return {"state": "ok"}

    def close(self) -> None:
        pass


def _seed_temp_data(root: Path, now_ts: float) -> tuple[Path, Path]:
    channels_path = root / "channels.txt"
    lines = ["ch001 | 湖南卫视 | http://example.com/hnws.m3u8"]
    # Pad enough channels so GET /api/state exceeds the 2048-byte gzip/ETag threshold.
    for idx in range(2, 55):
        lines.append(f"ch{idx:03d} | 测试高清频道{idx:02d}综合节目流 | http://example.com/ch{idx:03d}.m3u8")
    channels_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    # Seed pc-progress.json so GET /api/stats/watch exceeds 2048 bytes and hits gzip + ETag.
    dec_base = time.mktime((2026, 12, 10, 20, 0, 0, 0, 0, -1))
    progress: dict[str, dict] = {"1": {}}
    for i in range(1, 30):
        progress["1"][f"lib:smoke{i:04d}"] = {
            "channel": "",
            "bvid": f"smoke{i:04d}",
            "site": "library" if i % 3 else "bilibili",
            "title": f"烟雾测试影片第{i:02d}部高清重制收藏导演剪辑纪念版",
            "name": f"私人片库合集第{i:02d}辑",
            "position": 3600,
            "duration": 3600,
            "index": 1,
            "total": 1,
            "series": "",
            "at": dec_base + i * 86400 // 2,
            "done": [f"smoke{i:04d}"],
        }
    (root / "pc-progress.json").write_text(json.dumps(progress, ensure_ascii=False), encoding="utf-8")

    # Seed a temp local .mp4 whose bytes 0-3 are literally b"ftyp".
    sample_mp4 = root / "smoke.mp4"
    sample_mp4.write_bytes(b"ftypmp42" + b"\x00" * 120)
    return channels_path, sample_mp4


def run_smoke() -> dict:
    """Spin up an isolated temp-dir Relay on loopback port 0 and run E2E smoke checks."""
    _strip_proxy_env()

    from server.relay import setup, web
    from server.relay.state import State
    from server.tenancy.accounts import Accounts

    details: list[dict] = []

    def check(name: str, fn) -> None:
        try:
            detail = fn()
            details.append({"name": name, "ok": True, "detail": str(detail or "ok")})
        except Exception as exc:  # noqa: BLE001
            details.append({"name": name, "ok": False, "detail": f"{type(exc).__name__}: {exc}"})

    tmp = tempfile.TemporaryDirectory(prefix="rootv-smoke-")
    accounts = None
    relay = None
    streams = None
    manage = None
    server_thread = None

    try:
        root = Path(tmp.name)
        now_ts = time.mktime((2026, 12, 31, 10, 0, 0, 0, 0, -1))
        channels_path, sample_mp4 = _seed_temp_data(root, now_ts)

        accounts = Accounts(root / "tv.db", clock=lambda: now_ts)
        admin_id = accounts.create_user("管理员", "admin")
        admin_token = accounts.new_session(admin_id, kind="pc")
        admin_cookie = f"{web.COOKIE}={admin_token}"
        auth_hdr = {"Cookie": admin_cookie}

        state = State(root / "relay-state.json")
        devices_dir = root / "devices"
        devices_dir.mkdir(parents=True, exist_ok=True)

        relay = web.Relay(
            state,
            _DummyClient(),
            root / "relay-channels.txt",
            "/nonexistent/ffmpeg",
            SMOKE_KEY,
            youtube=_DummyClient(),
            main_channels=channels_path,
            accounts=accounts,
            devices_dir=devices_dir,
            log=lambda _m: None,
            clock=lambda: now_ts,
            selfhost=setup.SelfHost(),
        )
        relay.selfhost_data = root

        # Seed creators on admin's tenant state so GET /api/state also exceeds 2048 bytes for gzip + ETag.
        from server.relay.state import Creator, Video

        admin_state = relay.user_state(admin_id)
        if admin_state is not None:
            admin_state.creators = [
                Creator(
                    id=f"sr{i:02d}",
                    site="bilibili",
                    source=f"ss{1000 + i}",
                    name=f"烟雾测试剧集{i:02d} — 超长名称用于确保状态接口超过两千字节触发压缩",
                    kind="series",
                    videos=[
                        Video(bvid=f"ep{i:02d}{j:02d}", title=f"第{j}集", duration=1400, pubdate=1000 + j)
                        for j in range(1, 4)
                    ],
                    fetched_at=now_ts,
                )
                for i in range(1, 18)
            ]

        streams, manage = web.make_servers(relay, 0, 0)
        port = manage.server_address[1]
        server_thread = threading.Thread(target=manage.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        server_thread.start()

        from server import front as front_mod
        front_opts = front_mod.Options(relay_port=port)
        front_lan = front_mod.make_server("127.0.0.1", 0, front_opts, public=False)
        front_pub = front_mod.make_server("127.0.0.1", 0, front_opts, public=True)
        front_lan_port = front_lan.server_address[1]
        front_pub_port = front_pub.server_address[1]
        front_lan_thread = threading.Thread(target=front_lan.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        front_pub_thread = threading.Thread(target=front_pub.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        front_lan_thread.start()
        front_pub_thread.start()

        # 1. Static & lazy JS assets
        def chk_static_assets():
            for asset in ("/console.js", "/console-companion.js", "/console-libtools.js", "/console-i18n.js"):
                st, hdrs, raw = _http_req(port, "GET", asset)
                assert st == 200, f"{asset} status {st}"
                assert len(raw) > 0, f"{asset} empty"
                assert "javascript" in hdrs.get("content-type", "").lower(), f"{asset} bad content-type"
            return "4 JS assets 200"

        def chk_sw():
            st, hdrs, raw = _http_req(port, "GET", "/sw.js")
            assert st == 200 and len(raw) > 0, f"sw.js status {st}"
            assert hdrs.get("cache-control") == "no-cache", f"bad Cache-Control: {hdrs.get('cache-control')}"
            assert hdrs.get("service-worker-allowed") == "/tv/", f"bad SW scope: {hdrs.get('service-worker-allowed')}"
            return "sw.js headers ok"

        def chk_kiosk_page():
            st, hdrs, raw = _http_req(port, "GET", "/kiosk")
            assert st == 200 and len(raw) > 0, f"/kiosk status {st}"
            assert "default-src 'self'" in hdrs.get("content-security-policy", ""), "missing CSP"
            assert "tvs=" not in hdrs.get("set-cookie", ""), "kiosk issued tvs cookie"
            return "kiosk page CSP ok"

        # 2. Gzip + ETag / 304 on /api/state and /api/stats/watch
        def chk_state_gzip_etag():
            st, hdrs, raw = _http_req(port, "GET", "/api/state", headers={**auth_hdr, "Accept-Encoding": "gzip"})
            assert st == 200, f"/api/state status {st}"
            assert hdrs.get("content-encoding") == "gzip", f"expected gzip, got {hdrs.get('content-encoding')}"
            etag = hdrs.get("etag")
            assert etag, "missing ETag on /api/state"
            data = _decode_json(hdrs, raw)
            assert isinstance(data, dict) and data.get("ok", True), "unexpected /api/state payload"
            st304, _, body304 = _http_req(port, "GET", "/api/state", headers={**auth_hdr, "If-None-Match": etag})
            assert st304 == 304 and not body304, f"expected 304, got {st304}"
            return f"etag={etag}"

        def chk_stats_gzip_etag():
            st, hdrs, raw = _http_req(port, "GET", "/api/stats/watch", headers={**auth_hdr, "Accept-Encoding": "gzip"})
            assert st == 200, f"/api/stats/watch status {st}"
            assert hdrs.get("content-encoding") == "gzip", f"expected gzip, got {hdrs.get('content-encoding')}"
            etag = hdrs.get("etag")
            assert etag, "missing ETag on /api/stats/watch"
            data = _decode_json(hdrs, raw)
            assert data.get("ok") is True, "unexpected /api/stats/watch payload"
            st304, _, body304 = _http_req(port, "GET", "/api/stats/watch", headers={**auth_hdr, "If-None-Match": etag})
            assert st304 == 304 and not body304, f"expected 304, got {st304}"
            return f"etag={etag}"

        # 3. Health summary
        def chk_health_summary():
            st, hdrs, raw = _http_req(port, "GET", "/api/health/summary", headers=auth_hdr)
            assert st == 200, f"status {st}"
            data = _decode_json(hdrs, raw)
            assert data.get("ok") is True, f"bad health payload: {data}"
            return f"overall={data.get('overall')}"

        # 4. M3 Local drop
        def chk_localdrop():
            st, hdrs, raw = _http_req(
                port,
                "POST",
                "/api/local/open-file",
                body={"path": str(sample_mp4)},
                headers=auth_hdr,
            )
            assert st == 200, f"open-file status {st}"
            opened = _decode_json(hdrs, raw)
            assert opened.get("ok") is True and opened.get("token"), f"bad open-file: {opened}"
            tok = opened["token"]

            st_r, hdrs_r, body_r = _http_req(
                port,
                "GET",
                f"/api/local/stream/{tok}",
                headers={"Range": "bytes=0-3"},
            )
            assert st_r == 206, f"range status {st_r}"
            assert body_r == b"ftyp", f"expected b'ftyp', got {body_r!r}"
            assert hdrs_r.get("content-range", "").startswith("bytes 0-3/"), f"bad content-range: {hdrs_r}"

            st_x, _, _ = _http_req(
                port,
                "GET",
                f"/api/local/stream/{tok}",
                headers={"X-Forwarded-For": "203.0.113.9"},
            )
            assert st_x == 403, f"expected 403 for X-Forwarded-For, got {st_x}"
            return "206 ftyp + 403 proxy block"

        # 5. M4 Kids status & EPG reminders
        def chk_kids_status():
            st, hdrs, raw = _http_req(port, "GET", "/api/kids/status", headers=auth_hdr)
            assert st == 200, f"status {st}"
            data = _decode_json(hdrs, raw)
            assert data.get("ok") is True, f"bad payload: {data}"
            assert "pin_hash" not in data and "pin_salt" not in data, "secret leaked in kids status"
            return "no pin_hash/pin_salt"

        def chk_epg_reminders():
            st, hdrs, raw = _http_req(port, "GET", "/api/epg/reminders", headers=auth_hdr)
            assert st == 200, f"status {st}"
            data = _decode_json(hdrs, raw)
            assert data.get("ok") is True, f"bad payload: {data}"
            return "reminders ok"

        # 6. M5 Library tags, Pinyin search, Clipper raw path rejection
        def chk_lib_tags():
            st, hdrs, raw = _http_req(port, "GET", "/api/library/tags", headers=auth_hdr)
            assert st == 200, f"status {st}"
            data = _decode_json(hdrs, raw)
            assert data.get("ok") is True, f"bad payload: {data}"
            return "tags ok"

        def chk_pinyin_search():
            st, hdrs, raw = _http_req(port, "GET", "/api/search/local?q=hnws", headers=auth_hdr)
            assert st == 200, f"status {st}"
            data = _decode_json(hdrs, raw)
            titles = [
                item.get("title", "")
                for sec in data.get("sections", [])
                for item in sec.get("items", [])
            ]
            assert "湖南卫视" in titles, f"湖南卫视 missing from pinyin search: {titles}"
            return "hnws -> 湖南卫视"

        def chk_clip_reject_raw_path():
            st, hdrs, raw = _http_req(
                port,
                "POST",
                "/api/clip/export",
                body={"path": str(sample_mp4), "start_sec": 0, "end_sec": 2, "fmt": "mp4"},
                headers=auth_hdr,
            )
            assert st == 400, f"expected 400, got {st}"
            data = _decode_json(hdrs, raw)
            assert data.get("ok") is False, f"expected ok=False: {data}"
            return "raw path rejected 400"

        # 7. M6 DVR, shared playlists, monthly watch stats
        def chk_dvr_list():
            st, hdrs, raw = _http_req(port, "GET", "/api/dvr", headers=auth_hdr)
            assert st == 200, f"status {st}"
            data = _decode_json(hdrs, raw)
            assert data.get("ok") is True, f"bad payload: {data}"
            return "dvr list ok"

        def chk_dvr_reject_raw_url():
            st, hdrs, raw = _http_req(
                port,
                "POST",
                "/api/dvr/start",
                body={"channel_id": "ch001", "stream_url": "http://127.0.0.1/evil.m3u8", "duration_min": 5},
                headers=auth_hdr,
            )
            assert st == 400, f"expected 400, got {st}"
            data = _decode_json(hdrs, raw)
            assert data.get("ok") is False, f"expected ok=False: {data}"
            return "raw url rejected 400"

        def chk_shared_playlists():
            st, hdrs, raw = _http_req(port, "GET", "/api/playlists/shared", headers=auth_hdr)
            assert st == 200, f"status {st}"
            data = _decode_json(hdrs, raw)
            assert data.get("ok") is True, f"bad payload: {data}"
            return "shared playlists ok"

        def chk_stats_month():
            st, hdrs, raw = _http_req(port, "GET", "/api/stats/watch?month=2026-12", headers=auth_hdr)
            assert st == 200, f"status {st}"
            data = _decode_json(hdrs, raw)
            assert data.get("ok") is True and data.get("month") == "2026-12", f"bad month stats: {data.get('month')}"
            return "month=2026-12"

        # 8. M7 Subtitle transform & handoff
        def chk_subs_transform():
            srt = "1\n00:00:01,000 --> 00:00:03,000\n這個電影\n"
            st, hdrs, raw = _http_req(
                port,
                "POST",
                "/api/subs/transform",
                body={"content": srt, "t2s": True, "offset_sec": 1.5, "format": "vtt", "filename": "demo.srt"},
                headers=auth_hdr,
            )
            assert st == 200, f"status {st}"
            data = _decode_json(hdrs, raw)
            assert data.get("ok") is True, f"bad payload: {data}"
            out = data.get("content", "")
            assert "WEBVTT" in out, "missing WEBVTT header"
            assert "00:00:02.500 --> 00:00:04.500" in out, f"bad shifted cue: {out}"
            assert "这个电影" in out, f"t2s failed: {out}"
            return "T2S +1.5s VTT ok"

        def chk_handoff_latest():
            st, hdrs, raw = _http_req(port, "GET", "/api/handoff/latest", headers=auth_hdr)
            assert st == 200, f"status {st}"
            data = _decode_json(hdrs, raw)
            assert data.get("ok") is True, f"bad payload: {data}"
            return "handoff ok"

        # 9. M8 Upgrade radar, Live health, Clean M3U, Kiosk lifecycle
        def chk_upgrade_radar():
            st, hdrs, raw = _http_req(port, "GET", "/api/library/upgrade-radar", headers=auth_hdr)
            assert st == 200, f"status {st}"
            data = _decode_json(hdrs, raw)
            assert data.get("ok") is True, f"bad payload: {data}"
            return "upgrade-radar ok"

        def chk_live_health():
            st, hdrs, raw = _http_req(port, "GET", "/api/live/health", headers=auth_hdr)
            assert st == 200, f"status {st}"
            data = _decode_json(hdrs, raw)
            assert data.get("ok") is True, f"bad payload: {data}"
            return "live health ok"

        def chk_clean_m3u():
            st, hdrs, raw = _http_req(port, "GET", "/api/live/export-clean.m3u", headers=auth_hdr)
            assert st == 200, f"status {st}"
            text = raw.decode("utf-8")
            assert text.startswith("#EXTM3U\n"), "missing #EXTM3U header"
            assert "\r" not in text, "unexpected CR in clean M3U"
            return "clean M3U ok"

        def chk_kiosk_flow():
            st, hdrs, raw = _http_req(
                port,
                "POST",
                "/api/kiosk/create",
                body={"label": "Smoke客厅"},
                headers=auth_hdr,
            )
            assert st == 200, f"create status {st}"
            created = _decode_json(hdrs, raw)
            sess = created["session"]
            tok = sess["url"].split("?t=", 1)[1]

            st_cat, hdrs_cat, raw_cat = _http_req(port, "GET", f"/api/kiosk/catalog?t={tok}")
            assert st_cat == 200, f"catalog status {st_cat}"
            assert "tvs=" not in hdrs_cat.get("set-cookie", ""), "catalog issued tvs cookie"
            assert _decode_json(hdrs_cat, raw_cat).get("ok") is True

            st_blk, _, _ = _http_req(port, "GET", f"/api/state?t={tok}", headers={"X-Kiosk-Token": tok})
            assert st_blk in (401, 403, 404), f"guest unexpectedly accessed /api/state: {st_blk}"

            st_rev, _, _ = _http_req(port, "POST", "/api/kiosk/revoke", body={"id": sess["id"]}, headers=auth_hdr)
            assert st_rev == 200, f"revoke status {st_rev}"

            st_after, _, _ = _http_req(port, "GET", f"/api/kiosk/catalog?t={tok}")
            assert st_after == 401, f"expected 401 after revoke, got {st_after}"
            return f"create->catalog->block({st_blk})->revoke->401"

        # 10. M9 Webhooks & Backup diff
        def chk_webhooks_get_and_ssrf():
            st, hdrs, raw = _http_req(port, "GET", "/api/admin/webhooks", headers=auth_hdr)
            assert st == 200, f"status {st}"
            data = _decode_json(hdrs, raw)
            assert data.get("ok") is True, f"bad payload: {data}"
            assert "url" not in data, "raw webhook url leaked"

            st_s, hdrs_s, raw_s = _http_req(
                port,
                "POST",
                "/api/admin/webhooks/save",
                body={"url": "http://127.0.0.1/x"},
                headers=auth_hdr,
            )
            assert st_s == 400, f"expected 400 SSRF block, got {st_s}"
            assert _decode_json(hdrs_s, raw_s).get("ok") is False
            return "no raw url + SSRF 400"

        def chk_backup_diff():
            st, hdrs, raw = _http_req(port, "GET", "/api/admin/backup/diff", headers=auth_hdr)
            assert st == 200, f"status {st}"
            data = _decode_json(hdrs, raw)
            assert data.get("ok") is True, f"bad payload: {data}"
            return "backup diff ok"

        # 11. v0.5.9 hardening checks via server.front proxy
        def chk_front_large_subs_and_public_blocks():
            big_srt = "".join(f"{i}\n00:00:01,000 --> 00:00:02,000\n{'測試字幕内容' * 12}\n\n" for i in range(1, 700))
            assert len(big_srt.encode("utf-8")) > 64 * 1024
            st, hdrs, raw = _http_req(
                front_lan_port,
                "POST",
                "/tv/api/subs/transform",
                body={"content": big_srt, "t2s": True, "format": "vtt"},
                headers=auth_hdr,
            )
            assert st == 200, f"expected 200 through front.py for >64KB subs, got {st}"
            data = _decode_json(hdrs, raw)
            assert data.get("ok") is True and "测试" in data.get("content", "")

            for pub_path in (
                "/tv/kiosk",
                "/tv/api/kiosk/catalog",
                "/tv/api/live/export-clean.m3u",
                "/tv/api/dlna/devices",
                "/tv/tv/api/admin/webhooks",
                "/TV/cast/tv/admin",
            ):
                st_p, _, _ = _http_req(front_pub_port, "GET", pub_path, headers=auth_hdr)
                assert st_p == 404, f"expected 404 on public port for {pub_path}, got {st_p}"
            st_nest_lan, _, _ = _http_req(front_lan_port, "GET", "/tv/tv/api/admin/webhooks", headers=auth_hdr)
            assert st_nest_lan == 404, f"expected 404 on nested /tv/tv path, got {st_nest_lan}"
            return ">64KB subs 200 + public & nested /tv/tv blocks"

        def chk_vault_all_hashes():
            st, hdrs, raw = _http_req(port, "GET", "/api/vault/all-hashes", headers=auth_hdr)
            assert st == 200, f"status {st}"
            data = _decode_json(hdrs, raw)
            assert data.get("ok") is True and isinstance(data.get("hashes"), list)
            return "vault all-hashes ok"

        checks = [
            ("static_lazy_assets", chk_static_assets),
            ("service_worker_headers", chk_sw),
            ("kiosk_page_csp", chk_kiosk_page),
            ("api_state_gzip_etag_304", chk_state_gzip_etag),
            ("api_stats_gzip_etag_304", chk_stats_gzip_etag),
            ("health_summary", chk_health_summary),
            ("m3_localdrop_range_and_proxy", chk_localdrop),
            ("m4_kids_status_no_secrets", chk_kids_status),
            ("m4_epg_reminders", chk_epg_reminders),
            ("m5_library_tags", chk_lib_tags),
            ("m5_pinyin_search_hnws", chk_pinyin_search),
            ("m5_clip_reject_raw_path", chk_clip_reject_raw_path),
            ("m6_dvr_list", chk_dvr_list),
            ("m6_dvr_reject_raw_url", chk_dvr_reject_raw_url),
            ("m6_playlists_shared", chk_shared_playlists),
            ("m6_stats_month_2026_12", chk_stats_month),
            ("m7_subs_transform_t2s_vtt", chk_subs_transform),
            ("m7_handoff_latest", chk_handoff_latest),
            ("m8_library_upgrade_radar", chk_upgrade_radar),
            ("m8_live_health", chk_live_health),
            ("m8_live_export_clean_m3u", chk_clean_m3u),
            ("m8_kiosk_lifecycle", chk_kiosk_flow),
            ("m9_webhooks_mask_and_ssrf", chk_webhooks_get_and_ssrf),
            ("m9_admin_backup_diff", chk_backup_diff),
            ("v059_front_large_subs_and_public_blocks", chk_front_large_subs_and_public_blocks),
            ("v059_vault_all_hashes", chk_vault_all_hashes),
        ]
        for name, fn in checks:
            check(name, fn)
    finally:
        for srv, thr in (
            (locals().get("front_pub"), locals().get("front_pub_thread")),
            (locals().get("front_lan"), locals().get("front_lan_thread")),
            (manage, server_thread),
        ):
            if srv is not None:
                if thr is not None:
                    srv.shutdown()
                srv.server_close()
            if thr is not None:
                thr.join(timeout=2.0)
        if streams is not None:
            streams.server_close()
        if relay is not None:
            if getattr(relay, "watchrules", None) is not None and callable(getattr(relay.watchrules, "stop", None)):
                relay.watchrules.stop()
            if getattr(relay, "library", None) is not None and callable(getattr(relay.library, "close", None)):
                relay.library.close()
            if getattr(relay, "ytvod", None) is not None:
                relay.ytvod.close()
            if getattr(relay, "watch", None) is not None:
                relay.watch.stop_all()
            if getattr(relay, "dvr", None) is not None:
                relay.dvr.stop_all()
        if accounts is not None:
            accounts.close()
        tmp.cleanup()

    passed = sum(1 for item in details if item["ok"])
    total = len(details)
    return {"ok": passed == total and total > 0, "checks": total, "passed": passed, "details": details}


def main() -> int:
    result = run_smoke()
    for item in result["details"]:
        mark = "PASS" if item["ok"] else "FAIL"
        print(f"[{mark}] {item['name']}: {item['detail']}")
    status = "OK" if result["ok"] else "FAILED"
    print(f"Smoke E2E {status}: {result['passed']}/{result['checks']} checks passed")
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
