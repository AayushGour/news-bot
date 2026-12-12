#!/system/bin/sh
LOG=/data/data/com.termux/files/home/supervisor/magisk-boot.log
{
  echo "magisk-start fired $(date)"
  i=0; until [ "$(getprop sys.boot_completed)" = "1" ] || [ $i -ge 60 ]; do sleep 2; i=$((i+1)); done
  sleep 20
  # root charge-cap watcher (45-60% band)
  setsid sh /data/adb/charge-watch.sh >/dev/null 2>&1 &
  echo "charge-watch launched"
  # the server stack as the termux app uid (inet+net_raw groups)
  su -g 3003 -g 3004 u0_a124 -c '/data/data/com.termux/files/usr/bin/bash /data/data/com.termux/files/home/bin/start-stack.sh' 2>&1
  echo "magisk-start invoked start-stack $(date)"
} >> "$LOG" 2>&1
