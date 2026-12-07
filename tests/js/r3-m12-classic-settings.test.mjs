import assert from 'node:assert/strict';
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

globalThis.window = { __locale: 'en', t: key => key, location: { href: '/settings' } };
globalThis.location = { reload() {} };
Object.defineProperty(globalThis, 'localStorage', { configurable: true, value: { getItem: () => null } });
globalThis.document = { documentElement: { getAttribute: () => 'light' } };

const { mergeState } = await import(root + 'shared/merge-state.js');
const { stateConfig } = await import(root + 'pages/settings/state-config.js');
const { stateUI } = await import(root + 'pages/settings/state-ui.js');

function deferred() {
    let resolve;
    const promise = new Promise(done => { resolve = done; });
    return { promise, resolve };
}

function response(data, status = 200) {
    return { ok: status < 400, status, json: async () => data };
}

const success = () => response({ success: true });
const nextTurn = () => new Promise(resolve => setImmediate(resolve));

function settings() {
    const toasts = [];
    const state = mergeState(stateConfig(), stateUI(), {
        _configLoading: false,
        openaiUseCustomModel: false,
        showToast: (...args) => toasts.push(args),
    });
    state.addFolderLayer();
    state.form.folderLayerList[0].value = '{num}';
    state.sources = [
        { id: 'dmm', type: 'builtin', display_name: 'DMM', enabled: true, config: { match: { priority: 1 } } },
        { id: 'avsox', type: 'builtin', display_name: 'AVSOX', enabled: true },
    ];
    state.savedSources = structuredClone(state._sourceSnapshot());
    state.savedState = structuredClone(state.form);
    return { state, toasts };
}

function backend() {
    return {
        scraper: { strm_path_mappings: {} },
        search: {},
        translate: { enabled: false, provider: 'ollama' },
        gallery: { directories: [{ path: '/fixture/library' }] },
        general: { server_mode: true },
        showcase: { display: { presentation: 'list', columns: 3, items_per_page: 45 } },
        thumbnail_cache_enabled: true,
        focal_device: { disabled: false, sample_count: 10 },
        metatube: { enabled: true, url: 'http://fixture.test', status: 'configured' },
    };
}

function trackRequests(t, handle) {
    const calls = [];
    t.mock.method(globalThis, 'fetch', (url, options) => {
        const call = { url, method: options?.method ?? 'GET', body: options?.body && JSON.parse(options.body) };
        calls.push(call);
        return Promise.resolve(handle(call));
    });
    return calls;
}

test('R3-M12 saves the click-time form, source order and preferences across every await', async t => {
    const { state, toasts } = settings();
    const get = deferred();
    const put = deferred();
    const focal = deferred();
    const display = deferred();
    const persisted = backend();
    state.savedMetatubeEnabled = true;
    state.metatubeConnected = true;
    state.formatVariables = [{ name: '{suffix}', folder_ok: false }];
    Object.assign(state.form, {
        maxTitleLength: 90, focalAutoEnabled: false, thumbnailCacheEnabled: false,
        browsePresentation: 'cover', browseColumns: 5, browsePerPage: 90,
        externalManager: 'kodi', strmRules: [{ local: '/media', remote: '/play' }],
        coverBadgeItems: { sample: ['submitted'] },
        aiTagsEnabled: true, aiTagsProvider: 'ollama', aiTagsModel: 'submitted-model',
    });
    state.form.folderLayerList[0].value = '{maker}{suffix}';
    state.sources[0].enabled = false;
    state.sources.reverse();
    state.openaiUseCustomModel = true;
    const calls = trackRequests(t, ({ url, method }) => {
        if (url === '/api/config') return (method === 'GET' ? get : put).promise;
        if (url === '/api/config/focal-device/disabled') return focal.promise;
        if (url === '/api/config/showcase-display') return display.promise;
        if (url.endsWith('?dry_run=true')) return response({ success: true, count: 2 });
        return success();
    });

    const save = state.saveConfig();
    assert.equal(state.saveButtonDisabled, true);
    assert.equal(await state.saveConfig(), false, 'the same settings component serializes saves');
    Object.assign(state.form, {
        maxTitleLength: 100, focalAutoEnabled: true, thumbnailCacheEnabled: true,
        aiTagsEnabled: false, aiTagsProvider: 'openai', aiTagsModel: 'next-model',
    });
    state.form.folderLayerList[0].value = '{actor}';
    state.form.coverBadgeItems.sample.push('later');
    state.sources[1].config.match.priority = 2;
    state.sources[1].enabled = true;
    state.sources.reverse();
    state.openaiUseCustomModel = false;
    state.metatubeEnabled = true;
    get.resolve(response({ success: true, data: persisted }));
    await nextTurn();

    const config = calls.find(call => call.url === '/api/config' && call.method === 'PUT').body;
    assert.equal(config.scraper.max_title_length, 90);
    assert.deepEqual(config.scraper.folder_layers, ['{maker}']);
    assert.equal(config.scraper.folder_format, '{maker}');
    assert.deepEqual(config.gallery.cover_badges.items, { sample: ['submitted'] });
    assert.deepEqual(config.sources.map(source => [source.id, source.enabled, source.order]),
        [['avsox', true, 0], ['dmm', false, 1]]);
    assert.equal(config.sources[1].config.match.priority, 1);
    assert.equal(config.search.uncensored_mode_enabled, true);
    assert.equal(config.translate.openai.use_custom_model, true);
    assert.equal(config.ai_services.tags.enabled, true);
    assert.equal(config.ai_services.tags.provider, 'ollama');
    assert.equal(config.ai_services.tags.model, 'submitted-model');
    assert.equal(config.thumbnail_cache_enabled, false);
    assert.equal(config.metatube.enabled, false);
    assert.equal(config.metatube.url, 'http://fixture.test');
    assert.equal(config.general.server_mode, true);
    assert.deepEqual(config.gallery.directories, [{ path: '/fixture/library' }]);
    assert.deepEqual(config.showcase.display, { presentation: 'list', columns: 3, items_per_page: 45 });
    assert.equal(calls.some(call => call.url === '/api/config/focal-device/disabled'), false);

    state.form.externalManager = 'off';
    state.form.strmRules[0].remote = '/later';
    state.form.browsePerPage = 120;
    put.resolve(success());
    await nextTurn();
    assert.deepEqual(calls.find(call => call.url === '/api/config/focal-device/disabled').body, { value: true });
    assert.equal(state.savedState.maxTitleLength, 90);
    assert.equal(state.savedState.focalAutoEnabled, true);
    state.form.browsePresentation = 'table';
    focal.resolve(success());
    await nextTurn();
    const preferences = calls.find(call => call.url === '/api/config/showcase-display').body;
    assert.deepEqual(preferences, { presentation: 'cover', columns: 5, items_per_page: 90 });
    state.form.browseColumns = 3;
    display.resolve(success());
    assert.equal(await save, true);

    assert.equal(state.savedState.maxTitleLength, 90);
    assert.equal(state.form.maxTitleLength, 100);
    assert.equal(state.savedState.folderLayerList[0].value, '{maker}');
    assert.equal(state.form.folderLayerList[0].value, '{actor}');
    assert.equal(state.savedState.browseColumns, 5);
    assert.equal(state.savedState.browsePerPage, 90);
    assert.equal(state.savedState.focalAutoEnabled, false);
    assert.equal(state.form.focalAutoEnabled, true);
    assert.equal(state.form.browsePresentation, 'table');
    assert.equal(state.savedMetatubeEnabled, false);
    assert.equal(state.savedOpenaiUseCustomModel, true);
    assert.equal(state.savedState.aiTagsModel, 'submitted-model');
    assert.equal(state.form.aiTagsModel, 'next-model');
    assert.deepEqual(state.savedSources, config.sources);
    assert.equal(state.saveStatusText, 'settings.save_bar.unsaved');
    assert.equal(state.saveButtonDisabled, false);
    assert.equal(state.rewriteStrmConfirmOpen, true);
    assert.equal(state.pendingRewriteCount, 2);
    assert.ok(calls.some(call => call.url === '/api/gallery/thumb/clear'));
    assert.ok(calls.some(call => call.url === '/api/settings/metatube/disconnect'));
    assert.deepEqual(toasts, [['settings.toast.config_saved', 'success']]);
});

test('R3-M12 rejected config leaves the focal draft unsaved and skips post-commit writes', async t => {
    const { state, toasts } = settings();
    const put = deferred();
    state.form.focalAutoEnabled = false;
    state.form.nfoTitleFormat = '{invalid}';
    state.form.thumbnailCacheEnabled = false;
    state.form.browseColumns = 5;
    const calls = trackRequests(t, ({ url, method }) => {
        if (url === '/api/config') return method === 'GET' ? response({ success: true, data: backend() }) : put.promise;
        return success();
    });

    const save = state.saveConfig();
    await nextTurn();
    state.form.maxTitleLength = 101;
    put.resolve(response({ success: false, reason: 'nfo_title_format_invalid', error: 'invalid fixture title' }));
    assert.equal(await save, false);
    assert.deepEqual(calls.map(call => [call.method, call.url]), [['GET', '/api/config'], ['PUT', '/api/config']]);
    assert.equal(state.savedState.nfoTitleFormat, '[{num}]{title}');
    assert.equal(state.savedState.focalAutoEnabled, true);
    assert.equal(state.form.focalAutoEnabled, false);
    assert.equal(state.form.maxTitleLength, 101);
    assert.equal(state.saveButtonDisabled, false);
    assert.deepEqual(toasts, [['invalid fixture title', 'warning']]);
});

test('R3-M12 unrelated save preserves an automatic focal disable and a later explicit toggle', async t => {
    const { state } = settings();
    const put = deferred();
    const persisted = backend();
    Object.assign(persisted.focal_device, { disabled: true, set_by_user: false, consecutive_timeout_count: 2 });
    const automaticState = structuredClone(persisted.focal_device);
    let fullSaves = 0;
    const calls = trackRequests(t, ({ url, method, body }) => {
        if (url === '/api/config' && method === 'GET') return response({ success: true, data: structuredClone(persisted) });
        if (url === '/api/config' && ++fullSaves === 1) return put.promise;
        if (url === '/api/config/focal-device/disabled') {
            Object.assign(persisted.focal_device, { disabled: body.value, set_by_user: true });
        }
        return success();
    });

    state.form.maxTitleLength = 90;
    const save = state.saveConfig();
    await nextTurn();
    state.form.focalAutoEnabled = false;
    put.resolve(success());
    assert.equal(await save, true);
    assert.equal(calls.some(call => call.url === '/api/config/focal-device/disabled'), false);
    assert.deepEqual(persisted.focal_device, automaticState);
    assert.equal(state.savedState.focalAutoEnabled, true);
    assert.equal(state.isDirty, true);

    assert.equal(await state.saveConfig(), true);
    const focalCalls = calls.filter(call => call.url === '/api/config/focal-device/disabled');
    assert.deepEqual(focalCalls.map(call => call.body), [{ value: true }]);
    assert.equal(persisted.focal_device.set_by_user, true);
    assert.equal(state.savedState.focalAutoEnabled, false);
    assert.equal(state.isDirty, false);
});

test('R3-M12 failed focal PUT acknowledges the main config and display preferences', async t => {
    const { state, toasts } = settings();
    let focalAttempts = 0;
    Object.assign(state.form, { maxTitleLength: 90, focalAutoEnabled: false, browsePerPage: 120 });
    t.mock.method(console, 'warn', () => {});
    const calls = trackRequests(t, ({ url, method }) => {
        if (url === '/api/config' && method === 'GET') return response({ success: true, data: backend() });
        if (url === '/api/config/focal-device/disabled' && ++focalAttempts === 1) return response({ success: false }, 503);
        return success();
    });

    assert.equal(await state.saveConfig(), false);
    assert.equal(state.savedState.maxTitleLength, 90);
    assert.equal(state.savedState.browsePerPage, 120);
    assert.equal(state.savedState.focalAutoEnabled, true);
    assert.equal(state.form.focalAutoEnabled, false);
    assert.equal(state.saveButtonDisabled, false);
    assert.deepEqual(toasts, [['settings.scraper.focal_toggle_failed', 'error']]);

    assert.equal(await state.saveConfig(), true);
    assert.equal(state.savedState.focalAutoEnabled, false);
    assert.equal(state.isDirty, false);
    assert.equal(focalAttempts, 2);
    assert.equal(calls.filter(call => call.url === '/api/config/showcase-display').length, 1);
});

test('R3-M12 display failure acknowledges the committed config and focal preference', async t => {
    const { state, toasts } = settings();
    let persisted = backend();
    let displayAttempts = 0;
    Object.assign(state.form, { maxTitleLength: 90, browsePerPage: 120, thumbnailCacheEnabled: false, focalAutoEnabled: false });
    const calls = trackRequests(t, ({ url, method, body }) => {
        if (url === '/api/config') {
            if (method === 'GET') return response({ success: true, data: structuredClone(persisted) });
            persisted = body;
        }
        if (url === '/api/config/focal-device/disabled') persisted.focal_device.disabled = body.value;
        if (url === '/api/config/showcase-display' && ++displayAttempts === 1) return response({}, 503);
        return success();
    });

    assert.equal(await state.saveConfig(), false);
    assert.equal(persisted.scraper.max_title_length, 90);
    assert.equal(state.savedState.maxTitleLength, 90);
    assert.equal(state.savedState.focalAutoEnabled, false);
    assert.equal(state.savedState.browsePerPage, 45);
    assert.equal(state.form.browsePerPage, 120);
    assert.equal(state.saveButtonDisabled, false);
    assert.deepEqual(toasts, [['settings.toast.save_failed', 'error']]);
    state.form.browsePerPage = 90;
    assert.equal(await state.saveConfig(), true);
    assert.equal(state.savedState.browsePerPage, 90);
    assert.equal(state.isDirty, false);
    assert.equal(calls.filter(call => call.url === '/api/gallery/thumb/clear').length, 1);
    assert.equal(calls.filter(call => call.url === '/api/config/focal-device/disabled').length, 1);
    assert.deepEqual(calls.filter(call => call.url === '/api/config/showcase-display').map(call => call.body.items_per_page), [120, 90]);
});

test('R3-M12 normalizes only the submitted layers and retains independent nested baselines', async t => {
    const { state } = settings();
    const config = backend();
    config.scraper = { create_folder: true, filename_format: '{num}', folder_layers: ['{num}'], video_extensions: ['.mp4'] };
    config.sources = [{ id: 'dmm', type: 'builtin', enabled: true, display_name_key: 'DMM', config: { options: ['a'] } }];
    trackRequests(t, ({ url, method }) => {
        if (url === '/api/config' && method === 'GET') return response({ success: true, data: structuredClone(config) });
        if (url === '/api/config/format-variables') return response({ variables: [{ name: '{suffix}', folder_ok: false }] });
        return success();
    });
    await state.loadConfig();
    assert.equal(state.isDirty, false);
    state.sources[0].config.options.push('b');
    assert.equal(state.isDirty, true);
    state.form.folderLayerList[0].value = '{suffix}';
    assert.equal(await state.saveConfig(), true);
    assert.equal(state.form.folderLayerList[0].value, '{num}');
    assert.equal(state.isDirty, false);
    state.form.folderLayerList[0].value = '{maker}';
    state.sources[0].config.options.push('c');
    assert.equal(state.savedState.folderLayerList[0].value, '{num}');
    assert.deepEqual(state.savedSources[0].config.options, ['a', 'b']);
    assert.equal(state.isDirty, true);
});

test('R3-M12 appearance reload waits for a clean form and checks again when the timer fires', async t => {
    const { state } = settings();
    const firstPut = deferred();
    const timers = [];
    let saves = 0;
    const reload = t.mock.method(location, 'reload', () => {});
    t.mock.method(globalThis, 'setTimeout', callback => timers.push(callback));
    trackRequests(t, ({ url, method }) => {
        if (url === '/api/config') {
            if (method === 'GET') return response({ success: true, data: backend() });
            if (++saves === 1) return firstPut.promise;
        }
        return success();
    });
    state.form.locale = 'ja';
    const save = state.saveConfig();
    await nextTurn();
    state.form.maxTitleLength = 90;
    firstPut.resolve(success());
    assert.equal(await save, true);
    assert.equal(timers.length, 0);
    assert.equal(await state.saveConfig(), true);
    assert.equal(timers.length, 1);
    state.form.maxTitleLength = 100;
    timers.shift()();
    assert.equal(reload.mock.callCount(), 0);
    assert.equal(await state.saveConfig(), true);
    timers.shift()();
    assert.equal(reload.mock.callCount(), 1);
});

test('R3-M12 save-and-leave waits until edits made in flight are saved', async t => {
    const { state } = settings();
    const put = deferred();
    let saves = 0;
    window.location.href = '/settings';
    state.pendingNavigationUrl = '/search';
    state.dirtyCheckModalOpen = true;
    state.form.maxTitleLength = 90;
    trackRequests(t, ({ url, method }) => {
        if (url === '/api/config' && method === 'GET') return response({ success: true, data: backend() });
        return ++saves === 1 ? put.promise : success();
    });
    const leave = state.dirtyCheckSave();
    await nextTurn();
    state.form.maxTitleLength = 100;
    put.resolve(success());
    await leave;
    assert.equal(window.location.href, '/settings');
    assert.equal(state.dirtyCheckModalOpen, true);
    await state.dirtyCheckSave();
    assert.equal(window.location.href, '/search');
    assert.equal(state.dirtyCheckModalOpen, false);
});
