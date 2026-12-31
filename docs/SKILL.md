# Rocko Web Studio — Agent Co-Drive Skill (`rocko-web-studio`)

This operational skill teaches any Agent Rocko role (Master Rocko, sub-orchestrators, workers, and reviewers) how to co-drive **`rocko-web-studio`** cleanly alongside a human designer or engineer in the Canvas UI.

## Core Rule: Drive via Typed Tools, Never UI Clicks

Both the human's Canvas UI and every agent role operate against the same private SQLite WAL store (`data/app.sqlite3`). When the input schema accepts it, pass an informative `actor` string (for example `"master-rocko"`, `"design-worker"`, `"seo-reviewer"`) so the shared activity feed clearly records who made each change.

## Tool Side-Effect Matrix

| Tool | Permissions | SQLite / Disk Effect | Bumps Site `revision` | Bumps Session `revision` | Logs Activity | Supports `expected_revision` |
| --- | --- | --- | --- | --- | --- | --- |
| `site_list` | `data.read` | Read-only (seeds empty DB on first open) | No | No | No | No |
| `site_get` | `data.read` | Read-only | No | No | No | No |
| `seo_audit` | `data.read` | Read-only | No | No | No | No |
| `accessibility_audit` | `data.read` | Read-only | No | No | No | No |
| `preflight` | `data.read` | Read-only | No | No | No | No |
| `site_create` | `data.read`, `data.write` | Creates site + index page + starter hero | Starts at `1` | **Yes** | Appends entry | No |
| `page_save` | `data.read`, `data.write` | Upserts or deletes page metadata | **Yes** | **Yes** | Appends entry | **Yes** (site) |
| `section_manage` | `data.read`, `data.write` | Adds, updates, reorders, or deletes section | **Yes** | **Yes** | Appends entry | **Yes** (site) |
| `tokens_save` | `data.read`, `data.write` | Updates semantic CSS tokens / preset | **Yes** | **Yes** | Appends entry | **Yes** (site) |
| `asset_register` (`list`) | `data.read`, `data.write` | Read-only | No | No | No | No |
| `asset_register` (`upsert`/`remove`) | `data.read`, `data.write` | Registers or removes local asset ref | **Yes** | **Yes** | Appends entry | **Yes** (site) |
| `component_library` (`list`) | `data.read`, `data.write` | Read-only | No | No | No | No |
| `component_library` (`save`/`delete`) | `data.read`, `data.write` | Creates or deletes custom section preset | No | No | Appends on `save` | No |
| `component_library` (`apply`) | `data.read`, `data.write` | Inserts preset section onto target page | **Yes** | **Yes** | Appends entry | **Yes** (site) |
| `diff_snapshot` (`list`/`diff`) | `data.read`, `data.write` | Read-only | No | No | No | No |
| `diff_snapshot` (`save`/`delete`) | `data.read`, `data.write` | Saves or deletes frozen snapshot | No | No | Appends on `save` | No |
| `export_static_site` (`dry_run: true`) | `data.read`, `workspace.write` | Compiles in memory only | No | No | No | No |
| `export_static_site` (`dry_run: false`) | `data.read`, `workspace.write` | Writes HTML5 + CSS + sitemap + robots to safe non-`C:` directory | No | No | No | No |
| `session_state` (`get`) | `data.read`, `data.write` | Read-only | No | No | No | No |
| `session_state` (`update`/`clear_activity`) | `data.read`, `data.write` | Updates active site/page/viewport or clears activity | No | **Yes** | Appends / clears | **Yes** (session) |

## Recommended Co-Drive Workflow

1. **Preflight & Orientation**
   - Call `preflight` to verify SQLite WAL mode, WCAG 2.2 luminance engine self-test, and export path safety guardrails.
   - Call `site_list` and `session_state` (`action: "get"`) to see the active site, active page, and current viewport (`375`, `768`, or `1440`).
   - Call `site_get` (`site_id`) and capture `revision` before making any mutations.

2. **Freeze a Baseline Snapshot Before Large Edits**
   - Call `diff_snapshot` with `{"action": "save", "name": "before-copy-refresh", "note": "Baseline before hero & token pass", "actor": "design-worker"}`.
   - Use the returned snapshot name or ID for comparison. The reference `__current__` selects live data. A renamed page appears as a removal and an addition, including its sections.

3. **Author Pages, Sections & Assets Safely (Optimistic Concurrency)**
   - Always pass `expected_revision` on `page_save`, `section_manage`, `tokens_save`, `asset_register` (`upsert`/`remove`), and `component_library` (`apply`).
   - For a new page, set `create_only: true` to avoid modifying an existing slug. A site supports 64 pages with up to 64 sections per page and 32 items per section.
   - When adding pages via `page_save`, target title lengths of `30–60` characters, meta descriptions of `80–160` characters, a canonical path beginning with `/`, and a registered `og_image`.
   - Use typed section kinds (`hero`, `features_bento`, `metrics`, `pricing`, `faq`, `docs_split`, `changelog`, `cta`, `footer`) and put the primary heading first. The first visible non-footer section with a nonblank heading supplies the only `<h1>`. Later headings use `<h2>`.
   - Register local images via `asset_register` with explicit `width`, `height`, and descriptive `alt` text (non-empty unless `role: "icon"` is decorative).

4. **Tune Design Tokens & Verify Real WCAG 2.2 Contrast**
   - Call `tokens_save` with semantic tokens (`surface`, `panel`, `inset`, `ink`, `muted`, `accent`, `accent_ink`, `border`, `focus_ring`, radii, spacing, `font_scale`) or a built-in `theme_preset`.
   - Inspect `contrast_report.pairs` returned directly by `tokens_save` — ensure every text pair meets `>= 4.5:1` (AA) or `>= 7.0:1` (AAA) and all focus-ring pairs plus `accent_on_surface` meet `>= 3.0:1`.

5. **Run Automated Quality Gates Before Export**
   - Call `seo_audit` and resolve any `error` or `warning` findings (title/meta length, duplicate titles, missing `<h1>`, missing `alt`, OpenGraph completeness, canonical validity, `sitemap.xml` readiness).
   - Call `accessibility_audit` and confirm `wcag_level` is `"AA"` or `"AAA"`, `landmarks_ok: true`, `focus_ring_ok: true`, and zero vague CTA labels (`"click here"`, `"more"`).

6. **Review Diff & Export Zero-Dependency Static Bundle**
   - Call `diff_snapshot` (`action: "diff"`, `from_snapshot: "v1-initial-launch"`, `to_snapshot: "__current__"`) to verify exact structural changes.
   - Call `export_static_site` with `dry_run: true` first to inspect the file manifest (`index.html`, `<slug>.html`, `styles.css`, `sitemap.xml`, `robots.txt`), then pass a safe relative folder (under `data/exports`) or non-`C:` path with `dry_run: false`.
   - Only use a trusted directory on a local volume. Existing linked files, symlinks, junctions, traversal, ambiguous drive paths and protected directories are blocked. Each file is replaced separately. Deploy asset files separately and remove obsolete HTML from the deployment after renaming pages.
   - Never pass `C:\`, `/mnt/c`, `..`, or `.git` paths — `export_static_site` strictly rejects them.

## Reading large results

A response with `truncated: true` contains partial lists or previews. Diff summary counts and audit scores still cover the full comparison or audit. Never save a partial section as a replacement.

For a truncated `site_get`, request the same explicit `site_id` with `chunk_offset: 0`. Append each returned `chunk` in order and use the returned `next_offset` for the next request. Stop when it is zero. Require the same `content_hash` on every response, restart if it changes, and parse the concatenated text as JSON. Use the revision from that complete copy.

## Conflict Handling (`apps.revision_conflict`)

If a human edits in the Canvas UI while an agent is preparing a patch, the mutating tool returns:

```json
{"ok": false, "error": {"code": "apps.revision_conflict", "message": "..."}, "current_revision": 7}
```

Never blindly overwrite. Call `site_get` (or `session_state` `action: "get"` for session conflicts), inspect the human's latest edits, merge your update cleanly, and retry with the fresh `current_revision`.

## Role-Specific Guidance

- **Orchestrators:** Check `site_list` + `session_state` (`get`), freeze a named baseline via `diff_snapshot` (`save`), assign focused scopes (e.g. copy/sections vs. tokens/a11y) to workers, and inspect `diff_snapshot` (`diff`) before final export.
- **Workers:** Scope mutations strictly to assigned pages or tokens, always pass `expected_revision` and a clear `actor` name, keep CTA copy specific, and validate with `seo_audit` + `accessibility_audit` before finishing.
- **Reviewers:** Stick to strictly read-only tools (`site_list`, `site_get`, `seo_audit`, `accessibility_audit`, `preflight`) plus read-only sub-actions (`diff_snapshot` `list`/`diff`, `component_library` `list`, `asset_register` `list`, `session_state` `get`, `export_static_site` `dry_run: true`).

## Distilled Engineering Lessons

- **Closed Schemas & Depth Bounds:** Keep every `rocko-app.json` tool object closed (`additionalProperties: false`), schema depth `<= 6`, per-tool schema `<= 8,192 B`, and total manifest `< 65,536 B`. Never use unsupported JSON Schema keys (`default`, `format`, `oneOf`, `anyOf`, `pattern`).
- **Host Sync Budget:** Keep stdout JSON strictly `<= 36,000 B` (below the 40 KiB host bridge cap) and trim previews/lists gracefully without adding undeclared output keys.
- **Windows File-Lock Hygiene:** Open SQLite with `WAL` + `busy_timeout = 30000` + `foreign_keys = ON` and always close connections inside `try/finally`.
- **Strict CSP & XSS Immunity:** Never use inline scripts, inline `style="..."` attributes, or `innerHTML` in `ui/`; always escape HTML text and sanitize `href` schemes (`javascript:` / `data:` blocked) in exported static bundles.
