import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../core/api_client.dart';
import '../../core/app_providers.dart';
import '../../core/file_edit_strings.dart';
import '../../core/l10n.dart';
import '../../core/name_check_strings.dart';

class TitleCandidate {
  TitleCandidate._(Map row)
      : key = row['key'] as String,
        number = row['number'] as String,
        file = row['file'] as String? ?? '',
        path = row['file_path'] as String? ?? '',
        provider = row['provider'] as String? ?? '',
        title = row['title'] as String? ?? '',
        original = row['original'] as String? ?? '',
        diskTitle = row['disk_title'] as String? ?? '',
        diskOriginal = row['disk_original'] as String? ?? '',
        proposed = row['suggested_title'] as String? ?? '',
        proposedOriginal = row['suggested_original'] as String? ?? '',
        suspect = row['suspect'] == true;

  final String key, number, file, path, provider, title, original;
  final String diskTitle, diskOriginal, proposed, proposedOriginal;
  final bool suspect;

  static List<TitleCandidate> read(Object? raw) {
    if (raw is! List) return [];
    final clipped = <TitleCandidate>[];
    final other = <TitleCandidate>[];
    for (final row in raw.whereType<Map>()) {
      if (row['key'] is! String || row['number'] is! String) continue;
      final item = TitleCandidate._(row);
      if (item.key.isEmpty || item.proposed.isEmpty && item.proposedOriginal.isEmpty) continue;
      (item.suspect ? clipped : other).add(item);
    }
    return clipped..addAll(other);
  }

  bool matches(String query) => [number, file, title, original, proposed, proposedOriginal]
      .any((value) => value.toLowerCase().contains(query));
}

/// A detail write or a fresh lookup can invalidate a pending batch item.
/// Match by edition path, never discard other files sharing its number.
class BatchTitleReviews extends Notifier<List<TitleCandidate>> {
  @override
  List<TitleCandidate> build() {
    ref.watch(apiClientProvider);
    return const [];
  }

  void replace(List<TitleCandidate> items) => state = items;

  void saved(Set<String> keys) {
    state = [for (final item in state) if (!keys.contains(item.key)) item];
  }

  void discardPaths(Iterable<String> paths) {
    if (state.isEmpty) return;
    final affected = paths.where((path) => path.isNotEmpty).toSet();
    if (affected.isEmpty) return;
    final remaining = [for (final item in state) if (!affected.contains(item.path)) item];
    if (remaining.length != state.length) state = remaining;
  }
}

final batchTitleReviewsProvider = NotifierProvider<BatchTitleReviews, List<TitleCandidate>>(
  BatchTitleReviews.new,
);

/// Both maintenance entry points use this review. Selections are local to the
/// open sheet, and requests contain only a short-lived key and field flags.
class TitleReviewButton extends ConsumerWidget {
  const TitleReviewButton({
    super.key,
    required this.items,
    required this.onSaved,
    this.enabled = true,
  });

  final List<TitleCandidate> items;
  final ValueChanged<Set<String>> onSaved;
  final bool enabled;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    if (items.isEmpty) return const SizedBox.shrink();
    final s = ref.watch(stringsProvider);
    return Padding(
      padding: const EdgeInsets.only(top: 8),
      child: FilledButton.tonalIcon(
        key: const Key('review-titles'),
        icon: const Icon(Icons.fact_check_outlined),
        label: Text('${s.fileEdit('review')} (${items.length})'),
        onPressed: !enabled ? null : () async {
          final api = ref.read(apiClientProvider);
          final refresh = ref.read(libraryRevisionProvider.notifier).refreshOnCommit(api);
          final saved = <String>{};
          await showModalBottomSheet<void>(
            context: context,
            isScrollControlled: true,
            useSafeArea: true,
            enableDrag: false,
            isDismissible: false,
            builder: (_) => _ReviewSheet(items: items, api: api, saved: saved),
          );
          if (saved.isEmpty) return;
          refresh();
          if (!context.mounted || api != ref.read(apiClientProvider)) return;
          onSaved(saved);
          ScaffoldMessenger.of(context).showSnackBar(
            SnackBar(content: Text('${s.fileEdit('revised')} (${saved.length})')),
          );
        },
      ),
    );
  }
}

class _ReviewSheet extends ConsumerStatefulWidget {
  const _ReviewSheet({required this.items, required this.api, required this.saved});
  final List<TitleCandidate> items;
  final ApiClient api;
  final Set<String> saved;

  @override
  ConsumerState<_ReviewSheet> createState() => _ReviewSheetState();
}

class _ReviewSheetState extends ConsumerState<_ReviewSheet> {
  final _titles = <String>{};
  final _originals = <String>{};
  final _errors = <String, String>{};
  String _query = '';
  bool _busy = false;
  int _total = 0, _current = 0;

  Future<void> _save() async {
    if (_busy) return;
    FocusScope.of(context).unfocus();
    final keys = _titles.union(_originals);
    if (keys.isEmpty) return;
    setState(() {
      _busy = true;
      _total = keys.length;
      _current = 0;
      _query = '';
      _errors.clear();
    });
    for (final key in keys) {
      if (!mounted || ref.read(apiClientProvider) != widget.api) break;
      try {
        final result = await widget.api.postJson('/api/gallery/title-review', data: {
          'key': key,
          'confirmed': true,
          'title': _titles.contains(key),
          'original': _originals.contains(key),
        });
        if (result['success'] == true) {
          widget.saved.add(key);
          _titles.remove(key);
          _originals.remove(key);
        } else {
          _errors[key] = result['error']?.toString() ?? 'failed';
        }
      } catch (_) {
        _errors[key] = 'failed';
      }
      if (mounted) setState(() => _current++);
    }
    if (!mounted) return;
    setState(() => _busy = false);
    if (_errors.isEmpty) Navigator.pop(context);
  }

  @override
  Widget build(BuildContext context) {
    final s = ref.watch(stringsProvider);
    final selected = _titles.length + _originals.length;
    final visible = widget.items.where((item) => !widget.saved.contains(item.key) &&
        (_query.isEmpty || item.matches(_query))).toList();
    final text = Theme.of(context).textTheme;
    return PopScope(
      canPop: !_busy,
      child: SafeArea(
        child: Padding(
          padding: EdgeInsets.only(bottom: MediaQuery.viewInsetsOf(context).bottom),
          child: FractionallySizedBox(
            heightFactor: .92,
            child: Padding(
              padding: const EdgeInsets.fromLTRB(16, 8, 16, 10),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  Row(children: [
                    Expanded(child: Text(s.fileEdit('review'), style: text.titleLarge)),
                    CloseButton(onPressed: _busy ? () {} : () => Navigator.pop(context)),
                  ]),
                  if (!_busy && widget.items.length > 6)
                    TextField(
                      decoration: InputDecoration(
                        isDense: true, hintText: s.fileEdit('query'), prefixIcon: const Icon(Icons.search),
                      ),
                      onChanged: (q) => setState(() => _query = q.trim().toLowerCase()),
                    ),
                  if (_busy)
                    LinearProgressIndicator(value: _current / _total)
                  else if (_errors.isNotEmpty)
                    Text(s.fileEdit('incomplete'), style: TextStyle(color: Theme.of(context).colorScheme.error)),
                  Expanded(
                    child: ListView.builder(
                      keyboardDismissBehavior: ScrollViewKeyboardDismissBehavior.onDrag,
                      itemCount: visible.length + 1,
                      itemBuilder: (context, index) {
                        if (index == 0) {
                          return Padding(
                            padding: const EdgeInsets.symmetric(vertical: 10),
                            child: Text(s.fileEdit('policy'), style: text.bodySmall),
                          );
                        }
                        return _item(s, visible[index - 1]);
                      },
                    ),
                  ),
                  FilledButton(
                    key: const Key('save-title-review'),
                    onPressed: _busy || selected == 0 ? null : _save,
                    child: Text(_busy ? '$_current / $_total' : '${s.fileEdit('saveSelected')} ($selected)'),
                  ),
                ],
              ),
            ),
          ),
        ),
      ),
    );
  }

  Widget _item(AppStrings s, TitleCandidate item) {
    final theme = Theme.of(context);
    Widget option(bool original) {
      final selected = original ? _originals : _titles;
      final current = original ? item.original : item.title;
      final proposed = original ? item.proposedOriginal : item.proposed;
      final disk = original ? item.diskOriginal : item.diskTitle;
      return CheckboxListTile(
        key: ValueKey("${original ? 'original' : 'title'}-${item.key}"),
        dense: true,
        contentPadding: EdgeInsets.zero,
        controlAffinity: ListTileControlAffinity.leading,
        value: selected.contains(item.key),
        onChanged: _busy ? null : (v) => setState(() {
          if (v == true) {
            selected.add(item.key);
          } else {
            selected.remove(item.key);
          }
        }),
        title: Text(s.fileEdit(original ? 'originalLabel' : 'display')),
        subtitle: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Text("${s.fileEdit('current')} · ${current.isEmpty ? s.fileEdit('absent') : current}"),
            if (disk.isNotEmpty) Text('NFO · $disk'),
            const SizedBox(height: 4),
            Text("${s.fileEdit('proposed')} · $proposed",
                style: TextStyle(color: theme.colorScheme.primary, height: 1.42)),
          ],
        ),
      );
    }

    return Card(
      key: ValueKey(item.key),
      child: Padding(
        padding: const EdgeInsets.all(12),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Text([item.number, item.provider, if (item.suspect) s.fileEdit('suspect')].join(' · '),
                style: theme.textTheme.titleSmall),
            if (item.file.isNotEmpty) Text(item.file, style: theme.textTheme.bodySmall),
            if (item.proposed.isNotEmpty) option(false),
            if (item.proposedOriginal.isNotEmpty) option(true),
            if (_errors[item.key] case final error?)
              Text(switch (error) {
                'plan_expired' || 'changed' => s.fileEdit('stale'),
                'busy' => s.nameText('busy'),
                _ => s.nameText('failed'),
              }, style: TextStyle(color: theme.colorScheme.error)),
          ],
        ),
      ),
    );
  }
}
