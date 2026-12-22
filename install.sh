#!/usr/bin/env bash
# Sonu Phone Farm - one-command install on Ubuntu 22.04/24.04 (ARM64 or x86_64)
# Usage:  sudo bash install.sh [max_phones] [token]
# Example: sudo bash install.sh 10 'MyStrongToken@123'
# No token argument = dashboard open (anyone with link controls phones).
set -euo pipefail
MAX_PHONES="${1:-10}"
TOKEN="${2:-}"
IMAGE="${PHONES_IMAGE:-redroid/redroid:13.0.0_mindthegapps}"
HERE="$(cd "$(dirname "$0")" && pwd)"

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
  docker run -d --privileged --restart unless-stopped --cpus 2 --memory 5g \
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
