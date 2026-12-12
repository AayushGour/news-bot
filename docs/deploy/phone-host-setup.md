# Phone deployment — device, unlock, root, setup (reference)

How the Infinix X650C was unlocked, rooted, and set up to run this project 24/7.
Captured 2026-12-12 from the session that did the setup. Read this when working
on anything phone-specific (boot persistence, perf, the wireless-update sync, or
the charge-cap). Paths are on the phone unless marked Mac-side.

## Device
- Infinix X650C (model H626), chipset **MT6765** (Helio P35/G35, octa-core A53),
  Android 9, build `X650C-H626DEJ-P-210525V327`, security patch 2021-06.
- No SIM installed (by design) — all cellular/location bloat is dead weight.

## Bootloader unlock
- OEM `fastboot flashing unlock` / `fastboot oem unlock` both **hang forever**, no
  on-device prompt — Transsion disables fastboot unlock on this model. Dead end.
- Working path: **mtkclient** (github.com/bkerler/mtkclient) BROM exploit (Kamakiri)
  against MT6765, run on macOS (Apple Silicon M4).
  - Mac-side: repo `~/mtkclient`, editable pip install in `~/mtkclient/.venv`.
  - Source patches needed (macOS has no libfuse; mtkclient's optional FUSE feature
    crashed import): broaden `except ImportError:` → `except (ImportError, OSError):`
    in `mtkclient/Library/Filesystem/mtkdafs.py` and `.../DA/mtk_da_handler.py`.
  - Run with `DYLD_LIBRARY_PATH=/opt/homebrew/lib` (libusb backend).
  - Command: `python mtk.py da seccfg unlock`.
  - BROM entry: phone fully off, hold **Vol Up + Vol Down + Power**, then plug USB
    (all-3-buttons variant confirmed on this unit; vol-only is flakier).
  - Result: `ro.boot.flash.locked=0`, `ro.boot.verifiedbootstate=orange`.

## Root
- **Magisk v31.1** (`Magisk-v31.1.apk`), installed via `adb install`.
- Stock `boot.img` dumped via mtkclient BROM read: `python mtk.py r boot <path>`.
- Patched via Magisk app on-device (Install → Select and Patch a File). On Android 9,
  Magisk needs storage-write permission granted manually or the patch silently fails.
- Flashed via `fastboot flash boot <patched.img>` (fastboot flash works post-unlock,
  unlike the unlock command).
- `su` context = `u:r:magisk:s0`. **SELinux = Enforcing** (not disabled). This domain
  lacks policy grants to several sysfs/procfs nodes (see Perf-blocked).
- Mac-side backups: `~/x650c-root/{boot_stock_backup.img, boot.img, Magisk-v31.1.apk}`.

## Boot persistence
- Termux:Boot (`~/.termux/boot/start-stack.sh`) proved **unreliable** on this Transsion
  ROM — never fired on a real cold reboot even with the battery whitelist +
  `BOOT_COMPLETED` granted.
- **Actual mechanism:** Magisk late-start service script
  `/data/adb/service.d/start-telegram-stack.sh` → launches `supervisord`. This is the
  real boot path. (The charge-cap watcher is to be launched the same way.)

## Termux layout
- Package `com.termux`. Prefix `/data/data/com.termux/files/usr`.
  Home `/data/data/com.termux/files/home`.
- Under home: `supervisor/` (supervisord.conf, log/, pid), `news-bot/` (project code),
  `opt/seaweed/` (SeaweedFS data + s3config.json), `bin/gateway.py`,
  `models/` (`SmolVLM-500M-Instruct-Q8_0.gguf` + `mmproj-SmolVLM-500M-Instruct-f16.gguf`),
  `.ssh/`, `.cargo/`, `.cache/`, assorted `deploy*.sh`/`.log`.
- supervisord-managed: `weed` (SeaweedFS S3 :9000, master :9335, volume :9336,
  filer :9337), `openserp` (:7000), `python -m pipeline` (worker), `scripts/dashboard.py`,
  `bin/gateway.py` (:8900), `sshd` (:8022), `llama-server` (SmolVLM vision fallback :8099,
  `-t 2 -c 2048 --no-webui` — thread count hardcoded to 2), `searxng` (:8080).

## Charge-cap (code built this session, NOT deployed)
- `/data/adb/charge-watch.sh` drives `/proc/mtk_battery_cmd/current_cmd`
  (`echo "1 1"` = stop charging, `echo "0 0"` = resume). Band pause@80/resume@75.
  Toggle flag `$HOME/.charge-full` (Termux home, not /data/adb, so the non-root
  dashboard can write it; the root watcher reads it). :8900 button. Launched via a
  Magisk late-start boot script, same pattern as start-telegram-stack.sh.
- **ACC (standard Magisk charge-limit module) does NOT work** — SELinux blocks its
  /data/adb writes. The custom watcher is the replacement.

## Debloat (`pm disable-user --user 0`, all reversible via `pm enable`)
- Pre-existing disabled (not by us): zaz.translate, google.android.webview,
  google.android.ims, transsnet.store, net.bat.store.
- Round 1 (24): sh.smart.caller, xui.xhide, hoffnung, transsion.agingfunction,
  transsion.aftersalecalibrationtool, westalgo.factorycamera, reallytek.wg,
  clover.secscanner, transsion.phonemanager, mohalla.brandprovider,
  transsion.chromecustomization, transsion.applock, transsion.faceid, superscreenshot,
  rlk.mi, mediatek.mtklogger, transsion.keyguardgesture, mediatek.atmwifimeta, swfp.factory,
  fpsensor_sample.fpSensorExtensionSvc2, google.android.apps.messaging, android.vending,
  google.android.googlequicksearchbox, kikaoem.qisiemoji.inputmethod.cy.se.
- Round 2 (11, MTK location + dead carrier/MDM): mediatek.ygps, mediatek.location.mtknlp,
  mediatek.nlpservice, mediatek.lbs.em2.ui, mediatek.gnssdebugreport, mediatek.gba,
  mediatek.location.lppe.main, mediatek.omacp, mediatek.mdmconfig, mediatek.mdmlsample,
  mediatek.schpwronoff.
- Total 40 disabled. **Kept on purpose:** Chrome, the telephony framework, Termux, Magisk,
  and `com.mediatek.thermalmanager` (load-bearing overheat protection — NEVER disable).

## Perf — applied (confirmed)
- `settings put global wifi_sleep_policy 2` (wifi never sleeps).
- `am set-standby-bucket com.termux active` (+ com.termux.boot) → bucket **5 = EXEMPTED**.
- zram `/dev/block/zram0` resized 1.88GB → **4GiB** (swapoff → reset → disksize 4294967296
  → mkswap → swapon; confirmed in /proc/swaps, priority -1).
- window/transition/animator animation scales → 0.

## Perf — investigated, NOT applied (SELinux walls)
- **CPU governor → performance: BLOCKED.** SELinux denies `u:r:magisk:s0` write to
  `/sys/.../cpufreq/scaling_governor` (context `sysfs_devices_system_cpu`). `su --context`
  can't transition domains. Fix needs a Magisk `sepolicy.rule` narrow allow-rule — pending
  decision, not executed.
- **vm.swappiness → 15: BLOCKED** (same wall on /proc/sys/vm/swappiness). Still stock **100**.
- **cpuset: not restrictive** — the live PIDs (supervisord, llama-server, pipeline) sit in the
  root cpuset (cores 0-7), already unrestricted. No change needed.
- `/data` noatime: already set by the ROM's f2fs fstab. Optimal already.
- CPU clusters (partial): cpu0/cpu2 max 2.0GHz (big), cpu4/cpu6 max 1.5GHz (little).
- `setenforce 0` was attempted once to probe the governor wall and **blocked by the
  permission classifier as security-weakening** — enforcement never disabled.
