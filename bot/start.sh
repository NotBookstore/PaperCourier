#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
if [ ! -x ".venv/bin/python" ]; then
  echo "尚未安装依赖。请先在仓库根目录运行 ./scripts/install.sh" >&2
  exit 1
fi
exec .venv/bin/python run.py
