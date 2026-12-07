import { test } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import { register } from 'node:module';

const jsRoot = new URL('../../app/src/main/python/web/static/js/', import.meta.url).href;
register(`data:text/javascript,${encodeURIComponent(`
    export function resolve(specifier, context, next) {
        if (specifier.startsWith('@/showcase/')) {
            specifier = ${JSON.stringify(jsRoot)} + 'pages/showcase/' + specifier.slice(11);
        } else if (specifier.startsWith('@/')) {
            specifier = ${JSON.stringify(jsRoot)} + specifier.slice(2);
        }
        return next(specifier, context);
    }
`)}`, import.meta.url);

function setupBrowserGlobals() {
    const store = new Map();
    Object.defineProperty(globalThis, 'localStorage', {
        value: {
            getItem: (k) => store.get(k) ?? null,
            setItem: (k, v) => store.set(k, String(v)),
            removeItem: (k) => store.delete(k),
        },
        configurable: true,
    });
    globalThis.window = {
        addEventListener() {},
        removeEventListener() {},
        location: { search: '', hash: '', pathname: '/' },
        navigator: { userAgent: '' },
        t: (k, params) => (params && params.error !== undefined ? `${k}:${params.error}` : k),
    };
    globalThis.document = {
        body: { classList: { contains: () => false } },
        addEventListener() {},
        querySelector: () => null,
        querySelectorAll: () => [],
    };
    globalThis.requestAnimationFrame = (cb) => cb();
    return store;
}

test('R2-H19(1): runPlotTranslation captures batchId before await so finishing batch A keeps batch B', async () => {
    setupBrowserGlobals();
    const { stateBatch } = await import(jsRoot + 'pages/scanner/state-batch.js');
    const batchA = { batch_id: 'aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa', count: 2 };
    const batchB = { batch_id: 'bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb', count: 3 };

    let releaseStream;
    const streamGate = new Promise((resolve) => {
        releaseStream = resolve;
    });
    let postedBatchId = null;

    const state = {
        ...stateBatch(),
        isBusy: false,
        pendingPlotTranslation: batchA,
        pendingPlotTranslations: [batchA],
        plotTranslationConfirmOpen: false,
        config: { translate: { enabled: true } },
        scanLog: [],
        showToast() {},
        loadStats() {
            return Promise.resolve();
        },
        async _runBackfillStream(options) {
            postedBatchId = options.body.batch_id;
            await streamGate;
            return { type: 'done', cancelled: false, summary: { failed: 0 } };
        },
    };

    const runPromise = state.runPlotTranslation();
    await new Promise((r) => setTimeout(r, 10));

    // Simulate a newer backfill creating batch B while batch A is still translating.
    state._setPendingPlotTranslation(batchB);
    assert.deepEqual(state.pendingPlotTranslations.map((b) => b.batch_id), [
        batchB.batch_id,
        batchA.batch_id,
    ]);

    releaseStream();
    await runPromise;

    assert.equal(postedBatchId, batchA.batch_id);
    assert.equal(state.pendingPlotTranslation?.batch_id, batchB.batch_id);
    assert.deepEqual(state.pendingPlotTranslations.map((b) => b.batch_id), [batchB.batch_id]);
});

test('R2-H19(2): ai-faces allows pending state for openai without target_model and surfaces started:false error', async () => {
    setupBrowserGlobals();
    const logic = await import(jsRoot + 'pages/settings/ai-faces-logic.js');
    const panelMod = await import(jsRoot + 'pages/settings/ai-faces-panel.js');

    const openaiRaw = {
        provider: 'openai',
        target_model: '',
        pending: 4,
        running: false,
    };
    const endpointRaw = {
        provider: 'endpoint',
        target_model: '',
        pending: 4,
        running: false,
    };
    assert.equal(logic.recomputeAction(openaiRaw), 'resume');
    assert.notEqual(logic.recomputeLine(openaiRaw), null);
    assert.equal(logic.adapter.normalize(openaiRaw).pending, 4);
    assert.equal(logic.recomputeAction(endpointRaw), 'none');
    assert.equal(logic.adapter.normalize(endpointRaw).pending, 0);

    const toasts = [];
    const panel = {
        ...panelMod.aiFacesPanel(),
        form: { aiFacesEnabled: true },
        isDirty: false,
        aiTab: 'faces',
        showToast(msg, type) {
            toasts.push({ msg, type });
        },
    };

    globalThis.fetch = async (url) => {
        if (url === '/api/ai/faces/recompute') {
            return {
                ok: true,
                json: async () => ({
                    started: false,
                    reason: 'test_failed',
                    kind: 'http',
                    check: 'auth',
                }),
            };
        }
        return { ok: true, json: async () => ({}) };
    };
    await panel._bfPost('start');
    assert.equal(panel.aiFacesTestPassed, false);
    assert.ok(panel.aiFacesTestResultHtml.length > 0);
    assert.ok(toasts.some((t) => t.type === 'error'));

    toasts.length = 0;
    globalThis.fetch = async (url) => {
        if (url === '/api/ai/faces/recompute') {
            return {
                ok: true,
                json: async () => ({ started: false, reason: 'other' }),
            };
        }
        return { ok: true, json: async () => ({}) };
    };
    await panel._bfPost('start');
    assert.ok(toasts.some((t) => t.type === 'error'));
});

test('R2-H19(3): mobile-back closeSearch dismisses image-search results and privacy overlays', () => {
    const src = fs.readFileSync(
        path.resolve('app/src/main/python/web/static/js/components/mobile-back.js'),
        'utf8',
    );
    let rootData = {};
    const context = {
        console,
        window: {
            getComputedStyle: () => ({ display: 'block', visibility: 'visible' }),
        },
        document: {
            body: { classList: { contains: (cls) => cls === 'page-search' } },
            querySelector: () => ({ _x_dataStack: [rootData] }),
            querySelectorAll: () => [],
        },
    };
    context.window.Alpine = { $data: (el) => el?._x_dataStack?.[0] || null };
    vm.runInNewContext(src, context);

    let canceledResults = 0;
    let declinedPrivacy = 0;
    rootData = {
        imgSearchResultsOpen: true,
        imgSearchCancel() {
            canceledResults += 1;
            this.imgSearchResultsOpen = false;
        },
        imgSearchPrivacyOpen: true,
        imgSearchDeclinePrivacy() {
            declinedPrivacy += 1;
            this.imgSearchPrivacyOpen = false;
        },
    };

    assert.equal(context.window.OpenAverMobileBack(), true);
    assert.equal(canceledResults, 1);
    assert.equal(rootData.imgSearchResultsOpen, false);

    assert.equal(context.window.OpenAverMobileBack(), true);
    assert.equal(declinedPrivacy, 1);
    assert.equal(rootData.imgSearchPrivacyOpen, false);
});
