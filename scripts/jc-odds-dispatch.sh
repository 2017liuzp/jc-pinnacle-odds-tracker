#!/bin/bash
# 阿里云定时入口：先抓澳客结论，再让 GitHub 跑平博与竞彩。
# Cookie 与令牌只留在这台机器上。
set -u
ROOT="${HOME}/jc-odds"
TOKEN_FILE="${HOME}/.config/jc-odds/github_token"
PY="${HOME}/.bf43-venv/bin/python"
if [[ ! -x "$PY" ]]; then
  PY=python3
fi
mkdir -p "$ROOT"
if [[ ! -d "$ROOT/.git" ]]; then
  git clone --depth 1 https://github.com/2017liuzp/jc-pinnacle-odds-tracker.git "$ROOT" || exit 1
fi
cd "$ROOT"
git pull --rebase --autostash origin main || true
if ! "$PY" scripts/okooo_pull.py; then
  echo "澳客采集失败，继续发平博采集"
fi
if [[ -f data/okooo_signals.json ]]; then
  git add data/okooo_signals.json
  if ! git diff --staged --quiet; then
    git -c user.name=2017liuzp -c user.email=2017liuzp@users.noreply.github.com \
      commit -m "data: okooo derived signals" || true
    TOKEN=$(cat "$TOKEN_FILE")
    git push "https://x-access-token:${TOKEN}@github.com/2017liuzp/jc-pinnacle-odds-tracker.git" HEAD:main || echo "澳客结论没推上去，检查令牌是否有 Contents 写权限"
  fi
fi
TOKEN=$(cat "$TOKEN_FILE")
curl -fsS --max-time 30 -X POST \
  -H "Authorization: Bearer ${TOKEN}" \
  -H "Accept: application/vnd.github+json" \
  https://api.github.com/repos/2017liuzp/jc-pinnacle-odds-tracker/actions/workflows/track_odds.yml/dispatches \
  -d '{"ref":"main","inputs":{"send_email":"true","include_ended":"false","chained":"false"}}'
echo
