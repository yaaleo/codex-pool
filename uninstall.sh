#!/bin/sh
# 卸载 codex-pool。默认保留 ~/.codex-pool（各席位的登录）；加 --purge 连它一起删。
ROOT="${CODEX_POOL_ROOT:-$HOME/.codex-pool}"
BIN="$HOME/.local/bin"
launchctl bootout "gui/$(id -u)/com.codexpool.prime" 2>/dev/null && echo "✓ 已停止定时预热"
rm -f "$HOME/Library/LaunchAgents/com.codexpool.prime.plist"
[ -L "$BIN/codex-pool" ] && rm -f "$BIN/codex-pool" && echo "✓ 已删除 codex-pool 命令"
grep -q codex-pool-shim "$BIN/codex" 2>/dev/null && rm -f "$BIN/codex" && echo "✓ 已删除 codex shim"
grep -q claude-cli-wrapper "$BIN/claude" 2>/dev/null && rm -f "$BIN/claude" && echo "✓ 已删除命令行 claude"
if [ "$1" = --purge ]; then rm -rf "$ROOT" && echo "✓ 已删除 $ROOT（含各席位登录）"; fi
[ -f /Library/LaunchDaemons/com.codexpool.wake.plist ] && echo "还装着合盖定时唤醒，卸载：sudo sh wake/uninstall.sh"
exit 0
