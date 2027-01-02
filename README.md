# Rocko Web Studio

![Rocko Web Studio workbench with a site preview and inspector](docs/hero.png)

**Visual static site, semantic section library, design-token, SEO & WCAG 2.2 accessibility workbench with zero-dependency multi-page static HTML5/CSS/sitemap export — built as an official MIT Tier 2 Agent Rocko App (`rocko-web-studio`, `v0.1.2`).**

## Highlights

- **Zero-Bloat Portable Tier 2 Architecture:** Pure Python stdlib backend (`requirements: []`, `isolate_from_shared: true`), private SQLite WAL persistence (`data/app.sqlite3`), zero npm/pip/CDN runtime dependencies, works 100% offline.
- **Architectural Blueprint Canvas UI:** Dark drafting slate (`#0C0E13`), inspector rail (`#141821`), recessed token well (`#080A0E`), single blueprint indigo accent (`#6366F1` / `#4F46E5` AA CTA fill), live responsive viewport ruler (`375px` / `768px` / `1440px`), strict CSP, and zero `innerHTML`.
- **Real WCAG 2.2 Contrast Engine:** Linearized sRGB relative-luminance contrast calculation for text on surface, panel and inset backgrounds, button colors and focus rings (`AA` / `AAA` / `FAIL` live badges).
- **Automated SEO & Accessibility Audits:** Checks page titles (`30–60` chars), meta descriptions (`80–160` chars), single-`<h1>` hierarchy, landmark coverage, vague CTA text, missing `alt` attributes, OpenGraph completeness, canonical URLs, and `sitemap.xml` readiness.
- **Human + Agent Co-Drive Safety:** Supply `expected_revision` on site edits and session updates to detect concurrent changes. A stale write returns `apps.revision_conflict` with the latest revision.
- **Zero-Dependency Static Bundle Export:** Compiles XSS-escaped HTML5 pages, semantic token `styles.css`, `sitemap.xml`, and `robots.txt` with zero CDN calls, guarded Linux page-cache eviction (`POSIX_FADV_DONTNEED`) on large writes, stale temp cleanup, and strict non-`C:` / anti-traversal / anti-symlink export guardrails.
- **Live Canvas Auto-Sync:** Content and export writes atomically advance `app_state.state_revision` in `data/app.sqlite3`, while the Canvas UI coalesces read-only refreshes without interrupting active form focus or unsaved edits.
- **Starter Seed Included:** Initializes automatically with the **Agent Rocko Product Launch Site** (Home + Docs pages, 5 rich sections, semantic tokens, registered OG assets, built-in component presets, and baseline snapshot `v1-initial-launch`).

## 14 Typed Tools

| Tool | Permissions | Purpose |
| --- | --- | --- |
| `site_list` | `data.read` | List site projects with page/section counts, audit scores, and revision |
| `site_create` | `data.read`, `data.write` | Create a new site with title, base URL, description, and theme preset |
| `site_get` | `data.read` | Retrieve full site pages, sections, design tokens, contrast report, assets, and snapshots |
| `page_save` | `data.read`, `data.write` | Create, update, rename, or delete pages with `expected_revision` |
| `section_manage` | `data.read`, `data.write` | Add, update, reorder, or delete typed semantic sections (`hero`, `features_bento`, `metrics`, `pricing`, `faq`, `docs_split`, `changelog`, `cta`, `footer`) |
| `tokens_save` | `data.read`, `data.write` | Update semantic CSS tokens or apply theme presets with computed WCAG 2.2 ratios |
| `asset_register` | `data.read`, `data.write` | Register, update, list, or remove local static assets with alt-text recommendations |
| `seo_audit` | `data.read` | Audit title/meta length, heading outline, alt coverage, OpenGraph, canonical URL, and sitemap readiness |
| `accessibility_audit` | `data.read` | Run WCAG 2.2 automated audit over token luminance, landmarks, headings, links, alt text, and focus ring |
| `component_library` | `data.read`, `data.write` | Browse built-in & custom reusable section presets (`list`, `save`, `apply`, `delete`) |
| `export_static_site` | `data.read`, `workspace.write` | Compile & export multi-page HTML5 + `styles.css` + `sitemap.xml` + `robots.txt` safely off `C:` |
| `diff_snapshot` | `data.read`, `data.write` | Freeze named snapshots and diff added/removed/changed pages, sections, tokens, and assets |
| `session_state` | `data.read`, `data.write` | Sync shared UI + agent state (`active_site_id`, `active_page_slug`, `viewport_px`, `activity`) |
| `preflight` | `data.read` | Verify SQLite WAL storage, WCAG luminance engine self-test, and export path guardrails |

## Editing and exporting

- Choose a preview width to lay out the artboard at 375, 768 or 1440 CSS pixels. Scroll the canvas for wider views. Hidden sections remain editable in the section stack.
- In standalone preview, changes last only for the current session. The local contrast calculator works offline. Connect to Canvas for persistence, full audits, snapshots and export. Automated findings still need a manual accessibility review.
- Use an HTTP(S) origin without credentials, a path, a query or a fragment. Give each page a unique root-relative canonical path. Register local Open Graph images and deploy their files separately. The asset registry stores references and metadata only.
- Use a dedicated, trusted output folder. Relative paths start under `data/exports`. The compiler replaces matching files individually and leaves unrelated files in place. Review the manifest before publishing, especially after renaming or deleting pages.
- Tool results fit within 36,000 UTF-8 bytes. A `truncated` flag marks partial results. The editor automatically retrieves complete site data before editing. See the [tool guide](docs/SKILL.md) for the chunk protocol.

## Architecture

```text
rocko-web-studio/
├── rocko-app.json        # Closed v1 manifest (14 tools, strict schemas)
├── src/
│   ├── main.py           # Direct invoke(), CLI, and bounded stdio JSON/JSONL entrypoint
│   ├── storage.py        # Private SQLite WAL schema, optimistic locking, and starter seed
│   ├── engine.py         # WCAG 2.2 luminance math, SEO/a11y audits, static compiler & diff engine
│   └── tools.py          # 14 typed tool handlers & read-only guardrails
├── ui/
│   ├── index.html        # Strict-CSP 3-pane architectural workbench
│   ├── styles.css        # Drafting slate design system & responsive layouts
│   ├── bridge.js         # rocko-app-bridge v1 postMessage client
│   └── app.js            # Zero-innerHTML workbench controller + standalone fallback
├── CHANGELOG.md          # Release history
├── docs/
│   ├── hero.png          # Workbench preview
│   └── SKILL.md          # Operational co-drive skill & Tool Side-Effect Matrix
└── tests/
    ├── test_app.py       # Contract, tool, security, concurrency & UI test suite
    ├── test_hardening.py # Host sync, stdout budget, page-cache & path guardrail tests
    └── ui.test.mjs       # Node manifest, strict CSP & live-sync contract tests
```

## Installing in Agent Rocko

Install directly as a local or GitHub Rocko App from Agent Rocko's Apps panel (`rocko-web-studio`), or open in Canvas once installed. See [docs/SKILL.md](docs/SKILL.md) for agent co-drive workflows.

## Local Development & Verification

Run linting, Python tests, and Node UI contract tests:

```bash
ruff check --select E4,E7,E9,F src tests
python -m pytest -q
node --test tests/ui.test.mjs
```

See [CHANGELOG.md](CHANGELOG.md) for release history.

Inspect tools via CLI:

```bash
python src/main.py --list-tools
python src/main.py --data-dir ./data --tool preflight
```

## License

MIT License — Copyright (c) 2026 aivrar. See [LICENSE](LICENSE).
