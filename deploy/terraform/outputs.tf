output "url" {
  description = "Public URL of the app."
  value       = local.public_url
}

output "caddy_mode" {
  description = "Which Caddyfile deploy.sh uploads."
  value       = var.use_cloudfront ? "cloudfront" : "domain"
}

output "public_ip" {
  description = "Elastic IP. Point your domain's A record here."
  value       = aws_eip.app.public_ip
}

output "name_servers" {
  description = "Set these at your domain registrar (only when Terraform created the hosted zone)."
  value       = local.use_route53 && var.create_hosted_zone ? aws_route53_zone.this[0].name_servers : []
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
