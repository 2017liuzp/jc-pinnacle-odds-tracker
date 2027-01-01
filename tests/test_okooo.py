import unittest
from datetime import datetime, timedelta, timezone

import tracker
from okooo_summary import line_to_float, summarize


EURO = """
<table>
<tr><td>1</td><td>Pinnacle**</td><td>1.71</td><td>4.45</td><td>4.48</td><td>1.71</td><td>4.37</td><td>4.54</td><td>0.96</td><td>0.97</td><td>0.97</td></tr>
<tr><td>4</td><td>必*</td><td>1.70</td><td>4.20</td><td>4.60</td><td>1.71</td><td>4.10</td><td>4.80</td><td>0.98</td><td>1.00</td><td>1.02</td></tr>
<tr><td></td><td>均值</td><td>1.63</td><td>4.14</td><td>4.42</td><td>1.66</td><td>4.23</td><td>4.41</td></tr>
</table>
"""

AH = """
<table>
<tr><td>4</td><td>必*</td><td>1.70</td><td>半球/一球</td><td>1.57</td><td>1.71</td><td>半球</td><td>2.37</td><td>0.98</td><td>1.01</td></tr>
<tr><td>9</td><td>Pinnacle**</td><td>1.85</td><td>半球/一球</td><td>1.97</td><td>1.90</td><td>半球/一球</td><td>2.01</td><td>0.99</td><td>0.96</td></tr>
</table>
"""

GOALS = """
<table>
<tr><td>均值</td><td>8.00</td><td>4.50</td><td>3.20</td><td>3.40</td><td>5.00</td><td>8.00</td><td>12.00</td><td>20.00</td></tr>
</table>
"""


class TestOkoooSummary(unittest.TestCase):
    def test_line_sign(self):
        self.assertEqual(line_to_float("半球/一球"), -0.75)
        self.assertEqual(line_to_float("受让半球"), 0.5)

    def test_summarize_keeps_conclusions_only(self):
        got = summarize(EURO, AH, GOALS)
        self.assertIn("平博 1.71/4.37/4.54", got["euro_line"])
        self.assertIn("必发主 1.70→1.71", got["euro_line"])
        self.assertIn("均值 1.66/4.23/4.41", got["euro_line"])
        self.assertIn("必*客1.02", got["euro_line"])
        self.assertIn("平博 半球/一球 未变", got["ah_line"])
        self.assertIn("必发 半球/一球→半球", got["ah_line"])
        self.assertIn("-0.75→-0.62", got["ah_line"])
        self.assertIn("总进球均值 0球8.00", got["goals_line"])
        self.assertNotIn("<td>", got["euro_line"])

    def test_stale_file_is_ignored(self):
        analyses = [{"match_key": "周五001_甲_乙"}]
        now = datetime(2027, 1, 1, 18, 0, tzinfo=timezone(timedelta(hours=8)))
        tracker._apply_okooo(analyses, now)
        self.assertNotIn("okooo", analyses[0])


if __name__ == "__main__":
    unittest.main()
