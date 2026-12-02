output "origin_url" {
  description = "Origin the Cloudflare Worker forwards to. Reachable only from Cloudflare with the secret header."
  value       = local.origin_url
}

output "origin_verify" {
  description = "Secret the Worker sends as X-Origin-Verify. Read with `terraform output -raw origin_verify`."
  value       = random_password.origin_verify.result
  sensitive   = true
}

output "public_ip" {
  value = aws_eip.app.public_ip
}

output "instance_id" {
  value = aws_instance.app.id
}

output "region" {
  value = var.region
}

output "ecr_registry" {
  value = local.ecr_registry
}

output "artifacts_bucket" {
  value = aws_s3_bucket.artifacts.bucket
}

output "ssm_param_path" {
  description = "Put GROQ_API_KEY here as a SecureString."
  value       = local.param_path
}

output "log_group" {
  value = aws_cloudwatch_log_group.app.name
}
