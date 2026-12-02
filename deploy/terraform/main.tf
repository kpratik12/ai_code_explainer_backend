locals {
  name         = "${var.project}-${var.environment}"
  param_path   = "/${var.project}/${var.environment}"
  ecr_registry = "${data.aws_caller_identity.current.account_id}.dkr.ecr.${var.region}.amazonaws.com"
  site_address = !var.use_cloudfront && var.domain_name != "" ? var.domain_name : ":80"
  public_url = (
    var.use_cloudfront ? "https://${one(aws_cloudfront_distribution.app[*].domain_name)}" :
    var.domain_name != "" ? "https://${var.domain_name}" : "http://${aws_eip.app.public_ip}"
  )

  # Values the host and Caddy need, on top of var.app_config.
  derived_config = merge(
    {
      CORS_ORIGINS = local.public_url
      SITE_ADDRESS = local.site_address
    },
    var.acme_email != "" ? { ACME_EMAIL = var.acme_email } : {}
  )
}

data "aws_caller_identity" "current" {}

# ---------------------------------------------------------------- network
# Default VPC keeps this simple for a single instance.
data "aws_vpc" "default" {
  default = true
}

data "aws_subnets" "default" {
  filter {
    name   = "vpc-id"
    values = [data.aws_vpc.default.id]
  }
  filter {
    name   = "default-for-az"
    values = ["true"]
  }
}

data "aws_subnet" "selected" {
  id = sort(data.aws_subnets.default.ids)[0]
}

resource "aws_security_group" "app" {
  name        = "${local.name}-app"
  description = "HTTP/HTTPS to Caddy. No SSH: use SSM Session Manager."
  vpc_id      = data.aws_vpc.default.id
}

# Direct access (domain / IP mode). In CloudFront mode these are replaced by the CloudFront-only rule in cloudfront.tf.
resource "aws_vpc_security_group_ingress_rule" "http" {
  for_each          = var.use_cloudfront ? toset([]) : toset(var.allowed_ingress_cidrs)
  security_group_id = aws_security_group.app.id
  cidr_ipv4         = each.value
  ip_protocol       = "tcp"
  from_port         = 80
  to_port           = 80
}

resource "aws_vpc_security_group_ingress_rule" "https" {
  for_each          = var.use_cloudfront ? toset([]) : toset(var.allowed_ingress_cidrs)
  security_group_id = aws_security_group.app.id
  cidr_ipv4         = each.value
  ip_protocol       = "tcp"
  from_port         = 443
  to_port           = 443
}

resource "aws_vpc_security_group_egress_rule" "all" {
  security_group_id = aws_security_group.app.id
  cidr_ipv4         = "0.0.0.0/0"
  ip_protocol       = "-1"
}

# ---------------------------------------------------------------- images, artifacts, logs
resource "aws_ecr_repository" "app" {
  for_each             = toset(["api", "web"])
  name                 = "${var.project}-${each.key}"
  image_tag_mutability = "IMMUTABLE"

  image_scanning_configuration {
    scan_on_push = true
  }
}

resource "aws_ecr_lifecycle_policy" "app" {
  for_each   = aws_ecr_repository.app
  repository = each.value.name
  policy = jsonencode({
    rules = [{
      rulePriority = 1
      description  = "Keep the last 20 images"
      selection = {
        tagStatus   = "any"
        countType   = "imageCountMoreThan"
        countNumber = 20
      }
      action = { type = "expire" }
    }]
  })
}

resource "aws_s3_bucket" "artifacts" {
  bucket = "${local.name}-deploy-${data.aws_caller_identity.current.account_id}"
}

resource "aws_s3_bucket_public_access_block" "artifacts" {
  bucket                  = aws_s3_bucket.artifacts.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_versioning" "artifacts" {
  bucket = aws_s3_bucket.artifacts.id
  versioning_configuration {
    status = "Enabled"
  }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "artifacts" {
  bucket = aws_s3_bucket.artifacts.id
  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256"
    }
  }
}

resource "aws_cloudwatch_log_group" "app" {
  name              = "/${var.project}/${var.environment}"
  retention_in_days = var.log_retention_days
}

# ---------------------------------------------------------------- configuration (SSM)
resource "aws_ssm_parameter" "config" {
  for_each = merge(var.app_config, local.derived_config)
  name     = "${local.param_path}/${each.key}"
  type     = "String"
  value    = each.value
}

# ---------------------------------------------------------------- compute
data "aws_ssm_parameter" "al2023" {
  name = "/aws/service/ami-amazon-linux-latest/al2023-ami-kernel-default-x86_64"
}

resource "aws_ebs_volume" "data" {
  availability_zone = data.aws_subnet.selected.availability_zone
  size              = var.data_volume_size_gb
  type              = "gp3"
  encrypted         = true

  tags = {
    Name     = "${local.name}-data"
    Snapshot = "${local.name}-data"
  }

  # Holds the SQLite database. Remove this guard only on purpose.
  lifecycle {
    prevent_destroy = true
  }
}

resource "aws_instance" "app" {
  ami                         = data.aws_ssm_parameter.al2023.value
  instance_type               = var.instance_type
  subnet_id                   = data.aws_subnet.selected.id
  vpc_security_group_ids      = [aws_security_group.app.id]
  iam_instance_profile        = aws_iam_instance_profile.app.name
  associate_public_ip_address = true

  metadata_options {
    http_tokens                 = "required"
    http_put_response_hop_limit = 1
  }

  root_block_device {
    volume_size = var.root_volume_size_gb
    volume_type = "gp3"
    encrypted   = true
  }

  user_data = templatefile("${path.module}/templates/user_data.sh.tftpl", {
    project          = var.project
    environment      = var.environment
    region           = var.region
    compose_version  = var.compose_version
    volume_id        = aws_ebs_volume.data.id
    volume_serial    = replace(aws_ebs_volume.data.id, "-", "")
    param_path       = local.param_path
    artifacts_bucket = aws_s3_bucket.artifacts.bucket
    ecr_registry     = local.ecr_registry
    log_group        = aws_cloudwatch_log_group.app.name
  })

  tags = {
    Name = local.name
  }

  # New AMIs are picked up by replacing the instance on purpose, not on every plan.
  lifecycle {
    ignore_changes = [ami, user_data]
  }
}

resource "aws_volume_attachment" "data" {
  device_name                    = "/dev/sdf"
  volume_id                      = aws_ebs_volume.data.id
  instance_id                    = aws_instance.app.id
  stop_instance_before_detaching = true
}

resource "aws_eip" "app" {
  domain   = "vpc"
  instance = aws_instance.app.id

  tags = {
    Name = local.name
  }
}

# ---------------------------------------------------------------- daily snapshots of the data disk
resource "aws_iam_role" "dlm" {
  name = "${local.name}-dlm"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "dlm.amazonaws.com" }
      Action    = "sts:AssumeRole"
    }]
  })
}

resource "aws_iam_role_policy_attachment" "dlm" {
  role       = aws_iam_role.dlm.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AWSDataLifecycleManagerServiceRole"
}

resource "aws_dlm_lifecycle_policy" "data" {
  description        = "${local.name} daily data-disk snapshots"
  execution_role_arn = aws_iam_role.dlm.arn
  state              = "ENABLED"

  policy_details {
    resource_types = ["VOLUME"]
    target_tags = {
      Snapshot = "${local.name}-data"
    }

    schedule {
      name      = "daily"
      copy_tags = true

      create_rule {
        interval      = 24
        interval_unit = "HOURS"
        times         = ["18:30"] # UTC = 00:00 IST
      }

      retain_rule {
        count = var.snapshot_retention_days
      }
    }
  }
}
