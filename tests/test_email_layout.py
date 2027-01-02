import unittest

import emailer


def _sample_analysis(**overrides):
    base = {
        "match_num": "周六005",
        "league": "意甲",
        "home": "佛罗伦萨",
        "away": "拉齐奥",
        "kickoff_str": "01-02 22:00",
        "matched_pinnacle": True,
        "1x2": {
            "jc_odds": [1.92, 3.15, 3.32],
            "jc_delta_init": [-0.03, 0.0, 0.07],
            "pin_odds": [2.300, 3.270, 3.440],
            "pin_delta_init": [-0.030, 0.010, 0.040],
            "pin_fair_probs": [0.422, 0.296, 0.282],
            "jc_item_payouts": [0.810, 0.934, 0.936],
            "signals": ["竞彩主胜过度压水(返还81.0% vs 整场87.8%)"],
        },
        "handicap": {
            "goal_line": "-1",
            "jc_hhad_odds": [4.19, 3.48, 1.63],
            "pin_main_ah": {"line": -0.25, "home": 1.971, "away": 1.935},
            "equiv_fair_probs": [0.207, 0.219, 0.573],
            "jc_hhad_item_payouts": [0.868, 0.764, 0.935],
            "signals": [],
        },
        "totals": {
            "pin_ou25": {"over": 2.070, "under": 1.826},
            "pin_over25_prob": 0.469,
            "jc_implied_mean_goals": 2.68,
            "jc_over25_prob": 0.498,
            "ttg_buckets": [
                {"label": "0球", "jc_odd": 10.5, "pin_odd": 10.02, "pin_fair_prob": 9.2, "jc_item_payout": 0.96},
                {"label": "1球", "jc_odd": 4.4, "pin_odd": 5.18, "pin_fair_prob": 17.7, "jc_item_payout": 0.78},
                {"label": "2球", "jc_odd": 3.25, "pin_odd": 3.58, "pin_fair_prob": 25.6, "jc_item_payout": 0.83, "is_top2": True},
                {"label": "3球", "jc_odd": 3.6, "pin_odd": 4.56, "pin_fair_prob": 20.1, "jc_item_payout": 0.72, "is_top2": True},
                {"label": "4球", "jc_odd": 5.8, "pin_odd": 6.48, "pin_fair_prob": 14.2, "jc_item_payout": 0.82},
                {"label": "5球", "jc_odd": 11.0, "pin_odd": 11.68, "pin_fair_prob": 7.9, "jc_item_payout": 0.86},
                {"label": "6球", "jc_odd": 20.0},
                {"label": "7+球", "jc_odd": 30.0},
            ],
            "pin_exact_goals": [{"label": "6+", "odd": 16.91, "fair_prob": 5.4}],
            "jc_6plus_odd": 12.0,
            "jc_6plus_payout": 0.65,
            "top2_goal_buckets": [
                {"label": "2球", "pin_fair_prob": 25.6},
                {"label": "3球", "pin_fair_prob": 20.1},
            ],
            "signals": [],
        },
        "correct_score": {
            "top_scores": [
                {"score": "1:1", "jc_odd": 5.7, "pin_odd": 6.32, "pin_fair_prob": 12.86, "jc_item_payout": 0.73},
                {"score": "1:0", "jc_odd": 6.5, "pin_odd": 8.73, "pin_fair_prob": 9.31, "jc_item_payout": 0.61},
            ],
            "best_value_scores": [],
            "heavily_suppressed_scores": [],
        },
        "risk": {
            "risk_level": "高风险",
            "risk_score": 63,
            "favorite": "主胜",
            "favorite_prob": 42.2,
            "upset_risk_prob": 57.8,
            "market_tag": "高危诱盘",
            "factors": ["【高危诱盘】平博主胜胜率仅42.2%"],
        },
    }
    base.update(overrides)
    return base


class TestEmailMobileLayout(unittest.TestCase):
    def test_overview_keeps_match_title_and_dual_risk_tags(self):
        html_body = emailer.build_email_html("2027-01-02 11:38", [_sample_analysis()])
        self.assertIn("风险总览", html_body)
        self.assertIn("佛罗伦萨 vs 拉齐奥", html_body)
        self.assertIn("高风险(63)", html_body)
        self.assertIn("高危诱盘", html_body)
        self.assertIn("平博热门 主胜 42.2% / 冷57.8%", html_body)
        self.assertIn("胜平负 1X2", html_body)
        self.assertIn("6+平16.91", html_body)
        self.assertNotIn(">编号</th>", html_body)
        self.assertNotIn(">场次</th>", html_body)
        self.assertNotIn("white-space:nowrap;'>主胜 42.2%", html_body)

    def test_long_team_names_and_chicken_rib_tag_are_preserved(self):
        analysis = _sample_analysis(
            home="西布罗姆维奇",
            away="女王公园巡游者",
            league="英冠",
            risk={
                "risk_level": "中风险",
                "risk_score": 39,
                "favorite": "主胜",
                "favorite_prob": 48.5,
                "upset_risk_prob": 51.5,
                "market_tag": "竞彩鸡肋盘",
                "factors": [],
            },
        )
        html_body = emailer.build_email_html("2027-01-02 11:38", [analysis])
        self.assertIn("西布罗姆维奇 vs 女王公园巡游者", html_body)
        self.assertIn("竞彩鸡肋", html_body)
        self.assertIn("中风险(39)", html_body)


if __name__ == "__main__":
    unittest.main()
