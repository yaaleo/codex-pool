#!/bin/sh
# 卸载定时唤醒：sudo sh ~/.codex-pool/wake/uninstall.sh
[ "$(id -u)" -eq 0 ] || { echo "需要管理员权限，请运行：sudo sh $0"; exit 1; }
launchctl bootout system/com.codexpool.wake 2>/dev/null
rm -f /Library/LaunchDaemons/com.codexpool.wake.plist
pmset -g sched | sed -n "s/.*wake at \([0-9/]*\) \([0-9:]*\) by '\(codex-pool[^']*\)'.*/\1 \2 \3/p" |
while read d t owner; do
  yy=$(echo "$d" | sed 's#^\(..\)/\(..\)/..\(..\)$#\1/\2/\3#')
  pmset schedule cancel wake "$yy $t" "$owner"
done
echo "已卸载。剩下的唤醒事件："; pmset -g sched
