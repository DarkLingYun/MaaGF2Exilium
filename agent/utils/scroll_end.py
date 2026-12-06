"""通用滚动到底判定与滚动状态重置。

注册两个节点：

- ``scroll_end``（识别）：比较滑动前后 ``roi`` 的相似度，判断一段滚动是否到底。
  命中时返回 1×1 框，表示"还能滑、请再滑一次"；未命中表示这一帧和上一帧相同
  （到顶/到底/滑不动）。参数见 ``ScrollEnd`` 类 docstring：``roi``、``max_scroll``
  必填；``mode``、``same_threshold``、``probe_on_same`` 可选。
- ``scroll_reset``（动作）：清掉指定节点的滚动指纹，参数 ``nodes`` 必填。

页面归属不归本节点管：调用方先用 OnMap/标题识别确认自己在正确的列表页，本节点
只回答"这一帧和上一帧是不是同一页"。
"""

import common.pi_common as utils
from maa.agent.agent_server import AgentServer
from maa.custom_action import CustomAction
from maa.custom_recognition import CustomRecognition

# node_name -> {"signature": ..., "snapshot": ..., "scrolls": ..., "same_streak": ...}
# 按节点名存在 agent 进程里，跨任务保留。签名/快照记的是"滑动前"的画面：某次滑动后
# 直接找到了目标，指纹就会停在起始位置；同一节点被多个调用方复用时，下一次搜索重新
# 打开页面又回到同一位置，会被误判成"没变化=已到底"。probe_on_same 用于这种情况。
_SCROLL_STATE = {}


def reset_state(node_name):
    """清掉某个节点留下的滚动指纹和计数（段边界用）。

    `max_scroll` 是跨轮次/跨任务累加的：如果上一段结束时没走到"同页"或"预算用尽"，
    下一段第一次调用可能直接吃到旧计数/旧指纹，表现为"一进来就说到底"。
    """
    _SCROLL_STATE.pop(node_name, None)


@AgentServer.custom_action("scroll_reset")
class ScrollReset(CustomAction):
    """段边界清掉某些节点的滚动指纹，节点名由 `custom_action_param.nodes` 提供（必填，节点名列表）。

    作为回顶/重新打开列表这类节点前面的独立动作节点用，节点名留在管线 JSON 里，
    agent 的流程代码不需要认识具体节点。
    """

    def run(self, context, argv):
        params = utils.load_param(argv.custom_action_param)
        nodes = params.get("nodes") or []
        for name in nodes:
            reset_state(name)
        utils.debug("scroll_reset", f"cleared {nodes}")
        return True


# 同一页的判定方式
MODES = ("background", "text")

# 缺省相似度阈值：1 = 完全一致，0 = 完全不同。
# 实测静止帧 0.90（图片）/ 1.00（文字），一次整屏滑动 0.21 / 0.00，0.7 落在空档中间。
DEFAULT_SAME_THRESHOLD = 0.7

# 图片相似度用画面自身的对比度做归一化；近纯色画面下给一个下限，防止微小噪声被放大。
SCALE_FLOOR = 8.0


@AgentServer.custom_recognition("scroll_end")
class ScrollEnd(CustomRecognition):
    """通用滚动操作及识别，通过操作前后 roi 的相似度判断是否滚动到底。

    参数：
        roi             要观察的区域，必填。要包含随滚动一起位移的内容。
        max_scroll      一段最多连滑几次，必填。
                        "一段" = 一次进入本节点后的连续滑动，止于"同一页"或"用满 max_scroll"。
                        两种收尾都归零，所以它是"每段重新计数"，**不是**"本进程总共只准滑几次"。
        mode            同一页的判定方式，可选，默认 background：
                        - background：图片指纹，比较 roi 的灰度相似度。
                          背景在动（海面、光尘、雨雪）但文字固定的列表建议用 text。
                        - text：OCR roi 里的所有文字，比较前后帧同名文字的位置。
                          文字集合没有交集时判为不同页；某个词都没认到时退回图片比对。
        same_threshold  相似度阈值 0~1，可选，默认 0.7，越大越严（1 = 必须完全一致）：
                        - background：1 - min(1, MAD / scale)。scale 取画面自身的平均
                          绝对偏差（下限 8），所以不用按地图调固定值。
                        - text：1 - min(1, max(|dx| / 上一帧 box 宽, |dy| / box 高))，
                          取所有同名文字里最差的一个。
        probe_on_same   可选，默认 false。画面与上次相同时先补滑一次再确认，用于同一节点
                        被多个调用方复用、且每段开始时可能回到同一位置的场景。

    页面归属不归本节点管：调用方应当先用 OnMap/标题识别确认自己在正确的列表页，再加一道
    兜底节点；本节点只回答"这一帧和上一帧是不是同一页"。
    """

    def analyze(self, context, argv):
        try:
            return self._analyze(context, argv)
        except Exception as error:
            utils.log("scroll_end", f"recognition failed, treated as miss: {error!r}")
            return CustomRecognition.AnalyzeResult(box=None, detail={"error": repr(error)})

    def _analyze(self, context, argv):
        params = utils.load_param(argv.custom_recognition_param)

        mode = params.get("mode") or "background"
        if mode not in MODES:
            utils.log("scroll_end", f"unknown mode {mode!r}; node disabled")
            return CustomRecognition.AnalyzeResult(
                box=None, detail={"reason": f"unknown mode: {mode}"}
            )

        roi = params.get("roi")
        if not roi:
            utils.log("scroll_end", "roi is not configured; node disabled")
            return CustomRecognition.AnalyzeResult(box=None, detail={"reason": "roi not configured"})

        limit = params.get("max_scroll")
        if limit is None:
            utils.log("scroll_end", "max_scroll is not configured; node disabled")
            return CustomRecognition.AnalyzeResult(box=None, detail={"reason": "max_scroll not configured"})

        try:
            threshold = float(params.get("same_threshold", DEFAULT_SAME_THRESHOLD))
        except (TypeError, ValueError):
            threshold = DEFAULT_SAME_THRESHOLD
        threshold = min(1.0, max(0.0, threshold))

        # 状态按节点名跨任务保留，而指纹记的是"滑动前"的画面：某次滑动后直接找到了目标，
        # 指纹就会停在起始位置。同一节点被多个调用方复用时（如活动列表的各个子任务），
        # 下一次搜索重新打开页面又回到同一位置，会被误判成"没变化=已到底"。
        # probe_on_same 让首次相同先补滑一次，下一帧仍相同才收手。
        probe_on_same = bool(params.get("probe_on_same", False))
        state = _SCROLL_STATE.setdefault(
            argv.node_name,
            {"signature": None, "snapshot": None, "scrolls": 0, "same_streak": 0},
        )
        if state["scrolls"] >= limit:
            # 用满预算也要归零——本段到此为止，下次再进这个节点该重新给满预算。
            # 不归零的话，只要有一次赶上"roi 里有动画"或"列表比预算深"，计数器就永久
            # 卡在上限，之后每次调用都在这里早退，节点在该进程里静默失效。
            # 真正防无限滑的是引擎侧按 task 重置的 max_hit，不是这个计数器。
            state["scrolls"] = 0
            state["same_streak"] = 0
            utils.log("scroll_end", f"max_scroll {limit} reached; stopping this sweep")
            return CustomRecognition.AnalyzeResult(box=None, detail={"reason": "scroll budget exhausted"})

        roi = tuple(roi)
        signature = self._region_signature(argv.image, roi)
        snapshot = None
        similarity = None
        detail = {"mode": mode}

        if mode == "text":
            snapshot = self._text_items(context, argv.image, roi)
            if snapshot and state["snapshot"]:
                similarity = self._text_similarity(state["snapshot"], snapshot)
                detail.update({"texts": len(snapshot), "similarity": round(similarity, 3)})
            else:
                # 当前帧或上一帧一个字都没认到，文字模式无从判断：退回图片比对。
                detail["fallback"] = "no text"

        if similarity is None:
            similarity = self._image_similarity(state["signature"], signature)
            detail["similarity"] = round(similarity, 3)

        if similarity >= threshold:
            if probe_on_same and state["same_streak"] == 0:
                # 可能是上一段留下的旧指纹（页面已重新打开）。补滑一次：真到底则
                # 下一帧仍相同，若是旧指纹，这一滑会带来变化，搜索继续。
                state["same_streak"] = 1
                utils.debug("scroll_end", f"[{mode}] same page; probing one more scroll")
            else:
                # 这一段连滑结束了（到顶/到底/滑不动）：计数归零，让下一段从满预算开始。
                state["scrolls"] = 0
                state["same_streak"] = 0
                utils.debug("scroll_end", f"[{mode}] same page ({similarity:.3f}); scroll finished")
                return CustomRecognition.AnalyzeResult(
                    box=None, detail={**detail, "reason": "same page"}
                )
        else:
            state["same_streak"] = 0

        state["signature"] = signature
        state["snapshot"] = snapshot
        state["scrolls"] += 1
        utils.debug("scroll_end", f"[{mode}] scroll #{state['scrolls']} ({similarity:.3f})")
        return CustomRecognition.AnalyzeResult(
            box=(0, 0, 1, 1),
            detail={**detail, "scroll": state["scrolls"]},
        )

    def _text_items(self, context, image, roi):
        """OCR `roi` 里的所有文字，返回 text -> (x, y, w, h)。

        同名文字只保留第一个：本版只支持列表里文案唯一的场景（关卡代号这类）。
        """
        items = {}
        for text, box in utils.ocr_words(context, image, roi):
            if not text or not box:
                continue
            items.setdefault(text, box)
        return items

    def _text_similarity(self, before, after):
        """前后帧同名文字的相似度：取所有共同文字里最差的一个。

        用上一帧的 box 尺寸做归一化：|dx|/w、|dy|/h 超过阈值就判这个字移动了。
        用 `min` 而不是平均——同一页要求所有内容都在原位，平均会放过一个字。
        """
        common = [text for text in after if text in before]
        if not common:
            return 0.0
        worst = 1.0
        for text in common:
            px, py, pw, ph = before[text]
            cx, cy, _cw, _ch = after[text]
            ratio = max(abs(cx - px) / max(pw, 1), abs(cy - py) / max(ph, 1))
            worst = min(worst, 1.0 - min(1.0, ratio))
        return worst

    def _image_similarity(self, before, after):
        """前后帧的图片相似度：1 - MAD / 画面自身的平均绝对偏差。

        用画面对比度归一化，而不是固定的 255 或按地图调的常数：低对比度的列表和
        高对比度的海景自动适配。
        """
        if not before or not after or len(before) != len(after):
            return 0.0
        mad = sum(abs(a - b) for a, b in zip(before, after)) / len(before)
        mean = sum(after) / len(after)
        scale = sum(abs(value - mean) for value in after) / len(after)
        scale = max(scale, SCALE_FLOOR)
        return 1.0 - min(1.0, mad / scale)

    def _region_signature(self, image, roi, cols=64, rows=36):
        """把 `roi` 区域压成一个粗指纹（灰阶采样点元组），用来判断"屏幕有没有变"。

        按步长抽样成至多 cols x rows 的灰度小块。不做插值、不做精确比对——
        只回答"变了没有"，所以抗噪比精度重要。
        """
        x, y, w, h = (int(v) for v in roi)
        height, width = image.shape[0], image.shape[1]
        patch = image[max(0, y):min(height, y + h), max(0, x):min(width, x + w)]
        if patch.size == 0:
            return ()

        step_y = max(1, patch.shape[0] // rows)
        step_x = max(1, patch.shape[1] // cols)
        coarse = patch[::step_y, ::step_x]
        if coarse.ndim == 3:
            coarse = coarse.mean(axis=2)
        return tuple(int(v) for v in coarse.ravel())
