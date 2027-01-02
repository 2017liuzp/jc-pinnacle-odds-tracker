"""
异常/高分场次轻量化 AI 归因模块

设计原则：
1. 严格按触发条件筛选（平博急剧变盘 / 亚盘升退盘 / 内外盘严重背离 / 高风险 >= 60 分），绝不全量调用；
2. 内置盘口变动冷却缓存（data/ai_cache.json），无新大幅异动（欧赔变动 >= 0.06 且隐含概率变动 >= 1.5%，或亚盘变盘）时直接复用历史归因；
3. 优先使用阿里云百炼千问（DASHSCOPE_API_KEY + enable_search=True）联网检索首发/伤停/战意；
   未配置 DashScope 时可自动回退至 QINIU / DEEPSEEK / GEMINI / OPENAI 兼容接口（纯盘面归因）。
"""

from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any


def _env(key: str, default: str = "") -> str:
    return os.getenv(key, "").strip() or default


def _is_auth_error(err_text: str) -> bool:
    return "HTTP 401" in err_text or "API_KEY_INVALID" in err_text


def _is_quota_or_perm_error(err_text: str) -> bool:
    return any(code in err_text for code in ("HTTP 401", "HTTP 402", "HTTP 403", "HTTP 404", "HTTP 429"))


def detect_attribution_triggers(analysis: dict) -> tuple[bool, int, list[str]]:
    """
    判断单场比赛是否值得触发轻量化 AI 归因。
    返回 (should_trigger, priority_score, trigger_reasons)。
    """
    reasons: list[str] = []
    priority = 0

    a1 = analysis.get("1x2") or {}
    ah = analysis.get("handicap") or {}
    tot = analysis.get("totals") or {}
    risk = analysis.get("risk") or {}

    pin_d_init = a1.get("pin_delta_init") or []
    pin_d_prev = a1.get("pin_delta_prev") or []
    pin_prob_d = a1.get("pin_prob_delta_pct") or []

    max_pin_d = max([abs(x) for x in pin_d_init] + [abs(x) for x in pin_d_prev] + [0.0])
    max_prob_d = max([abs(x) for x in pin_prob_d] + [0.0])
    if max_pin_d >= 0.08 or max_prob_d >= 2.5:
        reasons.append(f"平博1X2急剧变盘(赔率变动{max_pin_d:.3f}/概率变动{max_prob_d:.1f}%)")
        priority += 40 + int(max_prob_d * 4)

    ah_mv = ah.get("ah_movement") or {}
    if ah_mv.get("line_diff") not in (None, 0):
        reasons.append(f"平博亚盘主线变盘({ah_mv['init_line']:+g}->{ah_mv['cur_line']:+g})")
        priority += 45

    pin_ou_d = tot.get("pin_ou25_delta") or {}
    if abs(pin_ou_d.get("over_diff") or 0) >= 0.08:
        reasons.append(f"平博2.5球急剧调水({pin_ou_d['over_diff']:+.3f})")
        priority += 25
    if tot.get("ttg_shift_tag"):
        reasons.append(f"总进球异动({tot['ttg_shift_tag']})")
        priority += 25

    sigs = (a1.get("signals") or []) + (ah.get("signals") or []) + (tot.get("signals") or [])
    if any("内外盘背离" in s or "外盘领先" in s for s in sigs):
        reasons.append("内外盘显著背离/外盘领先")
        priority += 30

    r_score = int(risk.get("risk_score") or 0)
    if r_score >= 60:
        reasons.append(f"高风险场次({r_score}分)")
        priority += 20 + (r_score - 60)
    if risk.get("market_tag") == "高危诱盘":
        reasons.append("高危诱盘共振")
        priority += 25

    return bool(reasons), priority, reasons


def _needs_refresh(
    cached_entry: dict | None,
    analysis: dict,
    now_ts: float,
    cooldown_min: int = 0,
    gemini_available: bool = True,
    upgrade_retry_min: int = 60,
) -> bool:
    if not cached_entry or not cached_entry.get("summary"):
        return True
    age = now_ts - float(cached_entry.get("ts") or 0)
    if cooldown_min > 0 and age >= cooldown_min * 60:
        return True
    # 若旧缓存是未联网模式，10分钟后自动重新尝试联网检索升级
    if "未联网" in str(cached_entry.get("source") or "") and age >= 600:
        return True
    # 若已配置且本轮可用 GEMINI_API_KEY 而旧缓存仍为其他降级模型（如 MINIMAX），在升级冷却期外自动尝试升级为 Gemini Pro
    if (
        gemini_available
        and _env("GEMINI_API_KEY")
        and not str(cached_entry.get("source") or "").startswith("GEMINI")
    ):
        last_gem_fail = float(cached_entry.get("gemini_failed_ts") or 0)
        if last_gem_fail <= 0 or (now_ts - last_gem_fail) >= upgrade_retry_min * 60:
            return True
    # 仅当平博欧赔发生实质二次变盘（赔率变动 >= 0.06 且隐含概率变动 >= 1.5%，过滤高赔微幅噪音）或亚盘主线变盘时才重新归因
    old_pin = cached_entry.get("pin_odds") or []
    cur_pin = (analysis.get("1x2") or {}).get("pin_odds") or []
    if len(old_pin) == 3 and len(cur_pin) == 3:
        for i in range(3):
            o_val, c_val = float(old_pin[i] or 0), float(cur_pin[i] or 0)
            if abs(c_val - o_val) >= 0.06 and o_val > 1.0 and c_val > 1.0:
                if abs(1.0 / c_val - 1.0 / o_val) >= 0.015:
                    return True
    old_line = cached_entry.get("ah_line")
    cur_line = ((analysis.get("handicap") or {}).get("pin_main_ah") or {}).get("line")
    if old_line is not None and cur_line is not None and old_line != cur_line:
        return True
    return False


def fetch_google_news_headlines(analysis: dict, limit: int = 5) -> list[str]:
    """免费抓取 Google News RSS 中关于该场比赛的最新伤停/首发/阵型新闻标题。"""
    pin_teams = str(analysis.get("pinnacle_teams") or "").strip()
    if " vs " in pin_teams.lower():
        parts = re.split(r"\s+vs\.?\s+", pin_teams, maxsplit=1, flags=re.IGNORECASE)
        query = f"{parts[0]} {parts[1]} team news injury lineup"
        hl, gl, ceid = "en-GB", "GB", "GB:en"
    else:
        home = str(analysis.get("home") or "").strip()
        away = str(analysis.get("away") or "").strip()
        if not home or not away:
            return []
        if re.search(r"[A-Za-z]{3,}", home + away):
            query = f"{home} {away} team news injury lineup"
            hl, gl, ceid = "en-GB", "GB", "GB:en"
        else:
            query = f"{home} {away} 伤停 首发 战意"
            hl, gl, ceid = "zh-CN", "CN", "CN:zh-Hans"

    url = (
        "https://news.google.com/rss/search?q="
        + urllib.parse.quote(query)
        + f"&hl={hl}&gl={gl}&ceid={ceid}"
    )
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0 (compatible; FootballOddsMonitor/1.0)",
            "Accept": "application/rss+xml, application/xml, text/xml",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=8) as resp:
            raw = resp.read()
        root = ET.fromstring(raw)
    except Exception:
        return []

    headlines: list[str] = []
    for item in root.findall("./channel/item"):
        title = (item.findtext("title") or "").strip()
        pub_date = (item.findtext("pubDate") or "").strip()
        if not title:
            continue
        pub_short = " ".join(pub_date.split()[:4]) if pub_date else ""
        line = f"[{pub_short}] {title}" if pub_short else title
        headlines.append(line)
        if len(headlines) >= limit:
            break
    return headlines


def _build_prompt(
    analysis: dict,
    reasons: list[str],
    with_search: bool,
    news_headlines: list[str] | None = None,
) -> str:
    a1 = analysis.get("1x2") or {}
    ah = analysis.get("handicap") or {}
    tot = analysis.get("totals") or {}
    risk = analysis.get("risk") or {}
    ma = ah.get("pin_main_ah") or {}
    ma_txt = f"主{ma['line']:+g}@{ma['home']:.3f}/{ma['away']:.3f}" if ma else "无"
    if with_search:
        search_inst = "请联网查询该场比赛最新的官方首发预期、主力伤停、停赛、轮换或赛程战意，"
        news_block = ""
    elif news_headlines:
        search_inst = "请结合下方实时联网抓取的最新赛事新闻标题分析基本面（仅可引用下方真实资讯，严禁编造列表以外的伤停），"
        news_block = "\n最新联网检索资讯：\n" + "\n".join(f"- {h}" for h in news_headlines)
    else:
        search_inst = "当前无联网权限且未检索到相关资讯，请仅依据以下盘口异动数据做谨慎的微观结构归因，严禁编造伤停新闻；"
        news_block = ""
    tag_suffix = f" · {risk['market_tag']}" if risk.get("market_tag") else ""
    peaks = [x for x in (ah.get("intraday_note"), tot.get("intraday_note")) if x]
    peak_line = f"\n盘中极值轨迹：{'；'.join(peaks)}" if peaks else ""
    return (
        f"你是足球盘口风控分析师。{search_inst}"
        f"用80~120字中文给出结论，说明：\n"
        f"1) 是否有实质基本面（伤停/轮换/战意）支撑本次异动；\n"
        f"2) 结合平博与竞彩价差给出提示（注意：若平博盘口稳健/深盘低水而仅竞彩压水，只代表买竞彩热门负EV不划算，勿凭价差盲目反买下盘；仅在平博浅盘高水、升水或退盘时才提示防冷）。\n\n"
        f"场次：{analysis.get('match_num')} {analysis.get('league')} {analysis.get('home')} vs {analysis.get('away')}（开球 {analysis.get('kickoff_str')}）\n"
        f"平博英文队名：{analysis.get('pinnacle_teams') or '未知'}\n"
        f"触发原因：{'；'.join(reasons)}\n"
        f"平博1X2：{a1.get('pin_odds')}（较初盘 {a1.get('pin_delta_init')}），公平概率 {a1.get('pin_fair_probs')}\n"
        f"竞彩1X2：{a1.get('jc_odds')}（较初盘 {a1.get('jc_delta_init')}），单项返还 {a1.get('jc_item_payouts')}\n"
        f"平博亚盘主线：{ma_txt}；竞彩让球({ah.get('goal_line')})：{ah.get('jc_hhad_odds')}\n"
        f"平博2.5球：{tot.get('pin_ou25')}；竞彩总进球均值：{tot.get('jc_implied_mean_goals')}（异动标签：{tot.get('ttg_shift_tag') or '无'}）\n"
        f"系统风险分：{risk.get('risk_score')}（{risk.get('risk_level')}{tag_suffix}）"
        f"{peak_line}"
        f"{news_block}"
    )


def _post_json(url: str, headers: dict[str, str], payload: dict, timeout: int = 40) -> dict:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=body,
        headers={"Content-Type": "application/json", **headers},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as err:
        detail = ""
        try:
            err_json = json.loads(err.read().decode("utf-8", errors="ignore"))
            code = err_json.get("code") or (err_json.get("error") or {}).get("code") or ""
            msg = err_json.get("message") or (err_json.get("error") or {}).get("message") or ""
            detail = f"{code}: {msg}".strip(": ")[:80]
        except Exception:
            pass
        raise RuntimeError(f"HTTP {err.code}" + (f"({detail})" if detail else "")) from err


def _call_dashscope_search(
    prompt: str,
    disabled_models: set[str] | None = None,
) -> tuple[str | None, str]:
    key = _env("DASHSCOPE_API_KEY")
    if not key:
        return None, ""
    workspace = _env("DASHSCOPE_WORKSPACE", "trial")
    primary = _env("QWEN_SEARCH_MODEL") or _env("QWEN_MODEL", "qwen3.7-plus")
    models = list(dict.fromkeys([primary, "qwen-plus", "qwen3.5-plus", "qwen-flash"]))
    blocked = disabled_models if disabled_models is not None else set()
    if "__QWEN_ALL__" in blocked or all(f"QWEN:{m}" in blocked for m in models):
        return None, "千问本轮已熔断跳过"

    endpoints: list[str] = []
    if re.fullmatch(r"trial|(?:llm|ws)-[a-z0-9-]+", workspace):
        endpoints.append(f"https://{workspace}.cn-beijing.maas.aliyuncs.com/api/v1/services/aigc/multimodal-generation/generation")
    endpoints.append("https://dashscope.aliyuncs.com/api/v1/services/aigc/multimodal-generation/generation")

    last_err = ""
    for url in endpoints:
        got_http_response = False
        for model in models:
            if f"QWEN:{model}" in blocked:
                continue
            payload = {
                "model": model,
                "input": {"messages": [{"role": "user", "content": [{"text": prompt}]}]},
                "parameters": {
                    "enable_thinking": False,
                    "max_tokens": 400,
                    "enable_search": True,
                    "search_options": {
                        "forced_search": True,
                        "enable_source": True,
                        "enable_citation": False,
                        "search_strategy": "turbo",
                    },
                },
            }
            try:
                data = _post_json(url, {"Authorization": f"Bearer {key}"}, payload)
                got_http_response = True
            except Exception as exc:
                err_str = str(exc)
                last_err = f"{model}: {exc}"
                if _is_auth_error(err_str):
                    blocked.add("__QWEN_ALL__")
                    got_http_response = True
                    break
                if _is_quota_or_perm_error(err_str):
                    blocked.add(f"QWEN:{model}")
                if "HTTP 4" in err_str:
                    got_http_response = True
                continue
            choices = ((data.get("output") or {}).get("choices") or [])
            if choices:
                content = ((choices[0].get("message") or {}).get("content") or [])
                if isinstance(content, list):
                    txt = "".join(str(c.get("text") or "") for c in content if isinstance(c, dict)).strip()
                    if txt:
                        return txt, f"千问联网({model})"
                elif isinstance(content, str) and content.strip():
                    return content.strip(), f"千问联网({model})"
            txt = ((data.get("output") or {}).get("text") or "").strip()
            if txt:
                return txt, f"千问联网({model})"
            last_err = f"{model}: 返回为空"
        if got_http_response:
            break
    return None, last_err or "千问调用失败"


def _clean_ai_text(raw: str) -> str:
    return re.sub(r"^\s*<think>.*?</think>\s*", "", str(raw or ""), flags=re.S).strip()


def _call_gemini_pro(
    analysis: dict,
    reasons: list[str],
    disabled_models: set[str] | None = None,
) -> tuple[str | None, str]:
    """
    优先调用 Gemini Pro (默认 gemini-3.1-pro-preview -> gemini-2.5-pro -> gemini-3-flash-preview)：
    1) 先尝试原生 generateContent + google_search 实时联网检索；
    2) 若当前密钥层级不支持原生 google_search 工具，则自动切换为 Google News RSS 实时新闻注入 + OpenAI 兼容接口（预留充足思维预算防截断）。
    """
    key = _env("GEMINI_API_KEY")
    if not key:
        return None, ""

    primary = _env("GEMINI_MODEL", "gemini-3.1-pro-preview")
    fb = _env("GEMINI_FALLBACK_MODEL", "gemini-3-flash-preview")
    models = [
        m for m in dict.fromkeys([primary, "gemini-2.5-pro", fb, "gemini-2.5-flash"])
        if m and re.fullmatch(r"[A-Za-z0-9_./:-]{1,100}", m)
    ]

    blocked = disabled_models if disabled_models is not None else set()
    if "__GEMINI_ALL__" in blocked or (models and all(f"GEMINI:{m}" in blocked for m in models)):
        return None, "GEMINI本轮已熔断跳过"

    last_err = ""
    search_prompt = _build_prompt(analysis, reasons, with_search=True)
    for model in models:
        if f"GEMINI:{model}" in blocked:
            continue
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
        payload = {
            "contents": [{"role": "user", "parts": [{"text": search_prompt}]}],
            "tools": [{"google_search": {}}],
            "generationConfig": {
                "temperature": 0.2,
                "maxOutputTokens": 8192,
            },
        }
        try:
            data = _post_json(url, {"x-goog-api-key": key}, payload, timeout=45)
            cands = data.get("candidates") or []
            if cands:
                parts = ((cands[0].get("content") or {}).get("parts") or [])
                txt = "".join(
                    str(p.get("text") or "")
                    for p in parts
                    if isinstance(p, dict) and not p.get("thought")
                )
                txt = _clean_ai_text(txt)
                if txt:
                    gm = cands[0].get("groundingMetadata") or {}
                    grounded = bool(gm.get("webSearchQueries") or gm.get("groundingChunks") or gm.get("searchEntryPoint"))
                    tag = "GEMINI联网" if grounded else "GEMINI"
                    return txt, f"{tag}({model})"
                finish_reason = cands[0].get("finishReason") or "UNKNOWN"
                last_err = f"{model}(search): 返回为空(finish={finish_reason})"
            else:
                last_err = f"{model}(search): 返回为空"
        except Exception as exc:
            err_str = str(exc)
            last_err = f"{model}(search): {exc}"
            if _is_auth_error(err_str):
                blocked.add("__GEMINI_ALL__")
                return None, f"GEMINI: {exc}"
            if "HTTP 400" in err_str:
                break
            if _is_quota_or_perm_error(err_str):
                blocked.add(f"GEMINI:{model}")
            continue

    avail_compat = [] if "__GEMINI_ALL__" in blocked else [m for m in models if f"GEMINI:{m}" not in blocked]
    if not avail_compat:
        return None, last_err or "GEMINI调用失败"

    news_headlines = fetch_google_news_headlines(analysis)
    rss_prompt = _build_prompt(analysis, reasons, with_search=False, news_headlines=news_headlines)
    tag = "+GoogleNews联网" if news_headlines else "·未联网"
    compat_url = "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions"

    for model in avail_compat:
        is_pro = "pro" in model.lower()
        payload = {
            "model": model,
            "messages": [{"role": "user", "content": rss_prompt}],
            "max_completion_tokens": 8000 if is_pro else 2500,
            "reasoning_effort": "low",
            "temperature": 0.2,
        }
        try:
            data = _post_json(compat_url, {"Authorization": f"Bearer {key}"}, payload, timeout=45)
            choices = data.get("choices") or []
            if choices:
                txt = _clean_ai_text((choices[0].get("message") or {}).get("content") or "")
                if txt:
                    return txt, f"GEMINI({model}{tag})"
            last_err = f"{model}: 返回为空"
        except Exception as exc:
            err_str = str(exc)
            last_err = f"GEMINI({model}): {exc}"
            if _is_auth_error(err_str):
                blocked.add("__GEMINI_ALL__")
                break
            if _is_quota_or_perm_error(err_str):
                blocked.add(f"GEMINI:{model}")
            continue

    return None, last_err or "GEMINI调用失败"


def _call_openai_compat(prompt: str, has_web_news: bool = False) -> tuple[str | None, str]:
    candidates = []
    if _env("DASHSCOPE_API_KEY"):
        ws = _env("DASHSCOPE_WORKSPACE", "trial")
        if re.fullmatch(r"trial|(?:llm|ws)-[a-z0-9-]+", ws):
            candidates.append((
                "MINIMAX",
                f"https://{ws}.cn-beijing.maas.aliyuncs.com/compatible-mode/v1/chat/completions",
                _env("DASHSCOPE_API_KEY"),
                _env("MINIMAX_MODEL", "MiniMax-M2.5"),
            ))
    if _env("QINIU_API_KEY"):
        candidates.append((
            "QINIU",
            _env("QINIU_BASE_URL", "https://api.qnaigc.com/v1").rstrip("/") + "/chat/completions",
            _env("QINIU_API_KEY"),
            _env("QINIU_MODEL", "deepseek/deepseek-v4-pro-0813"),
        ))
    if _env("DEEPSEEK_API_KEY"):
        candidates.append((
            "DEEPSEEK",
            "https://api.deepseek.com/chat/completions",
            _env("DEEPSEEK_API_KEY"),
            _env("DEEPSEEK_MODEL", "deepseek-chat"),
        ))
    if _env("OPENAI_API_KEY"):
        candidates.append((
            "OPENAI",
            "https://api.openai.com/v1/chat/completions",
            _env("OPENAI_API_KEY"),
            _env("OPENAI_MODEL", "gpt-4.1-mini"),
        ))

    tag = "+GoogleNews联网" if has_web_news else "·未联网"
    last_err = ""
    for name, url, key, model in candidates:
        try:
            payload = {
                "model": model,
                "messages": [{"role": "user", "content": prompt}],
                "max_tokens": 350,
                "temperature": 0.2,
            }
            data = _post_json(url, {"Authorization": f"Bearer {key}"}, payload)
            choices = data.get("choices") or []
            if choices:
                txt = _clean_ai_text((choices[0].get("message") or {}).get("content") or "")
                if txt:
                    return txt, f"{name}({model}{tag})"
        except Exception as exc:
            last_err = f"{name}: {exc}"
            continue
    return None, last_err


def enrich_analyses_with_ai(
    analyses: list[dict],
    cache_path: Path,
    max_calls: int | None = None,
    cooldown_minutes: int | None = None,
    now_ts: float | None = None,
) -> tuple[list[dict], dict]:
    """
    仅对触发异常/高分条件的场次做轻量化 AI 归因，并将结果写入 analysis["ai_attribution"]。
    返回 (analyses, stats)。
    """
    ref_ts = now_ts if now_ts is not None else time.time()
    limit = max_calls if max_calls is not None else max(0, min(6, int(_env("AI_ATTR_MAX_MATCHES", "4"))))
    raw_cd = int(_env("AI_ATTR_COOLDOWN_MIN", "0"))
    eff_cooldown = (
        cooldown_minutes
        if cooldown_minutes is not None
        else (max(30, raw_cd) if raw_cd > 0 else 0)
    )

    cache: dict = {}
    if cache_path.exists():
        try:
            cache = json.loads(cache_path.read_text(encoding="utf-8"))
        except Exception:
            cache = {}

    has_gemini = bool(_env("GEMINI_API_KEY"))
    has_dashscope = bool(_env("DASHSCOPE_API_KEY"))
    has_compat = any(_env(k) for k in ("QINIU_API_KEY", "DEEPSEEK_API_KEY", "OPENAI_API_KEY"))
    if not has_gemini and not has_dashscope and not has_compat:
        return analyses, {"triggered": 0, "called": 0, "cached": 0, "note": "未配置 AI 密钥，跳过归因"}

    candidates: list[tuple[int, dict, list[str]]] = []
    for a in analyses:
        ok, prio, reasons = detect_attribution_triggers(a)
        if ok:
            candidates.append((prio, a, reasons))
    candidates.sort(key=lambda x: -x[0])

    called = 0
    cached_hits = 0
    degraded: list[str] = []
    errors: list[str] = []
    disabled_models: set[str] = set()
    prefer_gemini = _env("AI_PRIMARY", "GEMINI").upper() == "GEMINI"

    primary_gem = _env("GEMINI_MODEL", "gemini-3.1-pro-preview")
    fb_gem = _env("GEMINI_FALLBACK_MODEL", "gemini-3-flash-preview")
    gem_models = [
        m for m in dict.fromkeys([primary_gem, "gemini-2.5-pro", fb_gem, "gemini-2.5-flash"])
        if m and re.fullmatch(r"[A-Za-z0-9_./:-]{1,100}", m)
    ]

    def _gemini_usable() -> bool:
        return (
            has_gemini
            and "__GEMINI_ALL__" not in disabled_models
            and any(f"GEMINI:{m}" not in disabled_models for m in gem_models)
        )

    for _, a, reasons in candidates:
        key = a["match_key"]
        prev = cache.get(key)
        if not _needs_refresh(
            prev,
            a,
            ref_ts,
            cooldown_min=eff_cooldown,
            gemini_available=(_gemini_usable() if prefer_gemini else False),
        ):
            a["ai_attribution"] = {
                "summary": prev["summary"],
                "source": prev.get("source", "缓存"),
                "reasons": reasons,
                "cached": True,
            }
            cached_hits += 1
            continue

        if called >= limit:
            if isinstance(prev, dict) and prev.get("summary"):
                a["ai_attribution"] = {
                    "summary": prev["summary"],
                    "source": prev.get("source", "缓存"),
                    "reasons": reasons,
                    "cached": True,
                }
                cached_hits += 1
            continue

        summary: str | None = None
        source = ""
        err_msg = ""
        gemini_failed = False
        gemini_err = ""
        if has_gemini and prefer_gemini:
            if _gemini_usable():
                try:
                    summary, res_info = _call_gemini_pro(a, reasons, disabled_models=disabled_models)
                    if summary:
                        source = res_info
                    else:
                        gemini_failed = True
                        gemini_err = res_info or "GEMINI调用失败"
                        err_msg = gemini_err
                except Exception as exc:
                    gemini_failed = True
                    gemini_err = str(exc)
                    err_msg = gemini_err
            else:
                gemini_failed = True

        if not summary and has_dashscope:
            try:
                summary, res_info = _call_dashscope_search(
                    _build_prompt(a, reasons, with_search=True),
                    disabled_models=disabled_models,
                )
                if summary:
                    source = res_info
                elif res_info:
                    err_msg = (err_msg + " | " + res_info).strip(" | ")
            except Exception as exc:
                err_msg = (err_msg + " | " + str(exc)).strip(" | ")

        if not summary and (has_compat or has_dashscope):
            news_headlines = fetch_google_news_headlines(a)
            summary, res_info = _call_openai_compat(
                _build_prompt(a, reasons, with_search=False, news_headlines=news_headlines),
                has_web_news=bool(news_headlines),
            )
            if summary:
                source = res_info
            elif res_info and res_info not in err_msg:
                err_msg = (err_msg + " | " + res_info).strip(" | ")

        if not summary and has_gemini and not prefer_gemini:
            try:
                summary, res_info = _call_gemini_pro(a, reasons, disabled_models=disabled_models)
                if summary:
                    source = res_info
                elif res_info and res_info not in err_msg:
                    err_msg = (err_msg + " | " + res_info).strip(" | ")
            except Exception as exc:
                err_msg = (err_msg + " | " + str(exc)).strip(" | ")

        if summary:
            called += 1
            a["ai_attribution"] = {
                "summary": summary,
                "source": source,
                "reasons": reasons,
                "cached": False,
            }
            if gemini_err and gemini_err != "GEMINI本轮已熔断跳过" and not source.startswith("GEMINI"):
                deg_msg = f"{gemini_err} -> {source.split('(')[0]}"
                if deg_msg not in degraded:
                    degraded.append(deg_msg)
            cache_entry = {
                "ts": ref_ts,
                "summary": summary,
                "source": source,
                "pin_odds": (a.get("1x2") or {}).get("pin_odds"),
                "ah_line": ((a.get("handicap") or {}).get("pin_main_ah") or {}).get("line"),
            }
            if gemini_failed and not source.startswith("GEMINI"):
                cache_entry["gemini_failed_ts"] = ref_ts
            cache[key] = cache_entry
        else:
            if err_msg and err_msg not in errors:
                errors.append(err_msg)
            if isinstance(prev, dict) and prev.get("summary"):
                a["ai_attribution"] = {
                    "summary": prev["summary"],
                    "source": prev.get("source", "缓存"),
                    "reasons": reasons,
                    "cached": True,
                }
                cached_hits += 1

    # 清理超过 7 天的 AI 缓存
    cleaned = {
        k: v for k, v in cache.items()
        if isinstance(v, dict) and (ref_ts - float(v.get("ts") or 0)) <= 7 * 86400
    }
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    cache_path.write_text(json.dumps(cleaned, ensure_ascii=False, indent=2), encoding="utf-8")

    deg_note = f" · 降级: {'; '.join(degraded)}" if degraded else ""
    err_note = f" · 异常: {'; '.join(errors)}" if errors else ""
    return analyses, {
        "triggered": len(candidates),
        "called": called,
        "cached": cached_hits,
        "degraded": degraded,
        "errors": errors,
        "note": f"触发 {len(candidates)} 场（新调用 {called} · 复用缓存 {cached_hits}{deg_note}{err_note}）",
    }
