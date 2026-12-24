"""通用「OCR 候选队列」：第一次命中扫一次屏，之后每命中一次消费一个。

大型活动的阶段/挑战入口、商店页签、扫荡入口都是同一件事：页面上一组同类条目，
一条一条试过去，试过的不要重试。MaaFramework 的 OCR 节点只会点「最佳」那一个，
没有「遍历 all_results」的能力，跨轮次也记不住消费到哪了，所以把队列放在 agent：

    ocr_queue_pop   识别。第一次 analyze 时在当前帧的 roi 里 OCR，把命中 expected
                    的文本按 order 排序存成队列；之后每命中一次 pop 一个并返回它的
                    box。队列空了返回未命中。
    ocr_queue_reset 动作。清空 keys 指定的队列（活动入口/商店入口各清一次）。

「清空闸门命中计数」是通用动作，和队列无关，实现在 agent/clear_hit_count.py
（`clear_hit_count`，参数 `nodes`）。

参数（custom_recognition_param）：

    key         必填。队列名。同 key 的队列跨节点共享（剧情和物资闸门读的是同一项）。
    expected    必填。匹配文案列表，含义由 match 决定。
    match       可选，默认 regex。
                  regex      按引擎 OCR 的 expected 语法（正则）匹配原始文本；
                  normalized 先 NFKC 归一化并去掉空白/标点，再跑正则。适合
                             「剧情\\d+%」这种要保留结构的进度行：全角 ％、
                             CJK 与数字间的空格都能匹配，正则里不用写 \\s*；
                  fuzzy      把 expected 当字面量，用 best_fuzzy 做截断/多字/
                             错字容忍匹配（和 fuzzy_ocr 节点同一套算法），适合
                             「挑战模式」「上篇/下篇」这类固定文案。
    min_matched 可选，默认 2。仅 fuzzy 模式：实际对上的最少字数，挡单字碎片。
    roi         可选。扫描区；不写时用节点自己的 roi（引擎解析后传入 argv.roi）。
    order       可选，默认 top。top / bottom / left / right，按命中框中心排序。
    limit       可选，默认 0（不限）。只保留前 N 项。

用法约定：本节点只负责「选哪个框」。点击是标准 `action: Click` + `target: 节点名`，
高亮/选中判定是 `roi: 节点名`；字符串引用读的是该节点上一次命中的 box，不会重新执行
本节点，所以重试点击不会多消费一项。反过来，本节点每命中一次就会 pop，**只能把它
放在确实该消费的位置**（不要放进会被 JumpBack 反复重扫的列表里）。

队列里的 box 在第一次 OCR 时冻结，后面重试不再重扫：进度百分比会变、行会闪，
按下标重算会让「当前项」漂走。
"""

import re

import common.pi_common as utils
from common.best_fuzzy import best_fuzzy, normalize_text
from maa.agent.agent_server import AgentServer
from maa.custom_action import CustomAction
from maa.custom_recognition import CustomRecognition

LOG = "OcrQueue"

MODES = ("regex", "normalized", "fuzzy")
DEFAULT_MIN_MATCHED = 2

# key -> [(text, box), ...]，box 是第一次 OCR 时引擎给的坐标
_QUEUE = {}


def _patterns(raw):
    if isinstance(raw, str):
        raw = [raw]
    return [value for value in (raw or []) if isinstance(value, str) and value]


def _mode(params):
    mode = (params.get("match") or "regex").strip().lower()
    return mode if mode in MODES else "regex"


def _min_matched(params):
    try:
        return int(params.get("min_matched", DEFAULT_MIN_MATCHED))
    except (TypeError, ValueError):
        return DEFAULT_MIN_MATCHED


def _matches(text, patterns, ignore_case=False):
    text = (text or "").strip()
    if not text:
        return False
    flags = re.IGNORECASE if ignore_case else 0
    for pattern in patterns:
        try:
            if re.search(pattern, text, flags):
                return True
        except re.error:
            if (pattern.lower() if ignore_case else pattern) in text:
                return True
    return False


def _scan(context, image, roi, expected, mode, min_matched):
    """按 mode 扫一遍 roi，返回所有命中的 (text, box)。"""
    # 非 regex 模式不能把 expected 传给引擎：normalized 要等归一化后再匹配，
    # fuzzy 的 expected 是字面量（可能含正则元字符），交给引擎会误过滤/报错。
    words = (
        utils.ocr_words(context, image, roi)
        if mode in ("normalized", "fuzzy")
        else utils.ocr_words(context, image, roi, expected)
    )
    items = []
    for text, box in words:
        box = utils.box_tuple(box)
        text = (text or "").strip()
        if not box or not text:
            continue
        if mode == "fuzzy":
            hit = best_fuzzy(text, expected, min_matched=min_matched)
        elif mode == "normalized":
            hit = _matches(normalize_text(text), expected, ignore_case=True)
        else:
            hit = _matches(text, expected)
        if hit:
            items.append((text, box))
    return items


def _sort_key(box, order):
    x, y, w, h = box
    center_x, center_y = x + w / 2, y + h / 2
    if order == "right":
        return (-center_x, center_y)
    if order == "bottom":
        return (-center_y, center_x)
    if order == "left":
        return (center_x, center_y)
    return (center_y, center_x)


@AgentServer.custom_recognition("ocr_queue_pop")
class OcrQueuePop(CustomRecognition):
    """按 expected 扫一次屏，之后每命中一次消费一个；队列空了未命中。"""

    def analyze(self, context, argv):
        try:
            return self._analyze(context, argv)
        except Exception as error:  # noqa: BLE001 - 扫描失败按未命中处理，交给管线兜底
            utils.log(LOG, f"pop failed, treated as miss: {error!r}")
            return CustomRecognition.AnalyzeResult(
                box=None, detail={"error": repr(error)}
            )

    def _analyze(self, context, argv):
        params = utils.load_param(argv.custom_recognition_param)
        key = params.get("key")
        expected = _patterns(params.get("expected"))
        if not key or not expected:
            utils.debug(LOG, f"missing key/expected (key={key!r}); miss")
            return CustomRecognition.AnalyzeResult(
                box=None, detail={"reason": "missing key/expected"}
            )

        if key not in _QUEUE:
            mode = _mode(params)
            roi = utils.box_tuple(params.get("roi")) or utils.box_tuple(argv.roi)
            items = _scan(
                context, argv.image, roi, expected, mode, _min_matched(params)
            )
            order = (params.get("order") or "top").strip().lower()
            items.sort(key=lambda item: _sort_key(item[1], order))
            limit = int(params.get("limit") or 0)
            if limit > 0:
                items = items[:limit]
            _QUEUE[key] = items
            utils.debug(
                LOG,
                f"{key}: queued {[text for text, _box in items]} "
                f"(match={mode}, expected={expected})",
            )

        items = _QUEUE[key]
        if not items:
            utils.debug(LOG, f"{key}: queue empty; miss")
            return CustomRecognition.AnalyzeResult(
                box=None, detail={"key": key, "left": 0}
            )

        text, box = items.pop(0)
        utils.debug(LOG, f"{key}: pop {text!r} at {box} (left={len(items)})")
        return CustomRecognition.AnalyzeResult(
            box=box, detail={"key": key, "text": text, "left": len(items)}
        )


@AgentServer.custom_action("ocr_queue_reset")
class OcrQueueReset(CustomAction):
    """清掉指定队列，让下一轮重新 OCR。"""

    def run(self, context, argv):
        params = utils.load_param(argv.custom_action_param)
        keys = params.get("keys") or []
        for key in keys:
            _QUEUE.pop(key, None)
        utils.debug(LOG, f"reset queues {keys}")
        return True
