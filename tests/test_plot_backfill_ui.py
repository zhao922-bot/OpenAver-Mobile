import subprocess
from pathlib import Path


def test_element_picker_submits_only_chosen_sources_and_translation_requires_library_preview():
    script = r'''
const fs = require('node:fs');
const assert = require('node:assert/strict');
const stored = new Map();
global.localStorage = {
    getItem: key => stored.get(key) || null,
    setItem: (key, value) => stored.set(key, value),
    removeItem: key => stored.delete(key),
};
global.window = {t: key => key};
const text = fs.readFileSync('app/src/main/python/web/static/js/pages/scanner/state-batch.js', 'utf8')
    .replace(/^import .*;$/mg, '').replace(/export /g, '');
const make = new Function(text + ';return stateBatch;')();
const oldKey = 'avlist_plot_translation_pending';
const saved = JSON.stringify([{batch_id: 'a'.repeat(32), count: 1}]);
stored.set(oldKey, saved);
const vm = make();
const template = fs.readFileSync('app/src/main/python/web/templates/scanner.html', 'utf8');
assert.doesNotMatch(template, /pendingPlotTranslation|plot_flow\.pending/);
assert.equal(vm.pendingPlotTranslation, undefined);
const dialog = {open: false, showModal() {this.open = true}, close() {this.open = false}};
vm.$refs = {elementPicker: dialog};
vm.$nextTick = async () => {};
vm.config = {translate: {enabled: false}};
vm.isBusy = false;
vm.showToast = () => {};
const calls = [];
const ids = ['a'.repeat(32), 'b'.repeat(32)];
const catalog = {
    cover: [{id: 'cover-site', label: 'Cover site'}],
    plot: [{id: 'plot-site', label: 'Plot site'}],
    samples: [],
    tags: [{id: 'tag-site', label: 'Tag site'}],
};
global.fetch = async url => {
    assert.equal(url, '/api/gallery/backfill-elements/sources');
    return {ok: true, json: async () => ({success: true, sources: catalog})};
};
vm._runBackfillStream = async options => {
    calls.push(options);
    const batch = ids[calls.length - 1];
    return {type: 'done', summary: {success: 1, failed: 0, translation_batch: batch, translation_count: 1}};
};
(async () => {
    await vm.openElementPicker();
    assert.equal(dialog.open, true);
    assert.deepEqual(vm.elementSelection, {cover: '', plot: '', samples: '', tags: ''});
    vm.elementSelection.plot = 'cover-site';
    await vm.runElementBackfill();
    assert.equal(calls.length, 0);
    assert.equal(dialog.open, true);
    Object.assign(vm.elementSelection, {cover: 'cover-site', plot: 'plot-site'});
    await vm.runElementBackfill();
    assert.equal(dialog.open, false);
    assert.equal(calls.length, 1);
    assert.equal(calls[0].url, '/api/gallery/backfill-elements');
    assert.deepEqual(calls[0].body, {sources: {cover: 'cover-site', plot: 'plot-site'}});
    assert.equal(vm.libraryTranslationConfirmOpen, false);
    assert.equal(stored.get(oldKey), saved);

    catalog.cover = [];
    await vm.openElementPicker(vm.lastElementSources);
    assert.deepEqual(vm.elementSelection, {cover: '', plot: 'plot-site', samples: '', tags: ''});
    dialog.close();
    await vm.openElementPicker();
    assert.deepEqual(vm.elementSelection, {cover: '', plot: '', samples: '', tags: ''});
    vm.elementSelection.plot = 'plot-site';
    await vm.runElementBackfill();
    assert.equal(vm.libraryTranslationConfirmOpen, false);
    vm.config.translate.enabled = true;
    await vm.confirmLibraryTranslation();
    assert.equal(calls.length, 2);

    // Old server responses must not reinstate saved-batch controls.
    global.fetch = async (url) => {
        if (url === '/api/gallery/missing-check') {
            return {
                json: async () => ({
                    success: true,
                    data: {pending_plot_translations: [{batch_id: 'server-b2', count: 4}]},
                }),
            };
        }
        return {};
    };
    await vm.checkMissing();
    assert.equal(vm.pendingPlotTranslation, undefined);
    assert.equal(vm.libraryTranslationConfirmOpen, false);
    assert.equal(stored.get(oldKey), saved);

    const plan = {scope_id: 'c'.repeat(64), untranslated_plots: 5};
    global.fetch = async url => {
        assert.equal(url, '/api/gallery/plot-translation-preview');
        return {ok: true, json: async () => ({success: true, data: plan})};
    };
    await vm.previewLibraryTranslation('plot');
    assert.equal(vm.libraryTranslationConfirmOpen, true);
    assert.equal(calls.length, 2);
    vm.cancelLibraryTranslation();
    assert.equal(vm.libraryTranslationPreview, null);
    assert.equal(calls.length, 2);
    await vm.previewLibraryTranslation('plot');
    await vm.confirmLibraryTranslation();
    assert.equal(calls[2].url, '/api/gallery/translate-library-plots');
    assert.deepEqual(calls[2].body, {scope_id: plan.scope_id});
    assert.equal(calls[2].total, 5);
    assert.equal(stored.get(oldKey), saved);
    assert.equal(vm.libraryTranslationPreview, null);
    plan.untranslated_plots = 0;
    await vm.previewLibraryTranslation('plot');
    assert.equal(vm.libraryTranslationConfirmOpen, false);
    assert.equal(calls.length, 3);

    const titles = {scope_id: 't'.repeat(64), untranslated_titles: 2, matched_titles: 1,
        empty_titles: 1, multipart_titles: 1};
    vm.untranslatedTitleCount = 9;
    global.fetch = async url => {
        assert.equal(url, '/api/gallery/title-translation-preview');
        return {ok: true, json: async () => ({success: true, data: titles})};
    };
    await vm.previewLibraryTranslation('title');
    assert.equal(calls.length, 3);
    assert.equal(vm.libraryTranslationPreview.untranslated_titles, 2);
    assert.equal(vm.libraryTranslationPreview.kind, 'title');
    vm.cancelLibraryTranslation();
    await vm.confirmLibraryTranslation();
    assert.equal(calls.length, 3);
    await vm.previewLibraryTranslation('title');
    await vm.confirmLibraryTranslation();
    assert.equal(calls.length, 4);
    assert.equal(calls[3].url, '/api/gallery/backfill-titles');
    assert.deepEqual(calls[3].body, {scope_id: titles.scope_id});
    assert.equal(calls[3].total, 2);
    assert.equal(vm.libraryTranslationPreview, null);
})().catch(error => {console.error(error); process.exitCode = 1});
'''
    result = subprocess.run(
        ['node', '-e', script], cwd=Path(__file__).resolve().parents[1], capture_output=True, text=True,
    )
    assert result.returncode == 0, result.stdout + result.stderr
