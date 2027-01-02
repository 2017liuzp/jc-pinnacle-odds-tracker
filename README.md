# 平博 (Pinnacle) vs 竞彩 四玩法水位追踪与风险分析系统

独立仓库，免第三方收费 API Key，定时抓取**平博（Pinnacle）**与**竞彩**同场比赛的四大核心盘口水位变化，并定量分析内外盘背离与冷门风险概率：

1. **胜平负 (`1X2` / `HAD`)**：平博乘法去水公平概率 vs 竞彩赔率返还率/EV，识别内盘单边防守压水、外盘领先与内外共振。
2. **让球盘 (`Asian & 3-Way Handicap` / `HHAD`)**：追踪平博亚盘主线变盘与水位变化，自动按规则等价换算竞彩让球（如 `主-1` 的 `让胜` 对标平博 `-1.5`、`让负` 对标 `+0.5`），识别 `让平` 等单项过度压水。
3. **大小球与总进球 (`Totals` / `TTG`)**：对比平博 `2.5` 球及主盘大小球与竞彩总进球分布预期均值。
4. **精确比分 (`Correct Score` / `CRS`)**：对比平博精确比分去水概率与竞彩比分返还率，标出被重点砍水的热门比分。
5. **风险概率评估 (`Risk Score 0~100`)**：综合中浅盘热门区间（1.60~2.15）、内盘防守背离、亚盘高水阻力与退盘幅度输出冷门风险评分。

## 目录结构

- `pinnacle_client.py`：免密钥直连平博 Arcadia Guest API，拉取 1X2、亚盘/欧式三项让球、大小球与精确比分
- `jingcai_client.py`：抓取竞彩在售场次胜平负、让球、总进球与精确比分
- `team_matcher.py`：中英文队名、联赛映射与开赛时间校验
- `risk_analyzer.py`：水位变化追踪、规则等价转换与风险概率打分
- `report_builder.py`：输出 Markdown 报告与静态 HTML 看板
- `tracker.py`：主调度脚本，保存时序快照（`data/odds_history.json` & `data/snapshots/*.jsonl`）
- `emailer.py`：生成兼容 QQ 邮箱的内联 HTML 报告并通过 SMTP SSL 自动推送
- `ai_attribution.py`：仅对异常/高风险场次触发轻量化 AI 联网归因（内置 90 分钟冷却缓存）
- `.github/workflows/track_odds.yml`：北京时间 `11:00–00:30` 每 30 分钟自动抓取并推送报告

## 开启邮件推送与异常 AI 归因

在 GitHub 仓库的 `Settings → Secrets and variables → Actions` 中添加以下 Secrets：
- `QQ_EMAIL`：发件 QQ 邮箱
- `QQ_AUTH_CODE`：QQ 邮箱 POP3/SMTP 授权码
- `TO_EMAIL`：收件邮箱（可选，不填默认发给自己）
- `GEMINI_API_KEY`（可选）：Google AI Studio 密钥，优先使用 Gemini Pro 联网归因（默认无实质变盘不重刷）
- `DASHSCOPE_API_KEY`（可选）：阿里云百炼密钥，作为备用联网归因通道
- `GOOGLE_SHEETS_CREDENTIALS`（可选）：Google Service Account JSON（原文或 Base64，可复用 `jc-polymarket-monitor` 同一服务账号）
- `GOOGLE_SHEET_ID`（可选）：新建的 Google 表格 ID 或完整 URL（需将该表格共享给服务账号 `client_email` 编辑权限；启用后自动维护 `📊 赛事初终盘与结算台账` 与按月分表 `📈 YYYY-MM变盘流水`）

如需仅在赔率发生变化时才发邮件，可在 `Variables` 中新增 `EMAIL_ON_CHANGE_ONLY=true`。

## 本地运行

```bash
python3 tracker.py
python3 -m unittest discover -s tests -v
```
