import 'dart:async';
import 'dart:convert';
import 'dart:typed_data';

import 'package:dio/dio.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:flutter_ui/core/api_client.dart';
import 'package:flutter_ui/core/l10n.dart';
import 'package:flutter_ui/features/player/player_subtitles.dart';
import 'package:flutter_ui/features/player/subtitle_button.dart';
import 'package:media_kit/media_kit.dart';

const _first = 'file:////storage/测试 + 100%2520/CD1.mp4';
const _second = 'file:////storage/测试 + 100%2520/CD2.mp4';
const _vtt = 'WEBVTT\n\n00:00:01.000 --> 00:00:02.000\nHello\n';

class _Library implements HttpClientAdapter {
  List<String> names = ['.srt', '.cht.srt'];
  final requests = <RequestOptions>[];
  Future<void> Function()? beforeListing;
  FutureOr<String> Function(String name) content = (name) => _vtt;

  @override
  Future<ResponseBody> fetch(
    RequestOptions options,
    Stream<Uint8List>? requestStream,
    Future<void>? cancelFuture,
  ) async {
    requests.add(options);
    if (options.path == '/api/gallery/subtitles') {
      await beforeListing?.call();
      return ResponseBody.fromString(
        jsonEncode({
          'success': true,
          'subtitles': [
            for (final name in names)
              {
                'name': name,
                'default': name == names.first,
                'label': name == '.srt'
                    ? name
                    : name.substring(0, name.length - 4),
                // The authenticated client must construct its own local route.
                'url': 'https://invalid.example/private',
              },
          ],
        }),
        200,
        headers: {
          Headers.contentTypeHeader: [Headers.jsonContentType],
        },
      );
    }
    if (options.path != '/api/gallery/subtitle') {
      throw StateError('Unexpected endpoint');
    }
    final text = await content(options.queryParameters['name']);
    return ResponseBody.fromString(
      text,
      text.isEmpty ? 404 : 200,
      headers: {
        Headers.contentTypeHeader: ['text/vtt; charset=utf-8'],
      },
    );
  }

  @override
  void close({bool force = false}) {}
}

// Capture the native boundary. No window, mpv instance, media or real network.
class _Decoder extends PlatformPlayer {
  _Decoder() : super(configuration: const PlayerConfiguration());
  final applied = <SubtitleTrack>[];

  void openPart([List<SubtitleTrack> embedded = const []]) {
    state = PlayerState(
      duration: const Duration(minutes: 10),
      tracks: Tracks(
        video: const [VideoTrack('1', null, null)],
        subtitle: [...const Tracks().subtitle, ...embedded],
      ),
    );
    tracksController.add(state.tracks);
  }

  @override
  Future<void> setSubtitleTrack(SubtitleTrack track) async {
    applied.add(track);
    final current = state.tracks.subtitle;
    state = state.copyWith(
      track: state.track.copyWith(subtitle: track),
      tracks: track.data
          ? Tracks(
              subtitle: [
                ...current,
                SubtitleTrack(
                  (current.length - 1).toString(),
                  track.title,
                  track.language,
                ),
              ],
            )
          : state.tracks,
    );
  }
}

void main() {
  late _Library library;
  late _Decoder decoder;
  late PlayerSubtitles subtitles;

  setUp(() {
    library = _Library();
    decoder = _Decoder()..openPart();
    final api = ApiClient(
      port: 8765,
      token: 'fixture',
      httpClientAdapter: library,
    );
    final player = Player(platformPlayer: decoder);
    subtitles = PlayerSubtitles(api, player);
    addTearDown(api.dio.close);
    addTearDown(player.dispose);
    addTearDown(subtitles.dispose);
  });

  Future<bool> select(String id) => subtitles.select(
    subtitles.options.singleWhere((track) => track.id == id),
  );

  test(
    'opens the default as local text with auth and without fetching all languages',
    () async {
      await subtitles.openPart(_first);
      expect(subtitles.selected?.id, '.srt');
      expect(decoder.applied.single.data, isTrue);
      expect(decoder.applied.single.uri, isFalse);
      expect(decoder.applied.single.id, _vtt);
      expect(library.requests.map((r) => r.uri.path), [
        '/api/gallery/subtitles',
        '/api/gallery/subtitle',
      ]);
      for (final request in library.requests) {
        expect(request.uri.host, '127.0.0.1');
        expect(request.uri.queryParameters['path'], _first);
        expect(request.headers['Authorization'], 'Bearer fixture');
        expect(request.followRedirects, isFalse);
      }
      expect(library.requests.last.uri.queryParameters['name'], '.srt');
    },
  );

  test(
    'keeps a preferred language through missing parts and a renamed suffix',
    () async {
      await subtitles.openPart(_first);
      expect(await select('.cht.srt'), isTrue);
      expect(decoder.applied.last.language, 'zh-Hant');
      decoder.openPart();
      library.names = [];
      await subtitles.openPart(_second);
      expect(subtitles.options, isEmpty);
      decoder.openPart();
      library.names = ['.srt', '.en.srt'];
      await subtitles.openPart(_second);
      expect(subtitles.selected?.id, '.srt');
      decoder.openPart();
      library.names = ['.srt', '.zh-TW.SRT'];
      await subtitles.openPart(_first);
      expect(subtitles.selected?.id, '.zh-TW.SRT');
      expect(library.requests.last.uri.queryParameters['path'], _first);
    },
  );

  test(
    'waits for the current native track list and cancels a pending part on switch',
    () async {
      decoder.state = const PlayerState(playing: true);
      await subtitles.openPart(_first);
      expect(library.requests, isEmpty);
      await subtitles.openPart(_second);
      final ready = Completer<void>();
      subtitles.addListener(() {
        if (subtitles.selected?.id == '.srt' && !ready.isCompleted) {
          ready.complete();
        }
      });
      decoder.openPart([const SubtitleTrack('1', 'English SDH', 'eng')]);
      await ready.future.timeout(const Duration(seconds: 3));
      expect(library.requests.map((r) => r.uri.queryParameters['path']), [
        _second,
        _second,
      ]);
      expect(subtitles.options.any((o) => o.id == '1'), isTrue);
    },
  );

  test(
    'off survives manual and automatic part changes without reading a track',
    () async {
      await subtitles.openPart(_first);
      await select('no');
      final previous = library.requests.length;
      decoder.openPart([const SubtitleTrack('1', 'English', 'eng')]);
      await subtitles.openPart(_second);
      expect(subtitles.selected?.id, 'no');
      expect(decoder.applied.last, SubtitleTrack.no());
      expect(library.requests.skip(previous).map((r) => r.uri.path), [
        '/api/gallery/subtitles',
      ]);
      await select('.srt');
      expect(decoder.applied.last.data, isTrue);
    },
  );

  test(
    'keeps embedded subtitles selectable and reuses a loaded sidecar',
    () async {
      decoder.openPart([const SubtitleTrack('1', 'English', 'eng')]);
      await subtitles.openPart(_first);
      expect(
        subtitles.options.map((e) => e.id),
        containsAll(['no', 'auto', '1', '.srt', '.cht.srt']),
      );
      await select('1');
      expect(decoder.applied.last.id, '1');
      final before = library.requests.length;
      await select('.srt');
      expect(decoder.applied.last.id, '2');
      expect(library.requests.length, before);
      await select('1');
      decoder.openPart([
        const SubtitleTrack('1', '日本語', 'jpn'),
        const SubtitleTrack('2', 'English', 'eng'),
      ]);
      await subtitles.openPart(_second);
      expect(decoder.applied.last.id, '2');
      expect(decoder.applied.last.language, 'eng');
      await select('auto');
      expect(decoder.applied.last, SubtitleTrack.auto());
    },
  );

  test(
    'off suppresses embedded subtitles before a delayed listing returns',
    () async {
      await subtitles.openPart(_first);
      await select('no');
      decoder.openPart([const SubtitleTrack('1', 'English', 'eng')]);
      final listing = Completer<void>();
      final requested = Completer<void>();
      library.beforeListing = () {
        requested.complete();
        return listing.future;
      };
      final switching = subtitles.openPart(_second);
      await requested.future;
      final beforeResult = decoder.state.track.subtitle;
      listing.complete();
      await switching;
      expect(beforeResult, SubtitleTrack.no());
      expect(subtitles.selected?.id, 'no');
    },
  );

  test(
    'manual choice survives auto-advance during an outstanding track load',
    () async {
      await subtitles.openPart(_first);
      final pending = Completer<String>();
      final requested = Completer<void>();
      library.content = (name) {
        requested.complete();
        return pending.future;
      };
      final switchTrack = select('.cht.srt');
      await requested.future;
      decoder.openPart();
      library.content = (name) => _vtt.replaceAll('Hello', name);
      await subtitles.openPart(_second);
      pending.complete(_vtt.replaceAll('Hello', 'Old'));
      await switchTrack;
      expect(subtitles.selected?.id, '.cht.srt');
      expect(decoder.applied.last.id, endsWith('\n.cht.srt\n'));
    },
  );

  test(
    'late responses and a menu from an older part cannot override a new part',
    () async {
      final pending = Completer<String>();
      final requested = Completer<void>();
      library.content = (name) {
        if (name == '.cht.srt') {
          requested.complete();
          return pending.future;
        }
        return _vtt;
      };
      await subtitles.openPart(_first);
      final obsolete = subtitles.options.firstWhere(
        (track) => track.id == 'no',
      );
      final switchTrack = select('.cht.srt');
      await requested.future;
      subtitles.clearPart();
      decoder.openPart();
      library.names = ['.ja.srt'];
      await subtitles.openPart(_second);
      pending.complete(_vtt.replaceAll('Hello', 'Obsolete'));
      await switchTrack;
      expect(await subtitles.select(obsolete), isFalse);
      expect(subtitles.selected?.id, '.ja.srt');
      expect(decoder.applied.last.language, 'ja');
      expect(decoder.applied.where((t) => t.id.contains('Obsolete')), isEmpty);
    },
  );

  test(
    'an unavailable or non-VTT track leaves the active subtitle alone',
    () async {
      await subtitles.openPart(_first);
      for (final invalid in ['', '#EXTM3U\nhttps://invalid.example/']) {
        library.content = (name) => invalid;
        expect(await select('.cht.srt'), isFalse);
        expect(subtitles.selected?.id, '.srt');
        expect(decoder.applied.single.id, _vtt);
      }
      decoder.openPart();
      library.content = (name) => _vtt;
      await subtitles.openPart(_second);
      expect(subtitles.selected?.id, '.srt');
    },
  );

  Widget control(String locale) => MaterialApp(
    theme: ThemeData(colorSchemeSeed: const Color(0xFFA78BFA)),
    home: Scaffold(
      body: Center(
        child: SubtitleButton(
          subtitles: subtitles,
          strings: AppStrings(locale),
        ),
      ),
    ),
  );

  testWidgets('subtitle sheet does not inherit the app accent', (tester) async {
    await tester.pumpWidget(control('zh-CN'));
    await tester.runAsync(() => subtitles.openPart(_first));
    await tester.pumpAndSettle();
    await tester.tap(find.byTooltip('字幕'));
    await tester.pumpAndSettle();
    final mark = find.byIcon(Icons.check_rounded);
    final icon = tester.widget<Icon>(mark);
    expect(
      icon.color ?? IconTheme.of(tester.element(mark)).color,
      Colors.white,
    );
    final sheet = tester.element(find.text('关闭字幕'));
    expect(Theme.of(sheet).brightness, Brightness.dark);
    expect(
      Theme.of(tester.element(find.byType(Scaffold))).brightness,
      Brightness.light,
    );
    await tester.tap(find.text('关闭字幕'));
    await tester.pumpAndSettle();
    expect(subtitles.selected?.id, 'no');
  });

  testWidgets(
    'narrow player hides unavailable controls, switches Chinese and turns off',
    (tester) async {
      await tester.binding.setSurfaceSize(const Size(320, 568));
      addTearDown(() => tester.binding.setSurfaceSize(null));
      await tester.pumpWidget(control('zh-CN'));
      expect(find.byTooltip('字幕'), findsNothing);
      await tester.runAsync(() => subtitles.openPart(_first));
      await tester.pumpAndSettle();
      expect(find.byTooltip('字幕'), findsOneWidget);
      await tester.tap(find.byTooltip('字幕'));
      await tester.pumpAndSettle();
      expect(find.text('.srt'), findsOneWidget);
      expect(find.text('.cht.srt'), findsOneWidget);
      await tester.tap(find.text('繁體中文'));
      await tester.pumpAndSettle();
      expect(subtitles.selected?.id, '.cht.srt');
      await tester.tap(find.byTooltip('字幕'));
      await tester.pumpAndSettle();
      await tester.tap(find.text('关闭字幕'));
      await tester.pumpAndSettle();
      expect(find.byIcon(Icons.subtitles_off_rounded), findsOneWidget);
      expect(decoder.applied.last.id, 'no');
      expect(tester.takeException(), isNull);
    },
  );

  testWidgets(
    'short landscape sheet follows a part change and exposes embedded tracks',
    (tester) async {
      await tester.binding.setSurfaceSize(const Size(640, 320));
      addTearDown(() => tester.binding.setSurfaceSize(null));
      await tester.pumpWidget(control('en'));
      await tester.runAsync(() => subtitles.openPart(_first));
      await tester.pumpAndSettle();
      await tester.tap(find.byTooltip('Subtitles'));
      await tester.pumpAndSettle();
      library.names = [];
      decoder.openPart([const SubtitleTrack('1', 'English SDH', 'eng')]);
      await tester.runAsync(() => subtitles.openPart(_second));
      await tester.pumpAndSettle();
      expect(find.text('.cht.srt'), findsNothing);
      final embedded = find.text('English SDH');
      await tester.ensureVisible(embedded);
      await tester.pumpAndSettle();
      await tester.tap(embedded);
      await tester.pumpAndSettle();
      expect(decoder.applied.last.id, '1');
      expect(tester.takeException(), isNull);
    },
  );
}
