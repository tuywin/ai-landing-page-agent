from typing import Literal
from pydantic import BaseModel, Field


class ProductImageItem(BaseModel):
    url: str = Field(..., min_length=1, description="Image URL or /uploads/... path")
    caption: str = Field(default="", description="Optional caption describing the image")


class CtaLinkItem(BaseModel):
    label: str = Field(..., min_length=1, description="Button or plan label (e.g., Start Growth Plan)")
    url: str = Field(..., min_length=3, description="Purchase or signup destination URL")
    kind: Literal["buy", "signup", "demo", "other"] = Field(default="buy", description="Link intent type")
    price_note: str = Field(default="", description="Optional price or plan badge (e.g., $49/mo)")


class StyleAssetItem(BaseModel):
    url: str = Field(..., min_length=1, description="Uploaded /uploads/... file path")
    filename: str = Field(default="", description="Original filename")
    mime_type: str = Field(default="", description="MIME type (image/png, application/pdf, text/markdown, etc.)")
    kind: Literal["visual_ref", "style_guide_doc"] = Field(default="visual_ref")


class TrackingConfig(BaseModel):
    campaign_tag: str = Field(default="startup_tr_pilot", description="Primary campaign attribution tag")
    utm_source: str = Field(default="ai_marketing", description="Default UTM source")
    utm_medium: str = Field(default="landing_page", description="Default UTM medium")
    utm_campaign: str = Field(default="startup_tr", description="Default UTM campaign")
    assigned_rep: str = Field(default="", description="Assigned sales representative name or ID (ref)")
    webhook_url: str = Field(default="", description="External webhook URL for leads and clicks (Eaglet / n8n / ActivePieces)")
    tracking_links: list[str] = Field(default_factory=list, description="Additional tracking pixel / beacon URLs")
    gtm_id: str = Field(default="", description="Google Tag Manager container ID (e.g., GTM-XXXXXXX)")
    ga4_id: str = Field(default="", description="Google Analytics 4 measurement ID (e.g., G-XXXXXXXXXX)")
    meta_pixel_id: str = Field(default="", description="Meta (Facebook/Instagram) Pixel ID")
    noindex: bool = Field(default=True, description="Add robots noindex, nofollow meta tag to temporary campaign pages")


class GenerateLandingPageRequest(BaseModel):
    # 1. Product to sell
    product_name: str = Field(..., min_length=2, description="Product or service name")
    # 2. Product details and description
    product_description: str = Field(..., min_length=10, description="Product details, benefits, offer, or pilot terms")
    target_audience: str = Field(default="", description="Optional target audience")
    # 3. Optional product images (accepts plain URL strings or {url, caption} objects)
    product_images: list[ProductImageItem | str] = Field(default_factory=list, description="Product images")
    # 4. Purchase or signup links (supports single primary/secondary or dynamic multi-link list)
    primary_cta_url: str = Field(default="", description="Primary purchase or signup URL")
    primary_cta_text: str = Field(default="Get Started", description="Primary CTA button label")
    secondary_cta_url: str = Field(default="", description="Optional secondary URL")
    secondary_cta_text: str = Field(default="", description="Optional secondary button label")
    cta_links: list[CtaLinkItem] = Field(default_factory=list, description="Multiple purchase, signup, or plan links")
    whatsapp_number: str = Field(default="", description="Optional WhatsApp number for campaign-tagged chat (e.g., 905551234567)")
    include_lead_form: bool = Field(default=True, description="Embed a lead capture form in the page")
    # 5. Visual identity and optional style guide
    reference_url: str = Field(default="", description="Reference website URL for automatic brand DNA extraction")
    style_guide: str = Field(default="", description="Optional style guide notes (colors, fonts, tone)")
    style_assets: list[StyleAssetItem] = Field(default_factory=list, description="Uploaded visual reference screenshots or PDF/MD style guides")
    brand_primary_color: str = Field(default="", description="Optional fixed primary brand color (#hex)")
    brand_accent_color: str = Field(default="", description="Optional fixed accent brand color (#hex)")
    language: Literal["tr", "en"] = Field(default="tr", description="Generated landing page copy language")
    # 6. Tracking, slug, and model selection
    slug: str = Field(default="", description="Custom URL slug (auto-generated from product_name if omitted)")
    llm_provider: Literal["plusclouds", "gemini", "auto"] = Field(default="auto", description="LLM provider")
    llm_model: str = Field(default="", description="Explicit model ID (e.g., plusclouds/glm-5.3-flash, gemini-3.1-flash-lite)")
    tracking: TrackingConfig = Field(default_factory=TrackingConfig)

    def normalized_images(self) -> list[ProductImageItem]:
        items: list[ProductImageItem] = []
        for img in self.product_images:
            if isinstance(img, ProductImageItem):
                if img.url.strip():
                    items.append(img)
            elif isinstance(img, str) and img.strip():
                items.append(ProductImageItem(url=img.strip()))
        return items

    def normalized_cta_links(self) -> list[CtaLinkItem]:
        links: list[CtaLinkItem] = [l for l in self.cta_links if l.url.strip()]
        if not links and self.primary_cta_url.strip():
            links.append(CtaLinkItem(label=self.primary_cta_text or "Get Started", url=self.primary_cta_url.strip(), kind="buy"))
            if self.secondary_cta_url.strip():
                links.append(CtaLinkItem(label=self.secondary_cta_text or "Learn More", url=self.secondary_cta_url.strip(), kind="demo"))
        return links


class ReviseLandingPageRequest(BaseModel):
    instruction: str = Field(..., min_length=3, description="Natural-language revision instruction")
    llm_provider: Literal["plusclouds", "gemini", "auto"] = Field(default="auto")
    llm_model: str = Field(default="")


class BrandDNA(BaseModel):
    source_url: str = ""
    site_title: str = ""
    meta_description: str = ""
    language: str = "tr"
    logo_url: str = ""
    favicon_url: str = ""
    og_image: str = ""
    primary_colors: list[str] = Field(default_factory=list)
    accent_colors: list[str] = Field(default_factory=list)
    background_tone: str = "light"
    fonts: list[str] = Field(default_factory=list)
    google_fonts_links: list[str] = Field(default_factory=list)
    headings_sample: list[str] = Field(default_factory=list)
    style_summary: str = ""
    style_assets_used: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class TrackingEventRequest(BaseModel):
    slug: str
    event_type: str = Field(..., description="pageview | cta_click | whatsapp_click | form_submit")
    campaign_tag: str = ""
    utm_source: str = ""
    utm_medium: str = ""
    utm_campaign: str = ""
    ref: str = ""
    cta_label: str = ""
    target_url: str = ""
    lead_name: str = ""
    lead_email: str = ""
    lead_phone: str = ""
    lead_company: str = ""
    lead_note: str = ""


class PageVersionSummary(BaseModel):
    version: int
    created_at: str
    note: str = ""


class PageResponse(BaseModel):
    slug: str
    version: int
    product_name: str
    live_url: str
    preview_url: str
    portable_download_url: str
    campaign_tag: str
    assigned_rep: str
    brand_dna: BrandDNA
    plan_summary: dict
    html: str
    versions: list[PageVersionSummary] = Field(default_factory=list)
    created_at: str
    updated_at: str
