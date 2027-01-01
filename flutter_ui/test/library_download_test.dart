import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:flutter_ui/core/api_client.dart';
import 'package:flutter_ui/core/app_providers.dart';
import 'package:flutter_ui/core/models/search_models.dart';
import 'package:flutter_ui/features/downloads/downloads.dart';
import 'package:flutter_ui/features/shared/detail_layout.dart';

class _LocalApi extends ApiClient {
  _LocalApi() : super(port: 8765, token: '');
  String? lastPath;
  @override
  Future<Map<String, dynamic>> getJson(
    String path, {
    Map<String, dynamic>? queryParameters,
    Object? cancelToken,
  }) async {
    if (path == '/api/showcase/video/lookup') {
      lastPath = queryParameters?['path'];
      return {'success': false};
    }
    return {
      'data': {
        'gallery': {
          'directories': [
            {'path': '/offline', 'readonly': true},
            {'path': '/Movies/Sample', 'readonly': false},
          ],
        },
      },
    };
  }
}

void main() {
  for (final op in ['index_file', 'remove_record', 'recover']) {
    testWidgets('download review requires explicit confirmation for $op', (tester) async {
      const channel = MethodChannel('dev.openaver.mobile/bridge');
      final messenger = TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
      final operations = <String>[];
      messenger.setMockMethodCallHandler(channel, (call) async {
        if (call.method != 'videoDownloads') return null;
        final request = jsonDecode(call.arguments['request']) as Map;
        if (request['op'] != 'list') operations.add(request['op'] as String);
        return jsonEncode({
          'notice': op == 'recover' && operations.isEmpty ? 'rebuild' : '',
          'items': [
            if (op != 'recover' && operations.isEmpty)
              {
                'id': '1', 'name': 'Coast', 'root': '/Movies',
                'state': op == 'index_file' ? 'unindexed' : 'paused',
                'error': op == 'index_file' ? 'nfo_conflict' : '',
                'can_match_file': op == 'index_file',
                'record_only': op == 'remove_record',
                'received': 123, 'total': 123, 'speed': 0, 'ext': '.mp4',
              },
          ],
        });
      });
      addTearDown(() => messenger.setMockMethodCallHandler(channel, null));
      await tester.binding.setSurfaceSize(const Size(328, 620));
      addTearDown(() => tester.binding.setSurfaceSize(null));
      await tester.pumpWidget(const ProviderScope(child: MaterialApp(home: DownloadsPage())));
      await tester.pumpAndSettle();
      final button = find.byKey(ValueKey('download-$op'));
      await tester.ensureVisible(button);
      await tester.tap(button);
      await tester.pumpAndSettle();
      expect(operations, isEmpty);
      expect(find.byType(AlertDialog), findsOneWidget);
      Navigator.of(tester.element(find.byType(AlertDialog))).pop(false);
      await tester.pumpAndSettle();
      expect(operations, isEmpty);
      await tester.tap(button);
      await tester.pumpAndSettle();
      final confirm = find.byKey(const ValueKey('confirm-download-action'));
      await tester.ensureVisible(confirm);
      await tester.tap(confirm);
      await tester.pumpAndSettle();
      expect(operations, [op]);
      expect(tester.takeException(), isNull);
    });
  }

  testWidgets(
    'checking a playlist previews the inferred output name and resets on a new URL',
    (tester) async {
      const channel = MethodChannel('dev.openaver.mobile/bridge');
      final messenger =
          TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
      final requests = <String>[];
      messenger.setMockMethodCallHandler(channel, (c) async {
        if (c.method == 'directoryAccess') return {'/Movies/Sample': 'direct'};
        if (c.method == 'probeVideoDownload') {
          final value = jsonDecode(c.arguments['request']) as Map;
          requests.add(value['op']);
          final ts = value['url'].endsWith('Lake.m3u8');
          return jsonEncode({
            'kind': 'HLS',
            'segments': 17,
            'duration_ms': 13546000,
            if (ts) 'cipher': 'AES-128',
            if (!ts) 'bytes': 2097152,
            'ext': ts ? '.ts' : '.mp4',
          });
        }
        if (c.method == 'videoDownloads') {
          final payload = jsonDecode(c.arguments['request']) as Map;
          final op = payload['op'] as String;
          if (op == 'space') {
            expect(payload.containsKey('url'), isFalse);
            expect(payload['root'], '/Movies/Sample');
            return jsonEncode({
              'available': 8589934592,
              'required': 67108864,
              'enough': true,
            });
          }
          if (op != 'list') requests.add(op);
          return jsonEncode({'items': [], 'preferred_format': 'mp4'});
        }
        return null;
      });
      addTearDown(() => messenger.setMockMethodCallHandler(channel, null));
      await tester.binding.setSurfaceSize(const Size(338, 748));
      addTearDown(() => tester.binding.setSurfaceSize(null));
      await tester.pumpWidget(
        ProviderScope(
          overrides: [apiClientProvider.overrideWithValue(_LocalApi())],
          child: MaterialApp(
            home: Scaffold(
              body: Builder(
                builder: (context) => TextButton(
                  onPressed: () => openDownload(
                    context,
                    url: 'https://example.org/Lake.m3u8',
                  ),
                  child: const Text('go'),
                ),
              ),
            ),
          ),
        ),
      );
      await tester.tap(find.text('go'));
      await tester.pumpAndSettle();
      expect(requests, isEmpty);
      expect(find.text('/Movies/Sample/Lake/Lake.mp4'), findsOneWidget);
      expect(find.byKey(const Key('download-import-tags')), findsNothing);
      expect(find.byKey(const Key('hls-format-auto')), findsOneWidget);
      final check = find.byKey(const Key('check-download-link'));
      await tester.tap(check);
      await tester.pumpAndSettle();
      // Source TS must not override the user's MP4 format selection.
      expect(find.text('/Movies/Sample/Lake/Lake.mp4'), findsOneWidget);
      for (final ext in ['mkv', 'ts', 'mp4', 'auto']) {
        await tester.tap(find.byKey(Key('hls-format-$ext')));
        await tester.pumpAndSettle();
        final saved = ext == 'auto' ? 'ts' : ext;
        expect(find.text('/Movies/Sample/Lake/Lake.$saved'), findsOneWidget);
      }
      expect(find.textContaining('3:45:46'), findsOneWidget);
      expect(find.textContaining('AES-128'), findsOneWidget);
      await tester.enterText(find.byKey(const Key('download-name')), '海岸.mp4');
      await tester.pumpAndSettle();
      expect(find.text('/Movies/Sample/海岸/海岸.ts'), findsOneWidget);
      await tester.enterText(
        find.byKey(const Key('download-url')),
        'https://example.org/Scene.m3u8',
      );
      await tester.pumpAndSettle();
      expect(find.textContaining('海岸.ts'), findsNothing);
      await tester.tap(check);
      await tester.pumpAndSettle();
      expect(find.text('/Movies/Sample/海岸/海岸.mp4'), findsOneWidget);
      expect(find.textContaining('AES-128'), findsNothing);
      expect(find.textContaining('2.0 MB'), findsOneWidget);
      expect(requests, ['probe', 'probe']);
      expect(tester.takeException(), isNull);
    },
  );

  testWidgets(
    'expired task checks and replaces the URL without exposing the original',
    (tester) async {
      const channel = MethodChannel('dev.openaver.mobile/bridge');
      final messenger =
          TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
      final requests = <Map>[];
      messenger.setMockMethodCallHandler(channel, (c) async {
        if (c.method != 'videoDownloads' && c.method != 'probeVideoDownload') {
          return null;
        }
        final req = jsonDecode(c.arguments['request']) as Map;
        if (req['op'] != 'list') requests.add(req);
        if (req['op'] == 'probe') {
          return requests.length == 1
              ? jsonEncode({'error': 'forbidden'})
              : jsonEncode({'error': 'protected', 'cipher': 'AES-128'});
        }
        return jsonEncode({'items': []});
      });
      addTearDown(() => messenger.setMockMethodCallHandler(channel, null));
      final job = Download({
        'id': '1',
        'name': 'Coast',
        'root': '/Movies',
        'state': 'failed',
        'received': 0,
        'total': 0,
        'speed': 0,
        'error': 'expired',
        'ext': '',
      });
      await tester.pumpWidget(
        ProviderScope(
          child: MaterialApp(
            home: Scaffold(body: DownloadCard(item: job)),
          ),
        ),
      );
      await tester.tap(find.byKey(const Key('replace-link')));
      await tester.pumpAndSettle();
      final link = find.byKey(const Key('download-url'));
      expect(tester.widget<TextField>(link).controller!.text, isEmpty);
      await tester.tap(find.byKey(const Key('check-download-link')));
      await tester.pumpAndSettle();
      expect(find.textContaining('403'), findsOneWidget);
      expect(requests.single, {'op': 'probe', 'id': '1'});
      await tester.tap(find.byKey(const Key('check-download-link')));
      await tester.pumpAndSettle();
      expect(find.textContaining('AES-128'), findsOneWidget);
      expect(find.textContaining('403'), findsNothing);
      expect(requests.last, {'op': 'probe', 'id': '1'});
      await tester.enterText(link, 'https://example.org/Coast.m3u8');
      await tester.pumpAndSettle();
      expect(find.textContaining('AES-128'), findsNothing);
      await tester.tap(find.byKey(const Key('hls-format-mkv')));
      await tester.pumpAndSettle();
      await tester.tap(find.byKey(const Key('apply-new-url')));
      await tester.pumpAndSettle();
      expect(requests.last, {
        'op': 'replace',
        'hls_format': 'mkv',
        'id': '1',
        'url': 'https://example.org/Coast.m3u8',
      });
      expect(tester.takeException(), isNull);
    },
  );

  testWidgets(
    'download tuning saves the shared rate, file count and threads and restores them',
    (tester) async {
      const channel = MethodChannel('dev.openaver.mobile/bridge');
      final messenger =
          TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
      var saved = {'limit_kib': 0, 'max_files': 1, 'threads': 4};
      var saves = 0;
      messenger.setMockMethodCallHandler(channel, (c) async {
        if (c.method != 'videoDownloads') return null;
        final req = jsonDecode(c.arguments['request']) as Map;
        if (req['op'] == 'settings') {
          saves++;
          saved = {for (final key in saved.keys) key: req[key] as int};
        }
        return jsonEncode({'items': [], 'settings': saved});
      });
      addTearDown(() => messenger.setMockMethodCallHandler(channel, null));
      await tester.binding.setSurfaceSize(const Size(328, 680));
      addTearDown(() => tester.binding.setSurfaceSize(null));
      await tester.pumpWidget(
        const ProviderScope(child: MaterialApp(home: DownloadsPage())),
      );
      await tester.pumpAndSettle();
      final tune = find.byKey(const Key('download-settings'));
      await tester.tap(tune);
      await tester.pumpAndSettle();
      final speed = find.byKey(const Key('download-speed'));
      await tester.enterText(speed, '1536');
      await tester.pump();
      await tester.tap(find.byKey(const Key('files-plus')));
      await tester.tap(find.byKey(const Key('threads-minus')));
      await tester.pumpAndSettle();
      expect(saves, 0);
      final apply = find.byKey(const Key('save-download-settings'));
      await tester.ensureVisible(apply);
      await tester.tap(apply);
      await tester.pumpAndSettle();
      expect(saves, 1);
      expect(saved, {'limit_kib': 1536, 'max_files': 2, 'threads': 3});
      await tester.tap(tune);
      await tester.pumpAndSettle();
      expect(tester.widget<TextField>(speed).controller!.text, '1536');
      expect(find.text('2'), findsOneWidget);
      expect(find.text('3'), findsOneWidget);
      for (final key in ['files-plus','threads-plus']) {
        for (var i = 0; i < 14; i++) {
          await tester.tap(find.byKey(Key(key)));
          await tester.pump();
        }
      }
      await tester.pumpAndSettle();
      await tester.ensureVisible(apply);
      await tester.tap(apply);
      await tester.pumpAndSettle();
      expect(saved, {'limit_kib': 1536, 'max_files': 6, 'threads': 16});
      await tester.tap(tune);
      await tester.pumpAndSettle();
      await tester.enterText(speed, '1048577');
      await tester.pumpAndSettle();
      await tester.ensureVisible(apply);
      await tester.tap(apply);
      await tester.pumpAndSettle();
      expect(saves, 2);
      expect(tester.takeException(), isNull);
    },
  );

  testWidgets('playing a completed task revalidates its exact library path', (
    tester,
  ) async {
    final api = _LocalApi();
    const path = 'file:///Movies/Sample/Film %25/Film %25.mp4';
    final job = Download({
      'id': '1',
      'name': 'Film %',
      'root': '/Movies/Sample',
      'path': path,
      'state': 'done',
      'ext': '.mp4',
      'received': 12,
      'total': 12,
      'speed': 0,
      'error': '',
    });
    await tester.pumpWidget(
      ProviderScope(
        overrides: [apiClientProvider.overrideWithValue(api)],
        child: MaterialApp(
          home: Scaffold(body: DownloadCard(item: job)),
        ),
      ),
    );
    await tester.tap(find.byIcon(Icons.play_arrow_rounded));
    await tester.pumpAndSettle();
    expect(api.lastPath, path);
    expect(find.byType(SnackBar), findsOneWidget);
    expect(tester.takeException(), isNull);
  });

  test(
    'URLs and folder names are independent from source page and query tokens',
    () {
      expect(isDirectLink('  HttPS://example.org/测试.mp4?ticket=x  '), isTrue);
      expect(isDirectLink('TEST-001'), isFalse);
      expect(
        containsDirectLink('TEST-001,HTTPS://cdn.test/?ticket=demo'),
        isTrue,
      );
      expect(containsDirectLink('TEST-001,TEST-002'), isFalse);
      expect(
        linkName('https://cdn.test/Test%20Movie.mp4?auth=key'),
        'Test Movie',
      );
      expect(linkName('https://cdn.test/download?signature=a'), isEmpty);
      expect(linkName('https://cdn.test/Coast.m3u8?sig=a'), 'Coast');
      expect(cleanName('Coast.m3u8'), 'Coast');
      expect(cleanName(r'../a\b:*|? 演示.mp4'), 'a b 演示');
      expect(cleanName('界' * 300), '界' * 300);
      expect(cleanName('界' * 77 + ' 最後.mp4'), '界' * 77 + ' 最後');
      expect(cleanName('...'), isEmpty);
      final example = SearchResultItem.fromJson({
        'number': 'MV-011',
        'title': '海岸',
        'url': 'https://example.org/detail',
      });
      expect(movieName(example), 'MV-011 海岸');
      expect(
        movieName(
          SearchResultItem.fromJson({'number': 'MV-011', 'title': 'MV-011 海岸'}),
        ),
        'MV-011 海岸',
      );
    },
  );

  testWidgets(
    'aligned columns, long values and translated interactive fields',
    (tester) async {
      for (final width in [307.0, 380.0, 810.0]) {
        await tester.binding.setSurfaceSize(Size(width, 980));
        addTearDown(() => tester.binding.setSurfaceSize(null));
        var selected = false;
        await tester.pumpWidget(
          MaterialApp(
            home: Scaffold(
              body: MediaQuery(
                data: const MediaQueryData(textScaler: TextScaler.linear(1.16)),
                child: DetailMetadata(
                  entries: [
                    const DetailEntry('编号', 'MV-011'),
                    const DetailEntry('Release date', '2026-12-27'),
                    DetailEntry(
                      '制作方',
                      'Studio / NaN',
                      onTap: () => selected = true,
                    ),
                    const DetailEntry('系列', '海岸'),
                  ],
                ),
              ),
            ),
          ),
        );
        expect(tester.takeException(), isNull);
        expect(
          tester.getTopLeft(find.text('MV-011')).dx,
          tester.getTopLeft(find.text('海岸')).dx,
        );
        expect(
          tester.getTopLeft(find.text('编号')).dy,
          closeTo(tester.getTopLeft(find.text('MV-011')).dy, 1),
        );
        await tester.tap(find.textContaining('Studio /'));
        await tester.pump();
        expect(selected, isTrue);
      }
    },
  );

  testWidgets(
    'search download starts with a blank URL and requires per-download tag opt-in',
    (tester) async {
      const channel = MethodChannel('dev.openaver.mobile/bridge');
      final messenger =
          TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
      final sent = <Map>[];
      messenger.setMockMethodCallHandler(channel, (c) async {
        if (c.method == 'directoryAccess') return {'/Movies/Sample': 'direct'};
        if (c.method == 'videoDownloads') {
          final req = jsonDecode(c.arguments['request']) as Map;
          if (req['op'] == 'create') sent.add(req);
          return jsonEncode({'items': []});
        }
        return null;
      });
      addTearDown(() => messenger.setMockMethodCallHandler(channel, null));
      final movie = SearchResultItem.fromJson({
        'number': 'MV-021',
        'title': '北海岸',
        'tags': ['海景', '旅行'],
        'actors': ['Actor'],
        'source': 'JavBus',
        'url': 'https://example.org/page',
      });
      await tester.binding.setSurfaceSize(const Size(360, 780));
      addTearDown(() => tester.binding.setSurfaceSize(null));
      await tester.pumpWidget(
        ProviderScope(
          overrides: [apiClientProvider.overrideWithValue(_LocalApi())],
          child: MaterialApp(
            home: Scaffold(
              body: Builder(
                builder: (context) => TextButton(
                  onPressed: () => openDownload(context, item: movie),
                  child: const Text('add'),
                ),
              ),
            ),
          ),
        ),
      );
      await tester.tap(find.text('add'));
      await tester.pumpAndSettle();
      expect(sent, isEmpty);
      final link = find.byKey(const Key('download-url'));
      expect(tester.widget<TextField>(link).controller!.text, isEmpty);
      expect(find.text('MV-021 北海岸'), findsOneWidget);
      expect(find.textContaining('/offline'), findsNothing);
      await tester.enterText(link, 'https://example.org/video.mp4?token=a');
      await tester.pumpAndSettle();
      expect(sent, isEmpty);
      final button = find.byKey(const Key('start-download'));
      await tester.ensureVisible(button);
      await tester.tap(button);
      await tester.pumpAndSettle();
      expect(sent.single['root'], '/Movies/Sample');
      expect(sent.single['name'], 'MV-021 北海岸');
      expect(sent.single.containsKey('hls_format'), isFalse);
      expect(sent.single['url'], 'https://example.org/video.mp4?token=a');
      expect(sent.single['meta']['number'], 'MV-021');
      expect(sent.single['meta']['actor'], 'Actor');
      expect(sent.single['meta']['actor_source'], 'JavBus');
      expect(sent.single['meta'], isNot(contains('genre')));
      expect(sent.single['meta'], isNot(contains('import_tags')));

      final option = find.byKey(const Key('download-import-tags'));
      for (final enable in [true, false]) {
        await tester.pageBack();
        await tester.pumpAndSettle();
        await tester.tap(find.text('add'));
        await tester.pumpAndSettle();
        await tester.enterText(link, 'https://example.org/video.m3u8');
        await tester.pumpAndSettle();
        await tester.ensureVisible(option);
        expect(tester.widget<SwitchListTile>(option).value, isFalse);
        await tester.tap(option);
        await tester.pumpAndSettle();
        if (!enable) {
          await tester.tap(option);
          await tester.pumpAndSettle();
        }
        await tester.ensureVisible(button);
        await tester.tap(button);
        await tester.pumpAndSettle();
        expect(sent.last['meta']['import_tags'], enable ? movie.tags : null);
        expect(sent.last['meta'], isNot(contains('genre')));
      }
      expect(sent, hasLength(3));
      expect(tester.takeException(), isNull);
    },
  );

  testWidgets('local repackage picks a format without resuming on its own', (
    tester,
  ) async {
    const channel = MethodChannel('dev.openaver.mobile/bridge');
    final messenger =
        TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
    final commands = <Map>[];
    messenger.setMockMethodCallHandler(channel, (call) async {
      if (call.method != 'videoDownloads') return null;
      final req = jsonDecode(call.arguments['request']) as Map;
      if (req['op'] != 'list') commands.add(req);
      return jsonEncode({'items': []});
    });
    addTearDown(() => messenger.setMockMethodCallHandler(channel, null));
    final data = {
      'id': 'job1',
      'name': 'Coast',
      'root': '/Movies',
      'state': 'failed',
      'received': 10000,
      'total': 10000,
      'speed': 0,
      'error': 'remux',
      'ext': '.mp4',
      'hls': true,
      'hls_format': 'mp4',
      'source_ext': '.ts',
      'local_ready': true,
      'segments_total': 12,
      'segments_done': 12,
    };
    await tester.binding.setSurfaceSize(const Size(320, 692));
    addTearDown(() => tester.binding.setSurfaceSize(null));
    await tester.pumpWidget(
      ProviderScope(
        child: MaterialApp(
          home: Scaffold(
            body: SingleChildScrollView(
              child: DownloadCard(item: Download(data)),
            ),
          ),
        ),
      ),
    );
    expect(find.byKey(const Key('replace-link')), findsNothing);
    expect(find.textContaining('无需重新下载'), findsOneWidget);
    expect(find.text('封装失败'), findsOneWidget);
    expect(find.textContaining('100%'), findsNothing);
    expect(find.byType(LinearProgressIndicator), findsNothing);
    expect(find.text('删除临时文件'), findsOneWidget);
    await tester.tap(find.byKey(const Key('change-hls-format')));
    await tester.pumpAndSettle();
    await tester.tap(find.byKey(const Key('hls-format-auto')));
    await tester.pumpAndSettle();
    await tester.tap(find.byKey(const Key('save-hls-format')));
    await tester.pumpAndSettle();
    expect(commands.single, {
      'op': 'output',
      'id': 'job1',
      'hls_format': 'auto',
    });
    final remuxing = Download({
      ...data,
      'state': 'running',
      'error': '',
      'mux_progress': 43,
      'mux_eta': 75,
      'download_eta': 75,
      'local_ready': false,
    });
    expect(remuxing.progress, .43);
    await tester.pumpWidget(
      ProviderScope(
        child: MaterialApp(
          home: Scaffold(body: DownloadCard(item: remuxing)),
        ),
      ),
    );
    expect(find.textContaining('正在封装 · MP4 · 43%'), findsOneWidget);
    expect(find.textContaining('预计剩余'), findsNothing);
    for (final phase in {
      'checkpoint': '正在保存分片',
      'merging': '正在封装 · MP4 · 43%',
      'syncing': '正在写入存储',
      'publishing': '正在保存文件',
    }.entries) {
      final job = Download({
        ...data, 'state': 'running', 'error': '', 'local_ready': false,
        'finish_stage': phase.key, 'output_bytes': 2097152, 'finish_seconds': 12,
        'mux_progress': 43, 'download_eta': 75, 'segments_done': 10, 'segments_total': 10,
      });
      await tester.pumpWidget(ProviderScope(child: MaterialApp(home:
        Scaffold(body: DownloadCard(item: job)),
      )));
      expect(find.textContaining(phase.value), findsOneWidget);
      expect(find.textContaining('预计剩余'), findsNothing);
      expect(find.textContaining('100%'), findsNothing);
      expect(find.textContaining('已用时 00:12'), findsOneWidget);
      expect(find.textContaining('2.0 MB'), findsOneWidget);
      expect(job.progress, phase.key == 'merging' ? .43 : null);
      expect(find.text('暂停'), phase.key == 'publishing' ? findsNothing : findsOneWidget);
    }
    expect(find.textContaining('预计剩余'), findsNothing);
    for (final hls in [false, true]) {
      await tester.pumpWidget(ProviderScope(child: MaterialApp(home: Scaffold(
        body: DownloadCard(item: Download({
          ...data, 'state': 'running', 'speed': 125, 'error': '', 'local_ready': false,
          'received': 625, 'total': hls ? 0 : 10000, 'hls': hls, 'download_eta': 75,
          'segments_total': hls ? 12 : 0, 'segments_done': hls ? 3 : 0,
        })),
      ))));
      expect(find.textContaining('预计剩余 01:15'), findsOneWidget);
    }
    await tester.pumpWidget(
      ProviderScope(
        child: MaterialApp(
          home: Scaffold(
            body: DownloadCard(
              item: Download({
                ...data,
                'state': 'running',
                'error': '',
                'retry_seconds': 4,
                'retries': 3,
                'network_reason': 'read_timeout',
                'inline_mux': true,
                'thread_limit': 2,
                'local_ready': false,
                'segments_done': 3,
              }),
            ),
          ),
        ),
      ),
    );
    expect(find.textContaining('读取超时'), findsOneWidget);
    expect(find.textContaining('4 秒后重试'), findsOneWidget);
    expect(find.textContaining('同步封装 MP4'), findsOneWidget);
    expect(find.textContaining('01:15'), findsNothing);
    await tester.pumpWidget(ProviderScope(child: MaterialApp(home: Scaffold(
      body: DownloadCard(item: Download({
        ...data, 'state': 'running', 'error': '', 'ext': '.mkv',
        'inline_mux': true, 'local_ready': false, 'segments_done': 3,
      })),
    ))));
    expect(find.textContaining('同步封装 MKV'), findsOneWidget);
    expect(find.textContaining('同步封装 MP4'), findsNothing);
    expect(tester.takeException(), isNull);
  });

  testWidgets(
    'opaque link checks once and restores preferred format for HLS only',
    (tester) async {
      const channel = MethodChannel('dev.openaver.mobile/bridge');
      final messenger =
          TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
      final commands = <Map>[];
      messenger.setMockMethodCallHandler(channel, (call) async {
        if (call.method == 'directoryAccess') {
          return {'/Movies/Sample': 'direct'};
        }
        if (!const [
          'videoDownloads',
          'probeVideoDownload',
        ].contains(call.method)) {
          return null;
        }
        final req = jsonDecode(call.arguments['request']) as Map;
        if (req['op'] == 'space') {
          return jsonEncode({
            'available': 8589934592,
            'required': 2147483648,
            'enough': true,
          });
        }
        if (req['op'] != 'list') commands.add(req);
        if (req['op'] == 'probe') {
          return jsonEncode({
            'kind': 'HLS',
            'segments': 123,
            'estimate': 1073741824,
            'ext': '.ts',
            'duration_ms': 123000,
          });
        }
        return jsonEncode({'items': [], 'preferred_format': 'mkv'});
      });
      addTearDown(() => messenger.setMockMethodCallHandler(channel, null));
      await tester.binding.setSurfaceSize(const Size(350, 740));
      addTearDown(() => tester.binding.setSurfaceSize(null));
      await tester.pumpWidget(
        ProviderScope(
          overrides: [apiClientProvider.overrideWithValue(_LocalApi())],
          child: MaterialApp(
            home: Scaffold(
              body: Builder(
                builder: (ctx) => TextButton(
                  onPressed: () =>
                      openDownload(ctx, url: 'https://example.org/entry?id=4'),
                  child: const Text('open'),
                ),
              ),
            ),
          ),
        ),
      );
      await tester.tap(find.text('open'));
      await tester.pumpAndSettle();
      expect(find.byKey(const Key('hls-format-mkv')), findsNothing);
      await tester.tap(find.byKey(const Key('check-download-link')));
      await tester.pumpAndSettle();
      await tester.enterText(
        find.byKey(const Key('download-name')),
        'Coast.ts',
      );
      await tester.pumpAndSettle();
      expect(find.text('/Movies/Sample/Coast/Coast.mkv'), findsOneWidget);
      expect(find.textContaining('可用 8.0 GB'), findsOneWidget);
      expect(find.textContaining('预计需要 2.0 GB'), findsOneWidget);
      final title = 'ABC-123 ${'映画' * 80} 完結-CD1';
      await tester.enterText(find.byKey(const Key('download-name')), title);
      await tester.pumpAndSettle();
      final short = find.byKey(const Key('download-disk-name'));
      expect(short, findsOneWidget);
      final suggested = tester.widget<TextField>(short).controller!.text;
      expect(utf8.encode(suggested).length, lessThanOrEqualTo(242));
      expect(suggested, endsWith('…-CD1'));
      await tester.enterText(short, 'ABC-123 短い名前-CD1');
      await tester.pumpAndSettle();
      expect(find.text('/Movies/Sample/ABC-123 短い名前-CD1/ABC-123 短い名前-CD1.mkv'), findsOneWidget);
      final submit = find.byKey(const Key('start-download'));
      await tester.ensureVisible(submit);
      await tester.tap(submit);
      await tester.pumpAndSettle();
      expect(commands.map((r) => r['op']).toList(), ['probe', 'create']);
      expect(commands.last['hls_format'], 'mkv');
      expect(commands.last['name'], 'ABC-123 短い名前-CD1');
      expect(commands.last['meta']['title'], title);
      expect(tester.takeException(), isNull);
    },
  );
}
