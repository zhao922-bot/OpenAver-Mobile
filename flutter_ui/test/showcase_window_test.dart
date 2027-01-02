import 'package:dio/dio.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:flutter_ui/core/api_client.dart';
import 'package:flutter_ui/core/app_providers.dart';
import 'package:flutter_ui/core/models/video_item.dart';
import 'package:flutter_ui/core/ui_choices.dart';
import 'package:flutter_ui/features/showcase/video_detail_sheet.dart';
import 'package:flutter_ui/features/showcase/showcase_page.dart';

class _Pages extends ApiClient {
  _Pages() : super(port: 8765, token: '');
  final pages = <int>[];
  final library = List.generate(3000, (i) => 'item-$i');
  String? anchor;
  bool removeOnRefresh = false;

  @override
  Future<Map<String, dynamic>> getJson(
    String path, {
    Map<String, dynamic>? queryParameters,
    CancelToken? cancelToken,
  }) async {
    if (path != '/api/showcase/videos') return {};
    final p = queryParameters!['page'] as int;
    final n = queryParameters['per_page'] as int;
    pages.add(p);
    if (queryParameters['anchor_path'] case final String value) {
      anchor = value;
      if (removeOnRefresh) library.remove(value);
    }
    return {
      'success': true,
      'page': p,
      'total': library.length,
      'per_page': n,
      'paged': true,
      'total_pages': (library.length / n).ceil(),
      'anchor_index': library.indexOf(anchor ?? ''),
      'videos': [
        for (final key in library.skip((p - 1) * n).take(n))
          {'path': key, 'title': key, 'number': key},
      ],
    };
  }
}

void main() {
  testWidgets(
    'detail crosses the previous window boundary with absolute numbering',
    (tester) async {
      final api = _Pages();
      addTearDown(api.dio.close);
      VideoItem film(int n) => VideoItem.fromJson({
        'path': 'movie-$n',
        'title': 'Test $n',
        'number': 'FILM-$n',
      });
      var requests = 0;
      await tester.pumpWidget(
        ProviderScope(
          overrides: [apiClientProvider.overrideWithValue(api)],
          child: MaterialApp(
            home: VideoDetailPage(
              videos: [film(46), film(47)],
              firstIndex: 45,
              totalVideos: 47,
              initialIndex: 0,
              onVideoUpdated: (_) {},
              onVideoDeleted: (_) {},
              onSelectActress: (_) {},
              loadPreviousVideos: () async {
                requests++;
                return [for (int i = 1; i <= 45; i++) film(i)];
              },
            ),
          ),
        ),
      );
      await tester.pumpAndSettle();
      expect(find.text('46 / 47'), findsOneWidget);
      await tester.fling(find.byType(PageView), const Offset(580, 0), 1000);
      await tester.pumpAndSettle();
      expect(find.text('45 / 47'), findsOneWidget);
      expect(find.text('FILM-45'), findsWidgets);
      expect(requests, 1);
      await tester.fling(find.byType(PageView), const Offset(-580, 0), 1000);
      await tester.pumpAndSettle();
      expect(find.text('46 / 47'), findsOneWidget);
    },
  );

  testWidgets('list mode reanchors and can jump directly to the start', (
    tester,
  ) async {
    const bridge = MethodChannel('dev.openaver.mobile/bridge');
    final messenger =
        TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
    messenger.setMockMethodCallHandler(bridge, (_) async => null);
    addTearDown(() => messenger.setMockMethodCallHandler(bridge, null));
    final api = _Pages();
    addTearDown(api.dio.close);
    await tester.pumpWidget(
      ProviderScope(
        overrides: [
          apiClientProvider.overrideWithValue(api),
          uiChoicesProvider.overrideWithValue(
            UiChoices('{"browse":{"list":true,"sort":"random","seed":41}}'),
          ),
        ],
        child: const MaterialApp(home: ShowcasePage()),
      ),
    );
    await tester.pumpAndSettle();
    final list = tester
        .widgetList<ListView>(find.byType(ListView))
        .firstWhere((v) => v.controller != null)
        .controller!;
    for (var page = 2; page <= 12; page++) {
      list.jumpTo(list.position.maxScrollExtent);
      await tester.pumpAndSettle();
    }
    expect(api.pages.last, 12);
    final pos = list.offset;
    api.pages.clear();
    await tester
        .widget<RefreshIndicator>(find.byType(RefreshIndicator))
        .onRefresh();
    await tester.pumpAndSettle();
    expect(api.pages.length, lessThanOrEqualTo(4));
    expect(list.offset, closeTo(pos, 2));
    expect(find.text(api.anchor!), findsWidgets);
    api.pages.clear();
    list.jumpTo(0);
    await tester.pumpAndSettle();
    expect(api.pages, unorderedEquals([1, 2]));
    expect(find.text('item-0'), findsWidgets);
    expect(list.offset, 0);
  });

  for (final removed in [false, true]) {
    testWidgets(
      'deep window preserves offset and loads earlier pages, anchor removed=$removed',
      (tester) async {
        const bridge = MethodChannel('dev.openaver.mobile/bridge');
        final messenger =
            TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
        messenger.setMockMethodCallHandler(bridge, (_) async => null);
        addTearDown(() => messenger.setMockMethodCallHandler(bridge, null));
        final api = _Pages();
        addTearDown(api.dio.close);
        await tester.pumpWidget(
          ProviderScope(
            overrides: [apiClientProvider.overrideWithValue(api)],
            child: const MaterialApp(home: ShowcasePage()),
          ),
        );
        await tester.pumpAndSettle();
        final grid = tester
            .widget<CustomScrollView>(find.byType(CustomScrollView).last)
            .controller!;
        for (var page = 2; page <= 55; page++) {
          grid.jumpTo(grid.position.maxScrollExtent);
          await tester.pumpAndSettle();
        }
        expect(api.pages.last, 55);
        final before = grid.position.pixels;
        api.pages.clear();
        api.removeOnRefresh = removed;
        final refresh = tester
            .widget<RefreshIndicator>(find.byType(RefreshIndicator))
            .onRefresh;
        await refresh();
        await tester.pumpAndSettle();
        expect(api.pages.length, lessThanOrEqualTo(4));
        expect(api.pages, containsAll([1, 53, 54, 55]));
        expect(grid.position.pixels, closeTo(before, 2));
        final number = int.parse(api.anchor!.split('-').last);
        final shown = 'item-${number + (removed ? 1 : 0)}';
        expect(find.text(shown), findsWidgets);
        if (removed) expect(find.text(api.anchor!), findsNothing);
        api.pages.clear();
        grid.jumpTo(before * 52 / 54);
        await tester.pumpAndSettle();
        expect(api.pages, contains(52));
        expect(api.pages, isNot(contains(2)));
        grid.jumpTo(before);
        await tester.pumpAndSettle();
        expect(find.text(shown), findsWidgets);
        grid.jumpTo(grid.position.maxScrollExtent);
        await tester.pumpAndSettle();
        expect(api.pages, contains(56));
        api.pages.clear();
        grid.jumpTo(0);
        await tester.pumpAndSettle();
        expect(api.pages, unorderedEquals([1, 2]));
        expect(find.text('item-0'), findsWidgets);
      },
    );
  }
}
