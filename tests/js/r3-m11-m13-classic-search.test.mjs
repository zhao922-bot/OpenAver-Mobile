import assert from 'node:assert/strict';
import { register } from 'node:module';
import { test } from 'node:test';

const root = new URL('../../app/src/main/python/web/static/js/', import.meta.url).href;
register(`data:text/javascript,${encodeURIComponent(`
    export function resolve(name, context, next) {
        if (name.startsWith('@/search/')) name = ${JSON.stringify(root)} + 'pages/' + name.slice(2);
        if (name.startsWith('@/')) name = ${JSON.stringify(root)} + name.slice(2);
        return next(name, context);
    }
`)}`, import.meta.url);

globalThis.window = { t: key => key };
globalThis.document = { querySelector: () => null };

const { mergeState } = await import(root + 'shared/merge-state.js');
const { searchStateBase } = await import(root + 'pages/search/state/base.js');
const { searchStateResultCard } = await import(root + 'pages/search/state/result-card.js');
const { searchStateFileList } = await import(root + 'pages/search/state/file-list.js');
const { searchStateSearchFlow } = await import(root + 'pages/search/state/search-flow.js');
const { searchStateNavigation } = await import(root + 'pages/search/state/navigation.js');
const { searchStatePersistence } = await import(root + 'pages/search/state/persistence.js');

function deferred() {
    let resolve;
    const promise = new Promise(done => { resolve = done; });
    return { promise, resolve };
}

function response(data, status = 200) {
    return { ok: status < 400, status, json: async () => data };
}

function nextTurn() {
    return new Promise(resolve => setImmediate(resolve));
}

function file(number) {
    return {
        path: `D:/fixture/${number}.mp4`, number, searched: true,
        searchResults: [{ number }], user_tags: [],
    };
}

function search() {
    const storage = new Map();
    Object.defineProperty(globalThis, 'sessionStorage', {
        configurable: true,
        value: {
            getItem: key => storage.get(key) ?? null,
            setItem: (key, value) => storage.set(key, value),
            removeItem: key => storage.delete(key),
        },
    });
    const toasts = [];
    const events = [];
    const ticks = [];
    const watches = [];
    window.dispatchEvent = event => events.push(event);
    const state = mergeState(
        searchStateBase(), searchStateResultCard(), searchStateFileList(),
        searchStateSearchFlow(), searchStateNavigation(), searchStatePersistence(), {
            $refs: {},
            $nextTick: callback => ticks.push(callback),
            $watch: (key, callback) => watches.push({ key, callback }),
            showToast: (...args) => toasts.push(args),
            _resetCoverState() {},
            preloadImages() {},
        },
    );
    return { state, toasts, events, ticks, watches };
}

function selectFiles(state, ...files) {
    Object.assign(state, { listMode: 'file', pageState: 'result', fileList: files, searchResults: files[0].searchResults });
}

test('R3-M11 switching cached files clears the draft and invalidates deferred focus', async t => {
    const { state, ticks } = search();
    const a = file('FIX-001');
    const b = file('FIX-002');
    selectFiles(state, a, b);
    let focusCount = 0;
    state.$refs.tagInput = { focus: () => focusCount++ };
    const writes = [];
    t.mock.method(globalThis, 'fetch', async (url, options) => {
        if (options?.method === 'POST') {
            writes.push(JSON.parse(options.body));
            return response({ success: true, user_tags: ['beta'] });
        }
        assert.equal(url, `/api/user-tags?file_path=${encodeURIComponent(b.path)}`);
        return response({ user_tags: [] });
    });

    state.showAddTagInput();
    state.newTagValue = 'from A';
    await state.switchToFile(1);
    for (const callback of ticks.splice(0)) callback();
    assert.equal(focusCount, 0);
    assert.equal(state.addingTag, false);
    assert.equal(state.newTagValue, '');
    await state.confirmAddTag();
    assert.deepEqual(writes, []);

    state.showAddTagInput();
    state.newTagValue = ' beta ';
    await state.confirmAddTag();
    assert.deepEqual(writes, [{ file_path: b.path, add: ['beta'] }]);
    assert.deepEqual(a.user_tags, []);
    assert.deepEqual(b.user_tags, ['beta']);
});

test('R3-M11 candidate changes reset a draft and an unchanged file survives list reindexing', async t => {
    const { state, watches } = search();
    const a = file('FIX-001');
    const b = file('FIX-002');
    b.searchResults.push({ number: b.number, source: 'alternate' });
    selectFiles(state, a, b);
    state.setupAutoSave();
    const [watch, watchTagDraft] = watches.filter(entry => typeof entry.key === 'function');
    const fetch = t.mock.method(globalThis, 'fetch', async () => response({ user_tags: [] }));
    await state.switchToFile(1);
    state.showAddTagInput();
    state.newTagValue = 'draft for B';
    const beforeRemoval = watch.key();
    state.removeFile(0);
    assert.equal(watch.key(), beforeRemoval);
    assert.equal(state.newTagValue, 'draft for B');

    await state.navigate(1);
    assert.notEqual(watch.key(), beforeRemoval);
    watch.callback();
    assert.equal(state.addingTag, false);
    assert.equal(state.newTagValue, '');

    state.showAddTagInput();
    state.newTagValue = 'draft for replaced candidate';
    const beforeReplacement = watch.key();
    assert.equal(watchTagDraft.key(), true);
    b.searchResults[1] = { number: b.number, source: 'new' };
    assert.equal(watch.key(), beforeReplacement);
    assert.equal(watchTagDraft.key(), false);
    watchTagDraft.callback(false);
    assert.equal(state.newTagValue, '');

    state.showAddTagInput();
    state.newTagValue = 'confirmation before the watcher runs';
    b.searchResults[1] = { number: b.number, source: 'newer' };
    await state.confirmAddTag();
    assert.equal(fetch.mock.callCount(), 1, 'same-index candidate replacement cannot submit');
});

test('R3-M11 async writes update their original file and preserve a newer editor and saved tags', async t => {
    const { state, toasts } = search();
    const a = file('FIX-001');
    const b = file('FIX-002');
    a.user_tags = ['old'];
    b.user_tags = ['other'];
    selectFiles(state, a, b);
    const oldRead = deferred();
    const add = deferred();
    const remove = deferred();
    const writes = [];
    t.mock.method(globalThis, 'fetch', (url, options) => {
        if (options?.method === 'POST') {
            const body = JSON.parse(options.body);
            writes.push(body);
            return (body.add ? add : remove).promise;
        }
        const path = new URL(url, 'http://localhost').searchParams.get('file_path');
        return path === a.path ? oldRead.promise : Promise.resolve(response({ user_tags: ['other'] }));
    });

    const readPending = state.fetchUserTagsForCurrent();
    state.showAddTagInput();
    state.newTagValue = 'new';
    const addPending = state.confirmAddTag();
    const removePending = state.removeUserTag('old');
    assert.deepEqual(writes, [{ file_path: a.path, add: ['new'] }]);
    await state.switchToFile(1);
    state.showAddTagInput();
    state.newTagValue = 'B draft';
    add.resolve(response({ success: true, user_tags: ['old', 'new'], readonly_no_output: true }));
    await addPending;
    assert.deepEqual(writes.at(-1), { file_path: a.path, remove: ['old'] });
    remove.resolve(response({ success: true, user_tags: ['new'], nfo_write_blocked: true }));
    await removePending;
    oldRead.resolve(response({ user_tags: ['old'] }));
    await readPending;

    assert.deepEqual(a.user_tags, ['new']);
    assert.deepEqual(b.user_tags, ['other']);
    assert.equal(state.newTagValue, 'B draft');
    assert.equal(state.addingTag, true);
    assert.deepEqual(toasts, []);
    const saved = JSON.parse(sessionStorage.getItem(state.STATE_KEY));
    assert.deepEqual(saved.fileList.map(entry => entry.user_tags), [['new'], ['other']]);
    assert.equal(saved.currentFileIndex, 1);
    assert.ok(!Object.hasOwn(saved, 'newTagValue'));
    assert.ok(!Object.hasOwn(saved, 'addingTag'));
});

test('R3-M11 legacy file sessions hydrate tags and cloud or wishlist modes reject file drafts', async t => {
    const { state, toasts } = search();
    const legacy = file('FIX-001');
    delete legacy.user_tags;
    legacy.searchResults = [];
    legacy.blankCard = { number: legacy.number, _blank: true };
    sessionStorage.setItem(state.STATE_KEY, JSON.stringify({
        listMode: 'file', displayMode: 'grid', fileList: [legacy], addingTag: true, newTagValue: 'old draft',
    }));
    const fetch = t.mock.method(globalThis, 'fetch', async (_url, options) => options?.method === 'POST'
        ? response({ success: true, user_tags: ['read', 'saved'], nfo_write_blocked: true })
        : response({ user_tags: ['read'] }));
    state.restoreState();
    await nextTurn();
    assert.equal(state.displayMode, 'detail');
    assert.equal(state.addingTag, false);
    assert.deepEqual(state.currentUserTags(), ['read']);

    for (const mode of ['search', 'wishlist', null]) {
        state.listMode = 'file';
        state.showAddTagInput();
        state.newTagValue = 'stale';
        state.listMode = mode;
        await state.confirmAddTag();
        await state.removeUserTag('read');
        state.showAddTagInput();
        assert.equal(state.addingTag, false);
    }
    assert.equal(fetch.mock.callCount(), 1);
    state.listMode = 'file';
    state.showAddTagInput();
    state.newTagValue = 'saved';
    await state.confirmAddTag();
    assert.deepEqual(state.currentUserTags(), ['read', 'saved']);
    assert.deepEqual(toasts, [['search.error.tag_nfo_write_blocked', 'info']]);
});

function resultList(start, length) {
    return Array.from({ length }, (_, index) => ({ number: `fix-${start + index}` }));
}

function statusNumbers(path) {
    return new URL(path, 'http://localhost').searchParams.get('numbers').split(',');
}

for (const mode of ['keyword', 'maker']) {
    test(`R3-M13 ${mode} pagination hydrates every result with requests of at most 100 numbers`, async t => {
        const { state, events } = search();
        const first = resultList(1, 100);
        const next = [...resultList(101, 20), { number: 'fix-120' }, {}];
        Object.assign(state, {
            listMode: 'search', currentQuery: mode === 'keyword' ? 'fixture' : '',
            currentMode: mode, currentMaker: { key: 'maker', label: 'Example Maker' },
            searchResults: first, currentIndex: 98, currentOffset: 80,
            currentCursor: 'page-one', hasMoreResults: true,
        });
        const heldMembership = deferred();
        const localBatches = [];
        const membershipBatches = [];
        const requests = [];
        const playback = { path: 'D:/fixture/local.mp4', paths: ['D:/fixture/local.mp4'] };
        const membership = numbers => response(Object.fromEntries(numbers.map(number => [number, number === 'fix-101'])));
        t.mock.method(globalThis, 'fetch', async (url, options) => {
            if (url === '/api/wishlist/membership') {
                const { numbers } = JSON.parse(options.body);
                membershipBatches.push(numbers);
                assert.ok(numbers.length <= 100);
                return membershipBatches.length === 1 ? heldMembership.promise : membership(numbers);
            }
            if (url.startsWith('/api/search/local-status?')) {
                const numbers = statusNumbers(url);
                localBatches.push(numbers);
                assert.ok(numbers.length <= 100);
                return response(Object.fromEntries(numbers.map(number => [number.toUpperCase(), { exists: true, playback }])));
            }
            requests.push(new URL(url, 'http://localhost').searchParams);
            return response({ success: true, data: next, cursor: 'page-two', has_more: false });
        });

        assert.deepEqual(await state.loadMore('grid'), { loadedCount: next.length, oldLength: 100 });
        await nextTurn();
        assert.equal(state.currentIndex, 98);
        assert.equal(state.currentCursor, 'page-two');
        assert.equal(state.hasMoreResults, false);
        assert.equal(state.isLoadingMore, false);
        assert.equal(state.currentOffset, mode === 'maker' ? 110 : 100);
        assert.equal(requests[0].get('offset'), String(state.currentOffset));
        assert.equal(requests[0].get('cursor'), 'page-one');
        assert.equal(requests[0].get(mode === 'maker' ? 'maker_key' : 'q'), mode === 'maker' ? 'maker' : 'fixture');
        assert.deepEqual(localBatches.map(batch => batch.length), [100, 20]);
        assert.deepEqual(membershipBatches, localBatches);
        assert.deepEqual(state.searchResults[0]._localStatus.playback, playback);
        assert.equal(state.searchResults[100]._wishlisted, true);
        assert.equal(state.searchResults.at(-2)._localStatus.exists, true);
        assert.equal(new Set(events.flatMap(event => event.detail.numbers)).size, 120);
        heldMembership.resolve(membership(membershipBatches[0]));
        await nextTurn();
        assert.equal(state.searchResults[0]._wishlisted, false);
    });
}

test('R3-M13 older status responses cannot overwrite fresher playback or broadcast stale matches', async t => {
    const { state, events } = search();
    const results = resultList(1, 1);
    Object.assign(state, { listMode: 'search', searchResults: results });
    const oldStatus = deferred();
    const oldMembership = deferred();
    const staleGeneration = deferred();
    let localCount = 0;
    let membershipCount = 0;
    t.mock.method(globalThis, 'fetch', async url => {
        if (url === '/api/wishlist/membership') {
            return ++membershipCount === 1 ? oldMembership.promise : response({ 'fix-1': false });
        }
        switch (++localCount) {
            case 1: return oldStatus.promise;
            case 2: return response({ 'fix-1': { exists: true, playback: { path: 'new.mp4' } } });
            default: return staleGeneration.promise;
        }
    });
    const older = state.checkLocalStatus(results);
    await state.checkLocalStatus(results);
    oldStatus.resolve(response({ 'fix-1': { exists: false } }));
    oldMembership.resolve(response({ 'fix-1': true }));
    await older;
    assert.equal(results[0]._localStatus.playback.path, 'new.mp4');
    assert.equal(results[0]._wishlisted, false);

    const replaced = state.checkLocalStatus(results);
    state.clearAll();
    staleGeneration.resolve(response({ 'fix-1': { exists: true, playback: { path: 'stale.mp4' } } }));
    await replaced;
    assert.equal(results[0]._localStatus.playback.path, 'new.mp4');
    assert.deepEqual(events.map(event => event.detail.numbers), [['fix-1']]);
});

for (const failedLookup of ['playback', 'membership']) {
    test(`R3-M13 pagination preserves the first page's pending ${failedLookup} reply after a newer failure`, async t => {
        const { state, events } = search();
        const [first] = resultList(1, 1);
        const next = resultList(2, 1);
        const oldStatus = deferred();
        const oldMembership = deferred();
        Object.assign(state, {
            listMode: 'search', currentQuery: 'fixture', currentMode: 'keyword',
            searchResults: [first], hasMoreResults: true,
        });
        t.mock.method(console, 'warn', () => {});
        t.mock.method(globalThis, 'fetch', async (url, options) => {
            if (url.startsWith('/api/search?')) return response({ success: true, data: next, has_more: false });
            const membership = url === '/api/wishlist/membership';
            const numbers = membership ? JSON.parse(options.body).numbers : statusNumbers(url);
            if (numbers.length === 1) return (membership ? oldMembership : oldStatus).promise;
            assert.deepEqual(numbers, ['fix-1', 'fix-2']);
            if ((membership ? 'membership' : 'playback') === failedLookup) return response({}, 503);
            return response(Object.fromEntries(numbers.map(number => [number, membership ? false : { exists: false }])));
        });

        const initial = state.checkLocalStatus(state.searchResults);
        assert.deepEqual(await state.loadMore('grid'), { loadedCount: 1, oldLength: 1 });
        await nextTurn();
        assert.equal(first._localStatus?.exists, failedLookup === 'playback' ? undefined : false);
        assert.equal(first._wishlisted, failedLookup === 'membership' ? undefined : false);

        oldStatus.resolve(response({ 'FIX-1': { exists: true, playback: { path: 'older.mp4' } } }));
        oldMembership.resolve(response({ 'fix-1': true }));
        await initial;
        assert.equal(first._localStatus?.playback?.path, failedLookup === 'playback' ? 'older.mp4' : undefined);
        assert.equal(first._localStatus?.exists, failedLookup === 'playback');
        assert.equal(first._wishlisted, failedLookup === 'membership');
        assert.deepEqual(events.map(event => event.detail.numbers), failedLookup === 'playback' ? [['fix-1']] : []);
    });
}

test('R3-M13 a failed batch retains earlier badges and leaves other batches independent', async t => {
    const { state, events } = search();
    const results = resultList(1, 101);
    results[0]._localStatus = { exists: true, playback: { path: 'existing.mp4' } };
    Object.assign(state, { listMode: 'search', searchResults: results });
    t.mock.method(console, 'warn', () => {});
    t.mock.method(globalThis, 'fetch', async (url, options) => {
        if (url === '/api/wishlist/membership') {
            const { numbers } = JSON.parse(options.body);
            return response(Object.fromEntries(numbers.map(number => [number, true])));
        }
        return statusNumbers(url).length === 100
            ? response({}, 503)
            : response({ 'fix-101': { exists: true, playback: { path: 'tail.mp4' } } });
    });
    await state.checkLocalStatus(results);
    assert.equal(results[0]._localStatus.playback.path, 'existing.mp4');
    assert.equal(results[0]._wishlisted, true);
    assert.equal(results[100]._localStatus.playback.path, 'tail.mp4');
    assert.deepEqual(events.map(event => event.detail.numbers), [['fix-101']]);
});

test('R3-M13 cancelled pagination cannot clear a newer request spinner or cursor', async t => {
    const { state } = search();
    const first = deferred();
    const second = deferred();
    const signals = [];
    t.mock.method(globalThis, 'fetch', async (url, options) => {
        if (url.startsWith('/api/search?')) {
            signals.push(options.signal);
            return (signals.length === 1 ? first : second).promise;
        }
        return response({});
    });
    Object.assign(state, { listMode: 'search', currentQuery: 'old', currentCursor: 'old-cursor', hasMoreResults: true });
    const old = state.loadMore();
    state.clearAll();
    assert.equal(signals[0].aborted, true);
    Object.assign(state, { listMode: 'search', currentQuery: 'active', currentCursor: 'active-cursor', hasMoreResults: true });
    const current = state.loadMore();
    first.resolve(response({ success: true, data: resultList(900, 1), cursor: 'stale', has_more: false }));
    assert.equal(await old, null);
    assert.equal(state.isLoadingMore, true);
    assert.equal(state.currentCursor, 'active-cursor');
    second.resolve(response({ success: true, data: resultList(1, 1), cursor: 'next', has_more: false }));
    assert.deepEqual(await current, { loadedCount: 1, oldLength: 0 });
    assert.equal(state.isLoadingMore, false);
    assert.equal(state.currentCursor, 'next');
    assert.deepEqual(state.searchResults.map(item => item.number), ['fix-1']);
});
