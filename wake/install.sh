#!/bin/sh
# 让 Mac 每天 6:00、12:00、17:00（各过 30 秒）从睡眠中醒来一次，codex-pool 合盖时也能检查。
# 用法：在 codex-pool 目录里 sudo sh wake/install.sh      （加 test HH:MM:SS：今天这个时间再排一次测试唤醒）
set -e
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
[ "$(id -u)" -eq 0 ] || { say "需要管理员权限，请运行：sudo sh $0 $*" "Needs admin rights; run: sudo sh $0 $*"; exit 1; }
here=$(cd "$(dirname "$0")" && pwd)
P=/Library/LaunchDaemons/com.codexpool.wake.plist
install -m 644 -o root -g wheel "$here/com.codexpool.wake.plist" "$P"
plutil -lint "$P" >/dev/null
launchctl bootout system/com.codexpool.wake 2>/dev/null || true
launchctl bootstrap system "$P"
sleep 3
if [ "$1" = test ]; then  # sudo sh install.sh test 14:50:30   （今天这个时间排一次测试唤醒）
  t=$(date -j -f '%m/%d/%y %H:%M:%S' "$(date +%m/%d/%y) $2" +%s)
  [ "$t" -gt "$(date +%s)" ] || { say "测试时间 $2 已经过了，换一个晚一点的" "Test time $2 has already passed; pick a later one"; exit 1; }
  pmset schedule wake "$(date -r $t '+%m/%d/%y %H:%M:%S')" codex-pool-test
  echo
  say ">>> 测试唤醒排在 $(date -r $t '+%H:%M:%S')。现在就合上盖子，等到 $(date -r $((t + 180)) '+%H:%M') 以后再打开。" \
      ">>> Test wake scheduled for $(date -r $t '+%H:%M:%S'). Close the lid now; open it again after $(date -r $((t + 180)) '+%H:%M')."
fi
echo
say "已排好的唤醒：" "Scheduled wakes:"
pmset -g sched | grep "codex-pool" || say "（还没看到，过几秒再运行 pmset -g sched 看看）" "(none yet; run pmset -g sched again in a few seconds)"
