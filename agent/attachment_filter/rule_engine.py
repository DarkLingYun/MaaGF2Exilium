"""Weapon attachment substat parser, calibration tier calculator, and JSON rule engine.

Pure Python standard library only (zero MaaFramework dependency).

Tier conventions (gold / precision attachments):
- Base roll tier (`base_tier`, white bar — 初始白值/白值档位):
  - Initial drop roll; only upgradeable via costly, irreversible Extreme Calibration (极致精调).
  - Uncalibrated base roll reaching 100% max = `0`.
  - 5-tier stats (`atk`, `hp`): `-4, -3, -2, -1, 0`.
  - 4-tier stats (`atk_pct`, `hp_pct`, `def_pct`, `def`, `crit`, `crit_dmg`): `-3, -2, -1, 0`.
- Calibration boost (`boost_tier` / `boost_pct`, orange bar — 精调增幅):
  - Independent rerollable bonus from standard calibration (`+10% .. +200%`).
  - Each `+10%` boost = `+1` (`boost_tier` = `+1 .. +20`).
- `base_tier` and `boost_tier` are strictly decoupled and NEVER summed together:
  - `StatEntry.tier` is an alias for `base_tier` only.

Safety guarantees:
- If an attachment cannot be parsed cleanly (invalid stat count, duplicate stat,
  unknown stat name, or unparseable value), `evaluate_attachment` always returns
  `keep` (`parse_error`).
- `keep_rules` always take precedence over `dismantle_rules`.
"""

from __future__ import annotations

import json
import math
import operator
import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

OPS = {
    "==": operator.eq,
    "!=": operator.ne,
    "<": operator.lt,
    "<=": operator.le,
    ">": operator.gt,
    ">=": operator.ge,
}

VALUE_RE = re.compile(r"\+?\s*(\d+(?:\.\d+)?)\s*(%?)")
BOOST_RE = re.compile(r"\(\s*\+?\s*(\d+)\s*%\s*\)")

DEFAULT_RULES_DIR = Path("options") / "attachmentRules"
FALLBACK_RULES_DIR = Path("assets") / "options" / "attachmentRules"

_SHORT_STAT_LABELS_BY_LOCALE = {
    "zh_cn": {
        "atk": "攻",
        "atk_pct": "攻%",
        "crit": "暴",
        "crit_dmg": "暴伤",
        "hp": "生",
        "hp_pct": "生%",
        "def": "防",
        "def_pct": "防%",
    },
    "zh_tw": {
        "atk": "攻",
        "atk_pct": "攻%",
        "crit": "暴",
        "crit_dmg": "暴傷",
        "hp": "生",
        "hp_pct": "生%",
        "def": "防",
        "def_pct": "防%",
    },
    "en_us": {
        "atk": "ATK",
        "atk_pct": "ATK%",
        "crit": "CRT",
        "crit_dmg": "CDMG",
        "hp": "HP",
        "hp_pct": "HP%",
        "def": "DEF",
        "def_pct": "DEF%",
    },
}


_ALIGNED_STAT_LABELS_BY_LOCALE = {
    "zh_cn": {
        "atk": "攻\u3000",
        "atk_pct": "攻\uff05",
        "crit": "暴\u3000",
        "crit_dmg": "暴伤",
        "hp": "生\u3000",
        "hp_pct": "生\uff05",
        "def": "防\u3000",
        "def_pct": "防\uff05",
    },
    "zh_tw": {
        "atk": "攻\u3000",
        "atk_pct": "攻\uff05",
        "crit": "暴\u3000",
        "crit_dmg": "暴傷",
        "hp": "生\u3000",
        "hp_pct": "生\uff05",
        "def": "防\u3000",
        "def_pct": "防\uff05",
    },
    "en_us": {
        "atk": "ATK ",
        "atk_pct": "ATK%",
        "crit": "CRT ",
        "crit_dmg": "CDMG",
        "hp": "HP  ",
        "hp_pct": "HP% ",
        "def": "DEF ",
        "def_pct": "DEF%",
    },
}


def _normalize_locale(locale: str | None) -> str:
    raw = (locale or "").strip().lower().replace("-", "_")
    if raw in ("zh_tw", "zh_hk", "zh_hant"):
        return "zh_tw"
    if raw.startswith("en"):
        return "en_us"
    return "zh_cn"


def _display_width(text: str) -> int:
    return sum(2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1 for ch in text)


def _pad_display(text: str, target_width: int) -> str:
    pad = max(0, target_width - _display_width(text))
    return text + (" " * pad)


@dataclass
class StatEntry:
    stat: str
    raw_value: float
    is_percent: bool
    base_value: float | None
    base_tier: int
    boost_pct: int
    boost_tier: int
    tier: int
    calibrated: bool

    def format_short(self) -> str:
        val_str = f"{self.raw_value:.1f}%" if self.is_percent else f"{int(round(self.raw_value))}"
        if self.calibrated:
            return f"{self.stat}={val_str}(base:{self.base_tier},boost:+{self.boost_pct}%/{self.boost_tier:+d})"
        return f"{self.stat}={val_str}(base:{self.base_tier})"

    def format_compact(self, locale: str = "zh_cn") -> str:
        loc = _normalize_locale(locale)
        labels = _ALIGNED_STAT_LABELS_BY_LOCALE[loc]
        label = labels.get(self.stat)
        if label is None:
            label = _pad_display(self.stat, 4)
        return label + f"{self.base_tier:>2d}"


@dataclass
class AttachmentInfo:
    stats: dict[str, StatEntry] = field(default_factory=dict)
    rarity: str = "gold"
    set_effect: str | None = None
    calibrated: bool = False
    raw_lines: list[str] = field(default_factory=list)
    parse_error: str | None = None

    @property
    def valid(self) -> bool:
        return self.parse_error is None and len(self.stats) in (3, 4)

    def format_summary(self) -> str:
        if not self.valid:
            return f"INVALID({self.parse_error}) raw={self.raw_lines}"
        parts = [entry.format_short() for entry in self.stats.values()]
        base_total = sum(entry.base_tier for entry in self.stats.values())
        if self.calibrated:
            boost_total = sum(entry.boost_tier for entry in self.stats.values())
            return f"[{len(self.stats)}s] " + ", ".join(parts) + f" base_sum={base_total} boost_sum={boost_total:+d}"
        return f"[{len(self.stats)}s] " + ", ".join(parts) + f" base_sum={base_total}"

    def format_ui_summary(self, locale: str = "zh_cn") -> str:
        loc = _normalize_locale(locale)
        if not self.valid:
            if loc == "zh_tw":
                return f"解析異常({self.parse_error})"
            if loc == "en_us":
                return f"Parse error({self.parse_error})"
            return f"解析异常({self.parse_error})"
        slots = [entry.format_compact(loc) for entry in self.stats.values()]
        empty_slot = "      " if loc == "en_us" else "\u3000\u3000  "
        while len(slots) < 4:
            slots.append(empty_slot)
        base_total = sum(entry.base_tier for entry in self.stats.values())
        body = " ".join(slots)
        if self.calibrated:
            boost_total = sum(entry.boost_tier for entry in self.stats.values())
            if loc == "en_us":
                return f"{body} [Base{base_total:>3d} Boost{boost_total:+d}]"
            return f"{body} [白值{base_total:>3d} 增幅{boost_total:+d}]"
        if loc == "zh_tw":
            return f"{body} [合計{base_total:>3d}]"
        if loc == "en_us":
            return f"{body} [Sum{base_total:>3d}]"
        return f"{body} [合计{base_total:>3d}]"


@dataclass
class Decision:
    dismantle: bool
    reason: str
    rule_name: str | None = None


@dataclass
class Policy:
    stat_tiers: dict[str, Any]
    keep_rules: list[dict[str, Any]] = field(default_factory=list)
    dismantle_rules: list[dict[str, Any]] = field(default_factory=list)
    skip_calibrated: bool = True
    skip_calibrated_overridden: bool = False


def _resolve_rules_dir(base_dir: Path | str | None = None) -> Path:
    candidates: list[Path] = []
    if base_dir is not None:
        candidates.append(Path(base_dir))
    candidates.extend([DEFAULT_RULES_DIR, FALLBACK_RULES_DIR])
    for path in candidates:
        if (path / "statTiers.json").is_file():
            return path
    # Try relative to repository root (agent/attachment_filter/rule_engine.py -> ../../assets/...)
    repo_candidate = Path(__file__).resolve().parents[2] / FALLBACK_RULES_DIR
    if (repo_candidate / "statTiers.json").is_file():
        return repo_candidate
    raise FileNotFoundError(
        f"Could not locate statTiers.json in {[str(c) for c in candidates]}"
    )


def load_stat_tiers(base_dir: Path | str | None = None) -> dict[str, Any]:
    rules_dir = _resolve_rules_dir(base_dir)
    return json.loads((rules_dir / "statTiers.json").read_text(encoding="utf-8-sig"))


def load_preset_rules(base_dir: Path | str | None = None) -> dict[str, Any]:
    rules_dir = _resolve_rules_dir(base_dir)
    return json.loads((rules_dir / "presetRules.json").read_text(encoding="utf-8-sig"))


def _build_alias_table(stat_tiers_cfg: dict[str, Any]) -> list[tuple[str, str]]:
    """Return [(normalized_alias, stat_key)] sorted longest-alias first."""
    pairs: list[tuple[str, str]] = []
    for stat_key, spec in (stat_tiers_cfg.get("stats") or {}).items():
        for alias in spec.get("aliases") or []:
            norm = _normalize_text(alias)
            if norm:
                pairs.append((norm, stat_key))
    pairs.sort(key=lambda item: len(item[0]), reverse=True)
    return pairs


def _normalize_text(text: str) -> str:
    return re.sub(r"\s+", "", (text or "")).lower()


def _game_ceil(base_value: float, boost_pct: int, is_percent: bool) -> float:
    """In-game formula: ceil(base * (1 + boost_pct/100)) to integer or 0.1%."""
    factor = 1.0 + boost_pct / 100.0
    if is_percent:
        # Guard floating point inaccuracy like 3.4 * 1.5 * 10 = 51.00000000000001
        return math.ceil(round(base_value * factor * 10.0, 6)) / 10.0
    return float(math.ceil(round(base_value * factor, 6)))


def _values_equal(a: float, b: float, is_percent: bool) -> bool:
    tol = 0.06 if is_percent else 0.5
    return abs(a - b) <= tol


def resolve_stat_entry(
    stat_key: str,
    raw_value: float,
    stat_tiers_cfg: dict[str, Any],
    base_ratio: float | None = None,
    explicit_boost_pct: int | None = None,
) -> StatEntry | None:
    """Resolve raw OCR value + optional white-bar ratio/explicit boost into StatEntry.

    When `base_ratio` is provided (from measuring the white bar length relative to the
    base 100% tick mark), we can unambiguously recover both `base_value` (`base_tier`)
    and `boost_pct` (`boost_tier`) even when calibration boost is not printed as text.
    """
    spec = (stat_tiers_cfg.get("stats") or {}).get(stat_key)
    if not spec:
        return None
    is_percent = bool(spec["is_percent"])
    tiers: list[float] = [float(v) for v in spec["tiers"]]
    offset = int(spec["base_tier_offset"])
    base_max = tiers[-1]
    step = int(stat_tiers_cfg.get("boost_step_pct", 10))
    max_boost = int(stat_tiers_cfg.get("max_boost_pct", 200))

    # Case 1: Explicit boost percentage provided in OCR text, e.g. `+24 (+50%)` or `+36 (+50%)`
    if explicit_boost_pct is not None and explicit_boost_pct > 0:
        if explicit_boost_pct % step != 0 or explicit_boost_pct > max_boost:
            return None
        # Check if raw_value itself is a base value (rare UI style) or already boosted
        for idx, bv in enumerate(tiers):
            if _values_equal(_game_ceil(bv, explicit_boost_pct, is_percent), raw_value, is_percent):
                base_tier = offset + idx
                boost_tier = explicit_boost_pct // step
                return StatEntry(
                    stat=stat_key,
                    raw_value=raw_value,
                    is_percent=is_percent,
                    base_value=bv,
                    base_tier=base_tier,
                    boost_pct=explicit_boost_pct,
                    boost_tier=boost_tier,
                    tier=base_tier,
                    calibrated=True,
                )
        for idx, bv in enumerate(tiers):
            if _values_equal(bv, raw_value, is_percent):
                base_tier = offset + idx
                boost_tier = explicit_boost_pct // step
                return StatEntry(
                    stat=stat_key,
                    raw_value=raw_value,
                    is_percent=is_percent,
                    base_value=bv,
                    base_tier=base_tier,
                    boost_pct=explicit_boost_pct,
                    boost_tier=boost_tier,
                    tier=base_tier,
                    calibrated=True,
                )
        return None

    # Case 2: Base ratio provided from the white bar length (live GFL2 disassembly UI)
    if base_ratio is not None:
        # Order candidate base tiers by closeness to white-bar ratio (base_val / base_max)
        candidates = sorted(
            enumerate(tiers),
            key=lambda item: abs((item[1] / base_max) - base_ratio),
        )
        # First check exact uncalibrated match (value <= base_max and matches a tier)
        if raw_value <= base_max + (0.06 if is_percent else 0.5):
            for idx, bv in candidates:
                if abs((bv / base_max) - base_ratio) <= 0.12 and _values_equal(bv, raw_value, is_percent):
                    base_tier = offset + idx
                    return StatEntry(
                        stat=stat_key,
                        raw_value=raw_value,
                        is_percent=is_percent,
                        base_value=bv,
                        base_tier=base_tier,
                        boost_pct=0,
                        boost_tier=0,
                        tier=base_tier,
                        calibrated=False,
                    )
        # Search calibrated (base_value, boost_pct) pairs closest to bar ratio
        best_match: tuple[float, int, float, int] | None = None
        for idx, bv in candidates:
            ratio_err = abs((bv / base_max) - base_ratio)
            if ratio_err > 0.12:
                continue
            for boost in range(step, max_boost + step, step):
                if _values_equal(_game_ceil(bv, boost, is_percent), raw_value, is_percent):
                    if best_match is None or ratio_err < best_match[0]:
                        best_match = (ratio_err, idx, bv, boost)
                    break
        if best_match is not None:
            _err, idx, bv, boost = best_match
            base_tier = offset + idx
            boost_tier = boost // step
            return StatEntry(
                stat=stat_key,
                raw_value=raw_value,
                is_percent=is_percent,
                base_value=bv,
                base_tier=base_tier,
                boost_pct=boost,
                boost_tier=boost_tier,
                tier=base_tier,
                calibrated=True,
            )

        # Fallback for live calibrated attachments whose white-bar base falls between
        # community discrete tiers (e.g. flat atk base=22 -> 64 at +190% boost).
        if raw_value > base_max + (0.06 if is_percent else 0.5):
            est_base = base_ratio * base_max
            raw_cands = (
                [round(est_base + d * 0.1, 1) for d in (0, -1, 1)]
                if is_percent
                else [float(round(est_base) + d) for d in (0, -1, 1)]
            )
            valid_cands = sorted(
                {
                    c
                    for c in raw_cands
                    if tiers[0] <= c <= base_max and abs((c / base_max) - base_ratio) <= 0.06
                },
                key=lambda c: abs((c / base_max) - base_ratio),
            )
            for cand in valid_cands:
                for boost in range(step, max_boost + step, step):
                    if _values_equal(_game_ceil(cand, boost, is_percent), raw_value, is_percent):
                        # Break exact ties toward the higher tier (safer against false dismantle).
                        closest_idx = min(
                            range(len(tiers)),
                            key=lambda i: (abs(tiers[i] - cand), -i),
                        )
                        base_tier = offset + closest_idx
                        boost_tier = boost // step
                        return StatEntry(
                            stat=stat_key,
                            raw_value=raw_value,
                            is_percent=is_percent,
                            base_value=cand,
                            base_tier=base_tier,
                            boost_pct=boost,
                            boost_tier=boost_tier,
                            tier=base_tier,
                            calibrated=True,
                        )

    # Case 3: No bar ratio — direct uncalibrated tier match
    for idx, bv in enumerate(tiers):
        if _values_equal(bv, raw_value, is_percent):
            base_tier = offset + idx
            return StatEntry(
                stat=stat_key,
                raw_value=raw_value,
                is_percent=is_percent,
                base_value=bv,
                base_tier=base_tier,
                boost_pct=0,
                boost_tier=0,
                tier=base_tier,
                calibrated=False,
            )

    # Case 4: Value exceeds uncalibrated max without bar ratio — estimate from base_max
    if raw_value > base_max + (0.06 if is_percent else 0.5):
        for boost in range(step, max_boost + step, step):
            if _values_equal(_game_ceil(base_max, boost, is_percent), raw_value, is_percent):
                boost_tier = boost // step
                return StatEntry(
                    stat=stat_key,
                    raw_value=raw_value,
                    is_percent=is_percent,
                    base_value=base_max,
                    base_tier=0,
                    boost_pct=boost,
                    boost_tier=boost_tier,
                    tier=0,
                    calibrated=True,
                )
        # Fallback: find any (base_value, boost_pct) that produces raw_value (pick highest base)
        for idx in range(len(tiers) - 1, -1, -1):
            bv = tiers[idx]
            for boost in range(step, max_boost + step, step):
                if _values_equal(_game_ceil(bv, boost, is_percent), raw_value, is_percent):
                    base_tier = offset + idx
                    boost_tier = boost // step
                    return StatEntry(
                        stat=stat_key,
                        raw_value=raw_value,
                        is_percent=is_percent,
                        base_value=bv,
                        base_tier=base_tier,
                        boost_pct=boost,
                        boost_tier=boost_tier,
                        tier=base_tier,
                        calibrated=True,
                    )

    return None


def parse_ocr_lines(
    lines: list[str],
    stat_tiers_cfg: dict[str, Any],
    base_ratios: list[float | None] | None = None,
    has_orange_flags: list[bool] | None = None,
    set_effect: str | None = None,
) -> AttachmentInfo:
    """Parse stat lines (already merged row-by-row) into an `AttachmentInfo`."""
    info = AttachmentInfo(set_effect=set_effect, raw_lines=list(lines))
    alias_table = _build_alias_table(stat_tiers_cfg)
    stats_cfg = stat_tiers_cfg.get("stats") or {}

    for idx, line in enumerate(lines):
        raw_line = (line or "").strip()
        if not raw_line:
            continue
        norm_line = _normalize_text(raw_line)
        matched_stat: str | None = None
        matched_alias: str | None = None
        for norm_alias, stat_key in alias_table:
            if norm_alias in norm_line:
                matched_stat = stat_key
                matched_alias = norm_alias
                break
        if matched_stat is None:
            continue

        # Remove alias before extracting numeric value to avoid stray digits
        pos = norm_line.find(matched_alias)
        remainder = norm_line[:pos] + " " + norm_line[pos + len(matched_alias):]

        boost_match = BOOST_RE.search(remainder)
        explicit_boost_pct: int | None = None
        if boost_match:
            explicit_boost_pct = int(boost_match.group(1))
            remainder = remainder[:boost_match.start()] + " " + remainder[boost_match.end():]

        val_match = VALUE_RE.search(remainder)
        if not val_match:
            info.parse_error = f"missing value for {matched_stat} in {raw_line!r}"
            return info
        raw_value = float(val_match.group(1))
        has_pct_symbol = val_match.group(2) == "%"
        spec_is_pct = bool(stats_cfg[matched_stat]["is_percent"])
        if has_pct_symbol != spec_is_pct:
            # OCR occasionally drops '%'; only reject if non-pct stat unexpectedly has '%'
            if has_pct_symbol and not spec_is_pct:
                info.parse_error = f"unexpected '%' for flat stat {matched_stat} in {raw_line!r}"
                return info

        if matched_stat in info.stats:
            info.parse_error = f"duplicate stat {matched_stat}"
            return info

        ratio = base_ratios[idx] if base_ratios and idx < len(base_ratios) else None
        is_orange = has_orange_flags[idx] if has_orange_flags and idx < len(has_orange_flags) else None
        if is_orange is False and explicit_boost_pct is None:
            # Explicitly no orange bar on this row -> uncalibrated!
            entry = resolve_stat_entry(matched_stat, raw_value, stat_tiers_cfg)
            if entry and entry.calibrated:
                # Bar says no orange, OCR value > base_max -> contradiction, fail safe!
                info.parse_error = f"value {raw_value} exceeds uncalibrated max for {matched_stat}"
                return info
        else:
            entry = resolve_stat_entry(
                matched_stat,
                raw_value,
                stat_tiers_cfg,
                base_ratio=ratio,
                explicit_boost_pct=explicit_boost_pct,
            )

        if entry is None:
            info.parse_error = f"unrecognized tier value {raw_value} for {matched_stat} (ratio={ratio})"
            return info

        if is_orange is True:
            entry.calibrated = True
        info.stats[matched_stat] = entry
        if entry.calibrated:
            info.calibrated = True

    if len(info.stats) not in (3, 4):
        info.parse_error = f"expected 3 or 4 stats, got {len(info.stats)}"
    return info


def merge_ocr_words_to_lines(
    words: list[tuple[str, tuple[int, int, int, int] | None]],
    y_tolerance: int = 16,
) -> list[tuple[str, tuple[int, int, int, int]]]:
    """Group OCR `(text, box)` tokens into horizontal lines ordered top-to-bottom."""
    valid = [(t, b) for t, b in words if t and b]
    valid.sort(key=lambda item: (item[1][1] + item[1][3] // 2, item[1][0]))

    groups: list[list[tuple[str, tuple[int, int, int, int]]]] = []
    for text, box in valid:
        cy = box[1] + box[3] // 2
        placed = False
        for group in groups:
            gcy = sum(b[1] + b[3] // 2 for _, b in group) / len(group)
            if abs(cy - gcy) <= y_tolerance:
                group.append((text, box))
                placed = True
                break
        if not placed:
            groups.append([(text, box)])

    lines: list[tuple[str, tuple[int, int, int, int]]] = []
    for group in groups:
        group.sort(key=lambda item: item[1][0])
        merged_text = " ".join(t.strip() for t, _ in group if t.strip())
        x0 = min(b[0] for _, b in group)
        y0 = min(b[1] for _, b in group)
        x1 = max(b[0] + b[2] for _, b in group)
        y1 = max(b[1] + b[3] for _, b in group)
        lines.append((merged_text, (x0, y0, x1 - x0, y1 - y0)))
    return lines


def _compare(lhs: float, spec: Any) -> bool:
    if isinstance(spec, (int, float)):
        return lhs == spec
    if isinstance(spec, dict):
        op_name = spec.get("op", "==")
        if op_name not in OPS:
            raise ValueError(f"Unsupported comparison operator: {op_name!r}")
        return bool(OPS[op_name](lhs, float(spec["value"])))
    raise ValueError(f"Invalid comparison spec: {spec!r}")


def _agg_values(spec: Any, attachment: AttachmentInfo, field_name: str = "tier") -> list[float]:
    subset = spec.get("stats") if isinstance(spec, dict) else None
    entries = attachment.stats.values()
    if subset is not None:
        allowed = set(subset)
        entries = [e for e in entries if e.stat in allowed]
    return [float(getattr(e, field_name)) for e in entries]


def evaluate_condition(cond: dict[str, Any], attachment: AttachmentInfo) -> bool:
    """Evaluate a JSON rule condition node against a parsed `AttachmentInfo`."""
    if not isinstance(cond, dict):
        raise ValueError(f"Condition must be a dict, got {type(cond).__name__}")

    results: list[bool] = []
    for key, val in cond.items():
        if key == "name":
            continue
        if key == "all":
            results.append(all(evaluate_condition(sub, attachment) for sub in val))
        elif key == "any":
            results.append(any(evaluate_condition(sub, attachment) for sub in val))
        elif key == "not":
            results.append(not evaluate_condition(val, attachment))
        elif key == "stat_count":
            results.append(_compare(len(attachment.stats), val))
        elif key == "has_all":
            results.append(all(s in attachment.stats for s in val))
        elif key == "has_any":
            results.append(any(s in attachment.stats for s in val))
        elif key == "has_none":
            results.append(all(s not in attachment.stats for s in val))
        elif key == "stat_group_count":
            target = set(val.get("stats") or [])
            count = sum(1 for s in attachment.stats if s in target)
            results.append(_compare(count, val))
        elif key in ("stat_base_tier", "stat_tier"):
            stat_key = val["stat"]
            entry = attachment.stats.get(stat_key)
            results.append(entry is not None and _compare(entry.base_tier, val))
        elif key == "stat_boost_tier":
            stat_key = val["stat"]
            entry = attachment.stats.get(stat_key)
            results.append(entry is not None and _compare(entry.boost_tier, val))
        elif key == "stat_boost_pct":
            stat_key = val["stat"]
            entry = attachment.stats.get(stat_key)
            results.append(entry is not None and _compare(entry.boost_pct, val))
        elif key in ("base_tier_sum", "tier_sum"):
            vals = _agg_values(val, attachment, "base_tier")
            results.append(bool(vals) and _compare(sum(vals), val))
        elif key in ("base_tier_avg", "tier_avg"):
            vals = _agg_values(val, attachment, "base_tier")
            results.append(bool(vals) and _compare(sum(vals) / len(vals), val))
        elif key in ("base_tier_min", "tier_min"):
            vals = _agg_values(val, attachment, "base_tier")
            results.append(bool(vals) and _compare(min(vals), val))
        elif key in ("base_tier_max", "tier_max"):
            vals = _agg_values(val, attachment, "base_tier")
            results.append(bool(vals) and _compare(max(vals), val))
        elif key == "boost_tier_sum":
            vals = _agg_values(val, attachment, "boost_tier")
            results.append(bool(vals) and _compare(sum(vals), val))
        elif key == "boost_tier_avg":
            vals = _agg_values(val, attachment, "boost_tier")
            results.append(bool(vals) and _compare(sum(vals) / len(vals), val))
        elif key == "boost_tier_min":
            vals = _agg_values(val, attachment, "boost_tier")
            results.append(bool(vals) and _compare(min(vals), val))
        elif key == "boost_tier_max":
            vals = _agg_values(val, attachment, "boost_tier")
            results.append(bool(vals) and _compare(max(vals), val))
        elif key == "calibrated":
            results.append(attachment.calibrated == bool(val))
        elif key == "rarity":
            allowed = [val] if isinstance(val, str) else list(val)
            results.append(attachment.rarity in allowed)
        elif key == "set_effect":
            allowed = [val] if isinstance(val, str) else list(val)
            results.append(attachment.set_effect in allowed)
        else:
            raise ValueError(f"Unknown condition key: {key!r}")

    return all(results) if results else False


def evaluate_attachment(attachment: AttachmentInfo, policy: Policy) -> Decision:
    """Apply fail-safe checks, keep rules, and dismantle rules to an attachment."""
    if not attachment.valid:
        return Decision(dismantle=False, reason=f"parse_error:{attachment.parse_error}")
    if policy.skip_calibrated and attachment.calibrated:
        return Decision(dismantle=False, reason="calibrated_skipped")
    for rule in policy.keep_rules:
        if evaluate_condition(rule, attachment):
            name = rule.get("name") or "unnamed_keep"
            return Decision(dismantle=False, reason=f"keep_rule:{name}", rule_name=name)
    for rule in policy.dismantle_rules:
        if evaluate_condition(rule, attachment):
            name = rule.get("name") or "unnamed_dismantle"
            return Decision(dismantle=True, reason=f"dismantle_rule:{name}", rule_name=name)
    return Decision(dismantle=False, reason="no_rule_matched")


def _parse_optional_negative_int(raw: Any, field_name: str = "") -> int | None:
    if raw is None or isinstance(raw, bool):
        return None
    text = str(raw).strip()
    if not text or (text.startswith("{") and text.endswith("}")):
        return None
    val = int(text)
    if val >= 0:
        label = field_name or "threshold"
        raise ValueError(f"{label} must be a negative integer (< 0), got {val}")
    return val


_LIMIT_STAT_KEYS = ("atk", "atk_pct", "crit", "crit_dmg", "hp", "hp_pct", "def", "def_pct")

_LIMIT_RULE_TEMPLATES = {
    "zh_cn": ("四属 <= {n}", "三属 <= {n}", "{label} <= {n}"),
    "zh_tw": ("四屬 <= {n}", "三屬 <= {n}", "{label} <= {n}"),
    "en_us": ("4s <= {n}", "3s <= {n}", "{label} <= {n}"),
}

_RULE_NAME_MAP: dict[str, dict[str, str]] = {
    "无任何加成类词条": {"zh_cn": "无加成词条", "zh_tw": "無加成詞條", "en_us": "No % Boost"},
    "不含任何加成类词条": {"zh_cn": "无加成词条", "zh_tw": "無加成詞條", "en_us": "No % Boost"},
    "四输出枪口保护": {"zh_cn": "四输出保护", "zh_tw": "四輸出保護", "en_us": "4-DPS Keep"},
    "三输出套装保护": {"zh_cn": "三输出保护", "zh_tw": "三輸出保護", "en_us": "3-DPS Keep"},
}

_POTENTIAL_RULE_RE = re.compile(r"^(三|四)词条(低|中)潜力组合（\d+组）$")
_POTENTIAL_RULE_LABELS: dict[tuple[str, str], dict[str, str]] = {
    ("三", "低"): {"zh_cn": "三属低潜力", "zh_tw": "三屬低潛力", "en_us": "3s Low Potential"},
    ("三", "中"): {"zh_cn": "三属中潜力", "zh_tw": "三屬中潛力", "en_us": "3s Med Potential"},
    ("四", "低"): {"zh_cn": "四属低潜力", "zh_tw": "四屬低潛力", "en_us": "4s Low Potential"},
    ("四", "中"): {"zh_cn": "四属中潜力", "zh_tw": "四屬中潛力", "en_us": "4s Med Potential"},
}


def format_rule_name(name: str, locale: str = "zh_cn") -> str:
    """Shorten built-in preset/generated rule names for compact localized UI logs."""
    loc = _normalize_locale(locale)
    entry = _RULE_NAME_MAP.get(name)
    if entry is not None:
        return entry[loc]
    match = _POTENTIAL_RULE_RE.match(name)
    if match is not None:
        return _POTENTIAL_RULE_LABELS[(match.group(1), match.group(2))][loc]
    return name


def build_policy(
    attach_cfg: dict[str, Any],
    base_dir: Path | str | None = None,
    locale: str = "zh_cn",
) -> Policy:
    """Build a `Policy` from pipeline node `attach` config and optional custom JSON."""
    loc = _normalize_locale(locale)
    four_tpl, three_tpl, stat_tpl = _LIMIT_RULE_TEMPLATES[loc]
    stat_labels = _SHORT_STAT_LABELS_BY_LOCALE[loc]
    stat_tiers = load_stat_tiers(base_dir)
    preset_data = load_preset_rules(base_dir)

    presets_map: dict[str, dict[str, Any]] = preset_data.get("presets") or {}
    keep_presets_map: dict[str, list[dict[str, Any]]] = preset_data.get("keep_presets") or {}

    keep_rules: list[dict[str, Any]] = []
    if attach_cfg.get("protect_god_rolls", True):
        keep_rules.extend(keep_presets_map.get("protect_god_rolls") or [])

    use_builtin = bool(attach_cfg.get("use_builtin_rules", True))
    merge_limits = bool(attach_cfg.get("merge_base_tier_limits", False))
    base_tier_limit_rules: list[dict[str, Any]] = []

    if use_builtin or merge_limits:
        four_sum = _parse_optional_negative_int(attach_cfg.get("limit_four_stat_sum"), "limit_four_stat_sum")
        if four_sum is not None:
            base_tier_limit_rules.append(
                {
                    "name": four_tpl.format(n=four_sum),
                    "all": [
                        {"stat_count": 4},
                        {"base_tier_sum": {"op": "<=", "value": four_sum}},
                    ],
                }
            )

        three_sum = _parse_optional_negative_int(attach_cfg.get("limit_three_stat_sum"), "limit_three_stat_sum")
        if three_sum is not None:
            base_tier_limit_rules.append(
                {
                    "name": three_tpl.format(n=three_sum),
                    "all": [
                        {"stat_count": 3},
                        {"base_tier_sum": {"op": "<=", "value": three_sum}},
                    ],
                }
            )

        for stat_key in _LIMIT_STAT_KEYS:
            label = stat_labels[stat_key]
            limit_val = _parse_optional_negative_int(attach_cfg.get(f"limit_{stat_key}"), f"limit_{stat_key}")
            if limit_val is not None:
                base_tier_limit_rules.append(
                    {
                        "name": stat_tpl.format(label=label, n=limit_val),
                        "stat_base_tier": {"stat": stat_key, "op": "<=", "value": limit_val},
                    }
                )

    dismantle_rules: list[dict[str, Any]] = list(base_tier_limit_rules)

    if use_builtin:
        selected_presets = attach_cfg.get("presets") or {}
        enabled_ids: list[str] = []
        if isinstance(selected_presets, dict):
            for preset_id, enabled in selected_presets.items():
                if enabled and preset_id in presets_map:
                    enabled_ids.append(preset_id)
        elif isinstance(selected_presets, list):
            for preset_id in selected_presets:
                if preset_id in presets_map:
                    enabled_ids.append(preset_id)
        # Also support flat `preset_<id>: true` attach keys so PI V2 switch/checkbox
        # pipeline_override shallow-merging preserves multiple enabled presets.
        for key, enabled in attach_cfg.items():
            if key.startswith("preset_") and enabled:
                preset_id = key[len("preset_"):]
                if preset_id in presets_map and preset_id not in enabled_ids:
                    enabled_ids.append(preset_id)
        for preset_id in enabled_ids:
            dismantle_rules.append(presets_map[preset_id])

    skip_calibrated = bool(attach_cfg.get("skip_calibrated", True))
    skip_calibrated_overridden = False

    if attach_cfg.get("use_custom_rules"):
        raw_path = (attach_cfg.get("custom_rules_path") or "").strip()
        if raw_path:
            custom_path = Path(raw_path)
            if not custom_path.is_file():
                candidates = [
                    Path("assets") / custom_path,
                    Path(__file__).resolve().parents[2] / "assets" / custom_path,
                ]
                resolved = next((c for c in candidates if c.is_file()), None)
                if resolved is not None:
                    custom_path = resolved
                else:
                    raise FileNotFoundError(f"Custom attachment rules file not found: {raw_path}")
            custom = json.loads(custom_path.read_text(encoding="utf-8-sig"))
            mode = (custom.get("mode") or "merge").strip().lower()
            if "skip_calibrated" in custom:
                skip_calibrated = bool(custom["skip_calibrated"])
                skip_calibrated_overridden = True
            if mode == "replace":
                keep_rules = list(custom.get("keep_rules") or [])
                dismantle_rules = list(custom.get("dismantle_rules") or [])
                if merge_limits:
                    dismantle_rules.extend(base_tier_limit_rules)
            else:
                keep_rules.extend(custom.get("keep_rules") or [])
                dismantle_rules.extend(custom.get("dismantle_rules") or [])

    return Policy(
        stat_tiers=stat_tiers,
        keep_rules=keep_rules,
        dismantle_rules=dismantle_rules,
        skip_calibrated=skip_calibrated,
        skip_calibrated_overridden=skip_calibrated_overridden,
    )
