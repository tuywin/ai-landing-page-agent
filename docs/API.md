# API Dokümantasyonu — AI Landing Page Agent (Component 1)

**Base URL (Lokal):** `http://127.0.0.1:8000`
**İnteraktif Swagger UI:** `/docs`
**ReDoc:** `/redoc`
**OpenAPI 3.1 Şeması (Postman / Insomnia / n8n import):** [`docs/openapi.json`](./openapi.json) veya `/openapi.json`

---

## Kimlik Doğrulama (Authentication)
`.env` dosyasında `AGENT_API_KEY` tanımlıysa tüm `/api/*` uçları (hariç: `health`, `track`) yetkilendirme başlığı ister:

```http
Authorization: Bearer <AGENT_API_KEY>
```
Alternatif başlık:
```http
X-API-Key: <AGENT_API_KEY>
```
`AGENT_API_KEY` boş bırakılırsa lokal geliştirme için doğrulama kapalı çalışır.

---

## Uç Nokta Özeti

| Metot | Uç | Auth | Açıklama |
|---|---|---|---|
| `GET` | `/api/v1/health` | Hayır | Servis durumu, aktif LLM sağlayıcı ve model bilgileri |
| `GET` | `/api/v1/models` | Evet | PlusClouds Neo Cloud & AI ve Gemini kullanılabilir modeller + fiyatlar |
| `POST` | `/api/v1/analyze-brand` | Evet | Referans web sitesinden logo, renk paleti, font ve ton çıkarır |
| `POST` | `/api/v1/uploads/image` | Evet | Ürün görseli yükler (`png, jpg, jpeg, webp, gif, svg`, max 8 MB) |
| `POST` | `/api/v1/uploads/style-asset` | Evet | Ekran görüntüsü (`png, jpg, webp`) veya style guide (`pdf, md, txt, css, json`, max 10 MB) yükler |
| `POST` | `/api/v1/landing-pages` | Evet | Parametrik landing page üretir (`?format=json\|html&portable=true\|false`) |
| `GET` | `/api/v1/landing-pages` | Evet | Tüm kayıtlı sayfaları ve ziyaret/tıklama/lead sayılarını listeler |
| `GET` | `/api/v1/landing-pages/{slug}` | Evet | Sayfa detayı ve HTML’i (`?version=N&format=json\|html&portable=true`) |
| `POST` | `/api/v1/landing-pages/{slug}/revise` | Evet | Mevcut sayfayı prompt ile revize edip yeni versiyon yayınlar |
| `POST` | `/api/v1/landing-pages/{slug}/activate/{version}` | Evet | Eski versiyonu aktif eder ve cache’i günceller |
| `GET` | `/api/v1/landing-pages/{slug}/download` | Evet | HTML dosyasını indirir (`?portable=true` yerel görselleri base64 gömer) |
| `DELETE` | `/api/v1/landing-pages/{slug}` | Evet | Sayfayı, versiyonlarını ve cache kaydını siler |
| `POST` | `/api/v1/track` | Hayır | Pageview, CTA/WhatsApp tıklama ve form gönderimi kaydeder + webhook iletir |
| `GET` | `/api/v1/landing-pages/{slug}/stats` | Evet | Ziyaret, tıklama, WhatsApp ve form lead hunisi |
| `GET` | `/p/{slug}` | Hayır | Cache’ten canlı HTML sunumu (`X-Cache: HIT\|MISS`) |

---

## Detaylı Uç Örnekleri

### 1. Yeni Landing Page Üret — `POST /api/v1/landing-pages`

**Query Parametreleri:**
* `format`: `json` *(varsayılan)* veya `html` *(doğrudan `text/html` döner; `X-Slug` ve `X-Version` başlıkları eklenir)*
* `portable`: `true` veya `false` *(varsayılan `false`; `format=html` iken yerel görselleri base64 gömer)*

**İstek Gövdesi (JSON):**
```json
{
  "product_name": "Eaglet & LeadOcean — Startup TR Pilot Paketi",
  "product_description": "LeadOcean ideal B2B müşterilerinizi yapay zekâ ile bulur; Eaglet satış akışınızı insansız yönetir. 1 haftada ilk 50 nitelikli B2B lead ile canlıya geçin.",
  "target_audience": "Global'e B2B satış yapan TR SaaS startupları",
  "product_images": [
    { "url": "https://example.com/dashboard.png", "caption": "Canlı Satış Hattı" }
  ],
  "cta_links": [
    { "label": "Ücretsiz 1 Haftalık Pilot", "url": "https://plusclouds.com/tr/register", "kind": "signup", "price_note": "0 TL / 50 Lead" },
    { "label": "Startup Büyüme Paketi", "url": "https://plusclouds.com/tr/pricing", "kind": "buy", "price_note": "$149 / ay" }
  ],
  "whatsapp_number": "905550000000",
  "include_lead_form": true,
  "reference_url": "https://plusclouds.com",
  "style_guide": "Modern kurumsal bulut ve yapay zekâ dili; net kontrast.",
  "style_assets": [],
  "brand_primary_color": "#312e81",
  "brand_accent_color": "#10b981",
  "language": "tr",
  "slug": "eaglet-leadocean-startup-tr",
  "llm_provider": "plusclouds",
  "llm_model": "plusclouds/glm-5.3-flash",
  "tracking": {
    "campaign_tag": "startup_tr_pilot",
    "utm_source": "linkedin",
    "utm_medium": "ai_landing",
    "utm_campaign": "startup_tr_w1",
    "assigned_rep": "emir",
    "webhook_url": "https://your-n8n-or-eaglet.com/webhook/lead",
    "tracking_links": [],
    "gtm_id": "GTM-XXXXXXX",
    "ga4_id": "G-XXXXXXXXXX",
    "meta_pixel_id": "123456789012",
    "noindex": true
  }
}
```

**Başarılı Yanıt (`200 OK` — `format=json`):**
```json
{
  "slug": "eaglet-leadocean-startup-tr",
  "version": 1,
  "product_name": "Eaglet & LeadOcean — Startup TR Pilot Paketi",
  "live_url": "http://127.0.0.1:8000/p/eaglet-leadocean-startup-tr",
  "portable_download_url": "http://127.0.0.1:8000/api/pages/eaglet-leadocean-startup-tr/download?version=1&portable=true",
  "campaign_tag": "startup_tr_pilot",
  "assigned_rep": "emir",
  "brand_dna": { "site_title": "PlusClouds", "logo_url": "...", "primary_colors": ["#312e81"] },
  "plan_summary": { "headline": "...", "_model": "plusclouds/glm-5.3-flash", "_total_cost_usd": 0.000626 },
  "html": "<!DOCTYPE html>...",
  "versions": [{ "version": 1, "created_at": "2026-12-18 14:00:00 UTC", "note": "AI üretim (plusclouds/glm-5.3-flash)" }],
  "created_at": "2026-12-18 14:00:00 UTC",
  "updated_at": "2026-12-18 14:00:00 UTC"
}
```

**Örnek `curl` (Doğrudan HTML alma):**
```bash
curl -X POST "http://127.0.0.1:8000/api/v1/landing-pages?format=html&portable=true" \
  -H "Content-Type: application/json" \
  -d @examples/startup-tr.json \
  -o landing.html
```

---

### 2. Mevcut Sayfayı Revize Et — `POST /api/v1/landing-pages/{slug}/revise`

```bash
curl -X POST "http://127.0.0.1:8000/api/v1/landing-pages/eaglet-leadocean-startup-tr/revise" \
  -H "Content-Type: application/json" \
  -d '{
    "instruction": "Hero başlığını daha kısa yap, formu hero hemen altına taşı.",
    "llm_model": "plusclouds/glm-5.3-flash"
  }'
```
Mevcut `data-cta`, `<form data-lp-form="true">` ve tracking/piksel script’leri otomatik korunur; yeni versiyon (`v2`, `v3`...) kaydedilir ve cache güncellenir.

---

### 3. Dosya / Görsel Yükleme — `POST /api/v1/uploads/style-asset`
```bash
curl -X POST "http://127.0.0.1:8000/api/v1/uploads/style-asset" \
  -F "file=@brandbook.pdf"
```
Dönen JSON nesnesi doğrudan `/api/v1/landing-pages` içindeki `style_assets` dizisine verilir.

---

### 4. Harici Webhook Formatı (Eaglet / n8n / ActivePieces)
Sayfada `form_submit`, `cta_click` veya `whatsapp_click` gerçekleştiğinde ve `tracking.webhook_url` tanımlıysa aşağıdaki payload otomatik `POST` edilir:

```json
{
  "source": "plusclouds_ai_landing_page_agent",
  "assigned_rep": "emir",
  "product_name": "Eaglet & LeadOcean — Startup TR Pilot Paketi",
  "event": {
    "id": 12,
    "slug": "eaglet-leadocean-startup-tr",
    "event_type": "form_submit",
    "campaign_tag": "startup_tr_pilot",
    "utm_source": "linkedin",
    "utm_medium": "ai_landing",
    "utm_campaign": "startup_tr_w1",
    "ref": "emir",
    "lead_name": "Ali Yılmaz",
    "lead_email": "ali@ornek.com",
    "lead_phone": "05551234567",
    "lead_company": "Örnek SaaS",
    "lead_note": "Pilot görüşmesi talep ediyorum",
    "created_at": "2026-12-18 14:15:00 UTC"
  }
}
```

---

## Hata Kodları
| Kod | Anlamı |
|---|---|
| `400` | Eksik/geçersiz parametre (örn. CTA, WhatsApp ve formun üçü de boş veya desteklenmeyen dosya uzantısı) |
| `401` | Geçersiz veya eksik `AGENT_API_KEY` |
| `404` | İstenen `slug` veya `version` bulunamadı |
| `500` | LLM sağlayıcı veya üretim hatası (detay `detail` alanında döner) |
