/**
 * Rocko Web Studio — Interactive Drafting Workbench Controller.
 * Imports rocko-app-bridge v1 from ./bridge.js and renders 100% safely via pure DOM nodes.
 */

import { APP_ID, connect } from './bridge.js';

const COLOR_TOKEN_SPECS = [
  { key: 'surface', label: 'Surface' },
  { key: 'panel', label: 'Panel' },
  { key: 'inset', label: 'Inset Well' },
  { key: 'ink', label: 'Primary Ink' },
  { key: 'muted', label: 'Muted Ink' },
  { key: 'accent', label: 'Accent Fill' },
  { key: 'accent_ink', label: 'Accent Ink' },
  { key: 'border', label: 'Border' },
  { key: 'focus_ring', label: 'Focus Ring' },
];

const THEME_PRESET_TOKENS = {
  'blueprint-slate': {
    surface: '#0C0E13', panel: '#141821', inset: '#080A0E', ink: '#F3F5FA', muted: '#9AA4B8',
    accent: '#4F46E5', accent_ink: '#FFFFFF', border: '#242B3D', focus_ring: '#818CF8',
    radius_sm: 6, radius_md: 10, radius_lg: 14, space_unit: 8, font_scale: 1.25,
  },
  'editorial-paper': {
    surface: '#FAF8F4', panel: '#FFFFFF', inset: '#F1EEE7', ink: '#18181B', muted: '#52525B',
    accent: '#1D4ED8', accent_ink: '#FFFFFF', border: '#DCD8CE', focus_ring: '#1D4ED8',
    radius_sm: 4, radius_md: 8, radius_lg: 12, space_unit: 8, font_scale: 1.25,
  },
  'terminal-moss': {
    surface: '#0B100E', panel: '#121A17', inset: '#070B09', ink: '#EDF5F0', muted: '#96ABA0',
    accent: '#047857', accent_ink: '#FFFFFF', border: '#1F2E28', focus_ring: '#34D399',
    radius_sm: 4, radius_md: 8, radius_lg: 12, space_unit: 8, font_scale: 1.2,
  },
  'studio-sand': {
    surface: '#F5F2EB', panel: '#FFFEFB', inset: '#EAE4D8', ink: '#1C1917', muted: '#57534E',
    accent: '#B45309', accent_ink: '#FFFFFF', border: '#D6CFC0', focus_ring: '#92400E',
    radius_sm: 6, radius_md: 12, radius_lg: 16, space_unit: 8, font_scale: 1.25,
  },
};

// Local WCAG 2.2 luminance calculator for instant preview feedback & standalone mode
function parseHex(hex) {
  const clean = String(hex || '').trim().toUpperCase();
  if (/^#[0-9A-F]{6}$/.test(clean)) return clean;
  if (/^#[0-9A-F]{3}$/.test(clean)) {
    return `#${clean[1]}${clean[1]}${clean[2]}${clean[2]}${clean[3]}${clean[3]}`;
  }
  return null;
}

function luminance(hex) {
  const norm = parseHex(hex);
  if (!norm) return NaN;
  const channels = [1, 3, 5].map((i) => {
    const cs = parseInt(norm.slice(i, i + 2), 16) / 255;
    return cs <= 0.04045 ? cs / 12.92 : ((cs + 0.055) / 1.055) ** 2.4;
  });
  return 0.2126 * channels[0] + 0.7152 * channels[1] + 0.0722 * channels[2];
}

function contrastRatio(fg, bg) {
  const l1 = luminance(fg);
  const l2 = luminance(bg);
  return (Math.max(l1, l2) + 0.05) / (Math.min(l1, l2) + 0.05);
}

function computeLocalContrastReport(tokens) {
  const t = { ...THEME_PRESET_TOKENS['blueprint-slate'], ...(tokens || {}) };
  if (COLOR_TOKEN_SPECS.some(({ key }) => !parseHex(t[key]))) {
    return { overall_level: 'Invalid color', all_aa_passed: false, pairs: [] };
  }
  const specs = [
    ['ink_on_surface', 'Primary Ink / Surface', t.ink, t.surface, 4.5, 'text'],
    ['ink_on_panel', 'Primary Ink / Panel', t.ink, t.panel, 4.5, 'text'],
    ['muted_on_surface', 'Muted Ink / Surface', t.muted, t.surface, 4.5, 'text'],
    ['muted_on_panel', 'Muted Ink / Panel', t.muted, t.panel, 4.5, 'text'],
    ['ink_on_inset', 'Primary Ink / Inset', t.ink, t.inset, 4.5, 'text'],
    ['muted_on_inset', 'Muted Ink / Inset', t.muted, t.inset, 4.5, 'text'],
    ['focus_ring_on_panel', 'Focus Ring / Panel', t.focus_ring, t.panel, 3.0, 'ui'],
    ['focus_ring_on_inset', 'Focus Ring / Inset', t.focus_ring, t.inset, 3.0, 'ui'],
    ['accent_ink_on_accent', 'Button Ink / Accent', t.accent_ink, t.accent, 4.5, 'text'],
    ['accent_on_surface', 'Accent / Surface (UI)', t.accent, t.surface, 3.0, 'ui'],
    ['focus_ring_on_surface', 'Focus Ring / Surface', t.focus_ring, t.surface, 3.0, 'ui'],
  ];
  let allAA = true;
  let allAAA = true;
  const pairs = specs.map(([id, label, fg, bg, minReq, cat]) => {
    const ratio = contrastRatio(fg, bg);
    const passes = ratio >= minReq;
    if (!passes) allAA = false;
    if (cat === 'text' && ratio < 7.0) allAAA = false;
    const grade = cat === 'text'
      ? (ratio >= 7.0 ? 'AAA' : (ratio >= 4.5 ? 'AA' : (ratio >= 3.0 ? 'AA-Large' : 'FAIL')))
      : (ratio >= 3.0 ? 'PASS' : 'FAIL');
    return { id, label, fg: parseHex(fg), bg: parseHex(bg), ratio, min_required: minReq, passes, grade };
  });
  return {
    overall_level: allAA && allAAA ? 'AAA' : (allAA ? 'AA' : 'FAIL'),
    all_aa_passed: allAA,
    pairs,
  };
}

function displayRatio(ratio) {
  return (Math.floor(ratio * 100) / 100).toFixed(2);
}

// Standalone offline mirror when opened directly outside Agent Rocko Canvas
function createStandaloneSeed() {
  const tokens = { ...THEME_PRESET_TOKENS['blueprint-slate'] };
  return {
    sites: [
      {
        id: 'agent-rocko-launch',
        title: 'Agent Rocko Product Launch Site',
        base_url: 'https://agentrocko.dev',
        description: 'Local-first multi-agent studio with isolated Rocko Apps and deterministic static tooling.',
        theme_preset: 'blueprint-slate',
        revision: 1,
        last_audit_score: 98,
        pages: [
          {
            id: 'page-launch-home',
            slug: 'index',
            title: 'Agent Rocko — Local-First Multi-Agent Studio',
            meta_description: 'Build, test, and ship isolated Rocko Apps with deterministic Python tools, strict-CSP Canvas UIs, and zero cloud lock-in.',
            og_image: 'assets/og-launch.png',
            canonical_path: '/',
            sort_order: 0,
            sections: [
              {
                id: 'sec-home-hero',
                kind: 'hero',
                eyebrow: 'ROCKO APPS V1.5',
                heading: 'Build Local-First Agent Apps Without Bloat',
                subheading: 'Isolated pure-Python backends, strict-CSP Canvas workbenches, and deterministic contracts that run cleanly offline.',
                body: 'Rocko Web Studio compiles semantic sections and verified design tokens into portable static sites.',
                cta_label: 'Read Architecture Docs',
                cta_href: 'docs.html',
                visible: true,
                sort_order: 0,
                items: [
                  { title: 'Zero External CDNs', description: 'Self-contained HTML5 and CSS output.', badge: 'Offline' },
                  { title: 'WCAG 2.2 Luminance', description: 'Real sRGB contrast auditing on every token.', badge: 'AA/AAA' },
                ],
              },
              {
                id: 'sec-home-bento',
                kind: 'features_bento',
                eyebrow: 'WORKBENCH ARCHITECTURE',
                heading: 'Designed for Human + Agent Co-Drive',
                subheading: 'Optimistic revision checks keep edits conflict-safe.',
                body: '',
                cta_label: '',
                cta_href: '',
                visible: true,
                sort_order: 1,
                items: [
                  { title: 'Closed Tool Schemas', description: 'Strict schema validation with additionalProperties disabled.', badge: 'Contract' },
                  { title: 'Live WCAG Contrast Engine', description: 'Real luminance ratios for text, buttons, and focus rings.', badge: 'WCAG 2.2' },
                ],
              },
              {
                id: 'sec-home-metrics',
                kind: 'metrics',
                eyebrow: 'ENGINEERED GUARANTEES',
                heading: 'Zero-Bloat Portable Performance',
                subheading: 'Deterministic compilation with verifiable budgets.',
                body: '',
                cta_label: '',
                cta_href: '',
                visible: true,
                sort_order: 2,
                items: [
                  { title: 'Runtime Dependencies', value: '0', description: 'Pure Python stdlib + vanilla UI' },
                  { title: 'Host Sync Budget', value: '36 KiB', description: 'Bounded JSON payloads' },
                ],
              },
            ],
          },
          {
            id: 'page-launch-docs',
            slug: 'docs',
            title: 'Architecture Docs — Agent Rocko App Platform',
            meta_description: 'Complete engineering reference for rocko-app.json closed schemas, SQLite WAL storage, WCAG contrast audits, and static export.',
            og_image: 'assets/og-docs.png',
            canonical_path: '/docs.html',
            sort_order: 1,
            sections: [
              {
                id: 'sec-docs-split',
                kind: 'docs_split',
                eyebrow: 'TECHNICAL REFERENCE',
                heading: 'Static Site Pipeline & Manifest Contracts',
                subheading: 'How pages, tokens, audits, and static bundles stay deterministic.',
                body: '',
                cta_label: 'Return to Launch Overview',
                cta_href: 'index.html',
                visible: true,
                sort_order: 0,
                items: [
                  { title: '1. Semantic Content Model', description: 'Typed sections stored in SQLite WAL.', badge: 'Storage' },
                  { title: '2. Safe Static Export', description: 'Escaped HTML5 + styles.css + sitemap.xml + robots.txt.', badge: 'Export' },
                ],
              },
              {
                id: 'sec-docs-faq',
                kind: 'faq',
                eyebrow: 'COMMON QUESTIONS',
                heading: 'Architecture & Deployment FAQ',
                subheading: 'Answers for shipping static sites locally.',
                body: '',
                cta_label: '',
                cta_href: '',
                visible: true,
                sort_order: 1,
                items: [
                  { title: 'Why zero external CDNs?', description: 'Guaranteed offline loading and effortless strict CSP compliance.' },
                ],
              },
            ],
          },
        ],
        tokens,
        assets: [
          {
            id: 'asset-og-launch',
            path: 'assets/og-launch.png',
            alt: 'Agent Rocko Product Launch workbench interface',
            width: 1200,
            height: 630,
            role: 'og',
          },
        ],
        snapshots: [
          {
            id: 'snap-initial-launch',
            name: 'v1-initial-launch',
            note: 'Seeded starter baseline',
            site_revision: 1,
            created_at: new Date().toISOString(),
          },
        ],
      },
    ],
    presets: [
      { id: 'preset-hero-launch', name: 'Product Launch Hero', kind: 'hero', category: 'Landing', builtin: true },
      { id: 'preset-features-bento', name: 'Four-Card Bento Grid', kind: 'features_bento', category: 'Features', builtin: true },
      { id: 'preset-metrics-strip', name: 'Quantitative Metrics Strip', kind: 'metrics', category: 'Proof', builtin: true },
      { id: 'preset-cta-banner', name: 'Focused Closing CTA', kind: 'cta', category: 'Conversion', builtin: true },
    ],
    session: {
      revision: 1,
      active_site_id: 'agent-rocko-launch',
      active_page_slug: 'index',
      viewport_px: 1440,
      actor: 'standalone-preview',
      activity: [{ ts: new Date().toISOString(), actor: 'system', tool: 'seed', summary: 'Standalone preview initialized.' }],
    },
  };
}

// Application state
const state = {
  mode: 'connecting', // 'live' | 'standalone'
  sites: [],
  activeSiteId: '',
  siteDetail: null,
  activePageSlug: 'index',
  selectedSectionId: '',
  draftItems: [],
  presets: [],
  seoAudit: null,
  a11yAudit: null,
  session: null,
  preflight: null,
  viewportPx: 1440,
  activeTab: 'section',
  standaloneData: createStandaloneSeed(),
};

let bridge = null;

// Safe DOM helpers (pure createElement + textContent)
function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined && text !== null) node.textContent = String(text);
  return node;
}

function clearNode(node) {
  while (node.firstChild) node.removeChild(node.firstChild);
}

function showAlert(message, { conflict = false } = {}) {
  const banner = document.getElementById('alert-banner');
  const txt = document.getElementById('alert-text');
  const reloadBtn = document.getElementById('btn-alert-reload');
  const dialog = document.querySelector('dialog[open]');
  if (dialog) {
    let error = dialog.querySelector('[role="alert"]');
    if (!error) {
      error = el('p', 'alert-banner');
      error.setAttribute('role', 'alert');
      dialog.prepend(error);
    }
    error.textContent = message;
  }
  txt.textContent = message;
  reloadBtn.hidden = !conflict;
  banner.hidden = false;
}

function hideAlert() {
  document.getElementById('alert-banner').hidden = true;
}

function setConnectionMode(mode) {
  state.mode = mode;
  const pill = document.getElementById('conn-pill');
  pill.dataset.state = mode;
  pill.textContent = mode === 'live' ? 'Canvas Live' : (mode === 'standalone' ? 'Standalone Preview' : 'Connecting');
}

// Unified Tool Invocation (live Canvas bridge or standalone fallback)
async function callTool(tool, args = {}) {
  try {
    if (args.site_id && args.expected_revision && args.site_id !== state.siteDetail?.site.id) {
      throw new Error('Please wait for the selected site to load.');
    }
    if (state.mode === 'standalone') return callStandaloneTool(tool, args);
    if (!bridge || state.mode !== 'live') throw new Error('Wait for the studio to connect.');
    return await bridge.invoke(tool, args);
  } catch (err) {
    showAlert(err.message, { conflict: err.isRevisionConflict });
    throw err;
  }
}

function callStandaloneTool(tool, args = {}) {
  const db = state.standaloneData;
  const getSite = (sid) => db.sites.find((s) => s.id === (sid || db.session.active_site_id)) || db.sites[0];

  if (tool === 'site_list') {
    return {
      ok: true,
      total: db.sites.length,
      sites: db.sites.map((s) => ({
        id: s.id,
        title: s.title,
        base_url: s.base_url,
        description: s.description,
        theme_preset: s.theme_preset,
        page_count: s.pages.length,
        section_count: s.pages.reduce((n, p) => n + p.sections.length, 0),
        last_audit_score: s.last_audit_score,
        revision: s.revision,
      })),
    };
  }
  if (tool === 'site_get') {
    const s = getSite(args.site_id);
    return {
      ok: true,
      site: { ...s },
      pages: s.pages,
      tokens: s.tokens,
      contrast_report: computeLocalContrastReport(s.tokens),
      assets: s.assets,
      snapshots: s.snapshots,
      revision: s.revision,
    };
  }
  if (tool === 'site_create') {
    const slug = String(args.title || 'new-site').toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '') || `site-${Date.now()}`;
    if (db.sites.some((s) => s.id === slug)) throw new Error('Site already exists.');
    const preset = args.theme_preset || 'blueprint-slate';
    const created = {
      id: slug,
      title: args.title,
      base_url: args.base_url || 'https://example.com',
      description: args.description || '',
      theme_preset: preset,
      revision: 1,
      last_audit_score: 95,
      tokens: { ...THEME_PRESET_TOKENS[preset] },
      pages: [
        {
          id: `page-${Date.now()}`,
          slug: 'index',
          title: `${args.title} — Official Site`,
          meta_description: args.description || 'Built locally in Rocko Web Studio.',
          og_image: '',
          canonical_path: '/',
          sort_order: 0,
          sections: [
            {
              id: `sec-${Date.now()}`,
              kind: 'hero',
              eyebrow: 'NEW SITE',
              heading: args.title,
              subheading: args.description || 'Start composing semantic sections.',
              body: '',
              cta_label: 'Get Started',
              cta_href: '#main-content',
              visible: true,
              sort_order: 0,
              items: [],
            },
          ],
        },
      ],
      assets: [],
      snapshots: [],
    };
    db.sites.unshift(created);
    db.session.active_site_id = created.id;
    db.session.active_page_slug = 'index';
    return { ok: true, site: created, revision: 1 };
  }
  if (tool === 'page_save') {
    const s = getSite(args.site_id);
    if (args.action === 'delete') {
      if (s.pages.length <= 1) throw new Error('Cannot delete the last page.');
      s.pages = s.pages.filter((p) => p.slug !== args.slug);
    } else {
      const existing = s.pages.find((p) => p.slug === args.slug);
      if (args.create_only && existing) throw new Error('Page slug already exists.');
      if (existing) {
        Object.assign(existing, {
          title: args.title ?? existing.title,
          meta_description: args.meta_description ?? existing.meta_description,
          og_image: args.og_image ?? existing.og_image,
          canonical_path: args.canonical_path ?? existing.canonical_path,
        });
      } else {
        s.pages.push({
          id: `page-${Date.now()}`,
          slug: args.slug,
          title: args.title,
          meta_description: args.meta_description || '',
          og_image: args.og_image || '',
          canonical_path: args.canonical_path || `/${args.slug}.html`,
          sort_order: s.pages.length,
          sections: [],
        });
      }
    }
    db.session.active_page_slug = args.action === 'delete' ? s.pages[0].slug : args.slug;
    s.revision += 1;
    return { ok: true, revision: s.revision };
  }
  if (tool === 'section_manage') {
    const s = getSite(args.site_id);
    const p = s.pages.find((x) => x.slug === args.page_slug) || s.pages[0];
    if (args.action === 'add') {
      const sec = {
        id: `sec-${Date.now()}`,
        kind: args.kind || 'cta',
        eyebrow: args.eyebrow || '',
        heading: args.heading || 'New Section',
        subheading: args.subheading || '',
        body: args.body || '',
        cta_label: args.cta_label || '',
        cta_href: args.cta_href || '',
        items: args.items || [],
        visible: args.visible !== false,
        sort_order: p.sections.length,
      };
      p.sections.push(sec);
      s.revision += 1;
      return { ok: true, section: sec, revision: s.revision };
    }
    if (args.action === 'update') {
      const sec = p.sections.find((x) => x.id === args.section_id);
      if (sec) {
        Object.assign(sec, {
          kind: args.kind ?? sec.kind,
          eyebrow: args.eyebrow ?? sec.eyebrow,
          heading: args.heading ?? sec.heading,
          subheading: args.subheading ?? sec.subheading,
          body: args.body ?? sec.body,
          cta_label: args.cta_label ?? sec.cta_label,
          cta_href: args.cta_href ?? sec.cta_href,
          items: args.items ?? sec.items,
          visible: args.visible !== undefined ? args.visible : sec.visible,
        });
      }
      s.revision += 1;
      return { ok: true, section: sec, revision: s.revision };
    }
    if (args.action === 'reorder' && Array.isArray(args.order)) {
      const byId = new Map(p.sections.map((x) => [x.id, x]));
      p.sections = args.order.map((id, idx) => ({ ...byId.get(id), sort_order: idx })).filter(Boolean);
      s.revision += 1;
      return { ok: true, revision: s.revision };
    }
    if (args.action === 'delete') {
      p.sections = p.sections.filter((x) => x.id !== args.section_id);
      s.revision += 1;
      return { ok: true, revision: s.revision };
    }
  }
  if (tool === 'tokens_save') {
    const s = getSite(args.site_id);
    if (args.theme_preset && THEME_PRESET_TOKENS[args.theme_preset]) {
      s.tokens = { ...THEME_PRESET_TOKENS[args.theme_preset] };
      s.theme_preset = args.theme_preset;
    }
    if (args.tokens) s.tokens = { ...s.tokens, ...args.tokens };
    s.revision += 1;
    return { ok: true, tokens: s.tokens, contrast_report: computeLocalContrastReport(s.tokens), revision: s.revision };
  }
  if (tool === 'asset_register') {
    const s = getSite(args.site_id);
    if (args.action === 'upsert') {
      const idx = s.assets.findIndex((a) => a.path === args.path);
      const item = {
        id: idx >= 0 ? s.assets[idx].id : `asset-${Date.now()}`,
        path: args.path,
        alt: args.alt || '',
        width: Number(args.width) || 0,
        height: Number(args.height) || 0,
        role: args.role || 'other',
      };
      if (idx >= 0) s.assets[idx] = item; else s.assets.push(item);
      s.revision += 1;
      return { ok: true, assets: s.assets, recommendations: !item.alt ? ['Add descriptive alt text for WCAG 1.1.1.'] : [], revision: s.revision };
    }
    if (args.action === 'remove') {
      s.assets = s.assets.filter((a) => a.id !== args.asset_id);
      s.revision += 1;
      return { ok: true, assets: s.assets, recommendations: [], revision: s.revision };
    }
    return { ok: true, assets: s.assets, recommendations: [] };
  }
  if (tool === 'component_library') {
    if (args.action === 'list') return { ok: true, presets: db.presets };
    if (args.action === 'save') {
      const created = { id: `preset-${Date.now()}`, name: args.name, kind: args.kind, category: 'Custom', builtin: false, template: structuredClone(args.template) };
      db.presets.push(created);
      return { ok: true, preset: created };
    }
    if (args.action === 'apply') {
      const preset = db.presets.find((p) => p.id === args.preset_id);
      const s = getSite(args.site_id);
      const pg = s.pages.find((p) => p.slug === args.page_slug) || s.pages[0];
      const sec = {
        id: `sec-${Date.now()}`,
        kind: preset ? preset.kind : 'cta',
        eyebrow: 'PRESET',
        heading: preset ? preset.name : 'Applied Component',
        subheading: 'Inserted from Component Library.',
        body: '',
        cta_label: 'Explore',
        cta_href: 'docs.html',
        visible: true,
        sort_order: pg.sections.length,
        items: [],
      };
      if (preset?.template) Object.assign(sec, structuredClone(preset.template));
      pg.sections.push(sec);
      s.revision += 1;
      return { ok: true, applied_section: sec, revision: s.revision };
    }
  }
  if (tool === 'seo_audit') return null;
  if (tool === 'accessibility_audit') {
    const cr = computeLocalContrastReport(getSite(args.site_id).tokens);
    return {
      wcag_level: cr.overall_level,
      focus_ring_ok: cr.pairs.every((p) => !p.id.startsWith('focus_ring_') || p.passes),
      issues: cr.pairs.filter((p) => !p.passes).map((p) => ({
        severity: 'error', code: 'Contrast', page_slug: '*',
        message: `${p.label} is ${displayRatio(p.ratio)}:1 (needs ${p.min_required}:1).`,
      })),
    };
  }
  if (tool === 'session_state') {
    if (args.action === 'update') {
      if (args.viewport_px) db.session.viewport_px = args.viewport_px;
      if (args.active_site_id) db.session.active_site_id = args.active_site_id;
      if (args.active_page_slug) db.session.active_page_slug = args.active_page_slug;
      db.session.revision += 1;
    } else if (args.action === 'clear_activity') {
      db.session.activity = [];
      db.session.revision += 1;
    }
    return { ok: true, ...db.session };
  }
  if (tool === 'preflight') return null;
  throw new Error('Unavailable in standalone preview.');
}

async function loadSite(siteId) {
  const detail = await callTool('site_get', { site_id: siteId });
  if (!detail.truncated) return detail;
  let offset = 0;
  let hash;
  const chunks = [];
  do {
    const part = await callTool('site_get', { site_id: siteId, chunk_offset: offset });
    if (!part.chunk || (hash && hash !== part.content_hash) || (part.next_offset && part.next_offset <= offset)) {
      showAlert('Site changed during loading. Reload to get a consistent copy.', { conflict: true });
      throw new Error('Incomplete site data');
    }
    hash = part.content_hash;
    chunks.push(part.chunk);
    offset = part.next_offset;
  } while (offset);
  return JSON.parse(chunks.join(''));
}

// Helpers to access current page & section
function getCurrentPage() {
  if (!state.siteDetail || !Array.isArray(state.siteDetail.pages)) return null;
  return state.siteDetail.pages.find((p) => p.slug === state.activePageSlug) || state.siteDetail.pages[0] || null;
}

function getSelectedSection() {
  const page = getCurrentPage();
  if (!page || !Array.isArray(page.sections)) return null;
  return page.sections.find((s) => s.id === state.selectedSectionId) || page.sections[0] || null;
}

// Refresh full state from backend with coalesced read-only live sync
let refreshId = 0;
let draftChanged = false;
let syncInFlight = false;
let syncPromise = null;
let pendingSync = false;
let pointerActive = false;
let lastHostStateRevision = null;

function isEditableControlFocused() {
  if (typeof document.hasFocus === 'function' && !document.hasFocus()) return false;
  const active = document.activeElement;
  if (!active || active === document.body || active === document.documentElement) return false;
  if (active.readOnly || active.disabled) return false;
  if (active.isContentEditable) return true;
  const tag = String(active.tagName || '').toUpperCase();
  const isTextInput =
    tag === 'TEXTAREA' ||
    (tag === 'INPUT' && !/^(checkbox|radio|button|submit|reset|range|color|file)$/i.test(active.type || ''));
  if (!isTextInput) return false;
  return Boolean(active.closest('form, .inspector-body, dialog'));
}

function shouldDeferBackgroundSync() {
  return (
    pointerActive ||
    Boolean(document.querySelector('dialog[open]')) ||
    draftChanged ||
    isEditableControlFocused()
  );
}

function flushPendingSync() {
  if (!pendingSync || state.mode !== 'live' || syncInFlight) return;
  if (shouldDeferBackgroundSync()) return;
  pendingSync = false;
  refreshAll({ background: true }).catch(() => {});
}

function requestLiveSync(msg) {
  if (state.mode !== 'live') return;
  const incomingRev = msg?.state_revision ?? msg?.payload?.state_revision;
  if (typeof incomingRev === 'number' && Number.isFinite(incomingRev)) {
    if (lastHostStateRevision !== null && incomingRev <= lastHostStateRevision && !pendingSync) {
      return;
    }
    lastHostStateRevision = incomingRev;
  }
  if (syncInFlight || shouldDeferBackgroundSync()) {
    pendingSync = true;
    if (draftChanged) {
      showAlert('Shared state changed. Save your draft or reload to discard it.', { conflict: true });
    }
    return;
  }
  refreshAll({ background: true }).catch(() => {});
}

function canLeave() {
  if (!draftChanged) return true;
  showAlert('Unsaved edits in inspector. Save your changes first, or reload to discard them.', { conflict: true });
  return false;
}

async function refreshAll({ preserveSelection = true, background = false } = {}) {
  if (background && shouldDeferBackgroundSync()) {
    pendingSync = true;
    if (draftChanged) {
      showAlert('Shared state changed. Save your draft or reload to discard it.', { conflict: true });
    }
    return;
  }
  if (syncInFlight) {
    if (background) {
      pendingSync = true;
      return;
    }
    if (syncPromise) {
      try {
        await syncPromise;
      } catch {
        // Proceed with foreground refresh after prior sync settles.
      }
    }
  }

  syncInFlight = true;
  const id = ++refreshId;
  const run = (async () => {
    const [listRes, sessionRes, presetRes, preflightRes] = await Promise.all([
      callTool('site_list'),
      callTool('session_state', { action: 'get' }),
      callTool('component_library', { action: 'list' }),
      callTool('preflight'),
    ]);

    if (id !== refreshId) return;
    const sites = listRes.sites || [];
    const siteId = state.activeSiteId || sessionRes.active_site_id || sites[0]?.id;
    if (siteId) {
      const [detail, seo, a11y] = await Promise.all([
        loadSite(siteId),
        callTool('seo_audit', { site_id: siteId }),
        callTool('accessibility_audit', { site_id: siteId }),
      ]);
      if (id !== refreshId) return;
      if (background && shouldDeferBackgroundSync()) {
        pendingSync = true;
        if (draftChanged) {
          showAlert('Shared state changed. Save your draft or reload to discard it.', { conflict: true });
        }
        return;
      }
      if (!sites.some((s) => s.id === siteId)) sites.unshift(detail.site);
      state.activeSiteId = siteId;
      state.siteDetail = detail;
      state.seoAudit = seo;
      state.a11yAudit = a11y;

      const pages = detail.pages || [];
      if (!preserveSelection || !pages.some((p) => p.slug === state.activePageSlug)) {
        const targetSlug = sessionRes.active_page_slug;
        state.activePageSlug = pages.some((p) => p.slug === targetSlug)
          ? targetSlug
          : (pages[0] ? pages[0].slug : 'index');
      }
      const page = getCurrentPage();
      const secs = page ? page.sections : [];
      if (!preserveSelection || !secs.some((s) => s.id === state.selectedSectionId)) {
        state.selectedSectionId = secs[0] ? secs[0].id : '';
      }
    } else {
      if (background && shouldDeferBackgroundSync()) {
        pendingSync = true;
        return;
      }
      state.siteDetail = null;
      state.seoAudit = null;
      state.a11yAudit = null;
    }

    state.sites = sites;
    state.session = sessionRes;
    state.presets = presetRes.presets || [];
    state.preflight = preflightRes;
    if ([375, 768, 1440].includes(sessionRes.viewport_px)) state.viewportPx = sessionRes.viewport_px;
    if (!background) {
      draftChanged = false;
    }
    renderAll();
    if (listRes.truncated || presetRes.truncated) showAlert('Only part of the site or preset list fits this response.');
  })();

  syncPromise = run;
  try {
    await run;
  } finally {
    if (syncPromise === run) {
      syncPromise = null;
    }
    syncInFlight = false;
    if (pendingSync) {
      queueMicrotask(flushPendingSync);
    }
  }
}

// Rendering Pipeline (100% pure DOM nodes)
function renderAll() {
  renderTopbar();
  renderLeftRail();
  renderArtboard();
  renderSectionInspector();
  renderTokensInspector();
  renderAuditsInspector();
  renderAssetsInspector();
  renderShipInspector();
}

function renderTopbar() {
  const select = document.getElementById('site-select');
  clearNode(select);
  for (const s of state.sites) {
    const opt = document.createElement('option');
    opt.value = s.id;
    opt.textContent = s.title;
    opt.selected = s.id === state.activeSiteId;
    select.appendChild(opt);
  }

  document.querySelectorAll('.viewport-ruler .seg-btn').forEach((btn) => {
    const active = Number(btn.dataset.viewport) === state.viewportPx;
    btn.setAttribute('aria-pressed', active ? 'true' : 'false');
  });

  const seoBtn = document.getElementById('meter-seo');
  const seoVal = document.getElementById('meter-seo-val');
  seoVal.textContent = '—';
  seoBtn.dataset.tone = '';
  if (state.seoAudit) {
    seoVal.textContent = `${state.seoAudit.score}`;
    seoBtn.dataset.tone = state.seoAudit.score >= 90 ? 'pass' : (state.seoAudit.score >= 70 ? 'warn' : 'fail');
  }

  const wcagBtn = document.getElementById('meter-wcag');
  const wcagVal = document.getElementById('meter-wcag-val');
  if (state.a11yAudit) {
    wcagVal.textContent = `${state.a11yAudit.wcag_level} ${state.a11yAudit.score ?? "contrast"}`;
    wcagBtn.dataset.tone = state.a11yAudit.wcag_level === 'FAIL' ? 'fail' : 'pass';
  }

  const revEl = document.getElementById('rev-chip');
  revEl.textContent = state.siteDetail ? `rev ${state.siteDetail.revision}` : 'rev --';
}

function renderLeftRail() {
  const pageList = document.getElementById('page-list');
  clearNode(pageList);
  const pages = state.siteDetail ? state.siteDetail.pages : [];

  for (const p of pages) {
    const li = document.createElement('li');
    const btn = el('button', 'page-item-btn');
    btn.type = 'button';
    if (p.slug === state.activePageSlug) btn.setAttribute('aria-current', 'page');
    btn.appendChild(el('span', 'page-slug-text', p.slug === 'index' ? '/ (index)' : `/${p.slug}`));
    btn.appendChild(el('span', 'page-sec-count tabular', `${p.sections.length}`));
    btn.addEventListener('click', () => {
      if (p.slug === state.activePageSlug) return;
      if (!canLeave()) return;
      draftChanged = false;
      state.activePageSlug = p.slug;
      state.selectedSectionId = p.sections[0] ? p.sections[0].id : '';
      renderAll();
      syncSession({ active_page_slug: p.slug });
    });
    li.appendChild(btn);
    pageList.appendChild(li);
  }

  const stack = document.getElementById('section-stack');
  clearNode(stack);
  const page = getCurrentPage();
  const sections = page ? page.sections : [];

  if (sections.length === 0) {
    const empty = el('li', 'empty-state');
    empty.appendChild(el('p', 'empty-title', 'No sections on this page'));
    empty.appendChild(el('p', 'empty-copy', 'Add a hero or apply a preset below.'));
    stack.appendChild(empty);
  } else {
    sections.forEach((sec, index) => {
      const li = el('li', 'stack-card');
      li.dataset.selected = sec.id === state.selectedSectionId ? 'true' : 'false';
      li.dataset.hidden = sec.visible ? 'false' : 'true';

      const selBtn = el('button', 'stack-select-btn');
      selBtn.type = 'button';
      selBtn.setAttribute('aria-pressed', String(sec.id === state.selectedSectionId));
      selBtn.appendChild(el('span', 'stack-kind', sec.kind.replace('_', ' ') + (sec.visible ? '' : ' · hidden')));
      selBtn.appendChild(el('span', 'stack-heading', sec.heading || '(Untitled section)'));
      selBtn.addEventListener('click', () => {
        if (sec.id === state.selectedSectionId) {
          setActiveTab('section');
          setMobilePane('inspector');
          document.getElementById('sec-heading').focus();
          return;
        }
        if (!canLeave()) return;
        draftChanged = false;
        state.selectedSectionId = sec.id;
        setActiveTab('section');
        setMobilePane('inspector');
        renderAll();
        document.getElementById('sec-heading').focus();
      });

      const actions = el('div', 'stack-actions');
      const upBtn = el('button', 'icon-mini-btn', '↑');
      upBtn.type = 'button';
      upBtn.title = 'Move section up';
      upBtn.disabled = index === 0;
      upBtn.addEventListener('click', () => reorderSection(index, index - 1));

      const downBtn = el('button', 'icon-mini-btn', '↓');
      downBtn.type = 'button';
      downBtn.title = 'Move section down';
      downBtn.disabled = index === sections.length - 1;
      downBtn.addEventListener('click', () => reorderSection(index, index + 1));

      const delBtn = el('button', 'icon-mini-btn', '×');
      delBtn.type = 'button';
      delBtn.title = 'Delete section';
      delBtn.addEventListener('click', () => deleteSection(sec.id));

      for (const button of [upBtn, downBtn, delBtn]) {
        button.setAttribute('aria-label', button.title + ' · ' + (sec.heading || sec.kind));
      }
      actions.append(upBtn, downBtn, delBtn);
      li.append(selBtn, actions);
      stack.appendChild(li);
    });
  }

  // Component library presets
  const presetList = document.getElementById('preset-list');
  clearNode(presetList);
  document.getElementById('preset-count').textContent = String(state.presets.length);
  for (const preset of state.presets) {
    const row = el('div', 'preset-row');
    const info = el('div', 'preset-info');
    info.appendChild(el('span', 'preset-name', preset.name));
    info.appendChild(el('span', 'preset-kind', preset.kind));
    const applyBtn = el('button', 'btn btn-ghost btn-xs', 'Insert');
    applyBtn.type = 'button';
    applyBtn.setAttribute('aria-label', 'Insert ' + preset.name);
    applyBtn.addEventListener('click', () => applyPreset(preset.id));
    row.append(info, applyBtn);
    presetList.appendChild(row);
  }
}

function renderArtboard() {
  const frame = document.getElementById('artboard-frame');
  const pv = document.getElementById('pv-site');
  frame.dataset.viewport = String(state.viewportPx);
  document.getElementById('stage-dim-label').textContent = `${state.viewportPx}px`;

  clearNode(pv);
  if (!state.siteDetail) {
    const empty = el('div', 'empty-state');
    empty.appendChild(el('p', 'empty-title', 'No site loaded'));
    const btn = el('button', 'btn btn-primary', 'Create Starter Site');
    btn.type = 'button';
    btn.addEventListener('click', () => openDialog('dialog-new-site'));
    empty.appendChild(btn);
    pv.appendChild(empty);
    return;
  }

  const tokens = state.siteDetail.tokens || THEME_PRESET_TOKENS['blueprint-slate'];
  // Apply design tokens via CSSOM custom properties (strict-CSP compliant)
  pv.style.setProperty('--pv-surface', tokens.surface || '#0C0E13');
  pv.style.setProperty('--pv-panel', tokens.panel || '#141821');
  pv.style.setProperty('--pv-inset', tokens.inset || '#080A0E');
  pv.style.setProperty('--pv-ink', tokens.ink || '#F3F5FA');
  pv.style.setProperty('--pv-muted', tokens.muted || '#9AA4B8');
  pv.style.setProperty('--pv-accent', tokens.accent || '#4F46E5');
  pv.style.setProperty('--pv-accent-ink', tokens.accent_ink || '#FFFFFF');
  pv.style.setProperty('--pv-border', tokens.border || '#242B3D');
  pv.style.setProperty('--pv-focus', tokens.focus_ring || '#818CF8');
  pv.style.setProperty('--pv-radius-sm', `${tokens.radius_sm ?? 6}px`);
  pv.style.setProperty('--pv-radius-md', `${tokens.radius_md ?? 10}px`);

  const page = getCurrentPage();
  document.getElementById('stage-route').textContent = page ? (page.canonical_path || `/${page.slug}.html`) : '/';
  document.getElementById('stage-title-preview').textContent = page ? page.title : state.siteDetail.site.title;

  // Simulated Site Header
  const header = el('div', 'pv-header');
  header.appendChild(el('span', 'pv-brand', state.siteDetail.site.title));
  const nav = el('div', 'pv-nav');
  for (const p of state.siteDetail.pages) {
    const chip = el('button', 'pv-nav-chip', p.slug === 'index' ? 'Home' : p.slug);
    chip.type = 'button';
    if (page && p.slug === page.slug) chip.setAttribute('aria-current', 'page');
    chip.addEventListener('click', () => {
      if (p.slug === state.activePageSlug) return;
      if (!canLeave()) return;
      draftChanged = false;
      state.activePageSlug = p.slug;
      state.selectedSectionId = p.sections[0] ? p.sections[0].id : '';
      renderAll();
      syncSession({ active_page_slug: p.slug });
    });
    nav.appendChild(chip);
  }
  header.appendChild(nav);
  pv.appendChild(header);

  const sections = (page?.sections || []).filter((s) => s.visible);
  sections.sort((a, b) => Number(a.kind === 'footer') - Number(b.kind === 'footer'));
  if (sections.length === 0) {
    const wrap = el('div', 'pv-section');
    const empty = el('div', 'empty-state');
    empty.appendChild(el('p', 'empty-title', 'Empty Canvas Page'));
    empty.appendChild(el('p', 'empty-copy', 'Add a semantic section or insert a preset from the left rail.'));
    const addBtn = el('button', 'btn btn-primary', 'Add First Section');
    addBtn.type = 'button';
    addBtn.addEventListener('click', () => openDialog('dialog-new-section'));
    empty.appendChild(addBtn);
    wrap.appendChild(empty);
    pv.appendChild(wrap);
  } else {
    let h1Used = false;
    for (const sec of sections) {
      const box = el('section', 'pv-section');
      box.dataset.selected = sec.id === state.selectedSectionId ? 'true' : 'false';
      box.dataset.hidden = sec.visible ? 'false' : 'true';
      box.addEventListener('click', () => {
        if (sec.id === state.selectedSectionId) {
          setActiveTab('section');
          setMobilePane('inspector');
          document.getElementById('sec-heading').focus();
          return;
        }
        if (!canLeave()) return;
        draftChanged = false;
        state.selectedSectionId = sec.id;
        setActiveTab('section');
        setMobilePane('inspector');
        renderAll();
        document.getElementById('sec-heading').focus();
      });

      const edit = el('button', 'pv-sec-tag', sec.kind);
      edit.type = 'button';
      edit.setAttribute('aria-label', 'Edit ' + (sec.heading || sec.kind));
      box.appendChild(edit);
      if (sec.eyebrow) box.appendChild(el('p', 'pv-eyebrow', sec.eyebrow));
      if (sec.heading?.trim()) {
        const useH1 = !h1Used && sec.kind !== 'footer';
        if (useH1) h1Used = true;
        box.appendChild(el(useH1 ? 'h1' : 'h2', useH1 ? 'pv-h1' : 'pv-h2', sec.heading));
      }
      if (sec.subheading) box.appendChild(el('p', 'pv-lead', sec.subheading));
      if (sec.body) box.appendChild(el('p', 'pv-body', sec.body));
      if (sec.cta_label) box.appendChild(el('span', 'pv-cta', sec.cta_label));

      if (Array.isArray(sec.items) && sec.items.length > 0) {
        const grid = el('div', 'pv-grid');
        for (const item of sec.items) {
          const card = el('article', 'pv-card');
          if (item.badge) card.appendChild(el('span', 'pv-card-badge', item.badge));
          if (item.title) card.appendChild(el('h3', 'pv-card-title', item.title));
          if (item.value) card.appendChild(el('p', 'pv-card-val', item.value));
          if (item.description) card.appendChild(el('p', 'pv-card-desc', item.description));
          grid.appendChild(card);
        }
        box.appendChild(grid);
      }
      pv.appendChild(box);
    }
  }

  pv.appendChild(el('div', 'pv-footer', `${state.siteDetail.site.title} · Zero-Dependency HTML5 Preview`));
}

function renderSectionInspector() {
  const page = getCurrentPage();
  const sec = getSelectedSection();
  const secIdEl = document.getElementById('selected-section-id');
  const form = document.getElementById('section-form');

  if (sec) {
    secIdEl.textContent = sec.id;
    form.hidden = false;
    document.getElementById('sec-kind').value = sec.kind;
    document.getElementById('sec-visible').checked = Boolean(sec.visible);
    document.getElementById('sec-eyebrow').value = sec.eyebrow || '';
    document.getElementById('sec-heading').value = sec.heading || '';
    document.getElementById('sec-subheading').value = sec.subheading || '';
    document.getElementById('sec-body').value = sec.body || '';
    document.getElementById('sec-cta-label').value = sec.cta_label || '';
    document.getElementById('sec-cta-href').value = sec.cta_href || '';
    state.draftItems = Array.isArray(sec.items) ? sec.items.map((it) => ({ ...it })) : [];
    renderItemsEditor();
  } else {
    secIdEl.textContent = 'None';
    form.hidden = true;
    state.draftItems = [];
  }

  // Page Meta Form
  if (page) {
    document.getElementById('page-slug-badge').textContent = page.slug;
    document.getElementById('page-title').value = page.title || '';
    document.getElementById('page-meta').value = page.meta_description || '';
    document.getElementById('page-canonical').value = page.canonical_path || '/';
    document.getElementById('page-og').value = page.og_image || '';
    document.getElementById('btn-delete-page').disabled = (state.siteDetail?.pages?.length || 0) <= 1;
    updateCharCounters();
  }
}

function updateCharCounters() {
  const tLen = Array.from(document.getElementById('page-title').value.trim()).length;
  const mLen = Array.from(document.getElementById('page-meta').value.trim()).length;
  const tc = document.getElementById('title-char-count');
  const mc = document.getElementById('meta-char-count');
  tc.textContent = `${tLen} / 60`;
  tc.dataset.state = tLen >= 30 && tLen <= 60 ? 'ok' : 'warn';
  mc.textContent = `${mLen} / 160`;
  mc.dataset.state = mLen >= 80 && mLen <= 160 ? 'ok' : 'warn';
}

function renderItemsEditor() {
  const wrap = document.getElementById('sec-items-editor');
  clearNode(wrap);
  document.getElementById('btn-add-item').disabled = state.draftItems.length >= 32;
  if (state.draftItems.length === 0) {
    wrap.appendChild(el('span', 'empty-copy', 'No structured cards/items on this section.'));
    return;
  }
  state.draftItems.forEach((item, idx) => {
    const card = el('div', 'item-editor-card');
    const top = el('div', 'item-editor-top');
    top.appendChild(el('span', 'mono muted-tag', `#${idx + 1}`));
    const rmBtn = el('button', 'btn btn-ghost btn-xs', 'Remove');
    rmBtn.type = 'button';
    rmBtn.addEventListener('click', () => {
      draftChanged = true;
      state.draftItems.splice(idx, 1);
      renderItemsEditor();
    });
    top.appendChild(rmBtn);

    card.appendChild(top);
    for (const [key, label, limit] of [
      ['title', 'Item title', 200], ['value', 'Metric or price', 120], ['badge', 'Badge', 64],
      ['description', 'Description', 1000], ['href', 'Card link', 240], ['meta', 'Changelog metadata', 120],
    ]) {
      const field = el('input', 'control-input');
      field.placeholder = label;
      field.maxLength = limit;
      field.setAttribute('aria-label', `${label} · item ${idx + 1}`);
      field.value = item[key] || '';
      field.addEventListener('input', () => {
        draftChanged = true;
        item[key] = field.value;
      });
      card.appendChild(field);
    }
    wrap.appendChild(card);
  });
}

function renderTokensInspector() {
  if (!state.siteDetail) return;
  const tokens = state.siteDetail.tokens || THEME_PRESET_TOKENS['blueprint-slate'];

  document.querySelectorAll('#theme-preset-grid .preset-chip').forEach((btn) => {
    btn.setAttribute('aria-pressed', btn.dataset.themePreset === state.siteDetail.site.theme_preset ? 'true' : 'false');
  });

  const grid = document.getElementById('token-color-grid');
  clearNode(grid);
  for (const spec of COLOR_TOKEN_SPECS) {
    const row = el('div', 'color-token-row');
    row.appendChild(el('span', 'field-label', spec.label));
    const pair = el('div', 'color-input-pair');

    const colorIn = el('input', 'color-swatch-input');
    colorIn.type = 'color';
    colorIn.setAttribute('aria-label', spec.label + ' color');
    colorIn.value = parseHex(tokens[spec.key]);
    colorIn.dataset.tokenKey = spec.key;

    const hexIn = el('input', 'control-input mono');
    hexIn.type = 'text';
    hexIn.maxLength = 7;
    hexIn.setAttribute('aria-label', spec.label + ' hex');
    hexIn.required = true;
    hexIn.pattern = '#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})';
    hexIn.title = 'Enter #RGB or #RRGGBB';
    hexIn.value = parseHex(tokens[spec.key]);
    hexIn.dataset.tokenHex = spec.key;

    colorIn.addEventListener('input', () => {
      hexIn.value = colorIn.value.toUpperCase();
      previewDraftContrast();
    });
    hexIn.addEventListener('input', () => {
      const normalized = parseHex(hexIn.value);
      if (normalized) colorIn.value = normalized;
      previewDraftContrast();
    });

    pair.append(colorIn, hexIn);
    row.appendChild(pair);
    grid.appendChild(row);
  }

  document.getElementById('tok-radius-sm').value = String(tokens.radius_sm ?? 6);
  document.getElementById('tok-radius-md').value = String(tokens.radius_md ?? 10);
  document.getElementById('tok-space-unit').value = String(tokens.space_unit ?? 8);
  document.getElementById('tok-font-scale').value = String(tokens.font_scale ?? 1.25);

  renderContrastLedger(state.siteDetail.contrast_report || computeLocalContrastReport(tokens));
}

function readDraftTokenValues() {
  const out = {};
  document.querySelectorAll('#token-color-grid [data-token-hex]').forEach((inp) => {
    out[inp.dataset.tokenHex] = parseHex(inp.value);
  });
  out.radius_sm = Number(document.getElementById('tok-radius-sm').value);
  out.radius_md = Number(document.getElementById('tok-radius-md').value);
  out.space_unit = Number(document.getElementById('tok-space-unit').value);
  out.font_scale = Number(document.getElementById('tok-font-scale').value);
  return out;
}

function previewDraftContrast() {
  const draft = readDraftTokenValues();
  renderContrastLedger(computeLocalContrastReport(draft));
}

function renderContrastLedger(report) {
  const badge = document.getElementById('wcag-overall-badge');
  badge.textContent = `WCAG ${report.overall_level}`;
  badge.dataset.grade = report.overall_level;

  const list = document.getElementById('contrast-list');
  clearNode(list);
  for (const p of report.pairs || []) {
    const row = el('div', 'contrast-row');
    row.appendChild(el('span', 'contrast-label', p.label));
    const meta = el('div', 'contrast-meta');
    meta.appendChild(el('span', 'contrast-ratio tabular', `${displayRatio(p.ratio)}:1`));
    const grade = el('span', 'wcag-badge', p.grade);
    grade.dataset.grade = p.grade;
    meta.appendChild(grade);
    row.appendChild(meta);
    list.appendChild(row);
  }
}

function renderAuditsInspector() {
  const seo = state.seoAudit;
  const a11y = state.a11yAudit;

  document.getElementById('audit-seo-score').textContent = seo ? `${seo.score}` : '--';
  document.getElementById('audit-seo-grade').textContent = seo
    ? `Grade ${seo.grade} · Sitemap ${seo.sitemap_ready ? 'Ready' : 'Blocked'}`
    : 'Connect to Canvas';

  document.getElementById('audit-a11y-score').textContent = a11y?.score ?? '—';
  document.getElementById('audit-a11y-level').textContent = a11y
    ? `Level ${a11y.wcag_level} · Focus ${a11y.focus_ring_ok ? 'OK' : 'Check'}`
    : 'Run audit';

  renderIssueList('seo-issue-list', 'seo-issue-count', seo ? seo.issues : [], seo ? 'All SEO checks passed cleanly.' : 'SEO checks require Canvas.', seo?.truncated);
  renderIssueList('a11y-issue-list', 'a11y-issue-count', a11y ? a11y.issues : [], state.mode === 'live' ? 'Automated checks passed.' : 'Contrast only. Connect to Canvas for a full audit.', a11y?.truncated);
}

function renderIssueList(containerId, countId, issues, okMessage, truncated) {
  const wrap = document.getElementById(containerId);
  clearNode(wrap);
  document.getElementById(countId).textContent = String(issues.length);
  if (truncated) wrap.appendChild(el('p', 'issue-hint', 'Showing partial results. Run a page audit for details.'));
  if (issues.length === 0 && !truncated) {
    const ok = el('div', 'empty-state');
    ok.appendChild(el('p', 'empty-title', okMessage));
    wrap.appendChild(ok);
    return;
  }
  for (const iss of issues) {
    const card = el('div', 'issue-card');
    card.dataset.sev = iss.severity || 'info';
    const head = el('div', 'issue-head');
    head.appendChild(el('span', 'mono', iss.wcag_criterion || iss.code || iss.severity));
    head.appendChild(el('span', 'muted-tag mono', iss.page_slug || '*'));
    card.appendChild(head);
    card.appendChild(el('p', 'issue-msg', iss.message));
    if (iss.suggestion) card.appendChild(el('p', 'issue-hint', iss.suggestion));
    wrap.appendChild(card);
  }
}

function renderAssetsInspector() {
  const assets = state.siteDetail ? state.siteDetail.assets : [];
  document.getElementById('asset-count').textContent = String(assets.length);
  const wrap = document.getElementById('asset-list');
  clearNode(wrap);

  if (assets.length === 0) {
    const empty = el('div', 'empty-state');
    empty.appendChild(el('p', 'empty-title', 'No assets registered yet'));
    empty.appendChild(el('p', 'empty-copy', 'Register local images with explicit dimensions and alt text.'));
    wrap.appendChild(empty);
    return;
  }
  for (const a of assets) {
    const card = el('div', 'asset-card');
    const head = el('div', 'issue-head');
    head.appendChild(el('span', 'mono', a.path));
    const rm = el('button', 'btn btn-ghost btn-xs', 'Remove');
    rm.type = 'button';
    rm.addEventListener('click', () => removeAsset(a.id));
    head.appendChild(rm);
    card.appendChild(head);

    const meta = el('p', 'issue-hint tabular', `${a.role} · ${a.width}×${a.height}px`);
    const alt = el('p', 'issue-msg', a.alt ? `alt: "${a.alt}"` : 'Missing alt text (recommended for WCAG 1.1.1)');
    card.append(meta, alt);
    wrap.appendChild(card);
  }
}

function renderShipInspector() {
  const pfBadge = document.getElementById('preflight-badge');
  const offline = state.mode !== 'live';
  for (const id of ['btn-export-preview', 'btn-export-disk', 'btn-run-diff', 'snap-name', 'snap-note']) {
    document.getElementById(id).disabled = offline;
  }
  document.querySelector('#snapshot-form button').disabled = offline;
  pfBadge.textContent = 'Requires Canvas';
  if (state.preflight) {
    pfBadge.textContent = state.preflight.status === 'ready' ? 'Preflight Ready' : 'Check Guardrails';
    pfBadge.dataset.grade = state.preflight.status;
  }

  const snaps = state.siteDetail ? state.siteDetail.snapshots : [];
  const fromSel = document.getElementById('diff-from');
  const toSel = document.getElementById('diff-to');
  clearNode(fromSel);
  clearNode(toSel);

  for (const sn of snaps) {
    const o1 = document.createElement('option');
    o1.value = sn.name;
    o1.textContent = `${sn.name} (r${sn.site_revision})`;
    fromSel.appendChild(o1);
  }
  const curOpt = document.createElement('option');
  curOpt.value = '__current__';
  curOpt.textContent = 'Live Working Site';
  toSel.appendChild(curOpt);
  for (const sn of snaps) {
    const o2 = document.createElement('option');
    o2.value = sn.name;
    o2.textContent = `${sn.name} (r${sn.site_revision})`;
    toSel.appendChild(o2);
  }

  // Activity Feed
  const actList = document.getElementById('activity-list');
  clearNode(actList);
  const acts = state.session ? state.session.activity || [] : [];
  if (acts.length === 0) {
    actList.appendChild(el('li', 'empty-copy', 'No recent co-drive activity recorded.'));
  } else {
    for (const entry of acts.slice(0, 15)) {
      const li = el('li', 'activity-item');
      const meta = el('div', 'activity-meta');
      meta.appendChild(el('span', '', `${entry.actor} · ${entry.tool}`));
      meta.appendChild(el('span', 'tabular', String(entry.ts || '').slice(11, 19)));
      li.append(meta, el('span', 'activity-summary', entry.summary));
      actList.appendChild(li);
    }
  }
}

// Mutations & Actions
let sessionQueue = Promise.resolve();
function syncSession(patch, action = 'update') {
  sessionQueue = sessionQueue.then(async () => {
    if (!state.session) return false;
    try {
      const res = await callTool('session_state', {
        action, actor: 'studio-ui', expected_revision: state.session.revision, ...patch,
      });
      state.session = res;
      return true;
    } catch {
      return false;
    }
  });
  return sessionQueue;
}

async function reorderSection(fromIdx, toIdx) {
  if (!canLeave()) return;
  const page = getCurrentPage();
  if (!page) return;
  const ids = page.sections.map((s) => s.id);
  const [moved] = ids.splice(fromIdx, 1);
  ids.splice(toIdx, 0, moved);
  await callTool('section_manage', {
    action: 'reorder',
    site_id: state.activeSiteId,
    page_slug: page.slug,
    order: ids,
    expected_revision: state.siteDetail.revision,
    actor: 'studio-ui',
  });
  await refreshAll();
}

async function deleteSection(sectionId) {
  if (!canLeave()) return;
  const page = getCurrentPage();
  if (!page) return;
  await callTool('section_manage', {
    action: 'delete',
    site_id: state.activeSiteId,
    page_slug: page.slug,
    section_id: sectionId,
    expected_revision: state.siteDetail.revision,
    actor: 'studio-ui',
  });
  await refreshAll({ preserveSelection: false });
}

async function applyPreset(presetId) {
  if (!canLeave()) return;
  const page = getCurrentPage();
  if (!page) return;
  const res = await callTool('component_library', {
    action: 'apply',
    site_id: state.activeSiteId,
    page_slug: page.slug,
    preset_id: presetId,
    expected_revision: state.siteDetail.revision,
    actor: 'studio-ui',
  });
  if (res.applied_section) {
    state.selectedSectionId = res.applied_section.id;
  }
  await refreshAll();
}

async function removeAsset(assetId) {
  await callTool('asset_register', {
    action: 'remove',
    site_id: state.activeSiteId,
    asset_id: assetId,
    expected_revision: state.siteDetail.revision,
    actor: 'studio-ui',
  });
  await refreshAll();
}

function setActiveTab(tabName) {
  state.activeTab = tabName;
  document.querySelectorAll('.inspector-tabs .tab-btn').forEach((btn) => {
    const active = btn.dataset.tab === tabName;
    btn.setAttribute('aria-selected', String(active));
    btn.tabIndex = active ? 0 : -1;
  });
  document.querySelector('.inspector-body').scrollTop = 0;
  document.querySelectorAll('.inspector-panel').forEach((panel) => {
    panel.hidden = panel.id !== `panel-${tabName}`;
  });
}

function setMobilePane(paneName) {
  document.body.dataset.pane = paneName;
  document.querySelectorAll('.mobile-pane-btn').forEach((btn) => {
    btn.setAttribute('aria-pressed', btn.dataset.paneTarget === paneName ? 'true' : 'false');
  });
}

function openDialog(id) {
  const dlg = document.getElementById(id);
  dlg?.querySelector('[role="alert"]')?.remove();
  if (dlg && typeof dlg.showModal === 'function') dlg.showModal();
}

function closeDialog(id) {
  const dlg = document.getElementById(id);
  if (dlg && typeof dlg.close === 'function') dlg.close();
}

function renderExportOutput(res) {
  const box = document.getElementById('export-result');
  clearNode(box);
  const summary = res.exported
    ? `Exported ${res.file_count} files (${res.total_bytes} bytes) to ${res.output_dir}`
    : `Compiled preview: ${res.file_count} files (${res.total_bytes} bytes) — zero CDN links, XSS-escaped.`;
  box.appendChild(el('p', 'issue-msg', summary));

  if (res.truncated) box.appendChild(el('p', 'issue-hint', 'Preview shortened for the response limit.'));
  if (Array.isArray(res.files)) {
    for (const f of res.files) {
      box.appendChild(el('div', 'issue-hint mono tabular', `• ${f.path} (${f.bytes} B)`));
    }
  }
  if (Array.isArray(res.previews) && res.previews.length > 0) {
    const first = res.previews[0];
    box.appendChild(el('pre', 'code-preview', `/* ${first.path} */\n${first.content.slice(0, 1400)}`));
  }
}

// Event Listeners
function wireEvents() {
  window.addEventListener('pointerdown', () => { pointerActive = true; });
  window.addEventListener('pointerup', () => {
    pointerActive = false;
    queueMicrotask(flushPendingSync);
  });
  window.addEventListener('pointercancel', () => {
    pointerActive = false;
    queueMicrotask(flushPendingSync);
  });
  document.addEventListener('focusout', () => {
    queueMicrotask(flushPendingSync);
  });
  window.addEventListener('blur', () => {
    pointerActive = false;
    queueMicrotask(flushPendingSync);
  });
  document.querySelectorAll('dialog').forEach((dlg) => {
    dlg.addEventListener('close', () => queueMicrotask(flushPendingSync));
  });

  for (const form of document.querySelectorAll('#section-form, #page-meta-form, #tokens-form')) {
    form.addEventListener('input', () => { draftChanged = true; });
    form.addEventListener('change', () => { draftChanged = true; });
  }
  document.getElementById('site-select').addEventListener('change', async (e) => {
    if (!canLeave()) {
      e.target.value = state.activeSiteId;
      return;
    }
    const siteId = e.target.value;
    if (!await syncSession({ active_site_id: siteId })) {
      e.target.value = state.activeSiteId;
      return;
    }
    draftChanged = false;
    state.activeSiteId = siteId;
    await refreshAll({ preserveSelection: false });
  });

  document.querySelectorAll('.viewport-ruler .seg-btn').forEach((btn) => {
    btn.addEventListener('click', () => {
      state.viewportPx = Number(btn.dataset.viewport);
      renderTopbar();
      renderArtboard();
      syncSession({ viewport_px: state.viewportPx });
    });
  });

  document.querySelectorAll('.inspector-tabs .tab-btn').forEach((btn) => {
    btn.addEventListener('click', () => setActiveTab(btn.dataset.tab));
    btn.addEventListener('keydown', (event) => {
      const tabs = [...btn.parentElement.querySelectorAll('[role="tab"]')];
      const index = tabs.indexOf(btn);
      const next = { ArrowRight: index + 1, ArrowLeft: index - 1, Home: 0, End: tabs.length - 1 }[event.key];
      if (next === undefined) return;
      event.preventDefault();
      const target = tabs[(next + tabs.length) % tabs.length];
      setActiveTab(target.dataset.tab);
      target.focus();
    });
  });

  document.querySelectorAll('.mobile-pane-btn').forEach((btn) => {
    btn.addEventListener('click', () => setMobilePane(btn.dataset.paneTarget));
  });

  document.getElementById('meter-seo').addEventListener('click', () => {
    setActiveTab('audits');
    setMobilePane('inspector');
  });
  document.getElementById('meter-wcag').addEventListener('click', () => {
    setActiveTab('audits');
    setMobilePane('inspector');
  });
  document.getElementById('btn-quick-export').addEventListener('click', () => {
    setActiveTab('ship');
    setMobilePane('inspector');
  });
  document.getElementById('btn-refresh').addEventListener('click', () => refreshAll());
  document.getElementById('btn-alert-dismiss').addEventListener('click', hideAlert);
  document.getElementById('btn-alert-reload').addEventListener('click', async () => {
    draftChanged = false;
    pendingSync = false;
    hideAlert();
    await refreshAll();
  });

  document.getElementById('btn-new-site').addEventListener('click', () => openDialog('dialog-new-site'));
  document.getElementById('btn-new-page').addEventListener('click', () => openDialog('dialog-new-page'));
  document.getElementById('btn-add-section').addEventListener('click', () => openDialog('dialog-new-section'));
  document.querySelectorAll('[data-close-dialog]').forEach((btn) => {
    btn.addEventListener('click', () => closeDialog(btn.dataset.closeDialog));
  });

  document.getElementById('page-title').addEventListener('input', updateCharCounters);
  document.getElementById('page-meta').addEventListener('input', updateCharCounters);

  // Create New Site
  document.getElementById('form-new-site').addEventListener('submit', async (e) => {
    e.preventDefault();
    const res = await callTool('site_create', {
      title: document.getElementById('new-site-title').value.trim(),
      base_url: document.getElementById('new-site-url').value.trim(),
      description: document.getElementById('new-site-desc').value.trim(),
      theme_preset: document.getElementById('new-site-preset').value,
      actor: 'studio-ui',
    });
    closeDialog('dialog-new-site');
    e.target.reset();
    if (res.site) state.activeSiteId = res.site.id;
    await refreshAll({ preserveSelection: false });
  });

  // Create New Page
  document.getElementById('form-new-page').addEventListener('submit', async (e) => {
    e.preventDefault();
    const slug = document.getElementById('new-page-slug').value.trim();
    await callTool('page_save', {
      action: 'upsert',
      site_id: state.activeSiteId,
      slug,
      create_only: true,
      title: document.getElementById('new-page-title').value.trim(),
      meta_description: document.getElementById('new-page-meta').value.trim(),
      expected_revision: state.siteDetail.revision,
      actor: 'studio-ui',
    });
    closeDialog('dialog-new-page');
    e.target.reset();
    state.activePageSlug = slug;
    await refreshAll({ preserveSelection: false });
  });

  // Add New Section
  document.getElementById('form-new-section').addEventListener('submit', async (e) => {
    e.preventDefault();
    const page = getCurrentPage();
    if (!page) return;
    const res = await callTool('section_manage', {
      action: 'add',
      site_id: state.activeSiteId,
      page_slug: page.slug,
      kind: document.getElementById('new-sec-kind').value,
      heading: document.getElementById('new-sec-heading').value.trim(),
      subheading: document.getElementById('new-sec-sub').value.trim(),
      expected_revision: state.siteDetail.revision,
      actor: 'studio-ui',
    });
    closeDialog('dialog-new-section');
    e.target.reset();
    if (res.section) state.selectedSectionId = res.section.id;
    await refreshAll();
  });

  // Add structured item to section draft
  document.getElementById('btn-add-item').addEventListener('click', () => {
    draftChanged = true;
    state.draftItems.push({ title: 'New Item', description: 'Concise detail copy.', badge: '' });
    renderItemsEditor();
  });

  // Save Section
  document.getElementById('section-form').addEventListener('submit', async (e) => {
    e.preventDefault();
    const page = getCurrentPage();
    const sec = getSelectedSection();
    if (!page || !sec) return;
    hideAlert();
    await callTool('section_manage', {
      action: 'update',
      site_id: state.activeSiteId,
      page_slug: page.slug,
      section_id: sec.id,
      kind: document.getElementById('sec-kind').value,
      visible: document.getElementById('sec-visible').checked,
      eyebrow: document.getElementById('sec-eyebrow').value,
      heading: document.getElementById('sec-heading').value,
      subheading: document.getElementById('sec-subheading').value,
      body: document.getElementById('sec-body').value,
      cta_label: document.getElementById('sec-cta-label').value,
      cta_href: document.getElementById('sec-cta-href').value,
      items: state.draftItems,
      expected_revision: state.siteDetail.revision,
      actor: 'studio-ui',
    });
    await refreshAll();
  });

  // Save current section as reusable Component Library preset
  document.getElementById('btn-save-preset').addEventListener('click', async () => {
    const heading = document.getElementById('sec-heading').value.trim() || 'Custom Preset';
    await callTool('component_library', {
      action: 'save',
      name: `${heading.slice(0, 42)} Preset`,
      kind: document.getElementById('sec-kind').value,
      category: 'Custom',
      description: 'Saved from Rocko Web Studio inspector.',
      template: {
        eyebrow: document.getElementById('sec-eyebrow').value,
        heading,
        subheading: document.getElementById('sec-subheading').value,
        body: document.getElementById('sec-body').value,
        cta_label: document.getElementById('sec-cta-label').value,
        cta_href: document.getElementById('sec-cta-href').value,
        items: state.draftItems,
      },
      actor: 'studio-ui',
    });
    await refreshAll();
  });

  // Update Page Meta
  document.getElementById('page-meta-form').addEventListener('submit', async (e) => {
    e.preventDefault();
    const page = getCurrentPage();
    if (!page) return;
    hideAlert();
    await callTool('page_save', {
      action: 'upsert',
      site_id: state.activeSiteId,
      slug: page.slug,
      title: document.getElementById('page-title').value.trim(),
      meta_description: document.getElementById('page-meta').value.trim(),
      canonical_path: document.getElementById('page-canonical').value.trim(),
      og_image: document.getElementById('page-og').value.trim(),
      expected_revision: state.siteDetail.revision,
      actor: 'studio-ui',
    });
    await refreshAll();
  });

  // Delete Page
  document.getElementById('btn-delete-page').addEventListener('click', async () => {
    if (!canLeave()) return;
    const page = getCurrentPage();
    if (!page) return;
    await callTool('page_save', {
      action: 'delete',
      site_id: state.activeSiteId,
      slug: page.slug,
      expected_revision: state.siteDetail.revision,
      actor: 'studio-ui',
    });
    await refreshAll({ preserveSelection: false });
  });

  // Theme Presets
  document.querySelectorAll('#theme-preset-grid .preset-chip').forEach((btn) => {
    btn.addEventListener('click', async () => {
      await callTool('tokens_save', {
        site_id: state.activeSiteId,
        theme_preset: btn.dataset.themePreset,
        expected_revision: state.siteDetail.revision,
        actor: 'studio-ui',
      });
      await refreshAll();
    });
  });

  // Save Design Tokens
  document.getElementById('tokens-form').addEventListener('submit', async (e) => {
    e.preventDefault();
    hideAlert();
    await callTool('tokens_save', {
      site_id: state.activeSiteId,
      tokens: readDraftTokenValues(),
      expected_revision: state.siteDetail.revision,
      actor: 'studio-ui',
    });
    await refreshAll();
  });

  // Re-Run Audits
  document.getElementById('btn-run-audits').addEventListener('click', async () => {
    const [seo, a11y] = await Promise.all([
      callTool('seo_audit', { site_id: state.activeSiteId }),
      callTool('accessibility_audit', { site_id: state.activeSiteId }),
    ]);
    state.seoAudit = seo;
    state.a11yAudit = a11y;
    renderTopbar();
    renderAuditsInspector();
  });

  // Register Asset
  document.getElementById('asset-form').addEventListener('submit', async (e) => {
    e.preventDefault();
    hideAlert();
    const res = await callTool('asset_register', {
      action: 'upsert',
      site_id: state.activeSiteId,
      path: document.getElementById('asset-path').value.trim(),
      alt: document.getElementById('asset-alt').value.trim(),
      width: Number(document.getElementById('asset-width').value) || 0,
      height: Number(document.getElementById('asset-height').value) || 0,
      role: document.getElementById('asset-role').value,
      expected_revision: state.siteDetail.revision,
      actor: 'studio-ui',
    });
    const recBox = document.getElementById('asset-recs');
    if (Array.isArray(res.recommendations) && res.recommendations.length > 0) {
      recBox.textContent = res.recommendations.join(' ');
      recBox.hidden = false;
    } else {
      recBox.hidden = true;
    }
    e.target.reset();
    await refreshAll();
  });

  // Compile Preview / Export Bundle
  document.getElementById('btn-export-preview').addEventListener('click', async () => {
    hideAlert();
    const res = await callTool('export_static_site', {
      site_id: state.activeSiteId,
      dry_run: true,
      include_preview: true,
      actor: 'studio-ui',
    });
    renderExportOutput(res);
  });

  document.getElementById('export-form').addEventListener('submit', async (e) => {
    e.preventDefault();
    hideAlert();
    const res = await callTool('export_static_site', {
      site_id: state.activeSiteId,
      output_dir: document.getElementById('export-dir').value.trim(),
      dry_run: false,
      include_preview: true,
      actor: 'studio-ui',
    });
    renderExportOutput(res);
  });

  // Save Snapshot
  document.getElementById('snapshot-form').addEventListener('submit', async (e) => {
    e.preventDefault();
    hideAlert();
    await callTool('diff_snapshot', {
      action: 'save',
      site_id: state.activeSiteId,
      name: document.getElementById('snap-name').value.trim(),
      note: document.getElementById('snap-note').value.trim(),
      actor: 'studio-ui',
    });
    e.target.reset();
    await refreshAll();
  });

  // Run Snapshot Diff
  document.getElementById('btn-run-diff').addEventListener('click', async () => {
    const fromSnap = document.getElementById('diff-from').value;
    const toSnap = document.getElementById('diff-to').value;
    if (!fromSnap) return;
    const res = await callTool('diff_snapshot', {
      action: 'diff',
      site_id: state.activeSiteId,
      from_snapshot: fromSnap,
      to_snapshot: toSnap,
    });
    const out = document.getElementById('diff-output');
    clearNode(out);
    if (res.diff) {
      out.appendChild(el('p', 'issue-msg', res.diff.summary));
      if (res.truncated) out.appendChild(el('p', 'issue-hint', 'Partial details. Summary counts cover the full diff.'));
      for (const key of ['pages_added', 'pages_removed', 'pages_changed', 'sections_added', 'sections_removed',
        'sections_reordered', 'assets_added', 'assets_removed', 'assets_changed']) {
        for (const item of res.diff[key] || []) {
          const detail = typeof item === 'string' ? item : (item.slug
            ? `${item.slug} · ${item.fields.join(', ')}` : `${item.page_slug}/${item.section_id}`);
          out.appendChild(el('div', 'issue-hint mono', `${key.replace('_', ' ')} · ${detail}`));
        }
      }
      if (Array.isArray(res.diff.tokens_changed) && res.diff.tokens_changed.length > 0) {
        for (const t of res.diff.tokens_changed) {
          out.appendChild(el('div', 'issue-hint mono', `token ${t.token}: ${t.before} → ${t.after}`));
        }
      }
      if (Array.isArray(res.diff.sections_changed) && res.diff.sections_changed.length > 0) {
        for (const s of res.diff.sections_changed) {
          out.appendChild(el('div', 'issue-hint mono', `section ${s.page_slug}/${s.section_id}: ${(s.fields || []).join(', ')}`));
        }
      }
    }
  });

  // Clear Activity
  document.getElementById('btn-clear-activity').addEventListener('click', async () => {
    if (!await syncSession({}, 'clear_activity')) return;
    await refreshAll();
  });

  // Keyboard shortcuts (1/2/3 viewport toggle, Escape to dismiss banner, Ctrl+K quick add section)
  window.addEventListener('keydown', (e) => {
    const tag = document.activeElement?.tagName;
    const typing = tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT';
    if (document.querySelector('dialog[open]')) return;
    if (e.key === 'Escape') {
      hideAlert();
      return;
    }
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') {
      e.preventDefault();
      openDialog('dialog-new-section');
      return;
    }
    if (!typing && !e.altKey && !e.ctrlKey && !e.metaKey) {
      if (e.key === '1') { state.viewportPx = 375; renderTopbar(); renderArtboard(); syncSession({ viewport_px: 375 }); }
      if (e.key === '2') { state.viewportPx = 768; renderTopbar(); renderArtboard(); syncSession({ viewport_px: 768 }); }
      if (e.key === '3') { state.viewportPx = 1440; renderTopbar(); renderArtboard(); syncSession({ viewport_px: 1440 }); }
    }
  });
}

// Boot & Bridge Connection
function bootstrap() {
  wireEvents();

  let initialized = false;
  bridge = connect(APP_ID, {
    onInit: () => {
      initialized = true;
      hideAlert();
      setConnectionMode('live');
      refreshAll({ preserveSelection: false }).catch(() => {});
    },
    onState: (msg) => {
      requestLiveSync(msg);
    },
  });

  // Graceful standalone preview fallback when opened outside Agent Rocko Canvas
  setTimeout(() => {
    if (!initialized && !bridge.isReady() && window.parent === window) {
      setConnectionMode('standalone');
      refreshAll({ preserveSelection: false }).catch(() => {});
    } else if (!initialized && !bridge.isReady()) {
      showAlert('Waiting for Canvas. Editing starts once connected.');
    }
  }, 850);
}

bootstrap();
