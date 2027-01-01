"""在阿里云上抓澳客欧指、亚指、总进球，只写出三句结论。

登录态放在 ~/.config/jc-odds/okooo_cookie，不要把 Cookie 提交到仓库。
"""

from __future__ import annotations

import json
import os
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from jingcai_client import fetch_jingcai_matches  # noqa: E402
from okooo_summary import summarize  # noqa: E402

BJ = timezone(timedelta(hours=8))
COOKIE_FILE = Path.home() / ".config" / "jc-odds" / "okooo_cookie"
OUT_FILE = ROOT / "data" / "okooo_signals.json"
GOAL_PATHS = ("goal", "zjq", "overunder", "dxq")


def _norm(name: str) -> str:
    text = re.sub(r"\[\d+\]", "", name or "")
    text = re.sub(r"\s+", "", text)
    for suffix in ("足球俱乐部", "FC"):
        text = text.replace(suffix, "")
    return text


def _loose(left: str, right: str) -> bool:
    a, b = _norm(left), _norm(right)
    if not a or not b:
        return False
    return a == b or (len(a) >= 2 and a in b) or (len(b) >= 2 and b in a)


def load_cookies(raw: str) -> list[dict]:
    text = raw.strip()
    if not text:
        return []
    if text[0] in "[{":
        data = json.loads(text)
        if isinstance(data, dict):
            data = data.get("cookies") or []
        return list(data)
    cookies = []
    for part in text.split(";"):
        if "=" not in part:
            continue
        name, value = part.split("=", 1)
        name, value = name.strip(), value.strip()
        if name:
            cookies.append({"name": name, "value": value, "domain": ".okooo.com", "path": "/"})
    return cookies


def _looks_blocked(html: str) -> bool:
    if "均值" in html or "Pinnacle" in html or "平博" in html:
        return False
    head = html[:800]
    return "请登录" in html or "<title>405" in head or "<title>503" in head


def collect(page, matches: list[dict]) -> dict:
    index = _match_index(page)
    found: dict[str, dict] = {}
    missed = []
    for match in matches:
        hit = next((row for row in index if _loose(match["home"], row["text"]) and _loose(match["away"], row["text"])), None)
        if not hit:
            missed.append(f"{match['home']} vs {match['away']}")
            continue
        match_id = hit["id"]
        euro = _page_html(page, f"https://www.okooo.com/soccer/match/{match_id}/odds/")
        ah = _page_html(page, f"https://www.okooo.com/soccer/match/{match_id}/ah/")
        goals = ""
        for slug in GOAL_PATHS:
            goals = _page_html(page, f"https://www.okooo.com/soccer/match/{match_id}/{slug}/")
            if goals and not _looks_blocked(goals) and ("球" in goals or "均值" in goals):
                break
        summary = summarize(euro, ah, goals)
        summary["okooo_id"] = match_id
        if any(summary.get(key) for key in ("euro_line", "ah_line", "goals_line")):
            found[match["key"]] = summary
        page.wait_for_timeout(400)
    note = ""
    if missed:
        note = "未对上 " + "、".join(missed[:8])
    return {
        "updated_at": datetime.now(BJ).isoformat(timespec="seconds"),
        "note": note,
        "matches": found,
    }


def _page_html(page, url: str) -> str:
    try:
        page.goto(url, wait_until="domcontentloaded", timeout=40000)
        page.wait_for_timeout(1200)
        return page.content()
    except Exception as exc:
        print(f"打开失败 {url} {type(exc).__name__}", flush=True)
        return ""


def _match_index(page) -> list[dict]:
    today = datetime.now(BJ).date()
    urls = ["https://www.okooo.com/jingcai/"]
    urls.extend(
        f"https://www.okooo.com/soccer/match/?date={(today + timedelta(days=offset)).isoformat()}"
        for offset in range(0, 3)
    )
    found: dict[str, dict] = {}
    for url in urls:
        html = _page_html(page, url)
        if _looks_blocked(html):
            print("澳客页面被拦住或未登录", url, flush=True)
            continue
        rows = page.evaluate(
            """() => [...document.querySelectorAll('a[href*="/soccer/match/"]')].map(a => {
                const id = (a.href.match(/\\/soccer\\/match\\/(\\d+)/) || [])[1];
                const row = a.closest('tr') || a.parentElement;
                return {id, text: ((row && row.innerText) || a.innerText || '').slice(0, 240)};
            }).filter(x => x.id)"""
        )
        for row in rows or []:
            found.setdefault(row["id"], row)
    return list(found.values())


def main() -> None:
    if not COOKIE_FILE.is_file():
        raise SystemExit(f"缺少 {COOKIE_FILE}。在已登录澳客的浏览器里复制 Cookie，粘到这个文件，不要发到对话里。")
    cookies = load_cookies(COOKIE_FILE.read_text(encoding="utf-8"))
    if not cookies:
        raise SystemExit("Cookie 文件是空的")
    matches, warnings = fetch_jingcai_matches(include_ended=False)
    for warning in warnings:
        print(warning, flush=True)
    if not matches:
        raise SystemExit("没有在售竞彩场次")
    from playwright.sync_api import sync_playwright

    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True, args=["--disable-gpu"])
        context = browser.new_context(locale="zh-CN", timezone_id="Asia/Shanghai", viewport={"width": 1440, "height": 900})
        context.add_cookies(cookies)
        page = context.new_page()
        payload = collect(page, matches[:24])
        browser.close()
    OUT_FILE.parent.mkdir(parents=True, exist_ok=True)
    OUT_FILE.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"澳客结论 {len(payload['matches'])} 场。{payload['note']}", flush=True)


if __name__ == "__main__":
    os.umask(0o077)
    main()
