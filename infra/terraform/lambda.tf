resource "aws_cloudwatch_log_group" "api" {
  name              = "/aws/lambda/${local.api_function_name}"
  retention_in_days = var.log_retention_days
}

resource "aws_cloudwatch_log_group" "job" {
  name              = "/aws/lambda/${local.job_function_name}"
  retention_in_days = var.log_retention_days
}

resource "aws_iam_role" "api_lambda" {
  name = "${local.api_function_name}-role"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect = "Allow"
        Action = "sts:AssumeRole"
        Principal = {
          Service = "lambda.amazonaws.com"
        }
      }
    ]
  })
}

resource "aws_iam_role_policy" "api_lambda_logs" {
  name = "${local.api_function_name}-logs"
  role = aws_iam_role.api_lambda.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect = "Allow"
        Action = [
          "logs:CreateLogStream",
          "logs:PutLogEvents",
        ]
        Resource = [
          "${aws_cloudwatch_log_group.api.arn}:*",
        ]
      }
    ]
  })
}

resource "aws_iam_role_policy" "api_lambda_network" {
  name = "${local.api_function_name}-network"
  role = aws_iam_role.api_lambda.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect = "Allow"
        Action = [
          "ec2:CreateNetworkInterface",
          "ec2:DescribeNetworkInterfaces",
          "ec2:DeleteNetworkInterface",
          "ec2:AssignPrivateIpAddresses",
          "ec2:UnassignPrivateIpAddresses",
        ]
        Resource = "*"
      }
    ]
  })
}

resource "aws_iam_role" "job_lambda" {
  name = "${local.job_function_name}-role"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect = "Allow"
        Action = "sts:AssumeRole"
        Principal = {
          Service = "lambda.amazonaws.com"
        }
      }
    ]
  })
}

resource "aws_iam_role_policy" "job_lambda_logs" {
  name = "${local.job_function_name}-logs"
  role = aws_iam_role.job_lambda.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect = "Allow"
        Action = [
          "logs:CreateLogStream",
          "logs:PutLogEvents",
        ]
        Resource = [
          "${aws_cloudwatch_log_group.job.arn}:*",
        ]
      }
    ]
  })
}

resource "aws_iam_role_policy" "job_lambda_network" {
  name = "${local.job_function_name}-network"
  role = aws_iam_role.job_lambda.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect = "Allow"
        Action = [
          "ec2:CreateNetworkInterface",
          "ec2:DescribeNetworkInterfaces",
          "ec2:DeleteNetworkInterface",
          "ec2:AssignPrivateIpAddresses",
          "ec2:UnassignPrivateIpAddresses",
        ]
        Resource = "*"
      }
    ]
  })
}

resource "aws_lambda_function" "api" {
  function_name    = local.api_function_name
  description      = "FastAPI reservations API behind API Gateway HTTP API"
  role             = aws_iam_role.api_lambda.arn
  runtime          = var.lambda_runtime
  handler          = "app.main.handler"
  architectures    = [var.lambda_architecture]
  filename         = var.lambda_artifact_path
  source_code_hash = filebase64sha256(var.lambda_artifact_path)
  timeout          = var.api_lambda_timeout_seconds
  memory_size      = var.api_lambda_memory_mb

  vpc_config {
    subnet_ids         = data.aws_subnets.default.ids
    security_group_ids = [data.aws_security_group.default.id]
  }

  environment {
    variables = {
      DATABASE_URL                  = var.database_url
      DATABASE_POOL_SIZE            = tostring(var.database_pool_size)
      DATABASE_POOL_MAX_OVERFLOW    = tostring(var.database_pool_max_overflow)
      DATABASE_POOL_TIMEOUT_SECONDS = tostring(var.database_pool_timeout_seconds)
      DATABASE_POOL_RECYCLE_SECONDS = tostring(var.database_pool_recycle_seconds)
      JWT_SIGNING_KEY               = var.jwt_signing_key
      ACCESS_TOKEN_TTL_SECONDS      = tostring(var.access_token_ttl_seconds)
      RESERVATION_TTL_SECONDS       = tostring(var.reservation_ttl_seconds)
      MAX_SEATS_PER_RESERVATION     = tostring(var.max_seats_per_reservation)
      DOCS_ENABLED                  = tostring(var.docs_enabled)
      AWS_LAMBDA_LOG_LEVEL          = "INFO"
      AWS_LAMBDA_LOG_FORMAT         = "Text"
    }
  }

  depends_on = [
    aws_cloudwatch_log_group.api,
    aws_iam_role_policy.api_lambda_logs,
    aws_iam_role_policy.api_lambda_network,
  ]
}

resource "aws_lambda_function" "job" {
  function_name    = local.job_function_name
  description      = "Bounded periodic release of expired held reservations"
  role             = aws_iam_role.job_lambda.arn
  runtime          = var.lambda_runtime
  handler          = "app.infrastructure.jobs.release_expired_reservations.handler"
  architectures    = [var.lambda_architecture]
  filename         = var.lambda_artifact_path
  source_code_hash = filebase64sha256(var.lambda_artifact_path)
  timeout          = var.job_lambda_timeout_seconds
  memory_size      = var.job_lambda_memory_mb

  vpc_config {
    subnet_ids         = data.aws_subnets.default.ids
    security_group_ids = [data.aws_security_group.default.id]
  }

  environment {
    variables = {
      DATABASE_URL                            = var.database_url
      DATABASE_POOL_SIZE                      = tostring(var.database_pool_size)
      DATABASE_POOL_MAX_OVERFLOW              = tostring(var.database_pool_max_overflow)
      DATABASE_POOL_TIMEOUT_SECONDS           = tostring(var.database_pool_timeout_seconds)
      DATABASE_POOL_RECYCLE_SECONDS           = tostring(var.database_pool_recycle_seconds)
      RESERVATION_EXPIRATION_ENABLED          = tostring(var.reservation_expiration_enabled)
      RESERVATION_EXPIRATION_INTERVAL_SECONDS = tostring(var.reservation_expiration_interval_seconds)
      RESERVATION_EXPIRATION_BATCH_SIZE       = tostring(var.reservation_expiration_batch_size)
      RESERVATION_EXPIRATION_MAX_BATCHES      = tostring(var.reservation_expiration_max_batches)
      RESERVATION_EXPIRATION_MAX_RUN_SECONDS  = tostring(var.reservation_expiration_max_run_seconds)
      AWS_LAMBDA_LOG_LEVEL                    = "INFO"
      AWS_LAMBDA_LOG_FORMAT                   = "Text"
    }
  }

  lifecycle {
    precondition {
      condition     = var.job_lambda_timeout_seconds > var.reservation_expiration_max_run_seconds
      error_message = "job_lambda_timeout_seconds must be greater than reservation_expiration_max_run_seconds; the run-duration limit is checked only before starting each batch."
    }
  }

  depends_on = [
    aws_cloudwatch_log_group.job,
    aws_iam_role_policy.job_lambda_logs,
    aws_iam_role_policy.job_lambda_network,
  ]
}
