part of 'downloads.dart';

const _formats = ['mp4', 'mkv', 'ts', 'auto'];

String _knownFormat(Object? value, {String fallback = 'mp4'}) =>
    _formats.contains(value) ? value as String : fallback;

bool _playlistLink(String value) =>
    Uri.tryParse(value.trim())?.path.toLowerCase().endsWith('.m3u8') ?? false;

final _defaultHlsFormat = Provider<String>((ref) {
  ref.watch(downloadsProvider);
  return ref.read(downloadsProvider.notifier)._preferredFormat;
});

/// Single-select. Source and requested output remain separate even after a probe.
class _FormatPicker extends ConsumerWidget {
  const _FormatPicker({
    required this.value,
    required this.onChanged,
    this.source,
  });
  final String value;
  final String? source;
  final ValueChanged<String>? onChanged;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final s = ref.watch(stringsProvider);
    final palette = OpenAverPalette.of(context);
    final converts = value != 'auto' && source != '.$value';
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Text(
          s.dl('output'),
          style: const TextStyle(fontSize: 14, fontWeight: FontWeight.w600),
        ),
        const SizedBox(height: 8),
        Material(
          color: palette.surfaceHigh,
          borderRadius: BorderRadius.circular(13),
          clipBehavior: Clip.antiAlias,
          child: Padding(
            padding: const EdgeInsets.all(4),
            child: Row(
              children: [
                for (final item in _formats)
                  Expanded(
                    child: Builder(
                      builder: (context) {
                        final selected = item == value;
                        final label = item == 'auto'
                            ? s.dl('asSource')
                            : item.toUpperCase();
                        final pick = onChanged == null
                            ? null
                            : () => onChanged!(item);
                        return Semantics(
                          button: true,
                          selected: selected,
                          inMutuallyExclusiveGroup: true,
                          child: Material(
                            color: selected
                                ? palette.accent.withValues(alpha: .17)
                                : Colors.transparent,
                            shape: RoundedRectangleBorder(
                              borderRadius: BorderRadius.circular(10),
                              side: selected
                                  ? BorderSide(color: palette.accent)
                                  : BorderSide.none,
                            ),
                            clipBehavior: Clip.antiAlias,
                            child: InkWell(
                              key: Key('hls-format-$item'),
                              onTap: pick,
                              child: ConstrainedBox(
                                constraints: const BoxConstraints(
                                  minHeight: 44,
                                ),
                                child: Padding(
                                  padding: const EdgeInsets.symmetric(
                                    horizontal: 6,
                                    vertical: 9,
                                  ),
                                  child: Center(
                                    child: FittedBox(
                                      fit: BoxFit.scaleDown,
                                      child: Row(
                                        mainAxisSize: MainAxisSize.min,
                                        children: [
                                          if (selected) ...[
                                            Icon(
                                              Icons.check_rounded,
                                              size: 17,
                                              color: palette.accent,
                                            ),
                                            const SizedBox(width: 4),
                                          ],
                                          Text(
                                            label,
                                            style: TextStyle(
                                              fontSize: 14,
                                              fontWeight: selected
                                                  ? FontWeight.w700
                                                  : FontWeight.w500,
                                              color: selected
                                                  ? palette.accent
                                                  : palette.textSecondary,
                                            ),
                                          ),
                                        ],
                                      ),
                                    ),
                                  ),
                                ),
                              ),
                            ),
                          ),
                        );
                      },
                    ),
                  ),
              ],
            ),
          ),
        ),
        const SizedBox(height: 6),
        Text(
          s.dl(converts ? 'remuxHint' : 'nativeHint'),
          style: TextStyle(
            color: palette.textSecondary,
            fontSize: 12,
            height: 1.45,
          ),
        ),
      ],
    );
  }
}

Future<void> _chooseOutput(
  BuildContext context,
  WidgetRef ref,
  Download job,
) async {
  final s = ref.read(stringsProvider);
  var selected = job.format;
  final choice = await showModalBottomSheet<String>(
    context: context,
    showDragHandle: true,
    useSafeArea: true,
    isScrollControlled: true,
    builder: (ctx) => StatefulBuilder(
      builder: (ctx, update) => SafeArea(
        top: false,
        child: SingleChildScrollView(
          padding: const EdgeInsets.fromLTRB(20, 0, 20, 20),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              Text(
                job.name,
                maxLines: 2,
                overflow: TextOverflow.ellipsis,
                style: Theme.of(ctx).textTheme.titleMedium,
              ),
              const SizedBox(height: 16),
              _FormatPicker(
                value: selected,
                source: job.sourceExt,
                onChanged: (v) => update(() => selected = v),
              ),
              const SizedBox(height: 16),
              FilledButton(
                key: const Key('save-hls-format'),
                onPressed: selected == job.format
                    ? null
                    : () => Navigator.pop(ctx, selected),
                child: Text(s.dl('saveOutput')),
              ),
            ],
          ),
        ),
      ),
    ),
  );
  if (choice == null || !context.mounted) return;
  final error = await ref.read(downloadsProvider.notifier).send('output', {
    'id': job.id,
    'hls_format': choice,
  });
  if (context.mounted && error != null) {
    ScaffoldMessenger.of(
      context,
    ).showSnackBar(SnackBar(content: Text(s.downloadError(error))));
  }
}
