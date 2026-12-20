"""零依赖局域网 mDNS / Bonjour 广播（macOS 用系统自带 dns-sd，Linux 用 avahi-publish-*）。

让家里的手机、电脑可以用 http://rootv.local:<端口>/tv/ 打开小鼠电视，而不必记每次 DHCP
可能变化的局域网 IP。不依赖任何第三方 Python 包（zeroconf 等）。
"""

from __future__ import annotations

import ipaddress
import platform
import re
import shutil
import subprocess
import threading

_HOST_LABEL_RE = re.compile(r"[^A-Za-z0-9-]+")
_VALID_HOST_CHARS = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?$")


def sanitize_host_label(text: str | None, fallback: str = "") -> str:
    """把主机名清洗成合法的单段 mDNS 标签（仅保留 ASCII 字母、数字和连字符）。"""
    raw = str(text or "").strip().rstrip(".")
    if raw.lower().endswith(".local"):
        raw = raw[:-6]
    cleaned = _HOST_LABEL_RE.sub("-", raw).strip("-")[:63].strip("-")
    if cleaned and _VALID_HOST_CHARS.match(cleaned):
        return cleaned
    return fallback


def is_valid_lan_ipv4(ip: str | None) -> bool:
    """ip 是可用于局域网广播的 IPv4 地址（排除空串、0.0.0.0、127.0.0.0/8）。"""
    if not ip or not isinstance(ip, str):
        return False
    try:
        addr = ipaddress.IPv4Address(ip.strip())
    except (ipaddress.AddressValueError, ValueError):
        return False
    return not addr.is_unspecified and not addr.is_loopback


def _default_local_hostname(platform_name: str) -> str:
    if platform_name == "darwin":
        try:
            done = subprocess.run(["scutil", "--get", "LocalHostName"], capture_output=True, text=True,
                                  encoding="utf-8", errors="replace", timeout=3)
            if done.returncode == 0 and done.stdout.strip():
                return done.stdout.strip()
        except (OSError, subprocess.SubprocessError):
            pass
    return ""


def _default_spawn(argv: list[str]):
    return subprocess.Popen(
        argv,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def _proc_running(proc) -> bool:
    if proc is None:
        return False
    poll = getattr(proc, "poll", None)
    if callable(poll):
        status = poll()
        if isinstance(status, int):
            return False
    return True


def _terminate_proc(proc) -> None:
    if proc is None:
        return
    try:
        terminate = getattr(proc, "terminate", None)
        if callable(terminate):
            terminate()
    except OSError:
        pass
    wait = getattr(proc, "wait", None)
    if callable(wait):
        try:
            wait(timeout=2.0)
            return
        except TypeError:
            try:
                wait()
            except (OSError, subprocess.SubprocessError):
                pass
            return
        except subprocess.TimeoutExpired:
            pass
        except (OSError, subprocess.SubprocessError):
            return
    try:
        kill = getattr(proc, "kill", None)
        if callable(kill):
            kill()
    except OSError:
        pass
    if callable(wait):
        try:
            wait(timeout=2.0)
        except TypeError:
            try:
                wait()
            except (OSError, subprocess.SubprocessError):
                pass
        except (OSError, subprocess.SubprocessError):
            pass


class MdnsAdvertiser:
    """用系统原生工具广播 _http._tcp 与 rootv.local（macOS: dns-sd，Linux: avahi-publish-*）。"""

    def __init__(self, port: int, lan_ip: str = "", host_label: str = "rootv", log=print,
                 platform_name: str | None = None, spawn=None, which=None, local_hostname=None):
        self.port = int(port) if port else 0
        self.lan_ip = (lan_ip or "").strip()
        self.host_label = sanitize_host_label(host_label, fallback="rootv").lower()
        self.log = log
        self._platform = (platform_name or platform.system()).strip().lower()
        self._spawn_given = spawn is not None
        self._spawn = spawn or _default_spawn
        self._which_given = which is not None
        self._which = which or shutil.which
        self._local_hostname = local_hostname
        self._lock = threading.Lock()
        self._procs: list = []
        self._active = False
        self.host = ""

    @property
    def friendly_url(self) -> str:
        with self._lock:
            host, port = self.host, self.port
        if host and port > 0:
            return f"http://{host}:{port}/tv/"
        return ""

    def _get_local_hostname(self) -> str:
        if callable(self._local_hostname):
            raw = self._local_hostname()
        elif isinstance(self._local_hostname, str):
            raw = self._local_hostname
        else:
            raw = _default_local_hostname(self._platform)
        label = sanitize_host_label(raw)
        return f"{label}.local" if label else ""

    def _try_spawn(self, argv: list[str]):
        try:
            proc = self._spawn(argv)
        except (OSError, subprocess.SubprocessError) as error:
            self.log(f"mDNS 广播启动失败（{' '.join(argv[:2])}）：{type(error).__name__}")
            return None
        if not _proc_running(proc):
            return None
        self._procs.append(proc)
        return proc

    def _stop_procs_locked(self) -> None:
        procs, self._procs = self._procs, []
        for proc in procs:
            _terminate_proc(proc)
        self.host = ""
        self._active = False

    def _start_locked(self) -> None:
        self._stop_procs_locked()
        if self.port <= 0:
            return
        if self._platform == "darwin":
            self._start_darwin_locked()
        elif self._platform == "linux":
            self._start_linux_locked()
        else:
            # Windows 及其他平台不启动额外进程，保持空 host / friendly_url。
            self.host = ""

    def _start_darwin_locked(self) -> None:
        if self._which_given or not self._spawn_given:
            dns_sd = self._which("dns-sd")
        else:
            dns_sd = self._which("dns-sd") or "dns-sd"
        proxy_ok = False
        if dns_sd:
            self._try_spawn([
                dns_sd, "-R", "RooTV", "_http._tcp", "local", str(self.port), "path=/tv/",
            ])
            if is_valid_lan_ipv4(self.lan_ip):
                proxy = self._try_spawn([
                    dns_sd, "-P", self.host_label, "_http._tcp", "local", str(self.port),
                    f"{self.host_label}.local", self.lan_ip, "path=/tv/",
                ])
                proxy_ok = proxy is not None
        if proxy_ok:
            self.host = f"{self.host_label}.local"
        else:
            self.host = self._get_local_hostname()
        self._active = bool(self._procs)

    def _start_linux_locked(self) -> None:
        svc_bin = self._which("avahi-publish-service")
        addr_bin = self._which("avahi-publish-address")
        if not svc_bin and not addr_bin:
            self.host = ""
            return
        svc_ok = False
        addr_ok = False
        if svc_bin:
            svc_ok = self._try_spawn([
                svc_bin, "RooTV", "_http._tcp", str(self.port), "path=/tv/",
            ]) is not None
        if addr_bin and is_valid_lan_ipv4(self.lan_ip):
            addr_ok = self._try_spawn([
                addr_bin, f"{self.host_label}.local", self.lan_ip,
            ]) is not None
        if addr_ok:
            self.host = f"{self.host_label}.local"
        elif svc_ok:
            self.host = self._get_local_hostname()
        else:
            self.host = ""
        self._active = bool(self._procs)

    def start(self) -> None:
        with self._lock:
            if self._active:
                return
            self._start_locked()

    def update(self, port: int | None = None, lan_ip: str | None = None) -> None:
        with self._lock:
            new_port = self.port if port is None else (int(port) if port else 0)
            new_ip = self.lan_ip if lan_ip is None else (lan_ip or "").strip()
            if new_port == self.port and new_ip == self.lan_ip and self._active:
                return
            self.port = new_port
            self.lan_ip = new_ip
            if self._active:
                self._start_locked()

    def stop(self) -> None:
        with self._lock:
            self._stop_procs_locked()
