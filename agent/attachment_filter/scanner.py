"""MaaFramework scanner for "進階整理倉庫" weapon attachment filtering.

Registers four custom endpoints:
- `advanced_attachment_reset` (action): resets per-run scan state.
- `advanced_attachment_scan_batch` (action): scans visible gold unlocked attachments,
  clicks each to inspect right-side stats + white/orange calibration bars, evaluates
  the JSON rule policy, keeps matching items selected (unless `dry_run`), deselects
  kept items, and scrolls down until reaching the end of the list.
- `advanced_attachment_has_batch` (recognition): hit when `batch_selected > 0` and
  not `dry_run` so the pipeline proceeds to click Disassemble + Confirm.
- `advanced_attachment_continue` (recognition): hit when scanning has not finished.

All coordinates default to the calibrated 1280x720 disassembly screen layout and can
be overridden via node `custom_action_param`.
"""

from __future__ import annotations

import time
from typing import Any

import numpy as np

import common.pi_common as utils
from attachment_filter.rule_engine import (
    AttachmentInfo,
    Policy,
    _normalize_locale,
    _pad_display,
    build_policy,
    evaluate_attachment,
    format_rule_name,
    merge_ocr_words_to_lines,
    parse_ocr_lines,
)
from maa.agent.agent_server import AgentServer
from maa.custom_action import CustomAction
from maa.custom_recognition import CustomRecognition

LOG = "配件筛选"

_UI_TEXTS: dict[str, dict[str, str]] = {
    "zh_cn": {
        "prefix": "配件筛选",
        "mode_dry": "试跑(保留勾选)",
        "mode_real": "正式拆解",
        "yes": "是",
        "no": "否",
        "override_suffix": "(自定义JSON覆盖)",
        "startup": "启动 | 模式: {mode} | 跳过已精调: {skip} | 保护规则: {keep} | 拆解规则: {dismantle}",
        "load_error": "规则加载失败，终止扫描: {err}",
        "scan_error": "扫描异常，已安全停止: {err}",
        "no_rules": "未启用任何拆解规则，跳过精密配件扫描",
        "tag_dry": "[试跑 {sel:>3d}/{cap:<3d}]",
        "tag_del": "[拆解 {sel:>3d}/{cap:<3d}]",
        "tag_keep": "[保留]        ",
        "tag_prot": "[保护]        ",
        "tag_skip": "[跳过]        ",
        "tag_err": "[异常]        ",
        "reason_cal": "已精调",
        "reason_parse_err": "解析异常",
        "task_stopped": "检测到任务中止，立即停止扫描",
        "warn_sel_fail": "[警告] #{idx} {pos} 勾选确认失败，已跳过",
        "finish_default": "扫描结束",
        "finish_no_gold": "无更多金色配件",
        "finish_cap": "已选满 {sel}/{cap}",
        "finish_batch": "达到单批上限 {sel}/{cap}，准备拆解",
        "finish_max_scrolls": "达到最大滑动次数 {n}",
        "finish_bottom": "已扫描到底部",
        "summary_dry": "试跑完成（{reason}）| 共检视 {inspected} 件 | 已勾选 {sel}/{cap} 件 | 保留 {kept} 件",
        "summary_real": "扫描完成（{reason}）| 共检视 {inspected} 件 | 命中 {matched} 件 | 保留 {kept} 件",
        "hit_stats": "命中统计: {stats}",
        "hit_sep": "，",
        "pause_start": "试跑暂停 {sec} 秒供核对勾选结果（可点击停止接手拆解，倒计时结束后自动退出）",
        "pause_stop": "检测到任务停止，结束试跑暂停",
        "pause_30": "试跑暂停中，剩余 30 秒...",
        "pause_end": "试跑暂停结束，准备退出拆解界面",
        "resume_batch": "续扫第 {batch} 批：快进跳过前 {skip} 行已检查配件（从第 {start} 行续扫）",
    },
    "zh_tw": {
        "prefix": "配件篩選",
        "mode_dry": "試跑(保留勾選)",
        "mode_real": "正式拆解",
        "yes": "是",
        "no": "否",
        "override_suffix": "(自訂JSON覆蓋)",
        "startup": "啟動 | 模式: {mode} | 跳過已精調: {skip} | 保護規則: {keep} | 拆解規則: {dismantle}",
        "load_error": "規則載入失敗，終止掃描: {err}",
        "scan_error": "掃描異常，已安全停止: {err}",
        "no_rules": "未啟用任何拆解規則，跳過精密配件掃描",
        "tag_dry": "[試跑 {sel:>3d}/{cap:<3d}]",
        "tag_del": "[拆解 {sel:>3d}/{cap:<3d}]",
        "tag_keep": "[保留]        ",
        "tag_prot": "[保護]        ",
        "tag_skip": "[跳過]        ",
        "tag_err": "[異常]        ",
        "reason_cal": "已精調",
        "reason_parse_err": "解析異常",
        "task_stopped": "偵測到任務中止，立即停止掃描",
        "warn_sel_fail": "[警告] #{idx} {pos} 勾選確認失敗，已跳過",
        "finish_default": "掃描結束",
        "finish_no_gold": "無更多金色配件",
        "finish_cap": "已選滿 {sel}/{cap}",
        "finish_batch": "達到單批上限 {sel}/{cap}，準備拆解",
        "finish_max_scrolls": "達到最大滑動次數 {n}",
        "finish_bottom": "已掃描到底部",
        "summary_dry": "試跑完成（{reason}）| 共檢視 {inspected} 件 | 已勾選 {sel}/{cap} 件 | 保留 {kept} 件",
        "summary_real": "掃描完成（{reason}）| 共檢視 {inspected} 件 | 命中 {matched} 件 | 保留 {kept} 件",
        "hit_stats": "命中統計: {stats}",
        "hit_sep": "，",
        "pause_start": "試跑暫停 {sec} 秒供核對勾選結果（可點擊停止接手拆解，倒數結束後自動退出）",
        "pause_stop": "偵測到任務停止，結束試跑暫停",
        "pause_30": "試跑暫停中，剩餘 30 秒...",
        "pause_end": "試跑暫停結束，準備退出拆解介面",
        "resume_batch": "續掃第 {batch} 批：快進跳過前 {skip} 行已檢查配件（從第 {start} 行續掃）",
    },
    "en_us": {
        "prefix": "AttachmentFilter",
        "mode_dry": "DryRun(keep selected)",
        "mode_real": "Disassemble",
        "yes": "Yes",
        "no": "No",
        "override_suffix": "(custom JSON override)",
        "startup": "Start | Mode: {mode} | Skip calibrated: {skip} | Keep rules: {keep} | Dismantle rules: {dismantle}",
        "load_error": "Failed to load rules, aborting scan: {err}",
        "scan_error": "Scan error, stopped safely: {err}",
        "no_rules": "No dismantle rules enabled; skipping precision scan",
        "tag_dry": "[DRY {sel:>3d}/{cap:<3d}]",
        "tag_del": "[DEL {sel:>3d}/{cap:<3d}]",
        "tag_keep": "[KEEP]       ",
        "tag_prot": "[PROT]       ",
        "tag_skip": "[SKIP]       ",
        "tag_err": "[ERR]        ",
        "reason_cal": "Calibrated",
        "reason_parse_err": "ParseErr",
        "task_stopped": "Task stop requested; stopping scan immediately",
        "warn_sel_fail": "[WARN] #{idx} {pos} selection confirm failed, skipped",
        "finish_default": "scan finished",
        "finish_no_gold": "no more gold attachments",
        "finish_cap": "selected {sel}/{cap}",
        "finish_batch": "batch limit {sel}/{cap} reached",
        "finish_max_scrolls": "max scrolls {n} reached",
        "finish_bottom": "reached bottom",
        "summary_dry": "Dry run done ({reason}) | Inspected {inspected} | Selected {sel}/{cap} | Kept {kept}",
        "summary_real": "Scan done ({reason}) | Inspected {inspected} | Matched {matched} | Kept {kept}",
        "hit_stats": "Rule hits: {stats}",
        "hit_sep": ", ",
        "pause_start": "Dry run paused {sec}s for review (click Stop to disassemble manually, exits automatically afterwards)",
        "pause_stop": "Stop detected, ending dry run pause",
        "pause_30": "Dry run pause: 30s remaining...",
        "pause_end": "Dry run pause finished, exiting disassembly screen",
        "resume_batch": "Resuming batch #{batch}: fast-forwarding {skip} already-checked rows (resuming at row {start})",
    },
}

DEFAULT_LAYOUT: dict[str, Any] = {
    "grid_origin": [143, 164],
    "card_size": [88, 92],
    "grid_step": [106, 106],
    "grid_cols": 6,
    "grid_y_min": 152,
    "grid_y_max": 482,
    "grid_roi": [135, 160, 640, 320],
    "detail_roi": [810, 290, 415, 200],
    "detail_bar_roi": [800, 290, 430, 210],
    "detail_bar_x_start": 822,
    "detail_bar_x_tick": 947,
    "detail_lock_roi": [1170, 130, 40, 38],
    "lock_orange_min": 40,
    "gold_bar_min": 150,
    "selected_orange_min": 120,
    "click_delay": 0.9,
    "deselect_delay": 0.35,
    "scroll_begin": [452, 460],
    "scroll_end": [452, 240],
    "scroll_duration": 950,
    "scroll_anchor_y": 164,
    "scroll_deadzone_px": 30,
    "scroll_deadzone_max": 60,
    "scroll_steps": 16,
    "scroll_step_delay": 0.02,
    "scroll_release_hold": 0.28,
    "scroll_hold_ticks": 4,
    "strip_end_mae": 4.0,
    "strip_expected_weight": 0.05,
    "scroll_wait": 0.25,
    "scroll_settle_timeout": 2.5,
    "scroll_settle_poll": 0.2,
    "scroll_settle_threshold": 0.992,
    "max_scrolls": 160,
    "same_threshold": 0.92,
    "batch_size": 300,
    "dry_run_batch_size": 100,
    "dry_run_pause_sec": 60,
    "detail_wait_timeout": 2.0,
    "detail_poll_interval": 0.25,
}

_STATE: dict[str, Any] = {
    "batch_selected": 0,
    "batch_number": 1,
    "resume_skip_rows": 0,
    "done_scanning": False,
    "scrolls": 0,
    "cur_first_row_id": None,
    "max_scanned_row_id": -1,
    "deadzone_px": float(DEFAULT_LAYOUT["scroll_deadzone_px"]),
    "seen_any_gold": False,
    "empty_gold_pages": 0,
    "inspected_total": 0,
    "matched_total": 0,
    "dismantled_total": 0,
    "rule_hits": {},
    "locale": "zh_cn",
    "dry_run": True,
}


def _reset_state() -> None:
    _STATE.update(
        batch_selected=0,
        batch_number=1,
        resume_skip_rows=0,
        done_scanning=False,
        scrolls=0,
        cur_first_row_id=None,
        max_scanned_row_id=-1,
        deadzone_px=float(DEFAULT_LAYOUT["scroll_deadzone_px"]),
        seen_any_gold=False,
        empty_gold_pages=0,
        inspected_total=0,
        matched_total=0,
        dismantled_total=0,
        rule_hits={},
        locale="zh_cn",
        dry_run=True,
    )


def _compute_next_resume_skip_rows(
    prev_skip_rows: int,
    retained_since_start: int,
    cols: int,
    overlap_rows: int = 1,
) -> int:
    """Compute how many leading rows to fast-forward on the next batch.

    All cards in rows `< prev_skip_rows` plus all non-dismantled gold cards
    inspected during the current batch remain at the front of the grid after
    the game dismantles the current batch and resets the scroll to row 0.
    Subtract `overlap_rows` as a safety margin to avoid skipping any card.
    """
    if cols <= 0:
        return 0
    total_retained = max(0, prev_skip_rows) * cols + max(0, retained_since_start)
    return max(0, (total_retained // cols) - max(0, overlap_rows))


def _settings(raw: Any) -> dict[str, Any]:
    out = dict(DEFAULT_LAYOUT)
    for k, v in utils.load_param(raw).items():
        if v is not None:
            out[k] = v
    return out


def _screencap(controller):
    img = controller.post_screencap().wait().get()
    if img is None or img.size == 0:
        return None
    return img


def _card_center(rect: tuple[int, int, int, int]) -> tuple[int, int]:
    return (rect[0] + rect[2] // 2, rect[1] + rect[3] // 2)


def _orange_lock_mask(patch: np.ndarray) -> np.ndarray:
    p = patch.astype(np.int16)
    return (p[:, :, 2] > 220) & (p[:, :, 1] > 80) & (p[:, :, 1] < 145) & (p[:, :, 0] < 45)


def _is_gold_card(image: np.ndarray, rect: tuple[int, int, int, int], cfg: dict[str, Any]) -> bool:
    x, y, w, h = rect
    # Bottom rarity bar sits in the last ~8 px of the card
    y1 = max(0, y + h - 8)
    y2 = min(image.shape[0], y + h + 2)
    x1 = max(0, x)
    x2 = min(image.shape[1], x + w)
    if y2 <= y1 or x2 <= x1:
        return False
    p = image[y1:y2, x1:x2].astype(np.int16)
    gold = (p[:, :, 2] > 200) & (p[:, :, 1] > 130) & (p[:, :, 1] < 210) & (p[:, :, 0] < 80)
    return int(gold.sum()) >= int(cfg["gold_bar_min"])


def _is_locked_card(image: np.ndarray, rect: tuple[int, int, int, int], cfg: dict[str, Any]) -> bool:
    x, y, _w, _h = rect
    # Upper-left (no set badge) and just below set badge
    thresh = int(cfg["lock_orange_min"])
    for dy in (5, 27):
        y1, y2 = max(0, y + dy), min(image.shape[0], y + dy + 22)
        x1, x2 = max(0, x + 2), min(image.shape[1], x + 22)
        if y2 > y1 and x2 > x1:
            if int(_orange_lock_mask(image[y1:y2, x1:x2]).sum()) >= thresh:
                return True
    return False


def _is_right_panel_locked(image: np.ndarray, cfg: dict[str, Any]) -> bool:
    x, y, w, h = (int(v) for v in cfg["detail_lock_roi"])
    patch = image[max(0, y):min(image.shape[0], y + h), max(0, x):min(image.shape[1], x + w)]
    if patch.size == 0:
        return False
    p = patch.astype(np.int16)
    orange = (p[:, :, 2] > 200) & (p[:, :, 1] > 80) & (p[:, :, 1] < 150) & (p[:, :, 0] < 60)
    return int(orange.sum()) >= 40


def _is_selected_card(image: np.ndarray, rect: tuple[int, int, int, int], cfg: dict[str, Any]) -> bool:
    x, y, w, _h = rect
    # Orange checkbox appears at top-right corner of a selected card
    x1, x2 = max(0, x + w - 26), min(image.shape[1], x + w)
    y1, y2 = max(0, y), min(image.shape[0], y + 26)
    patch = image[y1:y2, x1:x2]
    if patch.size == 0:
        return False
    return int(_orange_lock_mask(patch).sum()) >= int(cfg["selected_orange_min"])


def _detect_visible_gold_rows(image: np.ndarray, cfg: dict[str, Any]) -> list[int]:
    """Detect y_top coordinates of fully visible, unclipped gold attachment rows."""
    ox, _oy = (int(v) for v in cfg["grid_origin"])
    cw, ch = (int(v) for v in cfg["card_size"])
    sx, _sy = (int(v) for v in cfg["grid_step"])
    cols = int(cfg["grid_cols"])
    y_min = max(0, int(cfg["grid_y_min"]))
    y_max = min(image.shape[0], int(cfg["grid_y_max"]))
    x_min = max(0, ox)
    x_max = min(image.shape[1], ox + (cols - 1) * sx + cw)
    if y_max <= y_min or x_max <= x_min:
        return []

    patch = image[y_min:y_max, x_min:x_max].astype(np.int16)
    gold = (patch[:, :, 2] > 200) & (patch[:, :, 1] > 130) & (patch[:, :, 1] < 210) & (patch[:, :, 0] < 80)
    ys = np.where(gold.sum(axis=1) >= 60)[0] + y_min

    bands: list[list[int]] = []
    for y in ys:
        yi = int(y)
        if not bands or yi > bands[-1][1] + 4:
            bands.append([yi, yi])
        else:
            bands[-1][1] = yi

    y_tops: list[int] = []
    for ya, yb in bands:
        if (yb - ya + 1) < 3:
            continue
        y_bottom = yb + 1
        y_top = y_bottom - ch
        if y_top >= y_min and y_bottom <= y_max:
            y_tops.append(y_top)
    return y_tops


def _grid_signature(image: np.ndarray, cfg: dict[str, Any]) -> np.ndarray:
    x, y, w, h = (int(v) for v in cfg["grid_roi"])
    patch = image[max(0, y):min(image.shape[0], y + h), max(0, x):min(image.shape[1], x + w)]
    return patch[::4, ::4].mean(axis=2)


def _grid_similarity(before: np.ndarray | None, after: np.ndarray) -> float:
    if before is None or before.shape != after.shape or after.size == 0:
        return 0.0
    mad = float(np.abs(after - before).mean())
    scale = max(float(np.abs(after - after.mean()).mean()), 8.0)
    return 1.0 - min(1.0, mad / scale)


def _is_stopping(context) -> bool:
    tasker = getattr(context, "tasker", None)
    return bool(getattr(tasker, "stopping", False))


def _sleep_interruptible(context, seconds: float, slice_sec: float = 0.1) -> bool:
    """Sleep in short slices, returning False immediately if task stop is requested."""
    remaining = max(0.0, float(seconds))
    while remaining > 0:
        if _is_stopping(context):
            return False
        step = min(slice_sec, remaining)
        time.sleep(step)
        remaining -= step
    return not _is_stopping(context)


def _scroll_grid(controller, cfg: dict[str, Any], drag_dy: int | None = None, context=None) -> None:
    """Perform a zero-inertia vertical drag with stationary hold ticks before release."""
    if _is_stopping(context):
        return
    bx, by = (int(v) for v in cfg["scroll_begin"])
    ex, ey = (int(v) for v in cfg["scroll_end"])
    if drag_dy is not None:
        ey = max(int(cfg["grid_y_min"]), by - int(drag_dy))
        ex = bx

    if not hasattr(controller, "post_touch_down"):
        controller.post_swipe(bx, by, ex, ey, int(cfg["scroll_duration"])).wait()
        return

    steps = max(1, int(cfg.get("scroll_steps", 16)))
    step_delay = max(0.0, float(cfg.get("scroll_step_delay", 0.02)))
    release_hold = max(0.0, float(cfg.get("scroll_release_hold", 0.28)))
    hold_ticks = max(1, int(cfg.get("scroll_hold_ticks", 4)))
    hold_delay = release_hold / hold_ticks if hold_ticks > 0 else 0.0

    controller.post_touch_down(bx, by).wait()
    try:
        for i in range(1, steps + 1):
            if _is_stopping(context):
                return
            t = i / steps
            cx = int(round(bx + (ex - bx) * t))
            cy = int(round(by + (ey - by) * t))
            controller.post_touch_move(cx, cy).wait()
            if step_delay > 0 and not _sleep_interruptible(context, step_delay):
                return
        for _ in range(hold_ticks):
            if _is_stopping(context):
                return
            if hold_delay > 0 and not _sleep_interruptible(context, hold_delay):
                return
            controller.post_touch_move(ex, ey).wait()
    finally:
        controller.post_touch_up().wait()


def _strip_mae(before_img: np.ndarray, after_img: np.ndarray, dy: int, cfg: dict[str, Any]) -> float:
    """Compute stride-2 full-RGB MAE over the grid interior for a downward shift of `dy` px."""
    if dy < 0:
        return 999.0
    ox, _oy = (int(v) for v in cfg["grid_origin"])
    cw, _ch = (int(v) for v in cfg["card_size"])
    sx, _sy = (int(v) for v in cfg["grid_step"])
    cols = int(cfg["grid_cols"])
    y_min = max(0, int(cfg["grid_y_min"]))
    y_max = min(before_img.shape[0], after_img.shape[0], int(cfg["grid_y_max"]))
    x_min = max(0, ox)
    x_max = min(before_img.shape[1], after_img.shape[1], ox + (cols - 1) * sx + cw)
    overlap_h = (y_max - y_min) - dy
    if overlap_h < 40 or x_max <= x_min:
        return 999.0
    a = before_img[y_min + dy : y_max : 2, x_min : x_max : 2].astype(np.float32)
    b = after_img[y_min : y_max - dy : 2, x_min : x_max : 2].astype(np.float32)
    if a.shape != b.shape or a.size == 0:
        return 999.0
    return float(np.abs(a - b).mean())


def _estimate_row_advance(
    before_img: np.ndarray,
    after_img: np.ndarray,
    prev_ys: list[int],
    next_ys: list[int],
    expected_dy: float,
    cfg: dict[str, Any],
) -> tuple[int, int, float, float]:
    """Estimate integer row advance `(row_adv, measured_dy, best_mae, mae_zero)` across a scroll."""
    mae_zero = _strip_mae(before_img, after_img, 0, cfg)
    pitch = int(cfg["grid_step"][1])
    weight = float(cfg.get("strip_expected_weight", 0.05))
    if not prev_ys or not next_ys:
        row_adv = max(1, int(round(expected_dy / pitch)))
        return row_adv, int(round(expected_dy)), 999.0, mae_zero

    base_delta = int(prev_ys[0]) - int(next_ys[0])
    best: tuple[float, int, int, float] | None = None
    for k in range(0, 8):
        dy_k = base_delta + k * pitch
        if dy_k < -4 or dy_k > 265:
            continue
        shifts = [max(0, dy_k + j) for j in (-2, -1, 0, 1, 2) if dy_k + j >= 0]
        if not shifts:
            continue
        best_mae_k = min(_strip_mae(before_img, after_img, s, cfg) for s in shifts)
        score_k = best_mae_k + weight * abs(dy_k - expected_dy)
        if best is None or score_k < best[0]:
            best = (score_k, k, dy_k, best_mae_k)

    if best is None or best[3] > 28.0:
        k_fb = max(1, int(round((expected_dy - base_delta) / pitch)))
        dy_fb = base_delta + k_fb * pitch
        best_mae_val = best[3] if best is not None else 999.0
        return k_fb, dy_fb, best_mae_val, mae_zero
    return best[1], best[2], best[3], mae_zero


def _measure_stat_bars(
    image: np.ndarray,
    cfg: dict[str, Any],
) -> list[dict[str, Any]]:
    """Detect white/orange stat bars in the right detail panel.

    Returns rows ordered top-to-bottom:
        [{"y_mid": int, "base_ratio": float, "has_orange": bool}, ...]
    """
    rx, ry, rw, rh = (int(v) for v in cfg["detail_bar_roi"])
    x_start = int(cfg["detail_bar_x_start"])
    x_tick = int(cfg["detail_bar_x_tick"])
    base_width = max(1, x_tick - x_start)

    x1, x2 = max(0, rx), min(image.shape[1], rx + rw)
    y1, y2 = max(0, ry), min(image.shape[0], ry + rh)
    patch = image[y1:y2, x1:x2].astype(np.int16)
    if patch.size == 0:
        return []

    b, g, r = patch[:, :, 0], patch[:, :, 1], patch[:, :, 2]
    white = (r > 200) & (g > 200) & (b > 200)
    orange = (r > 200) & (g > 70) & (g < 150) & (b < 60)
    row_hits = (white.sum(axis=1) + orange.sum(axis=1)) > 40
    ys = np.where(row_hits)[0]

    bands: list[tuple[int, int]] = []
    for y in ys:
        yi = int(y)
        if not bands or yi > bands[-1][1] + 6:
            bands.append((yi, yi))
        else:
            bands[-1] = (bands[-1][0], yi)

    rows: list[dict[str, Any]] = []
    for ya, yb in bands:
        ymid = (ya + yb) // 2
        wxs = np.where(white[ymid, :])[0] + x1
        oxs = np.where(orange[ymid, :])[0] + x1
        has_orange = len(oxs) >= 4
        if has_orange:
            white_end = int(oxs[0])
        elif len(wxs) > 0:
            white_end = int(wxs[-1]) + 1
        else:
            continue
        base_ratio = max(0.0, min(1.15, (white_end - x_start) / base_width))
        rows.append(
            {
                "y_mid": ymid + y1,
                "base_ratio": round(base_ratio, 4),
                "has_orange": has_orange,
            }
        )
    return rows


def _wait_for_grid_settle(controller, cfg: dict[str, Any], context=None):
    """Wait until inertial scrolling stops moving in the grid ROI."""
    if not _sleep_interruptible(context, float(cfg["scroll_wait"])):
        return None
    prev_img = _screencap(controller)
    if prev_img is None or _is_stopping(context):
        return None
    prev_sig = _grid_signature(prev_img, cfg)
    timeout = float(cfg["scroll_settle_timeout"])
    poll = float(cfg["scroll_settle_poll"])
    thresh = float(cfg["scroll_settle_threshold"])
    deadline = time.time() + timeout
    while time.time() < deadline:
        if not _sleep_interruptible(context, poll):
            return None
        cur_img = _screencap(controller)
        if cur_img is None:
            return prev_img
        if _is_stopping(context):
            return None
        cur_sig = _grid_signature(cur_img, cfg)
        if _grid_similarity(prev_sig, cur_sig) >= thresh:
            return cur_img
        prev_img = cur_img
        prev_sig = cur_sig
    return prev_img


def _wait_for_detail_bars(controller, cfg: dict[str, Any], context=None):
    """Poll until the right-panel stat bars finish fading in (or timeout)."""
    timeout = float(cfg["detail_wait_timeout"])
    poll = float(cfg["detail_poll_interval"])
    deadline = time.time() + timeout
    image = None
    bars: list[dict[str, Any]] = []
    while time.time() < deadline:
        if _is_stopping(context):
            return None, []
        image = _screencap(controller)
        if _is_stopping(context):
            return None, []
        if image is not None:
            bars = _measure_stat_bars(image, cfg)
            if len(bars) in (3, 4):
                return image, bars
        if not _sleep_interruptible(context, poll):
            return None, []
    return image, bars


def parse_detail_panel(
    context,
    image: np.ndarray,
    cfg: dict[str, Any],
    policy: Policy,
    bars: list[dict[str, Any]] | None = None,
) -> AttachmentInfo:
    """OCR the right detail panel and pair each stat row with its bar measurement."""
    if bars is None:
        bars = _measure_stat_bars(image, cfg)
    detail_roi = tuple(int(v) for v in cfg["detail_roi"])
    words = utils.ocr_words(context, image, detail_roi)
    ocr_lines = merge_ocr_words_to_lines(words, y_tolerance=16)

    # Filter out lines below the last stat bar (set effect title/description)
    if bars:
        max_y = bars[-1]["y_mid"] + 4
        ocr_lines = [(t, b) for t, b in ocr_lines if (b[1] + b[3] // 2) <= max_y]

    # Pair each OCR line to the nearest bar just below it (stat text is ~16-24 px above bar)
    texts: list[str] = []
    base_ratios: list[float | None] = []
    has_orange_flags: list[bool] = []
    for text, box in ocr_lines:
        lcy = box[1] + box[3] // 2
        best_bar = None
        best_dist = 9999
        for bar in bars:
            # Bar should lie below text center within ~5..38 px
            dist = bar["y_mid"] - lcy
            if -5 <= dist <= 40 and abs(dist - 18) < best_dist:
                best_dist = abs(dist - 18)
                best_bar = bar
        texts.append(text)
        if best_bar is not None:
            base_ratios.append(best_bar["base_ratio"])
            has_orange_flags.append(best_bar["has_orange"])
        else:
            base_ratios.append(None)
            has_orange_flags.append(False)

    return parse_ocr_lines(
        texts,
        policy.stat_tiers,
        base_ratios=base_ratios if bars else None,
        has_orange_flags=has_orange_flags if bars else None,
    )


def _get_locale(context, locale_node_name: str = "AdvAttachment-Locale") -> str:
    try:
        data = context.get_node_data(locale_node_name) or {}
    except Exception:
        data = {}
    attach = data.get("attach") or {}
    return _normalize_locale(attach.get("locale"))


def _ui_texts(locale: str) -> dict[str, str]:
    return _UI_TEXTS[_normalize_locale(locale)]


def _load_policy(
    context,
    cfg_node_name: str = "AdvancedStoreroom-AttachmentFilter",
    locale: str = "zh_cn",
) -> Policy:
    data = context.get_node_data(cfg_node_name) or {}
    attach = data.get("attach") or {}
    return build_policy(attach, locale=locale)


def _is_dry_run(context, cfg_node_name: str = "AdvancedStoreroom-AttachmentFilter") -> bool:
    data = context.get_node_data(cfg_node_name) or {}
    attach = data.get("attach") or {}
    return bool(attach.get("dry_run", True))


def _pause_with_stop_check(context, seconds: float, locale: str = "zh_cn") -> bool:
    """Pause for `seconds` while checking `context.tasker.stopping` every 0.5s."""
    total = max(0.0, float(seconds))
    if total <= 0:
        return True
    t = _ui_texts(locale)
    prefix = t["prefix"]
    utils.log(prefix, t["pause_start"].format(sec=int(round(total))))
    deadline = time.monotonic() + total
    announced_30 = total < 40
    while True:
        tasker = getattr(context, "tasker", None)
        if bool(getattr(tasker, "stopping", False)):
            utils.log(prefix, t["pause_stop"])
            return False
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        if not announced_30 and remaining <= 30.0:
            announced_30 = True
            utils.log(prefix, t["pause_30"])
        time.sleep(min(0.5, remaining))
    utils.log(prefix, t["pause_end"])
    return True


def _format_item_log(
    index: int,
    row_id: int,
    col: int,
    info: AttachmentInfo,
    decision,
    dry_run: bool,
    selected_count: int,
    batch_size: int,
    locale: str = "zh_cn",
) -> str:
    loc = _normalize_locale(locale)
    t = _UI_TEXTS[loc]
    pos = f"R{row_id + 1:>3d}C{col + 1}"
    summary = info.format_ui_summary(loc)
    if decision.dismantle:
        tag_tpl = t["tag_dry"] if dry_run else t["tag_del"]
        tag_col = tag_tpl.format(sel=selected_count, cap=batch_size)
        rule = format_rule_name(decision.rule_name or decision.reason.removeprefix("dismantle_rule:"), loc)
        return f"{tag_col} #{index:>3d} {pos} | {summary} | {rule}"
    if decision.reason == "no_rule_matched":
        return f"{t['tag_keep']} #{index:>3d} {pos} | {summary}"
    if decision.reason == "calibrated_skipped":
        return f"{t['tag_skip']} #{index:>3d} {pos} | {summary} | {t['reason_cal']}"
    if decision.reason.startswith("keep_rule:"):
        rule = format_rule_name(decision.rule_name or decision.reason.removeprefix("keep_rule:"), loc)
        return f"{t['tag_prot']} #{index:>3d} {pos} | {summary} | {rule}"
    if decision.reason.startswith("parse_error:"):
        return f"{t['tag_err']} #{index:>3d} {pos} | {summary} | {t['reason_parse_err']}"
    return f"{t['tag_prot']} #{index:>3d} {pos} | {summary} | {decision.reason}"


def _log_summary(finish_reason: str, dry_run: bool, batch_size: int, locale: str = "zh_cn") -> None:
    t = _ui_texts(locale)
    prefix = t["prefix"]
    inspected = _STATE["inspected_total"]
    matched = _STATE["matched_total"]
    kept = max(0, inspected - matched)
    selected = _STATE["batch_selected"]
    if dry_run:
        utils.log(
            prefix,
            t["summary_dry"].format(
                reason=finish_reason, inspected=inspected, sel=selected, cap=batch_size, kept=kept
            ),
        )
    else:
        utils.log(
            prefix,
            t["summary_real"].format(
                reason=finish_reason, inspected=inspected, matched=matched, kept=kept
            ),
        )
    rule_hits: dict[str, int] = _STATE["rule_hits"]
    if rule_hits:
        sorted_hits = sorted(rule_hits.items(), key=lambda kv: (-kv[1], kv[0]))
        stats = t["hit_sep"].join(f"{name} x{cnt}" for name, cnt in sorted_hits)
        utils.log(prefix, t["hit_stats"].format(stats=stats))


@AgentServer.custom_action("advanced_attachment_reset")
class AdvancedAttachmentReset(CustomAction):
    def run(self, context, argv):
        _reset_state()
        locale = _get_locale(context)
        t = _ui_texts(locale)
        _STATE["locale"] = locale
        _STATE["dry_run"] = _is_dry_run(context)
        try:
            policy = _load_policy(context, locale=locale)
            mode_str = t["mode_dry"] if _STATE["dry_run"] else t["mode_real"]
            skip_base = t["yes"] if policy.skip_calibrated else t["no"]
            skip_str = f"{skip_base}{t['override_suffix']}" if policy.skip_calibrated_overridden else skip_base
            utils.log(
                t["prefix"],
                t["startup"].format(
                    mode=mode_str,
                    skip=skip_str,
                    keep=len(policy.keep_rules),
                    dismantle=len(policy.dismantle_rules),
                ),
            )
        except Exception as exc:
            utils.log(t["prefix"], t["load_error"].format(err=repr(exc)))
            _STATE["done_scanning"] = True
            return False
        return True


@AgentServer.custom_recognition("advanced_attachment_has_batch")
class AdvancedAttachmentHasBatch(CustomRecognition):
    def analyze(self, context, argv):
        if _is_stopping(context):
            return CustomRecognition.AnalyzeResult(box=None, detail={"batch_selected": 0})
        if not _STATE["dry_run"] and _STATE["batch_selected"] > 0:
            return CustomRecognition.AnalyzeResult(
                box=(0, 0, 1, 1),
                detail={"batch_selected": _STATE["batch_selected"]},
            )
        return CustomRecognition.AnalyzeResult(box=None, detail={"batch_selected": 0})


@AgentServer.custom_recognition("advanced_attachment_continue")
class AdvancedAttachmentContinue(CustomRecognition):
    def analyze(self, context, argv):
        if _is_stopping(context):
            return CustomRecognition.AnalyzeResult(box=None, detail={"stopped": True})
        if not _STATE["done_scanning"]:
            return CustomRecognition.AnalyzeResult(
                box=(0, 0, 1, 1),
                detail={"scrolls": _STATE["scrolls"]},
            )
        return CustomRecognition.AnalyzeResult(
            box=None,
            detail={
                "inspected": _STATE["inspected_total"],
                "matched": _STATE["matched_total"],
                "dismantled": _STATE["dismantled_total"],
            },
        )


@AgentServer.custom_action("advanced_attachment_scan_batch")
class AdvancedAttachmentScanBatch(CustomAction):
    def run(self, context, argv):
        try:
            return self._scan(context, argv)
        except Exception as exc:
            t = _ui_texts(_STATE["locale"])
            if _is_stopping(context):
                utils.log(t["prefix"], t["task_stopped"])
            else:
                utils.log(t["prefix"], t["scan_error"].format(err=repr(exc)))
            _STATE["batch_selected"] = 0
            _STATE["done_scanning"] = True
            return True

    def _scan(self, context, argv) -> bool:
        cfg = _settings(argv.custom_action_param)
        locale = _get_locale(context)
        t = _ui_texts(locale)
        prefix = t["prefix"]
        _STATE["locale"] = locale
        policy = _load_policy(context, locale=locale)
        dry_run = _is_dry_run(context)
        _STATE["dry_run"] = dry_run
        _STATE["batch_selected"] = 0

        if not policy.dismantle_rules:
            utils.log(prefix, t["no_rules"])
            _STATE["done_scanning"] = True
            return True

        controller = context.tasker.controller
        ox, _oy = (int(v) for v in cfg["grid_origin"])
        cw, ch = (int(v) for v in cfg["card_size"])
        sx, sy = (int(v) for v in cfg["grid_step"])
        pitch = int(sy)
        cols = int(cfg["grid_cols"])
        batch_size = (
            max(1, int(cfg.get("dry_run_batch_size", 100)))
            if dry_run
            else max(1, int(cfg["batch_size"]))
        )
        max_scrolls = max(0, int(cfg["max_scrolls"]))
        same_thresh = float(cfg["same_threshold"])
        strip_end_mae = float(cfg.get("strip_end_mae", 4.0))
        anchor_y = int(cfg.get("scroll_anchor_y", cfg["grid_origin"][1]))
        visible_window = (int(cfg["grid_y_max"]) - ch) - int(cfg["grid_y_min"])
        max_drag = int(cfg["scroll_begin"][1]) - (int(cfg["grid_y_min"]) + 20)

        def _abort_on_stop() -> bool:
            utils.log(prefix, t["task_stopped"])
            _STATE["batch_selected"] = 0
            _STATE["done_scanning"] = True
            return True

        pending_grid_img = None
        finish_reason = t["finish_default"]
        hit_batch_cap = False
        scan_start_row_id = max(0, int(_STATE["resume_skip_rows"]))
        _STATE["max_scanned_row_id"] = scan_start_row_id - 1
        retained_since_start = 0
        ff_scrolls = 0
        max_ff_scrolls = max(max_scrolls, scan_start_row_id + 20)
        if scan_start_row_id > 0:
            utils.log(
                prefix,
                t["resume_batch"].format(
                    batch=_STATE["batch_number"],
                    skip=scan_start_row_id,
                    start=scan_start_row_id + 1,
                ),
            )
        while not _STATE["done_scanning"]:
            if _is_stopping(context):
                return _abort_on_stop()
            if pending_grid_img is not None:
                grid_img = pending_grid_img
                pending_grid_img = None
            else:
                grid_img = _screencap(controller)
            if grid_img is None:
                _STATE["done_scanning"] = True
                return True

            gold_y_tops = _detect_visible_gold_rows(grid_img, cfg)
            if gold_y_tops:
                _STATE["seen_any_gold"] = True
                _STATE["empty_gold_pages"] = 0
                if _STATE["cur_first_row_id"] is None:
                    _STATE["cur_first_row_id"] = 0
            elif _STATE["seen_any_gold"]:
                _STATE["empty_gold_pages"] += 1
                if _STATE["empty_gold_pages"] >= 2:
                    finish_reason = t["finish_no_gold"]
                    _STATE["done_scanning"] = True
                    break

            row_ids: list[int] = []
            if gold_y_tops and _STATE["cur_first_row_id"] is not None:
                row_ids = [
                    _STATE["cur_first_row_id"] + int(round((y - gold_y_tops[0]) / pitch))
                    for y in gold_y_tops
                ]

            for row_idx, (y_top, row_id) in enumerate(zip(gold_y_tops, row_ids)):
                if _is_stopping(context):
                    return _abort_on_stop()
                if row_id <= _STATE["max_scanned_row_id"]:
                    utils.debug(
                        LOG,
                        f"skipping already-scanned row_id={row_id} y={y_top} "
                        f"(max_scanned={_STATE['max_scanned_row_id']})",
                    )
                    continue

                row_interrupted = False
                for c in range(cols):
                    if _is_stopping(context):
                        return _abort_on_stop()
                    rect = (int(ox + c * sx), int(y_top), int(cw), int(ch))
                    if not _is_gold_card(grid_img, rect, cfg):
                        continue
                    if _is_locked_card(grid_img, rect, cfg):
                        retained_since_start += 1
                        continue
                    if _is_selected_card(grid_img, rect, cfg):
                        continue

                    cx, cy = _card_center(rect)
                    controller.post_click(cx, cy).wait()
                    if not _sleep_interruptible(context, float(cfg["click_delay"])):
                        return _abort_on_stop()
                    detail_img, bars = _wait_for_detail_bars(controller, cfg, context=context)
                    if _is_stopping(context):
                        return _abort_on_stop()
                    if detail_img is None:
                        retained_since_start += 1
                        continue

                    # Secondary safety check: right-panel lock icon
                    if _is_right_panel_locked(detail_img, cfg):
                        retained_since_start += 1
                        continue

                    info = parse_detail_panel(context, detail_img, cfg, policy, bars=bars)
                    decision = evaluate_attachment(info, policy)
                    _STATE["inspected_total"] += 1
                    utils.debug(
                        LOG,
                        f"r{row_idx}c{c} (row={row_id}, y={y_top}) {info.format_summary()} -> "
                        f"{'DISMANTLE' if decision.dismantle else 'KEEP'} ({decision.reason})",
                    )

                    if decision.dismantle:
                        if _is_selected_card(detail_img, rect, cfg):
                            _STATE["matched_total"] += 1
                            _STATE["batch_selected"] += 1
                            rule_label = format_rule_name(
                                decision.rule_name or decision.reason.removeprefix("dismantle_rule:"),
                                locale,
                            )
                            _STATE["rule_hits"][rule_label] = _STATE["rule_hits"].get(rule_label, 0) + 1
                            utils.log(
                                prefix,
                                _format_item_log(
                                    _STATE["inspected_total"],
                                    row_id,
                                    c,
                                    info,
                                    decision,
                                    dry_run,
                                    _STATE["batch_selected"],
                                    batch_size,
                                    locale=locale,
                                ),
                            )
                            if _STATE["batch_selected"] >= batch_size:
                                if dry_run:
                                    finish_reason = t["finish_cap"].format(
                                        sel=batch_size, cap=batch_size
                                    )
                                    hit_batch_cap = True
                                    _STATE["done_scanning"] = True
                                    row_interrupted = True
                                    break
                                _STATE["dismantled_total"] += _STATE["batch_selected"]
                                _log_summary(
                                    t["finish_batch"].format(
                                        sel=_STATE["batch_selected"], cap=batch_size
                                    ),
                                    dry_run=False,
                                    batch_size=batch_size,
                                    locale=locale,
                                )
                                next_skip = _compute_next_resume_skip_rows(
                                    scan_start_row_id, retained_since_start, cols
                                )
                                _STATE["resume_skip_rows"] = next_skip
                                _STATE["batch_number"] += 1
                                _STATE["cur_first_row_id"] = None
                                _STATE["max_scanned_row_id"] = next_skip - 1
                                _STATE["scrolls"] = 0
                                _STATE["empty_gold_pages"] = 0
                                row_interrupted = True
                                return True
                        else:
                            retained_since_start += 1
                            utils.log(
                                prefix,
                                t["warn_sel_fail"].format(
                                    idx=_STATE["inspected_total"],
                                    pos=f"R{row_id + 1}C{c + 1}",
                                ),
                            )
                    else:
                        retained_since_start += 1
                        utils.log(
                            prefix,
                            _format_item_log(
                                _STATE["inspected_total"],
                                row_id,
                                c,
                                info,
                                decision,
                                dry_run,
                                _STATE["batch_selected"],
                                batch_size,
                                locale=locale,
                            ),
                        )
                        if _is_selected_card(detail_img, rect, cfg):
                            controller.post_click(cx, cy).wait()
                            if not _sleep_interruptible(context, float(cfg["deselect_delay"])):
                                return _abort_on_stop()

                    # Refresh grid screenshot in case selection changed row visuals
                    refreshed = _screencap(controller)
                    if refreshed is not None:
                        grid_img = refreshed

                if not row_interrupted:
                    _STATE["max_scanned_row_id"] = max(_STATE["max_scanned_row_id"], row_id)
                if hit_batch_cap:
                    break

            if _STATE["done_scanning"]:
                break

            # Scroll down to load next rows
            fast_forwarding = bool(row_ids and row_ids[-1] < scan_start_row_id)
            if fast_forwarding:
                if ff_scrolls >= max_ff_scrolls:
                    finish_reason = t["finish_max_scrolls"].format(n=max_ff_scrolls)
                    _STATE["done_scanning"] = True
                    break
            elif _STATE["scrolls"] >= max_scrolls:
                finish_reason = t["finish_max_scrolls"].format(n=max_scrolls)
                _STATE["done_scanning"] = True
                break

            if gold_y_tops:
                desired_shift = max(pitch, min(visible_window - 14, gold_y_tops[-1] - anchor_y))
            else:
                desired_shift = pitch * 2
            drag_dy = max(pitch, min(max_drag, int(round(desired_shift + _STATE["deadzone_px"]))))

            if _is_stopping(context):
                return _abort_on_stop()
            before_img = grid_img
            before_sig = _grid_signature(before_img, cfg)
            _scroll_grid(controller, cfg, drag_dy=drag_dy, context=context)
            if _is_stopping(context):
                return _abort_on_stop()
            after_img = _wait_for_grid_settle(controller, cfg, context=context)
            if _is_stopping(context):
                return _abort_on_stop()
            if after_img is None:
                _STATE["done_scanning"] = True
                break
            next_gold_y_tops = _detect_visible_gold_rows(after_img, cfg)
            row_adv, measured_dy, best_mae, mae_zero = _estimate_row_advance(
                before_img, after_img, gold_y_tops, next_gold_y_tops, desired_shift, cfg
            )
            after_sig = _grid_signature(after_img, cfg)
            sim = _grid_similarity(before_sig, after_sig)
            if fast_forwarding:
                ff_scrolls += 1
            else:
                _STATE["scrolls"] += 1
            utils.debug(
                LOG,
                f"scroll #{_STATE['scrolls']} (ff={ff_scrolls}) drag={drag_dy}px desired={desired_shift}px "
                f"measured={measured_dy}px row_adv=+{row_adv} mae={best_mae:.2f} "
                f"mae0={mae_zero:.2f} sim={sim:.3f} dz={_STATE['deadzone_px']:.1f}",
            )
            if (
                mae_zero <= strip_end_mae
                or sim >= same_thresh
                or (measured_dy <= 4 and best_mae <= strip_end_mae)
            ):
                finish_reason = t["finish_bottom"]
                _STATE["done_scanning"] = True
                break

            if _STATE["cur_first_row_id"] is not None:
                _STATE["cur_first_row_id"] += row_adv
            dz_max = float(cfg.get("scroll_deadzone_max", 60.0))
            if best_mae < 12.0 and abs(measured_dy - desired_shift) <= 35:
                observed_dz = max(0.0, min(dz_max, float(drag_dy - measured_dy)))
                _STATE["deadzone_px"] = 0.7 * _STATE["deadzone_px"] + 0.3 * observed_dz
            pending_grid_img = after_img

        if _STATE["done_scanning"]:
            _log_summary(finish_reason, dry_run=dry_run, batch_size=batch_size, locale=locale)
            if dry_run:
                _pause_with_stop_check(context, float(cfg.get("dry_run_pause_sec", 60.0)), locale=locale)

        if _STATE["batch_selected"] > 0 and not dry_run:
            _STATE["dismantled_total"] += _STATE["batch_selected"]
            _STATE["cur_first_row_id"] = None
            _STATE["max_scanned_row_id"] = -1
            _STATE["scrolls"] = 0
            _STATE["empty_gold_pages"] = 0
        return True
