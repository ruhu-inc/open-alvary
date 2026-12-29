# The public service: one Cloud Run service serving the website, the docs, REST v1, MCP and the
# developer console (api.service), as today. It is reached only through the load balancer (edge.tf):
# its ingress takes internal and load-balancer traffic only and its run.app address is off, so its own
# address is no way around Cloud Armor. ALVARY_FRONT_DOOR_ID is therefore never set here: that check is
# Azure's way of closing the same door. Its private traffic (Cloud SQL, the engine, the models) goes
# into the network by Direct VPC egress. Its jobs share its image, identity and settings (jobs.tf).

locals {
  public_enabled = var.public_image != ""

  # Settings shared by the service and its jobs, as deployment/gcp/public_service.sh gives them today.
  public_env = merge(
    {
      ALVARY_RUNTIME_MODE          = "persistent"
      PUBLIC_DOMAIN                = var.public_domain
      ALVARY_SITE_ORIGIN           = "https://${var.public_domain}"
      ALVARY_API_ORIGIN            = "https://${var.api_domain}"
      ALVARY_FEED_KEY_ID           = var.feed_key_id
      ALVARY_WEBHOOK_KEY_ID        = var.webhook_key_id
      ALVARY_ADMISSION_CONFIG      = "/secrets/admission/config.json"
      ALVARY_SITE_ADMISSION_CONFIG = "/secrets/site-admission/config.json"
    },
    var.public_settings,
    local.retrieval_env,
    var.accounts_enabled ? {
      ALVARY_ACCOUNTS          = "1"
      ALVARY_CONSOLE_ISSUER    = "https://${trimsuffix(trimprefix(var.auth0_domain, "https://"), "/")}/"
      ALVARY_CONSOLE_CLIENT_ID = var.console_client_id
      ALVARY_CONSOLE_BASE_URL  = "https://${var.public_domain}"
    } : {},
    var.ask_enabled ? {
      ALVARY_ASK               = "1"
      ALVARY_ASK_DAILY_DOLLARS = tostring(var.ask_daily_dollars)
    } : {},
    contains(var.optional_secrets, "agents-admission-config") ? {
      ALVARY_AGENTS_ADMISSION_CONFIG = "/secrets/agents-admission/config.json"
    } : {},
  )

  # Environment variable → Secret Manager secret.
  public_secret_env = merge(
    {
      DATABASE_URL        = "database-url"
      ALVARY_FEED_KEYS    = "feed-keys"
      ALVARY_WEBHOOK_KEYS = "webhook-keys"
    },
    var.accounts_enabled ? {
      ALVARY_KEY_PEPPER            = "key-pepper"
      ALVARY_CONSENT_SECRET        = "consent-secret"
      ALVARY_CONSOLE_CLIENT_SECRET = "console-client-secret"
      RESEND_API_KEY               = "resend-api-key"
    } : {},
    {
      for name in var.optional_secrets : local.optional_secret_env[name] => name
      if contains(keys(local.optional_secret_env), name)
    },
  )
  optional_secret_env = {
    "resend-webhook-secret"        = "RESEND_WEBHOOK_SECRET"
    "auth0-deletion-client-id"     = "ALVARY_AUTH0_DELETION_CLIENT_ID"
    "auth0-deletion-client-secret" = "ALVARY_AUTH0_DELETION_CLIENT_SECRET"
    "law-check-key"                = "ALVARY_LAW_CHECK_KEY"
    "receipt-signing-key"          = "ALVARY_RECEIPT_SIGNING_KEY"
    "receipt-keys"                 = "ALVARY_RECEIPT_KEYS_JSON"
    # Stripe billing (accounts.billing): listed in optional_secrets only once the owner's pre-charge gates
    # are cleared; until then billing stays off. The daily job reads only the API key (jobs.tf).
    "stripe-secret-key"       = "STRIPE_SECRET_KEY"
    "stripe-webhook-secret"   = "STRIPE_WEBHOOK_SECRET"
    "stripe-portal-config-id" = "STRIPE_PORTAL_CONFIG_ID"
    # The assistant (api/ask) writes with OpenAI: it is on only with this key and ask_enabled.
    "openai-api-key" = "OPENAI_API_KEY"
  }

  # The admission configurations are read as files: one secret volume each (Cloud Run mounts one
  # secret per folder), at the paths the settings above name.
  public_secret_files = merge(
    {
      admission      = "admission-config"
      site-admission = "site-admission-config"
    },
    contains(var.optional_secrets, "agents-admission-config") ? {
      agents-admission = "agents-admission-config"
    } : {},
  )

  # The service's own database URLs: its login, and once database_logins_in_use names the catalogue, a
  # login of the catalogue's own for every route that serves it (api.service), which reaches no account.
  catalogue_login_in_use = contains(var.database_logins_in_use, "catalogue")
  service_secret_env = merge(
    local.public_secret_env,
    { DATABASE_URL = local.database_secret["service"] },
    local.catalogue_login_in_use ? { ALVARY_CATALOGUE_DATABASE_URL = local.database_secret["catalogue"] } : {},
  )
}

resource "google_cloud_run_v2_service" "public" {
  count                = local.public_enabled ? 1 : 0
  name                 = "${local.name_prefix}-public"
  location             = var.region
  ingress              = "INGRESS_TRAFFIC_INTERNAL_LOAD_BALANCER"
  default_uri_disabled = true # no run.app address: the load balancer is the only way in
  invoker_iam_disabled = true # the public site: anyone the load balancer lets through
  deletion_protection  = false

  template {
    service_account                  = google_service_account.public.email
    max_instance_request_concurrency = 80
    # Cloud Run reads a secret when an instance starts: a new database URL (a new password after a
    # backup restore, data.sh) starts a new revision in the same apply.
    labels = merge(
      {
        database-url-version = (
          local.database_secret["service"] == "database-url"
          ? google_secret_manager_secret_version.generated["database-url"].version
          : google_secret_manager_secret_version.database_login["service"].version
        )
      },
      local.catalogue_login_in_use ? {
        catalogue-url-version = google_secret_manager_secret_version.database_login["catalogue"].version
      } : {},
    )

    scaling {
      min_instance_count = var.public_min_replicas
      max_instance_count = var.public_max_replicas
    }

    vpc_access {
      egress = "PRIVATE_RANGES_ONLY"
      network_interfaces {
        network    = google_compute_network.main.id
        subnetwork = google_compute_subnetwork.run.id
      }
    }

    containers {
      name  = "public"
      image = var.public_image

      ports {
        container_port = 8080
      }

      resources {
        limits = {
          cpu    = "1"
          memory = "1Gi"
        }
        startup_cpu_boost = true
      }

      dynamic "env" {
        for_each = local.public_env
        content {
          name  = env.key
          value = env.value
        }
      }
      dynamic "env" {
        for_each = local.service_secret_env
        content {
          name = env.key
          value_source {
            secret_key_ref {
              secret  = env.value
              version = "latest"
            }
          }
        }
      }

      dynamic "volume_mounts" {
        for_each = local.public_secret_files
        content {
          name       = volume_mounts.key
          mount_path = "/secrets/${volume_mounts.key}"
        }
      }

      # An instance starts serving once it reads the database (/healthz), and is restarted only when the
      # process stops answering (/livez, which takes no database connection): a database that is down or
      # saturated must not get healthy instances restarted. The uptime check still reads /healthz.
      startup_probe {
        http_get {
          path = "/healthz"
          port = 8080
        }
        period_seconds    = 5
        failure_threshold = 24
      }
      liveness_probe {
        http_get {
          path = "/livez"
          port = 8080
        }
        period_seconds = 30
      }
    }

    dynamic "volumes" {
      for_each = local.public_secret_files
      content {
        name = volumes.key
        secret {
          secret = volumes.value
          items {
            path    = "config.json"
            version = "latest"
          }
        }
      }
    }
  }

  depends_on = [
    google_secret_manager_secret_iam_member.readers,
    google_secret_manager_secret_version.generated,
    google_secret_manager_secret_iam_member.database_login,
    google_secret_manager_secret_version.database_login,
  ]
}
