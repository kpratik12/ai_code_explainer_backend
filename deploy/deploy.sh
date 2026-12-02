#!/usr/bin/env bash
# Build, push and deploy a release to EC2.
# Usage: deploy/deploy.sh [tag]    (default tag: the backend repo's short git SHA)
# The frontend repo must be cloned next to this one, or set FRONTEND_DIR.
# Needs: aws CLI (credentials for the target account), docker, terraform, git.
set -euo pipefail

BACKEND_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
FRONTEND_DIR="$(cd "${FRONTEND_DIR:-$BACKEND_DIR/../frontend}" && pwd)"
cd "$BACKEND_DIR"

for repo in "$BACKEND_DIR" "$FRONTEND_DIR"; do
  if [ -n "$(git -C "$repo" status --porcelain -- .)" ]; then
    echo "Working tree is dirty in $repo; commit first so the tag matches the code." >&2
    exit 1
  fi
done

TAG="${1:-$(git rev-parse --short HEAD)}"
tf() { terraform -chdir=deploy/terraform output -raw "$1"; }

REGION="$(tf region)"
REGISTRY="$(tf ecr_registry)"
BUCKET="$(tf artifacts_bucket)"
INSTANCE="$(tf instance_id)"
CADDY_MODE="$(tf caddy_mode)"   # cloudfront | domain

echo "==> Logging in to ECR"
aws ecr get-login-password --region "$REGION" | docker login --username AWS --password-stdin "$REGISTRY"

echo "==> Building and pushing images ($TAG)"
docker build --platform linux/amd64 -t "$REGISTRY/code-explainer-api:$TAG" .
# Same-origin: Caddy routes /api/* to the backend, so the frontend uses relative URLs.
docker build --platform linux/amd64 --build-arg VITE_API_BASE_URL="$(tf url)" \
  -t "$REGISTRY/code-explainer-web:$TAG" "$FRONTEND_DIR"
docker push "$REGISTRY/code-explainer-api:$TAG"
docker push "$REGISTRY/code-explainer-web:$TAG"

echo "==> Uploading compose file and Caddyfile"
aws s3 cp --region "$REGION" deploy/docker-compose.prod.yml "s3://$BUCKET/deploy/docker-compose.prod.yml"
aws s3 cp --region "$REGION" "deploy/Caddyfile.$CADDY_MODE" "s3://$BUCKET/deploy/Caddyfile"

echo "==> Deploying on $INSTANCE"
CMD_ID="$(aws ssm send-command --region "$REGION" \
  --instance-ids "$INSTANCE" \
  --document-name AWS-RunShellScript \
  --comment "deploy $TAG" \
  --parameters "commands=[\"/opt/code-explainer/deploy.sh $TAG\"],executionTimeout=[\"900\"]" \
  --query Command.CommandId --output text)"

aws ssm wait command-executed --region "$REGION" --command-id "$CMD_ID" --instance-id "$INSTANCE" || true

read -r STATUS < <(aws ssm get-command-invocation --region "$REGION" \
  --command-id "$CMD_ID" --instance-id "$INSTANCE" --query Status --output text)
aws ssm get-command-invocation --region "$REGION" --command-id "$CMD_ID" --instance-id "$INSTANCE" \
  --query '[StandardOutputContent,StandardErrorContent]' --output text

if [ "$STATUS" != "Success" ]; then
  echo "Deploy FAILED ($STATUS). Roll back with: deploy/deploy.sh <previous-tag>" >&2
  exit 1
fi
echo "==> Live: $(tf url)"
