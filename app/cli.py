#!/usr/bin/env python3
"""
PlusClouds AI Landing Page Agent — Parametric CLI
Runs either directly in local mode or against a remote HTTP REST server via --api-url.
"""

import argparse
import asyncio
import json
import mimetypes
import shutil
import sys
import uuid
from pathlib import Path
from typing import Any

import httpx

from app.config import settings
from app.schemas import (
    CtaLinkItem,
    GenerateLandingPageRequest,
    ProductImageItem,
    StyleAssetItem,
    TrackingConfig,
)
from app.services.runner import export_html, list_available_models, run_generate, run_revise
from app.services.storage import store


def _stage_local_file(path_str: str, prefix: str) -> tuple[str, str, str]:
    """Copies a local file into the uploads/ directory and returns (url, filename, mime_type)."""
    p = Path(path_str).expanduser().resolve()
    if not p.exists() or not p.is_file():
        raise FileNotFoundError(f"File not found: {path_str}")
    ext = p.suffix.lower() or ".bin"
    dest_name = f"{prefix}_{uuid.uuid4().hex[:12]}{ext}"
    dest_path = settings.uploads_dir / dest_name
    shutil.copy2(p, dest_path)
    mime = mimetypes.guess_type(str(p))[0] or "application/octet-stream"
    url = f"{settings.base_url.rstrip('/')}/uploads/{dest_name}"
    return url, p.name, mime


def _parse_cta_flag(raw: str) -> CtaLinkItem:
    """Format: 'Label|URL' or 'Label|URL|kind|price_note'"""
    parts = [p.strip() for p in raw.split("|")]
    if len(parts) < 2 or not parts[0] or not parts[1]:
        raise ValueError(f"Invalid --cta format: '{raw}'. Expected: 'Button Label|https://link|buy|Price Note'")
    kind = parts[2] if len(parts) >= 3 and parts[2] in ("buy", "signup", "demo", "other") else "buy"
    price_note = parts[3] if len(parts) >= 4 else ""
    return CtaLinkItem(label=parts[0], url=parts[1], kind=kind, price_note=price_note)


def _parse_image_flag(raw: str) -> ProductImageItem:
    """Format: 'URL_or_file' or 'URL_or_file|Caption'"""
    parts = [p.strip() for p in raw.split("|", 1)]
    target = parts[0]
    caption = parts[1] if len(parts) > 1 else ""
    if not target.startswith(("http://", "https://", "/uploads/")):
        url, orig_name, _ = _stage_local_file(target, "img")
        return ProductImageItem(url=url, caption=caption or Path(orig_name).stem)
    return ProductImageItem(url=target, caption=caption)


def _parse_style_asset_flag(raw: str) -> StyleAssetItem:
    url, orig_name, mime = _stage_local_file(raw.strip(), "style")
    ext = Path(orig_name).suffix.lower()
    kind = "visual_ref" if ext in {".png", ".jpg", ".jpeg", ".webp"} else "style_guide_doc"
    return StyleAssetItem(url=url, filename=orig_name, mime_type=mime, kind=kind)


def _load_text_or_at_file(val: str) -> str:
    if not val:
        return ""
    if val.startswith("@"):
        return Path(val[1:]).expanduser().read_text(encoding="utf-8").strip()
    return val


def _build_request_from_args(args: argparse.Namespace) -> GenerateLandingPageRequest:
    base_data: dict[str, Any] = {}
    if getattr(args, "stdin", False):
        raw_in = sys.stdin.read().strip()
        if not raw_in:
            raise ValueError("--stdin was provided, but input is empty.")
        base_data = json.loads(raw_in)
    elif getattr(args, "config", None):
        cfg_path = Path(args.config).expanduser()
        base_data = json.loads(cfg_path.read_text(encoding="utf-8"))

    # CLI flag overrides (any non-empty flag overrides the JSON config)
    if args.product_name:
        base_data["product_name"] = args.product_name
    if args.description:
        base_data["product_description"] = _load_text_or_at_file(args.description)
    if args.target_audience:
        base_data["target_audience"] = args.target_audience
    if args.slug:
        base_data["slug"] = args.slug
    if args.lang:
        base_data["language"] = args.lang
    if args.reference_url:
        base_data["reference_url"] = args.reference_url
    if args.style_guide:
        base_data["style_guide"] = _load_text_or_at_file(args.style_guide)
    if args.primary_color:
        base_data["brand_primary_color"] = args.primary_color
    if args.accent_color:
        base_data["brand_accent_color"] = args.accent_color
    if args.whatsapp:
        base_data["whatsapp_number"] = args.whatsapp
    if args.no_form:
        base_data["include_lead_form"] = False
    if args.model:
        base_data["llm_model"] = args.model
    if args.provider:
        base_data["llm_provider"] = args.provider

    if args.cta:
        base_data["cta_links"] = [_parse_cta_flag(c).model_dump() for c in args.cta]
    elif args.primary_url:
        base_data["primary_cta_url"] = args.primary_url
        if args.primary_text:
            base_data["primary_cta_text"] = args.primary_text

    if args.image:
        existing_imgs = list(base_data.get("product_images") or [])
        existing_imgs.extend(_parse_image_flag(i).model_dump() for i in args.image)
        base_data["product_images"] = existing_imgs

    if args.style_asset:
        existing_assets = list(base_data.get("style_assets") or [])
        existing_assets.extend(_parse_style_asset_flag(a).model_dump() for a in args.style_asset)
        base_data["style_assets"] = existing_assets

    tracking = dict(base_data.get("tracking") or {})
    if args.campaign_tag:
        tracking["campaign_tag"] = args.campaign_tag
    if args.utm_source:
        tracking["utm_source"] = args.utm_source
    if args.utm_medium:
        tracking["utm_medium"] = args.utm_medium
    if args.utm_campaign:
        tracking["utm_campaign"] = args.utm_campaign
    if args.rep:
        tracking["assigned_rep"] = args.rep
    if args.webhook_url:
        tracking["webhook_url"] = args.webhook_url
    if args.tracking_link:
        tracking["tracking_links"] = list(tracking.get("tracking_links") or []) + list(args.tracking_link)
    if args.gtm_id:
        tracking["gtm_id"] = args.gtm_id
    if args.ga4_id:
        tracking["ga4_id"] = args.ga4_id
    if args.meta_pixel_id:
        tracking["meta_pixel_id"] = args.meta_pixel_id
    if args.indexable:
        tracking["noindex"] = False
    if tracking:
        base_data["tracking"] = TrackingConfig(**tracking).model_dump()

    return GenerateLandingPageRequest(**base_data)


def _api_headers(api_key: str | None) -> dict[str, str]:
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    return headers


def _print_result(data: dict[str, Any], as_json: bool) -> None:
    if as_json:
        print(json.dumps(data, ensure_ascii=False, indent=2))
        return
    for k, v in data.items():
        if k == "html":
            continue
        print(f"{k}: {v}")


async def _cmd_generate(args: argparse.Namespace) -> int:
    req = _build_request_from_args(args)

    if args.api_url:
        url = f"{args.api_url.rstrip('/')}/api/v1/landing-pages"
        with httpx.Client(timeout=240.0) as client:
            r = client.post(url, headers=_api_headers(args.api_key), json=req.model_dump())
            if r.status_code >= 400:
                print(f"Error ({r.status_code}): {r.text}", file=sys.stderr)
                return 1
            resp_data = r.json()
        html_out = resp_data["html"]
        if args.portable:
            dl_url = resp_data.get("portable_download_url")
            if dl_url:
                with httpx.Client(timeout=60.0) as client:
                    dl_r = client.get(dl_url, headers=_api_headers(args.api_key))
                    if dl_r.status_code == 200:
                        html_out = dl_r.text
        summary = {
            "slug": resp_data["slug"],
            "version": resp_data["version"],
            "live_url": resp_data["live_url"],
            "model": (resp_data.get("plan_summary") or {}).get("_html_model"),
            "cost_usd": (resp_data.get("plan_summary") or {}).get("_total_cost_usd"),
            "html_bytes": len(html_out.encode("utf-8")),
        }
    else:
        saved = await run_generate(req, api_base_url=args.base_url or settings.base_url)
        html_out = export_html(saved, portable=args.portable)
        ps = saved["plan_summary"] or {}
        summary = {
            "slug": saved["slug"],
            "version": saved["version"],
            "live_url": f"{(args.base_url or settings.base_url).rstrip('/')}/p/{saved['slug']}",
            "model": ps.get("_html_model") or ps.get("_model"),
            "plan_seconds": ps.get("_plan_seconds"),
            "html_seconds": ps.get("_html_seconds"),
            "cost_usd": ps.get("_total_cost_usd"),
            "html_bytes": len(html_out.encode("utf-8")),
        }

    if args.output:
        out_path = Path(args.output).expanduser().resolve()
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(html_out, encoding="utf-8")
        summary["output_file"] = str(out_path)
    elif args.stdout_html:
        print(html_out)
        return 0

    _print_result(summary, args.json)
    return 0


async def _cmd_revise(args: argparse.Namespace) -> int:
    if args.api_url:
        url = f"{args.api_url.rstrip('/')}/api/v1/landing-pages/{args.slug}/revise"
        body = {
            "instruction": args.instruction,
            "llm_provider": args.provider or "auto",
            "llm_model": args.model or "",
        }
        with httpx.Client(timeout=240.0) as client:
            r = client.post(url, headers=_api_headers(args.api_key), json=body)
            if r.status_code >= 400:
                print(f"Error ({r.status_code}): {r.text}", file=sys.stderr)
                return 1
            resp_data = r.json()
        html_out = resp_data["html"]
        summary = {
            "slug": resp_data["slug"],
            "version": resp_data["version"],
            "live_url": resp_data["live_url"],
            "html_bytes": len(html_out.encode("utf-8")),
        }
    else:
        saved = await run_revise(
            slug=args.slug,
            instruction=args.instruction,
            api_base_url=args.base_url or settings.base_url,
            llm_provider=args.provider or "auto",
            llm_model=args.model or "",
        )
        html_out = export_html(saved, portable=args.portable)
        summary = {
            "slug": saved["slug"],
            "version": saved["version"],
            "live_url": f"{(args.base_url or settings.base_url).rstrip('/')}/p/{saved['slug']}",
            "html_bytes": len(html_out.encode("utf-8")),
        }

    if args.output:
        out_path = Path(args.output).expanduser().resolve()
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(html_out, encoding="utf-8")
        summary["output_file"] = str(out_path)
    elif args.stdout_html:
        print(html_out)
        return 0

    _print_result(summary, args.json)
    return 0


async def _cmd_list(args: argparse.Namespace) -> int:
    if args.api_url:
        with httpx.Client(timeout=30.0) as client:
            r = client.get(f"{args.api_url.rstrip('/')}/api/v1/landing-pages", headers=_api_headers(args.api_key))
            r.raise_for_status()
            pages = r.json().get("pages", [])
    else:
        pages = store.list_pages()

    if args.json:
        print(json.dumps({"pages": pages}, ensure_ascii=False, indent=2))
        return 0
    if not pages:
        print("No saved landing pages.")
        return 0
    for p in pages:
        print(
            f"- {p['slug']} (v{p['current_version']}) | {p['product_name']} | "
            f"tag={p['campaign_tag'] or '-'} | rep={p['assigned_rep'] or '-'} | "
            f"pv={p['pageviews']} click={p['clicks']} lead={p['leads']}"
        )
    return 0


async def _cmd_get(args: argparse.Namespace) -> int:
    if args.api_url:
        params = {}
        if args.version:
            params["version"] = args.version
        if args.portable:
            params["portable"] = "true"
        params["format"] = "html" if (args.output or args.stdout_html) else "json"
        with httpx.Client(timeout=30.0) as client:
            r = client.get(
                f"{args.api_url.rstrip('/')}/api/v1/landing-pages/{args.slug}",
                headers=_api_headers(args.api_key),
                params=params,
            )
            if r.status_code >= 400:
                print(f"Error ({r.status_code}): {r.text}", file=sys.stderr)
                return 1
            if params["format"] == "html":
                html_out = r.text
                if args.output:
                    Path(args.output).write_text(html_out, encoding="utf-8")
                    print(f"Saved: {args.output}")
                else:
                    print(html_out)
                return 0
            data = r.json()
            _print_result(data, args.json)
            return 0

    page = store.get_page(args.slug, version=args.version)
    if not page:
        print(f"Page not found: {args.slug}", file=sys.stderr)
        return 1
    html_out = export_html(page, portable=args.portable)
    if args.output:
        out_path = Path(args.output).expanduser().resolve()
        out_path.write_text(html_out, encoding="utf-8")
        print(f"Saved: {out_path}")
        return 0
    if args.stdout_html:
        print(html_out)
        return 0
    summary = {
        "slug": page["slug"],
        "version": page["version"],
        "product_name": page["product_name"],
        "campaign_tag": page["campaign_tag"],
        "assigned_rep": page["assigned_rep"],
        "updated_at": page["updated_at"],
        "versions": [v.model_dump() for v in page["versions"]],
    }
    _print_result(summary, args.json)
    return 0


async def _cmd_stats(args: argparse.Namespace) -> int:
    if args.api_url:
        with httpx.Client(timeout=30.0) as client:
            r = client.get(
                f"{args.api_url.rstrip('/')}/api/v1/landing-pages/{args.slug}/stats",
                headers=_api_headers(args.api_key),
            )
            if r.status_code >= 400:
                print(f"Error ({r.status_code}): {r.text}", file=sys.stderr)
                return 1
            st = r.json()
    else:
        if not store.get_page(args.slug):
            print(f"Page not found: {args.slug}", file=sys.stderr)
            return 1
        st = store.get_stats(args.slug)

    if args.json:
        print(json.dumps(st, ensure_ascii=False, indent=2))
        return 0
    print(
        f"Slug: {st['slug']} | Pageviews: {st['pageviews']} | CTA Clicks: {st['cta_clicks']} | "
        f"WhatsApp: {st['whatsapp_clicks']} | Leads: {st['form_submits']}"
    )
    for l in st.get("leads", [])[:10]:
        print(f"  - {l.get('lead_name')} <{l.get('lead_email')}> ({l.get('lead_company')}) tag={l.get('campaign_tag')}")
    return 0


async def _cmd_models(args: argparse.Namespace) -> int:
    if args.api_url:
        with httpx.Client(timeout=30.0) as client:
            r = client.get(f"{args.api_url.rstrip('/')}/api/v1/models", headers=_api_headers(args.api_key))
            r.raise_for_status()
            data = r.json()
    else:
        data = await list_available_models()

    if args.json:
        print(json.dumps(data, ensure_ascii=False, indent=2))
        return 0
    print(f"Default Provider: {data['default_provider']}")
    print(f"PlusClouds Default: {data['plusclouds_default']}")
    for m in data.get("plusclouds_models", []):
        p = m.get("pricing") or {}
        print(f"  - {m['id']:32s} modalities={m.get('modalities')} in=${p.get('input_per_1m')} out=${p.get('output_per_1m')}")
    print(f"Gemini Default: {data['gemini_default']} (configured={data['gemini_configured']})")
    return 0


async def _cmd_delete(args: argparse.Namespace) -> int:
    if args.api_url:
        with httpx.Client(timeout=30.0) as client:
            r = client.delete(
                f"{args.api_url.rstrip('/')}/api/v1/landing-pages/{args.slug}",
                headers=_api_headers(args.api_key),
            )
            if r.status_code >= 400:
                print(f"Error ({r.status_code}): {r.text}", file=sys.stderr)
                return 1
            print(json.dumps(r.json(), ensure_ascii=False))
            return 0
    if not store.delete_page(args.slug):
        print(f"Page not found: {args.slug}", file=sys.stderr)
        return 1
    print(json.dumps({"deleted": True, "slug": args.slug}))
    return 0


def build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--api-url", default="", help="Remote FastAPI REST server URL (runs locally if omitted)")
    common.add_argument("--api-key", default="", help="Bearer token when AGENT_API_KEY is enabled")
    common.add_argument("--json", action="store_true", help="Machine-readable JSON output")

    parser = argparse.ArgumentParser(
        prog="lp-agent",
        description="PlusClouds AI Landing Page Agent — Parametric CLI & REST Client",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    # generate
    g = sub.add_parser("generate", parents=[common], help="Generate a new landing page parametrically")
    g.add_argument("--config", "-c", help="Path to JSON parameter file (e.g. examples/startup-tr.json)")
    g.add_argument("--stdin", action="store_true", help="Read JSON parameters from stdin")
    g.add_argument("--product-name", "-p", help="1. Product name to promote")
    g.add_argument("--description", "-d", help="2. Product description (or @file.txt)")
    g.add_argument("--target-audience", help="Target audience")
    g.add_argument("--image", action="append", help="3. Product image: 'URL_or_file' or 'URL|Caption' (repeatable)")
    g.add_argument("--cta", action="append", help="4. Purchase/signup link: 'Label|URL|buy/signup/demo|Price' (repeatable)")
    g.add_argument("--primary-url", help="Single primary purchase/signup URL (shortcut)")
    g.add_argument("--primary-text", help="Single primary button label")
    g.add_argument("--whatsapp", help="WhatsApp number for campaign-tagged messages (e.g. 905551234567)")
    g.add_argument("--no-form", action="store_true", help="Disable the embedded lead form")
    g.add_argument("--reference-url", "-r", help="5. Reference website URL for visual tone and brand DNA")
    g.add_argument("--style-guide", help="Style guide text (or @style.md)")
    g.add_argument("--style-asset", action="append", help="Reference screenshot (PNG/JPG) or PDF/MD style guide file")
    g.add_argument("--primary-color", help="Fixed primary brand color (#hex)")
    g.add_argument("--accent-color", help="Fixed accent brand color (#hex)")
    g.add_argument("--campaign-tag", help="6. Campaign attribution tag")
    g.add_argument("--utm-source", help="UTM source")
    g.add_argument("--utm-medium", help="UTM medium")
    g.add_argument("--utm-campaign", help="UTM campaign")
    g.add_argument("--rep", help="Assigned sales representative (ref)")
    g.add_argument("--webhook-url", help="Eaglet / n8n webhook URL")
    g.add_argument("--tracking-link", action="append", help="External tracking / beacon URL (repeatable)")
    g.add_argument("--gtm-id", help="Google Tag Manager ID (GTM-XXXX)")
    g.add_argument("--ga4-id", help="Google Analytics 4 ID (G-XXXX)")
    g.add_argument("--meta-pixel-id", help="Meta Pixel ID")
    g.add_argument("--indexable", action="store_true", help="Remove the noindex meta tag")
    g.add_argument("--slug", help="Custom URL slug")
    g.add_argument("--lang", choices=["tr", "en"], help="Page language")
    g.add_argument("--provider", choices=["plusclouds", "gemini", "auto"], help="LLM provider")
    g.add_argument("--model", "-m", help="LLM model ID (e.g. plusclouds/glm-5.3-flash)")
    g.add_argument("--base-url", help="Base URL for tracking and live preview links")
    g.add_argument("--output", "-o", help="Save generated HTML to this file path")
    g.add_argument("--portable", action="store_true", help="Embed uploaded images as inline base64 in HTML")
    g.add_argument("--stdout-html", action="store_true", help="Print raw HTML directly to stdout")

    # revise
    rv = sub.add_parser("revise", parents=[common], help="Revise an existing page with an instruction")
    rv.add_argument("slug", help="Slug of the page to revise")
    rv.add_argument("--instruction", "-i", required=True, help="Revision instruction")
    rv.add_argument("--provider", choices=["plusclouds", "gemini", "auto"])
    rv.add_argument("--model", "-m", help="LLM model ID")
    rv.add_argument("--base-url")
    rv.add_argument("--output", "-o", help="Save updated HTML to a file")
    rv.add_argument("--portable", action="store_true")
    rv.add_argument("--stdout-html", action="store_true")

    # list
    sub.add_parser("list", parents=[common], help="List all saved landing pages")

    # get
    gt = sub.add_parser("get", parents=[common], help="Fetch metadata or HTML for a page")
    gt.add_argument("slug")
    gt.add_argument("--version", "-v", type=int)
    gt.add_argument("--output", "-o", help="Write HTML to a file")
    gt.add_argument("--portable", action="store_true")
    gt.add_argument("--stdout-html", action="store_true")

    # stats
    st = sub.add_parser("stats", parents=[common], help="Show pageview, click, and lead statistics")
    st.add_argument("slug")

    # models
    sub.add_parser("models", parents=[common], help="List available PlusClouds NeoCloud & Gemini models")

    # delete
    dl = sub.add_parser("delete", parents=[common], help="Delete a page and its cache entry")
    dl.add_argument("slug")

    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    dispatch = {
        "generate": _cmd_generate,
        "revise": _cmd_revise,
        "list": _cmd_list,
        "get": _cmd_get,
        "stats": _cmd_stats,
        "models": _cmd_models,
        "delete": _cmd_delete,
    }
    try:
        return asyncio.run(dispatch[args.command](args))
    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
