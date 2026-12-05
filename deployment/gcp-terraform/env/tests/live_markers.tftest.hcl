# The live markers (live_markers.tf), planned with stand-in providers: no cloud is touched and nothing
# needs signing in. `terraform init -backend=false && terraform test`. Each country the workbench and the
# publisher read gets state/<country>/live.json naming its folder, from the same value, in the same apply
# (docs/architecture/multi-country-ingestion-design.md, 4.2).

mock_provider "google" {}
mock_provider "google-beta" {}
mock_provider "random" {}

override_resource {
  target          = google_service_account.workbench
  override_during = plan
  values          = { email = "workbench@example.org", member = "serviceAccount:workbench@example.org" }
}
override_resource {
  target          = google_compute_network.main
  override_during = plan
  values          = { id = "projects/open-alvary-example/global/networks/main" }
}

variables {
  project_id        = "open-alvary-example"
  environment       = "staging"
  operator_email    = "operator@example.org"
  public_domain     = "open.example.org"
  api_domain        = "api.open.example.org"
  public_image      = "registry.example.org/public:1"
  workbench_image   = "registry.example.org/workbench:1"
  accounts_enabled  = true
  auth0_domain      = "login.example.org"
  console_client_id = "console"
  public_settings   = {}
  # A copy other than the default, as an environment names after each preparation.
  workbench_settings = { ALVARY_REVIEW_COLLECTIONS = "gs://corpus/collections-new/rw/:gs://corpus/collections-new/ng/" }
}


run "a_marker_per_live_country_names_its_folder" {
  command = plan

  assert {
    condition     = toset(keys(google_storage_bucket_object.live_marker)) == toset(["rw", "ng"])
    error_message = "Each country the workbench reads has a live marker."
  }
  assert {
    condition = (
      google_storage_bucket_object.live_marker["rw"].bucket == "corpus"
      && google_storage_bucket_object.live_marker["rw"].name == "state/rw/live.json"
      && jsondecode(google_storage_bucket_object.live_marker["rw"].content).folder == "collections-new"
    )
    error_message = "The marker is in the corpus bucket and names the folder the workbench reads."
  }
}

run "a_country_live_in_two_folders_is_refused" {
  command = plan

  variables {
    workbench_settings = { ALVARY_REVIEW_COLLECTIONS = "gs://corpus/collections-a/rw/:gs://corpus/collections-b/rw/" }
  }

  expect_failures = [google_storage_bucket_object.live_marker]
}
