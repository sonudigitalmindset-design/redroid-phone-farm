#!/usr/bin/env bash
# Sonu Phone Farm — GitHub Codespaces starter.
# Usage:  bash codespace-start.sh            # check + start phone (if possible) + dashboard on :8080
#         bash codespace-start.sh --check-only
#
# HONEST BLOCKER, up front: ReDroid needs the Android "binder" kernel driver
# on the HOST kernel. A Codespace is a container on GitHub's shared host —
# you do not own that kernel and cannot load modules into it. If binder is
# absent (the usual case on Codespaces), Android CANNOT boot here, no matter
# what Docker flags we pass. This script detects that and says so plainly
# instead of pretending. The dashboard still starts so you can see the UI.
set -uo pipefail
cd "$(dirname "$0")"

export PHONES_BIND="${PHONES_BIND:-0.0.0.0}"
export PHONES_PORT="${PHONES_PORT:-8080}"
# Sizing install/start time par pucha jayega (defaults: 1 phone, 2 core, 4 GB).
# Env PHONES_MAX/PHONES_CPUS/PHONES_MEM set ho to prompt skip; bina prompt
# chalana ho to PHONES_NONINTERACTIVE=1.
# Plain ReDroid from Docker Hub. The GApps image is a local build and is not
# on Docker Hub, so it cannot be pulled inside a fresh Codespace.
export PHONES_IMAGE="${PHONES_IMAGE:-redroid/redroid:13.0.0-latest}"
export PHONES_BASE="${PHONES_BASE:-$PWD/.phones-state}"
export PHONES_DATA_BASE="${PHONES_DATA_BASE:-$PWD/data/phones}"
# Optional: set PHONES_TOKEN in Codespaces secrets to lock the dashboard.
export PHONES_TOKEN="${PHONES_TOKEN:-}"


# --- interactive sizing: phone count, CPU cores, RAM per phone ---
# Override without prompts: env PHONES_MAX / PHONES_CPUS / PHONES_MEM,
# install.sh args, or PHONES_NONINTERACTIVE=1. PHONES_ASK=1 forces prompts
# even when stdin is piped (used for testing). PHONES_DRY_RUN=1 prints the
# chosen config and exits before installing anything.
ask_value() { # $1 label, $2 default, $3 current(override or empty)
  local label="$1" def="$2" cur="$3" ans=""
  if [ -n "$cur" ]; then printf '%s' "$cur"; return; fi
  if [ "${PHONES_NONINTERACTIVE:-0}" = "1" ] || { [ ! -t 0 ] && [ "${PHONES_ASK:-0}" != "1" ]; }; then
    printf '%s' "$def"; return
  fi
  printf '%s [%s]: ' "$label" "$def" >&2
  IFS= read -r ans || ans=""
  ans="$(printf '%s' "$ans" | tr -d '[:space:]')"
  printf '%s' "${ans:-$def}"
}
valid_count() { case "$1" in ''|*[!0-9]*) return 1;; *) [ "$1" -ge 1 ];; esac; }
valid_cpus() { printf '%s' "$1" | grep -Eq '^[0-9]+(\.[0-9]+)?$' && [ "$1" != "0" ] && [ "$1" != "0.0" ]; }
norm_mem() { # 4 -> 4g ; 4g/4096m kept ; invalid -> empty
  case "$1" in
    *[!0-9.]*g|*[!0-9.]*m) printf '' ;;
    *g|*m) printf '%s' "$1" | grep -Eq '^[0-9]+(\.[0-9]+)?[gm]$' && printf '%s' "$1" || printf '' ;;
    *) printf '%s' "$1" | grep -Eq '^[0-9]+(\.[0-9]+)?$' && printf '%sg' "$1" || printf '' ;;
  esac
}
ask_sizing() { # $1 default phones, $2 default cpus, $3 default mem
  local host_cores host_ram
  host_cores="$(nproc 2>/dev/null || echo '?')"
  host_ram="$(free -g 2>/dev/null | awk '/^Mem:/{print $2}')"
  echo "== phone sizing (host: ${host_cores} cores, ${host_ram:-?} GB RAM) ==" >&2
  echo "Enter dabao = default. RAM sirf number me do (GB), jaise 4" >&2
  while :; do
    PHONES_MAX="$(ask_value 'Kitne phone (max)' "$1" "${PHONES_MAX:-}")"
    valid_count "$PHONES_MAX" && break
    echo "Galat value: phone count 1 ya usse zyada number do." >&2; PHONES_MAX=""
  done
  while :; do
    PHONES_CPUS="$(ask_value 'Har phone ko kitne CPU core (PHONES_CPUS)' "$2" "${PHONES_CPUS:-}")"
    valid_cpus "$PHONES_CPUS" && break
    echo "Galat value: core number do, jaise 2 ya 1.5" >&2; PHONES_CPUS=""
  done
  while :; do
    local raw_mem
    raw_mem="$(ask_value 'Har phone ko kitni RAM GB me (PHONES_MEM)' "$3" "${PHONES_MEM:-}")"
    PHONES_MEM="$(norm_mem "$raw_mem")"
    [ -n "$PHONES_MEM" ] && break
    echo "Galat value: RAM GB me number do, jaise 4" >&2; PHONES_MEM=""
  done
  export PHONES_MAX PHONES_CPUS PHONES_MEM
  echo "Config: phones=$PHONES_MAX cpus_per_phone=$PHONES_CPUS ram_per_phone=$PHONES_MEM" >&2
  if [ "${PHONES_DRY_RUN:-0}" = "1" ]; then
    echo "PHONES_MAX=$PHONES_MAX PHONES_CPUS=$PHONES_CPUS PHONES_MEM=$PHONES_MEM"
    exit 0
  fi
}

ask_sizing 1 2 4

binder_ok=0
BINDER_REASON=""
binder_present() {
  [ -e /dev/binder ] || [ -e /dev/binderfs/binder ]
}
mount_binderfs() {
  # binderfs is in /proc/filesystems when the driver is built into the host
  # kernel; mounting it creates the binder/hwbinder/vndbinder device nodes.
  grep -qw binder /proc/filesystems 2>/dev/null || return 1
  sudo mkdir -p /dev/binderfs 2>/dev/null
  if ! mountpoint -q /dev/binderfs 2>/dev/null; then
    sudo mount -t binder binder /dev/binderfs 2>/dev/null || return 1
  fi
  binder_present
}
check_binder() {
  local err=""
  # 1) device nodes already present?
  binder_present && return 0
  # 2) binderfs built into host kernel? mount it.
  mount_binderfs && return 0
  # 3) modprobe missing (plain Codespace without our devcontainer)? install kmod.
  if ! command -v modprobe >/dev/null 2>&1; then
    echo "modprobe not found — installing kmod..."
    sudo apt-get update -qq && \
      sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -qq kmod >/dev/null 2>&1
  fi
  # 4) module loadable? Works on your own Ubuntu server. In a Codespace the
  #    container shares GitHub's host kernel and has no matching modules in
  #    /lib/modules, so this normally fails — capture WHY for the dashboard.
  if command -v modprobe >/dev/null 2>&1; then
    err="$(sudo modprobe binder_linux devices="binder,hwbinder,vndbinder" 2>&1)"
    binder_present && return 0
    mount_binderfs && return 0
    BINDER_REASON="binder_linux module load nahi hua kernel $(uname -r) par: ${err:-unknown error}. Codespace GitHub ke shared host kernel par chalta hai — usme binder driver nahi hai aur container se kernel module load nahi ho sakta. Android yahan boot nahi hoga; apne Ubuntu server par sudo bash install.sh chalao."
  else
    BINDER_REASON="modprobe (kmod) install nahi ho paya aur binder device bhi nahi hai kernel $(uname -r) par. Android Codespace me boot nahi hoga; apne Ubuntu server par sudo bash install.sh chalao."
  fi
  return 1
}
write_host_status() { # dashboard padhta hai taaki 'missing' ki wajah dikhe
  mkdir -p "$PHONES_BASE"
  python3 - "$PHONES_BASE/host-status.json" "$binder_ok" "$BINDER_REASON" <<'PYEOF' 2>/dev/null || true
import json, platform, sys
json.dump({"binder_ok": sys.argv[2] == "1", "reason": sys.argv[3],
           "kernel": platform.release()}, open(sys.argv[1], "w"))
PYEOF
}
ensure_docker() {
  docker info >/dev/null 2>&1 && return 0
  echo "docker daemon nahi chal raha — start karne ki koshish..."
  sudo service docker start >/dev/null 2>&1 || \
    sudo dockerd >/tmp/phones-dockerd.log 2>&1 &
  for _ in 1 2 3 4 5 6 7 8 9 10; do
    docker info >/dev/null 2>&1 && return 0
    sleep 2
  done
  return 1
}

echo "== environment =="
echo "kernel : $(uname -r)  ($(uname -m))"
echo "docker : $(docker --version 2>/dev/null || echo 'NOT AVAILABLE')"
echo "kvm    : $([ -e /dev/kvm ] && echo present || echo absent)"
echo "ram    : $(free -h | awk '/^Mem:/{print $2" total, "$7" available"}')"

if check_binder; then
  binder_ok=1
  echo "binder : OK — Android can boot here"
else
  echo "binder : MISSING"
  echo "reason : $BINDER_REASON"
  cat <<'EOF'

  ============================================================
  BLOCKER: binder kernel driver not available in this Codespace.
  ReDroid (and Waydroid) Android CANNOT boot without it, and a
  Codespace cannot load kernel modules into GitHub's host kernel.
  This is a platform limit, not a bug in this package.

  What still works here:
    - The dashboard UI starts (port 8080) so you can inspect it.
    - Creating a phone will fail at Android boot — expected here.

  Where Android DOES boot:
    - Your own Ubuntu server (Oracle/any VPS): sudo bash install.sh
      Ubuntu generic kernels ship binder_linux; that path is tested.
    - A local Linux PC/VM where you control the kernel.

  No fallback emulator is bundled: the Android SDK emulator needs
  /dev/kvm, which Codespaces also does not provide.
  ============================================================
EOF
fi

write_host_status
[ "${1:-}" = "--check-only" ] && exit 0

if [ "$binder_ok" = 1 ]; then
  echo "== phone 1 =="
  mkdir -p data/phone1 .phones-state
  if ! ensure_docker; then
    BINDER_REASON="Docker daemon start nahi hua is Codespace me (docker-in-docker feature chahiye — repo ko uske apne .devcontainer se kholo). Detail: /tmp/phones-dockerd.log"
    echo "ERROR: $BINDER_REASON"; write_host_status
  else
    if ! docker image inspect "$PHONES_IMAGE" >/dev/null 2>&1; then
      docker pull "$PHONES_IMAGE" || { echo "ERROR: image pull failed"; exit 1; }
    fi
    if ! docker inspect redroid >/dev/null 2>&1; then
      if docker run -d --privileged --restart unless-stopped \
        --cpus "$PHONES_CPUS" --memory "$PHONES_MEM" --shm-size 1g \
        --name redroid -v "$PWD/data/phone1:/data" \
        -p 127.0.0.1:5555:5555 "$PHONES_IMAGE" \
        androidboot.redroid_width=720 androidboot.redroid_height=1600 \
        androidboot.redroid_dpi=320 androidboot.redroid_gpu_mode=guest \
        androidboot.hardware=panther androidboot.bootloader=slider-1.2-9894658; then
        echo "phone container created; first boot ~1-2 min"
      else
        BINDER_REASON="Phone container create fail hua (docker run error upar dekho). Dashboard me Start dabane par dobara try hoga aur error wahi dikhega."
        echo "ERROR: $BINDER_REASON"; write_host_status
      fi
    else
      docker start redroid >/dev/null 2>&1 || true
      echo "phone container already exists"
    fi
  fi
fi

echo "== dashboard on ${PHONES_BIND}:${PHONES_PORT} =="
mkdir -p "$PHONES_BASE"
# Seed dashboard state so Phone 1 points at the workspace data dir.
if [ ! -f "$PHONES_BASE/state.json" ]; then
  cat > "$PHONES_BASE/state.json" <<EOF
{"instances": [{"id": 1, "name": "Phone 1", "container": "redroid", "adb_port": 5555,
  "data": "$PWD/data/phone1", "width": 720, "height": 1600, "dpi": 320,
  "profile": {}, "proxy": {"type": "none"}}], "next_id": 2}
EOF
fi
if curl -s -o /dev/null --max-time 2 "http://127.0.0.1:${PHONES_PORT}/"; then
  echo "dashboard already running"
else
  nohup python3 dashboard/server.py > .phones-state/dashboard.log 2>&1 &
  sleep 2
  curl -s -o /dev/null -w "dashboard local: %{http_code}\n" "http://127.0.0.1:${PHONES_PORT}/" || \
    echo "dashboard did not answer yet — see .phones-state/dashboard.log"
fi
[ -z "$PHONES_TOKEN" ] && echo "WARNING: no PHONES_TOKEN set — anyone with the forwarded-port link controls the phone. Keep port visibility Private."
echo "Open the Ports tab -> port ${PHONES_PORT} -> globe icon for the dashboard."
