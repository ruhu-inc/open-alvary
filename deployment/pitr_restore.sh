#!/bin/sh
# Restore the database to a point in time into a NEW volume (the live volume is untouched).
#   deployment/pitr_restore.sh "2026-10-08 14:30:00+00"   (omit the time for the latest state)
#
# Mandatory recovery safeguards (before resuming any traffic or workers):
#   1. Quarantine: stop all public services, scheduled workers, publishers and dispatchers.
#      Note: an unsupported physical copy that keeps both system_identifier and database_oid
#      and has no journal divergence cannot be distinguished automatically without external
#      operational isolation and explicit fencing.
#   2. Fencing: pitr_restore_inner.sh invalidates BOTH policy.instance_binding AND
#      policy.account_instance to (0, 0), even when either table is empty.
#   3. Topology check: verify independent clusters with `python -m operations.journal_check`.
#   4. Reconciliation: run `python -m rights.recovery recover --point-in-time --reason <ref>`,
#      verify any activation journal (`python -m operations.activation_admin verify ...`),
#      verify workbench denials (`python -m workbench.admin review-denials verify ...`),
#      and complete any overdue account erasure before opening a serving epoch.
#   5. Readiness: open a new serving epoch (`python -m rights.recovery open`), confirm feed
#      epoch if rotated, and only then restart workers and public services.
set -eu
umask 077
target=${1:-}
volume="open-alvary_restore_$(date -u +%Y%m%dT%H%M%SZ)"
docker volume create "$volume" >/dev/null
PITR_TARGET=$target PITR_RESTORE_VOLUME=$volume docker compose --env-file deployment/.env \
  -f deployment/compose.yaml -f deployment/pitr.yaml --profile pitr-restore run --rm db-restore
echo "Restored into volume: $volume (both instance_binding and account_instance fenced until rights.recovery recover runs)"
