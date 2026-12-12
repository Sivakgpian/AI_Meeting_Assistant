#!/usr/bin/env bash
# MeetMind developer setup for WSL2 Ubuntu (24.04 / 26.04). Run as root:
#   wsl -u root -e bash /mnt/d/AI_Meeting_Assistant/infra/scripts/wsl-setup.sh
# Installs: Docker Engine + Compose v2, ffmpeg, Node.js + pnpm, NVIDIA Container Toolkit.
# Idempotent: safe to re-run.
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive
DEV_USER="${SUDO_USER:-${DEV_USER:-korra}}"

echo "== apt packages"
apt-get update -qq
apt-get install -y -qq docker.io docker-compose-v2 ffmpeg nodejs npm git build-essential gnupg ca-certificates curl >/dev/null
id -nG "$DEV_USER" | grep -qw docker || usermod -aG docker "$DEV_USER"

echo "== nvidia-container-toolkit"
curl -fsSL https://nvidia.github.io/libnvidia-container/gpgkey | gpg --dearmor --yes -o /usr/share/keyrings/nvidia-container-toolkit-keyring.gpg
curl -fsSL https://nvidia.github.io/libnvidia-container/stable/deb/nvidia-container-toolkit.list \
  | sed 's#deb https://#deb [signed-by=/usr/share/keyrings/nvidia-container-toolkit-keyring.gpg] https://#g' \
  > /etc/apt/sources.list.d/nvidia-container-toolkit.list
apt-get update -qq
apt-get install -y -qq nvidia-container-toolkit >/dev/null
nvidia-ctk runtime configure --runtime=docker >/dev/null

echo "== docker service"
systemctl enable docker >/dev/null 2>&1 || true
systemctl restart docker
sleep 2

echo "== pnpm"
command -v pnpm >/dev/null 2>&1 || npm install -g pnpm >/dev/null 2>&1

echo "== versions"
docker --version
docker compose version
ffmpeg -version | head -1
node --version
pnpm --version
nvidia-ctk --version | head -1
echo
echo "Setup complete. Open a NEW WSL shell (or run 'newgrp docker') so the docker group applies."
echo "Then verify GPU passthrough: docker run --rm --gpus all nvidia/cuda:12.8.1-base-ubuntu22.04 nvidia-smi"
