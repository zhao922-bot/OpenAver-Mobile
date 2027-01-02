import 'package:flutter/material.dart';
import '../../core/app_theme.dart';
import '../../core/l10n.dart';
import '../../core/media_strings.dart';
import '../../core/models/video_item.dart';
export '../../core/media_strings.dart';

int restoreCardIndex(
  List<VideoItem> before,
  int previous,
  List<VideoItem> after, {
  int? fallback,
}) {
  if (after.isEmpty || before.isEmpty) return 0;
  final old = before[previous];
  var i = after.indexWhere((v) => v.containsPath(old.path));
  if (i >= 0) return i;
  if (old.number.isNotEmpty) {
    // After an approved rename a path may change while the ID stays the same.
    final matches = after.indexed
        .where((pair) => pair.$2.number == old.number)
        .take(2)
        .toList();
    if (matches.length == 1) return matches.first.$1;
  }
  for (final adjacent in [previous + 1, previous - 1]) {
    if (adjacent < 0 || adjacent >= before.length) continue;
    i = after.indexWhere((v) => v.containsPath(before[adjacent].path));
    if (i >= 0) return i;
  }
  return (fallback ?? previous).clamp(0, after.length - 1);
}

Future<String?> showMediaOptions(
  BuildContext context,
  AppStrings s,
  String current,
  ValueNotifier<LibraryReadStatus> status,
  VoidCallback retry,
) {
  return showModalBottomSheet<String>(
    context: context,
    isScrollControlled: true,
    useSafeArea: true,
    showDragHandle: true,
    builder: (context) {
      final colors = OpenAverPalette.of(context);
      return SingleChildScrollView(
        padding: const EdgeInsets.fromLTRB(20, 0, 20, 24),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          mainAxisSize: MainAxisSize.min,
          children: [
            Text(
              s.qualityFilter,
              style: Theme.of(context).textTheme.titleLarge,
            ),
            const SizedBox(height: 12),
            Wrap(
              spacing: 9,
              runSpacing: 6,
              children: [
                for (final q in const [
                  '',
                  'SD',
                  'HD',
                  'FHD',
                  '2K',
                  '4K',
                  '8K',
                  'unknown',
                ])
                  ChoiceChip(
                    label: Text(
                      q.isEmpty
                          ? s.allVideos
                          : q == 'unknown'
                          ? s.unmeasured
                          : q,
                    ),
                    selected: current == q,
                    onSelected: (_) => Navigator.pop(context, q),
                  ),
              ],
            ),
            const Divider(height: 32),
            Text(s.fileInfo, style: Theme.of(context).textTheme.titleMedium),
            const SizedBox(height: 8),
            ValueListenableBuilder<LibraryReadStatus>(
              valueListenable: status,
              builder: (_, state, _) => Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  if (state.total > 0) ...[
                    LinearProgressIndicator(
                      value: (state.total - state.pending) / state.total,
                      borderRadius: BorderRadius.circular(6),
                      minHeight: 5,
                    ),
                    const SizedBox(height: 9),
                  ],
                  Text(
                    state.summary(s),
                    style: TextStyle(fontSize: 13, color: colors.textMuted),
                  ),
                  if (state.failed > 0)
                    Align(
                      alignment: Alignment.centerLeft,
                      child: TextButton.icon(
                        onPressed: () {
                          Navigator.pop(context);
                          retry();
                        },
                        icon: const Icon(Icons.refresh_rounded),
                        label: Text(s.retryFailedFiles),
                      ),
                    ),
                ],
              ),
            ),
            const SizedBox(height: 7),
            Text(
              s.fileHint,
              style: TextStyle(
                fontSize: 13,
                height: 1.55,
                color: colors.textMuted,
              ),
            ),
          ],
        ),
      );
    },
  );
}

class EditionPicker extends StatelessWidget {
  const EditionPicker({
    super.key,
    required this.item,
    required this.strings,
    required this.onSelected,
  });
  final VideoItem item;
  final AppStrings strings;
  final ValueChanged<VideoItem>? onSelected;

  @override
  Widget build(BuildContext context) {
    final choices = [item, ...item.otherVersions]
      ..sort((a, b) => a.path.compareTo(b.path));
    final colors = OpenAverPalette.of(context);
    String label(VideoItem e) => [
      if (e.media.tier.isNotEmpty) e.media.tier,
      if (e.isSubtitledEdition) strings.subtitleEdition,
      if (e.media.codec.isNotEmpty) e.media.codec,
      if (e.isMultipart) '${e.partPaths.length}P',
      if (e.formattedSize.isNotEmpty) e.formattedSize,
    ].join(' · ');
    final names = choices.map(label).toList();
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Text(
          '${strings.choice}  ·  ${choices.length}',
          style: TextStyle(
            fontWeight: FontWeight.w600,
            color: colors.textMuted,
            fontSize: 12,
          ),
        ),
        const SizedBox(height: 5),
        Wrap(
          spacing: 8,
          runSpacing: 4,
          children: [
            for (final (i, e) in choices.indexed)
              Tooltip(
                message: e.filename,
                child: ChoiceChip(
                  key: ValueKey('version:${e.path}'),
                  label: Text(
                    names[i].isEmpty ||
                            names.where((n) => n == names[i]).length > 1
                        ? '${i + 1} · ${e.filename}'
                        : names[i],
                    maxLines: 2,
                    overflow: TextOverflow.ellipsis,
                  ),
                  selected: item.path == e.path,
                  onSelected: onSelected == null
                      ? null
                      : (v) {
                          if (v) onSelected!(e);
                        },
                ),
              ),
          ],
        ),
        const SizedBox(height: 4),
        Text(
          item.filename,
          maxLines: 2,
          overflow: TextOverflow.ellipsis,
          style: TextStyle(fontSize: 12, color: colors.textMuted),
        ),
      ],
    );
  }
}
