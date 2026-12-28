import 'package:cached_network_image/cached_network_image.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter/widgets.dart';
import 'package:flutter_cache_manager/flutter_cache_manager.dart';
import 'package:octo_image/octo_image.dart';

import '../../core/performance_metrics.dart';
import 'thumbnail_queue.dart';

const _header = 'x-oa-perf';

/// Observe dispatch after the cache manager's own queue, before local HTTP.
/// No URL, header or media value is retained in the emitted metrics.
class _TimingHttpService extends HttpFileService {
  @override
  Future<FileServiceResponse> get(
    String url, {
    Map<String, String>? headers,
  }) async {
    final trace = DiagnosticCacheManager._active[headers?[_header]];
    trace?.dispatched();
    final response = await super.get(url, headers: headers);
    trace?.response();
    return response;
  }
}

/// Same key, storage, eviction and network service as DefaultCacheManager.
/// Observe the actual first file delivered, including stale-while-revalidate.
class DiagnosticCacheManager extends CacheManager with ImageCacheManager {
  DiagnosticCacheManager()
    : super(Config(DefaultCacheManager.key, fileService: _TimingHttpService()));
  static final _active = <String, CoverMetrics>{};

  @override
  Stream<FileResponse> getFileStream(
    String url, {
    String? key,
    Map<String, String>? headers,
    bool withProgress = false,
  }) {
    final stream = super.getFileStream(
      url,
      key: key,
      headers: headers,
      withProgress: withProgress,
    );
    final metrics = _active[headers?[_header]];
    if (metrics == null) return stream;
    return stream.map((response) {
      if (response is FileInfo && response.source != FileSource.NA) {
        metrics.file(
          fromCache: response.source == FileSource.Cache,
          status: response.statusCode,
        );
      }
      return response;
    });
  }
}

/// Observe the existing OctoImage child. Rebuilding a second Image in
/// CachedNetworkImage.imageBuilder would bypass its decode size and load twice.
class DiagnosticImage extends StatefulWidget {
  const DiagnosticImage({super.key, required this.kind, required this.image});
  final CoverKind kind;
  final CachedNetworkImage image;

  @override
  State<DiagnosticImage> createState() => _DiagnosticImageState();
}

class _DiagnosticImageState extends State<DiagnosticImage> {
  final _queue = ThumbnailQueue.shared;
  ScrollPosition? _position;
  bool _activeTab = true;
  bool _started = false;
  bool _finished = false;
  late final CoverMetrics _metrics;
  late final CachedNetworkImageProvider _provider;
  late final ImageProvider _sizedProvider;

  @override
  void initState() {
    super.initState();
    final image = widget.image;
    _metrics = CoverMetrics(widget.kind);
    final id = _metrics.id.toString();
    if (performanceEnabled) DiagnosticCacheManager._active[id] = _metrics;
    _provider = CachedNetworkImageProvider(
      image.imageUrl,
      cacheKey: image.cacheKey,
      headers: performanceEnabled
          ? {...?image.httpHeaders, _header: id}
          : image.httpHeaders,
    );
    // Both providers below return synchronous keys. Inspect before OctoImage
    // resolves the stream, without starting another request or pinning a bitmap.
    _sizedProvider = ResizeImage.resizeIfNeeded(
      image.memCacheWidth,
      image.memCacheHeight,
      _provider,
    );
    _sizedProvider.obtainKey(ImageConfiguration.empty).then((key) {
      final state = PaintingBinding.instance.imageCache.statusForKey(key);
      if (state.pending) {
        _metrics.source = CoverSource.pending;
      } else if (state.keepAlive || state.live) {
        _metrics.source = CoverSource.memory;
      }
    });
  }

  void _listen(ScrollPosition? position) {
    if (identical(position, _position)) return;
    _position?.removeListener(_queue.schedule);
    _position?.isScrollingNotifier.removeListener(_queue.schedule);
    _position = position;
    position?.addListener(_queue.schedule);
    position?.isScrollingNotifier.addListener(_queue.schedule);
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    if (_started) return;
    final position = Scrollable.maybeOf(context)?.position;
    if (widget.kind != CoverKind.thumb ||
        position == null ||
        _metrics.source != CoverSource.unknown) {
      _started = true;
      _metrics.admitted();
      _listen(null);
      _queue.remove(this);
      return;
    }
    _activeTab = TickerMode.valuesOf(context).enabled;
    _listen(position);
    _queue.add(this, _visible, () {
      _listen(null);
      _metrics.admitted();
      setState(() => _started = true);
    });
  }

  bool _visible() {
    if (!mounted || !_activeTab || _position == null) return false;
    final box = context.findRenderObject();
    if (box is! RenderBox || !box.attached || !box.hasSize) return false;
    final RenderObject? viewport = RenderAbstractViewport.maybeOf(box);
    if (viewport is! RenderBox) return true;
    final bounds =
        box.localToGlobal(Offset.zero, ancestor: viewport) & box.size;
    if (!bounds.overlaps(Offset.zero & viewport.size)) return false;
    _metrics.visible();
    return !_position!.isScrollingNotifier.value ||
        !Scrollable.recommendDeferredLoadingForContext(context);
  }

  @override
  void deactivate() {
    if (!_started) {
      _queue.remove(this);
      _listen(null);
    }
    super.deactivate();
  }

  void _finish({bool failed = false}) {
    if (_finished) return;
    _finished = true;
    _listen(null);
    _queue.remove(this);
    if (performanceEnabled) {
      DiagnosticCacheManager._active.remove(_metrics.id.toString());
      _metrics.finish(failed: failed);
    }
  }

  @override
  void dispose() {
    _finish();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final image = widget.image;
    if (!_started) return image.placeholder!(context, image.imageUrl);
    Widget rendered(Widget child) {
      if (_metrics.ready()) {
        WidgetsBinding.instance.addPostFrameCallback((_) => _finish());
      }
      return child;
    }

    Widget failed(BuildContext context, Object error, StackTrace? stack) {
      _finish(failed: true);
      return image.errorWidget!(context, image.imageUrl, error);
    }

    if (widget.kind == CoverKind.thumb) {
      // A grid already paints its placeholder. Avoid running two opacity
      // animations and compositing a separate stack on every scrolling cell.
      return Image(
        image: _sizedProvider,
        width: image.width,
        height: image.height,
        fit: image.fit,
        alignment: image.alignment,
        filterQuality: image.filterQuality,
        frameBuilder: (context, child, frame, synchronous) => frame == null
            ? image.placeholder!(context, image.imageUrl)
            : rendered(child),
        errorBuilder: failed,
      );
    }
    return OctoImage(
      image: _provider,
      width: image.width,
      height: image.height,
      fit: image.fit,
      alignment: image.alignment,
      filterQuality: image.filterQuality,
      memCacheWidth: image.memCacheWidth,
      memCacheHeight: image.memCacheHeight,
      fadeInDuration: image.fadeInDuration,
      fadeOutDuration: image.fadeOutDuration,
      fadeInCurve: image.fadeInCurve,
      fadeOutCurve: image.fadeOutCurve,
      placeholderBuilder: (context) =>
          image.placeholder!(context, image.imageUrl),
      imageBuilder: (context, child) => rendered(child),
      errorBuilder: failed,
    );
  }
}
