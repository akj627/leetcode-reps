#!/usr/bin/env bash
# Deploy LeetCode Reps to AWS (or update it). Your local app is not affected.
#
#   First time:  OWNER_EMAIL=you@example.com bash scripts/deploy-aws.sh
#   Afterwards:  bash scripts/deploy-aws.sh
#   No prompt:   AUTO_APPROVE=1 bash scripts/deploy-aws.sh
#
# Needs: AWS CLI (logged in with `aws configure`), Terraform, Node, Python 3.
set -euo pipefail
cd "$(dirname "$0")/.."

need() { command -v "$1" >/dev/null 2>&1 || { echo "Missing '$1'. Install with: $2" >&2; exit 1; }; }
need aws "brew install awscli   (then: aws configure)"
need terraform "brew tap hashicorp/tap && brew install hashicorp/tap/terraform"
need npm "brew install node"
need python3 "xcode-select --install"
aws sts get-caller-identity >/dev/null || { echo "The AWS CLI isn't logged in. Run: aws configure" >&2; exit 1; }

REGION="${AWS_REGION:-$(aws configure get region 2>/dev/null || true)}"
REGION="${REGION:-us-east-1}"
export AWS_REGION="$REGION" AWS_DEFAULT_REGION="$REGION"

TFVARS=infra/terraform.tfvars
if [ ! -f "$TFVARS" ]; then
  if [ -z "${OWNER_EMAIL:-}" ]; then
    echo "First deploy needs your email (for sign-in and reminders):" >&2
    echo "  OWNER_EMAIL=you@example.com bash scripts/deploy-aws.sh" >&2
    exit 1
  fi
  printf 'owner_email = "%s"\nregion      = "%s"\n' "$OWNER_EMAIL" "$REGION" > "$TFVARS"
  echo "Saved settings to $TFVARS (edit it to change time zone or reminder time)."
fi

# Google sign-in needs an OAuth client from Google Cloud Console (README: "Setting up Google sign-in")
if ! grep -q '^google_client_id' "$TFVARS" || ! grep -q '^google_client_secret' "$TFVARS"; then
  DOMAIN="$(terraform -chdir=infra output -raw sign_in_domain 2>/dev/null || true)"
  echo "Sign-in is with Google, so first create a Google OAuth client:" >&2
  echo "  https://console.cloud.google.com/apis/credentials  ->  Create credentials  ->  OAuth client ID  ->  Web application" >&2
  if [ -n "$DOMAIN" ]; then
    echo "  Authorized JavaScript origins:  https://$DOMAIN" >&2
    echo "  Authorized redirect URIs:       https://$DOMAIN/oauth2/idpresponse" >&2
  else
    echo "  (the two URLs to paste are printed after the first deploy; see README)" >&2
  fi
  echo "Then add these two lines to $TFVARS and run this script again:" >&2
  echo '  google_client_id     = "....apps.googleusercontent.com"' >&2
  echo '  google_client_secret = "GOCSPX-..."' >&2
  exit 1
fi

echo "==> [1/5] Building the web app"
(cd frontend && npm ci --no-audit --no-fund --silent && npm run build --silent)

echo "==> [2/5] Packaging the Lambda code (Linux arm64, Python 3.13)"
[ -d backend/.venv ] || python3 -m venv backend/.venv
PIP=backend/.venv/bin/pip
$PIP install -q --upgrade pip
BUILD=infra/.build/lambda
rm -rf "$BUILD" && mkdir -p "$BUILD"
# Download wheels built for Lambda's OS and CPU, whatever machine this runs on
$PIP install -q -r backend/requirements-lambda.txt --target "$BUILD" \
  --platform manylinux2014_aarch64 --implementation cp --python-version 3.13 --only-binary=:all:
cp -R backend/app "$BUILD/app"
cp -R frontend/dist "$BUILD/frontend_dist"
find "$BUILD" -name __pycache__ -type d -prune -exec rm -rf {} +

echo "==> [3/5] Terraform (review the plan, then type yes)"
terraform -chdir=infra init -input=false >/dev/null
if [ -n "${AUTO_APPROVE:-}" ]; then
  terraform -chdir=infra apply -input=false -auto-approve
else
  terraform -chdir=infra apply -input=false
fi

echo "==> [4/5] Data setup (only acts when needed: first deploy, or moving old data to your account)"
$PIP install -q -r backend/requirements.txt -r backend/requirements-aws.txt
TABLE="$(terraform -chdir=infra output -raw table_name)"
POOL="$(terraform -chdir=infra output -raw user_pool_id)"
OWNER="$(terraform -chdir=infra output -raw owner_email)"
(cd backend && .venv/bin/python -m app.cloud_admin setup --table "$TABLE" --user-pool "$POOL" --owner-email "$OWNER")

echo "==> [5/5] Smoke test"
URL="$(terraform -chdir=infra output -raw app_url)"
for _ in 1 2 3 4 5 6; do
  if curl -fsS "${URL}api/health" >/dev/null; then echo "   ${URL}api/health ok"; break; fi
  echo "   not ready yet, retrying in 10s..."; sleep 10
done

cat <<MSG

Done. Open: $URL

First time only:
  1. Open the link and sign in with the Google account for $(terraform -chdir=infra output -raw owner_email).
     (If you see "Already found an entry" once, the app retries by itself.)
  2. Schedule tab: turn on email reminders, then click Confirm in the email AWS sends.
  3. Schedule tab: copy your Google Calendar subscription link.

Invite someone:  bash scripts/aws-add-user.sh friend@example.com
Logs:            aws logs tail /aws/lambda/$(terraform -chdir=infra output -raw api_function) --follow
MSG
