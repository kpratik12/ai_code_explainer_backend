# Free HTTPS URL (https://<id>.cloudfront.net) in front of the EC2 instance.
# CloudFront terminates TLS; Caddy serves plain HTTP on :80 and only accepts requests carrying the
# secret X-Origin-Verify header that this distribution adds. Port 80 is open only to CloudFront.

data "aws_ec2_managed_prefix_list" "cloudfront" {
  name = "com.amazonaws.global.cloudfront.origin-facing"
}

data "aws_cloudfront_cache_policy" "disabled" {
  name = "Managed-CachingDisabled"
}

data "aws_cloudfront_cache_policy" "optimized" {
  name = "Managed-CachingOptimized"
}

resource "random_password" "origin_verify" {
  count   = var.use_cloudfront ? 1 : 0
  length  = 48
  special = false
}

resource "aws_ssm_parameter" "origin_verify" {
  count = var.use_cloudfront ? 1 : 0
  name  = "${local.param_path}/ORIGIN_VERIFY"
  type  = "SecureString"
  value = random_password.origin_verify[0].result
}

resource "aws_vpc_security_group_ingress_rule" "cloudfront_http" {
  count             = var.use_cloudfront ? 1 : 0
  security_group_id = aws_security_group.app.id
  prefix_list_id    = data.aws_ec2_managed_prefix_list.cloudfront.id
  ip_protocol       = "tcp"
  from_port         = 80
  to_port           = 80
  description       = "CloudFront origin-facing only"
}

# Forward everything the app needs, plus the unspoofable viewer IP for rate limiting.
resource "aws_cloudfront_origin_request_policy" "app" {
  count = var.use_cloudfront ? 1 : 0
  name  = "${local.name}-app"

  cookies_config {
    cookie_behavior = "all"
  }
  headers_config {
    header_behavior = "allViewerAndWhitelistCloudFront"
    headers {
      items = ["CloudFront-Viewer-Address"]
    }
  }
  query_strings_config {
    query_string_behavior = "all"
  }
}

resource "aws_cloudfront_distribution" "app" {
  count           = var.use_cloudfront ? 1 : 0
  enabled         = true
  is_ipv6_enabled = true
  http_version    = "http2and3"
  price_class     = "PriceClass_200" # includes India
  comment         = local.name

  origin {
    origin_id   = "ec2"
    domain_name = aws_eip.app.public_dns

    custom_origin_config {
      http_port                = 80
      https_port               = 443
      origin_protocol_policy   = "http-only"
      origin_ssl_protocols     = ["TLSv1.2"]
      origin_read_timeout      = 60 # LLM calls + one fallback can exceed the 30 s default
      origin_keepalive_timeout = 5
    }

    custom_header {
      name  = "X-Origin-Verify"
      value = random_password.origin_verify[0].result
    }
  }

  # API, health checks and the SPA shell (index.html): never cached.
  default_cache_behavior {
    target_origin_id         = "ec2"
    viewer_protocol_policy   = "redirect-to-https"
    allowed_methods          = ["GET", "HEAD", "OPTIONS", "PUT", "POST", "PATCH", "DELETE"]
    cached_methods           = ["GET", "HEAD"]
    compress                 = true
    cache_policy_id          = data.aws_cloudfront_cache_policy.disabled.id
    origin_request_policy_id = aws_cloudfront_origin_request_policy.app[0].id
  }

  # Vite's content-hashed static files: cached at the edge.
  ordered_cache_behavior {
    path_pattern           = "/assets/*"
    target_origin_id       = "ec2"
    viewer_protocol_policy = "redirect-to-https"
    allowed_methods        = ["GET", "HEAD"]
    cached_methods         = ["GET", "HEAD"]
    compress               = true
    cache_policy_id        = data.aws_cloudfront_cache_policy.optimized.id
  }

  restrictions {
    geo_restriction {
      restriction_type = "none"
    }
  }

  viewer_certificate {
    cloudfront_default_certificate = true
  }

  lifecycle {
    precondition {
      condition     = var.domain_name == ""
      error_message = "use_cloudfront serves the free *.cloudfront.net URL; leave domain_name empty."
    }
  }
}
