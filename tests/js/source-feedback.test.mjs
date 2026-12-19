import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { register } from 'node:module';
import { test } from 'node:test';

const root = new URL('../../app/src/main/python/web/static/js/', import.meta.url).href;
register(`data:text/javascript,${encodeURIComponent(`
    export function resolve(name, context, next) {
        if (name.startsWith('@/settings/')) name = ${JSON.stringify(root)} + 'pages/' + name.slice(2);
        if (name.startsWith('@/')) name = ${JSON.stringify(root)} + name.slice(2);
        return next(name, context);
    }
`)}`, import.meta.url);
const en = JSON.parse(readFileSync(new URL('../../../locales/en.json', root), 'utf8'));
const t = (key, args = {}) => key.split('.').reduce((obj, k) => obj[k], en)
    .replace(/\{(\w+)\}/g, (_, k) => args[k]);
globalThis.window = { __locale: 'en', t, location: { href: '/settings' } };
globalThis.document = { documentElement: { getAttribute: () => 'light' } };
Object.defineProperty(globalThis, 'localStorage', { configurable: true, value: { getItem: () => null } });
const { mergeState } = await import(root + 'shared/merge-state.js');
const { stateConfig } = await import(root + 'pages/settings/state-config.js');
const { stateSourceProbe } = await import(root + 'pages/settings/state-source-probe.js');
const { describeProbe, summarizeProbe } = await import(root + 'pages/settings/source-probe-logic.js');

const response = data => ({ ok: true, json: async () => data });
const reachable = { state: 'reachable', reason: 'http_reachable', host: 'fixture.invalid', status: 404 };
const sid = 'metatube:Sample';
function settings() {
    const state = mergeState(stateConfig(), stateSourceProbe(), {
        toasts: [], showToast(...args) { this.toasts.push(args); },
    });
    state.sources = [{ id: 'javbus', type: 'builtin', enabled: true }];
    state.form.proxyScope = 'dmm';
    return state;
}

test('distinct labels and icons, with skipped tests excluded from the denominator', () => {
    const rows = ['ok', 'reachable', 'unverified', 'blocked', 'unreachable', 'skipped'].map(state => ({ state }));
    assert.equal(new Set(rows.map(r => t(describeProbe(r).stateKey))).size, 6);
    assert.equal(new Set(rows.map(r => describeProbe(r).icon)).size, 6);
    assert.deepEqual(summarizeProbe(rows), { ok: 2, total: 5 });
    assert.deepEqual(summarizeProbe([rows.at(-1)]), { ok: 0, total: 0 });
});

test('current state, HTTP evidence, detail and image history stay separate', () => {
    const s = settings();
    s.srcProbeResults.javbus = { ...reachable, last_detail_at: 1700000000, last_image_at: 1700100000 };
    const line = s.srcProbeLine('javbus');
    assert.match(line, /Site reachable \(fixture.invalid\).*HTTP 404/);
    assert.match(line, /Last successful detail parse.*Last successful image download/);
    assert.ok(line.includes(new Date(1700000000000).toLocaleString()));
    assert.ok(line.includes(new Date(1700100000000).toLocaleString()));
    s.srcProbeResults.javbus = { state: 'blocked', reason: 'http_status', status: 503, last_detail_at: -1, last_image_at: 1e20 };
    assert.equal(s.srcProbeLine('javbus'), 'Blocked: The site rejected the request (HTTP 503)');
    s.srcProbeResults.javbus = { state: 'unverified', reason: 'body_truncated', status: 200 };
    assert.match(s.srcProbeLine('javbus'), /Unverified.*read limit.*HTTP 200/);
    s.srcProbeResults.jable = { state: 'skipped', reason: 'mobile_verifier' };
    assert.match(s.srcProbeLine('jable'), /Not tested.*mobile/);
});

for (const [field, change] of Object.entries({
    url: s => { s.form.proxyUrl = 'http://proxy.invalid'; },
    scope: s => { s.form.proxyScope = 'all'; },
    enabled: s => { s.sources[0].enabled = false; },
    manual: s => s.sources.push({ id: 'jable', manual_only: true }),
})) test(`ignores late results after changing ${field}`, async ctx => {
    const s = settings();
    const pending = Promise.withResolvers();
    ctx.mock.method(globalThis, 'fetch', () => pending.promise);
    const run = s.runSrcProbe();
    change(s);
    pending.resolve(response({ results: { javbus: reachable } }));
    await run;
    assert.deepEqual(s.srcProbeResults, {});
    assert.equal(s.srcProbeStatus, 'idle');
    assert.deepEqual(s.toasts, []);
});

test('only the latest test and requested source IDs can update the UI', async ctx => {
    const s = settings();
    const pending = Promise.withResolvers();
    const fetch = ctx.mock.method(globalThis, 'fetch', async () => response({ results: { javbus: reachable, extra: null } }));
    fetch.mock.mockImplementationOnce(() => pending.promise);
    const first = s.runSrcProbe();
    await s.runSrcProbe();
    pending.resolve({ ok: false, status: 500 });
    await first;
    assert.deepEqual(s.srcProbeResults, { javbus: reachable });
    assert.deepEqual(s.toasts, []);
});

test('missing and unknown states clear old results and report an error', async ctx => {
    const s = settings();
    const replies = [null, {}, { javbus: { state: 'unexpected' } }];
    ctx.mock.method(globalThis, 'fetch', async () => response({ results: replies.shift() }));
    for (let i = 0; i < 3; i++) {
        s.srcProbeResults = { javbus: reachable };
        await s.runSrcProbe();
        assert.deepEqual(s.srcProbeResults, {});
        assert.equal(s.toasts[i][1], 'error');
    }
});

test('MetaTube status and cooldown evidence do not change saved settings', () => {
    const s = settings();
    const src = { id: sid, type: 'metatube', enabled: true };
    s.sources.push(src);
    const saved = structuredClone(s._sourceSnapshot());
    s.srcProbeResults[sid] = { state: 'skipped', reason: 'self_hosted' };
    s.applyMetatubeStatus({ connected: true, providers: [{ id: sid, available: false, retryable: true, checked_at: 1700000000 }] });
    assert.match(s.srcProbeLine(sid), /retry available, unverified.*Last check failed/);
    s.applyMetatubeStatus({ connected: true, providers: [{ id: sid, available: true, checked_at: 1700100000 }] });
    assert.match(s.srcProbeLine(sid), /Last check passed/);
    assert.equal(src.retryable, false);
    s.applyMetatubeStatus({ connected: true, providers: [] });
    assert.equal(src.available, false);
    assert.equal(src.checked_at, null);
    assert.deepEqual(s._sourceSnapshot(), saved);
});

test('MetaTube schedules only after a response and discards an outstanding poll on disconnect', async ctx => {
    const s = settings();
    const pending = Promise.withResolvers();
    const scheduled = [];
    ctx.mock.method(globalThis, 'setTimeout', (cb, ms) => { assert.equal(ms, 500); scheduled.push(cb); return 1; });
    let polls = 0;
    ctx.mock.method(globalThis, 'fetch', async url => {
        if (url.endsWith('/disconnect')) return response({ success: true });
        assert.ok(url.endsWith('/status'));
        if (++polls === 1) return response({ connected: true, probe_done: false });
        return pending.promise;
    });
    await s.hydrateMetatubeStatus();
    assert.equal(scheduled.length, 1);
    const poll = scheduled.shift()();
    assert.equal(scheduled.length, 0);
    await s.metatubeDisconnect();
    pending.resolve(response({ connected: true, probe_done: false }));
    await poll;
    assert.equal(s.metatubeConnected, false);
    assert.equal(s.probeDone, true);
    assert.equal(scheduled.length, 0);
});

test('retest reports an application error even on HTTP 200', async ctx => {
    const s = settings();
    s.metatubeConnected = true;
    ctx.mock.method(globalThis, 'fetch', async () => response({ success: false }));
    await s.metatubeRetest();
    assert.equal(s.probeDone, true);
    assert.equal(s.toasts[0][1], 'error');
});
