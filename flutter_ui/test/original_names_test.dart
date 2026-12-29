import 'dart:convert';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:flutter_ui/core/api_client.dart';
import 'package:flutter_ui/core/app_providers.dart';
import 'package:flutter_ui/core/ui_choices.dart';
import 'package:flutter_ui/features/scanner/name_check_page.dart';
import 'package:flutter_ui/features/scanner/scanner_page.dart';

class _Library extends ApiClient {
  _Library() : super(port: 8765, token: '');
  final events = <Map>[];
  bool updated = false;
  bool expanded = false;
  bool allMatched = false;
  bool keepRunning = false;
  bool mixed = false;
  bool allSources = false;
  bool cachedLocal = false;
  bool emptyOriginal = false;
  bool offerNfo = false;
  bool repaired = false;
  bool missingOnly = false;
  String source = 'auto';
  String? state;
  Map<String, dynamic> get status => {
    'success': true,
    'job_id': 'job',
    'state': state,
    'missing_only': missingOnly,
    'total': 6,
    'done': state == 'completed' ? 6 : 2,
    'matched': state == 'completed' ? 6 : 2,
    'failed': 0,
    if (mixed) ...{
      'matched': 2,
      'cached': 1,
      'failed': 1,
      'done': 5,
      'pending': 1,
      'unverified': 2,
      'stop_reason': 'version_rejected',
    },
    'source': source,
  };
  @override
  Future<Map<String, dynamic>> getJson(
    String path, {
    Map<String, dynamic>? queryParameters,
    Object? cancelToken,
  }) async => {
    'data': {'total': 7},
  };
  @override
  Future<Map<String, dynamic>> postJson(
    String path, {
    Object? data,
    Map<String, dynamic>? queryParameters,
    covariant dynamic cancelToken,
  }) async {
    final action = path.split('/').last;
    events.add({'op': action, ...(data as Map)});
    if (action == 'online-start' ||
        action == 'online-retry' ||
        action == 'online-missing') {
      missingOnly = action == 'online-missing';
      state = keepRunning && action == 'online-start' ? 'running' : 'completed';
      source = data['source'] as String;
      return status;
    }
    if (action == 'online-status') return status;
    if (action == 'online-cancel') {
      state = 'cancelled';
      return status;
    }
    if (action == 'apply') {
      updated = true;
      return {'success': true, 'updated': 1};
    }
    if (action == 'repair-nfo') {
      repaired = true;
      return {'success': true, 'updated': 1};
    }
    final remote = action == 'online-result';
    final fallback = cachedLocal && action == 'preview';
    final known = action == 'lookup' || remote || fallback;
    final current = 'ABC-123 中文译名';
    final future = 'ABC-123 夏の空';
    return {
      'success': true,
      'plan_id': known ? 'next' : 'local',
      'checked': 7,
      'catalog_count': 6,
      if (offerNfo && !remote) 'missing_count': 2,
      if (offerNfo && remote && !repaired)
        'nfo_repairs': [
          for (final action in ['fill', 'copy', 'create'])
            {
              'key': 'repair-$action',
              'number': 'TST-222',
              'target': 'TST-222 原题.nfo',
              'title': '鳥たちと海',
              'kind': action,
              'source': 'online',
              'provider': 'JavDB',
              'previous': action == 'copy' ? '旧名.nfo' : '',
              'cached': false,
            },
        ],
      'sources': [
        {'id': 'javbus', 'name': 'JavBus'},
        {'id': 'javdb', 'name': 'JavDB'},
        if (allSources)
          for (final id in ['Jav321', 'DMM', 'HEYZO', 'FC2', 'D2Pass', 'AVSOX'])
            {'id': id.toLowerCase(), 'name': id},
      ],
      if (state != null && !remote) 'online_job': status,
      if (remote) ...{
        'online': status,
        'retry_count': state == 'cancelled' || mixed ? 4 : 0,
      },
      if (allMatched && !remote)
        'items': []
      else
        'items': [
          if (mixed && remote)
            for (final reason in [
              'version_rejected',
              'not_checked',
              'unverified',
              'notFound',
            ])
              {
                'key': reason,
                'number': 'TEST-$reason',
                'status': 'missing',
                'source': '',
                'reason': reason,
                'old_folder': 'folder',
                'new_folder': 'folder',
                'companions': 0,
                'files': [
                  {'old': 'example.mp4', 'new': 'example.mp4'},
                ],
              },
          if (expanded) ...[
            {
              'key': 'japanese',
              'number': 'JPX-111',
              'source': 'nfo',
              'status': 'ready',
              'reason': '',
              'old_folder': 'JPX-111 夏の星',
              'new_folder': 'JPX-111 夏の星',
              'original_name': 'JPX-111 夏の星',
              'companions': 0,
              'files': [
                {'old': 'JPX-111 夏の空.mp4', 'new': 'JPX-111 夏の星.mp4'},
              ],
            },
            {
              'key': 'long',
              'number': 'TST-111',
              'source': 'nfo',
              'status': 'limited',
              'limited': true,
              'reason': 'at_limit',
              'old_folder': 'TST-111 春の…',
              'new_folder': 'TST-111 春の…',
              'original_name': 'TST-111 春の長い散歩',
              'companions': 0,
              'files': [
                {'old': 'TST-111 春の….mp4', 'new': 'TST-111 春の….mp4'},
              ],
            },
          ],
          if (!updated)
            {
              'key': 'chosen',
              'number': 'ABC-123',
              'source': known ? 'online' : '',
              if (fallback) ...{'provider': 'JavDB', 'cached': true},
              if (remote) ...{
                'provider': 'JavDB',
                'cached': mixed,
                'local_name': 'ABC-123 秋の空',
                'local_source': 'nfo',
              },
              'status': known ? 'ready' : 'missing',
              'reason': known
                  ? ''
                  : (emptyOriginal ? 'empty_original' : 'no_original'),
              'old_folder': current,
              'new_folder': known ? future : current,
              'companions': 2,
              'files': [
                {
                  'old': '$current.mp4',
                  'new': known ? '$future.mp4' : '$current.mp4',
                },
              ],
            },
          {
            'key': 'bad',
            if (remote && state == 'completed') ...{
              'local_name': 'DEF-444 別の作品',
              'local_source': 'nfo',
              'original_name': 'DEF-444 本当の作品',
              'provider': 'JavDB',
            },
            'number': 'DEF-444',
            if (!remote)
              'number_evidence': {
                'folder': 'DEF-444',
                'file': 'DEF-333',
                'nfo': 'ABC-987',
                'catalog': 'DEF-444',
              },
            'status': remote
                ? (state == 'cancelled' ? 'missing' : 'matched')
                : 'blocked',
            'reason': remote
                ? (state == 'cancelled' ? 'not_checked' : '')
                : 'number',
            'source': '',
            'old_folder': 'DEF-444 另一个中文片名',
            'new_folder': 'DEF-444 另一个中文片名',
            'companions': 0,
            'files': [
              {'old': 'DEF-333 中文名称.mp4', 'new': 'DEF-333 中文名称.mp4'},
            ],
          },
        ],
    };
  }
}

void main() {
  Future<void> tapByKey(WidgetTester tester, String id) async {
    final target = find.byKey(Key(id));
    expect(target, findsOneWidget, reason: id);
    await tester.ensureVisible(target);
    await tester.pumpAndSettle();
    await tester.tap(target);
    await tester.pumpAndSettle();
  }

  Future<void> choose(WidgetTester tester, String label) async {
    expect(find.byKey(const Key('name-source')), findsOneWidget);
    await tester.ensureVisible(find.text(label).last);
    await tester.pumpAndSettle();
    await tester.tap(find.text(label).last);
    await tester.pumpAndSettle();
  }

  Future<void> open(WidgetTester tester, _Library api) async {
    await tester.binding.setSurfaceSize(const Size(340, 720));
    addTearDown(() => tester.binding.setSurfaceSize(null));
    await tester.pumpWidget(
      ProviderScope(
        overrides: [apiClientProvider.overrideWithValue(api)],
        child: const MaterialApp(home: NameCheckPage()),
      ),
    );
    await tester.pumpAndSettle();
  }

  testWidgets(
    'a verified cached fallback is visible offline and can be replaced without keeping a selection',
    (tester) async {
      final api = _Library()..cachedLocal = true;
      await open(tester, api);
      expect(api.events.single['op'], 'preview');
      expect(find.textContaining('已用缓存补足'), findsOneWidget);
      expect(find.text('JavDB · 缓存'), findsOneWidget);
      await tapByKey(tester, 'select-chosen');
      await tapByKey(tester, 'lookup-chosen');
      await tapByKey(tester, 'name-source-javbus');
      await tapByKey(tester, 'force-refresh');
      await tapByKey(tester, 'confirm-source');
      expect(api.events.last['force_refresh'], isTrue);
      expect(api.events.last['source'], 'javbus');
      expect(
        tester.widget<Checkbox>(find.byKey(const Key('select-chosen'))).value,
        isFalse,
      );
      expect(tester.takeException(), isNull);
    },
  );

  testWidgets('an empty original tag has an explicit local explanation', (
    tester,
  ) async {
    final api = _Library()..emptyOriginal = true;
    await open(tester, api);
    expect(find.textContaining('NFO 的原名字段为空'), findsOneWidget);
    expect(find.byKey(const Key('lookup-chosen')), findsOneWidget);
    expect(api.events.length, 1);
  });

  testWidgets(
    'only missing IDs are requested and reviewing or cancelling the NFO sheet never writes',
    (tester) async {
      final api = _Library()..offerNfo = true;
      await open(tester, api);
      await tapByKey(tester, 'online-missing');
      expect(find.text('将查询 2 个番号'), findsOneWidget);
      expect(find.text('将查询 6 个番号'), findsNothing);
      await tapByKey(tester, 'name-source-javdb');
      await tapByKey(tester, 'confirm-online-check');
      expect(api.events[1], {
        'op': 'online-missing',
        'plan_id': 'local',
        'source': 'javdb',
        'confirmed': true,
      });
      await tapByKey(tester, 'repair-nfo');
      expect(
        tester
            .widget<FilledButton>(find.byKey(const Key('write-nfo')))
            .onPressed,
        isNull,
      );
      await tapByKey(tester, 'nfo-repair-fill');
      await tester.binding.handlePopRoute();
      await tester.pumpAndSettle();
      expect(api.repaired, isFalse);
      await tapByKey(tester, 'repair-nfo');
      expect(
        tester
            .widget<FilledButton>(find.byKey(const Key('write-nfo')))
            .onPressed,
        isNull,
      );
      await tapByKey(tester, 'nfo-repair-all');
      await tapByKey(tester, 'nfo-repair-all');
      expect(
        tester
            .widget<FilledButton>(find.byKey(const Key('write-nfo')))
            .onPressed,
        isNull,
      );
      await tapByKey(tester, 'nfo-repair-fill');
      await tapByKey(tester, 'write-nfo');
      expect(api.repaired, isTrue);
      expect(api.events.where((v) => v['op'] == 'repair-nfo').single, {
        'op': 'repair-nfo',
        'selection': ['repair-fill'],
        'confirmed': true,
        'plan_id': 'next',
      });
      expect(api.events.where((v) => v['op'] == 'apply'), isEmpty);
      expect(find.byKey(const Key('repair-nfo')), findsNothing);
      expect(tester.takeException(), isNull);
    },
  );

  testWidgets(
    'original title source persists without carrying a refresh or a confirmation',
    (tester) async {
      final initial = UiChoices('{"originals":{"source":"javbus"}}');
      final api = _Library()..allSources = true;
      await tester.pumpWidget(
        ProviderScope(
          overrides: [
            apiClientProvider.overrideWithValue(api),
            uiChoicesProvider.overrideWithValue(initial),
          ],
          child: const MaterialApp(home: NameCheckPage()),
        ),
      );
      await tester.pumpAndSettle();
      await tapByKey(tester, 'lookup-chosen');
      expect(tester.widget<Switch>(find.byKey(const Key('force-refresh'))).value, false);
      expect(api.events.single['op'], 'preview');
      await tapByKey(tester, 'confirm-source');
      expect(api.events.last['source'], 'javbus');
      await tapByKey(tester, 'online-all');
      await tapByKey(tester, 'name-source-javdb');
      await tapByKey(tester, 'confirm-online-check');
      expect(initial.source(ChoiceGroup.originals), 'javdb');
    },
  );

  testWidgets(
    'the prepared picker stays hidden and private, back and outside taps reset each choice',
    (tester) async {
      final api = _Library()..allSources = true;
      await open(tester, api);
      await tester.pump(const Duration(milliseconds: 500));
      expect(find.byKey(const Key('name-source')), findsNothing);
      expect(
        find.byKey(const Key('name-source'), skipOffstage: false),
        findsOneWidget,
      );
      await tapByKey(tester, 'online-all');
      await tapByKey(tester, 'name-source-heyzo');
      await tapByKey(tester, 'force-refresh');
      await tester.binding.handlePopRoute();
      await tester.pumpAndSettle();
      expect(find.byKey(const Key('name-source')), findsNothing);
      expect(find.byType(NameCheckPage), findsOneWidget);
      await tapByKey(tester, 'online-all');
      expect(
        tester.widget<Switch>(find.byKey(const Key('force-refresh'))).value,
        isFalse,
      );
      expect(find.textContaining('按设置顺序'), findsOneWidget);
      await tester.tapAt(const Offset(3, 6));
      await tester.pumpAndSettle();
      expect(find.byKey(const Key('name-source')), findsNothing);
      await tapByKey(tester, 'lookup-chosen');
      expect(find.byKey(const Key('confirm-source')), findsOneWidget);
      expect(find.byKey(const Key('confirm-online-check')), findsNothing);
      await tester.tap(find.text('取消'));
      await tester.pumpAndSettle();
      expect(api.events.length, 1);
      expect(tester.takeException(), isNull);
    },
  );

  testWidgets(
    'selecting a source does not keep animating after the selection changed',
    (tester) async {
      final api = _Library()..allSources = true;
      await open(tester, api);
      await tapByKey(tester, 'online-all');
      await tester.tap(find.byKey(const Key('name-source-javdb')));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 80));
      expect(tester.binding.hasScheduledFrame, isFalse);
      expect(api.events.length, 1);
      expect(tester.takeException(), isNull);
    },
  );

  testWidgets(
    'direct source choice, cache bypass and independent result filters',
    (tester) async {
      final api = _Library()
        ..mixed = true
        ..allSources = true;
      await open(tester, api);
      await tapByKey(tester, 'online-all');
      expect(find.byType(DropdownButtonFormField<String>), findsNothing);
      expect(find.byKey(const Key('name-source-avsox')), findsOneWidget);
      await choose(tester, 'JavDB');
      expect(api.events.length, 1);
      await tapByKey(tester, 'force-refresh');
      await tapByKey(tester, 'confirm-online-check');
      expect(api.events[1]['force_refresh'], true);
      expect(api.events[1]['source'], 'javdb');
      expect(find.textContaining('命中缓存 1'), findsOneWidget);
      expect(find.textContaining('查询失败 1'), findsOneWidget);
      expect(find.textContaining('尚未查询 1'), findsOneWidget);
      expect(find.textContaining('原名无法确认 2'), findsOneWidget);
      for (final entry in {
        'failed': 'version_rejected',
        'pending': 'not_checked',
        'unconfirmed': 'notFound',
      }.entries) {
        await tapByKey(tester, 'names-filter-${entry.key}');
        expect(find.text('TEST-${entry.value}'), findsOneWidget);
        expect(find.byKey(const Key('apply-names')), findsNothing);
      }
      await tapByKey(tester, 'retry-names-job');
      expect(
        tester.widget<Switch>(find.byKey(const Key('force-refresh'))).value,
        isFalse,
      );
      expect(api.events.where((e) => e['op'] == 'online-start').length, 1);
      expect(tester.takeException(), isNull);
    },
  );

  testWidgets('one-off cache refresh and compact dialog on a short screen', (
    tester,
  ) async {
    final api = _Library()..allSources = true;
    await open(tester, api);
    await tester.binding.setSurfaceSize(const Size(320, 480));
    await tester.pumpAndSettle();
    await tapByKey(tester, 'lookup-chosen');
    await tapByKey(tester, 'name-source-heyzo');
    await tapByKey(tester, 'force-refresh');
    await tapByKey(tester, 'confirm-source');
    expect(api.events.last['force_refresh'], true);
    expect(api.events.last['source'], 'heyzo');
    expect(tester.takeException(), isNull);
  });

  testWidgets(
    'a full check can start from a clean local report and needs source approval',
    (tester) async {
      final api = _Library()..allMatched = true;
      await open(tester, api);
      expect(api.events, [
        {'op': 'preview'},
      ]);
      await tapByKey(tester, 'online-all');
      expect(find.textContaining('6 个番号'), findsOneWidget);
      await choose(tester, 'JavBus');
      await tester.tap(find.text('取消'));
      await tester.pumpAndSettle();
      expect(api.events.length, 1);
      await tapByKey(tester, 'online-all');
      await choose(tester, 'JavDB');
      await tapByKey(tester, 'confirm-online-check');
      expect(api.events[1], {
        'op': 'online-start',
        'plan_id': 'local',
        'source': 'javdb',
        'confirmed': true,
      });
      expect(api.events.last, {'op': 'online-result', 'job_id': 'job'});
      expect(find.byKey(const Key('select-chosen')), findsOneWidget);
      expect(find.textContaining('ABC-123 秋の空'), findsOneWidget);
      expect(find.textContaining('JavDB'), findsWidgets);
      await tapByKey(tester, 'metadata-differences');
      expect(find.textContaining('DEF-444 別の作品'), findsOneWidget);
      expect(find.byKey(const Key('select-chosen')), findsNothing);
      expect(find.byKey(const Key('apply-names')), findsNothing);
      await tapByKey(tester, 'local-names');
      await tapByKey(tester, 'last-online-report');
      expect(api.events.where((e) => e['op'] == 'online-start').length, 1);
      expect(tester.takeException(), isNull);
    },
  );

  testWidgets(
    'a running job reattaches and a selected rename keeps the online report',
    (tester) async {
      const native = MethodChannel('dev.openaver.mobile/bridge');
      final messenger =
          TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
      messenger.setMockMethodCallHandler(
        native,
        (call) async =>
            call.method == 'videoDownloads' ? jsonEncode({'items': []}) : null,
      );
      addTearDown(() => messenger.setMockMethodCallHandler(native, null));
      final api = _Library()..state = 'running';
      await open(tester, api);
      expect(find.byKey(const Key('cancel-names-job')), findsOneWidget);
      api.state = 'completed';
      await tester.pump(const Duration(seconds: 2));
      await tester.pumpAndSettle();
      await tapByKey(tester, 'select-chosen');
      await tapByKey(tester, 'apply-names');
      expect(api.updated, isFalse);
      await tapByKey(tester, 'confirm-names');
      expect(api.events.where((e) => e['op'] == 'apply').single['selection'], [
        'chosen',
      ]);
      expect(api.events.last, {'op': 'online-result', 'job_id': 'job'});
      expect(api.events.any((e) => e['op'] == 'online-start'), isFalse);
      expect(find.text('联网校验结果'), findsOneWidget);
      expect(tester.takeException(), isNull);
    },
  );

  testWidgets('an individual lookup honours the selected source', (
    tester,
  ) async {
    final api = _Library();
    await open(tester, api);
    await tapByKey(tester, 'lookup-chosen');
    await choose(tester, 'JavDB');
    await tapByKey(tester, 'confirm-source');
    expect(api.events.last, {
      'op': 'lookup',
      'plan_id': 'local',
      'selection': ['chosen'],
      'source': 'javdb',
    });
    expect(tester.takeException(), isNull);
  });

  testWidgets(
    'stop keeps completed results and retry can target another provider',
    (tester) async {
      final api = _Library()..keepRunning = true;
      await open(tester, api);
      await tapByKey(tester, 'online-all');
      await tester.tap(find.byKey(const Key('confirm-online-check')));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 1300));
      expect(api.events.last['op'], 'online-status');
      expect(find.textContaining('2 / 6'), findsWidgets);
      expect(find.byKey(const Key('apply-names')), findsNothing);
      await tapByKey(tester, 'cancel-names-job');
      expect(api.events.any((e) => e['op'] == 'online-cancel'), isTrue);
      await tapByKey(tester, 'retry-names-job');
      expect(find.textContaining('4 个番号'), findsOneWidget);
      await choose(tester, 'JavDB');
      await tapByKey(tester, 'confirm-online-check');
      expect(api.events.where((e) => e['op'] == 'online-retry').single, {
        'op': 'online-retry',
        'plan_id': 'next',
        'source': 'javdb',
        'confirmed': true,
      });
      expect(find.byKey(const Key('retry-names-job')), findsNothing);
      expect(api.events.any((e) => e['op'] == 'apply'), isFalse);
      expect(tester.takeException(), isNull);
    },
  );
  testWidgets(
    'all scripts are checked and status filters never select a length-limited title',
    (tester) async {
      await tester.binding.setSurfaceSize(const Size(340, 760));
      addTearDown(() => tester.binding.setSurfaceSize(null));
      final api = _Library()..expanded = true;
      await tester.pumpWidget(
        ProviderScope(
          overrides: [apiClientProvider.overrideWithValue(api)],
          child: const MaterialApp(home: NameCheckPage()),
        ),
      );
      await tester.pumpAndSettle();
      expect(find.text('日文原名校验'), findsOneWidget);
      expect(find.text('文件名不符'), findsOneWidget);
      expect(find.textContaining('JPX-111 夏の星.mp4'), findsOneWidget);
      Future<void> filter(String key) async {
        final widget = find.byKey(Key('names-filter-$key'));
        await tester.ensureVisible(widget);
        await tester.pumpAndSettle();
        await tester.tap(widget);
        await tester.pumpAndSettle();
      }

      await filter('limited');
      expect(find.textContaining('春の長い散歩'), findsOneWidget);
      expect(find.byKey(const Key('select-long')), findsNothing);
      expect(find.byKey(const Key('select-japanese')), findsNothing);
      expect(find.byKey(const Key('apply-names')), findsNothing);
      await filter('missing');
      expect(find.byKey(const Key('lookup-chosen')), findsOneWidget);
      await filter('ready');
      expect(find.byKey(const Key('select-japanese')), findsOneWidget);
      expect(find.byKey(const Key('lookup-chosen')), findsNothing);
      await filter('blocked');
      expect(find.byKey(const Key('select-bad')), findsNothing);
      expect(find.textContaining('NFO · ABC-987'), findsOneWidget);
      expect(api.events, [
        {'op': 'preview'},
      ]);
      expect(tester.takeException(), isNull);
    },
  );

  testWidgets(
    'check works offline until approval and applies only the selected preview',
    (tester) async {
      const native = MethodChannel('dev.openaver.mobile/bridge');
      final messenger =
          TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
      messenger.setMockMethodCallHandler(
        native,
        (call) async =>
            call.method == 'videoDownloads' ? jsonEncode({'items': []}) : null,
      );
      addTearDown(() => messenger.setMockMethodCallHandler(native, null));
      await tester.binding.setSurfaceSize(const Size(360, 720));
      addTearDown(() => tester.binding.setSurfaceSize(null));
      final api = _Library();
      await tester.pumpWidget(
        ProviderScope(
          overrides: [apiClientProvider.overrideWithValue(api)],
          child: const MaterialApp(home: ScannerPage()),
        ),
      );
      await tester.pumpAndSettle();
      Future<void> tap(String id) async {
        final f = find.byKey(Key(id));
        expect(f, findsOneWidget, reason: id);
        await tester.ensureVisible(f);
        await tester.pumpAndSettle();
        await tester.tap(f);
        await tester.pumpAndSettle();
      }

      await tap('check-original-names');
      expect(find.text('日文原名校验'), findsOneWidget);
      expect(api.events, [
        {'op': 'preview'},
      ]);
      expect(find.textContaining('中文译名.mp4'), findsOneWidget);
      expect(find.byKey(const Key('select-bad')), findsNothing);
      await tap('lookup-chosen');
      expect(api.events.length, 1);
      await tester.tap(find.text('取消'));
      await tester.pumpAndSettle();
      expect(api.events.length, 1);
      await tap('lookup-chosen');
      await tap('confirm-source');
      expect(api.events.last, {
        'op': 'lookup',
        'plan_id': 'local',
        'selection': ['chosen'],
      });
      expect(find.textContaining('夏の空.mp4'), findsOneWidget);
      await tap('select-chosen');
      await tap('apply-names');
      expect(api.events.length, 2);
      await tap('confirm-names');
      expect(api.events[2], {
        'op': 'apply',
        'plan_id': 'next',
        'selection': ['chosen'],
      });
      expect(find.textContaining('中文译名.mp4'), findsNothing);
      expect(tester.takeException(), isNull);
    },
  );
}
