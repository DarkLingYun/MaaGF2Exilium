"""通用 agent 节点：不依赖具体任务流程、可被任意管线复用的识别/动作。

- `ocr_queue`        OCR 候选队列（pop / reset）
- `fuzzy_ocr`        单行模糊 OCR 识别
- `scroll_end`       滚动到底判定与滚动状态重置
- `clear_hit_count`  清空节点命中计数

模块在这里只是收拢位置，注册仍靠 `main.py` 显式 import。
"""
