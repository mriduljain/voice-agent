# Copyright 2026 Google LLC
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     https://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

variable "project_name" {
  type        = string
  description = "Project name used as a base for resource naming"
  default     = "voice-agent"
}

variable "project_id" {
  type        = string
  description = "Google Cloud Project ID for resource deployment."
}

variable "region" {
  type        = string
  description = "Google Cloud region for resource deployment."
  default     = "us-west1"
}

variable "telemetry_logs_filter" {
  type        = string
  description = "Log Sink filter for capturing telemetry data. Captures logs with the `traceloop.association.properties.log_type` attribute set to `tracing`."
  default     = "labels.service_name=\"voice-agent\" labels.type=\"agent_telemetry\""
}

variable "app_sa_roles" {
  description = "List of roles to assign to the application service account"
  type        = list(string)
  default = [

    "roles/aiplatform.user",
    "roles/logging.logWriter",
    "roles/cloudtrace.agent",
    "roles/storage.admin",
    "roles/serviceusage.serviceUsageConsumer",
  ]
}

variable "enable_campaign_database" {
  description = "Opt in to billable Cloud SQL resources and Cloud Run database wiring."
  type        = bool
  default     = false
}

variable "campaign_database_tier" {
  description = "Cloud SQL instance tier; select and price for the deployment environment."
  type        = string
  default     = "db-custom-1-3840"
}

variable "campaign_database_uri_secret_id" {
  description = "ID of an existing Secret Manager secret containing the async PostgreSQL URI."
  type        = string
  default     = ""
}

variable "campaign_database_uri_secret_version" {
  description = "Secret version for the database URI; pin a numbered version for production."
  type        = string
  default     = "latest"
}

variable "enable_cloudflare_exotel_ingress" {
  description = "Opt in to application-side Cloudflare verification; this does not configure or verify the Cloudflare edge."
  type        = bool
  default     = false
}

variable "exotel_cloudflare_origin_secret_id" {
  description = "Existing Secret Manager secret ID containing the Cloudflare origin token."
  type        = string
  default     = ""
}

variable "exotel_cloudflare_origin_secret_version" {
  description = "Cloudflare origin token secret version; pin a numbered version for production."
  type        = string
  default     = "latest"
}

variable "exotel_callback_source_networks" {
  description = "Exotel callback CIDRs confirmed for this account."
  type        = list(string)
  default     = []
  validation {
    condition     = alltrue([for network in var.exotel_callback_source_networks : can(cidrhost(network, 0)) && !endswith(network, "/0")])
    error_message = "Callback networks must be valid CIDRs and cannot include /0."
  }
}

variable "exotel_stream_source_networks" {
  description = "Exotel WebSocket CIDRs confirmed for this account."
  type        = list(string)
  default     = []
  validation {
    condition     = alltrue([for network in var.exotel_stream_source_networks : can(cidrhost(network, 0)) && !endswith(network, "/0")])
    error_message = "Stream networks must be valid CIDRs and cannot include /0."
  }
}
