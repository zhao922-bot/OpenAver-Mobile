import 'dart:async';

import 'package:cached_network_image/cached_network_image.dart';
import 'package:flutter/material.dart';

import '../../core/api_client.dart';
import '../../core/performance_metrics.dart';
import 'openaver_image.dart';
import 'thumbnail_warmup.dart';

int detailCoverWidth(BuildContext context, {bool splitOnWide = false}) {
  final width = MediaQuery.sizeOf(context).width;
  final logical = splitOnWide && width >= 720 ? 360.0 : width - 32;
  return (logical * MediaQuery.devicePixelRatioOf(context)).ceil().clamp(
    320,
    1440,
  );
}

List<({String url, int width})> libraryCoverPreviews(
  BuildContext context,
  String url,
) {
  final media = MediaQuery.of(context);
  final width = media.size.width - media.padding.horizontal;
  // Include the optional grid column counts and the list's fixed size.
  final widths = {
    for (final columns in {defaultGridColumns(width), 2, 3, 4})
      libraryThumbnailWidth(width, media.devicePixelRatio, columns: columns),
    260,
  };
  return [for (final width in widths) (url: url, width: width)];
}

// Match the provider and decode width used by OpenAverNetworkImage. Both
// providers return synchronous keys, so a cache miss never triggers a fetch.
ResizeImage _provider(
  ApiClient api,
  String path,
  int width, {
  bool preload = false,
}) {
  final url = api.resolveUrl(path);
  return ResizeImage(
    CachedNetworkImageProvider(
      url,
      cacheKey: OpenAverNetworkImage.cacheKeyFor(api, url),
      headers: {...api.authHeaders, if (preload) 'x-oa-preload': '1'},
    ),
    width: width,
  );
}

ImageCacheStatus? _cacheStatus(ResizeImage provider) {
  ImageCacheStatus? status;
  provider.obtainKey(ImageConfiguration.empty).then((key) {
    status = imageCache.statusForKey(key);
  });
  return status;
}

/// Share the same key and stream as the visible cover, even if the user
/// swipes to it before decoding finishes. Never speculate on a remote URL.
/// The caller can release the warmup hold early when leaving the route.
VoidCallback? precacheLibraryCover(
  BuildContext context,
  ThumbnailWarmup warmup,
  String path,
) {
  const prefix = '/api/gallery/image?path=';
  if (!path.startsWith(prefix) ||
      path.length == prefix.length ||
      path.contains('#') ||
      !warmup.canPrefetchCover) {
    return null;
  }
  final width = detailCoverWidth(context, splitOnWide: true);
  // Allow for a portrait bitmap (6 bytes per width squared), leaving two
  // thirds of the available memory for interactive loads and transitions.
  final free = imageCache.maximumSizeBytes - imageCache.currentSizeBytes;
  if (imageCache.maximumSize == 0 || free < width * width * 18) return null;
  final provider = _provider(warmup.api, path, width, preload: true);
  if (_cacheStatus(provider)?.tracked != false) return null;
  final release = warmup.pause();
  Future<void> load() async {
    var failed = false;
    try {
      await precacheImage(provider, context, onError: (_, _) => failed = true);
    } finally {
      release();
      logMetric({'event': 'cover_preload', 'failed': failed});
    }
  }

  unawaited(load());
  return release;
}

/// Decode the original once at the display size. While waiting, only reuse
/// images that the list has already decoded successfully.
class DetailCover extends StatelessWidget {
  const DetailCover({
    super.key,
    required this.api,
    required this.url,
    required this.previews,
    required this.decodeWidth,
    this.alignment = Alignment.center,
  });

  final ApiClient api;
  final String url;
  final List<({String url, int width})> previews;
  final int decodeWidth;
  final Alignment alignment;

  @override
  Widget build(BuildContext context) {
    Widget? preview;
    for (final candidate in previews) {
      if (!candidate.url.startsWith('/api/')) continue;
      final image = _provider(api, candidate.url, candidate.width);
      if (_cacheStatus(image)?.keepAlive != true) continue;
      preview = Image(
        image: image,
        alignment: alignment,
        fit: BoxFit.cover,
        errorBuilder: (_, _, _) => const SizedBox.shrink(),
      );
      break;
    }
    return OpenAverNetworkImage(
      api: api,
      url: url,
      alignment: alignment,
      targetDecodeWidth: decodeWidth,
      errorIcon: Icons.movie_outlined,
      placeholder: preview,
      fallback: preview,
    );
  }
}
