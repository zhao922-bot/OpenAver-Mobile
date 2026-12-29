part of 'downloads.dart';

typedef _Limits = ({int rate, int files, int threads});

String _limitName(int rate, String free) {
  if (rate == 0) return free;
  if (rate % 1024 == 0) return '${rate ~/ 1024} MB/s';
  return '$rate KB/s';
}

class _DownloadSettingsBar extends ConsumerWidget {
  const _DownloadSettingsBar();

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final s = ref.watch(stringsProvider);
    final palette = OpenAverPalette.of(context);
    final jobs = ref.watch(downloadsProvider);
    final limits = ref.read(downloadsProvider.notifier)._limits;
    final speed = jobs
        .where((e) => e.active)
        .fold<int>(0, (n, job) => n + job.speed);
    final caption = limits == null
        ? s.dl('limits')
        : limits.rate == 0
        ? s.dl('unlimited')
        : s.downloadCap(_limitName(limits.rate, s.dl('unlimited')));
    return Padding(
      padding: const EdgeInsets.fromLTRB(14, 4, 14, 8),
      child: Material(
        color: palette.accent.withValues(alpha: .10),
        borderRadius: BorderRadius.circular(16),
        clipBehavior: Clip.antiAlias,
        child: InkWell(
          key: const Key('download-settings'),
          onTap: () async {
            var current = limits;
            if (current == null) {
              final queue = ref.read(downloadsProvider.notifier);
              await queue.send('list');
              if (!context.mounted) return;
              current = queue._limits;
              if (current == null) {
                ScaffoldMessenger.of(
                  context,
                ).showSnackBar(SnackBar(content: Text(s.downloadError('io'))));
                return;
              }
            }
            final initial = current;
            await showModalBottomSheet<void>(
              context: context,
              useSafeArea: true,
              isScrollControlled: true,
              showDragHandle: true,
              builder: (_) => _DownloadSettingsSheet(initial),
            );
          },
          child: Padding(
            padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 12),
            child: Row(
              children: [
                Icon(Icons.speed_rounded, color: palette.accent),
                const SizedBox(width: 12),
                Expanded(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text(
                        speed > 0 ? '${_bytes(speed)}/s  ·  $caption' : caption,
                        style: const TextStyle(fontWeight: FontWeight.w600),
                      ),
                      if (limits != null) ...[
                        const SizedBox(height: 3),
                        Text(
                          s.downloadSummary(limits.files, limits.threads),
                          style: TextStyle(
                            color: palette.textSecondary,
                            fontSize: 12,
                          ),
                        ),
                      ],
                    ],
                  ),
                ),
                const SizedBox(width: 8),
                Icon(
                  Icons.tune_rounded,
                  color: palette.accent,
                  semanticLabel: s.dl('limits'),
                ),
              ],
            ),
          ),
        ),
      ),
    );
  }
}

class _DownloadSettingsSheet extends ConsumerStatefulWidget {
  const _DownloadSettingsSheet(this.initial);
  final _Limits initial;

  @override
  ConsumerState<_DownloadSettingsSheet> createState() =>
      _DownloadSettingsSheetState();
}

class _DownloadSettingsSheetState
    extends ConsumerState<_DownloadSettingsSheet> {
  late final _speed = TextEditingController(
    text: widget.initial.rate.toString(),
  );
  late int _files = widget.initial.files;
  late int _threads = widget.initial.threads;
  bool _busy = false;
  String? _error;
  int? get _rate => int.tryParse(_speed.text.trim());

  @override
  void dispose() {
    _speed.dispose();
    super.dispose();
  }

  Future<void> _save() async {
    if (_busy) return;
    final rate = _rate;
    if (rate == null || rate < 0 || rate > 1048576) {
      setState(() => _error = 'settings');
      return;
    }
    FocusScope.of(context).unfocus();
    setState(() {
      _busy = true;
      _error = null;
    });
    final error = await ref.read(downloadsProvider.notifier).send('settings', {
      'limit_kib': rate,
      'max_files': _files,
      'threads': _threads,
    });
    if (!mounted) return;
    if (error == null) {
      Navigator.pop(context);
    } else {
      setState(() {
        _busy = false;
        _error = error;
      });
    }
  }

  @override
  Widget build(BuildContext context) {
    final s = ref.watch(stringsProvider);
    final palette = OpenAverPalette.of(context);
    Widget count(String id, int value, int max, ValueChanged<int> onChanged) {
      final label = s.dl(id);
      return Row(
        children: [
          Expanded(
            child: Text(
              label,
              style: const TextStyle(fontWeight: FontWeight.w500),
            ),
          ),
          IconButton.filledTonal(
            key: Key('$id-minus'),
            tooltip: '$label −1',
            onPressed: value <= 1 || _busy
                ? null
                : () => setState(() => onChanged(value - 1)),
            icon: const Icon(Icons.remove_rounded, size: 18),
          ),
          SizedBox(
            width: 38,
            child: Text(
              '$value',
              textAlign: TextAlign.center,
              style: const TextStyle(fontWeight: FontWeight.w600, fontSize: 16),
            ),
          ),
          IconButton.filledTonal(
            key: Key('$id-plus'),
            tooltip: '$label +1',
            onPressed: value >= max || _busy
                ? null
                : () => setState(() => onChanged(value + 1)),
            icon: const Icon(Icons.add_rounded, size: 18),
          ),
        ],
      );
    }

    return Padding(
      padding: EdgeInsets.only(bottom: MediaQuery.viewInsetsOf(context).bottom),
      child: SafeArea(
        top: false,
        child: SingleChildScrollView(
          padding: const EdgeInsets.fromLTRB(20, 0, 20, 20),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              Text(
                s.dl('limits'),
                style: Theme.of(context).textTheme.titleLarge,
              ),
              const SizedBox(height: 20),
              TextField(
                controller: _speed,
                key: const Key('download-speed'),
                enabled: !_busy,
                keyboardType: TextInputType.number,
                inputFormatters: [
                  FilteringTextInputFormatter.digitsOnly,
                  LengthLimitingTextInputFormatter(7),
                ],
                onChanged: (_) => setState(() => _error = null),
                onTap: () => _speed.selection = TextSelection(
                  baseOffset: 0,
                  extentOffset: _speed.text.length,
                ),
                decoration: InputDecoration(
                  labelText: s.dl('rate'),
                  suffixText: 'KB/s',
                  helperText: s.dl('speedHint'),
                  helperMaxLines: 3,
                  errorMaxLines: 3,
                  errorText: _error == null ? null : s.downloadError(_error!),
                ),
              ),
              const SizedBox(height: 8),
              Wrap(
                spacing: 7,
                runSpacing: 2,
                children: [
                  for (final rate in const [0, 512, 1024, 5120])
                    ChoiceChip(
                      key: Key('limit-$rate'),
                      selected: _rate == rate,
                      showCheckmark: false,
                      label: Text(
                        _limitName(rate, s.dl('unlimited')),
                        style: const TextStyle(fontSize: 12),
                      ),
                      labelPadding: const EdgeInsets.symmetric(horizontal: 3),
                      onSelected: _busy
                          ? null
                          : (_) {
                              FocusScope.of(context).unfocus();
                              setState(() {
                                _speed.text = '$rate';
                                _error = null;
                              });
                            },
                    ),
                ],
              ),
              const SizedBox(height: 8),
              count('files', _files, 6, (v) => _files = v),
              const SizedBox(height: 4),
              count('threads', _threads, 16, (v) => _threads = v),
              const SizedBox(height: 12),
              Text(
                s.dl('limitHelp'),
                style: TextStyle(
                  fontSize: 12,
                  height: 1.55,
                  color: palette.textSecondary,
                ),
              ),
              const SizedBox(height: 18),
              FilledButton(
                key: const Key('save-download-settings'),
                onPressed: _busy ? null : _save,
                child: Text(s.save),
              ),
            ],
          ),
        ),
      ),
    );
  }
}
