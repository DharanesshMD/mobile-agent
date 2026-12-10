# Run Mobile Agent on a Linux server, phones included

One Docker image holds the whole app and its Android phones, so a server works like the Mac: open `https://your-domain`, and the phone is there.

| On the Mac | On the server |
|---|---|
| Web app on `http://127.0.0.1:8001` | Web app on `https://your-domain` (HTTPS from Let's Encrypt, by Caddy) |
| Phone: LineageOS 24 (Android 17) with Google apps, or the Android 14 emulator with Google Play | Phone: the **Android 14 emulator with Google Play** (ready at once), or **LineageOS 24 (Android 17) without Google apps** (lighter; set up once on the Setup page). Switch on the Setup page, as on the Mac. |
| Apple's hardware virtualization | The server's KVM (hardware virtualization) |
| Data in `data/` | Data in the Docker volume `mobile-agent-data`, phones' disks included: rebuilding or updating the image keeps everything |

Not on the server: real phones pairing through the phone gateway (it is plain HTTP on the local Wi-Fi), Phone 2 (Lima + Redroid), and Google apps on LineageOS (Google apps for Android 17 exist only for ARM; the server image is x86_64).

## 1. A server that can run a phone

An Android phone here is a virtual machine, so the server must offer **KVM** (`/dev/kvm`). Bare-metal servers have it; cloud VMs only on instance types with nested virtualization switched on. Older Xen instances never have it: **an AWS t2 (like t2.xlarge) cannot run the phones.**

| Cloud | Instance (4 vCPU, 16 GB) | How to get KVM |
|---|---|---|
| AWS | **m8i.xlarge** (also c8i, r8i; Intel only, not Graviton) | Launch with nested virtualization switched on in the instance's CPU options (console: Advanced details, CPU options; CLI: `--cpu-options NestedVirtualization=enabled`). An existing instance: stop it, change its type, switch nested virtualization on in its CPU options, start it. No extra cost. |
| Google Cloud | **n2-standard-4** | `gcloud compute instances create NAME --machine-type n2-standard-4 --enable-nested-virtualization --min-cpu-platform "Intel Cascade Lake" --image-family ubuntu-2404-lts-amd64 --image-project ubuntu-os-cloud` |
| Azure | **Standard_D4s_v3** (Dv3, Ev3; F-family) | Security type **Standard** when you create it (Trusted Launch blocks nested virtualization). Check the size is offered in your region. |
| Bare metal (Hetzner, OVH, your own) | any x86_64 with VT-x / AMD-V | On by default; if not, in the BIOS. |

Sizes: 4 vCPU and 16 GB run the app and one phone comfortably (the emulator takes about 2.5 GB and 1 to 2 CPUs while working, LineageOS about 2 GB). 8 vCPU / 32 GB (m8i.2xlarge, n2-standard-8) if you want both phones running at once or a faster screen. Disk: 40 GB free (the image is about 12 GB, the phones' data grows to a few GB). Ubuntu 22.04 or 24.04 with Docker 24 or newer (`curl -fsSL https://get.docker.com | sh`, then log out and in after `sudo usermod -aG docker $USER`).

Open ports **80 and 443** to the internet (AWS security group, GCP firewall rule, Azure NSG). Nothing else needs to be open: the app itself is reachable only through HTTPS.

Check a server before building anything (changes nothing, needs no root):

```bash
bash scripts/server-check.sh
```

It prints PASS/WARN/FAIL lines: KVM, CPU, memory, disk, Docker, ports 80/443. On a t2 it says so and names the instance types to use instead.

## 2. A domain name

Create a DNS **A record** for a name you own (for example `agent.example.com`) pointing at the server's public IPv4 (on AWS an Elastic IP keeps it fixed across restarts). Caddy gets the HTTPS certificate for it from Let's Encrypt by itself on the first start.

## 3. Deploy

```bash
git clone <this repository> mobile-agent && cd mobile-agent
bash scripts/server-deploy.sh agent.example.com
```

It runs the server check, asks you to accept the [Android SDK terms](https://developer.android.com/studio/terms) (the image contains Google's emulator and a Google Play system image; Google's terms do not allow publishing such an image, which is why it is built on your server), builds the image (first time 20 to 40 minutes, about 4 GB of downloads, each checked: the SDK tools and LineageOS against pinned checksums, the emulator packages by Google's sdkmanager), starts it, waits until `https://agent.example.com` answers and prints the **sign-in link** (`https://agent.example.com/#token=...`). Open it once; the browser keeps the token. Keep the link private: it is the key to the app.

The same by hand:

```bash
KVM_GID=$(stat -c %g /dev/kvm) DOMAIN=agent.example.com ACCEPT_ANDROID_SDK_LICENSE=yes docker compose -f compose.server.yml up -d --build
docker compose -f compose.server.yml logs mobile-agent | grep '#token='
```

Your Meta API key: paste it on the Setup page (saved in the data volume), or put `META_API_KEY=...` in `.env` next to `compose.server.yml` before deploying. `APP_TOKEN=...` in `.env` sets your own token instead of the generated one.

## 4. Check it

```bash
bash scripts/server-selftest.sh agent.example.com
```

It checks HTTPS and that the API refuses requests without the token, then inside the container: KVM, the emulator (libraries, KVM, boot, Android version, Google Play, a screenshot, its memory and CPU) and LineageOS (boots it once to its first-start screen, takes a screenshot through QEMU, measures it, then shuts it down and resets it so its guided setup starts clean). It ends with `SELFTEST PASSED` or the list of problems. Screenshots land in the volume as `data/selftest-emulator.png` and `data/selftest-lineage.png` (`docker compose -f compose.server.yml cp mobile-agent:/app/data/selftest-lineage.png .`).

## 5. Use it

- **Phone = the emulator** from the first start: Android 14 with Google Play. Sign in to Google on it once (Setup, or a task like "open Play Store"), as on the Mac.
- **LineageOS**: Setup page, "Set up LineageOS". Nothing is downloaded (it is in the image). It boots, and you tap through its first-start screens in the live view on the page (about 5 minutes; the steps are listed next to the screen): finish the wizard, turn on USB debugging, compare the fingerprint and tap Allow. Then it becomes Phone and the emulator is shut down. Switch between the two any time under "Phone runs on" (the app restarts; only the chosen phone runs).
- Phones sleep when idle and wake for a task, exactly like on the Mac.

## Everyday operations

| What | Command |
|---|---|
| Logs | `docker compose -f compose.server.yml logs -f mobile-agent` (the app's own logs: `data/logs/` in the volume) |
| Update after `git pull` | `bash scripts/server-deploy.sh agent.example.com` (the phones' big layers are cached: a code change rebuilds in a minute) |
| Restart | `docker compose -f compose.server.yml restart mobile-agent` (Android gets 60 s to shut down) |
| Stop | `docker compose -f compose.server.yml down` (data kept; `down -v` deletes the data volume, phones included) |
| Back up | stop, then `docker run --rm -v mobile-agent_mobile-agent-data:/d -v $PWD:/b debian tar czf /b/mobile-agent-data.tgz -C /d .` (the vault key is in it: keep the backup private) |
| Reset LineageOS to a new phone | stop the app, then `docker run --rm -v mobile-agent_mobile-agent-data:/d debian rm -rf /d/lineage`, start, set it up again |
| Spend on the Muse API | `docker compose -f compose.server.yml exec mobile-agent python -m agent.spend` |

## Security

- Only ports 80 and 443 are open; port 80 only redirects to HTTPS. The app is not published on its own port.
- Every API call needs the token; the sign-in link carries it after `#`, which browsers never send to a server or put in logs.
- The container runs as a normal user (uid 10001) with access to `/dev/kvm` only through the kvm group; it has no other host devices and no Docker socket.
- The emulator image holds Google's software under Google's terms: do not push `mobile-agent:server` to a public registry.

## Troubleshooting

| Symptom | Cause, fix |
|---|---|
| `server-check.sh`: no /dev/kvm, Xen | The instance type has no nested virtualization (t2, m5, ...). Use one from the table above with it switched on. |
| Container exits: "the phones cannot start" | `/dev/kvm` missing in the container or not readable by the app user: deploy with `scripts/server-deploy.sh` (it sets `KVM_GID`). `ALLOW_NO_KVM=1` in `.env` starts the web app without phones. |
| `https://` does not answer | DNS not pointing here yet, or ports 80/443 closed in the cloud firewall: `docker compose -f compose.server.yml logs https` names the reason Let's Encrypt gave. |
| The emulator boots slowly or the screen is slow | It renders in software on a server (no GPU). 4+ vCPUs help; the first boot takes 2 to 5 minutes, later wakes from sleep take seconds. |
| LineageOS live view stays black | Wait a minute on the first boot; if it stays black, see `data/lineage/serial.log` in the volume and run the self-test. |
