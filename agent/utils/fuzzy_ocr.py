"""通用 OCR 增强识别：在 roi 里逐行 OCR，和 expected 做模糊匹配。

注册节点：`fuzzy_ocr`（识别）。

MaaFramework 的 OCR 识别用 `expected` 做子串/正则匹配，OCR 截断（「伊利昂」vs
「伊利昂之围」）、多字、错一两个字就认不到；这个节点把 `best_fuzzy` 暴露成节点，
JSON 可以直接用，`expected` 按字面量处理（不是正则）。

参数（`custom_recognition_param`）：

    expected      必填，文案列表，中英文都写。
    min_matched   可选，默认 2：实际对上的最少字数，挡住单字碎片。

扫描区用节点自己的标准 `roi` 字段（可选，不写时整帧）：引擎解析后通过 `argv.roi`
传入。
匹配按纵坐标从上到下，第一条命中的行就是结果——列表/页签场景里位置本身有语义；
需要「全场最高分」的场景（如商店入口可能出现在任意位置）继续在 agent 代码里
`from common.best_fuzzy import best_fuzzy` 自己循环。
"""

import common.pi_common as utils
from common.best_fuzzy import best_fuzzy
from maa.agent.agent_server import AgentServer
from maa.custom_recognition import CustomRecognition

LOG = "FuzzyOcr"
DEFAULT_MIN_MATCHED = 2


@AgentServer.custom_recognition("fuzzy_ocr")
class FuzzyOcr(CustomRecognition):
    """逐行模糊匹配的活动/页签识别。命中返回该行 OCR 框，未命中返回 miss。"""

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

        # roi 已由引擎解析（节点 roi 缺省为整帧）；image 是整帧，不重复裁剪。
        roi = utils.box_tuple(argv.roi)
        words = utils.ocr_words(context, argv.image, roi)
        words = [(text, box) for text, box in words if text and box]
        words.sort(key=lambda word: word[1][1])

        for text, box in words:
            hit = best_fuzzy(text, expected, min_matched=min_matched)
            if not hit:
                continue
            alias, score = hit
            utils.debug(
                LOG, f"matched {text!r} -> {alias!r} score={score:.3f} box={box}"
            )
            return CustomRecognition.AnalyzeResult(
                box=tuple(box),
                detail={"text": text, "match": alias, "score": round(score, 3)},
            )

        utils.debug(LOG, f"no line matched in {roi} (expected={expected})")
        return CustomRecognition.AnalyzeResult(box=None, detail={"reason": "not found"})
