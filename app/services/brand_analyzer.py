import re
from collections import Counter
from urllib.parse import parse_qs, unquote, urljoin, urlparse

import httpx
from bs4 import BeautifulSoup

from app.schemas import BrandDNA

HEX_COLOR_RE = re.compile(r"#(?:[0-9a-fA-F]{6}|[0-9a-fA-F]{3})\b")
RGB_COLOR_RE = re.compile(r"rgba?\(\s*(\d{1,3})\s*,\s*(\d{1,3})\s*,\s*(\d{1,3})")
FONT_FAMILY_RE = re.compile(r"font-family\s*:\s*([^;}{]+)", re.IGNORECASE)
CSS_VAR_COLOR_RE = re.compile(
    r"(--[a-zA-Z0-9_-]*(?:primary|brand|accent|main|theme|secondary|bg|surface|text)[a-zA-Z0-9_-]*)\s*:\s*([^;}{]+)",
    re.IGNORECASE,
)

GENERIC_FONTS = {
    "sans-serif",
    "serif",
    "monospace",
    "system-ui",
    "-apple-system",
    "blinkmacsystemfont",
    "segoe ui",
    "inherit",
    "initial",
    "ui-sans-serif",
    "ui-serif",
    "ui-monospace",
    "arial",
    "helvetica",
    "helvetica neue",
    "apple color emoji",
    "segoe ui emoji",
    "noto color emoji",
}


def _normalize_hex(raw: str) -> str:
    raw = raw.strip().lower()
    if len(raw) == 4:
        return f"#{raw[1]*2}{raw[2]*2}{raw[3]*2}"
    return raw


def _rgb_to_hex(r: int, g: int, b: int) -> str | None:
    if 0 <= r <= 255 and 0 <= g <= 255 and 0 <= b <= 255:
        return f"#{r:02x}{g:02x}{b:02x}"
    return None


def _is_neutral(hex_color: str) -> bool:
    try:
        r = int(hex_color[1:3], 16)
        g = int(hex_color[3:5], 16)
        b = int(hex_color[5:7], 16)
    except ValueError:
        return True
    # Pure white, pure black, or very low saturation grays
    spread = max(r, g, b) - min(r, g, b)
    if spread < 18:
        return True
    if (r > 242 and g > 242 and b > 242) or (r < 14 and g < 14 and b < 14):
        return True
    return False


def _is_dark_color(hex_color: str) -> bool:
    try:
        r = int(hex_color[1:3], 16)
        g = int(hex_color[3:5], 16)
        b = int(hex_color[5:7], 16)
        luminance = (0.299 * r + 0.587 * g + 0.114 * b)
        return luminance < 95
    except ValueError:
        return False


def _extract_colors_from_css(css_text: str) -> tuple[list[str], Counter]:
    priority_colors: list[str] = []
    all_counts: Counter = Counter()

    for var_name, val in CSS_VAR_COLOR_RE.findall(css_text):
        for hx in HEX_COLOR_RE.findall(val):
            norm = _normalize_hex(hx)
            if not _is_neutral(norm):
                priority_colors.append(norm)
        for r_s, g_s, b_s in RGB_COLOR_RE.findall(val):
            hx = _rgb_to_hex(int(r_s), int(g_s), int(b_s))
            if hx and not _is_neutral(hx):
                priority_colors.append(hx)

    for hx in HEX_COLOR_RE.findall(css_text):
        norm = _normalize_hex(hx)
        all_counts[norm] += 1

    for r_s, g_s, b_s in RGB_COLOR_RE.findall(css_text):
        hx = _rgb_to_hex(int(r_s), int(g_s), int(b_s))
        if hx:
            all_counts[hx] += 1

    return priority_colors, all_counts


def _extract_fonts(css_text: str) -> list[str]:
    found: list[str] = []
    seen: set[str] = set()
    for match in FONT_FAMILY_RE.findall(css_text):
        for part in match.split(","):
            cleaned = part.strip().strip('"').strip("'")
            if not cleaned or cleaned.startswith("var("):
                continue
            low = cleaned.lower()
            if low in GENERIC_FONTS or low in seen or len(cleaned) > 40:
                continue
            seen.add(low)
            found.append(cleaned)
    return found[:5]


def _unwrap_nextjs_image(abs_url: str, base_url: str) -> str:
    """
    Unwraps Next.js /_next/image?url=...&w=... proxy URLs into the underlying direct
    asset URL, since /_next/image returns HTTP 400 when query params like &q= are stripped.
    """
    parsed = urlparse(abs_url)
    if parsed.path.rstrip("/").endswith("/_next/image"):
        inner = parse_qs(parsed.query).get("url", [])
        if inner and inner[0].strip():
            return urljoin(base_url, unquote(inner[0].strip()))
    return abs_url


def _pick_logo(soup: BeautifulSoup, base_url: str) -> str:
    # 1) Check images inside header/nav first
    candidates: list[tuple[int, str]] = []
    for img in soup.find_all("img"):
        src = img.get("src") or img.get("data-src") or ""
        if not src or src.startswith("data:image/gif"):
            continue
        abs_url = _unwrap_nextjs_image(urljoin(base_url, src.strip()), base_url)
        alt = (img.get("alt") or "").lower()
        cls = " ".join(img.get("class") or []).lower()
        img_id = (img.get("id") or "").lower()
        src_low = abs_url.lower()

        score = 0
        third_party_brands = (
            "facebook", "instagram", "tiktok", "linkedin", "google-ads", "meta.",
            "twitter", "youtube", "whatsapp", "reddit", "shopify", "chatgpt",
            "openai", "partner", "ga4", "gtm", "merchant", "search-console",
        )
        if any(tp in src_low for tp in third_party_brands):
            continue
        if "logo" in src_low or "logo" in alt or "logo" in cls or "logo" in img_id:
            score += 5
        if img.find_parent(["header", "nav"]):
            score += 3
        if src_low.endswith(".svg") or src_low.endswith(".png") or src_low.endswith(".webp"):
            score += 1
        if "icon" in src_low and "logo" not in src_low:
            score -= 2
        if score >= 3:
            candidates.append((score, abs_url))

    if candidates:
        candidates.sort(key=lambda x: x[0], reverse=True)
        return candidates[0][1]

    return ""


async def analyze_brand(reference_url: str, style_guide: str = "") -> BrandDNA:
    dna = BrandDNA(source_url=reference_url.strip())
    if not reference_url or not reference_url.strip():
        dna.style_summary = style_guide.strip() or "Modern, clean, high-converting SaaS design language."
        return dna

    url = reference_url.strip()
    if not url.startswith(("http://", "https://")):
        url = "https://" + url
    dna.source_url = url

    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
        ),
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "tr-TR,tr;q=0.9,en-US;q=0.8,en;q=0.7",
    }

    try:
        async with httpx.AsyncClient(follow_redirects=True, timeout=12.0, headers=headers) as client:
            resp = await client.get(url)
            resp.raise_for_status()
            final_url = str(resp.url)
            html_text = resp.text

            soup = BeautifulSoup(html_text, "lxml")

            # Basic metadata
            if soup.title and soup.title.string:
                dna.site_title = soup.title.string.strip()[:120]

            html_tag = soup.find("html")
            if html_tag and html_tag.get("lang"):
                lang_val = str(html_tag.get("lang")).lower()
                dna.language = "tr" if lang_val.startswith("tr") else "en"

            meta_desc = soup.find("meta", attrs={"name": re.compile("^description$", re.I)})
            if meta_desc and meta_desc.get("content"):
                dna.meta_description = str(meta_desc.get("content")).strip()[:300]

            og_img = soup.find("meta", attrs={"property": "og:image"})
            if og_img and og_img.get("content"):
                dna.og_image = urljoin(final_url, str(og_img.get("content")).strip())

            # Favicon
            for rel_key in ["icon", "shortcut icon", "apple-touch-icon"]:
                icon_link = soup.find("link", rel=lambda r: r and rel_key in " ".join(r).lower())
                if icon_link and icon_link.get("href"):
                    dna.favicon_url = urljoin(final_url, str(icon_link.get("href")).strip())
                    break

            # Logo
            dna.logo_url = _pick_logo(soup, final_url)

            # Sample headings for brand tone
            headings: list[str] = []
            for h in soup.find_all(["h1", "h2"]):
                txt = " ".join(h.get_text(" ", strip=True).split())
                if 4 <= len(txt) <= 140 and txt not in headings:
                    headings.append(txt)
                if len(headings) >= 6:
                    break
            dna.headings_sample = headings

            # Google Fonts links
            gfonts: list[str] = []
            for link in soup.find_all("link", href=True):
                href = str(link["href"])
                if "fonts.googleapis.com" in href:
                    gfonts.append(href)
            dna.google_fonts_links = gfonts[:3]

            # Collect CSS (inline <style> + up to 2 external stylesheets)
            css_chunks: list[str] = []
            for st in soup.find_all("style"):
                if st.string:
                    css_chunks.append(st.string)

            # Inline style attributes
            for el in soup.find_all(style=True)[:120]:
                css_chunks.append(str(el.get("style")))

            # Theme color meta
            theme_colors: list[str] = []
            theme_meta = soup.find("meta", attrs={"name": "theme-color"})
            if theme_meta and theme_meta.get("content"):
                for hx in HEX_COLOR_RE.findall(str(theme_meta.get("content"))):
                    theme_colors.append(_normalize_hex(hx))

            parsed_base = urlparse(final_url)
            sheet_urls: list[str] = []
            for link in soup.find_all("link", rel=lambda r: r and "stylesheet" in " ".join(r).lower()):
                href = link.get("href")
                if not href:
                    continue
                abs_css = urljoin(final_url, str(href))
                if "fonts.googleapis.com" in abs_css:
                    continue
                if urlparse(abs_css).netloc == parsed_base.netloc or len(sheet_urls) < 2:
                    sheet_urls.append(abs_css)

            for css_url in sheet_urls[:2]:
                try:
                    c_resp = await client.get(css_url, timeout=6.0)
                    if c_resp.status_code == 200 and len(c_resp.text) < 600_000:
                        css_chunks.append(c_resp.text)
                except Exception:
                    pass

            full_css = "\n".join(css_chunks)
            priority_colors, all_counts = _extract_colors_from_css(full_css)

            # Rank vivid brand colors
            ranked: list[str] = []
            for c in theme_colors + priority_colors:
                if c not in ranked and not _is_neutral(c):
                    ranked.append(c)

            for c, _ in all_counts.most_common(40):
                if c not in ranked and not _is_neutral(c):
                    ranked.append(c)
                if len(ranked) >= 6:
                    break

            dna.primary_colors = ranked[:3]
            dna.accent_colors = ranked[3:6]

            # Detect dark vs light theme hints
            body_bg_match = re.search(
                r"body\s*\{[^}]*background(?:-color)?\s*:\s*([^;}{]+)", full_css, re.IGNORECASE
            )
            if body_bg_match:
                bg_val = body_bg_match.group(1)
                hxs = HEX_COLOR_RE.findall(bg_val)
                if hxs and _is_dark_color(_normalize_hex(hxs[0])):
                    dna.background_tone = "dark"

            # Fonts
            dna.fonts = _extract_fonts(full_css)
            # Also infer font name from Google Fonts URL
            for gf in gfonts:
                for fm in re.findall(r"family=([^&:]+)", gf):
                    clean_f = fm.replace("+", " ").strip()
                    if clean_f and clean_f not in dna.fonts:
                        dna.fonts.insert(0, clean_f)
            dna.fonts = dna.fonts[:4]

            summary_parts = []
            if dna.site_title:
                summary_parts.append(f"Site: {dna.site_title}")
            if dna.primary_colors:
                summary_parts.append(f"Primary colors: {', '.join(dna.primary_colors)}")
            if dna.fonts:
                summary_parts.append(f"Fonts: {', '.join(dna.fonts)}")
            summary_parts.append(f"Background tone: {dna.background_tone}")
            if style_guide.strip():
                summary_parts.append(f"Additional style guide: {style_guide.strip()}")
            dna.style_summary = " | ".join(summary_parts)

    except Exception as exc:
        dna.warnings.append(f"Could not fully read reference site ({type(exc).__name__}: {exc}). Continued with style guide and defaults.")
        dna.style_summary = style_guide.strip() or "Modern, trustworthy technology/SaaS design language."

    return dna
