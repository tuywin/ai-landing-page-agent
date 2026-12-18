# AI Landing Page Agent (CLI + HTTP REST + Studio)

Ana web sitesini build etmeden ve web geliştiricisine bağımlı kalmadan; **CLI**, **HTTP REST API** veya opsiyonel **Web Studio** üzerinden parametrik olarak yüksek dönüşümlü landing page üreten, cache’ten servis eden ve ilk ziyaretten Eaglet CRM / reklam piksellerine kadar ölçen Python + FastAPI ajanı.

**Desteklenen LLM Sağlayıcıları:**
* **PlusClouds Neo Cloud & AI** (`https://ai2.plusclouds.com/ai/v1` — `plusclouds/glm-5.3-flash`, `plusclouds/qwen3.6-27b`, `plusclouds/gemma-4-31b-it` vb.)
* **Google Gemini** (`gemini-3.1-flash-lite` ve uyumlu modeller)

---

## Özellikler
1. **Satılacak ürün** — Ürün adı, özel slug, dil (`tr`/`en`), hedef kitle.
2. **Ürün detayı & açıklaması** — Önce dönüşüm stratejisi (CRO) planına, ardından tek dosyalık responsive HTML’e işlenir.
3. **Ürün görselleri** — URL veya lokal dosya yükleme + taşınabilir HTML indirmede (`--portable` / `?portable=true`) otomatik `base64` gömme.
4. **Çoklu satın alım & üyelik linkleri** — Sınırsız paket/plan linki (`buy` / `signup` / `demo` + fiyat notu), kampanya kodlu WhatsApp butonu ve gömülü lead formu.
5. **Görsel tat, doku & style guide** — Referans web sitesinden otomatik logo/renk/font/ton analizi + multimodal ekran görüntüsü (`PNG/JPG/WEBP`) ve brandbook/style guide (`PDF/MD/TXT/CSS/JSON`) desteği.
6. **Takip linkleri & ölçüm** — Tüm linklere otomatik UTM + `tag` + `ref` ekleme, gömülü pageview/click/form tracking, Eaglet/n8n webhook iletimi, harici takip linkleri ve güvenli **GTM / GA4 / Meta Pixel** enjeksiyonu.
7. **Cache & Versiyonlama** — SQLite + dosya versiyonları (`v1`, `v2`, ...) + RAM cache üzerinden `/p/{slug}` (`X-Cache: HIT`) sunumu.

---

## Hızlı Kurulum

### Seçenek A — Lokal Python (Python 3.11+)
```bash
git clone https://github.com/tuywin/ai-landing-page-agent.git
cd ai-landing-page-agent

python3 -m venv .venv
.venv/bin/pip install -r requirements.txt

cp .env.example .env
# .env içine PLUSCLOUDS_API_KEY (sk-pc-...) veya GEMINI_API_KEY yazın
```

### Seçenek B — Docker Compose
```bash
cp .env.example .env
# .env içine API anahtarınızı ekleyin
docker compose up -d --build
```

---

## 1. CLI Kullanımı (UI’sız, %100 Parametrik)

### Parametrelerden Doğrudan Üretme
```bash
./lp-agent generate \
  --product-name "Eaglet & LeadOcean — Startup TR" \
  --description "LeadOcean ideal B2B müşterilerinizi bulur, Eaglet satış akışını insansız yönetir." \
  --cta "Ücretsiz Pilot|https://plusclouds.com/tr/register|signup|0 TL" \
  --cta "Büyüme Paketi|https://plusclouds.com/tr/pricing|buy|$149/ay" \
  --whatsapp 905550000000 \
  --reference-url "https://plusclouds.com" \
  --campaign-tag startup_tr_pilot \
  --utm-source linkedin --utm-campaign startup_tr_w1 --rep emir \
  --model plusclouds/glm-5.3-flash \
  --portable --output ./cikti.html --json
```

### JSON Config Dosyası veya `stdin` ile Üretme
```bash
# JSON dosyası ile
./lp-agent generate --config examples/startup-tr.json --portable -o ./cikti.html --json

# Unix pipe / stdin (n8n, CI veya script entegrasyonu için)
cat examples/startup-tr.json | ./lp-agent generate --stdin --stdout-html > ./cikti.html

# Uzak HTTP REST sunucusuna karşı CLI çalıştırma
./lp-agent generate --api-url http://127.0.0.1:8000 --config examples/startup-tr.json --json
```

### Diğer CLI Komutları
```bash
./lp-agent revise <slug> --instruction "Hero başlığını daha kısa yap" -o ./yeni.html
./lp-agent list --json
./lp-agent get <slug> --portable -o ./page.html
./lp-agent stats <slug> --json
./lp-agent models
./lp-agent delete <slug>
```

---

## 2. HTTP REST API Kullanımı

Sunucuyu başlatma:
```bash
.venv/bin/uvicorn app.main:app --host 0.0.0.0 --port 8000
```

> **Opsiyonel Güvenlik:** `.env` içine `AGENT_API_KEY=...` eklerseniz tüm `/api/*` uçları `Authorization: Bearer <AGENT_API_KEY>` (veya `X-API-Key`) başlığını zorunlu kılar.

| Metot | Uç | Açıklama |
|---|---|---|
| `GET` | `/api/v1/health` | Sağlık ve aktif LLM yapılandırması |
| `GET` | `/api/v1/models` | PlusClouds NeoCloud & Gemini aktif model listesi |
| `POST` | `/api/v1/landing-pages` | Parametrik landing page üret (`?format=json` veya `?format=html&portable=true`) |
| `POST` | `/api/v1/landing-pages/{slug}/revise` | Mevcut sayfayı talimatla revize et |
| `GET` | `/api/v1/landing-pages` | Tüm sayfalar ve ziyaret/tıklama/lead özetleri |
| `GET` | `/api/v1/landing-pages/{slug}` | Sayfa metadata + HTML (`?format=html&version=2&portable=true`) |
| `POST` | `/api/v1/landing-pages/{slug}/activate/{version}` | Eski versiyona dön ve cache’i güncelle |
| `DELETE` | `/api/v1/landing-pages/{slug}` | Sayfayı ve cache kaydını sil |
| `GET` | `/api/v1/landing-pages/{slug}/stats` | Ziyaret, CTA/WhatsApp tıklama ve lead kayıtları |
| `POST` | `/api/v1/track` | Pageview / tıklama / form kaydı + harici webhook iletimi |
| `GET` | `/p/{slug}` | Cache’ten (`X-Cache: HIT`) milisaniyede canlı HTML sunumu |

### Örnek `curl` Çağrıları
```bash
# JSON yanıt (slug, live_url, version, cost_usd, html)
curl -X POST http://127.0.0.1:8000/api/v1/landing-pages \
  -H "Content-Type: application/json" \
  -d @examples/startup-tr.json

# Doğrudan tek dosyalık ham HTML
curl -X POST "http://127.0.0.1:8000/api/v1/landing-pages?format=html&portable=true" \
  -H "Content-Type: application/json" \
  -d @examples/startup-tr.json \
  -o landing.html
```

* **Tam API Referansı:** [`docs/API.md`](./docs/API.md)
* **OpenAPI 3.1 JSON (Postman / n8n import):** [`docs/openapi.json`](./docs/openapi.json)
* **Swagger / OpenAPI:** `http://127.0.0.1:8000/docs`
* **ReDoc:** `http://127.0.0.1:8000/redoc`
* **Web Studio (Opsiyonel):** `http://127.0.0.1:8000`
