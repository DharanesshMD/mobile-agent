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
- [ ] Dockerfile (uv from uv.lock, slim, non-root, adb, test stage), .dockerignore, docker-compose.yml, docker/entrypoint.sh
- [ ] Container fixes: HOST=0.0.0.0 needs APP_TOKEN (entrypoint creates one in the volume); gateway must advertise the host LAN IP (PHONE_GATEWAY_ADVERTISE_IP)
- [ ] docker build, run on a fresh volume, curl UI + API, restart persistence, logs clean
- [ ] Tests inside image and outside Docker
- [ ] docs/docker.md, link from README.md and docs/README.md
- [ ] Review section below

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
