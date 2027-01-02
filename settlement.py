"""
赛果自动回填与信号实盘命中率/ROI 统计模块（免 API Key，直接抓取 500 彩票网完场 90 分钟比分）。

核心目的：
- 在赛前自动锁存每场比赛触发过的风险标签与总进球/让球差价信号（杜绝事后幸存者偏差）；
- 完赛后自动回填 90 分钟常规时间比分，滚动统计各实战策略信号的真实命中率与模拟平注 ROI。
"""

from __future__ import annotations

import gzip
import html as html_lib
import json
import re
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

from risk_analyzer import analyze_match

BJ_TZ = timezone(timedelta(hours=8))


def fetch_500_finished_scores(dates: list[str] | None = None, timeout: int = 10) -> dict[str, str]:
    """
    从 live.500.com/jczq.php 拉取已完场（status="4"，90分钟常规时间）比分。
    返回 {match_key_or_num_home: "hg:ag"}。
    """
    urls = ["https://live.500.com/jczq.php"]
    for d in (dates or []):
        u = f"https://live.500.com/jczq.php?e={d}"
        if u not in urls:
            urls.append(u)

    scores: dict[str, str] = {}
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/124.0.0.0 Safari/537.36",
        "Referer": "https://live.500.com/",
    }
    for url in urls:
        try:
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read().decode("gbk", errors="ignore")
            txt = html_lib.unescape(raw)
        except Exception:
            continue

        for tr in re.findall(r'<tr[^>]*fid="\d+"[^>]*>.*?</tr>', txt, re.S):
            st = re.search(r'status="(\d+)"', tr)
            if not st or st.group(1) != "4":
                continue
            gy = re.search(r'gy="([^"]+)"', tr)
            mn = re.search(r"(周[一二三四五六日]\d{3})", tr)
            hg = re.search(r'class="clt1"[^>]*>\s*(\d+)\s*<', tr)
            ag = re.search(r'class="clt3"[^>]*>\s*(\d+)\s*<', tr)
            if not (gy and mn and hg and ag):
                continue
            parts = [p.strip() for p in gy.group(1).split(",")]
            if len(parts) < 3:
                continue
            _, home, away = parts[0], parts[1], parts[2]
            sc = f"{int(hg.group(1))}:{int(ag.group(1))}"
            scores[f"{mn.group(1)}_{home}_{away}"] = sc
            scores[f"{mn.group(1)}_{home}"] = sc
    return scores


def record_prematch_signals(ledger: dict, analysis: dict, run_ts: str) -> None:
    """将单场比赛当前赛前分析与触发信号写入/更新至账本（已结算场次不再覆盖）。"""
    matches = ledger.setdefault("matches", {})
    key = analysis["match_key"]
    entry = matches.get(key) or {
        "match_key": key,
        "match_num": analysis.get("match_num", ""),
        "league": analysis.get("league", ""),
        "home": analysis.get("home", ""),
        "away": analysis.get("away", ""),
        "kickoff_str": analysis.get("kickoff_str", ""),
        "first_seen": run_ts,
        "signals": {},
        "settled": False,
    }
    if entry.get("settled"):
        return

    r = analysis.get("risk") or {}
    a1 = analysis.get("1x2") or {}
    ah = analysis.get("handicap") or {}
    tot = analysis.get("totals") or {}

    entry["updated_at"] = run_ts
    entry["matched_pinnacle"] = bool(analysis.get("matched_pinnacle"))
    entry["risk_level"] = r.get("risk_level")
    entry["risk_score"] = r.get("risk_score")
    entry["market_tag"] = r.get("market_tag") or ""
    entry["favorite"] = r.get("favorite")
    entry["favorite_prob"] = r.get("favorite_prob")
    entry["jc_odds"] = a1.get("jc_odds")
    entry["pin_odds"] = a1.get("pin_odds")
    entry["goal_line"] = ah.get("goal_line")

    sigs = entry.setdefault("signals", {})

    # 临场最新定性状态（随最新盘口更新）
    if analysis.get("matched_pinnacle") and r.get("favorite"):
        sigs["final_low_risk"] = r.get("risk_level") == "低风险"
        sigs["final_high_trap"] = (r.get("market_tag") == "高危诱盘") or ((r.get("risk_score") or 0) >= 60)
        sigs["final_chicken_rib"] = r.get("market_tag") == "竞彩鸡肋盘"

    # 过程锁存型窗口信号（只要盘中触发过即保留首次触发时的赔率快照）
    shift_tag = tot.get("ttg_shift_tag") or ""
    if shift_tag == "外盘大球先行·竞彩滞后" and "ttg_early_lag_over" not in sigs:
        pin_o25 = (tot.get("pin_ou25") or {}).get("over")
        sigs["ttg_early_lag_over"] = {
            "ts": run_ts,
            "pin_ou25_over": pin_o25,
            "jc_6plus_odd": tot.get("jc_6plus_odd"),
        }
    if shift_tag == "单边防大球" and "ttg_unilateral_over" not in sigs:
        pin_o25 = (tot.get("pin_ou25") or {}).get("over")
        sigs["ttg_unilateral_over"] = {"ts": run_ts, "pin_ou25_over": pin_o25}
    if shift_tag == "单边防小球" and "ttg_unilateral_under" not in sigs:
        pin_u25 = (tot.get("pin_ou25") or {}).get("under")
        sigs["ttg_unilateral_under"] = {"ts": run_ts, "pin_ou25_under": pin_u25}

    # 让球超高返还值博项（单项返还 >= 94%，锁存最高返还那一项及赔率）
    hhad_pays = ah.get("jc_hhad_item_payouts") or []
    hhad_odds = ah.get("jc_hhad_odds") or []
    gl_str = ah.get("goal_line") or ""
    if len(hhad_pays) == 3 and len(hhad_odds) == 3 and gl_str:
        best_i = max(range(3), key=lambda i: hhad_pays[i])
        if hhad_pays[best_i] >= 0.94:
            sigs["hhad_high_value"] = {
                "ts": run_ts,
                "side_idx": best_i,
                "side_label": ("让胜", "让平", "让负")[best_i],
                "goal_line": gl_str,
                "jc_odd": hhad_odds[best_i],
                "payout": hhad_pays[best_i],
            }

    matches[key] = entry


def _iter_snapshot_lines(snap_dir: Path):
    """按日期升序遍历 snapshots 目录中的 .jsonl / .jsonl.gz（同日并存时优先读取 .jsonl）。"""
    if not snap_dir.exists():
        return
    by_date: dict[str, Path] = {}
    for fp in sorted(snap_dir.glob("*.jsonl.gz")):
        by_date[fp.name[:-9]] = fp
    for fp in sorted(snap_dir.glob("*.jsonl")):
        by_date[fp.name[:-6]] = fp
    for _, fp in sorted(by_date.items()):
        if fp.name.endswith(".gz"):
            with gzip.open(fp, "rt", encoding="utf-8") as f:
                for line in f:
                    yield line
        else:
            for line in fp.read_text(encoding="utf-8").splitlines():
                yield line


def bootstrap_ledger_from_snapshots(ledger: dict, snap_dir: Path) -> None:
    """首次建账时从历史 snapshots/*.jsonl(.gz) 按时序回放，还原真实的盘中与临场信号。"""
    if ledger.get("bootstrapped") or not snap_dir.exists():
        return
    by_match: dict[str, list[dict]] = {}
    for line in _iter_snapshot_lines(snap_dir):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except Exception:
            continue
        mk = row.get("match_key")
        if mk and isinstance(row.get("snapshot"), dict):
            by_match.setdefault(mk, []).append(row)

    for mk, rows in by_match.items():
        series: list[dict] = []
        for r in rows:
            snap = r["snapshot"]
            jc_raw = snap.get("jc") or {}
            pin_raw = snap.get("pinnacle") or {}
            jc_obj = {
                "key": mk,
                "match_num": r.get("match_num", ""),
                "league": r.get("league", ""),
                "home": r.get("home", ""),
                "away": r.get("away", ""),
                "kickoff_str": r.get("kickoff_str", ""),
                **jc_raw,
            }
            init_rec = series[0] if series else None
            prev_rec = series[-1] if series else None
            ana = analyze_match(jc_obj, pin_raw, prev_rec=prev_rec, init_rec=init_rec, series=series)
            record_prematch_signals(ledger, ana, r.get("ts", ""))
            series.append(snap)
    ledger["bootstrapped"] = True


def settle_ledger(ledger: dict, now_bj: datetime | None = None, score_map: dict[str, str] | None = None) -> int:
    """对账本中未结算场次自动匹配完场比分并结算，返回本次新增结算场次数。"""
    ref_bj = now_bj or datetime.now(BJ_TZ)
    matches = ledger.get("matches") or {}
    unsettled = [m for m in matches.values() if not m.get("settled")]
    if not unsettled:
        return 0

    if score_map is None:
        dates = [
            ref_bj.strftime("%Y-%m-%d"),
            (ref_bj - timedelta(days=1)).strftime("%Y-%m-%d"),
            (ref_bj - timedelta(days=2)).strftime("%Y-%m-%d"),
        ]
        score_map = fetch_500_finished_scores(dates)
    if not score_map:
        return 0

    newly_settled = 0
    for m in unsettled:
        mk = m["match_key"]
        sc = score_map.get(mk) or score_map.get(f"{m.get('match_num')}_{m.get('home')}")
        if not sc or ":" not in sc:
            continue
        hg, ag = map(int, sc.split(":"))
        res_1x2 = "主胜" if hg > ag else ("平局" if hg == ag else "客胜")
        m["settled"] = True
        m["score"] = sc
        m["total_goals"] = hg + ag
        m["result_1x2"] = res_1x2
        m["over25_hit"] = (hg + ag) >= 3
        if m.get("favorite"):
            m["fav_hit"] = res_1x2 == m["favorite"]
        newly_settled += 1
    return newly_settled


def summarize_ledger(ledger: dict) -> dict:
    """汇总各项实战信号的累计命中率与模拟 ROI。"""
    settled = [m for m in (ledger.get("matches") or {}).values() if m.get("settled") and m.get("matched_pinnacle")]
    items: list[dict] = []

    def _add(name: str, desc: str, n: int, hits: int, roi_pct: float | None = None):
        if n <= 0:
            return
        items.append({
            "name": name,
            "desc": desc,
            "count": n,
            "hits": hits,
            "hit_rate": round(hits / n * 100.0, 1),
            "roi_pct": round(roi_pct, 1) if roi_pct is not None else None,
        })

    # 1) 低风险稳胆 (<35分) -> 热门胜出率
    low_m = [m for m in settled if (m.get("signals") or {}).get("final_low_risk")]
    _add("低风险稳胆(<35分)", "热门正路胜率", len(low_m), sum(1 for m in low_m if m.get("fav_hit")))

    # 2) 高危诱盘/高风险(>=60分) -> 热门不胜(爆冷)率
    trap_m = [m for m in settled if (m.get("signals") or {}).get("final_high_trap")]
    _add("高危诱盘/高风险", "热门爆冷不胜率", len(trap_m), sum(1 for m in trap_m if m.get("fav_hit") is False))

    # 3) 竞彩鸡肋盘 -> 热门正路胜率（验证不宜盲反）
    rib_m = [m for m in settled if (m.get("signals") or {}).get("final_chicken_rib")]
    _add("竞彩鸡肋盘", "热门仍胜出率(勿盲反)", len(rib_m), sum(1 for m in rib_m if m.get("fav_hit")))

    # 4) 外盘大球先行·竞彩滞后 -> 大2.5球命中率
    lag_m = [m for m in settled if "ttg_early_lag_over" in (m.get("signals") or {})]
    _add("外盘大球先行·竞彩滞后", "大2.5球(≥3球)命中率", len(lag_m), sum(1 for m in lag_m if m.get("over25_hit")))

    # 5) 总进球单边防大球 (0~2↑·4~7+↓) -> 大2.5球命中率
    uni_o = [m for m in settled if "ttg_unilateral_over" in (m.get("signals") or {})]
    _add("总进球单边防大球", "大2.5球(≥3球)命中率", len(uni_o), sum(1 for m in uni_o if m.get("over25_hit")))

    # 6) 总进球单边防小球 -> 小2.5球命中率
    uni_u = [m for m in settled if "ttg_unilateral_under" in (m.get("signals") or {})]
    _add("总进球单边防小球", "小2.5球(≤2球)命中率", len(uni_u), sum(1 for m in uni_u if not m.get("over25_hit")))

    # 7) 让球高返还值博 (单项返还 >= 94%) -> 实际命中率与竞彩平注 ROI
    hh_m = []
    hh_hits = 0
    hh_ret = 0.0
    for m in settled:
        hv = (m.get("signals") or {}).get("hhad_high_value")
        if not hv or ":" not in (m.get("score") or ""):
            continue
        try:
            gl = int(hv["goal_line"])
            hg, ag = map(int, m["score"].split(":"))
        except ValueError:
            continue
        adj = hg + gl - ag
        actual_idx = 0 if adj > 0 else (1 if adj == 0 else 2)
        hit = actual_idx == hv["side_idx"]
        hh_m.append(m)
        if hit:
            hh_hits += 1
            hh_ret += float(hv["jc_odd"])
    hh_roi = ((hh_ret - len(hh_m)) / len(hh_m) * 100.0) if hh_m else None
    _add("让球高返值博(返≥94%)", "竞彩让球命中率", len(hh_m), hh_hits, roi_pct=hh_roi)

    return {
        "settled_count": len(settled),
        "items": items,
    }
