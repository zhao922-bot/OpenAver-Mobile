import 'dart:async';

import 'package:dio/dio.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:flutter_ui/core/api_client.dart';
import 'package:flutter_ui/core/app_providers.dart';
import 'package:flutter_ui/core/l10n.dart';
import 'package:flutter_ui/core/models/search_models.dart';
import 'package:flutter_ui/core/models/video_item.dart';
import 'package:flutter_ui/features/search/search_page.dart';
import 'package:flutter_ui/features/search/search_result_detail_page.dart';
import 'package:flutter_ui/features/showcase/video_detail_sheet.dart';

final _strings = AppStrings('en');
const _number = 'SYN-101';
const _title = 'Synthetic search result';
const _first = 'file:///library/first/SYN-101-CD1.mp4';
const _firstSecondPart = 'file:///library/first/SYN-101-CD2.mp4';
const _second = 'file:///library/second/SYN-101-CD1.mp4';
const _secondSecondPart = 'file:///library/second/SYN-101-CD2.mp4';
const _bridge = MethodChannel('dev.openaver.mobile/bridge');

const _searchResult = SseEvent({
  'type': 'result',
  'data': [
    {'number': 'syn-101', 'title': _title},
  ],
});

class _ClientRevision extends Notifier<int> {
  @override
  int build() => 0;

  void advance() => state++;
}

final _clientRevision = NotifierProvider<_ClientRevision, int>(
  _ClientRevision.new,
);

class _FixtureApi extends ApiClient {
  _FixtureApi({required this.onRequest, super.port = 8765}) : super(token: '') {
    dio.interceptors.add(
      InterceptorsWrapper(
        onRequest: (options, handler) async {
          final data = await onRequest(options);
          final statusCode = identical(data, _unavailable)
              ? 503
              : identical(data, _notFound)
              ? 404
              : 200;
          final response = Response<dynamic>(
            requestOptions: options,
            statusCode: statusCode,
            data: data,
          );
          if (statusCode == 503) {
            handler.reject(
              DioException.badResponse(
                statusCode: statusCode,
                requestOptions: options,
                response: response,
              ),
            );
          } else {
            handler.resolve(response);
          }
        },
      ),
    );
    addTearDown(dio.close);
  }

  final FutureOr<Object> Function(RequestOptions options) onRequest;
  Stream<SseEvent> searchResults = const Stream.empty();

  @override
  Stream<SseEvent> streamSse(
    String path, {
    String method = 'GET',
    Map<String, dynamic>? queryParameters,
    Object? data,
    CancelToken? cancelToken,
  }) {
    expect(path, '/api/search/stream');
    return searchResults;
  }
}

const _notFound = {'success': false, 'error': 'Video not found'};
const _unavailable = {'error': 'Local status temporarily unavailable'};
const _missingFavorite = {
  'success': true,
  'changed': 0,
  'results': [
    {'path': _first, 'ok': false, 'reason': 'not_found'},
  ],
};

Map<String, dynamic> _group(String path, String secondPart) => {
  'path': path,
  'paths': [path, secondPart],
  'part_tokens': ['CD1', 'CD2'],
};

Map<String, dynamic> _status(List<Map<String, dynamic>> groups) => {
  _number: groups.isEmpty
      ? {'exists': false}
      : {
          'exists': true,
          'count': groups.length,
          'paths': groups.expand((group) => group['paths'] as List).toList(),
          'playback': groups.first,
          'groups': groups,
        },
};

Map<String, dynamic> _video(String path) => {
  'path': path,
  'number': _number,
  'title': 'Local video',
};

Object _defaultResponse(RequestOptions opts) => switch (opts.path) {
  '/api/wishlist' => const [],
  '/api/showcase/video/plot' => {'success': true, 'plot': ''},
  _ => <String, dynamic>{},
};

Future<ProviderContainer> _startApp(
  WidgetTester tester,
  List<_FixtureApi> clients,
  Widget home,
) async {
  tester.view.physicalSize = const Size(850, 1500);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
  await tester.pumpWidget(
    ProviderScope(
      overrides: [
        apiClientProvider.overrideWith(
          (ref) => clients[ref.watch(_clientRevision)],
        ),
        stringsProvider.overrideWithValue(_strings),
      ],
      child: MaterialApp(home: home),
    ),
  );
  await tester.pumpAndSettle();
  return ProviderScope.containerOf(tester.element(find.byWidget(home)));
}

Future<void> _submitSearch(WidgetTester tester) async {
  await tester.enterText(find.byType(TextField), _number);
  await tester.testTextInput.receiveAction(TextInputAction.search);
  await tester.pump();
}

Future<void> _tapText(WidgetTester tester, String label) async {
  final finder = find.text(label);
  await tester.ensureVisible(finder);
  await tester.tap(finder);
  await tester.pumpAndSettle();
}

Future<void> _confirmRemoval(WidgetTester tester) async {
  await _tapText(tester, _strings.removeFromDb);
  await tester.tap(find.widgetWithText(FilledButton, _strings.confirmRemove));
  await tester.pumpAndSettle();
}

Widget _videoLauncher({
  required ValueChanged<VideoItem> onUpdated,
  required ValueChanged<String> onDeleted,
  List<VideoItem>? videos,
}) => Builder(
  builder: (context) => Scaffold(
    body: TextButton(
      onPressed: () => Navigator.of(context).push(
        MaterialPageRoute<void>(
          builder: (_) => VideoDetailPage(
            videos: videos ?? [VideoItem.fromJson(_video(_first))],
            initialIndex: 0,
            onVideoUpdated: onUpdated,
            onVideoDeleted: onDeleted,
            onSelectActress: (_) {},
          ),
        ),
      ),
      child: const Text('Open video'),
    ),
  ),
);

void main() {
  testWidgets(
    'R3-M6 keeps known surviving parts on a failed refresh and rejects an older read',
    (tester) async {
      final initial = _status([
        _group(_first, _firstSecondPart),
        _group(_second, _secondSecondPart),
      ]);
      final delayedStatus = Completer<Map<String, dynamic>>();
      final lookups = <String>[];
      final opened = <String>[];
      final deleted = <String>[];
      final api = _FixtureApi(
        onRequest: (opts) {
          switch (opts.path) {
            case '/api/search/local-status':
              lookups.add(opts.queryParameters['numbers'] as String);
              if (lookups.length == 2) return delayedStatus.future;
              if (deleted.isEmpty) return initial;
              // Exercise both a failed request and a response missing the number.
              return deleted.length == 1 ? _unavailable : <String, dynamic>{};
            case '/api/showcase/video':
              final path = opts.queryParameters['path'] as String;
              if (opts.method == 'DELETE') {
                deleted.add(path);
                return {'deleted': 2};
              }
              opened.add(path);
              return {'success': true, 'video': _video(path)};
            default:
              return _defaultResponse(opts);
          }
        },
      );
      final results = StreamController<SseEvent>();
      api.searchResults = results.stream;
      final messenger =
          TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
      final playerCalls = <MethodCall>[];
      messenger.setMockMethodCallHandler(_bridge, (call) async {
        playerCalls.add(call);
        return null;
      });
      addTearDown(() => messenger.setMockMethodCallHandler(_bridge, null));
      await _startApp(tester, [api], const SearchPage());
      await _submitSearch(tester);
      results.add(_searchResult);
      await tester.pump(const Duration(milliseconds: 16));
      await tester.pump(const Duration(milliseconds: 16));
      expect(lookups, [_number]);
      expect(find.text(_strings.playLabel), findsOneWidget);
      results.add(_searchResult);
      unawaited(results.close());
      await tester.pumpAndSettle();
      expect(lookups, [_number, _number]);

      await _tapText(tester, _title);
      await _tapText(tester, _strings.viewInLibrary);
      await _confirmRemoval(tester);
      expect(deleted, [_first]);
      expect(lookups, [_number, _number, _number]);
      delayedStatus.complete(initial);
      await tester.pumpAndSettle();

      expect(find.text(_strings.builtinPlayer), findsOneWidget);
      await _tapText(tester, _strings.externalPlayer);
      final call = playerCalls.singleWhere(
        (call) => call.method == 'openExternalPlayer',
      );
      expect(call.arguments['path'], _second);
      expect(call.arguments['parts'], contains(_secondSecondPart));
      await tester.pageBack();
      await tester.pumpAndSettle();
      expect(find.text(_strings.playLabel), findsOneWidget);

      await _tapText(tester, _title);
      await _tapText(tester, _strings.viewInLibrary);
      expect(opened, [_first, _second]);
      await _confirmRemoval(tester);
      expect(deleted, [_first, _second]);
      expect(lookups, List.filled(4, _number));
      expect(find.byType(SearchResultDetailPage), findsOneWidget);
      expect(find.text(_strings.viewInLibrary), findsNothing);
      expect(find.text(_strings.addWishlist), findsOneWidget);
      await tester.pageBack();
      await tester.pumpAndSettle();
      expect(find.text(_strings.playLabel), findsNothing);
      expect(find.text(_strings.addWishlist), findsOneWidget);
    },
  );

  testWidgets(
    'R3-M6 ignores an edition removal delivered by a replaced client',
    (tester) async {
      final removal = Completer<Map<String, dynamic>>();
      var oldReads = 0;
      final oldApi = _FixtureApi(
        onRequest: (opts) {
          switch (opts.path) {
            case '/api/search/local-status':
              oldReads++;
              return _status([_group(_first, _firstSecondPart)]);
            case '/api/showcase/video':
              return opts.method == 'DELETE'
                  ? removal.future
                  : {'success': true, 'video': _video(_first)};
            default:
              return _defaultResponse(opts);
          }
        },
      )..searchResults = Stream.value(_searchResult);
      var newReads = 0;
      final newApi = _FixtureApi(
        port: 8766,
        onRequest: (opts) {
          if (opts.path == '/api/search/local-status') {
            newReads++;
            return _status([_group(_second, _secondSecondPart)]);
          }
          return _defaultResponse(opts);
        },
      )..searchResults = Stream.value(_searchResult);
      final container = await _startApp(tester, [
        oldApi,
        newApi,
      ], const SearchPage());
      await _submitSearch(tester);
      await tester.pumpAndSettle();
      await _tapText(tester, _title);
      await _tapText(tester, _strings.viewInLibrary);
      await _confirmRemoval(tester);

      container.read(_clientRevision.notifier).advance();
      await tester.pumpAndSettle();
      await tester.pageBack();
      await tester.pumpAndSettle();
      await tester.pageBack();
      await tester.pumpAndSettle();
      await _submitSearch(tester);
      await tester.pumpAndSettle();
      removal.complete({'deleted': 2});
      await tester.pumpAndSettle();
      expect(oldReads, 1);
      expect(newReads, 1);
      expect(container.read(libraryRevisionProvider), 0);
      expect(find.text(_strings.playLabel), findsOneWidget);
      await _tapText(tester, _title);
      final detail = tester.widget<SearchResultDetailPage>(
        find.byType(SearchResultDetailPage),
      );
      expect(detail.localStatus[_number]?.primaryPath, _second);
    },
  );

  testWidgets(
    'R3-L1 checks acknowledgement for the submitted path and refreshes a missing record',
    (tester) async {
      final updated = <VideoItem>[];
      final deleted = <String>[];
      final missing = Completer<Object>();
      var ratingRequests = 0;
      var refreshes = 0;
      final api = _FixtureApi(
        onRequest: (opts) {
          if (opts.path == '/api/user-rating') {
            ratingRequests++;
            expect(opts.data, {
              'file_path': _first,
              'picked': true,
              'tier': 'gold',
            });
            return {
              'success': true,
              'picked': true,
              'changed': ratingRequests == 1 ? 1 : 0,
              'results': [
                if (ratingRequests == 1)
                  {'path': _second, 'ok': true}
                else
                  {'path': _first, 'ok': false, 'reason': 'not_found'},
              ],
            };
          }
          if (opts.path == '/api/showcase/video') {
            expect(opts.queryParameters['path'], _first);
            refreshes++;
            return missing.future;
          }
          return _defaultResponse(opts);
        },
      );
      await _startApp(tester, [
        api,
      ], _videoLauncher(onUpdated: updated.add, onDeleted: deleted.add));
      await _tapText(tester, 'Open video');
      final heart = find.byIcon(Icons.favorite_border_rounded);
      await tester.tap(heart);
      await tester.pumpAndSettle();
      await _tapText(tester, _strings.gradeGold);
      expect(find.text(_strings.saveFailed), findsOneWidget);
      expect(updated, isEmpty);
      expect(heart, findsOneWidget);

      await tester.tap(heart);
      await tester.pumpAndSettle();
      await _tapText(tester, _strings.gradeGold);
      expect(refreshes, 1);
      expect(heart, findsOneWidget);
      expect(updated, isEmpty);
      missing.complete(_notFound);
      await tester.pumpAndSettle();
      expect(deleted, [_first]);
      expect(find.byType(VideoDetailPage), findsNothing);
      expect(updated, isEmpty);
    },
  );

  testWidgets(
    'R3-L1 removes only the covered detail route on a missing favorite',
    (tester) async {
      final deleted = <String>[];
      final missing = Completer<Object>();
      final api = _FixtureApi(
        onRequest: (opts) => switch (opts.path) {
          '/api/user-rating' => _missingFavorite,
          '/api/showcase/video' => missing.future,
          _ => _defaultResponse(opts),
        },
      );
      await _startApp(tester, [
        api,
      ], _videoLauncher(onUpdated: (_) {}, onDeleted: deleted.add));
      await _tapText(tester, 'Open video');
      await tester.tap(find.byIcon(Icons.favorite_border_rounded));
      await tester.pumpAndSettle();
      await _tapText(tester, _strings.gradeGold);

      // Cover the detail route without starting native playback in the fixture.
      final detailContext = tester.element(find.byType(VideoDetailPage));
      final navigator = Navigator.of(detailContext);
      unawaited(
        navigator.push(
          MaterialPageRoute<void>(
            builder: (_) =>
                Scaffold(appBar: AppBar(title: const Text('Other route'))),
          ),
        ),
      );
      await tester.pumpAndSettle();
      missing.complete(_notFound);
      await tester.pumpAndSettle();

      expect(deleted, [_first]);
      expect(find.text('Other route'), findsOneWidget);
      expect(find.byType(VideoDetailPage, skipOffstage: false), findsNothing);
      navigator.pop();
      await tester.pumpAndSettle();
      expect(find.text('Open video'), findsOneWidget);
    },
  );

  testWidgets('R3-L1 keeps the visible video when an earlier page is removed', (
    tester,
  ) async {
    final deleted = <String>[];
    final missing = Completer<Object>();
    final api = _FixtureApi(
      onRequest: (opts) => switch (opts.path) {
        '/api/user-rating' => _missingFavorite,
        '/api/showcase/video' => missing.future,
        _ => _defaultResponse(opts),
      },
    );
    final videos = [
      VideoItem.fromJson(_video(_first)),
      VideoItem.fromJson({
        ..._video(_second),
        'number': 'SYN-102',
        'title': 'Keep this video',
      }),
      VideoItem.fromJson({..._video(_secondSecondPart), 'number': 'SYN-103'}),
    ];
    await _startApp(
      tester,
      [api],
      _videoLauncher(videos: videos, onUpdated: (_) {}, onDeleted: deleted.add),
    );
    await _tapText(tester, 'Open video');
    await tester.tap(find.byIcon(Icons.favorite_border_rounded));
    await tester.pumpAndSettle();
    await _tapText(tester, _strings.gradeGold);
    final pages = find.byType(PageView);
    await tester.drag(pages, const Offset(-700, 0));
    await tester.pumpAndSettle();
    final currentTitle = find.descendant(
      of: find.byType(AppBar),
      matching: find.text('SYN-102'),
    );
    expect(currentTitle, findsOneWidget);

    missing.complete(_notFound);
    await tester.pumpAndSettle();
    expect(deleted, [_first]);
    expect(currentTitle, findsOneWidget);
    expect(find.text('Keep this video').hitTestable(), findsOneWidget);
    expect(find.text('1 / 2'), findsOneWidget);

    await tester.drag(pages, const Offset(-700, 0));
    await tester.pumpAndSettle();
    expect(
      find.descendant(of: find.byType(AppBar), matching: find.text('SYN-103')),
      findsOneWidget,
    );
  });

  for (final alreadySaved in [false, true]) {
    testWidgets(
      'AI title retranslation keeps the original and previous result '
      '(after reopening: $alreadySaved)',
      (tester) async {
        const source = '小さな港町の冒険 第1話';
        const first = '小港镇的冒险 第1集';
        const second = '港湾小镇历险记 第1集';
        final replies = [
          if (!alreadySaved) {'success': true, 'result': first},
          {'success': true, 'result': second},
          {'success': false, 'message': 'Translation declined'},
          {'success': true, 'result': second},
        ];
        final requests = <Map<String, dynamic>>[];
        final saves = <Map<String, dynamic>>[];
        final updated = <VideoItem>[];
        final api = _FixtureApi(
          onRequest: (opts) {
            if (opts.path == '/api/translate') {
              requests.add(Map<String, dynamic>.from(opts.data));
              return replies.removeAt(0);
            }
            if (opts.path == '/api/showcase/video/title') {
              saves.add(Map<String, dynamic>.from(opts.data));
              return {
                'success': true,
                'title': opts.data['title'],
                'original_title': source,
                'needs_translate': false,
                'can_translate': false,
              };
            }
            return _defaultResponse(opts);
          },
        );
        final item = VideoItem.fromJson({
          ..._video(_first),
          'title': alreadySaved ? first : source,
          'original_title': alreadySaved ? source : '',
          'can_translate': !alreadySaved,
        });
        await _startApp(
          tester,
          [api],
          _videoLauncher(
            videos: [item],
            onUpdated: updated.add,
            onDeleted: (_) {},
          ),
        );
        await _tapText(tester, 'Open video');
        if (!alreadySaved) await _tapText(tester, _strings.translateAi);
        expect(find.text(first), findsOneWidget);
        expect(find.text(_strings.retranslateTitleAi), findsOneWidget);
        await _tapText(tester, _strings.retranslateTitleAi);
        expect(find.text(second), findsOneWidget);
        expect(saves.last['expected_title'], first);
        expect(saves.last['expected_original_title'], source);
        expect(saves.last['file_path'], _first);
        expect(saves.last, isNot(contains('original_title')));
        expect(updated.last.originalTitle, source);
        expect(updated.last.needsTranslate, isFalse);
        await _tapText(tester, _strings.retranslateTitleAi);
        expect(find.text('SYN-101 · Translation declined'), findsOneWidget);
        expect(find.text(second), findsOneWidget);
        await tester.pump(const Duration(seconds: 5));
        await tester.pumpAndSettle();
        await _tapText(tester, _strings.retranslateTitleAi);
        expect(find.text(_strings.titleTranslationUnchanged), findsOneWidget);
        expect(requests, hasLength(alreadySaved ? 3 : 4));
        expect(saves, hasLength(alreadySaved ? 1 : 2));
        for (final data in requests) {
          expect(data['text'], source);
          expect(data['kind'], 'title');
          expect(data['force'], isTrue);
        }
      },
    );
  }

  for (final pages in [1, 3]) {
    for (final isPlot in [false, true]) {
      final kind = isPlot ? 'plot' : 'title';
      testWidgets(
        'AI $kind saves only the starting video after $pages swipe(s)',
        (tester) async {
          const title = '小さな港町の冒険 第3話';
          const plot = '朝、兄妹は港に着いた。';
          final result = isPlot ? '清晨，兄妹俩到达了港口。' : '小港镇的冒险 第3集';
          final pending = Completer<Object>();
          final requests = <Map<String, dynamic>>[];
          final saves = <Map<String, dynamic>>[];
          final updated = <VideoItem>[];
          var savedPlot = plot;
          final api = _FixtureApi(
            onRequest: (opts) {
              if (opts.path == '/api/translate') {
                requests.add(Map<String, dynamic>.from(opts.data));
                return pending.future;
              }
              if (opts.method == 'POST' &&
                  opts.path == '/api/showcase/video/$kind') {
                saves.add(Map<String, dynamic>.from(opts.data));
                if (isPlot) savedPlot = opts.data['plot'];
                return {
                  'success': true,
                  kind: result,
                  'original_$kind': isPlot ? plot : title,
                };
              }
              if (opts.path == '/api/showcase/video/plot') {
                final first = opts.queryParameters['file_path'] == _first;
                return {
                  'success': true,
                  'plot': first ? savedPlot : 'Other plot',
                };
              }
              return _defaultResponse(opts);
            },
          );
          final videos = List.generate(
            4,
            (i) => VideoItem.fromJson({
              ..._video(i == 0 ? _first : 'file:///library/other$i.mp4'),
              'number': 'SYN-${101 + i}',
              'title': i == 0 ? title : 'Other title $i',
              'can_translate': true,
            }),
          );
          await _startApp(
            tester,
            [api],
            _videoLauncher(
              videos: videos,
              onUpdated: updated.add,
              onDeleted: (_) {},
            ),
          );
          await _tapText(tester, 'Open video');
          final chips = find.widgetWithText(ActionChip, _strings.translateAi);
          expect(chips, findsNWidgets(2));
          final chip = isPlot ? chips.last : chips.first;
          await tester.ensureVisible(chip);
          await tester.tap(chip);
          await tester.pump(const Duration(milliseconds: 250));
          await tester.pump();
          expect(requests.single['text'], isPlot ? plot : title);
          Future<void> swipe(double dx) async {
            await tester.drag(find.byType(PageView), Offset(dx, 0));
            await tester.pump();
            await tester.pump(const Duration(milliseconds: 750));
            await tester.pump(const Duration(milliseconds: 150));
          }

          for (var i = 0; i < pages; i++) {
            await swipe(-700);
          }
          expect(find.text('Other title $pages').hitTestable(), findsOneWidget);
          expect(saves, isEmpty);
          pending.complete({'success': true, 'result': result});
          await tester.pumpAndSettle();
          expect(saves, hasLength(1));
          expect(saves.single['file_path'], _first);
          expect(saves.single[kind], result);
          expect(find.text('Other title $pages').hitTestable(), findsOneWidget);
          if (!isPlot) {
            expect(updated.single.path, _first);
            expect(updated.single.title, result);
          }
          for (var i = 0; i < pages; i++) {
            await swipe(700);
          }
          await tester.pumpAndSettle();
          expect(find.text(result), findsOneWidget);
          expect(requests, hasLength(1));
          expect(requests.single['kind'], kind);
          expect(saves.single['expected_$kind'], isPlot ? plot : title);
          expect(saves.single['expected_original_$kind'], '');
        },
      );
    }
  }

  for (final secondFails in [false, true]) {
    testWidgets('AI adjacent titles complete independently in reverse order '
        '(second fails: $secondFails)', (tester) async {
      final pending = {
        'SYN-101': Completer<Object>(),
        'SYN-102': Completer<Object>(),
      };
      final requests = <String>[];
      final saves = <String, String>{};
      final updated = <VideoItem>[];
      final api = _FixtureApi(
        onRequest: (opts) {
          if (opts.path == '/api/translate') {
            requests.add(opts.data['number']);
            return pending[opts.data['number']]!.future;
          }
          if (opts.path == '/api/showcase/video/title') {
            saves[opts.data['file_path']] = opts.data['title'];
            return {'success': true, 'title': opts.data['title']};
          }
          return _defaultResponse(opts);
        },
      );
      final videos = [
        VideoItem.fromJson({
          ..._video(_first),
          'can_translate': true,
          'title': '出発の日',
        }),
        VideoItem.fromJson({
          ..._video(_second),
          'can_translate': true,
          'title': '帰る日',
          'number': 'SYN-102',
        }),
      ];
      await _startApp(
        tester,
        [api],
        _videoLauncher(
          videos: videos,
          onUpdated: updated.add,
          onDeleted: (_) {},
        ),
      );
      await _tapText(tester, 'Open video');
      final chip = find.widgetWithText(ActionChip, _strings.translateAi).first;
      Future<void> translate() async {
        await tester.ensureVisible(chip);
        await tester.tap(chip);
        await tester.pump(const Duration(milliseconds: 250));
        await tester.pump();
      }

      Future<void> swipe(double dx) async {
        await tester.drag(find.byType(PageView), Offset(dx, 0));
        await tester.pump();
        await tester.pump(const Duration(milliseconds: 750));
        await tester.pump(const Duration(milliseconds: 150));
      }

      await translate();
      await swipe(-700);
      await translate();
      expect(requests, ['SYN-101', 'SYN-102']);
      pending['SYN-102']!.complete(
        secondFails
            ? {'success': false, 'message': 'Translation declined'}
            : {'success': true, 'result': '回家的日子'},
      );
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 250));
      await tester.pump();
      pending['SYN-101']!.complete({'success': true, 'result': '出发的日子'});
      await tester.pumpAndSettle();
      expect(saves, {_first: '出发的日子', if (!secondFails) _second: '回家的日子'});
      expect(updated.map((item) => item.path), [
        if (!secondFails) _second,
        _first,
      ]);
      expect(
        find.text(secondFails ? '帰る日' : '回家的日子').hitTestable(),
        findsOneWidget,
      );
      await swipe(700);
      expect(find.text('出发的日子').hitTestable(), findsOneWidget);
      expect(requests, hasLength(2));
    });
  }

  testWidgets('AI offscreen title and plot retain both failure reasons', (
    tester,
  ) async {
    final pending = {'title': Completer<Object>(), 'plot': Completer<Object>()};
    final api = _FixtureApi(
      onRequest: (opts) {
        if (opts.path == '/api/translate') {
          return pending[opts.data['kind']]!.future;
        }
        if (opts.path == '/api/showcase/video/plot') {
          return {'success': true, 'plot': '旅に出ました。'};
        }
        return _defaultResponse(opts);
      },
    );
    final videos = [
      VideoItem.fromJson({..._video(_first), 'can_translate': true}),
      VideoItem.fromJson({..._video(_second), 'number': 'SYN-102'}),
    ];
    await _startApp(
      tester,
      [api],
      _videoLauncher(
        videos: videos,
        onUpdated: (_) => fail('Failed responses must not be saved'),
        onDeleted: (_) {},
      ),
    );
    await _tapText(tester, 'Open video');
    final chips = find.widgetWithText(ActionChip, _strings.translateAi);
    for (final chip in [chips.first, chips.last]) {
      await tester.ensureVisible(chip);
      await tester.tap(chip);
      await tester.pump(const Duration(milliseconds: 200));
      await tester.pump();
    }
    await tester.drag(find.byType(PageView), const Offset(-700, 0));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 750));
    pending['title']!.complete({'success': false, 'message': 'Title declined'});
    pending['plot']!.complete({'success': false, 'message': 'Plot timed out'});
    await tester.pumpAndSettle();
    expect(find.byType(SnackBar), findsNothing);
    await tester.drag(find.byType(PageView), const Offset(700, 0));
    await tester.pumpAndSettle();
    expect(find.textContaining('SYN-101 · Plot timed out'), findsOneWidget);
    expect(find.textContaining('SYN-101 · Title declined'), findsOneWidget);
  });

  testWidgets(
    'AI title is still busy on return and reports the correct video when offscreen',
    (tester) async {
      final pending = Completer<Object>();
      var calls = 0;
      final api = _FixtureApi(
        onRequest: (opts) {
          if (opts.path == '/api/translate') {
            calls++;
            return pending.future;
          }
          return _defaultResponse(opts);
        },
      );
      final videos = [
        VideoItem.fromJson({
          ..._video(_first),
          'can_translate': true,
          'title': '出発の日',
        }),
        VideoItem.fromJson({
          ..._video(_second),
          'can_translate': true,
          'title': '帰る日',
          'number': 'SYN-102',
        }),
      ];
      await _startApp(
        tester,
        [api],
        _videoLauncher(
          videos: videos,
          onUpdated: (_) => fail('Refusal wrote to library'),
          onDeleted: (_) {},
        ),
      );
      await _tapText(tester, 'Open video');
      final chip = find.widgetWithText(ActionChip, _strings.translateAi).first;
      await tester.ensureVisible(chip);
      await tester.tap(chip);
      await tester.pump(const Duration(milliseconds: 200));
      await tester.pump();
      Future<void> swipe(double dx) async {
        await tester.drag(find.byType(PageView), Offset(dx, 0));
        await tester.pump();
        await tester.pump(const Duration(milliseconds: 750));
        await tester.pump(const Duration(milliseconds: 150));
      }

      await swipe(-700);
      expect(tester.widget<ActionChip>(chip).onPressed, isNotNull);
      await swipe(700);
      expect(tester.widget<ActionChip>(chip).onPressed, isNull);
      await swipe(-700);
      pending.complete({'success': false, 'message': 'Translation declined'});
      await tester.pumpAndSettle();
      expect(find.textContaining('Translation declined'), findsNothing);
      await swipe(700);
      await tester.pumpAndSettle();
      expect(find.text('SYN-101 · Translation declined'), findsOneWidget);
      expect(tester.widget<ActionChip>(chip).onPressed, isNotNull);
      expect(calls, 1);
    },
  );

  testWidgets(
    'AI plot retranslation keeps using the first source even while the translation is visible',
    (tester) async {
      const source = '港へ行きます。\n\n写真を撮りました。';
      final inputs = <String>[];
      final writes = <Map<String, dynamic>>[];
      final api = _FixtureApi(
        onRequest: (opts) {
          if (opts.path == '/api/translate') {
            inputs.add(opts.data['text'] as String);
            return {'success': true, 'result': 'Translation ${inputs.length}'};
          }
          if (opts.path == '/api/showcase/video/plot') {
            if (opts.method == 'POST') {
              writes.add(Map<String, dynamic>.from(opts.data));
              return {'success': true, ...writes.last};
            }
            return {'success': true, 'plot': source, 'original_plot': ''};
          }
          return _defaultResponse(opts);
        },
      );
      await _startApp(tester, [
        api,
      ], _videoLauncher(onUpdated: (_) {}, onDeleted: (_) {}));
      await _tapText(tester, 'Open video');
      await _tapText(tester, _strings.translateAi);
      expect(find.text('Translation 1'), findsOneWidget);
      await _tapText(tester, _strings.translateAi);
      expect(inputs, [source, source]);
      expect(writes.map((w) => w['original_plot']), [source, source]);
      expect(writes.first['expected_original_plot'], '');
      expect(writes.last['expected_original_plot'], source);
      expect(writes.last['expected_plot'], 'Translation 1');
      expect(find.text('Translation 2'), findsOneWidget);
      await _tapText(tester, _strings.showOriginal);
      expect(find.text(source), findsOneWidget);
    },
  );

  testWidgets('AI plot refusal keeps the existing translation and original', (
    tester,
  ) async {
    const source = '港へ行きます。';
    const previous = '以前的译文';
    final inputs = <String>[];
    final writes = <Object?>[];
    final api = _FixtureApi(
      onRequest: (opts) {
        if (opts.path == '/api/translate') {
          inputs.add(opts.data['text'] as String);
          return {'success': false, 'message': 'Declined'};
        }
        if (opts.path == '/api/showcase/video/plot') {
          if (opts.method == 'POST') writes.add(opts.data);
          return {'success': true, 'plot': previous, 'original_plot': source};
        }
        return _defaultResponse(opts);
      },
    );
    await _startApp(tester, [
      api,
    ], _videoLauncher(onUpdated: (_) {}, onDeleted: (_) {}));
    await _tapText(tester, 'Open video');
    await _tapText(tester, _strings.translateAi);
    expect(inputs, [source]);
    expect(writes, isEmpty);
    expect(find.text('SYN-101 · Declined'), findsOneWidget);
    expect(find.text(previous), findsOneWidget);
    await _tapText(tester, _strings.showOriginal);
    expect(find.text(source), findsOneWidget);
  });

  testWidgets(
    'AI retranslation uses the displayed original and reports plot write failure with ID',
    (tester) async {
      final requests = <Map<String, dynamic>>[];
      final saves = <Map<String, dynamic>>[];
      final api = _FixtureApi(
        onRequest: (opts) {
          if (opts.path == '/api/translate') {
            requests.add(Map<String, dynamic>.from(opts.data));
            return {'success': true, 'result': 'A new translation'};
          }
          if (opts.path == '/api/showcase/video/plot') {
            if (opts.method == 'POST') {
              saves.add(Map<String, dynamic>.from(opts.data));
              return {'success': false, 'message': 'File changed'};
            }
            return {
              'success': true,
              'plot': 'Edited synopsis',
              'original_plot': '港へ行きます。',
            };
          }
          return _defaultResponse(opts);
        },
      );
      await _startApp(tester, [
        api,
      ], _videoLauncher(onUpdated: (_) {}, onDeleted: (_) {}));
      await _tapText(tester, 'Open video');
      await _tapText(tester, _strings.showOriginal);
      await _tapText(tester, _strings.translateAi);
      expect(requests.single['text'], '港へ行きます。');
      expect(saves.single['expected_plot'], 'Edited synopsis');
      expect(saves.single['expected_original_plot'], '港へ行きます。');
      expect(find.text('SYN-101 · File changed'), findsOneWidget);
      expect(find.text('A new translation'), findsNothing);
      expect(find.text('港へ行きます。'), findsOneWidget);
    },
  );

  testWidgets(
    'AI search titles run independently even for repeated catalogue IDs',
    (tester) async {
      final pending = Completer<Object>();
      final requests = <String>[];
      final api = _FixtureApi(
        onRequest: (opts) {
          if (opts.path != '/api/translate') return _defaultResponse(opts);
          requests.add(opts.data['text']);
          return requests.length == 1
              ? pending.future
              : {'success': true, 'result': 'Second result'};
        },
      );
      await _startApp(
        tester,
        [api],
        SearchResultDetailPage(
          results: [
            for (final title in ['A title', 'Another title'])
              SearchResultItem.fromJson({'title': title, 'number': _number}),
          ],
          initialIndex: 0,
          localStatus: const {},
          wishlistedNumbers: const {},
          onToggleWishlist: (_) async => null,
          onSearchActor: (_) {},
        ),
      );
      final chip = find.text(_strings.translateAi);
      await tester.ensureVisible(chip);
      await tester.tap(chip);
      await tester.pump();
      await tester.drag(find.byType(PageView), const Offset(-700, 0));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 750));
      await tester.pump();
      await tester.ensureVisible(chip);
      await tester.tap(chip);
      await tester.pump(const Duration(milliseconds: 250));
      await tester.pump();
      pending.complete({'success': false, 'message': 'Provider declined'});
      await tester.pumpAndSettle();
      expect(requests, ['A title', 'Another title']);
      expect(find.text('Second result'), findsOneWidget);
      expect(find.text('SYN-101 · Provider declined'), findsOneWidget);
      await tester.drag(find.byType(PageView), const Offset(700, 0));
      await tester.pumpAndSettle();
      expect(find.text('A title'), findsOneWidget);
      expect(find.text('Second result'), findsNothing);
    },
  );

  testWidgets(
    'R3-M10 displays truncation guidance and keeps the original synopsis',
    (tester) async {
      const plot = 'Synthetic original synopsis';
      const message = 'The translation was cut short. Please retry.';
      var translations = 0;
      var saves = 0;
      final api = _FixtureApi(
        onRequest: (opts) {
          if (opts.path == '/api/showcase/video/plot') {
            if (opts.method == 'POST') saves++;
            return {'success': true, 'plot': plot};
          }
          if (opts.path == '/api/translate') {
            translations++;
            expect(opts.data['text'], plot);
            return {
              'success': false,
              'reason': 'truncated',
              'message': message,
            };
          }
          return _defaultResponse(opts);
        },
      );
      await _startApp(tester, [
        api,
      ], _videoLauncher(onUpdated: (_) {}, onDeleted: (_) {}));
      await _tapText(tester, 'Open video');
      final translate = find
          .widgetWithText(ActionChip, _strings.translateAi)
          .last;
      await tester.ensureVisible(translate);
      await tester.tap(translate);
      await tester.pumpAndSettle();

      expect(find.text('$_number · $message'), findsOneWidget);
      expect(find.text(plot), findsOneWidget);
      expect(saves, 0);
      await tester.tap(translate);
      await tester.pumpAndSettle();
      expect(translations, 2);
      expect(saves, 0);
    },
  );

  testWidgets(
    'R3-L1 and L2 keep concurrent edits and report both kinds of partial tag saves',
    (tester) async {
      final updated = <VideoItem>[];
      final rating = Completer<Map<String, dynamic>>();
      final tags = Completer<Map<String, dynamic>>();
      final tagRequests = <Object?>[];
      final api = _FixtureApi(
        onRequest: (opts) {
          if (opts.path == '/api/user-rating') return rating.future;
          if (opts.path == '/api/user-tags') {
            tagRequests.add(opts.data);
            return tagRequests.length == 1
                ? tags.future
                : {
                    'success': true,
                    'user_tags': [],
                    'nfo_updated': false,
                    'readonly_no_output': false,
                    'nfo_write_blocked': true,
                  };
          }
          return _defaultResponse(opts);
        },
      );
      await _startApp(tester, [
        api,
      ], _videoLauncher(onUpdated: updated.add, onDeleted: (_) {}));
      await _tapText(tester, 'Open video');
      await tester.tap(find.byIcon(Icons.favorite_border_rounded));
      await tester.pumpAndSettle();
      await _tapText(tester, _strings.gradeGold);
      expect(
        tester
            .widget<IconButton>(
              find.widgetWithIcon(IconButton, Icons.favorite_border_rounded),
            )
            .onPressed,
        isNull,
      );
      await _tapText(tester, _strings.addTag);
      await tester.enterText(find.byType(TextField), 'synthetic');
      await _tapText(tester, _strings.confirm);
      expect(tagRequests.single, {
        'file_path': _first,
        'add': ['synthetic'],
        'remove': [],
      });
      tags.complete({
        'success': true,
        'user_tags': ['synthetic'],
        'nfo_updated': false,
        'readonly_no_output': true,
        'nfo_write_blocked': false,
      });
      rating.complete({
        'success': true,
        'picked': true,
        'changed': 1,
        'results': [
          {'path': _first, 'ok': true},
        ],
      });
      await tester.pumpAndSettle();
      expect(updated.last.isFavorite, isTrue);
      expect(updated.last.userTags, ['synthetic']);
      expect(find.byIcon(Icons.favorite_rounded), findsOneWidget);
      expect(find.text(_strings.tagsSavedReadOnlyNfo), findsOneWidget);
      final chip = find.widgetWithText(InputChip, 'synthetic');
      expect(chip, findsOneWidget);

      ScaffoldMessenger.of(tester.element(chip)).hideCurrentSnackBar();
      await tester.pumpAndSettle();
      final remove = find.descendant(
        of: chip,
        matching: find.byTooltip('Delete'),
      );
      await tester.tap(remove);
      await tester.pumpAndSettle();
      expect(tagRequests.last, {
        'file_path': _first,
        'add': [],
        'remove': ['synthetic'],
      });
      expect(chip, findsNothing);
      expect(updated.last.isFavorite, isTrue);
      expect(find.text(_strings.tagsSavedNfoWriteBlocked), findsOneWidget);
    },
  );

  testWidgets(
    'R3-L1 ignores a favorite acknowledgement from a replaced client',
    (tester) async {
      final updated = <VideoItem>[];
      final rating = Completer<Map<String, dynamic>>();
      var newRequests = 0;
      final oldApi = _FixtureApi(
        onRequest: (opts) => opts.path == '/api/user-rating'
            ? rating.future
            : _defaultResponse(opts),
      );
      final newApi = _FixtureApi(
        port: 8766,
        onRequest: (opts) {
          newRequests++;
          return _defaultResponse(opts);
        },
      );
      final container = await _startApp(tester, [
        oldApi,
        newApi,
      ], _videoLauncher(onUpdated: updated.add, onDeleted: (_) {}));
      await _tapText(tester, 'Open video');
      await tester.tap(find.byIcon(Icons.favorite_border_rounded));
      await tester.pumpAndSettle();
      await _tapText(tester, _strings.gradeGold);
      container.read(_clientRevision.notifier).advance();
      await tester.pumpAndSettle();
      rating.complete({
        'success': true,
        'picked': true,
        'changed': 1,
        'results': [
          {'path': _first, 'ok': true},
        ],
      });
      await tester.pumpAndSettle();
      expect(updated, isEmpty);
      expect(newRequests, 0);
      final heart = find.widgetWithIcon(
        IconButton,
        Icons.favorite_border_rounded,
      );
      expect(tester.widget<IconButton>(heart).onPressed, isNull);
      expect(container.read(libraryRevisionProvider), 0);
    },
  );
}
