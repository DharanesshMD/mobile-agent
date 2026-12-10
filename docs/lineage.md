# LineageOS as "Phone" (the emulator becomes optional)

On an Apple Silicon Mac, "Phone" can run on LineageOS 24.0 (Android 17) in a small QEMU virtual machine instead of the Android emulator. On a Linux server the x86_64 build of the same release is inside the server image, without Google apps: see [server.md](server.md).
When LineageOS is installed it is the default; the emulator is started only if you switch back to it in Setup. Only the chosen one runs.

## What it costs (measured 10 Dec 2026, 16 GB M-series Mac, `footprint`)

| Phone | Memory | CPU at idle | Disk |
|---|---|---|---|
| Android emulator (Android 14 + Google Play) | 2.46 GB | 15-20% | 4.3 GB |
| LineageOS, no Google apps | 1.8 GB | 2-6% | 2.1 GB |
| LineageOS + Google apps | 2.13 GB | 4-21% | about 2.6 GB |

Google Play services take most of the saving; plain LineageOS is clearly lighter. `top` overstates both VMs (it counted the emulator at 5 GB).

## Set it up

Setup (bottom left) > **LineageOS phone (lighter)** > tick or untick **Add Google apps** > **Set up LineageOS**. The app then:

1. installs QEMU with Homebrew if it is missing (about 730 MB; Homebrew itself must be there, see brew.sh);
2. downloads the VM package (1.1 GB) and, with Google apps, a debug recovery (61 MB) and MindTheGapps (544 MB), each checked against the SHA-256 pinned in `agent/lineagesetup.py`; a file that does not match is deleted;
3. with Google apps, writes the debug recovery into the VM disk before its first boot (`qemu-io`, then read back and compared);
4. boots the VM; with Google apps, opens recovery and sends the package with `adb sideload`.

Then it is your turn, in a live view inside the Setup window (click to tap, drag to swipe, Back/Home/Up/Down/Enter buttons):

- With Google apps, recovery asks **"Signature verification failed. Install anyway?"**: Down, then Enter (Yes). Google apps are not signed by LineageOS.
- The first-start screens: Start (a "Low battery" warning means nothing: the VM has no battery; tap OK), Don't copy, Skip sign-in, Skip the PIN (a lock screen would stop the agent), Google services (switch off what you do not want, then **Accept**: these are Google's terms, accepted by you), then the LineageOS pages and Finish.
- Settings > About phone > tap **Build number** 7 times; Settings > System > Developer options > **USB debugging** > OK.
- "Allow USB debugging?": compare the fingerprint with the one the page shows (this computer's adb key), tick **Always allow from this computer**, **Allow**.

As soon as adb answers, the setup sets phone density, turns the swipe lock screen off and adb authorization expiry off, saves `PHONE_BACKEND=lineage`, and restarts the app. A step that waits for you gives up after 2 hours and says so.

Why you tap: Android 17 keeps adb locked ("trade-in mode") until its setup wizard is finished and USB debugging is allowed, so nothing can drive those screens through adb. The live view uses QEMU's own control socket (`agent/qmp.py`) for screenshots and touches.

## Switch back to the emulator

Setup > **Phone runs on** > **Android emulator**. The choice is saved (`PHONE_BACKEND` in `data/settings.env`) and the app restarts. A choice that is not installed falls back to the other one.

## Google sign-in

LineageOS with MindTheGapps is not Play Protect certified. Before signing in, register the phone at google.com/android/uncertified with your Google account (Google asks for the phone's GSF ID). Only you can do that and sign in; the agent never types your Google password.

## Differences from the emulator

- No Messages or Chrome app out of the box (the browser is LineageOS's own, Jelly). With Google apps and a signed-in account, install them from the Play Store; until then, texting and link checks belong on the emulator or a connected phone.
- adb is over TCP: `localhost:5575` (5554/5555 belong to the emulator). The app reconnects by itself after a boot or a sleep.
- Sleep and wake work like the emulator's (SIGSTOP / SIGCONT of the QEMU process, about 3 seconds to wake). Stop is a clean Android shutdown.
- The screen is a native 720x1600 portrait display. On a wide display Android 17 turns on desktop windowing and the setup wizard opens off-screen.

## Where it comes from, and what to trust

- **VM image and debug recovery**: community builds of LineageOS for QEMU, github.com/jqssun/android-lineage-qemu (GPL-3.0), release v2026.11.29 (arm64 for the Mac; x86_64 for the server image, `UTM-VM-lineage-24.0-20261129-jqssun-virtio_x86_64.zip`, SHA-256 bb045088...f398 pinned in the Dockerfile and agent/lineagesetup.py), built from LineageOS source in GitHub Actions with the project's own patches. `gh attestation verify <file> -R jqssun/android-lineage-qemu` proves a file came from that workflow; it does not make the build official. LineageOS documents these virtio targets (wiki: UTM VM on Apple Silicon) but publishes no downloads for them, and marks them as not officially supported.
- The build is signed with Android's public **test keys** and, with Google apps, keeps a **debug recovery** (it installs unsigned packages and offers root adb while in recovery). Fine for an isolated phone the agent drives; do not put data on it that you would not put on a test device.
- **MindTheGapps**: github.com/MindTheGapps (linked from the LineageOS wiki's Google apps page), release MindTheGapps-17.0.0-arm64-20261127, SHA-256 pinned.

## Files

| Path | What |
|---|---|
| `scripts/lineage-vm.sh` | starts the VM (QEMU, hvf, 2 GB, 2 cores, no window); refuses a second copy on the same disk |
| `agent/lineagevm.py` | power control used by the app (`LineageBackend`) |
| `agent/lineagesetup.py` | the Setup page's installer and guided steps |
| `agent/qmp.py` | QEMU control socket: screenshot, tap, swipe, keys |
| `data/lineage/` | the VM (`LineageOS_on_arm64.utm/Data/*.qcow2`), UEFI settings, logs and control sockets |

Environment: `PHONE_BACKEND` (lineage or emulator), `LINEAGE_ADB_PORT` (5575), `LINEAGE_MEMORY` (2048), `LINEAGE_CORES` (2), `LINEAGE_WIDTH`/`LINEAGE_HEIGHT` (720x1600).
