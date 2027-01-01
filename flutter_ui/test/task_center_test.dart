import 'dart:async';

import 'package:dio/dio.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:flutter_ui/core/api_client.dart';
import 'package:flutter_ui/core/app_providers.dart';
import 'package:flutter_ui/core/l10n.dart';
import 'package:flutter_ui/core/native_bridge.dart';
import 'package:flutter_ui/features/scanner/scanner_page.dart';
import 'package:flutter_ui/features/scanner/title_review.dart';
import 'package:flutter_ui/features/settings/ai_backfill_bar.dart';
import 'package:flutter_ui/features/task_center/task_center.dart';
import 'package:flutter_ui/features/task_center/task_center_page.dart';
import 'package:flutter_ui/main.dart';

const _channel = MethodChannel('dev.openaver.mobile/bridge');
const _similarStatus = '/api/ai/similar/status';
const _similarStart = '/api/ai/similar/index';
const _similarStop = '/api/ai/similar/index/stop';
final _strings = AppStrings('en');

class _FakeApi extends ApiClient {
  _FakeApi() : super(port: 8765, token: 'test');

  final reads = <String, int>{};
  final posts = <String>[];
  final titleSaves = <Object?>[];
  int plotCount = 0;
  List<String> reviewNumbers = [];
  List<String> shortNumbers = [];
  List<String> blockedTitles = [];
  List<String> numberOnlyTitles = [];
  int titleCount = 3;
  bool titlePreviewInvalid = false;
  List<Map<String, dynamic>> pendingPlots = [];
  final streamRequests = <(String, Object?)>[];
  Map<String, dynamic> sourceCatalog = {
    'success': false,
    'error': 'Catalog unavailable',
  };
  final streams =
      <(String, Map<String, dynamic>?, StreamController<SseEvent>)>[];
  Completer<void>? delaySimilarStatus;
  Map<String, dynamic> similar = {'running': false};

  @override
  Future<Map<String, dynamic>> getJson(
    String path, {
    Map<String, dynamic>? queryParameters,
    CancelToken? cancelToken,
  }) async {
    reads.update(path, (value) => value + 1, ifAbsent: () => 1);
    if (path == '/api/gallery/title-translation-preview') {
      return {'success': true, 'data': {
        'review_numbers': reviewNumbers, 'review_count': reviewNumbers.length,
        'untranslated_titles': titleCount,
        'number_only_numbers': numberOnlyTitles,
        'number_only_titles': numberOnlyTitles.length,
        'blocked_numbers': blockedTitles,
        'blocked_titles': blockedTitles.length,
        if (!titlePreviewInvalid) 'scope_id': 'titles-$titleCount',
        'matched_titles': 4, 'empty_titles': 2, 'multipart_titles': titleCount > 0 ? 1 : 0,
      }};
    }
    if (path == '/api/gallery/plot-translation-preview') {
      return {'success': true, 'data': {
        'review_numbers': reviewNumbers, 'review_count': reviewNumbers.length,
        'short_plot_numbers': shortNumbers,
        'untranslated_plots': plotCount, 'scope_id': 'preview-$plotCount',
        'protected_plots': 2, 'empty_plots': 1, 'unavailable_nfos': 2, 'other_plots': 3,
        'pending_plot_translations': pendingPlots,
      }};
    }
    if (path == '/api/gallery/missing-check') {
      return {'success': true, 'data': {'pending_plot_translations': pendingPlots}};
    }
    if (path == '/api/gallery/backfill-elements/sources') return sourceCatalog;
    if (path == _similarStatus) {
      await delaySimilarStatus?.future;
      return similar;
    }
    if (path.startsWith('/api/ai/')) return {'running': false};
    if (path == '/api/search/favorite-files') return {'files': []};
    return {
      'success': true,
      'data': <String, dynamic>{},
      'videos': <dynamic>[],
      'total': 0,
    };
  }

  @override
  Future<List<dynamic>> getJsonList(
    String path, {
    Map<String, dynamic>? queryParameters,
  }) async => [];

  @override
  Future<Map<String, dynamic>> postJson(
    String path, {
    Object? data,
    Map<String, dynamic>? queryParameters,
    CancelToken? cancelToken,
  }) async {
    posts.add(path);
    if (path == '/api/gallery/title-review') {
      titleSaves.add(data);
      return {'success': true};
    }
    if (path == _similarStart) similar = {...similar, 'running': true};
    return {'ok': true};
  }

  @override
  Stream<SseEvent> streamSse(
    String path, {
    String method = 'GET',
    Map<String, dynamic>? queryParameters,
    Object? data,
    CancelToken? cancelToken,
  }) {
    final events = StreamController<SseEvent>();
    streams.add((path, queryParameters, events));
    streamRequests.add((method, data));
    unawaited(
      cancelToken?.whenCancel.then((error) {
        if (!events.isClosed) {
          events.addError(error);
          unawaited(events.close());
        }
      }),
    );
    return events.stream;
  }
}

Widget _scope(_FakeApi api, Widget child) => ProviderScope(
  overrides: [apiClientProvider.overrideWithValue(api)],
  child: child,
);

void _finish(StreamController<SseEvent> events, Map<String, dynamic> data) {
  events.add(SseEvent(data));
  unawaited(events.close());
}

void main() {
  final messenger =
      TestWidgetsFlutterBinding.ensureInitialized().defaultBinaryMessenger;
  late List<MethodCall> bridgeCalls;
  late bool pendingTaskCenter;
  late bool runtimeReady;

  Map<String, dynamic> bootstrap() => {'ready': runtimeReady, 'uiLocale': 'en'};

  setUp(() {
    bridgeCalls = [];
    pendingTaskCenter = false;
    runtimeReady = true;
    messenger.setMockMethodCallHandler(_channel, (call) async {
      bridgeCalls.add(call);
      if (call.method == 'getBootstrapInfo') return bootstrap();
      if (call.method == 'consumeTaskCenterRequest') {
        final pending = pendingTaskCenter;
        pendingTaskCenter = false;
        return pending;
      }
      return null;
    });
  });

  tearDown(() => messenger.setMockMethodCallHandler(_channel, null));

  Future<void> nativeEvent(String method, [Object? args]) async {
    await messenger.handlePlatformMessage(
      _channel.name,
      const StandardMethodCodec().encodeMethodCall(MethodCall(method, args)),
      (_) {},
    );
  }

  for (final type in ['title', 'plot']) {
    testWidgets('flags possible old declines without starting a $type task', (tester) async {
      final api = _FakeApi()
        ..plotCount = 0
        ..titleCount = 0
        ..reviewNumbers = ['SYN-455'];
      await tester.pumpWidget(ProviderScope(
        overrides: [
          apiClientProvider.overrideWithValue(api),
          stringsProvider.overrideWithValue(_strings),
        ],
        child: const MaterialApp(home: ScannerPage()),
      ));
      await tester.pumpAndSettle();
      final tile = find.byKey(Key('open-library-$type-translation'));
      await tester.ensureVisible(tile);
      await tester.tap(tile);
      await tester.pumpAndSettle();
      expect(find.byKey(const Key('translation-review')), findsOneWidget);
      expect(find.textContaining('SYN-455'), findsOneWidget);
      expect(api.streams, isEmpty);
      await tester.tap(find.text(_strings.close));
      await tester.pumpAndSettle();
      expect(api.posts, isEmpty);
    });
  }

  testWidgets('short plot hints expand locally without altering the pending selection', (tester) async {
    final api = _FakeApi()
      ..plotCount = 7
      ..reviewNumbers = ['SYN-455']
      ..shortNumbers = ['SYN-661', 'SYN-662'];
    tester.view.devicePixelRatio = 1;
    tester.view.physicalSize = const Size(360, 720);
    addTearDown(tester.view.resetDevicePixelRatio);
    addTearDown(tester.view.resetPhysicalSize);
    await tester.pumpWidget(ProviderScope(
      overrides: [
        apiClientProvider.overrideWithValue(api),
        stringsProvider.overrideWithValue(_strings),
      ],
      child: const MaterialApp(home: ScannerPage()),
    ));
    await tester.pumpAndSettle();
    final tile = find.byKey(const Key('open-library-plot-translation'));
    await tester.ensureVisible(tile);
    await tester.tap(tile);
    await tester.pumpAndSettle();
    expect(find.textContaining('SYN-661'), findsNothing);
    expect(tester.getSize(find.byKey(const Key('translation-review'))).height, lessThan(146));
    final disclosure = find.byKey(const Key('short-plot-hint'));
    await tester.ensureVisible(disclosure);
    await tester.tap(disclosure);
    await tester.pumpAndSettle();
    expect(find.textContaining('SYN-661'), findsOneWidget);
    expect(find.text(_strings.translateAllPlots(7)), findsOneWidget);
    expect(tester.takeException(), isNull);
    expect(api.streams, isEmpty);
    expect(api.posts, isEmpty);
  });

  testWidgets('cold and warm task taps select Tasks in both layouts', (
    tester,
  ) async {
    final api = _FakeApi();
    runtimeReady = false;
    pendingTaskCenter = true;
    tester.view.devicePixelRatio = 1;
    tester.view.physicalSize = const Size(360, 720);
    addTearDown(tester.view.resetDevicePixelRatio);
    addTearDown(tester.view.resetPhysicalSize);

    await tester.pumpWidget(_scope(api, const OpenAverApp()));
    await tester.pump();
    expect(find.text(_strings.startingServer), findsOneWidget);
    runtimeReady = true;
    await nativeEvent('onRuntimeReady', bootstrap());
    await tester.pumpAndSettle();
    expect(find.byType(NavigationBar), findsOneWidget);
    expect(find.text(_strings.taskCenterTitle), findsOneWidget);

    final scannerTab = find.widgetWithIcon(
      NavigationDestination,
      Icons.radar_rounded,
    );
    await tester.tap(scannerTab);
    await tester.pumpAndSettle();
    await tester.tap(
      find.widgetWithIcon(NavigationDestination, Icons.task_alt_rounded),
    );
    await tester.pumpAndSettle();
    expect(find.text(_strings.taskCenterTitle), findsOneWidget);
    await tester.tap(scannerTab);
    await tester.pumpAndSettle();
    await tester.tap(find.text(_strings.scanLibrary));
    await tester.pump();
    final stream = api.streams.single.$3;
    stream.add(const SseEvent({'type': 'progress', 'current': 1, 'total': 4}));
    stream.add(
      const SseEvent({
        'type': 'log',
        'level': 'warn',
        'message': 'Could not read a file',
      }),
    );
    await tester.pump();
    expect(find.text('25%'), findsOneWidget);

    tester.view.physicalSize = const Size(1100, 720);
    await tester.pump();
    expect(find.byType(NavigationRail), findsOneWidget);
    expect(find.text('25%'), findsOneWidget);

    final navigator = tester.state<NavigatorState>(find.byType(Navigator));
    unawaited(
      navigator.push<void>(
        MaterialPageRoute(
          builder: (_) => const Scaffold(body: Text('Open detail')),
        ),
      ),
    );
    await tester.pumpAndSettle();
    pendingTaskCenter = true;
    await nativeEvent('taskCenterRequested');
    await tester.pumpAndSettle();
    expect(find.text('Open detail'), findsNothing);
    expect(find.text(_strings.taskCenterProgress(1, 4)), findsOneWidget);
    expect(find.text(_strings.taskCenterScan), findsOneWidget);
    expect(find.text(_strings.taskCenterWarningCount(1)), findsOneWidget);
    expect(TaskCenter.forApi(api).jobs.single.warningExamples, [
      'Could not read a file',
    ]);
    expect(api.streams, hasLength(1));

    await tester.tap(find.text(_strings.cancel));
    await tester.pumpAndSettle();
    expect(TaskCenter.forApi(api).jobs.single.status, TaskStatus.cancelled);
    expect(find.text(_strings.taskCenterRecent), findsOneWidget);

    await tester.tap(find.text(_strings.tabScanner));
    await tester.pumpAndSettle();
    await nativeEvent('taskCenterRequested');
    await tester.pumpAndSettle();
    expect(
      find.widgetWithText(FilledButton, _strings.scanLibrary),
      findsOneWidget,
    );
    await tester.tap(find.text(_strings.taskCenterTab));
    await tester.pumpAndSettle();
    expect(find.text(_strings.taskCenterTitle), findsOneWidget);
  });

  testWidgets(
    'metadata source picker refreshes, skips fields and retries a cancellable POST',
    (tester) async {
      final api = _FakeApi();
      final page = ValueNotifier(0);
      addTearDown(page.dispose);
      await tester.pumpWidget(
        ProviderScope(
          overrides: [
            apiClientProvider.overrideWithValue(api),
            stringsProvider.overrideWithValue(_strings),
          ],
          child: MaterialApp(
            home: ValueListenableBuilder<int>(
              valueListenable: page,
              builder: (_, index, _) => IndexedStack(
                index: index,
                children: const [ScannerPage(), TaskCenterPage()],
              ),
            ),
          ),
        ),
      );
      await tester.pumpAndSettle();
      for (final old in [
        'Missing Check & Backfill',
        'Check Missing',
        'Backfill NFO / Covers',
        'Backfill Plots',
        'Backfill Samples',
        'Batch Fetch / Replace Tags',
      ]) {
        expect(find.text(old), findsNothing);
      }
      const catalogPath = '/api/gallery/backfill-elements/sources';
      expect(api.reads.containsKey(catalogPath), isFalse);
      expect(api.reads.containsKey('/api/gallery/missing-check'), isFalse);
      Future<void> open() async {
        final tile = find.widgetWithText(ListTile, _strings.metadataBackfill);
        await tester.ensureVisible(tile);
        await tester.tap(tile);
        await tester.pumpAndSettle();
      }

      Future<void> select(String field, String label) async {
        final input = find.byKey(ValueKey(field));
        await tester.ensureVisible(input);
        await tester.tap(input);
        await tester.pumpAndSettle();
        await tester.tap(find.text(label).hitTestable().last);
        await tester.pumpAndSettle();
      }

      final confirm = find.widgetWithText(
        FilledButton,
        _strings.runMetadataBackfill,
      );
      await open();
      expect(find.textContaining('Catalog unavailable'), findsOneWidget);
      expect(confirm, findsNothing);
      api.sourceCatalog = {
        'success': true,
        'sources': {'cover': [], 'plot': [], 'samples': [], 'tags': []},
      };
      await tester.tap(find.text(_strings.retry));
      await tester.pumpAndSettle();
      expect(find.text(_strings.noMetadataSources), findsOneWidget);
      expect(tester.widget<FilledButton>(confirm).onPressed, isNull);
      await tester.tap(find.byType(CloseButton));
      await tester.pumpAndSettle();
      api.sourceCatalog = {
        'success': true,
        'sources': {
          'cover': [
            {'id': 'javbus', 'label': 'JavBus'},
            {'id': 'auto', 'label': 'Automatic fallback'},
          ],
          'plot': [
            {'id': 'dmm', 'label': 'DMM'},
          ],
          'samples': [
            {'id': 'javdb', 'label': 'JavDB'},
          ],
          'tags': [
            {'id': 'jable', 'label': 'Jable'},
          ],
        },
      };
      await open();
      expect(find.text('Automatic fallback'), findsNothing);
      expect(tester.widget<FilledButton>(confirm).onPressed, isNull);
      final cover = tester.widget<DropdownButton<String>>(
        find.descendant(
          of: find.byKey(const ValueKey('cover')),
          matching: find.byType(DropdownButton<String>),
        ),
      );
      expect(cover.items!.map((item) => item.value), ['', 'javbus']);
      await select('cover', 'JavBus');
      await tester.tap(find.byType(CloseButton));
      await tester.pumpAndSettle();
      expect(api.streams, isEmpty);
      tester.view.devicePixelRatio = 1;
      tester.view.physicalSize = const Size(360, 320);
      addTearDown(tester.view.resetDevicePixelRatio);
      addTearDown(tester.view.resetPhysicalSize);
      await tester.pump();
      await open();
      expect(tester.widget<FilledButton>(confirm).onPressed, isNull);
      await select('plot', 'DMM');
      await select('plot', _strings.skipField);
      expect(tester.widget<FilledButton>(confirm).onPressed, isNull);
      await select('cover', 'JavBus');
      await select('samples', 'JavDB');
      await select('tags', 'Jable');
      await tester.ensureVisible(confirm);
      final submit = tester.widget<FilledButton>(confirm).onPressed!;
      await tester.tap(confirm);
      submit();
      await tester.pump();
      expect(api.reads[catalogPath], 4);
      final (path, _, events) = api.streams.single;
      expect(path, '/api/gallery/backfill-elements');
      final (method, body) = api.streamRequests.single;
      expect(method, 'POST');
      expect(body, {
        'sources': {'cover': 'javbus', 'samples': 'javdb', 'tags': 'jable'},
      });
      events.add(
        const SseEvent({'type': 'progress', 'current': 1, 'total': 3}),
      );
      tester.view.physicalSize = const Size(800, 720);
      page.value = 1;
      await tester.pump();
      expect(
        TaskCenter.forApi(api).jobs.single.kind,
        TaskKind.metadataBackfill,
      );
      expect(
        bridgeCalls
            .where((call) => call.method == 'updateTaskNotification')
            .last
            .arguments['progressCurrent'],
        1,
      );
      _finish(events, {
        'type': 'done',
        'summary': {
          'total': 6,
          'success': 4,
          'failed': 1,
          'skipped': 1,
          'tag_results': {'source': 'Jable', 'fetched': 1, 'kept': 1, 'failed': 1},
          'failed_items': [
            {
              'number': 'A-01',
              'element': 'tags',
              'source': 'jable',
              'error': 'Timed out',
            },
          ],
        },
      });
      await tester.pumpAndSettle();
      expect(find.textContaining(_strings.metadataSummary(4, 1, 1)), findsOneWidget);
      expect(find.textContaining('Tags · Jable 1 · Local 1 · Failed 1'), findsOneWidget);
      expect(find.text(_strings.taskCenterProgress(3, 3)), findsOneWidget);
      await tester.tap(find.text(_strings.taskCenterDetails));
      await tester.pumpAndSettle();
      expect(find.text('A-01 · Tags · jable · Timed out'), findsOneWidget);
      await tester.tap(find.text(_strings.retry));
      await tester.pump();
      expect(api.streamRequests, hasLength(2));
      expect(api.streamRequests.last.$1, method);
      expect(api.streamRequests.last.$2, body);
      _finish(api.streams.last.$3, {
        'type': 'done',
        'summary': {'total': 3, 'success': 0, 'failed': 3, 'skipped': 0},
      });
      await tester.pumpAndSettle();
      final failed = TaskCenter.forApi(api).jobs.first;
      expect(failed.status, TaskStatus.failed);
      expect(failed.message, _strings.metadataSummary(0, 3, 0));
      expect(failed.failureCount, 3);
      expect(failed.canRetry, isTrue);
      await failed.retry();
      await tester.pump();
      expect(api.streamRequests, hasLength(3));
      await tester.tap(find.text(_strings.cancel));
      await tester.pumpAndSettle();
      expect(TaskCenter.forApi(api).jobs.first.status, TaskStatus.cancelled);
      expect(
        bridgeCalls
            .where((c) => c.method == 'setTaskKeepAlive')
            .map((c) => c.arguments['active']),
        [true, false, true, false, true, false],
      );
      expect(api.reads.containsKey('/api/gallery/missing-check'), isFalse);

      page.value = 0;
      await tester.pumpAndSettle();
      await open();
      // Last confirmed choices persist even when a later retry is cancelled.
      for (final entry in {'cover': 'javbus', 'samples': 'javdb', 'tags': 'jable'}.entries) {
        final state = tester.state<FormFieldState<String>>(find.byKey(ValueKey(entry.key)));
        expect(state.value, entry.value);
        await select(entry.key, _strings.skipField);
      }
      await select('plot', 'DMM');
      await tester.ensureVisible(confirm);
      await tester.tap(confirm);
      await tester.pump();
      expect(api.streamRequests.last.$2, {
        'include_details': true,
      'sources': {'plot': 'dmm'},
      });
      _finish(api.streams.last.$3, {
        'type': 'done',
        'summary': {
          'total': 1, 'success': 1, 'failed': 0, 'skipped': 0,
          'title_candidates': [
            {'key':'one', 'number':'ABC-001', 'title':'First', 'suggested_title':'First complete'},
            {'key':'two', 'number':'ABC-002', 'title':'Next', 'suggested_title':'Next complete', 'suspect':true},
          ],
        },
      });
      await tester.pumpAndSettle();
      expect(TaskCenter.forApi(api).jobs.first.message, contains('2 title suggestions'));
      final review = find.byKey(const Key('review-titles'));
      await tester.ensureVisible(review);
      await tester.tap(review);
      await tester.pumpAndSettle();
      expect(api.titleSaves, isEmpty);
      final save = find.byKey(const Key('save-title-review'));
      expect(tester.widget<FilledButton>(save).onPressed, isNull);
      final pick = find.byKey(const ValueKey('title-two'));
      expect(tester.getTopLeft(pick).dy, lessThan(tester.getTopLeft(find.byKey(const ValueKey('title-one'))).dy));
      await tester.tap(pick);
      await tester.pumpAndSettle();
      await tester.tap(save);
      await tester.pumpAndSettle();
      expect(api.titleSaves.single, {
        'key':'two', 'confirmed':true, 'title':true, 'original':false,
      });
      expect(find.text('Review title suggestions (1)'), findsOneWidget);
    },
  );

  for (final plot in [false, true]) {
    testWidgets('translation failures keep catalogue IDs for ${plot ? "plots" : "titles"} after log eviction', (tester) async {
      final api = _FakeApi()..plotCount = 3;
      await tester.pumpWidget(ProviderScope(
        overrides: [
          apiClientProvider.overrideWithValue(api),
          stringsProvider.overrideWithValue(_strings),
        ],
        child: const MaterialApp(home: ScannerPage()),
      ));
      await tester.pumpAndSettle();
      final tile = find.text(plot ? _strings.translatePendingPlots : _strings.backfillTitles);
      await tester.ensureVisible(tile);
      await tester.tap(tile);
      await tester.pumpAndSettle();
      expect(api.streams, isEmpty);
      await tester.tap(find.byKey(Key(plot ? 'translate-library-plots' : 'translate-library-titles')));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 450));
      await tester.pump();
      final stream = api.streams.single.$3;
      stream.add(const SseEvent({
        'type': 'result-item', 'file_path': 'file:///private/SYN-105.mp4',
        'number': 'SYN-105', 'success': false, 'error': 'Translation declined',
      }));
      await tester.pump();
      await tester.pump();
      expect(find.text('SYN-105 · Translation declined'), findsOneWidget);
      stream.add(const SseEvent({
        'type': 'result-item', 'file_path': 'file:///private/ignored.mp4',
        'number': 'IGNORE-123', 'success': false, 'skipped': true, 'error': 'Edited',
      }));
      for (var i = 0; i < 205; i++) {
        stream.add(SseEvent({'type': 'log', 'message': 'progress $i'}));
      }
      _finish(stream, {
        'type': 'done', 'summary': {
          'success': 205, 'failed': 2, 'skipped': 1,
          'failed_items': [
            {'path': 'file:///private/SYN-105.mp4', 'number': 'SYN-105', 'error': 'Translation declined'},
            {'path': 'file:///private/SYN-109.mp4', 'number': 'SYN-109', 'error': 'Timed out'},
          ],
        },
      });
      await tester.pumpAndSettle();
      final review = find.byKey(const Key('translation-failures'));
      await tester.ensureVisible(review);
      await tester.tap(review);
      await tester.pumpAndSettle();
      expect(find.textContaining('SYN-105'), findsOneWidget);
      expect(find.textContaining('SYN-109'), findsOneWidget);
      expect(find.textContaining('Translation declined'), findsOneWidget);
      expect(find.textContaining('Timed out'), findsOneWidget);
      expect(find.textContaining('IGNORE-123'), findsNothing);
      expect(find.textContaining('private'), findsNothing);
    });
  }

  for (final withBatch in [false, true]) {
    testWidgets('library translation asks for confirmation (pending batch = $withBatch)', (tester) async {
      final api = _FakeApi()
        ..plotCount = 5
        ..pendingPlots = withBatch ? [{'batch_id': 'saved', 'count': 1, 'numbers': 'SYN-001'}] : [];
      await tester.pumpWidget(ProviderScope(
        overrides: [
          apiClientProvider.overrideWithValue(api),
          stringsProvider.overrideWithValue(_strings),
        ],
        child: const MaterialApp(home: ScannerPage()),
      ));
      await tester.pumpAndSettle();
      final tile = find.byKey(const Key('open-library-plot-translation'));
      await tester.ensureVisible(tile);
      await tester.tap(tile);
      await tester.pumpAndSettle();
      expect(api.reads['/api/gallery/plot-translation-preview'], 1);
      expect(api.reads['/api/gallery/missing-check'], isNull);
      expect(api.streams, isEmpty);
      expect(find.textContaining('3 other or uncertain'), findsOneWidget);
      expect(find.text('Translate a saved batch'), findsNothing);
      expect(find.textContaining('SYN-001'), findsNothing);
      await tester.tap(find.text(_strings.cancel).last);
      await tester.pumpAndSettle();
      expect(api.streams, isEmpty);
      await tester.tap(tile);
      await tester.pumpAndSettle();
      final all = find.byKey(const Key('translate-library-plots'));
      expect(find.descendant(of: all, matching: find.textContaining('5')), findsOneWidget);
      await tester.tap(all);
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 450));
      await tester.pump();
      expect(api.streams.single.$1, '/api/gallery/translate-library-plots');
      expect(api.streamRequests.single.$1, 'POST');
      expect(api.streamRequests.single.$2, {'scope_id': 'preview-5'});
      _finish(api.streams.single.$3, {'type': 'done', 'summary': {'success': 5}});
      await tester.pumpAndSettle();

      api.plotCount = 0;
      api.pendingPlots.clear();
      await tester.ensureVisible(tile);
      await tester.tap(tile);
      await tester.pumpAndSettle();
      expect(find.text(_strings.noPendingPlots), findsOneWidget);
      expect(all, findsNothing);
      expect(find.text(_strings.close), findsOneWidget);
      expect(api.streams, hasLength(1));
    });
  }

  testWidgets('obsolete batches cannot start a translation when the library is up to date', (tester) async {
    final api = _FakeApi()
      ..plotCount = 0
      ..pendingPlots = [
        {'batch_id': 'new', 'count': 1, 'numbers': 'RECENT-101'},
        {'batch_id': 'previous', 'count': 2, 'numbers': 'OLD-102, OLD-103'},
      ];
    await tester.pumpWidget(ProviderScope(
      overrides: [
        apiClientProvider.overrideWithValue(api),
        stringsProvider.overrideWithValue(_strings),
      ],
      child: const MaterialApp(home: ScannerPage()),
    ));
    await tester.pumpAndSettle();
    final tile = find.byKey(const Key('open-library-plot-translation'));
    await tester.ensureVisible(tile);
    await tester.tap(tile);
    await tester.pumpAndSettle();
    expect(find.text(_strings.noPendingPlots), findsOneWidget);
    expect(find.text('Translate a saved batch'), findsNothing);
    expect(find.textContaining('RECENT-101'), findsNothing);
    expect(find.textContaining('OLD-102'), findsNothing);
    expect(find.byKey(const Key('translate-library-plots')), findsNothing);
    await tester.tap(find.text(_strings.close));
    await tester.pumpAndSettle();
    expect(api.streams, isEmpty);
  });

  testWidgets('skipped ID lists can be expanded past twelve without starting translation', (tester) async {
    final api = _FakeApi()
      ..blockedTitles = List.generate(25, (index) => 'LOCK-${101 + index}')
      ..numberOnlyTitles = ['ID-223'];
    await tester.pumpWidget(ProviderScope(
      overrides: [
        apiClientProvider.overrideWithValue(api),
        stringsProvider.overrideWithValue(_strings),
      ],
      child: const MaterialApp(home: ScannerPage()),
    ));
    await tester.pumpAndSettle();
    final tile = find.text(_strings.backfillTitles);
    await tester.ensureVisible(tile);
    await tester.tap(tile);
    await tester.pumpAndSettle();
    expect(find.textContaining('ID-223', findRichText: true), findsWidgets);
    final blocked = find.byKey(const Key('translation-blocked_numbers'));
    await tester.ensureVisible(blocked);
    await tester.tap(blocked);
    await tester.pumpAndSettle();
    expect(find.byWidgetPredicate((w) =>
        w is SelectableText && (w.data ?? '').contains('LOCK-125')), findsOneWidget);
    expect(api.streams, isEmpty);
  });

  testWidgets('titles preview counts and confirms only a freshly checked scope', (tester) async {
    final api = _FakeApi();
    await tester.pumpWidget(ProviderScope(
      overrides: [
        apiClientProvider.overrideWithValue(api),
        stringsProvider.overrideWithValue(_strings),
      ],
      child: const MaterialApp(home: ScannerPage()),
    ));
    await tester.pumpAndSettle();
    final tile = find.text(_strings.backfillTitles);
    final confirm = find.byKey(const Key('translate-library-titles'));
    Future<void> open() async {
      await tester.ensureVisible(tile);
      await tester.tap(tile);
      await tester.pumpAndSettle();
    }

    await open();
    expect(api.reads['/api/gallery/title-translation-preview'], 1);
    expect(api.reads['/api/gallery/missing-check'], isNull);
    expect(api.reads['/api/gallery/plot-translation-preview'], isNull);
    expect(find.textContaining('4 already in the app language'), findsOneWidget);
    expect(find.textContaining('2 empty'), findsOneWidget);
    expect(find.textContaining('1 multipart'), findsOneWidget);
    expect(find.textContaining('NFO'), findsWidgets);
    expect(find.descendant(of: confirm, matching: find.textContaining('3')), findsOneWidget);
    expect(api.streams, isEmpty);
    await tester.tap(find.text(_strings.cancel).last);
    await tester.pumpAndSettle();
    expect(api.streams, isEmpty);
    api.titleCount = 0;
    await open();
    expect(find.text('No titles need translation'), findsOneWidget);
    expect(confirm, findsNothing);
    await tester.tap(find.text(_strings.close));
    await tester.pumpAndSettle();
    api.titleCount = 5;
    await open();
    expect(api.reads['/api/gallery/title-translation-preview'], 3);
    expect(find.descendant(of: confirm, matching: find.textContaining('5')), findsOneWidget);
    expect(api.streams, isEmpty);
    await tester.tap(confirm);
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 450));
    await tester.pump();
    expect(api.streams.single.$1, '/api/gallery/backfill-titles');
    expect(api.streamRequests.single.$1, 'POST');
    expect(api.streamRequests.single.$2, {'scope_id': 'titles-5'});
    _finish(api.streams.single.$3, {'type': 'done', 'summary': {'success': 5}});
    await tester.pumpAndSettle();
  });

  testWidgets('invalid title preview cannot start AI', (tester) async {
    final api = _FakeApi()..titlePreviewInvalid = true;
    await tester.pumpWidget(ProviderScope(
      overrides: [
        apiClientProvider.overrideWithValue(api),
        stringsProvider.overrideWithValue(_strings),
      ],
      child: const MaterialApp(home: ScannerPage()),
    ));
    await tester.pumpAndSettle();
    final tile = find.text(_strings.backfillTitles);
    await tester.ensureVisible(tile);
    await tester.tap(tile);
    await tester.pumpAndSettle();
    expect(api.streams, isEmpty);
    expect(find.byKey(const Key('translate-library-titles')), findsNothing);
    expect(find.text(_strings.taskFailed), findsOneWidget);
  });

  testWidgets('batch translation retires only successful title review paths', (tester) async {
    final api = _FakeApi();
    await tester.pumpWidget(ProviderScope(
      overrides: [
        apiClientProvider.overrideWithValue(api),
        stringsProvider.overrideWithValue(_strings),
      ],
      child: const MaterialApp(home: ScannerPage()),
    ));
    await tester.pumpAndSettle();
    final scope = ProviderScope.containerOf(tester.element(find.byType(ScannerPage)));
    scope.read(batchTitleReviewsProvider.notifier).replace(TitleCandidate.read([
      for (final path in ['p1', 'p2', 'other'])
        {'key': path, 'number': 'ABC-001', 'file_path': path, 'suggested_title': 'A title'},
    ]));
    await tester.pumpAndSettle();
    final tile = find.text(_strings.backfillTitles);
    await tester.ensureVisible(tile);
    await tester.tap(tile);
    await tester.pumpAndSettle();
    expect(api.streams, isEmpty);
    await tester.tap(find.byKey(const Key('translate-library-titles')));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 450));
    await tester.pump();
    final (path, _, stream) = api.streams.single;
    expect(path, '/api/gallery/backfill-titles');
    stream.add(const SseEvent({
      'type': 'result-item', 'file_path': 'p1', 'success': true,
      'member_paths': ['p1', 'p2'],
    }));
    stream.add(const SseEvent({
      'type': 'result-item', 'file_path': 'other', 'success': false,
    }));
    _finish(stream, {'type': 'done', 'summary': {'success': 1, 'failed': 1}});
    await tester.pumpAndSettle();
    expect(scope.read(batchTitleReviewsProvider).map((item) => item.path), ['other']);
    // The review button sits above the task log. Scroll it back into the viewport.
    await tester.scrollUntilVisible(
      find.text('Review title suggestions (1)'), -250,
      scrollable: find.byType(Scrollable).first,
    );
    expect(find.text('Review title suggestions (1)'), findsOneWidget);
  });

  testWidgets(
    'AI task and settings share polling, stop and retry, and the task lease',
    (tester) async {
      final api = _FakeApi()
        ..delaySimilarStatus = Completer<void>()
        ..similar = {'running': true, 'indexed': 2, 'total': 5, 'pending': 3};
      unawaited(AiBackfillTask.refreshKnown(api));
      await tester.pumpWidget(
        ProviderScope(
          overrides: [
            apiClientProvider.overrideWithValue(api),
            stringsProvider.overrideWithValue(_strings),
          ],
          child: MaterialApp(
            home: IndexedStack(
              index: 1,
              children: [
                AiBackfillBar(
                  api: api,
                  strings: _strings,
                  statusEndpoint: _similarStatus,
                  startEndpoint: _similarStart,
                  stopEndpoint: _similarStop,
                  rebuildEndpoint: '$_similarStart/rebuild',
                ),
                const TaskCenterPage(),
              ],
            ),
          ),
        ),
      );
      expect(api.reads[_similarStatus], 1);
      api.delaySimilarStatus!.complete();
      await tester.pumpAndSettle();
      expect(find.text(_strings.taskCenterProgress(2, 5)), findsOneWidget);
      expect(api.reads[_similarStatus], 1);

      Map<Object?, Object?> notification() =>
          bridgeCalls
                  .lastWhere((call) => call.method == 'updateTaskNotification')
                  .arguments
              as Map<Object?, Object?>;
      expect(notification()['progressCurrent'], 2);
      expect(notification()['progressTotal'], 5);
      final otherLease = NativeBridge.instance.acquireTaskKeepAlive();
      otherLease.updateProgress(1, 2);
      await tester.pump();
      expect(notification()['taskCount'], 2);
      expect(notification().containsKey('progressTotal'), false);
      otherLease.release();
      await tester.pump();
      expect(notification()['taskCount'], 1);
      expect(notification()['progressCurrent'], 2);

      await tester.pump(const Duration(seconds: 3));
      expect(api.reads[_similarStatus], 2);
      await tester.tap(find.text(_strings.backfillStopBtn));
      await tester.pump();
      expect(api.posts, [_similarStop]);
      expect(find.text(_strings.taskCenterCancelling), findsOneWidget);
      expect(find.text(_strings.backfillStopBtn), findsNothing);

      api.similar = {...api.similar, 'running': false};
      await tester.pump(const Duration(seconds: 3));
      await tester.pumpAndSettle();
      expect(find.text(_strings.taskCenterCancelled), findsOneWidget);
      await tester.tap(find.text(_strings.retry));
      await tester.pumpAndSettle();
      expect(api.posts, [_similarStop, _similarStart]);
      expect(TaskCenter.forApi(api).jobs, hasLength(2));

      api.similar = {'running': false, 'indexed': 5, 'total': 5, 'pending': 0};
      await tester.pump(const Duration(seconds: 3));
      await tester.pumpAndSettle();
      expect(TaskCenter.forApi(api).jobs.first.status, TaskStatus.succeeded);
      expect(
        bridgeCalls
            .where((call) => call.method == 'setTaskKeepAlive')
            .map((call) => call.arguments['active']),
        [true, false, true, false],
      );
    },
  );
}
