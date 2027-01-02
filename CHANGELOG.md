# Changelog

All notable changes to **Rocko Web Studio** (`rocko-web-studio`) are documented in this file.

## [0.1.2] - 2027-01-02

### Added
- Guarded `evict_page_cache(fd_or_path, min_bytes=4*1024*1024)` helper using `os.posix_fadvise(..., os.POSIX_FADV_DONTNEED)` for large static bundle exports (`>= 4 MiB`), with clean cross-platform fallback on Windows and symlink-safe path handling.
- Stale export staging cleanup (`prune_stale_export_temps`) pruning abandoned `.rocko-*.tmp` files older than 24 hours via single-stat `os.scandir`.
- ANSI and control-character sanitization (`sanitize_text_for_log`) on serialized error responses.
- Node UI & contract test suite (`tests/ui.test.mjs`) validating manifest budget, version, `requirements == []`, strict CSP, `node --check` on `ui/*.js`, and coalesced `onState` live-sync behavior.
- Python hardening test suite (`tests/test_hardening.py`) covering 8-column host `app_state` revision bumps, worst-case ASCII + UTF-8 36 KiB stdout budget enforcement, `POSIX_FADV_DONTNEED` eviction, and off-`C:` / symlink guardrails.

### Changed
- Upgraded `bump_host_state_revision` to create the host-compatible 8-column `app_state` table if absent, update only `state_revision` and `updated_at_ns` while preserving host-owned columns (`state_json`, `last_actor_*`, `last_tool`), honor `context["db_path"]`, and bump on disk exports (`export_static_site` with `dry_run=false`) while never bumping on read-only tools or `session_state`.
- Hardened `src/main.py` and `site_get` chunking to enforce the 36 KiB stdout budget across both worst-case ASCII (`ensure_ascii=True`) and UTF-8 (`ensure_ascii=False`) JSON serialization.
- Upgraded `ui/app.js` `onState` / `host.state.changed` handling to coalesce read-only background syncs via a `pendingSync` queue flushed on `finally`, `pointerup`, `pointercancel`, `focusout`, `blur`, and dialog `close`, preserving active form focus and unsaved drafts without leaving dirty flags stuck across switches.
- Updated `.github/workflows/ci.yml` to run `ruff check --select E4,E7,E9,F src tests`, `pytest`, and `node --test tests/ui.test.mjs`.

## [0.1.1] - 2026-06-15

### Changed
- Hardened apps-root export path containment, host `app_state.state_revision` live-refresh sync, UI items editor rendering, unsaved-edits guard (`canLeave`), and 920px responsive pane breakpoint.
- Upgraded studio hero banner in `docs/hero.png`.

## [0.1.0] - 2026-05-01

### Added
- Initial MIT release of Rocko Web Studio: 14 closed-schema Python tools, SQLite WAL storage with starter launch site seed, WCAG 2.2 luminance contrast engine, SEO & accessibility audits, snapshot diff ledger, zero-dependency static HTML5/CSS/sitemap export, and strict-CSP 3-pane Canvas UI.
