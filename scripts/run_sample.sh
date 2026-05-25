#!/usr/bin/env bash
set -euo pipefail
python -m nl_playwright_rag run-all \
  --selenium-dir samples/selenium-java-pom \
  --workspace workspace/sample_offline \
  --output-dir generated-playwright-sample \
  --offline
