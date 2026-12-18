import re
import ssl
import uuid
from typing import Any

import httpx

from app.config import settings
from app.schemas import GenerateLandingPageRequest
from app.services.brand_analyzer import analyze_brand
from app.services.html_postprocess import make_html_portable, sanitize_and_inject_tracking
from app.services.llm_agent import generate_landing_html, plan_landing_page, revise_landing_html
from app.services.storage import store

TURKISH_MAP = str.maketrans("çğıöşüÇĞİÖŞÜ", "cgiosuCGIOSU")


def slugify(text: str) -> str:
    clean = text.translate(TURKISH_MAP).lower().strip()
    clean = re.sub(r"[^a-z0-9]+", "-", clean).strip("-")
    return clean[:60] or f"lp-{uuid.uuid4().hex[:6]}"


async def run_generate(
    req: GenerateLandingPageRequest,
    api_base_url: str = "",
) -> dict[str, Any]:
    if not req.normalized_cta_links() and not req.whatsapp_number.strip() and not req.include_lead_form:
        raise ValueError("At least one purchase/signup link, WhatsApp number, or embedded lead form must be provided.")

    slug = slugify(req.slug) if req.slug.strip() else slugify(req.product_name)
    base_url = (api_base_url or settings.base_url).rstrip("/")

    brand_dna = await analyze_brand(req.reference_url, req.style_guide)
    if req.brand_primary_color.strip():
        brand_dna.primary_colors = [req.brand_primary_color.strip()] + [
            c for c in brand_dna.primary_colors if c != req.brand_primary_color.strip()
        ]
    if req.brand_accent_color.strip():
        brand_dna.accent_colors = [req.brand_accent_color.strip()] + [
            c for c in brand_dna.accent_colors if c != req.brand_accent_color.strip()
        ]

    plan, _ = await plan_landing_page(req, brand_dna)
    raw_html, used_model, html_seconds, html_usage = await generate_landing_html(req, brand_dna, plan)
    plan["_html_model"] = used_model
    plan["_html_seconds"] = html_seconds
    if html_usage:
        plan["_html_usage"] = {
            "tokens": html_usage.get("total_tokens"),
            "cost_usd": html_usage.get("cost"),
        }
        total_cost = round((plan.get("_plan_usage", {}).get("cost_usd") or 0) + (html_usage.get("cost") or 0), 6)
        plan["_total_cost_usd"] = total_cost

    final_html = sanitize_and_inject_tracking(
        raw_html=raw_html,
        slug=slug,
        req=req,
        api_base_url=base_url,
    )

    total_sec = round((plan.get("_plan_seconds") or 0) + html_seconds, 1)
    saved = store.save_page(
        slug=slug,
        req=req,
        brand_dna=brand_dna,
        plan_summary=plan,
        html=final_html,
        note=f"AI generation ({used_model} • {total_sec}s)",
    )
    return saved


async def run_revise(
    slug: str,
    instruction: str,
    api_base_url: str = "",
    llm_provider: str = "auto",
    llm_model: str = "",
) -> dict[str, Any]:
    existing = store.get_page(slug)
    if not existing:
        raise FileNotFoundError(f"Page not found: {slug}")

    base_url = (api_base_url or settings.base_url).rstrip("/")
    req: GenerateLandingPageRequest = existing["request"]
    revised_raw, used_model, rev_seconds = await revise_landing_html(
        current_html=existing["html"],
        instruction=instruction,
        req=req,
        req_provider=llm_provider,
        req_model=llm_model,
    )
    final_html = sanitize_and_inject_tracking(
        raw_html=revised_raw,
        slug=slug,
        req=req,
        api_base_url=base_url,
    )
    saved = store.save_page(
        slug=slug,
        req=req,
        brand_dna=existing["brand_dna"],
        plan_summary=existing["plan_summary"],
        html=final_html,
        note=f"Revised: {instruction[:70]} ({used_model} • {rev_seconds}s)",
    )
    return saved


async def list_available_models() -> dict[str, Any]:
    plusclouds_models: list[dict[str, Any]] = []
    if settings.plusclouds_api_key.startswith("sk-"):
        ssl_ctx = ssl.create_default_context()
        ssl_ctx.maximum_version = ssl.TLSVersion.TLSv1_2
        url = f"{settings.plusclouds_base_url.rstrip('/')}/models"
        headers = {"Authorization": f"Bearer {settings.plusclouds_api_key}"}
        async with httpx.AsyncClient(timeout=httpx.Timeout(connect=8.0, read=15.0, write=10.0, pool=10.0), verify=ssl_ctx) as client:
            for _ in range(4):
                try:
                    r = await client.get(url, headers=headers)
                    if r.status_code == 200:
                        for m in r.json().get("data", []):
                            plusclouds_models.append(
                                {
                                    "id": m.get("id"),
                                    "modalities": (m.get("capabilities") or {}).get("input_modalities", ["text"]),
                                    "pricing": m.get("pricing") or {},
                                }
                            )
                        break
                except Exception:
                    continue

    return {
        "default_provider": settings.default_llm_provider,
        "plusclouds_default": settings.plusclouds_model,
        "plusclouds_models": plusclouds_models,
        "gemini_default": settings.gemini_model,
        "gemini_configured": bool(settings.gemini_api_key),
    }


def export_html(page: dict[str, Any], portable: bool = False) -> str:
    return make_html_portable(page["html"]) if portable else page["html"]
