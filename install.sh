#!/bin/sh
# 安装 codex-pool。
#   sh install.sh            只装 codex-pool 命令（~/.local/bin/codex-pool）
#   sh install.sh --shim     再让 `codex exec` / `codex review` 自动走席位池
#   sh install.sh --prime    再开启定时预热（macOS launchd，每 10 分钟看一眼，22:00-6:00 静默）
#   sh install.sh --claude   再装命令行 claude（用 Claude 桌面 App 自带的那份，macOS）
# 合盖定时唤醒另装：sudo sh wake/install.sh
set -e
here=$(cd "$(dirname "$0")" && pwd)
ROOT="${CODEX_POOL_ROOT:-$HOME/.codex-pool}"
BIN="$HOME/.local/bin"
mkdir -p "$ROOT" "$BIN"
install -m 755 "$here/codex_pool.py" "$ROOT/codex_pool.py"
ln -sf "$ROOT/codex_pool.py" "$BIN/codex-pool"
echo "✓ codex-pool 命令 → $BIN/codex-pool"

ours() { [ ! -e "$1" ] || grep -q "$2" "$1"; }  # 不存在，或者是本项目放的
for arg in "$@"; do
  case "$arg" in
    --shim)
      if ours "$BIN/codex" codex-pool-shim; then
        install -m 755 "$here/bin/codex" "$BIN/codex"
        echo "✓ codex exec / review 已接入席位池（临时绕过：CODEX_POOL_BYPASS=1）"
      else
        echo "! $BIN/codex 已存在且不是本项目的，没动它"
      fi ;;
    --claude)
      if ours "$BIN/claude" claude-cli-wrapper; then
        install -m 755 "$here/bin/claude" "$BIN/claude"
        echo "✓ 命令行 claude 已就绪，先运行一次：claude auth login"
      else
        echo "! $BIN/claude 已存在且不是本项目的，没动它"
      fi ;;
    --prime)
      P="$HOME/Library/LaunchAgents/com.codexpool.prime.plist"
      mkdir -p "$(dirname "$P")"
      sed "s#__ROOT__#$ROOT#g" "$here/launchd/com.codexpool.prime.plist" > "$P"
      plutil -lint "$P" >/dev/null
      launchctl bootout "gui/$(id -u)/com.codexpool.prime" 2>/dev/null || true
      launchctl bootstrap "gui/$(id -u)" "$P"
      echo "✓ 定时预热已开启（日志：$ROOT/prime.log；合盖也要准点：sudo sh wake/install.sh）" ;;
    *) echo "不认识的参数：$arg"; exit 1 ;;
  esac
done
case ":$PATH:" in *":$BIN:"*) ;; *) echo "提示：把 $BIN 加进 PATH（例如在 ~/.zshrc 里加 export PATH=\"\$HOME/.local/bin:\$PATH\"）" ;; esac
echo "下一步：codex-pool init seat1 seat2 seat3，然后逐个 codex-pool login seatN"
