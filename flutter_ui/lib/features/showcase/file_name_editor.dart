import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../core/app_providers.dart';
import '../../core/download_strings.dart';
import '../../core/file_edit_strings.dart';
import '../../core/models/video_item.dart';
import '../../core/name_check_strings.dart';
import '../../core/native_bridge.dart';
import '../scanner/title_review.dart';
import '../downloads/downloads.dart' show cleanName, downloadStemBytes, downloadsProvider;

/// The server resolves the exact edition from the library. The only write
/// request carries a one-use preview ID, never a list of client paths.
class FileNameEditor extends ConsumerStatefulWidget {
  const FileNameEditor({super.key, required this.video});
  final VideoItem video;

  @override
  ConsumerState<FileNameEditor> createState() => _FileNameEditorState();
}

class _FileNameEditorState extends ConsumerState<FileNameEditor> {
  final _controller = TextEditingController();
  bool _folder = false, _busy = false;
  Map<String, dynamic>? _preview;
  String? _error;

  @override
  void initState() {
    super.initState();
    final path = widget.video.path;
    // OpenAver file URIs escape percent signs only. A literal '#' is part
    // of a local filename, not a URI fragment.
    final file = path.startsWith('content:')
        ? (Uri.tryParse(path)?.pathSegments.lastOrNull ?? path).split('/').last
        : path.split('/').last.replaceAll('%25', '%');
    _controller.text = file.replaceFirst(RegExp(r'\.[^.]+$'), '');
  }

  @override
  void dispose() {
    _controller.dispose();
    super.dispose();
  }

  void _invalidate() {
    _preview = null;
    _error = null;
  }

  void _use(String text) {
    final num = widget.video.number;
    final clean = cleanName(text);
    _controller.text = (num.isEmpty || clean.toUpperCase().startsWith(num.toUpperCase()))
        ? clean
        : '$num $clean';
    setState(_invalidate);
  }

  Future<void> _submit() async {
    if (_busy) return;
    final plan = _preview;
    final apply = plan != null;
    final api = ref.read(apiClientProvider);
    final downloads = ref.read(downloadsProvider.notifier);
    final refresh = ref.read(libraryRevisionProvider.notifier).refreshOnCommit(api);
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      if (apply && await downloads.send('list') != null) {
        if (mounted) setState(() => _error = 'busy');
        return;
      }
      if (!mounted || api != ref.read(apiClientProvider)) return;
      final res = await api.postJson(
        '/api/gallery/name-check/${apply ? 'file-apply' : 'file-preview'}',
        data: apply
          ? {'plan_id': plan['plan_id'], 'confirmed': true}
          : {'file_path': widget.video.path, 'title': _controller.text.trim(), 'rename_folder': _folder},
      );
      if (res['success'] != true) {
        if (mounted) {
          setState(() {
            _preview = null;
            _error = res['error']?.toString() ?? 'failed';
          });
        }
        return;
      }
      if (apply) {
        final moved = await NativeBridge.instance.movePlaybackPositions(res['paths']);
        if (mounted && api == ref.read(apiClientProvider) && res['paths'] is Map) {
          ref.read(batchTitleReviewsProvider.notifier).discardPaths((res['paths'] as Map).keys.whereType<String>());
        }
        refresh();
        await downloads.send('list');
        if (mounted) Navigator.pop(context, moved ? 'renamed' : 'progressError');
      } else if (mounted) {
        setState(() => _preview = res);
      }
    } catch (_) {
      if (apply) refresh();
      if (mounted) {
        setState(() {
          _preview = null;
          _error = 'failed';
        });
      }
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final strings = ref.watch(stringsProvider);
    final video = widget.video;
    final plan = _preview;
    final name = _controller.text.trim();
    final size = utf8.encode(name).length;
    final error = size > downloadStemBytes ? 'length' : _error;
    final theme = Theme.of(context);
    final List<Map> changes = [
      if (plan != null && plan['old_folder'] != plan['new_folder'])
        {'old': '${plan['old_folder']}/', 'new': '${plan['new_folder']}/'},
      if (plan != null)
        for (final field in ['files', 'sidecars']) ...(plan[field] as List? ?? []).whereType<Map>(),
    ];
    return PopScope(
      canPop: !_busy,
      child: SafeArea(
        child: SingleChildScrollView(
          padding: EdgeInsets.fromLTRB(20, 12, 20, MediaQuery.viewInsetsOf(context).bottom + 18),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            mainAxisSize: MainAxisSize.min,
            children: [
              Row(children: [
                Expanded(child: Text(strings.fileEdit('rename'), style: theme.textTheme.titleLarge)),
                IconButton(onPressed: _busy ? null : () => Navigator.pop(context),
                  tooltip: strings.close, icon: const Icon(Icons.close_rounded)),
              ]),
              const SizedBox(height: 10),
              TextField(
                key: const Key('filename-input'),
                controller: _controller,
                minLines: 1,
                maxLines: 6,
                enabled: !_busy,
                decoration: InputDecoration(
                  labelText: strings.fileEdit('name'),
                  counterText: '$size/$downloadStemBytes B',
                ),
                onChanged: (_) => setState(_invalidate),
              ),
              Wrap(spacing: 8, children: [
                if (video.title.isNotEmpty)
                  ActionChip(label: Text(strings.fileEdit('fromTitle')),
                    onPressed: _busy ? null : () => _use(video.title)),
                if (video.originalTitle.isNotEmpty && video.title != video.originalTitle)
                  ActionChip(label: Text(strings.fileEdit('fromOriginal')),
                    onPressed: _busy ? null : () => _use(video.originalTitle)),
              ]),
              SwitchListTile.adaptive(
                contentPadding: EdgeInsets.zero,
                value: _folder,
                title: Text(strings.fileEdit('alsoFolder')),
                onChanged: _busy ? null : (value) => setState(() {
                  _folder = value;
                  _invalidate();
                }),
              ),
              Text(strings.fileEdit('scope'), style: theme.textTheme.bodySmall),
              for (final item in changes)
                Padding(padding: const EdgeInsets.only(top: 12), child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(item['old'].toString(), style: theme.textTheme.bodySmall),
                    Text('→ ${item['new']}', style: TextStyle(color: theme.colorScheme.primary)),
                  ],
                )),
              if (error != null)
                Padding(
                  padding: const EdgeInsets.only(top: 12),
                  child: Text(switch (error) {
                    'invalid' || 'unchanged' => strings.fileEdit(error),
                    'length' => strings.dl('diskLong'),
                    'shared' when _folder => strings.fileEdit('sharedFolder'),
                    'busy' || 'collision' || 'number' || 'readonly' || 'location' || 'shared' ||
                    'rollback_failed' || 'changed' => strings.nameText(error),
                    'plan_expired' || 'selection' => strings.nameText('changed'),
                    _ => strings.nameText('failed'),
                  }, style: TextStyle(color: theme.colorScheme.error)),
                ),
              const SizedBox(height: 16),
              FilledButton.icon(
                key: Key(plan == null ? 'preview-file-rename' : 'apply-file-rename'),
                onPressed: _busy || name.isEmpty || size > downloadStemBytes ? null : _submit,
                icon: _busy
                    ? const SizedBox.square(dimension: 18, child: CircularProgressIndicator(strokeWidth: 2))
                    : Icon(plan == null ? Icons.preview_rounded : Icons.check_rounded),
                label: Text(strings.fileEdit(plan == null ? 'preview' : 'confirm')),
              ),
            ],
          ),
        ),
      ),
    );
  }
}
