import 'dart:convert';
import 'dart:typed_data';

import 'package:dio/dio.dart';
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:flutter_ui/core/api_client.dart';
import 'package:flutter_ui/core/app_providers.dart';
import 'package:flutter_ui/core/models/actress_models.dart';
import 'package:flutter_ui/features/shared/hidden_tags.dart';
import 'package:flutter_ui/features/shared/openaver_image.dart';
import 'package:flutter_ui/features/showcase/showcase_page.dart';

class _EnglishLocale extends LocaleNotifier {
  @override
  String build() => 'en';
}

class _ShowcaseAdapter implements HttpClientAdapter {
  _ShowcaseAdapter(this.reply);

  final Map<String, dynamic> Function(RequestOptions) reply;
  final requests = <RequestOptions>[];

  @override
  Future<ResponseBody> fetch(
    RequestOptions options,
    Stream<Uint8List>? requestStream,
    Future<void>? cancelFuture,
  ) async {
    requests.add(options);
    final result = reply(options);
    if (result['bytes'] case final Uint8List bytes) {
      return ResponseBody.fromBytes(
        bytes,
        200,
        headers: {
          'content-type': ['image/jpeg'],
        },
      );
    }
    return ResponseBody.fromString(
      jsonEncode(result),
      200,
      headers: {
        Headers.contentTypeHeader: [Headers.jsonContentType],
      },
    );
  }

  @override
  void close({bool force = false}) {}
}

Map<String, dynamic> _video(String number, {String? path}) => {
  'path': path ?? 'file:///library/$number.mp4',
  'number': number,
  'title': 'Title for $number',
};

Map<String, dynamic> _page(int page, int totalPages, String number) => {
  'success': true,
  'videos': [_video(number)],
  'total': totalPages,
  'page': page,
  'total_pages': totalPages,
  'per_page': 45,
  'paged': true,
};

Future<ProviderContainer> _pumpShowcase(
  WidgetTester tester,
  _ShowcaseAdapter adapter,
) async {
  tester.view.devicePixelRatio = 1;
  tester.view.physicalSize = const Size(520, 800);
  addTearDown(tester.view.resetDevicePixelRatio);
  addTearDown(tester.view.resetPhysicalSize);
  final container = ProviderContainer(
    overrides: [
      localeProvider.overrideWith(_EnglishLocale.new),
      apiClientProvider.overrideWithValue(
        ApiClient(port: 8765, token: 'test', httpClientAdapter: adapter),
      ),
    ],
  );
  addTearDown(container.dispose);
  await tester.pumpWidget(
    UncontrolledProviderScope(
      container: container,
      child: const MaterialApp(home: ShowcasePage()),
    ),
  );
  await tester.pumpAndSettle();
  return container;
}

Finder _detailHeading(String number) =>
    find.descendant(of: find.byType(AppBar), matching: find.text(number));

void main() {
  testWidgets('analysis selection transmits integer IDs as JSON and clears back to normal paging', (tester) async {
    final adapter = _ShowcaseAdapter((o) {
      if (o.path == '/api/showcase/videos') {
        return _page(1, 1, o.method == 'POST' ? 'S-102' : 'B-105');
      }
      return {'success':true};
    });
    final container = await _pumpShowcase(tester, adapter);
    container.read(insightSelectionProvider.notifier).set((ids: [8,300,722], label: 'Three films'));
    await tester.pump();
    await tester.pumpAndSettle();
    final request = adapter.requests.lastWhere((o) => o.path == '/api/showcase/videos');
    expect(request.method, 'POST');
    expect(request.contentType, Headers.jsonContentType);
    expect(request.data, [8,300,722]);
    expect(find.text('S-102'), findsOneWidget);
    expect(find.text('Three films'), findsOneWidget);
    container.read(insightSelectionProvider.notifier).set(null);
    await tester.pump();
    await tester.pumpAndSettle();
    expect(adapter.requests.lastWhere((o)=>o.path=='/api/showcase/videos').method, 'GET');
    expect(find.text('B-105'), findsOneWidget);
  });

  for (final list in [false, true]) {
    testWidgets('video heart on ${list ? "list" : "grid"} changes grades without opening details', (tester) async {
      final ratings = <String>[];
      var failed = false;
      final adapter = _ShowcaseAdapter((o) {
        if (o.path == '/api/user-rating') {
          final body = o.data as Map;
          expect(body['file_path'], 'file:///library/Q-123.mp4');
          expect(body['picked'], body['tier'] != 'none');
          if (failed) return {'success': false, 'error': 'Unavailable'};
          ratings.add(body['tier'] as String);
          return {'success':true,'results':[{'path':body['file_path'],'ok':true}]};
        }
        return _page(1,1,'Q-123');
      });
      await _pumpShowcase(tester, adapter);
      if (list) {
        await tester.tap(find.byIcon(Icons.tune_rounded));
        await tester.pumpAndSettle();
        await tester.ensureVisible(find.text('List'));
        await tester.tap(find.text('List'));
        await tester.pumpAndSettle();
        expect(find.byType(ListTile), findsWidgets);
      }
      final heart = find.byKey(const ValueKey('video-favorite:file:///library/Q-123.mp4'));
      expect(heart, findsOneWidget);
      if (!list) {
        final button = tester.widget<IconButton>(heart);
        final decoration = (button.icon as DecoratedBox).decoration as BoxDecoration;
        expect(decoration.color!.a, lessThan(0.5));
      }
      Future<void> pick(String choice, {bool longPress = false}) async {
        if (longPress) {
          await tester.longPress(heart);
        } else {
          await tester.tap(heart);
        }
        await tester.pumpAndSettle();
        expect(_detailHeading('Q-123'), findsNothing);
        await tester.tap(find.text(choice));
        await tester.pumpAndSettle();
      }
      await tester.tap(heart);
      await tester.pumpAndSettle();
      expect(ratings, isEmpty);
      // A gallery refresh can rebuild the card behind an open grade sheet.
      tester.element(find.byType(ShowcasePage)).markNeedsBuild();
      await tester.pump();
      expect(find.descendant(of:heart, matching:find.byType(CircularProgressIndicator)), findsNothing);
      await tester.binding.handlePopRoute();
      await tester.pumpAndSettle();
      await pick('Silver');
      expect(find.descendant(of:heart, matching:find.byIcon(Icons.favorite_rounded)),findsOneWidget);
      await tester.tap(heart);
      await tester.pumpAndSettle();
      expect(find.byType(AlertDialog), findsOneWidget);
      expect(find.text('Gold'), findsNothing);
      await tester.tap(find.text('Cancel'));
      await tester.pumpAndSettle();
      expect(ratings, ['silver']);
      await pick('Bronze', longPress: true);
      failed = true;
      await pick('Gold', longPress: true);
      expect(find.text('Unavailable'), findsOneWidget);
      failed = false;
      await tester.tap(heart);
      await tester.pumpAndSettle();
      expect(ratings,['silver','bronze']);
      await tester.tap(find.text('Confirm'));
      await tester.pumpAndSettle();
      expect(ratings,['silver','bronze','none']);
      expect(find.descendant(of:heart,matching:find.byIcon(Icons.favorite_border_rounded)),findsOneWidget);
    });
  }

  testWidgets('video detail confirms removal, preserves grade on cancel and supports long press', (tester) async {
    final ratings = <String>[];
    final adapter = _ShowcaseAdapter((o) {
      if (o.path == '/api/user-rating') {
        final body = o.data as Map;
        ratings.add(body['tier'] as String);
        return {'success': true, 'results': [{'path': body['file_path'], 'ok': true}]};
      }
      return {..._page(1, 1, 'Q-123'), 'videos': [{..._video('Q-123'), 'user_rating': 2}]};
    });
    await _pumpShowcase(tester, adapter);
    await tester.tap(find.text('Q-123').first);
    await tester.pumpAndSettle();
    expect(_detailHeading('Q-123'), findsOneWidget);
    final icon = find.byIcon(Icons.favorite_rounded).hitTestable();
    expect(tester.widget<Icon>(icon).color, const Color(0xffd6d6d6));
    await tester.tap(icon);
    await tester.pumpAndSettle();
    expect(ratings, isEmpty);
    expect(find.byType(AlertDialog), findsOneWidget);
    await tester.tap(find.text('Cancel'));
    await tester.pumpAndSettle();
    expect(ratings, isEmpty);
    await tester.longPress(icon);
    await tester.pumpAndSettle();
    await tester.tap(find.text('Bronze'));
    await tester.pumpAndSettle();
    expect(ratings, ['bronze']);
    await tester.tap(icon);
    await tester.pumpAndSettle();
    await tester.tap(find.text('Confirm'));
    await tester.pumpAndSettle();
    expect(ratings, ['bronze', 'none']);
  });

  testWidgets('duplicate review never chooses a primary name on its own', (tester) async {
    var merged = false;
    Map<String,dynamic> info(String n) => {
      'name':n, 'locked':[], 'aliases':[], 'count':1, 'fields':{'height':'167cm'}
    };
    final adapter = _ShowcaseAdapter((o) {
      if(o.path.endsWith('/duplicates')) {
        return {
        'success':true,'pairs':[if(!merged) {'name':'Aki','other':'秋','reason':'linked'}],
        };
      }
      if(o.path.endsWith('/preview')) {
        return {
        'success':true,'keep':info('Aki'),'other':info('秋'),'affected':2,'revision':'v',
        };
      }
      if(o.path.endsWith('/merge')){
        merged=true;
        return {'success':true,'name':'秋','revision':'next'};
      }
      if(o.path.startsWith('/api/actresses')) return {'actresses':[]};
      return _page(1,1,'V-001');
    });
    await _pumpShowcase(tester,adapter);
    Future<void> tap(Finder f) async {
      await tester.ensureVisible(f);
      await tester.tap(f);
      await tester.pumpAndSettle();
    }
    await tap(find.text('Actresses'));
    await tap(find.byKey(const Key('review-duplicates')));
    await tap(find.text('Same linked profile'));
    expect(find.text('Compare profiles'), findsOneWidget);
    expect(tester.widget<FilledButton>(find.widgetWithText(FilledButton,'Confirm merge · 2 videos')).onPressed,isNull);
    await tap(find.text('秋'));
    expect(merged,isFalse);
    await tap(find.textContaining('Confirm merge'));
    expect(adapter.requests.singleWhere((q)=>q.path.endsWith('/merge')).data,
        {'name':'秋','other':'Aki','revision':'v'});
    expect(find.text('Same linked profile'),findsNothing);
    await tester.pump(const Duration(seconds:5));
    await tester.pumpAndSettle();
    expect(find.text('Profile saved'),findsNothing);
  });

  testWidgets('favorites require a choice and keep actress tools separate from videos', (tester) async {
    final adapter = _ShowcaseAdapter((o) => switch(o.path) {
      '/api/actresses/library' => {'actresses': [
        {'primary_name':'BronzeOne', 'video_count':5, 'is_favorite':true},
        {'primary_name':'GoldTall', 'video_count':1, 'is_favorite':true},
        {'primary_name':'GoldMissing', 'video_count':4, 'is_favorite':true},
        {'primary_name':'GoldShort', 'video_count':3, 'is_favorite':true},
        {'primary_name':'Tall', 'video_count':1, 'height':'178cm'},
        {'primary_name':'Tiny', 'video_count':10, 'height':'155cm'},
      ]},
      '/api/actresses' => {'actresses': [
        {'name':'GoldTall','grade':1,'height':'175cm'},
        {'name':'GoldShort','grade':1,'height':'160cm'},
        {'name':'GoldMissing','grade':1},
        {'name':'BronzeOne','grade':3,'height':'176cm'},
      ]},
      _ => _page(1,1,'X-123'),
    });
    await _pumpShowcase(tester,adapter);
    tester.view.physicalSize = const Size(400,960);
    Future<void> tap(Finder f) async {
      await tester.ensureVisible(f);
      await tester.tap(f);
      await tester.pumpAndSettle();
    }
    final names = {'GoldShort','GoldTall','GoldMissing','BronzeOne','Tall','Tiny'};
    List<String> visible() => tester.widgetList<Text>(find.byType(Text))
        .map((w) => w.data ?? '').where(names.contains).toList();
    await tap(find.text('Favorites'));
    expect(find.byKey(const Key('featured-videos')), findsOneWidget);
    expect(find.byKey(const Key('featured-actresses')), findsOneWidget);
    await tester.binding.handlePopRoute();
    await tester.pumpAndSettle();
    expect(find.text('X-123'), findsOneWidget);
    await tap(find.text('Favorites'));
    await tap(find.byKey(const Key('featured-actresses')));
    expect(visible(), ['GoldMissing','GoldShort','GoldTall','BronzeOne']);
    expect(find.byTooltip('Quality'), findsNothing);
    await tap(find.byIcon(Icons.tune_rounded));
    expect(find.text('Height'), findsOneWidget);
    expect(find.text('File size'), findsNothing);
    await tap(find.text('Height'));
    await tap(find.text('Apply'));
    expect(visible(), ['GoldTall','GoldShort','GoldMissing','BronzeOne']);
    expect(find.textContaining('175'), findsWidgets);
    await tap(find.byIcon(Icons.tune_rounded));
    await tap(find.text('List'));
    await tap(find.text('Apply'));
    expect(find.byKey(const Key('actor-list')), findsOneWidget);
    expect(visible(), ['GoldTall','GoldShort','GoldMissing','BronzeOne']);
    expect(adapter.requests.where((r)=>r.path=='/api/actresses/library'),hasLength(1));
    await tap(find.text('Actresses'));
    expect(visible(), ['GoldTall','GoldShort','GoldMissing','BronzeOne','Tall','Tiny']);
    await tap(find.text('Favorites'));
    await tap(find.byKey(const Key('featured-videos')));
    expect(find.byTooltip('Quality'), findsOneWidget);
    expect(find.text('X-123'), findsOneWidget);
    expect(adapter.requests.lastWhere((r)=>r.path=='/api/showcase/videos').queryParameters,
        containsPair('favorites_only',true));
    await tap(find.byIcon(Icons.tune_rounded));
    expect(find.text('Height'), findsNothing);
  });

  testWidgets('the wall asks before saving an actress grade and cancel does nothing', (tester) async {
    final adapter = _ShowcaseAdapter((o) => switch (o.path) {
      '/api/actresses/library' => {
        'actresses': [{'primary_name':'Lia','video_count':1}],
      },
      '/api/actresses' => {'actresses': []},
      '/api/actresses/favorite' => {'success':true, 'lookup_needed':false},
      _ => _page(1, 1, 'TEST'),
    });
    await _pumpShowcase(tester, adapter);
    await tester.tap(find.text('Actresses'));
    await tester.pumpAndSettle();
    final heart = find.byIcon(Icons.favorite_border_rounded).last;
    await tester.tap(heart);
    await tester.pumpAndSettle();
    final writes = adapter.requests.where((o) => o.method == 'POST');
    expect(writes, isEmpty);
    await tester.binding.handlePopRoute();
    await tester.pumpAndSettle();
    expect(writes, isEmpty);
    await tester.tap(heart);
    await tester.pumpAndSettle();
    await tester.tap(find.text('Silver'));
    await tester.pumpAndSettle();
    expect(writes.single.data, {'name':'Lia', 'tier':'silver'});
    final selected = tester.widget<Icon>(find.byIcon(Icons.favorite_rounded)).color!;
    expect(selected.withValues(alpha: 1), const Color(0xffd6d6d6));
    expect(selected.a, lessThan(1));
  });

  testWidgets('portrait area stays tall on the wall and detail keeps the top of a new photo', (tester) async {
    final server = _ShowcaseAdapter((o) => switch (o.path) {
      '/api/actresses/library' => {
        'actresses': [
          {'primary_name': 'Ada', 'video_count': 5, 'photo_url': '/portrait'},
        ],
      },
      '/api/actresses' => {'actresses': []},
      '/api/actresses/Ada' => {
        'actress': {'name': 'Ada', 'photo_url': '/portrait', 'is_favorite': false},
      },
      _ => _page(1, 1, 'T-101'),
    });
    await _pumpShowcase(tester, server);
    await tester.tap(find.text('Actresses'));
    await tester.pumpAndSettle();
    final photo = find.byWidgetPredicate((w) =>
        w is OpenAverNetworkImage && w.url == '/portrait');
    void checkPortrait() {
      final size = tester.getSize(photo);
      expect(size.height / size.width, closeTo(1.5, 0.025));
      final image = tester.widget<OpenAverNetworkImage>(photo);
      expect(image.fit, BoxFit.cover);
      expect(image.alignment, Alignment.topCenter);
    }
    for (final width in [360.0, 520.0, 800.0]) {
      tester.view.physicalSize = Size(width, 820);
      await tester.pumpAndSettle();
      checkPortrait();
      expect(tester.getBottomLeft(photo).dy, lessThan(tester.getTopLeft(find.text('Ada')).dy));
    }
    await tester.tap(photo);
    await tester.pumpAndSettle();
    checkPortrait();
    tester.view.physicalSize = const Size(380, 820);
    await tester.pumpAndSettle();
    checkPortrait();
  });

  test('new portraits protect the top edge while explicit focal choices win', () {
    final actor = ActressProfile.fromJson({'name': 'Test'});
    expect(actor.focalAlignment, Alignment.topCenter);
    expect(actor.copyWith(autoFocal: 'NaN,0.7').focalAlignment, Alignment.topCenter);
    expect(actor.copyWith(cropMode: 'manual', autoFocal: '0.25,0.75').focalAlignment,
        const Alignment(-0.5, 0.5));
    expect(actor.copyWith(cropMode: 'default').focalAlignment, Alignment.center);
  });

  testWidgets(
    'favorites sort by grade, work count and name; nonfavorites follow',
    (tester) async {
      final rows = <String, int>{
        'Others': 91,
        'Copper': 81,
        'Silver': 55,
        'Zoe': 2,
        'Ada': 2,
        'Gold': 7,
      };
      var goldGrade = 1;
      final adapter = _ShowcaseAdapter((o) {
        if (o.path == '/api/actresses/cards/grade') {
          expect(o.data, {'name': 'Gold', 'tier': 'bronze'});
          goldGrade = 3;
          return {'success': true};
        }
        if (o.path == '/api/actresses/library') {
          return {
            'actresses': [
              for (final row in rows.entries)
                {
                  'primary_name': row.key,
                  'names': [row.key],
                  'video_count': row.value,
                  'is_favorite': row.key != 'Others',
                },
            ],
          };
        }
        if (o.path == '/api/actresses') {
          return {
            'actresses': [
              for (final name in [...rows.keys.skip(1), 'NoWorks'])
                {
                  'name': name,
                  'grade': name == 'Copper'
                      ? 3
                      : name == 'Silver'
                      ? 2
                      : name == 'Gold'
                      ? goldGrade
                      : 1,
                  'is_favorite': true,
                },
            ],
          };
        }
        return _page(1, 1, 'X-123');
      });
      await _pumpShowcase(tester, adapter);
      tester.view.physicalSize = const Size(530, 1350);
      await tester.pumpAndSettle();
      await tester.tap(find.text('Actresses'));
      await tester.pumpAndSettle();
      List<String> visible() => tester
          .widgetList<Text>(find.byType(Text))
          .map((t) => t.data ?? '')
          .where((s) => rows.containsKey(s) || s == 'NoWorks')
          .toList();
      expect(visible(), [
        'Gold',
        'Ada',
        'Zoe',
        'NoWorks',
        'Silver',
        'Copper',
        'Others',
      ]);
      await tester.tap(find.text('Favorites'));
      await tester.pumpAndSettle();
      await tester.tap(find.byKey(const Key('featured-actresses')));
      await tester.pumpAndSettle();
      expect(visible(), ['Gold', 'Ada', 'Zoe', 'NoWorks', 'Silver', 'Copper']);
      await tester.tap(find.text('Gold'));
      await tester.pumpAndSettle();
      await tester.longPress(find.byIcon(Icons.favorite_rounded).first);
      await tester.pumpAndSettle();
      await tester.tap(find.text('Bronze').last);
      await tester.pumpAndSettle();
      await tester.pageBack();
      await tester.pumpAndSettle();
      expect(visible(), ['Ada', 'Zoe', 'NoWorks', 'Silver', 'Copper', 'Gold']);
    },
  );

  test(
    'manual actor profile honors explicit unfavorite over legacy photo key',
    () {
      final local = ActressProfile.fromJson({
        'name': 'Ada',
        'photo_source': null,
        'is_favorite': false,
        'grade': 0,
      });
      expect(local.isFavorite, isFalse);
      expect(local.grade, 0);
      expect(
        ActressProfile.fromJson({
          'name': 'Ada',
          'photo_source': 'local',
        }).isFavorite,
        isTrue,
      );
    },
  );

  testWidgets(
    'preview, switch and dismiss are local, only explicitly sent frame gets matched',
    (tester) async {
      final preview = base64Decode(
        'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=',
      );
      final requests = <dynamic>[];
      final sends = <FormData>[];
      final adapter = _ShowcaseAdapter((o) {
        if (o.path == '/api/showcase/videos') return _page(1, 1, 'DEMO-777');
        if (o.path == '/api/gallery/video-frame') {
          requests.add(o.data);
          return {'bytes': preview};
        }
        if (o.path == '/api/image-search') {
          sends.add(o.data as FormData);
          return {
            'success': true,
            'candidates': [
              {'number': 'SAMPLE-123', 'similarity': 97.5},
            ],
          };
        }
        return {'success': true};
      });
      await _pumpShowcase(tester, adapter);
      await tester.tap(find.text('DEMO-777'));
      await tester.pumpAndSettle();
      await tester.tap(find.byTooltip('Find by video frame'));
      await tester.pumpAndSettle();
      expect(requests.single, {
        'path': 'file:///library/DEMO-777.mp4',
        'percent': 50,
      });
      expect(find.textContaining('avscan.cc'), findsOneWidget);
      await tester.tap(find.text('75%'));
      await tester.pumpAndSettle();
      expect(requests.last['percent'], 75);
      expect(sends, isEmpty);
      await tester.tap(find.byKey(const Key('cancel-frame')));
      await tester.pumpAndSettle();
      expect(sends, isEmpty);
      await tester.tap(find.byTooltip('Find by video frame'));
      await tester.pumpAndSettle();
      await tester.tap(find.byKey(const Key('send-frame')));
      await tester.pumpAndSettle();
      expect(sends.single.fields, isEmpty);
      expect(sends.single.files.single.value.filename, 'frame.jpg');
      expect(sends.single.files.single.value.length, preview.length);
      expect(find.text('SAMPLE-123'), findsOneWidget);
      expect(
        adapter.requests.where((o) => o.path == '/api/search/stream'),
        isEmpty,
      );
    },
  );

  testWidgets(
    'compact actor comparison requires confirmation, can swap and undo',
    (tester) async {
      final ada = <String, dynamic>{
        'success': true,
        'name': 'Ada',
        'fields': {'hobby': 'Reading'},
        'aliases': ['An old alias with a very long name'],
        'locked': ['hobby'],
        'revision': 'v1',
        'undo': '',
        'count': 2,
      };
      final bea = {
        ...ada,
        'name': 'Bea',
        'count': 1,
        'fields': {
          'hobby': 'Swimming',
          'agency': 'A very long title for a film studio',
        },
      };
      final adapter = _ShowcaseAdapter((o) {
        if (o.path == '/api/actresses/library') {
          return {
            'actresses': [
              {
                'primary_name': 'Ada',
                'names': ['Ada'],
                'video_count': 2,
                'is_favorite': false,
              },
            ],
          };
        }
        if (o.path == '/api/actresses/cards/info') return ada;
        if (o.path == '/api/actresses/cards/choices') {
          return {
            'success': true,
            'names': ['Ada', 'Bea'],
          };
        }
        if (o.path == '/api/actresses/cards/preview') {
          return {
            'success': true,
            'keep': ada,
            'other': bea,
            'revision': 'pair',
            'affected': 2,
          };
        }
        if (o.path == '/api/actresses/cards/merge') {
          return {...bea, 'revision': 'v2', 'undo': 'Ada'};
        }
        if (o.path == '/api/actresses/cards/undo') return bea;
        if (o.path == '/api/showcase/videos') return _page(1, 1, 'X-120');
        return {'success': true};
      });
      await _pumpShowcase(tester, adapter);
      await tester.ensureVisible(find.text('Actresses'));
      await tester.tap(find.text('Actresses'));
      await tester.pumpAndSettle();
      await tester.tap(find.text('Ada').first);
      await tester.pumpAndSettle();
      await tester.tap(find.byTooltip('Edit profile'));
      await tester.pumpAndSettle();
      tester.view.physicalSize = const Size(320, 600);
      await tester.pumpAndSettle();
      await tester.tap(find.text('Merge duplicates'));
      await tester.pumpAndSettle();
      tester.view.viewInsets = const FakeViewPadding(bottom: 210);
      addTearDown(tester.view.resetViewInsets);
      await tester.pumpAndSettle();
      await tester.tap(find.text('Bea'));
      tester.view.resetViewInsets();
      await tester.pumpAndSettle();
      expect(find.text('Compare profiles'), findsOneWidget);
      expect(adapter.requests.where((o) => o.path.endsWith('/merge')), isEmpty);
      await tester.tap(find.text('Bea'));
      await tester.pumpAndSettle();
      await tester.tap(find.textContaining('Confirm merge'));
      await tester.pumpAndSettle();
      expect(
        adapter.requests.singleWhere((o) => o.path.endsWith('/merge')).data,
        {'name': 'Bea', 'other': 'Ada', 'revision': 'pair'},
      );
      await tester.tap(find.text('Undo last merge'));
      await tester.pumpAndSettle();
      await tester.tap(find.text('Confirm'));
      await tester.pumpAndSettle();
      expect(
        adapter.requests.singleWhere((o) => o.path.endsWith('/undo')).data,
        {'name': 'Bea', 'revision': 'v2'},
      );
      expect(tester.takeException(), isNull);
    },
  );

  testWidgets('manual actor fields are saved with locks without favoriting', (
    tester,
  ) async {
    final info = <String, dynamic>{
      'success': true,
      'name': 'Ada',
      'fields': {'hobby': 'Reading'},
      'aliases': ['A1'],
      'locked': [],
      'revision': 'v1',
      'undo': '',
    };
    final adapter = _ShowcaseAdapter((o) {
      if (o.path == '/api/actresses/library') {
        return {
          'actresses': [
            {
              'primary_name': 'Ada',
              'names': ['Ada', 'A1'],
              'video_count': 2,
              'is_favorite': false,
            },
          ],
        };
      }
      if (o.path == '/api/actresses/cards/info') return info;
      if (o.path == '/api/actresses/cards/edit') {
        return {
          ...info,
          'revision': 'v2',
          'fields': {'hobby': 'Travel'},
          'locked': ['hobby'],
        };
      }
      if (o.path == '/api/showcase/videos') return _page(1, 1, 'X-120');
      return {'success': true};
    });
    await _pumpShowcase(tester, adapter);
    await tester.tap(find.text('Actresses'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Ada').first);
    await tester.pumpAndSettle();
    await tester.tap(find.byTooltip('Edit profile'));
    await tester.pumpAndSettle();
    final field = find.byKey(const ValueKey('actor-hobby'));
    await tester.ensureVisible(field);
    await tester.pumpAndSettle();
    await tester.enterText(field, 'Travel');
    await tester.tap(find.byKey(const ValueKey('lock-hobby')));
    await tester.pumpAndSettle();
    await tester.tap(find.byKey(const ValueKey('actor-save')));
    await tester.pumpAndSettle();
    final write = adapter.requests.singleWhere((o) => o.method == 'POST');
    expect(write.path, '/api/actresses/cards/edit');
    expect(write.data['locked'], ['hobby']);
    expect(write.data['fields'], {'hobby': 'Travel'});
    expect(write.data['revision'], 'v1');
    expect(tester.takeException(), isNull);
  });

  testWidgets(
    'blacklist suggests library tags, batch adds and restores without erasing raw tags',
    (tester) async {
      final hidden = <String>{};
      final adapter = _ShowcaseAdapter((o) {
        if (o.path == '/api/tags/top') {
          expect(o.queryParameters['limit'], inInclusiveRange(1, 30));
          return {
            'success': true,
            'items': [
              for (final t in ['Popular', 'Bluray', 'Studio'])
                if (!hidden.contains(t)) {'tag': t, 'count': 5},
            ],
          };
        }
        expect(o.path, '/api/tags/hidden');
        if (o.method == 'POST') {
          hidden.addAll((o.data['add'] ?? <String>[]) as List<String>);
          hidden.removeAll((o.data['remove'] ?? <String>[]) as List<String>);
        }
        return {
          'success': true,
          'entries': hidden.toList(),
          'effective': hidden.map((t) => t.toLowerCase()).toList(),
        };
      });
      await tester.pumpWidget(
        ProviderScope(
          overrides: [
            localeProvider.overrideWith(_EnglishLocale.new),
            apiClientProvider.overrideWithValue(
              ApiClient(port: 8765, token: 'test', httpClientAdapter: adapter),
            ),
          ],
          child: const MaterialApp(home: HiddenTagsPage()),
        ),
      );
      await tester.pumpAndSettle();
      await tester.tap(find.widgetWithText(ActionChip, 'Popular'));
      await tester.pumpAndSettle();
      expect(hidden, {'Popular'});
      expect(find.widgetWithText(InputChip, 'Popular'), findsOneWidget);
      expect(find.widgetWithText(ActionChip, 'Popular'), findsNothing);
      await tester.enterText(find.byType(TextField), 'Bluray, Studio');
      await tester.tap(find.text('Add'));
      await tester.pumpAndSettle();
      expect(hidden, {'Popular', 'Bluray', 'Studio'});
      await tester.tap(find.text('Clear'));
      await tester.pumpAndSettle();
      await tester.tap(find.text('Confirm'));
      await tester.pumpAndSettle();
      expect(hidden, isEmpty);
      expect(find.widgetWithText(ActionChip, 'Popular'), findsOneWidget);
    },
  );

  testWidgets('holding a tag hides it and its aliases with no NFO request', (
    tester,
  ) async {
    var saved = false;
    final adapter = _ShowcaseAdapter((options) {
      if (options.path == '/api/showcase/videos') {
        final page = _page(1, 1, 'TEST-102');
        page['videos'][0]['tags'] = saved ? 'Other' : 'HD,Other';
        page['videos'][0]['user_tags'] = saved ? ['Mine'] : ['UHD', 'Mine'];
        return page;
      }
      if (options.path == '/api/tags/hidden' && options.method == 'POST') {
        saved = true;
        return {
          'success': true,
          'entries': ['HD'],
          'effective': ['hd', 'uhd'],
        };
      }
      return {'success': true};
    });
    await _pumpShowcase(tester, adapter);
    await tester.tap(find.text('TEST-102'));
    await tester.pumpAndSettle();
    await tester.ensureVisible(find.text('HD'));
    await tester.pumpAndSettle();
    await tester.longPress(find.text('HD'));
    await tester.pumpAndSettle();
    expect(find.text('Hide tag'), findsOneWidget);
    await tester.tap(find.text('Hide tag'));
    await tester.pumpAndSettle();
    expect(find.text('HD'), findsNothing);
    expect(find.text('UHD'), findsNothing);
    expect(find.text('Other'), findsOneWidget);
    expect(find.text('Mine'), findsOneWidget);
    final write = adapter.requests.singleWhere((o) => o.method == 'POST');
    expect(write.path, '/api/tags/hidden');
    expect(write.data['add'], ['HD']);
  });

  testWidgets('holding a heart selects a grade and filtering is server paged', (
    tester,
  ) async {
    final adapter = _ShowcaseAdapter((options) {
      if (options.path == '/api/showcase/videos') {
        return _page(1, 1, 'TEST-101');
      }
      if (options.path == '/api/user-rating') {
        return {
          'success': true,
          'results': [
            {'path': 'file:///library/TEST-101.mp4', 'ok': true},
          ],
        };
      }
      return {'success': true};
    });
    await _pumpShowcase(tester, adapter);
    await tester.tap(find.text('TEST-101'));
    await tester.pumpAndSettle();
    await tester.longPress(find.byIcon(Icons.favorite_border_rounded));
    await tester.pumpAndSettle();
    expect(find.text('Silver'), findsOneWidget);
    await tester.tap(find.text('Silver'));
    await tester.pumpAndSettle();
    expect(
      adapter.requests.singleWhere((o) => o.path == '/api/user-rating').data,
      {
        'file_path': 'file:///library/TEST-101.mp4',
        'picked': true,
        'tier': 'silver',
      },
    );
    await tester.pageBack();
    await tester.pumpAndSettle();
    await tester.tap(find.text('Favorites'));
    await tester.pumpAndSettle();
    await tester.tap(find.byKey(const Key('featured-videos')));
    await tester.pumpAndSettle();
    await tester.tap(find.byTooltip('Filter by grade'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('At least'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Silver'));
    await tester.pumpAndSettle();
    final q = adapter.requests
        .lastWhere((r) => r.path == '/api/showcase/videos')
        .queryParameters;
    expect(q['favorite_tier'], 'silver');
    expect(q['favorite_op'], 'gte');
    expect(q['favorites_only'], isTrue);
    expect(q['page'], 1);
  });

  testWidgets('a real file tier filter requests the selected resolution', (
    tester,
  ) async {
    final adapter = _ShowcaseAdapter((options) {
      if (options.path != '/api/showcase/videos') return {'success': true};
      return _page(
        1,
        1,
        options.queryParameters['quality'] == '4K' ? 'UHD-HIT' : 'ALL-001',
      );
    });
    await _pumpShowcase(tester, adapter);
    await tester.tap(find.byTooltip('Quality'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('4K').last);
    await tester.pumpAndSettle();
    expect(find.text('UHD-HIT'), findsOneWidget);
    expect(
      adapter.requests
          .lastWhere((r) => r.path == '/api/showcase/videos')
          .queryParameters['mobile_view'],
      isTrue,
    );
  });

  testWidgets(
    'switch edition replaces file and technical details without adding pages',
    (tester) async {
      final adapter = _ShowcaseAdapter((options) {
        if (options.path != '/api/showcase/videos') return {'success': true};
        return {
          ..._page(1, 1, 'ABC-123'),
          'videos': [
            {
              ..._video('ABC-123'),
              'media': {
                'tier': 'FHD',
                'width': 1920,
                'height': 1080,
                'duration_ms': 62000,
                'codec': 'H.264',
                'audio_codec': 'AAC',
                'audio_tracks': 2,
                'audio_channels': 6,
                'fps': 24,
              },
              'other_versions': [
                {
                  ..._video('ABC-123', path: 'file:///library/second.mp4'),
                  'title': 'Another edition',
                  'media': {
                    'tier': '4K',
                    'width': 3840,
                    'height': 2160,
                    'duration_ms': 125000,
                    'codec': 'HEVC',
                    'fps': 25,
                  },
                },
              ],
            },
          ],
        };
      });
      await _pumpShowcase(tester, adapter);
      expect(find.textContaining('FHD'), findsOneWidget);
      await tester.tap(find.text('ABC-123'));
      await tester.pumpAndSettle();
      expect(find.textContaining('1920 × 1080'), findsOneWidget);
      expect(find.textContaining('AAC · 6 ch'), findsOneWidget);
      final switcher = find.byKey(
        const ValueKey('version:file:///library/second.mp4'),
      );
      await tester.ensureVisible(switcher);
      await tester.tap(switcher);
      await tester.pumpAndSettle();
      expect(find.textContaining('AAC · 6 ch'), findsNothing);
      expect(find.textContaining('3840 × 2160'), findsOneWidget);
      expect(find.text('Another edition'), findsOneWidget);
      expect(find.text('1 / 1'), findsOneWidget);
      expect(
        adapter.requests
            .where((r) => r.path == '/api/showcase/media-version')
            .single
            .data,
        {'path': 'file:///library/second.mp4'},
      );
      await tester.pageBack();
      await tester.pumpAndSettle();
      expect(find.textContaining('4K'), findsOneWidget);
      expect(tester.takeException(), isNull);
    },
  );

  testWidgets(
    'an insertion while deep in the library restores the visible card',
    (tester) async {
      int start = 0;
      final adapter = _ShowcaseAdapter((options) {
        if (options.path != '/api/showcase/videos') return {'success': true};
        return {
          ..._page(1, 1, 'N'),
          'total': 40,
          'videos': [for (var i = start; i < 40; i++) _video('ROW-$i')],
        };
      });
      final container = await _pumpShowcase(tester, adapter);
      await tester.drag(
        find.byType(CustomScrollView).first,
        const Offset(0, -1430),
      );
      await tester.pumpAndSettle();
      final texts = find
          .byWidgetPredicate(
            (v) => v is Text && (v.data ?? '').startsWith('ROW-'),
          )
          .hitTestable();
      final value = tester.widget<Text>(texts.first).data!;
      final before = tester.getTopLeft(find.text(value)).dy;
      start = -6;
      container.read(libraryRevisionProvider.notifier).bump();
      await tester.pumpAndSettle();
      expect(find.text(value).hitTestable(), findsOneWidget);
      expect(tester.getTopLeft(find.text(value)).dy, closeTo(before, 1));
    },
  );

  testWidgets(
    'typing keeps the existing grid mounted until the latest filter returns',
    (tester) async {
      final adapter = _ShowcaseAdapter((options) {
        if (options.path != '/api/showcase/videos') return {'success': true};
        return _page(1, 1, options.queryParameters['q'] ?? 'PREVIOUS');
      });
      await _pumpShowcase(tester, adapter);
      final card = tester.element(find.text('PREVIOUS'));
      for (final query in ['F', 'FI', 'FILM']) {
        await tester.enterText(find.byType(TextField), query);
        await tester.pump(const Duration(milliseconds: 105));
        expect(find.text('PREVIOUS'), findsOneWidget);
        expect(tester.element(find.text('PREVIOUS')), same(card));
        expect(find.byType(LinearProgressIndicator), findsOneWidget);
        expect(find.byType(CircularProgressIndicator), findsNothing);
        expect(find.text('PREVIOUS').hitTestable(), findsNothing);
      }
      await tester.pump(const Duration(milliseconds: 285));
      await tester.pumpAndSettle();
      expect(find.text('PREVIOUS'), findsNothing);
      expect(find.text('FILM'), findsWidgets);
      expect(find.byType(LinearProgressIndicator), findsNothing);
      final queries = adapter.requests.where(
        (r) => r.path == '/api/showcase/videos',
      );
      expect(queries.map((r) => r.queryParameters['q']), [null, 'FILM']);
    },
  );

  testWidgets(
    'filtered random paging keeps the same query when swiping detail',
    (tester) async {
      final adapter = _ShowcaseAdapter((options) {
        if (options.path == '/api/showcase/videos') {
          final query = options.queryParameters;
          final page = query['page'] as int;
          return _page(page, query['sort'] == 'random' ? 2 : 1, 'PAGE-$page');
        }
        return {'success': true};
      });
      final container = await _pumpShowcase(tester, adapter);
      container
          .read(showcaseActressFilterProvider.notifier)
          .setActress('Performer');
      container.read(showcaseTagFilterProvider.notifier).setTag('Été');
      await tester.pumpAndSettle();
      await tester.enterText(find.byType(TextField), '  Café  ');
      await tester.pump(const Duration(milliseconds: 300));
      await tester.pumpAndSettle();
      await tester.tap(find.text('Favorites'));
      await tester.pumpAndSettle();
      await tester.tap(find.byKey(const Key('featured-videos')));
      await tester.pumpAndSettle();
      await tester.tap(find.byIcon(Icons.tune_rounded));
      await tester.pumpAndSettle();
      await tester.tap(find.text('Random'));
      await tester.pumpAndSettle();

      await tester.tap(find.text('PAGE-1'));
      await tester.pumpAndSettle();
      expect(_detailHeading('PAGE-1'), findsOneWidget);
      expect(find.text('1 / 2'), findsOneWidget);
      await tester.fling(find.byType(PageView), const Offset(-420, 0), 1000);
      await tester.pumpAndSettle();
      expect(_detailHeading('PAGE-2'), findsOneWidget);

      final requests = adapter.requests
          .where(
            (request) =>
                request.path == '/api/showcase/videos' &&
                request.queryParameters['sort'] == 'random',
          )
          .toList();
      expect(requests, hasLength(2));
      final seed = requests.first.queryParameters['random_seed'];
      expect(seed, isA<int>());
      for (var i = 0; i < requests.length; i++) {
        expect(requests[i].queryParameters, {
          'mobile_view': true,
          'paged': true,
          'page': i + 1,
          'per_page': 45,
          'sort': 'random',
          'order': 'desc',
          'q': 'Café',
          'actress': 'Performer',
          'tag': 'Été',
          'favorites_only': true,
          'random_seed': seed,
        });
      }
    },
  );

  testWidgets(
    'Similar opens the exact record without replacing the source detail',
    (tester) async {
      const targetPath = 'file:///library/edition%20two/TGT-002.mp4';
      final adapter = _ShowcaseAdapter((options) {
        switch (options.path) {
          case '/api/showcase/videos':
            return _page(1, 1, 'SRC-001');
          case '/api/similar-covers/by-number/SRC-001':
            return {
              'results': [_video('TGT-002', path: targetPath)],
            };
          case '/api/showcase/video/lookup':
            return {
              'success': true,
              'video': _video('TGT-002', path: targetPath),
            };
          case '/api/user-rating':
            expect(options.data, {'file_path': targetPath, 'picked': true, 'tier': 'bronze'});
            return {
              'success': true,
              'picked': true,
              'changed': 1,
              'results': [
                {'path': targetPath, 'ok': true},
              ],
            };
          default:
            return {'success': true};
        }
      });
      await _pumpShowcase(tester, adapter);
      await tester.tap(find.text('SRC-001'));
      await tester.pumpAndSettle();
      final vertical = find.byWidgetPredicate(
        (widget) =>
            widget is Scrollable && widget.axisDirection == AxisDirection.down,
      );
      final recommendation = find.text('TGT-002').hitTestable();
      await tester.scrollUntilVisible(
        recommendation,
        250,
        scrollable: vertical,
      );
      await tester.pumpAndSettle();
      await tester.tap(recommendation);
      await tester.pumpAndSettle();
      expect(_detailHeading('TGT-002'), findsOneWidget);
      final lookup = adapter.requests.singleWhere(
        (request) => request.path == '/api/showcase/video/lookup',
      );
      expect(lookup.queryParameters, {
        'mobile_view': true,
        'path': targetPath,
        'number': 'TGT-002',
        'title': 'Title for TGT-002',
      });
      expect(
        adapter.requests.where(
          (request) => request.path == '/api/showcase/videos',
        ),
        hasLength(1),
      );

      await tester.tap(find.byIcon(Icons.favorite_border_rounded));
      await tester.pumpAndSettle();
      await tester.binding.handlePopRoute();
      await tester.pumpAndSettle();
      expect(adapter.requests.where((o) => o.path == '/api/user-rating'), isEmpty);
      await tester.tap(find.byIcon(Icons.favorite_border_rounded));
      await tester.pumpAndSettle();
      await tester.tap(find.text('Bronze'));
      await tester.pumpAndSettle();
      expect(find.byIcon(Icons.favorite_rounded), findsOneWidget);
      await tester.pageBack();
      await tester.pumpAndSettle();
      expect(_detailHeading('SRC-001'), findsOneWidget);
    },
  );
}
