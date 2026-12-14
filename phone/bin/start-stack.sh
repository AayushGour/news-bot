#!/data/data/com.termux/files/usr/bin/bash
export PREFIX=/data/data/com.termux/files/usr
export HOME=/data/data/com.termux/files/home
export PATH=$HOME/bin:$PREFIX/bin:/system/bin
export LD_LIBRARY_PATH=$PREFIX/lib
export TMPDIR=$PREFIX/tmp
export LANG=en_US.UTF-8
mkdir -p $PREFIX/tmp $HOME/supervisor/log
termux-wake-lock 2>/dev/null
# supervisord.conf reads SUPERVISOR_USER/PASSWORD by env interpolation, which errors when
# unset: load .env (as svc does), then default both to empty (= no auth).
set -a; [ -f "$HOME/news-bot/.env" ] && . "$HOME/news-bot/.env"; set +a
export SUPERVISOR_USER="${SUPERVISOR_USER:-}" SUPERVISOR_PASSWORD="${SUPERVISOR_PASSWORD:-}"
# start the whole stack via supervisord (idempotent). Match the cmdline: the process
# name is the python interpreter, so `pgrep -x supervisord` never matches.
if ! pgrep -f "bin/supervisord " >/dev/null 2>&1; then
  supervisord -c $HOME/supervisor/supervisord.conf
fi
echo "start-stack $(date)" >> $HOME/supervisor/start-stack.log
