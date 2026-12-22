#!/usr/bin/env bash
# Sonu Phone Farm — GitHub Codespaces starter.
# Usage:  bash codespace-start.sh            # check + start phone (if possible) + dashboard on :8080
#         bash codespace-start.sh --check-only
#
# HOW IT WORKS: ReDroid needs the Android "binder" kernel driver on the HOST
# kernel. A Codespace is a container on GitHub's shared host — you do not own
# that kernel and cannot load modules into it, and binder is absent there.
# BUT Codespaces DO expose /dev/kvm (verified 22 Dec 2026, kernel
# 6.8.0-1073-azure, 4 core / 15 GB). So: binder hai to ReDroid, binder nahi
# lekin /dev/kvm hai to Google Android emulator (budtmo/docker-android)
# KVM acceleration ke saath — ADB port wahi 5555, dashboard screen/control
# bilkul same. Emulator pehli baar image pull ~2-3 GB (5-10 min), boot
# 2-5 min. Dono na ho to script saaf blocker batata hai.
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
# KVM emulator fallback (binder na ho tab). PHONES_BACKEND=emulator force
# kar sakte ho, =redroid force ReDroid, default auto.
export PHONES_BACKEND="${PHONES_BACKEND:-auto}"
export PHONES_EMU_IMAGE="${PHONES_EMU_IMAGE:-budtmo/docker-android:emulator_13.0}"
export PHONES_EMU_DEVICE="${PHONES_EMU_DEVICE:-Samsung Galaxy S10}"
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
MODE="none"   # redroid | emulator | none — neeche decide hota hai
write_host_status() { # dashboard padhta hai taaki 'missing' ki wajah dikhe
  mkdir -p "$PHONES_BASE"
  python3 - "$PHONES_BASE/host-status.json" "$binder_ok" "$BINDER_REASON" "$MODE" <<'PYEOF' 2>/dev/null || true
import json, os, platform, sys
json.dump({"binder_ok": sys.argv[2] == "1", "reason": sys.argv[3],
           "backend": sys.argv[4], "kvm": os.path.exists("/dev/kvm"),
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
  echo "binder : OK — ReDroid Android can boot here"
else
  echo "binder : MISSING (Codespace me expected hai)"
fi

# Backend decide karo: binder -> ReDroid, warna /dev/kvm -> emulator.
if [ "$PHONES_BACKEND" = "emulator" ]; then
  MODE="emulator"
elif [ "$PHONES_BACKEND" = "redroid" ]; then
  MODE="redroid"
elif [ "$binder_ok" = 1 ]; then
  MODE="redroid"
elif [ -e /dev/kvm ]; then
  MODE="emulator"
else
  MODE="none"
fi
echo "backend: $MODE"

if [ "$MODE" = "emulator" ]; then
  cat <<'EOF'

  ============================================================
  KVM EMULATOR MODE: binder nahi hai, lekin /dev/kvm hai —
  Google Android emulator KVM acceleration se chalega.
  Pehli baar image download ~2-3 GB (5-10 min), phir boot
  2-5 min. Dashboard screen/control same rahega (ADB 5555).
  Emulator ReDroid se slow hota hai aur deep device identity /
  root wale feature isme nahi hain — wo server wale ReDroid par
  hi milenge. Codespace band karne par phone data ja sakta hai.
  ============================================================
EOF
elif [ "$MODE" = "none" ]; then
  echo "reason : $BINDER_REASON"
  cat <<'EOF'

  ============================================================
  BLOCKER: na binder hai, na /dev/kvm — Android yahan boot
  nahi ho sakta. Dashboard UI phir bhi chalega (port 8080).
  Phone chalane ke liye apne Ubuntu server par:
    sudo bash install.sh
  ============================================================
EOF
fi

write_host_status
[ "${1:-}" = "--check-only" ] && exit 0

if [ "$MODE" != "none" ]; then
  echo "== phone 1 ($MODE) =="
  mkdir -p data/phone1 .phones-state
  if ! ensure_docker; then
    BINDER_REASON="Docker daemon start nahi hua is Codespace me (docker-in-docker feature chahiye — repo ko uske apne .devcontainer se kholo). Detail: /tmp/phones-dockerd.log"
    echo "ERROR: $BINDER_REASON"; write_host_status
  elif docker inspect redroid >/dev/null 2>&1; then
    docker start redroid >/dev/null 2>&1 || true
    echo "phone container already exists"
  elif [ "$MODE" = "emulator" ]; then
    if ! docker image inspect "$PHONES_EMU_IMAGE" >/dev/null 2>&1; then
      echo "emulator image download ho raha hai (~2-3 GB, 5-10 min lag sakta hai)..."
      docker pull "$PHONES_EMU_IMAGE" || { echo "ERROR: emulator image pull failed"; exit 1; }
    fi
    # Codespaces docker-in-docker me docker-proxy binary missing ho sakta hai
    # ("failed to start userland proxy ... docker-proxy: no such file") — tab
    # -p port publish fail hota hai. Host network me ADB 5555 / noVNC 6080
    # seedha bind hote hain, proxy chahiye hi nahi.
    EMU_NET=(-p 127.0.0.1:5555:5555 -p 127.0.0.1:6080:6080)
    if [ ! -e /usr/libexec/docker/docker-proxy ] && [ ! -e /usr/bin/docker-proxy ]; then
      echo "docker-proxy missing hai — host network use kar raha hoon (ADB 5555, noVNC 6080 direct)"
      EMU_NET=(--network host)
    fi
    emu_run() {
      docker run -d --privileged --device /dev/kvm --restart unless-stopped \
        --cpus "$PHONES_CPUS" --memory "$PHONES_MEM" \
        --name redroid \
        -e EMULATOR_DEVICE="$PHONES_EMU_DEVICE" -e WEB_VNC=true \
        "${EMU_NET[@]}" "$PHONES_EMU_IMAGE"
    }
    EMU_OUT="$(emu_run 2>&1)"; EMU_RC=$?
    if [ $EMU_RC -ne 0 ] && printf '%s' "$EMU_OUT" | grep -q docker-proxy; then
      echo "port publish docker-proxy se fail hua — host network se dobara try kar raha hoon"
      docker rm -f redroid >/dev/null 2>&1 || true
      EMU_NET=(--network host)
      EMU_OUT="$(emu_run 2>&1)"; EMU_RC=$?
    fi
    [ -n "$EMU_OUT" ] && printf '%s\n' "$EMU_OUT"
    if [ $EMU_RC -eq 0 ]; then
      echo "emulator phone created; boot 2-5 min — dashboard par screen aati rahegi"
      echo "noVNC screen (optional): Ports tab me 6080 forward karke kholo"
    else
      BINDER_REASON="Emulator container create fail hua (docker run error upar dekho). Dashboard me Create + Start dabane par dobara try hoga aur error wahi dikhega."
      echo "ERROR: $BINDER_REASON"; write_host_status
    fi
  else
    if ! docker image inspect "$PHONES_IMAGE" >/dev/null 2>&1; then
      docker pull "$PHONES_IMAGE" || { echo "ERROR: image pull failed"; exit 1; }
    fi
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
  fi
fi

echo "== dashboard on ${PHONES_BIND}:${PHONES_PORT} =="
mkdir -p "$PHONES_BASE"
# Seed dashboard state so Phone 1 points at the workspace data dir.
# Emulator screen Galaxy S10 profile ki hai (1440x3040) — tap mapping ke
# liye width/height asal screen jitna hona chahiye.
if [ "$MODE" = "emulator" ]; then PHONE_W=1440; PHONE_H=3040; else PHONE_W=720; PHONE_H=1600; fi
if [ ! -f "$PHONES_BASE/state.json" ]; then
  cat > "$PHONES_BASE/state.json" <<EOF
{"instances": [{"id": 1, "name": "Phone 1", "container": "redroid", "adb_port": 5555,
  "data": "$PWD/data/phone1", "width": $PHONE_W, "height": $PHONE_H, "dpi": 320,
  "backend": "$MODE", "profile": {}, "proxy": {"type": "none"}}], "next_id": 2}
EOF
elif [ "$MODE" = "emulator" ]; then
  # Purana state (binder wale time ka) hai to backend/size theek kar do,
  # warna tap aadhe coordinates par lagega.
  python3 - "$PHONES_BASE/state.json" <<'PYEOF' 2>/dev/null || true
import json, sys
s = json.load(open(sys.argv[1]))
for i in s.get("instances", []):
    if i.get("id") == 1 and i.get("backend") != "emulator":
        i["backend"] = "emulator"; i["width"] = 1440; i["height"] = 3040
        i.pop("last_error", None)
json.dump(s, open(sys.argv[1], "w"), indent=1)
PYEOF
fi
export PHONES_BACKEND="$MODE"
# Purana dashboard chal raha ho to restart karo — naya backend code/env
# (emulator mode) usi me load hoga, warna purana 'missing' hi dikhega.
pkill -f "dashboard/server.py" 2>/dev/null && sleep 1
if curl -s -o /dev/null --max-time 2 "http://127.0.0.1:${PHONES_PORT}/"; then
  echo "dashboard already running (restart nahi ho paya)"
else
  nohup python3 dashboard/server.py > .phones-state/dashboard.log 2>&1 &
  sleep 2
  curl -s -o /dev/null -w "dashboard local: %{http_code}\n" "http://127.0.0.1:${PHONES_PORT}/" || \
    echo "dashboard did not answer yet — see .phones-state/dashboard.log"
fi
[ -z "$PHONES_TOKEN" ] && echo "WARNING: no PHONES_TOKEN set — anyone with the forwarded-port link controls the phone. Keep port visibility Private."
echo "Open the Ports tab -> port ${PHONES_PORT} -> globe icon for the dashboard."
