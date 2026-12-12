# Base Linux environment for a Python 3.13 server stack on a rooted Android 9 phone (arm64, Helio P22, 4GB RAM, kernel 4.9, no overlayfs, Magisk root) — research Dec 2026

Scope: compare base-layer options for hosting a long-running multi-service Python app (needs Python >=3.13; compiled deps lxml via trafilatura, aiosqlite, telethon, aiogram, httpx) and recommend one. Device constraints throughout: Android 9, arm64-v8a, kernel 4.9 (non-GKI), **overlayfs not compiled in**, no KVM, 4GB RAM, rooted with Magisk, SELinux was enforcing (can be set permissive now that rooted).

---

## Q1. Termux native (pkg): Python version late 2026, can it get 3.13, lxml/compiler, limitations

### Takeaway
Termux's native `python` package is a rolling release currently at **Python 3.14.10** (master recipe, read 2026-12-11) — so >=3.13 is not just available, it is the default and exceeded. Termux has clang/gcc for compiling C-extensions, but it is not a Linux distro: no systemd, non-standard FHS (`/data/data/com.termux/...`), and background longevity depends on wakelocks. For Android 9 specifically, the Android-12+ "phantom process killer" does not apply, which is favorable.

### Cited Findings
- Termux `python` package `build.sh` on master has `TERMUX_PKG_VERSION=("3.14.10" ...)`, `_MAJOR_VERSION=3.14`, source `Python-3.14.10.tar.xz`, `TERMUX_PKG_PROVIDES="python3"` (read 2026-12-11) — [termux-packages python/build.sh](https://github.com/termux/termux-packages/blob/master/packages/python/build.sh)
- The same recipe's postinst carries a leftover upgrade note "The system python package has been updated to 3.13" and references older `python3.11`/`python3.12` site-packages paths — i.e. Termux already moved through 3.13 to 3.14 — [termux-packages python/build.sh](https://github.com/termux/termux-packages/blob/master/packages/python/build.sh)
- No separate `python3.13` / `python3.12` pinned package exists in the `packages/python` directory (only `build.sh` + numbered patches); Termux ships a single current Python — [termux-packages tree packages/python](https://github.com/termux/termux-packages/tree/master/packages/python)
- Earlier secondary sources show the rolling history: a 2021 Termux discussion said "only available version right now is 3.10"; a tutorial (undated, "at the time of writing… 3.12") said `pkg install python3` gives 3.12 — [termux discussion #9498](https://github.com/termux/termux-packages/discussions/9498); [ivonblog Termux Python](https://ivonblog.com/en-us/posts/termux-python/) — **flag: both outdated vs the 3.14.10 master recipe above**
- Termux "Compile code with gcc and clang" and "Use the python console" are advertised capabilities — [Termux on F-Droid](https://f-droid.org/de/packages/com.termux/)
- A third-party project (adybag14-cyber/termux-python) exists to build arbitrary/older native CPython series for Termux when you need a specific version off the rolling default — [termux-python](https://github.com/adybag14-cyber/termux-python)

### Inferences
- The app's `>=3.13` requirement is satisfied natively by Termux with zero extra layers. Caveat: Termux is a **rolling release that tracks the newest CPython aggressively** (already at 3.14), so an `pkg upgrade` can move the interpreter out from under a venv and break ABI-specific wheels; pin the app to its own venv and avoid blind upgrades. If the stack ever needs to *stay* on exactly 3.13, Termux will fight you (no pinned 3.13 package) — that is where proot/chroot with Debian is easier.
- lxml/trafilatura: Termux provides `clang`, `libxml2`, `libxslt` as packages, so `pip install lxml`/`trafilatura` compiles from source against them; aiosqlite/telethon/aiogram/httpx are pure-Python or have Termux-friendly wheels. Compilation is slower but works. (lxml specifically compiling cleanly is widely reported but I did not capture a single authoritative citation this pass — see Gaps.)
- No systemd: long-running services use `termux-services` (runit) or a manual supervisor; auto-start on boot needs the `Termux:Boot` add-on. This is the main operational friction for a "24/7 multi-service" app vs a real distro with systemd.
- Android 9 is *better* than newer Android here: the phantom-process-killer that aggressively reaps Termux child processes was introduced in Android 12, so it is a non-issue on Android 9.

### Gaps
- Did not confirm whether a prebuilt `python-lxml` Termux package exists (vs source build) — could not cite this pass.
- Did not pull the live apt index version (the 3.14.10 figure is the master recipe; the published binary could lag by a point release).

---

## Q2. proot-distro (Debian/Ubuntu inside Termux): Python 3.13, proot overhead, RAM overhead

### Takeaway
proot-distro runs a full distro's userland on top of Termux **without root**, using `ptrace` to emulate chroot/bind-mount. You can get Python 3.13 easily (Debian 13 "trixie" or a recent Ubuntu). The cost is a real, per-syscall performance penalty from ptrace interception — worst on filesystem-heavy work (compiling, package installs) — and it is strictly inferior to a real chroot now that the phone is rooted.

### Cited Findings
- proot "is a user-space implementation of `chroot`, `mount --bind`, and `binfmt_misc`. It uses Linux's `ptrace` mechanism to intercept system calls made by the guest process and rewrite filesystem paths on the fly… a chroot-like environment that does not need root privileges" — [proot-distro README](https://github.com/termux/proot-distro)
- proot-distro supports "Ubuntu, Debian, Alpine, Arch, openSUSE, distroless server images, anything available as a Docker/OCI image"; the current version can install from Docker Hub / any OCI registry or a local rootfs tarball — [proot-distro README](https://github.com/termux/proot-distro)
- README examples reference `debian:bookworm` (Debian 12) and `ubuntu:24.04`; it does **not** explicitly name Debian 13 "trixie", but OCI-image install means any published image (incl. trixie / newer Ubuntu) is pullable — [proot-distro README](https://github.com/termux/proot-distro)
- Architectures: "aarch64, arm, i686, riscv64, x86_64" native; defaults to host CPU (so arm64-v8a is native, no QEMU needed) — [proot-distro README](https://github.com/termux/proot-distro)
- `--no-link2symlink`: "Disable proot's hard-link emulation. **Only safe on devices with SELinux in permissive mode.**" — a speed/safety knob relevant since this phone can go permissive — [proot-distro README](https://github.com/termux/proot-distro)
- Build/RUN steps "run under `proot`, not a real container runtime: no PID, network, or IPC isolation, no `cgroups`, no `seccomp`" — [proot-distro README](https://github.com/termux/proot-distro)
- "PRoot-Distro also refuses to run inside another `proot` (nested proot is not supported)" and it "prints a warning if launched as the root user" — [proot-distro README](https://github.com/termux/proot-distro)
- Secondary: proot "intercepts every system call via ptrace" and is slower than chroot — multiple sources — [ivonblog chroot Ubuntu](https://ivonblog.com/en-us/posts/termux-chroot-ubuntu/) ("proot is slower than chroot"); [samgalope proot explainer](https://www.samgalope.dev/2024/12/02/what-is-proot-exploring-the-power-of-proot-for-termux-and-android-users/)

### Inferences
- Python 3.13 via proot-distro is low-pain: `proot-distro install debian` → inside, `apt install python3` on Debian 13 trixie yields Python 3.13 as the system interpreter (trixie's default python3 is 3.13 — general knowledge; Ubuntu 24.04 LTS is 3.12, so trixie or Ubuntu 25.10 is the 3.13 route). This gives apt-managed, prebuilt `python3-lxml`, so no slow source compile of lxml.
- ptrace overhead is a steady tax on a 24/7 server: every syscall round-trips through the tracer. For an I/O- and network-bound Telegram app (httpx/telethon/aiogram) the throughput hit is tolerable, but it is pure waste on a device that already has root.
- RAM overhead: proot itself is a single lightweight tracer process (no VM, no second kernel), so the marginal RAM cost over the guest's own processes is small; the bigger 4GB pressure comes from running a full distro's services. (No published RAM figure found — see Gaps.)

### Gaps
- No quantified proot performance benchmark or RAM-overhead number found this pass (README's "Limitations" perf text was only partially readable; I flagged the unverified portion). Treat "noticeably slower, worst on filesystem-heavy work" as directional, not measured.
- Debian 13 trixie == Python 3.13 default is stated from general knowledge, not a fetched Debian source this pass.

---

## Q3. Linux Deploy / classic chroot (uses root, no proot overhead): feasibility on kernel 4.9, mounts, pros vs proot

### Takeaway
A real chroot runs the distro's native arm64 binaries directly on the host kernel — **no ptrace, native speed** — and works fine on kernel 4.9 because chroot needs almost nothing from the kernel beyond what Android already has. The classic GUI tool **Linux Deploy is effectively unmaintained (last release ~2020, Android 9-era)**; the actively-maintained root-chroot path in late 2026 is **chroot-distro** (a Magisk/KernelSU module) or project-specific scripts like Ubuntu-Chroot-for-Magisk. Now that the phone is rooted, real chroot is the clearly better base than proot.

### Cited Findings
- Linux Deploy "Install and run GNU/Linux on Android"; apps run "in a chroot environment, run in parallel with the main system, and are comparable to it in speed" — [meefik/linuxdeploy](https://github.com/meefik/linuxdeploy); [4pda thread](https://4pda.to/forum/index.php?showtopic=378043)
- Linux Deploy APK last updated **2020-03-01, v2.6.0**, "Set target version of SDK to 28 for binary execution in Android Q", "Minimum Android API set to 21" (API 28 = Android 9) — i.e. stale but exactly matches this device's era — [apkpure Linux Deploy](https://apkpure.net/linux-deploy/ru.meefik.linuxdeploy) — **flag: tool is ~6 years stale**
- chroot-distro "Installs GNU/Linux distributions in a chroot environment on Android", "inspired by proot-distro", "requires root access to function", install "via a module manager (e.g., Magisk) or flash through a custom recovery"; "All root implementations are compatible" — [chroot-distro README](https://github.com/Magisk-Modules-Alt-Repo/chroot-distro)
- chroot-distro supported distros (lowercase ids): ubuntu, arch, fedora, debian, rocky, centos_stream, manjaro, kali, parrot, alpine, opensuse, deepin, backbox, chimera, openkylin, gentoo, artix, adelie, void; main arches "armv7 arm64 i686 amd64" (versions not stated) — [chroot-distro README](https://github.com/Magisk-Modules-Alt-Repo/chroot-distro)
- chroot-distro mount layout: it sets up `/dev`, `/sys`, `/proc`, `/dev/pts` ("System Points"); `android-bind <enable|disable>` "Binds all Android root directories" (default enable); `ram-bind` "Binds some paths in the distro to RAM for performance"; `fix-suid` "Auto-fixes the setuid issue"; `CHROOT_DISTRO_TMP=false` skips tmpfs /tmp — [chroot-distro README](https://github.com/Magisk-Modules-Alt-Repo/chroot-distro)
- chroot-distro needs osm0sis "BusyBox for Android NDK" (recommend v1.36.1, avoid v1.32.1); execution via `chroot-distro login <distro>` or `chroot-distro command <distro> "..."`; README does **not** document systemd/init — [chroot-distro README](https://github.com/Magisk-Modules-Alt-Repo/chroot-distro)
- Alternative concrete project: zhengaooo/Ubuntu-Chroot-for-Magisk "Run Ubuntu 24.04 on Android"; its kernel configs are "optional, as 80% are enabled in Android by default" — [Ubuntu-Chroot-for-Magisk](https://github.com/zhengaooo/Ubuntu-Chroot-for-Magisk)
- chroot is faster than proot (per the proot-distro and ivonblog sources in Q2)

### Inferences
- Feasibility on kernel 4.9: a basic chroot does not require overlayfs, cgroups, or namespaces — it's `chroot()` + bind mounts of `/proc`, `/sys`, `/dev`. All present on any Android 4.9 kernel. So chroot works on this device where real containers (Q4) do not. The "80% of configs already enabled" note from Ubuntu-Chroot-for-Magisk supports this.
- Python 3.13: inside a chroot of Debian 13 trixie (or Ubuntu 25.10) you get apt-managed Python 3.13 and prebuilt `python3-lxml` — same low-pain install as proot but at native speed.
- systemd caveat: chroot shares the host (Android) kernel and PID 1 — full systemd often misbehaves in a bare chroot. Expect to run services under a lightweight supervisor, `service`/sysvinit, or a `systemd-nspawn`-style wrapper rather than booting systemd. (chroot-distro docs are silent on this; Droidspaces in Q4 is the path if you truly need systemd + isolation.)
- Recommendation lean: on a rooted phone, prefer **chroot-distro (Debian 13)** over proot-distro — same easy Python 3.13, no ptrace tax, real root inside. Use Linux Deploy only if you want its GUI and accept an unmaintained 2020 app.

### Gaps
- chroot-distro README does not state the exact Debian/Ubuntu versions it provisions, nor kernel/Android minimums, nor overlayfs/SELinux/4.9 notes (those may be in its `docs/how-to.md`, not fetched).
- No explicit confirmation that systemd can or cannot run under chroot-distro on 4.9.

---

## Q4. Real Docker / Podman on Android given rooted but kernel 4.9 lacks overlayfs — fuse-overlayfs / vfs viable? rooted-Android Docker projects?

### Takeaway
On this specific device (stock, non-GKI kernel 4.9, overlayfs not compiled in, most container configs disabled), **real Docker/Podman is not viable without recompiling and flashing a custom kernel.** overlayfs absence is only one of several missing pieces; the storage-driver workarounds (vfs, fuse-overlayfs) solve layering but not the missing namespaces/cgroups/netfilter, and fuse-overlayfs itself needs `CONFIG_FUSE_FS`. The no-kernel-flash LKM Docker enablers that exist in 2026 target **GKI kernels 5.10–6.18**, not 4.9.

### Cited Findings
- Docker's own docs: the **vfs** driver "isn't a union filesystem… no copy-on-write support", "intended for testing purposes, and for situations where no copy-on-write filesystem can be used" (slow, high disk use) — [Docker VFS driver](https://docs.docker.com/storage/storagedriver/vfs-driver/); [Docker storage-driver discussion](https://meta.discourse.org/t/docker-is-not-using-a-supported-storage-driver/122281/2)
- Droidspaces (LXC-like Android container runtime) version table: kernels 4.4–4.19 are "Solid. Any distribution with systemd 257 or older, and Docker inside containers" — **but** the non-GKI path is: add a kernel-config fragment to defconfig, "Apply every patch under …/kernel-patches/non-GKI", then "**Build and flash as usual**" — [Droidspaces Kernel-Configuration.md](https://github.com/ravindu644/Droidspaces-OSS/blob/main/Documentation/Kernel-Configuration.md)
- Droidspaces hard requirements (else "Containers cannot start"): `CONFIG_NAMESPACES`, `CONFIG_PID_NS`, `CONFIG_UTS_NS`, `CONFIG_IPC_NS`, and root on kernel >=3.10 — [Droidspaces Kernel-Configuration.md](https://github.com/ravindu644/Droidspaces-OSS/blob/main/Documentation/Kernel-Configuration.md)
- Droidspaces overlayfs line: `CONFIG_OVERLAY_FS` "required for volatile mode"; check table: without it "Volatile mode is unavailable" (basic containers still start; no other fallback named) — [Droidspaces Kernel-Configuration.md](https://github.com/ravindu644/Droidspaces-OSS/blob/main/Documentation/Kernel-Configuration.md)
- Droidspaces: `CONFIG_FUSE_FS`, `CONFIG_TUN` missing → "FUSE filesystems and VPNs inside the container do not work"; `CONFIG_CGROUPS` missing → lose cgroup v2 + cgroup namespace; net isolation needs `CONFIG_NET_NS`/`CONFIG_VETH`/`CONFIG_BRIDGE` — [Droidspaces Kernel-Configuration.md](https://github.com/ravindu644/Droidspaces-OSS/blob/main/Documentation/Kernel-Configuration.md)
- Droidspaces README: "A kernel built with the options Droidspaces needs. **Most stock kernels lack them.**"; rooted device required (KernelSU recommended; Magisk/APatch work) — [Droidspaces README](https://github.com/ravindu644/Droidspaces-OSS)
- Droidspaces "If you cannot flash a kernel" lists loadable modules (lkm4ctr, droid_lkm, Droidspaces-LKM, droidspaces-6.12-pmb110) but they are "Made for" GKI 5.10–6.18 / 6.12, **not 4.9**, and "Droidspaces does not support these modules" — [Droidspaces Kernel-Configuration.md](https://github.com/ravindu644/Droidspaces-OSS/blob/main/Documentation/Kernel-Configuration.md)
- Rooted-Android Docker projects that exist: `mgksu/dockerd` ("Magisk Docker"); a KernelSU module "Auto-load lkm4ctr.ko enables Docker and containers on **all currently released arm64 Android GKI KMIs; no custom kernel flash**" — explicitly GKI-only — [mgksu/dockerd](https://github.com/mgksu/dockerd); [modules.kernelsu.org](https://modules.kernelsu.org/)
- Rootless Docker's own alt drivers note: fuse-overlayfs is the rootless workaround on Debian/Ubuntu, btrfs needs kernel >=4.18 — contextual, not Android-specific — [Docker rootless troubleshoot](https://docs.docker.com/engine/security/rootless/troubleshoot)

### Inferences
- GKI started with Android 11/12 (kernels 5.4/5.10). Android 9 on kernel 4.9 is **pre-GKI / non-GKI**, so every "no-flash, load an LKM" Docker enabler from 2026 (lkm4ctr etc.) is out — they are built against the GKI stable KMI this device does not have.
- Even if you ignore overlayfs, a stock 4.9 Android kernel typically ships with container namespaces/cgroup controllers/netfilter trimmed out (Droidspaces: "most stock kernels lack them"), so Docker's daemon would fail on more than just the storage driver.
- vfs storage driver *would* let dockerd start without overlayfs, but: (a) it still needs the namespace/cgroup/netfilter configs that are likely absent, and (b) vfs copies every layer with no CoW — on a 4GB phone with limited flash this is a disk- and time-hog and a poor fit for 24/7 use. fuse-overlayfs is a better storage option but itself needs `CONFIG_FUSE_FS` in the kernel.
- Net: to get real Docker/Podman here you would have to rebuild+flash a custom 4.9 kernel with the full container config set (namespaces, cgroups, overlayfs or FUSE, veth/bridge, netfilter). That is a large project with risk, far beyond "least pain". **Containers are the wrong base layer for this device.**

### Gaps
- Did not verify the exact kernel-config state of this particular Helio P22 stock kernel (whether CONFIG_NAMESPACES/CGROUPS are already on) — would need `zcat /proc/config.gz` or `/proc/config.gz` check on the device.
- Did not fetch mgksu/dockerd's README to confirm its kernel assumptions (name suggests GKI/newer like the kernelsu modules).
- No test of Podman specifically on Android; Podman has the same kernel-namespace dependencies as Docker, so the conclusion carries over by inference, not by a dedicated source.

---

## Q5 (KEY). Which base gives Python 3.13 with least pain and best reliability for 24/7 servers?

### Takeaway
Two good answers, ranked for this rooted device: **(1) a real chroot of Debian 13 "trixie" via chroot-distro** — native speed + apt-managed Python 3.13 + prebuilt lxml, no ptrace tax; **(2) Termux native** — simplest, Python already 3.14, but a rolling interpreter and non-standard environment. Avoid proot-distro (works, but strictly worse than chroot once rooted) and avoid Docker/Podman (needs a custom kernel on 4.9).

### Cited Findings
- Termux ships Python 3.14.10 today (Q1 source) — >=3.13 satisfied natively with zero layers.
- chroot runs native binaries at host speed, no ptrace (Q3 sources); proot pays per-syscall ptrace cost (Q2 sources).
- Debian 13 trixie / recent Ubuntu provide apt Python 3.13 + `python3-lxml` prebuilt (apt, avoids source compile) — distro availability per chroot-distro/proot-distro distro lists (Q2/Q3).
- Android 9 has no phantom-process-killer (Android 12+ feature) → background Python survives better than on newer Android (Q1 inference).

### Inferences
- "Least pain for exactly Python 3.13 + compiled deps": **chroot Debian 13** wins — `apt install python3 python3-lxml python3-pip` gives 3.13 and prebuilt lxml/libxml2, so trafilatura/telethon/aiogram/httpx/aiosqlite install without a slow on-device C build, and the version is pinned by the distro (won't drift like Termux's rolling Python).
- "Least pain overall / fewest moving parts": **Termux native** — one app, no root needed to start, native arm64 wheels where they exist, but you accept (a) a rolling 3.14 interpreter, (b) source-compiling lxml, (c) no systemd and a non-FHS layout.
- Best 24/7 reliability: a real chroot under Magisk + disabling Android battery optimization/doze for the host process + a wakelock. Supervise services with runit/supervisord (not full systemd) to sidestep the chroot-PID1 problem.
- Concrete recommendation: **chroot-distro with Debian 13 (trixie)** as the base, services under a light supervisor, held awake with a wakelock. Use Termux as the launcher/host for it. This maximizes Python-3.13 ease (apt), performance (native, no proot), and root capabilities, while matching what the 4.9 kernel can actually do (chroot needs nothing exotic; containers do).

### Gaps
- Exact Debian version chroot-distro provisions (trixie vs bookworm) not confirmed from its README; if it defaults to bookworm (Python 3.11) you'd add trixie sources or use `chroot-distro add` with a trixie rootfs. Worth verifying on-device.

---

## Q6 (KEY). Root-specific advantages: real chroot vs proot, binding privileged ports, wakelock

### Takeaway
Root turns real chroot from "nice to have" into the obvious base: native-speed execution (no ptrace), genuine root inside the environment (real mounts, iptables, binding ports <1024), SELinux-permissive to unlock proot/chroot fast-paths, and stronger control over Android's power management for 24/7 uptime. proot can fake root via UID/GID remapping but cannot grant real kernel privileges.

### Cited Findings
- proot gives "a chroot-like environment that does not need root privileges" and fakes root by UID/GID remapping; programs needing real kernel root (real `mount`, `iptables`) fail — [proot-distro README](https://github.com/termux/proot-distro)
- chroot-distro "requires root access to function" and runs native binaries in a real chroot (Q3) — [chroot-distro README](https://github.com/Magisk-Modules-Alt-Repo/chroot-distro)
- proot `--no-link2symlink` (hard-link emulation off) is "Only safe on devices with SELinux in permissive mode" — rooted phone can set permissive to enable this — [proot-distro README](https://github.com/termux/proot-distro)
- Linux Deploy chroot apps are "comparable in speed" to the host (native) — [4pda](https://4pda.to/forum/index.php?showtopic=378043)
- Droidspaces security note (applies to any privileged runtime): "a hostile root process inside a container can reach the host" — root removes isolation guarantees — [Droidspaces README](https://github.com/ravindu644/Droidspaces-OSS)

### Inferences
- Real chroot vs proot (the core root payoff): no ptrace interception → native syscall speed; real `mount`, loopback images, `iptables`/nftables, and real device access all work inside chroot but not under proot's fakery.
- Binding privileged ports (<1024): Termux native and proot both run under an unprivileged UID, so binding :80/:443 fails and you must use high ports (e.g. :8080). In a real chroot you are actually UID 0 with the capability, so you can bind privileged ports directly (relevant if the Telegram app or a companion service must serve on :443; otherwise not needed for outbound Telegram/HTTP clients).
- Wakelock / 24/7 uptime: Termux has `termux-wake-lock` (via Termux:API) to hold the CPU awake; root goes further — you can whitelist the process from Doze/battery optimization, hold kernel wakelocks, and keep background work alive across Android's power states. This is the single biggest reliability lever for an always-on server on a phone.
- SELinux: now that the device is rooted you can set SELinux permissive, which unlocks proot's `--no-link2symlink` fast path and removes some chroot friction — but permissive weakens device security, a tradeoff to note.

### Gaps
- No measured speed delta (chroot vs proot) or power-draw numbers for wakelock-held 24/7 operation on Helio P22 found this pass.
- Did not confirm the precise `termux-wake-lock` + Android-9 Doze interaction from a primary source this pass (stated from general Termux knowledge).
