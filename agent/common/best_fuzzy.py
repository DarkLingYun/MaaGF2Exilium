"""模糊匹配：OCR 短文案的截断、多字、错字容忍。

不依赖 `pi_common`（也不 import 任何 maa 模块），agent 代码直接
`from common.best_fuzzy import best_fuzzy` 调用；JSON 侧的通用节点在
`agent/utils/fuzzy_ocr.py`，复用的就是这里的函数。

分数取较短串在较长串上滑窗的 `SequenceMatcher` 最大 ratio；截断时短串整段命中
得 1.0，多字时 needle 是别名，同样得 1.0。真正对上的字数另算，太短的碎片不认。
"""

import unicodedata
from difflib import SequenceMatcher

# 预处理时去掉的标点/空白：OCR 常在 CJK 与英文之间插空格，活动名里也常带分隔符。
_FUZZY_STRIP = frozenset(" \t\r\n·・•-—_()（）[]【】")
_CJK_START, _CJK_END = 0x4E00, 0x9FFF
_CJK_THRESHOLD = 0.80
_ASCII_THRESHOLD = 0.85


def normalize_text(text):
    """NFKC + 去空白/标点 + 小写。OCR 常在 CJK 与英文之间插空格。

    `fuzzy_score` 用它做字面量比较；`ocr_queue` 的 normalized 模式也用它
    预处理后再跑正则（全角 ％、CJK 与数字之间的空格都能归一）。
    """
    text = unicodedata.normalize("NFKC", text or "").lower()
    return "".join(ch for ch in text if ch not in _FUZZY_STRIP)


def _fuzzy_threshold(needle):
    has_cjk = any(_CJK_START <= ord(ch) <= _CJK_END for ch in needle)
    return _CJK_THRESHOLD if has_cjk else _ASCII_THRESHOLD


def fuzzy_score(text, alias):
    """OCR 文本与别名的相似度 -> (score, matched_chars)。

    `score` 取较短串在较长串上滑窗的 SequenceMatcher 最大 ratio；
    `matched_chars` 是这一分数对应的实际字数，用来挡掉单字碎片。
    """
    a = normalize_text(text)
    b = normalize_text(alias)
    if not a or not b:
        return 0.0, 0
    if a == b:
        return 1.0, len(a)
    needle, haystack = (a, b) if len(a) <= len(b) else (b, a)
    if needle in haystack:
        return 1.0, len(needle)
    width = len(needle)
    best = 0.0
    for start in range(len(haystack) - width + 1):
        score = SequenceMatcher(None, needle, haystack[start : start + width]).ratio()
        if score > best:
            best = score
            if best >= 1.0:
                break
    return best, int(round(best * width))


def best_fuzzy(text, aliases, min_matched=2):
    """在别名列表里找最合适的 -> (alias, score)，没有达标的返回 None。

    `min_matched` 是实际对上的最少字数：1 个字的碎片（如 OCR 只认出「之」）
    即使完全落在别名里也判为不中，避免单字误匹配。
    """
    best = None
    for alias in aliases or []:
        score, matched = fuzzy_score(text, alias)
        if matched < min_matched:
            continue
        a = normalize_text(text)
        b = normalize_text(alias)
        needle = a if len(a) <= len(b) else b
        if score < _fuzzy_threshold(needle):
            continue
        if best is None or score > best[1]:
            best = (alias, score)
    return best
