import 'dart:typed_data';

import 'package:dio/dio.dart';
import 'package:flutter/material.dart';

import '../../core/api_client.dart';
import '../../core/l10n.dart';
import '../search/search_page.dart';

/// A preview only talks to the app's local server. The upload button is the
/// only path to /api/image-search. Neither filenames nor the source URI go there.
Future<void> findByFrame(
  BuildContext context,
  ApiClient api,
  AppStrings s,
  List<String> paths, {
  int initialPart = 0,
  Duration? position,
  Future<Uint8List?> Function()? capture,
}) async {
  if (paths.isEmpty) return;
  final number = await showModalBottomSheet<String>(
    context: context,
    useSafeArea: true,
    isScrollControlled: true,
    builder: (ctx) => _FramePicker(
      api: api,
      s: s,
      paths: paths,
      part: initialPart,
      position: position,
      capture: capture,
    ),
  );
  if (number == null || !context.mounted) return;
  await Navigator.of(context).push<void>(
    MaterialPageRoute(
      builder: (_) => Scaffold(
        appBar: AppBar(title: Text(number)),
        body: SearchPage(initialNumber: number),
      ),
    ),
  );
}

class _FramePicker extends StatefulWidget {
  const _FramePicker({
    required this.api,
    required this.s,
    required this.paths,
    required this.part,
    this.position,
    this.capture,
  });
  final ApiClient api;
  final AppStrings s;
  final List<String> paths;
  final int part;
  final Duration? position;
  final Future<Uint8List?> Function()? capture;
  @override
  State<_FramePicker> createState() => _FramePickerState();
}

class _FramePickerState extends State<_FramePicker> {
  late int _part = widget.part;
  int _percent = 50;
  late bool _current = widget.position != null;
  final _cancel = CancelToken();
  Uint8List? _preview;
  String? _error;
  bool _loading = true;
  bool _sending = false;
  List<Map> _results = const [];
  bool get _busy => _loading || _sending;

  @override
  void initState() {
    super.initState();
    _load();
  }

  void _release() {
    final bytes = _preview;
    if (bytes != null) MemoryImage(bytes).evict();
    _preview = null;
  }

  @override
  void dispose() {
    _cancel.cancel();
    _release();
    super.dispose();
  }

  Future<void> _load() async {
    if (_sending) return;
    _release();
    setState(() {
      _loading = true;
      _results = const [];
      _error = null;
    });
    try {
      Uint8List? bytes;
      if (_current && widget.capture != null) {
        try {
          final live = await widget.capture!();
          if (live != null &&
              live.length > 3 &&
              live[0] == 0xff &&
              live[1] == 0xd8 &&
              live.length <= 8 * 1024 * 1024) {
            bytes = live;
          }
        } catch (_) {
          // A hardware surface can refuse readback. Use the paused timestamp.
        }
      }
      if (!mounted) return;
      if (bytes == null) {
        final response = await widget.api.dio.post<List<int>>(
          '/api/gallery/video-frame',
          data: {
            'path': widget.paths[_part],
            if (_current)
              'position_ms': widget.position!.inMilliseconds
            else
              'percent': _percent,
          },
          options: Options(
            responseType: ResponseType.bytes,
            receiveTimeout: const Duration(seconds: 18),
          ),
          cancelToken: _cancel,
        );
        final raw = response.data;
        if (response.statusCode != 200 ||
            raw == null ||
            raw.isEmpty ||
            raw.length > 2097152 ||
            response.headers.value('content-type')?.split(';').first !=
                'image/jpeg') {
          throw const FormatException();
        }
        bytes = raw is Uint8List ? raw : Uint8List.fromList(raw);
      }
      if (mounted) _preview = bytes;
    } catch (_) {
      if (mounted) _error = widget.s.frameFail;
    } finally {
      if (mounted) setState(() => _loading = false);
    }
  }

  void _select(int value, {int? part, bool current = false}) {
    if (_busy) return;
    _current = current;
    _part = part ?? _part;
    _percent = value;
    _load();
  }

  Future<void> _send() async {
    final image = _preview;
    if (_busy || image == null || _results.isNotEmpty) return;
    setState(() {
      _sending = true;
      _error = null;
    });
    try {
      final form = FormData.fromMap({
        'file': MultipartFile.fromBytes(
          image,
          filename: 'frame.jpg',
          contentType: DioMediaType('image', 'jpeg'),
        ),
      });
      final reply = await widget.api.dio.post<dynamic>(
        '/api/image-search',
        data: form,
        cancelToken: _cancel,
      );
      if (!mounted) return;
      final data = reply.data as Map;
      if (data['success'] != true) {
        _error = data['message']?.toString() ?? widget.s.frameRetry;
        return;
      }
      _results = (data['candidates'] as List? ?? [])
          .whereType<Map>()
          .take(5)
          .toList();
      if (_results.isEmpty) _error = widget.s.imageSearchNoMatch;
    } catch (_) {
      if (mounted) _error = widget.s.frameRetry;
    } finally {
      if (mounted) setState(() => _sending = false);
    }
  }

  Widget _picture() {
    final bytes = _preview;
    return ClipRRect(
      borderRadius: BorderRadius.circular(12),
      child: ColoredBox(
        color: Colors.black,
        child: Center(
          child: bytes == null
              ? _loading
                    ? const CircularProgressIndicator()
                    : const Icon(
                        Icons.broken_image_outlined,
                        color: Colors.white60,
                      )
              : Image.memory(
                  bytes,
                  fit: BoxFit.contain,
                  excludeFromSemantics: true,
                  errorBuilder: (_, error, stack) {
                    WidgetsBinding.instance.addPostFrameCallback((_) {
                      if (mounted && identical(bytes, _preview)) {
                        setState(() {
                          _release();
                          _error = widget.s.frameFail;
                        });
                      }
                    });
                    return const Icon(
                      Icons.broken_image_outlined,
                      color: Colors.white60,
                    );
                  },
                ),
        ),
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final s = widget.s;
    final scheme = Theme.of(context).colorScheme;
    final controls = ListView(
      padding: const EdgeInsets.only(bottom: 10),
      children: [
        Wrap(
          spacing: 7,
          children: [
            if (widget.paths.length > 1)
              DropdownButton<int>(
                value: _part,
                items: [
                  for (var i = 0; i < widget.paths.length; i++)
                    DropdownMenuItem(
                      value: i,
                      child: Text('${s.framePart} ${i + 1}'),
                    ),
                ],
                onChanged: _busy
                    ? null
                    : (part) {
                        if (part != null) _select(50, part: part);
                      },
              ),
            if (widget.position != null)
              ChoiceChip(
                label: Text(s.frameCurrent),
                selected: _current,
                showCheckmark: false,
                onSelected: _busy
                    ? null
                    : (_) => _select(50, part: widget.part, current: true),
              ),
            for (final fraction in [25, 50, 75])
              ChoiceChip(
                label: Text('$fraction%'),
                selected: !_current && fraction == _percent,
                showCheckmark: false,
                onSelected: _busy ? null : (_) => _select(fraction),
              ),
          ],
        ),
        Slider(
          value: _percent.toDouble(),
          min: 1,
          max: 99,
          divisions: 98,
          label: '$_percent%',
          onChanged: _busy ? null : (v) => setState(() => _percent = v.round()),
          onChangeEnd: _busy ? null : (v) => _select(v.round()),
        ),
        if (_error != null)
          Padding(
            padding: const EdgeInsets.only(bottom: 6),
            child: Text(_error!, style: TextStyle(color: scheme.error)),
          ),
        if (_results.isEmpty) ...[
          Text(
            s.frameNotice,
            style: Theme.of(context).textTheme.bodySmall?.copyWith(height: 1.5),
          ),
          const SizedBox(height: 10),
          if (_loading || _preview != null)
            FilledButton.icon(
              key: const Key('send-frame'),
              onPressed: _busy ? null : _send,
              icon: _sending
                  ? const SizedBox.square(
                      dimension: 18,
                      child: CircularProgressIndicator(strokeWidth: 2),
                    )
                  : const Icon(Icons.image_search_rounded),
              label: Text(
                _loading
                    ? s.frameLocal
                    : _sending
                    ? s.imageSearching
                    : s.frameSend,
              ),
            )
          else
            OutlinedButton(onPressed: _load, child: Text(s.retry)),
        ] else ...[
          Text(
            s.imageSearchCandidates,
            style: Theme.of(context).textTheme.titleMedium,
          ),
          for (final c in _results) _candidate(c),
        ],
      ],
    );
    return FractionallySizedBox(
      heightFactor: .91,
      child: SafeArea(
        top: false,
        child: Padding(
          padding: const EdgeInsets.fromLTRB(16, 6, 16, 0),
          child: Column(
            children: [
              Row(
                children: [
                  Expanded(
                    child: Text(
                      s.frameTitle,
                      style: Theme.of(context).textTheme.titleLarge,
                      overflow: TextOverflow.ellipsis,
                    ),
                  ),
                  IconButton(
                    key: const Key('cancel-frame'),
                    tooltip: s.close,
                    onPressed: () => Navigator.pop(context),
                    icon: const Icon(Icons.close_rounded),
                  ),
                ],
              ),
              Expanded(
                child: LayoutBuilder(
                  builder: (context, bounds) {
                    if (bounds.maxWidth >= 590 && bounds.maxHeight < 520) {
                      return Row(
                        crossAxisAlignment: CrossAxisAlignment.stretch,
                        children: [
                          Expanded(child: _picture()),
                          const SizedBox(width: 16),
                          Expanded(child: controls),
                        ],
                      );
                    }
                    return Column(
                      children: [
                        SizedBox(
                          width: double.infinity,
                          height: (bounds.maxHeight * .41).clamp(54.0, 320.0),
                          child: _picture(),
                        ),
                        const SizedBox(height: 8),
                        Expanded(child: controls),
                      ],
                    );
                  },
                ),
              ),
            ],
          ),
        ),
      ),
    );
  }

  Widget _candidate(Map c) {
    final code = (c['number'] ?? c['code'] ?? '').toString().trim();
    final safe =
        c['searchable'] != false &&
        RegExp(r'^[a-zA-Z0-9][a-zA-Z0-9_. -]{1,60}$').hasMatch(code);
    final confidence = (c['similarity'] as num?)?.toStringAsFixed(1) ?? '—';
    return ListTile(
      title: Text(code),
      subtitle: Text(
        widget.s.matchConfidence(confidence, c['in_library'] == true),
      ),
      trailing: safe ? const Icon(Icons.search_rounded) : null,
      onTap: safe ? () => Navigator.pop(context, code) : null,
    );
  }
}
