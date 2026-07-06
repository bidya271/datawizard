# -----------------------------------------------------------------------------
# Variables — use terraform.tfvars or -var / TF_VAR_ for secrets
# -----------------------------------------------------------------------------

variable "aws_region" {
  description = "AWS region"
  type        = string
  default     = "us-east-1"
}

variable "name_prefix" {
  description = "Prefix for resource names (e.g. dev, prod)"
  type        = string
  default     = "data-plumber"
}

variable "instance_type" {
  description = "EC2 instance type"
  type        = string
  default     = "t3.small"
}

variable "key_name" {
  description = "Name of the EC2 key pair for SSH"
  type        = string
}

variable "iam_instance_profile" {
  description = "Optional IAM instance profile name to attach to EC2"
  type        = string
  default     = ""
}

variable "ami_id" {
  description = "AMI ID; leave empty to use latest Ubuntu 22.04"
  type        = string
  default     = ""
}

variable "vpc_id" {
  description = "VPC ID for resources (leave empty to use default VPC)"
  type        = string
  default     = ""
}

variable "subnet_id" {
  description = "Subnet ID for EC2 instance (leave empty to auto-select from default VPC)"
  type        = string
  default     = ""
}

variable "root_volume_size_gb" {
  description = "Root volume size in GB"
  type        = number
  default     = 30
}

variable "repo_url" {
  description = "Git repo URL to clone (HTTPS; for private repo include token or use SSH key on instance)"
  type        = string
}

variable "repo_branch" {
  description = "Branch to clone"
  type        = string
  default     = "main"
}

variable "openai_api_key" {
  description = "OpenAI API key for the agent (optional; set via -var or TF_VAR_openai_api_key, or add .env after deploy)"
  type        = string
  default     = ""
  sensitive   = true
}

variable "allowed_ssh_cidrs" {
  description = "CIDR blocks allowed to SSH (e.g. [\"1.2.3.4/32\"])"
  type        = list(string)
  default     = ["0.0.0.0/0"]
}

variable "app_allowed_cidrs" {
  description = "CIDR blocks allowed to access app (port 8000) and optional Postgres (5432)"
  type        = list(string)
  default     = ["0.0.0.0/0"]
}

variable "expose_postgres" {
  description = "Open port 5432 on EC2 for external access to in-instance docker Postgres (ignored when use_rds=true)"
  type        = bool
  default     = false
}

variable "use_rds" {
  description = "If true, create an RDS PostgreSQL instance and inject DATABASE_URL into app .env"
  type        = bool
  default     = true
}

variable "rds_instance_class" {
  description = "RDS instance class"
  type        = string
  default     = "db.t4g.micro"
}

variable "rds_engine_version" {
  description = "RDS Postgres engine version. Leave empty to let AWS choose a region-supported default."
  type        = string
  default     = ""
}

variable "rds_allocated_storage_gb" {
  description = "RDS allocated storage (GB)"
  type        = number
  default     = 20
}

variable "rds_db_name" {
  description = "Initial RDS database name"
  type        = string
  default     = "data_plumber"
}

variable "rds_username" {
  description = "Master username for RDS"
  type        = string
  default     = "data_plumber"
}

variable "rds_password" {
  description = "Master password for RDS. Leave empty to auto-generate."
  type        = string
  default     = ""
  sensitive   = true
}

variable "rds_backup_retention_days" {
  description = "RDS backup retention period"
  type        = number
  default     = 7
}

variable "rds_multi_az" {
  description = "Enable Multi-AZ deployment for RDS"
  type        = bool
  default     = false
}

variable "rds_deletion_protection" {
  description = "Enable RDS deletion protection"
  type        = bool
  default     = false
}

variable "rds_subnet_ids" {
  description = "Subnet IDs for RDS subnet group. Leave empty to auto-discover subnets in selected/default VPC."
  type        = list(string)
  default     = []
}

variable "tags" {
  description = "Tags for all resources"
  type        = map(string)
  default     = {}
}
