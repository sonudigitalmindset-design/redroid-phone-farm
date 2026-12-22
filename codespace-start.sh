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
export PHONES_MAX="${PHONES_MAX:-1}"
export PHONES_CPUS="${PHONES_CPUS:-2}"
export PHONES_MEM="${PHONES_MEM:-4g}"
# Plain ReDroid from Docker Hub. The GApps image is a local build and is not
# on Docker Hub, so it cannot be pulled inside a fresh Codespace.
export PHONES_IMAGE="${PHONES_IMAGE:-redroid/redroid:13.0.0-latest}"
export PHONES_BASE="${PHONES_BASE:-$PWD/.phones-state}"
# Optional: set PHONES_TOKEN in Codespaces secrets to lock the dashboard.
export PHONES_TOKEN="${PHONES_TOKEN:-}"

binder_ok=0
check_binder() {
  # 1) binderfs / device nodes already present?
  if [ -e /dev/binder ] || [ -e /dev/binderfs/binder ] || grep -q binder /proc/filesystems 2>/dev/null; then
    return 0
  fi
  # 2) module loadable? (Works on your own Ubuntu server; in a Codespace the
  #    container has no host kernel modules, so this normally fails.)
  if sudo modprobe binder_linux devices="binder,hwbinder,vndbinder" 2>/dev/null; then
    [ -e /dev/binder ] && return 0
    # binderfs mount fallback
    sudo mkdir -p /dev/binderfs 2>/dev/null
    sudo mount -t binder binder /dev/binderfs 2>/dev/null && return 0
  fi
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

[ "${1:-}" = "--check-only" ] && exit 0

if [ "$binder_ok" = 1 ]; then
  echo "== phone 1 =="
  mkdir -p data/phone1 .phones-state
  if ! docker image inspect "$PHONES_IMAGE" >/dev/null 2>&1; then
    docker pull "$PHONES_IMAGE" || { echo "ERROR: image pull failed"; exit 1; }
  fi
  if ! docker inspect redroid >/dev/null 2>&1; then
    docker run -d --privileged --restart unless-stopped \
      --cpus "$PHONES_CPUS" --memory "$PHONES_MEM" --shm-size 1g \
      --name redroid -v "$PWD/data/phone1:/data" \
      -p 127.0.0.1:5555:5555 "$PHONES_IMAGE" \
      androidboot.redroid_width=720 androidboot.redroid_height=1600 \
      androidboot.redroid_dpi=320 androidboot.redroid_gpu_mode=guest \
      androidboot.hardware=panther androidboot.bootloader=slider-1.2-9894658
    echo "phone container started; first boot ~1-2 min"
  else
    docker start redroid >/dev/null 2>&1 || true
    echo "phone container already exists"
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
