import 'package:cached_network_image/cached_network_image.dart';
import 'package:flutter/material.dart';
import 'package:flutter_cache_manager/flutter_cache_manager.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:flutter_ui/core/api_client.dart';
import 'package:flutter_ui/core/performance_metrics.dart';
import 'package:flutter_ui/features/shared/openaver_image.dart';

class _CaptureFiles extends Fake implements BaseCacheManager {
  final calls = <Map<String, String>>[];

  @override
  Stream<FileResponse> getFileStream(
    String url, {
    String? key,
    Map<String, String>? headers,
    bool withProgress = false,
  }) {
    calls.add(headers ?? {});
    return const Stream.empty();
  }
}

void main() {
  testWidgets(
    'queued thumbnails in the viewport cache wait for a visible cell',
    (tester) async {
      final files = _CaptureFiles();
      final previous = CachedNetworkImageProvider.defaultCacheManager;
      CachedNetworkImageProvider.defaultCacheManager = files;
      final api = ApiClient(port: 9876, token: 'test-auth');
      final controller = ScrollController();
      addTearDown(() {
        controller.dispose();
        api.dio.close();
        CachedNetworkImageProvider.defaultCacheManager = previous;
        PaintingBinding.instance.imageCache.clear();
        PaintingBinding.instance.imageCache.clearLiveImages();
      });
      await tester.pumpWidget(
        MaterialApp(
          home: Center(
            child: SizedBox(
              height: 100,
              child: ListView.builder(
                controller: controller,
                itemExtent: 100,
                itemCount: 4,
                itemBuilder: (context, index) => OpenAverNetworkImage(
                  api: api,
                  url: '/api/gallery/thumb?path=item-$index',
                ),
              ),
            ),
          ),
        ),
      );
      await tester.pump();
      expect(files.calls, hasLength(1));
      controller.jumpTo(200);
      await tester.pump();
      await tester.pump();
      expect(files.calls, hasLength(2));
      await tester.pumpWidget(const SizedBox.shrink());
    },
  );
  testWidgets('Only local gallery thumbnails get an anonymous diagnostic id', (
    tester,
  ) async {
    final files = _CaptureFiles();
    final previous = CachedNetworkImageProvider.defaultCacheManager;
    CachedNetworkImageProvider.defaultCacheManager = files;
    final api = ApiClient(port: 9876, token: 'test-auth');
    addTearDown(() {
      api.dio.close();
      CachedNetworkImageProvider.defaultCacheManager = previous;
      PaintingBinding.instance.imageCache.clear();
      PaintingBinding.instance.imageCache.clearLiveImages();
    });
    for (final path in [
      '/api/gallery/thumb?path=private',
      'https://example.invalid/api/gallery/thumb?path=other',
    ]) {
      await tester.pumpWidget(
        MaterialApp(
          home: OpenAverNetworkImage(api: api, url: path),
        ),
      );
      await tester.pump();
    }
    expect(files.calls, hasLength(2));
    final local = files.calls.first;
    expect(local['Authorization'], 'Bearer test-auth');
    if (performanceEnabled) {
      expect(local['x-oa-perf'], matches(RegExp(r'^\d{1,10}$')));
    } else {
      expect(local.containsKey('x-oa-perf'), isFalse);
    }
    expect(files.calls.last.containsKey('x-oa-perf'), isFalse);
  });
}
