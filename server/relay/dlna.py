"""DLNA 客厅投屏（SSDP 发现、设备 XML 解析、SOAP 播放控制、HMAC 签名局域网媒体代理）。

只在自建 / 电脑客户端提供；云端、访客和未登录请求一律 404。纯标准库实现，
不走任何 HTTP(S) 代理（避免局域网设备请求泄漏到代理）。

    GET  /api/dlna/media/<token>        局域网免 cookie 媒体代理（仅限 LAN IP + 有效 HMAC 令牌）
    GET  /api/dlna/devices[?scan=1]     列出已发现的 MediaRenderer 设备（scan=1 时发起 SSDP 扫描）
    GET  /api/dlna/status?device_id=... 查询播放状态、进度与时长
    POST /api/dlna/cast                 投屏片库文件或直链（加密平台返回友好提示）
    POST /api/dlna/control              播放控制：play / pause / stop / seek / volume
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import ipaddress
import json
import math
import re
import socket
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from xml.sax.saxutils import escape as xml_escape

from ..tenancy.lanauth import is_lan_ip
from .kids import kids_allows_item
from .vault import is_library_item_hidden

PREFIX = "/api/dlna"
MEDIA_PREFIX = PREFIX + "/media/"

SSDP_ADDR = "239.255.255.250"
SSDP_PORT = 1900
SSDP_ST = "urn:schemas-upnp-org:device:MediaRenderer:1"
SSDP_MAX_PACKET_BYTES = 65535
SSDP_MAX_PACKETS = 128

MAX_DEVICE_XML_BYTES = 256 * 1024
MAX_SOAP_RESPONSE_BYTES = 256 * 1024
MAX_BODY_BYTES = 32 * 1024
DEVICE_FETCH_TIMEOUT_S = 2.5
SOAP_TIMEOUT_S = 4.0
DEFAULT_SCAN_TIMEOUT_S = 1.8
MEDIA_TOKEN_TTL_S = 6 * 3600
MAX_TOKEN_LEN = 1024

AV_TRANSPORT_DEFAULT = "urn:schemas-upnp-org:service:AVTransport:1"
RENDERING_CONTROL_DEFAULT = "urn:schemas-upnp-org:service:RenderingControl:1"

CNPLAT_SITES = frozenset({"qq", "youku", "iqiyi", "mgtv"})
CNPLAT_ERROR = "该平台受官方加密限制，请使用播放器内 AirPlay 隔空播放或 macOS 屏幕镜像"

_LIB_ID_RE = re.compile(r"^[0-9a-f]{16}$")
_DEVICE_ID_RE = re.compile(r"^[0-9a-f]{12}$")
_CTRL_RE = re.compile(r"[\x00-\x1f\x7f]")
_DOCTYPE_OR_ENTITY_RE = re.compile(rb"<!\s*(doctype|entity)\b", re.IGNORECASE)
_LOCATION_RE = re.compile(r"^location\s*:\s*(.+)$", re.IGNORECASE)
_REL_TIME_RE = re.compile(r"^(\d+):(\d{1,2}):(\d{1,2})(?:\.(\d+))?$")
_MM_SS_RE = re.compile(r"^(\d+):(\d{1,2})(?:\.(\d+))?$")
_MIME_RE = re.compile(r"^[A-Za-z0-9!#$&^_.+-]+/[A-Za-z0-9!#$&^_.+-]+$")

_RFC1918_NETWORKS = (
    ipaddress.IPv4Network("10.0.0.0/8"),
    ipaddress.IPv4Network("172.16.0.0/12"),
    ipaddress.IPv4Network("192.168.0.0/16"),
)

_EXT_MIME = {
    ".mp4": "video/mp4",
    ".m4v": "video/mp4",
    ".mkv": "video/x-matroska",
    ".webm": "video/webm",
    ".mov": "video/quicktime",
    ".ts": "video/mp2t",
    ".m3u8": "application/vnd.apple.mpegurl",
    ".avi": "video/x-msvideo",
    ".flv": "video/x-flv",
}


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """禁止 HTTP 重定向，防止局域网设备通过 302 把请求引向 127.0.0.1 或元数据地址。"""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise urllib.error.HTTPError(req.full_url, code, "redirect blocked", headers, fp)


def _direct_opener() -> urllib.request.OpenerDirector:
    return urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirectHandler())


def _is_rfc1918_ipv4(host: str | None) -> bool:
    if not host or "%" in host:
        return False
    try:
        addr = ipaddress.ip_address(host)
    except ValueError:
        return False
    if addr.version != 4:
        return False
    if addr.is_loopback or addr.is_link_local or addr.is_multicast or addr.is_unspecified or addr.is_reserved:
        return False
    return any(addr in net for net in _RFC1918_NETWORKS)


def _is_lan_device_url(url: str) -> bool:
    """严格 SSRF 防护：仅允许 http:// + 无凭据 + 严格 RFC1918 IPv4 的局域网设备地址。"""
    if not isinstance(url, str):
        return False
    raw = url.strip()
    if not raw or len(raw) > 2048 or _CTRL_RE.search(raw) or any(ch.isspace() for ch in raw):
        return False
    try:
        parts = urllib.parse.urlsplit(raw)
    except ValueError:
        return False
    if parts.scheme.lower() != "http":
        return False
    if parts.username is not None or parts.password is not None or "@" in parts.netloc:
        return False
    try:
        port = parts.port
    except ValueError:
        return False
    if port is not None and not (1 <= port <= 65535):
        return False
    return _is_rfc1918_ipv4(parts.hostname)


def _is_safe_media_url(url: str) -> bool:
    """校验用户直链投屏 URL：允许 http/https，无控制字符/凭据，拒绝 loopback 与链路本地元数据地址。"""
    if not isinstance(url, str):
        return False
    raw = url.strip()
    if not raw or len(raw) > 2048 or _CTRL_RE.search(raw) or any(ch.isspace() for ch in raw):
        return False
    try:
        parts = urllib.parse.urlsplit(raw)
    except ValueError:
        return False
    if parts.scheme.lower() not in ("http", "https"):
        return False
    if parts.username is not None or parts.password is not None or "@" in parts.netloc:
        return False
    host = (parts.hostname or "").strip().lower()
    if not host or host == "localhost" or host.endswith(".localhost"):
        return False
    try:
        port = parts.port
    except ValueError:
        return False
    if port is not None and not (1 <= port <= 65535):
        return False
    try:
        addr = ipaddress.ip_address(host)
    except ValueError:
        return True
    if addr.is_loopback or addr.is_link_local or addr.is_multicast or addr.is_unspecified:
        return False
    return True


def _reject_unsafe_xml(xml_bytes: bytes, max_bytes: int) -> bool:
    """返回 True 表示不安全（空、超长或包含 DOCTYPE/ENTITY 声明）。"""
    if not isinstance(xml_bytes, (bytes, bytearray)) or not xml_bytes or len(xml_bytes) > max_bytes:
        return True
    # 去掉 NUL 字节再检测，挡住 UTF-16/UTF-32 编码的 DOCTYPE/ENTITY 注入。
    compact = bytes(xml_bytes).replace(b"\x00", b"")
    if _DOCTYPE_OR_ENTITY_RE.search(compact):
        return True
    return False


def _local_tag(tag: str) -> str:
    if not isinstance(tag, str):
        return ""
    if "}" in tag:
        return tag.rsplit("}", 1)[1]
    if ":" in tag:
        return tag.rsplit(":", 1)[1]
    return tag


def _clean_text(value, limit: int = 128) -> str:
    text = _CTRL_RE.sub(" ", str(value or ""))
    return " ".join(text.split())[:limit]


def _xml_text_escape(value: str) -> str:
    cleaned = _CTRL_RE.sub("", str(value or ""))
    return xml_escape(cleaned, {'"': "&quot;", "'": "&apos;"})


# ---------------------------------------------------------------- SSDP 与设备 XML

def parse_ssdp_locations(raw_packets: list[bytes]) -> list[str]:
    """从 SSDP 响应包中提取合法局域网 LOCATION URL（大小写不敏感、去重保序）。"""
    seen: set[str] = set()
    locations: list[str] = []
    for pkt in raw_packets:
        if not isinstance(pkt, (bytes, bytearray)):
            continue
        text = bytes(pkt[:SSDP_MAX_PACKET_BYTES]).decode("latin-1", errors="ignore")
        for line in text.splitlines():
            match = _LOCATION_RE.match(line.strip())
            if not match:
                continue
            url = match.group(1).strip()
            if url not in seen and _is_lan_device_url(url):
                seen.add(url)
                locations.append(url)
    return locations


def _extract_device_dict(root: ET.Element, location: str) -> dict | None:
    loc_parts = urllib.parse.urlsplit(location)
    loc_host = loc_parts.hostname

    device_el = None
    for el in root.iter():
        if _local_tag(el.tag) == "device":
            device_el = el
            break
    if device_el is None:
        return None

    friendly_name = ""
    udn = ""
    manufacturer = ""
    model_name = ""
    for child in device_el:
        name = _local_tag(child.tag)
        val = (child.text or "").strip()
        if name == "friendlyName" and not friendly_name:
            friendly_name = _clean_text(val, 120)
        elif name == "UDN" and not udn:
            udn = _clean_text(val, 200)
        elif name == "manufacturer" and not manufacturer:
            manufacturer = _clean_text(val, 120)
        elif name == "modelName" and not model_name:
            model_name = _clean_text(val, 120)

    av_transport = ""
    rendering_control = ""
    for el in device_el.iter():
        if _local_tag(el.tag) != "service":
            continue
        svc_type = ""
        ctrl_url = ""
        for child in el:
            cname = _local_tag(child.tag)
            if cname == "serviceType":
                svc_type = (child.text or "").strip()
            elif cname == "controlURL":
                ctrl_url = (child.text or "").strip()
        if not svc_type or not ctrl_url:
            continue
        resolved = urllib.parse.urljoin(location, ctrl_url)
        if not _is_lan_device_url(resolved):
            continue
        if urllib.parse.urlsplit(resolved).hostname != loc_host:
            continue
        if "urn:schemas-upnp-org:service:AVTransport:" in svc_type and not av_transport:
            av_transport = resolved
        elif "urn:schemas-upnp-org:service:RenderingControl:" in svc_type and not rendering_control:
            rendering_control = resolved

    if not av_transport:
        return None

    dev_id = hashlib.sha1(f"{udn}|{location}".encode("utf-8")).hexdigest()[:12]
    return {
        "id": dev_id,
        "name": friendly_name or model_name or (loc_host or "DLNA 设备"),
        "manufacturer": manufacturer,
        "model": model_name,
        "location": location,
        "av_transport": av_transport,
        "rendering_control": rendering_control,
    }


def parse_device_xml(xml_bytes: bytes, location: str) -> dict | None:
    """安全解析 UPnP MediaRenderer 描述 XML（<=256KB、拦截 DOCTYPE/ENTITY、校验控制地址同源 RFC1918）。"""
    if not _is_lan_device_url(location):
        return None
    if _reject_unsafe_xml(xml_bytes, MAX_DEVICE_XML_BYTES):
        return None
    try:
        root = ET.fromstring(xml_bytes)
    except ET.ParseError:
        return None
    return _extract_device_dict(root, location)


def _fetch_device_xml(location: str, timeout_s: float = DEVICE_FETCH_TIMEOUT_S) -> bytes | None:
    if not _is_lan_device_url(location):
        return None
    req = urllib.request.Request(location, headers={"User-Agent": "RooTV-DLNA/1.0"}, method="GET")
    opener = _direct_opener()
    try:
        with opener.open(req, timeout=timeout_s) as resp:
            data = resp.read(MAX_DEVICE_XML_BYTES + 1)
    except (OSError, ValueError, urllib.error.URLError):
        return None
    if len(data) > MAX_DEVICE_XML_BYTES:
        return None
    return data


def _ssdp_msearch(timeout_s: float) -> list[bytes]:
    duration = max(0.1, min(float(timeout_s), 5.0))
    mx = max(1, min(3, int(math.ceil(duration))))
    probe = (
        f"M-SEARCH * HTTP/1.1\r\n"
        f"HOST: {SSDP_ADDR}:{SSDP_PORT}\r\n"
        f'MAN: "ssdp:discover"\r\n'
        f"MX: {mx}\r\n"
        f"ST: {SSDP_ST}\r\n"
        f"\r\n"
    ).encode("ascii")
    packets: list[bytes] = []
    sock = None
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
        sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 2)
        sock.sendto(probe, (SSDP_ADDR, SSDP_PORT))
        deadline = time.monotonic() + duration
        while len(packets) < SSDP_MAX_PACKETS:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            sock.settimeout(remaining)
            try:
                data, _addr = sock.recvfrom(SSDP_MAX_PACKET_BYTES)
            except socket.timeout:
                break
            if data:
                packets.append(data)
    except OSError:
        return packets
    finally:
        if sock is not None:
            try:
                sock.close()
            except OSError:
                pass
    return packets


def discover(timeout_s: float = DEFAULT_SCAN_TIMEOUT_S) -> list[dict]:
    """发起 SSDP 多播搜索并抓取解析设备 XML，返回 MediaRenderer 列表。"""
    raw_packets = _ssdp_msearch(timeout_s)
    locations = parse_ssdp_locations(raw_packets)
    devices: list[dict] = []
    seen_ids: set[str] = set()
    for loc in locations:
        xml_bytes = _fetch_device_xml(loc, timeout_s=DEVICE_FETCH_TIMEOUT_S)
        if not xml_bytes:
            continue
        dev = parse_device_xml(xml_bytes, loc)
        if dev is None or dev["id"] in seen_ids:
            continue
        seen_ids.add(dev["id"])
        devices.append(dev)
    return devices


# ---------------------------------------------------------------- HMAC 签名令牌与 LAN 地址

def _as_secret_bytes(secret: bytes | str) -> bytes:
    if isinstance(secret, bytes):
        return secret
    return str(secret).encode("utf-8")


def derive_secret(relay_key: bytes | str) -> bytes:
    """从中转密钥派生独立的 DLNA 媒体代理 HMAC 密钥。"""
    return hmac.new(_as_secret_bytes(relay_key), b"dlna-media-v1", hashlib.sha256).digest()


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(text: str) -> bytes | None:
    if not isinstance(text, str) or not text:
        return None
    pad = "=" * (-len(text) % 4)
    try:
        return base64.urlsafe_b64decode((text + pad).encode("ascii"))
    except (ValueError, UnicodeEncodeError):
        return None


def sign_media_token(secret: bytes | str, kind: str, target: str, exp: int | None = None) -> str:
    """签发 URL 安全的 HMAC-SHA256 媒体代理令牌（默认 6 小时有效）。"""
    expires = int(time.time() + MEDIA_TOKEN_TTL_S) if exp is None else int(exp)
    payload = json.dumps({"k": str(kind), "t": str(target), "e": expires}, separators=(",", ":")).encode("utf-8")
    payload_b64 = _b64url_encode(payload)
    sig = hmac.new(_as_secret_bytes(secret), payload_b64.encode("ascii"), hashlib.sha256).digest()
    return f"{payload_b64}.{_b64url_encode(sig)}"


def verify_media_token(secret: bytes | str, token: str, now: float | None = None) -> tuple[str, str] | None:
    """校验 HMAC 令牌签名与有效期；有效时返回 (kind, target)，否则返回 None。"""
    if not isinstance(token, str) or not token or len(token) > MAX_TOKEN_LEN:
        return None
    parts = token.split(".")
    if len(parts) != 2:
        return None
    payload_b64, sig_b64 = parts
    if not payload_b64 or not sig_b64:
        return None
    expected = _b64url_encode(
        hmac.new(_as_secret_bytes(secret), payload_b64.encode("ascii"), hashlib.sha256).digest()
    )
    if not hmac.compare_digest(expected, sig_b64):
        return None
    raw = _b64url_decode(payload_b64)
    if raw is None:
        return None
    try:
        data = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return None
    if not isinstance(data, dict):
        return None
    kind = data.get("k")
    target = data.get("t")
    exp = data.get("e")
    if not isinstance(kind, str) or not kind or not isinstance(target, str) or not target:
        return None
    if isinstance(exp, bool) or not isinstance(exp, (int, float)) or not math.isfinite(exp):
        return None
    current = time.time() if now is None else float(now)
    if current >= float(exp):
        return None
    return kind, target


def _detect_local_ipv4() -> str:
    """通过 UDP connect 192.0.2.1:80 推断本机出网私网 IPv4（不发送任何报文）。"""
    sock = None
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.connect(("192.0.2.1", 80))
        ip = sock.getsockname()[0]
        if _is_rfc1918_ipv4(ip):
            return ip
    except OSError:
        return ""
    finally:
        if sock is not None:
            try:
                sock.close()
            except OSError:
                pass
    return ""


def _lan_base_url(relay) -> str:
    public_url = str(getattr(relay, "public_url", "") or "").strip().rstrip("/")
    port = 8080
    if public_url:
        try:
            parts = urllib.parse.urlsplit(public_url)
        except ValueError:
            parts = None
        if parts is not None and parts.scheme.lower() in ("http", "https") and parts.hostname:
            if parts.port:
                port = parts.port
            host_low = parts.hostname.lower()
            is_loopback = host_low in ("localhost", "::1") or host_low.startswith("127.")
            if not is_loopback:
                return f"{parts.scheme.lower()}://{parts.netloc}"
    local_ip = _detect_local_ipv4()
    if local_ip:
        return f"http://{local_ip}:{port}"
    return f"http://127.0.0.1:{port}"


# ---------------------------------------------------------------- SOAP / DIDL-Lite

def build_didl_lite(title: str, media_url: str, mime: str = "video/mp4") -> str:
    safe_mime = mime if isinstance(mime, str) and _MIME_RE.match(mime) else "video/mp4"
    safe_title = _xml_text_escape(_clean_text(title, 200) or "RooTV")
    safe_url = _xml_text_escape(media_url.strip())
    return (
        '<DIDL-Lite xmlns="urn:schemas-upnp-org:metadata-1-0/DIDL-Lite/" '
        'xmlns:dc="http://purl.org/dc/elements/1.1/" '
        'xmlns:upnp="urn:schemas-upnp-org:metadata-1-0/upnp/">'
        '<item id="0" parentID="-1" restricted="1">'
        f"<dc:title>{safe_title}</dc:title>"
        "<upnp:class>object.item.videoItem</upnp:class>"
        f'<res protocolInfo="http-get:*:{safe_mime}:*">{safe_url}</res>'
        "</item></DIDL-Lite>"
    )


def build_soap_envelope(service_type: str, action: str, args_xml: str) -> bytes:
    safe_service = _xml_text_escape(service_type)
    safe_action = _xml_text_escape(action)
    xml = (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" '
        's:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/">'
        "<s:Body>"
        f'<u:{safe_action} xmlns:u="{safe_service}">{args_xml}</u:{safe_action}>'
        "</s:Body></s:Envelope>"
    )
    return xml.encode("utf-8")


def format_rel_time(seconds: float) -> str:
    try:
        val = float(seconds)
    except (TypeError, ValueError):
        return "00:00:00"
    if not math.isfinite(val) or val < 0:
        val = 0.0
    total = int(val)
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}"


def parse_rel_time(text: str) -> float:
    if not isinstance(text, str):
        return 0.0
    raw = text.strip()
    if not raw or raw.upper() in ("NOT_IMPLEMENTED", "NONE", "N/A"):
        return 0.0
    match = _REL_TIME_RE.match(raw)
    if match:
        h, m, s, frac = match.groups()
        base = int(h) * 3600 + int(m) * 60 + int(s)
        return float(base) + (float(f"0.{frac}") if frac else 0.0)
    match = _MM_SS_RE.match(raw)
    if match:
        m, s, frac = match.groups()
        base = int(m) * 60 + int(s)
        return float(base) + (float(f"0.{frac}") if frac else 0.0)
    return 0.0


def parse_position_info(xml_bytes: bytes) -> dict:
    if _reject_unsafe_xml(xml_bytes, MAX_SOAP_RESPONSE_BYTES):
        return {"position": 0.0, "duration": 0.0}
    try:
        root = ET.fromstring(xml_bytes)
    except ET.ParseError:
        return {"position": 0.0, "duration": 0.0}
    rel_text = ""
    dur_text = ""
    for el in root.iter():
        tag = _local_tag(el.tag)
        if tag == "RelTime" and not rel_text:
            rel_text = el.text or ""
        elif tag == "TrackDuration" and not dur_text:
            dur_text = el.text or ""
    return {
        "position": parse_rel_time(rel_text),
        "duration": parse_rel_time(dur_text),
    }


def parse_transport_info(xml_bytes: bytes) -> str:
    if _reject_unsafe_xml(xml_bytes, MAX_SOAP_RESPONSE_BYTES):
        return "UNKNOWN"
    try:
        root = ET.fromstring(xml_bytes)
    except ET.ParseError:
        return "UNKNOWN"
    for el in root.iter():
        if _local_tag(el.tag) == "CurrentTransportState":
            state = _clean_text(el.text or "", 40).upper()
            return state or "UNKNOWN"
    return "UNKNOWN"


def _soap_call(control_url: str, service_type: str, action: str, args_xml: str,
               timeout_s: float = SOAP_TIMEOUT_S) -> bytes:
    if not _is_lan_device_url(control_url):
        raise ValueError("非法的局域网控制地址")
    body = build_soap_envelope(service_type, action, args_xml)
    req = urllib.request.Request(
        control_url,
        data=body,
        headers={
            "Content-Type": 'text/xml; charset="utf-8"',
            "SOAPAction": f'"{service_type}#{action}"',
            "User-Agent": "RooTV-DLNA/1.0",
        },
        method="POST",
    )
    opener = _direct_opener()
    with opener.open(req, timeout=timeout_s) as resp:
        data = resp.read(MAX_SOAP_RESPONSE_BYTES + 1)
    if len(data) > MAX_SOAP_RESPONSE_BYTES:
        raise ValueError("设备响应过大")
    return data


# ---------------------------------------------------------------- 服务对象

class DlnaService:
    def __init__(self, relay, secret: bytes, clock=time.time, scanner=None, soap_caller=None):
        self.relay = relay
        self.secret = secret
        self.clock = clock
        self._scanner = scanner if scanner is not None else discover
        self._soap = soap_caller if soap_caller is not None else _soap_call
        self._lock = threading.Lock()
        self._devices: dict[str, dict] = {}

    def _public_device(self, dev: dict) -> dict:
        return {
            "id": dev["id"],
            "name": dev["name"],
            "manufacturer": dev.get("manufacturer") or "",
            "model": dev.get("model") or "",
            "location": dev["location"],
            "av_transport": dev["av_transport"],
            "rendering_control": dev.get("rendering_control") or "",
        }

    def list_devices(self, scan: bool = False) -> list[dict]:
        if scan:
            found = self._scanner()
            with self._lock:
                self._devices = {d["id"]: dict(d) for d in found if isinstance(d, dict) and d.get("id")}
                return [self._public_device(d) for d in self._devices.values()]
        with self._lock:
            return [self._public_device(d) for d in self._devices.values()]

    def get_device(self, device_id: str) -> dict | None:
        if not isinstance(device_id, str) or not _DEVICE_ID_RE.match(device_id):
            return None
        with self._lock:
            dev = self._devices.get(device_id)
            return dict(dev) if dev is not None else None

    def _mime_for_library_item(self, item: dict | None) -> str:
        if not isinstance(item, dict):
            return "video/mp4"
        ext = str(item.get("ext") or "").strip().lower()
        if ext and not ext.startswith("."):
            ext = "." + ext
        if ext in _EXT_MIME:
            return _EXT_MIME[ext]
        return "video/mp4"

    def cast(self, body: dict) -> tuple[int, dict]:
        item = body.get("item") if isinstance(body.get("item"), dict) else None
        if item is not None:
            play = item.get("play") if isinstance(item.get("play"), dict) else {}
            kind = str(item.get("kind") or play.get("kind") or "").strip().lower()
            site = str(item.get("site") or play.get("site") or "").strip().lower()
            if kind == "cnplat" or site in CNPLAT_SITES:
                return 400, {"ok": False, "error": CNPLAT_ERROR}

        device_id = body.get("device_id")
        device = self.get_device(device_id)
        if device is None:
            return 404, {"ok": False, "error": "未找到该投屏设备，请重新扫描"}

        title = _clean_text(body.get("title") or (item.get("title") if item else "") or "RooTV", 200)
        media_url = ""
        mime = "video/mp4"

        if item is not None:
            play = item.get("play") if isinstance(item.get("play"), dict) else {}
            kind = str(item.get("kind") or play.get("kind") or "").strip().lower()
            site = str(item.get("site") or play.get("site") or "").strip().lower()
            lib_id = str(item.get("id") or play.get("id") or "").strip().lower()
            if (kind == "library" or site == "library") and _LIB_ID_RE.match(lib_id):
                library = getattr(self.relay, "library", None)
                lib_item = library.item(lib_id) if library is not None else None
                if library is None or lib_item is None:
                    return 404, {"ok": False, "error": "片库文件不存在"}
                mime = self._mime_for_library_item(lib_item)
                if not title or title == "RooTV":
                    title = _clean_text(lib_item.get("title") or lib_item.get("name") or "RooTV", 200)
                exp = int(self.clock()) + MEDIA_TOKEN_TTL_S
                token = sign_media_token(self.secret, "library", lib_id, exp)
                media_url = f"{_lan_base_url(self.relay)}/tv{MEDIA_PREFIX}{token}"

        if not media_url:
            raw_url = body.get("url")
            if isinstance(raw_url, str) and _is_safe_media_url(raw_url):
                media_url = raw_url.strip()
            else:
                return 400, {"ok": False, "error": "缺少可投屏的视频地址"}

        didl = build_didl_lite(title, media_url, mime=mime)
        set_args = (
            "<InstanceID>0</InstanceID>"
            f"<CurrentURI>{_xml_text_escape(media_url)}</CurrentURI>"
            f"<CurrentURIMetaData>{_xml_text_escape(didl)}</CurrentURIMetaData>"
        )
        play_args = "<InstanceID>0</InstanceID><Speed>1</Speed>"
        try:
            self._soap(device["av_transport"], AV_TRANSPORT_DEFAULT, "SetAVTransportURI", set_args)
            self._soap(device["av_transport"], AV_TRANSPORT_DEFAULT, "Play", play_args)
        except (OSError, ValueError, urllib.error.URLError):
            return 502, {"ok": False, "error": "向投屏设备发送播放指令失败"}

        return 200, {"ok": True, "device_name": device["name"], "title": title}

    def control(self, body: dict) -> tuple[int, dict]:
        device = self.get_device(body.get("device_id"))
        if device is None:
            return 404, {"ok": False, "error": "未找到该投屏设备，请重新扫描"}

        action = str(body.get("action") or "").strip().lower()
        try:
            if action == "play":
                self._soap(device["av_transport"], AV_TRANSPORT_DEFAULT, "Play",
                           "<InstanceID>0</InstanceID><Speed>1</Speed>")
            elif action == "pause":
                self._soap(device["av_transport"], AV_TRANSPORT_DEFAULT, "Pause",
                           "<InstanceID>0</InstanceID>")
            elif action == "stop":
                self._soap(device["av_transport"], AV_TRANSPORT_DEFAULT, "Stop",
                           "<InstanceID>0</InstanceID>")
            elif action == "seek":
                target_time = format_rel_time(body.get("position", 0))
                self._soap(
                    device["av_transport"],
                    AV_TRANSPORT_DEFAULT,
                    "Seek",
                    "<InstanceID>0</InstanceID><Unit>REL_TIME</Unit>"
                    f"<Target>{_xml_text_escape(target_time)}</Target>",
                )
            elif action == "volume":
                rc_url = device.get("rendering_control") or ""
                if not rc_url:
                    return 400, {"ok": False, "error": "该设备不支持音量控制"}
                try:
                    vol = int(float(body.get("volume", 0)))
                except (TypeError, ValueError):
                    return 400, {"ok": False, "error": "音量参数不对"}
                vol = max(0, min(100, vol))
                self._soap(
                    rc_url,
                    RENDERING_CONTROL_DEFAULT,
                    "SetVolume",
                    "<InstanceID>0</InstanceID><Channel>Master</Channel>"
                    f"<DesiredVolume>{vol}</DesiredVolume>",
                )
            else:
                return 400, {"ok": False, "error": "不支持的控制操作"}
        except (OSError, ValueError, urllib.error.URLError):
            return 502, {"ok": False, "error": "控制指令发送失败"}

        return 200, {"ok": True}

    def status(self, device_id: str) -> tuple[int, dict]:
        device = self.get_device(device_id)
        if device is None:
            return 404, {"ok": False, "error": "未找到该投屏设备，请重新扫描"}
        try:
            pos_xml = self._soap(
                device["av_transport"], AV_TRANSPORT_DEFAULT, "GetPositionInfo",
                "<InstanceID>0</InstanceID>",
            )
            trans_xml = self._soap(
                device["av_transport"], AV_TRANSPORT_DEFAULT, "GetTransportInfo",
                "<InstanceID>0</InstanceID>",
            )
        except (OSError, ValueError, urllib.error.URLError):
            return 502, {"ok": False, "error": "读取设备播放状态失败"}

        pos = parse_position_info(pos_xml)
        state = parse_transport_info(trans_xml)
        return 200, {
            "ok": True,
            "state": state,
            "position": pos["position"],
            "duration": pos["duration"],
        }


# ---------------------------------------------------------------- web.py 路由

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


def attach(relay) -> "DlnaService | None":
    if relay.selfhost is None or relay.accounts is None:
        return None
    return DlnaService(relay, derive_secret(relay.key), clock=relay.clock)


def caller_of(handler, relay):
    if getattr(relay, "dlna", None) is None:
        return None
    caller = handler._caller()
    if caller is None or caller.guest or caller.user is None:
        return None
    return caller


def media(handler, relay, path: str, head_only: bool = False) -> bool:
    """GET/HEAD /api/dlna/media/<token>：在登录检查之前调用，仅限局域网 IP（非公网隧道）+ 有效 HMAC 令牌。"""
    if not path.startswith(MEDIA_PREFIX):
        return False
    service = getattr(relay, "dlna", None)
    is_tunnel = getattr(handler, "_is_public_tunnel", lambda: False)()
    if service is None or not is_lan_ip(handler._ip()) or is_tunnel:
        if head_only:
            handler.send_response(404)
            handler.send_header("Content-Length", "0")
            handler.send_header("Cache-Control", "no-store")
            handler.end_headers()
        else:
            handler._not_found()
        return True
    token = path[len(MEDIA_PREFIX):]
    verified = verify_media_token(service.secret, token, now=service.clock())
    if verified is None:
        if head_only:
            handler.send_response(404)
            handler.send_header("Content-Length", "0")
            handler.send_header("Cache-Control", "no-store")
            handler.end_headers()
        else:
            handler._not_found()
        return True
    kind, target = verified
    if kind == "library" and _LIB_ID_RE.match(target):
        library = getattr(relay, "library", None)
        if library is None:
            if head_only:
                handler.send_response(404)
                handler.send_header("Content-Length", "0")
                handler.send_header("Cache-Control", "no-store")
                handler.end_headers()
            else:
                handler._not_found()
            return True
        if head_only:
            library.serve_file(handler, target, head_only=True)
        else:
            library.serve_file(handler, target)
        return True
    if head_only:
        handler.send_response(404)
        handler.send_header("Content-Length", "0")
        handler.send_header("Cache-Control", "no-store")
        handler.end_headers()
    else:
        handler._not_found()
    return True


def get(handler, relay, path: str) -> bool:
    if path == PREFIX + "/devices":
        caller = caller_of(handler, relay)
        if caller is None:
            handler._not_found()
            return True
        scan_val = str(handler._query().get("scan") or "").strip().lower()
        do_scan = scan_val in ("1", "true", "yes")
        devices = relay.dlna.list_devices(scan=do_scan)
        handler._json({"ok": True, "devices": devices, "scanning": False})
        return True
    if path == PREFIX + "/status":
        caller = caller_of(handler, relay)
        if caller is None:
            handler._not_found()
            return True
        device_id = str(handler._query().get("device_id") or "").strip()
        code, payload = relay.dlna.status(device_id)
        handler._json(payload, code)
        return True
    return False


def post(handler, relay, path: str) -> bool:
    if path == PREFIX + "/cast":
        body = _read_body(handler)
        caller = caller_of(handler, relay)
        if caller is None:
            handler._not_found()
            return True
        if body is None:
            handler._json({"ok": False, "error": "请求格式不对"}, 400)
            return True
        uid = str(caller.user) if (getattr(relay, "tenant", False) and caller.user is not None) else "default"
        item = body.get("item") if isinstance(body.get("item"), dict) else None
        play = item.get("play") if isinstance(item, dict) and isinstance(item.get("play"), dict) else {}
        kind = str((item or {}).get("kind") or play.get("kind") or "").strip().lower()
        site = str((item or {}).get("site") or play.get("site") or "").strip().lower()
        lib_id = str((item or {}).get("id") or play.get("id") or "").strip().lower()
        is_lib_item = bool(item is not None and (kind == "library" or site == "library") and _LIB_ID_RE.match(lib_id))
        library = getattr(relay, "library", None)
        if is_lib_item:
            vault = getattr(relay, "vault", None)
            if vault is not None:
                sid = handler._session_id() if hasattr(handler, "_session_id") else ""
                hidden = vault.all_hidden_hashes(exclude_unlocked_for=(uid, sid))
                if hidden and is_library_item_hidden(library, hidden, lib_id):
                    handler._json({"ok": False, "error": "该内容已在隐私保险箱中锁定"}, 403)
                    return True
        kids_store = getattr(relay, "kids", None)
        if kids_store is not None:
            kr = kids_store.restriction(uid)
            if kr["enabled"]:
                if kr["limit_reached"]:
                    handler._json({"ok": False, "error": "今日观影时长已达上限"}, 403)
                    return True
                if not is_lib_item:
                    handler._json({"ok": False, "error": "儿童模式下不支持外部链接投屏播放"}, 403)
                    return True
                lib_item = library.item(lib_id) if library is not None else None
                if lib_item is not None:
                    libtags = getattr(relay, "libtags", None)
                    utags = libtags.user_map(uid) if libtags is not None else None
                    if not kids_allows_item(library, lib_item, kr["allowed_tags"], user_tags=utags):
                        handler._json({"ok": False, "error": "儿童模式下不允许播放该内容"}, 403)
                        return True
        code, payload = relay.dlna.cast(body)
        handler._json(payload, code)
        return True
    if path == PREFIX + "/control":
        body = _read_body(handler)
        caller = caller_of(handler, relay)
        if caller is None:
            handler._not_found()
            return True
        if body is None:
            handler._json({"ok": False, "error": "请求格式不对"}, 400)
            return True
        code, payload = relay.dlna.control(body)
        handler._json(payload, code)
        return True
    return False
