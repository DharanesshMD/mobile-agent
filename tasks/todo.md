# Todo

## Planning
- [x] Create private repo `DharanesshMD/mobile-agent`
- [x] Research Android OS options, write docs/plan.md
- [x] Confirm track: Indie Developer
- [ ] Pick Android host and verify binder support
- [x] Local spike: Android 14 emulator on Mac, ADB screenshot + UI tree + tap (spike/probe.py)
- [ ] Cloud spike later: Redroid or Cuttlefish on a Linux host

## Next
- [x] Agent loop with Meta model (observe, plan, act, verify): agent/loop.py, tested live on emulator
- [ ] Harden loop: memory of seen info, better stuck recovery, richer actions (long press, text field focus)
- [ ] Web chatbot with live device view
- [x] FastAPI service + web chatbot: runs, SSE, approvals, handoff, OTP card, takeover (agent/service.py, web/index.html)
- [ ] Pairing + phone-facing channel (WebSocket/push) so the Android client can receive requests and send OTPs
- [ ] Android client app: pairing, SMS/OTP relay with per-request approval, push-to-talk
- [x] Play Store system image and AVD agent34ps; agent hands off at Play Store sign-in (verified)
- [ ] Sign in with a throwaway Google account (owner), then install and drive an app via the agent
- [x] Server: pairing (`/api/pair`), `/api/me`, cloud-account read/start/delete (single Google login on the cloud phone)
- [ ] Owner: do the real Google sign-in once on the cloud phone, then confirm the account shows in /api/cloud-account
- [ ] Android client: pairing, consent, sign-in-on-cloud-phone screen with live phone view, starter tasks

## Design v2 (docs/design-v2.md), pending owner sign-off
- [x] SQLite store, bots/messages, orchestrator (Spark 1.3) with mobile_task + ask_user, background worker jobs, SSE chat
- [x] Web UI like the reference: bot sidebar, chat with action cards, right panel Details/Library/Mobile, full-screen take control
- [x] Vault (AES-GCM), secret input, sensitive-text detector, type_secret with approval
- [ ] Sleep/wake lifecycle (docker pause/stop), routines scheduler, library artifacts
- [ ] Android client, voice (Muse Voice Transcribe), demo scenarios, 3-minute video

## Prize plan (28 Oct 2026), ordered by value for the judging rubric
Rubric: Impact 30, Meta tooling 25, Demo 25, Technical depth 20. Deadline Wed 4 Nov, 9 PM ET.

P0, this week:
- [ ] Re-verify dark theme, calculator (not installed), storage with the new actions; build a scenario runner (`scripts/scenarios.py`) that prints pass/fail, steps and time for about 8 tasks
- [x] Vault (AES-GCM), masked secret input, sensitive-text detector, `type_secret` with approval (agent/vault.py, agent/sensitive.py; 19 tests)
- [x] Routines and proactive behaviour: scheduler (daily time or every N minutes), the bot messages you first (agent/routines.py; chat, API and Details-tab UI; 10 tests)
- [ ] Voice: mic button records, Muse Voice Transcribe turns it into text (Meta tooling score), spoken replies later via the browser/phone TTS
- [ ] Pick and rehearse two hero demo scenarios (owner to choose; safe topics only), polish the UI around them

P1:
- [ ] Open-weight path: run the orchestrator on Muse Spark Open through Baseten (bonus prize, uses the partner credits)
- [ ] Sleep and wake lifecycle visible in the Mobile panel (emulator backend now, docker backend later)
- [ ] Android client: pairing, chat, action cards, OTP relay
- [ ] Phone app for the owner's real phone (control it in the background): see [docs/phone-client.md](../docs/phone-client.md)

P2:
- [ ] Replay mode for reviewers, README polish, 3-minute video script, record on Nov 3

## Lighter and faster phone (28 Oct 2026)
- [x] Light profile: Mac GPU rendering, 720x1600, animations off (about half the CPU)
- [x] Reference study of the desktop agent app (docs/reference-desktop-agent.md)
- [x] Resident screen reader via uiautomator2 (observe 2.9 s to 0.6 s, step 7.0 s to 4.1 s), adb fallback
- [x] Model cost per step: 360 px default, keyboard/status-bar filtered, element state, uiautomator2 typing, scroll above keyboard (8/8 scenarios, about 45% cheaper)
- [x] Intent fast paths (alarm, timer, dial, SMS/email/contact/event prefill, maps, share): contact task 11 steps to 3-5; 11/11 scenarios
- [ ] Next on cost: trim the system prompt, try an earlier model tier for easy steps, more fast paths (open app + deep links)
- [ ] Android intent fast paths: alarm, timer, SMS compose, contact and calendar insert, maps, dial, share
- [x] Virtual Android for games: Redroid in a Lima VM on the Mac as the "Games phone" (own bot, own lane, live view): see [docs/virtual-android.md](../docs/virtual-android.md)
- [ ] Cloud device: Redroid on a separate arm64 Linux host (Graviton), later

## Pictures in chat (1 Nov 2026)
- [x] Attach, paste (keyboard and button) and drop pictures; server checks, shrinks and strips them; the model sees them; tasks can use them on adb phones (docs/image-input.md)
- [ ] Real-phone app: `push_file` op so a shared picture can reach the owner's own phone

## Demo-first plan
Moved to [docs/demo-plan.md](../docs/demo-plan.md) (29 Oct 2026, pending owner approval).

## Cloud-phone use cases (2 Nov 2026)
See [docs/cloud-usecases.md](../docs/cloud-usecases.md): batch 1 (report, set_device, inspect_app, link check, APK check, look-and-feel, guide) built and tested; batch 2 (watch, QA run, screen recording) and batch 3 (comparison, SMS relay) open.

## Docker packaging (4 Nov 2026)
- [x] Dockerfile (uv from uv.lock, slim, non-root, adb, test stage), .dockerignore, docker-compose.yml, docker/entrypoint.sh
- [x] Container fixes: HOST=0.0.0.0 needs APP_TOKEN (entrypoint creates one in the volume); gateway must advertise the host LAN IP (PHONE_GATEWAY_ADVERTISE_IP)
- [x] docker build, run on a fresh volume, curl UI + API, restart persistence, logs clean
- [x] Tests inside image and outside Docker
- [x] docs/docker.md, link from README.md and docs/README.md
- [x] Review section below

### Review (Docker, 4 Nov 2026)
- Done: Dockerfile (builder/runtime/test stages), docker-compose.yml, docker/entrypoint.sh (token in volume), .dockerignore, docs/docker.md (linked from README.md and docs/README.md).
- Code changes: gateway.py `PHONE_GATEWAY_ADVERTISE_IP`; gamepolicy.py cache stamp includes size; test_remote.py / test_gateway.py wait for the phone bot (race).
- Verified: build, compose up healthy, UI 200, API 200/401, restart keeps data and token, gateway opens/closes through the published port, errors.log has only the "no phone" warning, 856 tests pass on host, 855 in image (test_virtual lima test needs the host's limactl).
- Not verified: chat turn (no API key), real phone pairing, USB/host-adb route, APK download (no APK in volume).

### Setup from the UI (4 Nov 2026)
- agent/setup.py (+ tests/test_setup.py), web/setup.js, "Setup" sidebar button: API key (validated, saved to data/settings.env), Wi-Fi address (Docker), connect-a-phone, honest emulator note. Gateway port now published on the LAN by default; docker/mobile-agent.apk is seeded into the volume when present.
- Checked: dialog opens by itself without a key, bad key and public IP refused, good key + IP saved and survive `docker restart`, gateway advertises the LAN IP.
- Not done: bundling an APK (the only build, 30 Oct, is older than the current android sources: rebuild before shipping).

### One-click emulator (4 Nov 2026)
- agent/emulatorsetup.py (+ tests), Setup window step with licence tick, progress, auto-restart; lifecycle honours ANDROID_AVD_HOME; emulator.sh honours EMU_ACCEL; image has Java + emulator libs; entrypoint sets EMU_ACCEL=off without /dev/kvm.
- Verified: 866 host tests pass; real install started in the container, download progress shown in the UI.
- Not verified: a finished install, the emulator booting in Docker (no KVM on this Mac; slow network). Linux arm64 emulator package availability is unconfirmed until the install passes the "emulator" package step.

### Emulator on the Docker host (4 Nov 2026)
- scripts/host-emulator.sh (install/start/wake on the host), agent/hostemulator.py (probe host.docker.internal:5037, save ANDROID_SERIAL + adb server env, restart once), Setup step with command + auto-detect, compose extra_hosts.
- Fixes: restart_app replays sys.orig_argv; light-profile prepare runs in a background thread (a frozen emulator no longer holds the server back).
- Verified end to end on this Mac: container auto-detected the host emulator, restarted itself, /api/mobile/state power on, screenshot from the emulator. No task run on it (it is the owner's emulator).

## UX top tier (3 Dec 2026)
From a UX review of the web UI, the Android app and the server's messages; the ten items that broke the experience most.
- [x] Model errors in plain words (`agent/model.py` `friendly`): no key, refused key, rate limit, service error, no internet; used for chat turns and phone tasks
- [x] A task that crashes outside the worker is reported (`agent/jobs.py` `_loop`): status line removed, job failed with a readable reason, orchestrator told
- [x] No phone: `/api/mobile/state` says `power: "none"` when there is no emulator and adb has no phone; the panel shows "No phone yet" with Open Setup
- [x] Web: "needs a model API key" line above the message box (from Setup's state), live until a key is saved
- [x] Web: event stream resyncs after any drop (a restarted server counts events from 0); "Connection to the app lost. Reconnecting…" while down
- [x] Web: feed updated in place (unchanged messages keep their nodes: focus, opened notes, screen reader position survive each step)
- [x] Web: Enter ignores IME composition (chat box, cards, phone typing, rename, Setup)
- [x] Web: a card answer is sent once; card and pinned bar show "Sending…", buttons disabled; "already answered" is not an error
- [x] Android: "Disconnect and revoke" asks first and is hidden when not paired
- [x] Android: a revoked phone (server closes with 4401) stops retrying, keeps its history, and says to pair again (notification + status)
- [x] Android: "Assistant is using this phone · Stop" pill over other apps while the agent is in control; removed during each operation so taps and screenshots never hit it
- [x] Android: opening the app no longer resets the notification to "starting…"

### Review
- Tests: `tests/test_ux_errors.py` (friendly errors, worker model error, crash path, phone presence) and a gateway test for the 4401 close.
- Browser check on a throwaway copy (port 18000, own data dir, no key, no adb, no AVD): key banner, friendly reply, "No phone yet" card, reconnect after a real server restart without a page reload (new messages arrive live), nodes reused across renders, triple click on Approve sends one request.
- APK builds (`./gradlew assembleDebug`). Not checked on a phone: the pill, the revoked flow and the disconnect dialog.
- Not done (medium/low list): duplicate "Waiting for you" reminders, the password dead end, Connect dialog's USB section redraw, Take control keyboard trap, toast styling, Android pairing errors and the rest.

## Follow-through: queue, clarification, finishing by itself (10 Dec 2026)
Plan: ~/.claude/plans/concurrent-beaming-ritchie-of-d6dee077-a8ed-4baa-a858-c42311031407.md
- [x] Park a task waiting on a question (ask/need_info) after 2 min when another task is queued, or at the 15-min mark; the card stays open; answering queues the continuation first in line; a "no" queues nothing; parked tasks drop after 24 h (agent/jobs.py, chat_api.py, orchestrator.py; tests/test_park.py)
- [x] Queue order: carry-on tasks, then the owner's requests, then routine runs (JobManager._queue_order)
- [x] resume_when: a task blocked on a Google sign-in or an app install starts by itself once the phone shows it, checked once a minute while the phone is awake, for up to a day (agent/watches.py; tests/test_watches.py)
- [x] Prompt: clarify once up front (one card for everything a final screen needs), default and say the assumption for harmless choices; steer_task only for the same task
- [x] Reminders: once_at (fires once, then removed) and weekday schedules; duplicate routines merged in code (agent/routines.py; tests/test_routines.py)
- [x] Small fixes: 90 s first start for local MCP servers, note titles, prompt rules for source links, no invented numbers, connector before phone
- [x] Diagnostics: `kill -USR1 <server pid>` dumps every thread's stack
- [ ] Live: up-front clarification card and resume_when after a real Google sign-in (blocked: the Mac kept going into Maintenance Sleep on battery; needs the Mac plugged in or kept awake, and the owner's sign-in on Phone)
- [ ] Alarm intent saves at once (SKIP_UI), so "ask before saving" is asked after the alarm exists: open the alarm screen instead when the owner wants to confirm first
- [ ] Whole-call deadlines: a model or phone call can outlive its per-socket timeout when the computer sleeps (one search held a routine turn for 2.4 h)

### Review
Live (10 Dec, Phone on port 8001): a question left unanswered parked the task at 15 min with the card still open, and a "yes" hours later carried it on in 1 step (alarm confirmed on the phone, $0.02); a one-time reminder fired once at 00:29 and removed itself ($0.01); a weekday routine showed "weekdays at 09:00"; an "also ..." errand was queued as its own task after the steering fix; a declined parked text was not sent. Muse spend on 10 Dec: $0.33.

## LineageOS as Phone, emulator optional (10 Dec 2026)
Plan: ~/.claude/plans/concurrent-beaming-ritchie-of-d6dee077-a8ed-4baa-a858-c42311031407.md; docs: docs/lineage.md
- [x] Spike: LineageOS 24.0 (Android 17) VM (community build, SHA-256 and GitHub attestation checked) boots headless with QEMU + hvf; adb, screenshots, taps, UI dump work; setup survives reboots
- [x] Google apps: debug recovery + MindTheGapps sideload ("Install anyway?"); phone-shaped display (720x1600) needed, or Android 17 desktop windowing hides the setup wizard
- [x] Power control: agent/lineagevm.py (sleep/wake 3 s, clean stop, TCP adb reconnect, lock screen off after boot); scripts/lineage-vm.sh refuses a second VM on the disk
- [x] PHONE_BACKEND (lineage | emulator): LineageOS by default when installed; only the chosen phone starts; switching stops the other and restarts
- [x] Guided one-click setup (agent/lineagesetup.py, agent/qmp.py, Setup page): downloads pinned and checked, recovery written offline, recovery keys and sideload automatic; the owner taps first-boot screens in a live view; finishes when adb answers
- [x] Live: Settings read (Android 17), alarm 07:15 verified in the phone's alarm service, browser read example.com; switch to emulator and back (found and fixed: PHONE_BACKEND was not loaded at a cold start; the old phone kept running)
- [ ] Owner: register the GSF ID at google.com/android/uncertified, then sign in to Google on the LineageOS phone
- [ ] Not tested live end to end: a fresh guided setup from zero (it would wipe the working VM and re-download 1.7 GB)
- [ ] LineageOS has no Messages or Chrome until installed from Play: texting and link checks stay on the emulator or a connected phone

### Review
Measured with `footprint`: emulator 2.46 GB / 15-20% idle CPU / 4.3 GB disk; LineageOS 1.8 GB / 2-6% / 2.1 GB; with Google apps 2.13 GB / 4-21% / about 2.6 GB. Google apps take most of the memory saving.

## Server image: the app and both Android phones in one Docker image (Linux x86_64 + KVM, HTTPS) — 2026-12-11
- [x] `scripts/server-check.sh`: preflight (KVM, Xen t2 detection with instance advice, CPU flags, memory, CPUs, Docker, disk, ports 80/443); tests with fake /proc, /dev/kvm, docker
- [x] LineageOS arch-aware: `scripts/lineage-vm.sh` (aarch64+virt+edk2+hvf on the Mac; x86_64+q35+OVMF+KVM on Linux; LINEAGE_BASE overlays; clear refusal without KVM, exit 3; dry run for tests)
- [x] `agent/lineagevm.py`: arch(), base(), utm(), set_up() (bundled disks count only after the first start, marker `setup-done`), qemu path per arch, pids match both QEMUs
- [x] `agent/lineagesetup.py`: Linux+KVM supported, pinned x86_64 release, no Google apps on x86_64, nothing downloaded on the server image, marker written, emulator shut down when LineageOS becomes Phone
- [x] Setup page: server wording, no Google-apps box on x86_64, Wi-Fi/real-phone steps hidden on the server image; host-emulator watcher off there
- [x] Dockerfile: shared `base`; `runtime` unchanged in result; `server` target with the SDK (needs ACCEPT_ANDROID_SDK_LICENSE=yes, amd64 only) and LineageOS x86_64 (SHA-256 checked) in their own cached stages
- [x] `docker/entrypoint.sh`: refuse without usable /dev/kvm (ALLOW_NO_KVM=1 = web only), ~/.android in the volume, AVD created once, PUBLIC_URL in the sign-in line
- [x] `compose.server.yml` + `docker/Caddyfile`: /dev/kvm, KVM_GID, no app port, Caddy HTTPS on 80/443
- [x] `scripts/server-deploy.sh`, `scripts/server-selftest.sh` + `docker/selftest.sh`; `docs/server.md`; links from README, docs/docker.md, docs/lineage.md
- [ ] On a KVM server (owner runs, pastes output): deploy, self-test, LineageOS guided first start, one task per phone

### Review
- Full suite: 954 tests OK. Server image built on the Mac for linux/amd64 with stand-ins for the two phone stages (no SDK terms accepted on the owner's behalf; Mac disk 23 GB free): QEMU 10.0.13 + OVMF 4M present, runs as uid 10001, refuses without KVM (exit 1, message names the fix), ALLOW_NO_KVM=1 serves the web app, API 401 without token, Setup shows the server wording.
- Not verified here: the real android-sdk and lineage stages (downloads + licence), booting either phone under KVM, HTTPS via Caddy with a real domain. Those are the server run.

## Artemis comparison + UI redesign (started 2026-12-11, paused at usage limit)
Request: study github.com/google/artemis, take what is worth taking, make our app better than it, redesign the UI to a simple, top-tier product UI.
Artemis (Apache-2.0, ~18.9k stars, Python): natural-language Android automation aimed at testing + everyday tasks.
- Two run profiles: **Flash** (one model, observe-act loop, ~3-5 s/step, compressed history, `search_history`/`replay_steps`, `click_sequence` for transient UI)
  and **Pro** (Planner keeps a living Markdown plan with milestones and verify/assert items; Operator acts; pre-action **Safety Net** (XML first, pixel fallback);
  failed action = "execution incident" kept in context until recovered; read-only **Checker** verifies checkpoints + final review; `--verification-level off|final|checkpoints|strict`).
- Targeting: element index first, then coordinates, then visual locating.
- Surfaces: web console (`artemis ui`: view switcher Home/Workspace, model + video replay, live agent stream with target coordinates, prompt dock, task queue dashboard),
  MCP server for Claude Code/Cursor/Codex etc. with logcat + screenshots, CLI (`artemis run`, `doctor`, `status`), Python SDK with Pydantic outputs.
- On-device accessibility helper (auto-installed, falls back to UIAutomator2 and says so). Session video recording + `video_analyzer`.
- Claims 99%+ on AndroidWorld. Roadmap: Android Studio plugin, iOS, on-device VLMs, duplex voice.
- Local clone for reading (not run): scratchpad ref/artemis (may be cleared; re-clone with `git clone --depth 1 https://github.com/google/artemis.git`).
Done (plan approved 2026-12-11; owner chose light+dark following the system, all four features, main user = busy everyday people, keep the name):
- [x] Studied Artemis UI (Angular console: Home/Workspace, live agent stream, task queue, replay) and agents (validator Safety Net XML+pixel, checker, planner).
- [x] PRODUCT.md written (design skill's product record).
- [x] Design system: light/dark tokens (follows the system; System/Light/Dark switch on the owner row), hard-coded colors replaced, AA contrast checked.
- [x] Live step timeline (jobs.py `_emit` -> status message `meta.steps`; finished task becomes kind "task" with Replay); `/api/jobs/{id}/steps` and step pictures (path-checked).
- [x] Tap safety check (loop.py `tap_check`, graph.py `act`): re-aim a moved target, skip a vanished one; `TAP_CHECK=off`.
- [x] Checked result (agent/checker.py): one look at a fresh final screenshot; badge Checked / Not confirmed; contradiction noted in the result; `RESULT_CHECK=off`.
- [x] MCP server (agent/mcp_server.py, stdio) + `POST/GET /api/tasks`; "Coding assistant" bot; Setup shows the install command; README section.
- [x] UI: compact phone pane header + segmented tabs, calm one-line notices instead of "Needs attention" boxes, 16 px card radius.
- [x] Found while testing: the "battery" Settings shortcut opened Battery Saver on every phone (now POWER_USAGE_SUMMARY, "battery_saver" kept).

### Review
- Live (LineageOS): web task "screen timeout" 5 steps / 18 s with timeline + Replay; two MCP tasks: "Android version" done in 7 s ($~0.03), "battery percentage" failed by circling (the Battery Saver bug above; the VM has no battery page).
- Result check first said "could not confirm" because the last recorded screenshot was stale: on the LineageOS VM a screenshot right after a screen switch can return the previous frame (step01.png == step02.png byte for byte). The check now uses a fresh screenshot.
- Stale frame fixed (2026-12-11): not a stuck screenshot but an early settle. The VM takes 1 to 2 s to start drawing a new screen; `loop.settle` returned on two matching OLD frames. Now, after an action that brings a new screen (NAVIGATES), it compares with the screen the action was chosen on and waits until that changed and held still, or stayed unchanged for SETTLE_QUIET (1.2 s). Live: Sound -> Display, step pictures differ, settle 1.37 s, check "confirmed". Tests: tests/test_settle.py; 976 passing.
- Not done from the plan: Details/Library/Vault were not moved into a separate sheet (kept as the pane's tabs, now a compact segmented control); no "Needs you" inbox in the sidebar (notices restyled instead).
- Design detector (degraded mode): flags Geist as overused (kept on purpose, bundled brand font) and empty img src (filled by script).
