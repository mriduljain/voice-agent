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


resource "google_cloud_run_v2_service" "app" {
  name                = var.project_name
  location            = var.region
  project             = var.project_id
  deletion_protection = false
  ingress             = "INGRESS_TRAFFIC_ALL"
  labels = {
    "created-by" = "agents-cli"
  }

  template {
    # Live audio sessions can outlast the Cloud Run default request timeout.
    timeout = "3600s"

    containers {
      image = "us-docker.pkg.dev/cloudrun/container/hello"

      env {
        name  = "APP_URL"
        value = "https://${var.project_name}-${data.google_project.project.number}.${var.region}.run.app"
      }

      dynamic "env" {
        for_each = var.enable_campaign_database ? [1] : []
        content {
          name = "CAMPAIGN_DATABASE_URI"
          value_source {
            secret_key_ref {
              secret  = var.campaign_database_uri_secret_id
              version = var.campaign_database_uri_secret_version
            }
          }
        }
      }

      dynamic "env" {
        for_each = var.enable_cloudflare_exotel_ingress ? {
          EXOTEL_VERIFIER_MODE            = "cloudflare"
          EXOTEL_CALLBACK_SOURCE_NETWORKS = join(",", var.exotel_callback_source_networks)
          EXOTEL_STREAM_SOURCE_NETWORKS   = join(",", var.exotel_stream_source_networks)
        } : {}
        content {
          name  = env.key
          value = env.value
        }
      }

      dynamic "env" {
        for_each = var.enable_cloudflare_exotel_ingress ? [1] : []
        content {
          name = "EXOTEL_CLOUDFLARE_ORIGIN_TOKEN"
          value_source {
            secret_key_ref {
              secret  = var.exotel_cloudflare_origin_secret_id
              version = var.exotel_cloudflare_origin_secret_version
            }
          }
        }
      }

      dynamic "volume_mounts" {
        for_each = var.enable_campaign_database ? [1] : []
        content {
          name       = "cloudsql"
          mount_path = "/cloudsql"
        }
      }

      env {
        name  = "VOICE_PRODUCTION"
        value = "true"
      }

      env {
        name  = "GOOGLE_CLOUD_PROJECT"
        value = var.project_id
      }

      env {
        name  = "GOOGLE_CLOUD_LOCATION"
        value = "global"
      }

      env {
        name  = "GOOGLE_GENAI_USE_ENTERPRISE"
        value = "True"
      }

      resources {
        # The campaign poller must continue running between HTTP requests.
        cpu_idle = false
        limits = {
          cpu    = "1"
          memory = "4Gi"
        }
      }

      env {
        name  = "LOGS_BUCKET_NAME"
        value = google_storage_bucket.logs_data_bucket.name
      }

      env {
        name  = "OTEL_SERVICE_NAME"
        value = "voice-agent"
      }

      env {
        name  = "OTEL_INSTRUMENTATION_GENAI_CAPTURE_MESSAGE_CONTENT"
        value = "NO_CONTENT"
      }

      env {
        name  = "ADK_CAPTURE_MESSAGE_CONTENT_IN_SPANS"
        value = "false"
      }

      env {
        name  = "OTEL_SEMCONV_STABILITY_OPT_IN"
        value = "gen_ai_latest_experimental"
      }

      env {
        name  = "OTEL_INSTRUMENTATION_GENAI_UPLOAD_FORMAT"
        value = "jsonl"
      }

      env {
        name  = "OTEL_INSTRUMENTATION_GENAI_COMPLETION_HOOK"
        value = "upload"
      }

      env {
        name  = "OTEL_INSTRUMENTATION_GENAI_UPLOAD_BASE_PATH"
        value = "gs://${google_storage_bucket.logs_data_bucket.name}/completions"
      }
    }

    dynamic "volumes" {
      for_each = var.enable_campaign_database ? [1] : []
      content {
        name = "cloudsql"
        cloud_sql_instance {
          instances = [google_sql_database_instance.campaigns[0].connection_name]
        }
      }
    }

    service_account                  = google_service_account.app_sa.email
    max_instance_request_concurrency = 8

    scaling {
      min_instance_count = 1
      max_instance_count = 10
    }

    session_affinity = true
  }

  traffic {
    type    = "TRAFFIC_TARGET_ALLOCATION_TYPE_LATEST"
    percent = 100
  }

  # This lifecycle block prevents Terraform from overwriting the container image when it's
  # updated by Cloud Run deployments outside of Terraform (e.g., via CI/CD pipelines)
  lifecycle {
    ignore_changes = [
      template[0].containers[0].image,
    ]
  }

  # Make dependencies conditional to avoid errors.
  depends_on = [
    resource.google_project_service.services,
    google_project_iam_member.campaign_database_client,
    google_secret_manager_secret_iam_member.campaign_database_uri,
    google_secret_manager_secret_iam_member.exotel_cloudflare_origin,
  ]
}
