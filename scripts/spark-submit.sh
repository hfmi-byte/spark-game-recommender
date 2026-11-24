#!/usr/bin/env bash
set -euo pipefail
root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
archive_dir="$(mktemp -d)"
trap 'rm -f "$archive_dir/project.zip"; rmdir "$archive_dir"' EXIT
(
  cd "$root/src"
  zip -q -r "$archive_dir/project.zip" game_recommender -x '*/__pycache__/*' '*.pyc'
)
submit_master="${SPARK_MASTER_URL:-local[2]}"
if [[ "${1:-}" == '--master' ]]; then
  submit_master="$2"
fi
if [[ -n "${SPARK_PROPERTIES_FILE:-}" ]]; then
  properties=(--properties-file "$SPARK_PROPERTIES_FILE")
else
  properties=()
fi
"${SPARK_SUBMIT_BIN:-spark-submit}" --master "$submit_master" --deploy-mode client \
  "${properties[@]}" --py-files "$archive_dir/project.zip" \
  "$root/scripts/spark_entry.py" --master "$submit_master" "$@"
