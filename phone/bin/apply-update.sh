#!/data/data/com.termux/files/usr/bin/bash
# Wireless update orchestrator (D345/D347/D350). Run DETACHED by gateway.py (a
# copy at ~/.cache/apply-update.run.sh) — never inline: it restarts the gateway.
# Steps: capture SHA -> fetch+reset -> sync user artifacts -> detect root drift
# -> restart stack: -> health gate -> rollback on failure. Never calls su.
# Env knobs: DRYRUN=1, UPDATE_REF, REPO, BIN_DIR, SUP_DIR, STATUS_FILE,
# SUPERVISOR_URL, SUPERVISORCTL, ROOT_CHARGE, ROOT_BOOT, HEALTH_GRACE/TIMEOUT/POLL.
set -u
REPO=${REPO:-$HOME/news-bot}
UPDATE_REF=${UPDATE_REF:-main}
BIN_DIR=${BIN_DIR:-$HOME/bin}
SUP_DIR=${SUP_DIR:-$HOME/supervisor}
STATUS_FILE=${STATUS_FILE:-$HOME/.cache/update-status.json}
SUPERVISOR_URL=${SUPERVISOR_URL:-http://127.0.0.1:9001}
SUPERVISORCTL=${SUPERVISORCTL:-supervisorctl}
ROOT_CHARGE=${ROOT_CHARGE:-/data/adb/charge-watch.sh}
ROOT_BOOT=${ROOT_BOOT:-/data/adb/service.d/start-telegram-stack.sh}
HEALTH_GRACE=${HEALTH_GRACE:-30}      # all RUNNING this long (> app startsecs=15)
HEALTH_TIMEOUT=${HEALTH_TIMEOUT:-90}  # give up overall
HEALTH_POLL=${HEALTH_POLL:-2}
DRYRUN=${DRYRUN:-0}
KILL_FILE=${KILL_FILE:-$HOME/.update-kill}  # kill switch; `touch` it by hand to stop updates
ROOT_NOTE=""
PREV=""      # SHA before the update
MUTATED=0    # 1 once git reset has moved the tree
RESTARTED=0  # 1 once the stack has been restarted onto the NEW code

status() { # state step detail
  local d=${3//[\"\\]/\'}; d=${d//$'\n'/ }
  mkdir -p "$(dirname "$STATUS_FILE")"
  printf '{"state":"%s","step":"%s","detail":"%s","ts":%s,"pid":%s}\n' "$1" "$2" "$d" "$(date +%s)" "$$" \
    > "$STATUS_FILE.tmp" && mv "$STATUS_FILE.tmp" "$STATUS_FILE"
}

# run a mutating command, or just log it under DRYRUN
act() { if [ "$DRYRUN" = 1 ]; then echo "DRYRUN: $*"; else "$@"; fi; }

# user-owned artifacts only; never .env, data/ or models
sync_user() {
  local f
  act mkdir -p "$BIN_DIR" "$SUP_DIR"
  for f in "$REPO"/phone/bin/*; do
    [ -f "$f" ] && act cp -p "$f" "$BIN_DIR/"
  done
  [ -f "$REPO/phone/supervisord.conf" ] && act cp -p "$REPO/phone/supervisord.conf" "$SUP_DIR/"
  return 0
}

# root-owned targets: diff only, never su (D347)
root_drift() {
  local pairs=("$REPO/phone/charge-watch.sh:$ROOT_CHARGE" "$REPO/phone/service.d/start-telegram-stack.sh:$ROOT_BOOT")
  local p src live drift=""
  for p in "${pairs[@]}"; do
    src=${p%%:*}; live=${p#*:}
    [ -f "$src" ] || continue
    cmp -s "$src" "$live" 2>/dev/null || drift="$drift $(basename "$src")"
  done
  if [ -n "$drift" ]; then
    echo "root artifact update pending (${drift# }) — run phone/bin/sync-root-artifacts.sh as root"
  fi
}

killed() { [ -e "$KILL_FILE" ]; }

# put the tree back if the reset already happened, then mark aborted. If the
# stack was ALREADY restarted onto the new code (kill arrived during the restart
# or the health-wait), a disk-only revert would leave supervisor running the new
# code while the tree reads prev — so restart back onto prev too. Before any
# restart (checkpoint 3) the running stack is still prev, so RESTARTED guards out
# a pointless restart there (and keeps the disk-only abort fast).
abort() { # reason
  if [ "$MUTATED" = 1 ] && [ -n "$PREV" ]; then
    act git reset --hard "$PREV"
    sync_user
    [ "$RESTARTED" = 1 ] && restart_stack
  fi
  status aborted abort "$1"
}

# SIGTERM/SIGINT (e.g. gateway kill switch): same clean abort
on_signal() { abort "signalled; tree restored to ${PREV:0:8}"; exit 143; }

# supervisord login (SUPERVISOR_USER/PASSWORD, inherited from the gateway's env); unset =
# no auth, as before. Not routed through act(): DRYRUN must never echo the password.
restart_stack() {
  if [ "$DRYRUN" = 1 ]; then echo "DRYRUN: $SUPERVISORCTL -s $SUPERVISOR_URL restart stack:"; return 0; fi
  if [ -n "${SUPERVISOR_USER:-}" ] && [ -n "${SUPERVISOR_PASSWORD:-}" ]; then
    "$SUPERVISORCTL" -s "$SUPERVISOR_URL" -u "$SUPERVISOR_USER" -p "$SUPERVISOR_PASSWORD" restart stack:
  else
    "$SUPERVISORCTL" -s "$SUPERVISOR_URL" restart stack:
  fi
}

# 0 = every stack:* program RUNNING continuously for HEALTH_GRACE; 1 = bad state or timeout
health_check() {
  [ "$DRYRUN" = 1 ] && { echo "DRYRUN: health_check"; return 0; }
  python3 - "$SUPERVISOR_URL/RPC2" "$HEALTH_GRACE" "$HEALTH_TIMEOUT" "$HEALTH_POLL" <<'PY'
import sys, time, xmlrpc.client
url, grace, timeout, poll = sys.argv[1], float(sys.argv[2]), float(sys.argv[3]), float(sys.argv[4])
BAD = {"BACKOFF", "FATAL", "EXITED", "UNKNOWN"}
import os, urllib.parse
u, p = os.environ.get("SUPERVISOR_USER", ""), os.environ.get("SUPERVISOR_PASSWORD", "")
if u and p:  # basic-auth credentials in the URL; unset = no auth, as before
    q = lambda x: urllib.parse.quote(x, safe="")
    url = url.replace("://", f"://{q(u)}:{q(p)}@", 1)
srv = xmlrpc.client.ServerProxy(url)
t0 = time.time(); ok_since = None
while time.time() - t0 < timeout:
    try:
        ps = [p for p in srv.supervisor.getAllProcessInfo() if p.get("group") == "stack"]
    except Exception:
        ps = []
    states = {p["statename"] for p in ps}
    if not ps or states & BAD:
        if ps:
            print("unhealthy: " + ",".join(sorted(states & BAD)), file=sys.stderr); sys.exit(1)
        ok_since = None
    elif states == {"RUNNING"}:
        ok_since = ok_since or time.time()
        if time.time() - ok_since >= grace:
            sys.exit(0)
    else:
        ok_since = None
    time.sleep(poll)
print("health timeout", file=sys.stderr); sys.exit(1)
PY
}

main() {
  case "$UPDATE_REF" in -*|*[!A-Za-z0-9._/-]*|"") status failed validate "bad UPDATE_REF"; return 2;; esac
  cd "$REPO" || { status failed validate "no repo $REPO"; return 2; }
  trap on_signal TERM INT
  local prev
  prev=$(git rev-parse HEAD) || { status failed validate "not a git repo"; return 2; }
  PREV=$prev
  killed && { abort "kill switch set"; return 3; }

  status fetching fetch "from origin/$UPDATE_REF (was ${prev:0:8})"
  if ! act git fetch origin; then status failed fetch "git fetch failed"; return 1; fi
  killed && { abort "kill switch set"; return 3; }
  MUTATED=1
  if ! act git reset --hard "origin/$UPDATE_REF"; then status failed fetch "reset failed"; return 1; fi

  status syncing sync "copying phone/ artifacts"
  sync_user
  ROOT_NOTE=$(root_drift)

  killed && { abort "kill switch set; update rolled back"; return 3; }
  status restarting restart "restarting stack:"
  RESTARTED=1
  restart_stack
  status health-checking health "waiting up to ${HEALTH_TIMEOUT}s"
  if health_check; then
    status success done "now $(git rev-parse --short HEAD) ${ROOT_NOTE}"
    return 0
  fi

  status restarting rollback "unhealthy, resetting to ${prev:0:8}"
  act git reset --hard "$prev"
  sync_user
  restart_stack
  if health_check; then
    status rolled-back done "unhealthy after update; restored ${prev:0:8}"
  else
    status rolled-back done "unhealthy after update AND after rollback to ${prev:0:8}; needs manual check"
  fi
  return 1
}

# run only when executed, so tests can `source` the functions
if [ "${BASH_SOURCE[0]}" = "$0" ]; then main; fi
