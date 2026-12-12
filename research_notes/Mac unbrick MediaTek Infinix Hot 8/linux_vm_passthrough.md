# Linux VM / Linux environment on Apple Silicon for MediaTek BROM tools (mtkclient, SP Flash Tool) with USB passthrough

Research date: 2026-12-10. Search note: the local SearXNG backend returned mostly low-relevance results; findings rely mainly on primary docs (UTM, OrbStack, Docker, Asahi, mtkclient repo/issues via `gh`). Several vendor KB pages (Parallels, VMware) could not be retrieved, so claims about them are flagged as gaps.

## Which Apple Silicon virtualization options support USB passthrough (and which are free)?

### Takeaway
UTM (free) with the QEMU backend is the documented free route for USB passthrough to an ARM64 Linux guest. UTM's Apple Virtualization backend now supports USB too, but only on macOS 27+. OrbStack has had USB passthrough since 2.2.0. Docker Desktop offers only USB/IP, which is awkward. Parallels and VMware Fusion are commonly said to have better USB passthrough, but I could not get a primary source for this. Lima/Colima: I found no evidence of native USB passthrough.

### Cited Findings
- **UTM:** USB sharing works with the QEMU backend, and with the Apple Virtualization backend on macOS 27+ only. It is not available in UTM SE. — [UTM docs: USB sharing](https://docs.getutm.app/guest-support/sharing/usb/)
- **UTM QEMU capture flow:** enable "USB sharing" in VM settings. Then plug in the device and accept the prompt to attach it, or use the USB toolbar button. A newly plugged device triggers a prompt; it does not connect automatically. — [UTM docs](https://docs.getutm.app/guest-support/sharing/usb/)
- **UTM Apple backend (macOS 27+):** assign the device to UTM via the "Virtual Machine Accessories" menu bar item. It auto-connects if only one VM is running or that VM's window is frontmost. Some devices are not supported by Apple Virtualization, and UTM shows an error for them. — [UTM docs](https://docs.getutm.app/guest-support/sharing/usb/)
- **UTM QEMU limitation, critical for BROM:** "Software resets only". The device is configured on the host before the reset reaches the VM, so "many devices may not work properly". A proper hardware reset isn't possible because of how macOS handles USB capture. — [UTM docs](https://docs.getutm.app/guest-support/sharing/usb/)
- **OrbStack:** passes USB devices to Linux machines and containers. Serial/UART adapters and FIDO keys are "forwarded" (shared with macOS). Any other device gets "dedicated passthrough" (exclusive to Linux). Commands: `orb usb list`, `orb usb info <id>`, `orb usb attach <id>`, `orb usb detach <id>`, `orb serial list`. Attached devices are visible to all non-isolated machines and containers. Tested devices include a Google Pixel 6 (adb/fastboot) and MediaTek MT7921U Wi-Fi. — [OrbStack docs: USB devices](https://docs.orbstack.dev/features/usb)
- **OrbStack version:** 2.2.0 introduced USB and hardware passthrough. — [orbstack.org (third-party mirror/info site, not the official orbstack.dev)](https://orbstack.org/); also stated on the official homepage: "with USB passthrough" — [orbstack.dev](https://orbstack.dev/)
- **Docker Desktop:** offers only USB/IP. You must run a USB/IP server on the host (the guide uses the Rust `jiegec/usbip`), start a privileged container with host PID access, then attach. The initial container must stay running. Docker "can't guarantee" every device will work. — [Docker Docs: USB/IP support](https://docs.docker.com/desktop/features/usbip/)
- **Parallels:** a third-party vendor (Holley EFI drivers) recommends Parallels over VMware Fusion and UTM for "the most reliable USB passthrough" on M-series Macs. This was for a Windows 11 ARM guest. — [iCANDrivers](https://www.icandrivers.com/devices/mac)
- **VMware Fusion:** an old 2021 Apple StackExchange answer says USB passthrough was missing in the early Fusion tech preview on M1. This is outdated, and I found no current primary source. — [Apple StackExchange (2021, OUTDATED)](https://apple.stackexchange.com/questions/420494/is-there-a-way-to-run-a-macos-guest-virtual-machine-on-an-m1-apple-silicon-hos)

### Inferences
- **Free options:** UTM (QEMU backend; Apple backend on macOS 27+). OrbStack is free for personal use according to its general licensing, but I did not verify this; see Gaps. Docker Desktop USB/IP is technically free for personal use but impractical for a re-enumerating phone. VMware Fusion became free for personal use in 2024 (from my prior knowledge, not re-verified here).
- OrbStack's "forwarded" mode for serial devices could matter. In BROM mode, a MediaTek phone enumerates as a CDC-ACM serial device (0e8d:0003), and in preloader mode (0e8d:2000) likewise. If OrbStack auto-forwards it as a serial port, re-enumeration might be handled transparently. This is speculative and untested; mtkclient uses libusb directly, not just the tty, so a forwarded tty alone may not be sufficient.

### Gaps
- I could not retrieve primary Parallels KB text on USB on Apple Silicon or its per-device auto-connect rules. Parallels has a "USB & Bluetooth" setting with per-device "connect to this VM" memory; this is from memory and unverified.
- I could not retrieve a VMware Fusion 13.x doc on USB for Apple Silicon Linux guests, or on its "autoconnect" rules (`usb.autoConnect.deviceN = "vid:0x0e8d pid:0x0003"` in the .vmx is a known Fusion/Workstation mechanism; from memory, unverified for Apple Silicon).
- Lima/Colima: I found no doc showing USB passthrough. Lima's `vz` and `qemu` VM types, and Colima, have no documented USB passthrough option. This absence is not confirmed by an explicit "not supported" statement.
- OrbStack pricing/licensing page not fetched.

## Handling the re-enumerating device (0e8d:0003 -> 0e8d:2000 / 0e8d:2001); VM timing/handshake problems

### Takeaway
Re-enumeration is the main risk. UTM QEMU explicitly warns that device resets aren't properly passed through and that new devices need a manual prompt click, so a BROM device that drops and reappears with a new PID will likely be lost mid-handshake. I found no published mtkclient success report from any VM on Apple Silicon.

### Cited Findings
- UTM QEMU: newly plugged devices prompt rather than auto-connect, and resets are software-only. This "may" break devices that reset. — [UTM docs](https://docs.getutm.app/guest-support/sharing/usb/)
- UTM Apple backend: auto-connects a device assigned to UTM when a single VM is running or its window is frontmost. This is the closest thing to auto-capture in UTM, but it needs macOS 27+. — [UTM docs](https://docs.getutm.app/guest-support/sharing/usb/)
- OrbStack docs list attach/detach by ID. They describe auto-forwarding only for serial/UART and FIDO devices, with no VID:PID auto-attach rules and nothing about reset/re-enumeration behavior. — [OrbStack docs](https://docs.orbstack.dev/features/usb)
- The mtkclient Linux setup requires its udev rules (`Setup/Linux/*.rules` into `/etc/udev/rules.d/`), the `dialout` and `plugdev` groups, and a reboot. It also mentions `blacklist qcaux` for devices exposing a 0xFF vendor interface. — [mtkclient README-INSTALL.md](https://raw.githubusercontent.com/bkerler/mtkclient/main/README-INSTALL.md)
- Searching mtkclient GitHub issues (via `gh search issues`) for "UTM", "Parallels", "VirtualBox", "VMware" and "virtual machine" found no issue about running in a VM. Hits were unrelated chipset issues (e.g. #398, #88, #409). — [mtkclient issues](https://github.com/bkerler/mtkclient/issues)

### Inferences
- **Practical workaround pattern:** start mtkclient in the guest first, so it polls for the device. Then plug the phone in with the BROM key combo, and click "connect to VM" in UTM immediately. If the PID changes (BROM -> DA 0e8d:2001), expect to click again. mtkclient's BROM exploit and DA upload handshake are timing-sensitive, so a manual click on re-enumeration will likely cause failures. Not every flow re-enumerates, though: kamakiri/payload in BROM often stays on 0e8d:0003. That makes it worth trying.
- Parallels/VMware-style "always connect this VID:PID to this VM" rules would be the right tool for re-enumeration, but they are unverified on Apple Silicon (see Gaps above).
- Running mtkclient natively on macOS (the repo documents an Apple Silicon install) avoids passthrough entirely. It is probably a better first attempt than any VM.

### Gaps
- No primary reports (GitHub, XDA, Hovatek, Reddit) of mtkclient BROM or DA operations succeeding or failing in UTM, Parallels, Fusion or OrbStack on M-series Macs. Reddit results were not readable through search.
- I did not confirm whether UTM QEMU keeps a captured device attached across a PID change (0003 -> 2001).

## Does mtkclient run on ARM64 Linux? SP Flash Tool on an arm64 guest?

### Takeaway
Yes. The mtkclient CLI is pure Python plus libusb and works on aarch64 Linux. There is a confirmed BROM-mode report on Debian 13 ARM64; the GUI crashed there, but the CLI worked. SP Flash Tool for Linux is x86_64-only. In an arm64 guest, run it with Rosetta for Linux (UTM Apple Virtualization backend) or box64/FEX (untested), or use full x86_64 emulation in UTM QEMU (slow, but USB works).

### Cited Findings
- mtkclient issue #71 (closed, 2026-03): on Debian 13 trixie ARM64 (aarch64), Python 3.13, an MT6582 in BROM mode was detected and its ME_ID read. The GUI crashed with a QThread error, but "CLI version works perfectly: `python3 mtk.py printgpt`, `python3 mtk.py rl backup`". The maintainer pushed a threading fix. The report does not say whether the host was a VM or native ARM hardware. — [mtkclient issue #71](https://github.com/bkerler/mtkclient/issues/71)
- mtkclient Linux install steps (Ubuntu/Debian): install `git build-essential curl libssl-dev python3-pip` and build libs, clone `--recursive`, copy udev rules, add the user to `dialout` and `plugdev`, then `pip3 install -r requirements.txt` (or `uv sync --frozen`) or a plain venv with `pip install .`. Also `libxcb-cursor0` for the GUI and `libfuse-dev`. On macOS Apple Silicon, capstone is built from source (`pip3 install --pre --no-binary capstone capstone`) because the pinned version has no arm64 wheels. The same may apply on aarch64 Linux. — [README-INSTALL.md](https://raw.githubusercontent.com/bkerler/mtkclient/main/README-INSTALL.md)
- A patched kernel is only needed for the old kamakiri method (mt6260 or older), not for normal read/write flash. — [mtkclient README](https://github.com/bkerler/mtkclient); [README-INSTALL.md](https://raw.githubusercontent.com/bkerler/mtkclient/main/README-INSTALL.md)
- SP Flash Tool for Linux is distributed as "Linux - 64 Bit", i.e. x86_64. — [spflashtool.com](https://spflashtool.com/)
- With UTM and Rosetta for Linux (Apple Virtualization backend), x86_64 binaries run inside an ARM64 Linux guest at near-native speed after a one-time setup. — [David Keane blog: Rosetta for Linux in UTM on M3](https://davidtkeane.github.io/posts/rosetta-for-linux-utm-macbook-m3/)

### Inferences
- For the Infinix Hot 8 (MT6762/Helio P22, from my prior knowledge), mtkclient should handle BROM bypass and flashing natively. SP Flash Tool is likely unnecessary if mtkclient works.
- **SP Flash Tool in an arm64 guest:** Rosetta needs the Apple Virtualization backend, and USB on that backend needs macOS 27+. On macOS 27+, the combination UTM Apple backend + Rosetta + USB is the only path that runs x86_64 SPFT at near-native speed with USB, which makes it the most promising. You would need amd64 multiarch Qt4/libusb libraries for SPFT. Otherwise, UTM QEMU x86_64 full emulation gives USB plus native x86 SPFT but is slow, and SPFT's DA handshake timing may suffer.
- box64/FEX for SPFT: no reports found (untested).

### Gaps
- No report of SP Flash Tool Linux running under box64, FEX or Rosetta, or in emulated x86_64 UTM, with a real MTK device.
- I did not verify whether recent Infinix Hot 8 firmware has SLA/DAA enabled, which would block plain SPFT without mtkclient's bypass. This belongs to other researchers' scope.

## Booting real Linux (Asahi) as an alternative

### Takeaway
Asahi Linux (Fedora Asahi Remix) runs natively on all M1 and M2 Macs, with initial support for M3/M3 Pro/M3 Max. USB2/USB3 on the Thunderbolt ports has been supported upstream since kernel 7.0. On M1/M2, Asahi is the most reliable way to get real Linux USB for mtkclient: no passthrough, and re-enumeration is handled by the native kernel. M4/M5 are not listed as supported.

### Cited Findings
- "All M1 and M2 series MacBook, Mac Mini, Mac Pro, Mac Studio, and iMac devices are supported"; "Initial support is also available for M3, M3 Pro and M3 Max systems." M4/M5 are not mentioned as supported. — [Fedora Asahi Remix](https://asahilinux.org/fedora/)
- M1 feature table: "USB2 (TB ports)" 7.0, "USB3 (TB ports)" 7.0 (the upstream kernel version), Thunderbolt base "linux-asahi", Thunderbolt PCIe/DP adaptors WIP, and DP Alt Mode WIP. USB-A ports on Mac mini (5.16) and Mac Studio (6.2) are supported. — [Asahi M1 feature support](https://asahilinux.org/docs/platform/feature-support/m1/)
- The Asahi docs index lists device pages for M1 through M6. Listing a device there does not mean it is supported. — [Asahi feature support overview](https://asahilinux.org/docs/platform/feature-support/overview/)

### Inferences
- Installing Asahi dual-boots alongside macOS (installer: `curl https://alx.sh | sh`, from my prior knowledge) and needs about 50+ GB of free space. It is reversible but heavier than a VM. Because it runs the native Linux USB stack, the 0003 -> 2000/2001 re-enumeration behaves as on any PC.
- Fedora Asahi is aarch64, so the mtkclient CLI works (see the issue #71 evidence). SPFT would still need FEX; Fedora Asahi ships FEX for x86 emulation, from my prior knowledge.

### Gaps
- I did not fetch the M2 and M3 feature pages to confirm USB status there. I assumed parity with M1 from the "supported" statement.
- I did not identify the user's exact Mac model. If it's M4 or later, Asahi is not currently an option.
