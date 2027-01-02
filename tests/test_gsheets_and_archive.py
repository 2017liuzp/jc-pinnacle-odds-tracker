import gzip
import json
import os
import subprocess
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

import gsheets_sync as gs
import settlement as stl
import tracker


class TestGSheetsAndArchive(unittest.TestCase):
    def test_unlimited_odds_history_by_default(self):
        series = [
            {
                "ts": f"2027-01-01T00:{i % 60:02d}:00+08:00",
                "jc": {"had": [round(1.50 + i * 0.01, 2), 3.60, 4.50]},
                "pinnacle": {"1x2": [round(1.60 + i * 0.01, 3), 3.70, 4.60]},
            }
            for i in range(120)
        ]
        kept = tracker._trim_history_series(series)
        self.assertEqual(len(kept), 120)
        self.assertIs(kept[0], series[0])
        self.assertIs(kept[-1], series[-1])

        trimmed = tracker._trim_history_series(series, max_len=72)
        self.assertEqual(len(trimmed), 72)
        self.assertIs(trimmed[0], series[0])
        self.assertIs(trimmed[-1], series[-1])

    def test_compress_old_snapshots_and_bootstrap_from_gz(self):
        with tempfile.TemporaryDirectory() as tmp:
            snap_dir = Path(tmp) / "snapshots"
            snap_dir.mkdir()
            row_old = {
                "ts": "2026-12-30T20:00:00+08:00",
                "match_key": "周三001_主老_客老",
                "match_num": "周三001",
                "league": "英超",
                "home": "主老",
                "away": "客老",
                "kickoff_str": "12-31 03:30",
                "snapshot": {
                    "jc": {"had": [1.80, 3.40, 3.80], "goal_line": "-1", "hhad": [3.30, 3.40, 1.85], "ttg": {}, "crs": {}},
                    "pinnacle": {"matchup_id": 101, "1x2": [1.95, 3.55, 4.05], "main_ah": {"line": -0.5, "home": 1.95, "away": 1.95}},
                },
            }
            row_yest = {
                "ts": "2027-01-01T20:00:00+08:00",
                "match_key": "周五001_主昨_客昨",
                "match_num": "周五001",
                "league": "英超",
                "home": "主昨",
                "away": "客昨",
                "kickoff_str": "01-02 03:30",
                "snapshot": {
                    "jc": {"had": [2.00, 3.20, 3.30], "goal_line": "-1", "hhad": [3.80, 3.40, 1.72], "ttg": {}, "crs": {}},
                    "pinnacle": {"matchup_id": 102, "1x2": [2.15, 3.35, 3.55], "main_ah": {"line": -0.25, "home": 1.88, "away": 2.02}},
                },
            }
            row_today = {
                "ts": "2027-01-02T10:00:00+08:00",
                "match_key": "周六001_主今_客今",
                "match_num": "周六001",
                "league": "意甲",
                "home": "主今",
                "away": "客今",
                "kickoff_str": "01-02 22:00",
                "snapshot": {
                    "jc": {"had": [1.65, 3.50, 4.30], "goal_line": "-1", "hhad": [2.95, 3.25, 2.05], "ttg": {}, "crs": {}},
                    "pinnacle": {"matchup_id": 103, "1x2": [1.75, 3.70, 4.90], "main_ah": {"line": -0.75, "home": 1.96, "away": 1.94}},
                },
            }

            f_old = snap_dir / "2026-12-30.jsonl"
            f_yest = snap_dir / "2027-01-01.jsonl"
            f_today = snap_dir / "2027-01-02.jsonl"
            f_old.write_text(json.dumps(row_old, ensure_ascii=False) + "\n", encoding="utf-8")
            f_yest.write_text(json.dumps(row_yest, ensure_ascii=False) + "\n", encoding="utf-8")
            f_today.write_text(json.dumps(row_today, ensure_ascii=False) + "\n", encoding="utf-8")

            now_bj = datetime(2027, 1, 2, 12, 0, tzinfo=tracker.BJ_TZ)
            compressed = tracker.compress_old_snapshots(snap_dir, now_bj)
            self.assertEqual(compressed, 1)
            self.assertFalse(f_old.exists())
            f_old_gz = snap_dir / "2026-12-30.jsonl.gz"
            self.assertTrue(f_old_gz.exists())
            self.assertTrue(f_yest.exists())
            self.assertTrue(f_today.exists())
            self.assertIn("周三001_主老_客老", gzip.decompress(f_old_gz.read_bytes()).decode("utf-8"))

            ledger = {}
            stl.bootstrap_ledger_from_snapshots(ledger, snap_dir)
            self.assertTrue(ledger["bootstrapped"])
            self.assertIn("周三001_主老_客老", ledger["matches"])
            self.assertIn("周五001_主昨_客昨", ledger["matches"])
            self.assertIn("周六001_主今_客今", ledger["matches"])

    def test_rs256_jwt_signing_and_sheet_id_parsing(self):
        proc = subprocess.run(
            ["openssl", "genpkey", "-algorithm", "RSA", "-pkeyopt", "rsa_keygen_bits:2048"],
            capture_output=True,
            check=True,
            timeout=15,
        )
        pem = proc.stdout.decode("utf-8")
        msg = b"header.payload"
        sig_crypto = gs._sign_rs256(pem, msg, force_openssl=False)
        sig_openssl = gs._sign_rs256(pem, msg, force_openssl=True)
        self.assertTrue(sig_crypto)
        self.assertEqual(sig_crypto, sig_openssl)

        bare = "1AbCdEfGhIjKlMnOpQrStUvWxYz"
        url = f"https://docs.google.com/spreadsheets/d/{bare}/edit#gid=0"
        self.assertEqual(gs._extract_sheet_id(bare), bare)
        self.assertEqual(gs._extract_sheet_id(url), bare)
        self.assertEqual(gs._extract_sheet_id("bad"), "")

    def test_dual_tab_sync_upsert_settlement_backfill_and_flow_append(self):
        fake_sa = json.dumps({"client_email": "bot@test.iam.gserviceaccount.com", "private_key": "fake"})
        now_bj = datetime(2027, 1, 2, 10, 0, tzinfo=tracker.BJ_TZ)

        def _make_analysis(key, num, home, away, jc_had, pin_1x2, ah_line, score=65, ai_sum=""):
            a = {
                "match_key": key,
                "match_num": num,
                "league": "英超",
                "home": home,
                "away": away,
                "kickoff_str": "01-02 23:00",
                "1x2": {
                    "jc_odds": jc_had,
                    "jc_delta_init": [0.0, 0.0, 0.0],
                    "pin_odds": pin_1x2,
                    "pin_delta_init": [0.0, 0.0, 0.0],
                    "pin_fair_probs": [0.45, 0.27, 0.28],
                    "signals": ["内外共振"],
                },
                "handicap": {
                    "goal_line": "-1",
                    "jc_hhad_odds": [3.20, 3.30, 1.95],
                    "pin_main_ah": {"line": ah_line, "home": 1.95, "away": 1.95},
                    "signals": [],
                },
                "totals": {"pin_ou25": {"line": 2.5, "over": 1.85, "under": 2.02}, "jc_implied_mean_goals": 2.65, "signals": []},
                "risk": {"favorite": "主胜", "favorite_prob": 45.0, "upset_risk_prob": 55.0, "risk_score": score, "risk_level": "高风险", "market_tag": "高危诱盘", "factors": []},
            }
            if ai_sum:
                a["ai_attribution"] = {"source": "GEMINI联网(gemini-3.1-pro-preview)", "summary": ai_sum}
            return a

        a1 = _make_analysis("周六001_A_B", "周六001", "A", "B", [1.90, 3.30, 3.50], [2.10, 3.45, 3.60], -0.5, ai_sum="主力停赛。")
        a2 = _make_analysis("周六002_C_D", "周六002", "C", "D", [1.70, 3.40, 4.10], [1.85, 3.60, 4.40], -0.75)
        history = {
            "周六001_A_B": [{"ts": "2027-01-01T12:00:00+08:00", "jc": {"had": [1.90, 3.30, 3.50]}, "pinnacle": {"1x2": [2.10, 3.45, 3.60], "main_ah": {"line": -0.5, "home": 1.95, "away": 1.95}}}],
            "周六002_C_D": [{"ts": "2027-01-01T12:00:00+08:00", "jc": {"had": [1.70, 3.40, 4.10]}, "pinnacle": {"1x2": [1.85, 3.60, 4.40], "main_ah": {"line": -0.75, "home": 1.95, "away": 1.95}}}],
        }
        ledger = {
            "matches": {
                "周五001_X_Y": {
                    "match_key": "周五001_X_Y",
                    "match_num": "周五001",
                    "league": "西甲",
                    "home": "X",
                    "away": "Y",
                    "kickoff_str": "01-01 23:00",
                    "first_seen": "2027-01-01T08:00:00+08:00",
                    "jc_odds": [1.60, 3.50, 4.80],
                    "pin_odds": [1.72, 3.80, 5.10],
                    "favorite": "主胜",
                    "favorite_prob": 55.0,
                    "risk_level": "低风险",
                    "risk_score": 25,
                    "settled": True,
                    "score": "2:1",
                    "result_1x2": "主胜",
                    "fav_hit": True,
                    "over25_hit": True,
                }
            }
        }

        state = {"sheets": {}, "next_id": 10}

        def _fake_api(method, url, token, payload=None, timeout=25):
            if method == "GET" and "fields=sheets.properties" in url:
                return {"sheets": [{"properties": {"sheetId": sid, "title": title}} for title, sid in state["sheets"].items()]}
            if method == "POST" and url.endswith(":batchUpdate") and "values:batchUpdate" not in url:
                replies = []
                for req in payload.get("requests") or []:
                    if "addSheet" in req:
                        title = req["addSheet"]["properties"]["title"]
                        sid = state["next_id"]
                        state["next_id"] += 1
                        state["sheets"][title] = sid
                        replies.append({"addSheet": {"properties": {"sheetId": sid, "title": title}}})
                    elif "deleteSheet" in req:
                        target_id = req["deleteSheet"]["sheetId"]
                        for k, v in list(state["sheets"].items()):
                            if v == target_id:
                                state["sheets"].pop(k)
                        replies.append({})
                    else:
                        replies.append({})
                return {"replies": replies}
            if method == "GET" and "/values/" in url:
                return {"values": state.get("ledger_values", [])}
            calls.append((method, url, payload))
            return {}

        env_vars = {
            "GOOGLE_SHEETS_CREDENTIALS": fake_sa,
            "GOOGLE_SHEET_ID": "https://docs.google.com/spreadsheets/d/1AbCdEfGhIjKlMnOpQrStUvWxYz/edit",
        }
        with patch.dict(os.environ, env_vars, clear=False), patch("gsheets_sync._fetch_access_token", return_value="tok"):
            # 第 1 轮：自动建表 + 写入 2 场在售 + 1 场已完赛 + 流水追加 1 场
            calls = []
            with patch("gsheets_sync._sheets_api", side_effect=_fake_api):
                st1 = gs.sync_to_google_sheets(
                    run_hm="2027-01-02 10:00",
                    now_bj=now_bj,
                    analyses=[a1, a2],
                    changed_keys={"周六001_A_B"},
                    history=history,
                    ledger=ledger,
                    ai_cache={},
                    init_resolver=tracker._resolve_init_rec,
                )
            self.assertTrue(st1["ok"])
            self.assertIn(gs.LEDGER_TAB, state["sheets"])
            self.assertIn("📈 2027-01变盘流水", state["sheets"])
            self.assertEqual(st1["ledger_updated"], 0)
            self.assertEqual(st1["ledger_appended"], 3)
            self.assertEqual(st1["flow_appended"], 1)

            append_calls = [c for c in calls if ":append" in c[1]]
            ledger_rows = append_calls[0][2]["values"]
            flow_rows = append_calls[1][2]["values"]
            self.assertEqual(len(ledger_rows), 3)
            self.assertEqual(len(flow_rows), 1)
            self.assertEqual(flow_rows[0][1], "周六001_A_B")

            # 第 2 轮：a2 未变化跳过，a1 变动更新整行，周六002 从 active 移出并完赛 -> 只回填 Q4:T4
            state["ledger_values"] = [gs.LEDGER_HEADERS] + ledger_rows
            a1_mod = _make_analysis("周六001_A_B", "周六001", "A", "B", [1.85, 3.35, 3.60], [2.02, 3.50, 3.70], -0.5, ai_sum="主力停赛。")
            ledger["matches"]["周六002_C_D"] = {
                "match_key": "周六002_C_D",
                "match_num": "周六002",
                "league": "英超",
                "home": "C",
                "away": "D",
                "settled": True,
                "score": "1:0",
                "result_1x2": "主胜",
                "fav_hit": True,
                "over25_hit": False,
            }
            calls = []
            with patch("gsheets_sync._sheets_api", side_effect=_fake_api):
                st2 = gs.sync_to_google_sheets(
                    run_hm="2027-01-02 10:30",
                    now_bj=now_bj,
                    analyses=[a1_mod],
                    changed_keys={"周六001_A_B"},
                    history=history,
                    ledger=ledger,
                    ai_cache={},
                    init_resolver=tracker._resolve_init_rec,
                )
            self.assertTrue(st2["ok"])
            self.assertEqual(st2["ledger_updated"], 2)
            self.assertEqual(st2["ledger_appended"], 0)
            self.assertEqual(st2["flow_appended"], 1)

            batch_calls = [c for c in calls if "values:batchUpdate" in c[1]]
            updates = {d["range"]: d["values"][0] for d in batch_calls[0][2]["data"]}
            self.assertIn(f"'{gs.LEDGER_TAB}'!A2:T2", updates)
            self.assertIn(f"'{gs.LEDGER_TAB}'!Q3:T3", updates)
            self.assertEqual(updates[f"'{gs.LEDGER_TAB}'!Q3:T3"][:3], ["已完赛", "1:0", "主胜 · 正路命中 · 小2.5"])

            # 第 3 轮：完全无变化 -> 0 更新 0 追加
            updated_rows = [updates[f"'{gs.LEDGER_TAB}'!A2:T2"], ledger_rows[1][:16] + updates[f"'{gs.LEDGER_TAB}'!Q3:T3"], ledger_rows[2]]
            state["ledger_values"] = [gs.LEDGER_HEADERS] + updated_rows
            calls = []
            with patch("gsheets_sync._sheets_api", side_effect=_fake_api):
                st3 = gs.sync_to_google_sheets(
                    run_hm="2027-01-02 11:00",
                    now_bj=now_bj,
                    analyses=[a1_mod],
                    changed_keys=set(),
                    history=history,
                    ledger=ledger,
                    ai_cache={},
                    init_resolver=tracker._resolve_init_rec,
                )
            self.assertTrue(st3["ok"])
            self.assertEqual(st3["ledger_updated"], 0)
            self.assertEqual(st3["ledger_appended"], 0)
            self.assertEqual(st3["flow_appended"], 0)
            self.assertEqual(calls, [])


if __name__ == "__main__":
    unittest.main()
