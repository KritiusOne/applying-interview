resource "aws_iam_role" "scheduler" {
  name = local.scheduler_role_name
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect = "Allow"
        Action = "sts:AssumeRole"
        Principal = {
          Service = "scheduler.amazonaws.com"
        }
        Condition = {
          StringEquals = {
            "aws:SourceAccount" = data.aws_caller_identity.current.account_id
            "aws:SourceArn"     = "arn:${data.aws_partition.current.partition}:scheduler:${var.aws_region}:${data.aws_caller_identity.current.account_id}:schedule/default/${local.scheduler_name}"
          }
        }
      }
    ]
  })
}

resource "aws_iam_role_policy" "scheduler_invoke_job" {
  name = "${local.scheduler_name}-invoke"
  role = aws_iam_role.scheduler.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect   = "Allow"
        Action   = "lambda:InvokeFunction"
        Resource = aws_lambda_function.job.arn
      }
    ]
  })
}

resource "aws_scheduler_schedule" "expiration" {
  name        = local.scheduler_name
  description = "Invokes the bounded expiration job every minute; the handler applies the configured effective interval."
  state       = var.scheduler_enabled ? "ENABLED" : "DISABLED"

  schedule_expression = "rate(1 minute)"

  flexible_time_window {
    mode = "OFF"
  }

  target {
    arn      = aws_lambda_function.job.arn
    role_arn = aws_iam_role.scheduler.arn

    retry_policy {
      maximum_retry_attempts = 0
    }
  }

  depends_on = [aws_iam_role_policy.scheduler_invoke_job]
}
