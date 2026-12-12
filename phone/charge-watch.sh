#!/system/bin/sh
# Root battery watcher (launched from the Magisk late-start script).
# Holds charge in a 75-80% band; if $FLAG exists, charges to 100% instead.
# Env overrides (for off-phone tests): DRYRUN=1 logs writes instead of doing
# them, ONCE=1 runs a single iteration, CAP_NODE/CMD_NODE/FLAG/LOG/INTERVAL.
STOP_AT=80
RESUME_AT=75
FLAG="${FLAG:-/data/data/com.termux/files/home/.charge-full}"
CMD_NODE="${CMD_NODE:-/proc/mtk_battery_cmd/current_cmd}"
LOG="${LOG:-/data/adb/charge-watch.log}"
INTERVAL="${INTERVAL:-60}"
CAP_NODES="${CAP_NODE:-/sys/class/power_supply/battery/capacity /sys/class/power_supply/Battery/capacity /sys/class/power_supply/bms/capacity}"

log() { echo "$(date '+%Y-%m-%d %H:%M:%S') $*" >> "$LOG"; }

# decide <capacity> <flag_present 0|1> -> stop | resume | hold
decide() {
  if [ "$2" = 1 ]; then echo resume
  elif [ "$1" -ge "$STOP_AT" ]; then echo stop
  elif [ "$1" -le "$RESUME_AT" ]; then echo resume
  else echo hold; fi
}

read_cap() {
  for n in $CAP_NODES; do
    [ -r "$n" ] && { cat "$n"; return 0; }
  done
  return 1
}

write_cmd() {
  if [ "$DRYRUN" = 1 ]; then log "DRYRUN write '$1' > $CMD_NODE"
  else echo "$1" > "$CMD_NODE" || log "write to $CMD_NODE failed"; fi
}

main() {
  cap=$(read_cap) || { log "no battery capacity node found ($CAP_NODES); exiting"; exit 0; }
  [ -w "$CMD_NODE" ] || [ "$DRYRUN" = 1 ] || { log "no writable $CMD_NODE; exiting"; exit 0; }
  log "start: stop>=$STOP_AT resume<=$RESUME_AT flag=$FLAG"
  last=""
  while :; do
    cap=$(read_cap) || { log "capacity unreadable; retrying"; sleep "$INTERVAL"; continue; }
    flag=0; [ -e "$FLAG" ] && flag=1
    case "$cap" in ''|*[!0-9]*) log "bad capacity '$cap'"; sleep "$INTERVAL"; continue;; esac
    act=$(decide "$cap" "$flag")
    # re-assert every loop (a replug may reset the node); log only on change
    case "$act" in
      stop)   write_cmd "1 1" ;;
      resume) write_cmd "0 0" ;;
    esac
    [ "$act" != hold ] && [ "$act" != "$last" ] && log "cap=$cap flag=$flag -> $act" && last=$act
    [ "$ONCE" = 1 ] && exit 0
    sleep "$INTERVAL"
  done
}

# run main unless sourced (tests source this file to call decide)
case "${0##*/}" in charge-watch.sh) main;; esac
