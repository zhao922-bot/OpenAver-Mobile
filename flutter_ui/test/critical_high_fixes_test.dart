import 'dart:async';
import 'dart:convert';

import 'package:dio/dio.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:flutter_ui/core/api_client.dart';
import 'package:flutter_ui/core/app_providers.dart';
import 'package:flutter_ui/core/l10n.dart';
import 'package:flutter_ui/core/models/search_models.dart';
import 'package:flutter_ui/core/models/video_item.dart';
import 'package:flutter_ui/core/native_bridge.dart';
import 'package:flutter_ui/features/scanner/scanner_page.dart';
import 'package:flutter_ui/features/search/search_page.dart';
import 'package:flutter_ui/features/settings/settings_page.dart';
import 'package:flutter_ui/features/showcase/video_detail_sheet.dart';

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

void main() {
  testWidgets('H1: SearchPage parses String favorite-files list via FavoriteFileItem.fromPath', (
    tester,
  ) async {
    final fromPath = FavoriteFileItem.fromPath('/sdcard/Inbox/ABC-123.mp4');
    expect(fromPath.path, '/sdcard/Inbox/ABC-123.mp4');
    expect(fromPath.name, 'ABC-123.mp4');

    final api = ApiClient(
      port: 8765,
      token: 't',
      httpClientAdapter: _MockAdapter((opts) {
        return switch (opts.path) {
          '/api/search/maker-capsules' => _jsonRes({'makers': []}),
          '/api/search/recent-actresses' => _jsonRes({'available': false}),
          '/api/search/favorite-files' => _jsonRes({
            'files': ['/storage/emulated/0/Inbox/SONE-456.mp4'],
          }),
          '/api/wishlist' => _jsonRes([]),
          _ => _jsonRes({}),
        };
      }),
    );
    addTearDown(api.dio.close);

    await tester.pumpWidget(
      ProviderScope(
        overrides: [
          apiClientProvider.overrideWithValue(api),
          stringsProvider.overrideWithValue(_strings),
        ],
        child: const MaterialApp(home: Scaffold(body: SearchPage())),
      ),
    );
    await tester.pumpAndSettle();
    expect(find.text('SONE-456.mp4'), findsOneWidget);
  });

  testWidgets('H2: SettingsPage reads folder_layers and persists both folder_format and folder_layers', (
    tester,
  ) async {
    final capturedPuts = <Map<String, dynamic>>[];
    final api = ApiClient(
      port: 8765,
      token: 't',
      httpClientAdapter: _MockAdapter((opts) {
        if (opts.path == '/api/config' && opts.method == 'PUT') {
          capturedPuts.add(Map<String, dynamic>.from(opts.data as Map));
          return _jsonRes({'success': true});
        }
        if (opts.path == '/api/config') {
          return _jsonRes({
            'data': {
              'scraper': {
                'folder_format': '{actor}',
                'folder_layers': ['{maker}', '{actor}'],
              },
            },
          });
        }
        return _jsonRes({});
      }),
    );
    addTearDown(api.dio.close);
    final messenger = TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
    messenger.setMockMethodCallHandler(_bridgeChannel, (_) async => null);
    addTearDown(() => messenger.setMockMethodCallHandler(_bridgeChannel, null));

    await tester.pumpWidget(
      ProviderScope(
        overrides: [
          apiClientProvider.overrideWithValue(api),
          stringsProvider.overrideWithValue(_strings),
        ],
        child: const MaterialApp(home: SettingsPage()),
      ),
    );
    await tester.pumpAndSettle();

    final scraperTab = find.widgetWithText(ChoiceChip, _strings.secScraper);
    await tester.ensureVisible(scraperTab);
    await tester.tap(scraperTab);
    await tester.pumpAndSettle();

    final field = find.widgetWithText(TextFormField, '{maker}/{actor}');
    expect(field, findsOneWidget);
    await tester.enterText(field, '{year}/{maker}');
    await tester.pump();

    await tester.tap(find.widgetWithText(FilledButton, _strings.saveSettings));
    await tester.pumpAndSettle();

    expect(capturedPuts, hasLength(1));
    final scraper = Map<String, dynamic>.from(capturedPuts.first['scraper'] as Map);
    expect(scraper['folder_format'], '{year}/{maker}');
    expect(scraper['folder_layers'], ['{year}', '{maker}']);
  });

  testWidgets('H3: SearchPage maker pagination sends multiples of 30 even after short page 1', (
    tester,
  ) async {
    final offsets = <Object?>[];
    final api = ApiClient(
      port: 8765,
      token: 't',
      httpClientAdapter: _MockAdapter((opts) {
        if (opts.path == '/api/search/stream') {
          final off = opts.queryParameters['offset'];
          offsets.add(off);
          if (off == null) {
            return _sseRes([
              {
                'type': 'result',
                'data': [
                  {'number': 'MIDE-001', 'title': 'One'},
                  {'number': 'MIDE-002', 'title': 'Two'},
                ],
                'has_more': true,
              },
            ]);
          }
          return _sseRes([
            {
              'type': 'result',
              'data': [
                {'number': 'MIDE-003', 'title': 'Three'},
              ],
              'has_more': false,
            },
          ]);
        }
        return switch (opts.path) {
          '/api/search/maker-capsules' => _jsonRes({
            'maker_search_enabled': true,
            'makers': [
              {'maker': 'MOODYZ', 'key': 'moodyz'},
            ],
          }),
          '/api/search/recent-actresses' => _jsonRes({'available': false}),
          '/api/search/favorite-files' => _jsonRes({'files': []}),
          '/api/wishlist' => _jsonRes([]),
          '/api/search/local-status' => _jsonRes({'status': {}}),
          _ => _jsonRes({}),
        };
      }),
    );
    addTearDown(api.dio.close);

    await tester.pumpWidget(
      ProviderScope(
        overrides: [
          apiClientProvider.overrideWithValue(api),
          stringsProvider.overrideWithValue(_strings),
        ],
        child: const MaterialApp(home: Scaffold(body: SearchPage())),
      ),
    );
    await tester.pumpAndSettle();

    await tester.tap(find.textContaining('MOODYZ'));
    await tester.pumpAndSettle();

    final loadMore = find.text(_strings.loadMoreResults);
    await tester.ensureVisible(loadMore);
    await tester.tap(loadMore);
    await tester.pumpAndSettle();

    expect(offsets, [null, 30]);
  });

  testWidgets('H4: SettingsPage _connectMetatube preserves draft enabled toggle and source edits', (
    tester,
  ) async {
    tester.view.physicalSize = const Size(1200, 1800);
    tester.view.devicePixelRatio = 1.0;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);
    var connectCalled = false;
    final api = ApiClient(
      port: 8765,
      token: 't',
      httpClientAdapter: _MockAdapter((opts) {
        if (opts.path == '/api/settings/metatube/connect') {
          connectCalled = true;
          return _jsonRes({'success': true, 'provider_count': 2});
        }
        if (opts.path == '/api/config') {
          return _jsonRes({
            'data': {
              'sources': [
                {'id': 'javbus', 'enabled': true, 'order': 0, 'type': 'builtin'},
                {'id': 'dmm', 'enabled': true, 'order': 1, 'type': 'builtin'},
                if (connectCalled)
                  {'id': 'mt-fanza', 'enabled': true, 'order': 2, 'type': 'metatube'},
              ],
              'metatube': {
                'enabled': false,
                'url': 'http://127.0.0.1:8080',
                'token': 'tok',
                'allow_lan': true,
              },
            },
          });
        }
        return _jsonRes({});
      }),
    );
    addTearDown(api.dio.close);
    final messenger = TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
    messenger.setMockMethodCallHandler(_bridgeChannel, (_) async => null);
    addTearDown(() => messenger.setMockMethodCallHandler(_bridgeChannel, null));

    await tester.pumpWidget(
      ProviderScope(
        overrides: [
          apiClientProvider.overrideWithValue(api),
          stringsProvider.overrideWithValue(_strings),
        ],
        child: const MaterialApp(home: SettingsPage()),
      ),
    );
    await tester.pumpAndSettle();

    final searchTab = find.widgetWithText(ChoiceChip, _strings.secSearchSources);
    await tester.ensureVisible(searchTab);
    await tester.tap(searchTab);
    await tester.pumpAndSettle();

    // Disable dmm source before connecting
    final dmmTile = find.byKey(const ValueKey('src_dmm'));
    await tester.ensureVisible(dmmTile);
    await tester.tap(dmmTile);
    await tester.pump();

    // Toggle MetaTube enabled ON (draft state) without saving first
    final mtSwitch = find.widgetWithText(SwitchListTile, _strings.metatubeSectionTitle);
    await tester.ensureVisible(mtSwitch);
    await tester.tap(mtSwitch);
    await tester.pumpAndSettle();

    // Click Connect MetaTube
    final connectBtn = find.widgetWithText(FilledButton, _strings.metatubeConnect);
    await tester.ensureVisible(connectBtn);
    await tester.tap(connectBtn);
    await tester.pumpAndSettle();

    // MetaTube switch stays ON, dmm stays disabled, and Save stays enabled!
    expect(tester.widget<SwitchListTile>(mtSwitch).value, isTrue);
    expect(tester.widget<SwitchListTile>(dmmTile).value, isFalse);
    expect(find.byKey(const ValueKey('src_mt-fanza')), findsOneWidget);
    final saveBtn = tester.widget<FilledButton>(
      find.widgetWithText(FilledButton, _strings.saveSettings),
    );
    expect(saveBtn.onPressed, isNotNull);
  });

  testWidgets('H5: 4xx delete/apply responses keep state intact and do not fake success', (
    tester,
  ) async {
    var videoDeleted = false;
    final videoDeleteApi = ApiClient(
      port: 8765,
      token: 't',
      httpClientAdapter: _MockAdapter((opts) {
        if (opts.path == '/api/showcase/video' && opts.method == 'DELETE') {
          return _jsonRes({'detail': 'forbidden'}, status: 403);
        }
        if (opts.path == '/api/similar-covers/by-number/ABC-123') {
          return _jsonRes({'results': []});
        }
        return _jsonRes({});
      }),
    );
    addTearDown(videoDeleteApi.dio.close);

    await tester.pumpWidget(
      ProviderScope(
        overrides: [
          apiClientProvider.overrideWithValue(videoDeleteApi),
          stringsProvider.overrideWithValue(_strings),
        ],
        child: MaterialApp(
          home: VideoDetailPage(
            videos: [
              VideoItem.fromJson({
                'path': 'file:///lib/ABC-123.mp4',
                'number': 'ABC-123',
                'title': 'Sample',
              }),
            ],
            initialIndex: 0,
            onVideoUpdated: (_) {},
            onSelectActress: (_) {},
            onVideoDeleted: (_) => videoDeleted = true,
          ),
        ),
      ),
    );
    await tester.pumpAndSettle();

    final removeBtn = find.text(_strings.removeFromDb);
    await tester.ensureVisible(removeBtn);
    await tester.tap(removeBtn);
    await tester.pumpAndSettle();
    await tester.tap(find.widgetWithText(FilledButton, _strings.confirmRemove));
    await tester.pumpAndSettle();
    expect(videoDeleted, isFalse);

    // Wishlist DELETE returning 403 must keep wishlist item in sheet
    final wishlistApi = ApiClient(
      port: 8765,
      token: 't',
      httpClientAdapter: _MockAdapter((opts) {
        if (opts.path.startsWith('/api/wishlist/') && opts.method == 'DELETE') {
          return _jsonRes({'detail': 'forbidden'}, status: 403);
        }
        return switch (opts.path) {
          '/api/search/maker-capsules' => _jsonRes({'makers': []}),
          '/api/search/recent-actresses' => _jsonRes({'available': false}),
          '/api/search/favorite-files' => _jsonRes({'files': []}),
          '/api/wishlist' => _jsonRes([
            {'number': 'WISH-001', 'title': 'Keep Me'},
          ]),
          _ => _jsonRes({}),
        };
      }),
    );
    addTearDown(wishlistApi.dio.close);

    await tester.pumpWidget(
      ProviderScope(
        overrides: [
          apiClientProvider.overrideWithValue(wishlistApi),
          stringsProvider.overrideWithValue(_strings),
        ],
        child: const MaterialApp(home: Scaffold(body: SearchPage())),
      ),
    );
    await tester.pumpAndSettle();

    await tester.tap(find.byIcon(Icons.bookmark_border_rounded));
    await tester.pumpAndSettle();
    expect(find.text('WISH-001'), findsOneWidget);
    await tester.tap(find.byIcon(Icons.delete_outline_rounded).first);
    await tester.pumpAndSettle();
    expect(find.text('WISH-001'), findsOneWidget);
    Navigator.of(tester.element(find.text('WISH-001'))).pop();
    await tester.pumpAndSettle();

    // Scanner fix-numbers apply returning 403 must not toast fake applied count
    final scannerApi = ApiClient(
      port: 8765,
      token: 't',
      httpClientAdapter: _MockAdapter((opts) {
        return switch (opts.path) {
          '/api/gallery/stats' => _jsonRes({'total': 1}),
          '/api/gallery/missing-check' => _jsonRes({'success': true, 'data': {}}),
          '/api/collection/analysis' => _jsonRes({
            'corrupted_numbers': {'total': 1},
          }),
          '/api/collection/fix-numbers/preview' => _jsonRes({
            'affected': [
              {'id': 1, 'old_number': '1ABC-123', 'new_number': 'ABC-123'},
            ],
          }),
          '/api/collection/fix-numbers/apply' => _jsonRes(
            {'detail': 'forbidden'},
            status: 403,
          ),
          _ => _jsonRes({}),
        };
      }),
    );
    addTearDown(scannerApi.dio.close);

    await tester.pumpWidget(
      ProviderScope(
        overrides: [
          apiClientProvider.overrideWithValue(scannerApi),
          stringsProvider.overrideWithValue(_strings),
        ],
        child: const MaterialApp(home: Scaffold(body: ScannerPage())),
      ),
    );
    await tester.pumpAndSettle();

    final maintenanceTile = find.text(_strings.advancedMaintenance);
    await tester.ensureVisible(maintenanceTile);
    await tester.pumpAndSettle();
    await tester.tap(maintenanceTile);
    await tester.pumpAndSettle();

    final analysisBtn = find.text(_strings.collectionAnalysis).first;
    await tester.ensureVisible(analysisBtn);
    await tester.pumpAndSettle();
    await tester.tap(analysisBtn);
    await tester.pumpAndSettle();

    final fixNumbersBtn = find.widgetWithText(FilledButton, _strings.fixNumbersBtn);
    await tester.ensureVisible(fixNumbersBtn);
    await tester.pumpAndSettle();
    await tester.tap(fixNumbersBtn);
    await tester.pumpAndSettle();

    final applyBtn = find.widgetWithText(FilledButton, _strings.apply);
    await tester.ensureVisible(applyBtn);
    await tester.pumpAndSettle();
    await tester.tap(applyBtn);
    await tester.pumpAndSettle();

    expect(find.textContaining('forbidden'), findsOneWidget);
    expect(find.text(_strings.fixNumbersApplied(1, 0)), findsNothing);
  });

  test('H8: NativeBridge.openExternalPlayer sends allowFallback flag over MethodChannel', () async {
    final calls = <MethodCall>[];
    final messenger = TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
    messenger.setMockMethodCallHandler(_bridgeChannel, (call) async {
      calls.add(call);
      return false;
    });
    addTearDown(() => messenger.setMockMethodCallHandler(_bridgeChannel, null));

    final ok = await NativeBridge.instance.openExternalPlayer(
      path: 'file:///lib/test.mp4',
      allowFallback: false,
    );
    expect(ok, isFalse);
    expect(calls, hasLength(1));
    expect(calls.single.method, 'openExternalPlayer');
    expect(calls.single.arguments, {
      'path': 'file:///lib/test.mp4',
      'allowFallback': false,
    });
  });
}
