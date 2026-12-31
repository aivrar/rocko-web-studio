/**
 * rocko-app-bridge v1 client for Rocko Web Studio.
 * Safe for sandboxed Canvas iframes with opaque origin ("null") and strict CSP.
 */

export const APP_ID = 'rocko-web-studio';
export const BRIDGE_PROTOCOL = 'rocko-app-bridge';
export const BRIDGE_VERSION = 1;
export const MAX_BRIDGE_BYTES = 256 * 1024; // 256 KiB UTF-8
export const REQUEST_ID_PATTERN = /^[A-Za-z0-9._-]{1,64}$/;
export const REVISION_CONFLICT_CODE = 'apps.revision_conflict';
export const FILE_CONFLICT_CODE = 'file.conflict';

const DEFAULT_INVOKE_TIMEOUT_MS = 60000;
const textEncoder = typeof TextEncoder !== 'undefined' ? new TextEncoder() : null;

export class BridgeError extends Error {
  constructor(message, code = 'bridge.error', details = null) {
    super(message || code || 'Bridge error');
    this.name = 'BridgeError';
    this.code = String(code || 'bridge.error');
    this.details = details;
    this.currentRevision =
      details && typeof details === 'object' && details.current_revision !== undefined
        ? details.current_revision
        : null;
    this.currentSha256 =
      details && typeof details === 'object' && typeof details.current_sha256 === 'string'
        ? details.current_sha256
        : null;
    this.diffPreview =
      details && typeof details === 'object' && typeof details.diff_preview === 'string'
        ? details.diff_preview
        : (details && typeof details === 'object' && typeof details.diff === 'string'
          ? details.diff
          : null);
    this.isRevisionConflict =
      this.code === REVISION_CONFLICT_CODE ||
      /revision[._-]?conflict/i.test(this.code);
    this.isFileConflict =
      this.code === FILE_CONFLICT_CODE ||
      /file[._-]?conflict|sha256[._-]?conflict|hash[._-]?conflict/i.test(this.code) ||
      (this.currentSha256 !== null && /conflict|409/i.test(this.code));
  }
}

export function isValidRequestId(id) {
  return typeof id === 'string' && REQUEST_ID_PATTERN.test(id);
}

export function utf8ByteLength(text) {
  const str = String(text ?? '');
  if (textEncoder) {
    return textEncoder.encode(str).length;
  }
  let bytes = 0;
  for (let i = 0; i < str.length; i += 1) {
    const code = str.charCodeAt(i);
    if (code <= 0x7f) {
      bytes += 1;
    } else if (code <= 0x7ff) {
      bytes += 2;
    } else if (code >= 0xd800 && code <= 0xdbff) {
      bytes += 4;
      i += 1;
    } else {
      bytes += 3;
    }
  }
  return bytes;
}

function isPlainObject(value) {
  return value !== null && typeof value === 'object' && !Array.isArray(value);
}

function buildErrorDetails(errObj, container) {
  const base = errObj.details ?? container.details ?? null;
  const merged = isPlainObject(base) ? { ...base } : (base !== null ? { raw_details: base } : {});
  let hasExtra = isPlainObject(base) || base !== null;

  const rev =
    errObj.current_revision !== undefined
      ? errObj.current_revision
      : container.current_revision;
  if (rev !== undefined) {
    merged.current_revision = rev;
    hasExtra = true;
  }

  const sha =
    typeof errObj.current_sha256 === 'string'
      ? errObj.current_sha256
      : (typeof container.current_sha256 === 'string' ? container.current_sha256 : undefined);
  if (sha !== undefined) {
    merged.current_sha256 = sha;
    hasExtra = true;
  }

  const diff =
    typeof errObj.diff_preview === 'string'
      ? errObj.diff_preview
      : (typeof container.diff_preview === 'string'
        ? container.diff_preview
        : (typeof errObj.diff === 'string' ? errObj.diff : container.diff));
  if (typeof diff === 'string') {
    merged.diff_preview = diff;
    hasExtra = true;
  }

  return hasExtra ? merged : null;
}

/**
 * Unwraps either a raw tool response object or a `{ ok, result }` envelope.
 * Throws BridgeError when `ok === false`.
 */
export function unwrapResponse(raw) {
  if (!isPlainObject(raw)) {
    return raw;
  }
  if (raw.ok === false) {
    const errObj = isPlainObject(raw.error) ? raw.error : {};
    const code = errObj.code || raw.code || 'tool.error';
    const message =
      errObj.message ||
      (typeof raw.error === 'string' ? raw.error : null) ||
      raw.message ||
      code;
    throw new BridgeError(message, code, buildErrorDetails(errObj, raw));
  }
  if (isPlainObject(raw.result)) {
    const inner = raw.result;
    if (inner.ok === false) {
      const errObj = isPlainObject(inner.error) ? inner.error : {};
      const code = errObj.code || inner.code || 'tool.error';
      const message =
        errObj.message ||
        (typeof inner.error === 'string' ? inner.error : null) ||
        inner.message ||
        code;
      throw new BridgeError(message, code, buildErrorDetails(errObj, inner));
    }
    return inner;
  }
  return raw;
}

function extractNonce(msg) {
  if (typeof msg.session_nonce === 'string' && msg.session_nonce.length > 0) {
    return msg.session_nonce;
  }
  if (
    isPlainObject(msg.payload) &&
    typeof msg.payload.session_nonce === 'string' &&
    msg.payload.session_nonce.length > 0
  ) {
    return msg.payload.session_nonce;
  }
  return null;
}

function applyHostHints(msg) {
  if (typeof document === 'undefined') return;
  const payload = isPlainObject(msg.payload) ? msg.payload : msg;
  const theme = payload.theme || msg.theme;
  if (typeof theme === 'string' && theme.length > 0) {
    document.documentElement.dataset.theme = theme;
  }
  if (!document.body) return;
  const mode = payload.mode || payload.viewport_mode || msg.mode;
  if (typeof mode === 'string' && mode.length > 0) {
    document.body.dataset.mode = mode;
    return;
  }
  const viewport = isPlainObject(payload.viewport)
    ? payload.viewport
    : isPlainObject(msg.viewport)
      ? msg.viewport
      : null;
  if (viewport) {
    const { width, height } = viewport;
    if (typeof width === 'number' && width < 820) {
      document.body.dataset.mode = 'compact';
    } else if (typeof height === 'number' && height < 580) {
      document.body.dataset.mode = 'short';
    } else {
      document.body.dataset.mode = 'regular';
    }
  }
}

/**
 * Connects to the Agent Rocko Canvas host over postMessage (`rocko-app-bridge` v1).
 */
export function connect(appId = APP_ID, handlers = {}) {
  const safeAppId = typeof appId === 'string' && appId.trim() ? appId.trim() : APP_ID;
  const pending = new Map();
  const invokeQueue = [];
  let sessionNonce = null;
  let ready = false;
  let closed = false;
  let reqSeq = 0;

  function makeTimeoutError(job) {
    return new BridgeError(
      `Timed out waiting for host response to "${job.envelope.tool}".`,
      'bridge.timeout',
      { tool: job.envelope.tool, request_id: job.requestId }
    );
  }

  function clearJobTimer(job) {
    if (!job) return;
    job.timerToken = null;
    if (job.timer !== null) {
      clearTimeout(job.timer);
      job.timer = null;
    }
  }

  function timeoutJob(job) {
    if (closed || job.settled) return;
    job.settled = true;
    clearJobTimer(job);
    const queueIndex = invokeQueue.indexOf(job);
    if (queueIndex !== -1) {
      invokeQueue.splice(queueIndex, 1);
    }
    const wasPending = pending.delete(job.requestId);
    job.reject(makeTimeoutError(job));
    if (wasPending) {
      drainQueue();
    }
  }

  function pruneExpiredQueued(now = Date.now()) {
    let i = 0;
    while (i < invokeQueue.length) {
      const queued = invokeQueue[i];
      if (queued.settled) {
        invokeQueue.splice(i, 1);
        continue;
      }
      if (queued.deadline <= now) {
        invokeQueue.splice(i, 1);
        clearJobTimer(queued);
        queued.settled = true;
        queued.reject(makeTimeoutError(queued));
        continue;
      }
      i += 1;
    }
  }

  function drainQueue(nowOverride) {
    if (closed) return;
    let firstPass = true;
    pruneExpiredQueued(typeof nowOverride === 'number' ? nowOverride : Date.now());
    while (!closed && ready && pending.size === 0 && invokeQueue.length > 0) {
      const job = invokeQueue.shift();
      if (job.settled) continue;
      clearJobTimer(job);
      const now = firstPass && typeof nowOverride === 'number' ? nowOverride : Date.now();
      firstPass = false;
      const remainingMs = job.deadline - now;
      if (remainingMs <= 0) {
        job.settled = true;
        job.reject(makeTimeoutError(job));
        continue;
      }
      if (sessionNonce !== null) {
        job.envelope.session_nonce = sessionNonce;
      }
      const token = {};
      job.timerToken = token;
      const timer = setTimeout(() => {
        if (job.timerToken !== token) return;
        timeoutJob(job);
      }, remainingMs);
      job.timer = timer;

      pending.set(job.requestId, {
        job,
        resolve: job.resolve,
        reject: job.reject,
        timer,
        tool: job.envelope.tool,
      });
      try {
        postToParent(job.envelope);
      } catch (err) {
        pending.delete(job.requestId);
        clearJobTimer(job);
        if (!job.settled) {
          job.settled = true;
          job.reject(
            err instanceof BridgeError
              ? err
              : new BridgeError(err?.message || 'postMessage failed', 'bridge.post_failed')
          );
        }
        continue;
      }
      break;
    }
  }

  function makeRequestId(prefix = 'req') {
    reqSeq += 1;
    const cleanPrefix =
      String(prefix || 'req')
        .replace(/[^A-Za-z0-9._-]/g, '')
        .slice(0, 12) || 'req';
    const ts = Date.now().toString(36);
    const seq = reqSeq.toString(36);
    const rand = Math.floor(Math.random() * 0xffffff).toString(36);
    const candidate = `${cleanPrefix}_${ts}_${seq}_${rand}`.slice(0, 64);
    return isValidRequestId(candidate) ? candidate : `req_${reqSeq}`;
  }

  function postToParent(message) {
    const target = typeof window !== 'undefined' ? window.parent : null;
    if (!target || typeof target.postMessage !== 'function') {
      throw new BridgeError('Parent window bridge is unavailable.', 'bridge.no_parent');
    }
    const serialized = JSON.stringify(message);
    const byteLen = utf8ByteLength(serialized);
    if (byteLen > MAX_BRIDGE_BYTES) {
      throw new BridgeError(
        `Bridge payload (${Math.ceil(byteLen / 1024)} KiB) exceeds the 256 KiB UTF-8 limit.`,
        'bridge.payload_too_large',
        { byte_length: byteLen, max_bytes: MAX_BRIDGE_BYTES }
      );
    }
    target.postMessage(message, '*');
  }

  function resolvePending(requestId, value) {
    const entry = pending.get(requestId);
    if (!entry) return;
    pending.delete(requestId);
    clearJobTimer(entry.job);
    if (entry.job) {
      entry.job.settled = true;
    }
    entry.resolve(value);
    drainQueue();
  }

  function rejectPending(requestId, err) {
    const entry = pending.get(requestId);
    if (!entry) return;
    pending.delete(requestId);
    clearJobTimer(entry.job);
    if (entry.job) {
      entry.job.settled = true;
    }
    entry.reject(err);
    drainQueue();
  }

  function onMessage(event) {
    if (closed) return;
    if (typeof window === 'undefined' || event.source !== window.parent) {
      return;
    }
    const msg = event.data;
    if (!isPlainObject(msg)) return;
    if (msg.protocol !== BRIDGE_PROTOCOL || msg.version !== BRIDGE_VERSION) return;
    if (msg.app_id !== safeAppId) return;
    if (typeof msg.type !== 'string' || !msg.type.startsWith('host.')) return;

    const incomingNonce = extractNonce(msg);

    if (msg.type === 'host.init') {
      if (sessionNonce !== null && incomingNonce !== sessionNonce) {
        return;
      }
      if (incomingNonce !== null) {
        sessionNonce = incomingNonce;
      }
      ready = true;
      drainQueue();
      applyHostHints(msg);
      if (typeof handlers.onInit === 'function') {
        handlers.onInit(msg);
      }
      return;
    }

    if (sessionNonce !== null && incomingNonce !== sessionNonce) {
      return;
    }

    if (msg.type === 'host.invoke.result') {
      const requestId = msg.request_id;
      if (!isValidRequestId(requestId) || !pending.has(requestId)) return;
      try {
        if (msg.ok === false) {
          const errObj = isPlainObject(msg.error) ? msg.error : {};
          throw new BridgeError(
            errObj.message || msg.message || errObj.code || 'Tool invocation failed',
            errObj.code || msg.code || 'tool.error',
            buildErrorDetails(errObj, msg)
          );
        }
        const rawPayload = 'result' in msg ? msg.result : ('payload' in msg ? msg.payload : msg);
        const unwrapped = unwrapResponse(rawPayload);
        resolvePending(requestId, unwrapped);
      } catch (err) {
        const bridgeErr =
          err instanceof BridgeError
            ? err
            : new BridgeError(err?.message || 'Failed to parse host result', 'bridge.parse_error');
        rejectPending(requestId, bridgeErr);
      }
      return;
    }

    if (msg.type === 'host.invoke.error') {
      const requestId = msg.request_id;
      if (!isValidRequestId(requestId) || !pending.has(requestId)) return;
      const errObj = isPlainObject(msg.error) ? msg.error : {};
      const code = errObj.code || msg.code || 'host.invoke.error';
      const message =
        errObj.message ||
        (typeof msg.error === 'string' ? msg.error : null) ||
        msg.message ||
        `Host error (${code})`;
      rejectPending(requestId, new BridgeError(message, code, buildErrorDetails(errObj, msg)));
      return;
    }

    if (msg.type === 'host.state.changed') {
      if (typeof handlers.onState === 'function') {
        handlers.onState(msg);
      }
      return;
    }

    if (msg.type === 'host.theme.changed') {
      applyHostHints(msg);
      if (typeof handlers.onTheme === 'function') {
        handlers.onTheme(msg);
      }
      return;
    }

    if (msg.type === 'host.viewport.changed') {
      applyHostHints(msg);
      if (typeof handlers.onViewport === 'function') {
        handlers.onViewport(msg);
      }
    }
  }

  function invoke(tool, toolArguments = {}, options = {}) {
    if (closed) {
      return Promise.reject(new BridgeError('Bridge connection is closed.', 'bridge.closed'));
    }
    if (typeof tool !== 'string' || !tool.trim()) {
      return Promise.reject(new BridgeError('Tool name must be a non-empty string.', 'bridge.invalid_tool'));
    }

    if (options.requestId !== undefined && !isValidRequestId(options.requestId)) {
      return Promise.reject(
        new BridgeError('Provided request_id violates ^[A-Za-z0-9._-]{1,64}$.', 'bridge.invalid_request_id')
      );
    }

    const requestId = options.requestId || makeRequestId(tool.slice(0, 10));
    if (!isValidRequestId(requestId)) {
      return Promise.reject(new BridgeError('Generated request_id is invalid.', 'bridge.invalid_request_id'));
    }

    const envelope = {
      protocol: BRIDGE_PROTOCOL,
      version: BRIDGE_VERSION,
      type: 'app.invoke',
      app_id: safeAppId,
      request_id: requestId,
      tool: tool.trim(),
      arguments: isPlainObject(toolArguments) ? toolArguments : {},
    };
    if (sessionNonce !== null) {
      envelope.session_nonce = sessionNonce;
    }

    const timeoutMs =
      typeof options.timeoutMs === 'number' &&
      Number.isFinite(options.timeoutMs) &&
      options.timeoutMs > 0
        ? options.timeoutMs
        : DEFAULT_INVOKE_TIMEOUT_MS;

    const now = Date.now();
    const deadline = now + timeoutMs;

    return new Promise((resolve, reject) => {
      const job = {
        requestId,
        envelope,
        timeoutMs,
        deadline,
        timer: null,
        timerToken: null,
        settled: false,
        resolve,
        reject,
      };
      invokeQueue.push(job);
      drainQueue(now);
      if (!closed && !job.settled && job.timer === null && invokeQueue.includes(job)) {
        const token = {};
        job.timerToken = token;
        job.timer = setTimeout(() => {
          if (job.timerToken !== token) return;
          timeoutJob(job);
        }, Math.max(0, job.deadline - now));
      }
    });
  }

  function requestState(extra = {}) {
    if (closed) return;
    const requestId = makeRequestId('state');
    const envelope = {
      protocol: BRIDGE_PROTOCOL,
      version: BRIDGE_VERSION,
      type: 'app.state.request',
      app_id: safeAppId,
      request_id: requestId,
    };
    if (isPlainObject(extra) && Object.keys(extra).length > 0) {
      envelope.payload = extra;
    }
    if (sessionNonce !== null) {
      envelope.session_nonce = sessionNonce;
    }
    try {
      postToParent(envelope);
    } catch (_err) {
      // Non-fatal if host is not attached yet.
    }
  }

  function disconnect() {
    if (closed) return;
    closed = true;
    if (typeof window !== 'undefined') {
      window.removeEventListener('message', onMessage);
    }
    while (invokeQueue.length > 0) {
      const queued = invokeQueue.shift();
      clearJobTimer(queued);
      if (!queued.settled) {
        queued.settled = true;
        queued.reject(new BridgeError('Bridge disconnected.', 'bridge.disconnected'));
      }
    }
    for (const [reqId, entry] of pending.entries()) {
      clearJobTimer(entry.job);
      if (entry.job) {
        entry.job.settled = true;
      }
      entry.reject(new BridgeError('Bridge disconnected.', 'bridge.disconnected'));
      pending.delete(reqId);
    }
  }

  if (typeof window !== 'undefined') {
    window.addEventListener('message', onMessage);
    try {
      postToParent({
        protocol: BRIDGE_PROTOCOL,
        version: BRIDGE_VERSION,
        type: 'app.ready',
        app_id: safeAppId,
      });
    } catch (_err) {
      // Allow standalone rendering without throwing during startup.
    }
  }

  return {
    appId: safeAppId,
    invoke,
    requestState,
    disconnect,
    isReady: () => ready,
    getSessionNonce: () => sessionNonce,
  };
}
