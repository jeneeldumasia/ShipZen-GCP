#!/usr/bin/env bash
# terraform init against the platform's state bucket, creating the bucket first
# if it isn't there.
#
# State lives in gs://<project>-shipzen-tfstate under the prefix in main.tf. The
# bucket is outside Terraform (like the database backup bucket), so teardowns
# keep it. A few KB of state in us-central1 stays inside the GCS free tier.
# Versioning keeps the last 10 older states to recover from a bad write.
#
# Usage (from ./terraform): bash ../scripts/terraform-init.sh PROJECT_ID
set -euo pipefail

P="${1:-${TF_VAR_gcp_project:-${GCP_PROJECT_ID:-}}}"
: "${P:?usage: terraform-init.sh PROJECT_ID}"
BUCKET="${P}-shipzen-tfstate"

if ! gcloud storage buckets describe "gs://$BUCKET" --project "$P" >/dev/null 2>&1; then
  echo "Creating state bucket gs://$BUCKET"
  gcloud storage buckets create "gs://$BUCKET" --project "$P" --location=us-central1 \
    --default-storage-class=STANDARD --uniform-bucket-level-access \
    --public-access-prevention
  gcloud storage buckets update "gs://$BUCKET" --project "$P" --versioning
  lifecycle=$(mktemp)
  echo '{"rule":[{"action":{"type":"Delete"},"condition":{"isLive":false,"numNewerVersions":10}}]}' > "$lifecycle"
  gcloud storage buckets update "gs://$BUCKET" --project "$P" --lifecycle-file="$lifecycle"
  rm -f "$lifecycle"
fi

terraform init -input=false -backend-config="bucket=$BUCKET"
