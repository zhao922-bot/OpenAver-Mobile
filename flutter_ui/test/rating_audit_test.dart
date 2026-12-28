import 'dart:async';

import 'package:dio/dio.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:flutter_ui/core/api_client.dart';
import 'package:flutter_ui/core/app_providers.dart';
import 'package:flutter_ui/core/l10n.dart';
import 'package:flutter_ui/features/scanner/scanner_page.dart';

class _AuditApi extends ApiClient {
  _AuditApi() : super(port: 8765, token: '');

  final requests = <(String, String, CancelToken)>[];
  final streams = <StreamController<SseEvent>>[];
  int overLimit = 0, uncertain = 0;

  @override
  Future<Map<String, dynamic>> getJson(
    String path, {
    Map<String, dynamic>? queryParameters,
    CancelToken? cancelToken,
  }) async {
    expect(path, '/api/gallery/stats');
    return {
      'data': {'total': 5},
    };
  }

  @override
  Stream<SseEvent> streamSse(
    String path, {
    String method = 'GET',
    Map<String, dynamic>? queryParameters,
    Object? data,
    CancelToken? cancelToken,
  }) {
    expect(data, isNull);
    expect(queryParameters, isNull);
    overLimit = uncertain = 0;
    requests.add((method, path, cancelToken!));
    final stream = StreamController<SseEvent>();
    streams.add(stream);
    return stream.stream;
  }

  void emit(String type, {int folders = 1, List<Map> items = const []}) {
    overLimit += items.where((row) => row['kind'] == 'over_limit').length;
    uncertain += items.where((row) => row['kind'] == 'uncertain').length;
    streams.last.add(
      SseEvent({
        'type': type,
        'folders': folders,
        'checked': folders * 5,
        'over_limit': overLimit,
        'uncertain': uncertain,
        'skipped': 1,
        'items': items,
      }),
    );
  }
}

Future<_AuditApi> _open(WidgetTester tester, {String locale = 'en'}) async {
  final api = _AuditApi();
  tester.view.devicePixelRatio = 1;
  tester.view.physicalSize = const Size(390, 750);
  addTearDown(tester.view.resetDevicePixelRatio);
  addTearDown(tester.view.resetPhysicalSize);
  await tester.pumpWidget(
    ProviderScope(
      overrides: [
        apiClientProvider.overrideWithValue(api),
        stringsProvider.overrideWithValue(AppStrings(locale)),
      ],
      child: const MaterialApp(home: ScannerPage()),
    ),
  );
  await tester.pumpAndSettle();
  final entry = find.byKey(const Key('check-nfo-ratings'));
  expect(entry, findsOneWidget);
  await tester.ensureVisible(entry);
  await tester.tap(entry);
  await tester.pumpAndSettle();
  expect(api.requests, isEmpty);
  return api;
}

Future<void> _run(WidgetTester tester) async {
  await tester.tap(find.byKey(const Key('rating-audit-run')));
  await tester.pump();
}

void main() {
  const channel = MethodChannel('dev.openaver.mobile/bridge');
  final messenger =
      TestWidgetsFlutterBinding.ensureInitialized().defaultBinaryMessenger;
  setUp(() => messenger.setMockMethodCallHandler(channel, (_) async => null));
  tearDown(() => messenger.setMockMethodCallHandler(channel, null));

  testWidgets(
    'manual local check keeps certain and uncertain findings separate',
    (tester) async {
      final api = await _open(tester);
      await _run(tester);
      expect(api.requests.single.$1, 'POST');
      expect(api.requests.single.$2, '/api/gallery/rating-audit');
      api.emit(
        'progress',
        items: [
          {
            'kind': 'over_limit',
            'source': 'unknown',
            'rating': '15.4',
            'path': 'media/entry.nfo',
          },
        ],
      );
      await tester.pump();
      expect(find.text('media/entry.nfo'), findsOneWidget);
      api.emit(
        'done',
        items: [
          {
            'kind': 'uncertain',
            'source': 'javlibrary_site',
            'rating': '8.8',
            'path': 'media/review.nfo',
          },
        ],
      );
      await api.streams.single.close();
      await tester.pumpAndSettle();
      expect(find.textContaining('15.4'), findsOneWidget);
      expect(find.text('media/review.nfo'), findsNothing);
      await tester.tap(find.byKey(const Key('rating-audit-uncertain')));
      await tester.pumpAndSettle();
      expect(find.text('media/review.nfo'), findsOneWidget);
      expect(find.text('media/entry.nfo'), findsNothing);
      expect(find.textContaining('score alone'), findsOneWidget);
      expect(find.textContaining('8.8'), findsOneWidget);
      expect(api.requests, hasLength(1));
    },
  );

  testWidgets('stop, restart and back all dispose the active stream', (
    tester,
  ) async {
    final api = await _open(tester, locale: 'zh-CN');
    await _run(tester);
    await tester.tap(find.byKey(const Key('rating-audit-stop')));
    await tester.pumpAndSettle();
    expect(api.requests.single.$3.isCancelled, isTrue);
    expect(api.streams.single.hasListener, isFalse);
    expect(find.text('已停止'), findsOneWidget);
    await _run(tester);
    expect(api.requests, hasLength(2));
    expect(api.requests.last.$3.isCancelled, isFalse);
    await tester.pageBack();
    await tester.pumpAndSettle();
    expect(api.requests.last.$3.isCancelled, isTrue);
    expect(api.streams.last.hasListener, isFalse);
  });

  testWidgets(
    'empty folders and interrupted checks never show a clean result',
    (tester) async {
      final api = await _open(tester, locale: 'zh-CN');
      tester.view.physicalSize = const Size(320, 550);
      await _run(tester);
      api.emit('done', folders: 0);
      await api.streams.last.close();
      await tester.pumpAndSettle();
      expect(find.textContaining('没有可读取的本地片库目录'), findsOneWidget);
      await _run(tester);
      await api.streams.last.close();
      await tester.pumpAndSettle();
      expect(
        find.text(AppStrings('zh-CN').taskStreamInterrupted),
        findsOneWidget,
      );
      expect(tester.takeException(), isNull);
    },
  );

  testWidgets('missing data batches are reported as incomplete', (
    tester,
  ) async {
    final api = await _open(tester);
    await _run(tester);
    api.overLimit = 1;
    api.emit('done');
    await api.streams.last.close();
    await tester.pumpAndSettle();
    expect(find.text(AppStrings('en').taskStreamInterrupted), findsOneWidget);
    await _run(tester);
    api.emit(
      'done',
      items: [
        {
          'kind': 'uncertain',
          'source': 'javlibrary',
          'rating': '9.1',
          'path': 'media/only.nfo',
        },
      ],
    );
    await api.streams.last.close();
    await tester.pumpAndSettle();
    expect(find.text('media/only.nfo'), findsOneWidget);
    expect(find.textContaining('9.1'), findsOneWidget);
    expect(find.text(AppStrings('en').taskStreamInterrupted), findsNothing);
  });
}
