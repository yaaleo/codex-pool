#!/bin/sh
# 安装 codex-pool。每个选项都是可选的，只装你要的。
#   sh install.sh                只装 codex-pool 命令（~/.local/bin/codex-pool）
#   sh install.sh --shim         再让 `codex exec` / `codex review` 自动走席位池
#   sh install.sh --claude-shim  再让 `claude -p` 自动走 Claude 席位池（交互式 claude 不受影响）
#   sh install.sh --prime        再开启定时预热（macOS launchd，每 10 分钟看一眼，22:00-6:00 静默）
#   sh install.sh --claude       只装命令行 claude（用 Claude 桌面 App 自带的那份，macOS）
# 合盖定时唤醒另装：sudo sh wake/install.sh
# ~/.local/bin 里已经有你自己的 codex / claude 时，shim 装到 ~/.codex-pool/bin，按提示把它排到 PATH 前面。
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

ours() {  # 不存在，或者是本项目放的（带着其中一个标记）
  f=$1; shift
  [ -e "$f" ] || return 0
  for m in "$@"; do grep -q "$m" "$f" && return 0; done
  return 1
}
for arg in "$@"; do
  case "$arg" in
    --shim)
      if ours "$BIN/codex" codex-pool-shim; then
        install -m 755 "$here/bin/codex" "$BIN/codex"
        say "✓ codex exec / review 已接入席位池（临时绕过：CODEX_POOL_BYPASS=1）" \
            "✓ codex exec / review now go through the pool (bypass once: CODEX_POOL_BYPASS=1)"
      else  # 那里是你自己装的 codex：shim 放到别处，排在 PATH 前面
        mkdir -p "$ROOT/bin"
        install -m 755 "$here/bin/codex" "$ROOT/bin/codex"
        say "✓ codex shim 装在 $ROOT/bin/codex（$BIN/codex 是你自己的 codex，没动）。把它排到 PATH 最前面：" \
            "✓ codex shim installed at $ROOT/bin/codex ($BIN/codex is your own codex; left it alone). Put it first on PATH:"
        printf '    export PATH="%s/bin:$PATH"\n' "$ROOT"
      fi ;;
    --claude)
      if grep -q codex-pool-claude-shim "$BIN/claude" 2>/dev/null; then
        say "✓ $BIN/claude 已经是 claude shim 了（它也会用 Claude App 自带的那份）" \
            "✓ $BIN/claude is already the claude shim (it uses the app-bundled claude too)"
      elif ours "$BIN/claude" claude-cli-wrapper; then
        install -m 755 "$here/bin/claude" "$BIN/claude"
        say "✓ 命令行 claude 已就绪，先运行一次：claude auth login" "✓ claude CLI ready; run this once: claude auth login"
      else
        say "! $BIN/claude 已存在且不是本项目的，没动它" "! $BIN/claude exists and isn't ours; left it alone"
      fi ;;
    --claude-shim)
      if ours "$BIN/claude" claude-cli-wrapper codex-pool-claude-shim; then
        install -m 755 "$here/bin/claude-shim" "$BIN/claude"
        say "✓ claude -p 已接入 Claude 席位池（临时绕过：CODEX_POOL_BYPASS=1）；交互式 claude 照旧" \
            "✓ claude -p now goes through the Claude seats (bypass once: CODEX_POOL_BYPASS=1); interactive claude is unchanged"
      else  # 那里是你自己装的 claude（比如官方安装器的符号链接）：shim 放到别处，排在 PATH 前面
        mkdir -p "$ROOT/bin"
        install -m 755 "$here/bin/claude-shim" "$ROOT/bin/claude"
        say "✓ claude shim 装在 $ROOT/bin/claude（$BIN/claude 是你自己的 claude，没动）。把它排到 PATH 最前面：" \
            "✓ claude shim installed at $ROOT/bin/claude ($BIN/claude is your own claude; left it alone). Put it first on PATH:"
        printf '    export PATH="%s/bin:$PATH"\n' "$ROOT"
      fi ;;
    --prime)
      P="$HOME/Library/LaunchAgents/com.codexpool.prime.plist"
      mkdir -p "$(dirname "$P")"
      sed "s#__ROOT__#$ROOT#g" "$here/launchd/com.codexpool.prime.plist" > "$P"
      # 定时任务用你现在的 PATH 找 codex / claude（npm、Homebrew 装的也能找到）；
      # 设了 CODEX_BIN / CLAUDE_BIN 就照它们的来。CODEX_POOL_ROOT 也带上，自定义的位置定时任务也认
      plutil -replace EnvironmentVariables.PATH -string "$PATH:/usr/bin:/bin:/usr/sbin:/sbin" "$P"
      plutil -replace EnvironmentVariables.CODEX_POOL_ROOT -string "$ROOT" "$P"
      if [ -n "${CODEX_BIN:-}" ]; then plutil -replace EnvironmentVariables.CODEX_BIN -string "$CODEX_BIN" "$P"; fi
      if [ -n "${CLAUDE_BIN:-}" ]; then plutil -replace EnvironmentVariables.CLAUDE_BIN -string "$CLAUDE_BIN" "$P"; fi
      plutil -lint "$P" >/dev/null
      launchctl bootout "gui/$(id -u)/com.codexpool.prime" 2>/dev/null || true
      launchctl bootstrap "gui/$(id -u)" "$P"
      say "✓ 定时预热已开启（日志：$ROOT/prime.log；合盖也要准点：sudo sh wake/install.sh）" \
          "✓ Scheduled priming is on (log: $ROOT/prime.log; for lid-closed wakes: sudo sh wake/install.sh)"
      say "  它用你现在的 PATH 找 codex / claude；以后挪了位置，重新运行一次 sh install.sh --prime" \
          "  It finds codex / claude through your current PATH; if you move them, run sh install.sh --prime again"
      say "  还是找不到的话，把路径写死：CODEX_BIN=/path/to/codex CLAUDE_BIN=/path/to/claude sh install.sh --prime" \
          "  Still not found? Pin them: CODEX_BIN=/path/to/codex CLAUDE_BIN=/path/to/claude sh install.sh --prime" ;;
    *) say "不认识的参数：$arg" "Unknown option: $arg"; exit 1 ;;
  esac
done
case ":$PATH:" in *":$BIN:"*) ;; *) say "提示：把 $BIN 加进 PATH（例如在 ~/.zshrc 里加 export PATH=\"\$HOME/.local/bin:\$PATH\"）" \
         "Tip: add $BIN to your PATH (e.g. put export PATH=\"\$HOME/.local/bin:\$PATH\" in ~/.zshrc)" ;; esac
say "下一步：codex-pool add <名字>（Claude Code 席位加 --claude），再 codex-pool login <名字>" \
    "Next: codex-pool add <name> (add --claude for a Claude Code seat), then codex-pool login <name>"
