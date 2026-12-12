#!/system/bin/sh
# Run AS ROOT on the phone (D347): install the repo's root-owned artifacts.
# apply-update.sh only reports drift; this is the deliberate, manual step.
REPO=${REPO:-/data/data/com.termux/files/home/news-bot}
ADB=${ADB:-/data/adb}
install_one() { # src dst
  [ -f "$1" ] || { echo "skip (missing): $1"; return 0; }
  # Refuse to install an unreconciled placeholder over a working live script
  # (structural guard, not a doc warning): the committed boot script ships as a
  # TEMPLATE until replaced with the phone's real one, and clobbering the live
  # /data/adb copy with it would break boot persistence.
  if grep -q "TEMPLATE — RECONCILE" "$1" 2>/dev/null; then
    echo "skip (unreconciled template — replace with the live file first): $1"
    return 0
  fi
  mkdir -p "$(dirname "$2")" && cp "$1" "$2" && chmod 755 "$2" && chown 0:0 "$2" 2>/dev/null
  echo "installed $2"
}
install_one "$REPO/phone/charge-watch.sh" "$ADB/charge-watch.sh"
install_one "$REPO/phone/service.d/start-telegram-stack.sh" "$ADB/service.d/start-telegram-stack.sh"
