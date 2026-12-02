#!/usr/bin/env bash
# Build, push and deploy a backend release to EC2.
# Usage: deploy/deploy.sh [tag]    (default tag: the short git SHA)
# Needs: aws CLI (credentials for the target account), docker, terraform, git.
set -euo pipefail

BACKEND_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$BACKEND_DIR"

if [ -n "$(git status --porcelain -- .)" ]; then
  echo "Working tree is dirty; commit first so the tag matches the code." >&2
  exit 1
fi

TAG="${1:-$(git rev-parse --short HEAD)}"
tf() { terraform -chdir=deploy/terraform output -raw "$1"; }

REGION="$(tf region)"
REGISTRY="$(tf ecr_registry)"
BUCKET="$(tf artifacts_bucket)"
INSTANCE="$(tf instance_id)"
IMAGE="$REGISTRY/code-explainer-api:$TAG"

echo "==> Logging in to ECR"
aws ecr get-login-password --region "$REGION" | docker login --username AWS --password-stdin "$REGISTRY"

# Tags are immutable in ECR: reuse an existing image (rollback / redeploy) instead of rebuilding.
if aws ecr describe-images --region "$REGION" --repository-name code-explainer-api \
  --image-ids imageTag="$TAG" >/dev/null 2>&1; then
  echo "==> Image $TAG already in ECR, skipping build"
else
  echo "==> Building and pushing $IMAGE"
  docker build --platform linux/amd64 -t "$IMAGE" .
  docker push "$IMAGE"
fi

echo "==> Uploading compose file and Caddyfile"
aws s3 cp --region "$REGION" deploy/docker-compose.prod.yml "s3://$BUCKET/deploy/docker-compose.prod.yml"
aws s3 cp --region "$REGION" deploy/Caddyfile.worker "s3://$BUCKET/deploy/Caddyfile"

echo "==> Deploying on $INSTANCE"
CMD_ID="$(aws ssm send-command --region "$REGION" \
  --instance-ids "$INSTANCE" \
  --document-name AWS-RunShellScript \
  --comment "deploy $TAG" \
  --parameters "commands=[\"/opt/code-explainer/deploy.sh $TAG\"],executionTimeout=[\"900\"]" \
  --query Command.CommandId --output text)"

aws ssm wait command-executed --region "$REGION" --command-id "$CMD_ID" --instance-id "$INSTANCE" || true

# tr: the Windows aws CLI ends output with \r, which would break the comparison below.
STATUS="$(aws ssm get-command-invocation --region "$REGION" \
  --command-id "$CMD_ID" --instance-id "$INSTANCE" --query Status --output text | tr -d '\r')"
aws ssm get-command-invocation --region "$REGION" --command-id "$CMD_ID" --instance-id "$INSTANCE" \
  --query '[StandardOutputContent,StandardErrorContent]' --output text

if [ "$STATUS" != "Success" ]; then
  echo "Deploy FAILED ($STATUS). Roll back with: deploy/deploy.sh <previous-tag>" >&2
  exit 1
fi
echo "==> Origin updated. Public URL: the Worker's *.workers.dev address (deploy/cloudflare-worker)."
