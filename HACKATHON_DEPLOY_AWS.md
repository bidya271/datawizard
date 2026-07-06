# Hackathon Fast Deploy (AWS EC2)

Fastest reliable path: one EC2 VM + Docker Compose + Caddy (auto HTTPS).

## 1) Create EC2

- Ubuntu 22.04
- Instance size: `t3.medium` (minimum) or `t3.large` (safer for heavy schema jobs)
- Security Group inbound:
  - `22` from your IP
  - `80` from `0.0.0.0/0`
  - `443` from `0.0.0.0/0`

## 2) Point domain to EC2

- Create A record in Route53 (or your DNS provider):
  - `demo.yourdomain.com -> <EC2 public IP>`

## 3) Server setup

```bash
sudo apt-get update
sudo apt-get install -y ca-certificates curl git

curl -fsSL https://get.docker.com | sh
sudo usermod -aG docker $USER
newgrp docker

docker --version
docker compose version
```

## 4) Pull project and configure env

```bash
git clone <your-repo-url> data_plumber
cd data_plumber

cp .env.hackathon.example .env.hackathon
# edit with OPENAI_API_KEY + DOMAIN
nano .env.hackathon
```

## 5) Launch

```bash
docker compose -f docker-compose.hackathon.yml up -d --build
docker compose -f docker-compose.hackathon.yml ps
docker compose -f docker-compose.hackathon.yml logs -f app
```

## 6) Verify

- Health: `https://<your-domain>/health`
- App: `https://<your-domain>/app`

## Persistence

- App data is persisted in Docker volume `data_plumber_data` mounted to `/data` in container.
- This stores your `.data` state across restarts.

## Useful commands

```bash
# restart
docker compose -f docker-compose.hackathon.yml restart

# pull/build latest
git pull
docker compose -f docker-compose.hackathon.yml up -d --build

# logs
docker compose -f docker-compose.hackathon.yml logs -f app
docker compose -f docker-compose.hackathon.yml logs -f caddy
```
