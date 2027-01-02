"""Private SQLite WAL storage and starter seed for Rocko Web Studio."""

from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import sqlite3
import threading
import time
from typing import Any, Iterator
import uuid

_DB_INIT_LOCK = threading.RLock()

DEFAULT_DB_FILENAME = "app.sqlite3"
MAX_ACTIVITY_ENTRIES = 40
VALID_SECTION_KINDS = (
    "hero",
    "features_bento",
    "metrics",
    "pricing",
    "faq",
    "docs_split",
    "changelog",
    "cta",
    "footer",
)
VALID_ASSET_ROLES = ("hero", "og", "icon", "diagram", "gallery", "avatar", "other")
VALID_VIEWPORTS = (375, 768, 1440)
SLUG_PATTERN = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
SITE_ID_PATTERN = re.compile(r"^[a-z0-9][a-z0-9-]{1,63}$")

THEME_PRESETS: dict[str, dict[str, Any]] = {
    "blueprint-slate": {
        "surface": "#0C0E13",
        "panel": "#141821",
        "inset": "#080A0E",
        "ink": "#F3F5FA",
        "muted": "#9AA4B8",
        "accent": "#4F46E5",
        "accent_ink": "#FFFFFF",
        "border": "#242B3D",
        "focus_ring": "#818CF8",
        "radius_sm": 6,
        "radius_md": 10,
        "radius_lg": 14,
        "space_unit": 8,
        "font_scale": 1.25,
    },
    "editorial-paper": {
        "surface": "#FAF8F4",
        "panel": "#FFFFFF",
        "inset": "#F1EEE7",
        "ink": "#18181B",
        "muted": "#52525B",
        "accent": "#1D4ED8",
        "accent_ink": "#FFFFFF",
        "border": "#DCD8CE",
        "focus_ring": "#1D4ED8",
        "radius_sm": 4,
        "radius_md": 8,
        "radius_lg": 12,
        "space_unit": 8,
        "font_scale": 1.25,
    },
    "terminal-moss": {
        "surface": "#0B100E",
        "panel": "#121A17",
        "inset": "#070B09",
        "ink": "#EDF5F0",
        "muted": "#96ABA0",
        "accent": "#047857",
        "accent_ink": "#FFFFFF",
        "border": "#1F2E28",
        "focus_ring": "#34D399",
        "radius_sm": 4,
        "radius_md": 8,
        "radius_lg": 12,
        "space_unit": 8,
        "font_scale": 1.2,
    },
    "studio-sand": {
        "surface": "#F5F2EB",
        "panel": "#FFFEFB",
        "inset": "#EAE4D8",
        "ink": "#1C1917",
        "muted": "#57534E",
        "accent": "#B45309",
        "accent_ink": "#FFFFFF",
        "border": "#D6CFC0",
        "focus_ring": "#92400E",
        "radius_sm": 6,
        "radius_md": 12,
        "radius_lg": 16,
        "space_unit": 8,
        "font_scale": 1.25,
    },
}

BUILTIN_PRESETS: tuple[dict[str, Any], ...] = (
    {
        "id": "preset-hero-launch",
        "name": "Product Launch Hero",
        "kind": "hero",
        "category": "Landing",
        "description": "High-contrast hero banner with eyebrow badge, headline, concise lead, and primary action.",
        "template": {
            "eyebrow": "RELEASE 1.0",
            "heading": "Ship Fast Static Sites With Built-In Quality Gates",
            "subheading": "Compose semantic pages, tune accessible design tokens, and export clean HTML5 bundles with zero runtime bloat.",
            "body": "",
            "cta_label": "Read Launch Guide",
            "cta_href": "docs.html",
            "items": [
                {"title": "Zero CDN Dependencies", "description": "Self-contained HTML5 and CSS.", "badge": "Offline"},
                {"title": "WCAG 2.2 Verified", "description": "Real relative-luminance checks.", "badge": "AA/AAA"},
            ],
        },
    },
    {
        "id": "preset-features-bento",
        "name": "Four-Card Bento Grid",
        "kind": "features_bento",
        "category": "Features",
        "description": "Balanced four-tile architectural capability grid.",
        "template": {
            "eyebrow": "CAPABILITIES",
            "heading": "Everything Required for Production Static Sites",
            "subheading": "Structured content blocks compiled to clean, accessible markup.",
            "body": "",
            "cta_label": "",
            "cta_href": "",
            "items": [
                {"title": "Semantic Tokens", "description": "Single-source CSS variables with live contrast ratios.", "badge": "Tokens"},
                {"title": "SEO Checklist", "description": "Title, meta, canonical, OpenGraph, and sitemap checks.", "badge": "SEO"},
                {"title": "Snapshot Diffs", "description": "Track every page, section, and token change.", "badge": "History"},
                {"title": "Clean Export", "description": "Escaped HTML5, stylesheet, sitemap.xml, and robots.txt.", "badge": "Export"},
            ],
        },
    },
    {
        "id": "preset-metrics-strip",
        "name": "Quantitative Metrics Strip",
        "kind": "metrics",
        "category": "Proof",
        "description": "Tabular numeric proof band highlighting core system benchmarks.",
        "template": {
            "eyebrow": "BY THE NUMBERS",
            "heading": "Measured Performance & Compliance",
            "subheading": "Deterministic builds with verifiable budgets.",
            "body": "",
            "cta_label": "",
            "cta_href": "",
            "items": [
                {"title": "External Scripts", "value": "0", "description": "Zero third-party trackers or CDN calls"},
                {"title": "Contrast Target", "value": "4.5:1+", "description": "WCAG 2.2 AA verified text pairs"},
                {"title": "Export Latency", "value": "< 50ms", "description": "Instant multi-page static compilation"},
                {"title": "HTML Validation", "value": "100%", "description": "Semantic landmarks and escaped markup"},
            ],
        },
    },
    {
        "id": "preset-pricing-tiers",
        "name": "Three-Tier Pricing Table",
        "kind": "pricing",
        "category": "Conversion",
        "description": "Clear transparent pricing tiers with structured feature summaries.",
        "template": {
            "eyebrow": "PLANS",
            "heading": "Simple, Predictable Packaging",
            "subheading": "Start locally for free and scale static deployments anywhere.",
            "body": "",
            "cta_label": "Compare Specifications",
            "cta_href": "docs.html",
            "items": [
                {"title": "Local Studio", "value": "$0", "badge": "MIT", "description": "Unlimited local static sites, audits, and exports."},
                {"title": "Team Workspace", "value": "$29/mo", "badge": "Popular", "description": "Shared component presets, snapshot history, and review gates."},
                {"title": "Enterprise Self-Host", "value": "Custom", "badge": "Air-Gapped", "description": "Offline portable distribution and custom policy checks."},
            ],
        },
    },
    {
        "id": "preset-faq-accordion",
        "name": "Technical FAQ Stack",
        "kind": "faq",
        "category": "Documentation",
        "description": "Accessible question-and-answer disclosures using native details/summary elements.",
        "template": {
            "eyebrow": "QUESTIONS",
            "heading": "Frequently Asked Questions",
            "subheading": "Direct answers about architecture, accessibility, and static hosting.",
            "body": "",
            "cta_label": "",
            "cta_href": "",
            "items": [
                {"title": "Does the exported site require JavaScript?", "description": "No. Every exported page renders as pure semantic HTML5 and CSS."},
                {"title": "How are contrast scores calculated?", "description": "Using the exact WCAG 2.2 relative luminance formula on linearized sRGB channels."},
            ],
        },
    },
    {
        "id": "preset-cta-banner",
        "name": "Focused Closing CTA",
        "kind": "cta",
        "category": "Conversion",
        "description": "High-contrast call-to-action panel for page endings.",
        "template": {
            "eyebrow": "READY TO SHIP",
            "heading": "Export Your Verified Static Site Bundle",
            "subheading": "Generate clean HTML5, CSS, sitemap.xml, and robots.txt in one deterministic pass.",
            "body": "",
            "cta_label": "Inspect Export Documentation",
            "cta_href": "docs.html",
            "items": [],
        },
    },
    {
        "id": "preset-footer-clean",
        "name": "Minimal Semantic Footer",
        "kind": "footer",
        "category": "Navigation",
        "description": "Clean semantic footer with copyright notice and internal navigation links.",
        "template": {
            "eyebrow": "",
            "heading": "Rocko Web Studio",
            "subheading": "Local-first static web workbench built for speed and accessibility.",
            "body": "Published as zero-dependency HTML5 + CSS.",
            "cta_label": "",
            "cta_href": "",
            "items": [
                {"title": "Home", "href": "index.html", "description": "Product overview"},
                {"title": "Documentation", "href": "docs.html", "description": "Architecture & guides"},
            ],
        },
    },
)


ANSI_ESCAPE_RE = re.compile(r"\x1b(?:\[[0-9;?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\)|[@-Z\\-_])")
CONTROL_CHAR_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def sanitize_text_for_log(text: Any) -> str:
    """Strip ANSI escape sequences and non-printable control characters from log/error text."""
    cleaned = ANSI_ESCAPE_RE.sub("", str(text or ""))
    return CONTROL_CHAR_RE.sub("", cleaned)


class StudioError(Exception):
    """Typed application error serialized into closed tool output envelopes."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        status: int = 400,
        details: dict[str, Any] | None = None,
    ) -> None:
        clean_message = sanitize_text_for_log(message)
        super().__init__(clean_message)
        self.code = sanitize_text_for_log(code)
        self.message = clean_message
        self.status = int(status)
        self.details = dict(details) if details else {}

    def to_response(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "ok": False,
            "error": {
                "code": self.code,
                "message": sanitize_text_for_log(self.message),
            },
        }
        if "current_revision" in self.details and isinstance(self.details["current_revision"], int):
            payload["current_revision"] = self.details["current_revision"]
        return payload


def utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def resolve_data_dir(data_dir: str | Path | None = None) -> Path:
    if data_dir is not None and str(data_dir).strip():
        target = Path(str(data_dir)).expanduser().resolve()
    else:
        env_db = os.environ.get("ROCKO_APP_DB_PATH", "").strip()
        if env_db:
            target = Path(env_db).expanduser().resolve().parent
        else:
            app_root = Path(__file__).resolve().parent.parent
            target = (app_root / "data").resolve()
    target.mkdir(parents=True, exist_ok=True)
    return target


def db_path_for(data_dir: str | Path | None = None) -> Path:
    return resolve_data_dir(data_dir) / DEFAULT_DB_FILENAME


def _apply_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS studio_meta (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS sites (
            id TEXT PRIMARY KEY,
            title TEXT NOT NULL,
            base_url TEXT NOT NULL,
            description TEXT NOT NULL,
            theme_preset TEXT NOT NULL,
            tokens_json TEXT NOT NULL,
            revision INTEGER NOT NULL DEFAULT 1,
            last_audit_score INTEGER,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS pages (
            id TEXT PRIMARY KEY,
            site_id TEXT NOT NULL REFERENCES sites(id) ON DELETE CASCADE,
            slug TEXT NOT NULL,
            title TEXT NOT NULL,
            meta_description TEXT NOT NULL DEFAULT '',
            og_image TEXT NOT NULL DEFAULT '',
            canonical_path TEXT NOT NULL DEFAULT '/',
            sort_order INTEGER NOT NULL DEFAULT 0,
            updated_at TEXT NOT NULL,
            UNIQUE(site_id, slug)
        );

        CREATE TABLE IF NOT EXISTS sections (
            id TEXT PRIMARY KEY,
            site_id TEXT NOT NULL REFERENCES sites(id) ON DELETE CASCADE,
            page_id TEXT NOT NULL REFERENCES pages(id) ON DELETE CASCADE,
            kind TEXT NOT NULL,
            eyebrow TEXT NOT NULL DEFAULT '',
            heading TEXT NOT NULL DEFAULT '',
            subheading TEXT NOT NULL DEFAULT '',
            body TEXT NOT NULL DEFAULT '',
            cta_label TEXT NOT NULL DEFAULT '',
            cta_href TEXT NOT NULL DEFAULT '',
            items_json TEXT NOT NULL DEFAULT '[]',
            sort_order INTEGER NOT NULL DEFAULT 0,
            visible INTEGER NOT NULL DEFAULT 1,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS assets (
            id TEXT PRIMARY KEY,
            site_id TEXT NOT NULL REFERENCES sites(id) ON DELETE CASCADE,
            path TEXT NOT NULL,
            alt TEXT NOT NULL DEFAULT '',
            width INTEGER NOT NULL DEFAULT 0,
            height INTEGER NOT NULL DEFAULT 0,
            role TEXT NOT NULL DEFAULT 'other',
            updated_at TEXT NOT NULL,
            UNIQUE(site_id, path)
        );

        CREATE TABLE IF NOT EXISTS components (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            kind TEXT NOT NULL,
            category TEXT NOT NULL DEFAULT 'Custom',
            description TEXT NOT NULL DEFAULT '',
            builtin INTEGER NOT NULL DEFAULT 0,
            template_json TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS snapshots (
            id TEXT PRIMARY KEY,
            site_id TEXT NOT NULL REFERENCES sites(id) ON DELETE CASCADE,
            name TEXT NOT NULL,
            note TEXT NOT NULL DEFAULT '',
            site_revision INTEGER NOT NULL,
            payload_json TEXT NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE(site_id, name)
        );

        CREATE TABLE IF NOT EXISTS session_state (
            id INTEGER PRIMARY KEY CHECK(id = 1),
            revision INTEGER NOT NULL DEFAULT 1,
            active_site_id TEXT NOT NULL DEFAULT '',
            active_page_slug TEXT NOT NULL DEFAULT 'index',
            viewport_px INTEGER NOT NULL DEFAULT 1440,
            actor TEXT NOT NULL DEFAULT 'system',
            activity_json TEXT NOT NULL DEFAULT '[]',
            updated_at TEXT NOT NULL
        );
        """
    )


def _seed_builtin_components(conn: sqlite3.Connection, now: str) -> None:
    for preset in BUILTIN_PRESETS:
        conn.execute(
            """
            INSERT OR IGNORE INTO components
                (id, name, kind, category, description, builtin, template_json, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, 1, ?, ?, ?)
            """,
            (
                preset["id"],
                preset["name"],
                preset["kind"],
                preset["category"],
                preset["description"],
                json.dumps(preset["template"], separators=(",", ":"), ensure_ascii=False),
                now,
                now,
            ),
        )


def _seed_starter_site(conn: sqlite3.Connection) -> None:
    already = conn.execute(
        "SELECT value FROM studio_meta WHERE key = 'seeded_v1'"
    ).fetchone()
    now = utc_now()
    _seed_builtin_components(conn, now)

    if already is not None:
        # Ensure session_state row exists even if DB was partially initialized.
        row = conn.execute("SELECT id FROM session_state WHERE id = 1").fetchone()
        if row is None:
            conn.execute(
                """
                INSERT INTO session_state (id, revision, active_site_id, active_page_slug, viewport_px, actor, activity_json, updated_at)
                VALUES (1, 1, '', 'index', 1440, 'system', '[]', ?)
                """,
                (now,),
            )
        return

    site_id = "agent-rocko-launch"
    tokens = dict(THEME_PRESETS["blueprint-slate"])

    conn.execute(
        """
        INSERT INTO sites
            (id, title, base_url, description, theme_preset, tokens_json, revision, last_audit_score, created_at, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, 1, 98, ?, ?)
        """,
        (
            site_id,
            "Agent Rocko Product Launch Site",
            "https://agentrocko.dev",
            "Local-first multi-agent studio with isolated Rocko Apps, Canvas workbench, and deterministic static tooling.",
            "blueprint-slate",
            json.dumps(tokens, separators=(",", ":"), ensure_ascii=False),
            now,
            now,
        ),
    )

    home_page_id = "page-launch-home"
    docs_page_id = "page-launch-docs"

    conn.execute(
        """
        INSERT INTO pages
            (id, site_id, slug, title, meta_description, og_image, canonical_path, sort_order, updated_at)
        VALUES
            (?, ?, 'index', 'Agent Rocko — Local-First Multi-Agent Studio',
             'Build, test, and ship isolated Rocko Apps with deterministic Python tools, strict-CSP Canvas UIs, and zero cloud lock-in.',
             'assets/og-launch.png', '/', 0, ?),
            (?, ?, 'docs', 'Architecture Docs — Agent Rocko App Platform',
             'Complete engineering reference for rocko-app.json closed schemas, SQLite WAL storage, WCAG contrast audits, and static export.',
             'assets/og-docs.png', '/docs.html', 1, ?)
        """,
        (home_page_id, site_id, now, docs_page_id, site_id, now),
    )

    starter_sections = [
        (
            "sec-home-hero",
            site_id,
            home_page_id,
            "hero",
            "ROCKO APPS V1.5",
            "Build Local-First Agent Apps Without Bloat",
            "Isolated pure-Python backends, strict-CSP Canvas workbenches, and deterministic contracts that run cleanly offline.",
            "Rocko Web Studio compiles semantic sections and verified design tokens into portable static sites with zero third-party scripts.",
            "Read Architecture Docs",
            "docs.html",
            [
                {"title": "Zero External CDNs", "description": "Self-contained HTML5 and CSS output.", "badge": "Offline"},
                {"title": "WCAG 2.2 Luminance", "description": "Real sRGB contrast auditing on every token.", "badge": "AA/AAA"},
            ],
            0,
            1,
            now,
        ),
        (
            "sec-home-bento",
            site_id,
            home_page_id,
            "features_bento",
            "WORKBENCH ARCHITECTURE",
            "Designed for Human + Agent Co-Drive",
            "Every mutation uses optimistic revision checks and shared session state so designers and agents never overwrite each other.",
            "",
            "",
            "",
            [
                {
                    "title": "Closed Tool Schemas",
                    "description": "Every input and output contract is strictly validated under 8 KiB with additionalProperties disabled.",
                    "badge": "Contract",
                },
                {
                    "title": "Live WCAG Contrast Engine",
                    "description": "Compute real relative luminance ratios for ink, panel, button accent, and focus ring tokens.",
                    "badge": "WCAG 2.2",
                },
                {
                    "title": "SEO & Sitemap Audits",
                    "description": "Inspect title lengths, meta descriptions, heading hierarchy, canonical URLs, and image alt coverage.",
                    "badge": "SEO",
                },
                {
                    "title": "Snapshot Diff Ledger",
                    "description": "Freeze named milestones and diff added, removed, or modified pages, sections, and design tokens.",
                    "badge": "Diffs",
                },
            ],
            1,
            1,
            now,
        ),
        (
            "sec-home-metrics",
            site_id,
            home_page_id,
            "metrics",
            "ENGINEERED GUARANTEES",
            "Zero-Bloat Portable Performance",
            "Every output bundle is XSS-escaped, dependency-free, and ready for instant static hosting.",
            "",
            "",
            "",
            [
                {"title": "Runtime Dependencies", "value": "0", "description": "Pure Python stdlib + vanilla HTML/CSS/JS"},
                {"title": "Host Sync Budget", "value": "36 KiB", "description": "Bounded JSON responses under 40 KiB cap"},
                {"title": "Responsive Breakpoints", "value": "375 / 768 / 1440", "description": "Mobile, tablet, and desktop artboard rulers"},
                {"title": "Contrast Standard", "value": "WCAG 2.2", "description": "Automated AA/AAA luminance verification"},
            ],
            2,
            1,
            now,
        ),
        (
            "sec-docs-split",
            site_id,
            docs_page_id,
            "docs_split",
            "TECHNICAL REFERENCE",
            "Static Site Pipeline & Manifest Contracts",
            "How Rocko Web Studio structures pages, enforces accessibility invariants, and exports static bundles.",
            "All pages share a single semantic token palette compiled into CSS custom properties with accessible focus rings and reduced-motion safeguards.",
            "Return to Launch Overview",
            "index.html",
            [
                {
                    "title": "1. Semantic Content Model",
                    "description": "Pages own ordered typed sections (hero, features_bento, metrics, pricing, faq, docs_split, changelog, cta, footer) stored in private SQLite WAL.",
                    "badge": "Storage",
                },
                {
                    "title": "2. Optimistic Revision Guards",
                    "description": "Pass expected_revision on edits so concurrent human and agent changes trigger structured revision_conflict responses instead of silent overwrites.",
                    "badge": "Co-Drive",
                },
                {
                    "title": "3. Safe Static Bundle Export",
                    "description": "Outputs escaped HTML5 files, styles.css, sitemap.xml, and robots.txt while blocking path traversal and C: drive writes.",
                    "badge": "Export",
                },
            ],
            0,
            1,
            now,
        ),
        (
            "sec-docs-faq",
            site_id,
            docs_page_id,
            "faq",
            "COMMON QUESTIONS",
            "Architecture & Deployment FAQ",
            "Answers for teams shipping static sites with Agent Rocko.",
            "",
            "",
            "",
            [
                {
                    "title": "Why zero external CDNs in exported HTML?",
                    "description": "Zero-CDN static output loads reliably offline, avoids supply-chain drift, and keeps strict Content Security Policies effortless.",
                },
                {
                    "title": "How do agents and humans co-edit safely?",
                    "description": "Both read and write through the same 14 typed tools backed by SQLite WAL with optimistic expected_revision checks and shared session activity.",
                },
                {
                    "title": "What files are included in export_static_site?",
                    "description": "Every page compiles to a standalone HTML5 file alongside styles.css, sitemap.xml, and robots.txt.",
                },
            ],
            1,
            1,
            now,
        ),
    ]

    for row in starter_sections:
        conn.execute(
            """
            INSERT INTO sections
                (id, site_id, page_id, kind, eyebrow, heading, subheading, body, cta_label, cta_href, items_json, sort_order, visible, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                row[0],
                row[1],
                row[2],
                row[3],
                row[4],
                row[5],
                row[6],
                row[7],
                row[8],
                row[9],
                json.dumps(row[10], separators=(",", ":"), ensure_ascii=False),
                row[11],
                row[12],
                row[13],
            ),
        )

    starter_assets = [
        (
            "asset-og-launch",
            site_id,
            "assets/og-launch.png",
            "Agent Rocko Product Launch workbench interface showing responsive viewport preview and WCAG contrast badges",
            1200,
            630,
            "og",
            now,
        ),
        (
            "asset-og-docs",
            site_id,
            "assets/og-docs.png",
            "Agent Rocko Architecture documentation diagram displaying closed schema validation and static HTML5 export pipeline",
            1200,
            630,
            "og",
            now,
        ),
    ]
    for arow in starter_assets:
        conn.execute(
            """
            INSERT INTO assets (id, site_id, path, alt, width, height, role, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            arow,
        )

    initial_payload = build_site_snapshot_payload(conn, site_id)
    conn.execute(
        """
        INSERT INTO snapshots (id, site_id, name, note, site_revision, payload_json, created_at)
        VALUES (?, ?, ?, ?, 1, ?, ?)
        """,
        (
            "snap-initial-launch",
            site_id,
            "v1-initial-launch",
            "Seeded starter launch site baseline (Home + Docs, 5 sections, blueprint-slate tokens).",
            json.dumps(initial_payload, separators=(",", ":"), ensure_ascii=False),
            now,
        ),
    )

    starter_activity = [
        {
            "ts": now,
            "actor": "system",
            "tool": "seed",
            "summary": "Initialized starter site 'Agent Rocko Product Launch Site' with baseline snapshot v1-initial-launch.",
        }
    ]
    conn.execute(
        """
        INSERT OR REPLACE INTO session_state
            (id, revision, active_site_id, active_page_slug, viewport_px, actor, activity_json, updated_at)
        VALUES (1, 1, ?, 'index', 1440, 'system', ?, ?)
        """,
        (
            site_id,
            json.dumps(starter_activity, separators=(",", ":"), ensure_ascii=False),
            now,
        ),
    )
    conn.execute(
        "INSERT OR REPLACE INTO studio_meta (key, value) VALUES ('seeded_v1', '1')"
    )


@contextmanager
def connect_db(
    data_dir: str | Path | None = None,
    *,
    ensure_seed: bool = True,
    write: bool = False,
) -> Iterator[sqlite3.Connection]:
    path = db_path_for(data_dir)
    conn = sqlite3.connect(str(path), timeout=30.0, isolation_level=None)
    try:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout = 30000;")
        conn.execute("PRAGMA foreign_keys = ON;")
        with _DB_INIT_LOCK:
            mode_row = conn.execute("PRAGMA journal_mode;").fetchone()
            if not mode_row or str(mode_row[0]).lower() != "wal":
                conn.execute("PRAGMA journal_mode = WAL;")
            has_meta = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='studio_meta'"
            ).fetchone()
            if not has_meta:
                _apply_schema(conn)
            if ensure_seed and not conn.execute(
                "SELECT 1 FROM studio_meta WHERE key='seeded_v1' AND EXISTS (SELECT 1 FROM session_state WHERE id=1)"
            ).fetchone():
                conn.execute("BEGIN IMMEDIATE")
                _seed_starter_site(conn)
                conn.execute("COMMIT")
        for attempt in range(8):
            try:
                conn.execute("BEGIN IMMEDIATE" if write else "BEGIN")
                break
            except sqlite3.OperationalError as exc:
                if "locked" not in str(exc).lower() and "busy" not in str(exc).lower():
                    raise
                if attempt == 7:
                    raise
                time.sleep(0.02 * (attempt + 1))
        yield conn
        if conn.in_transaction:
            conn.execute("COMMIT")
    except Exception:
        try:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
        except Exception:
            pass
        raise
    finally:
        conn.close()


def new_id(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:10]}"


def sanitize_slug(raw: str) -> str:
    text = str(raw or "").strip().lower()
    if "/" in text or "\\" in text or ":" in text or ".." in text:
        raise StudioError("validation.invalid_slug", "Use a slug, not a file path.")
    text = re.sub(r"\.html?$", "", text)
    text = re.sub(r"[^a-z0-9-]+", "-", text).strip("-")
    if not text:
        raise StudioError("validation.invalid_slug", "Slug must contain letters or digits.")
    if not SLUG_PATTERN.fullmatch(text) or re.fullmatch(r"con|prn|aux|nul|(?:com|lpt)[0-9]", text):
        raise StudioError(
            "validation.invalid_slug",
            "Use a non-reserved page slug with up to 64 letters, digits or hyphens.",
        )
    return text


def sanitize_site_id(raw: str) -> str:
    text = str(raw or "").strip().lower()
    text = re.sub(r"[^a-z0-9-]+", "-", text).strip("-")
    if len(text) < 2:
        text = f"site-{uuid.uuid4().hex[:6]}"
    text = text[:64].rstrip("-")
    if not SITE_ID_PATTERN.fullmatch(text):
        raise StudioError(
            "validation.invalid_site_id",
            "Site ID must match ^[a-z0-9][a-z0-9-]{1,63}$.",
        )
    return text


def get_session_row(conn: sqlite3.Connection) -> dict[str, Any]:
    row = conn.execute("SELECT * FROM session_state WHERE id = 1").fetchone()
    if row is None:
        now = utc_now()
        conn.execute(
            """
            INSERT INTO session_state (id, revision, active_site_id, active_page_slug, viewport_px, actor, activity_json, updated_at)
            VALUES (1, 1, '', 'index', 1440, 'system', '[]', ?)
            """,
            (now,),
        )
        row = conn.execute("SELECT * FROM session_state WHERE id = 1").fetchone()
    activity = json.loads(row["activity_json"] or "[]")
    if not isinstance(activity, list):
        activity = []
    return {
        "revision": int(row["revision"]),
        "active_site_id": str(row["active_site_id"] or ""),
        "active_page_slug": str(row["active_page_slug"] or "index"),
        "viewport_px": int(row["viewport_px"] or 1440),
        "actor": str(row["actor"] or "system"),
        "activity": activity,
        "updated_at": str(row["updated_at"]),
    }


def append_session_activity(
    conn: sqlite3.Connection,
    *,
    actor: str,
    tool: str,
    summary: str,
    active_site_id: str | None = None,
    active_page_slug: str | None = None,
    bump_revision: bool = False,
) -> dict[str, Any]:
    state = get_session_row(conn)
    now = utc_now()
    entries = list(state["activity"])
    entries.insert(
        0,
        {
            "ts": now,
            "actor": str(actor or "user")[:64],
            "tool": str(tool)[:48],
            "summary": str(summary)[:240],
        },
    )
    entries = entries[:MAX_ACTIVITY_ENTRIES]
    new_rev = state["revision"] + 1 if bump_revision else state["revision"]
    eff_site = active_site_id if active_site_id is not None else state["active_site_id"]
    eff_page = active_page_slug if active_page_slug is not None else state["active_page_slug"]
    if active_page_slug is None and eff_site != state["active_site_id"]:
        eff_page = first_page_slug(conn, eff_site)
    conn.execute(
        """
        UPDATE session_state
        SET revision = ?, active_site_id = ?, active_page_slug = ?, actor = ?, activity_json = ?, updated_at = ?
        WHERE id = 1
        """,
        (
            new_rev,
            eff_site,
            eff_page,
            str(actor or state["actor"])[:64],
            json.dumps(entries, separators=(",", ":"), ensure_ascii=False),
            now,
        ),
    )
    return get_session_row(conn)


def first_page_slug(conn: sqlite3.Connection, site_id: str) -> str:
    row = conn.execute(
        "SELECT slug FROM pages WHERE site_id = ? ORDER BY slug = 'index' DESC, sort_order, slug LIMIT 1",
        (site_id,),
    ).fetchone()
    return row["slug"] if row else "index"


def resolve_site_id(conn: sqlite3.Connection, site_id: str | None) -> str:
    if isinstance(site_id, str) and site_id.strip():
        return site_id.strip()
    state = get_session_row(conn)
    if state["active_site_id"]:
        exists = conn.execute(
            "SELECT id FROM sites WHERE id = ?", (state["active_site_id"],)
        ).fetchone()
        if exists:
            return str(exists["id"])
    first = conn.execute("SELECT id FROM sites ORDER BY updated_at DESC LIMIT 1").fetchone()
    if first:
        return str(first["id"])
    raise StudioError("site.not_found", "No sites exist yet. Create a site with site_create first.", status=404)


def fetch_site_row(conn: sqlite3.Connection, site_id: str) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM sites WHERE id = ?", (site_id,)).fetchone()
    if row is None:
        raise StudioError("site.not_found", f"Site '{site_id}' was not found.", status=404)
    return row


def check_site_revision(site_row: sqlite3.Row, expected_revision: int | None) -> int:
    current = int(site_row["revision"])
    if expected_revision is not None and int(expected_revision) != current:
        raise StudioError(
            "apps.revision_conflict",
            f"Site revision conflict: expected {expected_revision}, current is {current}.",
            status=409,
            details={"current_revision": current},
        )
    return current


_HOST_APP_STATE_DDL = """
CREATE TABLE IF NOT EXISTS app_state (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    state_json TEXT NOT NULL,
    state_revision INTEGER NOT NULL DEFAULT 1,
    updated_at_ns INTEGER NOT NULL,
    last_actor_kind TEXT NOT NULL DEFAULT 'system',
    last_actor_id TEXT NOT NULL DEFAULT 'host',
    last_actor_label TEXT NOT NULL DEFAULT 'Host',
    last_tool TEXT NOT NULL DEFAULT ''
)
"""


def _bump_app_state_on_conn(conn: sqlite3.Connection) -> None:
    """Create host-compatible 8-column app_state if absent and bump only state_revision + updated_at_ns."""
    use_savepoint = bool(conn.in_transaction)
    if use_savepoint:
        conn.execute("SAVEPOINT rws_host_state_bump")
    try:
        conn.execute(_HOST_APP_STATE_DDL)
        cols = {
            str(r[1])
            for r in conn.execute("PRAGMA table_info(app_state)").fetchall()
        }
        now_ns = time.time_ns()
        existing = conn.execute("SELECT 1 FROM app_state WHERE id = 1").fetchone()
        if existing is not None:
            if "updated_at_ns" in cols:
                conn.execute(
                    "UPDATE app_state SET state_revision = state_revision + 1, updated_at_ns = ? WHERE id = 1",
                    (now_ns,),
                )
            else:
                conn.execute("UPDATE app_state SET state_revision = state_revision + 1 WHERE id = 1")
        else:
            if "state_json" in cols and "updated_at_ns" in cols:
                conn.execute(
                    """
                    INSERT INTO app_state (
                        id, state_json, state_revision, updated_at_ns,
                        last_actor_kind, last_actor_id, last_actor_label, last_tool
                    ) VALUES (1, '{}', 2, ?, 'system', 'host', 'Host', '')
                    """,
                    (now_ns,),
                )
            else:
                conn.execute("INSERT INTO app_state (id, state_revision) VALUES (1, 2)")
        if use_savepoint:
            conn.execute("RELEASE SAVEPOINT rws_host_state_bump")
    except (sqlite3.Error, OSError):
        if use_savepoint:
            try:
                conn.execute("ROLLBACK TO SAVEPOINT rws_host_state_bump")
                conn.execute("RELEASE SAVEPOINT rws_host_state_bump")
            except sqlite3.Error:
                pass


def bump_host_state_revision_file(db_path: str | Path) -> None:
    """Best-effort bump of host app_state.state_revision in a standalone SQLite file."""
    con: sqlite3.Connection | None = None
    try:
        target = Path(db_path).expanduser()
        target.parent.mkdir(parents=True, exist_ok=True)
        con = sqlite3.connect(str(target), timeout=5.0, isolation_level=None)
        con.execute("PRAGMA busy_timeout = 5000;")
        mode_row = con.execute("PRAGMA journal_mode;").fetchone()
        if not mode_row or str(mode_row[0]).lower() != "wal":
            con.execute("PRAGMA journal_mode = WAL;")
        con.execute("BEGIN IMMEDIATE")
        _bump_app_state_on_conn(con)
        if con.in_transaction:
            con.execute("COMMIT")
    except (sqlite3.Error, OSError):
        if con is not None:
            try:
                if con.in_transaction:
                    con.execute("ROLLBACK")
            except sqlite3.Error:
                pass
    finally:
        if con is not None:
            try:
                con.close()
            except sqlite3.Error:
                pass


def _conn_main_db_path(conn: sqlite3.Connection) -> Path | None:
    try:
        for row in conn.execute("PRAGMA database_list").fetchall():
            if str(row[1]) == "main" and row[2]:
                return Path(str(row[2])).resolve()
    except (sqlite3.Error, OSError):
        return None
    return None


def bump_host_state_revision(
    conn: sqlite3.Connection,
    *,
    host_db_path: str | Path | None = None,
) -> None:
    """Best-effort bump of host-owned app_state.state_revision on content/export writes."""
    try:
        _bump_app_state_on_conn(conn)
    except (sqlite3.Error, OSError):
        pass
    if host_db_path is not None and str(host_db_path).strip():
        try:
            target = Path(str(host_db_path)).expanduser().resolve()
            conn_path = _conn_main_db_path(conn)
            if conn_path is None or target != conn_path:
                bump_host_state_revision_file(target)
        except (sqlite3.Error, OSError):
            pass


def bump_site_revision(
    conn: sqlite3.Connection,
    site_id: str,
    *,
    host_db_path: str | Path | None = None,
) -> int:
    now = utc_now()
    conn.execute(
        "UPDATE sites SET revision = revision + 1, updated_at = ? WHERE id = ?",
        (now, site_id),
    )
    bump_host_state_revision(conn, host_db_path=host_db_path)
    row = conn.execute("SELECT revision FROM sites WHERE id = ?", (site_id,)).fetchone()
    return int(row["revision"])


def load_full_site(conn: sqlite3.Connection, site_id: str) -> dict[str, Any]:
    srow = fetch_site_row(conn, site_id)
    tokens = json.loads(srow["tokens_json"] or "{}")

    page_rows = conn.execute(
        "SELECT * FROM pages WHERE site_id = ? ORDER BY sort_order ASC, slug ASC",
        (site_id,),
    ).fetchall()

    section_rows = conn.execute(
        "SELECT * FROM sections WHERE site_id = ? ORDER BY sort_order ASC, id ASC",
        (site_id,),
    ).fetchall()
    sections_by_page: dict[str, list[dict[str, Any]]] = {}
    for sec in section_rows:
        parsed_items = json.loads(sec["items_json"] or "[]")
        if not isinstance(parsed_items, list):
            parsed_items = []
        sections_by_page.setdefault(str(sec["page_id"]), []).append(
            {
                "id": str(sec["id"]),
                "kind": str(sec["kind"]),
                "eyebrow": str(sec["eyebrow"]),
                "heading": str(sec["heading"]),
                "subheading": str(sec["subheading"]),
                "body": str(sec["body"]),
                "cta_label": str(sec["cta_label"]),
                "cta_href": str(sec["cta_href"]),
                "items": parsed_items,
                "sort_order": int(sec["sort_order"]),
                "visible": bool(sec["visible"]),
                "updated_at": str(sec["updated_at"]),
            }
        )

    pages: list[dict[str, Any]] = []
    for prow in page_rows:
        pid = str(prow["id"])
        pages.append(
            {
                "id": pid,
                "slug": str(prow["slug"]),
                "title": str(prow["title"]),
                "meta_description": str(prow["meta_description"]),
                "og_image": str(prow["og_image"]),
                "canonical_path": str(prow["canonical_path"]),
                "sort_order": int(prow["sort_order"]),
                "updated_at": str(prow["updated_at"]),
                "sections": sections_by_page.get(pid, []),
            }
        )

    asset_rows = conn.execute(
        "SELECT * FROM assets WHERE site_id = ? ORDER BY path ASC",
        (site_id,),
    ).fetchall()
    assets = [
        {
            "id": str(a["id"]),
            "path": str(a["path"]),
            "alt": str(a["alt"]),
            "width": int(a["width"]),
            "height": int(a["height"]),
            "role": str(a["role"]),
            "updated_at": str(a["updated_at"]),
        }
        for a in asset_rows
    ]

    snap_rows = conn.execute(
        "SELECT id, name, note, site_revision, created_at FROM snapshots WHERE site_id = ? ORDER BY created_at DESC, rowid DESC",
        (site_id,),
    ).fetchall()
    snapshots = [
        {
            "id": str(sn["id"]),
            "name": str(sn["name"]),
            "note": str(sn["note"]),
            "site_revision": int(sn["site_revision"]),
            "created_at": str(sn["created_at"]),
        }
        for sn in snap_rows
    ]

    site_meta = {
        "id": str(srow["id"]),
        "title": str(srow["title"]),
        "base_url": str(srow["base_url"]),
        "description": str(srow["description"]),
        "theme_preset": str(srow["theme_preset"]),
        "revision": int(srow["revision"]),
        "last_audit_score": int(srow["last_audit_score"]) if srow["last_audit_score"] is not None else -1,
        "created_at": str(srow["created_at"]),
        "updated_at": str(srow["updated_at"]),
    }

    return {
        "site": site_meta,
        "pages": pages,
        "tokens": tokens,
        "assets": assets,
        "snapshots": snapshots,
        "revision": int(srow["revision"]),
    }


def build_site_snapshot_payload(conn: sqlite3.Connection, site_id: str) -> dict[str, Any]:
    bundle = load_full_site(conn, site_id)
    return {
        "site": {
            "id": bundle["site"]["id"],
            "title": bundle["site"]["title"],
            "base_url": bundle["site"]["base_url"],
            "description": bundle["site"]["description"],
            "theme_preset": bundle["site"]["theme_preset"],
            "revision": bundle["site"]["revision"],
        },
        "tokens": bundle["tokens"],
        "pages": bundle["pages"],
        "assets": bundle["assets"],
    }
