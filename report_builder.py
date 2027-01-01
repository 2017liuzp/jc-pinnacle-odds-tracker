"""
生成 Markdown 分析报告 (reports/latest_report.md) 与静态网页看板 (docs/index.html)
"""

from __future__ import annotations

import html
from typing import Any


def _fmt_odds(arr: list[float] | None, dec: int = 2) -> str:
    if not arr:
        return "—"
    return " / ".join(f"{x:.{dec}f}" for x in arr)


def _fmt_pcts(arr: list[float] | None) -> str:
    if not arr:
        return "—"
    return " / ".join(f"{x*100:.1f}%" for x in arr)


def _fmt_deltas(arr: list[float] | None, dec: int = 2) -> str:
    if not arr:
        return "无变化"
    return " / ".join(f"{x:+.{dec}f}" for x in arr)


def build_markdown_report(
    run_time_bj: str,
    analyses: list[dict],
    warnings: list[str] | None = None,
    ledger_summary: dict | None = None,
) -> str:
    lines = [
        f"# 平博 vs 竞彩 四玩法水位与风险概率分析报告",
        f"",
        f"- **采集时间（北京时间）**：{run_time_bj}",
        f"- **覆盖场次**：{len(analyses)} 场（成功匹配平博 {sum(1 for a in analyses if a['matched_pinnacle'])} 场）",
    ]
    if warnings:
        lines.append(f"- **采集提示**：{'；'.join(warnings)}")
    lines.append("")
    lines.append("## 风险总览")
    lines.append("")
    lines.append("| 编号 | 联赛 | 对阵 | 开球 | 风险评级 | 平博热门/非热门概率 | 1X2 内外盘核心信号 |")
    lines.append("| :--- | :--- | :--- | :--- | :--- | :--- | :--- |")
    for a in analyses:
        r = a["risk"]
        fav_txt = f"{r['favorite']} {r['favorite_prob']:.1f}% / 冷{r['upset_risk_prob']:.1f}%" if r.get("favorite") else "缺平博"
        sig = "；".join(a["1x2"]["signals"][:2]) if a["1x2"]["signals"] else "正常波动"
        tag_txt = f" · `{r['market_tag']}`" if r.get("market_tag") else ""
        lines.append(
            f"| {a['match_num']} | {a['league']} | {a['home']} vs {a['away']} | {a['kickoff_str']} | "
            f"**{r['risk_level']} ({r['risk_score']})**{tag_txt} | {fav_txt} | {sig} |"
        )
    lines.append("")

    for a in analyses:
        r = a["risk"]
        a1 = a["1x2"]
        ah = a["handicap"]
        tot = a["totals"]
        cs = a["correct_score"]
        tag_txt = f" · `{r['market_tag']}`" if r.get("market_tag") else ""
        lines.append(f"---")
        lines.append(f"### {a['match_num']} {a['league']} · {a['home']} vs {a['away']}（{a['kickoff_str']}）")
        if a["matched_pinnacle"]:
            lines.append(f"> 平博匹配：`{a['pinnacle_league']}` · `{a['pinnacle_teams']}` | 风险：**{r['risk_level']} ({r['risk_score']}分)**{tag_txt}")
        else:
            lines.append(f"> 平博暂未匹配（仅展示竞彩水位） | 风险：**{r['risk_level']}**")
        lines.append("")
        lines.append(f"1. **胜平负 (1X2)**")
        lines.append(f"   - 竞彩赔率：`{_fmt_odds(a1['jc_odds'], 2)}`（较初盘 `{_fmt_deltas(a1['jc_delta_init'], 2)}`）")
        lines.append(f"   - 平博赔率：`{_fmt_odds(a1['pin_odds'], 3)}`（较初盘 `{_fmt_deltas(a1['pin_delta_init'], 3)}`） | 公平概率：`{_fmt_pcts(a1['pin_fair_probs'])}`")
        if a1["jc_item_payouts"]:
            lines.append(f"   - 竞彩单项返还率：`{_fmt_pcts(a1['jc_item_payouts'])}`")
        if a1["signals"]:
            lines.append(f"   - 信号：{'；'.join(a1['signals'])}")

        lines.append(f"2. **让球盘 (Handicap)**")
        lines.append(f"   - 竞彩让球({ah['goal_line']})：`{_fmt_odds(ah['jc_hhad_odds'], 2)}`（较初盘 `{_fmt_deltas(ah['jc_hhad_delta_init'], 2)}`）")
        if ah["pin_main_ah"]:
            ma = ah["pin_main_ah"]
            lines.append(f"   - 平博亚盘主线：`主 {ma['line']:+g}` @ `{ma['home']:.3f} / {ma['away']:.3f}`")
        if ah["equiv_fair_probs"]:
            lines.append(f"   - 等价公平概率（{ah['equiv_source']}）：`{_fmt_pcts(ah['equiv_fair_probs'])}` | 竞彩单项返还：`{_fmt_pcts(ah['jc_hhad_item_payouts'])}`")
        if ah["signals"]:
            lines.append(f"   - 信号：{'；'.join(ah['signals'])}")

        lines.append(f"3. **大小球与总进球 (Totals / TTG)**")
        if tot["pin_ou25"]:
            o25 = tot["pin_ou25"]
            lines.append(f"   - 平博 2.5球：`大 {o25['over']:.3f} / 小 {o25['under']:.3f}`（大2.5公平概率 `{(tot['pin_over25_prob'] or 0)*100:.1f}%`）")
        elif tot["pin_main_ou"]:
            mo = tot["pin_main_ou"]
            lines.append(f"   - 平博大小主线({mo['line']:g})：`大 {mo['over']:.3f} / 小 {mo['under']:.3f}`")
        if tot["jc_implied_mean_goals"] is not None:
            lines.append(
                f"   - 竞彩总进球预期均值：`{tot['jc_implied_mean_goals']:.2f} 球` | 2~3球占比 `{(tot['jc_2_3_prob'] or 0)*100:.1f}%` | 大2.5折算 `{(tot['jc_over25_prob'] or 0)*100:.1f}%`"
            )
        if tot.get("ttg_buckets"):
            b_txts = [
                f"{b['label']}:{'平'+str(b['pin_odd'])+'/' if b.get('pin_odd') else ''}竞{b['jc_odd']}({b['jc_prob']}%)"
                for b in tot["ttg_buckets"]
            ]
            lines.append(f"   - 0~7+球各档：`{' | '.join(b_txts)}`")
        if tot.get("pin_exact_goals"):
            eg_txts = [f"{x['label']}球:{x['odd']}({x['fair_prob']}%)" for x in tot["pin_exact_goals"]]
            lines.append(f"   - 平博 Exact Total Goals：`{' | '.join(eg_txts)}`")
        if tot["signals"]:
            lines.append(f"   - 信号：{'；'.join(tot['signals'])}")
        okooo = a.get("okooo") or {}
        if any(okooo.get(k) for k in ("euro_line", "ah_line", "goals_line")):
            lines.append("3b. **澳客结论**（只保留平博、必发、均值和凯利超过 1 的方向）")
            for key in ("euro_line", "ah_line", "goals_line"):
                if okooo.get(key):
                    lines.append(f"   - {okooo[key]}")

        lines.append(f"4. **精确比分对比 Top 8 (Correct Score)**")
        if cs["top_scores"]:
            for sc in cs["top_scores"]:
                p_txt = f"平博 {sc['pin_odd']}({sc['pin_fair_prob']}%)" if sc["pin_odd"] else "平博 —"
                j_txt = f"竞彩 {sc['jc_odd']}" if sc["jc_odd"] else "竞彩 —"
                pay_txt = f"返还 {sc['jc_item_payout']*100:.1f}%" if sc["jc_item_payout"] else ""
                lines.append(f"   - `{sc['score']}`：{p_txt} vs {j_txt} {pay_txt}".rstrip())
            if cs.get("best_value_scores"):
                bv_txt = "、".join(f"`{x['score']}`(竞{x['jc_odd']}/平{x['pin_odd']}·返还{x['jc_item_payout']*100:.0f}%)" for x in cs["best_value_scores"])
                lines.append(f"   - 性价比最高：{bv_txt}")
            if cs.get("heavily_suppressed_scores"):
                sp_txt = "、".join(f"`{x['score']}`(竞{x['jc_odd']}/平{x['pin_odd']}·返还{x['jc_item_payout']*100:.0f}%)" for x in cs["heavily_suppressed_scores"])
                lines.append(f"   - 压水最狠：{sp_txt}")
        else:
            lines.append("   - 暂无比分对照数据")

        lines.append(f"5. **风险拆解**")
        for f in r["factors"]:
            lines.append(f"   - {f}")
        ai_attr = a.get("ai_attribution")
        if isinstance(ai_attr, dict) and ai_attr.get("summary"):
            lines.append(f"6. **AI 异动归因**（{ai_attr.get('source', 'AI')} · 触发：{' / '.join(ai_attr.get('reasons') or [])}）")
            lines.append(f"   - {ai_attr['summary']}")
        lines.append("")

    if ledger_summary and ledger_summary.get("settled_count", 0) > 0 and ledger_summary.get("items"):
        lines.append("---")
        lines.append(f"## 📊 实战信号累计验证账本（已自动回填完场 {ledger_summary['settled_count']} 场）")
        lines.append("")
        for it in ledger_summary["items"]:
            roi_txt = f" · 模拟平注 ROI `{it['roi_pct']:+.1f}%`" if it.get("roi_pct") is not None else ""
            lines.append(f"- **{it['name']}**（{it['desc']}）：`{it['hits']}/{it['count']}`（**{it['hit_rate']}%**）{roi_txt}")
        lines.append("")

    return "\n".join(lines)


def build_html_dashboard(
    run_time_bj: str,
    analyses: list[dict],
    warnings: list[str] | None = None,
    ledger_summary: dict | None = None,
) -> str:
    cards_html = []
    for a in analyses:
        r = a["risk"]
        lvl = r["risk_level"]
        badge_bg = "#fef2f2;color:#b91c1c;border:1px solid #fecaca" if "高" in lvl else (
            "#fffbeb;color:#b45309;border:1px solid #fde68a" if "中" in lvl else "#ecfdf5;color:#047857;border:1px solid #a7f3d0"
        )
        a1, ah, tot, cs = a["1x2"], a["handicap"], a["totals"], a["correct_score"]
        ma = ah["pin_main_ah"]
        ma_txt = f"主 {ma['line']:+g} ({ma['home']:.3f} / {ma['away']:.3f})" if ma else "—"
        o25 = tot.get("pin_ou25") or tot.get("pin_main_ou")
        ou_txt = f"{o25.get('line', 2.5):g}球: 大 {o25['over']:.3f} / 小 {o25['under']:.3f}" if o25 else "—"
        cs_rows_clean = []
        for s in cs["top_scores"]:
            pin_col = f"{s['pin_odd']} ({s['pin_fair_prob']}%)" if s["pin_odd"] else "—"
            jc_col = f"{s['jc_odd']}" if s["jc_odd"] else "—"
            pay_col = f"返{s['jc_item_payout']*100:.0f}%" if s["jc_item_payout"] else "—"
            cs_rows_clean.append(f"<tr><td>{html.escape(s['score'])}</td><td>{pin_col}</td><td>{jc_col}</td><td>{pay_col}</td></tr>")
        cs_table = "".join(cs_rows_clean) or "<tr><td colspan='4'>暂无数据</td></tr>"

        ttg_buckets = tot.get("ttg_buckets") or []
        top2 = tot.get("top2_goal_buckets") or []
        best_g = tot.get("best_goal_buckets") or []
        bait_g = tot.get("bait_goal_buckets") or []
        sup_g = tot.get("suppressed_goal_buckets") or []
        shift_tag = tot.get("ttg_shift_tag") or ""
        sh_pill = ""
        if shift_tag == "外盘大球先行·竞彩滞后":
            sh_pill = "<span style='background:#fff7ed;color:#c2410c;border:1px solid #fdba74;padding:1px 6px;border-radius:4px;font-size:11px;font-weight:700;margin-right:4px;'>🔥 外盘大球先行·竞彩滞后</span>"
        elif shift_tag == "单边防大球":
            sh_pill = "<span style='background:#eef2ff;color:#4338ca;border:1px solid #c7d2fe;padding:1px 6px;border-radius:4px;font-size:11px;font-weight:700;margin-right:4px;'>📈 单边防大球(小↑大↓)</span>"
        elif shift_tag == "单边防小球":
            sh_pill = "<span style='background:#eef2ff;color:#4338ca;border:1px solid #c7d2fe;padding:1px 6px;border-radius:4px;font-size:11px;font-weight:700;margin-right:4px;'>📉 单边防小球(小↓大↑)</span>"
        t2_pill = ""
        if top2:
            t2_p = sum((b["pin_fair_prob"] if b.get("pin_fair_prob") is not None else (b.get("jc_prob") or 0.0)) for b in top2)
            t2_pill = f"<span style='background:#eff6ff;color:#1d4ed8;padding:1px 6px;border-radius:4px;font-size:11px;font-weight:600;margin-right:4px;'>核心 {'+'.join(b['label'] for b in top2)} (概率{t2_p:.1f}%)</span>"
        bg_pill = (
            f"<span style='background:#ecfdf5;color:#047857;padding:1px 6px;border-radius:4px;font-size:11px;font-weight:600;margin-right:4px;'>值博 {' '.join(b['label']+'[返'+str(round(b['jc_item_payout']*100))+'%]' for b in best_g)}</span>"
            if best_g else ""
        )
        bt_pill = (
            f"<span style='background:#fffbeb;color:#92400e;border:1px solid #fde68a;padding:1px 6px;border-radius:4px;font-size:11px;font-weight:600;margin-right:4px;'>放水慎博 {' '.join(b['label']+'[返'+str(round(b['jc_item_payout']*100))+'%]' for b in bait_g)}</span>"
            if bait_g else ""
        )
        sg_pill = (
            f"<span style='background:#fef2f2;color:#b91c1c;padding:1px 6px;border-radius:4px;font-size:11px;font-weight:600;'>砍水 {' '.join(b['label']+'[返'+str(round(b['jc_item_payout']*100))+'%]' for b in sup_g)}</span>"
            if sup_g else ""
        )
        ttg_focus_html = f"<div style='margin:4px 0;'>{sh_pill}{t2_pill}{bg_pill}{bt_pill}{sg_pill}</div>" if (sh_pill or t2_pill or bg_pill or bt_pill or sg_pill) else ""

        ttg_table_html = ""
        if ttg_buckets:
            th_c, jc_c, pin_c = [], [], []
            pin_eg_map = {x["label"]: x for x in (tot.get("pin_exact_goals") or [])}
            has_6p = "6+" in pin_eg_map
            for b in ttg_buckets:
                is_t2 = bool(b.get("is_top2"))
                th_c.append(f"<th style='padding:2px;font-size:10.5px;border:1px solid #e2e8f0;background:{'#eff6ff' if is_t2 else '#f1f5f9'};color:{'#1d4ed8' if is_t2 else '#475569'};'>{html.escape(b['label'])}</th>")
                jc_c.append(f"<td style='padding:2px;font-size:11px;border:1px solid #e2e8f0;text-align:center;'><b>{b['jc_odd']}</b></td>")
                if b["label"] in ("6球", "7+球") and has_6p:
                    if b["label"] == "6球":
                        eg6 = pin_eg_map["6+"]
                        jc6_o, jc6_p = tot.get("jc_6plus_odd"), tot.get("jc_6plus_payout")
                        jc6_sub = f"<br/>竞合{jc6_o}(返{jc6_p*100:.0f}%)" if (jc6_o and jc6_p is not None) else ""
                        pin_c.append(f"<td colspan='2' style='padding:2px;font-size:10px;border:1px solid #e2e8f0;text-align:center;color:#475569;'>6+平{eg6['odd']}({eg6['fair_prob']}%){jc6_sub}</td>")
                elif b.get("pin_odd"):
                    pay = b.get("jc_item_payout") or 0.0
                    pc = "#047857;font-weight:700" if pay >= 0.88 else ("#b91c1c;font-weight:700" if pay < 0.78 else "#475569")
                    fp_txt = f"({b['pin_fair_prob']}%)" if b.get("pin_fair_prob") is not None else ""
                    pin_c.append(f"<td style='padding:2px 1px;font-size:10px;border:1px solid #e2e8f0;text-align:center;'>平{b['pin_odd']}{fp_txt}<br/><span style='color:{pc};'>返{pay*100:.0f}%</span></td>")
                else:
                    pin_c.append(f"<td style='padding:2px;font-size:10px;border:1px solid #e2e8f0;text-align:center;color:#64748b;'>({b.get('jc_prob','—')}%)</td>")
            ttg_table_html = f"<table style='width:100%;border-collapse:collapse;table-layout:fixed;margin-top:4px;'><tr>{''.join(th_c)}</tr><tr>{''.join(jc_c)}</tr><tr>{''.join(pin_c)}</tr></table>"

        bv_html = "、".join(
            f"{html.escape(x['score'])}(返{x['jc_item_payout']*100:.0f}%)"
            for x in (cs.get("best_value_scores") or [])
        )
        sp_html = "、".join(
            f"{html.escape(x['score'])}(返{x['jc_item_payout']*100:.0f}%)"
            for x in (cs.get("heavily_suppressed_scores") or [])
        )

        tagged_factors = [x for x in (r.get("factors") or []) if x.startswith("【")]
        all_sigs = tagged_factors + a1["signals"] + ah["signals"] + tot["signals"]
        sig_html = "".join(f"<li>{html.escape(x)}</li>" for x in (all_sigs or r["factors"]))
        mtag = r.get("market_tag") or ""
        mtag_html = (
            "<span style='margin-left:6px;padding:2px 7px;border-radius:4px;font-size:11.5px;font-weight:700;background:#ffe4e6;color:#be123c;border:1px solid #fda4af;'>高危诱盘</span>"
            if mtag == "高危诱盘"
            else (
                "<span style='margin-left:6px;padding:2px 7px;border-radius:4px;font-size:11.5px;font-weight:600;background:#f1f5f9;color:#475569;border:1px solid #cbd5e1;'>竞彩鸡肋</span>"
                if mtag == "竞彩鸡肋盘"
                else ""
            )
        )
        ai_attr = a.get("ai_attribution")
        ai_html = ""
        if isinstance(ai_attr, dict) and ai_attr.get("summary"):
            ai_html = (
                f"<div style='margin-top:8px;padding:8px 10px;background:#f5f3ff;border-left:3px solid #7c3aed;border-radius:4px;font-size:12.5px;color:#3b0764;'>"
                f"<strong>🤖 AI 异动归因</strong> <small>[{html.escape(ai_attr.get('source', 'AI'))}]</small>：{html.escape(ai_attr['summary'])}</div>"
            )
        ah_peak = f"<div style='color:#0369a1;font-size:11.5px;'>📌 {html.escape(ah['intraday_note'])}</div>" if ah.get("intraday_note") else ""
        tot_peak = f"<div style='color:#0369a1;font-size:11.5px;'>📌 {html.escape(tot['intraday_note'])}</div>" if tot.get("intraday_note") else ""

        cards_html.append(f"""
        <div class="card">
          <div class="card-head">
            <div>
              <span class="badge-num">{html.escape(a['match_num'])}</span>
              <span class="league">{html.escape(a['league'])}</span>
              <strong>{html.escape(a['home'])} vs {html.escape(a['away'])}</strong>
              <span class="time">{html.escape(a['kickoff_str'])}</span>
            </div>
            <div><span class="risk-pill" style="{badge_bg}">{html.escape(lvl)} · {r['risk_score']}分</span>{mtag_html}</div>
          </div>
          <div class="grid">
            <div class="box">
              <div class="box-title">胜平负 (1X2)</div>
              <div>竞彩: <b>{_fmt_odds(a1['jc_odds'], 2)}</b> <small>初盘变 {_fmt_deltas(a1['jc_delta_init'], 2)}</small></div>
              <div>平博: <b>{_fmt_odds(a1['pin_odds'], 3)}</b> <small>初盘变 {_fmt_deltas(a1['pin_delta_init'], 3)}</small></div>
              <div>公平概率: {_fmt_pcts(a1['pin_fair_probs'])} | 单项返还: {_fmt_pcts(a1['jc_item_payouts'])}</div>
            </div>
            <div class="box">
              <div class="box-title">让球盘 (Handicap)</div>
              <div>竞彩({html.escape(ah['goal_line'] or '0')}): <b>{_fmt_odds(ah['jc_hhad_odds'], 2)}</b></div>
              <div>平博亚盘主线: <b>{html.escape(ma_txt)}</b></div>
              <div>等价概率: {_fmt_pcts(ah['equiv_fair_probs'])} | 单项返还: {_fmt_pcts(ah['jc_hhad_item_payouts'])}</div>
              {ah_peak}
            </div>
            <div class="box">
              <div class="box-title">大小球与总进球</div>
              <div>平博: <b>{html.escape(ou_txt)}</b> (大2.5: {f"{tot['pin_over25_prob']*100:.1f}%" if tot.get('pin_over25_prob') else '—'})</div>
              <div>竞彩均值: <b>{f"{tot['jc_implied_mean_goals']:.2f}球" if tot.get('jc_implied_mean_goals') else '—'}</b> · 2~3球 {f"{tot['jc_2_3_prob']*100:.1f}%" if tot.get('jc_2_3_prob') else '—'}</div>
              {tot_peak}{ttg_focus_html}{ttg_table_html}
            </div>
            <div class="box">
              <div class="box-title">精确比分 Top 8</div>
              <table class="mini-tb"><tr><th>比分</th><th>平博(概率)</th><th>竞彩</th><th>返还</th></tr>{cs_table}</table>
              {f'<div style="font-size:11.5px;color:#047857;margin-top:4px;"><b>性价比最高:</b> {bv_html}</div>' if bv_html else ''}
              {f'<div style="font-size:11.5px;color:#b91c1c;"><b>压水最狠:</b> {sp_html}</div>' if sp_html else ''}
            </div>
          </div>
          <ul class="signals">{sig_html}</ul>
          {ai_html}
        </div>
        """)

    ledger_card = ""
    if ledger_summary and ledger_summary.get("settled_count", 0) > 0 and ledger_summary.get("items"):
        pill_list = []
        for it in ledger_summary["items"]:
            roi_s = f" · ROI {it['roi_pct']:+.1f}%" if it.get("roi_pct") is not None else ""
            pill_list.append(
                f"<span style='display:inline-block;background:#f8fafc;border:1px solid #e2e8f0;border-radius:6px;padding:4px 9px;font-size:12.5px;margin:3px 6px 3px 0;'>"
                f"<b>{html.escape(it['name'])}</b> ({html.escape(it['desc'])}): "
                f"<span style='color:#0369a1;font-weight:700;'>{it['hits']}/{it['count']} ({it['hit_rate']}%{roi_s})</span></span>"
            )
        ledger_card = f"<div class='card'><div class='box-title'>📊 实战信号累计验证账本（已自动回填结算 {ledger_summary['settled_count']} 场）</div><div>{''.join(pill_list)}</div></div>"

    warn_html = f"<div class='warn'>提示: {html.escape('；'.join(warnings))}</div>" if warnings else ""
    matched_cnt = sum(1 for a in analyses if a["matched_pinnacle"])
    return f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width,initial-scale=1" />
<title>平博 vs 竞彩 水位变化与风险概率看板</title>
<style>
  body {{ margin:0; font-family:-apple-system,BlinkMacSystemFont,"Segoe UI","PingFang SC","Microsoft YaHei",sans-serif; background:#f4f6f8; color:#1e293b; }}
  .wrap {{ max-width:1100px; margin:0 auto; padding:20px 14px 48px; }}
  .top {{ background:#fff; border:1px solid #e2e8f0; border-radius:10px; padding:16px 20px; margin-bottom:16px; }}
  .top h1 {{ margin:0 0 6px; font-size:20px; }}
  .meta {{ color:#64748b; font-size:13px; }}
  .warn {{ background:#fffbeb; border:1px solid #fde68a; color:#92400e; padding:8px 12px; border-radius:8px; margin-bottom:14px; font-size:13px; }}
  .card {{ background:#fff; border:1px solid #e2e8f0; border-radius:10px; padding:14px 16px; margin-bottom:14px; box-shadow:0 1px 2px rgba(0,0,0,.03); }}
  .card-head {{ display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:8px; border-bottom:1px solid #f1f5f9; padding-bottom:10px; margin-bottom:12px; }}
  .badge-num {{ background:#0f172a; color:#fff; padding:2px 7px; border-radius:4px; font-size:12px; margin-right:6px; }}
  .league {{ color:#0369a1; font-weight:600; font-size:13px; margin-right:6px; }}
  .time {{ color:#64748b; font-size:12px; margin-left:8px; }}
  .risk-pill {{ padding:3px 10px; border-radius:999px; font-size:12px; font-weight:600; }}
  .grid {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(240px,1fr)); gap:10px; }}
  .box {{ background:#f8fafc; border:1px solid #e2e8f0; border-radius:8px; padding:10px 12px; font-size:13px; line-height:1.65; }}
  .box-title {{ font-weight:700; color:#334155; margin-bottom:4px; font-size:12.5px; }}
  small {{ color:#64748b; }}
  .mini-tb {{ width:100%; border-collapse:collapse; font-size:12px; text-align:left; }}
  .mini-tb th, .mini-tb td {{ padding:2px 4px; border-bottom:1px solid #e2e8f0; }}
  .signals {{ margin:10px 0 0; padding-left:18px; color:#475569; font-size:12.5px; line-height:1.6; }}
</style>
</head>
<body>
  <div class="wrap">
    <div class="top">
      <h1>平博 (Pinnacle) vs 竞彩 · 四玩法水位与风险概率看板</h1>
      <div class="meta">更新时间：{html.escape(run_time_bj)} 北京时间 · 在售场次 {len(analyses)} 场 · 已匹配平博 {matched_cnt} 场</div>
    </div>
    {warn_html}
    {''.join(cards_html) or '<div class="card">当前无未开赛竞彩在售场次</div>'}
    {ledger_card}
  </div>
</body>
</html>"""
