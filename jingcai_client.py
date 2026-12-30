"""
竞彩四玩法赔率抓取器：胜平负 (HAD)、让球胜平负 (HHAD)、总进球 (TTG)、精确比分 (CRS)

默认直接抓取 500 彩票网竞彩页（无需额外密钥），并可选支持体彩官方接口（经中转代理）。
"""

from __future__ import annotations

import os
import re
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone

BJ_TZ = timezone(timedelta(hours=8))
WEEKDAY_CN = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]

JC_URLS = {
    "main": "https://trade.500.com/jczq/",
    "ttg": "https://trade.500.com/jczq/index.php?playid=270",
    "crs": "https://trade.500.com/jczq/index.php?playid=271",
}

TTG_LABELS = ["0球", "1球", "2球", "3球", "4球", "5球", "6球", "7+球"]

CRS_CODE_MAP = {
    "10": "1:0", "20": "2:0", "21": "2:1", "30": "3:0", "31": "3:1", "32": "3:2",
    "40": "4:0", "41": "4:1", "42": "4:2", "50": "5:0", "51": "5:1", "52": "5:2", "90": "胜其它",
    "00": "0:0", "11": "1:1", "22": "2:2", "33": "3:3", "99": "平其它",
    "01": "0:1", "02": "0:2", "12": "1:2", "03": "0:3", "13": "1:3", "23": "2:3",
    "04": "0:4", "14": "1:4", "24": "2:4", "05": "0:5", "15": "1:5", "25": "2:5", "09": "负其它",
}


def _fetch_html(url: str, retries: int = 3, timeout: int = 18) -> str:
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
        "Referer": "https://trade.500.com/",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "zh-CN,zh;q=0.9",
    }
    last_err = None
    for attempt in range(retries):
        try:
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read()
            return raw.decode("gbk", errors="ignore")
        except Exception as exc:
            last_err = exc
            if attempt + 1 < retries:
                time.sleep(1.2 * (attempt + 1))
    raise RuntimeError(f"请求 {url} 失败: {last_err}")


def _extract_row_odds(row_html: str) -> list[float] | None:
    spans = re.findall(r'class="[^"]*betbtn[^"]*"[^>]*>(.*?)</span>', row_html, re.S)
    vals: list[float] = []
    for sp in spans:
        txt = re.sub(r"<[^>]+>", "", sp).replace("&nbsp;", " ").strip()
        m = re.search(r"\d+\.\d{2}", txt)
        if m:
            vals.append(float(m.group(0)))
    if len(vals) >= 3:
        return vals[:3]
    sp_attrs = [float(x) for x in re.findall(r'data-sp="(\d+(?:\.\d+)?)"', row_html)]
    return sp_attrs[:3] if len(sp_attrs) >= 3 else None


def parse_ttg_html(html: str) -> dict[str, dict[str, float]]:
    result: dict[str, dict[str, float]] = {}
    if not html:
        return result
    for m in re.finditer(r'<tr[^>]*data-homesxname="([^"]+)"[^>]*>(.*?)</tr>', html, re.S):
        tr_tag, tr_body = m.group(0), m.group(2)
        hm = re.search(r'data-homesxname="([^"]*)"', tr_tag)
        am = re.search(r'data-awaysxname="([^"]*)"', tr_tag)
        if not hm or not am:
            continue
        key = f"{hm.group(1).strip()}_{am.group(1).strip()}"
        sp = re.findall(r'data-sp="(\d+(?:\.\d+)?)"', tr_body)
        if len(sp) < 8:
            btns = re.findall(r'class="[^"]*betbtn[^"]*"[^>]*>(.*?)</span>', tr_body, re.S)
            sp = [n.group(0) for b in btns if (n := re.search(r"\d+\.\d{2}", re.sub(r"<[^>]+>", "", b)))]
        if len(sp) >= 8:
            result[key] = {TTG_LABELS[i]: float(sp[i]) for i in range(8)}
    return result


def parse_crs_html(html: str) -> dict[str, dict[str, float]]:
    result: dict[str, dict[str, float]] = {}
    if not html:
        return result
    starts = [m.start() for m in re.finditer(r'<tr[^>]*data-homesxname="[^"]+"', html)]
    for i, st in enumerate(starts):
        end = starts[i + 1] if i + 1 < len(starts) else min(st + 25000, len(html))
        chunk = html[st:end]
        hm = re.search(r'data-homesxname="([^"]*)"', chunk)
        am = re.search(r'data-awaysxname="([^"]*)"', chunk)
        if not hm or not am:
            continue
        key = f"{hm.group(1).strip()}_{am.group(1).strip()}"
        scores: dict[str, float] = {}
        for tag in re.findall(r'<[^>]+data-sp="\d+(?:\.\d+)?"[^>]*>', chunk):
            vm = re.search(r'data-value="(\d{2})"', tag)
            sm = re.search(r'data-sp="(\d+(?:\.\d+)?)"', tag)
            if vm and sm and vm.group(1) in CRS_CODE_MAP:
                scores[CRS_CODE_MAP[vm.group(1)]] = float(sm.group(1))
        if not scores:
            for sm in re.finditer(r"(\d:\d|胜其它|平其它|负其它)(?:<[^>]+>|\s){1,40}?(\d{1,3}\.\d{2})", chunk):
                scores[sm.group(1)] = float(sm.group(2))
        if scores:
            result[key] = scores
    return result


def _parse_kickoff(tr_head: str, match_num: str, now_bj: datetime) -> tuple[float | None, str]:
    def get_attr(name: str) -> str:
        r = re.search(rf'{name}="([^"]*)"', tr_head)
        return r.group(1).strip() if r else ""

    m_date = get_attr("data-matchdate")
    m_time = get_attr("data-matchtime")
    if m_date and re.fullmatch(r"\d{1,2}:\d{2}", m_time):
        try:
            hh, mm = map(int, m_time.split(":"))
            base_d = datetime.strptime(m_date, "%Y-%m-%d").date()
            dt = datetime(base_d.year, base_d.month, base_d.day, hh, mm, tzinfo=BJ_TZ)
            return dt.timestamp(), dt.strftime("%m-%d %H:%M")
        except ValueError:
            pass

    if re.fullmatch(r"\d{1,2}:\d{2}", m_time):
        hh, mm = map(int, m_time.split(":"))
        wk_prefix = match_num[:2]
        if wk_prefix in WEEKDAY_CN:
            delta = (WEEKDAY_CN.index(wk_prefix) - now_bj.weekday()) % 7
            if delta == 6:
                delta = -1
            base_d = now_bj.date() + timedelta(days=delta + (1 if hh < 10 else 0))
        else:
            base_d = now_bj.date() + timedelta(days=1 if hh < 10 else 0)
        dt = datetime(base_d.year, base_d.month, base_d.day, hh, mm, tzinfo=BJ_TZ)
        return dt.timestamp(), dt.strftime("%m-%d %H:%M")

    buy_end = get_attr("data-buyendtime")
    if buy_end:
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
            try:
                dt = datetime.strptime(buy_end, fmt).replace(tzinfo=BJ_TZ)
                return dt.timestamp(), dt.strftime("%m-%d %H:%M")
            except ValueError:
                pass
    return None, m_time or "待定"


def parse_main_html(html: str, now_bj: datetime | None = None, include_ended: bool = False) -> list[dict]:
    ref_bj = now_bj or datetime.now(BJ_TZ)
    now_ts = ref_bj.timestamp()
    matches: list[dict] = []

    for m in re.finditer(r'<tr[^>]*data-homesxname="([^"]+)"[^>]*>(.*?)</tr>', html, re.S):
        tr_tag, tr_body = m.group(0), m.group(2)
        tr_head = tr_tag[: tr_tag.find(">") + 1] if ">" in tr_tag else tr_tag[:400]

        def get_attr(name: str) -> str:
            r = re.search(rf'{name}="([^"]*)"', tr_head)
            return r.group(1).strip() if r else ""

        if not include_ended and get_attr("data-isend") == "1":
            continue

        home, away = get_attr("data-homesxname"), get_attr("data-awaysxname")
        league = get_attr("data-simpleleague")
        match_num = get_attr("data-matchnum") or get_attr("data-processname")
        if not home or not away:
            continue

        ko_ts, ko_str = _parse_kickoff(tr_head, match_num, ref_bj)
        if not include_ended and ko_ts is not None and ko_ts <= now_ts:
            continue

        goal_line = get_attr("data-rangqiu")
        if not goal_line:
            rq_list = re.findall(r'class="[^"]*itm-rang[^"]*"[^>]*>\s*([+-]?\d+)\s*<', tr_body)
            goal_line = next((x for x in rq_list if x not in ("0", "")), "")
        if goal_line and not goal_line.startswith(("+", "-")):
            goal_line = f"+{goal_line}"

        had_odds, hhad_odds = None, None
        bet_rows = re.findall(r'<p[^>]*class="[^"]*betbtn-row[^"]*"[^>]*>(.*?)</p>', tr_body, re.S)
        if len(bet_rows) >= 2:
            had_odds, hhad_odds = _extract_row_odds(bet_rows[0]), _extract_row_odds(bet_rows[1])
        else:
            all_sp = [float(x) for x in re.findall(r'data-sp="(\d+(?:\.\d+)?)"', tr_body)]
            if len(all_sp) >= 6:
                had_odds, hhad_odds = all_sp[:3], all_sp[3:6]
            elif len(all_sp) >= 3:
                hhad_odds = all_sp[:3]

        key = f"{match_num}_{home}_{away}" if match_num else f"{home}_{away}"
        pair_key = f"{home}_{away}"
        matches.append({
            "key": key,
            "pair_key": pair_key,
            "fixture_id": get_attr("data-fixtureid"),
            "match_num": match_num,
            "league": league,
            "home": home,
            "away": away,
            "kickoff_str": ko_str,
            "kickoff_ts": ko_ts,
            "had": had_odds,
            "goal_line": goal_line,
            "hhad": hhad_odds,
            "ttg": {},
            "crs": {},
        })

    return matches


def fetch_jingcai_matches(include_ended: bool = False) -> tuple[list[dict], list[str]]:
    """拉取竞彩当前在售赛事的 胜平负、让球、总进球、比分 四大玩法赔率。"""
    warnings: list[str] = []
    main_html = _fetch_html(JC_URLS["main"])
    matches = parse_main_html(main_html, include_ended=include_ended)
    if not matches:
        return [], ["当前无未开赛竞彩在售场次"]

    ttg_map: dict[str, dict[str, float]] = {}
    crs_map: dict[str, dict[str, float]] = {}
    try:
        ttg_map = parse_ttg_html(_fetch_html(JC_URLS["ttg"]))
    except Exception as exc:
        warnings.append(f"总进球页面拉取失败: {exc}")
    try:
        crs_map = parse_crs_html(_fetch_html(JC_URLS["crs"]))
    except Exception as exc:
        warnings.append(f"比分页面拉取失败: {exc}")

    for m in matches:
        pk = m["pair_key"]
        if pk in ttg_map:
            m["ttg"] = ttg_map[pk]
        if pk in crs_map:
            m["crs"] = crs_map[pk]

    return matches, warnings
