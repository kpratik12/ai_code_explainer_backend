# Optional DNS for domain_name, managed in Route 53.
#   manage_dns = false                            -> you create the A record yourself at your registrar
#   manage_dns = true, create_hosted_zone = false -> use an existing Route 53 hosted zone for hosted_zone_name
#   manage_dns = true, create_hosted_zone = true  -> create the zone; then set its name servers at your registrar

locals {
  use_route53 = var.manage_dns && var.domain_name != ""
  zone_id = local.use_route53 ? (
    var.create_hosted_zone ? aws_route53_zone.this[0].zone_id : data.aws_route53_zone.existing[0].zone_id
  ) : null
}

resource "aws_route53_zone" "this" {
  count = local.use_route53 && var.create_hosted_zone ? 1 : 0
  name  = var.hosted_zone_name

  lifecycle {
    prevent_destroy = true
  }
}

data "aws_route53_zone" "existing" {
  count        = local.use_route53 && !var.create_hosted_zone ? 1 : 0
  name         = var.hosted_zone_name
  private_zone = false
}

resource "aws_route53_record" "app" {
  count   = local.use_route53 ? 1 : 0
  zone_id = local.zone_id
  name    = var.domain_name
  type    = "A"
  ttl     = 300
  records = [aws_eip.app.public_ip]
}

# Only Let's Encrypt may issue certificates for this name.
resource "aws_route53_record" "caa" {
  count   = local.use_route53 ? 1 : 0
  zone_id = local.zone_id
  name    = var.domain_name
  type    = "CAA"
  ttl     = 3600
  records = ["0 issue \"letsencrypt.org\""]
}
