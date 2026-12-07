import 'dart:async';

import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:flutter_ui/features/player/builtin_player_page.dart';

void main() {
  test('a failed handoff resumes only after the pause completes', () async {
    final paused = Completer<void>();
    final calls = <String>[];
    final request = handOffPlayback(
      wasPlaying: true,
      isCurrent: () => true,
      pause: () {
        calls.add('pause');
        return paused.future;
      },
      open: () async {
        calls.add('open');
        return false;
      },
      resume: () async => calls.add('resume'),
    );

    expect(calls, ['pause']);
    paused.complete();
    expect(await request, isFalse);
    expect(calls, ['pause', 'open', 'resume']);
  });

  test('canceling a pending native chooser resumes previously playing media', () async {
    final choosing = Completer<void>();
    final choice = Completer<bool>();
    final calls = <String>[];
    final request = handOffPlayback(
      wasPlaying: true,
      isCurrent: () => true,
      pause: () async => calls.add('pause'),
      open: () {
        choosing.complete();
        return choice.future;
      },
      resume: () async => calls.add('resume'),
    );

    await choosing.future;
    expect(calls, ['pause']);
    choice.complete(false);
    expect(await request, isFalse);
    expect(calls, ['pause', 'resume']);
  });

  test('handoff failure preserves an already paused player', () async {
    final calls = <String>[];
    final opened = await handOffPlayback(
      wasPlaying: false,
      isCurrent: () => true,
      pause: () async => calls.add('pause'),
      open: () async {
        calls.add('open');
        return false;
      },
      resume: () async => calls.add('resume'),
    );
    expect(opened, isFalse);
    expect(calls, ['open']);
  });

  test('a successful handoff leaves the built-in player paused', () async {
    final calls = <String>[];
    final opened = await handOffPlayback(
      wasPlaying: true,
      isCurrent: () => true,
      pause: () async => calls.add('pause'),
      open: () async {
        calls.add('open');
        return true;
      },
      resume: () async => calls.add('resume'),
    );
    expect(opened, isTrue);
    expect(calls, ['pause', 'open']);
  });

  test('a native bridge error resumes the current playing part', () async {
    var resumed = false;
    final opened = await handOffPlayback(
      wasPlaying: true,
      isCurrent: () => true,
      pause: () async {},
      open: () async => throw PlatformException(code: 'player_unavailable'),
      resume: () async => resumed = true,
    );
    expect(opened, isFalse);
    expect(resumed, isTrue);
  });

  test('a disposed page or previous part ignores a late failure', () async {
    final launched = Completer<void>();
    final reply = Completer<bool>();
    var current = true;
    var resumed = false;
    final request = handOffPlayback(
      wasPlaying: true,
      isCurrent: () => current,
      pause: () async {},
      open: () {
        launched.complete();
        return reply.future;
      },
      resume: () async => resumed = true,
    );
    await launched.future;
    current = false;
    reply.complete(false);
    expect(await request, isFalse);
    expect(resumed, isFalse);
  });

  test('an obsolete part skips launch after an in-flight pause', () async {
    final paused = Completer<void>();
    final calls = <String>[];
    var current = true;
    final request = handOffPlayback(
      wasPlaying: true,
      isCurrent: () => current,
      pause: () => paused.future,
      open: () async {
        calls.add('open');
        return false;
      },
      resume: () async => calls.add('resume'),
    );
    current = false;
    paused.complete();
    expect(await request, isFalse);
    expect(calls, isEmpty);
  });
}
