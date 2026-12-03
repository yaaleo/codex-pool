#!/bin/sh
# 让 Mac 每天 6:00、12:00、17:00（各过 30 秒）从睡眠中醒来一次，codex-pool 合盖时也能检查。
# 用法：sudo sh ~/.codex-pool/wake/install.sh      （加 test HH:MM:SS：今天这个时间再排一次测试唤醒）
set -e
[ "$(id -u)" -eq 0 ] || { echo "需要管理员权限，请运行：sudo sh $0 $*"; exit 1; }
here=$(cd "$(dirname "$0")" && pwd)
P=/Library/LaunchDaemons/com.codexpool.wake.plist
install -m 644 -o root -g wheel "$here/com.codexpool.wake.plist" "$P"
plutil -lint "$P" >/dev/null
launchctl bootout system/com.codexpool.wake 2>/dev/null || true
launchctl bootstrap system "$P"
sleep 3
if [ "$1" = test ]; then  # sudo sh install.sh test 14:50:30   （今天这个时间排一次测试唤醒）
  t=$(date -j -f '%m/%d/%y %H:%M:%S' "$(date +%m/%d/%y) $2" +%s)
  [ "$t" -gt "$(date +%s)" ] || { echo "测试时间 $2 已经过了，换一个晚一点的"; exit 1; }
  pmset schedule wake "$(date -r $t '+%m/%d/%y %H:%M:%S')" codex-pool-test
  echo
  echo ">>> 测试唤醒排在 $(date -r $t '+%H:%M:%S')。现在就合上盖子，等到 $(date -r $((t + 180)) '+%H:%M') 以后再打开。"
fi
echo
echo "已排好的唤醒："
pmset -g sched | grep "codex-pool" || echo "（还没看到，过几秒再运行 pmset -g sched 看看）"
