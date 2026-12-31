"""拼音首字母索引（纯 Python 标准库，无第三方依赖）。

用于聚合搜索的拼音首字母匹配（例如「lldq2」找到「流浪地球2」、「hnws」找到「湖南卫视」）：
- ASCII 字母和数字转为小写后原样保留。
- 常用 GB2312 二级字及影视/频道高频繁体字走精选覆盖表。
- GB2312 一级汉字按 GBK 码位（0xB0A1–0xD7F9）的 23 个拼音首字母区间查表（跳过 i/u/v）。
- 标点、空白及其他未知字符返回空串。
"""

from __future__ import annotations

from bisect import bisect_right
import re
import unicodedata

# GB2312 一级汉字的 23 个 GBK 码位起始边界（不含 i / u / v）。
_GBK_MIN = 0xB0A1
_GBK_MAX = 0xD7F9
_GBK_BOUNDS: tuple[int, ...] = (
    0xB0A1, 0xB0C5, 0xB2C1, 0xB4EE, 0xB6EA, 0xB7A2, 0xB8C1, 0xB9FE,
    0xBBF7, 0xBFA6, 0xC0AC, 0xC2E8, 0xC4C3, 0xC5B6, 0xC5BE, 0xC6DA,
    0xC8BB, 0xC8F6, 0xCBFA, 0xCDDA, 0xCEF4, 0xD1B9, 0xD4D1,
)
_GBK_LETTERS = "abcdefghjklmnopqrstwxyz"

# 高频 GB2312 二级字与影视/频道常见繁体字覆盖表。
_OVERRIDES: dict[str, str] = {
    "哪": "n", "吒": "z", "甄": "z", "嬛": "h", "囧": "j",
    "龍": "l", "夢": "m", "國": "g", "無": "w", "風": "f",
    "雲": "y", "愛": "a", "俠": "x", "戰": "z", "記": "j",
    "傳": "c", "語": "y", "書": "s", "劇": "j", "影": "y",
    "視": "s", "開": "k", "關": "g", "門": "m", "東": "d",
    "車": "c", "長": "c", "時": "s", "間": "j", "萬": "w",
    "與": "y", "學": "x", "體": "t", "點": "d", "線": "x",
    "網": "w", "電": "d", "話": "h", "機": "j", "飛": "f",
    "馬": "m", "鳥": "n", "魚": "y", "紅": "h", "藍": "l",
    "綠": "l", "黃": "h", "銀": "y", "鐵": "t", "鋼": "g",
    "劍": "j", "槍": "q", "殺": "s", "滅": "m", "偵": "z",
    "賊": "z", "魂": "h", "術": "s", "際": "j", "進": "j",
    "擊": "j", "畫": "h", "樂": "l", "華": "h", "衛": "w",
    "臺": "t", "灣": "w", "廣": "g", "蘇": "s", "滬": "h",
    "粵": "y", "奧": "a", "運": "y", "頻": "p", "數": "s",
    "碼": "m", "評": "p", "測": "c", "經": "j", "典": "d",
    "歷": "l", "懸": "x", "驚": "j", "動": "d", "綜": "z",
    "藝": "y", "紀": "j", "錄": "l", "盜": "d", "獵": "l",
    "貓": "m", "鷹": "y", "獅": "s", "鳳": "f", "鶴": "h",
}

_PINYIN_QUERY_RE = re.compile(r"[a-z0-9]{2,20}")


def char_initial(ch: str) -> str:
    """单个字符转小写拼音首字母或 ASCII 字母/数字；其余返回空串。"""
    if not ch or len(ch) != 1:
        return ""
    low = ch.lower()
    if ("a" <= low <= "z") or ("0" <= low <= "9"):
        return low
    hit = _OVERRIDES.get(ch)
    if hit is not None:
        return hit
    try:
        raw = ch.encode("gbk")
    except UnicodeEncodeError:
        return ""
    if len(raw) != 2:
        return ""
    code = (raw[0] << 8) | raw[1]
    if code < _GBK_MIN or code > _GBK_MAX:
        return ""
    idx = bisect_right(_GBK_BOUNDS, code) - 1
    return _GBK_LETTERS[idx] if 0 <= idx < len(_GBK_LETTERS) else ""


def initials(text: str) -> str:
    """NFKC 规整后拼接每个字符的拼音首字母（如「流浪地球2」→「lldq2」）。"""
    if not isinstance(text, str) or not text:
        return ""
    norm = unicodedata.normalize("NFKC", text)
    return "".join(char_initial(ch) for ch in norm)


def is_pinyin_query(flat: str) -> bool:
    """规整后的查询串是否适合按拼音首字母匹配（2–20 位 ASCII 字母数字，且至少 2 个字母）。"""
    if not isinstance(flat, str) or not _PINYIN_QUERY_RE.fullmatch(flat):
        return False
    return sum("a" <= ch <= "z" for ch in flat) >= 2
