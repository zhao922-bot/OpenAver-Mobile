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
    if (path == '/api/gallery/stats') {
      return {
        'data': {'total': await count},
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
  await tester.tap(target);
  await tester.pumpAndSettle();
}

Future<void> _openTags(WidgetTester tester, _ScannerApi api) async {
  await _mount(tester, api);
  await _tap(tester, _strings.advancedMaintenance);
  await _tap(tester, _strings.batchTagSourceTitle);
}

void main() {
  final messenger =
      TestWidgetsFlutterBinding.ensureInitialized().defaultBinaryMessenger;
  setUp(() => messenger.setMockMethodCallHandler(_channel, (_) async => null));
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

  testWidgets(
    'catalog failure, malformed tags and empty tags block batch requests until retry',
    (tester) async {
      final api = _ScannerApi()
        ..catalog = {'success': false, 'error': 'Catalog unavailable'};
      await _openTags(tester, api);
      void expectBlocked() {
        expect(find.byType(ChoiceChip), findsNothing);
        expect(find.text(_strings.batchTagSourceRunBtn), findsNothing);
        expect(find.text(_strings.batchTagSourcePreviewBtn), findsNothing);
        expect(api.requests, isEmpty);
      }

      expect(find.textContaining('Catalog unavailable'), findsOneWidget);
      expectBlocked();
      api.catalog = {
        'success': true,
        'sources': {'tags': {}},
      };
      await _tap(tester, _strings.retry);
      expect(find.textContaining(_strings.invalidSourceList), findsOneWidget);
      expectBlocked();
      api.catalog = _catalog([]);
      await _tap(tester, _strings.retry);
      expect(find.text(_strings.noMetadataSources), findsOneWidget);
      expectBlocked();
      api.catalog = _catalog([
        {'id': 'AUTO', 'label': 'Auto'},
        {'id': ' ', 'label': 'Bad id'},
        {'id': 'extra', 'label': ' '},
        {'id': 'fc-javten', 'label': 'FC2-javten'},
        {'id': 'fc-javten', 'label': 'FC2-javten'},
        {'id': 'javlibrary', 'label': 'JavLibrary'},
      ]);
      await _tap(tester, _strings.retry);
      expect(api.reads, [
        '/api/gallery/stats',
        ...List.filled(4, _catalogPath),
      ]);
      expect(find.byType(ChoiceChip), findsNWidgets(2));
      expect(find.text('FC2-javten'), findsOneWidget);
      expect(find.text('JavLibrary'), findsOneWidget);
      expect(
        tester.widget<ChoiceChip>(find.byType(ChoiceChip).first).selected,
        isTrue,
      );
      await tester.tap(find.byType(CloseButton));
      await tester.pumpAndSettle();
      api.catalog = _catalog([]);
      await _tap(tester, _strings.batchTagSourceTitle);
      expectBlocked();
      expect(find.text(_strings.noMetadataSources), findsOneWidget);
    },
  );

  testWidgets(
    'dismissing a loading picker isolates late responses from the next picker',
    (tester) async {
      final pending = Completer<Map<String, dynamic>>();
      final api = _ScannerApi()..catalog = pending.future;
      await _mount(tester, api);
      await _tap(tester, _strings.advancedMaintenance);
      await tester.tap(find.text(_strings.batchTagSourceTitle));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 500));
      expect(find.byType(LinearProgressIndicator), findsOneWidget);
      await tester.tap(find.byType(CloseButton));
      await tester.pumpAndSettle();
      api.catalog = _catalog([
        {'id': 'jable', 'label': 'Jable'},
      ]);
      await _tap(tester, _strings.batchTagSourceTitle);
      pending.completeError(StateError('late failure'));
      await tester.pumpAndSettle();
      expect(find.text('Jable'), findsOneWidget);
      expect(find.textContaining('late failure'), findsNothing);
      expect(api.requests, isEmpty);
    },
  );

  testWidgets(
    'a rapid second submission cannot pop the scanner or start another task',
    (tester) async {
      final api = _ScannerApi()
        ..events = [
          {
            'type': 'done',
            'summary': {'success': 0, 'failed': 0, 'skipped': 2, 'total': 2},
          },
        ];
      await _openTags(tester, api);
      final action = find.widgetWithText(
        FilledButton,
        _strings.batchTagSourceRunBtn,
      );
      final submit = tester.widget<FilledButton>(action).onPressed!;
      await tester.tap(action);
      submit();
      await tester.pumpAndSettle();
      expect(find.byType(ScannerPage), findsOneWidget);
      expect(api.requests, hasLength(1));
      expect(TaskCenter.forApi(api).jobs.single.status, TaskStatus.succeeded);
    },
  );

  for (final preview in [false, true]) {
    final path = '/api/gallery/tag-source-${preview ? 'preview' : 'update'}';
    testWidgets(
      '$path keeps failed numbers through a MetaTube outage and rechecks before each retry',
      (tester) async {
        const source = 'metatube:example';
        final available = _catalog([
          {'id': source, 'label': 'MetaTube Example'},
        ]);
        final api = _ScannerApi()
          ..catalog = available
          ..events = [
            {
              'type': 'done',
              if (!preview) 'message': '1 succeeded, 1 failed, 1 skipped',
              'summary': {
                'total': 2,
                // Old update summaries included skipped items in success.
                'success': preview ? 0 : 1,
                'skipped': 1,
                'failed': 1,
                'failed_items': [
                  {'number': 'A-01', 'error': 'Timed out'},
                ],
              },
            },
          ];
        await _openTags(tester, api);
        await _tap(
          tester,
          preview
              ? _strings.batchTagSourcePreviewBtn
              : _strings.batchTagSourceRunBtn,
        );
        final center = TaskCenter.forApi(api);
        final job = center.jobs.single;
        expect(job.status, TaskStatus.failed);
        expect(find.text(_strings.taskFailed), findsOneWidget);
        expect(find.textContaining('1 succeeded'), findsNothing);
        expect(find.text('100%'), findsNothing);

        final pending = Completer<Map<String, dynamic>>();
        api.catalog = pending.future;
        final retry = job.retry();
        expect(job.canRetry, isFalse);
        await job.retry();
        expect(api.reads.where((p) => p == _catalogPath), hasLength(2));
        expect(api.requests, hasLength(1));
        pending.complete(
          _catalog([
            {'id': 'jable', 'label': 'MetaTube Example'},
          ]),
        );
        await retry;
        await tester.pumpAndSettle();
        expect(
          find.textContaining(_strings.metatubeUnavailable),
          findsOneWidget,
        );
        expect(center.jobs.single, same(job));
        expect(job.failureExamples.single, contains('A-01'));
        expect(job.canRetry, isTrue);

        api.catalog = {'success': false, 'error': 'Catalog offline'};
        await job.retry();
        await tester.pumpAndSettle();
        expect(center.jobs.single, same(job));
        expect(api.requests, hasLength(1));
        expect(job.canRetry, isTrue);

        api.catalog = available;
        api.events = [
          {'type': 'error', 'message': 'MetaTube unavailable'},
        ];
        await job.retry();
        await tester.pumpAndSettle();
        final rejected = center.jobs.first;
        expect(rejected.status, TaskStatus.failed);
        expect(rejected.canRetry, isTrue);
        api.events = []; // Transport closed before any terminal event.
        await rejected.retry();
        await tester.pumpAndSettle();
        final interrupted = center.jobs.first;
        expect(interrupted.status, TaskStatus.interrupted);
        expect(interrupted.canRetry, isTrue);
        api.events = [
          {
            'type': 'done',
            'summary': {'total': 1, 'success': 1, 'failed': 0},
          },
        ];
        await interrupted.retry();
        await tester.pumpAndSettle();
        expect(api.reads.where((p) => p == _catalogPath), hasLength(6));
        expect(api.requests, hasLength(4));
        for (final request in api.requests.skip(1)) {
          expect(request.$1, path);
          expect(request.$2, {'source': source, 'numbers': 'A-01'});
        }
        expect(center.jobs.first.status, TaskStatus.succeeded);
      },
    );

    testWidgets(
      '$path reports all failures and limits retries to failed numbers',
      (tester) async {
        final api = _ScannerApi()
          ..events = [
            {'type': 'progress', 'current': 1, 'total': 2},
            {
              'type': 'done',
              'summary': {
                'total': 2,
                if (!preview) 'success': 0,
                'failed': 2,
                'failed_items': [
                  {'number': 'A-01', 'error': 'Lookup failed'},
                  {'number': 'B-02', 'error': 'Timed out'},
                ],
              },
            },
          ];
        await _openTags(tester, api);
        await _tap(tester, 'Jable');
        await _tap(
          tester,
          preview
              ? _strings.batchTagSourcePreviewBtn
              : _strings.batchTagSourceRunBtn,
        );
        expect(api.requests.single.$1, path);
        expect(api.requests.single.$2, {'source': 'jable'});
        final job = TaskCenter.forApi(api).jobs.single;
        expect(job.subject, 'Jable');
        expect(job.status, TaskStatus.failed);
        expect(job.failureCount, 2);
        expect(job.canRetry, isTrue);
        expect(find.text(_strings.taskFailed), findsOneWidget);
        expect(find.text('100%'), findsNothing);
        api.events = [
          {
            'type': 'done',
            'summary': {'success': 1, 'failed': 1, 'total': 2},
          },
        ];
        await job.retry();
        await tester.pumpAndSettle();
        expect(api.requests.last.$2, {
          'source': 'jable',
          'numbers': 'A-01,B-02',
        });
        final mixed = TaskCenter.forApi(api).jobs.first;
        expect(mixed.status, TaskStatus.succeeded);
        expect(mixed.failureCount, 1);
        expect(
          find.text(_strings.taskCenterCompletedWithFailures),
          findsOneWidget,
        );
      },
    );
  }

  testWidgets(
    'cancelled preview retains its status even when every attempted item failed',
    (tester) async {
      final api = _ScannerApi()
        ..events = [
          {
            'type': 'done',
            'summary': {
              'total': 1,
              'cancelled': true,
              'success': 0,
              'failed': 1,
            },
          },
        ];
      await _openTags(tester, api);
      await _tap(tester, _strings.batchTagSourcePreviewBtn);
      expect(api.requests.single.$2, {'source': 'custom:test'});
      expect(TaskCenter.forApi(api).jobs.single.status, TaskStatus.cancelled);
      expect(find.text(_strings.taskCancelled), findsOneWidget);
    },
  );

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
