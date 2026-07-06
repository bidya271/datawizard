#!/bin/bash
set -e

# -----------------------------------------------------------------------------
# Bootstrap: Docker + clone repo + .env + docker compose up
# -----------------------------------------------------------------------------

export DEBIAN_FRONTEND=noninteractive
apt-get -qq update
apt-get -qq install -y ca-certificates curl git

# Docker
install -m 0755 -d /etc/apt/keyrings
curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
chmod a+r /etc/apt/keyrings/docker.asc
echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/ubuntu $(. /etc/os-release && echo "$VERSION_CODENAME") stable" > /etc/apt/sources.list.d/docker.list
apt-get -qq update
apt-get -qq install -y docker-ce docker-ce-cli docker-compose-plugin
usermod -aG docker ubuntu

# App directory
APP_DIR=/home/ubuntu/data_plumber
mkdir -p "$APP_DIR"
chown ubuntu:ubuntu "$APP_DIR"

# Clone (use HTTPS; for private repo use token in URL or attach deploy key later)
sudo -u ubuntu git clone --branch "${repo_branch}" --depth 1 "${repo_url}" "$APP_DIR" || true
if [ ! -f "$APP_DIR/docker-compose.yml" ]; then
  echo "Clone failed or repo missing docker-compose.yml. SSH in and fix (e.g. set repo_url)." > /home/ubuntu/DEPLOY_STATUS.txt
  exit 0
fi

# .env: create with OPENAI_API_KEY if provided (base64 to avoid shell escaping)
ENV_FILE="$APP_DIR/.env"
touch "$ENV_FILE"
chown ubuntu:ubuntu "$ENV_FILE"
if [ -n "${openai_api_key_b64}" ]; then
  echo "OPENAI_API_KEY=$(echo '${openai_api_key_b64}' | base64 -d)" >> "$ENV_FILE"
fi
if [ -n "${database_url_b64}" ]; then
  echo "DATABASE_URL=$(echo '${database_url_b64}' | base64 -d)" >> "$ENV_FILE"
fi

# Build and run as ubuntu (so docker socket works)
cd "$APP_DIR"
sudo -u ubuntu docker compose build
sudo -u ubuntu docker compose up -d

echo "Deploy finished. App: http://$(curl -s http://169.254.169.254/latest/meta-data/public-ipv4):8000" > /home/ubuntu/DEPLOY_STATUS.txt
chown ubuntu:ubuntu /home/ubuntu/DEPLOY_STATUS.txt
