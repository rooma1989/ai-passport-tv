"""SSRF-safe Webhook alerts (Milestone 9, #33).

Stores configuration atomically at ``<state_dir>/secrets/webhooks.json`` with
``0o700`` directory and ``0o600`` file permissions. Never logs or exposes the
raw webhook URL via API responses; only masked host display is returned.
"""

from __future__ import annotations

import http.client
import ipaddress
import json
import os
import queue
import secrets
import socket
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Sequence
from pathlib import Path

PROVIDERS = ("generic", "discord", "telegram", "bark")
EVENTS = ("library_new", "dvr_done", "backup_done", "health_warn", "test")
MAX_URL_LEN = 512
SEND_TIMEOUT_S = 8
_MAX_RESP_BYTES = 4096
_ASYNC_QUEUE_MAX = 16


def _ip_is_global(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        return _ip_is_global(ip.ipv4_mapped)
    if (
        ip.is_loopback
        or ip.is_private
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    ):
        return False
    return bool(ip.is_global)


def _resolve_global_ips(url: str, *, resolve_fn=None) -> tuple[bool, str, list[str]]:
    """Validate that ``url`` is an HTTPS URL pointing exclusively to global IPs, returning them."""
    if not isinstance(url, str) or not url:
        return False, "Webhook URL 不能为空", []
    if len(url) > MAX_URL_LEN:
        return False, f"Webhook URL 长度不能超过 {MAX_URL_LEN}", []
    if any(ch.isspace() or ord(ch) < 0x20 or ord(ch) == 0x7F for ch in url):
        return False, "Webhook URL 不能包含空白或控制字符", []

    try:
        parsed = urllib.parse.urlsplit(url)
    except ValueError:
        return False, "Webhook URL 格式不正确", []

    if parsed.scheme.lower() != "https":
        return False, "Webhook URL 仅允许使用 https://", []
    if parsed.username is not None or parsed.password is not None or "@" in parsed.netloc:
        return False, "Webhook URL 不允许包含认证信息", []

    host = parsed.hostname
    if not host:
        return False, "Webhook URL 缺少主机名", []
    if "%" in host:
        return False, "Webhook URL 不允许包含 IPv6 区域标识", []

    try:
        port = parsed.port
    except ValueError:
        return False, "Webhook URL 端口无效", []
    if port is not None and not (1 <= port <= 65535):
        return False, "Webhook URL 端口无效", []

    try:
        literal = ipaddress.ip_address(host)
    except ValueError:
        literal = None

    if literal is not None:
        if not _ip_is_global(literal):
            return False, "不允许向内网、本机或保留 IP 发送 Webhook", []
        return True, "", [str(literal)]

    lower_host = host.rstrip(".").lower()
    if lower_host == "localhost" or lower_host.endswith(".localhost"):
        return False, "不允许向 localhost 发送 Webhook", []

    resolver = resolve_fn or socket.getaddrinfo
    try:
        infos = resolver(host, port or 443, type=socket.SOCK_STREAM)
    except OSError:
        return False, "Webhook 域名解析失败", []
    if not infos:
        return False, "Webhook 域名未解析到可用地址", []

    ips: list[str] = []
    for entry in infos:
        try:
            sockaddr = entry[4]
            ip_str = str(sockaddr[0])
        except (IndexError, TypeError):
            return False, "Webhook 域名解析结果无效", []
        if "%" in ip_str:
            return False, "不允许向带区域标识的地址发送 Webhook", []
        try:
            ip = ipaddress.ip_address(ip_str)
        except ValueError:
            return False, "Webhook 域名解析到无效地址", []
        if not _ip_is_global(ip):
            return False, "目标域名解析到内网、本机或保留地址", []
        normalized = str(ip)
        if normalized not in ips:
            ips.append(normalized)

    return True, "", ips


def validate_webhook_url(url: str, *, resolve_fn=None) -> tuple[bool, str]:
    """Validate that ``url`` is an HTTPS URL pointing exclusively to global IPs."""
    ok, reason, _ips = _resolve_global_ips(url, resolve_fn=resolve_fn)
    return ok, reason


def mask_url(url: str) -> str:
    """Return ``https://<host>/...****`` without leaking path, token, or query."""
    if not isinstance(url, str) or not url:
        return ""
    try:
        parsed = urllib.parse.urlsplit(url)
        port = parsed.port
    except ValueError:
        return ""
    if parsed.scheme.lower() != "https" or not parsed.hostname:
        return ""
    host = parsed.hostname
    if ":" in host:
        host = f"[{host}]"
    if port is not None and port != 443:
        host = f"{host}:{port}"
    return f"https://{host}/...****"


def format_payload(
    provider: str,
    event: str,
    title: str,
    message: str,
    ts: float | None = None,
) -> dict:
    """Build provider-specific JSON payload."""
    if ts is None:
        ts = time.time()
    title_s = str(title or "")
    msg_s = str(message or "")
    if provider == "generic":
        return {"event": str(event), "title": title_s, "message": msg_s, "ts": int(ts)}
    if provider == "discord":
        return {"content": f"**{title_s}**\n{msg_s}"}
    if provider == "telegram":
        return {"text": f"{title_s}\n{msg_s}"}
    if provider == "bark":
        return {"title": title_s, "body": msg_s}
    raise ValueError(f"不支持的 Webhook 类型：{provider}")


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Block all HTTP redirects to prevent SSRF redirect bypasses."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise urllib.error.HTTPError(req.full_url, code, "不允许 Webhook 重定向", headers, fp)


def _normalize_pinned_ips(pinned_ips: Sequence[str] | str) -> tuple[str, ...]:
    if isinstance(pinned_ips, str):
        return (pinned_ips,) if pinned_ips else ()
    return tuple(str(ip) for ip in pinned_ips if ip)


class _PinnedHTTPSConnection(http.client.HTTPSConnection):
    """HTTPS connection pinned to pre-validated IP address(es) with original TLS SNI."""

    def __init__(
        self,
        host,
        port=None,
        *,
        pinned_ips: Sequence[str] | str = (),
        pinned_ip: str = "",
        **kwargs,
    ):
        ips = _normalize_pinned_ips(pinned_ips) if pinned_ips else _normalize_pinned_ips(pinned_ip)
        self._pinned_ips = ips
        self._pinned_ip = ips[0] if ips else ""
        super().__init__(host, port=port, **kwargs)
        self._orig_host = self.host

    def connect(self):
        if not self._pinned_ips:
            raise OSError("未提供已验证的目标 IP")
        raw_sock = None
        last_err: OSError | None = None
        for ip in self._pinned_ips:
            try:
                raw_sock = socket.create_connection(
                    (ip, self.port),
                    self.timeout,
                    self.source_address,
                )
                break
            except OSError as err:
                last_err = err
        if raw_sock is None:
            assert last_err is not None
            raise last_err
        try:
            if self._tunnel_host:
                self.sock = raw_sock
                self._tunnel()
            server_hostname = self._tunnel_host if self._tunnel_host else self._orig_host
            self.sock = self._context.wrap_socket(raw_sock, server_hostname=server_hostname)
        except BaseException:
            raw_sock.close()
            raise


class _PinnedHTTPSHandler(urllib.request.HTTPSHandler):
    """HTTPS handler connecting strictly to validated global IP(s) to stop DNS rebinding."""

    def __init__(self, pinned_ips: Sequence[str] | str, context=None):
        super().__init__(context=context)
        ips = _normalize_pinned_ips(pinned_ips)
        self._pinned_ips = ips
        self._pinned_ip = ips[0] if ips else ""

    def https_open(self, req):
        pinned_ips = self._pinned_ips

        def _factory(host, **kwargs):
            return _PinnedHTTPSConnection(host, pinned_ips=pinned_ips, **kwargs)

        return self.do_open(_factory, req, context=self._context)


def _sanitize_error(error: Exception, secret_url: str) -> str:
    if isinstance(error, urllib.error.HTTPError):
        if 300 <= error.code < 400:
            return f"目标返回重定向（HTTP {error.code}），已拒绝"
        return f"Webhook 发送失败（HTTP {error.code}）"
    return f"Webhook 发送失败（{type(error).__name__}）"


class WebhookStore:
    """Thread-safe persistent store and SSRF-safe dispatcher for Webhook alerts."""

    def __init__(self, state_dir: Path, clock=time.time, sender=None, resolve_fn=None):
        self.state_dir = Path(state_dir)
        self.secrets_dir = self.state_dir / "secrets"
        self.path = self.secrets_dir / "webhooks.json"
        self.clock = clock
        self.sender = sender
        self.resolve_fn = resolve_fn
        self._lock = threading.Lock()
        self._async_queue: queue.Queue | None = None
        self._worker_started = False

    def _defaults(self) -> dict:
        return {
            "enabled": False,
            "provider": "generic",
            "url": "",
            "events": list(EVENTS),
            "last_test_at": None,
            "last_error": "",
        }

    def _load_locked(self) -> dict:
        data = self._defaults()
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return data
        if not isinstance(raw, dict):
            return data
        if isinstance(raw.get("enabled"), bool):
            data["enabled"] = raw["enabled"]
        if isinstance(raw.get("provider"), str) and raw["provider"] in PROVIDERS:
            data["provider"] = raw["provider"]
        if isinstance(raw.get("url"), str):
            data["url"] = raw["url"]
        if isinstance(raw.get("events"), list):
            seen = {e for e in raw["events"] if isinstance(e, str) and e in EVENTS}
            data["events"] = [e for e in EVENTS if e in seen]
        last_test = raw.get("last_test_at")
        if isinstance(last_test, (int, float)) and not isinstance(last_test, bool):
            data["last_test_at"] = float(last_test)
        if isinstance(raw.get("last_error"), str):
            data["last_error"] = raw["last_error"][:200]
        return data

    def _save_locked(self, data: dict) -> None:
        self.secrets_dir.mkdir(parents=True, exist_ok=True)
        os.chmod(self.secrets_dir, 0o700)
        payload = json.dumps(data, ensure_ascii=False, indent=2).encode("utf-8")
        tmp = self.secrets_dir / f".webhooks-{secrets.token_hex(6)}.tmp"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            with os.fdopen(fd, "wb") as out:
                out.write(payload)
                out.flush()
                os.fsync(out.fileno())
            os.chmod(tmp, 0o600)
            os.replace(tmp, self.path)
            os.chmod(self.path, 0o600)
        except BaseException:
            try:
                tmp.unlink()
            except OSError:
                pass
            raise

    def _public_view(self, data: dict) -> dict:
        return {
            "ok": True,
            "enabled": bool(data["enabled"]),
            "provider": data["provider"],
            "url_masked": mask_url(data["url"]),
            "configured": bool(data["url"]),
            "events": list(data["events"]),
            "last_test_at": data["last_test_at"],
            "last_error": data["last_error"],
        }

    def get_config(self) -> dict:
        with self._lock:
            return self._public_view(self._load_locked())

    def save_config(
        self,
        *,
        enabled=None,
        provider=None,
        url=None,
        events=None,
    ) -> tuple[dict, int]:
        with self._lock:
            data = self._load_locked()

            if provider is not None:
                if not isinstance(provider, str) or provider not in PROVIDERS:
                    return {"ok": False, "error": "不支持的 Webhook 类型"}, 400
                data["provider"] = provider

            if events is not None:
                if not isinstance(events, (list, tuple, set)):
                    return {"ok": False, "error": "事件列表格式不正确"}, 400
                chosen: set[str] = set()
                for item in events:
                    if not isinstance(item, str) or item not in EVENTS:
                        return {"ok": False, "error": "包含无效的事件类型"}, 400
                    chosen.add(item)
                data["events"] = [e for e in EVENTS if e in chosen]

            if url is not None:
                if not isinstance(url, str):
                    return {"ok": False, "error": "Webhook URL 格式不正确"}, 400
                if url == "":
                    data["url"] = ""
                    if enabled is None:
                        data["enabled"] = False
                else:
                    ok, reason = validate_webhook_url(url, resolve_fn=self.resolve_fn)
                    if not ok:
                        return {"ok": False, "error": reason}, 400
                    data["url"] = url

            if enabled is not None:
                if not isinstance(enabled, bool):
                    return {"ok": False, "error": "enabled 必须是布尔值"}, 400
                data["enabled"] = enabled

            self._save_locked(data)
            return self._public_view(data), 200

    def _record_status(self, *, tested: bool, at: float, error: str) -> None:
        with self._lock:
            data = self._load_locked()
            if tested:
                data["last_test_at"] = float(at)
            data["last_error"] = error[:200]
            try:
                self._save_locked(data)
            except OSError:
                pass

    def send_event(
        self,
        event: str,
        title: str,
        message: str,
        *,
        force: bool = False,
        override_url: str | None = None,
        override_provider: str | None = None,
    ) -> tuple[dict, int]:
        if not isinstance(event, str) or event not in EVENTS:
            return {"ok": False, "error": "无效的事件类型"}, 400

        with self._lock:
            snap = self._load_locked()

        if not force:
            if not snap["enabled"]:
                return {"ok": False, "skipped": True, "reason": "disabled"}, 200
            if event not in snap["events"]:
                return {"ok": False, "skipped": True, "reason": "event_disabled"}, 200

        now = float(self.clock())
        is_test = force or event == "test"

        if force and override_provider is not None:
            if not isinstance(override_provider, str) or override_provider not in PROVIDERS:
                return {"ok": False, "error": "不支持的 Webhook 类型"}, 400
            provider = override_provider
        else:
            provider = snap["provider"]

        if force and override_url is not None:
            if not isinstance(override_url, str):
                return {"ok": False, "error": "Webhook URL 格式不正确"}, 400
            url = override_url if override_url != "" else snap["url"]
        else:
            url = snap["url"]

        if not url:
            err = "未配置 Webhook URL"
            self._record_status(tested=is_test, at=now, error=err)
            return {"ok": False, "error": err}, 400

        # Re-validate immediately before dispatch and pin connection to validated global IP(s).
        ok, reason, ips = _resolve_global_ips(url, resolve_fn=self.resolve_fn)
        if not ok or not ips:
            self._record_status(tested=is_test, at=now, error=reason or "Webhook 地址解析失败")
            return {"ok": False, "error": reason or "Webhook 地址解析失败"}, 400

        body_bytes = json.dumps(
            format_payload(provider, event, title, message, ts=now),
            ensure_ascii=False,
        ).encode("utf-8")
        headers = {
            "Content-Type": "application/json; charset=utf-8",
            "User-Agent": "RooTV-Webhook/1.0",
        }

        try:
            if self.sender is not None:
                self.sender(url, body_bytes, headers)
            else:
                req = urllib.request.Request(url, data=body_bytes, headers=headers, method="POST")
                opener = urllib.request.build_opener(
                    urllib.request.ProxyHandler({}),
                    _NoRedirectHandler(),
                    _PinnedHTTPSHandler(ips),
                )
                with opener.open(req, timeout=SEND_TIMEOUT_S) as resp:
                    resp.read(_MAX_RESP_BYTES)
        except Exception as error:  # noqa: BLE001
            safe_err = _sanitize_error(error, url)
            self._record_status(tested=is_test, at=now, error=safe_err)
            return {"ok": False, "error": safe_err}, 502

        self._record_status(tested=is_test, at=now, error="")
        return {"ok": True, "event": event, "provider": provider, "sent_at": now}, 200

    def _async_worker(self) -> None:
        while True:
            q = self._async_queue
            if q is None:
                return
            job = q.get()
            try:
                event, title, message = job
                self.send_event(event, title, message)
            except Exception:  # noqa: BLE001
                pass
            finally:
                q.task_done()

    def dispatch_async(self, event: str, title: str, message: str) -> bool:
        """Enqueue a webhook event non-blockingly. Never raises."""
        try:
            if not isinstance(event, str) or event not in EVENTS:
                return False
            with self._lock:
                snap = self._load_locked()
                if not snap["enabled"] or event not in snap["events"] or not snap["url"]:
                    return False
                if self._async_queue is None:
                    self._async_queue = queue.Queue(maxsize=_ASYNC_QUEUE_MAX)
                if not self._worker_started:
                    self._worker_started = True
                    threading.Thread(
                        target=self._async_worker,
                        name="webhook-dispatch",
                        daemon=True,
                    ).start()
                q = self._async_queue
            q.put_nowait((event, str(title or ""), str(message or "")))
            return True
        except Exception:  # noqa: BLE001
            return False
