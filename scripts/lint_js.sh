#!/usr/bin/env bash
# Catch undefined identifiers in the vanilla-JS UI (e.g. a removed variable still referenced).
set -euo pipefail
cd "$(dirname "$0")/.."
npx --yes eslint@9.17.0 --config scripts/eslint.config.mjs lecturesum/web --ignore-pattern 'lecturesum/web/vendor/**'
