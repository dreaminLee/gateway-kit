#!/usr/bin/env bash
# 安装 systemd user unit；在主机仓库根运行，或用第一个参数指定主机仓库根。
set -euo pipefail

here=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
kit_root=$(cd -- "$here/.." && pwd)
host_root=${1:-$(cd -- "$kit_root/.." && pwd)}
wrapper="$host_root/gateway/gateway"
config="$host_root/gateway/machine.toml"

if [ ! -f "$wrapper" ] || [ ! -f "$config" ]; then
  echo "找不到主机仓库：$host_root（需要 gateway/gateway 与 gateway/machine.toml）" >&2
  exit 1
fi

unit_dir="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
unit="$unit_dir/gateway-kit-mdns.service"
mkdir -p "$unit_dir"

python3 - "$kit_root/assets/units/gateway-kit-mdns.service" "$unit" "$wrapper" <<'PY'
import sys
from pathlib import Path

template, target, wrapper = sys.argv[1:]
text = Path(template).read_text(encoding="utf-8")
Path(target).write_text(text.replace("@GATEWAY_WRAPPER@", wrapper), encoding="utf-8")
PY

systemctl --user daemon-reload
if ! loginctl enable-linger "$USER"; then
  echo "警告：enable-linger 未生效；mDNS 只在用户会话期间运行" >&2
fi
systemctl --user enable --now gateway-kit-mdns.service
echo "已安装 systemd user unit：$unit"
systemctl --user --no-pager status gateway-kit-mdns.service || true
