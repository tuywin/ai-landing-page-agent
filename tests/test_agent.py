import tempfile
import unittest
from pathlib import Path
from unittest.mock import PropertyMock, patch

from bs4 import BeautifulSoup
from fastapi.testclient import TestClient

import app.main as main_mod
import app.services.storage as storage_mod
from app.config import Settings, settings
from app.schemas import (
    BrandDNA,
    CtaLinkItem,
    GenerateLandingPageRequest,
    MarketplaceGenerateRequest,
    MarketplaceMediaItem,
    MarketplacePlanItem,
    MarketplaceProduct,
    ProductImageItem,
    TrackingConfig,
)
from app.services.brand_analyzer import _pick_logo
from app.services.html_postprocess import sanitize_and_inject_tracking
from app.services.marketplace_adapter import map_marketplace_to_request
from app.services.runner import slugify
from app.services.storage import PageStore


class LandingPageAgentTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.tmp_root = Path(self.tmpdir.name)
        self.pages_dir = self.tmp_root / "pages"
        self.uploads_dir = self.tmp_root / "uploads"
        self.pages_dir.mkdir(parents=True, exist_ok=True)
        self.uploads_dir.mkdir(parents=True, exist_ok=True)

        self.orig_api_key = settings.agent_api_key
        settings.agent_api_key = ""

        self.pages_patcher = patch.object(Settings, "pages_dir", new_callable=PropertyMock, return_value=self.pages_dir)
        self.uploads_patcher = patch.object(Settings, "uploads_dir", new_callable=PropertyMock, return_value=self.uploads_dir)
        self.pages_patcher.start()
        self.uploads_patcher.start()

        self.test_store = PageStore(db_path=self.tmp_root / "agent.db")
        self.orig_main_store = main_mod.store
        self.orig_storage_store = storage_mod.store
        main_mod.store = self.test_store
        storage_mod.store = self.test_store

        self.client = TestClient(main_mod.app)

    def tearDown(self) -> None:
        main_mod.store = self.orig_main_store
        storage_mod.store = self.orig_storage_store
        settings.agent_api_key = self.orig_api_key
        self.uploads_patcher.stop()
        self.pages_patcher.stop()
        self.tmpdir.cleanup()

    def test_health_and_openapi(self) -> None:
        resp = self.client.get("/api/v1/health")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["status"], "ok")

        openapi_resp = self.client.get("/openapi.json")
        self.assertEqual(openapi_resp.status_code, 200)
        self.assertIn("paths", openapi_resp.json())

    def test_slugify_turkish(self) -> None:
        self.assertEqual(
            slugify("Startup TR Ön Başvuru — İleri Öğrenme!"),
            "startup-tr-on-basvuru-ileri-ogrenme",
        )

    def test_sanitize_and_inject_tracking(self) -> None:
        raw_html = (
            "<!DOCTYPE html><html><head>"
            '<script src="https://cdn.tailwindcss.com"></script>'
            "<script>alert(1)</script>"
            "</head><body>"
            '<a href="https://example.com/buy" onclick="evil()">Buy</a>'
            '<a href="javascript:alert(2)">Bad</a>'
            "</body></html>"
        )
        req = GenerateLandingPageRequest(
            product_name="Test Product",
            product_description="Automated marketing landing page test product.",
            cta_links=[CtaLinkItem(label="Buy", url="https://example.com/buy", kind="buy")],
            product_images=[ProductImageItem(url="https://example.com/pic.png", caption="Dashboard")],
            tracking=TrackingConfig(
                campaign_tag="t1",
                utm_source="li",
                assigned_rep="emir",
            ),
        )
        out = sanitize_and_inject_tracking(
            raw_html=raw_html,
            slug="test-product",
            req=req,
            api_base_url="https://agent.example.com",
        )

        self.assertNotIn("alert(1)", out)
        self.assertIn("https://cdn.tailwindcss.com", out)
        self.assertNotIn("onclick=", out)
        self.assertNotIn("javascript:alert(2)", out)
        self.assertIn('href="#"', out)
        self.assertIn("utm_source=li", out)
        self.assertIn("tag=t1", out)
        self.assertIn("ref=emir", out)
        self.assertIn('data-pc-gallery="true"', out)
        self.assertIn("https://example.com/pic.png", out)
        self.assertIn('data-pc-tracking="true"', out)

    def test_versioning_after_rollback(self) -> None:
        req = GenerateLandingPageRequest(
            product_name="Rollback Test",
            product_description="Testing safe version increments after rollback.",
            primary_cta_url="https://example.com/start",
        )
        dna = BrandDNA()
        p1 = self.test_store.save_page("rollback-test", req, dna, {}, "<html><body>v1</body></html>", note="v1")
        p2 = self.test_store.save_page("rollback-test", req, dna, {}, "<html><body>v2</body></html>", note="v2")
        self.assertEqual(p1["version"], 1)
        self.assertEqual(p2["version"], 2)

        activated = self.test_store.activate_version("rollback-test", 1)
        self.assertIsNotNone(activated)
        self.assertEqual(activated["current_version"], 1)

        p3 = self.test_store.save_page("rollback-test", req, dna, {}, "<html><body>v3</body></html>", note="v3")
        self.assertEqual(p3["version"], 3)

    def test_auth_guard(self) -> None:
        settings.agent_api_key = "secret-test"
        unauth_resp = self.client.get("/api/v1/landing-pages")
        self.assertEqual(unauth_resp.status_code, 401)

        auth_resp = self.client.get(
            "/api/v1/landing-pages",
            headers={"Authorization": "Bearer secret-test"},
        )
        self.assertEqual(auth_resp.status_code, 200)

    def test_marketplace_adapter_onetime_ignores_hourly_default(self) -> None:
        payload = MarketplaceGenerateRequest(
            product=MarketplaceProduct.model_validate(
                {
                    "id": 42,
                    "uuid": "5c2714a5-f361-49b5-b1f1-fc44fb7dde2c",
                    "name": "Rack-GPU Pro 128GB 4U AI Workstation",
                    "slug": "rack-gpu-pro-128gb",
                    "description": "On-prem LLM inference workstation.",
                    "content": "4x R9700 GPUs. Source: https://rackgpu.com. 2 years warranty.",
                    "highlights": ["128 GB VRAM", "ROCm 10.0 + vLLM"],
                    "product_type": "onetime",
                    "subscription_type": "hourly",
                    "is_service": False,
                    "is_public": True,
                    "tags": ["gpu", "ai", "4u"],
                    "created_at": "2026-12-16T10:00:00Z",
                    "payment_gateway_mappings": {"stripe": "price_123"},
                }
            ),
            market_name="PlusClouds OEM Datacenter Marketplace",
            thumbnail_url="https://rackgpu.com/images/home/top-pro-128gb.webp",
            media=[
                MarketplaceMediaItem(url="https://rackgpu.com/images/home/top-pro-128gb.webp", caption="Dup"),
                MarketplaceMediaItem(url="https://rackgpu.com/images/home/side.webp", caption="Side view"),
            ],
            plans=[
                MarketplacePlanItem(name="Pro 128GB", sku="RGPU-PRO-128", price=21750, currency="USD"),
                MarketplacePlanItem(name="Hidden Internal", sku="INT-1", price=1, currency="USD", is_public=False),
            ],
            language="en",
        )
        req = map_marketplace_to_request(payload)
        self.assertEqual(req.product_name, "Rack-GPU Pro 128GB 4U AI Workstation")
        self.assertEqual(req.slug, "rack-gpu-pro-128gb")
        self.assertEqual(req.reference_url, "https://rackgpu.com")
        self.assertEqual(len(req.product_images), 2)
        self.assertTrue(req.tracking.campaign_tag.startswith("mp_"))
        self.assertEqual(req.cta_links[0].label, "Pro 128GB")
        self.assertIn("21,750 USD", req.cta_links[0].price_note)
        self.assertIn("one-time", req.cta_links[0].price_note)
        self.assertNotIn("hourly", req.cta_links[0].price_note)
        self.assertIn("RGPU-PRO-128", req.product_description)
        self.assertNotIn("Hidden Internal", req.product_description)

    def test_marketplace_adapter_recurring_and_policies(self) -> None:
        payload = MarketplaceGenerateRequest(
            product=MarketplaceProduct(
                name="Managed Postgres Cluster",
                sales_pitch="High-availability managed database on PlusClouds.",
                product_type="subscription",
                subscription_type="monthly",
                is_service=True,
                refund_policy="14-day refund window.",
                eula="Standard PlusClouds SLA.",
                plans=[MarketplacePlanItem(name="Starter", price=49.5, currency="EUR")],
            ),
            public_url="https://plusclouds.com/marketplace/postgres",
        )
        req = map_marketplace_to_request(payload)
        self.assertEqual(req.cta_links[0].kind, "signup")
        self.assertEqual(req.cta_links[0].price_note, "49.50 EUR / monthly")
        self.assertIn("14-day refund window.", req.product_description)
        self.assertIn("Standard PlusClouds SLA.", req.product_description)

    def test_brand_analyzer_unwraps_nextjs_image(self) -> None:
        html = (
            "<html><body><header>"
            '<img src="/_next/image?url=%2Fbrand%2Freddit-logo.png&w=256&q=75" alt="Reddit logo" />'
            '<img src="/_next/image?url=%2Fbrand%2Frackgpu-logo.png&w=3840" alt="RackGPU logo" />'
            "</header></body></html>"
        )
        soup = BeautifulSoup(html, "lxml")
        self.assertEqual(_pick_logo(soup, "https://rackgpu.com"), "https://rackgpu.com/brand/rackgpu-logo.png")


if __name__ == "__main__":
    unittest.main()
