# Sonu Phone Farm — ReDroid dashboard

Android phones on your own server (ReDroid in Docker), controlled from a web
dashboard: live screens, tap/swipe/key/text, broadcast to all phones at once,
root, per-phone proxy (HTTP / SOCKS5), APK install, and a deep real-device
identity profile.

## Quick start (Ubuntu 22.04/24.04, ARM64 or x86_64)

```bash
unzip redroid-phone-farm.zip && cd redroid-phone-farm
sudo bash install.sh
```

Install time par script puchega — kitne phone, har phone ko kitne CPU core
(`PHONES_CPUS`), kitni RAM GB me (`PHONES_MEM`). Enter = default
(10 phone / 2 core / 5 GB). Bina prompt chalana ho to args ya env do:

```bash
sudo bash install.sh 10 'MyStrongToken@123' 2 4   # phones token cores ramGB
PHONES_MAX=3 PHONES_CPUS=2 PHONES_MEM=4 PHONES_NONINTERACTIVE=1 sudo -E bash install.sh
```

Then open `http://<server-ip>:3400/` (or `/phones/` if you add the nginx
snippet the installer writes). First Android boot takes ~1 minute.

No token argument = dashboard open to anyone with the link. On a public
server always set a token, and put it behind HTTPS (domain + certbot) when
you can. ADB ports are bound to localhost only — never expose them.

## Requirements

- Docker, and the **binder kernel module**: `modprobe binder_linux
  devices="binder,hwbinder,vndbinder"`. Ubuntu generic kernels include it;
  the installer loads it and persists it across reboot. If your cloud kernel
  lacks it, install `linux-modules-extra-$(uname -r)` or use a generic kernel.
- RAM: ~1 GB per idle phone, budget 2 GB per active phone. CPU: 2 cores per
  busy phone is comfortable. 10 phones ≈ 16+ GB RAM / 8+ cores recommended.
- Disk: ~4 GB image + per-phone data (grows with apps).
- ARM64 server = ARM apps run natively (best). x86_64 works too, but
  ARM-only apps need a native-bridge ReDroid image.

## Google apps (GApps)

Default image `redroid/redroid:13.0.0_mindthegapps` is a local build (not on
Docker Hub). On a new server either copy the image over
(`docker save | ssh docker load`) or build it:

```bash
git clone https://github.com/ayasa520/redroid-script
cd redroid-script && python3 redroid.py -a 13.0.0 -g
```

Or run without Google apps: `PHONES_IMAGE=redroid/redroid:13.0.0-latest sudo bash install.sh`.

## Deep device identity (Pixel 7 profile)

Dashboard → phone → **Deep real device: Pixel 7**. Applies a consistent
real-device profile and restarts the phone:

- Model/brand/manufacturer/device/name/board: Pixel 7 / google / Google /
  panther — in **every** partition variant (system, vendor, product, odm,
  system_ext, vendor_dlkm), so no partition still says "redroid"
- Fingerprint `google/panther/panther:13/TQ3A.230805.001/10316531:user/release-keys`
  with matching build id, display id, description, flavor, type=user,
  tags=release-keys, security patch 2023-08-05 (Pixel 7 shipped on Android 13,
  so everything agrees with the Android 13 image)
- SoC: Tensor G2 / gs201, bootloader `slider-1.2-9894658`, first API level 33
- Generated once and persisted per phone: serial number, Android ID,
  MAC address (Google OUI), timezone Asia/Kolkata, locale en-IN,
  device/Bluetooth name "Pixel 7"
- Screen 720×1600 @320dpi (Pixel 7 aspect ratio, lighter than 1080×2400)
- Identity survives restart (dashboard re-applies runtime settings on
  start/restart; build.prop edits survive container restart, and new phones
  created from the dashboard get the deep profile automatically)

### Honest limits — read this

- **IMEI**: ReDroid has no modem. IMEI reads empty/emulator value and cannot
  be truly changed. Apps that require a real IMEI/SIM will know.
- **Play Integrity / SafetyNet**: fails (uncertified, test-key lineage).
  Banking and some games will refuse. This is true of every emulator.
- **Sensors/camera/GPS**: no real sensors (`No Sensors on the device`),
  camera is virtual/none, location is not real GPS.
- A few props are hardcoded by ReDroid init and cannot be overridden:
  `ro.hardware=redroid`, `ro.boot.redroid_*`, `ro.hardware.gralloc=redroid`,
  GPU renderer ANGLE/SwiftShader. Deep-checking apps can still spot these.
- CPU info (`/proc/cpuinfo`) shows the host server CPU, not Tensor G2.

In short: identity looks like a real Pixel 7 to normal apps and casual
checks; it will not pass hardware attestation. No emulator does.

## Real mode (battery / GPS / carrier / settings)

Dashboard → phone → **Real mode**. Everything below is applied live and
re-applied after every restart (persisted in `state.json` profile):

- **Battery**: present, charging (AC), level with live drift (+1 per ~90 s
  while charging, discharge after 100, recharge at 18), temperature
  28.8–31.8 °C jitter, charge counter for a ~4350 mAh cell. Health/voltage
  cannot be set on this build (`dumpsys battery set` rejects them).
- **GPS location**: test provider at profile lat/lon (default New Delhi
  28.6139, 77.2090), accuracy 5–14 m, position jitters ~10 m on drift.
  Apps see a real fix; the `mock` flag is visible to deep checks.
- **Carrier/network**: Jio (405863) operator + SIM props, LTE network type,
  mobile data on, preferred network mode, Wi-Fi on, Bluetooth name/MAC
  (Bluetooth radio stays off — the simulated HAL crash-loops when on),
  NFC on, airplane mode off.
- **Display/sound**: brightness 160 manual, volume music 10/15, ring/
  notification/alarm volumes, font scale 1.0, 12-hour clock, dd/MM/yyyy.
- **Build props**: verified-boot green/locked, warranty bit 0, OEM unlock
  off, ringtone/notification/alarm names, sensor/camera feature props.
  Do NOT set `ro.hardware.egl=mali` (no Mali lib — SurfaceFlinger
  crash-loops; real driver here is `angle`/`pastel`), do NOT set
  `persist.sys.usb.config=mtp,adb` (adbd never auto-starts; use `adb`),
  and keep `ro.adb.secure=0`/`ro.debuggable=1` or ADB goes unauthorized.
- **Still not real**: sensors list is empty, camera count 0, no modem/IMEI,
  signal strength null — no HAL exists for these in ReDroid.

## Speed tuning included

- Animation scales set to 0 (window/transition/animator)
- Screen stream as JPEG (~25 KB) instead of PNG (~670 KB), 0.4 s cache,
  full-control refresh 800 ms, thumbnails 2 s
- Per-phone CPU/memory limits (`PHONES_CPUS`, `PHONES_MEM`), 1 GB shm
- Larger Dalvik heap (768 MB / growth limit 384 MB)
- GPU mode `guest` (SwiftShader/ANGLE — no host GPU needed)

## Config (environment)

| Var | Default | Meaning |
|---|---|---|
| `PHONES_TOKEN` | empty | Dashboard token; empty = open |
| `PHONES_MAX` | 10 | Max phones |
| `PHONES_PORT` | 3400 | Dashboard port (localhost) |
| `PHONES_CPUS` | 2 | CPU limit per phone |
| `PHONES_MEM` | 5g | Memory limit per phone |
| `PHONES_IMAGE` | mindthegapps | ReDroid image |

## Files

- `install.sh` — one-command install (tested path, systemd on host)
- `docker-compose.yml` — phone container + dashboard alternative
- `dashboard/server.py`, `dashboard/index.html` — dashboard (Python stdlib only)
- `.env.example` — config template

Phone data lives in `/opt/redroid/data` (phone 1) and `/opt/redroid/phones/<id>/data`.
Back those up to move phones to another server; identity (serial/Android
ID/MAC) is in `/opt/redroid-dashboard/state.json`.

## GitHub Codespaces

See `README-CODESPACES.md`. Short version: `.devcontainer/` + `bash
codespace-start.sh` gives you the dashboard on forwarded port 8080, but
Android itself almost certainly will not boot there — Codespaces cannot
provide the binder kernel driver ReDroid needs. The start script detects
this and reports it plainly. Use your own Ubuntu server for real phones.
