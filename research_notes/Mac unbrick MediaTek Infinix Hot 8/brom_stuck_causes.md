# Why an MT6762 phone (Infinix Hot 8 X650C) stays in BROM (0e8d:0003) after failed mtkclient attempts, and how to recover it without flashing

Scope note: MT6762 boards usually pair with an MT6357 PMIC. I did not confirm that the X650C uses the MT6357, so the PMIC facts below are taken from the MT6357 datasheet and are **assumed** to apply. mtkclient code facts come from the bkerler/mtkclient HEAD commit f591dcf (2026-11-25), cloned and grepped locally.

## Q1. MTK boot flow: when does BROM hand off to the preloader, and what keeps it in BROM?

### Takeaway
BROM is mask ROM. On power-on it either enters USB download mode (a download key or strap is held, a USBDL flag is set, or the host handshakes) or it loads the signed preloader from eMMC BOOT0. The SoC keeps two preloader copies there and falls back to the second if the first fails. If neither loads, the device stays at the BROM USB port (0003). A device that never shows 0e8d:2000 (preloader) and keeps re-enumerating as 0003 is the textbook symptom of "preloader not executing": the preloader is missing or bad, eMMC is not responding, a download key is held, or the device is wedged before the hand-off.

### Cited Findings
- "The MediaTek SoC stores two copies of the preloader in BOOT0. If the first image is corrupt (i.e. doesn't pass the signature verification check), then the BootROM will load the second image." — [Fox-IT, "There's a hole in your SoC: Glitching the MediaTek BootROM" (search snippet; the full page returned 404 when fetched)](https://www.fox-it.com/be-en/research-blog/there-s-a-hole-in-your-soc-glitching-the-mediatek-bootrom/)
- BROM mode is entered "by powering off device, press and hold either vol up + power or vol down + power and connect the phone". Preloader mode means "no hw buttons pressed, just connect". — [mtkclient README](https://github.com/bkerler/mtkclient)
- MediaTek's own docs say the download key is Volume Up, which is "sometimes called KPCOL0". — [MediaTek RITY SDK flashing docs](https://mediatek.gitlab.io/aiot/rity/meta-rity/getting-started/flashing.html)
- mtkclient's USBDL register comments describe a BROM-checked register: `USBDL_BIT_EN = 1 # download bit enabled`, a 14-bit timeout field where "0x3FFF: no timeout", and `USBDL_MAGIC = 0x444C0000 # Brom will check this magic number`. — mtkclient `mtkclient/Library/mtk_preloader.py` lines 18–22 ([repo](https://github.com/bkerler/mtkclient))
- A comparable field case (Umidigi S5 Pro): black screen, no key response, Windows showed "MediaTek USB Port (COM3)" that "keeps disconnecting and reconnecting", and no preloader port. Hovatek staff suggested disconnecting the battery, charging about 2 h ("The power state needs to be stabilized first"), and flashing only the preloader. No confirmed fix was posted. — [Hovatek thread 38070](https://www.hovatek.com/forum/thread-38070.html)
- Another case: after a "format all" without a bootloader, the device was "always detected in BootROM", with a black screen and no button combination working. — [Hovatek thread 46256](https://www.hovatek.com/forum/thread-46256.html)
- A Tecno Spark 5 Air report: device "stuck in BROM mode (idVendor=0e8d, idProduct=0003)" with a black screen, while partitions read and write fine via mtkclient. The cause there was a preloader crashing at DRAM init. — [Hovatek thread 49660 (search snippet; the fetch failed)](https://www.hovatek.com/forum/thread-49660.html)
- PMIC booting watchdog: "After all default on powers are turned on and RESETB is released, WDTRSTB_IN or PWRHOLD should be set high in a pre-determined time period or PMIC will shut down all powers and re-power on again if the PWRKEY or CHRIN power-on condition still exists." — [MT6357 PMIC datasheet §3.2.13.3 (archive.org text)](https://archive.org/stream/mediatek_202304/MT6357_PMIC_Data_Sheet_V1.0_djvu.txt)
- A valid charger plug-in powers the handset on ("The charger plug-in will also turn on the handset if the charger is valid ... and VSYS > UVLO"). PMIC power-on sources are PWRKEY, charger insertion, RTC alarm, and SPAR. — [MT6357 datasheet §3.2.1](https://archive.org/stream/mediatek_202304/MT6357_PMIC_Data_Sheet_V1.0_djvu.txt)

### Inferences
- The observed loop (0003 appears, drops, then reappears, never 2000) fits this chain: plugging in USB powers the PMIC on through CHRIN, BROM runs but control never reaches a working preloader, and the PMIC booting watchdog then power-cycles the system because the charger condition still holds. This is **speculative**. I did not find a source saying which stage (BROM or preloader) asserts PWRHOLD/WDTRSTB on MT6762. If it is the preloader, as is usual for MTK designs, then "never reaches preloader" plus "charger attached" would produce exactly this periodic re-enumeration.
- Candidate persistent causes, most to least likely given that no writes were made:
  1. **Wedged SoC that has never been fully powered off.** The sealed battery keeps the SoC/PMIC alive, and the PMIC long-press reset may not be enabled at BROM stage (see Q3).
  2. **Battery deeply discharged.** BROM mode does no software charging, and the phone may have sat in BROM drawing current for hours. See Q4.
  3. **Volume-down/up (KPCOL0) key stuck or shorted.** BROM sees a held download key on every boot.
  4. **eMMC not responding / preloader unreadable.** This is a coincidental hardware fault. Reads cannot corrupt BOOT0.
  5. **Preloader actually corrupt.** Unlikely, because nothing was written.

### Gaps
- No primary MediaTek document found for the exact MT6762 BROM decision order or its default USB handshake window. Fox-IT is the only technical source found, and only as a snippet.
- Not confirmed whether the MT6762 BROM or the preloader asserts PWRHOLD, so the "booting watchdog causes the re-enumeration loop" explanation is unverified.
- Not confirmed which PMIC the X650C uses.

## Q2. Can a partial kamakiri run or a failed handshake leave persistent state (efuse, RPMB, boot-partition write-protect, a "boot to BROM" flag)? Are there documented bricks from read-only attempts?

### Takeaway
In mtkclient's code, the pre-DA path (handshake, watchdog disable, kamakiri payload send) touches only volatile SoC registers and SRAM. It never touches efuses, RPMB, or eMMC. The one "reboot into BROM" flag mtkclient can set (`reset_to_brom`, the USBDL register in BOOT_MISC) is reached only on paths this user never reached. Nothing found shows such a flag surviving a full power-off. I found **no documented case** of a phone hard-bricked purely by a failed mtkclient handshake or read. However, mtkclient **does disable the SoC watchdog** right after a successful handshake. That plausibly lets a crashed BROM stay hung indefinitely while the sealed battery keeps it powered.

### Cited Findings
- `Port.run_handshake()` sends `a0 0a 50 05` and expects bitwise-inverted echoes. After the retries it logs "Handshake failed". This means only that the USB sync did not complete. It does not cause a device-side mode change. — [DeepWiki answer on mtkclient](https://deepwiki.com/search/ca449218-620a-4131-b481-142ee063aa47); confirmed in `mtkclient/Library/Port.py` lines 147–187
- `Preloader.init()` writes the watchdog-disable register (`setreg_disablewatchdogtimer`, doc comment "Reg 0x10007000[1]={ Value 0x22000000 }") unless `skipwdt` is set or the chip is 64-bit. — `mtkclient/Library/mtk_preloader.py` line 532 ([repo](https://github.com/bkerler/mtkclient)); [DeepWiki](https://deepwiki.com/search/ca449218-620a-4131-b481-142ee063aa47)
- The "Kamakiri Run" message is printed in `Kamakiri.runpayload()` just before `da_payload()` uploads the payload to `brom_payload_addr` (SRAM) and waits for a 4-byte ACK. The Kamakiri exploit also writes `payloadaddr` to `watchdog + 0x50` and then triggers a USB control transfer. — `mtkclient/Library/Exploit/kamakiri.py` lines 159–171; [DeepWiki](https://deepwiki.com/search/ca449218-620a-4131-b481-142ee063aa47)
- "The shown pre-DA initialization and Kamakiri/Kamakiri2 exploit methods do not access eFuses or RPMB. The wiki's eFuse/RPMB references concern later DA custom-extension functionality." — [DeepWiki](https://deepwiki.com/search/ca449218-620a-4131-b481-142ee063aa47)
- `reset_to_brom()` sets BOOT_MISC0 as "watchdog resettable" and writes a USBDL flag (enable bit + timeout + magic `0x444C0000`, default timeout = max = "no timeout"). Its comment reads "if anything is wrong and caused wdt reset, enter bootrom download mode". It is called only from (a) `crash` mode 3 and (b) the DA handler when the device is in **preloader** mode with SBC and the bypass failed (`if not mtk.config.is_brom: reset_to_brom()`). — `mtk_preloader.py` lines 457–482, `exploit_handler.py` line 158, `DA/mtk_da_handler.py` line 162
- MT6762 BROM `misc_lock` for this chip family is `0x1001a100`. These are SoC MMIO registers, not fuses. — `mtkclient/config/brom_config.py`
- The kamakiri exploit primitive is a memory upload plus a USB control-transfer handler that "blindly index[es] a function pointer table". It overwrites RAM variables `sla_passed`, `skip_auth_1`, `skip_auth_2`. — [Tinyhack, "Dissecting a MediaTek BootROM exploit"](https://tinyhack.com/2021/01/31/dissecting-a-mediatek-bootrom-exploit/)
- The README says the patched-kernel kamakiri path is "only needed when using old kamakiri"; kamakiri as an option is "only needed for mt6260 or older". — [mtkclient README / README-INSTALL](https://github.com/bkerler/mtkclient)

### Inferences
- First (non-sudo) run: "Kamakiri Run" was printed, so the handshake, hw-code read, and WDT-disable write had already succeeded. The payload upload or control transfer then died with Errno 13 / USB I/O error, probably because macOS denied the userspace driver access mid-transfer (unconfirmed). The SoC was left in BROM with **the watchdog disabled** and possibly a half-uploaded payload or an exploit-corrupted function pointer, so BROM's USB command loop may have crashed or wedged. This would explain why the later sudo runs got **"Handshake failed"** repeatedly: the USB device still enumerates as 0003, but nothing answers the sync bytes. This is a reasoned inference, not documented.
- None of this state is persistent across a **true** power loss. The WDT disable, SRAM payload, and USBDL/BOOT_MISC registers live in powered SoC/RTC domains. The catch is that a sealed battery means the device may never have had a true power loss. The MT6357 says its RTC domain can stay alive "without a battery for several hours" and that VRTC28 survives UVLO until DDLO ([datasheet](https://archive.org/stream/mediatek_202304/MT6357_PMIC_Data_Sheet_V1.0_djvu.txt)). So **if** any AO/RTC-domain flag were set, it could persist until the battery fully drains. Speculative: `reset_to_brom` was not called on this user's path.
- efuse/RPMB/eMMC write-protect changes are not plausible from this sequence: no DA was loaded and no flash access occurred.

### Gaps
- No mtkclient GitHub issue found describing "black screen / stuck in BROM after only a failed handshake". `gh search issues` on the repo returned almost nothing, and the GitHub issue search seems limited for this repo.
- Not verified whether BOOT_MISC0/USBDL on MT6762 is in an always-on domain that survives PMIC power-cycles (as opposed to only WDT resets).

## Q3. Hard reset for sealed-battery MTK phones (long-press Power, battery disconnect, full drain, PMIC behaviour)

### Takeaway
The MT6357 has a hardware long-press reset of **8, 11, 14 or 5 s** (register-selectable), but it has an enable bit that is normally programmed by preloader or kernel software. If the SoC died before the preloader ran, a 30 s Power hold may do nothing, which matches what the user saw. The reliable non-flashing resets, in escalating order: unplug USB and hold Power 60–120 s (also try Power+VolUp+VolDown); let the battery drain completely (days) until the PMIC hits UVLO/DDLO; or open the back and disconnect the battery connector for a few minutes.

### Cited Findings
- MT6357 `RG_PWRKEY_RST_TD`: "Long pressed time to issue reset — 2'b00: 8 sec, 2'b01: 11 sec, 2'b10: 14 sec, 2'b11: 5 sec". Power-off-status bit `STS_PKEYLP`: "Power off for power key(s) long press". `JUST_PWRKEY_RST`: "Long pressed reset indicator". — [MT6357 datasheet](https://archive.org/stream/mediatek_202304/MT6357_PMIC_Data_Sheet_V1.0_djvu.txt)
- Linux's `mtk-pmic-keys` driver programs long-press reset in software (`mtk_pmic_keys_lp_reset_setup`, modes `LP_DISABLE`, one-key, `LP_TWOKEY` with `rst_en_mask`). The enable is configured by software, not fixed in hardware. — [Linux mtk-pmic-keys.c](https://codebrowser.dev/linux/linux/drivers/input/keyboard/mtk-pmic-keys.c.html)
- UVLO: "when the battery voltage is getting lower, it will enter the UVLO state and PMIC will be turned off by itself, except for VRTC28 and VXO22 LDO". Default UVLO low threshold is 2.6 V (`RG_UVLO_VTHL` 00010). DDLO: below DDLO_VTHL, "VRTC28 and VXO22 LDO will be shut down". The RTC "LP state" note says VBAT < 2.5 V (DDLO). — [MT6357 datasheet](https://archive.org/stream/mediatek_202304/MT6357_PMIC_Data_Sheet_V1.0_djvu.txt)
- Community advice: "If it is already connected and on, hold power for 10 seconds to reset." — [XDA, "How to enter into BROM mode?"](https://xdaforums.com/t/how-to-enter-into-brom-mode.4462757/)
- Hovatek's standard advice for a BROM-only dead phone is to disconnect the battery and to charge about 2 h before retrying ("The power state needs to be stabilized first"). — [Hovatek thread 38070](https://www.hovatek.com/forum/thread-38070.html)

### Inferences
- Holding Power **while USB is connected** can be undone at once: the charger-insertion condition re-powers the PMIC (datasheet power-on source #2), and BROM re-enumerates as 0003. Always do the long-press with the cable **unplugged**.
- Because the default long-press enable state at BROM stage is unknown, a full drain is the "guaranteed" software-free reset. With a 5000 mAh battery and a mostly idle SoC this can take days. A disconnected battery connector (Infinix back covers are typically clipped or glued plastic) is the fast and definitive path.
- After any true power-off, boot **without** USB attached and **without** keys pressed (Power only), so BROM's download path isn't triggered by the cable.

### Gaps
- Not found: the reset default of the MT6357 long-press-enable bit, or whether BROM enables it on MT6762.
- No source found for X650C-specific teardown or battery-connector access.

## Q4. Does the charging LED mean the preloader/LK is running?

### Takeaway
No. On the MT6357 the charge LED is a hardware "pre-charge indicator" that lights whenever a valid charger is present, with no software involved. It says nothing about preloader/LK. Hardware pre-charge only trickle-charges a deeply discharged battery. Normal CC charging is normally handed over to software (preloader/kernel charger driver), so "charging for a long time" in BROM may not have charged the battery much.

### Cited Findings
- "MT6357 supports an independent indicator LED driver (pre-charge indicator). Once the charger is plugged in, the indicator will be always on to indicate the system is being charged. After the software works with the existing charger, it will have the same function as other LED drivers do." — [MT6357 datasheet §3.2.5](https://archive.org/stream/mediatek_202304/MT6357_PMIC_Data_Sheet_V1.0_djvu.txt)
- "The battery charger supports pre-charge mode (VBAT < 3.0V, PMIC power-off state), CC mode ... (3.0V < VBAT < 4.2V) and CV mode". In pre-charge below 2.2 V the trickle current is "about 550ms pulse 70mA". — [MT6357 datasheet §3.2.x charger](https://archive.org/stream/mediatek_202304/MT6357_PMIC_Data_Sheet_V1.0_djvu.txt)
- The datasheet's pin table lists `PCHR_LED — Pre-Charge Indicator`. — [MT6357 datasheet](https://archive.org/stream/mediatek_202304/MT6357_PMIC_Data_Sheet_V1.0_djvu.txt)

### Inferences
- A lit LED with a black screen and only 0003 enumeration means the PMIC sees the charger and the SoC is in BROM. The preloader is not running: if it were, 0e8d:2000 would appear at least briefly, and stock preloader/LK would normally take over the LED or show a charging animation.
- While the SoC sits in BROM, the battery may be **losing** charge on net, or charging only at pre-charge or hardware-default current. Charge from a wall charger with the phone truly off (after a reset) rather than from the Mac while it loops in BROM.

### Gaps
- Not confirmed whether the X650C uses the PMIC's internal charger or an external charger IC, which would change the LED and charge-current behaviour.

## Practical non-flashing recovery sequence (synthesis; steps are inferences from the findings above, ordered least to most invasive)
1. Unplug USB. Hold **Power alone for 60–120 s**, then **Power+VolUp+VolDown for 60 s**. Release, wait 10 s, then press Power alone for 3–5 s (no cable).
2. Press and release each volume key 10–20 times to free a possibly stuck key. Check whether the button feels depressed or the frame is bent near the keys.
3. If still dead: leave it **unplugged** until fully drained (days). Then charge from a **wall charger** for 1–2 h, unplug, and press Power alone.
4. Fastest definitive reset: open the back cover and disconnect the battery connector for about 5 min, reconnect, then press Power (no USB).
5. Only if it still enumerates 0003 with no keys pressed after a true power-off: the fault is persistent (stuck key, eMMC, or preloader). Diagnose read-only, preferably from a Linux PC, with mtkclient `printgpt` / reading `boot1` to check that the preloader header is intact, before even considering flashing.
