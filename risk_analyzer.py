"""
平博 vs 竞彩 四玩法水位变化与风险概率分析引擎

覆盖：
1. 胜平负 (1X2): 去水公平概率、竞彩返还率/EV、内外盘背离/领先/共振信号
2. 让球盘 (Handicap): 平博亚盘主线变盘 + 与竞彩让球规则等价的平博让球对比（-1 -> -1.5/+0.5 等）
3. 大小球与总进球 (Totals / TTG): 平博 2.5 球与主大小球线 vs 竞彩总进球分布均值及单项 EV
4. 精确比分 (Correct Score): 平博比分公平概率 vs 竞彩比分返还率/压水度对比
5. 综合风险概率模型 (Risk Score 0~100): 识别内盘防守陷阱、热门穿盘阻力、高冷门概率区间
"""

from __future__ import annotations

from typing import Any


def devig_list(odds: list[float] | None) -> tuple[list[float] | None, float | None]:
    """乘法去水：返回 ([p1, p2, ...], payout_rate)。"""
    if not odds or any(o is None or o <= 1.0 for o in odds):
        return None, None
    inv = [1.0 / o for o in odds]
    s = sum(inv)
    if s <= 0:
        return None, None
    return [round(x / s, 4) for x in inv], round(1.0 / s, 4)


def devig_dict(odds_map: dict[str, float] | None) -> tuple[dict[str, float], float | None]:
    if not odds_map:
        return {}, None
    valid = {k: float(v) for k, v in odds_map.items() if v and float(v) > 1.0}
    if not valid:
        return {}, None
    inv_sum = sum(1.0 / v for v in valid.values())
    if inv_sum <= 0:
        return {}, None
    probs = {k: round((1.0 / v) / inv_sum, 5) for k, v in valid.items()}
    return probs, round(1.0 / inv_sum, 4)


def _ev(prob: float | None, odd: float | None) -> float | None:
    if prob is None or odd is None or odd <= 1.0:
        return None
    return round(prob * odd - 1.0, 4)


def _calc_1x2_analysis(jc: dict, pin: dict, prev_rec: dict | None, init_rec: dict | None) -> dict:
    jc_had = jc.get("had")
    pin_1x2 = pin.get("1x2")

    pin_probs, pin_payout = devig_list(pin_1x2)
    jc_probs, jc_payout = devig_list(jc_had)

    evs = None
    item_payouts = None
    if pin_probs and jc_had and len(jc_had) >= 3:
        evs = [_ev(pin_probs[i], jc_had[i]) for i in range(3)]
        item_payouts = [round(pin_probs[i] * jc_had[i], 4) for i in range(3)]

    init_jc_had = (init_rec or {}).get("jc", {}).get("had")
    prev_jc_had = (prev_rec or {}).get("jc", {}).get("had")
    init_pin_1x2 = (init_rec or {}).get("pinnacle", {}).get("1x2")
    prev_pin_1x2 = (prev_rec or {}).get("pinnacle", {}).get("1x2")

    jc_delta_init = [round(jc_had[i] - init_jc_had[i], 2) for i in range(3)] if (jc_had and init_jc_had) else None
    jc_delta_prev = [round(jc_had[i] - prev_jc_had[i], 2) for i in range(3)] if (jc_had and prev_jc_had) else None
    pin_delta_init = [round(pin_1x2[i] - init_pin_1x2[i], 3) for i in range(3)] if (pin_1x2 and init_pin_1x2) else None
    pin_delta_prev = [round(pin_1x2[i] - prev_pin_1x2[i], 3) for i in range(3)] if (pin_1x2 and prev_pin_1x2) else None

    init_pin_probs, _ = devig_list(init_pin_1x2)
    pin_prob_delta = [round((pin_probs[i] - init_pin_probs[i]) * 100.0, 2) for i in range(3)] if (pin_probs and init_pin_probs) else None

    signals: list[str] = []
    labels = ("主胜", "平局", "客胜")
    if item_payouts and jc_payout:
        for i, lbl in enumerate(labels):
            if item_payouts[i] < 0.82 and item_payouts[i] < jc_payout - 0.04:
                signals.append(f"竞彩{lbl}过度压水(返还{item_payouts[i]*100:.1f}% vs 整场{jc_payout*100:.1f}%)")
            elif item_payouts[i] >= 0.92:
                signals.append(f"竞彩{lbl}性价比保留较高(返还{item_payouts[i]*100:.1f}%)")

    if jc_delta_init and pin_delta_init:
        for i, lbl in enumerate(labels):
            if jc_delta_init[i] <= -0.08 and pin_delta_init[i] >= -0.01:
                signals.append(f"内外盘背离：竞彩{lbl}急降({jc_delta_init[i]:+.2f})而平博未跟({pin_delta_init[i]:+.3f})→防内盘防守压水")
            elif pin_prob_delta and pin_prob_delta[i] >= 2.0 and jc_delta_init[i] >= -0.02:
                signals.append(f"外盘领先：平博{lbl}概率升{pin_prob_delta[i]:+.1f}%，竞彩滞后")
            elif jc_delta_init[i] <= -0.06 and pin_delta_init[i] <= -0.05:
                signals.append(f"内外共振：平博与竞彩同步下调{lbl}")

    return {
        "jc_odds": jc_had,
        "jc_probs": jc_probs,
        "jc_payout": jc_payout,
        "pin_odds": pin_1x2,
        "pin_fair_probs": pin_probs,
        "pin_payout": pin_payout,
        "jc_ev": evs,
        "jc_item_payouts": item_payouts,
        "jc_delta_init": jc_delta_init,
        "jc_delta_prev": jc_delta_prev,
        "pin_delta_init": pin_delta_init,
        "pin_delta_prev": pin_delta_prev,
        "pin_prob_delta_pct": pin_prob_delta,
        "signals": signals,
    }


def _find_ah_line(ah_lines: list[dict], target_line: float) -> dict | None:
    return next((x for x in (ah_lines or []) if abs(x["line"] - target_line) < 1e-6), None)


def _calc_handicap_analysis(
    jc: dict,
    pin: dict,
    prev_rec: dict | None,
    init_rec: dict | None,
    series: list[dict] | None = None,
) -> dict:
    jc_hhad = jc.get("hhad")
    goal_line_str = jc.get("goal_line") or ""
    main_ah = pin.get("main_ah")
    ah_lines = pin.get("ah_lines") or []
    three_way = pin.get("three_way_handicap") or {}

    init_main_ah = (init_rec or {}).get("pinnacle", {}).get("main_ah")
    prev_main_ah = (prev_rec or {}).get("pinnacle", {}).get("main_ah")
    init_jc_hhad = (init_rec or {}).get("jc", {}).get("hhad")

    ah_movement = None
    if main_ah and init_main_ah:
        line_diff = round(main_ah["line"] - init_main_ah["line"], 2)
        home_w_diff = round(main_ah["home"] - init_main_ah["home"], 3) if line_diff == 0 else None
        away_w_diff = round(main_ah["away"] - init_main_ah["away"], 3) if line_diff == 0 else None
        ah_movement = {
            "init_line": init_main_ah["line"],
            "cur_line": main_ah["line"],
            "line_diff": line_diff,
            "home_water_diff": home_w_diff,
            "away_water_diff": away_w_diff,
        }

    # 计算与竞彩让球规则完全等价的平博公平概率：
    # 若竞彩为主 -k (如 -1): 让胜 = 主(-k-0.5), 让负 = 客(+k-0.5), 让平 = 1 - P(让胜) - P(让负)
    # 若竞彩为主 +k (如 +1): 让胜 = 主(+k-0.5), 让负 = 客(-k-0.5), 让平 = 1 - P(让胜) - P(让负)
    equiv_fair_probs = None
    equiv_source = None
    try:
        gl = int(goal_line_str)
    except ValueError:
        gl = None

    if gl is not None and gl != 0:
        if goal_line_str in three_way:
            tw_probs, _ = devig_list(three_way[goal_line_str])
            if tw_probs:
                equiv_fair_probs = tw_probs
                equiv_source = f"平博3-Way Handicap({goal_line_str})"
        if equiv_fair_probs is None:
            if gl < 0:
                k = abs(gl)
                line_win = _find_ah_line(ah_lines, -(k + 0.5))
                line_lose = _find_ah_line(ah_lines, -(k - 0.5))
                p_win = (devig_list([line_win["home"], line_win["away"]])[0] or [None])[0] if line_win else None
                p_lose = (devig_list([line_lose["home"], line_lose["away"]])[0] or [None, None])[1] if line_lose else None
            else:
                k = gl
                line_win = _find_ah_line(ah_lines, +(k - 0.5))
                line_lose = _find_ah_line(ah_lines, +(k + 0.5))
                p_win = (devig_list([line_win["home"], line_win["away"]])[0] or [None])[0] if line_win else None
                p_lose = (devig_list([line_lose["home"], line_lose["away"]])[0] or [None, None])[1] if line_lose else None

            if p_win is not None and p_lose is not None and (p_win + p_lose) < 0.999:
                p_draw = round(max(0.001, 1.0 - p_win - p_lose), 4)
                equiv_fair_probs = [round(p_win, 4), p_draw, round(p_lose, 4)]
                equiv_source = f"平博亚盘推算({-(k+0.5) if gl<0 else +(k-0.5):+g}/{-(k-0.5) if gl<0 else +(k+0.5):+g})"

    jc_hhad_probs, jc_hhad_payout = devig_list(jc_hhad)
    hhad_evs = None
    hhad_item_payouts = None
    if equiv_fair_probs and jc_hhad and len(jc_hhad) >= 3:
        hhad_evs = [_ev(equiv_fair_probs[i], jc_hhad[i]) for i in range(3)]
        hhad_item_payouts = [round(equiv_fair_probs[i] * jc_hhad[i], 4) for i in range(3)]

    jc_hhad_delta_init = [round(jc_hhad[i] - init_jc_hhad[i], 2) for i in range(3)] if (jc_hhad and init_jc_hhad) else None

    # 盘中亚盘/主客胜极值记忆（防临场最后时刻短线回吐掩盖全天主趋势）
    intraday_note = ""
    pin_1x2 = pin.get("1x2")
    if series and main_ah and pin_1x2 and len(pin_1x2) == 3:
        hist_ahs = [
            (r.get("pinnacle") or {}).get("main_ah")
            for r in series
            if isinstance((r.get("pinnacle") or {}).get("main_ah"), dict)
        ]
        hist_1x2s = [
            (r.get("pinnacle") or {}).get("1x2")
            for r in series
            if isinstance((r.get("pinnacle") or {}).get("1x2"), list) and len((r.get("pinnacle") or {}).get("1x2")) == 3
        ]
        if pin_1x2[0] <= pin_1x2[2]:
            min_line = min((x["line"] for x in hist_ahs), default=main_ah["line"])
            min_odd = min((x[0] for x in hist_1x2s), default=pin_1x2[0])
            if main_ah["line"] > min_line or (pin_1x2[0] - min_odd >= 0.07):
                intraday_note = f"盘中让球峰值：平博曾探至 主{min_line:+g} / 主胜低至{min_odd:.3f}，临场有所回吐"
        else:
            max_line = max((x["line"] for x in hist_ahs), default=main_ah["line"])
            min_odd = min((x[2] for x in hist_1x2s), default=pin_1x2[2])
            if main_ah["line"] < max_line or (pin_1x2[2] - min_odd >= 0.07):
                intraday_note = f"盘中让球峰值：平博曾探至 主{max_line:+g}(客{-max_line:+g}) / 客胜低至{min_odd:.3f}，临场有所回吐"

    signals: list[str] = []
    if hhad_item_payouts and jc_hhad_payout:
        for i, lbl in enumerate(("让胜", "让平", "让负")):
            if hhad_item_payouts[i] < 0.82:
                signals.append(f"竞彩{lbl}过度压水(单项返还{hhad_item_payouts[i]*100:.1f}%)")
            elif hhad_item_payouts[i] >= 0.92:
                signals.append(f"竞彩{lbl}返还高达{hhad_item_payouts[i]*100:.1f}%")
    if main_ah and main_ah["home"] >= 2.00 and main_ah["line"] < 0:
        signals.append(f"平博让球主盘({main_ah['line']:+g})主水偏高({main_ah['home']:.3f})，穿盘存在阻力")
    elif main_ah and main_ah["away"] >= 2.00 and main_ah["line"] > 0:
        signals.append(f"平博受让主盘({main_ah['line']:+g})客水偏高({main_ah['away']:.3f})，客穿盘有阻力")
    if ah_movement and ah_movement["line_diff"] != 0:
        signals.append(f"平博亚盘主线变盘：{ah_movement['init_line']:+g} -> {ah_movement['cur_line']:+g}")
    if intraday_note:
        signals.append(intraday_note)

    return {
        "goal_line": goal_line_str,
        "jc_hhad_odds": jc_hhad,
        "jc_hhad_payout": jc_hhad_payout,
        "jc_hhad_delta_init": jc_hhad_delta_init,
        "pin_main_ah": main_ah,
        "ah_movement": ah_movement,
        "intraday_note": intraday_note,
        "equiv_fair_probs": equiv_fair_probs,
        "equiv_source": equiv_source,
        "jc_hhad_ev": hhad_evs,
        "jc_hhad_item_payouts": hhad_item_payouts,
        "signals": signals,
    }


def _calc_totals_analysis(
    jc: dict,
    pin: dict,
    prev_rec: dict | None,
    init_rec: dict | None,
    series: list[dict] | None = None,
) -> dict:
    jc_ttg = jc.get("ttg") or {}
    ou_25 = pin.get("ou_25")
    main_ou = pin.get("main_ou")
    ou_lines = pin.get("ou_lines") or []
    exact_goals = pin.get("exact_goals") or {}

    pin_over25 = None
    if ou_25:
        probs, _ = devig_list([ou_25["over"], ou_25["under"]])
        if probs:
            pin_over25 = probs[0]

    pin_ou_summary = []
    for ln in ou_lines:
        if ln.get("line") in (1.5, 2.0, 2.25, 2.5, 2.75, 3.0, 3.5):
            ps, _ = devig_list([ln["over"], ln["under"]])
            pin_ou_summary.append({
                "line": ln["line"],
                "over": ln["over"],
                "under": ln["under"],
                "over_prob": round(ps[0] * 100.0, 1) if ps else None,
            })

    pin_eg_probs, pin_eg_payout = devig_dict(exact_goals)
    pin_exact_goals = [
        {
            "label": k,
            "odd": exact_goals[k],
            "fair_prob": round(pin_eg_probs[k] * 100.0, 1) if k in pin_eg_probs else None,
        }
        for k in sorted(exact_goals.keys(), key=lambda x: (int(x.rstrip("+")) if x.rstrip("+").isdigit() else 99, x))
    ]

    ttg_probs, ttg_payout = devig_dict(jc_ttg)
    jc_over25 = None
    jc_2_3_prob = None
    jc_mean_goals = None
    if ttg_probs:
        jc_over25 = round(sum(p for k, p in ttg_probs.items() if k in ("3球", "4球", "5球", "6球", "7+球")), 4)
        jc_2_3_prob = round(sum(p for k, p in ttg_probs.items() if k in ("2球", "3球")), 4)
        weights = {"0球": 0.0, "1球": 1.0, "2球": 2.0, "3球": 3.0, "4球": 4.0, "5球": 5.0, "6球": 6.0, "7+球": 7.4}
        jc_mean_goals = round(sum(ttg_probs[k] * weights.get(k, 0.0) for k in ttg_probs), 3)

    # 竞彩 6球 + 7+球 分注合成 6+ 赔率与单项返还率（与平博 6+ 直接精确比价）
    jc_6plus_odd = None
    jc_6plus_payout = None
    if jc_ttg.get("6球") and jc_ttg.get("7+球"):
        o6, o7 = jc_ttg["6球"], jc_ttg["7+球"]
        if o6 > 0 and o7 > 0:
            jc_6plus_odd = round(1.0 / (1.0 / o6 + 1.0 / o7), 2)
            if "6+" in pin_eg_probs:
                jc_6plus_payout = round(pin_eg_probs["6+"] * jc_6plus_odd, 4)

    init_main_ou = (init_rec or {}).get("pinnacle", {}).get("main_ou")
    init_ou25 = (init_rec or {}).get("pinnacle", {}).get("ou_25")
    init_ttg = (init_rec or {}).get("jc", {}).get("ttg") or {}
    pin_ou25_delta = None
    if ou_25 and init_ou25:
        pin_ou25_delta = {
            "over_diff": round(ou_25["over"] - init_ou25["over"], 3),
            "under_diff": round(ou_25["under"] - init_ou25["under"], 3),
        }

    jc_ttg_deltas = {
        k: round(jc_ttg[k] - init_ttg[k], 2)
        for k in jc_ttg
        if k in init_ttg and abs(jc_ttg[k] - init_ttg[k]) >= 0.05
    }

    ordered_ttg = ["0球", "1球", "2球", "3球", "4球", "5球", "6球", "7+球"]
    ttg_buckets: list[dict] = []
    for lbl in ordered_ttg:
        if lbl not in jc_ttg:
            continue
        pin_key = lbl.rstrip("球")
        pin_odd = exact_goals.get(pin_key)
        pin_p = pin_eg_probs.get(pin_key)
        jc_odd = jc_ttg[lbl]
        ttg_buckets.append({
            "label": lbl,
            "jc_odd": jc_odd,
            "jc_prob": round(ttg_probs[lbl] * 100.0, 1) if lbl in ttg_probs else None,
            "jc_delta": round(jc_odd - init_ttg[lbl], 2) if lbl in init_ttg else None,
            "pin_odd": pin_odd,
            "pin_fair_prob": round(pin_p * 100.0, 1) if pin_p is not None else None,
            "jc_item_payout": round(pin_p * jc_odd, 4) if pin_p is not None else None,
        })

    # 标出概率最高的前 2 个核心进球数档位
    ranked_goals = sorted(
        ttg_buckets,
        key=lambda b: -(b["pin_fair_prob"] if b["pin_fair_prob"] is not None else (b["jc_prob"] or 0.0)),
    )
    top2_labels = {b["label"] for b in ranked_goals[:2]}
    for b in ttg_buckets:
        b["is_top2"] = b["label"] in top2_labels
    top2_goal_buckets = [b for b in ttg_buckets if b["is_top2"]]
    raw_best_buckets = sorted(
        [b for b in ttg_buckets if b.get("jc_item_payout") is not None and b["jc_item_payout"] >= 0.88],
        key=lambda b: -b["jc_item_payout"],
    )
    suppressed_goal_buckets = sorted(
        [b for b in ttg_buckets if b.get("jc_item_payout") is not None and b["jc_item_payout"] < 0.78],
        key=lambda b: b["jc_item_payout"],
    )[:3]

    # 识别总进球「单边防大球 / 单边防小球」与「外盘大球先行·竞彩滞后」差价窗口
    small_keys = ("0球", "1球", "2球")
    high_keys = ("4球", "5球", "6球", "7+球")
    small_up = sum(1 for k in small_keys if k in init_ttg and k in jc_ttg and (jc_ttg[k] - init_ttg[k]) >= 0.08)
    small_down = sum(1 for k in small_keys if k in init_ttg and k in jc_ttg and (jc_ttg[k] - init_ttg[k]) <= -0.08)
    high_down = sum(1 for k in high_keys if k in init_ttg and k in jc_ttg and (jc_ttg[k] - init_ttg[k]) <= -0.10)
    high_up = sum(1 for k in high_keys if k in init_ttg and k in jc_ttg and (jc_ttg[k] - init_ttg[k]) >= 0.10)

    ttg_shift_tag = ""
    bait_goal_buckets: list[dict] = []
    best_goal_buckets = raw_best_buckets[:3]
    signals: list[str] = []

    if small_up >= 2 and small_down == 0 and high_down >= 3:
        ttg_shift_tag = "单边防大球"
        bait_goal_buckets = [b for b in raw_best_buckets if b["label"] in small_keys][:3]
        best_goal_buckets = [b for b in raw_best_buckets if b["label"] not in small_keys][:3]
        signals.append("总进球单边防大球：竞彩0~2球整排升赔↑、4~7+球整排降赔↓，小球高返还属放水弃子慎博")
    elif small_down >= 2 and small_up == 0 and high_up >= 3:
        ttg_shift_tag = "单边防小球"
        bait_goal_buckets = [b for b in raw_best_buckets if b["label"] in high_keys][:3]
        best_goal_buckets = [b for b in raw_best_buckets if b["label"] not in high_keys][:3]
        signals.append("总进球单边防小球：竞彩0~2球整排降赔↓、4~7+球整排升赔↑，高球数高返还属放水弃子慎博")
    else:
        ou_line_rose = bool(main_ou and init_main_ou and main_ou["line"] > init_main_ou["line"])
        ou25_steamed = bool(pin_ou25_delta and pin_ou25_delta["over_diff"] <= -0.06)
        high_val = [b for b in ttg_buckets if b["label"] in ("4球", "5球") and (b.get("jc_item_payout") or 0) >= 0.86]
        if (ou_line_rose or ou25_steamed) and high_down <= 1 and (high_val or (jc_6plus_payout and jc_6plus_payout >= 0.78)):
            ttg_shift_tag = "外盘大球先行·竞彩滞后"
            hv_parts = [f"{b['label']}[返{b['jc_item_payout']*100:.0f}%]" for b in high_val]
            if jc_6plus_payout and jc_6plus_payout >= 0.78:
                hv_parts.append(f"6+合[返{jc_6plus_payout*100:.0f}%]")
            signals.append(f"外盘大球先行·竞彩滞后：平博大球显著走深而竞彩高球数尚未跟砍({' '.join(hv_parts)})，属早盘高EV差价窗口")

    # 盘中大小球极值记忆（防临场最后时刻短线回吐掩盖全天主趋势）
    intraday_note = ""
    if series:
        hist_main_ous = [
            (r.get("pinnacle") or {}).get("main_ou")
            for r in series
            if isinstance((r.get("pinnacle") or {}).get("main_ou"), dict)
        ]
        hist_ou25s = [
            (r.get("pinnacle") or {}).get("ou_25")
            for r in series
            if isinstance((r.get("pinnacle") or {}).get("ou_25"), dict)
        ]
        hist_eg6s = [
            ((r.get("pinnacle") or {}).get("exact_goals") or {}).get("6+")
            for r in series
            if ((r.get("pinnacle") or {}).get("exact_goals") or {}).get("6+")
        ]
        max_ou_l = max((x["line"] for x in hist_main_ous), default=None)
        min_ou_l = min((x["line"] for x in hist_main_ous), default=None)
        min_o25 = min((x["over"] for x in hist_ou25s), default=None)
        min_u25 = min((x["under"] for x in hist_ou25s), default=None)
        min_eg6 = min(hist_eg6s, default=None)
        if (main_ou and max_ou_l is not None and max_ou_l > main_ou["line"]) or (
            ou_25 and min_o25 is not None and (ou_25["over"] - min_o25) >= 0.07
        ):
            parts_p = []
            if max_ou_l is not None:
                parts_p.append(f"主线曾升{max_ou_l:g}球")
            if min_o25 is not None:
                parts_p.append(f"大2.5低至{min_o25:.3f}")
            if min_eg6 is not None:
                parts_p.append(f"6+低至{min_eg6}")
            intraday_note = f"盘中大球峰值：平博{' / '.join(parts_p)}，临场小幅回吐"
        elif (main_ou and min_ou_l is not None and min_ou_l < main_ou["line"]) or (
            ou_25 and min_u25 is not None and (ou_25["under"] - min_u25) >= 0.07
        ):
            parts_p = []
            if min_ou_l is not None:
                parts_p.append(f"主线曾降{min_ou_l:g}球")
            if min_u25 is not None:
                parts_p.append(f"小2.5低至{min_u25:.3f}")
            intraday_note = f"盘中小球峰值：平博{' / '.join(parts_p)}，临场有所回升"

    if pin_over25 is not None and jc_over25 is not None:
        gap = round((jc_over25 - pin_over25) * 100.0, 1)
        if abs(gap) >= 4.0:
            signals.append(f"大小球内外分歧：平博大2.5({pin_over25*100:.1f}%) vs 竞彩总进球折算({jc_over25*100:.1f}%)")
    if pin_ou25_delta and abs(pin_ou25_delta["over_diff"]) >= 0.06:
        direction = "大球降水" if pin_ou25_delta["over_diff"] < 0 else "大球升水"
        signals.append(f"平博2.5球{direction}({pin_ou25_delta['over_diff']:+.3f})")
    if intraday_note:
        signals.append(intraday_note)

    return {
        "pin_main_ou": main_ou,
        "pin_ou25": ou_25,
        "pin_ou_lines": pin_ou_summary,
        "pin_over25_prob": pin_over25,
        "pin_ou25_delta": pin_ou25_delta,
        "pin_exact_goals": pin_exact_goals,
        "pin_exact_goals_payout": pin_eg_payout,
        "jc_ttg_payout": ttg_payout,
        "jc_over25_prob": jc_over25,
        "jc_2_3_prob": jc_2_3_prob,
        "jc_implied_mean_goals": jc_mean_goals,
        "jc_6plus_odd": jc_6plus_odd,
        "jc_6plus_payout": jc_6plus_payout,
        "jc_ttg_deltas": jc_ttg_deltas,
        "ttg_buckets": ttg_buckets,
        "top2_goal_buckets": top2_goal_buckets,
        "best_goal_buckets": best_goal_buckets,
        "bait_goal_buckets": bait_goal_buckets,
        "suppressed_goal_buckets": suppressed_goal_buckets,
        "ttg_shift_tag": ttg_shift_tag,
        "intraday_note": intraday_note,
        "signals": signals,
    }


def _calc_correct_score_analysis(jc: dict, pin: dict, init_rec: dict | None) -> dict:
    jc_crs = jc.get("crs") or {}
    pin_cs = pin.get("correct_score") or {}

    pin_cs_probs, pin_cs_payout = devig_dict(pin_cs)
    jc_crs_probs, jc_crs_payout = devig_dict(jc_crs)
    init_jc_crs = (init_rec or {}).get("jc", {}).get("crs") or {}
    init_pin_cs = (init_rec or {}).get("pinnacle", {}).get("correct_score") or {}

    all_rows: list[dict] = []
    if pin_cs_probs:
        ranked = sorted(pin_cs_probs.items(), key=lambda kv: -kv[1])
        for sc, p_fair in ranked:
            jc_odd = jc_crs.get(sc)
            pin_odd = pin_cs.get(sc)
            item_payout = round(p_fair * jc_odd, 4) if jc_odd else None
            ev_val = _ev(p_fair, jc_odd)
            jc_delta = round(jc_odd - init_jc_crs[sc], 2) if (jc_odd and sc in init_jc_crs) else None
            pin_delta = round(pin_odd - init_pin_cs[sc], 3) if (pin_odd and sc in init_pin_cs) else None
            all_rows.append({
                "score": sc,
                "pin_odd": pin_odd,
                "pin_fair_prob": round(p_fair * 100.0, 2),
                "jc_odd": jc_odd,
                "jc_item_payout": item_payout,
                "jc_ev": ev_val,
                "jc_delta": jc_delta,
                "pin_delta": pin_delta,
            })
    elif jc_crs_probs:
        for sc, p_jc in sorted(jc_crs_probs.items(), key=lambda kv: -kv[1]):
            jc_odd = jc_crs.get(sc)
            all_rows.append({
                "score": sc,
                "pin_odd": None,
                "pin_fair_prob": None,
                "jc_odd": jc_odd,
                "jc_item_payout": None,
                "jc_ev": None,
                "jc_delta": round(jc_odd - init_jc_crs[sc], 2) if (jc_odd and sc in init_jc_crs) else None,
                "pin_delta": None,
            })

    top_scores = all_rows[:8]

    # 竞彩性价比最高（在平博公平概率 >= 1.5% 的常见比分中挑单项返还率最高）
    best_value = [
        row for row in all_rows
        if row["jc_item_payout"] is not None and (row["pin_fair_prob"] or 0) >= 1.5
    ]
    best_value.sort(key=lambda r: (-r["jc_item_payout"], -(r["pin_fair_prob"] or 0)))

    # 竞彩压水最狠（在平博公平概率 >= 2.0% 的常见比分中挑单项返还率 < 78% 最低者）
    suppressed = [
        row for row in all_rows
        if row["jc_item_payout"] is not None and row["jc_item_payout"] < 0.78 and (row["pin_fair_prob"] or 0) >= 2.0
    ]
    suppressed.sort(key=lambda r: (r["jc_item_payout"], -(r["pin_fair_prob"] or 0)))

    return {
        "pin_cs_payout": pin_cs_payout,
        "jc_crs_payout": jc_crs_payout,
        "pin_score_count": len(pin_cs),
        "jc_score_count": len(jc_crs),
        "top_scores": top_scores,
        "best_value_scores": best_value[:3],
        "heavily_suppressed_scores": suppressed[:3],
    }


def _calc_risk_assessment(a_1x2: dict, a_hc: dict, a_tot: dict, a_cs: dict) -> dict:
    pin_probs = a_1x2.get("pin_fair_probs")
    pin_odds = a_1x2.get("pin_odds")
    labels = ("主胜", "平局", "客胜")

    if not pin_probs or not pin_odds:
        return {
            "risk_score": 50,
            "risk_level": "中风险(缺平博对照)",
            "market_tag": "",
            "favorite": None,
            "favorite_prob": None,
            "upset_risk_prob": None,
            "factors": ["暂未匹配到平博实时胜平负赔率"],
        }

    fav_i = max(range(3), key=lambda i: pin_probs[i])
    fav_lbl = labels[fav_i]
    fav_prob = pin_probs[fav_i]
    fav_pin_odd = pin_odds[fav_i]
    upset_prob = round(1.0 - fav_prob, 4)

    # 1) 纯客观基础爆冷分：按平博去水不胜率连续映射（胜率>60%默认<35低风险，无硬台阶跳变）
    score = round(max(8.0, upset_prob * 100.0 - 5.0))
    factors: list[str] = []
    if fav_prob >= 0.60:
        factors.append(f"平博强热门{fav_lbl}@{fav_pin_odd:.3f}(真实胜率{fav_prob*100:.1f}%，客观冷门率{upset_prob*100:.1f}%)")
    elif fav_prob >= 0.48:
        factors.append(f"平博中浅盘热门{fav_lbl}@{fav_pin_odd:.3f}(真实胜率{fav_prob*100:.1f}%，客观冷门率{upset_prob*100:.1f}%)")
    else:
        factors.append(f"平博均势无强胆({fav_lbl}@{fav_pin_odd:.3f}胜率仅{fav_prob*100:.1f}%，非热门率{upset_prob*100:.1f}%)")

    # 2) 外盘真实动态异动与亚盘阻力（真正改变爆冷概率的定价因子）
    jc_d = a_1x2.get("jc_delta_init")
    pin_d = a_1x2.get("pin_delta_init")
    pin_drifted = bool(pin_d and pin_d[fav_i] >= 0.03)
    inner_drop_outer_flat = bool(jc_d and pin_d and jc_d[fav_i] <= -0.08 and pin_d[fav_i] >= 0)
    if inner_drop_outer_flat:
        score += 15
        factors.append(f"内盘{fav_lbl}独降({jc_d[fav_i]:+.2f})而平博反升/不动({pin_d[fav_i]:+.3f})，典型内盘过热背离")
    elif pin_d and pin_d[fav_i] >= 0.05:
        score += 15
        factors.append(f"平博热门{fav_lbl}较初盘明显升水({pin_d[fav_i]:+.3f})，外盘资金不支持")

    main_ah = a_hc.get("pin_main_ah")
    fav_ah_water = None
    if main_ah:
        fav_ah_water = main_ah["home"] if fav_i == 0 else (main_ah["away"] if fav_i == 2 else None)
        if fav_ah_water and fav_ah_water >= 2.00:
            score += 10
            factors.append(f"平博亚盘主线({main_ah['line']:+g})热门方高水({fav_ah_water:.3f})，穿盘阻力大")

    ah_mv = a_hc.get("ah_movement")
    ah_retreated = False
    if ah_mv and ah_mv["line_diff"] != 0:
        if (fav_i == 0 and ah_mv["line_diff"] > 0) or (fav_i == 2 and ah_mv["line_diff"] < 0):
            ah_retreated = True
            score += 15
            factors.append(f"平博亚盘主线退盘({ah_mv['init_line']:+g} -> {ah_mv['cur_line']:+g})")

    # 3) 区分「高危诱盘」与「竞彩鸡肋盘」：竞彩单纯砍水不虚增爆冷分，仅在外盘本身脆弱/走弱时共振加分
    market_tag = ""
    item_payouts = a_1x2.get("jc_item_payouts")
    if item_payouts and item_payouts[fav_i] < 0.835:
        fav_pay = item_payouts[fav_i]
        pin_weak = (
            fav_prob <= 0.52
            or pin_drifted
            or ah_retreated
            or inner_drop_outer_flat
            or (fav_ah_water is not None and fav_ah_water >= 1.98)
        )
        if pin_weak:
            market_tag = "高危诱盘"
            score += 10
            factors.append(
                f"【高危诱盘】平博{fav_lbl}胜率仅{fav_prob*100:.1f}%(或外盘走弱)但竞彩仍深压至{fav_pay*100:.1f}%返还，防热门翻车，受让/冷门高返还侧更具价值"
            )
        else:
            market_tag = "竞彩鸡肋盘"
            factors.append(
                f"【竞彩鸡肋盘】竞彩将热门{fav_lbl}砍至{fav_pay*100:.1f}%低返还(负EV)，但平博盘口稳健(胜率{fav_prob*100:.1f}%)：宜放弃单买竞彩低赔，勿凭价差盲目反买博冷"
            )

    # 4) 让球/比分抽水避坑提示（仅作性价比提醒，不虚增比赛爆冷分）
    hhad_payouts = a_hc.get("jc_hhad_item_payouts")
    if hhad_payouts and min(hhad_payouts) < 0.80:
        idx = hhad_payouts.index(min(hhad_payouts))
        lbl = ("让胜", "让平", "让负")[idx]
        factors.append(f"竞彩{lbl}被严重压水(返还{hhad_payouts[idx]*100:.1f}%)，属低性价比抽水项")

    if a_cs.get("heavily_suppressed_scores"):
        sc_txt = "、".join(r["score"] for r in a_cs["heavily_suppressed_scores"])
        factors.append(f"竞彩比分 {sc_txt} 返还低于78%，慎追热门单比分")

    score = max(0, min(100, int(score)))
    level = "高风险" if score >= 60 else ("中风险" if score >= 35 else "低风险")

    return {
        "risk_score": score,
        "risk_level": level,
        "market_tag": market_tag,
        "favorite": fav_lbl,
        "favorite_prob": round(fav_prob * 100.0, 2),
        "upset_risk_prob": round(upset_prob * 100.0, 2),
        "draw_prob": round(pin_probs[1] * 100.0, 2),
        "factors": factors,
    }


def analyze_match(
    jc: dict,
    pin: dict | None,
    prev_rec: dict | None = None,
    init_rec: dict | None = None,
    series: list[dict] | None = None,
) -> dict:
    pin = pin or {}
    a_1x2 = _calc_1x2_analysis(jc, pin, prev_rec, init_rec)
    a_hc = _calc_handicap_analysis(jc, pin, prev_rec, init_rec, series=series)
    a_tot = _calc_totals_analysis(jc, pin, prev_rec, init_rec, series=series)
    a_cs = _calc_correct_score_analysis(jc, pin, init_rec)
    risk = _calc_risk_assessment(a_1x2, a_hc, a_tot, a_cs)

    return {
        "match_key": jc["key"],
        "match_num": jc.get("match_num", ""),
        "league": jc.get("league", ""),
        "home": jc.get("home", ""),
        "away": jc.get("away", ""),
        "kickoff_str": jc.get("kickoff_str", ""),
        "matched_pinnacle": bool(pin.get("matchup_id")),
        "pinnacle_league": pin.get("league_en", ""),
        "pinnacle_teams": f"{pin.get('home_en', '')} vs {pin.get('away_en', '')}" if pin.get("home_en") else "",
        "1x2": a_1x2,
        "handicap": a_hc,
        "totals": a_tot,
        "correct_score": a_cs,
        "risk": risk,
    }
