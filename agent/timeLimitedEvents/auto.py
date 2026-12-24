"""首页左栏的版本活动页签选择（自动模式 + 手动模式）。

首页左栏是一列活动条目，文案随版本更新而变，OCR 还经常截断或认错一个字；而"选哪个
活动"又决定了后面整条活动链要套哪套配置。这两件事都不是固定文案的 OCR/模板节点能表达
的：要在一帧里比较多个候选、跨轮次去重，并在点开页签之前把该活动的覆盖套到管线上。
所以选择逻辑放 agent，翻页、到底判定和收尾仍然留在管线。

手动模式走通用节点 `fuzzy_ocr`：任务节点 `TimeLimitedEvents-Pick-Click` 是固定的
Custom 识别，扫描区由节点自己的标准 `roi` 提供（PC 端在 `resource_pc` 覆盖 roi）。
识别文案不在节点里，也不在活动文件里：生成器把活动 `Info.attach.match` 复制进选项
case 的 `custom_recognition_param.expected`，活动文件仍是唯一编写源。节点本身只做
「roi 里逐行 OCR + 模糊匹配 + 返回命中行框」，和版本活动无关（见 `agent/utils/fuzzy_ocr.py`）。

## 识别流程（自定义识别 timeLimitedEvents_auto_pick）

1. 只看引擎交来的这一帧：在节点 `roi`（`argv.roi`）里 OCR，按纵坐标从上往下逐行匹配；
2. 每行跟注册表里所有未执行活动的 `match` 做模糊匹配（`common.best_fuzzy.best_fuzzy`：
   短串作 needle 滑窗比对，容忍截断、多字、错一字；只对上 1 个字的碎片直接丢弃），取分
   最高且领先第二名不少于 `AMBIGUITY_MARGIN` 的那个；
3. 命中后先套注册表的 `reset`（关掉上一个活动打开的可选子链）、再套本活动的
   `overrides`，然后把 `gates` 里显式写了 `max_hit` 的节点清零——和返回页签框在同一个
   回调里做完，点进活动时节点已经是本活动的配置；
4. 未命中只表示这一帧里没有还没执行的活动，翻页、到底、收尾交给管线节点。

## 注册表（TimeLimitedEvents-Auto-Config）

由 `scripts/gen_activity_options.py` 生成，不要手改：

    activities  必填。活动列表 [{name, case, match, overrides}]，case 用于去重，name 只进日志；
                为空时自动选择直接禁用
    reset       可选，默认空。活动之间切换都要先套的覆盖（可选子链 enabled:false 等）
    gates       可选，默认空。活动链里显式写了 max_hit 的节点名，每轮清零

首页扫描区由两个选择节点各自的顶层 `roi` 提供（`roi` 可选，不写时整帧；base 里是
`(33, 37, 259, 414)`），手动/自动共用同一个值；PC 端在 `resource_pc` 里覆盖节点的 `roi`。

加活动 = 在活动文件里写 `TimeLimitedEvents-<活动>-Info`（`attach.match`）和
`TimeLimitedEvents-<活动>-Auto`（`attach.case` / `label` / `overrides`），再跑一次生成器。
`match` 填首页左栏的 OCR 文案，中英文都写。

## 约定

- 按 `case` 去重：同名页签（上/下篇）只会选一次。
- 页签识别不写在活动里：自动模式由 `TimeLimitedEvents-Pick-Auto` 接管，手动模式走通用
  的 `fuzzy_ocr`（expected 由生成器从 `Info.attach.match` 写入用例）；
  `TimeLimitedEvents-Pick-Click` 不再是 OCR/Banner 节点。
- 同帧两个活动的分差小于 `AMBIGUITY_MARGIN` 就不选：套错 overrides 并点错页签的代价
  比多翻一页大。
- 状态按任务清空：`task_id` 变化时重置去重集合。翻页状态归管线管：每轮进入
  `TimeLimitedEvents-Pick-ResetScroll` 时由 `scroll_reset` 动作清掉滚动指纹。
- 扫描区按模拟器版面给默认值，PC 端在 `resource_pc` 里覆盖两个选择节点的顶层 `roi`。
"""

import copy

import common.pi_common as utils
from common.best_fuzzy import best_fuzzy
from maa.agent.agent_server import AgentServer
from utils.clear_hit_count import clear_nodes
from maa.custom_recognition import CustomRecognition

LOG = "TimeLimitedEventsAuto"
CONFIG_NODE = "TimeLimitedEvents-Auto-Config"

# 同一帧里两个活动的匹配分差小于这个值就判为歧义，这一帧不选。
AMBIGUITY_MARGIN = 0.05

_STATE = {}


def _state(task_id):
    if _STATE.get("task_id") != task_id:
        _STATE.clear()
        _STATE.update({"task_id": task_id, "done": set(), "finished": False})
    return _STATE


def _miss(reason):
    return CustomRecognition.AnalyzeResult(box=None, detail={"reason": reason})


def _best_activity(text, activities, done):
    """这一行 OCR 最像哪个活动；歧义时返回 None。"""
    ranked = []
    for entry in activities:
        if entry.get("case") in done:
            continue
        hit = best_fuzzy(text, entry.get("match") or [])
        if hit:
            ranked.append((hit[1], entry))
    if not ranked:
        return None
    ranked.sort(key=lambda item: item[0], reverse=True)
    if len(ranked) > 1 and ranked[0][0] - ranked[1][0] < AMBIGUITY_MARGIN:
        utils.debug(
            LOG,
            f"ambiguous {text!r}: "
            f"{[(entry.get('case'), round(score, 3)) for score, entry in ranked[:2]]}",
        )
        return None
    score, entry = ranked[0]
    utils.debug(LOG, f"match {text!r} -> {entry.get('case')!r} score={score:.3f}")
    return entry


def _pick_on_screen(context, image, roi, activities, done):
    """当前帧里最靠上的未执行活动 -> (entry, box)；没有返回 None。

    翻页和到底判定都在管线（复用的 `TimeLimitedEvents-Pick-Scroll` / `scroll_end`），
    这里只看引擎交给识别回调的这一帧。
    """
    words = utils.ocr_words(context, image, roi)
    words = [(text, box) for text, box in words if text and box]
    words.sort(key=lambda word: word[1][1])
    for text, box in words:
        entry = _best_activity(text, activities, done)
        if entry:
            return entry, box
    return None


def _apply(context, entry, reset, gates):
    # 先把可选子链关掉（reset），再套本活动的覆盖：字段合并且后者优先。
    # 上一个活动留下的 recognition/any_of 不需要恢复——节点被 disabled 后不会执行。
    if reset:
        context.override_pipeline(reset)
    overrides = copy.deepcopy(entry.get("overrides") or {})
    applied = context.override_pipeline(overrides) if overrides else True
    clear_nodes(context, gates)
    utils.debug(
        LOG,
        f"overrides applied={applied} reset={sorted(reset or {})} "
        f"nodes={sorted(overrides)} gates={len(gates or [])}",
    )


@AgentServer.custom_recognition("timeLimitedEvents_auto_pick")
class TimeLimitedEventsPickAuto(CustomRecognition):
    """自动模式的活动页签选择。命中返回页签框；没活动了返回未命中。"""

    def analyze(self, context, argv):
        try:
            return self._analyze(context, argv)
        except Exception as error:
            utils.log(LOG, f"pick failed, treated as miss: {error!r}")
            return _miss(f"error: {error!r}")

    def _analyze(self, context, argv):
        task_detail = getattr(argv, "task_detail", None)
        state = _state(getattr(task_detail, "task_id", None))
        if state["finished"]:
            utils.debug(LOG, "no activity left; skip")
            return _miss("finished")

        config = context.get_node_data(CONFIG_NODE) or {}
        attach = config.get("attach") or {}
        activities = attach.get("activities") or []
        if not activities:
            utils.log(LOG, "no activities configured; auto pick disabled")
            state["finished"] = True
            return _miss("no activities configured")

        if all(entry.get("case") in state["done"] for entry in activities):
            # 全部执行过就不必再 OCR；翻页/收尾交给管线。
            state["finished"] = True
            utils.log(LOG, "all configured activities have been executed")
            return _miss("all activities done")

        # 扫描区取节点自己的 roi：引擎已解析，缺省是整帧。
        roi = utils.box_tuple(argv.roi)
        reset = attach.get("reset") or {}
        gates = attach.get("gates") or []
        found = _pick_on_screen(context, argv.image, roi, activities, state["done"])
        if not found:
            # 单帧未命中不代表没有活动了：下面可能还有页，交给翻页节点。
            utils.debug(
                LOG,
                f"no configured activity on this screen (done={sorted(state['done'])})",
            )
            return _miss("no activity on screen")

        entry, box = found
        state["done"].add(entry.get("case"))
        _apply(context, entry, reset, gates)
        utils.log(LOG, f"picked activity {entry.get('name')!r} ({entry.get('case')})")
        return CustomRecognition.AnalyzeResult(
            box=tuple(box),
            detail={"activity": entry.get("case"), "box": list(box)},
        )
