part of 'downloads.dart';

bool _validVideoUrl(String value) {
  final uri = Uri.tryParse(value);
  return isDirectLink(value) &&
      uri != null &&
      uri.host.isNotEmpty &&
      uri.userInfo.isEmpty &&
      !RegExp(r'[\x00-\x20\\]').hasMatch(value);
}

class _DownloadLink extends ConsumerStatefulWidget {
  const _DownloadLink({
    required this.controller,
    required this.onChanged,
    required this.enabled,
    this.previousId,
    this.onExtension,
  });
  final TextEditingController controller;
  final ValueChanged<String> onChanged;
  final bool enabled;
  final String? previousId;
  final void Function(String? ext, bool hls, int size)? onExtension;

  @override
  ConsumerState<_DownloadLink> createState() => _DownloadLinkState();
}

class _DownloadLinkState extends ConsumerState<_DownloadLink> {
  bool _checking = false;
  String? _error, _result, _cipher;
  List<(IconData, String)> _facts = const [];

  String _clock(int ms) {
    final t = Duration(seconds: (ms / 1000).round());
    String pad(int n) => n.toString().padLeft(2, '0');
    return [
      if (t.inHours > 0) t.inHours.toString(),
      pad(t.inMinutes % 60),
      pad(t.inSeconds % 60),
    ].join(':');
  }

  void _change(String value) {
    setState(() {
      _error = null;
      _result = null;
      _cipher = null;
      _facts = const [];
    });
    widget.onExtension?.call(null, false, 0);
    widget.onChanged(value);
  }

  Future<void> _probe() async {
    final value = widget.controller.text.trim();
    final old = widget.previousId;
    if (_checking) return;
    if (!(value.isEmpty && old != null) && !_validVideoUrl(value)) {
      setState(() => _error = 'url');
      return;
    }
    FocusScope.of(context).unfocus();
    widget.onExtension?.call(null, false, 0);
    setState(() {
      _checking = true;
      _error = null;
      _result = null;
      _cipher = null;
      _facts = const [];
    });
    try {
      final reply = await NativeBridge.instance.videoDownloads({
        'op': 'probe',
        if (value.isEmpty) 'id': old else 'url': value,
      });
      if (!mounted || widget.controller.text.trim() != value) return;
      if (reply['error'] case final String code) {
        _error = code;
        _cipher = reply['cipher'] as String?;
      } else {
        final kind = reply['kind'];
        final ext = reply['ext'] as String?;
        if (ext != null && RegExp(r'^\.[a-z0-9]{2,5}$').hasMatch(ext)) {
          widget.onExtension?.call(
            ext,
            kind == 'HLS',
            (reply['bytes'] ?? reply['estimate'] ?? 0) as int,
          );
        }
        final size = reply['bytes'] as int? ?? 0;
        if (kind == 'HLS') {
          final duration = reply['duration_ms'] as int? ?? 0;
          final estimate = reply['estimate'] as int? ?? 0;
          _facts = [
            if (duration > 0) (Icons.schedule_rounded, _clock(duration)),
            if (size > 0)
              (Icons.storage_rounded, _bytes(size))
            else if (estimate > 0)
              (Icons.storage_rounded, '≈ ${_bytes(estimate)}'),
            if (reply['cipher'] == 'AES-128')
              (Icons.lock_outline_rounded, 'AES-128'),
          ];
        }
        _result = kind == 'HLS'
            ? 'M3U8 · ${ref.read(stringsProvider).downloadSegments(reply['segments'] as int)} · ${(ext ?? '').replaceFirst('.', '').toUpperCase()}'
            : size > 0
            ? '$kind · ${_bytes(size)}'
            : '$kind';
      }
    } catch (_) {
      if (mounted && widget.controller.text.trim() == value) _error = 'network';
    } finally {
      if (mounted) setState(() => _checking = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final s = ref.watch(stringsProvider);
    final palette = OpenAverPalette.of(context);
    final empty = widget.controller.text.trim().isEmpty;
    final previous = widget.previousId != null && empty;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        TextField(
          key: const Key('download-url'),
          controller: widget.controller,
          enabled: widget.enabled,
          maxLines: 2,
          minLines: 1,
          keyboardType: TextInputType.url,
          autocorrect: false,
          enableSuggestions: false,
          enableIMEPersonalizedLearning: false,
          textInputAction: TextInputAction.next,
          decoration: InputDecoration(
            labelText: s.dl('link'),
            hintText: 'https://…',
            suffixIcon: IconButton(
              tooltip: s.dl('paste'),
              icon: const Icon(Icons.content_paste_rounded, size: 20),
              onPressed: !widget.enabled
                  ? null
                  : () async {
                      final text = (await Clipboard.getData(
                        Clipboard.kTextPlain,
                      ))?.text?.trim();
                      if (!mounted || text == null || text.isEmpty) return;
                      widget.controller.text = text;
                      _change(text);
                    },
            ),
          ),
          onChanged: _change,
        ),
        if (!empty || previous)
          Row(
            children: [
              Expanded(
                child: Text(
                  _result ?? '',
                  style: TextStyle(fontSize: 12, color: palette.accent),
                ),
              ),
              TextButton.icon(
                key: const Key('check-download-link'),
                onPressed: !widget.enabled || _checking ? null : _probe,
                icon: _checking
                    ? const SizedBox.square(
                        dimension: 15,
                        child: CircularProgressIndicator(strokeWidth: 2),
                      )
                    : const Icon(Icons.link_rounded, size: 18),
                label: Text(s.dl(previous ? 'checkOld' : 'check')),
              ),
            ],
          ),
        if (_facts.isNotEmpty)
          Padding(
            padding: const EdgeInsets.only(bottom: 6),
            child: Wrap(
              spacing: 16,
              runSpacing: 6,
              children: [
                for (final (icon, value) in _facts)
                  Row(
                    mainAxisSize: MainAxisSize.min,
                    children: [
                      Icon(icon, size: 15, color: palette.textSecondary),
                      const SizedBox(width: 5),
                      Text(
                        value,
                        style: TextStyle(
                          fontSize: 13,
                          color: palette.textSecondary,
                        ),
                      ),
                    ],
                  ),
              ],
            ),
          ),
        if (_error != null)
          Padding(
            padding: const EdgeInsets.only(bottom: 8),
            child: Text(
              s.downloadError(_error!, cipher: _cipher),
              style: TextStyle(color: palette.danger, fontSize: 13),
            ),
          ),
      ],
    );
  }
}

class _ReplaceLink extends ConsumerStatefulWidget {
  const _ReplaceLink(this.item);
  final Download item;

  @override
  ConsumerState<_ReplaceLink> createState() => _ReplaceLinkState();
}

class _ReplaceLinkState extends ConsumerState<_ReplaceLink> {
  final _link = TextEditingController();
  bool _busy = false;
  String? _error, _format, _source;
  bool _probedHls = false;
  bool get _isHls => _probedHls || _playlistLink(_link.text);
  String get _selection =>
      _format ??
      (widget.item.hls ? widget.item.format : ref.read(_defaultHlsFormat));

  @override
  void dispose() {
    _link.dispose();
    super.dispose();
  }

  Future<void> _apply() async {
    final url = _link.text.trim();
    if (_busy) return;
    if (!_validVideoUrl(url)) {
      setState(() => _error = 'url');
      return;
    }
    setState(() {
      _busy = true;
      _error = null;
    });
    final error = await ref.read(downloadsProvider.notifier).send('replace', {
      'id': widget.item.id,
      'url': url,
      if (_isHls) 'hls_format': _selection,
    });
    if (!mounted) return;
    if (error == null) {
      Navigator.of(context).pop();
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
                s.dl('replace'),
                style: Theme.of(context).textTheme.titleLarge,
              ),
              const SizedBox(height: 8),
              Text(
                widget.item.name,
                maxLines: 2,
                overflow: TextOverflow.ellipsis,
              ),
              const SizedBox(height: 16),
              _DownloadLink(
                controller: _link,
                previousId: widget.item.id,
                onChanged: (_) => setState(() => _error = null),
                enabled: !_busy,
                onExtension: (ext, hls, _) => setState(() {
                  _probedHls = hls;
                  _source = ext;
                }),
              ),
              if (_isHls && _link.text.trim().isNotEmpty) ...[
                _FormatPicker(
                  value: _selection,
                  source: _source,
                  onChanged: _busy ? null : (v) => setState(() => _format = v),
                ),
                const SizedBox(height: 14),
              ],
              Text(
                _error == null ? s.dl('replaceNote') : s.downloadError(_error!),
                style: TextStyle(
                  fontSize: 13,
                  color: _error == null
                      ? palette.textSecondary
                      : palette.danger,
                ),
              ),
              const SizedBox(height: 18),
              FilledButton.icon(
                key: const Key('apply-new-url'),
                onPressed: _busy || _link.text.trim().isEmpty ? null : _apply,
                icon: const Icon(Icons.download_rounded),
                label: Text(s.dl('replaceBegin')),
              ),
            ],
          ),
        ),
      ),
    );
  }
}
