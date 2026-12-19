import {
    acceptProbeResponse,
    describeProbe,
    REASON_KEY_HTTP_STATUS_CODE,
    REASON_KEY_MAP,
    buildProbeKey,
    pickProbeIds,
    summarizeProbe,
} from '@/settings/source-probe-logic.js';

function formatCheckTime(seconds) {
    if (!Number.isFinite(seconds) || seconds <= 0) return '';
    const date = new Date(seconds * 1000);
    return Number.isFinite(date.getTime()) ? date.toLocaleString() : '';
}

/**
 * 測試連線分片（163b-T4a，CD-8）。
 * 讀 host 的 form / sources / showToast；不定義 init()，不碰 $watch（watcher 掛在模板）。
 * 全站唯一呼叫測試連線端點的地方。
 */
export function stateSourceProbe() {
    return {
        srcProbeStatus: 'idle',   // 'idle' | 'running'
        srcProbeResults: {},      // 以來源 id 字串為鍵，整包重新賦值
        srcProbeGen: 0,
        srcProbeTipId: null,      // 原因句指向哪顆（T4b 消費）

        get srcProbeKey() {
            return buildProbeKey(this.form.proxyUrl, this.form.proxyScope, this.sources);
        },

        get srcProbeSummary() {
            return summarizeProbe(this.srcProbeResults);
        },

        // ---- 163b-T4b 檢視：只讀 srcProbeResults、只寫 srcProbeTipId ----
        srcProbeIcon(id) {
            const d = describeProbe(this.srcProbeResults[id]);
            return d ? 'bi ' + d.icon : '';
        },

        srcProbeLine(id) {
            const d = describeProbe(this.srcProbeResults[id]);
            if (!d) return '';
            const state = window.t(d.stateKey);
            let reason = window.t(d.reasonKey);
            if (d.status !== null) {
                reason = d.reasonKey === REASON_KEY_MAP.http_status
                    ? window.t(REASON_KEY_HTTP_STATUS_CODE, { status: d.status })
                    : `${reason} (HTTP ${d.status})`;
            }
            if (d.reasonKey === REASON_KEY_MAP.self_hosted && this.metatubeConnected) {
                const src = this.sources.find(s => s.id === id);
                if (src?.retryable) reason += ' · ' + window.t('settings.sources.mt_retry_label', { name: 'MetaTube' });
                const when = formatCheckTime(src?.checked_at);
                if (when) {
                    const key = src.available ? 'settings.sources.mt_last_success' : 'settings.sources.mt_last_failure';
                    reason += ' · ' + window.t(key, { when });
                }
            }
            const detail = formatCheckTime(this.srcProbeResults[id].last_detail_at);
            const image = formatCheckTime(this.srcProbeResults[id].last_image_at);
            if (detail) reason += ' · ' + window.t('settings.sources.probe_last_detail', { when: detail });
            if (image) reason += ' · ' + window.t('settings.sources.probe_last_image', { when: image });
            const advice = d.adviceKey ? window.t(d.adviceKey) : '';
            if (d.host && d.adviceKey) {
                return window.t('settings.sources.probe_line_host_advice', { state, host: d.host, reason, advice });
            }
            if (d.host) {
                return window.t('settings.sources.probe_line_host', { state, host: d.host, reason });
            }
            if (d.adviceKey) {
                return window.t('settings.sources.probe_line_advice', { state, reason, advice });
            }
            return window.t('settings.sources.probe_line', { state, reason });
        },

        get srcProbeTipText() {
            const id = this.srcProbeTipId;
            if (id === null) return '';
            const line = this.srcProbeLine(id);
            if (!line) return '';
            const src = this.sources.find((x) => x.id === id);
            return window.t('settings.sources.probe_tip', { name: src ? src.display_name : id, line });
        },

        toggleSrcProbeTip(id) {
            this.srcProbeTipId = this.srcProbeTipId === id ? null : id;
        },

        // 唯一遞增世代處；冪等、對 idle 狀態無其他副作用
        clearSrcProbe() {
            this.srcProbeGen++;
            this.srcProbeResults = {};
            this.srcProbeTipId = null;
            this.srcProbeStatus = 'idle';
        },

        async runSrcProbe() {
            this.clearSrcProbe();
            const gen = this.srcProbeGen;
            const key = this.srcProbeKey;
            const stale = () => {
                if (!acceptProbeResponse(gen, this.srcProbeGen)) return true;
                if (key === this.srcProbeKey) return false;
                this.clearSrcProbe();
                return true;
            };
            this.srcProbeStatus = 'running';
            const ids = pickProbeIds(this.sources);
            try {
                const res = await fetch('/api/sources/probe', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({
                        proxy_url: String(this.form.proxyUrl ?? '').trim(),
                        proxy_scope: this.form.proxyScope,
                        source_ids: ids,
                    }),
                });
                if (!res.ok) throw new Error('probe http ' + res.status);
                const data = await res.json();
                if (stale()) return;
                if (!data?.results || typeof data.results !== 'object' || Array.isArray(data.results) ||
                    ids.some(id => !describeProbe(data.results[id]))) {
                    throw new Error('probe response missing results');
                }
                this.srcProbeResults = Object.fromEntries(ids.map(id => [id, data.results[id]]));
                this.srcProbeStatus = 'idle';
            } catch (e) {
                if (stale()) return;
                this.srcProbeResults = {};
                this.srcProbeStatus = 'idle';
                this.showToast(window.t('settings.sources.probe_failed'), 'error');
            }
        },
    };
}
