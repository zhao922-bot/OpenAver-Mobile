import 'dart:convert';

import 'package:dio/dio.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:flutter_ui/core/api_client.dart';
import 'package:flutter_ui/core/app_providers.dart';
import 'package:flutter_ui/core/l10n.dart';
import 'package:flutter_ui/core/native_bridge.dart';
import 'package:flutter_ui/features/scanner/metadata_source_sheet.dart';
import 'package:flutter_ui/features/showcase/showcase_page.dart';

class _Api extends ApiClient {
  _Api() : super(port: 8765, token: 'test');

  final calls = <Map<String, dynamic>>[];
  bool jableAvailable = true;

  @override
  Future<Map<String, dynamic>> getJson(
    String path, {
    Map<String, dynamic>? queryParameters,
    CancelToken? cancelToken,
  }) async {
    if (path.endsWith('/sources')) {
      return {
        'success': true,
        'sources': {
          for (final field in MetadataField.values)
            field.name: [
              {'id': 'dmm', 'label': 'DMM'},
              if (jableAvailable) {'id': 'jable', 'label': 'Jable'},
            ],
        },
      };
    }
    if (path.endsWith('/videos')) calls.add({...?queryParameters});
    return {
      'success': true,
      'videos': [],
      'total': 0,
      'page': 1,
      'total_pages': 1,
    };
  }
}

class _Locale extends LocaleNotifier {
  @override
  String build() => 'en';
}

void main() {
  const bridge = MethodChannel('dev.openaver.mobile/bridge');
  late _Api api;
  late String stored;
  final strings = AppStrings('en');

  setUp(() {
    api = _Api();
    stored = '';
    final messenger =
        TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
    messenger.setMockMethodCallHandler(bridge, (call) async {
      if (call.method == 'saveUiChoices') {
        stored = call.arguments['json'] as String;
      }
      return null;
    });
    addTearDown(() => messenger.setMockMethodCallHandler(bridge, null));
  });

  Future<void> boot(WidgetTester tester, Widget child) async {
    await tester.pumpWidget(const SizedBox());
    final container = ProviderContainer(
      overrides: [
        apiClientProvider.overrideWithValue(api),
        localeProvider.overrideWith(_Locale.new),
      ],
    );
    addTearDown(container.dispose);
    container
        .read(bootstrapProvider.notifier)
        .setBootstrap(
          BootstrapInfo.fromMap({'ready': true, 'uiChoices': stored}),
        );
    await tester.pumpWidget(
      UncontrolledProviderScope(
        container: container,
        child: MaterialApp(home: child),
      ),
    );
    await tester.pumpAndSettle();
  }

  Future<void> tap(WidgetTester tester, Finder finder) async {
    await tester.ensureVisible(finder);
    await tester.tap(finder);
    await tester.pumpAndSettle();
  }

  testWidgets(
    'browse choices survive a cold start and restore before the first query',
    (tester) async {
      await boot(tester, const ShowcasePage());
      await tap(tester, find.text('Favorites'));
      await tap(tester, find.byKey(const Key('featured-videos')));
      await tap(tester, find.byTooltip(strings.gradeFilter));
      await tap(tester, find.text(strings.gradeGte));
      await tap(tester, find.text(strings.gradeSilver));
      await tap(tester, find.byIcon(Icons.tune_rounded));
      await tap(tester, find.text(strings.sortTitle));
      await tap(tester, find.byIcon(Icons.tune_rounded));
      await tap(tester, find.text(strings.sortAsc));
      await tap(tester, find.byTooltip('Quality'));
      await tap(tester, find.text('4K').last);
      await tap(tester, find.byIcon(Icons.tune_rounded));
      await tap(tester, find.text(strings.columnsCount(4)));
      await tap(tester, find.byIcon(Icons.tune_rounded));
      await tap(tester, find.text(strings.viewList));
      api.calls.clear();
      await boot(tester, const ShowcasePage());
      final request = api.calls.single;
      expect(request['sort'], 'title');
      expect(request['order'], 'asc');
      expect(request['quality'], '4K');
      expect(request['favorites_only'], true);
      expect(request['favorite_tier'], 'silver');
      expect(request['favorite_op'], 'gte');
      await tap(tester, find.byIcon(Icons.tune_rounded));
      expect(
        tester
            .widget<SegmentedButton<bool>>(find.byType(SegmentedButton<bool>))
            .selected,
        {true},
      );
      await tap(tester, find.text(strings.viewGrid));
      await tap(tester, find.byIcon(Icons.tune_rounded));
      expect(
        tester
            .widget<SegmentedButton<int?>>(find.byType(SegmentedButton<int?>))
            .selected,
        {4},
      );
    },
  );

  testWidgets(
    'restores actress favorites and tolerates invalid or obsolete choices',
    (tester) async {
      stored = 'not JSON';
      await boot(tester, const ShowcasePage());
      expect(api.calls.single['sort'], 'date');
      stored = jsonEncode({
        'browse': {
          'sort': 'broken',
          'quality': '16K',
          'columns': 99,
          'grade': -1,
        },
      });
      api.calls.clear();
      await boot(tester, const ShowcasePage());
      expect(api.calls.single['sort'], 'date');
      expect(api.calls.single, isNot(contains('quality')));
      await tap(tester, find.text('Favorites'));
      await tap(tester, find.byKey(const Key('featured-actresses')));
      api.calls.clear();
      await boot(tester, const ShowcasePage());
      expect(api.calls, isEmpty);
      expect(tester.widget<FilterChip>(find.widgetWithText(FilterChip, 'Favorite actresses')).selected,isTrue);
      expect(tester.widget<FilterChip>(find.widgetWithText(FilterChip, 'Actresses')).selected,isFalse);
      expect(find.byTooltip('Quality'),findsNothing);
    },
  );

  testWidgets(
    'random keeps its seed and returning to All clears categories, not display preferences',
    (tester) async {
      await boot(tester, const ShowcasePage());
      await tap(tester, find.byIcon(Icons.tune_rounded));
      await tap(tester, find.text('Random'));
      final seed = api.calls.last['random_seed'];
      expect(seed, isA<int>());
      await tap(tester, find.text('Favorites'));
      await tap(tester, find.byKey(const Key('featured-videos')));
      await boot(tester, const ShowcasePage());
      expect(api.calls.last['random_seed'], seed);
      await tap(tester, find.textContaining(strings.allVideos).first);
      await boot(tester, const ShowcasePage());
      expect(api.calls.last, isNot(contains('favorites_only')));
      expect(api.calls.last['random_seed'], seed);
    },
  );

  testWidgets('actress order, random seed, columns and both grade filters survive restart independently', (tester) async {
    await boot(tester,const ShowcasePage());
    await tap(tester,find.text('Favorites'));
    await tap(tester,find.byKey(const Key('featured-videos')));
    await tap(tester,find.byTooltip(strings.gradeFilter));
    await tap(tester,find.text('Silver'));
    await tap(tester,find.text('Favorite videos'));
    await tap(tester,find.byKey(const Key('featured-actresses')));
    await tap(tester,find.byTooltip(strings.gradeFilter));
    await tap(tester,find.text('Bronze'));
    await tap(tester,find.byIcon(Icons.tune_rounded));
    await tap(tester,find.text('Random'));
    await tap(tester,find.text(strings.columnsCount(4)));
    await tap(tester,find.text('Apply'));
    final settings = jsonDecode(stored)['actressDisplay'];
    final seed = settings['seed'];
    expect(settings['columns'],4);
    expect(settings['sort'],'random');
    expect(seed,isPositive);
    api.calls.clear();
    await boot(tester,const ShowcasePage());
    expect(api.calls,isEmpty);
    expect(find.text('Favorite actresses'), findsOneWidget);
    expect(find.text('Bronze'), findsOneWidget);
    await tap(tester,find.byIcon(Icons.tune_rounded));
    await tap(tester,find.text('Shuffle again'));
    await tap(tester,find.text('Apply'));
    expect(jsonDecode(stored)['actressDisplay']['seed'],isNot(seed));
    await tap(tester,find.text('Favorite actresses'));
    await tap(tester,find.byKey(const Key('featured-videos')));
    expect(api.calls.last['sort'],'date');
    expect(api.calls.last['favorite_tier'],'silver');
    expect(api.calls.last, isNot(contains('random_seed')));
    expect(find.text('Silver'),findsOneWidget);
  });

  SourceSelection? submitted;
  Future<void> sheet(WidgetTester tester, {bool single = false}) async {
    await boot(
      tester,
      Scaffold(
        body: Builder(
          builder: (context) => TextButton(
            onPressed: () async => submitted = await showModalBottomSheet<SourceSelection>(
              context: context,
              isScrollControlled: true,
              builder: (_) => MetadataSourceSheet(
                api: api,
                strings: strings,
                videoLabel: single ? 'Sample' : null,
              ),
            ),
            child: const Text('open'),
          ),
        ),
      ),
    );
    await tap(tester, find.text('open'));
  }

  String? value(WidgetTester t, String field) =>
      t.state<FormFieldState<String>>(find.byKey(ValueKey(field))).value;

  Future<void> choose(WidgetTester tester, String field, String label) async {
    await tap(tester, find.byKey(ValueKey(field)));
    await tap(tester, find.text(label).last);
  }

  testWidgets('Jable uses the normal verification flow and keeps the selected source', (tester) async {
    final check = find.byKey(const Key('metadata-verify-jable'));
    await sheet(tester, single: true);
    expect(check, findsNothing);
    await choose(tester, 'tags', 'Jable');
    expect(check, findsNothing);
    await tap(tester, find.text(strings.replaceSelectedFields));
    expect(submitted!.request, {'sources': {'tags': 'jable'}});
    await sheet(tester, single: true);
    expect(value(tester, 'tags'), 'jable');
    expect(check, findsNothing);
    await choose(tester, 'tags', 'DMM');
    expect(check, findsNothing);
  });

  testWidgets('complete-title check requires a separate opt-in for each batch', (tester) async {
    final check = find.byKey(const Key('metadata-review-all'));
    await sheet(tester);
    expect(check, findsNothing);
    await choose(tester, 'plot', 'DMM');
    expect(tester.widget<CheckboxListTile>(check).value, isFalse);
    await tap(tester, check);
    await tap(tester, find.text(strings.runMetadataBackfill));
    expect(submitted!.request, {
      'sources': {'plot': 'dmm'},
      'include_details': true,
      'review_all_titles': true,
    });
    await sheet(tester);
    expect(tester.widget<CheckboxListTile>(check).value, isFalse);
    await tap(tester, check);
    await tap(tester, find.byKey(const Key('metadata-include-details')));
    expect(check, findsNothing);
    await tap(tester, find.text(strings.runMetadataBackfill));
    expect(submitted!.request, {'sources': {'plot': 'dmm'}});
    await sheet(tester, single: true);
    await choose(tester, 'plot', 'DMM');
    expect(check, findsNothing);
  });

  testWidgets('synopsis supplements default on and remember each picker independently', (tester) async {
    final extra = find.byKey(const Key('metadata-include-details'));
    await sheet(tester);
    expect(extra, findsNothing);
    await choose(tester, 'plot', 'DMM');
    expect(tester.widget<SwitchListTile>(extra).value, isTrue);
    await tap(tester, extra);
    await tap(tester, find.text(strings.runMetadataBackfill));
    expect(submitted!.request, {'sources': {'plot': 'dmm'}});
    await sheet(tester);
    expect(tester.widget<SwitchListTile>(extra).value, isFalse);
    await choose(tester, 'plot', strings.skipField);
    expect(extra, findsNothing);
    await tap(tester, find.byType(CloseButton));
    await sheet(tester, single: true);
    await choose(tester, 'plot', 'DMM');
    await tap(tester, find.text(strings.replaceSelectedFields));
    expect(submitted!.request, {'sources': {'plot': 'dmm'}, 'include_details': true});
  });

  testWidgets('a saved source can be cleared explicitly even while unavailable', (tester) async {
    await sheet(tester, single: true);
    await choose(tester, 'tags', 'Jable');
    await tap(tester, find.text('Save choices only'));
    api.jableAvailable = false;
    await sheet(tester, single: true);
    expect(find.textContaining('Your saved source is unavailable'), findsOneWidget);
    await choose(tester, 'tags', strings.skipField);
    expect(find.textContaining('Your saved source is unavailable'), findsNothing);
    await tap(tester, find.text('Save choices only'));
    api.jableAvailable = true;
    await sheet(tester, single: true);
    expect(value(tester, 'tags'), '');
  });

  testWidgets('can save defaults without applying any operation, including skip all', (tester) async {
    await sheet(tester);
    await choose(tester, 'tags', 'Jable');
    await tap(tester,find.text('Save choices only'));
    expect(submitted,isNull);
    await sheet(tester);
    expect(value(tester,'tags'),'jable');
    await choose(tester,'tags',strings.skipField);
    await tap(tester,find.text('Save choices only'));
    expect(submitted,isNull);
    await sheet(tester);
    expect(value(tester,'tags'),'');
  });

  testWidgets(
    'batch and rescrape remember independent choices, skip, cancellation and missing sources',
    (tester) async {
      await sheet(tester);
      await choose(tester, 'tags', 'Jable');
      await choose(tester, 'cover', 'DMM');
      await tap(tester, find.text(strings.runMetadataBackfill));
      await sheet(tester, single: true);
      expect(value(tester, 'tags'), '');
      await choose(tester, 'plot', 'DMM');
      await tap(tester, find.text(strings.replaceSelectedFields));
      await sheet(tester);
      expect(value(tester, 'tags'), 'jable');
      expect(value(tester, 'cover'), 'dmm');
      expect(value(tester, 'plot'), '');
      await choose(tester, 'tags', 'DMM');
      await tap(tester, find.byType(CloseButton));
      await sheet(tester);
      expect(value(tester, 'tags'), 'jable');
      api.jableAvailable = false;
      await sheet(tester);
      expect(value(tester, 'tags'), '');
      expect(value(tester, 'cover'), 'dmm');
      await tap(tester, find.text(strings.runMetadataBackfill));
      expect(submitted!.request, {'sources': {'cover': 'dmm'}});
      api.jableAvailable = true;
      await sheet(tester);
      expect(value(tester, 'tags'), 'jable');
      await choose(tester, 'tags', strings.skipField);
      await tap(tester, find.text(strings.runMetadataBackfill));
      await sheet(tester);
      expect(value(tester, 'tags'), '');
      await sheet(tester, single: true);
      expect(value(tester, 'plot'), 'dmm');
      expect(value(tester, 'tags'), '');
      expect(stored, isNot(contains('Sample')));
    },
  );
}
