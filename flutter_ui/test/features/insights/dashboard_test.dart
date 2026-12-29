import 'dart:convert';

import 'package:dio/dio.dart';
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:flutter_ui/core/api_client.dart';
import 'package:flutter_ui/core/app_providers.dart';
import 'package:flutter_ui/core/app_theme.dart';
import 'package:flutter_ui/core/l10n.dart';
import 'package:flutter_ui/core/insights_labels.dart';
import 'package:flutter_ui/core/ui_choices.dart';
import 'package:flutter_ui/features/insights/insights_page.dart';
import 'package:flutter_ui/features/showcase/favorite_grade.dart';

class _Api extends ApiClient {
  _Api() : super(port: 8765, token: '');
  int rev = 1;
  final sizes = <int, int>{};
  bool soloOnly = false;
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
          'Alex': {
            'grade': 2,
            'height': 161,
            'birth': '1990-05-09',
            'cup': 'F',
            'bust': '88',
            'waist': '60',
            'hip': '89',
          },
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
            'bytes': sizes[i] ?? 150000000 * i,
            'year': 2026 - i % 4,
            'date': '${2026 - i % 4}-01-01',
            'minutes': 70,
            'maker': i == 18 ? null : 'Studio ${i % 7}',
            'tags': ['Tag ${i % 6}', 'General'],
            'actresses': ['Alex', if (!soloOnly && i.isEven) 'Blair'],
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
  AppThemeMode? mode,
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
        theme: mode == null
            ? null
            : buildOpenAverTheme(mode, accent: const Color(0xffa78bfa)),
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
    'factual preferences ignore a saved score choice, show counts and restore the choice for titles',
    (tester) async {
      final api = _Api();
      addTearDown(api.dio.close);
      final strings = AppStrings('zh-CN');
      final prefs = UiChoices(
        '{"insights":{"page":1,"preference":"age","weighted":true}}',
      );
      final container = await _open(tester, api, prefs, language: 'zh-CN');
      final picker = find.byKey(const Key('preference-mode'));
      Future<void> centerPicker() async {
        await Scrollable.ensureVisible(tester.element(picker), alignment: .22);
        await tester.pumpAndSettle();
      }

      Future<void> choose(String name) async {
        await centerPicker();
        await tester.tap(picker);
        await tester.pumpAndSettle();
        final choice = find.widgetWithText(ListTile, strings.ix(name));
        await tester.scrollUntilVisible(
          choice,
          190,
          scrollable: find.byType(Scrollable).last,
        );
        await tester.tap(choice);
        await tester.pumpAndSettle();
      }

      for (final key in ['age', 'height', 'cup', 'bust', 'waist', 'hip']) {
        if (key != 'age') await choose(key);
        await centerPicker();
        expect(
          find.descendant(of: picker, matching: find.text(strings.ix(key))),
          findsOneWidget,
        );
        expect(find.byType(ChoiceChip), findsNothing);
        expect(find.text(strings.ix('weight')), findsNothing);
        expect(
          find.text(key == 'age' ? '14 人次' : '1 人'),
          findsOneWidget,
          reason: key,
        );
        final expectedLabel = {
          'age': '30–34 岁',
          'height': '160–164 cm',
          'cup': 'F',
          'bust': '85–89 cm',
          'waist': '60–64 cm',
          'hip': '85–89 cm',
        }[key]!;
        expect(find.text(expectedLabel), findsOneWidget);
        if (key == 'age') {
          expect(find.text('资料不足'), findsWidgets);
          expect(find.text('5 人次'), findsOneWidget);
          await tester.tap(find.text('14 人次'));
          await tester.pumpAndSettle();
          expect(container.read(insightSelectionProvider)!.ids, [
            for (var i = 1; i <= 18; i++)
              if (i % 4 != 0) i,
          ]);
        }
      }
      await tester.tap(find.text('1 人'));
      await tester.pumpAndSettle();
      expect(find.text('Alex'), findsWidgets);
      await tester.binding.handlePopRoute();
      await tester.pumpAndSettle();
      await choose('tag');
      final score = find.widgetWithText(ChoiceChip, strings.ix('score'));
      expect(tester.widget<ChoiceChip>(score).selected, isTrue);
      expect(prefs.read(ChoiceGroup.insights)['weighted'], isTrue);
      expect(find.text('29 分 (14 部)'), findsOneWidget);
    },
  );

  test(
    'shares use a decimal point and distinguish tiny shares from zero or 100',
    () {
      expect(percent(0, 0), '—');
      expect(percent(0, 6), '0%');
      expect(percent(3, 6), '50%');
      expect(percent(1, 3), '33.3%');
      expect(percent(2, 3), '66.7%');
      expect(percent(1, 80), '1.3%');
      expect(percent(1, 5555), '<0.1%');
      expect(percent(5554, 5555), '>99.9%');
      expect(percent(6, 6), '100%');
    },
  );

  testWidgets(
    'overview separates favorites from the percentage and ranks and issues use parentheses',
    (tester) async {
      final api = _Api();
      addTearDown(api.dio.close);
      final prefs = UiChoices('{}');
      await _open(tester, api, prefs, language: 'zh-CN');
      expect(find.text('收藏 14 部'), findsOneWidget);
      expect(find.text('77.8%'), findsOneWidget);
      expect(
        tester.getTopLeft(find.text('收藏 14 部')).dy,
        lessThan(tester.getTopLeft(find.text('77.8%')).dy),
      );
      await _tap(tester, 'insight-ranks');
      expect(find.text('收藏 14 部 (77.8%)'), findsOneWidget);
      await _tap(tester, 'insight-health');
      await tester.scrollUntilVisible(
        find.byKey(const Key('issue-nfo')),
        300,
        scrollable: find.byType(Scrollable).first,
      );
      await tester.pumpAndSettle();
      expect(
        find.descendant(
          of: find.byKey(const Key('issue-nfo')),
          matching: find.text('2 部 (11.1%)'),
        ),
        findsOneWidget,
      );
    },
  );

  testWidgets(
    'rate shows a fraction and score shows points with a film count',
    (tester) async {
      final api = _Api();
      addTearDown(api.dio.close);
      await _open(
        tester,
        api,
        UiChoices('{"insights":{"page":2,"rank":"rate"}}'),
        language: 'zh-CN',
      );
      expect(find.text('14 / 18 (77.8%)'), findsOneWidget);
      await tester.pumpWidget(const SizedBox());
      await _open(
        tester,
        api,
        UiChoices('{"insights":{"page":2,"order":"score"}}'),
        language: 'zh-CN',
      );
      expect(find.text('29 分 (18 部)'), findsOneWidget);
    },
  );

  testWidgets(
    'cast percentages open the matching titles and subtitles are last',
    (tester) async {
      final api = _Api();
      addTearDown(api.dio.close);
      final prefs = UiChoices('{}');
      final container = await _open(tester, api, prefs);
      await _tap(tester, 'media-mode');
      await tester.ensureVisible(find.text('Subtitles').last);
      await tester.pumpAndSettle();
      final positions = [
        for (final label in [
          'Resolution',
          'Minutes',
          'File size',
          'Cast size',
          'Video codec',
          'File format',
          'Subtitles',
        ])
          tester.getTopLeft(find.text(label).last).dy,
      ];
      expect(positions, orderedEquals(positions.toList()..sort()));
      await tester.binding.handlePopRoute();
      await tester.pumpAndSettle();
      await Scrollable.ensureVisible(
        tester.element(find.text('Solo')),
        alignment: .45,
      );
      await tester.pumpAndSettle();
      expect(
        tester.getTopLeft(find.text('Solo')).dy,
        lessThan(tester.getTopLeft(find.text('Multiple credits')).dy),
      );
      expect(find.text('50% (9 videos)'), findsNWidgets(2));
      await tester.tap(find.text('Solo'));
      await tester.pumpAndSettle();
      expect(container.read(insightSelectionProvider)!.ids, [
        for (var i = 1; i <= 18; i += 2) i,
      ]);
      await tester.tap(find.text('Multiple credits'));
      await tester.pumpAndSettle();
      expect(container.read(insightSelectionProvider)!.ids, [
        for (var i = 2; i <= 18; i += 2) i,
      ]);
    },
  );

  testWidgets(
    'file size keeps ascending bands and the correct selection after reopening',
    (tester) async {
      final api = _Api();
      addTearDown(api.dio.close);
      final prefs = UiChoices('{}');
      await _open(tester, api, prefs);
      await _tap(tester, 'media-mode');
      await tester.tap(find.text('File size').last);
      await tester.pumpAndSettle();
      await tester.pumpWidget(const SizedBox());
      final entries = prefs.read(ChoiceGroup.insights);
      expect(entries['media'], 'size');
      final container = await _open(
        tester,
        api,
        UiChoices(jsonEncode({'insights': entries})),
      );
      await tester.scrollUntilVisible(
        find.text('2–4 GB'),
        300,
        scrollable: find.byType(Scrollable).first,
      );
      await Scrollable.ensureVisible(
        tester.element(find.text('1–2 GB')),
        alignment: .45,
      );
      await tester.pumpAndSettle();
      expect(
        tester.getTopLeft(find.text('< 1 GB')).dy,
        lessThan(tester.getTopLeft(find.text('1–2 GB')).dy),
      );
      expect(
        tester.getTopLeft(find.text('1–2 GB')).dy,
        lessThan(tester.getTopLeft(find.text('2–4 GB')).dy),
      );
      expect(find.text('4–8 GB'), findsNothing);
      expect(find.text('≥ 8 GB'), findsNothing);
      expect(find.text('Unknown'), findsNothing);
      await tester.tap(find.text('1–2 GB'));
      await tester.pumpAndSettle();
      expect(container.read(insightSelectionProvider)!.ids, [
        8,
        9,
        10,
        11,
        12,
        13,
        14,
      ]);
    },
  );

  testWidgets('file size shows large and missing totals only when present', (
    tester,
  ) async {
    final api = _Api();
    api.sizes.addAll({
      1: 0,
      2: 8 * 1024 * 1024 * 1024,
      3: 5 * 1024 * 1024 * 1024,
    });
    addTearDown(api.dio.close);
    final container = await _open(
      tester,
      api,
      UiChoices('{"insights":{"media":"size"}}'),
      language: 'zh-CN',
    );
    await tester.scrollUntilVisible(
      find.text('≥ 8 GB'),
      300,
      scrollable: find.byType(Scrollable).first,
    );
    await Scrollable.ensureVisible(
      tester.element(find.text('≥ 8 GB')),
      alignment: .5,
    );
    await tester.pumpAndSettle();
    final positions = [
      for (final label in [
        '< 1 GB',
        '1–2 GB',
        '2–4 GB',
        '4–8 GB',
        '≥ 8 GB',
        '资料不足',
      ])
        tester.getTopLeft(find.text(label).last).dy,
    ];
    expect(positions, orderedEquals(positions.toList()..sort()));
    expect(find.textContaining('所有可见版本'), findsOneWidget);
    expect(find.textContaining('按首选版本统计'), findsNothing);
    await tester.tap(find.text('≥ 8 GB'));
    await tester.pumpAndSettle();
    expect(container.read(insightSelectionProvider)!.ids, [2]);
    await tester.tap(find.text('资料不足').last);
    await tester.pumpAndSettle();
    expect(container.read(insightSelectionProvider)!.ids, [1]);
  });

  testWidgets('a missing cast category stays at zero without opening a list', (
    tester,
  ) async {
    final api = _Api()..soloOnly = true;
    addTearDown(api.dio.close);
    final container = await _open(
      tester,
      api,
      UiChoices('{}'),
      language: 'zh-CN',
    );
    await tester.scrollUntilVisible(
      find.text('多人作品'),
      300,
      scrollable: find.byType(Scrollable).first,
    );
    await Scrollable.ensureVisible(
      tester.element(find.text('多人作品')),
      alignment: .5,
    );
    await tester.pumpAndSettle();
    expect(find.text('100% (18 部)'), findsOneWidget);
    expect(find.text('0% (0 部)'), findsOneWidget);
    expect(find.textContaining('演员名单'), findsOneWidget);
    expect(find.textContaining('按首选版本统计'), findsNothing);
    final empty = find.ancestor(
      of: find.text('多人作品'),
      matching: find.byType(InkWell),
    );
    expect(tester.widget<InkWell>(empty.first).onTap, isNull);
    await tester.tap(find.text('多人作品'));
    await tester.pumpAndSettle();
    expect(container.read(insightSelectionProvider), isNull);
  });

  for (final mode in AppThemeMode.values) {
    testWidgets('grade colors are distinct and shared in $mode', (
      tester,
    ) async {
      final api = _Api();
      addTearDown(api.dio.close);
      await _open(tester, api, UiChoices('{}'), mode: mode);
      await _tap(tester, 'insight-favorites');
      final palette = OpenAverPalette.of(
        tester.element(find.byType(InsightsPage)),
      );
      final light = palette.brightness == Brightness.light;
      final grades = [for (var i = 1; i <= 3; i++) gradeColor(i, light: light)];
      final icons = tester.widgetList<Icon>(
        find.byIcon(Icons.workspace_premium_rounded),
      );
      expect(icons.map((icon) => icon.color), grades);
      expect(grades[1].r, grades[1].g);
      expect(grades[1].r, grades[1].b);
      expect(
        contrastRatio(grades.first, grades.last),
        greaterThan(light ? 1.45 : 2),
      );
      for (var i = 0; i < grades.length; i++) {
        final label = gradeName(AppStrings('en'), i + 1);
        final text = tester.widget<Text>(find.text(label));
        expect(text.style?.color, grades[i]);
        for (final bg in [
          palette.surfaceHigh,
          palette.surface,
          palette.canvas,
        ]) {
          expect(contrastRatio(grades[i], bg), greaterThanOrEqualTo(4.5));
        }
      }
    });
  }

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
            expect(find.textContaining(RegExp(r'\d\s*·\s*\d')), findsNothing);
          }
        }
        expect(api.audits, isEmpty);
        expect(api.reads, isEmpty);
      },
    );
  }
}
