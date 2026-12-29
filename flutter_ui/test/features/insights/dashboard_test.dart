import 'dart:convert';

import 'package:dio/dio.dart';
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:flutter_ui/core/api_client.dart';
import 'package:flutter_ui/core/app_providers.dart';
import 'package:flutter_ui/core/l10n.dart';
import 'package:flutter_ui/core/insights_labels.dart';
import 'package:flutter_ui/core/ui_choices.dart';
import 'package:flutter_ui/features/insights/insights_page.dart';

class _Api extends ApiClient {
  _Api() : super(port: 8765, token: '');
  int rev = 1;
  final audits = <List<int>>[];
  final reads = <Map>[];
  String key = 'fixture';

  @override
  Future<Map<String, dynamic>> getJson(
    String path, {
    Map<String, dynamic>? queryParameters,
    CancelToken? cancelToken,
  }) async {
    expect(path, '/api/insights/snapshot');
    expect(queryParameters?['mobile_view'], isTrue);
    final delta = queryParameters?['after'] != null;
    final now = DateTime.now();
    return {
      'success': true,
      'revision': '$rev',
      'media': {'ready': 18, 'total': 18},
      'storage': [
        {
          'folders': ['First', 'Second'],
          'total': 8500000000000,
          'free': 32000000000,
        },
      ],
      if (!delta)
        'actors': {
          'Alex': {'grade': 2, 'height': 161, 'birth': '1990-05-09'},
          'Blair': {'grade': 0},
        },
      if (!delta)
        'duplicates': [
          {'name': 'Alex', 'other': 'Blair'},
        ],
      if (delta) 'removed': [],
      (delta ? 'changes' : 'records'): [
        for (var i = 1; i <= 18; i++)
          {
            'id': i,
            'grade': i % 4,
            'bytes': 150000000 * i,
            'year': 2026 - i % 4,
            'date': '${2026 - i % 4}-01-01',
            'minutes': 70,
            'maker': i == 18 ? null : 'Studio ${i % 7}',
            'tags': ['Tag ${i % 6}', 'General'],
            'actresses': ['Alex', if (i.isEven) 'Blair'],
            'added': now.subtract(Duration(days: i)).toIso8601String(),
            'quality': 'HD',
            'embedded': rev > 1 ? false : null,
            'auditKey': i == 1 ? key : 'fixture',
            'issues': [if (i == 1) 'tags', if (i < 3) 'nfo'],
          },
      ],
    };
  }

  @override
  Future<Map<String, dynamic>> postJson(
    String path, {
    Object? data,
    Map<String, dynamic>? queryParameters,
    CancelToken? cancelToken,
  }) async {
    if (path == '/api/insights/audit') {
      final part = (data as Map)['ids'] as List<int>;
      expect(data['downloads'], audits.isEmpty);
      audits.add(part);
      return {
        'success': true,
        'rows': {
          for (final id in part)
            '$id': {
              'issues': [if (id == 2) 'name'],
              'external': id == 3,
              'auditKey': 'fixture',
            },
        },
      };
    }
    if (path == '/api/insights/labels') {
      final ids = (data as List).cast<int>();
      expect(ids.length, lessThanOrEqualTo(20));
      return {
        'success': true,
        'labels': {for (final i in ids) '$i': 'TEST-$i'},
      };
    }
    expect(path, '/api/showcase/media-status');
    reads.add(data as Map);
    rev++;
    return {'total': 18, 'ready': 18, 'pending': 0};
  }
}

Future<ProviderContainer> _open(
  WidgetTester tester,
  _Api api,
  UiChoices choices, {
  double width = 400,
  double scale = 1,
  String language = 'en',
}) async {
  tester.view.physicalSize = Size(width, 760);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.resetPhysicalSize);
  addTearDown(tester.view.resetDevicePixelRatio);
  await tester.pumpWidget(
    ProviderScope(
      overrides: [
        apiClientProvider.overrideWithValue(api),
        stringsProvider.overrideWithValue(AppStrings(language)),
        uiChoicesProvider.overrideWithValue(choices),
      ],
      child: MaterialApp(
        home: MediaQuery(
          data: MediaQueryData(
            size: Size(width, 760),
            textScaler: TextScaler.linear(scale),
          ),
          child: const InsightsPage(),
        ),
      ),
    ),
  );
  await tester.pumpAndSettle();
  return ProviderScope.containerOf(
    tester.element(find.byType(InsightsPage)),
    listen: false,
  );
}

Future<void> _tap(WidgetTester tester, String key) async {
  final button = find.byKey(Key(key));
  if (button.evaluate().isEmpty || button.hitTestable().evaluate().isEmpty) {
    await tester.scrollUntilVisible(
      button,
      350,
      scrollable: find.byType(Scrollable).first,
      maxScrolls: 24,
    );
    await tester.pumpAndSettle();
  }
  await tester.tap(button);
  await tester.pumpAndSettle();
}

void main() {
  testWidgets(
    'file and media inspection are opt-in, stable across probes and invalidated per source',
    (tester) async {
      final api = _Api();
      addTearDown(api.dio.close);
      final prefs = UiChoices('{"insights":{"page":3}}');
      final container = await _open(tester, api, prefs);
      expect(api.audits, isEmpty);
      expect(api.reads, isEmpty);
      await _tap(tester, 'file-audit');
      expect(api.audits.map((l) => l.length), [16, 2]);
      expect(find.textContaining('18 / 18'), findsWidgets);
      await _tap(tester, 'media-probe');
      expect(api.reads.first['refresh_tracks'], true);
      expect(find.textContaining('18 / 18'), findsNWidgets(2));
      expect(api.audits.length, 2);
      api.key = 'changed';
      api.rev++;
      container.read(libraryRevisionProvider.notifier).bump();
      await tester.pumpAndSettle();
      expect(find.textContaining('17 / 18'), findsOneWidget);
    },
  );

  testWidgets(
    'maker/period chips preserve exact ids and preferences on reopening',
    (tester) async {
      final api = _Api();
      addTearDown(api.dio.close);
      final prefs = UiChoices('');
      final container = await _open(tester, api, prefs);
      final s = AppStrings('en');
      await _tap(tester, 'maker-0');
      final maker = prefs.read(ChoiceGroup.insights)['maker'];
      expect(maker, 'Studio 1');
      await _tap(tester, 'insight-period');
      await tester.tap(find.text(s.ix('week')));
      await tester.pumpAndSettle();
      await tester.tap(find.text(s.ix('view')));
      await tester.pumpAndSettle();
      expect(container.read(insightSelectionProvider)!.ids, [1]);
      await _tap(tester, 'insight-ranks');
      await tester.pumpWidget(const SizedBox());
      final entries = prefs.read(ChoiceGroup.insights);
      expect(entries['period'], 'week');
      expect(entries['page'], 2);
      await _open(tester, api, UiChoices(jsonEncode({'insights': entries})));
      expect(find.byKey(const Key('rank-mode')), findsOneWidget);
      expect(find.textContaining('Studio 1'), findsWidgets);
      expect(api.reads, isEmpty);
    },
  );

  testWidgets(
    'search picks any maker outside the first five and combines with the release year',
    (tester) async {
      final api = _Api();
      addTearDown(api.dio.close);
      final prefs = UiChoices('');
      final container = await _open(
        tester,
        api,
        prefs,
        width: 320,
        scale: 1.35,
      );
      await _tap(tester, 'insight-filters');
      await tester.enterText(
        find.byKey(const Key('insight-maker-search')),
        'studio 6',
      );
      await tester.pumpAndSettle();
      await tester.tap(find.widgetWithText(ListTile, 'Studio 6'));
      await tester.pumpAndSettle();
      expect(prefs.read(ChoiceGroup.insights)['maker'], 'Studio 6');
      await _tap(tester, 'insight-filters');
      await _tap(tester, 'insight-year-mode');
      await tester.tap(find.widgetWithText(ListTile, '2024'));
      await tester.pumpAndSettle();
      expect(prefs.read(ChoiceGroup.insights)['year'], 2024);
      await tester.tap(find.text(AppStrings('en').ix('view')));
      await tester.pumpAndSettle();
      expect(container.read(insightSelectionProvider)!.ids, [6]);
    },
  );

  for (final lang in ['zh-CN', 'zh-TW', 'en', 'ja', 'ko']) {
    testWidgets(
      'all four tabs and long translations fit a compact screen in $lang',
      (tester) async {
        final api = _Api();
        addTearDown(api.dio.close);
        final prefs = UiChoices(
          '{"insights":{"period":"month","trend":"added","rank":"actorTime","preference":"age","media":"subtitle"}}',
        );
        await _open(
          tester,
          api,
          prefs,
          width: 320,
          scale: 1.35,
          language: lang,
        );
        for (final tab in ['overview', 'favorites', 'ranks', 'health']) {
          await _tap(tester, 'insight-$tab');
          final scroll = tester
              .state<ScrollableState>(find.byType(Scrollable).first)
              .position;
          for (var i = 0; i < 16 && scroll.extentAfter > 0; i++) {
            scroll.jumpTo(
              (scroll.pixels + 470).clamp(0, scroll.maxScrollExtent),
            );
            await tester.pumpAndSettle();
          }
        }
        expect(api.audits, isEmpty);
        expect(api.reads, isEmpty);
      },
    );
  }
}
