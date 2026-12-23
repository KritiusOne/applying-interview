variable "aws_region" {
  description = "AWS region for the API, expiration job and scheduler. Authenticate with AWS CLI/SSO or temporary credentials; do not configure static keys here."
  type        = string

  validation {
    condition     = can(regex("^[a-z]{2}(-gov)?-[a-z]+-[0-9]$", var.aws_region))
    error_message = "aws_region must be a valid AWS region identifier, for example us-east-1."
  }
}

variable "environment" {
  description = "Deployment environment name. Use separate state, names and secrets per environment."
  type        = string
  default     = "dev"

  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{0,15}$", var.environment))
    error_message = "environment must be lowercase letters, digits or hyphens, starting with a letter, up to 16 characters."
  }
}

variable "project_name" {
  description = "Prefix used for AWS resource names."
  type        = string
  default     = "ticketing"

  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{1,20}$", var.project_name))
    error_message = "project_name must be lowercase letters, digits or hyphens, starting with a letter, length 2 to 21."
  }
}

variable "lambda_artifact_path" {
  description = "Path to the Linux Lambda zip built by scripts/build_lambda_package.py. Relative paths resolve from the Terraform working directory (infra/terraform)."
  type        = string
  default     = "../../build/lambda.zip"

  validation {
    condition     = endswith(var.lambda_artifact_path, ".zip")
    error_message = "lambda_artifact_path must point to a .zip file."
  }
}

variable "lambda_runtime" {
  description = "AWS Lambda Python managed runtime. Must stay python3.15 to match the cp315 artifact built from requirements.lambda.lock."
  type        = string
  default     = "python3.15"

  validation {
    condition     = var.lambda_runtime == "python3.15"
    error_message = "lambda_runtime must be python3.15 to match requirements.lambda.lock and the packaged artifact. If changing the runtime, update the lockfile, build script defaults and this validation together."
  }
}

variable "lambda_architecture" {
  description = "Instruction set architecture for both Lambdas. The artifact must be built for the same architecture."
  type        = string
  default     = "x86_64"

  validation {
    condition     = contains(["x86_64", "arm64"], var.lambda_architecture)
    error_message = "lambda_architecture must be x86_64 or arm64."
  }
}

variable "database_url" {
  description = "PostgreSQL SQLAlchemy URL (postgresql+psycopg://) with TLS enforced (sslmode=require, verify-ca or verify-full). Provide via TF_VAR_database_url or the CI secret store; never commit it."
  type        = string
  sensitive   = true

  validation {
    condition = (
      startswith(var.database_url, "postgresql+psycopg://") &&
      can(regex("[?&]sslmode=(require|verify-ca|verify-full)(&|$)", var.database_url))
    )
    error_message = "database_url must use postgresql+psycopg:// and include sslmode=require, verify-ca or verify-full."
  }
}

variable "jwt_signing_key" {
  description = "HS256 JWT signing secret with at least 32 bytes/characters. Provide via TF_VAR_jwt_signing_key or the CI secret store; never commit it."
  type        = string
  sensitive   = true

  validation {
    condition     = length(var.jwt_signing_key) >= 32
    error_message = "jwt_signing_key must contain at least 32 bytes/characters."
  }
}

variable "access_token_ttl_seconds" {
  description = "Access token lifetime in seconds (matches ACCESS_TOKEN_TTL_SECONDS)."
  type        = number
  default     = 900

  validation {
    condition     = var.access_token_ttl_seconds >= 1 && var.access_token_ttl_seconds <= 86400 && floor(var.access_token_ttl_seconds) == var.access_token_ttl_seconds
    error_message = "access_token_ttl_seconds must be an integer between 1 and 86400."
  }
}

variable "reservation_ttl_seconds" {
  description = "Temporary reservation TTL in seconds (matches RESERVATION_TTL_SECONDS)."
  type        = number
  default     = 600

  validation {
    condition     = var.reservation_ttl_seconds >= 1 && var.reservation_ttl_seconds <= 86400 && floor(var.reservation_ttl_seconds) == var.reservation_ttl_seconds
    error_message = "reservation_ttl_seconds must be an integer between 1 and 86400."
  }
}

variable "max_seats_per_reservation" {
  description = "Maximum number of seats accepted per reservation (matches MAX_SEATS_PER_RESERVATION)."
  type        = number
  default     = 6

  validation {
    condition     = var.max_seats_per_reservation >= 1 && var.max_seats_per_reservation <= 6 && floor(var.max_seats_per_reservation) == var.max_seats_per_reservation
    error_message = "max_seats_per_reservation must be an integer between 1 and 6."
  }
}

variable "docs_enabled" {
  description = "Expose FastAPI /docs, /redoc and /openapi.json. Keep true in dev; disable in production if documentation must not be public."
  type        = bool
  default     = true
}

variable "database_pool_size" {
  description = "SQLAlchemy connection pool size per Lambda execution environment. Use at least 2: authenticated reservation and purchase requests hold the auth dependency session while the use case opens a second session."
  type        = number
  default     = 2

  validation {
    condition     = var.database_pool_size >= 1 && var.database_pool_size <= 20 && floor(var.database_pool_size) == var.database_pool_size
    error_message = "database_pool_size must be an integer between 1 and 20."
  }
}

variable "database_pool_max_overflow" {
  description = "SQLAlchemy pool max overflow per Lambda execution environment."
  type        = number
  default     = 0

  validation {
    condition     = var.database_pool_max_overflow >= 0 && var.database_pool_max_overflow <= 20 && floor(var.database_pool_max_overflow) == var.database_pool_max_overflow
    error_message = "database_pool_max_overflow must be an integer between 0 and 20."
  }
}

variable "database_pool_timeout_seconds" {
  description = "Seconds SQLAlchemy waits for a pooled connection before failing."
  type        = number
  default     = 10

  validation {
    condition     = var.database_pool_timeout_seconds >= 1 && var.database_pool_timeout_seconds <= 300 && floor(var.database_pool_timeout_seconds) == var.database_pool_timeout_seconds
    error_message = "database_pool_timeout_seconds must be an integer between 1 and 300."
  }
}

variable "database_pool_recycle_seconds" {
  description = "Age in seconds after which SQLAlchemy recycles pooled connections."
  type        = number
  default     = 300

  validation {
    condition     = var.database_pool_recycle_seconds >= 1 && var.database_pool_recycle_seconds <= 86400 && floor(var.database_pool_recycle_seconds) == var.database_pool_recycle_seconds
    error_message = "database_pool_recycle_seconds must be an integer between 1 and 86400."
  }
}

variable "reservation_expiration_enabled" {
  description = "Explicitly enable the expiration job handler (RESERVATION_EXPIRATION_ENABLED)."
  type        = bool
  default     = true
}

variable "reservation_expiration_interval_seconds" {
  description = "Effective expiration interval in seconds. The schedule cadence is 1 minute, so values 1..60 run every minute; values above 60 must be multiples of 60."
  type        = number
  default     = 60

  validation {
    condition = (
      var.reservation_expiration_interval_seconds >= 1 &&
      var.reservation_expiration_interval_seconds <= 86400 &&
      floor(var.reservation_expiration_interval_seconds) == var.reservation_expiration_interval_seconds &&
      (var.reservation_expiration_interval_seconds <= 60 || var.reservation_expiration_interval_seconds % 60 == 0)
    )
    error_message = "reservation_expiration_interval_seconds must be an integer between 1 and 86400 and, above 60, a multiple of 60."
  }
}

variable "reservation_expiration_batch_size" {
  description = "Reservations processed per transactional batch (RESERVATION_EXPIRATION_BATCH_SIZE)."
  type        = number
  default     = 1000

  validation {
    condition     = var.reservation_expiration_batch_size >= 1 && var.reservation_expiration_batch_size <= 10000 && floor(var.reservation_expiration_batch_size) == var.reservation_expiration_batch_size
    error_message = "reservation_expiration_batch_size must be an integer between 1 and 10000."
  }
}

variable "reservation_expiration_max_batches" {
  description = "Maximum batches per invocation (RESERVATION_EXPIRATION_MAX_BATCHES)."
  type        = number
  default     = 10

  validation {
    condition     = var.reservation_expiration_max_batches >= 1 && var.reservation_expiration_max_batches <= 1000 && floor(var.reservation_expiration_max_batches) == var.reservation_expiration_max_batches
    error_message = "reservation_expiration_max_batches must be an integer between 1 and 1000."
  }
}

variable "reservation_expiration_max_run_seconds" {
  description = "Time budget checked before starting each batch (RESERVATION_EXPIRATION_MAX_RUN_SECONDS). Must leave headroom within the job Lambda timeout for the batch already in progress."
  type        = number
  default     = 20

  validation {
    condition     = var.reservation_expiration_max_run_seconds >= 1 && var.reservation_expiration_max_run_seconds <= 59 && floor(var.reservation_expiration_max_run_seconds) == var.reservation_expiration_max_run_seconds
    error_message = "reservation_expiration_max_run_seconds must be an integer between 1 and 59."
  }
}

variable "api_lambda_timeout_seconds" {
  description = "API Lambda timeout in seconds; must stay below the 30 second API Gateway HTTP API integration timeout."
  type        = number
  default     = 25

  validation {
    condition     = var.api_lambda_timeout_seconds >= 1 && var.api_lambda_timeout_seconds <= 29 && floor(var.api_lambda_timeout_seconds) == var.api_lambda_timeout_seconds
    error_message = "api_lambda_timeout_seconds must be an integer between 1 and 29."
  }
}

variable "api_lambda_memory_mb" {
  description = "Memory in MB for the API Lambda."
  type        = number
  default     = 512

  validation {
    condition     = var.api_lambda_memory_mb >= 128 && var.api_lambda_memory_mb <= 10240 && floor(var.api_lambda_memory_mb) == var.api_lambda_memory_mb
    error_message = "api_lambda_memory_mb must be an integer between 128 and 10240."
  }
}

variable "job_lambda_timeout_seconds" {
  description = "Timeout in seconds for the expiration job Lambda. Kept below the 60 second schedule cadence to avoid overlapping invocations by default."
  type        = number
  default     = 45

  validation {
    condition     = var.job_lambda_timeout_seconds >= 1 && var.job_lambda_timeout_seconds <= 59 && floor(var.job_lambda_timeout_seconds) == var.job_lambda_timeout_seconds
    error_message = "job_lambda_timeout_seconds must be an integer between 1 and 59."
  }
}

variable "job_lambda_memory_mb" {
  description = "Memory in MB for the expiration job Lambda."
  type        = number
  default     = 512

  validation {
    condition     = var.job_lambda_memory_mb >= 128 && var.job_lambda_memory_mb <= 10240 && floor(var.job_lambda_memory_mb) == var.job_lambda_memory_mb
    error_message = "job_lambda_memory_mb must be an integer between 128 and 10240."
  }
}

variable "scheduler_enabled" {
  description = "Enable or pause the EventBridge Scheduler schedule without destroying it."
  type        = bool
  default     = true
}

variable "log_retention_days" {
  description = "CloudWatch Logs retention in days for Lambda and API Gateway access logs."
  type        = number
  default     = 14

  validation {
    condition     = contains([1, 3, 5, 7, 14, 30, 60, 90, 120, 150, 180, 365, 400, 545, 731, 1096, 1827, 2192, 2557, 2922, 3288, 3653], var.log_retention_days)
    error_message = "log_retention_days must be a retention value supported by CloudWatch Logs."
  }
}

variable "alarm_email" {
  description = "Optional email subscribed to the SNS alarm topic. AWS sends a confirmation email before notifications are delivered."
  type        = string
  default     = null
  nullable    = true

  validation {
    condition     = var.alarm_email == null || can(regex("^[^@\\s]+@[^@\\s]+\\.[^@\\s]+$", var.alarm_email))
    error_message = "alarm_email must be a valid email address or null."
  }
}
