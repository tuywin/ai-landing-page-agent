from typing import Literal
from pydantic import BaseModel, Field


class ProductImageItem(BaseModel):
    url: str = Field(..., min_length=1, description="Görsel URL'i veya /uploads/... yolu")
    caption: str = Field(default="", description="Görselin neyi gösterdiği (opsiyonel)")


class CtaLinkItem(BaseModel):
    label: str = Field(..., min_length=1, description="Buton veya paket adı (örn. Pro Paket Satın Al)")
    url: str = Field(..., min_length=3, description="Satın alım veya üyelik linki")
    kind: Literal["buy", "signup", "demo", "other"] = Field(default="buy", description="Link tipi")
    price_note: str = Field(default="", description="Varsa fiyat veya kısa paket notu (örn. $49/ay)")


class StyleAssetItem(BaseModel):
    url: str = Field(..., min_length=1, description="/uploads/... dosya yolu")
    filename: str = Field(default="", description="Orijinal dosya adı")
    mime_type: str = Field(default="", description="MIME türü (image/png, application/pdf, text/markdown vb.)")
    kind: Literal["visual_ref", "style_guide_doc"] = Field(default="visual_ref")


class TrackingConfig(BaseModel):
    campaign_tag: str = Field(default="startup_tr_pilot", description="Ana kampanya etiketi")
    utm_source: str = Field(default="ai_marketing", description="UTM source")
    utm_medium: str = Field(default="landing_page", description="UTM medium")
    utm_campaign: str = Field(default="startup_tr", description="UTM campaign")
    assigned_rep: str = Field(default="", description="Eaglet / satış temsilcisi adı veya ID")
    webhook_url: str = Field(default="", description="Lead / form / tıklama verisinin gönderileceği harici webhook (Eaglet / n8n / ActivePieces)")
    tracking_links: list[str] = Field(default_factory=list, description="Harici takip / pixel / beacon linkleri")
    gtm_id: str = Field(default="", description="Google Tag Manager ID (örn. GTM-XXXXXXX)")
    ga4_id: str = Field(default="", description="Google Analytics 4 ID (örn. G-XXXXXXXXXX)")
    meta_pixel_id: str = Field(default="", description="Meta (Facebook/Instagram) Pixel ID")
    noindex: bool = Field(default=True, description="Kampanya sayfasına noindex ekle")


class GenerateLandingPageRequest(BaseModel):
    # 1. Satılacak ürün
    product_name: str = Field(..., min_length=2, description="Satılacak ürün / hizmet adı")
    # 2. Ürün detayı, açıklaması
    product_description: str = Field(..., min_length=10, description="Ürün detayı, faydaları, teklif/fiyat/pilot açıklaması")
    target_audience: str = Field(default="", description="Hedef kitle (opsiyonel)")
    # 3. Varsa ürün resimleri (hem düz string listesi hem {url, caption} destekler)
    product_images: list[ProductImageItem | str] = Field(default_factory=list, description="Ürün görselleri")
    # 4. Satın alım linki veya üyelik linkleri (hem tekil ana/ikincil hem çoklu liste destekler)
    primary_cta_url: str = Field(default="", description="Ana satın alım veya üyelik linki")
    primary_cta_text: str = Field(default="Hemen Başla", description="Ana buton metni")
    secondary_cta_url: str = Field(default="", description="İkincil link (opsiyonel)")
    secondary_cta_text: str = Field(default="", description="İkincil buton metni")
    cta_links: list[CtaLinkItem] = Field(default_factory=list, description="Çoklu satın alım / üyelik / paket linkleri")
    whatsapp_number: str = Field(default="", description="Varsa kampanya kodlu WhatsApp numarası (örn. 905551234567)")
    include_lead_form: bool = Field(default=True, description="Sayfa içine gömülü hızlı iletişim/pilot formu ekle")
    # 5. Görsel tat ve dokunun nereden besleneceği, varsa style guide
    reference_url: str = Field(default="", description="Görsel dilin besleneceği referans web sitesi URL'i")
    style_guide: str = Field(default="", description="Varsa renk, font, ton veya tasarım kılavuzu notları")
    style_assets: list[StyleAssetItem] = Field(default_factory=list, description="Yüklenen ekran görüntüsü referansları veya PDF/MD style guide dosyaları")
    brand_primary_color: str = Field(default="", description="Opsiyonel sabit ana marka rengi (#hex)")
    brand_accent_color: str = Field(default="", description="Opsiyonel sabit vurgu rengi (#hex)")
    language: Literal["tr", "en"] = Field(default="tr", description="Sayfa dili")
    # 6. Takip linkleri & slug & model seçimi
    slug: str = Field(default="", description="Özel URL slug (boşsa ürün adından otomatik üretilir)")
    llm_provider: Literal["plusclouds", "gemini", "auto"] = Field(default="auto", description="LLM sağlayıcısı")
    llm_model: str = Field(default="", description="Özel model adı (örn. plusclouds/glm5.3, plusclouds/glm5.3-flash, gemini-3.1-flash-lite)")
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
            links.append(CtaLinkItem(label=self.primary_cta_text or "Hemen Başla", url=self.primary_cta_url.strip(), kind="buy"))
            if self.secondary_cta_url.strip():
                links.append(CtaLinkItem(label=self.secondary_cta_text or "Detayları Gör", url=self.secondary_cta_url.strip(), kind="demo"))
        return links


class ReviseLandingPageRequest(BaseModel):
    instruction: str = Field(..., min_length=3, description="Sayfada yapılacak değişiklik talimatı")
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
