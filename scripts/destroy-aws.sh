#!/usr/bin/env bash
# Delete everything this app created in AWS, including your cloud progress.
# Your local app and backend/data/reps.db are not touched.
set -euo pipefail
cd "$(dirname "$0")/.."
read -r -p "This deletes the AWS app AND its saved progress. Type 'delete' to continue: " ok
[ "$ok" = "delete" ] || { echo "Cancelled."; exit 1; }
terraform -chdir=infra apply -input=false -auto-approve -var protect_data=false \
  -target=aws_dynamodb_table.reps   # turn off deletion protection first
terraform -chdir=infra destroy -input=false -var protect_data=false
