#!/usr/bin/env bash
set -euo pipefail
python -m nl_playwright_rag run-all \
  --selenium-dir samples/complex-selenium-layout \
  --workspace workspace/complex_offline \
  --output-dir generated-playwright-complex \
  --offline
