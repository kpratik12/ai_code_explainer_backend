# Shared secret between the Cloudflare Worker (deploy/cloudflare-worker) and Caddy. The Worker
# adds it as X-Origin-Verify on every request; Caddy rejects requests without it. The Cloudflare
# edge ranges are shared by every Cloudflare customer, so the security group alone is not enough.

resource "random_password" "origin_verify" {
  length  = 48
  special = false
}

resource "aws_ssm_parameter" "origin_verify" {
  name  = "${local.param_path}/ORIGIN_VERIFY"
  type  = "SecureString"
  value = random_password.origin_verify.result
}
