"""Evaluate all 105 legal GFL2 weapon attachment substat combinations and generate JSON dismantle rules.

Pure Python standard library only. Reads `assets/options/attachmentRules/statTiers.json`,
scores every 3-stat (35) and 4-stat (70) combination against GFL2 damage and Combat
Effectiveness formulas across multiple role archetypes, and outputs:
- `assets/options/attachmentRules/rules_dismantle_low.json` (Low-potential junk only)
- `assets/options/attachmentRules/rules_dismantle_med_low.json` (Medium + Low-potential)
- `docs/配件词条组合潜力评测.md` (methodology, parameters, and full 105-combo tables)
"""

from __future__ import annotations

import argparse
import itertools
import json
import os
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_STAT_TIERS = REPO_ROOT / "assets" / "options" / "attachmentRules" / "statTiers.json"
DEFAULT_OUT_LOW = REPO_ROOT / "assets" / "options" / "attachmentRules" / "rules_dismantle_low.json"
DEFAULT_OUT_MED_LOW = REPO_ROOT / "assets" / "options" / "attachmentRules" / "rules_dismantle_med_low.json"
DEFAULT_OUT_DOC = REPO_ROOT / "docs" / "配件词条组合潜力评测.md"

POOL_3 = ("atk", "atk_pct", "crit", "hp", "hp_pct", "def", "def_pct")
POOL_4 = ("atk", "atk_pct", "crit", "crit_dmg", "hp", "hp_pct", "def", "def_pct")

PCT_STATS = frozenset({"atk_pct", "hp_pct", "def_pct"})
FLAT_TO_PCT = {"atk": "atk_pct", "hp": "hp_pct", "def": "def_pct"}

STAT_LABELS_ZH = {
    "atk": "攻",
    "atk_pct": "攻%",
    "crit": "暴",
    "crit_dmg": "暴傷",
    "hp": "生",
    "hp_pct": "生%",
    "def": "防",
    "def_pct": "防%",
}


@dataclass(frozen=True)
class EvalParams:
    atk_base: float = 1950.0
    atk_pct_base: float = 0.45
    hp_base: float = 7500.0
    hp_pct_base: float = 0.30
    def_base: float = 650.0
    def_pct_base: float = 0.20
    crit_base: float = 0.65
    cdmg_base: float = 1.40
    cdmg_weight: float = 1.6
    enemy_def: float = 1200.0
    calib_scale: float = 3.0
    high_threshold: float = 82.0
    med_threshold: float = 46.0
    med_threshold_4: float = 60.0
    orphan_penalty: float = 0.12
    no_cdmg_penalty_4: float = 0.22


@dataclass(frozen=True)
class Archetype:
    name: str
    req_3: frozenset[str] | None
    req_4: frozenset[str]
    useful_3: frozenset[str]
    useful_4: frozenset[str]
    metric_key: str
    strict_subset: bool = False


ARCHETYPES: tuple[Archetype, ...] = (
    Archetype(
        name="攻向DPS",
        req_3=frozenset({"atk_pct"}),
        req_4=frozenset({"atk_pct"}),
        useful_3=frozenset({"atk", "atk_pct", "crit"}),
        useful_4=frozenset({"atk", "atk_pct", "crit", "crit_dmg"}),
        metric_key="dps_std",
    ),
    Archetype(
        name="溢暴DPS",
        req_3=frozenset({"atk", "atk_pct"}),
        req_4=frozenset({"atk", "atk_pct", "crit_dmg"}),
        useful_3=frozenset({"atk", "atk_pct", "hp_pct", "def_pct"}),
        useful_4=frozenset({"atk", "atk_pct", "crit_dmg", "hp_pct", "def_pct"}),
        metric_key="dps_cc",
    ),
    Archetype(
        name="生向暴擊",
        req_3=frozenset({"hp", "hp_pct"}),
        req_4=frozenset({"hp", "hp_pct"}),
        useful_3=frozenset({"hp", "hp_pct", "crit"}),
        useful_4=frozenset({"hp", "hp_pct", "crit", "crit_dmg"}),
        metric_key="hpc",
    ),
    Archetype(
        name="生向輔助",
        req_3=frozenset({"hp", "hp_pct"}),
        req_4=frozenset({"hp", "hp_pct"}),
        useful_3=frozenset({"hp", "hp_pct", "def_pct", "atk_pct"}),
        useful_4=frozenset({"hp", "hp_pct", "def_pct", "atk_pct"}),
        metric_key="hp_sup",
    ),
    Archetype(
        name="雙生雙防",
        req_3=None,
        req_4=frozenset({"hp", "hp_pct", "def", "def_pct"}),
        useful_3=frozenset(),
        useful_4=frozenset({"hp", "hp_pct", "def", "def_pct"}),
        metric_key="hp_sup",
    ),
    Archetype(
        name="防向暴擊",
        req_3=frozenset({"def", "def_pct"}),
        req_4=frozenset({"def", "def_pct"}),
        useful_3=frozenset({"def", "def_pct", "crit"}),
        useful_4=frozenset({"def", "def_pct", "crit", "crit_dmg"}),
        metric_key="dfc",
    ),
    Archetype(
        name="防向坦轉",
        req_3=frozenset({"def", "def_pct"}),
        req_4=frozenset({"def", "def_pct"}),
        useful_3=frozenset({"def", "def_pct", "hp_pct", "atk_pct"}),
        useful_4=frozenset({"def", "def_pct", "hp_pct", "atk_pct"}),
        metric_key="def_tank",
    ),
    Archetype(
        name="效能三%",
        req_3=frozenset({"atk_pct", "hp_pct", "def_pct"}),
        req_4=frozenset({"atk_pct", "hp_pct", "def_pct"}),
        useful_3=frozenset({"atk_pct", "hp_pct", "def_pct"}),
        useful_4=frozenset({"atk_pct", "hp_pct", "def_pct", "crit", "crit_dmg"}),
        metric_key="ce",
        strict_subset=True,
    ),
    Archetype(
        name="效能混搭",
        req_3=frozenset({"atk_pct", "hp_pct", "crit"}),
        req_4=frozenset({"atk_pct", "hp_pct", "crit", "crit_dmg"}),
        useful_3=frozenset({"atk_pct", "hp_pct", "crit"}),
        useful_4=frozenset({"atk_pct", "hp_pct", "crit", "crit_dmg"}),
        metric_key="ce",
        strict_subset=True,
    ),
)


@dataclass
class ComboEval:
    combo: tuple[str, ...]
    stat_count: int
    tier: str  # "HIGH" | "MED" | "LOW"
    score: float
    archetype: str
    coherence: int
    orphan_flats: int
    metrics: dict[str, float]


def _apply_stats(
    combo: tuple[str, ...],
    max_base: dict[str, float],
    params: EvalParams,
    crit_override: float | None = None,
    cdmg_override: float | None = None,
) -> tuple[float, float, float, float, float, float, float]:
    d = {k: max_base[k] * params.calib_scale for k in combo}
    atk = (params.atk_base + d.get("atk", 0.0)) * (1.0 + params.atk_pct_base + d.get("atk_pct", 0.0) / 100.0)
    hp = (params.hp_base + d.get("hp", 0.0)) * (1.0 + params.hp_pct_base + d.get("hp_pct", 0.0) / 100.0)
    df = (params.def_base + d.get("def", 0.0)) * (1.0 + params.def_pct_base + d.get("def_pct", 0.0) / 100.0)
    c_base = params.crit_base if crit_override is None else crit_override
    cd_base = params.cdmg_base if cdmg_override is None else cdmg_override
    crit = min(1.0, c_base + d.get("crit", 0.0) / 100.0)
    cdmg = cd_base + (d.get("crit_dmg", 0.0) * params.cdmg_weight) / 100.0
    crit_raw = c_base * 100.0 + d.get("crit", 0.0)
    cdmg_raw = cd_base * 100.0 + d.get("crit_dmg", 0.0)
    return atk, hp, df, crit, cdmg, crit_raw, cdmg_raw


def compute_raw_metrics(
    combo: tuple[str, ...],
    max_base: dict[str, float],
    params: EvalParams,
) -> dict[str, float]:
    atk0, hp0, df0, c0, cd0, cr0, cdr0 = _apply_stats((), max_base, params)
    atk, hp, df, c, cd, cr, cdr = _apply_stats(combo, max_base, params)

    dps0 = atk0 * (atk0 / (atk0 + params.enemy_def)) * (1.0 + c0 * (cd0 - 1.0))
    dps1 = atk * (atk / (atk + params.enemy_def)) * (1.0 + c * (cd - 1.0))
    dps_std = (dps1 / dps0 - 1.0) * 100.0

    # Crit-overcap DPS: crit already 100%, extra crit rate = 0; add 0.20 weight on HP%/DEF% survival.
    a0, h0, d0, _, ccd0, _, _ = _apply_stats((), max_base, params, crit_override=1.0, cdmg_override=1.50)
    a1, h1, d1, _, ccd1, _, _ = _apply_stats(combo, max_base, params, crit_override=1.0, cdmg_override=1.50)
    dps_cc_dmg = (
        (a1 * (a1 / (a1 + params.enemy_def)) * ccd1) / (a0 * (a0 / (a0 + params.enemy_def)) * ccd0) - 1.0
    ) * 100.0
    surv_bonus = ((h1 / h0 - 1.0) + (d1 / d0 - 1.0)) * 100.0 * 0.20
    dps_cc = dps_cc_dmg + surv_bonus

    # HP-scaling & Support (e.g. Springfield 6V / Suomi)
    hpc = ((hp * (1.0 + c * (cd - 1.0))) / (hp0 * (1.0 + c0 * (cd0 - 1.0))) - 1.0) * 100.0
    hp_sup = (hp / hp0 - 1.0) * 100.0 + (df / df0 - 1.0) * 100.0 * 0.35 + (atk / atk0 - 1.0) * 100.0 * 0.35

    # DEF-scaling & Tank conversion (e.g. Sabrina)
    dfc = ((df * (1.0 + c * (cd - 1.0))) / (df0 * (1.0 + c0 * (cd0 - 1.0))) - 1.0) * 100.0
    def_tank = (df / df0 - 1.0) * 100.0 + (hp / hp0 - 1.0) * 100.0 * 0.35 + (atk / atk0 - 1.0) * 100.0 * 0.35

    # Community-datamined Combat Effectiveness (CE) formula
    ce0 = (5.0 * atk0 + 4.0 * hp0 + 3.0 * df0) * (1.0 + 0.1 * cr0 + 0.2 * cdr0)
    ce1 = (5.0 * atk + 4.0 * hp + 3.0 * df) * (1.0 + 0.1 * cr + 0.2 * cdr)
    ce = (ce1 / ce0 - 1.0) * 100.0

    return {
        "dps_std": dps_std,
        "dps_cc": dps_cc,
        "hpc": hpc,
        "hp_sup": hp_sup,
        "dfc": dfc,
        "def_tank": def_tank,
        "ce": ce,
    }


def evaluate_pool(
    pool: tuple[str, ...],
    k: int,
    max_base: dict[str, float],
    params: EvalParams,
) -> list[ComboEval]:
    all_combos = list(itertools.combinations(pool, k))
    raw = {c: compute_raw_metrics(c, max_base, params) for c in all_combos}

    benches: dict[str, float] = {}
    for arch in ARCHETYPES:
        req = arch.req_3 if k == 3 else arch.req_4
        if req is None:
            continue
        useful = arch.useful_3 if k == 3 else arch.useful_4
        valid = [c for c in all_combos if req.issubset(c) and set(c).issubset(useful)]
        benches[arch.name] = max(raw[c][arch.metric_key] for c in valid) if valid else 1.0
    max_ce = max(raw[c]["ce"] for c in all_combos)

    med_th = params.med_threshold if k == 3 else params.med_threshold_4
    results: list[ComboEval] = []
    for combo in all_combos:
        s = set(combo)
        orphan_flats = sum(1 for fl, pc in FLAT_TO_PCT.items() if fl in s and pc not in s)
        if not (s & PCT_STATS):
            results.append(
                ComboEval(
                    combo=combo,
                    stat_count=k,
                    tier="LOW",
                    score=0.0,
                    archetype="無加成詞條",
                    coherence=0,
                    orphan_flats=orphan_flats,
                    metrics=raw[combo],
                )
            )
            continue

        best_score = 0.0
        best_arch = "無方向"
        best_coh = 0
        for arch in ARCHETYPES:
            req = arch.req_3 if k == 3 else arch.req_4
            if req is None or not req.issubset(s):
                continue
            useful = arch.useful_3 if k == 3 else arch.useful_4
            if arch.strict_subset and not s.issubset(useful):
                continue
            coh = len(s & useful)
            ratio = raw[combo][arch.metric_key] / benches[arch.name]
            if coh == k:
                mult = 1.0
            elif coh == k - 1:
                mult = 0.82
            else:
                mult = 0.45
            penalty = max(0.0, 1.0 - params.orphan_penalty * orphan_flats)
            cdmg_mult = max(0.0, 1.0 - params.no_cdmg_penalty_4) if (k == 4 and coh < 4 and "crit_dmg" not in s) else 1.0
            score = ratio * mult * penalty * cdmg_mult * 100.0
            if score > best_score:
                best_score = score
                best_arch = arch.name
                best_coh = coh

        # Pure multi-% pieces (zero orphan flats) have backup/CE value.
        if orphan_flats == 0 and len(s & PCT_STATS) >= 2 and best_score < med_th:
            ce_score = min(params.high_threshold - 0.1, (raw[combo]["ce"] / max_ce) * 85.0)
            if len(s & PCT_STATS) >= 3 and (k == 3 or "crit_dmg" in s):
                ce_score = max(ce_score, med_th + 14.0)
            if ce_score > best_score:
                best_score = ce_score
                best_arch = "多%效能備選"
                best_coh = k

        if best_score >= params.high_threshold:
            tier = "HIGH"
        elif best_score >= med_th:
            tier = "MED"
        else:
            tier = "LOW"

        results.append(
            ComboEval(
                combo=combo,
                stat_count=k,
                tier=tier,
                score=round(best_score, 2),
                archetype=best_arch,
                coherence=best_coh,
                orphan_flats=orphan_flats,
                metrics=raw[combo],
            )
        )

    tier_rank = {"HIGH": 2, "MED": 1, "LOW": 0}
    results.sort(key=lambda r: (-tier_rank[r.tier], -r.score, r.combo))
    return results


def _build_rule_json(
    evals_3: list[ComboEval],
    evals_4: list[ComboEval],
    include_med: bool,
    mode: str,
    skip_calibrated: str,
    keep_med_min_base_sum: int | None,
    params: EvalParams,
) -> dict[str, Any]:
    def pick(items: list[ComboEval], tier: str) -> list[list[str]]:
        return [
            list(r.combo)
            for r in items
            if r.tier == tier and (set(r.combo) & PCT_STATS)
        ]

    low_3 = pick(evals_3, "LOW")
    med_3 = pick(evals_3, "MED")
    low_4 = pick(evals_4, "LOW")
    med_4 = pick(evals_4, "MED")

    dismantle_rules: list[dict[str, Any]] = [
        {
            "name": "无任何加成类词条",
            "has_none": ["atk_pct", "hp_pct", "def_pct"],
        }
    ]
    if low_3:
        dismantle_rules.append(
            {
                "name": f"三词条低潜力组合（{len(low_3)}组）",
                "all": [
                    {"stat_count": 3},
                    {"any": [{"has_all": c} for c in low_3]},
                ],
            }
        )
    if include_med and med_3:
        dismantle_rules.append(
            {
                "name": f"三词条中潜力组合（{len(med_3)}组）",
                "all": [
                    {"stat_count": 3},
                    {"any": [{"has_all": c} for c in med_3]},
                ],
            }
        )
    if low_4:
        dismantle_rules.append(
            {
                "name": f"四词条低潜力组合（{len(low_4)}组）",
                "all": [
                    {"stat_count": 4},
                    {"any": [{"has_all": c} for c in low_4]},
                ],
            }
        )
    if include_med and med_4:
        dismantle_rules.append(
            {
                "name": f"四词条中潜力组合（{len(med_4)}组）",
                "all": [
                    {"stat_count": 4},
                    {"any": [{"has_all": c} for c in med_4]},
                ],
            }
        )

    keep_rules: list[dict[str, Any]] = []
    if include_med and keep_med_min_base_sum is not None:
        med_keep_any: list[dict[str, Any]] = []
        if med_3:
            med_keep_any.append(
                {
                    "all": [
                        {"stat_count": 3},
                        {"any": [{"has_all": c} for c in med_3]},
                    ]
                }
            )
        if med_4:
            med_keep_any.append(
                {
                    "all": [
                        {"stat_count": 4},
                        {"any": [{"has_all": c} for c in med_4]},
                    ]
                }
            )
        if med_keep_any:
            keep_rules.append(
                {
                    "name": f"高白值中潜力备选保护（base_tier_sum >= {keep_med_min_base_sum}）",
                    "all": [
                        {"base_tier_sum": {"op": ">=", "value": keep_med_min_base_sum}},
                        {"any": med_keep_any},
                    ],
                }
            )

    def count_tier(items: list[ComboEval], t: str) -> int:
        return sum(1 for r in items if r.tier == t)

    doc_label = "拆解中与低潜力词条组合" if include_med else "仅拆解低潜力垃圾词条组合"
    out: dict[str, Any] = {
        "_generated_by": "scripts/generate_attachment_rules.py",
        "_description": f"基于少女前线2伤害公式与作战效能公式评测全部 105 种合法词条组合：{doc_label}。",
        "_summary": {
            "three_stat": {t: count_tier(evals_3, t) for t in ("HIGH", "MED", "LOW")},
            "four_stat": {t: count_tier(evals_4, t) for t in ("HIGH", "MED", "LOW")},
            "high_threshold": params.high_threshold,
            "med_threshold": params.med_threshold,
            "med_threshold_4": params.med_threshold_4,
            "cdmg_weight": params.cdmg_weight,
            "no_cdmg_penalty_4": params.no_cdmg_penalty_4,
        },
        "mode": mode,
    }
    if skip_calibrated == "true":
        out["skip_calibrated"] = True
    elif skip_calibrated == "false":
        out["skip_calibrated"] = False
    out["keep_rules"] = keep_rules
    out["dismantle_rules"] = dismantle_rules
    return out


def _fmt_combo(combo: tuple[str, ...]) -> str:
    return " + ".join(STAT_LABELS_ZH[s] for s in combo)


def _tier_badge(tier: str) -> str:
    return {"HIGH": "HIGH（保留）", "MED": "MED（中）", "LOW": "LOW（低）"}[tier]


def _render_table(evals: list[ComboEval]) -> list[str]:
    lines = [
        "| 等級 | 分數 | 定位 | 連貫度 | 孤立白值 | 詞條組合 | 鍵名 | 標準DPS% | 溢暴DPS% | 生向輔助% | 防向坦轉% | 效能% |",
        "| --- | ---: | --- | :---: | :---: | --- | --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    for r in evals:
        m = r.metrics
        keys = ", ".join(r.combo)
        lines.append(
            f"| {_tier_badge(r.tier)} | {r.score:.2f} | {r.archetype} | {r.coherence}/{r.stat_count} "
            f"| {r.orphan_flats} | {_fmt_combo(r.combo)} | `{keys}` "
            f"| {m['dps_std']:.2f} | {m['dps_cc']:.2f} | {m['hp_sup']:.2f} | {m['def_tank']:.2f} | {m['ce']:.2f} |"
        )
    return lines


def _build_markdown_doc(
    evals_3: list[ComboEval],
    evals_4: list[ComboEval],
    params: EvalParams,
    out_low_rel: str,
    out_med_low_rel: str,
    script_link: str,
    low_link: str,
    med_low_link: str,
) -> str:
    c3 = {t: sum(1 for r in evals_3 if r.tier == t) for t in ("HIGH", "MED", "LOW")}
    c4 = {t: sum(1 for r in evals_4 if r.tier == t) for t in ("HIGH", "MED", "LOW")}
    lines = [
        "# 武器配件詞條組合潛力評測報告",
        "",
        f"本文件由 [generate_attachment_rules.py]({script_link}) 自動產生，窮舉《少女前線2：追放》所有合法的 **3 詞條（35 種）** 與 **4 詞條（70 種）** 共 **105 種**金色（精密級）武器配件詞條組合，並同步產生兩組拆解規則：",
        "",
        f"- **僅拆低潛力垃圾詞條**：[{Path(out_low_rel).name}]({low_link})（拆解 3 詞條 `{c3['LOW']}` 種 + 4 詞條 `{c4['LOW']}` 種）",
        f"- **拆解中與低潛力詞條**：[{Path(out_med_low_rel).name}]({med_low_link})（拆解 3 詞條 `{c3['MED'] + c3['LOW']}` 種 + 4 詞條 `{c4['MED'] + c4['LOW']}` 種）",
        "",
        "## 何謂「有潛力」與「低潛力垃圾詞條」",
        "",
        "即使綜合輸出低於「攻攻暴」，以下情形仍具備實際使用價值：",
        "",
        "1. **暴擊溢出型輸出（`溢暴DPS`）**：角色本身技能/隊友讓暴擊率接近或超過 100%，此時改搭 `生%` / `防%`（4 詞條含 `暴傷`）。",
        "2. **生命/防禦轉化與輔助型（`生向暴擊`、`生向輔助`、`防向暴擊`、`防向坦轉`、`雙生雙防`）**：例如 6 椎春田（生生暴）、索米（生/防% 護盾與治療）、賽布莉娜（防轉攻）。",
        "3. **作戰效能專用（`效能三%`、`效能混搭`、`多%效能備選`）**：純百分比/暴擊詞條組合（例如 `攻% + 生% + 防%`），用於撐高總作戰效能或泛用過渡。",
        "4. **高白值備選**：可於產生腳本加上 `--keep-med-min-base-sum`（例如 `-3`），在「拆中低」方案中自動保留高白值中潛力配件。",
        "",
        "排除上述方向後，滿足以下條件者評定為低潛力：",
        "- **不含任何 `%` 加成詞條**（`has_none: [atk_pct, hp_pct, def_pct]`）：直接記為 `0.00` 分（`LOW`）。",
        "- **方向性混亂或缺少對應 `%` 加成**：例如 `攻 + 防`、`攻 + 生 + 暴` 等包含孤立白值詞條（flat 詞條存在但缺少同方向 `%` 詞條）者，按孤立白值數量扣減連貫度係數。",
        "",
        "## 評測公式與基準參數",
        "",
        "- **標準輸出（`dps_std`）**：$\\text{ATK} \\cdot \\frac{\\text{ATK}}{\\text{ATK} + \\text{DEF}_e} \\cdot (1 + \\min(1, C)(CD - 1))$",
        "- **溢暴輸出（`dps_cc`）**：設 $C=100\\%, CD=150\\%$，計算傷害增益並加上 `0.20` 權重的 `HP%/DEF%` 生存增益。",
        "- **生命/防禦暴擊（`hpc`/`dfc`）**：對應主屬性 $\\times (1 + \\min(1, C)(CD - 1))$。",
        "- **生命輔助 / 防禦坦轉（`hp_sup`/`def_tank`）**：主屬性增益 + `0.35` 副屬性（另一生存%與攻%）增益。",
        "- **作戰效能（`ce`）**：$(5\\cdot\\text{ATK} + 4\\cdot\\text{HP} + 3\\cdot\\text{DEF})(1 + 0.1\\cdot C_{\\%} + 0.2\\cdot CD_{\\%})$",
        "- **最終分數**：$\\max_{\\text{arch}}(\\frac{\\text{metric}}{\\text{bench}_{\\text{arch}}} \\times M_{\\text{coh}} \\times (1 - p \\cdot n_{\\text{orphan}}) \\times M_{\\text{cd}} \\times 100)$，其中全連貫 $M_{\\text{coh}}=1.0$、缺 1 詞條 $0.82$、其餘 $0.45$；4 詞條（槍口）非全連貫且缺 `暴傷` 時乘以 $M_{\\text{cd}} = 1 - p_{\\text{cd}}$；傷害公式中 `暴傷` 增量乘以 `cdmg_weight` 權重（效能公式維持原始 `暴傷` 數值不重複加權）。",
        "",
        "| 參數 | 預設值 | 說明 |",
        "| --- | ---: | --- |",
        f"| `atk_base` / `atk_pct_base` | `{params.atk_base:.0f}` / `{params.atk_pct_base:.2f}` | 60 級基準攻擊面板與加成 |",
        f"| `hp_base` / `hp_pct_base` | `{params.hp_base:.0f}` / `{params.hp_pct_base:.2f}` | 60 級基準生命面板與加成 |",
        f"| `def_base` / `def_pct_base` | `{params.def_base:.0f}` / `{params.def_pct_base:.2f}` | 60 級基準防禦面板與加成 |",
        f"| `crit_base` / `cdmg_base` | `{params.crit_base:.2f}` / `{params.cdmg_base:.2f}` | 基準暴擊率與暴擊傷害 |",
        f"| `cdmg_weight` | `{params.cdmg_weight:.2f}` | 傷害公式中暴擊傷害增量權重（反映 4 詞條槍口獨占性） |",
        f"| `enemy_def` | `{params.enemy_def:.0f}` | 敵方防禦基準 |",
        f"| `calib_scale` | `{params.calib_scale:.1f}` | 滿潛力倍率（`+200%` 精調 = `3.0x` 滿白值） |",
        f"| `high_threshold` / `med_threshold` / `med_threshold_4` | `{params.high_threshold:.1f}` / `{params.med_threshold:.1f}` / `{params.med_threshold_4:.1f}` | `HIGH` / 3 詞條 `MED` / 4 詞條 `MED` 分級閾值 |",
        f"| `orphan_penalty` | `{params.orphan_penalty:.2f}` | 每條孤立白值詞條懲罰比例 |",
        f"| `no_cdmg_penalty_4` | `{params.no_cdmg_penalty_4:.2f}` | 4 詞條非全連貫且缺暴傷詞條懲罰比例 |",
        "",
        "## 分布總覽",
        "",
        "| 詞條數 | 總數 | HIGH（保留） | MED（中潛力） | LOW（低潛力） |",
        "| --- | ---: | ---: | ---: | ---: |",
        f"| 3 詞條 | {len(evals_3)} | {c3['HIGH']} | {c3['MED']} | {c3['LOW']} |",
        f"| 4 詞條（槍口） | {len(evals_4)} | {c4['HIGH']} | {c4['MED']} | {c4['LOW']} |",
        "",
        "## 3 詞條完整評測表（35 種）",
        "",
        *_render_table(evals_3),
        "",
        "## 4 詞條完整評測表（70 種）",
        "",
        *_render_table(evals_4),
        "",
        "## 重新產生規則指令",
        "",
        "```powershell",
        "# 使用預設參數重新產生",
        ".\\deps\\python\\python.exe scripts/generate_attachment_rules.py",
        "",
        "# 範例：調整分級閾值並在「拆中低」方案保留 base_tier_sum >= -3 的中潛力配件",
        ".\\deps\\python\\python.exe scripts/generate_attachment_rules.py --med-threshold 50 --med-threshold-4 62 --keep-med-min-base-sum -3",
        "",
        "# 驗證已產生檔案是否為最新",
        ".\\deps\\python\\python.exe scripts/generate_attachment_rules.py --check",
        "```",
        "",
    ]
    return "\n".join(lines)


def _write_or_check(path: Path, content: str, check: bool) -> bool:
    if check:
        if not path.is_file():
            print(f"MISSING: {path}", file=sys.stderr)
            return False
        existing = path.read_text(encoding="utf-8")
        if existing != content:
            print(f"OUT-OF-DATE: {path}", file=sys.stderr)
            return False
        return True
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8", newline="\n")
    return True


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Score all 105 GFL2 attachment stat combos and generate JSON rules.")
    parser.add_argument("--stat-tiers", type=Path, default=DEFAULT_STAT_TIERS)
    parser.add_argument("--out-low", type=Path, default=DEFAULT_OUT_LOW)
    parser.add_argument("--out-med-low", type=Path, default=DEFAULT_OUT_MED_LOW)
    parser.add_argument("--out-doc", type=Path, default=DEFAULT_OUT_DOC)
    parser.add_argument("--atk-base", type=float, default=EvalParams.atk_base)
    parser.add_argument("--atk-pct-base", type=float, default=EvalParams.atk_pct_base)
    parser.add_argument("--hp-base", type=float, default=EvalParams.hp_base)
    parser.add_argument("--hp-pct-base", type=float, default=EvalParams.hp_pct_base)
    parser.add_argument("--def-base", type=float, default=EvalParams.def_base)
    parser.add_argument("--def-pct-base", type=float, default=EvalParams.def_pct_base)
    parser.add_argument("--crit-base", type=float, default=EvalParams.crit_base)
    parser.add_argument("--cdmg-base", type=float, default=EvalParams.cdmg_base)
    parser.add_argument("--cdmg-weight", type=float, default=EvalParams.cdmg_weight)
    parser.add_argument("--enemy-def", type=float, default=EvalParams.enemy_def)
    parser.add_argument("--calib-scale", type=float, default=EvalParams.calib_scale)
    parser.add_argument("--high-threshold", type=float, default=EvalParams.high_threshold)
    parser.add_argument("--med-threshold", type=float, default=EvalParams.med_threshold)
    parser.add_argument("--med-threshold-4", type=float, default=EvalParams.med_threshold_4)
    parser.add_argument("--orphan-penalty", type=float, default=EvalParams.orphan_penalty)
    parser.add_argument("--no-cdmg-penalty-4", type=float, default=EvalParams.no_cdmg_penalty_4)
    parser.add_argument("--mode", choices=("merge", "replace"), default="merge")
    parser.add_argument("--skip-calibrated", choices=("omit", "true", "false"), default="omit")
    parser.add_argument("--keep-med-min-base-sum", type=int, default=None)
    parser.add_argument("--check", action="store_true", help="Verify generated files are up-to-date without writing.")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    tiers_cfg = json.loads(args.stat_tiers.read_text(encoding="utf-8-sig"))["stats"]
    max_base = {k: float(v["tiers"][-1]) for k, v in tiers_cfg.items()}

    params = EvalParams(
        atk_base=args.atk_base,
        atk_pct_base=args.atk_pct_base,
        hp_base=args.hp_base,
        hp_pct_base=args.hp_pct_base,
        def_base=args.def_base,
        def_pct_base=args.def_pct_base,
        crit_base=args.crit_base,
        cdmg_base=args.cdmg_base,
        cdmg_weight=args.cdmg_weight,
        enemy_def=args.enemy_def,
        calib_scale=args.calib_scale,
        high_threshold=args.high_threshold,
        med_threshold=args.med_threshold,
        med_threshold_4=args.med_threshold_4,
        orphan_penalty=args.orphan_penalty,
        no_cdmg_penalty_4=args.no_cdmg_penalty_4,
    )

    evals_3 = evaluate_pool(POOL_3, 3, max_base, params)
    evals_4 = evaluate_pool(POOL_4, 4, max_base, params)

    low_json = _build_rule_json(
        evals_3, evals_4, False, args.mode, args.skip_calibrated, args.keep_med_min_base_sum, params
    )
    med_low_json = _build_rule_json(
        evals_3, evals_4, True, args.mode, args.skip_calibrated, args.keep_med_min_base_sum, params
    )

    def rel(p: Path) -> str:
        try:
            return p.resolve().relative_to(REPO_ROOT).as_posix()
        except ValueError:
            return p.as_posix()

    doc_dir = args.out_doc.resolve().parent

    def doc_rel(p: Path) -> str:
        return Path(os.path.relpath(p.resolve(), doc_dir)).as_posix()

    doc_text = _build_markdown_doc(
        evals_3,
        evals_4,
        params,
        rel(args.out_low),
        rel(args.out_med_low),
        doc_rel(Path(__file__)),
        doc_rel(args.out_low),
        doc_rel(args.out_med_low),
    )
    low_text = json.dumps(low_json, ensure_ascii=False, indent=2) + "\n"
    med_low_text = json.dumps(med_low_json, ensure_ascii=False, indent=2) + "\n"

    ok = True
    ok &= _write_or_check(args.out_low, low_text, args.check)
    ok &= _write_or_check(args.out_med_low, med_low_text, args.check)
    ok &= _write_or_check(args.out_doc, doc_text, args.check)

    if not ok:
        return 1

    c3 = {t: sum(1 for r in evals_3 if r.tier == t) for t in ("HIGH", "MED", "LOW")}
    c4 = {t: sum(1 for r in evals_4 if r.tier == t) for t in ("HIGH", "MED", "LOW")}
    verb = "OK (up-to-date)" if args.check else "Generated"
    print(f"{verb}: 3-stat={c3}, 4-stat={c4}")
    print(f"  {args.out_low}")
    print(f"  {args.out_med_low}")
    print(f"  {args.out_doc}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
