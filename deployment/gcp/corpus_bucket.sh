#!/usr/bin/env bash
# The corpus bucket's recovery settings (docs/architecture/multi-country-ingestion-design.md, 4.2). The bucket
# (open-alvary-corpus) is used in place and Terraform does not manage it, so these are set here, by the owner:
#
#   deployment/gcp/corpus_bucket.sh status   # what the bucket has now
#   deployment/gcp/corpus_bucket.sh plan     # what apply would change; changes nothing
#   deployment/gcp/corpus_bucket.sh apply    # versioning on, 30-day soft delete, noncurrent versions deleted
#                                            # after 90 days (asks first)
#
# Why: the ledgers, catalogues, manifests and collection files are replaced in place, and the bucket kept no
# earlier version of anything (2026-12-05: 7-day soft delete, no versioning), so an overwritten manifest or
# ledger could not be recovered. With versioning, a replaced object keeps its earlier version for 90 days.
# Soft delete and versioning apply to the whole bucket. Cost: the earlier versions' storage for 90 days
# (Autoclass moves them to colder classes; it charges no early-deletion fees).
set -euo pipefail

PROJECT="${GCP_PROJECT:-open-alvary-ingestion}"
BUCKET="gs://${ALVARY_CORPUS_BUCKET:-open-alvary-corpus}"
KEEP_DAYS="${NONCURRENT_DAYS:-90}"
SOFT_DELETE="${SOFT_DELETE_DAYS:-30}d"

status() {
  gcloud --project "$PROJECT" storage buckets describe "$BUCKET" \
    --format="json(versioning_enabled,soft_delete_policy,lifecycle_config,autoclass)"
}

plan() {
  cat <<PLAN
Bucket $BUCKET (project $PROJECT). apply would set:
  - versioning: on (a replaced or deleted object keeps its earlier version)
  - soft delete: $SOFT_DELETE (was 7 days)
  - lifecycle: delete a noncurrent version $KEEP_DAYS days after it became noncurrent
It refuses if the bucket already has a lifecycle rule (this would replace it): look at status first.
Now:
PLAN
  status
}

apply() {
  local current
  current="$(gcloud --project "$PROJECT" storage buckets describe "$BUCKET" --format="value(lifecycle_config)")"
  if [[ -n "$current" ]]; then
    echo "The bucket already has a lifecycle configuration; this would replace it. Not changed:" >&2
    echo "$current" >&2
    exit 1
  fi
  plan
  read -r -p "Apply these settings to $BUCKET? Type yes: " answer
  [[ "$answer" == yes ]] || { echo "Not changed."; exit 1; }
  rules="$(mktemp)"  # global: the EXIT trap runs after this function's locals are gone
  trap 'rm -f "${rules:-}"' EXIT
  printf '{"rule": [{"action": {"type": "Delete"}, "condition": {"daysSinceNoncurrentTime": %d}}]}\n' \
    "$KEEP_DAYS" >"$rules"
  gcloud --project "$PROJECT" storage buckets update "$BUCKET" \
    --versioning --soft-delete-duration="$SOFT_DELETE" --lifecycle-file="$rules"
  status
}

case "${1:-plan}" in
  status) status ;;
  plan) plan ;;
  apply) apply ;;
  *) echo "usage: $0 status|plan|apply" >&2; exit 2 ;;
esac
