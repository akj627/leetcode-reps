#!/usr/bin/env bash
# Invite someone to the AWS app. Use the email of their Google account; they sign in
# with "Sign in with Google" and get their own progress, calendar link and reminder email.
# Nothing is emailed to them: send them the link yourself.
#   bash scripts/aws-add-user.sh friend@example.com
set -euo pipefail
cd "$(dirname "$0")/.."
EMAIL="${1:?Usage: bash scripts/aws-add-user.sh friend@example.com}"
REGION="${AWS_REGION:-$(aws configure get region 2>/dev/null || true)}"
export AWS_DEFAULT_REGION="${REGION:-us-east-1}"
POOL="$(terraform -chdir=infra output -raw user_pool_id)"
(cd backend && .venv/bin/python -m app.cloud_admin add-user --user-pool "$POOL" --email "$EMAIL")
echo "They sign in at: $(terraform -chdir=infra output -raw app_url)"
