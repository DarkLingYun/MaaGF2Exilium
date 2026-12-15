"""通用 OCR 增强识别：在 roi 里逐行 OCR，和 expected 做模糊匹配。

注册节点：`fuzzy_ocr`（识别）。

MaaFramework 的 OCR 识别用 `expected` 做子串/正则匹配，OCR 截断（「伊利昂」vs
「伊利昂之围」）、多字、错一两个字就认不到；这个节点把 `best_fuzzy` 暴露成节点，
JSON 可以直接用，`expected` 按字面量处理（不是正则）。

参数（`custom_recognition_param`）：

    expected      必填，文案列表，中英文都写。
    min_matched   可选，默认 2：实际对上的最少字数，挡住单字碎片。
    order         可选，默认 top：`top` 取从上到下第一个命中行（列表/页签场景，
                  位置本身有语义）；`score` 取全场分数最高的一行（入口/按钮可能
                  出现在任意位置，上方还有别的相似文字时用）。

扫描区用节点自己的标准 `roi` 字段（可选，不写时整帧）：引擎解析后通过 `argv.roi`
传入。
"""

import common.pi_common as utils
from common.best_fuzzy import best_fuzzy
from maa.agent.agent_server import AgentServer
from maa.custom_recognition import CustomRecognition

LOG = "FuzzyOcr"
DEFAULT_MIN_MATCHED = 2
DEFAULT_ORDER = "top"


@AgentServer.custom_recognition("fuzzy_ocr")
class FuzzyOcr(CustomRecognition):
    """逐行模糊匹配的活动/页签识别。命中返回该行 OCR 框，未命中返回 miss。

    `order` 决定选哪一行：`top`（默认）按纵坐标从上到下取第一行命中，`score`
    取 `best_fuzzy` 分数最高的一行（同分取最靠上的）。
    """

    def analyze(self, context, argv):
        try:
            return self._analyze(context, argv)
        except Exception as error:
            utils.log(LOG, f"fuzzy ocr failed, treated as miss: {error!r}")
            return CustomRecognition.AnalyzeResult(
                box=None, detail={"error": repr(error)}
            )

    def _analyze(self, context, argv):
        params = utils.load_param(argv.custom_recognition_param)
        expected = params.get("expected") or []
        if isinstance(expected, str):
            expected = [expected]
        expected = [value for value in expected if isinstance(value, str) and value]
        if not expected:
            utils.debug(LOG, "no expected configured; miss")
            return CustomRecognition.AnalyzeResult(
                box=None, detail={"reason": "no expected"}
            )

        try:
            min_matched = int(params.get("min_matched", DEFAULT_MIN_MATCHED))
        except (TypeError, ValueError):
            min_matched = DEFAULT_MIN_MATCHED

        order = str(params.get("order") or DEFAULT_ORDER).strip().lower()

        # roi 已由引擎解析（节点 roi 缺省为整帧）；image 是整帧，不重复裁剪。
        roi = utils.box_tuple(argv.roi)
        words = utils.ocr_words(context, argv.image, roi)
        words = [(text, box) for text, box in words if text and box]
        # 先按纵坐标排序：order=top 直接取第一条；order=score 同分时也取最靠上的。
        words.sort(key=lambda word: word[1][1])

        matches = []
        for text, box in words:
            hit = best_fuzzy(text, expected, min_matched=min_matched)
            if not hit:
                continue
            alias, score = hit
            matches.append((score, alias, text, box))

        if not matches:
            utils.debug(LOG, f"no line matched in {roi} (expected={expected})")
            return CustomRecognition.AnalyzeResult(
                box=None, detail={"reason": "not found"}
            )

        # max 在同分时返回第一个，words 已按 y 排序，所以并列时取最靠上的。
        score, alias, text, box = (
            max(matches, key=lambda item: item[0]) if order == "score" else matches[0]
        )
        utils.debug(
            LOG,
            f"matched {text!r} -> {alias!r} score={score:.3f} box={box} order={order}",
        )
        return CustomRecognition.AnalyzeResult(
            box=tuple(box),
            detail={"text": text, "match": alias, "score": round(score, 3)},
        )
