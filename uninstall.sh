#!/bin/sh
# 卸载 codex-pool。默认保留 ~/.codex-pool（各席位的登录）；加 --purge 连它一起删。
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
launchctl bootout "gui/$(id -u)/com.codexpool.prime" 2>/dev/null && say "✓ 已停止定时预热" "✓ Scheduled priming stopped"
rm -f "$HOME/Library/LaunchAgents/com.codexpool.prime.plist"
[ -L "$BIN/codex-pool" ] && rm -f "$BIN/codex-pool" && say "✓ 已删除 codex-pool 命令" "✓ Removed the codex-pool command"
grep -q codex-pool-shim "$BIN/codex" 2>/dev/null && rm -f "$BIN/codex" && say "✓ 已删除 codex shim" "✓ Removed the codex shim"
grep -q claude-cli-wrapper "$BIN/claude" 2>/dev/null && rm -f "$BIN/claude" && say "✓ 已删除命令行 claude" "✓ Removed the claude CLI wrapper"
grep -q codex-pool-shim "$ROOT/bin/codex" 2>/dev/null && rm -f "$ROOT/bin/codex" && say "✓ 已删除 codex shim（$ROOT/bin/codex）" "✓ Removed the codex shim ($ROOT/bin/codex)"
for f in "$BIN/claude" "$ROOT/bin/claude"; do
  grep -q codex-pool-claude-shim "$f" 2>/dev/null && rm -f "$f" && say "✓ 已删除 claude shim（$f）" "✓ Removed the claude shim ($f)"
done
rmdir "$ROOT/bin" 2>/dev/null
if [ "$1" = --purge ]; then
  # Claude 的登录可能存在钥匙串里，删目录之前先正常登出（只登出 ~/.codex-pool 里的席位，你平时的登录不动）
  if [ -f "$ROOT/codex_pool.py" ] && [ -f "$ROOT/state.json" ]; then
    for n in $(/usr/bin/python3 -c 'import json, sys
st = json.load(open(sys.argv[1]))
print(" ".join(n for n in st.get("order", []) if (st.get("seats", {}).get(n) or {}).get("provider") == "claude"
               and not st["seats"][n].get("home")))' "$ROOT/state.json" 2>/dev/null); do
      /usr/bin/python3 "$ROOT/codex_pool.py" remove "$n" --delete-login >/dev/null 2>&1 && say "✓ 已登出 Claude 席位 $n" "✓ Logged out Claude seat $n"
    done
  fi
  rm -rf "$ROOT" && say "✓ 已删除 $ROOT（含各席位登录和会话记录）" "✓ Deleted $ROOT (including seat logins and session history)"
fi
[ -f /Library/LaunchDaemons/com.codexpool.wake.plist ] && say "还装着合盖定时唤醒，卸载：sudo sh wake/uninstall.sh" "The lid-closed wake is still installed; remove it with: sudo sh wake/uninstall.sh"
exit 0
