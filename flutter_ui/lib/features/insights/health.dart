part of 'insights_page.dart';

extension _Health on _InsightsPageState {
  Widget progress() => Padding(
    padding: const EdgeInsets.symmetric(horizontal: 15),
    child: Row(
      children: [
        Expanded(
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              Text(
                '${t(_task!)} · $_done / $_total',
                style: TextStyle(fontSize: 12, color: p.textSecondary),
              ),
              const SizedBox(height: 4),
              LinearProgressIndicator(
                value: _total == 0 ? null : (_done / _total).clamp(0, 1),
              ),
            ],
          ),
        ),
        TextButton(onPressed: stopTask, child: Text(s.stopTask)),
      ],
    ),
  );

  Future<void> _pauseReading() async {
    final api = ref.read(apiClientProvider);
    try {
      await api.postJson('/api/showcase/media-status', data: {'active': false});
    } catch (_) {
      // The server lease expires independently even on disconnect.
    }
  }

  void stopTask() {
    if (_task == 'probeNow') unawaited(_pauseReading());
    refreshUI(_halt);
    if (_available) _load();
  }

  Future<void> runJob(String mode) async {
    if (_task != null || !_available || _calculating || _loading) return;
    final api = ref.read(apiClientProvider);
    final token = ++_job;
    final records = r.rows;
    final ids = [
      for (final v in records)
        if (v.id > 0) v.id,
    ];
    bool current() =>
        _available && token == _job && ref.read(apiClientProvider) == api;
    refreshUI(() {
      _task = mode;
      _total = mode == 'audit' ? ids.length : 0;
      _done = 0;
      _error = null;
    });
    try {
      if (mode == 'probeNow') {
        var start = true;
        while (current()) {
          final status = await api.postJson(
            '/api/showcase/media-status',
            data: {
              'active': true,
              if (start) ...{'retry': true, 'refresh_tracks': true},
            },
          );
          if (!current()) return;
          if (status['pending'] is! int) throw const FormatException();
          final left = status['pending'] as int;
          refreshUI(() {
            _total = status['total'] as int;
            _done = _total - left;
          });
          if (left == 0) break;
          start = false;
          await Future<void>.delayed(const Duration(milliseconds: 1500));
        }
        if (current()) await _load();
      } else {
        const batch = 16;
        final next = Map<int, InspectedWork>.of(_inspected);
        for (var start = 0; start < ids.length && current(); start += batch) {
          final part = ids.skip(start).take(batch).toList();
          final data = await api.postJson(
            '/api/insights/audit',
            data: {'ids': part, 'downloads': start == 0},
          );
          if (!current()) return;
          if (data['success'] != true || data['rows'] is! Map) {
            throw const FormatException();
          }
          for (final id in part) {
            final entry = data['rows']['$id'];
            if (entry is Map) next[id] = InspectedWork.fromJson(entry);
          }
          if (data['temporary'] is Map) _temporary = data['temporary'] as Map;
          refreshUI(() {
            _done = start + part.length;
          });
        }
        if (!current()) return;
        _inspected = next;
        _cache.clear();
        await _calculate();
      }
    } catch (_) {
      if (current()) {
        refreshUI(() {
          _error = s.loadLibraryFailed;
        });
      }
    } finally {
      if (current()) refreshUI(_halt);
    }
  }

  Widget auditButton() => OutlinedButton.icon(
    key: const Key('file-audit'),
    onPressed: _task != null || _calculating || _loading
        ? null
        : () => runJob('audit'),
    icon: const Icon(Icons.fact_check_outlined, size: 19),
    label: Text(t('audit')),
  );

  Widget probeButton() {
    final status = r.snapshot.media;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        OutlinedButton.icon(
          key: const Key('media-probe'),
          onPressed: _task != null || _calculating || _loading
              ? null
              : () => runJob('probeNow'),
          icon: const Icon(Icons.video_file_outlined, size: 19),
          label: Text(t('probeNow')),
        ),
        if (status.isNotEmpty)
          hint(
            [
              '${t("probeStatus")} ${status["ready"] ?? 0} / ${status["total"] ?? 0}',
              if ((status['skipped'] ?? 0) > 0)
                '${t("skipped")} ${status["skipped"]}',
            ].join(' · '),
          ),
        hint(t('inspectAll')),
      ],
    );
  }

  Future<void> _tool(Widget page) async {
    await Navigator.of(
      context,
    ).push<void>(MaterialPageRoute(builder: (_) => page));
    if (mounted && _active) _load();
  }

  Widget _action(
    IconData icon,
    String label,
    VoidCallback? action, {
    String? detail,
  }) {
    return ListTile(
      dense: true,
      contentPadding: EdgeInsets.zero,
      enabled: action != null,
      onTap: action,
      minLeadingWidth: 20,
      horizontalTitleGap: 10,
      leading: Icon(
        icon,
        size: 21,
        color: action == null
            ? p.textMuted
            : Theme.of(context).colorScheme.primary,
      ),
      title: Text(label, style: const TextStyle(fontSize: 14)),
      subtitle: detail == null ? null : Text(detail),
      trailing: action == null
          ? null
          : const Icon(Icons.chevron_right_rounded, size: 20),
    );
  }

  List<Widget> health() {
    final count = r.affected.length;
    final checked = r.checked;
    final skipped = _skipped();
    final temp = _temporary;
    return [
      summary(
        t('titleIssues'),
        count,
        r.rows.length,
        count == 0 ? null : () => browse(r.affected, t('health')),
        annotation: t('unique'),
      ),
      card(
        title: t('metadata'),
        children: [
          if (skipped.isNotEmpty)
            SwitchListTile.adaptive(
              contentPadding: EdgeInsets.zero,
              dense: true,
              title: Text(
                t('hideSkipped'),
                style: const TextStyle(fontSize: 13),
              ),
              subtitle: Text(skipped.map(t).join(' · ')),
              value: o.hideSkipped,
              onChanged: (v) => change(() => o.hideSkipped = v),
            ),
          for (final key in [...indexIssues, ...auditIssues])
            if (!(o.hideSkipped && skipped.contains(key))) _issue(key, checked),
          if (r.missing.containsKey('cast')) hint(t('castHint')),
          const Divider(height: 22),
          Text('${t("probeStatus")}  $checked / ${r.rows.length}'),
          hint(t('auditHint')),
          const SizedBox(height: 10),
          auditButton(),
          probeButton(),
        ],
      ),
      card(
        title: t('people'),
        children: [
          _action(
            Icons.people_alt_outlined,
            '${s.reviewDuplicates} · ${r.pairs.length}',
            () => _tool(const DuplicateActorsPage()),
          ),
          _action(
            Icons.portrait_rounded,
            '${t("noPhoto")} · ${r.peopleWithoutPhotos.length}',
            r.peopleWithoutPhotos.isEmpty
                ? null
                : () => people(r.peopleWithoutPhotos, t('noPhoto')),
          ),
        ],
      ),
      card(
        title: t('tempFiles'),
        children: [
          Text(
            temp == null
                ? t('unchecked')
                : temp['bytes'] == 0
                ? '${temp['count']}'
                : '${temp['count']} (${prettyBytes(temp['bytes'])})',
            style: const TextStyle(fontSize: 18, fontWeight: FontWeight.w700),
          ),
          if (temp?['untracked'] != null)
            hint('${t("untracked")} ${temp!["untracked"]}'),
          hint(t('tempHint')),
          _action(
            Icons.download_outlined,
            t('download'),
            () => showDownloads(context),
          ),
        ],
      ),
      card(
        title: t('tools'),
        children: [
          _action(
            Icons.drive_file_rename_outline_rounded,
            t('nameCheck'),
            () => _tool(const NameCheckPage()),
          ),
          _action(Icons.playlist_add_check_rounded, s.metadataBackfill, () {
            ref.read(openMetadataChoicesProvider.notifier).request();
            ref.read(activeTabProvider.notifier).setTab(2);
          }),
          hint(t('toolHint')),
        ],
      ),
    ];
  }

  Widget _issue(String key, int checked) {
    final items = r.missing[key] ?? const <InsightsRecord>[];
    final n = items.length;
    final extra = auditIssues.contains(key);
    final denominator = extra ? checked : r.rows.length;
    final unknown = denominator == 0;
    return meter(
      t(key),
      unknown
          ? t('unchecked')
          : _withShare(n, denominator, label: s.videosUnit(n)),
      unknown ? 0 : n / denominator,
      n == 0 ? null : () => browse(items, t(key)),
      color: unknown || n == 0
          ? null
          : key == 'versions'
          ? p.accent
          : p.warning,
      key: ValueKey('issue-$key'),
    );
  }
}
