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
    condition     = length(setintersection(var.existing_subdomains, ["komodo", "grafana", "traefik", "whoami", "nginx", "linkwarden", "links", "bentopdf", "recipe-manager", "plan", "task-planner", "tasks", "fitness-tracker", "fitness"])) == 0
    error_message = "komodo, grafana, traefik, whoami, nginx, linkwarden, links, bentopdf, recipe-manager, plan, task-planner, tasks, fitness-tracker and fitness are used by this server."
  }
}

# Set here, not in terraform.tfvars, so that a change to it is reviewed. See "Without the Access login" in
# docs/ADDING-AN-APP.md before adding an app.
variable "apps_without_access" {
  description = "Subdomains of apps on this server that are public, with only the app's own login. Each gets a Bypass application."
  type        = set(string)
  default     = ["links"]

  validation {
    condition     = alltrue([for name in var.apps_without_access : can(regex("^[a-z0-9]([a-z0-9-]*[a-z0-9])?$", name))])
    error_message = "Use only the part before the domain, in lower case. A wildcard would make every app public."
  }

  # Recipe Manager, at plan, Task Planner, at tasks, and Fitness tracker, at fitness, identify their users from the
  # Access token, so they have no login of their own.
  validation {
    condition     = length(setintersection(var.apps_without_access, ["komodo", "grafana", "traefik", "whoami", "nginx", "recipe-manager", "plan", "task-planner", "tasks", "fitness-tracker", "fitness"])) == 0
    error_message = "komodo, grafana, traefik, whoami, nginx, recipe-manager, plan, task-planner, tasks, fitness-tracker and fitness must stay behind the Access login."
  }
}

variable "create_one_time_pin" {
  description = "Whether to create the One-time PIN login method. Use false if the account already has it."
  type        = bool
}
