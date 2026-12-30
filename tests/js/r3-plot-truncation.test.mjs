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
            assert.equal(body.kind, 'plot');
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

    assert.deepEqual(toasts, [['ABC-123 · ' + message, 'error']]);
    assert.deepEqual(writes, []);
    assert.equal(state._lbPlotView.plot, original);
    assert.equal(state.lbPlotIsActionBusy('translate'), false);

    fail = false;
    await state.lbPlotTranslate();

    assert.deepEqual(writes, [{
        file_path: path, plot: translated, expected_plot: original, expected_original_plot: '',
    }]);
    assert.equal(state._lbPlotView.plot, translated);
});

test('classic plot retranslation from the translated view preserves both fields on failure', async t => {
    globalThis.window = { t: key => key, __SHOWCASE_TRANSLATE__: { enabled: true } };
    const state = stateLightboxPlot();
    const path = 'file:///fixture/ABC-123.mp4';
    const original = '港へ行きます。';
    const previous = 'An earlier translation.';
    const next = 'We are going to the harbor.';
    const inputs = [];
    const writes = [];
    state.currentLightboxVideo = { path, number: 'ABC-123' };
    state.showToast = () => {};
    state.lbPlotOpen = true;
    Object.assign(state._lbPlotView, { path, plot: previous, original, hasOriginal: true, showing: 'plot' });
    t.mock.method(globalThis, 'fetch', async (url, options) => {
        const body = JSON.parse(options.body);
        if (url === '/api/translate') {
            inputs.push(body.text);
            const data = inputs.length === 1 ? { success: false, message: 'Declined' } : { success: true, result: next };
            return { ok: true, json: async () => data };
        }
        writes.push(body);
        return { ok: true, json: async () => ({success: true, plot: next, original_plot: original, has_original: true}) };
    });
    await state.lbPlotTranslate();
    assert.deepEqual(inputs, [original]);
    assert.deepEqual(writes, []);
    assert.equal(state._lbPlotView.plot, previous);
    assert.equal(state._lbPlotView.original, original);
    assert.ok(state.lbPlotButtons.includes('retranslate'));
    await state.lbPlotTranslate();
    assert.deepEqual(inputs, [original, original]);
    assert.deepEqual(writes, [{
        file_path: path, plot: next, original_plot: original, expected_plot: previous, expected_original_plot: original,
    }]);
    assert.equal(state._lbPlotView.plot, next);
    assert.equal(state._lbPlotView.original, original);
});

test('classic title translation reports the number and guards both fields', async t => {
    const { stateLightboxTranslate } = await import(root + 'pages/showcase/state-lightbox-translate.js');
    globalThis.window = { t: key => key };
    const state = stateLightboxTranslate();
    const path = 'file:///fixture/ABC-123.mp4';
    const title = '港の冒険';
    const toasts = [];
    const writes = [];
    state.currentLightboxVideo = { path, number: 'ABC-123', title, original_title: '' };
    state.showToast = (...args) => toasts.push(args);
    let fail = true;
    t.mock.method(globalThis, 'fetch', async (url, options) => {
        const body = JSON.parse(options.body);
        let data;
        if (url === '/api/translate') {
            assert.equal(body.kind, 'title');
            data = fail ? { success: false, message: 'Declined' } : { success: true, result: 'Adventure in the harbor' };
        } else {
            assert.equal(url, '/api/showcase/video/title');
            writes.push(body);
            data = { success: false, error: 'source_changed', message: 'Already edited' };
        }
        return { ok: true, json: async () => data };
    });
    await state.lbTranslate();
    assert.deepEqual(toasts, [['ABC-123 · Declined', 'error']]);
    assert.equal(writes.length, 0);
    fail = false;
    await state.lbTranslate();
    assert.deepEqual(writes, [{
        file_path: path, title: 'Adventure in the harbor', expected_title: title, expected_original_title: '',
    }]);
    assert.deepEqual(toasts.at(-1), ['ABC-123 · Already edited', 'error']);
    assert.equal(state.currentLightboxVideo.title, title);
});
