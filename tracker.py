"""
主调度入口：定时抓取竞彩与平博同场比赛四玩法赔率、记录水位时序、分析风险并生成报告。
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

from ai_attribution import enrich_analyses_with_ai
from emailer import send_email_report
from jingcai_client import fetch_jingcai_matches
from pinnacle_client import fill_missing_pinnacle_from_history, match_pinnacle_events
from report_builder import build_html_dashboard, build_markdown_report
from risk_analyzer import analyze_match
from settlement import (
    bootstrap_ledger_from_snapshots,
    record_prematch_signals,
    settle_ledger,
    summarize_ledger,
)

BJ_TZ = timezone(timedelta(hours=8))
BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
SNAP_DIR = DATA_DIR / "snapshots"
HISTORY_FILE = DATA_DIR / "odds_history.json"
AI_CACHE_FILE = DATA_DIR / "ai_cache.json"
LEDGER_FILE = DATA_DIR / "signal_ledger.json"
LATEST_JSON_FILE = DATA_DIR / "latest_analysis.json"
OKOOO_FILE = DATA_DIR / "okooo_signals.json"
REPORT_MD_FILE = BASE_DIR / "reports" / "latest_report.md"
DOCS_HTML_FILE = BASE_DIR / "docs" / "index.html"


def _load_json(path: Path, default):
    if path.exists():
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            return default
    return default


def _save_json(path: Path, payload) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def _apply_okooo(analyses: list[dict], now_bj: datetime) -> None:
    doc = _load_json(OKOOO_FILE, {})
    matches = doc.get("matches") or {}
    if not isinstance(matches, dict) or not matches:
        return
    try:
        age = (now_bj - datetime.fromisoformat(str(doc.get("updated_at") or ""))).total_seconds()
    except Exception:
        return
    if age < 0 or age > 6 * 3600:
        return
    for analysis in analyses:
        hit = matches.get(analysis.get("match_key"))
        if isinstance(hit, dict) and any(hit.get(key) for key in ("euro_line", "ah_line", "goals_line")):
            analysis["okooo"] = {
                "euro_line": hit.get("euro_line") or "",
                "ah_line": hit.get("ah_line") or "",
                "goals_line": hit.get("goals_line") or "",
            }


def _resolve_init_rec(series: list[dict]) -> dict | None:
    """提取真初盘基准：优先取 series[0]，若首轮平博或某子玩法尚未开盘，则回溯取该字段首次出现的记录。"""
    if not series:
        return None
    base_jc = dict(series[0].get("jc") or {})
    base_pin = dict(series[0].get("pinnacle") or {})
    for field in ("had", "goal_line", "hhad", "ttg", "crs"):
        if not base_jc.get(field):
            for rec in series[1:]:
                val = (rec.get("jc") or {}).get(field)
                if val:
                    base_jc[field] = val
                    break
    for field in ("matchup_id", "1x2", "main_ah", "three_way_handicap", "main_ou", "ou_25", "exact_goals", "correct_score"):
        if not base_pin.get(field):
            for rec in series[1:]:
                val = (rec.get("pinnacle") or {}).get(field)
                if val:
                    base_pin[field] = val
                    break
    return {"ts": series[0].get("ts"), "jc": base_jc, "pinnacle": base_pin}


def _trim_history_series(series: list[dict], max_len: int = 72) -> list[dict]:
    """固定保留第一口真初盘 series[0]（及首口平博初盘）+ 最近变盘节点，总长不超过 max_len。"""
    if len(series) <= max_len:
        return series
    first_pin_idx = next(
        (i for i, r in enumerate(series) if (r.get("pinnacle") or {}).get("1x2")),
        None,
    )
    tail_start_with_one_pin = len(series) - (max_len - 1)
    if first_pin_idx is not None and 0 < first_pin_idx < tail_start_with_one_pin:
        return [series[0], series[first_pin_idx]] + series[-(max_len - 2):]
    return [series[0]] + series[-(max_len - 1):]


def run_once(include_ended: bool = False, send_email: bool | None = None) -> dict:
    now_bj = datetime.now(BJ_TZ)
    run_ts = now_bj.isoformat(timespec="seconds")
    run_hm = now_bj.strftime("%Y-%m-%d %H:%M")

    prev_latest = _load_json(LATEST_JSON_FILE, {})
    prev_updated_raw = str(prev_latest.get("updated_at") or "").strip()

    jc_matches, warnings = fetch_jingcai_matches(include_ended=include_ended)
    pin_map = match_pinnacle_events(jc_matches) if jc_matches else {}

    history: dict = _load_json(HISTORY_FILE, {})
    ledger: dict = _load_json(LEDGER_FILE, {})
    bootstrap_ledger_from_snapshots(ledger, SNAP_DIR)

    analyses: list[dict] = []
    snap_records: list[dict] = []
    changed_count = 0

    for jc in jc_matches:
        key = jc["key"]
        series: list[dict] = history.get(key) or []
        pin = fill_missing_pinnacle_from_history(pin_map.get(key), series)

        init_rec = _resolve_init_rec(series)
        prev_rec = series[-1] if series else None

        cur_rec = {
            "ts": run_ts,
            "jc": {
                "had": jc.get("had"),
                "goal_line": jc.get("goal_line"),
                "hhad": jc.get("hhad"),
                "ttg": jc.get("ttg"),
                "crs": jc.get("crs"),
            },
            "pinnacle": {
                "matchup_id": (pin or {}).get("matchup_id"),
                "1x2": (pin or {}).get("1x2"),
                "main_ah": (pin or {}).get("main_ah"),
                "three_way_handicap": (pin or {}).get("three_way_handicap"),
                "main_ou": (pin or {}).get("main_ou"),
                "ou_25": (pin or {}).get("ou_25"),
                "exact_goals": (pin or {}).get("exact_goals"),
                "correct_score": (pin or {}).get("correct_score"),
            },
        }

        analysis = analyze_match(jc, pin, prev_rec=prev_rec, init_rec=init_rec, series=series)
        analyses.append(analysis)
        record_prematch_signals(ledger, analysis, run_ts)

        should_append = (
            not series
            or series[-1].get("jc") != cur_rec["jc"]
            or series[-1].get("pinnacle") != cur_rec["pinnacle"]
        )
        if should_append:
            changed_count += 1
            series.append(cur_rec)
            history[key] = _trim_history_series(series, max_len=72)

        snap_records.append({
            "ts": run_ts,
            "match_key": key,
            "match_num": jc.get("match_num"),
            "league": jc.get("league"),
            "home": jc.get("home"),
            "away": jc.get("away"),
            "kickoff_str": jc.get("kickoff_str"),
            "snapshot": cur_rec,
            "analysis": analysis,
        })

    _apply_okooo(analyses, now_bj)

    newly_settled = settle_ledger(ledger, now_bj=now_bj)
    ledger_summary = summarize_ledger(ledger)
    _save_json(LEDGER_FILE, ledger)

    analyses, ai_stats = enrich_analyses_with_ai(analyses, AI_CACHE_FILE)

    cutoff = (now_bj - timedelta(days=7)).timestamp()
    cleaned_history = {}
    for k, recs in history.items():
        if not recs:
            continue
        try:
            last_t = datetime.fromisoformat(recs[-1]["ts"]).timestamp()
            if last_t >= cutoff:
                cleaned_history[k] = recs
        except Exception:
            cleaned_history[k] = recs

    _save_json(HISTORY_FILE, cleaned_history)
    _save_json(LATEST_JSON_FILE, {
        "updated_at": run_ts,
        "match_count": len(analyses),
        "pinnacle_matched": sum(1 for a in analyses if a["matched_pinnacle"]),
        "ai_stats": ai_stats,
        "ledger_summary": ledger_summary,
        "warnings": warnings,
        "analyses": analyses,
    })

    if snap_records:
        SNAP_DIR.mkdir(parents=True, exist_ok=True)
        snap_file = SNAP_DIR / f"{now_bj.strftime('%Y-%m-%d')}.jsonl"
        with snap_file.open("a", encoding="utf-8") as f:
            for rec in snap_records:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")

    REPORT_MD_FILE.parent.mkdir(parents=True, exist_ok=True)
    REPORT_MD_FILE.write_text(build_markdown_report(run_hm, analyses, warnings, ledger_summary=ledger_summary), encoding="utf-8")

    DOCS_HTML_FILE.parent.mkdir(parents=True, exist_ok=True)
    DOCS_HTML_FILE.write_text(build_html_dashboard(run_hm, analyses, warnings, ledger_summary=ledger_summary), encoding="utf-8")

    print(
        f"[{run_hm} BJ] 完成：竞彩在售 {len(analyses)} 场，"
        f"匹配平博 {sum(1 for a in analyses if a['matched_pinnacle'])} 场，变化 {changed_count} 场 · "
        f"新结算 {newly_settled} 场(累计{ledger_summary['settled_count']}场) · AI归因：{ai_stats['note']}"
    )

    if send_email is None:
        send_flag = os.getenv("SEND_EMAIL", "true").strip().lower() not in ("0", "false", "no")
    else:
        send_flag = send_email
    change_only = os.getenv("EMAIL_ON_CHANGE_ONLY", "").strip().lower() in ("1", "true", "yes")
    is_schedule = os.getenv("GITHUB_EVENT_NAME", "").strip() == "schedule"
    chained = os.getenv("CHAINED", "").strip().lower() in ("1", "true", "yes")
    recent_sent = False
    if (is_schedule or chained) and prev_updated_raw:
        try:
            age_sec = now_bj.timestamp() - datetime.fromisoformat(prev_updated_raw).timestamp()
            if 0 <= age_sec < 12 * 60:
                recent_sent = True
        except Exception:
            pass

    email_status = "未触发邮件发送"
    if send_flag:
        if recent_sent:
            email_status = "12分钟内已采集过，跳过重复发信"
        elif change_only and changed_count == 0:
            email_status = "水位无变化且开启 EMAIL_ON_CHANGE_ONLY，跳过发信"
        else:
            _, email_status = send_email_report(run_hm, analyses, warnings, ledger_summary=ledger_summary)
        print(f"[邮件] {email_status}")

    return {
        "analyses": analyses,
        "warnings": warnings,
        "changed_count": changed_count,
        "email_status": email_status,
        "ledger_summary": ledger_summary,
    }


if __name__ == "__main__":
    inc_end = os.getenv("INCLUDE_ENDED", "").strip() in ("1", "true", "yes")
    run_once(include_ended=inc_end)
