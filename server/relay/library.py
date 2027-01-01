"""我的片库（自建 / 电脑客户端，M7 第一步）：家里自己的视频——网盘（经 OpenList 挂成 WebDAV）和这台电脑上的文件夹。

为什么这样做：主人的视频在百度网盘和夸克里，OpenList（Alist 的分支）把它们挂成 WebDAV（基本认证、PROPFIND、
带 Range 的 GET；GET 常常 302 到一个签了名的 CDN 地址）。所以来源先有两种：WebDAV（地址、用户名、密码）和本机
文件夹（Mac 上的绝对路径）。来源是一小层（LocalFolder、WebDav：list_dir / read_small / 取文件），以后加百度自己
的接口只要再写一种。

- 来源存在数据目录（数据库旁边）的 library.json：WebDAV 的密码也在里面，所以文件是 600、整份换掉写（和
  subscriptions.py 一样）。密码从不回给页面（只说 has_password），日志只写来源的名字，从不写地址。
- 索引在 library-index.json：每个视频一条（id 是来源 id + 路径的短哈希；标题、年份、电影 / 剧集 / 其他、剧名、
  第几季第几集、大小、修改时间、扩展名、能不能在电脑上放、海报的路径、简介）。重新扫描时大小和修改时间都没变的
  条目照旧用（不再读 .nfo）。每个来源至多走 WALK_MAX 个条目、往下 DEPTH_MAX 层；隐藏的文件和文件夹、群晖的
  @eaDir、回收站这些跳过。
- 本地的元数据：.nfo（标题、年份、简介）、视频旁边的海报（poster.jpg、folder.jpg、<名字>-poster.jpg、
  <名字>.jpg）、文件名（电影「名字 (2019)」「名字.2019.1080p…」；剧集 S01E02、EP03、第3集、E03，按剧名或上一层
  文件夹归成一部剧；文件名只有画质标记的用上层文件夹，「苏.里.南」连起来，英文名留着当第二个查法）。
  电影和剧的卡片没海报的用页面自己画的图。剧集每一集自己的封面（librarythumb.py）：旁边的 <名字>-thumb.jpg、
  <名字>.jpg（文件夹的 poster.jpg 是整部剧的，从不当某一集的），没有的没人在看时后台从这一集里截一帧（一集只解
  一帧、避开片头和黑场），存在 library-thumb/。
- 在线资料（libmeta.py）：扫描完了后台慢慢从豆瓣查电影和剧的片名、海报、评分、导演演员、简介（不登录、一次一个
  请求、被拦了歇一个小时），存在 library-meta.json，按剧 / 电影记；本地的 .nfo 片名和海报优先，管理员手动选的、
  「不匹配」的不被自动的盖掉。片库的设置里能关（关了一个请求也不往豆瓣发）。管理员填了 TMDB 的密钥时，豆瓣没把握、
  拦着或连不上的再查 TMDB（libmeta.Tmdb，备用；豆瓣永远先查），资料上标着来源。片库的「豆瓣」页（榜单、详情页的
  短评和推荐、每个人的「想看」）在 libdouban.py（self.boards），「片库里有」按 douban_index 标。
- 网盘上小的 .nfo 扫描时可以取（每个至多 NFO_MAX 字节，一次扫描至多 NFO_PER_SCAN 个）；海报扫描时不取，只记路径，
  页面要时才取一次，存在 library-art/（总共至多 ART_CACHE_MAX 字节，超了删最旧的）。
- 扫描在后台线程里一个一个来（管理员点「扫描」，另外每 EVERY_S 秒自动一次）；为了不和给小电视推流抢，每列一个
  文件夹歇一下（PACE_LOCAL_S、PACE_DAV_S）。状态（在不在扫、走了多少、出错的大白话）给页面看。
- 放文件只认条目 id，从不收路径。本机的文件按 Range 回 206 / 200；网盘的把 Range 带给上游（基本认证），跟着
  302 走（Range 再带一次；换了主机就不带认证），上游的状态、Content-Range、Content-Length 原样回给浏览器。
  都是边读边发（CHUNK），不整个读进内存。
- 在电脑上放（第二步）：每个视频第一次放时探测一次各路流（ffprobe，电脑客户端没有 ffprobe 时用 ffmpeg 打的输入
  信息；PROBE_ARGS、PROBE_TIMEOUT_S），结果存在索引的条目里（media），大小或修改时间变了再探测。每次放按探测的结果
  和页面报的能力（MediaSource / <video> 能不能放 HEVC）定怎么放（plan）：mp4 / m4v / mov、画面浏览器放得了、
  第一路声音是 AAC / MP3 的直接按 Range 放原文件；别的经 watch.py 封装成分片 MP4（第一路真画面——封面图不算——
  能放就只换封装，HEVC 写成 hvc1，放不了才转成 H.264；声音有 AAC 就直接用，没有就把默认的那一路转成 AAC 立体声；
  字幕和附件从不放进去）。MP4 里有 B 帧、却缺了显示顺序（ctts，显示时间全等于解码时间，转封装时丢了）的：直接放
  和只换封装时浏览器会扔掉约四分之一的帧、画面前后抖，所以第一次放时另查一次（with_order），这种的画面一律转码
  （转码时解码器按帧号排好了顺序，出来的时间是对的）。ffmpeg 读的是只给本机的 /api/library/raw/<id>?t=<令牌>（raw）：网盘的地址和密码从不在
  ffmpeg 的命令行上，本机的文件也不用 file: 协议。网盘的文件每次起 ffmpeg 都要再读的「目录」（MP4 的 moov、MKV 的头、
  附件和 Cues）存在 library-cache/（librarycache.py，_serve_cached），只给 raw 用。扫描找到新的（或变了的）网盘片子
  以后，没人在放时后台先把这几段读进缓存、探测一次（预热，warm_step），第一次放也和第二次一样快。正在看的那一集
  另外边看边整个下到本机（整集缓存，libraryfull.py，_serve_full）：跳到下好的地方从本机读，几乎马上就有画面。
- 字幕（第二步）：内嵌的文字字幕（ass、srt、mov_text、webvtt）和视频旁边的字幕文件（<名字>.srt、<名字>.zh.ass…，
  本机和网盘）按需转成 WebVTT（/api/library/subs/<id>/<n>.vtt，只给家里人，缓存在 library-subs/）。图片字幕（PGS、
  DVD）列出来但放不了。网盘上的内嵌字幕不整个再读一遍文件，而是在放的那一路边转边抽（watch_source 的 subs_out）。
- 播到小电视、接着看（第三步）：「播放到」是小电视时条目放进它的投屏位，中转起 ffmpeg 读同一个 raw 地址，缩成
  电视服务要的画面推过去（tv_args、play_tv）；进度和电脑上的记在一起（pc-progress.json 的 lib:<id>），剧集放完一集
  接着放下一集。详见「播到小电视」那一节。
- 谁能看：登录的家里人看到整个片库；访客永远看不到（404）。加 / 删来源、扫描只有管理员（admin.py）。
  云端的中转没有片库（relay.library 为 None）。
- 网盘组件（server/selfhost/openlist.py 装的 OpenList）开着时，中转（clouddrive.py）在这里维护一个「受管」的来源
  （managed = "openlist"）：名字「网盘」，地址 http://127.0.0.1:<端口>/dav，用户名、密码是组件的管理员。页面不能
  删它（只有停用组件才去掉），密码照样从不回给页面，端口换了地址跟着改（条目 id 只跟来源 id 和路径有关，不用重扫）。

只用标准库。
"""

from __future__ import annotations

import base64
import binascii
import email.utils
import hashlib
import json
import os
import re
import math
import secrets
import select
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from .librarycache import IndexCache
from . import libraryfull
from .libraryfull import FullCache
from .librarypre import PreRead
from .librarythumb import Thumbs
from . import libdouban, libmeta, libversions
from .kids import kids_allows_item
from .vault import is_library_item_hidden
from .table import CAST_ID

SOURCES_MAX = 12
NAME_MAX = 40
URL_MAX = 500
# 每个来源至多走这么多个条目（文件和文件夹都算）、往下这么多层。
WALK_MAX = 20000
DEPTH_MAX = 8
# 子文件夹列不出来的，跳过；太多了（网盘多半出了事）就当这次扫描失败。
SKIPPED_DIRS_MAX = 20
# .nfo：每个至多这么大，一次扫描至多从网盘取这么多个（本机的不限个数）。
NFO_MAX = 64 * 1024
NFO_PER_SCAN = 300
# 海报：每张至多这么大；网盘的取下来存在 library-art/，总共至多这么大。
ART_MAX = 8 * 1024 * 1024
ART_CACHE_MAX = 200 * 1024 * 1024
# 取海报失败了，这么久以内不再去网盘取同一张。
ART_RETRY_S = 600.0
# 定时扫描：成功的隔 EVERY_S（网盘的隔 DAV_EVERY_S：在手机上存进网盘的片子一小时内就出现），失败的隔 RETRY_S
# 再试；每 TICK_S 看一眼；启动后先等 START_DELAY_S。打开片库页时，上次扫描已经过了 OPEN_FRESH_S 的来源也扫一遍。
EVERY_S = 12 * 3600.0
DAV_EVERY_S = 3600.0
OPEN_FRESH_S = 600.0
RETRY_S = 3600.0
TICK_S = 600.0
START_DELAY_S = 300.0
# 低优先级：每列一个文件夹歇一下（网盘那边一次 PROPFIND 就是一次网络请求，歇久一点）。
PACE_LOCAL_S = 0.005
PACE_DAV_S = 0.3
TIMEOUT_S = 20
# 一个 PROPFIND 的回答至多这么大（一个文件夹几千个文件也够）。
LISTING_MAX = 16 * 1024 * 1024
MAX_REDIRECTS = 5
CHUNK = 256 * 1024
# 同时至多放这么多个文件（浏览器跳转时会多开几个请求）。
FILES_AT_ONCE = 12
# 页面一次至多给这么多个条目（几百部片子远远够）。
VIEW_MAX = 6000
PLOT_MAX = 600
TITLE_MAX = 120
RECENT_MAX = 12
# 一次手动归集至多这么多个视频（一部剧的各集）。
ASSIGN_MAX = 2000
# 在线资料（libmeta.py，豆瓣）：后台每查完一部歇 META_GAP_S（一分钟三部左右）；没事做时每 META_TICK_S 看一眼，
# 扫描完了马上看；启动后先等 META_START_S。查不成（连不上）的这么久以内不再查同一部。
META_GAP_S = 20.0
META_TICK_S = 600.0
META_START_S = 60.0
META_FAIL_S = 3600.0
# 预热（warm_step）：扫描找到新的网盘片子以后，后台一个一个（新的先）把索引区读进缓存（librarycache 的 tee）、
# 探测一次。每轮至多从网盘读 WARM_BUDGET 字节、每个文件只读索引区；读的时候至多 WARM_RATE 字节 / 秒。有人在看、
# 在放（片库的文件正在给出去、WARM_QUIET_S 秒内给过）、在扫描时不做，做到一半有人开始放就停下（下一轮接着读）。
# 网盘出错了停下、歇 WARM_BACKOFF_S（接连出错翻倍，至多 WARM_BACKOFF_MAX_S）；同一个文件失败 WARM_TRIES 次不再预热。
# 缓存里 WARM_KEEP_S 内用过的从不为了预热挤掉（不够地方就不预热）。中转启动时 WARM_NEW_S 内加进来、还没探测过的
# 也算新的。启动后先等 WARM_START_S，之后每 WARM_TICK_S 看一眼（扫描完了马上看）。
WARM_BUDGET = 300 * 1024 * 1024
WARM_RATE = 4 * 1024 * 1024
WARM_QUIET_S = 120.0
WARM_BACKOFF_S = 600.0
WARM_BACKOFF_MAX_S = 6 * 3600.0
WARM_TRIES = 2
WARM_KEEP_S = 14 * 86400.0
WARM_NEW_S = 3 * 86400.0
WARM_START_S = 120.0
WARM_TICK_S = 180.0
# 资料的键：剧 s + 剧名的哈希（有好几季的剧每季另有一条：s…-<季>），电影和其他视频 m + 条目 id。
_META_KEY = re.compile(r"^(?:s[0-9a-f]{12}(?:-\d{1,2})?|m[0-9a-f]{16})$")
_POSTER_FILE = re.compile(r"^(?:douban-\d{1,12}|tmdb-(?:tv|movie)-\d{1,10})\.(?:jpg|png|webp)$")
# 网盘组件（OpenList）的来源：clouddrive.py 维护，页面不能删。
MANAGED = "openlist"
MANAGED_NAME = "网盘"
MANAGED_NOTE = "停用网盘组件才会去掉这个来源"

# 浏览器能直接放的容器（第一步只放这些）；别的格式第二步起经 watch.py 封装或转码后放（plan）。
PLAYABLE = {".mp4": "video/mp4", ".m4v": "video/mp4", ".mov": "video/quicktime"}
OTHER_VIDEO = {".mkv": "video/x-matroska", ".ts": "video/mp2t", ".m2ts": "video/mp2t", ".mts": "video/mp2t",
               ".avi": "video/x-msvideo", ".wmv": "video/x-ms-wmv", ".flv": "video/x-flv", ".webm": "video/webm",
               ".rmvb": "application/vnd.rn-realmedia-vbr", ".rm": "application/vnd.rn-realmedia",
               ".mpg": "video/mpeg", ".mpeg": "video/mpeg", ".vob": "video/mpeg", ".3gp": "video/3gpp",
               ".f4v": "video/mp4", ".hevc": "video/mp4"}
VIDEO_TYPES = {**PLAYABLE, **OTHER_VIDEO}
IMAGE_TYPES = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".webp": "image/webp"}
# 跳过的文件夹和文件（不分大小写）；另外以「.」开头的都跳过（隐藏的、macOS 的 ._ 文件）。
SKIP_NAMES = {"@eadir", "#recycle", "@recycle", "$recycle.bin", "recycler", "system volume information",
              "lost+found", ".ds_store", "thumbs.db", "desktop.ini", ".trash", ".trashes", "@tmp"}
# 片花、样片不算。
_EXTRA = re.compile(r"(?i)(?:^|[ ._-])(sample|trailer|预告|花絮)$")

_ID = re.compile(r"^[0-9a-f]{16}$")
_SOURCE_ID = re.compile(r"^[0-9a-f]{8}$")
_RANGE = re.compile(r"^bytes=(\d{0,15})-(\d{0,15})$")
_CONTENT_RANGE = re.compile(r"^bytes (\d{1,15})-(\d{1,15})/(\d{1,15})$")
_LOCK = threading.RLock()
DAV = "{DAV:}"
PROPFIND_BODY = (b'<?xml version="1.0" encoding="utf-8"?><d:propfind xmlns:d="DAV:"><d:prop>'
                 b"<d:resourcetype/><d:getcontentlength/><d:getlastmodified/></d:prop></d:propfind>")
UA = "RooTV-Library/1"


class LibraryError(Exception):
    """给人看的原因（大白话，不带地址）。"""


def item_id(source: str, rel: str) -> str:
    return hashlib.sha1(f"{source}\0{rel}".encode("utf-8")).hexdigest()[:16]


def _skip(name: str) -> bool:
    return not name or name.startswith(".") or name.casefold() in SKIP_NAMES


def _ext(name: str) -> str:
    return os.path.splitext(name)[1].casefold()


# ---------------------------------------------------------------- 文件名

_CN_DIGITS = {"零": 0, "〇": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}


def _cn_digits(n: int) -> str:
    """1..99 → 「一」「十二」「二十三」（豆瓣的「第三季」）。"""
    digits = "零一二三四五六七八九"
    if n < 10:
        return digits[n]
    tens, ones = divmod(n, 10)
    return ("" if tens == 1 else digits[tens]) + "十" + (digits[ones] if ones else "")


def cn_number(text: str) -> int | None:
    """「12」「十二」「二十三」「一百零五」→ 数字；认不出 None。"""
    text = text.strip()
    if text.isdigit():
        return int(text)
    if not text or any(c not in _CN_DIGITS and c not in "十百" for c in text):
        return None
    total, digit = 0, None
    for c in text:
        if c == "百":
            total += (digit if digit is not None else 1) * 100
            digit = None
        elif c == "十":
            total += (digit if digit is not None else 1) * 10
            digit = None
        else:
            digit = _CN_DIGITS[c]
    return total + (digit or 0)


# 剧集：S01E02、第3集 / 第十二话、EP03 / E03、Episode 3。
_SXXEYY = re.compile(r"(?i)(?<![a-z0-9])s(\d{1,2})[ ._-]?e(\d{1,4})(?!\d)")
_DI_JI = re.compile(r"第\s*([0-9零〇一二两三四五六七八九十百]{1,6})\s*[集话話期]")
# E 后面至多三位数：「WALL-E 2008」的年份不算集数。
_EPISODE = re.compile(r"(?i)(?<![a-z0-9])(?:episode|ep|e)[ ._-]?(\d{1,3})(?!\d)")
# 文件名开头的集数：「01.4K.mp4」「02 1080p.mkv」，后面只能跟着画质标记（「21 Grams.mkv」「300.2006.mkv」是电影）。
_LEAD_NUMBER = re.compile(r"^(\d{1,3})(?=[ ._-]|$)")
# 整部剧的文件夹：「24集已完结」「全36集」「更新至12集」。这样的文件夹里文件名开头的数字就是集数。
_SERIES_DIR = re.compile(r"\d{1,4}\s*集|全集|完结|更新至|连载中")
# 片名中间写着的季：「绝命毒师S02」「Show Season 2」「某剧 第二季」「某剧 第1-3季」。
_SEASON_WORD = re.compile(rf"(?i)全?\s*第?\s*[0-9零〇一二两三四五六七八九十]{{1,3}}\s*[-–—~至]\s*[0-9零〇一二两三四五六七八九十]{{1,3}}\s*季|"
                          r"(?:(?<=[\u3400-\u9fff])|(?<![0-9a-z]))s\d{1,2}\s*[-–—~]\s*s?\d{1,2}(?![0-9a-z])|"
                          r"(?:(?<=[\u3400-\u9fff])|(?<![0-9a-z]))(?:s\d{1,2}|season[ ._-]?\d{1,2})(?![0-9a-z])|"
                          r"第\s*[0-9零〇一二两三四五六七八九十]{1,4}\s*季")
# 季的文件夹：Season 2、S02、第二季；以及以季开头的子文件夹（「第3季（死灭回游 前篇）」）。
_SEASON_DIR = re.compile(r"(?i)^(?:season|s)[ ._-]?(\d{1,2})$")
_SEASON_LEAD = re.compile(r"^(?:第\s*[0-9零〇一二两三四五六七八九十]{1,4}\s*季|(?:season|s)[ ._-]?\d{1,2})(?:$|[\s._\-（(\[【：:])", re.I)
_DI_JI_SEASON = re.compile(r"第\s*([0-9零〇一二两三四五六七八九十]{1,4})\s*季")
# 电影的年份：「名字 (2019)」「名字.2019.1080p」；前后不能挨着字母数字（1080p、x2019 不算）。
_YEAR = re.compile(r"(?i)(?<![0-9a-z])[(\[（【]?((?:19|20)\d{2})[)\]）】]?(?![0-9a-z])")
# 没有年份时，标题到第一个这类标记为止（分辨率、片源、编码、声音、HDR、发布的网站，还有中文的「高码版」「内封」
# 「字幕」「收藏版」「片源」这些）。中文的前后不看挨着什么（「NF高码版」「内封精修官译简中字幕」）。
_SUB_AUDIO_NOISE = (
    r"简繁内封|简繁内嵌|简繁中字|繁简中字|简繁字幕|简中内封|繁中内封|"
    r"中英双字|中英字幕|双语中字|双语字幕|中文字幕|特效字幕|官译中字|内封中字|内嵌中字|"
    r"日语官中|日语音中|日语中字|英语中字|韩语中字|国语中字|国粤双语|国英双语|国粤中字|"
    r"英文字幕|日文字幕|韩文字幕|无字幕|"
    r"高码率|高码版|高码|未删减|无删减|杜比视界|全景声|高帧率|60帧|"
    r"内封|内嵌|外挂|精修|官译|简中|繁中|简繁|官中|中字|双字|中英|"
    r"国粤|国英|双语|国语|粤语|潮汕话|音频|中配|台配|杜比"
)
_NOISE_TAIL = re.compile(rf"(?<=\S)(?:\s+(?:{_SUB_AUDIO_NOISE}))+\s*$")
_JUNK = re.compile(rf"(?i)(?<![0-9a-z])((?:hd|bd|web|uhd)?(?:tc|ts|cam)?(?:2160p|1080[pi]|720p|480p)|4k|8k|uhd|fhd|hq|blu-?ray|bd|bdrip|brrip|bdremux|remux|"
                   rf"web-?dl|webrip|hdtv|dvdrip|x26[45]|h\.?\s*26[45]|hevc|avc|aac|e?ac3|ddp?(?:\d(?:\.\d)?)?|"
                   rf"dd\+|dts(?:-?hd)?|truehd|atmos|flac|hdr(?:10\+?)?|sdr|dovi|dv|10bit|8bit|24fps|25fps|30fps|50fps|60fps|120fps|fixed|nf|amzn|"
                   rf"dsnp|hmax|atvp|itunes)(?![0-9a-z])|"
                   rf"({_SUB_AUDIO_NOISE}|字幕|收藏版|片源|蓝光|原盘|完整版|修复版|加长版|导演剪辑版|重制版|特效|"
                   rf"臻彩(?:max)?|高清|超清|台版|港版|韩版|日版|美版)")
# 粘连在一起的拼音/英文片名+年份(+可选分段号)，如「GEIAMEDEQINGSHU2026-1」「MovieName2024_2」。
_CONCAT_YEAR = re.compile(r"^([A-Za-z]{4,})((?:19|20)\d{2})(?:[-_]\d{1,2})?(?=$|[\s.\-_(\[（【])")
_CONCAT_YEAR_MAX = 2030
# 连续拼在一起、没有分隔符的画质标记（「4KHQHDR60FPS」）。
_JUNK_COMPOUND = re.compile(
    r"(?i)(?<![0-9a-z])(?:[248]k|2160p|1080[pi]|720p|480p|hq|uhd|fhd|hdr\d*\+?|sdr|dv|dovi|"
    r"web-?dl|webrip|blu-?ray|remux|h\.?26[45]|x26[45]|hevc|avc|10bit|8bit|\d{2,3}fps){2,}(?![0-9a-z])"
)
# 一段名字里的这些也算「只有标记」：声道（5.1）、单个数字、发布组前的横线、字幕 / 声音的语言（「English.CHS-ENG」）。
# 语言不放进 _JUNK：片名里也有（「The.English.Patient」），_JUNK 会在那儿截断片名。
_JUNK_REST = re.compile(r"(?i)(?<![0-9a-z])(?:\d(?:\.\d)?|ma|x|h|english|chinese|mandarin|cantonese|chs|cht|eng|"
                        r"chi|sub|subs|dub)(?![0-9a-z])")
_CJK = "\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff"
# 「苏.里.南」「苏 里 南」：一个一个隔开的汉字连起来。
_SPACED_CJK = re.compile(rf"(?<![{_CJK}])[{_CJK}](?:[ ._·・][{_CJK}])+(?![{_CJK}])")
# 「10J间G敢S死D队2026」：汉字中间夹着单个字母（防搜索的写法）；夹了两处以上才去掉挨着汉字的字母。
_INTERLEAVED = re.compile(rf"[{_CJK}][A-Za-z][{_CJK}]")
_BESIDE_CJK = re.compile(rf"[A-Za-z](?=[{_CJK}])|(?<=[{_CJK}])[A-Za-z]")
# 这些文件夹不是片名（分类、网盘的分享文件夹、下载文件夹）：找片名时跳过。
GENERIC_DIRS = {"来自：分享", "来自:分享", "我的资源", "资源", "分享", "电影", "电视剧", "剧集", "美剧", "韩剧", "日剧",
                "国产剧", "动画", "动漫", "纪录片", "综艺", "视频", "下载", "我的视频", "影视", "夸克", "百度网盘", "网盘",
                "movies", "movie", "films", "film", "tv", "tv shows", "shows", "series", "videos", "video",
                "downloads", "download", "media", "quark", "baidu"}
# 解析文件名的写法改了就加一：索引里旧的条目重新解析（探测的结果照旧留着）。
PARSE_VERSION = 12
# 只有「缩写-集号」的文件名（「MTJBYDD-01.mp4」：夸克上只转存了视频、没带外层写着剧名的文件夹）：字母缩写加一到三位数，
# 后面至多跟着画质标记。同一个文件夹里同一个缩写、数字各不相同的三个以上才当一部剧的各集，剧名先用缩写、标「待识别」
# （pending），不往豆瓣查，等管理员指定是哪部剧（Library.assign）。相机、手机自己起的名字（IMG_001）不算。
_PREFIX_EPISODE = re.compile(r"^([A-Za-z]{2,12})[ ._-]?(\d{1,3})$")
_CAMERA_PREFIXES = {"img", "vid", "mvi", "dsc", "dji", "gopr", "gp", "mov", "pxl", "clip", "rec", "cam", "video",
                    "screen", "screenshot", "screenrecording", "capture", "part", "cd", "disc", "track", "p10"}
PREFIX_EPISODES_MIN = 3
# 文件名开头或结尾的字幕组 / 画质标签：[字幕组]、【xxx】、以及末尾的 (更新至24集)/(全40集)。
_TAG = re.compile(r"^\s*(?:\[[^\]]*\]|【[^】]*】)\s*")
_TAG_END = re.compile(r"\s*(?:\[[^\]]*\]|【[^】]*】)\s*$")
_SERIES_TRAIL = re.compile(r"\s*[（(\[【](?:全系列|全集|已?完结|连载中|更新至[^）)\]】]*|全?\d{1,4}集[^）)\]】]*)[）)\]】]\s*$")
_BRACKET_EP = re.compile(r"(?:\[(\d{1,3})\]|【(\d{1,3})】)")
_DASH_EP = re.compile(r"(?<=\S)\s*[-–—]\s*(\d{1,3})(?=$|[\s.\-_\[【(])")
_CODEC_NUMS = {264, 265, 480, 720}


_REGION_NOISE = re.compile(r"(?<=\S)\s+(?:韩剧|日剧|美剧|英剧|国剧|国产剧|港剧|台剧|泰剧|短剧)(?=$|\s|[【\[（(])")
_RADICAL_PAREN = re.compile(r"[（(]([^）)]{2,3})[）)]")
_RADICAL_MAP = {
    "亻匕": "化", "木几": "机", "火暴": "爆", "扌丁": "打",
    "讠舌": "话", "氵查": "渣", "女干": "奸", "尸比": "屁",
    "口少": "吵", "亻尔": "你", "亻也": "他", "讠兑": "说",
}
_FOUR_CJK_SPACED = re.compile(rf"(?<![{_CJK}])([{_CJK}]{{2}})\s+([{_CJK}]{{2}})(?![{_CJK}])")
_FOUR_CJK_SKIP = {
    "韩剧", "日剧", "美剧", "英剧", "国剧", "港剧", "台剧", "泰剧", "短剧",
    "动漫", "动画", "电影", "剧集", "合集", "全集", "前传", "番外", "特别",
    "上集", "下集", "剧场", "完整", "高清", "超清", "蓝光", "高码", "中字",
    "国语", "粤语", "双语", "字幕",
}
_SIZE_NOTE = re.compile(r"(?i)^\d+(?:\.\d+)?\s*[GMKT]B?$")
_SEASON_EP_RANGE = re.compile(r"^(?:全|共)?\d{1,3}(?:[-~至]\d{1,3})?[季集]$")
_SHORT_ASCII_TAG = re.compile(r"^[A-Za-z0-9]{1,2}$")
_TRAIL_UPLOADER_TAG = re.compile(r"\s*[（(]([A-Za-z]{1,4})[)）]\s*$")
_KEEP_ASCII_TAGS = {"us", "uk", "tv", "ova", "oad", "sp", "hd", "3d"}
_BRACKET_ALIAS = re.compile(r"^(.+?)\s*[【\[]([^】\]]+)[】\]]?\s*$")


def _is_non_title_tag(seg: str) -> bool:
    """判断方括号里的内容是不是季数/集数/体积/单字母标号/画质标记。"""
    s = seg.strip()
    if not s or junk_only(s):
        return True
    if _SIZE_NOTE.match(s) or _SEASON_EP_RANGE.match(s) or _SHORT_ASCII_TAG.match(s):
        return True
    if _SEASON_WORD.fullmatch(s):
        return True
    if _SERIES_DIR.search(s):
        stripped = _SERIES_DIR.sub("", s)
        if not stripped.strip(" 全共第-–—~至季集"):
            return True
    return False


def _unwrap_bracket_title(text: str) -> str:
    """如果剥掉全部开头方括号后只剩空或画质标记，取第一个像片名的方括号内容（如「[良医][全1-7季]...」）。"""
    for m in re.finditer(r"\[([^\]]+)\]|【([^】]+)】", text):
        seg = (m.group(1) or m.group(2) or "").strip()
        if not _is_non_title_tag(seg):
            return clean_title(seg)
    return ""


def _split_bracket_alias(text: str) -> tuple[str, str]:
    """拆开「信号2 韩剧【第二个信号」这类带（可未闭合）方括号别名的标题。"""
    match = _BRACKET_ALIAS.match(text.strip())
    if not match:
        return text, ""
    main, alias = match.group(1).strip(), match.group(2).strip()
    if not main or junk_only(main) or _is_non_title_tag(alias):
        return text, ""
    return clean_title(main), clean_title(alias)


def clean_title(text: str) -> str:
    """点、下划线换成空格，去掉头尾的字幕组标签、集数说明括号、两头的横线和括号，压掉多余的空格。"""
    text = text.replace("_", " ")
    if " " not in text.strip() and text.count(".") >= 1:
        text = text.replace(".", " ")
    else:
        text = re.sub(r"\.(?=\S)", " ", text)
    while True:
        trimmed = _TAG.sub("", text)
        if trimmed == text:
            break
        text = trimmed
    while True:
        trimmed = _SERIES_TRAIL.sub("", text)
        if trimmed == text:
            trimmed = _TAG_END.sub("", text)
        if trimmed == text:
            break
        text = trimmed
    text = re.sub(r"[\[(（【]\s*[\])）】]", "", text)
    # 网盘里重复转存出来的副本编号：「神探之痕迹(2)」「什么意思夫妇(2)(1)」。
    text = re.sub(r"(?:\s*[(（]\d{1,2}[)）])+\s*$", "", text)
    # 中文片名末尾的短字母上传者标记（「生化危机：爆发（Ye）」），保留 (US)/(UK)/(TV) 等常见后缀。
    if _has_cjk(text):
        m_tag = _TRAIL_UPLOADER_TAG.search(text)
        if m_tag and m_tag.group(1).casefold() not in _KEEP_ASCII_TAGS:
            text = text[:m_tag.start()]
    # 去掉单独出现的地区剧集标签（「信号2 韩剧」→「信号2」）。
    text = _REGION_NOISE.sub("", text)
    # 去掉末尾独立的字幕/音轨/码率噪声（「咒S回战0 日语官中」→「咒S回战0」）。
    text = _NOISE_TAIL.sub("", text)
    text = " ".join(text.split()).strip(" -–—·._[(（【")
    return text[:TITLE_MAX]


_CENSORED_CJK_LETTER = re.compile(rf"(?<=[{_CJK}])[A-Za-z](?=[{_CJK}])")


def _censored_cjk_variants(title: str) -> list[str]:
    """CJK 汉字之间夹着单个防屏蔽字母（如「咒S回战0」「死W笔记」「鬼M之刃」「进J的巨人」）时，
    生成兜底搜索词：去掉字母（「咒回战0」）和换成空格（「咒 回战0」）。
    不会改动 X战警 / Doctor-X / S级 / A计划 / 3D肉蒲团 这类正常混写标题。"""
    text = " ".join(str(title or "").split())
    if not text or not _CENSORED_CJK_LETTER.search(text):
        return []
    removed = " ".join(_CENSORED_CJK_LETTER.sub("", text).split())
    spaced = " ".join(_CENSORED_CJK_LETTER.sub(" ", text).split())
    variants = []
    for cand in (removed, spaced):
        if cand and cand != text and cand not in variants:
            variants.append(cand)
    return variants


def _has_cjk(text: str) -> bool:
    return re.search(f"[{_CJK}]", text or "") is not None


def _cjk_count(text: str) -> int:
    return len(re.findall(f"[{_CJK}]", text or ""))


def unmask(name: str) -> str:
    """「苏.里.南」→「苏里南」；「10J间G敢S死D队2026」→「10间敢死队2026」；「生（亻匕）危（木几）」→「生化危机」；
    「蒸蒸 日上」→「蒸蒸日上」。别的不动。"""
    name = _RADICAL_PAREN.sub(lambda m: _RADICAL_MAP.get(m.group(1), m.group(0)), name)
    name = _SPACED_CJK.sub(lambda m: re.sub(r"[ ._·・]", "", m.group(0)), name)

    def _join_four(m: re.Match) -> str:
        a, b = m.group(1), m.group(2)
        if a.startswith("第") or b.startswith("第") or a in _FOUR_CJK_SKIP or b in _FOUR_CJK_SKIP:
            return m.group(0)
        if a[0] != a[1] and b[0] != b[1]:
            return m.group(0)
        return a + b

    name = _FOUR_CJK_SPACED.sub(_join_four, name)
    if len(_INTERLEAVED.findall(name)) >= 2:
        name = _BESIDE_CJK.sub("", name)
    return name


def junk_only(text: str) -> bool:
    """名字里只有画质、编码、声音这些标记（「4K HQ SDR 高码率 DDP DTS」），没有片名。"""
    rest = _JUNK_COMPOUND.sub(" ", text)
    rest = _JUNK.sub(" ", rest)
    rest = _YEAR.sub(" ", rest)
    rest = _JUNK_REST.sub(" ", rest)
    return not re.sub(r"[\s._\-–—+&\[\]()（）【】]", "", rest)


def _title_folder(folder: str) -> bool:
    """这个文件夹的名字像片名：不是季的文件夹、不是分类 / 下载这类、不是只有标记。"""
    if not folder or _season_of(folder) is not None:
        return False
    if " ".join(folder.casefold().split()) in GENERIC_DIRS:
        return False
    title = _movie_title(folder)[0]
    return bool(title) and not junk_only(title)


def _parse_title_and_alt(stem: str) -> tuple[str, int | None, str]:
    """(标题, 年份, 括号别名)：年份前面的就是标题；没有年份时到第一个画质标记为止。"""
    def strip_lead_tags(text: str) -> str:
        cur = text
        while True:
            trimmed = _TAG.sub("", cur)
            if trimmed == cur:
                break
            cur = trimmed
        if not cur.strip(" -–—·._[(（【") or junk_only(cur):
            unwrapped = _unwrap_bracket_title(text)
            if unwrapped:
                return unwrapped
        return cur

    for match in _YEAR.finditer(stem):
        # 年份前面也可能夹着画质标记（「铁拳教育 4K高清完整版.育（2026）」）：到第一个标记为止。
        head = strip_lead_tags(stem[:match.start()])
        junk = _JUNK.search(head)
        raw = head[:junk.start()] if junk and junk.start() > 0 else head
        main, alias = _split_bracket_alias(raw)
        title = clean_title(main)
        if title:
            return title, int(match.group(1)), alias
    body = strip_lead_tags(stem)
    concat = _CONCAT_YEAR.match(body)
    if concat is not None:
        prefix, year_str = concat.group(1), concat.group(2)
        year_num = int(year_str)
        if year_num <= _CONCAT_YEAR_MAX and prefix.casefold() not in _CAMERA_PREFIXES:
            title = clean_title(prefix)
            if title:
                return title, year_num, ""
    junk = _JUNK.search(body)
    raw = body[:junk.start()] if junk and junk.start() > 0 else body
    main, alias = _split_bracket_alias(raw)
    title = clean_title(main)
    return title or clean_title(stem) or stem[:TITLE_MAX], None, alias


def _movie_title(stem: str) -> tuple[str, int | None]:
    """(标题, 年份)：年份前面的就是标题；没有年份时到第一个画质标记为止。"""
    title, year, _ = _parse_title_and_alt(stem)
    return title, year


# 只说是哪个版本、不是片名的文件夹（括号里的「1-7季」「2016」不看）：「电视剧版」「剧集版」「TV版」「全系列」。
_VERSION_DIRS = {"电视剧版", "电视剧", "剧集版", "剧集", "剧版", "tv版", "tv", "正片", "全系列", "全集", "series"}
_BRACKETS = re.compile(r"[（(\[【][^）)\]】]*[）)\]】]")
# 剧名末尾说「全系列」「1-7季」「全36集」的括号。
_SERIES_NOTE = re.compile(r"\s*[（(\[【](?:全系列|全集|[^）)\]】]*季|全?\d{1,4}集[^）)\]】]*)[）)\]】]\s*$")


_KANA = re.compile(r"[\u3040-\u30ff]")


def _squash(text: str) -> str:
    """比片名用：不分大小写，只留字母、数字和汉字。"""
    return "".join(c for c in text.casefold() if c.isalnum())


def _split_scripts(title: str) -> tuple[str, str]:
    """片名里中文名后面跟着日文名（「X医生：外科医生大门未知子 特别篇 ドクターX ～外科医・大門未知子～ スペシャル」），
    或者英文名和中文名并排（「Street Fighter 街头霸王」「登峰传奇：丹增诺盖 Tenzing」）：(中文名, 另一个)。
    豆瓣按中文名找，另一个留着第二个查。分不开时 (原样, "")。"""
    words = title.split()
    kana = next((n for n, w in enumerate(words) if _KANA.search(w)), None)
    if kana is not None and kana > 0 and _has_cjk(" ".join(words[:kana])):
        return " ".join(words[:kana]), " ".join(words[kana:])
    if kana is not None:
        return title, ""
    cjk = [_has_cjk(w) for w in words]
    latin = [bool(re.fullmatch(r"[A-Za-z][A-Za-z0-9'’:,.&!?-]*", w)) for w in words]
    for cut in range(1, len(words)):
        head, tail = words[:cut], words[cut:]
        if all(latin[:cut]) and all(cjk[cut:]):
            return " ".join(tail), " ".join(head)
        if all(cjk[:cut]) and all(latin[cut:]):
            return " ".join(head), " ".join(tail)
    return title, ""


def _version_dir(folder: str) -> bool:
    return "".join(_BRACKETS.sub("", folder).casefold().split()) in _VERSION_DIRS


def _split_names(title: str) -> tuple[str, str]:
    """剧名去掉末尾的「（全系列）」这类；「中文名／English」拆成 (中文名, 另一个)。"""
    title = _SERIES_NOTE.sub("", title).strip() or title
    parts = [part.strip() for part in re.split(r"\s*[／/｜|]\s*", title) if part.strip()]
    if len(parts) == 2 and _has_cjk(parts[0]) != _has_cjk(parts[1]):
        first, other = (parts[0], parts[1]) if _has_cjk(parts[0]) else (parts[1], parts[0])
        return first, other
    return title, ""


def _season_of(folder: str) -> int | None:
    match = _SEASON_DIR.match(folder.strip())
    if match:
        return int(match.group(1))
    match = _DI_JI_SEASON.search(folder)
    return cn_number(match.group(1)) if match else None


def _show_words(text: str) -> str:
    return re.sub(r"[\W_]+", "", (text or "").casefold())


def version_folder(path: str, show: str = "") -> str:
    """剧集的「版本文件夹」（libversions.py）：视频所在的文件夹，去掉末尾的季文件夹（「Season 2」「S02」「第二季」，
    或者去掉季以后只剩剧名的「某剧 第二季」），这样一个版本可以跨好几季。别的文件夹名（「4K」「某剧 第二季 4K」）不去。"""
    parts = [p for p in path.split("/")[:-1] if p]
    while parts and _season_of(parts[-1]) is not None:
        rest = _show_words(_SEASON_WORD.sub(" ", parts[-1]))
        if rest and rest != _show_words(show):
            break
        parts.pop()
    return "/".join(parts)


def parse_name(rel: str) -> dict:
    """从路径（相对来源的根，用 / 分隔）猜：{kind: movie | episode | video, title, year, show, season, episode, alt}。
    文件名只有标记（「4K HQ SDR 高码率 DDP DTS.mp4」）时用最近的像片名的上层文件夹；剧集的文件名里只有英文名
    （「Narco-Saints.S01E01…」）、上层文件夹是带年份的中文名（「苏.里.南 (2022) 4K…」）时剧名用中文的，英文名留在
    alt（查豆瓣时第二个查）。剧集的 year 是剧的年份（文件夹或文件名里的）。"""
    parts = [unmask(p) for p in rel.split("/") if p]
    name = parts[-1] if parts else rel
    stem = os.path.splitext(name)[0]
    parent = parts[-2] if len(parts) >= 2 else ""
    grand = parts[-3] if len(parts) >= 3 else ""
    found = {"kind": "video", "title": "", "year": None, "show": "", "season": None, "episode": None, "alt": ""}
    episode = season = None
    cut = -1
    rest_raw = ""
    series_hint = bool(_SERIES_DIR.search(parent) or _season_of(parent) is not None)
    for pattern in (_SXXEYY, _DI_JI, _EPISODE):
        match = pattern.search(stem)
        if match is None:
            continue
        if pattern is _SXXEYY:
            season, episode = int(match.group(1)), int(match.group(2))
        else:
            episode = cn_number(match.group(1))
        if episode is not None:
            cut = match.start()
            rest_raw = stem[match.end():]
            break
    if episode is None:
        for match in _BRACKET_EP.finditer(stem):
            num_text = match.group(1) or match.group(2)
            num = int(num_text)
            if not series_hint and num in _CODEC_NUMS and len(num_text) == 3 and not num_text.startswith("0"):
                continue
            after = stem[match.end():]
            if match.start() > 0 or series_hint or not after.strip(" ._-") or (junk_only(after) and not _YEAR.search(after)):
                episode, cut, rest_raw = num, match.start(), after
                break
    if episode is None and series_hint:
        match = _DASH_EP.search(stem)
        if match is not None:
            num = int(match.group(1))
            if not (1900 <= num <= 2099):
                episode, cut, rest_raw = num, match.start(), stem[match.end():]
    lead = _LEAD_NUMBER.match(stem.strip()) if episode is None else None
    if lead:
        rest = stem.strip()[lead.end():]
        # 「01.mp4」「01.4K.mp4」这样只有集数（和画质标记）的放在剧的文件夹里；整部剧的文件夹里后面还可以跟集名。
        if not rest.strip(" ._-") or (junk_only(rest) and not _YEAR.search(rest)) or series_hint:
            episode, cut, rest_raw = int(lead.group(1)), 0, rest
    if episode is not None:
        show, year = _movie_title(stem[:cut]) if cut > 0 else ("", None)
        show = re.sub(r"(?i)[ ._-]*(?:s\d{1,2}|第[0-9一二三四五六七八九十]+季)$", "", show).strip(" -._")
        if junk_only(show):
            show = ""
        # 剧名：文件名里有就用；没有就用文件夹（季的文件夹再往上一层）。
        folder_season = _season_of(parent) if parent else None
        # 季的文件夹名字里也写着剧名（「某剧 第二季」）就用它；只有季（「Season 2」）或以季开头（「第3季（死灭回游 前篇）」）用再上一层。
        named = "" if (folder_season is not None and _SEASON_LEAD.match(parent.strip())) else (
            clean_title(_SEASON_WORD.sub(" ", parent)) if folder_season is not None else ""
        )
        if named and _title_folder(named):
            folder = named
        else:
            up = 3 if folder_season is not None and grand else 2
            folder = parts[-up] if len(parts) >= up else ""
            # 「电视剧版（1-7季）」「全系列」这类只说是哪个版本的文件夹：剧名在再上一层。
            while folder and _version_dir(folder) and len(parts) > up:
                up += 1
                folder = parts[-up]
        if season is None:
            season = folder_season
        folder_title, folder_year, folder_bracket_alt = _parse_title_and_alt(folder) if _title_folder(folder) else ("", None, "")
        # 「绝命毒师S02.Breaking.Bad.2009」：每季一个文件夹、名字里带着季，剧名去掉季（各季合成一部剧）。
        folder_title = clean_title(_SEASON_WORD.sub(" ", folder_title)) or folder_title
        # 「某剧 全36集」：剧名到集数说明为止。
        marker = _SERIES_DIR.search(folder_title)
        if marker and marker.start() > 0:
            folder_title = clean_title(re.sub(r"[全共]$", "", folder_title[:marker.start()].rstrip()))
        # 「X医生：外科医生大门未知子／Doctor X」：中文名做剧名，另一种叫法留着查资料。
        folder_title, folder_alt = _split_names(folder_title)
        folder_alt = folder_alt or folder_bracket_alt
        alt = ""
        if not show:
            show, year, alt = folder_title, year or folder_year, folder_alt
        elif folder_title and _has_cjk(folder_title) and not _has_cjk(show) \
                and ((folder_year and (year is None or year == folder_year)) or folder_season is not None):
            show, alt, year = folder_title, show, year or folder_year
        tail = clean_title(_JUNK.split(rest_raw, 1)[0])
        found.update(kind="episode", show=show or "未命名的剧", season=season, episode=episode,
                     title=f"第 {episode} 集", year=year, alt=alt)
        # 集数后面跟着的集名（「S01E02 重逢」）。
        rest = tail.lstrip(" -–—._])）】").rstrip(" -–—._[(（【")
        if rest and not _YEAR.fullmatch(rest) and not junk_only(rest):
            found["title"] = f"第 {episode} 集 · {rest}"[:TITLE_MAX]
        return found
    title, year, alt = _parse_title_and_alt(stem)
    if not alt:
        title, alt = _split_scripts(title)
    from_folder = False
    if junk_only(stem):
        # 文件名只有标记：用最近的像片名的上层文件夹（至多往上看三层）。
        folder = next((f for f in reversed(parts[-4:-1]) if _title_folder(f)), "")
        if folder:
            # 年份可能只写在文件名里（「龙/2026.WEB-DL.mp4」）：留着，查豆瓣时靠它分清同名的片子。
            stem_year = _YEAR.search(stem)
            title, year, alt = _parse_title_and_alt(folder)
            year = year or (int(stem_year.group(1)) if stem_year else None)
            from_folder = True
    elif parent and _title_folder(parent):
        folder_title, folder_year, folder_alt = _parse_title_and_alt(parent)
        if not _has_cjk(title) and folder_year and _has_cjk(folder_title) and (year is None or year == folder_year):
            # 只有英文名、所在的文件夹是带年份的中文名，年份对得上：片名用中文的，英文名留着查。
            title, alt, year = folder_title, title, folder_year
        elif _cjk_count(title) == 1 and _cjk_count(folder_title) >= 2:
            # 文件名是乱的、只夹着一个汉字（「神探之痕迹/SHEN-碳.TC1080P.mp4」），文件夹是正经的中文片名：用文件夹的。
            title, year, alt = folder_title, folder_year or year, folder_alt or alt
            from_folder = True
        elif year is None and folder_year and _squash(title) and _squash(title) in _squash(folder_title):
            # 年份只写在文件夹上（「街头霸王 Street Fighter (1994)/Street.Fighter.街头霸王.mkv」）。
            year = folder_year
            alt = alt or folder_alt
    if not alt:
        title, alt = _split_scripts(title)
    # 片名取自它自己的文件夹的（一部片一个文件夹）没有年份也算电影：查豆瓣时按电影找。
    found.update(kind="movie" if year or from_folder else "video", title=title, year=year, alt=alt)
    return found


def _number_in(stem: str) -> int | None:
    """文件名里去掉年份、画质标记以后的第一个一到三位数（「当我飞奔向你.07.4K」→ 7）。"""
    rest = _JUNK.sub(" ", _YEAR.sub(" ", stem))
    match = re.search(r"(?<!\d)(\d{1,3})(?!\d)", rest)
    return int(match.group(1)) if match else None


def _merge_sibling_shows(rows: list[dict]) -> None:
    """同一个文件夹里的各集剧名：有噪声或扩展写法的合并到更常见（或更干净）的剧名。"""
    squash = lambda name: "".join(name.casefold().split())
    core_of = lambda name: squash(clean_title(_YEAR.sub(" ", _SEASON_WORD.sub(" ", name))))
    names: dict[str, int] = {}
    for row in rows:
        if row["kind"] == "episode" and not row.get("nfo_show"):
            names[row["show"]] = names.get(row["show"], 0) + 1
    if len(names) < 2:
        return
    mapping: dict[str, str] = {}
    for name in sorted(names, key=lambda n: (-names[n], len(n))):
        if name in mapping:
            continue
        c_name = core_of(name)
        s_name = squash(name)
        for other in list(names):
            if other == name or other in mapping:
                continue
            s_other = squash(other)
            if not s_name or not s_other:
                continue
            same_core = bool(c_name) and c_name == core_of(other)
            contained = (s_name in s_other or s_other in s_name) and min(len(s_name), len(s_other)) >= 2
            if not same_core and not contained:
                continue
            if same_core:
                winner = max((name, other), key=lambda x: (names[x], -len(x)))
            elif names[name] != names[other]:
                winner = max((name, other), key=lambda x: names[x])
            else:
                short, long = (name, other) if len(s_name) <= len(s_other) else (other, name)
                winner = long if (_has_cjk(long) and not _has_cjk(short)) else short
            loser = other if winner == name else name
            mapping[loser] = winner
            if loser == name:
                break
    if mapping:
        # Resolve chained mappings
        for k in list(mapping):
            v = mapping[k]
            while v in mapping and mapping[v] != v:
                v = mapping[v]
            mapping[k] = v
        for row in rows:
            if row["kind"] == "episode" and not row.get("nfo_show") and row["show"] in mapping:
                row["show"] = mapping[row["show"]]


def _is_movie_version_stem(stem: str) -> bool:
    """只有画质/字幕标记，或年份后面只剩画质/字幕标记的文件名：是同一部电影的不同清晰度版本，不是散装视频。"""
    if junk_only(stem):
        return True
    m = _YEAR.search(stem)
    if m is not None:
        tail = stem[m.end():]
        return not tail.strip(" ._-") or junk_only(tail)
    return False


def regroup(items: list[dict]) -> None:
    """一个文件夹里的条目合起来看（单看文件名分不清的）：
    - 同一个文件夹里的各集剧名一个包含另一个（「风S律师 Better Call Saul」和「Better Call Saul」）：用多数或更干净的那个；
    - 同一个文件夹里好几个同名同年份的「电影」：文件夹写着「24集已完结」这类、或者每个文件名里都有不同的数字，
      是一部剧的各集；认不出集数的三个以上放进「其他视频」（不出一排同名的电影卡片）。两个同名的是同一部片的两个版本。
    .nfo 里写了的不动。原地改。"""
    folders: dict[str, list[dict]] = {}
    for item in items:
        folders.setdefault(item["path"].rpartition("/")[0], []).append(item)
    for folder, rows in folders.items():
        _merge_sibling_shows(rows)
        same: dict[tuple, list[dict]] = {}
        for row in rows:
            if row["kind"] == "movie" and not row.get("nfo"):
                same.setdefault((row["title"], row.get("year")), []).append(row)
        series = _SERIES_DIR.search(folder.rpartition("/")[2]) is not None
        for (title, year), group in same.items():
            if len(group) < 2:
                continue
            group.sort(key=lambda row: row["path"])
            stems = [os.path.splitext(row["path"].rpartition("/")[2])[0] for row in group]
            numbers = [_number_in(stem) for stem in stems]
            distinct = None not in numbers and len(set(numbers)) == len(numbers)
            if series or distinct:
                for rank, (row, number) in enumerate(zip(group, numbers), 1):
                    episode = number if distinct else rank
                    row.update(kind="episode", show=title, season=None, episode=episode, title=f"第 {episode} 集")
            elif len(group) >= 3 and not all(_is_movie_version_stem(stem) for stem in stems):
                for row, stem in zip(group, stems):
                    row.update(kind="video", title=clean_title(stem) or stem)
        _prefix_episodes(rows)
        _common_prefix_episodes(rows)
        _merge_sibling_shows(rows)


def prefix_of(stem: str) -> tuple[str, int] | None:
    """「MTJBYDD-01」「MTJBYDD.02.1080p」→ ("MTJBYDD", 1)；不是「缩写 + 集号」的写法、或是相机起的名字时 None。"""
    head = _JUNK.split(stem, 1)[0].strip(" ._-")
    match = _PREFIX_EPISODE.match(head)
    if match is None or match.group(1).casefold() in _CAMERA_PREFIXES:
        return None
    return match.group(1), int(match.group(2))


def _prefix_episodes(rows: list[dict]) -> None:
    """一个文件夹里只有「缩写-集号」的视频（没认出是剧、也不是 .nfo 写了的）：同一个缩写（不分大小写）、集号各不相同的
    PREFIX_EPISODES_MIN 个以上当一部待识别的剧（剧名是缩写，pending）。缩写不同的各算各的，同一个集号出现两次的不合。"""
    groups: dict[str, list[tuple[dict, int, str]]] = {}
    for row in rows:
        if row["kind"] not in ("video", "movie") or row.get("nfo"):
            continue
        found = prefix_of(os.path.splitext(row["path"].rpartition("/")[2])[0])
        if found is not None:
            groups.setdefault(found[0].casefold(), []).append((row, found[1], found[0]))
    for group in groups.values():
        numbers = [number for _, number, _ in group]
        if len(group) < PREFIX_EPISODES_MIN or len(set(numbers)) != len(numbers):
            continue
        name = max((written for _, _, written in group), key=lambda w: (w.isupper(), w))
        for row, number, _ in group:
            row.update(kind="episode", show=name, season=None, episode=number, title=f"第 {number} 集", pending=True)


_COMMON_EP_TAIL = re.compile(r"^(.*?)(?:[\s.\-_]|[\[【(])?\s*[-–—]?\s*(?<!\d)(\d{1,3})[\]】)]?$")


def _common_prefix_of(stem: str) -> tuple[str, int] | None:
    """提取通用「片名前缀 + 1-3 位集号」（「狂飙01」「剧名 - 02 [1080P]」「My.Show.03」），排除相机/截图前缀。"""
    text = unmask(stem)
    while True:
        trimmed = _TAG.sub("", text)
        if trimmed == text:
            break
        text = trimmed
    head = _JUNK.split(text, 1)[0]
    head = _YEAR.sub(" ", head)
    while True:
        trimmed = _TAG_END.sub("", head)
        if trimmed == head:
            break
        head = trimmed
    head = head.replace("_", " ")
    if " " not in head.strip() and head.count(".") >= 1:
        head = head.replace(".", " ")
    else:
        head = re.sub(r"\.(?=\S)", " ", head)
    head = " ".join(head.split()).strip(" -–—·._[(（【")
    match = _COMMON_EP_TAIL.match(head)
    if match is None:
        return None
    raw_prefix = clean_title(match.group(1))
    if not raw_prefix:
        return None
    norm_p = raw_prefix.casefold().strip()
    if norm_p in _CAMERA_PREFIXES or re.match(r"^p10\d*$", norm_p):
        return None
    cjk_n = _cjk_count(raw_prefix)
    ascii_alnum = sum(c.isascii() and c.isalnum() for c in raw_prefix)
    has_ascii_alpha = any(c.isascii() and c.isalpha() for c in raw_prefix)
    if cjk_n < 2 and not (ascii_alnum >= 3 and has_ascii_alpha):
        return None
    return raw_prefix, int(match.group(2))


def _common_prefix_episodes(rows: list[dict]) -> None:
    """同一个文件夹里有 >= 3 个松散视频共享同一个中/英文片名前缀和互不相同的 1-3 位集号时，自动归为同一部剧。"""
    groups: dict[str, list[tuple[dict, int, str]]] = {}
    for row in rows:
        if row["kind"] not in ("video", "movie") or row.get("nfo"):
            continue
        found = _common_prefix_of(os.path.splitext(row["path"].rpartition("/")[2])[0])
        if found is not None:
            key = _squash(found[0])
            if key:
                groups.setdefault(key, []).append((row, found[1], found[0]))
    for group in groups.values():
        numbers = [number for _, number, _ in group]
        years = {row.get("year") for row, _, _ in group if row.get("year")}
        if len(group) < PREFIX_EPISODES_MIN or len(set(numbers)) != len(numbers) or len(years) > 1:
            continue
        counts: dict[str, int] = {}
        for _, _, prefix in group:
            counts[prefix] = counts.get(prefix, 0) + 1
        show = max(counts, key=lambda p: (counts[p], len(p)))
        for row, number, _ in group:
            row.update(kind="episode", show=show, season=None, episode=number, title=f"第 {number} 集")


# ---------------------------------------------------------------- .nfo

_NFO_ROOTS = {"movie": "movie", "episodedetails": "episode", "tvshow": "show", "musicvideo": "video"}
_SHOW_ID = re.compile(r"^[0-9a-f]{12}$")
NFO_GENRES_MAX = 8
NFO_GENRE_MAX = 40
NFO_COUNTRY_MAX = 60
NFO_DIRECTORS_MAX = 4
NFO_ACTORS_MAX = 8
NFO_PERSON_MAX = 60


def _clean_nfo_text(value, limit: int) -> str:
    if not isinstance(value, str):
        return ""
    return " ".join(value.split())[:limit]


def _clean_nfo_list(values, item_limit: int, count_limit: int) -> list[str]:
    if not isinstance(values, (list, tuple)):
        return []
    found: list[str] = []
    seen: set[str] = set()
    for raw in values:
        if isinstance(raw, dict):
            raw = raw.get("name")
        cleaned = _clean_nfo_text(raw, item_limit)
        if not cleaned:
            continue
        key = cleaned.casefold()
        if key in seen:
            continue
        seen.add(key)
        found.append(cleaned)
        if len(found) >= count_limit:
            break
    return found


def _parse_nfo_rating(value) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, str):
        value = value.strip()
        if not value:
            return None
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(num) or num < 0.0 or num > 10.0:
        return None
    return round(num, 1)


def _parse_nfo_year(value) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    text = str(value).strip()
    if re.fullmatch(r"(19|20)\d{2}", text):
        return int(text)
    return None


def parse_nfo(data: bytes) -> dict:
    """Kodi / Jellyfin 的 .nfo（XML）：{kind?, title?, year?, plot?, show?, season?, episode?,
    rating?, genres?, country?, directors?, actors?}；读不了是 {}。
    不认带 DOCTYPE / ENTITY 的（防实体展开），XML 后面跟着一行网址的（常见）先截掉。"""
    if not data or len(data) > NFO_MAX:
        return {}
    upper = data.upper()
    if b"<!DOCTYPE" in upper or b"<!ENTITY" in upper:
        return {}
    end = re.search(rb"</(movie|episodedetails|tvshow|musicvideo)\s*>", data)
    if end is not None:
        data = data[:end.end()]
    try:
        root = ET.fromstring(data)
    except ET.ParseError:
        return {}
    kind = _NFO_ROOTS.get(root.tag.casefold())
    if kind is None:
        return {}

    def text(tag: str) -> str:
        return " ".join((root.findtext(tag) or "").split())

    found: dict = {"kind": kind}
    if text("title"):
        found["title"] = text("title")[:TITLE_MAX]
    year = text("year") or text("premiered")[:4] or text("aired")[:4]
    if re.fullmatch(r"(19|20)\d{2}", year[:4] or ""):
        found["year"] = int(year[:4])
    rating = _parse_nfo_rating(root.findtext("rating"))
    if rating is None:
        nested = root.findall("ratings/rating")
        ordered = [el for el in nested if el.attrib.get("default", "").casefold() == "true"]
        ordered += [el for el in nested if el not in ordered]
        for el in ordered:
            rating = _parse_nfo_rating(el.findtext("value"))
            if rating is not None:
                break
    if rating is not None:
        found["rating"] = rating
    plot = (root.findtext("plot") or root.findtext("outline") or "").strip()
    if plot:
        found["plot"] = plot[:PLOT_MAX]
    genres = _clean_nfo_list([el.text or "" for el in root.findall("genre")], NFO_GENRE_MAX, NFO_GENRES_MAX)
    if genres:
        found["genres"] = genres
    country = text("country")[:NFO_COUNTRY_MAX]
    if country:
        found["country"] = country
    directors = _clean_nfo_list([el.text or "" for el in root.findall("director")], NFO_PERSON_MAX, NFO_DIRECTORS_MAX)
    if directors:
        found["directors"] = directors
    actors = _clean_nfo_list([el.findtext("name") or "" for el in root.findall("actor")], NFO_PERSON_MAX, NFO_ACTORS_MAX)
    if actors:
        found["actors"] = actors
    if text("showtitle"):
        found["show"] = text("showtitle")[:TITLE_MAX]
    for tag in ("season", "episode"):
        if text(tag).isdigit():
            found[tag] = int(text(tag))
    return found


def _render_nfo(root_tag: str, meta: dict) -> str:
    root = ET.Element(root_tag)
    if not isinstance(meta, dict):
        meta = {}
    title = _clean_nfo_text(meta.get("title"), TITLE_MAX)
    if title:
        ET.SubElement(root, "title").text = title
    year = _parse_nfo_year(meta.get("year"))
    if year is not None:
        ET.SubElement(root, "year").text = str(year)
    rating = _parse_nfo_rating(meta.get("rating"))
    if rating is not None:
        ET.SubElement(root, "rating").text = f"{rating:.1f}"
    raw_plot = meta.get("plot")
    plot = raw_plot.strip()[:PLOT_MAX] if isinstance(raw_plot, str) else ""
    if plot:
        ET.SubElement(root, "plot").text = plot
    for genre in _clean_nfo_list(meta.get("genres"), NFO_GENRE_MAX, NFO_GENRES_MAX):
        ET.SubElement(root, "genre").text = genre
    country = _clean_nfo_text(meta.get("country"), NFO_COUNTRY_MAX)
    if not country:
        countries = _clean_nfo_list(meta.get("countries"), NFO_COUNTRY_MAX, 1)
        country = countries[0] if countries else ""
    if country:
        ET.SubElement(root, "country").text = country
    for director in _clean_nfo_list(meta.get("directors"), NFO_PERSON_MAX, NFO_DIRECTORS_MAX):
        ET.SubElement(root, "director").text = director
    for actor in _clean_nfo_list(meta.get("actors"), NFO_PERSON_MAX, NFO_ACTORS_MAX):
        actor_el = ET.SubElement(root, "actor")
        ET.SubElement(actor_el, "name").text = actor
    ET.indent(root, space="  ")
    return '<?xml version="1.0" encoding="utf-8" standalone="yes"?>\n' + ET.tostring(root, encoding="unicode") + "\n"


def render_movie_nfo(meta: dict) -> str:
    """渲染 Kodi / Jellyfin 格式的电影 <movie> .nfo XML。"""
    return _render_nfo("movie", meta)


def render_tvshow_nfo(meta: dict) -> str:
    """渲染 Kodi / Jellyfin 格式的剧集 <tvshow> .nfo XML。"""
    return _render_nfo("tvshow", meta)


def _safe_local_join(root_real: str, parts: list[str]) -> tuple[str | None, str]:
    """把相对路径各段拼到已 realpath 的本机来源根下，拒绝遍历与任何符号链接。"""
    cur = root_real
    for part in parts:
        if not part or part in (".", "..") or "/" in part or "\\" in part or "\x00" in part:
            return None, "文件路径不合法"
        cur = os.path.join(cur, part)
        if os.path.islink(cur):
            return None, "路径包含符号链接，已拒绝写入"
    real = os.path.realpath(cur)
    if not _inside(root_real, real):
        return None, "文件路径不在本机片库目录内"
    return real, ""


# ---------------------------------------------------------------- 来源

@dataclass(frozen=True)
class Entry:
    """列出来的一项：rel 是相对来源根的路径（/ 分隔，不以 / 开头）。"""
    rel: str
    name: str
    is_dir: bool
    size: int = 0
    mtime: int = 0


def _inside(root: str, path: str) -> bool:
    return path == root or path.startswith(root.rstrip(os.sep) + os.sep)


class LocalFolder:
    """这台电脑上的一个文件夹。从不走出根目录：路径先 realpath 再比前缀；指到外面的符号链接跳过，
    指向文件夹的符号链接也不跟（里面的东西要么在外面，要么已经走过一遍）。"""
    kind = "local"
    pace_s = PACE_LOCAL_S

    def __init__(self, root: str):
        self.root = os.path.realpath(root)

    def check(self) -> str:
        if not os.path.isdir(self.root):
            return "这个文件夹不存在"
        try:
            with os.scandir(self.root):
                pass
        except OSError:
            return "读不了这个文件夹（看看权限）"
        return ""

    def _real(self, rel: str) -> str | None:
        parts = [p for p in rel.split("/") if p]
        if any(p in (".", "..") for p in parts):
            return None
        path = os.path.realpath(os.path.join(self.root, *parts))
        return path if _inside(self.root, path) else None

    def list_dir(self, rel: str) -> list[Entry]:
        base = self._real(rel)
        if base is None:
            raise LibraryError("文件夹不在来源里")
        found = []
        try:
            with os.scandir(base) as listing:
                for entry in listing:
                    if _skip(entry.name):
                        continue
                    child = f"{rel}/{entry.name}" if rel else entry.name
                    try:
                        if entry.is_symlink():
                            target = os.path.realpath(entry.path)
                            if not _inside(self.root, target) or os.path.isdir(target):
                                continue
                        info = entry.stat()
                    except OSError:
                        continue
                    is_dir = stat.S_ISDIR(info.st_mode)
                    if not is_dir and not stat.S_ISREG(info.st_mode):
                        continue
                    found.append(Entry(child, entry.name, is_dir, 0 if is_dir else info.st_size, int(info.st_mtime)))
        except OSError as error:
            raise LibraryError(f"读不了文件夹（{type(error).__name__}）") from None
        return found

    def path_of(self, rel: str) -> str | None:
        path = self._real(rel)
        return path if path is not None and os.path.isfile(path) else None

    def read_small(self, rel: str, cap: int) -> bytes | None:
        path = self.path_of(rel)
        if path is None:
            return None
        try:
            with open(path, "rb") as handle:
                data = handle.read(cap + 1)
        except OSError:
            return None
        return data if len(data) <= cap else None


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """跳转自己跟（WebDav.open）：换了主机不能再带认证，urllib 自己跟会把 Authorization 也带过去。"""

    def redirect_request(self, *args, **kwargs):
        return None


_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect)


def _dav_reason(error: BaseException) -> str:
    """连 WebDAV 出错 → 大白话（不带地址）。"""
    if isinstance(error, urllib.error.HTTPError):
        code = error.code
        if code == 401:
            return "用户名或密码不对"
        if code == 403:
            return "网盘不让读（看看 OpenList 里这个用户的权限）"
        if code == 404:
            return "网盘上没有这个地址（OpenList 的 WebDAV 地址一般以 /dav 结尾）"
        if code in (405, 501):
            return f"这个地址不像 WebDAV（网盘回答 {code}）"
        return f"网盘出错了（{code}）"
    if isinstance(error, urllib.error.URLError):
        reason = error.reason
        if isinstance(reason, (TimeoutError, OSError)) and "timed out" in str(reason):
            return "连网盘超时了"
        if isinstance(reason, ConnectionRefusedError):
            return "连不上网盘（OpenList 开着吗？）"
        return f"连不上网盘（{type(reason).__name__ if isinstance(reason, BaseException) else '地址不对'}）"
    if isinstance(error, TimeoutError):
        return "连网盘超时了"
    return f"连不上网盘（{type(error).__name__}）"


def _same_origin(a: str, b: str) -> bool:
    x, y = urllib.parse.urlsplit(a), urllib.parse.urlsplit(b)
    port = lambda u: u.port or (443 if u.scheme == "https" else 80)  # noqa: E731
    return x.scheme == y.scheme and (x.hostname or "").casefold() == (y.hostname or "").casefold() and port(x) == port(y)


class WebDav:
    """一个 WebDAV 地址（OpenList 挂出来的网盘）：PROPFIND Depth: 1 一层一层列，GET 带 Range 取文件。"""
    kind = "webdav"
    pace_s = PACE_DAV_S

    def __init__(self, url: str, user: str = "", password: str = "", opener=None, timeout: float = TIMEOUT_S):
        self.base = url.rstrip("/") + "/"
        self.base_path = urllib.parse.unquote(urllib.parse.urlsplit(self.base).path)
        self.auth = ("Basic " + base64.b64encode(f"{user}:{password}".encode("utf-8")).decode("ascii")
                     if user or password else "")
        self.opener = opener or _OPENER.open
        self.timeout = timeout

    def url_of(self, rel: str, folder: bool = False) -> str:
        rel = rel.strip("/")
        if not rel:
            return self.base
        return self.base + urllib.parse.quote(rel, safe="/") + ("/" if folder else "")

    def _headers(self, url: str, extra: dict | None = None) -> dict:
        headers = {"User-Agent": UA, "Accept-Encoding": "identity"}
        if self.auth and _same_origin(url, self.base):
            headers["Authorization"] = self.auth
        headers.update(extra or {})
        return headers

    def _propfind(self, rel: str, depth: str) -> bytes:
        url = self.url_of(rel, folder=True)
        request = urllib.request.Request(url, data=PROPFIND_BODY, method="PROPFIND", headers=self._headers(
            url, {"Depth": depth, "Content-Type": "application/xml; charset=utf-8"}))
        try:
            with self.opener(request, timeout=self.timeout) as answer:
                status = getattr(answer, "status", None) or answer.getcode()
                if status != 207:
                    raise LibraryError(f"这个地址不像 WebDAV（网盘回答 {status}）")
                data = answer.read(LISTING_MAX + 1)
        except LibraryError:
            raise
        except urllib.error.HTTPError as error:
            error.close()
            if error.code in (301, 302, 303, 307, 308):
                raise LibraryError("网盘让跳到别的地址（看看 WebDAV 地址最后要不要 /）") from None
            raise LibraryError(_dav_reason(error)) from None
        except (OSError, ValueError) as error:
            raise LibraryError(_dav_reason(error)) from None
        if len(data) > LISTING_MAX:
            raise LibraryError("这个文件夹里的东西太多了")
        return data

    def check(self) -> str:
        try:
            self._propfind("", "0")
        except LibraryError as error:
            return str(error)
        return ""

    def _rel_of(self, href: str) -> str | None:
        path = urllib.parse.unquote(urllib.parse.urlsplit(href).path)
        if not path.startswith(self.base_path) and path.rstrip("/") + "/" != self.base_path:
            return None
        rel = path[len(self.base_path):].strip("/") if path.startswith(self.base_path) else ""
        parts = rel.split("/") if rel else []
        if any(p in ("", ".", "..") for p in parts):
            return None
        return rel

    def list_dir(self, rel: str) -> list[Entry]:
        data = self._propfind(rel, "1")
        upper = data[:4096].upper()
        if b"<!DOCTYPE" in upper or b"<!ENTITY" in upper:
            raise LibraryError("网盘的回答看不懂")
        try:
            root = ET.fromstring(data)
        except ET.ParseError:
            raise LibraryError("网盘的回答看不懂") from None
        here = rel.strip("/")
        found = []
        for response in root.iter(DAV + "response"):
            child = self._rel_of(response.findtext(DAV + "href") or "")
            if child is None or child == here or not child.startswith(here + "/" if here else ""):
                continue
            if "/" in child[len(here) + 1 if here else 0:]:
                continue                        # 不是这一层的（有的服务器不管 Depth）
            prop = None
            for propstat in response.findall(DAV + "propstat"):
                status = propstat.findtext(DAV + "status") or "200"
                if re.search(r"\b2\d\d\b", status):
                    prop = propstat.find(DAV + "prop")
                    break
            if prop is None:
                continue
            name = child.rsplit("/", 1)[-1]
            if _skip(name):
                continue
            is_dir = prop.find(f"{DAV}resourcetype/{DAV}collection") is not None
            size = (prop.findtext(DAV + "getcontentlength") or "0").strip()
            mtime = 0
            stamp = (prop.findtext(DAV + "getlastmodified") or "").strip()
            if stamp:
                try:
                    mtime = int(email.utils.parsedate_to_datetime(stamp).timestamp())
                except (TypeError, ValueError, IndexError):
                    mtime = 0
            found.append(Entry(child, name, is_dir, 0 if is_dir or not size.isdigit() else int(size), mtime))
        return found

    def open(self, rel: str, wanted_range: str | None = None, timeout: float | None = None):
        """GET 这个文件：跟着跳转走（每一跳都带 Range；到了别的主机不带认证）。返回 urllib 的回答；
        上游出错时抛 urllib.error.HTTPError（调用的人看状态码），连不上抛 OSError。"""
        url = self.url_of(rel)
        for hop in range(MAX_REDIRECTS + 1):
            extra = {"Range": wanted_range} if wanted_range else {}
            host = (urllib.parse.urlsplit(url).hostname or "").casefold()
            if host.endswith("baidupcs.com"):
                extra["User-Agent"] = "pan.baidu.com"        # 百度网盘的下载地址只认这个 UA
            request = urllib.request.Request(url, headers=self._headers(url, extra))
            try:
                return self.opener(request, timeout=timeout or self.timeout)
            except urllib.error.HTTPError as error:
                location = error.headers.get("Location") if error.code in (301, 302, 303, 307, 308) else None
                if not location or hop == MAX_REDIRECTS:
                    raise
                error.close()
                url = urllib.parse.urljoin(url, location)
                if urllib.parse.urlsplit(url).scheme not in ("http", "https"):
                    raise LibraryError("网盘让跳到一个不认识的地址") from None
        raise LibraryError("网盘跳转太多次")

    def read_small(self, rel: str, cap: int) -> bytes | None:
        try:
            with self.open(rel) as answer:
                data = answer.read(cap + 1)
        except (urllib.error.HTTPError, LibraryError, OSError, ValueError):
            return None
        return data if len(data) <= cap else None


# ---------------------------------------------------------------- Range

def parse_range(header: str | None, size: int):
    """浏览器的 Range → (起, 止)（含止）；没有、看不懂、多段的 → None（给整个）；超出文件 → "bad"（416）。"""
    match = _RANGE.match((header or "").strip())
    if match is None or not (match.group(1) or match.group(2)):
        return None
    first, last = match.group(1), match.group(2)
    if not first:
        length = int(last)
        if length == 0 or size == 0:
            return "bad"
        return max(0, size - length), size - 1
    start = int(first)
    end = min(int(last), size - 1) if last else size - 1
    if start >= size or end < start:
        return "bad"
    return start, end


def _client_gone(sock) -> bool:
    from .vod import client_gone
    return client_gone(sock)


# 从索引缓存给完了还要接着从网盘读以前，先等对方这么久看它挂不挂断：ffmpeg 从开头读几十 KB 就跳去读 moov，
# 缓存的那一段早就塞进了连接的缓冲区，不等一下每次都白开一个网盘的请求。真要接着读的只多等这一下（网盘的
# 请求本来就要约 0.2 s 才有第一个字节）。
CONTINUE_WAIT_S = 0.1


class _Tees:
    """放片子从网盘读到的同时存进几个缓存（整集缓存、索引缓存）：write 给每一个。"""

    def __init__(self, tees: list):
        self.tees = tees

    def write(self, chunk: bytes) -> None:
        for tee in self.tees:
            tee.write(chunk)


def _client_left(sock, wait: float) -> bool:
    """至多等 wait 秒，看浏览器 / ffmpeg 那头是不是挂断了。"""
    if sock is None or not hasattr(sock, "fileno") or hasattr(sock, "getpeercert"):
        return False
    try:
        select.select([sock], [], [], wait)
    except (OSError, ValueError):
        return False
    return _client_gone(sock)


# ---------------------------------------------------------------- 媒体（第二步）：探测、怎么放、字幕

# 探测的结果存在索引的条目里（media）：格式变了（这里的写法改了）就加一，旧的重新探测。
PROBE_VERSION = 1
PROBE_TIMEOUT_S = 25
# 网盘上的：夸克不开会员限速一秒一两 MB，mkv 里的字体附件也在文件头里整个读，实测 15–23 秒。
PROBE_TIMEOUT_REMOTE_S = 60
# 探测读多少：文件头里就有各路流（mp4 的 moov 再大 ffmpeg 也会整个读，不受这个限制）。
PROBE_ARGS = ("-probesize", "5000000", "-analyzeduration", "5000000")
# ffprobe 要的各项（color_transfer、color_primaries：HDR 的片子在小电视上要色调映射，见 tonemap_for）。
PROBE_ENTRIES = ("format=format_name,duration,start_time,bit_rate:stream=index,codec_type,codec_name,profile,pix_fmt,"
                 "width,height,channels,color_transfer,color_primaries,avg_frame_rate,r_frame_rate,bit_rate,"
                 "bits_per_raw_sample:stream_side_data=side_data_type:stream_disposition=default,forced,attached_pic:"
                 "stream_tags=language,title")
# 探测失败了（网盘超时之类）这么久以内不再探测同一个，照扩展名猜着放。
PROBE_RETRY_S = 600.0
# 查显示顺序（with_order）：读开头这么多个画面的数据包，看显示时间是不是全等于解码时间。
ORDER_PACKETS = 32
# 只有这几种画面会有 B 帧、浏览器也会去直接放 / 只换封装。
ORDER_CODECS = frozenset({"h264", "hevc"})
# 浏览器直接放（按 Range 取原文件）只认这些容器；第一路声音要是浏览器解得了的（Chrome 只放第一路）。
DIRECT_CONTAINERS = frozenset({".mp4", ".m4v", ".mov"})
DIRECT_AUDIO = frozenset({"aac", "mp3"})
# 这些容器里的 AAC 带 ADTS 头，只换封装的话初始化段里没有 AudioSpecificConfig（watch.py 的说明），要转码。
ADTS_CONTAINERS = frozenset({".ts", ".m2ts", ".mts"})
# 文字字幕（能转成 WebVTT）；别的（PGS、DVD 的图片字幕）列出来但放不了。
TEXT_SUBS = frozenset({"ass", "ssa", "subrip", "srt", "mov_text", "webvtt", "text"})
# 视频旁边的字幕文件：<名字>.srt、<名字>.zh.srt、<名字>.简体.ass……
SIDE_SUBS = {".srt": "subrip", ".ass": "ass", ".ssa": "ass", ".vtt": "webvtt"}
SIDE_SUBS_MAX = 12
SUB_FILE_MAX = 4 * 1024 * 1024
# 转好的 WebVTT 至多这么大、这么多条；缓存在 library-subs/，总共至多 SUBS_CACHE_MAX，超了删最旧的。
VTT_MAX = 8 * 1024 * 1024
CUES_MAX = 20000
SUBS_CACHE_MAX = 64 * 1024 * 1024
# 拖动进度条时的缩略图预览缓存（library-cache/seek-preview/）：按时间分桶，至多 128 MB，超了按修改时间删最旧的。
PREVIEW_CACHE_MAX = 128 * 1024 * 1024
PREVIEW_MAX_BYTES = 1024 * 1024
# 自定义上传的海报 / 背景图（library-custom-art/）：原图至多 6 MB，Base64 请求体上限 9 MB。
CUSTOM_ART_MAX_BYTES = 6 * 1024 * 1024
CUSTOM_ART_BODY_MAX = 9 * 1024 * 1024
CUSTOM_ART_SLOTS = ("poster", "backdrop")
_CUSTOM_ART_NAME = re.compile(r"^custom-[0-9a-f]{12}-(?:poster|backdrop)-\d{1,12}\.(?:jpg|png|webp)$")
_CUSTOM_DATA_URL = re.compile(r"^data:image/(?:jpeg|jpg|png|webp);base64,", re.I)
# 本机文件的内嵌字幕整个抽出来最多等这么久（要把文件读一遍；网盘上的不整个抽，边放边抽，见 watch_source）。
SUB_EXTRACT_S = 300
# 给中转自己的 ffmpeg 的地址（/api/library/raw/<id>?t=…）的令牌有效期：看得再久也够；过期了 ffmpeg 重连失败，
# 播放器从现在的位置重开一路（新的令牌）。
RAW_LIFETIME_S = 6 * 3600
# 预读开头（librarypre.py）从网盘一次读这么多就看看要不要停（有人开始放了）。
PRE_PIECE = 4 * 1024 * 1024
# 截分集封面的 ffmpeg（librarythumb.py）从网盘一次读多大一段：它只要一帧，读够了就断开。
THUMB_PIECE = 2 * 1024 * 1024
# 经前端（server/front.py）转进来的请求一定带这些头之一：带了就不是本机的 ffmpeg。
FORWARDED_HEADERS = ("X-Real-IP", "X-Forwarded-For", "X-Forwarded-Proto", "CF-Connecting-IP", "Forwarded")
# 页面说的它能放什么（MediaSource 能不能接 HEVC、<video> 能不能直接放 HEVC），没说的当不能。
CAPS = ("hevc", "hevc10", "direct_hevc", "direct_hevc10")
_LANGS = {"chi": "中文", "zho": "中文", "zh": "中文", "chs": "简体中文", "sc": "简体中文", "zh-cn": "简体中文",
          "zh-hans": "简体中文", "gb": "简体中文", "cht": "繁体中文", "tc": "繁体中文", "zh-tw": "繁体中文",
          "zh-hk": "繁体中文", "zh-hant": "繁体中文", "big5": "繁体中文", "eng": "英文", "en": "英文", "jpn": "日文",
          "ja": "日文", "jp": "日文", "kor": "韩文", "ko": "韩文", "fre": "法文", "fra": "法文", "fr": "法文",
          "ger": "德文", "deu": "德文", "de": "德文", "spa": "西班牙文", "es": "西班牙文", "rus": "俄文", "ru": "俄文",
          "ita": "意大利文", "it": "意大利文", "por": "葡萄牙文", "pt": "葡萄牙文", "tha": "泰文", "th": "泰文",
          "und": ""}
_AUDIO_LANGS = {
    **_LANGS,
    "chi": "国语", "zho": "国语", "zh": "国语", "cmn": "国语", "zh-cn": "国语",
    "chs": "国语", "zh-hans": "国语", "mandarin": "国语",
    "yue": "粤语", "cantonese": "粤语", "zh-hk": "粤语",
    "zh-tw": "台配", "cht": "中文", "zh-hant": "中文",
    "eng": "英语", "en": "英语",
    "jpn": "日语", "ja": "日语", "jp": "日语",
    "kor": "韩语", "ko": "韩语",
    "fre": "法语", "fra": "法语", "fr": "法语",
    "ger": "德语", "deu": "德语", "de": "德语",
    "spa": "西班牙语", "es": "西班牙语",
    "rus": "俄语", "ru": "俄语",
    "ita": "意大利语", "it": "意大利语",
    "por": "葡萄牙语", "pt": "葡萄牙语",
    "tha": "泰语", "th": "泰语",
}
_SUB_DIRS = frozenset({"subs", "subtitles"})
_STREAM = re.compile(r"^\s*Stream #0:(\d+)(?:\[[^\]]*\])?(?:\(([^)]*)\))?: (Video|Audio|Subtitle|Attachment|Data): "
                     r"([A-Za-z0-9_]+)(?: \(([^)]*)\))?(.*)$")
_DURATION = re.compile(r"Duration: (?:(\d+):(\d+):(\d+(?:\.\d+)?)|N/A)(?:, start: (-?\d+(?:\.\d+)?))?"
                      r"(?:, bitrate: (\d+) kb/s)?")
_CHANNEL_WORDS = {"mono": 1, "stereo": 2, "2.1": 3, "3.0": 3, "quad": 4, "4.0": 4, "4.1": 5, "5.0": 5, "5.0(side)": 5,
                  "5.1": 6, "5.1(side)": 6, "6.0": 6, "6.1": 7, "7.0": 7, "7.1": 8, "7.1(wide)": 8}


def preview_bucket(t: float, duration: float = 0.0) -> int:
    """拖动预览时间戳分桶：钳制到 [0, max(0, duration - 1)]（已知时长时），按时长选 5 / 10 / 15 秒步长。"""
    try:
        pos = float(t)
    except (TypeError, ValueError):
        pos = 0.0
    if not math.isfinite(pos) or pos < 0.0:
        pos = 0.0
    try:
        dur = float(duration)
    except (TypeError, ValueError):
        dur = 0.0
    if not math.isfinite(dur) or dur < 0.0:
        dur = 0.0
    if dur > 0.0:
        pos = min(pos, max(0.0, dur - 1.0))
    step = 5 if (dur <= 0.0 or dur <= 1800.0) else (10 if dur <= 7200.0 else 15)
    return int(round(pos / step) * step)


def resolution_label(height: int) -> str:
    """按视频高度给出清晰度标签：4K / 2K / 1080P / 720P / <h>P / 空串。"""
    try:
        h = int(height or 0)
    except (TypeError, ValueError):
        return ""
    if h >= 2000:
        return "4K"
    if h >= 1300:
        return "2K"
    if h >= 900:
        return "1080P"
    if h >= 600:
        return "720P"
    return f"{h}P" if h > 0 else ""


def _parse_fps(value) -> float:
    if value is None or isinstance(value, bool):
        return 0.0
    text = str(value).strip()
    if not text or text in ("0/0", "N/A"):
        return 0.0
    try:
        if "/" in text:
            num_s, den_s = text.split("/", 1)
            num, den = float(num_s), float(den_s)
            if den <= 0 or num <= 0:
                return 0.0
            fps = num / den
        else:
            fps = float(text)
    except (TypeError, ValueError, ZeroDivisionError):
        return 0.0
    if not math.isfinite(fps) or fps <= 0.0 or fps > 240.0:
        return 0.0
    return round(fps, 2)


def _parse_bitrate(value) -> int:
    if value is None or isinstance(value, bool):
        return 0
    try:
        bps = int(float(value))
    except (TypeError, ValueError):
        return 0
    return bps if bps > 0 else 0


def _infer_bit_depth(pix_fmt: str = "", profile: str = "") -> int:
    pix = (pix_fmt or "").lower()
    prof = (profile or "").lower()
    if any(tok in pix for tok in ("12le", "12be", "p012", "yuv420p12", "yuv422p12", "yuv444p12")):
        return 12
    if any(tok in pix for tok in ("10le", "10be", "p010", "yuv420p10", "yuv422p10", "yuv444p10")):
        return 10
    if pix and (pix.startswith(("yuv", "nv", "rgb", "bgr", "gray", "pal")) and "16" not in pix):
        return 8
    if "12" in prof:
        return 12
    if "10" in prof:
        return 10
    return 0


def _parse_bit_depth(raw_sample, pix_fmt: str = "", profile: str = "") -> int:
    if raw_sample is not None and not isinstance(raw_sample, bool):
        try:
            depth = int(str(raw_sample).strip())
            if depth in (8, 10, 12):
                return depth
            if 6 <= depth <= 16:
                return depth
        except (TypeError, ValueError):
            pass
    return _infer_bit_depth(pix_fmt, profile)


def _has_dovi(side_data_list) -> bool:
    for row in side_data_list if isinstance(side_data_list, list) else ():
        if not isinstance(row, dict):
            continue
        kind = str(row.get("side_data_type") or "").casefold()
        if "dovi" in kind or "dolby vision" in kind:
            return True
    return False


def _hdr_label(stream: dict | None, dovi: bool = False) -> str:
    if not stream:
        return "Dolby Vision" if dovi else ""
    if dovi or stream.get("dovi"):
        return "Dolby Vision"
    existing = stream.get("hdr")
    if isinstance(existing, str) and existing:
        return existing
    trc = stream.get("trc") or ""
    if trc == "smpte2084":
        return "HDR10"
    if trc == "arib-std-b67":
        return "HLG"
    return ""


def _stream_row(index: int, kind: str, codec: str, profile: str = "", pix: str = "", width: int = 0, height: int = 0,
                channels: int = 0, lang: str = "", title: str = "", default: bool = False, forced: bool = False,
                pic: bool = False, trc: str = "", prim: str = "", fps: float = 0.0, bitrate: int = 0,
                bit_depth: int = 0, hdr: str = "") -> dict:
    """索引里的一路流（只留用得上的几项，空的不写）：i 序号、t 种类、c 编码、p profile、pix、w / h、ch 声道、
    lang、title、def 默认、forced 强制、pic 封面图、trc 传输特性（smpte2084 是 HDR10 / 杜比视界 8.1 的底层，
    arib-std-b67 是 HLG）、prim 原色、fps、bitrate、bit_depth、hdr。"""
    row: dict = {"i": int(index), "t": kind, "c": (codec or "").lower()[:32]}
    trc, prim = (x if x not in ("unknown", "unspecified", "reserved") else "" for x in (trc, prim))
    for key, value in (("p", profile), ("pix", pix), ("lang", lang), ("title", title), ("trc", trc), ("prim", prim),
                       ("hdr", hdr)):
        if value:
            row[key] = str(value)[:80]
    for key, value in (("w", width), ("h", height), ("ch", channels), ("bitrate", bitrate), ("bit_depth", bit_depth)):
        if value:
            row[key] = int(value)
    if fps and math.isfinite(fps) and fps > 0:
        row["fps"] = round(float(fps), 2)
    for key, value in (("def", default), ("forced", forced), ("pic", pic)):
        if value:
            row[key] = True
    return row


def parse_probe_json(data: bytes | str) -> dict | None:
    """ffprobe -of json 的输出 → {dur, start, fmt, streams[, bitrate]}；看不懂时 None。附件（字体）和数据流不记。"""
    try:
        found = json.loads(data)
    except (TypeError, ValueError):
        return None
    if not isinstance(found, dict) or not isinstance(found.get("streams"), list):
        return None
    fmt = found.get("format") if isinstance(found.get("format"), dict) else {}
    fmt_bitrate = _parse_bitrate(fmt.get("bit_rate"))
    streams = []
    for s in found["streams"]:
        if not isinstance(s, dict) or s.get("codec_type") not in ("video", "audio", "subtitle"):
            continue
        tags = s.get("tags") if isinstance(s.get("tags"), dict) else {}
        flags = s.get("disposition") if isinstance(s.get("disposition"), dict) else {}
        kind = s["codec_type"]
        pix = str(s.get("pix_fmt") or "")
        profile = str(s.get("profile") or "")
        trc = str(s.get("color_transfer") or "")
        trc_clean = "" if trc in ("unknown", "unspecified", "reserved") else trc
        fps = 0.0
        bitrate = _parse_bitrate(s.get("bit_rate"))
        bit_depth = 0
        hdr = ""
        if kind == "video":
            fps = _parse_fps(s.get("avg_frame_rate")) or _parse_fps(s.get("r_frame_rate"))
            if not bitrate and fmt_bitrate and not flags.get("attached_pic"):
                bitrate = fmt_bitrate
            bit_depth = _parse_bit_depth(s.get("bits_per_raw_sample"), pix, profile)
            dovi = _has_dovi(s.get("side_data_list"))
            hdr = _hdr_label({"trc": trc_clean, "dovi": dovi})
        try:
            streams.append(_stream_row(int(s.get("index")), kind, str(s.get("codec_name") or ""),
                                       profile, pix,
                                       int(s.get("width") or 0), int(s.get("height") or 0), int(s.get("channels") or 0),
                                       str(tags.get("language") or ""), str(tags.get("title") or ""),
                                       bool(flags.get("default")), bool(flags.get("forced")),
                                       bool(flags.get("attached_pic")), trc,
                                       str(s.get("color_primaries") or ""),
                                       fps=fps, bitrate=bitrate, bit_depth=bit_depth, hdr=hdr))
        except (TypeError, ValueError):
            continue
    out: dict = {"dur": _float(fmt.get("duration")), "start": _float(fmt.get("start_time")),
                 "fmt": str(fmt.get("format_name") or "")[:40], "streams": streams}
    if fmt_bitrate:
        out["bitrate"] = fmt_bitrate
    return out


def missing_order(data: bytes | str) -> bool | None:
    """ffprobe 查显示顺序的输出（-select_streams v:0，stream=has_b_frames、packet=pts,dts，-of json）→ 缺不缺：
    有 B 帧（has_b_frames > 0）、开头的数据包显示时间全等于解码时间时 True（文件里缺了 ctts）；看不懂、包太少时 None。"""
    try:
        found = json.loads(data)
    except (TypeError, ValueError):
        return None
    if not isinstance(found, dict):
        return None
    streams = found.get("streams") if isinstance(found.get("streams"), list) else []
    packets = [p for p in (found.get("packets") if isinstance(found.get("packets"), list) else [])
               if isinstance(p, dict) and isinstance(p.get("pts"), int) and isinstance(p.get("dts"), int)]
    if not streams or not isinstance(streams[0], dict):
        return None
    try:
        reorder = int(streams[0].get("has_b_frames") or 0)
    except (TypeError, ValueError):
        return None
    if reorder <= 0:
        return False
    if len(packets) < 8:
        return None
    return all(p["pts"] == p["dts"] for p in packets)


def _float(value) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0.0
    return number if math.isfinite(number) else 0.0


CHAPTERS_MAX = 200
CHAPTER_TITLE_MAX = 120


def parse_chapters_json(data: bytes | str) -> list[dict]:
    """ffprobe -v error -print_format json -show_chapters → [{title, start, end}]，按 start 升序，至多 200 章。"""
    try:
        found = json.loads(data)
    except (TypeError, ValueError):
        return []
    if not isinstance(found, dict) or not isinstance(found.get("chapters"), list):
        return []
    parsed: list[tuple[float, float, str]] = []
    for entry in found["chapters"]:
        if not isinstance(entry, dict):
            continue
        try:
            start = float(entry.get("start_time"))
            end = float(entry.get("end_time"))
        except (TypeError, ValueError):
            continue
        if not (math.isfinite(start) and math.isfinite(end)) or start < 0.0 or end <= start:
            continue
        tags = entry.get("tags") if isinstance(entry.get("tags"), dict) else {}
        raw_title = tags.get("title")
        title = str(raw_title).strip()[:CHAPTER_TITLE_MAX] if isinstance(raw_title, str) else ""
        parsed.append((start, end, title))
    parsed.sort(key=lambda c: (c[0], c[1]))
    parsed = parsed[:CHAPTERS_MAX]
    return [
        {"title": title or f"第 {idx} 章", "start": round(start, 3), "end": round(end, 3)}
        for idx, (start, end, title) in enumerate(parsed, 1)
    ]


def parse_ffmpeg_dump(text: str) -> dict | None:
    """没有 ffprobe 时（电脑客户端下载的 ffmpeg 只有它自己）：`ffmpeg -i 地址` 在 stderr 里打的输入信息 → 和
    parse_probe_json 一样的 {dur, start, fmt, streams}；没有「Input #0」时 None。"""
    lines = text.splitlines()
    head = next((i for i, line in enumerate(lines) if line.startswith("Input #0")), None)
    if head is None:
        return None
    fmt = re.match(r"Input #0, (.+?), from ", lines[head])
    info = {"dur": 0.0, "start": 0.0, "fmt": (fmt.group(1) if fmt else "")[:40], "streams": []}
    current = None
    for line in lines[head + 1:]:
        if line.startswith(("Output #", "Stream mapping:", "Input #1")) or not line.startswith(" "):
            break
        duration = _DURATION.search(line)
        if duration and current is None:
            if duration.group(1) is not None:
                info["dur"] = int(duration.group(1)) * 3600 + int(duration.group(2)) * 60 + float(duration.group(3))
            info["start"] = _float(duration.group(4))
            if duration.group(5) is not None:
                bps = _parse_bitrate(int(duration.group(5)) * 1000)
                if bps:
                    info["bitrate"] = bps
            continue
        match = _STREAM.match(line)
        if match:
            current = None
            kind = match.group(3).lower()
            if kind not in ("video", "audio", "subtitle"):
                continue
            rest = match.group(6) or ""
            extra = match.group(5) or ""
            profile = "" if " / 0x" in extra else extra       # 「(hev1 / 0x31766568)」是封装的标签，不是 profile
            pix = re.search(r",\s*((?:yuv|yuvj|gray|rgb|bgr|nv|p0)[a-z0-9]*)(?:\(([^)]*)\))?", rest)
            trc = prim = ""
            # 「yuv420p10le(tv, bt2020nc/bt2020/smpte2084, progressive)」：矩阵 / 原色 / 传输特性；三个一样时只写一个
            # （「yuv420p(tv, bt709)」）。
            for word in (w.strip() for w in ((pix.group(2) or "") if pix else "").split(",")):
                if word.count("/") == 2:
                    _, prim, trc = word.split("/")
                elif re.fullmatch(r"[a-z0-9-]+", word) and word not in ("tv", "pc", "progressive"):
                    prim = trc = word
            size = re.search(r",\s*(\d{2,5})x(\d{2,5})", rest)
            channels = 0
            if kind == "audio":
                found = re.search(r"Hz, ([^,]+)", rest)
                word = (found.group(1).strip() if found else "")
                count = re.match(r"(\d+) channels", word)
                channels = int(count.group(1)) if count else _CHANNEL_WORDS.get(word, 0)
            pix_name = pix.group(1) if pix else ""
            trc_clean = "" if trc in ("unknown", "unspecified", "reserved") else trc
            bit_depth = _infer_bit_depth(pix_name, profile if kind == "video" else "") if kind == "video" else 0
            hdr = _hdr_label({"trc": trc_clean}) if kind == "video" else ""
            current = _stream_row(int(match.group(1)), kind, match.group(4),
                                  profile if kind != "subtitle" else "", pix_name,
                                  int(size.group(1)) if size else 0, int(size.group(2)) if size else 0, channels,
                                  match.group(2) or "", "", "(default)" in rest, "(forced)" in rest,
                                  "(attached pic)" in rest, trc if kind == "video" else "", prim if kind == "video" else "",
                                  bit_depth=bit_depth, hdr=hdr)
            info["streams"].append(current)
            continue
        title = re.match(r"^\s+title\s*:\s*(.+)$", line)
        if title and current is not None and "title" not in current:
            current["title"] = title.group(1).strip()[:80]
    return info


def caps_of(given) -> dict:
    """页面报的能力（POST /api/watch 的 caps）→ {hevc, hevc10, direct_hevc, direct_hevc10}，没说的为 False。"""
    given = given if isinstance(given, dict) else {}
    return {key: given.get(key) is True for key in CAPS}


def _deep(stream: dict) -> bool:
    """10 位（或 4:2:2 / 4:4:4）的画面：浏览器多半放不了 H.264 的这种（Hi10P 之类）。"""
    profile, pix = stream.get("p") or "", stream.get("pix") or ""
    return any(x in profile for x in ("10", "12", "4:2:2", "4:4:4")) or any(x in pix for x in ("10", "12", "422", "444"))


def video_ok(stream: dict, caps: dict, direct: bool) -> bool:
    """这一路画面浏览器能不能不转码就放：direct 是 <video> 直接放文件，否则是 MediaSource（分片 MP4）。
    H.264 8 位的都能；HEVC 按页面报的（Main 要 hevc，Main 10 要 hevc10；不知道 profile 的按 Main 10 算）；
    别的（MPEG-2、VC-1、RealVideo、AV1、VP9……）都转码。"""
    codec = stream.get("c")
    if codec == "h264":
        return not _deep(stream)
    if codec == "hevc":
        profile = stream.get("p") or ""
        if profile and profile not in ("Main", "Main 10"):
            return False                     # Rext、Main 4:4:4 之类
        main8 = profile == "Main" and not _deep(stream)
        return bool(caps_of(caps).get(("direct_" if direct else "") + ("hevc" if main8 else "hevc10")))
    return False


def first_video(media: dict | None) -> dict | None:
    """第一路真画面（封面图——mkv 附带的 mjpeg、mp4 的 attached pic——不算）。"""
    return next((s for s in (media or {}).get("streams") or [] if s.get("t") == "video" and not s.get("pic")), None)


def _channel_label(channels: int) -> str:
    if channels == 1:
        return "单声道"
    if channels == 2:
        return "立体声"
    if channels == 6:
        return "5.1"
    if channels == 8:
        return "7.1"
    return f"{channels}声道" if channels > 0 else ""


def audio_label(row: dict) -> str:
    """音轨菜单里的一项：「国语 · AAC · 立体声」「日语 · EAC3 · 5.1」。"""
    lang_code = (row.get("lang") or "").strip()
    lang = _AUDIO_LANGS.get(lang_code.casefold(), lang_code)
    title = (row.get("title") or "").strip()
    parts: list[str] = []
    head = title or lang or f"音轨 {row['n'] + 1}"
    parts.append(head)
    if title and lang and lang not in title:
        parts.append(lang)
    codec = (row.get("codec") or "").strip().upper()
    joined_cf = " ".join(parts).casefold()
    if codec and codec.casefold() not in joined_cf:
        parts.append(codec)
    ch = _channel_label(int(row.get("channels") or 0))
    if ch and ch not in " ".join(parts):
        parts.append(ch)
    return " · ".join(parts)[:60]


def audio_tracks(media: dict | None) -> list[dict]:
    """这个视频的所有音轨（按流的顺序）。每条 {n, stream, codec, lang, title, channels, def, label}。"""
    rows = []
    for s in (media or {}).get("streams") or []:
        if s.get("t") == "audio":
            row = {
                "n": len(rows),
                "stream": s["i"],
                "codec": s.get("c") or "",
                "lang": s.get("lang") or "",
                "title": s.get("title") or "",
                "channels": int(s.get("ch") or 0),
                "def": bool(s.get("def")),
            }
            if s.get("bitrate"):
                row["bitrate"] = int(s["bitrate"])
            row["label"] = audio_label(row)
            rows.append(row)
    return rows


def audio_index(media: dict | None, decision: dict) -> int:
    """本次播放选中的音轨在 audio_tracks(media) 里的序号 n（direct 时浏览器放第一路，为 0）。"""
    tracks = audio_tracks(media)
    if not tracks:
        return 0
    if decision.get("how") == "direct":
        return 0
    stream_i = decision.get("audio")
    if stream_i is not None:
        for t in tracks:
            if t["stream"] == stream_i:
                return t["n"]
    return next((t["n"] for t in tracks if t.get("def")), 0)


def audio_choice(media: dict | None, ext: str, audio: int | None = None) -> tuple[dict | None, bool]:
    """放哪一路声音、能不能直接复制：显式指定合法序号时挑那一路；否则有 AAC 的挑 AAC（默认的那路优先，否则第一路 AAC），
    直接复制（ADTS 的容器除外）；没有时挑默认的那一路（没有默认的就第一路），转成 AAC 立体声（很便宜）。没有声音时 (None, False)。"""
    audios = [s for s in (media or {}).get("streams") or [] if s.get("t") == "audio"]
    if not audios:
        return None, False
    if isinstance(audio, int) and not isinstance(audio, bool) and 0 <= audio < len(audios):
        picked = audios[audio]
        return picked, picked.get("c") == "aac" and ext not in ADTS_CONTAINERS
    aac = [s for s in audios if s.get("c") == "aac"]
    if aac:
        return next((s for s in aac if s.get("def")), aac[0]), ext not in ADTS_CONTAINERS
    return next((s for s in audios if s.get("def")), audios[0]), False


def plan(media: dict | None, ext: str, caps=None, remote: bool = False, remux: bool = False,
         audio: int | None = None) -> dict:
    """这一次在电脑上怎么放（按探测的结果和页面报的能力）：
    - how "direct"：浏览器按 Range 直接放原文件（不起 ffmpeg）。只在容器是 mp4 / m4v / mov、画面浏览器放得了、
      第一路声音是 AAC / MP3（或者没有声音）时；网盘上的文件有内嵌文字字幕时也不直接放（字幕要边放边抽）；
      多音轨容器显式选中了非第一路音轨时也不直接放（<video> 只放第一路）。
    - how "remux"：经 watch.py 封装成分片 MP4：video / audio 是要的那两路的序号，vcopy 画面只换封装（否则转成
      H.264），tag 是 "hvc1"（HEVC 只换封装时），acopy 声音直接复制（否则转成 AAC）。字幕、附件从不放进去。
    - how "none"：文件里没有能放的画面和声音。
    探测失败（media 为 None）时照扩展名猜：mp4 这类直接放，别的按通用的办法转（第一路画面、第一路声音，
    H.264 只换封装、别的转码）。remux 为真：不直接放（直接放出了错，页面要求换一种放法）。"""
    caps = caps_of(caps)
    streams = (media or {}).get("streams") or []
    if not streams:
        if ext in DIRECT_CONTAINERS and not remux:
            return {"how": "direct", "note": "没探测到，照扩展名直接放"}
        return {"how": "remux", "video": None, "audio": None, "vcodec": "", "vcopy": False, "acopy": False, "tag": "",
                "generic": True, "note": "没探测到，按通用的办法转"}
    video = first_video(media)
    tracks = audio_tracks(media)
    explicit_audio = isinstance(audio, int) and not isinstance(audio, bool) and 0 <= audio < len(tracks)
    chosen_audio, acopy = audio_choice(media, ext, audio=audio if explicit_audio else None)
    if video is None and chosen_audio is None:
        return {"how": "none", "note": "这个文件里没有能放的画面和声音"}
    first_audio = next((s for s in streams if s.get("t") == "audio"), None)
    force_audio_remux = bool(explicit_audio and len(tracks) > 1 and chosen_audio is not None
                             and chosen_audio["i"] != (first_audio["i"] if first_audio else None))
    text_subs = any(s.get("t") == "subtitle" and s.get("c") in TEXT_SUBS for s in streams)
    # 缺显示顺序的（with_order 查出来的 noct）：直接放、只换封装都会丢帧抖动，画面要转码。
    broken = video is not None and bool(video.get("noct"))
    if not remux and not force_audio_remux and not broken and ext in DIRECT_CONTAINERS \
            and (video is None or video_ok(video, caps, True)) \
            and (first_audio is None or first_audio.get("c") in DIRECT_AUDIO) and not (remote and text_subs):
        return {"how": "direct", "note": "直接放原文件"}
    vcopy = video is not None and not broken and video_ok(video, caps, False)
    encoded = f"画面 {video['c']} 缺显示顺序，转成 H.264" if broken else f"画面 {video['c']} 转成 H.264" if video else ""
    note = [(f"画面 {video['c']} 只换封装" if vcopy else encoded) if video else "没有画面",
            (f"声音 {chosen_audio['c']} 直接用" if acopy else f"声音 {chosen_audio['c']} 转成 AAC") if chosen_audio else "没有声音"]
    return {"how": "remux", "video": video["i"] if video else None,
            "audio": chosen_audio["i"] if chosen_audio else None,
            "vcodec": video["c"] if video else "", "vcopy": vcopy, "acopy": acopy,
            "tag": "hvc1" if vcopy and video["c"] == "hevc" else "", "note": "，".join(note)}


def _lang_label(code: str) -> str:
    code = (code or "").strip()
    return _LANGS.get(code.casefold(), code)


def side_lang(video_rel: str, sub_rel: str) -> str:
    """外挂字幕文件名里视频名字和扩展名中间的那一段（「电影.zh.srt」→ zh，「电影.简体.ass」→ 简体），没有为空。"""
    stem = os.path.splitext(video_rel.rsplit("/", 1)[-1])[0]
    name = os.path.splitext(sub_rel.rsplit("/", 1)[-1])[0]
    middle = name[len(stem):] if name.casefold().startswith(stem.casefold()) else ""
    return middle.strip(" ._-")[:20]


def subtitle_tracks(item: dict, media: dict | None) -> list[dict]:
    """这个视频的字幕：内嵌的（按流的顺序）在前，外挂文件在后。每条 {n, kind: embedded | file, stream / path,
    codec, lang, title, def, forced, ok（文字字幕才能放）}。n 就是 /api/library/subs/<id>/<n>.vtt 的 n。"""
    rows = []
    for s in (media or {}).get("streams") or []:
        if s.get("t") == "subtitle":
            rows.append({"kind": "embedded", "stream": s["i"], "codec": s.get("c") or "", "lang": s.get("lang") or "",
                         "title": s.get("title") or "", "def": bool(s.get("def")), "forced": bool(s.get("forced")),
                         "ok": s.get("c") in TEXT_SUBS})
    for rel in item.get("subs") or []:
        if isinstance(rel, str):
            rows.append({"kind": "file", "path": rel, "codec": SIDE_SUBS.get(_ext(rel), ""),
                         "lang": side_lang(item.get("path") or "", rel), "title": "", "def": False, "forced": False,
                         "ok": _ext(rel) in SIDE_SUBS})
    for n, row in enumerate(rows):
        row["n"] = n
    return rows


def subtitle_label(row: dict) -> str:
    """菜单里的一项：标题（没有时语言）、外挂 / 强制 / 放不了。"""
    lang = _lang_label(row.get("lang") or "")
    label = row.get("title") or lang or f"字幕 {row['n'] + 1}"
    if row.get("title") and lang and lang not in label:
        label += f" · {lang}"
    if row["kind"] == "file":
        label += "（外挂）"
    if row.get("forced"):
        label += "（强制）"
    if not row.get("ok"):
        label += "（图片字幕，放不了）"
    return label[:60]


# ---- WebVTT ----

_CUE_TIME = re.compile(r"^\s*((?:\d+:)?\d{1,2}:\d{2}[.,]\d{1,3})\s*-->\s*((?:\d+:)?\d{1,2}:\d{2}[.,]\d{1,3})(.*)$")


def _seconds_of(stamp: str) -> float:
    parts = stamp.replace(",", ".").split(":")
    total = 0.0
    for part in parts:
        total = total * 60 + float(part)
    return total


def _stamp(seconds: float) -> str:
    millis = max(0, int(round(seconds * 1000)))
    return f"{millis // 3600000:02d}:{millis // 60000 % 60:02d}:{millis // 1000 % 60:02d}.{millis % 1000:03d}"


def parse_vtt(text: str) -> list[tuple[float, float, str]]:
    """WebVTT（或 SRT：逗号的毫秒、编号行都认）→ [(起, 止, 文字)]；NOTE、STYLE、REGION 块跳过，位置设置不要。"""
    cues = []
    for block in re.split(r"\r?\n\s*\r?\n", text.replace("﻿", "")):
        lines = block.strip("\r\n").splitlines()
        at = next((i for i, line in enumerate(lines[:3]) if "-->" in line), None)
        if at is None:
            continue
        match = _CUE_TIME.match(lines[at])
        if match is None:
            continue
        body = "\n".join(line.rstrip() for line in lines[at + 1:]).strip()
        if body:
            cues.append((_seconds_of(match.group(1)), _seconds_of(match.group(2)), body))
        if len(cues) >= CUES_MAX:
            break
    return cues


def write_vtt(cues) -> str:
    out = ["WEBVTT", ""]
    for start, end, body in cues:
        out += [f"{_stamp(start)} --> {_stamp(end)}", body, ""]
    return "\n".join(out) + "\n"


_ASS_TAG = re.compile(r"\{[^}]*\}")
# 画图模式（{\p1} 到 {\p0} 之间是矢量图形的命令，不是字）。
_ASS_DRAWING = re.compile(r"\{[^}]*\\p[1-9][^}]*\}.*?(?:\{[^}]*\\p0[^}]*\}|$)")


def ass_to_cues(text: str) -> list[tuple[float, float, str]]:
    """ASS / SSA 的 [Events] → [(起, 止, 文字)]：按 Format 行找 Start、End、Text，去掉 {\\…} 样式，\\N 换行。
    画图（\\p1）的那几行没有字，去掉样式后是空的，跳过。"""
    cues, fields = [], None
    for line in text.replace("﻿", "").splitlines():
        line = line.strip()
        if line.lower().startswith("format:") and fields is None:
            fields = [f.strip().lower() for f in line.split(":", 1)[1].split(",")]
            continue
        if not line.lower().startswith("dialogue:") or not fields or "text" not in fields:
            continue
        values = line.split(":", 1)[1].split(",", len(fields) - 1)
        if len(values) < len(fields):
            continue
        row = dict(zip(fields, (v.strip() for v in values)))
        body = _ASS_TAG.sub("", _ASS_DRAWING.sub("", row.get("text", ""))).replace("\\N", "\n").replace("\\n", "\n").replace("\\h", " ")
        body = "\n".join(part.strip() for part in body.splitlines() if part.strip())
        try:
            start, end = _seconds_of(row.get("start", "")), _seconds_of(row.get("end", ""))
        except ValueError:
            continue
        if body and end > start:
            cues.append((start, end, body.replace("<", "&lt;").replace(">", "&gt;")))
        if len(cues) >= CUES_MAX:
            break
    cues.sort(key=lambda c: (c[0], c[1]))
    return cues


def decode_text(data: bytes) -> str:
    """字幕文件的字：有 BOM 按 BOM，UTF-8 读得通就是 UTF-8，否则当 GB18030（GBK 的超集，中文字幕常见）。"""
    if data.startswith(b"\xef\xbb\xbf"):
        return data[3:].decode("utf-8", "replace")
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16", "replace")
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode("gb18030", "replace")


def sidecar_vtt(data: bytes, ext: str) -> str:
    """外挂字幕文件（.srt、.ass、.ssa、.vtt）→ WebVTT 的字（只用标准库，不起 ffmpeg）。"""
    text = decode_text(data)
    cues = ass_to_cues(text) if ext in (".ass", ".ssa") else parse_vtt(text)
    return write_vtt(cues)


def _ffprobe_of(ffmpeg: str) -> str | None:
    """和 ffmpeg 放在一起的 ffprobe；ffmpeg 是命令名（在 PATH 里找）时也在 PATH 里找。电脑客户端下载的 ffmpeg
    （tools/ffmpeg_fetch.py）没有 ffprobe：None，改用 ffmpeg 自己打的输入信息。"""
    if not ffmpeg:
        return None
    if os.sep not in ffmpeg and "/" not in ffmpeg:
        return shutil.which("ffprobe")
    sibling = os.path.join(os.path.dirname(ffmpeg), "ffprobe" + (".exe" if ffmpeg.lower().endswith(".exe") else ""))
    return sibling if os.path.isfile(sibling) and os.access(sibling, os.X_OK) else None


def raw_secret(key: str) -> bytes:
    """/api/library/raw 的令牌密钥：从中转的密钥派生（和「在电脑上看」「用手机听」的都不同）。"""
    return hashlib.sha256(b"ai-passport-tv library raw v1\0" + key.strip().encode("utf-8")).digest()


# ---------------------------------------------------------------- 片库

class Library:
    """来源、索引、扫描、放文件和海报。data_dir 是数据目录（数据库旁边）。"""

    def __init__(self, data_dir: Path, log: Callable[[str], None] = print, clock=time.time, background: bool = True,
                 opener=None, on_new_items=None):
        self.dir = Path(data_dir)
        self.on_new_items = on_new_items
        self.sources_path = self.dir / "library.json"
        self.index_path = self.dir / "library-index.json"
        # 管理员手动归集的（assign）：条目 id → {show, season, episode, at}；扫描时盖在自动识别的结果上，从不被盖掉。
        self.assign_path = self.dir / "library-assign.json"
        # 剧集的版本（libversions.py）：管理员手动调整的（条目 → 版本、版本的名字）。自动的按文件夹算，不存。
        self.versions = libversions.Store(self.dir / "library-versions.json")
        self.art_dir = self.dir / "library-art"
        # 拖动预览缩略图缓存、自定义上传的海报/背景图、废纸篓目录（测试可替换 trash_dir）。
        self.preview_dir = self.dir / "library-cache" / "seek-preview"
        self._preview_sem = threading.BoundedSemaphore(2)
        self.custom_art_dir = self.dir / "library-custom-art"
        self.custom_art_file = self.dir / "library-custom-art.json"
        self.trash_dir = Path.home() / ".Trash"
        self.log = log
        self.clock = clock
        self.background = background
        self.opener = opener
        # 测试里不歇（真用时 LocalFolder / WebDav 的 pace_s）。
        self.pace = True
        self._items: dict[str, dict] = self._load_index()
        self._queue: deque[str] = deque()
        self._worker: threading.Thread | None = None
        self._status = {"running": False, "source": "", "name": "", "walked": 0, "videos": 0, "error": "",
                        "finished_at": 0}
        self._files = threading.BoundedSemaphore(FILES_AT_ONCE)
        self._art_lock = threading.Semaphore(2)
        self._art_failed: dict[str, float] = {}
        # 第二步：探测、给中转自己的 ffmpeg 的地址（wire 设好）、字幕。
        self.subs_dir = self.dir / "library-subs"
        self.ffmpeg = ""
        self.secret: bytes | None = None
        self.port: Callable[[], int] | None = None
        self._probing: dict[str, threading.Lock] = {}
        self._probe_failed: dict[str, float] = {}
        self._color_failed: dict[str, float] = {}
        self._order_failed: dict[str, float] = {}
        self._chapters: dict[str, tuple[int, int, list[dict]]] = {}
        self._read: dict[str, int] = {}
        # 每个文件最近一次从网盘读失败的时刻（time.monotonic）：小电视上一集「提前放完」时据此分清是断了还是放完了。
        self._drive_failed: dict[str, float] = {}
        self._sub_lock = threading.Lock()
        self._partial: dict[tuple, dict] = {}
        # 网盘组件的来源：列每个目录之前先让组件重新向网盘要一次（clouddrive.attach 设成 clouddrive.refresh_dir）。
        # 组件把目录列表缓存半小时，不刷新的话刚放进网盘的片子要过半小时才扫得到。
        self.refresh_dir: Callable[[str], None] | None = None
        # 扫受管的「网盘」来源之前先同步一次端口和密码（clouddrive.attach 设成 clouddrive.sync），
        # 免得刚重启时抢在后台同步前打到上次运行留下的旧端口上。
        self.before_managed_scan: Callable[[], None] | None = None
        # 网盘文件的索引区（MP4 的 moov、MKV 的头和 Cues）：只给 ffmpeg 读的 raw 用（librarycache.py）。
        self.cache = IndexCache(self.dir / "library-cache", alive=self._now_of, log=log, clock=clock)
        # 正在看的网盘文件边看边整个下到本机（libraryfull.py）：上限是片库设置的 full_gb，0 是关。
        self.full = FullCache(self.dir / "library-full", opener=self._full_open, alive=self._now_of, log=log,
                              clock=clock, limit=self.full_gb() * libraryfull.GB, background=background)
        # 预读开头（librarypre.py）：attach 接上 progress（pc-progress.json）、起线程。
        self.pre = PreRead(self, log=log, clock=clock, background=background)
        # 剧集的分集封面（librarythumb.py）：旁边没有图片的，没人在看时后台从这一集里截一帧，存在 library-thumb/。
        self.thumbs = Thumbs(self, self.dir / "library-thumb", log=log, clock=clock, background=background)
        # 在线资料（libmeta.py）：存在 library-meta.json；豆瓣一次一个请求，被拦了歇一个小时。
        self.meta = libmeta.MetaStore(self.dir / "library-meta.json")
        self.douban = libmeta.Douban(clock=clock, log=log)
        # 备用的 TMDB：密钥在数据目录的 secrets/tmdb-key（600）；代理由 attach 接上「设置 → YouTube」的。
        self.tmdb = libmeta.Tmdb(self.dir / "secrets", clock=clock, log=log)
        # 片库的「豆瓣」页（libdouban.py）：榜单、详情页的短评和推荐、每个人的「想看」；也走上面这个 douban。
        self.boards = libdouban.Boards(self, log=log)
        self._meta_wake = threading.Event()
        self._meta_failed: dict[str, float] = {}
        self._meta_priority: deque[str] = deque()
        self._meta_lock = threading.Lock()
        # 预热（warm_step）：正在给出去的片库文件（不算预热自己的探测）、最后一次给完的时间；有人在看（attach 设成
        # 看 relay.watch 的）；要预热的条目、每个文件失败了几次、歇到什么时候。
        self._serving = 0
        self._served_at = 0.0
        self.watching: Callable[[], bool] | None = None
        self._warm_wanted: set[str] = set()
        self._warm_seeded = False
        self._warm_tries: dict[str, int] = {}
        self._warm_after = 0.0
        self._warm_backoff = 0.0
        self._warm_read = 0
        self._warm_wake = threading.Event()
        self._warm_lock = threading.Lock()

    # ---- 文件 ----

    def _load_sources(self) -> list[dict]:
        try:
            data = json.loads(self.sources_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        found = data.get("sources") if isinstance(data, dict) else None
        return [s for s in found if isinstance(s, dict) and _SOURCE_ID.match(str(s.get("id", "")))
                and s.get("kind") in ("local", "webdav")] if isinstance(found, list) else []

    @staticmethod
    def _write(path: Path, data: dict) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)

    def _save_sources(self, sources: list[dict]) -> None:
        keep = {k: v for k, v in self._load_config().items() if k in ("online", "full_gb")}
        self._write(self.sources_path, {**keep, "sources": sources})

    def _load_config(self) -> dict:
        try:
            data = json.loads(self.sources_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def online(self) -> bool:
        """在线资料（豆瓣）开着没有：默认开；关了以后一个请求也不往豆瓣发（存下来的照旧显示）。"""
        return self._load_config().get("online", True) is not False

    def set_online(self, on: bool) -> dict:
        with _LOCK:
            config = self._load_config()
            config["online"] = bool(on)
            config.setdefault("sources", [])
            self._write(self.sources_path, config)
        self.log(f"片库的在线资料{'开了' if on else '关了'}")
        if on:
            self._meta_wake.set()
        return {"ok": True, "online": bool(on)}

    def full_gb(self) -> int:
        """整集缓存总共至多多少 GB（libraryfull.CHOICES 之一，0 是关；默认 DEFAULT_GB）。"""
        found = self._load_config().get("full_gb")
        return found if type(found) is int and found in libraryfull.CHOICES else libraryfull.DEFAULT_GB

    def set_full_gb(self, gb) -> dict:
        """管理员改整集缓存的上限：关（0）时下载停下、已经存下的全删；改小了按最后用过的时间删到不超。"""
        if type(gb) is not int or gb not in libraryfull.CHOICES:
            return {"ok": False, "error": "只能选关、" + "、".join(f"{n} GB" for n in libraryfull.CHOICES if n)}
        with _LOCK:
            config = self._load_config()
            config["full_gb"] = gb
            config.setdefault("sources", [])
            self._write(self.sources_path, config)
        self.full.set_limit(gb * libraryfull.GB)
        self.log(f"片库的整集缓存{'改成了 ' + str(gb) + ' GB' if gb else '关了，已经缓存的删掉了'}")
        return {"ok": True, "full_gb": gb, "full_used": self.full.total()}

    def cache_view(self, *, hidden_hashes: set[str] | None = None) -> dict:
        """离线缓存中心视图：容量、磁盘剩余和每个已缓存 / 队列中条目的详情。"""
        sources = {s["id"]: s for s in self._load_sources()}
        enriched = []
        for row in self.full.entries():
            entry = dict(row)
            item = self.item(entry["id"])
            if hidden_hashes and is_library_item_hidden(self, hidden_hashes, item if item is not None else entry["id"]):
                continue
            if item is not None:
                shown = self.shown(item)
                src = sources.get(item.get("source") or "")
                is_ep = item.get("kind") == "episode"
                entry.update({
                    "title": (item.get("title") or shown["name"] or entry.get("name") or "") if is_ep
                    else (shown["name"] or item.get("title") or entry.get("name") or ""),
                    "show": (shown["name"] if is_ep else "") or item.get("show") or "",
                    "kind": item.get("kind") or "",
                    "art": shown["art"],
                    "source": (src.get("name") or "") if src else "",
                    "playable": self.playable(item),
                })
            else:
                entry.update({
                    "title": entry.get("name") or "",
                    "show": "",
                    "kind": "",
                    "art": "",
                    "source": "",
                    "playable": False,
                })
            enriched.append(entry)
        return {
            "ok": True,
            "enabled": self.full.enabled(),
            "full_gb": self.full_gb(),
            "choices": list(libraryfull.CHOICES),
            "limit_bytes": self.full.limit,
            "used_bytes": self.full.total(),
            "disk_free": self.full._free(),
            "items": enriched,
        }

    def cache_prefetch(self, body: dict) -> tuple[int, dict]:
        """把单个或多个网盘视频加入整集离线缓存队列（最多 20 个）。"""
        if not self.full.enabled():
            return 400, {"ok": False, "error": "请先在离线缓存中心开启缓存容量上限（如 5 GB / 10 GB / 30 GB）"}
        if not isinstance(body, dict):
            return 400, {"ok": False, "error": "请求格式不对"}
        single = "id" in body and "ids" not in body
        if single:
            raw_id = body.get("id")
            if not isinstance(raw_id, str) or not _ID.match(raw_id):
                return 400, {"ok": False, "error": "请求格式不对"}
            ids = [raw_id]
        else:
            raw_ids = body.get("ids")
            if not isinstance(raw_ids, list):
                return 400, {"ok": False, "error": "请求格式不对"}
            if not raw_ids:
                return 400, {"ok": False, "error": "请先选择要缓存的视频"}
            if len(raw_ids) > 20:
                return 400, {"ok": False, "error": "一次最多加入 20 个视频"}
            ids = []
            seen: set[str] = set()
            for x in raw_ids:
                key = x if isinstance(x, str) else str(x)
                if key in seen:
                    continue
                seen.add(key)
                ids.append(x)
        results: list[dict] = []
        n_started = n_queued = n_done = n_skipped = 0
        for iid in ids:
            if not isinstance(iid, str) or not _ID.match(iid):
                results.append({"id": iid, "status": "error", "error": "ID 格式不对"})
                n_skipped += 1
                continue
            item = self.item(iid)
            if item is None:
                results.append({"id": iid, "status": "error", "error": "没有这个视频"})
                n_skipped += 1
                continue
            if not self.remote(item):
                results.append({"id": iid, "status": "error", "error": "本机文件无需离线缓存"})
                n_skipped += 1
                continue
            name = self.shown(item)["name"] or item.get("title") or ""
            status = self.full.prefetch(item, name=name)
            if status == "disabled":
                return 400, {"ok": False, "error": "请先在离线缓存中心开启缓存容量上限（如 5 GB / 10 GB / 30 GB）"}
            if status == "started":
                n_started += 1
            elif status == "queued":
                n_queued += 1
            elif status == "done":
                n_done += 1
            else:
                n_skipped += 1
            results.append({"id": iid, "status": status})
        if single and results and results[0]["status"] in ("error", "invalid", "full"):
            err = results[0].get("error") or ("缓存队列已满，请稍后再试" if results[0]["status"] == "full" else "这个文件暂时无法缓存")
            return 400, {"ok": False, "error": err, "results": results}
        return 200, {
            "ok": True,
            "results": results,
            "started": n_started,
            "queued": n_queued,
            "done": n_done,
            "skipped": n_skipped,
        }

    def cache_drop(self, body: dict) -> tuple[int, dict]:
        """删除单个条目的离线缓存，或清空全部未在播放的缓存和队列。"""
        if not isinstance(body, dict):
            return 400, {"ok": False, "error": "请求格式不对"}
        if body.get("all") is True:
            freed = self.full.clear_all()
            return 200, {"ok": True, "freed_bytes": freed, "all": True}
        iid = body.get("id")
        if not isinstance(iid, str) or not _ID.match(iid):
            return 400, {"ok": False, "error": "请求格式不对"}
        with self.full._lock:
            freed = sum(f.have() for f in self.full._files.values() if f.iid == iid)
        self.full.drop(iid)
        return 200, {"ok": True, "id": iid, "freed_bytes": freed}

    def close(self) -> None:
        """中转关掉时：整集缓存的下载线程、预读、截分集封面停下。"""
        self.pre.close()
        self.thumbs.close()
        self.full.stop()

    def _load_index(self) -> dict[str, dict]:
        try:
            data = json.loads(self.index_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        items = data.get("items") if isinstance(data, dict) else None
        return {i["id"]: i for i in items if isinstance(i, dict) and _ID.match(str(i.get("id", "")))
                and isinstance(i.get("path"), str) and isinstance(i.get("source"), str)} \
            if isinstance(items, list) else {}

    def _save_index(self) -> None:
        self._write(self.index_path, {"items": list(self._items.values())})

    # ---- 手动归集（「其他视频」里认不出的、待识别的剧：指定是哪部剧、第几季第几集） ----

    def _load_assign(self) -> dict[str, dict]:
        try:
            data = json.loads(self.assign_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        found = data.get("items") if isinstance(data, dict) else None
        if not isinstance(found, dict):
            return {}
        return {iid: row for iid, row in found.items() if _ID.match(str(iid)) and isinstance(row, dict)
                and isinstance(row.get("show"), str) and row["show"].strip() and isinstance(row.get("episode"), int)}

    @staticmethod
    def _apply_assign(row: dict, assigned: dict) -> None:
        """把手动归集盖到一个条目上（原地改）。"""
        episode = assigned["episode"]
        row.update(kind="episode", show=assigned["show"], season=assigned.get("season"), episode=episode,
                   title=f"第 {episode} 集", assigned=True)
        row.pop("pending", None)

    def assign(self, body) -> dict:
        """POST /api/admin/library/assign {show, season?, items: [{id, episode}]}：把这些视频归到一部剧下（第几季、
        第几集，管理员在页面上预览、改过的）；{clear: [id…]} 撤销，下次扫描时按文件名重新识别（马上排上扫描）。
        一个请求要么全记下、要么一个不记；同样的请求再发一次结果一样（不会多出条目）。"""
        if not isinstance(body, dict):
            return {"ok": False, "error": "请求格式不对"}
        if "clear" in body:
            ids = body.get("clear")
            if not isinstance(ids, list) or not ids or len(ids) > ASSIGN_MAX \
                    or not all(isinstance(i, str) and _ID.match(i) for i in ids):
                return {"ok": False, "error": "请求格式不对"}
            with _LOCK:
                store = self._load_assign()
                gone = [i for i in ids if i in store]
                for iid in gone:
                    del store[iid]
                sources = set()
                for iid in gone:
                    item = self._items.get(iid)
                    if item is not None:
                        item["pv"] = 0                 # 下次扫描时重新解析这个文件
                        sources.add(item["source"])
                self._write(self.assign_path, {"items": store})
                self._save_index()
            for sid in sorted(sources):
                self.scan(sid)
            return {"ok": True, "count": len(gone)}
        show = " ".join(str(body.get("show") or "").split()) if isinstance(body.get("show"), str) else ""
        if not show:
            return {"ok": False, "error": "写一个剧名"}
        if len(show) > TITLE_MAX:
            return {"ok": False, "error": "剧名太长了"}
        season = body.get("season")
        if season is not None and (not isinstance(season, int) or isinstance(season, bool) or not 0 <= season <= 99):
            return {"ok": False, "error": "季数不对（0 到 99，不填是不分季）"}
        rows = body.get("items")
        if not isinstance(rows, list) or not rows:
            return {"ok": False, "error": "没有选视频"}
        if len(rows) > ASSIGN_MAX:
            return {"ok": False, "error": f"一次至多 {ASSIGN_MAX} 个"}
        wanted: dict[str, int] = {}
        for row in rows:
            iid = row.get("id") if isinstance(row, dict) else None
            episode = row.get("episode") if isinstance(row, dict) else None
            if not isinstance(iid, str) or not _ID.match(iid) or not isinstance(episode, int) \
                    or isinstance(episode, bool) or not 1 <= episode <= 9999:
                return {"ok": False, "error": "集号不对（1 到 9999 的整数）"}
            if iid in wanted:
                return {"ok": False, "error": "同一个视频选了两次"}
            wanted[iid] = episode
        now = int(self.clock())
        with _LOCK:
            missing = [iid for iid in wanted if iid not in self._items]
            if missing:
                return {"ok": False, "error": "有视频已经不在片库里了，刷新一下再试"}
            store = self._load_assign()
            for iid, episode in wanted.items():
                store[iid] = {"show": show, "season": season, "episode": episode, "at": now}
                self._apply_assign(self._items[iid], store[iid])
            try:
                self._write(self.assign_path, {"items": store})
            except OSError:
                self._items.update(self._load_index())   # 没记下：片库照旧（页面留着要归集的，可以再试）
                return {"ok": False, "error": "没存成（磁盘写不进去）"}
            self._save_index()
        self._meta_wake.set()                          # 新的剧名去查在线资料
        self.thumbs.wake()                             # 归成剧集的去截分集封面
        self.log(f"片库：{len(wanted)} 个视频归到「{show}」")
        return {"ok": True, "count": len(wanted), "show": self.show_key(show)}

    def set_versions(self, body) -> dict:
        """POST /api/admin/library/versions（libversions.Store.change）：把剧集的文件指到已有的版本、新建的版本或回到
        自动识别的，给版本起名字。只改片库里的分组，文件不动；重新扫描也保留。"""
        with _LOCK:
            known = {iid for iid, item in self._items.items() if item.get("kind") == "episode"}
        try:
            answer = self.versions.change(body, known)
        except OSError:
            return {"ok": False, "error": "没存成（磁盘写不进去）"}
        if answer.get("ok"):
            self.log("片库：调整了剧集的版本" + (f"（{answer['count']} 个视频）" if answer.get("count") else ""))
        return answer

    def _now_of(self, iid: str) -> tuple | None:
        """索引缓存问的：这个条目现在的 (大小, 修改时间)；不在索引里（删了、扫描后不见了）时 None。"""
        with _LOCK:
            item = self._items.get(iid)
            return (item.get("size") or 0, item.get("mtime") or 0) if item is not None else None

    def _update_source(self, sid: str, change: Callable[[dict], None]) -> dict | None:
        with _LOCK:
            sources = self._load_sources()
            found = next((s for s in sources if s["id"] == sid), None)
            if found is None:
                return None
            change(found)
            self._save_sources(sources)
            return dict(found)

    def _source(self, src: dict):
        if src["kind"] == "local":
            return LocalFolder(src.get("path") or "")
        return WebDav(src.get("url") or "", src.get("user") or "", src.get("password") or "", opener=self.opener)

    # ---- 给页面 ----

    @staticmethod
    def _public_source(src: dict, count: int) -> dict:
        return {"id": src["id"], "name": src.get("name") or "", "kind": src["kind"], "count": count,
                "last_scan": src.get("last_scan") or 0, "ok": src.get("ok"), "error": src.get("error") or "",
                "note": src.get("note") or "", "managed": src.get("managed") == MANAGED,
                "paths": list(src.get("paths") or [])}

    @staticmethod
    def _normalize_paths(raw) -> list[str] | None:
        """规范化来源选择的同步子目录列表；不合法返回 None。空列表 = 同步整个根目录。"""
        if raw is None:
            return []
        if not isinstance(raw, list) or len(raw) > 64:
            return None
        cleaned: list[str] = []
        for entry in raw:
            if not isinstance(entry, str) or "\x00" in entry or "\\" in entry:
                return None
            rel = entry.strip().strip("/")
            if not rel:
                continue
            parts = rel.split("/")
            if len(parts) > DEPTH_MAX or any(p in ("", ".", "..") or _skip(p) for p in parts):
                return None
            norm = "/".join(parts)
            if norm not in cleaned:
                cleaned.append(norm)
        # 已经选了父目录的，去掉冗余的子目录
        cleaned.sort(key=lambda p: (p.count("/"), p.casefold(), p))
        kept: list[str] = []
        for p in cleaned:
            if not any(p == root or p.startswith(root + "/") for root in kept):
                kept.append(p)
        return kept

    def list_source_dirs(self, sid: str, rel_dir: str = "") -> dict:
        """列出来源某个相对目录下的直接子目录（管理员选同步目录用）。"""
        if not isinstance(sid, str) or not _SOURCE_ID.match(sid):
            return {"ok": False, "error": "没有这个来源"}
        if not isinstance(rel_dir, str) or "\x00" in rel_dir or "\\" in rel_dir or rel_dir.startswith("/"):
            return {"ok": False, "error": "目录路径不合法"}
        rel = rel_dir.strip("/")
        if rel:
            parts = rel.split("/")
            if len(parts) > DEPTH_MAX or any(p in ("", ".", "..") for p in parts):
                return {"ok": False, "error": "目录路径不合法"}
            rel = "/".join(parts)
        src = next((s for s in self._load_sources() if s["id"] == sid), None)
        if src is None:
            return {"ok": False, "error": "没有这个来源"}
        source = self._source(src)
        try:
            listing = source.list_dir(rel)
        except LibraryError as error:
            reason = str(error)
            if src.get("managed") == MANAGED and reason == "网盘出错了（500）":
                reason = "还没有添加网盘：点「添加网盘」先挂载网盘"
            return {"ok": False, "error": reason}
        dirs = sorted((e for e in listing if e.is_dir and not _skip(e.name)), key=lambda e: e.name.casefold())
        crumbs = []
        acc = []
        for part in (rel.split("/") if rel else []):
            acc.append(part)
            crumbs.append({"name": part, "path": "/".join(acc)})
        return {
            "ok": True,
            "source_id": sid,
            "source_name": src.get("name") or "",
            "dir": rel,
            "breadcrumbs": crumbs,
            "paths": list(src.get("paths") or []),
            "dirs": [{"name": e.name, "path": e.rel} for e in dirs],
        }

    def set_source_paths(self, sid: str, paths) -> dict:
        """设置来源只扫描指定的子目录（空列表 = 整个根目录），保存后立即重新扫描。"""
        if not isinstance(sid, str) or not _SOURCE_ID.match(sid):
            return {"ok": False, "error": "没有这个来源"}
        norm = self._normalize_paths(paths)
        if norm is None:
            return {"ok": False, "error": "目录路径不合法"}
        updated = self._update_source(sid, lambda s: s.update(paths=norm) if norm else s.pop("paths", None))
        if updated is None:
            return {"ok": False, "error": "没有这个来源"}
        self.log(f"片库「{updated.get('name') or sid}」" + (f"改成只同步 {len(norm)} 个目录" if norm else "改成全盘同步"))
        self.scan(sid, again=True)
        return {"ok": True, "id": sid, "paths": norm, "queued": True}

    def sources(self) -> list[dict]:
        """公开的来源列表（没有密码和本地路径/WebDAV 地址），带每个来源的条目数。"""
        counts = self._counts()
        return [self._public_source(s, counts.get(s["id"], 0)) for s in self._load_sources()]

    def _counts(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        with _LOCK:
            for item in self._items.values():
                counts[item["source"]] = counts.get(item["source"], 0) + 1
        return counts

    def status(self) -> dict:
        with _LOCK:
            return dict(self._status, queued=len(self._queue))

    def admin_view(self) -> dict:
        """管理员看的来源：多给路径 / 地址和用户名；密码从不给，只说 has_password。"""
        counts = self._counts()
        rows = []
        for src in self._load_sources():
            row = self._public_source(src, counts.get(src["id"], 0))
            if src["kind"] == "local":
                row["path"] = src.get("path") or ""
            else:
                row.update(url=src.get("url") or "", user=src.get("user") or "", has_password=bool(src.get("password")))
            rows.append(row)
        return {"ok": True, "max": SOURCES_MAX, "every_h": int(EVERY_S // 3600), "sources": rows, "scan": self.status(),
                "online": self.online(), "tmdb": self.tmdb.state(), "full_gb": self.full_gb(),
                "full_used": self.full.total()}

    def item(self, iid: str) -> dict | None:
        if not isinstance(iid, str) or not _ID.match(iid):
            return None
        with _LOCK:
            found = self._items.get(iid)
            return dict(found) if found is not None else None

    def items(self) -> list[dict]:
        with _LOCK:
            return [dict(i) for i in self._items.values()]

    @staticmethod
    def playable(item: dict) -> bool:
        """能不能在电脑上放：视频都能（直接放、只换封装或转码），只有探测过、里面既没有画面也没有声音的不能。"""
        media = item.get("media")
        if isinstance(media, dict) and media.get("streams") is not None:
            return plan(media, item.get("ext") or "")["how"] != "none"
        return (item.get("ext") or "") in VIDEO_TYPES

    @classmethod
    def card(cls, item: dict, source_name: str = "") -> dict:
        """页面上的一张卡片（没有路径、没有地址）。"""
        return {"id": item["id"], "title": item.get("title") or "", "year": item.get("year"), "kind": item["kind"],
                "show": item.get("show") or "", "season": item.get("season"), "episode": item.get("episode"),
                "playable": cls.playable(item), "ext": (item.get("ext") or "").lstrip("."),
                "size": item.get("size") or 0, "plot": (item.get("plot") or "")[:300],
                "art": f"api/library/art/{item['id']}" if item.get("poster") else "",
                "source": source_name, "source_id": item.get("source") or "", "added": item.get("added") or 0,
                "file": item["path"].rpartition("/")[2], "folder": item["path"].rpartition("/")[0],
                "height": (first_video(item.get("media")) or {}).get("h") or 0,
                "assigned": bool(item.get("assigned")), "pending": bool(item.get("pending"))}

    @staticmethod
    def likely_direct(item: dict, media: dict | None) -> bool:
        """在电脑上多半直接放原文件（浏览器自己按 Range 取，不经整集缓存）：mp4 / mov、第一路声音是 AAC / MP3、
        画面是 8 位 H.264 或 HEVC Main / Main 10（Mac 上的浏览器都能直接放）、没有文字字幕。没探测过时按扩展名猜。
        预读开头只给不是这样的（librarypre.py）。"""
        if (item.get("ext") or "") not in DIRECT_CONTAINERS:
            return False
        streams = (media or {}).get("streams") or []
        if not streams:
            return True
        video = first_video(media)
        audio = next((st for st in streams if st.get("t") == "audio"), None)
        if audio is not None and audio.get("c") not in DIRECT_AUDIO:
            return False
        if any(st.get("t") == "subtitle" and st.get("c") in TEXT_SUBS for st in streams):
            return False
        if video is None:
            return True
        if video.get("c") == "h264":
            return not _deep(video)
        return video.get("c") == "hevc" and (video.get("p") or "") in ("", "Main", "Main 10")

    @staticmethod
    def show_key(name: str) -> str:
        return hashlib.sha1(" ".join(name.casefold().split()).encode("utf-8")).hexdigest()[:12]

    @staticmethod
    def episode_key(item: dict) -> tuple:
        """一集是哪一集：(季, 集)；不分季的算第 1 季（季 0 是特别篇，单算）。认不出集号的每个文件自成一集（不计数）。"""
        season = item.get("season")
        episode = item.get("episode")
        if episode is None:
            return ("file", item.get("id") or item.get("path"))
        return (1 if season is None else int(season), int(episode))

    @classmethod
    def logical_count(cls, items: list[dict]) -> int:
        """收录了几集：不同的 (季, 集) 有几个（同一集的几个版本只算一集，缺的集不补，认不出集号的不算）。"""
        return len({cls.episode_key(i) for i in items if i.get("episode") is not None})

    def episodes_of(self, item: dict) -> list[dict]:
        """和 item 同一部剧的各集，按季、集、路径排好。"""
        if item.get("kind") != "episode":
            return []
        key = self.show_key(item.get("show") or "")
        with _LOCK:
            found = [dict(i) for i in self._items.values()
                     if i.get("kind") == "episode" and self.show_key(i.get("show") or "") == key]
        return sorted(found, key=lambda i: (i.get("season") or 0, i.get("episode") or 0, i["path"]))

    def ver_of(self, item: dict, manual: dict[str, str] | None = None) -> tuple[str, str]:
        """剧集的一个文件属于哪个版本：(版本键, 版本文件夹)。手动指过的用手动的（manual 是 Store 的 items）。"""
        folder = version_folder(item["path"], item.get("show") or "")
        manual = self.versions.load()["items"] if manual is None else manual
        return manual.get(item["id"]) or libversions.auto_key(item["source"], folder), folder

    def show_rows(self, item: dict) -> list[dict]:
        """和 item 同一部剧的各个文件，带上版本（ver、vfolder）和 libversions 要的几项（folder、file、playable、height）。"""
        manual = self.versions.load()["items"]
        rows = []
        for ep in self.episodes_of(item):
            ver, vfolder = self.ver_of(ep, manual)
            rows.append(dict(ep, ver=ver, vfolder=vfolder, folder=ep["path"].rpartition("/")[0],
                             file=ep["path"].rpartition("/")[2], playable=self.playable(ep),
                             height=(first_video(ep.get("media")) or {}).get("h") or 0))
        return rows

    def version_queue(self, item: dict) -> tuple[list[dict], list[dict]]:
        """(这部剧的全部文件 show_rows, item 所在版本、同一季的播放队列 libversions.queue)；不是剧集时两个都空。"""
        if item.get("kind") != "episode":
            return [], []
        rows = self.show_rows(item)
        me = next((r for r in rows if r["id"] == item["id"]), None)
        return (rows, libversions.queue(rows, me)) if me is not None else ([], [])

    def place(self, item: dict) -> dict:
        """item 是第几集、它的版本这一季收录了几集：{"episode", "total"}（真实集号；认不出集号的或不是剧集时空）。"""
        rows, q = self.version_queue(item)
        if not q or item.get("episode") is None:
            return {}
        return {"episode": int(item["episode"]), "total": sum(1 for r in q if r.get("episode") is not None)}

    def play_parts(self, item: dict) -> dict | None:
        """电脑上放一集时的选集（web.py 的 _pc_library）：这个版本这一季的各集，和同一季别的版本（可以在播放器里换着看）。
        {version, label, season, count, items: [{id, ep, season, label, title, playable, art, choices}], others: [...]}；
        不是剧集、这一季只有它一个文件时 None。"""
        rows, q = self.version_queue(item)
        if not q:
            return None
        me = next(r for r in rows if r["id"] == item["id"])
        season = libversions.season_of(me)
        seasons = len({libversions.season_of(r) for r in rows if r.get("episode") is not None}) or 1
        shown = libversions.summarize(rows, self.versions.load()["names"])
        labels = {v["key"]: v["label"] + (" · " + v["detail"] if v["detail"] else "") for v in shown}

        def entry(r: dict) -> dict:
            ep = r.get("episode")
            return {"id": r["id"], "ep": None if ep is None else int(ep), "season": libversions.season_of(r),
                    "label": libversions.episode_label(libversions.season_of(r), ep, seasons) or "集号未知",
                    "title": r.get("title") or "", "playable": bool(r.get("playable")), "art": self.thumbs.url(r),
                    "choices": r.get("choices") or 1}

        others = []
        for v in shown:
            if v["key"] == me["ver"]:
                continue
            first = next((r for r in rows if r["ver"] == v["key"] and r.get("episode") is not None
                          and libversions.season_of(r) == season), None)
            if first is None:
                continue
            oq = libversions.queue(rows, first)
            others.append({"key": v["key"], "label": labels[v["key"]],
                           "count": sum(1 for r in oq if r.get("episode") is not None), "items": [entry(r) for r in oq]})
        if len(q) < 2 and not others:
            return None
        return {"version": me["ver"], "label": labels.get(me["ver"], ""), "season": season,
                "count": sum(1 for r in q if r.get("episode") is not None), "items": [entry(r) for r in q],
                "others": others}

    @staticmethod
    def _infer_category(kind: str, entry: dict | None, folder: str = "") -> str:
        """从已匹配的豆瓣/TMDB 类型标签或文件夹路径推断轻量分类：movie | tv | anime | variety | other。"""
        if entry and entry.get("state") == "matched":
            labels = " ".join(str(x) for x in list(entry.get("genres") or []) + list(entry.get("tags") or []))
            low = labels.casefold()
            if "动画" in labels or "anime" in low or "animation" in low:
                return "anime"
            if any(w in labels for w in ("真人秀", "脱口秀", "综艺")) or any(w in low for w in ("variety", "reality", "talk")):
                return "variety"
        if folder:
            low_f = folder.casefold()
            if any(w in folder for w in ("动漫", "番剧", "动画")) or re.search(r"(?<![a-z])(?:anime|bangumi)(?![a-z])", low_f):
                return "anime"
            if any(w in folder for w in ("综艺", "真人秀", "脱口秀")):
                return "variety"
        if kind == "movie":
            return "movie"
        if kind in ("show", "episode"):
            return "tv"
        return "other"

    def _kids_allows(self, item: dict, kids_tags: set[str] | None, user_tags: dict | None) -> bool:
        if kids_tags is None:
            return True
        probe = item
        if not item.get("category"):
            folder = str(item.get("folder") or str(item.get("path") or "").rpartition("/")[0])
            if self._infer_category(str(item.get("kind") or ""), None, folder) == "anime":
                probe = dict(item, category="anime")
        return kids_allows_item(self, probe, kids_tags, user_tags=user_tags)

    def view(self, recent: dict[str, int] | None = None, recent_ver: dict[str, str] | None = None,
             *, hidden_hashes: set[str] | None = None,
             kids_tags: set[str] | None = None, user_tags: dict | None = None) -> dict:
        """GET /api/library：来源（没有地址）、扫描状态，电影、剧（带各集）、其他视频。有好几季的剧带 season_rows（每季
        的键、集数、资料、海报）；recent（剧的键 → 看这个页面的人最近看的是第几季）给 now_season，卡片用那一季的海报。"""
        sources = self._load_sources()
        names = {s["id"]: s.get("name") or "" for s in sources}
        all_items = self.items()
        if hidden_hashes:
            all_items = [i for i in all_items if not is_library_item_hidden(self, hidden_hashes, i)]
        if kids_tags is not None:
            all_items = [i for i in all_items if self._kids_allows(i, kids_tags, user_tags)]
        if hidden_hashes or kids_tags is not None:
            counts: dict[str, int] = {}
            for i in all_items:
                counts[i["source"]] = counts.get(i["source"], 0) + 1
        else:
            counts = self._counts()
        items = sorted(all_items, key=lambda i: (-(i.get("added") or 0), i["path"]))
        more = len(items) > VIEW_MAX
        items = items[:VIEW_MAX]
        movies, videos, shows = [], [], {}
        entries = self.meta.all()
        custom_art = self._load_custom_art()
        cached = self.full.fractions()
        vstore = self.versions.load()
        for item in items:
            card = self.card(item, names.get(item["source"], ""))
            part = cached.get(FullCache.key_of_item(item))
            if part:
                card["cached"] = math.floor(part * 1000) / 1000     # 整集缓存下好了多少（0..1，没下完不会是 1）
            if item["kind"] == "episode":
                key = self.show_key(item.get("show") or "")
                show = shows.setdefault(key, {"id": key, "title": item.get("show") or "", "count": 0, "art": "",
                                              "seasons": set(), "added": 0, "episodes": [], "year": None,
                                              "guess": item.get("show") or "", "nfo": False})
                # 剧的卡片用文件夹里的海报（条目的 poster）；每一集的卡片用这一集自己的封面（旁边的图片或截的一帧，
                # librarythumb.py），没有时空的（页面画那张图），从不用剧的海报。
                show["episodes"].append((card, card["art"]))
                card["art"] = self.thumbs.url(item)
                card["ver"], card["vfolder"] = self.ver_of(item, vstore["items"])
                show["count"] += 1
                show["seasons"].add(item.get("season") or 1)
                show["added"] = max(show["added"], card["added"])
                show["year"] = show["year"] or item.get("year")
                show["nfo"] = show["nfo"] or bool(item.get("nfo_show"))
                show["pending"] = show.get("pending", True) and bool(item.get("pending"))
                continue
            entry = self._dress(card, item, entries.get("m" + item["id"]))
            custom_p = self._custom_art_url(card["key"], "poster", custom_art)
            custom_b = self._custom_art_url(card["key"], "backdrop", custom_art)
            if custom_p:
                card["art"] = custom_p
            card["backdrop"] = custom_b
            card["custom_poster"] = bool(custom_p)
            card["custom_backdrop"] = bool(custom_b)
            if item["kind"] == "movie" or (entry or {}).get("state") == "matched":
                card["category"] = self._infer_category("movie", entry, card["folder"])
                movies.append(card)
            else:
                card["category"] = self._infer_category("video", entry, card["folder"])
                videos.append(card)
        show_rows = []
        for key, show in shows.items():
            show["episodes"].sort(key=lambda c: (c[0]["season"] or 0, c[0]["episode"] or 0, c[0]["title"]))
            show["art"] = next((poster for _, poster in show["episodes"] if poster), "")
            cards = [card for card, _ in show["episodes"]]
            # 已收录几集按 (季, 集) 去重数（同一集的几个版本、两个来源里的同一个文件都只算一集）；files 是视频文件数。
            show["count"] = self.logical_count(cards)
            show["files"] = len(cards)
            # 版本（libversions.py）：页面上先选版本、再选集；每个版本的 ids 是它的文件（按季、集号排好）。
            show["versions"] = libversions.summarize(cards, vstore["names"])
            if (recent_ver or {}).get(key) in {v["key"] for v in show["versions"]}:
                show["now_ver"] = recent_ver[key]
            show["episodes"] = self.fold_versions(cards)
            primary = show["episodes"][0]
            primary_rel = f"{primary['folder']}/{primary['file']}" if primary["folder"] else primary["file"]
            show["source_id"] = primary.get("source_id") or ""
            show["source"] = primary.get("source") or ""
            show["folder"] = version_folder(primary_rel, show["guess"] or show["title"]) or primary.get("folder") or ""
            numbers = sorted(show["seasons"])
            show["seasons"] = len(numbers)
            if len(numbers) > 1:
                show["season_rows"] = [self._season_row(key, n, show["episodes"], entries, custom_art) for n in numbers]
                now = (recent or {}).get(key)
                if now in numbers:
                    show["now_season"] = now
            show["playable"] = any(c["playable"] for c in show["episodes"])
            entry = entries.get("s" + key)
            show["key"] = "s" + key
            show["meta"] = libmeta.public(entry)
            if entry and entry.get("state") == "matched":
                if not show["nfo"]:
                    show["title"] = entry.get("title") or show["title"]
                    if show["seasons"] > 1:
                        # 豆瓣一季一个条目（「绝命毒师 第一季」）；片库里有好几季的，名字不写哪一季。
                        show["title"] = clean_title(_SEASON_WORD.sub(" ", show["title"])) or show["title"]
                show["year"] = entry.get("year") or show["year"]
                if not show["art"] and (entry.get("poster") or entry.get("img")):
                    show["art"] = self._meta_art_url("s" + key, entry)
            cat_entry = entry if (entry and entry.get("state") == "matched") else next(
                (entries.get(f"s{key}-{n}") for n in numbers if (entries.get(f"s{key}-{n}") or {}).get("state") == "matched"),
                None,
            )
            show["category"] = self._infer_category("show", cat_entry, show["folder"])
            del show["nfo"]
            seen = next((r for r in show.get("season_rows", []) if r["n"] == show.get("now_season") and r["art"]), None)
            custom_p = self._custom_art_url(show["key"], "poster", custom_art)
            custom_b = self._custom_art_url(show["key"], "backdrop", custom_art)
            if custom_p:
                show["art"] = custom_p
            if seen is not None and (not custom_p or seen.get("custom_poster")):
                show["art"] = seen["art"]             # 卡片：最近在看的那一季的海报
            show["backdrop"] = custom_b
            show["custom_poster"] = bool(custom_p)
            show["custom_backdrop"] = bool(custom_b)
            show_rows.append(show)
        # 新加进来的在前（剧按最新加进来的那一集），一样新的按名字。
        movies.sort(key=lambda c: (-(c["added"] or 0), c["title"].casefold()))
        videos.sort(key=lambda c: (-(c["added"] or 0), c["title"].casefold()))
        show_rows.sort(key=lambda s: (-(s["added"] or 0), s["title"].casefold()))
        pending_shows = sum(1 for r in show_rows + movies + videos if r.get("pending"))
        total_files = sum(counts.values())
        return {"ok": True, "sources": [self._public_source(s, counts.get(s["id"], 0)) for s in sources],
                "scan": self.status(), "movies": movies, "shows": show_rows, "videos": videos,
                "counts": {"movies": len(movies), "shows": len(show_rows), "videos": len(videos),
                           "pending": pending_shows, "total": total_files},
                "total": total_files, "more": more, "online": self.online(),
                "full_gb": self.full_gb(), "full_used": self.full.total(),
                "pending": len(self.meta_due()) if self._meta_can() else 0}

    @classmethod
    def fold_versions(cls, cards: list[dict]) -> list[dict]:
        """排好的各集卡片 → 每集一张：同一集有好几个文件（不同画质、不同文件夹、两个来源）时第一张带 versions（全部
        版本，能放的、画面大的在前），卡片本身是默认放的那个版本。"""
        groups: dict[tuple, list[dict]] = {}
        order: list[tuple] = []
        for card in cards:
            key = cls.episode_key(card)
            if key not in groups:
                groups[key] = []
                order.append(key)
            groups[key].append(card)
        folded = []
        for key in order:
            group = groups[key]
            if len(group) == 1:
                folded.append(group[0])
                continue
            group = sorted(group, key=lambda c: (not c["playable"], -(c.get("height") or 0), c.get("folder") or "",
                                                 c.get("file") or ""))
            first = dict(group[0])
            first["versions"] = [{k: v for k, v in c.items() if k != "versions"} for c in group]
            folded.append(first)
        return folded

    def _season_row(self, key: str, n: int, episodes: list[dict], entries: dict,
                    custom_art: dict | None = None) -> dict:
        """详情页上的一季：{n, key, count, title, year, art, backdrop, custom_poster, custom_backdrop, meta}；对上了豆瓣的用那一季的名字、年份、海报。"""
        skey = f"s{key}-{n}"
        entry = entries.get(skey)
        row = {"n": n, "key": skey, "count": self.logical_count([c for c in episodes if (c["season"] or 1) == n]), "title": "",
               "year": None, "art": "", "meta": libmeta.public(entry)}
        if entry and entry.get("state") == "matched":
            row.update(title=entry.get("title") or "", year=entry.get("year"))
            if entry.get("poster") or entry.get("img"):
                row["art"] = self._meta_art_url(skey, entry)
        custom_p = self._custom_art_url(skey, "poster", custom_art)
        custom_b = self._custom_art_url(skey, "backdrop", custom_art)
        if custom_p:
            row["art"] = custom_p
        row["backdrop"] = custom_b
        row["custom_poster"] = bool(custom_p)
        row["custom_backdrop"] = bool(custom_b)
        return row

    def recent(
        self,
        limit: int = RECENT_MAX,
        *,
        hidden_hashes: set[str] | None = None,
        kids_tags: set[str] | None = None,
        user_tags: dict | None = None,
    ) -> list[dict]:
        """首页「我的片库」：最近加进来的（剧只放一张，按剧）。"""
        rows, seen = [], set()
        for item in sorted(self.items(), key=lambda i: (-(i.get("added") or 0), i["path"])):
            if hidden_hashes and is_library_item_hidden(self, hidden_hashes, item):
                continue
            if kids_tags is not None and not self._kids_allows(item, kids_tags, user_tags):
                continue
            if item["kind"] == "episode":
                key = self.show_key(item.get("show") or "")
                if key in seen:
                    continue
                seen.add(key)
            rows.append(item)
            if len(rows) >= limit:
                break
        return rows

    # ---- 在线资料（libmeta.py，豆瓣；备用的 TMDB） ----

    @staticmethod
    def _meta_art_url(key: str, entry: dict) -> str:
        return f"api/library/meta-art/{key}?v={'t' if entry.get('src') == 'tmdb' else ''}{entry.get('id') or ''}"

    def _meta_can(self) -> bool:
        """后台现在能往外查：豆瓣没拦着，或者 TMDB 能用。"""
        return not self.douban.blocked() or self.tmdb.on()

    def set_tmdb_key(self, text) -> dict:
        """管理员粘贴（或清掉）TMDB 的密钥：存进 secrets/tmdb-key；回答里只有「设了没有」，从不带密钥。"""
        answer = self.tmdb.set_key(text)
        if answer.get("ok") and self.tmdb.configured():
            self._meta_failed.clear()
            self._meta_wake.set()
        return answer

    def _dress(self, card: dict, item: dict, entry: dict | None) -> dict | None:
        """电影 / 其他视频的卡片加上豆瓣的资料：片名（.nfo 里写了的不换）、年份、简介和海报（本地有的优先）。"""
        card["key"] = "m" + item["id"]
        card["guess"] = item.get("title") or ""
        card["meta"] = libmeta.public(entry)
        if not entry or entry.get("state") != "matched":
            return entry
        if not item.get("nfo"):
            card["title"] = entry.get("title") or card["title"]
            card["year"] = entry.get("year") or card["year"]
        else:
            card["year"] = card["year"] or entry.get("year")
        if not card["plot"]:
            card["plot"] = (entry.get("plot") or "")[:300]
        if not card["art"] and (entry.get("poster") or entry.get("img")):
            card["art"] = self._meta_art_url(card["key"], entry)
        return entry

    def meta_key(self, item: dict) -> str:
        """资料按什么记：剧按剧名（s + 剧名的哈希，和页面上剧的 id 一样），电影和其他视频按条目 id（m + id）。"""
        if item.get("kind") == "episode":
            return "s" + self.show_key(item.get("show") or "")
        return "m" + item["id"]

    def shown(self, item: dict) -> dict:
        """首页、播放器里用的名字（剧名或片名，对上豆瓣的用豆瓣的）和海报（自定义上传的最高优先）。"""
        episode = item.get("kind") == "episode"
        key = self.meta_key(item)
        entry = self.meta.get(key)
        name = (item.get("show") if episode else item.get("title")) or ""
        art = self._custom_art_url(key, "poster") or (f"api/library/art/{item['id']}" if item.get("poster") else "")
        if entry and entry.get("state") == "matched":
            if not item.get("nfo_show" if episode else "nfo"):
                name = entry.get("title") or name
            if not art and (entry.get("poster") or entry.get("img")):
                art = self._meta_art_url(key, entry)
        return {"name": name, "art": art}

    def history_art(self, item: dict, episodes: list[dict] | None = None) -> str:
        """片库的播放历史上一行的图：自定义上传的海报最高优先；剧集先用那一季的自定义海报，再看这一集自己的海报/分集封面
        （librarythumb.py），没有时是那一季对上豆瓣的海报，再没有是页面上剧的卡片用的（各集里第一张本地海报，没有时剧对上
        豆瓣的海报，shown）。episodes：这部剧排好的各集（episodes_of，一次请求里同一部剧只排一次）。"""
        mkey = self.meta_key(item)
        if item.get("kind") != "episode":
            return self._custom_art_url(mkey, "poster") or (
                f"api/library/art/{item['id']}" if item.get("poster") else self.shown(item)["art"]
            )
        skey = f"{mkey}-{int(item.get('season') or 1)}"
        custom_s = self._custom_art_url(skey, "poster")
        if custom_s:
            return custom_s
        custom_show = self._custom_art_url(mkey, "poster")
        if item.get("poster"):
            return custom_show or f"api/library/art/{item['id']}"
        own = self.thumbs.url(item)
        if own:
            return own
        if custom_show:
            return custom_show
        entry = self.meta.get(skey)
        if entry and entry.get("state") == "matched" and (entry.get("poster") or entry.get("img")):
            return self._meta_art_url(skey, entry)
        found = next((ep for ep in (self.episodes_of(item) if episodes is None else episodes) if ep.get("poster")), None)
        return f"api/library/art/{found['id']}" if found is not None else self.shown(item)["art"]

    def titles(self) -> dict[str, dict]:
        """片库里的「片子」：一部剧（各集一起）、一部电影、一个其他视频。{键: {key, kind, title, alt, year, added, stale}}"""
        found: dict[str, dict] = {}
        for item in self.items():
            episode = item["kind"] == "episode"
            key = self.meta_key(item)
            row = found.get(key)
            if row is None:
                found[key] = {"key": key, "kind": "show" if episode else item["kind"],
                              "title": (item.get("show") if episode else item.get("title")) or "",
                              "alt": item.get("alt") or "", "year": item.get("year"), "added": item.get("added") or 0,
                              "stale": False, "pending": bool(item.get("pending"))}
                row = found[key]
            else:
                row["alt"] = row["alt"] or item.get("alt") or ""
                if episode and item.get("year"):
                    row["year"] = min(row["year"], item["year"]) if row["year"] else item["year"]
                else:
                    row["year"] = row["year"] or item.get("year")
                row["added"] = max(row["added"], item.get("added") or 0)
                row["pending"] = row["pending"] and bool(item.get("pending"))
            # 还没按新写法重新解析（下次扫描时解析）：片名可能不对，先不往外查。
            row["stale"] = row["stale"] or item.get("pv") != PARSE_VERSION
        # 有好几季的剧：每季再一条（豆瓣一季一个条目，各有各的海报、评分、简介），键是剧的键加「-季」。
        # 季的年份：各季的文件夹里写的不一样（「绝命毒师S02…2009」）时用各季的；都一样时那只是剧的年份，只给第一季。
        seasons: dict[str, dict[int, set]] = {}
        for item in self.items():
            if item["kind"] == "episode":
                years = seasons.setdefault(self.meta_key(item), {}).setdefault(int(item.get("season") or 1), set())
                if item.get("year"):
                    years.add(int(item["year"]))
        for key, by_season in seasons.items():
            if len(by_season) < 2:
                continue
            show = found[key]
            own = {n: next(iter(years)) for n, years in by_season.items() if len(years) == 1}
            first_s = min(by_season)
            distinct = len(set(own.values())) > 1
            if first_s in own:
                show["year"] = own[first_s]
            elif own:
                # 只有后面的季带了年份（例如 S04 写了 2020、S01 没写）：不要拿 S04 的年份去污染整部剧的匹配。
                show["year"] = None
            for n in by_season:
                if distinct:
                    year = own.get(n)
                elif first_s in own:
                    year = show["year"] if n == first_s else None
                else:
                    year = own.get(n)
                found[f"{key}-{n}"] = {"key": f"{key}-{n}", "kind": "season", "title": show["title"], "alt": show["alt"],
                                       "year": year, "added": show["added"], "stale": show["stale"], "season": n,
                                       "pending": show.get("pending", False)}
        return found

    def douban_index(self) -> dict[str, dict]:
        """豆瓣条目 id → 片库里的哪一部：{key, item: 电影（其他视频）的条目 id} 或 {key, show: 剧的 id, season: 第几季}
        （季只在有好几季的剧上）。对上了豆瓣的才算（TMDB 的 id 不是豆瓣的）；片库里已经没有了的不算。同一个 id 对上了
        好几部时取第一个（电影先、剧后，各按键排；剧和它的一季是同一个条目时取那一季）。libdouban.py 用它标「片库里有」。"""
        titles = self.titles()
        found: dict[str, dict] = {}
        for key, entry in sorted(self.meta.all().items()):
            if key not in titles or entry.get("state") != "matched" or entry.get("src") == "tmdb":
                continue
            did = str(entry.get("id") or "")
            if not re.fullmatch(r"\d{1,12}", did):
                continue
            if key.startswith("m"):
                found.setdefault(did, {"key": key, "item": key[1:]})
                continue
            show, _, n = key[1:].partition("-")
            was = found.get(did)
            # 剧和它的第一季常是豆瓣的同一个条目：标到那一季上（打开时直接是那一季）。
            if was is None or (n and was.get("show") == show and "season" not in was):
                found[did] = {"key": key, "show": show, **({"season": int(n)} if n else {})}
        return found

    @staticmethod
    def _query(title: dict) -> str:
        query = f"{title['title']}|{title['alt']}|{title['year'] or ''}|{title['kind']}"
        return query + f"|第{title['season']}季" if title.get("season") else query

    def prioritize_meta(self, keys) -> None:
        """把指定的条目键（新扫出的未匹配影片/剧集）插到元数据刮削队列最前，并立刻唤醒后台线程。"""
        items = [k for k in keys if isinstance(k, str) and _META_KEY.match(k)]
        if not items:
            return
        with self._meta_lock:
            seen = set()
            ordered = []
            for k in items:
                if k not in seen:
                    seen.add(k)
                    ordered.append(k)
                    self._meta_failed.pop(k, None)
            rest = [k for k in self._meta_priority if k not in seen]
            self._meta_priority = deque(ordered + rest)
        self._meta_wake.set()

    def kick_meta(self, keys=None) -> None:
        """立即唤醒后台元数据刮削线程；如果传了 keys 则先置顶优先刮削。"""
        if keys:
            self.prioritize_meta(keys)
        else:
            self._meta_wake.set()

    def meta_due(self, titles: dict[str, dict] | None = None) -> list[str]:
        """后台要查的（优先队列在前，其余新加的先查）：电影和剧（其他视频多半是自己拍的，名字不自动往外发，要管理员手动匹配）。
        没查过的、自动查时的片名变了的、没对上又过了 MISS_RETRY_S 的、详细资料没取全又过了 PARTIAL_RETRY_S 的；
        TMDB 能用时还有豆瓣没对上、TMDB 还没问过的，和当时豆瓣拦着才对上 TMDB、又过了 MISS_RETRY_S 的。
        手动选的、手动「不匹配」的不动（手动选的只补没取全的详细资料）。"""
        if not self.online():
            return []
        titles = self.titles() if titles is None else titles
        entries = self.meta.all()
        now = self.clock()
        tmdb_on = self.tmdb.on()
        due = []
        for key, title in sorted(titles.items(), key=lambda kv: (-kv[1]["added"], kv[0])):
            failed = self._meta_failed.get(key)
            if (failed is not None and now - failed < META_FAIL_S) or title.get("stale"):
                continue
            # 待识别的剧（只有「缩写-集号」，剧名是缩写）不自动往外查：缩写查不准，等管理员指定剧名。
            auto = title["kind"] in ("show", "movie", "season") and bool(title["title"]) and not title.get("pending")
            entry = entries.get(key)
            if entry is None:
                if auto:
                    due.append(key)
                continue
            age = now - (entry.get("at") or 0)
            tmdb = entry.get("src") == "tmdb"
            if entry.get("state") == "matched" and entry.get("partial"):
                if age >= libmeta.PARTIAL_RETRY_S and (not tmdb or self.tmdb.on()):
                    due.append(key)
            elif entry.get("manual"):
                continue
            elif entry.get("q") != self._query(title):
                if auto:
                    due.append(key)
            elif entry.get("state") == "miss" and age >= libmeta.MISS_RETRY_S:
                due.append(key)
            elif entry.get("state") == "miss" and not entry.get("tmdb") and tmdb_on \
                    and (not entry.get("tmdb_failed") or now - (entry.get("tmdb_at") or 0) >= libmeta.PARTIAL_RETRY_S):
                # 豆瓣答了没有、TMDB 还没问过（刚填了密钥）或上次没问成：只问 TMDB（_auto 不再问豆瓣）。
                due.append(key)
            elif tmdb and entry.get("douban_skipped") and age >= libmeta.MISS_RETRY_S and not self.douban.blocked():
                # 当时豆瓣拦着才用了 TMDB 的：过几天再问一次豆瓣（豆瓣先）。
                due.append(key)
        with self._meta_lock:
            prio_list = list(self._meta_priority)
        if prio_list:
            due_set = set(due)
            front = [k for k in prio_list if k in due_set]
            front_set = set(front)
            due = front + [k for k in due if k not in front_set]
        return due

    def meta_step(self) -> bool:
        """后台查一部（返回 True 时还有要查的，歇一会儿再来）；关着、被拦着、没有要查的 False。"""
        if not self.online() or not self._meta_can():
            return False
        titles = self.titles()
        due = self.meta_due(titles)
        if not due:
            return False
        key = due[0]
        with self._meta_lock:
            try:
                self._meta_priority.remove(key)
            except ValueError:
                pass
        try:
            self._lookup(key, titles[key])
        except libmeta.Blocked:
            if not self.tmdb.on():
                return False
            # 豆瓣拦着、TMDB 也没对上：这一部过一会儿再来，别的接着问 TMDB。
            self._meta_failed[key] = self.clock()
        except libmeta.Failed as error:
            self._meta_failed[key] = self.clock()
            self.log(f"片库资料没查成：{error}")
        return True

    def _lookup(self, key: str, title: dict, force: bool = False) -> dict:
        """查一部：对上了的（手动的、片名没变的、或者 force）补 / 重新取详细资料，别的按片名自动找。"""
        with self._meta_lock:
            entry = self.meta.get(key)
            retry_douban = bool(entry and entry.get("douban_skipped") and not entry.get("manual") and not force
                                and self.clock() - (entry.get("at") or 0) >= libmeta.MISS_RETRY_S)
            if entry and entry.get("state") == "matched" and not retry_douban \
                    and (entry.get("manual") or force or entry.get("q") == self._query(title)):
                return self._complete(key, entry)
            return self._auto(key, title)

    def _auto(self, key: str, title: dict) -> dict:
        """先按片名找豆瓣（_find_douban），没把握、拦着、连不上时再找 TMDB（_find_tmdb，填了密钥才有）；都没把握
        记「没对上」。豆瓣拦着（连不上）、TMDB 也没对上时把豆瓣的错抛出去（以后再来，豆瓣先）。"""
        query = self._query(title)
        before = self.meta.get(key)
        # 豆瓣不久前刚答过「没有」（同一个片名）：这次是来问 TMDB 的，不再问豆瓣。
        douban_said_no = bool(before and before.get("state") == "miss" and before.get("q") == query
                              and self.clock() - (before.get("at") or 0) < libmeta.MISS_RETRY_S)
        problem = None
        if not douban_said_no:
            try:
                chosen, details = self._find_douban(title)
            except (libmeta.Blocked, libmeta.Failed) as error:
                chosen, details, problem = None, None, error
            if chosen is not None:
                entry = self._save_match(key, chosen, query, manual=False, details=details)
                self.log(f"片库「{title['title']}」对上了豆瓣的「{entry.get('title')}」")
                return entry
        asked = failed = False
        if self.tmdb.on():
            try:
                chosen = self._find_tmdb(title)
                asked = True
            except libmeta.Failed:
                chosen, failed = None, True
            if chosen is not None:
                entry = self._save_match(key, chosen, query, manual=False, douban_skipped=problem is not None)
                self.log(f"片库「{title['title']}」对上了 TMDB 的「{entry.get('title')}」")
                return entry
        if problem is not None:
            raise problem
        if before and before.get("state") == "matched":
            # 片名变了（识别的规则改了）、新片名没找到：原来对上的留着，不改成「没对上」。
            entry = dict(before, q=query)
            self.meta.put(key, entry)
            return entry
        entry = {"state": "miss", "manual": False, "q": query,
                 "at": int(before["at"]) if douban_said_no else int(self.clock())}
        if asked or failed:
            entry.update(tmdb=asked, tmdb_failed=failed, tmdb_at=int(self.clock()))
        self.meta.put(key, entry)
        return entry

    def _find_tmdb(self, title: dict) -> dict | None:
        """TMDB 的候选（规矩和豆瓣一样，libmeta.pick）：中文名（zh-CN）查一次，对不上再用英文名（en-US）查一次。"""
        want = {"show": "tv", "movie": "movie"}.get(title["kind"])
        if want is None:
            return None                             # 一季一季的只查豆瓣（TMDB 按季的资料在剧下面）
        names = [title["title"], title["alt"]]
        chosen = None
        if title["title"]:
            chosen = libmeta.pick(self.tmdb.search(title["title"], want, title["year"]), names, title["year"], want)
        if chosen is None and title["alt"] and libmeta.norm(title["alt"]) != libmeta.norm(title["title"]):
            chosen = libmeta.pick(self.tmdb.search(title["alt"], want, title["year"], "en-US"), names, title["year"], want)
        return chosen

    def _find_douban(self, title: dict) -> tuple[dict | None, dict | None]:
        """按片名（再按英文名）找豆瓣的条目，有把握才认（libmeta.pick）：(候选, 已经取到的详细资料或 None)。"""
        if title["kind"] == "season":
            return self._find_douban_season(title), None
        want = {"show": "tv", "movie": "movie"}.get(title["kind"])
        names = [title["title"], title["alt"]]
        chosen, details = None, None
        if title["title"]:
            suggested = self.douban.suggest(title["title"])
            chosen = libmeta.pick(suggested, names, title["year"], want)
            if chosen is None and suggested:
                # subject_suggest 只给几个最热的（「龙」给的是「欢迎来龙餐馆」）：再用手机版的搜索找一次。
                chosen = libmeta.pick(self.douban.search(title["title"]), names, title["year"], want)
            if chosen is None:
                for variant in _censored_cjk_variants(title["title"]):
                    alt_suggested = self.douban.suggest(variant)
                    chosen = libmeta.pick(alt_suggested, names, title["year"], want)
                    if chosen is None and alt_suggested:
                        chosen = libmeta.pick(self.douban.search(variant), names, title["year"], want)
                    if chosen is not None:
                        break
        if chosen is None and title["alt"] and libmeta.norm(title["alt"]) != libmeta.norm(title["title"]):
            candidates = self.douban.suggest(title["alt"])
            chosen = libmeta.pick(candidates, names, title["year"], want)
            near = [c for c in candidates if (not want or c["type"] == want) and c["year"] == title["year"]]
            if chosen is None and title["year"] and len({c["id"] for c in near}) == 1:
                # 英文名查出来、年份和种类都对的只有一个：它的又名里有这个英文名才认。
                found = self.douban.details(near[0]["id"])
                aka = {libmeta.norm(a) for a in [found.get("title"), found.get("original"), *found.get("aka", [])]}
                if libmeta.norm(title["alt"]) in aka:
                    chosen, details = near[0], found
        return chosen, details

    def _find_douban_season(self, title: dict) -> dict | None:
        """一季：豆瓣上叫「剧名 第3季」或「剧名 第三季」（第一季也可能就叫剧名）。按「剧名 第N季」找，名字完全一样
        才认；季的年份（各季的文件夹里写着时）也要一样。"""
        n = title["season"]
        # 剧名：这部剧在豆瓣上对上的名字（「风骚律师 第一季」去掉季），再是文件名里的（中文的那一半：
        # 「绝命毒师 Breaking Bad」→「绝命毒师」），都试。
        show = self.meta.get(title["key"].rsplit("-", 1)[0]) or {}
        bases = []
        if show.get("state") == "matched" and show.get("title"):
            bases.append(clean_title(_SEASON_WORD.sub(" ", show["title"])))
        bases += [_split_scripts(title["title"])[0], title["title"]]
        bases = [b for i, b in enumerate(bases) if b and b not in bases[:i]]
        names = []
        for name in bases:
            names += [f"{name} 第{n}季", f"{name} 第{_cn_digits(n)}季", f"{name}第{n}季", f"{name}第{_cn_digits(n)}季"]
            if n == 1:
                names.append(name)
        if title["alt"]:
            names += [f"{title['alt']} Season {n}", f"{title['alt']} 第{n}季"]
        for name in bases:
            query = f"{name} 第{n}季"
            suggested = self.douban.suggest(query)
            chosen = libmeta.pick(suggested, names, title["year"], "tv")
            if chosen is None:
                chosen = libmeta.pick(self.douban.search(query), names, title["year"], "tv")
            if chosen is not None:
                return chosen
        return None

    def _save_match(self, key: str, chosen: dict, query: str, manual: bool, details: dict | None = None,
                    douban_skipped: bool = False) -> dict:
        """认定一个条目（豆瓣的，或 src = "tmdb" 的）：取详细资料（被拦、出错时先用搜索结果里的，标 partial，以后补）
        和海报，存下。douban_skipped：当时豆瓣拦着才用的 TMDB（过几天再问豆瓣）。"""
        if chosen.get("src") == "tmdb":
            return self._save_tmdb(key, chosen, query, manual, details, douban_skipped)
        if details is None:
            try:
                details = self.douban.details(chosen["id"])
            except (libmeta.Blocked, libmeta.Failed):
                details = None
        partial = details is None or details.get("id") != chosen["id"]
        if partial:
            details = {"id": chosen["id"], "title": chosen.get("title"), "original": chosen.get("sub_title"),
                       "year": chosen.get("year"), "type": chosen.get("type"), "episodes": chosen.get("episodes"),
                       "img": libmeta.poster_url(chosen.get("img") or "")}
        elif not details.get("img") and chosen.get("img"):
            details = dict(details, img=libmeta.poster_url(chosen["img"]))
        entry = libmeta.entry_of(details, query, manual, self.clock(), partial)
        entry["poster"] = self._poster(entry)
        self.meta.put(key, entry)
        return entry

    def _save_tmdb(self, key: str, chosen: dict, query: str, manual: bool, details: dict | None,
                   douban_skipped: bool) -> dict:
        if details is None:
            try:
                details = self.tmdb.details(chosen["type"], chosen["tid"])
            except libmeta.Failed:
                details = None
        partial = details is None or details.get("id") != chosen["tid"]
        if partial:
            details = {"id": chosen["tid"], "src": "tmdb", "title": chosen.get("title"),
                       "original": chosen.get("sub_title"), "year": chosen.get("year"), "type": chosen.get("type"),
                       "img": chosen.get("img") or ""}
        elif not details.get("img") and chosen.get("img"):
            details = dict(details, img=chosen["img"])
        entry = libmeta.entry_of(details, query, manual, self.clock(), partial)
        if douban_skipped and not manual:
            entry["douban_skipped"] = True
        entry["poster"] = self._poster(entry)
        self.meta.put(key, entry)
        return entry

    def _complete(self, key: str, entry: dict) -> dict:
        """补（或重新取）一个对上了的条目的详细资料和海报（豆瓣的找豆瓣、TMDB 的找 TMDB）；手动的、自动的标记照旧。
        被拦、出错时抛出去，存的不动。"""
        if entry.get("src") == "tmdb":
            details = self.tmdb.details(entry.get("type") or "", entry["id"])
        else:
            details = self.douban.details(entry["id"])
        fresh = libmeta.entry_of(details, entry.get("q") or "", bool(entry.get("manual")), self.clock())
        if entry.get("douban_skipped"):
            fresh["douban_skipped"] = True
        if not fresh.get("img") and entry.get("img"):
            fresh["img"] = entry["img"]
        fresh["poster"] = self._poster(fresh, entry.get("poster") or "")
        self.meta.put(key, fresh)
        return fresh

    def _poster(self, entry: dict, have: str = "") -> str:
        """海报取一次存进 library-art/（豆瓣的 douban-<id>.jpg，TMDB 的 tmdb-tv-<id>.jpg）；已经有了不再取。
        取不到 ""（以后要时再取）。"""
        if have and _POSTER_FILE.match(have) and (self.art_dir / have).is_file():
            return have
        url = entry.get("img") or ""
        tmdb = entry.get("src") == "tmdb"
        if tmdb and entry.get("type") not in ("tv", "movie"):
            return ""
        stem = f"tmdb-{entry.get('type')}-{entry.get('id')}" if tmdb else f"douban-{entry.get('id')}"
        if not url or not self.online() or not re.fullmatch(r"\d{1,10}" if tmdb else r"\d{1,12}", str(entry.get("id") or "")):
            return ""
        for ext in ("jpg", "png", "webp"):
            name = f"{stem}.{ext}"
            if (self.art_dir / name).is_file():
                return name
        try:
            kind, data = self.tmdb.image(url) if tmdb else self.douban.image(url)
        except (libmeta.Blocked, libmeta.Failed):
            return ""
        name = f"{stem}.{kind}"
        try:
            self.art_dir.mkdir(parents=True, exist_ok=True)
            tmp = self.art_dir / (name + ".tmp")
            tmp.write_bytes(data)
            os.replace(tmp, self.art_dir / name)
            self._prune_art()
        except OSError:
            return ""
        return name

    def run_meta(self, sleep=time.sleep) -> None:
        """后台：扫描完了（或每 META_TICK_S）把要查的一部一部查完，每部之间歇 META_GAP_S。"""
        self._meta_wake.wait(META_START_S)
        while True:
            self._meta_wake.clear()
            try:
                while self.meta_step():
                    sleep(META_GAP_S)
            except Exception as error:  # noqa: BLE001 —— 后台线程不能悄悄死
                self.log(f"片库资料出错：{type(error).__name__}")
            self._meta_wake.wait(META_TICK_S)

    # 管理员：搜、选、不匹配、重新取。

    def _title_of(self, key) -> dict | None:
        if not isinstance(key, str) or not _META_KEY.match(key):
            return None
        return self.titles().get(key)

    def search(self, query) -> dict:
        """GET /api/admin/library/douban?q=：豆瓣的候选，填了 TMDB 的密钥时后面跟着 TMDB 的（剧、电影各搜一次，
        交错排）；每个候选标着来源（src）。小图经中转取。一边没查成时 notes 里说一句，两边都没查成才算出错。"""
        if not self.online():
            return {"ok": False, "error": "在线资料关着（在片库上面打开）"}
        query = " ".join(str(query or "").split())[:libmeta.QUERY_MAX]
        if not query:
            return {"ok": False, "error": "写一个片名"}
        notes, rows = [], []
        try:
            found = self.douban.suggest(query)
            if not found:
                fallbacks = []
                cleaned = clean_title(query)
                if cleaned and cleaned != query:
                    fallbacks.append(cleaned)
                for variant in _censored_cjk_variants(cleaned or query):
                    if variant not in fallbacks:
                        fallbacks.append(variant)
                for alt_q in fallbacks:
                    found = self.douban.suggest(alt_q)
                    if found:
                        break
        except libmeta.Blocked:
            found, douban_error = [], "豆瓣暂时不让查了，过一个小时再试"
        except libmeta.Failed as error:
            found, douban_error = [], str(error)
        else:
            douban_error = ""
        rows += [{"id": c["id"], "src": "douban", "title": c["title"], "sub_title": c["sub_title"], "year": c["year"],
                  "type": c["type"], "episodes": c["episodes"],
                  "thumb": f"api/admin/library/douban/thumb/{c['id']}" if c["img"] else ""} for c in found]
        tmdb_error = ""
        if self.tmdb.configured():
            lists = []
            for kind in ("tv", "movie"):
                try:
                    lists.append(self.tmdb.search(query, kind))
                except libmeta.Failed as error:
                    tmdb_error = str(error)
                    break
            mixed = [c for pair in zip(*[lst + [None] * (libmeta.CANDIDATES_MAX - len(lst)) for lst in lists])
                     for c in pair if c is not None][:libmeta.CANDIDATES_MAX] if lists else []
            rows += [{"id": c["id"], "src": "tmdb", "title": c["title"], "sub_title": c["sub_title"], "year": c["year"],
                      "type": c["type"], "episodes": None,
                      "thumb": f"api/admin/library/tmdb/thumb/{c['type']}-{c['tid']}" if c["img"] else ""}
                     for c in mixed]
        if douban_error and (tmdb_error or not self.tmdb.configured()):
            return {"ok": False, "error": douban_error + ("；" + tmdb_error if tmdb_error else "")}
        if douban_error:
            notes.append(douban_error + "，下面只有 TMDB 的")
        if tmdb_error:
            notes.append(tmdb_error + "，下面只有豆瓣的")
        return {"ok": True, "candidates": rows, "notes": notes, "tmdb": self.tmdb.configured()}

    def match(self, key, did) -> dict:
        """管理员选了一个豆瓣的条目（手动的，自动的从不盖掉它）。"""
        title = self._title_of(key)
        if title is None:
            return {"ok": False, "error": "片库里没有这部片子（刷新一下）"}
        if not self.online():
            return {"ok": False, "error": "在线资料关着（在片库上面打开）"}
        did = str(did or "")
        picked = libmeta.tmdb_pick_id(did)
        if picked is not None:
            return self._match_tmdb(key, title, did, picked)
        if not re.fullmatch(r"\d{1,12}", did):
            return {"ok": False, "error": "请求格式不对"}
        chosen = self.douban.seen(did) or {"id": did}
        with self._meta_lock:
            try:
                details = self.douban.details(did)
            except (libmeta.Blocked, libmeta.Failed) as error:
                if not chosen.get("title"):
                    return {"ok": False, "error": str(error) if isinstance(error, libmeta.Failed)
                            else "豆瓣暂时不让查了，过一个小时再试"}
                details = None
            entry = self._save_match(key, chosen, self._query(title), manual=True, details=details)
            self._meta_failed.pop(key, None)
            try:
                self._meta_priority.remove(key)
            except ValueError:
                pass
        self.log(f"片库「{title['title']}」手动对上了豆瓣的「{entry.get('title')}」")
        art = self._meta_art_url(key, entry) if (entry.get("poster") or entry.get("img")) else ""
        return {"ok": True, "key": key, "meta": libmeta.public(entry), "art": art}

    def _match_tmdb(self, key: str, title: dict, did: str, picked: tuple[str, str]) -> dict:
        """管理员选了一个 TMDB 的候选（「tmdb:tv:<编号>」）。"""
        if not self.tmdb.configured():
            return {"ok": False, "error": "还没填 TMDB 的密钥"}
        kind, tid = picked
        chosen = self.tmdb.seen(did) or {"id": did, "tid": tid, "type": kind, "src": "tmdb"}
        with self._meta_lock:
            try:
                details = self.tmdb.details(kind, tid)
            except libmeta.Failed as error:
                if not chosen.get("title"):
                    return {"ok": False, "error": str(error)}
                details = None
            entry = self._save_match(key, chosen, self._query(title), manual=True, details=details)
            self._meta_failed.pop(key, None)
            try:
                self._meta_priority.remove(key)
            except ValueError:
                pass
        self.log(f"片库「{title['title']}」手动对上了 TMDB 的「{entry.get('title')}」")
        art = self._meta_art_url(key, entry) if (entry.get("poster") or entry.get("img")) else ""
        return {"ok": True, "key": key, "meta": libmeta.public(entry), "art": art}

    def unmatch(self, key) -> dict:
        """「不匹配」：不用豆瓣的资料，自动的也不再查这部。"""
        title = self._title_of(key)
        if title is None:
            return {"ok": False, "error": "片库里没有这部片子（刷新一下）"}
        with self._meta_lock:
            self._meta_failed.pop(key, None)
            try:
                self._meta_priority.remove(key)
            except ValueError:
                pass
        self.meta.put(key, {"state": "none", "manual": True, "q": self._query(title), "at": int(self.clock())})
        return {"ok": True, "key": key, "meta": libmeta.public(self.meta.get(key))}

    def refresh(self, key) -> dict:
        """重新取一部：对上了的重新取详细资料和海报；没对上的（包括「不匹配」）按片名重新自动找一次。"""
        title = self._title_of(key)
        if title is None:
            return {"ok": False, "error": "片库里没有这部片子（刷新一下）"}
        if not self.online():
            return {"ok": False, "error": "在线资料关着（在片库上面打开）"}
        entry = self.meta.get(key)
        if not entry or entry.get("state") != "matched":
            self.meta.drop(key)
        self._meta_failed.pop(key, None)
        try:
            entry = self._lookup(key, title, force=True)
        except libmeta.Blocked:
            return {"ok": False, "error": "豆瓣暂时不让查了，过一个小时再试"}
        except libmeta.Failed as error:
            return {"ok": False, "error": str(error)}
        return {"ok": True, "meta": libmeta.public(entry)}

    def serve_meta_art(self, handler, key: str) -> None:
        """GET /api/library/meta-art/<键>：存下来的豆瓣海报；文件没了（缓存满了删掉的）在线资料开着时再取一次。"""
        entry = self.meta.get(key) if _META_KEY.match(key or "") else None
        if not entry or entry.get("state") != "matched":
            handler._send(404, b"", "text/plain; charset=utf-8", {"Cache-Control": "private, max-age=600"})
            return
        name = entry.get("poster") or ""
        if not (_POSTER_FILE.match(name) and (self.art_dir / name).is_file()):
            name = self._poster(entry)
            if not name:
                handler._send(404, b"", "text/plain; charset=utf-8", {"Cache-Control": "private, max-age=600"})
                return
            self.meta.put(key, dict(entry, poster=name))
        try:
            data = (self.art_dir / name).read_bytes()
        except OSError:
            handler._send(404, b"", "text/plain; charset=utf-8", {"Cache-Control": "private, max-age=600"})
            return
        handler._send(200, data, IMAGE_TYPES["." + name.rsplit(".", 1)[1]], {"Cache-Control": "private, max-age=86400"})

    def serve_thumb(self, handler, did: str) -> None:
        """GET /api/admin/library/douban/thumb/<豆瓣 id>：搜索结果里候选的小图（只认刚搜到的，内存里缓存）。"""
        found = self.douban.thumb(did) if self.online() else None
        if found is None:
            handler._send(404, b"", "text/plain; charset=utf-8", {"Cache-Control": "no-store"})
            return
        kind, data = found
        handler._send(200, data, IMAGE_TYPES["." + kind], {"Cache-Control": "private, max-age=3600"})

    def serve_tmdb_thumb(self, handler, kind: str, tid: str) -> None:
        """GET /api/admin/library/tmdb/thumb/<tv|movie>-<编号>：TMDB 候选的小图（只认刚搜到的）。"""
        found = self.tmdb.thumb(f"tmdb:{kind}:{tid}") if self.online() else None
        if found is None:
            handler._send(404, b"", "text/plain; charset=utf-8", {"Cache-Control": "no-store"})
            return
        image, data = found
        handler._send(200, data, IMAGE_TYPES["." + image], {"Cache-Control": "private, max-age=3600"})

    # ---- 管理员：加、删、扫描 ----

    def add(self, body: dict) -> dict:
        kind = body.get("kind")
        name = " ".join(str(body.get("name") or "").split())[:NAME_MAX]
        src: dict = {"id": secrets.token_hex(4), "kind": kind, "added_at": int(self.clock()), "last_scan": 0,
                     "ok": None, "error": "", "note": ""}
        if kind == "local":
            raw = body.get("path") if isinstance(body.get("path"), str) else ""
            path = os.path.expanduser(raw.strip())
            if not path or not os.path.isabs(path) or len(path) > URL_MAX or "\0" in path:
                return {"ok": False, "error": "填文件夹的完整路径，例如 /Users/你/Movies"}
            path = os.path.realpath(path)
            if path == os.path.realpath(os.sep):
                return {"ok": False, "error": "不能用整个磁盘，选一个放视频的文件夹"}
            if not os.path.isdir(path):
                return {"ok": False, "error": "这个文件夹不存在"}
            src.update(path=path, name=name or os.path.basename(path) or "本机文件夹")
            same = lambda s: s.get("kind") == "local" and s.get("path") == path  # noqa: E731
        elif kind == "webdav":
            url = body.get("url").strip() if isinstance(body.get("url"), str) else ""
            user = body.get("user") if isinstance(body.get("user"), str) else ""
            password = body.get("password") if isinstance(body.get("password"), str) else ""
            parsed = urllib.parse.urlsplit(url)
            if parsed.scheme not in ("http", "https") or not parsed.hostname or len(url) > URL_MAX \
                    or any(c in url for c in " \n\r\t"):
                return {"ok": False, "error": "地址要以 http:// 或 https:// 开头，例如 http://127.0.0.1:5244/dav"}
            if parsed.username or parsed.password:
                return {"ok": False, "error": "用户名和密码分开填，不要写在地址里"}
            if len(user) > 120 or len(password) > 200 or any(c in user + password for c in "\n\r\0"):
                return {"ok": False, "error": "用户名或密码太长"}
            src.update(url=url, user=user.strip(), password=password,
                       name=name or (parsed.hostname or "网盘")[:NAME_MAX])
            same = lambda s: s.get("kind") == "webdav" and s.get("url", "").rstrip("/") == url.rstrip("/") \
                and s.get("user") == src["user"]  # noqa: E731
        else:
            return {"ok": False, "error": "请求格式不对"}
        with _LOCK:
            sources = self._load_sources()
            if any(same(s) for s in sources):
                return {"ok": False, "error": "已经加过这个来源了"}
            if len(sources) >= SOURCES_MAX:
                return {"ok": False, "error": f"最多 {SOURCES_MAX} 个来源"}
        # 先试一下连得上（网盘：PROPFIND 要回 207），连不上不存。
        problem = self._source(src).check()
        if problem:
            return {"ok": False, "error": problem}
        with _LOCK:
            sources = self._load_sources()
            if any(same(s) for s in sources):
                return {"ok": False, "error": "已经加过这个来源了"}
            sources.append(src)
            self._save_sources(sources)
        self.log(f"片库加了来源「{src['name']}」（{'网盘' if kind == 'webdav' else '本机文件夹'}）")
        self.scan(src["id"])
        return {"ok": True, "source": self._public_source(src, 0)}

    def remove(self, sid: str, managed: bool = False) -> dict:
        """删一个来源（索引里它的条目、缓存的海报一起）。网盘组件的来源只有 managed=True（clouddrive.py
        停用组件时）才删得掉。"""
        with _LOCK:
            sources = self._load_sources()
            found = next((s for s in sources if s["id"] == sid), None)
            if found is None:
                return {"ok": False, "error": "没有这个来源"}
            if found.get("managed") == MANAGED and not managed:
                return {"ok": False, "error": MANAGED_NOTE}
            self._save_sources([s for s in sources if s["id"] != sid])
            gone = [i for i, item in self._items.items() if item["source"] == sid]
            for iid in gone:
                del self._items[iid]
            self._save_index()
            if sid in self._queue:
                self._queue.remove(sid)
        for cached in self.art_dir.glob(f"{sid}-*") if self.art_dir.is_dir() else ():
            try:
                cached.unlink()
            except OSError:
                pass
        self.cache.prune()
        self.full.prune()
        self.log(f"片库删了来源「{found.get('name')}」（{len(gone)} 个视频）")
        return {"ok": True, "name": found.get("name") or ""}

    def managed(self) -> dict | None:
        found = next((s for s in self._load_sources() if s.get("managed") == MANAGED), None)
        return dict(found) if found is not None else None

    def ensure_managed(self, url: str, user: str, password: str) -> str:
        """网盘组件在跑：有「网盘」来源就把地址、用户名、密码对上（端口换了、密码重设了），没有就加一个并扫描。
        不先试连（组件刚起、还没加网盘时 PROPFIND 本来就会出错）。返回 "added" / "updated" / "same"。"""
        was_bad = False
        stale_pv = False
        with _LOCK:
            sources = self._load_sources()
            found = next((s for s in sources if s.get("managed") == MANAGED), None)
            if found is not None:
                if (found.get("url"), found.get("user"), found.get("password")) == (url, user, password):
                    return "same"
                was_bad = found.get("ok") is False or bool(found.get("error"))
                stale_pv = any(item.get("source") == found["id"] and item.get("pv") != PARSE_VERSION
                               for item in self._items.values())
                found.update(url=url, user=user, password=password)
                if was_bad:
                    found.update(ok=None, error="")
                self._save_sources(sources)
                changed = "updated"
            else:
                src = {"id": secrets.token_hex(4), "kind": "webdav", "managed": MANAGED, "name": MANAGED_NAME,
                       "url": url, "user": user, "password": password, "added_at": int(self.clock()),
                       "last_scan": 0, "ok": None, "error": "", "note": ""}
                sources.append(src)
                self._save_sources(sources)
                changed = "added"
        if changed == "added":
            self.log("片库加了网盘组件的来源「网盘」")
            self.scan(src["id"])
        else:
            self.log("片库「网盘」的地址或密码跟着网盘组件改了")
            if was_bad or stale_pv:
                self.scan(found["id"])
        return changed

    def drop_managed(self) -> bool:
        """网盘组件停用了（或卸掉了）：去掉「网盘」来源和它的条目。"""
        found = self.managed()
        if found is None:
            return False
        return bool(self.remove(found["id"], managed=True).get("ok"))

    def scan(self, sid: str | None = None, again: bool = False) -> dict:
        """排上扫描（sid 为空是全部来源），后台一个一个扫。正在扫的来源一般不再排；again：来源里刚变了东西
        （加了网盘、用户点了扫描），正在扫的那一轮可能已经列过那些目录了，扫完再扫一轮。"""
        sources = self._load_sources()
        wanted = [s["id"] for s in sources if sid is None or s["id"] == sid]
        if sid is not None and not wanted:
            return {"ok": False, "error": "没有这个来源"}
        if not wanted:
            return {"ok": False, "error": "还没有片库来源"}
        with _LOCK:
            for one in wanted:
                if one not in self._queue and (again or not (self._status["running"] and self._status["source"] == one)):
                    self._queue.append(one)
            start = self.background and (self._worker is None or not self._worker.is_alive())
            if start:
                self._worker = threading.Thread(target=self._drain, name="library-scan", daemon=True)
                self._worker.start()
        if not self.background:
            self._drain()
        return {"ok": True, "scan": self.status()}

    def _drain(self) -> None:
        while True:
            with _LOCK:
                if not self._queue:
                    if self.background:
                        self._worker = None
                    return
                sid = self._queue.popleft()
            try:
                self.scan_now(sid)
            except Exception as error:  # noqa: BLE001 —— 后台线程不能悄悄死
                self.log(f"片库扫描出错：{type(error).__name__}")
                with _LOCK:
                    self._status.update(running=False, error="扫描出错了")

    # ---- 扫描 ----

    def _sleep(self, source) -> None:
        if self.pace and source.pace_s:
            time.sleep(source.pace_s)

    def walk(self, source, refresh: Callable[[str], None] | None = None,
             roots: list[str] | None = None) -> tuple[list[Entry], bool]:
        """一层一层（广度优先）走一遍：(文件, 是不是到了上限)。根列不出来抛 LibraryError。refresh：列一个目录之前
        先叫它刷新这个目录（网盘组件的来源，见 refresh_dir）；刷新不了就照旧列。roots：只扫指定子目录，空或 None 扫根目录。"""
        files: list[Entry] = []
        clean_roots = [r.strip("/") for r in (roots or []) if isinstance(r, str) and r.strip("/")]
        queue: deque[tuple[str, int]] = deque([(r, 0) for r in clean_roots]) if clean_roots else deque([("", 0)])
        walked = skipped = 0
        truncated = False
        root_ok = False
        last_root_error: LibraryError | None = None
        while queue and not truncated:
            rel, depth = queue.popleft()
            if refresh is not None:
                try:
                    refresh(rel)
                except Exception:  # noqa: BLE001 —— 刷新不了就读组件缓存着的列表（可能旧一点）
                    pass
            try:
                listing = source.list_dir(rel)
                if depth == 0:
                    root_ok = True
            except LibraryError as error:
                if not rel:
                    raise
                if depth == 0 and clean_roots:
                    last_root_error = error
                skipped += 1
                if skipped > SKIPPED_DIRS_MAX:
                    raise
                continue
            for entry in sorted(listing, key=lambda e: e.name):
                walked += 1
                if walked > WALK_MAX:
                    truncated = True
                    break
                if entry.is_dir:
                    if depth + 1 < DEPTH_MAX:
                        queue.append((entry.rel, depth + 1))
                else:
                    files.append(entry)
            with _LOCK:
                self._status["walked"] = walked
            self._sleep(source)
        if clean_roots and not root_ok and last_root_error is not None:
            raise last_root_error
        return files, truncated

    @staticmethod
    def _poster_of(entry: Entry, here: dict[str, Entry], above: dict[str, Entry], episode: bool = False) -> str:
        """视频旁边的海报：<名字>-poster、<名字>、<名字>-thumb、poster、folder、cover；季的文件夹再看上一层。
        剧集的 <名字>、<名字>-thumb 是这一集的封面（_thumb_of），不当剧的海报。"""
        stem = os.path.splitext(entry.name)[0].casefold()
        own = (f"{stem}-poster",) if episode else (f"{stem}-poster", stem, f"{stem}-thumb")
        for base in (*own, "poster", "folder", "cover"):
            for ext in IMAGE_TYPES:
                found = here.get(base + ext)
                if found is not None and found.size <= ART_MAX:
                    return found.rel
        for base in ("poster", "folder", "cover"):
            for ext in IMAGE_TYPES:
                found = above.get(base + ext)
                if found is not None and found.size <= ART_MAX:
                    return found.rel
        return ""

    @staticmethod
    def _thumb_of(entry: Entry, here: dict[str, Entry]) -> str:
        """剧集旁边这一集自己的封面（Kodi 的叫法）：<名字>-thumb、<名字>（.jpg / .png / .webp）。文件夹的 poster、folder
        是整部剧的，不算。只记路径，扫描时不取。"""
        stem = os.path.splitext(entry.name)[0].casefold()
        for base in (f"{stem}-thumb", stem):
            for ext in IMAGE_TYPES:
                found = here.get(base + ext)
                if found is not None and found.size <= ART_MAX:
                    return found.rel
        return ""

    def build(self, sid: str, source, files: list[Entry], old: dict[str, dict]) -> list[dict]:
        """文件 → 条目。大小和修改时间都没变的照旧用（不再读 .nfo）；海报、分集封面每次按目录重新找（不用取）。"""
        by_dir: dict[str, dict[str, Entry]] = {}
        for entry in files:
            by_dir.setdefault(entry.rel.rpartition("/")[0], {})[entry.name.casefold()] = entry
        videos_in: dict[str, int] = {}
        main_videos_in: dict[str, int] = {}
        for entry in files:
            if _ext(entry.name) in VIDEO_TYPES:
                folder = entry.rel.rpartition("/")[0]
                videos_in[folder] = videos_in.get(folder, 0) + 1
                if not _EXTRA.search(os.path.splitext(entry.name)[0]):
                    main_videos_in[folder] = main_videos_in.get(folder, 0) + 1
        sub_dirs: dict[str, list[dict[str, Entry]]] = {}
        for d, entries in by_dir.items():
            if not d:
                continue
            parent, _, base = d.rpartition("/")
            if base.casefold() in _SUB_DIRS:
                sub_dirs.setdefault(parent, []).append(entries)
        nfo_budget = NFO_PER_SCAN if source.kind == "webdav" else 1 << 30
        now = int(self.clock())
        items = []
        for entry in files:
            ext = _ext(entry.name)
            stem = os.path.splitext(entry.name)[0]
            if ext not in VIDEO_TYPES or _EXTRA.search(stem):
                continue
            folder = entry.rel.rpartition("/")[0]
            here = by_dir.get(folder, {})
            iid = item_id(sid, entry.rel)
            subs = self._sidecars(entry, here, single_video=main_videos_in.get(folder, 0) == 1,
                                  sub_dirs=sub_dirs.get(folder))
            previous = old.get(iid)
            same = previous is not None and previous.get("size") == entry.size and previous.get("mtime") == entry.mtime
            if same and previous.get("pv") == PARSE_VERSION:
                items.append(dict(previous, subs=subs, playable=ext in VIDEO_TYPES))
                continue
            found = parse_name(entry.rel)
            nfo = here.get(stem.casefold() + ".nfo")
            if nfo is None and found["kind"] != "episode" and videos_in.get(folder) == 1:
                nfo = here.get("movie.nfo")
            meta = {}
            if nfo is not None and nfo.size <= NFO_MAX and nfo_budget > 0:
                nfo_budget -= 1
                meta = parse_nfo(source.read_small(nfo.rel, NFO_MAX) or b"")
            if meta.get("kind") == "movie" and found["kind"] != "episode":
                found["kind"] = "movie"
            if meta.get("kind") == "episode" and found["kind"] != "episode":
                found.update(kind="episode", show=meta.get("show") or found["title"], episode=meta.get("episode"))
            for key in ("title", "year", "plot"):
                if meta.get(key):
                    found[key] = meta[key]
            if found["kind"] == "episode":
                found["show"] = meta.get("show") or found["show"]
                found["season"] = meta.get("season") or found["season"]
                found["episode"] = meta.get("episode") or found["episode"]
            row = {"id": iid, "source": sid, "path": entry.rel, "title": found["title"] or stem,
                   "year": found.get("year"), "kind": found["kind"], "show": found.get("show") or "",
                   "season": found.get("season"), "episode": found.get("episode"), "alt": found.get("alt") or "",
                   "plot": found.get("plot") or "", "size": entry.size, "mtime": entry.mtime, "ext": ext,
                   "playable": ext in VIDEO_TYPES, "poster": "", "subs": subs, "pv": PARSE_VERSION,
                   "added": (previous or {}).get("added") or now}
            # .nfo 里写了片名 / 剧名的：本地的比豆瓣的优先（libmeta 的资料只补没有的）。
            if meta.get("title") and found["kind"] != "episode":
                row["nfo"] = True
            if meta.get("show"):
                row["nfo_show"] = True
            if same and isinstance(previous.get("media"), dict):
                row["media"] = previous["media"]          # 只是解析的写法改了：探测的结果照旧用
            items.append(row)
        regroup(items)
        # 管理员手动归集过的：盖在自动识别的结果上（扫描从不盖掉手动的）。
        assigned = self._load_assign()
        for row in items:
            if row["id"] in assigned:
                self._apply_assign(row, assigned[row["id"]])
            else:
                row.pop("assigned", None)
        # 海报、分集封面每次按目录重新找（不用取），按合起来以后的种类：剧集旁边的 <名字>.jpg 是这一集的封面。
        for row in items:
            folder = row["path"].rpartition("/")[0]
            here = by_dir.get(folder, {})
            above = by_dir.get(folder.rpartition("/")[0], {}) if folder else {}
            entry = here[row["path"].rpartition("/")[2].casefold()]
            episode = row["kind"] == "episode"
            row["poster"] = self._poster_of(entry, here, above, episode)
            row["thumb"] = self._thumb_of(entry, here) if episode else ""
        return items

    @staticmethod
    def _sidecars(entry: Entry, here: dict[str, Entry], single_video: bool = False,
                  sub_dirs: list[dict[str, Entry]] | None = None) -> list[str]:
        """视频旁边的字幕文件：<名字>.srt / .ass / .ssa / .vtt，或者名字后面再带一段（<名字>.zh.srt、<名字>.简体.ass）。
        文件夹里只有这一部视频时，同目录下其他名字的字幕文件（如 chs.ass、中文特效.srt）也一并挂上。
        同时检查同级 Subs/、Subtitles/（不区分大小写）子目录中匹配文件名的字幕（单视频目录则全部挂上）。
        只记路径，扫描时不读。"""
        stem = os.path.splitext(entry.name)[0].casefold()

        def _matches(name: str) -> bool:
            return os.path.splitext(name)[0] == stem or name.startswith(stem + ".")

        same_matched: list[str] = []
        same_extra: list[str] = []
        for name, e in here.items():
            if _ext(name) not in SIDE_SUBS or e.size > SUB_FILE_MAX:
                continue
            if _matches(name):
                same_matched.append(e.rel)
            elif single_video:
                same_extra.append(e.rel)
        sub_matched: list[str] = []
        sub_extra: list[str] = []
        for sub_here in sub_dirs or ():
            for name, e in sub_here.items():
                if _ext(name) not in SIDE_SUBS or e.size > SUB_FILE_MAX:
                    continue
                if _matches(name):
                    sub_matched.append(e.rel)
                elif single_video:
                    sub_extra.append(e.rel)
        found: list[str] = []
        seen: set[str] = set()
        for group in (same_matched, same_extra, sub_matched, sub_extra):
            for rel in sorted(group):
                if rel not in seen:
                    seen.add(rel)
                    found.append(rel)
                    if len(found) >= SIDE_SUBS_MAX:
                        return found
        return found

    def _carry_meta(self, old: dict[str, dict], items: list[dict]) -> None:
        """扫描后剧名变了（识别的规则改了、文件夹改了名）：旧剧名下的资料（对上的、手动「不匹配」的）搬到新剧名下，
        新剧名还没有资料时才搬，手动的先搬；旧的那部只有一季、新的有好几季时搬到那一季上（「绝命毒师S02 Breaking Bad」
        对上的「绝命毒师 第二季」→ 绝命毒师的第 2 季）。搬过去的照新片名记 q，后台不会再按新片名重查、盖掉它。
        电影按条目 id 记，不会变。"""
        moves: dict[str, dict[str, set]] = {}
        for item in items:
            before = old.get(item["id"])
            if before is None or before.get("kind") != "episode" or item["kind"] != "episode":
                continue
            was, now = self.meta_key(before), self.meta_key(item)
            if was != now:
                moves.setdefault(was, {}).setdefault(now, set()).add(int(item.get("season") or 1))
        if not moves:
            return
        titles = self.titles()
        entries = self.meta.all()
        rank = lambda key: (not entries[key].get("manual"), key)
        for was in sorted((k for k in moves if k in entries), key=rank):
            if len(moves[was]) != 1 or entries[was].get("state") not in ("matched", "none"):
                continue                            # 一部拆成了好几部：不知道归谁
            now, seasons = next(iter(moves[was].items()))
            target = f"{now}-{next(iter(seasons))}" if len(seasons) == 1 and f"{now}-{next(iter(seasons))}" in titles \
                else now
            pairs = [(was, target)] + [(k, f"{now}{k[len(was):]}") for k in entries if k.startswith(was + "-")]
            for source, dest in pairs:
                if dest in titles and dest not in self.meta.all():
                    self.meta.put(dest, dict(entries[source], q=self._query(titles[dest])))

    def scan_now(self, sid: str) -> dict:
        """现在扫一个来源（在调用的线程里）。走到一半出错时旧的条目照旧留着。"""
        src = next((s for s in self._load_sources() if s["id"] == sid), None)
        if src is None:
            return {"ok": False, "error": "没有这个来源"}
        if src.get("managed") == MANAGED and self.before_managed_scan is not None:
            try:
                self.before_managed_scan()
            except Exception:  # noqa: BLE001
                pass
            src = next((s for s in self._load_sources() if s["id"] == sid), src)
        name = src.get("name") or ""
        with _LOCK:
            self._status.update(running=True, source=sid, name=name, walked=0, videos=0, error="")
        source = self._source(src)
        try:
            files, truncated = self.walk(source, self.refresh_dir if src.get("managed") == MANAGED else None,
                                       roots=src.get("paths") or None)
            with _LOCK:
                old = {i: dict(item) for i, item in self._items.items() if item["source"] == sid}
                old_titles = set(self.titles().keys())
            items = self.build(sid, source, files, old)
        except LibraryError as error:
            reason = str(error)
            if src.get("managed") == MANAGED and reason == "网盘出错了（500）":
                # OpenList 里还没有挂任何网盘时 PROPFIND / 回答 500（storage not found）。
                reason = "还没有添加网盘：点「网盘」，再点「添加夸克」或「添加百度网盘」"
            self._update_source(sid, lambda s: s.update(last_scan=int(self.clock()), ok=False, error=reason))
            with _LOCK:
                self._status.update(running=False, error=f"「{name}」：{reason}", finished_at=int(self.clock()))
            self.log(f"片库「{name}」没扫成：{reason}")
            return {"ok": False, "error": reason}
        note = f"东西太多，只扫了前 {WALK_MAX} 个" if truncated else ""
        with _LOCK:
            if not any(s["id"] == sid for s in self._load_sources()):
                self._status.update(running=False)
                return {"ok": False, "error": "这个来源刚被删掉了"}
            for iid in [i for i, item in self._items.items() if item["source"] == sid]:
                del self._items[iid]
            for item in items:
                self._items[item["id"]] = item
            self._save_index()
            self._status.update(running=False, videos=len(items), error="", finished_at=int(self.clock()))
        self._update_source(sid, lambda s: s.update(last_scan=int(self.clock()), ok=True, error="", note=note,
                                                    count=len(items)))
        new_ids = {i["id"] for i in items if i["id"] not in old}
        fresh = len(new_ids)
        self._carry_meta(old, items)
        meta_entries = self.meta.all()
        after_titles = self.titles()
        new_title_keys = [k for k in after_titles if k not in old_titles]
        prio_keys = []
        seen_prio = set()
        for k in new_title_keys:
            if k not in seen_prio and (meta_entries.get(k) or {}).get("state") != "matched":
                seen_prio.add(k)
                prio_keys.append(k)
        for item in items:
            if item["id"] in new_ids:
                k = self.meta_key(item)
                if k not in seen_prio and (meta_entries.get(k) or {}).get("state") != "matched":
                    seen_prio.add(k)
                    prio_keys.append(k)
        if prio_keys:
            self.prioritize_meta(prio_keys)
        else:
            self._meta_wake.set()                  # 新加的片子去查在线资料（后台慢慢来）
        self.full.prune()                          # 不见了、变了的片子的整集缓存不留
        self.thumbs.prune()                        # 分集封面也是
        if any(i["kind"] == "episode" and (i["id"] not in old or (old[i["id"]].get("size"), old[i["id"]].get("mtime"))
                                           != (i["size"], i["mtime"])) for i in items):
            self.thumbs.wake()                     # 新的、变了的剧集去截封面（后台没人在看时）
        if src["kind"] == "webdav":
            # 新的、变了的网盘片子排上预热（后台没人在放时先把索引区读进缓存、探测一次）。
            changed = [i["id"] for i in items if i["id"] not in old
                       or (old[i["id"]].get("size"), old[i["id"]].get("mtime")) != (i["size"], i["mtime"])]
            if changed:
                with _LOCK:
                    self._warm_wanted.update(changed)
                self._warm_wake.set()
        self.log(f"片库「{name}」扫完了：{len(items)} 个视频（新的 {fresh} 个）" + (f"，{note}" if note else ""))
        if fresh > 0 and callable(self.on_new_items):
            try:
                self.on_new_items(name, fresh, len(items))
            except Exception:  # noqa: BLE001
                pass
        return {"ok": True, "count": len(items), "new": fresh, "added": fresh,
                "added_titles": len(new_title_keys), "prioritized": len(prio_keys), "note": note}

    # ---- 定时 ----

    def due(self) -> list[str]:
        now = self.clock()
        # 索引里还有按旧写法解析的条目（升级以后）的来源马上扫一遍，好让在线资料按新的片名查。
        stale = {i["source"] for i in self.items() if i.get("pv") != PARSE_VERSION}
        return [s["id"] for s in self._load_sources()
                if s["id"] in stale or now - (s.get("last_scan") or 0) >= self._every(s)]

    @staticmethod
    def _every(src: dict) -> float:
        if src.get("ok") is False:
            return RETRY_S
        return DAV_EVERY_S if src.get("kind") == "webdav" else EVERY_S

    def freshen(self) -> bool:
        """打开片库页时：上次扫描已经过了 OPEN_FRESH_S 的来源排上扫描（正在扫、已经排上的不重复排）。排了就 True。"""
        now = self.clock()
        queued = False
        for src in self._load_sources():
            if now - (src.get("last_scan") or 0) >= OPEN_FRESH_S:
                self.scan(src["id"])
                queued = True
        return queued

    def run_forever(self, sleep=time.sleep) -> None:
        sleep(START_DELAY_S)
        while True:
            try:
                for sid in self.due():
                    self.scan(sid)
            except Exception as error:  # noqa: BLE001
                self.log(f"片库定时扫描出错：{type(error).__name__}")
            sleep(TICK_S)

    # ---- 预热：新片第一次打开也快 ----

    def warm_blocked(self) -> str:
        """现在不该预热的原因（大白话）；能预热时空串。"""
        with _LOCK:
            if self._serving > 0 or self.clock() - self._served_at < WARM_QUIET_S:
                return "有人在放片库里的片子"
            if self._status["running"] or self._queue:
                return "在扫描"
        if self.full.busy():
            return "在缓存整集"
        if self.pre.busy():
            return "在预读"
        if self.thumbs.busy():
            return "在截分集封面"
        if self.watching is not None and self.watching():
            return "有人在看"
        return ""

    def _warm_tally(self, count: int) -> None:
        with _LOCK:
            self._warm_read += count

    # 预热的探测只数从网盘读的（_serve_cached 从缓存给的那部分不数）：一轮的 WARM_BUDGET 和日志说的是网盘的字节。
    _warm_tally.drive_only = True

    @staticmethod
    def _probed(item: dict) -> bool:
        media = item.get("media")
        return isinstance(media, dict) and media.get("v") == PROBE_VERSION and media.get("size") == item.get("size") \
            and media.get("mtime") == item.get("mtime")

    def warm_due(self) -> list[dict]:
        """要预热的条目（新的先）：扫描找到的新的、变了的网盘片子；中转刚起来时另外算上 WARM_NEW_S 内加进来、
        还没探测过的。本机文件夹的、来源没了的、失败了 WARM_TRIES 次的不算。"""
        remote = {s["id"] for s in self._load_sources() if s["kind"] == "webdav"}
        now = self.clock()
        with _LOCK:
            if not self._warm_seeded:
                self._warm_seeded = True
                self._warm_wanted.update(i["id"] for i in self._items.values() if i["source"] in remote
                                         and now - (i.get("added") or 0) < WARM_NEW_S and not self._probed(i))
            for iid in [i for i in self._warm_wanted
                        if i not in self._items or self._items[i]["source"] not in remote]:
                self._warm_wanted.discard(iid)
            due = [dict(self._items[i]) for i in self._warm_wanted
                   if int(self._items[i].get("size") or 0) > 0
                   and self._warm_tries.get(self._warm_key(self._items[i]), 0) < WARM_TRIES]
        return sorted(due, key=lambda i: (i.get("added") or 0, i.get("mtime") or 0), reverse=True)

    @staticmethod
    def _warm_key(item: dict) -> str:
        return IndexCache.key_of(item["id"], int(item.get("size") or 0), int(item.get("mtime") or 0))

    def warm_step(self) -> dict:
        """预热一轮（一个文件一个文件来，新的先）：每个文件把索引区读进缓存（_warm_one），再探测一次存进索引。
        有人在放、在看时不做，做到一半有人开始了就停下；一轮至多读 WARM_BUDGET；缓存不挤掉 WARM_KEEP_S 内用过的；
        网盘出错了停下、歇一会儿。返回 {"files": 预热好了几个, "bytes": 读了多少, "stopped": 为什么停下（做完了是空串）}。
        做了点什么时记一行日志（不带地址）。"""
        result = {"files": 0, "bytes": 0, "stopped": ""}
        if not self._warm_lock.acquire(blocking=False):
            return dict(result, stopped="已经在预热")
        try:
            if self.clock() < self._warm_after:
                return dict(result, stopped="网盘刚出过错，歇一会儿")
            why = self.warm_blocked()
            if why:
                return dict(result, stopped=why)
            failed = False
            for item in self.warm_due():
                left = WARM_BUDGET - result["bytes"]
                if left <= 0:
                    result["stopped"] = "这一轮读够了"
                    break
                if self.cache.room(WARM_KEEP_S) < self.cache.file_max:
                    result["stopped"] = "索引缓存快满了"
                    break
                try:
                    read, done = self._warm_one(item, left)
                except (urllib.error.HTTPError, LibraryError, OSError, ValueError) as error:
                    if isinstance(error, urllib.error.HTTPError):
                        error.close()
                    key = self._warm_key(item)
                    with _LOCK:
                        self._warm_tries[key] = self._warm_tries.get(key, 0) + 1
                    self._warm_backoff = min(WARM_BACKOFF_MAX_S, self._warm_backoff * 2 or WARM_BACKOFF_S)
                    self._warm_after = self.clock() + self._warm_backoff
                    result["stopped"] = str(error) if isinstance(error, LibraryError) else _dav_reason(error)
                    failed = True
                    break
                result["bytes"] += read
                if not done:
                    result["stopped"] = self.warm_blocked() or "这一轮读够了"
                    break
                result["files"] += 1
                with _LOCK:
                    self._warm_wanted.discard(item["id"])
            if not failed:
                self._warm_backoff = 0.0
        finally:
            self._warm_lock.release()
        if result["files"] or result["bytes"] or failed:
            line = f"片库预热：{result['files']} 个新片子，读了 {result['bytes'] // (1024 * 1024)} MB"
            self.log(line + (f"，停下了：{result['stopped']}" if result["stopped"] else ""))
        return result

    def _warm_one(self, item: dict, left: int) -> tuple[int, bool]:
        """预热一个网盘文件：缓存还缺的索引区（IndexCache.todo、MKV 的 Cues 看 cues_at）一段一段从网盘读，经 tee
        存进去（和 ffmpeg 读到时一样的存法、一样的上限）；再探测一次（media_of，读的多半已经在缓存里）。
        返回 (读了多少字节, 做完了没有)；有人开始放了、这一轮读够了时没做完（下一轮接着读）。网盘出错时抛。"""
        src = next((s for s in self._load_sources() if s["id"] == item["source"]), None)
        if src is None or src["kind"] != "webdav":
            return 0, True
        dav = self._source(src)
        iid, size, mtime, ext = item["id"], int(item["size"]), int(item.get("mtime") or 0), item.get("ext") or ""
        read = 0
        for _ in range(8):                          # 开头、MP4 的 moov / MKV 的 Cues，没存满的再接着读
            if self.warm_blocked() or read >= left:
                return read, False
            starts = self.cache.todo(iid, size, mtime, ext)
            cues = self.cache.cues_at(iid, size, mtime, ext)
            if cues is not None:
                starts.append(cues)
            if not starts:
                break
            got = self._fill(dav, item, starts[0], left - read)
            read += got
            if got == 0:
                break
        if self.warm_blocked():
            return read, False
        if self.ffmpeg and self.secret is not None and self.port is not None:
            with _LOCK:
                before = self._warm_read
            media = self.media_of(iid, warm=True)
            with _LOCK:
                read += self._warm_read - before
            if media is None:
                raise LibraryError("探测不了")
        return read, True

    def _fill(self, dav: WebDav, item: dict, start: int, left: int) -> int:
        """从网盘 start 起读一段、经 tee 存进索引缓存（每次只读这一段还存得下的），存满了（这一段到头、到了 FILE_MAX）、读了 left、
        有人开始放了时停下。返回读了多少字节；这里存不了（别的在写）时 0。网盘的回答对不上（文件变了）时这个文件的
        缓存作废、抛 LibraryError。"""
        iid, size, mtime, ext = item["id"], int(item["size"]), int(item.get("mtime") or 0), item.get("ext") or ""
        tee = self.cache.tee(iid, size, mtime, ext, start)
        if tee is None:
            return 0
        got = 0
        try:
            upstream = dav.open(item["path"], f"bytes={start}-{min(size, start + self.cache.file_max) - 1}")
            try:
                span = self._answer_span(upstream, size)
                if span is None or span[0] != start:
                    tee.stopped = True
                    if span is None:
                        self.cache.drop(iid)
                    raise LibraryError("网盘上的文件变了（重新扫描一下片库）")
                read = getattr(upstream, "read1", None) or upstream.read
                began = time.monotonic()
                while got < left and not self.warm_blocked():
                    want = min(CHUNK, tee.room(), left - got)
                    chunk = read(want) if want > 0 else b""
                    if not chunk:
                        break
                    tee.write(chunk)
                    got += len(chunk)
                    if self.pace:                   # 低优先级：至多 WARM_RATE 字节 / 秒
                        ahead = got / WARM_RATE - (time.monotonic() - began)
                        if ahead > 0:
                            time.sleep(ahead)
            finally:
                upstream.close()
        finally:
            tee.close()
        return got

    def run_warm(self, sleep=time.sleep) -> None:
        """后台的预热：启动后先等 WARM_START_S，之后每 WARM_TICK_S（扫描找到新片子时马上）做一轮。"""
        sleep(WARM_START_S)
        while True:
            try:
                self.warm_step()
            except Exception as error:  # noqa: BLE001 —— 后台线程不能悄悄死
                self.log(f"片库预热出错：{type(error).__name__}")
            self._warm_wake.wait(WARM_TICK_S)
            self._warm_wake.clear()

    # ---- 放文件 ----

    def _send_head(self, handler, code: int, kind: str, length: int | None, extra: dict | None = None) -> None:
        handler.send_response(code)
        handler.send_header("Content-Type", kind)
        if length is not None:
            handler.send_header("Content-Length", str(length))
        else:
            handler.send_header("Connection", "close")
            handler.close_connection = True
        handler.send_header("Accept-Ranges", "bytes")
        handler.send_header("Cache-Control", "no-store")
        handler.send_header("Referrer-Policy", "no-referrer")
        handler.send_header("X-Content-Type-Options", "nosniff")
        for key, value in (extra or {}).items():
            handler.send_header(key, value)
        handler.end_headers()

    @staticmethod
    def _pump(handler, read, expected: int | None, tally: Callable[[int], None] | None = None,
              tee=None, close: bool = True) -> int:
        """边读边发，返回发了多少字节。tee：读到的先存进索引缓存（librarycache._Tee）再发。close：没发够
        expected 时断开连接（后面还要接着发的不断）。"""
        sock = getattr(handler, "connection", None)
        total = 0
        while expected is None or total < expected:
            if _client_gone(sock):
                break
            chunk = read(CHUNK if expected is None else min(CHUNK, expected - total))
            if not chunk:
                break
            if tee is not None:
                tee.write(chunk)
            handler.wfile.write(chunk)
            total += len(chunk)
            if tally is not None:
                tally(len(chunk))
        if close and expected is not None and total < expected:
            handler.close_connection = True
        return total

    def serve_file(self, handler, iid: str, raw: bool = False, warm: bool = False, pre: bool = False,
                   thumb: bool = False, head_only: bool = False) -> None:
        """GET/HEAD /api/library/file/<id>：按 Range 给文件的字节（只认 id）。raw：给中转自己的 ffmpeg 的（/api/library/raw），
        记下给了多少字节（起播时的进度）。warm：预热自己的探测（不算「有人在放」，字节记进这一轮预热）。
        pre：预读开头的 ffmpeg（librarypre.py；不算「有人在放」，读到的存进整集缓存）。thumb：截分集封面的 ffmpeg
        （librarythumb.py；不算「有人在放」，不存进整集缓存）。head_only：只发响应头（含 DLNA 头），绝不读取或泵送文件体。"""
        if thumb:
            warm = pre = False
        elif pre:
            warm = False
        elif not warm and not head_only:
            self.pre.yield_to_playback(iid)      # 有人真放了：预读、截封面别和它抢网盘
            self.thumbs.yield_to_playback()
        item = self.item(iid)
        src = next((s for s in self._load_sources() if item and s["id"] == item["source"]), None)
        if item is None or src is None:
            if head_only:
                handler.send_response(404)
                handler.send_header("Content-Length", "0")
                handler.send_header("Cache-Control", "no-store")
                handler.end_headers()
            else:
                handler._not_found()
            return
        if not self._files.acquire(blocking=False):
            if head_only:
                handler.send_response(503)
                handler.send_header("Content-Length", "0")
                handler.send_header("Cache-Control", "no-store")
                handler.end_headers()
            else:
                handler._send(503, "同时在放的太多了，过一会儿再试".encode(), "text/plain; charset=utf-8")
            return
        quiet = warm or pre or thumb or head_only
        with _LOCK:
            if not quiet:
                self._serving += 1
        try:
            kind = VIDEO_TYPES.get(item.get("ext") or "", "application/octet-stream")
            tally = self._warm_tally if warm else self.pre.tally if pre else self.thumbs.tally if thumb \
                else self._tally(iid) if raw else None
            if src["kind"] == "local":
                self._serve_local(handler, LocalFolder(src.get("path") or ""), item, kind, None if thumb else tally,
                                  head_only=head_only)
            else:
                self._serve_dav(handler, self._source(src), item, kind, src.get("name") or "", tally, cached=raw,
                                playback=raw and not quiet, pre=pre, thumb=thumb, head_only=head_only)
        except (OSError, ValueError):
            handler.close_connection = True        # 浏览器断开（跳转、关窗口）
        finally:
            self._files.release()
            with _LOCK:
                if not quiet:
                    self._serving -= 1
                    self._served_at = self.clock()

    def _serve_local(self, handler, folder: LocalFolder, item: dict, kind: str, tally=None,
                     head_only: bool = False) -> None:
        path = folder.path_of(item["path"])
        if path is None:
            if head_only:
                handler.send_response(404)
                handler.send_header("Content-Length", "0")
                handler.send_header("Cache-Control", "no-store")
                handler.end_headers()
            else:
                handler._send(404, "文件不见了（重新扫描一下片库）".encode(), "text/plain; charset=utf-8")
            return
        dlna_hdrs = {
            "contentFeatures.dlna.org": "DLNA.ORG_OP=01;DLNA.ORG_CI=0",
            "transferMode.dlna.org": "Streaming",
        }
        with open(path, "rb") as handle:
            size = os.fstat(handle.fileno()).st_size
            wanted = parse_range(handler.headers.get("Range"), size)
            if wanted == "bad":
                if head_only:
                    handler.send_response(416)
                    handler.send_header("Content-Range", f"bytes */{size}")
                    handler.send_header("Content-Length", "0")
                    handler.end_headers()
                else:
                    handler._send(416, b"", "text/plain; charset=utf-8", {"Content-Range": f"bytes */{size}"})
                return
            if wanted is None:
                self._send_head(handler, 200, kind, size, dlna_hdrs if head_only else None)
                if not head_only:
                    self._pump(handler, handle.read, size, tally)
                return
            start, end = wanted
            extra = {"Content-Range": f"bytes {start}-{end}/{size}"}
            if head_only:
                extra.update(dlna_hdrs)
            self._send_head(handler, 206, kind, end - start + 1, extra)
            if not head_only:
                handle.seek(start)
                self._pump(handler, handle.read, end - start + 1, tally)

    def _note_failed(self, item: dict, name: str, reason: str) -> None:
        self.log(f"片库「{name}」放不了一个文件：{reason}")
        with _LOCK:
            self._drive_failed[item["id"]] = time.monotonic()

    def drive_failed_since(self, iid: str, since: float) -> bool:
        """这个文件从 since（time.monotonic）以来从网盘读失败过。"""
        with _LOCK:
            return self._drive_failed.get(iid, float("-inf")) >= since

    def _open_dav(self, handler, dav: WebDav, item: dict, name: str, wanted: str | None):
        """GET 网盘上的这个文件；出错时已经回了浏览器（416 / 502），返回 None。"""
        try:
            return dav.open(item["path"], wanted)
        except urllib.error.HTTPError as error:
            extra = {"Content-Range": error.headers["Content-Range"]} \
                if error.code == 416 and error.headers.get("Content-Range") else {}
            error.close()
            if error.code == 416:
                handler._send(416, b"", "text/plain; charset=utf-8", extra)
                return None
            reason = _dav_reason(error)
            if error.code == 403:
                reason = "网盘拒绝了（在 OpenList 里把这个存储的 WebDAV 策略改成「本地代理」再试）"
            self._note_failed(item, name, reason)
            handler._send(502, reason.encode(), "text/plain; charset=utf-8")
            return None
        except (LibraryError, OSError, ValueError) as error:
            reason = str(error) if isinstance(error, LibraryError) else _dav_reason(error)
            self._note_failed(item, name, reason)
            handler._send(502, reason.encode(), "text/plain; charset=utf-8")
            return None

    def _relay(self, handler, upstream, kind: str, tally=None, tee=None, head_only: bool = False) -> None:
        """把网盘的回答原样转给请求的人：状态（206 / 200）、Content-Range、Content-Length，边读边发。"""
        try:
            status = getattr(upstream, "status", None) or upstream.getcode()
            upstream_kind = upstream.headers.get("Content-Type") or ""
            if upstream_kind.startswith(("video/", "audio/")):
                kind = upstream_kind
            length = upstream.headers.get("Content-Length")
            extra = {}
            if status == 206 and upstream.headers.get("Content-Range"):
                extra["Content-Range"] = upstream.headers["Content-Range"]
            if head_only:
                extra["contentFeatures.dlna.org"] = "DLNA.ORG_OP=01;DLNA.ORG_CI=0"
                extra["transferMode.dlna.org"] = "Streaming"
            expected = int(length) if length and length.isdigit() else None
            self._send_head(handler, 206 if status == 206 else 200, kind, expected, extra)
            if not head_only:
                read = getattr(upstream, "read1", None) or upstream.read
                self._pump(handler, read, expected, tally, tee)
        finally:
            upstream.close()

    def _serve_dav(self, handler, dav: WebDav, item: dict, kind: str, name: str, tally=None,
                   cached: bool = False, playback: bool = False, pre: bool = False, thumb: bool = False,
                   head_only: bool = False) -> None:
        """网盘的文件：Range 带给上游，上游的状态、Content-Range、Content-Length 原样回。head_only 时仅凭索引大小
        返回响应头（含 DLNA 头），绝不访问上游或读取响应体。"""
        wanted = (handler.headers.get("Range") or "").strip()
        wanted = wanted if _RANGE.match(wanted) and wanted != "bytes=-" else None
        size = int(item.get("size") or 0)
        if head_only:
            extra = {
                "contentFeatures.dlna.org": "DLNA.ORG_OP=01;DLNA.ORG_CI=0",
                "transferMode.dlna.org": "Streaming",
            }
            if size > 0 and wanted:
                span = parse_range(wanted, size)
                if span == "bad":
                    handler.send_response(416)
                    handler.send_header("Content-Range", f"bytes */{size}")
                    handler.send_header("Content-Length", "0")
                    handler.end_headers()
                    return
                if isinstance(span, tuple):
                    start, end = span
                    extra["Content-Range"] = f"bytes {start}-{end}/{size}"
                    self._send_head(handler, 206, kind, end - start + 1, extra)
                    return
            self._send_head(handler, 200, kind, size if size > 0 else None, extra)
            return
        span = parse_range(wanted, size) if cached and wanted and size > 0 else None
        if thumb and isinstance(span, tuple):
            self._serve_pre(handler, dav, item, kind, name, tally, *span, job=self.thumbs, piece=THUMB_PIECE,
                            keep=False)
            return
        if pre and isinstance(span, tuple) and self.full.enabled():
            self._serve_pre(handler, dav, item, kind, name, tally, *span)
            return
        if playback and isinstance(span, tuple) and self.full.enabled():
            self._serve_full(handler, dav, item, kind, name, tally, *span)
            return
        if isinstance(span, tuple) and self._serve_cached(handler, dav, item, kind, name, tally, *span):
            return
        upstream = self._open_dav(handler, dav, item, name, wanted)
        if upstream is not None:
            self._relay(handler, upstream, kind, tally)

    @staticmethod
    def _answer_span(upstream, size: int):
        """上游的回答给的是文件的哪一段：(起, 止)（含止）。不是带着总长对得上的 Content-Range 的 206（200 时
        Content-Length 要等于文件大小，就是整个文件）时 None。"""
        status = getattr(upstream, "status", None) or upstream.getcode()
        if status == 200:
            length = upstream.headers.get("Content-Length") or ""
            return (0, size - 1) if length.isdigit() and int(length) == size else None
        match = _CONTENT_RANGE.match((upstream.headers.get("Content-Range") or "").strip()) if status == 206 else None
        if match is None or int(match.group(3)) != size:
            return None
        return int(match.group(1)), int(match.group(2))

    def _serve_cached(self, handler, dav: WebDav, item: dict, kind: str, name: str, tally, start: int,
                      end: int) -> bool:
        """给 ffmpeg 的 Range 请求先看索引缓存（librarycache.py）。起点在已经存下的一段里：从缓存给，给完了还要
        更多就在同一个回答里接着从网盘读（顺手把这一段存得更长）。起点正好是能存的地方（文件开头、MP4 的 mdat
        后面、别的格式的文件尾、一段已经存到的地方）：从网盘读、边放边存。都不是时返回 False（照旧直接转网盘的回答）。
        网盘回答的总长和索引里的大小对不上时这个文件的缓存整个作废（文件在网盘上变了，还没重新扫描）。"""
        iid, size, mtime, ext = item["id"], int(item["size"]), int(item.get("mtime") or 0), item.get("ext") or ""
        hit = self.cache.open(iid, size, mtime, ext, start)
        if hit is None:
            tee = self.cache.tee(iid, size, mtime, ext, start)
            if tee is None:
                return False
            try:
                upstream = self._open_dav(handler, dav, item, name, f"bytes={start}-{end}")
                if upstream is not None:
                    span = self._answer_span(upstream, size)
                    if span is None or span[0] != start:
                        tee.stopped = True
                        if span is None:
                            self.cache.drop(iid)
                    self._relay(handler, upstream, kind, tally, tee)
            finally:
                tee.close()
            return True
        handle, have = hit
        first = min(have, end - start + 1)
        with handle:
            self._send_head(handler, 206, kind, end - start + 1, {"Content-Range": f"bytes {start}-{end}/{size}"})
            cached_tally = None if getattr(tally, "drive_only", False) else tally
            if self._pump(handler, handle.read, first, cached_tally, close=False) < first:
                handler.close_connection = True
                return True
        at = start + first
        if at > end:
            return True
        # 缓存的这一段给完了，还要更多：接着从网盘读（同一个回答里接着发，ffmpeg 看不出来）。
        if _client_left(getattr(handler, "connection", None), CONTINUE_WAIT_S):
            handler.close_connection = True
            return True
        tee = self.cache.tee(iid, size, mtime, ext, at)
        try:
            upstream = dav.open(item["path"], f"bytes={at}-{end}")
        except (urllib.error.HTTPError, LibraryError, OSError, ValueError) as error:
            if tee is not None:
                tee.close()
            if isinstance(error, urllib.error.HTTPError):
                error.close()
            reason = str(error) if isinstance(error, LibraryError) else _dav_reason(error)
            self._note_failed(item, name, reason)
            handler.close_connection = True
            return True
        try:
            span = self._answer_span(upstream, size)
            if span is None or span[0] != at:
                if span is None:
                    self.cache.drop(iid)
                    self.log(f"片库「{name}」有个文件在网盘上变了，它的索引缓存不要了（重新扫描一下片库）")
                handler.close_connection = True
                return True
            read = getattr(upstream, "read1", None) or upstream.read
            self._pump(handler, read, end - at + 1, tally, tee)
        finally:
            upstream.close()
            if tee is not None:
                tee.close()
        return True

    # ---- 整集缓存（libraryfull.py）：边看边整个下到本机 ----

    @staticmethod
    def _full_name(item: dict) -> str:
        """日志里说的名字：剧集是「剧名 第几集」，别的是片名（从不带路径）。"""
        title = item.get("title") or ""
        return f"{item['show']} {title}".strip() if item.get("kind") == "episode" and item.get("show") else title

    def _full_open(self, item: dict, start: int, last: int):
        """整集缓存的下载线程打开网盘上的 [start, last]。回答的总长对不上（文件在网盘上变了）时索引缓存也作废、
        抛 libraryfull.Changed；别的错抛 LibraryError / OSError。"""
        src = next((s for s in self._load_sources() if s["id"] == item.get("source")), None)
        if src is None or src["kind"] != "webdav":
            raise LibraryError("来源没了")
        try:
            upstream = self._source(src).open(item["path"], f"bytes={start}-{last}")
        except urllib.error.HTTPError as error:
            error.close()
            raise LibraryError(_dav_reason(error)) from None
        span = self._answer_span(upstream, int(item.get("size") or 0))
        if span is None or span[0] != start:
            upstream.close()
            if span is None:
                self.cache.drop(item["id"])
                raise libraryfull.Changed()
            raise LibraryError("网盘没按要的那段给")
        return upstream

    def _send_local(self, handler, path: Path, offset: int, count: int, tally, tee=None) -> int:
        """从缓存的一片（path）里 offset 起给 count 字节，返回发了多少字节。"""
        try:
            handle = open(path, "rb")
        except OSError:
            return 0
        with handle:
            handle.seek(offset)
            return self._pump(handler, handle.read, count, tally, tee, close=False)

    def _serve_full(self, handler, dav: WebDav, item: dict, kind: str, name: str, tally, start: int,
                    end: int) -> None:
        """整集缓存开着时给 ffmpeg 的 Range 请求（libraryfull.py）。一段一段给，回答头只发一次（206、Content-Range），
        中间换地方 ffmpeg 看不出来：索引缓存里有的从索引缓存给；已经下好的从本机给（下载线程边写边给）；都没有时，
        下载线程正要写这里就等它写进来（STALL_S 内一点都没等到才自己读），不然自己从网盘读一阵（下载线程让开；
        能交给它时至多读 BURST，读到的顺手存进两个缓存），读完了让下载线程从这里接着下。"""
        full, iid = self.full, item["id"]
        size, mtime, ext = int(item["size"]), int(item.get("mtime") or 0), item.get("ext") or ""
        sock = getattr(handler, "connection", None)
        cached_tally = None if getattr(tally, "drive_only", False) else tally
        full.touch(item, start, self._full_name(item))
        sent_head = []

        def head() -> None:
            if not sent_head:
                sent_head.append(True)
                self._send_head(handler, 206, kind, end - start + 1, {"Content-Range": f"bytes {start}-{end}/{size}"})

        at, local = start, False
        with full.reading(item):
            while at <= end:
                want = end - at + 1
                # 索引缓存先看（它按最后用过的时间删，用到了要记一下，和整集缓存关着时一样）。
                hit = self.cache.open(iid, size, mtime, ext, at)
                if hit is not None:
                    handle, have = hit
                    head()
                    count = min(have, want)
                    with handle:
                        sent = self._pump(handler, handle.read, count, cached_tally, close=False)
                    at, local = at + sent, True
                    if sent < count:
                        break
                    continue
                found = full.local(item, at)
                if found is not None:
                    head()
                    count = min(found[2], want)
                    # 索引缓存要存这里时（文件开头、一段存到的地方……）照样存：整集的以后被删了，索引区还在。
                    tee = self.cache.tee(iid, size, mtime, ext, at)
                    try:
                        sent = self._send_local(handler, found[0], found[1], count, cached_tally, tee)
                    finally:
                        if tee is not None:
                            tee.close()
                    at, local = at + sent, True
                    full.seen(item, at)             # 窗口跟着往后挪（ffmpeg 一个请求一直读下去）
                    if sent < count:
                        break
                    continue
                # 本机没有：下载线程正要写这里就等它（不另开一个网盘的请求）。
                if full.next_at(item) == at and full.wait(item, at, full.stall_s, lambda: _client_gone(sock)):
                    continue
                if _client_gone(sock) or (local and _client_left(sock, CONTINUE_WAIT_S)):
                    break
                last = min(end, at + full.burst - 1) if full.can_fill(item) else end
                sent = self._full_drive(handler, dav, item, name, at, last, tally, head, bool(sent_head))
                if sent is None:
                    break
                at, local = at + sent, False
                if at <= last:
                    break
                full.seen(item, at)
        if at <= end:
            handler.close_connection = True

    def _serve_pre(self, handler, dav: WebDav, item: dict, kind: str, name: str, tally, start: int, end: int,
                   job=None, piece: int = 0, keep: bool = True) -> None:
        """预读开头的 ffmpeg 的 Range 请求（librarypre.py）：索引缓存、整集缓存里有的从本机给；没有的从网盘一阵一阵
        （PRE_PIECE）读，读到的存进两个缓存。不碰下载线程手上的文件（不 touch），读网盘时下载线程让开（on_drive）；
        预读被叫停（有人开始放了）就断开，ffmpeg 读不到就停了。截分集封面（librarythumb.py）也走这里：job 是谁在读
        （stopping() 说停没停，有 drive_error 的网盘出错时告诉它；默认是预读），piece 一次从网盘读多大，keep 为假时
        不存进整集缓存（只存索引区）。"""
        job = job if job is not None else self.pre
        piece = piece or PRE_PIECE
        full, iid = self.full, item["id"]
        size, mtime, ext = int(item["size"]), int(item.get("mtime") or 0), item.get("ext") or ""
        sock = getattr(handler, "connection", None)
        sent_head = []

        def head() -> None:
            if not sent_head:
                sent_head.append(True)
                self._send_head(handler, 206, kind, end - start + 1, {"Content-Range": f"bytes {start}-{end}/{size}"})

        at = start
        while at <= end and not job.stopping() and not _client_gone(sock):
            want = end - at + 1
            hit = self.cache.open(iid, size, mtime, ext, at)
            if hit is not None:
                handle, have = hit
                head()
                count = min(have, want)
                with handle:
                    sent = self._pump(handler, handle.read, count, None, close=False)
                at += sent
                if sent < count:
                    break
                continue
            found = full.local(item, at)
            if found is not None:
                head()
                count = min(found[2], want)
                sent = self._send_local(handler, found[0], found[1], count, None, None)
                at += sent
                if sent < count:
                    break
                continue
            last = min(end, at + piece - 1)
            tees = [t for t in (full.pre_tee(item, at, self._full_name(item)) if keep else None,
                                self.cache.tee(iid, size, mtime, ext, at)) if t is not None]
            try:
                with full.on_drive():
                    try:
                        upstream = dav.open(item["path"], f"bytes={at}-{last}")
                    except (urllib.error.HTTPError, LibraryError, OSError, ValueError) as error:
                        if isinstance(error, urllib.error.HTTPError):
                            error.close()
                        if hasattr(job, "drive_error"):
                            job.drive_error()
                        break
                    try:
                        span = self._answer_span(upstream, size)
                        if span is None or span[0] != at:
                            if hasattr(job, "drive_error"):
                                job.drive_error()
                            break
                        head()
                        read = getattr(upstream, "read1", None) or upstream.read
                        sent = self._pump(handler, read, last - at + 1, tally, _Tees(tees) if tees else None,
                                          close=False)
                    finally:
                        upstream.close()
            finally:
                for tee in tees:
                    tee.close()
            at += sent
            if at <= last:
                break
        if not sent_head:
            handler._send(503, ("截封面停下了" if job is self.thumbs else "预读停下了").encode(),
                          "text/plain; charset=utf-8")
            return
        if at <= end:
            handler.close_connection = True

    def _full_drive(self, handler, dav: WebDav, item: dict, name: str, at: int, last: int, tally, head,
                    started: bool) -> int | None:
        """放片子自己从网盘读 [at, last]（这时下载线程让开），读到的顺手存进整集缓存和索引缓存。返回发了多少字节；
        网盘出错、文件变了时 None（回答头还没发时回 502 / 416）。"""
        iid, size, mtime, ext = item["id"], int(item["size"]), int(item.get("mtime") or 0), item.get("ext") or ""
        tees = [t for t in (self.full.tee(item, at), self.cache.tee(iid, size, mtime, ext, at)) if t is not None]
        try:
            with self.full.on_drive():
                if not started:
                    upstream = self._open_dav(handler, dav, item, name, f"bytes={at}-{last}")
                    if upstream is None:
                        return None
                else:
                    try:
                        upstream = dav.open(item["path"], f"bytes={at}-{last}")
                    except (urllib.error.HTTPError, LibraryError, OSError, ValueError) as error:
                        if isinstance(error, urllib.error.HTTPError):
                            error.close()
                        self._note_failed(item, name, str(error) if isinstance(error, LibraryError)
                                          else _dav_reason(error))
                        return None
                try:
                    span = self._answer_span(upstream, size)
                    if span is None or span[0] != at:
                        if span is None:
                            self.cache.drop(iid)
                            self.full.drop(iid)
                            self.log(f"片库「{name}」有个文件在网盘上变了，它的缓存不要了（重新扫描一下片库）")
                        if not started:
                            handler._send(502, "网盘上的文件变了（重新扫描一下片库）".encode(),
                                          "text/plain; charset=utf-8")
                        return None
                    head()
                    read = getattr(upstream, "read1", None) or upstream.read
                    return self._pump(handler, read, last - at + 1, tally, _Tees(tees) if tees else None, close=False)
                finally:
                    upstream.close()
        finally:
            for tee in tees:
                tee.close()

    # ---- 媒体（第二步）：探测、给中转自己的 ffmpeg 的地址、怎么放 ----

    def wire(self, ffmpeg: str, key: str, port: Callable[[], int]) -> None:
        """中转给的：ffmpeg 的路径、令牌密钥（由中转密钥派生）、管理网页的端口（ffmpeg 从 127.0.0.1 的这个端口取文件）。"""
        self.ffmpeg = ffmpeg
        self.secret = raw_secret(key)
        self.port = port

    def raw_token(self, iid: str) -> str:
        from ..listen import issue_token
        return issue_token(self.secret, f"libraw/{iid}", now=time.time(), lifetime_s=RAW_LIFETIME_S)

    def raw_ok(self, iid: str, token: str | None) -> bool:
        from ..listen import check_token
        return self.secret is not None and check_token(self.secret, f"libraw/{iid}", token, now=time.time())

    def raw_url(self, iid: str, warm: bool = False, pre: bool = False, thumb: bool = False) -> str:
        """中转自己的 ffmpeg 取这个文件的地址：只在本机（127.0.0.1）、带短期令牌。网盘的地址和密码从不给 ffmpeg，
        本机的文件也不用 file: 协议（watch.py 只许网络协议）。warm：预热的探测（带 w=1，不算「有人在放」）；
        pre：预读开头的（带 p=1，librarypre.py）；thumb：截分集封面的（带 g=1，librarythumb.py）。"""
        return f"http://127.0.0.1:{int(self.port())}/tv/api/library/raw/{iid}?t={self.raw_token(iid)}" \
            + ("&w=1" if warm else "") + ("&p=1" if pre else "") + ("&g=1" if thumb else "")

    def bytes_read(self, iid: str) -> int:
        """经 /api/library/raw 给出去的这个文件一共多少字节（起播时说「已读 12 MB」）。"""
        with _LOCK:
            return self._read.get(iid, 0)

    def _tally(self, iid: str) -> Callable[[int], None]:
        def add(count: int) -> None:
            with _LOCK:
                self._read[iid] = self._read.get(iid, 0) + count
        return add

    def remote(self, item: dict) -> bool:
        src = next((s for s in self._load_sources() if s["id"] == item.get("source")), None)
        return src is not None and src["kind"] == "webdav"

    def media_of(self, iid: str, warm: bool = False) -> dict | None:
        """这个条目探测到的各路流（缓存在索引里，大小和修改时间变了才重新探测）；探测不了时 None（不缓存，
        PROBE_RETRY_S 内不再试）。在请求的线程里做（网盘上的要几秒），同一个条目同时只探测一次。warm：预热时探测
        （经 raw_url(warm=True)；失败了不记，真放的时候照样再探测）。"""
        item = self.item(iid)
        if item is None:
            return None
        cached = item.get("media")
        if isinstance(cached, dict) and cached.get("v") == PROBE_VERSION and cached.get("size") == item.get("size") \
                and cached.get("mtime") == item.get("mtime"):
            return cached
        with _LOCK:
            lock = self._probing.setdefault(iid, threading.Lock())
            failed = self._probe_failed.get(iid)
        if failed is not None and self.clock() - failed < PROBE_RETRY_S:
            return None
        with lock:
            again = self.item(iid)
            cached = (again or {}).get("media")
            if isinstance(cached, dict) and cached.get("v") == PROBE_VERSION \
                    and cached.get("size") == item.get("size") and cached.get("mtime") == item.get("mtime"):
                return cached
            found = self.probe(iid, warm=True) if warm else self.probe(iid)
            if found is None:
                if not warm:
                    with _LOCK:
                        self._probe_failed[iid] = self.clock()
                return None
            return self._keep_probe(iid, item, found)

    def _keep_probe(self, iid: str, item: dict, found: dict) -> dict:
        """探测的结果存进索引的条目（color：问过传输特性和原色了，见 with_color）。"""
        found.update(v=PROBE_VERSION, size=item.get("size"), mtime=item.get("mtime"), color=True)
        with _LOCK:
            if iid in self._items:
                self._items[iid]["media"] = found
                self._save_index()
        return found

    def with_color(self, iid: str, media: dict | None, warm: bool = False) -> dict | None:
        """要转码画面时用：media 里有没有画面的传输特性（HDR 要色调映射，is_hdr）。以前探测的（没有 color）不知道；
        只有 10 位的画面（HDR 的片子都是）才重新探测一次补上——网盘上的文件头多半在索引区的缓存里（librarycache），
        不必为这个加 PROBE_VERSION 让所有的片子都重新探测。探测不了时照旧用原来的（当 SDR），PROBE_RETRY_S 内不再试。
        warm：后台截封面时问的（探测经 raw_url(warm=True)，不算「有人在放」）。"""
        video = first_video(media)
        if not isinstance(media, dict) or media.get("color") or video is None or not _deep(video):
            return media
        item = self.item(iid)
        if item is None:
            return media
        with _LOCK:
            lock = self._probing.setdefault(iid, threading.Lock())
            failed = self._color_failed.get(iid)
        if failed is not None and self.clock() - failed < PROBE_RETRY_S:
            return media
        with lock:
            again = (self.item(iid) or {}).get("media")
            if isinstance(again, dict) and again.get("color"):
                return again
            found = self.probe(iid, warm=True) if warm else self.probe(iid)
            if found is None:
                with _LOCK:
                    self._color_failed[iid] = self.clock()
                return media
            return self._keep_probe(iid, item, found)

    def with_order(self, iid: str, media: dict | None) -> dict | None:
        """放之前查一次 MP4 的画面缺不缺显示顺序（missing_order）：缺的在画面那一路记 noct（plan、tv_args 见了就转码），
        查过的整个 media 记 order，不再查。只查 mp4 / m4v / mov 里的 H.264 / HEVC；没有 ffprobe 时不查（记 order，
        照旧放）。查不了（网盘超时之类）时照旧用原来的，PROBE_RETRY_S 内不再试。"""
        item = self.item(iid)
        video = first_video(media)
        if item is None or not self.ffmpeg or not isinstance(media, dict) or media.get("order") or video is None \
                or video.get("c") not in ORDER_CODECS or (item.get("ext") or "") not in DIRECT_CONTAINERS:
            return media
        with _LOCK:
            lock = self._probing.setdefault(iid, threading.Lock())
            failed = self._order_failed.get(iid)
        if failed is not None and self.clock() - failed < PROBE_RETRY_S:
            return media
        with lock:
            again = (self.item(iid) or {}).get("media")
            if isinstance(again, dict) and again.get("order"):
                return again
            broken = self.probe_order(iid)
            if broken is None and _ffprobe_of(self.ffmpeg or "") is not None:
                with _LOCK:
                    self._order_failed[iid] = self.clock()
                return media
            checked = dict(media, order=True,
                           streams=[dict(s, noct=True) if broken and s is video else s for s in media.get("streams") or []])
            if broken:
                self.log(f"片库：「{self._full_name(item)}」的画面缺显示顺序（ctts），在电脑上和小电视上都转码放")
            with _LOCK:
                if iid in self._items and self._items[iid].get("media") is not None:
                    self._items[iid]["media"] = checked
                    self._save_index()
            return checked

    def probe_order(self, iid: str) -> bool | None:
        """ffprobe 读开头 ORDER_PACKETS 个画面的数据包（missing_order）。没有 ffprobe、出错、超时时 None。"""
        probe = _ffprobe_of(self.ffmpeg) if self.ffmpeg else None
        if not probe or self.secret is None or self.port is None:
            return None
        from ..proxyenv import loopback_bypass
        item = self.item(iid)
        limit = PROBE_TIMEOUT_REMOTE_S if item is not None and self.remote(item) else PROBE_TIMEOUT_S
        args = [probe, "-v", "error", "-protocol_whitelist", "http,tcp", "-select_streams", "v:0",
                "-read_intervals", f"%+#{ORDER_PACKETS}", "-show_entries", "stream=has_b_frames:packet=pts,dts",
                "-of", "json", self.raw_url(iid)]
        try:
            done = subprocess.run(args, capture_output=True, timeout=limit, env=loopback_bypass(os.environ))
        except (OSError, subprocess.SubprocessError) as error:
            self.log(f"片库查不了一个文件的显示顺序（{type(error).__name__}）")
            return None
        return missing_order(done.stdout) if done.returncode == 0 else None

    def probe(self, iid: str, warm: bool = False) -> dict | None:
        """探测一次（ffprobe，没有时用 ffmpeg 自己打的输入信息），读的是 raw_url。出错、超时时 None。"""
        if not self.ffmpeg or self.secret is None or self.port is None:
            return None
        from ..proxyenv import loopback_bypass
        url = self.raw_url(iid, warm)
        probe = _ffprobe_of(self.ffmpeg)
        whitelist = ["-protocol_whitelist", "http,tcp"]
        if probe:
            args = [probe, "-v", "error", *whitelist, *PROBE_ARGS, "-show_entries",
                    PROBE_ENTRIES, "-of", "json", url]
        else:
            args = [self.ffmpeg, "-hide_banner", "-nostdin", *whitelist, *PROBE_ARGS, "-i", url]
        try:
            item = self.item(iid)
            limit = PROBE_TIMEOUT_REMOTE_S if item is not None and self.remote(item) else PROBE_TIMEOUT_S
            done = subprocess.run(args, capture_output=True, timeout=limit, env=loopback_bypass(os.environ))
        except (OSError, subprocess.SubprocessError) as error:
            self.log(f"片库探测不了一个文件（{type(error).__name__}）")
            return None
        if probe:
            found = parse_probe_json(done.stdout) if done.returncode == 0 else None
        else:
            found = parse_ffmpeg_dump(done.stderr.decode("utf-8", "replace"))
        if found is None or not found["streams"]:
            self.log("片库探测不了一个文件（读不出各路流）")
            return None
        return found

    def watch_source(self, item: dict, media: dict | None, decision: dict, offset: float, label: str):
        """要转封装时给 watch.py 的片源：ffmpeg 读 raw_url（每次起 ffmpeg 都换新令牌），按 decision 的 -map 和转法，
        时间轴照原样（exact）、不按实时读但前面至多攒几段（bounded）。网盘上的内嵌文字字幕边转边抽进缓存
        （subs_out）：网盘的文件不整个再读一遍。"""
        from . import watch as watch_pc
        iid = item["id"]
        video, audio = decision.get("video"), decision.get("audio")
        maps = tuple(f"0:{i}" for i in (video, audio) if i is not None)
        tonemap = ""
        if decision.get("generic"):
            mode, copy = None, ("h264",)
        else:
            mode = watch_pc.Mode("copy" if decision["vcopy"] else "encode" if video is not None else None,
                                 ("copy" if decision["acopy"] else "encode") if audio is not None else None)
            copy = ("h264", decision["vcodec"]) if decision["vcopy"] else ("h264",)
            if mode.video == "encode":
                # 浏览器放不了、要转成 H.264 的 HDR 片子：缩放加色调映射（和小电视那一路一样，见 tonemap_for）。
                media = self.with_color(iid, media)
                stream = next((s for s in (media or {}).get("streams") or [] if s.get("i") == video), None)
                hwaccel = tv_hwaccel(self.ffmpeg)
                tonemap = tonemap_for(self.ffmpeg, stream, hwaccel)
        subs_out = ()
        if self.remote(item):
            texts = [t for t in subtitle_tracks(item, media) if t["kind"] == "embedded" and t["ok"]]
            if texts:
                self.subs_dir.mkdir(parents=True, exist_ok=True)
                subs_out = tuple((t["stream"], str(self._live_path(iid, t["stream"]))) for t in texts[:4])
        base = self.bytes_read(iid)

        def progress() -> str:
            read = (self.bytes_read(iid) - base) // (1024 * 1024)
            return f"正在读取文件…已读 {read} MB" if read else "正在打开…"

        tag = "-".join(str(x) for x in (video, audio, decision.get("vcopy"), decision.get("acopy"), tonemap))
        return watch_pc.Source(("library", iid, tag), url=lambda: self.raw_url(iid), paced=False,
                               offset=max(0.0, float(offset)), start=max(0.0, float(offset)), label=label,
                               site="library", copy_video=copy, maps=maps, video_tag=decision.get("tag") or "",
                               exact=True, media_start=float((media or {}).get("start") or 0.0), bounded=True,
                               audio_rate="192k", mode=mode, subs_out=subs_out, progress=progress,
                               video_filter=tonemap_vf(tonemap, watch_pc.ENCODE_SCALE, PC_VT_SIZE) if tonemap else "",
                               video_input=tuple(tonemap_input(tonemap, hwaccel)) if tonemap else ())

    # ---- 音轨 / 字幕 ----

    @staticmethod
    def audio_view(media: dict | None) -> list[dict]:
        """给播放器的音轨菜单：{n, label, lang, channels, codec, def}。"""
        return [
            {
                "n": t["n"],
                "label": t["label"],
                "lang": t["lang"],
                "channels": t["channels"],
                "codec": t["codec"],
                "def": t["def"],
            }
            for t in audio_tracks(media)
        ]

    def subs_view(self, item: dict, media: dict | None, live: bool) -> list[dict]:
        """给播放器的字幕菜单：{n, label, lang, ok, def, live?}。live：网盘上的内嵌字幕边放边抽，播放器隔一会儿再取。"""
        rows = []
        for t in subtitle_tracks(item, media):
            row = {"n": t["n"], "label": subtitle_label(t), "lang": t["lang"], "ok": t["ok"], "def": t["def"]}
            if live and t["kind"] == "embedded" and t["ok"]:
                row["live"] = True
            rows.append(row)
        return rows

    def _live_path(self, iid: str, stream: int) -> Path:
        return self.subs_dir / f"{iid}-s{int(stream)}.live.vtt"

    def subs_text(self, iid: str, n: int) -> tuple[str, bool] | None:
        """第 n 条字幕的 WebVTT：(字, 是不是还没抽完)。没有这条、图片字幕、抽不出来时 None。
        外挂文件第一次要时读一次（至多 SUB_FILE_MAX）转好缓存；本机文件的内嵌字幕第一次要时用 ffmpeg 整个抽一遍
        （同时只抽一个）缓存；网盘上的内嵌字幕不整个抽（要把几个 GB 再读一遍），给正在放的那一路边转边抽出来的
        （watch_source 的 subs_out），并和之前抽到的合在一起。"""
        item = self.item(iid)
        src = next((s for s in self._load_sources() if item and s["id"] == item["source"]), None)
        if item is None or src is None:
            return None
        media = item.get("media") if isinstance(item.get("media"), dict) else None
        tracks = subtitle_tracks(item, media)
        if not 0 <= n < len(tracks) or not tracks[n]["ok"]:
            return None
        track = tracks[n]
        stamp = hashlib.sha1(f"{item.get('size')}:{item.get('mtime')}:{track.get('path', '')}".encode()).hexdigest()[:8]
        cached = self.subs_dir / f"{iid}-{'f' if track['kind'] == 'file' else 's'}{track.get('stream', n)}-{stamp}.vtt"
        try:
            return cached.read_text(encoding="utf-8"), False
        except OSError:
            pass
        if track["kind"] == "file":
            data = self._source(src).read_small(track["path"], SUB_FILE_MAX)
            if data is None:
                return None
            text = sidecar_vtt(data, _ext(track["path"]))
        elif src["kind"] == "webdav":
            return self._live_subs(iid, track["stream"], float((media or {}).get("start") or 0.0)), True
        else:
            text = self._extract(iid, track["stream"])
            if text is None:
                return None
        text = text[:VTT_MAX]
        self._cache_subs(cached, text)
        return text, False

    def _extract(self, iid: str, stream: int) -> str | None:
        """本机文件里的一路内嵌字幕整个抽成 WebVTT（经 raw_url，ffmpeg 只读这一路要的包，但还是要读一遍文件）。"""
        if not self.ffmpeg or self.secret is None or self.port is None:
            return None
        from ..proxyenv import loopback_bypass
        args = [self.ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin", "-protocol_whitelist", "http,tcp",
                "-i", self.raw_url(iid), "-map", f"0:{int(stream)}", "-c:s", "webvtt", "-f", "webvtt", "pipe:1"]
        with self._sub_lock:
            try:
                done = subprocess.run(args, capture_output=True, timeout=SUB_EXTRACT_S, env=loopback_bypass(os.environ))
            except (OSError, subprocess.SubprocessError) as error:
                self.log(f"片库抽不出字幕（{type(error).__name__}）")
                return None
        if done.returncode != 0 or not done.stdout.startswith(b"WEBVTT"):
            self.log("片库抽不出字幕（ffmpeg 出错）")
            return None
        return write_vtt(parse_vtt(done.stdout[:VTT_MAX].decode("utf-8", "replace")))

    def _live_subs(self, iid: str, stream: int, start: float) -> str:
        """网盘上的内嵌字幕：正在放的那一路边转边抽的（时间是文件里的原样，-copyts，减去文件的起始时间），
        合进之前抽到的（跳转重起时文件会被覆盖）。"""
        key = (iid, int(stream))
        try:
            fresh = parse_vtt(self._live_path(iid, stream).read_text(encoding="utf-8", errors="replace")[:VTT_MAX])
        except OSError:
            fresh = []
        with _LOCK:
            known = self._partial.setdefault(key, {})
            for cue_start, cue_end, body in fresh:
                if len(known) >= CUES_MAX:
                    break
                known[(round(cue_start - start, 3), round(cue_end - start, 3), body)] = True
            cues = sorted(known)
        return write_vtt(cues)

    def _cache_subs(self, path: Path, text: str) -> None:
        try:
            self.subs_dir.mkdir(parents=True, exist_ok=True)
            tmp = path.with_name(path.name + ".tmp")
            tmp.write_text(text, encoding="utf-8")
            os.replace(tmp, path)
        except OSError:
            return
        files = []
        for found in self.subs_dir.glob("*.vtt"):
            if found.name.endswith(".live.vtt"):
                continue
            try:
                info = found.stat()
            except OSError:
                continue
            files.append((info.st_mtime, info.st_size, found))
        total = sum(size for _, size, _ in files)
        for _, size, found in sorted(files):
            if total <= SUBS_CACHE_MAX:
                break
            try:
                found.unlink()
                total -= size
            except OSError:
                pass

    def serve_subs(self, handler, iid: str, n: int, after: float | None) -> None:
        """GET /api/library/subs/<id>/<n>.vtt[?after=秒]：WebVTT（after 给了只给在它之后结束的）。还在边放边抽的带
        X-RTV-Partial: 1（播放器隔一会儿再取）。"""
        found = self.subs_text(iid, n)
        if found is None:
            handler._send(404, "这条字幕放不了".encode(), "text/plain; charset=utf-8")
            return
        text, partial = found
        if after is not None:
            text = write_vtt([c for c in parse_vtt(text) if c[1] > after])
        handler._send(200, text.encode("utf-8"), "text/vtt; charset=utf-8",
                      {"X-RTV-Partial": "1" if partial else "0", "Cache-Control": "no-store"})

    # ---- 海报 ----

    def serve_art(self, handler, iid: str) -> None:
        """GET /api/library/art/<id>：本机的直接读；网盘的第一次要时取一次，存进 library-art/。"""
        item = self.item(iid)
        poster = (item or {}).get("poster") or ""
        src = next((s for s in self._load_sources() if item and s["id"] == item["source"]), None)
        kind = IMAGE_TYPES.get(_ext(poster))
        if item is None or src is None or not poster or kind is None:
            handler._send(404, b"", "text/plain; charset=utf-8", {"Cache-Control": "private, max-age=600"})
            return
        data = self._art_bytes(src, poster)
        if data is None:
            handler._send(404, b"", "text/plain; charset=utf-8", {"Cache-Control": "private, max-age=600"})
            return
        handler._send(200, data, kind, {"Cache-Control": "private, max-age=86400"})

    def _art_bytes(self, src: dict, poster: str) -> bytes | None:
        if src["kind"] == "local":
            return LocalFolder(src.get("path") or "").read_small(poster, ART_MAX)
        name = f"{src['id']}-{hashlib.sha1(poster.encode('utf-8')).hexdigest()[:16]}{_ext(poster)}"
        cached = self.art_dir / name
        try:
            return cached.read_bytes()
        except OSError:
            pass
        failed = self._art_failed.get(name)
        if failed is not None and self.clock() - failed < ART_RETRY_S:
            return None
        with self._art_lock:
            data = self._source(src).read_small(poster, ART_MAX)
            if data is None:
                self._art_failed[name] = self.clock()
                return None
            try:
                self.art_dir.mkdir(parents=True, exist_ok=True)
                tmp = cached.with_name(name + ".tmp")
                tmp.write_bytes(data)
                os.replace(tmp, cached)
                self._prune_art()
            except OSError:
                pass
            return data

    def _prune_art(self) -> None:
        files = []
        for path in self.art_dir.iterdir():
            try:
                info = path.stat()
            except OSError:
                continue
            files.append((info.st_mtime, info.st_size, path))
        total = sum(size for _, size, _ in files)
        for _, size, path in sorted(files):
            if total <= ART_CACHE_MAX:
                break
            try:
                path.unlink()
                total -= size
            except OSError:
                pass

    # ---- 自定义海报 / 背景图（#15） ----

    def _load_custom_art(self) -> dict[str, dict[str, str]]:
        with _LOCK:
            try:
                data = json.loads(self.custom_art_file.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                return {}
        if not isinstance(data, dict):
            return {}
        cleaned: dict[str, dict[str, str]] = {}
        for key, slots in data.items():
            if not isinstance(key, str) or not _META_KEY.match(key) or not isinstance(slots, dict):
                continue
            row: dict[str, str] = {}
            for slot in CUSTOM_ART_SLOTS:
                name = slots.get(slot)
                if isinstance(name, str) and _CUSTOM_ART_NAME.match(name):
                    row[slot] = name
            if row:
                cleaned[key] = row
        return cleaned

    def _save_custom_art(self, data: dict[str, dict[str, str]]) -> None:
        self._write(self.custom_art_file, data)

    def _custom_art_url(self, key: str, slot: str, mapping: dict | None = None) -> str:
        if slot not in CUSTOM_ART_SLOTS or not key:
            return ""
        table = self._load_custom_art() if mapping is None else mapping
        name = (table.get(key) or {}).get(slot) or ""
        if not name or not _CUSTOM_ART_NAME.match(name):
            return ""
        path = self.custom_art_dir / name
        return f"api/library/custom-art/{name}" if path.is_file() else ""

    def set_custom_art(self, body: dict) -> tuple[int, dict]:
        """POST /api/admin/library/artwork {key, slot: poster|backdrop, data: base64|data:...}。"""
        if not isinstance(body, dict):
            return 400, {"ok": False, "error": "请求格式不对"}
        key = body.get("key")
        slot = body.get("slot")
        raw_data = body.get("data")
        if not isinstance(key, str) or not _META_KEY.match(key):
            return 400, {"ok": False, "error": "无效的片库条目"}
        if slot not in CUSTOM_ART_SLOTS:
            return 400, {"ok": False, "error": "只能上传海报（poster）或背景图（backdrop）"}
        if not isinstance(raw_data, str) or not raw_data.strip():
            return 400, {"ok": False, "error": "缺少图片数据"}
        text = raw_data.strip()
        if text.lower().startswith("data:"):
            prefix = _CUSTOM_DATA_URL.match(text)
            if prefix is None:
                return 400, {"ok": False, "error": "仅支持 JPG、PNG 或 WebP 图片"}
            text = text[prefix.end():]
        compact = "".join(text.split())
        if not compact:
            return 400, {"ok": False, "error": "缺少图片数据"}
        try:
            raw = base64.b64decode(compact, validate=True)
        except (binascii.Error, ValueError):
            return 400, {"ok": False, "error": "图片编码无效"}
        if not 0 < len(raw) <= CUSTOM_ART_MAX_BYTES:
            return 400, {"ok": False, "error": "图片大小须在 6 MB 以内"}
        ext = libmeta.image_kind(raw)
        if ext not in ("jpg", "png", "webp"):
            return 400, {"ok": False, "error": "仅支持 JPG、PNG 或 WebP 图片"}
        digest = hashlib.sha1(key.encode("utf-8")).hexdigest()[:12]
        stamp = int(self.clock())
        with _LOCK:
            mapping = self._load_custom_art()
            old_name = (mapping.get(key) or {}).get(slot) or ""
            name = f"custom-{digest}-{slot}-{stamp}.{ext}"
            if name == old_name:
                stamp += 1
                name = f"custom-{digest}-{slot}-{stamp}.{ext}"
            try:
                self.custom_art_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
                os.chmod(self.custom_art_dir, 0o700)
                dest = self.custom_art_dir / name
                tmp = self.custom_art_dir / f".{name}.tmp"
                fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
                with os.fdopen(fd, "wb") as handle:
                    handle.write(raw)
                os.chmod(tmp, 0o600)
                os.replace(tmp, dest)
                mapping.setdefault(key, {})[slot] = name
                self._save_custom_art(mapping)
            except OSError:
                return 500, {"ok": False, "error": "保存图片失败"}
        if old_name and old_name != name and _CUSTOM_ART_NAME.match(old_name):
            try:
                (self.custom_art_dir / old_name).unlink()
            except OSError:
                pass
        return 200, {"ok": True, "key": key, "slot": slot, "url": f"api/library/custom-art/{name}"}

    def delete_custom_art(self, body: dict) -> tuple[int, dict]:
        """POST /api/admin/library/artwork/delete {key, slot: poster|backdrop|all}。"""
        if not isinstance(body, dict):
            return 400, {"ok": False, "error": "请求格式不对"}
        key = body.get("key")
        slot = body.get("slot")
        if not isinstance(key, str) or not _META_KEY.match(key):
            return 400, {"ok": False, "error": "无效的片库条目"}
        if slot not in ("poster", "backdrop", "all"):
            return 400, {"ok": False, "error": "参数错误"}
        removed: list[str] = []
        with _LOCK:
            mapping = self._load_custom_art()
            entry = mapping.get(key)
            if entry:
                targets = CUSTOM_ART_SLOTS if slot == "all" else (slot,)
                for s in targets:
                    old = entry.pop(s, None)
                    if old and _CUSTOM_ART_NAME.match(old):
                        removed.append(old)
                if not entry:
                    mapping.pop(key, None)
                try:
                    self._save_custom_art(mapping)
                except OSError:
                    return 500, {"ok": False, "error": "保存失败"}
        root = os.path.realpath(self.custom_art_dir)
        for name in removed:
            target = os.path.realpath(self.custom_art_dir / name)
            if _inside(root, target):
                try:
                    os.unlink(target)
                except OSError:
                    pass
        return 200, {"ok": True}

    def serve_custom_art(self, handler, name: str) -> None:
        """GET /api/library/custom-art/<name>：发送自定义上传的海报 / 背景图（nosniff、强缓存）。"""
        miss = {"Cache-Control": "private, max-age=60"}
        if not _CUSTOM_ART_NAME.match(name or ""):
            handler._send(404, b"", "text/plain; charset=utf-8", miss)
            return
        root = os.path.realpath(self.custom_art_dir)
        resolved = os.path.realpath(self.custom_art_dir / name)
        if not _inside(root, resolved) or not os.path.isfile(resolved):
            handler._send(404, b"", "text/plain; charset=utf-8", miss)
            return
        try:
            data = Path(resolved).read_bytes()
        except OSError:
            handler._send(404, b"", "text/plain; charset=utf-8", miss)
            return
        kind = IMAGE_TYPES.get("." + name.rsplit(".", 1)[1], "application/octet-stream")
        handler._send(200, data, kind, {
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "private, max-age=31536000, immutable",
        })

    # ---- 拖动预览缩略图（#4） ----

    def _prune_preview(self) -> None:
        if not self.preview_dir.is_dir():
            return
        files = []
        for path in self.preview_dir.glob("*.jpg"):
            try:
                info = path.stat()
            except OSError:
                continue
            files.append((info.st_mtime, info.st_size, path))
        total = sum(size for _, size, _ in files)
        for _, size, path in sorted(files):
            if total <= PREVIEW_CACHE_MAX:
                break
            try:
                path.unlink()
                total -= size
            except OSError:
                pass

    def serve_preview(self, handler, iid: str, raw_t: str | None) -> None:
        """GET /api/library/preview/<id>?t=<秒>：按时间分桶缓存的拖动预览缩略图（JPEG 240px 宽）。"""
        miss = {"Cache-Control": "private, max-age=60"}
        if raw_t is None or raw_t == "":
            handler._send(400, "缺少时间参数 t".encode("utf-8"), "text/plain; charset=utf-8", miss)
            return
        try:
            t_val = float(raw_t)
        except (TypeError, ValueError):
            handler._send(400, "时间参数 t 无效".encode("utf-8"), "text/plain; charset=utf-8", miss)
            return
        if not math.isfinite(t_val) or t_val < 0.0:
            handler._send(400, "时间参数 t 无效".encode("utf-8"), "text/plain; charset=utf-8", miss)
            return
        item = self.item(iid)
        if item is None:
            handler._send(404, b"", "text/plain; charset=utf-8", miss)
            return
        media = item.get("media") if isinstance(item.get("media"), dict) else None
        duration = float((media or {}).get("dur") or 0.0)
        bucket = preview_bucket(t_val, duration)
        cache_path = self.preview_dir / f"{iid}-{int(item.get('size') or 0)}-{int(item.get('mtime') or 0)}-{bucket}.jpg"
        try:
            if cache_path.is_file():
                data = cache_path.read_bytes()
                if data.startswith(b"\xff\xd8\xff") and 0 < len(data) <= PREVIEW_MAX_BYTES:
                    handler._send(200, data, "image/jpeg", {"Cache-Control": "private, max-age=86400"})
                    return
        except OSError:
            pass
        if not self.ffmpeg or self.secret is None or self.port is None:
            handler._send(404, b"", "text/plain; charset=utf-8", miss)
            return
        if not self._preview_sem.acquire(timeout=0.15):
            handler._send(503, "预览请求过多，请稍后再试".encode("utf-8"), "text/plain; charset=utf-8",
                          {"Retry-After": "1"})
            return
        try:
            # 拿到信号量后再查一次缓存，避免重复提取同一桶。
            try:
                if cache_path.is_file():
                    data = cache_path.read_bytes()
                    if data.startswith(b"\xff\xd8\xff") and 0 < len(data) <= PREVIEW_MAX_BYTES:
                        handler._send(200, data, "image/jpeg", {"Cache-Control": "private, max-age=86400"})
                        return
            except OSError:
                pass
            from ..proxyenv import loopback_bypass
            video = first_video(media)
            stream = video.get("i") if video is not None else None
            tonemap = tonemap_for(self.ffmpeg, video, hwaccel="") if is_hdr(video) else ""
            raw_url = self.raw_url(iid, thumb=True)
            vf = ("setpts=PTS-STARTPTS,"
                  + (tonemap_vf(tonemap, "scale=240:-2:flags=bilinear", "w=240:h=-2")
                     if tonemap else "scale=240:-2:flags=bilinear,format=yuv420p")
                  + ",format=yuvj420p")
            args = [
                self.ffmpeg, "-hide_banner", "-nostdin", "-nostats", "-loglevel", "error",
                *tonemap_input(tonemap),
                "-protocol_whitelist", "http,tcp", "-threads", "1",
                "-skip_frame", "nokey", "-noaccurate_seek",
                "-ss", f"{max(0.0, float(bucket)):.3f}", "-t", "0.5",
                "-i", raw_url,
                "-map", f"0:{stream}" if stream is not None else "0:V:0",
                "-an", "-sn", "-dn", "-frames:v", "1",
                "-vf", vf,
                "-c:v", "mjpeg", "-q:v", "6", "-f", "image2pipe", "-",
            ]
            try:
                done = subprocess.run(args, timeout=8.0, env=loopback_bypass(os.environ), capture_output=True)
            except (OSError, subprocess.SubprocessError):
                handler._send(404, b"", "text/plain; charset=utf-8", miss)
                return
            data = done.stdout if done.returncode == 0 else b""
            if not (isinstance(data, bytes) and data.startswith(b"\xff\xd8\xff") and 0 < len(data) <= PREVIEW_MAX_BYTES):
                handler._send(404, b"", "text/plain; charset=utf-8", miss)
                return
            try:
                self.preview_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
                os.chmod(self.preview_dir, 0o700)
                tmp = cache_path.with_name(f".{cache_path.name}.{secrets.token_hex(4)}.tmp")
                fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
                with os.fdopen(fd, "wb") as handle:
                    handle.write(data)
                os.chmod(tmp, 0o600)
                os.replace(tmp, cache_path)
                self._prune_preview()
            except OSError:
                pass
            handler._send(200, data, "image/jpeg", {"Cache-Control": "private, max-age=86400"})
        finally:
            self._preview_sem.release()

    # ---- 章节提取（#1） ----

    def chapters(self, iid: str) -> list[dict]:
        """用 ffprobe 提取视频章节信息（按 (size, mtime) 缓存）；出错或无 ffprobe 时静默返回 []。"""
        item = self.item(iid)
        if item is None:
            return []
        size = int(item.get("size") or 0)
        mtime = int(item.get("mtime") or 0)
        with _LOCK:
            cached = self._chapters.get(iid)
            if cached is not None and cached[0] == size and cached[1] == mtime:
                return [dict(c) for c in cached[2]]
        probe_bin = _ffprobe_of(self.ffmpeg)
        if not probe_bin:
            return []
        src = next((s for s in self._load_sources() if s["id"] == item.get("source")), None)
        target: str | None = None
        if src is not None and src.get("kind") == "local":
            target = LocalFolder(src.get("path") or "").path_of(item.get("path") or "")
        if not target:
            if not self.secret or self.port is None:
                return []
            target = self.raw_url(iid, thumb=True)
        from ..proxyenv import loopback_bypass
        try:
            done = subprocess.run(
                [probe_bin, "-v", "error", "-print_format", "json", "-show_chapters", target],
                capture_output=True, timeout=8.0, env=loopback_bypass(os.environ),
            )
        except (OSError, subprocess.SubprocessError):
            return []
        if done.returncode != 0:
            return []
        found = parse_chapters_json(done.stdout)
        with _LOCK:
            self._chapters[iid] = (size, mtime, found)
        return [dict(c) for c in found]

    # ---- 媒体技术详情、重复检测与安全清理（#14） ----

    def details_view(self, iid: str) -> dict | None:
        """GET /api/library/details/<id>：单个视频的完整技术详情。"""
        item = self.item(iid)
        if item is None:
            return None
        media = self.media_of(iid)
        if media is None and isinstance(item.get("media"), dict):
            media = item.get("media")
        src = next((s for s in self._load_sources() if s["id"] == item["source"]), None)
        src_name = (src or {}).get("name") or ""
        src_kind = (src or {}).get("kind") or ""
        size = int(item.get("size") or 0)
        mtime = int(item.get("mtime") or 0)
        duration = float((media or {}).get("dur") or 0.0)
        raw_bitrate = _parse_bitrate((media or {}).get("bitrate"))
        if raw_bitrate > 0:
            bitrate, bitrate_estimated = raw_bitrate, False
        elif size > 0 and duration > 0.0:
            bitrate, bitrate_estimated = int(size * 8 / duration), True
        else:
            bitrate, bitrate_estimated = 0, False
        v = first_video(media) or {}
        v_w = int(v.get("w") or 0)
        v_h = int(v.get("h") or 0)
        v_pix = v.get("pix") or ""
        v_prof = v.get("p") or ""
        video_info = {
            "codec": v.get("c") or "",
            "profile": v_prof,
            "width": v_w,
            "height": v_h,
            "resolution": resolution_label(v_h),
            "fps": float(v.get("fps") or 0.0) if v.get("fps") else 0.0,
            "bit_depth": int(v.get("bit_depth") or 0) or _infer_bit_depth(v_pix, v_prof),
            "hdr": _hdr_label(v),
            "pix_fmt": v_pix,
            "color_transfer": v.get("trc") or "",
            "bitrate": int(v.get("bitrate") or 0),
        }
        shown_name = self.shown(item)["name"]
        episode = item.get("kind") == "episode"
        return {
            "ok": True,
            "id": iid,
            "kind": item["kind"],
            "title": (item.get("title") or "") if episode else (shown_name or item.get("title") or ""),
            "show": (shown_name or item.get("show") or "") if episode else (item.get("show") or ""),
            "season": item.get("season"),
            "episode": item.get("episode"),
            "file": item["path"].rpartition("/")[2],
            "path": item["path"],
            "folder": item["path"].rpartition("/")[0],
            "source": src_name,
            "source_id": item.get("source") or "",
            "source_kind": src_kind,
            "size": size,
            "mtime": mtime,
            "ext": (item.get("ext") or "").lstrip("."),
            "duration": duration,
            "bitrate": bitrate,
            "bitrate_estimated": bitrate_estimated,
            "playable": self.playable(item),
            "video": video_info,
            "audios": audio_tracks(media),
            "subtitles": subtitle_tracks(item, media),
        }

    def duplicates(self, is_admin: bool = False, *, hidden_hashes: set[str] | None = None) -> dict:
        """GET /api/library/duplicates：按片名/豆瓣TMDB/剧集季集/大小+标题检测重复文件并推荐保留质量最高的一份。"""
        sources = {s["id"]: s for s in self._load_sources()}
        meta_entries = self.meta.all()
        buckets: dict[tuple, list[dict]] = {}
        for item in self.items():
            if hidden_hashes and is_library_item_hidden(self, hidden_hashes, item):
                continue
            kind = item.get("kind")
            key: tuple | None = None
            if kind == "movie":
                meta = meta_entries.get(self.meta_key(item))
                if meta and meta.get("state") == "matched" and meta.get("id"):
                    key = ("meta", str(meta.get("src") or "douban"), str(meta["id"]))
                else:
                    nt = libmeta.norm(item.get("title") or "")
                    if nt:
                        key = ("movie", nt, int(item.get("year") or 0))
            elif kind == "episode":
                if item.get("episode") is not None:
                    key = ("ep", self.show_key(item.get("show") or ""), int(item.get("season") or 1), int(item["episode"]))
            elif kind == "video":
                nt = libmeta.norm(item.get("title") or "")
                size = int(item.get("size") or 0)
                if size > 0 and nt:
                    key = ("vid", size, nt)
            if key is not None:
                buckets.setdefault(key, []).append(item)

        groups = []
        for key, items in buckets.items():
            if len(items) < 2:
                continue
            scored = []
            for item in items:
                playable = self.playable(item)
                v = first_video(item.get("media")) or {}
                height = int(v.get("h") or 0)
                size = int(item.get("size") or 0)
                mtime = int(item.get("mtime") or 0)
                rank = (1 if playable else 0, height, size, mtime)
                scored.append((rank, item, playable, height, size, mtime))
            scored.sort(key=lambda x: x[0], reverse=True)
            entries = []
            for idx, (_rank, item, playable, height, size, mtime) in enumerate(scored):
                src = sources.get(item.get("source") or "") or {}
                src_kind = src.get("kind") or ""
                entries.append({
                    "id": item["id"],
                    "kind": item["kind"],
                    "title": item.get("title") or "",
                    "show": item.get("show") or "",
                    "season": item.get("season"),
                    "episode": item.get("episode"),
                    "file": item["path"].rpartition("/")[2],
                    "folder": item["path"].rpartition("/")[0],
                    "path": item["path"],
                    "source": src.get("name") or "",
                    "source_id": item.get("source") or "",
                    "source_kind": src_kind,
                    "size": size,
                    "mtime": mtime,
                    "ext": (item.get("ext") or "").lstrip("."),
                    "resolution": resolution_label(height),
                    "playable": playable,
                    "can_trash": src_kind == "local",
                    "recommended_keep": idx == 0,
                })
            lead = scored[0][1]
            lead_shown = self.shown(lead)["name"]
            group_title = (lead_shown or lead.get("show") or lead.get("title") or "") if lead["kind"] == "episode" \
                else (lead_shown or lead.get("title") or "")
            extra_count = len(entries) - 1
            reclaimable = sum(e["size"] for e in entries if not e["recommended_keep"])
            groups.append({
                "key": ":".join(str(p) for p in key),
                "kind": lead["kind"],
                "title": group_title,
                "year": lead.get("year"),
                "season": lead.get("season") if lead["kind"] == "episode" else None,
                "episode": lead.get("episode") if lead["kind"] == "episode" else None,
                "items": entries,
                "extra_count": extra_count,
                "reclaimable_bytes": reclaimable,
            })
        groups.sort(key=lambda g: (-g["reclaimable_bytes"], -g["extra_count"], (g["title"] or "").casefold()))
        return {
            "ok": True,
            "admin": bool(is_admin),
            "groups": groups,
            "total_groups": len(groups),
            "total_extra_files": sum(g["extra_count"] for g in groups),
            "reclaimable_bytes": sum(g["reclaimable_bytes"] for g in groups),
        }

    def trash_file(self, iid) -> tuple[int, dict]:
        """POST /api/admin/library/trash-file {id}：把本机来源的重复文件安全移入废纸篓并从索引移除。"""
        if not isinstance(iid, str) or not _ID.match(iid):
            return 400, {"ok": False, "error": "请求格式不对"}
        with _LOCK:
            item = self._items.get(iid)
            if item is None:
                return 404, {"ok": False, "error": "片库里没有这个视频（可能刚重新扫描过）"}
            item = dict(item)
            src = next((s for s in self._load_sources() if s["id"] == item["source"]), None)
            if src is None:
                return 404, {"ok": False, "error": "没有这个来源"}
            if src.get("kind") != "local":
                return 400, {"ok": False, "error": "仅支持将本机文件夹中的重复文件移到废纸篓；网盘文件请到网盘端清理"}
            folder = LocalFolder(src.get("path") or "")
            real_path = folder.path_of(item["path"])
            if real_path is None:
                return 400, {"ok": False, "error": "文件路径不在本机片库目录内，或文件已不存在"}
            size = int(item.get("size") or 0)
            try:
                self.trash_dir.mkdir(parents=True, exist_ok=True)
                base_name = os.path.basename(real_path)
                stem, ext = os.path.splitext(base_name)
                dest = self.trash_dir / base_name
                n = 1
                while dest.exists() or dest.is_symlink():
                    dest = self.trash_dir / f"{stem} ({n}){ext}"
                    n += 1
                shutil.move(real_path, str(dest))
            except OSError as error:
                return 500, {"ok": False, "error": f"没能移到废纸篓：{type(error).__name__}"}
            self._items.pop(iid, None)
            self._save_index()
        # Best-effort cleanup of caches related to the trashed item
        try:
            self.cache.drop(iid)
        except Exception:  # noqa: BLE001
            pass
        try:
            self.full.drop(iid)
        except Exception:  # noqa: BLE001
            pass
        for pattern, directory in ((f"{iid}-*.jpg", self.preview_dir), (f"{iid}-*.jpg", self.thumbs.root)):
            if directory.is_dir():
                for cached in directory.glob(pattern):
                    try:
                        cached.unlink()
                    except OSError:
                        pass
        try:
            self.thumbs.prune()
        except Exception:  # noqa: BLE001
            pass
        self.log(f"片库：已将「{dest.name}」移到废纸篓")
        return 200, {"ok": True, "id": iid, "trashed": True, "freed_bytes": size, "trash_name": dest.name}

    def export_nfo(self, *, item_id: str | None = None, show_id: str | None = None,
                   overwrite: bool = False) -> dict:
        """为本机文件夹片库导出电影 <stem>.nfo 或剧集 tvshow.nfo（原子写入，默认不覆盖）。"""
        has_item = item_id is not None
        has_show = show_id is not None
        if has_item == has_show:
            return {"ok": False, "error": "请指定要导出的影片或剧集"}
        if has_item and (not isinstance(item_id, str) or not _ID.match(item_id)):
            return {"ok": False, "error": "请求格式不对"}
        if has_show and (not isinstance(show_id, str) or not _SHOW_ID.match(show_id)):
            return {"ok": False, "error": "请求格式不对"}
        overwrite = bool(overwrite)

        with _LOCK:
            sources = self._load_sources()
            if has_item:
                found = self._items.get(item_id)
                if found is None:
                    return {"ok": False, "error": "片库里没有这个视频"}
                item = dict(found)
                if item.get("kind") == "episode":
                    return {"ok": False, "error": "剧集请使用 show_id 导出 tvshow.nfo"}
                src = next((s for s in sources if s["id"] == item["source"]), None)
                if src is None:
                    return {"ok": False, "error": "没有这个来源"}
                if src.get("kind") != "local":
                    return {"ok": False, "error": "仅支持为本机文件夹片库导出 .nfo"}
                root_real = os.path.realpath(src.get("path") or "")
                if not root_real or not os.path.isdir(root_real):
                    return {"ok": False, "error": "本机片库目录不存在"}
                parts = [p for p in (item.get("path") or "").split("/") if p]
                if not parts:
                    return {"ok": False, "error": "文件路径不合法"}
                video_real, err = _safe_local_join(root_real, parts)
                if video_real is None or not os.path.isfile(video_real):
                    return {"ok": False, "error": err or "文件路径不在本机片库目录内，或文件已不存在"}
                stem, _ext = os.path.splitext(parts[-1])
                if not stem:
                    return {"ok": False, "error": "文件路径不合法"}
                nfo_parts = parts[:-1] + [stem + ".nfo"]
                rel_name = "/".join(nfo_parts)
                target_real, err = _safe_local_join(root_real, nfo_parts)
                if target_real is None:
                    return {"ok": False, "error": err}
                mkey = self.meta_key(item)
                entry = self.meta.get(mkey) or {}
                matched = entry.get("state") == "matched"
                meta = {
                    "title": (item.get("title") or (entry.get("title") if matched else "") or "")
                    if item.get("nfo")
                    else ((entry.get("title") if matched else "") or item.get("title") or ""),
                    "year": item.get("year") or (entry.get("year") if matched else None),
                    "plot": item.get("plot") or (entry.get("plot") if matched else "") or "",
                }
                if matched:
                    meta.update(
                        rating=entry.get("rating"),
                        genres=entry.get("genres") or [],
                        country=entry.get("country") or "",
                        countries=entry.get("countries") or [],
                        directors=entry.get("directors") or [],
                        actors=entry.get("actors") or [],
                    )
                xml_text = render_movie_nfo(meta)
            else:
                episodes = [dict(i) for i in self._items.values()
                            if i.get("kind") == "episode" and self.show_key(i.get("show") or "") == show_id]
                if not episodes:
                    return {"ok": False, "error": "片库里没有这部剧"}
                episodes.sort(key=lambda i: (i.get("season") or 0, i.get("episode") or 0, i["path"]))
                primary = episodes[0]
                src = next((s for s in sources if s["id"] == primary["source"]), None)
                if src is None:
                    return {"ok": False, "error": "没有这个来源"}
                if src.get("kind") != "local":
                    return {"ok": False, "error": "仅支持为本机文件夹片库导出 .nfo"}
                root_real = os.path.realpath(src.get("path") or "")
                if not root_real or not os.path.isdir(root_real):
                    return {"ok": False, "error": "本机片库目录不存在"}
                ep_parts = [p for p in (primary.get("path") or "").split("/") if p]
                if not ep_parts:
                    return {"ok": False, "error": "文件路径不合法"}
                ep_real, err = _safe_local_join(root_real, ep_parts)
                if ep_real is None or not os.path.isfile(ep_real):
                    return {"ok": False, "error": err or "文件路径不在本机片库目录内，或文件已不存在"}
                show_name = primary.get("show") or ""
                show_rel = version_folder(primary["path"], show_name)
                dir_parts = [p for p in show_rel.split("/") if p]
                dir_real, err = _safe_local_join(root_real, dir_parts)
                if dir_real is None or not os.path.isdir(dir_real):
                    return {"ok": False, "error": err or "剧集目录不存在"}
                nfo_parts = dir_parts + ["tvshow.nfo"]
                rel_name = "/".join(nfo_parts)
                target_real, err = _safe_local_join(root_real, nfo_parts)
                if target_real is None:
                    return {"ok": False, "error": err}
                entry = self.meta.get("s" + show_id) or {}
                matched = entry.get("state") == "matched"
                ep_years = [int(ep["year"]) for ep in episodes if ep.get("year")]
                has_nfo_show = any(ep.get("nfo_show") for ep in episodes)
                local_plot = next((ep.get("plot") for ep in episodes if ep.get("plot")), "")
                meta = {
                    "title": (show_name or (entry.get("title") if matched else "") or "")
                    if has_nfo_show
                    else ((entry.get("title") if matched else "") or show_name),
                    "year": (min(ep_years) if ep_years else None) or (entry.get("year") if matched else None),
                    "plot": (entry.get("plot") if matched else "") or local_plot or "",
                }
                if matched:
                    meta.update(
                        rating=entry.get("rating"),
                        genres=entry.get("genres") or [],
                        country=entry.get("country") or "",
                        countries=entry.get("countries") or [],
                        directors=entry.get("directors") or [],
                        actors=entry.get("actors") or [],
                    )
                xml_text = render_tvshow_nfo(meta)

        parent_dir = os.path.dirname(target_real)
        target_joined = os.path.join(parent_dir, os.path.basename(target_real))
        if not _inside(root_real, parent_dir) or not os.path.isdir(parent_dir):
            return {"ok": False, "error": "文件路径不在本机片库目录内"}
        if os.path.islink(target_joined):
            return {"ok": False, "error": "目标 .nfo 是符号链接，已拒绝写入"}
        if os.path.lexists(target_joined) and not overwrite:
            return {"ok": True, "skipped": True, "path": rel_name, "message": "已存在 .nfo（未覆盖）"}

        tmp_path = ""
        try:
            with tempfile.NamedTemporaryFile(
                mode="wb", dir=parent_dir, prefix=".rootv-nfo-", suffix=".tmp", delete=False
            ) as tmp:
                tmp_path = tmp.name
                tmp.write(xml_text.encode("utf-8"))
                tmp.flush()
                os.fsync(tmp.fileno())
            os.chmod(tmp_path, 0o644)
            if os.path.islink(target_joined):
                os.unlink(tmp_path)
                return {"ok": False, "error": "目标 .nfo 是符号链接，已拒绝写入"}
            os.replace(tmp_path, target_real)
            tmp_path = ""
        except OSError as error:
            if tmp_path:
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass
            return {"ok": False, "error": f"写入 .nfo 失败：{type(error).__name__}"}
        self.log(f"片库：已导出 {rel_name}")
        return {"ok": True, "written": True, "path": rel_name}

    # ---- 播到小电视（第三步） ----

    def tv_command(self, iid: str, offset: float) -> list[str] | None:
        """小电视那一路的 ffmpeg 命令（tv_args）：读 raw_url（每次起 ffmpeg 都换新令牌），按探测的结果挑画面和声音；
        条目没了（重新扫描过）时 None。"""
        item = self.item(iid)
        if item is None or not self.ffmpeg or self.secret is None or self.port is None:
            return None
        hwaccel = tv_hwaccel(self.ffmpeg)
        media = self.with_color(iid, self.with_order(iid, self.media_of(iid)))
        return tv_args(self.ffmpeg, self.raw_url(iid), offset, media, item.get("ext") or "", hwaccel=hwaccel,
                       tonemap=tonemap_for(self.ffmpeg, first_video(media), hwaccel))

    def tv_title(self, item: dict) -> str:
        """小电视上显示的名字：电影是片名（对上豆瓣的用豆瓣的），剧集是「剧名 · 这一集」（这一集只是「第 n 集」时
        只写剧名，第几集另由 tv_episode 给设备画）。"""
        name = self.shown(item)["name"] or item.get("title") or ""
        if item.get("kind") != "episode":
            return name[:TITLE_MAX]
        title = item.get("title") or ""
        return (name if not title or _GENERIC_EPISODE.match(title) else f"{name} · {title}")[:TITLE_MAX]

    def neighbor(self, item: dict, step: int) -> dict | None:
        """同一个版本、同一季里按真实集号的下一集（step 1）/ 上一集（−1）（libversions.step）：同一集的其他版本、
        别的版本、别的季都不算；缺的集跳过，放不了的跳过。不是剧集、认不出集号、已经到头时 None。"""
        _rows, q = self.version_queue(item)
        found = libversions.step(q, item, step) if q else None
        return self.item(found["id"]) if found is not None else None


# ---------------------------------------------------------------- 播到小电视（第三步）
#
# 小电视放片库的视频走和投屏一样的路：条目放进那台设备的投屏位（Video 的 site 是 "library"、bvid 是条目 id），
# 电视服务打开 /ch/<设备>/cast 时中转起 ffmpeg（web.py 的 _start → tv_start），读的仍是只给本机的 raw_url——
# 网盘的地址和密码从不在命令行上，只认片库里登记了的条目。暂停、跳转、下一个都是投屏那一套（掐断后从存的位置
# 重起一路）；剧集的「下一个」「上一个」换成同一部剧的下一集 / 上一集，放完一集自动接下一集，最后一集放完才
# 和投屏一样切回原来的台。不进投屏历史（片库的视频不能当链接重播）。
#
# 进度和电脑上的记在一起（pc-progress.json 的 lib:<id>，记在点播放的人名下，重启后是设备主人）：首页「继续观看」
# 显示它（写着在哪台小电视上看的），电脑上、小电视上都从那里接着放。访客永远放不了。
#
# 画面：电视服务按设备的 320×180 再缩一次（server/live.py 的 source_graph），这里给它不超过 640×360、至多 30 帧
# 的 H.264（ultrafast），4K HEVC Main 10 不整个推过去；H.264 8 位、不超过 1080 行的只换封装。macOS 上有
# videotoolbox 时用它解码（4K HEVC 的 CPU 从约一个核降到四分之一个核，见 CHANGELOG），没有时 ffmpeg 自己用软解。
# HDR 的片子（HDR10、杜比视界 8.1、HLG）缩小后做色调映射成 BT.709 的 SDR，不然发灰（见下面「HDR → SDR」）。
# 声音一律转成 AAC 立体声（DTS、TrueHD、E-AC-3 在 MPEG-TS 里电视服务未必认）；没有声音的补一路静音（电视服务
# 要画面和声音两路），没有画面的补黑场。

TV_WIDTH, TV_HEIGHT = 640, 360
TV_FPS_MAX = 30
TV_COPY_HEIGHT = 1080
# 放完了（ffmpeg 正常退出）却离结尾还远：多半是网盘半路断了，当作断了从那里接着放，不算看完。
# 开头这么多秒内就「放完」的照旧算放完（时长报错的文件不能一直在结尾重开）。
TV_END_SLACK_S = 60.0
TV_SHORT_S = 15.0
# 网盘读失败的记录比这一路开始早这么多秒以内也算这一路的（ffmpeg 起来之前的那次读）。
TV_FAIL_GRACE_S = 5.0
_GENERIC_EPISODE = re.compile(r"^第 \d+ 集$")
_HWACCELS: dict[str, frozenset] = {}


def hwaccels(ffmpeg: str, run=subprocess.run) -> frozenset:
    """这个 ffmpeg 支持的硬件解码（ffmpeg -hwaccels），每个 ffmpeg 只问一次；问不了时为空。"""
    found = _HWACCELS.get(ffmpeg)
    if found is not None:
        return found
    try:
        out = run([ffmpeg, "-hide_banner", "-hwaccels"], capture_output=True, timeout=10).stdout
        lines = (out.decode("utf-8", "replace") if isinstance(out, bytes) else str(out)).splitlines()
        found = frozenset(line.strip() for line in lines[1:] if line.strip())
    except (OSError, subprocess.SubprocessError):
        found = frozenset()
    _HWACCELS[ffmpeg] = found
    return found


def tv_hwaccel(ffmpeg: str, platform: str = sys.platform) -> str:
    """小电视那一路用的硬件解码：只在 macOS 上、这个 ffmpeg 有 videotoolbox 时（没有时传了 ffmpeg 会起不来）。"""
    if platform != "darwin" or not ffmpeg:
        return ""
    return "videotoolbox" if "videotoolbox" in hwaccels(ffmpeg) else ""


# ---- HDR → SDR（色调映射）
#
# 小电视（和电脑上转成 H.264 的那一路）是 8 位 BT.709 的 SDR。HDR10（PQ，杜比视界 8.1 的底层也是）和 HLG 的片子
# 不做色调映射直接缩成 8 位，PQ 的码值被当成 BT.709 的：发灰、没颜色（4K HDR10 的样片一帧平均饱和度 25，映射后
# 90 上下）。三种做法，按顺序挑这个 ffmpeg 做得了的（每个 ffmpeg 每种只实际跑一次小样试，tonemap_works）：
# - vt：macOS 的 videotoolbox，scale_vt 带 color_transfer 等（VTPixelTransferSession 在 GPU 上缩放、映射，高光
#   柔和地压下来）。硬件解码的帧直接进去，硬件解不了、ffmpeg 退回软解的经 hwupload 传上去（同一个设备的硬件帧
#   hwupload 原样放过），所以两种情况都能放。4K HDR10 的样片按小电视的参数转 6 秒：CPU 0.5 秒（不映射的 1.6 秒，
#   缩放也在 GPU 上了）。只用于 4:2:0 的 10 位画面（取回来的是 p010）。
# - sws：ffmpeg 8 起 swscale 自己的色彩管理（scale 的 out_transfer 等，intent=perceptual 是按母版的峰值亮度
#   压高光；默认的 relative_colorimetric 是剪掉）。先缩到 640×360 再映射；起来时建 3D 查找表要约 5 个 CPU 秒
#   （半秒多），之后每秒视频多花不到 0.05 个 CPU 秒。
# - zscale：带 zimg 的 ffmpeg（老一些的静态版本）的老办法，zscale 转成线性光 + tonemap=hable。
# 都不行（ffmpeg 太老）时照旧不映射。只有探测到传输特性是 HDR 的（is_hdr）才映射：不知道的当 SDR。

HDR_TRANSFERS = frozenset({"smpte2084", "arib-std-b67"})
# 电脑上转码的那一路（watch.ENCODE_SCALE：最高 720p）用 scale_vt 时的大小。
PC_VT_SIZE = "w=-2:h='min(720,ih)'"
TONEMAP_KINDS = ("vt", "sws", "zscale")
VT_DEVICE = "rootvt"
_TO_709 = "out_transfer=bt709:out_primaries=bt709:out_color_matrix=bt709:out_range=tv"
_TONEMAPS: dict[tuple[str, str], bool] = {}
_TONEMAPS_BASE: dict[str, float] = {}
# 试用的小样：一块橙色，10 位、标成 BT.2020 / PQ。不映射时出来的饱和度约 45，映射的约 90–115。
_TONEMAP_SAMPLE = ("color=c=0xa05030:s=64x64:r=1:d=1,format=yuv420p10le,"
                   "setparams=color_primaries=bt2020:color_trc=smpte2084:colorspace=bt2020nc:range=tv")
_TONEMAP_GAIN = 1.4


def is_hdr(stream: dict | None) -> bool:
    """这一路画面是 HDR 的（PQ / HLG）：探测到的传输特性说了算，没探测到的当 SDR。"""
    return bool(stream) and stream.get("trc") in HDR_TRANSFERS


def tonemap_vf(kind: str, sw_scale: str, vt_size: str) -> str:
    """缩放加色调映射的 -vf（出来是 8 位 yuv420p 的 BT.709）。sw_scale 是软件缩放（scale=…），vt_size 是 scale_vt
    的 w=…:h=…（两个缩出来一样大）；kind 不认识时空的。都是先缩小再映射。"""
    if kind == "vt":
        # hwdownload 取回的帧标着 BT.709，后面的 scale 只转成 8 位（不写 out_color_matrix 时它会照输入那一头
        # 商量好的 bt2020nc 再转一次矩阵）。
        return (f"hwupload,scale_vt={vt_size}:color_matrix=bt709:color_primaries=bt709:color_transfer=bt709,"
                "hwdownload,format=p010le,scale=out_color_matrix=bt709:out_range=tv,format=yuv420p")
    if kind == "sws":
        return f"{sw_scale},format=yuv420p10le,scale={_TO_709}:intent=perceptual,format=yuv420p"
    if kind == "zscale":
        return (f"{sw_scale},zscale=t=linear:npl=100,format=gbrpf32le,zscale=p=bt709,tonemap=hable:desat=0,"
                "zscale=t=bt709:m=bt709:r=tv,format=yuv420p")
    return ""


def tonemap_input(kind: str, hwaccel: str = "") -> list[str]:
    """色调映射要在 -i 前面加的参数：vt 要一个 videotoolbox 设备给 hwupload / scale_vt，有硬件解码（hwaccel）时
    解出来的帧留在 GPU 上（-hwaccel_output_format），不先取回来。"""
    if kind != "vt":
        return []
    args = ["-init_hw_device", f"videotoolbox={VT_DEVICE}", "-filter_hw_device", VT_DEVICE]
    if hwaccel == "videotoolbox":
        args += ["-hwaccel", "videotoolbox", "-hwaccel_device", VT_DEVICE, "-hwaccel_output_format", "videotoolbox_vld"]
    return args


def _saturation(ffmpeg: str, kind: str, run) -> float | None:
    """小样过 kind 的映射（kind 为空：不映射，只转成 8 位）后的平均饱和度；ffmpeg 出错、没有这个滤镜时 None。"""
    chain = tonemap_vf(kind, "scale=64:64", "w=64:h=64") if kind else "format=yuv420p"
    args = [ffmpeg, "-hide_banner", "-nostdin", "-loglevel", "error", *tonemap_input(kind),
            "-f", "lavfi", "-i", _TONEMAP_SAMPLE, "-frames:v", "1",
            "-vf", chain + ",signalstats,metadata=print:file=-", "-f", "null", "-"]
    try:
        done = run(args, capture_output=True, timeout=20)
    except (OSError, subprocess.SubprocessError):
        return None
    out = b"".join(x for x in (done.stdout, done.stderr) if isinstance(x, bytes)).decode("utf-8", "replace")
    found = re.search(r"SATAVG=([0-9.]+)", out)
    return float(found.group(1)) if done.returncode == 0 and found else None


def tonemap_works(ffmpeg: str, kind: str, run=subprocess.run) -> bool:
    """这个 ffmpeg 做不做得了 kind 的色调映射：实际跑一次小样，出来的饱和度要比不映射的高出一截（不只是认得
    这些选项）。每个 ffmpeg、每种只试一次。"""
    key = (ffmpeg, kind)
    found = _TONEMAPS.get(key)
    if found is None:
        base = _TONEMAPS_BASE.get(ffmpeg)
        if base is None:
            base = _TONEMAPS_BASE[ffmpeg] = _saturation(ffmpeg, "", run) or 0.0
        mapped = _saturation(ffmpeg, kind, run) if base > 0 else None
        found = _TONEMAPS[key] = mapped is not None and mapped >= base * _TONEMAP_GAIN
    return found


def tonemap_for(ffmpeg: str, video: dict | None, hwaccel: str = "", run=subprocess.run) -> str:
    """HDR 的画面用哪种色调映射（"vt" / "sws" / "zscale"）；不是 HDR、这个 ffmpeg 哪种都做不了时空的。
    vt 只在有 videotoolbox 硬件解码（tv_hwaccel，只在 macOS 上）、画面是 4:2:0 时用。"""
    if not ffmpeg or not is_hdr(video):
        return ""
    pix = video.get("pix") or ""
    for kind in TONEMAP_KINDS:
        if kind == "vt" and (hwaccel != "videotoolbox" or (pix and "420" not in pix and pix != "p010le")):
            continue
        if tonemap_works(ffmpeg, kind, run=run):
            return kind
    return ""


def tv_args(ffmpeg: str, url: str, offset: float, media: dict | None, ext: str, hwaccel: str = "",
            tonemap: str = "") -> list[str]:
    """片库的视频推给电视服务的 ffmpeg 参数：按实时速度（-re）读 url（只给本机的 raw 地址），从 offset 秒起，
    写 MPEG-TS 到标准输出（和 stream.py 的一样，由 stream.pump 转给电视服务）。tonemap：HDR 的画面用哪种色调映射
    （tonemap_for；空的不映射）。"""
    video = first_video(media)
    audio, _ = audio_choice(media, ext)
    known = bool((media or {}).get("streams"))
    copy = video is not None and video.get("c") == "h264" and not _deep(video) and not video.get("noct") \
        and 0 < int(video.get("h") or 0) <= TV_COPY_HEIGHT
    tonemap = tonemap if video is not None and not copy and tonemap in TONEMAP_KINDS else ""
    args = [ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin"]
    if tonemap == "vt":
        args += tonemap_input(tonemap, hwaccel)
    elif hwaccel and not copy and (video is not None or not known):
        args += ["-hwaccel", hwaccel]
    args += ["-re", "-protocol_whitelist", "http,tcp", "-ss", f"{max(0.0, float(offset)):.3f}", "-i", url]
    if known and video is None:
        # 只有声音的文件：补一路黑场。
        args += ["-f", "lavfi", "-i", f"color=c=black:s={TV_WIDTH}x{TV_HEIGHT}:r=25"]
    if known and audio is None:
        # 没有声音：补一路静音。
        args += ["-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo"]
    if known:
        args += ["-map", f"0:{video['i']}" if video is not None else "1:v",
                 "-map", f"0:{audio['i']}" if audio is not None else f"{1 if video is not None else 2}:a"]
        if video is None or audio is None:
            args += ["-shortest"]
    else:
        args += ["-map", "0:v:0", "-map", "0:a:0?"]
    if copy:
        args += ["-c:v", "copy"]
    else:
        scale = f"scale={TV_WIDTH}:{TV_HEIGHT}:force_original_aspect_ratio=decrease:force_divisible_by=2:flags=bilinear"
        # scale_vt 没有 force_original_aspect_ratio：比 16:9 宽的按宽缩到 640，别的按高缩到 360（-2：偶数）。
        fit = f"gte(iw*{TV_HEIGHT},ih*{TV_WIDTH})"
        vt_size = f"w='if({fit},{TV_WIDTH},-2)':h='if({fit},-2,{TV_HEIGHT})'"
        args += ["-vf", tonemap_vf(tonemap, scale, vt_size) if tonemap else f"{scale},format=yuv420p",
                 "-fpsmax", str(TV_FPS_MAX), "-c:v", "libx264", "-preset", "ultrafast", "-tune", "zerolatency",
                 "-crf", "23", "-maxrate", "2M", "-bufsize", "4M", "-g", "60", "-threads", "2"]
    args += ["-c:a", "aac", "-ac", "2", "-ar", "48000", "-b:a", "128k", "-sn", "-dn",
             "-f", "mpegts", "pipe:1"]
    return args


def start_tv_process(args: list[str]) -> subprocess.Popen:
    """起小电视那一路的 ffmpeg：参数列表、不经 shell；回环地址不走代理（proxyenv）。"""
    from ..proxyenv import loopback_bypass
    return subprocess.Popen(args, stdout=subprocess.PIPE, stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                            env=loopback_bypass(os.environ))


def tv_start(relay, iid: str, offset: float):
    """web.py 的 _start：投屏位里是片库的视频时起 ffmpeg。relay.library_starter（测试换成假的）收参数列表。"""
    from .bilibili import SourceError
    library = wired(relay)
    args = library.tv_command(iid, offset) if library is not None else None
    if args is None:
        raise SourceError("片库里没有这个视频了", permanent=True)
    starter = getattr(relay, "library_starter", None) or start_tv_process
    return starter(args)


def _viewers(relay) -> dict:
    """每台设备（slot）上片库的视频是谁点的：进度记在他名下；重启后没有记录时记给设备主人。"""
    return relay.__dict__.setdefault("_library_viewers", {})


def _tv_video(library: "Library", item: dict):
    from .state import Video
    duration = float((library.media_of(item["id"]) or {}).get("dur") or 0)
    return Video(bvid=item["id"], title=library.tv_title(item), duration=int(duration), pubdate=0, site="library")


def _tv_cast(relay, dev: dict, library: "Library", item: dict, position: float = 0.0):
    """把 item 放进 dev 的投屏位（从 position 秒接着放）；返回放进去的 Video。"""
    video = _tv_video(library, item)
    cast = relay._cast_of(dev)
    cast.set_cast(video)
    if position > 0:
        cast.save_cast_position(video.bvid, position)
    cast.save()
    return video


def play_tv(relay, caller, dev: dict, iid, *, session_id: str = "") -> dict:
    """POST /api/play 播到小电视（home.play）：放进它的投屏位，从上次看到的地方接着放（电脑上、小电视上看的都算），
    快放完了的从头放。访客不行。"""
    library = wired(relay)
    if library is None or caller.guest or caller.user is None:
        return {"ok": False, "reason": "failed", "error": "片库只给家里人看"}
    uid = str(caller.user) if getattr(relay, "tenant", False) else "default"
    vault_store = getattr(relay, "vault", None)
    if vault_store is not None:
        hidden = vault_store.all_hidden_hashes(exclude_unlocked_for=(uid, session_id))
        if hidden and isinstance(iid, str) and is_library_item_hidden(library, hidden, iid):
            return {"ok": False, "reason": "failed", "error": "内容已隐藏或保险箱已锁定"}
    item = library.item(iid) if isinstance(iid, str) else None
    if item is None:
        return {"ok": False, "reason": "failed", "error": "片库里没有这个视频（可能刚重新扫描过，刷新一下）"}
    if vault_store is not None and hidden and is_library_item_hidden(library, hidden, item):
        return {"ok": False, "reason": "failed", "error": "内容已隐藏或保险箱已锁定"}
    kids_store = getattr(relay, "kids", None)
    if kids_store is not None:
        kr = kids_store.restriction(uid)
        if kr["enabled"]:
            if kr["limit_reached"]:
                return {"ok": False, "reason": "failed", "error": "今日观影时长已达上限"}
            libtags = getattr(relay, "libtags", None)
            utags = libtags.user_map(uid) if libtags is not None else None
            if not library._kids_allows(item, kr["allowed_tags"], utags):
                return {"ok": False, "reason": "failed", "error": "儿童模式下不允许播放该内容"}
    if not Library.playable(item):
        return {"ok": False, "reason": "failed", "error": "这个文件放不了（里面没有画面也没有声音）"}
    key = "lib:" + item["id"]
    store = getattr(relay, "pc_progress", None)
    # 电脑上的游标（_pc_cursor）会被 pc_sync 一直写回去：换到小电视上看了，就不再要它。
    relay._pc_cursor.pop((caller.user, key), None)
    saved = store.get(caller.user, key) if store is not None else None
    position = float((saved or {}).get("position") or 0)
    video = _tv_video(library, item)
    from . import home         # home 引用 voicecmds，voicecmds 引用 voicelib，voicelib 引用这里：用到时再引
    if home.finished(position, float(video.duration or (saved or {}).get("duration") or 0),
                     item["id"] in ((saved or {}).get("done") or [])):
        position = 0.0         # 看完了的从头放（和电脑上一样，web.py 的 _pc_library）
    _viewers(relay)[dev["slot"]] = caller.user
    _tv_cast(relay, dev, library, item, position)
    relay.log(f"片库的「{item['title']}」播到{dev['name']}" + (f"，从 {int(position)} 秒接着放" if position else ""))
    relay._event(dev, "cast")
    answer = {"ok": True, "title": video.title, "at": relay.clock()}
    if position:
        answer["resume"] = round(position, 1)
    return answer


def tv_progress(relay, dev: dict, video, position: float, done: bool = False) -> None:
    """小电视上看到了 position 秒（done：这一集看完了）：记进 pc-progress.json 的 lib:<id>，「继续观看」里写设备名。"""
    store, library = getattr(relay, "pc_progress", None), getattr(relay, "library", None)
    user = _viewers(relay).get(dev.get("slot")) or dev.get("owner")
    if store is None or library is None or user is None:
        return
    item = library.item(video.bvid)
    if item is None:
        return
    key = "lib:" + item["id"]
    duration = float(video.duration or 0)
    if done:
        store.mark_done(user, key, item["id"])
        position = duration or position
    shown = library.shown(item)
    name = shown["name"] or item.get("title") or ""
    store.put(user, key, {"channel": "cast", "bvid": item["id"], "site": "library",
                          "title": item.get("title") if item.get("kind") == "episode" else name, "name": name,
                          "duration": duration, "position": round(max(0.0, float(position)), 1),
                          "device": dev.get("name") or "小电视"})
    if not done:
        library.pre.near_end(item["id"], float(position), duration)     # 快放完：预读下一集的开头


def tv_finished(relay, dev: dict, video, offset: float, outcome: str, elapsed: float) -> str:
    """小电视上片库的这一路停了（web.py 的 finish_cast）：记进度；放完一集、有下一集时换成下一集（"next"，电视服务
    重新打开投屏台就是它，不切回原来的台）。离结尾还远就「放完」的当作断了（"failed"）。返回 finish_cast 接着用的结果。"""
    position = offset + elapsed
    library = getattr(relay, "library", None)
    early = outcome == "ended" and video.duration and position < video.duration - TV_END_SLACK_S
    # 一开头就「放完」的照旧算放完（见 TV_SHORT_S），除非这一路里网盘明说读不了（组件还没起来、断网）：
    # 那是断了，不是放完了，不能一集一集往下跳。
    broken = early and library is not None and library.drive_failed_since(video.bvid, time.monotonic() - elapsed - TV_FAIL_GRACE_S)
    if early and (elapsed >= TV_SHORT_S or broken):
        relay.log(f"片库的一路在 {int(position)} 秒提前结束了（共 {int(video.duration)} 秒），从那里接着放")
        outcome = "failed"
    if outcome != "ended":
        tv_progress(relay, dev, video, position)
        return outcome
    tv_progress(relay, dev, video, position, done=True)
    item = library.item(video.bvid) if library is not None else None
    upcoming = library.neighbor(item, 1) if item is not None else None
    if upcoming is None:
        return outcome
    fresh = _tv_cast(relay, dev, library, upcoming)
    relay.log(f"片库：接着放下一集「{upcoming['title']}」")
    relay._loading(dev, CAST_ID, relay._state_of(dev), fresh)
    return "next"


def tv_step(relay, dev: dict, video, step: int, entry: dict | None) -> dict | None:
    """遥控的「下一个」（step 1）/「上一个」（−1）在片库的剧集上：换成同一部剧的下一集 / 上一集，掐断正在推的那一路
    （电视服务重新打开投屏台就是它）。没有那一集时 None（「下一个」照投屏的办法收场，「上一个」说已经是第 1 集）。
    往后换时这一集算看完了。"""
    library = getattr(relay, "library", None)
    item = library.item(video.bvid) if library is not None else None
    target = library.neighbor(item, step) if item is not None else None
    if target is None:
        return None
    if step > 0:
        tv_progress(relay, dev, video, video.duration, done=True)
    if entry is not None:
        # 先标上，免得旧的那一路的 tick 又把进度存回去。
        entry["abort"] = "换一集"
    fresh = _tv_cast(relay, dev, library, target)
    relay._bridge.pop((dev["slot"], CAST_ID), None)
    relay._loading(dev, CAST_ID, relay._state_of(dev), fresh)
    if relay._paused_on(dev, CAST_ID) is not None:
        # 暂停着换集：结束暂停，电视服务重新打开投屏台就是换好的那一集。
        relay._paused.pop(dev["slot"], None)
        relay._event(dev, "resume")
    elif entry is not None:
        relay._cut(CAST_ID, entry, "换到下一集" if step > 0 else "换到上一集")
    return {"ok": True, "at": relay.clock(), "title": fresh.title}


def tv_episode(relay, video) -> dict:
    """设备上「正在加载 / 正在播」要画的第几集、共几集（web.py 的 _describe）；不是剧集或只有一集时为空。"""
    library = getattr(relay, "library", None)
    item = library.item(video.bvid) if library is not None else None
    place = library.place(item) if item is not None else {}
    # 真实集号、这个版本这一季收录了几集（libversions.py）；只有一集时不画。
    return place if place.get("total", 0) >= 2 else {}


# ---------------------------------------------------------------- HTTP

_FILE = re.compile(r"^/api/library/file/([0-9a-f]{16})$")
_ART = re.compile(r"^/api/library/art/([0-9a-f]{16})$")
_EP_THUMB = re.compile(r"^/api/library/thumb/([0-9a-f]{16})$")
_PREVIEW = re.compile(r"^/api/library/preview/([0-9a-f]{16})$")
_DETAILS = re.compile(r"^/api/library/details/([0-9a-f]{16})$")
_CHAPTERS = re.compile(r"^/api/library/chapters/([0-9a-f]{16})$")
_CUSTOM_ART = re.compile(r"^/api/library/custom-art/(custom-[0-9a-f]{12}-(?:poster|backdrop)-\d{1,12}\.(?:jpg|png|webp))$")
_SUBS = re.compile(r"^/api/library/subs/([0-9a-f]{16})/(\d{1,3})\.vtt$")
_RAW = re.compile(r"^/api/library/raw/([0-9a-f]{16})$")
_META_ART = re.compile(r"^/api/library/meta-art/((?:s[0-9a-f]{12}(?:-\d{1,2})?|m[0-9a-f]{16}))$")
_THUMB = re.compile(r"^/api/admin/library/douban/thumb/(\d{1,12})$")
_TMDB_THUMB = re.compile(r"^/api/admin/library/tmdb/thumb/(tv|movie)-(\d{1,10})$")


def wired(relay) -> "Library | None":
    """relay.library，设好 ffmpeg、令牌密钥和端口（attach 已经设过；测试里直接挂上去的在这里补上）。"""
    library = getattr(relay, "library", None)
    if library is not None and library.secret is None:
        library.wire(getattr(relay, "ffmpeg", ""), getattr(relay, "key", ""),
                     lambda: getattr(relay, "manage_port", 0))
    return library


def loopback(handler) -> bool:
    """这个请求是本机直接连进来的（中转自己的 ffmpeg）：对方是 127.0.0.1 / ::1，而且不是经前端转进来的
    （server/front.py 一定加 X-Real-IP 和 X-Forwarded-Proto）。"""
    peer = (handler.client_address or ("",))[0]
    return peer in ("127.0.0.1", "::1", "::ffff:127.0.0.1") and not any(handler.headers.get(h) for h in FORWARDED_HEADERS)


def raw(handler, relay, path: str) -> bool:
    """GET /api/library/raw/<id>?t=<令牌>：中转自己的 ffmpeg 取片库的文件（按 Range）。只认本机直接连进来的、
    令牌对得上且没过期的；别的一律 404。不看登录（ffmpeg 没有 cookie），在登录检查之前处理。"""
    if not path.startswith("/api/library/raw/"):
        return False
    library = wired(relay)
    match = _RAW.match(path)
    if library is None or match is None or not loopback(handler) \
            or not library.raw_ok(match.group(1), handler._query().get("t")):
        handler._not_found()
        return True
    query = handler._query()
    library.serve_file(handler, match.group(1), raw=True, warm=query.get("w") == "1", pre=query.get("p") == "1",
                       thumb=query.get("g") == "1")
    return True


def _recent_seasons(relay, library: Library, user: int) -> tuple[dict[str, int], dict[str, str]]:
    """(剧的键 → 这个人最近看的那一集是第几季, 剧的键 → 那一集的版本键)（pc-progress.json 的 lib:<id>，最近的在前）。"""
    store = getattr(relay, "pc_progress", None)
    found: dict[str, int] = {}
    versions: dict[str, str] = {}
    if store is None:
        return found, versions
    manual = library.versions.load()["items"]
    for key, _rec in store.rows(user):
        item = library.item(key[4:]) if key.startswith("lib:") else None
        if item is not None and item.get("kind") == "episode":
            show = library.show_key(item.get("show") or "")
            if show not in found:
                found[show] = int(item.get("season") or 1)
                versions[show] = library.ver_of(item, manual)[0]
    return found, versions


def _hidden_hashes_for(handler, relay, caller) -> set[str]:
    vault = getattr(relay, "vault", None)
    if vault is None or caller is None:
        return set()
    all_fn = getattr(vault, "all_hidden_hashes", None)
    if not callable(all_fn):
        return set()
    uid = ""
    if getattr(relay, "tenant", False) and caller.user is not None:
        uid = str(caller.user)
    elif not getattr(relay, "tenant", False):
        uid = "default"
    sid = handler._session_id() if hasattr(handler, "_session_id") else ""
    try:
        return all_fn(exclude_unlocked_for=(uid, sid) if uid else None)
    except Exception:  # noqa: BLE001
        return set()


def get(handler, relay, caller, path: str) -> bool:
    """GET /api/library、/api/library/history、/api/library/file/<id>、/api/library/art/<id>、/api/library/thumb/<id>（分集
    封面）：只给登录的家里人（访客、没登录、云端 404）。"""
    if path != "/api/library" and not path.startswith("/api/library/"):
        return False
    library = getattr(relay, "library", None)
    if library is None or caller is None or caller.guest or (getattr(relay, "tenant", False) and caller.user is None):
        handler._not_found()
        return True
    hidden = _hidden_hashes_for(handler, relay, caller)
    uid = str(caller.user) if (getattr(relay, "tenant", False) and caller.user is not None) else "default"
    kids_store = getattr(relay, "kids", None)
    kr = kids_store.restriction(uid) if kids_store is not None else {"enabled": False, "limit_reached": False, "allowed_tags": set()}
    kids_on = bool(kr.get("enabled"))
    kids_tags = kr["allowed_tags"] if kids_on else None
    libtags = getattr(relay, "libtags", None)
    user_tags = libtags.user_map(uid) if (kids_on and libtags is not None) else None

    def _kids_blocks_id(iid: str) -> bool:
        if not kids_on:
            return False
        found = library.item(iid)
        if found is None:
            return False
        return not library._kids_allows(found, kids_tags, user_tags)

    if path == "/api/library":
        fresh = handler._query().get("open") == "1" and library.freshen()
        answer = library.view(
            *_recent_seasons(relay, library, caller.user if caller.user is not None else 0),
            hidden_hashes=hidden,
            kids_tags=kids_tags,
            user_tags=user_tags,
        )
        if fresh:
            # 后台线程可能刚把它从队里取走、还没标「正在扫」：照样告诉页面「排上了」，页面才会接着刷新。
            answer["scan"]["queued"] = max(1, answer["scan"].get("queued") or 0)
        answer["admin"] = caller.role == "admin"
        if answer["admin"]:
            # 备用的 TMDB：只说填了没有、有没有出错，从不带密钥。
            answer["tmdb"] = library.tmdb.state()
        handler._json(answer)
        return True
    if path == "/api/library/history":
        handler._json(history(relay, caller, hidden_hashes=hidden, kids_tags=kids_tags, user_tags=user_tags))
        return True
    if path == "/api/library/cache":
        handler._json(library.cache_view(hidden_hashes=hidden))
        return True
    if path == "/api/library/duplicates":
        handler._json(library.duplicates(is_admin=(caller.role == "admin"), hidden_hashes=hidden))
        return True
    match = _DETAILS.match(path)
    if match:
        if hidden and is_library_item_hidden(library, hidden, match.group(1)):
            handler._json({"ok": False, "error": "没有这个视频"}, 404)
            return True
        if _kids_blocks_id(match.group(1)):
            handler._json({"ok": False, "error": "儿童模式下不允许访问该内容"}, 403)
            return True
        detail = wired(relay).details_view(match.group(1))
        if detail is None:
            handler._json({"ok": False, "error": "没有这个视频"}, 404)
        else:
            handler._json(detail)
        return True
    match = _CHAPTERS.match(path)
    if match:
        iid = match.group(1)
        if hidden and is_library_item_hidden(library, hidden, iid):
            handler._not_found()
            return True
        if _kids_blocks_id(iid):
            handler._json({"ok": False, "error": "儿童模式下不允许访问该内容"}, 403)
            return True
        handler._json({"ok": True, "id": iid, "chapters": wired(relay).chapters(iid)})
        return True
    match = _PREVIEW.match(path)
    if match:
        if hidden and is_library_item_hidden(library, hidden, match.group(1)):
            handler._not_found()
            return True
        if _kids_blocks_id(match.group(1)):
            handler._json({"ok": False, "error": "儿童模式下不允许访问该内容"}, 403)
            return True
        wired(relay).serve_preview(handler, match.group(1), handler._query().get("t"))
        return True
    match = _CUSTOM_ART.match(path)
    if match:
        art_name = match.group(1)
        if hidden:
            mapping = library._load_custom_art()
            for owner_key, slots in mapping.items():
                if isinstance(slots, dict) and art_name in slots.values():
                    if is_library_item_hidden(library, hidden, owner_key):
                        handler._not_found()
                        return True
        library.serve_custom_art(handler, art_name)
        return True
    match = _FILE.match(path)
    if match:
        if hidden and is_library_item_hidden(library, hidden, match.group(1)):
            handler._not_found()
            return True
        if kids_on:
            if kr["limit_reached"]:
                handler._json({"ok": False, "error": "今日观影时长已达上限"}, 403)
                return True
            if _kids_blocks_id(match.group(1)):
                handler._json({"ok": False, "error": "儿童模式下不允许播放该内容"}, 403)
                return True
        library.serve_file(handler, match.group(1))
        return True
    match = _ART.match(path)
    if match:
        if hidden and is_library_item_hidden(library, hidden, match.group(1)):
            handler._not_found()
            return True
        library.serve_art(handler, match.group(1))
        return True
    match = _EP_THUMB.match(path)
    if match:
        if hidden and is_library_item_hidden(library, hidden, match.group(1)):
            handler._not_found()
            return True
        library.thumbs.serve(handler, match.group(1))
        return True
    match = _META_ART.match(path)
    if match:
        if hidden and is_library_item_hidden(library, hidden, match.group(1)):
            handler._not_found()
            return True
        library.serve_meta_art(handler, match.group(1))
        return True
    if path.startswith("/api/library/douban") and libdouban.get(handler, library, caller, path):
        # 片库的「豆瓣」页（libdouban.py）：榜单、一部的短评和推荐、经中转的海报。
        return True
    match = _SUBS.match(path)
    if match:
        if hidden and is_library_item_hidden(library, hidden, match.group(1)):
            handler._not_found()
            return True
        if _kids_blocks_id(match.group(1)):
            handler._json({"ok": False, "error": "儿童模式下不允许访问该内容"}, 403)
            return True
        after = handler._query().get("after")
        try:
            after = float(after) if after is not None else None
        except ValueError:
            after = None
        wired(relay).serve_subs(handler, match.group(1), int(match.group(2)),
                                after if after is not None and math.isfinite(after) else None)
        return True
    handler._not_found()
    return True


def admin_post(handler, relay, path: str) -> bool:
    """POST /api/admin/library/export-nfo {id?, show_id?, overwrite?}：只给管理员（别人 404，和 admin.py 一样）。"""
    if path != "/api/admin/library/export-nfo":
        return False
    body = handler._body()
    caller = handler._caller()
    if caller is None or caller.role != "admin" or caller.user is None:
        handler._not_found()
        return True
    if body is None or not isinstance(body, dict):
        handler._json({"ok": False, "error": "请求格式不对"}, 400)
        return True
    library = getattr(relay, "library", None)
    if library is None:
        handler._json({"ok": False, "error": "只有自建和电脑客户端有片库"})
        return True
    item_id = body.get("id") if "id" in body else None
    show_id = body.get("show_id") if "show_id" in body else None
    overwrite = body.get("overwrite", False)
    if not isinstance(overwrite, bool):
        handler._json({"ok": False, "error": "请求格式不对"}, 400)
        return True
    answer = library.export_nfo(item_id=item_id, show_id=show_id, overwrite=overwrite)
    if answer.get("ok") and answer.get("written") and getattr(relay, "accounts", None) is not None:
        target = str(item_id or show_id or "")[:16]
        relay.accounts.audit("library.export_nfo", caller.user, handler._ip(), "library",
                             target, str(answer.get("path") or "")[:40])
    handler._json(answer)
    return True


def cache_post(handler, relay, caller, path: str) -> bool:
    """POST /api/library/cache/prefetch、/api/library/cache/drop：只给登录的家里人（访客、没登录、云端 404）。"""
    if path not in ("/api/library/cache/prefetch", "/api/library/cache/drop"):
        return False
    library = getattr(relay, "library", None)
    if library is None or caller is None or caller.guest or caller.user is None:
        handler._not_found()
        return True
    body = handler._body()
    if body is None or not isinstance(body, dict):
        handler._json({"ok": False, "error": "请求格式不对"}, 400)
        return True
    if path == "/api/library/cache/prefetch":
        code, payload = library.cache_prefetch(body)
    else:
        code, payload = library.cache_drop(body)
    handler._json(payload, code)
    return True


def home_rows(
    relay,
    caller,
    *,
    hidden_hashes: set[str] | None = None,
    kids_tags: set[str] | None = None,
    user_tags: dict | None = None,
) -> list[dict]:
    """首页「我的片库」那一排：最近加进来的。"""
    library = getattr(relay, "library", None)
    if library is None or caller.guest or caller.user is None:
        return []
    rows = []
    for item in library.recent(hidden_hashes=hidden_hashes, kids_tags=kids_tags, user_tags=user_tags):
        episode = item["kind"] == "episode"
        shown = library.shown(item)
        folder = item["path"].rpartition("/")[0]
        if episode:
            folder = version_folder(item["path"], item.get("show") or "") or folder
        source_id = item.get("source") or ""
        open_target = ({"show": library.show_key(item.get("show") or ""), "source_id": source_id, "folder": folder}
                       if episode else {"item": item["id"], "source_id": source_id, "folder": folder})
        rows.append({"id": f"lib:{item['id']}", "kind": "library", "title": shown["name"],
                     "subtitle": item["title"] if episode else (str(item["year"]) if item.get("year") else "片库"),
                     "source": "library", "source_id": source_id, "folder": folder,
                     "playable": Library.playable(item),
                     "art": {"url": shown["art"], "ratio": "poster"},
                     "open": open_target,
                     "play": {"kind": "library", "id": item["id"], "playable": Library.playable(item)}})
    return rows


# ---------------------------------------------------------------- 片库的播放历史

def history(
    relay,
    caller,
    *,
    hidden_hashes: set[str] | None = None,
    kids_tags: set[str] | None = None,
    user_tags: dict | None = None,
) -> dict:
    """GET /api/library/history：这个人在片库里看过的（pc-progress.json 的 lib:<id>：电脑上、小电视上看的都记在那里），
    最近的在前，一集一行（「继续观看」一部剧只留最近的那一集，这里不合并）。条目不在片库里了的不显示，记录留着（重新
    扫描回来了照旧）。每行：id、kind（movie / episode / video）、name（剧名或片名，对上豆瓣的用豆瓣的，shown）；
    剧集再有 season、seasons（片库里这部剧有几季，页面上不止一季才写第几季）、episode（第几集）、title（这一集的名字）；
    art（history_art）、position、duration、at、finished（home.finished：离结尾不到 PROGRESS_END_S 秒，或记过看完了）、
    device（在小电视上看的是那台的名字，电脑上看的为空）、playable。"""
    from . import home         # home 引用 voicecmds，voicecmds 引用 voicelib，voicelib 引用这里：用到时再引
    library = getattr(relay, "library", None)
    store = getattr(relay, "pc_progress", None)
    rows: list[dict] = []
    if library is None or store is None:
        return {"ok": True, "items": rows}
    shows: dict[str, list[dict]] = {}
    for key, rec in store.rows(caller.user):
        item = library.item(key[4:]) if key.startswith("lib:") else None
        if item is None:
            continue
        if hidden_hashes and is_library_item_hidden(library, hidden_hashes, item):
            continue
        if kids_tags is not None and not library._kids_allows(item, kids_tags, user_tags):
            continue
        position, duration = float(rec.get("position") or 0), float(rec.get("duration") or 0)
        done = item["id"] in (rec.get("done") or [])
        name = library.shown(item)["name"] or item.get("title") or ""
        row = {"id": item["id"], "kind": item["kind"], "name": name, "title": item.get("title") or "",
               "position": int(position), "duration": int(duration), "at": rec.get("at") or 0,
               "finished": home.finished(position, duration, done), "device": rec.get("device") or "",
               "playable": Library.playable(item)}
        episodes = None
        if item["kind"] == "episode":
            episodes = shows.get(library.meta_key(item))
            if episodes is None:
                episodes = shows[library.meta_key(item)] = library.episodes_of(item)
            seasons = len({int(ep.get("season") or 1) for ep in episodes})
            if seasons > 1:
                # 豆瓣一季一个条目（「X医生 第二季」）：后面另写第几季，名字里不重复。
                row["name"] = clean_title(_SEASON_WORD.sub(" ", name)) or name
            # 真实集号；认不出集号的不拿队列里的位置冒充（None，页面写这一集的名字）。
            row.update(season=int(item.get("season") or 1), seasons=seasons, episode=item.get("episode"))
        row["art"] = library.history_art(item, episodes)
        rows.append(row)
    return {"ok": True, "items": rows}


def history_remove(relay, caller, body: dict) -> dict:
    """POST /api/library/history/remove {id} 删一条，{all: true} 清空这个人片库的播放历史（只动 pc-progress.json 里
    他自己的 lib: 记录，B 站、YouTube 的不动，片子本身从来不碰）。删了的那一集看到哪里、「看过」的勾都一起忘掉；
    电脑上的游标（_pc_cursor）也去掉，不然 pc_sync 又把它写回去。"""
    store = getattr(relay, "pc_progress", None)
    if store is None:
        return {"ok": True, "removed": 0}
    if body.get("all") is True:
        keys = [k for (who, k) in list(relay._pc_cursor) if who == caller.user and k.startswith("lib:")]
        for k in keys:
            relay._pc_cursor.pop((caller.user, k), None)
        removed = store.forget_prefix(caller.user, "lib:")
    else:
        iid = body.get("id")
        if not isinstance(iid, str) or not _ID.match(iid):
            return {"ok": False, "error": "请求格式不对"}
        key = "lib:" + iid
        relay._pc_cursor.pop((caller.user, key), None)
        removed = 1 if store.get(caller.user, key) is not None else 0
        store.forget(caller.user, key)
    relay.forget_home(caller)            # 首页的「继续观看」跟着变
    return {"ok": True, "removed": removed}


def _proxy(relay) -> str:
    """TMDB 经「设置 → YouTube」里填的代理（和网盘组件的下载一样，clouddrive._proxy）；没填、读不了设置是 ""。"""
    if getattr(relay, "selfhost_data", None) is None:
        return ""
    try:
        from . import ytsettings
        config, _ = ytsettings._config(relay)
    except Exception:  # noqa: BLE001 —— 读不了设置就不经代理，TMDB 连不上也只是没有备用的资料
        return ""
    return config.youtube_proxy or ""


def attach(relay, start: bool = True) -> Library | None:
    """自建 / 电脑客户端：挂在 relay.library 上，开定时扫描。云端不建。"""
    if relay.selfhost is None or relay.accounts is None:
        return None
    library = Library(
        Path(relay.accounts.path).parent,
        log=lambda message: relay.log(message),
        on_new_items=getattr(relay, "_on_library_new_items", None),
    )
    library.tmdb.proxy = lambda: _proxy(relay)
    relay.library = library
    wired(relay)
    library.watching = lambda: _watching(relay)
    library.pre.progress = lambda: getattr(relay, "pc_progress", None)
    if start:
        library.pre.start()
        library.thumbs.start()
        threading.Thread(target=library.run_forever, name="library", daemon=True).start()
        threading.Thread(target=library.run_meta, name="library-meta", daemon=True).start()
        threading.Thread(target=library.run_warm, name="library-warm", daemon=True).start()
        threading.Thread(target=library.boards.run, name="library-douban", daemon=True).start()
    return library


def _watching(relay) -> bool:
    """电脑上有人在看（或正在起播）：直播、B 站、片库，watch.py 的哪一路都算（预热不和它抢网）。"""
    watch = getattr(relay, "watch", None)
    return watch is not None and any(stream.alive for stream in watch.streams())
