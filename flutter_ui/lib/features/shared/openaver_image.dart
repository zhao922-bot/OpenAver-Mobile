import 'package:cached_network_image/cached_network_image.dart';
import 'package:flutter/material.dart';
import '../../core/api_client.dart';
import '../../core/app_theme.dart';
import '../../core/performance_metrics.dart';
import 'diagnostic_image.dart';

int defaultGridColumns(double width) => width >= 1000 ? 5 : width >= 720 ? 4 : 3;

/// Match the grid's two 10 dp outer gutters and 8 dp inter-column spacing.
/// The exact pixel width is also part of Flutter's decoded image cache key.
int libraryThumbnailWidth(double width, double pixelRatio, {int? columns}) {
  final count = columns ?? defaultGridColumns(width);
  final cellWidth = (width - 20 - 8 * (count - 1)) / count;
  return (cellWidth * pixelRatio).ceil().clamp(200, 900);
}

/// Cached network image widget with local auth header support and optional
/// sized decoding (`memCacheWidth`) for grid/list thumbnails.
class OpenAverNetworkImage extends StatelessWidget {
  const OpenAverNetworkImage({
    super.key,
    required this.api,
    required this.url,
    this.fit = BoxFit.cover,
    this.alignment = Alignment.center,
    this.width,
    this.height,
    this.fullResolution = false,
    this.targetDecodeWidth,
    this.errorIcon = Icons.broken_image_outlined,
    this.placeholder,
    this.fallback,
  });

  final ApiClient api;
  final String url;
  final BoxFit fit;
  final Alignment alignment;
  final double? width;
  final double? height;
  final bool fullResolution;
  final int? targetDecodeWidth;
  final IconData errorIcon;
  final Widget? placeholder;
  final Widget? fallback;

  static final _cacheKeys = Expando<Map<String, String>>();
  static final _galleryRevision = Expando<int>();

  /// A successful scan can replace a file without changing its local URL.
  /// Keep cached images for unrelated online searches and profile photos.
  static int refreshGallery(ApiClient api) {
    final previous = _galleryRevision[api] ?? 0;
    final now = DateTime.now().microsecondsSinceEpoch;
    return _galleryRevision[api] = now > previous ? now : previous + 1;
  }

  /// Restore before the first request, never overwrite a newer live scan.
  static void restoreGalleryRevision(ApiClient api, int revision) {
    if (revision > 0) _galleryRevision[api] ??= revision;
  }

  static String? cacheKeyFor(ApiClient api, String resolved) {
    final key = _cacheKeys[api]?[resolved];
    final revision = _galleryRevision[api];
    if (revision == null || !resolved.startsWith('${api.baseUrl}/api/gallery/')) {
      return key;
    }
    return '${key ?? resolved}#scan-$revision';
  }

  static Future<void> evictUrl(ApiClient api, String pathOrUrl) async {
    final resolved = api.resolveUrl(pathOrUrl);
    if (resolved.isEmpty) return;
    final keys = _cacheKeys[api] ??= {};
    final previous = cacheKeyFor(api, resolved) ?? resolved;
    // A new provider key refreshes all thumbnail decode sizes at the same URL.
    keys[resolved] = '$resolved#${DateTime.now().microsecondsSinceEpoch}';
    try {
      await CachedNetworkImage.evictFromCache(resolved, cacheKey: previous);
    } catch (error) {
      // The fresh provider key still bypasses the previous disk and memory entries.
      debugPrint('Image cache eviction failed: $error');
    }
  }

  @override
  Widget build(BuildContext context) {
    final palette = OpenAverPalette.of(context);
    final resolved = api.resolveUrl(url);
    if (resolved.isEmpty) {
      return Container(
        width: width,
        height: height,
        color: palette.surfaceHigh,
        child: Icon(errorIcon, color: palette.accent),
      );
    }

    int? memCacheWidth;
    if (!fullResolution) {
      if (targetDecodeWidth != null && targetDecodeWidth! > 0) {
        memCacheWidth = targetDecodeWidth;
      } else {
        final dpr = MediaQuery.maybeDevicePixelRatioOf(context) ?? 2.0;
        if (width != null && width!.isFinite && width! > 0) {
          memCacheWidth = (width! * dpr).round().clamp(160, 1200);
        } else {
          final screenW = MediaQuery.maybeSizeOf(context)?.width ?? 390.0;
          memCacheWidth = (screenW * dpr * 0.5).round().clamp(240, 1080);
        }
      }
    }

    final cacheKey = cacheKeyFor(api, resolved);
    final image = CachedNetworkImage(
      key: ValueKey(cacheKey ?? resolved),
      cacheKey: cacheKey,
      imageUrl: resolved,
      httpHeaders: api.authHeaders,
      fit: fit,
      alignment: alignment,
      width: width,
      height: height,
      memCacheWidth: memCacheWidth,
      fadeInDuration: const Duration(milliseconds: 140),
      fadeOutDuration: placeholder == null
          ? const Duration(seconds: 1)
          : const Duration(milliseconds: 140),
      placeholder: (_, _) => placeholder ?? Container(
        width: width,
        height: height,
        color: palette.surfaceHigh,
      ),
      errorWidget: (_, _, _) => fallback ?? Container(
        width: width,
        height: height,
        color: palette.surfaceHigh,
        child: Icon(errorIcon, color: palette.accent),
      ),
    );
    if (resolved.startsWith('${api.baseUrl}/')) {
      final kind = switch (Uri.tryParse(resolved)?.path) {
        '/api/gallery/thumb' => CoverKind.thumb,
        '/api/gallery/image' => CoverKind.image,
        '/api/proxy-image' => CoverKind.remote,
        _ => null,
      };
      if (kind != null && (performanceEnabled || kind == CoverKind.thumb)) {
        return DiagnosticImage(
          key: ValueKey((cacheKey ?? resolved, memCacheWidth)),
          kind: kind, image: image,
        );
      }
    }
    return image;
  }
}
