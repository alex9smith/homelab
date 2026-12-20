output "tunnel_token" {
  description = "TUNNEL_TOKEN in Komodo."
  value       = data.cloudflare_zero_trust_tunnel_cloudflared_token.homelab.token
  sensitive   = true
}

output "ci_client_id" {
  description = "Client ID of the homelab-ci service token."
  value       = cloudflare_zero_trust_access_service_token.homelab_ci.client_id
  sensitive   = true
}

output "ci_client_secret" {
  description = "Client secret of the homelab-ci service token."
  value       = cloudflare_zero_trust_access_service_token.homelab_ci.client_secret
  sensitive   = true
}
