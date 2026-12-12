# Each country's live marker (docs/architecture/multi-country-ingestion-design.md, 4.2): state/<country>/live.json
# in the corpus bucket names the collections folder the workbench and the publisher read for that country.
# The preparation job (ingestion/prepare_job.py) refuses to write into a folder a marker names. The markers
# come from the same value as ALVARY_REVIEW_COLLECTIONS, in the same apply that switches the workbench and
# the publisher, so they cannot drift apart and nobody writes them by hand.
#
# A place must be gs://<bucket>/<folder>/<collection>/ (one folder level; a collection is a two-letter country
# or a name of lower-case words joined by hyphens, as "ohada" and "rw-regulators" since 2026-12-12), and a
# collection may be live in one folder only: anything else fails the plan rather than writing a wrong marker.

locals {
  live_places = local.workbench_enabled ? regexall("gs://[^:]+", local.workbench_env["ALVARY_REVIEW_COLLECTIONS"]) : []
  # Grouped by country (the "..."), so a country named twice reaches the precondition below, which says so.
  live_collections = {
    for place in local.live_places :
    regex("^gs://[a-z0-9._-]+/[A-Za-z0-9-]+/([a-z]+(?:-[a-z]+)*)/?$", place)[0] => {
      bucket = regex("^gs://([a-z0-9._-]+)/", place)[0]
      folder = regex("^gs://[a-z0-9._-]+/([A-Za-z0-9-]+)/[a-z]+(?:-[a-z]+)*/?$", place)[0]
      place  = place
    }...
  }
}

resource "google_storage_bucket_object" "live_marker" {
  for_each     = local.live_collections
  bucket       = each.value[0].bucket
  name         = "state/${each.key}/live.json"
  content_type = "application/json"
  content = jsonencode({
    country    = each.key
    folder     = each.value[0].folder
    place      = each.value[0].place
    written_by = "terraform: deployment/gcp-terraform/env/live_markers.tf, from ALVARY_REVIEW_COLLECTIONS"
  })

  lifecycle {
    precondition {
      condition     = length(each.value) == 1
      error_message = "A country is live in one folder only; ALVARY_REVIEW_COLLECTIONS names ${each.key} ${length(each.value)} times."
    }
  }
}
