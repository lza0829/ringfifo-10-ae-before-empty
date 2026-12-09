#!/usr/bin/env bash
# 启动环队观测台后端（FastAPI + uvicorn），端口 13020。
# 本机无 root 时自动挂载用户态 EDA 工具链（/tmp/eda，由解包 deb 得到）；
# 容器/Docker 内若已装 iverilog/yosys，则直接使用系统 PATH。
# 日志：启动方重定向到 /workspace/evidence/service.log。
#
# 注意：中文环境变量名（环队目录 等）不经过 shell 变量展开，统一用 env
# 以 "名字=值" 字符串注入，避免 C locale 下 bash 标识符解析报 bad substitution。
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
mkdir -p "$ROOT/evidence"

# --- 用户态 EDA 兜底（不覆盖系统已装工具） ---
if ! command -v iverilog >/dev/null 2>&1 && [ -x /tmp/eda/usr/bin/iverilog ]; then
  export PATH="/tmp/eda/usr/bin:${PATH:-}"
  export LD_LIBRARY_PATH="/tmp/eda/usr/lib/x86_64-linux-gnu:/tmp/eda/usr/lib:${LD_LIBRARY_PATH:-}"
fi

SIM_LIMIT="${RINGFIFO_SIM_LIMIT:-15000}"
SYN_LIMIT="${RINGFIFO_SYNTH_LIMIT:-30000}"
PORT="${PORT:-13020}"
export PYTHONUNBUFFERED=1

cd "$ROOT/backend"
echo "[serve] root=$ROOT"
echo "[serve] iverilog=$(command -v iverilog || echo MISSING) yosys=$(command -v yosys || echo MISSING)"
echo "[serve] 仿真上限=${SIM_LIMIT}ms 综合上限=${SYN_LIMIT}ms 端口=${PORT}"

exec env \
  "环队目录=$ROOT" \
  "RINGFIFO_ROOT=$ROOT" \
  "仿真耗时上限毫秒=$SIM_LIMIT" \
  "综合耗时上限毫秒=$SYN_LIMIT" \
  python3 -m uvicorn app.main:app --host 0.0.0.0 --port "$PORT"
