import asyncio
import base64
import json
import mimetypes
import re
import ssl
import time
from typing import Any

import httpx
from google import genai
from google.genai import types

from app.config import settings
from app.schemas import BrandDNA, GenerateLandingPageRequest
from app.services.html_postprocess import build_whatsapp_url, decorate_url_with_tracking

GEMINI_FALLBACK_MODELS = [
    "gemini-3.1-flash-lite",
    "gemini-3.5-flash",
    "gemini-3.6-flash",
    "gemini-3.5-flash-lite",
]

PLUSCLOUDS_FALLBACK_MODELS = [
    "plusclouds/glm-5.3-flash",
    "plusclouds/qwen3.6-27b",
    "plusclouds/gemma-4-31b-it",
    "plusclouds/glm-4.7-flash",
]

MULTIMODAL_MIMES = {
    "image/png",
    "image/jpeg",
    "image/webp",
    "application/pdf",
}
IMAGE_MIMES = {"image/png", "image/jpeg", "image/webp"}
TEXT_EXTS = {".txt", ".md", ".css", ".json"}


def _get_gemini_client() -> genai.Client:
    if not settings.gemini_api_key:
        raise RuntimeError("GEMINI_API_KEY tanımlı değil.")
    return genai.Client(
        vertexai=settings.gemini_use_vertexai,
        api_key=settings.gemini_api_key,
        http_options=types.HttpOptions(timeout=90_000),
    )


def _resolve_provider_and_model(req_provider: str = "auto", req_model: str = "") -> tuple[str, str]:
    model = (req_model or "").strip()
    prov = (req_provider or "auto").strip().lower()

    if model.startswith("plusclouds/"):
        return "plusclouds", model
    if model.startswith("gemini"):
        return "gemini", model

    if prov == "plusclouds":
        return "plusclouds", model or settings.plusclouds_model
    if prov == "gemini":
        return "gemini", model or settings.gemini_model

    # auto: prefer PlusClouds if sk-pc key is configured
    if settings.default_llm_provider == "plusclouds" and settings.plusclouds_api_key.startswith("sk-"):
        return "plusclouds", model or settings.plusclouds_model
    if settings.gemini_api_key:
        return "gemini", model or settings.gemini_model
    if settings.plusclouds_api_key:
        return "plusclouds", model or settings.plusclouds_model
    raise RuntimeError("Aktif bir LLM API anahtarı bulunamadı (.env içinde PLUSCLOUDS_API_KEY veya GEMINI_API_KEY tanımlayın).")


def _load_style_assets(
    req: GenerateLandingPageRequest,
) -> tuple[list[dict[str, Any]], list[str], list[str]]:
    """Loads uploaded style screenshots / PDF brandbooks as generic media dicts and reads text style guides."""
    media_items: list[dict[str, Any]] = []
    text_guides: list[str] = []
    used_names: list[str] = []
    uploads_dir = settings.uploads_dir.resolve()

    for asset in req.style_assets[:4]:
        raw_url = asset.url.strip()
        if "/uploads/" not in raw_url:
            continue
        filename = raw_url.split("/uploads/", 1)[1].split("?", 1)[0].strip("/")
        if not filename or "/" in filename or ".." in filename:
            continue
        fpath = (uploads_dir / filename).resolve()
        if not fpath.exists() or not str(fpath).startswith(str(uploads_dir)):
            continue

        ext = fpath.suffix.lower()
        mime = asset.mime_type or mimetypes.guess_type(str(fpath))[0] or ""
        display_name = asset.filename or filename

        if ext in TEXT_EXTS:
            try:
                content_txt = fpath.read_text(encoding="utf-8", errors="ignore")[:8000].strip()
                if content_txt:
                    text_guides.append(f"[{display_name}]\n{content_txt}")
                    used_names.append(display_name)
            except Exception:
                pass
        elif mime in MULTIMODAL_MIMES and fpath.stat().st_size <= 8 * 1024 * 1024:
            try:
                media_items.append({"bytes": fpath.read_bytes(), "mime_type": mime, "name": display_name})
                used_names.append(display_name)
            except Exception:
                pass

    return media_items, text_guides, used_names


async def _call_plusclouds(
    prompt: str,
    system_instruction: str,
    model_name: str,
    media_items: list[dict[str, Any]] | None = None,
    response_mime_type: str = "text/plain",
    temperature: float = 0.6,
) -> tuple[str, str, dict[str, Any]]:
    if not settings.plusclouds_api_key:
        raise RuntimeError("PLUSCLOUDS_API_KEY tanımlı değil.")
    base_url = settings.plusclouds_base_url.rstrip("/")
    endpoint = f"{base_url}/chat/completions"

    image_items = [m for m in (media_items or []) if m["mime_type"] in IMAGE_MIMES]

    def build_messages(include_images: bool) -> list[dict[str, Any]]:
        if include_images and image_items:
            parts: list[dict[str, Any]] = [{"type": "text", "text": prompt}]
            for img in image_items:
                b64 = base64.b64encode(img["bytes"]).decode("ascii")
                parts.append(
                    {
                        "type": "image_url",
                        "image_url": {"url": f"data:{img['mime_type']};base64,{b64}"},
                    }
                )
            user_content: Any = parts
        else:
            user_content = prompt
        return [
            {"role": "system", "content": system_instruction},
            {"role": "user", "content": user_content},
        ]

    models_to_try = [model_name] + [m for m in PLUSCLOUDS_FALLBACK_MODELS if m != model_name]
    headers = {
        "Authorization": f"Bearer {settings.plusclouds_api_key}",
        "Content-Type": "application/json",
    }
    errors: list[str] = []

    # Persistent keep-alive client + TLS 1.2 + SSE streaming + fast connect-reset retries
    ssl_ctx = ssl.create_default_context()
    ssl_ctx.maximum_version = ssl.TLSVersion.TLSv1_2
    timeout = httpx.Timeout(connect=10.0, read=90.0, write=15.0, pool=10.0)

    async with httpx.AsyncClient(timeout=timeout, verify=ssl_ctx) as client:
        for m in models_to_try:
            for try_images in ([True, False] if image_items else [False]):
                is_json = response_mime_type == "application/json"
                payload: dict[str, Any] = {
                    "model": m,
                    "messages": build_messages(try_images),
                    "temperature": temperature,
                    "max_tokens": 1800 if is_json else 9500,
                    "reasoning_effort": "low",
                    "stream": True,
                    "stream_options": {"include_usage": True},
                }

                last_err = ""
                for attempt in range(7):
                    try:
                        async with client.stream("POST", endpoint, headers=headers, json=payload) as resp:
                            if resp.status_code == 400 and ("stream_options" in payload or "reasoning_effort" in payload):
                                payload.pop("stream_options", None)
                                payload.pop("reasoning_effort", None)
                                continue
                            if resp.status_code == 400 and try_images:
                                last_err = "vision_unsupported"
                                break
                            if resp.status_code in (502, 503, 504) and attempt < 6:
                                await asyncio.sleep(0.5)
                                continue
                            if resp.status_code >= 400:
                                body_err = (await resp.aread()).decode("utf-8", errors="ignore")
                                last_err = f"{m} ({resp.status_code}): {body_err[:180]}"
                                break

                            chunks_text: list[str] = []
                            usage: dict[str, Any] = {}
                            async for line in resp.aiter_lines():
                                if not line or not line.startswith("data: "):
                                    continue
                                raw_data = line[6:].strip()
                                if raw_data == "[DONE]":
                                    break
                                try:
                                    evt = json.loads(raw_data)
                                except Exception:
                                    continue
                                if evt.get("usage"):
                                    usage = evt["usage"]
                                choices = evt.get("choices") or []
                                if choices:
                                    delta = choices[0].get("delta") or {}
                                    piece = delta.get("content")
                                    if piece:
                                        chunks_text.append(str(piece))

                            content = "".join(chunks_text).strip()
                            if content:
                                return content, m, usage
                            last_err = f"{m}: boş yanıt döndü"
                            break
                    except (httpx.ConnectError, httpx.ConnectTimeout, httpx.RemoteProtocolError, httpx.ReadError) as exc:
                        last_err = f"{m}: {type(exc).__name__}: {str(exc)[:120]}"
                        if attempt < 6:
                            await asyncio.sleep(0.3)
                            continue
                        break
                    except Exception as exc:
                        last_err = f"{m}: {type(exc).__name__}: {str(exc)[:140]}"
                        break

                if last_err == "vision_unsupported":
                    continue
                if last_err:
                    errors.append(last_err)
                break

    raise RuntimeError("PlusClouds AI NeoCloud çağrısı başarısız oldu: " + " | ".join(errors[:3]))


def _call_gemini_sync(
    prompt: str,
    system_instruction: str,
    model_name: str,
    media_items: list[dict[str, Any]] | None = None,
    response_mime_type: str = "text/plain",
    temperature: float = 0.6,
) -> tuple[str, str]:
    client = _get_gemini_client()
    errors: list[str] = []
    media_parts = [
        types.Part.from_bytes(data=m["bytes"], mime_type=m["mime_type"])
        for m in (media_items or [])
    ]
    contents: Any = [prompt, *media_parts] if media_parts else prompt
    models_to_try = [model_name] + [m for m in GEMINI_FALLBACK_MODELS if m != model_name]

    for m in models_to_try:
        for attempt in range(2):
            try:
                resp = client.models.generate_content(
                    model=m,
                    contents=contents,
                    config=types.GenerateContentConfig(
                        system_instruction=system_instruction,
                        temperature=temperature,
                        response_mime_type=response_mime_type,
                    ),
                )
                text = (resp.text or "").strip()
                if text:
                    return text, m
            except Exception as exc:
                err_str = str(exc)
                errors.append(f"{m}: {err_str[:160]}")
                if "503" in err_str and attempt == 0:
                    continue
                break

    raise RuntimeError("Gemini API çağrısı başarısız oldu: " + " | ".join(errors[:3]))


async def _call_llm(
    prompt: str,
    system_instruction: str,
    req_provider: str = "auto",
    req_model: str = "",
    media_items: list[dict[str, Any]] | None = None,
    response_mime_type: str = "text/plain",
    temperature: float = 0.6,
) -> tuple[str, str, float, dict[str, Any]]:
    provider, model_name = _resolve_provider_and_model(req_provider, req_model)
    t0 = time.perf_counter()
    usage: dict[str, Any] = {}
    if provider == "plusclouds":
        text, used_model, usage = await _call_plusclouds(
            prompt=prompt,
            system_instruction=system_instruction,
            model_name=model_name,
            media_items=media_items,
            response_mime_type=response_mime_type,
            temperature=temperature,
        )
    else:
        text, used_model = await asyncio.to_thread(
            _call_gemini_sync,
            prompt,
            system_instruction,
            model_name,
            media_items,
            response_mime_type,
            temperature,
        )
    elapsed = round(time.perf_counter() - t0, 2)
    return text, used_model, elapsed, usage


def _safe_json_parse(raw: str) -> dict[str, Any]:
    cleaned = raw.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```[a-zA-Z0-9_-]*\s*", "", cleaned)
        cleaned = re.sub(r"\s*```$", "", cleaned).strip()
    try:
        return json.loads(cleaned)
    except Exception:
        match = re.search(r"\{.*\}", cleaned, re.DOTALL)
        if match:
            try:
                return json.loads(match.group(0))
            except Exception:
                pass
    return {"raw_plan": cleaned[:600]}


def _format_cta_links_for_prompt(req: GenerateLandingPageRequest) -> str:
    links = req.normalized_cta_links()
    if not links:
        return "CTA linki verilmedi."
    lines = []
    for idx, link in enumerate(links):
        dec = decorate_url_with_tracking(link.url, req)
        role = "primary" if idx == 0 else f"plan_{idx+1}"
        price = f" | Fiyat/Not: {link.price_note}" if link.price_note else ""
        lines.append(f'- [{role}] Tip={link.kind} | Metin="{link.label}"{price} | href="{dec}" (data-cta="{role}")')
    return "\n".join(lines)


def _format_images_for_prompt(req: GenerateLandingPageRequest) -> str:
    imgs = req.normalized_images()
    if not imgs:
        return "Ürün görseli verilmedi (CSS/HTML ile içi dolu, gerçekçi ürün arayüzü dashboard kartı çiz)."
    lines = []
    for i, img in enumerate(imgs, start=1):
        cap = f" — Açıklama: {img.caption}" if img.caption else ""
        lines.append(f"- Görsel {i}: {img.url}{cap}")
    return "\n".join(lines)


async def plan_landing_page(req: GenerateLandingPageRequest, brand_dna: BrandDNA) -> tuple[dict[str, Any], str]:
    lang_label = "Türkçe" if req.language == "tr" else "English"
    media_items, text_guides, used_assets = _load_style_assets(req)
    if used_assets:
        brand_dna.style_assets_used = used_assets

    color_hints = list(brand_dna.primary_colors + brand_dna.accent_colors)
    if req.brand_primary_color.strip():
        color_hints.insert(0, req.brand_primary_color.strip())
    if req.brand_accent_color.strip():
        color_hints.insert(1, req.brand_accent_color.strip())

    combined_style_guide = "\n\n".join(
        p for p in [req.style_guide.strip(), *text_guides] if p
    ) or "Yok"

    system_prompt = (
        "Sen dönüşüm odaklı (CRO) kıdemli bir B2B/SaaS büyüme stratejistisin. "
        "Verilen ürün bilgisi, marka DNA'sı ve varsa ekli görsel referans/style guide dokümanına göre "
        "yüksek dönüşümlü bir kampanya landing page planı çıkar. "
        "Sadece geçerli JSON döndür, başka açıklama ekleme."
    )
    user_prompt = f"""
Dil: {lang_label}

--- ÜRÜN BİLGİLERİ ---
Satılacak Ürün: {req.product_name}
Ürün Detayı / Açıklaması: {req.product_description}
Hedef Kitle: {req.target_audience or "Belirtilmedi (ürün açıklamasından çıkar)"}
Satın Alım / Üyelik Linkleri:
{_format_cta_links_for_prompt(req)}
WhatsApp: {"Var" if req.whatsapp_number else "Yok"}
Ürün Görseli Sayısı: {len(req.normalized_images())}

--- MARKA DNA & STYLE GUIDE ---
Referans Site: {brand_dna.source_url or "Yok"}
Site Başlığı: {brand_dna.site_title or "-"}
Marka Renkleri: {color_hints}
Sabit Renk Tercihi: Ana={req.brand_primary_color or '-'}, Vurgu={req.brand_accent_color or '-'}
Fontlar: {brand_dna.fonts}
Zemin Tonu: {brand_dna.background_tone}
Örnek Başlıklar: {brand_dna.headings_sample}
Ekli Style Guide Dosyaları / Ekran Görüntüleri: {used_assets or "Yok"}
Style Guide Metni:
{combined_style_guide}

Aşağıdaki JSON şemasında net, ikna edici, abartısız ve somut bir sayfa planı üret:
{{
  "badge": "Kısa üst rozet metni (2-5 kelime)",
  "headline": "Güçlü, net ana başlık (max 12 kelime)",
  "subheadline": "Değer önerisini 1-2 cümlede net açıklayan alt başlık",
  "primary_color": "#hex",
  "secondary_color": "#hex",
  "surface_style": "light veya dark",
  "font_family": "Google Fonts font adı (örn. Plus Jakarta Sans veya Inter)",
  "visual_direction": "Referans site / görselden çıkarılan görsel hissin 1 cümlelik özeti",
  "benefits": [
    {{"title": "Kısa başlık", "desc": "1-2 cümle somut fayda"}},
    {{"title": "Kısa başlık", "desc": "1-2 cümle somut fayda"}},
    {{"title": "Kısa başlık", "desc": "1-2 cümle somut fayda"}}
  ],
  "steps": [
    {{"step": "01", "title": "Adım 1", "desc": "Kısa açıklama"}},
    {{"step": "02", "title": "Adım 2", "desc": "Kısa açıklama"}},
    {{"step": "03", "title": "Adım 3", "desc": "Kısa açıklama"}}
  ],
  "trust_metrics": [
    {{"value": "Kısa vurgu", "label": "Açıklama"}},
    {{"value": "Kısa vurgu", "label": "Açıklama"}},
    {{"value": "Kısa vurgu", "label": "Açıklama"}}
  ],
  "faq": [
    {{"q": "Sık soru 1", "a": "Net yanıt 1"}},
    {{"q": "Sık soru 2", "a": "Net yanıt 2"}},
    {{"q": "Sık soru 3", "a": "Net yanıt 3"}}
  ],
  "closing_cta_headline": "Kapanış aksiyon başlığı",
  "closing_cta_sub": "Kapanış destek cümlesi"
}}
"""
    raw, used_model, elapsed, usage = await _call_llm(
        prompt=user_prompt,
        system_instruction=system_prompt,
        req_provider=req.llm_provider,
        req_model=req.llm_model,
        media_items=media_items,
        response_mime_type="application/json",
        temperature=0.55,
    )
    plan = _safe_json_parse(raw)
    plan["_model"] = used_model
    plan["_plan_seconds"] = elapsed
    if usage:
        plan["_plan_usage"] = {
            "tokens": usage.get("total_tokens"),
            "cost_usd": usage.get("cost"),
        }
    return plan, used_model


async def generate_landing_html(
    req: GenerateLandingPageRequest,
    brand_dna: BrandDNA,
    plan: dict[str, Any],
) -> tuple[str, str, float, dict[str, Any]]:
    wa_url = build_whatsapp_url(req)
    lang_label = "Türkçe" if req.language == "tr" else "English"
    media_items, text_guides, used_assets = _load_style_assets(req)
    cta_links = req.normalized_cta_links()
    has_multi_plans = len(cta_links) >= 2 and any(l.price_note for l in cta_links)

    combined_style_guide = "\n\n".join(
        p for p in [req.style_guide.strip(), *text_guides] if p
    ) or "Yok"

    system_prompt = (
        "Sen ödüllü bir SaaS ürün tasarımcısı ve kıdemli frontend geliştiricisisin. "
        "Verilen marka DNA'sına, varsa ekli görsel referans/style guide dokümanına ve dönüşüm planına göre TEK DOSYALIK, "
        "harici build gerektirmeyen, mobilde ve masaüstünde kusursuz görünen, modern ve güven veren bir HTML landing page üret.\n"
        "KESİN KURALLAR:\n"
        "1. Sadece saf HTML kodu döndür (<!DOCTYPE html> ile başla, </html> ile bitir; açıklama veya markdown kod bloğu yazma).\n"
        "2. Tasarım için <script src=\"https://cdn.tailwindcss.com\"></script> ve Google Fonts kullan; ASLA inline tailwind.config <script> yazma (güvenlik gereği temizlenir). Özel marka renkleri için doğrudan Tailwind arbitrary değerleri (bg-[#1e3a8a], text-[#1e3a8a]) veya <style> içinde CSS değişkenleri kullan; her butonun arka plan ve yazı kontrastı yüksek ve okunaklı olsun.\n"
        "3. HİÇBİR özel <script> yazma (tracking, GTM/GA4/Meta Pixel ve form gönderimi backend tarafından otomatik enjekte edilecek).\n"
        "4. Verilen HER satın alma / üyelik linkini eksiksiz href ve data-cta attribute'u ile kullan.\n"
        "5. WhatsApp linki verildiyse data-cta=\"whatsapp\" ile şık bir WhatsApp butonu ekle.\n"
        "6. Eğer birden fazla paket/satın alma linki (fiyat/paket notuyla) verildiyse, mutlaka net ve şık bir 'Paketler / Seçenekler' kart bölümü oluştur ve her kartta ilgili linkin butonunu koy.\n"
        "7. Eğer form isteniyorsa tam olarak <form data-lp-form=\"true\"> kullan ve içinde name, email, phone, company, note adlı input alanları ve type=\"submit\" butonu bulunsun.\n"
        "8. SSS bölümü için JavaScript gerektirmeyen native <details> ve <summary> etiketlerini şık şekilde tasarla.\n"
        "9. Ürün görselleri verildiyse bunların TAMAMINI zarif kart/vitrin içinde kullan (object-cover / rounded / shadow ve varsa açıklamasıyla). Görsel verilmediyse CSS/HTML ile içi dolu, gerçekçi ve şık bir ürün dashboard önizleme kartı (pencere başlığı + 3 mini KPI kutusu + 3-4 örnek veri satırı/durum rozeti; boş siyah kutu bırakma!) çiz.\n"
        "10. Görsel hiyerarşi, boşluk (whitespace), kontrast ve mobil uyum (responsive) kusursuz olsun."
    )

    user_prompt = f"""
Dil: {lang_label}

=== SAYFA PLANI (JSON) ===
{json.dumps(plan, ensure_ascii=False, indent=2)}

=== MARKA DNA & GÖRSEL REFERANS ===
Logo URL: {brand_dna.logo_url or "Yok (ürün/marka adını temiz tipografiyle logo olarak yaz)"}
Favicon URL: {brand_dna.favicon_url or "Yok"}
Referans Site: {brand_dna.source_url or "Yok"}
Marka Renkleri: {brand_dna.primary_colors + brand_dna.accent_colors}
Sabit Renk Tercihi: Ana={req.brand_primary_color or '-'}, Vurgu={req.brand_accent_color or '-'}
Fontlar: {brand_dna.fonts}
Zemin Tonu: {brand_dna.background_tone}
Ekli Görsel/PDF Referanslar: {used_assets or "Yok"}
Style Guide Metni:
{combined_style_guide}

=== ÜRÜN & SATIN ALIM / ÜYELİK LİNKLERİ ===
Ürün Adı: {req.product_name}
Ürün Açıklaması: {req.product_description}
Hedef Kitle: {req.target_audience or "-"}
Satın Alım / Üyelik Linkleri (HEPSİNİ KULLAN):
{_format_cta_links_for_prompt(req)}
WhatsApp CTA: href="{wa_url or '-'}" (varsa data-cta="whatsapp")
Gömülü Lead Formu Eklensin mi?: {"EVET (<form data-lp-form=\"true\">)" if req.include_lead_form else "HAYIR"}
Kampanya Etiketi: {req.tracking.campaign_tag}

=== ÜRÜN GÖRSELLERİ ===
{_format_images_for_prompt(req)}

Bölüm sırası:
1. Temiz sticky üst bar (Logo / Marka adı + kısa nav linkleri + Ana CTA butonu)
2. Etkileyici Hero bölümü (Üst rozet, güçlü H1, net alt açıklama, Ana CTA + varsa ikincil/WhatsApp CTA, sağda/altta ilk ürün görseli veya içi dolu şık UI dashboard kartı)
3. Güven / Öne Çıkan Değer şeridi (3 vurgu kutusu)
4. Ürün Özellikleri / Faydalar bölümü (3-4 modern kart, temiz inline SVG ikonlarla)
5. Varsa ek ürün görselleri galerisi (açıklamalarıyla)
6. "Nasıl Çalışır?" (3 net adım)
7. {"Paketler & Satın Alım / Üyelik Seçenekleri (her link için ayrı şık kart ve CTA butonu)" if has_multi_plans else "Öne Çıkan Teklif Vurgusu"}
8. {"Hızlı Pilot / Başvuru Formu (<form data-lp-form=\"true\"> — Ad Soyad [name='name'], İş E-postası [name='email'], Telefon [name='phone'], Şirket [name='company'], Kısa Not [name='note'])" if req.include_lead_form else ""}
9. Sıkça Sorulan Sorular (<details><summary> ile)
10. Kapanış CTA bandı + sade footer

Şimdi eksiksiz, modern, yüksek dönüşümlü tek dosyalık HTML'i üret.
"""
    html, used_model, elapsed, usage = await _call_llm(
        prompt=user_prompt,
        system_instruction=system_prompt,
        req_provider=req.llm_provider,
        req_model=req.llm_model,
        media_items=media_items,
        response_mime_type="text/plain",
        temperature=0.65,
    )
    return html, used_model, elapsed, usage


async def revise_landing_html(
    current_html: str,
    instruction: str,
    req: GenerateLandingPageRequest,
    req_provider: str = "auto",
    req_model: str = "",
) -> tuple[str, str, float]:
    system_prompt = (
        "Sen kıdemli bir frontend ve dönüşüm tasarımcısısın. "
        "Verilen mevcut landing page HTML'ini kullanıcının revizyon talimatına göre güncelle.\n"
        "KURALLAR:\n"
        "1. Sadece güncel saf HTML'i döndür (<!DOCTYPE html> ile başla, </html> ile bitir; açıklama veya markdown çiti koyma).\n"
        "2. Mevcut data-cta attribute'larını (primary, secondary, plan_*, whatsapp) ve <form data-lp-form=\"true\"> yapısını bozma.\n"
        "3. Özel <script> yazma (tracking ve pixel scriptleri sistem tarafından otomatik yeniden enjekte edilir).\n"
        "4. İstenen değişikliği net ve kaliteli şekilde uygula, mobil uyumu koru."
    )
    user_prompt = f"""
REVİZYON TALİMATI:
{instruction}

MEVCUT HTML:
{current_html}
"""
    prov = req_provider if req_provider != "auto" else req.llm_provider
    mod = req_model or req.llm_model
    html, used_model, elapsed, _ = await _call_llm(
        prompt=user_prompt,
        system_instruction=system_prompt,
        req_provider=prov,
        req_model=mod,
        response_mime_type="text/plain",
        temperature=0.5,
    )
    return html, used_model, elapsed
