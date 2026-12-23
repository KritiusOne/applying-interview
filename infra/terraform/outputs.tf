output "api_url" {
  description = "Public base URL of the API Gateway HTTP API default stage."
  value       = aws_apigatewayv2_stage.default.invoke_url
}

output "health_url" {
  description = "Health endpoint URL. It only confirms the application started; it is not a readiness check."
  value       = "${aws_apigatewayv2_stage.default.invoke_url}health"
}

output "api_function_name" {
  description = "API Lambda function name."
  value       = aws_lambda_function.api.function_name
}

output "expiration_job_function_name" {
  description = "Expiration job Lambda function name."
  value       = aws_lambda_function.job.function_name
}

output "api_log_group_name" {
  description = "CloudWatch log group for the API Lambda."
  value       = aws_cloudwatch_log_group.api.name
}

output "expiration_job_log_group_name" {
  description = "CloudWatch log group for the expiration job Lambda."
  value       = aws_cloudwatch_log_group.job.name
}

output "api_access_log_group_name" {
  description = "CloudWatch log group for API Gateway access logs."
  value       = aws_cloudwatch_log_group.api_access.name
}

output "expiration_schedule_name" {
  description = "EventBridge Scheduler schedule name for the expiration job."
  value       = aws_scheduler_schedule.expiration.name
}

output "alarm_topic_arn" {
  description = "SNS topic ARN used by the basic alarms."
  value       = aws_sns_topic.alarms.arn
}
