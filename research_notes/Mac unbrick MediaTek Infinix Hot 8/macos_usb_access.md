# macOS USB access problems with mtkclient (pyusb/libusb) on Apple Silicon

Scope: Mac (M4, macOS 27), phone in MediaTek BROM mode (USB 0e8d:0003, shown as "Generic CDC"). Errors: (1) without sudo, `[Errno 13] Access denied (insufficient permissions)` then `USBError(5, 'Input/Output Error')`; (2) with sudo, "Handshake failed, retrying" over and over. Researched 2026-12-10 against mtkclient main at commit f591dcf (2026-11-25).

## Q1. Is Errno 13 caused by Apple's CDC driver claiming the interface, and what are the workarounds?

### Takeaway
Very likely yes. The device shows up as a CDC/ACM serial device, so Apple's CDC-ACM kext binds it. On macOS, libusb can only take a device away from a kernel driver by "capturing" the whole device, and that needs root (a command-line Python tool cannot hold the alternative entitlement). Codeless kexts no longer work on current macOS. In practice that leaves two options: run as root, or skip libusb and talk to `/dev/cu.usbmodem*` through pyserial (mtkclient's `--serialport`, see Q2).

### Cited Findings
- libusb FAQ (macOS): if a kernel driver is installed for the device "it is more troublesome", and "the underlying macOS capture APIs only work on the whole device and not on individual interfaces." With no kernel driver, root is not needed — [libusb FAQ](https://github.com/libusb/libusb/wiki/FAQ)
- libusb FAQ: "Since version 1.0.25 libusb supports detaching kernel drivers with authorization (PR #911)". It also says "`com.apple.vm.device-access` entitlement is not the right entitlement", you have to "get the entitlement from Apple Developer support", and "command line apps cannot use provisioning profiles and therefore cannot hold this entitlement so you have to run as root." — [libusb FAQ](https://github.com/libusb/libusb/wiki/FAQ)
- libusb FAQ: older macOS releases allowed a codeless kext. That "has become impossible with newer version of macOS." Suggested workaround: a small root helper that detaches and reattaches the driver — [libusb FAQ](https://github.com/libusb/libusb/wiki/FAQ)
- libusb PR #911 (merged 2021-05-16): `libusb_detach_kernel_driver()` on macOS calls `USBDeviceReEnumerate` with the capture mask. That needs root, or the entitlement plus user approval via `IOServiceAuthorize`. It captures the whole device, forcing every interface off its driver, and re-enumerating loses the capture authorisation — [libusb PR #911](https://github.com/libusb/libusb/pull/911)
- mtkclient's `usblib.py` calls `is_kernel_driver_active(0)` / `detach_kernel_driver(0)` and does the same for the data interface. It wraps both in try/except and only logs "No kernel driver supported: …" at debug level, then ignores a failed `claim_interface` on interface 0. So when detach fails without root, the tool keeps going and the error appears later as Errno 13 on the transfer — source: `mtkclient/Library/Connection/usblib.py` lines ~410-430 in [bkerler/mtkclient](https://github.com/bkerler/mtkclient)
- Before the handshake, the USB path sends CDC class control requests (`set_line_coding(921600…)`, `setcontrollinestate(rts=True)`) through `ctrl_transfer`. These are the "control transfers" that hit the kernel-owned interface — `mtkclient/Library/Port.py` `run_handshake()` and `usblib.py` `set_line_coding`/`setcontrollinestate`, [bkerler/mtkclient](https://github.com/bkerler/mtkclient)
- mtkclient commit 4b580a8 (2026-09-14) added an Errno 13 fallback: libusb0, then bundled libusb1 with UsbDk. It was written for and verified on **Windows** ("On Windows, 'Access denied' (errno 13) means the port is bound to a…"), so it does not help on macOS — [commit 4b580a8](https://github.com/bkerler/mtkclient/commit/4b580a86e8a9b5fa39eccc74b317943c19066563)

### Inferences
- Errno 13 without sudo fits this explanation: AppleUSBCDC/ACM owns the device, detach fails silently, and the CDC control transfer or bulk I/O is refused. The follow-up `USBError(5, Input/Output Error)` is probably the next transfer failing against the same unclaimed interface. I did not see either exact error text in any macOS-specific report, so this is inferred from the code and the libusb docs.
- With sudo, the capture/re-enumerate is allowed. That re-enumeration takes time, though, and it can reset the BROM session. This may partly explain why the handshake still fails with sudo (see Q3).
- The `com.apple.vm.device-access` route is not realistic for a pip-installed Python script. Use sudo or serial mode.

### Gaps
- I found no Apple documentation, and no first-hand macOS 27 report, confirming the CDC driver's bundle name for 0e8d:0003 (AppleUSBCDC vs AppleUSBACMData vs the newer DriverKit `com.apple.driver.usb.cdc.acm`). Running `ioreg -p IOUSB -l -w0` or `system_profiler SPUSBDataType` on the Mac would show which driver is attached.

## Q2. Does mtkclient have a serial-port mode on macOS that avoids libusb, and does it work for 0e8d:0003?

### Takeaway
Yes. `--serialport` (with no value it means `DETECT`) switches mtkclient from libusb to pyserial. Detection matches ports by VID/PID against a list that includes 0e8d:0003 (BROM), so `/dev/cu.usbmodem*` should be found on macOS. A November 2026 report shows serial mode working end to end on Apple Silicon, where the libusb handshake "never succeeds". That report needed a small patch that drains stray input bytes before the handshake, and that patch is not yet merged. The output-flush fixes it also needed are merged on main but not in the v2.1.4.1 release, so install from git main.

### Cited Findings
- CLI: `--serialport` takes `nargs='?', const='DETECT', default=None`. `Port.__init__` builds `SerialClass` (pyserial) instead of `UsbClass` when a port name is set, and `Preloader.init()` then calls `serial_handshake()` — `mtk.py` line 58 and `mtkclient/Library/Port.py` lines 24-32 in [bkerler/mtkclient](https://github.com/bkerler/mtkclient); also [DeepWiki answer](https://deepwiki.com/search/54a2326d-c054-4568-ac1a-9aaa077a1a7f)
- Serial auto-detect (`seriallib.detectdevices`) accepts any `ttyUSB`/`ttyACM` name **or** any port whose `port.vid/port.pid` matches the portconfig. The default `usb_ids.py` has `0x0E8D: {0x0003: -1, # MTK Brom, 0x2000 …}`, so a macOS `/dev/cu.usbmodemXXXX` with VID/PID 0e8d:0003 is detected by VID/PID. You can also pass the path yourself: `--serialport /dev/cu.usbmodemXXXX` — `mtkclient/Library/Connection/seriallib.py` ~L100-110 and `mtkclient/config/usb_ids.py`, [bkerler/mtkclient](https://github.com/bkerler/mtkclient)
- Issue #458 (open, 2026-11-15), "Serial mode (--serialport): preloader 'READY' bytes not drained…" on macOS Apple Silicon with Python 3.14, pyserial 3.5 and an MT6580 at 0e8d:2000. Log line: `DeviceClass - Detected 0xe8d:0x2000 device at: /dev/cu.usbmodem100`. The reporter says: "Through libusb the handshake never succeeds on this Mac (like #333), so the serial port is the only way." — [Issue #458](https://github.com/bkerler/mtkclient/issues/458)
- #458 cause: the preloader sends "READY" when the port opens, and `run_serial_handshake()` does not drain those bytes first, so the stream shifts and you get "Sync error". The fix is to drain `in_waiting` before the handshake and after each mismatch (the diff to `Port.py` adds `_drain_serial_input()`). With that fix, "reading two 16 MiB partitions worked three times in a row … all through `--serialport` on macOS." — [Issue #458](https://github.com/bkerler/mtkclient/issues/458)
- #458 also notes that `SerialClass.write()` calling `flushOutput()` drops unsent bytes on macOS ("Error on sending brom stage 2"). This is "Already fixed on main by #367 … v2.1.4.1 is still the latest one." Main history has PR #365 `fix/macos-serial-flush` and PR #367 "Tolerate transient empty serial reads" (merged 2026-10-12) — [Issue #458](https://github.com/bkerler/mtkclient/issues/458), [PR #367](https://github.com/bkerler/mtkclient/pull/367)
- #458 side note: if the port disappears during `run_serial_handshake()`, the loop spins without sleeping, and with `--debugmode` "the log grew by hundreds of MB in a minute." — [Issue #458](https://github.com/bkerler/mtkclient/issues/458)

### Inferences
- For BROM 0e8d:0003 the "READY" problem may not apply, because that string comes from the **preloader**. BROM answers the `A0 0A 50 05` sync directly, so serial mode may work for BROM without the #458 patch. Applying the drain patch is harmless and protects against stale bytes anyway.
- Serial mode leaves the Apple CDC driver attached and uses it as intended, so Errno 13 should not occur and sudo should not be needed. Read/write permission on `/dev/cu.*` is normally granted to the logged-in user on macOS.
- Suggested command: `python mtk.py --serialport /dev/cu.usbmodemXXXX <cmd>`, or `--serialport` alone. Use a git checkout of main (after #365/#367) rather than PyPI v2.1.4.1.

### Gaps
- I found no report of serial mode tested specifically with **BROM 0e8d:0003** on macOS. The confirmed reports are preloader 0e8d:2000 (MT6580).
- I did not verify whether pyserial on macOS 27 sets the `vid/pid` fields for `cu.usbmodem` ports (#458 suggests it does, since its log shows `Detected 0xe8d:0x2000 … /dev/cu.usbmodem100`).

## Q3. What do README-INSTALL.md (macOS / Apple Silicon) and the GitHub issues say about "Access denied" / "Handshake failed"?

### Takeaway
README-INSTALL covers macOS dependencies (Homebrew Python ≥3.10, `brew install libusb`, `DYLD_LIBRARY_PATH`, capstone built from source, macFUSE approval). It says nothing about USB access, sudo or serial mode. The macOS handshake issues (#333, and #458 for libusb) were never solved on the libusb path. #333 was closed as stale with no fix, and #458's workaround is serial mode.

### Cited Findings
- Apple Silicon section: "Install Homebrew Python (3.10 or newer) instead of relying on the system Python", e.g. `python3.10 -m venv mtk_venv`. Capstone: "There are no prebuilt arm64 wheels for the pinned capstone version, so the `--no-binary` flag is required": `pip3 install --pre --no-binary capstone capstone` — [README-INSTALL.md](https://github.com/bkerler/mtkclient/blob/main/README-INSTALL.md)
- libusb: `brew install libusb`, "It is keg-only, so make sure the loader can find it if libusb-dependent wheels fail to detect it": `export DYLD_LIBRARY_PATH="$(brew --prefix libusb)/lib:$DYLD_LIBRARY_PATH"` — [README-INSTALL.md](https://github.com/bkerler/mtkclient/blob/main/README-INSTALL.md)
- The generic macOS section still says "Create python 3.9 venv", which conflicts with the Apple Silicon section (≥3.10). Issue #255 reports that installing on Python 3.9 fails because of `HeapParams | None` syntax, so use ≥3.10 — [README-INSTALL.md](https://github.com/bkerler/mtkclient/blob/main/README-INSTALL.md), [Issue #255](https://github.com/bkerler/mtkclient/issues/255)
- On Apple Silicon, macFUSE's kernel extension needs approval in System Settings, or reduced security set in Recovery. This is only needed for FUSE mounting — [README-INSTALL.md](https://github.com/bkerler/mtkclient/blob/main/README-INSTALL.md); issue #384 "Missing libfuse prevents non-FUSE commands from starting on macOS" (closed) — [Issue #384](https://github.com/bkerler/mtkclient/issues/384)
- Issue #351 (open): "You also have to `brew install libusb` or no backend will be available" — [Issue #351](https://github.com/bkerler/mtkclient/issues/351). Issue #390: capstone build failing with missing `libcapstone.6.dylib` (closed) — [Issue #390](https://github.com/bkerler/mtkclient/issues/390)
- Issue #333 (closed 2026-11-03 as stale, no fix). Setup: macOS on Apple Silicon **M4**, mtkclient 2.1.4, Python 3.14 and 3.11, Homebrew libusb 1.0.30, macFUSE, MT6572 preloader 0e8d:2000. Result: "Preloader - [LIB]: Status: Handshake failed, retrying... / Port - Handshake failed after retries", repeated "across dozens of clean connect cycles". Removing the priming `\xa0` byte did not help. The only comment is another user with the same symptom — [Issue #333](https://github.com/bkerler/mtkclient/issues/333)
- What the handshake message means: `Preloader.init()` prints "Handshake failed, retrying" whenever the selected handshake returns false. It retries up to 1000 times with `maxtries=100` each. USB `run_handshake()` uses `retries=5`, 500 ms per-byte timeouts, and a 10 ms backoff, and fails on a write error, a read exception, or a wrong or missing inverted echo byte. "Sync error" is a separate, later failure (`GET_HW_CODE` echo) — [DeepWiki answer](https://deepwiki.com/search/54a2326d-c054-4568-ac1a-9aaa077a1a7f); `Port.py` `run_handshake()` in [bkerler/mtkclient](https://github.com/bkerler/mtkclient)
- A Hovatek forum thread reports mtkclient payload failures with "Access denied (insufficient permission) payload did not reply" (platform unclear, appears to be Windows) — [Hovatek forum](https://www.hovatek.com/forum/thread-45206.html)

### Inferences
- Your sudo + "Handshake failed, retrying" loop matches the known-unsolved Apple Silicon libusb handshake failure in #333/#458. The fix that has evidence behind it is serial mode, not further libusb tuning.
- Brew libusb and `DYLD_LIBRARY_PATH` only affect whether pyusb finds a backend ("No backend available"). They do not fix Errno 13 or the handshake loop.

### Gaps
- I found no mtkclient issue that quotes Errno 13 on macOS specifically, and no maintainer statement on macOS libusb support.
- The root cause of the libusb-path handshake failure on macOS has not been identified upstream.

## Q4. Does the device need a full power-cycle between attempts?

### Takeaway
Yes. Once a sync attempt has failed or half-completed, the phone stays in a half-initialised command state until power is removed. Before each attempt, power the phone fully off (hold power ~10 s, or disconnect and let it shut down), start mtkclient **first**, then connect the cable while holding the BROM key(s).

### Cited Findings
- mtkclient's own hint text: "Power off the phone before connecting. For brom mode, press and hold vol up, vol dwn, or all hw buttons and connect usb. For preloader mode, don't press any hw button and connect usb. If it is already connected and on, hold power for 10 seconds to reset." — quoted in [Issue #333](https://github.com/bkerler/mtkclient/issues/333) debug output
- #458: after a failed sync "the device stays in preloader command mode (it echoes every byte back) until it is powered off". Their test protocol was "device powered on once per attempt" — [Issue #458](https://github.com/bkerler/mtkclient/issues/458)
- Timing: the serial handshake reads use a 20 ms timeout with the comment "bootloader is only active for 0.3 sec". #333 notes a ~5-second preloader window, so "`mtk` is started first and the board connected after." — `Port.py` `run_serial_handshake()` in [bkerler/mtkclient](https://github.com/bkerler/mtkclient); [Issue #333](https://github.com/bkerler/mtkclient/issues/333)
- After a DA failure mtkclient itself prints "Please disconnect, start mtkclient and reconnect." — [Issue #458](https://github.com/bkerler/mtkclient/issues/458)

### Inferences
- Under sudo, libusb's capture/re-enumerate (PR #911) re-enumerates the device mid-session. That may itself leave BROM half-synced, so each sudo attempt should also start from a powered-off phone.
- Unplug/replug between attempts. Some phones (with a non-removable battery) need a long power-button hold, or the battery drained or disconnected, to fully reset BROM. This general practice is not specifically sourced here.

### Gaps
- I found no source that gives exact BROM timeout behaviour for the Infinix Hot 8 (MT6762-class). Whether BROM 0e8d:0003 waits indefinitely or times out back to boot is not documented in the sources above.
