#!/usr/bin/env bash
# 把 bot/ 里的干净代码同步到 bot-live/（保留 .env、data/、.venv）。
set -euo pipefail
cd "$(dirname "$0")/.."

if ! command -v rsync >/dev/null 2>&1; then
  echo "需要 rsync：sudo apt install rsync" >&2
  exit 1
fi

rsync -a --delete \
  --exclude '.venv/' \
  --exclude 'data/' \
  --exclude '.env' \
  --exclude '__pycache__/' \
  --exclude '.pytest_cache/' \
  bot/ bot-live/

echo "已同步 bot/ -> bot-live/（.env、data/、.venv 未改动）"
echo "重启生产副本：cd bot-live && ./.venv/bin/python run.py"
