import 'dart:async';
import 'dart:convert';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../core/app_providers.dart';
import '../../core/app_theme.dart';
import '../../core/models/search_models.dart';
import '../../core/models/video_item.dart';
import '../player/builtin_player_page.dart';
import '../../core/native_bridge.dart';
import '../../core/download_strings.dart';

export '../../core/download_strings.dart';

part 'download_settings.dart';
part 'download_link.dart';
part 'download_format.dart';

bool containsDirectLink(String input) =>
    RegExp(r'https?://', caseSensitive: false).hasMatch(input);

bool isDirectLink(String input) =>
    RegExp(r'^https?://', caseSensitive: false).hasMatch(input.trim());

String cleanName(String name) {
  final safe = name
      .trim()
      .replaceFirst(
        RegExp(
          r'\.(?:avi|asf|divx|flv|iso|m2ts|m4v|mkv|mov|mp4|m3u8|mpeg|mpg|rm|rmvb|ts|vob|webm|wmv)$',
          caseSensitive: false,
        ),
        '',
      )
      .replaceAll(
        RegExp(
          r'[\s\x00-\x1f\x7f-\x9f\u200b-\u200f\u202a-\u202e\u2066-\u2069<>:"/\\|?*]+',
        ),
        ' ',
      )
      .replaceAll(RegExp(r'^[ .]+|[ .]+$'), '');
  return safe;
}

// Keep room for artwork and the longest supported alternate NFO suffix.
const downloadStemBytes = 242;

bool _tooLong(String name) => utf8.encode(name).length > downloadStemBytes;

String _suggestDiskName(String name) {
  final end = RegExp(
    r'(?:[ ._-](?:cd|disc|disk|part|pt)\s*\d{1,3})(?:[ ._-](?:c|uc|u|4k|hd))*$',
    caseSensitive: false,
  ).firstMatch(name);
  final suffix = '…${end?.group(0) ?? ''}';
  var room = downloadStemBytes - utf8.encode(suffix).length;
  final result = StringBuffer();
  for (final char in name.characters) {
    room -= utf8.encode(char).length;
    if (room < 0) break;
    result.write(char);
  }
  return '${result.toString().trimRight()}$suffix';
}

String movieName(SearchResultItem item) {
  final title = item.title.trim();
  final number = item.number.trim();
  return cleanName(
    title.toLowerCase().contains(number.toLowerCase())
        ? title
        : '$number $title',
  );
}

String linkName(String text) {
  try {
    final url = Uri.tryParse(text.trim());
    if (url == null || url.pathSegments.isEmpty) return '';
    final last = url.pathSegments.last;
    return RegExp(
          r'\.(?:avi|asf|divx|flv|m2ts|m4v|mkv|mov|mp4|m3u8|mpe?g|rm|rmvb|ts|vob|webm|wmv)$',
          caseSensitive: false,
        ).hasMatch(last)
        ? cleanName(last)
        : '';
  } on FormatException {
    return '';
  }
}

class Download {
  Download(Map raw)
    : id = raw['id'] as String,
      order = raw['order'] as int? ?? 0,
      name = raw['name'] as String,
      folderName = (raw['folder_name'] ?? raw['name']) as String,
      recordOnly = raw['record_only'] == true,
      canMatchFile = raw['can_match_file'] == true,
      root = raw['root'] as String,
      state = raw['state'] as String,
      received = raw['received'] as int,
      total = raw['total'] as int,
      speed = raw['speed'] as int,
      error = raw['error'] as String,
      cipher = raw['cipher'] as String?,
      resumable = raw['resumable'] == true,
      path = raw['path'] as String? ?? '',
      connections = raw['connections'] as int? ?? 0,
      segmentsDone = raw['segments_done'] as int? ?? 0,
      segmentsTotal = raw['segments_total'] as int? ?? 0,
      hls = raw['hls'] == true,
      format = _knownFormat(raw['hls_format'], fallback: 'auto'),
      sourceExt = raw['source_ext'] as String?,
      localReady = raw['local_ready'] == true,
      muxProgress = raw['mux_progress'] as int?,
      finishStage = raw['finish_stage'] as String? ?? '',
      finishSeconds = raw['finish_seconds'] as int? ?? 0,
      outputBytes = raw['output_bytes'] as int? ?? 0,
      downloadEta = raw['download_eta'] as int?,
      inlineMux = raw['inline_mux'] == true,
      retries = raw['retries'] as int? ?? 0,
      retrySeconds = raw['retry_seconds'] as int? ?? 0,
      networkReason = raw['network_reason'] as String? ?? '',
      requiredSpace = raw['space_required'] as int? ?? 0,
      availableSpace = raw['space_free'] as int? ?? 0,
      ext = raw['ext'] as String;
  final String id, name, folderName, root, state, error, ext, path;
  final String? cipher;
  final int order, received, total, speed, connections, segmentsDone, segmentsTotal;
  final bool resumable, hls, localReady, recordOnly, canMatchFile;
  final String format;
  final String? sourceExt;
  final int? muxProgress, downloadEta;
  final String finishStage;
  final int finishSeconds, outputBytes;
  bool get finishing =>
      state == 'running' &&
      const {
        'checkpoint',
        'merging',
        'syncing',
        'publishing',
      }.contains(finishStage);
  bool get showEta =>
      state == 'running' &&
      !finishing &&
      !remuxing &&
      !localReady &&
      retrySeconds == 0 &&
      (downloadEta ?? 0) > 0 &&
      (segmentsTotal > 0 ? segmentsDone < segmentsTotal : total > received);
  final bool inlineMux;
  final int retries, retrySeconds, requiredSpace, availableSpace;
  final String networkReason;
  bool get remuxing =>
      state == 'running' &&
      (finishStage == 'merging' || (!finishing && muxProgress != null));
  bool get active => const {
    'running',
    'queued',
    'pausing',
    'removing',
    'indexing',
  }.contains(state);
  bool get saved => state == 'done' || state == 'unindexed';
  String get outputFormat => ext.replaceFirst('.', '').toUpperCase();

  String get removeLabel => recordOnly
      ? 'recordOnly'
      : saved
      ? 'remove'
      : localReady
      ? 'deleteTemp'
      : 'cancel';
  String get statusLabel {
    if (remuxing) return 'muxing';
    if (finishing) return finishStage;
    if (!localReady) return state;
    if (state != 'failed') return 'awaitSave';
    return error == 'remux' ? 'muxFailed' : 'saveFailed';
  }

  bool get paused => state == 'paused' || state == 'failed';
  double? get progress => remuxing && muxProgress != null
      ? (muxProgress! / 100).clamp(0.0, 1.0)
      : finishing || state == 'indexing'
      ? null
      : total > 0
      ? (received / total).clamp(0.0, 1.0)
      : segmentsTotal > 0
      ? (segmentsDone / segmentsTotal).clamp(0.0, 1.0)
      : null;
}

final downloadsProvider = NotifierProvider<Downloads, List<Download>>(
  Downloads.new,
);

class Downloads extends Notifier<List<Download>> {
  Timer? _timer;
  TaskKeepAliveLease? _lease;
  int _sequence = 0;
  int _applied = 0;
  bool _loaded = false;
  _Limits? _limits;
  String _preferredFormat = 'mp4';
  String _notice = '';
  String? _revision;
  int _historyBefore = 0;
  bool _paging = false;

  Future<String?> older() async {
    if (_historyBefore == 0 || _paging) return null;
    _paging = true;
    try {
      return await send('list', {'before': _historyBefore});
    } finally {
      _paging = false;
    }
  }

  List<Download> _merge(List<Download> incoming, Set removed) {
    // Both sequences already descend by creation order. Keep unchanged objects
    // without sorting or reconstructing the full history on each progress tick.
    final changed = {for (final item in incoming) item.id};
    final result = <Download>[];
    var i = 0;
    for (final job in state) {
      if (changed.contains(job.id) || removed.contains(job.id)) continue;
      while (i < incoming.length && incoming[i].order > job.order) {
        result.add(incoming[i++]);
      }
      result.add(job);
    }
    result.addAll(incoming.skip(i));
    return result;
  }

  @override
  List<Download> build() {
    ref.onDispose(() {
      _timer?.cancel();
      _lease?.release();
    });
    scheduleMicrotask(() {
      if (ref.mounted && _sequence == 0) send('list');
    });
    return const [];
  }

  Future<String?> send(
    String op, [
    Map<String, dynamic> data = const {},
  ]) async {
    final sequence = ++_sequence;
    try {
      final response = await NativeBridge.instance.videoDownloads({
        'op': op,
        if (_revision != null || op == 'list') 'compact': true,
        if (_revision != null) 'revision': _revision,
        ...data,
      });
      if (response['error'] case final String error) return error;
      if (!ref.mounted || sequence <= _applied) return null;
      final incoming = (response['items'] as List)
          .whereType<Map>()
          .map(Download.new)
          .toList();
      final modern = response['revision'] is String;
      final reset = response['reset'] == true || !modern;
      final rows = reset
          ? incoming
          : _merge(incoming, (response['removed'] as List? ?? const []).toSet());
      _revision = response['revision'] as String?;
      if (reset || response.containsKey('history_before')) {
        _historyBefore = response['history_before'] as int? ?? 0;
      }
      _applied = sequence;
      _notice = response['notice'] as String? ?? '';
      _preferredFormat = _knownFormat(
        response['preferred_format'],
        fallback: _preferredFormat,
      );
      if (response['settings'] case final Map opts) {
        _limits = (
          rate: opts['limit_kib'] as int,
          files: opts['max_files'] as int,
          threads: opts['threads'] as int,
        );
      }
      final previousDone = {
        if (!modern)
          for (final job in state)
            if (job.state == 'done') job.id,
      };
      final completed = _loaded && (modern
          ? (response['completed'] as List? ?? const []).isNotEmpty ||
              (reset && state.any((job) => job.active))
          : rows.any((job) => job.state == 'done' && !previousDone.contains(job.id)));
      _loaded = true;
      state = rows;
      if (completed) ref.read(libraryRevisionProvider.notifier).bump();
      _timer?.cancel();
      final blocked = _notice == 'save_failed' || _notice == 'cleanup_failed';
      final working = rows.where((job) => job.active &&
          !(blocked && (job.state == 'queued' || job.state == 'removing'))).toList();
      if (working.isEmpty) {
        _lease?.release();
        _lease = null;
        if (response['retrying'] == true) _poll();
      } else {
        _lease ??= NativeBridge.instance.acquireTaskKeepAlive();
        final active = working.where((j) => j.state == 'running').toList();
        final size = active.fold<int>(0, (n, item) => n + item.total);
        final done = active.fold<int>(0, (n, item) => n + item.received);
        // The Android notification expects a pair of signed 32-bit integers.
        final progress = active.length == 1
            ? active.first.progress
            : size == 0 ||
                  active.any((j) => j.total == 0 || j.finishing || j.remuxing)
            ? null
            : (done / size).clamp(0.0, 1.0);
        _lease!.updateProgress(
          progress == null ? null : (progress * 100).floor(),
          100,
        );
        _poll();
      }
      return null;
    } catch (_) {
      return 'io';
    } finally {
      if (ref.mounted && _lease != null && !(_timer?.isActive ?? false)) {
        _poll();
      }
    }
  }

  void _poll() {
    _timer?.cancel();
    final finishing = state.any((job) => job.finishing || job.remuxing);
    _timer = Timer(
      Duration(milliseconds: finishing ? 650 : 1150),
      () => send('list'),
    );
  }
}

Future<void> openDownload(
  BuildContext context, {
  String url = '',
  SearchResultItem? item,
}) async {
  FocusManager.instance.primaryFocus?.unfocus();
  final created = await showModalBottomSheet<bool>(
    context: context,
    isScrollControlled: true,
    useSafeArea: true,
    showDragHandle: true,
    builder: (_) => _CreateDownload(initialUrl: url, movie: item),
  );
  if (created == true &&
      context.mounted &&
      context.findAncestorWidgetOfExactType<DownloadsPage>() == null) {
    await showDownloads(context);
  }
}

Future<void> showDownloads(BuildContext context) => Navigator.of(
  context,
).push<void>(MaterialPageRoute(builder: (_) => const DownloadsPage()));

class _CreateDownload extends ConsumerStatefulWidget {
  const _CreateDownload({required this.initialUrl, this.movie});
  final String initialUrl;
  final SearchResultItem? movie;
  @override
  ConsumerState<_CreateDownload> createState() => _CreateDownloadState();
}

class _CreateDownloadState extends ConsumerState<_CreateDownload> {
  late final _link = TextEditingController(text: widget.initialUrl);
  late final _name = TextEditingController(
    text: widget.movie == null
        ? linkName(widget.initialUrl)
        : movieName(widget.movie!),
  );
  late bool _manualName = widget.movie != null && _name.text.isNotEmpty;
  final _diskName = TextEditingController();
  bool _customDiskName = false;
  String _title = '';
  bool _needsDiskName = false;

  void _nameChanged() {
    _title = cleanName(_name.text);
    _needsDiskName = _tooLong(_title);
    if (!_needsDiskName) {
      _customDiskName = false;
      _diskName.clear();
    } else if (!_customDiskName) {
      _diskName.text = _suggestDiskName(_title);
    }
  }

  String get _stem => _needsDiskName ? cleanName(_diskName.text) : _title;

  List<String> _roots = [];
  Map<String, String> _access = {};
  bool _busy = false, _loading = true;
  bool _importTags = false;
  String? _failure, _root, _extension, _format;
  bool _probedHls = false;
  int _size = 0;
  (String?, String, String?, int, bool)? _checkKey;
  Future<Map<String, dynamic>>? _capacity;

  Future<Map<String, dynamic>> _checkSpace(String format) {
    final key = (_root, format, _extension, _size, _hls);
    if (_checkKey != key) {
      _checkKey = key;
      _capacity = NativeBridge.instance.videoDownloads({
        'op': 'space',
        'root': _root,
        'size': _size,
        if (_hls) 'source_ext': _extension ?? '.ts',
        'hls_format': format,
      });
    }
    return _capacity!;
  }

  bool get _hls => _probedHls || _playlistLink(_link.text);
  bool get _writable => const {'direct', 'saf'}.contains(_access[_root]);

  @override
  void initState() {
    super.initState();
    _name.addListener(_nameChanged);
    _nameChanged();
    _load();
  }

  @override
  void dispose() {
    _link.dispose();
    _name.dispose();
    _diskName.dispose();
    super.dispose();
  }

  Future<void> _load() async {
    try {
      final response = await ref.read(apiClientProvider).getJson('/api/config');
      final raw = response['data']?['gallery']?['directories'] as List? ?? [];
      final paths = <String>{};
      for (final value in raw) {
        if (value is Map && value['readonly'] == true) continue;
        final path = value is Map ? value['path'] : value;
        if (path is String && path.startsWith('/')) paths.add(path);
      }
      final access = await NativeBridge.instance.directoryAccess(
        paths.toList(),
      );
      if (!mounted) return;
      _access = access;
      _roots = paths.toList();
      if (!paths.contains(_root)) {
        _root =
            paths
                .where((path) => const {'direct', 'saf'}.contains(access[path]))
                .firstOrNull ??
            paths.firstOrNull;
      }
      _failure = null;
    } catch (_) {
      _failure = 'directory';
    } finally {
      if (mounted) setState(() => _loading = false);
    }
  }

  void _changed(String url) {
    if (!_manualName) _name.text = linkName(url);
    setState(() => _failure = null);
  }

  Future<void> _grant() async {
    setState(() => _loading = true);
    try {
      await NativeBridge.instance.openStorageTreePicker();
      if (mounted) await _load();
    } catch (_) {
      if (mounted) {
        setState(() {
          _loading = false;
          _failure = 'permission';
        });
      }
    }
  }

  Future<void> _submit() async {
    if (_busy || !_writable) return;
    final url = _link.text.trim();
    if (!_validVideoUrl(url)) {
      setState(() => _failure = 'url');
      return;
    }
    final name = _stem;
    if (_tooLong(name)) {
      setState(() => _failure = 'name_length');
      return;
    }
    if (name.isEmpty) {
      setState(() => _failure = 'name');
      return;
    }
    setState(() {
      _busy = true;
      _failure = null;
    });
    final movie = widget.movie;
    final error = await ref.read(downloadsProvider.notifier).send('create', {
      'name': name,
      'root': _root,
      'url': url,
      if (_hls) 'hls_format': _format ?? ref.read(_defaultHlsFormat),
      if (movie == null && _needsDiskName) 'meta': {'title': _title},
      if (movie != null)
        'meta': {
          'number': movie.number,
          'title': movie.title,
          'maker': movie.maker,
          'director': movie.director,
          'series': movie.series,
          'label': movie.label,
          'actor': movie.actors.join(', '),
          if (movie.actors.isNotEmpty && movie.source.trim().isNotEmpty)
            'actor_source': movie.source.trim(),
          if (_importTags && movie.tags.isNotEmpty) 'import_tags': movie.tags,
          'date': movie.date,
        },
    });
    if (!mounted) return;
    if (error == null) {
      Navigator.pop(context, true);
    } else {
      setState(() {
        _busy = false;
        _failure = error;
      });
    }
  }

  @override
  Widget build(BuildContext context) {
    final s = ref.watch(stringsProvider);
    final palette = OpenAverPalette.of(context);
    final stem = _stem;
    final tags = widget.movie?.tags ?? const <String>[];
    final String format =
        _format ?? (_hls ? ref.watch<String>(_defaultHlsFormat) : 'auto');
    final suffix = _hls && format != 'auto' ? '.$format' : _extension;
    final missing = _access[_root] == 'unavailable';
    return Padding(
      padding: EdgeInsets.only(bottom: MediaQuery.viewInsetsOf(context).bottom),
      child: SafeArea(
        top: false,
        child: SingleChildScrollView(
          padding: const EdgeInsets.fromLTRB(20, 0, 20, 20),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              Row(
                children: [
                  Icon(Icons.downloading_rounded, color: palette.accent),
                  const SizedBox(width: 10),
                  Expanded(
                    child: Text(
                      s.dl('direct'),
                      style: Theme.of(context).textTheme.titleLarge,
                    ),
                  ),
                  IconButton(
                    tooltip: s.close,
                    onPressed: () => Navigator.pop(context),
                    icon: const Icon(Icons.close_rounded),
                  ),
                ],
              ),
              const SizedBox(height: 16),
              _DownloadLink(
                controller: _link,
                enabled: !_busy,
                onChanged: _changed,
                onExtension: (ext, isHls, size) {
                  if (_extension == ext &&
                      _probedHls == isHls &&
                      _size == size) {
                    return;
                  }
                  setState(() {
                    _size = size;
                    _extension = ext;
                    _probedHls = isHls;
                  });
                },
              ),
              if (_hls) ...[
                const SizedBox(height: 4),
                _FormatPicker(
                  value: format,
                  source: _extension,
                  onChanged: _busy ? null : (v) => setState(() => _format = v),
                ),
              ],
              SizedBox(height: _hls || _link.text.isEmpty ? 16 : 6),
              TextField(
                key: const Key('download-name'),
                controller: _name,
                minLines: 1,
                maxLines: 4,
                enabled: !_busy,
                decoration: InputDecoration(
                  labelText: s.dl('name'),
                  prefixIcon: const Icon(Icons.movie_outlined, size: 20),
                ),
                onChanged: (value) => setState(() {
                  _manualName = value.isNotEmpty;
                  _failure = null;
                }),
              ),
              if (_needsDiskName) ...[
                const SizedBox(height: 12),
                Text(
                  s.dl('diskHint'),
                  style: TextStyle(color: palette.warning),
                ),
                const SizedBox(height: 12),
                TextField(
                  key: const Key('download-disk-name'),
                  controller: _diskName,
                  minLines: 1,
                  maxLines: 4,
                  enabled: !_busy,
                  decoration: InputDecoration(
                    labelText: s.dl('diskName'),
                    counterText:
                        '${utf8.encode(stem).length}/$downloadStemBytes B',
                    errorText: _tooLong(stem) ? s.dl('diskLong') : null,
                    suffixIcon: IconButton(
                      tooltip: s.dl('suggestName'),
                      onPressed: _busy
                          ? null
                          : () => setState(() {
                              _customDiskName = false;
                              _nameChanged();
                              _failure = null;
                            }),
                      icon: const Icon(Icons.refresh_rounded),
                    ),
                  ),
                  onChanged: (_) => setState(() {
                    _customDiskName = true;
                    _failure = null;
                  }),
                ),
              ],
              const SizedBox(height: 16),
              if (_loading)
                const LinearProgressIndicator()
              else if (_roots.isEmpty)
                Text(
                  s.dl('needsRoot'),
                  style: TextStyle(color: palette.warning),
                )
              else ...[
                DropdownButtonFormField<String>(
                  key: ValueKey(_root),
                  initialValue: _root,
                  isExpanded: true,
                  decoration: InputDecoration(
                    labelText: s.dl('folder'),
                    prefixIcon: const Icon(Icons.folder_outlined, size: 20),
                  ),
                  items: [
                    for (final path in _roots)
                      DropdownMenuItem(
                        value: path,
                        child: Text(
                          path,
                          overflow: TextOverflow.ellipsis,
                          maxLines: 1,
                          textDirection: TextDirection.ltr,
                        ),
                      ),
                  ],
                  onChanged: _busy
                      ? null
                      : (value) => setState(() {
                          _root = value;
                          _failure = null;
                        }),
                ),
                if (!_writable) ...[
                  const SizedBox(height: 10),
                  Text(
                    s.dl(missing ? 'directory' : 'permission'),
                    style: TextStyle(color: palette.warning),
                  ),
                  if (!missing)
                    Align(
                      alignment: Alignment.centerLeft,
                      child: TextButton.icon(
                        onPressed: _grant,
                        icon: const Icon(Icons.sd_card_outlined),
                        label: Text(s.dl('authorize')),
                      ),
                    ),
                ] else ...[
                  const SizedBox(height: 12),
                  if (_root != null) ...[
                    Text(
                      stem.isEmpty
                          ? '$_root/'
                          : suffix == null
                          ? '$_root/$stem/'
                          : '$_root/$stem/$stem$suffix',
                      style: TextStyle(
                        color: palette.accent,
                        fontSize: 13,
                        height: 1.45,
                      ),
                      textDirection: TextDirection.ltr,
                    ),
                    const SizedBox(height: 5),
                  ],
                  Text(
                    s.dl(
                      _hls
                          ? 'hlsFolder'
                          : _extension == null
                          ? 'auto'
                          : 'savePreview',
                    ),
                    style: TextStyle(
                      color: palette.textSecondary,
                      fontSize: 13,
                    ),
                  ),
                  if (_hls || _extension != null)
                    FutureBuilder<Map<String, dynamic>>(
                      future: _checkSpace(format),
                      builder: (context, snap) {
                        final capacity = snap.data;
                        if (snap.connectionState != ConnectionState.done ||
                            capacity == null ||
                            capacity['available'] is! int) {
                          return const SizedBox.shrink();
                        }
                        final low = capacity['enough'] == false;
                        return Padding(
                          padding: const EdgeInsets.only(top: 10),
                          child: Row(
                            crossAxisAlignment: CrossAxisAlignment.start,
                            children: [
                              Icon(
                                low
                                    ? Icons.warning_amber_rounded
                                    : Icons.storage_rounded,
                                size: 17,
                                color: low
                                    ? palette.warning
                                    : palette.textSecondary,
                              ),
                              const SizedBox(width: 8),
                              Expanded(
                                child: Text(
                                  [
                                    s.capacityText(
                                      _bytes(capacity['available'] as int),
                                      _size > 0
                                          ? _bytes(capacity['required'] as int)
                                          : null,
                                    ),
                                    if (low)
                                      s.downloadError('space')
                                    else if (_size == 0)
                                      s.dl('unknownSpace'),
                                    if (capacity['private_stage'] == true)
                                      s.dl('staging'),
                                  ].join('\n'),
                                  style: TextStyle(
                                    fontSize: 12,
                                    height: 1.5,
                                    color: low
                                        ? palette.warning
                                        : palette.textSecondary,
                                  ),
                                ),
                              ),
                            ],
                          ),
                        );
                      },
                    ),
                ],
              ],
              if (tags.isNotEmpty)
                SwitchListTile(
                  key: const Key('download-import-tags'),
                  contentPadding: EdgeInsets.zero,
                  title: Text(s.downloadImportTags(tags.length)),
                  subtitle: Text(
                    tags.join(' · '),
                    maxLines: 2,
                    overflow: TextOverflow.ellipsis,
                  ),
                  value: _importTags,
                  onChanged: _busy
                      ? null
                      : (value) => setState(() => _importTags = value),
                ),
              if (_failure != null) ...[
                const SizedBox(height: 12),
                Semantics(
                  liveRegion: true,
                  child: Text(
                    s.downloadError(_failure!),
                    style: TextStyle(color: palette.danger),
                  ),
                ),
              ],
              const SizedBox(height: 18),
              FilledButton.icon(
                key: const Key('start-download'),
                onPressed: _busy || _loading || !_writable || _tooLong(stem)
                    ? null
                    : _submit,
                icon: _busy
                    ? const SizedBox.square(
                        dimension: 18,
                        child: CircularProgressIndicator(strokeWidth: 2),
                      )
                    : const Icon(Icons.download_rounded),
                label: Text(s.dl('begin')),
              ),
            ],
          ),
        ),
      ),
    );
  }
}

String _bytes(int bytes) {
  const units = ['B', 'KB', 'MB', 'GB', 'TB'];
  double value = bytes.toDouble();
  int i = 0;
  while (value >= 1024 && i < units.length - 1) {
    value /= 1024;
    i++;
  }
  return '${value.toStringAsFixed(i == 0 || value >= 100 ? 0 : 1)} ${units[i]}';
}

class DownloadShortcut extends ConsumerWidget {
  const DownloadShortcut({super.key, this.showEmpty = true});
  final bool showEmpty;
  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final s = ref.watch(stringsProvider);
    final jobs = ref.watch(downloadsProvider);
    if (!showEmpty && jobs.isEmpty) return const SizedBox.shrink();
    final active = jobs.where((e) => e.active);
    final speed = active.fold<int>(0, (n, item) => n + item.speed);
    final current =
        active.where((item) => item.state == 'running').firstOrNull ??
        active.firstOrNull;
    final palette = OpenAverPalette.of(context);
    return Material(
      color: palette.surface,
      borderRadius: BorderRadius.circular(14),
      clipBehavior: Clip.antiAlias,
      child: InkWell(
        onTap: () => showDownloads(context),
        child: Padding(
          padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 12),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              Row(
                children: [
                  Icon(
                    Icons.download_for_offline_outlined,
                    color: palette.accent,
                    size: 22,
                  ),
                  const SizedBox(width: 10),
                  Expanded(
                    child: Text(
                      s.dl('title'),
                      style: const TextStyle(fontWeight: FontWeight.w600),
                    ),
                  ),
                  if (current != null)
                    Text(
                      speed > 0
                          ? '${_bytes(speed)}/s'
                          : s.dl(current.statusLabel),
                      style: TextStyle(color: palette.accent, fontSize: 12),
                    )
                  else if (jobs.isNotEmpty)
                    Text(
                      '${jobs.length}',
                      style: TextStyle(color: palette.textSecondary),
                    ),
                  const SizedBox(width: 6),
                  const Icon(Icons.chevron_right_rounded, size: 20),
                ],
              ),
              if (current != null) ...[
                const SizedBox(height: 8),
                Text(
                  current.name,
                  overflow: TextOverflow.ellipsis,
                  style: TextStyle(fontSize: 12, color: palette.textSecondary),
                ),
                const SizedBox(height: 8),
                LinearProgressIndicator(
                  value: current.progress,
                  minHeight: 3,
                  borderRadius: BorderRadius.circular(4),
                ),
              ],
            ],
          ),
        ),
      ),
    );
  }
}

Future<bool> _reviewDownload(
  BuildContext context,
  WidgetRef ref,
  String title,
  String message,
  String action,
) async {
  final s = ref.read(stringsProvider);
  return await showDialog<bool>(
        context: context,
        builder: (ctx) => AlertDialog(
          scrollable: true,
          title: Text(title),
          content: Text(message),
          actions: [
            TextButton(
              onPressed: () => Navigator.pop(ctx, false),
              child: Text(s.cancel),
            ),
            FilledButton(
              key: const ValueKey('confirm-download-action'),
              onPressed: () => Navigator.pop(ctx, true),
              child: Text(action),
            ),
          ],
        ),
      ) ==
      true;
}

Future<bool> confirmDownloadFolderChange(
  BuildContext context,
  WidgetRef ref,
  String folder,
) async {
  await ref.read(downloadsProvider.notifier).send('list');
  if (!context.mounted) return false;
  final s = ref.read(stringsProvider);
  String root(String text) => text.trim().replaceFirst(RegExp(r'/+$'), '');
  final affected = [
    for (final task in ref.read(downloadsProvider))
      if (task.state != 'done' && root(task.root) == root(folder))
        '• ${task.name} · ${s.dl(task.statusLabel)}',
  ];
  if (affected.isEmpty) return true;
  return _reviewDownload(
    context,
    ref,
    s.dl('detach'),
    [s.dl('detachAsk'), folder, ...affected].join('\n'),
    s.dl('continueChange'),
  );
}

class _QueueNotice extends ConsumerWidget {
  const _QueueNotice(this.notice);

  final String notice;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final s = ref.watch(stringsProvider);
    return Card(
      child: Padding(
        padding: const EdgeInsets.all(14),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Text(s.dl(notice)),
            TextButton(
              key: const ValueKey('download-recover'),
              onPressed: () async {
                if (notice == 'rebuild' &&
                    !await _reviewDownload(
                      context,
                      ref,
                      s.dl('recover'),
                      s.dl(notice),
                      s.confirm,
                    )) {
                  return;
                }
                if (!context.mounted) return;
                final error = await ref
                    .read(downloadsProvider.notifier)
                    .send('recover');
                if (!context.mounted || error == null) return;
                ScaffoldMessenger.of(
                  context,
                ).showSnackBar(SnackBar(content: Text(s.downloadError(error))));
              },
              child: Text(switch (notice) {
                'rebuild' => s.dl('recover'),
                'save_failed' || 'cleanup_failed' => s.retry,
                _ => s.close,
              }),
            ),
          ],
        ),
      ),
    );
  }
}

class DownloadsPage extends ConsumerWidget {
  const DownloadsPage({super.key});
  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final s = ref.watch(stringsProvider);
    final jobs = ref.watch(downloadsProvider);
    final controller = ref.read(downloadsProvider.notifier);
    final notice = controller._notice;
    final more = controller._historyBefore > 0;
    final palette = OpenAverPalette.of(context);
    return Scaffold(
      appBar: AppBar(
        title: Text(s.dl('title')),
        actions: [
          if (notice != 'rebuild')
            Builder(
              builder: (ctx) => IconButton(
                tooltip: s.dl('newVideo'),
                icon: const Icon(Icons.add_rounded),
                onPressed: () => openDownload(ctx),
              ),
            ),
        ],
      ),
      body: SafeArea(
        child: Center(
          child: ConstrainedBox(
            constraints: const BoxConstraints(maxWidth: 720),
            child: Column(
              children: [
                if (notice != 'rebuild') const _DownloadSettingsBar(),
                Expanded(
                  child: jobs.isEmpty && notice.isEmpty && !more
                      ? Center(
                          child: SingleChildScrollView(
                            child: Padding(
                              padding: const EdgeInsets.all(32),
                              child: Column(
                                mainAxisSize: MainAxisSize.min,
                                children: [
                                  Icon(
                                    Icons.download_for_offline_outlined,
                                    size: 52,
                                    color: palette.accent,
                                  ),
                                  const SizedBox(height: 14),
                                  Text(
                                    s.dl('empty'),
                                    style: Theme.of(
                                      context,
                                    ).textTheme.titleMedium,
                                  ),
                                  const SizedBox(height: 8),
                                  Text(
                                    s.dl('idleHint'),
                                    textAlign: TextAlign.center,
                                    style: TextStyle(
                                      color: palette.textSecondary,
                                    ),
                                  ),
                                  const SizedBox(height: 18),
                                  Builder(
                                    builder: (ctx) => FilledButton.icon(
                                      onPressed: () => openDownload(ctx),
                                      icon: const Icon(Icons.add_rounded),
                                      label: Text(s.dl('newVideo')),
                                    ),
                                  ),
                                ],
                              ),
                            ),
                          ),
                        )
                      : ListView.separated(
                          padding: const EdgeInsets.fromLTRB(14, 8, 14, 32),
                          itemCount: jobs.length + (notice.isEmpty ? 0 : 1) + (more ? 1 : 0),
                          separatorBuilder: (_, _) =>
                              const SizedBox(height: 12),
                          itemBuilder: (_, index) {
                            if (notice.isNotEmpty && index == 0) {
                              return _QueueNotice(notice);
                            }
                            final offset = index - (notice.isEmpty ? 0 : 1);
                            if (offset == jobs.length) {
                              return TextButton(
                                key: const ValueKey('download-history-more'),
                                onPressed: () async {
                                  final error = await controller.older();
                                  if (!context.mounted || error == null) return;
                                  ScaffoldMessenger.of(context).showSnackBar(
                                    SnackBar(content: Text(s.downloadError(error))),
                                  );
                                },
                                child: Text(s.nextPhotoBatch),
                              );
                            }
                            final job = jobs[offset];
                            return DownloadCard(
                              key: ValueKey(job.id),
                              item: job,
                            );
                          },
                        ),
                ),
              ],
            ),
          ),
        ),
      ),
    );
  }
}

class DownloadCard extends ConsumerWidget {
  const DownloadCard({super.key, required this.item});
  final Download item;

  Future<void> _command(BuildContext context, WidgetRef ref, String op) async {
    final s = ref.read(stringsProvider);
    if (op == 'index_file' || op == 'remove_record') {
      final removing = op == 'remove_record';
      final reason = removing
          ? 'recordOnlyAsk'
          : item.error == 'nfo_conflict'
          ? 'matchCardAsk'
          : 'matchDiskAsk';
      final ok = await _reviewDownload(
        context,
        ref,
        s.dl(removing ? 'recordOnly' : 'matchFile'),
        '${item.root}/${item.folderName}\n${item.name}${item.ext}\n\n${s.dl(reason)}',
        s.confirm,
      );
      if (!context.mounted || !ok) return;
    } else if (op == 'remove') {
      final saved = item.saved;
      final ok = await showDialog<bool>(
        context: context,
        builder: (ctx) => AlertDialog(
          title: Text(s.dl(item.removeLabel)),
          content: Text(
            s.dl(
              saved
                  ? 'removeAsk'
                  : item.localReady
                  ? 'deleteTempAsk'
                  : 'cancelAsk',
            ),
          ),
          actions: [
            TextButton(
              onPressed: () => Navigator.pop(ctx, false),
              child: Text(s.cancel),
            ),
            TextButton(
              onPressed: () => Navigator.pop(ctx, true),
              style: TextButton.styleFrom(
                foregroundColor: OpenAverPalette.of(ctx).danger,
              ),
              child: Text(s.dl(item.removeLabel)),
            ),
          ],
        ),
      );
      if (!context.mounted || ok != true) return;
    }
    final error = await ref.read(downloadsProvider.notifier).send(op, {
      'id': item.id,
    });
    if (context.mounted && error != null) {
      ScaffoldMessenger.of(
        context,
      ).showSnackBar(SnackBar(content: Text(s.downloadError(error))));
    }
  }

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final s = ref.watch(stringsProvider);
    final palette = OpenAverPalette.of(context);
    final job = item;
    final progress = job.progress;
    final percent = progress == null
        ? null
        : job.remuxing
        ? (progress * 100).round()
        : (progress * 100).floor();
    final state = job.state;
    final data = [
      if (job.finishing && job.outputBytes > 0)
        "${s.dl('outputBytes')} ${_bytes(job.outputBytes)}"
      else
        _bytes(job.received),
      if (job.total > 0 &&
          state == 'running' &&
          !job.finishing &&
          !job.remuxing)
        '/ ${_bytes(job.total)}',
      if (job.speed > 0 && state == 'running' && !job.finishing)
        ' ·  ${_bytes(job.speed)}/s',
    ].join(' ');
    final color = job.localReady && state == 'failed'
        ? palette.warning
        : state == 'failed'
        ? palette.danger
        : (state == 'unindexed' ? palette.warning : palette.accent);
    return DecoratedBox(
      decoration: BoxDecoration(
        color: palette.surface,
        border: Border.all(color: palette.stroke),
        borderRadius: BorderRadius.circular(16),
      ),
      child: Padding(
        padding: const EdgeInsets.all(16),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Row(
              children: [
                Icon(
                  job.saved || job.localReady
                      ? Icons.movie_outlined
                      : Icons.downloading_rounded,
                  color: color,
                  size: 21,
                ),
                const SizedBox(width: 9),
                Expanded(
                  child: Text(
                    job.name + job.ext,
                    maxLines: 2,
                    overflow: TextOverflow.ellipsis,
                    style: const TextStyle(fontWeight: FontWeight.w600),
                  ),
                ),
              ],
            ),
            const SizedBox(height: 10),
            Text(
              '${job.root}/${job.folderName}/',
              style: TextStyle(fontSize: 12, color: palette.textSecondary),
            ),
            if (job.segmentsTotal > 0 && !job.saved && !job.localReady)
              Padding(
                padding: const EdgeInsets.only(top: 6),
                child: Text(
                  'M3U8 · ${job.segmentsDone} / ${s.downloadSegments(job.segmentsTotal)}',
                  style: TextStyle(fontSize: 12, color: palette.textSecondary),
                ),
              ),
            const SizedBox(height: 12),
            if (!job.saved && !job.localReady) ...[
              LinearProgressIndicator(
                value: state == 'running' || state == 'indexing'
                    ? progress
                    : progress ?? 0,
                semanticsValue: percent != null ? '$percent%' : null,
                minHeight: 5,
                borderRadius: BorderRadius.circular(6),
              ),
              const SizedBox(height: 10),
            ],
            Wrap(
              alignment: WrapAlignment.spaceBetween,
              spacing: 12,
              runSpacing: 6,
              children: [
                Text(
                  [
                    s.dl(job.statusLabel),
                    if (job.remuxing) job.outputFormat,
                    if (state == 'running' && job.connections > 0)
                      s.downloadThreads(job.connections),
                    if (percent != null && !job.saved && !job.localReady)
                      '$percent%',
                  ].join(' · '),
                  style: TextStyle(
                    color: color,
                    fontWeight: FontWeight.w600,
                    fontSize: 13,
                  ),
                ),
                Text(
                  data,
                  style: TextStyle(fontSize: 13, color: palette.textSecondary),
                ),
              ],
            ),
            if (job.inlineMux ||
                job.finishing ||
                job.retries > 0 ||
                job.showEta ||
                (state == 'failed' && job.requiredSpace > 0)) ...[
              const SizedBox(height: 6),
              Text(
                [
                  if (job.inlineMux && !job.finishing) s.liveMux(job.outputFormat),
                  if (job.finishing) s.finishElapsed(job.finishSeconds),
                  if (job.showEta) s.transferEta(job.downloadEta!),
                  if (job.retrySeconds > 0) ...[
                    s.networkReason(job.networkReason),
                    s.retryNotice(job.retrySeconds),
                  ] else if (job.retries > 0)
                    "${s.dl('retryCount')} ${job.retries}",
                  if (state == 'failed' && job.requiredSpace > 0)
                    s.capacityText(
                      _bytes(job.availableSpace),
                      _bytes(job.requiredSpace),
                    ),
                ].join('  ·  '),
                style: TextStyle(
                  fontSize: 12.5,
                  height: 1.45,
                  color: job.retrySeconds > 0
                      ? palette.warning
                      : palette.textSecondary,
                ),
              ),
            ],
            if (job.error.isNotEmpty &&
                (state == 'failed' ||
                    (state == 'unindexed' && job.error != 'index'))) ...[
              const SizedBox(height: 8),
              Text(
                job.networkReason.isNotEmpty &&
                        const {
                          'network',
                          'http',
                          'incomplete',
                        }.contains(job.error)
                    ? s.networkReason(job.networkReason)
                    : s.downloadError(job.error, cipher: job.cipher),
                style: TextStyle(
                  color: job.localReady ? palette.textSecondary : color,
                  fontSize: 13,
                  height: 1.45,
                ),
              ),
            ],
            if (job.localReady && job.error != 'remux') ...[
              const SizedBox(height: 6),
              Text(
                s.dl('localReady'),
                style: TextStyle(color: palette.textSecondary, fontSize: 13),
              ),
            ],
            if (!const {'indexing', 'pausing', 'removing'}.contains(state) &&
                !(job.finishing && job.finishStage == 'publishing')) ...[
              const SizedBox(height: 6),
              Wrap(
                alignment: WrapAlignment.end,
                spacing: 8,
                children: [
                  TextButton(
                    key: job.recordOnly
                        ? const ValueKey('download-remove_record')
                        : null,
                    onPressed: () => _command(
                      context,
                      ref,
                      job.recordOnly ? 'remove_record' : 'remove',
                    ),
                    style: TextButton.styleFrom(
                      foregroundColor: job.saved
                          ? palette.textSecondary
                          : palette.danger,
                    ),
                    child: Text(s.dl(job.removeLabel)),
                  ),
                  if (state == 'done' && job.path.isNotEmpty)
                    _DownloadPlayButton(key: ValueKey(job.id), job: job),
                  if (state == 'running' || state == 'queued')
                    TextButton.icon(
                      onPressed: () => _command(context, ref, 'pause'),
                      icon: const Icon(Icons.pause_rounded),
                      label: Text(s.dl('pause')),
                    ),
                  if (job.paused && job.hls)
                    TextButton(
                      key: const Key('change-hls-format'),
                      onPressed: () => _chooseOutput(context, ref, job),
                      child: Text(s.dl('output')),
                    ),
                  if (job.paused && !job.localReady)
                    TextButton(
                      key: const Key('replace-link'),
                      onPressed: () => showModalBottomSheet<void>(
                        context: context,
                        useSafeArea: true,
                        showDragHandle: true,
                        isScrollControlled: true,
                        builder: (_) => _ReplaceLink(job),
                      ),
                      child: Text(s.dl('replace')),
                    ),
                  if (job.canMatchFile)
                    TextButton.icon(
                      key: const ValueKey('download-index_file'),
                      onPressed: () => _command(context, ref, 'index_file'),
                      icon: const Icon(Icons.fact_check_outlined),
                      label: Text(s.dl('matchFile')),
                    ),
                  if (job.paused || state == 'unindexed')
                    TextButton.icon(
                      onPressed: () => _command(context, ref, 'resume'),
                      icon: const Icon(Icons.play_arrow_rounded),
                      label: Text(
                        job.localReady
                            ? s.dl('finishLocal')
                            : state == 'unindexed'
                            ? s.dl('index')
                            : job.received > 0 && !job.resumable
                            ? s.dl('restart')
                            : state == 'failed'
                            ? s.retry
                            : s.dl('resume'),
                      ),
                    ),
                ],
              ),
            ],
          ],
        ),
      ),
    );
  }
}

class _DownloadPlayButton extends ConsumerStatefulWidget {
  const _DownloadPlayButton({super.key, required this.job});
  final Download job;

  @override
  ConsumerState<_DownloadPlayButton> createState() =>
      _DownloadPlayButtonState();
}

class _DownloadPlayButtonState extends ConsumerState<_DownloadPlayButton> {
  bool _busy = false;

  Future<void> _play() async {
    if (_busy) return;
    setState(() => _busy = true);
    final job = widget.job;
    final api = ref.read(apiClientProvider);
    final s = ref.read(stringsProvider);
    try {
      // A task can outlive its file or library. Use the indexed identifier
      // and verify the exact part again instead of guessing from the title.
      final response = await api.getJson(
        '/api/showcase/video/lookup',
        queryParameters: {'path': job.path, 'mobile_view': true},
      );
      if (!mounted ||
          ModalRoute.of(context)?.isCurrent != true ||
          ref.read(apiClientProvider) != api ||
          job.id != widget.job.id) {
        return;
      }
      final raw = response['video'];
      final video = response['success'] == true && raw is Map<String, dynamic>
          ? VideoItem.fromJson(raw)
          : null;
      final part = video?.playbackPaths.indexOf(job.path) ?? -1;
      if (video == null || part < 0) {
        ScaffoldMessenger.of(
          context,
        ).showSnackBar(SnackBar(content: Text(s.videoNotInLibrary)));
        return;
      }
      await Navigator.of(context).push(
        MaterialPageRoute<void>(
          builder: (_) => BuiltInPlayerPage(
            api: api,
            title: video.title.isEmpty ? job.name : video.title,
            partPaths: video.playbackPaths,
            partTokens: video.partTokens,
            initialPartIndex: part,
          ),
        ),
      );
    } catch (_) {
      if (mounted && ModalRoute.of(context)?.isCurrent == true) {
        ScaffoldMessenger.of(
          context,
        ).showSnackBar(SnackBar(content: Text(s.loadLibraryFailed)));
      }
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  @override
  Widget build(BuildContext context) => FilledButton.tonalIcon(
    onPressed: _busy ? null : _play,
    icon: const Icon(Icons.play_arrow_rounded),
    label: Text(ref.watch(stringsProvider).playVideo),
  );
}
