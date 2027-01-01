"""把澳客欧指、亚指、总进球表格收成几句结论。不保留整张百家赔率表。"""

from __future__ import annotations

import re

_LINE_STEPS = (
    ("平手/半球", -0.25),
    ("半球/一球", -0.75),
    ("一球/球半", -1.25),
    ("球半/两球", -1.75),
    ("两球/两球半", -2.25),
    ("两球半/三球", -2.75),
    ("平手", 0.0),
    ("半球", -0.5),
    ("球半", -1.5),
    ("两球半", -2.5),
    ("一球", -1.0),
    ("两球", -2.0),
    ("三球", -3.0),
)
_GOAL_LABELS = ("0球", "1球", "2球", "3球", "4球", "5球", "6球", "7+球")


def line_to_float(text: str) -> float | None:
    raw = re.sub(r"\s+", "", text or "")
    if not raw or raw in {"-", "—"}:
        return None
    sign = 1.0
    if raw.startswith("受让") or raw.startswith("受"):
        sign = -1.0
        raw = raw.replace("受让", "", 1).replace("受", "", 1)
    for name, value in _LINE_STEPS:
        if name in raw:
            return sign * value
    return None


def _clean(html: str) -> str:
    text = re.sub(r"<[^>]+>", " ", html or "")
    return re.sub(r"\s+", " ", text).strip()


def _rows(html: str) -> list[list[str]]:
    rows = []
    for tr in re.findall(r"<tr\b[^>]*>(.*?)</tr>", html or "", flags=re.I | re.S):
        cells = []
        for cell in re.findall(r"<t[dh]\b[^>]*>(.*?)</t[dh]>", tr, flags=re.I | re.S):
            text = _clean(cell)
            if text:
                cells.append(text)
        if cells:
            rows.append(cells)
    return rows


def _name(cells: list[str]) -> str:
    for cell in cells:
        if re.fullmatch(r"[\d.]+", cell) or line_to_float(cell) is not None:
            continue
        if cell in {"主", "平", "客", "盘", "公司", "更新", "序", "大", "小", "进球"}:
            continue
        if re.fullmatch(r"[↑↓★\-\s]+", cell):
            continue
        return cell
    return ""


def _role(name: str) -> str:
    folded = name.lower()
    if "pinnac" in folded or "平博" in name:
        return "pinnacle"
    if "betfair" in folded or "必发" in name or name.startswith("必"):
        return "betfair"
    if "均值" in name:
        return "mean"
    return ""


def _nums(cells: list[str]) -> list[float]:
    found = []
    for cell in cells:
        if re.fullmatch(r"\d+\.\d+", cell):
            found.append(float(cell))
    return found


def parse_euro_html(html: str) -> list[dict]:
    parsed = []
    for cells in _rows(html):
        name = _name(cells)
        if not name:
            continue
        nums = _nums(cells)
        odds = [n for n in nums if n >= 1.2]
        kelly = [n for n in nums if n < 1.2]
        if len(odds) < 6:
            continue
        parsed.append({
            "name": name,
            "role": _role(name),
            "open": odds[:3],
            "live": odds[3:6],
            "kelly": kelly[:3],
        })
    return parsed


def parse_ah_html(html: str) -> list[dict]:
    parsed = []
    for cells in _rows(html):
        lines = [(i, c) for i, c in enumerate(cells) if line_to_float(c) is not None]
        if len(lines) < 2:
            continue
        name = _name(cells)
        if not name:
            continue
        waters = [n for n in _nums(cells) if n >= 1.2]
        if len(waters) < 4:
            continue
        parsed.append({
            "name": name,
            "role": _role(name),
            "open_line": lines[0][1],
            "live_line": lines[1][1],
            "open_value": line_to_float(lines[0][1]),
            "live_value": line_to_float(lines[1][1]),
            "open_water": waters[:2],
            "live_water": waters[2:4],
            "kelly": [n for n in _nums(cells) if n < 1.2][:2],
        })
    return parsed


def parse_goals_html(html: str) -> list[dict]:
    parsed = []
    for cells in _rows(html):
        name = _name(cells)
        if not name:
            continue
        if any(line_to_float(c) is not None and "球" in c for c in cells):
            waters = [n for n in _nums(cells) if n >= 1.2]
            line = next(c for c in cells if line_to_float(c) is not None)
            if len(waters) >= 4:
                parsed.append({
                    "name": name,
                    "role": _role(name),
                    "kind": "ou",
                    "open_line": line,
                    "live_line": [c for c in cells if line_to_float(c) is not None][-1],
                    "open_water": waters[:2],
                    "live_water": waters[2:4],
                })
            continue
        odds = [n for n in _nums(cells) if n >= 1.2]
        if len(odds) >= 8:
            parsed.append({
                "name": name,
                "role": _role(name),
                "kind": "buckets",
                "live": odds[-8:],
            })
    return parsed


def _fmt_odds(values: list[float] | None) -> str:
    if not values:
        return "—"
    return "/".join(f"{v:.2f}" for v in values)


def _euro_line(rows: list[dict]) -> str:
    by = {r["role"]: r for r in rows if r.get("role")}
    parts = []
    pin = by.get("pinnacle")
    if pin:
        parts.append(f"平博 {_fmt_odds(pin['live'])}（初{_fmt_odds(pin['open'])}）")
    bf = by.get("betfair")
    if bf and bf["open"] and bf["live"]:
        parts.append(f"必发主 {bf['open'][0]:.2f}→{bf['live'][0]:.2f}")
    mean = by.get("mean")
    if mean:
        parts.append(f"均值 {_fmt_odds(mean['live'])}")
    flags = []
    sides = ("主", "平", "客")
    for row in rows:
        kelly = row.get("kelly") or []
        for idx, value in enumerate(kelly[:3]):
            if value > 1:
                flags.append(f"{row['name']}{sides[idx]}{value:.2f}")
    if flags:
        parts.append("凯利>1 " + "、".join(flags[:4]))
    return "；".join(parts)


def _ah_line(rows: list[dict]) -> str:
    by = {r["role"]: r for r in rows if r.get("role")}
    parts = []
    pin = by.get("pinnacle")
    if pin:
        same = "未变" if pin["open_line"] == pin["live_line"] else f"{pin['open_line']}→{pin['live_line']}"
        parts.append(f"平博 {pin['live_line']} {same} {_fmt_odds(pin['live_water'])}")
    mean_open = [r["open_value"] for r in rows if r.get("open_value") is not None and r.get("role") != "mean"]
    mean_live = [r["live_value"] for r in rows if r.get("live_value") is not None and r.get("role") != "mean"]
    if not mean_open:
        mean_row = by.get("mean")
        if mean_row and mean_row.get("open_value") is not None:
            parts.append(f"均值 {mean_row['open_value']:+.2f}→{mean_row['live_value']:+.2f}")
    elif mean_live:
        parts.append(f"均值 {sum(mean_open)/len(mean_open):+.2f}→{sum(mean_live)/len(mean_live):+.2f}")
    bf = by.get("betfair")
    if bf and bf["open_line"] != bf["live_line"]:
        parts.append(f"必发 {bf['open_line']}→{bf['live_line']}")
    return "；".join(parts)


def _goals_line(rows: list[dict]) -> str:
    if not rows:
        return ""
    buckets = next((r for r in rows if r.get("kind") == "buckets" and r.get("role") in {"mean", "pinnacle", ""}), None)
    if buckets is None:
        buckets = next((r for r in rows if r.get("kind") == "buckets"), None)
    if buckets:
        shown = " ".join(f"{label}{odd:.2f}" for label, odd in zip(_GOAL_LABELS, buckets["live"]))
        who = "均值" if buckets.get("role") == "mean" else buckets["name"]
        return f"总进球{who} {shown}"
    ou = next((r for r in rows if r.get("kind") == "ou" and r.get("role") == "pinnacle"), None)
    if ou is None:
        ou = next((r for r in rows if r.get("kind") == "ou"), None)
    if not ou:
        return ""
    return f"大小 {ou['live_line']} {_fmt_odds(ou['live_water'])}（初{ou['open_line']} {_fmt_odds(ou['open_water'])}）"


def summarize(euro_html: str = "", ah_html: str = "", goals_html: str = "") -> dict:
    euro = _euro_line(parse_euro_html(euro_html))
    ah = _ah_line(parse_ah_html(ah_html))
    goals = _goals_line(parse_goals_html(goals_html))
    return {"euro_line": euro, "ah_line": ah, "goals_line": goals}
