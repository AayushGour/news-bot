# Infinix Hot 8 X650C (MT6762 / reports as MT6765, hwcode 0x766): stock firmware, flashing steps from a Mac, Mac-capable MTK tools

Context observed locally (not web-sourced): an earlier session's scratchpad `usbwatch.log` shows the phone enumerating as `idVendor 3725 (0x0E8D, MediaTek) / idProduct 3 (0x0003) "Generic CDC"`. 0x0003 is the BootROM (BROM) USB PID, so the BROM is reachable. The earlier `mtk-read.log` never got past "Waiting for PreLoader VCOM" / "Target config is still unset", which means the handshake failed on macOS. That is why there is a separate `linux_vm_passthrough.md` note.

## 1. Where to get X650C stock firmware, which build, and is a DA/auth file needed?

### Takeaway
Infinix/Carlcare do not publish full scatter firmware to the public. Every source is a third-party mirror. The exact build `X650C-H626DEJ-P-210525V327` is listed only on paid/credit "GSM tech" file sites (Jutech, romdevelopers). Free sources (Hovatek index, firmwarefile.com, zmtfirmwarefiles) carry older X650C builds. Be aware that the board ID suffix differs between H626DE and H626DEJ, so it is safest to match `H626DEJ`. For MT6765/6762, a BROM-exploit tool (mtkclient / bypass_utility) normally removes the need for an OEM auth file. No legitimate public source of an Infinix-signed auth file was found.

### Cited Findings
- Exact build `X650C-H626DEJ-P-210525V327 Factory Signed Firmware.zip` is listed on Jutech Firmware, a paid/featured GSM file site: [Jutech](https://jutech-firmware.com/index.php?a=downloads&b=file&id=5621)
- The same build is also listed as `X650C-H626DEJ-P-210525V327.zip` on romdevelopers.com (same CMS style, paid/featured): [romdevelopers](https://romdevelopers.com/index.php?a=downloads&b=file&id=130600)
- A close earlier build, `Tcard_X650C-H626DEJ-P-210301V323.zip` (2.00 GB, dated 09-03-2021), is on HalabTech Support. Note the "Tcard" prefix: this is an SD-card/OTA-style package, **not** an SP-Flash scatter package: [HalabTech](https://support.halabtech.com/index.php?a=downloads&b=folder&id=61598)
- Other H626DEJ builds: `X650C-H626DEJ-P-201015V307` on GB Firmware ([gbfirmware](https://gbfirmware.com/index.php?a=downloads&b=file&id=3040)) and `X650C-H626DEJ-P-201113V308` on ZMT Firmware Files ([zmtfirmwarefiles](https://www.zmtfirmwarefiles.com/files/infinix-hot-8-x650c-h626dej-p-201113v308-zmtfirmwarefilescom/786))
- The Hovatek Infinix firmware index lists X650C builds `X650C-H626DE-P-190807V174` (mega.nz) and `X650C-H626DE-P-191005V224` (androidfilehost). Links go through Hovatek's redirect script. The page warns to flash only firmware for your exact model, and notes that some packages are SP Flash scatter, some Miracle Box, some OTA update.zip: [Hovatek thread-533](https://www.hovatek.com/forum/thread-533.html)
- Hovatek also lists X650B (`X650B-H6110JKO-...`) and X650D (`X650D-H6113KL...`). These are different Hot 8 variants and must not be used on X650C: [Hovatek thread-533](https://www.hovatek.com/forum/thread-533.html)
- firmwarefile.com has an "Infinix Hot 8 X650C" stock firmware page, but the page could not be fetched (connection reset), so the build/filename is unverified: [firmwarefile](https://firmwarefile.com/infinix-hot-8-x650c)
- A YouTube video titled "Infinix Hot 8 X650C Full Flash Stock Firmware Install Orange State & Red State Dead Software Repair" exists, which indicates scatter firmware for X650C circulates in the repair scene: [YouTube result listing](https://www.youtube.com/watch?v=BjLRTAF6sn8)
- An SP Flash guide says that if a firmware package ships an `auth_sv5.auth` file it can be loaded into SP Flash Tool's "Authentication File" field. Otherwise, run an MTK Auth Bypass utility or mtkclient first: [flashguidehub SP Flash Tool](https://flashguidehub.com/sp-flash-tool/)
- Hovatek says the MTK Bypass method lets SP Flash Tool use its default DA, so no custom DA is needed: [Hovatek thread-37957](https://www.hovatek.com/forum/thread-37957.html)
- Wikipedia: mtkclient works for older MTK devices, sometimes after the MTK bypass utility. On modern MTK SoCs this is "unfeasible" because they require an OEM-signed DA that is not public: [Wikipedia: Bootloader unlocking](https://en.wikipedia.org/wiki/Bootloader_unlocking)

### Inferences
- The board ID differs between H626DE (2019 Hovatek builds) and H626DEJ (the user's build). The "J" probably marks a hardware/region revision. Prefer an H626DEJ package (V307/V308/V323/V327). Use H626DE only as a last resort, and even then never flash its preloader or nvram-related partitions across board IDs.
- A full scatter package for this device should contain `MT6765_Android_scatter.txt`, `preloader_<project>.bin` (likely `preloader_h626*.bin`), `lk.img`, `boot.img`, `recovery.img`, `dtbo.img`, `tee.img`, `md1img.img`, `spmfw.img`, `scp.img`, `sspm.img`, `logo.bin`, `vbmeta.img`, `system.img`, `vendor.img`, `cache.img`, `userdata.img`, and possibly `MT6765_Android_scatter.txt`-referenced DA/auth files. This is based on the usual MT6765 Android 9 layout; I did not verify it against the actual X650C package (gap). Open the scatter file and confirm each `file_name:` / `partition_name:` pair before flashing.
- Trust ranking (lowest risk first):
  1. Hovatek-indexed links: a known community with a long history, although the files sit on mega/AFH.
  2. firmwarefile.com: a long-running mirror (usually Google Drive), page unverified.
  3. Paid GSM file CMS sites (Jutech, romdevelopers, GB Firmware, HalabTech, ZMT): commercial resellers with uploader-unknown provenance.

  **Flag:** no source is official. Verify the zip's internal build strings match `X650C-H626DEJ`, and scan the bundled Windows tools/EXEs before trusting them; ideally don't run them at all. Treat sites like "bypassfrpfiles.com" and "MTK Auth Bypass Tool V200" downloads as untrustworthy (unknown closed-source Windows EXEs).

### Gaps
- Could not confirm a free download of exactly V327. The firmwarefile.com page was unreachable, so its build number is unknown.
- Could not confirm whether the X650C stock package ships an `auth_sv5.auth`, or whether X650C has SLA/DAA enabled at all. Some Infinix 2019 MT6762 units ship with secure boot (SBC) and DAA on; no X650C-specific target_config log was found.
- No official Infinix/Carlcare public firmware portal for X650C was found.

## 2. How to flash full scatter firmware with mtkclient, protect IMEI partitions, and rewrite preloader to boot1/boot2

### Takeaway
mtkclient has no scatter parser. `mtk wl <dir>` writes every file in a directory to the GPT partition whose name equals the file's basename without extension. So you build a folder of correctly renamed images and exclude nvram/nvdata/nvcfg/protect1/protect2/persist/proinfo/seccfg. The preloader goes to the eMMC boot area with `mtk w preloader <file> --parttype boot1` (and boot2). bkerler warns the file must carry the correct EMMC_BOOT header. Always back up first with `rl`/`r`.

### Cited Findings
- Documented commands from README-USAGE: `python mtk.py wl out` (write all files in directory "out" to the flash partitions), `python mtk.py rl out` (dump all partitions), `python mtk.py printgpt`, `python mtk.py da seccfg unlock|lock`, `python mtk.py r preloader preloader.bin --parttype boot1` / `--parttype boot2`, `python mtk.py --preloader [preloader]`, `python mtk.py --loader [MTK_AllInOne.bin or DA_BR.bin or DALoader] [--stock]`: [mtkclient README-USAGE](https://github.com/bkerler/mtkclient/blob/main/README-USAGE.md)
- README-USAGE has no "flash from scatter" command and no nvram-backup recipe: [mtkclient README-USAGE](https://github.com/bkerler/mtkclient/blob/main/README-USAGE.md)
- Source check of mtkclient `da_wl` (local clone, commit f591dcf, Nov 2026): for parttype "user", each file's `os.path.splitext(os.path.basename(f))[0]` is looked up with `detect_partition()`. A file named `gpt` is written at sector 0. Unknown names are skipped with "Couldn't detect partition". There is no sparse-image handling in the write path (the only "sparse" strings are DA error codes): [mtkclient source](https://github.com/bkerler/mtkclient/blob/main/mtkclient/Library/DA/mtk_da_handler.py)
- The preloader write command `mtk.py w preloader preloader.bin --parttype boot1`, with bkerler's caveat: "make sure it has the right header (EMMC_BOOT / UFS_BOOT) before flashing, otherwise the device is bricked if brom is disabled": [mtkclient issue #1491 (search snippet quoting #1210)](https://github.com/bkerler/mtkclient/issues/1491)
- An XDA user reported bricking with `mtk w preloader preloader.bin --parttype boot1` ("You need an offset") and restored with `python mtk.py w preloader org_boot1.bin --parttype boot1 --noreconnect`: [XDA thread (search snippet; page 403 to fetcher)](https://xdaforums.com/t/help-to-flash-preloader-bin-via-mtk-client-command-line.4529845/)
- mtkclient's partition parser recognises a boot-area image by a leading `EMMC_BOOT` (or `UFS_BOOT`) magic: [mtkclient partition.py](https://github.com/bkerler/mtkclient/blob/main/mtkclient/Library/partition.py)
- The mtkclient `da imei` code reads IMEI from `nvdata`: [DeepWiki mtkclient](https://deepwiki.com/search/332eea21-a45e-4be6-b600-6b960359696b)
- flashguidehub frames "Download Only" mode in SP Flash Tool as the way to protect IMEI/NVRAM, versus Format All + Download, which wipes them: [flashguidehub SP Flash Tool](https://flashguidehub.com/sp-flash-tool/)

### Inferences (recommended procedure; not tested on X650C)
1. **Back up first, before writing anything:**
   ```
   mtk printgpt
   mtk r preloader boot1.bin --parttype boot1
   mtk r preloader boot2.bin --parttype boot2
   mtk r nvram,nvdata,nvcfg,protect1,protect2,proinfo,persist,seccfg,lk,boot nvram.bin,nvdata.bin,nvcfg.bin,protect1.bin,protect2.bin,proinfo.bin,persist.bin,seccfg.bin,lk.bin,boot.bin
   ```
   Or simply `mtk rl backup_dir --skip userdata` if the eMMC is readable. Adjust the names to what `printgpt` shows.
2. **Build a `flash/` folder from the scatter.** For each scatter entry with `is_download: true`, copy the image renamed to the exact GPT partition name. Typical MT6765 Android 9 duplicates: `lk.img` goes to both `lk.img` and `lk2.img`; `tee.img` to `tee1.img`/`tee2.img`; `scp.img` to `scp1.img`/`scp2.img`; `sspm.img` to `sspm_1.img`/`sspm_2.img`; `md1img.img`; `spmfw.img`; `boot.img`; `dtbo.img`; `recovery.img`; `logo.bin` becomes `logo.bin`; `vbmeta.img`; `system.img`; `vendor.img`. Verify the names against `printgpt`.
3. **Do NOT put these in the folder:** `preloader*`, `nvram`, `nvdata`, `nvcfg`, `protect1/2`, `proinfo`, `persist`, `seccfg`, `frp`, `metadata`, `userdata` (optional), `gpt`/`PGPT` (only rewrite if the GPT itself is corrupt). This mirrors SP Flash "Download Only", which leaves IMEI/calibration intact.
4. **Unsparse first.** If `system.img`, `vendor.img`, `userdata.img` or `cache.img` are Android sparse images (magic `3AFF26ED` at offset 0), convert them with `simg2img in.img out.img`. mtkclient writes raw bytes and has no sparse handling, so writing a sparse image produces a corrupt filesystem.
5. **Write:** `mtk wl flash/`, then `mtk reset`.
6. **Preloader, only if preloader is actually the problem.** The scatter `preloader_*.bin` normally lacks the 0x800-byte EMMC_BOOT header that a boot1 dump has.
   - Safest: restore your own `boot1.bin` dump (`mtk w preloader boot1.bin --parttype boot1`), or a known-good boot1 dump from an identical H626DEJ unit.
   - If using the scatter preloader file, first compare it to a boot1 dump: the scatter file starts with `MMM\x01`, the dump with `EMMC_BOOT`. Then either prepend the header taken from a real dump, or write the raw file at the offset where `MMM` starts in the dump.
   - Write boot1 and boot2 identically.
   - Because MT6765 boots from mask-ROM BROM (USB PID 0x0003 is already reachable here), a bad preloader on this chip is recoverable via BROM. The "bricked if brom is disabled" warning applies to devices with BROM disabled by efuse, which is not the case for a device that currently enumerates in BROM.
7. **`mtk da seccfg unlock`** is a bootloader-unlock operation. It is not needed to unbrick, and it triggers orange-state/dm-verity warnings and a data wipe on next boot. Skip it unless the goal is root.

### Gaps
- No X650C-specific mtkclient flashing success report was found.
- The exact X650C GPT partition names were not verified, nor whether this package's system/vendor images are sparse.
- The exact byte offset for writing a headerless scatter preloader into boot1 is not documented in an accessible source. The XDA thread with details returned 403.

## 3. Mac-native or cross-platform MTK tools besides mtkclient

### Takeaway
On an Apple Silicon Mac, **mtkclient is the only maintained tool with documented macOS install steps** (CLI + `mtk_gui` via PySide6). SP Flash Tool has Windows and Linux builds only. MTK-bypass/bypass_utility documents only Windows and Linux. Penumbra (Rust) documents Windows and Linux only. No credible WebUSB MTK flasher was found. The practical fallback is a Linux VM/PC with USB passthrough, or a Windows PC.

### Cited Findings
- mtkclient macOS install: `brew install macfuse openssl`, clone the repo, create a venv, then `pip3 install --pre --no-binary capstone capstone`, `pip3 install PySide6 libusb`, `pip3 install -r requirements.txt`. Apple Silicon notes: use Homebrew Python 3.10+ (arm64, not Rosetta), build capstone from source, libusb from brew is keg-only so you may need `DYLD_LIBRARY_PATH`, and macFUSE needs a kext approval (Reduced Security in Recovery if blocked): [mtkclient README-INSTALL](https://github.com/bkerler/mtkclient/blob/main/README-INSTALL.md)
- mtkclient ships `mtk_gui.py` (GUI by Geert-Jan Kreileman). On Linux a patched kernel is only needed for "old kamakiri": [mtkclient README](https://github.com/bkerler/mtkclient)
- mtkclient's README says the BROM is patched only on V6 chips (MT6781, MT6789, MT6855, MT6886, MT6895, MT6983, MT8985). MT6765 is not in that list: [mtkclient README](https://github.com/bkerler/mtkclient)
- mtkclient's chip config for hwcode `0x766`: name "MT6765/MT8768t", "Helio P35/G35", `damode=DAmodes.XFLASH` (V5), `dacode=0x6765`, `loader="mt6765_payload.bin"`, `brom_register_access=(0xc1d4, 0xc28c)` (the kamakiri primitive), `var1=0x25  # confirmed`: [mtkclient brom_config.py](https://github.com/bkerler/mtkclient/blob/main/mtkclient/config/brom_config.py)
- mtkclient bundles generic `MTK_DA_V5.bin` and `MTK_DA_V6.bin` loaders (GitHub API listing of `mtkclient/Loader`): [mtkclient Loader dir](https://github.com/bkerler/mtkclient/tree/main/mtkclient/Loader)
- An MT6765 device (hw version 0x0) worked with mtkclient (`da seccfg unlock`) per a Hovatek log ("CPU: MT6765/MT8768t(Helio P35/G35) Preloader - HW version: 0x0"): [Hovatek thread-49652](https://www.hovatek.com/forum/thread-49652-page-2.html)
- MTK-bypass/bypass_utility: "Small utility to disable bootrom protection (sla and daa)". Windows (UsbDk, bundled libusb dll) and Linux (root; kamakiri needs a FireISO/patched kernel) only, with no macOS. Afterwards you run SP Flash Tool (Linux: UART connection mode). MIT licence, 669 stars, 70 open issues: [bypass_utility](https://github.com/MTK-bypass/bypass_utility)
- Hovatek's MTK Bypass + SP Flash steps are Windows-oriented (libusb-win32/UsbDk filter, cdc-acm.inf, COM port, SP Flash set to UART 921600): [Hovatek thread-37957](https://www.hovatek.com/forum/thread-37957.html)
- An Infinix Note 30i (Android 14) user reported bypass_utility "crash brom attempt" then error 7024. Newer Infinix units are resistant, unlike the 2019 MT6762 units: [4PDA](https://4pda.to/forum/index.php?showtopic=1125823)
- SP Flash Tool is described as Windows and Linux only: [4PDA SP Flash Tool topic](https://4pda.to/forum/index.php?showtopic=469340)
- Penumbra (shomykohai/penumbra): Rust crate plus CLI/TUI, V5 (XFlash) and V6 (XML) support, scatter-file flashing, `linecode` (Kamakiri2) exploit, amonet on the roadmap. The requirements list only Windows (MTK VCOM drivers) and Linux (libudev, dialout group), not macOS. No GUI or web version: [penumbra GitHub](https://github.com/shomykohai/penumbra). About 500 stars, AGPL-3.0, last push 2026-10-25: [github.day](https://github.day/resources/penumbra-shomykohai)
- An older 4PDA "MTKClient 2.0.1" topic exists (Russian community support): [4PDA mtkclient](https://4pda.to/forum/index.php?showtopic=1077289&st=100)

### Inferences
- Penumbra is Rust with libusb/nusb-style USB access, so it may compile on macOS, but this is undocumented and untested here. Treat it as experimental. Its scatter-flashing support is attractive because mtkclient lacks it.
- bypass_utility is pure Python + pyusb and might run on macOS with brew libusb. However, it is only useful as a prelude to SP Flash Tool, which has no macOS build, so on a Mac it adds nothing over mtkclient (which has kamakiri built in).
- The local logs show BROM enumerating (0e8d:0003) but mtkclient handshakes failing on macOS. This matches widely reported macOS USB-stack timing problems with MTK BROM. The most reliable path on an Apple Silicon Mac is likely one of:
  - (a) a Linux ARM64 VM (UTM/Parallels) with USB passthrough running mtkclient or Penumbra. The BROM USB re-enumerates quickly, so the VM must auto-capture VID 0x0E8D.
  - (b) borrowing any x86 Windows/Linux PC (SP Flash Tool + bypass_utility or mtkclient).
- I found no reputable WebUSB MTK flasher. Commercial "MTK Auth Bypass Tool"/"MTK Client Tool V5.2" EXEs promoted on YouTube and download blogs are closed-source repackagings of unclear origin. Flag them as untrustworthy.

### Gaps
- No source confirms Penumbra or bypass_utility working on macOS.
- No confirmed WebUSB/browser-based MTK BROM tool was found; the absence is noted, not proven.

## 4. X650C specifics: brick/unbrick guides, BROM patch status (kamakiri), success reports

### Takeaway
X650C is MT6762 (Helio P22), which reports to BROM as hwcode 0x766 / MT6765, a chip mtkclient supports with the kamakiri (`brom_register_access`) exploit. No source says the MT6765 BROM is patched (only V6 chips are listed as patched). X650C-specific unbrick threads exist (an XDA root/TWRP/unbricking thread, GSM-Forum, Android StackExchange) but could not be fetched (403/blocked), so no X650C-specific kamakiri success log was confirmed.

### Cited Findings
- XDA thread "INFINIX Hot 8 (X650C) ROOT, TWRP, UN-BRICKING & Custom-ROM" (thread 3986799, at least 5 pages). Users discuss unlocking the bootloader and flashing a patched boot.img: [XDA](https://xdaforums.com/t/infinix-hot-8-x650c-root-twrp-un-bricking-custom-rom.3986799/page-5) (search snippet only; 403 to fetcher)
- XDA "HOW TO UNBRICK INFINIX MTK DEVICES????" references the X650C thread: [XDA](https://xdaforums.com/t/how-to-unbrick-infinix-mtk-devices.4623373/) (403 to fetcher)
- Android StackExchange Q 234387: an X650C with no OS, no recovery, and no adb/fastboot: [Android SE](https://android.stackexchange.com/questions/234387/infinix-hot-8-bricked-no-os-no-recovery) (answers not retrievable)
- GSM-Forum: an X650C stuck on logo. The backup read succeeded but writing firmware/format "always gives errors": [GSM-Forum](https://forum.gsmhosting.com/vbb/f296/infinix-hot8-x650c-hung-logo-need-help-2964027/)
- mtkclient's 0x766 config is marked with confirmed fields and uses the kamakiri register-access primitive. Patched BROMs are listed only for V6 chips: [brom_config.py](https://github.com/bkerler/mtkclient/blob/main/mtkclient/config/brom_config.py); [mtkclient README](https://github.com/bkerler/mtkclient)
- MT6765 units (e.g. UMIDIGI A11) detected and dumped by mtkclient ("CPU: MT6765(Helio P35/G35)"): [Hovatek thread-43855](https://www.hovatek.com/forum/thread-43855.html)
- A UMT user reported "Disable Auth" working on a device where the mtkclient handshake failed, i.e. handshake failures can be host/USB-side rather than BROM-patched: [archived mtkclient issue #52](https://web.archive.org/web/20240130100627/https://github.com/bkerler/mtkclient/issues/52)

### Inferences
- An X650C from 2019 running Android 9 (P), with a 2021 build, is very unlikely to have a kamakiri-patched BROM. BROM is mask ROM, and the patched-BROM list covers only 2022+ V6 chips. The hw/sw version (0xca00/0x0) is the standard MT6765 silicon. The current handshake failure is more plausibly macOS USB timing than a patched BROM. Confirming this needs a run from Linux (VM passthrough or bare metal).
- The GSM-Forum "write errors" case suggests that if writes fail after a successful read, the eMMC itself may be failing. Check `mtk printgpt` and the eMMC info in the mtkclient log before blaming firmware.

### Gaps
- No primary source records the exact X650C hw/sw version, target_config (SBC/SLA/DAA bits), or a successful kamakiri/mtkclient unbrick on X650C. The XDA and StackExchange pages that might contain these were blocked.
- No Hovatek X650C-specific unbrick thread was located (only the generic firmware index).
