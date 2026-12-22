#!/usr/bin/env bash
# Sonu Phone Farm - one-command install on Ubuntu 22.04/24.04 (ARM64 or x86_64)
# Usage:  sudo bash install.sh [max_phones] [token] [cpus_per_phone] [ram_gb_per_phone]
# Example: sudo bash install.sh 10 'MyStrongToken@123' 2 4
# Bina args ke install time par puchega: kitne phone, kitne core, kitni RAM.
# Env override: PHONES_MAX / PHONES_CPUS / PHONES_MEM; chup-chaap install:
# PHONES_NONINTERACTIVE=1 sudo -E bash install.sh
# No token argument = dashboard open (anyone with link controls phones).
set -euo pipefail
TOKEN="${2:-}"
# Args/env override prompts ko skip karte hain.
[ -n "${1:-}" ] && PHONES_MAX="$1"
[ -n "${3:-}" ] && PHONES_CPUS="$3"
[ -n "${4:-}" ] && PHONES_MEM="$4"
IMAGE="${PHONES_IMAGE:-redroid/redroid:13.0.0_mindthegapps}"
HERE="$(cd "$(dirname "$0")" && pwd)"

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

ask_sizing 10 2 5
MAX_PHONES="$PHONES_MAX"

echo "== packages =="
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq docker.io adb ffmpeg redsocks curl >/dev/null
systemctl enable --now docker

echo "== binder kernel module (required by ReDroid) =="
if ! modprobe binder_linux devices="binder,hwbinder,vndbinder" 2>/dev/null; then
  echo "ERROR: binder_linux module not available in this kernel ($(uname -r))."
  echo "Use a kernel with CONFIG_ANDROID_BINDER_IPC (Ubuntu generic kernels have it;"
  echo "some cloud kernels need linux-modules-extra-\$(uname -r))."
  apt-get install -y -qq "linux-modules-extra-$(uname -r)" || true
  modprobe binder_linux devices="binder,hwbinder,vndbinder"
fi
modprobe ashmem_linux 2>/dev/null || true
cat > /etc/modules-load.d/redroid.conf <<'EOF'
binder_linux
ashmem_linux
EOF
cat > /etc/modprobe.d/redroid.conf <<'EOF'
options binder_linux devices=binder,hwbinder,vndbinder
EOF

echo "== image =="
if ! docker image inspect "$IMAGE" >/dev/null 2>&1; then
  if ! docker pull "$IMAGE"; then
    echo "GApps image not on Docker Hub (it is a local build). Building it:"
    echo "  git clone https://github.com/ayasa520/redroid-script"
    echo "  cd redroid-script && python3 redroid.py -a 13.0.0 -g"
    echo "Then re-run this installer. Or set PHONES_IMAGE=redroid/redroid:13.0.0-latest"
    echo "for plain Android without Google apps."
    exit 1
  fi
fi

echo "== dashboard =="
mkdir -p /opt/redroid-dashboard /opt/redroid/data /opt/redroid/phones
cp "$HERE/dashboard/server.py" "$HERE/dashboard/index.html" /opt/redroid-dashboard/
cat > /etc/systemd/system/phones-dashboard.service <<EOF
[Unit]
Description=Sonu Phone Farm dashboard
After=docker.service network.target
[Service]
Environment=PHONES_PORT=3400
Environment=PHONES_MAX=$MAX_PHONES
Environment=PHONES_CPUS=$PHONES_CPUS
Environment=PHONES_MEM=$PHONES_MEM
Environment=PHONES_TOKEN=$TOKEN
Environment=PHONES_IMAGE=$IMAGE
ExecStart=/usr/bin/python3 /opt/redroid-dashboard/server.py
Restart=always
User=root
[Install]
WantedBy=multi-user.target
EOF
systemctl daemon-reload
systemctl enable --now phones-dashboard

echo "== phone 1 =="
if ! docker inspect redroid >/dev/null 2>&1; then
  docker run -d --privileged --restart unless-stopped --cpus "$PHONES_CPUS" --memory "$PHONES_MEM" \
    --shm-size 1g --name redroid -v /opt/redroid/data:/data \
    -p 127.0.0.1:5555:5555 "$IMAGE" \
    androidboot.redroid_width=720 androidboot.redroid_height=1600 \
    androidboot.redroid_dpi=320 androidboot.redroid_gpu_mode=guest \
    androidboot.hardware=panther androidboot.bootloader=slider-1.2-9894658
fi

echo "== nginx snippet (optional, if nginx present) =="
if command -v nginx >/dev/null; then
  cat > /etc/nginx/snippets/phones.conf <<'EOF'
location = /phones { return 301 /phones/; }
location /phones/ {
    proxy_pass http://127.0.0.1:3400/;
    proxy_set_header Host $host;
    proxy_set_header X-Real-IP $remote_addr;
    client_max_body_size 300m;
}
EOF
  echo "Add 'include snippets/phones.conf;' inside your server block, then: nginx -t && systemctl reload nginx"
fi

sleep 3
curl -s -o /dev/null -w "dashboard local: %{http_code}\n" http://127.0.0.1:3400/ || true
echo "Done. Dashboard: http://<server-ip>:3400/  (or /phones/ via nginx)"
echo "First boot takes ~1 min. Then open dashboard -> Deep real device: Pixel 7."
[ -z "$TOKEN" ] && echo "WARNING: no token set - anyone with the link controls the phones."
