# -----------------------------------------------------------------------------
# Data Plumber — EC2 + Docker Compose + optional RDS Postgres
# -----------------------------------------------------------------------------

terraform {
  required_version = ">= 1.0"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 5.0"
    }
    random = {
      source  = "hashicorp/random"
      version = "~> 3.0"
    }
  }
}

provider "aws" {
  region = var.aws_region
}

# Latest Ubuntu 22.04 LTS (used only when ami_id is not provided)
data "aws_ami" "ubuntu" {
  count       = var.ami_id == "" ? 1 : 0
  most_recent = true
  owners      = ["099720109477"] # Canonical

  filter {
    name   = "name"
    values = ["ubuntu/images/hvm-ssd/ubuntu-jammy-22.04-amd64-server-*"]
  }

  filter {
    name   = "virtualization-type"
    values = ["hvm"]
  }
}

data "aws_vpc" "default" {
  count   = var.vpc_id == "" ? 1 : 0
  default = true
}

data "aws_subnets" "default" {
  count = (var.subnet_id == "" || (var.use_rds && length(var.rds_subnet_ids) == 0)) ? 1 : 0
  filter {
    name   = "vpc-id"
    values = [var.vpc_id != "" ? var.vpc_id : data.aws_vpc.default[0].id]
  }
}

locals {
  effective_vpc_id         = var.vpc_id != "" ? var.vpc_id : try(data.aws_vpc.default[0].id, "")
  effective_subnet_id      = var.subnet_id != "" ? var.subnet_id : try(data.aws_subnets.default[0].ids[0], "")
  effective_rds_subnet_ids = length(var.rds_subnet_ids) > 0 ? var.rds_subnet_ids : try(data.aws_subnets.default[0].ids, [])
}

# Security group: SSH + app (8000) + optional Postgres (5432)
resource "aws_security_group" "app" {
  name        = "${var.name_prefix}-data-plumber"
  description = "Data Plumber: SSH, app, optional Postgres"
  vpc_id      = local.effective_vpc_id

  ingress {
    description = "SSH"
    from_port   = 22
    to_port     = 22
    protocol    = "tcp"
    cidr_blocks = var.allowed_ssh_cidrs
  }

  ingress {
    description = "App (HTTP)"
    from_port   = 8000
    to_port     = 8000
    protocol    = "tcp"
    cidr_blocks = var.app_allowed_cidrs
  }

  # Optional: open Postgres for external clients (e.g. DB tools)
  dynamic "ingress" {
    for_each = var.expose_postgres ? [1] : []
    content {
      description = "Postgres"
      from_port   = 5432
      to_port     = 5432
      protocol    = "tcp"
      cidr_blocks = var.app_allowed_cidrs
    }
  }

  egress {
    description = "All outbound"
    from_port   = 0
    to_port     = 0
    protocol    = "-1"
    cidr_blocks = ["0.0.0.0/0"]
  }

  tags = var.tags
}

# Optional RDS Postgres (recommended for production over in-instance DB)
resource "aws_security_group" "rds" {
  count       = var.use_rds ? 1 : 0
  name        = "${var.name_prefix}-data-plumber-rds"
  description = "Allow Postgres from app instance SG"
  vpc_id      = local.effective_vpc_id

  ingress {
    description     = "Postgres from app instance"
    from_port       = 5432
    to_port         = 5432
    protocol        = "tcp"
    security_groups = [aws_security_group.app.id]
  }

  egress {
    description = "All outbound"
    from_port   = 0
    to_port     = 0
    protocol    = "-1"
    cidr_blocks = ["0.0.0.0/0"]
  }

  tags = var.tags
}

resource "aws_db_subnet_group" "rds" {
  count      = var.use_rds ? 1 : 0
  name       = "${var.name_prefix}-data-plumber-rds-subnets"
  subnet_ids = local.effective_rds_subnet_ids
  tags       = var.tags
}

resource "random_password" "rds" {
  count   = var.use_rds && var.rds_password == "" ? 1 : 0
  length  = 24
  special = false
}

locals {
  rds_password = var.use_rds ? (var.rds_password != "" ? var.rds_password : random_password.rds[0].result) : ""
}

resource "aws_db_instance" "rds" {
  count                     = var.use_rds ? 1 : 0
  identifier                = "${var.name_prefix}-data-plumber-rds"
  engine                    = "postgres"
  engine_version            = var.rds_engine_version != "" ? var.rds_engine_version : null
  instance_class            = var.rds_instance_class
  allocated_storage         = var.rds_allocated_storage_gb
  storage_type              = "gp3"
  storage_encrypted         = true
  db_name                   = var.rds_db_name
  username                  = var.rds_username
  password                  = local.rds_password
  port                      = 5432
  db_subnet_group_name      = aws_db_subnet_group.rds[0].name
  vpc_security_group_ids    = [aws_security_group.rds[0].id]
  publicly_accessible       = false
  multi_az                  = var.rds_multi_az
  backup_retention_period   = var.rds_backup_retention_days
  deletion_protection       = var.rds_deletion_protection
  skip_final_snapshot       = true
  apply_immediately         = true
  auto_minor_version_upgrade = true

  tags = merge(var.tags, {
    Name = "${var.name_prefix}-data-plumber-rds"
  })
}

locals {
  database_url = var.use_rds ? format(
    "postgresql://%s:%s@%s:5432/%s",
    var.rds_username,
    local.rds_password,
    aws_db_instance.rds[0].address,
    var.rds_db_name
  ) : ""

  user_data_vars = {
    repo_url            = var.repo_url
    repo_branch         = var.repo_branch
    openai_api_key_b64 = var.openai_api_key != "" ? base64encode(var.openai_api_key) : ""
    database_url_b64    = local.database_url != "" ? base64encode(local.database_url) : ""
  }
}

# EC2 instance (uses default VPC)
resource "aws_instance" "app" {
  ami                         = var.ami_id != "" ? var.ami_id : data.aws_ami.ubuntu[0].id
  instance_type               = var.instance_type
  key_name                    = var.key_name
  iam_instance_profile        = var.iam_instance_profile != "" ? var.iam_instance_profile : null
  subnet_id                   = local.effective_subnet_id
  vpc_security_group_ids      = [aws_security_group.app.id]
  associate_public_ip_address = true
  user_data                   = templatefile("${path.module}/user_data.sh", local.user_data_vars)
  root_block_device {
    volume_size = var.root_volume_size_gb
    volume_type = "gp3"
  }

  tags = merge(
    { Name = "${var.name_prefix}-data-plumber" },
    var.tags
  )
}
