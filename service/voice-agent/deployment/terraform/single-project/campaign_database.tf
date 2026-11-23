# Opt-in Cloud SQL storage. This creates billable resources only when enabled.
# The database user and a Secret Manager version containing the connection URI
# must be provisioned separately; credentials are never stored in Terraform.
resource "google_project_service" "campaign_database_apis" {
  for_each = toset(concat(
    var.enable_campaign_database ? ["sqladmin.googleapis.com"] : [],
    var.enable_campaign_database || var.enable_cloudflare_exotel_ingress ? ["secretmanager.googleapis.com"] : []
  ))

  project            = var.project_id
  service            = each.value
  disable_on_destroy = false
  depends_on         = [google_project_service.bootstrap]
}

resource "google_sql_database_instance" "campaigns" {
  count               = var.enable_campaign_database ? 1 : 0
  project             = var.project_id
  name                = "${var.project_name}-campaigns"
  region              = var.region
  database_version    = "POSTGRES_16"
  deletion_protection = true

  settings {
    tier                        = var.campaign_database_tier
    availability_type           = "ZONAL"
    disk_autoresize             = true
    disk_size                   = 20
    connector_enforcement       = "REQUIRED"
    deletion_protection_enabled = true

    ip_configuration {
      ipv4_enabled = true
    }

    backup_configuration {
      enabled                        = true
      point_in_time_recovery_enabled = true
      transaction_log_retention_days = 7
      backup_retention_settings {
        retained_backups = 7
        retention_unit   = "COUNT"
      }
    }
  }

  lifecycle {
    precondition {
      condition     = var.campaign_database_uri_secret_id != ""
      error_message = "Set campaign_database_uri_secret_id to an existing Secret Manager secret."
    }
  }
  depends_on = [google_project_service.campaign_database_apis]
}

resource "google_sql_database" "campaigns" {
  count    = var.enable_campaign_database ? 1 : 0
  project  = var.project_id
  instance = google_sql_database_instance.campaigns[0].name
  name     = "voice_campaigns"
}

resource "google_project_iam_member" "campaign_database_client" {
  count   = var.enable_campaign_database ? 1 : 0
  project = var.project_id
  role    = "roles/cloudsql.client"
  member  = "serviceAccount:${google_service_account.app_sa.email}"
}

resource "google_secret_manager_secret_iam_member" "campaign_database_uri" {
  count      = var.enable_campaign_database ? 1 : 0
  project    = var.project_id
  secret_id  = var.campaign_database_uri_secret_id
  role       = "roles/secretmanager.secretAccessor"
  member     = "serviceAccount:${google_service_account.app_sa.email}"
  depends_on = [google_project_service.campaign_database_apis]
}
