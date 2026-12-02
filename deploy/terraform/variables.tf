variable "region" {
  description = "AWS region."
  type        = string
  default     = "ap-south-1"
}

variable "project" {
  description = "Project name, used in resource names and the SSM path."
  type        = string
  default     = "code-explainer"
}

variable "environment" {
  description = "Environment name (production, staging)."
  type        = string
  default     = "production"
}

variable "instance_type" {
  description = "EC2 instance type (x86_64). One instance only: SQLite is single-writer."
  type        = string
  default     = "t3.small"
}

variable "root_volume_size_gb" {
  description = "Root disk size (OS, Docker images)."
  type        = number
  default     = 20
}

variable "data_volume_size_gb" {
  description = "Persistent data disk size (SQLite, backups, TLS certificates)."
  type        = number
  default     = 20
}

variable "snapshot_retention_days" {
  description = "Daily EBS snapshots of the data disk to keep."
  type        = number
  default     = 14
}

variable "use_cloudfront" {
  description = "Serve the app on a free https://<id>.cloudfront.net URL (no domain needed). Leave domain_name empty."
  type        = bool
  default     = true
}

variable "domain_name" {
  description = "Domain pointing at the Elastic IP (e.g. explain.example.com). Empty = plain HTTP on the IP."
  type        = string
  default     = ""
}

variable "acme_email" {
  description = "Email for Let's Encrypt certificate notices. Required when domain_name is set."
  type        = string
  default     = ""

  validation {
    condition     = var.domain_name == "" || can(regex("^[^@\\s]+@[^@\\s]+$", var.acme_email))
    error_message = "Set acme_email when domain_name is set."
  }
}

variable "manage_dns" {
  description = "Create the DNS records for domain_name in Route 53."
  type        = bool
  default     = false
}

variable "create_hosted_zone" {
  description = "Create the Route 53 hosted zone (true) or use an existing one (false). Only used when manage_dns = true."
  type        = bool
  default     = false
}

variable "hosted_zone_name" {
  description = "Apex domain of the Route 53 zone, e.g. example.com. domain_name must be this or a subdomain of it."
  type        = string
  default     = ""

  validation {
    condition     = var.hosted_zone_name == "" || can(regex("^[a-z0-9.-]+\\.[a-z]{2,}$", var.hosted_zone_name))
    error_message = "hosted_zone_name must be a domain like example.com (lowercase, no trailing dot)."
  }
}

variable "allowed_ingress_cidrs" {
  description = "CIDRs allowed to reach ports 80/443."
  type        = list(string)
  default     = ["0.0.0.0/0"]
}

variable "compose_version" {
  description = "Docker Compose plugin release to install (check github.com/docker/compose/releases)."
  type        = string
  default     = "v2.32.4"
}

variable "log_retention_days" {
  description = "CloudWatch log retention."
  type        = number
  default     = 30
}

variable "app_config" {
  description = "Non-secret app settings, written to SSM under /<project>/<environment>/. GROQ_API_KEY is added by hand as a SecureString."
  type        = map(string)
  default = {
    APP_ENV                = "production"
    LOG_LEVEL              = "INFO"
    LLM_MODELS_FILE        = "config/models.yaml"
    LLM_DEFAULT_MODEL      = "openai/gpt-oss-120b"
    LLM_AUTO_FALLBACK      = "true"
    LLM_TIMEOUT_S          = "20"
    GROQ_BASE_URL          = "https://api.groq.com"
    MONTHLY_LLM_BUDGET_USD = "10"
    MAX_CODE_BYTES         = "20480"
    MAX_CODE_LINES         = "400"
    DATABASE_URL           = "sqlite+aiosqlite:////data/app.db"
    CACHE_TTL_SECONDS      = "604800"
    RETENTION_DAYS         = "30"
    BACKUP_DIR             = "/data/backups"
    RATE_LIMIT_DEFAULT     = "20/minute;300/day"
    FEATURE_OPTIMIZE       = "false"
    FEATURE_COMPLEXITY     = "false"
  }
}
