import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:cached_network_image/cached_network_image.dart';
import 'package:dio/dio.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_cache_manager/flutter_cache_manager.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:flutter_ui/core/api_client.dart';
import 'package:flutter_ui/core/app_providers.dart';
import 'package:flutter_ui/core/l10n.dart';
import 'package:flutter_ui/core/models/actress_models.dart';
import 'package:flutter_ui/core/models/search_models.dart';
import 'package:flutter_ui/features/scanner/scanner_page.dart';
import 'package:flutter_ui/features/search/search_page.dart';
import 'package:flutter_ui/features/search/search_result_detail_page.dart';
import 'package:flutter_ui/features/settings/ai_backfill_bar.dart';
import 'package:flutter_ui/features/settings/settings_page.dart';
import 'package:flutter_ui/features/shared/openaver_image.dart';
import 'package:flutter_ui/features/showcase/actress_detail_page.dart';
import 'package:flutter_ui/features/showcase/video_detail_sheet.dart';
import 'package:flutter_ui/main.dart';

final _strings = AppStrings('en');
const _bridgeChannel = MethodChannel('dev.openaver.mobile/bridge');

class _MockAdapter implements HttpClientAdapter {
  _MockAdapter(this.handler);

  final FutureOr<({int status, String contentType, String body})> Function(
    RequestOptions options,
  ) handler;

  @override
  Future<ResponseBody> fetch(
    RequestOptions options,
    Stream<Uint8List>? requestStream,
    Future<void>? cancelFuture,
  ) async {
    final res = await handler(options);
    return ResponseBody.fromString(
      res.body,
      res.status,
      headers: {
        Headers.contentTypeHeader: [res.contentType],
      },
    );
  }

  @override
  void close({bool force = false}) {}
}

class _FakeImageCache extends Fake implements BaseCacheManager {
  final removed = <String>[];

  @override
  Future<void> removeFile(String key) async => removed.add(key);

  @override
  Stream<FileResponse> getFileStream(
    String url, {
    String? key,
    Map<String, String>? headers,
    bool withProgress = false,
  }) =>
      const Stream.empty();
}

({int status, String contentType, String body}) _jsonRes(
  Object body, {
  int status = 200,
}) => (
  status: status,
  contentType: 'application/json',
  body: jsonEncode(body),
);

({int status, String contentType, String body}) _sseRes(
  List<Map<String, dynamic>> events,
) => (
  status: 200,
  contentType: 'text/event-stream',
  body: events.map((e) => 'data: ${jsonEncode(e)}\n\n').join(),
);

class _FailingBackfillApi extends ApiClient {
  _FailingBackfillApi({required this.postHandler, required this.statusHandler})
      : super(port: 8765, token: 't');

  final Future<Map<String, dynamic>> Function(String path) postHandler;
  final Future<Map<String, dynamic>> Function(String path) statusHandler;

  @override
  Future<Map<String, dynamic>> postJson(
    String path, {
    Object? data,
    Map<String, dynamic>? queryParameters,
    CancelToken? cancelToken,
  }) =>
      postHandler(path);

  @override
  Future<Map<String, dynamic>> getJson(
    String path, {
    Map<String, dynamic>? queryParameters,
    CancelToken? cancelToken,
  }) =>
      statusHandler(path);
}

void main() {
  final messenger =
      TestWidgetsFlutterBinding.ensureInitialized().defaultBinaryMessenger;

  tearDown(() => messenger.setMockMethodCallHandler(_bridgeChannel, null));

  testWidgets('M1: default_page="scanner" opens ScannerPage at launch and renders in SettingsPage', (
    tester,
  ) async {
    messenger.setMockMethodCallHandler(_bridgeChannel, (call) async {
      if (call.method == 'getBootstrapInfo') {
        return {'ready': true, 'uiLocale': 'en', 'theme': 'dim'};
      }
      if (call.method == 'consumeTaskCenterRequest') return false;
      return null;
    });

    final api = ApiClient(
      port: 8765,
      token: 't',
      httpClientAdapter: _MockAdapter((opts) {
        return switch (opts.path) {
          '/api/config' => _jsonRes({
            'data': {
              'general': {'default_page': 'scanner', 'locale': 'en', 'theme': 'dim'},
            },
          }),
          '/api/gallery/stats' => _jsonRes({'total': 0}),
          '/api/gallery/missing-check' => _jsonRes({'success': true, 'data': {}}),
          _ => _jsonRes({'success': true, 'running': false, 'videos': [], 'files': []}),
        };
      }),
    );
    addTearDown(api.dio.close);

    await tester.pumpWidget(
      ProviderScope(
        key: const ValueKey('m1-launch'),
        overrides: [apiClientProvider.overrideWithValue(api)],
        child: const OpenAverApp(),
      ),
    );
    await tester.pump();
    await tester.pumpAndSettle();
    expect(find.byType(ScannerPage), findsOneWidget);

    await tester.pumpWidget(
      ProviderScope(
        key: const ValueKey('m1-settings'),
        overrides: [
          apiClientProvider.overrideWithValue(api),
          stringsProvider.overrideWithValue(_strings),
        ],
        child: const MaterialApp(home: Scaffold(body: SettingsPage())),
      ),
    );
    await tester.pumpAndSettle();

    final dropdownFinder = find.byType(DropdownButtonFormField<String>).first;
    await tester.ensureVisible(dropdownFinder);
    await tester.pumpAndSettle();
    final dropdown = tester.widget<DropdownButtonFormField<String>>(dropdownFinder);
    expect(dropdown.initialValue, 'scanner');
  });

  testWidgets('M2 & L1: image search shows unmultiplied similarity and error does not double-pop SearchPage', (
    tester,
  ) async {
    final tempDir = Directory.systemTemp.createTempSync('oav_img_');
    final tempFile = File('${tempDir.path}/probe.jpg')..writeAsBytesSync([0xff, 0xd8, 0xff, 0xd9]);
    addTearDown(() {
      try {
        if (tempDir.existsSync()) tempDir.deleteSync(recursive: true);
      } catch (_) {}
    });

    messenger.setMockMethodCallHandler(_bridgeChannel, (call) async {
      if (call.method == 'pickFile') {
        return {'path': tempFile.path, 'name': 'probe.jpg', 'size': 4, 'mimeType': 'image/jpeg'};
      }
      return null;
    });

    var returnBadShape = false;
    var imageSearchCalls = 0;
    final api = ApiClient(
      port: 8765,
      token: 't',
      httpClientAdapter: _MockAdapter((opts) {
        if (opts.path == '/api/image-search') imageSearchCalls += 1;
        return switch (opts.path) {
          '/api/search/maker-capsules' => _jsonRes({'makers': []}),
          '/api/search/recent-actresses' => _jsonRes({'available': false}),
          '/api/search/favorite-files' => _jsonRes({'files': []}),
          '/api/wishlist' => _jsonRes([]),
          '/api/image-search' => _jsonRes(
            returnBadShape
                ? {'success': true, 'candidates': 'not-a-list'}
                : {
                    'success': true,
                    'candidates': [
                      {
                        'number': 'ABC-123',
                        'similarity': 92.5,
                        'in_library': true,
                      },
                    ],
                  },
          ),
          _ => _jsonRes({}),
        };
      }),
    );
    addTearDown(api.dio.close);

    Future<void> waitForImageSearch(int expectedCalls) async {
      await tester.pump();
      await tester.runAsync(() async {
        for (var i = 0; i < 40 && imageSearchCalls < expectedCalls; i++) {
          await Future<void>.delayed(const Duration(milliseconds: 25));
        }
        await Future<void>.delayed(const Duration(milliseconds: 20));
      });
      await tester.pumpAndSettle();
    }

    // M2: renders 92.5%, not 9250.0%
    await tester.pumpWidget(
      ProviderScope(
        key: const ValueKey('m2-search'),
        overrides: [
          apiClientProvider.overrideWithValue(api),
          stringsProvider.overrideWithValue(_strings),
        ],
        child: const MaterialApp(home: Scaffold(body: SearchPage())),
      ),
    );
    await tester.pumpAndSettle();
    await tester.tap(find.byIcon(Icons.image_search_rounded));
    await waitForImageSearch(1);
    expect(find.text(_strings.matchConfidence('92.5', true)), findsOneWidget);
    expect(find.textContaining('9250'), findsNothing);
    Navigator.of(tester.element(find.text('ABC-123'))).pop();
    await tester.pumpAndSettle();

    // L1: exception caught after loading dialog closed must not pop underlying SearchPage
    returnBadShape = true;
    await tester.pumpWidget(
      ProviderScope(
        key: const ValueKey('l1-search'),
        overrides: [
          apiClientProvider.overrideWithValue(api),
          stringsProvider.overrideWithValue(_strings),
        ],
        child: MaterialApp(
          home: Builder(
            builder: (ctx) => TextButton(
              onPressed: () => Navigator.of(ctx).push(
                MaterialPageRoute<void>(builder: (_) => const SearchPage()),
              ),
              child: const Text('OpenSearch'),
            ),
          ),
        ),
      ),
    );
    await tester.tap(find.text('OpenSearch'));
    await tester.pumpAndSettle();
    expect(find.byType(SearchPage), findsOneWidget);

    await tester.tap(find.byIcon(Icons.image_search_rounded));
    await waitForImageSearch(2);
    expect(find.byType(SearchPage), findsOneWidget);
  });

  testWidgets('M4: failed backfill start + failed status read never leaks keepalive or poll timer', (
    tester,
  ) async {
    final bridgeCalls = <MethodCall>[];
    messenger.setMockMethodCallHandler(_bridgeChannel, (call) async {
      bridgeCalls.add(call);
      if (call.method == 'getBootstrapInfo') {
        return {'ready': true, 'uiLocale': 'en', 'theme': 'dim'};
      }
      return null;
    });

    var statusReads = 0;
    var rejectWithErrorPayload = false;
    final api = _FailingBackfillApi(
      postHandler: (path) async {
        if (rejectWithErrorPayload) {
          return {'ok': false, 'error': 'busy'};
        }
        throw DioException(
          requestOptions: RequestOptions(path: path),
          response: Response(
            requestOptions: RequestOptions(path: path),
            statusCode: 500,
          ),
        );
      },
      statusHandler: (path) async {
        if (path == '/api/ai/similar/status') statusReads += 1;
        throw DioException(
          requestOptions: RequestOptions(path: path),
          response: Response(
            requestOptions: RequestOptions(path: path),
            statusCode: 500,
          ),
        );
      },
    );
    addTearDown(api.dio.close);

    final task = AiBackfillTask.forEndpoint(api, '/api/ai/similar/status');
    await expectLater(
      task.runAction('/api/ai/similar/index', mayStart: true),
      throwsA(isA<DioException>()),
    );
    await tester.pump(const Duration(seconds: 6));

    expect(statusReads, 1);
    expect(
      bridgeCalls.where((c) => c.method == 'setTaskKeepAlive'),
      isEmpty,
    );

    rejectWithErrorPayload = true;
    final rejectedResp = await task.runAction('/api/ai/similar/index', mayStart: true);
    expect(rejectedResp['ok'], isFalse);
    await tester.pump(const Duration(seconds: 6));

    expect(statusReads, 2);
    expect(
      bridgeCalls.where((c) => c.method == 'setTaskKeepAlive'),
      isEmpty,
    );
  });

  testWidgets('M5: SearchResultDetailPage propagates VideoDetailPage deletion and tag/text filters', (
    tester,
  ) async {
    tester.view.physicalSize = const Size(800, 1400);
    tester.view.devicePixelRatio = 1.0;
    addTearDown(tester.view.reset);

    final deleted = <String>[];
    final api = ApiClient(
      port: 8765,
      token: 't',
      httpClientAdapter: _MockAdapter((opts) {
        return switch (opts.path) {
          '/api/showcase/video' => opts.method == 'DELETE'
              ? _jsonRes({'success': true, 'deleted': 1})
              : _jsonRes({
                  'success': true,
                  'video': {
                    'path': 'file:///lib/ABC-123.mp4',
                    'number': 'ABC-123',
                    'title': 'Movie A',
                    'maker': 'StudioZ',
                    'tags': ['Drama'],
                  },
                }),
          '/api/showcase/video/plot' => _jsonRes({'success': true, 'plot': ''}),
          _ => _jsonRes({'success': true}),
        };
      }),
    );
    addTearDown(api.dio.close);

    late ProviderContainer container;
    final detail = SearchResultDetailPage(
      results: [
        SearchResultItem.fromJson(const {
          'number': 'ABC-123',
          'title': 'Movie A',
          'source': 'dmm',
        }),
      ],
      initialIndex: 0,
      localStatus: {
        'ABC-123': LocalStatusInfo.fromJson(const {
          'exists': true,
          'count': 1,
          'paths': ['file:///lib/ABC-123.mp4'],
        }),
      },
      wishlistedNumbers: const {},
      onToggleWishlist: (_) async => false,
      onSearchActor: (_) {},
      onLocalVideoDeleted: deleted.add,
    );

    await tester.pumpWidget(
      ProviderScope(
        overrides: [
          apiClientProvider.overrideWithValue(api),
          stringsProvider.overrideWithValue(_strings),
        ],
        child: Consumer(
          builder: (ctx, ref, _) {
            container = ProviderScope.containerOf(ctx);
            return MaterialApp(
              home: Builder(
                builder: (navCtx) => TextButton(
                  onPressed: () => Navigator.of(navCtx).push(
                    MaterialPageRoute<void>(builder: (_) => detail),
                  ),
                  child: const Text('PushDetail'),
                ),
              ),
            );
          },
        ),
      ),
    );

    // 1) Tag selection pops back and activates Showcase tag filter
    await tester.tap(find.text('PushDetail'));
    await tester.pumpAndSettle();
    final viewInLib1 = find.text(_strings.viewInLibrary);
    await tester.ensureVisible(viewInLib1);
    await tester.pumpAndSettle();
    await tester.tap(viewInLib1);
    await tester.pumpAndSettle();
    expect(find.byType(VideoDetailPage), findsOneWidget);

    final tagChip = find.widgetWithText(ActionChip, 'Drama');
    await tester.ensureVisible(tagChip);
    await tester.pumpAndSettle();
    await tester.tap(tagChip);
    await tester.pumpAndSettle();
    expect(container.read(showcaseTagFilterProvider), 'Drama');
    expect(container.read(activeTabProvider), 0);

    // 2) Filter text pill (maker StudioZ) sets showcaseSearchTextFilterProvider & tab 0
    container.read(activeTabProvider.notifier).setTab(1);
    await tester.tap(find.text('PushDetail'));
    await tester.pumpAndSettle();
    final viewInLib2 = find.text(_strings.viewInLibrary);
    await tester.ensureVisible(viewInLib2);
    await tester.pumpAndSettle();
    await tester.tap(viewInLib2);
    await tester.pumpAndSettle();
    final studioPill = find.textContaining('StudioZ', findRichText: true);
    await tester.ensureVisible(studioPill);
    await tester.pumpAndSettle();
    await tester.tap(studioPill);
    await tester.pumpAndSettle();
    expect(container.read(showcaseSearchTextFilterProvider), 'StudioZ');
    expect(container.read(activeTabProvider), 0);

    // 3) Deleting video updates local status and triggers onLocalVideoDeleted
    await tester.tap(find.text('PushDetail'));
    await tester.pumpAndSettle();
    final viewInLib3 = find.text(_strings.viewInLibrary);
    await tester.ensureVisible(viewInLib3);
    await tester.pumpAndSettle();
    await tester.tap(viewInLib3);
    await tester.pumpAndSettle();
    final removeBtn = find.text(_strings.removeFromDb);
    await tester.ensureVisible(removeBtn);
    await tester.pumpAndSettle();
    await tester.tap(removeBtn);
    await tester.pumpAndSettle();
    await tester.tap(find.widgetWithText(FilledButton, _strings.confirmRemove));
    await tester.pumpAndSettle();
    expect(deleted, ['file:///lib/ABC-123.mp4']);
    expect(find.text(_strings.viewInLibrary), findsNothing);
  });

  testWidgets('L2: ActressDetailPage evicts unversioned canonical /api/actresses/photo/<name>', (
    tester,
  ) async {
    final cache = _FakeImageCache();
    final previousCache = CachedNetworkImageProvider.defaultCacheManager;
    CachedNetworkImageProvider.defaultCacheManager = cache;
    addTearDown(() => CachedNetworkImageProvider.defaultCacheManager = previousCache);

    final api = ApiClient(
      port: 8765,
      token: 't',
      httpClientAdapter: _MockAdapter((opts) {
        if (opts.path == '/api/actresses/Yua/photo-candidates') {
          return _sseRes([
            {
              'id': 'cand-1',
              'source': 'local_crop',
              'thumb_url': '/api/gallery/image?path=t.jpg',
              'full_url': '/api/gallery/image?path=f.jpg',
            },
          ]);
        }
        if (opts.path == '/api/actresses/Yua/photo') {
          return _jsonRes({
            'photo_url': '/api/actresses/photo/Yua?v=2',
            'photo_source': 'local_crop',
          });
        }
        return _jsonRes({'success': true});
      }),
    );
    addTearDown(api.dio.close);

    final profile = ActressProfile.fromJson(const {
      'name': 'Yua',
      'is_favorite': true,
      'photo_url': '/api/actresses/photo/Yua?v=1',
      'video_count': 3,
    });

    await tester.pumpWidget(
      ProviderScope(
        overrides: [
          apiClientProvider.overrideWithValue(api),
          stringsProvider.overrideWithValue(_strings),
        ],
        child: MaterialApp(
          home: Scaffold(
            body: StatefulBuilder(
              builder: (context, setHostState) => Column(
                children: [
                  OpenAverNetworkImage(
                    api: api,
                    url: '/api/actresses/photo/Yua',
                    width: 36,
                    height: 36,
                  ),
                  Expanded(
                    child: ActressDetailPage(
                      actresses: [profile],
                      initialIndex: 0,
                      onActressUpdated: (_) => setHostState(() {}),
                      onViewVideos: (_) {},
                    ),
                  ),
                ],
              ),
            ),
          ),
        ),
      ),
    );
    await tester.pumpAndSettle();

    final beforeImg = tester.widget<CachedNetworkImage>(find.byType(CachedNetworkImage).first);
    expect(beforeImg.cacheKey, isNull);

    await tester.tap(find.text(_strings.changeCoverPhoto));
    await tester.pumpAndSettle();
    await tester.tap(find.text('local_crop'));
    await tester.pumpAndSettle();

    final afterImg = tester.widget<CachedNetworkImage>(find.byType(CachedNetworkImage).first);
    expect(cache.removed, contains('http://127.0.0.1:8765/api/actresses/photo/Yua'));
    expect(afterImg.cacheKey, startsWith('http://127.0.0.1:8765/api/actresses/photo/Yua#'));
  });
}
