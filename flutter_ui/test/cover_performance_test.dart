import 'dart:async';

import 'package:cached_network_image/cached_network_image.dart';
import 'package:dio/dio.dart';
import 'package:flutter/material.dart';
import 'package:flutter_cache_manager/flutter_cache_manager.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:flutter_ui/core/api_client.dart';
import 'package:flutter_ui/core/app_providers.dart';
import 'package:flutter_ui/core/models/video_item.dart';
import 'package:flutter_ui/features/downloads/downloads.dart';
import 'package:flutter_ui/features/search/search_page.dart';
import 'package:flutter_ui/features/search/wishlist_cache_migration.dart';
import 'package:flutter_ui/features/search/search_result_detail_page.dart';
import 'package:flutter_ui/features/shared/openaver_image.dart';
import 'package:flutter_ui/features/shared/thumbnail_warmup.dart';
import 'package:flutter_ui/features/showcase/sample_gallery_viewer.dart';
import 'package:flutter_ui/features/showcase/video_detail_sheet.dart';

const _cover =
    'https://awsimgsrc.dmm.co.jp/pics_dig/digital/video/demo/demo.jpg';
const _small = '$_cover?w=800';

class _Api extends ApiClient {
  _Api() : super(port: 8642, token: 'local-token') {
    dio.interceptors.add(
      InterceptorsWrapper(
        onRequest: (options, handler) {
          if (options.path == '/api/wishlist' && options.method == 'POST') {
            savedBookmark = Map<String, dynamic>.from(options.data as Map);
          }
          handler.resolve(
            Response(
              requestOptions: options,
              data: options.path == '/api/wishlist' && options.method == 'GET'
                  ? wishlist
                  : {'success': true},
            ),
          );
        },
      ),
    );
  }

  Map<String, dynamic>? savedBookmark;
  final wishlist = <Map<String, dynamic>>[];
  List<String> covers = [_cover];

  @override
  Stream<SseEvent> streamSse(
    String path, {
    String method = 'GET',
    Map<String, dynamic>? queryParameters,
    Object? data,
    CancelToken? cancelToken,
  }) => Stream.value(
    SseEvent({
      'type': 'result',
      'data': [
        for (var i = 0; i < covers.length; i++)
          {'number': 'TEST-$i', 'title': 'Example $i', 'cover': covers[i]},
      ],
    }),
  );
}

class _Files extends Fake implements BaseCacheManager {
  final requests = <({String url, String? key, Map<String, String> headers})>[];
  final failures = <String>{};
  Iterable<String> get urls => requests.map((r) => r.url);
  Iterable<String> get remote =>
      urls.map((url) => Uri.parse(url).queryParameters['url']!);
  Iterable<String> get prefetched => requests
      .where((request) => request.headers['x-oa-preload'] == '1')
      .map((request) => request.url);

  @override
  Stream<FileResponse> getFileStream(
    String url, {
    String? key,
    Map<String, String>? headers,
    bool withProgress = false,
  }) {
    requests.add((url: url, key: key, headers: headers ?? const {}));
    if (failures.contains(url)) return Stream.error(StateError('unavailable'));
    return const Stream.empty();
  }
}

class _Jobs extends Downloads {
  _Jobs(this.busy);
  final bool busy;
  @override
  List<Download> build() => [
    if (busy)
      Download({
        'id': 'd',
        'name': 'Example',
        'root': '/demo',
        'state': 'running',
        'received': 2,
        'total': 80,
        'speed': 1,
        'error': '',
        'cipher': '',
        'ext': 'mp4',
      }),
  ];
}

String _local(int i) => '/api/gallery/image?path=poster-$i.jpg';
String _thumb(int i) => '/api/gallery/thumb?path=test-$i.mp4';

Future<PageController> _library(
  WidgetTester tester,
  _Api api, {
  ThumbnailWarmup? warmup,
  bool downloading = false,
  int initialIndex = 1,
  String? next,
}) async {
  tester.view.physicalSize = const Size(430, 960);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
  await tester.pumpWidget(
    ProviderScope(
      overrides: [
        apiClientProvider.overrideWithValue(api),
        downloadsProvider.overrideWith(() => _Jobs(downloading)),
        if (warmup != null) thumbnailWarmupProvider.overrideWithValue(warmup),
      ],
      child: MaterialApp(
        home: VideoDetailPage(
          initialIndex: initialIndex,
          videos: [
            for (var i = 0; i < 5; i++)
              VideoItem.fromJson({
                'path': 'test-$i.mp4',
                'number': 'TEST-$i',
                'cover_url': _thumb(i),
                'cover_full_url': i == 2 && next != null ? next : _local(i),
              }),
          ],
          onVideoUpdated: (_) {},
          onVideoDeleted: (_) {},
          onSelectActress: (_) {},
        ),
      ),
    ),
  );
  await tester.pump();
  return tester.widget<PageView>(find.byType(PageView)).controller!;
}

String _proxy(String url) =>
    '/api/proxy-image?url=${Uri.encodeQueryComponent(url)}';

Future<void> _search(WidgetTester tester, _Api api) async {
  await tester.pumpWidget(
    ProviderScope(
      overrides: [apiClientProvider.overrideWithValue(api)],
      child: const MaterialApp(home: SearchPage()),
    ),
  );
  await tester.pumpAndSettle();
  await tester.enterText(find.byType(TextField), 'TEST');
  await tester.testTextInput.receiveAction(TextInputAction.search);
  await tester.pumpAndSettle();
}

Future<void> _cachedFrame(
  String url,
  int width,
  Future<ImageInfo> frame,
) async {
  final provider = ResizeImage(CachedNetworkImageProvider(url), width: width);
  final key = await provider.obtainKey(ImageConfiguration.empty);
  imageCache.putIfAbsent(key, () => OneFrameImageStreamCompleter(frame));
}

void main() {
  late _Files files;
  late _Api api;
  setUp(() {
    files = _Files();
    api = _Api();
    // Install the fake before the default manager starts platform I/O.
    CachedNetworkImageProvider.defaultCacheManager = files;
    addTearDown(() {
      api.dio.close();
      imageCache.clear();
      imageCache.clearLiveImages();
    });
  });

  test(
    'retired bookmark cache migration only targets local wishlist requests',
    () {
      const url = 'http://127.0.0.1:9044/api/wishlist/cover?number=QA-3';
      bool targeted(String path, {String? key, String file = 'thumb.webp'}) =>
          isWishlistCacheEntry(
            CacheObject(
              path,
              key: key,
              relativePath: file,
              validTill: DateTime(2026),
            ),
          );
      expect(targeted(url), isTrue);
      expect(
        targeted('http://127.0.0.1:8899/api/wishlist/cover?number=QA-4'),
        isTrue,
      );
      expect(
        targeted('http://127.0.0.1:8899/api/gallery/thumb?number=QA-4'),
        isFalse,
      );
      expect(
        targeted(
          'http://127.0.0.1:8899/api/proxy-image?url=${Uri.encodeComponent(url)}',
        ),
        isFalse,
      );
      expect(
        targeted('https://example.test/api/wishlist/cover?number=QA-3'),
        isFalse,
      );
      expect(targeted(url, key: 'library'), isFalse);
      expect(targeted(url, file: '../poster.webp'), isFalse);
    },
  );

  testWidgets('wishlist skips old covers and leaves no icon or empty column', (
    tester,
  ) async {
    api.wishlist.addAll([
      {
        'number': 'LOCAL-900',
        'title': 'Plain title',
        'cover_path': '/cache/file.webp',
      },
      {'number': 'LOCAL-901', 'title': 'Long title ' * 16, 'cover': _cover},
    ]);
    await tester.pumpWidget(
      ProviderScope(
        overrides: [apiClientProvider.overrideWithValue(api)],
        child: const MaterialApp(home: SearchPage()),
      ),
    );
    await tester.pumpAndSettle();
    await tester.tap(find.byIcon(Icons.bookmark_border_rounded));
    await tester.pumpAndSettle();
    for (final number in ['LOCAL-900', 'LOCAL-901']) {
      final row = tester.widget<ListTile>(
        find.ancestor(of: find.text(number), matching: find.byType(ListTile)),
      );
      expect(row.leading, isNull);
      expect(row.onTap, isNotNull);
    }
    expect(find.byIcon(Icons.delete_outline_rounded), findsNWidgets(2));
    expect(files.requests, isEmpty);
    expect(tester.takeException(), isNull);
  });

  testWidgets('only a plain DMM pics_dig URL may be resized', (tester) async {
    tester.view.physicalSize = const Size(850, 2000);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.reset);
    api.covers = [
      _cover,
      '$_cover?size=original&signature=test',
      '$_cover#source',
      'http://awsimgsrc.dmm.co.jp/pics_dig/demo.jpg',
      'https://awsimgsrc.dmm.co.jp.invalid/pics_dig/demo.jpg',
      'https://awsimgsrc.dmm.co.jp/pics/demo.jpg',
      'https://pics.dmm.co.jp/demo/demo.jpg',
      '/api/wishlist/cover?number=TEST-7',
    ];
    await _search(tester, api);
    expect(files.urls, [
      api.resolveUrl(_proxy(_small)),
      for (final url in api.covers.skip(1).take(6)) api.resolveUrl(_proxy(url)),
      api.resolveUrl('/api/wishlist/cover?number=TEST-7'),
    ]);
  });

  testWidgets(
    'results use resized covers, the gallery keeps the original and bookmarks skip images',
    (tester) async {
      tester.view.physicalSize = const Size(430, 960);
      tester.view.devicePixelRatio = 1;
      addTearDown(tester.view.reset);
      await _search(tester, api);
      expect(files.remote, [_small]);
      expect(files.urls.single, api.resolveUrl(_proxy(_small)));
      expect(
        files.requests.single.headers['Authorization'],
        'Bearer local-token',
      );
      await tester.tap(find.text('Example 0'));
      await tester.pumpAndSettle();
      expect(files.remote, [_small, _cover]);
      expect(
        files.requests.last.headers['Authorization'],
        'Bearer local-token',
      );
      await tester.tap(find.byIcon(Icons.bookmark_add_outlined));
      await tester.pumpAndSettle();
      expect(api.savedBookmark?['number'], 'TEST-0');
      expect(api.savedBookmark, isNot(contains('cover')));
      expect(api.savedBookmark, isNot(contains('preview_cover_url')));
      final detail = tester.widget<SearchResultDetailPage>(
        find.byType(SearchResultDetailPage),
      );
      expect(detail.results.single.raw['cover'], _cover);
      await tester.tap(find.byType(AspectRatio).first);
      await tester.pumpAndSettle();
      final viewer = tester.widget<SampleGalleryViewer>(
        find.byType(SampleGalleryViewer),
      );
      expect(viewer.imageUrls, [_proxy(_cover)]);
    },
  );

  testWidgets(
    'a failed resized cover falls back exactly once to the original',
    (tester) async {
      files.failures.add(api.resolveUrl(_proxy(_small)));
      await _search(tester, api);
      expect(files.remote, [_small, _cover]);
      expect(find.byIcon(Icons.broken_image_outlined), findsNothing);
      await tester.tap(find.text('Example 0'));
      await tester.pumpAndSettle();
      expect(files.remote.where((url) => url == _small), hasLength(1));
    },
  );

  testWidgets(
    'if both DMM sizes fail the row shows the existing broken image once',
    (tester) async {
      files.failures.addAll([
        api.resolveUrl(_proxy(_small)),
        api.resolveUrl(_proxy(_cover)),
      ]);
      await _search(tester, api);
      expect(files.remote, [_small, _cover]);
      expect(find.byIcon(Icons.broken_image_outlined), findsOneWidget);
    },
  );

  testWidgets(
    'detail paints the cached list bitmap only until the original is ready',
    (tester) async {
      tester.view.physicalSize = const Size(430, 960);
      tester.view.devicePixelRatio = 1;
      addTearDown(tester.view.reset);
      final bitmap = (await tester.runAsync(
        () => createTestImage(width: 280, height: 160),
      ))!;
      final original = (await tester.runAsync(
        () => createTestImage(width: 398, height: 240),
      ))!;
      final full = Completer<ImageInfo>();
      await _cachedFrame(
        api.resolveUrl(_proxy(_small)),
        280,
        Future.value(ImageInfo(image: bitmap)),
      );
      await _cachedFrame(api.resolveUrl(_proxy(_cover)), 398, full.future);
      await tester.pump();
      await _search(tester, api);
      await tester.tap(find.text('Example 0'));
      await tester.pumpAndSettle();
      Iterable<int?> widths() => tester
          .widgetList<RawImage>(
            find.descendant(
              of: find.byType(SearchResultDetailPage),
              matching: find.byType(RawImage),
            ),
          )
          .map((item) => item.image?.width);
      expect(widths(), contains(280));
      full.complete(ImageInfo(image: original));
      // Deliver the asynchronous image, then render its first frame.
      await tester.pump();
      await tester.pump();
      expect(widths(), contains(398));
      await tester.pump(const Duration(milliseconds: 250));
      expect(widths(), contains(398));
      expect(widths(), isNot(contains(280)));
      expect(files.urls, isEmpty);
    },
  );

  testWidgets(
    'a cached local list cover is reused without opening another thumbnail',
    (tester) async {
      final bitmap = (await tester.runAsync(
        () => createTestImage(width: 260, height: 156),
      ))!;
      await _cachedFrame(
        api.resolveUrl(_thumb(1)),
        260,
        Future.value(ImageInfo(image: bitmap)),
      );
      await tester.pump();
      await _library(tester, api);
      expect(
        tester
            .widgetList<RawImage>(find.byType(RawImage))
            .any((image) => image.image?.width == 260),
        isTrue,
      );
      expect(files.urls, [api.resolveUrl(_local(1))]);
      await tester.pumpWidget(const SizedBox.shrink());
    },
  );

  testWidgets(
    'library cover gets one delayed local neighbour and reuses its pending decode when shown',
    (tester) async {
      OpenAverNetworkImage.restoreGalleryRevision(api, 42);
      final controller = await _library(tester, api);
      expect(files.urls, [api.resolveUrl(_local(1))]);
      await tester.pump(const Duration(milliseconds: 700));
      final next = api.resolveUrl(_local(2));
      expect(files.prefetched, [next]);
      expect(files.requests.last.key, '$next#scan-42');
      expect(
        files.requests.last.headers['Authorization'],
        'Bearer local-token',
      );
      controller.jumpToPage(2);
      await tester.pumpAndSettle();
      expect(files.urls.where((url) => url == next), hasLength(1));
      await tester.pumpWidget(const SizedBox.shrink());
    },
  );

  testWidgets('a long drag waits for page settlement before prefetching', (
    tester,
  ) async {
    await _library(tester, api);
    final gesture = await tester.startGesture(const Offset(390, 175));
    await gesture.moveBy(const Offset(-50, 0));
    await tester.pump();
    await gesture.moveBy(const Offset(-290, 0));
    await tester.pump(const Duration(seconds: 1));
    expect(files.prefetched, isEmpty);
    await gesture.up();
    await tester.pumpAndSettle();
    await tester.pump(const Duration(seconds: 1));
    expect(files.prefetched, [api.resolveUrl(_local(3))]);
    await tester.pumpWidget(const SizedBox.shrink());
  });

  testWidgets('reversing before the page settles cancels the old direction', (
    tester,
  ) async {
    final controller = await _library(tester, api);
    controller.jumpToPage(2);
    await tester.pump();
    controller.jumpToPage(1);
    await tester.pump();
    await tester.pump(const Duration(seconds: 1));
    expect(files.prefetched, [api.resolveUrl(_local(0))]);
    await tester.pumpWidget(const SizedBox.shrink());
  });

  testWidgets(
    'an obsolete in-flight cover does not block the reversed direction',
    (tester) async {
      final controller = await _library(tester, api, initialIndex: 2);
      await tester.pump(const Duration(seconds: 1));
      expect(files.prefetched, [api.resolveUrl(_local(3))]);
      controller.jumpToPage(1);
      await tester.pump();
      await tester.pump(const Duration(seconds: 1));
      expect(files.prefetched, [
        api.resolveUrl(_local(3)),
        api.resolveUrl(_local(0)),
      ]);
      await tester.pumpWidget(const SizedBox.shrink());
    },
  );

  testWidgets(
    'a player or scanner hold prevents the next preload until another swipe',
    (tester) async {
      final warmup = ThumbnailWarmup(api);
      addTearDown(warmup.dispose);
      final release = warmup.pause();
      final controller = await _library(tester, api, warmup: warmup);
      await tester.pump(const Duration(seconds: 1));
      expect(files.prefetched, isEmpty);
      release();
      controller.jumpToPage(2);
      await tester.pump();
      await tester.pump(const Duration(seconds: 1));
      expect(files.prefetched, [api.resolveUrl(_local(3))]);
      await tester.pumpWidget(const SizedBox.shrink());
    },
  );

  testWidgets(
    'leaving detail releases its pending work without clearing another hold',
    (tester) async {
      final warmup = ThumbnailWarmup(api);
      addTearDown(warmup.dispose);
      await _library(tester, api, warmup: warmup);
      await tester.pump(const Duration(seconds: 1));
      expect(files.prefetched, [api.resolveUrl(_local(2))]);
      expect(warmup.held, isTrue);
      final release = warmup.pause();
      await tester.pumpWidget(const SizedBox.shrink());
      expect(warmup.held, isTrue);
      release();
      expect(warmup.held, isFalse);
    },
  );

  testWidgets(
    'the Android memory pressure signal stops scheduled work despite an empty cache',
    (tester) async {
      await _library(tester, api);
      tester.binding.handleMemoryPressure();
      await tester.pump(const Duration(seconds: 1));
      expect(files.prefetched, isEmpty);
      await tester.pumpWidget(const SizedBox.shrink());
    },
  );

  testWidgets(
    'a failed local preload releases the slot and can be retried by the visible page',
    (tester) async {
      final warmup = ThumbnailWarmup(api);
      addTearDown(warmup.dispose);
      final next = api.resolveUrl(_local(2));
      files.failures.add(next);
      final controller = await _library(tester, api, warmup: warmup);
      await tester.pump(const Duration(milliseconds: 700));
      await tester.pump();
      expect(warmup.held, isFalse);
      files.failures.clear();
      controller.jumpToPage(2);
      await tester.pump();
      expect(files.urls.where((url) => url == next), hasLength(2));
      expect(files.prefetched, [next]);
      await tester.pumpWidget(const SizedBox.shrink());
    },
  );

  for (final scenario in [
    'download',
    'memory',
    'background',
    'external',
    'closed',
  ]) {
    testWidgets('no speculative cover load during $scenario', (tester) async {
      final warmup = ThumbnailWarmup(api);
      addTearDown(warmup.dispose);
      if (scenario == 'background') warmup.foreground = false;
      if (scenario == 'memory') {
        final previous = imageCache.maximumSizeBytes;
        addTearDown(() => imageCache.maximumSizeBytes = previous);
        imageCache.maximumSizeBytes = 1 << 20;
      }
      await _library(
        tester,
        api,
        warmup: warmup,
        downloading: scenario == 'download',
        next: scenario == 'external' ? 'https://example.invalid/image' : null,
      );
      if (scenario == 'closed') {
        await tester.pumpWidget(const SizedBox.shrink());
      }
      await tester.pump(const Duration(seconds: 1));
      expect(files.urls, [api.resolveUrl(_local(1))]);
      await tester.pumpWidget(const SizedBox.shrink());
    });
  }
}
