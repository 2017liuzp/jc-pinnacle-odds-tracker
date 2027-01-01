"""
邮件推送模块：生成兼容 QQ 邮箱/移动端内联样式的 HTML 报告并通过 SMTP_SSL 发送。

环境变量（与 jc-polymarket-monitor 保持一致）：
- QQ_EMAIL: 发件邮箱（如 123456@qq.com）
- QQ_AUTH_CODE: QQ 邮箱授权码
- TO_EMAIL: 收件邮箱（不填则默认发给 QQ_EMAIL 自己）
- SMTP_HOST / SMTP_PORT: 默认 smtp.qq.com / 465
"""

from __future__ import annotations

import html
import os
import smtplib
import time
from email.header import Header
from email.mime.text import MIMEText
from email.utils import formataddr


def _fmt_odds(arr: list[float] | None, dec: int = 2) -> str:
    if not arr:
        return "—"
    return " / ".join(f"{x:.{dec}f}" for x in arr)


def _fmt_pcts(arr: list[float] | None) -> str:
    if not arr:
        return "—"
    return " / ".join(f"{x * 100:.1f}%" for x in arr)


def _fmt_deltas(arr: list[float] | None, dec: int = 2) -> str:
    if not arr:
        return "无变化"
    return " / ".join(f"{x:+.{dec}f}" for x in arr)


def build_email_html(
    run_time_bj: str,
    analyses: list[dict],
    warnings: list[str] | None = None,
    ledger_summary: dict | None = None,
) -> str:
    matched_cnt = sum(1 for a in analyses if a.get("matched_pinnacle"))
    high_cnt = sum(1 for a in analyses if "高" in (a.get("risk", {}).get("risk_level") or ""))
    div_cnt = sum(
        1 for a in analyses
        if any("内外盘背离" in s or "过度压水" in s for s in (a.get("1x2", {}).get("signals") or []))
    )

    overview_rows = []
    cards = []

    for idx, a in enumerate(analyses):
        r = a["risk"]
        a1, ah, tot, cs = a["1x2"], a["handicap"], a["totals"], a["correct_score"]
        lvl = r["risk_level"]
        if "高" in lvl:
            pill_style = "background:#fef2f2;color:#b91c1c;border:1px solid #fecaca;"
        elif "中" in lvl:
            pill_style = "background:#fffbeb;color:#b45309;border:1px solid #fde68a;"
        else:
            pill_style = "background:#ecfdf5;color:#047857;border:1px solid #a7f3d0;"

        mtag = r.get("market_tag") or ""
        if mtag == "高危诱盘":
            mtag_pill = "<span style='margin-left:4px;padding:1px 6px;border-radius:4px;font-size:10.5px;font-weight:700;background:#ffe4e6;color:#be123c;border:1px solid #fda4af;'>高危诱盘</span>"
        elif mtag == "竞彩鸡肋盘":
            mtag_pill = "<span style='margin-left:4px;padding:1px 6px;border-radius:4px;font-size:10.5px;font-weight:600;background:#f1f5f9;color:#475569;border:1px solid #cbd5e1;'>竞彩鸡肋</span>"
        else:
            mtag_pill = ""

        fav_txt = f"{r['favorite']} {r['favorite_prob']:.1f}% / 冷{r['upset_risk_prob']:.1f}%" if r.get("favorite") else "缺平博"
        bg = "#ffffff" if idx % 2 == 0 else "#f8fafc"
        overview_rows.append(
            f"<tr style='background:{bg};'>"
            f"<td style='padding:6px 8px;border-bottom:1px solid #e2e8f0;white-space:nowrap;font-weight:600;'>{html.escape(a['match_num'])}</td>"
            f"<td style='padding:6px 8px;border-bottom:1px solid #e2e8f0;'>{html.escape(a['league'])} · {html.escape(a['home'])} vs {html.escape(a['away'])}</td>"
            f"<td style='padding:6px 8px;border-bottom:1px solid #e2e8f0;white-space:nowrap;'>{html.escape(fav_txt)}</td>"
            f"<td style='padding:6px 8px;border-bottom:1px solid #e2e8f0;white-space:nowrap;'><span style='padding:2px 8px;border-radius:999px;font-size:11px;font-weight:600;{pill_style}'>{html.escape(lvl)}({r['risk_score']})</span>{mtag_pill}</td>"
            f"</tr>"
        )

        ma = ah.get("pin_main_ah")
        ma_txt = f"主 {ma['line']:+g} @ {ma['home']:.3f} / {ma['away']:.3f}" if ma else "—"
        o25 = tot.get("pin_ou25") or tot.get("pin_main_ou")
        ou_txt = f"{o25.get('line', 2.5):g}球: 大 {o25['over']:.3f} / 小 {o25['under']:.3f}" if o25 else "—"

        # 重点标签 + 紧凑 8 列对比表（告别纯文本刷屏）
        ttg_buckets = tot.get("ttg_buckets") or []
        top2 = tot.get("top2_goal_buckets") or []
        best_g = tot.get("best_goal_buckets") or []
        bait_g = tot.get("bait_goal_buckets") or []
        sup_g = tot.get("suppressed_goal_buckets") or []
        shift_tag = tot.get("ttg_shift_tag") or ""

        focus_pills: list[str] = []
        if shift_tag == "外盘大球先行·竞彩滞后":
            focus_pills.append(
                "<span style='display:inline-block;background:#fff7ed;color:#c2410c;border:1px solid #fdba74;border-radius:4px;padding:1px 6px;font-size:11px;font-weight:700;margin-right:4px;'>🔥 外盘大球先行·竞彩滞后</span>"
            )
        elif shift_tag == "单边防大球":
            focus_pills.append(
                "<span style='display:inline-block;background:#eef2ff;color:#4338ca;border:1px solid #c7d2fe;border-radius:4px;padding:1px 6px;font-size:11px;font-weight:700;margin-right:4px;'>📈 单边防大球(小↑大↓)</span>"
            )
        elif shift_tag == "单边防小球":
            focus_pills.append(
                "<span style='display:inline-block;background:#eef2ff;color:#4338ca;border:1px solid #c7d2fe;border-radius:4px;padding:1px 6px;font-size:11px;font-weight:700;margin-right:4px;'>📉 单边防小球(小↓大↑)</span>"
            )
        if top2:
            t2_prob = sum((b["pin_fair_prob"] if b.get("pin_fair_prob") is not None else (b.get("jc_prob") or 0.0)) for b in top2)
            t2_lbl = "+".join(b["label"] for b in top2)
            focus_pills.append(
                f"<span style='display:inline-block;background:#eff6ff;color:#1d4ed8;border:1px solid #bfdbfe;border-radius:4px;padding:1px 6px;font-size:11px;font-weight:600;margin-right:4px;'>"
                f"核心：{html.escape(t2_lbl)} (概率{t2_prob:.1f}%)</span>"
            )
        if best_g:
            bg_txt = " ".join(f"{b['label']}[返{b['jc_item_payout']*100:.0f}%]" for b in best_g)
            focus_pills.append(
                f"<span style='display:inline-block;background:#ecfdf5;color:#047857;border:1px solid #a7f3d0;border-radius:4px;padding:1px 6px;font-size:11px;font-weight:600;margin-right:4px;'>"
                f"值博：{html.escape(bg_txt)}</span>"
            )
        if bait_g:
            bt_txt = " ".join(f"{b['label']}[返{b['jc_item_payout']*100:.0f}%]" for b in bait_g)
            focus_pills.append(
                f"<span style='display:inline-block;background:#fffbeb;color:#92400e;border:1px solid #fde68a;border-radius:4px;padding:1px 6px;font-size:11px;font-weight:600;margin-right:4px;'>"
                f"放水慎博：{html.escape(bt_txt)}</span>"
            )
        if sup_g:
            sg_txt = " ".join(f"{b['label']}[返{b['jc_item_payout']*100:.0f}%]" for b in sup_g)
            focus_pills.append(
                f"<span style='display:inline-block;background:#fef2f2;color:#b91c1c;border:1px solid #fecaca;border-radius:4px;padding:1px 6px;font-size:11px;font-weight:600;'>"
                f"砍水：{html.escape(sg_txt)}</span>"
            )
        ttg_focus_line = f"<div style='margin:4px 0;'>{''.join(focus_pills)}</div>" if focus_pills else ""

        ttg_table = ""
        if ttg_buckets:
            th_cells, jc_cells, pin_cells = [], [], []
            pin_eg_map = {x["label"]: x for x in (tot.get("pin_exact_goals") or [])}
            has_6plus = "6+" in pin_eg_map
            for b in ttg_buckets:
                is_t2 = bool(b.get("is_top2"))
                th_bg = "#eff6ff" if is_t2 else "#f8fafc"
                th_col = "#1d4ed8" if is_t2 else "#475569"
                th_cells.append(
                    f"<th style='padding:3px 2px;background:{th_bg};color:{th_col};border:1px solid #e2e8f0;font-size:11px;text-align:center;'>{html.escape(b['label'])}</th>"
                )
                d_val = b.get("jc_delta")
                d_mark = ""
                if d_val is not None and abs(d_val) >= 0.05:
                    d_mark = f"<span style='color:#059669;'>↓</span>" if d_val < 0 else f"<span style='color:#dc2626;'>↑</span>"
                jc_cells.append(
                    f"<td style='padding:3px 2px;border:1px solid #e2e8f0;text-align:center;font-size:11px;background:{'#f8fbff' if is_t2 else '#ffffff'};'>"
                    f"<b>{b['jc_odd']}</b>{d_mark}</td>"
                )
                if b["label"] in ("6球", "7+球") and has_6plus:
                    if b["label"] == "6球":
                        eg6 = pin_eg_map["6+"]
                        jc6_odd = tot.get("jc_6plus_odd")
                        jc6_pay = tot.get("jc_6plus_payout")
                        jc6_line = ""
                        if jc6_odd and jc6_pay is not None:
                            c6 = "#047857;font-weight:700" if jc6_pay >= 0.85 else ("#b91c1c;font-weight:700" if jc6_pay < 0.72 else "#475569")
                            jc6_line = f"<br/><span style='color:{c6};'>竞合{jc6_odd}(返{jc6_pay*100:.0f}%)</span>"
                        pin_cells.append(
                            f"<td colspan='2' style='padding:3px 2px;border:1px solid #e2e8f0;text-align:center;font-size:10px;line-height:1.35;color:#475569;'>"
                            f"6+平{eg6['odd']}({eg6['fair_prob']}%){jc6_line}</td>"
                        )
                elif b.get("pin_odd"):
                    pay = b.get("jc_item_payout") or 0.0
                    p_col = "#047857;font-weight:700" if pay >= 0.88 else ("#b91c1c;font-weight:700" if pay < 0.78 else "#475569")
                    fp_txt = f"({b['pin_fair_prob']}%)" if b.get("pin_fair_prob") is not None else ""
                    pin_cells.append(
                        f"<td style='padding:3px 1px;border:1px solid #e2e8f0;text-align:center;font-size:10px;line-height:1.35;'>"
                        f"<span style='color:#64748b;'>平{b['pin_odd']}{fp_txt}</span><br/><span style='color:{p_col};'>返{pay*100:.0f}%</span></td>"
                    )
                else:
                    pin_cells.append(
                        f"<td style='padding:3px 2px;border:1px solid #e2e8f0;text-align:center;font-size:10px;color:#64748b;'>({b.get('jc_prob', '—')}%)</td>"
                    )
            ttg_table = (
                f"<table role='presentation' style='width:100%;border-collapse:collapse;margin-top:4px;table-layout:fixed;'>"
                f"<tr>{''.join(th_cells)}</tr>"
                f"<tr>{''.join(jc_cells)}</tr>"
                f"<tr>{''.join(pin_cells)}</tr>"
                f"</table>"
            )
        elif len(tot.get("pin_ou_lines") or []) > 1:
            ou_items = [f"大{x['line']:g}:{x['over']:.2f}({x['over_prob']}%)" for x in tot["pin_ou_lines"] if x.get("over_prob")]
            if ou_items:
                ttg_table = f"<div style='color:#0369a1;font-size:11.5px;margin-top:3px;'>平博盘口线：{' | '.join(ou_items)}</div>"

        def _fmt_sc_badges(rows: list[dict]) -> str:
            parts = []
            for s in rows:
                p_s = f"平{s['pin_odd']}" if s.get("pin_odd") else "平—"
                j_s = f"竞{s['jc_odd']}" if s.get("jc_odd") else "竞—"
                pay_s = f"·返{s['jc_item_payout'] * 100:.0f}%" if s.get("jc_item_payout") else ""
                parts.append(f"{html.escape(s['score'])}({j_s}/{p_s}{pay_s})")
            return " · ".join(parts)

        top_cs = cs.get("top_scores") or []
        best_cs = cs.get("best_value_scores") or []
        sup_cs = cs.get("heavily_suppressed_scores") or []
        cs_pills = []
        if best_cs:
            cs_pills.append(
                f"<span style='display:inline-block;background:#ecfdf5;color:#047857;border:1px solid #a7f3d0;border-radius:4px;padding:1px 6px;font-size:11px;font-weight:600;margin-right:4px;margin-bottom:3px;'>"
                f"性价比最高：{_fmt_sc_badges(best_cs)}</span>"
            )
        if sup_cs:
            cs_pills.append(
                f"<span style='display:inline-block;background:#fef2f2;color:#b91c1c;border:1px solid #fecaca;border-radius:4px;padding:1px 6px;font-size:11px;font-weight:600;margin-bottom:3px;'>"
                f"压水最狠：{_fmt_sc_badges(sup_cs)}</span>"
            )
        cs_pills_html = f"<div style='margin-bottom:4px;'>{''.join(cs_pills)}</div>" if cs_pills else ""

        cs_grid_html = "暂无"
        if top_cs:
            grid_rows = []
            cells_8 = top_cs[:8]
            for start in (0, 4):
                row_slice = cells_8[start : start + 4]
                if not row_slice:
                    continue
                tds = []
                for s in row_slice:
                    pay = s.get("jc_item_payout")
                    pay_txt = f"返{pay*100:.0f}%" if pay is not None else "—"
                    pay_col = "#047857" if (pay is not None and pay >= 0.85) else ("#b91c1c" if (pay is not None and pay < 0.78) else "#475569")
                    pin_s = f"平{s['pin_odd']}({s['pin_fair_prob']}%)" if s.get("pin_odd") else "平—"
                    jc_s = f"竞{s['jc_odd']}" if s.get("jc_odd") else "竞—"
                    tds.append(
                        f"<td style='width:25%;padding:4px 5px;border:1px solid #e2e8f0;background:#f8fafc;font-size:11px;line-height:1.35;'>"
                        f"<b style='font-size:12px;color:#0f172a;'>{html.escape(s['score'])}</b> "
                        f"<span style='float:right;color:{pay_col};font-weight:700;'>{pay_txt}</span><br/>"
                        f"<span style='color:#475569;'>{jc_s} / {pin_s}</span></td>"
                    )
                while len(tds) < 4:
                    tds.append("<td style='width:25%;border:1px solid #e2e8f0;background:#f8fafc;'></td>")
                grid_rows.append(f"<tr>{''.join(tds)}</tr>")
            cs_grid_html = f"<table role='presentation' style='width:100%;border-collapse:collapse;table-layout:fixed;'>{''.join(grid_rows)}</table>"

        tagged_factors = [x for x in (r.get("factors") or []) if x.startswith("【")]
        sigs = tagged_factors + (a1.get("signals") or []) + (ah.get("signals") or []) + (tot.get("signals") or [])
        sig_items = "".join(f"<li style='margin:2px 0;'>{html.escape(x)}</li>" for x in (sigs or r.get("factors") or []))

        ai_attr = a.get("ai_attribution")
        ai_box = ""
        if isinstance(ai_attr, dict) and ai_attr.get("summary"):
            cache_tag = " · 复用缓存" if ai_attr.get("cached") else ""
            ai_box = (
                f"<div style='margin-top:8px;padding:8px 10px;background:#f5f3ff;border-left:3px solid #7c3aed;border-radius:4px;font-size:12px;line-height:1.55;color:#3b0764;'>"
                f"<strong>🤖 AI 异动归因</strong> <span style='color:#6d28d9;font-size:11px;'>[{html.escape(ai_attr.get('source', 'AI'))}{cache_tag} · 触发：{' / '.join(html.escape(x) for x in (ai_attr.get('reasons') or []))}]</span><br/>"
                f"{html.escape(ai_attr['summary'])}</div>"
            )

        okooo = a.get("okooo") or {}
        okooo_bits = [x for x in (okooo.get("euro_line"), okooo.get("ah_line"), okooo.get("goals_line")) if x]
        okooo_html = ""
        if okooo_bits:
            okooo_html = (
                f"<tr><td style='color:#64748b;font-weight:600;padding:4px 0;vertical-align:top;border-top:1px solid #f1f5f9;'>澳客</td>"
                f"<td style='padding:4px 0;border-top:1px solid #f1f5f9;color:#334155;'>"
                f"{'<br/>'.join(html.escape(x) for x in okooo_bits)}</td></tr>"
            )
        pin_o25_txt = f"{tot['pin_over25_prob'] * 100:.1f}%" if tot.get("pin_over25_prob") else "—"
        jc_mean_txt = f"{tot['jc_implied_mean_goals']:.2f}球" if tot.get("jc_implied_mean_goals") else "—"
        jc_o25_txt = f"{tot['jc_over25_prob'] * 100:.1f}%" if tot.get("jc_over25_prob") else "—"
        ah_peak_html = (
            f"<div style='color:#0369a1;font-size:11.5px;margin-top:2px;'>📌 {html.escape(ah['intraday_note'])}</div>"
            if ah.get("intraday_note") else ""
        )
        tot_peak_html = (
            f"<div style='color:#0369a1;font-size:11.5px;margin-top:2px;'>📌 {html.escape(tot['intraday_note'])}</div>"
            if tot.get("intraday_note") else ""
        )

        cards.append(
            f"<div style='background:#ffffff;border:1px solid #e2e8f0;border-radius:6px;padding:12px 14px;margin-bottom:12px;'>"
            f"  <div style='border-bottom:1px solid #f1f5f9;padding-bottom:8px;margin-bottom:8px;'>"
            f"    <span style='background:#0f172a;color:#fff;padding:2px 6px;border-radius:4px;font-size:11px;margin-right:6px;'>{html.escape(a['match_num'])}</span>"
            f"    <strong style='color:#0369a1;font-size:13px;margin-right:6px;'>{html.escape(a['league'])}</strong>"
            f"    <strong style='font-size:14px;color:#0f172a;'>{html.escape(a['home'])} vs {html.escape(a['away'])}</strong>"
            f"    <span style='color:#64748b;font-size:12px;margin-left:6px;'>{html.escape(a['kickoff_str'])}</span>"
            f"    <span style='float:right;'><span style='padding:2px 8px;border-radius:999px;font-size:11px;font-weight:600;{pill_style}'>{html.escape(lvl)} · {r['risk_score']}分</span>{mtag_pill}</span>"
            f"  </div>"
            f"  <table role='presentation' style='width:100%;border-collapse:collapse;font-size:12.5px;line-height:1.6;'>"
            f"    <tr><td style='width:86px;color:#64748b;font-weight:600;padding:3px 0;vertical-align:top;'>胜平负 1X2</td>"
            f"        <td style='padding:3px 0;'>竞彩 <b>{_fmt_odds(a1.get('jc_odds'), 2)}</b> (变 {_fmt_deltas(a1.get('jc_delta_init'), 2)}) ｜ 平博 <b>{_fmt_odds(a1.get('pin_odds'), 3)}</b> (变 {_fmt_deltas(a1.get('pin_delta_init'), 3)})<br/>"
            f"        <span style='color:#475569;'>公平概率 {_fmt_pcts(a1.get('pin_fair_probs'))} ｜ 竞彩返还 {_fmt_pcts(a1.get('jc_item_payouts'))}</span></td></tr>"
            f"    <tr><td style='color:#64748b;font-weight:600;padding:3px 0;vertical-align:top;border-top:1px solid #f1f5f9;'>让球盘</td>"
            f"        <td style='padding:3px 0;border-top:1px solid #f1f5f9;'>竞彩({html.escape(ah.get('goal_line') or '0')}) <b>{_fmt_odds(ah.get('jc_hhad_odds'), 2)}</b> ｜ 平博亚盘主线 <b>{html.escape(ma_txt)}</b><br/>"
            f"        <span style='color:#475569;'>等价概率 {_fmt_pcts(ah.get('equiv_fair_probs'))} ｜ 竞彩返还 {_fmt_pcts(ah.get('jc_hhad_item_payouts'))}</span>{ah_peak_html}</td></tr>"
            f"    <tr><td style='color:#64748b;font-weight:600;padding:4px 0;vertical-align:top;border-top:1px solid #f1f5f9;'>大小/总进球</td>"
            f"        <td style='padding:4px 0;border-top:1px solid #f1f5f9;'>平博 <b>{html.escape(ou_txt)}</b> (大2.5: {pin_o25_txt}) ｜ 竞彩均值 <b>{jc_mean_txt}</b> (大2.5折算 {jc_o25_txt}){tot_peak_html}{ttg_focus_line}{ttg_table}</td></tr>"
            f"    {okooo_html}"
            f"    <tr><td style='color:#64748b;font-weight:600;padding:4px 0;vertical-align:top;border-top:1px solid #f1f5f9;'>精确比分</td>"
            f"        <td style='padding:4px 0;border-top:1px solid #f1f5f9;color:#334155;'>{cs_pills_html}{cs_grid_html}</td></tr>"
            f"  </table>"
            f"  <ul style='margin:8px 0 0;padding-left:18px;font-size:12px;color:#475569;line-height:1.55;'>{sig_items}</ul>"
            f"  {ai_box}"
            f"</div>"
        )

    warn_html = (
        f"<div style='background:#fffbeb;border:1px solid #fde68a;color:#92400e;padding:8px 12px;border-radius:6px;margin-bottom:12px;font-size:12px;'>"
        f"⚠ {html.escape('；'.join(warnings))}</div>"
        if warnings
        else ""
    )

    ledger_html = ""
    if ledger_summary and ledger_summary.get("settled_count", 0) > 0 and ledger_summary.get("items"):
        badges = []
        for it in ledger_summary["items"]:
            roi_txt = f" · ROI {it['roi_pct']:+.1f}%" if it.get("roi_pct") is not None else ""
            badges.append(
                f"<span style='display:inline-block;background:#f8fafc;border:1px solid #e2e8f0;border-radius:4px;padding:3px 7px;font-size:11.5px;margin:2px 4px 2px 0;'>"
                f"<b>{html.escape(it['name'])}</b> ({html.escape(it['desc'])}): "
                f"<span style='color:#0369a1;font-weight:700;'>{it['hits']}/{it['count']} ({it['hit_rate']}%{roi_txt})</span></span>"
            )
        ledger_html = (
            f"<div style='background:#ffffff;border:1px solid #e2e8f0;border-radius:6px;padding:10px 14px;margin-top:14px;font-size:12px;color:#334155;'>"
            f"<div style='font-weight:700;margin-bottom:6px;color:#0f172a;'>📊 实战信号累计验证账本（已自动回填结算 {ledger_summary['settled_count']} 场，赛前锁存防幸存者偏差）</div>"
            f"<div>{''.join(badges)}</div></div>"
        )

    return f"""<!doctype html>
<html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"></head>
<body style="margin:0;background:#f4f6f8;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI','PingFang SC','Microsoft YaHei',sans-serif;color:#1e293b;">
  <div style="max-width:760px;margin:0 auto;padding:16px 12px 36px;">
    <div style="background:#ffffff;border:1px solid #e2e8f0;border-radius:6px;padding:14px 16px;margin-bottom:12px;">
      <div style="color:#0369a1;font-size:12px;font-weight:600;">平博 vs 竞彩 · 四玩法水位与风险概率报告</div>
      <div style="font-size:19px;font-weight:700;margin:4px 0;">在售 {len(analyses)} 场 · 匹配平博 {matched_cnt} 场 · <span style="color:#b91c1c;">高风险 {high_cnt} 场</span></div>
      <div style="color:#64748b;font-size:12px;">采集时间：{html.escape(run_time_bj)} 北京时间 · 内外盘压水/背离提示 {div_cnt} 场</div>
    </div>
    {warn_html}
    <div style="background:#ffffff;border:1px solid #e2e8f0;border-radius:6px;padding:10px 12px;margin-bottom:14px;overflow-x:auto;">
      <table style="width:100%;border-collapse:collapse;font-size:12px;text-align:left;">
        <thead>
          <tr style="color:#64748b;border-bottom:2px solid #e2e8f0;">
            <th style="padding:6px 8px;">编号</th>
            <th style="padding:6px 8px;">场次</th>
            <th style="padding:6px 8px;">平博热门/冷率</th>
            <th style="padding:6px 8px;">风险评级</th>
          </tr>
        </thead>
        <tbody>{''.join(overview_rows)}</tbody>
      </table>
    </div>
    {''.join(cards)}
    {ledger_html}
  </div>
</body></html>"""


def send_email_report(
    run_time_bj: str,
    analyses: list[dict],
    warnings: list[str] | None = None,
    ledger_summary: dict | None = None,
) -> tuple[bool, str]:
    """
    发送邮件报告。未配置 QQ_EMAIL / QQ_AUTH_CODE 或无在售场次时安全跳过。
    返回 (sent, message)。
    """
    sender = os.getenv("QQ_EMAIL", "").strip()
    auth_code = os.getenv("QQ_AUTH_CODE", "").strip()
    receiver = os.getenv("TO_EMAIL", "").strip() or sender
    smtp_host = os.getenv("SMTP_HOST", "smtp.qq.com").strip() or "smtp.qq.com"
    smtp_port = int(os.getenv("SMTP_PORT", "465").strip() or "465")

    if not sender or not auth_code:
        return False, "未配置 QQ_EMAIL / QQ_AUTH_CODE，跳过发送邮件"
    if not analyses:
        return False, "当前无在售场次，跳过发送邮件"

    high_cnt = sum(1 for a in analyses if "高" in (a.get("risk", {}).get("risk_level") or ""))
    matched_cnt = sum(1 for a in analyses if a.get("matched_pinnacle"))
    subject = f"【平博×竞彩水位】{len(analyses)}场(匹配{matched_cnt} · 高风险{high_cnt}) · {run_time_bj}"
    html_body = build_email_html(run_time_bj, analyses, warnings, ledger_summary=ledger_summary)

    msg = MIMEText(html_body, "html", "utf-8")
    msg["From"] = formataddr((str(Header("平博×竞彩水位监控", "utf-8")), sender))
    msg["To"] = receiver
    msg["Subject"] = Header(subject, "utf-8")

    last_err = None
    for attempt in range(2):
        try:
            with smtplib.SMTP_SSL(smtp_host, smtp_port, timeout=20) as server:
                server.login(sender, auth_code)
                server.sendmail(sender, [receiver], msg.as_string())
            return True, f"邮件已发送至 {receiver}"
        except Exception as exc:
            last_err = exc
            if attempt == 0:
                time.sleep(2)
    raise RuntimeError(f"邮件发送失败: {last_err}")
