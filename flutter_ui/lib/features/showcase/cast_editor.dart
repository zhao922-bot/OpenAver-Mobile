import 'package:flutter/foundation.dart' show listEquals;
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../core/actor_source_strings.dart';
import '../../core/api_client.dart';
import '../../core/app_providers.dart';
import 'actor_editor.dart';

const _path = '/api/showcase/video/cast';

class CastEditor extends ConsumerStatefulWidget {
  const CastEditor({
    super.key,
    required this.path,
    required this.onCastChanged,
  });
  final String path;
  final ValueChanged<List<String>> onCastChanged;

  @override
  ConsumerState<CastEditor> createState() => _CastEditorState();
}

class _CastEditorState extends ConsumerState<CastEditor> {
  final _controller = TextEditingController();
  late final ApiClient _api;
  Map<String, dynamic>? _card;
  bool _busy = false;
  String? _error;

  @override
  void initState() {
    super.initState();
    _api = ref.read(apiClientProvider);
    _load();
  }

  @override
  void dispose() {
    _controller.dispose();
    super.dispose();
  }

  bool get _current => mounted && ref.read(apiClientProvider) == _api;
  List<String> _field(String key) =>
      (_card?[key] as List? ?? const []).whereType<String>().toList();
  List<String> get _names => _controller.text
      .split(RegExp('[,，、\\n\\r]'))
      .map((n) => n.trim())
      .where((n) => n.isNotEmpty)
      .toSet()
      .toList();
  bool get _dirty => !listEquals(_names, _field('names'));

  Future<void> _load({bool refresh = false}) async {
    setState(() {
      _busy = true;
      _error = null;
    });
    final s = ref.read(stringsProvider);
    try {
      final result = await _api.getJson(
        _path,
        queryParameters: {'path': widget.path},
      );
      if (!_current) return;
      if (result['success'] != true) {
        _error = s.loadLibraryFailed;
        return;
      }
      _card = result;
      _controller.text = _field('names').join('\n');
      if (refresh) widget.onCastChanged(_field('display'));
    } catch (_) {
      if (_current) _error = s.loadLibraryFailed;
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _profile(String name) async {
    final s = ref.read(stringsProvider);
    if (_dirty) {
      ScaffoldMessenger.of(
        context,
      ).showSnackBar(SnackBar(content: Text(s.profileSaveFirst)));
      return;
    }
    var changed = false;
    await Navigator.of(context).push<void>(
      MaterialPageRoute(
        builder: (_) =>
            ActorEditor(name: name, onChanged: (_) => changed = true),
      ),
    );
    if (_current && changed) await _load(refresh: true);
  }

  Future<void> _save({bool restore = false}) async {
    if (!_current || _busy || _card == null) return;
    final s = ref.read(stringsProvider);
    final names = _names;
    if (restore || names.isEmpty) {
      final ok = await showDialog<bool>(
        context: context,
        builder: (ctx) => AlertDialog(
          title: Text(restore ? s.castReset : s.castEmpty),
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
      if (ok != true || !_current) return;
    }
    final refresh = ref
        .read(libraryRevisionProvider.notifier)
        .refreshOnCommit(_api);
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      final result = await _api.postJson(
        _path,
        data: {
          'path': widget.path,
          'revision': _card!['revision'],
          if (restore) 'restore': true else 'names': names,
        },
      );
      if (result['success'] == true) {
        if (mounted && _current) {
          widget.onCastChanged((result['display'] as List).cast<String>());
          Navigator.pop(context);
        }
        refresh();
      } else if (_current) {
        _error = switch (result['code']) {
          'invalid' => s.castInvalid,
          'stale' || 'missing' => s.profileStale,
          _ => s.saveFailed,
        };
      }
    } catch (_) {
      if (_current) _error = s.saveFailed;
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final s = ref.watch(stringsProvider);
    final theme = Theme.of(context);
    final names = _field('names');
    final before = (_card?['before'] as List? ?? const []).whereType<Map>().toList();
    final primary = _field('primary');
    final parts = (_card?['parts'] as int?) ?? 1;
    final hint = theme.textTheme.bodySmall?.copyWith(
      height: 1.55,
      color: theme.colorScheme.onSurfaceVariant,
    );
    return Scaffold(
      appBar: AppBar(
        leadingWidth: 88,
        leading: TextButton(
          onPressed: _busy ? null : () => Navigator.pop(context),
          child: Text(s.cancel),
        ),
        title: Text(s.editCast),
        actions: [
          TextButton(
            key: const Key('save-cast'),
            onPressed: _busy || !_dirty ? null : () => _save(),
            child: Text(s.save),
          ),
        ],
      ),
      body: SafeArea(
        child: ListView(
          padding: const EdgeInsets.fromLTRB(18, 12, 18, 24),
          children: [
            if (_busy) const LinearProgressIndicator(),
            if (_error != null)
              TextButton(
                onPressed: _busy ? null : () => _load(refresh: true),
                child: Text(
                  '$_error · ${s.retry}',
                  style: TextStyle(color: theme.colorScheme.error),
                ),
              ),
            if (_card != null) ...[
              Text(
                s.castOrigin(_card?['source']?.toString() ?? ''),
                key: const Key('cast-source'),
                style: theme.textTheme.titleSmall,
              ),
              const SizedBox(height: 6),
              Text(s.editCastHint, style: hint),
              if (_card?['source']=='unknown' && names.isNotEmpty)
                Text(s.castUnknownHint,style:hint),
              if (parts > 1)
                Text(s.castParts(parts), style: theme.textTheme.labelLarge),
              const SizedBox(height: 16),
              TextField(
                key: const Key('cast-names'),
                controller: _controller,
                enabled: !_busy,
                minLines: 3,
                maxLines: 8,
                onChanged: (_) => setState(() {}),
                keyboardType: TextInputType.multiline,
                decoration: InputDecoration(
                  labelText: s.actresses,
                  border: const OutlineInputBorder(),
                ),
              ),
              if (before.isNotEmpty) ...[
                const SizedBox(height:12),
                Text(s.castBefore,style:theme.textTheme.titleSmall),
                for (final (i,credit) in before.indexed) ...[
                  Text([if(before.length>1)'#${i+1}',s.castOrigin(credit['source']?.toString()??'')].join(' · '),style:hint),
                  Text((credit['names'] as List?)?.isNotEmpty==true?(credit['names'] as List).join(' · '):'—'),
                  if (credit['source']=='unknown') Text(s.castUnknownHint,style:hint),
                ],
              ],
              if (_card?['custom'] == true)
                Align(
                  alignment: Alignment.centerLeft,
                  child: TextButton.icon(
                    key: const Key('reset-cast'),
                    icon: const Icon(Icons.restore_rounded),
                    label: Text(s.castReset),
                    onPressed: _busy ? null : () => _save(restore: true),
                  ),
                ),
              if (names.isNotEmpty) ...[
                const Divider(height: 34),
                Text(s.castAliases, style: theme.textTheme.titleMedium),
                const SizedBox(height: 6),
                Text(s.castAliasesHint, style: hint),
                const SizedBox(height: 8),
                for (final (i, raw) in names.indexed)
                  ListTile(
                    contentPadding: EdgeInsets.zero,
                    leading: const Icon(Icons.person_outline_rounded),
                    title: Text(
                      i >= primary.length || raw == primary[i]
                          ? raw
                          : '$raw → ${primary[i]}',
                    ),
                    trailing: const Icon(Icons.chevron_right_rounded),
                    onTap: _busy
                        ? null
                        : () => _profile(i < primary.length ? primary[i] : raw),
                  ),
              ],
            ],
          ],
        ),
      ),
    );
  }
}
