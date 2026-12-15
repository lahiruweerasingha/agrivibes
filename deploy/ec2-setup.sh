#!/usr/bin/env bash
# One-time setup of a fresh Ubuntu 24.04 EC2 instance for AgriVibe (see docs/deployment.md).
#   curl -fsSL https://raw.githubusercontent.com/lahiruweerasingha/agrivibes/main/deploy/ec2-setup.sh | bash
# or copy this file to the server and run: bash ec2-setup.sh
set -euo pipefail

REPO_URL="${REPO_URL:-https://github.com/lahiruweerasingha/agrivibes.git}"
APP_DIR="${APP_DIR:-$HOME/agrivibes}"

echo "==> Installing Docker Engine and the Compose plugin"
sudo apt-get update -y
sudo apt-get install -y ca-certificates curl git
sudo install -m 0755 -d /etc/apt/keyrings
sudo curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
sudo chmod a+r /etc/apt/keyrings/docker.asc
echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] \
https://download.docker.com/linux/ubuntu $(. /etc/os-release && echo "$VERSION_CODENAME") stable" \
  | sudo tee /etc/apt/sources.list.d/docker.list > /dev/null
sudo apt-get update -y
sudo apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
sudo usermod -aG docker "$USER"

echo "==> Adding 2 GB of swap (image builds on a 4 GB instance)"
if ! swapon --show | grep -q /swapfile; then
  sudo fallocate -l 2G /swapfile && sudo chmod 600 /swapfile && sudo mkswap /swapfile && sudo swapon /swapfile
  echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab > /dev/null
fi

echo "==> Cloning $REPO_URL"
if [ ! -d "$APP_DIR/.git" ]; then git clone "$REPO_URL" "$APP_DIR"; fi

cat <<NEXT

Done. Next:
  1. Log out and back in (so your user can run docker without sudo).
  2. cd $APP_DIR && cp .env.example .env && nano .env   # paste the keys; never commit this file
  3. chmod 600 .env
  4. docker compose up -d --build
  5. bash deploy/check-production.sh
NEXT
