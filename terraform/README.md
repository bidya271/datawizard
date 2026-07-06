# Data Plumber — Terraform deploy (EC2 + optional RDS Postgres)

One-command deploy to AWS: EC2 instance, security group, user data that installs Docker, clones the repo, and runs `docker compose up`.  
When `use_rds=true` (default), Terraform also creates an RDS PostgreSQL instance and injects `DATABASE_URL` into the app `.env`.

## Prerequisites

- [Terraform](https://www.terraform.io/downloads) >= 1.0
- AWS CLI configured (or `AWS_ACCESS_KEY_ID` / `AWS_SECRET_ACCESS_KEY`)
- An **EC2 key pair** in your region (create in EC2 → Key Pairs)

## Quick start

1. **Copy the example vars and set required values**

   ```bash
   cd terraform
   cp terraform.tfvars.example terraform.tfvars
   # Edit terraform.tfvars: set key_name, repo_url
   # Optional: set openai_api_key, and tune RDS settings
   ```

2. **Apply**

   ```bash
   terraform init
   terraform plan
   terraform apply
   ```

3. **Use the outputs**

   - `app_url` — open in browser (e.g. `http://<public_ip>:8000`)
   - `ssh_command` — SSH to the instance if you need to debug bootstrap
   - `rds_endpoint` — RDS hostname (when `use_rds=true`)

First boot takes a few minutes (Docker install + clone + build). If you didn’t set `openai_api_key`, SSH in and add `OPENAI_API_KEY=sk-...` to `/home/ubuntu/data_plumber/.env`, then:

```bash
cd /home/ubuntu/data_plumber && sudo -u ubuntu docker compose up -d
```

## Variables

| Variable | Required | Description |
|----------|----------|-------------|
| `key_name` | Yes | EC2 key pair name for SSH |
| `ami_id` | No | Explicit AMI ID. Set this to match a working UI launch if SCPs are strict. |
| `vpc_id` / `subnet_id` | No | Explicit network placement for EC2. Useful when org policies only allow approved subnets/VPCs. |
| `repo_url` | Yes | Git repo URL (HTTPS; for private, use token in URL or add deploy key on instance) |
| `openai_api_key` | No | OpenAI key; can be set via `TF_VAR_openai_api_key` or added to `.env` after deploy |
| `use_rds` | No | Create and use RDS PostgreSQL (default `true`) |
| `rds_instance_class` | No | RDS instance class (default `db.t4g.micro`) |
| `rds_allocated_storage_gb` | No | RDS storage size in GB |
| `rds_db_name` / `rds_username` / `rds_password` | No | RDS DB credentials (`rds_password` auto-generated if empty) |
| `rds_subnet_ids` | No | Explicit subnets for RDS subnet group (recommended in restricted org accounts). |
| `allowed_ssh_cidrs` | No | CIDRs for SSH (default `0.0.0.0/0`; restrict in prod) |
| `app_allowed_cidrs` | No | CIDRs for app port 8000 (and 5432 if `expose_postgres`) |
| `expose_postgres` | No | Open port 5432 for external access to in-instance docker Postgres (ignored when `use_rds=true`) |

See `variables.tf` for all options.

## Secrets

- **Do not commit** `terraform.tfvars` if it contains `openai_api_key`.
- Prefer passing the key at apply time:  
  `TF_VAR_openai_api_key=sk-... terraform apply`  
  or add it to `.env` on the instance after first boot.
- **Do not commit** `rds_password` in plaintext. Prefer `TF_VAR_rds_password` if setting manually.

## Postgres

- Default mode (`use_rds=true`): RDS Postgres is provisioned and the app gets `DATABASE_URL` automatically via bootstrap.
- Optional mode (`use_rds=false`): app falls back to docker-compose Postgres on the EC2 instance.

## Destroy

```bash
terraform destroy
```

This removes the instance, security groups, and RDS (if enabled). Data in in-instance docker Postgres is deleted with the instance.
