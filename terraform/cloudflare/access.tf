resource "cloudflare_zero_trust_access_identity_provider" "one_time_pin" {
  count = var.create_one_time_pin ? 1 : 0

  account_id = var.account_id
  name       = "One-time PIN"
  type       = "onetimepin"
  config     = {}
}

# Without these, the wildcard application would put a login in front of the existing subdomains.
resource "cloudflare_zero_trust_access_application" "bypass" {
  for_each = var.existing_subdomains

  account_id = var.account_id
  name       = "bypass-${each.value}"
  type       = "self_hosted"
  domain     = "${each.value}.${var.domain}"

  policies = [{
    name     = "bypass-everyone"
    decision = "bypass"
    include  = [{ everyone = {} }]
  }]
}

# These make apps on this server public, so that only their own login protects them.
resource "cloudflare_zero_trust_access_application" "app_bypass" {
  for_each = var.apps_without_access

  account_id = var.account_id
  name       = "bypass-${each.value}"
  type       = "self_hosted"
  domain     = "${each.value}.${var.domain}"

  policies = [{
    name     = "bypass-everyone"
    decision = "bypass"
    include  = [{ everyone = {} }]
  }]
}

resource "cloudflare_zero_trust_access_service_token" "homelab_ci" {
  account_id = var.account_id
  name       = "homelab-ci"
  # Changing this restarts the expiry from today and keeps the same client ID and secret.
  duration = "8760h"

  lifecycle {
    create_before_destroy = true
  }
}

resource "cloudflare_zero_trust_access_application" "homelab_ci" {
  account_id = var.account_id
  name       = "homelab-ci"
  type       = "self_hosted"

  # Komodo takes the request type in the body on these bare paths, which its UI doesn't use.
  # The deploy job starts homelab-deploy on /execute and reads its result on /read.
  destinations = [
    { type = "public", uri = "komodo.${var.domain}/execute" },
    { type = "public", uri = "komodo.${var.domain}/read" },
  ]

  policies = [{
    name = "homelab-ci"
    # The API's name for Service Auth.
    decision = "non_identity"
    include = [{
      service_token = { token_id = cloudflare_zero_trust_access_service_token.homelab_ci.id }
    }]
  }]
}

resource "cloudflare_zero_trust_access_application" "homelab" {
  account_id       = var.account_id
  name             = "homelab"
  type             = "self_hosted"
  session_duration = "24h"

  destinations = [
    { type = "public", uri = "*.${var.domain}" },
    # Komodo's UI uses these, which the homelab-ci application would otherwise block.
    { type = "public", uri = "komodo.${var.domain}/execute/*" },
    { type = "public", uri = "komodo.${var.domain}/read/*" },
  ]

  policies = [{
    name     = "allowed-emails"
    decision = "allow"
    include  = [for address in var.access_emails : { email = { email = address } }]
  }]

  depends_on = [
    cloudflare_zero_trust_access_identity_provider.one_time_pin,
    cloudflare_zero_trust_access_application.bypass,
    cloudflare_zero_trust_access_application.app_bypass,
    cloudflare_zero_trust_access_application.homelab_ci,
  ]
}
