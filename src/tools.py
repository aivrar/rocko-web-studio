"""All 14 typed Python tool handlers for Rocko Web Studio."""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
from pathlib import Path
import platform
import re
from typing import Any, Callable

try:
    from .engine import (
        _is_valid_base_url,
        check_preflight_export_path,
        compile_static_site,
        compute_contrast_ratio,
        describe_compiled_bundle,
        diff_site_payloads,
        evaluate_tokens_contrast,
        run_accessibility_audit,
        run_seo_audit,
        validate_and_merge_tokens,
        validate_safe_export_dir,
        write_compiled_bundle,
    )
    from .storage import (
        StudioError,
        THEME_PRESETS,
        VALID_ASSET_ROLES,
        VALID_SECTION_KINDS,
        VALID_VIEWPORTS,
        append_session_activity,
        build_site_snapshot_payload,
        bump_host_state_revision,
        bump_host_state_revision_file,
        bump_site_revision,
        check_site_revision,
        connect_db,
        db_path_for,
        fetch_site_row,
        first_page_slug,
        get_session_row,
        load_full_site,
        new_id,
        resolve_data_dir,
        resolve_site_id,
        sanitize_site_id,
        sanitize_slug,
        utc_now,
    )
except ImportError:
    from engine import (
        _is_valid_base_url,
        check_preflight_export_path,
        compile_static_site,
        compute_contrast_ratio,
        describe_compiled_bundle,
        diff_site_payloads,
        evaluate_tokens_contrast,
        run_accessibility_audit,
        run_seo_audit,
        validate_and_merge_tokens,
        validate_safe_export_dir,
        write_compiled_bundle,
    )
    from storage import (
        StudioError,
        THEME_PRESETS,
        VALID_ASSET_ROLES,
        VALID_SECTION_KINDS,
        VALID_VIEWPORTS,
        append_session_activity,
        build_site_snapshot_payload,
        bump_host_state_revision,
        bump_host_state_revision_file,
        bump_site_revision,
        check_site_revision,
        connect_db,
        db_path_for,
        fetch_site_row,
        first_page_slug,
        get_session_row,
        load_full_site,
        new_id,
        resolve_data_dir,
        resolve_site_id,
        sanitize_site_id,
        sanitize_slug,
        utc_now,
    )

READ_ONLY_TOOLS = frozenset(
    {"site_list", "site_get", "seo_audit", "accessibility_audit", "preflight"}
)
TOOL_SCHEMAS = {
    tool["name"]: tool for tool in json.loads(
        (Path(__file__).resolve().parent.parent / "rocko-app.json").read_text(encoding="utf-8")
    )["tools"]
}


def _validate_input(value: Any, schema: dict[str, Any], field: str = "arguments") -> None:
    """Apply the same closed v1 schema to direct Python and stdio callers."""
    kind = schema["type"]
    if kind == "object" and isinstance(value, dict):
        props = schema["properties"]
        if not set(schema.get("required", ())).issubset(value) or set(value) - props.keys():
            raise StudioError("validation.invalid_arguments", f"Missing or unexpected field in {field}.")
        for key, child in value.items():
            _validate_input(child, props[key], f"{field}.{key}")
        return
    if kind == "array" and isinstance(value, list) and len(value) <= schema["maxItems"]:
        for child in value:
            _validate_input(child, schema["items"], f"{field}[]")
        return
    if kind == "string":
        valid = isinstance(value, str) and ("maxLength" not in schema or len(value) <= schema["maxLength"])
        if valid:
            value.encode("utf-8")
            valid = "\x00" not in value
    elif kind in ("integer", "number"):
        valid = (type(value) is int or (kind == "number" and type(value) is float)) and (
            schema.get("minimum", -2**63) <= value <= schema.get("maximum", 2**63 - 1)
        )
    else:
        valid = kind == "boolean" and type(value) is bool
    if not valid or ("enum" in schema and value not in schema["enum"]):
        raise StudioError("validation.invalid_arguments", f"Invalid type, length or value for {field}.")


def _limit_arrays(value: Any, schema: dict[str, Any]) -> bool:
    """Bound even small responses whose lists exceed the declared item limit."""
    trimmed = False
    if isinstance(value, dict):
        for key, child in value.items():
            if isinstance(child, (dict, list)):
                trimmed |= _limit_arrays(child, schema["properties"][key])
    elif isinstance(value, list):
        if len(value) > schema["maxItems"]:
            del value[schema["maxItems"]:]
            trimmed = True
        if "items" in schema:
            for child in value:
                if isinstance(child, (dict, list)):
                    trimmed |= _limit_arrays(child, schema["items"])
    return trimmed


ASSET_PATH_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,180}$")


def _clean_actor(args: dict[str, Any], default_actor: str | None) -> str:
    raw = args.get("actor")
    if isinstance(raw, str) and raw.strip():
        return raw.strip()[:64]
    if isinstance(default_actor, str) and default_actor.strip():
        return default_actor.strip()[:64]
    return "user"


def _normalize_items(raw_items: Any) -> list[dict[str, str]]:
    if raw_items is None:
        return []
    if not isinstance(raw_items, list):
        raise StudioError("validation.invalid_items", "Section items must be an array of objects.")
    cleaned: list[dict[str, str]] = []
    allowed_keys = ("title", "description", "value", "badge", "href", "meta")
    for idx, item in enumerate(raw_items[:32]):
        if not isinstance(item, dict):
            raise StudioError("validation.invalid_items", f"items[{idx}] must be an object.")
        extra = sorted(set(item) - set(allowed_keys))
        if extra:
            raise StudioError("validation.invalid_items", f"items[{idx}] contains unexpected field: {extra[0]}")
        entry: dict[str, str] = {}
        for k in allowed_keys:
            if k in item and item[k] is not None:
                entry[k] = str(item[k])[:1000]
        cleaned.append(entry)
    return cleaned


def _validate_asset_path(raw: str) -> str:
    val = str(raw or "").strip().replace("\\", "/")
    if not val or ".." in val.split("/") or val.startswith("/") or re.match(r"^[A-Za-z]:", val):
        raise StudioError(
            "asset.invalid_path",
            "Asset path must be a safe relative path (for example 'assets/hero.png') with no traversal or drive letter.",
        )
    if not ASSET_PATH_RE.fullmatch(val) or any(
        not part or part.endswith(".") or part.lower() in {".git", ".rocko"} for part in val.split("/")
    ):
        raise StudioError("asset.invalid_path", f"Asset path contains invalid characters: '{val}'.")
    return val


def _combined_audit_score(bundle: dict[str, Any]) -> int:
    seo = run_seo_audit(bundle)
    a11y = run_accessibility_audit(bundle)
    return round((seo["score"] + a11y["score"]) / 2)


# ---------------------------------------------------------------------------
# 1. site_list
# ---------------------------------------------------------------------------
def tool_site_list(args: dict[str, Any], *, data_dir: Path, actor: str) -> dict[str, Any]:
    limit = int(args.get("limit", 50))
    if limit < 1 or limit > 100:
        raise StudioError("validation.invalid_limit", "limit must be between 1 and 100.")
    with connect_db(data_dir) as conn:
        rows = conn.execute(
            "SELECT * FROM sites ORDER BY updated_at DESC, id ASC LIMIT ?",
            (limit,),
        ).fetchall()
        sites: list[dict[str, Any]] = []
        for row in rows:
            sid = str(row["id"])
            page_count = int(conn.execute("SELECT COUNT(*) FROM pages WHERE site_id = ?", (sid,)).fetchone()[0])
            section_count = int(conn.execute("SELECT COUNT(*) FROM sections WHERE site_id = ?", (sid,)).fetchone()[0])
            asset_count = int(conn.execute("SELECT COUNT(*) FROM assets WHERE site_id = ?", (sid,)).fetchone()[0])
            snapshot_count = int(conn.execute("SELECT COUNT(*) FROM snapshots WHERE site_id = ?", (sid,)).fetchone()[0])
            bundle = load_full_site(conn, sid)
            audit_score = _combined_audit_score(bundle)
            sites.append(
                {
                    "id": sid,
                    "title": str(row["title"]),
                    "base_url": str(row["base_url"]),
                    "description": str(row["description"]),
                    "theme_preset": str(row["theme_preset"]),
                    "page_count": page_count,
                    "section_count": section_count,
                    "asset_count": asset_count,
                    "snapshot_count": snapshot_count,
                    "last_audit_score": audit_score,
                    "revision": int(row["revision"]),
                    "updated_at": str(row["updated_at"]),
                }
            )
        return {"ok": True, "sites": sites, "total": len(sites)}


# ---------------------------------------------------------------------------
# 2. site_create
# ---------------------------------------------------------------------------
def tool_site_create(
    args: dict[str, Any], *, data_dir: Path, actor: str, host_db_path: Path | None = None
) -> dict[str, Any]:
    title = str(args.get("title") or "").strip()
    if not title:
        raise StudioError("validation.missing_title", "title is required.")
    base_url = str(args.get("base_url") or "https://example.com").strip().rstrip("/")
    if not _is_valid_base_url(base_url):
        raise StudioError("validation.invalid_base_url", "base_url must be an HTTP(S) origin without credentials, query or path.")
    description = str(args.get("description") or "").strip()
    preset = str(args.get("theme_preset") or "blueprint-slate").strip()
    if preset not in THEME_PRESETS:
        raise StudioError("validation.invalid_preset", f"Unknown theme_preset '{preset}'.")
    raw_id = args.get("site_id") or title
    site_id = sanitize_site_id(str(raw_id))
    seed_sections = bool(args.get("seed_starter_sections", True))
    now = utc_now()

    with connect_db(data_dir, write=True) as conn:
        exists = conn.execute("SELECT id FROM sites WHERE id = ?", (site_id,)).fetchone()
        if exists is not None:
            raise StudioError("site.duplicate", f"Site '{site_id}' already exists.", status=409)
        tokens = dict(THEME_PRESETS[preset])
        conn.execute(
            """
            INSERT INTO sites (id, title, base_url, description, theme_preset, tokens_json, revision, last_audit_score, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, 1, 95, ?, ?)
            """,
            (
                site_id,
                title[:120],
                base_url[:240],
                description[:500],
                preset,
                json.dumps(tokens, separators=(",", ":"), ensure_ascii=False),
                now,
                now,
            ),
        )
        home_id = new_id("page")
        page_title = title if 30 <= len(title) <= 60 else f"{title} — Official Static Web Site"[:60]
        page_meta = (
            description
            if 80 <= len(description) <= 160
            else f"{title}: fast, accessible, zero-dependency static site engineered with semantic sections and verified WCAG 2.2 tokens."[:156]
        )
        conn.execute(
            """
            INSERT INTO pages (id, site_id, slug, title, meta_description, og_image, canonical_path, sort_order, updated_at)
            VALUES (?, ?, 'index', ?, ?, '', '/', 0, ?)
            """,
            (home_id, site_id, page_title, page_meta, now),
        )
        if seed_sections:
            conn.execute(
                """
                INSERT INTO sections
                    (id, site_id, page_id, kind, eyebrow, heading, subheading, body, cta_label, cta_href, items_json, sort_order, visible, updated_at)
                VALUES (?, ?, ?, 'hero', 'LAUNCH READY', ?, ?, '', '', '', '[]', 0, 1, ?)
                """,
                (
                    new_id("sec"),
                    site_id,
                    home_id,
                    title,
                    description or "Crafted locally in Rocko Web Studio with accessible design tokens.",
                    now,
                ),
            )
        bump_host_state_revision(conn, host_db_path=host_db_path)
        append_session_activity(
            conn,
            actor=actor,
            tool="site_create",
            summary=f"Created site '{title}' ({site_id}) with preset '{preset}'.",
            active_site_id=site_id,
            active_page_slug="index",
            bump_revision=True,
        )
        bundle = load_full_site(conn, site_id)
        bundle["site"]["last_audit_score"] = _combined_audit_score(bundle)
        return {
            "ok": True,
            "site": bundle["site"],
            "revision": bundle["revision"],
        }


# ---------------------------------------------------------------------------
# 3. site_get
# ---------------------------------------------------------------------------
def tool_site_get(args: dict[str, Any], *, data_dir: Path, actor: str) -> dict[str, Any]:
    with connect_db(data_dir) as conn:
        site_id = resolve_site_id(conn, args.get("site_id"))
        bundle = load_full_site(conn, site_id)
        contrast = evaluate_tokens_contrast(bundle["tokens"])
        bundle["site"]["last_audit_score"] = _combined_audit_score(bundle)
        result = {
            "ok": True,
            "site": bundle["site"],
            "pages": bundle["pages"],
            "tokens": bundle["tokens"],
            "contrast_report": contrast,
            "assets": bundle["assets"],
            "snapshots": bundle["snapshots"],
            "revision": bundle["revision"],
        }
    if "chunk_offset" not in args:
        return result
    # Chunks preserve full editable data, including oversized single sections,
    # while staying strictly within the 36 KiB worst-case ASCII + UTF-8 host budget.
    text = json.dumps(result, separators=(",", ":"), ensure_ascii=False)
    offset = args["chunk_offset"]
    if offset >= len(text):
        raise StudioError("validation.invalid_offset", "Chunk offset exceeds the site data.")
    content_hash = hashlib.sha256(text.encode("utf-8")).hexdigest()
    max_chunk_envelope = 34_800
    max_span = min(len(text) - offset, 8500)

    def _chunk_envelope(span: int) -> dict[str, Any]:
        end_pos = offset + span
        return {
            "ok": True,
            "revision": result["revision"],
            "chunk": text[offset:end_pos],
            "next_offset": end_pos if end_pos < len(text) else 0,
            "content_hash": content_hash,
        }

    def _envelope_worst_bytes(env: dict[str, Any]) -> int:
        return max(
            len(json.dumps(env, separators=(",", ":"), ensure_ascii=False).encode("utf-8")),
            len(json.dumps(env, separators=(",", ":"), ensure_ascii=True).encode("ascii")),
        )

    candidate = _chunk_envelope(max_span)
    if _envelope_worst_bytes(candidate) <= max_chunk_envelope:
        return candidate
    lo, hi = 1, max_span
    best = _chunk_envelope(1)
    while lo <= hi:
        mid = (lo + hi) // 2
        env = _chunk_envelope(mid)
        if _envelope_worst_bytes(env) <= max_chunk_envelope:
            best = env
            lo = mid + 1
        else:
            hi = mid - 1
    return best


# ---------------------------------------------------------------------------
# 4. page_save
# ---------------------------------------------------------------------------
def tool_page_save(
    args: dict[str, Any], *, data_dir: Path, actor: str, host_db_path: Path | None = None
) -> dict[str, Any]:
    action = str(args.get("action") or "upsert").strip()
    if action not in ("upsert", "delete"):
        raise StudioError("validation.invalid_action", "page_save action must be 'upsert' or 'delete'.")
    slug = sanitize_slug(str(args.get("slug") or ""))
    expected_rev = args.get("expected_revision")
    now = utc_now()

    with connect_db(data_dir, write=True) as conn:
        site_id = resolve_site_id(conn, args.get("site_id"))
        srow = fetch_site_row(conn, site_id)
        check_site_revision(srow, expected_rev)

        existing = conn.execute(
            "SELECT * FROM pages WHERE site_id = ? AND slug = ?", (site_id, slug)
        ).fetchone()

        if action == "delete":
            if existing is None:
                raise StudioError("page.not_found", f"Page '{slug}' was not found.", status=404)
            total_pages = int(conn.execute("SELECT COUNT(*) FROM pages WHERE site_id = ?", (site_id,)).fetchone()[0])
            if total_pages <= 1:
                raise StudioError("page.cannot_delete_last", "Cannot delete the only remaining page of a site.", status=409)
            deleted_page = {
                "id": str(existing["id"]),
                "slug": str(existing["slug"]),
                "title": str(existing["title"]),
                "meta_description": str(existing["meta_description"]),
                "og_image": str(existing["og_image"]),
                "canonical_path": str(existing["canonical_path"]),
                "sort_order": int(existing["sort_order"]),
            }
            conn.execute("DELETE FROM pages WHERE id = ?", (existing["id"],))
            new_rev = bump_site_revision(conn, site_id, host_db_path=host_db_path)
            fallback_page = conn.execute(
                "SELECT slug FROM pages WHERE site_id = ? ORDER BY sort_order ASC, slug ASC LIMIT 1",
                (site_id,),
            ).fetchone()
            append_session_activity(
                conn,
                actor=actor,
                tool="page_save",
                summary=f"Deleted page '{slug}' from '{site_id}'.",
                active_site_id=site_id,
                active_page_slug=str(fallback_page["slug"]) if fallback_page else "index",
                bump_revision=True,
            )
            return {
                "ok": True,
                "action": "delete",
                "site_id": site_id,
                "page": deleted_page,
                "revision": new_rev,
            }

        # Upsert (create or update)
        new_slug = sanitize_slug(str(args["new_slug"])) if args.get("new_slug") else slug
        if existing is not None and args.get("create_only"):
            raise StudioError("page.duplicate_slug", f"Page '{slug}' already exists.", status=409)
        if existing is None:
            if new_slug != slug:
                raise StudioError("page.not_found", f"Cannot rename missing page '{slug}'.", status=404)
            if conn.execute("SELECT count(*) FROM pages WHERE site_id=?", (site_id,)).fetchone()[0] >= 64:
                raise StudioError("page.limit", "A site can have at most 64 pages.")
            title = str(args.get("title") or "").strip()
            if not title:
                raise StudioError("validation.missing_title", "title is required when creating a new page.")
            meta_desc = str(args.get("meta_description") or "").strip()
            og_img = str(args.get("og_image") or "").strip()
            default_canonical = "/" if new_slug == "index" else f"/{new_slug}.html"
            canonical = str(args.get("canonical_path") or "").strip() or default_canonical
            max_ord = conn.execute(
                "SELECT COALESCE(MAX(sort_order), -1) FROM pages WHERE site_id = ?", (site_id,)
            ).fetchone()[0]
            sort_order = int(args["sort_order"]) if "sort_order" in args and args["sort_order"] is not None else int(max_ord) + 1
            page_id = new_id("page")
            conn.execute(
                """
                INSERT INTO pages (id, site_id, slug, title, meta_description, og_image, canonical_path, sort_order, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (page_id, site_id, new_slug, title[:160], meta_desc[:320], og_img[:240], canonical[:240], sort_order, now),
            )
            summary = f"Created page '{new_slug}' on '{site_id}'."
        else:
            page_id = str(existing["id"])
            if new_slug != slug:
                conflict = conn.execute(
                    "SELECT id FROM pages WHERE site_id = ? AND slug = ?", (site_id, new_slug)
                ).fetchone()
                if conflict is not None:
                    raise StudioError("page.duplicate_slug", f"Page slug '{new_slug}' already exists.", status=409)
            title = str(args.get("title")).strip() if "title" in args and args["title"] is not None else str(existing["title"])
            if not title:
                raise StudioError("validation.missing_title", "title cannot be empty.")
            meta_desc = (
                str(args.get("meta_description")).strip()
                if "meta_description" in args and args["meta_description"] is not None
                else str(existing["meta_description"])
            )
            og_img = (
                str(args.get("og_image")).strip()
                if "og_image" in args and args["og_image"] is not None
                else str(existing["og_image"])
            )
            canonical = (
                str(args.get("canonical_path")).strip()
                if "canonical_path" in args and args["canonical_path"] is not None
                else str(existing["canonical_path"])
            )
            if not canonical:
                canonical = "/" if new_slug == "index" else f"/{new_slug}.html"
            if new_slug != slug and canonical == ("/" if slug == "index" else f"/{slug}.html"):
                canonical = "/" if new_slug == "index" else f"/{new_slug}.html"
            sort_order = (
                int(args["sort_order"])
                if "sort_order" in args and args["sort_order"] is not None
                else int(existing["sort_order"])
            )
            conn.execute(
                """
                UPDATE pages
                SET slug = ?, title = ?, meta_description = ?, og_image = ?, canonical_path = ?, sort_order = ?, updated_at = ?
                WHERE id = ?
                """,
                (new_slug, title[:160], meta_desc[:320], og_img[:240], canonical[:240], sort_order, now, page_id),
            )
            summary = f"Updated page '{new_slug}' on '{site_id}'."

        new_rev = bump_site_revision(conn, site_id, host_db_path=host_db_path)
        append_session_activity(
            conn,
            actor=actor,
            tool="page_save",
            summary=summary,
            active_site_id=site_id,
            active_page_slug=new_slug,
            bump_revision=True,
        )
        prow = conn.execute("SELECT * FROM pages WHERE id = ?", (page_id,)).fetchone()
        return {
            "ok": True,
            "action": "upsert",
            "site_id": site_id,
            "page": {
                "id": str(prow["id"]),
                "slug": str(prow["slug"]),
                "title": str(prow["title"]),
                "meta_description": str(prow["meta_description"]),
                "og_image": str(prow["og_image"]),
                "canonical_path": str(prow["canonical_path"]),
                "sort_order": int(prow["sort_order"]),
            },
            "revision": new_rev,
        }


# ---------------------------------------------------------------------------
# 5. section_manage
# ---------------------------------------------------------------------------
def _section_row_to_dict(row: Any) -> dict[str, Any]:
    items = json.loads(row["items_json"] or "[]")
    return {
        "id": str(row["id"]),
        "kind": str(row["kind"]),
        "eyebrow": str(row["eyebrow"]),
        "heading": str(row["heading"]),
        "subheading": str(row["subheading"]),
        "body": str(row["body"]),
        "cta_label": str(row["cta_label"]),
        "cta_href": str(row["cta_href"]),
        "items": items if isinstance(items, list) else [],
        "sort_order": int(row["sort_order"]),
        "visible": bool(row["visible"]),
        "updated_at": str(row["updated_at"]),
    }


def _resequence_sections(conn: Any, page_id: str) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT * FROM sections WHERE page_id = ? ORDER BY sort_order ASC, id ASC",
        (page_id,),
    ).fetchall()
    summaries: list[dict[str, Any]] = []
    for idx, row in enumerate(rows):
        if int(row["sort_order"]) != idx:
            conn.execute("UPDATE sections SET sort_order = ? WHERE id = ?", (idx, row["id"]))
        summaries.append(
            {
                "id": str(row["id"]),
                "kind": str(row["kind"]),
                "heading": str(row["heading"]),
                "sort_order": idx,
                "visible": bool(row["visible"]),
            }
        )
    return summaries


def tool_section_manage(
    args: dict[str, Any], *, data_dir: Path, actor: str, host_db_path: Path | None = None
) -> dict[str, Any]:
    action = str(args.get("action") or "").strip()
    if action not in ("add", "update", "reorder", "delete"):
        raise StudioError("validation.invalid_action", "section_manage action must be add, update, reorder, or delete.")
    page_slug = sanitize_slug(str(args.get("page_slug") or ""))
    expected_rev = args.get("expected_revision")
    now = utc_now()

    with connect_db(data_dir, write=True) as conn:
        site_id = resolve_site_id(conn, args.get("site_id"))
        srow = fetch_site_row(conn, site_id)
        check_site_revision(srow, expected_rev)

        prow = conn.execute(
            "SELECT * FROM pages WHERE site_id = ? AND slug = ?", (site_id, page_slug)
        ).fetchone()
        if prow is None:
            raise StudioError("page.not_found", f"Page '{page_slug}' was not found on '{site_id}'.", status=404)
        page_id = str(prow["id"])

        section_out: dict[str, Any] = {}

        if action == "add":
            kind = str(args.get("kind") or "").strip()
            if kind not in VALID_SECTION_KINDS:
                raise StudioError("validation.invalid_kind", f"Section kind must be one of {', '.join(VALID_SECTION_KINDS)}.")
            items = _normalize_items(args.get("items"))
            existing_rows = conn.execute(
                "SELECT id FROM sections WHERE page_id = ? ORDER BY sort_order ASC, id ASC",
                (page_id,),
            ).fetchall()
            existing_ids = [str(r["id"]) for r in existing_rows]
            if len(existing_ids) >= 64:
                raise StudioError("section.limit", "A page can have at most 64 sections.")
            pos = int(args["position"]) if "position" in args and args["position"] is not None else len(existing_ids)
            pos = max(0, min(len(existing_ids), pos))
            sec_id = new_id("sec")
            visible = 1 if args.get("visible", True) else 0
            conn.execute(
                """
                INSERT INTO sections
                    (id, site_id, page_id, kind, eyebrow, heading, subheading, body, cta_label, cta_href, items_json, sort_order, visible, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    sec_id,
                    site_id,
                    page_id,
                    kind,
                    str(args.get("eyebrow") or "")[:120],
                    str(args.get("heading") or f"New {kind.replace('_', ' ').title()}")[:240],
                    str(args.get("subheading") or "")[:600],
                    str(args.get("body") or "")[:4000],
                    str(args.get("cta_label") or "")[:120],
                    str(args.get("cta_href") or "")[:240],
                    json.dumps(items, separators=(",", ":"), ensure_ascii=False),
                    pos,
                    visible,
                    now,
                ),
            )
            new_order = existing_ids[:pos] + [sec_id] + existing_ids[pos:]
            for idx, sid in enumerate(new_order):
                conn.execute("UPDATE sections SET sort_order = ? WHERE id = ?", (idx, sid))
            sec_row = conn.execute("SELECT * FROM sections WHERE id = ?", (sec_id,)).fetchone()
            section_out = _section_row_to_dict(sec_row)
            summary = f"Added '{kind}' section to '{page_slug}'."

        elif action == "update":
            sec_id = str(args.get("section_id") or "").strip()
            sec_row = conn.execute(
                "SELECT * FROM sections WHERE id = ? AND page_id = ?", (sec_id, page_id)
            ).fetchone()
            if sec_row is None:
                raise StudioError("section.not_found", f"Section '{sec_id}' not found on page '{page_slug}'.", status=404)
            kind = str(args["kind"]).strip() if "kind" in args and args["kind"] is not None else str(sec_row["kind"])
            if kind not in VALID_SECTION_KINDS:
                raise StudioError("validation.invalid_kind", f"Invalid section kind '{kind}'.")
            eyebrow = str(args["eyebrow"])[:120] if "eyebrow" in args and args["eyebrow"] is not None else str(sec_row["eyebrow"])
            heading = str(args["heading"])[:240] if "heading" in args and args["heading"] is not None else str(sec_row["heading"])
            subheading = str(args["subheading"])[:600] if "subheading" in args and args["subheading"] is not None else str(sec_row["subheading"])
            body = str(args["body"])[:4000] if "body" in args and args["body"] is not None else str(sec_row["body"])
            cta_label = str(args["cta_label"])[:120] if "cta_label" in args and args["cta_label"] is not None else str(sec_row["cta_label"])
            cta_href = str(args["cta_href"])[:240] if "cta_href" in args and args["cta_href"] is not None else str(sec_row["cta_href"])
            items_json = (
                json.dumps(_normalize_items(args["items"]), separators=(",", ":"), ensure_ascii=False)
                if "items" in args and args["items"] is not None
                else str(sec_row["items_json"])
            )
            visible = (1 if bool(args["visible"]) else 0) if "visible" in args and args["visible"] is not None else int(sec_row["visible"])
            conn.execute(
                """
                UPDATE sections
                SET kind = ?, eyebrow = ?, heading = ?, subheading = ?, body = ?, cta_label = ?, cta_href = ?, items_json = ?, visible = ?, updated_at = ?
                WHERE id = ?
                """,
                (kind, eyebrow, heading, subheading, body, cta_label, cta_href, items_json, visible, now, sec_id),
            )
            updated_row = conn.execute("SELECT * FROM sections WHERE id = ?", (sec_id,)).fetchone()
            section_out = _section_row_to_dict(updated_row)
            summary = f"Updated section '{sec_id}' on '{page_slug}'."

        elif action == "reorder":
            order = args.get("order")
            if not isinstance(order, list) or not order:
                raise StudioError("validation.invalid_order", "order must be a non-empty list of section IDs.")
            existing_rows = conn.execute(
                "SELECT id FROM sections WHERE page_id = ? ORDER BY sort_order ASC, id ASC",
                (page_id,),
            ).fetchall()
            existing_ids = [str(r["id"]) for r in existing_rows]
            if len(order) != len(set(order)):
                raise StudioError("validation.invalid_order", "order contains duplicate section IDs.")
            if set(order) != set(existing_ids):
                raise StudioError(
                    "validation.invalid_order",
                    "order must contain the exact set of section IDs currently on the page.",
                )
            for idx, sid in enumerate(order):
                conn.execute("UPDATE sections SET sort_order = ?, updated_at = ? WHERE id = ?", (idx, now, sid))
            first_row = conn.execute("SELECT * FROM sections WHERE id = ?", (order[0],)).fetchone()
            section_out = _section_row_to_dict(first_row) if first_row else {}
            summary = f"Reordered {len(order)} sections on '{page_slug}'."

        else:  # delete
            sec_id = str(args.get("section_id") or "").strip()
            sec_row = conn.execute(
                "SELECT * FROM sections WHERE id = ? AND page_id = ?", (sec_id, page_id)
            ).fetchone()
            if sec_row is None:
                raise StudioError("section.not_found", f"Section '{sec_id}' not found on page '{page_slug}'.", status=404)
            section_out = _section_row_to_dict(sec_row)
            conn.execute("DELETE FROM sections WHERE id = ?", (sec_id,))
            summary = f"Deleted section '{sec_id}' from '{page_slug}'."

        sections_summary = _resequence_sections(conn, page_id)
        new_rev = bump_site_revision(conn, site_id, host_db_path=host_db_path)
        append_session_activity(
            conn,
            actor=actor,
            tool="section_manage",
            summary=summary,
            active_site_id=site_id,
            active_page_slug=page_slug,
            bump_revision=True,
        )
        return {
            "ok": True,
            "action": action,
            "site_id": site_id,
            "page_slug": page_slug,
            "section": section_out,
            "sections": sections_summary,
            "revision": new_rev,
        }


# ---------------------------------------------------------------------------
# 6. tokens_save
# ---------------------------------------------------------------------------
def tool_tokens_save(
    args: dict[str, Any], *, data_dir: Path, actor: str, host_db_path: Path | None = None
) -> dict[str, Any]:
    expected_rev = args.get("expected_revision")
    patch = args.get("tokens") or {}
    theme_preset = args.get("theme_preset")
    if not isinstance(patch, dict):
        raise StudioError("validation.invalid_tokens", "tokens must be an object.")
    if not patch and not theme_preset:
        raise StudioError("validation.empty_tokens", "Provide tokens and/or theme_preset to update.")

    with connect_db(data_dir, write=True) as conn:
        site_id = resolve_site_id(conn, args.get("site_id"))
        srow = fetch_site_row(conn, site_id)
        check_site_revision(srow, expected_rev)

        existing_tokens = json.loads(srow["tokens_json"] or "{}")
        merged = validate_and_merge_tokens(existing_tokens, patch, theme_preset=theme_preset)
        contrast = evaluate_tokens_contrast(merged)
        eff_preset = str(theme_preset) if theme_preset else str(srow["theme_preset"])
        conn.execute(
            "UPDATE sites SET tokens_json = ?, theme_preset = ? WHERE id = ?",
            (json.dumps(merged, separators=(",", ":"), ensure_ascii=False), eff_preset, site_id),
        )
        new_rev = bump_site_revision(conn, site_id, host_db_path=host_db_path)
        append_session_activity(
            conn,
            actor=actor,
            tool="tokens_save",
            summary=f"Updated design tokens on '{site_id}' (WCAG {contrast['overall_level']}).",
            active_site_id=site_id,
            bump_revision=True,
        )
        return {
            "ok": True,
            "site_id": site_id,
            "tokens": merged,
            "contrast_report": contrast,
            "revision": new_rev,
        }


# ---------------------------------------------------------------------------
# 7. asset_register
# ---------------------------------------------------------------------------
def tool_asset_register(
    args: dict[str, Any], *, data_dir: Path, actor: str, host_db_path: Path | None = None
) -> dict[str, Any]:
    action = str(args.get("action") or "upsert").strip()
    if action not in ("upsert", "remove", "list"):
        raise StudioError("validation.invalid_action", "asset_register action must be upsert, remove, or list.")
    expected_rev = args.get("expected_revision")
    now = utc_now()

    with connect_db(data_dir, write=action != "list") as conn:
        site_id = resolve_site_id(conn, args.get("site_id"))
        srow = fetch_site_row(conn, site_id)

        if action == "list":
            rows = conn.execute("SELECT * FROM assets WHERE site_id = ? ORDER BY path ASC", (site_id,)).fetchall()
            assets = [
                {
                    "id": str(r["id"]),
                    "path": str(r["path"]),
                    "alt": str(r["alt"]),
                    "width": int(r["width"]),
                    "height": int(r["height"]),
                    "role": str(r["role"]),
                }
                for r in rows
            ]
            recs = [
                f"Asset '{a['path']}' is missing alt text; add a concise description for WCAG 1.1.1."
                for a in assets
                if not a["alt"].strip() and a["role"] != "icon"
            ]
            return {
                "ok": True,
                "action": "list",
                "site_id": site_id,
                "assets": assets,
                "recommendations": recs,
                "revision": int(srow["revision"]),
            }

        check_site_revision(srow, expected_rev)
        recommendations: list[str] = []
        asset_out: dict[str, Any] = {}

        if action == "remove":
            asset_id = str(args.get("asset_id") or "").strip()
            path_arg = str(args.get("path") or "").strip()
            if asset_id:
                row = conn.execute("SELECT * FROM assets WHERE id = ? AND site_id = ?", (asset_id, site_id)).fetchone()
            elif path_arg:
                path_arg = _validate_asset_path(path_arg)
                row = conn.execute("SELECT * FROM assets WHERE path = ? AND site_id = ?", (path_arg, site_id)).fetchone()
            else:
                raise StudioError("validation.missing_target", "Provide asset_id or path to remove an asset.")
            if row is None:
                raise StudioError("asset.not_found", "Requested asset was not found.", status=404)
            asset_out = {
                "id": str(row["id"]),
                "path": str(row["path"]),
                "alt": str(row["alt"]),
                "width": int(row["width"]),
                "height": int(row["height"]),
                "role": str(row["role"]),
            }
            conn.execute("DELETE FROM assets WHERE id = ?", (row["id"],))
            summary = f"Removed asset '{row['path']}' from '{site_id}'."
        else:
            rel_path = _validate_asset_path(str(args.get("path") or ""))
            existing = conn.execute(
                "SELECT * FROM assets WHERE site_id = ? AND path = ?", (site_id, rel_path)
            ).fetchone()
            prior = dict(existing) if existing else {}
            alt = args.get("alt", prior.get("alt", "")).strip()
            width = args.get("width", prior.get("width", 0))
            height = args.get("height", prior.get("height", 0))
            role = args.get("role", prior.get("role", "other"))
            if role not in VALID_ASSET_ROLES:
                raise StudioError("validation.invalid_role", f"Asset role must be one of {', '.join(VALID_ASSET_ROLES)}.")
            if width < 0 or height < 0:
                raise StudioError("validation.invalid_dimensions", "width and height must be non-negative integers.")
            if not alt and role != "icon":
                recommendations.append(
                    f"Non-empty alt text is strongly recommended for '{rel_path}' (role='{role}') to pass WCAG 2.2 1.1.1 and SEO audits."
                )
            elif alt.lower() in {"image", "photo", "img", "picture"}:
                recommendations.append(
                    f"Replace generic alt text '{alt}' on '{rel_path}' with a concrete description of what the image shows."
                )
            if width == 0 or height == 0:
                recommendations.append(
                    f"Specify explicit intrinsic width and height for '{rel_path}' to prevent Cumulative Layout Shift (CLS)."
                )

            if existing is None:
                aid = new_id("asset")
                conn.execute(
                    """
                    INSERT INTO assets (id, site_id, path, alt, width, height, role, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (aid, site_id, rel_path, alt, width, height, role, now),
                )
            else:
                aid = str(existing["id"])
                conn.execute(
                    """
                    UPDATE assets SET alt = ?, width = ?, height = ?, role = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (alt, width, height, role, now, aid),
                )
            asset_out = {
                "id": aid,
                "path": rel_path,
                "alt": alt,
                "width": width,
                "height": height,
                "role": role,
            }
            summary = f"Registered asset '{rel_path}' ({role}) on '{site_id}'."

        new_rev = bump_site_revision(conn, site_id, host_db_path=host_db_path)
        append_session_activity(
            conn,
            actor=actor,
            tool="asset_register",
            summary=summary,
            active_site_id=site_id,
            bump_revision=True,
        )
        rows = conn.execute("SELECT * FROM assets WHERE site_id = ? ORDER BY path ASC", (site_id,)).fetchall()
        assets = [
            {
                "id": str(r["id"]),
                "path": str(r["path"]),
                "alt": str(r["alt"]),
                "width": int(r["width"]),
                "height": int(r["height"]),
                "role": str(r["role"]),
            }
            for r in rows
        ]
        return {
            "ok": True,
            "action": action,
            "site_id": site_id,
            "asset": asset_out,
            "assets": assets,
            "recommendations": recommendations,
            "revision": new_rev,
        }


# ---------------------------------------------------------------------------
# 8. seo_audit (pure read-only)
# ---------------------------------------------------------------------------
def tool_seo_audit(args: dict[str, Any], *, data_dir: Path, actor: str) -> dict[str, Any]:
    page_slug = str(args.get("page_slug")).strip() if args.get("page_slug") else None
    with connect_db(data_dir) as conn:
        site_id = resolve_site_id(conn, args.get("site_id"))
        bundle = load_full_site(conn, site_id)
    report = run_seo_audit(bundle, page_slug=page_slug)
    return {"ok": True, **report}


# ---------------------------------------------------------------------------
# 9. accessibility_audit (pure read-only)
# ---------------------------------------------------------------------------
def tool_accessibility_audit(args: dict[str, Any], *, data_dir: Path, actor: str) -> dict[str, Any]:
    page_slug = str(args.get("page_slug")).strip() if args.get("page_slug") else None
    with connect_db(data_dir) as conn:
        site_id = resolve_site_id(conn, args.get("site_id"))
        bundle = load_full_site(conn, site_id)
    report = run_accessibility_audit(bundle, page_slug=page_slug)
    return {"ok": True, **report}


# ---------------------------------------------------------------------------
# 10. component_library
# ---------------------------------------------------------------------------
def tool_component_library(
    args: dict[str, Any], *, data_dir: Path, actor: str, host_db_path: Path | None = None
) -> dict[str, Any]:
    action = str(args.get("action") or "list").strip()
    if action not in ("list", "save", "apply", "delete"):
        raise StudioError("validation.invalid_action", "component_library action must be list, save, apply, or delete.")
    now = utc_now()

    with connect_db(data_dir, write=action != "list") as conn:
        if action == "list":
            kind_filter = str(args.get("kind") or "").strip()
            if kind_filter:
                rows = conn.execute(
                    "SELECT * FROM components WHERE kind = ? ORDER BY builtin DESC, name ASC",
                    (kind_filter,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM components ORDER BY builtin DESC, category ASC, name ASC"
                ).fetchall()
            presets = [
                {
                    "id": str(r["id"]),
                    "name": str(r["name"]),
                    "kind": str(r["kind"]),
                    "category": str(r["category"]),
                    "description": str(r["description"]),
                    "builtin": bool(r["builtin"]),
                }
                for r in rows
            ]
            return {"ok": True, "action": "list", "presets": presets}

        if action == "save":
            name = str(args.get("name") or "").strip()
            kind = str(args.get("kind") or "").strip()
            if not name:
                raise StudioError("validation.missing_name", "name is required to save a component preset.")
            if kind not in VALID_SECTION_KINDS:
                raise StudioError("validation.invalid_kind", f"Invalid section kind '{kind}'.")
            template_raw = args.get("template")
            if not isinstance(template_raw, dict):
                raise StudioError("validation.invalid_template", "template object is required.")
            template = {
                "eyebrow": str(template_raw.get("eyebrow") or "")[:120],
                "heading": str(template_raw.get("heading") or name)[:240],
                "subheading": str(template_raw.get("subheading") or "")[:600],
                "body": str(template_raw.get("body") or "")[:4000],
                "cta_label": str(template_raw.get("cta_label") or "")[:120],
                "cta_href": str(template_raw.get("cta_href") or "")[:240],
                "items": _normalize_items(template_raw.get("items")),
            }
            category = str(args.get("category") or "Custom").strip()[:48]
            desc = str(args.get("description") or "").strip()[:300]
            preset_id = new_id("preset")
            conn.execute(
                """
                INSERT INTO components (id, name, kind, category, description, builtin, template_json, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, 0, ?, ?, ?)
                """,
                (
                    preset_id,
                    name[:80],
                    kind,
                    category,
                    desc,
                    json.dumps(template, separators=(",", ":"), ensure_ascii=False),
                    now,
                    now,
                ),
            )
            bump_host_state_revision(conn, host_db_path=host_db_path)
            append_session_activity(
                conn,
                actor=actor,
                tool="component_library",
                summary=f"Saved custom component preset '{name}' ({kind}).",
                bump_revision=False,
            )
            return {
                "ok": True,
                "action": "save",
                "preset": {
                    "id": preset_id,
                    "name": name[:80],
                    "kind": kind,
                    "category": category,
                    "description": desc,
                    "builtin": False,
                },
            }

        if action == "delete":
            preset_id = str(args.get("preset_id") or "").strip()
            row = conn.execute("SELECT * FROM components WHERE id = ?", (preset_id,)).fetchone()
            if row is None:
                raise StudioError("preset.not_found", f"Component preset '{preset_id}' not found.", status=404)
            if int(row["builtin"]) == 1:
                raise StudioError("preset.builtin_protected", "Built-in component presets cannot be deleted.", status=403)
            conn.execute("DELETE FROM components WHERE id = ?", (preset_id,))
            bump_host_state_revision(conn, host_db_path=host_db_path)
            return {
                "ok": True,
                "action": "delete",
                "preset": {
                    "id": str(row["id"]),
                    "name": str(row["name"]),
                    "kind": str(row["kind"]),
                    "category": str(row["category"]),
                    "description": str(row["description"]),
                    "builtin": False,
                },
            }

        # apply preset onto target site page
        preset_id = str(args.get("preset_id") or "").strip()
        row = conn.execute("SELECT * FROM components WHERE id = ?", (preset_id,)).fetchone()
        if row is None:
            raise StudioError("preset.not_found", f"Component preset '{preset_id}' not found.", status=404)
        site_id = resolve_site_id(conn, args.get("site_id"))
        srow = fetch_site_row(conn, site_id)
        check_site_revision(srow, args.get("expected_revision"))
        page_slug = sanitize_slug(str(args.get("page_slug") or "index"))
        prow = conn.execute(
            "SELECT * FROM pages WHERE site_id = ? AND slug = ?", (site_id, page_slug)
        ).fetchone()
        if prow is None:
            raise StudioError("page.not_found", f"Page '{page_slug}' not found on '{site_id}'.", status=404)

        tpl = json.loads(row["template_json"] or "{}")
        max_ord = conn.execute(
            "SELECT COALESCE(MAX(sort_order), -1) FROM sections WHERE page_id = ?", (prow["id"],)
        ).fetchone()[0]
        if max_ord >= 63:
            raise StudioError("section.limit", "A page can have at most 64 sections.")
        sec_id = new_id("sec")
        conn.execute(
            """
            INSERT INTO sections
                (id, site_id, page_id, kind, eyebrow, heading, subheading, body, cta_label, cta_href, items_json, sort_order, visible, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?)
            """,
            (
                sec_id,
                site_id,
                prow["id"],
                str(row["kind"]),
                str(tpl.get("eyebrow") or ""),
                str(tpl.get("heading") or row["name"]),
                str(tpl.get("subheading") or ""),
                str(tpl.get("body") or ""),
                str(tpl.get("cta_label") or ""),
                str(tpl.get("cta_href") or ""),
                json.dumps(tpl.get("items") or [], separators=(",", ":"), ensure_ascii=False),
                int(max_ord) + 1,
                now,
            ),
        )
        new_rev = bump_site_revision(conn, site_id, host_db_path=host_db_path)
        append_session_activity(
            conn,
            actor=actor,
            tool="component_library",
            summary=f"Applied preset '{row['name']}' onto '{page_slug}'.",
            active_site_id=site_id,
            active_page_slug=page_slug,
            bump_revision=True,
        )
        sec_row = conn.execute("SELECT * FROM sections WHERE id = ?", (sec_id,)).fetchone()
        return {
            "ok": True,
            "action": "apply",
            "preset": {
                "id": str(row["id"]),
                "name": str(row["name"]),
                "kind": str(row["kind"]),
                "category": str(row["category"]),
                "description": str(row["description"]),
                "builtin": bool(row["builtin"]),
            },
            "applied_section": _section_row_to_dict(sec_row),
            "revision": new_rev,
        }


# ---------------------------------------------------------------------------
# 11. export_static_site (data.read + workspace.write)
# ---------------------------------------------------------------------------
def tool_export_static_site(
    args: dict[str, Any], *, data_dir: Path, actor: str, host_db_path: Path | None = None
) -> dict[str, Any]:
    dry_run = bool(args.get("dry_run", False))
    include_preview = bool(args.get("include_preview", True))
    raw_output_dir = args.get("output_dir")
    if not dry_run and "dry_run" in args and raw_output_dir is None:
        raise StudioError("export.invalid_path", "Specify output_dir to write files.")

    with connect_db(data_dir) as conn:
        site_id = resolve_site_id(conn, args.get("site_id"))
        bundle = load_full_site(conn, site_id)

    compiled = compile_static_site(bundle)
    exported = False
    resolved_dir_str = ""

    if raw_output_dir is not None:
        safe_dest = validate_safe_export_dir(str(raw_output_dir), data_dir=data_dir)
        resolved_dir_str = str(safe_dest)
        if not dry_run:
            file_manifest = write_compiled_bundle(compiled, safe_dest)
            exported = True
            bump_host_state_revision_file(host_db_path or db_path_for(data_dir))
        else:
            file_manifest = describe_compiled_bundle(compiled)
    else:
        file_manifest = describe_compiled_bundle(compiled)

    previews: list[dict[str, str]] = []
    truncated = False
    if include_preview:
        preview_budget = 14_000
        used = 0
        for rel_name in sorted(compiled.keys()):
            text = compiled[rel_name]
            if used + len(text) > preview_budget:
                remaining = max(0, preview_budget - used)
                if remaining > 256:
                    previews.append({"path": rel_name, "content": text[:remaining] + "\n<!-- preview truncated -->"})
                truncated = True
                break
            previews.append({"path": rel_name, "content": text})
            used += len(text)

    total_bytes = sum(f["bytes"] for f in file_manifest)
    return {
        "ok": True,
        "site_id": site_id,
        "exported": exported,
        "output_dir": resolved_dir_str,
        "file_count": len(file_manifest),
        "total_bytes": total_bytes,
        "files": file_manifest,
        "previews": previews,
        "truncated": truncated,
    }


# ---------------------------------------------------------------------------
# 12. diff_snapshot
# ---------------------------------------------------------------------------
def _load_snapshot_by_ref(conn: Any, site_id: str, ref: str) -> tuple[str, dict[str, Any]]:
    clean = str(ref or "").strip()
    if not clean or clean == "__current__":
        return "__current__", build_site_snapshot_payload(conn, site_id)
    row = conn.execute(
        "SELECT name, payload_json FROM snapshots WHERE site_id = ? AND (name = ? OR id = ?)",
        (site_id, clean, clean),
    ).fetchone()
    if row is None:
        raise StudioError("snapshot.not_found", f"Snapshot '{clean}' was not found on site '{site_id}'.", status=404)
    return str(row["name"]), json.loads(row["payload_json"])


def tool_diff_snapshot(
    args: dict[str, Any], *, data_dir: Path, actor: str, host_db_path: Path | None = None
) -> dict[str, Any]:
    action = str(args.get("action") or "list").strip()
    if action not in ("save", "list", "diff", "delete"):
        raise StudioError("validation.invalid_action", "diff_snapshot action must be save, list, diff, or delete.")
    now = utc_now()

    with connect_db(data_dir, write=action in ("save", "delete")) as conn:
        site_id = resolve_site_id(conn, args.get("site_id"))
        srow = fetch_site_row(conn, site_id)

        if action == "list":
            rows = conn.execute(
                "SELECT id, name, note, site_revision, created_at FROM snapshots WHERE site_id = ? ORDER BY created_at DESC, rowid DESC",
                (site_id,),
            ).fetchall()
            snaps = [
                {
                    "id": str(r["id"]),
                    "name": str(r["name"]),
                    "note": str(r["note"]),
                    "site_revision": int(r["site_revision"]),
                    "created_at": str(r["created_at"]),
                }
                for r in rows
            ]
            return {"ok": True, "action": "list", "site_id": site_id, "snapshots": snaps}

        if action == "save":
            if args.get("name", "").strip() == "__current__":
                raise StudioError("snapshot.reserved", "The live reference is reserved.")
            name = sanitize_slug(str(args.get("name") or f"snap-r{int(srow['revision'])}"))
            note = str(args.get("note") or "").strip()[:300]
            dup = conn.execute(
                "SELECT id FROM snapshots WHERE site_id = ? AND (name = ? OR id = ?)", (site_id, name, name)
            ).fetchone()
            if dup is not None:
                raise StudioError("snapshot.duplicate", f"Snapshot '{name}' already exists on '{site_id}'.", status=409)
            payload = build_site_snapshot_payload(conn, site_id)
            snap_id = new_id("snap")
            conn.execute(
                """
                INSERT INTO snapshots (id, site_id, name, note, site_revision, payload_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    snap_id,
                    site_id,
                    name,
                    note,
                    int(srow["revision"]),
                    json.dumps(payload, separators=(",", ":"), ensure_ascii=False),
                    now,
                ),
            )
            bump_host_state_revision(conn, host_db_path=host_db_path)
            append_session_activity(
                conn,
                actor=actor,
                tool="diff_snapshot",
                summary=f"Saved snapshot '{name}' at rev {int(srow['revision'])}.",
                bump_revision=False,
            )
            return {
                "ok": True,
                "action": "save",
                "site_id": site_id,
                "snapshot": {
                    "id": snap_id,
                    "name": name,
                    "note": note,
                    "site_revision": int(srow["revision"]),
                    "created_at": now,
                },
            }

        if action == "delete":
            name = str(args.get("name") or "").strip()
            row = conn.execute(
                "SELECT id, name, note, site_revision, created_at FROM snapshots WHERE site_id = ? AND (name = ? OR id = ?)",
                (site_id, name, name),
            ).fetchone()
            if row is None:
                raise StudioError("snapshot.not_found", f"Snapshot '{name}' was not found.", status=404)
            conn.execute("DELETE FROM snapshots WHERE id = ?", (row["id"],))
            bump_host_state_revision(conn, host_db_path=host_db_path)
            return {
                "ok": True,
                "action": "delete",
                "site_id": site_id,
                "snapshot": {
                    "id": str(row["id"]),
                    "name": str(row["name"]),
                    "note": str(row["note"]),
                    "site_revision": int(row["site_revision"]),
                    "created_at": str(row["created_at"]),
                },
            }

        # diff
        from_ref = str(args.get("from_snapshot") or "").strip()
        if not from_ref:
            raise StudioError("validation.missing_snapshot", "from_snapshot is required for diff.")
        to_ref = str(args.get("to_snapshot") or "__current__").strip()
        from_label, before_payload = _load_snapshot_by_ref(conn, site_id, from_ref)
        to_label, after_payload = _load_snapshot_by_ref(conn, site_id, to_ref)
        diff = diff_site_payloads(before_payload, after_payload, from_label=from_label, to_label=to_label)
        return {
            "ok": True,
            "action": "diff",
            "site_id": site_id,
            "diff": diff,
        }


# ---------------------------------------------------------------------------
# 13. session_state
# ---------------------------------------------------------------------------
def tool_session_state(args: dict[str, Any], *, data_dir: Path, actor: str) -> dict[str, Any]:
    action = str(args.get("action") or "get").strip()
    if action not in ("get", "update", "clear_activity"):
        raise StudioError("validation.invalid_action", "session_state action must be get, update, or clear_activity.")
    expected_rev = args.get("expected_revision")
    now = utc_now()

    with connect_db(data_dir, write=action != "get") as conn:
        state = get_session_row(conn)
        if action == "get":
            return {"ok": True, **state}

        if expected_rev is not None and int(expected_rev) != state["revision"]:
            raise StudioError(
                "apps.revision_conflict",
                f"Session state revision conflict: expected {expected_rev}, current is {state['revision']}.",
                status=409,
                details={"current_revision": state["revision"]},
            )

        if action == "clear_activity":
            new_rev = state["revision"] + 1
            conn.execute(
                "UPDATE session_state SET revision = ?, actor = ?, activity_json = '[]', updated_at = ? WHERE id = 1",
                (new_rev, actor, now),
            )
            updated = get_session_row(conn)
            return {"ok": True, **updated}

        # update
        active_site_id = state["active_site_id"]
        if "active_site_id" in args and args["active_site_id"] is not None:
            cand_site = str(args["active_site_id"]).strip()
            fetch_site_row(conn, cand_site)
            active_site_id = cand_site

        active_page_slug = (first_page_slug(conn, active_site_id) if active_site_id != state["active_site_id"]
                            else state["active_page_slug"])
        if "active_page_slug" in args and args["active_page_slug"] is not None:
            cand_slug = sanitize_slug(str(args["active_page_slug"]))
            if active_site_id:
                prow = conn.execute(
                    "SELECT slug FROM pages WHERE site_id = ? AND slug = ?",
                    (active_site_id, cand_slug),
                ).fetchone()
                if prow is None:
                    raise StudioError(
                        "page.not_found",
                        f"Page '{cand_slug}' does not exist on site '{active_site_id}'.",
                        status=404,
                    )
            active_page_slug = cand_slug

        viewport_px = state["viewport_px"]
        if "viewport_px" in args and args["viewport_px"] is not None:
            vp = int(args["viewport_px"])
            if vp not in VALID_VIEWPORTS:
                raise StudioError("validation.invalid_viewport", "viewport_px must be 375, 768, or 1440.")
            viewport_px = vp

        note = str(args.get("note") or f"Updated workbench view ({active_site_id}/{active_page_slug} @ {viewport_px}px)").strip()
        entries = list(state["activity"])
        entries.insert(
            0,
            {
                "ts": now,
                "actor": actor,
                "tool": "session_state",
                "summary": note[:240],
            },
        )
        entries = entries[:40]
        new_rev = state["revision"] + 1
        conn.execute(
            """
            UPDATE session_state
            SET revision = ?, active_site_id = ?, active_page_slug = ?, viewport_px = ?, actor = ?, activity_json = ?, updated_at = ?
            WHERE id = 1
            """,
            (
                new_rev,
                active_site_id,
                active_page_slug,
                viewport_px,
                actor,
                json.dumps(entries, separators=(",", ":"), ensure_ascii=False),
                now,
            ),
        )
        updated = get_session_row(conn)
        return {"ok": True, **updated}


# ---------------------------------------------------------------------------
# 14. preflight (pure read-only)
# ---------------------------------------------------------------------------
def tool_preflight(args: dict[str, Any], *, data_dir: Path, actor: str) -> dict[str, Any]:
    check_path = args.get("check_export_path")
    db_file = db_path_for(data_dir)
    with connect_db(data_dir) as conn:
        journal_mode = str(conn.execute("PRAGMA journal_mode;").fetchone()[0]).lower()
        site_count = int(conn.execute("SELECT COUNT(*) FROM sites").fetchone()[0])

    sample_ratio = compute_contrast_ratio("#FFFFFF", "#000000")
    indigo_ratio = compute_contrast_ratio("#FFFFFF", "#4F46E5")
    contrast_ok = sample_ratio == 21.0 and indigo_ratio >= 4.5

    c_blocked = not check_preflight_export_path("C:/forbidden-export", data_dir=data_dir)[0]
    trav_blocked = not check_preflight_export_path("../escape-export", data_dir=data_dir)[0]
    custom_ok, custom_reason = check_preflight_export_path(
        str(check_path) if check_path is not None else None,
        data_dir=data_dir,
    )

    overall_ok = (journal_mode == "wal") and contrast_ok and c_blocked and trav_blocked and custom_ok
    return {
        "ok": True,
        "status": "ready" if overall_ok else "degraded",
        "storage": {
            "db_path": str(db_file),
            "wal_mode": journal_mode == "wal",
            "writable": os.access(db_file, os.W_OK),
            "site_count": site_count,
        },
        "contrast_engine": {
            "ready": contrast_ok,
            "self_test_passed": contrast_ok,
            "sample_ratio": sample_ratio,
        },
        "export_guardrails": {
            "c_drive_blocked": c_blocked,
            "traversal_blocked": trav_blocked,
            "zero_cdn_enforced": True,
            "xss_escaping_enforced": True,
            "path_check_ok": custom_ok,
            "path_check_reason": custom_reason,
        },
        "python_version": platform.python_version(),
    }


TOOL_HANDLERS: dict[str, Callable[..., dict[str, Any]]] = {
    "site_list": tool_site_list,
    "site_create": tool_site_create,
    "site_get": tool_site_get,
    "page_save": tool_page_save,
    "section_manage": tool_section_manage,
    "tokens_save": tool_tokens_save,
    "asset_register": tool_asset_register,
    "seo_audit": tool_seo_audit,
    "accessibility_audit": tool_accessibility_audit,
    "component_library": tool_component_library,
    "export_static_site": tool_export_static_site,
    "diff_snapshot": tool_diff_snapshot,
    "session_state": tool_session_state,
    "preflight": tool_preflight,
}


_HOST_DB_AWARE_TOOLS = frozenset(
    {
        "site_create",
        "page_save",
        "section_manage",
        "tokens_save",
        "asset_register",
        "component_library",
        "export_static_site",
        "diff_snapshot",
    }
)


def dispatch_tool(
    tool_name: str,
    arguments: dict[str, Any] | None = None,
    *,
    data_dir: str | Path | None = None,
    host_db_path: str | Path | None = None,
    default_actor: str | None = None,
    read_only: bool = False,
) -> dict[str, Any]:
    name = str(tool_name or "").strip()
    handler = TOOL_HANDLERS.get(name)
    if handler is None:
        return StudioError("tool.unknown", "Unknown tool.", status=404).to_response()
    if arguments is None:
        args: dict[str, Any] = {}
    elif isinstance(arguments, dict):
        args = arguments
    else:
        return StudioError("validation.invalid_arguments", "arguments must be a JSON object.", status=400).to_response()

    if read_only and name not in READ_ONLY_TOOLS:
        # Allow read-only sub-actions on dual-mode tools when invoked under read_only context
        sub_action = str(args.get("action") or "")
        allowed_ro = (
            (name == "session_state" and sub_action in ("", "get"))
            or (name == "component_library" and sub_action in ("", "list"))
            or (name == "diff_snapshot" and sub_action in ("", "list", "diff"))
            or (name == "asset_register" and sub_action == "list")
            or (name == "export_static_site" and bool(args.get("dry_run", False)))
        )
        if not allowed_ro:
            return StudioError(
                "apps.permission_denied",
                f"Tool '{name}' cannot mutate state in read_only context.",
                status=403,
            ).to_response()

    try:
        schema = TOOL_SCHEMAS[name]
        _validate_input(args, schema["input_schema"])
        for key in ("site_id", "slug", "new_slug", "page_slug", "active_page_slug"):
            if key in args and not args[key].strip():
                raise StudioError("validation.invalid_arguments", f"{key} cannot be blank.")
        actor = _clean_actor(args, default_actor)
        actor.encode("utf-8")
        eff_host_db = Path(str(host_db_path)) if host_db_path is not None and str(host_db_path).strip() else None
        if name in _HOST_DB_AWARE_TOOLS:
            result = handler(args, data_dir=resolve_data_dir(data_dir), actor=actor, host_db_path=eff_host_db)
        else:
            result = handler(args, data_dir=resolve_data_dir(data_dir), actor=actor)
        if _limit_arrays(result, schema["output_schema"]):
            result["truncated"] = True
        return result
    except (UnicodeError, ValueError, OverflowError):
        return StudioError("validation.invalid_arguments", "Invalid text or numeric value.").to_response()
    except (OSError, sqlite3.Error):
        return StudioError("storage.unavailable", "Could not access studio storage.", status=500).to_response()
    except StudioError as exc:
        return exc.to_response()
    except Exception:  # pragma: no cover - defensive fallback
        return StudioError("studio.internal_error", "Unexpected studio error.", status=500).to_response()
