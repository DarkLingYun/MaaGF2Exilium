"""通用战斗部署界面 —— 未上阵人形逐个补进空部署位。

## 为什么需要自定义节点

挑战模式的部署界面偶尔没有右上角「使用整备室配置」下拉（见
`docs/通用战斗缺员开始.md`），队伍只能一个一个补上。补员的每一步都得
"选一个人形、看按钮、再决定点不点"，管线没有否定识别、也存不住中间状态，
只能落在 agent 里。

## 人形怎么选：只挑头像上没有橙色勾的

右侧名单里，已经上阵的人形头像右上角有一个橙色勾选框（橙底白勾），
没上阵的没有。这个勾和底部「部署人形 x/y」的计数严格对得上（实测 0/5 → 0 个勾，
3/5 → 前 3 个头像有勾，5/5 → 前 5 个），所以它就是"这个人形已经上场了"的信号。

**不能只靠右下角按钮判断**：游戏会一直保留上一次选中的人形，点了已上阵的人形
再点空位，按钮同样显示「部署人形」，按下去是把那个人形挪到另一个格子上，
人数不涨。所以每次都从头像列表里挑第一个没有勾的，点头像选人，再读按钮。

## 名单顺序先排一次

手动撤回人形后，右侧名单会停在撤回前的顺序，勾选框不再集中在最前面，只按
"第几个没勾"去挑仍然挑得到人，但挑到的不是当前最强的未上阵人形。所以补员
开始前先点右下角排序按钮、再选一次「作战效能」。认不出按钮上的排序文案就
直接跳过，不去点菜单——菜单展开后认不出选项会一直挡着。

## 名单的位置怎么找

名单不是固定网格：PC 端三列四行、列距 93 行距 112；模拟器字号更大，列距 116、
行距 140，第一行的起始高度还随模式顶部的标签栏变。所以每轮重新在画面里找
头像卡：每张卡底部都有一条橙色细条（PC 宽 84、模拟器宽 100 左右，高 3~4 像素），
它就是卡片的锚点；卡片被选中时会整圈描橙，细条并进这圈橙框、不再单独出现，
所以这种宽高都接近卡片的整框也当成一张卡。已上阵的卡右上角有一个橙色勾选
框，勾的中心落在卡片范围内就算已上阵。找不到任何一条细条/整框时才退回 PC
的固定网格。

## 部署一格的两步：先选空位，再选人形

右下角按钮跟着"当前选中的东西"变：
- 选中一个空部署格 -> 「部署人形」；
- 选中一个有人的部署格 -> 「撤回人形」/「替换」（人形已经站在这一格里）；
- 只选中了头像、没选格子 -> 提示「请点击地格或拖拽以部署单位」/「Click tile or drag to deploy」，按了不涨人数。

所以每补一格都是：点一个部署格（读出「部署人形」说明这格是空的）-> 点一个
没上阵的头像（格子选择保留）-> 按按钮。只点格子会沿用上一次选中的人形，
选中的人形可能已经上阵，按下去是把已上阵的人形挪到另一个格子；只点头像不点
格子则只会显示「编入队伍」。两个都做才算真正补一个人。

## 有预设人形的关卡：放不上去就换下一个

有些关卡会预置人形，而一队里不能上重复的人形。这时名单上明明还没打勾的人形
也可能放不上去：按钮照常显示「部署人形」，按下去人数不涨、也不报错（实测
英文端模拟习练 IV 的 Klukai）。所以按完要读顶部正中的已部署人数：没涨就原地
换名单上的下一个未上阵人形，一直试到有一个成功为止，不能只试第一个。空位的
选中状态在换人形时通常保留，不需要重新点格子。

## 空位怎么找

部署格是地面上的蓝色菱形，描边是一条高饱和的青色亮线。挑出 `B-R` 差值和
亮度都够的像素做连通域，一个格的描边就是一整块一百来像素见方的连通块；空位
本来就没有人形站着，描边不会被自己挡碎。被挡住/碎了就靠按钮文案兜底：
点下去认成「撤回人形」就说明这格已经有人。

## 为什么点完还要 OCR

「部署人形」「撤回人形」「编入队伍」按钮样式都一样，只有文案不同，只能读。
"""

import re
import time

import numpy as np

import common.pi_common as utils
from maa.agent.agent_server import AgentServer
from maa.custom_action import CustomAction

LOG = "AutoDeploy"

# 版面参数和按钮文案的默认值。资源层用同一个 `custom_action_param` 覆盖
# （英文端按钮文案不同），覆盖是整对象替换，所以这里必须给全默认值兜底。
DEFAULTS = {
    # 比管线里那个 80x35 的框宽一圈：框贴着「部署人形」标题和右侧「作战效能」时，
    # 小截图里的「4/5」经常整个识别不出来（PC 实测），留出上下文才稳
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
    # 右下角排序菜单：按钮上的当前排序文案、展开后的选项区域。
    # 选项区停在文案上方：模拟器选项在 y 452-569，文案在 594，别把文案认成选项
    "sort_label_roi": [900, 570, 380, 90],
    "sort_menu_roi": [880, 420, 400, 165],
    "sort_keyword": "作战效能",
    "sort_labels": ["作战效能", "等级", "稀有度"],
    "sort_delay": 0.7,
    "deploy_keywords": ["部署人形"],
    "withdraw_keywords": ["撤回人形"],
    "replace_keywords": ["替换"],
    "hint_keywords": ["请点击地格"],
    "click_delay": 0.5,
    # 按下部署后要等结算动画把顶部计数刷新出来，模拟器实测 1 秒偶尔还看不到
    "deploy_delay": 1.5,
    "max_rounds": 8,
}


def _settings(raw):
    settings = {key: (list(value) if isinstance(value, list) else value)
                for key, value in DEFAULTS.items()}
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


def _resort_by_power(context, controller, settings, image):
    """点开右下角排序菜单、再选一次「作战效能」，把手动撤回后错位的名单排回去。

    只在能认出按钮上的排序文案时才动：英文端文案没校准，万一把菜单点开却
    认不出选项，菜单会一直挡着后面的点击。认不出就直接跳过。
    返回排序后的新截图（拿不到就沿用旧的）。
    """
    delay = float(settings["sort_delay"])
    labels = utils.ocr_words(context, image, tuple(settings["sort_label_roi"]))
    button = next((_center(box) for text, box in labels
                   if box and any(key in (text or "")
                                  for key in settings["sort_labels"])), None)
    if button is None:
        utils.debug(LOG, "sort label not recognized; skipping the re-sort")
        return image

    controller.post_click(*button).wait()
    time.sleep(delay)
    menu = _screencap(controller)
    if menu is None:
        return image
    for text, box in utils.ocr_words(context, menu, tuple(settings["sort_menu_roi"])):
        if settings["sort_keyword"] in (text or ""):
            controller.post_click(*_center(box)).wait()
            time.sleep(delay)
            utils.debug(LOG, "re-sorted the roster by combat power")
            return _after(controller, menu)
    # 选项没认出来：再点一次按钮，别把菜单留在屏幕上挡住后面的点击
    controller.post_click(*button).wait()
    time.sleep(delay)
    return _after(controller, menu)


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


@AgentServer.custom_action("common_combat_manual_deploy")
class CommonCombatManualDeploy(CustomAction):
    """部署位没铺满时，逐个补空位：选空格 -> 选未上阵人形 -> 按「部署人形」。

    无论补没补上都返回成功：补不满时交给后面的「点击作战开始」走原有缺员提示
    / 无法补员分支，这里不拦流程。
    """

    def run(self, context, argv):
        try:
            return self._fill(context, argv)
        except Exception as error:  # noqa: BLE001 - 兜底，别让补员把整个任务打断
            utils.log(LOG, f"deploy fill failed: {error!r}")
            return True

    def _fill(self, context, argv):
        settings = _settings(argv.custom_action_param)
        controller = context.tasker.controller
        count_roi = tuple(settings["count_roi"])
        click_delay = float(settings["click_delay"])
        deploy_delay = float(settings["deploy_delay"])

        image = _screencap(controller)
        current, total = (_read_count(context, image, count_roi)
                          if image is not None else (None, None))
        # 刚切进部署界面时计数可能还没渲染出来，给几帧机会。PC 端首次进入
        # 还会先显示 0/0，等它变成 0/N 再判
        for _ in range(3):
            if (total is not None and total > 0) or image is None:
                break
            time.sleep(0.4)
            image = _screencap(controller)
            if image is not None:
                current, total = _read_count(context, image, count_roi)

        if total is None or total == 0:
            # 一直是 0/0：队伍还没铺出来。点一下部署格，让游戏按上次的编队
            # 把人形放上场，再读一次
            cells = _cell_boxes(image, settings) if image is not None else []
            if cells:
                controller.post_click(*_probe_points(cells[0], wide=False)[0]).wait()
                time.sleep(0.8)
                image = _screencap(controller)
                if image is not None:
                    current, total = _read_count(context, image, count_roi)

        if total is None or total == 0:
            utils.debug(LOG, "deploy count not readable; leaving the squad as is")
            return True
        utils.debug(LOG, f"deploy screen shows {current}/{total}")
        if current >= total:
            return True

        # 手动撤回过人形时名单顺序可能停在撤回前的位置，先按作战效能重排一次
        image = _resort_by_power(context, controller, settings, image)

        fixed_points = _portrait_centers(settings)
        occupied = []   # 已经确认有人的格子落点，后面不再点
        stall = 0
        rounds = 0
        done = False
        while (current < total
               and rounds < int(settings["max_rounds"])
               and stall < 2
               and not done):
            rounds += 1
            cards, roster_left = _roster_cards(image, settings)
            limit = (roster_left - int(settings["cell_margin"])
                     if roster_left is not None else None)
            cells = _cell_boxes(image, settings, limit)
            if not cells:
                utils.debug(LOG, "no deploy cell found on screen")
                break

            progressed = False
            signals = 0
            for box in cells:
                if current >= total or done:
                    break

                for point in _probe_points(box, wide=rounds > 1):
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

                    # 空位选中了，但此刻游戏沿用的是上一次选中的人形，
                    # 那个人形可能已经上阵。按名单顺序逐个试没上阵的人形，
                    # 直到有一个真的部署上去：有预设人形的关卡里，重复的人形
                    # 放不上去——游戏不报错、按钮照常显示「部署人形」，按完
                    # 人数不涨，只能在原地换名单上的下一个。
                    if cards:
                        candidates = [p for p, deployed in cards if not deployed]
                    else:
                        flags = _deployed_flags(image, settings)
                        candidates = [p for p, deployed in zip(fixed_points, flags)
                                      if not deployed]
                    if not candidates:
                        # 这一页的人形全都上阵了，空位补不上
                        utils.log(LOG, "every visible doll is already deployed; "
                                       "the empty slots stay empty")
                        done = True
                        break

                    for portrait in candidates:
                        controller.post_click(*portrait).wait()
                        time.sleep(click_delay)

                        image = _screencap(controller)
                        if image is None:
                            break
                        state, button_box = _read_button(context, image, settings)
                        if state != "other":
                            signals += 1
                        if state != "deploy":
                            # 选了头像反而不能部署了（格子选择丢了之类）：
                            # 把格子重新点一遍再试这个人形
                            utils.debug(LOG, f"portrait at {portrait} did not "
                                             f"stick on the cell at {point}")
                            controller.post_click(*point).wait()
                            time.sleep(click_delay)
                            image = _after(controller, image)
                            continue

                        before = current
                        target = (button_box
                                  or tuple(int(v) for v in settings["button_target"]))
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
                            progressed = True
                            utils.debug(LOG, f"deployed {portrait} into {point}: "
                                             f"{current}/{total}")
                            break

                        # 按了没反应：这个未上阵人形放不上去（比如和预设人形
                        # 重复），换名单上的下一个
                        utils.debug(LOG, f"{portrait} did not deploy at {point} "
                                         f"({current}/{total}); trying another doll")
                        # 有些关卡按完会清掉格子选择，确认一下再点下一个人形
                        state, _box = _read_button(context, image, settings)
                        if state != "deploy":
                            controller.post_click(*point).wait()
                            time.sleep(click_delay)
                            image = _after(controller, image)
                    break
                if progressed:
                    break

            if progressed:
                stall = 0
                continue
            if done:
                break
            if signals == 0:
                # 一格都没读出按钮文案：要么真没位置可点，要么按钮文案不在这套
                # 关键词里（英文端没校准）。再点也没用，收手。
                utils.debug(LOG, "button text never recognized; giving up")
                break
            stall += 1

        if current >= total:
            utils.log(LOG, f"deploy slots filled up ({current}/{total})")
        else:
            utils.log(LOG, f"could not fill every deploy slot ({current}/{total}); "
                           f"falling back to the usual shorthanded handling")
        return True
