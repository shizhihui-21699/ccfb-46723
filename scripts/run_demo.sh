#!/usr/bin/env bash
# 一键演示：测试 + 端到端生成/校验/修订闭环
set -euo pipefail
cd "$(dirname "$0")/.."

echo "==> 1/2 运行测试"
python3 -m unittest discover -s tests -p "test_*.py"

echo
echo "==> 2/2 端到端演示（进程内假模型 + 规则校验 + 修订）"
python3 -m weather_broadcast.cli demo "$@"
