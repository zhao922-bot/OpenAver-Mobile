import 'package:flutter_test/flutter_test.dart';
import 'package:flutter_ui/core/performance_metrics.dart';

void main() {
  late List<Map<String, Object?>> events;
  late int now;
  late PlaybackMetrics video;
  setUp(() {
    now = 0;
    events = [];
    video = PlaybackMetrics(nowMs: () => now, emit: events.add);
    expect(events.single['event'], 'video_start');
    events.clear();
  });

  test('Only the first rendered frame for each load is counted', () {
    now = 240;
    video.observeFrame(hasVideo: true, seeking: false, interlaced: 'no');
    now = 630;
    video.observeFrame(hasVideo: true, seeking: false, interlaced: 'yes');
    video.finish();
    video.finish();
    final frame = events.singleWhere((e) => e['event'] == 'first_frame');
    expect(frame['ms'], 240);
    expect(frame['basis'], 'frameInfo');
    expect(events.where((e) => e['event'] == 'video_end'), hasLength(1));
  });

  test(
    'Dimensions, seeking or progress without a current frame are insufficient',
    () {
      video.playing(true);
      now = 500;
      video.observeFrame(hasVideo: false, seeking: false, interlaced: 'yes');
      video.observeFrame(hasVideo: true, seeking: true, interlaced: 'no');
      video.observeFrame(hasVideo: true, seeking: false, interlaced: '');
      video.observeFrame(
        hasVideo: true,
        seeking: false,
        interlaced: 'unavailable',
      );
      expect(video.rendered, isFalse);
      now = 650;
      video.observeFrame(hasVideo: true, seeking: false, interlaced: 'yes');
      expect(events.last['event'], 'first_frame');
      expect(events.last['ms'], 650);
    },
  );

  test(
    'a decoded picture before output binding or resume is not a displayed frame',
    () {
      now = 150;
      video.observeFrame(
        hasVideo: true,
        seeking: false,
        interlaced: 'no',
        outputReady: false,
      );
      expect(video.rendered, isFalse);
      now = 300;
      video.observeFrame(
        hasVideo: true,
        seeking: false,
        interlaced: 'no',
        outputReady: false,
      );
      expect(
        events.where((e) => e['event'] == 'frame_available'),
        hasLength(1),
      );
      now = 540;
      video.observeFrame(
        hasVideo: true,
        seeking: false,
        interlaced: 'no',
        outputReady: true,
      );
      expect(events.last['event'], 'first_frame');
      expect(events.last['ms'], 540);
      video.finish();
      expect(events.last['available_ms'], 150);
      expect(events.last['first_ms'], 540);
    },
  );

  test('A buffer that spans startup, a pause or seek is not a rebuffer', () {
    video.buffering(true);
    now = 120;
    video.buffering(false);
    video.observeFrame(hasVideo: true, seeking: false, interlaced: 'no');
    video.playing(true);
    now = 240;
    video.buffering(true);
    now = 260;
    video.seeking(true);
    now = 410;
    video.buffering(false);
    video.seeking(false);
    now = 500;
    video.playing(false);
    video.buffering(true);
    now = 1600;
    video.buffering(false);
    video.playing(true);
    now = 2000;
    video.buffering(true);
    now = 2080;
    video.buffering(true);
    now = 2155;
    video.buffering(false);
    video.finish();
    final end = events.last;
    expect(end['rebuffers'], 1);
    expect(end['stall_ms'], 155);
    expect(end['seeks'], 1);
    expect(
      events.where((e) => e['event'] == 'buffer_end').map((e) => e['reason']),
      ['startup', 'seek', 'paused', 'rebuffer'],
    );
  });

  test('Incomplete playback has no fictional first frame or drop samples', () {
    video.finish();
    video.observeFrame(hasVideo: true, seeking: false, interlaced: 'yes');
    video.buffering(true);
    expect(events.last['event'], 'video_end');
    expect(events.last['first_ms'], isNull);
    expect(events.last['vo'], isNull);
    expect(events.last['decoder'], isNull);
    expect(events.where((e) => e['event'] == 'first_frame'), isEmpty);
  });

  test(
    'Video output and decoder counters handle resets and unavailable readings',
    () {
      video.drops(2, null);
      video.drops(2, 0);
      video.drops(5, 1);
      video.drops(null, null);
      video.drops(0, 1);
      video.drops(2, 2);
      video.finish();
      expect(events.last['vo'], 7);
      expect(events.last['decoder'], 2);
    },
  );

  test('Late events and duplicate closing do not alter the next load', () {
    final next = PlaybackMetrics(nowMs: () => now, emit: events.add);
    video.finish();
    video.drops(10, 5);
    video.playing(true);
    video.buffering(true);
    now = 71;
    next.observeFrame(hasVideo: true, seeking: false, interlaced: 'no');
    next.finish();
    final ended = events.where((e) => e['event'] == 'video_end').toList();
    expect(ended[0]['id'], isNot(ended[1]['id']));
    expect(ended[1]['first_ms'], 71);
    expect(ended[1]['vo'], isNull);
  });

  test('offscreen time is distinct from waiting on a visible thumbnail', () {
    final cover = CoverMetrics(
      CoverKind.thumb,
      nowUs: () => now,
      emit: events.add,
      totals: CoverTotals(),
    );
    now = 5000000;
    cover.visible();
    now += 35000;
    cover.visible();
    cover.admitted();
    now += 60000;
    cover.ready();
    now += 5000;
    cover.finish();
    expect(events.single['queue_us'], 5035000);
    expect(events.single['offscreen_us'], 5000000);
    expect(events.single['visible_us'], 100000);
    expect(events.single['request_us'], 60000);
    expect(events.single['ready_us'], 5095000);
  });

  test(
    'log actual HTTP dispatch separately from queue, file delivery and paint',
    () {
      final cover = CoverMetrics(
        CoverKind.thumb,
        nowUs: () => now,
        emit: events.add,
        totals: CoverTotals(),
      );
      now = 12000;
      cover.visible();
      now = 37000;
      cover.admitted();
      now = 85000;
      cover.dispatched();
      now = 102000;
      cover.response();
      now = 116000;
      cover.file(fromCache: false, status: 200);
      now = 122000;
      cover.ready();
      now = 126000;
      cover.finish();
      final item = events.single;
      expect(item['http_at_us'], 85000);
      expect(item['http_wait_us'], 17000);
      expect(item['visible_queue_us'], 25000);
      expect(item['cache_wait_us'], 48000);
      expect(item['file_read_us'], 14000);
      expect(item['decode_us'], 6000);
      expect(item['paint_us'], 4000);
      expect(item['file_us'], 116000);
      expect(item['visible_us'], 114000);
      expect(item['ready_us'], 122000);
      expect(item['total_us'], 126000);
    },
  );

  test(
    'The first displayed source wins over background refresh and rebuilds',
    () {
      final totals = CoverTotals();
      final first = CoverMetrics(
        CoverKind.thumb,
        nowUs: () => now,
        emit: events.add,
        totals: totals,
      );
      now = 300;
      first.file(fromCache: true, status: 200);
      now = 440;
      first.file(fromCache: false, status: 200);
      now = 465;
      first.ready();
      first.ready();
      first.finish();
      first.finish();
      expect(events, hasLength(1));
      expect(events.single['source'], 'disk');
      expect(events.single['ready_us'], 465);
      expect(events.single['file_us'], 300);
      expect(events.single['hits'], 1);
      expect(events.single['lookups'], 1);
    },
  );

  test(
    'Hit rate excludes cancelled, pending and unknown requests, tracks failures separately',
    () {
      final totals = CoverTotals();
      for (final source in [
        CoverSource.memory,
        CoverSource.pending,
        CoverSource.unknown,
        CoverSource.fetch,
      ]) {
        final cover = CoverMetrics(
          CoverKind.thumb,
          nowUs: () => now,
          emit: events.add,
          totals: totals,
        );
        cover.source = source;
        cover.ready();
        cover.finish();
      }
      CoverMetrics(
        CoverKind.thumb,
        nowUs: () => now,
        emit: events.add,
        totals: totals,
      ).finish();
      CoverMetrics(
        CoverKind.thumb,
        nowUs: () => now,
        emit: events.add,
        totals: totals,
      ).finish(failed: true);
      expect(events.last['hits'], 1);
      expect(events.last['lookups'], 2);
      expect(events.last['errors'], 1);
      expect(events.last['hit_pct'], 50.0);
    },
  );

  test(
    'Slow Flutter frames are classified by refresh budget, not by idle time',
    () {
      final stats = UiWindow();
      stats.add(buildUs: 4000, rasterUs: 6200, spanUs: 14000, budgetUs: 16667);
      stats.add(buildUs: 19000, rasterUs: 4000, spanUs: 28000, budgetUs: 16667);
      stats.add(buildUs: 2400, rasterUs: 9000, spanUs: 20000, budgetUs: 8333);
      final batch = stats.take();
      expect(batch['frames'], 3);
      expect(batch['slow'], 2);
      expect(batch['build_max_us'], 19000);
      expect(batch['raster_max_us'], 9000);
      expect(stats.take()['frames'], 0);
    },
  );
}
