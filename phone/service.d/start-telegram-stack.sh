#!/system/bin/sh
# Magisk LATE-START service script — boot persistence for the pipeline stack.
#
# ⚠️ TEMPLATE — RECONCILE BEFORE RELYING ON ROOT-SYNC.
# The live script lives at /data/adb/service.d/start-telegram-stack.sh (root-
# owned). This committed copy exists so apply-update.sh's drift detection and
# sync-root-artifacts.sh have a source to compare/install. Until it is verified
# byte-for-byte against the live script, treat root-artifact "drift" for this
# file as advisory, and DO NOT run sync-root-artifacts.sh to overwrite a working
# live script with this template. See docs/deploy/phone-host-setup.md §boot.
#
# Why Magisk late-start and not Termux:Boot: on this Transsion ROM Termux:Boot
# never fired on a real cold reboot; the Magisk late_start service does.
#
# Behaviour (per docs/deploy/phone-host-setup.md): wait for the system to settle,
# then drop to the Termux user and launch supervisord via start-stack.sh, which
# brings up the whole stack: group. The battery charge-cap watcher is launched
# the same way (own late-start script or appended here).

TERMUX_HOME=/data/data/com.termux/files/home
TERMUX_UID=$(stat -c %u "$TERMUX_HOME" 2>/dev/null || echo 10124)

# Let Android finish booting and mount /data before starting services.
sleep 40

# Launch the stack as the Termux user (not root): start-stack.sh runs supervisord.
if command -v su >/dev/null 2>&1; then
  su "$TERMUX_UID" -c "$TERMUX_HOME/bin/start-stack.sh" >>"$TERMUX_HOME/boot.log" 2>&1 &
fi

# Battery charge-cap watcher runs as root (writes the MTK charge node).
if [ -x /data/adb/charge-watch.sh ]; then
  /data/adb/charge-watch.sh >>/data/adb/charge-watch.log 2>&1 &
fi
