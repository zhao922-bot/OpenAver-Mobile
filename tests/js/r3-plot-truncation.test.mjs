import assert from 'node:assert/strict';
import { register } from 'node:module';
import { test } from 'node:test';

const root = new URL('../../app/src/main/python/web/static/js/', import.meta.url).href;
register(`data:text/javascript,${encodeURIComponent(`
    export function resolve(name, context, next) {
        if (name.startsWith('@/')) name = ${JSON.stringify(root)} + name.slice(2);
        return next(name, context);
    }
`)}`, import.meta.url);

const { stateLightboxPlot } = await import(root + 'pages/showcase/state-lightbox-plot.js');

test('classic plot truncation shows the server message and allows a retry', async t => {
    globalThis.window = { t: key => key };
    const state = stateLightboxPlot();
    const path = 'file:///fixture/ABC-123.mp4';
    const original = '最初の場面です。';
    const translated = 'This is the first scene.';
    const message = 'The translation was cut short. Please try again.';
    const toasts = [];
    const writes = [];
    let fail = true;
    state.showToast = (...args) => toasts.push(args);
    state.currentLightboxVideo = { path, number: 'ABC-123' };
    state.lbPlotOpen = true;
    Object.assign(state._lbPlotView, { path, plot: original });
    t.mock.method(globalThis, 'fetch', async (url, options) => {
        const body = JSON.parse(options.body);
        let data;
        if (url === '/api/translate') {
            assert.equal(body.text, original);
            data = fail
                ? { success: false, reason: 'truncated', message }
                : { success: true, result: translated };
        } else {
            assert.equal(url, '/api/showcase/video/plot');
            writes.push(body);
            data = { success: true, plot: translated, original_plot: original, has_original: true };
        }
        return { ok: true, json: async () => data };
    });

    await state.lbPlotTranslate();

    assert.deepEqual(toasts, [[message, 'error']]);
    assert.deepEqual(writes, []);
    assert.equal(state._lbPlotView.plot, original);
    assert.equal(state.lbPlotIsActionBusy('translate'), false);

    fail = false;
    await state.lbPlotTranslate();

    assert.deepEqual(writes, [{ file_path: path, plot: translated }]);
    assert.equal(state._lbPlotView.plot, translated);
});
