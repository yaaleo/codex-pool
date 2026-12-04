#!/bin/sh
# 卸载定时唤醒：在 codex-pool 目录里 sudo sh wake/uninstall.sh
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
[ "$(id -u)" -eq 0 ] || { say "需要管理员权限，请运行：sudo sh $0" "Needs admin rights; run: sudo sh $0"; exit 1; }
launchctl bootout system/com.codexpool.wake 2>/dev/null
rm -f /Library/LaunchDaemons/com.codexpool.wake.plist
pmset -g sched | sed -n "s/.*wake at \([0-9/]*\) \([0-9:]*\) by '\(codex-pool[^']*\)'.*/\1 \2 \3/p" |
while read d t owner; do
  yy=$(echo "$d" | sed 's#^\(..\)/\(..\)/..\(..\)$#\1/\2/\3#')
  pmset schedule cancel wake "$yy $t" "$owner"
done
say "已卸载。剩下的唤醒事件：" "Uninstalled. Remaining wake events:"; pmset -g sched
