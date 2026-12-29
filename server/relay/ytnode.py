"""YouTube 节点：在海外服务器 cstone 上运行，替阿里云的中转取 YouTube 视频。

单文件、只用标准库、兼容 Python 3.10，部署时只拷这一个文件（/opt/yt-relay/ytnode.py）。
阿里云从不直连 YouTube：它带着 X-Key、只信任本节点的自签证书来调用这里。

    GET /yt/list?channel=<频道地址>   最新 20 个投稿
    GET /yt/playlist?list=<列表 id>   播放列表的全部视频（剧集用，按列表顺序）
    GET /yt/info?id=<视频 id>         标题、时长、所属频道
    GET /yt/search?q=<关键词>&n=<个数>[&kind=channel|playlist][&full=1]
                                      语音搜索：视频按 YouTube 的排序，去掉直播、预告和 Shorts；
                                      kind=channel 搜频道（名字、订阅数），kind=playlist 搜播放列表；
                                      full=1（电脑版的搜索页）视频多给播放数、频道 id、大约的上传时间
    GET /yt/stream?id=<视频 id>&ss=<秒> 压成小码流的 MPEG-TS，实时速度输出
    GET /yt/formats?id=<视频 id>[&prefetch=1][&fresh=1]
                                      电脑上点播（server/relay/ytvod.py）：解析出来的全部格式（编码、分辨率、
                                      大小、直连地址、http 头；yt-dlp 给了 init_range / index_range 时也带上），
                                      和 /yt/stream 共用解析缓存。prefetch=1 是中转的预取：yt-dlp 正忙时马上回答
                                      503 busy，正在跑时来了真正的请求（起播、搜索、列表……）就把它杀掉让路，
                                      绝不让真正的播放等它；fresh=1 不用缓存（地址过期、换了出口 IP 以后重取）。
                                      本机模式下解析视频另走一道（Node._play），起播、预取不排在搜索、列表、
                                      推荐这些后面，搜索、列表也不用挤掉预取
                                      旧节点没有这个路径（404 Not Found），中转据此照旧走 /yt/stream

流用分块编码发送：正常播完发结束块，转码出错则不发直接断开，对端据此分辨。
YouTube 会拦机房 IP（要求登录证明不是机器人），所以 yt-dlp 带一个小号的 cookies 文件。

本机模式（家庭服务器、电脑客户端的 [youtube] mode = "local"）：同一个文件由监督进程作为子进程启动
（--plain：只听 127.0.0.1、明文 HTTP、不要证书），另外多几样：

    --tools-dir   yt-dlp、deno 不是固定路径，每次调用都读 <目录>/components.json（下载、更新它们的是
                  server/selfhost/ytcomponents.py）；还没装好时回答 503 tools missing，装好就能用，不用重启。
                  这里的 yt-dlp 是官方的纯 Python 版（zipapp，yt-dlp-<版本>.pyz，旁边是解开、编译好的同名文件夹），
                  用本机的 Python 跑（ytdlp_command）：打包的电脑客户端是 rootv-core __ytdlp，从源代码跑是
                  python <zipapp>。以前用的单文件版（yt-dlp_macos 等）每次启动都要解压一整个 Python，在 Mac 上
                  一次 --version 就要 37 秒
    --proxy       用户自己的代理（也可以放在环境变量 TV_YT_PROXY 里）：yt-dlp 用 --proxy，ffmpeg 取媒体用
                  http_proxy；socks5 代理 ffmpeg 不认，就在本机开一个只听 127.0.0.1 的 CONNECT 转接口（ConnectShim）
    --remux       选中的格式是 H.264 + AAC 时只换封装（-c copy），不转码
    --no-check    不做启动时和每 6 小时的后台检查（家里的电脑不用定时去碰 YouTube）
    GET /yt/check 不走缓存解析一次测试视频，回答用了几秒和出错的最后一行（设置页的「测试」）
    GET /yt/subscriptions  cookies 那个账号订阅的频道（「订阅」页的「从 YouTube 导入」）：先读
                  feed/channels（订阅的频道列表），读不出频道时再从 feed/subscriptions（订阅的新视频）里收集频道
    GET /web/info?url=<网址>         本机模式，其他网站（websites.py）：一个视频（标题、时长、封面、作者、站）或一个列表
                  （作者页、播放列表：里面的视频），只用 yt-dlp 的专门解析器（不用 generic），本机、内网的网址不收
    GET /web/formats?url=<网址>[&fresh=1]   同 /yt/formats（多留 m3u8 的格式，DRM 的不要）
    GET /web/stream?url=<网址>&ss=<秒>      同 /yt/stream
                  --web-dir 里每个站的 cookies（cookies/<站>.txt）和代理（sites.json，默认直连），每次调用现读；
                  出错时回答 {"error", "kind"}（drm、login、unsupported、gone、geo、error，web_error），不改 YouTube 的健康状态
    GET /yt/feed?kind=rec|history|subs&n=<个数>[&start=<从第几个起>]
                  cookies 那个账号的推荐（yt-dlp 的 :ytrec）、观看记录（:ythis）、订阅的新视频（:ytsubs），
                  电脑版首页的几排（server/relay/accountfeeds.py）。观看记录、订阅要 cookies，没有时 401 login。
                  不缓存（中转按用户缓存）。旧节点没有这个路径（404），中转据此说「节点要更新」
"""

from __future__ import annotations

import argparse
import atexit
import base64
import dataclasses
import hmac
import ipaddress
import json
import os
import re
import select
import socket
import socketserver
import ssl
import subprocess
import sys
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

LIST_SIZE = 20
# 播放列表（剧集）最多取这么多个，和中转的 SERIES_SIZE 一致。
PLAYLIST_SIZE = 1000
# 1 核的机器，同时转码最多两路。
MAX_STREAMS = 2
RUN_TIMEOUT_S = 120
# 解析一个视频在 1 核的 cstone 上要 18 秒左右，而一次起播会连两次（先采样调色板，再正式播放），
# 投屏还会先查一次信息。视频地址能用几个小时，所以解析结果留 30 分钟。
INFO_CACHE_S = 30 * 60
# 解析缓存最多留几个视频（只留用得着的几项，见 slim_info；中转的预取会多解析几个）。
INFO_CACHE_MAX = 48
# /yt/formats 带出去的格式字段（地址、http 头另外处理）。
FORMAT_FIELDS = ("format_id", "ext", "vcodec", "acodec", "width", "height", "fps", "tbr", "vbr", "abr", "asr",
                 "filesize", "filesize_approx", "protocol", "container", "language", "language_preference",
                 "format_note", "audio_channels", "dynamic_range", "quality")
# 后台每 6 小时不走缓存解析一次这个视频，没人在看时也能发现 cookies 过期。
CHECK_VIDEO = "jNQXAC9IVRw"
CHECK_EVERY_S = 6 * 3600
CHUNK_BYTES = 64 * 1024
# 语音搜索：最多要几个；同一个词 10 分钟内直接用上次的结果（中转等不及时，节点仍把这次搜完，
# 再说一遍就快了）；yt-dlp 正在解析别的视频（每个约 18 秒）时最多等这么久，等不到回答 503 busy：
# 中转只等几秒，排长队没有意义。
SEARCH_MAX = 20
# 平铺搜索结果里会有直播、Shorts，多要几个，滤掉后仍够数。
SEARCH_EXTRA = 5
SEARCH_CACHE_S = 10 * 60
SEARCH_WAIT_S = 3
QUERY_MAX = 80
SEARCH_KINDS = ("video", "channel", "playlist")
# YouTube 搜索页只看频道（sp=EgIQAg==）、只看播放列表（sp=EgIQAw==）的筛选参数。
CHANNEL_FILTER = "EgIQAg%3D%3D"
PLAYLIST_FILTER = "EgIQAw%3D%3D"
# 搜索结果里视频的缩略图：去掉查询串后只认这种地址（中转的缩略图代理也只认它）。
_THUMB = re.compile(r"^https://i\.ytimg\.com/vi/[A-Za-z0-9_-]{11}/(?:default|mqdefault|hqdefault|sddefault|maxresdefault)\.jpg$")
_UCID = re.compile(r"^UC[0-9A-Za-z_-]{22}$")
# 订阅的频道：最多列这么多个；feed/subscriptions 退路最多看这么多个视频。
SUBSCRIPTIONS_MAX = 2000
SUBSCRIPTION_VIDEOS = 300
SUBSCRIPTION_FEEDS = ("https://www.youtube.com/feed/channels", "https://www.youtube.com/feed/subscriptions")
# 账号的几排（/yt/feed）：yt-dlp 2026.10.21 认这几个关键词（--extractor-descriptions 里的 youtube:recommended、
# youtube:history、youtube:subscriptions、youtube:watchlater、youtube:favorites）；最多要这么多个。
FEEDS = {"rec": ":ytrec", "history": ":ythis", "subs": ":ytsubs", "watchlater": ":ytwatchlater", "liked": ":ytfav"}
FEED_MAX = 60
# /yt/feed 的 start：往下接着取（推荐页往下滚），至多从第几个起。
FEED_START_MAX = 400
# 没登录（cookies 过期、没有 cookies）时 YouTube 把这两页跳到首页，yt-dlp 说 redirected to youtube.com home page。
LOGIN_HINTS = ("not a bot", "Sign in to confirm", "redirected to youtube.com home page", "requires authentication",
               "This page requires", "login required", "Login required", "use --cookies")
# 先要 360p 的 H.264+AAC 合体格式（18），没有再取 360p 以内的最好的。
FORMAT = "18/b[height<=360]/bv*[height<=360]+ba/b"
_ID = re.compile(r"^[A-Za-z0-9_-]{11}$")
_PLAYLIST = re.compile(r"^(?:PL|OL|UU|FL|RD)[A-Za-z0-9_-]{8,64}$")
_CHANNEL = re.compile(r"^https://www\.youtube\.com/(@[^/?#\s]+|(?:channel|c|user)/[A-Za-z0-9_-]+)$")


@dataclasses.dataclass
class Tools:
    ytdlp: str
    deno: str
    ffmpeg: str
    cookies: str
    proxy: str = ""


# ---- 代理（本机模式）----

PROXY_SCHEMES = ("http", "socks5", "socks5h")
PROXY_ENV = "TV_YT_PROXY"
_PROXY_TEXT = re.compile(r"^[A-Za-z0-9._~%!$&'()*+,;=:@\[\]/-]+$")
TUNNEL_TIMEOUT_S = 15
HEAD_MAX = 8192


@dataclasses.dataclass
class Proxy:
    scheme: str
    host: str
    port: int
    user: str = ""
    password: str = ""


def parse_proxy(url: str) -> Proxy:
    """http://主机:端口、socks5://主机:端口、socks5h://主机:端口（可带 用户:密码@）。看不懂就 ValueError，
    消息里不带原文（可能有密码）。"""
    text = (url or "").strip()
    if not text or len(text) > 300 or not _PROXY_TEXT.match(text):
        raise ValueError("代理地址里有不认识的字符")
    parts = urllib.parse.urlsplit(text)
    scheme = parts.scheme.lower()
    if scheme not in PROXY_SCHEMES:
        raise ValueError("代理要以 http://、socks5:// 或 socks5h:// 开头")
    try:
        port = parts.port
    except ValueError:
        raise ValueError("代理的端口不对") from None
    if not parts.hostname or port is None or not 0 < port < 65536:
        raise ValueError("代理要写成 协议://主机:端口，例如 http://127.0.0.1:端口")
    if parts.path not in ("", "/") or parts.query or parts.fragment:
        raise ValueError("代理地址后面不要带路径")
    return Proxy(scheme, parts.hostname, port, urllib.parse.unquote(parts.username or ""),
                 urllib.parse.unquote(parts.password or ""))


def hide_password(text: str) -> str:
    """把网址里的「用户:密码@」换成「***@」：日志、错误信息里不出现代理的密码。"""
    return re.sub(r"(://)[^/\s:@]+:[^/\s@]*@", r"\1***@", text or "")


def _read_head(sock: socket.socket) -> bytes:
    data = b""
    while b"\r\n\r\n" not in data:
        chunk = sock.recv(1024)
        if not chunk:
            raise OSError("proxy closed the connection")
        data += chunk
        if len(data) > HEAD_MAX:
            raise OSError("proxy answer too long")
    return data


def _recv_exact(sock: socket.socket, size: int) -> bytes:
    data = b""
    while len(data) < size:
        chunk = sock.recv(size - len(data))
        if not chunk:
            raise OSError("proxy closed the connection")
        data += chunk
    return data


def _socks5(sock: socket.socket, proxy: Proxy, host: str, port: int) -> None:
    auth = bool(proxy.user)
    sock.sendall(b"\x05\x02\x00\x02" if auth else b"\x05\x01\x00")
    version, method = _recv_exact(sock, 2)
    if version != 5 or method == 0xFF or (method == 2 and not auth) or method not in (0, 2):
        raise OSError("socks5 proxy refused the authentication method")
    if method == 2:
        user, password = proxy.user.encode(), proxy.password.encode()
        if len(user) > 255 or len(password) > 255:
            raise OSError("socks5 user name or password too long")
        sock.sendall(b"\x01" + bytes([len(user)]) + user + bytes([len(password)]) + password)
        if _recv_exact(sock, 2)[1] != 0:
            raise OSError("socks5 proxy refused the user name or password")
    if proxy.scheme == "socks5":
        # socks5：本机解析域名（socks5h 才交给代理解析）。
        address = ipaddress.ip_address(socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)[0][4][0])
        target = (b"\x01" if address.version == 4 else b"\x04") + address.packed
    else:
        name = host.encode("idna")
        target = b"\x03" + bytes([len(name)]) + name
    sock.sendall(b"\x05\x01\x00" + target + port.to_bytes(2, "big"))
    version, reply, _reserved, kind = _recv_exact(sock, 4)
    if version != 5 or reply != 0:
        raise OSError(f"socks5 proxy could not connect (reply {reply})")
    # 代理告诉我们它这一头的地址：IPv4 4 字节、IPv6 16 字节、域名先一个长度字节；再加 2 字节端口。不用它。
    size = {1: 4, 4: 16}.get(kind)
    if size is None:
        size = _recv_exact(sock, 1)[0]
    _recv_exact(sock, size + 2)


def open_tunnel(proxy: Proxy, host: str, port: int, timeout: float = TUNNEL_TIMEOUT_S) -> socket.socket:
    """经代理连到 host:port，返回连好的套接字（之后就像直连一样用，TLS 由调用方自己套）。"""
    sock = socket.create_connection((proxy.host, proxy.port), timeout=timeout)
    try:
        if proxy.scheme == "http":
            target = f"[{host}]:{port}" if ":" in host else f"{host}:{port}"
            head = f"CONNECT {target} HTTP/1.1\r\nHost: {target}\r\n"
            if proxy.user:
                token = base64.b64encode(f"{proxy.user}:{proxy.password}".encode()).decode()
                head += f"Proxy-Authorization: Basic {token}\r\n"
            sock.sendall((head + "\r\n").encode())
            status = _read_head(sock).split(b"\r\n", 1)[0].split()
            if len(status) < 2 or status[1] != b"200":
                raise OSError(f"proxy answered {status[1].decode('ascii', 'replace') if len(status) > 1 else '?'}")
        else:
            _socks5(sock, proxy, host, port)
    except BaseException:
        sock.close()
        raise
    sock.settimeout(None)
    return sock


def _splice(source: socket.socket, sink: socket.socket) -> None:
    try:
        while chunk := source.recv(CHUNK_BYTES):
            sink.sendall(chunk)
    except OSError:
        pass
    finally:
        for sock in (source, sink):
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass


class ConnectShim:
    """只听 127.0.0.1 的 HTTP CONNECT 代理，把每条连接经 socks5 代理转出去：ffmpeg 的 http_proxy 只认 http://。
    只做 CONNECT（媒体地址都是 https），别的请求回 405。"""

    def __init__(self, proxy: Proxy, log=print):
        self.proxy, self.log = proxy, log
        shim = self

        class Handler(socketserver.BaseRequestHandler):
            def handle(self):
                client = self.request
                client.settimeout(TUNNEL_TIMEOUT_S)
                try:
                    head = _read_head(client)
                except OSError:
                    return
                line = head.split(b"\r\n", 1)[0].decode("latin-1", "replace").split()
                if len(line) != 3 or line[0] != "CONNECT":
                    client.sendall(b"HTTP/1.1 405 Method Not Allowed\r\nContent-Length: 0\r\n\r\n")
                    return
                host, _, port = line[1].rpartition(":")
                host = host.strip("[]")
                if not host or not port.isdigit() or not 0 < int(port) < 65536:
                    client.sendall(b"HTTP/1.1 400 Bad Request\r\nContent-Length: 0\r\n\r\n")
                    return
                try:
                    upstream = open_tunnel(shim.proxy, host, int(port))
                except OSError as error:
                    shim.log(f"经代理连 {host} 失败：{hide_password(str(error))[:160]}")
                    client.sendall(b"HTTP/1.1 502 Bad Gateway\r\nContent-Length: 0\r\n\r\n")
                    return
                client.settimeout(None)
                client.sendall(b"HTTP/1.1 200 Connection established\r\n\r\n")
                other = threading.Thread(target=_splice, args=(upstream, client), daemon=True)
                other.start()
                _splice(client, upstream)
                other.join()
                upstream.close()

        class Server(socketserver.ThreadingTCPServer):
            daemon_threads = True
            allow_reuse_address = True

        self.server = Server(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"

    def start(self) -> "ConnectShim":
        threading.Thread(target=self.server.serve_forever, daemon=True, name="connect-shim").start()
        return self

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


def ffmpeg_proxy_env(environ, proxy_url: str) -> dict:
    """ffmpeg 取媒体用的环境变量：http_proxy 指向代理（socks5 时指向本机的转接口），回环地址不走代理。"""
    env = dict(environ)
    env["http_proxy"] = proxy_url
    hosts = [h for h in (env.get("no_proxy") or env.get("NO_PROXY") or "").split(",") if h.strip()]
    for host in ("localhost", "127.0.0.1", "::1"):
        if host not in hosts:
            hosts.append(host)
    env["no_proxy"] = env["NO_PROXY"] = ",".join(hosts)
    return env


# ---- 本机模式：yt-dlp、deno 在哪，yt-dlp 怎么跑 ----

COMPONENTS_FILE = "components.json"
ZIPAPP_SUFFIX = ".pyz"
# 打包的电脑客户端里跑 yt-dlp 的子命令（tools/ytdlp_run.py 的 COMMAND）。
YTDLP_SUBCOMMAND = "__ytdlp"
# yt-dlp --version 超过这么多秒算「yt-dlp 自己慢」（不是代理慢），搜索超时时据此分开说。
STARTUP_TIMEOUT_S = 90


def zipapp_folder(path: str) -> str | None:
    """yt-dlp-<版本>.pyz 旁边解开、编译好的 yt-dlp-<版本>/ 文件夹（有 .pyc，每次少编译一两秒）；没有时 None。"""
    if not path.endswith(ZIPAPP_SUFFIX):
        return None
    folder = path[:-len(ZIPAPP_SUFFIX)]
    return folder if os.path.isfile(os.path.join(folder, "yt_dlp", "__init__.py")) else None


def ytdlp_command(path: str, frozen: bool | None = None, executable: str | None = None) -> list[str]:
    """跑 yt-dlp 的命令开头。.pyz（本机模式装的纯 Python 版）用这台机器自己的 Python 跑：打包版是
    `rootv-core __ytdlp <yt-dlp>`，从源代码跑是 `python -I -X utf8 <yt-dlp>`；<yt-dlp> 优先用解开的文件夹。
    别的（云端的 /opt/yt-relay/yt-dlp、旧版装的单文件程序）照原样直接运行。"""
    if not path.endswith(ZIPAPP_SUFFIX):
        return [path]
    target = zipapp_folder(path) or path
    frozen = bool(getattr(sys, "frozen", False)) if frozen is None else frozen
    executable = executable or sys.executable
    if frozen:
        return [executable, YTDLP_SUBCOMMAND, target]
    return [executable, "-I", "-X", "utf8", target]


def read_components(tools_dir: str) -> tuple[str, str] | None:
    """<目录>/components.json 里记的 yt-dlp 和 deno（只认目录里的文件名）；没装好时 None。"""
    try:
        with open(os.path.join(tools_dir, COMPONENTS_FILE), encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return None
    found = []
    for name in ("yt-dlp", "deno"):
        entry = data.get(name) if isinstance(data, dict) else None
        file = entry.get("file") if isinstance(entry, dict) else None
        if not isinstance(file, str) or not file or os.path.basename(file) != file or file.startswith("."):
            return None
        path = os.path.join(tools_dir, file)
        if not os.path.isfile(path):
            return None
        found.append(path)
    return found[0], found[1]


def valid_channel(channel: str) -> bool:
    return bool(_CHANNEL.match(channel or ""))


def clean_query(query: str) -> str | None:
    """搜索词：去掉首尾和多余空白；空的、太长的、带控制字符的不收（返回 None）。"""
    query = " ".join((query or "").split())
    if not query or len(query) > QUERY_MAX or any(ord(ch) < 32 or ord(ch) == 127 for ch in query):
        return None
    return query


def _base(tools: Tools) -> list[str]:
    args = ytdlp_command(tools.ytdlp) + ["--js-runtimes", f"deno:{tools.deno}", "--no-warnings",
            "--no-progress", "--socket-timeout", "15", "--ignore-config"]
    if tools.cookies:
        args += ["--cookies", tools.cookies]
    if tools.proxy:
        args += ["--proxy", tools.proxy]
    return args


def list_args(tools: Tools, channel: str) -> list[str]:
    return _base(tools) + ["--flat-playlist", "--playlist-end", str(LIST_SIZE), "-J",
                           "--", channel.rstrip("/") + "/videos"]


def playlist_args(tools: Tools, playlist: str) -> list[str]:
    return _base(tools) + ["--flat-playlist", "--playlist-end", str(PLAYLIST_SIZE), "-J",
                           "--", f"https://www.youtube.com/playlist?list={playlist}"]


def info_args(tools: Tools, video_id: str) -> list[str]:
    return _base(tools) + ["-J", "--no-playlist", "-f", FORMAT,
                           "--", f"https://www.youtube.com/watch?v={video_id}"]


def search_args(tools: Tools, query: str, n: int, kind: str = "video") -> list[str]:
    if kind in ("channel", "playlist"):
        # 搜索页加频道（播放列表）筛选；只取前 n 个（不然 yt-dlp 会一页页翻下去）。
        url = (f"https://www.youtube.com/results?search_query={urllib.parse.quote_plus(query)}"
               f"&sp={CHANNEL_FILTER if kind == 'channel' else PLAYLIST_FILTER}")
        return _base(tools) + ["--flat-playlist", "-J", "--playlist-end", str(n), "--", url]
    # 「ytsearchN:」是 yt-dlp 的搜索前缀；放在「--」之后，搜索词以「-」开头也不会被当成参数。
    # approximate_date：把「3 年前」换算成大约的时刻（只是解析文字，不多访问 YouTube）。
    return _base(tools) + ["--flat-playlist", "-J", "--extractor-args", "youtubetab:approximate_date",
                           "--", f"ytsearch{n + SEARCH_EXTRA}:{query}"]


# ---- 其他网站（本机模式，/web/*）----

# 列表（作者页、播放列表）最多列几个；给电视的流要不超过 480 行的（没有就最好的）。
WEB_LIST_MAX = 50
WEB_FORMAT = "b[height<=480]/bv*[height<=480]+ba/b/bv*+ba"
WEB_URL_MAX = 2000
_WEB_SITE = re.compile(r"^[a-z0-9-]+(?:\.[a-z0-9-]+)+$")
_SECOND_LEVEL = ("com", "net", "org", "gov", "edu", "co", "ac")
_LOCAL_SUFFIXES = (".local", ".lan", ".localhost", ".internal", ".home", ".arpa")
_PROXY_ENV_NAMES = ("http_proxy", "https_proxy", "all_proxy", "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY")
# 错误归类：(归类, HTTP 码, 认得出的字样)，按顺序找第一个。
WEB_ERRORS = (
    ("drm", 422, ("DRM", "drm protected")),
    ("unsupported", 400, ("Unsupported URL", "generic", "is not a valid URL", "No suitable extractor")),
    ("geo", 451, ("geo restrict", "in your country", "in your region",
                  "地区", "版权限制")),
    ("login", 401, ("login", "Login", "log in", "sign in", "Sign in", "cookies", "authentication",
                    "会员", "登录", "VIP", "vip", "premium", "Premium", "subscription")),
    ("gone", 404, ("HTTP Error 404", "Video unavailable", "does not exist", "has been removed", "not found",
                   "Not Found", "Not found", "private", "Private", "deleted")),
)


def web_url_ok(url: str) -> bool:
    """网站的网址能不能交给 yt-dlp：http/https、有主机、不是本机或内网（字面的 IP、localhost、.local 之类）。
    和中转的 websites.safe_url 同样的规则（节点单文件，自己一份）。"""
    if not isinstance(url, str) or not url or len(url) > WEB_URL_MAX or any(ord(ch) < 33 for ch in url):
        return False
    try:
        parts = urllib.parse.urlsplit(url)
        host = (parts.hostname or "").lower()
        parts.port
    except ValueError:
        return False
    if parts.scheme not in ("http", "https") or not host or parts.username or parts.password:
        return False
    try:
        return ipaddress.ip_address(host.strip("[]")).is_global
    except ValueError:
        return host != "localhost" and "." in host and not host.endswith(_LOCAL_SUFFIXES)


def web_site(url: str) -> str:
    """站点的键（主机的最后两段，xxx.com.cn 取三段），和 websites.site_key 一样；看不懂时空串。"""
    try:
        host = (urllib.parse.urlsplit(url).hostname or "").lower().strip(".")
    except ValueError:
        return ""
    labels = [label for label in host.split(".") if label]
    if len(labels) < 2 or not _WEB_SITE.match(host) or labels[-1].isdigit():
        return ""
    take = 3 if len(labels) >= 3 and len(labels[-1]) == 2 and labels[-2] in _SECOND_LEVEL else 2
    return ".".join(labels[-take:])


def web_settings(web_dir: str | None, site: str) -> tuple[str, bool]:
    """(这个站的 cookies 文件，没有时空串, 走不走 YouTube 的代理)。"""
    if not web_dir or not site:
        return "", False
    cookies = os.path.join(web_dir, "cookies", f"{site}.txt")
    try:
        with open(os.path.join(web_dir, "sites.json"), encoding="utf-8") as handle:
            sites = json.load(handle)
        proxied = isinstance(sites, dict) and isinstance(sites.get(site), dict) \
            and sites[site].get("proxy") == "youtube"
    except (OSError, ValueError):
        proxied = False
    return (cookies if os.path.isfile(cookies) else ""), proxied


def web_args(tools: Tools, url: str, cookies: str = "", proxy: str = "") -> list[str]:
    """解析一个网站的网址：只用专门的解析器（default,-generic），这个站自己的 cookies；proxy 空串是直连
    （--proxy "" 盖掉环境变量里的代理）。视频给全部格式和选中的那个（WEB_FORMAT），列表平铺前 WEB_LIST_MAX 个。"""
    args = ytdlp_command(tools.ytdlp) + ["--js-runtimes", f"deno:{tools.deno}", "--no-warnings", "--no-progress",
                                         "--socket-timeout", "15", "--ignore-config",
                                         "--use-extractors", "default,-generic", "--proxy", proxy or ""]
    if cookies:
        args += ["--cookies", cookies]
    return args + ["-J", "--flat-playlist", "--playlist-end", str(WEB_LIST_MAX), "-f", WEB_FORMAT, "--", url]


def hide_urls(text: str) -> str:
    return re.sub(r"https?://\S+", "<地址>", hide_password(text or ""))


def web_error(stderr: str) -> tuple[int, str]:
    """yt-dlp 的错误 → (HTTP 码, 归类)。"""
    text = stderr or ""
    for kind, status, hints in WEB_ERRORS:
        if any(hint in text for hint in hints):
            return status, kind
    return 502, "error"


def _web_thumb(entry: dict) -> str:
    thumb = entry.get("thumbnail")
    if not thumb:
        for t in reversed(entry.get("thumbnails") or []):
            if isinstance(t, dict) and t.get("url"):
                thumb = t["url"]
                break
    thumb = str(thumb or "")
    return thumb if thumb.startswith(("https://", "http://")) else ""


def web_is_list(data: dict) -> bool:
    return data.get("_type") in ("playlist", "multi_video") or ("entries" in data and "formats" not in data)


def web_summary(data: dict, url: str) -> dict:
    """视频 → {"kind": "video", "id"（网址）, "title", "duration", "thumb", "uploader", "site"}；
    列表 → {"kind": "list", "title", "uploader", "site", "entries": [{"url", "title", "duration", "thumb"}]}。"""
    site = str(data.get("extractor_key") or data.get("ie_key") or "")
    if not web_is_list(data):
        return {"kind": "video", "id": url, "title": str(data.get("title") or ""),
                "duration": int(data.get("duration") or 0), "thumb": _web_thumb(data),
                "uploader": str(data.get("uploader") or data.get("channel") or ""), "site": site}
    entries = []
    for e in data.get("entries") or []:
        if not isinstance(e, dict):
            continue
        link = str(e.get("url") or e.get("webpage_url") or "")
        if not web_url_ok(link):
            continue
        entries.append({"url": link, "title": str(e.get("title") or ""),
                        "duration": int(e.get("duration") or 0), "thumb": _web_thumb(e)})
    return {"kind": "list", "title": str(data.get("title") or ""),
            "uploader": str(data.get("uploader") or data.get("channel") or ""), "site": site,
            "entries": entries[:WEB_LIST_MAX]}


def web_format(f: dict) -> dict | None:
    """slim_format 再加上 m3u8 的格式（中转自己的 ffmpeg 读）；DRM 的不要。"""
    found = slim_format(f)
    if found is not None:
        return found
    url = f.get("url")
    if not isinstance(url, str) or not url.startswith(("https://", "http://")) or f.get("has_drm") \
            or str(f.get("protocol") or "") not in ("m3u8", "m3u8_native"):
        return None
    entry = {k: f[k] for k in FORMAT_FIELDS if f.get(k) not in (None, "")}
    entry["url"] = url
    headers = f.get("http_headers")
    if isinstance(headers, dict):
        entry["headers"] = {str(k): str(v) for k, v in headers.items() if isinstance(v, (str, int))}
    return entry


def web_slim(info: dict) -> dict:
    """缓存里留的（网站版的 slim_info）：多留封面、作者、站、选中的格式。"""
    keep = {k: info[k] for k in ("id", "title", "duration", "url", "http_headers", "vcodec", "acodec",
                                 "requested_formats", "format_id", "thumbnail", "uploader", "channel",
                                 "extractor_key", "_version") if k in info}
    keep["formats"] = [f for f in (web_format(f) for f in info.get("formats") or [] if isinstance(f, dict)) if f]
    keep["_slim"] = True
    return keep


def web_formats_summary(info: dict) -> dict:
    return {"id": info.get("id"), "title": info.get("title") or "", "duration": info.get("duration") or 0,
            "format_id": str(info.get("format_id") or ""), "formats": list(info.get("formats") or [])}


def direct_env(environ) -> dict:
    """直连的网站：ffmpeg 的环境去掉代理变量。"""
    return {k: v for k, v in environ.items() if k not in _PROXY_ENV_NAMES}


def _int(value) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else 0


def _thumb(entry: dict) -> str:
    """平铺结果里的缩略图（最大的那张）→ 不带查询串的 i.ytimg.com 地址；没有就空串。"""
    for t in reversed(entry.get("thumbnails") or []):
        url = str(t.get("url") or "").split("?", 1)[0] if isinstance(t, dict) else ""
        if _THUMB.match(url):
            return url
    return ""


def subscriptions_args(tools: Tools, feed: str) -> list[str]:
    end = SUBSCRIPTIONS_MAX if feed.endswith("/channels") else SUBSCRIPTION_VIDEOS
    return _base(tools) + ["--flat-playlist", "-J", "--playlist-end", str(end), "--", feed]


def feed_args(tools: Tools, kind: str, n: int, start: int = 1) -> list[str]:
    """推荐、观看记录、订阅的新视频（平铺，只要前 n 个；start 大于 1 时是第 start 个起的 n 个，YouTube 首页往下滚
    那样一段一段接着取）。订阅的新视频多要「大约的上传时刻」（只解析「3 天前」这种文字，不多访问 YouTube），中转按它
    和 B 站的动态排在一起。"""
    span = ["--playlist-items", f"{start}:{start + n - 1}"] if start > 1 else ["--playlist-end", str(n)]
    args = _base(tools) + ["--flat-playlist", "-J", *span]
    if kind in ("subs", "rec"):
        args += ["--extractor-args", "youtubetab:approximate_date"]
    return args + ["--", FEEDS[kind]]


def feed_summary(listing: dict, n: int) -> dict:
    """:ytrec / :ythis / :ytsubs 的平铺结果 → {"videos": [{"id", "title", "duration", "channel", "channel_id",
    "thumb", "date", "views", "members"?}]}：去掉直播中、预告、Shorts、删掉和私享的；时长、日期、播放数不知道时为 0。
    members：频道会员专享（yt-dlp 按「仅限会员」的角标给 availability subscriber_only），中转看这个账号是不是会员再决定
    显示不显示（accountfeeds.py 的 _members_ok）。"""
    videos, seen = [], set()
    for e in listing.get("entries") or []:
        if not isinstance(e, dict) or not _ID.match(str(e.get("id", ""))) or e["id"] in seen:
            continue
        if e.get("live_status") in ("is_live", "is_upcoming", "post_live") or "/shorts/" in str(e.get("url") or ""):
            continue
        title = " ".join(str(e.get("title") or "").split())
        if not title or title in ("[Deleted video]", "[Private video]"):
            continue
        seen.add(e["id"])
        cid = str(e.get("channel_id") or "")
        try:
            duration = max(0, int(e.get("duration") or 0))
        except (TypeError, ValueError):
            duration = 0
        videos.append({"id": e["id"], "title": title[:200], "duration": duration,
                       "channel": " ".join(str(e.get("channel") or e.get("uploader") or "").split())[:100],
                       "channel_id": cid if _UCID.match(cid) else "", "thumb": _thumb(e),
                       "date": _int(e.get("timestamp")), "views": _int(e.get("view_count"))})
        if e.get("availability") == "subscriber_only":
            videos[-1]["members"] = True
        if len(videos) >= n:
            break
    return {"videos": videos}


def _handle(entry: dict) -> str:
    for key in ("uploader_id", "channel_handle"):
        value = str(entry.get(key) or "")
        if value.startswith("@") and 1 < len(value) <= 100 and re.match(r"^@[^/?#\s]+$", value):
            return value
    url = str(entry.get("uploader_url") or "")
    found = re.match(r"^https://www\.youtube\.com/(@[^/?#\s]+)$", url)
    return found.group(1) if found and len(found.group(1)) <= 100 else ""


def subscriptions_summary(listing: dict) -> dict:
    """feed/channels（一项一个频道）或 feed/subscriptions（一项一个视频，频道在 channel_id 里）的平铺结果 →
    {"channels": [{"id": UC…, "name", "handle": "@…" 或空串, "fans"}]}，去重，按出现的顺序。"""
    channels, seen = [], set()
    for e in listing.get("entries") or []:
        if not isinstance(e, dict):
            continue
        is_channel = _UCID.match(str(e.get("id") or "")) is not None
        cid = str(e.get("id") if is_channel else e.get("channel_id") or "")
        name = " ".join(str(e.get("channel") or e.get("uploader") or (e.get("title") if is_channel else "")
                            or "").split())[:100]
        if not _UCID.match(cid) or cid in seen or not name:
            continue
        seen.add(cid)
        fans = e.get("channel_follower_count") if is_channel else None
        channels.append({"id": cid, "name": name, "handle": _handle(e) if is_channel else "",
                         "fans": fans if isinstance(fans, int) and not isinstance(fans, bool) and fans > 0 else 0})
        if len(channels) >= SUBSCRIPTIONS_MAX:
            break
    return {"channels": channels}


def channel_summary(listing: dict, n: int) -> dict:
    """频道搜索的平铺结果 → {"channels": [{"id": UC…, "name", "fans", "videos"}]}。
    订阅数、视频数 yt-dlp 给不出时为 0。"""
    channels, seen = [], set()
    for e in listing.get("entries") or []:
        if not isinstance(e, dict):
            continue
        cid = str(e.get("channel_id") or e.get("id") or "")
        name = " ".join(str(e.get("channel") or e.get("title") or "").split())
        if not _UCID.match(cid) or cid in seen or not name:
            continue
        seen.add(cid)
        fans, videos = e.get("channel_follower_count"), e.get("playlist_count")
        channels.append({"id": cid, "name": name,
                         "fans": fans if isinstance(fans, int) and not isinstance(fans, bool) else 0,
                         "videos": videos if isinstance(videos, int) and not isinstance(videos, bool) else 0})
    return {"channels": channels[:n]}


def search_summary(listing: dict, n: int, full: bool = False) -> dict:
    """平铺的搜索结果 → 能投屏的视频：去掉直播中、预告、刚播完还在处理的直播、Shorts，
    没有时长的（直播和预告都没有）。full：多给 views（播放数）、channel_id、date（大约的上传时刻，秒），
    没有的为 0 / 空串。"""
    videos = []
    for e in listing.get("entries") or []:
        if not isinstance(e, dict) or not _ID.match(str(e.get("id", ""))):
            continue
        if e.get("live_status") in ("is_live", "is_upcoming", "post_live") or "/shorts/" in str(e.get("url") or ""):
            continue
        try:
            duration = int(e.get("duration") or 0)
        except (TypeError, ValueError):
            continue
        title = e.get("title") or ""
        if duration <= 0 or not title or title in ("[Deleted video]", "[Private video]"):
            continue
        video = {"id": e["id"], "title": title, "duration": duration,
                 "uploader": e.get("channel") or e.get("uploader") or ""}
        if full:
            cid = str(e.get("channel_id") or "")
            video.update(views=_int(e.get("view_count")), channel_id=cid if _UCID.match(cid) else "",
                         date=_int(e.get("timestamp")))
        videos.append(video)
    return {"videos": videos[:n]}


def playlist_search_summary(listing: dict, n: int) -> dict:
    """播放列表搜索的平铺结果 → {"playlists": [{"id", "title", "channel", "count", "thumb"}]}。
    视频数、频道名 yt-dlp 给不出时为 0 / 空串。"""
    playlists, seen = [], set()
    for e in listing.get("entries") or []:
        if not isinstance(e, dict):
            continue
        pid = str(e.get("id") or "")
        title = " ".join(str(e.get("title") or "").split())
        if not _PLAYLIST.match(pid) or pid in seen or not title:
            continue
        seen.add(pid)
        playlists.append({"id": pid, "title": title,
                          "channel": " ".join(str(e.get("channel") or e.get("uploader") or "").split()),
                          "count": _int(e.get("playlist_count")), "thumb": _thumb(e)})
    return {"playlists": playlists[:n]}


_FULL_ONLY = ("views", "channel_id", "date")


def _plain(summary: dict) -> dict:
    """完整的搜索回答 → 不带 full=1 时的回答（和以前一样，语音搜索用）。"""
    if "videos" not in summary:
        return summary
    return {"videos": [{k: v for k, v in video.items() if k not in _FULL_ONLY} for video in summary["videos"]]}


def info_summary(info: dict) -> dict:
    return {"id": info.get("id"), "title": info.get("title") or "",
            "duration": int(info.get("duration") or 0),
            "channel_url": info.get("channel_url") or ""}


def listing_summary(listing: dict) -> dict:
    videos = [{"id": e["id"], "title": e.get("title") or "", "duration": int(e.get("duration") or 0)}
              for e in listing.get("entries") or [] if _ID.match(str(e.get("id", "")))]
    return {"name": listing.get("channel") or listing.get("uploader") or listing.get("title") or "",
            "channel_url": listing.get("channel_url") or "", "videos": videos[:LIST_SIZE]}


def playlist_summary(listing: dict) -> dict:
    # 列表里删掉或私享的视频，平铺列表里标题是 [Deleted video] / [Private video]，时长为空。
    videos = [{"id": e["id"], "title": e.get("title") or "", "duration": int(e.get("duration") or 0)}
              for e in listing.get("entries") or [] if _ID.match(str(e.get("id", "")))
              and e.get("title") not in ("[Deleted video]", "[Private video]")]
    return {"name": listing.get("title") or "", "videos": videos[:PLAYLIST_SIZE]}


def stream_inputs(info: dict) -> list[tuple[str, dict]]:
    """yt-dlp 选中的格式 → [(地址, HTTP 头)]：合体格式一个，音视频分开的两个。"""
    formats = info.get("requested_formats") or ([info] if info.get("url") else [])
    return [(f["url"], dict(f.get("http_headers") or {})) for f in formats if f.get("url")]


def copyable(info: dict) -> bool:
    """选中的格式能不能直接换封装成 MPEG-TS：视频 H.264（avc1），声音 AAC（mp4a）或没有声音。"""
    formats = info.get("requested_formats") or ([info] if info.get("url") else [])
    video = [str(f.get("vcodec") or "") for f in formats if str(f.get("vcodec") or "none") != "none"]
    audio = [str(f.get("acodec") or "") for f in formats if str(f.get("acodec") or "none") != "none"]
    return (len(video) == 1 and video[0].startswith("avc1")
            and all(a.startswith("mp4a") for a in audio) and len(audio) <= 1)


def _byte_range(value) -> list[int] | None:
    """yt-dlp 的 init_range / index_range（[起, 止]、{"start", "end"} 或 "起-止"）→ [起, 止]；看不懂就 None。"""
    if isinstance(value, dict):
        value = [value.get("start"), value.get("end")]
    elif isinstance(value, str) and "-" in value:
        value = value.split("-", 1)
    try:
        start, end = (int(v) for v in value)
    except (TypeError, ValueError):
        return None
    return [start, end] if 0 <= start <= end else None


def slim_format(f: dict) -> dict | None:
    """一个格式里中转用得着的几项（地址、http 头、编码、尺寸、字节范围）；不是直连的 http(s) 文件（m3u8、带 DRM 的）是 None。"""
    url = f.get("url")
    protocol = str(f.get("protocol") or "https")
    if not isinstance(url, str) or not url.startswith(("https://", "http://")) or protocol not in ("https", "http") \
            or f.get("has_drm"):
        return None
    entry = {k: f[k] for k in FORMAT_FIELDS if f.get(k) not in (None, "")}
    entry["url"] = url
    headers = f.get("http_headers")
    if isinstance(headers, dict):
        entry["headers"] = {str(k): str(v) for k, v in headers.items() if isinstance(v, (str, int))}
    for name in ("init_range", "index_range"):
        found = _byte_range(f.get(name))
        if found is not None:
            entry[name] = found
    return entry


def slim_info(info: dict) -> dict:
    """缓存里留的：/yt/info、/yt/stream（requested_formats 或合体的 url）、/yt/formats 用到的几项。
    完整的 -J 输出带着字幕、缩略图列表，一个视频就是几百 KB。"""
    keep = {k: info[k] for k in ("id", "title", "duration", "channel_url", "url", "http_headers", "vcodec", "acodec",
                                 "requested_formats", "_version") if k in info}
    keep["formats"] = [f for f in (slim_format(f) for f in info.get("formats") or [] if isinstance(f, dict)) if f]
    keep["_slim"] = True
    return keep


def formats_summary(info: dict) -> dict:
    """/yt/formats 的回答：{"id", "title", "duration", "formats": [slim_format…]}。"""
    formats = (info if info.get("_slim") else slim_info(info))["formats"]
    return {"id": info.get("id"), "title": info.get("title") or "", "duration": info.get("duration") or 0,
            "formats": formats}


def ffmpeg_args(tools: Tools, inputs: list[tuple[str, dict]], offset: float, copy: bool = False) -> list[str]:
    args = [tools.ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin"]
    for url, headers in inputs:
        headers = dict(headers)
        agent = headers.pop("User-Agent", "")
        extra = "".join(f"{name}: {value}\r\n" for name, value in headers.items())
        if agent:
            args += ["-user_agent", agent]
        if extra:
            args += ["-headers", extra]
        args += ["-re", "-ss", str(int(offset)), "-i", url]
    if len(inputs) > 1:
        args += ["-map", "0:v:0", "-map", "1:a:0"]
    else:
        args += ["-map", "0:v:0", "-map", "0:a:0?"]
    if copy:
        # 本机模式：家里到电视服务是回环，不用为带宽压码率；电视服务自己会按设备的画面再编码。
        return args + ["-c", "copy", "-f", "mpegts", "pipe:1"]
    # 设备只有 240×180，跨境只送必要的码率：240 行、15 帧、约 300 kbit/s。
    args += ["-vf", "scale=-2:240,fps=15", "-c:v", "libx264", "-preset", "ultrafast",
             "-tune", "zerolatency", "-pix_fmt", "yuv420p", "-b:v", "300k", "-maxrate", "400k",
             "-bufsize", "600k", "-g", "30", "-c:a", "aac", "-b:a", "48k", "-ac", "1",
             "-ar", "44100", "-f", "mpegts", "pipe:1"]
    return args


def error_status(stderr: str) -> int:
    text = stderr or ""
    if "not a bot" in text or "Sign in to confirm" in text:
        return 503
    for gone in ("Video unavailable", "Private video", "has been removed", "This video is not available",
                 "members-only", "This channel does not exist", "does not exist", "HTTP Error 404"):
        if gone in text:
            return 404
    return 502


def _run(args: list[str]) -> tuple[int, str, str]:
    # yt-dlp 的 -J 只输出 ASCII；错误信息按 UTF-8 读（本机的 Python 版就是 UTF-8），读不了的字换掉。
    done = subprocess.run(args, capture_output=True, text=True, encoding="utf-8", errors="replace",
                          timeout=RUN_TIMEOUT_S, stdin=subprocess.DEVNULL)
    return done.returncode, done.stdout, done.stderr


def _popen(args: list[str], env: dict | None = None):
    return subprocess.Popen(args, stdout=subprocess.PIPE, stdin=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL, env=env)


def _start(args: list[str]):
    """预取用的 yt-dlp：能半路杀掉的进程（communicate()、kill()、returncode），真正的请求来了就让路。"""
    return subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL,
                            text=True, encoding="utf-8", errors="replace")


class _Prefetch:
    """正在跑的那一次预取：视频 id、进程，被真正的请求杀掉时 preempted 为真。"""

    def __init__(self, video_id: str):
        self.video_id = video_id
        self.proc = None
        self.preempted = False

    def preempt(self) -> None:
        self.preempted = True
        if self.proc is not None:
            try:
                self.proc.kill()
            except OSError:
                pass


# 像是 YouTube 改了页面、旧的 yt-dlp 跟不上的错误：中转（ytupdate.py）看到就马上去查有没有新版 yt-dlp。
# 「Sign in to confirm」也算：它是 cookies 过期的信号，也常常是新版 yt-dlp 换了取视频的办法就好了。
EXTRACTOR_HINTS = ("Unable to extract", "unable to extract", "Sign in to confirm", "not a bot",
                   "HTTP Error 403", "nsig extraction failed", "Signature extraction failed",
                   "Failed to extract any player response", "Requested format is not available",
                   "Some web client https formats have been skipped", "please report this issue")


def looks_broken(stderr: str) -> bool:
    """yt-dlp 的错误像是它自己跟不上 YouTube 了（新版常常能好）。"""
    text = stderr or ""
    return any(hint in text for hint in EXTRACTOR_HINTS)


NETWORK_HINTS = ("Unable to download", "Failed to resolve", "Connection refused", "timed out",
                 "Network is unreachable", "getaddrinfo", "Tunnel connection failed", "ProxyError",
                 "Connection reset", "Remote end closed", "Unable to connect to proxy", "SSL",
                 "No route to host", "Temporary failure in name resolution", "nodename nor servname")


_GENERIC_TITLE = "youtube video #"
_DEFINITIVE_ERRORS = (
    "not a bot",
    "Sign in to confirm",
    "Video unavailable",
    "Private video",
    "This video is available to this channel's members",
    "members-only",
    "This live event will begin",
)

# 常驻 yt_dlp 工作进程（本机模式）：复用 YoutubeIE._player_cache 与 HTTP 长连接，
# 跳过 webpage/initial_data 后热解析从 ~13–15s 降到 ~4.3s；stdout 只输出单行 JSON 协议。
_WARM_WORKER_CODE = r"""
import contextlib, json, sys
sys.path.insert(0, sys.argv[1])
import yt_dlp

KEEP = (
    "id", "title", "duration", "channel_url", "url", "http_headers",
    "vcodec", "acodec", "requested_formats", "is_live", "_version",
)
ydls = {}
real_out = sys.stdout

def get_ydl(fast, cookies, proxy, deno, fmt, client="tv"):
    key = (bool(fast), cookies or "", proxy or "", deno or "", fmt or "", client or "tv")
    y = ydls.get(key)
    if y is not None:
        return y
    yt_args = {}
    if client != "default":
        yt_args["player_client"] = ["tv_downgraded"]
    if fast:
        yt_args["player_skip"] = ["webpage", "initial_data"]
    opts = {
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "socket_timeout": 15,
        "format": fmt,
        "js_runtimes": {"deno": {"path": deno}},
    }
    if yt_args:
        opts["extractor_args"] = {"youtube": yt_args}
    if cookies:
        opts["cookiefile"] = cookies
    if proxy:
        opts["proxy"] = proxy
    y = yt_dlp.YoutubeDL(opts)
    ydls[key] = y
    return y

for line in sys.stdin:
    line = line.strip()
    if not line:
        continue
    try:
        req = json.loads(line)
        vid = req["id"]
        fast = bool(req.get("fast"))
        client = req.get("client") or "tv"
        y = get_ydl(fast, req.get("cookies"), req.get("proxy"), req.get("deno"), req.get("format"), client=client)
        with contextlib.redirect_stdout(sys.stderr):
            info = y.extract_info(f"https://www.youtube.com/watch?v={vid}", download=False)
        if not isinstance(info, dict):
            raise RuntimeError("empty extractor result")
        out = {k: info[k] for k in KEEP if k in info}
        out["formats"] = [
            f for f in (info.get("formats") or [])
            if isinstance(f, dict) and (f.get("url") or f.get("manifest_url"))
        ]
        msg = {"ok": True, "info": out}
    except Exception as exc:
        msg = {"ok": False, "error": str(exc)}
    real_out.write(json.dumps(msg, ensure_ascii=True) + "\n")
    real_out.flush()
"""


class _WarmYtWorker:
    """常驻 yt_dlp 子进程封装：本机模式热解析视频格式与直连地址，异常或不支持时返回 None 交由 CLI 兜底。"""

    def __init__(self, popen=subprocess.Popen):
        self._popen = popen
        self._lock = threading.Lock()
        self._proc = None
        self._sig = None

    @staticmethod
    def eligible(tools: Tools) -> bool:
        return (
            not getattr(sys, "frozen", False)
            and tools.ytdlp.endswith(ZIPAPP_SUFFIX)
            and bool(tools.cookies)
            and os.path.isfile(tools.cookies)
        )

    @staticmethod
    def _tools_sig(tools: Tools) -> tuple:
        target = zipapp_folder(tools.ytdlp) or tools.ytdlp
        try:
            st = os.stat(tools.cookies)
            cookie_sig = (st.st_mtime, st.st_size)
        except OSError:
            cookie_sig = (0.0, 0)
        return (target, tools.deno, tools.cookies, cookie_sig[0], cookie_sig[1], tools.proxy)

    def _start_locked(self, tools: Tools, sig: tuple) -> None:
        self._close_locked()
        target = sig[0]
        cmd = [sys.executable, "-I", "-X", "utf8", "-u", "-c", _WARM_WORKER_CODE, target]
        self._proc = self._popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
            bufsize=1,
        )
        self._sig = sig

    def _close_locked(self) -> None:
        proc = self._proc
        self._proc = None
        self._sig = None
        if proc is None:
            return
        for stream in (getattr(proc, "stdin", None), getattr(proc, "stdout", None)):
            if stream is not None:
                try:
                    stream.close()
                except OSError:
                    pass
        try:
            proc.kill()
        except OSError:
            pass
        try:
            proc.wait(timeout=2)
        except Exception:  # noqa: BLE001
            pass

    def close(self) -> None:
        with self._lock:
            self._close_locked()

    def resolve(self, tools: Tools, video_id: str, *, fast: bool, client: str = "tv",
                timeout: float = RUN_TIMEOUT_S) -> tuple[int, dict | str] | None:
        if not self.eligible(tools):
            return None
        with self._lock:
            sig = self._tools_sig(tools)
            if self._proc is None or self._proc.poll() is not None or self._sig != sig:
                try:
                    self._start_locked(tools, sig)
                except OSError:
                    self._close_locked()
                    return None
            proc = self._proc
            if proc is None or proc.stdin is None or proc.stdout is None:
                return None
            req = {
                "id": video_id,
                "fast": bool(fast),
                "client": client,
                "cookies": tools.cookies,
                "proxy": tools.proxy,
                "deno": tools.deno,
                "format": FORMAT,
            }
            try:
                proc.stdin.write(json.dumps(req) + "\n")
                proc.stdin.flush()
            except OSError:
                self._close_locked()
                return None
            try:
                if hasattr(select, "select"):
                    ready, _, _ = select.select([proc.stdout], [], [], timeout)
                    if not ready:
                        self._close_locked()
                        return 504, "yt-dlp timed out"
                line = proc.stdout.readline()
            except (OSError, ValueError):
                self._close_locked()
                return None
            if not line:
                self._close_locked()
                return None
        try:
            data = json.loads(line)
        except ValueError:
            self.close()
            return None
        if not isinstance(data, dict):
            return None
        if not data.get("ok"):
            err = str(data.get("error") or "")
            if any(hint in err for hint in _DEFINITIVE_ERRORS):
                return error_status(err), hide_password(err.splitlines()[-1][:200])
            return None
        info = data.get("info")
        if not isinstance(info, dict):
            return None
        formats = [f for f in (info.get("formats") or []) if isinstance(f, dict)]
        has_playable = bool(
            info.get("url")
            or info.get("requested_formats")
            or any(f.get("url") for f in formats)
        )
        if not has_playable:
            return None
        if info.get("is_live"):
            has_m3u8 = any(
                "m3u8" in str(f.get("protocol") or f.get("ext") or "") and f.get("url")
                for f in formats
            )
            if not has_m3u8:
                return None
        if not fast:
            title = str(info.get("title") or "").strip()
            if not title or title.lower().startswith(_GENERIC_TITLE):
                return None
        return 200, info


class Node:
    def __init__(self, tools: Tools, key: str, run=_run, popen=_popen, log=print,
                 tools_dir: str | None = None, remux: bool = False, ffmpeg_env: dict | None = None,
                 measure: bool = False, start=_start, web_dir: str | None = None):
        """tools_dir：本机模式，yt-dlp、deno 每次从这里的 components.json 找（tools 里的那两项不用）。
        remux：H.264 + AAC 时只换封装。ffmpeg_env：给 ffmpeg 的环境变量（代理），None 时照监督进程的。
        measure：本机模式下每换一个 yt-dlp 就在后台量一次 --version 要几秒（/yt/health 的 startup），
        搜索超时时中转据此说是 yt-dlp 自己慢还是代理慢。start：预取用的 yt-dlp 进程（_start，测试换掉它）。"""
        self.tools = tools
        self.key = key
        # 其他网站（/web/*）：每个站的 cookies 和代理设置所在的目录（本机模式，websites.py 写它）；None 时没有。
        self.web_dir = web_dir
        self.run = run
        self.start = start
        self.popen = popen
        self.log = log
        self.tools_dir = tools_dir
        self.remux = remux
        self.ffmpeg_env = ffmpeg_env
        self.last_error = ""
        self.streams = threading.BoundedSemaphore(MAX_STREAMS)
        self._info: dict[str, tuple[float, dict]] = {}
        self._info_lock = threading.Lock()
        self._fallback_client: dict[str, float] = {}
        # 搜索结果：(种类, 词, 个数) → (时刻, 回答)。
        self._searches: dict[tuple[str, str, int], tuple[float, dict]] = {}
        # 列表、搜索、推荐这些一次只跑一个 yt-dlp：每个要带一个 deno，两个并发在 400M 的内存上限里会被 OOM 杀掉。
        # 设备每次起播连两次（先采样调色板），同一视频的第二个请求等第一个解析完直接用缓存。
        self._ytdlp = threading.Lock()
        # 解析视频（起播、预取：video_info）走的那一道。cstone 上就是上面那一道；本机模式（tools_dir）另开一道：
        # 家里的电脑没有 400M 的上限，起播不用排在首页的推荐、观看记录、关注同步、搜索后面（一次十几到几十秒，
        # 以前点了 YouTube 视频要先等它们跑完）。所以本机模式下最多同时两个 yt-dlp。
        self._play = threading.Lock() if tools_dir is not None else self._ytdlp
        # 预取（/yt/formats?prefetch=1）让路用：等着解析那一道的真正请求有几个、正在跑的预取（_Prefetch）。
        self._gate = threading.Lock()
        self._waiting = 0
        self._prefetch: _Prefetch | None = None
        # 本机模式下常驻 yt_dlp 热解析进程：播放与预取各走一道，预取不再挡住点击起播。
        self._use_warm = (tools_dir is not None and run is _run and start is _start)
        self._play_worker: _WarmYtWorker | None = _WarmYtWorker() if self._use_warm else None
        self._prefetch_worker: _WarmYtWorker | None = _WarmYtWorker() if self._use_warm else None
        self._prefetch_lock = threading.Lock()
        self._prefetch_id: str | None = None
        self._prefetch_ev: threading.Event | None = None
        if self._use_warm:
            atexit.register(self.close)
        self.clock = time.monotonic
        # 最近一次 YouTube 解析的结果，给中转判断 cookies 是否过期：
        # unknown（还没解析过）、ok、login（要求登录）、error（其他失败）；broken：失败像是 yt-dlp 跟不上了
        # （looks_broken，中转据此提前查新版）。
        self.health = {"state": "unknown", "at": 0.0, "version": "", "broken": False}
        self.measure = measure
        # 量过的 yt-dlp：(路径, 秒数)；秒数 None = 正在量或量失败。
        self.startup: tuple[str, float | None] | None = None
        self._startup_lock = threading.Lock()

    def _record(self, state: str, version: str = "", broken: bool = False) -> None:
        self.health = {"state": state, "at": time.time(),
                       "version": version or self.health.get("version", ""), "broken": bool(broken)}

    def close(self) -> None:
        for worker in (self._play_worker, self._prefetch_worker):
            if worker is not None:
                worker.close()

    def busy(self) -> bool:
        """这会儿有 yt-dlp 在跑或在排队（起播、预取、列表、搜索）：中转不在这时换 yt-dlp。"""
        with self._gate:
            waiting = self._waiting
        return bool(waiting) or self._play.locked() or self._ytdlp.locked() or self._prefetch_lock.locked()

    def current_tools(self) -> Tools | None:
        """这次调用用的工具。本机模式现找 yt-dlp、deno（还没装好时 None），cookies 文件在才带上。"""
        if self.tools_dir is None:
            return self.tools
        found = read_components(self.tools_dir)
        if found is None:
            return None
        if self.measure:
            self._measure_later(found[0])
        cookies = self.tools.cookies if self.tools.cookies and os.path.isfile(self.tools.cookies) else ""
        return dataclasses.replace(self.tools, ytdlp=found[0], deno=found[1], cookies=cookies)

    def _measure_later(self, path: str) -> None:
        with self._startup_lock:
            if self.startup is not None and self.startup[0] == path:
                return
            self.startup = (path, None)
        threading.Thread(target=self.measure_startup, args=(path,), daemon=True, name="ytdlp-startup").start()

    def measure_startup(self, path: str) -> float | None:
        """yt-dlp --version 要几秒（不连网，只是启动）。跑不了时 None。"""
        started = time.monotonic()
        try:
            code, _out, _err = self.run(ytdlp_command(path) + ["--version"])
        except subprocess.TimeoutExpired:
            code = 0    # 超时也是「慢」：记下等了多久
        except (OSError, subprocess.SubprocessError):
            code = -1
        seconds = round(time.monotonic() - started, 1) if code == 0 else None
        with self._startup_lock:
            if self.startup is None or self.startup[0] == path:
                self.startup = (path, seconds)
        if seconds is not None:
            self.log(f"yt-dlp 启动要 {seconds} 秒")
        return seconds

    def startup_seconds(self) -> float | None:
        found = self.startup
        return found[1] if found else None

    def check(self) -> None:
        """不走缓存解析一次测试视频，只为更新健康状态。"""
        tools = self.current_tools()
        if tools is not None:
            self.ytdlp_json(info_args(tools, CHECK_VIDEO))

    def check_now(self) -> dict:
        """设置页的「测试」：不走缓存解析测试视频，{"state", "seconds", "error", "version", "tools", "startup"}
        （startup：yt-dlp --version 要几秒，没量过时 None）。"""
        tools = self.current_tools()
        if tools is None:
            return {"state": "missing", "seconds": 0, "error": "", "version": "", "tools": False}
        started = time.monotonic()
        code, data = self.ytdlp_json(info_args(tools, CHECK_VIDEO))
        state = "ok" if code == 200 else {503: "login", 504: "slow"}.get(code, "error")
        if state == "error" and any(hint in str(data) for hint in NETWORK_HINTS):
            state = "network"
        return {"state": state, "seconds": round(time.monotonic() - started, 1),
                "error": "" if code == 200 else hide_password(str(data))[:200],
                "version": self.health.get("version", ""), "tools": True, "startup": self.startup_seconds()}

    def _cached(self, video_id: str):
        with self._info_lock:
            cached = self._info.get(video_id)
            if cached and self.clock() - cached[0] < INFO_CACHE_S:
                return cached[1]
        return None

    def _take(self, video_id: str | None = None, timeout: float | None = None, lane=None) -> bool:
        """真正的请求要 yt-dlp：正在跑的预取（别的视频的）马上杀掉让路；同一个视频的预取等它跑完（结果进缓存）。
        timeout：最多等几秒（None 一直等）；lane：哪一道（默认解析视频的那一道），不是预取那一道时不用让路。
        等到了返回 True，之后要 release() 那一道。"""
        lane = self._play if lane is None else lane
        wait = -1 if timeout is None else timeout
        if lane is not self._play:
            return lane.acquire(timeout=wait)
        with self._gate:
            self._waiting += 1
            running = self._prefetch
        try:
            if running is not None and running.video_id != video_id:
                running.preempt()
            return self._play.acquire(timeout=wait)
        finally:
            with self._gate:
                self._waiting -= 1

    def _remember(self, video_id: str, info: dict, slim=None) -> dict:
        info = (slim or slim_info)(info)
        now = self.clock()
        with self._info_lock:
            self._info = {k: v for k, v in self._info.items() if now - v[0] < INFO_CACHE_S and k != video_id}
            self._info[video_id] = (now, info)
            while len(self._info) > INFO_CACHE_MAX:
                del self._info[min(self._info, key=lambda k: self._info[k][0])]
        return info

    def _note_status(self, code: int, data: dict | str) -> None:
        if code == 200 and isinstance(data, dict):
            version = (data.get("_version") or {}).get("version", "")
            self._record("ok", version)
            return
        err = str(data or "")
        if err:
            self.last_error = err[:200]
        if code == 504:
            return
        self._record({503: "login", 404: "ok"}.get(code, "error"),
                     broken=code != 404 and looks_broken(err))

    @staticmethod
    def _has_real_title(info: dict | None) -> bool:
        if not isinstance(info, dict):
            return False
        title = str(info.get("title") or "").strip()
        return bool(title) and not title.lower().startswith(_GENERIC_TITLE)

    def _cached_for(self, video_id: str, need_title: bool) -> dict | None:
        info = self._cached(video_id)
        if info is None:
            return None
        if need_title and not self._has_real_title(info):
            return None
        return info

    def video_info(self, video_id: str, prefetch: bool = False, fresh: bool = False,
                   need_title: bool = False) -> tuple[int, dict | str]:
        """解析一个视频（缓存 INFO_CACHE_S）。prefetch：中转的预取，yt-dlp 正忙、有真正的请求在等时马上 503 busy，
        跑的时候来了真正的请求就被杀掉（也是 503 busy）。fresh：先扔掉缓存里的这一个（地址过期了）。
        need_title：/yt/info 需要真实标题，不复用跳过 webpage 的占位标题。"""
        if fresh:
            with self._info_lock:
                self._info.pop(video_id, None)
                self._fallback_client[video_id] = self.clock()
                if len(self._fallback_client) > 200:
                    oldest = min(self._fallback_client, key=self._fallback_client.get)
                    self._fallback_client.pop(oldest, None)
        info = self._cached_for(video_id, need_title)
        if info is not None:
            return 200, info
        tools = self.current_tools()
        if tools is None:
            return 503, "tools missing"
        with self._info_lock:
            fb_at = self._fallback_client.get(video_id)
            use_default = fresh or (fb_at is not None and self.clock() - fb_at < 3600.0)
        if prefetch:
            if use_default:
                return 503, "busy"
            if self._prefetch_worker is not None and self._prefetch_worker.eligible(tools):
                return self._warm_prefetch_info(tools, video_id)
            return self._prefetch_info(tools, video_id)
        if not fresh:
            with self._gate:
                ev = self._prefetch_ev if self._prefetch_id == video_id else None
            if ev is not None:
                ev.wait(timeout=RUN_TIMEOUT_S)
                info = self._cached_for(video_id, need_title)
                if info is not None:
                    return 200, info
        self._take(video_id)
        try:
            # 等锁期间别的请求（或同一个视频的预取）可能已经解析好了。
            info = self._cached_for(video_id, need_title)
            if info is not None:
                return 200, info
            res = None
            if self._play_worker is not None and self._play_worker.eligible(tools):
                t0 = self.clock()
                if use_default:
                    res = self._play_worker.resolve(tools, video_id, fast=False, client="default")
                else:
                    res = self._play_worker.resolve(tools, video_id, fast=not need_title, client="tv")
                if res is not None:
                    code, info = res
                    self._note_status(code, info)
                    if code == 200:
                        tag = " (default)" if use_default else ""
                        self.log(f"解析了 {video_id}{tag} ({self.clock() - t0:.1f}s)")
            if res is None:
                code, info = self._ytdlp_json(info_args(tools, video_id))
        finally:
            self._play.release()
        if code == 200:
            info = self._remember(video_id, info)
        return code, info

    def _warm_prefetch_info(self, tools: Tools, video_id: str) -> tuple[int, dict | str]:
        with self._gate:
            if self._waiting or not self._prefetch_lock.acquire(blocking=False):
                return 503, "busy"
            ev = threading.Event()
            self._prefetch_id = video_id
            self._prefetch_ev = ev
        res = None
        t0 = self.clock()
        try:
            info = self._cached(video_id)
            if info is not None:
                return 200, info
            res = self._prefetch_worker.resolve(tools, video_id, fast=True)
            if res is not None and res[0] == 200:
                data = self._remember(video_id, res[1])
                self._record("ok", (data.get("_version") or {}).get("version", ""))
                self.log(f"预取了 {video_id} ({self.clock() - t0:.1f}s)")
                return 200, data
        finally:
            with self._gate:
                self._prefetch_id = None
                self._prefetch_ev = None
            ev.set()
            self._prefetch_lock.release()
        if res is not None:
            return res
        return self._prefetch_info(tools, video_id)

    def _prefetch_info(self, tools: Tools, video_id: str) -> tuple[int, dict | str]:
        job = _Prefetch(video_id)
        with self._gate:
            if self._waiting or not self._play.acquire(blocking=False):
                return 503, "busy"
            self._prefetch = job
        try:
            info = self._cached(video_id)
            if info is not None:
                return 200, info
            try:
                proc = self.start(info_args(tools, video_id))
            except OSError as error:
                return 502, f"yt-dlp: {error}"
            with self._gate:
                job.proc = proc
                if self._waiting:
                    job.preempted = True       # 刚起进程就有真正的请求在等：让路
            if job.preempted:
                proc.kill()
            try:
                out, err = proc.communicate(timeout=RUN_TIMEOUT_S)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.communicate()
                return 504, "yt-dlp timed out"
            if job.preempted:
                return 503, "busy"
            code, data = self._parse(proc.returncode, out, err)
        finally:
            with self._gate:
                self._prefetch = None
            self._play.release()
        if code == 200:
            data = self._remember(video_id, data)
            self.log(f"预取了 {video_id}")
        return code, data

    def search(self, query: str, n: int, kind: str = "video", full: bool = False) -> tuple[int, dict | str]:
        """缓存里存完整的回答（full），不要 full 时去掉多出来的几项。"""
        key = (kind, query.lower(), n)
        with self._info_lock:
            cached = self._searches.get(key)
            if cached and self.clock() - cached[0] < SEARCH_CACHE_S:
                return 200, cached[1] if full else _plain(cached[1])
        tools = self.current_tools()
        if tools is None:
            return 503, "tools missing"
        # 和列表、推荐一道（一次一个）；只是不像它们那样一直排队：语音那头只等几秒（cstone 上预取给它让路）。
        if not self._take(timeout=SEARCH_WAIT_S, lane=self._ytdlp):
            return 503, "busy"
        try:
            code, data = self._ytdlp_json(search_args(tools, query, n, kind))
        finally:
            self._ytdlp.release()
        if code != 200:
            return code, data
        listing = data if isinstance(data, dict) else {}
        summary = (channel_summary(listing, n) if kind == "channel"
                   else playlist_search_summary(listing, n) if kind == "playlist"
                   else search_summary(listing, n, full=True))
        now = self.clock()
        with self._info_lock:
            self._searches = {k: v for k, v in self._searches.items() if now - v[0] < SEARCH_CACHE_S}
            self._searches[key] = (now, summary)
        return 200, summary if full else _plain(summary)

    def live(self, query: str = "", n: int = 18) -> tuple[int, dict | str]:
        """搜索 YouTube 正在直播（sp=EgJAAQ==）；默认搜新闻/音乐/综合直播，缓存 90 秒。"""
        q = " ".join(str(query or "").split())[:60] or "live 直播 news music"
        count = max(1, min(24, int(n or 18)))
        key = ("live", q.lower(), count)
        with self._info_lock:
            cached = self._searches.get(key)
            if cached and self.clock() - cached[0] < 90.0:
                return 200, cached[1]
        tools = self.current_tools()
        if tools is None:
            return 503, "tools missing"
        if not self._take(timeout=SEARCH_WAIT_S, lane=self._ytdlp):
            return 503, "busy"
        try:
            url = (f"https://www.youtube.com/results?search_query={urllib.parse.quote_plus(q)}"
                   "&sp=EgJAAQ%253D%253D")
            args = _base(tools) + ["--flat-playlist", "-J", "--playlist-end", str(count), "--", url]
            code, data = self._ytdlp_json(args)
        finally:
            self._ytdlp.release()
        if code != 200:
            return code, data
        listing = data if isinstance(data, dict) else {}
        items = []
        seen: set[str] = set()
        for e in listing.get("entries") or []:
            if not isinstance(e, dict):
                continue
            vid = str(e.get("id") or "")
            if not _ID.match(vid) or vid in seen:
                continue
            if e.get("live_status") not in ("is_live", None, ""):
                continue
            seen.add(vid)
            items.append({
                "id": vid,
                "title": " ".join(str(e.get("title") or vid).split())[:100],
                "channel": " ".join(str(e.get("channel") or e.get("uploader") or "").split())[:60],
                "viewers": int(e.get("concurrent_view_count") or e.get("view_count") or 0),
            })
        result = {"items": items}
        now = self.clock()
        with self._info_lock:
            self._searches[key] = (now, result)
        return 200, result

    def subscriptions(self) -> tuple[int, dict | str]:
        """cookies 那个账号订阅的频道。没有 cookies、没登录时 401 login；先 feed/channels，没读出频道再
        feed/subscriptions。不缓存（中转缓存 10 分钟）。"""
        tools = self.current_tools()
        if tools is None:
            return 503, "tools missing"
        if not tools.cookies:
            return 401, "login: no cookies"
        for feed in SUBSCRIPTION_FEEDS:
            code, data = self.ytdlp_json(subscriptions_args(tools, feed))
            if code != 200:
                if any(hint in str(data) for hint in LOGIN_HINTS):
                    self._record("login")
                    return 401, "login"
                return code, data
            summary = subscriptions_summary(data if isinstance(data, dict) else {})
            if summary["channels"]:
                return 200, dict(summary, source=feed.rsplit("/", 1)[-1])
        return 200, {"channels": [], "source": ""}

    def feed(self, kind: str, n: int, start: int = 1) -> tuple[int, dict | str]:
        """推荐、观看记录、订阅的新视频（feed_args）。观看记录和订阅没有 cookies 时 401 login；YouTube 说没登录时
        也是 401 login。不缓存（中转按用户缓存）。"""
        tools = self.current_tools()
        if tools is None:
            return 503, "tools missing"
        if kind != "rec" and not tools.cookies:
            return 401, "login: no cookies"
        code, data = self.ytdlp_json(feed_args(tools, kind, n, start))
        if code != 200:
            if any(hint in str(data) for hint in LOGIN_HINTS):
                self._record("login")
                return 401, "login"
            return code, data
        return 200, feed_summary(data if isinstance(data, dict) else {}, n)

    def web_tools(self, url: str) -> tuple[Tools | None, list[str], bool]:
        """(工具, yt-dlp 的参数, 走不走 YouTube 的代理)：这个站自己的 cookies，直连或 YouTube 的代理。"""
        tools = self.current_tools()
        if tools is None:
            return None, [], False
        cookies, proxied = web_settings(self.web_dir, web_site(url))
        proxy = tools.proxy if proxied else ""
        return tools, web_args(tools, url, cookies, proxy), proxied and bool(tools.proxy)

    def web_info(self, url: str, fresh: bool = False) -> tuple[int, dict]:
        """解析一个网站的网址：视频（缓存，和 YouTube 的共用、键是 web:<网址>）或列表（不缓存）。
        失败是 (HTTP 码, {"error", "kind"})；不改 YouTube 的健康状态，日志里不写网址。"""
        key = "web:" + url
        if fresh:
            with self._info_lock:
                self._info.pop(key, None)
        info = self._cached(key)
        if info is not None:
            return 200, info
        tools, args, _ = self.web_tools(url)
        if tools is None:
            return 503, {"error": "tools missing", "kind": "missing"}
        self._take(key)
        try:
            info = self._cached(key)
            if info is not None:
                return 200, info
            try:
                code, out, err = self.run(args)
            except subprocess.TimeoutExpired:
                return 504, {"error": "yt-dlp timed out", "kind": "slow"}
        finally:
            self._play.release()
        site = web_site(url)
        if code != 0:
            last = hide_urls(((err or "").strip().splitlines()[-1:] or [""])[0])[:200]
            status, kind = web_error(err)
            self.log(f"网站 {site} 解析失败（{kind}）：{last}")
            return status, {"error": last, "kind": kind}
        try:
            data = json.loads(out)
        except ValueError:
            return 502, {"error": "yt-dlp output is not JSON", "kind": "error"}
        if not isinstance(data, dict):
            return 502, {"error": "yt-dlp output is not an object", "kind": "error"}
        if web_is_list(data):
            return 200, data
        return 200, self._remember(key, data, slim=web_slim)

    def key_ok(self, given: str | None) -> bool:
        return bool(given) and hmac.compare_digest(given.encode(), self.key.encode())

    def ytdlp_json(self, args: list[str]) -> tuple[int, dict | str]:
        self._take(lane=self._ytdlp)
        try:
            return self._ytdlp_json(args)
        finally:
            self._ytdlp.release()

    def _ytdlp_json(self, args: list[str]) -> tuple[int, dict | str]:
        try:
            code, out, err = self.run(args)
        except subprocess.TimeoutExpired:
            return 504, "yt-dlp timed out"
        return self._parse(code, out, err)

    def _parse(self, code: int, out: str, err: str) -> tuple[int, dict | str]:
        if code != 0:
            last = (err or "").strip().splitlines()[-1:] or [""]
            last = [hide_password(last[0])]
            self.log(f"yt-dlp 失败：{last[0][:200]}")
            self.last_error = last[0][:200]
            status = error_status(err)
            # 404 是这个视频本身的问题（删了、私享）：YouTube 正常回答了，cookies 没问题。
            self._record({503: "login", 404: "ok"}.get(status, "error"), broken=status != 404 and looks_broken(err))
            return status, last[0][:200]
        try:
            data = json.loads(out)
        except ValueError:
            self._record("error")
            return 502, "yt-dlp output is not JSON"
        version = (data.get("_version") or {}).get("version", "") if isinstance(data, dict) else ""
        self._record("ok", version)
        return 200, data


def _handler(node: Node):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def _send(self, code: int, body: bytes, kind: str = "application/json") -> None:
            self.send_response(code)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            # 一问一答，不保持连接：调用方每次都新建连接。
            self.send_header("Connection", "close")
            self.close_connection = True
            self.end_headers()
            self.wfile.write(body)

        def _json(self, code: int, data) -> None:
            if not isinstance(data, dict):
                data = {"error": str(data)}
            self._send(code, json.dumps(data, ensure_ascii=False).encode())

        def do_GET(self):
            if not node.key_ok(self.headers.get("X-Key")):
                self._send(404, b"Not Found", "text/plain")
                return
            parts = urllib.parse.urlsplit(self.path)
            query = {k: v[0] for k, v in urllib.parse.parse_qs(parts.query).items()}
            if parts.path == "/yt/health":
                health = dict(node.health)
                if node.tools_dir is not None:
                    health["tools"] = read_components(node.tools_dir) is not None
                    # yt-dlp --version 要几秒（还没量过时 null）。
                    health["startup"] = node.startup_seconds()
                    # 正在起播、解析：中转的自动更新（ytupdate.py）等它空下来再换 yt-dlp。
                    health["busy"] = node.busy()
                self._json(200, health)
                return
            if parts.path == "/yt/check":
                self._json(200, node.check_now())
                return
            if parts.path == "/yt/subscriptions":
                code, data = node.subscriptions()
                self._json(code, data)
                return
            if parts.path == "/yt/feed":
                kind, n, start = query.get("kind", ""), query.get("n", "20"), query.get("start", "1")
                if kind not in FEEDS or not n.isdigit() or not 1 <= int(n) <= FEED_MAX \
                        or not start.isdigit() or not 1 <= int(start) <= FEED_START_MAX:
                    self._json(400, "bad feed")
                    return
                code, data = node.feed(kind, int(n), int(start))
                self._json(code, data)
                return
            if parts.path.startswith("/web/"):
                self._web(parts.path, query)
                return
            tools = node.current_tools()
            if parts.path in ("/yt/list", "/yt/playlist") and tools is None:
                self._json(503, "tools missing")
                return
            if parts.path == "/yt/list":
                channel = query.get("channel", "")
                if not valid_channel(channel):
                    self._json(400, "bad channel")
                    return
                code, data = node.ytdlp_json(list_args(tools, channel))
                self._json(code, listing_summary(data) if code == 200 else data)
            elif parts.path == "/yt/playlist":
                playlist = query.get("list", "")
                if not _PLAYLIST.match(playlist):
                    self._json(400, "bad playlist")
                    return
                code, data = node.ytdlp_json(playlist_args(tools, playlist))
                self._json(code, playlist_summary(data) if code == 200 else data)
            elif parts.path == "/yt/formats":
                video_id = query.get("id", "")
                if not _ID.match(video_id):
                    self._json(400, "bad id")
                    return
                code, data = node.video_info(video_id, prefetch=query.get("prefetch") == "1",
                                             fresh=query.get("fresh") == "1", need_title=False)
                self._json(code, formats_summary(data) if code == 200 else data)
            elif parts.path == "/yt/info":
                video_id = query.get("id", "")
                if not _ID.match(video_id):
                    self._json(400, "bad id")
                    return
                code, data = node.video_info(video_id, need_title=True)
                self._json(code, info_summary(data) if code == 200 else data)
            elif parts.path == "/yt/search":
                text, n = clean_query(query.get("q", "")), query.get("n", "10")
                kind = query.get("kind", "video")
                if text is None or not n.isdigit() or not 1 <= int(n) <= SEARCH_MAX \
                        or kind not in SEARCH_KINDS:
                    self._json(400, "bad query")
                    return
                code, data = node.search(text, int(n), kind, full=query.get("full") == "1")
                self._json(code, data)
            elif parts.path == "/yt/live":
                n_raw = query.get("n", "18")
                n = int(n_raw) if n_raw.isdigit() else 18
                code, data = node.live(query.get("q", ""), n)
                self._json(code, data)
            elif parts.path == "/yt/stream":
                self._stream(query)
            else:
                self._send(404, b"Not Found", "text/plain")

        def _web(self, path: str, query: dict) -> None:
            url = query.get("url", "")
            if node.web_dir is None or path not in ("/web/info", "/web/formats", "/web/stream"):
                self._send(404, b"Not Found", "text/plain")
                return
            if not web_url_ok(url):
                self._json(400, {"error": "bad url", "kind": "unsupported"})
                return
            if path == "/web/stream":
                self._web_stream(url, query.get("ss", "0"))
                return
            code, data = node.web_info(url, fresh=path == "/web/formats" and query.get("fresh") == "1")
            if code != 200:
                self._json(code, data)
            elif path == "/web/info":
                self._json(200, web_summary(data, url))
            elif web_is_list(data):
                self._json(400, {"error": "this is a list", "kind": "unsupported"})
            else:
                self._json(200, web_formats_summary(data))

        def _web_stream(self, url: str, ss: str) -> None:
            if not ss.isdigit():
                self._json(400, {"error": "bad offset", "kind": "error"})
                return
            if not node.streams.acquire(blocking=False):
                self._json(503, {"error": "busy", "kind": "busy"})
                return
            try:
                code, info = node.web_info(url)
                if code != 200:
                    self._json(code, info)
                    return
                inputs = stream_inputs(info) if not web_is_list(info) else []
                if not inputs:
                    self._json(404, {"error": "no playable format", "kind": "gone"})
                    return
                _, _, proxied = node.web_tools(url)
                env = node.ffmpeg_env if proxied else direct_env(os.environ)
                args = ffmpeg_args(node.tools, inputs, int(ss), copy=node.remux and copyable(info))
                proc = node.popen(args, env=env)
                site = web_site(url)
                node.log(f"开始 网站 {site} 从 {ss} 秒")
                self._pipe(proc, f"网站 {site}")
            finally:
                node.streams.release()

        def _pipe(self, proc, name: str) -> None:
            self.send_response(200)
            self.send_header("Content-Type", "video/mp2t")
            self.send_header("Transfer-Encoding", "chunked")
            self.send_header("Connection", "close")
            self.end_headers()
            outcome = "client_gone"
            try:
                while chunk := proc.stdout.read1(CHUNK_BYTES):
                    self.wfile.write(b"%x\r\n" % len(chunk) + chunk + b"\r\n")
                if proc.wait() == 0:
                    self.wfile.write(b"0\r\n\r\n")
                    outcome = "ended"
                else:
                    outcome = "failed"
            except OSError:
                pass
            finally:
                proc.kill()
                proc.wait()
                self.close_connection = True
            node.log(f"结束 {name} {outcome}")

        def _stream(self, query: dict) -> None:
            video_id, ss = query.get("id", ""), query.get("ss", "0")
            if not _ID.match(video_id) or not ss.isdigit():
                self._json(400, "bad id or offset")
                return
            if not node.streams.acquire(blocking=False):
                self._json(503, "busy")
                return
            try:
                code, info = node.video_info(video_id, need_title=False)
                if code != 200:
                    self._json(code, info)
                    return
                inputs = stream_inputs(info)
                if not inputs:
                    self._json(404, "no playable format")
                    return
                args = ffmpeg_args(node.tools, inputs, int(ss), copy=node.remux and copyable(info))
                proc = node.popen(args) if node.ffmpeg_env is None else node.popen(args, env=node.ffmpeg_env)
                node.log(f"开始 {video_id} 从 {ss} 秒")
                self.send_response(200)
                self.send_header("Content-Type", "video/mp2t")
                self.send_header("Transfer-Encoding", "chunked")
                self.send_header("Connection", "close")
                self.end_headers()
                outcome = "client_gone"
                try:
                    while chunk := proc.stdout.read1(CHUNK_BYTES):
                        self.wfile.write(b"%x\r\n" % len(chunk) + chunk + b"\r\n")
                    if proc.wait() == 0:
                        self.wfile.write(b"0\r\n\r\n")
                        outcome = "ended"
                    else:
                        outcome = "failed"
                except OSError:
                    pass
                finally:
                    proc.kill()
                    proc.wait()
                    self.close_connection = True
                node.log(f"结束 {video_id} {outcome}")
            finally:
                node.streams.release()

        def log_message(self, *_args):
            pass

    return Handler


def make_server(node: Node, bind: str, port: int, context: ssl.SSLContext | None):
    server = ThreadingHTTPServer((bind, port), _handler(node))
    server.daemon_threads = True
    if context is not None:
        server.socket = context.wrap_socket(server.socket, server_side=True)
    return server


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="ytnode.py")
    parser.add_argument("--port", type=int, default=47443)
    parser.add_argument("--bind", default="0.0.0.0")
    parser.add_argument("--cert")
    parser.add_argument("--tls-key")
    parser.add_argument("--key-file", required=True)
    parser.add_argument("--ytdlp", default="/opt/yt-relay/yt-dlp")
    parser.add_argument("--deno", default="/opt/yt-relay/deno")
    parser.add_argument("--ffmpeg", default="/usr/bin/ffmpeg")
    parser.add_argument("--cookies", default="/var/lib/yt-relay/cookies.txt")
    # 本机模式（家庭服务器、电脑客户端的子进程），见模块说明。
    parser.add_argument("--plain", action="store_true", help="明文 HTTP，只许听 127.0.0.1（本机模式）")
    parser.add_argument("--tools-dir", help="本机模式：yt-dlp、deno 按这里的 components.json 现找")
    parser.add_argument("--proxy", default=None, help="代理（不给时看环境变量 TV_YT_PROXY）")
    parser.add_argument("--remux", action="store_true", help="H.264 + AAC 时只换封装")
    parser.add_argument("--no-check", action="store_true", help="不做后台检查")
    parser.add_argument("--web-dir", help="本机模式：其他网站（/web/*）的 cookies 和代理设置所在的目录")
    args = parser.parse_args(argv)
    if args.plain and args.bind != "127.0.0.1":
        print("--plain 只能听 127.0.0.1", file=sys.stderr)
        return 2
    if not args.plain and not (args.cert and args.tls_key):
        print("要 --cert 和 --tls-key（或本机模式的 --plain）", file=sys.stderr)
        return 2
    with open(args.key_file, encoding="utf-8") as handle:
        key = handle.read().strip()
    if len(key) < 16:
        print("密钥太短（至少 16 个字符）", file=sys.stderr)
        return 2
    proxy_url = (args.proxy if args.proxy is not None else os.environ.get(PROXY_ENV, "")).strip()
    proxy = None
    if proxy_url:
        try:
            proxy = parse_proxy(proxy_url)
        except ValueError as error:
            print(f"代理设置不对：{error}", file=sys.stderr)
            return 2

    def log(message: str) -> None:
        print(message, flush=True)

    if args.tools_dir:
        # 本机模式：cookies 每次调用时看在不在（设置页导入、删除都不用重启）。
        cookies = args.cookies
    else:
        cookies = args.cookies if os.path.isfile(args.cookies) else ""
        if not cookies:
            print("警告：没有 cookies 文件，YouTube 很可能要求登录", flush=True)
    context = None
    if not args.plain:
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        context.load_cert_chain(args.cert, args.tls_key)
    ffmpeg_env = None
    if proxy is not None:
        media_proxy = proxy_url
        if proxy.scheme != "http":
            media_proxy = ConnectShim(proxy, log=log).start().url
        ffmpeg_env = ffmpeg_proxy_env(os.environ, media_proxy)
    node = Node(Tools(args.ytdlp, args.deno, args.ffmpeg, cookies, proxy_url), key, log=log,
                tools_dir=args.tools_dir, remux=args.remux, ffmpeg_env=ffmpeg_env,
                measure=bool(args.tools_dir), web_dir=args.web_dir if args.tools_dir else None)
    server = make_server(node, args.bind, args.port, context)
    if args.tools_dir:
        node.current_tools()    # 组件已装好时，在后台先量一次 yt-dlp 的启动时间

    def checks():
        while True:
            node.check()
            time.sleep(CHECK_EVERY_S)

    if not args.no_check:
        threading.Thread(target=checks, daemon=True).start()
    where = "本机模式" if args.plain else "端口"
    print(f"YouTube 节点已启动：{where} {args.bind}:{server.server_address[1]}"
          f"{'，经代理（' + proxy.scheme + '）' if proxy else ''}", flush=True)
    server.serve_forever()
    return 0


if __name__ == "__main__":
    sys.exit(main())
