import { copyText } from '@/shared/clipboard.js';

/** TASK-147b-T3 / CD-147b-5：四項判準——真的補到 NFO／封面／欄位／劇照才算成功。
 * 與 core/enrich_contract.py 的 did_enrich_something() 同一判準；改一邊必須改另一邊。
 *
 * ⚠️ 後端多一道 mode 閘（web/routers/scraper.py:1051／1162 的
 * `request.mode != "fill_missing" or did_enrich_something(...)`），這裡沒有——
 * 因為今天唯一的呼叫端只送 fill_missing（本檔 :115）。**若日後多出一個送
 * refresh_full 的呼叫端，兩邊會再次分家**（toast 與完成摘要各說一套數字，
 * 正是 147b 修掉的那個病），屆時這裡也要補上同一道 mode 判斷。 */
export function didEnrichSomething(event) {
    return event.success && (event.nfo_written || event.cover_written
        || (event.fields_filled?.length > 0) || event.extrafanart_written > 0);
}

const SEC_NO_NFO = 1;
const SEC_COVER_ONLY = 10;

export function estimateEnrichMinutes(noNfoCount, coverOnlyCount) {
    return Math.ceil((noNfoCount * SEC_NO_NFO + coverOnlyCount * SEC_COVER_ONLY) / 60);
}

export function stateBatch() {
    let pendingPlotTranslations = [];
    try {
        let saved = JSON.parse(localStorage.getItem('avlist_plot_translation_pending') || 'null');
        if (saved && !Array.isArray(saved)) saved = [saved];
        pendingPlotTranslations = (saved || []).filter(b=>/^[0-9a-f]{32}$/.test(b?.batch_id || '') && b.count > 0);
    } catch { /* A damaged local draft must not block the scanner. */ }
    return {
        pendingPlotTranslation: pendingPlotTranslations[0] || null,
        pendingPlotTranslations,
        plotTranslationConfirmOpen: false,
        libraryPlotPreview: null,
        loadingLibraryPlots: false,
        lastPlotWasLibrary: false,
        // ===== T10: Missing NFO/Cover Enrich =====
        missingPillVisible: false,
        missingBothCount: 0,
        missingNfoCount: 0,
        missingCoverCount: 0,
        pendingEnrichItems: [],
        missingCoverItems: [],
        missingItems: [],           // [{file_path, number}]
        missingEnrichOffset: 0,     // batch offset
        missingEnrichSuccess: 0,
        missingEnrichFailed: 0,
        _enrichFailedItems: [],
        resumePillVisible: false,
        missingConfirmModalOpen: false,   // TASK-13: 大批量補完 confirm dialog 開關
        _enrichAbortController: null,

        // ===== Missing-only backfill queues =====
        untranslatedTitleCount: 0,
        missingSampleCount: 0,
        missingPlotCount: 0,
        untranslatedTitleItems: [],
        missingSampleItems: [],
        missingPlotItems: [],
        _backfillAbortController: null,
        _missingCheckRequestId: 0,

        // ===== r23: Preview-first filename normalization =====
        renamePreviewOpen: false,
        renamePreviewLoading: false,
        renameExecuting: false,
        renamePlan: null,
        renamePreviewMode: 'combined',
        renameSource: '',
        renamePreviewPage: 1,

        maintenanceSourceModalOpen: false,
        maintenanceSourceLoading: false,
        maintenanceSourceAction: '',
        nfoUpdateSource: '',
        missingEnrichSource: '',
        elementOptions: {},
        elementSelection: {},
        elementSourcesLoading: false,
        lastElementSources: {},

        async openElementPicker(previous = {}) {
            if (this.isBusy || this.elementSourcesLoading) return;
            this.elementOptions = {};
            this.elementSelection = {cover: '', plot: '', samples: '', tags: ''};
            this.elementSourcesLoading = true;
            const dialog = this.$refs.elementPicker;
            dialog.showModal();
            try {
                const response = await fetch('/api/gallery/backfill-elements/sources');
                if (!response.ok) throw new Error(`HTTP ${response.status}`);
                const result = await response.json();
                if (!result.success || !result.sources) throw new Error('sources');
                this.elementOptions = result.sources;
                await this.$nextTick();
                for (const [field, id] of Object.entries(previous)) {
                    if (this.elementOptions[field]?.some(option => option.id === id)) {
                        this.elementSelection[field] = id;
                    }
                }
            } catch {
                if (dialog.open) {
                    dialog.close();
                    this.showToast(window.t('scanner.sources.load_failed'), 'error');
                }
            } finally {
                this.elementSourcesLoading = false;
            }
        },

        get selectedElementSources() {
            return Object.fromEntries(Object.entries(this.elementSelection).filter(([field, id]) =>
                id && this.elementOptions[field]?.some(option => option.id === id)
            ));
        },

        get maintenanceSourceTitle() {
            const keys = {
                nfo: 'scanner.stats.nfo_update_title',
                rename: 'scanner.rename.source_row_title',
                enrich: 'scanner.elements.create_nfos',
                resume: 'scanner.stats.missing_resume_btn',
            };
            return window.t(keys[this.maintenanceSourceAction] || 'scanner.sources.title');
        },

        async openMaintenanceSourcePicker(action) {
            if (this.isBusy || this.maintenanceSourceLoading) return;
            this.maintenanceSourceAction = action;
            this.maintenanceSourceModalOpen = true;
            this.maintenanceSourceLoading = true;
            try {
                const response = await fetch('/api/config');
                const result = await response.json();
                if (!response.ok || !result.success) throw new Error('config');
                // Refresh only the source list; unsaved scan directories stay intact.
                this.config.sources = result.data.sources || [];
            } catch {
                this.closeMaintenanceSourcePicker();
                this.showToast(window.t('scanner.sources.load_failed'), 'error');
            } finally {
                this.maintenanceSourceLoading = false;
            }
        },

        closeMaintenanceSourcePicker() {
            this.maintenanceSourceModalOpen = false;
            this.maintenanceSourceAction = '';
        },

        async chooseMaintenanceSource(sourceId) {
            if (!this.maintenanceSourceModalOpen || this.maintenanceSourceLoading || this.isBusy) return;
            const source = this.maintenanceSourceOptions.find(item => item.id === sourceId);
            if (!source || source.disabled) return;
            const action = this.maintenanceSourceAction;
            this.closeMaintenanceSourcePicker();
            switch (action) {
                case 'nfo':
                    this.nfoUpdateSource = sourceId;
                    this.openNfoUpdateConfirm();
                    break;
                case 'rename':
                    this.renameSource = sourceId;
                    await this.previewRenamePlan();
                    break;
                case 'enrich':
                case 'resume':
                    this.missingEnrichSource = sourceId;
                    if (action === 'resume') this.resumeMissingEnrich();
                    else await this.runMissingEnrich();
                    break;
            }
        },

        // ===== TASK-94-T3: Scanner Enrich Fly 進度卡 + badge =====
        currentCard: null,          // {number, status, source, reason, coverSrc} | null
        enrichBadgeCount: 0,
        // ===== TASK-94-T8: 兩格待命位 + 延後飛 =====
        onDeckCard: null,           // {number, coverSrc} | null — 左待命格停駐的前一片命中封面
        _onDeckParkedAt: 0,         // TASK-94 Codex P1：onDeckCard park 時的 performance.now()，供最後一片 flush dwell 判斷
        _flushTimer: null,          // TASK-94 Codex P1：最後一片補足 dwell 的 setTimeout handle（cleanup/run-start 清）

        // ===== T10: Missing Pill Computed =====
        // TASK-155b-T4: numberDrilldown items／payload（both→nfo→cover）
        get missingBothDrilldownItems() {
            return this.missingItems.filter(i => i.category === 'both').map(i => ({
                    number: i.number,
                    path: i.file_path,
                    note: window.t('scanner.stats.missing_both_tag'),
                }));
        },
        get missingNfoDrilldownItems() {
            return this.missingItems.filter(i => i.category === 'nfo').map(i => ({
                    number: i.number,
                    path: i.file_path,
                    note: window.t('scanner.stats.missing_nfo_tag'),
                }));
        },
        get missingCoverDrilldownItems() {
            return this.missingCoverItems.map(i => ({
                    number: i.number,
                    path: i.file_path,
                    note: window.t('scanner.stats.missing_cover_tag'),
                }));
        },
        get missingBothDrilldownPayload() {
            return { title: window.t('scanner.stats.missing_both_prefix'), items: this.missingBothDrilldownItems, footnote: window.t('scanner.stats.missing_list_footnote') };
        },
        get missingNfoDrilldownPayload() {
            return { title: window.t('scanner.stats.missing_nfo_prefix'), items: this.missingNfoDrilldownItems, footnote: window.t('scanner.stats.missing_list_footnote') };
        },
        get missingCoverDrilldownPayload() {
            return { title: window.t('scanner.stats.missing_cover_prefix'), items: this.missingCoverDrilldownItems, footnote: window.t('scanner.stats.missing_list_footnote') };
        },
        get missingEstimateMinutes() {
            return estimateEnrichMinutes(
                this.missingItems.length, 0,
            );
        },

        get titleBackfillDrilldownItems() {
            return this.untranslatedTitleItems.map(item => ({
                number: item.number || item.title || '',
                path: item.file_path,
                note: item.title || '',
            }));
        },

        get titleBackfillDrilldownPayload() {
            return {
                title: window.t('scanner.stats.title_backfill_prefix'),
                items: this.titleBackfillDrilldownItems,
                footnote: window.t('scanner.stats.title_backfill_drilldown_note'),
            };
        },

        get sampleBackfillDrilldownItems() {
            return this.missingSampleItems.map(item => ({
                number: item.number || item.title || '',
                path: item.file_path,
                note: item.title || '',
            }));
        },

        get sampleBackfillDrilldownPayload() {
            return {
                title: window.t('scanner.stats.sample_backfill_prefix'),
                items: this.sampleBackfillDrilldownItems,
                footnote: window.t('scanner.stats.sample_backfill_drilldown_note'),
            };
        },

        get plotBackfillDrilldownItems() {
            return this.missingPlotItems.map(item => ({
                number: item.number || item.title || '',
                path: item.file_path,
                note: item.title || '',
            }));
        },

        get plotBackfillDrilldownPayload() {
            return {
                title: window.t('scanner.stats.plot_backfill_prefix'),
                items: this.plotBackfillDrilldownItems,
                footnote: window.t('scanner.stats.plot_backfill_drilldown_note'),
            };
        },

        get titleBackfillButtonText() {
            if (this.state === 'titleBackfilling') {
                return '<span class="loading loading-spinner loading-sm"></span> '
                    + window.t('scanner.stats.title_backfill_loading');
            }
            if (this.config?.translate?.enabled !== true) {
                return '<i class="bi bi-translate"></i> '
                    + window.t('scanner.stats.title_backfill_disabled');
            }
            return '<i class="bi bi-translate"></i> '
                + window.t('scanner.stats.title_backfill_idle');
        },

        get titleBackfillDisabled() {
            return this.isBusy
                || this.untranslatedTitleCount === 0
                || this.config?.translate?.enabled !== true;
        },

        get missingEnrichButtonText() {
            if (this.state === 'enriching') {
                return '<span class="loading loading-spinner loading-sm"></span> ' + window.t('scanner.stats.missing_enrich_loading');
            }
            return '<i class="bi bi-file-earmark-plus"></i> ' + window.t('scanner.elements.create_nfos');
        },

        get renameReadyItems() {
            return (this.renamePlan?.items || []).filter(item => item.status === 'ready');
        },

        get renameConflictItems() {
            return (this.renamePlan?.items || []).filter(item => item.status === 'conflict');
        },

        get renameIsFolders() {
            return false;
        },

        get renamePrimaryLabel() {
            return window.t('scanner.rename.summary_videos');
        },

        get renamePrimaryValue() {
            return this.renamePlan?.summary?.rename_videos || 0;
        },

        get renameSecondaryLabel() {
            return window.t('scanner.rename.summary_files');
        },

        get renameSecondaryValue() {
            return this.renamePlan?.summary?.rename_files || 0;
        },

        get renameFolderValue() {
            return this.renamePlan?.summary?.rename_folders || 0;
        },

        get renameTitleValue() {
            return this.renamePlan?.summary?.updated_titles || 0;
        },

        get renameFailedValue() {
            return this.renamePlan?.summary?.failed || 0;
        },

        get renameHasChanges() {
            return this.renamePrimaryValue > 0
                || this.renameSecondaryValue > 0
                || this.renameFolderValue > 0
                || this.renameTitleValue > 0;
        },

        get renamePageSize() {
            return 5;
        },

        get renamePageCount() {
            return Math.max(1, Math.ceil(this.renameReadyItems.length / this.renamePageSize));
        },

        get renamePageItems() {
            const start = (this.renamePreviewPage - 1) * this.renamePageSize;
            return this.renameReadyItems.slice(start, start + this.renamePageSize);
        },

        get renameSourceLabel() {
            const selected = (this.renameSourceOptions || []).find(
                (source) => source.id === this.renamePlan?.source
            );
            return selected ? selected.display_name : (this.renamePlan?.source || '');
        },

        get renameModalTitle() {
            return window.t('scanner.rename.source_modal_title');
        },

        get renameModalIntro() {
            return window.t('scanner.rename.source_modal_intro');
        },

        get renameNoChangesText() {
            return window.t('scanner.rename.no_changes');
        },

        get renameExecuteText() {
            if (this.renameExecuting) {
                return window.t('scanner.rename.executing_btn');
            }
            return window.t('scanner.rename.source_execute_btn');
        },

        get renameExecuteDisabled() {
            return this.renameExecuting
                || this.renamePreviewLoading
                || !this.renamePlan
                || !this.renameHasChanges
                || (this.renamePlan.summary?.conflicts || 0) > 0;
        },

        renameRelatedText(item) {
            return window.t('scanner.rename.related_files', {
                count: (item.videos || []).reduce(
                    (count, video) => count + Math.max(0, (video.operations || []).length - 1),
                    0
                ),
            });
        },

        async previewRenamePlan() {
            if (this.renamePreviewLoading || this.isBusy) return;
            const sourceId = this.renameSource;
            if (!this.renameSourceOptions.some(source => source.id === sourceId)) return;
            this.renamePreviewMode = 'combined';
            this.renamePreviewLoading = true;
            try {
                this.state = 'renamePreviewing';
                this._startTask(
                    'rename-preview',
                    window.t('scanner.rename.source_previewing'),
                    this.statTotal
                );
                this.clearLogs();
                const params = new URLSearchParams({ source: sourceId });
                this.eventSource = new EventSource(
                    `/api/gallery/rename-source-preview?${params.toString()}`
                );
                await new Promise((resolve) => {
                    this.eventSource.onmessage = (event) => {
                        const data = JSON.parse(event.data);
                        if (data.type === 'progress') {
                            this.progressStatus = data.status
                                || window.t('scanner.rename.source_previewing');
                            this.progressCurrent = data.current || 0;
                            this.progressTotal = data.total || this.progressTotal;
                            this._applyTaskMetrics(data);
                        } else if (data.type === 'log') {
                            this.addLog(data.level || 'info', data.message || '');
                        } else if (data.type === 'done') {
                            this.eventSource.close();
                            this.eventSource = null;
                            this.renamePlan = data.plan || null;
                            this.renamePreviewPage = 1;
                            this.progressCurrent = this.progressTotal;
                            const cancelled = data.plan?.cancelled;
                            this._finishTask(
                                cancelled ? 'cancelled' : 'done',
                                data.message || window.t('scanner.rename.preview_done')
                            );
                            if (data.message) this.addLog('info', data.message);
                            this.flushLogs();
                            if (!cancelled) this.renamePreviewOpen = true;
                            resolve();
                        } else if (data.type === 'error') {
                            this.eventSource.close();
                            this.eventSource = null;
                            this.addLog('error', data.message || '');
                            this._finishTask('error', window.t('scanner.rename.preview_failed'));
                            this.flushLogs();
                            this.showToast(
                                data.message || window.t('scanner.rename.preview_failed'),
                                'error'
                            );
                            resolve();
                        }
                    };
                    this.eventSource.onerror = () => {
                        if (this.eventSource) this.eventSource.close();
                        this.eventSource = null;
                        this._finishTask('error', window.t('scanner.rename.preview_failed'));
                        this.showToast(
                            window.t('scanner.rename.preview_network_error', {
                                message: 'SSE',
                            }),
                            'error'
                        );
                        resolve();
                    };
                });
            } catch (e) {
                this.showToast(window.t('scanner.rename.preview_network_error', { message: e.message }), 'error');
            } finally {
                this.renamePreviewLoading = false;
                if (this.state === 'renamePreviewing') this.state = 'idle';
            }
        },

        closeRenamePreview() {
            if (this.renameExecuting) return;
            this.renamePreviewOpen = false;
        },

        setRenamePreviewPage(delta) {
            this.renamePreviewPage = Math.min(
                this.renamePageCount,
                Math.max(1, this.renamePreviewPage + delta)
            );
        },

        async executeRenamePlan() {
            if (this.renameExecuteDisabled || !this.renamePlan) return;
            this.renameExecuting = true;
            try {
                const resp = await fetch('/api/gallery/rename-execute', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({
                        plan_id: this.renamePlan.plan_id,
                        scope: 'combined',
                    }),
                });
                const result = await resp.json();
                if (result.success) {
                    this.renamePreviewOpen = false;
                    const message = window.t('scanner.rename.source_execute_success', {
                        videos: result.updated_videos || 0,
                        files: result.renamed_files || 0,
                        folders: result.renamed_folders || 0,
                        titles: result.updated_titles || 0,
                    });
                    this.showToast(message, 'success', 5000);
                    await this.loadStats();
                    await this.checkMissing();
                } else if (result.error === 'plan_changed') {
                    this.showToast(window.t('scanner.rename.plan_changed'), 'warn');
                    this.renamePreviewOpen = false;
                } else if (result.error === 'plan_expired') {
                    this.showToast(window.t('scanner.rename.plan_expired'), 'warn');
                    this.renamePreviewOpen = false;
                } else if (result.rollback_ok) {
                    this.showToast(window.t('scanner.rename.execute_rolled_back_detail', {
                        error: result.error || 'unknown_error',
                    }), 'error', 8000);
                } else {
                    this.showToast(result.error || window.t('scanner.rename.execute_failed'), 'error');
                }
            } catch (e) {
                this.showToast(window.t('scanner.rename.execute_network_error', { message: e.message }), 'error');
            } finally {
                this.renameExecuting = false;
            }
        },

        async copyRenameManifest() {
            if (!this.renamePlan) return;
            const lines = [];
            for (const item of this.renameReadyItems) {
                lines.push(item.folder_action === 'create'
                    ? `${window.t('scanner.rename.folder_create_prefix')}${item.new_name}`
                    : `${item.old_name} -> ${item.new_name}`);
                for (const video of (item.videos || [])) {
                    if (video.title_update) {
                        lines.push(`  ${video.title_old || ''} -> ${video.title_new || ''}`);
                    }
                    if (video.old_name !== video.new_name) {
                        lines.push(`  ${video.old_name} -> ${video.new_name}`);
                    }
                    for (const op of (video.operations || [])) {
                        if (op.kind !== 'video') {
                            lines.push(`    ${op.old_name} -> ${op.new_name}`);
                        }
                    }
                }
            }
            const ok = await copyText(lines.join('\n'));
            this.showToast(
                window.t(ok ? 'scanner.rename.copy_success' : 'scanner.rename.copy_failed'),
                ok ? 'success' : 'error'
            );
        },

        // ===== T10: Missing NFO/Cover Enrich Methods =====
        async checkMissing() {
            const requestId = (this._missingCheckRequestId || 0) + 1;
            this._missingCheckRequestId = requestId;
            try {
                const resp = await fetch('/api/gallery/missing-check');
                const result = await resp.json();
                if (requestId !== this._missingCheckRequestId) return;
                if (!result.success) return;
                const d = result.data;
                this.untranslatedTitleCount = d.untranslated_titles || 0;
                this.missingSampleCount = d.missing_samples || 0;
                this.missingPlotCount = d.missing_plots || 0;
                if (Array.isArray(d.pending_plot_translations)) {
                    this.pendingPlotTranslations = d.pending_plot_translations;
                    this._savePendingPlotTranslations();
                    const activeId = this.pendingPlotTranslation?.batch_id;
                    const matched = activeId
                        ? this.pendingPlotTranslations.find(b => b.batch_id === activeId)
                        : null;
                    this.pendingPlotTranslation = matched || this.pendingPlotTranslations[0] || null;
                }
                this.untranslatedTitleItems = Array.isArray(d.untranslated_title_items)
                    ? d.untranslated_title_items
                    : [];
                this.missingSampleItems = Array.isArray(d.missing_sample_items)
                    ? d.missing_sample_items
                    : [];
                this.missingPlotItems = Array.isArray(d.missing_plot_items)
                    ? d.missing_plot_items
                    : [];
                const missing = Array.isArray(d.items) ? d.items : [];
                this.missingBothCount = d.missing_both || 0;
                this.missingNfoCount = d.missing_nfo || 0;
                this.missingCoverCount = d.missing_cover || 0;
                this.missingCoverItems = missing.filter(item => item.category === 'both' || item.category === 'cover');
                this.missingItems = missing.filter(item => item.category !== 'cover');
                this.missingPillVisible = this.missingItems.length > 0;
                if (
                    (d.total_missing || 0) > 0
                    || this.untranslatedTitleCount > 0
                    || this.missingSampleCount > 0
                    || this.missingPlotCount > 0
                ) {
                    this.maintenanceExpanded = true;
                }
            } catch (e) {
                console.error('checkMissing failed:', e);
            }
        },

        async runTitleBackfill() {
            if (this.titleBackfillDisabled) return;
            await this._runBackfillStream({
                url: '/api/gallery/backfill-titles',
                taskState: 'titleBackfilling',
                taskKind: 'title-backfill',
                startStatus: window.t('scanner.stats.title_backfill_preparing'),
                total: this.untranslatedTitleCount,
                doneToastKey: 'scanner.stats.title_backfill_toast_success',
                mixedToastKey: 'scanner.stats.title_backfill_toast_mixed',
                errorText: window.t('scanner.stats.title_backfill_error'),
            });
        },

        async runElementBackfill() {
            const dialog = this.$refs.elementPicker;
            const sources = this.selectedElementSources;
            if (!dialog.open || this.isBusy || this.elementSourcesLoading || !Object.keys(sources).length) return;
            this.lastElementSources = {...sources};
            dialog.close();
            const event = await this._runBackfillStream({
                url: '/api/gallery/backfill-elements',
                body: {sources},
                taskState: 'elementBackfilling',
                taskKind: 'element-backfill',
                startStatus: window.t('scanner.elements.title'),
                total: 0,
                doneToastKey: 'scanner.elements.summary',
                mixedToastKey: 'scanner.elements.summary',
                errorText: window.t('scanner.task.failed'),
            });
            if (event?.summary?.translation_batch && event.summary.translation_count > 0) {
                this._setPendingPlotTranslation({batch_id:event.summary.translation_batch,count:event.summary.translation_count});
                if (!event.cancelled) this.plotTranslationConfirmOpen = true;
            }
        },

        _setPendingPlotTranslation(value, explicitBatchId = null) {
            const batchId = value?.batch_id || explicitBatchId || this.pendingPlotTranslation?.batch_id;
            if (value) value = {...this.pendingPlotTranslations.find(b=>b.batch_id === batchId), ...value};
            this.pendingPlotTranslations = this.pendingPlotTranslations.filter(b=>b.batch_id !== batchId);
            if (value) this.pendingPlotTranslations.unshift(value);
            if (value) {
                if (!explicitBatchId || !this.pendingPlotTranslation || this.pendingPlotTranslation.batch_id === batchId) {
                    this.pendingPlotTranslation = value;
                }
            } else if (!batchId || this.pendingPlotTranslation?.batch_id === batchId) {
                this.pendingPlotTranslation = null;
            }
            this._savePendingPlotTranslations();
        },

        _savePendingPlotTranslations() {
            try {
                if (this.pendingPlotTranslations.length) localStorage.setItem('avlist_plot_translation_pending', JSON.stringify(this.pendingPlotTranslations));
                else localStorage.removeItem('avlist_plot_translation_pending');
            } catch { /* The current in-memory batch is still usable. */ }
        },

        async previewLibraryPlots() {
            if (this.isBusy || this.loadingLibraryPlots) return;
            this.loadingLibraryPlots = true;
            try {
                const response = await fetch('/api/gallery/plot-translation-preview', {cache: 'no-store'});
                if (!response.ok) throw new Error('preview');
                const result = await response.json();
                if (this.isBusy || this.plotTranslationConfirmOpen) return;
                const plan = result.data;
                if (!result.success || !plan?.scope_id) throw new Error('preview');
                if (!plan.untranslated_plots) {
                    this.showToast(window.t('scanner.plot_flow.library_none'), 'info');
                    return;
                }
                this.libraryPlotPreview = plan;
                this.plotTranslationConfirmOpen = true;
            } catch {
                this.showToast(window.t('scanner.plot_flow.translation_error'), 'error');
            } finally {
                this.loadingLibraryPlots = false;
            }
        },

        keepOriginalPlots() {
            this.plotTranslationConfirmOpen = false;
            this.libraryPlotPreview = null;
        },

        async runPlotTranslation() {
            const plan = this.libraryPlotPreview;
            const batch = this.pendingPlotTranslation;
            if (this.isBusy || (!batch && !plan)) return;
            const batchId = batch?.batch_id;
            if (this.config?.translate?.enabled !== true) {
                this.showToast(window.t('scanner.plot_flow.enable_translation'), 'warn');
                return;
            }
            this.keepOriginalPlots();
            this.lastPlotWasLibrary = !!plan;
            const event = await this._runBackfillStream({
                url: plan ? '/api/gallery/translate-library-plots' : '/api/gallery/translate-backfilled-plots',
                body: plan ? {scope_id: plan.scope_id} : {batch_id: batchId},
                taskState: 'plotTranslating', taskKind: 'plot-translate',
                startStatus: window.t('scanner.plot_flow.translating'),
                total: plan ? plan.untranslated_plots : batch.count,
                doneToastKey: 'scanner.plot_flow.translated', mixedToastKey: 'scanner.plot_flow.translation_mixed',
                errorText: window.t('scanner.plot_flow.translation_error'),
            });
            // checkMissing() in the stream refreshes all saved batches. A library
            // translation must never remove a previously selected, unrelated batch.
            if (plan) return;
            if (event?.code === 'batch_missing') this._setPendingPlotTranslation(null, batchId);
            if (event?.type === 'done' && !event.cancelled) {
                if (!event.summary?.failed) this._setPendingPlotTranslation(null, batchId);
                else this._setPendingPlotTranslation({...batch, count: event.summary.failed}, batchId);
            }
        },

        async _runBackfillStream({
            url,
            body,
            taskState,
            taskKind,
            startStatus,
            total,
            doneToastKey,
            mixedToastKey,
            errorText,
        }) {
            if (this.isBusy) return;

            this.state = taskState;
            this._startTask(taskKind, startStatus, total);
            this.clearLogs();
            this.logPanelExpanded = true;

            const controller = new AbortController();
            this._backfillAbortController = controller;
            let completed = false;
            let streamFailed = false;
            let completionEvent = null;

            try {
                const resp = await fetch(url, {
                    method: 'POST',
                    headers: body
                        ? {Accept: 'text/event-stream', 'Content-Type': 'application/json'}
                        : {Accept: 'text/event-stream'},
                    ...(body && {body: JSON.stringify(body)}),
                    signal: controller.signal,
                });
                if (!resp.ok) {
                    throw new Error(`HTTP ${resp.status}`);
                }
                if (!resp.body) {
                    throw new Error('missing response body');
                }

                const reader = resp.body.getReader();
                const decoder = new TextDecoder();
                let buffer = '';
                let streamDone = false;

                while (!streamDone) {
                    const { done, value } = await reader.read();
                    if (done) break;

                    buffer += decoder.decode(value, { stream: true });
                    const lines = buffer.split('\n');
                    buffer = lines.pop();

                    for (const line of lines) {
                        if (!line.startsWith('data: ')) continue;
                        let event;
                        try {
                            event = JSON.parse(line.slice(6));
                        } catch {
                            continue;
                        }

                        if (event.type === 'progress') {
                            this.progressStatus = event.status || event.message || startStatus;
                            this.progressCurrent = event.current || 0;
                            this.progressTotal = event.total || total;
                            this._applyTaskMetrics({
                                number: event.number || event.title || '',
                                success: event.success,
                                failed: event.failed,
                                skipped: event.skipped,
                            });
                        } else if (event.type === 'result-item') {
                            if (typeof event.current === 'number') {
                                this.progressCurrent = event.current;
                            }
                            if (event.status) {
                                this.progressStatus = event.status;
                            }
                            const progressPrefix = (
                                typeof event.current === 'number'
                                && typeof event.total === 'number'
                            ) ? `[${event.current}/${event.total}] ` : '';
                            this._applyTaskMetrics({
                                number: event.number || '',
                                success: event.success_count,
                                failed: event.failed_count,
                                skipped: event.skipped_count,
                            });
                            if (event.element) {
                                const field = window.t(`scanner.elements.${event.element}`);
                                const item = event.number || event.file_path || '';
                                const reason = event.error || event.message || '';
                                const level = event.skipped ? 'warn' : (event.success ? 'info' : 'error');
                                this.addLog(level, `${progressPrefix}${item} · ${field} · ${event.source} — ${reason}`);
                            } else if (!event.success && !event.skipped) {
                                this.addLog(
                                    'error',
                                    progressPrefix + window.t('scanner.stats.backfill_item_failed', {
                                        number: event.number || '',
                                        error: event.error || errorText,
                                    })
                                );
                            } else if (event.skipped) {
                                this.addLog(
                                    'warn',
                                    progressPrefix + window.t('scanner.stats.backfill_item_skipped', {
                                        number: event.number || '',
                                        error: event.error || '',
                                    })
                                );
                            }
                        } else if (event.type === 'log') {
                            this.addLog(event.level || 'info', event.message || '');
                        } else if (event.type === 'done') {
                            completionEvent = event;
                            completed = true;
                            streamDone = true;
                            this.progressCurrent = this.progressTotal;
                            const cancelled = event.cancelled === true;
                            this._finishTask(
                                cancelled ? 'cancelled' : 'done',
                                event.message || startStatus,
                                event.summary
                            );
                            if (!cancelled) {
                                const success = event.summary?.success || 0;
                                const failed = event.summary?.failed || 0;
                                this.showToast(
                                    window.t(failed > 0 ? mixedToastKey : doneToastKey, {
                                        success,
                                        failed,
                                        skipped: event.summary?.skipped || 0,
                                    }),
                                    failed > 0 ? 'warn' : 'success'
                                );
                            }
                        } else if (event.type === 'error') {
                            completionEvent = event;
                            streamDone = true;
                            streamFailed = true;
                            this._finishTask('error', event.message || errorText);
                            this.showToast(event.message || errorText, 'error');
                        }
                    }
                }

                if (!completed && !streamFailed) {
                    this._finishTask('error', errorText);
                    this.showToast(errorText, 'error');
                }
            } catch (e) {
                if (e.name === 'AbortError') return;
                console.error(`${taskKind} failed:`, e);
                this._finishTask('error', errorText);
                this.showToast(errorText, 'error');
            } finally {
                if (this._backfillAbortController === controller) {
                    this._backfillAbortController = null;
                }
                this.flushLogs();
                await this.checkMissing();
            }
            return completionEvent;
        },

        async runMissingEnrich({ skipConfirm = false } = {}) {
            if (this.isGenerating || this.missingItems.length === 0) return;
            if (!this.missingEnrichSource) return this.openMaintenanceSourcePicker('enrich');

            // TASK-13: 大批量 confirm gate — > 500 筆彈 modal，等用戶按確認才繼續
            if (!skipConfirm && this.missingItems.length > 500) {
                this.missingConfirmModalOpen = true;
                return;
            }

            this.state = 'enriching';
            this.missingEnrichOffset = 0;
            this.missingEnrichSuccess = 0;
            this.missingEnrichFailed = 0;
            this._enrichFailedItems = [];
            this.enrichBadgeCount = 0;
            this.currentCard = null;
            this.onDeckCard = null;  // TASK-94-T8：run 開始 reset 待命格
            this._onDeckParkedAt = 0;
            this._clearFlushTimer();  // TASK-94 Codex P1：清掉上一個 run 殘留的 flush dwell timer
            this._startTask(
                'enrich',
                window.t('scanner.stats.missing_enrich_loading'),
                this.missingItems.length
            );
            this.clearLogs();

            const controller = new AbortController();
            this._enrichAbortController = controller;

            const items = this.missingItems.slice();  // snapshot

            try {
                while (this.missingEnrichOffset < items.length) {
                    const batch = items.slice(this.missingEnrichOffset, this.missingEnrichOffset + 20);

                    // Save remaining items to localStorage before each batch
                    localStorage.setItem('avlist_enrich_pending', JSON.stringify(items.slice(this.missingEnrichOffset)));

                    let resp;
                    try {
                        resp = await fetch('/api/batch-enrich', {
                            method: 'POST',
                            headers: { 'Content-Type': 'application/json' },
                            body: JSON.stringify({
                                items: batch.map(item => ({ ...item, source: this.missingEnrichSource })),
                                mode: 'fill_missing', source: this.missingEnrichSource,
                            }),
                            signal: controller.signal,
                        });
                    } catch (fetchErr) {
                        if (fetchErr.name === 'AbortError') {
                            // cleanup() already saved remaining items
                            return;
                        }
                        this.addLog('error', window.t('scanner.stats.missing_enrich_connection_failed', { message: fetchErr.message }));
                        this.flushLogs();
                        this._finishTask('error', window.t('scanner.task.failed'));
                        this.currentCard = null;
                        this.onDeckCard = null;  // TASK-94-T8：error 路徑不殘留待命封面
                        // Save remaining
                        localStorage.setItem('avlist_enrich_pending', JSON.stringify(items.slice(this.missingEnrichOffset)));
                        this.showToast(window.t('scanner.stats.missing_enrich_disconnect'), 'error');
                        return;
                    }

                    if (!resp.ok) {
                        const errText = await resp.text().catch(() => '');
                        this.addLog('error', window.t('scanner.stats.missing_enrich_batch_fail', { status: resp.status, error: errText }));
                        this.flushLogs();
                        this._finishTask('error', window.t('scanner.task.failed'));
                        this.currentCard = null;
                        this.onDeckCard = null;  // TASK-94-T8：error 路徑不殘留待命封面
                        localStorage.setItem('avlist_enrich_pending', JSON.stringify(items.slice(this.missingEnrichOffset)));
                        this.showToast(window.t('scanner.stats.missing_enrich_error'), 'error');
                        return;
                    }

                    // Read SSE stream
                    const reader = resp.body.getReader();
                    const decoder = new TextDecoder();
                    let buffer = '';
                    let batchDone = false;

                    while (!batchDone) {
                        let readResult;
                        try {
                            readResult = await reader.read();
                        } catch (readErr) {
                            if (readErr.name === 'AbortError') return;
                            break;
                        }
                        const { done, value } = readResult;
                        if (done) break;

                        buffer += decoder.decode(value, { stream: true });
                        const lines = buffer.split('\n');
                        buffer = lines.pop();  // keep incomplete last line

                        for (const line of lines) {
                            if (!line.startsWith('data: ')) continue;
                            let event;
                            try {
                                event = JSON.parse(line.slice(6));
                            } catch { continue; }

                            if (event.type === 'progress') {
                                this.progressStatus = event.status || window.t('scanner.stats.missing_enrich_loading');
                                this.progressCurrent = this.missingEnrichOffset + (event.current || 0);
                                this.progressTotal = items.length;
                                this.currentCard = { number: event.number, status: 'searching', source: '', reason: '', coverSrc: '' };
                                this._applyTaskMetrics({
                                    number: event.number,
                                    success: this.missingEnrichSuccess,
                                    failed: this.missingEnrichFailed,
                                    skipped: 0,
                                });
                            } else if (event.type === 'result-item') {
                                // badge 在 handler 本體算，與動畫（T5 playInboundFly）解耦（G-5）
                                // pre-merge SA-pre-9 P3-4：改用與成功數同一個判準。147b-T3 把成功數
                                // 放寬成四欄卻沒動這裡，只補到 fields_filled 的片會「算成功但 badge 不加」，
                                // 兩個數字同畫面對不起來。下面那條飛入動畫的 gate 刻意維持兩欄——
                                // 沒有新封面就沒有東西可以飛，那是另一回事。
                                if (didEnrichSomething(event)) {
                                    this.enrichBadgeCount++;
                                }
                                if (this.currentCard) {
                                    const status = this._resolveCardStatus(event.reason, event.success);
                                    this.currentCard.status = status;
                                    this.currentCard.reason = event.reason || '';
                                    if (status === 'hit' || status === 'no_cover') {
                                        this.currentCard.source = event.source_used || '';
                                    }
                                    if (status === 'hit') {
                                        this.currentCard.coverSrc = `/api/gallery/thumb?path=${encodeURIComponent(event.file_path)}&t=${Date.now()}`;
                                    }
                                    // TASK-94-T8：延後飛 — hit 且這輪真補了東西（CD-94-5）才進待命位；hit 但 no-op 不動待命格
                                    if (status === 'hit' && (event.nfo_written || event.cover_written)) {
                                        // 前一片待命格存在 → 先飛前一片（容器恆渲染、rect 恆有效，免 $nextTick，Codex T8-plan P1）
                                        if (this.onDeckCard) {
                                            this._flyOnDeck();
                                        }
                                        // 本片接手待命格；首次命中（onDeckCard 原為 null）不飛，僅塞待命格
                                        this.onDeckCard = { number: event.number, coverSrc: this.currentCard.coverSrc };
                                        this._onDeckParkedAt = performance.now();  // TASK-94 Codex P1：記 park 時間，供最後一片 flush dwell 判斷
                                    }
                                }
                                if (didEnrichSomething(event)) {
                                    this.missingEnrichSuccess++;
                                } else {
                                    this.missingEnrichFailed++;
                                    this._enrichFailedItems.push({
                                        path: event.file_path || '',
                                        number: event.number || '',
                                        error: event.error || event.reason || '',
                                    });
                                }
                                this._applyTaskMetrics({
                                    number: event.number,
                                    success: this.missingEnrichSuccess,
                                    failed: this.missingEnrichFailed,
                                    skipped: 0,
                                });
                                // log reason-gate（U-2）：only error 記詳情，not_found 安靜不記
                                if (event.reason === 'error') {
                                    this.addLog('error', window.t('scanner.stats.missing_enrich_item_failed', { number: event.number || '', error: event.error || '' }));
                                }
                            } else if (event.type === 'log') {
                                this.addLog(event.level || 'info', event.message || '');
                            } else if (event.type === 'done') {
                                batchDone = true;
                            } else if (event.type === 'error') {
                                this.addLog('error', window.t('scanner.stats.missing_enrich_error_prefix', { message: event.message || '' }));
                                this.flushLogs();
                                this._finishTask('error', event.message || window.t('scanner.task.failed'));
                                this.currentCard = null;
                                this.onDeckCard = null;  // TASK-94-T8：error 路徑不殘留待命封面
                                localStorage.setItem('avlist_enrich_pending', JSON.stringify(items.slice(this.missingEnrichOffset)));
                                this.showToast(window.t('scanner.stats.missing_enrich_stream_error'), 'error');
                                return;
                            }
                        }
                    }

                    // P1 fix: only advance offset if batch actually completed (got 'done' SSE event)
                    if (!batchDone) {
                        this._finishTask('error', window.t('scanner.task.failed'));
                        this.currentCard = null;
                        this.onDeckCard = null;  // TASK-94-T8：error 路徑不殘留待命封面
                        localStorage.setItem('avlist_enrich_pending', JSON.stringify(items.slice(this.missingEnrichOffset)));
                        this.showToast(window.t('scanner.stats.missing_enrich_disconnect'), 'error');
                        return;
                    }

                    this.missingEnrichOffset += batch.length;
                    this.progressCurrent = this.missingEnrichOffset;
                }

                // All batches complete
                localStorage.removeItem('avlist_enrich_pending');
                // TASK-94-T8 / Codex P1：最後一片 flush 前補足可感知 dwell。
                // result-item(last) 與 done 常在同一 SSE chunk、client 同步處理（中間無
                // await reader.read() paint 邊界），若立即 _flyOnDeck 則最後封面「沒被 paint
                // 進左待命格就飛走」。以 performance.now() 記 park 時間，不足 MIN 則保持卡片
                // 可見（state 維持 'enriching'）用 setTimeout 補足後再飛＋收尾。
                // 飛用顯式 coverSrc（timer 觸發時 onDeckCard 可能已被清），故先 capture。
                const MIN_ONDECK_DWELL_MS = 550;
                const lastCover = this.onDeckCard ? this.onDeckCard.coverSrc : null;
                const finalizeRun = () => {
                    if (lastCover) {
                        this._flyCover(lastCover);  // 待命格容器恆渲染（state 仍 'enriching'）→ rect 有效
                    }
                    this.onDeckCard = null;
                    this.currentCard = null;
                    this.enrichBadgeCount = 0;
                    this._finishTask(
                        'done',
                        window.t('scanner.stats.missing_enrich_done'),
                        {
                            success: this.missingEnrichSuccess,
                            failed: this.missingEnrichFailed,
                            skipped: 0,
                            failed_items: this._enrichFailedItems,
                        }
                    );
                    const summary = this.missingEnrichFailed > 0
                        ? window.t('scanner.stats.missing_enrich_toast_mixed', { success: this.missingEnrichSuccess, failed: this.missingEnrichFailed })
                        : window.t('scanner.stats.missing_enrich_toast_success', { success: this.missingEnrichSuccess });
                    this.showToast(summary, this.missingEnrichFailed > 0 ? 'warn' : 'success');
                    this.flushLogs();
                    this.checkMissing();
                };
                const parkedElapsed = this._onDeckParkedAt ? (performance.now() - this._onDeckParkedAt) : Infinity;
                if (lastCover && parkedElapsed < MIN_ONDECK_DWELL_MS) {
                    // dwell 不足：保持最後封面可見，補足剩餘時間後 finalize（timer 由 cleanup/run-start 清）
                    this._clearFlushTimer();
                    this._flushTimer = setTimeout(() => {
                        this._flushTimer = null;
                        finalizeRun();
                    }, MIN_ONDECK_DWELL_MS - parkedElapsed);
                } else {
                    finalizeRun();
                }

            } catch (e) {
                if (e.name === 'AbortError') return;
                console.error('runMissingEnrich error:', e);
                this._clearFlushTimer();  // TASK-94 Codex P1：防禦性清 flush timer（正常路徑 timer 只在 try 尾排程）
                this._finishTask('error', window.t('scanner.task.failed'));
                this.currentCard = null;
                this.onDeckCard = null;  // TASK-94-T8：error 路徑不殘留待命封面
                localStorage.setItem('avlist_enrich_pending', JSON.stringify(items.slice(this.missingEnrichOffset)));
                this.showToast(window.t('scanner.stats.missing_enrich_interrupted'), 'error');
            } finally {
                if (this._enrichAbortController === controller) {
                    this._enrichAbortController = null;
                }
            }
        },

        // TASK-94-T3: reason enum → currentCard.status 純函式（供結構/單元驗證映射完整性）
        // reason 缺失（舊後端/未知值）fallback：success→'hit'、!success→'error'（防 undefined 卡在 searching）
        _resolveCardStatus(reason, success) {
            switch (reason) {
                case 'hit': return 'hit';
                case 'no_cover': return 'no_cover';
                case 'not_found': return 'not_found';
                case 'error': return 'error';
                default: return success ? 'hit' : 'error';
            }
        },

        // TASK-94-T8：飛出目前停在左待命格的封面（呼叫前必須先確認 this.onDeckCard 存在）。
        _flyOnDeck() {
            this._flyCover(this.onDeckCard.coverSrc);
        },

        // TASK-94-T8 / Codex P1：以顯式 coverSrc 飛出左待命格封面（不讀 onDeckCard，故最後一片
        // flush timer 觸發時即使 onDeckCard 已被清仍能飛正確封面）。fromEl 讀恆渲染固定尺寸容器
        // （enrichOnDeckCover，非內層 img）→ rect 與 coverSrc 皆與 Alpine reactive patch 時序無關，
        // 免 $nextTick（Codex T8-plan P1）。
        _flyCover(coverSrc) {
            const fromEl = this.$refs.enrichOnDeckCover;
            const toEl = document.getElementById('sidebar-showcase-link');
            if (window.GhostFly && typeof window.GhostFly.playInboundFly === 'function') {
                window.GhostFly.playInboundFly({
                    fromEl, coverSrc, toEl,
                    hold: 0, duration: 0.45,  // CD-94-9 bulk 變體
                    onLanding: () => this._pulseShowcaseLink(toEl),
                    // CD-94-13：不傳 fallback.toastFn（批次數百片 showToast 單槽會刷屏＋蓋真錯誤）
                });
            } else {
                this._pulseShowcaseLink(toEl);
            }
        },

        // TASK-94 Codex P1：清最後一片 flush dwell timer（run 開始 / 離頁 cleanup / 錯誤路徑呼叫，冪等）。
        _clearFlushTimer() {
            if (this._flushTimer) {
                clearTimeout(this._flushTimer);
                this._flushTimer = null;
            }
        },

        // TASK-94-T5：落地微光，比照 search/state/batch.js:97-102（純 class toggle，不跨頁 import）
        _pulseShowcaseLink(toEl) {
            if (!toEl) return;
            toEl.classList.remove('pulse-once');
            void toEl.offsetWidth; // force reflow
            toEl.classList.add('pulse-once');
        },

        resumeMissingEnrich() {
            // TASK-13: 不在此清 localStorage；交由 runMissingEnrich 成功完成時統一清除。
            // 若補完途中失敗或用戶取消，pending 保留、下次 reload 仍可恢復。
            // skipConfirm:true — 用戶前一次已明確按過「一鍵補完」，resume 視為延續既有意圖。
            this.missingItems = this.pendingEnrichItems;
            this.pendingEnrichItems = [];
            this.resumePillVisible = false;
            this.runMissingEnrich({ skipConfirm: true });
        },

        // TASK-13: confirm modal 的確認按鈕 — 跳過 confirm gate、直接啟動補完
        async confirmLargeMissingEnrich() {
            this.missingConfirmModalOpen = false;
            await this.runMissingEnrich({ skipConfirm: true });
        },

        // TASK-13: confirm modal 的取消按鈕 — 只關 modal，不清 localStorage（保留 resume 恢復點）
        cancelLargeMissingEnrich() {
            this.missingConfirmModalOpen = false;
        },

        dismissResume() {
            this.pendingEnrichItems = [];
            this.resumePillVisible = false;
            localStorage.removeItem('avlist_enrich_pending');
            // P2 fix: re-fetch DB state to repopulate missingItems (不清空，讓 pill 按鈕可用)
            this.checkMissing();
        },
    };
}
