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
  description = "Persistent data disk size (SQLite, backups)."
  type        = number
  default     = 20
}

variable "snapshot_retention_days" {
  description = "Daily EBS snapshots of the data disk to keep."
  type        = number
  default     = 14
}

variable "app_env" {
  description = "APP_ENV for the API. \"production\" refuses to start until every enabled model has eval_grounding >= 0.90 in config/models.yaml."
  type        = string
  default     = "production"

  validation {
    condition     = contains(["development", "production"], var.app_env)
    error_message = "app_env must be development or production."
  }
}

variable "cors_allowed_origins" {
  description = "Browser origins allowed to call the API (the frontend URL, e.g. https://explain.example.com)."
  type        = list(string)
  default     = []
}

variable "cloudflare_ipv4_cidrs" {
  description = "Cloudflare edge ranges (https://www.cloudflare.com/ips-v4). Only these may reach port 80."
  type        = list(string)
  default = [
    "173.245.48.0/20",
    "103.21.244.0/22",
    "103.22.200.0/22",
    "103.31.4.0/22",
    "141.101.64.0/18",
    "108.162.192.0/18",
    "190.93.240.0/20",
    "188.114.96.0/20",
    "197.234.240.0/22",
    "198.41.128.0/17",
    "162.158.0.0/15",
    "104.16.0.0/13",
    "104.24.0.0/14",
    "172.64.0.0/13",
    "131.0.72.0/22",
  ]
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
  description = "Non-secret app settings (keys match app/core/config.py), written to SSM under /<project>/<environment>/. GROQ_API_KEY is added by hand as a SecureString."
  type        = map(string)
  default = {
    LOG_LEVEL         = "INFO"
    LLM_AUTO_FALLBACK = "true"
    LLM_TIMEOUT_S     = "20"
    MAX_CODE_BYTES    = "20480"
    MAX_CODE_LINES    = "400"
    DATABASE_URL      = "sqlite+aiosqlite:////data/app.db"
    CACHE_TTL_SECONDS = "604800"
    RETENTION_DAYS    = "30"
    BACKUP_DIR        = "/data/backups"
    # The host deploy script backs up and migrates before starting the container.
    RUN_STARTUP_TASKS = "false"
  }
}
