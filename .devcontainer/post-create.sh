#!/usr/bin/env bash
# Runs once when the Codespace is created. Installs dashboard host tools.
set -uo pipefail
export DEBIAN_FRONTEND=noninteractive
echo "== Phone Farm Codespaces setup =="
sudo apt-get update -qq
# adb = phone control, ffmpeg = screenshots, redsocks = SOCKS5 proxy option
sudo apt-get install -y -qq adb ffmpeg redsocks curl iproute2 kmod >/dev/null
mkdir -p .phones-state data/phone1
echo "docker: $(docker --version 2>/dev/null || echo 'NOT AVAILABLE')"
echo "kernel: $(uname -r)"
echo
echo "Next:  bash codespace-start.sh"
echo "Then open the forwarded port 8080 (Ports tab) for the dashboard."
