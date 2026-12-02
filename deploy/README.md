# Hosting on AWS EC2

Single EC2 instance (SQLite + one backend process, by design), with:

- **Caddy**: HTTPS (Let's Encrypt), routes `/api/*` to FastAPI and everything else to the frontend
- **Persistent encrypted EBS disk** at `/data` (SQLite, app backups, TLS certs), with daily snapshots kept 14 days
- **ECR** for images, **S3** for the compose file and Caddyfile, **SSM Parameter Store** for config and the Groq key
- **No SSH**: shell access through SSM Session Manager, deploys through SSM Run Command
- **CloudWatch Logs** for all containers

## 1. Provision (once)

```bash
cd deploy/terraform
cp terraform.tfvars.example terraform.tfvars   # set domain_name / acme_email, or leave domain empty
terraform init
terraform apply
```

## 2. Add the Groq key (once, never in Terraform or git)

```bash
aws ssm put-parameter --region ap-south-1 --type SecureString \
  --name "$(terraform output -raw ssm_param_path)/GROQ_API_KEY" --value 'gsk_...'
```

## 3. DNS (if using a domain)

Create an **A record** for `domain_name` pointing to `terraform output -raw public_ip`. Caddy gets the certificate on the first request after DNS resolves.

## 4. Deploy

```bash
git commit ...                 # deploys need a clean tree
deploy/deploy.sh         # tag = git short SHA
deploy/deploy.sh 1a2b3c4 # roll back / redeploy a previous tag
```

Each deploy pulls images, refreshes `.env` from SSM, backs up SQLite, runs migrations, restarts the stack, and waits for `/healthz`. Expect a few seconds of downtime per deploy (single instance).

## Operations

| Task | Command |
| --- | --- |
| Shell on the host | `aws ssm start-session --target $(terraform output -raw instance_id)` |
| Logs | CloudWatch log group `/code-explainer/production`, or `docker compose logs -f` in `/opt/code-explainer` |
| Change a setting | `aws ssm put-parameter --overwrite --name /code-explainer/production/<KEY> --value ...` then redeploy the current tag |
| Restore a backup | stop `api`, copy a file from `/data/backups` over `/data/app.db`, start `api` |
| Restore the disk | create a volume from a DLM snapshot, swap it in for `aws_ebs_volume.data` |

## App requirements this setup assumes

- The backend image has `python -m app.scripts.backup`, and runs `alembic upgrade head` from its working directory.
- The frontend's `env.ts` accepts an empty `VITE_API_BASE_URL` (same-origin relative URLs).
- The frontend image listens on 8080, the backend on 8000.
