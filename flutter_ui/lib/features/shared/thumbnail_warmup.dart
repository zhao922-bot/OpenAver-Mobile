import 'dart:async';
import 'dart:collection';

import 'package:cached_network_image/cached_network_image.dart';
import 'package:dio/dio.dart';
import 'package:flutter/widgets.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../core/api_client.dart';
import '../../core/app_providers.dart';
import '../../core/performance_metrics.dart';
import 'openaver_image.dart';
import 'thumbnail_queue.dart';

final thumbnailWarmupProvider = Provider<ThumbnailWarmup>((ref) {
  final work = ThumbnailWarmup(ref.watch(apiClientProvider));
  ref.onDispose(work.dispose);
  return work;
});

/// Keep extra previews under a third of the free cache and an 18 MiB budget.
/// The 6 bytes per width squared estimate includes portrait height and RGBA.
int thumbnailPreviewCount(int widthPx, int freeBytes) {
  if (widthPx <= 0 || freeBytes <= 0) return 12;
  final budget = (freeBytes ~/ 3).clamp(0, 18 << 20);
  return (budget ~/ (widthPx * widthPx * 6)).clamp(12, 24);
}

/// Predecode up to two screens and queue remaining missing WebP files
/// in library order. One open at a time leaves a generation slot
/// free for interactive requests. No timers survive a stopped session.
class ThumbnailWarmup {
  ThumbnailWarmup(
    this.api, {
    Future<void> Function(String url, int page)? prime,
  }) : _override = prime;
  final ApiClient api;
  final Future<void> Function(String, int)? _override;
  static const _quiet = Duration(milliseconds: 1400);
  static const _step = Duration(milliseconds: 55);
  final _activity = Stopwatch()..start();
  int _lastScrollMs = -250;
  static const _afterScanDelay = Duration(milliseconds: 240);
  static const _previewStep = Duration(milliseconds: 16);
  final _urls = Queue<String>();
  final _preview = <String>{};
  BuildContext? Function()? viewport;
  Timer? _timer;
  Future<void>? _active;
  bool _enabled = false,
      _foreground = true,
      _disposed = false,
      _finished = true;
  int _holds = 0, _generation = 0, _nextPage = 1, _pages = 1;
  int _warmed = 0, _failed = 0;
  bool get held => _holds > 0 || !_foreground || _disposed;
  bool get canPrefetchCover =>
      !held && _active == null && !ThumbnailQueue.shared.busy;
  bool get _allowed => _enabled && !held && !_finished;

  void configure(bool enabled) {
    if (_disposed || _enabled == enabled) return;
    _enabled = enabled;
    _restart();
  }

  void afterScan() {
    // The user often goes straight to the grid after the progress indicator
    // stops. Start the single-file preview queue after that transition only.
    if (_enabled && !_disposed) _restart(delay: _afterScanDelay);
  }

  void _restart({Duration delay = _quiet}) {
    _generation++;
    _urls.clear();
    _preview.clear();
    _warmed = 0;
    _failed = 0;
    _nextPage = _pages = 1;
    _finished = !_enabled;
    _defer(delay);
  }

  void interaction() => _defer(_quiet);

  void scroll(ScrollNotification event) {
    if (!_allowed) return;
    // Defer for the whole gesture and fling without replacing a Timer on every frame.
    final now = _activity.elapsedMilliseconds;
    if (event is ScrollStartNotification ||
        event is ScrollEndNotification ||
        now - _lastScrollMs >= 250) {
      _lastScrollMs = now;
      interaction();
    }
  }

  int _previewLimit() {
    final context = viewport?.call();
    if (context == null || !context.mounted) return 12;
    final metrics = MediaQuery.of(context);
    final width = metrics.size.width - metrics.padding.horizontal;
    if (width <= 0 || width >= 840) return 12;
    final cache = PaintingBinding.instance.imageCache;
    return thumbnailPreviewCount(
      libraryThumbnailWidth(width, metrics.devicePixelRatio),
      cache.maximumSizeBytes - cache.currentSizeBytes,
    );
  }

  void _defer(Duration delay) {
    _timer?.cancel();
    _timer = null;
    if (_allowed) _schedule(delay);
  }

  set foreground(bool value) {
    if (_foreground == value) return;
    _foreground = value;
    interaction();
  }

  VoidCallback pause() {
    _holds++;
    interaction();
    var released = false;
    return () {
      if (released) return;
      released = true;
      _holds--;
      if (_holds == 0) interaction();
    };
  }

  Future<void> clear() async {
    _generation++;
    _finished = true;
    _urls.clear();
    _preview.clear();
    interaction();
    await _active;
  }

  void _schedule(Duration delay) {
    if (!_allowed || _timer != null) return;
    _timer = Timer(delay, () {
      _timer = null;
      if (!_allowed) return;
      if (_active != null || ThumbnailQueue.shared.busy) {
        _schedule(const Duration(milliseconds: 250));
        return;
      }
      _active = _doOne(_generation).whenComplete(() {
        _active = null;
        final preview = _urls.isNotEmpty && _preview.contains(_urls.first);
        _schedule(preview ? _previewStep : _step);
      });
    });
  }

  Future<void> _doOne(int generation) async {
    if (_urls.isEmpty) {
      if (_nextPage > _pages) {
        _finished = true;
        logMetric({'event': 'warm_end', 'ready': _warmed, 'failed': _failed});
        return;
      }
      try {
        final page = _nextPage;
        final reply = await api.getJson(
          '/api/showcase/videos',
          queryParameters: {
            'paged': true,
            'page': page,
            'per_page': 128,
            'missing_thumbnails': true,
          },
        );
        if (_disposed || generation != _generation) return;
        if (reply['success'] != true ||
            reply['page'] != page ||
            reply['thumbnails'] is! List) {
          _finished = true;
          return;
        }
        _pages = (reply['total_pages'] as num?)?.toInt() ?? page;
        _nextPage = page + 1;
        Iterable<String> localOnly(List source) =>
            source.whereType<String>().where(
              (url) =>
                  url.startsWith('/api/gallery/thumb?path=') &&
                  !url.contains('#'),
            );
        _preview.clear();
        if (page == 1 && reply['preview'] is List) {
          _preview.addAll(
            localOnly(reply['preview'] as List).take(_previewLimit()),
          );
        }
        final local = localOnly(reply['thumbnails'] as List).toSet();
        _urls.addAll({..._preview, ...local});
        logMetric({
          'event': 'warm_page',
          'page': page,
          'missing': local.length,
          'preview': _preview.length,
        });
      } catch (_) {
        if (generation == _generation) logMetric({'event': 'warm_page_error'});
        if (generation == _generation) _finished = true;
      }
      return;
    }
    final url = _urls.removeFirst();
    try {
      await (_override ?? _prime)(url, _nextPage - 1);
      if (generation == _generation) _warmed++;
    } catch (_) {
      if (generation == _generation) _failed++;
    }
  }

  Future<void> _prime(String path, int page) async {
    const header = {'x-oa-preload': '1'};
    if (page == 1) {
      final url = api.resolveUrl(path);
      final manager = CachedNetworkImageProvider.defaultCacheManager;
      final key = OpenAverNetworkImage.cacheKeyFor(api, url);
      final context = viewport?.call();
      if (_preview.contains(path) && context != null && context.mounted) {
        final media = MediaQuery.of(context);
        final width = media.size.width - media.padding.horizontal;
        // On large screens the optional navigation rail changes the grid
        // width. Only cache bytes when we can't predict the decode size.
        if (width > 0 && width < 840) {
          final provider = ResizeImage.resizeIfNeeded(
            libraryThumbnailWidth(width, media.devicePixelRatio),
            null,
            CachedNetworkImageProvider(
              url,
              cacheKey: key,
              headers: {...api.authHeaders, ...header},
            ),
          );
          var failed = false;
          await precacheImage(
            provider,
            context,
            onError: (_, _) => failed = true,
          );
          if (failed) throw StateError('Preview unavailable');
          return;
        }
      }
      // A fresh scan uses a unique key, so a file already in this session's
      // cache was fetched by a visible tile while the idle queue was paused.
      if (key != null && await manager.getFileFromMemory(key) != null) return;
      await manager.downloadFile(
        url,
        key: key,
        authHeaders: {...api.authHeaders, ...header},
      );
    } else {
      // Leave room in the 200-entry Flutter cache for visible items. Later
      // pages still populate the app's backend cache, with no bitmap decoding.
      final response = await api.dio.get<List<int>>(
        path,
        options: Options(
          responseType: ResponseType.bytes,
          followRedirects: false,
          headers: header,
          receiveTimeout: const Duration(seconds: 12),
        ),
      );
      if (response.statusCode != 200) throw StateError('Unavailable thumbnail');
    }
  }

  void dispose() {
    _disposed = true;
    _activity.stop();
    viewport = null;
    _generation++;
    _timer?.cancel();
    _urls.clear();
    _preview.clear();
  }
}
