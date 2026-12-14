#!/usr/bin/env bash
# Checks every PrometheusRule in kubernetes/ and runs the unit tests in this
# folder. Needs promtool and yq (mikefarah). CI runs it on each pull request;
# locally: tests/alerts/run.sh
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
root=$(cd "$here/../.." && pwd)
build="$here/.build"
mkdir -p "$build"
find "$build" -name '*.yaml' -delete
grep -rl --include='*.yaml' '^kind: PrometheusRule' "$root/kubernetes" | sort | while read -r f; do
  yq '.spec' "$f" > "$build/$(yq '.metadata.name' "$f").yaml"
done
promtool check rules "$build"/*.yaml
cd "$here" && promtool test rules ./*.test.yaml
