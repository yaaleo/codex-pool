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
# 输出语言，规则和 codex-pool 一样：CODEX_POOL_LANG > `codex-pool lang` 的设置 > LC_ALL / LC_MESSAGES / LANG > macOS 系统语言
zh() {
  for v in "${CODEX_POOL_LANG:-}" \
           "$(sed -n 's/.*"lang": *"\([a-z]*\)".*/\1/p' "${CODEX_POOL_ROOT:-$HOME/.codex-pool}/state.json" 2>/dev/null | head -n 1)" \
           "${LC_ALL:-}" "${LC_MESSAGES:-}" "${LANG:-}" \
           "$(plutil -extract AppleLanguages.0 raw -o - "$HOME/Library/Preferences/.GlobalPreferences.plist" 2>/dev/null)"; do
    case "$v" in ""|auto|C|C.*|POSIX) ;; zh*) return 0 ;; *) return 1 ;; esac
  done
  return 1
}
if zh; then ZH=1; else ZH=; fi
say() { if [ -n "$ZH" ]; then printf '%s\n' "$1"; else printf '%s\n' "$2"; fi; }
mkdir -p "$ROOT" "$BIN"
install -m 755 "$here/codex_pool.py" "$ROOT/codex_pool.py"
ln -sf "$ROOT/codex_pool.py" "$BIN/codex-pool"
say "✓ codex-pool 命令 → $BIN/codex-pool" "✓ codex-pool command → $BIN/codex-pool"

ours() { [ ! -e "$1" ] || grep -q "$2" "$1"; }  # 不存在，或者是本项目放的
for arg in "$@"; do
  case "$arg" in
    --shim)
      if ours "$BIN/codex" codex-pool-shim; then
        install -m 755 "$here/bin/codex" "$BIN/codex"
        say "✓ codex exec / review 已接入席位池（临时绕过：CODEX_POOL_BYPASS=1）" \
            "✓ codex exec / review now go through the pool (bypass once: CODEX_POOL_BYPASS=1)"
      else
        say "! $BIN/codex 已存在且不是本项目的，没动它" "! $BIN/codex exists and isn't ours; left it alone"
      fi ;;
    --claude)
      if ours "$BIN/claude" claude-cli-wrapper; then
        install -m 755 "$here/bin/claude" "$BIN/claude"
        say "✓ 命令行 claude 已就绪，先运行一次：claude auth login" "✓ claude CLI ready; run this once: claude auth login"
      else
        say "! $BIN/claude 已存在且不是本项目的，没动它" "! $BIN/claude exists and isn't ours; left it alone"
      fi ;;
    --prime)
      P="$HOME/Library/LaunchAgents/com.codexpool.prime.plist"
      mkdir -p "$(dirname "$P")"
      sed "s#__ROOT__#$ROOT#g" "$here/launchd/com.codexpool.prime.plist" > "$P"
      plutil -lint "$P" >/dev/null
      launchctl bootout "gui/$(id -u)/com.codexpool.prime" 2>/dev/null || true
      launchctl bootstrap "gui/$(id -u)" "$P"
      say "✓ 定时预热已开启（日志：$ROOT/prime.log；合盖也要准点：sudo sh wake/install.sh）" \
          "✓ Scheduled priming is on (log: $ROOT/prime.log; for lid-closed wakes: sudo sh wake/install.sh)" ;;
    *) say "不认识的参数：$arg" "Unknown option: $arg"; exit 1 ;;
  esac
done
case ":$PATH:" in *":$BIN:"*) ;; *) say "提示：把 $BIN 加进 PATH（例如在 ~/.zshrc 里加 export PATH=\"\$HOME/.local/bin:\$PATH\"）" \
         "Tip: add $BIN to your PATH (e.g. put export PATH=\"\$HOME/.local/bin:\$PATH\" in ~/.zshrc)" ;; esac
say "下一步：codex-pool init seat1 seat2 seat3，然后逐个 codex-pool login seatN" \
    "Next: codex-pool init seat1 seat2 seat3, then codex-pool login seatN for each"
