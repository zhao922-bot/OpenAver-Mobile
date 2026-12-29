import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'package:dio/dio.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:flutter_ui/core/api_client.dart';
import 'package:flutter_ui/core/app_providers.dart';
import 'package:flutter_ui/core/app_theme.dart';
import 'package:flutter_ui/core/l10n.dart';
import 'package:flutter_ui/core/models/actress_models.dart';
import 'package:flutter_ui/core/models/scanner_models.dart';
import 'package:flutter_ui/core/models/search_models.dart';
import 'package:flutter_ui/core/models/video_item.dart';
import 'package:flutter_ui/core/native_bridge.dart';
import 'package:flutter_ui/features/insights/insights_page.dart';
import 'package:flutter_ui/features/scanner/scanner_page.dart';
import 'package:flutter_ui/features/search/search_page.dart';
import 'package:flutter_ui/features/search/search_result_detail_page.dart';
import 'package:flutter_ui/features/settings/settings_page.dart';
import 'package:flutter_ui/features/showcase/actress_detail_page.dart';
import 'package:flutter_ui/features/showcase/showcase_page.dart';
import 'package:flutter_ui/features/showcase/video_detail_sheet.dart';
import 'package:flutter_ui/main.dart';

typedef _AdapterHandler = Future<ResponseBody> Function(RequestOptions options);

class _MockAdapter implements HttpClientAdapter {
  _MockAdapter(this.handler);

  final _AdapterHandler handler;

  @override
  void close({bool force = false}) {}

  @override
  Future<ResponseBody> fetch(
    RequestOptions options,
    Stream<Uint8List>? requestStream,
    Future<void>? cancelFuture,
  ) {
    return handler(options);
  }
}

ResponseBody _jsonResponse(Object payload, {int statusCode = 200}) {
  return ResponseBody.fromString(
    jsonEncode(payload),
    statusCode,
    headers: {
      Headers.contentTypeHeader: ['application/json; charset=utf-8'],
    },
  );
}

ResponseBody _sseResponse(List<String> chunks) {
  final controller = StreamController<Uint8List>();
  Future<void>(() async {
    for (final chunk in chunks) {
      controller.add(Uint8List.fromList(utf8.encode(chunk)));
      await Future<void>.delayed(Duration.zero);
    }
    await controller.close();
  });
  return ResponseBody(
    controller.stream,
    200,
    headers: {
      Headers.contentTypeHeader: ['text/event-stream; charset=utf-8'],
    },
  );
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  const channel = MethodChannel('dev.openaver.mobile/bridge');
  late List<MethodCall> bridgeCalls;

  setUp(() {
    bridgeCalls = [];
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
        .setMockMethodCallHandler(channel, (call) async {
      bridgeCalls.add(call);
      switch (call.method) {
        case 'getBootstrapInfo':
          return {
            'ready': true,
            'port': 8765,
            'token': 'test-token',
            'cookieName': 'openaver_loopback',
            'dataDir': '/data/user/0/dev.openaver.mobile/files',
            'version': '0.18.17',
            'openaverRelease': 'v0.18.17',
            'abi': 'arm64-v8a',
            'uiLocale': 'en',
            'theme': 'dim',
            'hasStorageAccess': true,
            'hasTreeAccess': true,
            'treeDescription': '/storage/SD/Movies',
          };
        case 'hasStorageAccess':
          return true;
        case 'getStorageTreeInfo':
          return {'granted': true, 'description': '/storage/SD/Movies'};
        case 'openExternalPlayer':
        case 'openExternalUrl':
          return true;
        default:
          return null;
      }
    });
  });

  tearDown(() {
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
        .setMockMethodCallHandler(channel, null);
  });

  test('VideoItem and ActressProfile parse focal and copyWith cleanly', () {
    final fallback = VideoItem.fromJson({
      'number': 'ABC-123',
      'title': 'Sample Title',
      'crop_mode': 'default',
      'auto_focal': '0.2,0.8',
    });
    expect(fallback.focalAlignment, Alignment.centerRight);

    final item = VideoItem.fromJson({
      'number': 'ABC-123',
      'title': 'Sample Title',
      'crop_mode': 'auto',
      'auto_focal': '1.2, 0.0',
      'sample_images': ['a.jpg', 'b.jpg'],
    });
    expect(item.focalAlignment.x, 1.0);
    expect(item.focalAlignment.y, -1.0);

    final updated = item.copyWith(autoFocal: '0.5, 0.5', cropMode: 'manual');
    expect(updated.cropMode, 'manual');
    expect(updated.focalAlignment.x, closeTo(0.0, 0.001));
    expect(updated.focalAlignment.y, closeTo(0.0, 0.001));

    final actress = ActressProfile.fromJson({
      'name': 'Sakura',
      'aliases': ['Saku'],
      'height': 162,
      'cup': 'C',
      'bust': 85,
      'waist': 58,
      'hip': 86,
      'is_favorite': true,
      'auto_focal': '0.5, 0.25',
      'crop_mode': 'manual',
    });
    expect(actress.measurementsText, 'B:85 / W:58 / H:86');
    expect(actress.focalAlignment.x, closeTo(0.0, 0.001));
    expect(actress.focalAlignment.y, closeTo(-0.5, 0.001));

    // Preserves non-zero fallback videoCount even when detail API returns video_count: 0
    final merged = ActressProfile.fromJson(
      {'name': 'Sakura', 'video_count': 0, 'is_favorite': true},
      fallbackVideoCount: 7,
    );
    expect(merged.videoCount, 7);

    // Parses backend /api/actresses/library `names` list into aliases excluding primary_name
    final group = LibraryActressGroup.fromJson({
      'primary_name': 'Sakura',
      'names': ['Sakura', 'Saku', 'Sakura-Old'],
      'video_count': 7,
      'is_favorite': true,
    });
    expect(group.aliases, ['Saku', 'Sakura-Old']);
    expect(group.videoCount, 7);
  });

  test('BuiltInPlayerPart parses multipart lists and falls back cleanly', () {
    final parts = BuiltInPlayerPart.parseList([
      {'path': '/movies/CD1.mp4', 'label': 'CD1'},
      {'path': '/movies/CD2.mp4', 'label': 'CD2'},
    ]);
    expect(parts.length, 2);
    expect(parts[1].label, 'CD2');

    final fallback = BuiltInPlayerPart.parseList(null, fallbackPath: '/movies/SINGLE.mp4');
    expect(fallback.length, 1);
    expect(fallback.first.path, '/movies/SINGLE.mp4');
  });

  test('AppThemeMode and AppStrings support all themes and 5 locales', () {
    expect(AppThemeMode.fromString('light'), AppThemeMode.light);
    expect(AppThemeMode.fromString('dark'), AppThemeMode.dark);
    expect(AppThemeMode.fromString('unknown'), AppThemeMode.dim);
    expect(buildOpenAverTheme(AppThemeMode.light).brightness, Brightness.light);
    expect(buildOpenAverTheme(AppThemeMode.dark).brightness, Brightness.dark);

    for (final loc in AppStrings.supportedLocales) {
      final s = AppStrings(loc);
      expect(s.tabShowcase.isNotEmpty, true);
      expect(s.backToSearchHome.isNotEmpty, true);
      expect(s.changeCoverPhoto.isNotEmpty, true);
    }
    expect(AppStrings('en').tabShowcase, 'Showcase');
    expect(AppStrings('ja').tabSettings, '設定');
  });

  test('No hardcoded CJK string literals remain inside lib/features', () {
    final featuresDir = Directory('lib/features');
    expect(featuresDir.existsSync(), true);
    final cjkStringPattern = RegExp(r'''['"][^'"\n]*[\u4e00-\u9fff][^'"\n]*['"]''');
    final violations = <String>[];

    for (final entity in featuresDir.listSync(recursive: true)) {
      if (entity is! File || !entity.path.endsWith('.dart')) continue;
      final lines = entity.readAsLinesSync();
      for (var i = 0; i < lines.length; i++) {
        final line = lines[i].trim();
        if (line.startsWith('//') || line.startsWith('///')) continue;
        final codePart = line.split('//').first;
        if (cjkStringPattern.hasMatch(codePart)) {
          violations.add('${entity.path}:${i + 1}: $line');
        }
      }
    }
    expect(violations, isEmpty, reason: 'Found hardcoded CJK strings:\n${violations.join('\n')}');
  });

  test('BrowseDirResponse parses directory entries', () {
    final dir = BrowseDirResponse.fromJson({
      'current_path': '/storage/emulated/0',
      'parent_path': '/storage/emulated',
      'entries': [
        {'name': 'Movies', 'path': '/storage/emulated/0/Movies'},
      ],
    });
    expect(dir.entries.single.name, 'Movies');
  });

  test('ApiClient injects Bearer auth and parses chunked/event-typed SSE streams', () async {
    String? seenAuth;
    final api = ApiClient(
      port: 8765,
      token: 'tok-xyz',
      httpClientAdapter: _MockAdapter((options) async {
        seenAuth = options.headers['Authorization']?.toString();
        if (options.path == '/api/sse') {
          return _sseResponse([
            ': keepalive\n',
            'event: candidate\ndata: {"source":"graph",',
            '"full_url":"https://img/1.jpg"}\n\n',
            'data: not-valid-json\n\n',
            'data: {"type":"done","total":1}',
          ]);
        }
        return _jsonResponse({'ok': true});
      }),
    );

    final json = await api.getJson('/api/ping');
    expect(json['ok'], true);
    expect(seenAuth, 'Bearer tok-xyz');

    final events = await api.streamSse('/api/sse').toList();
    expect(events.length, 2);
    expect(events[0].type, 'candidate');
    expect(events[0].data['full_url'], 'https://img/1.jpg');
    expect(events[1].type, 'done');
  });

  test('NativeBridge forwards method calls and parses multipart player event', () async {
    final boot = await NativeBridge.instance.getBootstrapInfo();
    expect(boot.ready, true);
    expect(boot.port, 8765);

    await NativeBridge.instance.openExternalPlayer(
      path: '/movies/CD1.mp4',
      partsJson: jsonEncode([
        {'path': '/movies/CD1.mp4', 'label': 'CD1'},
        {'path': '/movies/CD2.mp4', 'label': 'CD2'},
      ]),
    );
    expect(bridgeCalls.last.method, 'openExternalPlayer');

    String? receivedPath;
    int? receivedPart;
    List<BuiltInPlayerPart>? receivedParts;
    NativeBridge.instance.onOpenBuiltInPlayer = (path, part, parts) {
      receivedPath = path;
      receivedPart = part;
      receivedParts = parts;
    };

    final codec = const StandardMethodCodec();
    await TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.handlePlatformMessage(
      'dev.openaver.mobile/bridge',
      codec.encodeMethodCall(const MethodCall('openBuiltInPlayer', {
        'path': '/movies/CD2.mp4',
        'part': 2,
        'parts': [
          {'path': '/movies/CD1.mp4', 'label': 'CD1'},
          {'path': '/movies/CD2.mp4', 'label': 'CD2'},
        ],
      })),
      (_) {},
    );

    expect(receivedPath, '/movies/CD2.mp4');
    expect(receivedPart, 2);
    expect(receivedParts?.length, 2);
  });

  testWidgets('OpenAverApp switches to NavigationRail on wide screens', (tester) async {
    tester.view.physicalSize = const Size(1200, 800);
    tester.view.devicePixelRatio = 1.0;
    addTearDown(tester.view.resetPhysicalSize);

    final mockApi = ApiClient(
      port: 8765,
      token: 't',
      httpClientAdapter: _MockAdapter((opts) async {
        if (opts.path == '/api/showcase/videos') {
          return _jsonResponse({'success': true, 'videos': [], 'total': 0, 'page': 1, 'total_pages': 1, 'paged': true});
        }
        if (opts.path == '/api/search/favorite-files') {
          return _jsonResponse({'files': []});
        }
        if (opts.path == '/api/wishlist' && opts.method == 'POST') {
          return _jsonResponse({'success': false, 'already_owned': true});
        }
        if (opts.path == '/api/wishlist') {
          return _jsonResponse([]);
        }
        if (opts.path == '/api/translate') {
          final map = Map<String, dynamic>.from(opts.data as Map);
          expect(map['force'], true);
          return _jsonResponse({'success': true, 'skipped': true, 'reason': 'already_target_language'});
        }
        if (opts.path == '/api/search/makers') {
          return _jsonResponse({'available': false, 'makers': []});
        }
        if (opts.path == '/api/search/recent-actresses') {
          return _jsonResponse({'available': false, 'actresses': []});
        }
        if (opts.path == '/api/actresses') {
          return _jsonResponse({'success': true, 'actresses': [], 'total': 0});
        }
        return _jsonResponse({'success': true, 'data': {}});
      }),
    );

    await tester.pumpWidget(
      ProviderScope(
        overrides: [
          apiClientProvider.overrideWithValue(mockApi),
        ],
        child: const OpenAverApp(),
      ),
    );
    await tester.pumpAndSettle();

    expect(find.byType(NavigationRail), findsOneWidget);
    expect(find.byType(NavigationBar), findsNothing);
    expect(find.text('Showcase'), findsOneWidget);
  });

  testWidgets('ShowcasePage handles error, empty, video tag navigation, and ActressDetailPage photo/favorite flow', (tester) async {
    var shouldFail = true;
    var favoritedSakura = false;
    var photoReplaced = false;
    var focalSaved = false;
    var aiTagged = false;
    var rescraped = false;
    var similarLookups = 0;
    const secondVideo = {
      'path': '/lib/ABC-002.mp4',
      'title': 'Second Video',
      'number': 'ABC-002',
      'actors': <String>[],
      'tags': <String>[],
      'user_tags': <String>[],
      'cover_url': '',
      'cover_full_url': '',
    };

    final mockApi = ApiClient(
      port: 8765,
      token: 't',
      httpClientAdapter: _MockAdapter((opts) async {
        if (opts.path == '/api/showcase/videos') {
          if (shouldFail) {
            throw DioException(requestOptions: opts, error: 'offline');
          }
          return _jsonResponse({
            'success': true,
            'total': opts.queryParameters['tag'] == null ? 2 : 1,
            'page': 1,
            'per_page': 45,
            'total_pages': 1,
            'paged': true,
            'videos': [
              {
                'path': '/lib/ABC-001.mp4',
                'title': 'First Video',
                'number': 'ABC-001',
                'actors': ['Sakura'],
                'tags': ['Drama'],
                'user_tags': ['Keep'],
                'cover_url': '',
                'cover_full_url': '',
              },
              if (opts.queryParameters['tag'] == null) secondVideo,
            ],
          });
        }
        if (opts.path == '/api/showcase/video' && rescraped) {
          expect(opts.queryParameters['path'], '/lib/ABC-001.mp4');
          return _jsonResponse({
            'success': true,
            'video': {
              'path': '/lib/ABC-001.mp4', 'number': 'ABC-001', 'title': 'First Video',
              'actresses': ['Sakura'], 'tags': ['Drama', 'Fresh Tag'], 'user_tags': ['Keep', 'Solo'],
            },
          });
        }
        if (opts.path == '/api/showcase/video/lookup') {
          expect(opts.queryParameters['path'], secondVideo['path']);
          expect(opts.queryParameters['number'], secondVideo['number']);
          similarLookups++;
          return _jsonResponse({'success': true, 'video': secondVideo});
        }
        if (opts.path == '/api/showcase/video/plot') {
          return _jsonResponse({'success': true, 'plot': 'Story text', 'original_plot': ''});
        }
        if (opts.path.startsWith('/api/similar-covers/by-number/')) {
          return _jsonResponse({
            'results': [secondVideo],
          });
        }
        if (opts.path == '/api/actresses/library') {
          return _jsonResponse({
            'success': true,
            'actresses': [
              {
                'primary_name': 'Sakura',
                'aliases': ['Saku'],
                'video_count': 3,
                'is_favorite': favoritedSakura,
                'photo_url': '',
              },
            ],
          });
        }
        if (opts.path == '/api/actresses') {
          return _jsonResponse({'success': true, 'actresses': []});
        }
        if (opts.path == '/api/actresses/Sakura') {
          if (!favoritedSakura) {
            return _jsonResponse({'error': 'not_found'}, statusCode: 404);
          }
          return _jsonResponse({
            'actress': {
              'name': 'Sakura',
              'aliases': ['Saku'],
              'photo_url': '',
              'photo_source': 'wiki',
              'video_count': 0,
              'is_favorite': true,
            },
            'is_favorite': true,
          });
        }
        if (opts.path == '/api/actresses/favorite') {
          expect(opts.data, {'name': 'Sakura', 'tier': 'silver'});
          favoritedSakura = true;
          return _jsonResponse({
            'success': true,
            'actress': {
              'name': 'Sakura',
              'aliases': ['Saku'],
              'photo_url': '',
              'photo_source': 'wiki',
              'video_count': 0,
              'is_favorite': true,
            },
          });
        }
        if (opts.path == '/api/showcase/video/detect-focal') {
          final map = Map<String, dynamic>.from(opts.data as Map);
          expect(map['path'], '/lib/ABC-001.mp4');
          return _jsonResponse({
            'success': true,
            'auto_focal': '0.3500,0.5000',
            'cover_path': 'file:///covers/ABC-001.jpg',
            'reason': '',
          });
        }
        if (opts.path == '/api/showcase/video/save-focal') {
          final map = Map<String, dynamic>.from(opts.data as Map);
          expect(map['path'], '/lib/ABC-001.mp4');
          expect(map['expected_cover_path'], 'file:///covers/ABC-001.jpg');
          focalSaved = true;
          return _jsonResponse({'success': true, 'auto_focal': map['focal']});
        }
        if (opts.path == '/api/ai/tags/videos') {
          final map = Map<String, dynamic>.from(opts.data as Map);
          expect(map['file_path'], '/lib/ABC-001.mp4');
          aiTagged = true;
          return _jsonResponse({'success': true, 'added': ['Solo'], 'user_tags': ['Keep', 'Solo']});
        }
        if (opts.path == '/api/gallery/backfill-elements/sources') {
          return _jsonResponse({
            'success': true,
            'sources': {
              'cover': [], 'plot': [], 'samples': [],
              'tags': [{'id': 'jable', 'label': 'Jable'}],
            },
          });
        }
        if (opts.path == '/api/gallery/rescrape-elements') {
          expect(opts.method, 'POST');
          expect(opts.data, {
            'file_path': '/lib/ABC-001.mp4',
            'sources': {'tags': 'jable'},
          });
          rescraped = true;
          return _sseResponse([
            'data: {"type":"done","summary":{"success":1,"failed":0,"skipped":0,"fields_filled":{"tags":1},"failed_items":[]}}\n\n',
          ]);
        }
        if (opts.path == '/api/actresses/Sakura/photo-candidates') {
          return _sseResponse([
            'event: candidate\ndata: {"source":"local_crop","thumb_url":"","full_url":"https://cand/1.jpg","id":"c1"}\n\n',
            'event: done\ndata: {}\n\n',
          ]);
        }
        if (opts.path == '/api/actresses/Sakura/photo') {
          photoReplaced = true;
          return _jsonResponse({'photo_url': '', 'photo_source': 'local_crop'});
        }
        return _jsonResponse({'success': true});
      }),
    );

    await tester.pumpWidget(
      ProviderScope(
        overrides: [
          localeProvider.overrideWith(() => _FixedLocaleNotifier('en')),
          apiClientProvider.overrideWithValue(mockApi),
        ],
        child: const MaterialApp(home: ShowcasePage()),
      ),
    );
    await tester.pumpAndSettle();

    // Error state -> Retry
    expect(find.text('Retry'), findsOneWidget);
    shouldFail = false;
    await tester.tap(find.text('Retry'));
    await tester.pumpAndSettle();

    // Landscape sort & display sheet: Columns per Row is visible and selectable
    tester.view.physicalSize = const Size(844, 390);
    tester.view.devicePixelRatio = 1.0;
    addTearDown(tester.view.resetPhysicalSize);
    await tester.pumpAndSettle();
    await tester.tap(find.byIcon(Icons.tune_rounded));
    await tester.pumpAndSettle();
    expect(find.text('Columns'), findsOneWidget);
    await tester.ensureVisible(find.text('3x'));
    await tester.tap(find.text('3x'));
    await tester.pumpAndSettle();
    tester.view.resetPhysicalSize();
    await tester.pumpAndSettle();

    expect(find.text('ABC-001'), findsOneWidget);

    // Open VideoDetailPage -> tap Tag -> filters Showcase by tag!
    await tester.tap(find.text('ABC-001'));
    await tester.pumpAndSettle();
    expect(find.byType(VideoDetailPage), findsOneWidget);

    // Tap Similar recommendation card -> pushes ABC-002 detail page
    final detailScrollable = find.descendant(
      of: find.byType(VideoDetailPage),
      matching: find.byType(Scrollable),
    ).first;
    await tester.scrollUntilVisible(
      find.text('ABC-002'),
      300,
      scrollable: detailScrollable,
    );
    await tester.tap(find.text('ABC-002').last);
    await tester.pumpAndSettle();
    expect(similarLookups, 1);
    expect(find.widgetWithText(AppBar, 'ABC-002'), findsOneWidget);

    // Pop back to ABC-001 detail, test Focal Crop Sheet, and tap Tag chip 'Drama'
    await tester.pageBack();
    await tester.pumpAndSettle();
    await tester.scrollUntilVisible(
      find.text('Face / Crop Focus'),
      -200,
      scrollable: detailScrollable,
    );
    await tester.tap(find.text('Face / Crop Focus'));
    await tester.pumpAndSettle();
    expect(find.text('Save Focus'), findsOneWidget);
    await tester.tap(find.text('Save Focus'));
    await tester.pumpAndSettle();
    expect(focalSaved, true);

    await tester.tap(find.text('AI Tags'));
    await tester.pumpAndSettle();
    expect(aiTagged, true);

    await tester.tap(find.text('Rescrape'));
    await tester.pumpAndSettle();
    expect(find.text('Preview'), findsNothing);
    expect(find.text('Overwrite'), findsNothing);
    final tagsField = find.byKey(const ValueKey('tags'));
    await tester.ensureVisible(tagsField);
    await tester.tap(tagsField);
    await tester.pumpAndSettle();
    await tester.tap(find.text('Jable').hitTestable().last);
    await tester.pumpAndSettle();
    final replace = find.text('Replace Selected Fields');
    await tester.ensureVisible(replace);
    await tester.tap(replace);
    await tester.pumpAndSettle();
    expect(rescraped, true);
    expect(find.text('Fresh Tag'), findsOneWidget);

    await tester.scrollUntilVisible(
      find.text('Drama'),
      200,
      scrollable: detailScrollable,
    );
    await tester.tap(find.text('Drama'));
    await tester.pumpAndSettle();
    expect(find.text('Drama'), findsOneWidget); // active tag InputChip in ShowcasePage

    // Switch to Actress Wall -> tap Sakura -> ActressDetailPage opens (NOT kicking back!)
    await tester.tap(find.text('Actresses'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Sakura'));
    await tester.pumpAndSettle();
    expect(find.byType(ActressDetailPage), findsOneWidget);
    expect(find.text('Face / Crop Focus'), findsNothing);
    expect(find.text('View Videos (3)'), findsOneWidget);

    // Favorite & Change Photo flow (preserves video count 3!)
    await tester.tap(find.text('Favorite'));
    await tester.pumpAndSettle();
    expect(favoritedSakura, false);
    await tester.tap(find.text('Silver'));
    await tester.pumpAndSettle();
    expect(favoritedSakura, true);
    expect(find.text('View Videos (3)'), findsOneWidget);

    await tester.tap(find.text('Change Photo'));
    await tester.pumpAndSettle();
    expect(find.byKey(const Key('photo-c1')), findsOneWidget);

    await tester.tap(find.byKey(const Key('photo-c1')));
    await tester.pumpAndSettle();
    expect(photoReplaced, true);
  });

  testWidgets('SearchPage shows results detail and returns cleanly to Search Home', (tester) async {
    final mockApi = ApiClient(
      port: 8765,
      token: 't',
      httpClientAdapter: _MockAdapter((opts) async {
        if (opts.path == '/api/search/maker-capsules') {
          return _jsonResponse({
            'maker_search_enabled': true,
            'makers': [
              {'maker': 'S1', 'total': 12},
              {'maker': 'HiddenMaker', 'total': 4},
            ],
            'hidden_keys': ['hiddenmaker'],
          });
        }
        if (opts.path == '/api/search/recent-actresses') {
          return _jsonResponse({'available': false});
        }
        if (opts.path == '/api/search/favorite-files') {
          return _jsonResponse({'files': []});
        }
        if (opts.path == '/api/wishlist' && opts.method == 'POST') {
          return _jsonResponse({'success': false, 'already_owned': true});
        }
        if (opts.path == '/api/wishlist') {
          return _jsonResponse([]);
        }
        if (opts.path == '/api/translate') {
          final map = Map<String, dynamic>.from(opts.data as Map);
          expect(map['force'], true);
          return _jsonResponse({'success': true, 'skipped': true, 'reason': 'already_target_language'});
        }
        if (opts.path == '/api/search/stream') {
          final offset = (opts.queryParameters['offset'] as num?)?.toInt() ?? 0;
          if (offset == 0) {
            return _sseResponse([
              'data: {"type":"result","has_more":true,"cursor":"cur-2","data":[{"number":"SSIS-001","title":"Search Hit","cover":"","source":"javbus","actors":["Yua"],"tags":["Solo"]}]}\n\n',
            ]);
          }
          expect(opts.queryParameters['cursor'], 'cur-2');
          return _sseResponse([
            'data: {"type":"result","has_more":false,"data":[{"number":"SSIS-002","title":"Page Two Hit","cover":"","source":"javbus","actors":["Yua"],"tags":["Solo"]}]}\n\n',
          ]);
        }
        if (opts.path == '/api/search/local-status') {
          return _jsonResponse({});
        }
        return _jsonResponse({'success': true});
      }),
    );

    await tester.pumpWidget(
      ProviderScope(
        overrides: [
          localeProvider.overrideWith(() => _FixedLocaleNotifier('en')),
          apiClientProvider.overrideWithValue(mockApi),
        ],
        child: const MaterialApp(home: SearchPage()),
      ),
    );
    await tester.pumpAndSettle();

    expect(find.text('S1 (12)'), findsOneWidget);
    expect(find.text('HiddenMaker (4)'), findsNothing);
    await tester.tap(find.text('S1 (12)'));
    await tester.pumpAndSettle();

    expect(find.text('SSIS-001'), findsOneWidget);
    expect(find.text('Back to Search Home'), findsOneWidget);
    expect(find.text('Load More Results'), findsOneWidget);
    await tester.tap(find.text('Load More Results'));
    await tester.pumpAndSettle();
    expect(find.text('SSIS-002'), findsOneWidget);

    // Tap result card -> opens SearchResultDetailPage
    final nonMetatubeItem = SearchResultItem.fromJson({
      'number': 'SSIS-001',
      'title': 'Search Hit',
      'preview_cover_url': '',
      'cover': 'https://pics.dmm.co.jp/digital/video/ssis00001/ssis00001pl.jpg',
      'sample_images': [
        'https://pics.dmm.co.jp/digital/video/ssis00001/ssis00001jp-1.jpg',
        'https://pics.dmm.co.jp/digital/video/ssis00001/ssis00001jp-2.jpg',
      ],
      'preview_sample_images': ['', 'https://relay.example/sample-2.jpg'],
    });
    expect(nonMetatubeItem.cover, 'https://pics.dmm.co.jp/digital/video/ssis00001/ssis00001pl.jpg');
    expect(nonMetatubeItem.sampleImages, [
      'https://pics.dmm.co.jp/digital/video/ssis00001/ssis00001jp-1.jpg',
      'https://relay.example/sample-2.jpg',
    ]);
    await tester.tap(find.text('Search Hit'));
    await tester.pumpAndSettle();
    expect(find.byType(SearchResultDetailPage), findsOneWidget);

    // Bookmark rejected with already_owned should NOT turn bookmark icon filled
    await tester.tap(find.byIcon(Icons.bookmark_add_outlined));
    await tester.pumpAndSettle();
    expect(find.byIcon(Icons.bookmark_rounded), findsNothing);
    expect(find.text('Already in local library'), findsOneWidget);

    // Dismiss snackbar before tapping Translate chip, then verify force=true + skipped handling
    ScaffoldMessenger.of(tester.element(find.byType(SearchResultDetailPage))).hideCurrentSnackBar();
    await tester.pumpAndSettle();
    await tester.ensureVisible(find.text('AI Translate'));
    await tester.tap(find.text('AI Translate'));
    await tester.pumpAndSettle();
    expect(find.text('Already in target language'), findsOneWidget);

    await tester.pageBack();
    await tester.pumpAndSettle();

    // Tap Back to Search Home -> returns to Maker Releases screen!
    await tester.tap(find.text('Back to Search Home'));
    await tester.pumpAndSettle();
    expect(find.text('S1 (12)'), findsOneWidget);
  });

  testWidgets('ScannerPage, InsightsPage, and SettingsPage render populated and error states', (tester) async {
    var fixNumbersAppliedIds = <int>[];
    var aliasListRequested = false;
    var tagSourceUpdatedSource = '';
    var similarBackfillStarted = false;
    var metatubeConnected = false;
    var sourcesProbed = false;

    final mockApi = ApiClient(
      port: 8765,
      token: 't',
      httpClientAdapter: _MockAdapter((opts) async {
        if (opts.path == '/api/gallery/stats') {
          return _jsonResponse({'data': {'total': 42}});
        }
        if (opts.path == '/api/gallery/generate') {
          return _sseResponse([
            'data: {"type":"done","video_count":42,"stats":{"inserted":3,"updated":2,"deleted":1}}\n\n',
          ]);
        }
        if (opts.path == '/api/gallery/tag-source-update') {
          tagSourceUpdatedSource = (opts.queryParameters['source'] ?? '').toString();
          return _sseResponse([
            'data: {"type":"done","message":"Tag source updated (42)"}\n\n',
          ]);
        }
        if (opts.path == '/api/gallery/backfill-elements/sources') {
          return _jsonResponse({
            'success': true,
            'sources': {
              'cover': [{'id': 'javbus', 'label': 'JavBus'}],
              'plot': [{'id': 'dmm', 'label': 'DMM'}],
              'samples': [],
              'tags': [
                {'id': 'javbus', 'label': 'JavBus tags'},
                {'id': 'jable', 'label': 'Jable'},
              ],
            },
          });
        }
        if (opts.path == '/api/gallery/backfill-elements') {
          expect(opts.method, 'POST');
          expect(opts.data, {'include_details': true, 'sources': {'cover': 'javbus', 'plot': 'dmm', 'tags': 'jable'}});
          return _sseResponse([
            'data: {"type":"result-item","current":1,"total":2,"error":"SSIS-001 skipped"}\n\n',
            'data: {"type":"done","summary":{"success":2,"failed":1,"skipped":3}}\n\n',
          ]);
        }
        if (opts.path == '/api/insights/snapshot') {
          return _jsonResponse({
            'success': true,
            'records': [
              {'year': 2024, 'maker': 'MOODYZ', 'actresses': ['Aoi'], 'tags': ['HD']},
            ],
            'actress_favorites': {},
          });
        }
        if (opts.path == '/api/config') {
          return _jsonResponse({
            'success': true,
            'data': {
              'general': {'theme': 'dim', 'locale': 'en', 'font_size': 'md', 'default_page': 'search'},
              'gallery': {'directories': [], 'min_size_mb': 100},
              'scraper': {'create_folder': true, 'folder_format': '{actor}'},
              'search': {'proxy_url': '', 'proxy_scope': 'dmm'},
              'sources': [{'id': 'javbus', 'enabled': true, 'order': 0}],
              'source_links': {'dmm': true},
              'metatube': {'enabled': true, 'url': 'https://mt.example', 'token': 'tok', 'allow_lan': false},
              'translate': {
                'enabled': true,
                'provider': 'openai',
                'openai': {'base_url': 'https://api.openai.com/v1', 'api_key': 'k', 'model': ''},
              },
              'focal_device': {'disabled': false},
              'ai_services': {
                'image_similar': {'enabled': true, 'provider': 'endpoint', 'url': 'http://127.0.0.1:9000'},
                'faces': {},
                'tags': {},
              },
            },
          });
        }
        if (opts.path == '/api/actress-aliases') {
          aliasListRequested = true;
          return _jsonResponse({
            'success': true,
            'groups': [
              {'primary_name': 'Sakura', 'aliases': ['Saku']},
            ],
          });
        }
        if (opts.path == '/api/collection/analysis') {
          return _jsonResponse({
            'total_videos': 42,
            'nfo_status': {'has_nfo': 40, 'missing_nfo': 2},
            'corrupted_numbers': {'total': 1, 'patterns': []},
            'japanese_tags': {'total': 5},
            'empty_array_fields': {'actresses': 1, 'tags': 2},
            'missing_fields': {'title': 0, 'maker': 3},
          });
        }
        if (opts.path == '/api/collection/fix-numbers/preview') {
          return _jsonResponse({
            'affected': [
              {'id': 99, 'old_number': 'ABC001-C', 'new_number': 'ABC-001'},
            ],
            'total': 1,
          });
        }
        if (opts.path == '/api/collection/fix-numbers/apply') {
          final map = Map<String, dynamic>.from(opts.data as Map);
          fixNumbersAppliedIds = ((map['ids'] as List?) ?? const []).map((e) => (e as num).toInt()).toList();
          return _jsonResponse({'updated': fixNumbersAppliedIds.length, 'failed': 0});
        }
        if (opts.path == '/api/settings/metatube/status') {
          return _jsonResponse({'connected': metatubeConnected, 'providers': []});
        }
        if (opts.path == '/api/settings/metatube/connect') {
          metatubeConnected = true;
          return _jsonResponse({'success': true, 'provider_count': 5});
        }
        if (opts.path == '/api/sources/probe') {
          final map = Map<String, dynamic>.from(opts.data as Map);
          expect(map['source_ids'], ['javbus']);
          expect(map['proxy_scope'], 'dmm');
          sourcesProbed = true;
          return _jsonResponse({
            'results': {
              'javbus': {'state': 'reachable', 'reason': 'http_reachable', 'status': 200},
            },
          });
        }
        if (opts.path == '/api/ai/similar/status') {
          return _jsonResponse(
            similarBackfillStarted
                ? {'running': true, 'indexed': 7, 'total': 10, 'pending': 3}
                : {'running': false, 'indexed': 0, 'total': 10, 'pending': 10},
          );
        }
        if (opts.path == '/api/ai/similar/index') {
          similarBackfillStarted = true;
          return _jsonResponse({'status': 'started'});
        }
        if (opts.path == '/api/ai/similar/index/stop') {
          similarBackfillStarted = false;
          return _jsonResponse({'status': 'stopped'});
        }
        if (opts.path == '/api/openai/models') {
          return _jsonResponse({'success': true, 'models': ['deepseek-chat', 'qwen-plus']});
        }
        if (opts.path == '/api/openai/test') {
          return _jsonResponse({'success': true, 'translation': 'Test OK'});
        }
        return _jsonResponse({'success': true});
      }),
    );

    await tester.pumpWidget(
      ProviderScope(
        overrides: [
          localeProvider.overrideWith(() => _FixedLocaleNotifier('en')),
          apiClientProvider.overrideWithValue(mockApi),
        ],
        child: const MaterialApp(
          home: Scaffold(body: ScannerPage()),
        ),
      ),
    );
    await tester.pumpAndSettle();
    expect(find.text('Library: 42 videos'), findsOneWidget);

    // Scanner: Scan Library formats done event stats cleanly
    await tester.tap(find.text('Scan Library'));
    await tester.pumpAndSettle();
    expect(find.text('42 videos (+3 / ~2 / -1)'), findsOneWidget);

    final scannerScroll = tester.state<ScrollableState>(find.byType(Scrollable).first).position;
    // Scroll the page directly because dragging its center can hit the task log.
    Future<void> showScannerItem(Finder item) async {
      while (item.evaluate().isEmpty && scannerScroll.extentAfter > 0) {
        final distance = scannerScroll.extentAfter.clamp(0.0, 250.0);
        scannerScroll.jumpTo(scannerScroll.pixels + distance);
        await tester.pump();
      }
      await tester.ensureVisible(item.first);
      await tester.pumpAndSettle();
    }

    await showScannerItem(find.text('Metadata Backfill'));
    await tester.tap(find.text('Metadata Backfill'));
    await tester.pumpAndSettle();
    for (final (field, source) in [('cover', 'JavBus'), ('plot', 'DMM'), ('tags', 'Jable')]) {
      await tester.tap(find.byKey(ValueKey(field)));
      await tester.pumpAndSettle();
      await tester.tap(find.text(source).last);
      await tester.pumpAndSettle();
    }
    await tester.tap(find.text('Fill Missing Fields'));
    await tester.pumpAndSettle();
    scannerScroll.jumpTo(0);
    await tester.pumpAndSettle();
    expect(find.text('100%'), findsOneWidget);
    expect(find.text('SSIS-001 skipped'), findsOneWidget);
    expect(find.text('2 filled, 1 failed, 3 skipped'), findsOneWidget);

    // Existing tag replacement is a separate advanced maintenance action.
    await showScannerItem(find.text('Maintenance & Aliases'));
    await tester.tap(find.text('Maintenance & Aliases'));
    await tester.pumpAndSettle();
    await showScannerItem(find.text('Batch Fetch / Replace Tags'));
    await tester.tap(find.text('Batch Fetch / Replace Tags').first);
    await tester.pumpAndSettle();
    expect(find.text('Jable'), findsOneWidget);
    await tester.tap(find.text('Jable'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Run Batch Update'));
    await tester.pumpAndSettle();
    expect(tagSourceUpdatedSource, 'jable');
    scannerScroll.jumpTo(0);
    await tester.pumpAndSettle();
    expect(find.text('Tag source updated (42)'), findsOneWidget);
    await showScannerItem(find.text('Batch Fetch / Replace Tags'));
    await tester.tap(find.text('Batch Fetch / Replace Tags').first);
    await tester.pumpAndSettle();
    final savedTag = find.widgetWithText(ChoiceChip, 'Jable');
    expect(tester.widget<ChoiceChip>(savedTag).selected, true);
    await tester.tap(find.byType(CloseButton).last);
    await tester.pumpAndSettle();
    scannerScroll.jumpTo(0);
    await tester.pumpAndSettle();

    // Scanner: Collection Analysis -> Fix Corrupted Numbers (uses real backend schema + affected + ids)
    await showScannerItem(find.text('Library Health & Number Fix'));
    await tester.tap(find.text('Library Health & Number Fix').first);
    await tester.pumpAndSettle();
    expect(find.text('Total Videos'), findsOneWidget);
    expect(find.text('Missing NFO'), findsOneWidget);
    expect(find.text('Corrupted Numbers'), findsOneWidget);
    await tester.scrollUntilVisible(
      find.text('Missing field: maker'),
      120,
      scrollable: find.descendant(
        of: find.byType(BottomSheet),
        matching: find.byType(Scrollable),
      ),
    );
    expect(find.text('Missing field: maker'), findsOneWidget);
    await tester.tap(find.text('Scan & Fix Corrupted Numbers'));
    await tester.pumpAndSettle();
    expect(find.text('ABC001-C -> ABC-001'), findsOneWidget);
    await tester.tap(find.text('Apply'));
    await tester.pumpAndSettle();
    expect(fixNumbersAppliedIds, [99]);

    // Scanner: Actress Aliases uses plural /api/actress-aliases
    await showScannerItem(find.text('Actress Aliases'));
    await tester.tap(find.text('Actress Aliases').first);
    await tester.pumpAndSettle();
    expect(aliasListRequested, true);
    expect(find.text('Saku'), findsOneWidget);
    await tester.tap(find.byIcon(Icons.close_rounded));
    await tester.pumpAndSettle();

    await tester.pumpWidget(
      ProviderScope(
        overrides: [
          localeProvider.overrideWith(() => _FixedLocaleNotifier('en')),
          apiClientProvider.overrideWithValue(mockApi),
        ],
        child: const MaterialApp(
          home: Scaffold(body: InsightsPage()),
        ),
      ),
    );
    await tester.pumpAndSettle();
    expect(find.text('Release Year Distribution'), findsOneWidget);
    await tester.scrollUntilVisible(
      find.text('HD (1)'),
      250,
      scrollable: find.byType(Scrollable).first,
    );
    expect(find.text('HD (1)'), findsOneWidget);

    await tester.pumpWidget(
      ProviderScope(
        overrides: [
          localeProvider.overrideWith(() => _FixedLocaleNotifier('en')),
          apiClientProvider.overrideWithValue(mockApi),
        ],
        child: const MaterialApp(
          home: Scaffold(body: SettingsPage()),
        ),
      ),
    );
    await tester.pumpAndSettle();
    expect(find.text('Appearance & General'), findsNWidgets(2));
    expect(find.text('Check Updates on Startup'), findsNothing);
    expect(fontScaleFor('xs'), lessThan(1.0));
    expect(fontScaleFor('xl'), greaterThan(1.0));

    // AI Settings section: presets, model quick-select, and connection test
    final aiSettingsTab = find.text('AI Services & Face Focus').first;
    await tester.ensureVisible(aiSettingsTab);
    await tester.tap(aiSettingsTab);
    await tester.pumpAndSettle();
    expect(find.text('DeepSeek'), findsOneWidget);
    await tester.ensureVisible(find.text('Fetch Models'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Fetch Models'));
    await tester.pumpAndSettle();
    expect(find.text('qwen-plus'), findsOneWidget);
    await tester.ensureVisible(find.text('qwen-plus'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('qwen-plus'));
    await tester.pumpAndSettle();
    await tester.ensureVisible(find.text('Test Translate'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Test Translate'));
    await tester.pumpAndSettle();
    expect(find.text('Connection succeeded: Test OK'), findsWidgets);

    // AI BackfillBar start button reads `indexed` (not 0 / 10) and stops cleanly
    final settingsScroll = find.descendant(
      of: find.byType(ListView).first,
      matching: find.byType(Scrollable),
    ).first;
    Future<void> tapSettingsAction(String label) async {
      final action = find.text(label);
      await tester.scrollUntilVisible(action, 250, scrollable: settingsScroll);
      await tester.pumpAndSettle();
      await tester.tap(action.first);
      await tester.pumpAndSettle();
    }

    await tapSettingsAction('Start Backfill');
    expect(similarBackfillStarted, true);
    expect(find.text('Running: 7 / 10'), findsOneWidget);
    await tapSettingsAction('Stop');
    expect(similarBackfillStarted, false);

    // Metatube Connect preserves unsaved drafts + Source Probe (Map response) + Pending Scrape Folder typing
    final sourcesTab = find.text('Search, Proxy & Sources').first;
    await tester.ensureVisible(sourcesTab);
    await tester.tap(sourcesTab);
    await tester.pumpAndSettle();
    final folderField = find.descendant(
      of: find.byWidgetPredicate(
        (widget) => widget is Semantics && widget.properties.label == 'Pending Scrape Folder',
      ),
      matching: find.byType(TextFormField),
    );
    await tester.ensureVisible(folderField);
    await tester.pumpAndSettle();
    await tester.enterText(folderField, '/storage/downloads');
    await tester.pump();
    expect(find.text('/storage/downloads'), findsOneWidget);
    await tapSettingsAction('Test Sources');
    expect(sourcesProbed, true);
    expect(find.textContaining('Site reachable · HTTP 200'), findsWidgets);
    await tapSettingsAction('Connect');
    expect(metatubeConnected, true);
    // Unsaved bar remains visible because Connect did not wipe other unsaved drafts
    expect(find.text('Unsaved changes'), findsOneWidget);

    // Dismiss any SnackBar covering the sticky bottom bar, then test Discard rollback
    ScaffoldMessenger.of(tester.element(find.byType(SettingsPage))).hideCurrentSnackBar();
    await tester.pumpAndSettle();
    await tester.tap(find.text('Discard'));
    await tester.pumpAndSettle();
    expect(find.text('Unsaved changes'), findsNothing);
  });

  testWidgets('Settings form labels stay above fields at large text sizes', (tester) async {
    tester.view.devicePixelRatio = 1;
    tester.view.physicalSize = const Size(320, 780);
    addTearDown(tester.view.resetDevicePixelRatio);
    addTearDown(tester.view.resetPhysicalSize);

    final strings = AppStrings('en');
    final api = ApiClient(
      port: 8765,
      token: '',
      httpClientAdapter: _MockAdapter((options) async {
        if (options.path == '/api/config') {
          return _jsonResponse({'data': {'scraper': {'folder_format': ''}}});
        }
        return _jsonResponse({});
      }),
    );
    await tester.pumpWidget(
      ProviderScope(
        overrides: [
          localeProvider.overrideWith(() => _FixedLocaleNotifier('en')),
          apiClientProvider.overrideWithValue(api),
        ],
        child: MaterialApp(
          theme: buildOpenAverTheme(AppThemeMode.dim),
          builder: (context, child) => MediaQuery(
            data: MediaQuery.of(context).copyWith(textScaler: TextScaler.linear(1.5)),
            child: child!,
          ),
          home: const SettingsPage(),
        ),
      ),
    );
    await tester.pumpAndSettle();

    final scrapingTab = find.widgetWithText(ChoiceChip, strings.secScraper);
    await tester.ensureVisible(scrapingTab);
    await tester.pumpAndSettle();
    await tester.tap(scrapingTab);
    await tester.pumpAndSettle();

    final label = find.text(strings.folderFormatTitle);
    final field = find.byType(TextFormField).first;
    final example = find.text(strings.folderFormatHelp);
    final labelRect = tester.getRect(label);
    final fieldRect = tester.getRect(field);
    expect(labelRect.left, fieldRect.left);
    expect(labelRect.bottom, lessThan(fieldRect.top));
    expect(tester.getTopLeft(example).dy, greaterThan(fieldRect.bottom));

    await tester.enterText(field, '{maker}');
    await tester.pumpAndSettle();
    expect(tester.getRect(label), labelRect);
    final fieldSemantics = tester.getSemantics(find.bySemanticsLabel(strings.folderFormatTitle));
    expect(fieldSemantics.value, '{maker}');
    expect(find.text(strings.saveSettings).hitTestable(), findsOneWidget);
    expect(tester.takeException(), isNull);

    final titleLength = find.text(strings.maxTitleLengthTitle);
    final filenameLength = find.text(strings.maxFilenameLengthTitle);
    expect(tester.getTopLeft(titleLength).dx, tester.getTopLeft(filenameLength).dx);
    expect(tester.getTopLeft(filenameLength).dy, greaterThan(tester.getBottomLeft(titleLength).dy));

    tester.view.physicalSize = const Size(800, 780);
    await tester.pumpAndSettle();
    expect(tester.getTopLeft(titleLength).dy, tester.getTopLeft(filenameLength).dy);
    expect(tester.getTopLeft(filenameLength).dx, greaterThan(tester.getTopLeft(titleLength).dx));
    expect(find.text('{maker}'), findsOneWidget);
    expect(tester.takeException(), isNull);
  });
}

class _FixedLocaleNotifier extends LocaleNotifier {
  _FixedLocaleNotifier(this._fixed);
  final String _fixed;

  @override
  String build() => _fixed;
}
