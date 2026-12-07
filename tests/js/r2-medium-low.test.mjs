import assert from 'node:assert/strict';
import { register } from 'node:module';
import { test } from 'node:test';

const root = new URL('../../app/src/main/python/web/static/js/', import.meta.url).href;
register(`data:text/javascript,${encodeURIComponent(`
    export function resolve(name, ctx, next) {
        if (name.startsWith('@/showcase/')) name = ${JSON.stringify(root)} + 'pages/' + name.slice(2);
        if (name.startsWith('@/')) name = ${JSON.stringify(root)} + name.slice(2);
        return next(name, ctx);
    }
`)}`, import.meta.url);

globalThis.window = { t: key => key };
Object.defineProperty(globalThis, 'localStorage', { configurable: true, value: { getItem: () => null } });
const { aiBackfillControls } = await import(root + 'pages/settings/ai-backfill-controls.js');
const { stateLightboxTags } = await import(root + 'pages/showcase/state-lightbox-tags.js');
const { searchStateResultCard } = await import(root + 'pages/search/state/result-card.js');
const { searchStateBatch } = await import(root + 'pages/search/state/batch.js');

function deferred() {
    let resolve, reject;
    const promise = new Promise((yes, no) => { resolve = yes; reject = no; });
    return { promise, resolve, reject };
}

function response(data) {
    return { ok: true, json: async () => data };
}

function backfill(t) {
    const owners = new Set(['other-task']);
    const starts = [];
    window.__openaverTaskKeepAlive = {
        start(owner) { starts.push(owner); owners.add(owner); },
        stop(owner) { owners.delete(owner); },
    };
    const watchers = {};
    const panel = {
        ...aiBackfillControls({ tab: 'tags', urls: { start: '/start', status: '/status' } }),
        aiTab: 'translate', settingsTab: 'ai',
        $watch(key, callback) { watchers[key] = callback; },
    };
    panel.bfOnInit();
    t.after(() => panel.bfOnDestroy());
    function select(key, value) {
        panel[key] = value;
        return watchers[key](value);
    }
    return { panel, owners, starts, select };
}

for (const exit of ['aiTab', 'settingsTab', 'destroy']) {
    test(`M18 backfill releases on ${exit} and ignores a late running status`, async t => {
        const { panel, owners, starts, select } = backfill(t);
        const late = deferred();
        const status = t.mock.method(globalThis, 'fetch', async () => response({ running: true }));
        await select('aiTab', 'tags');
        assert.deepEqual([...owners], ['other-task', 'ai-backfill:tags']);
        assert.notEqual(panel.bfPollTimer, null);
        status.mock.mockImplementation(() => late.promise);
        const refresh = panel.bfRefresh();
        if (exit === 'destroy') panel.bfOnDestroy();
        else await select(exit, exit === 'aiTab' ? 'translate' : 'general');
        assert.deepEqual([...owners], ['other-task']);
        if (exit !== 'destroy') {
            status.mock.mockImplementation(async () => response({ running: false }));
            await select(exit, exit === 'aiTab' ? 'tags' : 'ai');
        }
        late.resolve(response({ running: true }));
        await refresh;
        assert.deepEqual(starts, ['ai-backfill:tags']);
        assert.equal(panel.bfPollTimer, null);
    });
}

for (const accepted of [{ started: true }, { ok: true, status: 'started' }]) {
    test(`M18 accepted start ${JSON.stringify(accepted)} survives a failed first poll`, async t => {
        const { panel, owners, select } = backfill(t);
        const fetch = t.mock.method(globalThis, 'fetch', async () => response({ running: false }));
        await select('aiTab', 'tags');
        fetch.mock.mockImplementation(async url => {
            if (url === '/start') return response(accepted);
            throw new Error('offline');
        });
        await panel._bfPost('start');
        assert.deepEqual([...owners], ['other-task', 'ai-backfill:tags']);
        assert.notEqual(panel.bfPollTimer, null);
        fetch.mock.mockImplementation(async () => response({ running: false }));
        await panel.bfRefresh();
        assert.deepEqual([...owners], ['other-task']);
        assert.equal(panel.bfPollTimer, null);
    });
}

for (const rejected of [{ started: false }, { status: 'test_failed' }, { status: 'not_enabled' }]) {
    test(`M18 rejected start ${JSON.stringify(rejected)} never acquires keepalive`, async t => {
        const { panel, owners, starts, select } = backfill(t);
        t.mock.method(globalThis, 'fetch', async url => response(url === '/start' ? rejected : { running: false }));
        await select('aiTab', 'tags');
        await panel._bfPost('start');
        assert.deepEqual(starts, []);
        assert.deepEqual([...owners], ['other-task']);
        assert.equal(panel.bfBusy, false);
        assert.equal(panel.bfPollTimer, null);
    });
}

test('M18 an accepted start arriving after destruction cannot reacquire keepalive', async t => {
    const { panel, starts, select } = backfill(t);
    const post = deferred();
    const fetch = t.mock.method(globalThis, 'fetch', async url => url === '/start' ? post.promise : response({ running: false }));
    await select('aiTab', 'tags');
    const request = panel._bfPost('start');
    panel.bfOnDestroy();
    post.resolve(response({ started: true }));
    await request;
    assert.deepEqual(starts, []);
    assert.equal(fetch.mock.callCount(), 2);
});

for (const action of ['add', 'remove']) {
    test(`M18 lightbox ${action} applies tags and badges to the submitted video after navigation`, async t => {
        const pending = deferred();
        const fetch = t.mock.method(globalThis, 'fetch', () => pending.promise);
        const original = { path: 'A.mp4', user_tags: action === 'add' ? [] : ['tag'] };
        const next = { path: 'B.mp4', user_tags: ['other'], _badges: ['keep'] };
        const toasts = [];
        const state = { ...stateLightboxTags(), currentLightboxVideo: original, addingLbTag: true,
            newLbTagValue: 'tag', showToast: (...args) => toasts.push(args) };
        const request = action === 'add' ? state.confirmAddLbTag() : state.removeLbUserTag('tag');
        const [url, options] = fetch.mock.calls[0].arguments;
        assert.equal(url, '/api/user-tags');
        assert.deepEqual(JSON.parse(options.body), { file_path: 'A.mp4', [action]: ['tag'] });
        state.currentLightboxVideo = next;
        state.addingLbTag = true;
        state.newLbTagValue = 'new draft';
        const saved = action === 'add' ? ['tag'] : [];
        pending.resolve(response({ success: true, user_tags: saved, readonly_no_output: true }));
        await request;
        assert.deepEqual(original.user_tags, saved);
        assert.ok(Array.isArray(original._badges));
        assert.deepEqual(next, { path: 'B.mp4', user_tags: ['other'], _badges: ['keep'] });
        assert.equal(state.addingLbTag, true);
        assert.equal(state.newLbTagValue, 'new draft');
        assert.deepEqual(toasts, []);
    });
}

function translation(mode) {
    const pending = deferred();
    const candidate = { title: '日本語' };
    const state = {
        ...searchStateBatch(), ...searchStateResultCard(),
        appConfig: { translate: { provider: 'ollama' } }, listMode: mode,
        fileList: [{ searchResults: mode === 'file' ? [candidate] : [] }], currentFileIndex: 0,
        searchResults: mode === 'file' ? [] : [{}, candidate], currentIndex: 0,
        hasJapanese: () => true, saveState() {},
        translateBatch(titles) { assert.deepEqual(titles, ['日本語']); return pending.promise; },
    };
    return { candidate, state, pending };
}

for (const mode of ['search', 'file']) {
    test(`L9 Ollama completes against its original ${mode} result after a mode switch`, async () => {
        const { candidate, state, pending } = translation(mode);
        const request = state._translateWithAILogic();
        assert.equal(state.isBatchTranslating(1), mode === 'search');
        const replacement = { title: '別の作品' };
        state.searchResults = [replacement, replacement];
        state.fileList = [{ searchResults: [replacement, replacement] }];
        state.listMode = mode === 'search' ? 'file' : 'search';
        pending.resolve(['翻譯']);
        await request;
        assert.equal(candidate.translated_title, '翻譯');
        assert.equal(replacement.translated_title, undefined);
        assert.equal(state.isBatchTranslating(1), false);
    });
}

for (const outcome of ['success', 'empty', 'rejection']) {
    test(`L9 cleared results release the translating index on ${outcome}`, async () => {
        const { state, pending } = translation('search');
        const request = state._translateWithAILogic();
        assert.equal(state.isBatchTranslating(1), true);
        state.searchResults.length = 0;
        if (outcome === 'rejection') {
            pending.reject(new Error('offline'));
            await assert.rejects(request, /offline/);
        } else {
            pending.resolve(outcome === 'success' ? ['翻譯'] : []);
            await request;
        }
        assert.deepEqual(state.searchResults, []);
        assert.equal(state.isBatchTranslating(1), false);
    });
}

test('L9 an in-flight translation preserves a manually edited translation', async () => {
    const { candidate, state, pending } = translation('search');
    const request = state._translateWithAILogic();
    candidate.translated_title = '手動翻譯';
    pending.resolve(['舊翻譯']);
    await request;
    assert.equal(candidate.translated_title, '手動翻譯');
    assert.equal(state.isBatchTranslating(1), false);
});
