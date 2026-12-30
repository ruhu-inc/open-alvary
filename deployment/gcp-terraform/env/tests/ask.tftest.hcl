# The assistant (/ask): off until it is switched on, and never on without its key.
# `terraform init -backend=false && terraform test`.

mock_provider "google" {}
mock_provider "google-beta" {}
mock_provider "random" {}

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
}

run "off_by_default" {
  command = plan
  assert {
    condition     = !contains(keys(local.public_env), "ALVARY_ASK") && !contains(keys(local.public_secret_env), "OPENAI_API_KEY")
    error_message = "Nothing about the assistant is set until it is switched on."
  }
}

run "a_key_alone_does_not_switch_it_on" {
  command = plan
  variables {
    optional_secrets = ["openai-api-key"]
  }
  assert {
    condition     = !contains(keys(local.public_env), "ALVARY_ASK")
    error_message = "The key can be stored before the assistant is switched on."
  }
}

run "on_with_its_key_and_a_daily_limit" {
  command = plan
  variables {
    optional_secrets  = ["openai-api-key"]
    ask_enabled       = true
    ask_daily_dollars = 10
  }
  assert {
    condition     = local.public_env["ALVARY_ASK"] == "1" && local.public_env["ALVARY_ASK_DAILY_DOLLARS"] == "10"
    error_message = "Switched on, with the day's limit in dollars."
  }
  assert {
    condition     = local.public_secret_env["OPENAI_API_KEY"] == "openai-api-key" && join(",", local.secret_readers["openai-api-key"]) == "public"
    error_message = "Only the public service reads the OpenAI key."
  }
}

run "never_on_without_its_key" {
  command = plan
  variables {
    ask_enabled = true
  }
  expect_failures = [var.ask_enabled]
}
