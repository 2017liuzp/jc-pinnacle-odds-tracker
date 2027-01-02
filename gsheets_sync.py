"""
Google Sheets 双分页永久归档与结算台账同步模块（零第三方依赖）。

使用 Google Sheets REST API v4 + Service Account RS256 JWT（优先 cryptography，回退系统 openssl），
复用与 jc-polymarket-monitor 相同的环境变量：
- GOOGLE_SHEETS_CREDENTIALS: Service Account JSON（原文或 Base64）
- GOOGLE_SHEET_ID（或 TRACKER_GOOGLE_SHEET_ID）: 表格 ID 或完整 Google 表格 URL

维护两个工作表（通过 batchUpdate / append 批量写入，避免触发频控）：
1. 📊 赛事初终盘与结算台账（每场 1 行，永久 upsert，完赛后仅回填 Q:T 结算列不覆盖封盘赔率）
2. 📈 YYYY-MM变盘流水（按月自动分表，每次赔率变动追加 1 行）
"""

from __future__ import annotations

import base64
import json
import os
import re
import subprocess
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from typing import Any, Callable

LEDGER_TAB = "📊 赛事初终盘与结算台账"
LEDGER_HEADERS = [
    "赛事唯一键", "首录日期", "编号", "联赛", "对阵", "开球时间",
    "竞彩初盘1X2", "竞彩最新1X2", "平博初盘1X2", "平博最新1X2",
    "平博亚盘(初->即)", "大小球/总进球", "平博热门与胜率", "风险评级",
    "核心异动信号", "AI归因结论", "状态", "完场比分", "赛果与热门验证", "最后更新",
]

FLOW_HEADERS = [
    "采集时间(BJ)", "赛事唯一键", "编号", "联赛", "对阵",
    "竞彩1X2", "竞彩较初盘", "竞彩让球", "平博1X2", "平博较初盘",
    "平博亚盘主线", "平博大小球", "公平概率(主/平/客)", "风险分与核心信号",
]

SHEETS_SCOPE = "https://www.googleapis.com/auth/spreadsheets"
SHEETS_API_BASE = "https://sheets.googleapis.com/v4/spreadsheets"


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _extract_sheet_id(raw: str) -> str:
    candidate = str(raw or "").strip()
    if "/spreadsheets/d/" in candidate:
        m = re.search(r"/spreadsheets/d/([A-Za-z0-9_-]+)", candidate)
        candidate = m.group(1) if m else ""
    if re.fullmatch(r"[A-Za-z0-9_-]{10,120}", candidate):
        return candidate
    return ""


def _parse_service_account(raw: str) -> dict[str, Any]:
    txt = str(raw or "").strip()
    if not txt:
        raise ValueError("GOOGLE_SHEETS_CREDENTIALS 为空")
    if not txt.startswith("{"):
        txt = base64.b64decode(txt).decode("utf-8")
    info = json.loads(txt)
    if not isinstance(info, dict) or not info.get("client_email") or not info.get("private_key"):
        raise ValueError("Service Account JSON 缺少 client_email 或 private_key")
    return info


def _sign_rs256(private_key_pem: str, signing_input: bytes, force_openssl: bool = False) -> bytes:
    if not force_openssl:
        try:
            from cryptography.hazmat.primitives import hashes, serialization
            from cryptography.hazmat.primitives.asymmetric import padding

            key = serialization.load_pem_private_key(private_key_pem.encode("utf-8"), password=None)
            return key.sign(signing_input, padding.PKCS1v15(), hashes.SHA256())
        except ImportError:
            pass

    with tempfile.TemporaryDirectory() as tmp_dir:
        key_path = os.path.join(tmp_dir, "key.pem")
        fd = os.open(key_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            os.write(fd, private_key_pem.encode("utf-8"))
        finally:
            os.close(fd)
        proc = subprocess.run(
            ["openssl", "dgst", "-sha256", "-sign", key_path],
            input=signing_input,
            capture_output=True,
            check=True,
            timeout=10,
        )
        return proc.stdout


def _fetch_access_token(sa_info: dict[str, Any], now_ts: int | None = None) -> str:
    ts = int(now_ts if now_ts is not None else time.time())
    aud = str(sa_info.get("token_uri") or "https://oauth2.googleapis.com/token")
    header_b64 = _b64url(json.dumps({"alg": "RS256", "typ": "JWT"}, separators=(",", ":")).encode("utf-8"))
    payload_b64 = _b64url(
        json.dumps(
            {
                "iss": sa_info["client_email"],
                "scope": SHEETS_SCOPE,
                "aud": aud,
                "iat": ts,
                "exp": ts + 3600,
            },
            separators=(",", ":"),
        ).encode("utf-8")
    )
    signing_input = f"{header_b64}.{payload_b64}".encode("ascii")
    sig_b64 = _b64url(_sign_rs256(str(sa_info["private_key"]), signing_input))
    assertion = f"{header_b64}.{payload_b64}.{sig_b64}"

    body = urllib.parse.urlencode(
        {
            "grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
            "assertion": assertion,
        }
    ).encode("utf-8")
    req = urllib.request.Request(
        aud,
        data=body,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as err:
        detail = ""
        try:
            err_json = json.loads(err.read().decode("utf-8", errors="ignore"))
            detail = str(err_json.get("error_description") or err_json.get("error") or "")[:120]
        except Exception:
            pass
        raise RuntimeError(f"OAuth HTTP {err.code}" + (f": {detail}" if detail else "")) from err
    token = str(data.get("access_token") or "")
    if not token:
        raise RuntimeError("OAuth 响应缺少 access_token")
    return token


def _sheets_api(
    method: str,
    url: str,
    token: str,
    payload: dict[str, Any] | None = None,
    timeout: int = 25,
) -> dict[str, Any]:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(
        url,
        data=data,
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
        },
        method=method,
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8")
            return json.loads(raw) if raw else {}
    except urllib.error.HTTPError as err:
        msg = ""
        try:
            err_json = json.loads(err.read().decode("utf-8", errors="ignore"))
            msg = str((err_json.get("error") or {}).get("message") or "")[:120]
        except Exception:
            pass
        raise RuntimeError(f"HTTP {err.code}" + (f": {msg}" if msg else "")) from err


def _quote_range(rng: str) -> str:
    return urllib.parse.quote(rng, safe="!:'")


def _ensure_tabs(sheet_id: str, token: str, flow_tab: str) -> None:
    meta_url = f"{SHEETS_API_BASE}/{sheet_id}?fields=sheets.properties(sheetId,title,gridProperties)"
    meta = _sheets_api("GET", meta_url, token)
    existing: dict[str, int] = {}
    for sh in meta.get("sheets") or []:
        props = sh.get("properties") or {}
        if props.get("title") is not None and props.get("sheetId") is not None:
            existing[str(props["title"])] = int(props["sheetId"])

    def _create_and_style(
        title: str,
        row_count: int,
        headers: list[str],
        end_col: str,
        bg_color: dict[str, float],
    ) -> None:
        col_count = len(headers)
        res = _sheets_api(
            "POST",
            f"{SHEETS_API_BASE}/{sheet_id}:batchUpdate",
            token,
            {
                "requests": [
                    {
                        "addSheet": {
                            "properties": {
                                "title": title,
                                "gridProperties": {
                                    "rowCount": row_count,
                                    "columnCount": col_count,
                                    "frozenRowCount": 1,
                                },
                            }
                        }
                    }
                ]
            },
        )
        new_id = (((res.get("replies") or [{}])[0].get("addSheet") or {}).get("properties") or {}).get("sheetId")
        hdr_range = f"'{title}'!A1:{end_col}1"
        _sheets_api(
            "PUT",
            f"{SHEETS_API_BASE}/{sheet_id}/values/{_quote_range(hdr_range)}?valueInputOption=RAW",
            token,
            {"values": [headers]},
        )
        if new_id is not None:
            _sheets_api(
                "POST",
                f"{SHEETS_API_BASE}/{sheet_id}:batchUpdate",
                token,
                {
                    "requests": [
                        {
                            "repeatCell": {
                                "range": {
                                    "sheetId": int(new_id),
                                    "startRowIndex": 0,
                                    "endRowIndex": 1,
                                    "startColumnIndex": 0,
                                    "endColumnIndex": col_count,
                                },
                                "cell": {
                                    "userEnteredFormat": {
                                        "backgroundColor": bg_color,
                                        "textFormat": {
                                            "foregroundColor": {"red": 1.0, "green": 1.0, "blue": 1.0},
                                            "bold": True,
                                            "fontSize": 10,
                                        },
                                        "horizontalAlignment": "CENTER",
                                    }
                                },
                                "fields": "userEnteredFormat(backgroundColor,textFormat,horizontalAlignment)",
                            }
                        }
                    ]
                },
            )
        existing[title] = int(new_id) if new_id is not None else -1

    if LEDGER_TAB not in existing:
        _create_and_style(
            LEDGER_TAB,
            300,
            LEDGER_HEADERS,
            "T",
            {"red": 0.06, "green": 0.09, "blue": 0.16},
        )
    if flow_tab not in existing:
        _create_and_style(
            flow_tab,
            500,
            FLOW_HEADERS,
            "N",
            {"red": 0.12, "green": 0.23, "blue": 0.54},
        )

    for default_name in ("Sheet1", "工作表1"):
        if default_name in existing and len(existing) >= 2:
            try:
                _sheets_api(
                    "POST",
                    f"{SHEETS_API_BASE}/{sheet_id}:batchUpdate",
                    token,
                    {"requests": [{"deleteSheet": {"sheetId": existing[default_name]}}]},
                )
                existing.pop(default_name, None)
            except Exception:
                pass


def _fmt_odds(arr: list[float] | None, dec: int = 2) -> str:
    if not arr:
        return ""
    return "/".join(f"{float(x):.{dec}f}" for x in arr if x is not None)


def _fmt_pcts(arr: list[float] | None) -> str:
    if not arr:
        return ""
    return "/".join(f"{float(x) * 100:.1f}%" for x in arr if x is not None)


def _fmt_deltas(arr: list[float] | None, dec: int = 2) -> str:
    if not arr:
        return ""
    return "/".join(f"{float(x):+.{dec}f}" for x in arr if x is not None)


def _fmt_ah(ma: dict[str, Any] | None) -> str:
    if not isinstance(ma, dict) or ma.get("line") is None:
        return ""
    h = ma.get("home")
    aw = ma.get("away")
    if h is not None and aw is not None:
        return f"主{ma['line']:+g}@{float(h):.3f}/{float(aw):.3f}"
    return f"主{ma['line']:+g}"


def _fmt_ou(tot: dict[str, Any]) -> str:
    o25 = tot.get("pin_ou25") or tot.get("pin_main_ou")
    parts: list[str] = []
    if isinstance(o25, dict) and o25.get("over") is not None and o25.get("under") is not None:
        parts.append(f"{o25.get('line', 2.5):g}球 大{float(o25['over']):.3f}/小{float(o25['under']):.3f}")
    if tot.get("jc_implied_mean_goals") is not None:
        parts.append(f"竞均{float(tot['jc_implied_mean_goals']):.2f}")
    if tot.get("ttg_shift_tag"):
        parts.append(str(tot["ttg_shift_tag"]))
    if tot.get("intraday_note"):
        parts.append(str(tot["intraday_note"]))
    return " · ".join(parts)


def _format_settlement_verdict(ledger_entry: dict[str, Any] | None) -> tuple[str, str, str]:
    if ledger_entry and ledger_entry.get("settled"):
        score = str(ledger_entry.get("score") or "")
        r1x2 = str(ledger_entry.get("result_1x2") or "")
        fh = ledger_entry.get("fav_hit")
        fav_tag = "正路命中" if fh is True else ("爆冷不胜" if fh is False else "无热门")
        ou_tag = "大2.5" if ledger_entry.get("over25_hit") else "小2.5"
        return ("已完赛", score, f"{r1x2} · {fav_tag} · {ou_tag}")
    return ("待开赛", "", "")


def _pad_row(row: list[Any] | None, length: int) -> list[str]:
    out = [str(x) if x is not None else "" for x in (row or [])]
    if len(out) < length:
        out.extend([""] * (length - len(out)))
    return out[:length]


def _extract_ai_text(analysis: dict[str, Any], cached_ai: dict[str, Any] | None) -> str:
    ai_attr = analysis.get("ai_attribution")
    if isinstance(ai_attr, dict) and ai_attr.get("summary"):
        src = str(ai_attr.get("source") or "AI")
        return f"[{src}] {str(ai_attr['summary']).strip()}"[:800]
    if isinstance(cached_ai, dict) and cached_ai.get("summary"):
        src = str(cached_ai.get("source") or "AI")
        return f"[{src}] {str(cached_ai['summary']).strip()}"[:800]
    return ""


def _core_signals_text(analysis: dict[str, Any]) -> str:
    r = analysis.get("risk") or {}
    a1 = analysis.get("1x2") or {}
    ah = analysis.get("handicap") or {}
    tot = analysis.get("totals") or {}
    tagged = [str(x) for x in (r.get("factors") or []) if str(x).startswith("【")]
    sigs = tagged + [str(x) for x in (a1.get("signals") or [])] + [str(x) for x in (ah.get("signals") or [])] + [str(x) for x in (tot.get("signals") or [])]
    if not sigs:
        sigs = [str(x) for x in (r.get("factors") or [])]
    return "；".join(dict.fromkeys(sigs))[:500]


def build_ledger_row_from_analysis(
    analysis: dict[str, Any],
    init_rec: dict[str, Any] | None,
    ledger_entry: dict[str, Any] | None,
    cached_ai: dict[str, Any] | None,
    run_hm: str,
    existing_row: list[str] | None = None,
) -> list[str]:
    old = _pad_row(existing_row, len(LEDGER_HEADERS)) if existing_row else None
    a1 = analysis.get("1x2") or {}
    ah = analysis.get("handicap") or {}
    tot = analysis.get("totals") or {}
    r = analysis.get("risk") or {}

    init_jc_had = ((init_rec or {}).get("jc") or {}).get("had") or a1.get("jc_odds")
    init_pin_1x2 = ((init_rec or {}).get("pinnacle") or {}).get("1x2") or a1.get("pin_odds")
    init_ma = ((init_rec or {}).get("pinnacle") or {}).get("main_ah")
    cur_ma = ah.get("pin_main_ah")
    init_ah_txt = _fmt_ah(init_ma)
    cur_ah_txt = _fmt_ah(cur_ma)
    ah_txt = f"{init_ah_txt} -> {cur_ah_txt}" if (init_ah_txt and cur_ah_txt and init_ah_txt != cur_ah_txt) else (cur_ah_txt or init_ah_txt)
    if ah.get("intraday_note"):
        ah_txt = f"{ah_txt} · {ah['intraday_note']}" if ah_txt else str(ah["intraday_note"])

    fav_txt = (
        f"{r['favorite']} {float(r['favorite_prob']):.1f}% / 冷{float(r['upset_risk_prob']):.1f}%"
        if r.get("favorite") and r.get("favorite_prob") is not None and r.get("upset_risk_prob") is not None
        else "缺平博"
    )
    risk_txt = f"{r.get('risk_level') or ''}({r.get('risk_score') if r.get('risk_score') is not None else 0})"
    if r.get("market_tag"):
        risk_txt += f" · {r['market_tag']}"

    ai_txt = _extract_ai_text(analysis, cached_ai)
    if not ai_txt and old and old[15]:
        ai_txt = old[15]

    if ledger_entry and ledger_entry.get("settled"):
        status, score, verdict = _format_settlement_verdict(ledger_entry)
    elif old and old[16] == "已完赛":
        status, score, verdict = old[16], old[17], old[18]
    else:
        status, score, verdict = _format_settlement_verdict(ledger_entry)

    first_seen = str((ledger_entry or {}).get("first_seen") or (init_rec or {}).get("ts") or run_hm)[:10]
    pair = f"{analysis.get('home') or ''} vs {analysis.get('away') or ''}".strip()

    return [
        str(analysis["match_key"]),
        first_seen,
        str(analysis.get("match_num") or ""),
        str(analysis.get("league") or ""),
        pair,
        str(analysis.get("kickoff_str") or ""),
        _fmt_odds(init_jc_had, 2),
        _fmt_odds(a1.get("jc_odds"), 2),
        _fmt_odds(init_pin_1x2, 3),
        _fmt_odds(a1.get("pin_odds"), 3),
        ah_txt,
        _fmt_ou(tot),
        fav_txt,
        risk_txt,
        _core_signals_text(analysis),
        ai_txt,
        status,
        score,
        verdict,
        run_hm,
    ]


def build_ledger_row_from_settled(
    key: str,
    ledger_entry: dict[str, Any],
    init_rec: dict[str, Any] | None,
    last_rec: dict[str, Any] | None,
    cached_ai: dict[str, Any] | None,
    run_hm: str,
) -> list[str]:
    init_jc_had = ((init_rec or {}).get("jc") or {}).get("had") or ledger_entry.get("jc_odds")
    last_jc_had = ((last_rec or {}).get("jc") or {}).get("had") or ledger_entry.get("jc_odds")
    init_pin_1x2 = ((init_rec or {}).get("pinnacle") or {}).get("1x2") or ledger_entry.get("pin_odds")
    last_pin_1x2 = ((last_rec or {}).get("pinnacle") or {}).get("1x2") or ledger_entry.get("pin_odds")
    init_ma = ((init_rec or {}).get("pinnacle") or {}).get("main_ah")
    last_ma = ((last_rec or {}).get("pinnacle") or {}).get("main_ah")
    init_ah_txt = _fmt_ah(init_ma)
    last_ah_txt = _fmt_ah(last_ma)
    ah_txt = f"{init_ah_txt} -> {last_ah_txt}" if (init_ah_txt and last_ah_txt and init_ah_txt != last_ah_txt) else (last_ah_txt or init_ah_txt)

    fav = ledger_entry.get("favorite")
    fp = ledger_entry.get("favorite_prob")
    fav_txt = f"{fav} {float(fp):.1f}%" if (fav and fp is not None) else (str(fav) if fav else "缺平博")
    risk_txt = f"{ledger_entry.get('risk_level') or ''}({ledger_entry.get('risk_score') if ledger_entry.get('risk_score') is not None else 0})"
    if ledger_entry.get("market_tag"):
        risk_txt += f" · {ledger_entry['market_tag']}"

    sig_names = []
    sigs = ledger_entry.get("signals") or {}
    if "ttg_early_lag_over" in sigs:
        sig_names.append("外盘大球先行·竞彩滞后")
    if "ttg_unilateral_over" in sigs:
        sig_names.append("总进球单边防大球")
    if "ttg_unilateral_under" in sigs:
        sig_names.append("总进球单边防小球")
    if "hhad_high_value" in sigs:
        hv = sigs["hhad_high_value"]
        sig_names.append(f"让球高返({hv.get('side_label', '')}@{hv.get('jc_odd', '')})")

    ai_txt = _extract_ai_text({}, cached_ai)
    status, score, verdict = _format_settlement_verdict(ledger_entry)
    first_seen = str(ledger_entry.get("first_seen") or (init_rec or {}).get("ts") or run_hm)[:10]
    pair = f"{ledger_entry.get('home') or ''} vs {ledger_entry.get('away') or ''}".strip()

    return [
        str(key),
        first_seen,
        str(ledger_entry.get("match_num") or ""),
        str(ledger_entry.get("league") or ""),
        pair,
        str(ledger_entry.get("kickoff_str") or ""),
        _fmt_odds(init_jc_had, 2),
        _fmt_odds(last_jc_had, 2),
        _fmt_odds(init_pin_1x2, 3),
        _fmt_odds(last_pin_1x2, 3),
        ah_txt,
        "",
        fav_txt,
        risk_txt,
        "；".join(sig_names),
        ai_txt,
        status,
        score,
        verdict,
        run_hm,
    ]


def build_flow_row(analysis: dict[str, Any], run_hm: str) -> list[str]:
    a1 = analysis.get("1x2") or {}
    ah = analysis.get("handicap") or {}
    tot = analysis.get("totals") or {}
    r = analysis.get("risk") or {}
    o25 = tot.get("pin_ou25") or tot.get("pin_main_ou")
    ou_txt = (
        f"{o25.get('line', 2.5):g}球 大{float(o25['over']):.3f}/小{float(o25['under']):.3f}"
        if isinstance(o25, dict) and o25.get("over") is not None and o25.get("under") is not None
        else ""
    )
    gl = ah.get("goal_line") or ""
    jc_hhad_txt = f"({gl}){_fmt_odds(ah.get('jc_hhad_odds'), 2)}" if ah.get("jc_hhad_odds") else ""
    risk_prefix = f"{r.get('risk_level') or ''}({r.get('risk_score') if r.get('risk_score') is not None else 0})"
    if r.get("market_tag"):
        risk_prefix += f"·{r['market_tag']}"
    core_sig = _core_signals_text(analysis)
    risk_and_sig = f"{risk_prefix} | {core_sig}" if core_sig else risk_prefix
    return [
        run_hm,
        str(analysis["match_key"]),
        str(analysis.get("match_num") or ""),
        str(analysis.get("league") or ""),
        f"{analysis.get('home') or ''} vs {analysis.get('away') or ''}".strip(),
        _fmt_odds(a1.get("jc_odds"), 2),
        _fmt_deltas(a1.get("jc_delta_init"), 2),
        jc_hhad_txt,
        _fmt_odds(a1.get("pin_odds"), 3),
        _fmt_deltas(a1.get("pin_delta_init"), 3),
        _fmt_ah(ah.get("pin_main_ah")),
        ou_txt,
        _fmt_pcts(a1.get("pin_fair_probs")),
        risk_and_sig[:500],
    ]


def plan_ledger_mutations(
    existing_values: list[list[Any]],
    analyses: list[dict[str, Any]],
    history: dict[str, list[dict[str, Any]]],
    ledger: dict[str, Any],
    ai_cache: dict[str, Any],
    run_hm: str,
    init_resolver: Callable[[list[dict[str, Any]]], dict[str, Any] | None],
) -> tuple[list[dict[str, Any]], list[list[str]]]:
    row_map: dict[str, tuple[int, list[str]]] = {}
    for idx, row in enumerate(existing_values[1:], start=2):
        if row and str(row[0]).strip():
            row_map[str(row[0]).strip()] = (idx, _pad_row(row, len(LEDGER_HEADERS)))

    batch_updates: list[dict[str, Any]] = []
    rows_to_append: list[list[str]] = []
    ledger_matches = (ledger or {}).get("matches") or {}
    active_keys: set[str] = set()

    for a in analyses:
        key = str(a["match_key"])
        active_keys.add(key)
        series = (history or {}).get(key) or []
        init_rec = init_resolver(series) if series else None
        l_entry = ledger_matches.get(key)
        c_ai = (ai_cache or {}).get(key)
        old_info = row_map.get(key)
        new_row = build_ledger_row_from_analysis(
            a,
            init_rec,
            l_entry,
            c_ai,
            run_hm,
            existing_row=old_info[1] if old_info else None,
        )
        if old_info:
            r_idx, padded_old = old_info
            if padded_old[:19] != new_row[:19]:
                batch_updates.append({"range": f"'{LEDGER_TAB}'!A{r_idx}:T{r_idx}", "values": [new_row]})
        else:
            rows_to_append.append(new_row)

    for key, l_entry in ledger_matches.items():
        if key in active_keys or not isinstance(l_entry, dict) or not l_entry.get("settled"):
            continue
        status, score, verdict = _format_settlement_verdict(l_entry)
        old_info = row_map.get(key)
        if old_info:
            r_idx, padded_old = old_info
            if padded_old[16] != "已完赛" or padded_old[17] != score:
                batch_updates.append(
                    {
                        "range": f"'{LEDGER_TAB}'!Q{r_idx}:T{r_idx}",
                        "values": [[status, score, verdict, run_hm]],
                    }
                )
        else:
            series = (history or {}).get(key) or []
            init_rec = init_resolver(series) if series else None
            last_rec = series[-1] if series else None
            rows_to_append.append(
                build_ledger_row_from_settled(key, l_entry, init_rec, last_rec, (ai_cache or {}).get(key), run_hm)
            )

    return batch_updates, rows_to_append


def sync_to_google_sheets(
    run_hm: str,
    now_bj: datetime,
    analyses: list[dict[str, Any]],
    changed_keys: set[str],
    history: dict[str, list[dict[str, Any]]],
    ledger: dict[str, Any],
    ai_cache: dict[str, Any],
    init_resolver: Callable[[list[dict[str, Any]]], dict[str, Any] | None],
) -> dict[str, Any]:
    creds_raw = os.getenv("GOOGLE_SHEETS_CREDENTIALS", "").strip()
    sheet_raw = os.getenv("TRACKER_GOOGLE_SHEET_ID", "").strip() or os.getenv("GOOGLE_SHEET_ID", "").strip()
    if not creds_raw or not sheet_raw:
        return {
            "enabled": False,
            "ok": False,
            "note": "未配置 GOOGLE_SHEETS_CREDENTIALS / GOOGLE_SHEET_ID，跳过表格同步",
        }

    sheet_id = _extract_sheet_id(sheet_raw)
    if not sheet_id:
        return {
            "enabled": True,
            "ok": False,
            "note": "GOOGLE_SHEET_ID 格式无效，跳过表格同步",
        }

    flow_tab = f"📈 {now_bj.strftime('%Y-%m')}变盘流水"
    try:
        sa_info = _parse_service_account(creds_raw)
        token = _fetch_access_token(sa_info)
        _ensure_tabs(sheet_id, token, flow_tab)

        ledger_read_range = f"'{LEDGER_TAB}'!A1:T"
        existing_resp = _sheets_api(
            "GET",
            f"{SHEETS_API_BASE}/{sheet_id}/values/{_quote_range(ledger_read_range)}",
            token,
        )
        existing_values = existing_resp.get("values") or []

        batch_updates, rows_to_append = plan_ledger_mutations(
            existing_values=existing_values,
            analyses=analyses,
            history=history,
            ledger=ledger,
            ai_cache=ai_cache,
            run_hm=run_hm,
            init_resolver=init_resolver,
        )

        if batch_updates:
            _sheets_api(
                "POST",
                f"{SHEETS_API_BASE}/{sheet_id}/values:batchUpdate",
                token,
                {"valueInputOption": "RAW", "data": batch_updates},
            )
        if rows_to_append:
            append_range = f"'{LEDGER_TAB}'!A1:T1"
            _sheets_api(
                "POST",
                f"{SHEETS_API_BASE}/{sheet_id}/values/{_quote_range(append_range)}:append?valueInputOption=RAW&insertDataOption=INSERT_ROWS",
                token,
                {"values": rows_to_append},
            )

        flow_rows = [build_flow_row(a, run_hm) for a in analyses if a.get("match_key") in changed_keys]
        if flow_rows:
            flow_range = f"'{flow_tab}'!A1:N1"
            _sheets_api(
                "POST",
                f"{SHEETS_API_BASE}/{sheet_id}/values/{_quote_range(flow_range)}:append?valueInputOption=RAW&insertDataOption=INSERT_ROWS",
                token,
                {"values": flow_rows},
            )

        return {
            "enabled": True,
            "ok": True,
            "ledger_updated": len(batch_updates),
            "ledger_appended": len(rows_to_append),
            "flow_appended": len(flow_rows),
            "note": f"已同步台账(更新 {len(batch_updates)} · 新增 {len(rows_to_append)}) · {flow_tab}(追加 {len(flow_rows)})",
        }
    except Exception as exc:
        return {
            "enabled": True,
            "ok": False,
            "note": f"同步失败({type(exc).__name__}: {exc})",
        }
