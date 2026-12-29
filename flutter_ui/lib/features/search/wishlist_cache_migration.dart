import 'package:cached_network_image/cached_network_image.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter_cache_manager/flutter_cache_manager.dart';

/// Old Android releases decoded a second copy through the loopback image URL.
/// Match only that route, including old ports. Shared search images stay intact.
bool isWishlistCacheEntry(CacheObject row) {
  if (!row.url.contains('/api/wishlist/cover?') || row.key != row.url) {
    return false;
  }
  final uri = Uri.tryParse(row.url);
  return uri != null &&
      uri.scheme == 'http' &&
      uri.host == '127.0.0.1' &&
      uri.path == '/api/wishlist/cover' &&
      (uri.queryParameters['number']?.isNotEmpty ?? false) &&
      RegExp(r'^[a-zA-Z0-9_-]+(?:\.[a-zA-Z0-9]+)?$').hasMatch(row.relativePath);
}

Future<void> retireWishlistImages() async {
  try {
    final manager = CachedNetworkImageProvider.defaultCacheManager;
    if (manager is! CacheManager) return;
    final repo = manager.config.repo;
    // The manager owns its own connection, so balance this extra reader.
    await repo.open();
    try {
      final rows = await repo.getAllObjects();
      for (final row in rows.where(isWishlistCacheEntry)) {
        await manager.store.removeCachedFile(row);
      }
    } finally {
      await repo.close();
    }
  } catch (_) {
    debugPrint('Old bookmark image cleanup will retry on next launch');
  }
}
