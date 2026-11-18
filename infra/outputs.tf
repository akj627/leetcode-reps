output "app_url" {
  description = "Open this and sign in."
  value       = "${local.app_url}/"
}

output "table_name" {
  value = aws_dynamodb_table.reps.name
}

output "user_pool_id" {
  description = "For inviting people: scripts/aws-add-user.sh reads it."
  value       = aws_cognito_user_pool.users.id
}

output "owner_email" {
  value = var.owner_email
}

output "sign_in_domain" {
  value = local.cognito_domain
}

output "api_function" {
  description = "For logs: aws logs tail /aws/lambda/<this> --follow"
  value       = aws_lambda_function.api.function_name
}

output "google_redirect_uri" {
  description = "Paste into Google Cloud Console > your OAuth client > Authorized redirect URIs."
  value       = "https://${local.cognito_domain}/oauth2/idpresponse"
}
