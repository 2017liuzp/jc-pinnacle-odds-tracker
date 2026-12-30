import os
import unittest
from unittest.mock import MagicMock, patch

import emailer
import jingcai_client as jc_cli
import pinnacle_client as pin_cli
import risk_analyzer as ra
import team_matcher as tm


class TestTracker(unittest.TestCase):
    def test_american_to_decimal(self):
        self.assertAlmostEqual(pin_cli.american_to_decimal(-200), 1.5, places=3)
        self.assertAlmostEqual(pin_cli.american_to_decimal(250), 3.5, places=3)
        self.assertIsNone(pin_cli.american_to_decimal(0))

    def test_team_matching(self):
        self.assertTrue(tm.teams_match("曼联", "Manchester United"))
        self.assertTrue(tm.teams_match("桑德兰", "Sunderland"))
        self.assertTrue(tm.teams_match("布里斯班", "Brisbane Roar"))
        self.assertFalse(tm.teams_match("曼联", "Manchester City"))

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
        self.assertIn("0~7+档", html_body)
        self.assertIn("平博Exact", html_body)
        self.assertIn("Top8", html_body)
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


if __name__ == "__main__":
    unittest.main()
