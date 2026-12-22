# Sonu Phone Farm — GitHub Codespaces

Try the dashboard in a Codespace. Read the blocker first — it decides
whether Android itself can boot there.

## ⚠️ The honest blocker: binder

ReDroid Android needs the **binder** kernel driver on the host kernel
(`binder_linux` module / binderfs). A Codespace is a container on GitHub's
shared host: you don't own that kernel and **cannot load kernel modules
into it**. On a normal Codespace binder is absent, so:

- ✅ Dashboard UI runs and is reachable on forwarded port **8080**
- ❌ Android phone will **not boot** (creating one fails at boot)
- ❌ No fallback: the Android SDK emulator needs `/dev/kvm`, which
  Codespaces also doesn't provide

`codespace-start.sh` checks binder first and prints this clearly instead of
failing mysteriously. It installs `kmod` if `modprobe` is missing, tries
`modprobe binder_linux devices=binder,hwbinder,vndbinder`, tries mounting
binderfs, and writes the exact failure reason to
`.phones-state/host-status.json`. The dashboard card then shows **NOT
CREATED** with that reason (not a silent "missing"), and its **Create +
Start** button retries the whole creation (binder → image pull → privileged
`docker run`) and shows the full error if it still fails. If GitHub ever
ships binder on the host, the same script/button will detect it and boot
the phone automatically.

> ⚠️ Open the Codespace from **this repo** (so its `.devcontainer` with
> docker-in-docker + privileged mode is used). Running `install.sh` inside
> some other repo's Codespace will not have kmod/docker setup and binder
> will still be absent — that path is for real Ubuntu servers only.

**Where it fully works:** your own Ubuntu server — `sudo bash install.sh`
(Ubuntu generic kernels include `binder_linux`; that path is tested, with
GApps + deep Pixel 7 identity + root).

## Steps

1. Push this folder to a GitHub repo (the `.devcontainer/` folder must be at
   the repo root, or in the folder you open as the Codespace root).
2. Repo → **Code → Codespaces → Create codespace**. Pick **4-core / 8 GB**
   or bigger if offered (2-core is tight for Android + Docker).
3. Wait for setup (`post-create.sh` installs adb/ffmpeg/redsocks;
   docker-in-docker feature provides Docker).
4. In the terminal:
   ```bash
   bash codespace-start.sh
   ```
   Start time par puchega: kitne phone, kitne CPU core, kitni RAM GB me
   (Enter = default 1 / 2 / 4). Env `PHONES_MAX`/`PHONES_CPUS`/`PHONES_MEM`
   set ho ya `PHONES_NONINTERACTIVE=1` ho to prompt nahi aayega.
   It reports kernel/docker/binder status, starts the phone **only if
   binder exists**, and starts the dashboard on port 8080.
5. Open the **Ports** tab → port **8080** → globe icon. That's the
   dashboard. Keep visibility **Private** — with no token, anyone holding
   the link controls the phone.

## Config in Codespaces

Set in `.devcontainer/devcontainer.json` (`containerEnv`) or as Codespaces
secrets / terminal env before starting:

| Var | Codespaces default | Meaning |
|---|---|---|
| `PHONES_BIND` | `0.0.0.0` | Dashboard bind (needed for port forwarding) |
| `PHONES_PORT` | `8080` | Forwarded dashboard port |
| `PHONES_MAX` | `1` | Max phones (Codespace RAM is small) |
| `PHONES_CPUS` / `PHONES_MEM` | `2` / `4g` | Per-phone limits |
| `PHONES_IMAGE` | `redroid/redroid:13.0.0-latest` | Plain Android from Docker Hub |
| `PHONES_TOKEN` | empty | Set as a Codespaces secret to lock the dashboard |

Notes:

- **No GApps in Codespaces:** the MindTheGapps image is a local build, not
  on Docker Hub, so a fresh Codespace pulls plain ReDroid. Build GApps with
  redroid-script if binder ever works, or use your server build.
- Codespaces storage is ephemeral-ish: phone data in `data/phone1/` and
  dashboard state in `.phones-state/` die with the Codespace. Don't keep
  important logins there.
- ADB (5555) stays bound to localhost inside the Codespace — never forward
  it publicly.
- Codespaces bills by core-hours; stop the Codespace when done
  (github.com/codespaces → ⋯ → Stop).

## Files added for Codespaces

- `.devcontainer/devcontainer.json` — docker-in-docker feature, port 8080
  forwarding, 4-core/8 GB host request, post-create/start hooks
- `.devcontainer/post-create.sh` — installs adb, ffmpeg, redsocks
- `codespace-start.sh` — binder/docker/kvm detection with clear blocker
  report, phone start (only when binder exists), dashboard on 0.0.0.0:8080
- `dashboard/server.py` — now honours `PHONES_BIND` (default `127.0.0.1`
  on servers, `0.0.0.0` in Codespaces) and `PHONES_PORT`
