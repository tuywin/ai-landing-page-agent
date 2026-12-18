"""
Adapter mapping PlusClouds' object-based public.marketplace_products record
(plus optional hydrated relations like plans and media) into the core
product-agnostic GenerateLandingPageRequest schema.
"""

from __future__ import annotations

import re
from typing import Any

from app.schemas import (
    CtaLinkItem,
    GenerateLandingPageRequest,
    MarketplaceGenerateRequest,
    MarketplaceMediaItem,
    MarketplacePlanItem,
    MarketplaceProduct,
    ProductImageItem,
    TrackingConfig,
)

SOURCE_URL_RE = re.compile(r"(?:source|website|url)\s*:\s*(https?://[^\s,;)>\]]+)", re.IGNORECASE)
DEFAULT_CONSOLE_BASE = "https://cloud.plusclouds.com/marketplace/products"


def _clean_text(val: str | None) -> str:
    return (val or "").strip()


def _label_of(val: Any) -> str:
    if isinstance(val, str):
        return val.strip()
    if isinstance(val, dict):
        for key in ("name", "title", "label"):
            if isinstance(val.get(key), str) and val[key].strip():
                return val[key].strip()
    return ""


def _product_id_str(product: MarketplaceProduct) -> str:
    if _clean_text(product.uuid):
        return _clean_text(product.uuid)
    if product.id is not None and str(product.id).strip():
        return str(product.id).strip()
    return ""


def _format_price(price: float | int | str | None, currency: str) -> str:
    if price is None or price == "":
        return ""
    cur = (currency or "USD").strip().upper()
    if isinstance(price, (int, float)):
        num = f"{int(price):,}" if float(price).is_integer() else f"{float(price):,.2f}"
    else:
        raw = str(price).strip()
        try:
            fval = float(raw.replace(",", ""))
            num = f"{int(fval):,}" if fval.is_integer() else f"{fval:,.2f}"
        except ValueError:
            num = raw
    return f"{num} {cur}" if cur else num


def _format_price_note(plan: MarketplacePlanItem, product: MarketplaceProduct) -> str:
    if _clean_text(plan.price_note):
        return _clean_text(plan.price_note)

    price_str = _format_price(plan.price, plan.currency)
    if not price_str:
        return ""

    product_type = (product.product_type or "onetime").strip().lower()
    # In public.marketplace_products, subscription_type is NOT NULL DEFAULT 'hourly'.
    # Ignore the default 'hourly' value when product_type is 'onetime'.
    if plan.billing_period and plan.billing_period.strip():
        period = plan.billing_period.strip().lower()
    elif product_type == "onetime":
        period = "one-time"
    else:
        period = (product.subscription_type or "").strip().lower()

    if period in ("onetime", "one-time", "one_time"):
        return f"{price_str} (one-time)"
    if period:
        return f"{price_str} / {period}"
    return price_str


def _extract_reference_url(payload: MarketplaceGenerateRequest) -> str:
    if _clean_text(payload.reference_url):
        return _clean_text(payload.reference_url)

    meta = payload.product.metadata or {}
    for key in ("reference_url", "source_url", "website", "homepage_url", "url"):
        val = meta.get(key)
        if isinstance(val, str) and val.strip().startswith(("http://", "https://")):
            return val.strip().rstrip(".")

    for blob in (payload.product.content, payload.product.description):
        if not blob:
            continue
        match = SOURCE_URL_RE.search(blob)
        if match:
            return match.group(1).rstrip(".")

    return ""


def _collect_images(payload: MarketplaceGenerateRequest) -> list[ProductImageItem]:
    p = payload.product
    meta = p.metadata or {}
    raw_entries: list[Any] = []

    for thumb in (
        payload.thumbnail_url,
        p.cover_image_url,
        p.thumbnail_url,
        meta.get("cover_image_url"),
        meta.get("thumbnail_url"),
        meta.get("image_url"),
    ):
        if isinstance(thumb, str) and thumb.strip():
            raw_entries.append(MarketplaceMediaItem(url=thumb.strip(), caption=p.name, is_primary=True))

    for group in (payload.media, p.media or [], p.images or [], meta.get("images") or [], meta.get("media") or []):
        if isinstance(group, list):
            raw_entries.extend(group)

    seen: set[str] = set()
    items: list[ProductImageItem] = []
    for entry in raw_entries:
        if isinstance(entry, MarketplaceMediaItem):
            url = entry.url.strip()
            caption = _clean_text(entry.caption) or _clean_text(entry.alt)
        elif isinstance(entry, dict) and entry.get("url"):
            url = str(entry["url"]).strip()
            caption = _clean_text(entry.get("caption")) or _clean_text(entry.get("alt"))
        elif isinstance(entry, str) and entry.strip():
            url = entry.strip()
            caption = ""
        else:
            continue

        if not url or url in seen:
            continue
        seen.add(url)
        items.append(ProductImageItem(url=url, caption=caption))

    return items


def _starting_price_note(product: MarketplaceProduct, is_tr: bool) -> str:
    price_str = _format_price(product.starting_from, product.currency_code or "USD")
    if not price_str:
        return ""
    product_type = (product.product_type or "onetime").strip().lower()
    if product_type == "onetime":
        suffix = "tek seferlik" if is_tr else "one-time"
        prefix = "Başlangıç" if is_tr else "Starting from"
        return f"{prefix} {price_str} ({suffix})"
    period = (product.subscription_type or "").strip().lower()
    prefix = "Başlangıç" if is_tr else "Starting from"
    return f"{prefix} {price_str} / {period}" if period else f"{prefix} {price_str}"


def _collect_cta_links(payload: MarketplaceGenerateRequest) -> list[CtaLinkItem]:
    p = payload.product
    pid = _product_id_str(p)
    fallback_url = (
        _clean_text(payload.checkout_url)
        or _clean_text(payload.public_url)
        or (f"{DEFAULT_CONSOLE_BASE}/{pid}" if pid else "")
    )
    is_tr = payload.language == "tr"
    plans = payload.plans or p.plans or []
    active_plans = [pl for pl in plans if pl.is_public and pl.is_active]

    links: list[CtaLinkItem] = []
    for idx, pl in enumerate(active_plans):
        target_url = _clean_text(pl.checkout_url) or fallback_url
        if not target_url:
            continue
        label = _clean_text(pl.name) or (
            "Satın Al / Sipariş Ver" if is_tr else f"Order {p.name}" if idx == 0 else f"Plan {idx + 1}"
        )
        kind = "signup" if p.is_service else "buy"
        links.append(
            CtaLinkItem(
                label=label,
                url=target_url,
                kind=kind,
                price_note=_format_price_note(pl, p),
            )
        )

    if not links and fallback_url:
        links.append(
            CtaLinkItem(
                label="PlusClouds Marketplace'te İncele" if is_tr else "Order on PlusClouds Marketplace",
                url=fallback_url,
                kind="signup" if p.is_service else "buy",
                price_note=_starting_price_note(p, is_tr),
            )
        )

    meeting_url = _clean_text(p.partner_meeting_link)
    if meeting_url:
        links.append(
            CtaLinkItem(
                label="Partner Görüşmesi Planla" if is_tr else "Book a Partner Meeting",
                url=meeting_url,
                kind="demo",
            )
        )

    contact_url = _clean_text(payload.contact_url)
    if contact_url:
        links.append(
            CtaLinkItem(
                label="Teklif / Bilgi İste" if is_tr else "Request Quote / Spec Sheet",
                url=contact_url,
                kind="demo",
            )
        )

    return links


def _build_description(payload: MarketplaceGenerateRequest) -> str:
    p = payload.product
    sections: list[str] = []

    market_name = _clean_text(payload.market_name) or _clean_text(p.market_name) or _label_of(p.marketplace)
    category_name = _clean_text(payload.category_name) or _clean_text(p.category_name) or _label_of(p.category)
    provider_name = _clean_text(payload.provider_name) or _clean_text(p.provider_name)
    maintainer_name = _label_of(p.maintainer)

    meta_bits: list[str] = []
    if market_name:
        meta_bits.append(f"Market: {market_name}")
    if maintainer_name:
        meta_bits.append(f"Maintainer: {maintainer_name}")
    if provider_name:
        meta_bits.append(f"Provider: {provider_name}")
    if category_name:
        meta_bits.append(f"Category: {category_name}")
    if _clean_text(p.version):
        meta_bits.append(f"Version: {p.version.strip()}")
    if p.product_type:
        ptype = p.product_type.strip().lower()
        meta_bits.append("Purchase Type: One-time" if ptype == "onetime" else f"Purchase Type: {ptype}")
    if p.starting_from is not None and str(p.starting_from).strip():
        meta_bits.append(_starting_price_note(p, is_tr=False))
    if p.has_free_trial:
        meta_bits.append("Free Trial Available")
    if p.tags:
        clean_tags = [t.strip() for t in p.tags if t and t.strip()]
        if clean_tags:
            meta_bits.append(f"Tags: {', '.join(clean_tags)}")
    if meta_bits:
        sections.append(" | ".join(meta_bits))

    if _clean_text(p.sales_pitch_short):
        sections.append(f"Short Pitch: {_clean_text(p.sales_pitch_short)}")
    if _clean_text(p.sales_pitch):
        sections.append(f"Pitch: {_clean_text(p.sales_pitch)}")
    if _clean_text(p.description):
        sections.append(_clean_text(p.description))

    if p.highlights:
        bullets = [f"- {h.strip()}" for h in p.highlights if h and h.strip()]
        if bullets:
            sections.append("Highlights:\n" + "\n".join(bullets))

    if _clean_text(p.content):
        sections.append(f"Details:\n{_clean_text(p.content)}")

    plans = payload.plans or p.plans or []
    plan_lines: list[str] = []
    for pl in plans:
        if not (pl.is_public and pl.is_active):
            continue
        sku = f" (SKU: {pl.sku.strip()})" if _clean_text(pl.sku) else ""
        note = _format_price_note(pl, p)
        desc = f" — {_clean_text(pl.description)}" if _clean_text(pl.description) else ""
        plan_lines.append(f"- {_clean_text(pl.name) or p.name}{sku}: {note or 'Contact for pricing'}{desc}")
    if plan_lines:
        sections.append("Plans & Pricing:\n" + "\n".join(plan_lines))

    policy_fields = [
        ("After-Sales", p.after_sales_introduction),
        ("Support", p.support_content),
        ("Refund Policy", p.refund_policy),
        ("EULA / Licensing", p.eula),
    ]
    policy_lines = [f"- {label}: {_clean_text(val)}" for label, val in policy_fields if _clean_text(val)]
    if policy_lines:
        sections.append("Policies & Support:\n" + "\n".join(policy_lines))

    if _clean_text(p.about_maintainer):
        label = f"About {maintainer_name}" if maintainer_name else "About Maintainer"
        sections.append(f"{label}:\n{_clean_text(p.about_maintainer)}")

    if p.is_in_maintenance:
        sections.append("Note: This product is currently flagged as in maintenance.")

    combined = "\n\n".join(sections).strip()
    if len(combined) < 10:
        combined = f"{p.name} — available on PlusClouds Marketplace."
    return combined


def map_marketplace_to_request(payload: MarketplaceGenerateRequest) -> GenerateLandingPageRequest:
    """Converts a PlusClouds Marketplace product payload into GenerateLandingPageRequest."""
    p = payload.product
    slug = _clean_text(p.slug)
    short_id = re.sub(r"[^a-zA-Z0-9]+", "_", (slug or _product_id_str(p) or p.name).lower()).strip("_")[:48]
    default_tag = f"mp_{short_id or 'product'}"

    if payload.tracking is not None:
        tracking = payload.tracking.model_copy(deep=True)
        if not tracking.campaign_tag or tracking.campaign_tag == "startup_tr_pilot":
            tracking.campaign_tag = default_tag
        if not tracking.utm_campaign or tracking.utm_campaign == "startup_tr":
            tracking.utm_campaign = short_id or "marketplace"
    else:
        tracking = TrackingConfig(
            campaign_tag=default_tag,
            utm_source="plusclouds_marketplace",
            utm_medium="ai_landing_page",
            utm_campaign=short_id or "marketplace",
            noindex=True,
        )

    default_style = (
        "Enterprise PlusClouds Marketplace dark-mode aesthetic: deep navy-charcoal canvas (#080D1A / #0F172A), "
        "elevated slate cards (#111827 with subtle #1E293B borders), crisp white typography, "
        "PlusClouds cyan (#00B8F1) primary accents and high-contrast CTA buttons, cobalt blue (#2563EB) secondary highlights."
    )
    style_guide = _clean_text(payload.style_guide) or default_style

    return GenerateLandingPageRequest(
        product_name=p.name.strip(),
        product_description=_build_description(payload),
        target_audience=_clean_text(payload.target_audience),
        product_images=_collect_images(payload),
        cta_links=_collect_cta_links(payload),
        whatsapp_number=_clean_text(payload.whatsapp_number),
        include_lead_form=payload.include_lead_form,
        reference_url=_extract_reference_url(payload),
        style_guide=style_guide,
        brand_primary_color=_clean_text(payload.brand_primary_color) or "#00B8F1",
        brand_accent_color=_clean_text(payload.brand_accent_color) or "#2563EB",
        language=payload.language,
        slug=slug,
        llm_provider=payload.llm_provider,
        llm_model=_clean_text(payload.llm_model),
        tracking=tracking,
    )
