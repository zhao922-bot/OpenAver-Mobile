import 'package:flutter_test/flutter_test.dart';
import 'package:flutter_ui/features/player/builtin_player_page.dart';

void main() {
  test('audio read-ahead is selected per file and silent media stays seekable', () {
    expect(androidPlaybackCache(hasAudio: false, path: 'file:///sample.mp4'), 'no');
    expect(androidPlaybackCache(hasAudio: true, path: 'file:///sample.mp4'), 'auto');
    expect(androidPlaybackCache(hasAudio: null, path: 'file:///sample.MP4'), 'no');
    expect(androidPlaybackCache(hasAudio: null, path: 'file:///sample.mkv'), 'auto');
  });

  test('a clock rollback never moves a bookmark unless the user seeks back', () {
    final progress = PlaybackProgress()..reset(const Duration(seconds: 10));
    expect(progress.record(const Duration(seconds: 15)), isTrue);
    expect(progress.record(const Duration(seconds: 3)), isFalse);
    expect(progress.record(Duration.zero), isFalse);
    expect(progress.record(const Duration(seconds: 16)), isTrue);
    progress.seek(const Duration(seconds: 2));
    expect(progress.record(const Duration(seconds: 16)), isFalse);
    expect(progress.record(const Duration(seconds: 4)), isTrue);
    expect(progress.record(const Duration(seconds: 1)), isFalse);
    progress.reset(Duration.zero);
    expect(progress.record(const Duration(seconds: 1)), isTrue);
  });

  test(
    'the first Android surface reset restores the bookmark exactly once',
    () {
      final first = SurfaceStart();
      const saved = Duration(seconds: 16);
      const length = Duration(seconds: 66);
      expect(first.begin(saved, awaitingSurface: true), Duration.zero);
      expect(first.pending, isTrue);
      expect(first.target(Duration.zero, length), saved);
      expect(first.pending, isFalse);
      expect(first.target(Duration.zero, length), Duration.zero);
      expect(first.begin(saved, awaitingSurface: false), saved);
      expect(first.target(Duration.zero, length), Duration.zero);
      first.begin(saved, awaitingSurface: true);
      expect(
        first.target(Duration.zero, const Duration(seconds: 5)),
        Duration.zero,
      );
      first.begin(saved, awaitingSurface: true);
      first.cancel();
      expect(first.target(Duration.zero, length), Duration.zero);
      first.begin(saved, awaitingSurface: true);
      expect(
        first.target(const Duration(seconds: 32), length),
        const Duration(seconds: 32),
      );
      expect(first.target(Duration.zero, length), Duration.zero);
    },
  );
  test(
    'local stream keeps the loopback authorization and uses the native start option for a real bookmark',
    () {
      const url = 'http://127.0.0.1:8123/api/gallery/video?path=safe';
      final headers = {'Authorization': 'Bearer fixture'};
      final first = localPlaybackMedia(url, headers, Duration.zero);
      expect(first.start, isNull);
      final resumed = localPlaybackMedia(
        url,
        headers,
        const Duration(seconds: 42),
      );
      expect(resumed.start, const Duration(seconds: 42));
      expect(resumed.httpHeaders, headers);
      expect(resumed.uri, first.uri);
      expect(
        localPlaybackMedia(url, headers, const Duration(seconds: -1)).start,
        isNull,
      );
    },
  );
  test(
    'skip a redundant seek only when the player is already at the bookmark',
    () {
      const pos = Duration(minutes: 45);
      expect(
        reachedBookmark(pos - const Duration(milliseconds: 500), pos),
        isTrue,
      );
      expect(reachedBookmark(const Duration(seconds: 1), pos), isFalse);
      expect(
        reachedBookmark(Duration.zero, const Duration(milliseconds: 200)),
        isFalse,
      );
      expect(reachedBookmark(pos + const Duration(seconds: 15), pos), isFalse);
    },
  );
}
