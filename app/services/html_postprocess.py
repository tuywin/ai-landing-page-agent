import base64
import json
import mimetypes
import re
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

from bs4 import BeautifulSoup

from app.config import settings
from app.schemas import GenerateLandingPageRequest

EVENT_ATTR_RE = re.compile(r"^on[a-z]+$", re.IGNORECASE)
GTM_ID_RE = re.compile(r"^GTM-[A-Z0-9]{4,16}$")
GA4_ID_RE = re.compile(r"^G-[A-Z0-9]{4,16}$")
META_PIXEL_RE = re.compile(r"^\d{5,20}$")
ALLOWED_SCRIPT_SRC_PREFIXES = (
    "https://cdn.tailwindcss.com",
    "https://unpkg.com/lucide",
)


def decorate_url_with_tracking(url: str, req: GenerateLandingPageRequest) -> str:
    if not url or not url.strip():
        return ""
    raw = url.strip()
    if raw.startswith(("mailto:", "tel:", "#")):
        return raw
    if not raw.startswith(("http://", "https://")):
        raw = "https://" + raw

    parsed = urlparse(raw)
    existing = dict(parse_qsl(parsed.query, keep_blank_values=True))
    t = req.tracking
    additions = {
        "utm_source": t.utm_source,
        "utm_medium": t.utm_medium,
        "utm_campaign": t.utm_campaign,
        "tag": t.campaign_tag,
    }
    if t.assigned_rep:
        additions["ref"] = t.assigned_rep

    for k, v in additions.items():
        if v and k not in existing:
            existing[k] = v

    new_query = urlencode(existing)
    return urlunparse(
        (parsed.scheme, parsed.netloc, parsed.path, parsed.params, new_query, parsed.fragment)
    )


def build_whatsapp_url(req: GenerateLandingPageRequest) -> str:
    digits = re.sub(r"\D+", "", req.whatsapp_number or "")
    if not digits:
        return ""
    tag = req.tracking.campaign_tag or "CAMPAIGN"
    if req.language == "en":
        msg = f"Hi! I'd like info about {req.product_name} [{tag}]"
    else:
        msg = f"Merhaba, {req.product_name} hakkında bilgi almak istiyorum [{tag}]"
    return f"https://wa.me/{digits}?{urlencode({'text': msg})}"


def _inject_ad_pixels(soup: BeautifulSoup, req: GenerateLandingPageRequest) -> None:
    head = soup.head
    body = soup.body
    t = req.tracking

    # Google Tag Manager (strict regex validated)
    gtm_id = (t.gtm_id or "").strip().upper()
    if gtm_id and GTM_ID_RE.match(gtm_id):
        s_gtm = soup.new_tag("script", attrs={"data-pc-pixel": "gtm"})
        s_gtm.string = (
            "(function(w,d,s,l,i){w[l]=w[l]||[];w[l].push({'gtm.start':"
            "new Date().getTime(),event:'gtm.js'});var f=d.getElementsByTagName(s)[0],"
            "j=d.createElement(s),dl=l!='dataLayer'?'&l='+l:'';j.async=true;j.src="
            f"'https://www.googletagmanager.com/gtm.js?id='+i+dl;f.parentNode.insertBefore(j,f);"
            f"}})(window,document,'script','dataLayer','{gtm_id}');"
        )
        head.append(s_gtm)

        ns = soup.new_tag("noscript", attrs={"data-pc-pixel": "gtm-ns"})
        iframe = soup.new_tag(
            "iframe",
            src=f"https://www.googletagmanager.com/ns.html?id={gtm_id}",
            height="0",
            width="0",
            style="display:none;visibility:hidden",
        )
        ns.append(iframe)
        body.insert(0, ns)

    # Google Analytics 4 (strict regex validated)
    ga4_id = (t.ga4_id or "").strip().upper()
    if ga4_id and GA4_ID_RE.match(ga4_id):
        s_ga_ext = soup.new_tag(
            "script",
            attrs={"async": "", "src": f"https://www.googletagmanager.com/gtag/js?id={ga4_id}", "data-pc-pixel": "ga4"},
        )
        head.append(s_ga_ext)
        s_ga = soup.new_tag("script", attrs={"data-pc-pixel": "ga4-init"})
        s_ga.string = (
            "window.dataLayer=window.dataLayer||[];function gtag(){dataLayer.push(arguments);}"
            f"gtag('js',new Date());gtag('config','{ga4_id}');"
        )
        head.append(s_ga)

    # Meta Pixel (strict numeric validation)
    pixel_id = (t.meta_pixel_id or "").strip()
    if pixel_id and META_PIXEL_RE.match(pixel_id):
        s_fb = soup.new_tag("script", attrs={"data-pc-pixel": "meta"})
        s_fb.string = (
            "!function(f,b,e,v,n,t,s){if(f.fbq)return;n=f.fbq=function(){n.callMethod?"
            "n.callMethod.apply(n,arguments):n.queue.push(arguments)};if(!f._fbq)f._fbq=n;"
            "n.push=n;n.loaded=!0;n.version='2.0';n.queue=[];t=b.createElement(e);t.async=!0;"
            "t.src=v;s=b.getElementsByTagName(e)[0];s.parentNode.insertBefore(t,s)}(window,"
            "document,'script','https://connect.facebook.net/en_US/fbevents.js');"
            f"fbq('init','{pixel_id}');fbq('track','PageView');"
        )
        head.append(s_fb)


def sanitize_and_inject_tracking(
    raw_html: str,
    slug: str,
    req: GenerateLandingPageRequest,
    api_base_url: str = "",
) -> str:
    cleaned = raw_html.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```[a-zA-Z0-9_-]*\s*", "", cleaned)
        cleaned = re.sub(r"\s*```$", "", cleaned).strip()

    soup = BeautifulSoup(cleaned, "lxml")

    if not soup.find("html"):
        soup = BeautifulSoup(
            f"<!DOCTYPE html><html lang='{req.language}'><head></head><body>{cleaned}</body></html>", "lxml"
        )
    if not soup.find("head"):
        soup.html.insert(0, soup.new_tag("head"))
    if not soup.find("body"):
        soup.html.append(soup.new_tag("body"))

    # 1. XSS sanitization: remove unauthorized <script> tags, old pixel noscripts, and inline on* attributes
    for script in list(soup.find_all("script")):
        src = (script.get("src") or "").strip()
        if src and any(src.startswith(prefix) for prefix in ALLOWED_SCRIPT_SRC_PREFIXES):
            continue
        script.decompose()

    for ns in list(soup.find_all("noscript", attrs={"data-pc-pixel": True})):
        ns.decompose()

    for tag in soup.find_all(True):
        for attr in list(tag.attrs.keys()):
            if EVENT_ATTR_RE.match(attr):
                del tag.attrs[attr]
            elif attr in ("href", "src", "action"):
                val = str(tag.attrs.get(attr, "")).strip().lower()
                if val.startswith("javascript:"):
                    tag.attrs[attr] = "#"

    # 2. Ensure charset, viewport, and optional noindex
    head = soup.head
    if not head.find("meta", attrs={"charset": True}):
        head.insert(0, soup.new_tag("meta", charset="UTF-8"))
    if not head.find("meta", attrs={"name": "viewport"}):
        head.append(soup.new_tag("meta", attrs={"name": "viewport", "content": "width=device-width, initial-scale=1.0"}))

    for rm in head.find_all("meta", attrs={"name": re.compile("^robots$", re.I)}):
        rm.decompose()
    if req.tracking.noindex:
        head.append(soup.new_tag("meta", attrs={"name": "robots", "content": "noindex, nofollow"}))

    # 2b. Defensive brand color CSS fallback (in case LLM uses bg-primary/bg-brand without tailwind.config)
    for old_st in head.find_all("style", attrs={"data-pc-brand-fallback": True}):
        old_st.decompose()
    brand_primary = (req.brand_primary_color or "").strip() or "#1e293b"
    brand_accent = (req.brand_accent_color or "").strip() or "#2563eb"
    fallback_css = soup.new_tag("style", attrs={"data-pc-brand-fallback": "true"})
    fallback_css.string = (
        f":root{{--pc-primary:{brand_primary};--pc-accent:{brand_accent};}}"
        f".bg-primary,.bg-brand{{background-color:{brand_primary} !important;}}"
        f".text-primary,.text-brand{{color:{brand_primary} !important;}}"
        f".border-primary,.border-brand{{border-color:{brand_primary} !important;}}"
        f".bg-accent,.bg-secondary{{background-color:{brand_accent} !important;}}"
        f".text-accent,.text-secondary{{color:{brand_accent} !important;}}"
    )
    head.append(fallback_css)

    # 3. Decorate ALL CTA links (single or multi-plan) + WhatsApp with UTM/tag/ref
    cta_links = req.normalized_cta_links()
    decorated_map: list[tuple[str, str, str]] = []
    for idx, link in enumerate(cta_links):
        raw_u = link.url.strip()
        dec_u = decorate_url_with_tracking(raw_u, req)
        role = "primary" if idx == 0 else f"plan_{idx+1}"
        decorated_map.append((raw_u, dec_u, role))

    primary_dec = decorated_map[0][1] if decorated_map else ""
    wa_url = build_whatsapp_url(req)

    for a in soup.find_all("a", href=True):
        href = str(a["href"]).strip()
        cta_type = (a.get("data-cta") or "").lower()

        if cta_type == "whatsapp" or ("wa.me" in href and wa_url):
            if wa_url:
                a["href"] = wa_url
            a["data-cta"] = "whatsapp"
            a["target"] = "_blank"
            a["rel"] = "noopener noreferrer"
            continue

        matched = False
        for raw_u, dec_u, role in decorated_map:
            if raw_u and (raw_u in href or (href.startswith(("http://", "https://")) and urlparse(href).path == urlparse(dec_u).path and urlparse(href).netloc == urlparse(dec_u).netloc)):
                a["href"] = dec_u
                if not cta_type:
                    a["data-cta"] = role
                a["target"] = "_blank"
                a["rel"] = "noopener noreferrer"
                matched = True
                break

        if not matched and cta_type in ("primary", "secondary", "plan") and primary_dec:
            if href in ("#", "") or not href.startswith(("http://", "https://")):
                a["href"] = primary_dec
            else:
                a["href"] = decorate_url_with_tracking(href, req)
            a["target"] = "_blank"
            a["rel"] = "noopener noreferrer"

    # 4. Guarantee all provided product images appear on the page (fallback gallery if LLM omitted any)
    provided_imgs = req.normalized_images()
    existing_srcs = {str(img.get("src") or "").strip() for img in soup.find_all("img")}
    missing_imgs = [
        item for item in provided_imgs
        if item.url.strip() and not any(item.url.strip() in s or s in item.url.strip() for s in existing_srcs if s)
    ]
    if missing_imgs:
        sec_title = "Product Preview" if req.language == "en" else "Ürün Görselleri"
        cards_html = []
        for item in missing_imgs:
            cap_html = (
                f'<figcaption class="px-4 py-3 text-sm text-slate-600 font-medium border-t border-slate-100">{item.caption}</figcaption>'
                if item.caption
                else ""
            )
            cards_html.append(
                f'<figure class="bg-white rounded-2xl border border-slate-200 shadow-sm overflow-hidden">'
                f'<img src="{item.url}" alt="{item.caption or req.product_name}" class="w-full h-64 object-cover" />'
                f"{cap_html}</figure>"
            )
        cols = "md:grid-cols-1 max-w-3xl" if len(missing_imgs) == 1 else "md:grid-cols-2 max-w-5xl"
        gallery_markup = (
            f'<section data-pc-gallery="true" class="py-14 px-6 bg-slate-50 border-y border-slate-200/70">'
            f'<div class="mx-auto {cols}">'
            f'<h2 class="text-2xl font-bold text-slate-900 text-center mb-8">{sec_title}</h2>'
            f'<div class="grid grid-cols-1 {cols} gap-6 mx-auto">{"".join(cards_html)}</div>'
            f"</div></section>"
        )
        gallery_node = BeautifulSoup(gallery_markup, "lxml").find("section")
        anchor = soup.find("form", attrs={"data-lp-form": "true"})
        if anchor and anchor.find_parent("section"):
            anchor.find_parent("section").insert_before(gallery_node)
        elif soup.find("footer"):
            soup.find("footer").insert_before(gallery_node)
        else:
            soup.body.append(gallery_node)

    # 5. Safely inject validated GTM / GA4 / Meta Pixel snippets
    _inject_ad_pixels(soup, req)

    # 5. Inject standardized tracking + form handler script
    track_config = {
        "slug": slug,
        "apiBase": api_base_url.rstrip("/"),
        "campaignTag": req.tracking.campaign_tag,
        "utmSource": req.tracking.utm_source,
        "utmMedium": req.tracking.utm_medium,
        "utmCampaign": req.tracking.utm_campaign,
        "ref": req.tracking.assigned_rep,
        "trackingLinks": [u.strip() for u in req.tracking.tracking_links if u and u.strip()],
        "lang": req.language,
    }
    config_json = json.dumps(track_config, ensure_ascii=False)

    tracking_js = f"""
(function() {{
  var CFG = {config_json};
  var qs = new URLSearchParams(window.location.search);
  var storeKey = "pc_lp_attr_" + CFG.slug;
  var saved = {{}};
  try {{ saved = JSON.parse(localStorage.getItem(storeKey) || "{{}}"); }} catch(e) {{}}

  var attr = {{
    campaign_tag: qs.get("tag") || saved.campaign_tag || CFG.campaignTag || "",
    utm_source: qs.get("utm_source") || saved.utm_source || CFG.utmSource || "",
    utm_medium: qs.get("utm_medium") || saved.utm_medium || CFG.utmMedium || "",
    utm_campaign: qs.get("utm_campaign") || saved.utm_campaign || CFG.utmCampaign || "",
    ref: qs.get("ref") || saved.ref || CFG.ref || ""
  }};
  try {{ localStorage.setItem(storeKey, JSON.stringify(attr)); }} catch(e) {{}}

  function fireAdEvents(evType, label) {{
    try {{
      if (typeof window.gtag === "function") {{
        window.gtag("event", evType === "form_submit" ? "generate_lead" : "cta_click", {{
          campaign_tag: attr.campaign_tag,
          event_label: label || ""
        }});
      }}
      if (typeof window.fbq === "function") {{
        window.fbq("track", evType === "form_submit" ? "Lead" : "InitiateCheckout", {{
          content_name: label || CFG.slug
        }});
      }}
    }} catch(e) {{}}
  }}

  function sendEvent(payload) {{
    var endpoint = (CFG.apiBase || "") + "/api/track";
    var body = JSON.stringify(Object.assign({{ slug: CFG.slug }}, attr, payload));
    try {{
      if (navigator.sendBeacon && payload.event_type !== "form_submit") {{
        var blob = new Blob([body], {{ type: "application/json" }});
        navigator.sendBeacon(endpoint, blob);
        return Promise.resolve();
      }}
    }} catch(e) {{}}
    return fetch(endpoint, {{
      method: "POST",
      headers: {{ "Content-Type": "application/json" }},
      body: body,
      keepalive: true
    }}).catch(function() {{}});
  }}

  sendEvent({{ event_type: "pageview", target_url: window.location.href }});

  (CFG.trackingLinks || []).forEach(function(url) {{
    try {{
      var img = new Image();
      var sep = url.indexOf("?") === -1 ? "?" : "&";
      img.src = url + sep + "slug=" + encodeURIComponent(CFG.slug) + "&tag=" + encodeURIComponent(attr.campaign_tag);
    }} catch(e) {{}}
  }});

  document.querySelectorAll("a[data-cta]").forEach(function(el) {{
    el.addEventListener("click", function() {{
      var kind = el.getAttribute("data-cta") === "whatsapp" ? "whatsapp_click" : "cta_click";
      var label = (el.innerText || "").trim().slice(0, 80);
      fireAdEvents(kind, label);
      sendEvent({{
        event_type: kind,
        cta_label: label,
        target_url: el.getAttribute("href") || ""
      }});
    }});
  }});

  document.querySelectorAll("form[data-lp-form='true']").forEach(function(form) {{
    form.addEventListener("submit", function(ev) {{
      ev.preventDefault();
      var fd = new FormData(form);
      var btn = form.querySelector("button[type='submit'], input[type='submit']");
      var origText = btn ? btn.innerText : "";
      if (btn) {{ btn.disabled = true; btn.innerText = CFG.lang === "en" ? "Sending..." : "Gönderiliyor..."; }}

      fireAdEvents("form_submit", origText || "Form");
      sendEvent({{
        event_type: "form_submit",
        cta_label: origText || "Form",
        target_url: window.location.href,
        lead_name: (fd.get("name") || "").toString().trim(),
        lead_email: (fd.get("email") || "").toString().trim(),
        lead_phone: (fd.get("phone") || "").toString().trim(),
        lead_company: (fd.get("company") || "").toString().trim(),
        lead_note: (fd.get("note") || "").toString().trim()
      }}).then(function() {{
        var msg = document.createElement("div");
        msg.style.cssText = "margin-top:12px;padding:12px 14px;border-radius:10px;background:#ecfdf5;border:1px solid #86efac;color:#14532d;font-size:14px;font-weight:600;";
        msg.innerText = CFG.lang === "en"
          ? "Thanks! Your request has been received and routed to our team."
          : "Teşekkürler! Talebiniz alındı ve ilgili temsilcimize yönlendirildi.";
        var prev = form.querySelector(".pc-form-success");
        if (prev) prev.remove();
        msg.className = "pc-form-success";
        form.appendChild(msg);
        form.reset();
      }}).finally(function() {{
        if (btn) {{ btn.disabled = false; btn.innerText = origText; }}
      }});
    }});
  }});
}})();
"""
    script_tag = soup.new_tag("script", attrs={"data-pc-tracking": "true"})
    script_tag.string = tracking_js
    soup.body.append(script_tag)

    return "<!DOCTYPE html>\n" + str(soup.html)


def make_html_portable(html: str) -> str:
    """Embeds any locally uploaded /uploads/... images as inline base64 data URIs so downloaded HTML works anywhere."""
    soup = BeautifulSoup(html, "lxml")
    uploads_dir = settings.uploads_dir.resolve()

    for img in soup.find_all("img", src=True):
        src = str(img["src"]).strip()
        filename = ""
        if "/uploads/" in src:
            filename = src.split("/uploads/", 1)[1].split("?", 1)[0].strip("/")
        if not filename or "/" in filename or ".." in filename:
            continue

        file_path = (uploads_dir / filename).resolve()
        if not file_path.exists() or not str(file_path).startswith(str(uploads_dir)):
            continue
        if file_path.stat().st_size > 4 * 1024 * 1024:
            continue

        mime, _ = mimetypes.guess_type(str(file_path))
        mime = mime or "image/png"
        b64 = base64.b64encode(file_path.read_bytes()).decode("ascii")
        img["src"] = f"data:{mime};base64,{b64}"

    return "<!DOCTYPE html>\n" + str(soup.html)
