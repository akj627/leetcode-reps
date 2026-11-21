# Least privilege: each function can do exactly what its code does, nothing more.

data "aws_iam_policy_document" "lambda_assume" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["lambda.amazonaws.com"]
    }
  }
}

# --- api function: read and write the table; manage each user's reminder subscription

resource "aws_iam_role" "api" {
  name               = "${var.name}-api"
  assume_role_policy = data.aws_iam_policy_document.lambda_assume.json
}

resource "aws_iam_role_policy_attachment" "api_logs" {
  role       = aws_iam_role.api.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole"
}

data "aws_iam_policy_document" "api" {
  statement {
    actions = ["dynamodb:GetItem", "dynamodb:PutItem", "dynamodb:UpdateItem", "dynamodb:DeleteItem",
    "dynamodb:Query", "dynamodb:BatchWriteItem"]
    resources = [aws_dynamodb_table.reps.arn]
  }
  statement {
    actions   = ["sns:Subscribe"]
    resources = [aws_sns_topic.reminders.arn]
  }
  statement {
    # AWS checks these against the topic, not the subscription (IAM's SNS reference lists
    # resource type "topic"). Granting only "<topic>:*" made every status check fail with
    # AccessDenied, so reminders always looked "off". Both are listed to be safe.
    actions   = ["sns:Unsubscribe", "sns:GetSubscriptionAttributes"]
    resources = [aws_sns_topic.reminders.arn, "${aws_sns_topic.reminders.arn}:*"]
  }
  statement { # admin page: who's been invited (read-only)
    actions   = ["cognito-idp:ListUsers"]
    resources = [aws_cognito_user_pool.users.arn]
  }
}

resource "aws_iam_role_policy" "api" {
  name   = "table"
  role   = aws_iam_role.api.id
  policy = data.aws_iam_policy_document.api.json
}

# --- remind function: read the table, note who was reminded, publish to the topic

resource "aws_iam_role" "remind" {
  name               = "${var.name}-remind"
  assume_role_policy = data.aws_iam_policy_document.lambda_assume.json
}

resource "aws_iam_role_policy_attachment" "remind_logs" {
  role       = aws_iam_role.remind.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole"
}

data "aws_iam_policy_document" "remind" {
  statement {
    actions   = ["dynamodb:Query", "dynamodb:GetItem", "dynamodb:UpdateItem"]
    resources = [aws_dynamodb_table.reps.arn]
  }
  statement {
    actions   = ["sns:Publish"]
    resources = [aws_sns_topic.reminders.arn]
  }
}

resource "aws_iam_role_policy" "remind" {
  name   = "table-and-topic"
  role   = aws_iam_role.remind.id
  policy = data.aws_iam_policy_document.remind.json
}

# --- scheduler: allowed to start the remind function

data "aws_iam_policy_document" "scheduler_assume" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["scheduler.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "scheduler" {
  name               = "${var.name}-scheduler"
  assume_role_policy = data.aws_iam_policy_document.scheduler_assume.json
}

data "aws_iam_policy_document" "scheduler" {
  statement {
    actions   = ["lambda:InvokeFunction"]
    resources = [aws_lambda_function.remind.arn]
  }
}

resource "aws_iam_role_policy" "scheduler" {
  name   = "invoke-remind"
  role   = aws_iam_role.scheduler.id
  policy = data.aws_iam_policy_document.scheduler.json
}

# --- sign-in check: look up invited accounts and link Google logins to them

resource "aws_iam_role" "signin_check" {
  name               = "${var.name}-signin-check"
  assume_role_policy = data.aws_iam_policy_document.lambda_assume.json
}

resource "aws_iam_role_policy_attachment" "signin_check_logs" {
  role       = aws_iam_role.signin_check.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole"
}

data "aws_iam_policy_document" "signin_check" {
  statement {
    actions   = ["cognito-idp:ListUsers", "cognito-idp:AdminLinkProviderForUser"]
    resources = [aws_cognito_user_pool.users.arn]
  }
}

resource "aws_iam_role_policy" "signin_check" {
  name   = "find-and-link-users"
  role   = aws_iam_role.signin_check.id
  policy = data.aws_iam_policy_document.signin_check.json
}
