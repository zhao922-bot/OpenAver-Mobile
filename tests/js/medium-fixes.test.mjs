import {test} from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import {register} from 'node:module';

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
        location: {search: '', hash: '', pathname: '/'},
        navigator: {userAgent: ''},
        t: (k, params) => {
            if (params && params.translation !== undefined) return `OK:${params.translation}`;
            return k;
        },
    };
    globalThis.document = {
        body: {classList: {contains: () => false}},
        addEventListener() {},
        querySelector: () => null,
        querySelectorAll: () => [],
    };
    globalThis.requestAnimationFrame = (cb) => cb();
    return store;
}

test('M13.1: state-providers escapes untrusted HTML in error and translation status messages', async () => {
    setupBrowserGlobals();
    const {stateProviders} = await import(jsRoot + 'pages/settings/state-providers.js');
    const state = {
        ...stateProviders(),
        form: {
            ollamaUrl: 'http://127.0.0.1:11434',
            ollamaApiKey: '',
            ollamaModel: 'llama3',
            geminiApiKey: 'k',
            geminiBaseUrl: '',
            geminiModel: 'gemini-pro',
        },
    };

    globalThis.fetch = async (url) => {
        if (url === '/api/ollama/models') {
            return {json: async () => ({success: false, error: '<img src=x onerror=alert(1)>'})};
        }
        if (url === '/api/ollama/test') {
            return {json: async () => ({success: true, result: '<script>xss</script>'})};
        }
        if (url === '/api/gemini/test') {
            return {json: async () => ({success: false, error: '<svg onload=alert(1)>'})};
        }
        return {json: async () => ({success: false, error: '<b>bad</b>'})};
    };

    await state.testOllamaConnection();
    assert.ok(!state.ollamaStatus.includes('<img'));
    assert.ok(state.ollamaStatus.includes('&lt;img src=x onerror=alert(1)&gt;'));

    await state.testModel();
    assert.ok(!state.modelStatus.includes('<script>'));
    assert.ok(state.modelStatus.includes('&lt;script&gt;xss&lt;/script&gt;'));

    await state.testGeminiConnection();
    assert.ok(!state.geminiStatus.includes('<svg'));
    assert.ok(state.geminiStatus.includes('&lt;svg onload=alert(1)&gt;'));
});

test('M13.2: showcase lightbox handleKeydown ignores TEXTAREA and contentEditable targets', async () => {
    setupBrowserGlobals();
    const {stateLightbox} = await import(jsRoot + 'pages/showcase/state-lightbox.js');
    let nextCalls = 0;
    let closed = 0;
    const state = {
        ...stateLightbox(),
        lightboxOpen: true,
        nextLightbox() {
            nextCalls += 1;
        },
        closeLightbox() {
            closed += 1;
        },
    };
    state.handleKeydown({
        key: 'ArrowRight',
        target: {tagName: 'TEXTAREA'},
        preventDefault() {},
    });
    state.handleKeydown({
        key: 'Escape',
        target: {tagName: 'TEXTAREA'},
        preventDefault() {},
    });
    state.handleKeydown({
        key: 'Escape',
        target: {tagName: 'DIV', isContentEditable: true},
        preventDefault() {},
    });
    assert.equal(nextCalls, 0);
    assert.equal(closed, 0);
});

test('M13.3: mobile-back closes object editors in showcase and confirm/preview modals in scanner', () => {
    const src = fs.readFileSync(
        path.resolve('app/src/main/python/web/static/js/components/mobile-back.js'),
        'utf8',
    );
    let bodyClass = 'page-showcase';
    let rootData = {};
    const context = {
        console,
        window: {
            getComputedStyle: () => ({display: 'block', visibility: 'visible'}),
        },
        document: {
            body: {classList: {contains: (cls) => cls === bodyClass}},
            querySelector: () => ({_x_dataStack: [rootData]}),
            querySelectorAll: () => [],
        },
    };
    context.window.Alpine = {$data: (el) => el?._x_dataStack?.[0] || null};
    vm.runInNewContext(src, context);

    let canceledPill = 0;
    let canceledRelease = 0;
    rootData = {
        _pillEditor: {dim: 'tags'},
        _cancelPillEditor() {
            canceledPill += 1;
            this._pillEditor = null;
        },
        _releaseEditor: {mode: 'year'},
        _cancelReleaseEditor() {
            canceledRelease += 1;
            this._releaseEditor = null;
        },
    };
    assert.equal(context.window.OpenAverMobileBack(), true);
    assert.equal(canceledPill, 1);
    assert.equal(context.window.OpenAverMobileBack(), true);
    assert.equal(canceledRelease, 1);

    bodyClass = 'page-scanner';
    let keptPlots = 0;
    let closedRename = 0;
    rootData = {
        plotTranslationConfirmOpen: true,
        keepOriginalPlots() {
            keptPlots += 1;
            this.plotTranslationConfirmOpen = false;
        },
        renamePreviewOpen: true,
        closeRenamePreview() {
            closedRename += 1;
            this.renamePreviewOpen = false;
        },
    };
    assert.equal(context.window.OpenAverMobileBack(), true);
    assert.equal(keptPlots, 1);
    assert.equal(context.window.OpenAverMobileBack(), true);
    assert.equal(closedRename, 1);
});

test('M13.4: showcase state-actress resolves uppercase actress names against lowercase _nameToGroup keys', async () => {
    setupBrowserGlobals();
    const baseMod = await import(jsRoot + 'pages/showcase/state-base.js');
    const actressMod = await import(jsRoot + 'pages/showcase/state-actress.js');

    globalThis.fetch = async (url) => {
        if (url === '/api/actress-aliases') {
            return {
                ok: true,
                json: async () => ({
                    groups: [{primary_name: 'AIKA', aliases: ['アイカ']}],
                }),
            };
        }
        return {ok: true, json: async () => ({})};
    };

    await baseMod._loadAliasMap();
    baseMod._setActresses([{name: 'AIKA', is_favorite: true, video_count: 3}]);
    baseMod._setActressesLoaded(true);

    const baseState = baseMod.stateBase.call({$persist: (v) => ({as: () => v})});
    const state = {
        ...baseState,
        ...actressMod.stateActress(),
        pills: [],
        actressPills: [],
        search: 'アイカ',
        actressSearch: 'アイカ',
        _filteredActresses: [],
        $nextTick(cb) {
            cb();
        },
        setFilteredActresses(v) {
            baseMod._setFilteredActresses(v);
        },
    };
    await state._checkPreciseActressMatch('アイカ', 'manual');
    assert.equal(state._isPreciseActressMatch, true);
    assert.equal(state._matchedActress?.name, 'AIKA');

    state.applyActressFilterAndSort();
    assert.deepEqual(baseMod._filteredActresses.map((a) => a.name), ['AIKA']);
});

test('M13.5 & M13.6: scanner preserves requires_cf / clears counts; showcase actress sort skips video fetch', async () => {
    const store = setupBrowserGlobals();
    const scanMod = await import(jsRoot + 'pages/scanner/state-scan.js');
    const batchMod = await import(jsRoot + 'pages/scanner/state-batch.js');
    const scan = {};
    Object.defineProperties(scan, Object.getOwnPropertyDescriptors(scanMod.stateScan()));
    Object.defineProperties(scan, Object.getOwnPropertyDescriptors(batchMod.stateBatch()));
    Object.assign(scan, {
        config: {
            sources: [
                {id: 'dmm', display_name_raw: 'DMM', enabled: true, requires_cf: false, order: 1},
                {id: 'custom_cf', display_name_raw: 'CF', enabled: true, requires_cf: true, order: 2},
            ],
        },
        missingBothCount: 2,
        missingNfoCount: 3,
        missingCoverCount: 4,
        untranslatedTitleCount: 5,
        missingSampleCount: 6,
        missingPlotCount: 7,
        untranslatedTitleItems: ['a'],
        missingSampleItems: ['b'],
        missingPlotItems: ['c'],
        pendingPlotTranslation: {batch_id: '0123456789abcdef0123456789abcdef', count: 2},
        pendingPlotTranslations: [{batch_id: '0123456789abcdef0123456789abcdef', count: 2}],
        showToast() {},
    });
    store.set('avlist_plot_translation_pending', '[{"batch_id":"abc"}]');
    const opts = scan.maintenanceSourceOptions;
    assert.equal(opts.find((o) => o.id === 'dmm').requires_cf, false);
    assert.equal(opts.find((o) => o.id === 'custom_cf').requires_cf, true);
    assert.equal(opts.find((o) => o.id === 'javlibrary').requires_cf, true);

    globalThis.fetch = async () => ({json: async () => ({success: true, deleted: 1})});
    await scan.clearCache();
    assert.equal(scan.missingBothCount, 0);
    assert.equal(scan.untranslatedTitleCount, 0);
    assert.equal(scan.missingSampleCount, 0);
    assert.equal(scan.missingPlotCount, 0);
    assert.equal(scan.pendingPlotTranslation, null);
    assert.deepEqual(scan.pendingPlotTranslations, []);
    assert.equal(store.get('avlist_plot_translation_pending') ?? null, null);

    const videosMod = await import(jsRoot + 'pages/showcase/state-videos.js');
    const vids = {
        ...videosMod.stateVideos(),
        showFavoriteActresses: true,
        _fullVideosLoaded: false,
        _serverActressFilter: '',
        mode: 'list',
        async _ensureFullVideos() {
            throw new Error('must not fetch full videos during actress mode');
        },
        applyFilterAndSort() {},
        updatePagination() {},
        saveState() {},
    };
    await vids._sortWithFlip(() => {});
    await vids._animateFilter();
});

test('M7: task-keepalive ref-counts owners and avoids pagehide teardown for classic navigation', () => {
    const src = fs.readFileSync(
        path.resolve('app/src/main/python/web/static/js/shared/task-keepalive.js'),
        'utf8',
    );
    const listeners = {};
    const navs = [];
    const windowObj = {
        addEventListener: (name, fn) => {
            listeners[name] = fn;
        },
        location: {
            set href(val) {
                navs.push(val);
            },
        },
    };
    vm.runInNewContext(src, {
        window: windowObj,
        navigator: {userAgent: 'OpenAverMobile/1.0'},
    });

    assert.equal(listeners.pagehide, undefined);
    windowObj.__openaverTaskKeepAlive.start('job1');
    windowObj.__openaverTaskKeepAlive.start('job2');
    assert.deepEqual(navs, ['openaver-task://start']);
    windowObj.__openaverTaskKeepAlive.stop('job1');
    assert.deepEqual(navs, ['openaver-task://start']);
    windowObj.__openaverTaskKeepAlive.stop('job2');
    assert.deepEqual(navs, ['openaver-task://start', 'openaver-task://stop']);
});
