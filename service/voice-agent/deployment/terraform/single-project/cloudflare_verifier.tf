# This only configures the application's verifier. It does not configure
# Cloudflare WAF, protect the origin, or establish carrier authenticity.
resource "google_secret_manager_secret_iam_member" "exotel_cloudflare_origin" {
  count      = var.enable_cloudflare_exotel_ingress ? 1 : 0
  project    = var.project_id
  secret_id  = var.exotel_cloudflare_origin_secret_id
  role       = "roles/secretmanager.secretAccessor"
  member     = "serviceAccount:${google_service_account.app_sa.email}"
  depends_on = [google_project_service.campaign_database_apis]

  lifecycle {
    precondition {
      condition     = var.exotel_cloudflare_origin_secret_id != "" && length(var.exotel_callback_source_networks) > 0 && length(var.exotel_stream_source_networks) > 0
      error_message = "Configure the origin-token secret and both verified Exotel source lists before enabling the verifier."
    }
  }
}
