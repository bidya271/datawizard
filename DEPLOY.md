# Deploying Data Plumber on AWS

This guide covers deploying the app to **EC2 or ECS**, with **Postgres** included in the stack. **Do not put credentials in the repo or share them in chat.** Use environment variables (or AWS Secrets Manager / Parameter Store) and keep secrets out of source control.

---

## ECS vs EC2: which is faster?

| | **EC2** | **ECS (Fargate or EC2)** |
|--|--------|---------------------------|
| **Per-request latency** | Same | Same — same container, same app. |
| **Cold start** | App starts when you run `docker compose up`; VM is already on. | New tasks take ~1–2 min to pull image and start. |
| **Time to first deploy** | Often **faster**: one VM, install Docker, clone, `docker compose up`. | Slower: need VPC, cluster, task definition, IAM, load balancer. |
| **Scaling** | Manual or ASG; new instances take minutes. | **Faster**: ECS scales by adding tasks in seconds. |
| **Ops** | You patch the OS, manage the instance. | Fargate = no OS to patch; ECS on EC2 = you manage the cluster. |

**Summary:** For a **single instance** and “get running quickly,” **EC2 is usually faster to ship**. For **scaling and managed infra**, **ECS is better**. Request speed is the same either way.

---

## Strategy overview

| Approach | Pros | Cons |
|----------|------|------|
| **EC2 + Docker Compose** | Simple, one VM; app + Postgres in one `docker compose up`. | You manage the instance; scaling is manual. |
| **ECS Fargate** | No EC2 to manage; scale tasks; use RDS for Postgres. | More setup; cold starts on scale-out. |
| **EC2 + systemd (no Docker)** | No container runtime. | More setup (Python, Node, nginx, Postgres install). |

Recommended for getting started: **EC2 + Docker Compose** — app and **Postgres** run together; open **8000** (and optionally **5432** if you need direct DB access).

---

## 0. Deploy with Terraform (easiest)

Use the **Terraform** config in `terraform/` to create the EC2 instance, security group, and bootstrap (Docker + clone + `docker compose up`) in one go:

```bash
cd terraform
cp terraform.tfvars.example terraform.tfvars
# Edit: set key_name, repo_url; optionally openai_api_key
terraform init && terraform apply
```

Then open the URL from `terraform output app_url`. See **terraform/README.md** for details.

By default, Terraform now provisions **RDS PostgreSQL** (`use_rds=true`) and injects `DATABASE_URL` into the app bootstrap automatically.

---

## 1. Prerequisites (manual deploy)

- An **AWS account** and ability to launch EC2 instances.
- **Credentials stay with you**: use the AWS Console, CLI, or IaC (Terraform/CloudFormation) on your machine. Do not paste AWS keys or `.env` contents into this chat or commit them.

---

## 2. Launch an EC2 instance

1. **AMI**: Ubuntu 22.04 LTS (or Amazon Linux 2023).
2. **Instance type**: e.g. `t3.small` (or larger if you run heavy BigQuery/Postgres work).
3. **Storage**: 20–30 GB.
4. **Security group**:
   - Inbound: **22** (SSH), **8000** (app). Optionally **5432** only if you need direct Postgres access from outside (e.g. DB clients); otherwise keep 5432 closed (app talks to Postgres inside the host).
   - Restrict SSH (22) to your IP in production.
5. **Key pair**: Create or select one for SSH.
6. **IAM**: Attach an IAM role to the instance only if the app needs AWS APIs (e.g. S3, Secrets Manager). Not required for “run Docker and serve the app.”

---

## 3. Install Docker on the instance

SSH in, then:

```bash
# Ubuntu
sudo apt-get update && sudo apt-get install -y ca-certificates curl
sudo install -m 0755 -d /etc/apt/keyrings
sudo curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
sudo chmod a+r /etc/apt/keyrings/docker.asc
echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/ubuntu $(. /etc/os-release && echo "$VERSION_CODENAME") stable" | sudo tee /etc/apt/sources.list.d/docker.list > /dev/null
sudo apt-get update && sudo apt-get install -y docker-ce docker-ce-cli docker-compose-plugin
sudo usermod -aG docker $USER
# Log out and back in (or new SSH session) so docker runs without sudo
```

---

## 4. Deploy the app

On your **local machine** (or from CI):

1. **Build and push to a registry (optional but good for EC2 pull)**  
   Or copy the project to the instance (e.g. `rsync` or `git clone` on the server).

2. **On the EC2 instance**, clone or copy the repo:

   ```bash
   git clone <your-repo-url> data_plumber && cd data_plumber
   ```

3. **Create `.env` on the server** (do not commit this file):

   ```bash
   cp .env.example .env
   nano .env   # or vim
   ```

   Set at least:

   - `OPENAI_API_KEY=sk-...`
   - `DATABASE_URL` is set by docker-compose to the in-stack Postgres; override in `.env` only if you use an external DB (e.g. RDS). Set `GOOGLE_APPLICATION_CREDENTIALS` only if you use BigQuery.

   Keep `.env` only on the server and restrict permissions: `chmod 600 .env`.

4. **Build and run with Docker Compose** (app + Postgres):

   ```bash
   docker compose build
   docker compose up -d
   ```

   The app listens on **port 8000**; Postgres runs in the same stack and the app connects via `DATABASE_URL` (set in `docker-compose.yml` by default). Open `http://<instance-public-ip>:8000` in a browser.

---

## 5. Postgres (included in docker-compose)

- **Default**: The stack starts a **Postgres 16** container. The app’s `DATABASE_URL` is set in `docker-compose.yml` to `postgresql://data_plumber:data_plumber_secret@postgres:5432/data_plumber`. Data is stored in a Docker volume `postgres_data`.
- **Change password**: Set `POSTGRES_PASSWORD` in the `postgres` service and the same value in the app’s `DATABASE_URL` (or set `DATABASE_URL` in `.env` to override).
- **Use external Postgres (e.g. RDS)**: Put `DATABASE_URL=postgresql://user:pass@your-rds-host:5432/dbname` in `.env` and remove or comment out the `DATABASE_URL` line under the app’s `environment` in `docker-compose.yml` so `.env` is used.

## 6. Environment variables (no credentials in repo)

| Variable | Required | Notes |
|----------|----------|--------|
| `OPENAI_API_KEY` | Yes (for agent) | Set in `.env` on the server or via Secrets Manager. |
| `DATABASE_URL` | Optional | With docker-compose, in-stack Postgres is used by default. Override in `.env` for external/RDS. |
| `GOOGLE_APPLICATION_CREDENTIALS` | If using BigQuery | Path to service account JSON on the instance, or use workload identity / ADC. |

- Prefer **AWS Secrets Manager** or **Parameter Store** for production: fetch secrets at startup or inject into the container instead of storing in a plain `.env` on disk.
- For **BigQuery**, consider an IAM role or workload identity instead of a long‑lived key file when possible.

---

## 7. HTTPS and a domain (optional)

- **Option A – Nginx on the same instance**: Install nginx, point it at `http://127.0.0.1:8000`, and use Let’s Encrypt (e.g. certbot) for TLS. Restrict the security group to 80/443 and optionally remove public access to 8000.
- **Option B – Application Load Balancer**: Put the instance in an ASG (or single target), add an ALB, terminate SSL on the ALB, and forward to port 8000. Use ACM for the certificate.

---

## 8. Updates

```bash
cd data_plumber
git pull
docker compose build
docker compose up -d
```

---

## 9. Credentials and security (reminder)

- **Do not** give your AWS keys, OpenAI key, or DB URLs to anyone in chat or put them in the repo.
- **Do** use IAM roles for the EC2 instance when it needs AWS APIs, and use Secrets Manager or Parameter Store for app secrets when possible.
- Restrict SSH and app ports (e.g. by IP or VPN) and keep the OS and Docker updated.

---

## Quick reference

```bash
# On EC2 after clone + .env
docker compose up -d          # Run in background
docker compose logs -f       # Follow logs
docker compose down          # Stop
```

If you want, we can add a small **systemd** unit or **user-data** script so the stack starts on boot, or outline **ECS/Fargate** as an alternative to EC2.
