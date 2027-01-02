#!/usr/bin/env python3
"""Generate Traditional Chinese (zh_tw) OCR & focus overrides for resource_zh_tw.

Usage:
    python scripts/build_zh_tw_resource.py          # Regenerate _auto_zh_tw_ocr.json
    python scripts/build_zh_tw_resource.py --check  # Fail with exit code 1 if stale

Uses Python standard library only and reads scripts/zh_tw_glossary.json.
Any node already defined in manual override files under
assets/resource/resource_zh_tw/pipeline/ (excluding _auto_zh_tw_ocr.json)
is skipped to avoid duplicate node definitions within the bundle.
"""

from __future__ import annotations

import argparse
import copy
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GLOSSARY_FILE = Path(__file__).resolve().parent / "zh_tw_glossary.json"
BASE_PIPELINE = ROOT / "assets" / "resource" / "base" / "pipeline"
PC_PIPELINE = ROOT / "assets" / "resource" / "resource_pc" / "pipeline"
EVENT_PIPELINE = ROOT / "assets" / "options" / "timeLimitedEvents" / "pipeline"
TW_PIPELINE = ROOT / "assets" / "resource" / "resource_zh_tw" / "pipeline"
OUTPUT_FILE = TW_PIPELINE / "_auto_zh_tw_ocr.json"

CJK_RE = re.compile(r"[\u4e00-\u9fff]")
HTML_TAG_RE = re.compile(r"(<[^>]+>)")


def load_jsonc(path: Path):
    """Parse MaaFramework JSONC files (comments and trailing commas allowed)."""
    text = path.read_text(encoding="utf-8-sig")
    strings_or_comments = r'"(?:\\.|[^"\\])*"|//[^\n]*|/\*.*?\*/'
    text = re.sub(
        strings_or_comments,
        lambda match: match[0] if match[0].startswith('"') else " ",
        text,
        flags=re.DOTALL,
    )
    text = re.sub(
        r'"(?:\\.|[^"\\])*"|,\s*(?=[}\]])',
        lambda match: match[0] if match[0].startswith('"') else "",
        text,
    )
    return json.loads(text)


def load_glossary() -> dict:
    data = json.loads(GLOSSARY_FILE.read_text(encoding="utf-8"))
    phrases = sorted(
        (data.get("phrases") or {}).items(),
        key=lambda item: len(item[0]),
        reverse=True,
    )
    chars = str.maketrans(data.get("chars") or {})
    exact = data.get("exact_overrides") or {}
    return {"phrases": phrases, "chars": chars, "exact": exact}


def _convert_segment(text: str, glossary: dict) -> str:
    # Protect phrase replacements with null-byte placeholders so subsequent
    # character mapping does not alter already-translated phrases.
    placeholders: list[str] = []
    out = text
    for src, dst in glossary["phrases"]:
        if src in out:
            token = f"\x00{len(placeholders)}\x00"
            placeholders.append(dst)
            out = out.replace(src, token)
    out = out.translate(glossary["chars"])
    for idx, dst in enumerate(placeholders):
        out = out.replace(f"\x00{idx}\x00", dst)
    return out


def convert_text(text: str, glossary: dict) -> str:
    if not text:
        return text
    if text in glossary["exact"]:
        return glossary["exact"][text]
    if not CJK_RE.search(text):
        return text
    # Keep HTML tags untouched in focus messages.
    if "<" in text and ">" in text:
        parts = HTML_TAG_RE.split(text)
        return "".join(
            part if part.startswith("<") and part.endswith(">") else _convert_segment(part, glossary)
            for part in parts
        )
    return _convert_segment(text, glossary)


def convert_expected(expected, glossary: dict):
    if isinstance(expected, str):
        converted = convert_text(expected, glossary)
        return converted, converted != expected
    if isinstance(expected, list):
        converted_list = []
        changed = False
        for item in expected:
            if isinstance(item, str):
                new_item = convert_text(item, glossary)
                if new_item != item:
                    changed = True
                converted_list.append(new_item)
            else:
                converted_list.append(item)
        return converted_list, changed
    return expected, False


def convert_focus(focus, glossary: dict):
    if isinstance(focus, str):
        converted = convert_text(focus, glossary)
        return converted, converted != focus
    if isinstance(focus, dict):
        out = {}
        changed = False
        for key, value in focus.items():
            if isinstance(value, str):
                new_value = convert_text(value, glossary)
                if new_value != value:
                    changed = True
                out[key] = new_value
            else:
                out[key] = value
        return out, changed
    return focus, False


def collect_manual_nodes() -> set[str]:
    manual = set()
    if not TW_PIPELINE.exists():
        return manual
    for path in sorted(TW_PIPELINE.rglob("*.json")):
        if path.resolve() == OUTPUT_FILE.resolve():
            continue
        data = load_jsonc(path)
        if isinstance(data, dict):
            manual.update(data.keys())
    return manual


def load_source_nodes() -> dict[str, dict]:
    """Load pipeline nodes from base, active timeLimitedEvents, and PC overrides."""
    nodes: dict[str, dict] = {}
    for root_dir, skip_archived in (
        (BASE_PIPELINE, False),
        (EVENT_PIPELINE, True),
        (PC_PIPELINE, False),
    ):
        if not root_dir.exists():
            continue
        for path in sorted(root_dir.rglob("*.json")):
            if skip_archived and ("archived" in path.parts or path.name == "autoRegistry.json"):
                continue
            data = load_jsonc(path)
            if not isinstance(data, dict):
                continue
            for name, node in data.items():
                if not isinstance(node, dict):
                    continue
                if name not in nodes:
                    nodes[name] = copy.deepcopy(node)
                else:
                    # Merge only text-related fields from PC overrides (never copy PC roi/template).
                    for key in ("expected", "focus", "custom_recognition", "custom_recognition_param"):
                        if key in node:
                            nodes[name][key] = copy.deepcopy(node[key])
    return nodes


def build_overrides() -> dict[str, dict]:
    glossary = load_glossary()
    manual_nodes = collect_manual_nodes()
    source_nodes = load_source_nodes()
    overrides: dict[str, dict] = {}

    for name, node in source_nodes.items():
        if name in manual_nodes:
            continue
        patch: dict = {}

        if "expected" in node:
            new_exp, changed = convert_expected(node["expected"], glossary)
            if changed:
                patch["expected"] = new_exp

        if "focus" in node:
            new_focus, changed = convert_focus(node["focus"], glossary)
            if changed:
                patch["focus"] = new_focus

        for comb_key in ("any_of", "all_of"):
            items = node.get(comb_key)
            if isinstance(items, list):
                new_items = []
                comb_changed = False
                for item in items:
                    if isinstance(item, dict) and "expected" in item:
                        new_exp, changed = convert_expected(item["expected"], glossary)
                        if changed:
                            new_item = copy.deepcopy(item)
                            new_item["expected"] = new_exp
                            new_items.append(new_item)
                            comb_changed = True
                        else:
                            new_items.append(copy.deepcopy(item))
                    else:
                        new_items.append(copy.deepcopy(item))
                if comb_changed:
                    patch[comb_key] = new_items

        custom_reco = node.get("custom_recognition")
        custom_param = node.get("custom_recognition_param")
        if (
            custom_reco in ("fuzzy_ocr", "ocr_queue_pop")
            and isinstance(custom_param, dict)
            and "expected" in custom_param
        ):
            new_exp, changed = convert_expected(custom_param["expected"], glossary)
            if changed:
                new_param = copy.deepcopy(custom_param)
                new_param["expected"] = new_exp
                patch["custom_recognition_param"] = new_param

        if patch:
            overrides[name] = patch

    return overrides


def render(overrides: dict[str, dict]) -> str:
    return json.dumps(overrides, ensure_ascii=False, indent=4) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--check",
        action="store_true",
        help="Verify _auto_zh_tw_ocr.json is up-to-date without modifying it.",
    )
    args = parser.parse_args(argv)

    overrides = build_overrides()
    text = render(overrides)

    if args.check:
        if not OUTPUT_FILE.exists():
            print(f"Missing generated file: {OUTPUT_FILE}")
            return 1
        if OUTPUT_FILE.read_text(encoding="utf-8") != text:
            print(f"Stale generated file: {OUTPUT_FILE}")
            print("Run: python scripts/build_zh_tw_resource.py")
            return 1
        print(f"OK: {OUTPUT_FILE} is up-to-date ({len(overrides)} override nodes).")
        return 0

    OUTPUT_FILE.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT_FILE.write_text(text, encoding="utf-8")
    print(f"Wrote {len(overrides)} override nodes to {OUTPUT_FILE}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
