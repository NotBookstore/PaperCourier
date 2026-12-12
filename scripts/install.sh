#!/usr/bin/env bash
# PaperCourier 一键安装：创建 .venv、安装依赖、生成 .env。
set -euo pipefail

cd "$(dirname "$0")/.."
ROOT="$(pwd)"
PYTHON="${PYTHON:-python3}"

info() { printf '%s\n' "$*"; }

if ! command -v "$PYTHON" >/dev/null 2>&1; then
  info "未找到 $PYTHON，请先安装 Python 3.11 或更高版本。"
  exit 1
fi

if ! "$PYTHON" - <<'PY'
import sys
raise SystemExit(0 if sys.version_info >= (3, 11) else 1)
PY
then
  info "需要 Python 3.11+，当前版本：$("$PYTHON" -V 2>&1)"
  exit 1
fi

if [ ! -x "$ROOT/.venv/bin/python" ]; then
  info "创建虚拟环境 .venv ..."
  "$PYTHON" -m venv "$ROOT/.venv"
fi

info "安装 Python 依赖 ..."
"$ROOT/.venv/bin/pip" install -q -r "$ROOT/requirements.txt"

if [ ! -f "$ROOT/.env" ]; then
  cp "$ROOT/.env.example" "$ROOT/.env"
  info "已生成 .env，请填写 QQ_APP_ID 和 QQ_APP_SECRET。"
fi

if command -v lp >/dev/null 2>&1 && command -v lpstat >/dev/null 2>&1; then
  if ! lpstat -p >/dev/null 2>&1; then
    info "提示：检测到 CUPS，但当前用户读不到打印机列表；请检查 cups 权限。"
  fi
else
  info "提示：未检测到 CUPS 的 lp / lpstat 命令。"
  info "      Debian/Ubuntu: sudo apt install cups cups-client"
  info "      没有打印机时可先在 .env 设置 PAPERCOURIER_DRY_RUN=true 体验。"
fi

info ""
info "安装完成。启动："
info "  ./start.sh"
info "然后打开 http://127.0.0.1:8790"
