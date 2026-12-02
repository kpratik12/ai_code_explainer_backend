#!/usr/bin/env bash
# Deploy the Cloudflare Worker that fronts the API. Run after `terraform apply`.
# Needs: node/npx, terraform, and a one-time `npx wrangler login`.
set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")"
# Relative on purpose: Windows terraform cannot resolve Git Bash's /c/... absolute paths.
TF_DIR="../terraform"
WRANGLER="npx --yes wrangler@4"

ORIGIN_URL="$(terraform -chdir="$TF_DIR" output -raw origin_url)"

# Piped, so the secret never appears in arguments or shell history.
terraform -chdir="$TF_DIR" output -raw origin_verify | $WRANGLER secret put ORIGIN_VERIFY
$WRANGLER deploy --var "ORIGIN_URL:$ORIGIN_URL"
