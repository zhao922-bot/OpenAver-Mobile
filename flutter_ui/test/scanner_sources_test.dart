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
import 'package:flutter_ui/features/task_center/task_center.dart';

final _strings = AppStrings('en');
const _catalogPath = '/api/gallery/backfill-elements/sources';
const _channel = MethodChannel('dev.openaver.mobile/bridge');

Map<String, dynamic> _catalog(List<Object?> tags) => {
  'success': true,
  'sources': {
    'cover': [
      {'id': 'javbus', 'label': 'JavBus'},
    ],
    'plot': [],
    'samples': [
      {'id': 'javdb', 'label': 'JavDB'},
    ],
    'tags': tags,
  },
};

class _ScannerApi extends ApiClient {
  _ScannerApi() : super(port: 8765, token: 'test');

  final reads = <String>[];
  FutureOr<int> count = 2;
  bool? configured;
  final saves = <Object?>[];

  @override
  Future<Map<String, dynamic>> putJson(String path, {Object? data}) async {
    expect(path, '/api/config/first-library-folder');
    saves.add(data);
    configured = true;
    return {'success': true};
  }
  final requests = <(String, Map<String, dynamic>?)>[];
  FutureOr<Map<String, dynamic>> catalog = _catalog([
    {'id': 'custom:test', 'label': 'Custom'},
    {'id': 'jable', 'label': 'Jable'},
  ]);
  List<Map<String, dynamic>> events = [];

  @override
  Future<Map<String, dynamic>> getJson(
    String path, {
    Map<String, dynamic>? queryParameters,
    CancelToken? cancelToken,
  }) async {
    reads.add(path);
    if (path == _catalogPath) return catalog;
    if (path == '/api/gallery/browse-dir') {
      return {'current_path': '/storage/Example', 'entries': []};
    }
    if (path == '/api/gallery/stats') {
      return {
        'data': {'total': await count, 'has_directories': ?configured},
      };
    }
    throw StateError('Unexpected request $path');
  }

  @override
  Stream<SseEvent> streamSse(
    String path, {
    String method = 'GET',
    Map<String, dynamic>? queryParameters,
    Object? data,
    CancelToken? cancelToken,
  }) {
    requests.add((path, queryParameters));
    return Stream.fromIterable(events.map(SseEvent.new));
  }
}

Future<void> _mount(WidgetTester tester, _ScannerApi api) async {
  tester.view.devicePixelRatio = 1;
  tester.view.physicalSize = const Size(600, 1050);
  addTearDown(tester.view.resetDevicePixelRatio);
  addTearDown(tester.view.resetPhysicalSize);
  await tester.pumpWidget(
    ProviderScope(
      overrides: [
        apiClientProvider.overrideWithValue(api),
        stringsProvider.overrideWithValue(_strings),
      ],
      child: const MaterialApp(home: ScannerPage()),
    ),
  );
  await tester.pumpAndSettle();
}

Future<void> _tap(WidgetTester tester, String label) async {
  final target = find.text(label).last;
  await tester.ensureVisible(target);
  // A longer maintenance list may scroll the tile back into view on the next frame.
  await tester.pumpAndSettle();
  await tester.tap(target);
  await tester.pumpAndSettle();
}

void main() {
  final messenger =
      TestWidgetsFlutterBinding.ensureInitialized().defaultBinaryMessenger;
  setUp(() => messenger.setMockMethodCallHandler(_channel, (_) async => null));

  testWidgets('empty setup handles missing permission, cancel and a single folder save', (tester) async {
    final api = _ScannerApi()..configured = false;
    var granted = false;
    var prompted = 0;
    messenger.setMockMethodCallHandler(_channel, (call) async {
      if (call.method == 'hasStorageAccess') return granted;
      if (call.method == 'openStoragePermission') prompted++;
      return false;
    });
    await _mount(tester, api);
    await _tap(tester, 'Choose library folder');
    expect(prompted, 1);
    expect(api.reads, ['/api/gallery/stats']);
    granted = true;
    await _tap(tester, 'Choose library folder');
    await tester.tap(find.byIcon(Icons.close_rounded).last);
    await tester.pumpAndSettle();
    expect(api.saves, isEmpty);
    await _tap(tester, 'Choose library folder');
    await _tap(tester, _strings.selectCurrentFolder);
    expect(api.saves, [{'path': '/storage/Example'}]);
    expect(find.text('Scan now'), findsOneWidget);
    expect(api.requests, isEmpty);
    await _tap(tester, _strings.cancel);
    expect(find.text(_strings.scanLibrary), findsOneWidget);
    expect(api.requests, isEmpty);
  });

  tearDown(() => messenger.setMockMethodCallHandler(_channel, null));

  testWidgets(
    'download imports refresh the count once when the library becomes visible',
    (tester) async {
      final api = _ScannerApi();
      final enabled = ValueNotifier(true);
      addTearDown(enabled.dispose);
      await tester.pumpWidget(
        ProviderScope(
          overrides: [
            apiClientProvider.overrideWithValue(api),
            stringsProvider.overrideWithValue(_strings),
          ],
          child: MaterialApp(
            home: ValueListenableBuilder<bool>(
              valueListenable: enabled,
              builder: (_, active, child) =>
                  TickerMode(enabled: active, child: child!),
              child: const ScannerPage(),
            ),
          ),
        ),
      );
      await tester.pumpAndSettle();
      final scope = ProviderScope.containerOf(
        tester.element(find.byType(ScannerPage)),
        listen: false,
      );
      final revision = scope.read(libraryRevisionProvider.notifier);
      expect(find.text(_strings.libraryTotalHeader(2)), findsOneWidget);
      enabled.value = false;
      await tester.pumpAndSettle();
      for (final count in [3, 4]) {
        api.count = count;
        revision.bump();
        await tester.pumpAndSettle();
      }
      expect(api.reads, ['/api/gallery/stats']);
      enabled.value = true;
      await tester.pumpAndSettle();
      expect(find.text(_strings.libraryTotalHeader(4)), findsOneWidget);
      expect(api.reads, List.filled(2, '/api/gallery/stats'));
      enabled.value = false;
      await tester.pumpAndSettle();
      enabled.value = true;
      await tester.pumpAndSettle();
      expect(api.reads, hasLength(2));
    },
  );

  testWidgets('a slow previous library count cannot undo a new import', (
    tester,
  ) async {
    final api = _ScannerApi();
    final slow = Completer<int>();
    api.count = slow.future;
    await _mount(tester, api);
    final scope = ProviderScope.containerOf(
      tester.element(find.byType(ScannerPage)),
      listen: false,
    );
    api.count = 3;
    scope.read(libraryRevisionProvider.notifier).bump();
    await tester.pumpAndSettle();
    expect(find.text(_strings.libraryTotalHeader(3)), findsOneWidget);
    slow.complete(2);
    await tester.pumpAndSettle();
    expect(find.text(_strings.libraryTotalHeader(3)), findsOneWidget);
    expect(api.reads, hasLength(2));
  });

  testWidgets('tag source selection belongs to Metadata Backfill only', (
    tester,
  ) async {
    final api = _ScannerApi();
    await _mount(tester, api);
    await _tap(tester, _strings.advancedMaintenance);
    await tester.ensureVisible(find.text(_strings.renameNormalize).first);
    await tester.pumpAndSettle();
    expect(find.text('Batch Fetch / Replace Tags'), findsNothing);
    expect(find.text(_strings.tagBlacklist), findsOneWidget);
    expect(api.reads, isNot(contains(_catalogPath)));
    await tester.scrollUntilVisible(
      find.text(_strings.metadataBackfill),
      -300,
      scrollable: find.byType(Scrollable).first,
    );
    await tester.pumpAndSettle();
    await _tap(tester, _strings.metadataBackfill);
    await tester.tap(find.byKey(const ValueKey('tags')));
    await tester.pumpAndSettle();
    await _tap(tester, 'Jable');
    await _tap(tester, _strings.runMetadataBackfill);
    expect(api.requests.single.$1, '/api/gallery/backfill-elements');
    expect(TaskCenter.forApi(api).jobs.single.kind, TaskKind.metadataBackfill);
  });

  testWidgets('metadata can retry an invalid source catalog without submitting', (
    tester,
  ) async {
    final api = _ScannerApi()..catalog = {'success': false, 'error': 'Offline'};
    await _mount(tester, api);
    await _tap(tester, _strings.metadataBackfill);
    expect(find.textContaining('Offline'), findsOneWidget);
    expect(find.byKey(const ValueKey('tags')), findsNothing);
    api.catalog = _catalog([
      {'id': 'jable', 'label': 'Jable'},
      {'id': 'auto', 'label': 'Invalid source'},
    ]);
    await _tap(tester, _strings.retry);
    await tester.tap(find.byKey(const ValueKey('tags')));
    await tester.pumpAndSettle();
    expect(find.text('Jable'), findsOneWidget);
    expect(find.text('Invalid source'), findsNothing);
    expect(api.requests, isEmpty);
  });

  for (final evidence in ['both', 'summary', 'event']) {
    testWidgets(
      'partial samples count as one update and remain retryable ($evidence)',
      (tester) async {
        final api = _ScannerApi()
          ..events = [
            {'type': 'progress', 'current': 0, 'total': 1},
            if (evidence != 'summary')
              {
                'type': 'result-item',
                'element': 'samples',
                'success': false,
                'partial': true,
                'current': 1,
                'total': 1,
                'error': 'Missing image',
              },
            {
              'type': 'done',
              'message': 'Done',
              'summary': {
                'total': 1,
                'success': 0,
                'failed': 1,
                'skipped': 0,
                if (evidence != 'event')
                  'fields_filled': {'samples': 1, 'tags': 0},
                'failed_items': [
                  {
                    'number': 'A-01',
                    'element': 'samples',
                    'source': 'javdb',
                    'error': 'Missing image',
                  },
                ],
              },
            },
          ];
        await _mount(tester, api);
        await _tap(tester, _strings.metadataBackfill);
        await tester.tap(find.byKey(const ValueKey('samples')));
        await tester.pumpAndSettle();
        await _tap(tester, 'JavDB');
        await _tap(tester, _strings.runMetadataBackfill);
        final job = TaskCenter.forApi(api).jobs.single;
        expect(job.status, TaskStatus.succeeded);
        expect(job.message, _strings.rescrapeSummary(1, 1, 0));
        expect(job.failureCount, 1);
        expect(job.failureExamples.single, contains('Missing image'));
        expect(job.canRetry, isTrue);
        expect(find.text('100%'), findsOneWidget);
        expect(find.text('⚠ ${job.message}'), findsOneWidget);
      },
    );
  }
}
