#!/usr/bin/env bash
# 安装 macOS LaunchAgent；在主机仓库根运行，或用第一个参数指定主机仓库根。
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

plist_dir="$HOME/Library/LaunchAgents"
log_dir="$HOME/Library/Logs"
plist="$plist_dir/io.gateway-kit.mdns.plist"
log="$log_dir/gateway-kit-mdns.log"
mkdir -p "$plist_dir" "$log_dir"

python3 - "$kit_root/assets/units/io.gateway-kit.mdns.plist" "$plist" "$wrapper" "$log" <<'PY'
import sys
from pathlib import Path

template, target, wrapper, log = sys.argv[1:]
text = Path(template).read_text(encoding="utf-8")
text = text.replace("@GATEWAY_WRAPPER@", wrapper).replace("@LOG_PATH@", log)
Path(target).write_text(text, encoding="utf-8")
PY

launchctl bootout "gui/$(id -u)" "$plist" >/dev/null 2>&1 || true
launchctl bootstrap "gui/$(id -u)" "$plist"
launchctl enable "gui/$(id -u)/io.gateway-kit.mdns"
echo "已安装 LaunchAgent：$plist"
echo "日志：$log"
