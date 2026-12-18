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
        raise RuntimeError("GEMINI_API_KEY is not configured.")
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
    raise RuntimeError("No active LLM API key found (set PLUSCLOUDS_API_KEY or GEMINI_API_KEY in .env).")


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
        raise RuntimeError("PLUSCLOUDS_API_KEY is not configured.")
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
                            last_err = f"{m}: empty response returned"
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

    raise RuntimeError("PlusClouds AI NeoCloud call failed: " + " | ".join(errors[:3]))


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

    raise RuntimeError("Gemini API call failed: " + " | ".join(errors[:3]))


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
        return "No CTA links provided."
    lines = []
    for idx, link in enumerate(links):
        dec = decorate_url_with_tracking(link.url, req)
        role = "primary" if idx == 0 else f"plan_{idx+1}"
        price = f" | Price/Note: {link.price_note}" if link.price_note else ""
        lines.append(f'- [{role}] Type={link.kind} | Label="{link.label}"{price} | href="{dec}" (data-cta="{role}")')
    return "\n".join(lines)


def _format_images_for_prompt(req: GenerateLandingPageRequest) -> str:
    imgs = req.normalized_images()
    if not imgs:
        return "No product images provided (draw a populated, realistic product UI dashboard card using HTML/CSS)."
    lines = []
    for i, img in enumerate(imgs, start=1):
        cap = f" — Caption: {img.caption}" if img.caption else ""
        lines.append(f"- Image {i}: {img.url}{cap}")
    return "\n".join(lines)


async def plan_landing_page(req: GenerateLandingPageRequest, brand_dna: BrandDNA) -> tuple[dict[str, Any], str]:
    lang_label = "Turkish (Türkçe)" if req.language == "tr" else "English"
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
    ) or "None"

    system_prompt = (
        "You are a senior conversion-rate-optimization (CRO) B2B/SaaS growth strategist. "
        "Based on the provided product information, brand DNA, and any attached visual reference or style guide, "
        "produce a high-converting campaign landing page plan. "
        "Return ONLY valid JSON with no extra commentary."
    )
    user_prompt = f"""
Output language for all copy fields: {lang_label}

--- PRODUCT DETAILS ---
Product Name: {req.product_name}
Product Description: {req.product_description}
Target Audience: {req.target_audience or "Not specified (infer from product description)"}
Purchase / Signup Links:
{_format_cta_links_for_prompt(req)}
WhatsApp: {"Yes" if req.whatsapp_number else "No"}
Product Image Count: {len(req.normalized_images())}

--- BRAND DNA & STYLE GUIDE ---
Reference Website: {brand_dna.source_url or "None"}
Site Title: {brand_dna.site_title or "-"}
Brand Colors: {color_hints}
Pinned Color Preference: Primary={req.brand_primary_color or '-'}, Accent={req.brand_accent_color or '-'}
Fonts: {brand_dna.fonts}
Background Tone: {brand_dna.background_tone}
Sample Headings: {brand_dna.headings_sample}
Attached Style Guide Files / Screenshots: {used_assets or "None"}
Style Guide Text:
{combined_style_guide}

Produce a clear, persuasive, grounded, and concrete page plan matching this JSON schema:
{{
  "badge": "Short top badge text (2-5 words)",
  "headline": "Strong, clear main headline (max 12 words)",
  "subheadline": "Subheadline explaining the value proposition in 1-2 sentences",
  "primary_color": "#hex",
  "secondary_color": "#hex",
  "surface_style": "light or dark",
  "font_family": "Google Fonts family name (e.g. Plus Jakarta Sans or Inter)",
  "visual_direction": "One-sentence summary of the visual feel derived from the reference site or image",
  "benefits": [
    {{"title": "Short title", "desc": "1-2 sentences of concrete benefit"}},
    {{"title": "Short title", "desc": "1-2 sentences of concrete benefit"}},
    {{"title": "Short title", "desc": "1-2 sentences of concrete benefit"}}
  ],
  "steps": [
    {{"step": "01", "title": "Step 1", "desc": "Short description"}},
    {{"step": "02", "title": "Step 2", "desc": "Short description"}},
    {{"step": "03", "title": "Step 3", "desc": "Short description"}}
  ],
  "trust_metrics": [
    {{"value": "Short highlight", "label": "Label"}},
    {{"value": "Short highlight", "label": "Label"}},
    {{"value": "Short highlight", "label": "Label"}}
  ],
  "faq": [
    {{"q": "Question 1", "a": "Clear answer 1"}},
    {{"q": "Question 2", "a": "Clear answer 2"}},
    {{"q": "Question 3", "a": "Clear answer 3"}}
  ],
  "closing_cta_headline": "Closing CTA headline",
  "closing_cta_sub": "Closing supporting sentence"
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
    lang_label = "Turkish (Türkçe)" if req.language == "tr" else "English"
    media_items, text_guides, used_assets = _load_style_assets(req)
    cta_links = req.normalized_cta_links()
    has_multi_plans = len(cta_links) >= 2 and any(l.price_note for l in cta_links)

    combined_style_guide = "\n\n".join(
        p for p in [req.style_guide.strip(), *text_guides] if p
    ) or "None"

    system_prompt = (
        "You are an award-winning SaaS product designer and senior frontend engineer. "
        "Using the provided brand DNA, any attached visual reference or style guide, and the conversion plan, "
        "generate a SINGLE-FILE HTML landing page that requires no external build step and looks polished on both mobile and desktop.\n"
        "STRICT RULES:\n"
        "1. Return ONLY raw HTML (start with <!DOCTYPE html> and end with </html>; no explanations or markdown code fences).\n"
        "2. Use <script src=\"https://cdn.tailwindcss.com\"></script> and Google Fonts; NEVER write an inline tailwind.config <script> (it is stripped by the sanitizer). Use direct Tailwind arbitrary color values (bg-[#1e3a8a], text-[#1e3a8a]) or CSS variables inside <style>, ensuring every button has high, readable foreground/background contrast.\n"
        "3. Do NOT write any custom <script> tags (tracking, GTM/GA4/Meta Pixel, and form submission are injected automatically by the backend).\n"
        "4. Include EVERY provided purchase/signup link with its exact href and data-cta attribute.\n"
        "5. If a WhatsApp link is provided, include a clean WhatsApp button with data-cta=\"whatsapp\".\n"
        "6. If multiple plan/purchase links with price notes are provided, build a clear 'Plans / Options' card section with each link's CTA button.\n"
        "7. If a lead form is requested, use <form data-lp-form=\"true\"> containing inputs named name, email, phone, company, note and a type=\"submit\" button.\n"
        "8. Build the FAQ section using styled native <details> and <summary> elements (no JavaScript required).\n"
        "9. If product images are provided, display ALL of them in clean showcase cards (object-cover / rounded / shadow, plus captions if given). If no images are provided, build a realistic, populated product UI dashboard preview card using HTML/CSS (window header, 3 mini KPI boxes, 3-4 sample data rows or status badges — never leave an empty dark box).\n"
        "10. Maintain crisp visual hierarchy, generous whitespace, strong contrast, and responsive mobile layouts.\n"
        "11. Write all visible page copy, labels, navigation, and form placeholders strictly in the requested output language."
    )

    user_prompt = f"""
Output language for all visible page text: {lang_label}

=== PAGE PLAN (JSON) ===
{json.dumps(plan, ensure_ascii=False, indent=2)}

=== BRAND DNA & VISUAL REFERENCE ===
Logo URL: {brand_dna.logo_url or "None (render the product/brand name with clean typography as the logo)"}
Favicon URL: {brand_dna.favicon_url or "None"}
Reference Website: {brand_dna.source_url or "None"}
Brand Colors: {brand_dna.primary_colors + brand_dna.accent_colors}
Pinned Color Preference: Primary={req.brand_primary_color or '-'}, Accent={req.brand_accent_color or '-'}
Fonts: {brand_dna.fonts}
Background Tone: {brand_dna.background_tone}
Attached Image/PDF References: {used_assets or "None"}
Style Guide Text:
{combined_style_guide}

=== PRODUCT & PURCHASE / SIGNUP LINKS ===
Product Name: {req.product_name}
Product Description: {req.product_description}
Target Audience: {req.target_audience or "-"}
Purchase / Signup Links (USE ALL):
{_format_cta_links_for_prompt(req)}
WhatsApp CTA: href="{wa_url or '-'}" (use data-cta="whatsapp" if provided)
Include Embedded Lead Form?: {"YES (<form data-lp-form=\"true\">)" if req.include_lead_form else "NO"}
Campaign Tag: {req.tracking.campaign_tag}

=== PRODUCT IMAGES ===
{_format_images_for_prompt(req)}

Section order:
1. Clean sticky top bar (Logo / brand name + concise nav links + primary CTA button)
2. Compelling hero section (top badge, strong H1, clear subheadline, primary CTA + optional secondary/WhatsApp CTA, first product image or populated UI dashboard card on the right/below)
3. Trust / key value strip (3 highlight boxes)
4. Product features / benefits section (3-4 modern cards with clean inline SVG icons)
5. Additional product images gallery if provided (with captions)
6. "How It Works" (3 clear steps)
7. {"Plans & Purchase / Signup Options (separate card and CTA button for each link)" if has_multi_plans else "Featured Offer Highlight"}
8. {"Quick Pilot / Application Form (<form data-lp-form=\"true\"> — Full Name [name='name'], Work Email [name='email'], Phone [name='phone'], Company [name='company'], Short Note [name='note'])" if req.include_lead_form else ""}
9. Frequently Asked Questions (using <details><summary>)
10. Closing CTA band + minimal footer

Now generate the complete, modern, high-converting single-file HTML.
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
        "You are a senior frontend engineer and conversion designer. "
        "Update the provided landing page HTML according to the user's revision instruction.\n"
        "RULES:\n"
        "1. Return ONLY raw updated HTML (start with <!DOCTYPE html> and end with </html>; no explanations or markdown fences).\n"
        "2. Preserve existing data-cta attributes (primary, secondary, plan_*, whatsapp) and the <form data-lp-form=\"true\"> structure.\n"
        "3. Do NOT write custom <script> tags (tracking and pixel scripts are automatically re-injected by the backend).\n"
        "4. Apply the requested change cleanly while maintaining mobile responsiveness and the page's original language."
    )
    user_prompt = f"""
REVISION INSTRUCTION:
{instruction}

CURRENT HTML:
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
