"""中转的两个 HTTP 服务：给电视服务的播放流，和给手机的管理网页。

两者都只监听 127.0.0.1，且分开端口：播放流（/ch/<id>）只给本机的电视服务用，不需要密钥；
管理网页经 nginx 的 /TV/cast/ 转进来，每个请求都要带密钥，密钥不对一律 404，
外面看不出这里有服务。nginx 只转发到管理端口，所以从外网到不了播放流。

多用户（给了 accounts，见 server/tenancy 和 tenants.py）时：每个请求先认出调用者（管理员、
用户、某台设备的访客），只能看到、遥控自己的设备；订阅和进度按用户存，投屏位按设备存；
播放流地址带设备 id（/ch/<设备>/<台>），每台设备一套文件（devices/<设备>/）。
"""

from __future__ import annotations

import gzip
import hashlib
import hmac
import http.cookies
import json
import os
import re
import secrets
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .. import channel_groups, edition, listen as listen_audio, now_playing
from ..selfhost import backup as selfhost_backup
from ..tenancy import db as tenancy_db, files as tenancy_files
from ..tenancy.claimguard import ClaimGuard
from ..tenancy.lanauth import LanAuth, is_lan_ip
from ..tenancy.phonelinks import PhoneLinks
from ..tenancy.signup import SignUp
from ..tenancy.tickets import Limited, LoginTickets
from . import admin, bilisearch, console, epg, events, home, setup, stream, table, voice, voicecmds, \
    vod, watch as watch_pc, wifi as wifi_api, youtube as youtube_links
from . import accountfeeds, bilidash, bilifav, bililogin, bilivod, bookmarks, cnplat, collections, dlna, favorites, follows, kids as kids_mod, pansou, playlists, settingsbackup, static, subsearch, updates, vault as vault_mod, wallpaper, watchcal, watchrules, watchstats, websites, \
    ytsearch, ytsettings, ytvod
from . import libbrowse
from . import libinsights
from . import library as library_api
from . import libdouban
from . import localdrop
from . import localsearch
from . import detail
from . import health
from . import pcremote
from . import platlive
from . import subtools
from .resp_cache import ResponseCache
from .clipper import ClipManager
from .companion import CompanionStore
from .dvr import DvrManager
from .kids import KidsStore
from .kiosk import KioskStore
from .libtags import LibTagsStore
from .reminders import ReminderStore
from .vault import VaultError, VaultStore
from .watchparty import WatchPartyHub
from .webhooks import WebhookStore
from .bilibili import EPISODE_MEMBER_HINT, PC_QUALITY, PC_QUALITY_VIP, REFERER as BILIBILI_REFERER, \
    UA as BILIBILI_UA, BilibiliError, MemberOnly, SourceError, parse_series_link, pgc_refusal
from .state import KINDS, RESUME_BACK_S, SESSION_S, CastSlot, State, Video, is_fav
from .tenants import LEGACY, Caller, DeviceStore, NotFound, NullStore, UserStore

# 一次请求里最多跳过几个放不了的视频，之后返回 503，让电视服务稍后再来。
MAX_SKIPS = 3
# 同一视频连续几次刚起播就失败（例如地址过期、被拒），就当作放不了。
MAX_QUICK_FAILURES = 3
QUICK_FAILURE_S = 5.0
MAX_BODY_BYTES = 4096
# 电脑上放片库的片子重起一路时页面说的原因（console.js 的 seekRestart、lostAttempt 的 why）→ 日志里的话。
RESTART_WHY = {"seek": "跳转", "gap": "中转那边没有要的那一段了，重起", "stale": "暂停太久，重起", "retry": "点了重试",
               "start": "从头放", "reconnect": "这一路断了，重连"}
# 片库的播放诊断（library_playdiag）：一次至多看这么多条、记这么多行日志。
PLAYDIAG_MAX = 20
PLAYDIAG_LOG = 5
# 看门狗出手的几种（console.js 的 STUCK.LADDER）：日志里怎么说。
STUCK_HOW = {"nudge": "往前推了 {step:g} 秒", "relayout": "重排了一下画面（跟缩小一样）", "jump": "往前跳了 {step:g} 秒"}
_CHANNEL = re.compile(r"^/ch/(up\d\d|sr\d\d|fv\d\d|cast)$")
# 多用户：/ch/<设备 id>/<台>
_DEVICE_CHANNEL = re.compile(r"^/ch/([0-9a-f]{12}|legacy-[a-z0-9]{1,20})/(up\d\d|sr\d\d|fv\d\d|cast)$")
# 电视服务问「这一路流放的是什么」（标题、第几集）：播放流地址把 /ch/ 换成 /info/。
_INFO = re.compile(r"^/info/(up\d\d|sr\d\d|fv\d\d|cast)$")
_DEVICE_INFO = re.compile(r"^/info/([0-9a-f]{12}|legacy-[a-z0-9]{1,20})/(up\d\d|sr\d\d|fv\d\d|cast)$")
_CREATOR = re.compile(r"^/api/(?:creators|series)/(up\d\d|sr\d\d|fv\d\d)$")
_EPISODES = re.compile(r"^/api/series/(sr\d\d|fv\d\d)/episodes$")
_EPISODE_PLAY = re.compile(r"^/api/series/(sr\d\d|fv\d\d)/play$")
# 剧集、UP 主的资料页（detail.py）：/api/detail/series/<台 id>、/api/detail/up/<台 id 或关注的键>。
_DETAIL = re.compile(r"^/api/detail/(series|up)/([0-9A-Za-z:_-]{1,40})$")
_HISTORY = re.compile(r"^/api/history/(bilibili|youtube)/([A-Za-z0-9_-]{1,32})$")
_CODE = re.compile(r"^/r/([A-Za-z2-7]{20})$")
# 多用户：扫设备遥控码、绑定码、邀请链接的落地页（同一个页面，按路径分辨）。
_JOIN = re.compile(r"^/(?:r|b|i)/([A-Za-z2-7]{20})$")
_INVITE_INFO = re.compile(r"^/api/invite/([A-Za-z2-7]{20})$")
_BIND_INFO = re.compile(r"^/api/bind/([A-Za-z2-7]{20})$")
# 自建（--selfhost）的绑定码是 6 位数字（server/tenancy/db.py 的 new_short_claim）：只在自建时认这两条。
_JOIN_SHORT = re.compile(r"^/b/([0-9]{6})$")
_BIND_INFO_SHORT = re.compile(r"^/api/bind/([0-9]{6})$")
_DEVICE_API = re.compile(r"^/api/devices/([0-9a-f]{12}|legacy-[a-z0-9]{1,20})(?:/(unbind|repair))?$")
# 电脑版（媒体中心界面）的台标：只报台 id，地址只来自频道表的 meta 和节目单里对上的台（logos.py）。
_LOGO = re.compile(r"^/api/art/logo/([A-Za-z0-9_-]{1,15})$")
# 直播台的真画面封面（linecheck.py 在后台检测线路时取的一帧）：只报台 id，只读数据目录的 covers/live/。
_LIVE_COVER = re.compile(r"^/api/art/live/([A-Za-z0-9_-]{1,15})$")
_DAILY_BACKUP_NAME = re.compile(r"^settings-\d{8}\.zip$")


def _admin_backup_dir(relay) -> Path | None:
    if relay.selfhost is None:
        return None
    data = getattr(relay, "selfhost_data", None)
    if data:
        return Path(data)
    if relay.accounts is not None and getattr(relay.accounts, "path", None):
        return Path(relay.accounts.path).parent
    if relay.state is not None and getattr(relay.state, "path", None):
        return Path(relay.state.path).parent
    return None
# 只作用在一台设备上的遥控接口。多用户时，带密钥（X-Key）并点名设备的这些请求——电视服务替
# 说话的那台设备发的语音命令——按那台设备的访客处理：只能动那一台，按设备主人的剧和进度来，
# 碰不到账号数据（例外：语音搜到的、或正在投屏的 UP 主可以订阅到主人名下，用户决定的；设备上确认过的
# 语音删台，见 voice.py、voicecmds.py）。
_DEVICE_SCOPED = frozenset({"/api/switch", "/api/seek", "/api/next", "/api/previous", "/api/device",
                            "/api/audio", "/api/pet", "/api/pause", "/api/resume", "/api/voice/catalog",
                            "/api/voice/search", "/api/voice/cast", "/api/voice/creator", "/api/sleep"}
                           | set(voicecmds.PATHS))
COOKIE = "tvs"
# 中转推出的内容要经电视服务缓冲约这么久才在小智屏幕上出现（实测音频领先约 2.7 秒，加上解码起步）。
PLAYBACK_LAG_S = 4.0
# 跳转后多久内，新流还没起来也按跳转目标继续累加。
SEEK_BRIDGE_S = 15.0
# 暂停最长多久（与电视服务的 PAUSE_MAX_S 一致），之后自动继续。
PAUSE_MAX_S = 30 * 60
# 最多每分钟问一次 YouTube 节点的健康状态。
YOUTUBE_HEALTH_S = 60
# CONFIG 包里除频道列表外还有会话号、遥控地址等，加台时给它们留的字节数（和电视服务截断设备列表时一样）。
CONFIG_SPARE_BYTES = channel_groups.CONFIG_SPARE_BYTES
# 剧集台的名字最多这么多个字符；手机上可以自己起名。
SERIES_NAME_MAX = 20
# 在电脑上看（直接看一个台）时的页面编号：页面自己随机生成，同一个页面换台只占一路。
_VIEWER = re.compile(r"^[A-Za-z0-9_-]{4,48}$")
# 电脑上看到的位置大约比片源转出来的晚这么多秒（播放器从倒数第三段起放，见 console.html 的 WatchPlayer）。
PC_BEHIND_S = 6.0
# 投到电脑的视频的信息（标题、时长、各集）留多久、最多留几个：换集、跳转时不再访问网站。
PC_ITEM_KEEP_S = 1800
PC_ITEMS_MAX = 64
# 播放器给的秒数（跳转的目标、报的位置）最大多少：再大就是请求不对。
PC_SECONDS_MAX = 7 * 24 * 3600
# 电脑上看 B 站视频的清晰度：720p 是点播（vod.py，原文件，秒开、拖动即跳、能倍速）；1080p 要登录 B 站，
# 走 watch.py（ffmpeg → HLS，跳到缓冲外要重连）。页面记住选的哪个，请求里带 quality。
QUALITY_CHOICES = ("720p", "1080p")
# 没有设备时顶替的「设备」：不在线，什么事件也不写。
NO_DEVICE = {"id": "", "name": "小电视", "now": None, "events": None, "channels": None, "groups": None,
             "remote": None, "owner": None, "model": "", "slot": "", "legacy": False}


def _resume_at(offset: float, outcome: str, elapsed: float) -> float:
    """要存的进度。重新打开时从「存的进度 − RESUME_BACK_S」开始。

    换台走开（client_gone）再回来，往回退一点好接上前情；片源中途断了（failed）时，电视服务
    还在同一个会话里等着接上，画面不该倒回去重放，所以把回退量加回来，正好从断的地方接。
    """
    position = offset + elapsed
    return position + RESUME_BACK_S if outcome == "failed" else position


class Prefer(str):
    """页面会放点播时它要什么：本身是 B 站的清晰度（"720p" / "1080p"，和以前的字符串一样比较）；
    dash：页面能用 MediaSource 放 H.264 + AAC 的分片 MP4（YouTube 的 DASH，ytvod.py）；yt：YouTube 要的清晰度。"""
    dash: bool = False
    yt: str = ytvod.DEFAULT_QUALITY


def _prefer(body: dict) -> str | None:
    """请求里页面会不会放点播（vod: true，新的电脑版才带；旧版只会放 HLS）、要哪个清晰度：None，或者 Prefer
    （"720p" 或 "1080p"，再带着 dash、yt：新的电脑版带 dash: true 和 ytq）。"""
    if not isinstance(body, dict) or body.get("vod") is not True:
        return None
    prefer = Prefer("1080p" if body.get("quality") == "1080p" else "720p")
    prefer.dash = body.get("dash") is True
    prefer.yt = body.get("ytq") if body.get("ytq") in ytvod.QUALITIES else ytvod.DEFAULT_QUALITY
    return prefer


def _seconds(value):
    """播放器给的秒数：None（没给）、非负的 float，或者 False（格式不对）。"""
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value != value \
            or not 0 <= value <= PC_SECONDS_MAX:
        return False
    return float(value)


def _clamp(position: float, duration: float) -> float:
    """跳转的目标：不早于 0，知道时长时不晚于结尾前 3 秒（再往后就是放完了）。"""
    position = max(0.0, float(position))
    return min(position, max(0.0, float(duration) - 3)) if duration else position


class _LibraryPlay:
    """片库的视频在电脑上放（library.py）：没有转发的那一路，浏览器自己按 Range 取文件；只有一个编号，
    让播放器报的进度对得上这一次（_pc_page 比 sid）。"""

    def __init__(self, sid: str):
        self.sid = sid


def _relay_channel(cid: str) -> bool:
    """中转推流的台：投屏、UP 主、剧集、收藏夹。"""
    return cid == table.CAST_ID or (cid[:2] in channel_groups.RELAY_PREFIXES and cid[2:].isdigit())


class Relay:
    """播放与管理共用的逻辑；HTTP 处理类只做解析和回写。

    遥控类的方法都带 caller（谁在调用）和可选的 device（要遥控哪一台）；不给就是单用户模式的
    LEGACY 和「自动」选的那台，和以前一样。stream 一侧的方法带 slot：单用户时是空串（所有设备
    共用一份状态，和以前一样），多用户时是设备 id。
    """

    def __init__(self, state: State | None, client, channels_out: Path | None, ffmpeg: str, key: str,
                 events_out: Path | None = None, youtube=None,
                 main_channels: Path | None = None, groups_out: Path | None = None,
                 now_playing_in: Path | None = None, remote_url_out: Path | None = None,
                 public_url: str = "",
                 device_name: str = "小智", extra_devices=(),
                 log=print, clock=time.time, monotonic=time.monotonic,
                 starter=stream.start, pumper=stream.pump,
                 accounts=None, devices_dir: Path | None = None, listen_secret: bytes | None = None,
                 selfhost: "setup.SelfHost | None" = None):
        self.state = state
        # 自建模式（server/selfhost，中转带 --selfhost）：第一个管理员、明文 HTTP 的 cookie 等，见 setup.py。
        self.selfhost = selfhost
        # 多用户：账号库（server/tenancy/accounts.py）和每台设备的文件目录。
        self.accounts = accounts
        self.devices_dir = Path(devices_dir) if devices_dir is not None else None
        # 电脑扫码登录的票据（阶段 2，console.py）。
        self.login_tickets = LoginTickets(accounts) if accounts is not None else None
        # 反方向：电脑版给手机的一次性登录链接（server/tenancy/phonelinks.py）。
        self.phone_links = PhoneLinks(accounts) if accounts is not None else None
        # 没登录的手机扫未绑定设备的绑定码：建账号并绑定（server/tenancy/signup.py）。
        self.signup = SignUp(accounts) if accounts is not None else None
        # 自建的绑定码只有 6 位数字：收绑定码的接口先过错码限流（server/tenancy/claimguard.py）。云端没有。
        self.claim_guard = (ClaimGuard(accounts, log=lambda message: self.log(message))
                            if accounts is not None and selfhost is not None else None)
        # 局域网一键重连队列（server/tenancy/lanauth.py）：自建 / 电脑客户端上用。
        self.lan_auth = (LanAuth(accounts=accounts if accounts is not None else None,
                                 state=state if accounts is None else None, clock=clock)
                         if selfhost is not None else None)
        # 每个网站一个客户端；YouTube 只经 cstone 节点，没配置时为 None。
        self.clients = {"bilibili": client, "youtube": youtube}
        self.events_out = Path(events_out) if events_out is not None else None
        self.channels_out = Path(channels_out) if channels_out is not None else None
        self.groups_out = Path(groups_out) if groups_out else None
        self.remote_url_out = Path(remote_url_out) if remote_url_out else None
        # 单用户：遥控的设备，每台一个电视服务，各写各的「正在播放」、各读各的事件文件。
        # 第一台来自 now_playing_in / events_out，其余是 extra_devices 的 (名字, 正在播放, 事件)。
        shared = {"channels": self.channels_out, "groups": self.groups_out, "remote": self.remote_url_out,
                  "owner": None, "model": "", "slot": "", "legacy": True}
        self._legacy_devices = [dict(shared, id="d0", name=device_name,
                                     now=Path(now_playing_in) if now_playing_in else None,
                                     events=self.events_out)]
        self._legacy_devices += [dict(shared, id=f"d{n}", name=name, now=Path(now) if now else None,
                                      events=Path(out) if out else None)
                                 for n, (name, now, out) in enumerate(extra_devices, start=1)]
        # 手机选定遥控哪一台，按调用者分别记；没有记录（None）是自动（跟着最近换过台的在线设备）。
        self._targets: dict[tuple, str | None] = {}
        self.ffmpeg = ffmpeg
        self.key = key
        # 「用手机听」的令牌密钥（server/listen.py）：默认由中转密钥派生，电视服务从同一个文件派生出同一个。
        self.listen_secret = listen_secret if listen_secret is not None else listen_audio.derive_secret(key)
        self.log = log
        self.clock = clock
        self.monotonic = monotonic
        # 在电脑上看（watch.py）：只在自建 / 电脑客户端开；云端的小主机上行带宽不够，没有这个功能。
        self.watch = (watch_pc.WatchService(ffmpeg, watch_pc.derive_secret(key), log=lambda m: self.log(m))
                      if selfhost is not None and accounts is not None else None)
        if self.watch is not None:
            # 直播台的备用线路和上次好用的线路记在全局频道表旁边的 meta 里（server/routes.py）。
            self.watch.routes_path = lambda: self.main_channels
        self.pc_remote = (pcremote.PcRemoteBridge(clock=clock)
                          if selfhost is not None and accounts is not None else None)
        # 点播（vod.py）：B 站的视频在电脑上直接放原文件（浏览器的 <video>，中转按 Range 转发），名额和 watch 一起算。
        self.vod = (vod.VodService(vod.derive_secret(key), watch=self.watch, log=lambda m: self.log(m))
                    if self.watch is not None else None)
        # YouTube 的点播（ytvod.py）：取地址的缓存、预取、经 YouTube 代理的上游；只在本机模式用（_yt_vod_on）。
        self.ytvod = (ytvod.YtVod(lambda: self.clients.get("youtube"), proxy=lambda: self.youtube_proxy(),
                                  log=lambda m: self.log(m))
                      if self.vod is not None else None)
        # 很长的 B 站视频在电脑上按 DASH 放（bilidash.py）：索引缓存和到 B 站视频主机的连接（复用）。
        self.bilidash = bilidash.BiliDash(log=lambda m: self.log(m)) if self.vod is not None else None
        # B 站点播起播提速（bilivod.py）：预取到的地址、每个视频走 MP4 还是 DASH 的记忆；鼠标停在卡片上时预取。
        self.biliplays = bilivod.Plays(log=lambda m: self.log(m)) if self.vod is not None else None
        self.bili_prefetcher = (ytvod.Prefetcher(self._bili_prefetch_one, self.biliplays.busy, log=lambda m: self.log(m),
                                                 per_minute=bilivod.PREFETCH_PER_MINUTE,
                                                 queue_max=bilivod.PREFETCH_QUEUE, accept=bilivod.ID.match,
                                                 name="B 站")
                                if self.biliplays is not None else None)
        # 电脑上直接看 UP 主、剧集、投屏视频时各自的进度（和小电视的分开）：键是 (用户, 台) 或
        # (用户, "v:<网站>:<id>")，值是 {"bvid", "offset"（这一路从第几秒起）, "stream"（那一路，估计看到了哪里）,
        # 和存进度用的 title、name、duration、index、total、site}。存进数据目录的 pc-progress.json（home.PcProgress），
        # 「继续观看」显示它，重启后电脑上接着看也从那里起；从不改小电视的进度。
        self._pc_cursor: dict[tuple, dict] = {}
        # 每个页面（用户, 页面编号）正在直接看的那一项的键：播放器报位置（watch_progress）时找游标用。
        self._pc_pages: dict[tuple, str] = {}
        # 投到电脑的视频的信息和各集：(网站, id) → (取到的时刻, _pc_cast 的结果)，见 PC_ITEM_KEEP_S。
        self._pc_items: dict[tuple, tuple] = {}
        self.pc_progress = (home.PcProgress(Path(accounts.path).parent / "pc-progress.json", clock=clock)
                            if self.watch is not None else None)
        # 首页（home.py）按调用者缓存几秒；「播放到」以后马上作废。
        self._home_cache: dict[tuple, tuple] = {}
        self._home_lock = threading.Lock()
        # 序列化后的只读 JSON 响应 LRU 缓存（resp_cache.py）：键含用户、参数与源文件 mtime_ns。
        self.resp_cache = ResponseCache(max_entries=24)
        # 本机拖放视频临时流（localdrop.py）：仅本机 loopback + 随机令牌按 Range 播放。
        self.localdrop_store = localdrop.LocalDropStore(clock=clock)
        # 直播台的台标缓存（logos.py）：__main__ 建，存在数据目录的 logos/；没建时台标接口一律 404。
        self.logos = None
        # 直播台线路的后台自检和真画面封面（linecheck.py）：自建 / 电脑客户端由 __main__ 建，云端为 None。
        self.linecheck = None
        # 直播源订阅（subscriptions.py）：自建 / 电脑客户端由 __main__ 建，云端为 None。
        self.subscriptions = None
        # 我的片库（library.py，网盘经 WebDAV 和本机文件夹）：自建 / 电脑客户端由 __main__ 建，云端为 None。
        self.library = None
        # 每个人常看的直播台（livetally.py，直播页的「常看」分组）：由 __main__ 建。
        self.tally = None
        self.starter = starter
        self.pumper = pumper
        self._quick_failures: dict[tuple, int] = {}
        # 刷新列表要访问 B 站，同一时间只让一个请求去做。
        self._refresh_lock = threading.Lock()
        # 手机遥控：直播频道表（只读）；分组调整单用户时只由这里写 groups_out。
        self.main_channels = Path(main_channels) if main_channels else None
        self.public_url = public_url.rstrip("/")
        # 每个台最后起播的视频标题，给手机上的「正在播放」用；键是 (slot, 台)。
        self._titles: dict[tuple, str] = {}
        # YouTube 节点的健康状态，最多每分钟问一次。
        self._youtube_health: tuple[float, str] | None = None
        # 每个台正在推的那一路流：进程、视频、起点、开始时刻；跳转、下一个、暂停靠它掐断。键是 (slot, 台)。
        self._active: dict[tuple, dict] = {}
        self._active_lock = threading.Lock()
        # 手机上暂停的台，每个 slot 至多一个：台、视频、精确位置、暂停时刻。暂停期间这个台不给流。
        self._paused: dict[str, dict] = {}
        # 跳转后、新流起来之前（约 2–5 秒）：记下目标，连着点「进 30 秒」就在它上面累加。键是 (slot, 台)。
        self._bridge: dict[tuple, dict] = {}
        # 多用户：每个用户的状态、每台设备的投屏位（读一次，之后在内存里改、存回数据库）。
        self._users: dict[int, State] = {}
        self._casts: dict[str, CastSlot] = {}
        self._cache_lock = threading.RLock()
        # 电脑版「订阅」页的 B 站搜索和封面缩略图（bilisearch.py）：缓存和次数限制。
        self.bili_search = bilisearch.BiliSearch(clock=monotonic, log=lambda message: self.log(message))
        self.bili_search.youtube_proxy = self.youtube_proxy
        # 电脑版「搜索」页的 YouTube 搜索（ytsearch.py）：缓存、次数限制，同时只让一个搜索去节点。
        self.yt_search = ytsearch.YtSearch(clock=monotonic, log=lambda message: self.log(message))
        # 每个用户自己的 B 站登录（bililogin.py）：只在自建 / 电脑客户端有，存在数据目录的 secrets/bilibili/。
        self.bili_accounts = (bililogin.BiliAccounts(Path(accounts.path).parent / "secrets" / "bilibili",
                                                     log=lambda message: self.log(message))
                              if selfhost is not None and accounts is not None else None)
        # 设备文件上次写的样子（主人、遥控码），变了就重写。
        self._synced: dict[str, tuple] = {}
        # 多用户：给设备加密 Wi-Fi 修改用的 X25519 私钥（wifi.setup_key 在启动时读进来）。
        self.wifi_private: bytes | None = None
        # 节目单（epg.py）：多用户时 __main__ 用 epg.attach 建；没打开时它不上网、不占内存。
        self.guide: "epg.Guide | None" = None
        # 首页上自己账号的几排、「我的关注」的同步、B 站历史的回写（accountfeeds.py、follows.py）：
        # 只在自建 / 电脑客户端有（和 B 站登录一样），云端为 None。
        self.account_feeds = accountfeeds.attach(self)
        # 视频收藏（favorites.py：本地收藏 + B 站收藏夹对接 + YouTube 稍后再看/赞过）：只在自建 / 电脑客户端有。
        self.favorites = favorites.attach(self)
        # 自定义播放列表（playlists.py）：只在自建 / 电脑客户端有。
        self.playlists = playlists.attach(self)
        # DLNA 客厅投屏（dlna.py）：只在自建 / 电脑客户端有。
        self.dlna = dlna.attach(self)
        # 跨平台时间轴书签（bookmarks.py）：只在自建 / 电脑客户端有。
        self.bookmarks = bookmarks.attach(self)
        # 在线字幕检索（subsearch.py）：只在自建 / 电脑客户端有。
        self.subsearch = subsearch.attach(self)
        # 网盘资源搜索与影视广场（pansou.py：默认 pansou1.com，支持切换 fish2018/pansou API）：只在自建 / 电脑客户端有。
        self.pansou = pansou.attach(self)
        # 智能合集（collections.py）：只在自建 / 电脑客户端有。
        self.collections = collections.attach(self)
        # 网盘自动追更规则（watchrules.py）：只在自建 / 电脑客户端有。
        self.watchrules = watchrules.attach(self)
        # 优酷与腾讯视频（cnplat.py：统一检索/榜单 + 官方扫码登录持久化 + 原生内嵌播放）：只在自建 / 电脑客户端有。
        self.cnplat = cnplat.attach(self)
        # Combo 9（v0.4.4）：私密片库保险箱、伴侣与番茄钟、远程一起看房间。
        if selfhost is not None and accounts is not None:
            _state_dir = Path(accounts.path).parent
        elif selfhost is not None and state is not None and getattr(state, "path", None):
            _state_dir = Path(state.path).parent
        else:
            _state_dir = None
        self.vault = VaultStore(_state_dir) if (_state_dir is not None and VaultStore is not None) else None
        self.companion = CompanionStore(_state_dir, clock=clock) if _state_dir is not None else None
        self.kids = KidsStore(_state_dir, clock=clock) if _state_dir is not None else None
        self.reminders = ReminderStore(_state_dir, clock=clock) if _state_dir is not None else None
        self.libtags = LibTagsStore(_state_dir, clock=clock) if _state_dir is not None else None
        self.clipper = ClipManager(_state_dir, ffmpeg=ffmpeg, clock=clock) if _state_dir is not None else None
        self.webhooks = WebhookStore(_state_dir, clock=clock) if _state_dir is not None else None
        self._health_warn_lock = threading.Lock()
        self._health_warn_sent: dict[str, float] = {}

        def _on_dvr_done(item: dict) -> None:
            wh = self.webhooks
            if wh is None or not callable(getattr(wh, "dispatch_async", None)):
                return
            label = str((item or {}).get("title") or (item or {}).get("channel_name") or "").strip() or "直播录制"
            wh.dispatch_async("dvr_done", f"录制完成：{label}", f"录制任务「{label}」已完成")

        self.dvr = (
            DvrManager(_state_dir, ffmpeg=ffmpeg, clock=clock, on_done=_on_dvr_done)
            if _state_dir is not None
            else None
        )
        self.kiosk = KioskStore(clock=clock) if selfhost is not None else None
        self.watchparty = WatchPartyHub() if (selfhost is not None and WatchPartyHub is not None) else None
        self._on_library_new_items = self._dispatch_library_new_webhook
        if getattr(self, "library", None) is not None:
            self.library.on_new_items = self._on_library_new_items
        # 电脑版首页大图后面的壁纸（wallpaper.py，GitHub 上的 dharmx/walls，中转下载、存在数据目录的 wallpapers/）：
        # 只在自建 / 电脑客户端有，云端为 None。第一次有人要壁纸时才开始取。
        self.wallpapers = wallpaper.attach(self)

    def _dispatch_library_new_webhook(self, source_name: str, fresh: int, total: int) -> None:
        wh = getattr(self, "webhooks", None)
        if wh is None or not callable(getattr(wh, "dispatch_async", None)):
            return
        try:
            wh.dispatch_async(
                "library_new",
                f"片库新增 {fresh} 个视频",
                f"来源「{source_name}」新增 {fresh} 个视频（共 {total} 个）",
            )
        except Exception:  # noqa: BLE001
            pass

    @property
    def tenant(self) -> bool:
        return self.accounts is not None

    # ---- 设备与调用者 ----

    def _device_entry(self, row: dict) -> dict:
        files = tenancy_files.device_files(self.devices_dir, row["id"])
        return {"id": row["id"], "name": row["name"] or row["id"], "now": files.now, "events": files.events,
                "channels": files.channels, "groups": files.groups, "remote": files.remote,
                "owner": row.get("owner"), "model": row.get("model") or "", "slot": row["id"],
                "legacy": row.get("legacy_port") is not None, "fw": row.get("fw") or "",
                "remote_code": row.get("remote_code") or ""}

    @property
    def devices(self) -> list[dict]:
        if not self.tenant:
            return self._legacy_devices
        return [self._device_entry(row) for row in self.accounts.active_devices()]

    def devices_for(self, caller: Caller = LEGACY) -> list[dict]:
        """调用者能遥控的设备：单用户时是全部；访客只有那一台；用户是自己（主人或成员）的。"""
        if not self.tenant:
            return self._legacy_devices
        if caller.guest:
            return [d for d in self.devices if d["id"] == caller.device]
        mine = {row["id"] for row in self.accounts.devices_of(caller.user)} if caller.user is not None else set()
        return [d for d in self.devices if d["id"] in mine]

    def _pick(self, caller: Caller = LEGACY, device: str | None = None) -> dict:
        """要遥控的那台：点名的（不是自己的就 NotFound），否则是 target()。"""
        if device:
            chosen = self.find_device(device, caller)
            if chosen is None:
                raise NotFound(device)
            return chosen
        return self.target(caller)

    def find_device(self, key, caller: Caller = LEGACY) -> dict | None:
        """调用者点名的设备：按 id；单用户时也认名字（--device-name、--extra-device 的名字，
        电视服务的 TV_RELAY_DEVICE 用的就是它）。多用户时名字是用户起的、不唯一，只认 id。"""
        if not isinstance(key, str) or not key:
            return None
        mine = self.devices_for(caller)
        found = next((d for d in mine if d["id"] == key), None)
        if found is None and not self.tenant:
            found = next((d for d in mine if d["name"] == key), None)
        return found

    def _state_of(self, dev: dict) -> State:
        """设备主人的订阅和进度（单用户时就是那一份状态）。"""
        if not self.tenant:
            return self.state
        if dev.get("owner") is None:
            return State(store=NullStore())
        return self.user_state(dev["owner"])

    def user_state(self, user_id: int) -> State:
        with self._cache_lock:
            state = self._users.get(user_id)
            if state is None:
                state = self._users[user_id] = State(store=UserStore(self.accounts, user_id))
            return state

    def _cast_of(self, dev: dict):
        """设备的投屏位：单用户时所有设备共用 State 里那一个，和以前一样。"""
        if not self.tenant:
            return self.state
        if not dev.get("id"):
            return CastSlot(NullStore())
        with self._cache_lock:
            slot = self._casts.get(dev["id"])
            if slot is None:
                slot = self._casts[dev["id"]] = CastSlot(DeviceStore(self.accounts, dev["id"]))
            return slot

    def _account(self, caller: Caller) -> State:
        """账号级的状态（订阅、剧集、投屏历史、分组）：访客没有，NotFound。"""
        if not self.tenant:
            return self.state
        if caller.guest or caller.user is None:
            raise NotFound("account")
        return self.user_state(caller.user)

    def _stream_device(self, slot: str) -> dict | None:
        """播放流请求对应的设备。单用户时是此刻遥控的那台（只用来写事件），和以前一样。"""
        if not self.tenant:
            return self.target(LEGACY)
        return next((d for d in self.devices if d["id"] == slot), None)

    # ---- 频道表 ----

    def write_table(self) -> None:
        if self.tenant:
            self.sync_devices(force=True)
            return
        with self.state.lock:
            text = table.render(self.state.creators)
        if table.write_if_changed(self.channels_out, text):
            self.log(f"频道表已更新：{len(self.state.creators)} 个台")

    def write_device_files(self, dev: dict) -> None:
        """多用户：一台设备的频道表、分组、遥控地址，写在 devices/<id>/ 下给电视服务读。"""
        tenancy_files.ensure_dir(self.devices_dir, dev["id"])
        state = self._state_of(dev)
        with state.lock:
            text = table.render(state.creators, base=f"{table.STREAM_BASE}{dev['id']}/")
            groups = json.dumps(self._overrides(state), ensure_ascii=False, indent=1)
            count = len(state.creators)
        if table.write_if_changed(dev["channels"], text):
            self.log(f"{dev['id']} 频道表已更新：{count} 个台")
        table.write_if_changed(dev["groups"], groups)
        if self.public_url and dev.get("remote_code"):
            table.write_if_changed(dev["remote"], self.remote_url(dev) + "\n")

    def sync_devices(self, force: bool = False, owner: int | None = None) -> None:
        """多用户：新出现的设备、换了主人或遥控码的设备，重写它的文件；force 时全部重写。

        管理命令（server/tenancy/admin.py）直接改数据库，中转靠这个（每 10 秒、以及每次需要时）跟上。
        换了主人的设备，内存里的投屏位作废，免得上一个主人投的视频留给下一个。
        """
        if not self.tenant:
            return
        for dev in self.devices:
            signature = (dev["owner"], dev["remote_code"], dev["name"])
            previous = self._synced.get(dev["id"])
            if previous is not None and previous[0] != dev["owner"]:
                with self._cache_lock:
                    self._casts.pop(dev["id"], None)
            if force or previous != signature or (owner is not None and dev["owner"] == owner):
                try:
                    self.write_device_files(dev)
                    self._synced[dev["id"]] = signature
                except OSError as error:
                    self.log(f"{dev['id']} 写设备文件失败：{error}")

    def _tables_changed(self, state: State) -> None:
        """订阅或分组变了：重写用到这份状态的设备的频道表。"""
        if not self.tenant:
            self.write_table()
            return
        owner = next((uid for uid, s in self._users.items() if s is state), None)
        if owner is not None:
            self.sync_devices(owner=owner)

    # ---- 播放 ----

    def _stale(self, creator) -> bool:
        return creator is not None and \
            self.clock() - creator.fetched_at >= KINDS[creator.kind][3]

    def refresh_if_stale(self, cid: str, state: State | None = None, owner: int | None = None) -> None:
        """owner：这份状态的主人（多用户）。他用大会员登录了 B 站时，番剧的会员集也留着（bililogin.py）。"""
        state = state if state is not None else self.state
        if not self._stale(state.get(cid)):
            return
        with self._refresh_lock:
            creator = state.get(cid)
            if not self._stale(creator):
                return
            favorite = creator.kind == "series" and creator.site == "bilibili" and creator.source.startswith("fav")
            if favorite:
                # 收藏夹（P1c）：用主人自己的登录（私密收藏夹要 cookies）；没登录或失效了就先用旧列表。
                login = self.bili_login(owner)
                if login is None:
                    self.log(f"{cid} 是收藏夹，主人没有登录 B 站，先用旧列表")
                    return
            else:
                login = self._vip_login(owner) if creator.kind == "series" and creator.site == "bilibili" else None
            # 多用户：同一个 UP 主（剧）被好几个人订阅时，列表只向网站要一次（共享缓存）。
            # 大会员的剧集列表里有会员集，别人放不了：不用也不写共享缓存。
            if self.tenant and login is None:
                cached = self.accounts.cached_source(creator.site, creator.source, creator.kind)
                if cached is not None and self.clock() - cached["fetched_at"] < KINDS[creator.kind][3]:
                    state.set_videos(cid, [Video(**v) for v in cached["videos"]], cached["fetched_at"])
                    state.save()
                    return
            try:
                client = self._client(creator.site)
                if creator.kind == "series":
                    videos = (client.series(creator.source, login=login) if login is not None
                              else client.series(creator.source))[1]
                else:
                    videos = client.uploads(creator.source)
            except SourceError as error:
                # 拿不到就继续用缓存的列表。
                self.log(f"{cid} 刷新视频列表失败，用缓存：{error}")
                return
            if videos:
                now = self.clock()
                state.set_videos(cid, videos, now)
                if creator.kind == "up":
                    state.set_total(cid, self._upload_total(creator.site, creator.source))
                state.save()
                if login is None:
                    self._cache_videos(creator, videos, now)

    def _upload_total(self, site: str, source: str) -> int:
        """UP 主一共有多少个投稿：客户端最近一次取列表时网站说的（B 站有，YouTube 节点没有），不知道为 0。"""
        getter = getattr(self.clients.get(site), "upload_total", None)
        try:
            total = getter(source) if getter is not None else 0
        except (TypeError, ValueError):
            return 0
        return total if isinstance(total, int) and not isinstance(total, bool) and total > 0 else 0

    def _cache_videos(self, creator, videos, now: float) -> None:
        if self.tenant:
            self.accounts.cache_source(creator.site, creator.source, creator.kind, creator.name,
                                       [v.__dict__ for v in videos], now)

    def open_channel(self, cid: str, slot: str = ""):
        """选出下一个视频并启动 ffmpeg；返回 (进程, 视频, 起点) 或说明原因的 HTTP 码。"""
        dev = self._stream_device(slot)
        if dev is None:
            return 404
        state = self._state_of(dev)
        if state.get(cid) is None:
            return 404
        if self._paused_on(dev, cid):
            return 503
        self.refresh_if_stale(cid, state, dev.get("owner"))
        for _ in range(MAX_SKIPS):
            pick = state.next_video(cid)
            if pick is None:
                return 503
            video, offset = pick
            try:
                return self._start(video, offset, dev.get("owner")), video, offset
            except SourceError as error:
                if not error.permanent:
                    self.log(f"{cid} {video.bvid} 暂时取不到：{error}")
                    return 503
                self.log(f"{cid} {video.bvid} 放不了，跳过：{error}")
                state.mark_watched(cid, video.bvid)
                state.save()
        return 503

    def _client(self, site: str):
        client = self.clients.get(site)
        if client is None:
            raise SourceError(f"{site} 还没配置")
        return client

    def _start(self, video, offset: float, owner: int | None = None):
        """起播：B 站在本机用 ffmpeg 换封装；YouTube 由 cstone 节点转好码，这里只转发。
        owner：设备主人；他登录了 B 站（bililogin.py）就带着他的 cookies 取地址（清晰度还是小电视的）。
        片库的视频（投屏位里 site 是 "library"）：ffmpeg 读只给本机的 raw 地址，缩成电视服务要的画面（library.tv_start）。"""
        if video.site == "library":
            return library_api.tv_start(self, video.bvid, offset)
        if video.site in ("youtube", "web"):
            return self._client(video.site).open(video.bvid, offset)
        url = self._bili_url(video.bvid, self.bili_login(owner), owner)
        return self.starter(self.ffmpeg, url, offset)

    # ---- B 站登录（自建 / 电脑客户端，bililogin.py） ----

    def bili_login(self, user: int | None):
        """这个用户的 B 站登录（bililogin.Login）；没开这个功能、没登录、登录失效了是 None。"""
        if self.bili_accounts is None or user is None:
            return None
        return self.bili_accounts.login_for(user)

    def _vip_login(self, user: int | None):
        """大会员的登录（剧集列表要不要留会员集），否则 None。"""
        login = self.bili_login(user)
        return login if login is not None and login.vip else None

    def _bili_url(self, bvid: str, login, user: int | None, quality: int | None = None) -> str:
        """B 站的播放地址；不登录时和以前一模一样地调用客户端。会员集只给试看、而这个人存过登录时，
        核对一次登录：已经失效了就当作暂时放不了（503，重新扫码后就好），别把这一集当成看过跳过去。"""
        client = self._client("bilibili")
        if login is None:
            if user is None or self.bili_accounts is None or self.bili_accounts.record(user) is None:
                return client.media_url(bvid)
            try:
                return client.media_url(bvid)
            except MemberOnly as error:
                if self.bili_accounts.recheck(user):
                    raise SourceError(f"{error}（B 站登录已失效，请重新扫码）") from None
                raise
        try:
            return client.media_url(bvid, login=login, quality=quality) if quality else \
                client.media_url(bvid, login=login)
        except MemberOnly as error:
            if self.bili_accounts is not None and self.bili_accounts.recheck(user):
                raise SourceError(f"{error}（B 站登录已失效，请重新扫码）") from None
            raise

    def finish(self, cid: str, video, offset: float, outcome: str, elapsed: float, slot: str = "") -> None:
        dev = self._stream_device(slot) or NO_DEVICE
        state = self._state_of(dev)
        self._report_history(dev, video, offset, outcome, elapsed)
        key = (slot, cid, video.bvid)
        if outcome == "ended":
            self._quick_failures.pop(key, None)
            state.mark_watched(cid, video.bvid)
        elif outcome == "failed" and elapsed < QUICK_FAILURE_S:
            count = self._quick_failures.get(key, 0) + 1
            self._quick_failures[key] = count
            if count >= MAX_QUICK_FAILURES:
                self.log(f"{cid} {video.bvid} 连续 {count} 次起播失败，跳过")
                self._quick_failures.pop(key, None)
                state.mark_watched(cid, video.bvid)
        else:
            self._quick_failures.pop(key, None)
            state.save_position(cid, video.bvid, _resume_at(offset, outcome, elapsed))
        state.save()

    def _report_history(self, dev: dict, video, offset: float, outcome: str, elapsed: float) -> None:
        """小电视上一路停了（看完、换台、断了）：设备主人打开了「同步到 B 站历史」时报给他的 B 站账号（accountfeeds.py）。"""
        if self.account_feeds is None or video is None or not dev.get("owner"):
            return
        position = (video.duration or offset + elapsed) if outcome == "ended" else offset + elapsed
        try:
            self.account_feeds.report(dev["owner"], video.site, video.bvid, position, final=True)
        except Exception as error:  # noqa: BLE001 —— 回写失败不能影响播放
            self.log(f"回写 B 站历史出错：{type(error).__name__}")

    def _pc_history(self, caller: Caller, body: dict, final: bool) -> None:
        """电脑上看到的位置：看的人打开了「同步到 B 站历史」时报给他的 B 站账号（accountfeeds.py）。"""
        if self.account_feeds is None or caller.user is None:
            return
        _, cursor = self._pc_page(caller, body)
        if cursor is None or not cursor.get("bvid") or cursor.get("site") == "library":
            return
        try:
            self.account_feeds.report(caller.user, cursor.get("site") or "bilibili", cursor["bvid"],
                                      self._pc_position(cursor), final=final)
        except Exception as error:  # noqa: BLE001
            self.log(f"回写 B 站历史出错：{type(error).__name__}")

    def _event(self, dev: dict | None, action: str, channel: str = "", value: int | None = None,
               text: str = "", total: int = 0) -> None:
        if dev is None or dev["events"] is None:
            return
        try:
            seq = events.write_event(dev["events"], action, channel=channel, value=value, text=text,
                                     total=total)
            self.log(f"事件 {seq} {dev['name']} {action} "
                     f"{channel or ('' if value is None else value)}".rstrip())
        except OSError as error:
            self.log(f"写事件失败：{error}")

    def _describe(self, state: State, cid: str, video) -> dict | None:
        """设备上「正在加载 / 正在播」要画的：台、标题；剧集再加第几集、共几集。"""
        if video is None:
            return None
        info = {"channel": cid, "title": video.title}
        creator = state.get(cid) if cid != table.CAST_ID else None
        if cid == table.CAST_ID and getattr(video, "site", "") == "library":
            # 片库的剧集：第几集、共几集（library.tv_episode）。
            info.update(library_api.tv_episode(self, video))
        if creator is not None and creator.kind == "series":
            n = self._episode_of(state, cid, video)
            if n:
                with state.lock:
                    info.update(episode=n, total=len(creator.videos))
        return info

    def stream_info(self, cid: str, slot: str = "") -> dict | None:
        """这一路流放的是什么：正在推的那个视频；还没推（或刚被跳转、下一个掐断）时，是现在打开
        会选的那个（只看不改、不访问网站）。电视服务在会话开始、片源重开时问，转给设备。

        进度条用的两项：duration（视频总长，秒；不知道时没有）；正在推流时再加 offset（这一路流从
        第几秒推起，秒），电视服务据此告诉设备它的进度（server/progress.py）。
        """
        dev = self._stream_device(slot)
        if dev is None:
            return None
        state = self._state_of(dev)
        with self._active_lock:
            entry = self._active.get((slot, cid))
        if entry is not None and entry["abort"]:
            entry = None
        if cid == table.CAST_ID:
            cast = self._cast_of(dev)
            with cast.lock:
                video = cast.cast
        elif state.get(cid) is None:
            return None
        else:
            video = entry["video"] if entry is not None else state.peek_video(cid)
        info = self._describe(state, cid, video)
        if info is None:
            return None
        duration = int(getattr(video, "duration", 0) or 0)
        if duration > 0:
            info["duration"] = duration
        if entry is not None and entry["video"].bvid == video.bvid:
            info["offset"] = round(float(entry["offset"]), 1)
        return info

    def _loading(self, dev: dict, cid: str, state: State, video) -> None:
        """设备正在播的台马上换片源（下一个、上一集、选集）：先告诉它要加载什么。"""
        info = self._describe(state, cid, video)
        if info is not None:
            self._event(dev, "loading", channel=cid, value=info.get("episode", 0),
                        text=info["title"], total=info.get("total", 0))

    def open_cast(self, slot: str = ""):
        """投屏视频：从保存的进度往回退一点续播；已播完的从头重播。"""
        dev = self._stream_device(slot)
        if dev is None:
            return 404
        cast = self._cast_of(dev)
        with cast.lock:
            video, done, position = cast.cast, cast.cast_done, cast.cast_position
        if video is None:
            return 404
        if self._paused_on(dev, table.CAST_ID):
            return 503
        offset = 0.0 if done else max(0.0, position - RESUME_BACK_S)
        try:
            return self._start(video, offset, dev.get("owner")), video, offset
        except SourceError as error:
            self.log(f"cast {video.bvid} 取不到：{error}")
            return 503

    def finish_cast(self, video, offset: float, outcome: str, elapsed: float, slot: str = "") -> None:
        dev = self._stream_device(slot)
        cast = self._cast_of(dev or NO_DEVICE)
        self._report_history(dev or NO_DEVICE, video, offset, outcome, elapsed)
        if video.site == "library":
            # 片库：记进度；剧集放完一集接着放下一集（"next"），不切回原来的台（library.tv_finished）。
            outcome = library_api.tv_finished(self, dev or NO_DEVICE, video, offset, outcome, elapsed)
            if outcome == "next":
                return
        if outcome == "ended":
            cast.cast_ended(video.bvid)
            cast.save()
            # 让电视服务把设备切回投屏前的台。
            self._event(dev, "return")
            return
        cast.save_cast_position(video.bvid, _resume_at(offset, outcome, elapsed))
        cast.save()

    def play(self, cid: str, handler, slot: str = "") -> None:
        is_cast = cid == table.CAST_ID
        opened = self.open_cast(slot) if is_cast else self.open_channel(cid, slot)
        if isinstance(opened, int):
            handler.send_error(opened)
            return
        proc, video, offset = opened
        dev = self._stream_device(slot) or NO_DEVICE
        state, cast = self._state_of(dev), self._cast_of(dev)
        key = (slot, cid)
        self._titles[key] = video.title
        self.log(f"{slot + '/' if slot else ''}{cid} 开始 {video.bvid} 从 {int(offset)} 秒 《{video.title}》")
        began = self.monotonic()
        entry = {"proc": proc, "video": video, "offset": offset, "began": began,
                 "at": self.clock(), "abort": ""}
        with self._active_lock:
            self._active[key] = entry
            self._bridge.pop(key, None)
        try:
            handler.send_response(200)
            handler.send_header("Content-Type", "video/mp2t")
            handler.send_header("Cache-Control", "no-store")
            handler.end_headers()
        except OSError:
            proc.kill()
            proc.wait()
            return

        ticked = [0.0]

        def tick(elapsed: float) -> None:
            ticked[0] = elapsed
            if entry["abort"]:
                return          # 跳转等已经存好了新位置，别再覆盖
            if is_cast:
                cast.save_cast_position(video.bvid, offset + elapsed)
                cast.save()
                if video.site == "library":
                    # 片库的进度另记一份给「继续观看」（按屏幕上的位置：推出去的要晚 PLAYBACK_LAG_S 秒才到）。
                    library_api.tv_progress(self, dev, video, offset + max(0.0, elapsed - PLAYBACK_LAG_S))
            else:
                state.save_position(cid, video.bvid, offset + elapsed)
                state.save()

        outcome = self.pumper(proc, handler.wfile.write, tick)
        elapsed = max(self.monotonic() - began, ticked[0])
        with self._active_lock:
            if self._active.get(key) is entry:
                del self._active[key]
        if entry["abort"]:
            # 手机上跳转、下一个或暂停掐断的：状态已经由那边改好了，这里不再记进度或标看过。
            self.log(f"{cid} 结束 {video.bvid} {entry['abort']} 播了 {int(elapsed)} 秒")
            return
        if is_cast:
            self.finish_cast(video, offset, outcome, elapsed, slot)
        else:
            self.finish(cid, video, offset, outcome, elapsed, slot)
        self.log(f"{cid} 结束 {video.bvid} {outcome} 播了 {int(elapsed)} 秒")

    # ---- 播放控制 ----

    def _playing_entry(self, dev: dict):
        """(台, 正在推的流)；只对中转推流的台（投屏、UP 主、剧集）有效。"""
        playing = self._playing(dev)
        cid = playing["channel"]
        if not playing["online"] or not _relay_channel(cid):
            return cid, None
        with self._active_lock:
            return cid, self._active.get((dev["slot"], cid))

    def _lag(self, dev: dict) -> float:
        """推出去的内容多久后到小智屏幕上：PLAYBACK_LAG_S，有人用手机听时设备再晚 H 秒（电视服务写的 lag）。"""
        listen = self._playing(dev).get("listen")
        return PLAYBACK_LAG_S + (listen["lag"] if listen else 0.0)

    def _position(self, entry: dict, lag: float = PLAYBACK_LAG_S) -> float:
        """小智此刻大约播到的位置。中转推出去的内容要先经电视服务缓冲，约 lag 秒后才在
        屏幕上出现，所以从推流时长里扣掉它；跳转、暂停也按这个位置算，和画面对得上。"""
        return entry["offset"] + max(0.0, self.monotonic() - entry["began"] - lag)

    def _current(self, dev: dict):
        """(台, 视频, 当前位置, 正在推的流)。刚跳转、新流还没起来时，用跳转目标顶上。"""
        cid, entry = self._playing_entry(dev)
        if entry is not None:
            return cid, entry["video"], self._position(entry, self._lag(dev)), entry
        bridge = self._bridge.get((dev["slot"], cid))
        if bridge is not None and self.clock() - bridge["at"] < SEEK_BRIDGE_S:
            return cid, bridge["video"], bridge["target"], None
        return cid, None, 0.0, None

    def _cut(self, cid: str, entry: dict, reason: str) -> None:
        entry["abort"] = reason
        try:
            entry["proc"].kill()
        except OSError:
            pass
        self.log(f"{cid} {reason}：掐断当前的流，电视服务会重新打开")

    def _paused_on(self, dev: dict, cid: str) -> dict | None:
        """cid 正在暂停时返回暂停信息。暂停超过 PAUSE_MAX_S，或设备已换到别的台，就当作结束了。
        语音定时的暂停（"sleep"，voicecmds.py）最长 SLEEP_PAUSE_MAX_S，设备重连（新会话）也算结束。"""
        paused = self._paused.get(dev["slot"])
        if paused is None or paused["cid"] != cid:
            return None
        playing = self._playing(dev)
        sleep = paused.get("sleep")
        limit = voicecmds.SLEEP_PAUSE_MAX_S if sleep else PAUSE_MAX_S
        if self.clock() - paused["at"] > limit or (playing["online"] and playing["channel"] != cid) or \
                (sleep and playing["online"] and playing["since"] > paused["at"] + 1):
            self._paused.pop(dev["slot"], None)
            return None
        return paused

    def _store_position(self, dev: dict, cid: str, video, target: float) -> None:
        # 重新打开时会从「存的位置 − RESUME_BACK_S」开始，所以存目标加回退量，正好从目标起播。
        stored = target + RESUME_BACK_S if target > 0 else 0.0
        if cid == table.CAST_ID:
            cast = self._cast_of(dev)
            cast.save_cast_position(video.bvid, stored)
            cast.save()
            if video.site == "library":
                library_api.tv_progress(self, dev, video, target)
        else:
            state = self._state_of(dev)
            state.save_position(cid, video.bvid, stored)
            state.save()

    def pause(self, caller: Caller = LEGACY, device: str | None = None) -> dict:
        return self.pause_device(self._pick(caller, device))

    def pause_device(self, dev: dict, sleep: bool = False) -> dict:
        """sleep：语音定时到了（voicecmds.sleep）：pause 事件带 value=1，电视服务不自动继续。"""
        cid, video, position, entry = self._current(dev)
        if video is None:
            return {"ok": False, "error": "现在没有在播视频"}
        self._store_position(dev, cid, video, position)
        self._paused[dev["slot"]] = {"cid": cid, "video": video, "position": position, "at": self.clock(),
                                     "sleep": sleep}
        self._bridge.pop((dev["slot"], cid), None)
        if entry is not None:
            self._cut(cid, entry, "定时暂停" if sleep else "暂停")
        self._event(dev, "pause", value=1 if sleep else None, text=video.title)
        return {"ok": True, "at": self.clock(), "position": position}

    def resume(self, caller: Caller = LEGACY, device: str | None = None) -> dict:
        dev = self._pick(caller, device)
        playing = self._playing(dev)
        # 语音定时暂停的（直播台也算）：醒来，背光恢复（voicecmds.wake）。
        asleep = voicecmds.wake(self, dev)
        if self._paused_on(dev, playing["channel"]) is None and not asleep:
            return {"ok": False, "error": "现在没有暂停"}
        self._paused.pop(dev["slot"], None)
        self._event(dev, "resume")
        return {"ok": True, "at": self.clock()}

    def video_progress(self, dev: dict, cid: str) -> dict | None:
        paused = self._paused_on(dev, cid)
        if paused is not None:
            return {"position": round(paused["position"], 1), "duration": paused["video"].duration,
                    "paused": True, "started": paused["at"], "moving": False}
        key = (dev["slot"], cid)
        with self._active_lock:
            entry = self._active.get(key)
        if entry is None:
            bridge = self._bridge.get(key)
            if bridge is None or self.clock() - bridge["at"] >= SEEK_BRIDGE_S:
                return None
            # 新流还没起来：先报跳转目标；started 留在 0，手机上的「跳转中」等真正的新流。
            return {"position": round(bridge["target"], 1), "duration": bridge["video"].duration,
                    "paused": False, "started": 0.0, "moving": False}
        # moving：内容已经到了小智屏幕上、进度在走；新流刚起来的缓冲期里它是假，网页别自己往前推。
        lag = self._lag(dev)
        moving = self.monotonic() - entry["began"] >= lag
        return {"position": round(self._position(entry, lag), 1), "duration": entry["video"].duration,
                "paused": False, "started": entry["at"], "moving": moving}

    def seek(self, delta: float | None = None, position: float | None = None,
             caller: Caller = LEGACY, device: str | None = None, fraction: float | None = None,
             from_end: float | None = None, within: bool = False) -> dict:
        """跳转：相对（delta）、到某一秒（position）、按比例（fraction，「跳到一半」）、到结尾前几秒
        （from_end）。后两种和 within（语音说的时间超过结尾时不跳，说视频有多长）见 voice.seek_target。"""
        dev = self._pick(caller, device)
        cid, video, current, entry = self._current(dev)
        if video is None:
            return {"ok": False, "error": "现在没有在播视频"}
        if fraction is not None or from_end is not None or within:
            target, refusal = voice.seek_target(video.duration, position, fraction, from_end)
            if refusal:
                return {"ok": False, "error": refusal}
        else:
            target = position if position is not None else current + (delta or 0)
        target = max(0.0, float(target))
        if video.duration and target >= video.duration - 3:
            # 单用户时也点名这台：语音命令的设备不一定是 target()（手机遥控的那台）。
            return self.next(caller, dev["id"] or None)
        self._store_position(dev, cid, video, target)
        self._bridge[(dev["slot"], cid)] = {"video": video, "target": target, "at": self.clock()}
        # 设备上画「快进 30 秒」之类的提示；秒数是相对现在的位置。
        self._event(dev, "seek", value=int(round(target - current)))
        if entry is not None:
            self._cut(cid, entry, f"跳到 {int(target)} 秒")
        else:
            self.log(f"{cid} 跳到 {int(target)} 秒（新流起来时生效）")
        return {"ok": True, "at": self.clock(), "position": target}

    def next(self, caller: Caller = LEGACY, device: str | None = None) -> dict:
        dev = self._pick(caller, device)
        cid, video, _, entry = self._current(dev)
        if video is None:
            return {"ok": False, "error": "现在没有在播视频"}
        if cid == table.CAST_ID and video.site == "library":
            # 片库的剧集：换成下一集（最后一集时照投屏的办法收场）。
            stepped = library_api.tv_step(self, dev, video, 1, entry)
            if stepped is not None:
                return stepped
        self._bridge.pop((dev["slot"], cid), None)
        if cid == table.CAST_ID:
            self._event(dev, "next")
            cast = self._cast_of(dev)
            cast.cast_ended(video.bvid)
            cast.save()
            self._event(dev, "return")
        else:
            state = self._state_of(dev)
            state.mark_watched(cid, video.bvid)
            state.save()
            # 「正在加载」在「下一个」之前：会画它的固件就不再画「下一个」的提示框。
            self._loading(dev, cid, state, state.peek_video(cid))
            self._event(dev, "next")
        if entry is not None:
            self._cut(cid, entry, "下一个")
        return {"ok": True, "at": self.clock()}

    # ---- 选集 ----

    def _on_air(self, dev: dict, cid: str):
        """设备此刻在 cid 台上播的视频：正在推的、暂停着的、或刚跳转还没起来的；不在这个台上为 None。"""
        playing = self._playing(dev)
        if not playing["online"] or playing["channel"] != cid:
            return None
        paused = self._paused_on(dev, cid)
        if paused is not None:
            return paused["video"]
        return self._current(dev)[1]

    def _episode_of(self, state: State, cid: str, video) -> int:
        """video 是剧集台 cid 的第几集（从 1 数）；不是这部剧的、或 video 为 None 时为 0。"""
        creator = state.get(cid)
        if video is None or creator is None or creator.kind != "series":
            return 0
        with state.lock:
            return next((n for n, v in enumerate(creator.videos, 1) if v.bvid == video.bvid), 0)

    def _series_view(self, caller: Caller, device: str | None):
        """看集数表、选集用的 (设备, 状态)：选集是对设备的遥控，按设备主人的剧来。"""
        dev = self._pick(caller, device)
        if self.tenant and not caller.guest and dev.get("owner") != caller.user:
            # 自己的剧（不是这台设备主人的）：只能看，选了也播不到这台设备上。
            return dev, self._account(caller)
        return dev, self._state_of(dev)

    def episodes(self, cid: str, caller: Caller = LEGACY, device: str | None = None) -> dict:
        """剧集的集数表：每集的状态（看过 / 下一次播的 / 没看）和进度，下一次播哪集，设备正在播哪集。"""
        dev, state = self._series_view(caller, device)
        with state.lock:
            creator = state.get(cid)
            if creator is None or creator.kind != "series":
                return {"ok": False, "error": "没有这部剧"}
            upcoming = state.episode(cid)
            watched = set(creator.watched)
            rows = []
            for n, video in enumerate(creator.videos, 1):
                row = {"n": n, "title": video.title, "duration": video.duration,
                       "state": "current" if n == upcoming else "watched" if video.bvid in watched else "left"}
                if video.bvid in creator.positions:
                    row["position"] = int(creator.positions[video.bvid])
                rows.append(row)
            name = creator.name
        playing = self._episode_of(state, cid, self._on_air(dev, cid)) if state is self._state_of(dev) else 0
        return {"ok": True, "id": cid, "name": name, "total": len(rows), "next": upcoming,
                "playing": playing, "episodes": rows}

    def play_episode(self, cid: str, n: int, caller: Caller = LEGACY, device: str | None = None) -> dict:
        """从第 n 集接着播（见 State.play_from），并让设备播它。

        设备已在这个台上：掐断当前的流，电视服务重新打开时就是第 n 集（暂停着的先结束暂停）；
        在别的台上：发 switch 事件换过来。设备不在线或固件不能遥控时只记下选择，下次换到这个台生效，
        回答里的 note 说明这一点。cut 为真表示在同一个台上换集（手机按跳转等新的一路流）。
        """
        dev, state = self._series_view(caller, device)
        creator = state.get(cid)
        if creator is None or creator.kind != "series":
            return {"ok": False, "error": "没有这部剧"}
        if not 1 <= n <= len(creator.videos):
            return {"ok": False, "error": f"没有第 {n} 集"}
        chosen = creator.videos[n - 1]
        own_device = state is self._state_of(dev)
        playing = self._playing(dev)
        here = own_device and playing["online"] and playing["channel"] == cid
        entry = None
        if here:
            _, video, _, entry = self._current(dev)
            if video is not None and video.bvid == chosen.bvid:
                return {"ok": True, "episode": n, "title": chosen.title, "note": "正在播这一集"}
            if entry is not None:
                # 先标上，免得改状态的同时旧流的 tick 又把旧那集的进度存回去。
                entry["abort"] = f"换到第 {n} 集"
        state.play_from(cid, n)
        state.save()
        self._bridge.pop((dev["slot"], cid), None)
        self.log(f"{cid} 选集：第 {n} 集《{chosen.title}》")
        answer = {"ok": True, "at": self.clock(), "episode": n, "title": chosen.title}
        name = dev["name"]
        if not own_device:
            answer["note"] = f"已记下：下次从第 {n} 集播（{name}上没有这部剧）"
        elif here:
            # 先说要加载哪一集，再继续或掐断：电视服务据此立刻让设备画「正在加载 第 n 集」。
            self._loading(dev, cid, state, chosen)
            if self._paused_on(dev, cid) is not None:
                self._paused.pop(dev["slot"], None)
                self._event(dev, "resume")
            elif entry is not None:
                self._cut(cid, entry, f"换到第 {n} 集")
            answer["cut"] = True
        elif not playing["online"]:
            answer["note"] = f"{name}没在线，下次换到这个台从第 {n} 集播"
        elif not playing["switch"]:
            answer["note"] = f"{name}的固件不支持遥控，在{name}上换到这个台就从第 {n} 集播"
        else:
            self._event(dev, "switch", channel=cid)
        return answer

    def previous(self, caller: Caller = LEGACY, device: str | None = None) -> dict:
        """剧集台回到上一集，从头播（上一集已经看过，没有进度）。"""
        dev = self._pick(caller, device)
        playing = self._playing(dev)
        cid = playing["channel"]
        video = self._on_air(dev, cid)
        if video is None:
            return {"ok": False, "error": "现在没有在播视频"}
        if cid == table.CAST_ID and video.site == "library":
            # 片库的剧集：回到上一集，从头播。
            stepped = library_api.tv_step(self, dev, video, -1, self._current(dev)[3])
            return stepped or {"ok": False, "error": "已经是第 1 集"}
        state = self._state_of(dev)
        creator = state.get(cid)
        if creator is None or creator.kind != "series":
            return {"ok": False, "error": "只有剧集台能回到上一集"}
        n = self._episode_of(state, cid, video)
        if n <= 1:
            return {"ok": False, "error": "已经是第 1 集"}
        return self.play_episode(cid, n - 1, caller, dev["id"] or None)

    # ---- 管理 ----

    def key_ok(self, given: str | None) -> bool:
        return bool(given) and hmac.compare_digest(given.encode(), self.key.encode())

    def code_ok(self, given: str | None) -> bool:
        code = self.state.ensure_code()
        return bool(given) and hmac.compare_digest(given.upper().encode(), code.encode())

    def remote_url(self, dev: dict | None = None) -> str:
        """二维码地址：全大写，二维码可用字母数字模式（第 2 版就装得下）。"""
        code = dev["remote_code"] if dev is not None and self.tenant else self.state.ensure_code()
        return f"{self.public_url.upper()}/TV/R/{code}"

    def write_remote_url(self) -> None:
        if self.tenant:
            self.sync_devices(force=True)
            return
        if self.remote_url_out is None or not self.public_url:
            return
        if table.write_if_changed(self.remote_url_out, self.remote_url() + "\n"):
            self.log("遥控二维码地址已更新")

    def new_code(self, caller: Caller = LEGACY, device: str | None = None) -> dict:
        if self.tenant:
            # 多用户：只换这一台的遥控码，只有扫旧码进来的访客要重新扫。
            if caller.guest:
                raise NotFound("code")
            dev = self._pick(caller, device)
            if not dev["id"]:
                return {"ok": False, "error": "还没有绑定小电视"}
            self.accounts.new_remote_code(dev["id"], caller.user)
            self.sync_devices()
            self.log(f"{dev['id']} 换了新的遥控码")
            return {"ok": True}
        self.state.new_code()
        self.state.save()
        self.write_remote_url()
        self.log("换了新的扫码码，已登录的手机需要重新扫码")
        return {"ok": True}

    # ---- 设备 ----

    def target(self, caller: Caller = LEGACY) -> dict:
        """手机现在遥控的那台：选定的；自动时是在线设备里最近开始会话（换台）的那台。"""
        devices = self.devices_for(caller)
        if not devices:
            return NO_DEVICE
        chosen_id = self._targets.get(caller.key)
        if chosen_id is not None:
            chosen = next((d for d in devices if d["id"] == chosen_id), None)
            if chosen is not None:
                return chosen
        now = self.clock()
        online = [(now_playing.read(d["now"], now)["since"], n) for n, d in enumerate(devices)
                  if now_playing.read(d["now"], now)["online"]]
        return devices[max(online)[1]] if online else devices[0]

    def _playing(self, dev: dict) -> dict:
        return now_playing.read(dev["now"], self.clock())

    def playing(self, caller: Caller = LEGACY) -> dict:
        return self._playing(self.target(caller))

    def set_target(self, device: str | None, caller: Caller = LEGACY) -> dict:
        if device is not None and device not in {d["id"] for d in self.devices_for(caller)}:
            return {"ok": False, "error": "没有这台设备"}
        if device is None:
            self._targets.pop(caller.key, None)
        else:
            self._targets[caller.key] = device
        return {"ok": True}

    def device_rows(self, caller: Caller = LEGACY) -> list[dict]:
        target, now = self.target(caller)["id"], self.clock()
        rows = []
        for d in self.devices_for(caller):
            row = {"id": d["id"], "name": d["name"], "online": now_playing.read(d["now"], now)["online"],
                   "target": d["id"] == target}
            if self.tenant:
                row.update(model=d["model"], legacy=d["legacy"],
                           mine=not caller.guest and d["owner"] == caller.user)
            rows.append(row)
        return rows

    # ---- 频道与遥控 ----

    def _overrides(self, state: State | None = None) -> dict:
        if not self.tenant:
            return channel_groups.load_overrides(self.groups_out)
        # 总后台给直播台设的默认分组垫在下面，用户自己调的盖在上面（admin.global_groups）。
        own = state.group_overrides if state is not None else {}
        return {k: v for k, v in {**admin.global_groups(self), **own}.items() if v in channel_groups.GROUPS}

    def _own_rows(self, state: State, marked: bool = True) -> list[tuple[str, str]]:
        """自己的台：投屏台、UP 主、剧集。设备列表里它们排在全局表前面，一定收得下（room_of 管着）。"""
        label = table.label if marked else table.plain_label
        with state.lock:
            return [(table.CAST_ID, table.CAST_LABEL)] + [(c.id, label(c)) for c in state.creators]

    def _rows_of(self, state: State, marked: bool = True) -> list[tuple[str, str]]:
        """marked：名字和设备列表里一样带网站标记（算 CONFIG 字节用）；手机网页另有网站标签，不带。

        这是整张表（电脑上看、手机换台都用它）；设备只收得下前一部分，见 channel_groups.device_list。"""
        rows = self._own_rows(state, marked)
        if self.main_channels is not None:
            rows += channel_groups.read_table(self.main_channels)
        return rows

    def channel_rows(self, dev: dict | None = None) -> list[tuple[str, str]]:
        """(id, 显示名)：投屏台、UP 主、剧集，再接直播频道表。"""
        return self._rows_of(self._state_of(dev or self.target(LEGACY)))

    def groups(self, dev: dict | None = None, state: State | None = None) -> list[dict]:
        """频道分组。state：按这份状态排（没有小电视的用户：自己的订阅），不给就按设备主人的。"""
        dev = dev or self.target(LEGACY)
        state = state if state is not None else self._state_of(dev)
        overrides = self._overrides(state)
        grouped: dict[str, list[dict]] = {g: [] for g in channel_groups.GROUPS}
        for cid, name in self._rows_of(state, marked=False):
            group = channel_groups.group_of(cid, name, overrides)
            grouped[group].append({"id": cid, "name": name, "n": len(grouped[group]) + 1})
        return [{"name": g, "channels": grouped[g]} for g in channel_groups.GROUPS if grouped[g]]

    def now(self, groups: list[dict], dev: dict | None = None) -> dict:
        dev = dev or self.target(LEGACY)
        playing = self._playing(dev)
        cid = playing["channel"]
        found = next(((g["name"], c) for g in groups for c in g["channels"] if c["id"] == cid), None)
        title = ""
        cast = self._cast_of(dev)
        state = self._state_of(dev)
        if cid == table.CAST_ID and cast.cast is not None:
            title = cast.cast.title
        elif _relay_channel(cid):
            title = self._titles.get((dev["slot"], cid), "")
        # 剧集台：正在播第几集、共几集；不是剧集台或还不知道播的是哪集时为 0。
        episode = total = 0
        creator = state.get(cid) if cid[:2] in ("sr", "fv") else None
        if creator is not None and creator.kind == "series":
            video = self._on_air(dev, cid)
            episode, total = self._episode_of(state, cid, video), len(creator.videos)
            if episode:
                title = video.title
        return {"channel": cid, "online": playing["online"], "switch": playing["switch"],
                "group": found[0] if found else "", "name": found[1]["name"] if found else "",
                "n": found[1]["n"] if found else 0, "title": title, "since": playing["since"],
                "episode": episode, "total": total,
                "video": self.video_progress(dev, cid) if playing["online"] else None,
                "device": _phone_device(playing["device"]) if playing["online"] else None,
                "listen": _phone_listen(playing.get("listen"))}

    def _online_status(self, dev: dict):
        """(在线时设备报告的状态, 错误)：不在线或固件太旧时给出错误回答。"""
        playing = self._playing(dev)
        if not playing["online"]:
            return None, {"ok": False, "error": f"{dev['name']}没在线"}
        return playing["device"], None

    def device(self, volume=None, brightness=None, caller: Caller = LEGACY, device: str | None = None) -> dict:
        """手机调音量（0–100，按 10 取整）或亮度档位。"""
        dev = self._pick(caller, device)
        status, error = self._online_status(dev)
        if error:
            return error
        if status is None:
            return {"ok": False, "error": "小电视的固件太旧，需要更新才能用手机调音量和亮度"}
        if volume is not None:
            if not 0 <= volume <= 100:
                return {"ok": False, "error": "音量要在 0 到 100 之间"}
            self._event(dev, "volume", value=int(round(volume / 10) * 10))
        elif brightness is not None:
            if not 0 <= brightness < status["steps"]:
                return {"ok": False, "error": "没有这一档亮度"}
            # 手机上越大越亮；固件的第 0 档是最亮的，所以倒过来。
            self._event(dev, "brightness", value=status["steps"] - 1 - int(brightness))
        else:
            return {"ok": False, "error": "请求格式不对"}
        return {"ok": True}

    def set_pet(self, pet, caller: Caller = LEGACY, device: str | None = None) -> dict:
        """手机换宠物：0..PET_COUNT-1。"""
        dev = self._pick(caller, device)
        status, error = self._online_status(dev)
        if error:
            return error
        if status is None or "pet" not in status:
            return {"ok": False, "error": "小电视的固件太旧，需要更新才能换宠物"}
        if not isinstance(pet, int) or isinstance(pet, bool) or not 0 <= pet < PET_COUNT:
            return {"ok": False, "error": "没有这只宠物"}
        self._event(dev, "pet", value=pet)
        return {"ok": True}

    def set_audio(self, on, caller: Caller = LEGACY, device: str | None = None) -> dict:
        """手机开关只听声音。"""
        dev = self._pick(caller, device)
        status, error = self._online_status(dev)
        if error:
            return error
        if status is None or "audio_only" not in status:
            return {"ok": False, "error": "小电视的固件太旧，需要更新才能只听声音"}
        if not isinstance(on, bool):
            return {"ok": False, "error": "请求格式不对"}
        self._event(dev, "audio", value=1 if on else 0)
        return {"ok": True}

    def listen(self, caller: Caller = LEGACY, device: str | None = None) -> dict:
        """手机开始「用手机听」：给这台设备的手机流地址（带令牌）。权限和别的遥控一样：
        单用户时登录的手机；多用户时这台设备的主人、成员和它的访客（_pick，别人的设备 404）。"""
        dev = self._pick(caller, device)
        playing = self._playing(dev)
        if not dev["id"] or not playing["online"]:
            return {"ok": False, "error": f"{dev['name']}没在线"}
        info = playing.get("listen")
        if info is None:
            return {"ok": False, "error": "服务器还没开「用手机听」"}
        if not info["ok"]:
            return {"ok": False, "error": "小电视的固件太旧，需要更新才能用手机听"}
        token = listen_audio.issue_token(self.listen_secret, dev["id"], now=self.clock())
        path = f"/tv/listen/{info['route']}/{dev['id']}/"
        self.log(f"{dev['id']} 用手机听：发了一个地址")
        return {"ok": True, "device": dev["id"], "name": dev["name"], "url": f"{path}live.m3u8?t={token}",
                "bye": f"{path}bye?t={token}", "lead": info["lead"]}

    def watch_start(self, caller: Caller = LEGACY, device: str | None = None, viewer=None, start=None,
                    prefer: str | None = None) -> dict:
        """电脑版「在电脑上看」：这台设备正在播的台的片源，转成 HLS 的地址（带短期令牌，watch.py）。
        只给设备的主人和成员：访客（扫访客码的）不行，别人的设备 404（_pick）。没开这个功能（云端）也 404。

        start：在电脑的播放器上跳转（拖进度条、±10 秒）。只动电脑：给这个页面另起一路（占这个页面的位置，
        和直接看一样），从 start 秒起；小电视照常播它的。不给时是全家共用的那一路（按设备）。
        prefer：页面会放点播（_prefer）时，B 站的视频给这个页面一路点播（vod.py，占这个页面的位置），
        从小电视此刻的位置起，跳转在页面里做，不再来要。"""
        if self.watch is None:
            raise NotFound("watch")
        if caller.guest or caller.user is None:
            return {"ok": False, "error": "访客不能在电脑上看，请用家里人的账号登录"}
        start = _seconds(start)
        if start is False:
            return {"ok": False, "error": "请求格式不对"}
        dev = self._pick(caller, device)
        playing = self._playing(dev)
        if not dev["id"] or not playing["online"] or not playing["channel"]:
            return {"ok": False, "error": f"{dev['name']}没在线"}
        cid = playing["channel"]
        own = isinstance(viewer, str) and bool(_VIEWER.match(viewer))
        if start is not None and (not _relay_channel(cid) or not own):
            return {"ok": False, "error": "直播不能跳转" if own else "请求格式不对"}
        video = self._tv_video(dev, cid)[0] if _relay_channel(cid) else None
        source = self._watch_source(dev, cid, caller.user, start=start, prefer=prefer if own else None)
        if isinstance(source, str):
            return {"ok": False, "error": source}
        if isinstance(source, vod.VodSource):
            try:
                session = self.vod.open(self._pc_slot(caller, viewer), source, user=caller.user)
            except watch_pc.Busy as busy:
                return {"ok": False, "error": self._watch_busy(busy)}
            self._pc_pages.pop((caller.user, viewer), None)
            return {"device": dev["id"], "channel": cid, "own": True,
                    **self._watch_answer(session, getattr(video, "duration", 0) or 0, start=source.start)}
        try:
            if own and self.vod is not None:
                self.vod.close(self._pc_slot(caller, viewer))
            if start is not None:
                stream = self.watch.open(self._pc_slot(caller, viewer), source, user=caller.user, restart=True)
            else:
                if own:
                    # 这个页面刚才在直接看一个台（或者跳转过）：改成跟随，那一路马上让出名额。
                    self.watch.close(self._pc_slot(caller, viewer))
                stream = self.watch.open(dev["id"], source, user=caller.user)
        except watch_pc.Busy as busy:
            return {"ok": False, "error": self._watch_busy(busy)}
        if own:
            self._pc_pages.pop((caller.user, viewer), None)
        duration = getattr(video, "duration", 0) or 0
        return {"device": dev["id"], "channel": cid, "own": start is not None,
                **self._watch_answer(stream, duration)}

    def _watch_answer(self, stream, duration: float = 0, start: float | None = None, **extra) -> dict:
        """回答里和播放器有关的几项：mode（"hls"：watch.py 转的 HLS；"vod"：vod.py 转发的原文件，浏览器直接放）、
        地址（带令牌）、从视频的第几秒起（start）、视频多长（duration，不知道时 0）、能不能跳转（seekable：视频能，
        直播不能），登录了 B 站的人还有清晰度（quality：{current, choices}）。
        HLS 的 start 取这一路自己的：接着用已经在转的那一路时，它起的地方比这次算出来的早；点播的 start 是这次算的
        （同一个视频接着用同一路，播放器自己跳过去）。"""
        source = stream.source
        video = source.key[0] == "video"
        quality = {}
        if isinstance(stream, vod.VodSession):
            if source.hd:
                quality = {"quality": {"current": source.quality, "choices": list(QUALITY_CHOICES)}}
            elif source.site in ("youtube", "web") and len(source.choices) > 1:
                # YouTube 的 DASH：菜单里是这个视频有的 360p…1080p；换一个就是另一路（vod.VodSource.variant）。
                quality = {"quality": {"current": source.quality, "choices": list(source.choices), "site": "youtube"}}
            begin = source.start if start is None else start
            base = f"vod/{stream.sid}/{self.vod.token(stream)}/"
            return {"ok": True, "sid": stream.sid, "title": source.label, "kind": "video",
                    "mode": "dash" if source.dash else "vod",
                    "url": base if source.dash else base + "media", "start": round(float(begin), 1),
                    "duration": int(duration or source.duration or 0), "seekable": True, **quality, **extra}
        if getattr(source, "quality", ""):
            quality = {"quality": {"current": source.quality, "choices": list(QUALITY_CHOICES)}}
        # 片库经 watch.py 放的文件（library.py）：和视频一样能跳转、有时长。
        video = video or source.key[0] == "library"
        if source.key[0] == "live":
            extra.setdefault("routes", max(1, len(getattr(source, "routes", ()) or ())))
            if extra["routes"] > 1 and isinstance(stream, watch_pc.WatchStream):
                # 几条线路：现在放（或先试）第几条（从 0 数；之后自动换了线路看列表的 X-RTV-Route），和每条的
                # 用时 / 好坏（给播放器头上的线路菜单，不带地址）。
                extra.setdefault("route", stream.route)
                extra.setdefault("lines", self.watch.routes.lines(source.key[1], list(source.routes)))
        if getattr(source, "bounded", False):
            extra.setdefault("bounded", True)
        return {"ok": True, "sid": stream.sid, "title": source.label, "kind": source.key[0], "mode": "hls",
                "url": f"watch/{stream.sid}/{self.watch.token(stream)}/",
                "start": round(float(source.start), 1) if video else 0.0,
                "duration": int(duration or 0) if video else 0, "seekable": video, **quality, **extra}

    def _watch_busy(self, busy: "watch_pc.Busy") -> str:
        """满了说哪一种满了：这个用户自己的、只换封装（含点播）的、转码的（watch.busy_message）。"""
        caps = {"user": self.watch.max_per_user, "copy": self.watch.max_copy, "encode": self.watch.max_encode}
        return watch_pc.busy_message(busy.limit, busy.cap or caps.get(busy.limit, 0))

    def _tv_video(self, dev: dict, cid: str):
        """(设备在 cid 台上正在播的视频, 此刻的位置)：暂停着的按暂停的地方；还没开始放时视频为 None。"""
        paused = self._paused_on(dev, cid)
        if paused is not None:
            return paused["video"], paused["position"]
        _, video, position, _ = self._current(dev)
        return video, position

    def _watch_source(self, dev: dict, cid: str, viewer: int | None = None, start: float | None = None,
                      prefer: str | None = None):
        """设备正在播的 cid 的片源（watch.Source），或者给人看的原因（字符串）。
        视频（UP 主、剧集、投屏）从设备此刻的位置起（start 给了就从 start 起）；直播台用频道表里的地址和
        User-Agent。viewer：在电脑上看的人。B 站按他的登录（没有时按设备主人的）取更高的清晰度（bililogin.py）。"""
        if _relay_channel(cid):
            video, position = self._tv_video(dev, cid)
            if video is None:
                return "这个台还没开始放，过几秒再试"
            if start is not None:
                position = _clamp(start, video.duration)
            return self._video_source(("video", cid, video.site, video.bvid), video, position,
                                      viewer=viewer, owner=dev.get("owner"), prefer=prefer)
        return self._live_source(cid)

    def _video_source(self, key: tuple, video, position: float, viewer: int | None = None,
                      owner: int | None = None, prefer: str | None = None):
        """一个视频（B 站、YouTube）的片源，从 position 秒起；YouTube 没配置时是原因（字符串）。
        B 站按看的人（viewer）的登录取更高的清晰度，他没登录时按 owner（设备主人）的（bililogin.py）。
        prefer：页面会放点播时的清晰度（_prefer："720p" / "1080p"）。B 站的视频能直接放原文件时给 vod.VodSource
        （_vod_source），否则（和 YouTube、prefer 为 None 时）照旧给 watch.Source（ffmpeg → HLS）。"""
        if video.site == "library":
            # 小电视在放片库的视频：在电脑上到「片库」里放（那里按页面的能力定怎么放，访客看不到）。
            return "小电视在放片库里的视频：在电脑上看请到「片库」里点它"
        if video.site == "web":
            return self._web_source(key, video, position, prefer)
        if video.site == "youtube":
            client = self.clients.get("youtube")
            if client is None:
                return self._youtube_off("YouTube 还没配置")
            if prefer is not None:
                found = self._yt_vod_source(key, video, position, prefer)
                if found is not None:
                    return found
            return watch_pc.Source(key, opener=lambda: client.open(video.bvid, position), paced=False,
                                   label=video.title, site="youtube", start=position)
        client = self.clients.get("bilibili")
        if client is None:
            return "B 站还没配置"
        whose = viewer if self.bili_login(viewer) is not None else owner
        login = self.bili_login(whose)
        if prefer is not None and not (login is not None and prefer == "1080p"):
            found = self._vod_source(key, video, position, login, dash=getattr(prefer, "dash", False))
            if found is not None:
                return found
        if login is None:
            url = lambda: self._bili_url(video.bvid, None, whose)  # noqa: E731
        else:
            quality = PC_QUALITY_VIP if login.vip else PC_QUALITY
            url = lambda: self._bili_url(video.bvid, login, whose, quality)  # noqa: E731
        return watch_pc.Source(key, url=url, user_agent=BILIBILI_UA, referer=BILIBILI_REFERER,
                               offset=position, label=video.title, site="bilibili", start=position,
                               quality="1080p" if login is not None and prefer == "1080p" else "")

    def _web_source(self, key: tuple, video, position: float, prefer):
        """其他网站的视频在电脑上怎么放（websites.py）：浏览器能直接放的 MP4 / DASH 走点播（WebVod）；
        不能时选中的格式是一个地址（HLS、FLV……）、这个站直连的，中转自己的 ffmpeg 读它转 HLS；
        再不行用节点的流（/web/stream）。放不了（DRM、删了……）是给人看的原因。"""
        client = self.clients.get("web")
        direct_url = websites.safe_url(video.bvid)
        hint = websites.hints_of(self).get(direct_url) if direct_url else None
        is_direct = bool(direct_url and (hint is not None or websites.is_direct_media_url(direct_url)))
        if client is None and not is_direct:
            return self._web_off()
        webvod = getattr(self, "webvod", None)
        info = None
        if client is not None and webvod is not None:
            try:
                if prefer is not None:
                    found = webvod.source(key, video, position, getattr(prefer, "yt", ytvod.DEFAULT_QUALITY),
                                          dash=getattr(prefer, "dash", False))
                    if found is not None:
                        return found
                info = webvod.info(video.bvid)
            except SourceError as error:
                if error.permanent:
                    return websites.message_of(error)
                self.log(f"在电脑上看网站 {websites.site_key(video.bvid)} 取不到地址"
                         f"（{getattr(error, 'reason', '') or 'error'}），用节点的流")
        elif is_direct and direct_url is not None:
            if hint is not None:
                dur = int(getattr(video, "duration", 0) or hint.get("duration") or 0)
                if dur < websites.MIN_TRUSTED_HLS_DURATION:
                    probed_dur = websites.ensure_hint_duration(
                        websites.hints_of(self), direct_url, hint,
                        proxy=websites.proxy_url(self, hint.get("page_url") or direct_url),
                        library=websites.web_library_of(self),
                    )
                    dur = probed_dur if probed_dur > 0 else (dur if dur >= websites.MIN_TRUSTED_HLS_DURATION else 0)
                info = websites._direct_media_info(
                    direct_url,
                    title=hint.get("title") or "",
                    thumb=hint.get("thumb") or "",
                    referer=hint.get("referer") or hint.get("page_url") or "",
                    user_agent=hint.get("user_agent") or "",
                    kind=hint.get("kind") or "",
                    duration=dur,
                )
            else:
                info = websites.sniff_html_media(direct_url)
        found = websites.hls_input(info) if info is not None else None
        site_proxy = websites.proxy_url(self, (hint or {}).get("page_url") or video.bvid)
        if found is not None:
            url, agent, referer = found
            stream_kind = (hint or {}).get("kind") or websites.is_direct_media_url(url)
            if is_direct and stream_kind == "hls":
                url = websites.hls_bridge_of(self).wrap(url, referer=referer, user_agent=agent, proxy=site_proxy)
            elif site_proxy:
                url = ""
            if url:
                dur = int(getattr(video, "duration", 0) or (info or {}).get("duration") or 0)
                if (info or {}).get("duration") and dur < websites.MIN_TRUSTED_HLS_DURATION:
                    dur = int(info["duration"])
                elif dur < websites.MIN_TRUSTED_HLS_DURATION and hint is not None:
                    dur = 0
                is_vod = dur > 0
                return watch_pc.Source(key, url=url, user_agent=agent, referer=referer, offset=position,
                                       paced=not is_vod, bounded=is_vod, label=video.title, site="web", start=position)
        if client is None:
            return self._web_off()
        return watch_pc.Source(key, opener=lambda: client.open(video.bvid, position), paced=False,
                               label=video.title, site="web", start=position)

    def _vod_source(self, key: tuple, video, position: float, login, dash: bool = False):
        """B 站的这个视频能不能在电脑上直接放原文件（vod.py）：能就是 vod.VodSource（地址已经取好，过期了再取），
        不能（分段的、FLV、HEVC、取地址出错——会员集登录失效之类的原因交给 HLS 那条路照旧说）是 None。
        login：取地址带的 B 站登录（会员剧集）；清晰度最高 720p，登录了的人另有 1080P（hd，走 HLS）。
        dash：页面能用 MediaSource 放分片 MP4。很长的视频 MP4 的索引（moov）太大时改放 DASH（_bili_dash_source）。
        起播提速（bilivod.py）：预取过的地址直接用；看过 moov 的视频记着走哪条路，不再看第二次——moov 太大的
        直接取 DASH，连 MP4 的地址都不取。上游的连接复用（bilidash.BiliDash.opener）。"""
        getter = getattr(self.clients.get("bilibili"), "vod_media", None)
        if getter is None or self.vod is None:
            return None
        fetch = (lambda: getter(video.bvid, login=login)) if login is not None else (lambda: getter(video.bvid))
        plays = self.biliplays
        cache_key = ("mp4", video.bvid, bilivod.who(login))
        headers = (("Referer", BILIBILI_REFERER), ("User-Agent", BILIBILI_UA))
        length = float(video.duration or 0)
        long_dash = dash and self.bilidash is not None
        known = plays.moov(video.bvid) if plays is not None else None
        tried_dash = False
        if long_dash and known is not None and known > vod.MOOV_MAX and length >= vod.MOOV_CHECK_S:
            tried_dash = True
            found = self._bili_dash_source(key, video, position, login, headers, known)
            if found is not None:
                return found
        try:
            info, age = plays.get(cache_key, fetch) if plays is not None else (fetch(), 0.0)
        except SourceError as error:
            self.log(f"在电脑上点播 {video.bvid} 取不到原文件（{watch_pc.explain('bilibili', str(error))}），转 HLS")
            return None
        reason = vod.playable(info)
        if reason:
            self.log(f"在电脑上点播 {video.bvid}：{reason}，转 HLS")
            return None
        opener = self.bilidash.opener(lambda request, timeout: self.vod.opener(request, timeout)) \
            if self.bilidash is not None else None
        length = float(video.duration or info.get("duration") or 0)
        if long_dash and not tried_dash and length >= vod.MOOV_CHECK_S:
            moov = known if known is not None else vod.probe_moov(vod.media_of(info), headers, opener)
            if known is None and plays is not None:
                plays.remember_moov(video.bvid, moov)
            if moov > vod.MOOV_MAX:
                found = self._bili_dash_source(key, video, position, login, headers, moov)
                if found is not None:
                    return found

        def resolve() -> vod.Media:
            if plays is not None:
                plays.forget(cache_key)
            again = fetch()
            why = vod.playable(again)
            if why:
                raise vod.NotPlayable(why)
            return vod.media_of(again)

        return vod.VodSource(key, resolve=resolve, headers=headers,
                             label=video.title, site="bilibili", start=position,
                             duration=float(video.duration or info.get("duration") or 0), first=vod.media_of(info),
                             quality="720p", hd=login is not None, opener=opener,
                             refresh_s=max(60.0, vod.URL_REFRESH_S - age))

    def _bili_dash_source(self, key: tuple, video, position: float, login, headers: tuple, moov: int):
        """很长的 B 站视频按 DASH 放（bilidash.py）：vod.VodSource，取不到 DASH、没有 H.264 时 None（照旧放 MP4）。"""
        getter = getattr(self.clients.get("bilibili"), "vod_dash", None)
        if getter is None:
            return None
        fetch = (lambda: getter(video.bvid, login=login)) if login is not None else (lambda: getter(video.bvid))
        plays = self.biliplays
        cache_key = ("dash", video.bvid, bilivod.who(login))
        try:
            info = plays.get(cache_key, fetch)[0] if plays is not None else fetch()
        except SourceError as error:
            self.log(f"在电脑上点播 {video.bvid}：MP4 的索引有 {moov >> 20} MB，DASH 取不到"
                     f"（{watch_pc.explain('bilibili', str(error))}），照旧放 MP4")
            return None
        if not info:
            self.log(f"在电脑上点播 {video.bvid}：MP4 的索引有 {moov >> 20} MB，没有能放的 DASH，照旧放 MP4")
            return None
        self.log(f"在电脑上点播 {video.bvid}：MP4 的索引有 {moov >> 20} MB，改放 DASH（{bilidash.label(info)}）")

        def fresh() -> dict:
            if plays is not None:
                plays.forget(cache_key)
            return fetch()

        return self.bilidash.source(key, video, position, info, fresh, headers, hd=login is not None)

    def bili_prefetch(self, caller: Caller, body: dict) -> dict:
        """POST /api/bili/prefetch {ids: [BV 号, …]}：电脑版鼠标停在 B 站视频的卡片上时，先把地址取好（bilivod.py：
        只取地址，不取视频的字节；排队、每分钟有上限，不耽误真正的起播）。没开在电脑上看（云端）404。"""
        if self.watch is None:
            raise NotFound("watch")
        ids = body.get("ids")
        if caller.guest or caller.user is None or not isinstance(ids, list) \
                or not 0 < len(ids) <= bilivod.PREFETCH_IDS_MAX \
                or not all(isinstance(v, str) and bilivod.ID.match(v) for v in ids):
            return {"ok": False, "error": "请求格式不对"}
        if self.bili_prefetcher is None or getattr(self.clients.get("bilibili"), "vod_media", None) is None:
            return {"ok": True, "off": True, "queued": 0}
        # Prefetcher 的第二个参数本来是清晰度，这里放的是谁要的（按他的 B 站登录取，起播时才对得上缓存）。
        return {"ok": True, "queued": self.bili_prefetcher.want(ids, str(caller.user))}

    def _bili_prefetch_one(self, vid: str, user: str) -> None:
        """预取一个（bilivod.Plays.prefetch）：记着要放 DASH 的取 DASH，别的取 html5 的 MP4；BV 号顺带取视频信息
        （投到电脑时的标题、选集也用上）。取不到只记一行（不带地址）。"""
        client = self.clients.get("bilibili")
        plays = self.biliplays
        if client is None or plays is None:
            return
        login = self.bili_login(int(user)) if user.isdigit() else None
        moov = plays.moov(vid)
        try:
            if moov is not None and moov > vod.MOOV_MAX and getattr(client, "vod_dash", None) is not None:
                getter = client.vod_dash
                kind = "dash"
            else:
                getter = client.vod_media
                kind = "mp4"
                if vid.startswith("BV") and "/" not in vid and getattr(client, "video", None) is not None:
                    client.video(vid)
            plays.prefetch((kind, vid, bilivod.who(login)),
                           (lambda: getter(vid, login=login)) if login is not None else (lambda: getter(vid)))
        except SourceError as error:
            self.log(f"B 站预取 {vid} 没成：{watch_pc.explain('bilibili', str(error))[:120]}")

    def _yt_vod_on(self) -> bool:
        """YouTube 能在电脑上点播：本机模式（地址绑的是这台电脑经代理的出口；用 cstone 节点时地址绑的是 cstone，
        这里取不了），开着在电脑上看，节点认 /yt/formats（旧节点 404，见 ytvod.py）。"""
        client = self.clients.get("youtube")
        return self.ytvod is not None and getattr(self, "youtube_kind", "") == "local" \
            and getattr(client, "formats", None) is not None

    def _yt_vod_source(self, key: tuple, video, position: float, prefer):
        """YouTube 的这个视频在电脑上点播（ytvod.py）：DASH（页面能用 MediaSource 时）或 360p 的合体文件，
        vod.VodSource；放不了、节点太旧、取地址出了别的错时 None（照旧走节点的流 → HLS，由那条路说原因）；
        视频本身看不了（删了、私享）时是原因（字符串），不用再让 HLS 那条路白跑一次 yt-dlp。"""
        if not self._yt_vod_on():
            return None
        try:
            return self.ytvod.source(key, video, position, getattr(prefer, "yt", ytvod.DEFAULT_QUALITY),
                                     dash=getattr(prefer, "dash", False))
        except SourceError as error:
            if getattr(error, "reason", "") == "unsupported":
                self.log("在电脑上点播 YouTube：节点太旧（没有 /yt/formats），转 HLS")
                return None
            if error.permanent:
                return "这个 YouTube 视频看不了（删了、私享或者有地区限制）"
            self.log(f"在电脑上点播 YouTube {video.bvid} 取不到地址（{watch_pc.explain('youtube', str(error))}），转 HLS")
            return None

    def _yt_video(self, vid: str):
        """投到电脑的 YouTube 视频的标题、时长：能在电脑上点播时从 ytvod 取地址的结果里拿（Video），不另问节点的
        /yt/info——预取过的马上就有（节点自己的缓存只留半小时，过了 /yt/info 就要再跑一次 yt-dlp，这里留到地址
        快过期）；没取过时这一次取地址起播也要用，信息、地址只跑一次 yt-dlp。不能点播、节点太旧时 None（照旧问
        /yt/info）；取不到抛 SourceError，和 /yt/info 一样。"""
        if not self._yt_vod_on():
            return None
        try:
            info = self.ytvod.resolver.resolve(vid)
        except SourceError as error:
            if getattr(error, "reason", "") == "unsupported":
                return None
            raise
        try:
            return Video(bvid=vid, title=str(info.get("title") or ""), duration=int(info.get("duration") or 0),
                         pubdate=0, site="youtube")
        except (TypeError, ValueError):
            return None

    def yt_prefetch(self, caller: Caller, body: dict) -> dict:
        """POST /api/yt/prefetch {ids: [视频 id, …], q}：电脑版先替看得见的、鼠标停住的 YouTube 视频取好地址
        （ytvod.Prefetcher；不耽误真正的播放）。没开在电脑上看（云端）404；不是本机模式时 off 为真，页面就不再发。"""
        if self.watch is None:
            raise NotFound("watch")
        ids = body.get("ids")
        if caller.guest or caller.user is None or not isinstance(ids, list) \
                or not 0 < len(ids) <= ytvod.PREFETCH_IDS_MAX \
                or not all(isinstance(v, str) and youtube_links._ID.match(v) for v in ids):
            return {"ok": False, "error": "请求格式不对"}
        if not self._yt_vod_on():
            return {"ok": True, "off": True, "queued": 0}
        quality = body.get("q") if body.get("q") in ytvod.QUALITIES else ytvod.DEFAULT_QUALITY
        return {"ok": True, "queued": self.ytvod.prefetch(ids, quality)}

    def _live_source(self, cid: str):
        """全局频道表（main_channels）里的直播台：地址和 User-Agent；不在表里的是原因（字符串）。"""
        lines = watch_pc.live_lines(self.main_channels, cid)
        if not lines:
            return "找不到这个台的地址"
        url, agent = lines[0]
        name = next((n for c, n in channel_groups.read_table(self.main_channels) if c == cid), cid)
        # 直播源自己就按实时的速度给，不加 -re：加了以后源每停一下（咪咕这类几秒一段的 HLS 常有）ffmpeg 只按
        # 1.05 倍追，产出越来越落后，电脑上几秒卡一下。
        # 有备用线路（server/routes.py）时一路里按顺序换线路（watch.WatchStream），上次好用的先试。
        return watch_pc.Source(watch_pc.live_key(cid, lines), url=url, user_agent=agent, label=name, paced=False,
                               routes=tuple(lines))

    # ---- 在电脑上看：直接看一个台（不经小电视） ----

    @staticmethod
    def _pc_slot(caller: Caller, viewer: str) -> str:
        """直接看时这个页面占的位置：同一个页面换台只占一路；令牌绑的就是它（watch.WatchService）。"""
        return f"pc{caller.user}-{viewer}"

    def _pc_position(self, cursor: dict) -> float:
        """电脑上看到了哪里：播放器报过的位置（watch_progress、跳转的目标）；没报过时估计：
        这一路的起点 + 转出来的秒数 − 播放器落后的那几秒。"""
        if cursor.get("position") is not None:
            return max(0.0, float(cursor["position"]))
        stream = cursor.get("stream")
        if isinstance(stream, (vod.VodSession, _LibraryPlay)) or cursor.get("site") == "library":
            # 点播、片库：播放器还没报过，就是起播的地方（片库经 watch.py 放的那一路跑在播放器前面，不能按出了多少段算）。
            return max(0.0, float(cursor["offset"]))
        produced = stream.window.total_s if stream is not None else 0.0
        return max(0.0, cursor["offset"] + produced - PC_BEHIND_S)

    def youtube_proxy(self) -> str:
        """本机模式的 YouTube 代理（「设置 → YouTube」，config.toml）：YouTube 缩略图经它取；别的情况为空串。"""
        if getattr(self, "youtube_kind", "") != "local" or getattr(self, "selfhost_data", None) is None:
            return ""
        try:
            config, _ = ytsettings._config(self)
        except Exception:  # noqa: BLE001 —— 读不了设置就直连，缩略图取不到也只是用占位图
            return ""
        return config.youtube_proxy or ""

    def forget_home(self, caller: Caller) -> None:
        with self._home_lock:
            self._home_cache.pop(caller.key, None)
            stale = [k for k in self._home_cache if isinstance(k, tuple) and len(k) == 2 and k[0] == caller.key]
            for k in stale:
                self._home_cache.pop(k, None)

    def clear_home_cache(self) -> None:
        with self._home_lock:
            self._home_cache.clear()

    def pc_sync(self, user: int | None) -> None:
        """把这个用户电脑上每一路看到的位置记进 pc-progress.json（变化不大时不写）。"""
        if self.pc_progress is None or user is None:
            return
        for (who, key), cursor in list(self._pc_cursor.items()):
            if who != user:
                continue
            record = {k: v for k, v in cursor.items() if k not in ("stream", "offset", "position", "bvid")}
            record.update(channel=key if key[:2] in channel_groups.RELAY_PREFIXES else "cast", bvid=cursor["bvid"],
                          position=round(self._pc_position(cursor), 1))
            self.pc_progress.put(user, key, record)

    def _pc_saved(self, user: int | None, key: str, bvid: str | None = None) -> dict | None:
        """pc-progress.json 里这个台（或视频）上次在电脑上看到的地方；bvid 给了就要对得上。"""
        if self.pc_progress is None or user is None:
            return None
        found = self.pc_progress.get(user, key)
        if found is None or (bvid is not None and found.get("bvid") != bvid):
            return None
        return found

    def _pc_page(self, caller: Caller, body: dict):
        """(这个页面正在直接看的那一项的键, 它的进度游标)；没有时 (None, None)。sid 给了就要是那一路：
        刚换了一集、跳转过的页面，晚到的旧报告不能记到新的那一集上。"""
        viewer = body.get("viewer")
        if not isinstance(viewer, str) or not _VIEWER.match(viewer):
            return None, None
        key = self._pc_pages.get((caller.user, viewer))
        cursor = self._pc_cursor.get((caller.user, key)) if key else None
        if cursor is None:
            return None, None
        sid = body.get("sid")
        stream = cursor.get("stream")
        if sid is not None and (stream is None or stream.sid != sid):
            return None, None
        return key, cursor

    def _pc_report(self, caller: Caller, body: dict) -> bool:
        """播放器报的位置（position，视频里的秒数）和放完了没有（ended）：记进游标，放完或快放完的那一集记进
        「电脑上看完了」（done）。从不碰小电视的进度和「看过」。"""
        key, cursor = self._pc_page(caller, body)
        if cursor is None:
            return False
        position = _seconds(body.get("position"))
        if not cursor.get("duration") and cursor.get("site") == "library":
            # 片库的视频服务器不知道多长：播放器读到文件的时长后跟着进度一起报。
            length = _seconds(body.get("duration"))
            if isinstance(length, float) and length > 0:
                cursor["duration"] = round(length, 1)
        duration = float(cursor.get("duration") or 0)
        if isinstance(position, float):
            cursor["position"] = min(position, duration) if duration else position
        ended = body.get("ended") is True
        if ended and duration:
            cursor["position"] = duration
        near = duration and float(cursor.get("position") or 0) >= duration - min(home.PROGRESS_END_S, duration * 0.1)
        if (ended or near) and self.pc_progress is not None:
            self.pc_progress.mark_done(caller.user, key, cursor["bvid"])
        return True

    def watch_progress(self, caller: Caller, body: dict) -> dict:
        """POST /api/watch/progress {viewer, sid, position, ended?}：电脑上的播放器每 10 秒左右报一次看到哪里。"""
        if self.watch is None:
            raise NotFound("watch")
        if caller.guest or caller.user is None:
            return {"ok": False, "error": "请求格式不对"}
        if not self._pc_report(caller, body):
            return {"ok": False, "error": "这个页面现在没有在电脑上看视频"}
        self._pc_history(caller, body, final=body.get("ended") is True)
        self._library_near_end(caller, body)
        session = self.vod.get(self._pc_slot(caller, body["viewer"])) if self.vod is not None else None
        if session is not None:
            session.touch()        # 点播暂停着时浏览器不取数据：页面报进度就是还在看
        self.pc_sync(caller.user)
        if body.get("ended") is True:
            self.forget_home(caller)
        return {"ok": True}

    def _library_near_end(self, caller: Caller, body: dict) -> None:
        """在电脑上放片库的一集快放完了：预读下一集的开头（librarypre.py）。"""
        library = getattr(self, "library", None)
        key = self._pc_pages.get((caller.user, body.get("viewer")))
        if library is None or not isinstance(key, str) or not key.startswith("lib:"):
            return
        cursor = self._pc_cursor.get((caller.user, key)) or {}
        position = body.get("position")
        if isinstance(position, (int, float)) and not isinstance(position, bool):
            library.pre.near_end(key[4:], float(position), float(cursor.get("duration") or 0))

    def library_preread(self, caller: Caller, body: dict) -> dict:
        """POST /api/library/preread {id} 或 {show}：电脑版打开了片库的详情页，先把「播放」会放的那一段（这个人上次
        看到的地方，没看过从头）下到本机（librarypre.py），点下去少等。剧（show 是剧的键）挑这个人最近看的那一集
        （看完了是下一集，没看过是第一集，librarypre.PreRead.pick）。只给登录的家里人；没有片库、不是网盘上的、
        直接放原文件的不读（queued 为假）。剧的详情页另外把这部剧还没有分集封面的各集排到截封面的最前面。"""
        library = library_api.wired(self)
        iid, show = body.get("id"), body.get("show")
        if caller.guest or caller.user is None:
            return {"ok": False, "error": "请求格式不对"}
        if isinstance(show, str) and re.fullmatch(r"[0-9a-f]{12}", show):
            if library is None:
                raise NotFound("library")
            library.thumbs.bump(show)               # 这部剧还没有分集封面的排到最前面（librarythumb.py）
            iid = library.pre.pick(caller.user, show)
            if iid is None:
                return {"ok": True, "queued": False}
        elif not isinstance(iid, str) or not re.fullmatch(r"[0-9a-f]{16}", iid):
            return {"ok": False, "error": "请求格式不对"}
        if library is None:
            raise NotFound("library")
        return {"ok": True, "queued": library.pre.want(iid, library.pre.resume_at(caller.user, iid), "detail")}

    def library_history_remove(self, caller: Caller, body: dict) -> dict:
        """POST /api/library/history/remove {id} 或 {all: true}：片库的播放历史删一条 / 清空（library.history_remove）。
        只给登录的家里人；没有片库（云端）404。"""
        if caller.guest or caller.user is None:
            return {"ok": False, "error": "请求格式不对"}
        if library_api.wired(self) is None:
            raise NotFound("library")
        return library_api.history_remove(self, caller, body)

    def library_started(self, caller: Caller, body: dict) -> dict:
        """POST /api/library/started {id, wait_ms, speed, rate, rushed}：电脑上片库的一集出画面了，页面报等了多久
        （wait_ms）、取段的速度（speed：每秒墙钟取到几秒视频，不知道时 0）、码率（rate：字节 / 秒）、是不是按了「先放」。
        记一行日志：下次说「起播慢」时看得出是网盘慢、片子码率高，还是开头没预读过。"""
        library = library_api.wired(self)
        iid = body.get("id")
        if caller.guest or caller.user is None or not isinstance(iid, str) or not re.fullmatch(r"[0-9a-f]{16}", iid):
            return {"ok": False, "error": "请求格式不对"}
        item = library.item(iid) if library is not None else None
        if item is None:
            return {"ok": True}

        def number(key: str, cap: float) -> float:
            value = body.get(key)
            return min(cap, max(0.0, float(value))) if isinstance(value, (int, float)) and not isinstance(value, bool) else 0.0

        wait, speed, rate = number("wait_ms", 3_600_000) / 1000, number("speed", 1000), number("rate", 1e9)
        need = rate * 8 / 1e6
        parts = [f"等了 {wait:.1f} 秒出画面"]
        if need:
            parts.append(f"片子 {need:.0f} Mbit/s")
            if speed:
                parts.append(f"网盘约 {speed * need:.0f} Mbit/s（{speed:.1f} 倍）")
        pre = library.pre.last(iid)
        parts.append("开头预读过" if pre else "开头没预读过")
        if body.get("rushed") is True:
            parts.append("按了「先放」")
        self.log(f"片库起播：「{library._full_name(item)}」" + "，".join(parts))
        return {"ok": True}

    def library_playdiag(self, caller: Caller, body: dict) -> dict:
        """POST /api/library/playdiag {id, events: [...]}：电脑上放片库的片子时页面攒的播放诊断（console.js 的 playDiag）：
        gap（播放器跳过了缓冲里的空档：gap 秒、ranges 缓冲的几截）、jump（位置突然多走了 extra 秒）、dropped（10 秒里
        丢了 n 帧，共 of 帧）、stall（卡住等了 secs 秒）、subs（取字幕出错了：why，接连第 fails 次，过一会儿再试）、nudge（画面卡住不动、缓冲里却有数据：第 n 次出手，how 是往前推 step 秒 / 重排画面 / 往前跳，rs、seeking、big 是当时的
        readyState、在不在跳转、放没放大）、unstuck（那一阵过去了：卡了 secs 秒、试到第 n 次、moved 走起来了没、resized 中间放大缩小过没）。每条记一行日志（至多 PLAYDIAG_LOG 行，多的合成一句），
        「偶尔跳一下」时看得出是哪一种、在片子的哪儿。"""
        library = library_api.wired(self)
        iid, events = body.get("id"), body.get("events")
        if caller.guest or caller.user is None or not isinstance(iid, str) or not re.fullmatch(r"[0-9a-f]{16}", iid) \
                or not isinstance(events, list):
            return {"ok": False, "error": "请求格式不对"}
        item = library.item(iid) if library is not None else None
        if item is None:
            return {"ok": True}

        def num(row: dict, key: str, cap: float = 1e6) -> float:
            value = row.get(key)
            return min(cap, max(0.0, float(value))) if isinstance(value, (int, float)) and not isinstance(value, bool) else 0.0

        def clock(seconds: float) -> str:
            seconds = int(seconds)
            return f"{seconds // 3600}:{seconds // 60 % 60:02d}:{seconds % 60:02d}" if seconds >= 3600 \
                else f"{seconds // 60}:{seconds % 60:02d}"

        lines = []
        for row in events[:PLAYDIAG_MAX]:
            if not isinstance(row, dict):
                continue
            kind, at = row.get("kind"), clock(num(row, "at"))
            if kind == "gap":
                ranges = [r for r in (row.get("ranges") or [])[:4] if isinstance(r, list) and len(r) == 2
                          and all(isinstance(x, (int, float)) and not isinstance(x, bool) for x in r)]
                held = " ".join(f"{clock(max(0, a))}–{clock(max(0, b))}" for a, b in ranges)
                lines.append(f"{at} 跳过了 {num(row, 'gap', 600):.2f} 秒的空档" + (f"（缓冲 {held}）" if held else ""))
            elif kind == "jump":
                lines.append(f"{at} 位置突然往前多走了 {num(row, 'extra', 600):.2f} 秒")
            elif kind == "dropped":
                lines.append(f"{at} 前 10 秒丢了 {int(num(row, 'n'))} 帧（共 {int(num(row, 'of'))} 帧）")
            elif kind == "stall":
                lines.append(f"{at} 卡住等数据 {num(row, 'secs', 3600):.1f} 秒")
            elif kind == "nudge":
                how = row.get("how") if row.get("how") in STUCK_HOW else "nudge"
                state = [f"readyState {int(num(row, 'rs', 4))}"] if "rs" in row else []
                state += ["在跳转中"] * bool(num(row, "seeking", 1)) + ["放大着"] * bool(num(row, "big", 1))
                did = STUCK_HOW[how].format(step=num(row, "step", 60))
                lines.append(f"{at} 画面卡住不动（缓冲里有数据{'，' + '，'.join(state) if state else ''}），{did}（第 {int(num(row, 'n', 99))} 次）")
            elif kind == "unstuck":
                tail = "，中间放大或缩小过" if num(row, "resized", 1) else ""
                lines.append(f"{at} 卡了 {num(row, 'secs', 3600):.1f} 秒，试到第 {int(num(row, 'n', 99))} 次"
                             + ("又走起来了" if num(row, "moved", 1) else "停下了（暂停或关了）") + tail)
            elif kind == "subs":
                why = str(row.get("why") or "")[:20]
                lines.append(f"{at} 取字幕出错（{why}），第 {int(num(row, 'fails', 99))} 次，过一会儿再试")
        name = library._full_name(item)
        for line in lines[:PLAYDIAG_LOG]:
            self.log(f"片库播放诊断：「{name}」{line}")
        if len(lines) > PLAYDIAG_LOG:
            self.log(f"片库播放诊断：「{name}」另有 {len(lines) - PLAYDIAG_LOG} 条（同一类的多半是同一个原因）")
        return {"ok": True}

    def watch_stop(self, caller: Caller, viewer, body: dict | None = None) -> dict:
        """页面上点了「关闭」：马上停掉这个页面直接看的那一路（跟随小电视的那一路是全家共用的，等它自己空闲停）。
        body 里带着 sid 和 position 时先记下看到的地方（关页面时也发，keepalive）。"""
        if self.watch is None:
            raise NotFound("watch")
        if caller.guest or caller.user is None or not isinstance(viewer, str) or not _VIEWER.match(viewer):
            return {"ok": False, "error": "请求格式不对"}
        if body and body.get("position") is not None:
            if self._pc_report(caller, body):
                self._pc_history(caller, body, final=True)
        self.pc_sync(caller.user)
        self._pc_pages.pop((caller.user, viewer), None)
        self.forget_home(caller)
        stopped = self.vod.close(self._pc_slot(caller, viewer)) if self.vod is not None else False
        return {"ok": True, "stopped": self.watch.close(self._pc_slot(caller, viewer)) or stopped}

    def watch_warm(self, caller: Caller, body: dict) -> dict:
        """POST /api/watch/warm {channels: [台 id, …]}：电脑上看直播时，先把接下来可能换到的直播台转起来
        （上一台、下一台，鼠标停在哪个台上），换过去时马上有画面（watch.WatchService.warm）。至多两个台，
        只认全局频道表里的直播台；没开预热时 off 为真，页面就不再问。"""
        if self.watch is None:
            raise NotFound("watch")
        if caller.guest or caller.user is None:
            return {"ok": False, "error": "请求格式不对"}
        channels = body.get("channels")
        if not isinstance(channels, list) or len(channels) > 2 or \
                not all(isinstance(c, str) and c for c in channels):
            return {"ok": False, "error": "请求格式不对"}
        if not self.watch.warm_max:
            return {"ok": True, "off": True, "warm": {}}
        table_ids = {c for c, _ in channel_groups.read_table(self.main_channels)} \
            if self.main_channels is not None else set()
        done = {}
        for cid in dict.fromkeys(channels):
            if cid not in table_ids or _relay_channel(cid) or cid == table.CAST_ID:
                done[cid] = "live"
                continue
            source = self._live_source(cid)
            done[cid] = source if isinstance(source, str) else self.watch.warm(caller.user, source)
        return {"ok": True, "warm": done}

    def watch_prepare(self, caller: Caller, body: dict) -> dict:
        """POST /api/watch/prepare {channels: [台 id, …], visible: [台 id, …], hover: 台 id}：直播页上这一组台，先在
        后台把跳转和主列表走一遍（watch.WatchService.prepare，不起 ffmpeg），点下去时起播少等几秒。只认全局频道表里
        的直播台，channels、visible 各至多 watch.PREPARE_MAX 个。先后（watch.prepare_order）：鼠标停着的台（hover），
        窗口里看得见的（visible），再是 channels 里其余的；一轮至多 watch.PREPARE_ROUND 个，回答里的 ids 是这一轮
        解析了（或者还新）的台，later 是排不上的（页面过一会儿再要）。"""
        if self.watch is None:
            raise NotFound("watch")
        if caller.guest or caller.user is None:
            return {"ok": False, "error": "请求格式不对"}
        channels = body.get("channels")
        visible = body.get("visible") or []
        hover = body.get("hover") or None
        if not isinstance(channels, list) or len(channels) > watch_pc.PREPARE_MAX or \
                not all(isinstance(c, str) and c for c in channels) or \
                not isinstance(visible, list) or len(visible) > watch_pc.PREPARE_MAX or \
                not all(isinstance(c, str) and c for c in visible) or \
                not (hover is None or isinstance(hover, str)):
            return {"ok": False, "error": "请求格式不对"}
        table_ids = {c for c, _ in channel_groups.read_table(self.main_channels)} \
            if self.main_channels is not None else set()
        sources = []
        for cid in watch_pc.prepare_order(channels, visible, hover):
            if cid in table_ids and not _relay_channel(cid) and cid != table.CAST_ID:
                source = self._live_source(cid)
                if not isinstance(source, str):
                    sources.append(source)
        return {"ok": True, **self.watch.prepare(sources)}

    def watch_direct(self, caller: Caller, device: str | None, body: dict, *, session_id: str = "") -> dict:
        """电脑版「在电脑上看」一个台，不经小电视（没有小电视、小电视没在线、或者只想在电脑上看）。

        body：viewer（页面编号）和下面之一——
          channel：台 id。直播台要在全局频道表里；UP 主、剧集只能是自己订阅的（点名了别人的设备时
                   不行：那台的频道表是主人的订阅）；cast 是点名设备的投屏位，没有设备时是自己最近投到电脑的。
                   UP 主、剧集再可以带 episode（第几集 / 第几个，从 1 数）或 step（1 下一个，−1 上一个）。
          url：视频链接，投到电脑（记进自己的投屏历史，不动任何设备的投屏位）。多 P 视频、合集、番剧、
               YouTube 播放列表可以带 part（第几集，从 1 数）；不带时是链接里的 ?p= / 那一集，或者上次看到的那一集。
          video：{"site", "id"}，投屏历史里的一条，在电脑上重播（也可以带 part）。
        再可以带 start（从第几秒起：跳转、「从头播放」是 0）：同一个片源也重起一路；直播台可以带 route（第几条线路，
        从 0 数）：先试这条，起不来照常换别的，放起来了就记成好用的那条。回答里几条线路的直播台有 routes（几条）、
        route（现在放第几条）和 lines（每条的 ms / bad，频道表的顺序）。
        进度：UP 主、剧集从电脑上次看到的地方起，没有时从小电视下次会播的地方起（只读）；之后电脑上的进度另记
        （_pc_cursor，播放器报的位置，pc-progress.json），不标看过、不存进小电视——小电视的剧集不会因为在电脑上看了
        而往后推。回答里的 parts 是选集用的各集（电脑上看完了的打 ✓），resume 是接着上次看的地方起的秒数。
        """
        if self.watch is None:
            raise NotFound("watch")
        if caller.guest or caller.user is None:
            return {"ok": False, "error": "访客不能在电脑上看，请用家里人的账号登录"}
        kr = _kids_restriction(self, caller)
        if kr["enabled"]:
            if kr["limit_reached"]:
                return {"ok": False, "error": "今日观影时长已达上限"}
            if body.get("url") is not None:
                return {"ok": False, "error": "儿童模式下不支持外部链接投屏播放"}
        viewer = body.get("viewer")
        if not isinstance(viewer, str) or not _VIEWER.match(viewer):
            viewer = "0"
        start = _seconds(body.get("start"))
        part, route = body.get("part"), body.get("route")
        if start is False or any(v is not None and (not isinstance(v, int) or isinstance(v, bool))
                                 for v in (part, route)) or (route is not None and route < 0):
            return {"ok": False, "error": "请求格式不对"}
        dev = self.find_device(device, caller) if device else None
        account = self._account(caller)
        self.pc_sync(caller.user)
        prefer = _prefer(body)
        if body.get("library") is not None:
            # caps：页面能不能放 HEVC（MediaSource、<video>）；remux：直接放出了错，要求换一种放法；audio：选定的音轨序号。
            return self._pc_library(caller, viewer, body.get("library"), start, body.get("caps"),
                                    body.get("remux") is True, body.get("why"), body.get("audio"),
                                    session_id=session_id)
        if body.get("bililive") is not None:
            room = str(body.get("bililive") or "").strip()
            title = str(body.get("title") or f"B 站直播 {room}")
            uname = str(body.get("uname") or "B 站直播")
            try:
                stream_url = platlive.bilibili_live_url(room, login=self.bili_login(caller.user))
            except SourceError as error:
                return {"ok": False, "error": str(error)}
            source = watch_pc.Source(
                ("live", f"blive:{room}"),
                url=stream_url,
                user_agent=BILIBILI_UA,
                referer=f"https://live.bilibili.com/{room}",
                paced=False,
                label=title,
                site="bilibili",
            )
            try:
                stream = self.watch.open(self._pc_slot(caller, viewer), source, user=caller.user, keep_old=False)
            except watch_pc.Busy as busy:
                return {"ok": False, "error": self._watch_busy(busy)}
            if self.vod is not None:
                self.vod.close(self._pc_slot(caller, viewer))
            return self._watch_answer(stream, channel=f"blive:{room}", name=uname)
        if body.get("ytlive") is not None:
            vid = str(body.get("ytlive") or "").strip()
            title = str(body.get("title") or f"YouTube 直播 {vid}")
            uname = str(body.get("uname") or "YouTube 直播")
            yt = self.clients.get("youtube")
            if yt is None:
                return {"ok": False, "error": self._youtube_off("YouTube 还没配置好")}
            source = None
            try:
                fmt = yt.formats(vid)
                hls_url = next(
                    (f.get("url") for f in (fmt.get("formats") or [])
                     if isinstance(f, dict) and str(f.get("url") or "").startswith("http")
                     and "m3u8" in str(f.get("protocol") or f.get("ext") or "")),
                    None,
                )
                if hls_url:
                    source = watch_pc.Source(("live", f"ytlive:{vid}"), url=hls_url, paced=False, label=title, site="youtube")
            except Exception:  # noqa: BLE001
                source = None
            if source is None:
                source = watch_pc.Source(("live", f"ytlive:{vid}"), opener=lambda: yt.open(vid, 0), paced=False, label=title, site="youtube")
            try:
                stream = self.watch.open(self._pc_slot(caller, viewer), source, user=caller.user, keep_old=False)
            except watch_pc.Busy as busy:
                return {"ok": False, "error": self._watch_busy(busy)}
            if self.vod is not None:
                self.vod.close(self._pc_slot(caller, viewer))
            return self._watch_answer(stream, channel=f"ytlive:{vid}", name=uname)
        cid, name, extra, meta, key, duration = "cast", table.CAST_LABEL, {}, {}, "", 0
        if body.get("url") is not None or body.get("video") is not None:
            planned = self._pc_cast_item(caller, account, dev, body.get("url"), body.get("video"), part, start,
                                         prefer)
        else:
            cid = body.get("channel")
            if not isinstance(cid, str) or not cid:
                return {"ok": False, "error": "请求格式不对"}
            if cid == table.CAST_ID and dev is None:
                # 没有设备：自己最近投到电脑的那个，和从投屏历史里重播一样（选集、接着上次的地方）。
                with account.lock:
                    latest = dict(account.history[0]) if account.history else None
                if latest is None:
                    return {"ok": False, "error": "还没有投过视频：到「投屏」页粘贴链接，点「投到电脑」"}
                planned = self._pc_cast_item(caller, account, None, None,
                                             {"site": latest.get("site"), "id": latest.get("id")}, part, start,
                                             prefer)
            elif cid == table.CAST_ID:
                planned = self._pc_cast_channel(dev, caller.user, start, prefer)
            elif _relay_channel(cid):
                if dev is not None and dev.get("owner") != caller.user:
                    return {"ok": False, "error": f"这是{dev['name']}主人订阅的台，在电脑上只能看自己订阅的"}
                planned = self._pc_subscription(caller, account, cid, body, start, prefer)
            elif self.main_channels is not None and \
                    cid in {c for c, _ in channel_groups.read_table(self.main_channels)}:
                source = self._live_source(cid)
                planned = (source, "", {}, {}, 0)
                name = source.label if not isinstance(source, str) else cid
            else:
                return {"ok": False, "error": "没有这个台"}
        if isinstance(planned, str):
            return {"ok": False, "error": planned}
        source, key, extra, meta, duration = planned
        name = extra.pop("_name", name)
        if isinstance(source, str):
            return {"ok": False, "error": source}
        video = source.key[0] == "video"
        native = isinstance(source, vod.VodSource)
        try:
            if native:
                # 点播：这个页面的 HLS（如果有）由 vod.open 关掉；同一个视频接着用同一路，跳转在页面里做。
                stream = self.vod.open(self._pc_slot(caller, viewer), source, user=caller.user)
            else:
                if self.vod is not None:
                    self.vod.close(self._pc_slot(caller, viewer))
                # keep_old：这个页面刚才在看的直播台再转一会儿，换回来马上有画面（开了预热时，watch.py）。
                # route：直播台在播放器头上选了第几条线路（从 0 数），这一次先试它（watch.WatchService.open）。
                stream = self.watch.open(self._pc_slot(caller, viewer), source, user=caller.user,
                                         restart=video and start is not None, keep_old=True, route=route)
        except watch_pc.Busy as busy:
            return {"ok": False, "error": self._watch_busy(busy)}
        begin = source.start if native else stream.source.start
        why = body.get("why")
        reason = RESTART_WHY.get(why) if isinstance(why, str) and video else None
        if reason:
            # 页面重起了这一路（跳转、中转那边没有了、暂停太久、重连……）：和片库一样说为什么、从哪起。
            at = int(begin or 0)
            clock = f"{at // 3600}:{at // 60 % 60:02d}:{at % 60:02d}" if at >= 3600 else f"{at // 60}:{at % 60:02d}"
            self.log(f"在电脑上看「{source.label or name}」重起了（{reason}，从 {clock} 起）")
        if key and video:
            cursor = self._pc_cursor.get((caller.user, key))
            if cursor is None or cursor.get("stream") is not stream:
                self._pc_cursor[(caller.user, key)] = {"bvid": source.key[3], "offset": begin,
                                                       "stream": stream, **meta}
                if start is not None:
                    self._pc_cursor[(caller.user, key)]["position"] = begin
                self.pc_sync(caller.user)
            self._pc_pages[(caller.user, viewer)] = key
        else:
            self._pc_pages.pop((caller.user, viewer), None)
        if video:
            extra.setdefault("video", {"site": source.key[2], "id": source.key[3]})
        return {"channel": cid, "name": name,
                **self._watch_answer(stream, duration, start=source.start if native else None), **extra}

    def _pc_library(self, caller: Caller, viewer: str, iid, start: float | None, caps=None,
                    remux: bool = False, why=None, audio=None, *, session_id: str = "") -> dict:
        """片库里的一个视频在电脑上放（library.py）。先看探测的结果（第一次放时探测，缓存在索引里）和页面报的能力
        （caps）定怎么放（library.plan）：
        - 直接放：浏览器按 Range 取 api/library/file/<id>（同源，带登录的 cookie），不经 vod.py 的那一路；
        - 封装 / 转码：watch.py 的一路（ffmpeg 读只给本机的 /api/library/raw），回答和别的 HLS 一样（mode "hls"），
          跳转时从那里重起（start），时间轴照原样，进度和字幕都按文件里的时间。
        进度和别的视频一样记在 pc-progress.json（键 lib:<id>），继续观看、「接着上次看的地方」照旧；剧集给选集
        （parts，每集带 id）；字幕菜单是 subs（library.Library.subs_view）。"""
        library = library_api.wired(self)
        uid = _pc_user_key(caller)
        hidden = _vault_hidden_hashes_for(self, uid, session_id, all_users=False)
        if hidden and isinstance(iid, str) and vault_mod.is_library_item_hidden(library, hidden, iid):
            return {"ok": False, "error": "内容已隐藏或保险箱已锁定"}
        found = library.item(iid) if library is not None and isinstance(iid, str) else None
        if found is None:
            return {"ok": False, "error": "片库里没有这个视频（可能刚重新扫描过，刷新一下）"}
        if hidden and vault_mod.is_library_item_hidden(library, hidden, found):
            return {"ok": False, "error": "内容已隐藏或保险箱已锁定"}
        kr = _kids_restriction(self, caller)
        if kr["enabled"]:
            if kr["limit_reached"]:
                return {"ok": False, "error": "今日观影时长已达上限"}
            utags = self.libtags.user_map(uid) if self.libtags is not None else None
            probe = found
            if not found.get("category") and callable(getattr(library, "_infer_category", None)):
                folder = str(found.get("folder") or str(found.get("path") or "").rpartition("/")[0])
                if library._infer_category(str(found.get("kind") or ""), None, folder) == "anime":
                    probe = dict(found, category="anime")
            if not kids_mod.kids_allows_item(library, probe, kr["allowed_tags"], user_tags=utags):
                return {"ok": False, "error": "儿童模式下不允许播放该内容"}
        media = library.with_order(found["id"], library.media_of(found["id"]))
        remote = library.remote(found)
        audio_idx = audio if isinstance(audio, int) and not isinstance(audio, bool) and audio >= 0 else None
        decision = library_api.plan(media, found.get("ext") or "", caps, remote=remote, remux=remux, audio=audio_idx)
        if decision["how"] == "none":
            return {"ok": False, "error": decision["note"]}
        slot = self._pc_slot(caller, viewer)
        if self.vod is not None:
            self.vod.close(slot)
        key = "lib:" + found["id"]
        cursor = self._pc_cursor.get((caller.user, key))
        saved = self._pc_saved(caller.user, key)
        duration = float((cursor or {}).get("duration") or (saved or {}).get("duration") or 0) \
            or round(float((media or {}).get("dur") or 0), 1)
        offset = self._pc_position(cursor) if cursor is not None else float((saved or {}).get("position") or 0)
        if start is not None:
            offset = _clamp(start, duration) if duration else max(0.0, start)
        elif home.finished(offset, duration, found["id"] in ((saved or {}).get("done") or [])):
            # 看完了的（离结尾不到 PROGRESS_END_S 秒，或记过看完了、没再重看）从头放：片库的播放历史上标「看完了」的
            # 点下去就是从头，和 home.finished 一个规则。
            offset = 0.0
        parts = library.play_parts(found)
        # 剧名 / 片名：对上豆瓣的用豆瓣的（library.shown）。
        show = name = library.shown(found)["name"] or found["title"]
        label = found["title"] if found.get("kind") == "episode" else name
        if decision["how"] == "direct":
            self.watch.close(slot)
            play = _LibraryPlay(secrets.token_hex(8))
            answer = {"ok": True, "sid": play.sid, "title": label, "kind": "video", "mode": "vod",
                      "url": f"api/library/file/{found['id']}", "start": round(offset, 1), "duration": int(duration),
                      "seekable": True}
        else:
            source = library.watch_source(found, media, decision, offset, label)
            try:
                # 每次都重起一路（跳转、从头放、换一集）：从 offset 那一秒起，时间轴照原样。
                play = self.watch.open(slot, source, user=caller.user, restart=True)
            except watch_pc.Busy as busy:
                return {"ok": False, "error": self._watch_busy(busy)}
            answer = self._watch_answer(play, duration)
        reason = RESTART_WHY.get(why) if isinstance(why, str) else None
        at = f"{int(offset) // 3600}:{int(offset) // 60 % 60:02d}:{int(offset) % 60:02d}" if offset >= 3600 \
            else f"{int(offset) // 60}:{int(offset) % 60:02d}"
        self.log(f"在电脑上放片库的「{found['title']}」：{decision['note']}" + (f"（{reason}，从 {at} 起）" if reason else ""))
        self._pc_cursor[(caller.user, key)] = {"bvid": found["id"], "offset": offset, "stream": play,
                                               "title": label, "name": name, "duration": duration,
                                               "site": "library"}
        if start is not None:
            self._pc_cursor[(caller.user, key)]["position"] = offset
        self._pc_pages[(caller.user, viewer)] = key
        self.pc_sync(caller.user)
        live = decision["how"] == "remux" and remote
        answer.update(channel="lib", name=name, library=found["id"], kind="video",
                      subs=library.subs_view(found, media, live), subs_url=f"api/library/subs/{found['id']}/")
        audios = library.audio_view(media)
        if len(audios) > 1:
            answer.update(audios=audios, audio=library_api.audio_index(media, decision))
        if start is None and offset > 0:
            answer["resume"] = round(offset, 1)
        if parts is not None:
            # 片库的剧集（library.play_parts、libversions.py）：只列这个版本这一季的各集，按真实集号；n 只是在列表里的
            # 位置，页面显示 ep（第几集）和 count（这个版本这一季收录了几集），从不拿位置当集号、拿文件数当总集数。
            # others 是同一季的别的版本（播放器里切过去看它的各集，点了才换）。
            done = set()
            if self.pc_progress is not None:
                for row in parts["items"] + [x for o in parts["others"] for x in o["items"]]:
                    done |= self.pc_progress.done(caller.user, "lib:" + row["id"])
            for row in parts["items"] + [x for o in parts["others"] for x in o["items"]]:
                row["watched"] = row["id"] in done
                row["duration"] = 0
            for n, row in enumerate(parts["items"], 1):
                row["n"] = n
            current = next(row["n"] for row in parts["items"] if row["id"] == found["id"])
            answer["parts"] = dict(parts, kind="library", name=show, current=current)
            answer["part"] = current
        return answer

    # ---- 投到电脑的视频：多 P、合集、番剧、YouTube 播放列表的选集 ----

    def _pc_cast_item(self, caller: Caller, account: State, dev: dict | None, text, video, part, start,
                      prefer: str | None = None):
        """投到电脑的一项（链接或投屏历史里的一条）：选好放哪一集、从第几秒起。
        返回 (片源, 进度的键, 回答里多给的, 存进度用的, 时长) 或原因。"""
        found = self._pc_cast(account, text, video, caller.user)
        if isinstance(found, str):
            return found
        if found.get("missing") and part is None:
            return EPISODE_MEMBER_HINT if self._vip_login(caller.user) is None else \
                "B 站上这一集现在放不了（可能下架了或要单独付费），可以在选集里挑别的集"
        item, parts = found["item"], found["parts"]
        key = f"v:{item.site}:{item.bvid}"
        saved = self._pc_saved(caller.user, key)
        done = self.pc_progress.done(caller.user, key) if self.pc_progress is not None else set()
        n = 0
        if parts:
            ids = [p.bvid for p in parts]
            asked = part if part is not None else found.get("asked")
            if asked is not None:
                n = asked
            elif saved is not None and saved.get("bvid") in ids:
                # 上次在电脑上看到的那一集；看完了就接着下一集。
                n = ids.index(saved["bvid"]) + 1
                if saved["bvid"] in done and n < len(parts):
                    n += 1
            else:
                n = found["default"]
            if not 1 <= n <= len(parts):
                return f"没有第 {n} 集"
            chosen = parts[n - 1]
        elif part not in (None, 1):
            return f"没有第 {part} 集"
        else:
            chosen = item
        duration = chosen.duration or (saved.get("duration") if saved and saved.get("bvid") == chosen.bvid else 0) or 0
        resumed = start is None and saved is not None and saved.get("bvid") == chosen.bvid \
            and chosen.bvid not in done
        offset = start if start is not None else float(saved.get("position") or 0) if resumed else 0.0
        offset = _clamp(offset, duration)
        if start is None and duration and offset >= duration - 5:
            offset = 0.0
        meta = {"title": chosen.title if parts else item.title, "name": item.title if parts else table.CAST_LABEL,
                "duration": duration, "site": item.site, "item": item.bvid}
        # 继续观看的封面：这一集自己的，没有时用整个视频 / 番剧的（取信息时 B 站顺带给的，只在内存里）。
        cover = home.raw_cover(self, item.site, chosen.bvid, item.bvid)
        if cover:
            meta["cover"] = cover
        extra = {"video": {"site": item.site, "id": item.bvid}}
        if parts:
            meta.update(part=n, total=len(parts), kind=found["kind"], list=found.get("list") or "")
            extra.update(part=n, item_title=item.title,
                         parts=self._parts_answer(found["kind"], found["name"] or item.title, parts, n, done))
        elif found.get("list"):
            meta["list"] = found["list"]
        if start is None and offset > 0:
            extra["resume"] = round(offset, 1)
        whose = dev.get("owner") if dev else None
        source = self._video_source(("video", "pc", chosen.site, chosen.bvid), chosen, offset,
                                    viewer=caller.user, owner=whose, prefer=prefer)
        return source, key, extra, meta, duration

    @staticmethod
    def _parts_answer(kind: str, name: str, videos: list, current: int, done: set) -> dict:
        """选集的列表：{kind, name, current, items: [{n, title, duration, watched}]}；watched 是电脑上看完了的。"""
        return {"kind": kind, "name": name, "current": current,
                "items": [{"n": n, "title": v.title, "duration": int(v.duration or 0), "watched": v.bvid in done}
                          for n, v in enumerate(videos, 1)]}

    def _pc_cast(self, account: State, text, video, user: int | None = None):
        """投到电脑的那一项：{item（记在投屏历史里的那个 Video）, parts（各集，单个视频为空）, kind, name,
        default（默认第几集）, asked（链接里点名的那一集）, list（YouTube 播放列表）} 或原因。
        链接要取视频信息（记进投屏历史）；历史里的一条按 PC_ITEM_KEEP_S 缓存，换集、跳转不再访问网站。"""
        if video is not None:
            if not isinstance(video, dict) or not isinstance(video.get("site"), str) \
                    or not isinstance(video.get("id"), str):
                return "请求格式不对"
            site, vid = video["site"], video["id"]
            entry = account.history_entry(site, vid)
            if entry is None:
                return "历史里没有这个视频"
            if self.clients.get(site) is None:
                hint = websites.hints_of(self).get(vid) if site == "web" else None
                if site == "web" and (hint is not None or websites.is_direct_media_url(vid)):
                    dur = int((hint or {}).get("duration") or 0)
                    if hint is not None and dur < websites.MIN_TRUSTED_HLS_DURATION:
                        dur = websites.ensure_hint_duration(
                            websites.hints_of(self), vid, hint,
                            proxy=websites.proxy_url(self, hint.get("page_url") or vid),
                            library=websites.web_library_of(self),
                        )
                    title_use = (hint or {}).get("title") or entry.get("title", "") or vid
                    item = Video(bvid=vid, title=title_use, duration=dur, pubdate=0, site="web")
                    found = {"item": item, "parts": [], "kind": "", "name": "", "default": 1, "asked": None, "list": ""}
                    self._keep_item(dict(found, asked=None))
                    return found
                return self._youtube_off("YouTube 还没配置好")
            cached = self._pc_items.get((site, vid))
            if cached is not None and self.monotonic() - cached[0] < PC_ITEM_KEEP_S:
                res = dict(cached[1])
                if site == "web" and res["item"].duration < websites.MIN_TRUSTED_HLS_DURATION:
                    hint = websites.hints_of(self).get(vid)
                    if hint is not None:
                        dur = websites.ensure_hint_duration(
                            websites.hints_of(self), vid, hint,
                            proxy=websites.proxy_url(self, hint.get("page_url") or vid),
                            library=websites.web_library_of(self),
                        )
                        if dur != res["item"].duration:
                            res["item"] = Video(bvid=res["item"].bvid, title=res["item"].title,
                                                duration=dur, pubdate=res["item"].pubdate, site="web")
                return res
            saved = self._pc_saved(user, f"v:{site}:{vid}") or {}
            found = self._pc_resolve(site, vid, entry.get("title", ""), playlist=saved.get("list") or "",
                                     user=user, fallback=True)
            self._keep_item(found)
            return dict(found)
        text = text.strip() if isinstance(text, str) else ""
        if not text:
            return "请先粘贴视频链接"
        site = _site_of(text)
        client = self.clients.get(site)
        if client is None:
            direct = websites.safe_url(text) if site == "web" else None
            hint = websites.hints_of(self).get(direct) if direct else None
            if direct and (hint is not None or websites.is_direct_media_url(direct)):
                if hint is not None:
                    info = websites._direct_media_info(
                        direct, title=hint.get("title") or "", thumb=hint.get("thumb") or "",
                        referer=hint.get("referer") or hint.get("page_url") or "",
                        user_agent=hint.get("user_agent") or "", kind=hint.get("kind") or "",
                    )
                else:
                    info = websites.sniff_html_media(direct)
                dur = int((hint or {}).get("duration") or (info or {}).get("duration") or 0)
                if hint is not None and dur < websites.MIN_TRUSTED_HLS_DURATION:
                    dur = websites.ensure_hint_duration(
                        websites.hints_of(self), direct, hint,
                        proxy=websites.proxy_url(self, hint.get("page_url") or direct),
                        library=websites.web_library_of(self),
                    )
                item = Video(bvid=direct, title=str((info or {}).get("title") or direct), duration=dur, pubdate=0, site="web")
                account.remember(item, at=self.clock())
                account.save()
                found = {"item": item, "parts": [], "kind": "", "name": "", "default": 1, "asked": None, "list": ""}
                self._keep_item(dict(found, asked=None))
                return found
            return self._web_off() if site == "web" else self._youtube_off("YouTube 还没配置好，暂时只能看 B 站视频")
        try:
            vid = client.video_id(text)
            playlist = ""
            if site == "youtube":
                getter = getattr(client, "series_id", None)
                playlist = (getter(text) or "") if getter is not None else ""
            if vid is None and site == "bilibili":
                # 番剧的链接（/bangumi/play/ss…、ep…）：一季的各集。
                getter = getattr(client, "series_id", None)
                season = getter(text) if getter is not None else None
                if isinstance(season, str) and season.startswith("ss"):
                    vid = season
            if vid is None and playlist:
                vid = ""
            if vid is None:
                return "看不懂这个链接。请粘贴视频链接（App 里“分享 → 复制链接”）"
            found = self._pc_resolve(site, vid, playlist=playlist, user=user, text=text)
        except SourceError as error:
            self.log(f"投到电脑失败：{error}")
            if site == "web":
                return websites.message_of(error)
            if error.permanent:
                # 番剧、影视剧的链接：要大会员、地区限制分开说（整季都要会员时 series() 说「都要会员」）。
                pgc = site == "bilibili" and (parse_series_link(text) or "")[:2] in ("ss", "ep", "md")
                return (pgc_refusal(error) if pgc else "") or "这个视频放不了（可能已删除、私享或需要会员）"
            return f"{_SITE_NAMES[site].strip()}连不上：检查路由器或代理" if site == "bilibili" \
                else f"{_SITE_NAMES[site].strip()}暂时取不到，请稍后再试"
        item = found["item"]
        account.remember(item, at=self.clock())
        account.save()
        self._keep_item(dict(found, asked=None))
        self.log(f"投到电脑 {_log_id(item)} 《{item.title}》" + (f"（{len(found['parts'])} 集）" if found["parts"] else ""))
        return found

    def _keep_item(self, found: dict) -> None:
        item = found["item"]
        self._pc_items.pop((item.site, item.bvid), None)
        self._pc_items[(item.site, item.bvid)] = (self.monotonic(), dict(found, asked=None, missing=False))
        while len(self._pc_items) > PC_ITEMS_MAX:
            self._pc_items.pop(next(iter(self._pc_items)))

    def _pc_resolve(self, site: str, vid: str, title: str = "", playlist: str = "", user: int | None = None,
                    fallback: bool = False, text: str = "") -> dict:
        """取一个投到电脑的视频的信息和它的各集。fallback：从投屏历史重播时，取不到信息也照放（没有选集、
        不知道时长），和以前一样；分集信息取不到时只是没有选集。"""
        client = self.clients[site]
        found = {"item": None, "parts": [], "kind": "", "name": "", "default": 1, "asked": None, "list": playlist}
        if site == "bilibili" and vid.startswith("ss"):
            login = self._vip_login(user)
            name, episodes = client.series(vid, login=login) if login is not None else client.series(vid)
            found.update(item=Video(bvid=vid, title=name or title, duration=0, pubdate=0, site="bilibili"),
                         parts=list(episodes), kind="pgc", name=name)
            asked = re.search(r"/bangumi/play/ep(\d{1,12})", text)
            if asked:
                at = next((n for n, e in enumerate(episodes, 1) if e.bvid.startswith(f"ep{asked.group(1)}/")), None)
                found["asked"] = at
                # 点名的那一集不在列表里（会员集而这个人不是大会员，或者下架、付费）：别换成别的集
                # （首页观看记录带着的进度是那一集的），_pc_cast_item 说清楚。
                found["missing"] = at is None
            return found
        if not vid and site == "youtube" and playlist:
            name, videos = client.series(playlist)
            videos = list(videos)
            found.update(item=videos[0], parts=videos, kind="playlist", name=name)
            return found
        try:
            found["item"] = self._yt_video(vid) if site == "youtube" else None
            if found["item"] is None:
                found["item"] = client.video(vid)
        except SourceError:
            if not fallback:
                raise
            found["item"] = Video(bvid=vid, title=title, duration=0, pubdate=0, site=site)
        try:
            if site == "bilibili":
                getter = getattr(client, "parts", None)
                parts = getter(vid) if getter is not None else None
                if parts:
                    kind, name, videos = parts
                    found.update(parts=list(videos), kind=kind, name=name)
                    if kind == "season":
                        found["default"] = next((n for n, v in enumerate(videos, 1)
                                                 if v.bvid.split("/", 1)[0] == vid), 1)
                    else:
                        asked = re.search(r"[?&]p=(\d{1,4})\b", text)
                        if asked and 1 <= int(asked.group(1)) <= len(videos):
                            found["asked"] = int(asked.group(1))
            elif playlist:
                # 播放列表里的一个视频：列表就是选集（这个视频不在列表里时只放它）。
                name, videos = client.series(playlist)
                videos = list(videos)
                ids = [v.bvid for v in videos]
                if vid in ids:
                    found.update(parts=videos, kind="playlist", name=name, default=ids.index(vid) + 1)
                    if text:
                        found["asked"] = ids.index(vid) + 1
        except SourceError as error:
            self.log(f"投到电脑：{vid} 的分集取不到（{error}），只放这一个")
        return found

    def _pc_cast_channel(self, dev: dict, viewer: int | None = None, start: float | None = None,
                         prefer: str | None = None):
        """点名设备时「我的投屏」台：那台的投屏位，从它存的进度起（start 给了就从 start 起）。"""
        slot = self._cast_of(dev)
        with slot.lock:
            video, position, done = slot.cast, slot.cast_position, slot.cast_done
        if video is None:
            return "还没有投过视频：到「投屏」页粘贴链接"
        offset = _clamp(start, video.duration) if start is not None else \
            0.0 if done else max(0.0, position - RESUME_BACK_S)
        source = self._video_source(("video", "cast", video.site, video.bvid), video, offset,
                                    viewer=viewer, owner=dev.get("owner"), prefer=prefer)
        meta = {"title": video.title, "name": table.CAST_LABEL, "site": video.site, "duration": video.duration}
        return source, f"v:{video.site}:{video.bvid}", {}, meta, video.duration

    def _pc_subscription(self, caller: Caller, account: State, cid: str, body: dict, start: float | None = None,
                         prefer: str | None = None):
        """自己订阅的 UP 主、剧集：(片源或原因, 进度的键, 回答里多给的 {episode, total, index, parts, resume},
        存进度用的, 时长)。"""
        creator = account.get(cid)
        if creator is None:
            return "没有这个台"
        # 带上自己是谁：收藏夹台要用这个人自己的 B 站登录刷新（P1c）。
        self.refresh_if_stale(cid, account, caller.user)
        with account.lock:
            videos = list(creator.videos)
            positions = dict(creator.positions)
        if not videos:
            return "这个台还没有视频（列表取不到，过一会儿再试）"
        ids = [v.bvid for v in videos]

        def saved(video) -> float:
            # 小电视存的进度（只读）：和 State.next_video 一样往回退一点接上前情。
            return max(0.0, positions[video.bvid] - RESUME_BACK_S) if video.bvid in positions else 0.0

        cursor = self._pc_cursor.get((caller.user, cid))
        here = cursor["bvid"] if cursor is not None and cursor["bvid"] in ids else None
        # 这次开着以前（中转重启过）在电脑上看到的地方：pc-progress.json。
        stored = self._pc_saved(caller.user, cid) if here is None else None
        if stored is not None and stored.get("bvid") in ids:
            here = stored["bvid"]
        done = self.pc_progress.done(caller.user, cid) if self.pc_progress is not None else set()

        def pc_here() -> float:
            return self._pc_position(cursor) if cursor is not None and cursor["bvid"] == here \
                else float(stored.get("position") or 0) if stored else 0.0

        episode, step = body.get("episode"), body.get("step")
        if isinstance(episode, int) and not isinstance(episode, bool):
            if not 1 <= episode <= len(videos):
                return f"没有第 {episode} 集"
            video = videos[episode - 1]
            offset = pc_here() if here == video.bvid else saved(video)
        elif isinstance(step, int) and not isinstance(step, bool) and step in (-1, 1):
            base = here or (account.peek_video(cid) or videos[0]).bvid
            video = videos[(ids.index(base) + step) % len(videos)]
            offset = 0.0
        elif here is not None:
            video = videos[ids.index(here)]
            offset = pc_here()
            if here in done and offset >= (video.duration or 0) - 5 and ids.index(here) + 1 < len(videos):
                video, offset = videos[ids.index(here) + 1], 0.0      # 电脑上看完了这一集：接着下一集
        else:
            video = account.peek_video(cid) or videos[0]
            offset = saved(video)
        if start is not None:
            offset = _clamp(start, video.duration)
        elif video.duration and offset >= video.duration - 5:
            offset = 0.0
        n = ids.index(video.bvid) + 1
        series = creator.kind == "series"
        extra = {"_name": creator.name, "index": n, "total": len(videos), "series": series,
                 "parts": self._parts_answer("series" if series else "up", creator.name, videos, n, done)}
        if series:
            extra["episode"] = n
        if start is None and offset > 0:
            extra["resume"] = round(offset, 1)
        meta = {"title": video.title, "name": creator.name, "duration": video.duration, "index": n,
                "total": len(videos), "series": series, "site": video.site}
        # 继续观看的封面：这一集的，没有时用订阅的剧集封面。
        cover = home.raw_cover(self, video.site, video.bvid,
                               creator.source if series and not is_fav(creator.id) else "")
        if cover:
            meta["cover"] = cover
        source = self._video_source(("video", cid, video.site, video.bvid), video, offset,
                                    viewer=caller.user, owner=caller.user, prefer=prefer)
        return source, cid, extra, meta, video.duration

    def youtube_state(self) -> str:
        """ok / login（cookies 过期）/ error / unknown / unreachable（节点连不上）。"""
        now = self.clock()
        cached = self._youtube_health
        if cached is not None and now - cached[0] < YOUTUBE_HEALTH_S:
            return cached[1]
        try:
            state = str(self.clients["youtube"].health().get("state") or "unknown")
        except SourceError:
            state = "unreachable"
        self._youtube_health = (now, state)
        return state

    def switch(self, channel: str, caller: Caller = LEGACY, device: str | None = None) -> dict:
        dev = self._pick(caller, device)
        if channel not in {cid for cid, _ in self.channel_rows(dev)}:
            return {"ok": False, "error": "没有这个台"}
        playing = self._playing(dev)
        if not playing["online"]:
            return {"ok": False, "error": f"{dev['name']}没在线"}
        if not playing["switch"]:
            return {"ok": False, "error": "小电视的固件不支持遥控，请在小电视上手动换台"}
        self._event(dev, "switch", channel=channel)
        # at：中转此刻的时间。手机等到小智报告的会话开始时间晚于它，才算切换完成。
        return {"ok": True, "at": self.clock()}

    def play_subscription(self, channel: str, caller: Caller = LEGACY, device: str | None = None) -> dict:
        """电脑版「订阅」页的「在小电视上播放」：让选的那台换到这个 UP 主或剧集的台（和遥控换台同一个 switch）。

        台 id（up01、sr03）是账号里的编号，设备的频道表按设备主人的订阅写。多用户时只有主人的设备上
        这个编号才是这个 UP 主；遥控别人的设备（成员）时不换，免得换到主人那边同号的另一个台。"""
        state = self._account(caller)
        creator = state.get(channel)
        if creator is None:
            return {"ok": False, "error": "没有这个台"}
        dev = self._pick(caller, device)
        if self.tenant and not dev["id"]:
            return {"ok": False, "error": "还没有绑定小电视"}
        if self.tenant and dev["owner"] != caller.user:
            return {"ok": False, "error": f"{dev['name']}放的是主人订阅的台，只能在主人的账号里换到这里"}
        answer = self.switch(channel, caller, dev["id"] or None)
        if answer.get("ok"):
            answer.update(channel=channel, name=creator.name)
        return answer

    def set_group(self, channel: str, group, caller: Caller = LEGACY) -> dict:
        state = self._account(caller)
        names = dict(self._rows_of(state))
        if channel not in names or channel_groups.classify(channel, names[channel]) in channel_groups.FIXED:
            return {"ok": False, "error": "这个台不能调整分组"}
        if group is not None and group not in channel_groups.ASSIGNABLE:
            return {"ok": False, "error": "没有这个分组"}
        if not self.tenant and self.groups_out is None:
            return {"ok": False, "error": "没有配置分组文件"}
        # 多用户时只改用户自己的那一层；「自动」和选回默认分组（总后台设的，或按名字归的）都是去掉这一条。
        overrides = self._overrides(state) if not self.tenant else dict(state.group_overrides)
        default = (admin.global_groups(self).get(channel) if self.tenant else None) or \
            channel_groups.classify(channel, names[channel])
        if group is None or group == default:
            overrides.pop(channel, None)
        else:
            overrides[channel] = group
        if self.tenant:
            with state.lock:
                state.group_overrides = overrides
            state.save()
            self._tables_changed(state)
        else:
            channel_groups.save_overrides(self.groups_out, overrides)
        self.log(f"分组 {channel} {names[channel]} → {group or '自动'}")
        return {"ok": True}

    # ---- 管理 ----

    def summary(self, caller: Caller = LEGACY, device: str | None = None) -> dict:
        # device：电脑版点名看哪一台（不改手机选的那台）；别人的设备 NotFound。
        dev = self._pick(caller, device) if device else self.target(caller)
        try:
            account = self._account(caller)
        except NotFound:
            account = None
        # 没有小电视的用户：频道表按自己的订阅排（电脑上看用），而不是空的。
        groups = self.groups(dev, account if self.tenant and not dev["id"] and account is not None else None)
        creators, series, history = [], [], []
        if account is not None:
            with account.lock:
                # left、total 只数中转留着的最新 LIST_SIZE 个投稿；count 是 UP 主一共有多少个（不知道为 0）。
                creators = [{"id": c.id, "name": c.name, "site": c.site, "source": c.source,
                             "left": sum(v.bvid not in c.watched for v in c.videos),
                             "total": len(c.videos),
                             "count": max(account.totals.get(c.id) or self._upload_total(c.site, c.source),
                                          len(c.videos))}
                            for c in account.creators if c.kind == "up"]
                series = [{"id": c.id, "name": c.name, "site": c.site, "source": c.source,
                           "episode": account.episode(c.id),
                           "total": len(c.videos)} for c in account.creators if c.kind == "series"]
                history = [dict(h) for h in account.history]
        cast_slot = self._cast_of(dev)
        with cast_slot.lock:
            cast = ({"title": cast_slot.cast.title, "done": cast_slot.cast_done}
                    if cast_slot.cast is not None else None)
        summary = {"now": self.now(groups, dev), "groups": groups, "creators": creators,
                   "series": series, "room": self.room(caller=caller) if account is not None else None,
                   "cast": cast, "history": history,
                   "devices": self.device_rows(caller), "auto": self._targets.get(caller.key) is None,
                   "group_names": list(channel_groups.ASSIGNABLE)}
        if self.tenant:
            summary["me"] = {"name": caller.name, "role": caller.role}
            if self.watch is not None and not caller.guest and not edition.is_lite():
                # 在电脑上看（watch.py）：只有自建 / 电脑客户端有，电脑版据此显示按钮。精简版没有（/api/watch 拦了）。
                summary["watch"] = True
                if self.watch.warm_max:
                    # 换台快一点：电脑版看直播时让中转预热相邻的台（watch_warm）。
                    summary["watch_warm"] = True
            if self.clients.get("web") is not None and not caller.guest and caller.user is not None \
                    and not edition.is_lite():
                # 其他网站的视频（websites.py）：本机 YouTube 模式才有，电脑版据此显示顶栏的「网站」。
                summary["websites"] = True
            if self.bili_accounts is not None and not caller.guest and caller.user is not None:
                # 自建：每个人自己的 B 站登录（bililogin.py），电脑版据此显示「设置 → B 站账号」和导入关注。
                summary["bili"] = self.bili_accounts.status(caller.user)
            if self.account_feeds is not None and not caller.guest and caller.user is not None:
                # 首页「B 站推荐」等几排和「UP 主 → 我的关注」（accountfeeds.py）：电脑版据此显示，云端没有。
                summary["feeds"] = True
            if self.wallpapers is not None and not caller.guest:
                # 首页壁纸（wallpaper.py）：电脑版据此显示「设置 → 外观」里的开关、去问 /api/home/wallpaper。
                summary["wallpaper"] = True
            if self.selfhost is not None:
                # 自建：绑定码是 6 位数字，遥控页和电脑版的输入框据此换成数字键盘（云端没有这一项，还是 20 位）。
                summary["claim_digits"] = tenancy_db.CLAIM_DIGITS
        if self.guide is not None and self.guide.enabled:
            # 节目单打开了：遥控页和电脑版据此去问 /api/epg，在台名下面写「正在播：…」。
            summary["epg"] = True
        if self.tally is not None and not caller.guest:
            # 直播页最前面的「常看」分组：这个人看得最多的直播台（台 id，从多到少，livetally.py）。
            summary["frequent"] = self.tally.top(caller.user if self.tenant else None)
        if self.linecheck is not None:
            # 直播页：有真画面封面的台（台 id → 封面的时刻，页面拼 api/art/live/<id>?v=…）和全部线路都不通的台
            # （卡片上标「暂时打不开」）。
            status = self.linecheck.status()
            covers = self.linecheck.covers
            summary["live_status"] = {"covers": covers.stamps() if covers is not None else {},
                                      "dead": status["dead"]}
        if dev["id"]:
            # 遥控面板的「定时关」（POST /api/sleep，和语音的定时是同一个）：还剩几秒，或「看完这集」。
            summary["sleep"] = voicecmds.timer_of(self, dev)
        if self.clients.get("youtube") is not None:
            summary["youtube"] = {"state": self.youtube_state()}
            if getattr(self, "youtube_kind", "") == "local":
                summary["youtube"]["kind"] = "local"   # 自建的本机模式：遥控页的提示不说「海外节点」
        elif self.selfhost is not None and not edition.is_lite():
            # 家庭服务器、电脑客户端：投屏页提示去「设置 → YouTube」打开它。精简版没有 YouTube，不提。
            summary["youtube_off"] = True
        return summary

    def _youtube_off(self, cloud: str) -> str:
        """YouTube 没配置时的回答：精简版直说不支持，自建的指向「设置 → YouTube」，云端照旧。"""
        if edition.is_lite():
            return YOUTUBE_OFF_LITE
        return YOUTUBE_OFF_SELFHOST if self.selfhost is not None else cloud

    def _web_off(self) -> str:
        """其他网站的链接、但没有 clients["web"] 时说什么：家庭服务器的完整版去开 YouTube 本机模式；云端、精简版没有
        这个功能，照旧说看不懂。"""
        if self.selfhost is not None and not edition.is_lite():
            return WEB_OFF
        return WEB_UNKNOWN

    def add_creator(self, text: str, caller: Caller = LEGACY) -> dict:
        state = self._account(caller)
        text = (text or "").strip()
        if not text:
            return {"ok": False, "error": "请先粘贴链接"}
        site = _site_of(text)
        if self.clients.get(site) is None:
            return {"ok": False, "error": self._youtube_off("YouTube 还没配置好，暂时只能添加 B 站 UP 主")}
        try:
            mid = self.clients[site].creator_id(text)
            if mid is None:
                return {"ok": False, "error": "看不懂这个链接。请粘贴 UP 主（频道）主页链接，或他的任意一个视频链接"}
            name, videos = self.clients[site].creator(mid)
        except SourceError as error:
            self.log(f"添加 UP 主失败：{error}")
            return {"ok": False, "error": f"{_SITE_NAMES[site]}暂时连不上或拒绝了请求，请稍后再试"}
        try:
            creator = state.add(site, mid, name, videos, self.clock())
        except ValueError as error:
            return {"ok": False, "error": str(error)}
        state.set_total(creator.id, self._upload_total(site, mid))
        state.save()
        self._cache_videos(creator, creator.videos, creator.fetched_at)
        self._tables_changed(state)
        self.log(f"添加 UP 主 {creator.id} {name}（mid {mid}，{len(videos)} 个投稿）")
        return {"ok": True, "creator": {"id": creator.id, "name": name}}

    def room(self, extra: str = "", caller: Caller = LEGACY) -> dict:
        """设备频道列表还剩多少：字节和台数。extra 是准备加的台名。"""
        return self.room_of(self._account(caller), extra)

    def room_of(self, state: State, extra: str = "") -> dict:
        """同 room()，按一份状态算（语音订阅按设备主人的状态，见 voice.py）。

        只算自己的台：它们在设备列表的最前面，必须整份收得下；全局表再长也只是在后面少显示几个台
        （电视服务截断），不挡加 UP 主、剧集。"""
        rows = self._own_rows(state) + ([("sr00", extra)] if extra else [])
        used = channel_groups.config_bytes(rows) + CONFIG_SPARE_BYTES
        return {"bytes": max(0, channel_groups.CONFIG_MAX - used),
                "channels": max(0, channel_groups.CHANNEL_MAX - len(rows)),
                "fits": used <= channel_groups.CONFIG_MAX and len(rows) <= channel_groups.CHANNEL_MAX}

    def add_series(self, text: str, name: str = "", caller: Caller = LEGACY) -> dict:
        """番剧、多集视频或合集成为一个台，按集数顺序播，记住看到哪一集。"""
        state = self._account(caller)
        text, name = (text or "").strip(), " ".join((name or "").split())[:SERIES_NAME_MAX]
        if not text:
            return {"ok": False, "error": "请先粘贴链接"}
        site = _site_of(text)
        client = self.clients.get(site)
        if client is None:
            return {"ok": False, "error": self._youtube_off("YouTube 还没配置好，剧集暂时只能用 B 站")}
        login = self._vip_login(caller.user) if site == "bilibili" else None
        try:
            source = client.series_id(text)
            if source is None:
                return {"ok": False, "error": "看不懂这个链接。请粘贴 B 站番剧页、多集视频（合集）的链接，"
                                              "或 YouTube 播放列表的链接（带 list=）"}
            title, episodes = client.series(source, login=login) if login is not None else client.series(source)
        except SourceError as error:
            self.log(f"添加剧集失败：{error}")
            if not error.permanent:
                return {"ok": False, "error": f"{_SITE_NAMES[site]}暂时连不上或拒绝了请求，请稍后再试"}
            # 「只有一集」「都要会员」之类原样告诉用户；接口的错误码换成人话。
            reason = str(error).split(": ", 1)[-1]
            if reason.startswith(("code=", "404")):
                reason = f"{_SITE_NAMES[site].strip()}说这个放不了（可能已删除、私享或需要会员）"
            if "会员" in reason and self.bili_accounts is not None and login is None:
                reason += "。需要大会员：在「设置 → B 站账号」扫码登录大会员账号后再加"
            return {"ok": False, "error": reason}
        name = name or title or source
        if not self.room(table.label_for(name, site), caller)["fits"]:
            return {"ok": False, "error": "小电视的频道列表满了，先删掉几个台再加"}
        try:
            creator = state.add(site, source, name, episodes, self.clock(), kind="series")
        except ValueError as error:
            return {"ok": False, "error": str(error)}
        cat_getter = getattr(client, "category", None)
        cat = cat_getter(source) if cat_getter is not None else ""
        if cat:
            with state.lock:
                creator.category = cat
        state.save()
        if login is None:
            self._cache_videos(creator, creator.videos, creator.fetched_at)
        self._tables_changed(state)
        self.log(f"添加剧集 {creator.id} {name}（{source}，{len(creator.videos)} 集）")
        return {"ok": True, "series": {"id": creator.id, "name": name, "total": len(creator.videos)}}

    def cast(self, text: str, caller: Caller = LEGACY, device: str | None = None) -> dict:
        dev = self._pick(caller, device)
        text = (text or "").strip()
        if not text:
            return {"ok": False, "error": "请先粘贴视频链接"}
        site = _site_of(text)
        if site == "web" and caller.guest:
            return {"ok": False, "error": WEB_GUEST}
        if self.clients.get(site) is None:
            return {"ok": False, "error": self._web_off() if site == "web"
                    else self._youtube_off("YouTube 还没配置好，暂时只能投 B 站视频")}
        try:
            bvid = self.clients[site].video_id(text)
            if bvid is None and site == "bilibili" and (parse_series_link(text) or "")[:2] in ("ss", "ep", "md"):
                return {"ok": False, "error": "番剧、影视剧在小电视上要先「加为剧集」（搜索结果里有这个按钮），"
                                             "或者在这台电脑上看"}
            if bvid is None:
                return {"ok": False, "error": "看不懂这个链接。请粘贴视频链接（App 里“分享 → 复制链接”）"}
            video = self.clients[site].video(bvid)
        except SourceError as error:
            self.log(f"投屏失败：{error}")
            if site == "web":
                return {"ok": False, "error": websites.message_of(error)}
            if error.permanent:
                return {"ok": False, "error": "这个视频放不了（可能已删除、私享或需要会员）"}
            return {"ok": False, "error": f"{_SITE_NAMES[site]}暂时取不到，请稍后再试"}
        return self._cast_video(video, caller, dev)

    def _cast_video(self, video, caller: Caller, dev: dict, position: float = 0.0) -> dict:
        """position：从这里接着放（语音「继续看刚才投屏的」，voicecmds.recast）。"""
        if self.tenant and not dev["id"]:
            return {"ok": False, "error": "还没有绑定小电视"}
        cast = self._cast_of(dev)
        with cast.lock:
            previous, at, done = cast.cast, cast.cast_position, cast.cast_done
        cast.set_cast(video)
        if position > 0:
            cast.save_cast_position(video.bvid, position)
        # 这台设备的投屏历史（语音「重播刚才那个视频」「上一个投屏」）。
        voicecmds.remember_cast(self, dev, video, previous, at, done)
        try:
            # 投屏历史记在投屏的人名下；访客没有历史。
            account = self._account(caller)
        except NotFound:
            account = None
        if account is not None:
            account.remember(video, at=self.clock())
        if account is not cast:
            cast.save()
        if account is not None:
            account.save()
        if not self.tenant:
            self.write_table()
        self.log(f"投屏 {_log_id(video)} 《{video.title}》")
        self._event(dev, "cast")
        return {"ok": True, "title": video.title, "at": self.clock()}

    def replay(self, site: str, video_id: str, caller: Caller = LEGACY, device: str | None = None) -> dict:
        entry = self._account(caller).history_entry(site, video_id)
        if entry is None:
            return {"ok": False, "error": "历史里没有这个视频"}
        if self.clients.get(site) is None:
            return {"ok": False, "error": "YouTube 还没配置好"}
        if site == "bilibili" and video_id.startswith("ss"):
            # 投到电脑的番剧（一整季，watch_direct）：小电视上要加成剧集才能看。
            return {"ok": False, "error": "这是一整季番剧：在电脑上看，或者到「剧集」里加上它，在小电视上看"}
        return self._cast_video(Video(bvid=video_id, title=entry.get("title", ""), duration=0,
                                      pubdate=0, site=site), caller, self._pick(caller, device))

    def forget(self, site: str, video_id: str, caller: Caller = LEGACY) -> dict:
        state = self._account(caller)
        if not state.forget(site, video_id):
            return {"ok": False, "error": "历史里没有这个视频"}
        state.save()
        return {"ok": True}

    def remove_creator(self, cid: str, caller: Caller = LEGACY) -> dict:
        state = self._account(caller)
        if not state.remove(cid):
            return {"ok": False, "error": "没有这个台"}
        state.save()
        self._tables_changed(state)
        self.log(f"删除 {cid}")
        return {"ok": True}

    # ---- 多用户：设备绑定、管理、邀请 ----

    def my_devices(self, caller: Caller) -> list[dict]:
        if caller.guest or caller.user is None:
            raise NotFound("devices")
        now = self.clock()
        rows = []
        for row in self.accounts.devices_of(caller.user):
            dev = self._device_entry(row)
            rows.append({"id": dev["id"], "name": dev["name"], "model": dev["model"], "fw": dev["fw"],
                         "legacy": dev["legacy"], "mine": row["member_role"] == "owner",
                         "online": now_playing.read(dev["now"], now)["online"]})
        return rows

    def claim_route(self, path: str, short, long):
        """路径里的绑定码：20 位的总认；6 位数字只在自建时认。"""
        match = long.match(path)
        if match is None and self.selfhost is not None:
            match = short.match(path)
        return match

    def _find_claim(self, claim: str, ip: str) -> dict | None:
        """按绑定码找未绑定的设备；自建时先过错码限流（太频繁时 Limited），找不到算一次错码。"""
        guard = self.claim_guard
        if guard is not None:
            guard.check(ip)
        row = self.accounts.device_by_claim(claim)
        if row is None and guard is not None:
            guard.failed(ip)
        return row

    def bind_info(self, claim: str, caller: Caller, ip: str = "") -> dict:
        if caller.guest or caller.user is None:
            raise NotFound("bind")
        try:
            row = self._find_claim(claim, ip)
        except Limited as error:
            return {"ok": False, "error": str(error), "limited": True}
        if row is None:
            return {"ok": False, "error": "这个绑定码不对，或者设备已经绑定过了"}
        return {"ok": True, "model": row["model"], "tail": row["id"][-4:].upper()}

    def bind_preview(self, claim: str, ip: str = "") -> dict:
        """没登录（或只是访客）的手机打开绑定码：设备是什么型号、尾号几位，可以「创建账号并绑定」。"""
        try:
            row = self._find_claim(claim, ip)
        except Limited as error:
            return {"ok": False, "error": str(error), "limited": True}
        if row is None:
            return {"ok": False, "error": "这个绑定码不对，或者设备已经绑定过了"}
        return {"ok": True, "model": row["model"], "tail": row["id"][-4:].upper(), "register": True}

    def register_bind(self, claim: str, name: str, ip: str = "", agent: str = "") -> tuple[dict, str | None]:
        """创建账号并绑定这台设备：(给页面的回答, 新会话或 None)。"""
        guard = self.claim_guard
        try:
            if guard is not None:
                guard.check(ip)
            user_id, token, row = self.signup.register(claim, name, ip, agent)
        except Limited as error:
            return {"ok": False, "error": str(error), "limited": True}, None
        except ValueError as error:
            if guard is not None:
                guard.failed(ip)
            return {"ok": False, "error": str(error)}, None
        with self._cache_lock:
            self._casts.pop(row["id"], None)
        self.sync_devices()
        self.log(f"新用户 {user_id} 扫绑定码注册，{row['id']} 绑定给他")
        return {"ok": True, "device": {"id": row["id"], "name": row["name"]},
                "redirect": f"/tv/?s={token}&home=1"}, token

    def bind(self, claim: str, caller: Caller, ip: str = "") -> dict:
        if caller.guest or caller.user is None:
            raise NotFound("bind")
        guard = self.claim_guard
        try:
            if guard is not None:
                guard.check(ip)
            row = self.accounts.bind(claim, caller.user, ip)
        except Limited as error:
            return {"ok": False, "error": str(error), "limited": True}
        except ValueError as error:
            if guard is not None:
                guard.failed(ip)
            return {"ok": False, "error": str(error)}
        with self._cache_lock:
            self._casts.pop(row["id"], None)
        self.sync_devices()
        self.log(f"{row['id']} 绑定到用户 {caller.user}")
        return {"ok": True, "device": {"id": row["id"], "name": row["name"]}}

    def _owned(self, device_id: str, caller: Caller) -> dict:
        """主人（或管理员）才能改名、解绑、重新配对。"""
        if caller.guest or caller.user is None:
            raise NotFound(device_id)
        role = self.accounts.member_role(device_id, caller.user)
        if role != "owner" and not (caller.role == "admin" and role is not None):
            raise NotFound(device_id)
        return self.accounts.device(device_id)

    def rename_device(self, device_id: str, name: str, caller: Caller) -> dict:
        self._owned(device_id, caller)
        try:
            name = self.accounts.rename(device_id, name, caller.user)
        except ValueError as error:
            return {"ok": False, "error": str(error)}
        self.sync_devices()
        return {"ok": True, "name": name}

    def unbind_device(self, device_id: str, caller: Caller, ip: str = "") -> dict:
        self._owned(device_id, caller)
        try:
            self.accounts.unbind(device_id, caller.user, ip)
        except ValueError as error:
            return {"ok": False, "error": str(error)}
        with self._cache_lock:
            self._casts.pop(device_id, None)
        self._targets = {k: v for k, v in self._targets.items() if v != device_id}
        self._synced.pop(device_id, None)
        self.log(f"{device_id} 解绑")
        return {"ok": True}

    def repair_device(self, device_id: str, caller: Caller) -> dict:
        row = self._owned(device_id, caller)
        if row["legacy_port"] is not None:
            return {"ok": False, "error": "旧固件的设备没有自己的密钥，不用重新配对"}
        self.accounts.start_repair(device_id, caller.user)
        return {"ok": True, "note": "10 分钟内让小电视重新连上网络，它的新密钥会被记住"}

    def create_invite(self, name: str, caller: Caller) -> dict:
        if caller.role != "admin":
            raise NotFound("invites")
        code = self.accounts.create_invite(caller.user, "user", name)
        return {"ok": True, "link": f"{self.public_url}/tv/i/{code}", "code": code}


_SITE_NAMES = {"bilibili": "B 站", "youtube": "YouTube ", "web": "这个网站"}
WEB_OFF = "其他网站的视频要在「设置 → YouTube」开本机模式才能放"
WEB_GUEST = "访客不能放其他网站的视频"
WEB_UNKNOWN = "看不懂这个链接。请粘贴视频链接（App 里“分享 → 复制链接”）"
YOUTUBE_OFF_SELFHOST = "YouTube 还没开启：去「设置 → YouTube」填代理即可"
YOUTUBE_OFF_LITE = "精简版不支持 YouTube，只能看 B 站视频"


def _phone_device(device: dict | None) -> dict | None:
    """设备报告的亮度是固件的档位号（0 最亮）；给手机时换成越大越亮。"""
    if device is None:
        return None
    phone = {"volume": device["volume"], "brightness": device["steps"] - 1 - device["brightness"],
             "steps": device["steps"]}
    for key in ("pet", "audio_only"):
        if key in device:
            phone[key] = device[key]
    return phone


def _phone_listen(listen: dict | None) -> dict | None:
    """「用手机听」给手机的部分：能不能听（ok）、有没有人在听（on）、H。电视服务没开就是 None。"""
    if listen is None:
        return None
    return {"ok": listen["ok"], "on": listen["on"], "lead": listen["lead"]}


def _log_id(video) -> str:
    """日志里写的视频：B 站、YouTube 是 id；其他网站（id 是整个网址）只写站名。"""
    return f"网站 {websites.site_key(video.bvid)}" if video.site == "web" else video.bvid


def _site_of(text: str) -> str:
    """链接是哪个网站的：YouTube、其他网站（websites.py：带 http(s):// 的、不是 B 站和 YouTube 的网址），其余当 B 站
    （BV 号、b23.tv、不带 http 的 B 站链接）。"""
    if youtube_links.is_youtube(text):
        return "youtube"
    return "web" if websites.is_web_link(text) else "bilibili"


def _pc_user_key(caller: Caller) -> str:
    return str(caller.user) if caller.user is not None else "default"


_CLIP_DOWNLOAD_PREFIX = "/api/clip/download/"
_CLIP_FORBIDDEN_FIELDS = frozenset({"path", "source_path", "file_path", "url", "src"})
_DVR_FILE_PREFIX = "/api/dvr/file/"
_DVR_FORBIDDEN_FIELDS = frozenset({"url", "stream_url", "src", "path"})
_BATCH_BODY_MAX = 32 * 1024
_BATCH_WATCHED_MAX_KEYS = 100
_BATCH_KEY_CTRL_RE = re.compile(r"[\x00-\x1f\x7f]")


def _resolve_dvr_channel(relay: Relay, channel_id) -> tuple[str | None, str, str, str]:
    """Strictly resolve live channel URL, display name & User-Agent from relay.main_channels."""
    if not isinstance(channel_id, str):
        return None, "", "", "缺少频道编号"
    cid = channel_id.strip()
    if not cid:
        return None, "", "", "缺少频道编号"
    if relay.main_channels is None:
        return None, "", "", "未配置直播频道表"
    found = watch_pc.live_source(relay.main_channels, cid)
    if found is None:
        return None, "", "", "找不到该直播频道或无有效地址"
    url, agent = found
    if not isinstance(url, str) or not url.startswith(("http://", "https://")):
        return None, "", "", "该频道没有有效的 http(s) 直播地址"
    name = next((n for c, n in channel_groups.read_table(relay.main_channels) if c == cid), cid)
    return url, name, str(agent or ""), ""


def _resolve_clip_source(relay: Relay, body: dict) -> tuple[str | None, str]:
    """Strictly resolve clip export source_path from local_token or local library item."""
    for bad_key in _CLIP_FORBIDDEN_FIELDS:
        if bad_key in body:
            return None, "不支持直接传入文件路径或远程地址"
    local_token = body.get("local_token")
    lib_id = body.get("lib_id")
    has_token = local_token is not None and local_token != ""
    has_lib = lib_id is not None and lib_id != ""
    if has_token == has_lib:
        return None, "请二选一提供 local_token 或 lib_id"
    if has_token:
        if not isinstance(local_token, str):
            return None, "local_token 格式不对"
        entry = relay.localdrop_store.get(local_token) if getattr(relay, "localdrop_store", None) is not None else None
        if entry is None:
            return None, "本地文件令牌无效或已过期"
        path = entry.get("path")
        if not isinstance(path, str) or not os.path.isfile(path):
            return None, "本地源文件不存在或无法访问"
        return path, ""
    if not isinstance(lib_id, str):
        return None, "lib_id 格式不对"
    lib = getattr(relay, "library", None)
    if lib is None:
        return None, "片库未启用"
    item = lib.item(lib_id.strip())
    if item is None:
        return None, "片库条目不存在"
    ep_raw = body["ep"] if "ep" in body and body.get("ep") is not None else body.get("part")
    if ep_raw is not None:
        if isinstance(ep_raw, bool) or not isinstance(ep_raw, int) or ep_raw < 1:
            return None, "剧集序号格式不对"
        if item.get("kind") != "episode":
            return None, "该条目不是剧集"
        eps = lib.episodes_of(item)
        matched = next((e for e in eps if e.get("episode") == ep_raw), None)
        if matched is None and 1 <= ep_raw <= len(eps):
            matched = eps[ep_raw - 1]
        if matched is None:
            return None, "未找到对应剧集"
        item = matched
    src = next((s for s in lib._load_sources() if s["id"] == item.get("source")), None)
    if src is None or src.get("kind") != "local":
        return None, "仅支持裁剪本机文件夹片库或本机打开的文件"
    real_path = library_api.LocalFolder(src.get("path") or "")._real(item.get("path") or "")
    if real_path is None or not os.path.isfile(real_path):
        return None, "片库源文件不存在或无法访问"
    return real_path, ""


def _batch_watched(relay: Relay, caller: Caller, body: dict) -> tuple[dict, int]:
    raw_keys = body.get("keys")
    watched = body.get("watched")
    if not isinstance(watched, bool):
        return {"ok": False, "error": "watched 需为布尔值"}, 400
    if not isinstance(raw_keys, list) or not raw_keys:
        return {"ok": False, "error": "请至少选择一个条目"}, 400
    if len(raw_keys) > _BATCH_WATCHED_MAX_KEYS:
        return {"ok": False, "error": f"单次最多批量操作 {_BATCH_WATCHED_MAX_KEYS} 个条目"}, 400
    keys: list[str] = []
    seen: set[str] = set()
    for raw in raw_keys:
        if not isinstance(raw, str) or _BATCH_KEY_CTRL_RE.search(raw):
            return {"ok": False, "error": "条目标识格式不对"}, 400
        cleaned = raw.strip()
        if not cleaned or len(cleaned) > 120:
            return {"ok": False, "error": "条目标识长度需在 1–120 个字符之间"}, 400
        if cleaned in seen:
            continue
        seen.add(cleaned)
        keys.append(cleaned)
    store = relay.pc_progress
    updated = 0
    for key in keys:
        if key.startswith("lib:"):
            pc_key, iid = key, key[4:]
        else:
            pc_key, iid = "lib:" + key, key
        if not iid:
            return {"ok": False, "error": "条目标识格式不对"}, 400
        if watched:
            old = store.get(caller.user, pc_key)
            if isinstance(old, dict):
                try:
                    dur = float(old.get("duration") or 0)
                    pos = float(old.get("position") or 0)
                except (TypeError, ValueError):
                    dur, pos = 0.0, 0.0
                if dur > 0 and pos < dur:
                    store.put(caller.user, pc_key, {**old, "position": dur})
            store.mark_done(caller.user, pc_key, iid)
            updated += 1
        else:
            relay._pc_cursor.pop((caller.user, pc_key), None)
            if store.get(caller.user, pc_key) is not None:
                store.forget(caller.user, pc_key)
                updated += 1
    relay.forget_home(caller)
    return {"ok": True, "updated": updated, "watched": watched}, 200


def _combo9_unwrap(result) -> tuple[dict, int]:
    if isinstance(result, tuple) and len(result) == 3:
        ok, payload, status = result
        code = int(status) if isinstance(status, int) else (200 if ok else 400)
        if isinstance(payload, dict):
            data = dict(payload)
            data.setdefault("ok", bool(ok))
            return data, code
        if ok:
            return {"ok": True, "data": payload}, code
        return {"ok": False, "error": str(payload or "操作失败")}, code
    if isinstance(result, dict):
        data = dict(result)
        ok = bool(data.setdefault("ok", True))
        return data, (200 if ok else 400)
    return {"ok": True, "data": result}, 200


_HANDOFF_MAX_AGE_S = 86400.0
_HANDOFF_MIN_POS_S = 10.0
_HANDOFF_UID_RE = re.compile(r"^[A-Za-z0-9_@+-]{1,128}$")


def _handoff_sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _handoff_float(value) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 0.0
    num = float(value)
    if num != num or num in (float("inf"), float("-inf")):
        return 0.0
    return num


_KIOSK_CSP = (
    "default-src 'self'; img-src 'self' data:; "
    "style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'; "
    "base-uri 'none'; frame-ancestors 'none'"
)


def _kiosk_token_of(handler) -> str:
    hdr = (handler.headers.get("X-Kiosk-Token") or "").strip()
    if hdr:
        return hdr
    return (handler._query().get("t") or "").strip()


def _kids_restriction(relay: Relay, caller: Caller | None) -> dict:
    kids = getattr(relay, "kids", None)
    if kids is None or caller is None or caller.guest:
        return {"enabled": False, "limit_reached": False, "allowed_tags": set()}
    try:
        return kids.restriction(_pc_user_key(caller))
    except Exception:  # noqa: BLE001
        return {"enabled": False, "limit_reached": False, "allowed_tags": set()}


def _vault_hidden_hashes_for(
    relay: Relay,
    uid: str = "",
    sid: str = "",
    *,
    all_users: bool = False,
) -> set[str]:
    """收集隐私保险箱隐藏条目的展开 SHA-256 哈希集合。

    - all_users=True（访客点播台 / 相框）：忽略解锁状态，合并所有用户保险箱文件里的展开哈希。
    - all_users=False（登录用户视角）：合并所有用户的隐藏条目，仅在当前用户的当前会话已解锁时排除其本人的条目；
      其他成员的保险箱条目始终保持隐藏。
    """
    vault = getattr(relay, "vault", None)
    if vault is None:
        return set()
    all_fn = getattr(vault, "all_hidden_hashes", None)
    if callable(all_fn):
        try:
            exclude = None if (all_users or not uid) else (uid, sid)
            return set(all_fn(exclude_unlocked_for=exclude))
        except (VaultError, ValueError):
            return set()
    hidden: set[str] = set()
    vault_root = getattr(vault, "root", None)
    skip_uid = ""
    if not all_users and uid:
        is_unlocked_fn = getattr(vault, "is_unlocked", None)
        if callable(is_unlocked_fn):
            try:
                if is_unlocked_fn(uid, sid):
                    skip_uid = uid
            except (VaultError, ValueError):
                pass
    if vault_root is not None:
        root_path = Path(vault_root)
        if root_path.is_dir():
            for entry in root_path.glob("*.json"):
                if entry.name.startswith(".") or not entry.is_file():
                    continue
                if skip_uid and entry.stem == skip_uid:
                    continue
                try:
                    raw = json.loads(entry.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    continue
                if isinstance(raw, dict) and isinstance(raw.get("items"), list):
                    for item in raw["items"]:
                        if isinstance(item, dict):
                            hidden.update(vault_mod.expand_item_hashes(item.get("key") or "", item.get("title") or ""))
    return hidden


def _handoff_vault_hidden_hashes(relay: Relay, uid: str) -> set[str]:
    """读取该用户隐私保险箱中全部隐藏条目的展开 SHA-256 哈希（无视解锁状态）。"""
    vault = getattr(relay, "vault", None)
    if vault is None:
        return set()
    all_user_fn = getattr(vault, "all_user_hashes", None)
    if callable(all_user_fn):
        try:
            return set(all_user_fn(uid))
        except (VaultError, ValueError):
            pass
    hidden: set[str] = set()
    hidden_fn = getattr(vault, "hidden_hashes", None)
    if callable(hidden_fn):
        try:
            raw_hashes = hidden_fn(uid, "__handoff__")
            if isinstance(raw_hashes, (list, tuple, set)):
                for h in raw_hashes:
                    if isinstance(h, str) and len(h) == 64:
                        hidden.add(h)
        except (VaultError, ValueError):
            pass
    vault_root = getattr(vault, "root", None)
    if vault_root is not None and _HANDOFF_UID_RE.fullmatch(uid):
        target = Path(vault_root) / f"{uid}.json"
        try:
            raw = json.loads(target.read_text(encoding="utf-8")) if target.is_file() else None
        except (OSError, ValueError):
            raw = None
        if isinstance(raw, dict) and isinstance(raw.get("items"), list):
            for item in raw["items"]:
                if isinstance(item, dict):
                    hidden.update(vault_mod.expand_item_hashes(item.get("key") or "", item.get("title") or ""))
    return hidden


def _handoff_is_hidden(hidden: set[str], candidates, library=None) -> bool:
    if not hidden:
        return False
    for raw in candidates:
        val = str(raw or "").strip()
        if not val:
            continue
        if vault_mod.is_library_item_hidden(library, hidden, val):
            return True
    return False


def _handoff_latest(relay: Relay, caller: Caller, current_client: str = "") -> dict | None:
    uid = _pc_user_key(caller)
    hidden = _handoff_vault_hidden_hashes(relay, uid)
    library = getattr(relay, "library", None)
    now = float(relay.clock())
    current = str(current_client or "").strip()

    bridge = getattr(relay, "pc_remote", None)
    if bridge is not None:
        status = bridge.status(uid)
        clients = status.get("clients") if isinstance(status, dict) else None
        for entry in (clients if isinstance(clients, list) else ()):
            if not isinstance(entry, dict) or not entry.get("online", True):
                continue
            cid = str(entry.get("id") or "").strip()
            if current and cid == current:
                continue
            st = entry.get("state") if isinstance(entry.get("state"), dict) else {}
            playing = bool(st.get("playing"))
            title = str(st.get("title") or "").strip()
            pos = _handoff_float(st.get("position"))
            if not (playing or (title and pos > 0)):
                continue
            channel = str(st.get("channel") or "").strip()
            site = str(st.get("site") or "").strip()
            subtitle = str(st.get("subtitle") or "").strip()
            st_name = str(st.get("name") or "").strip()
            lib_key = str(st.get("library") or "").strip()
            dur = _handoff_float(st.get("duration"))
            updated_at = _handoff_float(st.get("updated_at")) or now
            cand_key = str(st.get("key") or lib_key or channel or "").strip()
            parent_show = ""
            if library is not None and subtitle and callable(getattr(library, "show_key", None)):
                parent_show = f"show:{library.show_key(subtitle)}"
            if _handoff_is_hidden(hidden, (
                cand_key,
                lib_key,
                f"lib:{lib_key}" if lib_key and not lib_key.startswith("lib:") else "",
                f"lib:{cand_key}" if cand_key and not cand_key.startswith("lib:") else "",
                cand_key[4:] if cand_key.startswith("lib:") else "",
                channel,
                title,
                subtitle,
                st_name,
                parent_show,
                f"v:{site}:{cand_key}" if site and cand_key else "",
            ), library=library):
                continue
            return {
                "source": "peer",
                "client_id": cid,
                "device_name": str(entry.get("name") or ("手机" if entry.get("kind") == "phone" else "这台电脑")),
                "title": title,
                "subtitle": subtitle,
                "position": round(max(0.0, pos), 1),
                "duration": round(max(0.0, dur), 1),
                "key": cand_key,
                "channel": channel,
                "site": site,
                "updated_at": updated_at,
            }

    progress = getattr(relay, "pc_progress", None)
    if progress is not None and caller.user is not None:
        for key, rec in progress.rows(caller.user):
            if not isinstance(rec, dict):
                continue
            updated_at = _handoff_float(rec.get("at") or rec.get("updated_at"))
            if updated_at <= 0 or (now - updated_at) > _HANDOFF_MAX_AGE_S:
                continue
            pos = _handoff_float(rec.get("position"))
            if pos < _HANDOFF_MIN_POS_S:
                continue
            dur = _handoff_float(rec.get("duration"))
            raw_done = rec.get("done")
            if raw_done is True:
                continue
            done_set = (
                {str(x) for x in raw_done if isinstance(x, str)}
                if isinstance(raw_done, (list, tuple, set))
                else set()
            )
            bvid = str(rec.get("bvid") or "").strip()
            if bvid and bvid in done_set:
                continue
            if key.startswith("lib:") and key[4:] in done_set:
                continue
            if dur > 0 and pos >= dur - min(home.PROGRESS_END_S, dur * 0.1):
                continue
            title = str(rec.get("title") or rec.get("name") or "").strip()
            rec_name = str(rec.get("name") or "").strip()
            channel = str(rec.get("channel") or "").strip()
            site = str(rec.get("site") or "").strip()
            subtitle = str(rec.get("subtitle") or rec.get("name") or "").strip()
            parent_show = ""
            if library is not None and rec_name and callable(getattr(library, "show_key", None)):
                parent_show = f"show:{library.show_key(rec_name)}"
            if _handoff_is_hidden(hidden, (
                key,
                key[4:] if key.startswith("lib:") else "",
                channel,
                title,
                subtitle,
                rec_name,
                parent_show,
                bvid,
                f"v:{site}:{bvid}" if site and bvid else "",
            ), library=library):
                continue
            return {
                "source": "progress",
                "client_id": "",
                "device_name": str(rec.get("device") or home.PC_NAME),
                "title": title,
                "subtitle": subtitle,
                "position": round(max(0.0, pos), 1),
                "duration": round(max(0.0, dur), 1),
                "key": key,
                "channel": channel,
                "site": site,
                "updated_at": updated_at,
            }

    return None


def _companion_library_items(relay: Relay) -> list[dict]:
    library = getattr(relay, "library", None)
    if library is None:
        return []
    try:
        hidden = _vault_hidden_hashes_for(relay, all_users=True)
        items = library.items()
        entries = library.meta.all() if getattr(library, "meta", None) is not None else {}
        custom_art = library._load_custom_art() if hasattr(library, "_load_custom_art") else {}
        out: list[dict] = []
        seen: set[str] = set()
        for item in items:
            if not isinstance(item, dict):
                continue
            if hidden and vault_mod.is_library_item_hidden(library, hidden, item):
                continue
            item_id = str(item.get("id") or "")
            if not item_id or item_id in seen:
                continue
            key = library.meta_key(item) if hasattr(library, "meta_key") else ""
            poster = ""
            priority = 2
            if key and hasattr(library, "_custom_art_url"):
                custom_url = library._custom_art_url(key, "poster", custom_art)
                if custom_url:
                    poster = custom_url
                    priority = 0
            if not poster and key:
                entry = entries.get(key)
                if isinstance(entry, dict) and entry.get("state") == "matched" and (entry.get("poster") or entry.get("img")):
                    if hasattr(library, "_meta_art_url"):
                        poster = library._meta_art_url(key, entry)
                        priority = 1
            if not poster and item.get("poster"):
                poster = f"api/library/art/{item_id}"
                priority = 2
            if not poster:
                continue
            seen.add(item_id)
            title = str(item.get("title") or item.get("show") or item.get("name") or item_id)
            out.append({"id": item_id, "title": title, "poster": poster, "priority": priority})
        out.sort(key=lambda r: r["priority"])
        return out[:40]
    except Exception:  # noqa: BLE001
        return []


def _companion_pc_now(relay: Relay, caller: Caller) -> dict | None:
    bridge = getattr(relay, "pc_remote", None)
    if bridge is None:
        return None
    try:
        status = bridge.status(_pc_user_key(caller))
    except Exception:  # noqa: BLE001
        return None
    if not isinstance(status, dict) or not status.get("online"):
        return None
    st = status.get("state")
    if not isinstance(st, dict):
        return None
    return {
        "title": str(st.get("title") or st.get("name") or ""),
        "position": float(st.get("position") or 0.0),
        "duration": float(st.get("duration") or 0.0),
        "paused": bool(st.get("paused")),
        "updated_at": float(st.get("updated_at") or 0.0),
    }


def _companion_device_summary(relay: Relay, caller: Caller) -> dict | None:
    try:
        dev = relay.target(caller)
        playing = relay._playing(dev)
    except Exception:  # noqa: BLE001
        return None
    if not dev:
        return None
    device_info = playing.get("device") if isinstance(playing.get("device"), dict) else {}
    return {
        "id": dev.get("id") or "",
        "name": dev.get("name") or "小电视",
        "online": bool(playing.get("online")),
        "channel": playing.get("channel") or "",
        "audio_only": bool(device_info.get("audio_only")) if device_info else False,
        "pet": device_info.get("pet") if device_info else None,
    }


def _stream_handler(relay: Relay):
    class StreamHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.0"

        def do_GET(self):
            path = urllib.parse.urlsplit(self.path).path
            if path.startswith("/info/"):
                self._info(path)
                return
            if relay.tenant:
                match = _DEVICE_CHANNEL.match(path)
                if not match:
                    self.send_error(404)
                    return
                relay.play(match.group(2), self, slot=match.group(1))
                return
            match = _CHANNEL.match(path)
            if not match:
                self.send_error(404)
                return
            relay.play(match.group(1), self)

        def _info(self, path: str) -> None:
            if relay.tenant:
                match = _DEVICE_INFO.match(path)
                info = relay.stream_info(match.group(2), slot=match.group(1)) if match else None
            else:
                match = _INFO.match(path)
                info = relay.stream_info(match.group(1)) if match else None
            if info is None:
                self.send_error(404)
                return
            body = json.dumps(info, ensure_ascii=False).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_args):
            pass

    return StreamHandler


def _manage_handler(relay: Relay):
    class ManageHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def _path(self) -> str:
            path = urllib.parse.urlsplit(self.path).path
            # nginx 把 /tv/ 去掉前缀转进来；直接访问本端口时也接受带前缀的路径。
            if path == "/tv" or path.startswith("/tv/"):
                path = path[3:] or "/"
            return path

        def _query(self) -> dict:
            return {k: v[0] for k, v in urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query).items()}

        def _session_id(self) -> str:
            raw = self._cookie() or self.headers.get("Authorization") or self.headers.get("X-Key") or ""
            if not raw:
                return "default"
            return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]

        def _cookie(self) -> str:
            jar = http.cookies.SimpleCookie()
            try:
                jar.load(self.headers.get("Cookie") or "")
            except http.cookies.CookieError:
                return ""
            morsel = jar.get(COOKIE)
            return morsel.value if morsel else ""

        def _ip(self) -> str:
            """手机的地址：经 nginx 转进来时看 X-Real-IP（只信本机转来的）。只用来记网段。"""
            peer = self.client_address[0]
            forwarded = self.headers.get("X-Real-IP") or ""
            return forwarded.strip() if peer in ("127.0.0.1", "::1") and forwarded else peer

        def _agent(self) -> str:
            return (self.headers.get("User-Agent") or "")[:160]

        def _session_caller(self, token: str | None) -> Caller | None:
            info = relay.accounts.session(token)
            if info is None:
                return None
            return Caller(user=info["user_id"], role=info["role"], device=info["device_id"], name=info["name"])

        def _caller(self) -> Caller | None:
            """这个请求是谁：单用户时持有密钥或登录过就是 LEGACY；多用户时按会话认人，密钥是管理员。"""
            if not relay.tenant:
                ok = (relay.key_ok(self.headers.get("X-Key"))
                      or relay.state.session_ok(self._cookie(), relay.clock()))
                return LEGACY if ok else None
            if relay.key_ok(self.headers.get("X-Key")):
                admin = relay.accounts.admin_id()
                user = relay.accounts.user(admin) if admin is not None else None
                return Caller(user=admin, role="admin", name=user["name"]) if user else None
            return self._session_caller(self._cookie())

        def _device_scoped(self, caller: Caller, path: str, device: str | None) -> Caller:
            """多用户：带密钥、点名设备的单设备遥控（电视服务的语音命令）当作那台设备的访客。

            密钥在多用户时是管理员，只能遥控管理员自己的设备；而电视服务要替连着它的任何一台
            已绑定设备做事（谁的都可能），又只该动那一台。访客正好是这个范围。手机（cookie）不受影响。"""
            if (relay.tenant and device and relay.key_ok(self.headers.get("X-Key"))
                    and (path in _DEVICE_SCOPED or _EPISODES.match(path) or _EPISODE_PLAY.match(path))):
                return Caller(role="guest", device=device, name="电视服务")
            return caller

        def _session_ok(self, token: str | None) -> bool:
            if not relay.tenant:
                return relay.state.session_ok(token, relay.clock())
            return self._session_caller(token) is not None

        def _https(self) -> bool:
            """这个请求是不是经 HTTPS 来的。云端（nginx 后面）一律当作是；自建模式看前端（server/front.py）
            给的 X-Forwarded-Proto，而且只信本机转来的，和 X-Real-IP 一样。"""
            if relay.selfhost is None:
                return True
            proto = (self.headers.get("X-Forwarded-Proto") or "").strip().lower()
            return self.client_address[0] in ("127.0.0.1", "::1") and proto == "https"

        def _cookie_header(self, token: str) -> str:
            # 明文 HTTP 的局域网地址上，浏览器不保存带 Secure 的 cookie：自建时只有 HTTPS 才带。
            secure = "Secure; " if self._https() else ""
            return (f"{COOKIE}={token}; HttpOnly; {secure}SameSite=Lax; Path=/tv/; "
                    f"Max-Age={SESSION_S}")

        def _send(self, code: int, body: bytes, kind: str, headers: dict | None = None) -> None:
            self.send_response(code)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            # 默认不缓存；静态文件（ASSETS）自己给 Cache-Control，不能再叠一个 no-store（叠了就一直不缓存）。
            if "Cache-Control" not in (headers or {}):
                self.send_header("Cache-Control", "no-store")
            # 网址里可能带着密钥或扫码码，不能经 Referer 带到别处。
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("X-Content-Type-Options", "nosniff")
            for name, value in (headers or {}).items():
                self.send_header(name, value)
            if self.command in ("POST", "DELETE") and not getattr(self, "_read_body", True):
                # 没读请求体就回答了（登录失效的 404、跨站的请求……）：体还留在连接里，浏览器复用这条连接时
                # 下一个请求会被当成它的后半截（501）。关掉这条连接。
                self.send_header("Connection", "close")
                self.close_connection = True
            self.end_headers()
            self.wfile.write(body)

        def _json(self, data: dict, code: int = 200, headers: dict | None = None) -> None:
            raw = json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
            body = raw
            out_headers = dict(headers) if headers else {}

            def _merge_vary(target: dict) -> None:
                vary_key = next((k for k in target if k.lower() == "vary"), None)
                if vary_key is None:
                    target["Vary"] = "Accept-Encoding"
                else:
                    parts = [p.strip() for p in str(target[vary_key]).split(",") if p.strip()]
                    if not any(p.lower() == "accept-encoding" for p in parts):
                        parts.append("Accept-Encoding")
                    target[vary_key] = ", ".join(parts)

            if (self.command == "GET" and code == 200 and len(raw) >= 2048
                    and not any(k.lower() == "etag" for k in out_headers)):
                etag = f'W/"{hashlib.sha256(raw).hexdigest()[:16]}"'
                out_headers["ETag"] = etag
                if static._matches(self.headers.get("If-None-Match"), etag):
                    _merge_vary(out_headers)
                    cache_key = next((k for k in out_headers if k.lower() == "cache-control"), None)
                    vary_key = next((k for k in out_headers if k.lower() == "vary"), None)
                    self.send_response(304)
                    self.send_header("Cache-Control", out_headers[cache_key] if cache_key is not None else "no-store")
                    self.send_header("Referrer-Policy", "no-referrer")
                    self.send_header("X-Content-Type-Options", "nosniff")
                    self.send_header("ETag", etag)
                    self.send_header("Vary", out_headers[vary_key])
                    skip = {
                        "cache-control", "referrer-policy", "x-content-type-options",
                        "etag", "vary", "content-encoding", "content-length", "content-type",
                    }
                    for name, value in out_headers.items():
                        if name.lower() not in skip:
                            self.send_header(name, value)
                    self.end_headers()
                    return

            if (len(raw) >= 2048
                    and not any(k.lower() == "content-encoding" for k in out_headers)
                    and static.accepts_gzip(self.headers.get("Accept-Encoding"))):
                gz = gzip.compress(raw, compresslevel=5, mtime=0)
                if len(gz) < len(raw):
                    body = gz
                    out_headers["Content-Encoding"] = "gzip"
                    _merge_vary(out_headers)
            self._send(code, body, "application/json; charset=utf-8", out_headers)

        def _json_cached(self, cache_key: tuple, builder, code: int = 200, headers: dict | None = None) -> None:
            raw, gz, etag = relay.resp_cache.get_or_build(cache_key, builder)
            out_headers = dict(headers) if headers else {}
            out_headers["ETag"] = etag

            def _merge_vary(target: dict) -> None:
                vary_key = next((k for k in target if k.lower() == "vary"), None)
                if vary_key is None:
                    target["Vary"] = "Accept-Encoding"
                else:
                    parts = [p.strip() for p in str(target[vary_key]).split(",") if p.strip()]
                    if not any(p.lower() == "accept-encoding" for p in parts):
                        parts.append("Accept-Encoding")
                    target[vary_key] = ", ".join(parts)

            if self.command == "GET" and static._matches(self.headers.get("If-None-Match"), etag):
                _merge_vary(out_headers)
                cache_hdr = next((k for k in out_headers if k.lower() == "cache-control"), None)
                vary_hdr = next((k for k in out_headers if k.lower() == "vary"), None)
                self.send_response(304)
                self.send_header("Cache-Control", out_headers[cache_hdr] if cache_hdr is not None else "no-store")
                self.send_header("Referrer-Policy", "no-referrer")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("ETag", etag)
                self.send_header("Vary", out_headers[vary_hdr])
                skip = {
                    "cache-control", "referrer-policy", "x-content-type-options",
                    "etag", "vary", "content-encoding", "content-length", "content-type",
                }
                for name, value in out_headers.items():
                    if name.lower() not in skip:
                        self.send_header(name, value)
                self.end_headers()
                return

            if gz is not None and static.accepts_gzip(self.headers.get("Accept-Encoding")):
                out_headers["Content-Encoding"] = "gzip"
                _merge_vary(out_headers)
                self._send(code, gz, "application/json; charset=utf-8", out_headers)
                return

            if gz is not None:
                _merge_vary(out_headers)
            self._send(code, raw, "application/json; charset=utf-8", out_headers)

        def _stat_mtime_ns(self, path) -> tuple[int, int, int]:
            if path is None:
                return (0, 0, 0)
            try:
                st = os.stat(path)
                return (st.st_mtime_ns, st.st_size, st.st_ino)
            except OSError:
                return (0, 0, 0)

        def _store_path(self, attr: str, user: int | None = None):
            svc = getattr(relay, attr, None)
            store = getattr(svc, "store", None) if svc is not None else None
            if store is None:
                return None
            path_attr = getattr(store, "path", None)
            if callable(path_attr):
                if user is None:
                    return None
                try:
                    return path_attr(user)
                except Exception:  # noqa: BLE001
                    return None
            return path_attr

        def _vault_cache_sig(self, uid: str, sid: str) -> tuple:
            vault = getattr(relay, "vault", None)
            if vault is None:
                return ((), False)
            root = getattr(vault, "root", None)
            mtimes: list[tuple[str, int]] = []
            if root is not None:
                root_path = Path(root)
                if root_path.is_dir():
                    try:
                        for fpath in sorted(root_path.glob("*.json")):
                            if fpath.name.startswith("."):
                                continue
                            mtimes.append((fpath.name, self._stat_mtime_ns(fpath)))
                    except OSError:
                        pass
            unlocked = False
            if uid and callable(getattr(vault, "is_unlocked", None)):
                try:
                    unlocked = bool(vault.is_unlocked(uid, sid))
                except Exception:  # noqa: BLE001
                    unlocked = False
            return (tuple(mtimes), unlocked)

        def _cached_read_routes(self, path: str) -> bool:
            if path == watchstats.PATH:
                caller = watchstats.caller_of(self, relay)
                if caller is None:
                    self._not_found()
                    return True
                query = self._query()
                days = watchstats._parse_days(query.get("days"))
                month = watchstats._parse_month(query.get("month"))
                pc_prog = getattr(relay, "pc_progress", None)
                lib = getattr(relay, "library", None)
                uid = _pc_user_key(caller)
                sid = self._session_id()
                day_key = time.strftime("%Y-%m-%d", time.localtime(float(relay.clock())))
                cache_key = (
                    "stats.watch",
                    caller.user,
                    days,
                    month,
                    day_key,
                    self._stat_mtime_ns(getattr(pc_prog, "path", None)),
                    self._stat_mtime_ns(self._store_path("cnplat", caller.user)),
                    self._stat_mtime_ns(getattr(lib, "index_path", None)),
                    self._stat_mtime_ns(getattr(getattr(lib, "meta", None), "path", None)),
                    self._stat_mtime_ns(getattr(lib, "custom_art_file", None)),
                    self._stat_mtime_ns(getattr(getattr(lib, "versions", None), "path", None)),
                    self._stat_mtime_ns(self._store_path("favorites", caller.user)),
                    self._stat_mtime_ns(self._store_path("bookmarks", caller.user)),
                    self._stat_mtime_ns(self._store_path("playlists", caller.user)),
                    self._vault_cache_sig(uid, sid),
                    self._stat_mtime_ns(getattr(relay.kids, "path", None)),
                )
                hidden = _vault_hidden_hashes_for(relay, uid, sid, all_users=False)
                self._json_cached(
                    cache_key,
                    lambda: watchstats.stats(relay, caller, days=days, month=month, hidden_hashes=hidden),
                )
                return True
            if path == collections.PREFIX:
                caller = collections.caller_of(self, relay)
                if caller is None:
                    self._not_found()
                    return True
                pc_prog = getattr(relay, "pc_progress", None)
                lib = getattr(relay, "library", None)
                libtags = getattr(relay, "libtags", None)
                uid = _pc_user_key(caller)
                sid = self._session_id()
                day_key = time.strftime("%Y-%m-%d", time.localtime(float(relay.clock())))
                cache_key = (
                    "collections",
                    caller.user,
                    day_key,
                    self._stat_mtime_ns(getattr(pc_prog, "path", None)),
                    self._stat_mtime_ns(getattr(lib, "index_path", None)),
                    self._stat_mtime_ns(getattr(getattr(lib, "meta", None), "path", None)),
                    self._stat_mtime_ns(getattr(lib, "custom_art_file", None)),
                    self._stat_mtime_ns(getattr(getattr(lib, "versions", None), "path", None)),
                    self._stat_mtime_ns(self._store_path("collections")),
                    libtags.mtime_ns() if libtags is not None else 0,
                    self._vault_cache_sig(uid, sid),
                    self._stat_mtime_ns(getattr(relay.kids, "path", None)),
                )
                hidden = _vault_hidden_hashes_for(relay, uid, sid, all_users=False)
                kr = _kids_restriction(relay, caller)
                kids_tags = kr["allowed_tags"] if kr["enabled"] else None
                self._json_cached(
                    cache_key,
                    lambda: relay.collections.list_all(
                        caller,
                        user_tags=libtags.user_map(uid) if libtags is not None else None,
                        hidden_hashes=hidden,
                        kids_tags=kids_tags,
                    ),
                )
                return True
            return False

        def _is_public_tunnel(self) -> bool:
            if self.headers.get("X-Front-Public") != "1":
                return False
            peer = (self.client_address or ("",))[0]
            return peer in ("127.0.0.1", "::1", "::ffff:127.0.0.1")

        def _is_lan_direct(self) -> bool:
            return is_lan_ip(self._ip()) and not self._is_public_tunnel()

        def _is_local_loopback(self) -> bool:
            if self.headers.get("X-Front-Local") == "1":
                peer = (self.client_address or ("",))[0]
                return peer in ("127.0.0.1", "::1", "::ffff:127.0.0.1")
            return library_api.loopback(self)

        def _send_reconnect(self) -> None:
            if self._is_local_loopback():
                page = console.RECONNECT_PAGE.replace(
                    b"<head>", b'<head>\n<meta name="tv-local-hint" content="1">', 1
                )
                self._send(200, page, "text/html; charset=utf-8", console.PAGE_HEADERS)
            else:
                static.send(self, console.PACKED_PAGES["reconnect"], console.PAGE_HEADERS)

        def _library_progress(self, caller: Caller) -> dict | None:
            store = getattr(relay, "pc_progress", None)
            if store is None or caller.user is None:
                return None
            return {k[4:]: rec for k, rec in store.rows(caller.user) if k.startswith("lib:")}

        def _not_found(self) -> None:
            self._send(404, NOT_FOUND.encode(), "text/html; charset=utf-8")

        def _edition_off(self, path: str) -> bool:
            """精简版拦掉的接口回 410（不是 404：控制台把 404 当成登录失效）。"""
            if not edition.blocked(path):
                return False
            self._json({"ok": False, "error": edition.OFF_MESSAGE, "edition": "lite"}, 410)
            return True

        def _login(self) -> None:
            """验证过密钥或扫码码：发一个 180 天的会话 cookie，跳到遥控页。多用户时登录的是管理员。"""
            if relay.tenant:
                admin = relay.accounts.admin_id()
                if admin is None:
                    self._not_found()
                    return
                token = relay.accounts.new_session(admin, "phone", user_agent=self._agent(), ip=self._ip())
                relay.accounts.audit("login.key", admin, self._ip())
            else:
                token = relay.state.new_session(relay.clock())
                relay.state.save()
            # 会话也放进跳转后的网址：iPhone 加到桌面的网页应用不和 Safari 共用 cookie，
            # 从这个页面「添加到主屏幕」，图标会记住带会话的网址。它只是可作废的会话，不是密钥。
            self._send(302, b"", "text/plain",
                       {"Location": f"/tv/?s={token}", "Set-Cookie": self._cookie_header(token)})

        def _body(self, limit: int = MAX_BODY_BYTES):
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                length = -1
            if not 0 < length <= limit:
                return None
            self._read_body = True
            try:
                body = json.loads(self.rfile.read(length))
            except ValueError:
                return None
            return body if isinstance(body, dict) else None

        def _serve_localdrop(self, path: str, head_only: bool = False) -> None:
            if not localdrop.is_loopback_request(self):
                localdrop.send_forbidden(self, head_only=head_only)
                return
            token = path[len(localdrop.STREAM_PREFIX):] if path.startswith(localdrop.STREAM_PREFIX) else ""
            if not token or "/" in token or not relay.localdrop_store.serve_range(self, token, head_only=head_only):
                if head_only:
                    self.send_response(404)
                    self.send_header("Content-Length", "0")
                    self.send_header("Cache-Control", "no-store")
                    self.end_headers()
                else:
                    self._not_found()

        def _head_empty(self, status: int) -> None:
            self.send_response(status)
            self.send_header("Content-Length", "0")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()

        def do_HEAD(self):
            path = self._path()
            if path.startswith(localdrop.STREAM_PREFIX):
                self._serve_localdrop(path, head_only=True)
                return
            if dlna.media(self, relay, path, head_only=True):
                return
            if path == "/api/kiosk/art":
                self._serve_kiosk_art(head_only=True)
                return
            caller = self._caller()
            if caller is None or caller.guest or (relay.tenant and caller.user is None):
                self._head_empty(404)
                return
            if path.startswith(_DVR_FILE_PREFIX):
                rec_id = path[len(_DVR_FILE_PREFIX):]
                if (
                    relay.dvr is None
                    or not rec_id
                    or "/" in rec_id
                    or not relay.dvr.serve_download(self, _pc_user_key(caller), rec_id, head_only=True)
                ):
                    self._head_empty(404)
                return
            if path.startswith(_CLIP_DOWNLOAD_PREFIX):
                clip_id = path[len(_CLIP_DOWNLOAD_PREFIX):]
                if (
                    relay.clipper is None
                    or not clip_id
                    or "/" in clip_id
                    or not relay.clipper.serve_download(self, _pc_user_key(caller), clip_id, head_only=True)
                ):
                    self._head_empty(404)
                return
            lib_match = library_api._FILE.match(path)
            if lib_match:
                lib = getattr(relay, "library", None)
                if lib is None:
                    self._head_empty(404)
                    return
                uid = _pc_user_key(caller)
                hidden = _vault_hidden_hashes_for(relay, uid, self._session_id(), all_users=False)
                if hidden and vault_mod.is_library_item_hidden(lib, hidden, lib_match.group(1)):
                    self._head_empty(404)
                    return
                kr = _kids_restriction(relay, caller)
                if kr["enabled"]:
                    if kr["limit_reached"]:
                        self._head_empty(403)
                        return
                    f_item = lib.item(lib_match.group(1))
                    if f_item is not None:
                        utags = relay.libtags.user_map(uid) if relay.libtags is not None else None
                        probe = f_item
                        if not f_item.get("category") and callable(getattr(lib, "_infer_category", None)):
                            folder = str(f_item.get("folder") or str(f_item.get("path") or "").rpartition("/")[0])
                            if lib._infer_category(str(f_item.get("kind") or ""), None, folder) == "anime":
                                probe = dict(f_item, category="anime")
                        if not kids_mod.kids_allows_item(lib, probe, kr["allowed_tags"], user_tags=utags):
                            self._head_empty(403)
                            return
                lib.serve_file(self, lib_match.group(1), head_only=True)
                return
            self._head_empty(404)

        def _serve_kiosk_art(self, head_only: bool = False) -> None:
            def _fail(status: int = 404) -> None:
                if head_only:
                    self._head_empty(status)
                elif status == 401:
                    self._json({"ok": False, "error": "访客链接无效或已过期"}, 401)
                else:
                    self._not_found()

            if getattr(relay, "kiosk", None) is None or not self._is_lan_direct():
                _fail(404)
                return
            if relay.kiosk.verify_token(_kiosk_token_of(self)) is None:
                _fail(401)
                return
            library = getattr(relay, "library", None)
            if library is None:
                _fail(404)
                return
            q = self._query()
            kind = (q.get("kind") or "").strip().lower()
            art_id = (q.get("id") or q.get("key") or "").strip()
            if kind not in ("art", "meta", "custom") or not art_id or "/" in art_id or "\\" in art_id or ".." in art_id or "\x00" in art_id:
                _fail(404)
                return
            hidden = _vault_hidden_hashes_for(relay, all_users=True)
            data: bytes | None = None
            ctype = "image/jpeg"
            if kind == "art":
                if not library_api._ID.match(art_id):
                    _fail(404)
                    return
                if hidden and vault_mod.is_library_item_hidden(library, hidden, art_id):
                    _fail(404)
                    return
                item = library.item(art_id)
                if not isinstance(item, dict) or not item.get("poster"):
                    _fail(404)
                    return
                src = next((s for s in library._load_sources() if s["id"] == item.get("source")), None)
                if src is None:
                    _fail(404)
                    return
                ctype = library_api.IMAGE_TYPES.get(library_api._ext(item["poster"]), "image/jpeg")
                data = library._art_bytes(src, item["poster"])
            elif kind == "meta":
                if not library_api._META_KEY.match(art_id):
                    _fail(404)
                    return
                if hidden and vault_mod.is_library_item_hidden(library, hidden, art_id):
                    _fail(404)
                    return
                meta_obj = getattr(library, "meta", None)
                entry = None
                if meta_obj is not None:
                    getter = getattr(meta_obj, "get", None)
                    if callable(getter):
                        entry = getter(art_id)
                    elif callable(getattr(meta_obj, "all", None)):
                        all_entries = meta_obj.all()
                        if isinstance(all_entries, dict):
                            entry = all_entries.get(art_id)
                if not isinstance(entry, dict) or entry.get("state") != "matched":
                    _fail(404)
                    return
                poster = str(entry.get("poster") or "")
                root_real = os.path.realpath(str(library.art_dir))
                fpath = (
                    os.path.realpath(str(Path(library.art_dir) / poster))
                    if (poster and library_api._POSTER_FILE.match(poster))
                    else ""
                )
                if not (fpath and library_api._inside(root_real, fpath) and os.path.isfile(fpath)):
                    poster = ""
                    if hasattr(library, "_poster"):
                        poster = str(library._poster(entry) or "")
                        if poster and hasattr(meta_obj, "put"):
                            meta_obj.put(art_id, dict(entry, poster=poster))
                    if not poster or not library_api._POSTER_FILE.match(poster):
                        _fail(404)
                        return
                    root_real = os.path.realpath(str(library.art_dir))
                    fpath = os.path.realpath(str(Path(library.art_dir) / poster))
                    if not library_api._inside(root_real, fpath) or not os.path.isfile(fpath):
                        _fail(404)
                        return
                ctype = library_api.IMAGE_TYPES.get(library_api._ext(poster), "image/jpeg")
                try:
                    data = Path(fpath).read_bytes()
                except OSError:
                    data = None
            else:
                if not library_api._CUSTOM_ART_NAME.match(art_id):
                    _fail(404)
                    return
                if hidden and hasattr(library, "_load_custom_art"):
                    mapping = library._load_custom_art()
                    for owner_key, slots in mapping.items():
                        if isinstance(slots, dict) and art_id in slots.values():
                            if vault_mod.is_library_item_hidden(library, hidden, owner_key):
                                _fail(404)
                                return
                root_real = os.path.realpath(str(library.custom_art_dir))
                raw_path = Path(library.custom_art_dir) / art_id
                if raw_path.is_symlink():
                    _fail(404)
                    return
                fpath = os.path.realpath(str(raw_path))
                if not library_api._inside(root_real, fpath) or not os.path.isfile(fpath):
                    _fail(404)
                    return
                ctype = library_api.IMAGE_TYPES.get(library_api._ext(art_id), "image/jpeg")
                try:
                    data = Path(fpath).read_bytes()
                except OSError:
                    data = None
            if not data:
                _fail(404)
                return
            if head_only:
                self.send_response(200)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "private, max-age=300")
                self.send_header("Referrer-Policy", "no-referrer")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.end_headers()
                return
            self._send(200, data, ctype, {
                "Cache-Control": "private, max-age=300",
            })

        def do_GET(self):
            try:
                self._get()
            except NotFound:
                self._not_found()

        def do_POST(self):
            self._read_body = not (self.headers.get("Content-Length") or "0").strip("0 ")
            if not console.same_origin(self.headers):
                self._not_found()       # 跨站来的（表单、别的网站的脚本）
                return
            try:
                self._post()
            except NotFound:
                self._not_found()

        def do_DELETE(self):
            self._read_body = not (self.headers.get("Content-Length") or "0").strip("0 ")
            if not console.same_origin(self.headers):
                self._not_found()
                return
            try:
                self._delete()
            except NotFound:
                self._not_found()

        def _get(self):
            path = self._path()
            if path.startswith(localdrop.STREAM_PREFIX):
                self._serve_localdrop(path, head_only=False)
                return
            if self._edition_off(path):
                return
            if path == "/kiosk":
                if getattr(relay, "kiosk", None) is None or not self._is_lan_direct():
                    self._not_found()
                    return
                kiosk_path = _ASSET_DIR / "kiosk.html"
                try:
                    data = kiosk_path.read_bytes()
                except OSError:
                    self._not_found()
                    return
                self._send(200, data, "text/html; charset=utf-8", {
                    "Cache-Control": "no-store",
                    "Content-Security-Policy": _KIOSK_CSP,
                })
                return
            if path == "/api/kiosk/catalog":
                kiosk_store = getattr(relay, "kiosk", None)
                if kiosk_store is None or not self._is_lan_direct():
                    self._not_found()
                    return
                session = kiosk_store.verify_token(_kiosk_token_of(self))
                if session is None:
                    self._json({"ok": False, "error": "访客链接无效或已过期"}, 401)
                    return
                hidden = _vault_hidden_hashes_for(relay, all_users=True)
                movies, shows = libinsights.safe_kiosk_library(relay, hidden_hashes=hidden)
                self._json({
                    "ok": True,
                    "label": session.get("label") or "",
                    "expires_at": session.get("expires_at") or 0,
                    "channels": libinsights.safe_live_channels(relay),
                    "movies": movies,
                    "shows": shows,
                    "requests": list(session.get("requests") or []),
                })
                return
            if path == "/api/kiosk/art":
                self._serve_kiosk_art()
                return
            if path == "/sw.js":
                static.send(self, console.PACKED_SW, {"Cache-Control": "no-cache", "Service-Worker-Allowed": "/tv/"})
                return
            if path in ASSETS:
                kind, data = ASSETS[path]
                if relay.selfhost is not None and data is ASSETS["/wifi"][1]:
                    # 自建：服务器栏填设备该连的地址（setup.wifi_page），不缓存，地址可能刚记下。
                    self._send(200, setup.wifi_page(relay, data), kind)
                    return
                # 启动时压好的那份（PACKED，static.py）：浏览器收 gzip 就给它，ETag 两种各一个。
                item = PACKED.get(path)
                if item is None or item.data is not data:
                    item = static.pack(kind, data)
                static.send(self, item, {"Cache-Control": "public, max-age=86400"})
                return
            # 自建模式：第一个管理员（/tv/setup）；还没设置时别的页面都指向它（setup.py）。
            if setup.get(self, relay, path):
                return
            if path in ("/api/admin/webhooks", "/api/admin/backup/diff"):
                caller = self._caller()
                if caller is None or caller.role != "admin" or caller.guest:
                    self._not_found()
                    return
                if path == "/api/admin/webhooks":
                    if relay.webhooks is None:
                        self._not_found()
                        return
                    self._json(relay.webhooks.get_config())
                    return
                data_dir = _admin_backup_dir(relay)
                if data_dir is None:
                    self._not_found()
                    return
                backups_dir = data_dir / "backups"
                name = self._query().get("name")
                if name:
                    if not _DAILY_BACKUP_NAME.fullmatch(name):
                        self._json({"ok": False, "error": "备份文件名无效"}, 400)
                        return
                    archive_path = backups_dir / name
                    if not archive_path.is_file() or archive_path.is_symlink():
                        self._json({"ok": False, "error": "找不到指定的备份文件"}, 404)
                        return
                else:
                    daily = selfhost_backup.daily_list(data_dir)
                    if not daily:
                        self._json({"ok": True, "empty": True})
                        return
                    archive_path = backups_dir / daily[0]["name"]
                try:
                    diff = selfhost_backup.diff_against_current(data_dir, archive_path)
                except selfhost_backup.BackupError as error:
                    self._json({"ok": False, "error": str(error)}, 400)
                    return
                self._json(diff)
                return
            if relay.tenant and (path == "/api/pansou" or path.startswith("/api/pansou/")
                                 or path == "/api/cnplat" or path.startswith("/api/cnplat/")):
                _kr = _kids_restriction(relay, self._caller())
                if _kr["enabled"]:
                    self._json({"ok": False, "error": "儿童模式下已禁用该功能"}, 403)
                    return
            if relay.tenant and path == watchcal.PATH:
                _wc_caller = watchcal.caller_of(self, relay)
                if _wc_caller is None:
                    self._not_found()
                    return
                _wc_q = self._query()
                _wc_days = watchcal._clamp_days(_wc_q.get("days")) if "days" in _wc_q and _wc_q.get("days") not in (None, "") else watchcal.DEFAULT_DAYS
                _wc_uid = _pc_user_key(_wc_caller)
                _wc_hidden = _vault_hidden_hashes_for(relay, _wc_uid, self._session_id(), all_users=False)
                _wc_kr = _kids_restriction(relay, _wc_caller)
                _wc_kids = _wc_kr["allowed_tags"] if _wc_kr["enabled"] else None
                _wc_utags = relay.libtags.user_map(_wc_uid) if (_wc_kids is not None and relay.libtags is not None) else None
                self._json(watchcal.calendar(
                    relay, _wc_caller, days=_wc_days,
                    hidden_hashes=_wc_hidden, kids_tags=_wc_kids, user_tags=_wc_utags,
                ))
                return
            # 电脑版和扫码登录（阶段 2）：页面、票据、登录列表……见 console.py；总后台（阶段 3）见 admin.py。
            if relay.tenant and (console.get(self, relay, path) or admin.get(self, relay, path)
                                 or ytsettings.get(self, relay, path) or bililogin.get(self, relay, path)
                                 or websites.get(self, relay, path) or updates.get(self, relay, path)
                                 or platlive.get(self, relay, path)
                                 or bilifav.get(self, relay, path)
                                 or accountfeeds.get(self, relay, path) or follows.get(self, relay, path)
                                 or favorites.get(self, relay, path)
                                 or playlists.get(self, relay, path)
                                 or dlna.get(self, relay, path)
                                 or bookmarks.get(self, relay, path)
                                 or subsearch.get(self, relay, path)
                                 or watchcal.get(self, relay, path)
                                 or self._cached_read_routes(path)
                                 or watchstats.get(self, relay, path)
                                 or collections.get(self, relay, path)
                                 or watchrules.get(self, relay, path)
                                 or pansou.get(self, relay, path)
                                 or cnplat.get(self, relay, path)
                                 or wallpaper.get(self, relay, path)):
                return
            # 在电脑上看的列表和段（watch.py）：只认地址里的令牌，不看登录；没开这个功能时 404。
            # 片库给中转自己的 ffmpeg 的文件（library.raw）：只认本机直接连进来的、带令牌的。
            if watch_pc.get(self, relay, path) or vod.get(self, relay, path) or library_api.raw(self, relay, path) \
                    or dlna.media(self, relay, path):
                return
            if relay.tenant:
                # 扫设备二维码、绑定码、邀请链接：落地页不用登录，页面里的脚本再带着 cookie 问接口。
                if relay.claim_route(path, _JOIN_SHORT, _JOIN):
                    static.send(self, PACKED_PAGES["join"], console.PAGE_HEADERS)
                    return
                match = relay.claim_route(path, _BIND_INFO_SHORT, _BIND_INFO)
                if match:
                    # 没登录、或只是访客：可以「创建账号并绑定」；登录了的手机走下面原来的绑定确认。
                    member = self._caller()
                    if member is None or member.guest or member.user is None:
                        self._json(relay.bind_preview(match.group(1), self._ip()))
                        return
                match = _INVITE_INFO.match(path)
                if match:
                    invite = relay.accounts.invite(match.group(1))
                    self._json({"ok": True, "name": invite["name"]} if invite else
                               {"ok": False, "error": "这个邀请已经用过或过期了，请向管理员要一个新的"})
                    return
            else:
                match = _CODE.match(path)
                if match:
                    if relay.code_ok(match.group(1)):
                        self._login()
                    else:
                        self._not_found()
                    return
            if path == "/" and relay.key_ok(self._query().get("k")):
                self._login()
                return
            session = self._query().get("s")
            if path == "/" and self._session_ok(session):
                # 从桌面图标打开：网址里的会话有效，补上 cookie，后续接口调用就带着它。
                static.send(self, PACKED_PAGES["remote"], dict(console.CONSOLE_HEADERS, **{"Set-Cookie": self._cookie_header(session)}))
                return
            if relay.selfhost is not None and not setup.pending(relay) and relay.lan_auth is not None:
                if path == "/reconnect":
                    if not is_lan_ip(self._ip()):
                        self._not_found()
                        return
                    self._send_reconnect()
                    return
                if path == "/api/lan-auth/poll":
                    if not is_lan_ip(self._ip()):
                        self._not_found()
                        return
                    q = self._query()
                    ans = relay.lan_auth.poll(q.get("id") or "", q.get("s") or "")
                    if ans.get("state") == "approved" and ans.get("token"):
                        token = ans["token"]
                        self._json({"ok": True, "state": "approved", "token": token,
                                    "redirect": f"/tv/?s={token}"},
                                   headers={"Set-Cookie": self._cookie_header(token)})
                    else:
                        self._json({"ok": True, **ans})
                    return
            caller = self._caller()
            if caller is None:
                if path == "/" and relay.selfhost is not None and not setup.pending(relay) \
                        and relay.lan_auth is not None:
                    accept = (self.headers.get("Accept") or "").lower()
                    if "text/html" in accept and is_lan_ip(self._ip()):
                        self._send_reconnect()
                        return
                self._not_found()
                return
            device = self._query().get("device") or None
            caller = self._device_scoped(caller, path, device)
            if path in ("/api/library/browse", "/api/library/recent"):
                library = getattr(relay, "library", None)
                if library is None or caller.guest or (relay.tenant and caller.user is None):
                    self._not_found()
                    return
                uid = _pc_user_key(caller)
                q = self._query()
                progress = self._library_progress(caller)
                hidden = _vault_hidden_hashes_for(relay, uid, self._session_id(), all_users=False)
                kr = _kids_restriction(relay, caller)
                kids_tags = kr["allowed_tags"] if kr["enabled"] else None
                user_tags = relay.libtags.user_map(uid) if (kids_tags is not None and relay.libtags is not None) else None
                if path == "/api/library/browse":
                    ans = libbrowse.browse(
                        library,
                        source_id=q.get("source") or q.get("source_id") or "",
                        rel_dir=q.get("dir") or "",
                        sort=q.get("sort") or "recent",
                        progress=progress,
                        hidden_hashes=hidden,
                        kids_tags=kids_tags,
                        user_tags=user_tags,
                    )
                    self._json(ans, 200 if ans.get("ok") else 400)
                else:
                    try:
                        limit = max(1, min(100, int(q.get("limit") or 40)))
                    except ValueError:
                        limit = 40
                    self._json(libbrowse.recent(
                        library,
                        limit=limit,
                        progress=progress,
                        hidden_hashes=hidden,
                        kids_tags=kids_tags,
                        user_tags=user_tags,
                    ))
                return
            if path == "/api/library/tags":
                if relay.libtags is None or caller.guest or (relay.tenant and caller.user is None):
                    self._not_found()
                else:
                    self._json(relay.libtags.list_all(_pc_user_key(caller)))
                return
            if path == "/api/library/upgrade-radar":
                if caller.guest:
                    self._not_found()
                    return
                uid = _pc_user_key(caller)
                q = self._query()
                try:
                    min_rating = float(q.get("min_rating") or 7.5)
                except ValueError:
                    min_rating = 7.5
                user_tags = relay.libtags.user_map(uid) if relay.libtags is not None else None
                hidden = _vault_hidden_hashes_for(relay, uid, self._session_id(), all_users=False)
                ans = libinsights.upgrade_radar(
                    relay, caller, min_rating=min_rating, user_tags=user_tags, hidden_hashes=hidden,
                )
                kr = _kids_restriction(relay, caller)
                if kr["enabled"] and isinstance(ans.get("items"), list):
                    lib = getattr(relay, "library", None)
                    filtered = [it for it in ans["items"] if kids_mod.kids_allows_item(lib, it, kr["allowed_tags"], user_tags=user_tags)]
                    ans["items"] = filtered
                    ans["total"] = len(filtered)
                self._json(ans)
                return
            if path == "/api/library/person":
                if caller.guest:
                    self._not_found()
                    return
                uid = _pc_user_key(caller)
                name = self._query().get("name") or ""
                hidden = _vault_hidden_hashes_for(relay, uid, self._session_id(), all_users=False)
                ans = libinsights.person_filmography(relay, caller, name, hidden_hashes=hidden)
                kr = _kids_restriction(relay, caller)
                if ans.get("ok") and kr["enabled"]:
                    lib = getattr(relay, "library", None)
                    user_tags = relay.libtags.user_map(uid) if relay.libtags is not None else None
                    ans["movies"] = [m for m in ans.get("movies") or [] if kids_mod.kids_allows_item(lib, m, kr["allowed_tags"], user_tags=user_tags)]
                    ans["shows"] = [s for s in ans.get("shows") or [] if kids_mod.kids_allows_item(lib, s, kr["allowed_tags"], user_tags=user_tags)]
                    combined = ans["movies"] + ans["shows"]
                    ans["role_counts"] = {
                        "director": sum(1 for row in combined if "director" in (row.get("roles") or ())),
                        "actor": sum(1 for row in combined if "actor" in (row.get("roles") or ())),
                    }
                    ans["total"] = len(combined)
                self._json(ans, 200 if ans.get("ok") else 400)
                return
            if path == "/api/live/health":
                if caller.guest:
                    self._not_found()
                    return
                self._json(libinsights.live_health(relay))
                return
            if path == "/api/live/export-clean.m3u":
                if caller.guest or caller.role != "admin":
                    self._not_found()
                    return
                q = self._query()
                try:
                    min_score = int(q.get("min_score") if q.get("min_score") not in (None, "") else 50)
                except ValueError:
                    min_score = 50
                m3u_text = libinsights.export_clean_m3u(relay, min_score=min_score)
                self._send(200, m3u_text.encode("utf-8"), "audio/x-mpegurl; charset=utf-8", {
                    "Content-Disposition": 'attachment; filename="rootv-clean-live.m3u"',
                    "Cache-Control": "no-store",
                })
                return
            if path == "/api/kiosk/status":
                if relay.kiosk is None or caller.guest:
                    self._not_found()
                    return
                self._json(relay.kiosk.list_sessions(_pc_user_key(caller)))
                return
            if websites.library_get(self, relay, caller, path):
                return
            if library_api.get(self, relay, caller, path):
                # 我的片库（library.py）：页面、文件、海报；只给登录的家里人，访客和云端 404。
                return
            if path == "/":
                static.send(self, PACKED_PAGES["remote"], console.CONSOLE_HEADERS)
            elif path == "/api/state":
                summary = relay.summary(caller, device)
                summary["edition"] = edition.current()
                if relay.watch is not None and relay.pc_remote is not None and not caller.guest:
                    summary["pc"] = relay.pc_remote.status(_pc_user_key(caller))
                if relay.selfhost is not None and not caller.guest:
                    if relay.public_url:
                        summary["lan_url"] = relay.public_url.rstrip("/") + "/tv/"
                    friendly = console.friendly_url(relay, self)
                    if friendly:
                        summary["friendly_url"] = friendly
                if relay.tenant and not caller.guest and caller.user is not None:
                    # 别的手机通过设备「恢复登录」登进了这个账号：遥控页提示一次（console.recovery_notice）。
                    notice = console.recovery_notice(relay, caller.user, self._cookie() or self._query().get("s"))
                    if notice:
                        summary["notice"] = notice
                self._json(summary)
            elif path == "/api/pc/poll" and relay.watch is not None and relay.pc_remote is not None and not caller.guest:
                q = self._query()
                try:
                    after_id = int(q.get("after") or 0)
                except ValueError:
                    after_id = 0
                try:
                    wait_s = float(q.get("wait") or 15.0)
                except ValueError:
                    wait_s = 15.0
                name = q.get("name") or ""
                client_id = q.get("client") or "pc"
                kind = q.get("kind") or "pc"
                self._json(relay.pc_remote.poll(
                    _pc_user_key(caller), after_id=after_id, wait_s=wait_s,
                    name=name, client_id=client_id, kind=kind,
                ))
            elif path == "/api/lan-auth/pending" and relay.lan_auth is not None and not caller.guest:
                self._json({"ok": True, "items": relay.lan_auth.pending()})
            elif path.startswith("/api/vault/") and relay.vault is not None and not caller.guest:
                if relay.tenant and caller.user is None:
                    self._not_found()
                    return
                if _kids_restriction(relay, caller)["enabled"]:
                    self._json({"ok": False, "error": "儿童模式下已禁用该功能"}, 403)
                    return
                uid = _pc_user_key(caller)
                if path == "/api/vault/status":
                    data = relay.vault.status(uid, self._session_id())
                    if isinstance(data, dict):
                        data = dict(data)
                        data.setdefault("ok", True)
                    self._json(data)
                elif path == "/api/vault/hidden-hashes":
                    hashes = relay.vault.hidden_hashes(uid, self._session_id())
                    if isinstance(hashes, dict):
                        self._json(hashes)
                    else:
                        self._json({"ok": True, "hashes": list(hashes)})
                elif path == "/api/vault/all-hashes":
                    self._json({"ok": True, "hashes": relay.vault.all_user_hashes(uid)})
                elif path == "/api/vault/items":
                    try:
                        items = relay.vault.list_items(uid, self._session_id())
                        self._json({"ok": True, "items": list(items)})
                    except (VaultError, PermissionError) as error:
                        self._json({"ok": False, "error": str(error) or "保险箱已锁定"}, getattr(error, "status", 403))
                else:
                    self._not_found()
            elif path == "/api/handoff/latest" and not caller.guest:
                current_client = self._query().get("client") or ""
                self._json({"ok": True, "handoff": _handoff_latest(relay, caller, current_client)})
            elif path == "/api/watchparty/poll" and relay.watchparty is not None and not caller.guest:
                q = self._query()
                code = (q.get("code") or "").strip()
                member_id = (q.get("member_id") or "").strip()
                try:
                    after_seq = int(q.get("after_seq") or 0)
                except ValueError:
                    after_seq = 0
                try:
                    after_msg = int(q.get("after_msg") or 0)
                except ValueError:
                    after_msg = 0
                if not code or not member_id:
                    self._json({"ok": False, "error": "缺少房间号或成员编号"}, 400)
                else:
                    data, status = _combo9_unwrap(
                        relay.watchparty.poll(code, member_id, after_seq=after_seq, after_msg=after_msg)
                    )
                    self._json(data, status)
            elif path == "/api/companion/state" and relay.companion is not None and not caller.guest:
                uid = _pc_user_key(caller)
                self._json(relay.companion.state(
                    uid,
                    library_items=_companion_library_items(relay),
                    pc_now=_companion_pc_now(relay, caller),
                    device_summary=_companion_device_summary(relay, caller),
                ))
            elif path == "/api/kids/status" and relay.kids is not None and not caller.guest:
                self._json(relay.kids.status(_pc_user_key(caller)))
            elif path == "/api/epg/reminders" and relay.reminders is not None and not caller.guest:
                self._json(relay.reminders.list_all(_pc_user_key(caller)))
            elif path == "/api/dvr":
                if relay.dvr is None or caller.guest or (relay.tenant and caller.user is None):
                    self._not_found()
                else:
                    self._json(relay.dvr.list_all(_pc_user_key(caller)))
            elif path.startswith(_DVR_FILE_PREFIX):
                rec_id = path[len(_DVR_FILE_PREFIX):]
                if (
                    relay.dvr is None
                    or caller.guest
                    or (relay.tenant and caller.user is None)
                    or not rec_id
                    or "/" in rec_id
                    or not relay.dvr.serve_download(self, _pc_user_key(caller), rec_id)
                ):
                    self._not_found()
            elif path.startswith(_CLIP_DOWNLOAD_PREFIX):
                clip_id = path[len(_CLIP_DOWNLOAD_PREFIX):]
                if (
                    relay.clipper is None
                    or caller.guest
                    or (relay.tenant and caller.user is None)
                    or not clip_id
                    or "/" in clip_id
                    or not relay.clipper.serve_download(self, _pc_user_key(caller), clip_id)
                ):
                    self._not_found()
            elif path == "/api/health/summary" and not caller.guest:
                _state_dir = None
                if relay.accounts is not None and getattr(relay.accounts, "path", None):
                    _state_dir = Path(relay.accounts.path).parent
                elif relay.state is not None and getattr(relay.state, "path", None):
                    _state_dir = Path(relay.state.path).parent

                _devices_total = 0
                _devices_online = 0
                try:
                    _devs = relay.devices_for(caller)
                    _devices_total = len(_devs)
                    for _dev in _devs:
                        try:
                            if relay._playing(_dev).get("online"):
                                _devices_online += 1
                        except Exception:  # noqa: BLE001
                            pass
                except Exception:  # noqa: BLE001
                    _devices_total = 0
                    _devices_online = 0

                _library_summary = None
                _cache_summary = None
                _lib = getattr(relay, "library", None)
                if _lib is not None:
                    try:
                        _items = _lib.items() if hasattr(_lib, "items") else []
                        _meta_entries = _lib.meta.all() if getattr(_lib, "meta", None) is not None else {}
                        _sources = _lib._load_sources() if hasattr(_lib, "_load_sources") else []
                        _movies = 0
                        _show_keys: set[str] = set()
                        _unmatched = 0
                        for _it in _items:
                            if not isinstance(_it, dict):
                                continue
                            _kind = _it.get("kind")
                            if _kind == "movie":
                                _movies += 1
                                _mk = _lib.meta_key(_it) if hasattr(_lib, "meta_key") else f"m{_it.get('id', '')}"
                                _entry = _meta_entries.get(_mk)
                                if not (isinstance(_entry, dict) and _entry.get("state") == "matched"):
                                    _unmatched += 1
                            elif _kind == "episode":
                                _sk = _lib.show_key(_it.get("show") or "") if hasattr(_lib, "show_key") else str(_it.get("show") or "")
                                if _sk not in _show_keys:
                                    _show_keys.add(_sk)
                                    _entry = _meta_entries.get(f"s{_sk}")
                                    if not (isinstance(_entry, dict) and _entry.get("state") == "matched"):
                                        _unmatched += 1
                        _source_errors = sum(
                            1 for _src in _sources
                            if isinstance(_src, dict) and (_src.get("ok") is False or bool(_src.get("error")))
                        )
                        _library_summary = {
                            "movies": _movies,
                            "shows": len(_show_keys),
                            "unmatched": _unmatched,
                            "source_errors": _source_errors,
                        }
                    except Exception:  # noqa: BLE001
                        _library_summary = None
                    try:
                        if hasattr(_lib, "cache_view"):
                            _cv = _lib.cache_view()
                            if isinstance(_cv, dict):
                                _cache_summary = {
                                    "used_bytes": int(_cv.get("used_bytes") or 0),
                                    "limit_bytes": int(_cv.get("limit_bytes") or 0),
                                }
                        elif getattr(_lib, "full", None) is not None:
                            _cache_summary = {
                                "used_bytes": int(_lib.full.total()),
                                "limit_bytes": int(getattr(_lib.full, "limit", 0) or 0),
                            }
                    except Exception:  # noqa: BLE001
                        _cache_summary = None

                _watchparty_rooms = 0
                _wp = getattr(relay, "watchparty", None)
                if _wp is not None:
                    try:
                        _wp_lock = getattr(_wp, "_lock", None)
                        _wp_clock = getattr(_wp, "clock", relay.clock)
                        _wp_now = float(_wp_clock())

                        def _count_rooms(_rooms_obj) -> int:
                            if not isinstance(_rooms_obj, dict):
                                return 0
                            _cnt = 0
                            for _room in _rooms_obj.values():
                                if not isinstance(_room, dict):
                                    continue
                                if "last_active" in _room:
                                    if _wp_now - float(_room.get("last_active") or 0.0) >= 6 * 3600.0:
                                        continue
                                    _members = _room.get("members")
                                    if isinstance(_members, dict) and _members:
                                        if not any(
                                            _wp_now - float(_m.get("last_seen") or 0.0) < 45.0
                                            for _m in _members.values()
                                            if isinstance(_m, dict)
                                        ):
                                            continue
                                    elif not _members:
                                        continue
                                _cnt += 1
                            return _cnt

                        if _wp_lock is not None:
                            with _wp_lock:
                                _watchparty_rooms = _count_rooms(getattr(_wp, "_rooms", {}))
                        else:
                            _watchparty_rooms = _count_rooms(getattr(_wp, "_rooms", {}))
                    except Exception:  # noqa: BLE001
                        _watchparty_rooms = 0

                _vault_configured = False
                if relay.vault is not None:
                    try:
                        _vst = relay.vault.status(_pc_user_key(caller), self._session_id())
                        _vault_configured = bool(_vst.get("configured")) if isinstance(_vst, dict) else False
                    except Exception:  # noqa: BLE001
                        _vault_configured = False

                try:
                    from ..selfhost.version import VERSION as _app_version
                except Exception:  # noqa: BLE001
                    _app_version = ""

                _health_summary = health.build_health_summary(
                    state_dir=_state_dir,
                    library_summary=_library_summary,
                    cache_summary=_cache_summary,
                    watchparty_rooms=_watchparty_rooms,
                    vault_configured=_vault_configured,
                    devices_online=_devices_online,
                    devices_total=_devices_total,
                    version=_app_version,
                    now=relay.clock(),
                )
                _overall = str(_health_summary.get("overall") or _health_summary.get("status") or "").lower()
                if (
                    _overall in ("warn", "bad", "error")
                    and relay.webhooks is not None
                    and callable(getattr(relay.webhooks, "dispatch_async", None))
                ):
                    _bad_items: list[tuple[str, str, str]] = []
                    for _c in (_health_summary.get("checks") or []):
                        if not isinstance(_c, dict):
                            continue
                        _lvl = str(_c.get("level") or _c.get("status") or "").lower()
                        if _lvl in ("warn", "bad", "error"):
                            _cid = str(_c.get("id") or _c.get("name") or "")
                            _title = str(_c.get("title") or _c.get("name") or _cid)
                            _detail = str(_c.get("detail") or _c.get("message") or _lvl)
                            _bad_items.append((_cid, _lvl, f"{_title}: {_detail}" if _title else _detail))
                    _sig = "|".join(sorted(f"{cid}:{lvl}" for cid, lvl, _ in _bad_items)) or _overall
                    _msg = "；".join(msg for _, _, msg in _bad_items)[:300] or f"当前状态：{_overall}"
                    _now_ts = float(relay.clock())
                    _should_send = False
                    with relay._health_warn_lock:
                        _expired = [k for k, ts in relay._health_warn_sent.items() if (_now_ts - ts) >= 6 * 3600.0]
                        for _k in _expired:
                            relay._health_warn_sent.pop(_k, None)
                        _last_ts = relay._health_warn_sent.get(_sig)
                        if _last_ts is None or (_now_ts - _last_ts) >= 6 * 3600.0:
                            _should_send = True
                    if _should_send:
                        if relay.webhooks.dispatch_async(
                            "health_warn",
                            f"系统健康告警（{_overall}）",
                            _msg,
                        ):
                            with relay._health_warn_lock:
                                relay._health_warn_sent[_sig] = _now_ts
                                while len(relay._health_warn_sent) > 64:
                                    _oldest = min(relay._health_warn_sent, key=relay._health_warn_sent.get)
                                    relay._health_warn_sent.pop(_oldest, None)
                self._json(_health_summary)
            elif path == "/api/listen/time":
                # 用手机听的对时（NTP 式，网页取往返最短的一次）：和电视服务同一台机器、同一个时钟。
                self._json({"t": relay.clock() * 1000})
            elif _EPISODES.match(path):
                self._json(relay.episodes(_EPISODES.match(path).group(1), caller, device))
            elif path == "/api/voice/catalog":
                # keyed：电视服务替设备问的，目录里才有设备主人的片库（voicelib.py；访客手机没有）。
                self._json(voicecmds.catalog(relay, device, caller,
                                             keyed=relay.key_ok(self.headers.get("X-Key"))))
            elif path == "/api/voice/search":
                # 语音搜索视频或 UP 主（server/relay/voice.py）。
                query = self._query()
                self._json(voice.search(relay, device, caller, query.get("site"), query.get("q"),
                                        query.get("wait"), query.get("kind") or "video"))
            elif path in bilisearch.PATHS:
                # 电脑版「订阅」页的 B 站搜索和封面缩略图；和订阅接口一样要账号（访客 404）。
                bilisearch.get(self, relay, caller, path)
            elif path in ytsearch.PATHS:
                # 电脑版「搜索」页的 YouTube 搜索；和 B 站搜索一样要账号（访客 404）。
                ytsearch.get(self, relay, caller, path)
            elif path == "/api/epg":
                # 节目单（epg.py）：直播台现在和下一个节目；和频道列表一样，登录了的（访客也算）都能看。
                self._json(epg.api(relay, self._query()))
            elif path == "/api/search/local":
                # 搜索页最上面的几段（localsearch.py）：自己的直播台、节目单、片库、订阅；访客只有直播台和节目单。
                _ls_uid = _pc_user_key(caller)
                _ls_hidden = _vault_hidden_hashes_for(relay, _ls_uid, self._session_id(), all_users=False) if not caller.guest else set()
                _ls_kr = _kids_restriction(relay, caller)
                _ls_kids = _ls_kr["allowed_tags"] if _ls_kr["enabled"] else None
                _ls_utags = relay.libtags.user_map(_ls_uid) if (_ls_kids is not None and relay.libtags is not None) else None
                self._json(localsearch.search(
                    relay,
                    caller,
                    self._query().get("q"),
                    hidden_hashes=_ls_hidden,
                    kids_tags=_ls_kids,
                    user_tags=_ls_utags,
                ))
            elif path == "/api/home":
                # 电脑版首页的几排（home.py）：按调用者，访客只有直播。
                _hm_uid = _pc_user_key(caller)
                _hm_sid = self._session_id()
                _hm_hidden = _vault_hidden_hashes_for(relay, _hm_uid, _hm_sid, all_users=False) if not caller.guest else set()
                _hm_kr = _kids_restriction(relay, caller)
                _hm_kids_on = bool(_hm_kr["enabled"])
                _hm_kids_tags = _hm_kr["allowed_tags"] if _hm_kids_on else None
                _hm_utags = relay.libtags.user_map(_hm_uid) if (_hm_kids_on and relay.libtags is not None) else None
                _hm_extra = (
                    self._vault_cache_sig(_hm_uid, _hm_sid) if not caller.guest else (),
                    _hm_kids_on,
                    tuple(sorted(_hm_kids_tags)) if _hm_kids_tags is not None else (),
                    relay.libtags.mtime_ns() if (_hm_kids_on and relay.libtags is not None) else 0,
                )
                self._json(home.home(
                    relay,
                    caller,
                    hidden_hashes=_hm_hidden,
                    kids_enabled=_hm_kids_on,
                    kids_tags=_hm_kids_tags,
                    user_tags=_hm_utags,
                    cache_extra=_hm_extra,
                ))
            elif path == "/api/targets":
                # 「播放到」：能遥控的小电视，和（家庭服务器、电脑客户端上）这台电脑。
                self._json(home.targets(relay, caller))
            elif path == "/api/progress":
                # 统一的「看到哪儿」（detail.py）：小电视、这台电脑、片库的进度一起读；访客 404。
                self._json(detail.progress(relay, caller, self._query().get("keys")))
            elif path == "/api/detail/series":
                self._json(detail.series_list(relay, caller))
            elif _DETAIL.match(path):
                kind, ident = _DETAIL.match(path).groups()
                self._json(detail.series_detail(relay, caller, ident) if kind == "series"
                           else detail.up_detail(relay, caller, ident))
            elif _LOGO.match(path):
                # 直播台的台标（logos.py）：登录了的（访客也算）都能看，和节目单一样。
                cid = _LOGO.match(path).group(1)
                found = relay.logos.get(cid) if relay.logos is not None else None
                if found is None and relay.logos is not None and relay.logos.pending(cid):
                    # 有台标，只是排队没轮上：不让浏览器记住，下次打开页面再取。
                    self._send(503, b"", "text/plain; charset=utf-8", {"Cache-Control": "no-store", "Retry-After": "5"})
                elif found is None:
                    # 没有台标也缓存一会儿：直播页每个台都会来问一次。
                    self._send(404, b"", "text/plain; charset=utf-8", {"Cache-Control": "private, max-age=3600"})
                else:
                    self._send(200, found[1], found[0], {"Cache-Control": "private, max-age=86400"})
            elif _LIVE_COVER.match(path):
                # 直播台的真画面封面（linecheck.py）：和台标一样，登录了的（访客也算）都能看；只在本机，不上传。
                covers = relay.linecheck.covers if relay.linecheck is not None else None
                found = covers.get(_LIVE_COVER.match(path).group(1)) if covers is not None else None
                if found is None:
                    self._send(404, b"", "text/plain; charset=utf-8", {"Cache-Control": "private, max-age=300"})
                else:
                    # 页面的地址带 ?v=<封面的时刻>：换了封面地址就变，所以可以缓存久一点。
                    self._send(200, found, "image/jpeg", {"Cache-Control": "private, max-age=86400"})
            elif relay.tenant and path == "/api/devices":
                self._json({"ok": True, "devices": relay.my_devices(caller)})
            elif relay.tenant and path == "/api/wifi":
                # 设备保存的 Wi-Fi（只有名字）和最近一次修改的结果：主人才看得到（server/relay/wifi.py）。
                self._json(wifi_api.get(relay, caller, device))
            elif relay.tenant and (claimed := relay.claim_route(path, _BIND_INFO_SHORT, _BIND_INFO)):
                self._json(relay.bind_info(claimed.group(1), caller, self._ip()))
            else:
                self._not_found()

        def _scan(self, body: dict) -> None:
            """扫了设备的遥控码：自己的设备就直接打开遥控（选中它）；否则给一个只管这台的访客会话。"""
            code = body.get("code") if isinstance(body.get("code"), str) else ""
            row = relay.accounts.device_by_remote_code(code)
            if row is None:
                self._json({"ok": False, "error": "这个二维码已经失效了，请重新扫小电视状态页上的码"})
                return
            token = self._cookie()
            caller = self._session_caller(token)
            if caller is not None and not caller.guest:
                if relay.accounts.member_role(row["id"], caller.user) is None:
                    # not_mine：遥控页「扫一扫」据此说明这是别人的访客码（而不是码失效了）。
                    self._json({"ok": False, "not_mine": True,
                                "error": "这台小电视不是你的，不能用你的账号遥控。想当访客遥控它，"
                                         "请用浏览器的无痕窗口扫码。"})
                    return
                relay.set_target(row["id"], caller)
                # name：遥控页「扫一扫」切到这台后提示用。
                self._json({"ok": True, "redirect": f"/tv/?s={token}", "name": row["name"]})
                return
            if caller is not None and caller.device == row["id"]:
                self._json({"ok": True, "redirect": f"/tv/?s={token}"})
                return
            token = relay.accounts.new_session(None, "guest", device_id=row["id"], user_agent=self._agent(),
                                               ip=self._ip())
            relay.accounts.audit("login.guest", None, self._ip(), "device", row["id"])
            self._json({"ok": True, "redirect": f"/tv/?s={token}"},
                       headers={"Set-Cookie": self._cookie_header(token)})

        def _register(self, body: dict) -> None:
            """没登录的手机扫了未绑定设备的绑定码，点了「创建账号并绑定这台设备」。"""
            claim, name = body.get("claim"), body.get("name") or ""
            if not isinstance(claim, str) or not isinstance(name, str):
                self._json({"ok": False, "error": "请求格式不对"}, 400)
                return
            caller = self._session_caller(self._cookie())
            if caller is not None and not caller.guest:
                self._json({"ok": False, "error": "这台手机已经登录了，请刷新页面，直接绑定到你的账号"})
                return
            answer, token = relay.register_bind(claim.strip().replace(" ", "").replace("-", ""), name,
                                                self._ip(), self._agent())
            self._json(answer, headers={"Set-Cookie": self._cookie_header(token)} if token else None)

        def _accept_invite(self, body: dict) -> None:
            code, name = body.get("code"), body.get("name") or ""
            if not isinstance(code, str) or not isinstance(name, str):
                self._json({"ok": False, "error": "请求格式不对"}, 400)
                return
            try:
                user_id, token = relay.accounts.accept_invite(code, name, self._agent(), self._ip())
            except ValueError as error:
                self._json({"ok": False, "error": str(error)})
                return
            relay.log(f"新用户 {user_id} 接受了邀请")
            self._json({"ok": True, "redirect": f"/tv/?s={token}"},
                       headers={"Set-Cookie": self._cookie_header(token)})

        def _post(self):
            path = self._path()
            if self._edition_off(path):
                return
            if path == "/api/kiosk/request":
                kiosk_store = getattr(relay, "kiosk", None)
                if kiosk_store is None or not self._is_lan_direct():
                    self._not_found()
                    return
                token = _kiosk_token_of(self)
                if kiosk_store.verify_token(token) is None:
                    self._json({"ok": False, "error": "访客链接无效或已过期"}, 401)
                    return
                body = self._body()
                if body is None:
                    self._json({"ok": False, "error": "请求格式不对"}, 400)
                    return
                data, status = kiosk_store.submit_request(
                    token,
                    title=body.get("title") or "",
                    kind=body.get("kind") or "",
                    key=body.get("key") or "",
                    guest_name=body.get("guest_name") or "",
                )
                self._json(data, status)
                return
            if setup.post(self, relay, path):
                return
            if path == "/api/local/open-file":
                if not localdrop.is_loopback_request(self):
                    self._json({"ok": False, "error": "仅限本机访问"}, 403)
                    return
                caller = self._caller()
                if caller is None or caller.role != "admin" or (relay.tenant and caller.user is None):
                    self._not_found()
                    return
                body = self._body()
                if body is None:
                    self._json({"ok": False, "error": "请求格式不对"}, 400)
                    return
                try:
                    info = relay.localdrop_store.register(body.get("path"))
                except ValueError as error:
                    self._json({"ok": False, "error": str(error)}, 400)
                    return
                self._json({"ok": True, **info})
                return
            if path in ("/api/admin/webhooks/save", "/api/admin/webhooks/test", "/api/admin/backup/offsite"):
                caller = self._caller()
                if caller is None or caller.role != "admin" or caller.guest:
                    self._not_found()
                    return
                if path == "/api/admin/webhooks/save":
                    if relay.webhooks is None:
                        self._not_found()
                        return
                    body = self._body()
                    if body is None:
                        self._json({"ok": False, "error": "请求格式不对"}, 400)
                        return
                    data, status = relay.webhooks.save_config(
                        enabled=body.get("enabled"),
                        provider=body.get("provider"),
                        url=body.get("url"),
                        events=body.get("events"),
                    )
                    self._json(data, status)
                    return
                if path == "/api/admin/webhooks/test":
                    if relay.webhooks is None:
                        self._not_found()
                        return
                    test_body = {}
                    if (self.headers.get("Content-Length") or "0").strip("0 "):
                        parsed = self._body()
                        if parsed is None:
                            self._json({"ok": False, "error": "请求格式不对"}, 400)
                            return
                        test_body = parsed
                    test_kwargs: dict = {"force": True}
                    if test_body.get("url") is not None:
                        test_kwargs["override_url"] = test_body.get("url")
                    if test_body.get("provider") is not None:
                        test_kwargs["override_provider"] = test_body.get("provider")
                    data, status = relay.webhooks.send_event(
                        "test",
                        "RooTV 测试通知",
                        "Webhook 告警连通性正常",
                        **test_kwargs,
                    )
                    self._json(data, status)
                    return
                body = self._body()
                if body is None:
                    self._json({"ok": False, "error": "请求格式不对"}, 400)
                    return
                data_dir = _admin_backup_dir(relay)
                if data_dir is None:
                    self._not_found()
                    return
                target_dir = body.get("target_dir")
                logins = body.get("logins", False)
                if not isinstance(target_dir, str) or not isinstance(logins, bool):
                    self._json({"ok": False, "error": "请求格式不对"}, 400)
                    return
                if not settingsbackup._export_lock.acquire(blocking=False):
                    self._json({"ok": False, "error": "正在导出另一份，等一下再试"}, 409)
                    return
                try:
                    result = selfhost_backup.export_offsite(
                        data_dir,
                        target_dir,
                        logins=logins,
                        clock=relay.clock,
                    )
                except (selfhost_backup.BackupError, ValueError, OSError) as error:
                    msg = str(error) if isinstance(error, (selfhost_backup.BackupError, ValueError)) else f"导出失败（{type(error).__name__}）"
                    self._json({"ok": False, "error": msg}, 400)
                    return
                finally:
                    settingsbackup._export_lock.release()
                if relay.accounts is not None:
                    relay.accounts.audit("backup.export_offsite", caller.user, self._ip(), "backup", "", target_dir[:80])
                relay.log(f"异地备份导出完成（含登录态={'是' if logins else '否'}）")
                if relay.webhooks is not None and callable(getattr(relay.webhooks, "dispatch_async", None)):
                    relay.webhooks.dispatch_async(
                        "backup_done",
                        "备份已完成",
                        f"异地备份已导出：{result.get('filename') or 'backup.zip'}（共 {result.get('files', 0)} 个文件）",
                    )
                self._json(result)
                return
            if relay.tenant and (path == "/api/pansou" or path.startswith("/api/pansou/")
                                 or path == "/api/cnplat" or path.startswith("/api/cnplat/")):
                _kr = _kids_restriction(relay, self._caller())
                if _kr["enabled"]:
                    self._json({"ok": False, "error": "儿童模式下已禁用该功能"}, 403)
                    return
            if relay.tenant and (console.post(self, relay, path) or library_api.admin_post(self, relay, path)
                                 or admin.post(self, relay, path)
                                 or ytsettings.post(self, relay, path) or bililogin.post(self, relay, path)
                                 or websites.post(self, relay, path) or updates.post(self, relay, path)
                                 or bilifav.post(self, relay, path)
                                 or accountfeeds.post(self, relay, path) or follows.post(self, relay, path)
                                 or favorites.post(self, relay, path)
                                 or playlists.post(self, relay, path)
                                 or dlna.post(self, relay, path)
                                 or bookmarks.post(self, relay, path)
                                 or subsearch.post(self, relay, path)
                                 or collections.post(self, relay, path)
                                 or watchrules.post(self, relay, path)
                                 or pansou.post(self, relay, path)
                                 or cnplat.post(self, relay, path)):
                return
            if relay.tenant and path in ("/api/scan", "/api/invite/accept", "/api/bind/register"):
                body = self._body()
                if body is None:
                    self._json({"ok": False, "error": "请求格式不对"}, 400)
                elif path == "/api/scan":
                    self._scan(body)
                elif path == "/api/bind/register":
                    self._register(body)
                else:
                    self._accept_invite(body)
                return
            if relay.selfhost is not None and not setup.pending(relay) and relay.lan_auth is not None:
                if path == "/api/lan-auth/request":
                    if (self.headers.get("Content-Length") or "0").strip("0 "):
                        self._body()
                    try:
                        made = relay.lan_auth.request(self._ip(), self._agent())
                    except PermissionError as error:
                        self._json({"ok": False, "error": str(error)}, 403)
                    except Limited as error:
                        self._json({"ok": False, "error": str(error)}, 429)
                    else:
                        self._json({"ok": True, **made})
                    return
                if path == "/api/local-recover":
                    if (self.headers.get("Content-Length") or "0").strip("0 "):
                        self._body()
                    if not self._is_local_loopback():
                        self._not_found()
                        return
                    if relay.tenant:
                        admin_id = relay.accounts.admin_id()
                        if admin_id is None:
                            self._not_found()
                            return
                        token = relay.accounts.new_session(admin_id, "pc", user_agent=self._agent(), ip=self._ip())
                        relay.accounts.audit("login.local_recover", admin_id, self._ip())
                        dest = "/tv/console"
                    else:
                        token = relay.state.new_session(relay.clock())
                        relay.state.save()
                        dest = "/tv/"
                    self._json({"ok": True, "redirect": dest},
                               headers={"Set-Cookie": self._cookie_header(token)})
                    return
            caller = self._caller()
            if caller is None:
                self._not_found()
                return
            if library_api.cache_post(self, relay, caller, path):
                return
            if path in ("/api/library/tags/set", "/api/library/tags/batch", "/api/library/batch-watched", "/api/clip/export"):
                if caller.guest or (relay.tenant and caller.user is None):
                    self._not_found()
                    return
                if path == "/api/clip/export":
                    if relay.clipper is None:
                        self._not_found()
                        return
                    body = self._body()
                    if body is None:
                        self._json({"ok": False, "error": "请求格式不对"}, 400)
                        return
                    source_path, err = _resolve_clip_source(relay, body)
                    if source_path is None:
                        self._json({"ok": False, "error": err}, 400)
                        return
                    data, status = relay.clipper.create_clip(
                        _pc_user_key(caller),
                        source_path=source_path,
                        start_sec=body.get("start_sec"),
                        end_sec=body.get("end_sec"),
                        fmt=body.get("fmt") if "fmt" in body else body.get("format", "mp4"),
                        title=body.get("title", ""),
                    )
                    self._json(data, status)
                    return
                if path == "/api/library/batch-watched":
                    if relay.pc_progress is None:
                        self._not_found()
                        return
                    body = self._body(limit=_BATCH_BODY_MAX)
                    if body is None:
                        self._json({"ok": False, "error": "请求格式不对"}, 400)
                        return
                    data, status = _batch_watched(relay, caller, body)
                    self._json(data, status)
                    return
                if relay.libtags is None:
                    self._not_found()
                    return
                body = self._body(limit=_BATCH_BODY_MAX)
                if body is None:
                    self._json({"ok": False, "error": "请求格式不对"}, 400)
                    return
                uid = _pc_user_key(caller)
                try:
                    if path == "/api/library/tags/set":
                        tag_kwargs = {
                            "tags": body["tags"] if "tags" in body else None,
                            "rating": body["rating"] if "rating" in body else None,
                        }
                        if "review" in body:
                            tag_kwargs["review"] = body.get("review")
                        ans = relay.libtags.set_item(uid, body.get("key"), **tag_kwargs)
                    else:
                        ans = relay.libtags.batch_tag(
                            uid,
                            body.get("keys"),
                            add_tags=body["add_tags"] if "add_tags" in body else None,
                            remove_tags=body["remove_tags"] if "remove_tags" in body else None,
                        )
                except ValueError as error:
                    self._json({"ok": False, "error": str(error)}, 400)
                    return
                self._json(ans)
                return
            if path == "/api/subs/transform":
                if caller.guest:
                    self._not_found()
                    return
                body = self._body(limit=subtools.MAX_SUB_BYTES + 16384)
                if body is None:
                    self._json({"ok": False, "error": "请求格式不对"}, 400)
                    return
                try:
                    data = subtools.transform_subtitle(
                        body.get("content"),
                        t2s_enabled=bool(body.get("t2s")),
                        offset_sec=body.get("offset_sec", 0.0),
                        fmt=body.get("format", "srt"),
                        filename=body.get("filename", "subtitle"),
                    )
                except ValueError as error:
                    self._json({"ok": False, "error": str(error)}, 400)
                    return
                self._json(data)
                return
            if path == "/api/pc/state" and relay.watch is not None and relay.pc_remote is not None and not caller.guest:
                body = self._body(limit=_BATCH_BODY_MAX)
                if body is None:
                    self._json({"ok": False, "error": "请求格式不对"}, 400)
                    return
                name = body.get("name") if isinstance(body.get("name"), str) else ""
                state = body.get("state") if isinstance(body.get("state"), dict) else None
                client_id = body.get("client") if isinstance(body.get("client"), str) else "pc"
                kind = body.get("kind") if isinstance(body.get("kind"), str) else "pc"
                relay.pc_remote.heartbeat(_pc_user_key(caller), name=name, state=state, client_id=client_id, kind=kind)
                self._json({"ok": True})
                return
            if path == "/api/pc/command" and relay.watch is not None and relay.pc_remote is not None and not caller.guest:
                body = self._body(limit=_BATCH_BODY_MAX)
                if body is None:
                    self._json({"ok": False, "error": "请求格式不对"}, 400)
                    return
                action = body.get("action")
                client_id = body.get("client") if isinstance(body.get("client"), str) else None
                payload = {k: v for k, v in body.items() if k not in ("action", "client")}
                self._json(relay.pc_remote.enqueue(_pc_user_key(caller), action, payload, client_id=client_id))
                return
            body = self._body()
            if body is None:
                self._json({"ok": False, "error": "请求格式不对"}, 400)
                return
            if path == "/api/lan-auth/decide" and relay.lan_auth is not None and not caller.guest:
                req_id = body.get("req_id")
                accept = body.get("accept")
                if not isinstance(req_id, str) or not isinstance(accept, bool):
                    self._json({"ok": False, "error": "请求格式不对"}, 400)
                    return
                ans = relay.lan_auth.decide(
                    req_id, accept,
                    approver_user_id=caller.user if relay.tenant else None,
                    approver_ip=self._ip(),
                )
                self._json(ans)
                return
            if path == "/api/kiosk/create":
                if relay.kiosk is None or caller.guest:
                    self._not_found()
                    return
                label = body.get("label") if isinstance(body.get("label"), str) else "客厅派对"
                ttl_hours = body.get("ttl_hours", 6)
                self._json(relay.kiosk.create(_pc_user_key(caller), label=label, ttl_hours=ttl_hours))
                return
            if path == "/api/kiosk/revoke":
                if relay.kiosk is None or caller.guest:
                    self._not_found()
                    return
                ans = relay.kiosk.revoke(_pc_user_key(caller), body.get("id") or "")
                self._json(ans, 200 if ans.get("ok") else 404)
                return
            if path.startswith("/api/vault/") and relay.vault is not None and not caller.guest:
                if relay.tenant and caller.user is None:
                    self._not_found()
                    return
                if _kids_restriction(relay, caller)["enabled"]:
                    self._json({"ok": False, "error": "儿童模式下已禁用该功能"}, 403)
                    return
                uid = _pc_user_key(caller)
                sid = self._session_id()
                try:
                    if path == "/api/vault/setup":
                        pin = body.get("pin")
                        old_pin = body.get("old_pin")
                        auto_lock = body.get("auto_lock_min", 15)
                        data, status = _combo9_unwrap(relay.vault.setup(
                            uid, sid, pin=pin, old_pin=old_pin, auto_lock_min=auto_lock,
                        ))
                        if data.get("ok"):
                            relay.clear_home_cache()
                        self._json(data, status)
                        return
                    if path == "/api/vault/disable":
                        data, status = _combo9_unwrap(relay.vault.disable(uid, body.get("pin")))
                        if data.get("ok"):
                            relay.clear_home_cache()
                        self._json(data, status)
                        return
                    if path == "/api/vault/unlock":
                        token = body.get("biometric_token") or body.get("token")
                        if token and not body.get("pin"):
                            res = relay.vault.unlock_with_biometric(uid, sid, token)
                        else:
                            res = relay.vault.unlock(uid, sid, body.get("pin"))
                        data, status = _combo9_unwrap(res)
                        if data.get("ok"):
                            relay.clear_home_cache()
                        self._json(data, status)
                        return
                    if path == "/api/vault/lock":
                        target_sid = None if (body.get("all") or body.get("all_sessions")) else sid
                        data = relay.vault.lock(uid, session_id=target_sid)
                        out, status = _combo9_unwrap(data)
                        relay.clear_home_cache()
                        self._json(out, status)
                        return
                    if path == "/api/vault/biometric-enroll":
                        data, status = _combo9_unwrap(relay.vault.enroll_biometric(uid, sid))
                        self._json(data, status)
                        return
                    if path == "/api/vault/biometric-clear":
                        data, status = _combo9_unwrap(
                            relay.vault.clear_biometric(uid, session_id=sid, pin=body.get("pin"))
                        )
                        self._json(data, status)
                        return
                    if path == "/api/vault/items":
                        action = str(body.get("action") or "add").strip().lower()
                        key = str(body.get("key") or "").strip()
                        if not key:
                            self._json({"ok": False, "error": "缺少条目 key"}, 400)
                            return
                        if action in ("remove", "delete"):
                            removed = relay.vault.remove_item(uid, sid, key)
                            relay.clear_home_cache()
                            if isinstance(removed, bool):
                                self._json({"ok": removed, "removed": removed}, 200 if removed else 404)
                            else:
                                data, status = _combo9_unwrap(removed)
                                self._json(data, status)
                        elif action == "add":
                            added = relay.vault.add_item(
                                uid, sid,
                                key=key,
                                kind=str(body.get("kind") or ""),
                                title=str(body.get("title") or ""),
                                cover=str(body.get("cover") or ""),
                            )
                            relay.clear_home_cache()
                            if isinstance(added, dict) and "ok" not in added:
                                self._json({"ok": True, "item": added}, 200)
                            else:
                                data, status = _combo9_unwrap(added)
                                self._json(data, status)
                        else:
                            self._json({"ok": False, "error": "不支持的操作"}, 400)
                        return
                except (VaultError, PermissionError) as error:
                    self._json({"ok": False, "error": str(error) or "保险箱已锁定"}, getattr(error, "status", 403))
                    return
                except ValueError as error:
                    self._json({"ok": False, "error": str(error) or "请求参数不对"}, 400)
                    return
            if path.startswith("/api/watchparty/") and relay.watchparty is not None and not caller.guest:
                uid = _pc_user_key(caller)
                if path == "/api/watchparty/create":
                    nickname = str(body.get("nickname") or caller.name or "房主")
                    item = body.get("item") if isinstance(body.get("item"), dict) else None
                    data, status = _combo9_unwrap(relay.watchparty.create_room(uid, nickname, item=item))
                    self._json(data, status)
                    return
                if path == "/api/watchparty/join":
                    code = str(body.get("code") or "").strip()
                    nickname = str(body.get("nickname") or caller.name or "观众")
                    data, status = _combo9_unwrap(relay.watchparty.join_room(code, uid, nickname))
                    self._json(data, status)
                    return
                if path == "/api/watchparty/leave":
                    code = str(body.get("code") or "").strip()
                    member_id = str(body.get("member_id") or "").strip()
                    data, status = _combo9_unwrap(relay.watchparty.leave_room(code, member_id))
                    self._json(data, status)
                    return
                if path == "/api/watchparty/sync":
                    code = str(body.get("code") or "").strip()
                    member_id = str(body.get("member_id") or "").strip()
                    pos = body.get("position")
                    if isinstance(pos, bool) or not isinstance(pos, (int, float)):
                        self._json({"ok": False, "error": "position 参数不对"}, 400)
                        return
                    paused = bool(body.get("paused"))
                    raw_rate = body.get("rate", 1.0)
                    rate = float(raw_rate) if (not isinstance(raw_rate, bool) and isinstance(raw_rate, (int, float))) else 1.0
                    item = body.get("item") if isinstance(body.get("item"), dict) else None
                    data, status = _combo9_unwrap(relay.watchparty.sync_state(
                        code, member_id, position=float(pos), paused=paused, rate=rate, item=item,
                    ))
                    self._json(data, status)
                    return
                if path == "/api/watchparty/chat":
                    code = str(body.get("code") or "").strip()
                    member_id = str(body.get("member_id") or "").strip()
                    text = str(body.get("text") or "")
                    emoji = str(body.get("emoji") or "")
                    data, status = _combo9_unwrap(relay.watchparty.send_chat(code, member_id, text, emoji=emoji))
                    self._json(data, status)
                    return
            if path in ("/api/dvr/start", "/api/dvr/stop", "/api/dvr/delete"):
                if relay.dvr is None or caller.guest or (relay.tenant and caller.user is None):
                    self._not_found()
                    return
                uid = _pc_user_key(caller)
                if path == "/api/dvr/start":
                    if any(bad_key in body for bad_key in _DVR_FORBIDDEN_FIELDS):
                        self._json({"ok": False, "error": "不支持直接传入流地址或文件路径"}, 400)
                        return
                    stream_url, channel_name, stream_agent, err = _resolve_dvr_channel(relay, body.get("channel_id"))
                    if stream_url is None:
                        self._json({"ok": False, "error": err}, 400)
                        return
                    data, status = relay.dvr.start(
                        uid,
                        channel_id=str(body.get("channel_id") or "").strip(),
                        channel_name=channel_name,
                        stream_url=stream_url,
                        title=body.get("title", ""),
                        duration_min=body.get("duration_min", 60),
                        user_agent=stream_agent,
                    )
                    self._json(data, status)
                    return
                if path == "/api/dvr/stop":
                    data, status = relay.dvr.stop(uid, body.get("id"))
                    self._json(data, status)
                    return
                data, status = relay.dvr.delete(uid, body.get("id"))
                self._json(data, status)
                return
            if path.startswith("/api/companion/") and relay.companion is not None and not caller.guest:
                uid = _pc_user_key(caller)
                if path == "/api/companion/clock":
                    ans = relay.companion.clock_config(
                        uid,
                        style=body.get("style"),
                        hour24=body.get("hour24"),
                        show_seconds=body.get("show_seconds"),
                        show_date=body.get("show_date"),
                        show_now_playing=body.get("show_now_playing"),
                        city=body.get("city"),
                    )
                    self._json(ans, 200 if ans.get("ok") else 400)
                    return
                if path == "/api/companion/mode":
                    ans = relay.companion.set_mode(
                        uid,
                        mode=body.get("mode"),
                        sync_pet=body.get("sync_pet"),
                        sync_audio_only=body.get("sync_audio_only"),
                        now_playing=body.get("now_playing"),
                    )
                    if ans.get("ok") and ans.get("mode") == "pomodoro" and ans.get("pomodoro", {}).get("auto_mute_tv"):
                        try:
                            dev = relay.target(caller)
                            if dev and dev.get("id") and relay._playing(dev).get("online"):
                                relay.set_audio(True, caller, dev["id"])
                        except Exception:  # noqa: BLE001
                            pass
                    self._json(ans, 200 if ans.get("ok") else 400)
                    return
                if path == "/api/companion/pomodoro":
                    ans = relay.companion.pomodoro_action(
                        uid,
                        str(body.get("action") or ""),
                        work_min=body.get("work_min"),
                        break_min=body.get("break_min"),
                        noise=body.get("noise"),
                        auto_mute_tv=body.get("auto_mute_tv"),
                    )
                    self._json(ans, 200 if ans.get("ok") else 400)
                    return
                if path == "/api/companion/photoframe":
                    lib_items = _companion_library_items(relay)
                    raw_total = body.get("total")
                    total = raw_total if (isinstance(raw_total, int) and not isinstance(raw_total, bool) and raw_total > 0) else len(lib_items)
                    ans = relay.companion.photoframe_action(
                        uid,
                        str(body.get("action") or ""),
                        total=total,
                        interval_sec=body.get("interval_sec"),
                        shuffle=body.get("shuffle"),
                        index=body.get("index"),
                    )
                    self._json(ans, 200 if ans.get("ok") else 400)
                    return
            if path.startswith("/api/kids/") and relay.kids is not None and not caller.guest:
                uid = _pc_user_key(caller)
                if path == "/api/kids/config":
                    data, status = relay.kids.configure(
                        uid,
                        enabled=body["enabled"] if "enabled" in body else None,
                        daily_limit_min=body["daily_limit_min"] if "daily_limit_min" in body else None,
                        allowed_tags=body["allowed_tags"] if "allowed_tags" in body else None,
                        pin=body.get("pin"),
                        new_pin=body["new_pin"] if "new_pin" in body else None,
                    )
                    if data.get("ok"):
                        relay.forget_home(caller)
                    self._json(data, status)
                    return
                if path == "/api/kids/heartbeat":
                    hb = relay.kids.heartbeat(uid, body.get("delta_sec", 0))
                    if hb.get("limit_reached"):
                        relay.forget_home(caller)
                    self._json(hb)
                    return
                if path == "/api/kids/reset-today":
                    data, status = relay.kids.reset_today(uid, pin=body.get("pin"))
                    if data.get("ok"):
                        relay.forget_home(caller)
                    self._json(data, status)
                    return
            if path.startswith("/api/epg/reminders/") and relay.reminders is not None and not caller.guest:
                uid = _pc_user_key(caller)
                if path == "/api/epg/reminders/add":
                    ans = relay.reminders.add(
                        uid,
                        channel_id=body.get("channel_id"),
                        channel_name=body.get("channel_name", ""),
                        title=body.get("title"),
                        start=body.get("start"),
                        end=body.get("end"),
                        lead_min=body.get("lead_min", 3),
                    )
                    self._json(ans, 200 if ans.get("ok") else 400)
                    return
                if path == "/api/epg/reminders/delete":
                    ans = relay.reminders.delete(uid, body.get("id"))
                    self._json(ans, 200 if ans.get("ok") else 404)
                    return
                if path == "/api/epg/reminders/ack":
                    ans = relay.reminders.ack(uid, body.get("id"))
                    self._json(ans, 200 if ans.get("ok") else 404)
                    return
            device = body.get("device")
            if device is not None and device != "" and not isinstance(device, str):
                self._json({"ok": False, "error": "没有这台设备"}, 404)
                return
            device = device or None
            if device is not None and path != "/api/target":
                # 点名了设备（电视服务的语音命令总是点名）：动作作用在那台上，而不是手机遥控的那台。
                # /api/target 的 device 是另一个意思（手机选遥控哪台），由 set_target 自己查。
                caller = self._device_scoped(caller, path, device)
                found = relay.find_device(device, caller)
                if found is None:
                    if relay.tenant:
                        raise NotFound(device)      # 多用户：别人的设备和不存在一样，一律 404 页面
                    self._json({"ok": False, "error": "没有这台设备"}, 404)
                    return
                device = found["id"]
            if path == "/api/code":
                self._json(relay.new_code(caller, device))
                return
            if path == "/api/target":
                self._json(relay.set_target(device, caller))
                return
            if path == "/api/switch":
                self._json(relay.switch(str(body.get("channel") or ""), caller, device))
                return
            if path == "/api/subs/play":
                # 电脑版「订阅」页的「在小电视上播放」：换到这个 UP 主或剧集的台（Relay.play_subscription）。
                self._json(relay.play_subscription(str(body.get("channel") or ""), caller, device))
                return
            if path == "/api/groups":
                group = body.get("group")
                self._json(relay.set_group(str(body.get("channel") or ""),
                                           group if isinstance(group, str) else None, caller))
                return
            if path == "/api/seek":
                # 语音还可能给 fraction、from_end 和 within（server/relay/voice.py 的 seek_target）。
                given = {k: body.get(k) for k in ("delta", "position", "fraction", "from_end")}
                given = {k: v for k, v in given.items() if isinstance(v, (int, float)) and not isinstance(v, bool)}
                if not given:
                    self._json({"ok": False, "error": "请求格式不对"}, 400)
                    return
                self._json(relay.seek(**given, within=body.get("within") is True, caller=caller, device=device))
                return
            if path == "/api/next":
                self._json(relay.next(caller, device))
                return
            if path == "/api/previous":
                self._json(relay.previous(caller, device))
                return
            match = _EPISODE_PLAY.match(path)
            if match:
                episode = body.get("episode")
                if not isinstance(episode, int) or isinstance(episode, bool):
                    self._json({"ok": False, "error": "请求格式不对"}, 400)
                    return
                self._json(relay.play_episode(match.group(1), episode, caller, device))
                return
            if path == "/api/device":
                volume, level = body.get("volume"), body.get("brightness")
                self._json(relay.device(volume=volume if isinstance(volume, (int, float)) else None,
                                        brightness=level if isinstance(level, int) else None,
                                        caller=caller, device=device))
                return
            if path == "/api/audio":
                self._json(relay.set_audio(body.get("on"), caller, device))
                return
            if path == "/api/listen":
                self._json(relay.listen(caller, device))
                return
            if path == "/api/watch":
                _w_sid = self._session_id()
                _w_uid = _pc_user_key(caller)
                _kr = _kids_restriction(relay, caller)
                if body.get("library") is not None and not caller.guest:
                    _w_lib = getattr(relay, "library", None)
                    _w_hidden = _vault_hidden_hashes_for(relay, _w_uid, _w_sid, all_users=False)
                    _w_iid = body.get("library")
                    _w_item = _w_lib.item(_w_iid) if (_w_lib is not None and isinstance(_w_iid, str)) else None
                    if _w_hidden and vault_mod.is_library_item_hidden(
                        _w_lib, _w_hidden, _w_item if _w_item is not None else _w_iid
                    ):
                        self._json({"ok": False, "error": "内容已隐藏或保险箱已锁定"}, 403)
                        return
                if _kr["enabled"]:
                    if _kr["limit_reached"]:
                        self._json({"ok": False, "error": "今日观影时长已达上限"}, 403)
                        return
                    if body.get("url") is not None:
                        self._json({"ok": False, "error": "儿童模式下不支持外部链接投屏播放"}, 403)
                        return
                    if body.get("library") is not None and not caller.guest:
                        _w_lib = getattr(relay, "library", None)
                        _w_iid = body.get("library")
                        _w_item = _w_lib.item(_w_iid) if (_w_lib is not None and isinstance(_w_iid, str)) else None
                        if _w_item is not None:
                            _w_utags = relay.libtags.user_map(_w_uid) if relay.libtags is not None else None
                            _w_probe = _w_item
                            if not _w_item.get("category") and callable(getattr(_w_lib, "_infer_category", None)):
                                _w_folder = str(_w_item.get("folder") or str(_w_item.get("path") or "").rpartition("/")[0])
                                if _w_lib._infer_category(str(_w_item.get("kind") or ""), None, _w_folder) == "anime":
                                    _w_probe = dict(_w_item, category="anime")
                            if not kids_mod.kids_allows_item(_w_lib, _w_probe, _kr["allowed_tags"], user_tags=_w_utags):
                                self._json({"ok": False, "error": "儿童模式下不允许播放该内容"}, 403)
                                return
                if any(body.get(k) is not None for k in ("channel", "url", "video", "library")):
                    # 直接看一个台（不经小电视）、片库里的一个视频，见 Relay.watch_direct。
                    self._json(relay.watch_direct(caller, device, body, session_id=_w_sid))
                else:
                    self._json(relay.watch_start(caller, device, body.get("viewer"), body.get("start"),
                                                 prefer=_prefer(body)))
                return
            if path == "/api/watch/stop":
                self._json(relay.watch_stop(caller, body.get("viewer"), body))
                return
            if path == "/api/watch/progress":
                self._json(relay.watch_progress(caller, body))
                return
            if path == "/api/watch/warm":
                self._json(relay.watch_warm(caller, body))
                return
            if path == "/api/watch/prepare":
                self._json(relay.watch_prepare(caller, body))
                return
            if websites.library_post(self, relay, caller, path, body):
                return
            if path == "/api/library/preread":
                self._json(relay.library_preread(caller, body))
                return
            if path == "/api/library/started":
                self._json(relay.library_started(caller, body))
                return
            if path == "/api/library/playdiag":
                self._json(relay.library_playdiag(caller, body))
                return
            if path == "/api/library/history/remove":
                self._json(relay.library_history_remove(caller, body))
                return
            if path == "/api/library/wish":
                # 片库「豆瓣」页的想看（libdouban.py）：每个人自己的，只存在这台中转上。
                self._json(libdouban.wish(relay, caller, body))
                return
            if path == "/api/library/douban/more":
                # 片库「豆瓣」页的「加载更多」：榜单往后再取一页（libdouban.py，后台的队）。
                self._json(libdouban.more(relay, caller, body))
                return
            if path == "/api/yt/prefetch":
                self._json(relay.yt_prefetch(caller, body))
                return
            if path == "/api/bili/prefetch":
                self._json(relay.bili_prefetch(caller, body))
                return
            if path == "/api/pet":
                self._json(relay.set_pet(body.get("pet"), caller, device))
                return
            if path == "/api/pause":
                self._json(relay.pause(caller, device))
                return
            if path == "/api/play":
                _p_sid = self._session_id()
                _p_uid = _pc_user_key(caller)
                _p_item = body.get("item") if isinstance(body.get("item"), dict) else None
                if _p_item is not None and _p_item.get("kind") == "library" and not caller.guest:
                    _p_lib = getattr(relay, "library", None)
                    _p_hidden = _vault_hidden_hashes_for(relay, _p_uid, _p_sid, all_users=False)
                    _p_iid = _p_item.get("id")
                    _p_found = _p_lib.item(_p_iid) if (_p_lib is not None and isinstance(_p_iid, str)) else None
                    if _p_hidden and vault_mod.is_library_item_hidden(
                        _p_lib, _p_hidden, _p_found if _p_found is not None else _p_iid
                    ):
                        self._json({"ok": False, "reason": "failed", "error": "内容已隐藏或保险箱已锁定"}, 403)
                        return
                _kr = _kids_restriction(relay, caller)
                if _kr["enabled"]:
                    if _kr["limit_reached"]:
                        self._json({"ok": False, "error": "今日观影时长已达上限"}, 403)
                        return
                    if _p_item is not None:
                        _p_kind = _p_item.get("kind")
                        if _p_kind in ("cast", "cnplat") or isinstance(_p_item.get("url"), str):
                            self._json({"ok": False, "reason": "failed", "error": "儿童模式下不支持外部链接投屏播放"}, 403)
                            return
                        if _p_kind == "library":
                            _p_lib = getattr(relay, "library", None)
                            _p_iid = _p_item.get("id")
                            _p_found = _p_lib.item(_p_iid) if (_p_lib is not None and isinstance(_p_iid, str)) else None
                            if _p_found is not None:
                                _p_utags = relay.libtags.user_map(_p_uid) if relay.libtags is not None else None
                                _p_probe = _p_found
                                if not _p_found.get("category") and callable(getattr(_p_lib, "_infer_category", None)):
                                    _p_folder = str(_p_found.get("folder") or str(_p_found.get("path") or "").rpartition("/")[0])
                                    if _p_lib._infer_category(str(_p_found.get("kind") or ""), None, _p_folder) == "anime":
                                        _p_probe = dict(_p_found, category="anime")
                                if not kids_mod.kids_allows_item(_p_lib, _p_probe, _kr["allowed_tags"], user_tags=_p_utags):
                                    self._json({"ok": False, "reason": "failed", "error": "儿童模式下不允许播放该内容"}, 403)
                                    return
                # 电脑版「播放到」：一个入口，按目标和节目分到换台、订阅、选集、投屏、在电脑上看（home.py）。
                self._json(home.play(relay, caller, body, session_id=_p_sid))
                return
            if path == "/api/home/continue/remove":
                self._json(home.remove_continue(relay, caller, body))
                return
            if path == "/api/sleep":
                # 遥控面板的「定时关」（home.sleep → voicecmds.set_timer）。
                self._json(home.sleep(relay, caller, device, body.get("minutes")))
                return
            if path == "/api/resume":
                self._json(relay.resume(caller, device))
                return
            if path in ("/api/voice/cast", "/api/voice/creator"):
                # 语音搜到的视频投屏、UP 主订阅或播最新（server/relay/voice.py）；device 上面已经认过。
                act = voice.cast if path == "/api/voice/cast" else voice.creator
                self._json(act(relay, device, caller, body))
                return
            if path in voicecmds.PATHS:
                # 语音定时、订阅正在放的、删台、投屏历史（server/relay/voicecmds.py）。
                self._json(voicecmds.post(relay, path, device, caller, body,
                                          keyed=relay.key_ok(self.headers.get("X-Key"))))
                return
            if path == "/api/history/play":
                self._json(relay.replay(str(body.get("site") or ""), str(body.get("id") or ""), caller, device))
                return
            if path == "/api/series":
                url, name = body.get("url"), body.get("name") or ""
                if not isinstance(url, str) or not isinstance(name, str):
                    self._json({"ok": False, "error": "请求格式不对"}, 400)
                    return
                self._json(relay.add_series(url, name, caller))
                return
            if path in ("/api/creators", "/api/cast"):
                if path == "/api/cast":
                    _c_kr = _kids_restriction(relay, caller)
                    if _c_kr["enabled"]:
                        self._json({"ok": False, "error": "儿童模式下不支持外部链接投屏播放"}, 403)
                        return
                url = body.get("url")
                if not isinstance(url, str):
                    self._json({"ok": False, "error": "请求格式不对"}, 400)
                    return
                self._json(relay.add_creator(url, caller) if path == "/api/creators"
                           else relay.cast(url, caller, device))
                return
            if relay.tenant:
                self._post_tenant(path, body, caller)
                return
            self._not_found()

        def _post_tenant(self, path: str, body: dict, caller: Caller) -> None:
            if path == "/api/wifi":
                # 改设备保存的 Wi-Fi：加密后经电视服务发给设备（server/relay/wifi.py）。
                self._json(wifi_api.post(relay, caller, body, self._ip()))
                return
            if path == "/api/bind":
                claim = body.get("claim")
                if not isinstance(claim, str):
                    self._json({"ok": False, "error": "请求格式不对"}, 400)
                    return
                self._json(relay.bind(claim.strip().replace(" ", "").replace("-", ""), caller, self._ip()))
                return
            if path == "/api/invites":
                name = body.get("name") or ""
                self._json(relay.create_invite(name if isinstance(name, str) else "", caller))
                return
            match = _DEVICE_API.match(path)
            if match:
                device_id, action = match.group(1), match.group(2)
                if action == "unbind":
                    self._json(relay.unbind_device(device_id, caller, self._ip()))
                elif action == "repair":
                    self._json(relay.repair_device(device_id, caller))
                else:
                    name = body.get("name")
                    if not isinstance(name, str):
                        self._json({"ok": False, "error": "请求格式不对"}, 400)
                        return
                    self._json(relay.rename_device(device_id, name, caller))
                return
            self._not_found()

        def _delete(self):
            if self._edition_off(self._path()):
                return
            if setup.pending(relay):
                self._not_found()
                return
            caller = self._caller()
            if caller is None:
                self._not_found()
                return
            path = self._path()
            match = _CREATOR.match(path)
            if match:
                self._json(relay.remove_creator(match.group(1), caller))
                return
            match = _HISTORY.match(path)
            if match:
                self._json(relay.forget(match.group(1), match.group(2), caller))
                return
            self._not_found()

        def log_message(self, *_args):
            pass

    return ManageHandler


def make_servers(relay: Relay, stream_port: int, manage_port: int,
                 bind: str = "127.0.0.1") -> tuple[ThreadingHTTPServer, ThreadingHTTPServer]:
    streams = ThreadingHTTPServer((bind, stream_port), _stream_handler(relay))
    manage = ThreadingHTTPServer((bind, manage_port), _manage_handler(relay))
    streams.daemon_threads = manage.daemon_threads = True
    # 片库（library.py）：中转自己的 ffmpeg 从 127.0.0.1 的这个端口取文件（/api/library/raw）。
    relay.manage_port = manage.server_address[1]
    return streams, manage


# 设备上宠物的个数（固件 xiaozhi_tv_ui_assets.h 的 PET_COUNT）。
PET_COUNT = 11
_ASSET_DIR = Path(__file__).resolve().parent / "assets"
# 手机遥控页用电脑版的样式表（console.css：颜色变量、控件、手机排版，M6）：页面里的地址换上内容散列当版本号，
# 样式改了手机就取新的，没改就用缓存（和电脑版共用一份）。
PAGE = (_ASSET_DIR / "remote.html").read_text(encoding="utf-8") \
    .replace("__CONSOLE_CSS__", console.CONSOLE_CSS_STAMP)
# 多用户：扫设备遥控码（/TV/R/）、绑定码（/TV/B/）、邀请链接（/tv/i/）的落地页。
JOIN_PAGE = (_ASSET_DIR / "join.html").read_text(encoding="utf-8")
# 清单和图标不带登录也要能取：浏览器取清单时不带 cookie。
ASSETS = {
    "/manifest.webmanifest": ("application/manifest+json",
                              (_ASSET_DIR / "manifest.webmanifest").read_bytes()),
    "/icon-180.png": ("image/png", (_ASSET_DIR / "icon-180.png").read_bytes()),
    "/icon-512.png": ("image/png", (_ASSET_DIR / "icon-512.png").read_bytes()),
    # RooTV 的图标（tools/make_icons.py 从 docs/design/media-center/brand/ 生成）。
    **{f"/{name}": (kind, (_ASSET_DIR / name).read_bytes()) for name, kind in (
        ("favicon.ico", "image/x-icon"), ("favicon.svg", "image/svg+xml"), ("apple-touch-icon.png", "image/png"),
        ("icon-192.png", "image/png"), ("icon-maskable-192.png", "image/png"),
        ("icon-maskable-512.png", "image/png"))},
    # 声波配网：手机把 Wi-Fi 名称和密码播成声音给配网中的电视听。不用登录，页面不连网。
    "/wifi": ("text/html; charset=utf-8", (_ASSET_DIR / "wifi.html").read_bytes()),
}
ASSETS["/TV/W"] = ASSETS["/wifi"]  # 二维码用的短地址；nginx 也把它转到 /wifi
# 扫码登录电脑：手机点「扫码登录电脑」时才加载（页面里写的是 /tv/scan.js?v=…，改了脚本就改版本号）。
# jsqr.js 是 jsQR 1.4.0（Apache-2.0，见 LICENSE.jsqr.txt），只在浏览器没有 BarcodeDetector 时加载。
ASSETS.update({f"/{name}": ("text/javascript; charset=utf-8", (_ASSET_DIR / name).read_bytes())
               for name in ("scan.js", "jsqr.js")})
# 电脑版（媒体中心界面）的样式和脚本（console.py：页面里的地址带内容散列）。
ASSETS.update(console.CONSOLE_ASSETS)
# 宠物图（设计稿导出的 3 倍图），手机遥控页的「我的宠物」用。
ASSETS.update({f"/pets/{p.name}": ("image/png", p.read_bytes())
               for p in sorted((_ASSET_DIR / "pets").glob("*.png"))})
# 播放器毛绒吉祥物状态图与进度滑块（player/*.png）。
ASSETS.update({f"/player/{p.name}": ("image/png", p.read_bytes())
               for p in sorted((_ASSET_DIR / "player").glob("*.png"))})
# 启动时各压一次 gzip、算好 ETag（static.py）：回答时只挑一份，不再花 CPU。图片不压（本来就压过）。
PACKED = {path: static.pack(kind, data) for path, (kind, data) in ASSETS.items()}
# 遥控页和落地页也一样（电脑版的几个页面在 console.PACKED_PAGES）。
PACKED_PAGES = {"remote": static.pack("text/html; charset=utf-8", PAGE.encode()),
                "join": static.pack("text/html; charset=utf-8", JOIN_PAGE.encode())}
NOT_FOUND = ("<!doctype html><meta charset=utf-8><meta name=viewport content='width=device-width'>"
             "<body style='background:#1c1915;color:#e6dcc8;font:16px/1.6 serif;padding:24px'>"
             "<p>打不开。请用小电视状态页上的二维码重新扫一下。</p>")
