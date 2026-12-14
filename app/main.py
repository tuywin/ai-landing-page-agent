import mimetypes
import uuid
from pathlib import Path
from typing import Literal

import httpx
from fastapi import Depends, FastAPI, File, Header, HTTPException, Query, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, Response
from fastapi.staticfiles import StaticFiles

from app.config import settings
from app.schemas import (
    GenerateLandingPageRequest,
    PageResponse,
    ReviseLandingPageRequest,
    TrackingEventRequest,
)
from app.services.brand_analyzer import analyze_brand
from app.services.runner import export_html, list_available_models, run_generate, run_revise
from app.services.storage import store

app = FastAPI(
    title="PlusClouds AI Landing Page Agent",
    description="Parametrik CLI + HTTP REST API | CNAME + AI HTML üretim + Cache sunum + GTM/GA4/Meta/Eaglet ölçümleme",
    version="1.3.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

settings.uploads_dir.mkdir(parents=True, exist_ok=True)
app.mount("/uploads", StaticFiles(directory=str(settings.uploads_dir)), name="uploads")

STATIC_DIR = Path(__file__).resolve().parent / "static"


def verify_api_key(authorization: str | None = Header(default=None), x_api_key: str | None = Header(default=None)):
    """AGENT_API_KEY .env içinde tanımlıysa REST API uçlarını Bearer/X-API-Key ile korur."""
    expected = (settings.agent_api_key or "").strip()
    if not expected:
        return
    token = ""
    if authorization and authorization.lower().startswith("bearer "):
        token = authorization[7:].strip()
    elif x_api_key:
        token = x_api_key.strip()
    if token != expected:
        raise HTTPException(status_code=401, detail="Geçersiz veya eksik AGENT_API_KEY.")


def _request_base_url(request: Request) -> str:
    return str(request.base_url).rstrip("/")


def _build_page_response(page: dict, base_url: str) -> PageResponse:
    slug = page["slug"]
    ver = page["version"]
    return PageResponse(
        slug=slug,
        version=ver,
        product_name=page["product_name"],
        live_url=f"{base_url.rstrip('/')}/p/{slug}",
        preview_url=f"{base_url.rstrip('/')}/p/{slug}",
        portable_download_url=f"{base_url.rstrip('/')}/api/pages/{slug}/download?version={ver}&portable=true",
        campaign_tag=page["campaign_tag"],
        assigned_rep=page["assigned_rep"],
        brand_dna=page["brand_dna"],
        plan_summary=page["plan_summary"],
        html=page["html"],
        versions=page["versions"],
        created_at=page["created_at"],
        updated_at=page["updated_at"],
    )


@app.get("/", response_class=HTMLResponse)
async def studio_home():
    studio_file = STATIC_DIR / "studio.html"
    if not studio_file.exists():
        return HTMLResponse("<h1>Landing Page Agent Studio</h1><p>studio.html bulunamadı.</p>")
    return HTMLResponse(studio_file.read_text(encoding="utf-8"))


@app.get("/api/health")
@app.get("/api/v1/health")
async def health():
    return {
        "status": "ok",
        "version": "1.3.0",
        "auth_enabled": bool(settings.agent_api_key),
        "default_provider": settings.default_llm_provider,
        "plusclouds_configured": settings.plusclouds_api_key.startswith("sk-"),
        "plusclouds_base_url": settings.plusclouds_base_url,
        "plusclouds_model": settings.plusclouds_model,
        "gemini_configured": bool(settings.gemini_api_key),
        "gemini_model": settings.gemini_model,
    }


@app.get("/api/models", dependencies=[Depends(verify_api_key)])
@app.get("/api/v1/models", dependencies=[Depends(verify_api_key)])
async def api_models():
    return await list_available_models()


@app.post("/api/upload-image", dependencies=[Depends(verify_api_key)])
@app.post("/api/v1/uploads/image", dependencies=[Depends(verify_api_key)])
async def upload_image(request: Request, file: UploadFile = File(...)):
    allowed_exts = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".svg"}
    orig_name = file.filename or "image.png"
    ext = Path(orig_name).suffix.lower()
    if ext not in allowed_exts:
        raise HTTPException(status_code=400, detail="Desteklenen görsel formatları: png, jpg, jpeg, webp, gif, svg")

    content = await file.read()
    if len(content) > 8 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="Görsel boyutu 8 MB sınırını aşıyor.")

    filename = f"img_{uuid.uuid4().hex[:12]}{ext}"
    (settings.uploads_dir / filename).write_bytes(content)

    base = _request_base_url(request)
    return {
        "url": f"{base}/uploads/{filename}",
        "path": f"/uploads/{filename}",
        "filename": orig_name,
    }


@app.post("/api/upload-style-asset", dependencies=[Depends(verify_api_key)])
@app.post("/api/v1/uploads/style-asset", dependencies=[Depends(verify_api_key)])
async def upload_style_asset(request: Request, file: UploadFile = File(...)):
    image_exts = {".png", ".jpg", ".jpeg", ".webp"}
    doc_exts = {".pdf", ".md", ".txt", ".css", ".json"}
    orig_name = file.filename or "style.png"
    ext = Path(orig_name).suffix.lower()
    if ext not in (image_exts | doc_exts):
        raise HTTPException(
            status_code=400,
            detail="Desteklenen style guide / referans formatları: png, jpg, webp, pdf, md, txt, css, json",
        )

    content = await file.read()
    if len(content) > 10 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="Dosya boyutu 10 MB sınırını aşıyor.")

    filename = f"style_{uuid.uuid4().hex[:12]}{ext}"
    (settings.uploads_dir / filename).write_bytes(content)

    mime = file.content_type or mimetypes.guess_type(orig_name)[0] or "application/octet-stream"
    kind = "visual_ref" if ext in image_exts else "style_guide_doc"
    base = _request_base_url(request)
    return {
        "url": f"{base}/uploads/{filename}",
        "path": f"/uploads/{filename}",
        "filename": orig_name,
        "mime_type": mime,
        "kind": kind,
    }


@app.post("/api/analyze-brand", dependencies=[Depends(verify_api_key)])
@app.post("/api/v1/analyze-brand", dependencies=[Depends(verify_api_key)])
async def api_analyze_brand(payload: dict):
    ref_url = str(payload.get("reference_url", "")).strip()
    style_guide = str(payload.get("style_guide", "")).strip()
    dna = await analyze_brand(ref_url, style_guide)
    return dna.model_dump()


@app.post("/api/generate", dependencies=[Depends(verify_api_key)])
@app.post("/api/v1/landing-pages", dependencies=[Depends(verify_api_key)])
async def api_generate(
    req: GenerateLandingPageRequest,
    request: Request,
    format: Literal["json", "html"] = Query(default="json", description="'html' verilirse doğrudan ham HTML döndürür"),
    portable: bool = Query(default=False, description="format=html iken yüklenen görselleri base64 gömer"),
):
    base_url = _request_base_url(request)
    try:
        saved = await run_generate(req, api_base_url=base_url)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Sayfa üretilirken hata oluştu: {exc}")

    if format == "html":
        return HTMLResponse(
            content=export_html(saved, portable=portable),
            headers={"X-Slug": saved["slug"], "X-Version": str(saved["version"])},
        )
    return _build_page_response(saved, base_url)


@app.post("/api/pages/{slug}/revise", dependencies=[Depends(verify_api_key)])
@app.post("/api/v1/landing-pages/{slug}/revise", dependencies=[Depends(verify_api_key)])
async def api_revise(
    slug: str,
    body: ReviseLandingPageRequest,
    request: Request,
    format: Literal["json", "html"] = Query(default="json"),
    portable: bool = Query(default=False),
):
    base_url = _request_base_url(request)
    try:
        saved = await run_revise(
            slug=slug,
            instruction=body.instruction,
            api_base_url=base_url,
            llm_provider=body.llm_provider,
            llm_model=body.llm_model,
        )
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="Sayfa bulunamadı.")
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Revizyon hatası: {exc}")

    if format == "html":
        return HTMLResponse(
            content=export_html(saved, portable=portable),
            headers={"X-Slug": saved["slug"], "X-Version": str(saved["version"])},
        )
    return _build_page_response(saved, base_url)


@app.post("/api/pages/{slug}/activate/{version}", response_model=PageResponse, dependencies=[Depends(verify_api_key)])
@app.post("/api/v1/landing-pages/{slug}/activate/{version}", response_model=PageResponse, dependencies=[Depends(verify_api_key)])
async def api_activate_version(slug: str, version: int, request: Request):
    updated = store.activate_version(slug, version)
    if not updated:
        raise HTTPException(status_code=404, detail="Sayfa veya versiyon bulunamadı.")
    return _build_page_response(updated, _request_base_url(request))


@app.get("/api/pages", dependencies=[Depends(verify_api_key)])
@app.get("/api/v1/landing-pages", dependencies=[Depends(verify_api_key)])
async def api_list_pages():
    return {"pages": store.list_pages()}


@app.get("/api/pages/{slug}", dependencies=[Depends(verify_api_key)])
@app.get("/api/v1/landing-pages/{slug}", dependencies=[Depends(verify_api_key)])
async def api_get_page(
    slug: str,
    request: Request,
    version: int | None = None,
    format: Literal["json", "html"] = Query(default="json"),
    portable: bool = Query(default=False),
):
    page = store.get_page(slug, version=version)
    if not page:
        raise HTTPException(status_code=404, detail="Sayfa bulunamadı.")
    if format == "html":
        return HTMLResponse(content=export_html(page, portable=portable))
    return _build_page_response(page, _request_base_url(request))


@app.delete("/api/pages/{slug}", dependencies=[Depends(verify_api_key)])
@app.delete("/api/v1/landing-pages/{slug}", dependencies=[Depends(verify_api_key)])
async def api_delete_page(slug: str):
    if not store.delete_page(slug):
        raise HTTPException(status_code=404, detail="Sayfa bulunamadı.")
    return {"deleted": True, "slug": slug}


@app.get("/api/pages/{slug}/download", dependencies=[Depends(verify_api_key)])
@app.get("/api/v1/landing-pages/{slug}/download", dependencies=[Depends(verify_api_key)])
async def api_download_html(slug: str, version: int | None = None, portable: bool = True):
    page = store.get_page(slug, version=version)
    if not page:
        raise HTTPException(status_code=404, detail="Sayfa bulunamadı.")
    html_out = export_html(page, portable=portable)
    suffix = "-portable" if portable else ""
    filename = f"{slug}-v{page['version']}{suffix}.html"
    return Response(
        content=html_out,
        media_type="text/html; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@app.get("/p/{slug}", response_class=HTMLResponse)
async def serve_cached_page(slug: str):
    """Üretilen landing page'i RAM cache'ten milisaniyede servis eder (CNAME + Cache simülasyonu)."""
    html, cache_hit = store.get_cached_html(slug)
    if html is None:
        raise HTTPException(status_code=404, detail="Yayınlanmış landing page bulunamadı.")
    return HTMLResponse(
        content=html,
        headers={
            "X-Cache": "HIT" if cache_hit else "MISS",
            "X-Powered-By": "PlusClouds-AI-Dynamic-Marketing",
        },
    )


@app.post("/api/track")
@app.post("/api/v1/track")
async def api_track(ev: TrackingEventRequest):
    logged = store.log_event(ev)

    page = store.get_page(ev.slug)
    webhook_forwarded = False
    if page and page.get("webhook_url") and ev.event_type in ("form_submit", "cta_click", "whatsapp_click"):
        webhook_url = page["webhook_url"].strip()
        if webhook_url.startswith(("http://", "https://")):
            try:
                async with httpx.AsyncClient(timeout=5.0) as client:
                    await client.post(
                        webhook_url,
                        json={
                            "source": "plusclouds_ai_landing_page_agent",
                            "assigned_rep": page.get("assigned_rep", ""),
                            "product_name": page.get("product_name", ""),
                            "event": logged,
                        },
                    )
                webhook_forwarded = True
            except Exception:
                pass

    return {"ok": True, "event_id": logged["id"], "webhook_forwarded": webhook_forwarded}


@app.get("/api/pages/{slug}/stats", dependencies=[Depends(verify_api_key)])
@app.get("/api/v1/landing-pages/{slug}/stats", dependencies=[Depends(verify_api_key)])
async def api_page_stats(slug: str):
    if not store.get_page(slug):
        raise HTTPException(status_code=404, detail="Sayfa bulunamadı.")
    return store.get_stats(slug)
