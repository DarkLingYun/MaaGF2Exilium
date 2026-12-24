"""通用战斗部署界面 —— 未上阵人形逐个补进空部署位。

注册两个节点：

- `common_combat_deploy_incomplete`（识别）：读顶部「部署人形 x/y」，回答
  “是否还没铺满”。命中 = 还该继续补；未命中 = 满员或计数读不出。
- `common_combat_deploy_one`（动作）：在当前部署页补一个人形；成功返回
  `True`，补不动返回 `False`，由管线 JSON 的 `on_error` 转到开始按钮。

重排名单、逐格循环、什么时候收手都在 `assets/resource/base/pipeline/public/
通用战斗.json` 的节点里；这里只保留 JSON 表达不了的部分：数值比较（计数
`current < total`）和选格/读按钮/换人形之间需要连续操作的候选循环。

## `common_combat_deploy_incomplete` 参数（`custom_recognition_param`）

扫描区优先用节点自己的标准 `roi`（引擎通过 `argv.roi` 传入）；不写或等于
整帧时回落到 `count_roi`。

- `count_roi`：可选，默认 `[560, 10, 110, 45]`。顶部计数的 OCR 区域。
- `settle_frames`：可选，默认 `3`。计数为 0/0 或读不出时最多重拍几帧。
- `settle_delay`：可选，默认 `0.4` 秒。重拍间隔。

## `common_combat_deploy_one` 参数（`custom_action_param`）

版面/阈值/节奏键全部可选，未配置时取本文件 `FILL_DEFAULTS`；资源层覆盖是
整对象替换，所以英文资源只写文案键，其余键回落到默认值。

按钮文案是 **required**（JSON 不能替资源层决定语言，缺失时动作直接失败）：

| 键 | 说明 |
|---|---|
| `deploy_keywords` | 按钮显示「部署人形」= 选中的是空格 |
| `withdraw_keywords` | 显示「撤回人形」= 格子里已经有人 |
| `replace_keywords` | 格子里正站着被选中的人形 |
| `hint_keywords` | 未选中格子的提示；最先判定，避免英文提示里的 deploy 被当成按钮 |

版面参数（roi 为 `[x, y, w, h]`，坐标与节点所在资源的画面一致）：

| 键 | 默认 | 说明 |
|---|---|---|
| `count_roi` | `[560, 10, 110, 45]` | 顶部计数的 OCR 区域；与识别节点的 `roi` 保持同值 |
| `button_roi` | `[950, 640, 330, 70]` | 右下角按钮 OCR 区域，覆盖 PC 与模拟器两套按钮条 |
| `button_target` | `[1140, 678]` | 读不到按钮文字框时的点击点 |
| `roster_roi` | `[880, 100, 400, 620]` | 右侧名单扫描区域 |
| `roster_first` | `[1060, 164]` | 固定网格第一个勾选框中心，仅在像素定位不到卡片时使用 |
| `roster_step` | `[93, 112]` | 固定网格的列距、行距 |
| `roster_columns` | `3` | 固定网格列数 |
| `roster_rows` | `4` | 固定网格行数 |
| `portrait_offset` | `[-22, 25]` | 勾选框中心到头像中心的偏移；点勾选框不算选中 |
| `card_reach` | `130` | 细条往上多少像素算这张卡的版面 |
| `portrait_reach` | `50` | 细条卡：细条往上多少像素是头像落点 |
| `border_portrait` | `55` | 橙框卡：框内头像落点的竖直高度 |
| `check_half` | `9` | 勾选框判定邻域半边长（19×19） |
| `cell_roi` | `[0, 80, 985, 560]` | 部署格扫描区域；右边界还会按名单左沿收紧 |
| `cell_margin` | `12` | 部署格扫描右边界与名单左沿的间距 |
| `max_cells` | `8` | 每轮最多尝试的部署格数 |

识别阈值：

| 键 | 默认 | 说明 |
|---|---|---|
| `bar_min_width` / `bar_max_width` | `60` / `140` | 橙色细条宽度范围 |
| `bar_max_height` | `7` | 橙色细条最大高度 |
| `bar_min_area` | `150` | 橙色连通域像素数下限，细条、橙框、勾选框共用 |
| `border_min_width` / `border_max_width` | `70` / `150` | 选中卡整圈橙框的宽度范围 |
| `border_min_height` / `border_max_height` | `90` / `180` | 橙框高度范围 |
| `check_min` / `check_max` | `14` / `26` | 勾选框边长范围 |
| `check_orange_min` | `0.3` | 勾选框邻域橙色像素占比，达到即算已上阵 |
| `min_cell_area` | `240` | 部署格描边连通域的最小像素数 |
| `min_cell_width` / `min_cell_height` | `50` / `36` | 部署格外接框的最小宽高 |

节奏：

| 键 | 默认 | 说明 |
|---|---|---|
| `click_delay` | `0.5` | 每次点击后的等待秒数 |
| `deploy_delay` | `1.5` | 按下部署后等结算动画刷新计数的秒数 |
| `max_passes` | `3` | 单次补员最多扫描轮数（吸收入场动画抖动） |

流程细节与实测记录见 `docs/通用战斗缺员开始.md`。
"""

import re
import time

import numpy as np

import common.pi_common as utils
from maa.agent.agent_server import AgentServer
from maa.custom_action import CustomAction
from maa.custom_recognition import CustomRecognition

LOG = "AutoDeploy"

COUNT_DEFAULTS = {
    # 比管线里那个 80x35 的框宽一圈：框贴着「部署人形」标题和右侧「作战效能」时，
    # 小截图里的「4/5」经常整个识别不出来（PC 实测），留出上下文才稳
    "count_roi": [560, 10, 110, 45],
    "settle_frames": 3,
    "settle_delay": 0.4,
}

FILL_DEFAULTS = {
    # 与识别节点的 roi 保持同值；动作拿不到网关的 roi，只能自己带一份
    "count_roi": [560, 10, 110, 45],
    # 覆盖 PC 和模拟器两套按钮条：PC 在 y 655 一带，模拟器在 y 640-690
    "button_roi": [950, 640, 330, 70],
    "button_target": [1140, 678],
    # 右侧名单用橙色细条定位，见 `_roster_cards`。细条 PC 宽 84 高 3、
    # 模拟器宽 100 高 4；卡片被选中时细条并进整圈橙框（PC 86x106、模拟器 108x132）
    "roster_roi": [880, 100, 400, 620],
    "bar_min_width": 60,
    "bar_max_width": 140,
    "bar_max_height": 7,
    "bar_min_area": 150,
    "border_min_width": 70,
    "border_max_width": 150,
    "border_min_height": 90,
    "border_max_height": 180,
    "check_min": 14,
    "check_max": 26,
    # 底条往上多少像素算这张卡的版面（竖着多留些，勾选框在卡片最上沿）
    "card_reach": 130,
    # 底条往上多少像素点头像；选中卡（橙框）内部点头像的落点高度
    "portrait_reach": 50,
    "border_portrait": 55,
    # 一条细条都找不到时退回的固定网格：第一个头像右上角勾选框中心、列距行距
    "roster_first": [1060, 164],
    "roster_step": [93, 112],
    "roster_columns": 3,
    "roster_rows": 4,
    "check_half": 9,
    "check_orange_min": 0.3,
    # 勾选框中心 -> 头像中心（点头像才算选中）
    "portrait_offset": [-22, 25],
    # 部署格的青色描边：右边界会再按名单左沿收紧，模拟器上名单从 x=918 就开始了
    "cell_roi": [0, 80, 985, 560],
    "cell_margin": 12,
    "min_cell_area": 240,
    "min_cell_width": 50,
    "min_cell_height": 36,
    "max_cells": 8,
    "click_delay": 0.5,
    # 按下部署后要等结算动画把顶部计数刷新出来，模拟器实测 1 秒偶尔还看不到
    "deploy_delay": 1.5,
    "max_passes": 3,
}

# 按钮文案必须由资源层提供：base 写中文，英文资源写英文。
REQUIRED_TEXT_KEYS = (
    "deploy_keywords",
    "withdraw_keywords",
    "replace_keywords",
    "hint_keywords",
)


def _settings(raw, defaults):
    settings = {key: (list(value) if isinstance(value, list) else value)
                for key, value in defaults.items()}
    for key, value in utils.load_param(raw).items():
        if value is not None:
            settings[key] = value
    return settings


def _center(box):
    return (box[0] + box[2] // 2, box[1] + box[3] // 2)


def _screencap(controller):
    image = controller.post_screencap().wait().get()
    if image is None or image.size == 0:
        return None
    return image


def _read_count(context, image, roi):
    """顶部「部署人形 x/y」里的 (当前, 上限)。读不出来返回 (None, None)。

    英文端 OCR 经常把「4/5」拆成「4」和「/5」两个框（模拟器实测），只按单个框
    匹配会一个都命中不了，所以再按阅读顺序把整段拼起来匹配一次。
    """
    words = utils.ocr_words(context, image, tuple(roi))

    def key(item):
        _text, box = item
        return ((box[1] + box[3] // 2) // 10, box[0]) if box else (0, 0)

    joined = " ".join(text or "" for text, _box in sorted(words, key=key))
    for candidate in [text or "" for text, _box in words] + [joined]:
        match = re.search(r"(\d+)\s*/\s*(\d+)", candidate)
        if match:
            return int(match.group(1)), int(match.group(2))
    return None, None


def _settle_count(context, controller, image, roi, frames, delay):
    """读计数；0/0 或读不出时重拍几帧，等页面把计数渲染出来。

    旧 `_fill` 在刚进部署页时会等 3 帧：PC 端首次进入先显示 0/0，再变成
    0/N。返回 (当前, 上限, 最后一帧)。
    """
    current, total = (_read_count(context, image, roi)
                      if image is not None else (None, None))
    for _ in range(max(0, int(frames))):
        if total is not None and total > 0:
            break
        if image is None:
            break
        time.sleep(float(delay))
        image = _after(controller, image)
        if image is not None:
            current, total = _read_count(context, image, roi)
    return current, total, image


def _read_button(context, image, settings):
    """右下角按钮的语义：deploy / withdraw / replace / other，外加按钮文字框中心。

    按钮长得一模一样，只能靠文案区分。选中空格是「部署人形」，选中有人的格子是
    「撤回人形」，选中的格子正站着被选中的人形时是「替换」；什么都没选中时那里是
    「请点击地格或拖拽以部署单位」/「Click tile or drag to deploy」。
    """
    words = utils.ocr_words(context, image, tuple(settings["button_roi"]))
    # 先判提示文案：英文提示里也有 "deploy"，被当成部署按钮就会白按
    if any(key in (text or "") for text, _box in words
           for key in settings["hint_keywords"]):
        return "other", None
    # 再判「撤回」：英文端如果撤回写成 Undeploy 之类，里面也含 Deploy，
    # 顺序反了就会把撤回当部署按下去。
    for word, _box in words:
        if any(key in (word or "") for key in settings["withdraw_keywords"]):
            return "withdraw", None
    for word, _box in words:
        if any(key in (word or "") for key in settings["replace_keywords"]):
            return "replace", None
    for word, box in words:
        if any(key in (word or "") for key in settings["deploy_keywords"]):
            return "deploy", (_center(box) if box else None)
    return "other", None


def _components(mask, min_area):
    """8 邻域连通域 -> `[(像素数, x, y, w, h), ...]`，坐标相对 mask 原点。"""
    rows, cols = np.nonzero(mask)
    points = set(zip(cols.tolist(), rows.tolist()))
    blobs = []
    seen = set()
    for start in points:
        if start in seen:
            continue
        seen.add(start)
        stack = [start]
        count = 0
        min_x = max_x = start[0]
        min_y = max_y = start[1]
        while stack:
            px, py = stack.pop()
            count += 1
            if px < min_x:
                min_x = px
            elif px > max_x:
                max_x = px
            if py < min_y:
                min_y = py
            elif py > max_y:
                max_y = py
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    nxt = (px + dx, py + dy)
                    if nxt in points and nxt not in seen:
                        seen.add(nxt)
                        stack.append(nxt)
        if count >= min_area:
            blobs.append((count, min_x, min_y, max_x - min_x + 1,
                          max_y - min_y + 1))
    return blobs


def _roster_cards(image, settings):
    """右侧名单 -> `([(头像落点, 是否已上阵), ...], 名单左沿 | None)`。

    每张头像卡底部有一条橙色细条，靠它定位卡片；卡片被选中时整圈描橙，细条
    并进这圈橙框、不再单独出现，所以宽高都接近卡片的整框也当成一张卡。已上阵
    的卡右上角有一个橙色勾选框：勾的中心落在卡片范围内就算这张卡已上阵。
    一条细条/整框都找不到时返回空列表，调用方退回 PC 的固定网格。
    """
    x, y, w, h = (int(value) for value in settings["roster_roi"])
    x1, y1 = max(0, x), max(0, y)
    x2 = min(int(image.shape[1]), x + w)
    y2 = min(int(image.shape[0]), y + h)
    if x2 <= x1 or y2 <= y1:
        return [], None

    patch = image[y1:y2, x1:x2].astype(np.int16)
    blue, green, red = patch[:, :, 0], patch[:, :, 1], patch[:, :, 2]
    mask = (red > 185) & (green > 40) & (green < 165) & (blue < 105)
    blobs = [(bx + x1, by + y1, bw, bh)
             for _area, bx, by, bw, bh
             in _components(mask, int(settings["bar_min_area"]))]

    bars, borders, checks = [], [], []
    for bx, by, bw, bh in blobs:
        if (settings["bar_min_width"] <= bw <= settings["bar_max_width"]
                and bh <= settings["bar_max_height"]):
            bars.append((bx, by, bw, bh))
        elif (settings["border_min_width"] <= bw <= settings["border_max_width"]
              and settings["border_min_height"] <= bh
              <= settings["border_max_height"]):
            borders.append((bx, by, bw, bh))
        elif (settings["check_min"] <= bw <= settings["check_max"]
              and settings["check_min"] <= bh <= settings["check_max"]):
            checks.append((bx, by, bw, bh))

    reach = int(settings["card_reach"])
    up = int(settings["portrait_reach"])
    inside = int(settings["border_portrait"])
    cards = []   # [(卡片外接框, 头像落点)]
    for bx, by, bw, bh in bars:
        cards.append(((bx - 6, by - reach, bw + 12, reach + bh + 6),
                      (bx + bw // 2, by - up)))
    for bx, by, bw, bh in borders:
        # 同一张卡的细条没并进橙框时两者会同时出现，别把一张卡记两遍。
        # 只比"细条是否整条落在橙框里"：卡片外接框往上留了 130 像素，
        # 拿外接框比会把下一行的细条也框进来。
        if any(bx <= bar_x + bar_w and bar_x <= bx + bw
               and by <= bar_y + bar_h and bar_y <= by + bh
               for bar_x, bar_y, bar_w, bar_h in bars):
            continue
        cards.append(((bx, by, bw, bh), (bx + bw // 2, by + inside)))

    check_centers = [(cx + cw // 2, cy + ch // 2)
                     for cx, cy, cw, ch in checks]
    result = []
    for (rx, ry, rw, rh), point in cards:
        deployed = any(rx <= cx < rx + rw and ry <= cy < ry + rh
                       for cx, cy in check_centers)
        result.append((point, deployed))
    left = min((rect[0] for rect, _point in cards), default=None)
    return result, left


def _deployed_flags(image, settings):
    """每个头像格是否已上阵：右上角有没有橙色勾选框。

    返回按行优先展开的布尔列表，长度 = 列数 x 行数。勾选框是橙底白勾的
    17x17 方块，取 19x19 邻域里橙色像素占比；实测已上阵 0.65 左右、
    未上阵 0.00，阈值 0.3 分得很开。
    """
    first_x, first_y = (int(v) for v in settings["roster_first"])
    step_x, step_y = (int(v) for v in settings["roster_step"])
    half = int(settings["check_half"])
    min_ratio = float(settings["check_orange_min"])
    rows = int(settings["roster_rows"])
    cols = int(settings["roster_columns"])
    height, width = image.shape[:2]

    flags = []
    for row in range(rows):
        for col in range(cols):
            cx = first_x + step_x * col
            cy = first_y + step_y * row
            x1, x2 = max(0, cx - half), min(width, cx + half + 1)
            y1, y2 = max(0, cy - half), min(height, cy + half + 1)
            if x2 <= x1 or y2 <= y1:
                flags.append(False)
                continue
            box = image[y1:y2, x1:x2].astype(np.int16)
            blue, green, red = box[:, :, 0], box[:, :, 1], box[:, :, 2]
            orange = ((red > 185) & (green > 40) & (green < 165) & (blue < 105))
            flags.append(bool(orange.mean() >= min_ratio))
    return flags


def _portrait_centers(settings):
    """点头像的落点，行优先，和 `_deployed_flags` 一一对应。"""
    first_x, first_y = (int(v) for v in settings["roster_first"])
    step_x, step_y = (int(v) for v in settings["roster_step"])
    off_x, off_y = (int(v) for v in settings["portrait_offset"])
    rows = int(settings["roster_rows"])
    cols = int(settings["roster_columns"])
    return [(first_x + step_x * col + off_x, first_y + step_y * row + off_y)
            for row in range(rows) for col in range(cols)]


def _after(controller, fallback):
    """再拍一张；拍不到就沿用旧帧（numpy 数组不能直接 `or`）。"""
    image = _screencap(controller)
    return fallback if image is None else image


def _cell_boxes(image, settings, right_limit=None):
    """青色描边连通域 -> 部署格外接框 `[(x, y, w, h, 像素数), ...]`。

    面积大的排前面：面积越大越可能是完整没被挡住的格子。`right_limit` 是画面
    右边界：模拟器上名单从 x=918 就开始了，选中卡的蓝色边框也是青色，不把扫描
    范围收到名单左沿之前，就会把点击名单里的一张卡当成部署格。

    被选中部署位的人形格子描边会被模型挡碎，碎片也比空位多，所以按面积排序
    能让完整空位先被试到。
    """
    x, y, w, h = (int(value) for value in settings["cell_roi"])
    if right_limit is not None:
        w = min(w, int(right_limit) - x)
    x1, y1 = max(0, x), max(0, y)
    x2 = min(int(image.shape[1]), x + w)
    y2 = min(int(image.shape[0]), y + h)
    if x2 <= x1 or y2 <= y1:
        return []

    patch = image[y1:y2, x1:x2].astype(np.int16)
    blue, green, red = patch[:, :, 0], patch[:, :, 1], patch[:, :, 2]
    mask = (blue - red >= 45) & (blue >= 150) & (green >= 120)

    min_width = int(settings["min_cell_width"])
    min_height = int(settings["min_cell_height"])
    boxes = []
    for count, bx, by, bw, bh in _components(
            mask, int(settings["min_cell_area"])):
        if bw < min_width or bh < min_height:
            continue
        boxes.append((bx + x1, by + y1, bw, bh, count))

    boxes.sort(key=lambda item: -item[4])
    return boxes[: int(settings["max_cells"])]


def _probe_points(box, wide):
    """一个格子里的候选落点：先中心；之后几轮再绕格子四周补点。

    菱形格子按外接框的 1/4、3/4 位置取点，四个点都落在格子内部；人形模型挡住
    中心时从边上点进去还能选中格子。
    """
    x, y, w, h = box[0], box[1], box[2], box[3]
    center = (x + w // 2, y + h // 2)
    if not wide:
        return [center]
    return [
        center,
        (x + w // 4, center[1]),
        (x + 3 * w // 4, center[1]),
        (center[0], y + h // 4),
        (center[0], y + 3 * h // 4),
    ]


def _already_tried(point, tried, radius=6):
    return any(abs(point[0] - px) <= radius and abs(point[1] - py) <= radius
               for px, py in tried)


@AgentServer.custom_recognition("common_combat_deploy_incomplete")
class CommonCombatDeployIncomplete(CustomRecognition):
    """顶部计数是否还没铺满：未满或 0/0 命中；满员或读不出未命中。

    扫描区用节点自己的标准 `roi`；不写时回落到 `count_roi`。计数为 0/0 或
    读不出时会先重拍 `settle_frames` 帧，等页面把计数渲染出来——刚进部署页
    时 PC 端会先显示 0/0 再变成 0/N。
    """

    def analyze(self, context, argv):
        try:
            return self._analyze(context, argv)
        except Exception as error:  # noqa: BLE001 - 识别失败按未命中处理
            utils.log(LOG, f"incomplete check failed, treated as miss: {error!r}")
            return CustomRecognition.AnalyzeResult(
                box=None, detail={"error": repr(error)}
            )

    def _analyze(self, context, argv):
        settings = _settings(argv.custom_recognition_param, COUNT_DEFAULTS)
        image = argv.image
        roi = utils.box_tuple(argv.roi)
        if (image is None or not image.size or not roi
                or (roi[2] >= image.shape[1] and roi[3] >= image.shape[0])):
            roi = tuple(int(v) for v in settings["count_roi"])

        current, total, _image = _settle_count(
            context,
            context.tasker.controller,
            image,
            roi,
            settings["settle_frames"],
            settings["settle_delay"],
        )
        detail = {"current": current, "total": total, "roi": list(roi)}
        if total == 0 and current == 0:
            # 0/0：队伍还没铺出来，交给动作点一格让游戏按上次编队铺队
            utils.debug(LOG, "deploy count is 0/0; let the action bootstrap")
            return CustomRecognition.AnalyzeResult(box=roi, detail=detail)
        if current is not None and total is not None and current < total:
            utils.debug(LOG, f"deploy screen shows {current}/{total}; not full")
            return CustomRecognition.AnalyzeResult(box=roi, detail=detail)

        utils.debug(LOG, f"deploy screen is full or unreadable ({current}/{total})")
        return CustomRecognition.AnalyzeResult(box=None, detail=detail)


@AgentServer.custom_action("common_combat_deploy_one")
class CommonCombatDeployOne(CustomAction):
    """在当前部署页补一个人形。

    读计数（0/0 时点一格的铺队兜底）-> 扫部署格并读按钮语义（撤回/替换 =
    有人，换格；部署 = 空格）-> 按名单顺序试未上阵人形，确认按钮仍为部署后
    按下，再复核顶部计数。只有计数确实上涨才返回 True；满员、读不出、没有
    空格、没有可放的人形或异常一律返回 False，让管线的 on_error 走到开始按钮。
    """

    def run(self, context, argv):
        try:
            return self._deploy_one(context, argv)
        except Exception as error:  # noqa: BLE001 - 失败交给 on_error 收尾
            utils.log(LOG, f"fill one slot failed: {error!r}")
            return False

    def _deploy_one(self, context, argv):
        settings = _settings(argv.custom_action_param, FILL_DEFAULTS)
        missing = [key for key in REQUIRED_TEXT_KEYS if not settings.get(key)]
        if missing:
            utils.log(LOG, f"missing required button text: {missing}")
            return False

        controller = context.tasker.controller
        count_roi = tuple(int(v) for v in settings["count_roi"])
        click_delay = float(settings["click_delay"])
        deploy_delay = float(settings["deploy_delay"])

        image = _screencap(controller)
        current, total, image = _settle_count(
            context,
            controller,
            image,
            count_roi,
            COUNT_DEFAULTS["settle_frames"],
            COUNT_DEFAULTS["settle_delay"],
        )

        if total is None or total == 0:
            # 一直是 0/0：点一下部署格，让游戏按上次的编队把人形放上场
            cells = _cell_boxes(image, settings) if image is not None else []
            if cells:
                controller.post_click(
                    *_probe_points(cells[0], wide=False)[0]).wait()
                time.sleep(0.8)
                image = _after(controller, image)
                if image is not None:
                    current, total = _read_count(context, image, count_roi)

        if total is None or total == 0:
            utils.debug(LOG, "deploy count not readable; leaving the squad as is")
            return False
        if current >= total:
            utils.debug(LOG, f"deploy screen is already full ({current}/{total})")
            return False
        utils.debug(LOG, f"deploy screen shows {current}/{total}")

        fixed_points = _portrait_centers(settings)
        occupied = []   # 已经确认有人的格子落点，本次调用内不再点
        passes = max(1, int(float(settings["max_passes"])))
        for attempt in range(passes):
            cards, roster_left = _roster_cards(image, settings)
            limit = (roster_left - int(settings["cell_margin"])
                     if roster_left is not None else None)
            cells = _cell_boxes(image, settings, limit)
            if not cells:
                utils.debug(LOG, "no deploy cell found on screen")
                return False

            signals = 0
            for box in cells:
                for point in _probe_points(box, wide=attempt > 0):
                    if _already_tried(point, occupied):
                        break
                    controller.post_click(*point).wait()
                    time.sleep(click_delay)

                    image = _screencap(controller)
                    if image is None:
                        continue
                    state, _box = _read_button(context, image, settings)
                    if state != "other":
                        signals += 1
                    if state in ("withdraw", "replace"):
                        # 这格已经站着人形了，记下来换下一格
                        utils.debug(LOG, f"cell at {point} is occupied")
                        occupied.append(point)
                        break
                    if state != "deploy":
                        # 没点中格子（点到地面/模型缝隙），换格子的其他落点
                        continue

                    # 空位选中了。此刻游戏沿用上一次选中的人形，按名单顺序
                    # 逐个试没上阵的人形，直到有一个真的部署上去：有预设
                    # 人形的关卡里，重复的人形放不上去——游戏不报错、按钮
                    # 照常显示「部署人形」，按完人数不涨，只能在原地换下一个。
                    candidates = ([p for p, deployed in cards if not deployed]
                                  if cards else
                                  [p for p, deployed
                                   in zip(fixed_points,
                                          _deployed_flags(image, settings))
                                   if not deployed])
                    if not candidates:
                        utils.log(LOG, "every visible doll is already deployed; "
                                       "the empty slots stay empty")
                        return False

                    for portrait in candidates:
                        controller.post_click(*portrait).wait()
                        time.sleep(click_delay)

                        image = _screencap(controller)
                        if image is None:
                            return False
                        state, button_box = _read_button(
                            context, image, settings)
                        if state != "other":
                            signals += 1
                        if state != "deploy":
                            # 选了头像反而不能部署（格子选择丢了之类）：
                            # 把格子重新点一遍再试这个人形
                            utils.debug(LOG, f"portrait at {portrait} did not "
                                             f"stick on the cell at {point}")
                            controller.post_click(*point).wait()
                            time.sleep(click_delay)
                            image = _after(controller, image)
                            continue

                        before = current
                        target = (button_box or tuple(
                            int(v) for v in settings["button_target"]))
                        controller.post_click(*target).wait()
                        time.sleep(deploy_delay)
                        image = _screencap(controller)
                        if image is not None:
                            new_current, new_total = _read_count(
                                context, image, count_roi)
                            if new_total is not None:
                                total = new_total
                            if new_current is not None:
                                current = new_current
                        if current > before:
                            utils.debug(LOG, f"deployed into {point}: "
                                             f"{current}/{total}")
                            return True

                        # 按了没反应：这个未上阵人形放不上去，换名单上的下一个
                        utils.debug(LOG, f"portrait at {portrait} did not deploy "
                                         f"at {point} ({current}/{total}); "
                                         f"trying another doll")
                        state, _box = _read_button(context, image, settings)
                        if state != "deploy":
                            controller.post_click(*point).wait()
                            time.sleep(click_delay)
                            image = _after(controller, image)
                    break   # 这一格试完了，换下一格

            if signals == 0:
                # 一格都没读出按钮文案：要么真没位置可点，要么按钮文案不在这套
                # 关键词里（英文端没校准）。再点也没用，收手。
                utils.debug(LOG, "button text never recognized; giving up")
                return False

        utils.log(LOG, "could not add another doll; falling back to the usual "
                       "shorthanded handling")
        return False
