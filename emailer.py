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


def build_email_html(run_time_bj: str, analyses: list[dict], warnings: list[str] | None = None) -> str:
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

        fav_txt = f"{r['favorite']} {r['favorite_prob']:.1f}% / 冷{r['upset_risk_prob']:.1f}%" if r.get("favorite") else "缺平博"
        bg = "#ffffff" if idx % 2 == 0 else "#f8fafc"
        overview_rows.append(
            f"<tr style='background:{bg};'>"
            f"<td style='padding:6px 8px;border-bottom:1px solid #e2e8f0;white-space:nowrap;font-weight:600;'>{html.escape(a['match_num'])}</td>"
            f"<td style='padding:6px 8px;border-bottom:1px solid #e2e8f0;'>{html.escape(a['league'])} · {html.escape(a['home'])} vs {html.escape(a['away'])}</td>"
            f"<td style='padding:6px 8px;border-bottom:1px solid #e2e8f0;white-space:nowrap;'>{html.escape(fav_txt)}</td>"
            f"<td style='padding:6px 8px;border-bottom:1px solid #e2e8f0;white-space:nowrap;'><span style='padding:2px 8px;border-radius:999px;font-size:11px;font-weight:600;{pill_style}'>{html.escape(lvl)}({r['risk_score']})</span></td>"
            f"</tr>"
        )

        ma = ah.get("pin_main_ah")
        ma_txt = f"主 {ma['line']:+g} @ {ma['home']:.3f} / {ma['away']:.3f}" if ma else "—"
        o25 = tot.get("pin_ou25") or tot.get("pin_main_ou")
        ou_txt = f"{o25.get('line', 2.5):g}球: 大 {o25['over']:.3f} / 小 {o25['under']:.3f}" if o25 else "—"

        # 竞彩 0~7+ 球逐档（若平博有 Exact Total Goals 则同栏对比）
        ttg_parts = []
        for b in tot.get("ttg_buckets") or []:
            delta_s = f"({b['jc_delta']:+.2f})" if b.get("jc_delta") and abs(b["jc_delta"]) >= 0.05 else ""
            if b.get("pin_odd"):
                pay_s = f"[{b['jc_item_payout'] * 100:.0f}%]" if b.get("jc_item_payout") else ""
                ttg_parts.append(f"{html.escape(b['label'])}:平{b['pin_odd']}({b['pin_fair_prob']}%)/竞{b['jc_odd']}{delta_s}{pay_s}")
            else:
                ttg_parts.append(f"{html.escape(b['label'])}:{b['jc_odd']}{delta_s}({b['jc_prob']}%)")
        ttg_detail_line = ""
        if ttg_parts:
            ttg_detail_line = f"<br/><span style='color:#475569;font-size:11.5px;'>0~7+档：{' | '.join(ttg_parts)}</span>"
        pin_eg = tot.get("pin_exact_goals") or []
        eg_extra = ""
        if pin_eg:
            eg_items = [f"{html.escape(x['label'])}球:{x['odd']}({x['fair_prob']}%)" for x in pin_eg]
            eg_extra = f"<br/><span style='color:#0369a1;font-size:11.5px;'>平博Exact：{' | '.join(eg_items)}</span>"
        elif len(tot.get("pin_ou_lines") or []) > 1:
            ou_items = [f"大{x['line']:g}:{x['over']:.2f}({x['over_prob']}%)" for x in tot["pin_ou_lines"] if x.get("over_prob")]
            if ou_items:
                eg_extra = f"<br/><span style='color:#0369a1;font-size:11.5px;'>平博盘口线：{' | '.join(ou_items)}</span>"

        def _fmt_sc_list(rows: list[dict]) -> str:
            parts = []
            for s in rows:
                p_s = f"平{s['pin_odd']}({s['pin_fair_prob']}%)" if s.get("pin_odd") else "平—"
                j_s = f"竞{s['jc_odd']}" if s.get("jc_odd") else "竞—"
                pay_s = f"[{s['jc_item_payout'] * 100:.0f}%]" if s.get("jc_item_payout") else ""
                parts.append(f"{html.escape(s['score'])}:{p_s}/{j_s}{pay_s}")
            return " ｜ ".join(parts)

        top_cs = cs.get("top_scores") or []
        cs_line = _fmt_sc_list(top_cs[:8]) if top_cs else "暂无"
        best_cs = cs.get("best_value_scores") or []
        sup_cs = cs.get("heavily_suppressed_scores") or []
        cs_highlights = ""
        if best_cs:
            cs_highlights += f"<br/><span style='color:#047857;font-size:11.5px;'><b>性价比最高：</b>{_fmt_sc_list(best_cs)}</span>"
        if sup_cs:
            cs_highlights += f"<br/><span style='color:#b91c1c;font-size:11.5px;'><b>压水最狠：</b>{_fmt_sc_list(sup_cs)}</span>"

        sigs = (a1.get("signals") or []) + (ah.get("signals") or []) + (tot.get("signals") or [])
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

        pin_o25_txt = f"{tot['pin_over25_prob'] * 100:.1f}%" if tot.get("pin_over25_prob") else "—"
        jc_mean_txt = f"{tot['jc_implied_mean_goals']:.2f}球" if tot.get("jc_implied_mean_goals") else "—"
        jc_o25_txt = f"{tot['jc_over25_prob'] * 100:.1f}%" if tot.get("jc_over25_prob") else "—"

        cards.append(
            f"<div style='background:#ffffff;border:1px solid #e2e8f0;border-radius:6px;padding:12px 14px;margin-bottom:12px;'>"
            f"  <div style='border-bottom:1px solid #f1f5f9;padding-bottom:8px;margin-bottom:8px;'>"
            f"    <span style='background:#0f172a;color:#fff;padding:2px 6px;border-radius:4px;font-size:11px;margin-right:6px;'>{html.escape(a['match_num'])}</span>"
            f"    <strong style='color:#0369a1;font-size:13px;margin-right:6px;'>{html.escape(a['league'])}</strong>"
            f"    <strong style='font-size:14px;color:#0f172a;'>{html.escape(a['home'])} vs {html.escape(a['away'])}</strong>"
            f"    <span style='color:#64748b;font-size:12px;margin-left:6px;'>{html.escape(a['kickoff_str'])}</span>"
            f"    <span style='float:right;padding:2px 8px;border-radius:999px;font-size:11px;font-weight:600;{pill_style}'>{html.escape(lvl)} · {r['risk_score']}分</span>"
            f"  </div>"
            f"  <table role='presentation' style='width:100%;border-collapse:collapse;font-size:12.5px;line-height:1.6;'>"
            f"    <tr><td style='width:86px;color:#64748b;font-weight:600;padding:3px 0;vertical-align:top;'>胜平负 1X2</td>"
            f"        <td style='padding:3px 0;'>竞彩 <b>{_fmt_odds(a1.get('jc_odds'), 2)}</b> (变 {_fmt_deltas(a1.get('jc_delta_init'), 2)}) ｜ 平博 <b>{_fmt_odds(a1.get('pin_odds'), 3)}</b> (变 {_fmt_deltas(a1.get('pin_delta_init'), 3)})<br/>"
            f"        <span style='color:#475569;'>公平概率 {_fmt_pcts(a1.get('pin_fair_probs'))} ｜ 竞彩返还 {_fmt_pcts(a1.get('jc_item_payouts'))}</span></td></tr>"
            f"    <tr><td style='color:#64748b;font-weight:600;padding:3px 0;vertical-align:top;border-top:1px solid #f1f5f9;'>让球盘</td>"
            f"        <td style='padding:3px 0;border-top:1px solid #f1f5f9;'>竞彩({html.escape(ah.get('goal_line') or '0')}) <b>{_fmt_odds(ah.get('jc_hhad_odds'), 2)}</b> ｜ 平博亚盘主线 <b>{html.escape(ma_txt)}</b><br/>"
            f"        <span style='color:#475569;'>等价概率 {_fmt_pcts(ah.get('equiv_fair_probs'))} ｜ 竞彩返还 {_fmt_pcts(ah.get('jc_hhad_item_payouts'))}</span></td></tr>"
            f"    <tr><td style='color:#64748b;font-weight:600;padding:3px 0;vertical-align:top;border-top:1px solid #f1f5f9;'>大小/总进球</td>"
            f"        <td style='padding:3px 0;border-top:1px solid #f1f5f9;'>平博 <b>{html.escape(ou_txt)}</b> (大2.5: {pin_o25_txt}) ｜ 竞彩均值 <b>{jc_mean_txt}</b> (大2.5折算 {jc_o25_txt}){ttg_detail_line}{eg_extra}</td></tr>"
            f"    <tr><td style='color:#64748b;font-weight:600;padding:3px 0;vertical-align:top;border-top:1px solid #f1f5f9;'>精确比分</td>"
            f"        <td style='padding:3px 0;border-top:1px solid #f1f5f9;color:#334155;'>Top8：{cs_line}{cs_highlights}</td></tr>"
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
  </div>
</body></html>"""


def send_email_report(
    run_time_bj: str,
    analyses: list[dict],
    warnings: list[str] | None = None,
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
    html_body = build_email_html(run_time_bj, analyses, warnings)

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
