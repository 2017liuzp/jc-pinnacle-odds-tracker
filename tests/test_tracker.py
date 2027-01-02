import os
import unittest
from unittest.mock import MagicMock, patch

import emailer
import jingcai_client as jc_cli
import pinnacle_client as pin_cli
import risk_analyzer as ra
import team_matcher as tm
import tracker


class TestTracker(unittest.TestCase):
    def test_american_to_decimal(self):
        self.assertAlmostEqual(pin_cli.american_to_decimal(-200), 1.5, places=3)
        self.assertAlmostEqual(pin_cli.american_to_decimal(250), 3.5, places=3)
        self.assertIsNone(pin_cli.american_to_decimal(0))

    def test_team_matching(self):
        self.assertTrue(tm.teams_match("曼联", "Manchester United"))
        self.assertTrue(tm.teams_match("桑德兰", "Sunderland"))
        self.assertTrue(tm.teams_match("布里斯班", "Brisbane Roar"))
        self.assertTrue(tm.teams_match("西布罗姆", "West Bromwich Albion"))
        self.assertFalse(tm.teams_match("曼联", "Manchester City"))

        fake_leagues = [{"id": 1977, "name": "England - Championship", "matchupCount": 1}]
        fake_bundle = {
            "matchups": [{
                "id": 999, "type": "matchup", "units": "Regular", "startTime": "2027-01-01T15:00:00Z",
                "participants": [
                    {"id": 1, "alignment": "home", "name": "Unmapped Newly Promoted"},
                    {"id": 2, "alignment": "away", "name": "Stoke City"},
                ],
            }],
            "markets": [{"matchupId": 999, "period": 0, "type": "moneyline", "prices": [
                {"designation": "home", "price": 120}, {"designation": "draw", "price": 220}, {"designation": "away", "price": 180},
            ]}],
        }
        jc_item = {"key": "周五999_未知新军_斯托克城", "league": "英冠", "home": "未知新军", "away": "斯托克城", "kickoff_ts": 1798815600.0}
        with patch("pinnacle_client.fetch_active_soccer_leagues", return_value=fake_leagues), \
             patch("pinnacle_client.fetch_league_bundle", return_value=fake_bundle):
            matched = pin_cli.match_pinnacle_events([jc_item])
        self.assertIn("周五999_未知新军_斯托克城", matched)
        self.assertEqual(matched["周五999_未知新军_斯托克城"]["home_en"], "Unmapped Newly Promoted")

    def test_leeds_moneyline_recovered_when_league_dump_omits_prices(self):
        from datetime import datetime, timezone

        ko = datetime(2027, 1, 1, 20, 0, tzinfo=timezone.utc).timestamp()
        fake_leagues = [{"id": 1980, "name": "England - Premier League", "matchupCount": 1}]
        fake_bundle = {
            "matchups": [{
                "id": 1642354461,
                "type": "matchup",
                "units": "Regular",
                "startTime": "2027-01-01T20:00:00Z",
                "participants": [
                    {"alignment": "home", "name": "Leeds United"},
                    {"alignment": "away", "name": "Everton"},
                ],
            }],
            "markets": [],
        }
        related = [
            {
                "matchupId": 1642354461,
                "period": 0,
                "type": "moneyline",
                "prices": [
                    {"designation": "home", "price": -117},
                    {"designation": "draw", "price": 256},
                    {"designation": "away", "price": 369},
                ],
            },
            {
                "matchupId": 1642354461,
                "period": 0,
                "type": "spread",
                "isAlternate": False,
                "prices": [
                    {"designation": "home", "price": -116, "points": -0.5},
                    {"designation": "away", "price": 105, "points": 0.5},
                ],
            },
        ]
        jc_item = {
            "key": "周五009_利兹联_埃弗顿",
            "league": "英超",
            "home": "利兹联",
            "away": "埃弗顿",
            "kickoff_ts": ko,
        }
        with patch("pinnacle_client.fetch_active_soccer_leagues", return_value=fake_leagues), \
             patch("pinnacle_client.fetch_league_bundle", return_value=fake_bundle), \
             patch("pinnacle_client.fetch_related_straight_markets", return_value=related) as related_fetch:
            matched = pin_cli.match_pinnacle_events([jc_item])
        related_fetch.assert_called_once_with(1642354461)
        row = matched["周五009_利兹联_埃弗顿"]
        self.assertEqual(len(row["1x2"]), 3)
        self.assertIsNotNone(row["main_ah"])
        self.assertAlmostEqual(row["main_ah"]["line"], -0.5)

        # 联赛包里已有三项盘时，不再额外请求单场
        fake_bundle["markets"] = related
        with patch("pinnacle_client.fetch_active_soccer_leagues", return_value=fake_leagues), \
             patch("pinnacle_client.fetch_league_bundle", return_value=fake_bundle), \
             patch("pinnacle_client.fetch_related_straight_markets", return_value=related) as related_fetch:
            pin_cli.match_pinnacle_events([jc_item])
        related_fetch.assert_not_called()

    def test_carry_forward_last_good_pinnacle_when_prices_blank(self):
        blank = {"matchup_id": 1642354461, "home_en": "Leeds United", "away_en": "Everton", "1x2": None, "main_ah": None}
        series = [{
            "pinnacle": {
                "1x2": [1.833, 3.61, 4.78],
                "main_ah": {"line": -0.5, "home": 1.833, "away": 2.09, "is_alt": False},
            }
        }]
        healed = pin_cli.fill_missing_pinnacle_from_history(blank, series)
        self.assertEqual(healed["1x2"], [1.833, 3.61, 4.78])
        self.assertTrue(healed["odds_carried_forward"])
        self.assertEqual(healed["matchup_id"], 1642354461)
        fresh = {"matchup_id": 1, "1x2": [1.9, 3.4, 4.2]}
        self.assertIs(pin_cli.fill_missing_pinnacle_from_history(fresh, series), fresh)

    def test_handicap_equivalence_and_defensive_suppression(self):
        jc = {
            "key": "周三002_曼联_桑德兰",
            "match_num": "周三002",
            "league": "英超",
            "home": "曼联",
            "away": "桑德兰",
            "kickoff_str": "12-31 03:30",
            "had": [1.39, 4.20, 5.50],
            "goal_line": "-1",
            "hhad": [2.40, 3.18, 2.45],
            "ttg": {"0球": 12.0, "1球": 5.5, "2球": 3.75, "3球": 3.6, "4球": 5.25, "5球": 9.0, "6球": 13.0, "7+球": 15.0},
            "crs": {"1:0": 6.5, "2:0": 6.2, "1:1": 7.5},
        }
        pin = {
            "matchup_id": 123,
            "league_en": "England - Premier League",
            "home_en": "Manchester United",
            "away_en": "Sunderland",
            "1x2": [1.58, 4.30, 6.20],
            "ah_lines": [
                {"line": -0.5, "home": 1.584, "away": 2.530, "is_alt": True},
                {"line": -1.0, "home": 2.000, "away": 1.925, "is_alt": False},
                {"line": -1.5, "home": 2.620, "away": 1.549, "is_alt": True},
            ],
            "main_ah": {"line": -1.0, "home": 2.000, "away": 1.925, "is_alt": False},
            "three_way_handicap": {},
            "ou_lines": [{"line": 2.5, "over": 1.78, "under": 2.10, "is_alt": False}],
            "main_ou": {"line": 2.5, "over": 1.78, "under": 2.10, "is_alt": False},
            "ou_25": {"line": 2.5, "over": 1.78, "under": 2.10, "is_alt": False},
            "exact_goals": {"0": 11.0, "1": 5.0, "2": 3.6, "3": 3.8, "4": 5.8, "5": 10.5, "6+": 18.0},
            "correct_score": {
                "1:0": 7.5, "2:0": 7.4, "1:1": 8.2, "2:1": 8.6,
                "0:0": 11.5, "3:0": 12.0, "3:1": 13.5, "0:1": 14.0, "2:2": 18.0,
            },
        }
        init_rec = {
            "jc": {"had": [1.49, 4.20, 5.20], "hhad": [2.45, 3.20, 2.40], "ttg": {}, "crs": {}},
            "pinnacle": {"1x2": [1.55, 4.35, 6.30], "main_ah": {"line": -1.0, "home": 1.95, "away": 1.97}},
        }
        res = ra.analyze_match(jc, pin, prev_rec=init_rec, init_rec=init_rec)

        hc = res["handicap"]
        self.assertIsNotNone(hc["equiv_fair_probs"])
        self.assertAlmostEqual(hc["equiv_fair_probs"][0], 0.3715, places=2)
        self.assertAlmostEqual(hc["equiv_fair_probs"][2], 0.3851, places=2)
        self.assertLess(hc["jc_hhad_item_payouts"][1], 0.80)
        self.assertTrue(any("内外盘背离" in s for s in res["1x2"]["signals"]))
        self.assertGreaterEqual(res["risk"]["risk_score"], 35)
        self.assertEqual(len(res["totals"]["ttg_buckets"]), 8)
        self.assertEqual(len(res["correct_score"]["top_scores"]), 8)
        self.assertTrue(res["correct_score"]["best_value_scores"])

        html_body = emailer.build_email_html("2026-12-30 20:40", [res])
        self.assertIn("曼联 vs 桑德兰", html_body)
        self.assertIn("胜平负 1X2", html_body)
        self.assertIn("核心：", html_body)
        self.assertIn("(概率", html_body)
        self.assertIn("[返", html_body)
        self.assertIn("6+平18.0", html_body)
        self.assertIn("性价比最高", html_body)

        mock_smtp = MagicMock()
        with patch.dict(os.environ, {"QQ_EMAIL": "a@qq.com", "QQ_AUTH_CODE": "secret", "TO_EMAIL": "b@qq.com"}, clear=False):
            with patch("emailer.smtplib.SMTP_SSL", return_value=mock_smtp) as ssl_cls:
                sent, msg = emailer.send_email_report("2026-12-30 20:40", [res])
        self.assertTrue(sent)
        self.assertIn("b@qq.com", msg)
        ssl_cls.assert_called_once()

    def test_parse_main_html_sample(self):
        sample = '''
        <tr data-homesxname="曼联" data-awaysxname="桑德兰" data-simpleleague="英超"
            data-matchnum="周三002" data-buyendtime="2099-12-31 03:30:00" data-rangqiu="-1">
          <p class="betbtn-row"><span class="betbtn">1.39</span><span class="betbtn">4.20</span><span class="betbtn">5.50</span></p>
          <p class="betbtn-row"><span class="betbtn">2.40</span><span class="betbtn">3.18</span><span class="betbtn">2.45</span></p>
        </tr>
        '''
        parsed = jc_cli.parse_main_html(sample)
        self.assertEqual(len(parsed), 1)
        self.assertEqual(parsed[0]["goal_line"], "-1")
        self.assertEqual(parsed[0]["had"], [1.39, 4.20, 5.50])
        self.assertEqual(parsed[0]["hhad"], [2.40, 3.18, 2.45])

    def test_continuous_risk_and_shading_vs_trap_distinction(self):
        # 1) 验证 1.59 与 1.60 之间连续平滑过渡，无硬台阶跳分
        jc_base = {"key": "t1", "had": [1.45, 4.00, 5.20], "goal_line": "-1", "hhad": [2.40, 3.30, 2.40], "ttg": {}, "crs": {}}
        r_159 = ra.analyze_match(jc_base, {"matchup_id": 1, "1x2": [1.59, 4.30, 5.80]})["risk"]["risk_score"]
        r_160 = ra.analyze_match(jc_base, {"matchup_id": 1, "1x2": [1.60, 4.30, 5.80]})["risk"]["risk_score"]
        self.assertLessEqual(abs(r_160 - r_159), 2)

        # 2) 竞彩深压热门水但平博稳健 (-0.75 低水且微降水) -> 竞彩鸡肋盘，不虚增至高风险
        jc_shade = {
            "key": "周三008_伊普斯_切尔西", "match_num": "周三008", "league": "英超",
            "home": "伊普斯", "away": "切尔西", "kickoff_str": "04:15",
            "had": [5.10, 4.20, 1.42], "goal_line": "+1", "hhad": [2.35, 3.45, 2.36], "ttg": {}, "crs": {},
        }
        pin_solid = {
            "matchup_id": 8, "home_en": "Ipswich Town", "away_en": "Chelsea",
            "1x2": [5.13, 4.06, 1.699],
            "main_ah": {"line": 0.75, "home": 2.03, "away": 1.901, "is_alt": False},
            "ah_lines": [{"line": 0.75, "home": 2.03, "away": 1.901, "is_alt": False}],
        }
        init_solid = {"jc": {"had": [5.10, 4.20, 1.42]}, "pinnacle": {"1x2": [5.07, 4.01, 1.714], "main_ah": {"line": 0.75, "home": 2.01, "away": 1.91}}}
        res_shade = ra.analyze_match(jc_shade, pin_solid, prev_rec=init_solid, init_rec=init_solid)
        self.assertEqual(res_shade["risk"]["market_tag"], "竞彩鸡肋盘")
        self.assertEqual(res_shade["risk"]["risk_level"], "中风险")
        self.assertLess(res_shade["risk"]["risk_score"], 50)
        ok_shade, _, _ = ai_attr.detect_attribution_triggers(res_shade)
        self.assertFalse(ok_shade)

        # 3) 竞彩深压热门水 + 平博浅盘高水/胜率<50% -> 高危诱盘，升入高风险并触发归因
        jc_trap = {
            "key": "周三005_纽卡_诺丁汉", "match_num": "周三005", "league": "英超",
            "home": "纽卡斯尔", "away": "诺丁汉", "kickoff_str": "03:30",
            "had": [1.69, 3.55, 3.76], "goal_line": "-1", "hhad": [3.50, 3.20, 1.85], "ttg": {}, "crs": {},
        }
        pin_weak = {
            "matchup_id": 5, "home_en": "Newcastle United", "away_en": "Nottingham Forest",
            "1x2": [2.01, 3.66, 3.92],
            "main_ah": {"line": -0.5, "home": 2.01, "away": 1.909, "is_alt": False},
            "ah_lines": [{"line": -0.5, "home": 2.01, "away": 1.909, "is_alt": False}],
        }
        res_trap = ra.analyze_match(jc_trap, pin_weak)
        self.assertEqual(res_trap["risk"]["market_tag"], "高危诱盘")
        self.assertEqual(res_trap["risk"]["risk_level"], "高风险")
        self.assertGreaterEqual(res_trap["risk"]["risk_score"], 60)
        ok_trap, _, trap_reasons = ai_attr.detect_attribution_triggers(res_trap)
        self.assertTrue(ok_trap)
        self.assertIn("高危诱盘共振", trap_reasons)

    def test_pin_initial_record_across_72_cap_and_delayed_pinnacle_open(self):
        # 1) 85 次连续变盘 -> 截断为 72 条，[0] 仍为第一口真初盘，[-1] 为第 85 条
        series = [
            {
                "ts": f"2027-01-01T{i:02d}:00:00+08:00",
                "jc": {"had": [round(1.80 + i * 0.01, 2), 3.40, 4.00]},
                "pinnacle": {"1x2": [round(1.90 + i * 0.01, 3), 3.50, 4.10]},
            }
            for i in range(85)
        ]
        trimmed = tracker._trim_history_series(series, max_len=72)
        self.assertEqual(len(trimmed), 72)
        self.assertIs(trimmed[0], series[0])
        self.assertIs(trimmed[-1], series[-1])

        # 2) series[0] 有竞彩初盘但平博未开盘，series[2] 首次开出平博初盘 -> 保留两条并正确解析真初盘
        delayed = []
        for i in range(87):
            has_pin = i >= 2
            delayed.append({
                "ts": f"2027-01-01T{i:02d}:00:00+08:00",
                "jc": {"had": [round(1.70 + i * 0.01, 2), 3.40, 4.20]},
                "pinnacle": {"1x2": [round(1.85 + (i - 2) * 0.01, 3), 3.55, 4.30]} if has_pin else {"1x2": None},
            })
        trimmed_delayed = tracker._trim_history_series(delayed, max_len=72)
        self.assertEqual(len(trimmed_delayed), 72)
        self.assertIs(trimmed_delayed[0], delayed[0])
        self.assertIs(trimmed_delayed[1], delayed[2])
        self.assertIs(trimmed_delayed[-1], delayed[-1])

        resolved = tracker._resolve_init_rec(trimmed_delayed)
        self.assertEqual(resolved["jc"]["had"], delayed[0]["jc"]["had"])
        self.assertEqual(resolved["pinnacle"]["1x2"], delayed[2]["pinnacle"]["1x2"])



import tempfile
from pathlib import Path
import ai_attribution as ai_attr


class TestAiAttribution(unittest.TestCase):
    def test_selective_ai_attribution_and_cache(self):
        anomalous = {
            "match_key": "周三005_纽卡斯尔_诺丁汉",
            "match_num": "周三005",
            "league": "英超",
            "home": "纽卡斯尔",
            "away": "诺丁汉",
            "kickoff_str": "12-31 03:30",
            "pinnacle_teams": "Newcastle United vs Nottingham Forest",
            "1x2": {
                "pin_odds": [2.10, 3.60, 3.50],
                "pin_delta_init": [0.12, -0.05, -0.15],
                "pin_delta_prev": [0.09, -0.04, -0.10],
                "pin_prob_delta_pct": [-2.8, 0.5, 2.3],
                "pin_fair_probs": [0.46, 0.27, 0.27],
                "jc_odds": [1.69, 3.55, 3.76],
                "jc_delta_init": [-0.08, 0.0, 0.10],
                "jc_item_payouts": [0.78, 0.96, 1.01],
                "signals": ["内外盘背离：竞彩主胜急降而平博未跟"],
            },
            "handicap": {"goal_line": "-1", "pin_main_ah": {"line": -0.5, "home": 2.05, "away": 1.85}, "ah_movement": {"init_line": -0.75, "cur_line": -0.5, "line_diff": 0.25}, "signals": []},
            "totals": {"pin_ou25": {"line": 2.5, "over": 1.85, "under": 2.00}, "jc_implied_mean_goals": 2.85, "signals": []},
            "correct_score": {"top_scores": []},
            "risk": {"risk_score": 72, "risk_level": "高风险", "factors": ["平博退盘"]},
        }
        normal = {
            "match_key": "周三002_曼联_桑德兰",
            "match_num": "周三002",
            "league": "英超",
            "home": "曼联",
            "away": "桑德兰",
            "kickoff_str": "12-31 03:30",
            "1x2": {"pin_odds": [1.56, 4.50, 5.80], "pin_delta_init": [0.0, 0.0, 0.0], "pin_delta_prev": [0.0, 0.0, 0.0], "pin_prob_delta_pct": [0.0, 0.0, 0.0], "signals": []},
            "handicap": {"goal_line": "-1", "pin_main_ah": {"line": -1.0, "home": 1.95, "away": 1.97}, "ah_movement": {"init_line": -1.0, "cur_line": -1.0, "line_diff": 0.0}, "signals": []},
            "totals": {"signals": []},
            "correct_score": {"top_scores": []},
            "risk": {"risk_score": 23, "risk_level": "低风险", "factors": []},
        }

        ok_anom, _, reasons = ai_attr.detect_attribution_triggers(anomalous)
        ok_norm, _, _ = ai_attr.detect_attribution_triggers(normal)
        self.assertTrue(ok_anom)
        self.assertFalse(ok_norm)
        self.assertTrue(any("急剧变盘" in r for r in reasons))

        with tempfile.TemporaryDirectory() as tmp:
            cache_file = Path(tmp) / "ai_cache.json"
            with patch.dict(os.environ, {"DASHSCOPE_API_KEY": "sk-test", "AI_ATTR_MAX_MATCHES": "2"}, clear=False):
                with patch("ai_attribution._call_dashscope_search", return_value=("主队主力中卫伤停，退盘有基本面支撑。", "千问联网(qwen3.7-plus)")) as mock_ds:
                    _, st1 = ai_attr.enrich_analyses_with_ai([anomalous, normal], cache_file, now_ts=10000.0)
                    self.assertEqual(st1["called"], 1)
                    self.assertEqual(st1["triggered"], 1)
                    self.assertIn("ai_attribution", anomalous)
                    self.assertNotIn("ai_attribution", normal)
                    self.assertFalse(anomalous["ai_attribution"]["cached"])
                    mock_ds.assert_called_once()

                    # 30 分钟后无新大幅变盘 -> 命中缓存不重复调用
                    anomalous.pop("ai_attribution")
                    _, st2 = ai_attr.enrich_analyses_with_ai([anomalous, normal], cache_file, now_ts=11800.0)
                    self.assertEqual(st2["called"], 0)
                    self.assertEqual(st2["cached"], 1)
                    self.assertTrue(anomalous["ai_attribution"]["cached"])

            html_body = emailer.build_email_html("2026-12-30 21:10", [anomalous])
            self.assertIn("AI 异动归因", html_body)
            self.assertIn("主队主力中卫伤停", html_body)

    def test_google_news_rss_fallback_and_offline_cache_refresh(self):
        rss_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
        <rss version="2.0"><channel>
          <item>
            <title>Forest team news v NUFC as double injury concern confirmed - Shields Gazette</title>
            <pubDate>Tue, 29 Dec 2026 11:00:00 GMT</pubDate>
          </item>
          <item>
            <title>Predicted lineup and team news - Yahoo Sports</title>
            <pubDate>Wed, 30 Dec 2026 05:00:00 GMT</pubDate>
          </item>
        </channel></rss>"""

        class _FakeResp:
            def __enter__(self):
                return self
            def __exit__(self, *args):
                return False
            def read(self):
                return rss_xml

        anomalous = {
            "match_key": "周三003_诺丁汉_纽卡斯尔",
            "match_num": "周三003",
            "league": "英超",
            "home": "诺丁汉",
            "away": "纽卡斯尔",
            "kickoff_str": "12-31 03:30",
            "pinnacle_teams": "Nottingham Forest vs Newcastle United",
            "1x2": {"pin_odds": [3.55, 3.60, 2.15], "pin_delta_init": [0.10, 0.0, -0.05], "pin_delta_prev": [0.10, 0.0, 0.0], "pin_prob_delta_pct": [0.7, 0.0, -0.5], "signals": []},
            "handicap": {"goal_line": "+1", "pin_main_ah": {"line": 0.25, "home": 2.02, "away": 1.88}, "ah_movement": {}, "signals": []},
            "totals": {"signals": []},
            "correct_score": {"top_scores": []},
            "risk": {"risk_score": 72, "risk_level": "高风险", "factors": []},
        }

        with patch("urllib.request.urlopen", return_value=_FakeResp()):
            headlines = ai_attr.fetch_google_news_headlines(anomalous)
        self.assertEqual(len(headlines), 2)
        self.assertIn("double injury concern", headlines[0])

        captured_prompts = []
        def _fake_compat(prompt, has_web_news=False):
            captured_prompts.append((prompt, has_web_news))
            tag = "+GoogleNews联网" if has_web_news else "·未联网"
            return "客胜回升结合新闻存在伤停疑虑。", f"MINIMAX(MiniMax-M2.5{tag})"

        with tempfile.TemporaryDirectory() as tmp:
            cache_file = Path(tmp) / "ai_cache.json"
            # 先写入一条 15 分钟前的未联网旧缓存，应触发自动刷新
            cache_file.write_text(
                '{"周三003_诺丁汉_纽卡斯尔": {"ts": 10000.0, "summary": "未联网分析", "source": "MINIMAX(MiniMax-M2.5·未联网)", "pin_odds": [3.55, 3.60, 2.15], "ah_line": 0.25}}',
                encoding="utf-8",
            )
            with patch.dict(os.environ, {"DASHSCOPE_API_KEY": "sk-test", "AI_ATTR_MAX_MATCHES": "2"}, clear=False):
                with patch("ai_attribution._call_dashscope_search", return_value=(None, "qwen3.7-plus: HTTP 403")), \
                     patch("ai_attribution.fetch_google_news_headlines", return_value=headlines), \
                     patch("ai_attribution._call_openai_compat", side_effect=_fake_compat):
                    _, st = ai_attr.enrich_analyses_with_ai([anomalous], cache_file, now_ts=10900.0)
                    self.assertEqual(st["called"], 1)
                    self.assertEqual(st["cached"], 0)
                    self.assertEqual(anomalous["ai_attribution"]["source"], "MINIMAX(MiniMax-M2.5+GoogleNews联网)")
                    self.assertTrue(captured_prompts[0][1])
                    self.assertIn("double injury concern", captured_prompts[0][0])

    def test_gemini_pro_primary_search_fallback_and_cache_upgrade(self):
        anomalous = {
            "match_key": "周五004_沃特福德_女王巡游",
            "match_num": "周五004",
            "league": "英冠",
            "home": "沃特福德",
            "away": "女王巡游",
            "kickoff_str": "01-01 23:00",
            "pinnacle_teams": "Watford vs Queens Park Rangers",
            "1x2": {"pin_odds": [2.88, 3.60, 2.37], "pin_delta_init": [0.12, 0.0, -0.09], "pin_delta_prev": [0.0, 0.0, 0.0], "pin_prob_delta_pct": [-1.8, 0.0, 1.8], "signals": []},
            "handicap": {"goal_line": "+1", "pin_main_ah": {"line": 0.25, "home": 1.85, "away": 2.02}, "ah_movement": {}, "signals": []},
            "totals": {"signals": []},
            "correct_score": {"top_scores": []},
            "risk": {"risk_score": 65, "risk_level": "高风险", "market_tag": "高危诱盘", "factors": []},
        }

        # 1) 原生 generateContent + google_search 联网返回（自动过滤 thought 思维块）
        native_resp = {
            "candidates": [{
                "content": {
                    "parts": [
                        {"thought": True, "text": "内部推理过程不应展示"},
                        {"text": "沃特福德主力中场停赛，平博降客胜有伤停支撑，建议顺看客不败。"},
                    ]
                },
                "groundingMetadata": {"webSearchQueries": ["Watford vs QPR team news"]},
            }]
        }
        with tempfile.TemporaryDirectory() as tmp:
            cache_file = Path(tmp) / "ai_cache.json"
            # 旧缓存是 MINIMAX，配置 GEMINI_API_KEY 后应自动升级替换为 GEMINI Pro
            cache_file.write_text(
                '{"周五004_沃特福德_女王巡游": {"ts": 10000.0, "summary": "旧MINIMAX结论", "source": "MINIMAX(MiniMax-M2.5+GoogleNews联网)", "pin_odds": [2.88, 3.60, 2.37], "ah_line": 0.25}}',
                encoding="utf-8",
            )
            with patch.dict(os.environ, {"GEMINI_API_KEY": "g-test", "DASHSCOPE_API_KEY": "sk-test"}, clear=False):
                with patch("ai_attribution._post_json", return_value=native_resp):
                    _, st = ai_attr.enrich_analyses_with_ai([anomalous], cache_file, now_ts=10300.0)
                    self.assertEqual(st["called"], 1)
                    self.assertEqual(anomalous["ai_attribution"]["source"], "GEMINI联网(gemini-3.1-pro-preview)")
                    self.assertNotIn("内部推理", anomalous["ai_attribution"]["summary"])
                    self.assertIn("主力中场停赛", anomalous["ai_attribution"]["summary"])

                # 2) 若原生 google_search 工具报 400，则自动回退至 OpenAI 兼容接口 + GoogleNews 实时新闻 + 4000 token 思维预算
                anomalous.pop("ai_attribution")
                cache_file.write_text("{}", encoding="utf-8")
                calls = []
                def _mock_post(url, headers, payload, timeout=45):
                    calls.append((url, payload))
                    if ":generateContent" in url:
                        raise RuntimeError("HTTP 400(google_search not supported)")
                    return {"choices": [{"message": {"content": "结合GoogleNews伤停标题，客队阵容更齐整。"}}]}

                with patch("ai_attribution._post_json", side_effect=_mock_post), \
                     patch("ai_attribution.fetch_google_news_headlines", return_value=["[Thu, 31 Dec] Watford injury blow before QPR"]):
                    _, st2 = ai_attr.enrich_analyses_with_ai([anomalous], cache_file, now_ts=10600.0)
                    self.assertEqual(st2["called"], 1)
                    self.assertEqual(anomalous["ai_attribution"]["source"], "GEMINI(gemini-3.1-pro-preview+GoogleNews联网)")
                    compat_payload = calls[-1][1]
                    self.assertEqual(compat_payload["model"], "gemini-3.1-pro-preview")
                    self.assertGreaterEqual(compat_payload["max_completion_tokens"], 4000)

    def test_circuit_breaker_cache_preservation_and_degraded_diagnostics(self):
        import json

        def _make_match(key: str, num: str, home: str, away: str, score: int) -> dict:
            return {
                "match_key": key,
                "match_num": num,
                "league": "英超",
                "home": home,
                "away": away,
                "kickoff_str": "01-02 23:00",
                "pinnacle_teams": f"{home} vs {away}",
                "1x2": {
                    "pin_odds": [2.10, 3.40, 3.50],
                    "pin_delta_init": [0.10, 0.0, -0.08],
                    "pin_delta_prev": [0.05, 0.0, -0.05],
                    "pin_prob_delta_pct": [-1.5, 0.0, 1.5],
                    "signals": [],
                },
                "handicap": {
                    "goal_line": "-1",
                    "pin_main_ah": {"line": -0.5, "home": 1.95, "away": 1.95},
                    "ah_movement": {},
                    "signals": [],
                },
                "totals": {"signals": []},
                "correct_score": {"top_scores": []},
                "risk": {"risk_score": score, "risk_level": "高风险", "factors": []},
            }

        m1 = _make_match("周六001_主1_客1", "周六001", "Home1", "Away1", 90)
        m2 = _make_match("周六002_主2_客2", "周六002", "Home2", "Away2", 75)
        m3 = _make_match("周六003_主3_客3", "周六003", "Home3", "Away3", 65)
        now_ts = 20000.0

        with tempfile.TemporaryDirectory() as tmp:
            cache_file = Path(tmp) / "ai_cache.json"
            cache_file.write_text(
                json.dumps(
                    {
                        "周六002_主2_客2": {
                            "ts": now_ts - 300.0,
                            "summary": "旧MINIMAX缓存",
                            "source": "MINIMAX(MiniMax-M2.5+GoogleNews联网)",
                            "pin_odds": [2.10, 3.40, 3.50],
                            "ah_line": -0.5,
                        },
                        "周六003_主3_客3": {
                            "ts": now_ts - 5 * 3600,
                            "summary": "旧GEMINI联网缓存",
                            "source": "GEMINI联网(gemini-3.1-pro-preview)",
                            "pin_odds": [2.10, 3.40, 3.50],
                            "ah_line": -0.5,
                        },
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )

            env_patch = {
                "GEMINI_API_KEY": "g-test",
                "DASHSCOPE_API_KEY": "sk-test",
                "AI_PRIMARY": "GEMINI",
            }
            with patch.dict(os.environ, env_patch, clear=False):
                # 1) m1 触发 Gemini 429 熔断：4 个模型各探测 1 次后熔断；m2 复用旧 MINIMAX；m3 超额仍保留旧 GEMINI 缓存
                with patch("ai_attribution._post_json", side_effect=RuntimeError("HTTP 429(RESOURCE_EXHAUSTED)")) as mock_post, \
                     patch("ai_attribution._call_dashscope_search", return_value=(None, "qwen3.7-plus: HTTP 403")), \
                     patch("ai_attribution.fetch_google_news_headlines", return_value=["[Fri, 01 Jan] Team news"]), \
                     patch("ai_attribution._call_openai_compat", return_value=("MiniMax兜底结论", "MINIMAX(MiniMax-M2.5+GoogleNews联网)")):
                    _, st1 = ai_attr.enrich_analyses_with_ai([m1, m2, m3], cache_file, max_calls=1, now_ts=now_ts)

                self.assertEqual(mock_post.call_count, 4)
                self.assertEqual(st1["called"], 1)
                self.assertEqual(st1["cached"], 2)
                self.assertFalse(m1["ai_attribution"]["cached"])
                self.assertEqual(m1["ai_attribution"]["source"], "MINIMAX(MiniMax-M2.5+GoogleNews联网)")
                self.assertTrue(m2["ai_attribution"]["cached"])
                self.assertEqual(m2["ai_attribution"]["summary"], "旧MINIMAX缓存")
                self.assertTrue(m3["ai_attribution"]["cached"])
                self.assertEqual(m3["ai_attribution"]["source"], "GEMINI联网(gemini-3.1-pro-preview)")
                self.assertTrue(any("HTTP 429" in d for d in st1["degraded"]))
                self.assertIn("降级:", st1["note"])

                saved_cache = json.loads(cache_file.read_text(encoding="utf-8"))
                self.assertEqual(saved_cache["周六001_主1_客1"]["gemini_failed_ts"], now_ts)

                # 2) 30 分钟后（未满 60 分钟升级冷却期）：m1 不再强刷，打破死循环
                for m in (m1, m2, m3):
                    m.pop("ai_attribution", None)
                with patch("ai_attribution._post_json", side_effect=RuntimeError("HTTP 429(RESOURCE_EXHAUSTED)")), \
                     patch("ai_attribution._call_dashscope_search", return_value=(None, "qwen3.7-plus: HTTP 403")), \
                     patch("ai_attribution.fetch_google_news_headlines", return_value=["[Fri, 01 Jan] Team news"]), \
                     patch("ai_attribution._call_openai_compat", return_value=("MiniMax兜底结论2", "MINIMAX(MiniMax-M2.5+GoogleNews联网)")):
                    ai_attr.enrich_analyses_with_ai([m1, m2, m3], cache_file, max_calls=2, now_ts=now_ts + 1800.0)
                self.assertTrue(m1["ai_attribution"]["cached"])

                # 3) 65 分钟后（已满 60 分钟升级冷却期）：Gemini 恢复后自动升级，且原生请求带 maxOutputTokens=8192
                for m in (m1, m2, m3):
                    m.pop("ai_attribution", None)
                captured_payloads = []
                def _ok_post(url, headers, payload, timeout=45):
                    captured_payloads.append(payload)
                    return {
                        "candidates": [{
                            "content": {"parts": [{"text": "Gemini恢复后的联网分析结论。"}]},
                            "groundingMetadata": {"webSearchQueries": ["Home1 Away1 team news"]},
                        }]
                    }

                with patch("ai_attribution._post_json", side_effect=_ok_post):
                    ai_attr.enrich_analyses_with_ai([m1, m2, m3], cache_file, max_calls=2, now_ts=now_ts + 3900.0)
                self.assertFalse(m1["ai_attribution"]["cached"])
                self.assertEqual(m1["ai_attribution"]["source"], "GEMINI联网(gemini-3.1-pro-preview)")
                self.assertEqual(captured_payloads[0]["generationConfig"]["maxOutputTokens"], 8192)

    def test_static_market_locks_cache_until_meaningful_move(self):
        import json

        def _make_match(pin_odds: list[float], ah_line: float) -> dict:
            return {
                "match_key": "周六010_主队_客队",
                "match_num": "周六010",
                "league": "英超",
                "home": "主队",
                "away": "客队",
                "kickoff_str": "01-02 23:00",
                "pinnacle_teams": "HomeFC vs AwayFC",
                "1x2": {
                    "pin_odds": pin_odds,
                    "pin_delta_init": [0.10, 0.0, -0.08],
                    "pin_delta_prev": [0.0, 0.0, 0.0],
                    "pin_prob_delta_pct": [-1.5, 0.0, 0.5],
                    "signals": [],
                },
                "handicap": {
                    "goal_line": "-1",
                    "pin_main_ah": {"line": ah_line, "home": 1.95, "away": 1.95},
                    "ah_movement": {},
                    "signals": [],
                },
                "totals": {"signals": []},
                "correct_score": {"top_scores": []},
                "risk": {"risk_score": 70, "risk_level": "高风险", "factors": []},
            }

        now_ts = 50000.0
        gem_resp = {
            "candidates": [{
                "content": {"parts": [{"text": "二次变盘后的联网复核结论。"}]},
                "groundingMetadata": {"webSearchQueries": ["HomeFC AwayFC team news"]},
            }]
        }

        with tempfile.TemporaryDirectory() as tmp:
            cache_file = Path(tmp) / "ai_cache.json"
            base_cache = {
                "周六010_主队_客队": {
                    "ts": now_ts - 12 * 3600,
                    "summary": "12小时前Gemini联网缓存",
                    "source": "GEMINI联网(gemini-3.1-pro-preview)",
                    "pin_odds": [2.10, 3.40, 12.00],
                    "ah_line": -0.5,
                }
            }
            cache_file.write_text(json.dumps(base_cache, ensure_ascii=False), encoding="utf-8")

            with patch.dict(os.environ, {"GEMINI_API_KEY": "g-test", "AI_PRIMARY": "GEMINI"}, clear=False):
                # 1) 12 小时后赔率未动、微动(<0.06)、或冷门高赔抖动(12.00->12.50，概率变动<1.5%) -> 全部复用缓存
                for odds in (
                    [2.10, 3.40, 12.00],
                    [2.14, 3.40, 12.00],
                    [2.10, 3.40, 12.50],
                ):
                    m = _make_match(odds, -0.5)
                    with patch("ai_attribution._post_json", return_value=gem_resp) as mock_post:
                        _, st = ai_attr.enrich_analyses_with_ai([m], cache_file, now_ts=now_ts)
                    self.assertEqual(st["called"], 0, msg=f"unexpected call for odds={odds}")
                    self.assertEqual(st["cached"], 1)
                    self.assertTrue(m["ai_attribution"]["cached"])
                    self.assertEqual(m["ai_attribution"]["summary"], "12小时前Gemini联网缓存")
                    mock_post.assert_not_called()

                # 2) 热门实质变盘 (2.10 -> 1.98，差值 0.12 >= 0.06 且隐含概率变动 2.89% >= 1.5%) -> 触发重刷
                m_move = _make_match([1.98, 3.40, 12.00], -0.5)
                with patch("ai_attribution._post_json", return_value=gem_resp) as mock_post:
                    _, st_move = ai_attr.enrich_analyses_with_ai([m_move], cache_file, now_ts=now_ts)
                self.assertEqual(st_move["called"], 1)
                self.assertEqual(st_move["cached"], 0)
                self.assertFalse(m_move["ai_attribution"]["cached"])
                mock_post.assert_called_once()

                # 3) 亚盘主线变盘 (-0.5 -> -0.75) -> 触发重刷
                cache_file.write_text(json.dumps(base_cache, ensure_ascii=False), encoding="utf-8")
                m_ah = _make_match([2.10, 3.40, 12.00], -0.75)
                with patch("ai_attribution._post_json", return_value=gem_resp) as mock_post:
                    _, st_ah = ai_attr.enrich_analyses_with_ai([m_ah], cache_file, now_ts=now_ts)
                self.assertEqual(st_ah["called"], 1)
                self.assertEqual(st_ah["cached"], 0)
                self.assertFalse(m_ah["ai_attribution"]["cached"])
                mock_post.assert_called_once()



import settlement as stl


class TestTotalsSignalsAndSettlement(unittest.TestCase):
    def test_early_lag_unilateral_shift_intraday_peaks_and_ledger(self):
        init_rec = {
            "ts": "2026-12-30T21:03:51+08:00",
            "jc": {
                "had": [4.3, 3.7, 1.57], "goal_line": "+1", "hhad": [2.02, 3.42, 2.85],
                "ttg": {"0球": 14.0, "1球": 5.7, "2球": 3.75, "3球": 3.5, "4球": 4.9, "5球": 8.2, "6球": 13.0, "7+球": 19.0},
                "crs": {},
            },
            "pinnacle": {
                "matchup_id": 401, "1x2": [4.98, 4.21, 1.662],
                "main_ah": {"line": 0.75, "home": 2.05, "away": 1.847, "is_alt": False},
                "main_ou": {"line": 2.75, "over": 1.862, "under": 2.01, "is_alt": False},
                "ou_25": {"line": 2.5, "over": 1.685, "under": 2.25, "is_alt": True},
                "exact_goals": {"0": 15.39, "1": 6.23, "2": 4.16, "3": 4.17, "4": 5.43, "5": 8.58, "6+": 10.35},
            },
        }
        peak_rec = {
            "ts": "2026-12-31T13:12:27+08:00",
            "jc": init_rec["jc"],
            "pinnacle": {
                "matchup_id": 401, "1x2": [5.29, 4.38, 1.621],
                "main_ah": {"line": 1.0, "home": 1.87, "away": 2.04, "is_alt": False},
                "main_ou": {"line": 3.0, "over": 1.901, "under": 1.99, "is_alt": False},
                "ou_25": {"line": 2.5, "over": 1.568, "under": 2.51, "is_alt": True},
                "exact_goals": {"0": 18.59, "1": 7.17, "2": 4.46, "3": 4.23, "4": 5.14, "5": 7.9, "6+": 8.63},
            },
        }

        # 阶段 1 (04:01)：平博升 3.0 球而竞彩尚未跟砍 -> 外盘大球先行·竞彩滞后
        jc_early = {"key": "周四001_中央海岸_墨尔本城", "match_num": "周四001", "league": "澳超", "home": "中央海岸", "away": "墨尔本城", "kickoff_str": "12-31 16:00", **init_rec["jc"]}
        pin_early = {
            "matchup_id": 401, "home_en": "Central Coast", "away_en": "Melbourne City",
            "1x2": [4.75, 4.28, 1.68],
            "main_ah": {"line": 0.75, "home": 2.03, "away": 1.862, "is_alt": False},
            "ah_lines": [{"line": 0.5, "home": 2.35, "away": 1.65}, {"line": 0.75, "home": 2.03, "away": 1.862}, {"line": 1.5, "home": 1.45, "away": 2.85}],
            "main_ou": {"line": 3.0, "over": 1.926, "under": 1.943, "is_alt": False},
            "ou_25": {"line": 2.5, "over": 1.578, "under": 2.46, "is_alt": True},
            "exact_goals": {"0": 17.57, "1": 6.89, "2": 4.39, "3": 4.16, "4": 5.15, "5": 7.93, "6+": 8.89},
        }
        ana_early = ra.analyze_match(jc_early, pin_early, prev_rec=init_rec, init_rec=init_rec, series=[init_rec])
        self.assertEqual(ana_early["totals"]["ttg_shift_tag"], "外盘大球先行·竞彩滞后")
        self.assertAlmostEqual(ana_early["totals"]["jc_6plus_odd"], 7.72, places=2)

        # 阶段 2 (15:51)：竞彩 0~2球↑ + 4~7+球↓，平博临场回吐至 2.75球/客-0.75 -> 单边防大球 + 放水慎博 + 盘中峰值记忆
        jc_late = {
            "key": "周四001_中央海岸_墨尔本城", "match_num": "周四001", "league": "澳超", "home": "中央海岸", "away": "墨尔本城", "kickoff_str": "12-31 16:00",
            "had": [4.3, 3.65, 1.58], "goal_line": "+1", "hhad": [2.02, 3.60, 2.73],
            "ttg": {"0球": 15.0, "1球": 6.25, "2球": 4.1, "3球": 3.5, "4球": 4.75, "5球": 7.5, "6球": 12.0, "7+球": 14.0},
            "crs": {},
        }
        pin_late = {
            "matchup_id": 401, "home_en": "Central Coast", "away_en": "Melbourne City",
            "1x2": [4.85, 3.97, 1.741],
            "main_ah": {"line": 0.75, "home": 1.952, "away": 1.952, "is_alt": False},
            "main_ou": {"line": 2.75, "over": 1.935, "under": 1.952, "is_alt": False},
            "ou_25": {"line": 2.5, "over": 1.73, "under": 2.17, "is_alt": True},
            "exact_goals": {"0": 14.78, "1": 6.14, "2": 4.1, "3": 4.0, "4": 5.7, "5": 9.39, "6+": 11.71},
        }
        ana_late = ra.analyze_match(jc_late, pin_late, prev_rec=peak_rec, init_rec=init_rec, series=[init_rec, peak_rec])
        self.assertEqual(ana_late["totals"]["ttg_shift_tag"], "单边防大球")
        self.assertTrue(ana_late["totals"]["bait_goal_buckets"])
        self.assertEqual(ana_late["totals"]["best_goal_buckets"], [])
        self.assertIn("主线曾升3球", ana_late["totals"]["intraday_note"])
        self.assertIn("客-1", ana_late["handicap"]["intraday_note"])

        # 阶段 3：验证账本锁存与完赛 2:5 自动结算汇总
        ledger = {}
        stl.record_prematch_signals(ledger, ana_early, "2026-12-31T04:01:00+08:00")
        stl.record_prematch_signals(ledger, ana_late, "2026-12-31T15:51:00+08:00")
        settled_cnt = stl.settle_ledger(ledger, score_map={"周四001_中央海岸_墨尔本城": "2:5"})
        self.assertEqual(settled_cnt, 1)
        summary = stl.summarize_ledger(ledger)
        self.assertEqual(summary["settled_count"], 1)
        by_name = {x["name"]: x for x in summary["items"]}
        self.assertEqual(by_name["外盘大球先行·竞彩滞后"]["hits"], 1)
        self.assertEqual(by_name["总进球单边防大球"]["hits"], 1)

        html_out = emailer.build_email_html("2026-12-31 15:51", [ana_late], ledger_summary=summary)
        self.assertIn("单边防大球", html_out)
        self.assertIn("放水慎博：", html_out)
        self.assertIn("盘中大球峰值", html_out)
        self.assertIn("实战信号累计验证账本", html_out)


if __name__ == "__main__":
    unittest.main()
