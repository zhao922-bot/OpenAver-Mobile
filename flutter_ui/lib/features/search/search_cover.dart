import 'package:flutter/material.dart';

import '../../core/api_client.dart';
import '../../core/models/search_models.dart';
import '../shared/detail_cover.dart';
import '../shared/openaver_image.dart';

String proxySearchImage(String raw) {
  if (raw.isEmpty || raw.startsWith('/api/')) return raw;
  return '/api/proxy-image?url=${Uri.encodeQueryComponent(raw)}';
}

class SearchCover extends StatelessWidget {
  const SearchCover({
    super.key,
    required this.api,
    required this.item,
    this.detail = false,
  });

  final ApiClient api;
  final SearchResultItem item;
  final bool detail;
  static const _width = 280;
  // Scrolling or pushing the detail route can remount a row. Remember a
  // rejected resize only for this result object, never across searches.
  static final _failedResize = Expando<bool>();

  @override
  Widget build(BuildContext context) {
    final original = proxySearchImage(item.cover);
    final small = _failedResize[item] == true
        ? original
        : proxySearchImage(item.listCover);
    if (detail) {
      return DetailCover(
        api: api,
        url: original,
        decodeWidth: detailCoverWidth(context),
        previews: [
          (url: small, width: _width),
          if (original != small) (url: original, width: _width),
        ],
      );
    }
    final full = OpenAverNetworkImage(
      api: api,
      url: original,
      targetDecodeWidth: _width,
    );
    if (small == original) return full;
    return StatefulBuilder(
      builder: (context, rebuild) {
        if (_failedResize[item] == true) return full;
        return OpenAverNetworkImage(
          api: api,
          url: small,
          targetDecodeWidth: _width,
          fallback: Builder(
            builder: (_) {
              // Unmount the failed stream before a TickerMode change on navigation
              // would cause Image to resolve it and issue another failed request.
              _failedResize[item] = true;
              WidgetsBinding.instance.addPostFrameCallback((_) {
                if (context.mounted) rebuild(() {});
              });
              // Mount the original only after the failed widget is removed
              // so an immediate error can't trigger a duplicate request.
              return const SizedBox.shrink();
            },
          ),
        );
      },
    );
  }
}
