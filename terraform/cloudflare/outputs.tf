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

output "homelab_access_aud" {
  description = "AUD tag of the homelab Access application, for apps that check Access tokens. RECIPE_MANAGER_ACCESS_AUD, TASK_PLANNER_ACCESS_AUD and FITNESS_TRACKER_ACCESS_AUD in Komodo."
  value       = cloudflare_zero_trust_access_application.homelab.aud
  sensitive   = true
}
