"""大型活动主页入口的识别与点击。

大型活动的入口文案和「未开启」标记的相对位置都随活动更新而变，而且哪个阶段是当前
开放的阶段，只有打开活动主页才知道。管线节点拿不到别的节点的识别框，做不了相对
ROI；也记不住「这一轮推到哪个入口了」。所以入口的识别、阶段选择和推图轮次放 agent。

## 阶段入口：只认布局，不认名字

每个阶段入口的正文都是同一套「剧情x% 物资x%」进度文案，一阶段在左边、后面的阶段
在右边。`timeLimitedEvents_large_scan` 按这个规则扫一遍：

1. 整屏 OCR，把同一行相邻的词拼回一行（OCR 会把「挑战模式」+「·下篇」拆成两个词）；
2. 带百分号的文案聚成阶段入口——同一入口的两条进度在同一行、紧挨着，不同入口之间
   隔着半个屏幕；
3. 入口标题是紧挨在进度行上方、横向重叠的那一行；「未开启」用相对标题的两条窄带
   判定（左列条目在标题下方，右列的上/下篇在标题上方偏右）；
4. 只留开放入口，按**靠右优先**排序（后面开放的阶段在右边）；扫荡取第一个。

阶段名（上篇/中篇/下篇）不参与判断，换名字或加新阶段都不用改配置。

## 挑战入口

挑战模式没有进度文案，单独按 `challenge_labels`（「挑战模式」/「Challenge」）找行，
同样用两条窄带判「未开启」。挑战入口也可以有多个，逐个推。

## 动作（timeLimitedEvents_large_enter）

- `story` / `material`：点当前阶段入口、切对应页签；
- `challenge`：点当前挑战入口；
- `chapter`：点最靠右的开放阶段入口（扫荡前用，此时不读推图状态）；
- `shop_tab`：商店页的多页签轮次。`probe: prepare` 进店时扫页签、把当前高亮页签记成
  已兑换；`probe: advance` 当前页签兑换完后，依次点还没处理过的页签，用高亮位置确认
  真的切过去了（锁住的页签点不动），切到就交给兑换链继续，没有可切的了就让管线的
  `SwitchTabDone` 未命中、落到退出节点。

## 商店页签：按高亮轮询，不猜阶段

大型活动的商店左边是阶段页签（上篇/下篇），不判断当前是哪个阶段，直接挨个尝试：

1. OCR `shop_tab_roi`，把命中 `shop_tabs`（页签公共前缀或完整文案）的行都收成
   页签，按从上到下排序；标题折行时只认标题那一行（「无垢乐园·上」+「篇」只认前者）。
2. 当前页签的判定用视觉信号：高亮页签标题左侧有一条橙色竖条，统计标题框左侧窄带里的
   橙色像素；锁住的页签没有。
3. 切换后重新统计橙色条位置，位置变了才算切成功；没变说明页签锁着，记成已处理继续试
   下一页。全部处理完 `switched=False`，管线据此退出商店，不会在同一页重复兑换。

领奖入口不在这里：它是管线里的普通 OCR 节点（认得到入口就点，认不到就说明进了领奖页）。

## 推图轮次（timeLimitedEvents_large_scan / next / advance）

扫描结果记在 agent 状态里。`StageLoop` 对当前入口推完剧情、物资后，`NextStage`
判断还有没有下一个开放入口：有就清掉两个闸门的 `max_hit`、重置游标，回到
`StageLoop` 再走一遍。挑战入口同理，推完最后一个才轮到领奖。

## 配置

入口文案和版面参数来自活动 `-Info` 节点的 `attach`，未迁移的活动回落到节点自己的
`custom_action_param`；两者都是数据，换活动或调版面不用动 agent。

文案按资源层分开写：base 节点只写中文，`resource_en` 覆盖成英文。引擎是字段级覆盖，
`custom_action_param` 整个替换而不是深合并，所以 EN 里每个节点要把 `mode` 这类非文案键
一起写全（`resource_en` 和 `resource_pc` 不会同时加载，不用担心中英文文案和 PC 坐标互相
覆盖）。文案一律写成游戏里实际显示的文字，OCR 截断、多字、错一两个字由
`common.best_fuzzy.best_fuzzy` 处理。

版面参数有代码默认值（`DEFAULT_*`），节点和 Info 只写要覆盖的值。文案全部
可选，缺省中文（`resource_en` 覆盖）；版面参数也全部可选，缺省见括号：

    challenge_labels  可选，默认 ["挑战模式", "Challenge"]。挑战入口的通用文案
    shop_tabs         可选，默认无。商店页页签文案；写各页签共有的前缀即可，如 ["特洛伊遗产"]
                      （本期中文「特洛伊遗产·上篇/下篇」、英文「Legacy of Troy - Part 1/2」）；
                      没配时商店页签轮次直接跳过
    shop_templates    可选，默认无（只给 timeLimitedEvents_shop_entry 用）：商店入口的
                      OCR 文案都没认到时，在入口扫描区里按 TemplateMatch 找活动主页的商店
                      图标；写模板路径（相对资源包的 image/），如 ["版本活动/特洛伊遗产.png"]。
                      未迁移活动的节点参数里对应键叫 templates
    closed            可选，默认 ["未开启", "Not enabled"]。未开放的标记
    roi_offset        可选，默认 [[-20, -20, 400, 50]]。相对入口标题的「未开启」检测带，
                      一条或多条 [dx, dy, w, h]
    scan_roi          可选，默认整帧。入口扫描区
    tab               可选，默认按 mode 用「剧情」/「物资」。关卡地图页签的通用文案
    tab_roi           可选，默认整帧。关卡地图上剧情/物资页签的扫描区
    shop_tab_roi      可选，默认整帧。商店页页签的扫描区

`story_tab` / `material_tab` 可选，分别覆盖对应模式的地图页签文案（默认取 `tab`）。

各节点自己的 `custom_action_param`：

    timeLimitedEvents_large_scan     无
    timeLimitedEvents_large_next     probe 可选，默认 stage（stage/challenge）
    timeLimitedEvents_large_advance  probe 可选，默认 stage；gates 可选，默认空
                                     （要清零的节点名列表）
    timeLimitedEvents_large_enter    mode 可选，默认 story（story/material/challenge/
                                     chapter/shop_tab）；probe 可选，默认 prepare，
                                     仅 shop_tab 用（prepare/advance）
    timeLimitedEvents_shop_switched  无
    timeLimitedEvents_shop_entry     roi 可选，默认整帧（裁剪会漏掉 PC 右上角的入口文案）；patterns 可选，
                                     默认无（未迁移活动的商店入口文案）；templates
                                     可选，默认无（商店图标模板兜底）
"""

import re
import time

import common.pi_common as utils
from common.best_fuzzy import best_fuzzy
from maa.agent.agent_server import AgentServer
from maa.custom_action import CustomAction
from maa.custom_recognition import CustomRecognition
from maa.pipeline import JTemplateMatch

LOG = "TimeLimitedEventsEntry"

CONFIG_NODE = "TimeLimitedEvents-Entry-Config"

# 版面参数（坐标）的默认值只放在这里：节点参数和活动 Info 只写要覆盖的值，
# 这样中英文资源各自只维护自己的文案，不会因为整体覆盖而漏掉坐标。
DEFAULT_TAB_ROI = (0, 0, 1280, 720)
DEFAULT_SHOP_TAB_ROI = (0, 0, 1280, 720)
DEFAULT_OFFSETS = [[-20, -20, 400, 50]]
# 商店入口的扫描区：整帧。不能裁到标题栏以下（0,76,...）：PC 端把这块裁掉后 OCR
# 会漏掉右上角的商店入口文字（2026-12-01 PC 实测），模糊匹配在全帧上反而更稳。
DEFAULT_SHOP_ENTRY_ROI = (0, 0, 1280, 720)
SHOP_TEMPLATE_THRESHOLD = 0.8

# 商店页签高亮：激活的页签标题左侧有一条橙色竖条。统计标题框左侧窄带里的橙色像素，
# 超过阈值就认为这一页是当前打开的页（实测高亮页 60+、锁定页 0，留足余量）。
SHOP_BAND_LEFT = 50
SHOP_BAND_RIGHT = 10
SHOP_ACTIVE_MIN_PIXELS = 12
SHOP_SWITCH_TIMEOUT = 2.0

# 文案的兜底值用在未迁移活动的节点参数上；已迁移的活动由活动 Info 的 attach 提供。
DEFAULT_CLOSED = ["未开启", "Not enabled"]
DEFAULT_CHALLENGE_LABELS = ["挑战模式", "Challenge"]
TAB_LABELS = {"story": ["剧情", "Story"], "material": ["物资", "Supply"]}

# 同一行里两个 OCR 词的合并距离：OCR 会把「挑战模式·下篇」拆成两段
LINE_GAP = 24
# 同一阶段入口的两条进度（剧情x% 物资x%）挨在一起；不同入口隔着半个屏幕
ENTRY_GAP = 300
_PERCENT_RE = re.compile(r"\d{1,3}\s*[%％]")
_LETTER_RE = re.compile(r"[A-Za-z\u4e00-\u9fff]")

# 推图轮次的扫描结果。scan 动作每次进大型活动时重建；action 里的 `_ensure_state`
# 兜住"没走 scan 就直接进动作"的情况。
_STATE = {}
_KINDS = {
    "stage": ("stages", "stage_cursor", "stage_done"),
    "challenge": ("challenges", "challenge_cursor", "challenge_done"),
}

# 商店页签轮次的状态和推图状态分开：推图扫一次就重建 `_STATE`，商店是进店后单独
# prepare，两者互不影响。`switched` 是给管线 `SwitchTabDone` 判定用的。
_SHOP_STATE = {
    "tabs": [],       # [(text, box)]，按从上到下
    "signature": (),  # tuple(text)，换活动/换商店时用它重置 done
    "done": set(),    # 已处理页签的下标
    "switched": False,
}


def _entry_config(context):
    data = context.get_node_data(CONFIG_NODE) or {}
    return data.get("attach") or {}


def _activity_attach(context, config):
    name = config.get("activity")
    if not name:
        return {}
    data = context.get_node_data(name) or {}
    return data.get("attach") or {}


def _patterns(raw, default=None):
    if isinstance(raw, str):
        raw = [raw]
    return [value for value in (raw or default or []) if value]


def _offsets(raw):
    """`roi_offset` 既可以是 [dx,dy,w,h]，也可以是它们的列表。"""
    raw = raw or DEFAULT_OFFSETS
    if raw and isinstance(raw[0], (int, float)):
        return [raw]
    return list(raw)


def _match(text, patterns, min_matched=2):
    """文本是否命中任一文案（预处理 + 子串模糊匹配）。"""
    return best_fuzzy(text, patterns, min_matched=min_matched)


def _center(box):
    return (box[0] + box[2] // 2, box[1] + box[3] // 2)


def _right(box):
    return box[0] + box[2]


def _bottom(box):
    return box[1] + box[3]


def _union(first, second):
    left = min(first[0], second[0])
    top = min(first[1], second[1])
    right = max(_right(first), _right(second))
    bottom = max(_bottom(first), _bottom(second))
    return (left, top, right - left, bottom - top)


def _v_overlap(first, second):
    top = max(first[1], second[1])
    bottom = min(_bottom(first), _bottom(second))
    if bottom <= top:
        return 0.0
    return (bottom - top) / max(1, min(first[3], second[3]))


def _merge_line(words):
    text = " ".join(word for word, _box in words)
    box = words[0][1]
    for _word, item in words[1:]:
        box = _union(box, item)
    return text, box


def _merge_lines(words, gap=LINE_GAP):
    """[(text, box)] -> 按行合并后的同结构；同一行里间距不超过 `gap` 的词拼起来。"""
    words = [(text, box) for text, box in words if text and box]
    bands = []
    for text, box in sorted(words, key=lambda item: (item[1][1], item[1][0])):
        for band in bands:
            if _v_overlap(band["box"], box) >= 0.5:
                band["words"].append((text, box))
                band["box"] = _union(band["box"], box)
                break
        else:
            bands.append({"words": [(text, box)], "box": box})

    lines = []
    for band in bands:
        band["words"].sort(key=lambda item: item[1][0])
        current = []
        for item in band["words"]:
            if current and item[1][0] - _right(current[-1][1]) > gap:
                lines.append(_merge_line(current))
                current = []
            current.append(item)
        if current:
            lines.append(_merge_line(current))
    return lines


def _is_progress(text):
    """进度文案：带百分比，且不是纯数字（过滤掉零散的百分数）。"""
    return bool(_PERCENT_RE.search(text or "")) and bool(_LETTER_RE.search(text or ""))


def _closed_words(lines, closed_patterns):
    """「未开启」这类短标记按整词匹配，但要求首字还在。

    模糊匹配以短串为 needle，「开启」会被算成完整匹配「未开启」——活动主页右上角
    就有「限时开启」。丢了首字就当作不是这个标记（宁可当成开放，交给 OnMap 兜底），
    这样不会把开放入口误判成未开放。
    """
    hits = []
    for text, box in lines:
        match = _match(text, closed_patterns)
        if not match:
            continue
        alias = match[0].strip()
        compact = "".join((text or "").split()).lower()
        if alias:
            if alias[0].isascii():
                # 英文取第一个词的前 3 个字母：「Not enabled」->「not」
                marker = "".join(alias.split())[:3].lower()
            else:
                marker = alias[0]
            if marker not in compact:
                continue
        hits.append((text, box))
    return hits


def _closed_near(anchor, closed_words, offsets, width, height):
    """入口标题周围有没有「未开启」。`offsets` 相对标题框左上角。"""
    for dx, dy, box_w, box_h in offsets:
        left = max(0, anchor[0] + int(dx))
        top = max(0, anchor[1] + int(dy))
        right = min(width, left + int(box_w))
        bottom = min(height, top + int(box_h))
        for _text, box in closed_words:
            center_x, center_y = _center(box)
            if left <= center_x <= right and top <= center_y <= bottom:
                return True
    return False


def _title_above(lines, progress_box, skip_boxes, closed_patterns):
    """进度行上方、横向重叠且最近的一行是入口标题。"""
    best = None
    for text, box in lines:
        if box in skip_boxes or _match(text, closed_patterns):
            continue
        if _right(box) <= progress_box[0] or box[0] >= _right(progress_box):
            continue
        gap = progress_box[1] - _bottom(box)
        if gap < -8 or gap > 45:
            continue
        if best is None or gap < best[0]:
            best = (gap, text, box)
    if best is None:
        return None, None
    return best[1], best[2]


def _stage_entries(words, closed_patterns, offsets, width, height):
    """阶段入口：开放的和未开放的都返回，调用方按 `open` 过滤。"""
    lines = _merge_lines(words)
    progress = [(text, box) for text, box in lines if _is_progress(text)]
    clusters = _merge_lines(progress, gap=ENTRY_GAP)
    closed = _closed_words(lines, closed_patterns)
    entries = []
    for text, progress_box in clusters:
        title_text, title_box = _title_above(
            lines, progress_box, {progress_box}, closed_patterns
        )
        anchor = title_box or progress_box
        if title_box is None:
            # 没找到标题时按进度行判：只看它上方一条窄带，别罩到相邻条目
            anchor_offsets = [[-40, -100, progress_box[2] + 80, 95]]
        else:
            anchor_offsets = offsets
        entries.append(
            {
                "box": anchor,
                "click": progress_box,
                "text": title_text or text,
                "open": not _closed_near(anchor, closed, anchor_offsets, width, height),
            }
        )
    return entries


def _challenge_entries(words, closed_patterns, offsets, labels, width, height):
    """挑战入口：按通用文案找行，带「未开启」的判为未开放。"""
    lines = _merge_lines(words)
    closed = _closed_words(lines, closed_patterns)
    entries = []
    for text, box in lines:
        if not _match(text, labels):
            continue
        entries.append(
            {
                "box": box,
                "click": box,
                "text": text,
                "open": not _closed_near(box, closed, offsets, width, height),
            }
        )
    return entries


def _sort_right_first(entries):
    # 位置按入口正文（剧情x% 物资x% 那行）算：标题的 x 受文案长短影响，
    # 同一列里两条入口的标题左右能差几十像素，正文位置才是稳定的「左/右」。
    return sorted(
        entries,
        key=lambda entry: (_center(entry["click"])[0], _center(entry["click"])[1]),
        reverse=True,
    )


def _scan_entries(context, image, layout):
    """返回 (开放的阶段入口, 开放的挑战入口)，都按靠右优先排序。"""
    height, width = image.shape[0], image.shape[1]
    scan_roi = tuple(layout.get("scan_roi") or (0, 0, width, height))
    words = utils.ocr_words(context, image, scan_roi)
    closed_patterns = _patterns(layout.get("closed"), DEFAULT_CLOSED)
    offsets = _offsets(layout.get("roi_offset"))
    stages = [
        entry
        for entry in _stage_entries(words, closed_patterns, offsets, width, height)
        if entry["open"]
    ]
    challenge_labels = _patterns(
        layout.get("challenge_labels"), DEFAULT_CHALLENGE_LABELS
    )
    challenges = [
        entry
        for entry in _challenge_entries(
            words, closed_patterns, offsets, challenge_labels, width, height
        )
        if entry["open"]
    ]
    return _sort_right_first(stages), _sort_right_first(challenges)


def _shop_tab_slots(words, aliases):
    """商店页签：把命中 `shop_tabs` 的 OCR 行按从上到下排列，返回 [(text, box)]。

    `shop_tabs` 既可以是完整页签名，也可以只写各页签共有的前缀（本期的
    「特洛伊遗产」/「Legacy of Troy」）；前缀会把同前缀的页签都收进来。
    页签标题折行时（「无垢乐园·上」+「篇」）只认带标题的那一行；同一页签的
    副标题如果也命中了，按位置并到最近的标题上，不重复算成两页。
    """
    aliases = _patterns(aliases)
    if not aliases:
        return []
    lines = _merge_lines(words)
    hits = [
        (text, box)
        for text, box in lines
        if _match(text, aliases)
    ]
    hits.sort(key=lambda item: (item[1][1], item[1][0]))
    slots = []
    for text, box in hits:
        if any(_same_shop_tab(box, other) for _text, other in slots):
            continue
        slots.append((text, box))
    return slots


def _same_shop_tab(first, second):
    """两个框是不是同一个页签：垂直挨得够近（标题/副标题）且横向有重叠。"""
    if abs(_center(first)[1] - _center(second)[1]) >= 45:
        return False
    return min(_right(first), _right(second)) > max(first[0], second[0])


def _orange_pixels(image, box):
    """标题框左侧窄带里的橙色像素数。image 是控制器截图的 BGR ndarray。"""
    height, width = image.shape[0], image.shape[1]
    left = max(0, box[0] - SHOP_BAND_LEFT)
    right = min(width, box[0] + SHOP_BAND_RIGHT)
    top = max(0, box[1])
    bottom = min(height, box[1] + box[3])
    if right <= left or bottom <= top:
        return 0
    patch = image[top:bottom, left:right]
    blue, green, red = patch[:, :, 0], patch[:, :, 1], patch[:, :, 2]
    mask = (red > 150) & (green > 55) & (green < 170) & (blue < 115)
    return int(mask.sum())


def _active_shop_tab(image, tabs):
    """当前高亮的商店页签下标；判断不出来返回 None。"""
    if not tabs:
        return None
    counts = [_orange_pixels(image, box) for _alias, box in tabs]
    best = max(range(len(tabs)), key=lambda index: counts[index])
    if counts[best] < SHOP_ACTIVE_MIN_PIXELS:
        return None
    return best


def _scan_shop_tabs(context, image, layout):
    """在 `shop_tab_roi` 里扫一遍商店页签，返回按从上到下排列的 [(alias, box)]。"""
    aliases = _patterns(layout.get("shop_tabs"))
    if not aliases:
        return []
    roi = tuple(layout.get("shop_tab_roi") or DEFAULT_SHOP_TAB_ROI)
    words = utils.ocr_words(context, image, roi)
    return _shop_tab_slots(words, aliases)


def _reset_scan(stages, challenges):
    _STATE.clear()
    _STATE.update(
        stages=stages,
        stage_cursor=None,
        stage_done=set(),
        challenges=challenges,
        challenge_cursor=None,
        challenge_done=set(),
    )


def _ensure_state(context, layout):
    """没走 scan 节点就直接进动作时，用当前帧补一次扫描。"""
    if "stages" in _STATE:
        return
    image = _screencap(context.tasker.controller)
    stages, challenges = _scan_entries(context, image, layout)
    _reset_scan(stages, challenges)


def _current(kind):
    key, cursor_key, done_key = _KINDS[kind]
    entries = _STATE.get(key) or []
    cursor = _STATE.get(cursor_key)
    if cursor is None:
        done = _STATE.get(done_key) or set()
        cursor = next(
            (index for index in range(len(entries)) if index not in done), None
        )
        _STATE[cursor_key] = cursor
    if cursor is None or cursor >= len(entries):
        return None
    return entries[cursor]


def _pending(kind):
    key, cursor_key, done_key = _KINDS[kind]
    entries = _STATE.get(key) or []
    cursor = _STATE.get(cursor_key)
    done = _STATE.get(done_key) or set()
    return [
        index for index in range(len(entries)) if index not in done and index != cursor
    ]


def _advance(kind):
    _key, cursor_key, done_key = _KINDS[kind]
    cursor = _STATE.get(cursor_key)
    if cursor is not None:
        _STATE.setdefault(done_key, set()).add(cursor)
    _STATE[cursor_key] = None


def _screencap(controller):
    return controller.post_screencap().wait().get()


def _layout(context, params):
    """节点参数打底，活动 Info 的键覆盖上去（资源层已经按语言覆盖过 Info）。"""
    layout = dict(params)
    activity = _activity_attach(context, _entry_config(context))
    for key in (
        "challenge_labels",
        "shop_tabs",
        "closed",
        "roi_offset",
        "scan_roi",
        "tab_roi",
        "shop_tab_roi",
        "story_tab",
        "material_tab",
    ):
        if activity.get(key):
            layout[key] = activity[key]
    return layout


@AgentServer.custom_recognition("timeLimitedEvents_large_next")
class TimeLimitedEventsLargeNext(CustomRecognition):
    """推图轮次：当前入口之外还有没有开放的入口。"""

    def analyze(self, context, argv):
        try:
            params = utils.load_param(argv.custom_recognition_param)
            kind = params.get("probe") or "stage"
            if kind not in _KINDS:
                utils.log(LOG, f"unknown next probe: {kind}")
                return CustomRecognition.AnalyzeResult(
                    box=None, detail={"reason": f"unknown probe: {kind}"}
                )
            pending = _pending(kind)
            if not pending:
                return CustomRecognition.AnalyzeResult(
                    box=None, detail={"reason": f"no pending {kind}", "kind": kind}
                )
            return CustomRecognition.AnalyzeResult(
                box=(0, 0, 1, 1), detail={"kind": kind, "pending": pending}
            )
        except Exception as error:
            utils.log(LOG, f"next check failed, treated as miss: {error!r}")
            return CustomRecognition.AnalyzeResult(
                box=None, detail={"error": repr(error)}
            )


@AgentServer.custom_action("timeLimitedEvents_large_scan")
class TimeLimitedEventsLargeScan(CustomAction):
    """进入大型活动主页后扫一次开放入口，供后续推图轮次使用。"""

    def run(self, context, argv):
        try:
            params = utils.load_param(argv.custom_action_param)
            layout = _layout(context, params)
            image = _screencap(context.tasker.controller)
            stages, challenges = _scan_entries(context, image, layout)
            _reset_scan(stages, challenges)
            utils.log(
                LOG,
                f"open entries: stages={[entry['text'] for entry in stages]} "
                f"challenges={[entry['text'] for entry in challenges]}",
            )
            return True
        except Exception as error:
            utils.log(LOG, f"scan failed, treated as no entry: {error!r}")
            _reset_scan([], [])
            return True


@AgentServer.custom_action("timeLimitedEvents_large_advance")
class TimeLimitedEventsLargeAdvance(CustomAction):
    """把当前入口记成已尝试，清掉两个闸门，让下一轮重新走。"""

    def run(self, context, argv):
        try:
            params = utils.load_param(argv.custom_action_param)
            kind = params.get("probe") or "stage"
            if kind not in _KINDS:
                utils.log(LOG, f"unknown advance probe: {kind}")
                return True
            _advance(kind)
            for name in params.get("gates") or []:
                context.clear_hit_count(name)
            utils.debug(LOG, f"{kind} advanced; gates={params.get('gates')}")
            return True
        except Exception as error:
            utils.log(LOG, f"advance failed: {error!r}")
            return True


@AgentServer.custom_action("timeLimitedEvents_large_enter")
class TimeLimitedEventsLargeEnter(CustomAction):
    """点开大型活动的阶段/挑战/领奖/章节/商店页签入口；不适用时什么都不做，永远返回成功。

    管线用「OnMap 判定 + 跳过兜底」两个 next 分支决定要不要继续：入口没开时不点，
    OnMap 识别不到就落到跳过节点（命中收尾），闸门能正常返回，不会空转到超时。
    """

    def run(self, context, argv):
        try:
            self._enter(context, argv)
        except Exception as error:  # noqa: BLE001 - 入口处理失败也不该打断整个任务
            utils.log(LOG, f"enter failed, treated as skip: {error!r}")
        return True

    def _enter(self, context, argv):
        params = utils.load_param(argv.custom_action_param)
        mode = params.get("mode") or "story"
        layout = _layout(context, params)
        controller = context.tasker.controller

        # 迁移到活动资源包之前，TimeLimitedEvents-Chapter-Switch / TimeLimitedEvents-Shop-SelectType 还是
        # OCR 节点：选项 case 覆盖 expected，识别命中后把框交给这里直接点，不再重扫。
        # 迁移后的活动在 case 里改成 DirectHit，框为空，走下面的入口扫描。
        node = context.get_node_data(argv.node_name) or {}
        reco_type = (node.get("recognition") or {}).get("type")
        recognized = tuple(argv.box or (0, 0, 0, 0))
        if (
            mode in ("chapter", "shop_tab")
            and reco_type != "DirectHit"
            and recognized[2] > 1
            and recognized[3] > 1
        ):
            controller.post_click(*_center(recognized)).wait()
            utils.debug(LOG, f"{mode}: clicked recognized box {recognized}")
            return

        if mode == "chapter":
            image = _screencap(controller)
            stages, _challenges = _scan_entries(context, image, layout)
            if not stages:
                utils.log(LOG, "chapter: no open stage entry, skip")
                return
            entry = stages[0]
            controller.post_click(*_center(entry["box"])).wait()
            utils.debug(
                LOG, f"chapter: clicked {entry['text']} at {_center(entry['box'])}"
            )
            return

        if mode == "shop_tab":
            self._shop_tab(context, controller, layout, params)
            return

        # story / material / challenge：用扫描结果里的当前入口
        kind = "challenge" if mode == "challenge" else "stage"
        _ensure_state(context, layout)
        entry = _current(kind)
        if entry is None:
            utils.log(LOG, f"{mode}: no open {kind} entry, skip")
            return
        controller.post_click(*_center(entry["box"])).wait()
        utils.debug(LOG, f"{mode}: clicked {entry['text']} at {_center(entry['box'])}")

        if mode == "challenge":
            # 挑战列表没有页签要切
            return

        tab_expected = _patterns(
            layout.get(f"{mode}_tab"),
            _patterns(layout.get("tab"), TAB_LABELS.get(mode)),
        )
        if not tab_expected:
            return
        # 等关卡地图加载出来再切页签；切不到（页面没打开）也交给管线后面的 OnMap 判定
        time.sleep(1.5)
        image = _screencap(controller)
        tab_roi = tuple(layout.get("tab_roi") or DEFAULT_TAB_ROI)
        for text, box in _merge_lines(utils.ocr_words(context, image, tab_roi)):
            if _match(text, tab_expected):
                controller.post_click(*_center(box)).wait()
                utils.debug(LOG, f"{mode}: clicked tab {text} at {_center(box)}")
                return
        utils.log(
            LOG, f"{mode}: tab not found after entering, leave it to the map check"
        )

    def _shop_tab(self, context, controller, layout, params):
        """商店页签轮次：prepare 记账，advance 切到下一个开放页签。"""
        probe = (params.get("probe") or "prepare").strip().lower()
        if not _patterns(layout.get("shop_tabs")):
            # 小型活动/未迁移活动没有页签配置，属于正常路径，不打扰用户
            utils.debug(LOG, "shop_tab: tabs are not configured, skip")
            return
        if probe == "advance":
            self._shop_advance(context, controller, layout)
        else:
            self._shop_prepare(context, controller, layout)

    def _shop_prepare(self, context, controller, layout):
        """进店：扫页签并记下当前打开的那一页，兑换链先跑它。"""
        image = _screencap(controller)
        tabs = _scan_shop_tabs(context, image, layout)
        if not tabs:
            # 进店动画/加载慢一拍很常见，再给一次机会
            time.sleep(1.0)
            image = _screencap(controller)
            tabs = _scan_shop_tabs(context, image, layout)
        active = _active_shop_tab(image, tabs)
        signature = tuple(text for text, _box in tabs)
        _SHOP_STATE.update(
            tabs=tabs, signature=signature, done=set(), switched=False
        )
        if active is not None:
            _SHOP_STATE["done"].add(active)
        utils.debug(
            LOG,
            f"shop_tab: prepared {[text for text, _box in tabs]} "
            f"active={tabs[active][0] if active is not None else None}",
        )

    def _shop_advance(self, context, controller, layout):
        """当前页签兑换完：切到下一个没处理过的页签，切成功才返回 switched=True。"""
        _SHOP_STATE["switched"] = False
        image = _screencap(controller)
        tabs = _scan_shop_tabs(context, image, layout)
        if not tabs:
            utils.log(LOG, "shop_tab: no shop tabs in view, stop switching")
            return
        signature = tuple(text for text, _box in tabs)
        if signature != _SHOP_STATE.get("signature"):
            # 换活动/换商店了（或上次没 prepare 成功）：从头算，别继承别的店的状态
            _SHOP_STATE.update(tabs=tabs, signature=signature, done=set())
        else:
            _SHOP_STATE["tabs"] = tabs
        done = _SHOP_STATE["done"]
        active = _active_shop_tab(image, tabs)
        if active is not None:
            # 刚刚兑换的就是当前高亮页，记成已处理
            done.add(active)
        for index, (text, box) in enumerate(tabs):
            if index in done:
                continue
            controller.post_click(*_center(box)).wait()
            done.add(index)
            if self._wait_shop_switch(context, controller, tabs, index):
                _SHOP_STATE["switched"] = True
                utils.debug(LOG, f"shop_tab: switched to {text}")
                return
            utils.debug(LOG, f"shop_tab: {text} did not switch (locked?), skip")
        utils.log(LOG, "shop_tab: no open shop tab left")

    @staticmethod
    def _wait_shop_switch(context, controller, tabs, target):
        """等橙色高亮移到 `target` 页签；页签框是固定的，不用重新 OCR。"""
        deadline = time.time() + SHOP_SWITCH_TIMEOUT
        while time.time() < deadline:
            time.sleep(0.35)
            image = _screencap(controller)
            if _active_shop_tab(image, tabs) == target:
                # 让商品网格也把淡入动画走完
                time.sleep(0.4)
                return True
        return False


@AgentServer.custom_recognition("timeLimitedEvents_shop_switched")
class TimeLimitedEventsShopSwitched(CustomRecognition):
    """商店页签切换结果：上一步 advance 真的切到了新页签才命中。

    切不过去（没有更多开放页签）就未命中，管线的 `SwitchTabDone` 下面的退出节点接住。
    """

    def analyze(self, context, argv):
        try:
            switched = bool(_SHOP_STATE.get("switched"))
            return CustomRecognition.AnalyzeResult(
                box=(0, 0, 1, 1) if switched else None,
                detail={"switched": switched},
            )
        except Exception as error:
            utils.log(LOG, f"shop switch check failed: {error!r}")
            return CustomRecognition.AnalyzeResult(box=None, detail={"error": repr(error)})


def _node_expected(node):
    """从 `context.get_node_data` 返回的归一化节点里取 OCR 的 expected。

    引擎返回的是解析后的结构：识别参数在 `recognition.param` 下面，不是节点顶层的
    `expected`。兼容两种写法，读不到就返回空表。
    """
    if not isinstance(node, dict):
        return []
    param = (node.get("recognition") or {}).get("param") or {}
    patterns = _patterns(param.get("expected"))
    if patterns:
        return patterns
    return _patterns(node.get("expected"))


def _shop_entry_patterns(context, info_name, attach, params):
    """商店入口文案：Info.shop_match -> 同名 `-Shop` 节点的 expected -> shop_tabs -> 参数。

    `-Shop` 节点的 expected 已经有中英文各自的值（resource_en 覆盖过），直接用可以
    省掉在 Info 里再抄一份；Info.shop_match 是给以后的新活动准备的显式入口。
    """
    patterns = _patterns(attach.get("shop_match"))
    if patterns:
        return patterns
    if info_name and info_name.endswith("-Info"):
        shop_name = info_name[: -len("-Info")] + "-Shop"
        patterns = _node_expected(context.get_node_data(shop_name))
        if patterns:
            return patterns
    return _patterns(attach.get("shop_tabs") or params.get("patterns"))


def _best_shop_entry(words, patterns):
    """页面文字里和商店入口最像的一条 -> (score, text, box)。"""
    best = None
    for text, box in words:
        if not text or not box:
            continue
        hit = best_fuzzy(text, patterns)
        if hit and (best is None or hit[1] > best[0]):
            best = (hit[1], text, box)
    return best


def _template_shop_entry(context, image, roi, templates):
    """OCR 没认到入口时的模板兜底（活动商店图标）。"""
    params = JTemplateMatch(
        template=list(templates),
        roi=tuple(roi),
        threshold=[SHOP_TEMPLATE_THRESHOLD],
        order_by="Score",
    )
    detail = context.run_recognition_direct("TemplateMatch", params, image)
    best = None
    for result in getattr(detail, "all_results", None) or []:
        score = getattr(result, "score", None)
        box = getattr(result, "box", None)
        if score is None or box is None:
            continue
        if float(score) < SHOP_TEMPLATE_THRESHOLD:
            continue
        if best is None or float(score) > best[0]:
            best = (float(score), tuple(box))
    return best[1] if best else None


@AgentServer.custom_recognition("timeLimitedEvents_shop_entry")
class TimeLimitedEventsShopEntry(CustomRecognition):
    """活动主页上的商店入口：按活动文案做子串模糊匹配，替代逐活动的 expected 子串。

    文案取自活动资源层（Info.attach.shop_match / `-Shop` 节点的 expected /
    Info.attach.shop_tabs），用 `common.best_fuzzy.best_fuzzy` 容忍 OCR 截断和多字；
    都没认到时用 `shop_templates` 做一次 TemplateMatch 兜底。扫描区由参数 `roi` 提供，缺省是整个
    活动主页正文，PC 端在 `resource_pc` 覆盖这个 param。
    """

    def analyze(self, context, argv):
        try:
            return self._analyze(context, argv)
        except Exception as error:
            utils.log(LOG, f"shop entry failed, treated as miss: {error!r}")
            return CustomRecognition.AnalyzeResult(box=None, detail={"error": repr(error)})

    def _analyze(self, context, argv):
        params = utils.load_param(argv.custom_recognition_param)
        config = _entry_config(context)
        info_name = config.get("activity")
        attach = _activity_attach(context, config)
        roi = tuple(params.get("roi") or DEFAULT_SHOP_ENTRY_ROI)

        patterns = _shop_entry_patterns(context, info_name, attach, params)
        if patterns:
            words = utils.ocr_words(context, argv.image, roi)
            best = _best_shop_entry(words, patterns)
            if best:
                score, text, box = best
                utils.debug(LOG, f"shop entry {text!r} score={score:.3f} box={box}")
                return CustomRecognition.AnalyzeResult(
                    box=tuple(box), detail={"text": text, "score": round(score, 3)}
                )

        templates = _patterns(attach.get("shop_templates") or params.get("templates"))
        if templates:
            box = _template_shop_entry(context, argv.image, roi, templates)
            if box:
                utils.debug(LOG, f"shop entry template hit at {box}")
                return CustomRecognition.AnalyzeResult(
                    box=box, detail={"template": list(templates)}
                )

        utils.debug(LOG, f"shop entry not found; patterns={patterns}")
        return CustomRecognition.AnalyzeResult(box=None, detail={"reason": "not found"})
