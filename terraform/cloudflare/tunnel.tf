resource "cloudflare_zero_trust_tunnel_cloudflared" "homelab" {
  account_id = var.account_id
  name       = "homelab"
  # Remotely managed. The provider's default is "local".
  config_src = "cloudflare"
}

data "cloudflare_zero_trust_tunnel_cloudflared_token" "homelab" {
  account_id = var.account_id
  tunnel_id  = cloudflare_zero_trust_tunnel_cloudflared.homelab.id
}

resource "cloudflare_zero_trust_tunnel_cloudflared_config" "homelab" {
  account_id = var.account_id
  tunnel_id  = cloudflare_zero_trust_tunnel_cloudflared.homelab.id

  config = {
    ingress = [
      {
        hostname = "*.${var.domain}"
        service  = "http://traefik:80"
      },
      # cloudflared requires a last rule that matches everything.
      { service = "http_status:404" },
    ]
  }

  depends_on = [
    cloudflare_zero_trust_access_application.bypass,
    cloudflare_zero_trust_access_application.app_bypass,
    cloudflare_zero_trust_access_application.homelab_ci,
    cloudflare_zero_trust_access_application.homelab,
  ]
}

# The only DNS record managed here. Cloudflare rejects it if an A, AAAA or CNAME record named * exists.
resource "cloudflare_dns_record" "wildcard" {
  zone_id = var.zone_id
  name    = "*.${var.domain}"
  type    = "CNAME"
  content = "${cloudflare_zero_trust_tunnel_cloudflared.homelab.id}.cfargotunnel.com"
  proxied = true
  ttl     = 1

  depends_on = [
    cloudflare_zero_trust_access_application.bypass,
    cloudflare_zero_trust_access_application.app_bypass,
    cloudflare_zero_trust_access_application.homelab_ci,
    cloudflare_zero_trust_access_application.homelab,
    cloudflare_zero_trust_tunnel_cloudflared_config.homelab,
  ]
}
