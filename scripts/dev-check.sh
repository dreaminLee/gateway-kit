#!/usr/bin/env bash
# 开发期静态检查与本地测试。宿主机门禁不依赖这些工具；gateway check 仍只用标准库。
set -euo pipefail

here=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
root=$(cd -- "$here/.." && pwd)
cd "$root"

if ! command -v uv >/dev/null 2>&1; then
  echo "需要 uv：https://docs.astral.sh/uv/" >&2
  exit 1
fi

venv="$root/.venv"
if [ ! -x "$venv/bin/python" ]; then
  uv venv --python 3.11 "$venv"
fi
uv pip install --python "$venv/bin/python" --quiet -r "$root/requirements-dev.txt"

"$venv/bin/ruff" check .
"$venv/bin/ruff" format --check .
"$venv/bin/mypy"
"$venv/bin/basedpyright"
"$venv/bin/pytest"
PYTHONPATH="$root/src" "$venv/bin/python" -m unittest discover -s tests/gate -t .
