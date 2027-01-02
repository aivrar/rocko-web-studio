import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import test from 'node:test';
import { fileURLToPath } from 'node:url';

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const APP_ROOT = path.resolve(__dirname, '..');

test('rocko-app.json manifest meets size cap, version 0.1.2, zero requirements, and schema contract', () => {
  const manifestPath = path.join(APP_ROOT, 'rocko-app.json');
  const raw = fs.readFileSync(manifestPath);
  assert.ok(raw.byteLength <= 65536, `rocko-app.json exceeds 64 KiB (${raw.byteLength} bytes)`);

  const manifest = JSON.parse(raw.toString('utf8'));
  assert.equal(manifest.schema_version, 1);
  assert.equal(manifest.app_id, 'rocko-web-studio');
  assert.equal(manifest.version, '0.1.2');
  assert.deepEqual(manifest.python.requirements, []);
  assert.equal(manifest.python.entrypoint, 'src/main.py');
  assert.equal(manifest.ui.entrypoint, 'ui/index.html');
  assert.equal(manifest.tools.length, 14);
});

test('ui/index.html enforces strict CSP with zero inline scripts, styles, handlers, or CDN URLs', () => {
  const html = fs.readFileSync(path.join(APP_ROOT, 'ui', 'index.html'), 'utf8');

  assert.match(
    html,
    /<meta\s+http-equiv="Content-Security-Policy"\s+content="[^"]*default-src 'none';\s*script-src 'self';\s*style-src 'self'[^"]*form-action 'none';\s*object-src 'none'[^"]*"/i
  );

  // Zero inline <script> blocks (every script tag must specify src= and have empty body)
  const scriptMatches = [...html.matchAll(/<script\b([^>]*)>([\s\S]*?)<\/script>/gi)];
  assert.ok(scriptMatches.length >= 1, 'Expected module script tag');
  for (const [, attrs, body] of scriptMatches) {
    assert.match(attrs, /\bsrc\s*=\s*"[^"]+"/i, 'Script tag must load external local src');
    assert.equal(body.trim(), '', 'Inline script body is forbidden');
  }

  // Zero inline <style> blocks, style= attributes, or on*= event handlers
  assert.doesNotMatch(html, /<style\b/i, 'Inline <style> block is forbidden');
  assert.doesNotMatch(html, /\bstyle\s*=/i, 'Inline style= attribute is forbidden');
  assert.doesNotMatch(html, /\bon[a-z]+\s*=/i, 'Inline on*= event handler is forbidden');

  // Zero remote CDN / external asset URLs in href/src
  for (const m of html.matchAll(/\b(?:src|href)\s*=\s*"([^"]+)"/gi)) {
    assert.doesNotMatch(m[1], /^https?:\/\//i, `Remote URL forbidden in UI: ${m[1]}`);
  }
  for (const cdn of ['unpkg.com', 'cdnjs.', 'cdn.jsdelivr.net', 'fonts.googleapis.com', 'fonts.gstatic.com']) {
    assert.ok(!html.includes(cdn), `CDN reference forbidden: ${cdn}`);
  }
});

test('all ui/*.js files pass node --check and forbid unsafe DOM HTML injection', () => {
  const uiDir = path.join(APP_ROOT, 'ui');
  const jsFiles = fs.readdirSync(uiDir).filter((f) => f.endsWith('.js')).sort();
  assert.deepEqual(jsFiles, ['app.js', 'bridge.js']);

  for (const file of jsFiles) {
    const fullPath = path.join(uiDir, file);
    execFileSync(process.execPath, ['--check', fullPath], { stdio: 'pipe' });
    const src = fs.readFileSync(fullPath, 'utf8');
    assert.doesNotMatch(src, /\binnerHTML\b/, `${file} must not use innerHTML`);
    assert.doesNotMatch(src, /\bouterHTML\b/, `${file} must not use outerHTML`);
    assert.doesNotMatch(src, /\binsertAdjacentHTML\b/, `${file} must not use insertAdjacentHTML`);
    assert.doesNotMatch(src, /\bdocument\.write\b/, `${file} must not use document.write`);
  }
});

test('ui/app.js implements coalesced read-only onState live sync with focus & draft protection', () => {
  const appJs = fs.readFileSync(path.join(APP_ROOT, 'ui', 'app.js'), 'utf8');
  const bridgeJs = fs.readFileSync(path.join(APP_ROOT, 'ui', 'bridge.js'), 'utf8');

  // Bridge dispatches host.state.changed -> handlers.onState
  assert.match(bridgeJs, /msg\.type\s*===\s*'host\.state\.changed'/);
  assert.match(bridgeJs, /handlers\.onState\(msg\)/);

  // App wires onState -> requestLiveSync with coalesced pendingSync queue
  assert.match(appJs, /let\s+pendingSync\s*=\s*false;/);
  assert.match(appJs, /let\s+syncInFlight\s*=\s*false;/);
  assert.match(appJs, /function\s+requestLiveSync\s*\(/);
  assert.match(appJs, /function\s+flushPendingSync\s*\(/);
  assert.match(appJs, /onState:\s*\(msg\)\s*=>\s*\{\s*requestLiveSync\(msg\);/s);

  // Flushed on finally, pointerup, pointercancel, focusout, blur
  assert.match(appJs, /\bfinally\s*\{[\s\S]*?if\s*\(pendingSync\)\s*\{\s*queueMicrotask\(flushPendingSync\);/s);
  assert.match(appJs, /addEventListener\('pointerup'/);
  assert.match(appJs, /addEventListener\('pointercancel'/);
  assert.match(appJs, /addEventListener\('focusout'/);
  assert.match(appJs, /addEventListener\('blur'/);

  // Focus and unsaved-draft guards prevent wiping active edits
  assert.match(appJs, /function\s+isEditableControlFocused\s*\(/);
  assert.match(appJs, /function\s+shouldDeferBackgroundSync\s*\(/);
  assert.match(appJs, /function\s+canLeave\s*\(/);

  // refreshAll invokes ONLY read-only tools (zero infinite refresh loops)
  const refreshBlock = appJs.split('async function refreshAll', 2)[1].split('// Rendering Pipeline', 1)[0];
  const calledTools = [...refreshBlock.matchAll(/callTool\(\s*'([^']+)'/g)].map((m) => m[1]);
  const allowedReadOnly = new Set([
    'site_list',
    'session_state',
    'component_library',
    'preflight',
    'site_get',
    'seo_audit',
    'accessibility_audit',
  ]);
  assert.ok(calledTools.length >= 6, 'Expected refreshAll to call read-only sync tools');
  for (const tool of calledTools) {
    assert.ok(allowedReadOnly.has(tool), `Non-read-only tool '${tool}' called inside refreshAll`);
  }
  assert.doesNotMatch(refreshBlock, /session_state',\s*\{\s*action:\s*'(?:update|clear_activity)'/);
});
