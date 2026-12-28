import 'dart:async';
import 'package:flutter_test/flutter_test.dart';
import 'package:flutter_ui/core/api_client.dart';
import 'package:flutter_ui/features/shared/thumbnail_queue.dart';
import 'package:flutter_ui/features/shared/openaver_image.dart';
import 'package:flutter_ui/features/shared/thumbnail_warmup.dart';

class _Library extends ApiClient {
  _Library() : super(port: 8123, token: 'local');
  final pages = <int>[];
  List<String> preview = [];
  @override
  Future<Map<String, dynamic>> getJson(
    String path, {
    Object? cancelToken,
    Map<String, dynamic>? queryParameters,
  }) async {
    if (path != '/api/showcase/videos' ||
        queryParameters?['missing_thumbnails'] != true) {
      throw StateError('unexpected warmup request');
    }
    final page = queryParameters!['page'] as int;
    pages.add(page);
    return {
      'success': true,
      'page': page,
      'total_pages': 2,
      'preview': preview,
      'thumbnails': page == 1
          ? [
              '/api/gallery/thumb?path=a',
              '/api/gallery/thumb?path=a',
              '/api/gallery/thumb?path=b',
              '/api/gallery/image?path=x',
              'https://example.invalid/api/gallery/thumb?path=external',
            ]
          : ['/api/gallery/thumb?path=c'],
    };
  }
}

void main() {
  test(
    'idle previews can cover a scroll on smaller screens without exhausting memory',
    () {
      expect(thumbnailPreviewCount(330, 80 << 20), 24);
      expect(thumbnailPreviewCount(330, 10 << 20), 12);
      expect(thumbnailPreviewCount(680, 80 << 20), 12);
      expect(thumbnailPreviewCount(400, 80 << 20), inInclusiveRange(12, 24));
    },
  );

  test('decoded preview uses the grid size including gutters', () {
    expect(libraryThumbnailWidth(412, 2.625), 329);
    expect(libraryThumbnailWidth(412, 2.625, columns: 2), 504);
    expect(libraryThumbnailWidth(160, 1), 200);
  });

  testWidgets(
    'first page preview is local, bounded and deduplicated with missing images',
    (tester) async {
      final api = _Library()
        ..preview = [
          '/api/gallery/thumb?path=b',
          'http://example.invalid/a',
          for (var i = 0; i < 15; i++) '/api/gallery/thumb?path=start$i',
        ];
      final calls = <String>[];
      final work = ThumbnailWarmup(
        api,
        prime: (url, page) async {
          calls.add(url);
        },
      );
      addTearDown(api.dio.close);
      addTearDown(work.dispose);
      work.configure(true);
      await tester.pump(const Duration(seconds: 5));
      expect(calls, [
        '/api/gallery/thumb?path=b',
        for (var i = 0; i < 11; i++) '/api/gallery/thumb?path=start$i',
        '/api/gallery/thumb?path=a',
        '/api/gallery/thumb?path=c',
      ]);
    },
  );

  testWidgets(
    'visible thumbnail jobs bypass offscreen work, respect capacity and are cancelled before opening',
    (tester) async {
      final queue = ThumbnailQueue(limit: 2);
      final started = <int>[];
      final visible = {1, 2, 3, 4};
      for (var i = 0; i < 5; i++) {
        final id = i;
        queue.add(id, () => visible.contains(id), () => started.add(id));
      }
      await tester.pump();
      expect(started, [1, 2]);
      queue.remove(3);
      queue.remove(2);
      await tester.pump();
      expect(started, [1, 2, 4]);
      queue.remove(1);
      visible.add(0);
      queue.schedule();
      await tester.pump();
      expect(started, [1, 2, 4, 0]);
      queue.remove(0);
      queue.remove(4);
      expect(queue.busy, isFalse);
    },
  );
  testWidgets(
    'warm only missing local thumbnails once, one at a time, and yield to activity and playback',
    (tester) async {
      final api = _Library();
      final calls = <String>[];
      final first = Completer<void>();
      final jobs = ThumbnailWarmup(
        api,
        prime: (url, page) async {
          calls.add(url);
          if (calls.length == 1) await first.future;
          if (url.endsWith('b')) throw StateError('bad cover');
        },
      );
      addTearDown(api.dio.close);
      addTearDown(jobs.dispose);
      jobs.configure(false);
      await tester.pump(const Duration(seconds: 5));
      expect(api.pages, isEmpty);
      jobs.configure(true);
      await tester.pump(const Duration(milliseconds: 950));
      jobs.interaction();
      await tester.pump(const Duration(milliseconds: 900));
      expect(api.pages, isEmpty);
      for (var i = 0; i < 3; i++) {
        await tester.pump(const Duration(seconds: 2));
      }
      expect(api.pages, [1]);
      expect(calls, ['/api/gallery/thumb?path=a']);
      final release = jobs.pause();
      jobs.foreground = false;
      first.complete();
      await tester.pump(const Duration(seconds: 2));
      release();
      await tester.pump(const Duration(seconds: 3));
      expect(calls, hasLength(1));
      jobs.foreground = true;
      for (var i = 0; i < 8; i++) {
        await tester.pump(const Duration(seconds: 2));
      }
      expect(api.pages, [1, 2]);
      expect(calls, [
        '/api/gallery/thumb?path=a',
        '/api/gallery/thumb?path=b',
        '/api/gallery/thumb?path=c',
      ]);
    },
  );
  testWidgets(
    'after a scan the first screen starts early, but a tap restores the normal quiet interval',
    (tester) async {
      final api = _Library()..preview = ['/api/gallery/thumb?path=a'];
      final calls = <String>[];
      final jobs = ThumbnailWarmup(
        api,
        prime: (url, page) async {
          calls.add(url);
        },
      );
      addTearDown(api.dio.close);
      addTearDown(jobs.dispose);
      jobs.configure(true);
      jobs.afterScan();
      await tester.pump(const Duration(milliseconds: 180));
      expect(api.pages, isEmpty);
      await tester.pump(const Duration(milliseconds: 100));
      expect(api.pages, [1]);
      expect(calls, ['/api/gallery/thumb?path=a']);
      jobs.afterScan();
      await tester.pump(const Duration(milliseconds: 150));
      jobs.interaction();
      await tester.pump(const Duration(seconds: 1));
      expect(api.pages, [1]);
      final release = jobs.pause();
      jobs.afterScan();
      await tester.pump(const Duration(seconds: 2));
      expect(api.pages, [1]);
      release();
      await tester.pump(const Duration(milliseconds: 1400));
      expect(api.pages, [1, 1]);
      await jobs.clear();
    },
  );
  testWidgets('new scan and clear cannot consume an obsolete pending page', (
    tester,
  ) async {
    final api = _Library();
    final calls = <String>[];
    final jobs = ThumbnailWarmup(
      api,
      prime: (url, page) async {
        calls.add(url);
      },
    );
    addTearDown(api.dio.close);
    addTearDown(jobs.dispose);
    jobs.configure(true);
    await tester.pump(const Duration(milliseconds: 1400));
    expect(api.pages, [1]);
    jobs.afterScan();
    await tester.pump(const Duration(milliseconds: 240));
    expect(api.pages, [1, 1]);
    await jobs.clear();
    await tester.pump(const Duration(seconds: 3));
    expect(calls, isEmpty);
  });
}
