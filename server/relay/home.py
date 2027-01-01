"""电脑版（媒体中心界面）的首页、「播放到」和遥控面板多出来的接口。

设计见 docs/superpowers/specs/2026-10-24-media-center-ui-design.md 第 4、5、8、11 节。原来的接口都还在，
这里只是把它们拼起来，页面画首页不用发十个请求：

- GET /api/home：首页的几排（大图 hero、继续观看、直播·正在播、UP 主更新、剧集追更、我的片库）。每一项都是
  同一种「节目」：{id, kind, title, subtitle, art, progress?, live?, source, play}。play 原样交给
  POST /api/play。按调用者算，HOME_CACHE_S 秒内同一个人再问直接给上次的；访客只有直播。
- GET /api/targets：「播放到」的每一行：调用者能遥控的每台小电视（在线、最后在线、型号、正在播什么、能做什么），
  加上「这台电脑」（只有家庭服务器、电脑客户端才有：云端和精简版没有在电脑上看）。
- POST /api/play {target, item, viewer}：一个入口，按目标和节目分到原来的换台、订阅播放、选集、投屏、
  重播和「在电脑上看」上。失败时 reason 是 offline / needs_login / youtube_off / no_device / bad。
- POST /api/sleep {device, minutes}：遥控面板的「定时关」，用语音命令那个定时（voicecmds.set_timer：到点调暗
  背光再暂停）；0 取消。剩下多少分钟在 /api/state 的 sleep 里。

电脑上看的进度（PcProgress）：设计的 Q4——电脑上看到哪儿另记，「继续观看」里显示，但从不往后推小电视的
剧集进度、不标看过。web.Relay 在内存里跟着每一路（_pc_cursor），这里把它存进数据目录的 pc-progress.json，
按用户分开，重启后电脑上接着看也从这里起。片库的视频（键 lib:<id>）例外：小电视上看的也记在这里（记录里有
device，小电视的名字），电脑上、小电视上都从这里接着放（library.tv_progress）。

B 站的封面、头像（CoverWarm）：图床地址只记在客户端内存里（bilibili.Bilibili.cover/face），是取投稿列表、
剧集时 B 站顺带给的；订阅的列表本身存在状态文件和共享缓存里，半小时内、没在小电视上放过的台不会重新去取。
所以重启以后「UP 主更新」「剧集追更」全是占位图。首页发现某个 B 站的台缺封面时，在后台一个一个重新取一次
它的列表（只为封面，列表照旧），同一个台 COVER_WARM_AGAIN_S 秒内不再取。
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
import urllib.parse
from pathlib import Path

from .. import channel_groups, edition
from . import table, voicecmds
from .state import is_fav
from .tenants import Caller, NotFound

HOME_CACHE_S = 4.0
ROW_MAX = 20
LIVE_MAX = 16
CONTINUE_MAX = 24
DISMISSED_CONTINUE_MAX = 200
PER_CREATOR = 3
_CN_SITES = ("youku", "qq", "iqiyi", "mgtv")
_TITLE_NORM_RE = re.compile(r"[\s·:：\-—_（）()《》【】\[\].,，。!！?？]+")
_DISMISSED_LOCK = threading.Lock()
# 电脑上的进度：每个用户最多记这么多条；看了不到 MIN_S 秒、离结尾不到 END_S 秒的不算「看到一半」。
# 片库的（lib:<id>）另算，最多 LIB_PROGRESS_MAX 条：片库的播放历史一集一行，一部剧几十集，不能挤掉 B 站的。
PROGRESS_MAX = 40
LIB_PROGRESS_MAX = 400
PROGRESS_MIN_S = 30
PROGRESS_END_S = 30
# 进度变化不到这么多秒就不重写文件。
PROGRESS_STEP_S = 5
# 每条记录最多记多少个「电脑上看完了」的集（选集里打 ✓ 的）。
DONE_MAX = 1000
PC_NAME = "这台电脑"


def finished(position: float, duration: float, done: bool = False) -> bool:
    """一条进度算不算看完了：离结尾不到 PROGRESS_END_S 秒（「继续观看」不收的那种）；或者记过看完了（done），
    后来又没重新看到 PROGRESS_MIN_S 秒以后（重看到一半的照「看到一半」算）。不知道多长时只看 done。
    片库的播放历史标「看完了」、再放时从头放（web.py 的 _pc_library、library.py 的 play_tv）都按它。"""
    if duration and position > duration - PROGRESS_END_S:
        return True
    return bool(done) and (not duration or position < PROGRESS_MIN_S)
_TV_SITES = {"bilibili": "B 站", "youtube": "YouTube"}


def thumb(url: str, size: str = "v") -> str:
    """封面经本站的缩略图代理（bilisearch.py；B 站图床和 i.ytimg.com）。"""
    if not url:
        return ""
    return "api/bili/thumb?" + urllib.parse.urlencode({"s": size, "u": url})


def youtube_cover(video_id: str) -> str:
    return thumb(f"https://i.ytimg.com/vi/{video_id}/mqdefault.jpg")


def raw_cover(relay, site: str, *keys) -> str:
    """封面的原图地址（B 站图床、i.ytimg.com，还没经缩略图代理）：按顺序试 keys（一集的 id、它所在的视频、
    剧集的 ss…），给第一个记得的；都不知道时为空串。只查内存，不访问网站。"""
    if site == "web":
        from . import websites
        url, _ = websites.web_cover_of(relay, *keys)
        return url
    getter = None if site == "youtube" else getattr(relay.clients.get("bilibili"), "cover", None)
    for key in keys:
        key = str(key or "")
        head = key.split("/", 1)[0]
        if not key:
            continue
        if site == "youtube":
            if len(head) == 11:
                return f"https://i.ytimg.com/vi/{head}/mqdefault.jpg"
            continue
        if getter is None:
            return ""
        try:
            url = getter(key) or (getter(head) if head != key else "")
        except Exception:  # noqa: BLE001 —— 测试替身、旧客户端：没有封面就用占位图
            return ""
        if isinstance(url, str) and url:
            return url
    return ""


def stored_cover(raw, site: str = "") -> str:
    """记在 pc-progress.json 里的封面地址：B 站/YouTube 只认各自图床，web 站认安全的原图或代理地址。"""
    if site == "web":
        from . import websites
        return websites.unwrap_thumb_url(raw) if isinstance(raw, str) and raw else ""
    from .bilibili import cover_url
    from .bilisearch import youtube_thumb_url
    return cover_url(raw) or youtube_thumb_url(raw) if isinstance(raw, str) and raw else ""


def _cover(relay, site: str, key: str, size: str = "v") -> str:
    return thumb(raw_cover(relay, site, key), size)


def _face(relay, site: str, source: str) -> str:
    if site != "bilibili":
        return ""
    getter = getattr(relay.clients.get("bilibili"), "face", None)
    try:
        url = getter(source) if getter is not None else ""
    except Exception:  # noqa: BLE001
        return ""
    return thumb(url, "f") if isinstance(url, str) else ""


# 缺封面时补取：两次之间隔几秒、同一个台多久内不再取、排队最多几个。
COVER_WARM_GAP_S = 1.0
COVER_WARM_AGAIN_S = 30 * 60
COVER_WARM_QUEUE = 64


class CoverWarm:
    """B 站的台缺封面（重启后内存里的图床地址没了）：后台重新取一次它的列表，B 站客户端顺带记下封面和头像。
    start：怎么开后台线程（测试换成先记下来、自己叫）。"""

    def __init__(self, relay, start=None, gap_s: float = COVER_WARM_GAP_S,
                 again_s: float = COVER_WARM_AGAIN_S, clock=time.monotonic, sleep=time.sleep):
        self.relay = relay
        self.start = start or (lambda work: threading.Thread(target=work, daemon=True, name="cover-warm").start())
        self.gap_s, self.again_s = gap_s, again_s
        self.clock, self.sleep = clock, sleep
        self.lock = threading.Lock()
        self._asked: dict[tuple, float] = {}
        self._queue: list[tuple] = []
        self._running = False

    def want(self, kind: str, source: str) -> None:
        """kind 是 "up"（投稿列表）、"series"（剧集）或 "video"（一个视频）；source 是 UP 主的 mid、剧集的 ss…/BV 号、
        视频的 BV 号。收藏夹（fav…）不取：它的列表要主人自己的 B 站登录，这里没有（封面用视频自己的）。"""
        if kind == "series" and str(source).startswith("fav"):
            return
        key = (kind, str(source))
        now = self.clock()
        with self.lock:
            at = self._asked.get(key)
            if (at is not None and now - at < self.again_s) or len(self._queue) >= COVER_WARM_QUEUE:
                return
            self._asked[key] = now
            if len(self._asked) > 1000:
                self._asked = {k: v for k, v in self._asked.items() if now - v < self.again_s}
            self._queue.append(key)
            if self._running:
                return
            self._running = True
        self.start(self._work)

    def pending(self) -> bool:
        with self.lock:
            return self._running or bool(self._queue)

    def _work(self) -> None:
        first = True
        while True:
            with self.lock:
                if not self._queue:
                    self._running = False
                    return
                kind, source = self._queue.pop(0)
            if not first:
                self.sleep(self.gap_s)
            first = False
            client = self.relay.clients.get("bilibili")
            try:
                if kind == "series":
                    client.series(source)
                    cat = getattr(client, "category", lambda _: "")(source)
                    if cat:
                        states = []
                        if getattr(self.relay, "tenant", False):
                            cache_lock = getattr(self.relay, "_cache_lock", None)
                            users = getattr(self.relay, "_users", None)
                            if users is not None:
                                if cache_lock is not None:
                                    with cache_lock:
                                        states = list(users.values())
                                else:
                                    states = list(users.values())
                        elif getattr(self.relay, "state", None) is not None:
                            states = [self.relay.state]
                        for st in states:
                            changed = False
                            with st.lock:
                                for c in st.creators:
                                    if (c.kind == "series" and c.site == "bilibili"
                                            and c.source == source and not c.category):
                                        c.category = cat
                                        changed = True
                                if changed:
                                    st.save()
                elif kind == "video":
                    client.video(source)          # 电脑上看过的一个视频（继续观看）：视频信息里有封面
                else:
                    client.uploads(source)
            except Exception as error:  # noqa: BLE001 —— 后台线程：取不到下次再说，页面照旧用占位图
                self.relay.log(f"补取 {source} 的封面失败：{type(error).__name__}")


def _warm(relay, kind: str, site: str, source: str) -> None:
    if site != "bilibili" or not source or relay.clients.get("bilibili") is None:
        return
    warm = getattr(relay, "_cover_warm", None)
    if warm is None:
        warm = relay._cover_warm = CoverWarm(relay)
    warm.want(kind, source)


# ---------------------------------------------------------------- 电脑上的进度

class PcProgress:
    """{用户 id: {键: 记录}}，键是 UP 主 / 剧集的台 id（up01、sr03），投屏的视频是 v:<网站>:<id>。
    记录：channel、bvid（正在看的那一集 / 那个视频）、site、title、name（台名）、position、duration、index、
    total、series、at；投屏的多集视频（多 P、合集、番剧、YouTube 播放列表）再有 item（投的那个视频的 id）、
    part（第几集）、kind（"pages" 等）、list（YouTube 播放列表）。done 是电脑上看完了的各集的 bvid（选集里的 ✓）。
    片库的视频键是 lib:<条目 id>，小电视上看的再有 device（那台的名字）。cover 是继续观看用的封面原图地址
    （B 站图床、i.ytimg.com；放的时候知道就记下，旧记录在首页上补，set_cover），页面经缩略图代理取。"""

    def __init__(self, path: Path, clock=time.time):
        self.path = Path(path)
        self.clock = clock
        self.lock = threading.Lock()
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
        self._data: dict[str, dict] = {str(k): dict(v) for k, v in data.items()
                                       if isinstance(v, dict)} if isinstance(data, dict) else {}

    def get(self, user: int, key: str) -> dict | None:
        with self.lock:
            found = self._data.get(str(user), {}).get(key)
            return dict(found) if isinstance(found, dict) else None

    def users(self) -> list[int]:
        """记过进度的各个用户（片库的预读看所有人的「继续观看」，librarypre.py）。"""
        with self.lock:
            return [int(k) for k in self._data if k.lstrip("-").isdigit()]

    def rows(self, user: int) -> list[tuple[str, dict]]:
        with self.lock:
            mine = self._data.get(str(user), {})
            items = [(k, dict(v)) for k, v in mine.items() if isinstance(v, dict)]
        return sorted(items, key=lambda kv: -float(kv[1].get("at") or 0))

    def put(self, user: int, key: str, record: dict) -> None:
        with self.lock:
            mine = self._data.setdefault(str(user), {})
            old = mine.get(key)
            if isinstance(old, dict) and old.get("bvid") == record.get("bvid") and \
                    abs(float(old.get("position") or 0) - float(record.get("position") or 0)) < PROGRESS_STEP_S:
                return
            fresh = dict(record, at=self.clock())
            if isinstance(old, dict) and old.get("done") and "done" not in record:
                fresh["done"] = old["done"]
            if isinstance(old, dict) and old.get("cover") and not record.get("cover") and \
                    old.get("bvid") == record.get("bvid"):
                fresh["cover"] = old["cover"]       # 首页补上的封面：同一集接着记
            mine[key] = fresh
            # 超了就去掉同一类里最旧的（片库的和别的各算各的）。
            lib = key.startswith("lib:")
            same = [k for k in mine if k.startswith("lib:") == lib]
            while len(same) > (LIB_PROGRESS_MAX if lib else PROGRESS_MAX):
                oldest = min(same, key=lambda k: float(mine[k].get("at") or 0))
                mine.pop(oldest)
                same.remove(oldest)
            self._save()

    def set_cover(self, user: int, key: str, url: str) -> None:
        """给还没有封面（或记的不是能用的图床地址）的记录补上（首页上找到了封面的旧记录）；有了就不改，不动 at。"""
        with self.lock:
            record = self._data.get(str(user), {}).get(key)
            if not isinstance(record, dict) or stored_cover(record.get("cover"), record.get("site") or "") or not url:
                return
            record["cover"] = url
            self._save()

    def mark_done(self, user: int, key: str, bvid: str) -> None:
        """电脑上看完了 key 这一项里的 bvid（一集）：记进 done，选集里打 ✓。从不碰小电视的「看过」。"""
        with self.lock:
            mine = self._data.setdefault(str(user), {})
            record = mine.get(key)
            if not isinstance(record, dict):
                record = mine[key] = {"at": self.clock()}
            done = [b for b in record.get("done") or [] if isinstance(b, str) and b != bvid]
            record["done"] = (done + [bvid])[-DONE_MAX:]
            self._save()

    def done(self, user: int, key: str) -> set[str]:
        found = self.get(user, key)
        return {b for b in (found or {}).get("done") or [] if isinstance(b, str)}

    def forget(self, user: int, key: str) -> None:
        with self.lock:
            if self._data.get(str(user), {}).pop(key, None) is not None:
                self._save()

    def forget_user(self, user: int) -> None:
        """删除指定用户的全部播放进度记录。"""
        with self.lock:
            if self._data.pop(str(user), None) is not None:
                self._save()

    def forget_prefix(self, user: int, prefix: str) -> int:
        """去掉这个用户键以 prefix 开头的所有记录（清空片库的播放历史：lib:），别的不动；返回去掉了几条。"""
        with self.lock:
            mine = self._data.get(str(user), {})
            gone = [k for k in mine if k.startswith(prefix)]
            for k in gone:
                mine.pop(k)
            if gone:
                self._save()
            return len(gone)

    def _save(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_name(self.path.name + ".tmp")
            tmp.write_text(json.dumps(self._data, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, self.path)
        except OSError:
            pass


class DismissedContinue:
    """持久化用户从首页「继续观看」删除的条目 ID（主要是远端平台记录，防止下次拉取又出现）。

    结构：{用户 id: {条目 id: 删除时间戳}}，每个用户最多保留 DISMISSED_CONTINUE_MAX 条，文件权限 0600。
    """

    def __init__(self, path: Path | None, clock=time.time):
        self.path = Path(path) if path is not None else None
        self.clock = clock
        self.lock = threading.Lock()
        self._data: dict[str, dict[str, float]] = {}
        if self.path is not None:
            try:
                raw = json.loads(self.path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                raw = {}
            if isinstance(raw, dict):
                for uid, book in raw.items():
                    if isinstance(book, dict):
                        self._data[str(uid)] = {
                            str(k): float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else 0.0
                            for k, v in book.items()
                        }

    def ids(self, user: int | None) -> set[str]:
        uid = str(user if user is not None else 0)
        with self.lock:
            return set(self._data.get(uid, {}).keys())

    def add(self, user: int | None, cid: str) -> None:
        uid = str(user if user is not None else 0)
        with self.lock:
            mine = self._data.setdefault(uid, {})
            mine[cid] = float(self.clock())
            if len(mine) > DISMISSED_CONTINUE_MAX:
                keep = sorted(mine.items(), key=lambda kv: kv[1])[-DISMISSED_CONTINUE_MAX:]
                self._data[uid] = dict(keep)
            self._save()

    def forget(self, user: int | str | None) -> None:
        uid = str(user if user is not None else 0)
        with self.lock:
            if self._data.pop(uid, None) is not None:
                self._save()

    def _save(self) -> None:
        if self.path is None:
            return
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_name(f".{self.path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as handle:
                    json.dump(self._data, handle, ensure_ascii=False)
                os.chmod(tmp, 0o600)
                os.replace(tmp, self.path)
            except BaseException:
                try:
                    os.unlink(tmp)
                except OSError:
                    pass
                raise
        except OSError:
            pass


def _dismissed_continue_path(relay) -> Path | None:
    explicit = getattr(relay, "dismissed_continue_path", None)
    if explicit:
        return Path(explicit)
    store = getattr(relay, "pc_progress", None)
    store_path = getattr(store, "path", None)
    if store_path:
        return Path(store_path).parent / "dismissed-continue.json"
    accounts = getattr(relay, "accounts", None)
    acc_path = getattr(accounts, "path", None)
    if acc_path:
        return Path(acc_path).parent / "dismissed-continue.json"
    return None


def _dismissed_store(relay) -> DismissedContinue:
    existing = getattr(relay, "_dismissed_continue", None)
    if existing is not None:
        return existing
    with _DISMISSED_LOCK:
        existing = getattr(relay, "_dismissed_continue", None)
        if existing is None:
            clock = getattr(relay, "clock", time.time)
            existing = DismissedContinue(_dismissed_continue_path(relay), clock=clock)
            try:
                relay._dismissed_continue = existing
            except (AttributeError, TypeError):
                pass
        return existing


def _norm_title(title: str) -> str:
    return _TITLE_NORM_RE.sub("", str(title or "")).lower()


def _norm_url(url: str) -> str:
    text = str(url or "").strip()
    if not text:
        return ""
    try:
        parsed = urllib.parse.urlsplit(text)
    except ValueError:
        return text
    return urllib.parse.urlunsplit((parsed.scheme.lower(), parsed.netloc.lower(), parsed.path, parsed.query, ""))


def _safe_int(value) -> int:
    if isinstance(value, bool) or value is None:
        return 0
    try:
        return int(float(value))
    except (ValueError, TypeError):
        return 0


def _updated_ts(row: dict) -> float:
    val = (row.get("progress") or {}).get("updated_at")
    if isinstance(val, bool) or val is None:
        return 0.0
    try:
        return float(val)
    except (ValueError, TypeError):
        return 0.0


# ---------------------------------------------------------------- 播放到

def _last_seen(relay, caller: Caller) -> dict[str, float]:
    if not relay.tenant:
        return {}
    if caller.guest:
        row = relay.accounts.device(caller.device) if caller.device else None
        return {row["id"]: row.get("last_seen") or 0} if row else {}
    if caller.user is None:
        return {}
    return {row["id"]: row.get("last_seen") or 0 for row in relay.accounts.devices_of(caller.user)}


def _pc_allowed(relay, caller: Caller) -> bool:
    # 精简版没有在电脑上看（edition.LITE_BLOCKED 拦了 /api/watch）：不列「这台电脑」，也不拿它当默认。
    return relay.watch is not None and not caller.guest and caller.user is not None and not edition.is_lite()


def targets(relay, caller: Caller) -> dict:
    from ..tenancy.accounts import MODEL_NAMES
    seen = _last_seen(relay, caller)
    auto = relay.target(caller)["id"]
    rows = []
    for dev in relay.devices_for(caller):
        playing = relay._playing(dev)
        online = playing["online"]
        row = {"id": dev["id"], "kind": "tv", "name": dev["name"], "online": online,
               "last_seen": seen.get(dev["id"], 0), "auto": dev["id"] == auto,
               "model": dev.get("model") or "",
               "model_name": MODEL_NAMES.get(dev.get("model") or "", dev.get("model") or "小电视"),
               "mine": (not relay.tenant) or (not caller.guest and dev.get("owner") == caller.user),
               "now": None, "caps": {"switch": bool(playing["switch"])}}
        if online:
            now = relay.now(relay.groups(dev), dev)
            video = now.get("video") or {}
            status = playing.get("device") or {}
            row["now"] = {"channel": now["channel"], "name": now["name"], "group": now["group"], "n": now["n"],
                          "title": now["title"], "episode": now["episode"], "total": now["total"],
                          "paused": bool(video.get("paused"))}
            row["caps"].update(seek=bool(video), listen="audio_only" in status, pet="pet" in status,
                               dials=bool(status))
            row["listen"] = status.get("audio_only") == 1
        rows.append(row)
    if _pc_allowed(relay, caller):
        rows.append({"id": "pc", "kind": "pc", "name": PC_NAME, "online": True, "mine": True,
                     "caps": {"seek": True}})
    return {"ok": True, "targets": rows, "auto": auto or ("pc" if _pc_allowed(relay, caller) else "")}


def _reason(error: str) -> str:
    text = error or ""
    if "没在线" in text:
        return "offline"
    if "YouTube" in text and ("没配置" in text or "还没开启" in text or "没开" in text):
        return "youtube_off"
    if "会员" in text or "登录" in text:
        return "needs_login"
    if "还没有绑定" in text:
        return "no_device"
    return "failed"


def _bad() -> dict:
    return {"ok": False, "reason": "bad", "error": "请求格式不对"}


def _int(value) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _pc_body(item: dict) -> dict | None:
    """节目 → 「在电脑上看」（Relay.watch_direct）的请求体。"""
    kind = item.get("kind")
    channel = item.get("channel")
    if kind in ("live", "channel") and isinstance(channel, str) and channel:
        return {"channel": channel}
    if kind == "bililive" and item.get("room"):
        return {"bililive": str(item["room"]), "title": str(item.get("title") or ""), "uname": str(item.get("uname") or "")}
    if kind == "ytlive" and item.get("id"):
        return {"ytlive": str(item["id"]), "title": str(item.get("title") or ""), "uname": str(item.get("uname") or "")}
    if kind in ("episode", "video") and isinstance(channel, str) and channel[:2] in channel_groups.RELAY_PREFIXES:
        n = _int(item.get("episode") if kind == "episode" else item.get("index"))
        return {"channel": channel, "episode": n} if n else {"channel": channel}
    if kind == "cast" and isinstance(item.get("url"), str):
        return {"url": item["url"]}
    if kind == "history" and isinstance(item.get("site"), str) and isinstance(item.get("id"), str):
        return {"video": {"site": item["site"], "id": item["id"]}}
    if kind == "library" and isinstance(item.get("id"), str):
        # 我的片库（library.py）：按条目 id，浏览器直接放文件。
        return {"library": item["id"]}
    if kind == "feed":
        # 首页自己账号的几排、「我的关注」里的视频（accountfeeds.py）：按链接在电脑上看；观看记录从看到的地方起。
        from .accountfeeds import play_url, start_of
        url = play_url(item)
        if url is None:
            return None
        body = {"url": url}
        if start_of(item) is not None:
            body["start"] = start_of(item)
        return body
    return None


def play(relay, caller: Caller, body: dict, *, session_id: str = "") -> dict:
    item = body.get("item")
    target = body.get("target")
    if not isinstance(item, dict) or not isinstance(item.get("kind"), str) or \
            (target is not None and not isinstance(target, str)):
        return _bad()
    uid = str(caller.user) if caller.user is not None else "default"
    kind_norm = item["kind"]
    if kind_norm == "library":
        vault_store = getattr(relay, "vault", None)
        if vault_store is not None and not caller.guest:
            from .vault import is_library_item_hidden
            hidden = vault_store.all_hidden_hashes(exclude_unlocked_for=(uid, session_id))
            lib = getattr(relay, "library", None)
            lib_id = item.get("id")
            lib_item = lib.item(lib_id) if (lib is not None and isinstance(lib_id, str)) else None
            if hidden and is_library_item_hidden(lib, hidden, lib_item if lib_item is not None else lib_id):
                return {"ok": False, "reason": "failed", "error": "内容已隐藏或保险箱已锁定"}
    kids_store = getattr(relay, "kids", None)
    if kids_store is not None and not caller.guest:
        kr = kids_store.restriction(uid)
        if kr["enabled"]:
            if kr["limit_reached"]:
                return {"ok": False, "reason": "failed", "error": "今日观影时长已达上限"}
            if kind_norm in ("cast", "cnplat") or isinstance(item.get("url"), str):
                return {"ok": False, "reason": "failed", "error": "儿童模式下不支持外部链接投屏播放"}
            if kind_norm == "library":
                from .kids import kids_allows_item
                lib = getattr(relay, "library", None)
                lib_id = item.get("id")
                lib_item = lib.item(lib_id) if (lib is not None and isinstance(lib_id, str)) else None
                if lib_item is not None:
                    libtags = getattr(relay, "libtags", None)
                    utags = libtags.user_map(uid) if libtags is not None else None
                    probe = lib_item
                    if not lib_item.get("category") and callable(getattr(lib, "_infer_category", None)):
                        folder = str(lib_item.get("folder") or str(lib_item.get("path") or "").rpartition("/")[0])
                        if lib._infer_category(str(lib_item.get("kind") or ""), None, folder) == "anime":
                            probe = dict(lib_item, category="anime")
                    if not kids_allows_item(lib, probe, kr["allowed_tags"], user_tags=utags):
                        return {"ok": False, "reason": "failed", "error": "儿童模式下不允许播放该内容"}
    if target == "pc":
        if edition.is_lite():
            return {"ok": False, "reason": "off", "error": edition.OFF_MESSAGE, "edition": "lite"}
        if relay.watch is None:
            raise NotFound("watch")
        request = _pc_body(item)
        if request is None:
            return _bad()
        request["viewer"] = body.get("viewer")
        # 页面会放点播（vod.py）、要哪个清晰度、能不能放 DASH（ytvod.py）：原样带给 watch_direct（web.py 的 _prefer）。
        # 片库：caps 是页面能不能放 HEVC（library.plan）。
        request.update({k: body[k] for k in ("vod", "quality", "dash", "ytq", "caps") if k in body})
        device = body.get("device") if isinstance(body.get("device"), str) and body.get("device") else None
        if session_id:
            try:
                answer = relay.watch_direct(caller, device, request, session_id=session_id)
            except TypeError:
                answer = relay.watch_direct(caller, device, request)
        else:
            answer = relay.watch_direct(caller, device, request)
        answer["target"] = "pc"
        if not answer.get("ok"):
            answer["reason"] = _reason(answer.get("error", ""))
        relay.forget_home(caller)
        return answer
    dev = relay.find_device(target, caller) if target else relay.target(caller)
    if dev is None:
        raise NotFound(target)
    if not dev["id"]:
        return {"ok": False, "reason": "no_device", "error": "还没有绑定小电视"}
    if not relay._playing(dev)["online"]:
        return {"ok": False, "reason": "offline", "error": f"{dev['name']}没在线", "target": dev["id"]}
    kind, cid = item["kind"], item.get("channel")
    note = ""
    if kind == "live" or (kind == "channel" and cid == table.CAST_ID):
        if not isinstance(cid, str):
            return _bad()
        answer = relay.switch(cid, caller, dev["id"])
    elif kind in ("channel", "video") and isinstance(cid, str) and cid[:2] in channel_groups.RELAY_PREFIXES:
        answer = relay.play_subscription(cid, caller, dev["id"])
        index = _int(item.get("index"))
        if answer.get("ok") and kind == "video" and index:
            state = relay._account(caller)
            creator = state.get(cid)
            upcoming = state.peek_video(cid)
            if creator is not None and upcoming is not None and 1 <= index <= len(creator.videos) and \
                    creator.videos[index - 1].bvid != upcoming.bvid:
                note = f"小电视从「{creator.name}」下一个没看的视频播起"
    elif kind == "episode" and isinstance(cid, str) and cid[:2] in ("sr", "fv"):
        n = _int(item.get("episode"))
        if not n:
            return _bad()
        answer = relay.play_episode(cid, n, caller, dev["id"])
    elif kind == "cast" and isinstance(item.get("url"), str):
        answer = relay.cast(item["url"], caller, dev["id"])
        cid = table.CAST_ID
    elif kind == "history" and isinstance(item.get("site"), str) and isinstance(item.get("id"), str):
        answer = relay.replay(item["site"], item["id"], caller, dev["id"])
        cid = table.CAST_ID
    elif kind == "feed":
        from .accountfeeds import play_tv
        answer = play_tv(relay, caller, dev, item)
        cid = table.CAST_ID
    elif kind == "library":
        # 我的片库：放进小电视的投屏位，从上次看到的地方接着放（library.play_tv；访客不行）。
        from .library import play_tv as library_tv
        if session_id:
            answer = library_tv(relay, caller, dev, item.get("id"), session_id=session_id)
        else:
            answer = library_tv(relay, caller, dev, item.get("id"))
        cid = table.CAST_ID
    else:
        return _bad()
    answer = dict(answer, target=dev["id"], target_name=dev["name"])
    if answer.get("ok"):
        answer.setdefault("channel", cid)
        if note:
            answer.setdefault("note", note)
    else:
        answer["reason"] = _reason(answer.get("error", ""))
    relay.forget_home(caller)
    return answer


def sleep(relay, caller: Caller, device: str | None, minutes) -> dict:
    """定时关：minutes 分钟后调暗再暂停（0 取消）。和换台一样作用在点名的那台（或遥控的那台）上。"""
    minutes = _int(minutes)
    if minutes is None or not 0 <= minutes <= voicecmds.TIMER_MAX_MIN:
        return {"ok": False, "error": f"定时最长 {voicecmds.TIMER_MAX_MIN // 60} 小时"}
    dev = relay._pick(caller, device)
    if not dev["id"]:
        return {"ok": False, "error": "还没有绑定小电视"}
    if minutes and not relay._playing(dev)["online"]:
        return {"ok": False, "error": f"{dev['name']}没在线"}
    body = {"action": "set", "minutes": minutes} if minutes else {"action": "cancel"}
    answer = voicecmds.set_timer(relay, dev["id"], caller, body)
    if answer.get("ok") and not minutes:
        answer["timer"] = None
    return dict(answer, device=dev["id"])


# ---------------------------------------------------------------- 首页

def _live_rows(relay, caller: Caller, dev: dict, account) -> list[dict]:
    if relay.main_channels is None:
        return []
    live = [(cid, name) for cid, name in channel_groups.read_table(relay.main_channels)]
    if not live:
        return []
    state = account if relay.tenant and not dev["id"] and account is not None else None
    place = {}
    for group in relay.groups(dev, state):
        for c in group["channels"]:
            place[c["id"]] = (group["name"], c["n"])
    guide = getattr(relay, "guide", None)
    now = relay.clock()
    epg = guide.lookup([cid for cid, _ in live][:400], now) if guide is not None and guide.enabled else {}
    logos = getattr(relay, "logos", None)
    known = logos.known() if logos is not None else set()
    # 真画面封面（linecheck.py 后台检测线路时取的）：有就用它当卡片的图，台标照旧叠在左下角。
    checker = getattr(relay, "linecheck", None)
    covers = checker.covers.stamps() if checker is not None and checker.covers is not None else {}
    playing = relay._playing(dev) if dev["id"] else {"online": False, "channel": ""}
    on_tv = playing["channel"] if playing["online"] else ""
    order = sorted(range(len(live)), key=lambda i: (live[i][0] != on_tv,
                                                    not (epg.get(live[i][0]) or {}).get("now"), i))
    rows = []
    for i in order[:LIVE_MAX]:
        cid, name = live[i]
        group, n = place.get(cid, ("", 0))
        guide_row = epg.get(cid) or {}
        current, upcoming = guide_row.get("now"), guide_row.get("next")
        item = {"id": f"live:{cid}", "kind": "live", "title": current["title"] if current else name,
                "subtitle": name, "source": "m3u", "play": {"kind": "live", "channel": cid},
                "channel": {"id": cid, "name": name, "group": group, "n": n,
                            "logo": f"api/art/logo/{cid}" if cid in known else ""},
                "art": {"url": f"api/art/live/{cid}?v={covers[cid]}" if cid in covers else "", "ratio": "wide"},
                "on_tv": cid == on_tv}
        if current or upcoming:
            item["live"] = {"title": current["title"] if current else "", "start": current["start"] if current else 0,
                            "end": current["end"] if current else 0,
                            "next_title": upcoming["title"] if upcoming else "",
                            "next_start": upcoming["start"] if upcoming else 0}
        rows.append(item)
    return rows


def _any_hidden(library, hidden_hashes: set[str] | None, candidates) -> bool:
    if not hidden_hashes:
        return False
    from .vault import is_library_item_hidden
    for raw in candidates:
        val = str(raw or "").strip()
        if val and is_library_item_hidden(library, hidden_hashes, val):
            return True
    return False


def _continue_item_kids_allowed(
    library,
    item: dict,
    kids_tags: set[str] | None,
    user_tags: dict | None,
) -> bool:
    from .kids import kids_allows_item
    eff_tags = set() if kids_tags is None else set(kids_tags)
    probe = item
    if not item.get("category") and library is not None and callable(getattr(library, "_infer_category", None)):
        folder = str(item.get("folder") or str(item.get("path") or "").rpartition("/")[0])
        if library._infer_category(str(item.get("kind") or ""), None, folder) == "anime":
            probe = dict(item, category="anime")
    return kids_allows_item(library, probe, eff_tags, user_tags=user_tags)


def _continue_rows(
    relay,
    caller: Caller,
    account,
    *,
    hidden_hashes: set[str] | None = None,
    kids_enabled: bool = False,
    kids_tags: set[str] | None = None,
    user_tags: dict | None = None,
) -> list[dict]:
    from .vault import is_library_item_hidden
    candidates: list[tuple[dict, tuple]] = []
    store = getattr(relay, "pc_progress", None)
    names = {}
    library = getattr(relay, "library", None) if not caller.guest else None
    shows: set[str] = set()
    dismissed = _dismissed_store(relay).ids(caller.user) if not caller.guest else set()
    with account.lock:
        creators = list(account.creators)
        for c in creators:
            names[c.id] = (c.name, c.kind, c.site, {v.bvid: n for n, v in enumerate(c.videos, 1)}, c.source)
    if store is not None:
        for key, rec in store.rows(caller.user):
            row_id = f"pc:{key}"
            if row_id in dismissed:
                continue
            position, duration = float(rec.get("position") or 0), float(rec.get("duration") or 0)
            if position < PROGRESS_MIN_S or (duration and position > duration - PROGRESS_END_S):
                continue
            site = rec.get("site") or "bilibili"
            if key.startswith("lib:"):
                # 片库的视频（library.py）：条目还在才显示；海报有就用。在电脑上、小电视上看的都记在这里
                # （device 是小电视的名字；没有时是电脑上看的）。一部剧只显示最近看的那一集。
                found = library.item(key[4:]) if library is not None else None
                if found is None:
                    continue
                if hidden_hashes and is_library_item_hidden(library, hidden_hashes, found):
                    continue
                if kids_enabled and not _continue_item_kids_allowed(library, found, kids_tags, user_tags):
                    continue
                episode = found["kind"] == "episode"
                if episode:
                    show = library.meta_key(found)
                    if show in shows:
                        continue
                    shows.add(show)
                shown = library.shown(found)
                candidates.append(({"id": row_id, "kind": "video", "title": shown["name"],
                                    "subtitle": found["title"] if episode else "片库", "source": "library",
                                    "art": {"url": shown["art"], "ratio": "wide"},
                                    "progress": {"position": int(position), "duration": int(duration),
                                                 "device": rec.get("device") or PC_NAME,
                                                 "updated_at": rec.get("at") or 0},
                                    "play": {"kind": "library", "id": found["id"]}},
                                   ("lib", str(found["id"]))))
                continue
            if kids_enabled:
                continue
            bvid = str(rec.get("bvid") or "")
            if key.startswith("v:"):
                # 投到电脑的视频：键里是投的那个视频的 id（多 P、合集、番剧时 bvid 是正在看的那一集）。
                play = {"kind": "history", "site": site, "id": key.split(":", 2)[2]}
                whole = str(rec.get("item") or play["id"])
                # 封面：这一集自己的，没有时用整个视频 / 番剧的；都不知道时后台取一次那个视频（番剧取一季）。
                covers, warm = (bvid, whole), ("series" if whole.startswith("ss") else "video", whole)
                subtitle = rec.get("name") or "投屏"
                if rec.get("part") and rec.get("total"):
                    n = int(rec["part"])
                    subtitle += f" · P{n}" if rec.get("kind") == "pages" else f" · 第 {n} 集"
                dedup_key = ("media", site, str(play["id"]))
            else:
                found = names.get(key)
                if found is None:
                    continue
                index = found[3].get(rec.get("bvid"))
                if not index:
                    continue
                series = found[1] == "series"
                play = {"kind": "episode" if series else "video", "channel": key,
                        ("episode" if series else "index"): index}
                subtitle = f"第 {index} 集" if series else found[0]
                # 剧集：这一集的，没有时用订阅的剧集封面（番剧的 ss…、多集视频的 BV 号）；UP 主的就是那个视频的。
                # 收藏夹（fav…）也只用那个视频的：收藏夹没有封面，它的列表要主人自己的登录，不在这里取。
                whole = series and not is_fav(key)
                covers = (bvid, found[4]) if whole else (bvid,)
                warm = ("series", found[4]) if whole else ("video", bvid)
                dedup_key = ("media", site, bvid) if bvid else ()
            title = rec.get("title") or ""
            if key.startswith("v:") and title.strip().isdigit() and rec.get("name"):
                # 番剧、电视剧的集名常常只是「1」：标题用剧名，下面写第几集。
                title, subtitle = rec["name"], f"第 {title.strip()} 集"
            if _any_hidden(library, hidden_hashes, (
                row_id, key, bvid, rec.get("item"), rec.get("title"), rec.get("name"), title, subtitle,
            )):
                continue
            # 放的时候记下的封面（rec 的 cover）；旧记录没有：内存里知道就补进去，不知道就后台取一次（CoverWarm）。
            art = stored_cover(rec.get("cover"), site)
            if not art:
                art = raw_cover(relay, site, *covers)
                if art and hasattr(store, "set_cover"):
                    store.set_cover(caller.user, key, art)
                elif not art and site != "web":
                    _warm(relay, warm[0], site, warm[1])
            if site == "web" and art:
                from . import websites
                _, page_ref = websites.web_cover_of(relay, *covers)
                art_url = websites.thumbs_of(relay).add(art, page_ref or rec.get("item") or bvid or art)
            else:
                art_url = thumb(art)
            candidates.append(({"id": row_id, "kind": "episode" if key[:2] in ("sr", "fv") else "video",
                                "title": title, "subtitle": subtitle, "source": site,
                                "art": {"url": art_url, "ratio": "wide"},
                                "progress": {"position": int(position), "duration": int(duration), "device": PC_NAME,
                                             "updated_at": rec.get("at") or 0},
                                "play": play},
                               dedup_key))
    # 小电视那边看到一半的（存着进度的视频）：按主人的状态，设备名写「小电视」。
    if not kids_enabled:
        with account.lock:
            for c in creators:
                for n, video in enumerate(c.videos, 1):
                    row_id = f"tv:{c.id}:{n}"
                    if row_id in dismissed:
                        continue
                    position = c.positions.get(video.bvid)
                    if position is None or position < PROGRESS_MIN_S:
                        continue
                    if video.duration and position > video.duration - PROGRESS_END_S:
                        continue
                    if _any_hidden(library, hidden_hashes, (
                        row_id, c.id, c.source, c.name, video.bvid, video.title,
                    )):
                        continue
                    series = c.kind == "series"
                    candidates.append(({"id": row_id, "kind": "episode" if series else "video",
                                        "title": video.title, "subtitle": f"{c.name} · 第 {n} 集" if series else c.name,
                                        "source": c.site,
                                        "art": {"url": thumb(raw_cover(relay, c.site, video.bvid,
                                                                       c.source if series and not is_fav(c.id) else "")),
                                                "ratio": "wide"},
                                        "progress": {"position": int(position), "duration": int(video.duration or 0),
                                                     "device": "小电视", "updated_at": 0},
                                        "play": {"kind": "episode", "channel": c.id, "episode": n} if series
                                        else {"kind": "video", "channel": c.id, "index": n}},
                                       ("media", c.site, video.bvid) if video.bvid else ()))
    # 优酷 / 腾讯视频 / 爱奇艺 / 芒果TV 最近观看（不阻塞；异常或接口缺失时静默跳过；儿童模式下不显示）。
    cnplat = getattr(relay, "cnplat", None)
    if not kids_enabled and cnplat is not None and not caller.guest and hasattr(cnplat, "recent_for_home"):
        try:
            cn_items = cnplat.recent_for_home(caller, limit=12) or []
        except Exception:  # noqa: BLE001
            cn_items = []
        for r in cn_items:
            if not isinstance(r, dict):
                continue
            site = str(r.get("site") or "").strip().lower()
            url = str(r.get("url") or "").strip()
            title = str(r.get("title") or "").strip()
            if not site or not url or not title:
                continue
            item_id = r.get("url") or r.get("id")
            row_id = f"cn:{site}:{item_id}"
            if row_id in dismissed:
                continue
            if _any_hidden(library, hidden_hashes, (row_id, url, r.get("id"), title)):
                continue
            position = _safe_int(r.get("position"))
            duration = _safe_int(r.get("duration"))
            if duration and position > duration - PROGRESS_END_S:
                continue
            episode = str(r.get("episode") or "").strip()
            site_label = str(r.get("site_label") or "").strip()
            candidates.append(({"id": row_id,
                                "kind": "episode" if episode else "video",
                                "title": title,
                                "subtitle": " · ".join(filter(None, [site_label, episode])),
                                "source": site,
                                "art": {"url": r.get("art") or "", "ratio": "wide"},
                                "progress": {"position": position,
                                             "duration": duration,
                                             "device": r.get("device") or site_label or "",
                                             "updated_at": _safe_int(r.get("at"))},
                                "play": {"kind": "cnplat", "site": site,
                                         "id": r.get("id") or url, "url": url, "title": title}},
                               ("cn", site, _norm_title(title), _norm_url(url))))
    # 内存里已有的 B 站 / YouTube 观看历史缓存（严格零网络 I/O；儿童模式下不显示）。
    feeds = getattr(relay, "account_feeds", None)
    if feeds is None:
        feeds = getattr(relay, "feeds", None)
    if not kids_enabled and feeds is not None and not caller.guest and caller.user is not None:
        cache = getattr(feeds, "_cache", None)
        lock = getattr(feeds, "lock", None)
        if isinstance(cache, dict):
            from .accountfeeds import media as feed_media
            snapshot: list[tuple[str, list]] = []
            if lock is not None:
                with lock:
                    for rid in ("bili_history", "yt_history"):
                        hit = cache.get((caller.user, rid))
                        if hit is not None and len(hit) >= 2 and isinstance(hit[1], list):
                            snapshot.append((rid, list(hit[1])))
            else:
                for rid in ("bili_history", "yt_history"):
                    hit = cache.get((caller.user, rid))
                    if hit is not None and len(hit) >= 2 and isinstance(hit[1], list):
                        snapshot.append((rid, list(hit[1])))
            for rid, entries in snapshot:
                for e in entries:
                    if not isinstance(e, dict) or not e.get("site") or not e.get("id") or not e.get("title"):
                        continue
                    if e.get("done"):
                        continue
                    pos = float(e.get("position") or 0)
                    dur = float(e.get("duration") or 0)
                    if dur and pos > dur - PROGRESS_END_S:
                        continue
                    if rid == "bili_history":
                        if pos < PROGRESS_MIN_S:
                            continue
                    elif 0 < pos < PROGRESS_MIN_S:
                        continue
                    row = feed_media(rid, e)
                    if row["id"] in dismissed:
                        continue
                    if _any_hidden(library, hidden_hashes, (
                        row["id"], e.get("id"), f"v:{e['site']}:{e['id']}", e.get("title"),
                    )):
                        continue
                    candidates.append((row, ("media", str(e["site"]), str(e["id"]))))

    candidates.sort(key=lambda pair: -_updated_ts(pair[0]))
    rows: list[dict] = []
    seen_ids: set[str] = set()
    seen_media: set[tuple[str, str]] = set()
    seen_cn_titles: set[tuple[str, str]] = set()
    seen_cn_urls: set[tuple[str, str]] = set()
    for row, dedup in candidates:
        rid = row.get("id") or ""
        if rid in seen_ids:
            continue
        if dedup:
            kind = dedup[0]
            if kind == "media":
                mkey = (dedup[1], dedup[2])
                if mkey in seen_media:
                    continue
                seen_media.add(mkey)
            elif kind == "cn":
                _, site, ntitle, nurl = dedup
                if (ntitle and (site, ntitle) in seen_cn_titles) or (nurl and (site, nurl) in seen_cn_urls):
                    continue
                if ntitle:
                    seen_cn_titles.add((site, ntitle))
                if nurl:
                    seen_cn_urls.add((site, nurl))
        seen_ids.add(rid)
        rows.append(row)
        if len(rows) >= CONTINUE_MAX:
            break
    return rows


def _creator_rows(relay, account, marks=None) -> list[dict]:
    """marks：统一的进度（detail.Marks）；有它时在电脑上看完了的也不算「新」，和 UP 主的资料页一样。"""
    found = []
    with account.lock:
        for c in account.creators:
            if c.kind != "up":
                continue
            watched = set(c.watched)
            fresh = [(n, v) for n, v in enumerate(c.videos, 1)
                     if v.bvid not in watched and not (marks is not None and marks.finished(v.bvid))][:PER_CREATOR]
            for n, video in fresh:
                found.append((video.pubdate or 0, c.id, c.name, c.site, c.source, n, video))
    found.sort(key=lambda row: -row[0])
    rows = []
    for pubdate, cid, name, site, source, n, video in found[:ROW_MAX]:
        art, face = _cover(relay, site, video.bvid), _face(relay, site, source)
        if not art or not face:
            _warm(relay, "up", site, source)
        rows.append({"id": f"v:{cid}:{video.bvid}", "kind": "video", "title": video.title, "subtitle": name,
                     "source": site, "new": True, "duration": video.duration, "pubdate": pubdate,
                     "creator": {"id": cid, "name": name, "face": face},
                     "art": {"url": art, "ratio": "wide"},
                     "play": {"kind": "video", "channel": cid, "index": n}})
    return rows


def _series_rows(relay, account, marks=None) -> list[dict]:
    """marks：统一的进度（detail.Marks）。看到第几集和剧集海报墙、资料页一样：小电视、这台电脑上的都算。"""
    if marks is None:
        from .detail import Marks
        marks = Marks(relay, None, account)
    rows = []
    with account.lock:
        # 收藏夹台（fv）也是 kind=series，但没有剧集资料页：不进「剧集追更」和大图（继续观看里照样有）。
        series = [c for c in account.creators if c.kind == "series" and not is_fav(c.id)]
        for c in series:
            mark = marks.channel(c)
            total, watched, done, upcoming = mark["total"], mark["watched"], mark["finished"], mark["episode"]
            started = mark["started"]
            rows.append({"id": f"sr:{c.id}", "kind": "series", "title": c.name, "source": c.site,
                         "subtitle": (f"看完了 · 共 {total} 集" if done else
                                      f"看到第 {upcoming} 集 · 共 {total} 集" if started else f"共 {total} 集"),
                         "series": {"id": c.id, "episode": upcoming, "total": total, "watched": watched,
                                    "done": done, "fresh": not started, "new": mark.get("new", False),
                                    "position": mark["position"], "device": mark["device"]},
                         "art": {"url": _cover(relay, c.site, c.source, "p"), "ratio": "poster"},
                         "play": {"kind": "episode", "channel": c.id, "episode": upcoming or 1}})
            if not rows[-1]["art"]["url"]:
                _warm(relay, "series", c.site, c.source)
    rows.sort(key=lambda r: (r["series"]["done"], r["series"]["fresh"]))
    return rows[:ROW_MAX]


def _hero(series: list[dict], live: list[dict], creators: list[dict]) -> list[dict]:
    hero = []
    going = next((s for s in series if not s["series"]["fresh"] and not s["series"]["done"]), None) or \
        next((s for s in series if not s["series"]["done"]), None)
    if going is not None:
        n = going["series"]["episode"] or 1
        hero.append(dict(going, kicker="剧集追更", button=f"{'播放' if going['series']['fresh'] else '继续'}第 {n} 集"))
    on_air = next((x for x in live if x.get("on_tv")), None) or next((x for x in live if x.get("live")), None) or \
        (live[0] if live else None)
    if on_air is not None:
        hero.append(dict(on_air, kicker="直播 · 正在播", button="看直播"))
    if creators:
        hero.append(dict(creators[0], kicker="UP 主 · 新视频", button="播放"))
    return hero[:3]


def _library_recent_rows(library, rows: list[dict]) -> list[dict]:
    """确保首页「我的片库」每条带 source_id、folder 与 open（保留 show / item 约定）。"""
    from .library import version_folder
    enriched = []
    for row in rows:
        item_id = (row.get("play") or {}).get("id")
        item = library.item(item_id) if isinstance(item_id, str) else None
        if item is not None:
            episode = item.get("kind") == "episode"
            folder = item["path"].rpartition("/")[0]
            if episode:
                folder = version_folder(item["path"], item.get("show") or "") or folder
            source_id = item.get("source") or ""
            row = dict(row)
            row.setdefault("source_id", source_id)
            row.setdefault("folder", folder)
            open_obj = dict(row.get("open") or {})
            if episode:
                open_obj.setdefault("show", library.show_key(item.get("show") or ""))
            else:
                open_obj.setdefault("item", item["id"])
            open_obj.setdefault("source_id", source_id)
            open_obj.setdefault("folder", folder)
            row["open"] = open_obj
        enriched.append(row)
    return enriched


def remove_continue(relay, caller: Caller, body: dict) -> dict:
    """删除首页「继续观看」里的一条进度记录（pc:...、tv:...、cn:...、bili_history:... 或 yt_history:...）。"""
    if caller.guest:
        return {"ok": False, "error": "访客不能删除记录"}
    cid = body.get("id")
    if not isinstance(cid, str) or not cid:
        return {"ok": False, "error": "请求格式不对"}
    removed = False
    if cid.startswith("pc:"):
        store = getattr(relay, "pc_progress", None)
        if store is not None and caller.user is not None:
            key = cid[3:]
            if store.get(caller.user, key) is not None:
                store.forget(caller.user, key)
                removed = True
    elif cid.startswith("tv:"):
        parts = cid.split(":", 2)
        if len(parts) >= 2:
            ch_id = parts[1]
            try:
                account = relay._account(caller)
            except NotFound:
                account = None
            if account is not None:
                with account.lock:
                    for c in account.creators:
                        if c.id == ch_id and c.positions:
                            c.positions.clear()
                            removed = True
                    if removed:
                        account.save()
    elif cid.startswith("cn:"):
        parts = cid.split(":", 2)
        if len(parts) < 3 or parts[1] not in _CN_SITES or not parts[2]:
            return {"ok": False, "error": "请求格式不对"}
        site, item_id = parts[1], parts[2]
        raw_url = body.get("url") if isinstance(body.get("url"), str) else ""
        url = item_id if item_id.startswith(("http://", "https://")) else (
            raw_url.strip() if raw_url.strip().startswith(("http://", "https://")) else ""
        )
        cnplat = getattr(relay, "cnplat", None)
        if cnplat is not None and url and hasattr(cnplat, "record_watch"):
            try:
                cnplat.record_watch(caller, {"site": site, "url": url, "action": "remove"})
            except Exception:  # noqa: BLE001
                pass
        _dismissed_store(relay).add(caller.user, cid)
        removed = True
    elif cid.startswith(("bili_history:", "yt_history:")):
        parts = cid.split(":", 2)
        if len(parts) < 3 or not parts[1] or not parts[2]:
            return {"ok": False, "error": "请求格式不对"}
        _dismissed_store(relay).add(caller.user, cid)
        removed = True
    else:
        return {"ok": False, "error": "请求格式不对"}
    with relay._home_lock:
        relay._home_cache.pop(caller.key, None)
        stale = [k for k in relay._home_cache if isinstance(k, tuple) and len(k) == 2 and k[0] == caller.key]
        for k in stale:
            relay._home_cache.pop(k, None)
    return {"ok": True, "removed": removed}


def _filter_wished_rows(
    library,
    rows: list[dict],
    *,
    hidden_hashes: set[str] | None,
    kids_enabled: bool,
    kids_tags: set[str] | None,
    user_tags: dict | None,
) -> list[dict]:
    if not rows or (not hidden_hashes and not kids_enabled):
        return rows
    from .vault import is_library_item_hidden
    out: list[dict] = []
    item_fn = getattr(library, "item", None)
    for row in rows:
        if not isinstance(row, dict):
            continue
        have = row.get("have") if isinstance(row.get("have"), dict) else {}
        have_item = str(have.get("item") or "").strip()
        have_show = str(have.get("show") or "").strip()
        title = str(row.get("title") or "").strip()
        if hidden_hashes:
            if is_library_item_hidden(library, hidden_hashes, row):
                continue
            if have_item and is_library_item_hidden(library, hidden_hashes, have_item):
                continue
            if have_show and is_library_item_hidden(library, hidden_hashes, f"show:{have_show}"):
                continue
            if title and is_library_item_hidden(library, hidden_hashes, title):
                continue
        if kids_enabled:
            target = None
            if have_item and callable(item_fn):
                try:
                    target = item_fn(have_item)
                except Exception:  # noqa: BLE001
                    target = None
            elif have_show:
                target = {
                    "id": have_show,
                    "show_id": have_show,
                    "kind": "show",
                    "title": title,
                }
                if have.get("season") is not None:
                    target["season"] = have.get("season")
            else:
                target = row
            if not isinstance(target, dict) or not _continue_item_kids_allowed(
                library, target, kids_tags, user_tags
            ):
                continue
        out.append(row)
    return out


def home(
    relay,
    caller: Caller,
    *,
    hidden_hashes: set[str] | None = None,
    kids_enabled: bool = False,
    kids_tags: set[str] | None = None,
    user_tags: dict | None = None,
    cache_extra=None,
) -> dict:
    cache = relay._home_cache
    cache_key = caller.key if cache_extra is None else (caller.key, cache_extra)
    now = time.monotonic()
    with relay._home_lock:
        hit = cache.get(cache_key)
        if hit is not None and now - hit[0] < HOME_CACHE_S:
            return hit[1]
    dev = relay.target(caller)
    try:
        account = relay._account(caller)
    except NotFound:
        account = None
    live = _live_rows(relay, caller, dev, account)
    answer = {"ok": True, "guest": account is None, "hero": [], "continue": [], "live_now": live,
              "creator_updates": [], "series_updates": [], "library_recent": [], "library_wished": [],
              "library": {"enabled": False}, "epg": bool(getattr(relay, "guide", None) and relay.guide.enabled)}
    if account is not None:
        if caller.user is not None:
            relay.pc_sync(caller.user)
        from .detail import Marks
        marks = Marks(relay, caller, account)
        creators = [] if kids_enabled else _creator_rows(relay, account, marks)
        series = [] if kids_enabled else _series_rows(relay, account, marks)
        eff_kids_tags = (set() if kids_tags is None else set(kids_tags)) if kids_enabled else None
        answer.update(**{
            "continue": _continue_rows(
                relay,
                caller,
                account,
                hidden_hashes=hidden_hashes,
                kids_enabled=kids_enabled,
                kids_tags=eff_kids_tags,
                user_tags=user_tags,
            ) if caller.user is not None or not relay.tenant else [],
            "creator_updates": creators,
            "series_updates": series,
            "hero": _hero(series, live, creators),
        })
        library = getattr(relay, "library", None)
        if library is not None and not caller.guest and caller.user is not None:
            # 我的片库（library.py）：最近加进来的；还没有来源时页面放一个「去添加」。
            from .library import home_rows
            recent_rows = home_rows(
                relay,
                caller,
                hidden_hashes=hidden_hashes,
                kids_tags=eff_kids_tags,
                user_tags=user_tags,
            )
            answer["library_recent"] = _library_recent_rows(library, recent_rows)
            if hidden_hashes or kids_enabled:
                from .vault import is_library_item_hidden
                visible_count = sum(
                    1
                    for it in library.items()
                    if not (hidden_hashes and is_library_item_hidden(library, hidden_hashes, it))
                    and (not kids_enabled or _continue_item_kids_allowed(library, it, eff_kids_tags, user_tags))
                )
            else:
                visible_count = len(library.items())
            answer["library"] = {"enabled": True, "count": visible_count, "admin": caller.role == "admin"}
            # 想看的片子到了（libdouban.py）：豆瓣「想看」里的，片库后来有了，没点开过的。
            from .libdouban import home_rows as wished_rows
            answer["library_wished"] = _filter_wished_rows(
                library,
                wished_rows(relay, caller),
                hidden_hashes=hidden_hashes,
                kids_enabled=kids_enabled,
                kids_tags=eff_kids_tags,
                user_tags=user_tags,
            )
        warm = getattr(relay, "_cover_warm", None)
        if warm is not None and warm.pending():
            # 正在后台补封面：页面过几秒再问一次（console.js 的 loadHome）。
            answer["covers_pending"] = True
    else:
        answer["hero"] = _hero([], live, [])[:1]
    with relay._home_lock:
        cache[cache_key] = (now, answer)
        if len(cache) > 200:
            for key in [k for k, (at, _) in cache.items() if now - at >= HOME_CACHE_S]:
                cache.pop(key, None)
    return answer
