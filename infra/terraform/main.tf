data "aws_caller_identity" "current" {}

data "aws_partition" "current" {}

locals {
  name_prefix              = "${var.project_name}-${var.environment}"
  api_function_name        = "${local.name_prefix}-api"
  job_function_name        = "${local.name_prefix}-expiration-job"
  api_name                 = "${local.name_prefix}-http-api"
  api_access_log_group     = "/aws/apigateway/${local.api_name}"
  scheduler_name           = "${local.name_prefix}-expiration-schedule"
  scheduler_role_name      = "${local.scheduler_name}-role"
  alarm_topic_name         = "${local.name_prefix}-alarms"
  gateway_metric_namespace = "${var.project_name}/${var.environment}/api-gateway"

  common_tags = {
    Project     = var.project_name
    Environment = var.environment
    ManagedBy   = "terraform"
  }
}
