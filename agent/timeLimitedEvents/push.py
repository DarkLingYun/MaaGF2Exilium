"""版本活动推图的选关与停滞判定。

管线只能"这一帧看到什么就点什么"，而推图要跨帧记住三件事：始终选最左边那个没通关
的关卡（关卡按从左到右解锁）、记住哪些关卡点过却没通关（战斗失败、点歪了、面板没
弹出来都会表现成"这一帧它还是没通关"）、把点开面板看到「需要完成前置关卡」的关卡
标成阻塞。这些状态放不进 pipeline，只能落在 agent 里。

小型活动的剧情/物资、大型活动的阶段推图、挑战模式推图共用这一个识别。

## 关卡地图

剧情模式和物资模式共用一套关卡带：一条可以左右拖动的地图，关卡牌上写着
`WA-1-3` 这样的代号（两个字母 + 两段数字，用 `-` 分隔）。

- **代号截断**：最后一段会随节点动画闪烁、被 OCR 整段裁掉（实测下篇最左边的
  `AS-2-1` 只有约 1/3 的帧能完整读出，其余是 `AS-2-`）。`_scan_codes` 会对这种
  形态在框右侧补 8px 重识别一次，避免最左边的关卡从候选表里消失、改点后面锁住的关。
- **已通关**：牌子右上角有一枚橙色勾选徽标（模板 `版本活动/已通关勾选.png`）。
  徽标偏在牌子右上，不在代号正上方，所以在代号框上加 `roi_offset` 取一个窗口去找它。
- **未解锁**：点开右侧面板只有一块灰色的「需要完成前置关卡」，没有挑战/观看。
- **未通关且已解锁**：战斗关是「挑战」，纯剧情关是「观看」。

挑战模式（活动主页底部的第三张卡片）是同一套拖拽关卡带，代号格式相同（如 `KT-1-1`）：

- **未解锁**：面板底部红字，要么「需要完成前置关卡」，要么是一个每日解锁倒计时
  （「4小时20分」）——两种都只说明现在不能打；
- **已解锁**：面板底部是「挑战」按钮。按钮本身区分不了通关与没通关（通关后仍能
  重打）；
- **通关与否看面板里的奖励区块**：首次通关奖励会自动领取、区块当场消失，所以
  「特殊奖励」还在就是没通关。判定在管线里（`RewardPending` / `MarkCleared`），
  agent 只记已经确认通关的代号，选关时跳过。

左下角还有一个收集奖励盒子（剧情 `x/45`、物资 `x/15`）。进度满了显示「可领取」，
推完所有关卡后显示「章节奖励已全部领取」。两句都不归这个识别管：领奖是主循环的最后
一项，推不动了（视野里没有可推的关、地图也翻到头）才去领；「已全部领取」由普通 OCR
节点 `TimeLimitedEvents-StageProgress-AllStagesCleared` 判定。

## 识别流程（timeLimitedEvents_push）

这个识别只回答三个问题，都是"跨帧才答得出"的：

    pick        默认。选最左边可推的关卡，box 是代号中心，管线的 Click 点它。
                视野里没有可推的关卡时未命中，交给管线别的节点。剧情/物资靠徽标判
                已通关；挑战模式只按 agent 记下的「已确认通关」跳过。
    stall       有"选了 3 次（`MAX_ATTEMPTS`）仍未通关"的关卡就命中，管线停下来提示。
                剧情/物资先查状态（零图像开销），确有嫌疑才复核一次画面；挑战模式的
                通关状态来自面板检查，列表帧没有可复核的信号，直接按状态判定。
    sweep       物资扫荡选关：返回视野里**最右**的已通关关卡，box 同样是代号中心。
                推图用的 `pick` 是"最左的未通关"，物资全通关时必然返回空；扫荡恰恰
                只能扫已通关的关，所以不能复用 `pick`。挑战模式不支持扫荡。

面板、收集奖励这些单帧文本判断都是普通 OCR 节点，不在这里：

    TimeLimitedEvents-StageProgress-CloseStagePanel            面板还开着就点地图空白处关掉
    TimeLimitedEvents-StageProgress-AllStagesCleared           「章节奖励已全部领取」→ 全部通关，收工
    TimeLimitedEvents-Challenge-RewardPending     挑战面板里还有「特殊奖励」= 没通关
    TimeLimitedEvents-Challenge-MarkCleared       有「挑战」按钮但奖励区块没了 = 已通关

所以 `pick` 不判断面板：主循环把关面板节点排在选关前面，残留面板先被关掉。

`mode` 可选，默认 `story`；`probe` 可选，默认 `pick`（pick/stall/sweep）；三个探针
都要求 `roi`（必填；关卡带区域，剧情/物资还要覆盖徽标）。

`pick` 每轮都会推进尝试次数。剧情/物资只有"上一帧见过它没通关、这一帧有徽标了"才算
真进度，这时才清空阻塞集合——单纯这一帧没看到徽标不算，否则会在「阻塞 → 清空 →
再选 → 再阻塞」之间打转。徽标窗口有一部分出了截图（例如右缘只裁到半块牌子）的
这一帧不选，等翻页把整块牌子带进来。挑战模式的"真进度"由面板里的 `MarkCleared`
动作完成。

## 动作

- `timeLimitedEvents_push_skip`：把 `pick` 刚返回的关卡标成阻塞，并清掉它的尝试次数
  （被锁住的关卡根本没进战斗，不该占次数）。管线在面板上识别到「需要完成前置关卡」
  时调用；等前置关卡通关后由 `pick` 自动放出来。
- `timeLimitedEvents_push_cleared`：把 `pick` 刚返回的关卡标成已通关，并清空阻塞集合
  （刚通关的关卡可能解锁了后面被前置挡住的关）。挑战模式用：管线在面板里看到
  「挑战」按钮但「特殊奖励」区块已经没了时调用——通关时奖励自动领取，区块消失。
- `timeLimitedEvents_push_reset`：清空 `_STATE`、配置缓存和上次选关记录。挂在入口的
  `max_hit: 1` 节点上，每个任务开始时跑一次。
- `timeLimitedEvents_sweep_reset`：扫荡段开始时清掉推图翻页节点
  （`TimeLimitedEvents-StageProgress-MaterialScroll`）的滚动指纹。`scroll_end` 的状态按节点名
  跨任务保留，复用同一个节点时不清会吃到上一段留下的旧指纹、误判成「已经到底」。

## 配置

徽标版面参数不写死在这里，由管线节点 `TimeLimitedEvents-StageProgress-Config` 的 `attach` 提供
（agent 用 `context.get_node_data` 读出来并缓存），代码里只留一张模板的默认值
（`BADGE_TEMPLATE`）。资源层是逐字段覆盖、`attach` 是**浅**合并（嵌套字典会被整个
替换），所以键必须平铺：base 给手机版面，别的资源层只写要换的项。配置缺失时不做
内置兜底——所有探针按未命中处理、任务停下来，比拿错数据误点安全。

界面文案不在这里：面板和奖励盒的识别都是普通 OCR 节点，文案写在各自的 `expected` 里，
`resource_en` 用同样的节点覆盖即可。

单位都是像素，坐标系是截图原始分辨率（手机 1280×720；PC 端是窗口实际尺寸，比如
1920×1080，不是归一化坐标）。徽标只服务剧情/物资（挑战模式的通关判定在面板里）：

    badge_template     可选，默认 `BADGE_TEMPLATE`（`版本活动/已通关勾选.png`）。
                       徽标模板，单张或一组；要换模板的资源层才写。
    badge_roi_offset   必填（剧情/物资）。徽标窗口 `[x, y, w, h]`：前两位相对关卡代号框的
                       **右上角**，后两位是窗口宽高。窗口里找到徽标就算这块牌子已通关。
    badge_threshold    必填（剧情/物资）。模板匹配阈值 0~1。引擎返回的候选（all_results）
                       不受它过滤，agent 拿它把低分候选丢掉，避免噪声落进窗口就被当成已通关。
"""

import re

import common.pi_common as utils
from maa.agent.agent_server import AgentServer
from utils import scroll_end
from maa.custom_action import CustomAction
from maa.custom_recognition import CustomRecognition
from maa.pipeline import JOCR, JTemplateMatch

LOG = "TimeLimitedEvents-StageProgress"

# 允许的 probe 取值。参数拼错时不能静默落回 `pick`：配了 roi 的节点会变成一个
# 跑去点关卡的选关节点，症状是"这个节点莫名其妙点了一下地图"。
PROBES = ("pick", "stall", "sweep")

BADGE_TEMPLATE = "版本活动/已通关勾选.png"

# 同一关卡被选中这么多次还没变成已通关，就认定它推不过去（战斗失败 / 前置条件不足）
MAX_ATTEMPTS = 3

# 徽标版面参数放在这个节点的 attach 里，由 `_config()` 按资源层读出来。用到的键和
# 含义见模块说明的「配置」；界面文案不在这里，见各 OCR 节点。
CONFIG_NODE = "TimeLimitedEvents-StageProgress-Config"

# 关卡代号：两个字母 + 两段数字。每段允许 1~2 位——关卡号有 KS-1-13 这种两位数，
# 只匹配一位会把 KS-1-11/12/13 全部截成 KS-1-1，未通关的最后一关会被同名的已通关
# 关卡顶掉（伊利昂之围·上篇实测踩过）。OCR 会把数字认成形近字母（0/O、1/I 等），
# 第二三段允许先匹配字母，再逐字符按 _DIGIT_FIX 归一化，归一化后不是数字就丢弃。
_CODE_RE = re.compile(r"([A-Z]{2})-([0-9A-Z]{1,2})-([0-9A-Z]{1,2})")
# OCR 把最后一段整个裁掉时的形态（如 AS-2-）。只用于补识别，不是正式代号。
_TRUNCATED_CODE_RE = re.compile(r"([A-Z]{2})-([0-9A-Z]{1,2})-$")
_DIGIT_FIX = {
    "O": "0", "Q": "0", "D": "0",
    "I": "1", "L": "1", "T": "1",
    "S": "5", "B": "8", "Z": "2",
}
_SEPARATORS = ("—", "–", "−", "－", "_")

# mode -> 关卡表状态。按模式分开，剧情和物资互不干扰。
_STATE = {}

# 文案与版面配置缓存。`None` 表示还没读过；`_reset()` 会清掉，下一个任务重新按资源层取。
_CONFIG = None

# 最近一次真正返回给管线（也就是随后会被点开）的关卡，供 "标记阻塞" 动作用。
_LAST_PICK = {"mode": None, "code": None}


def _normalize_segment(segment):
    """把一段关卡号里的形近字母逐字换成数字（OCR 会把 1 认成 I/T、5 认成 S 等）。"""
    return "".join(_DIGIT_FIX.get(char, char) for char in segment)


def _compact_code_text(text):
    """把 OCR 文本归一成代号比较用的紧凑串（去空白、统一分隔符）。"""
    compact = re.sub(r"\s+", "", (text or "").upper())
    for separator in _SEPARATORS:
        compact = compact.replace(separator, "-")
    return re.sub(r"-{2,}", "-", compact)


def _stage_code(text):
    """把一段 OCR 文字规范成关卡代号；不像关卡名就返回 None。

    关卡牌上常常还叠着水印之类的文字，OCR 会把它们连成一串，所以这里用
    `search` 而不是整串匹配；但左起第一个候选未必是关卡名（比如
    "THEMISWA-1-1" 里可能先匹到 "IS-WA-1"），所以要把所有候选都试一遍。
    """
    compact = _compact_code_text(text)

    for match in _CODE_RE.finditer(compact):
        prefix, second, third = match.groups()
        second = _normalize_segment(second)
        third = _normalize_segment(third)
        if second.isdigit() and third.isdigit():
            return f"{prefix}-{second}-{third}"
    return None


def _recover_truncated_code(context, image, text, box):
    """代号最后一段被 OCR 裁掉时（如 AS-2-），在框右侧补 8px 重识别一次。

    关卡牌上的代号会随节点动画闪烁：实测最左边的 AS-2-1 只有 4/12 帧能完整读出，
    其余帧只出 AS-2-，第一遍的检测框止于第二个连字符，整关就不在候选表里了。
    `only_rec` 在补宽后的小框里直接识别整行，实测 20/20 帧补回
    AS-2-1 / AE-2-1 / AA-2-1。补不出来返回 None，按原逻辑丢弃。
    """
    compact = _compact_code_text(text)
    match = _TRUNCATED_CODE_RE.search(compact)
    if not match:
        return None
    prefix = f"{match.group(1)}-{match.group(2)}-"
    x, y, w, h = box
    expanded = (max(0, x - 2), max(0, y - 2), w + 8, h + 4)
    params = JOCR(roi=expanded, only_rec=True)
    reco = context.run_recognition_direct("OCR", params, image)
    if not reco:
        return None
    for result in getattr(reco, "all_results", None) or []:
        code = _stage_code(getattr(result, "text", ""))
        if code and code.startswith(prefix):
            utils.debug(
                LOG, f"recovered truncated code {compact!r} -> {code!r}"
            )
            return code
    return None


def _state(mode):
    return _STATE.setdefault(
        mode,
        {"hits": {}, "blocked": set(), "uncleared": set(), "cleared": set()},
    )


def _reset():
    global _CONFIG
    _STATE.clear()
    _CONFIG = None
    _LAST_PICK["mode"] = None
    _LAST_PICK["code"] = None


def _config(context):
    """本任务要用的徽标版面参数，取自 `TimeLimitedEvents-StageProgress-Config` 的 attach。

    资源层覆盖是逐字段合并、`attach` 是浅合并，所以别的资源层只写要换的项。这里不做
    任何内置兜底：配置缺失说明资源包配错了，返回空表让调用方按未命中处理，比拿一份
    过期的常量继续跑更容易发现。
    """
    global _CONFIG
    if _CONFIG is None:
        data = context.get_node_data(CONFIG_NODE) or {}
        _CONFIG = data.get("attach") or {}
        if not _CONFIG:
            utils.log(LOG, f"config node {CONFIG_NODE} is missing or empty")
    return _CONFIG


def _center(box):
    return (box[0] + box[2] // 2, box[1] + box[3] // 2)


def _badge_settings(config):
    """当前资源层的徽标模板、阈值和「徽标窗口」。

    徽标只有剧情/物资在用（挑战模式的通关判定在关卡面板里）。`badge_roi_offset`
    前两位是相对关卡代号框**右上角**的偏移，后两位是窗口的宽高；为什么锚右缘见
    `_badge_window`。
    """
    template = config.get("badge_template") or BADGE_TEMPLATE
    # 配置里可以写单张模板，也可以写一组
    if isinstance(template, str):
        template = [template]
    return {
        "template": list(template),
        "threshold": float(config["badge_threshold"]),
        "roi_offset": [int(value) for value in config["badge_roi_offset"]],
    }


def _badge_window(box, settings, image):
    """代号框按 `roi_offset` 扩出来的徽标窗口；有一部分出了截图就返回 None。

    窗口出界时不能交给引擎去裁：半枚徽标可能匹配不上，也可能在裁剪后的位置上
    误判。这种牌子这一帧既不判通关、也不选，等翻页把整块牌子带进来。
    """
    offset_x, offset_y, width, height = settings["roi_offset"]
    x = box[0] + box[2] + offset_x
    y = box[1] + offset_y
    if x < 0 or y < 0 or x + width > image.shape[1] or y + height > image.shape[0]:
        return None
    return x, y, width, height


def _badge_found(context, image, window, settings):
    """徽标窗口里有没有徽标。

    引擎返回的 all_results 不受阈值过滤（阈值只决定它算不算命中），这里按同一个
    阈值再筛一遍：低分噪声落进窗口就会被当成"已通关"，把没打的关卡跳掉。
    真实徽标都接近 1.0。
    """
    params = JTemplateMatch(
        template=settings["template"],
        roi=tuple(window),
        threshold=[settings["threshold"]],
        green_mask=True,
    )
    detail = context.run_recognition_direct("TemplateMatch", params, image)
    if not detail:
        return False
    for result in getattr(detail, "all_results", None) or []:
        score = getattr(result, "score", None)
        if score is not None and float(score) >= settings["threshold"]:
            return True
    return False


def _scan_codes(context, image, roi):
    """关卡带里所有关卡代号的框。

    同一个代号只保留最靠左的那次识别：牌子被屏幕边缘裁成两半时，OCR 可能
    返回两段都能解析成同一代号的文字。第一遍只认出 AS-2- 这种缺最后一段的
    形态时，用 `_recover_truncated_code` 在框右侧补识别，避免最左边的关卡
    因为动画闪一下就从候选表里消失。
    """
    codes = {}
    for text, box in utils.ocr_words(context, image, roi):
        if not box:
            continue
        code = _stage_code(text)
        if not code:
            code = _recover_truncated_code(context, image, text, box)
        if not code:
            continue
        if code not in codes or box[0] < codes[code][0]:
            codes[code] = box
    return codes


def _scan(context, image, roi, config, mode):
    """扫一遍关卡带，返回 ({代号: 框}, 已通关代号集合)。

    挑战模式只扫代号：通关与否要打开关卡面板看「特殊奖励」区块（见模块说明），
    列表帧里没有可信的信号，所以已通关集合返回空。
    """
    codes = _scan_codes(context, image, roi)
    if mode == "challenge":
        return codes, set()

    # 剧情/物资：代号框按 roi_offset 取一个徽标窗口，窗口里找到徽标就算这关
    # 已通关。窗口出界的牌子这一帧不判（见 _badge_window）。
    settings = _badge_settings(config)
    cleared = set()
    for code, box in codes.items():
        window = _badge_window(box, settings, image)
        if window is not None and _badge_found(context, image, window, settings):
            cleared.add(code)
    return codes, cleared


@AgentServer.custom_recognition("timeLimitedEvents_push")
class TimeLimitedEventsStageProgress(CustomRecognition):
    """推图各探针的统一入口，按 `probe` 分派（各探针的命中条件见模块说明）。"""

    # 别在这里加 __init__：基类的 __init__ 要设 self._handle，漏调会炸在注册那步。
    # 状态也**不要**挂到 self 上——探针会给同一个类再 new 一个实例去注册资源，
    # self 上的东西不共享，模块级的字典才共享。

    def analyze(self, context, argv):
        # 自定义识别跑在 ctypes 回调里，抛出去的异常只会被静默吞掉、表现为"任务瞬间
        # 跑完什么都没做"，所以整体兜底并显式返回一次失败。
        try:
            return self._analyze(context, argv)
        except Exception as error:
            utils.log(LOG, f"recognition failed, treated as miss: {error!r}")
            return CustomRecognition.AnalyzeResult(
                box=None, detail={"error": repr(error)}
            )

    def _analyze(self, context, argv):
        params = utils.load_param(argv.custom_recognition_param)
        mode = params.get("mode") or "story"
        probe = params.get("probe") or "pick"

        if probe not in PROBES:
            utils.log(LOG, f"unknown probe: {probe}")
            return CustomRecognition.AnalyzeResult(
                box=None, detail={"reason": f"unknown probe: {probe}"}
            )

        # 配置缺失说明资源包配错了（base 里漏了 TimeLimitedEvents-StageProgress-Config）。不猜参数：
        # 所有探针按未命中处理，任务会停下来，比拿错数据误点安全。
        if not _config(context):
            return CustomRecognition.AnalyzeResult(
                box=None, detail={"reason": f"missing config node {CONFIG_NODE}"}
            )

        roi = params.get("roi")
        if not roi:
            utils.log(LOG, "roi is not configured; node disabled")
            return CustomRecognition.AnalyzeResult(
                box=None, detail={"reason": "roi not configured"}
            )

        if probe == "stall":
            return self._stall(context, argv.image, roi, mode)
        if probe == "sweep":
            return self._sweep(context, argv.image, roi, mode)
        return self._pick(context, argv.image, roi, mode)

    def _stall(self, context, image, roi, mode):
        """有没有"反复点开却始终没通关"的关卡。

        先做一次纯状态判断，绝大多数轮次在这里就返回了（零图像开销）；
        只有当确实存在疑似卡住的关卡时，才复核一次画面——刚打完的那一关可能
        在这一帧已经变成已通关了，状态里还留着旧记录。
        """
        state = _state(mode)
        suspects = [
            code
            for code in state["uncleared"]
            if code not in state["blocked"]
            and state["hits"].get(code, 0) >= MAX_ATTEMPTS
        ]
        if not suspects:
            return CustomRecognition.AnalyzeResult(box=None, detail={"reason": "no stuck stage"})

        if mode == "challenge":
            # 挑战模式的通关状态来自面板检查，列表帧里没有可复核的信号
            stuck = suspects
        else:
            _codes, cleared = _scan(context, image, roi, _config(context), mode)
            stuck = [code for code in suspects if code not in cleared]
            # 复核过就顺手把状态修正掉，避免下一轮又白扫一次
            for code in suspects:
                if code not in stuck:
                    state["uncleared"].discard(code)
                    state["hits"].pop(code, None)
        if not stuck:
            return CustomRecognition.AnalyzeResult(box=None, detail={"reason": "suspect stage already cleared"})

        utils.log(
            LOG,
            f"[{mode}] stage {sorted(stuck)} still not cleared after {MAX_ATTEMPTS} attempts",
        )
        return CustomRecognition.AnalyzeResult(
            box=(0, 0, 1, 1), detail={"stuck": sorted(stuck)}
        )

    def _sweep(self, context, image, roi, mode):
        """扫荡选关：视野里最右的已通关关卡。

        推图用的 `pick` 是"最左的未通关"，物资全通关时它会返回空；扫荡恰恰只能
        扫已通关的关，所以单独一个探针。关卡从左到右递增，最右那个就是等级最高的
        已通关关。和 `pick` 一样，徽标窗口有一部分出界的牌子这一帧不选。
        """
        if mode not in ("story", "material"):
            utils.log(LOG, f"[{mode}] sweep is not supported for this mode")
            return CustomRecognition.AnalyzeResult(
                box=None, detail={"reason": f"sweep not supported for {mode}"}
            )

        config = _config(context)
        codes, cleared = _scan(context, image, roi, config, mode)
        settings = _badge_settings(config)
        candidates = [
            code
            for code in cleared
            if code in codes and _badge_window(codes[code], settings, image) is not None
        ]
        if not candidates:
            utils.debug(LOG, f"[{mode}] no cleared stage to sweep in view: {sorted(codes)}")
            return CustomRecognition.AnalyzeResult(
                box=None,
                detail={
                    "reason": "no cleared stage in view",
                    "stages": sorted(codes),
                    "cleared": sorted(cleared),
                },
            )

        code = max(candidates, key=lambda item: codes[item][0])
        center_x, center_y = _center(codes[code])
        utils.debug(LOG, f"[{mode}] sweep picked {code}")
        return CustomRecognition.AnalyzeResult(
            box=(center_x, center_y, 1, 1),
            detail={"stage": code, "cleared": sorted(cleared)},
        )

    def _pick(self, context, image, roi, mode):
        state = _state(mode)
        if mode == "challenge":
            return self._pick_challenge(context, image, roi, state)

        config = _config(context)
        codes, cleared = _scan(context, image, roi, config, mode)

        # 真进度：之前见过它没通关、这一帧变成已通关了。只有这种进度才值得
        # 把阻塞记录清空、把被卡住的关卡放出来重试。
        progressed = sorted(code for code in cleared if code in state["uncleared"])
        for code in cleared:
            state["hits"].pop(code, None)
            state["blocked"].discard(code)
            state["uncleared"].discard(code)
        if progressed:
            state["blocked"].clear()
            utils.debug(LOG, f"[{mode}] cleared {progressed}; unblocking pre-requisite locks")
        for code in codes:
            if code not in cleared:
                state["uncleared"].add(code)

        # 徽标窗口有一部分出了截图（例如右缘只裁到半块牌子）就看不全徽标，不能
        # 据此判它未通关：这种牌子这一帧先不选，等翻页把整块牌子带进来。
        settings = _badge_settings(config)
        candidates = [
            code
            for code in codes
            if code not in cleared
            and code not in state["blocked"]
            and _badge_window(codes[code], settings, image) is not None
            and state["hits"].get(code, 0) < MAX_ATTEMPTS
        ]
        if not candidates:
            utils.debug(
                LOG,
                f"[{mode}] no stage to push in view: codes={sorted(codes)} "
                f"cleared={sorted(cleared)} blocked={sorted(state['blocked'])}",
            )
            return CustomRecognition.AnalyzeResult(
                box=None,
                detail={"reason": "no stage to push in view", "stages": sorted(codes),
                        "cleared": sorted(cleared)},
            )

        code = min(candidates, key=lambda item: codes[item][0])
        state["hits"][code] = state["hits"].get(code, 0) + 1
        _LAST_PICK["mode"] = mode
        _LAST_PICK["code"] = code
        utils.debug(
            LOG,
            f"[{mode}] picked {code} (attempt {state['hits'][code]}), "
            f"codes={sorted(codes)} cleared={sorted(cleared)} "
            f"blocked={sorted(state['blocked'])}",
        )
        center_x, center_y = _center(codes[code])
        return CustomRecognition.AnalyzeResult(
            box=(center_x, center_y, 1, 1),
            detail={"stage": code, "cleared": sorted(cleared)},
        )

    def _pick_challenge(self, context, image, roi, state):
        """挑战模式的选关：最左边那个还没确认通关、也没被锁的关卡。

        "已通关"完全来自 agent 状态（判定在面板里做，见模块说明）——每确认一关，
        下一轮就会轮到它右边那一关，直到当前视野里没有可选的为止。
        """
        codes = _scan_codes(context, image, roi)
        candidates = [
            code
            for code in codes
            if code not in state["cleared"]
            and code not in state["blocked"]
            and state["hits"].get(code, 0) < MAX_ATTEMPTS
        ]
        if not candidates:
            utils.debug(LOG, f"[challenge] no stage to push in view: {sorted(codes)}")
            return CustomRecognition.AnalyzeResult(
                box=None,
                detail={
                    "reason": "no stage to push in view",
                    "stages": sorted(codes),
                    "cleared": sorted(state["cleared"]),
                },
            )

        code = min(candidates, key=lambda item: codes[item][0])
        state["uncleared"].add(code)
        state["hits"][code] = state["hits"].get(code, 0) + 1
        _LAST_PICK["mode"] = "challenge"
        _LAST_PICK["code"] = code
        utils.debug(LOG, f"[challenge] picked {code} (attempt {state['hits'][code]})")
        center_x, center_y = _center(codes[code])
        return CustomRecognition.AnalyzeResult(
            box=(center_x, center_y, 1, 1),
            detail={"stage": code, "cleared": sorted(state["cleared"])},
        )


@AgentServer.custom_action("timeLimitedEvents_push_skip")
class TimeLimitedEventsStageProgressSkip(CustomAction):
    """把刚点开的关卡标记成"前置关卡未通关"，下一轮换一关推。

    被锁住的关卡根本没进战斗，不应该占用重试次数，所以顺手把计数清掉——
    等前置关卡通关、它被放出来时重新从第 1 次开始算。
    """

    def run(self, context, argv):
        try:
            mode, code = _LAST_PICK["mode"], _LAST_PICK["code"]
            if not mode or not code:
                utils.debug(LOG, "no stage picked to mark; ignored")
                return True
            state = _state(mode)
            state["blocked"].add(code)
            state["hits"].pop(code, None)
            utils.debug(LOG, f"[{mode}] {code} locked by an uncleared pre-requisite; skipping")
            return True
        except Exception as error:
            utils.log(LOG, f"failed to mark stage as blocked: {error!r}")
            return False


@AgentServer.custom_action("timeLimitedEvents_push_cleared")
class TimeLimitedEventsStageProgressCleared(CustomAction):
    """把刚点开的关卡标记成已通关，之后选关不再点它。

    挑战模式用：通关与否由管线在关卡面板里判定——「挑战」按钮还在但「特殊奖励」
    区块已经没了，说明这一关通关过（首次通关奖励自动领取、区块消失）。刚通关的
    关卡可能解锁了后面被前置挡住的关，所以顺手清空阻塞集合，让它们下一轮能被重新
    选中。
    """

    def run(self, context, argv):
        try:
            mode, code = _LAST_PICK["mode"], _LAST_PICK["code"]
            if not mode or not code:
                utils.debug(LOG, "no stage picked to mark; ignored")
                return True
            state = _state(mode)
            state["cleared"].add(code)
            state["uncleared"].discard(code)
            state["hits"].pop(code, None)
            state["blocked"].clear()
            utils.debug(LOG, f"[{mode}] {code} already cleared; skipping it")
            return True
        except Exception as error:
            utils.log(LOG, f"failed to mark stage as cleared: {error!r}")
            return False


@AgentServer.custom_action("timeLimitedEvents_push_reset")
class TimeLimitedEventsStageProgressReset(CustomAction):
    """每个任务开始时清空上一轮残留的关卡状态。"""

    def run(self, context, argv):
        _reset()
        utils.debug(LOG, "stage state cleared")
        return True


@AgentServer.custom_action("timeLimitedEvents_sweep_reset")
class TimeLimitedEventsSweepReset(CustomAction):
    """扫荡段开始时清掉推图翻页节点的滚动指纹。

    `scroll_end` 的状态按节点名跨任务保留。扫荡复用
    `TimeLimitedEvents-StageProgress-MaterialScroll` 时，如果不清，可能一进来就吃到上一段
    留下的旧指纹、直接判「已经到底」，结果扫了个靠前的关。
    """

    def run(self, context, argv):
        scroll_end.reset_state("TimeLimitedEvents-StageProgress-MaterialScroll")
        utils.debug(LOG, "scroll state reset for material sweep")
        return True
