#!/usr/bin/env bash
# PlusClouds AI Landing Page Agent — HTTP REST API Examples
# Usage: BASE_URL=http://127.0.0.1:8000 ./examples/curl-examples.sh

BASE_URL="${BASE_URL:-http://127.0.0.1:8000}"

echo "=== 1. Health Check ==="
curl -sS "${BASE_URL}/api/v1/health" | python3 -m json.tool

echo ""
echo "=== 2. List Available Models ==="
curl -sS "${BASE_URL}/api/v1/models" | python3 -m json.tool

echo ""
echo "=== 3. Generate Landing Page from JSON Payload (JSON Response) ==="
echo "curl -X POST ${BASE_URL}/api/v1/landing-pages -H 'Content-Type: application/json' -d @examples/startup-tr.json"

echo ""
echo "=== 4. Generate Standalone HTML Directly (?format=html&portable=true) ==="
echo "curl -X POST '${BASE_URL}/api/v1/landing-pages?format=html&portable=true' -H 'Content-Type: application/json' -d @examples/startup-tr.json -o landing.html"

echo ""
echo "=== 5. Revise an Existing Page ==="
echo "curl -X POST ${BASE_URL}/api/v1/landing-pages/eaglet-leadocean-glm53/revise -H 'Content-Type: application/json' -d '{\"instruction\":\"Shorten the hero headline\",\"llm_model\":\"plusclouds/glm-5.3-flash\"}'"

echo ""
echo "=== 6. Serve Cached Page ==="
echo "curl -i ${BASE_URL}/p/eaglet-leadocean-glm53"

echo ""
echo "=== 7. Fetch Funnel & Lead Stats ==="
echo "curl -sS ${BASE_URL}/api/v1/landing-pages/eaglet-leadocean-glm53/stats"
