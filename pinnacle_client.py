"""
平博 (Pinnacle Guest Arcadia API) 全玩法赔率抓取器（免 API Key）

支持提取同场比赛：
1. 胜平负 (1X2, period=0 moneyline)
2. 让球盘 (Asian Handicap period=0 spread 全部盘口线 + 平衡主盘口 + 3-Way Handicap 欧式让球)
3. 大小球 (period=0 total 全部盘口线 + 2.5 球与平衡主盘口 + Exact Total Goals 总进球)
4. 精确比分 (Correct Score)
"""

from __future__ import annotations

import json
import re
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from typing import Any

from team_matcher import LEAGUE_TO_PINNACLE_KEYWORDS, cn_to_en, league_matches, norm_en, teams_match

PINNACLE_BASE = "https://guest.api.arcadia.pinnacle.com/0.1"
SOCCER_SPORT_ID = 29


def _get_json(path: str, timeout: int = 15) -> Any:
    url = f"{PINNACLE_BASE}{path}"
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/124.0.0.0 Safari/537.36",
            "Accept": "application/json",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def american_to_decimal(price: float | int | None) -> float | None:
    if price is None:
        return None
    try:
        p = float(price)
    except (TypeError, ValueError):
        return None
    if p == 0:
        return None
    if p > 0:
        return round(1.0 + p / 100.0, 3)
    return round(1.0 + 100.0 / abs(p), 3)


def _parse_iso_ts(raw: str | None) -> float | None:
    if not raw or not isinstance(raw, str):
        return None
    try:
        return datetime.fromisoformat(raw.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def fetch_active_soccer_leagues() -> list[dict]:
    data = _get_json(f"/sports/{SOCCER_SPORT_ID}/leagues?all=false")
    return [lg for lg in (data or []) if isinstance(lg, dict) and (lg.get("matchupCount") or 0) > 0]


def fetch_league_bundle(league_id: int) -> dict:
    matchups = _get_json(f"/leagues/{league_id}/matchups") or []
    markets = _get_json(f"/leagues/{league_id}/markets/straight") or []
    if not isinstance(matchups, list):
        matchups = []
    if not isinstance(markets, list):
        markets = []
    return {"matchups": matchups, "markets": markets}


def fetch_related_straight_markets(matchup_id: int) -> list[dict]:
    """联赛大包偶发漏掉单场水位时，按比赛补拉关联 straight 盘。"""
    try:
        data = _get_json(f"/matchups/{matchup_id}/markets/related/straight")
    except Exception:
        return []
    if not isinstance(data, list):
        return []
    return [mk for mk in data if isinstance(mk, dict)]


def _has_full_moneyline(markets: list, mid: int) -> bool:
    for mk in markets or []:
        if not isinstance(mk, dict):
            continue
        if mk.get("matchupId") != mid or mk.get("period") != 0 or mk.get("type") != "moneyline":
            continue
        des = {pr.get("designation") for pr in (mk.get("prices") or []) if isinstance(pr, dict)}
        if {"home", "draw", "away"} <= des:
            return True
    return False


def _merge_markets(base: list, extra: list) -> list:
    if not extra:
        return list(base or [])
    extra_ids = {mk.get("matchupId") for mk in extra}
    kept = [mk for mk in (base or []) if isinstance(mk, dict) and mk.get("matchupId") not in extra_ids]
    return kept + extra


_PRICE_KEYS = (
    "1x2",
    "ah_lines",
    "main_ah",
    "three_way_handicap",
    "ou_lines",
    "main_ou",
    "ou_25",
    "exact_goals",
    "correct_score",
)


def fill_missing_pinnacle_from_history(pin: dict | None, series: list[dict] | None) -> dict | None:
    """本场已匹配但三项盘整包为空时，沿用最近一笔有效平博水位，避免误报缺平博。"""
    if not pin or pin.get("1x2"):
        return pin
    for rec in reversed(series or []):
        prev = (rec or {}).get("pinnacle") or {}
        if not prev.get("1x2"):
            continue
        healed = dict(pin)
        for k in _PRICE_KEYS:
            if not healed.get(k) and prev.get(k):
                healed[k] = prev[k]
        if healed.get("1x2"):
            healed["odds_carried_forward"] = True
            return healed
    return pin


def _extract_correct_score(special_matchups: list[dict], markets_by_mid: dict[int, list[dict]], home_name: str, away_name: str) -> dict[str, float]:
    h_norm, a_norm = norm_en(home_name), norm_en(away_name)
    scores: dict[str, float] = {}
    for m in special_matchups:
        sp = m.get("special") or {}
        if sp.get("description") != "Correct Score":
            continue
        p_map = {p.get("id"): p.get("name", "") for p in (m.get("participants") or [])}
        for mk in markets_by_mid.get(m.get("id"), []):
            if mk.get("status") != "open" and mk.get("status") is not None:
                continue
            for pr in mk.get("prices") or []:
                lbl = p_map.get(pr.get("participantId"), "")
                dec = american_to_decimal(pr.get("price"))
                if not lbl or dec is None:
                    continue
                # Format: "TeamA X, TeamB Y"
                parts = [x.strip() for x in lbl.split(",")]
                if len(parts) != 2:
                    continue
                m1 = re.match(r"^(.*?)\s+(\d+)$", parts[0])
                m2 = re.match(r"^(.*?)\s+(\d+)$", parts[1])
                if not m1 or not m2:
                    continue
                t1, g1 = norm_en(m1.group(1)), int(m1.group(2))
                t2, g2 = norm_en(m2.group(1)), int(m2.group(2))
                if (t1 in h_norm or h_norm in t1) and (t2 in a_norm or a_norm in t2):
                    scores[f"{g1}:{g2}"] = dec
                elif (t1 in a_norm or a_norm in t1) and (t2 in h_norm or h_norm in t2):
                    scores[f"{g2}:{g1}"] = dec
    return scores


def _extract_three_way_handicaps(special_matchups: list[dict], markets_by_mid: dict[int, list[dict]], home_name: str, away_name: str) -> dict[str, list[float]]:
    """提取平博 3-Way Handicap（与竞彩让球胜平负规则完全一致的盘口）。"""
    h_norm, a_norm = norm_en(home_name), norm_en(away_name)
    out: dict[str, list[float]] = {}
    for m in special_matchups:
        sp = m.get("special") or {}
        desc = sp.get("description") or ""
        if not desc.startswith("3-Way Handicap"):
            continue
        p_map = {p.get("id"): p.get("name", "") for p in (m.get("participants") or [])}
        for mk in markets_by_mid.get(m.get("id"), []):
            h_odd = d_odd = a_odd = None
            h_line = None
            for pr in mk.get("prices") or []:
                lbl = p_map.get(pr.get("participantId"), "")
                dec = american_to_decimal(pr.get("price"))
                if not lbl or dec is None:
                    continue
                if lbl.startswith("Draw"):
                    d_odd = dec
                    continue
                m_pt = re.match(r"^(.*?)\s*\(([+-]?\d+)\)\s*$", lbl)
                if not m_pt:
                    continue
                t_norm, line_val = norm_en(m_pt.group(1)), m_pt.group(2)
                if t_norm in h_norm or h_norm in t_norm:
                    h_odd = dec
                    h_line = line_val if line_val.startswith(("+", "-")) else f"+{line_val}"
                elif t_norm in a_norm or a_norm in t_norm:
                    a_odd = dec
            if h_line and h_odd and d_odd and a_odd:
                out[h_line] = [h_odd, d_odd, a_odd]
    return out


def _extract_exact_total_goals(special_matchups: list[dict], markets_by_mid: dict[int, list[dict]]) -> dict[str, float]:
    out: dict[str, float] = {}
    for m in special_matchups:
        sp = m.get("special") or {}
        if sp.get("description") != "Exact Total Goals":
            continue
        p_map = {p.get("id"): p.get("name", "") for p in (m.get("participants") or [])}
        for mk in markets_by_mid.get(m.get("id"), []):
            for pr in mk.get("prices") or []:
                lbl = str(p_map.get(pr.get("participantId"), "")).strip()
                dec = american_to_decimal(pr.get("price"))
                if lbl and dec is not None:
                    out[lbl] = dec
    return out


def match_pinnacle_events(jc_matches: list[dict]) -> dict[str, dict]:
    """
    为一组竞彩赛事匹配平博同场比赛，返回 {jc_key: pinnacle_data}。
    同一联赛仅请求一次 Pinnacle endpoints。
    """
    if not jc_matches:
        return {}
    try:
        leagues = fetch_active_soccer_leagues()
    except Exception:
        return {}

    league_cache: dict[int, dict] = {}
    results: dict[str, dict] = {}

    for jc in jc_matches:
        jc_lg = jc.get("league", "")
        jc_home = jc.get("home", "")
        jc_away = jc.get("away", "")
        ko_ts = jc.get("kickoff_ts")
        h_en, a_en = cn_to_en(jc_home), cn_to_en(jc_away)
        if not h_en and not a_en:
            continue

        cand_leagues = [lg for lg in leagues if league_matches(jc_lg, lg.get("name", ""))]
        if not cand_leagues:
            if not (h_en and a_en):
                continue
            cand_leagues = leagues[:25]

        matched_bundle = None
        matched_reg = None
        matched_lg_name = ""
        fallback_hits: list[tuple[dict, dict, str]] = []

        for lg in cand_leagues:
            lid = lg["id"]
            if lid not in league_cache:
                try:
                    league_cache[lid] = fetch_league_bundle(lid)
                except Exception:
                    league_cache[lid] = {"matchups": [], "markets": []}
            bundle = league_cache[lid]
            for m in bundle["matchups"]:
                if m.get("type") != "matchup":
                    continue
                if m.get("units") and m.get("units") != "Regular":
                    continue
                parts = m.get("participants") or []
                home_p = next((p for p in parts if p.get("alignment") == "home"), None)
                away_p = next((p for p in parts if p.get("alignment") == "away"), None)
                if not home_p or not away_p:
                    continue
                h_raw, a_raw = home_p.get("name", ""), away_p.get("name", "")
                if "(" in h_raw or "(" in a_raw:
                    continue
                pin_ts = _parse_iso_ts(m.get("startTime"))
                if h_en and a_en:
                    if not (teams_match(jc_home, h_raw) and teams_match(jc_away, a_raw)):
                        continue
                    if ko_ts and pin_ts and abs(pin_ts - ko_ts) > 6 * 3600:
                        continue
                    matched_bundle = bundle
                    matched_reg = m
                    matched_lg_name = lg.get("name", "")
                    break
                elif jc_lg in LEAGUE_TO_PINNACLE_KEYWORDS and ko_ts and pin_ts and abs(pin_ts - ko_ts) <= 2 * 3600:
                    # 若某支冷门/升班马中文名暂未入字典，但在同一明确联赛、同一开球时间(±2h)、同一主客位上对手唯一匹配，则安全兜底
                    if (h_en and teams_match(jc_home, h_raw)) or (a_en and teams_match(jc_away, a_raw)):
                        fallback_hits.append((bundle, m, lg.get("name", "")))
            if matched_reg:
                break

        if not matched_reg and len(fallback_hits) == 1:
            matched_bundle, matched_reg, matched_lg_name = fallback_hits[0]

        if not matched_reg or not matched_bundle:
            continue

        mid = matched_reg["id"]
        markets = matched_bundle.get("markets") or []
        if not isinstance(markets, list):
            markets = []
            matched_bundle["markets"] = markets
        if not _has_full_moneyline(markets, mid):
            extra = fetch_related_straight_markets(mid)
            if extra:
                markets = _merge_markets(markets, extra)
                matched_bundle["markets"] = markets

        parts = matched_reg.get("participants") or []
        home_p = next(p for p in parts if p.get("alignment") == "home")
        away_p = next(p for p in parts if p.get("alignment") == "away")
        home_name, away_name = home_p.get("name", ""), away_p.get("name", "")

        markets_by_mid: dict[int, list[dict]] = {}
        for mk in matched_bundle["markets"]:
            markets_by_mid.setdefault(mk.get("matchupId"), []).append(mk)

        # 关联 specials（通过 parentId == mid）
        specials = [
            m for m in matched_bundle["matchups"]
            if m.get("type") == "special" and m.get("parentId") == mid
        ]

        had_1x2: list[float] | None = None
        ah_lines: list[dict] = []
        ou_lines: list[dict] = []

        for mk in markets_by_mid.get(mid, []):
            if mk.get("period") != 0:
                continue
            mtype = mk.get("type")
            prices = mk.get("prices") or []
            if mtype == "moneyline":
                p_by_des = {pr.get("designation"): american_to_decimal(pr.get("price")) for pr in prices}
                h_o, d_o, a_o = p_by_des.get("home"), p_by_des.get("draw"), p_by_des.get("away")
                if h_o and d_o and a_o:
                    had_1x2 = [h_o, d_o, a_o]
            elif mtype == "spread":
                p_by_des = {pr.get("designation"): pr for pr in prices}
                hp, ap = p_by_des.get("home"), p_by_des.get("away")
                if hp and ap:
                    h_o, a_o = american_to_decimal(hp.get("price")), american_to_decimal(ap.get("price"))
                    pt = hp.get("points")
                    if h_o and a_o and pt is not None:
                        ah_lines.append({"line": float(pt), "home": h_o, "away": a_o, "is_alt": bool(mk.get("isAlternate"))})
            elif mtype == "total":
                p_by_des = {pr.get("designation"): pr for pr in prices}
                ov, un = p_by_des.get("over"), p_by_des.get("under")
                if ov and un:
                    ov_o, un_o = american_to_decimal(ov.get("price")), american_to_decimal(un.get("price"))
                    pt = ov.get("points")
                    if ov_o and un_o and pt is not None:
                        ou_lines.append({"line": float(pt), "over": ov_o, "under": un_o, "is_alt": bool(mk.get("isAlternate"))})

        ah_lines.sort(key=lambda x: x["line"])
        ou_lines.sort(key=lambda x: x["line"])

        # 主盘口：优先取非 alternate，或水差最小
        main_ah = min(ah_lines, key=lambda x: (x["is_alt"], abs(x["home"] - x["away"]))) if ah_lines else None
        main_ou = min(ou_lines, key=lambda x: (x["is_alt"], abs(x["over"] - x["under"]))) if ou_lines else None
        ou_25 = next((x for x in ou_lines if abs(x["line"] - 2.5) < 1e-6), None)

        three_way = _extract_three_way_handicaps(specials, markets_by_mid, home_name, away_name)
        exact_goals = _extract_exact_total_goals(specials, markets_by_mid)
        correct_score = _extract_correct_score(specials, markets_by_mid, home_name, away_name)

        results[jc["key"]] = {
            "matchup_id": mid,
            "league_en": matched_lg_name,
            "home_en": home_name,
            "away_en": away_name,
            "start_time": matched_reg.get("startTime"),
            "1x2": had_1x2,
            "ah_lines": ah_lines,
            "main_ah": main_ah,
            "three_way_handicap": three_way,
            "ou_lines": ou_lines,
            "main_ou": main_ou,
            "ou_25": ou_25,
            "exact_goals": exact_goals,
            "correct_score": correct_score,
        }

    return results
