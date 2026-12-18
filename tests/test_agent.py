import tempfile
import unittest
from pathlib import Path
from unittest.mock import PropertyMock, patch

from fastapi.testclient import TestClient

import app.main as main_mod
import app.services.storage as storage_mod
from app.config import Settings, settings
from app.schemas import BrandDNA, CtaLinkItem, GenerateLandingPageRequest, ProductImageItem, TrackingConfig
from app.services.html_postprocess import sanitize_and_inject_tracking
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


if __name__ == "__main__":
    unittest.main()
