terraform {
  required_version = ">= 1.9"

  required_providers {
    cloudflare = {
      source  = "cloudflare/cloudflare"
      version = "5.30.0"
    }
  }
}

# Reads the API token from the CLOUDFLARE_API_TOKEN environment variable.
provider "cloudflare" {}

# The depends_on settings in this directory give this order, and destroy runs it in reverse:
# Bypass and CI applications, wildcard application, tunnel route, DNS record.
