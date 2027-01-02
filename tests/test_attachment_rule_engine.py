import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "agent"))

from attachment_filter.rule_engine import (  # noqa: E402
    build_policy,
    evaluate_attachment,
    load_stat_tiers,
    merge_ocr_words_to_lines,
    parse_ocr_lines,
)


class TestAttachmentRuleEngine(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tiers = load_stat_tiers(ROOT / "assets" / "options" / "attachmentRules")

    def test_parse_uncalibrated_zh_cn_tw_en(self):
        att_cn = parse_ocr_lines(
            ["攻击 +24", "攻击加成 +3.8%", "暴击 +5.0%", "暴击伤害 +4.5%"],
            self.tiers,
        )
        self.assertTrue(att_cn.valid)
        self.assertFalse(att_cn.calibrated)
        self.assertEqual(att_cn.stats["atk"].tier, 0)
        self.assertEqual(att_cn.stats["atk_pct"].tier, 0)
        self.assertEqual(att_cn.stats["crit"].tier, 0)
        self.assertEqual(att_cn.stats["crit_dmg"].tier, -1)

        att_tw = parse_ocr_lines(
            ["攻擊 +17", "防禦 +10", "生命 +38"],
            self.tiers,
        )
        self.assertTrue(att_tw.valid)
        self.assertEqual(att_tw.stats["atk"].tier, -4)
        self.assertEqual(att_tw.stats["def"].tier, -3)
        self.assertEqual(att_tw.stats["hp"].tier, -4)

        att_en = parse_ocr_lines(
            ["Attack +21", "Attack Boost +3.0%", "Crit +4.0%"],
            self.tiers,
        )
        self.assertTrue(att_en.valid)
        self.assertEqual(att_en.stats["atk"].tier, -2)
        self.assertEqual(att_en.stats["atk_pct"].tier, -2)
        self.assertEqual(att_en.stats["crit"].tier, -2)

    def test_parse_calibrated_with_bar_ratios_live_samples(self):
        # Exact measurements from live MuMu screenshot cal_r0c1_wait15.png:
        # atk +60 (white_end=942 -> ratio 0.96 -> base 23, boost +160%)
        # crit_dmg +6.8% (white_end=935 -> ratio 0.904 -> base 4.5%, boost +50%)
        # atk_pct +8.9% (white_end=935 -> ratio 0.904 -> base 3.4%, boost +160%)
        # def_pct +6.3% (white_end=921 -> ratio 0.792 -> base 3.0%, boost +110%)
        att = parse_ocr_lines(
            ["攻擊 +60", "暴擊傷害 +6.8%", "攻擊加成 +8.9%", "防禦加成 +6.3%"],
            self.tiers,
            base_ratios=[120 / 125, 113 / 125, 113 / 125, 99 / 125],
            has_orange_flags=[True, True, True, True],
        )
        self.assertTrue(att.valid)
        self.assertTrue(att.calibrated)
        self.assertEqual((att.stats["atk"].base_value, att.stats["atk"].boost_pct, att.stats["atk"].base_tier, att.stats["atk"].boost_tier, att.stats["atk"].tier), (23.0, 160, -1, 16, -1))
        self.assertEqual((att.stats["crit_dmg"].base_value, att.stats["crit_dmg"].boost_pct, att.stats["crit_dmg"].base_tier, att.stats["crit_dmg"].boost_tier, att.stats["crit_dmg"].tier), (4.5, 50, -1, 5, -1))
        self.assertEqual((att.stats["atk_pct"].base_value, att.stats["atk_pct"].boost_pct, att.stats["atk_pct"].base_tier, att.stats["atk_pct"].boost_tier, att.stats["atk_pct"].tier), (3.4, 160, -1, 16, -1))
        self.assertEqual((att.stats["def_pct"].base_value, att.stats["def_pct"].boost_pct, att.stats["def_pct"].base_tier, att.stats["def_pct"].boost_tier, att.stats["def_pct"].tier), (3.0, 110, -2, 11, -2))
        self.assertIn("atk=60(base:-1,boost:+160%/+16)", att.stats["atk"].format_short())
        self.assertIn("base_sum=-5 boost_sum=+48", att.format_summary())

    def test_parse_calibrated_intermediate_base_live_atk64(self):
        # Exact measurements from live MuMu screenshot diag_atk64.png:
        # atk +64 (white_end=937 -> ratio 0.92 -> base 22, boost +190%)
        # atk_pct +7.6% (white_end=949 -> ratio 1.016 -> base 3.8%, boost +100%)
        # def_pct +5.4% (white_end=949 -> ratio 1.016 -> base 3.8%, boost +40%)
        att = parse_ocr_lines(
            ["攻擊 +64", "攻擊加成 +7.6%", "防禦加成 +5.4%"],
            self.tiers,
            base_ratios=[0.92, 1.016, 1.016],
            has_orange_flags=[True, True, True],
        )
        self.assertTrue(att.valid)
        self.assertTrue(att.calibrated)
        self.assertEqual(
            (att.stats["atk"].base_value, att.stats["atk"].base_tier, att.stats["atk"].boost_pct, att.stats["atk"].boost_tier),
            (22.0, -1, 190, 19),
        )
        self.assertEqual(
            (att.stats["atk_pct"].base_value, att.stats["atk_pct"].base_tier, att.stats["atk_pct"].boost_pct),
            (3.8, 0, 100),
        )
        self.assertEqual(
            (att.stats["def_pct"].base_value, att.stats["def_pct"].base_tier, att.stats["def_pct"].boost_pct),
            (3.8, 0, 40),
        )
        self.assertEqual(sum(s.base_tier for s in att.stats.values()), -1)

    def test_parse_calibrated_explicit_boost_text(self):
        att = parse_ocr_lines(
            ["攻擊 +36 (+50%)", "暴擊 +7.5% (+50%)", "攻擊加成 +5.7% (+50%)"],
            self.tiers,
        )
        self.assertTrue(att.valid)
        self.assertTrue(att.calibrated)
        self.assertEqual(att.stats["atk"].base_tier, 0)
        self.assertEqual(att.stats["atk"].boost_tier, 5)
        self.assertEqual(att.stats["atk"].tier, 0)

    def test_parse_calibrated_max_roll_without_bar(self):
        att = parse_ocr_lines(
            ["攻擊 +72", "暴擊 +15.0%", "暴擊傷害 +15.0%", "攻擊加成 +11.4%"],
            self.tiers,
        )
        self.assertTrue(att.valid)
        self.assertTrue(att.calibrated)
        for key in ("atk", "crit", "crit_dmg", "atk_pct"):
            self.assertEqual(att.stats[key].base_tier, 0)
            self.assertEqual(att.stats[key].boost_tier, 20)
            self.assertEqual(att.stats[key].tier, 0)

    def test_fail_safe_invalid_parse(self):
        policy = build_policy(
            {"limit_atk": "-3", "protect_god_rolls": False},
            ROOT / "assets" / "options" / "attachmentRules",
        )
        bad_count = parse_ocr_lines(["攻擊 +17", "防禦 +10"], self.tiers)
        self.assertFalse(bad_count.valid)
        dec = evaluate_attachment(bad_count, policy)
        self.assertFalse(dec.dismantle)
        self.assertTrue(dec.reason.startswith("parse_error:"))

        bad_val = parse_ocr_lines(["攻擊 +999", "防禦 +10", "生命 +38"], self.tiers)
        self.assertFalse(bad_val.valid)
        self.assertFalse(evaluate_attachment(bad_val, policy).dismantle)

    def test_ui_thresholds_and_no_boost_rule(self):
        # Test per-stat & sum calibration thresholds + blank/unreplaced placeholder handling
        policy = build_policy(
            {
                "limit_four_stat_sum": "-8",
                "limit_three_stat_sum": "-6",
                "limit_atk": "-3",
                "limit_atk_pct": "",
                "limit_crit": "{crit}",
                "limit_def": "-2",
                "preset_no_boost_stat": True,
                "protect_god_rolls": True,
                "skip_calibrated": True,
            },
            ROOT / "assets" / "options" / "attachmentRules",
        )

        # 1) 4-stat tier sum <= -8 (non-god-roll): atk(17,-4) + hp(38,-4) + def(16,0) + crit(5.0,0) = -8
        att1 = parse_ocr_lines(["攻擊 +17", "生命 +38", "防禦 +16", "暴擊 +5.0%"], self.tiers)
        self.assertTrue(evaluate_attachment(att1, policy).dismantle)

        # 2) God-roll 4-DPS muzzle with sum <= -8 should be PROTECTED by keep_rules!
        att_god = parse_ocr_lines(["攻擊 +17", "攻擊加成 +2.6%", "暴擊 +3.5%", "暴擊傷害 +3.5%"], self.tiers)
        dec_god = evaluate_attachment(att_god, policy)
        self.assertFalse(dec_god.dismantle)
        self.assertTrue(dec_god.reason.startswith("keep_rule:"))

        # 3) atk <= -3 (19 -> -3)
        att3 = parse_ocr_lines(["攻擊 +19", "生命加成 +3.8%", "暴擊 +5.0%"], self.tiers)
        self.assertTrue(evaluate_attachment(att3, policy).dismantle)

        # 4) def <= -2 (12 -> -2)
        att4 = parse_ocr_lines(["攻擊 +24", "防禦 +12", "暴擊 +5.0%"], self.tiers)
        self.assertTrue(evaluate_attachment(att4, policy).dismantle)

        # 5) 3-stat sum <= -6: hp(43,-3) + hp_pct(3.0,-2) + crit(4.5,-1) = -6
        att5 = parse_ocr_lines(["生命 +43", "生命加成 +3.0%", "暴擊 +4.5%"], self.tiers)
        self.assertTrue(evaluate_attachment(att5, policy).dismantle)

        # 6) No boost stat (no atk_pct / hp_pct / def_pct) -> DISMANTLE
        att_no_boost = parse_ocr_lines(["攻擊 +24", "暴擊 +5.0%", "防禦 +16"], self.tiers)
        dec_nb = evaluate_attachment(att_no_boost, policy)
        self.assertTrue(dec_nb.dismantle)
        self.assertEqual(dec_nb.rule_name, "不含任何加成类词条")

        # 7) Has atk_pct and high base -> KEEP (blank atk_pct & placeholder crit ignored)
        att_good = parse_ocr_lines(["攻擊 +24", "攻擊加成 +2.6%", "暴擊 +3.5%"], self.tiers)
        self.assertFalse(evaluate_attachment(att_good, policy).dismantle)

    def test_ui_thresholds_reject_non_negative_integers(self):
        for bad in ("0", "5", 0, 1):
            with self.assertRaises(ValueError):
                build_policy(
                    {"limit_atk": bad, "skip_calibrated": False},
                    ROOT / "assets" / "options" / "attachmentRules",
                )
        with self.assertRaises(ValueError):
            build_policy(
                {"limit_four_stat_sum": "0", "skip_calibrated": False},
                ROOT / "assets" / "options" / "attachmentRules",
            )

    def test_decoupled_base_tier_and_boost_rules(self):
        with tempfile.TemporaryDirectory() as tmp:
            rule_path = Path(tmp) / "custom_rules.json"
            rule_path.write_text(
                json.dumps(
                    {
                        "mode": "replace",
                        "skip_calibrated": False,
                        "dismantle_rules": [
                            {
                                "name": "low_boost_tier_atk",
                                "all": [
                                    {"calibrated": True},
                                    {"stat_boost_tier": {"stat": "atk", "op": "<", "value": 10}},
                                ],
                            },
                            {
                                "name": "low_boost_pct_crit_dmg",
                                "all": [
                                    {"calibrated": True},
                                    {"stat_boost_pct": {"stat": "crit_dmg", "op": "<", "value": 60}},
                                ],
                            },
                            {
                                "name": "low_boost_sum",
                                "all": [
                                    {"calibrated": True},
                                    {"boost_tier_sum": {"op": "<", "value": 20}},
                                ],
                            },
                        ],
                    }
                ),
                encoding="utf-8",
            )
            policy_boost = build_policy(
                {
                    "use_custom_rules": True,
                    "custom_rules_path": str(rule_path),
                },
                ROOT / "assets" / "options" / "attachmentRules",
            )
            att_high_boost = parse_ocr_lines(
                ["攻擊 +60", "暴擊傷害 +6.8%", "攻擊加成 +8.9%", "防禦加成 +6.3%"],
                self.tiers,
                base_ratios=[120 / 125, 113 / 125, 113 / 125, 99 / 125],
                has_orange_flags=[True, True, True, True],
            )
            # crit_dmg boost_pct is 50 (< 60) -> DISMANTLE by low_boost_pct_crit_dmg
            dec_hb = evaluate_attachment(att_high_boost, policy_boost)
            self.assertTrue(dec_hb.dismantle)
            self.assertEqual(dec_hb.rule_name, "low_boost_pct_crit_dmg")

            att_low_boost = parse_ocr_lines(
                ["攻擊 +36 (+50%)", "暴擊 +7.5% (+50%)", "攻擊加成 +5.7% (+50%)"],
                self.tiers,
            )
            # atk boost_tier is 5 (< 10) -> DISMANTLE by low_boost_tier_atk
            dec_lb = evaluate_attachment(att_low_boost, policy_boost)
            self.assertTrue(dec_lb.dismantle)
            self.assertEqual(dec_lb.rule_name, "low_boost_tier_atk")

            # Calibrated piece with low base_tier (base_sum=-8) and high boost (+150%)
            # atk=19 (-3) -> 48 (+150%), hp=43 (-3) -> 108 (+150%), def=12 (-2) -> 30 (+150%)
            att_low_base_high_boost = parse_ocr_lines(
                ["攻擊 +48 (+150%)", "生命 +108 (+150%)", "防禦 +30 (+150%)"],
                self.tiers,
            )
            self.assertTrue(att_low_base_high_boost.calibrated)
            self.assertEqual(sum(s.base_tier for s in att_low_base_high_boost.stats.values()), -8)
            self.assertEqual(sum(s.boost_tier for s in att_low_base_high_boost.stats.values()), 45)
            # Boost rule alone does NOT dismantle this high-boost piece
            self.assertFalse(evaluate_attachment(att_low_base_high_boost, policy_boost).dismantle)

            # UI negative Base Tier threshold catches it when skip_calibrated=False
            policy_base = build_policy(
                {"limit_three_stat_sum": "-6", "skip_calibrated": False, "protect_god_rolls": False},
                ROOT / "assets" / "options" / "attachmentRules",
            )
            self.assertTrue(evaluate_attachment(att_low_base_high_boost, policy_base).dismantle)
            # High-base calibrated piece (base_sum=-5) is KEPT
            self.assertFalse(evaluate_attachment(att_high_boost, policy_base).dismantle)

            # With skip_calibrated=True, low-base calibrated piece is skipped
            policy_skip = build_policy(
                {"limit_three_stat_sum": "-6", "skip_calibrated": True},
                ROOT / "assets" / "options" / "attachmentRules",
            )
            self.assertFalse(evaluate_attachment(att_low_base_high_boost, policy_skip).dismantle)

    def test_dropdown_options_match_stat_tiers(self):
        task_cfg = json.loads(
            (ROOT / "assets" / "tasks" / "advancedStoreroom.json").read_text(encoding="utf-8")
        )
        top_opts = task_cfg["task"][0]["option"]
        self.assertIn("精密配件启用自定义规则", top_opts)
        self.assertIn("进阶精密配件规则拆解", top_opts)
        self.assertIn("精密配件极品保护", top_opts)
        self.assertIn("精密配件跳过已精调", top_opts)
        self.assertIn("精密配件试跑模式", top_opts)

        builtin_cases = {c["name"]: c for c in task_cfg["option"]["进阶精密配件规则拆解"]["cases"]}
        self.assertEqual(
            builtin_cases["Yes"]["pipeline_override"]["AdvancedStoreroom-AttachmentFilter"]["attach"]["use_builtin_rules"],
            True,
        )
        self.assertEqual(
            builtin_cases["No"]["pipeline_override"]["AdvancedStoreroom-AttachmentFilter"]["attach"]["use_builtin_rules"],
            False,
        )
        self.assertNotIn("AdvAttachment-PrecisionGate", builtin_cases["No"]["pipeline_override"])

        custom_src = task_cfg["option"]["精密配件自定义规则来源"]
        self.assertEqual(custom_src["type"], "select")
        self.assertEqual(len(custom_src["cases"]), 3)
        custom_cases = {c["name"]: c for c in custom_src["cases"]}
        self.assertEqual(
            custom_cases["dismantle_low"]["pipeline_override"]["AdvancedStoreroom-AttachmentFilter"]["attach"]["custom_rules_path"],
            "options/attachmentRules/rules_dismantle_low.json",
        )
        self.assertEqual(
            custom_cases["dismantle_med_low"]["pipeline_override"]["AdvancedStoreroom-AttachmentFilter"]["attach"]["custom_rules_path"],
            "options/attachmentRules/rules_dismantle_med_low.json",
        )
        self.assertIn("精密配件自定义规则路径", custom_cases["custom_path"]["option"])

        custom_yes_opts = task_cfg["option"]["精密配件启用自定义规则"]["cases"][0]["option"]
        self.assertIn("精密配件自定义合并白值下限", custom_yes_opts)
        merge_opt = task_cfg["option"]["精密配件自定义合并白值下限"]
        self.assertEqual(merge_opt["type"], "switch")
        self.assertEqual(merge_opt["default_case"], "No")
        merge_cases = {c["name"]: c for c in merge_opt["cases"]}
        self.assertEqual(
            merge_cases["Yes"]["pipeline_override"]["AdvancedStoreroom-AttachmentFilter"]["attach"]["merge_base_tier_limits"],
            True,
        )
        self.assertEqual(
            merge_cases["No"]["pipeline_override"]["AdvancedStoreroom-AttachmentFilter"]["attach"]["merge_base_tier_limits"],
            False,
        )

        yes_opts = builtin_cases["Yes"]["option"]
        self.assertEqual(merge_cases["Yes"]["option"], yes_opts[:-1])
        expected = [
            ("精密配件_四属白值合计下限", "limit_four_stat_sum", None, 14, "-9"),
            ("精密配件_三属白值合计下限", "limit_three_stat_sum", None, 11, "-7"),
            ("精密配件_攻击白值下限", "limit_atk", "atk", 4, "off"),
            ("精密配件_攻击加成白值下限", "limit_atk_pct", "atk_pct", 3, "off"),
            ("精密配件_暴击白值下限", "limit_crit", "crit", 3, "off"),
            ("精密配件_暴击伤害白值下限", "limit_crit_dmg", "crit_dmg", 3, "off"),
            ("精密配件_生命白值下限", "limit_hp", "hp", 4, "off"),
            ("精密配件_生命加成白值下限", "limit_hp_pct", "hp_pct", 3, "off"),
            ("精密配件_防御白值下限", "limit_def", "def", 3, "off"),
            ("精密配件_防御加成白值下限", "limit_def_pct", "def_pct", 3, "off"),
        ]
        self.assertNotIn("精密配件白值下限", task_cfg["option"])
        merged_attach = {}
        for opt_name, attach_key, stat_key, min_mag, default_case in expected:
            self.assertIn(opt_name, yes_opts)
            opt = task_cfg["option"][opt_name]
            self.assertEqual(opt["type"], "select")
            self.assertEqual(opt["default_case"], default_case)
            cases = {c["name"]: c for c in opt["cases"]}
            self.assertEqual(len(cases), min_mag + 1)
            self.assertIn("off", cases)
            self.assertEqual(cases["off"]["label"], "$白值下限_不启用")
            self.assertEqual(
                cases["off"]["pipeline_override"]["AdvancedStoreroom-AttachmentFilter"]["attach"][attach_key],
                "",
            )
            for mag in range(1, min_mag + 1):
                name = f"-{mag}"
                self.assertIn(name, cases)
                case = cases[name]
                self.assertEqual(
                    case["pipeline_override"]["AdvancedStoreroom-AttachmentFilter"]["attach"][attach_key],
                    name,
                )
                if stat_key is not None:
                    spec = self.tiers["stats"][stat_key]
                    idx = -mag - spec["base_tier_offset"]
                    val = spec["tiers"][idx]
                    val_str = f"+{val:.1f}%" if spec["is_percent"] else f"+{int(val)}"
                    self.assertEqual(case["label"], f"<= {name} ({val_str})")
                else:
                    self.assertEqual(case["label"], f"<= {name}")
                merged_attach[attach_key] = name
        policy = build_policy(merged_attach, ROOT / "assets" / "options" / "attachmentRules")
        self.assertEqual(len(policy.dismantle_rules), len(expected))

    def test_generated_potential_rules_cover_all_105_combos(self):
        scripts_dir = str(ROOT / "scripts")
        if scripts_dir not in sys.path:
            sys.path.insert(0, scripts_dir)
        import generate_attachment_rules as gen  # noqa: E402
        from attachment_filter.rule_engine import AttachmentInfo, StatEntry  # noqa: E402

        max_base = {k: float(v["tiers"][-1]) for k, v in self.tiers["stats"].items()}
        params = gen.EvalParams()
        evals_3 = gen.evaluate_pool(gen.POOL_3, 3, max_base, params)
        evals_4 = gen.evaluate_pool(gen.POOL_4, 4, max_base, params)
        all_evals = evals_3 + evals_4
        self.assertEqual(len(evals_3), 35)
        self.assertEqual(len(evals_4), 70)

        policy_low = build_policy(
            {
                "use_builtin_rules": False,
                "use_custom_rules": True,
                "custom_rules_path": "options/attachmentRules/rules_dismantle_low.json",
                "protect_god_rolls": False,
                "skip_calibrated": True,
            },
            ROOT / "assets" / "options" / "attachmentRules",
        )
        policy_med_low = build_policy(
            {
                "use_builtin_rules": False,
                "use_custom_rules": True,
                "custom_rules_path": "options/attachmentRules/rules_dismantle_med_low.json",
                "protect_god_rolls": False,
                "skip_calibrated": True,
            },
            ROOT / "assets" / "options" / "attachmentRules",
        )

        def make_att(combo):
            stats = {
                s: StatEntry(
                    stat=s,
                    raw_value=max_base[s],
                    is_percent=bool(self.tiers["stats"][s]["is_percent"]),
                    base_value=max_base[s],
                    base_tier=0,
                    boost_pct=0,
                    boost_tier=0,
                    tier=0,
                    calibrated=False,
                )
                for s in combo
            }
            return AttachmentInfo(stats=stats)

        tier_by_combo = {}
        for ev in all_evals:
            key = frozenset(ev.combo)
            tier_by_combo[key] = ev.tier
            att = make_att(ev.combo)
            dec_low = evaluate_attachment(att, policy_low)
            dec_med_low = evaluate_attachment(att, policy_med_low)
            self.assertEqual(dec_low.dismantle, ev.tier == "LOW", f"LOW mismatch for {ev.combo}")
            self.assertEqual(
                dec_med_low.dismantle,
                ev.tier in ("LOW", "MED"),
                f"MED+LOW mismatch for {ev.combo}",
            )

        # Sanity checks on key role archetypes from specification
        self.assertEqual(tier_by_combo[frozenset(("atk", "atk_pct", "crit"))], "HIGH")
        self.assertEqual(tier_by_combo[frozenset(("hp", "hp_pct", "crit"))], "HIGH")
        self.assertEqual(tier_by_combo[frozenset(("atk_pct", "hp_pct", "def_pct"))], "HIGH")
        self.assertEqual(tier_by_combo[frozenset(("atk", "atk_pct", "hp_pct"))], "HIGH")
        self.assertEqual(tier_by_combo[frozenset(("atk", "atk_pct", "def_pct"))], "HIGH")
        self.assertEqual(tier_by_combo[frozenset(("atk", "hp", "def"))], "LOW")
        self.assertEqual(tier_by_combo[frozenset(("atk", "def", "hp_pct"))], "LOW")

        # Verify crit_dmg weighting boosts 4-stat scores over non-crit_dmg equivalents
        score_by_combo = {frozenset(ev.combo): ev.score for ev in all_evals}
        self.assertGreater(
            score_by_combo[frozenset(("atk_pct", "crit", "crit_dmg", "def_pct"))],
            score_by_combo[frozenset(("atk", "atk_pct", "crit", "def_pct"))],
        )
        self.assertGreater(
            score_by_combo[frozenset(("crit_dmg", "hp_pct", "def", "def_pct"))],
            score_by_combo[frozenset(("crit", "hp_pct", "def", "def_pct"))],
        )

        # Verify 3-stat balance is preserved and 4-stat MED count is tightened
        c3 = {t: sum(1 for ev in evals_3 if ev.tier == t) for t in ("HIGH", "MED", "LOW")}
        c4 = {t: sum(1 for ev in evals_4 if ev.tier == t) for t in ("HIGH", "MED", "LOW")}
        self.assertEqual(c3, {"HIGH": 11, "MED": 10, "LOW": 14})
        self.assertEqual(c4, {"HIGH": 10, "MED": 11, "LOW": 49})
        self.assertLessEqual(c4["MED"], 15)

        # Verify attachment docs use valid relative markdown links (no file:/// links)
        import re as _re
        link_re = _re.compile(r"\[[^\]]+\]\(([^)]+)\)")
        for doc_rel in ("docs/进阶整理仓库配件规则.md", "docs/配件词条组合潜力评测.md"):
            doc_path = ROOT / doc_rel
            doc_text = doc_path.read_text(encoding="utf-8")
            self.assertNotIn("file:///", doc_text, f"Unexpected file:/// link in {doc_rel}")
            for target in link_re.findall(doc_text):
                if target.startswith(("http://", "https://", "#")):
                    continue
                resolved = (doc_path.parent / target).resolve()
                self.assertTrue(resolved.exists(), f"Broken link {target!r} in {doc_rel} -> {resolved}")

    def test_custom_rules_merge_base_tier_limits(self):
        # Built-in rules off, custom low-potential JSON on, merge_base_tier_limits on:
        # applies BOTH custom JSON rules and limit_atk <= -3, while ignoring preset_no_boost_stat.
        policy = build_policy(
            {
                "use_builtin_rules": False,
                "use_custom_rules": True,
                "custom_rules_path": "options/attachmentRules/rules_dismantle_low.json",
                "merge_base_tier_limits": True,
                "limit_atk": "-3",
                "preset_no_boost_stat": True,
                "protect_god_rolls": False,
                "skip_calibrated": True,
            },
            ROOT / "assets" / "options" / "attachmentRules",
        )
        # HIGH-potential combo (atk+atk_pct+crit) with atk=19 (-3) -> caught by limit_atk
        att_low_atk = parse_ocr_lines(["攻擊 +19", "攻擊加成 +3.8%", "暴擊 +5.0%"], self.tiers)
        dec_atk = evaluate_attachment(att_low_atk, policy)
        self.assertTrue(dec_atk.dismantle)
        self.assertEqual(dec_atk.rule_name, "攻 <= -3")

        # HIGH-potential combo with max base -> KEEP
        att_good = parse_ocr_lines(["攻擊 +24", "攻擊加成 +3.8%", "暴擊 +5.0%"], self.tiers)
        self.assertFalse(evaluate_attachment(att_good, policy).dismantle)

        # Verify preset_no_boost_stat did NOT sneak in as a built-in rule
        self.assertNotIn("不含任何加成类词条", [r.get("name") for r in policy.dismantle_rules])

        # Verify merge_base_tier_limits also applies with mode="replace" external JSON
        with tempfile.TemporaryDirectory() as tmp:
            rule_path = Path(tmp) / "replace_rules.json"
            rule_path.write_text(
                json.dumps(
                    {
                        "mode": "replace",
                        "dismantle_rules": [
                            {"name": "only_def_flat", "has_all": ["def"]},
                        ],
                    }
                ),
                encoding="utf-8",
            )
            policy_rep_merge = build_policy(
                {
                    "use_builtin_rules": False,
                    "use_custom_rules": True,
                    "custom_rules_path": str(rule_path),
                    "merge_base_tier_limits": True,
                    "limit_atk": "-3",
                    "protect_god_rolls": False,
                },
                ROOT / "assets" / "options" / "attachmentRules",
            )
            self.assertTrue(evaluate_attachment(att_low_atk, policy_rep_merge).dismantle)

            policy_rep_no_merge = build_policy(
                {
                    "use_builtin_rules": False,
                    "use_custom_rules": True,
                    "custom_rules_path": str(rule_path),
                    "merge_base_tier_limits": False,
                    "limit_atk": "-3",
                    "protect_god_rolls": False,
                },
                ROOT / "assets" / "options" / "attachmentRules",
            )
            self.assertFalse(evaluate_attachment(att_low_atk, policy_rep_no_merge).dismantle)
            self.assertFalse(policy_rep_no_merge.skip_calibrated_overridden)

            # Verify example rules file does not silently override UI skip_calibrated switch
            example_cfg = json.loads(
                (ROOT / "assets" / "options" / "attachmentRules" / "rules.example.json").read_text(encoding="utf-8")
            )
            self.assertNotIn("skip_calibrated", example_cfg)

            # Verify custom JSON WITH explicit skip_calibrated flags override=True
            override_path = Path(tmp) / "override_skip.json"
            override_path.write_text(json.dumps({"mode": "merge", "skip_calibrated": True, "dismantle_rules": []}), encoding="utf-8")
            policy_ov = build_policy(
                {
                    "use_builtin_rules": False,
                    "use_custom_rules": True,
                    "custom_rules_path": str(override_path),
                    "skip_calibrated": False,
                },
                ROOT / "assets" / "options" / "attachmentRules",
            )
            self.assertTrue(policy_ov.skip_calibrated)
            self.assertTrue(policy_ov.skip_calibrated_overridden)

    def test_scanner_scroll_geometry_and_row_window(self):
        import numpy as np
        from attachment_filter import scanner

        cfg = scanner.DEFAULT_LAYOUT
        visible_y_top_window = (cfg["grid_y_max"] - cfg["card_size"][1]) - cfg["grid_y_min"]
        ox, _oy = cfg["grid_origin"]
        cw, _ch = cfg["card_size"]
        sx, _sy = cfg["grid_step"]
        col2_right = ox + 2 * sx + cw
        col3_left = ox + 3 * sx
        self.assertGreaterEqual(visible_y_top_window, 230)
        self.assertGreater(cfg["scroll_begin"][0], col2_right)
        self.assertLess(cfg["scroll_begin"][0], col3_left)
        self.assertGreater(cfg["scroll_release_hold"], 0)
        self.assertEqual(cfg["batch_size"], 300)
        self.assertEqual(cfg["dry_run_batch_size"], 100)
        self.assertEqual(cfg["scroll_deadzone_px"], 30)
        self.assertEqual(cfg["scroll_deadzone_max"], 60)
        self.assertNotIn("overshoot_backtrack_dy", cfg)
        self.assertNotIn("row_same_threshold", cfg)
        self.assertNotIn("grid_rows", cfg)
        self.assertFalse(hasattr(scanner, "_row_signature"))
        self.assertFalse(hasattr(scanner, "_is_recent_row"))

        # Synthetic 1280x720 BGR image with gold bottom bars at both edges of the window
        img = np.zeros((720, 1280, 3), dtype=np.uint8)
        for y_top in (cfg["grid_y_min"], cfg["grid_y_min"] + 106, cfg["grid_y_max"] - cfg["card_size"][1]):
            yb = y_top + cfg["card_size"][1]
            # Gold color in BGR: B=20, G=170, R=230
            img[yb - 4 : yb, 143 : 143 + 88] = (20, 170, 230)
        detected = scanner._detect_visible_gold_rows(img, cfg)
        self.assertEqual(
            detected,
            [cfg["grid_y_min"], cfg["grid_y_min"] + 106, cfg["grid_y_max"] - cfg["card_size"][1]],
        )

    def test_scanner_strip_registration_and_zero_inertia_drag(self):
        import numpy as np
        from attachment_filter import scanner

        cfg = dict(scanner.DEFAULT_LAYOUT)
        ox, oy = cfg["grid_origin"]
        cw, ch = cfg["card_size"]
        sx, sy = cfg["grid_step"]
        cols = cfg["grid_cols"]

        def make_virtual_frame(row_patches, y_offset):
            img = np.zeros((720, 1280, 3), dtype=np.uint8)
            for r, patch in enumerate(row_patches):
                y_top = oy + r * sy - y_offset
                if y_top + ch <= 0 or y_top >= 720:
                    continue
                for c in range(cols):
                    x = ox + c * sx
                    y1, y2 = max(0, y_top), min(720, y_top + ch)
                    img[y1:y2, x : x + cw] = patch[y1 - y_top : y2 - y_top]
                # Gold bottom bar (B=20, G=170, R=230)
                yb = y_top + ch
                if 0 < yb - 4 and yb <= 720:
                    img[yb - 4 : yb, ox : ox + cw] = (20, 170, 230)
            return img

        rng = np.random.default_rng(123)
        distinct_rows = [rng.integers(25, 235, size=(ch, cw, 3), dtype=np.uint8) for _ in range(6)]
        # 1. Distinct rows, normal 2-row shift (212 px)
        before_d = make_virtual_frame(distinct_rows, 0)
        after_d = make_virtual_frame(distinct_rows, 212)
        prev_ys = scanner._detect_visible_gold_rows(before_d, cfg)
        next_ys = scanner._detect_visible_gold_rows(after_d, cfg)
        row_adv, measured_dy, best_mae, mae_zero = scanner._estimate_row_advance(
            before_d, after_d, prev_ys, next_ys, 212.0, cfg
        )
        self.assertEqual(row_adv, 2)
        self.assertEqual(measured_dy, 212)
        self.assertLess(best_mae, 1.0)
        self.assertGreater(mae_zero, 20.0)

        # 2. 100% visually-identical consecutive rows, shifted 212 px with expected_dy=212
        same_patch = rng.integers(25, 235, size=(ch, cw, 3), dtype=np.uint8)
        identical_rows = [same_patch for _ in range(6)]
        before_i = make_virtual_frame(identical_rows, 0)
        after_i = make_virtual_frame(identical_rows, 212)
        prev_ys_i = scanner._detect_visible_gold_rows(before_i, cfg)
        next_ys_i = scanner._detect_visible_gold_rows(after_i, cfg)
        row_adv_i, measured_dy_i, best_mae_i, _ = scanner._estimate_row_advance(
            before_i, after_i, prev_ys_i, next_ys_i, 212.0, cfg
        )
        self.assertEqual(row_adv_i, 2)
        self.assertEqual(measured_dy_i, 212)
        self.assertLess(best_mae_i, 1.0)

        # 3. Bottom-of-list clamp: expected_dy=212, actual shift only 45 px
        after_clamp = make_virtual_frame(distinct_rows, 45)
        next_ys_c = scanner._detect_visible_gold_rows(after_clamp, cfg)
        self.assertEqual(prev_ys, [164, 270, 376])
        self.assertEqual(next_ys_c, [225, 331])
        row_adv_c, measured_dy_c, best_mae_c, _ = scanner._estimate_row_advance(
            before_d, after_clamp, prev_ys, next_ys_c, 212.0, cfg
        )
        self.assertEqual(row_adv_c, 1)
        self.assertEqual(measured_dy_c, 45)
        self.assertLess(best_mae_c, 1.0)

        # 4. Zero-movement end-of-list
        _, _, _, mae_zero_same = scanner._estimate_row_advance(
            before_d, before_d, prev_ys, prev_ys, 212.0, cfg
        )
        self.assertEqual(mae_zero_same, 0.0)
        self.assertLessEqual(mae_zero_same, cfg["strip_end_mae"])

        # 5. Mock controller _scroll_grid test (normal + exception safety)
        class _DummyJob:
            def wait(self):
                return self

        class _MockCtrl:
            def __init__(self, fail_on_move=None):
                self.downs = []
                self.moves = []
                self.ups = 0
                self.fail_on_move = fail_on_move

            def post_touch_down(self, x, y, contact=0, pressure=1):
                self.downs.append((x, y))
                return _DummyJob()

            def post_touch_move(self, x, y, contact=0, pressure=1):
                self.moves.append((x, y))
                if self.fail_on_move is not None and len(self.moves) == self.fail_on_move:
                    raise RuntimeError("injected move error")
                return _DummyJob()

            def post_touch_up(self, contact=0):
                self.ups += 1
                return _DummyJob()

        fast_cfg = dict(cfg, scroll_step_delay=0.0, scroll_release_hold=0.0)
        ctrl = _MockCtrl()
        scanner._scroll_grid(ctrl, fast_cfg, drag_dy=220)
        self.assertEqual(len(ctrl.downs), 1)
        self.assertEqual(len(ctrl.moves), fast_cfg["scroll_steps"] + fast_cfg["scroll_hold_ticks"])
        ex, ey = fast_cfg["scroll_begin"][0], fast_cfg["scroll_begin"][1] - 220
        for pt in ctrl.moves[-fast_cfg["scroll_hold_ticks"] :]:
            self.assertEqual(pt, (ex, ey))
        self.assertEqual(ctrl.ups, 1)

        ctrl_err = _MockCtrl(fail_on_move=3)
        with self.assertRaises(RuntimeError):
            scanner._scroll_grid(ctrl_err, fast_cfg, drag_dy=220)
        self.assertEqual(ctrl_err.ups, 1)

    def test_ui_log_formatting_and_dry_run_pause(self):
        import time
        from attachment_filter import scanner
        from attachment_filter.rule_engine import AttachmentInfo, Decision, _display_width, format_rule_name

        def char_mix(text: str) -> tuple[int, int]:
            cjk = sum(1 for ch in text if _display_width(ch) == 2)
            asc = sum(1 for ch in text if _display_width(ch) == 1)
            return (cjk, asc)

        att_4s = parse_ocr_lines(["攻擊 +23", "生命加成 +3.0%", "暴擊 +3.5%", "暴擊傷害 +4.5%"], self.tiers)
        att_3s = parse_ocr_lines(["攻擊 +19", "生命 +43", "暴擊 +4.0%"], self.tiers)
        att_cal = parse_ocr_lines(
            ["攻擊 +24", "暴擊 +5.0%", "攻擊加成 +3.8%", "暴擊傷害 +5.0%"],
            self.tiers,
            base_ratios=[1.0, 1.0, 1.0, 1.0],
            has_orange_flags=[True, True, True, True],
        )

        # zh_tw exact (CJK, ASCII) pixel-aligned layout
        s4_tw = att_4s.format_ui_summary("zh_tw")
        s3_tw = att_3s.format_ui_summary("zh_tw")
        self.assertEqual(s4_tw, "攻\u3000-1 生\uff05-2 暴\u3000-3 暴傷-1 [合計 -7]")
        self.assertEqual(s3_tw, "攻\u3000-3 生\u3000-3 暴\u3000-2 \u3000\u3000   [合計 -8]")
        self.assertEqual(char_mix(s4_tw.split("[合計")[0]), char_mix(s3_tw.split("[合計")[0]))

        # zh_cn exact (CJK, ASCII) pixel-aligned layout
        s4_cn = att_4s.format_ui_summary("zh_cn")
        s3_cn = att_3s.format_ui_summary("zh_cn")
        self.assertEqual(s4_cn, "攻\u3000-1 生\uff05-2 暴\u3000-3 暴伤-1 [合计 -7]")
        self.assertEqual(s3_cn, "攻\u3000-3 生\u3000-3 暴\u3000-2 \u3000\u3000   [合计 -8]")
        self.assertEqual(char_mix(s4_cn.split("[合计")[0]), char_mix(s3_cn.split("[合计")[0]))

        # en_us exact ASCII column alignment
        s4_en = att_4s.format_ui_summary("en_us")
        s3_en = att_3s.format_ui_summary("en_us")
        self.assertEqual(s4_en, "ATK -1 HP% -2 CRT -3 CDMG-1 [Sum -7]")
        self.assertEqual(s3_en, "ATK -3 HP  -3 CRT -2        [Sum -8]")
        self.assertEqual(char_mix(s4_en.split("[Sum")[0]), char_mix(s3_en.split("[Sum")[0]))

        # Calibrated summaries preserve exact (CJK, ASCII) 4-slot layout
        cal_tw = att_cal.format_ui_summary("zh_tw")
        cal_en = att_cal.format_ui_summary("en_us")
        self.assertEqual(char_mix(cal_tw.split("[白值")[0]), char_mix(s3_tw.split("[合計")[0]))
        self.assertIn("增幅", cal_tw)
        self.assertEqual(char_mix(cal_en.split("[Base")[0]), char_mix(s3_en.split("[Sum")[0]))
        self.assertIn("Boost", cal_en)

        # Invalid attachment UI summary per locale
        bad = AttachmentInfo(parse_error="expected 3 or 4 stats, got 1")
        self.assertEqual(bad.format_ui_summary("zh_cn"), "解析异常(expected 3 or 4 stats, got 1)")
        self.assertEqual(bad.format_ui_summary("zh_tw"), "解析異常(expected 3 or 4 stats, got 1)")
        self.assertEqual(bad.format_ui_summary("en_us"), "Parse error(expected 3 or 4 stats, got 1)")

        # Localized _format_item_log tags with EXACT (CJK, ASCII) mix before '|'
        d_tw = Decision(dismantle=True, reason="dismantle_rule:攻 <= -3", rule_name="攻 <= -3")
        d_cn = Decision(dismantle=True, reason="dismantle_rule:攻 <= -3", rule_name="攻 <= -3")
        d_en = Decision(dismantle=True, reason="dismantle_rule:ATK <= -3", rule_name="ATK <= -3")
        line_tw_dry = scanner._format_item_log(1, 0, 1, att_3s, d_tw, True, 1, 100, locale="zh_tw")
        line_tw_del = scanner._format_item_log(1, 0, 1, att_3s, d_tw, False, 1, 300, locale="zh_tw")
        line_tw_keep = scanner._format_item_log(2, 0, 2, att_3s, Decision(False, "no_rule_matched"), True, 1, 100, locale="zh_tw")
        line_tw_prot = scanner._format_item_log(3, 0, 3, att_3s, Decision(False, "keep_rule:四输出枪口保护", "四输出枪口保护"), True, 1, 100, locale="zh_tw")
        line_tw_skip = scanner._format_item_log(4, 0, 4, att_cal, Decision(False, "calibrated_skipped"), True, 1, 100, locale="zh_tw")
        line_tw_err = scanner._format_item_log(5, 0, 5, bad, Decision(False, "parse_error:bad"), True, 1, 100, locale="zh_tw")

        self.assertEqual(
            line_tw_dry,
            "[試跑   1/100] #  1 R  1C2 | 攻\u3000-3 生\u3000-3 暴\u3000-2 \u3000\u3000   [合計 -8] | 攻 <= -3",
        )
        self.assertTrue(line_tw_keep.startswith("[保留]         #  2 R  1C3 |"))
        self.assertTrue(line_tw_prot.endswith(" | 四輸出保護"))
        self.assertTrue(line_tw_skip.endswith(" | 已精調"))
        self.assertTrue(line_tw_err.endswith(" | 解析異常"))
        expected_cjk_mix = char_mix(line_tw_dry.split("|")[0])
        for line in (line_tw_del, line_tw_keep, line_tw_prot, line_tw_skip, line_tw_err):
            self.assertEqual(char_mix(line.split("|")[0]), expected_cjk_mix, f"CJK/ASCII mix mismatch: {line}")

        line_cn_dry = scanner._format_item_log(1, 0, 1, att_3s, d_cn, True, 1, 100, locale="zh_cn")
        line_cn_del = scanner._format_item_log(1, 0, 1, att_3s, d_cn, False, 1, 300, locale="zh_cn")
        line_cn_keep = scanner._format_item_log(2, 0, 2, att_3s, Decision(False, "no_rule_matched"), True, 1, 100, locale="zh_cn")
        line_cn_skip = scanner._format_item_log(4, 0, 4, att_cal, Decision(False, "calibrated_skipped"), True, 1, 100, locale="zh_cn")
        for line in (line_cn_dry, line_cn_del, line_cn_keep, line_cn_skip):
            self.assertEqual(char_mix(line.split("|")[0]), expected_cjk_mix, f"CJK/ASCII mix mismatch: {line}")

        line_en_dry = scanner._format_item_log(1, 0, 1, att_3s, d_en, True, 1, 100, locale="en_us")
        line_en_del = scanner._format_item_log(1, 0, 1, att_3s, d_en, False, 1, 300, locale="en_us")
        line_en_keep = scanner._format_item_log(2, 0, 2, att_3s, Decision(False, "no_rule_matched"), True, 1, 100, locale="en_us")
        line_en_prot = scanner._format_item_log(3, 0, 3, att_3s, Decision(False, "keep_rule:四输出枪口保护", "四输出枪口保护"), True, 1, 100, locale="en_us")
        line_en_skip = scanner._format_item_log(4, 0, 4, att_cal, Decision(False, "calibrated_skipped"), True, 1, 100, locale="en_us")
        line_en_err = scanner._format_item_log(5, 0, 5, bad, Decision(False, "parse_error:bad"), True, 1, 100, locale="en_us")
        self.assertEqual(
            line_en_dry,
            "[DRY   1/100] #  1 R  1C2 | ATK -3 HP  -3 CRT -2        [Sum -8] | ATK <= -3",
        )
        expected_en_mix = char_mix(line_en_dry.split("|")[0])
        for line in (line_en_del, line_en_keep, line_en_prot, line_en_skip, line_en_err):
            self.assertEqual(char_mix(line.split("|")[0]), expected_en_mix, f"EN mix mismatch: {line}")

        # Localized shortened built-in threshold rule names and preset/generated name mapping
        p_cn = build_policy({"limit_three_stat_sum": "-7", "limit_atk": "-3", "limit_hp_pct": "-2"}, ROOT / "assets" / "options" / "attachmentRules", locale="zh_cn")
        self.assertEqual([r["name"] for r in p_cn.dismantle_rules], ["三属 <= -7", "攻 <= -3", "生% <= -2"])
        p_tw = build_policy({"limit_three_stat_sum": "-7", "limit_atk": "-3", "limit_hp_pct": "-2"}, ROOT / "assets" / "options" / "attachmentRules", locale="zh_tw")
        self.assertEqual([r["name"] for r in p_tw.dismantle_rules], ["三屬 <= -7", "攻 <= -3", "生% <= -2"])
        p_en = build_policy({"limit_three_stat_sum": "-7", "limit_atk": "-3", "limit_hp_pct": "-2"}, ROOT / "assets" / "options" / "attachmentRules", locale="en_us")
        self.assertEqual([r["name"] for r in p_en.dismantle_rules], ["3s <= -7", "ATK <= -3", "HP% <= -2"])
        self.assertEqual(format_rule_name("无任何加成类词条", "zh_tw"), "無加成詞條")
        self.assertEqual(format_rule_name("三词条低潜力组合（10组）", "en_us"), "3s Low Potential")
        self.assertEqual(format_rule_name("四词条低潜力组合（44组）", "zh_tw"), "四屬低潛力")
        self.assertEqual(format_rule_name("四词条中潜力组合（11组）", "en_us"), "4s Med Potential")
        self.assertEqual(format_rule_name("四词条低潜力组合（99组）", "zh_cn"), "四属低潜力")
        self.assertEqual(format_rule_name("我的自訂規則", "zh_tw"), "我的自訂規則")

        # Dry-run pause & immediate stop responsiveness across all helpers
        self.assertEqual(scanner.DEFAULT_LAYOUT["dry_run_pause_sec"], 60)

        class _Tasker:
            def __init__(self, stopping):
                self.stopping = stopping

        class _Ctx:
            def __init__(self, stopping):
                self.tasker = _Tasker(stopping)

        self.assertTrue(scanner._is_stopping(_Ctx(True)))
        self.assertFalse(scanner._is_stopping(_Ctx(False)))
        t0 = time.monotonic()
        self.assertFalse(scanner._sleep_interruptible(_Ctx(True), 5.0))
        self.assertLess(time.monotonic() - t0, 0.2)
        self.assertFalse(scanner._pause_with_stop_check(_Ctx(True), 60, locale="zh_tw"))
        self.assertTrue(scanner._pause_with_stop_check(_Ctx(False), 0, locale="en_us"))

        # _scroll_grid aborts cleanly and always releases touch on stop
        class _DummyJob:
            def wait(self):
                return self

        class _StopAfterMovesCtrl:
            def __init__(self, ctx):
                self.ctx = ctx
                self.moves = 0
                self.ups = 0

            def post_touch_down(self, x, y, contact=0, pressure=1):
                return _DummyJob()

            def post_touch_move(self, x, y, contact=0, pressure=1):
                self.moves += 1
                if self.moves >= 2:
                    self.ctx.tasker.stopping = True
                return _DummyJob()

            def post_touch_up(self, contact=0):
                self.ups += 1
                return _DummyJob()

        stop_ctx = _Ctx(False)
        stop_ctrl = _StopAfterMovesCtrl(stop_ctx)
        scanner._scroll_grid(stop_ctrl, dict(scanner.DEFAULT_LAYOUT, scroll_step_delay=0.0, scroll_release_hold=0.0), drag_dy=180, context=stop_ctx)
        self.assertEqual(stop_ctrl.moves, 2)
        self.assertEqual(stop_ctrl.ups, 1)

        # _wait_for_detail_bars and _wait_for_grid_settle return immediately on stop
        self.assertEqual(scanner._wait_for_detail_bars(stop_ctrl, scanner.DEFAULT_LAYOUT, context=_Ctx(True)), (None, []))
        self.assertIsNone(scanner._wait_for_grid_settle(stop_ctrl, scanner.DEFAULT_LAYOUT, context=_Ctx(True)))

        # Safety invariant: recognitions NEVER hit in dry-run (for HasBatch) or while stopping
        old_dry, old_sel, old_done = scanner._STATE["dry_run"], scanner._STATE["batch_selected"], scanner._STATE["done_scanning"]
        try:
            scanner._STATE["dry_run"] = True
            scanner._STATE["batch_selected"] = 300
            scanner._STATE["done_scanning"] = False
            self.assertIsNone(scanner.AdvancedAttachmentHasBatch().analyze(None, None).box)
            scanner._STATE["dry_run"] = False
            self.assertIsNone(scanner.AdvancedAttachmentHasBatch().analyze(_Ctx(True), None).box)
            self.assertIsNone(scanner.AdvancedAttachmentContinue().analyze(_Ctx(True), None).box)
        finally:
            scanner._STATE["dry_run"] = old_dry
            scanner._STATE["batch_selected"] = old_sel
            scanner._STATE["done_scanning"] = old_done

    def test_merge_ocr_words_to_lines(self):
        words = [
            ("+60", (1150, 300, 50, 20)),
            ("攻擊", (820, 302, 48, 20)),
            ("暴擊傷害", (820, 348, 90, 20)),
            ("+6.8%", (1140, 347, 60, 20)),
        ]
        merged = merge_ocr_words_to_lines(words)
        self.assertEqual([t for t, _ in merged], ["攻擊 +60", "暴擊傷害 +6.8%"])

    def test_post_disassembly_transitions_require_ocr_screen_verification(self):
        base_path = ROOT / "assets" / "resource" / "base" / "pipeline" / "public" / "organizeStoreroom" / "advancedWeaponAttachments.json"
        en_path = ROOT / "assets" / "resource" / "resource_en" / "pipeline" / "public" / "organizeStoreroom" / "advancedWeaponAttachments.json"
        tw_path = ROOT / "assets" / "resource" / "resource_zh_tw" / "pipeline" / "_auto_zh_tw_ocr.json"

        base_cfg = json.loads(base_path.read_text(encoding="utf-8"))
        en_cfg = json.loads(en_path.read_text(encoding="utf-8"))
        tw_cfg = json.loads(tw_path.read_text(encoding="utf-8"))

        self.assertEqual(base_cfg["AdvAttachment-ClickDisassemble"]["post_wait_freezes"], 2000)
        self.assertEqual(base_cfg["AdvAttachment-ClickDisassemble"]["target_offset"], [20, 8, -40, -16])
        self.assertEqual(base_cfg["AdvAttachment-LowClickDisassemble"]["target_offset"], [20, 8, -40, -16])
        allowed_ocr_targets = {
            "AdvAttachment-ConfirmDisassemble",
            "AdvAttachment-CloseResult",
            "AdvAttachment-ResultClosed",
            "AdvAttachment-Empty",
        }
        for node_name in ("AdvAttachment-ClickDisassemble", "AdvAttachment-ConfirmBtn", "AdvAttachment-CloseResult"):
            next_nodes = base_cfg[node_name]["next"]
            self.assertNotIn("AdvAttachment-ScanBatch", next_nodes, f"{node_name} must not jump directly to ScanBatch")
            self.assertNotIn("AdvAttachment-Continue", next_nodes, f"{node_name} must not jump directly to Continue")
            self.assertNotIn("AdvAttachment-Exit", next_nodes, f"{node_name} must not jump directly to Exit")
            for target in next_nodes:
                self.assertIn(target, allowed_ocr_targets, f"Unexpected target {target!r} from {node_name}")
                self.assertEqual(base_cfg[target]["recognition"], "OCR")

        result_closed = base_cfg["AdvAttachment-ResultClosed"]
        self.assertEqual(result_closed["recognition"], "OCR")
        self.assertEqual(result_closed["expected"], "请选择要拆解的道具")
        self.assertEqual(
            result_closed["next"],
            ["AdvAttachment-Empty", "AdvAttachment-Continue", "AdvAttachment-Exit"],
        )
        self.assertEqual(en_cfg["AdvAttachment-ResultClosed"]["expected"], "Select items to disassemble")
        self.assertEqual(tw_cfg["AdvAttachment-ResultClosed"]["expected"], "請選擇要拆解的道具")

    def test_multi_batch_resume_skip_rows_and_reset(self):
        from attachment_filter import scanner  # noqa: E402

        # Batch 1: 360 retained cards across 6 cols = 60 full rows -> skip 59 (1-row overlap)
        self.assertEqual(scanner._compute_next_resume_skip_rows(0, 360, 6), 59)
        # Batch 2: 59*6 + 186 = 540 retained = 90 full rows -> skip 89 (no double-counting)
        self.assertEqual(scanner._compute_next_resume_skip_rows(59, 186, 6), 89)
        # Small retained count clamps to 0
        self.assertEqual(scanner._compute_next_resume_skip_rows(0, 3, 6), 0)
        self.assertEqual(scanner._compute_next_resume_skip_rows(0, 10, 0), 0)

        for loc in ("zh_cn", "zh_tw", "en_us"):
            self.assertIn("resume_batch", scanner._UI_TEXTS[loc])

        scanner._STATE["batch_number"] = 3
        scanner._STATE["resume_skip_rows"] = 42
        scanner._reset_state()
        self.assertEqual(scanner._STATE["batch_number"], 1)
        self.assertEqual(scanner._STATE["resume_skip_rows"], 0)


if __name__ == "__main__":
    unittest.main()
