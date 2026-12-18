# API Documentation — AI Landing Page Agent (Component 1)

**Default Local Base URL:** `http://127.0.0.1:8000`
**Interactive Swagger UI:** `/docs`
**ReDoc:** `/redoc`
**OpenAPI 3.1 Spec (Postman / Insomnia / n8n):** [`docs/openapi.json`](./openapi.json) or `/openapi.json`

---

## Authentication

When `AGENT_API_KEY` is configured in `.env`, all `/api/*` endpoints (except `health` and `track`) require:

```http
Authorization: Bearer <AGENT_API_KEY>
```
Alternative header:
```http
X-API-Key: <AGENT_API_KEY>
```
Leave `AGENT_API_KEY` empty to disable authentication during local development.

---

## Endpoint Summary

| Method | Endpoint | Auth | Description |
|---|---|---|---|
| `GET` | `/api/v1/health` | No | Service health, default LLM provider, and configured model |
| `GET` | `/api/v1/models` | Yes | Live available models and pricing from PlusClouds Neo Cloud & AI and Gemini |
| `POST` | `/api/v1/analyze-brand` | Yes | Extract logo, color palette, fonts, and tone from a reference URL |
| `POST` | `/api/v1/uploads/image` | Yes | Upload a product image (`png, jpg, jpeg, webp, gif, svg`, max 8 MB) |
| `POST` | `/api/v1/uploads/style-asset` | Yes | Upload a reference screenshot (`png, jpg, webp`) or style guide (`pdf, md, txt, css, json`, max 10 MB) |
| `POST` | `/api/v1/landing-pages` | Yes | Generate a parametric landing page (`?format=json\|html&portable=true\|false`) |
| `GET` | `/api/v1/landing-pages` | Yes | List all stored pages with pageview, click, and lead counts |
| `GET` | `/api/v1/landing-pages/{slug}` | Yes | Fetch page metadata and HTML (`?version=N&format=json\|html&portable=true`) |
| `POST` | `/api/v1/landing-pages/{slug}/revise` | Yes | Revise an existing page via natural-language instruction and save a new version |
| `POST` | `/api/v1/landing-pages/{slug}/activate/{version}` | Yes | Roll back to / activate a specific version and refresh the cache |
| `GET` | `/api/v1/landing-pages/{slug}/download` | Yes | Download HTML (`?portable=true` embeds local uploads as inline base64) |
| `DELETE` | `/api/v1/landing-pages/{slug}` | Yes | Delete a page, all its versions, events, and cache entry |
| `POST` | `/api/v1/track` | No | Record pageview, CTA/WhatsApp click, or form submission and forward to webhook |
| `GET` | `/api/v1/landing-pages/{slug}/stats` | Yes | Retrieve funnel counts and captured lead records |
| `GET` | `/p/{slug}` | No | Serve cached HTML directly (`X-Cache: HIT\|MISS`) |

---

## Endpoint Examples

### 1. Generate a Landing Page — `POST /api/v1/landing-pages`

**Query Parameters:**
* `format`: `json` *(default)* or `html` *(returns raw `text/html` with `X-Slug` and `X-Version` headers)*
* `portable`: `true` or `false` *(default `false`; when `format=html`, embeds local images as inline base64)*

**Request Body (JSON):**
```json
{
  "product_name": "Eaglet & LeadOcean — Startup TR Pilot",
  "product_description": "LeadOcean finds your ideal B2B customers with AI; Eaglet automates email, WhatsApp, and CRM workflows. Launch with your first 50 qualified leads in one week.",
  "target_audience": "B2B SaaS and tech startups expanding globally",
  "product_images": [
    { "url": "https://example.com/dashboard.png", "caption": "Live Sales Pipeline" }
  ],
  "cta_links": [
    { "label": "Start Free 1-Week Pilot", "url": "https://plusclouds.com/tr/register", "kind": "signup", "price_note": "$0 / 50 Leads" },
    { "label": "Startup Growth Plan", "url": "https://plusclouds.com/tr/pricing", "kind": "buy", "price_note": "$149 / mo" }
  ],
  "whatsapp_number": "905550000000",
  "include_lead_form": true,
  "reference_url": "https://plusclouds.com",
  "style_guide": "Clean modern cloud/AI aesthetic with high contrast and crisp typography.",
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

**Success Response (`200 OK` — `format=json`):**
```json
{
  "slug": "eaglet-leadocean-startup-tr",
  "version": 1,
  "product_name": "Eaglet & LeadOcean — Startup TR Pilot",
  "live_url": "http://127.0.0.1:8000/p/eaglet-leadocean-startup-tr",
  "portable_download_url": "http://127.0.0.1:8000/api/pages/eaglet-leadocean-startup-tr/download?version=1&portable=true",
  "campaign_tag": "startup_tr_pilot",
  "assigned_rep": "emir",
  "brand_dna": { "site_title": "PlusClouds", "logo_url": "...", "primary_colors": ["#312e81"] },
  "plan_summary": { "headline": "...", "_model": "plusclouds/glm-5.3-flash", "_total_cost_usd": 0.000626 },
  "html": "<!DOCTYPE html>...",
  "versions": [{ "version": 1, "created_at": "2026-12-18 14:00:00 UTC", "note": "AI generate (plusclouds/glm-5.3-flash)" }],
  "created_at": "2026-12-18 14:00:00 UTC",
  "updated_at": "2026-12-18 14:00:00 UTC"
}
```

### 2. Revise an Existing Page — `POST /api/v1/landing-pages/{slug}/revise`
```bash
curl -X POST "http://127.0.0.1:8000/api/v1/landing-pages/eaglet-leadocean-startup-tr/revise" \
  -H "Content-Type: application/json" \
  -d '{
    "instruction": "Make the hero headline punchier and move the lead form right below the hero.",
    "llm_model": "plusclouds/glm-5.3-flash"
  }'
```
Existing `data-cta` attributes, `<form data-lp-form="true">`, tracking scripts, and ad pixels are automatically preserved and re-injected.

### 3. Upload a Visual Reference or Style Guide — `POST /api/v1/uploads/style-asset`
```bash
curl -X POST "http://127.0.0.1:8000/api/v1/uploads/style-asset" \
  -F "file=@brandbook.pdf"
```
Pass the returned object directly inside the `style_assets` array of `POST /api/v1/landing-pages`.

### 4. Outbound Webhook Payload (Eaglet / n8n / ActivePieces)
Whenever `form_submit`, `cta_click`, or `whatsapp_click` occurs on a page with `tracking.webhook_url` set, the service POSTs:

```json
{
  "source": "plusclouds_ai_landing_page_agent",
  "assigned_rep": "emir",
  "product_name": "Eaglet & LeadOcean — Startup TR Pilot",
  "event": {
    "id": 12,
    "slug": "eaglet-leadocean-startup-tr",
    "event_type": "form_submit",
    "campaign_tag": "startup_tr_pilot",
    "utm_source": "linkedin",
    "utm_medium": "ai_landing",
    "utm_campaign": "startup_tr_w1",
    "ref": "emir",
    "lead_name": "Jane Doe",
    "lead_email": "jane@example.com",
    "lead_phone": "+905551234567",
    "lead_company": "Acme SaaS",
    "lead_note": "Interested in the 1-week pilot",
    "created_at": "2026-12-18 14:15:00 UTC"
  }
}
```

---

## Error Codes
| Status | Meaning |
|---|---|
| `400` | Invalid or missing parameter (e.g., no CTA, WhatsApp, or form enabled; unsupported file extension) |
| `401` | Missing or invalid `AGENT_API_KEY` |
| `404` | Requested `slug` or `version` not found |
| `500` | Upstream LLM provider or generation error (details returned in `detail`) |
