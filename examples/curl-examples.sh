#!/usr/bin/env bash
# PlusClouds AI Landing Page Agent — HTTP REST API Örnekleri
# Kullanım: BASE_URL=http://127.0.0.1:8000 ./examples/curl-examples.sh

BASE_URL="${BASE_URL:-http://127.0.0.1:8000}"

echo "=== 1. Health Check ==="
curl -sS "${BASE_URL}/api/v1/health" | python3 -m json.tool

echo ""
echo "=== 2. Aktif Modelleri Listele ==="
curl -sS "${BASE_URL}/api/v1/models" | python3 -m json.tool

echo ""
echo "=== 3. JSON Payload ile Yeni Landing Page Üret (JSON Yanıt) ==="
echo "curl -X POST ${BASE_URL}/api/v1/landing-pages -H 'Content-Type: application/json' -d @examples/startup-tr.json"

echo ""
echo "=== 4. Doğrudan Ham HTML Olarak Üret (?format=html&portable=true) ==="
echo "curl -X POST '${BASE_URL}/api/v1/landing-pages?format=html&portable=true' -H 'Content-Type: application/json' -d @examples/startup-tr.json -o landing.html"

echo ""
echo "=== 5. Mevcut Sayfayı Prompt ile Revize Et ==="
echo "curl -X POST ${BASE_URL}/api/v1/landing-pages/eaglet-leadocean-glm53/revise -H 'Content-Type: application/json' -d '{\"instruction\":\"Hero başlığını daha kısa yap\",\"llm_model\":\"plusclouds/glm-5.3-flash\"}'"

echo ""
echo "=== 6. Cache'ten Canlı Sayfayı Çek ==="
echo "curl -i ${BASE_URL}/p/eaglet-leadocean-glm53"

echo ""
echo "=== 7. Huni & Lead İstatistiklerini Çek ==="
echo "curl -sS ${BASE_URL}/api/v1/landing-pages/eaglet-leadocean-glm53/stats"
