"""Comprehensive contract, tool, concurrency, security, and UI test suite for Rocko Web Studio."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
from threading import Barrier
import xml.etree.ElementTree as ET
import sys
from typing import Any

import pytest

APP_ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = APP_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from engine import (  # noqa: E402
    compile_static_site, compute_contrast_ratio, evaluate_tokens_contrast,
    normalize_hex, relative_luminance, run_accessibility_audit, run_seo_audit,
    validate_safe_export_dir, write_compiled_bundle,
)
from storage import StudioError, connect_db  # noqa: E402
from main import MAX_HOST_RESULT_BYTES, invoke  # noqa: E402
from tools import TOOL_HANDLERS  # noqa: E402

MANIFEST_PATH = APP_ROOT / "rocko-app.json"
ALLOWED_SCHEMA_KEYS = frozenset(
    {
        "type",
        "properties",
        "required",
        "additionalProperties",
        "items",
        "enum",
        "minimum",
        "maximum",
        "maxLength",
        "maxItems",
        "description",
    }
)
FORBIDDEN_SCHEMA_KEYS = frozenset(
    {
        "default",
        "format",
        "minLength",
        "minItems",
        "oneOf",
        "anyOf",
        "allOf",
        "nullable",
        "$schema",
        "title",
        "pattern",
        "examples",
    }
)
EXPECTED_TOOLS = [
    "site_list",
    "site_create",
    "site_get",
    "page_save",
    "section_manage",
    "tokens_save",
    "asset_register",
    "seo_audit",
    "accessibility_audit",
    "component_library",
    "export_static_site",
    "diff_snapshot",
    "session_state",
    "preflight",
]


def _walk_schema(schema: dict[str, Any], *, depth: int = 0, path: str = "root") -> None:
    assert depth <= 6, f"{path} exceeded max depth 6"
    unknown = set(schema.keys()) - ALLOWED_SCHEMA_KEYS
    assert not unknown, f"{path} contains unsupported schema keys: {unknown}"
    forbidden = set(schema.keys()) & FORBIDDEN_SCHEMA_KEYS
    assert not forbidden, f"{path} contains forbidden schema keys: {forbidden}"
    stype = schema.get("type")
    if stype == "object":
        assert schema.get("additionalProperties") is False, f"{path} must set additionalProperties: false"
        for prop, sub in (schema.get("properties") or {}).items():
            _walk_schema(sub, depth=depth + 1, path=f"{path}.{prop}")
    elif stype == "array" and "items" in schema:
        _walk_schema(schema["items"], depth=depth + 1, path=f"{path}[]")


def _validate_value_against_schema(schema: dict[str, Any], value: Any, path: str = "result") -> None:
    stype = schema.get("type")
    if "maxItems" in schema:
        assert len(value) <= schema["maxItems"], path
    if "maxLength" in schema:
        assert len(value) <= schema["maxLength"], path
    if "enum" in schema:
        assert value in schema["enum"], path
    if stype == "object":
        assert isinstance(value, dict), f"{path} must be object"
        props = schema.get("properties") or {}
        if schema.get("additionalProperties") is False:
            extra = set(value.keys()) - set(props.keys())
            assert not extra, f"{path} returned undeclared keys: {extra}"
        for req in schema.get("required") or []:
            assert req in value, f"{path}.{req} is required"
        for k, v in value.items():
            if k in props:
                _validate_value_against_schema(props[k], v, f"{path}.{k}")
    elif stype == "array":
        assert isinstance(value, list), f"{path} must be array"
        if "items" in schema:
            for idx, elem in enumerate(value):
                _validate_value_against_schema(schema["items"], elem, f"{path}[{idx}]")
    elif stype == "string":
        assert isinstance(value, str), f"{path} must be string"
    elif stype == "integer":
        assert isinstance(value, int) and not isinstance(value, bool), f"{path} must be integer"
    elif stype == "number":
        assert isinstance(value, (int, float)) and not isinstance(value, bool), f"{path} must be number"
    elif stype == "boolean":
        assert isinstance(value, bool), f"{path} must be boolean"


@pytest.fixture
def manifest() -> dict[str, Any]:
    return json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))


@pytest.fixture
def data_dir(tmp_path: Path) -> Path:
    d = tmp_path / "studio_data"
    d.mkdir(parents=True, exist_ok=True)
    return d


# ---------------------------------------------------------------------------
# 1. Manifest & Closed Schema Contract Validation
# ---------------------------------------------------------------------------
def test_manifest_contract_and_size(manifest: dict[str, Any]) -> None:
    raw = MANIFEST_PATH.read_bytes()
    assert len(raw) < 65_536, f"Manifest too large: {len(raw)} bytes"
    assert manifest["schema_version"] == 1
    assert manifest["app_id"] == "rocko-web-studio"
    assert manifest["version"] == "0.1.2"
    assert manifest["tier"] == 2
    assert manifest["isolate_from_shared"] is True
    assert manifest["uses_rocko_components"] == []
    assert manifest["python"]["entrypoint"] == "src/main.py"
    assert manifest["python"]["requirements"] == []
    assert manifest["python"]["allow_source_builds"] is False
    assert manifest["ui"]["entrypoint"] == "ui/index.html"
    assert manifest["permissions"] == ["data.read", "data.write", "workspace.write"]

    tool_names = [t["name"] for t in manifest["tools"]]
    assert len(tool_names) == 14
    assert tool_names == EXPECTED_TOOLS
    assert set(tool_names) == set(TOOL_HANDLERS.keys())

    app_perms = set(manifest["permissions"])
    for tool in manifest["tools"]:
        assert tool["handler"] == "python"
        assert set(tool["permissions"]).issubset(app_perms)
        assert len(tool["permissions"]) >= 1
        in_bytes = len(json.dumps(tool["input_schema"], separators=(",", ":")).encode("utf-8"))
        out_bytes = len(json.dumps(tool["output_schema"], separators=(",", ":")).encode("utf-8"))
        assert in_bytes <= 8_192, f"{tool['name']} input_schema exceeds 8192 bytes ({in_bytes})"
        assert out_bytes <= 8_192, f"{tool['name']} output_schema exceeds 8192 bytes ({out_bytes})"
        _walk_schema(tool["input_schema"], path=f"{tool['name']}.input")
        _walk_schema(tool["output_schema"], path=f"{tool['name']}.output")
        out_props = tool["output_schema"]["properties"]
        assert "ok" in out_props and "error" in out_props

    # Validate directly with Agent Rocko's own contract loader when available on disk
    rocko_src = Path(r"E:\AgentRocko\src")
    if (rocko_src / "agent_rocko" / "rocko_apps_contracts.py").is_file():
        if str(rocko_src) not in sys.path:
            sys.path.insert(0, str(rocko_src))
        from agent_rocko.rocko_apps_contracts import load_manifest_file

        loaded = load_manifest_file(MANIFEST_PATH, expected_app_id="rocko-web-studio")
        assert loaded.app_id == "rocko-web-studio"
        assert len(loaded.tools) == 14


# ---------------------------------------------------------------------------
# 2. Starter Seed & Read Tools
# ---------------------------------------------------------------------------
def test_starter_seed_and_read_tools(data_dir: Path, manifest: dict[str, Any]) -> None:
    schemas = {t["name"]: t["output_schema"] for t in manifest["tools"]}

    listed = invoke("site_list", {}, data_dir=data_dir)
    assert listed["ok"] is True
    _validate_value_against_schema(schemas["site_list"], listed)
    assert listed["total"] == 1
    starter = listed["sites"][0]
    assert starter["id"] == "agent-rocko-launch"
    assert starter["title"] == "Agent Rocko Product Launch Site"
    assert starter["page_count"] == 2
    assert starter["section_count"] == 5
    assert starter["snapshot_count"] == 1
    assert starter["revision"] == 1

    got = invoke("site_get", {"site_id": "agent-rocko-launch"}, data_dir=data_dir)
    assert got["ok"] is True
    _validate_value_against_schema(schemas["site_get"], got)
    assert [p["slug"] for p in got["pages"]] == ["index", "docs"]
    assert sum(len(p["sections"]) for p in got["pages"]) == 5
    assert got["contrast_report"]["all_aa_passed"] is True
    assert len(got["assets"]) == 2
    assert got["snapshots"][0]["name"] == "v1-initial-launch"

    seo = invoke("seo_audit", {"site_id": "agent-rocko-launch"}, data_dir=data_dir)
    assert seo["ok"] is True
    _validate_value_against_schema(schemas["seo_audit"], seo)
    assert seo["score"] >= 95
    assert seo["sitemap_ready"] is True

    a11y = invoke("accessibility_audit", {"site_id": "agent-rocko-launch"}, data_dir=data_dir)
    assert a11y["ok"] is True
    _validate_value_against_schema(schemas["accessibility_audit"], a11y)
    assert a11y["score"] == 100
    assert a11y["wcag_level"] in ("AA", "AAA")
    assert a11y["landmarks_ok"] is True
    assert a11y["focus_ring_ok"] is True


# ---------------------------------------------------------------------------
# 3. Site Create, Page CRUD, Section Manage & Optimistic Concurrency
# ---------------------------------------------------------------------------
def test_site_page_section_lifecycle_and_conflicts(data_dir: Path, manifest: dict[str, Any]) -> None:
    schemas = {t["name"]: t["output_schema"] for t in manifest["tools"]}

    created = invoke(
        "site_create",
        {
            "title": "Blueprint Docs Portal",
            "base_url": "https://docs.blueprint.local",
            "description": "Zero-dependency technical portal.",
            "theme_preset": "editorial-paper",
            "actor": "test-worker",
        },
        data_dir=data_dir,
    )
    assert created["ok"] is True
    _validate_value_against_schema(schemas["site_create"], created)
    site_id = created["site"]["id"]
    rev = created["revision"]
    assert rev == 1

    # Duplicate site_create rejected
    dup = invoke("site_create", {"title": "Blueprint Docs Portal", "site_id": site_id}, data_dir=data_dir)
    assert dup["ok"] is False
    assert dup["error"]["code"] == "site.duplicate"

    # Add page via page_save
    p_res = invoke(
        "page_save",
        {
            "action": "upsert",
            "site_id": site_id,
            "slug": "changelog",
            "title": "Release Changelog — Blueprint Docs Portal",
            "meta_description": "Track every deterministic static site compiler enhancement, token improvement, and WCAG 2.2 check.",
            "canonical_path": "/changelog.html",
            "expected_revision": rev,
            "actor": "test-worker",
        },
        data_dir=data_dir,
    )
    assert p_res["ok"] is True
    _validate_value_against_schema(schemas["page_save"], p_res)
    rev = p_res["revision"]
    assert rev == 2

    # Stale expected_revision triggers apps.revision_conflict with current_revision
    stale = invoke(
        "page_save",
        {
            "action": "upsert",
            "site_id": site_id,
            "slug": "changelog",
            "title": "Stale Edit",
            "expected_revision": 1,
        },
        data_dir=data_dir,
    )
    assert stale["ok"] is False
    assert stale["error"]["code"] == "apps.revision_conflict"
    assert stale["current_revision"] == 2
    _validate_value_against_schema(schemas["page_save"], stale)

    # Section add, update, reorder, delete
    s1 = invoke(
        "section_manage",
        {
            "action": "add",
            "site_id": site_id,
            "page_slug": "changelog",
            "kind": "changelog",
            "heading": "Release History",
            "items": [{"badge": "v0.1.0", "title": "Initial Release", "description": "First portable build."}],
            "expected_revision": rev,
        },
        data_dir=data_dir,
    )
    assert s1["ok"] is True
    _validate_value_against_schema(schemas["section_manage"], s1)
    sec1_id = s1["section"]["id"]
    rev = s1["revision"]

    s2 = invoke(
        "section_manage",
        {
            "action": "add",
            "site_id": site_id,
            "page_slug": "changelog",
            "kind": "cta",
            "heading": "Ready to Export?",
            "cta_label": "View Release Checklist",
            "cta_href": "index.html",
            "expected_revision": rev,
        },
        data_dir=data_dir,
    )
    assert s2["ok"] is True
    sec2_id = s2["section"]["id"]
    rev = s2["revision"]

    reordered = invoke(
        "section_manage",
        {
            "action": "reorder",
            "site_id": site_id,
            "page_slug": "changelog",
            "order": [sec2_id, sec1_id],
            "expected_revision": rev,
        },
        data_dir=data_dir,
    )
    assert reordered["ok"] is True
    assert [x["id"] for x in reordered["sections"]] == [sec2_id, sec1_id]
    rev = reordered["revision"]

    updated = invoke(
        "section_manage",
        {
            "action": "update",
            "site_id": site_id,
            "page_slug": "changelog",
            "section_id": sec1_id,
            "heading": "Verified Release History",
            "visible": True,
            "expected_revision": rev,
        },
        data_dir=data_dir,
    )
    assert updated["ok"] is True
    assert updated["section"]["heading"] == "Verified Release History"
    rev = updated["revision"]

    deleted_sec = invoke(
        "section_manage",
        {
            "action": "delete",
            "site_id": site_id,
            "page_slug": "changelog",
            "section_id": sec2_id,
            "expected_revision": rev,
        },
        data_dir=data_dir,
    )
    assert deleted_sec["ok"] is True
    assert len(deleted_sec["sections"]) == 1
    rev = deleted_sec["revision"]

    # Delete page works when > 1 page; refuses deleting the last remaining page
    del_page = invoke(
        "page_save",
        {"action": "delete", "site_id": site_id, "slug": "changelog", "expected_revision": rev},
        data_dir=data_dir,
    )
    assert del_page["ok"] is True
    rev = del_page["revision"]

    del_last = invoke(
        "page_save",
        {"action": "delete", "site_id": site_id, "slug": "index", "expected_revision": rev},
        data_dir=data_dir,
    )
    assert del_last["ok"] is False
    assert del_last["error"]["code"] == "page.cannot_delete_last"


# ---------------------------------------------------------------------------
# 4. WCAG 2.2 Luminance, Tokens, Audits & Assets
# ---------------------------------------------------------------------------
def test_tokens_wcag_contrast_and_audits(data_dir: Path, manifest: dict[str, Any]) -> None:
    schemas = {t["name"]: t["output_schema"] for t in manifest["tools"]}

    # Exact WCAG 2.2 luminance math sanity
    assert compute_contrast_ratio("#FFFFFF", "#000000") == 21.0
    assert compute_contrast_ratio("#777777", "#777777") == 1.0

    # Inject deliberately low-contrast tokens & verify WCAG audit flags them
    low = invoke(
        "tokens_save",
        {
            "site_id": "agent-rocko-launch",
            "tokens": {"surface": "#111111", "ink": "#333333", "focus_ring": "#1A1A1A"},
            "expected_revision": 1,
        },
        data_dir=data_dir,
    )
    assert low["ok"] is True
    _validate_value_against_schema(schemas["tokens_save"], low)
    assert low["contrast_report"]["all_aa_passed"] is False
    assert low["contrast_report"]["overall_level"] == "FAIL"

    a11y_bad = invoke("accessibility_audit", {"site_id": "agent-rocko-launch"}, data_dir=data_dir)
    assert a11y_bad["ok"] is True
    assert a11y_bad["wcag_level"] == "FAIL"
    assert a11y_bad["focus_ring_ok"] is False
    assert any(i["code"] == "a11y.contrast.ink_on_surface" for i in a11y_bad["issues"])

    # Invalid hex color rejected
    bad_hex = invoke("tokens_save", {"tokens": {"surface": "not-a-color"}}, data_dir=data_dir)
    assert bad_hex["ok"] is False
    assert bad_hex["error"]["code"] == "tokens.invalid_color"

    # Register asset with empty alt -> returns non-empty alt recommendation & SEO/a11y warning
    asset_empty = invoke(
        "asset_register",
        {
            "action": "upsert",
            "site_id": "agent-rocko-launch",
            "path": "assets/diagram.png",
            "alt": "",
            "width": 800,
            "height": 400,
            "role": "diagram",
        },
        data_dir=data_dir,
    )
    assert asset_empty["ok"] is True
    _validate_value_against_schema(schemas["asset_register"], asset_empty)
    assert len(asset_empty["recommendations"]) >= 1
    assert "alt text" in asset_empty["recommendations"][0].lower()

    # Path traversal in asset path blocked
    bad_asset = invoke(
        "asset_register",
        {"action": "upsert", "path": "../secret.png", "alt": "bad", "role": "other"},
        data_dir=data_dir,
    )
    assert bad_asset["ok"] is False
    assert bad_asset["error"]["code"] == "asset.invalid_path"

    # Vague CTA text flagged in accessibility_audit; short title flagged in seo_audit
    got = invoke("site_get", {"site_id": "agent-rocko-launch"}, data_dir=data_dir)
    hero_id = got["pages"][0]["sections"][0]["id"]
    invoke(
        "section_manage",
        {
            "action": "update",
            "site_id": "agent-rocko-launch",
            "page_slug": "index",
            "section_id": hero_id,
            "cta_label": "click here",
            "cta_href": "docs.html",
        },
        data_dir=data_dir,
    )
    invoke(
        "page_save",
        {
            "action": "upsert",
            "site_id": "agent-rocko-launch",
            "slug": "index",
            "title": "Short",
            "meta_description": "Too short",
        },
        data_dir=data_dir,
    )
    seo = invoke("seo_audit", {"site_id": "agent-rocko-launch"}, data_dir=data_dir)
    codes = {i["code"] for i in seo["issues"]}
    assert "seo.title_length" in codes
    assert "seo.meta_length" in codes
    assert "seo.asset_missing_alt" in codes

    a11y = invoke("accessibility_audit", {"site_id": "agent-rocko-launch"}, data_dir=data_dir)
    a11y_codes = {i["code"] for i in a11y["issues"]}
    assert "a11y.vague_link_text" in a11y_codes
    assert "a11y.missing_alt" in a11y_codes


# ---------------------------------------------------------------------------
# 5. Component Library & Snapshot Diff Ledger
# ---------------------------------------------------------------------------
def test_component_library_and_snapshot_diff(data_dir: Path, manifest: dict[str, Any]) -> None:
    schemas = {t["name"]: t["output_schema"] for t in manifest["tools"]}

    listed = invoke("component_library", {"action": "list"}, data_dir=data_dir)
    assert listed["ok"] is True
    _validate_value_against_schema(schemas["component_library"], listed)
    assert len(listed["presets"]) >= 6

    saved = invoke(
        "component_library",
        {
            "action": "save",
            "name": "Security Guarantee Band",
            "kind": "cta",
            "category": "Trust",
            "description": "Reusable security callout.",
            "template": {
                "eyebrow": "ZERO TRUST",
                "heading": "Offline & Deterministic by Design",
                "subheading": "No remote scripts or telemetry.",
                "cta_label": "Inspect Guardrails",
                "cta_href": "docs.html",
                "items": [],
            },
        },
        data_dir=data_dir,
    )
    assert saved["ok"] is True
    preset_id = saved["preset"]["id"]

    applied = invoke(
        "component_library",
        {
            "action": "apply",
            "site_id": "agent-rocko-launch",
            "page_slug": "index",
            "preset_id": preset_id,
            "expected_revision": 1,
        },
        data_dir=data_dir,
    )
    assert applied["ok"] is True
    assert applied["applied_section"]["heading"] == "Offline & Deterministic by Design"
    assert applied["revision"] == 2

    # Built-in deletion refused; custom deletion succeeds
    refused = invoke("component_library", {"action": "delete", "preset_id": "preset-hero-launch"}, data_dir=data_dir)
    assert refused["ok"] is False
    assert refused["error"]["code"] == "preset.builtin_protected"

    deleted_custom = invoke("component_library", {"action": "delete", "preset_id": preset_id}, data_dir=data_dir)
    assert deleted_custom["ok"] is True

    # Mutate token, save second snapshot, and diff against v1-initial-launch
    invoke(
        "tokens_save",
        {"site_id": "agent-rocko-launch", "tokens": {"accent": "#1D4ED8"}},
        data_dir=data_dir,
    )
    snap2 = invoke(
        "diff_snapshot",
        {"action": "save", "site_id": "agent-rocko-launch", "name": "v2-updated", "note": "Added CTA + cobalt accent"},
        data_dir=data_dir,
    )
    assert snap2["ok"] is True
    _validate_value_against_schema(schemas["diff_snapshot"], snap2)

    diff = invoke(
        "diff_snapshot",
        {
            "action": "diff",
            "site_id": "agent-rocko-launch",
            "from_snapshot": "v1-initial-launch",
            "to_snapshot": "v2-updated",
        },
        data_dir=data_dir,
    )
    assert diff["ok"] is True
    _validate_value_against_schema(schemas["diff_snapshot"], diff)
    assert len(diff["diff"]["sections_added"]) == 1
    assert any(t["token"] == "accent" and t["after"] == "#1D4ED8" for t in diff["diff"]["tokens_changed"])


# ---------------------------------------------------------------------------
# 6. Static Export, XSS Escaping, Zero-CDN & Path Guardrails
# ---------------------------------------------------------------------------
def test_export_static_site_security_and_bundle(data_dir: Path, manifest: dict[str, Any]) -> None:
    schemas = {t["name"]: t["output_schema"] for t in manifest["tools"]}

    # Inject XSS payload & javascript: href to verify strict escaping/sanitization
    invoke(
        "section_manage",
        {
            "action": "add",
            "site_id": "agent-rocko-launch",
            "page_slug": "index",
            "kind": "cta",
            "heading": '<script>alert("xss")</script> Safe Heading',
            "cta_label": 'Click <img src=x onerror=alert(1)>',
            "cta_href": "javascript:alert(1)",
        },
        data_dir=data_dir,
    )

    # Security rejections: C: drive, /mnt/c, .. traversal, .git
    for bad_path, expected_code in (
        (r"C:\forbidden\out", "export.c_drive_blocked"),
        ("/mnt/c/forbidden", "export.c_drive_blocked"),
        ("../outside-dir", "export.traversal_blocked"),
        ("nested/.git/hooks", "export.protected_path"),
    ):
        blocked = invoke(
            "export_static_site",
            {"site_id": "agent-rocko-launch", "output_dir": bad_path, "dry_run": False},
            data_dir=data_dir,
        )
        assert blocked["ok"] is False, f"Expected rejection for {bad_path}"
        assert blocked["error"]["code"] == expected_code

    # Dry-run preview works cleanly
    dry = invoke(
        "export_static_site",
        {"site_id": "agent-rocko-launch", "dry_run": True, "include_preview": True},
        data_dir=data_dir,
    )
    assert dry["ok"] is True
    assert dry["exported"] is False
    _validate_value_against_schema(schemas["export_static_site"], dry)

    # Safe relative export inside data/exports/launch-out
    exp = invoke(
        "export_static_site",
        {"site_id": "agent-rocko-launch", "output_dir": "launch-out", "dry_run": False, "include_preview": True},
        data_dir=data_dir,
    )
    assert exp["ok"] is True
    assert exp["exported"] is True
    _validate_value_against_schema(schemas["export_static_site"], exp)

    out_dir = Path(exp["output_dir"])
    assert (out_dir / "index.html").is_file()
    assert (out_dir / "docs.html").is_file()
    assert (out_dir / "styles.css").is_file()
    assert (out_dir / "sitemap.xml").is_file()
    assert (out_dir / "robots.txt").is_file()

    index_html = (out_dir / "index.html").read_text(encoding="utf-8")
    assert "<script>alert" not in index_html
    assert "&lt;script&gt;alert" in index_html
    assert "javascript:alert" not in index_html
    assert "Skip to main content" in index_html
    # Zero CDN enforcement
    for cdn_hint in ("unpkg.com", "cdnjs.", "fonts.googleapis.com", "cdn.jsdelivr.net"):
        assert cdn_hint not in index_html

    sitemap = (out_dir / "sitemap.xml").read_text(encoding="utf-8")
    assert "https://agentrocko.dev/" in sitemap
    assert "https://agentrocko.dev/docs.html" in sitemap

    robots = (out_dir / "robots.txt").read_text(encoding="utf-8")
    assert "Sitemap: https://agentrocko.dev/sitemap.xml" in robots


# ---------------------------------------------------------------------------
# 7. Session State, Preflight, CLI/Stdin Protocol & 36 KiB Budget
# ---------------------------------------------------------------------------
def test_session_state_preflight_and_host_protocols(data_dir: Path, manifest: dict[str, Any]) -> None:
    schemas = {t["name"]: t["output_schema"] for t in manifest["tools"]}

    st = invoke("session_state", {"action": "get"}, data_dir=data_dir)
    assert st["ok"] is True
    _validate_value_against_schema(schemas["session_state"], st)
    assert st["viewport_px"] == 1440

    upd = invoke(
        "session_state",
        {
            "action": "update",
            "expected_revision": st["revision"],
            "active_page_slug": "docs",
            "viewport_px": 375,
            "actor": "qa-agent",
            "note": "Testing mobile layout",
        },
        data_dir=data_dir,
    )
    assert upd["ok"] is True
    assert upd["viewport_px"] == 375
    assert upd["active_page_slug"] == "docs"

    # Stale session revision conflict
    conflict = invoke(
        "session_state",
        {"action": "update", "expected_revision": 1, "viewport_px": 768},
        data_dir=data_dir,
    )
    assert conflict["ok"] is False
    assert conflict["error"]["code"] == "apps.revision_conflict"
    assert conflict["current_revision"] == upd["revision"]

    cleared = invoke(
        "session_state",
        {"action": "clear_activity", "expected_revision": upd["revision"]},
        data_dir=data_dir,
    )
    assert cleared["ok"] is True
    assert cleared["activity"] == []

    # Preflight check
    pf = invoke("preflight", {"check_export_path": "safe-sub"}, data_dir=data_dir)
    assert pf["ok"] is True
    _validate_value_against_schema(schemas["preflight"], pf)
    assert pf["status"] == "ready"
    assert pf["storage"]["wal_mode"] is True
    assert pf["contrast_engine"]["self_test_passed"] is True
    assert pf["export_guardrails"]["c_drive_blocked"] is True
    assert pf["export_guardrails"]["traversal_blocked"] is True

    # Context invocation with db_path and read_only enforcement
    ro_ok = invoke("site_list", {}, context={"db_path": str(data_dir / "app.sqlite3"), "read_only": True})
    assert ro_ok["ok"] is True
    ro_denied = invoke(
        "tokens_save",
        {"tokens": {"accent": "#4F46E5"}},
        context={"db_path": str(data_dir / "app.sqlite3"), "read_only": True},
    )
    assert ro_denied["ok"] is False
    assert ro_denied["error"]["code"] == "apps.permission_denied"

    # CLI --list-tools
    p_list = subprocess.run(
        [sys.executable, str(SRC_DIR / "main.py"), "--list-tools"],
        capture_output=True,
        text=True,
        check=True,
    )
    parsed_list = json.loads(p_list.stdout)
    assert parsed_list["ok"] is True
    assert len(parsed_list["tools"]) == 14

    # CLI --tool + --data-dir
    p_cli = subprocess.run(
        [sys.executable, str(SRC_DIR / "main.py"), "--data-dir", str(data_dir), "--tool", "preflight", "--arguments", "{}"],
        capture_output=True,
        text=True,
        check=True,
    )
    assert json.loads(p_cli.stdout)["status"] == "ready"

    # Stdin JSON envelope with request_id
    env_in = json.dumps({"request_id": "req_01", "tool": "site_list", "arguments": {}})
    p_stdin = subprocess.run(
        [sys.executable, str(SRC_DIR / "main.py"), "--data-dir", str(data_dir)],
        input=env_in,
        capture_output=True,
        text=True,
        check=True,
    )
    env_out = json.loads(p_stdin.stdout)
    assert env_out["request_id"] == "req_01"
    assert env_out["result"]["ok"] is True
    assert len(p_stdin.stdout.encode("utf-8")) <= MAX_HOST_RESULT_BYTES


def test_stdout_budget_enforced_under_large_site(data_dir: Path) -> None:
    # Populate many large sections and verify invoke() stays strictly <= 36,000 bytes
    for i in range(14):
        res = invoke(
            "section_manage",
            {
                "action": "add",
                "site_id": "agent-rocko-launch",
                "page_slug": "index",
                "kind": "docs_split",
                "heading": f"Section Block {i}",
                "body": ("Deterministic static architecture detail. " * 90)[:3500],
            },
            data_dir=data_dir,
        )
        assert res["ok"] is True

    got = invoke("site_get", {"site_id": "agent-rocko-launch"}, data_dir=data_dir)
    assert got["ok"] is True
    encoded = json.dumps(got, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    assert len(encoded) <= MAX_HOST_RESULT_BYTES


# ---------------------------------------------------------------------------
# 8. UI Strict CSP, Zero Inline JS, Bridge Integrity & Secret Hygiene
# ---------------------------------------------------------------------------
def test_ui_static_security_craft_and_secret_hygiene() -> None:
    html = (APP_ROOT / "ui" / "index.html").read_text(encoding="utf-8")
    css = (APP_ROOT / "ui" / "styles.css").read_text(encoding="utf-8")
    js = (APP_ROOT / "ui" / "app.js").read_text(encoding="utf-8")
    bridge_js = (APP_ROOT / "ui" / "bridge.js").read_text(encoding="utf-8")

    # Strict CSP
    assert "default-src 'none'; script-src 'self'; style-src 'self'" in html
    assert "form-action 'none'; object-src 'none'" in html
    # Zero inline JS / onclick / inline style attributes
    assert not re.search(r"\bon[a-z]+\s*=", html, re.IGNORECASE)
    assert not re.search(r"\bstyle\s*=", html, re.IGNORECASE)
    assert '<script type="module" src="app.js"></script>' in html

    # Bridge intact & imported
    assert "rocko-app-bridge" in bridge_js
    assert "APP_ID = 'rocko-web-studio'" in bridge_js
    assert "from './bridge.js'" in js
    assert "innerHTML" not in js

    # UI craft essentials
    assert "@media (hover: hover)" in css
    assert "overscroll-behavior: contain" in css
    assert "prefers-reduced-motion: reduce" in css
    assert "tabular-nums" in css

    # Secret hygiene scan across all distributable repo files
    rocko_src = Path(r"E:\AgentRocko\src")
    if (rocko_src / "agent_rocko" / "rocko_apps_contracts.py").is_file():
        if str(rocko_src) not in sys.path:
            sys.path.insert(0, str(rocko_src))
        from agent_rocko.rocko_apps_contracts import (
            collect_distributable_files,
            scan_distributable_files_for_secrets,
        )

        findings = scan_distributable_files_for_secrets(collect_distributable_files(APP_ROOT))
        assert findings == [], f"Secret scan findings: {findings}"


def test_sqlite_persistence_and_jsonl_batch(data_dir: Path) -> None:
    # Create a custom site, mutate it, then verify reload in a separate subprocess sees persisted state
    created = invoke(
        "site_create",
        {"title": "Persistent Studio Site", "theme_preset": "terminal-moss", "actor": "persist-test"},
        data_dir=data_dir,
    )
    assert created["ok"] is True
    sid = created["site"]["id"]

    # Asset list & remove round-trip
    up = invoke(
        "asset_register",
        {"action": "upsert", "site_id": sid, "path": "assets/hero.png", "alt": "Hero graphic", "width": 1200, "height": 630, "role": "hero"},
        data_dir=data_dir,
    )
    assert up["ok"] is True
    assert up["recommendations"] == []
    listed_assets = invoke("asset_register", {"action": "list", "site_id": sid}, data_dir=data_dir)
    assert listed_assets["ok"] is True
    assert len(listed_assets["assets"]) == 1
    removed = invoke("asset_register", {"action": "remove", "site_id": sid, "asset_id": up["asset"]["id"]}, data_dir=data_dir)
    assert removed["ok"] is True
    assert removed["assets"] == []

    # Snapshot save, list, diff against __current__, and delete
    s_save = invoke("diff_snapshot", {"action": "save", "site_id": sid, "name": "baseline-1"}, data_dir=data_dir)
    assert s_save["ok"] is True
    s_list = invoke("diff_snapshot", {"action": "list", "site_id": sid}, data_dir=data_dir)
    assert s_list["ok"] is True
    assert any(x["name"] == "baseline-1" for x in s_list["snapshots"])
    invoke("tokens_save", {"site_id": sid, "tokens": {"space_unit": 10}}, data_dir=data_dir)
    s_diff = invoke(
        "diff_snapshot",
        {"action": "diff", "site_id": sid, "from_snapshot": "baseline-1", "to_snapshot": "__current__"},
        data_dir=data_dir,
    )
    assert s_diff["ok"] is True
    assert any(t["token"] == "space_unit" and t["after"] == "10" for t in s_diff["diff"]["tokens_changed"])
    s_del = invoke("diff_snapshot", {"action": "delete", "site_id": sid, "name": "baseline-1"}, data_dir=data_dir)
    assert s_del["ok"] is True

    # Verify fresh subprocess sees persisted SQLite state via JSONL stdin batch
    jsonl_in = "\n".join(
        [
            json.dumps({"request_id": "b1", "tool": "site_get", "arguments": {"site_id": sid}}),
            json.dumps({"request_id": "b2", "tool": "site_get", "arguments": {"site_id": "nonexistent-site"}}),
        ]
    )
    proc = subprocess.run(
        [sys.executable, str(SRC_DIR / "main.py"), "--data-dir", str(data_dir)],
        input=jsonl_in,
        capture_output=True,
        text=True,
        check=True,
    )
    lines = [json.loads(ln) for ln in proc.stdout.strip().splitlines() if ln.strip()]
    assert len(lines) == 2
    assert lines[0]["request_id"] == "b1" and lines[0]["result"]["ok"] is True
    assert lines[0]["result"]["tokens"]["space_unit"] == 10
    assert lines[1]["request_id"] == "b2" and lines[1]["result"]["ok"] is False
    assert lines[1]["result"]["error"]["code"] == "site.not_found"


@pytest.fixture
def call(data_dir, manifest):
    schemas = {t["name"]: t["output_schema"] for t in manifest["tools"]}

    def checked(tool, **args):
        result = invoke(tool, args, data_dir=data_dir)
        _validate_value_against_schema(schemas[tool], result)
        assert len(json.dumps(result, ensure_ascii=False, separators=(",", ":")).encode()) <= MAX_HOST_RESULT_BYTES
        assert result.get("error", {}).get("code") != "studio.internal_error", result
        return result

    return checked


def test_hex_expansion_and_srgb_transfer():
    assert normalize_hex(" #aB3 ") == "#AABB33"
    assert relative_luminance("#0a0a0a") == pytest.approx(10 / 255 / 12.92)
    assert relative_luminance("#0b0b0b") == pytest.approx(((11 / 255 + .055) / 1.055) ** 2.4)
    assert relative_luminance("#f00") == pytest.approx(.2126)
    assert relative_luminance("#0f0") == pytest.approx(.7152)
    assert relative_luminance("#00f") == pytest.approx(.0722)
    assert compute_contrast_ratio("#abc", "#fff") == compute_contrast_ratio("#FFFFFF", "#AABBCC")


@pytest.mark.parametrize("color", ["#12", "#abcd", "112233", "#12345g", "#12345678", "red", "", "#fff;url(x)"])
def test_invalid_color_never_becomes_black(color):
    with pytest.raises(StudioError, match="valid hex"):
        compute_contrast_ratio(color, "#fff")


@pytest.mark.parametrize(("color", "threshold", "flag"), [
    ("#11AD00", 3, "aa_large"), ("#158A00", 4.5, "aa_normal"), ("#0F6800", 7, "aaa_normal"),
])
def test_near_threshold_never_rounds_up(color, threshold, flag):
    report = evaluate_tokens_contrast({"surface": "#fff", "ink": color, "focus_ring": color})
    pair = report["pairs"][0]
    assert pair["ratio"] < threshold == round(pair["ratio"], 2)
    assert not pair[flag]
    if threshold == 3:
        assert not next(p for p in report["pairs"] if p["id"] == "focus_ring_on_surface")["passes"]


def test_focus_inset_and_panel_audited(call):
    saved = call("tokens_save", tokens={"panel": "#fff", "inset": "#fff", "focus_ring": "#FFF"})
    assert saved["tokens"]["panel"] == "#FFFFFF"
    result = call("accessibility_audit")
    assert not result["focus_ring_ok"]
    failures = {i["code"]: i["wcag_criterion"] for i in result["issues"]}
    assert failures["a11y.contrast.focus_ring_on_panel"].startswith("1.4.11")
    assert "a11y.contrast.ink_on_inset" in failures


def test_seo_duplicate_even_if_short_or_filtered(call):
    call("page_save", slug="index", title="A  Page")
    call("page_save", slug="docs", title="a page", canonical_path="/", og_image="missing.png")
    report = call("seo_audit", page_slug="docs")
    assert {i["code"] for i in report["issues"]} >= {
        "seo.title_duplicate", "seo.title_length", "seo.canonical_invalid", "seo.og_image_invalid",
    }
    assert not report["page_reports"][0]["og_complete"]
    assert not report["sitemap_ready"]


def test_heading_assignment_matches_compiled_output(call):
    bundle = call("site_get")
    page = bundle["pages"][0]
    hero, bento, metrics = page["sections"]
    hero["heading"] = "   "
    metrics["kind"] = "hero"
    doc = compile_static_site(bundle)["index.html"]
    assert doc.count("<h1 ") == run_seo_audit(bundle)["page_reports"][0]["h1_count"] == 1
    assert bento["heading"] in doc.split("<h1 ")[1].split("</h1>")[0]
    assert run_accessibility_audit(bundle)["landmarks_ok"]
    bento["visible"] = False
    hero["visible"] = False
    metrics["kind"] = "footer"
    assert "<h1 " not in compile_static_site(bundle)["index.html"]
    assert not run_accessibility_audit(bundle)["landmarks_ok"]
    assert {i["code"] for i in run_accessibility_audit(bundle)["issues"]} >= {
        "a11y.missing_h1", "a11y.empty_main_landmark",
    }


@pytest.mark.parametrize("url", ["javascript:alert(0)", "https://bad:99999", "https://a@b", "https://[",
                                 "https://a/path", "https://a?bad", "https://a\nDisallow: /", "https://a\\evil"])
def test_invalid_origins_rejected_at_creation_and_export(call, url):
    assert not call("site_create", title="Invalid origin", base_url=url)["ok"]
    bundle = call("site_get")
    bundle["site"]["base_url"] = url
    assert not run_seo_audit(bundle)["sitemap_ready"]
    with pytest.raises(StudioError, match="origin"):
        compile_static_site(bundle)


@pytest.mark.parametrize("path", ["//other", "/bad\\file", "/../parent", "/%2e%2e/file", "/a#frag", "/x\nfoo"])
def test_unsafe_canonical_is_not_sitemap_ready(call, path):
    call("page_save", slug="docs", canonical_path=path)
    assert not call("seo_audit")["sitemap_ready"]
    assert call("export_static_site", dry_run=True)["error"]["code"] == "export.invalid_canonical"


def test_export_escapes_html_xml_and_filters_unsafe_links(call):
    payload = '"><script>bad()</script>&'
    call("page_save", slug="index", title=payload, canonical_path="/a&b", meta_description=payload)
    call("asset_register", action="upsert", path="assets/og-launch.png", alt=payload)
    call("section_manage", action="update", page_slug="index", section_id="sec-home-hero",
         cta_label="Click  here!", cta_href="java\nscript:evil", items=[
             {"title": payload, "href": "//outside"}, {"title": "Bad", "href": "/\\outside"},
             {"title": "Good", "href": "https://example.org/a?b=1&z=3"}])
    issues = {i["code"] for i in call("accessibility_audit")["issues"]}
    assert {"a11y.unsafe_href", "a11y.vague_link_text"} <= issues
    files = compile_static_site(call("site_get"))
    doc = files["index.html"]
    assert "<script" not in doc and "outside" not in doc and "script:evil" not in doc
    assert 'property="og:image:alt" content="&quot;&gt;&lt;script&gt;' in doc
    assert 'href="https://example.org/a?b=1&amp;z=3"' in doc
    assert "default-src 'none'" in doc
    assert ET.fromstring(files["sitemap.xml"]).find(".//{*}loc").text == "https://agentrocko.dev/a&b"
    assert len(files["robots.txt"].splitlines()) == 3


@pytest.mark.parametrize("path", [
    "c:relative", "//?/C:/bad", r"\\server\share", "folder/.. /out", "folder/.GiT./out",
    r"folder\..\out", "/mnt//C/out", "/./mnt/c/out", "foo:stream", "dir/NUL.txt", ".rocko",
    "one/Windows/sub", "folder/\x00bad", " exports", "folder/COM1", "E:relative",
])
def test_export_path_aliases_are_rejected(data_dir, path):
    with pytest.raises(StudioError):
        validate_safe_export_dir(path, data_dir=data_dir)


def test_export_rejects_ancestor_link_and_linked_sandbox(call, data_dir):
    target = data_dir / "target"
    target.mkdir()
    exports = data_dir / "exports"
    if os.name == "nt":
        import _winapi
        _winapi.CreateJunction(str(target), str(exports))
    else:
        exports.symlink_to(target, target_is_directory=True)
    try:
        for dest in ["sub/child", str(exports / "sub")]:
            result = call("export_static_site", output_dir=dest)
            assert result["error"]["code"] == "export.symlink_blocked"
        assert call("preflight")["status"] == "degraded"
        assert not list(target.iterdir())
    finally:
        if os.name == "nt":
            exports.rmdir()
        else:
            exports.unlink()


def test_export_prechecks_existing_files_and_filenames(data_dir):
    dest = data_dir / "out"
    dest.mkdir()
    original = data_dir / "note.txt"
    original.write_text("keep")
    (dest / "styles.css").hardlink_to(original)
    for name in ("styles.css", "../oops", "x:stream", "CON.html", "sub/index.html"):
        with pytest.raises(StudioError):
            write_compiled_bundle({"index.html": "new", name: "bad"}, dest)
        assert not (dest / "index.html").exists()
    assert original.read_text() == "keep"


def test_export_manifest_integrity_and_overwrite(call, data_dir):
    out = data_dir / "exports" / "dist"
    for title in ("version one", "version two"):
        call("page_save", slug="index", title=title)
        result = call("export_static_site", output_dir=str(out))
        assert result["exported"] and result["file_count"] == len(list(out.iterdir()))
        assert title in (out / "index.html").read_text(encoding="utf8")
        for f in result["files"]:
            body = (out / f["path"]).read_bytes()
            assert len(body) == f["bytes"]
            assert hashlib.sha256(body).hexdigest() == f["sha256"]


def test_snapshot_order_visibility_and_item_edits(call):
    before = call("site_get")
    secs = before["pages"][0]["sections"]
    call("section_manage", action="reorder", page_slug="index", order=[s["id"] for s in reversed(secs)])
    call("section_manage", action="update", page_slug="index", section_id=secs[0]["id"],
         visible=False, items=[{"title": "Changed"}])
    call("page_save", slug="docs", sort_order=7)
    changed = call("diff_snapshot", action="diff", from_snapshot="snap-initial-launch")["diff"]
    assert changed["pages_changed"] == [{"slug": "docs", "fields": ["sort_order"]}]
    assert changed["sections_reordered"] == ["index"]
    assert changed["sections_changed"] == [
        {"section_id": secs[0]["id"], "page_slug": "index", "fields": ["items", "visible"]}]
    assert "reordered 1" in changed["summary"]
    same = call("diff_snapshot", action="diff", from_snapshot="__current__")["diff"]
    assert not any(v for v in same.values() if isinstance(v, list))
    for name in ["snap-initial-launch", "__current__", "v1-initial-launch"]:
        assert not call("diff_snapshot", action="save", name=name)["ok"]


def test_page_rename_collision_and_brand_link(call):
    assert not call("page_save", slug="index", title="clobber", create_only=True)["ok"]
    assert not call("page_save", slug="missing", new_slug="docs", title="bad")["ok"]
    assert not call("page_save", slug="index", new_slug="docs")["ok"]
    renamed = call("page_save", slug="index", new_slug="home", expected_revision=1)
    assert renamed["page"]["canonical_path"] == "/home.html"
    assert 'class="rws-brand" href="home.html"' in compile_static_site(call("site_get"))["docs.html"]
    diff = call("diff_snapshot", action="diff", from_snapshot="v1-initial-launch")["diff"]
    assert diff["pages_added"] == ["home"] and diff["pages_removed"] == ["index"]
    assert len(diff["sections_added"]) == len(diff["sections_removed"]) == 3


def test_asset_partial_edit_preserves_dimensions_and_role(call):
    updated = call("asset_register", action="upsert", path=r"assets\og-docs.png", alt="Docs")
    assert updated["asset"]["role"] == "og"
    assert updated["asset"]["width"] == 1200
    assert call("asset_register", action="remove", path=r"assets\og-docs.png")["ok"]


@pytest.mark.parametrize(("tool", "args"), [
    ("page_save", {"title": "oops"}),
    ("page_save", {"slug": "!!!", "action": "delete"}),
    ("page_save", {"slug": "nul", "title": "bad"}),
    ("page_save", {"slug": "docs", "expected_revision": True}),
    ("section_manage", {"action": "reorder", "page_slug": "docs", "order": [[]]}),
    ("section_manage", {"action": "add", "kind": "faq", "page_slug": "docs", "items": [{}] * 33}),
    ("section_manage", {"action": "add", "kind": "faq", "page_slug": "docs", "visible": "false"}),
    ("tokens_save", {"tokens": {"font_scale": float("nan")}}),
    ("tokens_save", {"tokens": {"radius_sm": False}}),
    ("tokens_save", {"tokens": {"ink": "#123", "extra": "value"}}),
    ("tokens_save", {"theme_preset": []}),
    ("asset_register", {"action": "upsert", "path": "file.png", "height": 16385}),
    ("component_library", {"action": "save", "kind": "hero", "name": "bad", "template": {"unknown": ""}}),
    ("session_state", {"action": "update", "expected_revision": "1"}),
    ("export_static_site", {"output_dir": "bad", "dry_run": "false"}),
    ("site_list", {"limit": False}),
])
def test_invalid_inputs_do_not_mutate(call, tool, args):
    result = call(tool, **args)
    assert not result["ok"]
    assert call("site_get")["revision"] == call("session_state", action="get")["revision"] == 1


@pytest.mark.parametrize("session", [False, True])
def test_concurrent_revision_check_is_atomic(data_dir, session):
    gate = Barrier(2)

    def write(value):
        gate.wait(timeout=10)
        if session:
            return invoke("session_state", {"action": "update", "expected_revision": 1,
                                            "viewport_px": value}, data_dir=data_dir)
        return invoke("page_save", {"slug": "index", "title": str(value), "expected_revision": 1},
                      data_dir=data_dir)

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(write, [375, 768]))
    assert sum(r["ok"] for r in results) == 1, results
    conflict = next(r for r in results if not r["ok"])
    assert conflict["error"]["code"] == "apps.revision_conflict"
    assert conflict["current_revision"] == 2


def test_db_rollback_and_close_even_on_error(data_dir):
    with pytest.raises(RuntimeError):
        with connect_db(data_dir, write=True) as conn:
            conn.execute("DELETE FROM sites")
            raise RuntimeError("abort")
    with pytest.raises(sqlite3.ProgrammingError):
        conn.execute("SELECT 1")
    with connect_db(data_dir) as reader:
        assert reader.execute("SELECT COUNT(*) FROM sites").fetchone()[0] == 1
    with pytest.raises(sqlite3.ProgrammingError):
        reader.execute("SELECT 1")


def test_switch_site_preserves_valid_active_page(call):
    second = call("site_create", title="Second project")["site"]["id"]
    call("session_state", action="update", active_site_id="agent-rocko-launch", active_page_slug="docs")
    call("diff_snapshot", action="save", name="before", site_id=second)
    assert call("session_state", action="get")["active_page_slug"] == "docs"
    assert call("session_state", action="update", active_site_id=second)["active_page_slug"] == "index"
    call("page_save", site_id="agent-rocko-launch", action="delete", slug="index")
    session = call("session_state", action="get")
    assert (session["active_site_id"], session["active_page_slug"]) == ("agent-rocko-launch", "docs")


def test_oversized_single_section_round_trips_losslessly(call):
    items = [{"title": str(i), "description": "\U0001f984" * 1000} for i in range(32)]
    saved = call("section_manage", action="add", page_slug="index", kind="faq", items=items)
    assert saved["truncated"] and saved["revision"] == 2
    assert call("site_get")["truncated"]
    parts = []
    hashes = set()
    offset = 0
    while True:
        part = call("site_get", chunk_offset=offset)
        hashes.add(part["content_hash"])
        parts.append(part["chunk"])
        if not part["next_offset"]:
            break
        assert part["next_offset"] > offset
        offset = part["next_offset"]
    text = "".join(parts)
    assert hashes == {hashlib.sha256(text.encode()).hexdigest()}
    assert json.loads(text)["pages"][0]["sections"][-1]["items"] == items
    assert call("export_static_site", dry_run=True)["truncated"]


def test_nested_diff_and_recommendation_schema_limits(call, data_dir):
    with connect_db(data_dir, write=True) as conn:
        conn.executemany(
            "INSERT INTO assets VALUES (?, 'agent-rocko-launch', ?, '', 0, 0, 'other', '')",
            [(f"a{i}", f"assets/{i}.png") for i in range(140)])
    result = call("asset_register", action="list")
    assert result["truncated"] and len(result["recommendations"]) == 64
    diff = call("diff_snapshot", action="diff", from_snapshot="v1-initial-launch")
    assert diff["truncated"] and len(diff["diff"]["assets_added"]) == 64
    assert "assets +140" in diff["diff"]["summary"]
    assert call("accessibility_audit")["truncated"]


def test_jsonl_utf8_errors_envelope_and_read_only(data_dir):
    envelopes = [
        {"tool": "page_save", "arguments": {"slug": "index", "title": "\U0001f984\u2028studio"}},
        {"tool": "site_get", "request_id": "r" * 64},
        {"tool": "site_create", "request_id": "x" * 40000, "arguments": {"title": "bad"}},
        {"tool": "site_create", "read_only": True, "arguments": {"title": "bad"}},
        {"tool": "page_save", "arguments": {"slug": "docs", "title": "\ud800"}},
        {"tool": "site_list"},
    ]
    proc = subprocess.run([sys.executable, str(SRC_DIR / "main.py"), "--data-dir", str(data_dir)],
                          input="\n".join(json.dumps(e) for e in envelopes).encode(),
                          capture_output=True, check=True)
    lines = proc.stdout.splitlines(keepends=True)
    assert all(len(line) <= MAX_HOST_RESULT_BYTES for line in lines)
    results = [json.loads(line) for line in lines]
    assert len(results) == len(envelopes)
    assert results[1]["result"]["pages"][0]["title"] == envelopes[0]["arguments"]["title"]
    assert all(not r["ok"] for r in results[2:5])
    assert results[-1]["total"] == 1


def test_w10_apps_root_export_guard(tmp_path: Path) -> None:
    apps_root = tmp_path / "apps"
    own_data = apps_root / "rocko-web-studio" / "data"
    own_ui = apps_root / "rocko-web-studio" / "ui"
    other_ui = apps_root / "rocko-deck-studio" / "ui"
    for d in (own_data, own_ui, other_ui):
        d.mkdir(parents=True, exist_ok=True)
    # Cross-app UI, own UI, and own data root outside exports must all be rejected
    for bad in (other_ui, own_ui, own_data, own_data / "dist", apps_root):
        res = invoke("export_static_site", {"output_dir": str(bad), "dry_run": False}, data_dir=own_data)
        assert res["ok"] is False and res["error"]["code"] == "export.protected_path"
    # Own data/exports subdirectory succeeds
    ok_res = invoke("export_static_site", {"output_dir": str(own_data / "exports" / "site-v1"), "dry_run": False}, data_dir=own_data)
    assert ok_res["ok"] is True and ok_res["exported"] is True
    assert (own_data / "exports" / "site-v1" / "index.html").is_file()
    # External directory outside apps root succeeds
    ext_dir = tmp_path / "external_out"
    ext_res = invoke("export_static_site", {"output_dir": str(ext_dir), "dry_run": False}, data_dir=own_data)
    assert ext_res["ok"] is True and (ext_dir / "index.html").is_file()


def test_w10_host_app_state_revision_bumped_only_on_content_writes(data_dir: Path) -> None:
    # Seed DB first, then attach host-owned app_state table
    assert invoke("site_list", {}, data_dir=data_dir)["ok"] is True
    db_file = data_dir / "app.sqlite3"
    con = sqlite3.connect(str(db_file))
    try:
        con.execute("CREATE TABLE app_state (id INTEGER PRIMARY KEY, state_revision INTEGER NOT NULL DEFAULT 1)")
        con.execute("INSERT INTO app_state (id, state_revision) VALUES (1, 10)")
        con.commit()
    finally:
        con.close()

    def host_rev() -> int:
        c = sqlite3.connect(str(db_file))
        try:
            return int(c.execute("SELECT state_revision FROM app_state WHERE id = 1").fetchone()[0])
        finally:
            c.close()

    # Reads and session_state MUST NOT bump app_state.state_revision
    assert invoke("site_get", {}, data_dir=data_dir)["ok"] is True
    assert invoke("session_state", {"action": "get"}, data_dir=data_dir)["ok"] is True
    assert invoke("session_state", {"action": "update", "viewport_px": 768}, data_dir=data_dir)["ok"] is True
    assert invoke("session_state", {"action": "clear_activity"}, data_dir=data_dir)["ok"] is True
    assert host_rev() == 10

    # Content writes MUST bump app_state.state_revision
    assert invoke("page_save", {"action": "upsert", "slug": "about", "title": "About Page — Local Static Site"}, data_dir=data_dir)["ok"] is True
    assert host_rev() == 11
    assert invoke("section_manage", {"action": "add", "page_slug": "about", "kind": "cta", "heading": "Ship"}, data_dir=data_dir)["ok"] is True
    assert host_rev() == 12
    assert invoke("tokens_save", {"theme_preset": "editorial-paper"}, data_dir=data_dir)["ok"] is True
    assert host_rev() == 13
    assert invoke("asset_register", {"action": "upsert", "path": "assets/logo.png", "alt": "Logo", "width": 64, "height": 64, "role": "icon"}, data_dir=data_dir)["ok"] is True
    assert host_rev() == 14
    saved_preset = invoke("component_library", {"action": "save", "name": "Banner", "kind": "cta", "template": {"heading": "Hi"}}, data_dir=data_dir)
    assert saved_preset["ok"] is True and host_rev() == 15
    assert invoke("component_library", {"action": "delete", "preset_id": saved_preset["preset"]["id"]}, data_dir=data_dir)["ok"] is True
    assert host_rev() == 16
    assert invoke("diff_snapshot", {"action": "save", "name": "w10-snap"}, data_dir=data_dir)["ok"] is True
    assert host_rev() == 17
    assert invoke("diff_snapshot", {"action": "delete", "name": "w10-snap"}, data_dir=data_dir)["ok"] is True
    assert host_rev() == 18
    assert invoke("site_create", {"title": "Second W10 Site"}, data_dir=data_dir)["ok"] is True
    assert host_rev() == 19


def test_w10_ui_items_editor_unsaved_guard_and_920px_breakpoint() -> None:
    app_js = (APP_ROOT / "ui" / "app.js").read_text(encoding="utf-8")
    styles_css = (APP_ROOT / "ui" / "styles.css").read_text(encoding="utf-8")
    # P1-3: renderItemsEditor appends each card into wrap
    editor_block = app_js.split("function renderItemsEditor()", 1)[1].split("function renderTokensInspector()", 1)[0]
    assert "wrap.appendChild(card);" in editor_block
    # P2-10: canLeave unsaved-edits guard wired for switching pages, sections, and sites
    assert "function canLeave()" in app_js
    assert app_js.count("if (!canLeave()) return;") >= 6
    # W10-B #8: 920px mobile pane breakpoint replaces 860px
    assert "@media (max-width: 920px)" in styles_css
    assert "@media (max-width: 860px)" not in styles_css
    # Syntax-check app.js with node if available
    if shutil.which("node"):
        subprocess.run(["node", "--check", str(APP_ROOT / "ui" / "app.js")], check=True)
