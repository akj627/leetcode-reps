# LeetRepeat on AWS. Request flow:
#
#   Browser ──HTTPS──▶ API Gateway (HTTP API)
#                        ├─ /api/*        Cognito JWT checked here, then ─┐
#                        ├─ /feed/{file}  no login (secret link)          ├─▶ Lambda "api" (FastAPI) ─▶ DynamoDB
#                        └─ everything else: the web page                 ┘
#
#   EventBridge Scheduler (every 30 min) ─▶ Lambda "remind" ─▶ SNS topic ─▶ each user's email,
#   at the time and in the time zone each user picked (once a day)
#
# Several people can use it: question lists are shared, progress is per Cognito user.
# Sign-in is "Sign in with Google" only, and invite-only: scripts/aws-add-user.sh
# creates a password-less account, and the sign-in check (Lambda "signin-check")
# links a person's Google login to it, or turns them away if there's none.
# Each person turns on their own reminder email in the app (that creates their SNS
# subscription, filtered to their messages only).
#
# Nothing runs while idle; every piece bills per use.

locals {
  app_url        = aws_apigatewayv2_api.http.api_endpoint # https://<id>.execute-api.<region>.amazonaws.com
  cognito_domain = "${aws_cognito_user_pool_domain.auth.domain}.auth.${var.region}.amazoncognito.com"
}

resource "random_string" "suffix" { # Cognito domain prefixes are global, so make ours unique
  length  = 6
  special = false
  upper   = false
}

# ---------------------------------------------------------------- data

resource "aws_dynamodb_table" "reps" {
  name         = var.name
  billing_mode = "PAY_PER_REQUEST" # pay per read/write, nothing while idle
  hash_key     = "PK"
  range_key    = "SK"

  attribute {
    name = "PK"
    type = "S"
  }
  attribute {
    name = "SK"
    type = "S"
  }

  point_in_time_recovery { # restore to any second in the last 35 days; costs fractions of a cent for this much data
    enabled = true
  }

  deletion_protection_enabled = var.protect_data
}

# ---------------------------------------------------------------- code

data "archive_file" "lambda" {
  type        = "zip"
  source_dir  = "${path.module}/${var.build_dir}"
  output_path = "${path.module}/.build/lambda.zip"
}

resource "aws_cloudwatch_log_group" "api" {
  name              = "/aws/lambda/${var.name}-api"
  retention_in_days = 14
}

resource "aws_cloudwatch_log_group" "remind" {
  name              = "/aws/lambda/${var.name}-remind"
  retention_in_days = 14
}

resource "aws_lambda_function" "api" {
  function_name    = "${var.name}-api"
  role             = aws_iam_role.api.arn
  filename         = data.archive_file.lambda.output_path
  source_code_hash = data.archive_file.lambda.output_base64sha256 # redeploys only when the code changed
  handler          = "app.lambda_handler.api"
  runtime          = "python3.13"
  architectures    = ["arm64"] # Graviton: ~20% cheaper than x86
  memory_size      = 512       # more memory also means more CPU: faster cold starts
  timeout          = 15

  environment {
    variables = {
      STORAGE            = "dynamodb"
      TABLE_NAME         = aws_dynamodb_table.reps.name
      APP_TIMEZONE       = var.timezone
      APP_URL            = local.app_url
      REMINDER_TIME      = var.reminder_time
      REMINDER_TOPIC_ARN = aws_sns_topic.reminders.arn # the app subscribes each user who turns reminders on
      COGNITO_DOMAIN     = local.cognito_domain
      COGNITO_CLIENT_ID  = aws_cognito_user_pool_client.web.id
      COGNITO_PROVIDER   = aws_cognito_identity_provider.google.provider_name # skip Cognito's page, go straight to Google
      USER_POOL_ID       = aws_cognito_user_pool.users.id # admin page: list everyone you invited
      ADMIN_EMAILS       = lower(var.owner_email)         # who may open /admin (comma-separated)
      FRONTEND_DIST      = "/var/task/frontend_dist"
    }
  }

  depends_on = [aws_cloudwatch_log_group.api]
}

resource "aws_lambda_function" "remind" {
  function_name    = "${var.name}-remind"
  role             = aws_iam_role.remind.arn
  filename         = data.archive_file.lambda.output_path
  source_code_hash = data.archive_file.lambda.output_base64sha256
  handler          = "app.remind_cloud.handler"
  runtime          = "python3.13"
  architectures    = ["arm64"]
  memory_size      = 256
  timeout          = 30

  environment {
    variables = {
      STORAGE            = "dynamodb"
      TABLE_NAME         = aws_dynamodb_table.reps.name
      APP_TIMEZONE       = var.timezone
      APP_URL            = local.app_url
      REMINDER_TIME      = var.reminder_time
      REMINDER_TOPIC_ARN = aws_sns_topic.reminders.arn
    }
  }

  depends_on = [aws_cloudwatch_log_group.remind]
}

# ---------------------------------------------------------------- web: API Gateway

resource "aws_apigatewayv2_api" "http" {
  name          = var.name
  protocol_type = "HTTP"
}

resource "aws_apigatewayv2_integration" "api" {
  api_id                 = aws_apigatewayv2_api.http.id
  integration_type       = "AWS_PROXY"
  integration_uri        = aws_lambda_function.api.invoke_arn
  payload_format_version = "2.0"
}

resource "aws_apigatewayv2_authorizer" "cognito" {
  api_id           = aws_apigatewayv2_api.http.id
  name             = "cognito"
  authorizer_type  = "JWT"
  identity_sources = ["$request.header.Authorization"]

  jwt_configuration { # API Gateway checks signature, expiry, issuer and client id; bad tokens never reach Lambda
    issuer   = "https://cognito-idp.${var.region}.amazonaws.com/${aws_cognito_user_pool.users.id}"
    audience = [aws_cognito_user_pool_client.web.id]
  }
}

# The most specific route wins, so /api/health beats /api/{proxy+}.
resource "aws_apigatewayv2_route" "api" {
  api_id             = aws_apigatewayv2_api.http.id
  route_key          = "ANY /api/{proxy+}"
  target             = "integrations/${aws_apigatewayv2_integration.api.id}"
  authorization_type = "JWT"
  authorizer_id      = aws_apigatewayv2_authorizer.cognito.id
}

resource "aws_apigatewayv2_route" "health" {
  api_id    = aws_apigatewayv2_api.http.id
  route_key = "GET /api/health"
  target    = "integrations/${aws_apigatewayv2_integration.api.id}"
}

resource "aws_apigatewayv2_route" "feed" {
  api_id    = aws_apigatewayv2_api.http.id
  route_key = "GET /feed/{file}"
  target    = "integrations/${aws_apigatewayv2_integration.api.id}"
}

resource "aws_apigatewayv2_route" "web" { # the page, its JS/CSS, and /config.json
  api_id    = aws_apigatewayv2_api.http.id
  route_key = "$default"
  target    = "integrations/${aws_apigatewayv2_integration.api.id}"
}

resource "aws_apigatewayv2_stage" "default" {
  api_id      = aws_apigatewayv2_api.http.id
  name        = "$default"
  auto_deploy = true

  default_route_settings { # caps traffic, which caps the bill if the URL ever leaks
    throttling_rate_limit  = 10
    throttling_burst_limit = 20
  }
}

resource "aws_lambda_permission" "apigw" {
  statement_id  = "AllowApiGateway"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.api.function_name
  principal     = "apigateway.amazonaws.com"
  source_arn    = "${aws_apigatewayv2_api.http.execution_arn}/*/*"
}

# ---------------------------------------------------------------- login: Cognito

resource "aws_cognito_user_pool" "users" {
  name                     = var.name
  username_attributes      = ["email"]
  auto_verified_attributes = ["email"]

  lambda_config { # runs on someone's first Google sign-in: invited? then link, else refuse
    pre_sign_up = aws_lambda_function.signin_check.arn
  }

  admin_create_user_config {
    allow_admin_create_user_only = true # no public sign-up: you invite people (scripts/aws-add-user.sh)

    invite_message_template { # unused now: invites are created silently (Google sign-in only)
      email_subject = "Your LeetCode Reps sign-in"
      email_message = "Sign in at ${local.app_url} with username {username} and temporary password {####}. You'll choose a new password the first time."
      sms_message   = "LeetCode Reps: username {username}, temporary password {####}"
    }
  }

  password_policy {
    minimum_length                   = 12
    require_lowercase                = true
    require_uppercase                = true
    require_numbers                  = true
    require_symbols                  = false
    temporary_password_validity_days = 7
  }

  account_recovery_setting {
    recovery_mechanism {
      name     = "verified_email"
      priority = 1
    }
  }
}

resource "aws_cognito_user_pool_domain" "auth" { # hosts Cognito's sign-in page
  domain       = "${var.name}-${random_string.suffix.result}"
  user_pool_id = aws_cognito_user_pool.users.id
}

# "Sign in with Google". The client id and secret come from the OAuth client you create
# in Google Cloud Console (README: "Setting up Google sign-in").
resource "aws_cognito_identity_provider" "google" {
  user_pool_id  = aws_cognito_user_pool.users.id
  provider_name = "Google"
  provider_type = "Google"

  provider_details = {
    client_id        = var.google_client_id
    client_secret    = var.google_client_secret
    authorize_scopes = "openid email profile"
    # AWS fills in the rest itself; listing them keeps every plan from showing a change
    attributes_url                = "https://people.googleapis.com/v1/people/me?personFields="
    attributes_url_add_attributes = "true"
    authorize_url                 = "https://accounts.google.com/o/oauth2/v2/auth"
    oidc_issuer                   = "https://accounts.google.com"
    token_request_method          = "POST"
    token_url                     = "https://www.googleapis.com/oauth2/v4/token"
  }

  attribute_mapping = { # Google's fields -> Cognito's
    email          = "email"
    email_verified = "email_verified"
    username       = "sub"
  }
}

resource "aws_cognito_user_pool_client" "web" {
  name                                 = "web"
  user_pool_id                         = aws_cognito_user_pool.users.id
  generate_secret                      = false # a browser app can't keep a secret; PKCE replaces it
  allowed_oauth_flows_user_pool_client = true
  allowed_oauth_flows                  = ["code"]
  allowed_oauth_scopes                 = ["openid", "email"]
  supported_identity_providers         = [aws_cognito_identity_provider.google.provider_name] # Google only, no passwords
  callback_urls                        = ["${local.app_url}/"]
  logout_urls                          = ["${local.app_url}/"]
  explicit_auth_flows                  = ["ALLOW_REFRESH_TOKEN_AUTH"]
  prevent_user_existence_errors        = "ENABLED"

  access_token_validity  = 1
  id_token_validity      = 1
  refresh_token_validity = 30
  token_validity_units {
    access_token  = "hours"
    id_token      = "hours"
    refresh_token = "days"
  }
}

resource "aws_cognito_user" "owner" { # you: the first invite. Your Google login gets linked to this account
  user_pool_id = aws_cognito_user_pool.users.id
  username     = var.owner_email
  attributes = {
    email          = var.owner_email
    email_verified = "true"
  }
  desired_delivery_mediums = ["EMAIL"]

  lifecycle {
    # Once your Google login is linked, Cognito adds fields of its own (e.g. "identities")
    # and updates email from Google. Leave them to Cognito instead of trying to undo them.
    ignore_changes = [attributes, desired_delivery_mediums]
  }
}

# The sign-in check. Its own small function (no web app, no database), so it starts fast.
resource "aws_cloudwatch_log_group" "signin_check" {
  name              = "/aws/lambda/${var.name}-signin-check"
  retention_in_days = 14
}

resource "aws_lambda_function" "signin_check" {
  function_name    = "${var.name}-signin-check"
  role             = aws_iam_role.signin_check.arn
  filename         = data.archive_file.lambda.output_path
  source_code_hash = data.archive_file.lambda.output_base64sha256
  handler          = "app.cognito_triggers.pre_sign_up"
  runtime          = "python3.13"
  architectures    = ["arm64"]
  memory_size      = 256
  timeout          = 5 # Cognito waits at most 5 seconds for a trigger

  depends_on = [aws_cloudwatch_log_group.signin_check]
}

resource "aws_lambda_permission" "cognito" {
  statement_id  = "AllowCognito"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.signin_check.function_name
  principal     = "cognito-idp.amazonaws.com"
  source_arn    = aws_cognito_user_pool.users.arn
}

# ---------------------------------------------------------------- reminders

# One topic for everyone. Subscriptions aren't in Terraform: each user creates their own
# from the app, with a filter policy so they only receive messages tagged with their id.
resource "aws_sns_topic" "reminders" {
  name = "${var.name}-reminders"
}

# Every 30 minutes, the reminder checks who's at their chosen time right now. About 1,440
# runs a month, inside Lambda's free tier, and each run takes well under a second.
resource "aws_scheduler_schedule" "daily" {
  name                = "${var.name}-daily-reminder"
  schedule_expression = "cron(0,30 * * * ? *)"

  flexible_time_window {
    mode = "OFF"
  }

  target {
    arn      = aws_lambda_function.remind.arn
    role_arn = aws_iam_role.scheduler.arn
  }
}
