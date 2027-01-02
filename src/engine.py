"""WCAG 2.2 luminance engine, SEO/a11y audits, static HTML5 compiler, and snapshot diff."""

from __future__ import annotations

from collections import Counter
import hashlib
import html as html_lib
import os
from pathlib import Path
import re
import stat
import time
import uuid
from typing import Any
import urllib.parse

try:
    from .storage import StudioError, THEME_PRESETS
except ImportError:
    from storage import StudioError, THEME_PRESETS

PAGE_CACHE_EVICT_MIN_BYTES = 4 * 1024 * 1024
STALE_TEMP_MAX_AGE_SECONDS = 24 * 3600
HEX_COLOR_RE = re.compile(r"^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})$")
GENERIC_ALT_WORDS = frozenset({"image", "img", "photo", "picture", "graphic", "banner", "screenshot", "untitled"})
VAGUE_LINK_TEXT = frozenset({"click here", "here", "more", "read more", "learn more", "link", "go", "submit"})
PROTECTED_PATH_SEGMENTS = frozenset({".git", ".rocko", "windows", "program files", "program files (x86)", "system32"})


def normalize_hex(color: str, *, field: str = "color") -> str:
    raw = str(color or "").strip()
    if not HEX_COLOR_RE.fullmatch(raw):
        raise StudioError(
            "tokens.invalid_color",
            f"Token '{field}' must be a valid hex color (#RGB or #RRGGBB), got '{raw}'.",
        )
    raw = raw.upper()
    if len(raw) == 4:
        return f"#{raw[1]*2}{raw[2]*2}{raw[3]*2}"
    return raw


def hex_to_rgb(color: str) -> tuple[int, int, int]:
    norm = normalize_hex(color)
    return int(norm[1:3], 16), int(norm[3:5], 16), int(norm[5:7], 16)


def relative_luminance(color: str) -> float:
    """Exact WCAG 2.2 relative luminance from linearized sRGB channels."""
    r8, g8, b8 = hex_to_rgb(color)
    channels: list[float] = []
    for c8 in (r8, g8, b8):
        cs = c8 / 255.0
        if cs <= 0.04045:
            channels.append(cs / 12.92)
        else:
            channels.append(((cs + 0.055) / 1.055) ** 2.4)
    return 0.2126 * channels[0] + 0.7152 * channels[1] + 0.0722 * channels[2]


def compute_contrast_ratio(fg_hex: str, bg_hex: str) -> float:
    """Exact WCAG 2.2 contrast ratio in range [1.0, 21.0]."""
    l1 = relative_luminance(fg_hex)
    l2 = relative_luminance(bg_hex)
    lighter = max(l1, l2)
    darker = min(l1, l2)
    return (lighter + 0.05) / (darker + 0.05)


def validate_and_merge_tokens(
    existing: dict[str, Any],
    patch: dict[str, Any],
    *,
    theme_preset: str | None = None,
) -> dict[str, Any]:
    merged = dict(THEME_PRESETS["blueprint-slate"])
    if isinstance(existing, dict):
        merged.update(existing)
    if theme_preset is not None:
        if theme_preset not in THEME_PRESETS:
            raise StudioError("tokens.invalid_preset", f"Unknown theme preset: '{theme_preset}'.")
        merged.update(THEME_PRESETS[theme_preset])

    color_keys = ("surface", "panel", "inset", "ink", "muted", "accent", "accent_ink", "border", "focus_ring")
    int_ranges = {
        "radius_sm": (0, 24),
        "radius_md": (0, 32),
        "radius_lg": (0, 48),
        "space_unit": (4, 16),
    }

    for key, val in (patch or {}).items():
        if key in color_keys:
            merged[key] = normalize_hex(str(val), field=key)
        elif key in int_ranges:
            lo, hi = int_ranges[key]
            if isinstance(val, bool) or not isinstance(val, int) or not (lo <= val <= hi):
                raise StudioError("tokens.invalid_number", f"Token '{key}' must be an integer between {lo} and {hi}.")
            merged[key] = val
        elif key == "font_scale":
            if isinstance(val, bool) or not isinstance(val, (int, float)) or not (1.05 <= float(val) <= 1.6):
                raise StudioError("tokens.invalid_number", "Token 'font_scale' must be a number between 1.05 and 1.6.")
            merged[key] = round(float(val), 3)
        else:
            raise StudioError("tokens.unknown_key", f"Unsupported design token key: '{key}'.")
    return merged


def evaluate_tokens_contrast(tokens: dict[str, Any]) -> dict[str, Any]:
    base = dict(THEME_PRESETS["blueprint-slate"])
    base.update(tokens or {})
    pair_specs = (
        ("ink_on_surface", "Primary Ink / Surface", base["ink"], base["surface"], 4.5, "text"),
        ("ink_on_panel", "Primary Ink / Panel", base["ink"], base["panel"], 4.5, "text"),
        ("muted_on_surface", "Muted Ink / Surface", base["muted"], base["surface"], 4.5, "text"),
        ("muted_on_panel", "Muted Ink / Panel", base["muted"], base["panel"], 4.5, "text"),
        ("ink_on_inset", "Primary Ink / Inset", base["ink"], base["inset"], 4.5, "text"),
        ("muted_on_inset", "Muted Ink / Inset", base["muted"], base["inset"], 4.5, "text"),
        ("focus_ring_on_panel", "Focus Ring / Panel", base["focus_ring"], base["panel"], 3.0, "ui"),
        ("focus_ring_on_inset", "Focus Ring / Inset", base["focus_ring"], base["inset"], 3.0, "ui"),
        ("accent_ink_on_accent", "Button Ink / Accent", base["accent_ink"], base["accent"], 4.5, "text"),
        ("accent_on_surface", "Accent / Surface (UI)", base["accent"], base["surface"], 3.0, "ui"),
        ("focus_ring_on_surface", "Focus Ring / Surface", base["focus_ring"], base["surface"], 3.0, "ui"),
    )
    pairs: list[dict[str, Any]] = []
    all_aa = True
    all_aaa_text = True
    for pair_id, label, fg, bg, min_req, category in pair_specs:
        ratio = compute_contrast_ratio(fg, bg)
        aa_normal = ratio >= 4.5
        aa_large = ratio >= 3.0
        aaa_normal = ratio >= 7.0
        passes_target = ratio >= min_req
        if not passes_target:
            all_aa = False
        if category == "text" and not aaa_normal:
            all_aaa_text = False
        if category == "text":
            grade = "AAA" if aaa_normal else ("AA" if aa_normal else ("AA-Large" if aa_large else "FAIL"))
        else:
            grade = "PASS" if ratio >= 3.0 else "FAIL"
        pairs.append(
            {
                "id": pair_id,
                "label": label,
                "fg": normalize_hex(fg),
                "bg": normalize_hex(bg),
                "ratio": ratio,
                "min_required": min_req,
                "aa_normal": aa_normal,
                "aa_large": aa_large,
                "aaa_normal": aaa_normal,
                "passes": passes_target,
                "grade": grade,
            }
        )
    overall_level = "AAA" if (all_aa and all_aaa_text) else ("AA" if all_aa else "FAIL")
    return {
        "overall_level": overall_level,
        "all_aa_passed": all_aa,
        "pairs": pairs,
    }


def _clean_url(value: str) -> bool:
    return bool(value) and not re.search(r'[\s\x00-\x1f\x7f\ufffe\uffff\\<>"\x60]|%(?![a-fA-F0-9]{2})', value)


def _http_url(value: str, *, origin: bool = False) -> bool:
    if not _clean_url(value):
        return False
    try:
        parts = urllib.parse.urlsplit(value)
        host = parts.hostname
        if (parts.scheme not in {"http", "https"} or not host or parts.username is not None
                or parts.netloc.endswith(":") or parts.port == 0):
            return False
        if origin and (parts.path not in ("", "/") or "?" in value or "#" in value):
            return False
        if ":" in host:  # urlsplit validates bracketed IPv6 literals
            return bool(re.fullmatch(r"\[[0-9a-fA-F:.]+\](?::[0-9]+)?", parts.netloc))
        labels = host.encode("idna").decode("ascii").removesuffix(".").split(".")
        return all(re.fullmatch(r"[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?", label) for label in labels)
    except (ValueError, UnicodeError):
        return False


def _is_valid_base_url(url: str) -> bool:
    return bool(url) and _http_url(url, origin=True)


def _valid_path(path: str) -> bool:
    if not _clean_url(path) or not path.startswith("/") or path.startswith("//") or "?" in path or "#" in path:
        return False
    decoded = urllib.parse.unquote(path)
    return (not decoded.startswith("//") and not re.search(r"[\x00-\x1f\x7f\\]", decoded)
            and not any(part in {".", ".."} for part in decoded.split("/")))


def _valid_og_image(value: str) -> bool:
    return _http_url(value) or bool(re.fullmatch(r"/?[A-Za-z0-9][A-Za-z0-9._/-]*", value)
                                    and _valid_path("/" + value.lstrip("/")) and not value.endswith("/"))


def _safe_href(raw: str) -> str:
    val = str(raw or "").strip()
    if not _clean_url(val) or val.startswith("//"):
        return "#"
    if _http_url(val) or re.fullmatch(r"mailto:[^@/?#]+@[^@/?#]+(?:\?[^#]*)?", val, re.I):
        return val
    if re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*:", val):
        return "#"
    return val if val.startswith(("#", "/", "./", "../", "?")) or re.match(r"^[\w.-]", val) else "#"


def _primary_section(sections: list[dict[str, Any]]) -> dict[str, Any] | None:
    return next((s for s in sections if s["kind"] != "footer" and (s.get("heading") or "").strip()), None)


def run_seo_audit(bundle: dict[str, Any], *, page_slug: str | None = None) -> dict[str, Any]:
    site = bundle["site"]
    pages = bundle["pages"]
    assets = bundle["assets"]
    asset_by_path = {a["path"]: a for a in assets}

    if page_slug:
        pages = [p for p in pages if p["slug"] == page_slug]
        if not pages:
            raise StudioError("page.not_found", f"Page '{page_slug}' was not found.", status=404)

    issues: list[dict[str, Any]] = []
    page_reports: list[dict[str, Any]] = []
    deductions = 0

    base_url_ok = _is_valid_base_url(site.get("base_url", ""))
    if not base_url_ok:
        deductions += 12
        issues.append(
            {
                "severity": "error",
                "page_slug": "*",
                "code": "seo.invalid_base_url",
                "message": f"Site base_url '{site.get('base_url', '')}' is not a valid HTTP(S) origin.",
                "suggestion": "Set base_url to a canonical HTTPS origin such as https://example.com.",
            }
        )

    titles = Counter(" ".join(p["title"].casefold().split()) for p in bundle["pages"])
    paths = Counter(p.get("canonical_path", "") for p in bundle["pages"])
    for page in pages:
        slug = page["slug"]
        title = str(page.get("title") or "").strip()
        meta = str(page.get("meta_description") or "").strip()
        og_img = str(page.get("og_image") or "").strip()
        canonical = str(page.get("canonical_path") or "").strip()
        visible_sections = [s for s in page.get("sections", []) if s.get("visible", True)]

        page_issues = 0
        title_len = len(title)
        meta_len = len(meta)

        if title_len == 0:
            deductions += 15
            page_issues += 1
            issues.append(
                {
                    "severity": "error",
                    "page_slug": slug,
                    "code": "seo.title_missing",
                    "message": f"Page '{slug}' is missing a <title>.",
                    "suggestion": "Provide a descriptive title between 30 and 60 characters.",
                }
            )
        elif title_len < 30 or title_len > 60:
            deductions += 5
            page_issues += 1
            issues.append(
                {
                    "severity": "warning",
                    "page_slug": slug,
                    "code": "seo.title_length",
                    "message": f"Page '{slug}' title length is {title_len} chars (recommended 30-60).",
                    "suggestion": "Refine the page title to stay crisp inside 30-60 characters.",
                }
            )
        if title and titles[" ".join(title.casefold().split())] > 1:
            deductions += 4
            page_issues += 1
            issues.append(
                {
                    "severity": "warning",
                    "page_slug": slug,
                    "code": "seo.title_duplicate",
                    "message": f"Page '{slug}' duplicates another page title.",
                    "suggestion": "Give every page a distinct title.",
                }
            )

        if meta_len == 0:
            deductions += 12
            page_issues += 1
            issues.append(
                {
                    "severity": "error",
                    "page_slug": slug,
                    "code": "seo.meta_missing",
                    "message": f"Page '{slug}' is missing a meta description.",
                    "suggestion": "Add a clear summary between 80 and 160 characters.",
                }
            )
        elif meta_len < 80 or meta_len > 160:
            deductions += 5
            page_issues += 1
            issues.append(
                {
                    "severity": "warning",
                    "page_slug": slug,
                    "code": "seo.meta_length",
                    "message": f"Page '{slug}' meta description is {meta_len} chars (recommended 80-160).",
                    "suggestion": "Aim for 80-160 characters for complete search snippets.",
                }
            )

        # Heading hierarchy check
        h1_count = int(_primary_section(visible_sections) is not None)
        if h1_count == 0:
            deductions += 12
            page_issues += 1
            issues.append(
                {
                    "severity": "error",
                    "page_slug": slug,
                    "code": "seo.missing_h1",
                    "message": f"Page '{slug}' has no visible section heading to emit as H1.",
                    "suggestion": "Add a hero or primary section with a clear heading.",
                }
            )
        for sec in visible_sections:
            if sec["kind"] != "footer" and not str(sec.get("heading") or "").strip():
                deductions += 3
                page_issues += 1
                issues.append(
                    {
                        "severity": "warning",
                        "page_slug": slug,
                        "code": "seo.empty_section_heading",
                        "message": f"Section '{sec['id']}' ({sec['kind']}) on '{slug}' has an empty heading.",
                        "suggestion": "Add a concise H2 heading for scannability and document outline.",
                    }
                )

        # OpenGraph & Canonical checks
        og_asset = asset_by_path.get(og_img.lstrip("/"))
        og_valid = _valid_og_image(og_img) and (_http_url(og_img) or og_asset is not None)
        canonical_ok = _valid_path(canonical) and paths[canonical] == 1
        og_complete = bool(title and meta and og_valid and canonical_ok and base_url_ok)
        if not og_img:
            deductions += 5
            page_issues += 1
            issues.append(
                {
                    "severity": "warning",
                    "page_slug": slug,
                    "code": "seo.og_image_missing",
                    "message": f"Page '{slug}' has no OpenGraph preview image (og_image).",
                    "suggestion": "Register a 1200x630 og asset and set og_image on the page.",
                }
            )
        elif not og_valid:
            deductions += 5
            page_issues += 1
            issues.append({
                "severity": "warning", "page_slug": slug, "code": "seo.og_image_invalid",
                "message": f"Page '{slug}' uses an invalid or unregistered preview image.",
                "suggestion": "Register a local asset or provide an absolute HTTP(S) URL.",
            })
        elif og_asset and not str(og_asset.get("alt") or "").strip():
            deductions += 4
            page_issues += 1
            issues.append(
                {
                    "severity": "warning",
                    "page_slug": slug,
                    "code": "seo.og_asset_alt_missing",
                    "message": f"Registered asset '{og_img}' used by '{slug}' has empty alt text.",
                    "suggestion": "Update the asset via asset_register with descriptive alt text.",
                }
            )

        if not canonical_ok:
            deductions += 6
            page_issues += 1
            issues.append(
                {
                    "severity": "warning",
                    "page_slug": slug,
                    "code": "seo.canonical_invalid",
                    "message": f"Page '{slug}' canonical_path '{canonical}' must be a unique root-relative path.",
                    "suggestion": f"Set canonical_path to '/' for index or '/{slug}.html'.",
                }
            )

        page_reports.append(
            {
                "slug": slug,
                "title_length": title_len,
                "meta_length": meta_len,
                "h1_count": h1_count,
                "section_count": len(visible_sections),
                "og_complete": og_complete,
                "canonical_ok": canonical_ok,
                "issue_count": page_issues,
            }
        )

    # Asset alt text check across registered site assets
    for asset in assets:
        alt_clean = str(asset.get("alt") or "").strip()
        if not alt_clean and asset.get("role") != "icon":
            deductions += 5
            issues.append(
                {
                    "severity": "warning",
                    "page_slug": "*",
                    "code": "seo.asset_missing_alt",
                    "message": f"Asset '{asset['path']}' is missing alt text.",
                    "suggestion": "Describe the image content concisely via asset_register.",
                }
            )
        elif alt_clean.lower() in GENERIC_ALT_WORDS:
            deductions += 3
            issues.append(
                {
                    "severity": "info",
                    "page_slug": "*",
                    "code": "seo.asset_generic_alt",
                    "message": f"Asset '{asset['path']}' uses generic alt text '{alt_clean}'.",
                    "suggestion": "Replace placeholder words with a specific visual description.",
                }
            )

    sitemap_ready = base_url_ok and bool(paths) and all(_valid_path(p) and n == 1 for p, n in paths.items())
    score = max(0, min(100, 100 - deductions))
    grade = "A" if score >= 90 else ("B" if score >= 80 else ("C" if score >= 70 else ("D" if score >= 60 else "F")))
    err_count = sum(1 for i in issues if i["severity"] == "error")
    warn_count = sum(1 for i in issues if i["severity"] == "warning")
    summary = (
        f"SEO score {score}/100 ({grade}) across {len(page_reports)} page(s): "
        f"{err_count} error(s), {warn_count} warning(s), sitemap {'ready' if sitemap_ready else 'not ready'}."
    )
    return {
        "site_id": site["id"],
        "score": score,
        "grade": grade,
        "sitemap_ready": sitemap_ready,
        "pages_audited": len(page_reports),
        "summary": summary,
        "page_reports": page_reports,
        "issues": issues,
    }


def run_accessibility_audit(bundle: dict[str, Any], *, page_slug: str | None = None) -> dict[str, Any]:
    site = bundle["site"]
    tokens = bundle["tokens"]
    assets = bundle["assets"]
    pages = bundle["pages"]
    if page_slug:
        pages = [p for p in pages if p["slug"] == page_slug]
        if not pages:
            raise StudioError("page.not_found", f"Page '{page_slug}' was not found.", status=404)

    contrast = evaluate_tokens_contrast(tokens)
    issues: list[dict[str, Any]] = []
    deductions = 0

    focus_ring_ok = True
    for pair in contrast["pairs"]:
        if not pair["passes"]:
            is_focus = pair["id"].startswith("focus_ring_on_")
            if is_focus:
                focus_ring_ok = False
            deductions += 14 if pair["min_required"] >= 4.5 else 10
            issues.append(
                {
                    "severity": "error",
                    "wcag_criterion": "1.4.3 Contrast (Minimum)" if pair["min_required"] >= 4.5 else "1.4.11 Non-text Contrast",
                    "page_slug": "*",
                    "code": f"a11y.contrast.{pair['id']}",
                    "message": f"{pair['label']} contrast is {pair['ratio']:.6g}:1 ({pair['fg']} on {pair['bg']}), below {pair['min_required']}:1.",
                    "suggestion": "Adjust foreground or background token luminance to meet WCAG 2.2 AA.",
                }
            )

    landmarks_ok = True
    for page in pages:
        slug = page["slug"]
        visible_sections = [s for s in page.get("sections", []) if s.get("visible", True)]
        if not any(sec["kind"] != "footer" for sec in visible_sections):
            landmarks_ok = False
            deductions += 12
            issues.append(
                {
                    "severity": "error",
                    "wcag_criterion": "1.3.1 Info and Relationships",
                    "page_slug": slug,
                    "code": "a11y.empty_main_landmark",
                    "message": f"Page '{slug}' has no visible sections inside <main>.",
                    "suggestion": "Add at least one visible content section.",
                }
            )

        has_h1 = _primary_section(visible_sections) is not None
        if not has_h1:
            deductions += 12
            issues.append(
                {
                    "severity": "error",
                    "wcag_criterion": "2.4.6 Headings and Labels",
                    "page_slug": slug,
                    "code": "a11y.missing_h1",
                    "message": f"Page '{slug}' lacks a primary H1 heading.",
                    "suggestion": "Set a descriptive heading on the lead section.",
                }
            )

        for sec in visible_sections:
            cta_label = str(sec.get("cta_label") or "").strip()
            cta_href = str(sec.get("cta_href") or "").strip()
            if cta_href and not cta_label:
                deductions += 10
                issues.append(
                    {
                        "severity": "error",
                        "wcag_criterion": "2.4.4 Link Purpose (In Context)",
                        "page_slug": slug,
                        "code": "a11y.empty_cta_label",
                        "message": f"Section '{sec['id']}' on '{slug}' has cta_href '{cta_href}' without an accessible label.",
                        "suggestion": "Provide explicit action text describing the link destination.",
                    }
                )
            elif " ".join(cta_label.casefold().split()).strip(".!…") in VAGUE_LINK_TEXT:
                deductions += 5
                issues.append(
                    {
                        "severity": "warning",
                        "wcag_criterion": "2.4.4 Link Purpose (In Context)",
                        "page_slug": slug,
                        "code": "a11y.vague_link_text",
                        "message": f"Section '{sec['id']}' on '{slug}' uses ambiguous CTA text '{cta_label}'.",
                        "suggestion": "Use self-describing text like 'Read Architecture Docs' instead of generic verbs.",
                    }
                )
            targets = [cta_href] if cta_href or cta_label else []
            if sec["kind"] not in {"metrics", "faq", "changelog"}:
                targets.extend(item["href"] for item in sec.get("items", []) if item.get("href"))
            if any(_safe_href(target) == "#" for target in targets):
                deductions += 10
                issues.append(
                    {
                        "severity": "error",
                        "wcag_criterion": "4.1.2 Name, Role, Value",
                        "page_slug": slug,
                        "code": "a11y.unsafe_href",
                        "message": f"Section '{sec['id']}' on '{slug}' has an empty, unsafe or placeholder link target.",
                        "suggestion": "Use clean relative page links, #anchors, or https:// URLs.",
                    }
                )

    for asset in assets:
        alt_text = str(asset.get("alt") or "").strip()
        if not alt_text and asset.get("role") != "icon":
            deductions += 8
            issues.append(
                {
                    "severity": "error",
                    "wcag_criterion": "1.1.1 Non-text Content",
                    "page_slug": "*",
                    "code": "a11y.missing_alt",
                    "message": f"Asset '{asset['path']}' ({asset['role']}) is missing alternative text.",
                    "suggestion": "Add descriptive alt text via asset_register (or set role='icon' if purely decorative).",
                }
            )

    score = max(0, min(100, 100 - deductions))
    has_errors = any(i["severity"] == "error" for i in issues)
    if has_errors or not contrast["all_aa_passed"]:
        wcag_level = "FAIL"
    else:
        wcag_level = contrast["overall_level"]
    summary = (
        f"WCAG 2.2 score {score}/100 (Level {wcag_level}): "
        f"{sum(1 for p in contrast['pairs'] if p['passes'])}/{len(contrast['pairs'])} contrast pairs pass, "
        f"{len(issues)} issue(s) found."
    )
    return {
        "site_id": site["id"],
        "score": score,
        "wcag_level": wcag_level,
        "contrast_pairs": contrast["pairs"],
        "landmarks_ok": landmarks_ok,
        "focus_ring_ok": focus_ring_ok,
        "summary": summary,
        "issues": issues,
    }


def _esc(val: Any) -> str:
    return html_lib.escape(str(val or ""), quote=True)


def _page_filename(slug: str) -> str:
    return "index.html" if slug == "index" else f"{slug}.html"


def _render_section_html(sec: dict[str, Any], *, is_h1: bool) -> str:
    kind = sec["kind"]
    tag = "h1" if is_h1 else "h2"
    eyebrow = _esc(sec.get("eyebrow", ""))
    heading = _esc(sec.get("heading", "").strip())
    subheading = _esc(sec.get("subheading", ""))
    body = _esc(sec.get("body", ""))
    cta_label = _esc(sec.get("cta_label", "").strip())
    cta_href = _esc(_safe_href(sec.get("cta_href", "")))
    items = sec.get("items") if isinstance(sec.get("items"), list) else []

    parts: list[str] = [f'<section class="rws-section rws-kind-{_esc(kind)}" id="{_esc(sec["id"])}">']
    parts.append('  <div class="rws-container">')

    if eyebrow:
        parts.append(f'    <p class="rws-eyebrow">{eyebrow}</p>')
    if heading:
        parts.append(f'    <{tag} class="rws-heading">{heading}</{tag}>')
    if subheading:
        parts.append(f'    <p class="rws-lead">{subheading}</p>')
    if body:
        parts.append(f'    <p class="rws-body">{body}</p>')

    if cta_label and cta_href != "#":
        parts.append(f'    <div class="rws-actions"><a class="rws-btn" href="{cta_href}">{cta_label}</a></div>')

    if items:
        if kind == "faq":
            parts.append('    <div class="rws-faq-list">')
            for item in items:
                q = _esc(item.get("title", "Question"))
                a = _esc(item.get("description", ""))
                parts.append(f'      <details class="rws-faq-item"><summary>{q}</summary><p>{a}</p></details>')
            parts.append('    </div>')
        elif kind == "metrics":
            parts.append('    <dl class="rws-metrics-grid">')
            for item in items:
                val = _esc(item.get("value", "—"))
                title = _esc(item.get("title", ""))
                desc = _esc(item.get("description", ""))
                parts.append(
                    f'      <div class="rws-metric-card"><dt>{title}</dt><dd class="rws-metric-val">{val}</dd>'
                    + (f'<dd class="rws-metric-desc">{desc}</dd>' if desc else "")
                    + '</div>'
                )
            parts.append('    </dl>')
        elif kind == "changelog":
            parts.append('    <ol class="rws-changelog">')
            for item in items:
                badge = _esc(item.get("badge", ""))
                title = _esc(item.get("title", ""))
                meta = _esc(item.get("meta", ""))
                desc = _esc(item.get("description", ""))
                parts.append(
                    '      <li class="rws-changelog-row">'
                    + (f'<span class="rws-badge">{badge}</span>' if badge else "")
                    + f'<h3>{title}</h3>'
                    + (f'<p class="rws-meta">{meta}</p>' if meta else "")
                    + (f'<p>{desc}</p>' if desc else "")
                    + '</li>'
                )
            parts.append('    </ol>')
        else:
            parts.append('    <div class="rws-grid">')
            for item in items:
                badge = _esc(item.get("badge", ""))
                title = _esc(item.get("title", ""))
                val = _esc(item.get("value", ""))
                desc = _esc(item.get("description", ""))
                href = item.get("href")
                card = ['      <article class="rws-card">']
                if badge:
                    card.append(f'        <span class="rws-badge">{badge}</span>')
                if title:
                    card.append(f'        <h3>{title}</h3>')
                if val:
                    card.append(f'        <p class="rws-card-val">{val}</p>')
                if desc:
                    card.append(f'        <p>{desc}</p>')
                if isinstance(href, str) and _safe_href(href) != "#":
                    safe_link = _esc(_safe_href(href))
                    card.append(f'        <a class="rws-card-link" href="{safe_link}">Explore {title or "section"}</a>')
                card.append('      </article>')
                parts.extend(card)
            parts.append('    </div>')

    parts.append('  </div>')
    parts.append('</section>')
    return "\n".join(parts)


def _render_css(tokens: dict[str, Any]) -> str:
    t = dict(THEME_PRESETS["blueprint-slate"])
    t.update(tokens or {})
    scale = float(t.get("font_scale", 1.25))
    h1_rem = round(1.0 * (scale ** 3), 2)
    h2_rem = round(1.0 * (scale ** 2), 2)
    h3_rem = round(1.0 * scale, 2)
    unit = int(t.get("space_unit", 8))
    return f"""/* Generated by Rocko Web Studio — Zero-Dependency Static Stylesheet */
:root {{
  --surface: {normalize_hex(t["surface"])};
  --panel: {normalize_hex(t["panel"])};
  --inset: {normalize_hex(t["inset"])};
  --ink: {normalize_hex(t["ink"])};
  --muted: {normalize_hex(t["muted"])};
  --accent: {normalize_hex(t["accent"])};
  --accent-ink: {normalize_hex(t["accent_ink"])};
  --border: {normalize_hex(t["border"])};
  --focus-ring: {normalize_hex(t["focus_ring"])};
  --radius-sm: {int(t["radius_sm"])}px;
  --radius-md: {int(t["radius_md"])}px;
  --radius-lg: {int(t["radius_lg"])}px;
  --space-unit: {unit}px;
}}

*, *::before, *::after {{ box-sizing: border-box; }}
html {{ color-scheme: dark light; scroll-behavior: smooth; }}
body {{
  margin: 0;
  overflow-wrap: anywhere;
  background: var(--surface);
  color: var(--ink);
  font-family: ui-sans-serif, system-ui, -apple-system, "Segoe UI", Roboto, sans-serif;
  line-height: 1.6;
  -webkit-font-smoothing: antialiased;
}}

.skip-link {{
  position: absolute;
  left: -9999px;
  top: 0;
  background: var(--accent);
  color: var(--accent-ink);
  padding: 0.75rem 1rem;
  border-radius: var(--radius-sm);
  z-index: 100;
}}
.skip-link:focus {{ left: 1rem; top: 1rem; }}

:focus-visible {{
  outline: 2px solid var(--focus-ring);
  outline-offset: 2px;
}}

.rws-container {{
  width: min(1120px, 100% - 2rem);
  margin-inline: auto;
}}

.rws-header {{
  border-bottom: 1px solid var(--border);
  background: var(--panel);
  padding: calc(var(--space-unit) * 2) 0;
}}
.rws-header-inner {{
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 1rem;
}}
.rws-brand {{
  font-weight: 700;
  font-size: 1.05rem;
  color: var(--ink);
  text-decoration: none;
  letter-spacing: -0.02em;
}}
.rws-nav {{
  display: flex;
  flex-wrap: wrap;
  gap: 1rem;
}}
.rws-nav a {{
  color: var(--muted);
  text-decoration: none;
  font-weight: 500;
  padding: 0.35rem 0.65rem;
  border-radius: var(--radius-sm);
}}
.rws-nav a[aria-current="page"] {{
  color: var(--ink);
  background: var(--inset);
}}

.rws-section {{
  padding: calc(var(--space-unit) * 7) 0;
  border-bottom: 1px solid var(--border);
}}
.rws-eyebrow {{
  margin: 0 0 0.75rem;
  font-size: 0.75rem;
  font-weight: 600;
  letter-spacing: 0.08em;
  text-transform: uppercase;
  color: var(--muted);
}}
.rws-heading {{
  margin: 0 0 1rem;
  line-height: 1.15;
  letter-spacing: -0.025em;
  text-wrap: balance;
}}
h1.rws-heading {{ font-size: clamp(1.9rem, 3.6vw, {h1_rem}rem); }}
h2.rws-heading {{ font-size: clamp(1.4rem, 2.4vw, {h2_rem}rem); }}
.rws-lead {{
  margin: 0 0 1.25rem;
  max-width: 65ch;
  color: var(--muted);
  font-size: 1.05rem;
}}
.rws-body {{
  margin: 0 0 1.5rem;
  max-width: 68ch;
}}
.rws-actions {{ margin: 1.5rem 0; }}
.rws-btn {{
  display: inline-flex;
  max-width: 100%;
  align-items: center;
  min-height: 44px;
  padding: 0.65rem 1.25rem;
  border-radius: var(--radius-sm);
  background: var(--accent);
  color: var(--accent-ink);
  font-weight: 600;
  text-decoration: none;
}}

.rws-grid {{
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(100%, 240px), 1fr));
  gap: calc(var(--space-unit) * 2.5);
  margin-top: calc(var(--space-unit) * 3);
}}
.rws-card {{
  background: var(--panel);
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
  padding: calc(var(--space-unit) * 2.5);
}}
.rws-card h3 {{
  margin: 0.5rem 0;
  font-size: {h3_rem}rem;
}}
.rws-card p {{ margin: 0.35rem 0 0; color: var(--muted); }}
.rws-card-val {{
  font-size: 1.5rem;
  font-weight: 700;
  color: var(--ink);
  font-variant-numeric: tabular-nums;
}}
.rws-badge {{
  display: inline-block;
  padding: 0.2rem 0.55rem;
  border-radius: var(--radius-sm);
  background: var(--inset);
  border: 1px solid var(--border);
  color: var(--muted);
  font-size: 0.75rem;
  font-weight: 600;
}}
.rws-card-link {{
  display: inline-block;
  margin-top: 0.75rem;
  color: var(--ink);
  font-weight: 600;
}}

.rws-metrics-grid {{
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(100%, 200px), 1fr));
  gap: calc(var(--space-unit) * 2);
  margin: calc(var(--space-unit) * 3) 0 0;
}}
.rws-metric-card {{
  background: var(--panel);
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
  padding: calc(var(--space-unit) * 2.5);
}}
.rws-metric-card dt {{ color: var(--muted); font-size: 0.85rem; }}
.rws-metric-val {{
  margin: 0.4rem 0 0.25rem;
  font-size: 1.85rem;
  font-weight: 700;
  font-variant-numeric: tabular-nums;
}}
.rws-metric-desc {{ margin: 0; color: var(--muted); font-size: 0.875rem; }}

.rws-faq-list {{
  display: grid;
  gap: calc(var(--space-unit) * 1.5);
  margin-top: calc(var(--space-unit) * 3);
}}
.rws-faq-item {{
  background: var(--panel);
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
  padding: calc(var(--space-unit) * 2);
}}
.rws-faq-item summary {{
  cursor: pointer;
  font-weight: 600;
  list-style-position: inside;
}}
.rws-faq-item p {{ margin: 0.75rem 0 0; color: var(--muted); }}

.rws-changelog {{
  list-style: none;
  padding: 0;
  margin: calc(var(--space-unit) * 3) 0 0;
  display: grid;
  gap: calc(var(--space-unit) * 2);
}}
.rws-changelog-row {{
  background: var(--panel);
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
  padding: calc(var(--space-unit) * 2.5);
}}
.rws-meta {{ font-size: 0.8rem; color: var(--muted); font-variant-numeric: tabular-nums; }}

.rws-footer {{
  background: var(--inset);
  padding: calc(var(--space-unit) * 4) 0;
  color: var(--muted);
  font-size: 0.875rem;
}}

@media (prefers-reduced-motion: reduce) {{
  html {{ scroll-behavior: auto; }}
  *, *::before, *::after {{ transition: none !important; animation: none !important; }}
}}
"""


def compile_static_site(bundle: dict[str, Any]) -> dict[str, str]:
    """Compile the full multi-page static HTML5 + CSS + sitemap.xml + robots.txt bundle."""
    site = bundle["site"]
    pages = bundle["pages"]
    tokens = bundle["tokens"]
    if not _is_valid_base_url(site.get("base_url", "")):
        raise StudioError("export.invalid_base_url", "Export requires a valid HTTP(S) origin.")
    base_url = site["base_url"].rstrip("/")
    assets = {a["path"]: a for a in bundle.get("assets", [])}
    home = next((p for p in pages if p["slug"] == "index"), pages[0] if pages else None)
    home_file = _page_filename(home["slug"]) if home else "index.html"

    files: dict[str, str] = {}
    files["styles.css"] = _render_css(tokens)

    nav_links_template = [(p["slug"], _page_filename(p["slug"]), p["title"].split("—")[0].strip() or p["slug"]) for p in pages]
    sitemap_urls: list[str] = []

    for page in pages:
        slug = page["slug"]
        fname = _page_filename(slug)
        canonical_path = str(page.get("canonical_path") or ("/" if slug == "index" else f"/{fname}"))
        if not _valid_path(canonical_path):
            raise StudioError("export.invalid_canonical", f"Invalid canonical path on '{slug}'.")
        canonical_full = f"{base_url}{canonical_path}"
        if canonical_full in sitemap_urls:
            raise StudioError("export.invalid_canonical", f"Duplicate canonical path on '{slug}'.")
        sitemap_urls.append(canonical_full)

        nav_html_items = []
        for n_slug, n_file, n_label in nav_links_template:
            current_attr = ' aria-current="page"' if n_slug == slug else ""
            nav_html_items.append(f'<a href="{_esc(n_file)}"{current_attr}>{_esc(n_label)}</a>')
        nav_html = "\n          ".join(nav_html_items)

        visible_sections = [s for s in page.get("sections", []) if s.get("visible", True)]
        primary = _primary_section(visible_sections)
        rendered_sections: list[str] = []
        footer_blocks: list[str] = []
        for sec in visible_sections:
            if sec["kind"] == "footer":
                footer_blocks.append(_render_section_html(sec, is_h1=False))
                continue
            rendered_sections.append(_render_section_html(sec, is_h1=sec is primary))

        og_image = str(page.get("og_image") or "").strip()
        og_tag = ""
        if _valid_og_image(og_image):
            og_url = og_image if _http_url(og_image) else f"{base_url}/{og_image.lstrip('/')}"
            og_tag = f'\n  <meta property="og:image" content="{_esc(og_url)}">'

            alt = assets.get(og_image.lstrip("/"), {}).get("alt")
            if alt:
                og_tag += f'\n  <meta property="og:image:alt" content="{_esc(alt)}">'

        footer_html = (
            "\n".join(footer_blocks)
            if footer_blocks
            else f'<div class="rws-container"><p>{_esc(site["title"])} &middot; Built with Rocko Web Studio</p></div>'
        )

        doc = f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'self'; base-uri 'none'; form-action 'none'">
  <title>{_esc(page["title"])}</title>
  <meta name="description" content="{_esc(page["meta_description"])}">
  <link rel="canonical" href="{_esc(canonical_full)}">
  <meta property="og:type" content="website">
  <meta property="og:title" content="{_esc(page["title"])}">
  <meta property="og:description" content="{_esc(page["meta_description"])}">
  <meta property="og:url" content="{_esc(canonical_full)}">{og_tag}
  <link rel="stylesheet" href="styles.css">
</head>
<body>
  <a class="skip-link" href="#main-content">Skip to main content</a>
  <header class="rws-header">
    <div class="rws-container rws-header-inner">
      <a class="rws-brand" href="{_esc(home_file)}">{_esc(site["title"])}</a>
      <nav class="rws-nav" aria-label="Primary">
          {nav_html}
      </nav>
    </div>
  </header>
  <main id="main-content">
{chr(10).join(rendered_sections)}
  </main>
  <footer class="rws-footer">
    {footer_html}
  </footer>
</body>
</html>
"""
        files[fname] = doc

    sitemap_entries = "\n".join(
        f"  <url>\n    <loc>{_esc(u)}</loc>\n  </url>" for u in sitemap_urls
    )
    files["sitemap.xml"] = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        f"{sitemap_entries}\n"
        "</urlset>\n"
    )
    files["robots.txt"] = f"User-agent: *\nAllow: /\nSitemap: {base_url}/sitemap.xml\n"
    return files


def _check_path_parts(text: str) -> None:
    normalized = text.replace("\\", "/")
    if not normalized or normalized.startswith("//") or re.search(r'[\x00-\x1f<>|"?*]', text):
        raise StudioError("export.invalid_path", "Use a local directory without control characters or device prefixes.")
    if re.match(r"^[cC]:", normalized) or re.match(r"^/+(?:\./+)*mnt/+(?:\./+)*c(?:/|$)", normalized, re.I):
        raise StudioError("export.c_drive_blocked", "Writing exports to C: or /mnt/c is prohibited.", status=403)
    if re.match(r"^[a-zA-Z]:/", normalized) and os.name == "nt":
        normalized = normalized[2:]
    elif os.name == "nt" and normalized.startswith("/"):
        raise StudioError("export.invalid_path", "Absolute paths require an explicit local drive.")
    for part in normalized.split("/"):
        if part in ("", "."):
            continue
        if part == "..":
            raise StudioError("export.traversal_blocked", "Path traversal is prohibited.", status=403)
        if part.casefold().rstrip(" .") in PROTECTED_PATH_SEGMENTS:
            raise StudioError("export.protected_path", "Cannot export to repository or system internals.", status=403)
        if (":" in part or part.endswith((" ", ".")) or
                re.fullmatch(r"con|conin\$|conout\$|aux|nul|prn|(?:com|lpt)[0-9¹²³]", part.split(".")[0].rstrip(), re.I)):
            raise StudioError("export.invalid_path", "Ambiguous or reserved path component.")


def _check_entry(path: Path, *, directory: bool) -> None:
    try:
        info = path.lstat()
    except FileNotFoundError:
        return
    if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise StudioError("export.symlink_blocked", "Export paths cannot contain links or junctions.", status=403)
    if directory:
        if not stat.S_ISDIR(info.st_mode):
            raise StudioError("export.invalid_path", "An export path component is not a directory.")
    elif not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise StudioError("export.invalid_file", "Refusing to overwrite a hard link or special file.")


def _check_directory(path: Path) -> None:
    _check_path_parts(str(path))
    # Inspect lexical ancestors before resolve() can hide a symlink or junction.
    for ancestor in reversed(path.parents):
        _check_entry(ancestor, directory=True)
    _check_entry(path, directory=True)
    _check_path_parts(str(path.resolve()))


def validate_safe_export_dir(raw_output_dir: str, *, data_dir: Path) -> Path:
    text = raw_output_dir
    if not isinstance(text, str) or not text.strip() or text != text.strip():
        raise StudioError("export.invalid_path", "Specify a directory without surrounding whitespace.")
    _check_path_parts(text)
    path = Path(text.replace("\\", "/"))
    if not path.is_absolute():
        path = data_dir.absolute() / "exports" / path
    if path == path.parent:
        raise StudioError("export.invalid_path", "Specify a subdirectory, not a filesystem root.")
    try:
        _check_directory(path)
    except OSError as exc:
        raise StudioError("export.invalid_path", "Cannot inspect the requested export directory.") from exc
    resolved_target = path.resolve()
    resolved_data = data_dir.resolve()
    allowed_exports = (resolved_data / "exports").resolve()
    for protected_root in (resolved_data.parent.parent, Path(__file__).resolve().parent.parent.parent):
        if protected_root != protected_root.parent and (
            resolved_target == protected_root or resolved_target.is_relative_to(protected_root)
        ):
            if resolved_target != allowed_exports and not resolved_target.is_relative_to(allowed_exports):
                raise StudioError(
                    "export.protected_path",
                    "Exports under the apps root must stay inside this app's own data/exports directory.",
                    status=403,
                )
    return path


def evict_page_cache(
    fd_or_path: int | str | os.PathLike[str],
    min_bytes: int = PAGE_CACHE_EVICT_MIN_BYTES,
) -> bool:
    """Best-effort Linux/POSIX page-cache eviction (POSIX_FADV_DONTNEED) for large files."""
    fadvise = getattr(os, "posix_fadvise", None)
    dontneed = getattr(os, "POSIX_FADV_DONTNEED", None)
    if fadvise is None or dontneed is None:
        return False
    if isinstance(fd_or_path, int) and not isinstance(fd_or_path, bool):
        try:
            st = os.fstat(fd_or_path)
            if st.st_size < min_bytes:
                return False
            fadvise(fd_or_path, 0, 0, dontneed)
            return True
        except OSError:
            return False
    path = Path(os.fspath(fd_or_path))
    fd: int | None = None
    try:
        st = path.lstat()
        if not stat.S_ISREG(st.st_mode) or st.st_size < min_bytes:
            return False
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
        fd = os.open(str(path), flags)
        fadvise(fd, 0, 0, dontneed)
        return True
    except OSError:
        return False
    finally:
        if fd is not None:
            try:
                os.close(fd)
            except OSError:
                pass


def prune_stale_export_temps(
    dest_dir: Path,
    *,
    max_age_seconds: float = STALE_TEMP_MAX_AGE_SECONDS,
) -> int:
    """Remove stale (>24h) .rocko-*.tmp regular non-symlink staging files using single-stat scandir."""
    removed = 0
    cutoff = time.time() - max_age_seconds
    try:
        with os.scandir(dest_dir) as entries:
            for entry in entries:
                name = entry.name
                if not (name.startswith(".rocko-") and name.endswith(".tmp")):
                    continue
                try:
                    st = entry.stat(follow_symlinks=False)
                except OSError:
                    continue
                if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
                    continue
                if st.st_mtime < cutoff:
                    try:
                        os.unlink(entry.path)
                        removed += 1
                    except OSError:
                        pass
    except OSError:
        return removed
    return removed


def write_compiled_bundle(files: dict[str, str], dest_dir: Path) -> list[dict[str, Any]]:
    try:
        _check_directory(dest_dir)
        # Validate the entire set before changing existing output.
        for name in files:
            if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,63}\.html|styles\.css|sitemap\.xml|robots\.txt", name):
                raise StudioError("export.invalid_file", "Unsafe compiled filename.")
            _check_path_parts(name)
            _check_entry(dest_dir / name, directory=False)
        dest_dir.mkdir(parents=True, exist_ok=True)
        prune_stale_export_temps(dest_dir)
        encoded_files = {name: content.encode("utf-8") for name, content in files.items()}
        total_bundle_bytes = sum(len(raw) for raw in encoded_files.values())
        evict_threshold = 0 if total_bundle_bytes >= PAGE_CACHE_EVICT_MIN_BYTES else PAGE_CACHE_EVICT_MIN_BYTES
        for name, raw_bytes in encoded_files.items():
            _check_directory(dest_dir)
            target = dest_dir / name
            # Replace each entry atomically without following an existing file link.
            temp_path = dest_dir / f".rocko-{uuid.uuid4().hex}.tmp"
            tmp = temp_path.open("xb")
            try:
                with tmp:
                    tmp.write(raw_bytes)
                    tmp.flush()
                    if len(raw_bytes) >= evict_threshold:
                        try:
                            os.fsync(tmp.fileno())
                        except OSError:
                            pass
                    evict_page_cache(tmp.fileno(), min_bytes=evict_threshold)
                _check_directory(dest_dir)
                _check_entry(target, directory=False)
                os.replace(temp_path, target)
            except BaseException:
                _check_directory(dest_dir)
                temp_path.unlink(missing_ok=True)
                raise
    except OSError as exc:
        raise StudioError("export.write_failed", "Unable to write the requested export directory.") from exc
    return describe_compiled_bundle(files)


def describe_compiled_bundle(files: dict[str, str]) -> list[dict[str, Any]]:
    manifest: list[dict[str, Any]] = []
    for rel_name in sorted(files.keys()):
        content_bytes = files[rel_name].encode("utf-8")
        manifest.append(
            {
                "path": rel_name,
                "bytes": len(content_bytes),
                "sha256": hashlib.sha256(content_bytes).hexdigest(),
            }
        )
    return manifest


def diff_site_payloads(
    before: dict[str, Any],
    after: dict[str, Any],
    *,
    from_label: str,
    to_label: str,
) -> dict[str, Any]:
    site_fields = [key for key in ("title", "base_url", "description", "theme_preset")
                   if before.get("site", {}).get(key) != after.get("site", {}).get(key)]
    before_pages = {p["slug"]: p for p in before.get("pages", [])}
    after_pages = {p["slug"]: p for p in after.get("pages", [])}

    pages_added = sorted(set(after_pages) - set(before_pages))
    pages_removed = sorted(set(before_pages) - set(after_pages))
    pages_changed: list[dict[str, Any]] = []
    sections_added: list[dict[str, Any]] = []
    sections_removed: list[dict[str, Any]] = []
    sections_changed: list[dict[str, Any]] = []
    sections_reordered: list[str] = []

    for slug in sorted(set(before_pages) & set(after_pages)):
        bp = before_pages[slug]
        ap = after_pages[slug]
        changed_fields: list[str] = []
        for f in ("title", "meta_description", "og_image", "canonical_path", "sort_order"):
            if bp.get(f) != ap.get(f):
                changed_fields.append(f)
        if changed_fields:
            pages_changed.append({"slug": slug, "fields": changed_fields})

        b_secs = bp.get("sections", [])
        a_secs = ap.get("sections", [])
        b_map = {s["id"]: s for s in b_secs}
        a_map = {s["id"]: s for s in a_secs}

        for sid in sorted(set(a_map) - set(b_map)):
            sections_added.append({"page_slug": slug, "section_id": sid, "kind": a_map[sid].get("kind", "")})
        for sid in sorted(set(b_map) - set(a_map)):
            sections_removed.append({"page_slug": slug, "section_id": sid, "kind": b_map[sid].get("kind", "")})

        common_b_order = [s["id"] for s in b_secs if s["id"] in a_map]
        common_a_order = [s["id"] for s in a_secs if s["id"] in b_map]
        if common_b_order != common_a_order:
            sections_reordered.append(slug)

        for sid in sorted(set(b_map) & set(a_map)):
            bs = b_map[sid]
            as_ = a_map[sid]
            s_fields = [
                f
                for f in ("kind", "eyebrow", "heading", "subheading", "body", "cta_label", "cta_href", "items", "visible")
                if bs.get(f) != as_.get(f)
            ]
            if s_fields:
                sections_changed.append({"page_slug": slug, "section_id": sid, "fields": s_fields})

    # Also capture sections on newly added / removed pages
    for slug in pages_added:
        for sec in after_pages[slug].get("sections", []):
            sections_added.append({"page_slug": slug, "section_id": sec["id"], "kind": sec.get("kind", "")})
    for slug in pages_removed:
        for sec in before_pages[slug].get("sections", []):
            sections_removed.append({"page_slug": slug, "section_id": sec["id"], "kind": sec.get("kind", "")})

    b_tokens = before.get("tokens") or {}
    a_tokens = after.get("tokens") or {}
    tokens_changed: list[dict[str, Any]] = []
    for k in sorted(set(b_tokens) | set(a_tokens)):
        if b_tokens.get(k) != a_tokens.get(k):
            tokens_changed.append(
                {
                    "token": k,
                    "before": str(b_tokens.get(k, "")),
                    "after": str(a_tokens.get(k, "")),
                }
            )

    b_assets = {a["path"]: a for a in before.get("assets", [])}
    a_assets = {a["path"]: a for a in after.get("assets", [])}
    assets_added = sorted(set(a_assets) - set(b_assets))
    assets_removed = sorted(set(b_assets) - set(a_assets))
    assets_changed = sorted(
        p for p in (set(b_assets) & set(a_assets))
        if (b_assets[p].get("alt"), b_assets[p].get("width"), b_assets[p].get("height"), b_assets[p].get("role"))
        != (a_assets[p].get("alt"), a_assets[p].get("width"), a_assets[p].get("height"), a_assets[p].get("role"))
    )

    summary = (
        f"Diff {from_label} -> {to_label}: "
        f"site ~{len(site_fields)}, pages +{len(pages_added)}/-{len(pages_removed)}/~{len(pages_changed)}, "
        f"sections +{len(sections_added)}/-{len(sections_removed)}/~{len(sections_changed)}, "
        f"reordered {len(sections_reordered)} page(s), tokens ~{len(tokens_changed)}, assets +{len(assets_added)}/-{len(assets_removed)}/~{len(assets_changed)}."
    )
    return {
        "from": from_label,
        "to": to_label,
        "site_fields_changed": site_fields,
        "pages_added": pages_added,
        "pages_removed": pages_removed,
        "pages_changed": pages_changed,
        "sections_added": sections_added,
        "sections_removed": sections_removed,
        "sections_changed": sections_changed,
        "sections_reordered": sections_reordered,
        "tokens_changed": tokens_changed,
        "assets_added": assets_added,
        "assets_removed": assets_removed,
        "assets_changed": assets_changed,
        "summary": summary,
    }


def check_preflight_export_path(raw_path: str | None, *, data_dir: Path) -> tuple[bool, str]:
    if raw_path is None:
        raw_path = "."
    try:
        resolved = validate_safe_export_dir(raw_path, data_dir=data_dir)
        return True, f"Safe export path verified: {resolved}"
    except StudioError as exc:
        return False, f"{exc.code}: {exc.message}"
