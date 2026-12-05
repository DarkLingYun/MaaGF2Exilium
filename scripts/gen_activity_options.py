#!/usr/bin/env python3
"""汇总版本活动文件，生成手动选择列表与自动识别注册表。

数据源是 `assets/options/timeLimitedEvents/pipeline/public/timeLimitedEvents/` 下每份活动文件里的
`TimeLimitedEvents-<X>-Auto` 节点：

    "TimeLimitedEvents-X-Info": {
        "attach": {
            "match": ["伊利昂之围", "Ilion"],  # 首页左栏的识别文案（中英文都写）
            "type": "large"                    # 只作说明
        }
    }

    "TimeLimitedEvents-X-Auto": {
        "attach": {
            "case": "伊利昂之围",              # 手动选项的 caseName（发布后不要改）
            "label": "$伊利昂之围",            # 界面显示名（$key 走 i18n），缺省用 case
            "overrides": { ... }              # 该活动的节点覆盖
        }
    }

`match` 只放在 Info 里：自动注册表从 Entry-Config 指向的 Info 读取；手动列表由本
生成器把同一份 `match` 复制进选项 case 的 `TimeLimitedEvents-Pick-Click`
（通用 `fuzzy_ocr` 识别）的 `custom_recognition_param.expected`。活动文件不覆盖
选择节点，也不维护 `-Banner` 节点。

生成的产物（整份重建，不按 case 打补丁：活动文件里删掉的活动或覆盖不会残留）：

1. `assets/options/timeLimitedEventsModes.json` —— 手动选择列表。`install.py` 在生成之后
   把它作为 import 复制进 `install/options/`；安卓打包和本地调试工具（读
   `assets/interface.json`）也直接读它。这个文件整体是生成物，不要手改。
   - 每个活动一个 case：`name` ← `Auto.attach.case`，`label` ← `label`，`pipeline_override` ← `overrides`。
   - 只收主目录的活动；`archived/` 的已结束活动不再出现在手动列表里（也不进自动注册表）。
   - 顺序沿用上一次生成的结果：已有 case 原位替换，新增活动按 case 名排序追加在末尾。不要重排
     ——MXU 按 0 起始下标保存手动选择，重排会把老用户的选择指到别的活动；`case` 名发布后也不改。
   - `自动选择活动` 开关也在这里生成。Yes 只翻 `enabled`：手动选择节点关、自动选择节点/轮次循环开，
     并把复用翻页节点 `TimeLimitedEvents-Pick-Scroll` 的 `max_scroll` 放宽；
     手动和自动共用同一条入口/回顶/翻页链。滚动指纹由入口处的
     `TimeLimitedEvents-Pick-ResetScroll` 每轮清一次，不依赖 `probe_on_same`。
2. `assets/options/timeLimitedEvents/pipeline/public/timeLimitedEvents/autoRegistry.json`
   agent 的自动识别注册表（`TimeLimitedEvents-Auto-Config`），随活动资源包整目录复制进
   install。除了活动列表，还派生两份数据：

   - `gates`：从 `TimeLimitedEvents-Pick-Click.next` 沿 `next`/`on_error` 遍历活动链，
     收集显式写了 `max_hit` 的节点。每个活动都要 `clear_hit_count` 这些节点，否则
     第二个活动会被一次性闸门挡住。遍历不包含 `returnToHomePage` 之后的通用弹窗图。
   - `reset`：把活动动过的可选子链复位成 `enabled: false`，并复位 Entry-Config 的
     `attach.activity`（只复位活动动过的键）。运行时每轮先套 reset
     再套本活动 overrides。可选节点靠 disabled 阻断泄漏，所以不需要恢复 recognition/
     expected，也就不会顶掉 resource_en / resource_pc 的文案覆盖。常开节点没有
     `enabled` 可关，由 `REQUIRED_OVERRIDES` 在生成期校验每个活动都覆盖了。

已结束的历史活动放在 `TimeLimitedEvents/archived/` 子目录里，生成器不收集：
它们不再出现在手动列表和自动注册表里（文件保留作历史参考，节点仍随资源包加载）。

用法：

    python scripts/gen_activity_options.py                 # 重写 assets/options 的手动列表 + install 的自动注册表
    python scripts/gen_activity_options.py --check         # 只检查生成物是否最新
    python scripts/gen_activity_options.py --check-coverage # 每个活动文件都有 -Auto、引用节点都存在
"""

from __future__ import annotations

import argparse
import copy
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TASK_FILE = (
    ROOT
    / "assets"
    / "resource"
    / "base"
    / "pipeline"
    / "tasks"
    / "TimeLimitedEventsTask.json"
)
# 两份生成物都写在仓库里，install.py 再整目录/整文件复制进 install：
# - 手动列表是 install.py 的 import 源，安卓打包和本地调试工具（读 assets/interface.json）直接用它；
# - 自动注册表属于活动资源包，随 options/timeLimitedEvents 整目录复制。
MANUAL_FILE = ROOT / "assets" / "options" / "timeLimitedEventsModes.json"
ACTIVITY_DIR = (
    ROOT
    / "assets"
    / "options"
    / "timeLimitedEvents"
    / "pipeline"
    / "public"
    / "timeLimitedEvents"
)
REGISTRY_FILE = ACTIVITY_DIR / "autoRegistry.json"
# 已结束的历史活动：仍随资源包加载（手动 case 的 Or/any_of 要引用节点），但不进自动注册表。
ARCHIVE_DIR = ACTIVITY_DIR / "archived"
BASE_PIPELINE = ROOT / "assets" / "resource" / "base" / "pipeline"

MANUAL_OPTION = "物资模式活动选择"
MANUAL_LABEL = "$物资模式活动选择"
AUTO_SWITCH = "自动选择活动"
REGISTRY_NODE = "TimeLimitedEvents-Auto-Config"
TAB_NODE = "TimeLimitedEvents-Pick-Click"
AUTO_PICK_NODE = "TimeLimitedEvents-Pick-Auto"
AFTER_PICK_NODE = "TimeLimitedEvents-AfterPick"
LOOP_NODE = "TimeLimitedEvents-AutoLoop"
RESET_SCROLL_NODE = "TimeLimitedEvents-Pick-ResetScroll"
RESET_NODE = "TimeLimitedEvents-Pick-ScrollTop"
SCROLL_NODE = "TimeLimitedEvents-Pick-Scroll"

# 活动链遍历到这里就停：returnToHomePage 之后是通用弹窗/回首页图，不属于单个活动。
STOP_NODES = {
    "returnToHomePage",
    "HomePage",
    LOOP_NODE,
    TAB_NODE,
    AUTO_PICK_NODE,
}

# 每个活动都必须覆盖的常开节点：它们不会被 reset 关掉，漏一个就会继承上一个活动的
# recognition/any_of。生成期直接拦住，不等到运行时表现为"第二个活动识别错页"。
REQUIRED_OVERRIDES = {"TimeLimitedEvents-Shop-Enter"}

REGISTRY_DOC = (
    "自动识别注册表。由 scripts/gen_activity_options.py 从各活动文件的 -Auto 节点生成，"
    "不要手改。activities 是活动列表（name 只用于日志，match 是首页左栏的 OCR 文案），"
    "agent 命中后把 overrides 套到管线上再点该页签。gates 是活动链里显式写了 max_hit "
    "的节点（每轮要 clear_hit_count）；reset 是每轮先套的复位覆盖：可选子链统一 "
    "enabled:false，Entry-Config 只复位 attach.activity。归档活动（archived/ 子目录）"
    "不进手动列表，也不进本表。"
)


def loads_lenient(text):
    """项目 pipeline JSON 允许 // 注释和尾逗号，标准 json 读不了。"""
    import re

    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    text = "\n".join(re.sub(r'(?<!:)//[^\n"]*', "", line) for line in text.splitlines())
    text = re.sub(r",(\s*[}\]])", r"\1", text)
    return json.loads(text)


def load_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def dump_json(obj) -> str:
    return json.dumps(obj, ensure_ascii=False, indent=4) + "\n"


def _next_target(item):
    """`next` / `on_error` 的一项 -> 节点名，剥掉 `[JumpBack]` / `[Anchor]` 前缀。"""
    if isinstance(item, dict):
        item = item.get("name")
    if not isinstance(item, str):
        return None
    name = item.strip()
    for prefix in ("[JumpBack]", "[Anchor]"):
        if name.startswith(prefix):
            name = name[len(prefix) :].strip()
    return name


def activity_files() -> list:
    """(活动文件, 是否归档活动)。主目录在前，归档目录在后。"""
    files = [(path, False) for path in sorted(ACTIVITY_DIR.glob("*.json"))]
    if ARCHIVE_DIR.exists():
        files += [(path, True) for path in sorted(ARCHIVE_DIR.glob("*.json"))]
    return files


def load_pipeline_nodes() -> dict:
    """base pipeline + 活动文件里的非 -Auto 节点 -> 节点名: 原始定义。

    活动文件名（Info / Entry-Config）也参与，因为 reset 需要它们的 base 值。
    归档活动的节点也收：资源包仍会加载它们。
    """
    nodes = {}
    for path in sorted(BASE_PIPELINE.rglob("*.json")):
        try:
            data = loads_lenient(path.read_text(encoding="utf-8"))
        except (ValueError, OSError):
            continue
        if isinstance(data, dict):
            nodes.update(data)
    for path, _ in activity_files():
        for name, node in load_json(path).items():
            if not name.endswith("-Auto"):
                nodes[name] = node
    return nodes


def derive_gates(nodes) -> list:
    """活动链里显式写了 `max_hit` 的节点，按 BFS 顺序。"""
    if TAB_NODE not in nodes:
        raise SystemExit(f"{TAB_NODE} 不在 base pipeline 里")
    queue = [_next_target(item) for item in nodes[TAB_NODE].get("next") or []]
    seen = set()
    gates = []
    missing = []
    while queue:
        name = queue.pop(0)
        if not name or name in seen:
            continue
        seen.add(name)
        if name in STOP_NODES:
            continue
        node = nodes.get(name)
        if node is None:
            missing.append(name)
            continue
        if "max_hit" in node:
            gates.append(name)
        for key in ("next", "on_error"):
            for item in node.get(key) or []:
                target = _next_target(item)
                if target:
                    queue.append(target)
    if missing:
        raise SystemExit(f"活动链引用了未知节点: {sorted(set(missing))}")
    return gates


def derive_reset(nodes, autos) -> dict:
    """自动模式里活动的可选开关 -> 每轮复位值。

    只处理 `enabled` 和 `attach`：
      - `enabled`：可选子链统一复位成 `false`。活动要用就在自己的 overrides 里写
        `enabled: true`。上一个活动留在节点上的 Or/any_of 不需要恢复——节点被
        disabled 后根本不会执行，也不会漏到下一个活动。
      - `attach`：只复位活动动过的键（不碰没参与覆盖的字段）。

    归档活动不参与：它们不进手动列表，也不进自动注册表。

    常开节点没有 `enabled` 可关，靠 `REQUIRED_OVERRIDES` 在生成期校验每个活动都
    覆盖了它们，避免 recognition/any_of 泄漏。
    """
    autos = active_autos(autos)
    for case, auto in autos.items():
        missing = sorted(REQUIRED_OVERRIDES - set(auto.get("overrides") or {}))
        if missing:
            raise SystemExit(f"活动 {case!r} 缺少必需的覆盖节点: {missing}")
        for name, override in (auto.get("overrides") or {}).items():
            forbidden = {"next", "on_error", "max_hit"} & set(override or {})
            if forbidden:
                raise SystemExit(
                    f"活动 {case!r} 的 {name!r} 覆盖写了 {sorted(forbidden)}；"
                    "活动文件不写流程/闸门，gates 派生依赖活动链保持静态"
                )

    fields_by_node = {}
    for auto in autos.values():
        for name, override in (auto.get("overrides") or {}).items():
            fields_by_node.setdefault(name, set()).update((override or {}).keys())

    optional = {name for name, fields in fields_by_node.items() if "enabled" in fields}
    for case, auto in autos.items():
        for name, override in (auto.get("overrides") or {}).items():
            if name in optional and "enabled" not in (override or {}):
                raise SystemExit(
                    f"活动 {case!r} 覆盖了可选节点 {name!r}，但没有写 enabled；"
                    "reset 会把它关掉，这段覆盖不会生效"
                )

    reset = {}
    for name, fields in fields_by_node.items():
        if nodes.get(name) is None:
            raise SystemExit(f"活动覆盖引用了未知节点 {name!r}")
        neutral = {}
        if "enabled" in fields:
            neutral["enabled"] = False
        if "attach" in fields:
            touched = set()
            for auto in autos.values():
                override = (auto.get("overrides") or {}).get(name) or {}
                touched.update((override.get("attach") or {}).keys())
            base_attach = nodes[name].get("attach") or {}
            neutral["attach"] = {
                key: copy.deepcopy(base_attach.get(key, "")) for key in sorted(touched)
            }
        if neutral:
            reset[name] = neutral
    return reset


def collect_autos() -> dict:
    """活动文件 -> {caseName: {label, match, overrides, source, archived}}。"""
    autos = {}
    for path, archived in activity_files():
        data = load_json(path)
        for node_name, node in data.items():
            if not node_name.endswith("-Auto"):
                continue
            attach = (node or {}).get("attach") or {}
            case = attach.get("case")
            if not case:
                raise SystemExit(f"{path.name}: {node_name} 缺少 attach.case")
            if case in autos:
                raise SystemExit(
                    f"重复的 case 名 {case!r}: {autos[case]['source']} / {path.name}"
                )
            overrides = attach.get("overrides") or {}
            # 首页识别文案只有一份：Info.attach.match。自动注册表读它，手动列表
            # 由 build_case 复制进 fuzzy_ocr 的 param；Auto 里不重复写 match。
            info_name = (
                (overrides.get("TimeLimitedEvents-Entry-Config") or {}).get("attach")
                or {}
            ).get("activity")
            info = data.get(info_name) or {}
            match = (info.get("attach") or {}).get("match") or []
            if not match:
                raise SystemExit(
                    f"{path.name}: {node_name} 的 Entry-Config 没指向带 "
                    f"attach.match 的 Info 节点（{info_name!r}）"
                )
            label = attach.get("label") or case
            autos[case] = {
                # label 保留 $key 原文：生成手动列表时要显示翻译。
                "label": label,
                "match": list(match),
                "overrides": overrides,
                "source": path.name,
                "archived": archived,
            }
    return autos


def active_autos(autos: dict) -> dict:
    """只留主目录里的活动：归档活动不进手动列表、自动注册表和 reset。"""
    return {
        case: auto for case, auto in autos.items() if not auto.get("archived")
    }


def tab_base_param() -> dict:
    """`TimeLimitedEvents-Pick-Click`（fuzzy_ocr）在 base 里的参数。

    用例覆盖 `custom_recognition_param` 是整块替换，所以生成期必须以这里的参数为底，
    再把 expected 塞进去；以后给节点加 `min_matched` 之类的键也不会被用例顶掉。
    """
    return copy.deepcopy(
        load_json(TASK_FILE)[TAB_NODE].get("custom_recognition_param") or {}
    )


def build_case(name: str, auto: dict) -> dict:
    case = {"name": name}
    if auto["label"] != name:
        case["label"] = auto["label"]
    override = copy.deepcopy(auto["overrides"])
    # 手动模式的首页识别：文案跟活动走，把 Info.attach.match 复制进用例。
    # 活动文件本身仍然不覆盖选择节点。
    param = tab_base_param()
    param["expected"] = list(auto["match"])
    override.setdefault(TAB_NODE, {})["custom_recognition_param"] = param
    case["pipeline_override"] = override
    return case


def manual_order(autos: dict) -> list:
    """手动列表的 case 顺序：只收主目录的活动，沿用上一次生成的结果。

    已结束的活动（archived/）不再出现在手动列表里；顺序本身也是生成物。MXU 按 0 起始的
    下标保存手动选择，重排会把老用户的选择指到另一个活动，所以能沿用就沿用；源文件缺失
    （或第一次生成）时退回按 case 名排序。
    """
    source = load_json(MANUAL_FILE) if MANUAL_FILE.exists() else {}
    cases = (source.get("option", {}).get(MANUAL_OPTION) or {}).get("cases") or []
    order = []
    seen = set()
    for case in cases:
        name = (case or {}).get("name")
        if name in autos and name not in seen and not autos[name]["archived"]:
            order.append(name)
            seen.add(name)
    order.extend(
        sorted(
            name
            for name in autos
            if not autos[name]["archived"] and name not in seen
        )
    )
    return order


def build_manual_option(autos: dict) -> dict:
    return {
        "label": MANUAL_LABEL,
        "cases": [build_case(name, autos[name]) for name in manual_order(autos)],
    }


def build_auto_switch() -> dict:
    """自动开关只翻 enabled：手动/自动选择节点、轮次循环、兜底收尾。

    手动和自动走同一条入口/回顶/翻页链（见 TimeLimitedEventsTask.json），
    区别只在 TimeLimitedEvents-Pick-ScrollTop 的 next 里哪个选择节点是启用的。
    翻页节点复用手动模式的 TimeLimitedEvents-Pick-Scroll，自动模式只把 max_scroll 放宽；
    每轮入口的 TimeLimitedEvents-Pick-ResetScroll 会清掉滚动指纹，不需要 probe_on_same。
    """
    scroll_param = (
        load_json(TASK_FILE)[SCROLL_NODE].get("custom_recognition_param") or {}
    )
    return {
        "type": "switch",
        "label": "$自动选择活动",
        "default_case": "Yes",
        "cases": [
            {
                "name": "Yes",
                "pipeline_override": {
                    TAB_NODE: {"enabled": False},
                    AUTO_PICK_NODE: {"enabled": True},
                    LOOP_NODE: {"enabled": True},
                    SCROLL_NODE: {
                        "custom_recognition_param": {
                            **scroll_param,
                            "max_scroll": 40,
                        }
                    },
                },
            },
            {"name": "No", "option": [MANUAL_OPTION]},
        ],
    }


def build_options(autos: dict) -> dict:
    return {
        "option": {
            AUTO_SWITCH: build_auto_switch(),
            MANUAL_OPTION: build_manual_option(autos),
        }
    }


def build_registry(autos: dict, nodes: dict) -> dict:
    active = active_autos(autos)
    names = manual_order(autos)
    activities = [
        {
            # label 可能是 `$key`（i18n 显示名），日志里去掉 `$` 更好读。
            "name": active[name]["label"].lstrip("$"),
            "match": active[name]["match"],
            "case": name,
            "overrides": copy.deepcopy(active[name]["overrides"]),
        }
        for name in names
    ]
    return {
        REGISTRY_NODE: {
            "doc": REGISTRY_DOC,
            "attach": {
                "activities": activities,
                "gates": derive_gates(nodes),
                "reset": derive_reset(nodes, active),
            },
        }
    }


def generate() -> dict:
    """生成产物，返回 {kind: (path, text)}。

    两份都整份重建在仓库里：手动列表写到 `assets/options/`，自动注册表写进活动资源包。
    `install.py` 随后把手动列表（import 复制）和整个活动资源包目录复制进 install。
    """
    autos = collect_autos()
    nodes = load_pipeline_nodes()
    return {
        "manual": (MANUAL_FILE, dump_json(build_options(autos))),
        "registry": (REGISTRY_FILE, dump_json(build_registry(autos, nodes))),
    }


def check() -> int:
    stale = []
    for kind, (path, text) in generate().items():
        if not path.exists():
            stale.append(f"{kind}: 缺失 {path}")
        elif path.read_text(encoding="utf-8") != text:
            stale.append(f"{kind}: 已过期 {path}")
    if stale:
        for line in stale:
            print(line)
        print("请运行 python scripts/gen_activity_options.py 重新生成")
        return 1
    print("生成物是最新的")
    return 0


def check_coverage() -> int:
    """迁移完整性：每个活动文件都有 -Auto，覆盖里的节点引用都存在。"""
    autos = collect_autos()
    nodes = load_pipeline_nodes()
    problems = []
    for path, _archived in activity_files():
        data = load_json(path)
        names = list(data)
        # entryConfig.json 这类共享配置不是活动文件。
        if not any(name.endswith(("-Info", "-Auto")) for name in names):
            continue
        if not any(name.endswith("-Auto") for name in names):
            problems.append(f"{path.name} 没有 -Auto 节点")
    for case, auto in autos.items():
        for node_name, override in (auto.get("overrides") or {}).items():
            if node_name not in nodes:
                problems.append(
                    f"{auto['source']}: {case!r} 覆盖了未知节点 {node_name!r}"
                )
            for ref in (override or {}).get("any_of") or []:
                if isinstance(ref, str) and ref not in nodes:
                    problems.append(
                        f"{auto['source']}: {case!r} 的 {node_name!r} "
                        f"引用了未知节点 {ref!r}"
                    )
    if problems:
        for line in problems:
            print(line)
        return 1
    print(f"{len(autos)} 个 -Auto 节点，覆盖引用全部存在")
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="只检查生成物是否最新")
    parser.add_argument(
        "--check-coverage",
        action="store_true",
        help="断言每个活动文件都有 -Auto 节点、节点引用都存在",
    )
    args = parser.parse_args(argv)

    if args.check_coverage:
        return check_coverage()
    if args.check:
        return check()
    for kind, (path, text) in generate().items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        print(f"{kind}: {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
