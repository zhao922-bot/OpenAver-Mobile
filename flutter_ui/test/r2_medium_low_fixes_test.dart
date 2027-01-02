import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:dio/dio.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:flutter_ui/core/api_client.dart';
import 'package:flutter_ui/core/app_providers.dart';
import 'package:flutter_ui/core/l10n.dart';
import 'package:flutter_ui/core/models/actress_models.dart';
import 'package:flutter_ui/core/models/video_item.dart';
import 'package:flutter_ui/features/scanner/scanner_page.dart';
import 'package:flutter_ui/features/search/search_page.dart';
import 'package:flutter_ui/features/settings/settings_page.dart';
import 'package:flutter_ui/features/showcase/actress_detail_page.dart';
import 'package:flutter_ui/features/showcase/video_detail_sheet.dart';

final strings = AppStrings('en');
const bridge = MethodChannel('dev.openaver.mobile/bridge');
const movie = '/library/movie.mp4';
const candidates = '/api/actresses/A/photo-candidates';

ResponseBody jsonBody(Object data, [int status = 200]) =>
    ResponseBody.fromString(
      jsonEncode(data),
      status,
      headers: {
        Headers.contentTypeHeader: ['application/json'],
      },
    );

typedef Handler = FutureOr<ResponseBody?> Function(RequestOptions request);

class _Server implements HttpClientAdapter {
  _Server(this.handle);
  final Handler handle;
  final requests = <RequestOptions>[];
  Iterable<RequestOptions> calls(String path) =>
      requests.where((r) => r.path == path);

  @override
  Future<ResponseBody> fetch(
    RequestOptions options,
    Stream<Uint8List>? requestStream,
    Future<void>? cancelFuture,
  ) async {
    requests.add(options);
    await requestStream?.drain<void>();
    final response = await handle(options);
    if (response != null) return response;
    return jsonBody(switch (options.path) {
      '/api/config' => {
        'success': true,
        'data': {
          'metatube': {'enabled': true},
        },
      },
      '/api/settings/metatube/status' => {'connected': true, 'providers': []},
      '/api/gallery/stats' => {
        'success': true,
        'data': {'total': 1},
      },
      '/api/search/favorite-files' => {'files': []},
      '/api/search/maker-capsules' => {'makers': []},
      '/api/search/recent-actresses' => {'available': false},
      '/api/wishlist' => [],
      '/api/search/local-status' => {},
      '/api/actresses/A' => {'error': 'not_found'},
      '/api/showcase/video/plot' => {'success': true, 'plot': ''},
      '/api/gallery/backfill-elements/sources' => {
        'success': true,
        'sources': {
          'plot': [],
          'cover': [],
          'samples': [],
          'tags': [
            {'id': 'fixture', 'label': 'Local fixture'},
          ],
        },
      },
      _ => throw StateError('Unexpected ${options.method} ${options.path}'),
    });
  }

  @override
  void close({bool force = false}) {}
}

class _Client extends ApiClient {
  _Client(_Server server)
    : super(port: 8765, token: '', httpClientAdapter: server);
  // Image loading is unrelated to these controls. Keep fixtures wholly in memory.
  @override
  String resolveUrl(String pathOrUrl) => '';
}

class _DelayedCandidates extends _Client {
  _DelayedCandidates(super.server);
  final batches = <StreamController<SseEvent>>[];
  final tokens = <CancelToken>[];
  final queries = <Map<String, dynamic>>[];

  @override
  Stream<SseEvent> streamSse(
    String path, {
    String method = 'GET',
    Map<String, dynamic>? queryParameters,
    Object? data,
    CancelToken? cancelToken,
  }) {
    expect(path, candidates);
    tokens.add(cancelToken!);
    queries.add({...?queryParameters});
    final stream = StreamController<SseEvent>();
    batches.add(stream);
    return stream.stream;
  }
}

Future<ProviderContainer> mount(
  WidgetTester tester,
  ApiClient api,
  Widget home,
) async {
  tester.view.devicePixelRatio = 1;
  tester.view.physicalSize = const Size(1150, 1450);
  addTearDown(tester.view.resetPhysicalSize);
  addTearDown(tester.view.resetDevicePixelRatio);
  final scope = ProviderContainer(
    overrides: [
      apiClientProvider.overrideWithValue(api),
      stringsProvider.overrideWithValue(strings),
    ],
  );
  addTearDown(scope.dispose);
  addTearDown(api.dio.close);
  await tester.pumpWidget(
    UncontrolledProviderScope(
      container: scope,
      child: MaterialApp(home: home),
    ),
  );
  await tester.pumpAndSettle();
  return scope;
}

Future<void> press(WidgetTester tester, Finder control) async {
  await tester.ensureVisible(control);
  await tester.tap(control);
  await tester.pump();
}

Future<void> selectSection(WidgetTester tester, String label) async {
  await press(tester, find.widgetWithText(ChoiceChip, label));
  await tester.pumpAndSettle();
}

Widget actressPage() => ActressDetailPage(
  actresses: [
    ActressProfile.fromJson({'name': 'A', 'is_favorite': true}),
  ],
  initialIndex: 0,
  onActressUpdated: (_) {},
  onViewVideos: (_) {},
);

Widget videoPage(List<VideoItem> updates) => VideoDetailPage(
  videos: [
    VideoItem.fromJson({
      'path': movie,
      'title': 'Movie',
      'user_tags': ['original'],
    }),
  ],
  initialIndex: 0,
  onVideoUpdated: updates.add,
  onVideoDeleted: (_) {},
  onSelectActress: (_) {},
);

void main() {
  testWidgets('reset requires impact review, cancel keeps the index and all files', (tester) async {
    final server = _Server((r) => switch (r.path) {
      '/api/gallery/stats' => jsonBody({'data': {'total': 1, 'versions': 2, 'files': 3}}),
      '/api/gallery/cache/impact' => jsonBody({'files': 3, 'favorites': 1, 'cast': 2, 'tags': 1, 'crops': 0}),
      _ => null,
    });
    final scope = await mount(tester, _Client(server), const ScannerPage());
    expect(find.text('2 versions · 3 files'), findsOneWidget);
    await press(tester, find.text(strings.advancedMaintenance));
    await tester.pumpAndSettle();
    await press(tester, find.byKey(const Key('reset-video-index')));
    await tester.pumpAndSettle();
    expect(find.textContaining('Favorites 1'), findsOneWidget);
    await press(tester, find.text(strings.cancel));
    await tester.pumpAndSettle();
    expect(server.calls('/api/gallery/cache/reset-backup'), isEmpty);
    expect(server.calls('/api/gallery/cache/reset'), isEmpty);
    expect(scope.read(libraryRevisionProvider), 0);
  });

  testWidgets('correct cast for this edition even if empty, cancel and restore', (tester) async {
    var custom = false;
    final server = _Server((r) {
      if (r.path!='/api/showcase/video/cast') return null;
      if (r.method=='POST') custom=r.data['restore']!=true;
      return jsonBody({
        'success':true, 'revision':custom?'after':'before','parts':1,
        'names':custom?['New','Second']:[], 'primary':custom?['Main','Second']:[],
        'display':custom?['Main','Second']:[], 'custom':custom,
        'source':custom?'manual':'search:JavBus',
      });
    });
    final updates=<VideoItem>[];
    await mount(tester,ApiClient(port:8765,token:'x',httpClientAdapter:server), videoPage(updates));
    Future<void> open() async {
      await press(tester,find.byKey(const Key('edit-cast')));
      await tester.pumpAndSettle();
    }
    await open();
    expect(find.textContaining('Search result · JavBus'),findsOneWidget);
    await tester.enterText(find.byKey(const Key('cast-names')),'New，Second');
    await press(tester,find.text('Cancel').last);
    await tester.pumpAndSettle();
    expect(updates,isEmpty);
    await open();
    await tester.enterText(find.byKey(const Key('cast-names')),'New，Second');
    await tester.pump();
    await press(tester,find.byKey(const Key('save-cast')));
    await tester.pumpAndSettle();
    expect(updates.last.actresses,['Main','Second']);
    await open();
    expect(find.textContaining('New → Main'),findsOneWidget);
    expect(find.textContaining('Manual edit'),findsOneWidget);
    await press(tester,find.byKey(const Key('reset-cast')));
    await tester.pumpAndSettle();
    await press(tester,find.text('Confirm').last);
    await tester.pumpAndSettle();
    expect(updates.last.actresses,isEmpty);
    final writes=server.calls('/api/showcase/video/cast').where((r)=>r.method=='POST').toList();
    expect(writes.first.data,{'path':movie,'names':['New','Second'],'revision':'before'});
    expect(writes.last.data,{'path':movie,'restore':true,'revision':'after'});
    expect(writes,hasLength(2));
  });

  testWidgets('portrait picker separates props, groups and uncertain people from portraits', (tester) async {
    final server = _Server((r) {
      if (r.path != '/api/actresses/portrait/thumbnail') return null;
      final id = Uri.parse(r.queryParameters['url'] as String).pathSegments.last.split('.').first;
      return ResponseBody.fromBytes(
        base64Decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII='),
        200, headers: {'x-portrait': [id == 'item' ? 'none' : id == 'group' ? 'multiple' : 'single']},
      );
    });
    final api = _DelayedCandidates(server);
    await mount(tester, api, actressPage());
    await press(tester, find.text(strings.changeCoverPhoto));
    await tester.pump(const Duration(milliseconds: 400));
    await press(tester, find.byKey(const Key('album-events')));
    for (final id in ['actor','item','group','staff']) {
      final url = 'https://upload.wikimedia.org/wikipedia/commons/a/ab/$id.jpg';
      api.batches.last.add(SseEvent({
        'id':id, 'source':'commons','full_url':url,'thumb_url':url,
        'uncertain':id=='staff',
      }));
    }
    api.batches.last.add(const SseEvent({'type':'done','has_more':false}));
    unawaited(api.batches.last.close());
    await tester.pumpAndSettle();
    expect(find.byKey(const Key('photo-actor')),findsOneWidget);
    for (final id in ['item','group','staff']) {
      expect(find.byKey(Key('photo-$id')), findsNothing);
    }
    await press(tester, find.byKey(const Key('show-uncertain')));
    await tester.pumpAndSettle();
    for (final id in ['item','group','staff','actor']) {
      expect(find.byKey(Key('photo-$id')),findsOneWidget);
    }
    expect(server.calls('/api/actresses/portrait/thumbnail'),hasLength(4));
    await tester.pumpWidget(const SizedBox.shrink());
    await api.batches.first.close();
  });

  testWidgets('actress facts align in columns and long values get a whole row', (tester) async {
    final server = _Server((r) => jsonBody({
      'is_favorite': true,
      'actress': {
        'name': 'A', 'birth': '1997-10-20', 'age': 29,
        'height': '169cm', 'cup':'Dcup', 'hometown': '東京都',
        'hobby': 'Long mixed language hobby 旅行 読書 and photography',
      },
    }));
    await mount(tester, _Client(server), actressPage());
    tester.view.physicalSize = const Size(440, 1120);
    await tester.pumpAndSettle();
    Offset point(String text) => tester.getTopLeft(find.textContaining(text, findRichText:true));
    expect(point('1997-10-20').dy, closeTo(point('169 cm').dy, 1));
    expect(point('東京都').dy, closeTo(point('Dcup').dy, 1));
    expect(point('東京都').dx, closeTo(point('169 cm').dx, 1));
    expect(point('Long mixed').dx, closeTo(point('1997-10-20').dx, 1));
    expect(point('Long mixed').dy, greaterThan(point('東京都').dy));
    tester.view.physicalSize = const Size(320, 1120);
    await tester.pumpAndSettle();
    expect(point('169 cm').dx,closeTo(point('1997-10-20').dx,1));
  });

  testWidgets('a first favorite does not wait for a pending profile or lose its choice on a late response', (tester) async {
    final result = Completer<ResponseBody>();
    final updates = <ActressProfile>[];
    final server = _Server((r) {
      if (r.path == '/api/actresses/A/profile-lookup') return result.future;
      if (r.path == '/api/actresses/favorite') {
        return jsonBody({'success':true, 'lookup_needed':true});
      }
      return jsonBody({
        'is_favorite':false, 'lookup_needed':true,
        'actress': {'name':'A', 'is_favorite':false, 'grade':0},
      });
    });
    final api = _Client(server);
    final scope = ProviderContainer(overrides: [
      apiClientProvider.overrideWithValue(api), stringsProvider.overrideWithValue(strings),
    ]);
    addTearDown(scope.dispose);
    addTearDown(api.dio.close);
    await tester.pumpWidget(UncontrolledProviderScope(container:scope, child:MaterialApp(home:
      ActressDetailPage(
        actresses:[ActressProfile.fromJson({'name':'A','is_favorite':false})],
        initialIndex:0, onActressUpdated:updates.add, onViewVideos:(_) {},
      ),
    )));
    await tester.pump(const Duration(milliseconds: 200));
    await press(tester, find.text(strings.favoriteActress));
    await tester.pump(const Duration(milliseconds: 400));
    expect(server.calls('/api/actresses/favorite'), isEmpty);
    await press(tester, find.text(strings.gradeBronze));
    await tester.pump(const Duration(milliseconds: 400));
    expect(server.calls('/api/actresses/favorite').single.data, {'name':'A','tier':'bronze'});
    expect(updates.last.grade,3);
    expect(updates.last.isFavorite,true);
    result.complete(jsonBody({
      'is_favorite':false, 'actress': {'name':'A','height':'169cm','grade':0},
    }));
    await tester.pumpAndSettle();
    expect(server.calls('/api/actresses/A/profile-lookup'),hasLength(1));
    expect(updates.last.height,'169cm');
    expect(updates.last.isFavorite,true);
    expect(updates.last.grade,3);
  });

  testWidgets('a late result never replaces the next actress after a swipe', (tester) async {
    final response = Completer<ResponseBody>();
    final updates = <ActressProfile>[];
    final server = _Server((r) {
      if (r.path == '/api/actresses/A/profile-lookup') return response.future;
      return jsonBody({
        'is_favorite': false,
        'lookup_needed': false,
        'actress': {'name': r.path.split('/').last, 'is_favorite': false, 'hobby': 'Reading'},
      });
    });
    await mount(tester, _Client(server), ActressDetailPage(
      actresses: [
        for (final name in ['A', 'B'])
          ActressProfile.fromJson({'name': name, 'is_favorite': false, 'video_count': 2}),
      ],
      initialIndex: 0,
      onActressUpdated: updates.add,
      onViewVideos: (_) {},
    ));
    expect(server.calls('/api/actresses/A/profile-lookup'), isEmpty);
    await press(tester, find.byKey(const Key('lookup-actress-profile')));
    await tester.pump(const Duration(milliseconds: 80));
    expect(server.calls('/api/actresses/A/profile-lookup').single.queryParameters['refresh'], true);
    await tester.drag(find.byType(PageView), const Offset(-1020, 0));
    await tester.pumpAndSettle();
    expect(updates.last.name, 'B');
    response.complete(jsonBody({'actress': {'name': 'A', 'hobby': 'Late'}}));
    await tester.pumpAndSettle();
    expect(updates.last.name, 'B');
    expect(find.textContaining('Late', findRichText: true), findsNothing);
    expect(find.textContaining('Reading', findRichText: true), findsOneWidget);
  });

  testWidgets('opening one library actress loads only her missing profile and allows a photo without starring', (tester) async {
    const lookup = '/api/actresses/A/profile-lookup';
    final updates = <ActressProfile>[];
    final server = _Server((r) {
      if (r.path == '/api/actresses/A' || r.path == lookup) {
        return jsonBody({
          'is_favorite': false,
          'lookup_needed': r.path != lookup,
          'actress': {
            'name': 'A', 'is_favorite': false, 'grade': 0,
            if (r.path == lookup) 'hometown': 'Test Town',
            if (r.path == lookup) 'height': '163cm',
          },
        });
      }
      return null;
    });
    final api = _DelayedCandidates(server);
    await mount(tester, api, ActressDetailPage(
      actresses: [
        for (final name in ['A', 'B'])
          ActressProfile.fromJson({'name': name, 'is_favorite': false, 'video_count': 5, 'photo_url': '/crop'}),
      ],
      initialIndex: 0,
      onActressUpdated: updates.add,
      onViewVideos: (_) {},
    ));
    expect(server.calls(lookup).length, 1);
    expect(server.calls('/api/actresses/B/profile-lookup'), isEmpty);
    expect(updates.last.hometown, 'Test Town');
    expect(updates.last.photoUrl, '/crop');
    expect(updates.last.videoCount, 5);
    expect(updates.any((p) => p.isFavorite), false);
    expect(find.textContaining('Test Town', findRichText: true), findsOneWidget);
    expect(find.textContaining('163 cm', findRichText: true), findsOneWidget);
    await press(tester, find.text(strings.changeCoverPhoto));
    await tester.pump(const Duration(milliseconds: 400));
    expect(api.queries.single['album'], 'mixed');
    expect(server.calls('/api/actresses/favorite'), isEmpty);
    await tester.pumpWidget(const SizedBox.shrink());
    await api.batches.single.close();
  });

  testWidgets('cached profiles do not refetch and unstarring keeps the local card', (tester) async {
    final server = _Server((r) {
      if (r.path != '/api/actresses/A') return null;
      if (r.method == 'DELETE') return jsonBody({'success': true});
      return jsonBody({
        'is_favorite': true,
        'actress': {'name': 'A', 'hobby': 'Tennis', 'grade': 2},
      });
    });
    await mount(tester, _Client(server), actressPage());
    await press(tester, find.text(strings.unfavoriteActress));
    await tester.pumpAndSettle();
    await press(tester, find.text(strings.confirm));
    await tester.pumpAndSettle();
    expect(server.calls('/api/actresses/A').last.queryParameters['keep_profile'], true);
    expect(find.textContaining('Tennis', findRichText: true), findsOneWidget);
    expect(find.text(strings.favoriteActress), findsOneWidget);
    expect(server.calls('/api/actresses/A/profile-lookup'), isEmpty);
  });

  testWidgets('photo tabs append, deduplicate, ignore stale events and remember the selected collection', (tester) async {
    final api = _DelayedCandidates(_Server((_) => null));
    await mount(tester, api, actressPage());
    await press(tester, find.text(strings.changeCoverPhoto));
    await tester.pump(const Duration(milliseconds: 400));
    expect(api.queries.single['album'], 'mixed');
    await press(tester, find.byKey(const Key('album-events')));
    expect(api.tokens.first.isCancelled, true);
    expect(api.queries.last['album'], 'events');
    SseEvent photo(String id) => SseEvent({
      'id': id, 'type': 'candidate', 'full_url': 'https://example.org/$id.jpg',
      'thumb_url': '', 'source': 'commons',
    });
    api.batches.first.add(photo('stale'));
    api.batches.last.add(photo('aaa10000'));
    unawaited(api.batches.last.close());
    await tester.pumpAndSettle();
    expect(find.byKey(const Key('photo-stale')), findsNothing);
    await press(tester, find.widgetWithText(TextButton, strings.nextPhotoBatch));
    expect(api.queries.last['exclude'], 'aaa10000');
    api.batches.last.add(photo('aaa10000'));
    api.batches.last.add(photo('aaa20000'));
    unawaited(api.batches.last.close());
    await tester.pumpAndSettle();
    expect(find.byKey(const Key('photo-aaa10000')), findsOneWidget);
    expect(find.byKey(const Key('photo-aaa20000')), findsOneWidget);
    await press(tester, find.byKey(const Key('album-local')));
    expect(api.queries.last, {'album': 'local'});
    await press(tester, find.byKey(const Key('album-events')));
    await tester.pumpAndSettle();
    expect(api.queries, hasLength(4));
    expect(find.byKey(const Key('photo-aaa10000')), findsOneWidget);
    await press(tester, find.byIcon(Icons.close_rounded));
    await tester.pumpAndSettle();
    await press(tester, find.text(strings.changeCoverPhoto));
    await tester.pump(const Duration(milliseconds: 400));
    expect(api.queries.last, {'album': 'events'});
    unawaited(api.batches.last.close());
    await tester.pumpAndSettle();
    for (final batch in api.batches) {
      if (!batch.isClosed) unawaited(batch.close());
    }
  });

  final messenger =
      TestWidgetsFlutterBinding.ensureInitialized().defaultBinaryMessenger;
  setUp(() => messenger.setMockMethodCallHandler(bridge, (_) async => null));
  tearDown(() => messenger.setMockMethodCallHandler(bridge, null));

  testWidgets(
    'rescrape shows real file progress and ignores a different path',
    (tester) async {
      final stream = StreamController<Uint8List>();
      void emit(Map<String, dynamic> data) => stream.add(
        Uint8List.fromList(utf8.encode('data: ${jsonEncode(data)}\n\n')),
      );
      final updates = <VideoItem>[];
      final api = _Client(
        _Server(
          (r) => r.path == '/api/gallery/rescrape-elements'
              ? ResponseBody(
                  stream.stream,
                  200,
                  headers: {
                    Headers.contentTypeHeader: ['text/event-stream'],
                  },
                )
              : null,
        ),
      );
      await mount(tester, api, videoPage(updates));
      await press(tester, find.widgetWithText(ActionChip, strings.rescrape));
      await tester.pumpAndSettle();
      await press(tester, find.byKey(const ValueKey('tags')));
      await tester.pumpAndSettle();
      await press(tester, find.text('Local fixture').hitTestable().last);
      await tester.pumpAndSettle();
      await press(
        tester,
        find.widgetWithText(FilledButton, 'Replace Selected Fields'),
      );
      await tester.pump(const Duration(milliseconds: 400));
      emit({
        'type': 'progress',
        'file_path': movie,
        'number': 'AB-01',
        'message': 'AB-01',
        'current': 0,
        'total': 1,
      });
      await tester.pump();
      expect(find.text('AB-01 · 0/1'), findsOneWidget);
      emit({
        'type': 'progress',
        'file_path': '/other',
        'message': 'Other',
        'current': 0,
        'total': 1,
      });
      await tester.pump();
      expect(find.text('AB-01 · 0/1'), findsOneWidget);
      emit({
        'type': 'done',
        'cancelled': true,
        'summary': {'fields_filled': {}, 'failed': 0, 'skipped': 0},
      });
      unawaited(stream.close());
      await tester.pumpAndSettle();
      expect(find.textContaining(strings.taskCancelled), findsOneWidget);
      expect(updates, isEmpty);
    },
  );

  testWidgets(
    'photo picker explains individual sources and never prints arbitrary errors',
    (tester) async {
      final api = _DelayedCandidates(_Server((_) => null));
      await mount(tester, api, actressPage());
      await press(tester, find.text(strings.changeCoverPhoto));
      await tester.pump(const Duration(milliseconds: 400));
      api.batches.single.add(const SseEvent({
        'type': 'done', 'total': 0,
        'source_issues': {
          'wiki': 'timeout', 'xcity': 'restricted', 'gfriends': 'not_found',
          'private': 'sensitive URL',
        },
      }));
      unawaited(api.batches.single.close());
      await tester.pumpAndSettle();
      expect(find.textContaining('XCity · Access restricted'), findsOneWidget);
      expect(find.textContaining('Gfriends · No match'), findsOneWidget);
      expect(find.textContaining('Wikipedia · Timed out'), findsOneWidget);
      expect(find.textContaining('sensitive'), findsNothing);
      expect(find.text(strings.uploadLocalPhoto), findsOneWidget);
    },
  );

  testWidgets(
    'photo rejection is visible and a dismissed native picker cannot upload',
    (tester) async {
      final picked = Completer<Object?>();
      var opens = 0;
      messenger.setMockMethodCallHandler(bridge, (call) async {
        if (call.method != 'pickFile') return null;
        opens++;
        return picked.future;
      });
      final server = _Server(
        (r) => r.path == candidates
            ? jsonBody({'error': 'profile unavailable'}, 404)
            : null,
      );
      await mount(tester, _Client(server), actressPage());
      await press(tester, find.text(strings.changeCoverPhoto));
      await tester.pumpAndSettle();
      expect(find.text('profile unavailable'), findsOneWidget);
      await press(tester, find.text(strings.uploadLocalPhoto));
      expect(opens, 1);
      await press(tester, find.byIcon(Icons.close_rounded));
      await tester.pumpAndSettle();
      picked.complete({'path': '/fixture.jpg', 'name': 'fixture.jpg'});
      await tester.pump();
      expect(tester.takeException(), isNull);
      expect(server.calls('/api/actresses/A/photo/upload'), isEmpty);
    },
  );

  testWidgets(
    'a cancelled photo batch cannot append an error or finish its replacement',
    (tester) async {
      final api = _DelayedCandidates(_Server((_) => null));
      await mount(tester, api, actressPage());
      await press(tester, find.text(strings.changeCoverPhoto));
      await tester.pump(const Duration(milliseconds: 400));
      unawaited(api.batches.single.close());
      await tester.pumpAndSettle();
      final next = find.widgetWithText(TextButton, strings.nextPhotoBatch);
      final start = tester.widget<TextButton>(next).onPressed!;
      start();
      start(); // Two taps before the disabled control is rebuilt.
      await tester.pump();
      expect(api.tokens[1].isCancelled, isTrue);
      api.batches[1].add(
        const SseEvent({'type': 'error', 'message': 'stale error'}),
      );
      unawaited(api.batches[1].close());
      await tester.pump();
      expect(find.text('stale error'), findsNothing);
      expect(tester.widget<TextButton>(next).onPressed, isNull);
      api.batches[2].add(
        const SseEvent({'type': 'error', 'message': 'current error'}),
      );
      unawaited(api.batches[2].close());
      await tester.pump();
      await tester.pump();
      expect(find.text('current error'), findsOneWidget);
      final retry = find.widgetWithText(TextButton, strings.retry);
      expect(tester.widget<TextButton>(retry).onPressed, isNotNull);
    },
  );

  testWidgets('batch search separates missing and failed numbers from usable results', (tester) async {
    final server = _Server((r) {
      if (r.path != '/api/batch-search') return null;
      return jsonBody({
        'results': {
          'ABC-123': {'found': true, 'title': 'Fixture', 'number': 'ABC-123'},
          'ABC-124': {'found': false},
          'ABC-125': {'found': false, 'error': 'Sample source timed out'},
        },
        'summary': {'total': 3, 'found': 1, 'not_found': 1, 'failed': 1},
      });
    });
    await mount(tester, _Client(server), const SearchPage());
    await press(tester, find.byTooltip(strings.batchSearch));
    await tester.pumpAndSettle();
    await tester.enterText(
      find.descendant(of: find.byType(AlertDialog), matching: find.byType(TextField)),
      'ABC-123，ABC-124； ABC-125',
    );
    await press(tester, find.text(strings.startBatchSearch));
    await tester.pumpAndSettle();
    final request = server.calls('/api/batch-search').single;
    expect(request.data['numbers'], ['ABC-123', 'ABC-124', 'ABC-125']);
    expect(find.text('ABC-123'), findsOneWidget);
    expect(find.text(strings.emptySearchResults), findsNothing);
    final report = find.text('Found 1 · No match 1 · Failed 1');
    await press(tester, report);
    await tester.pumpAndSettle();
    expect(find.text('ABC-124'), findsOneWidget);
    expect(find.text('ABC-125'), findsOneWidget);
    expect(find.text('Sample source timed out'), findsOneWidget);
    Navigator.of(tester.element(find.text('Sample source timed out'))).pop();
    await tester.pumpAndSettle();
    await press(tester, find.text(strings.backToSearchHome).first);
    await tester.pumpAndSettle();
    expect(report, findsNothing);
    expect(find.text('ABC-123'), findsNothing);
    expect(tester.takeException(), isNull);
  });

  testWidgets('pasted batch report keeps spaced numbers together and shows one card per work', (tester) async {
    final server = _Server((r) {
      if (r.path != '/api/batch-search') return null;
      return jsonBody({
        'results': {
          'ABC-123': {'found': true, 'title': 'Fixture', 'number': 'ABC-123'},
          'ABC-123.MKV': {'found': true, 'title': 'Fixture', 'number': 'ABC-123'},
          'FC2-456789': {'found': false},
          'XYZ-345': {'found': false},
        },
      });
    });
    await mount(tester, _Client(server), const SearchPage());
    await press(tester, find.byTooltip(strings.batchSearch));
    await tester.pumpAndSettle();
    await tester.enterText(
      find.descendant(of: find.byType(AlertDialog), matching: find.byType(TextField)),
      'ABC 123 · ABC-123.mkv\nFC2 PPV 456789 XYZ-345',
    );
    await press(tester, find.text(strings.startBatchSearch));
    await tester.pumpAndSettle();
    final request = server.calls('/api/batch-search').single;
    expect(request.data['numbers'], ['ABC 123', 'ABC-123.mkv', 'FC2 PPV 456789', 'XYZ-345']);
    expect(find.text('Found 1 · No match 2 · Failed 0'), findsOneWidget);
    expect(find.text('ABC-123'), findsOneWidget);
    expect(tester.takeException(), isNull);
  });

  testWidgets('batch search shows failed numbers and reasons inline on a narrow screen', (tester) async {
    final server = _Server((r) {
      if (r.path != '/api/batch-search') return null;
      return jsonBody({
        'results': {
          'ABC-126': {'found': false, 'error': 'Sample source HTTP 429'},
          'ABC-127': {'found': false, 'error': 'Sample source HTTP 429'},
        },
        'summary': {'total': 2, 'found': 0, 'not_found': 0, 'failed': 2},
      });
    });
    await mount(tester, _Client(server), const SearchPage());
    tester.view.physicalSize = const Size(320, 680);
    await tester.pumpAndSettle();
    await press(tester, find.byTooltip(strings.batchSearch));
    await tester.pumpAndSettle();
    await tester.enterText(
      find.descendant(of: find.byType(AlertDialog), matching: find.byType(TextField)),
      'ABC-126、ABC-127',
    );
    await press(tester, find.text(strings.startBatchSearch));
    await tester.pumpAndSettle();
    expect(find.text(strings.emptySearchResults), findsNothing);
    expect(find.text('Found 0 · No match 0 · Failed 2'), findsOneWidget);
    expect(find.text('ABC-126 · ABC-127'), findsOneWidget);
    expect(find.text('Sample source HTTP 429'), findsOneWidget);
    expect(tester.takeException(), isNull);
  });

  for (final status in [400, 422, 200]) {
    testWidgets(
      'batch search distinguishes HTTP $status from an empty successful search',
      (tester) async {
        final server = _Server(
          (r) => r.path == '/api/batch-search'
              ? jsonBody(
                  status == 200
                      ? {
                          'results': {},
                          'summary': {'total': 1, 'found': 0, 'not_found': 1},
                        }
                      : {'success': false, 'error': 'invalid batch'},
                  status,
                )
              : null,
        );
        await mount(tester, _Client(server), const SearchPage());
        await press(tester, find.byTooltip(strings.batchSearch));
        await tester.pumpAndSettle();
        await tester.enterText(
          find.descendant(
            of: find.byType(AlertDialog),
            matching: find.byType(TextField),
          ),
          'AB-01',
        );
        await press(tester, find.text(strings.startBatchSearch));
        await tester.pumpAndSettle();
        expect(server.calls('/api/batch-search'), hasLength(1));
        expect(
          find.text('invalid batch'),
          status == 200 ? findsNothing : findsOneWidget,
        );
        expect(
          find.text(strings.emptySearchResults),
          status == 200 ? findsOneWidget : findsNothing,
        );
      },
    );
  }

  for (final success in [false, true]) {
    testWidgets(
      'favorite scrape success=$success refreshes the library and favorite list only on commit',
      (tester) async {
        const file = {
          'path': movie,
          'filename': 'movie.mp4',
          'number': 'AB-01',
          'size': 1,
        };
        var reads = 0;
        final server = _Server((r) {
          if (r.path == '/api/search/favorite-files') {
            return jsonBody({
              'files': ++reads == 1 ? [file] : [],
            });
          }
          if (r.path == '/api/scrape-single') {
            return jsonBody(
              success
                  ? {
                      'success': true,
                      'new_filename': '/library/AB-01.mp4',
                      'db_sync_status': 'synced',
                    }
                  : {'detail': 'cannot organize'},
              success ? 200 : 422,
            );
          }
          return null;
        });
        final scope = await mount(tester, _Client(server), const SearchPage());
        await press(tester, find.text(strings.organizeBtn));
        await tester.pumpAndSettle();
        await press(
          tester,
          find.descendant(
            of: find.byType(AlertDialog),
            matching: find.widgetWithText(FilledButton, strings.startOrganize),
          ),
        );
        await tester.pumpAndSettle();
        // The starting message precedes the server response in the snackbar queue.
        await tester.pump(const Duration(seconds: 5));
        await tester.pumpAndSettle();
        expect(server.calls('/api/scrape-single').single.data, {
          'file_path': movie,
          'number': 'AB-01',
        });
        expect(scope.read(libraryRevisionProvider), success ? 1 : 0);
        expect(reads, success ? 2 : 1);
        expect(
          find.text(success ? strings.organizeCompleted : 'cannot organize'),
          findsOneWidget,
        );
      },
    );
  }

  for (final success in [false, true]) {
    testWidgets(
      'scanner cache success=$success refreshes stats exactly on success',
      (tester) async {
        final server = _Server(
          (r) => r.path == '/api/gallery/cache'
              ? jsonBody(
                  success
                      ? {'success': true, 'deleted': 1, 'physical_deleted': 1}
                      : {'success': false, 'error': 'cache locked'},
                )
              : null,
        );
        final scope = await mount(tester, _Client(server), const ScannerPage());
        await press(tester, find.text(strings.advancedMaintenance));
        await tester.pumpAndSettle();
        await press(tester, find.text(strings.clearCache));
        await tester.pumpAndSettle();
        await press(tester, find.text(strings.cancel));
        await tester.pumpAndSettle();
        expect(server.calls('/api/gallery/cache'), isEmpty);
        await press(tester, find.text(strings.clearCache));
        await tester.pumpAndSettle();
        await press(tester, find.text(strings.confirm));
        await tester.pumpAndSettle();
        expect(server.calls('/api/gallery/cache').single.method, 'DELETE');
        expect(scope.read(libraryRevisionProvider), success ? 1 : 0);
        expect(server.calls('/api/gallery/stats'), hasLength(success ? 2 : 1));
        if (!success) expect(find.text('cache locked'), findsOneWidget);
      },
    );
  }

  for (final success in [false, true]) {
    testWidgets(
      'thumbnail cache uses cleared and factory reset uses success ($success)',
      (tester) async {
        final server = _Server((r) {
          if (r.path == '/api/gallery/thumb/clear') {
            return jsonBody(
              success ? {'cleared': true} : {'detail': 'cache unavailable'},
              success ? 200 : 403,
            );
          }
          if (r.path == '/api/config' && r.method == 'DELETE') {
            return jsonBody(
              success
                  ? {'success': true}
                  : {'success': false, 'error': 'reset failed'},
            );
          }
          return null;
        });
        final scope = await mount(
          tester,
          _Client(server),
          const SettingsPage(),
        );
        await selectSection(tester, strings.secGallery);
        final clearTile = find.widgetWithText(
          ListTile,
          strings.clearThumbCache,
        );
        await press(
          tester,
          find.descendant(of: clearTile, matching: find.byType(OutlinedButton)),
        );
        await tester.pumpAndSettle();
        expect(
          find.text(success ? strings.thumbCacheCleared : 'cache unavailable'),
          findsOneWidget,
        );
        expect(scope.read(libraryRevisionProvider), success ? 1 : 0);
        await tester.pump(const Duration(seconds: 5));
        await tester.pumpAndSettle();
        await selectSection(tester, strings.secBackupAbout);
        await press(tester, find.text(strings.resetFactoryTitle));
        await tester.pumpAndSettle();
        await press(tester, find.text(strings.confirm));
        await tester.pumpAndSettle();
        expect(scope.read(libraryRevisionProvider), success ? 2 : 0);
        expect(
          server.calls('/api/config').where((r) => r.method == 'GET'),
          hasLength(success ? 2 : 1),
        );
        if (!success) expect(find.text('reset failed'), findsOneWidget);
      },
    );
  }

  for (final success in [false, true]) {
    testWidgets(
      'database import refreshes only for an accepted backup ($success)',
      (tester) async {
        final temp = Directory.systemTemp.createTempSync(
          'openaver-import-test-',
        );
        addTearDown(() => temp.deleteSync(recursive: true));
        final archive = File('${temp.path}/backup.zip')
          ..writeAsBytesSync([80, 75]);
        messenger.setMockMethodCallHandler(
          bridge,
          (call) async => call.method == 'pickFile'
              ? {'path': archive.path, 'name': 'backup.zip'}
              : null,
        );
        final server = _Server(
          (r) => r.path == '/api/database/import'
              ? jsonBody(
                  success ? {'ok': true} : {'detail': 'invalid backup'},
                  success ? 200 : 400,
                )
              : null,
        );
        final scope = await mount(
          tester,
          _Client(server),
          const SettingsPage(),
        );
        await selectSection(tester, strings.secBackupAbout);
        final tile = tester.widget<ListTile>(
          find.widgetWithText(ListTile, strings.importDbTitle),
        );
        // MultipartFile reads the local fixture's length using real filesystem I/O.
        await tester.runAsync(tile.onTap! as Future<void> Function());
        await tester.pumpAndSettle();
        final request = server.calls('/api/database/import').single;
        expect(
          (request.data as FormData).files.single.value.filename,
          'backup.zip',
        );
        expect(scope.read(libraryRevisionProvider), success ? 1 : 0);
        expect(
          find.text(success ? strings.restoreDone : 'invalid backup'),
          findsOneWidget,
        );
      },
    );
  }

  testWidgets(
    'a gallery folder chosen on the old server does not change the settings draft',
    (tester) async {
      const path = '/fixture/old-library';
      final server = _Server(
        (r) => r.path == '/api/gallery/browse-dir'
            ? jsonBody({'success': true, 'current_path': path, 'entries': []})
            : null,
      );
      final scope = await mount(tester, _Client(server), const SettingsPage());
      await selectSection(tester, strings.secGallery);
      await press(tester, find.text(strings.addScanDir));
      await tester.pumpAndSettle();
      expect(find.text(path), findsOneWidget);
      final replacement = _Client(_Server((_) => null));
      addTearDown(replacement.dio.close);
      scope.updateOverrides([
        apiClientProvider.overrideWithValue(replacement),
        stringsProvider.overrideWithValue(strings),
      ]);
      await tester.pump();
      await press(tester, find.text(strings.selectCurrentFolder));
      await tester.pumpAndSettle();
      expect(find.text(path), findsNothing);
      expect(scope.read(libraryRevisionProvider), 0);
    },
  );

  testWidgets(
    'rejected MetaTube retest and disconnect preserve connected controls',
    (tester) async {
      final server = _Server(
        (r) => r.path.endsWith('/test') || r.path.endsWith('/disconnect')
            ? jsonBody({'detail': '${r.path.split('/').last} rejected'}, 409)
            : null,
      );
      await mount(tester, _Client(server), const SettingsPage());
      await selectSection(tester, strings.secSearchSources);
      await press(tester, find.text(strings.metatubeRetest));
      await tester.pumpAndSettle();
      expect(find.text('test rejected'), findsOneWidget);
      await tester.pump(const Duration(seconds: 5));
      await tester.pumpAndSettle();
      await press(tester, find.text(strings.metatubeDisconnect));
      await tester.pumpAndSettle();
      expect(find.text('disconnect rejected'), findsOneWidget);
      expect(find.text(strings.metatubeRetest), findsOneWidget);
    },
  );

  for (final replaceServer in [false, true]) {
    testWidgets(
      'a tag commit updates only its original video and server (replace=$replaceServer)',
      (tester) async {
        final pending = Completer<ResponseBody>();
        final server = _Server(
          (r) => r.path == '/api/user-tags' ? pending.future : null,
        );
        final updates = <VideoItem>[];
        final scope = await mount(tester, _Client(server), videoPage(updates));
        final chip = find.widgetWithText(InputChip, 'original');
        tester.widget<InputChip>(chip).onDeleted!();
        await tester.pumpAndSettle();
        expect(server.calls('/api/user-tags').single.data, {
          'file_path': movie,
          'add': [],
          'remove': ['original'],
        });
        if (replaceServer) {
          final replacement = _Client(_Server((_) => null));
          addTearDown(replacement.dio.close);
          scope.updateOverrides([
            apiClientProvider.overrideWithValue(replacement),
            stringsProvider.overrideWithValue(strings),
          ]);
          await tester.pump();
        }
        pending.complete(jsonBody({'success': true, 'user_tags': []}));
        await tester.pump();
        await tester.pumpAndSettle();
        if (replaceServer) {
          expect(updates, isEmpty);
          expect(chip, findsOneWidget);
          expect(scope.read(libraryRevisionProvider), 0);
        } else {
          expect(updates.single.path, movie);
          expect(updates.single.userTags, isEmpty);
          expect(chip, findsNothing);
        }
      },
    );
  }

  testWidgets(
    'tag rejection retains the old tags and a late committed write refreshes after disposal',
    (tester) async {
      final pending = Completer<ResponseBody>();
      final updates = <VideoItem>[];
      var writes = 0;
      final server = _Server((r) {
        if (r.path != '/api/user-tags') return null;
        return ++writes == 1
            ? jsonBody({'success': false, 'error': 'tag refused'})
            : pending.future;
      });
      final scope = await mount(tester, _Client(server), videoPage(updates));
      final chip = find.widgetWithText(InputChip, 'original');
      await tester.ensureVisible(chip);
      tester.widget<InputChip>(chip).onDeleted!();
      await tester.pumpAndSettle();
      expect(find.text('tag refused'), findsOneWidget);
      expect(chip, findsOneWidget);
      expect(updates, isEmpty);
      expect(scope.read(libraryRevisionProvider), 0);
      await press(tester, find.text(strings.addTag));
      await tester.pumpAndSettle();
      await tester.enterText(
        find.descendant(
          of: find.byType(AlertDialog),
          matching: find.byType(TextField),
        ),
        'new',
      );
      await press(tester, find.text(strings.confirm));
      await tester.pumpAndSettle();
      expect(server.calls('/api/user-tags').last.data, {
        'file_path': movie,
        'add': ['new'],
        'remove': [],
      });
      await tester.pumpWidget(const SizedBox());
      pending.complete(
        jsonBody({
          'success': true,
          'user_tags': ['original', 'new'],
        }),
      );
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 1));
      expect(scope.read(libraryRevisionProvider), 1);
      expect(updates, isEmpty);
      expect(tester.takeException(), isNull);
    },
  );
}
