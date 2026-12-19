import 'package:flutter_test/flutter_test.dart';
import 'package:flutter_ui/features/player/builtin_player_page.dart';
import 'package:media_kit/media_kit.dart';

void main() {
  const url =
      'http://127.0.0.1:8765/api/gallery/video?path='
      'file%3A%2F%2F%2F%2Fstorage%2FMovies%2Fsample-CD1.mp4';
  const failure = 'Failed to open $url.';
  const starting = PlayerState(playing: true, buffering: true);

  test('a failed open offers retry even when mpv reports playing at 00:00', () {
    expect(isPlaybackOpenFailure(failure, starting, url), isTrue);
    expect(isPlaybackOpenFailure('Failed to open $url', starting, url), isTrue);
  });

  test(
    'late open errors cannot interrupt a different part or a closed page',
    () {
      final other = url.replaceFirst('CD1', 'CD2');
      expect(isPlaybackOpenFailure(failure, starting, other), isFalse);
      expect(
        isPlaybackOpenFailure(failure, const PlayerState(), other),
        isFalse,
      );
      expect(isPlaybackOpenFailure(failure, starting, null), isFalse);
    },
  );

  test('non-fatal decoder errors during playback do not offer retry', () {
    expect(isPlaybackOpenFailure('decoder warning', starting, url), isFalse);
    const loaded = PlayerState(duration: Duration(minutes: 1));
    expect(isPlaybackOpenFailure(failure, loaded, url), isFalse);
    const advanced = PlayerState(position: Duration(seconds: 1));
    expect(isPlaybackOpenFailure(failure, advanced, url), isFalse);
  });

  test('other startup errors are still shown when playback has stopped', () {
    expect(
      isPlaybackOpenFailure('tcp: error', const PlayerState(), url),
      isTrue,
    );
  });
}
