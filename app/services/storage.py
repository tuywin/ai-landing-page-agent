import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from app.config import settings
from app.schemas import BrandDNA, GenerateLandingPageRequest, PageVersionSummary, TrackingEventRequest


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")


class PageStore:
    def __init__(self, db_path: Path | None = None):
        self.db_path = db_path or settings.db_path
        self._html_cache: dict[str, str] = {}
        self._init_db()

    def _conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with self._conn() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS pages (
                    slug TEXT PRIMARY KEY,
                    product_name TEXT NOT NULL,
                    current_version INTEGER NOT NULL DEFAULT 1,
                    request_json TEXT NOT NULL,
                    brand_dna_json TEXT NOT NULL,
                    plan_json TEXT NOT NULL,
                    campaign_tag TEXT DEFAULT '',
                    assigned_rep TEXT DEFAULT '',
                    webhook_url TEXT DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS page_versions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    slug TEXT NOT NULL,
                    version INTEGER NOT NULL,
                    html_path TEXT NOT NULL,
                    note TEXT DEFAULT '',
                    created_at TEXT NOT NULL,
                    UNIQUE(slug, version)
                );

                CREATE TABLE IF NOT EXISTS events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    slug TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    campaign_tag TEXT DEFAULT '',
                    utm_source TEXT DEFAULT '',
                    utm_medium TEXT DEFAULT '',
                    utm_campaign TEXT DEFAULT '',
                    ref TEXT DEFAULT '',
                    cta_label TEXT DEFAULT '',
                    target_url TEXT DEFAULT '',
                    lead_name TEXT DEFAULT '',
                    lead_email TEXT DEFAULT '',
                    lead_phone TEXT DEFAULT '',
                    lead_company TEXT DEFAULT '',
                    lead_note TEXT DEFAULT '',
                    created_at TEXT NOT NULL
                );
                """
            )

    def _write_html_file(self, slug: str, version: int, html: str) -> Path:
        page_dir = settings.pages_dir / slug
        page_dir.mkdir(parents=True, exist_ok=True)
        html_path = page_dir / f"v{version}.html"
        html_path.write_text(html, encoding="utf-8")
        return html_path

    def save_page(
        self,
        slug: str,
        req: GenerateLandingPageRequest,
        brand_dna: BrandDNA,
        plan_summary: dict,
        html: str,
        note: str = "Initial generation",
    ) -> dict:
        now = _now_iso()
        with self._conn() as conn:
            row = conn.execute("SELECT created_at FROM pages WHERE slug = ?", (slug,)).fetchone()
            max_row = conn.execute(
                "SELECT COALESCE(MAX(version), 0) AS max_ver FROM page_versions WHERE slug = ?", (slug,)
            ).fetchone()
            version = int(max_row["max_ver"]) + 1
            created_at = row["created_at"] if row else now

            html_path = self._write_html_file(slug, version, html)

            conn.execute(
                """
                INSERT INTO pages (
                    slug, product_name, current_version, request_json, brand_dna_json,
                    plan_json, campaign_tag, assigned_rep, webhook_url, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(slug) DO UPDATE SET
                    product_name = excluded.product_name,
                    current_version = excluded.current_version,
                    request_json = excluded.request_json,
                    brand_dna_json = excluded.brand_dna_json,
                    plan_json = excluded.plan_json,
                    campaign_tag = excluded.campaign_tag,
                    assigned_rep = excluded.assigned_rep,
                    webhook_url = excluded.webhook_url,
                    updated_at = excluded.updated_at
                """,
                (
                    slug,
                    req.product_name,
                    version,
                    req.model_dump_json(),
                    brand_dna.model_dump_json(),
                    json.dumps(plan_summary, ensure_ascii=False),
                    req.tracking.campaign_tag,
                    req.tracking.assigned_rep,
                    req.tracking.webhook_url,
                    created_at,
                    now,
                ),
            )
            conn.execute(
                "INSERT INTO page_versions (slug, version, html_path, note, created_at) VALUES (?, ?, ?, ?, ?)",
                (slug, version, str(html_path), note, now),
            )

        # Cache update / invalidation for this slug
        self._html_cache[slug] = html
        return self.get_page(slug)

    def get_page(self, slug: str, version: int | None = None) -> dict | None:
        with self._conn() as conn:
            row = conn.execute("SELECT * FROM pages WHERE slug = ?", (slug,)).fetchone()
            if not row:
                return None

            target_ver = version or int(row["current_version"])
            ver_row = conn.execute(
                "SELECT * FROM page_versions WHERE slug = ? AND version = ?", (slug, target_ver)
            ).fetchone()
            if not ver_row:
                return None

            html_path = Path(ver_row["html_path"])
            html = html_path.read_text(encoding="utf-8") if html_path.exists() else ""

            versions_rows = conn.execute(
                "SELECT version, created_at, note FROM page_versions WHERE slug = ? ORDER BY version DESC",
                (slug,),
            ).fetchall()

        versions = [
            PageVersionSummary(version=int(v["version"]), created_at=v["created_at"], note=v["note"] or "")
            for v in versions_rows
        ]
        return {
            "slug": row["slug"],
            "product_name": row["product_name"],
            "version": target_ver,
            "current_version": int(row["current_version"]),
            "request": GenerateLandingPageRequest.model_validate_json(row["request_json"]),
            "brand_dna": BrandDNA.model_validate_json(row["brand_dna_json"]),
            "plan_summary": json.loads(row["plan_json"]),
            "campaign_tag": row["campaign_tag"] or "",
            "assigned_rep": row["assigned_rep"] or "",
            "webhook_url": row["webhook_url"] or "",
            "html": html,
            "versions": versions,
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    def get_cached_html(self, slug: str) -> tuple[str | None, bool]:
        if slug in self._html_cache:
            return self._html_cache[slug], True
        page = self.get_page(slug)
        if not page:
            return None, False
        self._html_cache[slug] = page["html"]
        return page["html"], False

    def activate_version(self, slug: str, version: int) -> dict | None:
        page = self.get_page(slug, version=version)
        if not page:
            return None
        now = _now_iso()
        with self._conn() as conn:
            conn.execute(
                "UPDATE pages SET current_version = ?, updated_at = ? WHERE slug = ?",
                (version, now, slug),
            )
        self._html_cache[slug] = page["html"]
        return self.get_page(slug)

    def delete_page(self, slug: str) -> bool:
        with self._conn() as conn:
            row = conn.execute("SELECT slug FROM pages WHERE slug = ?", (slug,)).fetchone()
            if not row:
                return False
            conn.execute("DELETE FROM page_versions WHERE slug = ?", (slug,))
            conn.execute("DELETE FROM events WHERE slug = ?", (slug,))
            conn.execute("DELETE FROM pages WHERE slug = ?", (slug,))
        self._html_cache.pop(slug, None)
        page_dir = settings.pages_dir / slug
        if page_dir.exists():
            for f in page_dir.glob("*"):
                f.unlink(missing_ok=True)
            try:
                page_dir.rmdir()
            except OSError:
                pass
        return True

    def list_pages(self) -> list[dict]:
        with self._conn() as conn:
            rows = conn.execute(
                """
                SELECT p.slug, p.product_name, p.current_version, p.campaign_tag, p.assigned_rep, p.updated_at,
                       (SELECT COUNT(*) FROM events e WHERE e.slug = p.slug AND e.event_type = 'pageview') AS pageviews,
                       (SELECT COUNT(*) FROM events e WHERE e.slug = p.slug AND e.event_type IN ('cta_click', 'whatsapp_click')) AS clicks,
                       (SELECT COUNT(*) FROM events e WHERE e.slug = p.slug AND e.event_type = 'form_submit') AS leads
                FROM pages p
                ORDER BY p.updated_at DESC
                """
            ).fetchall()
        return [dict(r) for r in rows]

    def log_event(self, ev: TrackingEventRequest) -> dict:
        now = _now_iso()
        with self._conn() as conn:
            cur = conn.execute(
                """
                INSERT INTO events (
                    slug, event_type, campaign_tag, utm_source, utm_medium, utm_campaign,
                    ref, cta_label, target_url, lead_name, lead_email, lead_phone, lead_company, lead_note, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    ev.slug,
                    ev.event_type,
                    ev.campaign_tag,
                    ev.utm_source,
                    ev.utm_medium,
                    ev.utm_campaign,
                    ev.ref,
                    ev.cta_label,
                    ev.target_url,
                    ev.lead_name,
                    ev.lead_email,
                    ev.lead_phone,
                    ev.lead_company,
                    ev.lead_note,
                    now,
                ),
            )
            ev_id = cur.lastrowid
        return {"id": ev_id, "created_at": now, **ev.model_dump()}

    def get_stats(self, slug: str) -> dict:
        with self._conn() as conn:
            counts_rows = conn.execute(
                "SELECT event_type, COUNT(*) as cnt FROM events WHERE slug = ? GROUP BY event_type",
                (slug,),
            ).fetchall()
            recent_rows = conn.execute(
                "SELECT * FROM events WHERE slug = ? ORDER BY id DESC LIMIT 30",
                (slug,),
            ).fetchall()
            leads_rows = conn.execute(
                "SELECT * FROM events WHERE slug = ? AND event_type = 'form_submit' ORDER BY id DESC LIMIT 50",
                (slug,),
            ).fetchall()

        counts = {r["event_type"]: int(r["cnt"]) for r in counts_rows}
        return {
            "slug": slug,
            "pageviews": counts.get("pageview", 0),
            "cta_clicks": counts.get("cta_click", 0),
            "whatsapp_clicks": counts.get("whatsapp_click", 0),
            "form_submits": counts.get("form_submit", 0),
            "leads": [dict(r) for r in leads_rows],
            "recent_events": [dict(r) for r in recent_rows],
        }


store = PageStore()
