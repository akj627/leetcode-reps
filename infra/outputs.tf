output "app_url" {
  description = "Open this and sign in."
  value       = "${local.app_url}/"
}

output "table_name" {
  value = aws_dynamodb_table.reps.name
}

output "calendar_feed_url" {
  description = "Google Calendar > Other calendars > From URL. Secret: anyone with it can read your schedule."
  value       = "${local.app_url}/feed/${random_password.calendar_token.result}.ics"
  sensitive   = true
}

output "sign_in_domain" {
  value = local.cognito_domain
}

output "api_function" {
  description = "For logs: aws logs tail /aws/lambda/<this> --follow"
  value       = aws_lambda_function.api.function_name
}
