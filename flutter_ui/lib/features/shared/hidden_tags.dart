import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../core/api_client.dart';
import '../../core/app_providers.dart';

/// Existing detail routes keep a local playlist. Mask already materialized
/// chips while the revised library loads fresh records from the server.
class TagMaskNotifier extends Notifier<Set<String>> {
  @override
  Set<String> build() {
    ref.watch(apiClientProvider);
    return const {};
  }

  Future<List<String>> update(
    ApiClient api, {
    List<String> add = const [],
    List<String> remove = const [],
  }) async {
    final owner = ref;
    final refresh = owner
        .read(libraryRevisionProvider.notifier)
        .refreshOnCommit(api);
    final changed = add.isNotEmpty || remove.isNotEmpty;
    final data = changed
        ? await api.postJson(
            '/api/tags/hidden',
            data: {
              if (add.isNotEmpty) 'add': add,
              if (remove.isNotEmpty) 'remove': remove,
            },
          )
        : await api.getJson('/api/tags/hidden');
    if (data['success'] != true ||
        data['entries'] is! List ||
        data['effective'] is! List) {
      throw const FormatException('Invalid tag response');
    }
    final entries = (data['entries'] as List).cast<String>();
    if (owner.mounted && owner.read(apiClientProvider) == api) {
      state = (data['effective'] as List).cast<String>().toSet();
      if (changed) {
        final selected = owner.read(showcaseTagFilterProvider);
        if (selected != null && state.contains(selected.trim().toLowerCase())) {
          owner.read(showcaseTagFilterProvider.notifier).setTag(null);
        }
        refresh();
      }
    }
    return entries;
  }
}

final tagMaskProvider = NotifierProvider<TagMaskNotifier, Set<String>>(
  TagMaskNotifier.new,
);

// Re-read the most frequent visible tags after every blacklist change.
// A failed hint request must not block manual editing or restoring entries.
final _commonTagsProvider = FutureProvider.autoDispose<List<String>>((
  ref,
) async {
  ref.watch(tagMaskProvider);
  final data = await ref
      .watch(apiClientProvider)
      .getJson('/api/tags/top', queryParameters: {'limit': 12, 'min_count': 1});
  return (data['items'] as List? ?? const [])
      .whereType<Map>()
      .map((item) => item['tag'])
      .whereType<String>()
      .where((t) => t.trim().isNotEmpty && t.length <= 120)
      .toList();
});

class HiddenTagsPage extends ConsumerStatefulWidget {
  const HiddenTagsPage({super.key});

  @override
  ConsumerState<HiddenTagsPage> createState() => _HiddenTagsState();
}

class _HiddenTagsState extends ConsumerState<HiddenTagsPage> {
  final _text = TextEditingController();
  List<String>? _entries;
  String? _error;
  bool _busy = false;

  @override
  void initState() {
    super.initState();
    _update();
  }

  @override
  void dispose() {
    _text.dispose();
    super.dispose();
  }

  Future<void> _update({
    List<String> add = const [],
    List<String> remove = const [],
    bool clearInput = false,
  }) async {
    if (_busy) return;
    final s = ref.read(stringsProvider);
    if (add.length + remove.length > 500 || add.any((e) => e.length > 120)) {
      setState(() => _error = s.tagBatchError);
      return;
    }
    setState(() {
      _busy = true;
      _error = null;
    });
    final api = ref.read(apiClientProvider);
    try {
      final changed = await ref
          .read(tagMaskProvider.notifier)
          .update(api, add: add, remove: remove);
      if (!mounted || api != ref.read(apiClientProvider)) return;
      if (clearInput) _text.clear();
      _entries = changed;
    } catch (_) {
      _error = s.saveFailed;
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _clear() async {
    final s = ref.read(stringsProvider);
    final confirmed = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: Text(s.tagShowAll),
        content: Text(s.tagMaskAbout),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(ctx),
            child: Text(s.cancel),
          ),
          FilledButton(
            onPressed: () => Navigator.pop(ctx, true),
            child: Text(s.confirm),
          ),
        ],
      ),
    );
    if (mounted && confirmed == true) {
      final entries = _entries!;
      for (var i = 0; i < entries.length && mounted; i += 500) {
        await _update(remove: entries.skip(i).take(500).toList());
        if (_error != null) break;
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    final s = ref.watch(stringsProvider);
    final blocked = ref.watch(tagMaskProvider);
    final suggestions = _entries == null
        ? const <String>[]
        : ref.watch(_commonTagsProvider).asData?.value ?? const <String>[];
    final enabled = _entries != null && !_busy;
    final theme = Theme.of(context);
    final tags = _entries ?? const <String>[];
    return Scaffold(
      appBar: AppBar(title: Text(s.tagBlacklist)),
      body: SafeArea(
        child: ListView(
          padding: const EdgeInsets.fromLTRB(18, 6, 18, 28),
          children: [
            Text(
              s.tagMaskAbout,
              style: theme.textTheme.bodyMedium?.copyWith(height: 1.55),
            ),
            const SizedBox(height: 18),
            TextField(
              controller: _text,
              enabled: enabled,
              minLines: 1,
              maxLines: 4,
              decoration: InputDecoration(
                hintText: s.tagBatchHint,
                hintMaxLines: 2,
                border: const OutlineInputBorder(),
              ),
            ),
            const SizedBox(height: 10),
            FilledButton.icon(
              onPressed: !enabled
                  ? null
                  : () {
                      final add = _text.text
                          .split(RegExp(r'[,，、\r\n;；]'))
                          .map((t) => t.trim())
                          .where((t) => t.isNotEmpty)
                          .toList();
                      if (add.isNotEmpty) _update(add: add, clearInput: true);
                    },
              icon: const Icon(Icons.add_rounded),
              label: Text(s.add),
            ),
            if (_busy) const LinearProgressIndicator(),
            if (_error != null)
              Row(
                children: [
                  Expanded(
                    child: Text(
                      _error!,
                      style: TextStyle(color: theme.colorScheme.error),
                    ),
                  ),
                  TextButton(onPressed: () => _update(), child: Text(s.retry)),
                ],
              ),
            if (suggestions.isNotEmpty) ...[
              const SizedBox(height: 16),
              Text(s.tagSuggestions, style: theme.textTheme.titleSmall),
              const SizedBox(height: 6),
              Wrap(
                spacing: 7,
                children: [
                  for (final t in suggestions)
                    if (!blocked.contains(t.toLowerCase()))
                      ActionChip(
                        label: Text(t, overflow: TextOverflow.ellipsis),
                        onPressed: !enabled ? null : () => _update(add: [t]),
                      ),
                ],
              ),
            ],
            const Divider(height: 30),
            Row(
              children: [
                Expanded(
                  child: Text(
                    '${s.tagBlacklist} (${tags.length})',
                    style: theme.textTheme.titleMedium,
                  ),
                ),
                if (tags.isNotEmpty)
                  TextButton(
                    onPressed: enabled ? _clear : null,
                    child: Text(s.clear),
                  ),
              ],
            ),
            if (enabled && tags.isEmpty)
              Padding(
                padding: const EdgeInsets.symmetric(vertical: 24),
                child: Center(child: Text(s.tagEmptyMask)),
              ),
            Wrap(
              spacing: 7,
              runSpacing: 3,
              children: [
                for (final t in tags)
                  InputChip(
                    label: Text(t, overflow: TextOverflow.ellipsis),
                    onDeleted: !enabled ? null : () => _update(remove: [t]),
                  ),
              ],
            ),
          ],
        ),
      ),
    );
  }
}
