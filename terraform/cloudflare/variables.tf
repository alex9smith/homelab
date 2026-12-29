# Set these in terraform.tfvars, which is gitignored. See terraform.tfvars.example.

variable "account_id" {
  description = "Cloudflare account ID."
  type        = string
}

variable "zone_id" {
  description = "Cloudflare zone ID of the domain."
  type        = string
}

variable "domain" {
  description = "The domain, without a subdomain."
  type        = string
}

variable "access_emails" {
  description = "Email addresses that can log in to the apps on this server."
  type        = set(string)

  validation {
    condition     = length(var.access_emails) > 0
    error_message = "Add at least one email address."
  }
}

variable "existing_subdomains" {
  description = "Proxied subdomains hosted elsewhere, without the domain. Each gets a Bypass application, so it has no login."
  type        = set(string)

  validation {
    condition     = alltrue([for name in var.existing_subdomains : can(regex("^[a-z0-9_]([a-z0-9_-]*[a-z0-9_])?$", name))])
    error_message = "Use only the part before the domain, in lower case. Wildcards and names with dots aren't allowed, and the wildcard application doesn't cover names with dots."
  }

  # A Bypass application for one of these would make that app public.
  validation {
    condition     = length(setintersection(var.existing_subdomains, ["komodo", "grafana", "traefik", "whoami", "nginx", "linkwarden", "links"])) == 0
    error_message = "komodo, grafana, traefik, whoami, nginx, linkwarden and links are used by this server."
  }
}

variable "create_one_time_pin" {
  description = "Whether to create the One-time PIN login method. Use false if the account already has it."
  type        = bool
}
